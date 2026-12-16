"""
用户偏好 API 路由（演示模式）

社区版/无 enterprise 模块时，此路由提供演示数据。
真实的供应商切换逻辑在 enterprise/routes/user.py 中。
"""
from fastapi import APIRouter, HTTPException, Header, Query
from pydantic import BaseModel
from typing import Optional, Dict, List, Any
import asyncio
import logging

from model.users import UsersModel
from model.user_tokens import UserTokensModel
from model.user_preferences import (
    PREF_TYPE_POWER_BUDGET,
    PREF_TYPE_POWER_CONFIRM,
    PREF_TYPE_RETRY_PRICE_TOLERANCE,
    UserPreferencesModel,
)
from config.constant import (
    NICKNAME_MAX_LEN,
    PREF_WORLD_ID_GLOBAL,
    RETRY_PRICE_TOLERANCE_DEFAULT_PERCENT,
    RETRY_PRICE_TOLERANCE_MAX_PERCENT,
    RETRY_PRICE_TOLERANCE_MIN_PERCENT,
)
from model.implementation_power import ImplementationPowerModel
from model.implementation_stats_cache import ImplementationStatsCacheModel
from config.unified_config import UnifiedConfigRegistry, TaskCategory, get_implementation_id
from utils.config_checker import check_implementation_config_exists
from config.strategy.edition_strategy import IS_COMMUNITY_EDITION

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/user", tags=["user"])


class ImplementationPreferenceRequest(BaseModel):
    task_key: str
    implementation_name: str
    locked: bool = False


class PowerConfirmRequest(BaseModel):
    threshold: int


def _require_user_id(auth_token: Optional[str]) -> int:
    if not auth_token:
        raise HTTPException(status_code=401, detail="需要登录")
    if auth_token.startswith("Bearer "):
        auth_token = auth_token[7:]
    user_id = UserTokensModel.get_user_id_by_token(auth_token)
    if not user_id:
        raise HTTPException(status_code=401, detail="无效或已过期的认证信息")
    return user_id


@router.get("/implementation-preferences")
async def get_implementation_preferences(
    auth_token: str = Header(None, alias="Authorization")
):
    """
    获取用户所有实现方偏好

    返回格式：
    {
        "code": 0,
        "data": {
            "preferences": {
                "image_edit": "gemini_duomi_v1",
                "image_to_video": "sora2_duomi_v1"
            },
            "available_implementations": {
                "image_edit": [
                    {"name": "gemini_duomi_v1", "display_name": "多米", "computing_power": 2}
                ]
            }
        }
    }
    """
    # 移除 "Bearer " 前缀
    if not auth_token:
        raise HTTPException(status_code=401, detail="需要登录")

    if auth_token.startswith("Bearer "):
        auth_token = auth_token[7:]

    # 验证 token 并获取用户ID
    user_id = await asyncio.to_thread(UserTokensModel.get_user_id_by_token, auth_token)
    if not user_id:
        raise HTTPException(status_code=401, detail="无效或已过期的认证信息")

    # 获取用户信息
    user = await asyncio.to_thread(UsersModel.get_by_id, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")

    # 获取当前激活组的偏好与固定标记
    current_prefs = await asyncio.to_thread(UsersModel.get_all_preferences, user_id)
    current_locks = await asyncio.to_thread(UsersModel.get_all_locks, user_id)

    # 获取所有任务类型及其可选实现方
    all_task_configs = UnifiedConfigRegistry.get_all()
    available_implementations = {}
    # 每个任务「已配置且启用」的实现方名字集合（不受下方纳入阈值影响），
    # 用于识别偏好指向的实现方已停用/未配置的失效偏好
    enabled_by_task = {}

    # 一次性加载所有统计数据（仅商业版）
    stats_map = {}
    if not IS_COMMUNITY_EDITION:
        stats_cache = await asyncio.to_thread(ImplementationStatsCacheModel.get_by_days, 7)
        for stat in stats_cache:
            key = f"{stat['type']}_{stat['impl_id']}"
            stats_map[key] = {
                'success_rate': float(stat['success_rate']) if stat['success_rate'] else 0,
                'avg_duration_ms': int(stat['avg_duration_ms']) if stat['avg_duration_ms'] else 0,
                'total_count': int(stat['total_count']) if stat['total_count'] else 0
            }

    # 定义分类分组
    category_groups = {
        'image': [TaskCategory.IMAGE_EDIT, TaskCategory.TEXT_TO_IMAGE, TaskCategory.VISUAL_ENHANCE],
        'video': [TaskCategory.IMAGE_TO_VIDEO, TaskCategory.TEXT_TO_VIDEO],
    }

    for task_config in all_task_configs:
        # 只处理有多个可选实现方的任务
        if not task_config.implementations or len(task_config.implementations) <= 1:
            continue

        # 过滤出已配置且启用的实现方
        impls = []
        for impl_name in task_config.implementations:
            # 检查实现方是否已配置
            if not check_implementation_config_exists(impl_name):
                continue

            impl_config = UnifiedConfigRegistry.get_implementation(impl_name)
            if impl_config and impl_config.is_enabled(task_config.driver_name):
                # 使用与后台一致的方式获取 display_name
                display_name = impl_config.display_name

                # 对于 API 聚合器站点，从 system_config 读取站点名称
                if impl_config.site_number is not None:
                    try:
                        from config.config_util import get_dynamic_config_value
                        site_id = f"site_{impl_config.site_number}"
                        site_name = get_dynamic_config_value("api_aggregator", site_id, "name", default=site_id)
                        display_name = site_name
                    except Exception:
                        pass

                # 对于非聚合站点，优先使用数据库配置的 display_name
                else:
                    db_config = ImplementationPowerModel.get_config(impl_name, task_config.driver_name)
                    if db_config and db_config.get('display_name'):
                        display_name = db_config['display_name']

                # 获取算力配置（使用与后台一致的方法）
                power_configs = ImplementationPowerModel.get_all_powers_for_implementation(impl_name, task_config.driver_name)

                # 优先从数据库获取固定算力
                computing_power = power_configs.get(None)  # None 表示固定算力

                # 如果没有固定算力配置，尝试获取第一个时长的算力
                if computing_power is None and power_configs:
                    # 过滤掉 None 键，获取第一个时长的算力
                    duration_powers = {k: v for k, v in power_configs.items() if k is not None}
                    if duration_powers:
                        # 获取最小时长的算力
                        min_duration = min(duration_powers.keys())
                        computing_power = duration_powers[min_duration]

                # 如果数据库也没有配置，回退到代码默认值
                if computing_power is None:
                    computing_power = impl_config.default_computing_power
                    # 如果默认值是字典，取第一个值
                    if isinstance(computing_power, dict) and computing_power:
                        computing_power = list(computing_power.values())[0]

                # 获取该实现方的统计数据（仅商业版）
                impl_stats = None
                if not IS_COMMUNITY_EDITION:
                    impl_id = get_implementation_id(impl_name)
                    stat_key = f"{task_config.id}_{impl_id}"
                    impl_stats = stats_map.get(stat_key, None)

                impls.append({
                    "name": impl_name,
                    "display_name": display_name,
                    "computing_power": computing_power,
                    "enabled": True,
                    "stats": impl_stats
                })

        # 记录该任务当前全部可用实现方（含仅剩 1 个的情形），供失效偏好判定
        enabled_by_task[task_config.key] = {impl["name"] for impl in impls}

        # 只保留有可选实现方的任务（≥1 即纳入；只有 1 个实现时也展示，便于用户确认供应商）
        if len(impls) >= 1:
            # 确定任务所属的分类组
            category_group = None
            for group_name, categories in category_groups.items():
                if task_config.category in categories or any(cat in categories for cat in task_config.categories):
                    category_group = group_name
                    break

            available_implementations[task_config.key] = {
                "name": task_config.name,
                "category": task_config.category,
                "category_group": category_group,
                "implementations": impls
            }

    # 社区版且没有可用实现方时，返回示例数据
    if IS_COMMUNITY_EDITION and len(available_implementations) == 0:
        available_implementations = {
            "gemini-2.5-flash-image-preview": {
                "name": "nano-banana",
                "category": "image_edit",
                "category_group": "image",
                "implementations": [
                    {"name": "gemini_duomi_v1", "display_name": "yw", "computing_power": 95, "enabled": True, "stats": None},
                    {"name": "comfiy", "display_name": "ComfyUI", "computing_power": 92, "enabled": True, "stats": None}
                ]
            },
            "gemini-3-pro-image-preview": {
                "name": "nano-banana-Pro",
                "category": "image_edit",
                "category_group": "image",
                "implementations": [
                    {"name": "gemini_duomi_v1", "display_name": "yw", "computing_power": 98, "enabled": True, "stats": None},
                    {"name": "comfiy", "display_name": "ComfyUI", "computing_power": 95, "enabled": True, "stats": None}
                ]
            },
            "gemini-3.1-flash-image-preview": {
                "name": "nano-banana-2",
                "category": "image_edit",
                "category_group": "image",
                "implementations": [
                    {"name": "gemini_duomi_v1", "display_name": "yw", "computing_power": 96, "enabled": True, "stats": None},
                    {"name": "comfiy", "display_name": "ComfyUI", "computing_power": 93, "enabled": True, "stats": None}
                ]
            }
        }

    # 自愈：偏好指向的实现方已停用/未配置时，清除该偏好与固定标记。
    # 否则供应商从设置界面消失后固定标记仍残留：任务持续失败，且设置界面无法解除
    for task_key in [k for k, impl_name in current_prefs.items()
                     if impl_name not in enabled_by_task.get(k, set())]:
        try:
            await asyncio.to_thread(UsersModel.clear_implementation_preference, user_id, task_key)
            current_prefs.pop(task_key, None)
            current_locks.pop(task_key, None)
            logger.info(f"Cleared stale implementation preference: user={user_id}, task={task_key}")
        except Exception as e:
            logger.error(f"Failed to clear stale preference for user {user_id}, task {task_key}: {e}")

    return {
        "code": 0,
        "data": {
            "preferences": current_prefs,
            "locks": current_locks,
            "available_implementations": available_implementations,
            "is_community_edition": IS_COMMUNITY_EDITION
        }
    }


@router.put("/implementation-preference")
async def set_implementation_preference(
    request: ImplementationPreferenceRequest,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    设置单个任务类型的实现方偏好（演示模式）

    不实际保存到数据库。
    """
    # 移除 "Bearer " 前缀
    if not auth_token:
        raise HTTPException(status_code=401, detail="需要登录")

    if auth_token.startswith("Bearer "):
        auth_token = auth_token[7:]

    # 验证 token 有效性
    user_id = await asyncio.to_thread(UserTokensModel.get_user_id_by_token, auth_token)
    if not user_id:
        raise HTTPException(status_code=401, detail="无效或已过期的认证信息")

    if request.locked and not (request.implementation_name or "").strip():
        raise HTTPException(status_code=400, detail="固定供应商需要先选择实现方")

    logger.info(
        f"[Demo] User {user_id} attempted to set preference "
        f"{request.task_key}={request.implementation_name}, locked={request.locked}"
    )

    return {
        "code": 0,
        "message": "演示模式：偏好未实际保存",
        "is_demo": True
    }


@router.delete("/implementation-preference")
async def delete_implementation_preference(
    task_key: str = Query(...),
    auth_token: str = Header(None, alias="Authorization")
):
    """
    清除单个任务类型的实现方偏好（演示模式）

    不实际操作数据库。
    """
    # 移除 "Bearer " 前缀
    if not auth_token:
        raise HTTPException(status_code=401, detail="需要登录")

    if auth_token.startswith("Bearer "):
        auth_token = auth_token[7:]

    # 验证 token 有效性
    user_id = await asyncio.to_thread(UserTokensModel.get_user_id_by_token, auth_token)
    if not user_id:
        raise HTTPException(status_code=401, detail="无效或已过期的认证信息")

    logger.info(f"[Demo] User {user_id} attempted to clear preference {task_key}")

    return {
        "code": 0,
        "message": "演示模式：偏好未实际清除",
        "is_demo": True
    }


def _power_confirm_payload(user_id: int) -> Dict:
    from script_writer_core.agents.power_confirm import get_effective_thresholds, get_platform_thresholds
    soft, hard, is_custom = get_effective_thresholds(str(user_id))
    default_threshold, _ = get_platform_thresholds()
    return {
        "threshold": soft,
        "is_custom": is_custom,
        "default_threshold": default_threshold,
        "hard_threshold": hard,
    }


@router.get("/power-confirm")
async def get_power_confirm(auth_token: str = Header(None, alias="Authorization")):
    """获取当前用户的算力自动确认上限。"""
    user_id = _require_user_id(auth_token)
    return {"code": 0, "data": _power_confirm_payload(user_id)}


@router.put("/power-confirm")
async def set_power_confirm(
    request: PowerConfirmRequest,
    auth_token: str = Header(None, alias="Authorization"),
):
    """设置当前用户的算力自动确认上限。"""
    from script_writer_core.agents.power_confirm import validate_threshold
    user_id = _require_user_id(auth_token)
    try:
        threshold = validate_threshold(request.threshold)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    UserPreferencesModel.upsert(
        str(user_id),
        PREF_WORLD_ID_GLOBAL,
        PREF_TYPE_POWER_CONFIRM,
        {"threshold": threshold},
    )
    return {"code": 0, "data": _power_confirm_payload(user_id)}


@router.delete("/power-confirm")
async def delete_power_confirm(auth_token: str = Header(None, alias="Authorization")):
    """删除用户自定义上限，回退平台默认。"""
    user_id = _require_user_id(auth_token)
    UserPreferencesModel.delete(str(user_id), PREF_WORLD_ID_GLOBAL, PREF_TYPE_POWER_CONFIRM)
    return {"code": 0, "data": _power_confirm_payload(user_id)}


class UpdateNicknameRequest(BaseModel):
    nickname: str


def apply_nickname_change(user_id: int, nickname: str) -> Dict[str, str]:
    """昵称修改的共享业务逻辑。

    api/user.py 的 /api/user/nickname（社区版挂载）与 server.py 的同名路由
    （enterprise 模块 load 失败时 api/user router 不会挂载，见 server.py 回退逻辑）
    都调用本函数，保证两种挂载路径行为一致：空串=重置随机默认昵称，非空 ≤ NICKNAME_MAX_LEN。

    Raises:
        HTTPException: 昵称超长（400）
    """
    trimmed = (nickname or '').strip()
    if trimmed and len(trimmed) > NICKNAME_MAX_LEN:
        raise HTTPException(status_code=400, detail=f"昵称不能超过 {NICKNAME_MAX_LEN} 个字符")
    saved = UsersModel.update_nickname(user_id, trimmed)
    logger.info(f"Updated nickname for user {user_id}")
    return {"nickname": saved, "display_name": saved}


@router.put("/nickname")
async def update_nickname(
    request: UpdateNicknameRequest,
    auth_token: str = Header(None, alias="Authorization"),
):
    """设置当前用户昵称；传空串则清除并重新分配随机趣味默认昵称。"""
    if not auth_token:
        raise HTTPException(status_code=401, detail="需要登录")
    if auth_token.startswith("Bearer "):
        auth_token = auth_token[7:]
    user_id = await asyncio.to_thread(UserTokensModel.get_user_id_by_token, auth_token)
    if not user_id:
        raise HTTPException(status_code=401, detail="无效或已过期的认证信息")

    data = await asyncio.to_thread(apply_nickname_change, user_id, request.nickname or '')
    return {"code": 0, "data": data}


class PowerBudgetRequest(BaseModel):
    limit: int


def _power_budget_payload(user_id: int) -> Dict:
    from script_writer_core.agents.power_budget import (
        _resolve_platform_default,
        resolve_user_power_budget,
    )

    limit, is_custom = resolve_user_power_budget(str(user_id))
    return {
        "limit": limit,
        "is_custom": is_custom,
        "default_limit": _resolve_platform_default(),
    }


@router.get("/power-budget")
async def get_power_budget(auth_token: str = Header(None, alias="Authorization")):
    """获取当前用户的单次任务算力上限。"""
    user_id = _require_user_id(auth_token)
    return {"code": 0, "data": _power_budget_payload(user_id)}


@router.put("/power-budget")
async def set_power_budget(
    request: PowerBudgetRequest,
    auth_token: str = Header(None, alias="Authorization"),
):
    """设置当前用户的单次任务算力上限（0 表示不限制）。"""
    from script_writer_core.agents.power_budget import validate_power_budget_limit

    user_id = _require_user_id(auth_token)
    try:
        limit = validate_power_budget_limit(request.limit)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    UserPreferencesModel.upsert(
        str(user_id),
        PREF_WORLD_ID_GLOBAL,
        PREF_TYPE_POWER_BUDGET,
        {"limit": limit},
    )
    return {"code": 0, "data": _power_budget_payload(user_id)}


@router.delete("/power-budget")
async def delete_power_budget(auth_token: str = Header(None, alias="Authorization")):
    """删除用户自定义的单次任务算力上限，回退平台默认。"""
    user_id = _require_user_id(auth_token)
    UserPreferencesModel.delete(str(user_id), PREF_WORLD_ID_GLOBAL, PREF_TYPE_POWER_BUDGET)
    return {"code": 0, "data": _power_budget_payload(user_id)}


class RetryPriceToleranceRequest(BaseModel):
    enabled: bool
    # 请求未带 threshold 时取默认档 130%（body 缺省兜底；前端开启态正常都会显式传）
    threshold: int = RETRY_PRICE_TOLERANCE_DEFAULT_PERCENT


def validate_retry_price_tolerance_threshold(threshold: Any) -> int:
    """校验价格差异百分比：闭区间 [MIN, MAX] 的整数（bool 不是合法值）。"""
    if not isinstance(threshold, int) or isinstance(threshold, bool):
        raise ValueError("差异百分比必须是整数")
    if not (RETRY_PRICE_TOLERANCE_MIN_PERCENT <= threshold <= RETRY_PRICE_TOLERANCE_MAX_PERCENT):
        raise ValueError(
            f"差异百分比须在 {RETRY_PRICE_TOLERANCE_MIN_PERCENT} ~ "
            f"{RETRY_PRICE_TOLERANCE_MAX_PERCENT} 之间"
        )
    return threshold


def _retry_price_tolerance_payload(user_id: int) -> Dict:
    """读取用户级自动替换实现方价格差异上限；未开启或值非法时返回关闭态。

    关闭态也回传保存的 threshold（若有），前端重新开启时保留上次输入。
    """
    try:
        pref = UserPreferencesModel.get(
            str(user_id), PREF_WORLD_ID_GLOBAL, PREF_TYPE_RETRY_PRICE_TOLERANCE,
        )
    except Exception:
        # 库表异常时按未设置处理，接口可用性优先
        pref = None
    value = pref.get_value() if pref else None
    stored_threshold = None
    if isinstance(value, dict):
        try:
            stored_threshold = validate_retry_price_tolerance_threshold(value.get("threshold"))
        except ValueError:
            stored_threshold = None
    enabled = isinstance(value, dict) and bool(value.get("enabled")) and stored_threshold is not None
    return {"enabled": enabled, "threshold": stored_threshold}


@router.get("/retry-price-tolerance")
async def get_retry_price_tolerance(auth_token: str = Header(None, alias="Authorization")):
    """获取当前用户的自动替换实现方价格差异上限。"""
    user_id = _require_user_id(auth_token)
    return {"code": 0, "data": _retry_price_tolerance_payload(user_id)}


@router.put("/retry-price-tolerance")
async def set_retry_price_tolerance(
    request: RetryPriceToleranceRequest,
    auth_token: str = Header(None, alias="Authorization"),
):
    """设置当前用户的自动替换实现方价格差异上限。

    enabled=true 时 threshold 必须合法；enabled=false 表示不限制（重试可换任意
    价格的实现方），threshold 存默认值便于用户重新开启时兜底。
    """
    user_id = _require_user_id(auth_token)
    try:
        threshold = validate_retry_price_tolerance_threshold(request.threshold)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    UserPreferencesModel.upsert(
        str(user_id),
        PREF_WORLD_ID_GLOBAL,
        PREF_TYPE_RETRY_PRICE_TOLERANCE,
        {"enabled": bool(request.enabled), "threshold": threshold},
    )
    return {"code": 0, "data": _retry_price_tolerance_payload(user_id)}
