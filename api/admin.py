"""
管理员 API 路由
"""
from fastapi import APIRouter, HTTPException, Header, Query, Path
from pydantic import BaseModel
from typing import Optional, List, Union, Dict, Tuple
import logging
import httpx
import asyncio
import json
import re
from datetime import datetime, timedelta

from model.users import UsersModel, User
from model.user_tokens import UserTokensModel
from model.user_group import (
    UserGroupModel,
    GROUP_REPARENT_CYCLE,
    GROUP_REPARENT_NOT_FOUND,
    GROUP_DELETE_DELETED,
    GROUP_DELETE_HAS_CHILDREN,
    GROUP_DELETE_HAS_MEMBERS,
)
from model.computing_power import ComputingPowerModel
from model.computing_power_log import ComputingPowerLogModel
from model.video_workflow import VideoWorkflowModel
from model.ai_tools import AIToolsModel
from model.ai_tools_log import AIToolsLogModel
from model.implementation_attempts import ImplementationAttemptModel
from config.unified_config import (
    UnifiedConfigRegistry,
    TaskCategory,
    get_implementation_name,
)
from model.system_config import SystemConfigModel
from model.system_config_history import SystemConfigHistoryModel
from config.config_util import get_current_env, get_dynamic_config_value, invalidate_dynamic_cache, normalize_aliyun_bailian_base_url
from config.default_configs import init_default_configs
from utils.log_sanitizer import mask_email, mask_phone
from config.constant import (
    ADMIN_CONFIG_BATCH_MAX_ITEMS,
    DRIVER_IMPLEMENTATION_MAPPING,
    GEMINI_URL_FORMATS,
    RUNNINGHUB_KEY_TYPES,
    ChannelLevel,
    UserStatus,
    REMARK_MAX_LEN,
    USER_GROUP_NAME_MAX_LEN,
    USER_GROUP_REMARK_MAX_LEN,
    REPORT_UNGROUPED_GROUP_ID,
    REPORT_MONTHLY_DEFAULT_MONTHS,
    REPORT_MONTHLY_MAX_MONTHS,
    USER_GROUP_MEMBERS_PAGE_SIZE_MAX,
    GROUP_ADMIN_TRANSFER_TXN_PREFIX,
    GROUP_ADMIN_TRANSFER_LOG_MESSAGE,
    GROUP_ADMIN_TRANSFER_NOTE_MAX_LEN,
    GROUP_ADMIN_TRANSFER_REQUEST_ID_PATTERN,
    COMPUTING_POWER_LOG_NOTE_MAX_LEN,
)
from config.strategy import EditionStrategy, IS_COMMUNITY_EDITION
from services.system_config_batch_service import batch_update_system_configs
from services.queue_backlog import collect_queue_backlog
from services.user_group_tree import (
    GroupTreeIndex,
    build_index,
    descendant_ids,
    in_subtree,
    preorder,
)
from services.implementation_preference_cleanup import (
    cleanup_preferences_for_implementations,
    find_affected_implementations,
)
from config.model_catalog import (
    ModelScene,
    SCENE_RECOS,
    SCENE_RECOS_CONFIG_KEY,
    TRACK_QUALITY,
    TRACK_VALUE,
    get_scene_recos_merged,
    get_scene_recos_override,
    llm_canonical,
    reco_slot_payload,
)
from llm.llm_client_factory import get_available_models as get_available_llm_models

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["admin"])


def _is_runninghub_key_pool_config(config_key: str) -> bool:
    return bool(config_key) and (
        config_key.startswith('runninghub.key.')
        or config_key.startswith('runninghub.key_pool.')
    )


def _require_runninghub_key_pool_config_access(config_keys) -> None:
    """阻止社区版从通用配置 API 旁路读写商业密钥池配置。"""
    if not any(_is_runninghub_key_pool_config(key) for key in config_keys):
        return
    from task.runninghub_key_pool import is_available
    if not is_available():
        raise HTTPException(status_code=403, detail='此功能仅商业版本可用')


def _get_enterprise_admin_status() -> dict[str, object]:
    """读取 Enterprise 实际加载状态，避免仅按目录/config 误判。"""
    from utils.enterprise_loader import enterprise_loader

    return enterprise_loader.get_runtime_status()


def _is_commercial_base_license_active() -> bool:
    """commercial.base 商业能力检查（密钥池/佣金/供应商自动切换等共用）。

    跟随许可证运行时的执行模式；enterprise 缺席或注册闩锁未开恒 False。
    """
    try:
        from enterprise.services.license.runtime import (
            is_commercial_license_allowed,
        )

        return bool(is_commercial_license_allowed())
    except Exception:
        return False


def _authenticate_token(auth_token: Optional[str]) -> User:
    """
    解析 Authorization 头里的 Bearer token 并返回当前用户。

    只验证登录态、不验证角色；角色判定由 require_admin / require_group_admin
    各自负责。未登录或 token 失效时抛 401。
    """
    if not auth_token:
        raise HTTPException(status_code=401, detail="需要登录")

    # 移除 "Bearer " 前缀
    if auth_token.startswith("Bearer "):
        auth_token = auth_token[7:]

    # 验证 token 并获取用户ID
    user_id = UserTokensModel.get_user_id_by_token(auth_token)
    if not user_id:
        raise HTTPException(status_code=401, detail="无效或已过期的认证信息")

    # 获取用户信息
    user = UsersModel.get_by_id(user_id)
    if not user:
        raise HTTPException(status_code=401, detail="用户不存在")
    return user


async def require_admin(auth_token: str = Header(None, alias="Authorization")) -> User:
    """
    管理员权限校验中间件
    从 Authorization header 中获取 token，验证用户是否为管理员
    """
    user = _authenticate_token(auth_token)

    # 检查管理员权限
    if user.role != 'admin':
        raise HTTPException(status_code=403, detail="需要管理员权限")

    return user


async def require_group_admin(
    auth_token: str = Header(None, alias="Authorization")
) -> Tuple[User, Optional[int]]:
    """
    分组管理权限校验，返回 (当前用户, 管理范围根分组 id)。

    - 全局管理员（role='admin'）：范围不限，返回 None；
    - 分组管理员（users.is_group_admin=1 且有归属分组）：范围为其所在分组
      id，可管理该分组及其全部后代分组；
    - 其余用户：403。

    分组管理员只应访问分组相关接口；其他后台接口仍走 require_admin，
    不会被分组管理员身份放开。
    """
    user = await asyncio.to_thread(_authenticate_token, auth_token)

    if user.role == 'admin':
        return user, None

    scope_root = getattr(user, 'group_id', None)
    if getattr(user, 'is_group_admin', False) and scope_root is not None:
        return user, int(scope_root)

    raise HTTPException(status_code=403, detail="需要管理员权限")


@router.get("/me")
async def admin_me(auth_token: str = Header(None, alias="Authorization")):
    """
    当前登录账号的后台身份。

    前端进入 /admin 时先调它：全局管理员加载完整后台；仅分组管理员时只
    进入「用户分组」页；两者都不是返回 403（走原有的无权限处理）。
    """
    user, scope_root = await require_group_admin(auth_token)

    scope_group_name = None
    if scope_root is not None:
        group = await asyncio.to_thread(UserGroupModel.get_by_id, scope_root)
        scope_group_name = group.name if group else None

    return {
        "code": 0,
        "data": {
            "user_id": user.id,
            "is_global_admin": user.role == 'admin',
            "is_group_admin": scope_root is not None,
            "scope_group_id": scope_root,
            "scope_group_name": scope_group_name,
        },
    }


@router.get("/dashboard")
async def admin_dashboard(auth_token: str = Header(None, alias="Authorization")):
    """
    管理员仪表盘数据
    返回用户总数、最近3天活跃工作流数量
    """
    admin = await require_admin(auth_token)
    
    try:
        # 同步 pymysql 查询走 to_thread，避免阻塞事件循环（web 接口红线）
        total_users, active_users, active_workflows_3d = await asyncio.gather(
            asyncio.to_thread(UsersModel.get_total_count),
            asyncio.to_thread(UsersModel.get_active_count),
            asyncio.to_thread(VideoWorkflowModel.count_active_recent_days, days=3),
        )

        # 激活用户数上限（None=不限）：社区版为常量；商业版由注入的
        # Provider 按许可证 edition 分档（许可证不可用回落社区口径）。
        from services.registration_quota import get_max_active_users
        max_active_users = get_max_active_users()

        from task.runninghub_key_pool import is_available as is_runninghub_key_pool_available
        from services.branding import is_available as is_branding_available
        enterprise_status = _get_enterprise_admin_status()
        return {
            "code": 0,
            "data": {
                "total_users": total_users,
                "active_users": active_users,
                "max_active_users": max_active_users,
                "active_workflows_3d": active_workflows_3d,
                # UI 的运行模式必须以 Enterprise 是否完整注册为准；静态目录存在
                # 不能代表 PyArmor 和注册流程可用。
                "is_community_edition": not bool(
                    enterprise_status["registration_ready"]
                ),
                "enterprise": enterprise_status,
                "features": {
                    # 密钥池/佣金/供应商自动切换均为 commercial.base 商业能力：
                    # 许可证未激活（enforce）时前端显示锁定卡片，接口本身另有 403 守卫。
                    "runninghub_key_pool": is_runninghub_key_pool_available() and _is_commercial_base_license_active(),
                    "commission": _is_commercial_base_license_active(),
                    "vendor_auto_switch": _is_commercial_base_license_active(),
                    "commercial_license_admin": bool(
                        enterprise_status["license_control_available"]
                    ),
                    # 品牌定制：仅企业版可用。工作室版同样注入了 branding provider，
                    # 但 is_available() 在 studio license 下经严格判断返回 False，
                    # 前端据此隐藏品牌定制入口。
                    "branding": is_branding_available(),
                    # 用户模块（接口模块）：主仓能力（develop_f1214 起），
                    # 社区/商业版均可用，无商业许可证门禁。
                    "user_modules": True,
                },
            }
        }
    except Exception as e:
        logger.error(f"Failed to get admin dashboard data: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/dashboard/queues")
async def admin_dashboard_queues(auth_token: str = Header(None, alias="Authorization")):
    """
    管理员仪表盘：各调度队列积压概况。

    只读 COUNT，走 asyncio.to_thread，避免阻塞事件循环。
    单表查询失败时该卡片返回 unknown，不影响其它队列。
    """
    await require_admin(auth_token)
    try:
        data = await asyncio.to_thread(collect_queue_backlog)
        return {"code": 0, "data": data}
    except Exception as e:
        logger.error(f"Failed to get admin queue backlog: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/dashboard/monthly-active-users")
async def admin_monthly_active_users(
    year: int = Query(None),
    month: int = Query(None, ge=1, le=12),
    auth_token: str = Header(None, alias="Authorization")
):
    """
    统计月活跃用户数（间隔超过3天且消耗算力的用户）
    活跃用户定义：在指定月份内有至少2条算力消耗记录，且最早和最晚记录间隔>=3天
    """
    admin = await require_admin(auth_token)

    # 默认使用当前年月
    if year is None or month is None:
        from datetime import datetime
        now = datetime.now()
        year = year or now.year
        month = month or now.month

    try:
        count = ComputingPowerLogModel.count_monthly_active_users(year, month)
        return {
            "code": 0,
            "data": {
                "year": year,
                "month": month,
                "active_user_count": count
            }
        }
    except Exception as e:
        logger.error(f"Failed to get monthly active users: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/dashboard/model-analysis")
async def admin_model_analysis(
    days: int = Query(1, ge=1, le=30),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    auth_token: str = Header(None, alias="Authorization")
):
    """
    模型分析 - 各模型及其供应商的成功/失败统计
    按模型类型分组聚合，支持展开查看各供应商详情
    """
    await require_admin(auth_token)

    try:
        parsed_start = datetime.strptime(start_date, "%Y-%m-%d").date() if start_date else None
        parsed_end = datetime.strptime(end_date, "%Y-%m-%d").date() if end_date else None
        if parsed_start and parsed_end and parsed_start > parsed_end:
            raise HTTPException(status_code=400, detail="start_date must be earlier than or equal to end_date")

        raw_stats, raw_daily_stats = await asyncio.gather(
            asyncio.to_thread(
                ImplementationAttemptModel.get_stats,
                days=days,
                start_date=start_date,
                end_date=end_date
            ),
            asyncio.to_thread(
                ImplementationAttemptModel.get_daily_stats,
                days=days,
                start_date=start_date,
                end_date=end_date
            )
        )

        # 获取类型ID -> 名称映射
        type_name_map = UnifiedConfigRegistry.get_name_map()

        # 预置所有启用的视频类任务类型，避免新增模型后因暂无数据而在仪表盘消失
        video_categories = {
            TaskCategory.IMAGE_TO_VIDEO,
            TaskCategory.TEXT_TO_VIDEO,
            TaskCategory.DIGITAL_HUMAN,
        }
        all_video_type_ids = {
            c.id for c in UnifiedConfigRegistry.get_all_enabled()
            if c.category in video_categories or any(cat in video_categories for cat in c.categories)
        }

        # 按 type 分组（无数据的类型保留空列表，total=0）
        type_groups = {t: [] for t in all_video_type_ids}
        for row in raw_stats:
            t = row['type']
            if t not in type_groups:
                type_groups[t] = []
            type_groups[t].append(row)

        # 构建模型列表
        models = []
        for task_type, providers_raw in sorted(type_groups.items(), key=lambda x: -sum(r['total_count'] for r in x[1])):
            total = sum(r['total_count'] for r in providers_raw)
            success = sum(r['success_count'] for r in providers_raw)
            fail = sum(r['fail_count'] for r in providers_raw)
            success_rate = (success / total * 100) if total > 0 else 0.0

            # 构建供应商列表
            providers = []
            for r in sorted(providers_raw, key=lambda x: -x['total_count']):
                impl_id = r['implementation']
                impl_name = get_implementation_name(impl_id)
                if impl_name == 'unknown':
                    impl_name = f'unknown_{impl_id}'
                display_name = impl_name
                impl_config = UnifiedConfigRegistry.get_implementation(impl_name)
                if impl_config and impl_config.display_name:
                    display_name = impl_config.display_name

                providers.append({
                    'implementation': impl_id,
                    'name': impl_name,
                    'display_name': display_name,
                    'total': r['total_count'],
                    'success': r['success_count'],
                    'fail': r['fail_count'],
                    'success_rate': r['success_rate'],
                    'avg_duration_ms': r['avg_duration_ms']
                })

            models.append({
                'type': task_type,
                'name': type_name_map.get(task_type, f'未知类型({task_type})'),
                'total': total,
                'success': success,
                'fail': fail,
                'success_rate': round(success_rate, 2),
                'providers': providers
            })

        daily_groups = {}
        for row in raw_daily_stats:
            stat_date = row['date']
            if stat_date not in daily_groups:
                daily_groups[stat_date] = {
                    'date': stat_date,
                    'total': 0,
                    'success': 0,
                    'fail': 0,
                    'models': {}
                }

            day_group = daily_groups[stat_date]
            day_group['total'] += row['total_count']
            day_group['success'] += row['success_count']
            day_group['fail'] += row['fail_count']

            task_type = row['type']
            if task_type not in day_group['models']:
                day_group['models'][task_type] = {
                    'type': task_type,
                    'name': type_name_map.get(task_type, f'未知类型({task_type})'),
                    'total': 0,
                    'success': 0,
                    'fail': 0
                }
            model_group = day_group['models'][task_type]
            model_group['total'] += row['total_count']
            model_group['success'] += row['success_count']
            model_group['fail'] += row['fail_count']

        daily = []
        for day_group in sorted(daily_groups.values(), key=lambda x: x['date']):
            day_total = day_group['total']
            day_group['success_rate'] = round((day_group['success'] / day_total * 100) if day_total > 0 else 0.0, 2)
            day_group['models'] = [
                {
                    **model_group,
                    'success_rate': round((model_group['success'] / model_group['total'] * 100) if model_group['total'] > 0 else 0.0, 2)
                }
                for model_group in sorted(day_group['models'].values(), key=lambda x: -x['total'])
            ]
            daily.append(day_group)

        return {
            "code": 0,
            "data": {
                "days": days,
                "start_date": start_date,
                "end_date": end_date,
                "models": models,
                "daily": daily
            }
        }
    except HTTPException:
        raise
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format, expected YYYY-MM-DD")
    except Exception as e:
        logger.error(f"Failed to get model analysis: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/dashboard/daily-power-stats")
async def admin_daily_power_stats(
    days: int = Query(7, ge=1, le=30),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    auth_token: str = Header(None, alias="Authorization")
):
    """
    每日统计 - 各用户每日算力消耗（behavior='deduct' 聚合）
    返回每日各用户消耗算力明细，供图表与表格展示
    """
    await require_admin(auth_token)

    try:
        if not start_date or not end_date:
            end = datetime.now()
            start = end - timedelta(days=days - 1)
            start_date = start_date or start.strftime("%Y-%m-%d")
            end_date = end_date or end.strftime("%Y-%m-%d")

        parsed_start = datetime.strptime(start_date, "%Y-%m-%d").date()
        parsed_end = datetime.strptime(end_date, "%Y-%m-%d").date()
        if parsed_start > parsed_end:
            raise HTTPException(status_code=400, detail="start_date must be earlier than or equal to end_date")

        rows = await asyncio.to_thread(
            ComputingPowerLogModel.get_daily_user_power_stats,
            start_date=start_date,
            end_date=end_date
        )

        daily_groups: Dict[str, dict] = {}
        for row in rows:
            stat_date = row['stat_date']
            if isinstance(stat_date, datetime):
                stat_date = stat_date.strftime("%Y-%m-%d")
            day_group = daily_groups.get(stat_date)
            if not day_group:
                day_group = {'date': stat_date, 'total_power': 0, 'users': []}
                daily_groups[stat_date] = day_group

            power = int(row['total_power'] or 0)
            day_group['total_power'] += power
            user_id = row['user_id']
            nickname = row.get('nickname') or f'用户{user_id}'
            remark = (row.get('remark') or '').strip()
            day_group['users'].append({
                'user_id': user_id,
                'nickname': nickname,
                # 有管理员备注时优先展示备注，便于管理员识别用户
                'display_name': remark or nickname,
                'power': power,
                'count': int(row['record_count'] or 0)
            })

        daily = sorted(daily_groups.values(), key=lambda x: x['date'])
        return {
            "code": 0,
            "data": {
                "days": days,
                "start_date": start_date,
                "end_date": end_date,
                "daily": daily
            }
        }
    except HTTPException:
        raise
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format, expected YYYY-MM-DD")
    except Exception as e:
        logger.error(f"Failed to get daily power stats: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/ai-tools/timeline")
async def admin_ai_tools_timeline(
    ai_tool_id: Optional[int] = Query(None, description="ai_tools.id"),
    project_id: Optional[str] = Query(None, description="上游任务ID（Duomi 等）"),
    auth_token: str = Header(None, alias="Authorization")
):
    """
    管理员查看某任务的事件时间线（用于排查任务耗时/卡点/轮询节奏）
    支持按 ai_tool_id 或 project_id 查询，不限用户。
    """
    await require_admin(auth_token)

    if not ai_tool_id and not project_id:
        raise HTTPException(status_code=400, detail="需要提供 ai_tool_id 或 project_id")

    try:
        if project_id:
            logs = await asyncio.to_thread(AIToolsLogModel.list_by_project_id, project_id)
        else:
            logs = await asyncio.to_thread(AIToolsLogModel.list_by_ai_tool, ai_tool_id)

        # 尽量补全 ai_tool_id / project_id 便于前端展示
        resolved_ai_tool_id = ai_tool_id
        resolved_project_id = project_id
        record_status = None
        if logs:
            resolved_ai_tool_id = resolved_ai_tool_id or logs[0].ai_tool_id
            resolved_project_id = resolved_project_id or logs[0].project_id
        if resolved_ai_tool_id:
            rec = AIToolsModel.get_by_id(resolved_ai_tool_id)
            if rec:
                record_status = rec.status
                resolved_project_id = resolved_project_id or rec.project_id

        return {
            'success': True,
            'data': {
                'ai_tool_id': resolved_ai_tool_id,
                'project_id': resolved_project_id,
                'status': record_status,
                'timeline': [log.to_dict() for log in logs]
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get ai_tools timeline: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/users")
async def admin_list_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    keyword: Optional[str] = Query(None),
    status: Optional[int] = Query(None),
    role: Optional[str] = Query(None),
    auth_token: str = Header(None, alias="Authorization")
):
    """
    管理员获取用户列表
    """
    admin = await require_admin(auth_token)
    
    try:
        result = UsersModel.list_all(
            page=page,
            page_size=page_size,
            keyword=keyword,
            status=status,
            role=role
        )
        
        # 为每个用户添加算力信息
        for user in result['data']:
            power = ComputingPowerModel.get_by_user_id(user['user_id'])
            user['computing_power'] = power.computing_power if power else 0
        
        return {
            "code": 0,
            "data": result
        }
    except Exception as e:
        logger.error(f"Failed to list users: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/users/{user_id}")
async def admin_get_user(
    user_id: int = Path(...),
    auth_token: str = Header(None, alias="Authorization")
):
    """
    管理员获取用户详情
    """
    admin = await require_admin(auth_token)
    
    try:
        user = UsersModel.get_by_id(user_id)
        if not user:
            raise HTTPException(status_code=404, detail="用户不存在")
        
        user_dict = user.to_dict()
        # 管理员备注不进 to_dict（防用户侧泄漏），仅在 admin 详情路径附加
        user_dict['remark'] = user.remark

        # 添加算力信息
        power = ComputingPowerModel.get_by_user_id(user_id)
        user_dict['computing_power'] = power.computing_power if power else 0

        return {
            "code": 0,
            "data": user_dict
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get user {user_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class UpdateUserRemarkRequest(BaseModel):
    remark: str


@router.put("/users/{user_id}/remark")
async def admin_update_user_remark(
    user_id: int = Path(...),
    request: UpdateUserRemarkRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    """管理员设置用户备注（仅后台可见，用户侧接口不返回该字段）。传空串清除备注。"""
    admin = await require_admin(auth_token)
    remark = ((request.remark or '') if request is not None else '').strip()
    if len(remark) > REMARK_MAX_LEN:
        raise HTTPException(status_code=400, detail=f"备注不能超过 {REMARK_MAX_LEN} 个字符")

    try:
        target = await asyncio.to_thread(UsersModel.get_by_id, user_id)
        if not target:
            raise HTTPException(status_code=404, detail="目标用户不存在")

        await asyncio.to_thread(UsersModel.update_remark, user_id, remark)
        logger.info(f"[Admin] 用户备注变更: user={user_id} by admin={admin.id}")
        return {
            "code": 0,
            "data": {
                "target_user_id": user_id,
                "remark": remark,
            },
        }
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to update remark for user {user_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============ 用户分组（无限层级嵌套；分组管理员只管理所在分组及其后代） ============

class SaveUserGroupRequest(BaseModel):
    name: str
    remark: Optional[str] = None
    # 所属父分组；None=顶级分组（分组管理员不能创建或移动到顶级分组）
    parent_id: Optional[int] = None


def _validate_group_fields(name: str, remark: Optional[str]) -> tuple:
    """校验分组名称/备注，返回 (name, remark)；非法时抛 400"""
    name = (name or '').strip()
    remark = (remark or '').strip()
    if not name:
        raise HTTPException(status_code=400, detail="分组名称不能为空")
    if len(name) > USER_GROUP_NAME_MAX_LEN:
        raise HTTPException(status_code=400, detail=f"分组名称不能超过 {USER_GROUP_NAME_MAX_LEN} 个字符")
    if len(remark) > USER_GROUP_REMARK_MAX_LEN:
        raise HTTPException(status_code=400, detail=f"分组备注不能超过 {USER_GROUP_REMARK_MAX_LEN} 个字符")
    return name, remark


def _iso(value) -> Optional[str]:
    """datetime → ISO 字符串；已是字符串或 None 原样返回"""
    return value.isoformat() if hasattr(value, 'isoformat') else value


async def _load_group_index() -> GroupTreeIndex:
    """取全部分组（含直属成员数、直属管理员）并建树索引；分组表很小，整表加载"""
    rows = await asyncio.to_thread(UserGroupModel.list_all)
    return build_index(rows)


def _require_group_in_scope(
    index: GroupTreeIndex,
    scope_root: Optional[int],
    group_id: int,
) -> Dict:
    """分组必须存在且在调用者管理范围内，否则 404。

    范围外的分组按「不存在」处理而不是 403，避免借接口探测其他分组的 id。
    """
    if group_id not in index.by_id:
        raise HTTPException(status_code=404, detail="分组不存在")
    if scope_root is not None and not in_subtree(index, scope_root, group_id):
        raise HTTPException(status_code=404, detail="分组不存在")
    return index.by_id[group_id]


def _can_manage_admins(scope_root: Optional[int], group_id: int) -> bool:
    """能否任命/移除某分组的管理员。

    全局管理员均可；分组管理员只能动严格后代分组的，不能动所在分组
    （否则可以给自己或同组其他人加冕/摘除，绕过上级任命）。
    """
    return scope_root is None or group_id != scope_root


def _check_group_move_allowed(
    index: GroupTreeIndex,
    scope_root: Optional[int],
    group_id: int,
    new_parent_id: Optional[int],
) -> None:
    """移动分组前的范围与成环校验（不落库）。

    被移分组已由调用方确认在范围内；这里再要求其当前父分组与新父分组
    也在范围内——否则能把别处的子树搬到自己名下，或把自己的分组挂到别处。
    """
    current_parent = index.by_id[group_id].get('parent_id')
    if scope_root is not None:
        if group_id == scope_root:
            raise HTTPException(status_code=403, detail="分组管理员不能移动自己所在的分组")
        if current_parent is None or not in_subtree(index, scope_root, current_parent):
            raise HTTPException(status_code=403, detail="无权移动该分组：它的上级不在您的管理范围内")
        if new_parent_id is None:
            raise HTTPException(status_code=403, detail="分组管理员不能把分组移动到顶级")

    if new_parent_id is not None:
        if new_parent_id not in index.by_id:
            raise HTTPException(status_code=404, detail="父分组不存在")
        if scope_root is not None and not in_subtree(index, scope_root, new_parent_id):
            raise HTTPException(status_code=404, detail="父分组不存在")
        # 把 X 移到 P 下面会成环，当且仅当 P 是 X 自己或 X 的后代
        if new_parent_id == group_id or new_parent_id in descendant_ids(index, group_id):
            raise HTTPException(status_code=400, detail="不能把分组移动到自身或其子分组下")


def _group_row_for_admin(node: Dict, index: GroupTreeIndex, scope_root: Optional[int]) -> Dict:
    """分组树节点 → 列表接口输出（含含后代的成员总数）"""
    total_member_count = sum(
        int(index.by_id[gid].get('member_count') or 0)
        for gid in descendant_ids(index, node['id'], include_self=True)
    )
    return {
        'id': node['id'],
        'parent_id': node.get('parent_id'),
        'name': node['name'],
        'remark': node.get('remark'),
        'depth': node['depth'],
        'has_children': node['has_children'],
        # member_count 只算直属成员，与成员弹窗、报表口径一致
        'member_count': int(node.get('member_count') or 0),
        'total_member_count': total_member_count,
        'group_admins': node.get('group_admins') or [],
        'can_manage_admins': _can_manage_admins(scope_root, node['id']),
        'create_at': _iso(node['create_at']),
        'update_at': _iso(node['update_at']),
    }


@router.get("/user-groups")
async def admin_list_user_groups(
    auth_token: str = Header(None, alias="Authorization")
):
    """
    获取用户分组列表（先序平铺的分组树，每行带 depth）。

    全局管理员返回全部分组；分组管理员只返回其所在分组及其全部后代。
    """
    _, scope_root = await require_group_admin(auth_token)

    try:
        index = await _load_group_index()
        data = [
            _group_row_for_admin(node, index, scope_root)
            for node in preorder(index, scope_root)
        ]
        return {"code": 0, "data": data}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to list user groups: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/user-groups")
async def admin_create_user_group(
    request: SaveUserGroupRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    """创建用户分组（名称全局唯一）。parent_id 为所属父分组；None=顶级分组，仅全局管理员可用"""
    admin, scope_root = await require_group_admin(auth_token)

    if request is None:
        raise HTTPException(status_code=400, detail="缺少请求体")
    name, remark = _validate_group_fields(request.name, request.remark)
    parent_id = request.parent_id

    try:
        if scope_root is None:
            if parent_id is not None:
                parent = await asyncio.to_thread(UserGroupModel.get_by_id, parent_id)
                if not parent:
                    raise HTTPException(status_code=404, detail="父分组不存在")
        else:
            # 分组管理员只能在所管理的分组下建子组，不能另起一个顶级分组
            if parent_id is None:
                raise HTTPException(status_code=403, detail="分组管理员只能在所管理的分组下创建子分组")
            index = await _load_group_index()
            # 范围外的父分组按「不存在」处理，避免借接口探测其他分组的 id
            if parent_id not in index.by_id or not in_subtree(index, scope_root, parent_id):
                raise HTTPException(status_code=404, detail="父分组不存在")

        existing = await asyncio.to_thread(UserGroupModel.get_by_name, name)
        if existing:
            raise HTTPException(status_code=400, detail="分组名称已存在")

        group_id = await asyncio.to_thread(UserGroupModel.create, name, remark, parent_id)
        logger.info(
            f"[Admin] 用户分组创建: group={group_id} name={name} parent={parent_id} by admin={admin.id}"
        )
        return {"code": 0, "data": {"id": group_id, "name": name, "remark": remark, "parent_id": parent_id}}
    except HTTPException:
        raise
    except Exception as e:
        # 重名兜底（并发创建时 get_by_name 检查可能同时通过）
        if "Duplicate entry" in str(e):
            raise HTTPException(status_code=400, detail="分组名称已存在")
        logger.error(f"Failed to create user group '{name}': {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/user-groups/{group_id}")
async def admin_update_user_group(
    group_id: int = Path(...),
    request: SaveUserGroupRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    更新用户分组（名称/备注，可选移动父分组）。

    请求体带 parent_id 字段才会移动：传分组 id 移到其下，传 null 移到顶级
    （仅全局管理员）。移动要求被移分组、其当前父分组与新父分组都在管理
    范围内，且不能移到自身或其后代下（会成环）。
    """
    admin, scope_root = await require_group_admin(auth_token)

    if request is None:
        raise HTTPException(status_code=400, detail="缺少请求体")
    name, remark = _validate_group_fields(request.name, request.remark)
    # 用「实际出现的字段集合」区分没传 parent_id 与传了 null（移到顶级）
    moving = 'parent_id' in request.model_fields_set
    new_parent_id = request.parent_id

    try:
        index = await _load_group_index()
        group = _require_group_in_scope(index, scope_root, group_id)

        existing = await asyncio.to_thread(UserGroupModel.get_by_name, name)
        if existing and existing.id != group_id:
            raise HTTPException(status_code=400, detail="分组名称已存在")

        moved_to = group.get('parent_id')
        if moving and new_parent_id != moved_to:
            _check_group_move_allowed(index, scope_root, group_id, new_parent_id)
            # 模型层在行锁内复查一遍，兜住两个并发移动互相成环的情况
            outcome = await asyncio.to_thread(UserGroupModel.reparent, group_id, new_parent_id)
            if outcome == GROUP_REPARENT_CYCLE:
                raise HTTPException(status_code=400, detail="不能把分组移动到自身或其子分组下")
            if outcome == GROUP_REPARENT_NOT_FOUND:
                raise HTTPException(status_code=404, detail="分组不存在")
            moved_to = new_parent_id

        await asyncio.to_thread(UserGroupModel.update, group_id, name=name, remark=remark)
        logger.info(
            f"[Admin] 用户分组更新: group={group_id} name={name} "
            f"parent={group.get('parent_id')}->{moved_to} by admin={admin.id}"
        )
        return {"code": 0, "data": {"id": group_id, "name": name, "remark": remark, "parent_id": moved_to}}
    except HTTPException:
        raise
    except Exception as e:
        if "Duplicate entry" in str(e):
            raise HTTPException(status_code=400, detail="分组名称已存在")
        logger.error(f"Failed to update user group {group_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/user-groups/{group_id}")
async def admin_delete_user_group(
    group_id: int = Path(...),
    auth_token: str = Header(None, alias="Authorization")
):
    """
    删除用户分组。仍有子分组或成员时拒绝删除（400），需先移走子分组、移出成员。
    """
    admin, scope_root = await require_group_admin(auth_token)

    try:
        index = await _load_group_index()
        group = _require_group_in_scope(index, scope_root, group_id)

        outcome = await asyncio.to_thread(UserGroupModel.delete, group_id)
        if outcome == GROUP_DELETE_HAS_CHILDREN:
            raise HTTPException(status_code=400, detail="该分组下还有子分组，请先移走或删除子分组")
        if outcome == GROUP_DELETE_HAS_MEMBERS:
            raise HTTPException(status_code=400, detail="该分组内还有成员，请先移出成员")
        logger.info(f"[Admin] 用户分组删除: group={group_id} name={group['name']} by admin={admin.id}")
        return {"code": 0, "data": {"id": group_id, "deleted": outcome == GROUP_DELETE_DELETED}}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete user group {group_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/user-groups/{group_id}/members")
async def admin_list_user_group_members(
    group_id: int = Path(...),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=USER_GROUP_MEMBERS_PAGE_SIZE_MAX),
    include_descendants: bool = Query(False),
    auth_token: str = Header(None, alias="Authorization")
):
    """
    分页查看分组内用户；include_descendants=true 时连同全部后代分组的成员。

    分组管理员看到的手机号/邮箱为脱敏值：它只管分组与成员，不应拿到完整账号。
    """
    _, scope_root = await require_group_admin(auth_token)

    try:
        index = await _load_group_index()
        group = _require_group_in_scope(index, scope_root, group_id)

        group_ids = [group_id]
        if include_descendants:
            group_ids = sorted(descendant_ids(index, group_id, include_self=True))
        result = await asyncio.to_thread(UserGroupModel.list_members, group_ids, page, page_size)

        scoped = scope_root is not None
        members = []
        for row in result['data']:
            user_id = row['user_id']
            nickname = row.get('nickname') or f'用户{user_id}'
            remark = (row.get('remark') or '').strip()
            members.append({
                'user_id': user_id,
                'phone': mask_phone(row.get('phone')) if scoped else row.get('phone'),
                'email': mask_email(row.get('email')) if scoped else row.get('email'),
                'nickname': nickname,
                'remark': remark,
                # 有管理员备注时优先展示备注，便于管理员识别用户（与每日算力统计口径一致）
                'display_name': remark or nickname,
                'status': row.get('status'),
                'created_at': _iso(row['created_at']),
                'group_id': row.get('group_id'),
                'is_group_admin': bool(row.get('is_group_admin')),
            })
        return {
            "code": 0,
            "data": {
                'group_id': group_id,
                'group_name': group['name'],
                'include_descendants': include_descendants,
                'can_manage_admins': _can_manage_admins(scope_root, group_id),
                'total': result['total'],
                'page': result['page'],
                'page_size': result['page_size'],
                'members': members,
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to list members of user group {group_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class UpdateUserGroupMembershipRequest(BaseModel):
    group_id: Optional[int] = None


@router.put("/users/{user_id}/group")
async def admin_set_user_group(
    user_id: int = Path(...),
    request: UpdateUserGroupMembershipRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    把用户归入分组；group_id 为 null 表示移出分组（回到未分组）。

    分组管理员要求「用户当前归属」与「目标分组」同时在管理范围内，且不能调整
    全局管理员的归属。未分组用户不在范围内：分组管理员不能吸收未分组用户，
    也不能借本接口逐个 id 试探出全站未分组用户（按「不存在」处理）。
    用户换组时其分组管理员标记自动撤销（管理员身份绑定归属，见
    UsersModel.set_group_membership）。
    """
    admin, scope_root = await require_group_admin(auth_token)

    if request is None:
        raise HTTPException(status_code=400, detail="缺少请求体")
    group_id = request.group_id

    try:
        index = await _load_group_index()
        target = await asyncio.to_thread(UsersModel.get_by_id, user_id)
        if not target:
            raise HTTPException(status_code=404, detail="目标用户不存在")

        if group_id is not None:
            _require_group_in_scope(index, scope_root, group_id)

        if scope_root is not None:
            if target.role == 'admin':
                raise HTTPException(status_code=403, detail="无权调整全局管理员的分组")
            current_group = getattr(target, 'group_id', None)
            # 范围外的用户与未分组用户一律按「不存在」处理：既避免借接口探测其他分组的
            # 成员，也避免逐个 id 试探出全站未分组用户（分组管理员只能在自己范围内调配）
            if current_group is None or not in_subtree(index, scope_root, current_group):
                raise HTTPException(status_code=404, detail="目标用户不存在")

        await asyncio.to_thread(UsersModel.set_group_membership, user_id, group_id)
        logger.info(f"[Admin] 用户归组变更: user={user_id} group={group_id} by admin={admin.id}")
        return {
            "code": 0,
            "data": {
                "target_user_id": user_id,
                "group_id": group_id,
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to set group of user {user_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class UpdateUserGroupAdminRequest(BaseModel):
    is_group_admin: bool


@router.put("/users/{user_id}/group-admin")
async def admin_set_user_group_admin(
    user_id: int = Path(...),
    request: UpdateUserGroupAdminRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    任命 / 移除分组管理员。分组管理员只能是其所在分组的管理员（身份绑定归属）。

    全局管理员可任命任意分组（含顶级分组）的成员；分组管理员只能任命或
    移除其严格后代分组的管理员，不能动所在分组（含自己）、上级或兄弟分组。
    """
    admin, scope_root = await require_group_admin(auth_token)

    if request is None:
        raise HTTPException(status_code=400, detail="缺少请求体")

    try:
        target = await asyncio.to_thread(UsersModel.get_by_id, user_id)
        if not target:
            raise HTTPException(status_code=404, detail="目标用户不存在")

        target_group = getattr(target, 'group_id', None)

        if scope_root is not None:
            if target.role == 'admin':
                raise HTTPException(status_code=403, detail="无权调整全局管理员")
            index = await _load_group_index()
            # 未分组与范围外的用户一律按「不存在」处理：范围校验必须排在下面的
            # 「未分组不能设为分组管理员」之前，否则 400/403 的差异就是未分组用户的探测通道
            if target_group is None or not in_subtree(index, scope_root, target_group):
                raise HTTPException(status_code=404, detail="目标用户不存在")
            if not _can_manage_admins(scope_root, target_group):
                raise HTTPException(status_code=403, detail="只能任命或移除所管理分组下级分组的管理员")

        if request.is_group_admin and target_group is None:
            raise HTTPException(status_code=400, detail="未分组用户不能设为分组管理员，请先为其设置分组")

        affected = await asyncio.to_thread(
            UsersModel.set_group_admin_flag, user_id, request.is_group_admin
        )
        if request.is_group_admin and not affected:
            # get_by_id 与更新之间用户被移出了分组
            raise HTTPException(status_code=400, detail="未分组用户不能设为分组管理员，请先为其设置分组")
        logger.info(
            f"[Admin] 分组管理员变更: user={user_id} group={target_group} "
            f"is_group_admin={request.is_group_admin} by admin={admin.id}"
        )
        return {
            "code": 0,
            "data": {
                "target_user_id": user_id,
                "group_id": target_group,
                "is_group_admin": request.is_group_admin,
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to set group admin flag of user {user_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/user-groups/{group_id}/member-candidates")
async def admin_list_user_group_member_candidates(
    group_id: int = Path(...),
    keyword: Optional[str] = Query(None, max_length=100),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=USER_GROUP_MEMBERS_PAGE_SIZE_MAX),
    auth_token: str = Header(None, alias="Authorization")
):
    """
    可加入该分组的候选用户（不含已在本组的），供「添加成员」搜索。

    全局管理员可把任何用户加入（含未分组用户）；分组管理员只能看到其管理
    范围内（所在分组及全部后代分组）的用户，手机号/邮箱脱敏、不匹配管理员
    备注。未分组用户一律不可见：分组管理员不能枚举全站未分组用户。
    """
    _, scope_root = await require_group_admin(auth_token)

    try:
        index = await _load_group_index()
        _require_group_in_scope(index, scope_root, group_id)

        scoped = scope_root is not None
        allowed_group_ids = None
        if scoped:
            allowed_group_ids = sorted(descendant_ids(index, scope_root, include_self=True))
        result = await asyncio.to_thread(
            UserGroupModel.list_member_candidates,
            group_id,
            allowed_group_ids,
            keyword=((keyword or '').strip() or None),
            search_remark=not scoped,
            exclude_global_admins=scoped,
            page=page,
            page_size=page_size,
        )

        candidates = []
        for row in result['data']:
            user_id = row['user_id']
            current_group_id = row.get('group_id')
            nickname = row.get('nickname') or f'用户{user_id}'
            # 分组管理员只看得到范围内的人（未分组用户不会出现在这里）；仍保留「无归属
            # 就不给备注」的兜底，避免将来放宽候选范围时漏掉这层保护
            remark = (row.get('remark') or '').strip() if current_group_id is not None else ''
            current_group = index.by_id.get(current_group_id)
            candidates.append({
                'user_id': user_id,
                'display_name': remark or nickname,
                'phone': mask_phone(row.get('phone')) if scoped else row.get('phone'),
                'email': mask_email(row.get('email')) if scoped else row.get('email'),
                'current_group_id': current_group_id,
                'current_group_name': current_group['name'] if current_group else None,
                'is_group_admin': bool(row.get('is_group_admin')),
            })
        return {
            "code": 0,
            "data": {
                'group_id': group_id,
                'total': result['total'],
                'page': result['page'],
                'page_size': result['page_size'],
                'candidates': candidates,
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to list member candidates of user group {group_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/members")
async def admin_list_scope_members(
    keyword: Optional[str] = Query(None, max_length=100),
    group_id: Optional[int] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=USER_GROUP_MEMBERS_PAGE_SIZE_MAX),
    auth_token: str = Header(None, alias="Authorization")
):
    """
    调用者管理范围内的成员平铺列表（分组管理员后台「用户管理 → 成员」页签）。

    分组管理员：所在分组及其全部后代分组的成员，手机号 / 邮箱脱敏，搜索不匹配
    管理员备注（与候选搜索同口径）；group_id 可再筛选到范围内的某个分组。
    全局管理员：全部用户（界面未使用，仅保证语义完整）。
    每行带当前算力余额 computing_power，data.my_power 是调用者自己的余额（分组管理员
    「分配算力」从自己的余额转出，界面需要显示还能分多少）。
    只读：成员的归属与管理员标记仍只能经分组相关的写接口调整。
    """
    admin, scope_root = await require_group_admin(auth_token)

    try:
        index = await _load_group_index()
        scoped = scope_root is not None
        group_ids = None
        if scoped:
            group_ids = sorted(descendant_ids(index, scope_root, include_self=True))
        if group_id is not None:
            _require_group_in_scope(index, scope_root, group_id)
            group_ids = [group_id]

        result = await asyncio.to_thread(
            UserGroupModel.search_members,
            group_ids,
            keyword=((keyword or '').strip() or None),
            search_remark=not scoped,
            page=page,
            page_size=page_size,
        )
        my_power = await asyncio.to_thread(ComputingPowerModel.get_by_user_id, admin.id)

        members = []
        for row in result['data']:
            user_id = row['user_id']
            nickname = row.get('nickname') or f'用户{user_id}'
            remark = (row.get('remark') or '').strip()
            member_group_id = row.get('group_id')
            is_global_admin = row.get('role') == 'admin'
            members.append({
                'user_id': user_id,
                'phone': mask_phone(row.get('phone')) if scoped else row.get('phone'),
                'email': mask_email(row.get('email')) if scoped else row.get('email'),
                'nickname': nickname,
                'remark': remark,
                # 有管理员备注时优先展示备注，便于管理员识别用户（与分组成员弹窗口径一致）
                'display_name': remark or nickname,
                'status': row.get('status'),
                'created_at': _iso(row['created_at']),
                'group_id': member_group_id,
                'group_name': row.get('group_name'),
                'is_group_admin': bool(row.get('is_group_admin')),
                'is_global_admin': is_global_admin,
                # 当前算力余额；没有算力记录的用户按 0 处理
                'computing_power': int(row.get('computing_power') or 0),
                # 所在分组就是管理范围的根时，分组管理员不能任命 / 移除它的管理员
                'can_manage_admins': _can_manage_admins(scope_root, member_group_id) and not is_global_admin,
            })
        return {
            "code": 0,
            "data": {
                'scope_group_id': scope_root,
                'my_power': int(my_power.computing_power or 0) if my_power else 0,
                'total': result['total'],
                'page': result['page'],
                'page_size': result['page_size'],
                'members': members,
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to list members in admin scope: {e}")
        raise HTTPException(status_code=500, detail=str(e))


def _power_transfer_display(user_id: int, nickname: Optional[str], remark: Optional[str]) -> str:
    """流水备注里对用户的称呼：备注优先、其次昵称、最后「用户{id}」（与成员列表的 display_name 一致）"""
    return (remark or '').strip() or (nickname or '').strip() or f'用户{user_id}'


class GroupAdminPowerTransferRequest(BaseModel):
    amount: int
    # 前端每次打开分配弹窗生成一次，失败重试沿用：同一请求号只会到账一次
    request_id: str
    note: Optional[str] = None


@router.post("/members/{user_id}/power-transfer")
async def admin_transfer_power_to_member(
    user_id: int = Path(...),
    request: GroupAdminPowerTransferRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    把调用者自己账户里的算力分给管理范围内的成员（分组管理员「用户管理 → 成员」页签）。

    1:1 实时到账：调用者扣多少、成员加多少，不凭空发放，到账后不可撤回。
    同一 request_id 重复提交返回 409（幂等）；余额不足返回 400 且不写任何数据。
    分组管理员只能分给所在分组及其全部后代分组的成员；全局管理员的范围是全部用户
    （界面未使用，全局管理员的「调整算力」仍是原接口）。
    """
    admin, scope_root = await require_group_admin(auth_token)

    if request is None:
        raise HTTPException(status_code=400, detail="缺少请求体")
    amount = request.amount
    if amount <= 0:
        raise HTTPException(status_code=400, detail="分配数量必须为正整数")
    if user_id == admin.id:
        raise HTTPException(status_code=400, detail="不能给自己分配算力")
    request_id = request.request_id or ''
    if not re.fullmatch(GROUP_ADMIN_TRANSFER_REQUEST_ID_PATTERN, request_id):
        raise HTTPException(status_code=400, detail="无效的请求号")
    note = (request.note or '').strip()
    if len(note) > GROUP_ADMIN_TRANSFER_NOTE_MAX_LEN:
        raise HTTPException(
            status_code=400, detail=f"备注不能超过 {GROUP_ADMIN_TRANSFER_NOTE_MAX_LEN} 个字符"
        )

    try:
        index = await _load_group_index()
        target = await asyncio.to_thread(UsersModel.get_by_id, user_id)
        target_group = getattr(target, 'group_id', None) if target else None
        # 范围外的用户按「不存在」处理，避免借接口探测其他分组的人
        if not target or not (scope_root is None or in_subtree(index, scope_root, target_group)):
            raise HTTPException(status_code=404, detail="成员不存在或不在管理范围内")

        target_name = _power_transfer_display(user_id, target.nickname, target.remark)
        admin_name = _power_transfer_display(admin.id, admin.nickname, getattr(admin, 'remark', ''))
        target_group_name = index.by_id[target_group]['name'] if target_group in index.by_id else ''
        # 给接收方的备注写明来自谁：分组管理员带所在分组；全局管理员没有所在分组
        if scope_root in index.by_id:
            to_note = f"来自分组管理员 {admin_name}（UID {admin.id}，分组「{index.by_id[scope_root]['name']}」）"
        elif scope_root is None:
            to_note = f"来自管理员 {admin_name}（UID {admin.id}）"
        else:
            to_note = f"来自分组管理员 {admin_name}（UID {admin.id}）"
        result = await asyncio.to_thread(
            ComputingPowerModel.transfer_between_users,
            from_user_id=admin.id,
            to_user_id=user_id,
            amount=amount,
            transaction_id=f"{GROUP_ADMIN_TRANSFER_TXN_PREFIX}_{request_id}",
            message=GROUP_ADMIN_TRANSFER_LOG_MESSAGE,
            from_note=(
                f"分给 {target_name}（UID {user_id}，分组「{target_group_name}」）"
                + (f"｜{note}" if note else "")
            )[:COMPUTING_POWER_LOG_NOTE_MAX_LEN],
            to_note=to_note[:COMPUTING_POWER_LOG_NOTE_MAX_LEN],
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to transfer power: admin={admin.id} -> user={user_id} amount={amount}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

    if result.get('already_processed'):
        raise HTTPException(status_code=409, detail=result.get('message') or "该分配已处理")
    if not result.get('success'):
        raise HTTPException(status_code=400, detail=result.get('message') or "算力分配失败")

    logger.info(
        f"[GroupAdmin] 算力分配: scope={scope_root} admin={admin.id} -> user={user_id} "
        f"amount={amount} request_id={request_id}"
    )
    return {"code": 0, "message": "算力分配成功", "data": result.get('data', {})}


# ============ 报表：月度分组算力消耗汇总 + 组内用户下钻 ============

def _validate_month_str(value: str, field: str) -> str:
    """校验 YYYY-MM 格式并返回原值；非法时抛 400"""
    try:
        datetime.strptime(value, "%Y-%m")
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail=f"{field} 格式必须为 YYYY-MM")
    return value


def _month_range(start_month: Optional[str], end_month: Optional[str]) -> tuple:
    """解析月份范围：缺省端补默认值（end 缺省取当月，start 缺省取 end 前 N-1 个月）；
    再统一校验格式、顺序与跨度"""
    if not end_month:
        end_month = datetime.now().strftime("%Y-%m")
    if not start_month:
        # 以 end_month 为基准往前推 REPORT_MONTHLY_DEFAULT_MONTHS-1 个月
        # （逐月回退：当月 1 号减一天落到上月，再取 1 号，跨年自动回退）
        start_dt = datetime.strptime(end_month, "%Y-%m")
        for _ in range(REPORT_MONTHLY_DEFAULT_MONTHS - 1):
            start_dt = (start_dt.replace(day=1) - timedelta(days=1)).replace(day=1)
        start_month = start_dt.strftime("%Y-%m")

    _validate_month_str(start_month, "start_month")
    _validate_month_str(end_month, "end_month")

    start_dt = datetime.strptime(start_month, "%Y-%m")
    end_dt = datetime.strptime(end_month, "%Y-%m")
    if start_dt > end_dt:
        raise HTTPException(status_code=400, detail="start_month 不能晚于 end_month")

    months_span = (end_dt.year - start_dt.year) * 12 + (end_dt.month - start_dt.month) + 1
    if months_span > REPORT_MONTHLY_MAX_MONTHS:
        raise HTTPException(
            status_code=400,
            detail=f"查询范围最大支持 {REPORT_MONTHLY_MAX_MONTHS} 个月"
        )
    return start_month, end_month


@router.get("/reports/monthly-group-power")
async def admin_report_monthly_group_power(
    start_month: Optional[str] = Query(None),
    end_month: Optional[str] = Query(None),
    auth_token: str = Header(None, alias="Authorization")
):
    """
    月度分组算力消耗汇总（behavior='deduct'）
    返回区间内每个月各分组的消耗总和；未分组用户计入 group_id=0 的"未分组"桶
    """
    await require_admin(auth_token)

    try:
        start_month, end_month = _month_range(start_month, end_month)

        rows = await asyncio.to_thread(
            ComputingPowerLogModel.get_monthly_group_power_stats,
            start_month=start_month,
            end_month=end_month
        )

        month_groups: Dict[str, dict] = {}
        for row in rows:
            stat_month = row['stat_month']
            month_group = month_groups.get(stat_month)
            if not month_group:
                month_group = {'month': stat_month, 'total_power': 0, 'groups': []}
                month_groups[stat_month] = month_group

            power = int(row['total_power'] or 0)
            month_group['total_power'] += power
            group_id = int(row['group_id'] or 0)
            month_group['groups'].append({
                'group_id': group_id,
                # group_id=0 为"未分组"虚拟桶
                'group_name': row.get('group_name') or ('未分组' if group_id == REPORT_UNGROUPED_GROUP_ID else f'分组{group_id}'),
                'total_power': power,
                'record_count': int(row['record_count'] or 0),
                'user_count': int(row['user_count'] or 0),
            })

        # 每月分组按消耗降序，未分组桶保持按其消耗参与排序
        months = sorted(month_groups.values(), key=lambda x: x['month'])
        for m in months:
            m['groups'].sort(key=lambda g: g['total_power'], reverse=True)

        return {
            "code": 0,
            "data": {
                "start_month": start_month,
                "end_month": end_month,
                "months": months,
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get monthly group power report: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/reports/monthly-group-power/detail")
async def admin_report_monthly_group_power_detail(
    month: str = Query(...),
    group_id: int = Query(REPORT_UNGROUPED_GROUP_ID),
    auth_token: str = Header(None, alias="Authorization")
):
    """
    月度分组报表下钻：指定月份、指定分组内各用户的算力消耗明细。
    group_id=0 表示"未分组"桶；组内零消耗用户也返回（power=0）。
    """
    await require_admin(auth_token)

    try:
        _validate_month_str(month, "month")

        group_name = '未分组'
        dao_group_id: Optional[int] = None
        if group_id != REPORT_UNGROUPED_GROUP_ID:
            group = await asyncio.to_thread(UserGroupModel.get_by_id, group_id)
            if not group:
                raise HTTPException(status_code=404, detail="分组不存在")
            group_name = group.name
            dao_group_id = group_id

        rows = await asyncio.to_thread(
            ComputingPowerLogModel.get_monthly_group_user_power_stats,
            month,
            dao_group_id
        )

        users = []
        for row in rows:
            user_id = row['user_id']
            nickname = row.get('nickname') or f'用户{user_id}'
            remark = (row.get('remark') or '').strip()
            users.append({
                'user_id': user_id,
                'nickname': nickname,
                'remark': remark,
                'display_name': remark or nickname,
                'power': int(row['total_power'] or 0),
                'record_count': int(row['record_count'] or 0),
            })

        total_power = sum(u['power'] for u in users)
        return {
            "code": 0,
            "data": {
                "month": month,
                "group_id": group_id,
                "group_name": group_name,
                "total_power": total_power,
                "users": users,
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get monthly group power detail (month={month}, group_id={group_id}): {e}")
        raise HTTPException(status_code=500, detail=str(e))


class UpdateUserStatusRequest(BaseModel):
    status: int


@router.put("/users/{user_id}/status")
async def admin_update_user_status(
    user_id: int = Path(...),
    request: UpdateUserStatusRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    管理员更新用户状态（0-禁用, 1-正常, 2-待审核）
    禁用/待审核用户时会自动删除其所有 token，强制登出
    将用户置为正常（审核通过/重新启用）时校验激活用户数配额
    管理员不能将自己置为禁用或待审核（会失去重新登录入口）
    """
    admin = await require_admin(auth_token)

    if request.status not in (UserStatus.DISABLED, UserStatus.NORMAL, UserStatus.PENDING):
        raise HTTPException(status_code=400, detail="无效的用户状态值（仅允许 0-禁用, 1-正常, 2-待审核）")

    # 禁止管理员禁用自己或将自己设为待审核（登录拒绝 status!=1 的账号，
    # 置为禁用/待审核后将失去重新登录入口）
    if user_id == admin.id and request.status in (UserStatus.DISABLED, UserStatus.PENDING):
        raise HTTPException(status_code=400, detail="不能禁用自己或将自己设为待审核")

    try:
        user = await asyncio.to_thread(UsersModel.get_by_id, user_id)
        if not user:
            raise HTTPException(status_code=404, detail="用户不存在")

        # 激活用户数配额：用户从不活跃状态（禁用/待审核）转为正常时校验
        # （禁用用户不计入配额，管理员可通过禁用释放名额）
        if request.status == UserStatus.NORMAL and user.status != UserStatus.NORMAL:
            from services.registration_quota import check_allowed
            active_count = await asyncio.to_thread(UsersModel.get_active_count)
            allowed, quota_msg = check_allowed(active_count)
            if not allowed:
                logger.warning(
                    "用户 %s 启用被拒绝（激活用户数配额限制）- 当前激活数: %s",
                    user_id,
                    active_count,
                )
                raise HTTPException(status_code=400, detail=quota_msg)

        # 更新用户状态
        await asyncio.to_thread(UsersModel.update_status, user_id, request.status)

        # 禁用/待审核都吊销全部 token 强制登出：两者均不计入激活配额，
        # 保留 token 会出现"不占名额但仍可调用接口"的口径漏洞
        if request.status in (UserStatus.DISABLED, UserStatus.PENDING):
            try:
                await asyncio.to_thread(UserTokensModel.delete_by_user_id, user_id)
                logger.info(f"Deleted all tokens for user {user_id} (status={request.status})")
            except Exception as e:
                logger.error(f"Failed to delete tokens for user {user_id}: {e}")
                # 不影响主流程，继续执行
        
        return {
            "code": 0,
            "message": "状态更新成功"
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update user {user_id} status: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class UpdateUserRoleRequest(BaseModel):
    role: str


@router.put("/users/{user_id}/role")
async def admin_update_user_role(
    user_id: int = Path(...),
    request: UpdateUserRoleRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    管理员更新用户角色（user/admin）
    """
    admin = await require_admin(auth_token)
    
    # 禁止管理员降级自己
    if user_id == admin.id and request.role != 'admin':
        raise HTTPException(status_code=400, detail="不能降级自己的权限")
    
    if request.role not in ('user', 'admin'):
        raise HTTPException(status_code=400, detail="无效的角色")
    
    try:
        user = UsersModel.get_by_id(user_id)
        if not user:
            raise HTTPException(status_code=404, detail="用户不存在")
        
        UsersModel.update_role(user_id, request.role)
        
        return {
            "code": 0,
            "message": "角色更新成功"
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update user {user_id} role: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class AdjustPowerRequest(BaseModel):
    amount: int
    reason: str


@router.post("/users/{user_id}/power")
async def admin_adjust_user_power(
    user_id: int = Path(...),
    request: AdjustPowerRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    管理员调整用户算力
    amount: 正数增加，负数扣减
    """
    admin = await require_admin(auth_token)
    
    if not request.reason or not request.reason.strip():
        raise HTTPException(status_code=400, detail="请填写调整原因")
    
    try:
        user = UsersModel.get_by_id(user_id)
        if not user:
            raise HTTPException(status_code=404, detail="用户不存在")
        
        old_power, new_power = ComputingPowerModel.admin_adjust(
            user_id=user_id,
            amount=request.amount,
            reason=f"管理员({admin.phone})调整: {request.reason}"
        )
        
        return {
            "code": 0,
            "message": "算力调整成功",
            "data": {
                "old_power": old_power,
                "new_power": new_power
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to adjust user {user_id} power: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class SetZJTTokenRequest(BaseModel):
    enabled: bool


class AssetQuotaRequest(BaseModel):
    """资产库容量配额设置（字节；0=不限制）"""
    quota_bytes: int = -1


@router.get("/asset-library/config")
async def admin_get_asset_library_config(
    auth_token: str = Header(None, alias="Authorization")
):
    """管理员读取资产库功能配置（开关/总容量GB/全员可用）与全站用量"""
    await require_admin(auth_token)
    try:
        from services import asset_library_service as asset_svc
        cfg = await asyncio.to_thread(asset_svc.get_feature_config)
        used = await asyncio.to_thread(asset_svc.total_used_bytes)
        return {
            "code": 0,
            "data": {
                "enabled": cfg["enabled"],
                "allow_all_users": cfg["allow_all_users"],
                # 保留 4 位小数（~0.1MB 精度）：管理界面以 MB 滑块展示（10MB~1GB），
                # 2 位小数在 MB 级配置（如 0.0098GB）下回读误差可达 ±2MB
                "total_quota_gb": round(cfg["total_quota_bytes"] / (1024 ** 3), 4),
                "used_bytes": used,
            }
        }
    except Exception as e:
        logger.error(f"Failed to get asset library config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class AssetLibraryConfigRequest(BaseModel):
    enabled: bool
    allow_all_users: bool
    total_quota_gb: float = 0  # 0=不限


@router.put("/asset-library/config")
async def admin_set_asset_library_config(
    request: AssetLibraryConfigRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    """管理员设置资产库功能配置（写入 system_config，热生效）"""
    admin = await require_admin(auth_token)
    if not request:
        raise HTTPException(status_code=400, detail="请求体不能为空")
    if request.total_quota_gb < 0:
        raise HTTPException(status_code=400, detail="总容量必须是非负数（0=不限）")
    try:
        from model.system_config import SystemConfigModel
        from config.config_util import get_current_env, invalidate_dynamic_cache
        from config.constant import AssetLibraryConstants as ALC

        env = get_current_env()
        items = [
            (ALC.CONFIG_KEY_ENABLED, 'bool', '1' if request.enabled else '0', '资产库功能开关'),
            (ALC.CONFIG_KEY_ALLOW_ALL_USERS, 'bool', '1' if request.allow_all_users else '0', '所有用户可用资产库（关闭则逐用户开启）'),
            # system_config.value_type 枚举为 string/int/float/bool/json，无 'number'
            (ALC.CONFIG_KEY_TOTAL_QUOTA_GB, 'float', str(request.total_quota_gb), '资产库总磁盘上限（GB，0=不限）'),
        ]
        for key, vtype, value, desc in items:
            await asyncio.to_thread(
                SystemConfigModel.upsert,
                env=env,
                config_key=f"{ALC.CONFIG_NAMESPACE}.{key}",
                config_value=value,
                value_type=vtype,
                description=desc,
                editable=1,
                updated_by=admin.id,
            )
            await asyncio.to_thread(invalidate_dynamic_cache, f"{ALC.CONFIG_NAMESPACE}.{key}")
        return {"code": 0, "message": "资产库配置已保存"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to set asset library config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class AssetPermissionRequest(BaseModel):
    enabled: bool


@router.put("/users/{user_id}/asset-permission")
async def admin_set_user_asset_permission(
    user_id: int = Path(...),
    request: AssetPermissionRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    """管理员逐用户开启/关闭资产库使用权限（allow_all_users 关闭时生效）"""
    await require_admin(auth_token)
    if not request:
        raise HTTPException(status_code=400, detail="请求体不能为空")
    try:
        from model.asset_library_quota import AssetLibraryQuotaModel
        user = await asyncio.to_thread(UsersModel.get_by_id, user_id)
        if not user:
            raise HTTPException(status_code=404, detail="用户不存在")
        await asyncio.to_thread(AssetLibraryQuotaModel.set_enabled, user_id, request.enabled)
        return {"code": 0, "message": "已更新", "data": {"user_id": user_id, "enabled": request.enabled}}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to set asset permission for user {user_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/users/{user_id}/asset-quota")
async def admin_get_user_asset_quota(
    user_id: int = Path(...),
    auth_token: str = Header(None, alias="Authorization")
):
    """管理员查询用户资产库容量配额与使用情况"""
    await require_admin(auth_token)
    try:
        from services import asset_library_service as asset_svc
        from model.asset_library_quota import AssetLibraryQuotaModel
        user = await asyncio.to_thread(UsersModel.get_by_id, user_id)
        if not user:
            raise HTTPException(status_code=404, detail="用户不存在")
        quota = await asyncio.to_thread(asset_svc.get_quota, user_id)
        assets = await asyncio.to_thread(asset_svc.list_user_assets_for_admin, user_id, limit=1)
        enabled = await asyncio.to_thread(AssetLibraryQuotaModel.is_enabled, user_id)
        return {
            "code": 0,
            "data": {
                "user_id": user_id,
                "quota_bytes": quota["quota_bytes"],
                "used_bytes": quota["used_bytes"],
                "asset_count": assets["total"],
                "enabled": enabled,
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get asset quota for user {user_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/users/{user_id}/asset-quota")
async def admin_set_user_asset_quota(
    user_id: int = Path(...),
    request: AssetQuotaRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    """管理员设置用户资产库容量上限（quota_bytes=0 表示不限制）"""
    await require_admin(auth_token)
    if not request or request.quota_bytes < 0:
        raise HTTPException(status_code=400, detail="quota_bytes 必须是非负整数（0=不限制）")
    try:
        from model.asset_library_quota import AssetLibraryQuotaModel
        user = await asyncio.to_thread(UsersModel.get_by_id, user_id)
        if not user:
            raise HTTPException(status_code=404, detail="用户不存在")
        old = await asyncio.to_thread(AssetLibraryQuotaModel.get_by_user, user_id) or {}
        await asyncio.to_thread(AssetLibraryQuotaModel.set_quota, user_id, request.quota_bytes)
        new = await asyncio.to_thread(AssetLibraryQuotaModel.get_by_user, user_id) or {}
        return {
            "code": 0,
            "message": "资产库容量设置成功",
            "data": {
                "old_quota_bytes": old.get("quota_bytes", 0),
                "new_quota_bytes": new.get("quota_bytes", 0),
                "used_bytes": new.get("used_bytes", 0),
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to set asset quota for user {user_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/asset-library/assets")
async def admin_list_user_assets(
    user_id: int = Query(..., description="按用户筛选"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    auth_token: str = Header(None, alias="Authorization")
):
    """管理员按用户列出资产库资产（清除入口）"""
    await require_admin(auth_token)
    try:
        from services import asset_library_service as asset_svc
        user = await asyncio.to_thread(UsersModel.get_by_id, user_id)
        if not user:
            raise HTTPException(status_code=404, detail="用户不存在")
        result = await asyncio.to_thread(
            asset_svc.list_user_assets_for_admin,
            user_id,
            limit=page_size,
            offset=(page - 1) * page_size,
        )
        return {"code": 0, "data": result}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to list assets for user {user_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class SetZJTTokenExpireRequest(BaseModel):
    expire_at: Optional[str]  # 过期时间 ISO格式字符串，null表示永不过期


@router.put("/users/{user_id}/zjt-token")
async def admin_set_user_zjt_token(
    user_id: int = Path(...),
    request: SetZJTTokenRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    管理员设置用户智剧通Token启用状态（仅商业版）
    """
    from config.strategy.edition_strategy import IS_COMMUNITY_EDITION
    if IS_COMMUNITY_EDITION:
        raise HTTPException(status_code=403, detail="此功能仅商业版本可用")

    admin = await require_admin(auth_token)

    try:
        user = UsersModel.get_by_id(user_id)
        if not user:
            raise HTTPException(status_code=404, detail="用户不存在")

        UsersModel.set_zjt_token_enabled(user_id, request.enabled)

        message = "已启用智剧通Token" if request.enabled else "已禁用智剧通Token"
        logger.info(
            "Admin %s set user %s zjt_token_enabled to %s",
            mask_phone(admin.phone),
            user_id,
            request.enabled,
        )

        return {
            "code": 0,
            "message": message
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to set user {user_id} zjt_token_enabled: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/users/{user_id}/zjt-token")
async def admin_get_user_zjt_token(
    user_id: int = Path(...),
    auth_token: str = Header(None, alias="Authorization")
):
    """
    获取用户智剧通Token配置（仅商业版）
    """
    from config.strategy.edition_strategy import IS_COMMUNITY_EDITION
    if IS_COMMUNITY_EDITION:
        raise HTTPException(status_code=403, detail="此功能仅商业版本可用")

    await require_admin(auth_token)

    try:
        user = UsersModel.get_by_id(user_id)
        if not user:
            raise HTTPException(status_code=404, detail="用户不存在")

        return {
            "code": 0,
            "data": {
                "zjt_token_enabled": UsersModel.get_zjt_token_enabled(user_id),
                "zjt_token_expire_at": UsersModel.get_zjt_token_expire_at(user_id)
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get user {user_id} zjt token config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/users/{user_id}/zjt-token-expire")
async def admin_set_user_zjt_token_expire(
    user_id: int = Path(...),
    request: SetZJTTokenExpireRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    管理员设置用户智剧通Token过期时间（仅商业版）
    expire_at: 过期时间 ISO格式字符串，null表示永不过期
    """
    from config.strategy.edition_strategy import IS_COMMUNITY_EDITION
    if IS_COMMUNITY_EDITION:
        raise HTTPException(status_code=403, detail="此功能仅商业版本可用")

    admin = await require_admin(auth_token)

    try:
        user = UsersModel.get_by_id(user_id)
        if not user:
            raise HTTPException(status_code=404, detail="用户不存在")

        expire_at = None
        message = "智剧通Token已设置为永不过期"

        if request.expire_at:
            # 解析日期字符串
            from datetime import datetime
            try:
                expire_at = datetime.strptime(request.expire_at, "%Y-%m-%d")
                # 设置为当天 23:59:59
                expire_at = expire_at.replace(hour=23, minute=59, second=59)
                message = f"智剧通Token过期时间已调整为 {request.expire_at}"
            except ValueError:
                raise HTTPException(status_code=400, detail="日期格式错误，请使用 YYYY-MM-DD 格式")

        UsersModel.set_zjt_token_expire_at(user_id, expire_at)
        logger.info(
            "Admin %s set user %s zjt_token_expire_at to %s",
            mask_phone(admin.phone),
            user_id,
            expire_at,
        )

        return {
            "code": 0,
            "message": message
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to set user {user_id} zjt_token_expire_at: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ==================== 系统配置管理 API ====================


@router.get("/config")
async def admin_list_configs(
    keyword: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    auth_token: str = Header(None, alias="Authorization")
):
    """
    获取系统配置列表
    """
    admin = await require_admin(auth_token)
    env = get_current_env()
    
    try:
        result = SystemConfigModel.search(
            env=env,
            keyword=keyword,
            page=page,
            page_size=page_size
        )

        from task.runninghub_key_pool import is_available as is_key_pool_available
        if not is_key_pool_available():
            result['data'] = [
                config for config in result['data']
                if not _is_runninghub_key_pool_config(config.get('config_key', ''))
            ]
        
        # 敏感配置在列表中脱敏显示
        for config in result['data']:
            if config['is_sensitive']:
                config['config_value'] = SystemConfigModel.mask_sensitive_value(
                    str(config['config_value']) if config['config_value'] else ''
                )
        
        return {
            "code": 0,
            "data": result
        }
    except Exception as e:
        logger.error(f"Failed to list configs: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/config/raw")
async def admin_get_config_raw_value(
    key: str = Query(..., description="配置键"),
    auth_token: str = Header(None, alias="Authorization")
):
    """
    获取配置的完整值（不脱敏），用于查看敏感配置
    """
    admin = await require_admin(auth_token)
    _require_runninghub_key_pool_config_access([key])
    env = get_current_env()
    
    try:
        config = SystemConfigModel.get_by_key(env, key)
        if not config:
            raise HTTPException(status_code=404, detail="配置不存在")
        
        return {
            "code": 0,
            "data": {
                "config_key": config.config_key,
                "config_value": config.config_value
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get raw config {key}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/config/quick-configs")
async def admin_get_quick_configs(
    auth_token: str = Header(None, alias="Authorization")
):
    """
    获取快速配置项列表
    返回需要在快速配置弹窗中显示的配置项
    """
    await require_admin(auth_token)
    
    from config.default_configs import get_quick_configs
    configs = get_quick_configs()
    
    return {
        "code": 0,
        "message": "获取成功",
        "data": {
            "configs": configs
        }
    }


@router.get("/config/{config_key:path}")
async def admin_get_config(
    config_key: str = Path(...),
    auth_token: str = Header(None, alias="Authorization")
):
    """
    获取单个配置详情（包含修改历史）
    """
    admin = await require_admin(auth_token)
    _require_runninghub_key_pool_config_access([config_key])
    env = get_current_env()
    
    try:
        config = SystemConfigModel.get_by_key(env, config_key)
        if not config:
            raise HTTPException(status_code=404, detail="配置不存在")
        
        config_dict = config.to_dict()
        
        # 敏感配置脱敏显示
        if config.is_sensitive:
            config_dict['config_value'] = config.get_display_value()
        
        # 获取修改历史
        histories = SystemConfigHistoryModel.get_by_key(env, config_key, limit=10)
        config_dict['history'] = [h.to_dict() for h in histories]
        
        return {
            "code": 0,
            "data": config_dict
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get config {config_key}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class BatchConfigItem(BaseModel):
    key: str
    value: str


class BatchConfigRequest(BaseModel):
    configs: List[BatchConfigItem]


@router.put("/config/batch")
async def admin_batch_update_configs(
    request: BatchConfigRequest,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    批量更新配置值
    用于快速配置功能，一次性更新多个配置项
    """
    admin = await require_admin(auth_token)
    env = get_current_env()
    
    if not request.configs:
        raise HTTPException(status_code=400, detail="配置列表不能为空")
    if len(request.configs) > ADMIN_CONFIG_BATCH_MAX_ITEMS:
        raise HTTPException(
            status_code=400,
            detail=f"单次最多更新 {ADMIN_CONFIG_BATCH_MAX_ITEMS} 条配置",
        )

    config_keys = [item.key for item in request.configs]
    _require_runninghub_key_pool_config_access(config_keys)
    is_allowed, error_msg = EditionStrategy.check_aggregator_sites(config_keys)
    if not is_allowed:
        raise HTTPException(status_code=403, detail=error_msg)

    try:
        # to_thread 保证不阻塞 Web 事件循环；这里必须等待有限批次真实结束，
        # 不能用 wait_for 制造“响应 504、线程却继续提交”的状态分裂。
        batch_result = await asyncio.to_thread(
            batch_update_system_configs,
            env=env,
            configs=[(item.key, item.value) for item in request.configs],
            updated_by=admin.id,
        )
    except Exception as exc:
        logger.error(
            "Admin batch config database operation failed exception_type=%s",
            type(exc).__name__,
        )
        raise HTTPException(status_code=500, detail="批量配置更新失败")

    results = batch_result["results"]
    errors = batch_result["errors"]

    updated_count = len([r for r in results if r['status'] == 'updated'])
    created_count = len([r for r in results if r['status'] == 'created'])

    # 必需配置被更新（典型：api_key 清空）的实现方可能已不可用，
    # 主动清掉指向它们的用户偏好/固定标记，避免固定任务持续失败且无法解除
    stale_cleared = None
    affected_impls = find_affected_implementations(config_keys)
    if affected_impls:
        try:
            stale_cleared = await asyncio.to_thread(
                cleanup_preferences_for_implementations, affected_impls
            )
        except Exception as e:
            logger.error(f"Failed to cleanup stale preferences after config batch update: {e}")

    return {
        "code": 0,
        "message": f"批量更新完成，新建 {created_count} 条，更新 {updated_count} 条配置",
        "data": {
            "results": results,
            "errors": errors,
            **({"stale_preferences_cleared": stale_cleared} if stale_cleared else {})
        }
    }


class UpdateConfigRequest(BaseModel):
    value: Union[str, int, float, bool]
    value_type: Optional[str] = None


@router.put("/config/{config_key:path}")
async def admin_update_config(
    config_key: str = Path(...),
    request: UpdateConfigRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    更新配置值
    """
    admin = await require_admin(auth_token)
    _require_runninghub_key_pool_config_access([config_key])
    env = get_current_env()
    
    try:
        config = SystemConfigModel.get_by_key(env, config_key)
        if not config:
            raise HTTPException(status_code=404, detail="配置不存在")
        
        # 检查是否可编辑
        if not config.editable:
            raise HTTPException(status_code=403, detail="该配置不允许修改")

        # 禁止通过管理后台修改 test_mode 配置（仅允许脚本修改，防止生产环境误开启挡板）
        if config_key.startswith('test_mode'):
            raise HTTPException(status_code=403, detail="test_mode 配置仅允许通过脚本修改，禁止在管理后台修改")

        old_value = config.config_value
        # 将值转换为字符串存储
        new_value = str(request.value) if request.value is not None else ''
        value_type = request.value_type or config.value_type
        
        # 更新配置
        SystemConfigModel.update_value(config.id, new_value, admin.id)
        
        # 记录修改历史
        if old_value != new_value:
            SystemConfigHistoryModel.create(
                config_id=config.id,
                env=env,
                config_key=config_key,
                old_value=old_value,
                new_value=new_value,
                value_type=value_type,
                is_sensitive=config.is_sensitive,
                updated_by=admin.id
            )
        
        # 清除缓存
        invalidate_dynamic_cache(config_key)

        # 必需配置被更新（典型：api_key 清空）的实现方可能已不可用，
        # 主动清掉指向它们的用户偏好/固定标记，避免固定任务持续失败且无法解除
        stale_cleared = None
        affected_impls = find_affected_implementations([config_key])
        if affected_impls:
            try:
                stale_cleared = await asyncio.to_thread(
                    cleanup_preferences_for_implementations, affected_impls
                )
            except Exception as e:
                logger.error(f"Failed to cleanup stale preferences after config update: {e}")

        return {
            "code": 0,
            "message": "配置更新成功",
            "data": {
                "old_value": SystemConfigModel.mask_sensitive_value(old_value) if config.is_sensitive else old_value,
                "new_value": SystemConfigModel.mask_sensitive_value(new_value) if config.is_sensitive else new_value,
                **({"stale_preferences_cleared": stale_cleared} if stale_cleared else {})
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update config {config_key}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/config/reload")
async def admin_reload_configs(
    auth_token: str = Header(None, alias="Authorization")
):
    """
    重新加载所有配置（清除缓存）
    """
    admin = await require_admin(auth_token)
    
    try:
        invalidate_dynamic_cache()
        
        return {
            "code": 0,
            "message": "配置缓存已清除"
        }
    except Exception as e:
        logger.error(f"Failed to reload configs: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/config/init")
async def admin_init_configs(
    auth_token: str = Header(None, alias="Authorization")
):
    """
    初始化默认配置（从 YAML 导入到数据库）
    仅插入数据库中不存在的配置
    """
    admin = await require_admin(auth_token)
    env = get_current_env()
    
    try:
        inserted_count = init_default_configs(env, admin.id)
        
        return {
            "code": 0,
            "message": f"初始化完成，新增 {inserted_count} 条配置",
            "data": {
                "inserted_count": inserted_count,
                "env": env
            }
        }
    except Exception as e:
        logger.error(f"Failed to init configs: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/config-history")
async def admin_list_config_history(
    config_key: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    auth_token: str = Header(None, alias="Authorization")
):
    """
    获取配置修改历史列表
    """
    admin = await require_admin(auth_token)
    env = get_current_env()
    
    try:
        result = SystemConfigHistoryModel.search(
            env=env,
            config_key=config_key,
            page=page,
            page_size=page_size
        )
        
        return {
            "code": 0,
            "data": result
        }
    except Exception as e:
        logger.error(f"Failed to list config history: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ==================== 推荐模型（场景性价比/效果档位）配置 ====================

# 任务类场景 → 统一配置分类（候选 canonical 来源）
_SCENE_TASK_CATEGORY = {
    ModelScene.IMAGE_TEXT_TO_IMAGE: TaskCategory.TEXT_TO_IMAGE,
    ModelScene.IMAGE_SCRIPT_WRITER: TaskCategory.TEXT_TO_IMAGE,
    ModelScene.IMAGE_GRID: TaskCategory.TEXT_TO_IMAGE,
    ModelScene.IMAGE_IMAGE_EDIT: TaskCategory.IMAGE_EDIT,
    ModelScene.VIDEO_TEXT_TO_VIDEO: TaskCategory.TEXT_TO_VIDEO,
    ModelScene.VIDEO_IMAGE_TO_VIDEO: TaskCategory.IMAGE_TO_VIDEO,
    ModelScene.VIDEO_REFERENCE_TO_VIDEO: TaskCategory.IMAGE_TO_VIDEO,
    ModelScene.VIDEO_DIGITAL_HUMAN: TaskCategory.DIGITAL_HUMAN,
}


def _task_scene_candidates(category: str) -> List[Dict[str, str]]:
    """统一配置中该分类下启用模型的候选（canonical = short_key/key）。"""
    seen = set()
    candidates: List[Dict[str, str]] = []
    for c in UnifiedConfigRegistry.get_by_category(category):
        if not c.enabled:
            continue
        canonical = str(getattr(c, "short_key", None) or c.key or "").strip()
        if not canonical or canonical in seen:
            continue
        seen.add(canonical)
        candidates.append({"canonical": canonical, "label": c.name or canonical})
    return candidates


async def _llm_scene_candidates() -> List[Dict[str, object]]:
    """LLM 场景候选：可用模型按 canonical 聚合，附带可选供应商列表。"""
    try:
        result = await get_available_llm_models()
    except Exception as exc:
        logger.warning("model-recos: 获取 LLM 模型列表失败 %s", type(exc).__name__)
        return []
    grouped: Dict[str, Dict[str, object]] = {}
    for m in result.get("models") or []:
        canonical = llm_canonical(m)
        if not canonical:
            continue
        entry = grouped.setdefault(
            canonical.lower(),
            {"canonical": canonical, "label": canonical, "vendors": []},
        )
        vendor = str(m.get("vendor_name") or "").strip()
        if vendor and vendor not in entry["vendors"]:
            entry["vendors"].append(vendor)
    return list(grouped.values())


async def _scene_candidates(scene: str) -> List[Dict[str, object]]:
    category = _SCENE_TASK_CATEGORY.get(scene)
    if category:
        return await asyncio.to_thread(_task_scene_candidates, category)
    return await _llm_scene_candidates()


@router.get("/model-recos")
async def admin_get_model_recos(
    auth_token: str = Header(None, alias="Authorization")
):
    """
    获取各场景推荐模型（性价比/效果档位）当前生效值 + 候选列表。
    生效值 = 代码默认 SCENE_RECOS 与 system_config 覆盖（model_catalog.scene_recos）的合并。
    """
    await require_admin(auth_token)

    merged = await asyncio.to_thread(get_scene_recos_merged)
    overrides = await asyncio.to_thread(get_scene_recos_override)

    scenes = []
    for scene, reco in merged.items():
        scene_override = overrides.get(scene) or {}
        scenes.append({
            "scene": scene,
            "kind": "task" if scene in _SCENE_TASK_CATEGORY else "llm",
            "value": reco_slot_payload(reco.value),
            "quality": reco_slot_payload(reco.quality),
            "overridden": {
                TRACK_VALUE: TRACK_VALUE in scene_override,
                TRACK_QUALITY: TRACK_QUALITY in scene_override,
            },
            "candidates": await _scene_candidates(scene),
        })

    return {"code": 0, "data": {"scenes": scenes}}


class ModelRecoSlotPayload(BaseModel):
    canonical: str
    preferred_vendors: Optional[List[str]] = None
    reason: Optional[str] = ""


class ModelRecoUpdateRequest(BaseModel):
    scene: str
    value: Optional[ModelRecoSlotPayload] = None
    quality: Optional[ModelRecoSlotPayload] = None
    reset: bool = False


@router.put("/model-recos")
async def admin_update_model_recos(
    request: ModelRecoUpdateRequest,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    更新单个场景的推荐模型覆盖（写入 system_config 键 model_catalog.scene_recos）。
    - value/quality 至少提供一个；未提供的档位保留已有覆盖或代码默认
    - reset=true 时删除该场景的全部覆盖，回退代码默认
    """
    admin = await require_admin(auth_token)
    env = get_current_env()

    scene = (request.scene or "").strip()
    if scene not in SCENE_RECOS:
        raise HTTPException(status_code=400, detail=f"未知场景: {scene}")
    if not request.reset and request.value is None and request.quality is None:
        raise HTTPException(status_code=400, detail="value/quality 至少提供一个")

    # 候选校验：有候选列表时 canonical 必须命中（忽略大小写），防止手误写进不存在的模型
    if not request.reset:
        candidates = await _scene_candidates(scene)
        if candidates:
            valid = {str(c["canonical"]).lower() for c in candidates}
            for track, slot in ((TRACK_VALUE, request.value), (TRACK_QUALITY, request.quality)):
                if slot is not None and slot.canonical.strip().lower() not in valid:
                    raise HTTPException(
                        status_code=400,
                        detail=f"{track} 档模型 {slot.canonical} 不在场景 {scene} 的候选列表中",
                    )

    # 读取当前原始覆盖（DB 值），在其上按场景合并
    try:
        raw_override = await asyncio.to_thread(
            get_dynamic_config_value, "model_catalog", "scene_recos", default=None,
        )
    except Exception as exc:
        logger.error("model-recos: 读取现有覆盖失败 %s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="读取现有推荐配置失败")
    override_dict: Dict[str, object] = dict(raw_override) if isinstance(raw_override, dict) else {}

    if request.reset:
        override_dict.pop(scene, None)
    else:
        scene_slots = dict(override_dict.get(scene) or {})
        for track, slot in ((TRACK_VALUE, request.value), (TRACK_QUALITY, request.quality)):
            if slot is None:
                continue
            scene_slots[track] = {
                "canonical": slot.canonical.strip(),
                "preferred_vendors": slot.preferred_vendors or [],
                "reason": slot.reason or "",
            }
        override_dict[scene] = scene_slots

    try:
        batch_result = await asyncio.to_thread(
            batch_update_system_configs,
            env=env,
            configs=[(SCENE_RECOS_CONFIG_KEY, json.dumps(override_dict, ensure_ascii=False))],
            updated_by=admin.id,
        )
    except Exception as exc:
        logger.error("model-recos: 写入配置失败 %s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="推荐模型配置写入失败")
    if batch_result["errors"]:
        raise HTTPException(status_code=400, detail="; ".join(batch_result["errors"]))

    effective = await asyncio.to_thread(get_scene_recos_merged)
    effective_reco = effective.get(scene)
    return {
        "code": 0,
        "message": "推荐模型配置已更新",
        "data": {
            "scene": scene,
            "value": reco_slot_payload(effective_reco.value),
            "quality": reco_slot_payload(effective_reco.quality),
        },
    }



class TestGoogleRequest(BaseModel):
    api_key: str
    base_url: Optional[str] = None


class TestQwenRequest(BaseModel):
    api_key: str
    base_url: Optional[str] = None


@router.post("/config/test-google")
async def admin_test_google_connection(
    request: TestGoogleRequest,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    测试 Google/Gemini API 连接
    通过发送一个简单的请求验证 API Key 有效性
    支持两种 URL 格式自动尝试（第三方代理格式和 Google 官方格式）
    """
    admin = await require_admin(auth_token)
    
    if not request.api_key:
        raise HTTPException(status_code=400, detail="API Key 不能为空")
    
    # 构建请求 URL
    base_url = request.base_url or "https://api.jiekou.ai"
    base_url = base_url.rstrip("/")
    
    # 移除 /openai 后缀（如果有）
    if base_url.endswith('/openai'):
        base_url = base_url[:-7]
    
    # 测试模型
    test_model = "gemini-3-flash-preview"
    
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {request.api_key}"
    }
    
    # 构建最简单的测试请求
    test_payload = {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": "Hi"}]
            }
        ],
        "generationConfig": {
            "maxOutputTokens": 10,
            "temperature": 0.1
        }
    }
    
    # 记录最后一次错误信息
    last_error = None
    last_error_message = None
    
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            # 依次尝试两种 URL 格式
            for fmt_name, fmt_path in GEMINI_URL_FORMATS.items():
                url = f"{base_url}{fmt_path.format(model=test_model)}"
                
                try:
                    response = await client.post(url, headers=headers, json=test_payload)
                    
                    if response.status_code == 200:
                        # 验证响应体有效性
                        try:
                            resp_json = response.json()
                            # 检查是否有有效的 candidates 响应
                            if "candidates" in resp_json and resp_json["candidates"]:
                                return {
                                    "code": 0,
                                    "message": f"连接成功（格式: {fmt_name}）",
                                    "data": {
                                        "success": True,
                                        "model": test_model,
                                        "format": fmt_name
                                    }
                                }
                            else:
                                # 200 但无 candidates，可能是错误信息
                                error_info = resp_json.get("error", {})
                                error_msg = error_info.get("message", "响应无效")
                                last_error = f"{fmt_name}: {error_msg}"
                                last_error_message = f"API 返回错误: {error_msg}"
                                continue  # 尝试下一种格式
                        except Exception:
                            last_error = f"{fmt_name}: 响应解析失败"
                            continue
                    
                    elif response.status_code in [401, 403]:
                        # 认证错误，说明格式对了但 key 错了
                        error_type = "无效或未授权" if response.status_code == 401 else "权限不足或已被禁用"
                        return {
                            "code": 1,
                            "message": f"API Key {error_type}（格式: {fmt_name}）",
                            "data": {"success": False, "error": f"HTTP {response.status_code}", "format": fmt_name}
                        }
                    
                    # 404 或其他错误，继续尝试下一种格式
                    last_error = f"{fmt_name}: HTTP {response.status_code}"
                    
                except httpx.TimeoutException:
                    last_error = f"{fmt_name}: 连接超时"
                    continue
                except Exception as e:
                    last_error = f"{fmt_name}: {str(e)}"
                    continue
            
            # 所有格式都失败
            return {
                "code": 1,
                "message": last_error_message or f"连接失败: {last_error}",
                "data": {"success": False, "error": last_error}
            }
                
    except httpx.TimeoutException:
        return {
            "code": 1,
            "message": "连接超时，请检查网络或 Base URL",
            "data": {"success": False, "error": "Timeout"}
        }
    except Exception as e:
        logger.error(f"Failed to test Google connection: {e}")
        return {
            "code": 1,
            "message": f"连接失败: {str(e)}",
            "data": {"success": False, "error": str(e)}
        }


@router.post("/config/test-qwen")
async def admin_test_qwen_connection(
    request: TestQwenRequest,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    测试 Qwen API 连接
    通过发送一个简单的请求验证 API Key 有效性
    """
    admin = await require_admin(auth_token)

    if not request.api_key:
        raise HTTPException(status_code=400, detail="API Key 不能为空")

    # 构建请求 URL（用户只配置基础 URL，大模型测试走 OpenAI 兼容接口，自动追加 /compatible-mode/v1；
    # 兼容存量带后缀旧值与尾部 /）
    base_url = normalize_aliyun_bailian_base_url(request.base_url, for_llm=True)

    # 测试模型
    test_model = "qwen-plus"

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {request.api_key}"
    }

    # 构建最简单的测试请求
    test_payload = {
        "model": test_model,
        "messages": [
            {"role": "user", "content": "Hi"}
        ],
        "max_tokens": 10,
        "temperature": 0.1
    }

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            url = f"{base_url}/chat/completions"

            try:
                response = await client.post(url, headers=headers, json=test_payload)

                if response.status_code == 200:
                    try:
                        resp_json = response.json()
                        if "choices" in resp_json and resp_json["choices"]:
                            return {
                                "code": 0,
                                "message": "连接成功",
                                "data": {
                                    "success": True,
                                    "model": test_model
                                }
                            }
                        else:
                            error_msg = resp_json.get("error", {}).get("message", "响应无效")
                            return {
                                "code": 1,
                                "message": f"API 返回错误: {error_msg}",
                                "data": {"success": False, "error": error_msg}
                            }
                    except Exception:
                        return {
                            "code": 1,
                            "message": "响应解析失败",
                            "data": {"success": False, "error": "Response parse failed"}
                        }

                elif response.status_code in [401, 403]:
                    error_type = "无效或未授权" if response.status_code == 401 else "权限不足或已被禁用"
                    return {
                        "code": 1,
                        "message": f"API Key {error_type}",
                        "data": {"success": False, "error": f"HTTP {response.status_code}"}
                    }

                else:
                    try:
                        error_data = response.json()
                        error_msg = error_data.get("error", {}).get("message", f"HTTP {response.status_code}")
                    except Exception:
                        error_msg = f"HTTP {response.status_code}"

                    return {
                        "code": 1,
                        "message": f"连接失败: {error_msg}",
                        "data": {"success": False, "error": error_msg}
                    }

            except httpx.TimeoutException:
                return {
                    "code": 1,
                    "message": "连接超时，请检查网络或 Base URL",
                    "data": {"success": False, "error": "Timeout"}
                }
            except Exception as e:
                return {
                    "code": 1,
                    "message": f"连接失败: {str(e)}",
                    "data": {"success": False, "error": str(e)}
                }

    except Exception as e:
        logger.error(f"Failed to test Qwen connection: {e}")
        return {
            "code": 1,
            "message": f"连接失败: {str(e)}",
            "data": {"success": False, "error": str(e)}
        }


# ==================== 实现方算力配置 API ====================

from model.implementation_power import ImplementationPowerModel


@router.get("/implementation-powers")
async def admin_get_implementation_powers(
    auth_token: str = Header(None, alias="Authorization")
):
    """
    获取所有实现方的算力配置
    返回实现方列表及其算力配置（包含数据库配置和代码默认值）
    """
    await require_admin(auth_token)

    try:
        # 获取所有实现方配置
        all_implementations = UnifiedConfigRegistry.get_all_implementations()

        # 获取数据库中的算力配置
        db_powers = ImplementationPowerModel.get_all_powers()

        # 合并数据
        result = []
        for impl_name, impl_config in all_implementations.items():
            # 查找该实现方的数据库配置
            db_config = [p for p in db_powers if p['implementation_name'] == impl_name]

            # 构建返回数据
            impl_data = {
                'name': impl_name,
                'display_name': impl_config.display_name,
                'driver_class': impl_config.driver_class,
                'default_computing_power': impl_config.default_computing_power,
                'enabled': impl_config.enabled,
                'description': impl_config.description,
                'db_config': db_config,
                'source': 'database' if db_config else 'code_default'
            }
            result.append(impl_data)

        return {
            "code": 0,
            "data": result
        }
    except Exception as e:
        logger.error(f"Failed to get implementation powers: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class SetImplementationPowerRequest(BaseModel):
    implementation_name: str
    driver_key: str  # 必填，用于复合唯一键定位记录
    computing_power: int
    duration: Optional[int] = None  # None表示固定算力，否则为特定时长的算力


@router.post("/implementation-power")
async def admin_set_implementation_power(
    request: SetImplementationPowerRequest,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    设置实现方算力（管理员操作，立即生效，无需重启）

    Args:
        implementation_name: 实现方名称（如 gemini_duomi_v1）
        computing_power: 算力值
        duration: 时长（秒），不传表示固定算力
    """
    admin = await require_admin(auth_token)

    # 验证实现方存在
    impl_config = UnifiedConfigRegistry.get_implementation(request.implementation_name)
    if not impl_config:
        raise HTTPException(status_code=404, detail=f"实现方不存在: {request.implementation_name}")

    if request.computing_power < 0:
        raise HTTPException(status_code=400, detail="算力值不能为负数")

    try:
        ImplementationPowerModel.set_power(
            implementation_name=request.implementation_name,
            driver_key=request.driver_key,
            computing_power=request.computing_power,
            duration=request.duration,
            updated_by=admin.id
        )

        return {
            "code": 0,
            "message": f"算力配置已更新，立即生效",
            "data": {
                "implementation_name": request.implementation_name,
                "computing_power": request.computing_power,
                "duration": request.duration
            }
        }
    except Exception as e:
        logger.error(f"Failed to set implementation power: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class SetImplementationPowerModifiersRequest(BaseModel):
    implementation_name: str
    driver_key: str
    attribute: str = "resolution"
    values: Dict[str, float]
    default: float = 1.0


class DeleteImplementationPowerModifiersRequest(BaseModel):
    implementation_name: str
    driver_key: str
    attribute: str = "resolution"


@router.post("/implementation-power-modifiers")
async def admin_set_implementation_power_modifiers(
    request: SetImplementationPowerModifiersRequest,
    auth_token: str = Header(None, alias="Authorization")
):
    """按实现方覆盖分辨率等算力修饰符，立即生效。"""
    from config.constant import (
        POWER_MODIFIER_ATTRIBUTE_RESOLUTION,
        POWER_MODIFIER_MAX,
        POWER_MODIFIER_MIN,
    )

    admin = await require_admin(auth_token)
    impl_config = UnifiedConfigRegistry.get_implementation(request.implementation_name)
    if not impl_config:
        raise HTTPException(status_code=404, detail=f"实现方不存在: {request.implementation_name}")
    if request.attribute != POWER_MODIFIER_ATTRIBUTE_RESOLUTION:
        raise HTTPException(status_code=400, detail="暂只支持 resolution 修饰符")
    if not request.driver_key:
        raise HTTPException(status_code=400, detail="driver_key 不能为空")
    cleaned: Dict[str, float] = {}
    for key, raw in (request.values or {}).items():
        if str(key) == "_default":
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"倍率必须是数字: {key}")
        if value < POWER_MODIFIER_MIN or value > POWER_MODIFIER_MAX:
            raise HTTPException(
                status_code=400,
                detail=f"倍率须在 {POWER_MODIFIER_MIN}～{POWER_MODIFIER_MAX} 之间: {key}",
            )
        cleaned[str(key)] = value
    try:
        default_value = float(request.default)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="default 必须是数字")
    if default_value < POWER_MODIFIER_MIN or default_value > POWER_MODIFIER_MAX:
        raise HTTPException(status_code=400, detail="default 倍率超出范围")

    try:
        ImplementationPowerModel.set_modifiers(
            implementation_name=request.implementation_name,
            driver_key=request.driver_key,
            attribute=request.attribute,
            values=cleaned,
            default=default_value,
            updated_by=admin.id,
        )
        return {
            "code": 0,
            "message": "分辨率倍率已更新，立即生效",
            "data": {
                "implementation_name": request.implementation_name,
                "driver_key": request.driver_key,
                "attribute": request.attribute,
                "values": cleaned,
                "default": default_value,
            },
        }
    except Exception as e:
        logger.error(f"Failed to set implementation power modifiers: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/implementation-power-modifiers")
async def admin_delete_implementation_power_modifiers(
    request: DeleteImplementationPowerModifiersRequest,
    auth_token: str = Header(None, alias="Authorization")
):
    """删除实现方分辨率倍率覆盖，回退到任务代码默认。"""
    from config.constant import POWER_MODIFIER_ATTRIBUTE_RESOLUTION

    await require_admin(auth_token)
    if request.attribute != POWER_MODIFIER_ATTRIBUTE_RESOLUTION:
        raise HTTPException(status_code=400, detail="暂只支持 resolution 修饰符")
    try:
        ImplementationPowerModel.delete_modifiers(
            implementation_name=request.implementation_name,
            driver_key=request.driver_key,
            attribute=request.attribute,
        )
        return {
            "code": 0,
            "message": "已恢复默认分辨率倍率",
            "data": {
                "implementation_name": request.implementation_name,
                "driver_key": request.driver_key,
                "attribute": request.attribute,
            },
        }
    except Exception as e:
        logger.error(f"Failed to delete implementation power modifiers: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class DeleteImplementationPowerRequest(BaseModel):
    implementation_name: str
    driver_key: str  # 必填，用于复合唯一键定位记录
    duration: Optional[int] = None


@router.delete("/implementation-power")
async def admin_delete_implementation_power(
    request: DeleteImplementationPowerRequest,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    删除实现方算力配置（回退到代码默认值）

    Args:
        implementation_name: 实现方名称
        duration: 时长（秒），不传表示删除固定算力配置
    """
    await require_admin(auth_token)

    try:
        affected = ImplementationPowerModel.delete_power(
            implementation_name=request.implementation_name,
            driver_key=request.driver_key,
            duration=request.duration
        )

        if affected > 0:
            return {
                "code": 0,
                "message": "算力配置已删除，将使用代码默认值"
            }
        else:
            return {
                "code": 0,
                "message": "未找到对应的算力配置"
            }
    except Exception as e:
        logger.error(f"Failed to delete implementation power: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ==================== 实现方配置（启用/禁用）API ====================

class SetImplementationConfigRequest(BaseModel):
    implementation_name: str
    driver_key: str  # 必填，用于复合唯一键定位记录
    enabled: Optional[bool] = None
    sort_order: Optional[int] = None


@router.put("/implementation-config")
async def admin_set_implementation_config(
    request: SetImplementationConfigRequest,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    设置实现方配置（启用/禁用、排序顺序等）

    管理员操作，立即生效，无需重启服务
    操作会记录审计日志

    注意：显示名称由系统自动管理，不支持手动设置。
    API聚合站点的显示名称从 api_aggregator.site_X.name 配置读取。

    Args:
        implementation_name: 实现方名称（如 gemini_duomi_v1）
        driver_key: DriverKey（必填）
        enabled: 是否启用（True/False）
        sort_order: 排序顺序（可选）
    """
    admin = await require_admin(auth_token)

    # 验证实现方存在
    impl_config = UnifiedConfigRegistry.get_implementation(request.implementation_name)
    if not impl_config:
        raise HTTPException(status_code=404, detail=f"实现方不存在: {request.implementation_name}")

    try:
        success = ImplementationPowerModel.set_config(
            implementation_name=request.implementation_name,
            driver_key=request.driver_key,
            enabled=request.enabled,
            sort_order=request.sort_order,
            updated_by=admin.id
        )

        # 禁用实现方后，主动清掉所有用户指向它的偏好/固定标记：
        # 固定任务否则会持续失败，且设置界面看不到已禁用供应商、无法取消固定
        stale_cleared = None
        if success and request.enabled is False:
            try:
                stale_cleared = await asyncio.to_thread(
                    cleanup_preferences_for_implementations,
                    [request.implementation_name],
                )
            except Exception as e:
                logger.error(
                    f"Failed to cleanup stale preferences for disabled "
                    f"implementation {request.implementation_name}: {e}"
                )

        if success:
            return {
                "code": 0,
                "message": "配置已更新，立即生效",
                "data": {
                    "implementation_name": request.implementation_name,
                    "driver_key": request.driver_key,
                    "enabled": request.enabled,
                    "sort_order": request.sort_order,
                    **({"stale_preferences_cleared": stale_cleared} if stale_cleared else {})
                }
            }
        else:
            return {
                "code": 1,
                "message": "配置未变更（可能是相同的值）"
            }
    except Exception as e:
        logger.error(f"Failed to set implementation config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/implementation-configs")
async def admin_get_implementation_configs(
    auth_token: str = Header(None, alias="Authorization")
):
    """
    获取所有实现方配置（包含启用状态），按模型任务（DriverKey）分组返回

    返回所有实现方，包括动态注册的 API 聚合器实现方
    """
    await require_admin(auth_token)

    try:
        # 构建反向映射：实现方 -> DriverKey 列表
        impl_to_driver_keys = {}
        for driver_key, impl_names in DRIVER_IMPLEMENTATION_MAPPING.items():
            # 支持单个实现方（字符串）和多个实现方（列表）
            if isinstance(impl_names, str):
                impl_names = [impl_names]
            
            for impl_name in impl_names:
                if impl_name not in impl_to_driver_keys:
                    impl_to_driver_keys[impl_name] = []
                impl_to_driver_keys[impl_name].append(driver_key)

        # 静态映射未覆盖的实现方（如用户模块动态实现方）按挂载条目的
        # driver_name 归组，使其出现在实现方管理页并可调整算力/排序/禁用。
        # 代码级硬禁用的条目（enabled=False，如历史类型 50 KFRef）跳过：不再产生
        # 新提交，其实现方已挂在在用任务组下（类型 37），单独成组只是管理页冗余。
        for task_config in UnifiedConfigRegistry.get_all():
            driver_name = task_config.driver_name
            if not driver_name:
                continue
            if not getattr(task_config, "enabled", True):
                continue
            if task_config.implementations and isinstance(task_config.implementations, list):
                declared_impls = task_config.implementations
            elif task_config.implementation:
                declared_impls = [task_config.implementation]
            else:
                continue
            for impl_name in declared_impls:
                keys = impl_to_driver_keys.setdefault(impl_name, [])
                if driver_name not in keys:
                    keys.append(driver_name)

        # 获取所有实现方（包括动态注册的 API 聚合器实现方）
        all_implementations = UnifiedConfigRegistry.get_all_implementations()

        # 获取数据库中的配置
        db_configs = ImplementationPowerModel.get_all_configs()
        # 使用 (implementation_name, driver_key) 作为复合键
        db_config_map = {(c['implementation_name'], c.get('driver_key')): c for c in db_configs}

        # 获取所有任务配置，提取实现方支持的时长和算力配置
        impl_durations = {}
        # 追踪 (impl_name, driver_key) -> task_config.computing_power 的映射
        impl_driver_computing_power = {}
        for task_config in UnifiedConfigRegistry.get_all():
            driver_name = task_config.driver_name
            if not driver_name:
                continue

            # 兼容单数和复数形式的 implementation 属性
            impl_names = []
            if hasattr(task_config, 'implementations') and task_config.implementations:
                impl_names = task_config.implementations if isinstance(task_config.implementations, list) else [task_config.implementations]
            elif hasattr(task_config, 'implementation') and task_config.implementation:
                impl_names = [task_config.implementation] if not isinstance(task_config.implementation, list) else task_config.implementation

            for impl_name in impl_names:
                if impl_name not in impl_durations:
                    impl_durations[impl_name] = set()
                if hasattr(task_config, 'supported_durations'):
                    impl_durations[impl_name].update(task_config.supported_durations)
                # 合并实现级扩展档（如 H3 AutoDL 11-15s）：任务级基线只有 RunningHub
                # 的通用档，实现方管理页需展示该实现完整可配的档位，否则新档位算力
                # 在后台不可见、无法核对/覆盖
                impl_cfg = UnifiedConfigRegistry.get_implementation(impl_name)
                if impl_cfg and getattr(impl_cfg, 'supported_durations', None):
                    impl_durations[impl_name].update(impl_cfg.supported_durations)

                # 追踪 task_config.computing_power，按 (impl_name, driver_key) 存储
                # 只存储有意义的算力值（非0、非空）
                if task_config.computing_power:
                    key = (impl_name, driver_name)
                    if key not in impl_driver_computing_power:
                        impl_driver_computing_power[key] = task_config.computing_power

        # 按 DriverKey 分组
        driver_key_groups = {}

        # 处理所有实现方（包括动态注册的 API 聚合器实现方）
        for impl_name, impl_config in all_implementations.items():
            # 只对 API 聚合器实现方进行配置检查
            display_name = impl_config.display_name
            site_name = None

            is_api_aggregator = False
            site_id = None

            if impl_config.site_number is not None:
                is_api_aggregator = True
                site_id = f"site_{impl_config.site_number}"

            if is_api_aggregator and site_id:
                # 检查API聚合器配置是否存在
                try:
                    from utils.config_checker import check_api_aggregator_config_exists
                    from config.config_util import get_dynamic_config_value

                    if not check_api_aggregator_config_exists(site_id):
                        logger.info(f"API聚合站实现方 {impl_name} 配置不存在，跳过显示")
                        continue

                    # 获取站点配置的名称
                    site_name = get_dynamic_config_value("api_aggregator", site_id, "name", default=site_id)
                    display_name = site_name

                except Exception:
                    logger.warning(f"无法导入配置检查工具，显示所有API聚合站实现方")
            else:
                # 非API聚合器实现方：检查驱动配置是否可用
                try:
                    from task.visual_drivers.driver_factory import VideoDriverFactory
                    from task.visual_drivers.base_video_driver import DriverConfigError

                    driver_class = VideoDriverFactory._registered_drivers.get(impl_name)
                    if driver_class:
                        try:
                            driver_class()  # 尝试实例化验证配置
                        except (DriverConfigError, Exception):
                            # 配置缺失或其他错误，跳过该实现方
                            continue
                except Exception:
                    pass  # 导入失败时不过滤

            # 确定该实现方属于哪些 DriverKey 组（用户模块跟挂载条目走同一 driver_name）
            driver_keys = impl_to_driver_keys.get(impl_name, [])

            # 对于 API 聚合器实现方，创建特殊的分组
            if not driver_keys and impl_name.startswith('gemini_common_'):
                driver_keys = ["API_AGGREGATOR_GEMINI"]

            # 为每个 driver_key 获取对应的数据库配置
            for driver_key in driver_keys:
                # 使用复合键 (implementation_name, driver_key) 获取配置
                db_config = db_config_map.get((impl_name, driver_key), {})

                # 获取该实现方支持的时长列表
                supported_durations = sorted(list(impl_durations.get(impl_name, [])))

                # 获取该实现方的算力配置（按时长分组）
                power_configs = ImplementationPowerModel.get_all_powers_for_implementation(impl_name, driver_key)

                # 构建时长-算力映射
                duration_powers = []
                for duration in supported_durations:
                    power = power_configs.get(duration)

                    # 如果数据库没有配置，尝试从任务配置或实现方默认配置获取
                    if power is None:
                        # 优先使用任务配置中的 computing_power
                        task_computing_power = impl_driver_computing_power.get((impl_name, driver_key), impl_config.default_computing_power)
                        if isinstance(task_computing_power, dict) and duration in task_computing_power:
                            power = task_computing_power[duration]
                        elif isinstance(task_computing_power, dict) and task_computing_power:
                            # 如果是字典但没有对应时长，使用第一个值
                            power = list(task_computing_power.values())[0]
                        else:
                            power = task_computing_power

                    duration_powers.append({
                        'duration': duration,
                        'computing_power': power
                    })

                impl_data = {
                    'name': impl_name,
                    'display_name': display_name if impl_config.site_number is not None else (db_config.get('display_name') if db_config else None) or display_name,  # 聚合站点始终使用系统配置名称，其他实现方优先使用数据库值
                    'enabled': impl_config.resolve_enabled(db_config.get('enabled') if db_config else None),  # 与运行时 is_enabled 同口径：代码级硬禁用优先
                    'sort_order': db_config.get('sort_order') if db_config else impl_config.sort_order,  # 优先使用数据库排序，否则使用配置文件默认值
                    'driver_key': db_config.get('driver_key') if db_config else impl_config.driver_class,  # 使用 driver_key 字段
                    # 优先使用任务配置中的 computing_power，其次使用实现方的默认算力
                    'default_computing_power': impl_driver_computing_power.get((impl_name, driver_key), impl_config.default_computing_power),
                    'description': impl_config.description,
                    'driver_class': impl_config.driver_class,
                    'supported_durations': supported_durations,
                    'duration_powers': duration_powers,
                }
                try:
                    from utils.computing_power import effective_resolution_multipliers

                    impl_data.update(
                        effective_resolution_multipliers(driver_key, impl_name, impl_config)
                    )
                except Exception:
                    impl_data["resolution_options"] = []
                    impl_data["resolution_multipliers"] = {}
                    impl_data["default_resolution_multipliers"] = {}

                # 调试日志：输出实现方数据
                logger.debug(f"Implementation data: {impl_name}, driver_key={driver_key}, enabled={impl_data['enabled']}, db_config={db_config}")

                # 为没有时长配置的实现方添加当前默认算力值
                if not duration_powers:
                    # 获取固定算力配置（duration = None）
                    fixed_power = power_configs.get(None)
                    if fixed_power is not None:
                        impl_data['current_default_power'] = fixed_power
                    else:
                        # 优先使用任务配置中的 computing_power，其次使用实现方的默认算力
                        task_computing_power = impl_driver_computing_power.get((impl_name, driver_key), impl_config.default_computing_power)
                        if isinstance(task_computing_power, dict) and task_computing_power:
                            impl_data['current_default_power'] = list(task_computing_power.values())[0]
                        else:
                            impl_data['current_default_power'] = task_computing_power or 0
                else:
                    # 为有时长配置的实现方添加每个时长的默认值
                    impl_data['default_duration_powers'] = {}
                    for duration in supported_durations:
                        # 优先使用任务配置中的 computing_power，其次使用实现方的默认算力
                        task_computing_power = impl_driver_computing_power.get((impl_name, driver_key), impl_config.default_computing_power)
                        if isinstance(task_computing_power, dict) and duration in task_computing_power:
                            impl_data['default_duration_powers'][duration] = task_computing_power[duration]
                        elif isinstance(task_computing_power, dict) and task_computing_power:
                            impl_data['default_duration_powers'][duration] = list(task_computing_power.values())[0]
                        else:
                            impl_data['default_duration_powers'][duration] = task_computing_power or 0

                # 将实现方添加到对应的 DriverKey 组
                if driver_key not in driver_key_groups:
                    driver_key_groups[driver_key] = []
                driver_key_groups[driver_key].append(impl_data)

        # 对每组内的实现方按 sort_order 排序
        for driver_key in driver_key_groups:
            driver_key_groups[driver_key].sort(key=lambda x: (x['sort_order'] or 0, x['name']))

        # 转换为列表格式，按 DriverKey 排序
        result = [
            {
                'driver_key': driver_key,
                'implementations': impls
            }
            for driver_key, impls in sorted(driver_key_groups.items())
        ]

        # 获取重试总开关状态
        retry_global_enabled = True
        try:
            from config.config_util import get_dynamic_config_value
            retry_global_enabled = get_dynamic_config_value("retry_settings", "global_enabled", default=False)
        except Exception:
            pass

        return {
            "code": 0,
            "data": result,
            "retry_global_enabled": retry_global_enabled
        }
    except Exception as e:
        logger.error(f"Failed to get implementation configs: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class UpdateSortOrderRequest(BaseModel):
    updates: List[dict]  # [{'implementation_name': str, 'driver_key': str, 'sort_order': int}]


@router.post("/implementation-configs/sort-order")
async def admin_update_sort_orders(
    request: UpdateSortOrderRequest,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    批量更新实现方的排序顺序

    用于拖拽排序后保存新的顺序
    """
    admin = await require_admin(auth_token)

    if not request.updates:
        raise HTTPException(status_code=400, detail="更新列表不能为空")

    try:
        success_count = 0
        for update in request.updates:
            impl_name = update.get('implementation_name')
            driver_key = update.get('driver_key')
            sort_order = update.get('sort_order')

            if impl_name is None or driver_key is None or sort_order is None:
                logger.warning(f"Invalid update parameters: {update}")
                continue

            # 使用复合键 (implementation_name, driver_key) 查询和更新配置
            existing_config = ImplementationPowerModel.get_config(impl_name, driver_key)

            ImplementationPowerModel.set_config(
                implementation_name=impl_name,
                driver_key=driver_key,
                sort_order=sort_order,
                updated_by=admin.id
            )
            success_count += 1
            logger.info(f"Updated sort order for {impl_name} (driver_key: {driver_key}) to {sort_order}")

        return {
            "code": 0,
            "message": f"成功更新 {success_count} 个实现方的排序",
            "data": {"updated_count": success_count}
        }
    except Exception as e:
        logger.error(f"Failed to update sort orders: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ==================== 模型管理 API ====================

from model.model import ModelModel
from model.vendor_model import VendorModelModel
from model.vendor import VendorDAO
from config.constant import AdminBillingConstants, LLMVendor, LLMModel, PeakValleyBillingConstants
import json
import re
import math


def _power_yuan() -> float:
    return float(AdminBillingConstants.POWER_YUAN)


def _threshold_from_yuan_per_m(yuan_per_m: float) -> int:
    """元/百万 token → threshold（每 N token 扣 1 算力）"""
    if yuan_per_m is None or float(yuan_per_m) <= 0:
        raise HTTPException(status_code=400, detail="单价(元/百万token)必须大于 0")
    th = int(round(_power_yuan() * AdminBillingConstants.YUAN_PER_M_SCALE / float(yuan_per_m)))
    return max(1, th)


def _yuan_per_m_from_threshold(threshold: Optional[int]) -> Optional[float]:
    if not threshold or int(threshold) <= 0:
        return None
    return round(_power_yuan() * AdminBillingConstants.YUAN_PER_M_SCALE / float(threshold), 6)


def _money_snapshot(input_th, out_th, cache_th, commission_rate: float = 0.0) -> dict:
    """按阈值与抽成生成用户价/成本价（元/百万）。"""
    rate = float(commission_rate or 0)
    if rate < 0:
        rate = 0.0
    if rate > AdminBillingConstants.MAX_COMMISSION_RATE:
        rate = AdminBillingConstants.MAX_COMMISSION_RATE

    def one(th):
        cost = _yuan_per_m_from_threshold(th)
        if cost is None:
            return {'cost_yuan_per_m': None, 'user_yuan_per_m': None, 'profit_yuan_per_m': None}
        user = round(cost * (1.0 + rate), 6)
        profit = round(cost * rate, 6)
        return {
            'cost_yuan_per_m': cost,
            'user_yuan_per_m': user,
            'profit_yuan_per_m': profit,
        }

    return {
        'input': one(input_th),
        'output': one(out_th),
        'cache': one(cache_th),
        'commission_rate': rate,
    }


def _normalize_commission_rate(rate: Optional[float]) -> float:
    if rate is None:
        return 0.0
    r = float(rate)
    if r < 0 or r > AdminBillingConstants.MAX_COMMISSION_RATE:
        raise HTTPException(
            status_code=400,
            detail=f"commission_rate 必须在 0~{AdminBillingConstants.MAX_COMMISSION_RATE} 之间（0~100%）"
        )
    return r


def _normalize_time_period(period: Optional[str], *, strict: bool = False) -> str:
    """规范化计费时段。

    Args:
        period: 输入时段值（normal/peak/off_peak）
        strict: True 时非法值抛 400；False 时回退 normal
    """
    p = (period or PeakValleyBillingConstants.PERIOD_NORMAL).strip().lower()
    if p in PeakValleyBillingConstants.ALL_PERIODS:
        return p
    if strict:
        raise HTTPException(
            status_code=400,
            detail=f"time_period 必须是 {list(PeakValleyBillingConstants.ALL_PERIODS)} 之一"
        )
    return PeakValleyBillingConstants.PERIOD_NORMAL


def _normalize_target_mode(mode: Optional[str]) -> str:
    """规范化 AI 改档目标计费模式（UI 层概念，非数据库时段）。

    normal=通用价格（一组价）；peak_valley=高峰/低谷（两组价）。
    非法值一律回退 normal。
    """
    m = (mode or PeakValleyBillingConstants.TARGET_MODE_NORMAL).strip().lower()
    if m in PeakValleyBillingConstants.ALL_TARGET_MODES:
        return m
    return PeakValleyBillingConstants.TARGET_MODE_NORMAL


def _resolve_thresholds_from_request(
    input_token_threshold: Optional[int],
    out_token_threshold: Optional[int],
    cache_read_threshold: Optional[int],
    input_yuan_per_m: Optional[float],
    out_yuan_per_m: Optional[float],
    cache_yuan_per_m: Optional[float],
    existing=None,
) -> tuple:
    """优先元/百万，否则用 threshold；更新时缺省回落 existing。"""
    if input_yuan_per_m is not None:
        input_th = _threshold_from_yuan_per_m(input_yuan_per_m)
    elif input_token_threshold is not None:
        input_th = int(input_token_threshold)
    elif existing is not None:
        input_th = existing.input_token_threshold
    else:
        input_th = None

    if out_yuan_per_m is not None:
        out_th = _threshold_from_yuan_per_m(out_yuan_per_m)
    elif out_token_threshold is not None:
        out_th = int(out_token_threshold)
    elif existing is not None:
        out_th = existing.output_token_threshold
    else:
        out_th = None

    if cache_yuan_per_m is not None:
        cache_th = _threshold_from_yuan_per_m(cache_yuan_per_m)
    elif cache_read_threshold is not None:
        cache_th = int(cache_read_threshold)
    elif existing is not None:
        cache_th = existing.cache_read_threshold
    else:
        cache_th = None

    return input_th, out_th, cache_th


def _enrich_tier_dict(tier: dict) -> dict:
    """为档位补充元/百万与 money 快照。"""
    rate = float(tier.get('commission_rate') or 0)
    in_th = tier.get('input_token_threshold')
    out_th = tier.get('out_token_threshold') or tier.get('output_token_threshold')
    cache_th = tier.get('cache_read_threshold')
    tier['input_yuan_per_m'] = _yuan_per_m_from_threshold(in_th)
    tier['out_yuan_per_m'] = _yuan_per_m_from_threshold(out_th)
    tier['cache_yuan_per_m'] = _yuan_per_m_from_threshold(cache_th)
    tier['commission_rate'] = rate
    tier['money'] = _money_snapshot(in_th, out_th, cache_th, rate)
    return tier


def _format_token_range_label(raw_token_threshold: Optional[int], prev_threshold: Optional[int]) -> str:
    """根据当前档上界与上一档上界生成区间文案。"""
    def _fmt(n: int) -> str:
        if n >= 1000 and n % 1000 == 0:
            return f"{n // 1000}K"
        if n >= 1000:
            return f"{n / 1000:g}K"
        return str(n)

    if raw_token_threshold is None:
        if prev_threshold is None:
            return "全量（无分段）"
        return f">{_fmt(prev_threshold)}"
    if prev_threshold is None:
        return f"0–{_fmt(raw_token_threshold)}"
    return f"{_fmt(prev_threshold)}–{_fmt(raw_token_threshold)}"


def _build_model_billing_payload(model_id: int, model_name: str) -> dict:
    """组装某模型的分段计费结构（按供应商分组）。"""
    from config.default_vendor_model_billing import (
        has_defaults_for_model,
        list_default_vendor_names_for_model,
    )

    rows = VendorModelModel.list_by_model_id(model_id)
    vendors_map: dict = {}
    for row in rows:
        vendor_id = row['vendor_id']
        if vendor_id not in vendors_map:
            vendors_map[vendor_id] = {
                'vendor_id': vendor_id,
                'vendor_name': row.get('vendor_name') or f"vendor#{vendor_id}",
                'tiers': []
            }
        tier = {
            'id': row['id'],
            'raw_token_threshold': row['raw_token_threshold'],
            'input_token_threshold': row['input_token_threshold'],
            'out_token_threshold': row['out_token_threshold'],
            'cache_read_threshold': row['cache_read_threshold'],
            'commission_rate': float(row.get('commission_rate') or 0),
            'time_period': row.get('time_period') or 'normal',
            'created_at': row['created_at'].isoformat() if row.get('created_at') else None,
        }
        _enrich_tier_dict(tier)
        vendors_map[vendor_id]['tiers'].append(tier)

    default_vendor_names = list_default_vendor_names_for_model(model_name)
    default_name_set = set(default_vendor_names)

    vendors = []
    for vendor in vendors_map.values():
        prev = None
        for tier in vendor['tiers']:
            tier['range_label'] = _format_token_range_label(tier['raw_token_threshold'], prev)
            prev = tier['raw_token_threshold']
        vendor['has_defaults'] = vendor.get('vendor_name') in default_name_set
        vendors.append(vendor)

    return {
        'model_id': model_id,
        'model_name': model_name,
        'vendors': vendors,
        'power_yuan': _power_yuan(),
        'has_defaults': has_defaults_for_model(model_name),
        'default_vendor_names': default_vendor_names,
    }


def _resolve_default_tier_thresholds(tier_def: dict) -> tuple:
    """
    将默认档位定义解析为 (input_th, out_th, cache_th, raw_th, commission_rate, time_period)。
    优先使用 *_token_threshold；否则用 *_yuan_per_m 换算。
    """
    if tier_def.get('input_token_threshold') is not None:
        in_th = int(tier_def['input_token_threshold'])
    elif tier_def.get('input_yuan_per_m') is not None:
        in_th = _threshold_from_yuan_per_m(float(tier_def['input_yuan_per_m']))
    else:
        raise HTTPException(status_code=500, detail="默认档位缺少 input 单价或阈值")

    if tier_def.get('out_token_threshold') is not None:
        out_th = int(tier_def['out_token_threshold'])
    elif tier_def.get('out_yuan_per_m') is not None:
        out_th = _threshold_from_yuan_per_m(float(tier_def['out_yuan_per_m']))
    else:
        raise HTTPException(status_code=500, detail="默认档位缺少 output 单价或阈值")

    if tier_def.get('cache_read_threshold') is not None:
        cache_th = int(tier_def['cache_read_threshold'])
    elif tier_def.get('cache_yuan_per_m') is not None:
        cache_th = _threshold_from_yuan_per_m(float(tier_def['cache_yuan_per_m']))
    else:
        raise HTTPException(status_code=500, detail="默认档位缺少 cache 单价或阈值")

    raw_th = tier_def.get('raw_token_threshold', None)
    if raw_th is not None and raw_th != '':
        raw_th = int(raw_th)
    else:
        raw_th = None

    rate = _normalize_commission_rate(tier_def.get('commission_rate', 0))
    period = _normalize_time_period(tier_def.get('time_period'))
    _validate_tier_thresholds(in_th, out_th, cache_th, raw_th)
    return in_th, out_th, cache_th, raw_th, rate, period


def _validate_tier_thresholds(
    input_token_threshold: Optional[int],
    out_token_threshold: Optional[int],
    cache_read_threshold: Optional[int],
    raw_token_threshold: Optional[int],
) -> None:
    """校验阈值与分段上界合法性。"""
    for name, value in (
        ('input_token_threshold', input_token_threshold),
        ('out_token_threshold', out_token_threshold),
        ('cache_read_threshold', cache_read_threshold),
    ):
        if value is None or int(value) <= 0:
            raise HTTPException(status_code=400, detail=f"{name} 必须为正整数（每 N 个 token 消耗 1 点算力）")
    if raw_token_threshold is not None and int(raw_token_threshold) <= 0:
        raise HTTPException(status_code=400, detail="raw_token_threshold 必须为正整数，或为空表示无上限")


def _tier_fields_snapshot(vm) -> dict:
    """从 VendorModel 实体或 dict 生成 before/after 快照。"""
    if isinstance(vm, dict):
        in_th = vm.get('input_token_threshold')
        out_th = vm.get('out_token_threshold') or vm.get('output_token_threshold')
        cache_th = vm.get('cache_read_threshold')
        raw = vm.get('raw_token_threshold')
        rate = float(vm.get('commission_rate') or 0)
        tid = vm.get('id')
        vendor_id = vm.get('vendor_id')
        period = vm.get('time_period') or PeakValleyBillingConstants.PERIOD_NORMAL
    else:
        in_th = vm.input_token_threshold
        out_th = vm.output_token_threshold
        cache_th = vm.cache_read_threshold
        raw = vm.raw_token_threshold
        rate = float(getattr(vm, 'commission_rate', 0) or 0)
        tid = vm.id
        vendor_id = vm.vendor_id
        period = getattr(vm, 'time_period', None) or PeakValleyBillingConstants.PERIOD_NORMAL
    snap = {
        'id': tid,
        'vendor_id': vendor_id,
        'raw_token_threshold': raw,
        'input_token_threshold': in_th,
        'out_token_threshold': out_th,
        'cache_read_threshold': cache_th,
        'commission_rate': rate,
        'time_period': period,
        'input_yuan_per_m': _yuan_per_m_from_threshold(in_th),
        'out_yuan_per_m': _yuan_per_m_from_threshold(out_th),
        'cache_yuan_per_m': _yuan_per_m_from_threshold(cache_th),
        'money': _money_snapshot(in_th, out_th, cache_th, rate),
    }
    return snap


def _resolve_default_billing_ai_llm() -> tuple:
    """解析默认 AI 改档模型：deepseek + deepseek-v4-pro → (vendor_id, model_id, model_name)"""
    from model.database import execute_query
    row = execute_query(
        """SELECT v.id AS vendor_id, m.id AS model_id, m.model_name
           FROM vendor v
           JOIN vendor_model vm ON vm.vendor_id = v.id
           JOIN model m ON m.id = vm.model_id
           WHERE v.vendor_name = %s AND m.model_name = %s
           LIMIT 1""",
        (AdminBillingConstants.AI_DEFAULT_VENDOR, AdminBillingConstants.AI_DEFAULT_MODEL),
        fetch_one=True,
    )
    if not row:
        # 回退：只按 model_name 找
        mrow = execute_query(
            "SELECT id, model_name FROM model WHERE model_name = %s LIMIT 1",
            (AdminBillingConstants.AI_DEFAULT_MODEL,),
            fetch_one=True,
        )
        vrow = execute_query(
            "SELECT id FROM vendor WHERE vendor_name = %s LIMIT 1",
            (AdminBillingConstants.AI_DEFAULT_VENDOR,),
            fetch_one=True,
        )
        if not mrow or not vrow:
            return None, None, AdminBillingConstants.AI_DEFAULT_MODEL
        return vrow['id'], mrow['id'], mrow['model_name']
    return row['vendor_id'], row['model_id'], row['model_name']


def _extract_json_object(text: str) -> dict:
    """从 LLM 响应中提取 JSON 对象。"""
    if not text:
        raise ValueError("空响应")
    cleaned = text.strip()
    # 去掉 markdown 代码块
    fence = re.search(r'```(?:json)?\s*([\s\S]*?)```', cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find('{')
        end = cleaned.rfind('}')
        if start >= 0 and end > start:
            return json.loads(cleaned[start:end + 1])
        raise


def _build_billing_ai_system_prompt(
    model_id: int,
    model_name: str,
    current_json: str,
    target_mode: str = PeakValleyBillingConstants.TARGET_MODE_NORMAL,
) -> str:
    """构造 AI 改档 system prompt：单位换算由模型完成，无法确定时必须拒绝。

    target_mode 决定本次生成「通用价格」还是「高峰低谷」档位，并据此给出明确指令，
    避免 AI 自行猜测模式（导致被禁止瞎填约束挡住）。两种模式互斥：
    选其一时，AI 应自动 delete 另一模式的现有档位。
    """
    target_mode = _normalize_target_mode(target_mode)

    # 按目标计费模式分流：通用 vs 峰谷，二者互斥
    if target_mode == PeakValleyBillingConstants.TARGET_MODE_PEAK_VALLEY:
        period_rules = [
            "【本次目标：峰谷计费 peak_valley】",
            "- 必须生成 time_period 分别为 peak(高峰) 与 off_peak(空闲) 的【两个】create，缺一不可。",
            "- 高峰时段为北京时间 9:00-12:00、14:00-18:00，其余为空闲。",
            "- 用户【必须分别给出高峰与空闲两组价格】（各含 输入/输出/缓存）。若用户只给了一组价格而未分别给出高峰与空闲两组，严禁自行拆分或推算另一组价格，直接返回：",
            '  {"ok":false,"error":"峰谷计费需分别给出高峰与空闲两组价格（输入/输出/缓存），请补充后再试"}',
            "- create 时 time_period 必填(peak 或 off_peak)；同一区间下不同时段视为不同档位，不会冲突。",
            "- update 改价格但未提时段时，after 可不写 time_period（保留原时段）。",
            "- 【模式互斥】若当前存在 time_period=normal 的档位，应一并 delete（峰谷与通用不可共存）。",
        ]
    else:
        period_rules = [
            "【本次目标：通用计费 normal】",
            "- 只生成 time_period=normal 的档位（不分峰谷）。",
            "- 用户只需给一组价格（输入/输出/缓存）。",
            "- create/update 时 time_period 用 normal；update 改价格未提时段时，after 可不写 time_period（保留原时段）。",
            "- 【模式互斥】若当前存在 time_period 为 peak/off_peak 的档位，应一并 delete（通用与峰谷不可共存）。",
        ]

    return "\n".join([
        "你是计费配置助手。根据用户自然语言指令，输出对 vendor_model 档位的变更方案。",
        "",
        "【计价单位】系统内部只认：元/百万 token（yuan per 1,000,000 tokens）。",
        "1 点算力 = 0.04 元。",
        "threshold = round(0.04 * 1e6 / 成本单价)；commission_rate 为 0~1；",
        "用户价 = 成本价 * (1+commission_rate)。不要把抽成折进成本单价。",
        "",
        "【单位换算·必须算对，禁止编造】",
        "- 元/千 tokens → 元/百万 tokens = 原价 × 1000",
        "  例：0.0010 元/千tokens → 1.0 元/百万token",
        "  例：0.0020 元/千tokens → 2.0 元/百万token",
        "  例：0.00020 元/千tokens → 0.2 元/百万token",
        "- 元/百万 tokens → 原样使用",
        "- 「存储 / 元/千tokens/小时」与调用 token 计费无关，必须忽略，不要写入 cache",
        "- 「命中/缓存命中」才是 cache_yuan_per_m",
        "- 若同时出现两行「基础模型」价：第 1 行=输入，第 2 行=输出",
        "- 字段含义：input_yuan_per_m=输入(缓存未命中)、cache_yuan_per_m=输入(缓存命中)、out_yuan_per_m=输出。",
        "",
        *period_rules,
        "",
        "【无法确定时禁止瞎填——错误答案比不回答更糟】",
        "若单位不清、数字对不上、目标档位/供应商无法确定、或你无法可靠完成换算，",
        "不要输出任何 ops，只输出：",
        '{"ok":false,"error":"简短说明原因，以及需要用户补充的信息"}',
        "",
        "成功时只输出一个 JSON 对象，不要 Markdown。格式：",
        '{"ok":true,"summary":"...", "ops":[{"op":"create|update|delete","tier_id":null或数字,'
        '"vendor_id":数字,"after":{"raw_token_threshold":数字或null,'
        '"time_period":"normal|peak|off_peak",'
        '"input_yuan_per_m":数字,"out_yuan_per_m":数字,"cache_yuan_per_m":数字,'
        '"commission_rate":0~1}}]}',
        "delete 时 after 可为 null；update 必须带已有 tier_id；create 必须带 time_period。",
        "after 中的 *_yuan_per_m 一律是【供应商成本·元/百万token】。",
        f"目标计费模型: id={model_id} name={model_name}",
        f"当前档位 JSON:\n{current_json}",
    ])


@router.get("/models")
async def admin_get_models(auth_token: str = Header(None, alias="Authorization")):
    """
    获取所有模型列表（含 enabled 状态、计费摘要、关联供应商）
    """
    await require_admin(auth_token)

    try:
        models, summaries, vendors_map = await asyncio.gather(
            asyncio.to_thread(ModelModel.get_all, 0),
            asyncio.to_thread(VendorModelModel.get_billing_summaries),
            asyncio.to_thread(VendorModelModel.list_vendors_by_models),
        )
        data = []
        for m in models:
            item = m.to_dict()
            summary = summaries.get(m.id) or {'vendor_count': 0, 'tier_count': 0}
            item['billing_summary'] = summary
            # 该模型在 vendor_model 中关联的全部供应商（AI 负责模型下拉用）
            item['vendors'] = vendors_map.get(m.id) or []
            data.append(item)
        return {
            "code": 0,
            "data": data
        }
    except Exception as e:
        logger.error(f"Failed to get models: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class UpdateModelEnabledRequest(BaseModel):
    enabled: int


@router.put("/models/{model_id}/enabled")
async def admin_update_model_enabled(
    model_id: int = Path(...),
    request: UpdateModelEnabledRequest = ...,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    切换模型启用/禁用状态
    """
    await require_admin(auth_token)

    try:
        model = await asyncio.to_thread(ModelModel.get_by_id, model_id)
        if not model:
            raise HTTPException(status_code=404, detail="模型不存在")

        enabled_val = 1 if request.enabled else 0
        await asyncio.to_thread(ModelModel.set_enabled, model_id, enabled_val)
        logger.info(f"Model {model_id} ({model.model_name}) enabled set to {enabled_val}")

        return {
            "code": 0,
            "message": f"模型 {model.model_name} 已{'启用' if enabled_val else '禁用'}",
            "data": {"model_id": model_id, "enabled": enabled_val}
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update model {model_id} enabled: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/models/{model_id}/billing")
async def admin_get_model_billing(
    model_id: int = Path(...),
    auth_token: str = Header(None, alias="Authorization")
):
    """获取指定模型的供应商分段计费档位"""
    await require_admin(auth_token)

    try:
        model = await asyncio.to_thread(ModelModel.get_by_id, model_id)
        if not model:
            raise HTTPException(status_code=404, detail="模型不存在")

        payload = await asyncio.to_thread(
            _build_model_billing_payload, model_id, model.model_name
        )
        return {"code": 0, "data": payload}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get model billing for {model_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/vendors")
async def admin_get_vendors(auth_token: str = Header(None, alias="Authorization")):
    """获取供应商列表（用于添加计费档位）"""
    await require_admin(auth_token)

    try:
        vendors = await asyncio.to_thread(VendorDAO.get_all)
        return {
            "code": 0,
            "data": [v.to_dict() for v in vendors]
        }
    except Exception as e:
        logger.error(f"Failed to get vendors: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class VendorModelTierRequest(BaseModel):
    vendor_id: int
    model_id: int
    raw_token_threshold: Optional[int] = None
    # 优先使用元/百万；未传时使用 threshold
    input_yuan_per_m: Optional[float] = None
    out_yuan_per_m: Optional[float] = None
    cache_yuan_per_m: Optional[float] = None
    input_token_threshold: Optional[int] = None
    out_token_threshold: Optional[int] = None
    cache_read_threshold: Optional[int] = None
    commission_rate: float = 0.0
    # 计费时段：normal=不分峰谷, peak=高峰, off_peak=空闲
    time_period: str = PeakValleyBillingConstants.PERIOD_NORMAL


class UpdateVendorModelTierRequest(BaseModel):
    raw_token_threshold: Optional[int] = None
    input_yuan_per_m: Optional[float] = None
    out_yuan_per_m: Optional[float] = None
    cache_yuan_per_m: Optional[float] = None
    input_token_threshold: Optional[int] = None
    out_token_threshold: Optional[int] = None
    cache_read_threshold: Optional[int] = None
    commission_rate: Optional[float] = None
    clear_raw_token_threshold: bool = False
    time_period: Optional[str] = None


@router.post("/vendor-models")
async def admin_create_vendor_model_tier(
    request: VendorModelTierRequest,
    auth_token: str = Header(None, alias="Authorization")
):
    """新增供应商模型计费档位（优先元/百万 token 录入）"""
    await require_admin(auth_token)

    try:
        input_th, out_th, cache_th = _resolve_thresholds_from_request(
            request.input_token_threshold,
            request.out_token_threshold,
            request.cache_read_threshold,
            request.input_yuan_per_m,
            request.out_yuan_per_m,
            request.cache_yuan_per_m,
        )
        _validate_tier_thresholds(input_th, out_th, cache_th, request.raw_token_threshold)
        commission_rate = _normalize_commission_rate(request.commission_rate)
        period = _normalize_time_period(request.time_period, strict=True)

        model = await asyncio.to_thread(ModelModel.get_by_id, request.model_id)
        if not model:
            raise HTTPException(status_code=404, detail="模型不存在")

        vendor = await asyncio.to_thread(VendorDAO.get_by_id, request.vendor_id)
        if not vendor:
            raise HTTPException(status_code=404, detail="供应商不存在")

        exists = await asyncio.to_thread(
            VendorModelModel.exists_tier,
            request.vendor_id,
            request.model_id,
            request.raw_token_threshold,
            None,
            period,
        )
        if exists:
            label = "无上限" if request.raw_token_threshold is None else str(request.raw_token_threshold)
            raise HTTPException(
                status_code=400,
                detail=f"该供应商-模型已存在 raw_token_threshold={label}（时段 {period}）的档位"
            )

        new_id = await asyncio.to_thread(
            VendorModelModel.create,
            request.vendor_id,
            request.model_id,
            input_th,
            out_th,
            cache_th,
            request.raw_token_threshold,
            commission_rate,
            period,
        )
        logger.info(
            f"Created vendor_model tier id={new_id} vendor={request.vendor_id} "
            f"model={request.model_id} raw={request.raw_token_threshold} "
            f"rate={commission_rate} period={period}"
        )
        data = {
            "id": new_id,
            "input_token_threshold": input_th,
            "out_token_threshold": out_th,
            "cache_read_threshold": cache_th,
            "raw_token_threshold": request.raw_token_threshold,
            "commission_rate": commission_rate,
            "time_period": period,
            "money": _money_snapshot(input_th, out_th, cache_th, commission_rate),
        }
        return {"code": 0, "message": "计费档位已创建", "data": data}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create vendor model tier: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/vendor-models/{tier_id}")
async def admin_update_vendor_model_tier(
    tier_id: int = Path(...),
    request: UpdateVendorModelTierRequest = ...,
    auth_token: str = Header(None, alias="Authorization")
):
    """更新供应商模型计费档位"""
    await require_admin(auth_token)

    try:
        existing = await asyncio.to_thread(VendorModelModel.get_by_id, tier_id)
        if not existing:
            raise HTTPException(status_code=404, detail="计费档位不存在")

        input_th, out_th, cache_th = _resolve_thresholds_from_request(
            request.input_token_threshold,
            request.out_token_threshold,
            request.cache_read_threshold,
            request.input_yuan_per_m,
            request.out_yuan_per_m,
            request.cache_yuan_per_m,
            existing=existing,
        )

        if request.clear_raw_token_threshold:
            raw_th = None
        elif request.raw_token_threshold is not None:
            raw_th = request.raw_token_threshold
        else:
            raw_th = existing.raw_token_threshold

        commission_rate = (
            _normalize_commission_rate(request.commission_rate)
            if request.commission_rate is not None
            else float(existing.commission_rate or 0)
        )
        period = (
            _normalize_time_period(request.time_period, strict=True)
            if request.time_period is not None
            else (existing.time_period or PeakValleyBillingConstants.PERIOD_NORMAL)
        )

        _validate_tier_thresholds(input_th, out_th, cache_th, raw_th)

        exists = await asyncio.to_thread(
            VendorModelModel.exists_tier,
            existing.vendor_id,
            existing.model_id,
            raw_th,
            tier_id,
            period,
        )
        if exists:
            label = "无上限" if raw_th is None else str(raw_th)
            raise HTTPException(
                status_code=400,
                detail=f"该供应商-模型已存在 raw_token_threshold={label}（时段 {period}）的档位"
            )

        await asyncio.to_thread(
            VendorModelModel.update_thresholds,
            tier_id,
            input_th,
            out_th,
            cache_th,
            raw_th,
            commission_rate,
            period,
        )

        logger.info(
            f"Updated vendor_model tier id={tier_id} input={input_th} out={out_th} "
            f"cache={cache_th} raw={raw_th} rate={commission_rate} period={period}"
        )
        return {
            "code": 0,
            "message": "计费档位已更新",
            "data": {
                "id": tier_id,
                "input_token_threshold": input_th,
                "out_token_threshold": out_th,
                "cache_read_threshold": cache_th,
                "raw_token_threshold": raw_th,
                "commission_rate": commission_rate,
                "time_period": period,
                "input_yuan_per_m": _yuan_per_m_from_threshold(input_th),
                "out_yuan_per_m": _yuan_per_m_from_threshold(out_th),
                "cache_yuan_per_m": _yuan_per_m_from_threshold(cache_th),
                "money": _money_snapshot(input_th, out_th, cache_th, commission_rate),
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update vendor model tier {tier_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/vendor-models/{tier_id}")
async def admin_delete_vendor_model_tier(
    tier_id: int = Path(...),
    auth_token: str = Header(None, alias="Authorization")
):
    """删除供应商模型计费档位"""
    await require_admin(auth_token)

    try:
        existing = await asyncio.to_thread(VendorModelModel.get_by_id, tier_id)
        if not existing:
            raise HTTPException(status_code=404, detail="计费档位不存在")

        ok = await asyncio.to_thread(VendorModelModel.delete, tier_id)
        if not ok:
            raise HTTPException(status_code=500, detail="删除失败")

        logger.info(
            f"Deleted vendor_model tier id={tier_id} vendor={existing.vendor_id} "
            f"model={existing.model_id}"
        )
        return {
            "code": 0,
            "message": "计费档位已删除",
            "data": {"id": tier_id}
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete vendor model tier {tier_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/models/{model_id}/billing/reset-defaults")
async def admin_reset_model_billing_defaults(
    model_id: int = Path(...),
    vendor_id: Optional[int] = Query(None, description="可选，仅还原该供应商；不传则还原全部默认供应商"),
    auth_token: str = Header(None, alias="Authorization"),
):
    """
    将模型计费档位还原为代码默认配置（config/default_vendor_model_billing.py）。

    - 会删除目标供应商-模型下现有全部档位后按默认重建
    - 仅支持目录中登记过的 (vendor, model)
    - vendor_id 可选：只还原该供应商；不传则还原该模型全部默认供应商
    """
    admin = await require_admin(auth_token)

    from config.default_vendor_model_billing import (
        get_default_for_vendor_model,
        list_defaults_for_model,
    )

    try:
        model = await asyncio.to_thread(ModelModel.get_by_id, model_id)
        if not model:
            raise HTTPException(status_code=404, detail="模型不存在")

        defaults = list_defaults_for_model(model.model_name)
        if not defaults:
            raise HTTPException(
                status_code=400,
                detail=f"模型 {model.model_name} 未在代码默认档位目录中登记，无法还原。"
                       f"请手动配置，或在 config/default_vendor_model_billing.py 中补充默认值。",
            )

        if vendor_id is not None:
            vendor = await asyncio.to_thread(VendorDAO.get_by_id, int(vendor_id))
            if not vendor:
                raise HTTPException(status_code=404, detail="供应商不存在")
            one = get_default_for_vendor_model(vendor.vendor_name, model.model_name)
            if not one:
                raise HTTPException(
                    status_code=400,
                    detail=f"供应商 {vendor.vendor_name} / 模型 {model.model_name} "
                           f"无代码默认档位，无法还原",
                )
            defaults = [one]

        applied = []
        skipped = []

        def _apply_one(vendor_name: str, tiers: list):
            vendor = VendorDAO.get_by_name(vendor_name)
            if not vendor:
                return None, f"数据库中不存在供应商 {vendor_name}"
            deleted = VendorModelModel.delete_by_vendor_and_model(vendor.id, model_id)
            created = []
            for tier_def in tiers:
                in_th, out_th, cache_th, raw_th, rate, period = _resolve_default_tier_thresholds(tier_def)
                new_id = VendorModelModel.create(
                    vendor.id,
                    model_id,
                    in_th,
                    out_th,
                    cache_th,
                    raw_th,
                    rate,
                    period,
                )
                created.append({
                    'id': new_id,
                    'raw_token_threshold': raw_th,
                    'input_token_threshold': in_th,
                    'out_token_threshold': out_th,
                    'cache_read_threshold': cache_th,
                    'commission_rate': rate,
                    'time_period': period,
                    'input_yuan_per_m': _yuan_per_m_from_threshold(in_th),
                    'out_yuan_per_m': _yuan_per_m_from_threshold(out_th),
                    'cache_yuan_per_m': _yuan_per_m_from_threshold(cache_th),
                })
            return {
                'vendor_id': vendor.id,
                'vendor_name': vendor_name,
                'deleted_count': deleted,
                'created_tiers': created,
            }, None

        for item in defaults:
            result, err = await asyncio.to_thread(
                _apply_one, item['vendor_name'], item.get('tiers') or []
            )
            if err:
                skipped.append({'vendor_name': item['vendor_name'], 'reason': err})
                continue
            applied.append(result)

        if not applied:
            detail = "；".join(s['reason'] for s in skipped) if skipped else "未应用任何默认档位"
            raise HTTPException(status_code=400, detail=detail)

        billing = await asyncio.to_thread(
            _build_model_billing_payload, model_id, model.model_name
        )
        logger.info(
            f"Reset billing defaults model={model_id} name={model.model_name} "
            f"applied={len(applied)} skipped={len(skipped)} "
            f"by admin={getattr(admin, 'id', None)}"
        )
        return {
            "code": 0,
            "message": f"已还原默认档位（{len(applied)} 个供应商）",
            "data": {
                "model_id": model_id,
                "model_name": model.model_name,
                "applied": applied,
                "skipped": skipped,
                "billing": billing,
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to reset billing defaults for model {model_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class BillingAiProposeRequest(BaseModel):
    instruction: str
    vendor_id: Optional[int] = None
    llm_model_id: Optional[int] = None
    llm_vendor_id: Optional[int] = None
    # 目标计费模式：normal=通用价格 / peak_valley=高峰低谷（决定 AI 生成哪种档位）
    target_mode: Optional[str] = None


class BillingAiApplyOp(BaseModel):
    op: str
    tier_id: Optional[int] = None
    vendor_id: Optional[int] = None
    before: Optional[dict] = None
    after: Optional[dict] = None


class BillingAiApplyRequest(BaseModel):
    ops: List[BillingAiApplyOp]


@router.post("/models/{model_id}/billing/ai-propose")
async def admin_billing_ai_propose(
    model_id: int = Path(...),
    request: BillingAiProposeRequest = ...,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    用大模型根据自然语言生成计费档位变更提案（不写库）。
    默认 LLM：deepseek / deepseek-v4-pro。
    """
    admin = await require_admin(auth_token)

    instruction = (request.instruction or "").strip()
    if not instruction:
        raise HTTPException(status_code=400, detail="请输入调整说明")

    try:
        model = await asyncio.to_thread(ModelModel.get_by_id, model_id)
        if not model:
            raise HTTPException(status_code=404, detail="模型不存在")

        billing = await asyncio.to_thread(
            _build_model_billing_payload, model_id, model.model_name
        )
        if request.vendor_id is not None:
            billing['vendors'] = [
                v for v in billing['vendors'] if v['vendor_id'] == request.vendor_id
            ]

        # 解析 AI 模型（默认 deepseek + deepseek-v4-pro）
        llm_vendor_id = request.llm_vendor_id
        llm_model_id = request.llm_model_id
        llm_model_name = None
        if not llm_model_id or not llm_vendor_id:
            def_v, def_m, def_name = await asyncio.to_thread(_resolve_default_billing_ai_llm)
            llm_vendor_id = llm_vendor_id or def_v
            llm_model_id = llm_model_id or def_m
            llm_model_name = def_name
        if llm_model_id and not llm_vendor_id:
            # 仅传 model_id 时取该模型任一 vendor 关联
            def _vendor_for_model(mid):
                from model.database import execute_query
                row = execute_query(
                    "SELECT vendor_id FROM vendor_model WHERE model_id = %s LIMIT 1",
                    (mid,), fetch_one=True
                )
                return row['vendor_id'] if row else None
            llm_vendor_id = await asyncio.to_thread(_vendor_for_model, llm_model_id)
        if not llm_model_id:
            raise HTTPException(
                status_code=400,
                detail="未找到默认模型 deepseek-v4-pro，请配置 DeepSeek 或指定 llm_model_id/llm_vendor_id"
            )
        llm_model_row = await asyncio.to_thread(ModelModel.get_by_id, llm_model_id)
        if not llm_model_row:
            raise HTTPException(status_code=400, detail="指定的 LLM 模型不存在")
        llm_model_name = llm_model_row.model_name

        current_json = json.dumps(billing, ensure_ascii=False, default=str)
        target_mode = _normalize_target_mode(request.target_mode)
        system_prompt = _build_billing_ai_system_prompt(
            model_id, model.model_name, current_json, target_mode
        )
        user_prompt = instruction

        def _call_llm():
            from llm.llm_client_factory import get_llm_client
            client = get_llm_client(llm_model_name, vendor_id=llm_vendor_id)
            # call_api 为同步阻塞，必须在线程中调用
            return client.call_api(
                model=llm_model_name,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.2,
                max_tokens=4096,
                auth_token=None,
                vendor_id=llm_vendor_id,
                model_id=llm_model_id,
                enable_thinking=False,
            )

        try:
            response = await asyncio.wait_for(
                asyncio.to_thread(_call_llm),
                timeout=float(AdminBillingConstants.AI_TIMEOUT_SEC),
            )
        except asyncio.TimeoutError:
            raise HTTPException(status_code=504, detail="AI 生成超时，请重试或换模型")
        except Exception as e:
            logger.error(f"Billing AI propose LLM failed: {e}")
            raise HTTPException(
                status_code=400,
                detail=f"调用大模型失败，请确认 DeepSeek API 已配置或改选其它模型: {e}"
            )

        content = ""
        try:
            content = response.choices[0].message.content or ""
        except Exception:
            content = str(response)

        try:
            parsed = _extract_json_object(content)
        except Exception as e:
            logger.error(f"Billing AI JSON parse failed: {e}; content={content[:500]}")
            raise HTTPException(status_code=400, detail=f"AI 返回无法解析为 JSON: {e}")

        # 大模型明确表示无法处理：直接 400 反馈，绝不生成可确认的错误方案
        if parsed.get('ok') is False or (
            not parsed.get('ops') and (parsed.get('error') or parsed.get('need_clarification'))
        ):
            err = (
                parsed.get('error')
                or parsed.get('need_clarification')
                or parsed.get('summary')
                or "无法可靠完成单位换算或生成方案"
            )
            raise HTTPException(
                status_code=400,
                detail=f"AI 无法处理：{err}"
            )
        # 兼容旧格式：有 ops 但未写 ok 字段时视为成功；ok=true 但无 ops 则拒绝
        if parsed.get('ok') is True and not (parsed.get('ops') or []):
            raise HTTPException(
                status_code=400,
                detail="AI 返回 ok=true 但未包含任何变更 ops，请换种描述重试"
            )

        # 构建当前 tier 索引
        tier_index = {}
        vendor_names = {}
        for v in (await asyncio.to_thread(VendorModelModel.list_by_model_id, model_id)):
            tier_index[v['id']] = v
            vendor_names[v['vendor_id']] = v.get('vendor_name')

        raw_ops = parsed.get('ops') or []
        ops_out = []
        for raw in raw_ops:
            op = (raw.get('op') or '').lower().strip()
            if op not in ('create', 'update', 'delete'):
                continue
            vendor_id = raw.get('vendor_id')
            tier_id = raw.get('tier_id')
            after_raw = raw.get('after') or {}

            if op == 'delete':
                if not tier_id or int(tier_id) not in tier_index:
                    continue
                before = _tier_fields_snapshot(tier_index[int(tier_id)])
                ops_out.append({
                    'op': 'delete',
                    'tier_id': int(tier_id),
                    'vendor_id': before['vendor_id'],
                    'vendor_name': vendor_names.get(before['vendor_id']),
                    'before': before,
                    'after': None,
                })
                continue

            # create / update：解析 after 中的元/百万或 threshold
            if op == 'update':
                if not tier_id or int(tier_id) not in tier_index:
                    continue
                existing_row = tier_index[int(tier_id)]
                vendor_id = existing_row['vendor_id']
                before = _tier_fields_snapshot(existing_row)
            else:
                if not vendor_id:
                    continue
                before = None
                vendor_id = int(vendor_id)

            try:
                in_th, out_th, cache_th = _resolve_thresholds_from_request(
                    after_raw.get('input_token_threshold'),
                    after_raw.get('out_token_threshold') or after_raw.get('output_token_threshold'),
                    after_raw.get('cache_read_threshold'),
                    after_raw.get('input_yuan_per_m'),
                    after_raw.get('out_yuan_per_m'),
                    after_raw.get('cache_yuan_per_m'),
                    existing=None if op == 'create' else type('E', (), {
                        'input_token_threshold': before['input_token_threshold'],
                        'output_token_threshold': before['out_token_threshold'],
                        'cache_read_threshold': before['cache_read_threshold'],
                    })(),
                )
                raw_th = after_raw.get('raw_token_threshold', ... )
                if raw_th is ...:
                    raw_th = before['raw_token_threshold'] if before else None
                elif raw_th == 'null' or raw_th == '':
                    raw_th = None
                rate = _normalize_commission_rate(
                    after_raw.get('commission_rate', before['commission_rate'] if before else 0)
                )
                # 时段：update 未提则保留原时段（不擅自改 normal）；create 用 AI 给定值(默认 normal)
                if op == 'update' and after_raw.get('time_period') is None:
                    period = before['time_period']
                else:
                    period = _normalize_time_period(after_raw.get('time_period'))
                _validate_tier_thresholds(in_th, out_th, cache_th, raw_th)
            except HTTPException:
                continue

            after = {
                'raw_token_threshold': raw_th,
                'time_period': period,
                'input_token_threshold': in_th,
                'out_token_threshold': out_th,
                'cache_read_threshold': cache_th,
                'commission_rate': rate,
                'input_yuan_per_m': _yuan_per_m_from_threshold(in_th),
                'out_yuan_per_m': _yuan_per_m_from_threshold(out_th),
                'cache_yuan_per_m': _yuan_per_m_from_threshold(cache_th),
                'money': _money_snapshot(in_th, out_th, cache_th, rate),
            }
            v_name = vendor_names.get(int(vendor_id))
            if not v_name:
                v_obj = await asyncio.to_thread(VendorDAO.get_by_id, int(vendor_id))
                v_name = v_obj.vendor_name if v_obj else f"vendor#{vendor_id}"
                vendor_names[int(vendor_id)] = v_name
            ops_out.append({
                'op': op,
                'tier_id': int(tier_id) if op == 'update' else None,
                'vendor_id': int(vendor_id),
                'vendor_name': v_name,
                'before': before,
                'after': after,
            })

        if not ops_out:
            raise HTTPException(
                status_code=400,
                detail="AI 未生成有效变更。若信息不足，模型应返回无法处理；"
                       "请用「元/百万 token」或明确写出「元/千 → 换算后」的输入/输出/缓存成本后重试。"
            )

        proposal = {
            'model_id': model_id,
            'model_name': model.model_name,
            'summary': parsed.get('summary') or 'AI 生成的计费调整方案',
            'ops': ops_out,
            'llm': {
                'vendor_id': llm_vendor_id,
                'model_id': llm_model_id,
                'model_name': llm_model_name,
            },
            'power_yuan': _power_yuan(),
        }
        logger.info(
            f"Billing AI propose model={model_id} ops={len(ops_out)} "
            f"by admin={getattr(admin, 'id', None)} llm={llm_model_name}"
        )
        return {"code": 0, "data": proposal}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed billing AI propose for model {model_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/models/{model_id}/billing/ai-apply")
async def admin_billing_ai_apply(
    model_id: int = Path(...),
    request: BillingAiApplyRequest = ...,
    auth_token: str = Header(None, alias="Authorization")
):
    """确认并应用 AI 计费档位变更提案。"""
    await require_admin(auth_token)

    if not request.ops:
        raise HTTPException(status_code=400, detail="ops 不能为空")

    try:
        model = await asyncio.to_thread(ModelModel.get_by_id, model_id)
        if not model:
            raise HTTPException(status_code=404, detail="模型不存在")

        applied = []
        # 顺序：delete → update → create，减少 raw 冲突
        ordered = sorted(
            request.ops,
            key=lambda o: {'delete': 0, 'update': 1, 'create': 2}.get((o.op or '').lower(), 9)
        )

        for item in ordered:
            op = (item.op or '').lower()
            if op == 'delete':
                if not item.tier_id:
                    raise HTTPException(status_code=400, detail="delete 需要 tier_id")
                existing = await asyncio.to_thread(VendorModelModel.get_by_id, item.tier_id)
                if not existing or existing.model_id != model_id:
                    raise HTTPException(status_code=409, detail=f"档位 {item.tier_id} 不存在或不属于该模型")
                if item.before:
                    # 乐观锁：关键字段与 before 不一致则拒绝
                    b = item.before
                    if (
                        existing.input_token_threshold != b.get('input_token_threshold')
                        or existing.output_token_threshold != b.get('out_token_threshold')
                        or existing.cache_read_threshold != b.get('cache_read_threshold')
                        or existing.raw_token_threshold != b.get('raw_token_threshold')
                    ):
                        raise HTTPException(status_code=409, detail="档位已被修改，请重新生成方案")
                await asyncio.to_thread(VendorModelModel.delete, item.tier_id)
                applied.append({'op': 'delete', 'tier_id': item.tier_id})

            elif op == 'update':
                if not item.tier_id or not item.after:
                    raise HTTPException(status_code=400, detail="update 需要 tier_id 与 after")
                existing = await asyncio.to_thread(VendorModelModel.get_by_id, item.tier_id)
                if not existing or existing.model_id != model_id:
                    raise HTTPException(status_code=409, detail=f"档位 {item.tier_id} 不存在或不属于该模型")
                if item.before:
                    b = item.before
                    if (
                        existing.input_token_threshold != b.get('input_token_threshold')
                        or existing.output_token_threshold != b.get('out_token_threshold')
                        or existing.cache_read_threshold != b.get('cache_read_threshold')
                        or existing.raw_token_threshold != b.get('raw_token_threshold')
                    ):
                        raise HTTPException(status_code=409, detail="档位已被修改，请重新生成方案")
                a = item.after
                in_th, out_th, cache_th = _resolve_thresholds_from_request(
                    a.get('input_token_threshold'),
                    a.get('out_token_threshold'),
                    a.get('cache_read_threshold'),
                    a.get('input_yuan_per_m'),
                    a.get('out_yuan_per_m'),
                    a.get('cache_yuan_per_m'),
                    existing=existing,
                )
                raw_th = a.get('raw_token_threshold', existing.raw_token_threshold)
                rate = _normalize_commission_rate(a.get('commission_rate', existing.commission_rate))
                period = _normalize_time_period(
                    a.get('time_period') if a.get('time_period') is not None
                    else (existing.time_period or PeakValleyBillingConstants.PERIOD_NORMAL)
                )
                _validate_tier_thresholds(in_th, out_th, cache_th, raw_th)
                exists = await asyncio.to_thread(
                    VendorModelModel.exists_tier, existing.vendor_id, model_id, raw_th, item.tier_id, period
                )
                if exists:
                    raise HTTPException(status_code=400, detail="分段上界与已有档位冲突")
                await asyncio.to_thread(
                    VendorModelModel.update_thresholds,
                    item.tier_id, in_th, out_th, cache_th, raw_th, rate, period,
                )
                applied.append({'op': 'update', 'tier_id': item.tier_id})

            elif op == 'create':
                if not item.after or not item.vendor_id:
                    raise HTTPException(status_code=400, detail="create 需要 vendor_id 与 after")
                a = item.after
                in_th, out_th, cache_th = _resolve_thresholds_from_request(
                    a.get('input_token_threshold'),
                    a.get('out_token_threshold'),
                    a.get('cache_read_threshold'),
                    a.get('input_yuan_per_m'),
                    a.get('out_yuan_per_m'),
                    a.get('cache_yuan_per_m'),
                )
                raw_th = a.get('raw_token_threshold')
                rate = _normalize_commission_rate(a.get('commission_rate', 0))
                period = _normalize_time_period(a.get('time_period'))
                _validate_tier_thresholds(in_th, out_th, cache_th, raw_th)
                exists = await asyncio.to_thread(
                    VendorModelModel.exists_tier, item.vendor_id, model_id, raw_th, None, period
                )
                if exists:
                    raise HTTPException(status_code=400, detail="分段上界与已有档位冲突")
                new_id = await asyncio.to_thread(
                    VendorModelModel.create,
                    item.vendor_id, model_id, in_th, out_th, cache_th, raw_th, rate, period,
                )
                applied.append({'op': 'create', 'tier_id': new_id})
            else:
                raise HTTPException(status_code=400, detail=f"未知 op: {item.op}")

        payload = await asyncio.to_thread(
            _build_model_billing_payload, model_id, model.model_name
        )
        return {
            "code": 0,
            "message": f"已应用 {len(applied)} 项变更",
            "data": {"applied": applied, "billing": payload},
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed billing AI apply for model {model_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/constants")
async def admin_get_constants(
    auth_token: str = Header(None, alias="Authorization")
):
    """获取系统中所有常量/枚举定义，用于管理后台常量参考页面"""
    await require_admin(auth_token)

    try:
        from config.constants_registry import build_constants_response
        return {
            "code": 0,
            "data": build_constants_response()
        }
    except Exception as e:
        logger.error(f"Failed to get constants: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class RetryGlobalEnabledRequest(BaseModel):
    enabled: bool


@router.put("/retry-global-enabled")
async def admin_update_retry_global_enabled(
    request: RetryGlobalEnabledRequest,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    更新供应商自动切换总开关

    商业版且许可证已激活可用；社区版或未激活返回 403
    """
    from config.strategy.edition_strategy import IS_COMMUNITY_EDITION

    await require_admin(auth_token)

    if IS_COMMUNITY_EDITION:
        raise HTTPException(status_code=403, detail="此功能仅商业版本可用，请购买商业版本后解锁该功能")

    if not _is_commercial_base_license_active():
        raise HTTPException(
            status_code=403,
            detail="此功能为商业版功能，请先激活商业许可证后再使用",
        )

    try:
        from config.config_util import set_dynamic_config_value
        set_dynamic_config_value(
            "retry_settings", "global_enabled",
            value=request.enabled,
            value_type="bool",
            description="供应商自动切换总开关"
        )
        logger.info(f"Retry global enabled set to {request.enabled}")

        return {
            "code": 0,
            "message": f"供应商自动切换已{'开启' if request.enabled else '关闭'}",
            "data": {"enabled": request.enabled}
        }
    except Exception as e:
        logger.error(f"Failed to update retry global enabled: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ==================== RunningHub 密钥池管理（商业版专属） ====================


def _require_enterprise_for_key_pool():
    """以企业 Provider 注册 + 商业许可证激活作为能力判断。"""
    from task.runninghub_key_pool import is_available
    if not is_available():
        raise HTTPException(status_code=403, detail="此功能仅商业版本可用")
    if not _is_commercial_base_license_active():
        raise HTTPException(
            status_code=403,
            detail="此功能为商业版功能，请先激活商业许可证后再使用",
        )


class RunningHubKeyRequest(BaseModel):
    """新增/更新密钥池中某个槽位的配置"""
    api_key: Optional[str] = None
    max_slots: Optional[int] = None
    label: Optional[str] = None
    enabled: Optional[bool] = None
    key_type: Optional[str] = None


@router.get("/runninghub-key-pool")
async def admin_get_runninghub_key_pool(
    auth_token: str = Header(None, alias="Authorization")
):
    """获取 RunningHub 密钥池聚合视图（含配置 + 运行态 + 当前占用，api_key 脱敏）"""
    await require_admin(auth_token)
    _require_enterprise_for_key_pool()
    try:
        from task.runninghub_key_pool import get_pool_overview_async
        from config.config_util import get_dynamic_config_value
        overview = await get_pool_overview_async()
        global_api_key = await asyncio.to_thread(
            get_dynamic_config_value, 'runninghub', 'api_key', default=''
        )
        return {
            "code": 0,
            "data": {
                "pool": overview,
                "global_api_key_configured": bool(
                    global_api_key
                ),
            }
        }
    except Exception as e:
        logger.error(f"Failed to get runninghub key pool: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/runninghub-key-pool/{index}/raw")
async def admin_get_runninghub_key_raw(
    index: int = Path(..., ge=1, le=20),
    auth_token: str = Header(None, alias="Authorization")
):
    """查看某密钥明文（敏感，仅管理员）"""
    await require_admin(auth_token)
    _require_enterprise_for_key_pool()
    try:
        from task.runninghub_key_pool import get_key_raw_async
        api_key = await get_key_raw_async(index)
        return {"code": 0, "data": {"index": index, "api_key": api_key}}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=e.args[0])
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get runninghub key raw {index}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/runninghub-key-pool/{index}")
async def admin_set_runninghub_key(
    index: int = Path(..., ge=1, le=20),
    request: RunningHubKeyRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    """新增/更新密钥池中某个槽位的配置（仅配置项，运行态由系统维护）"""
    admin = await require_admin(auth_token)
    _require_enterprise_for_key_pool()
    if request is None:
        raise HTTPException(status_code=400, detail="请求体不能为空")
    if request.key_type is not None and request.key_type not in RUNNINGHUB_KEY_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"key_type 必须为 {'/'.join(RUNNINGHUB_KEY_TYPES)} 之一",
        )
    try:
        from task.runninghub_key_pool import set_key_async
        updated = await set_key_async(
            index,
            api_key=request.api_key,
            max_slots=request.max_slots,
            label=request.label,
            enabled=request.enabled,
            key_type=request.key_type,
            updated_by=admin.id,
        )

        logger.info(f"Admin {admin.id} updated runninghub key pool slot {index}: {updated}")
        return {"code": 0, "message": f"密钥槽位 {index} 已更新", "data": {"updated": updated}}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to set runninghub key pool slot {index}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/runninghub-key-pool/{index}")
async def admin_delete_runninghub_key(
    index: int = Path(..., ge=1, le=20),
    auth_token: str = Header(None, alias="Authorization")
):
    """删除密钥池中某个槽位（清空所有配置与运行态）"""
    await require_admin(auth_token)
    _require_enterprise_for_key_pool()
    try:
        from task.runninghub_key_pool import delete_key_async
        deleted = await delete_key_async(index)
        logger.info(f"Deleted runninghub key pool slot {index} ({deleted} fields)")
        return {"code": 0, "message": f"密钥槽位 {index} 已删除", "data": {"deleted": deleted}}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to delete runninghub key pool slot {index}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/runninghub-key-pool/{index}/reset-circuit")
async def admin_reset_runninghub_circuit(
    index: int = Path(..., ge=1, le=20),
    auth_token: str = Header(None, alias="Authorization")
):
    """手动重置某密钥的熔断状态（fail_count 清零、恢复 ENABLED）"""
    await require_admin(auth_token)
    _require_enterprise_for_key_pool()
    try:
        from task.runninghub_key_pool import reset_circuit_async
        ok = await reset_circuit_async(index)
        if not ok:
            raise HTTPException(status_code=400, detail="无法重置全局密钥(index=0)")
        return {"code": 0, "message": f"密钥槽位 {index} 熔断状态已重置"}
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to reset runninghub circuit {index}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ==================== 渠道推广等级管理 ====================

class ChannelLevelRequest(BaseModel):
    level: int  # 0-未开通佣金 1-推广链接(算力) 2-渠道佣金(现金)


@router.put("/users/{user_id}/channel-level")
async def set_user_channel_level(
    user_id: int = Path(...),
    payload: ChannelLevelRequest = None,
    auth_token: str = Header(None, alias="Authorization"),
):
    """设置用户渠道推广等级（仅管理员）。

    等级：0-默认（邀请链接仅算力） 1-兼容推广链接（仅算力） 2-渠道佣金（现金）。
    默认用户始终可用邀请链接获取算力；仅 level=2 才产生渠道现金佣金。
    """
    admin = await require_admin(auth_token)
    if payload is None or payload.level not in ChannelLevel.VALID:
        raise HTTPException(status_code=400, detail="无效的渠道推广等级（0/1/2）")

    target = await asyncio.to_thread(UsersModel.get_by_id, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="目标用户不存在")

    affected = await asyncio.to_thread(UsersModel.set_channel_level, user_id, payload.level)
    logging.info(
        f"[Admin] 渠道推广等级变更: user={user_id} level={payload.level} "
        f"by admin={admin.id} affected={affected}"
    )
    return {
        "code": 0,
        "data": {
            "target_user_id": user_id,
            "channel_level": payload.level,
            "commission_enabled": ChannelLevel.is_commission_enabled(payload.level),
        },
    }


@router.get("/users/{user_id}/channel-level")
async def get_user_channel_level(
    user_id: int = Path(...),
    auth_token: str = Header(None, alias="Authorization"),
):
    """查询用户渠道推广等级（仅管理员）。"""
    await require_admin(auth_token)
    target = await asyncio.to_thread(UsersModel.get_by_id, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="目标用户不存在")
    level = getattr(target, 'channel_level', ChannelLevel.NONE) or ChannelLevel.NONE
    return {
        "code": 0,
        "data": {
            "target_user_id": user_id,
            "channel_level": level,
            "commission_enabled": ChannelLevel.is_commission_enabled(level),
        },
    }
