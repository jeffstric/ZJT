"""
管理员 API 路由：自托管 ComfyUI 实例池（从 api/admin.py 拆出，控制主文件体积）

涵盖三块（URL 前缀仍为 /api/admin，对外行为不变）：
- 仙宫云一键开通（用户 Token deploy 公开镜像，费用归用户）
- 通用实例池管理（provider 注册表驱动：成员编辑/摘池/关机/熔断重置/池设置）
- 优云智算一键开通（运营方 AccessKey 创建 Postpay 实例，费用归运营方）
"""
from fastapi import APIRouter, HTTPException, Header, Path
from pydantic import BaseModel
from typing import Optional
import asyncio
import json
import logging
import re
import threading
from datetime import datetime

from api.admin import require_admin
from model.ai_tools import AIToolsModel, parse_extra_config_dict
from services.comfyui_instance_pool_db import comfyui_instance_pool_db_lock as _pool_db_lock
from services.system_config_batch_service import batch_update_system_configs
from config.config_util import get_current_env
from config.unified_config import DriverImplementationId
from config.constant import (
    COMFYUI_INSTANCE_POOL_MAX,
    COMFYUI_POOL_STRATEGY_LEAST_BUSY,
    COMFYUI_POOL_STRATEGY_ROUND_ROBIN,
)
from task.visual_drivers.comfyui_instance_pool_registry import (
    PoolProviderSpec,
    get_pool_provider,
    list_pool_providers,
)
from task.visual_drivers.comfyui_instance_pool import InstancePoolDeadError
from task.visual_drivers.compshare_instance_manager import (
    CompshareApiError,
    compshare_instance_manager,
)
from task.visual_drivers.xiangongyun_instance_manager import (
    XiangongyunApiError,
    xiangongyun_instance_manager,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["admin"])

# ==================== 仙宫云一键开通（deploy 公开镜像） ====================
# 流程：admin 粘贴用户自己的仙宫云 Token → deploy 提交（返回实例 id）→ 前端轮询
# confirm 单步推进状态 → 实例 running 且 ComfyUI 就绪时写入 xiangongyun.api_key /
# instance_uuid 两键配置。费用归属核心：deploy 必须用用户 token，实例与费用都归
# 用户本人，禁止用运营方 token 代开。两个端点均为"每次请求只做一步"的非阻塞设计。

_XGY_INSTANCE_UUID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")


class XgyProvisionRequest(BaseModel):
    token: str
    force: bool = False


class XgyProvisionConfirmRequest(BaseModel):
    token: str
    force: bool = False


def _validate_xgy_instance_uuid(instance_uuid: str) -> str:
    uuid = (instance_uuid or "").strip()
    if not _XGY_INSTANCE_UUID_RE.match(uuid):
        raise HTTPException(status_code=400, detail="实例 UUID 格式不正确")
    return uuid


def _translate_xgy_provision_error(exc: Exception) -> str:
    """只保留平台可操作错误信息，绝不包含访问 token。"""
    msg = str(getattr(exc, "msg", "") or exc)
    lowered = msg.lower()
    if any(k in msg for k in ("令牌", "token", "Token")):
        return ("仙宫云访问令牌无效或已过期：请到 www.xiangongyun.com → 控制台 → 账号管理"
                " → 访问令牌 重新生成令牌后重新粘贴")
    if "余额" in msg or "balance" in lowered:
        return ("仙宫云账户余额不足：请先充值（建议 ≥¥10；GPU ¥1.59/时开机计费，"
                "关机后磁盘约 ¥2.3/月）后重试")
    if any(k in msg for k in ("库存", "无货", "售罄", "资源不足", "GPU不足", "GPU 不足")) or "stock" in lowered:
        return "当前 GPU 型号暂时无货：请稍后重试，或到仙宫云控制台手动选择其他卡型"
    return f"仙宫云平台返回错误：{msg}" if msg else "仙宫云平台调用失败，请稍后重试"


_XGY_POOL_CONFIG_LOCK = threading.RLock()


def _xgy_pool_db_lock():
    return _pool_db_lock("xiangongyun")


def _xgy_assert_instance_idle(instance_uuid: str, include_legacy_unbound: bool = False) -> None:
    """同时检查 DB 持久化绑定和本进程计数，覆盖 acquire→提交全窗口。"""
    active = AIToolsModel.count_active_comfyui_instance_tasks(
        "xiangongyun",
        instance_uuid,
        legacy_implementation_id=(
            DriverImplementationId.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1
            if include_legacy_unbound else None
        ),
    )
    active = max(active, xiangongyun_instance_manager.instance_active_tasks(instance_uuid))
    if active > 0:
        raise HTTPException(status_code=409, detail="实例仍有活跃任务，待任务完成后才能变更绑定")


def _xgy_prepare_destroy(instance_uuid: str, include_legacy_unbound: bool) -> None:
    try:
        xiangongyun_instance_manager.suspend_instance(instance_uuid)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    try:
        _xgy_assert_instance_idle(instance_uuid, include_legacy_unbound)
    except Exception:
        xiangongyun_instance_manager.resume_instance(instance_uuid)
        raise


def _xgy_slot_config_key(slot: int, field: str = "instance_uuid") -> str:
    return "xiangongyun.instance_uuid" if slot == 0 else f"xiangongyun.pool.{slot}.{field}"


def _xgy_conflict_detail(snapshot: dict, pool_full: bool = False) -> dict:
    members = snapshot["members"]
    return {
        "message": (
            f"仙宫云实例池已满（{len(members)}/{COMFYUI_INSTANCE_POOL_MAX}）"
            if pool_full else
            f"已绑定 {len(members)} 台仙宫云实例；继续将新开一台加入实例池，请确认后再试"
        ),
        "existing_uuid": members[0].instance_id if members else "",
        "pool_size": len(members),
        "max_instances": COMFYUI_INSTANCE_POOL_MAX,
        "pool_full": pool_full,
    }


def _xgy_assert_primary_replaceable(snapshot: dict) -> None:
    primary = next((m for m in snapshot["slots"] if m.slot == 0), None)
    if primary:
        _xgy_assert_instance_idle(primary.instance_id, include_legacy_unbound=True)


def _xgy_provision_preflight(force: bool) -> dict:
    """同步 DB 预检，整个函数由 Web 路由在线程中调用。"""
    snapshot = xiangongyun_instance_manager.get_pool_snapshot()
    members = snapshot["members"]
    if members and not force:
        raise HTTPException(
            status_code=409,
            detail=_xgy_conflict_detail(snapshot, len(members) >= COMFYUI_INSTANCE_POOL_MAX),
        )
    if len(members) >= COMFYUI_INSTANCE_POOL_MAX:
        _xgy_assert_primary_replaceable(snapshot)
    return snapshot


def _xgy_allocate_binding(instance_uuid: str, token: str, force: bool, updated_by: int) -> dict:
    """confirm 时重新读池并分配最低空槽；池满 force 仅替换主绑定。"""
    with _XGY_POOL_CONFIG_LOCK, _xgy_pool_db_lock():
        snapshot = xiangongyun_instance_manager.get_pool_snapshot()
        slots = snapshot["slots"]
        members = snapshot["members"]
        existing = next((m for m in slots if m.instance_id == instance_uuid), None)
        if existing:
            return {
                "config_key": _xgy_slot_config_key(existing.slot),
                "pool_index": existing.slot,
                "pool_size": len(members),
                "already_bound": True,
                "replaced_uuid": "",
            }

        primary = next((m for m in slots if m.slot == 0), None)
        target_slot = None
        replaced_uuid = ""
        if primary is None and len(members) < COMFYUI_INSTANCE_POOL_MAX:
            target_slot = 0
        else:
            used_slots = {m.slot for m in slots}
            target_slot = next(
                (slot for slot in range(1, COMFYUI_INSTANCE_POOL_MAX) if slot not in used_slots),
                None,
            )
        if target_slot is None:
            if not force:
                raise HTTPException(
                    status_code=409,
                    detail=_xgy_conflict_detail(snapshot, pool_full=True),
                )
            _xgy_assert_primary_replaceable(snapshot)
            target_slot = 0
            replaced_uuid = primary.instance_id if primary else ""

        config_key = _xgy_slot_config_key(target_slot)
        result = batch_update_system_configs(
            env=get_current_env(),
            configs=[("xiangongyun.api_key", token), (config_key, instance_uuid)],
            updated_by=updated_by,
        )
        if result.get("errors"):
            raise HTTPException(
                status_code=500,
                detail="实例已就绪，但写入系统配置失败：请在管理后台手动填写仙宫云配置",
            )
        return {
            "config_key": config_key,
            "pool_index": target_slot,
            "pool_size": len(members) if replaced_uuid else len(members) + 1,
            "already_bound": False,
            "replaced_uuid": replaced_uuid,
        }


def _xgy_remove_pool_bindings(instance_uuid: str, updated_by: int) -> dict:
    """在调用方持有的锁内清除该 UUID 的主/扩展槽及备注，并注销运行态。"""
    with _XGY_POOL_CONFIG_LOCK:
        snapshot = xiangongyun_instance_manager.get_pool_snapshot()
        matched = [m for m in snapshot["slots"] if m.instance_id == instance_uuid]
        configs = []
        for member in matched:
            configs.append((_xgy_slot_config_key(member.slot), ""))
            if member.slot > 0:
                configs.append((_xgy_slot_config_key(member.slot, "note"), ""))
        if configs:
            result = batch_update_system_configs(
                env=get_current_env(), configs=configs, updated_by=updated_by,
            )
            if result.get("errors"):
                raise HTTPException(
                    status_code=500,
                    detail="实例已销毁，但清理池配置失败：请手动清空对应仙宫云实例槽位",
                )
        xiangongyun_instance_manager.unregister_instance(instance_uuid)
        return {
            "binding_cleared": bool(matched),
            "removed_config_keys": [key for key, _value in configs],
            "pool_size": max(0, len(snapshot["members"]) - (1 if matched else 0)),
        }


def _xgy_destroy_instance_with_guard(instance_uuid: str, updated_by: int) -> dict:
    """与调度器预留共用 DB 锁，覆盖活跃检查、平台销毁和摘池全过程。"""
    with _XGY_POOL_CONFIG_LOCK, _xgy_pool_db_lock():
        snapshot = xiangongyun_instance_manager.get_pool_snapshot()
        api_key = str(snapshot["api_key"] or "").strip()
        if not api_key:
            raise HTTPException(
                status_code=400,
                detail="未配置仙宫云访问令牌，无法销毁实例：请先在配置中填写该实例所属账号的令牌",
            )
        include_legacy = any(m.slot == 0 and m.instance_id == instance_uuid for m in snapshot["slots"])
        _xgy_prepare_destroy(instance_uuid, include_legacy)
        try:
            xiangongyun_instance_manager.destroy_instance(
                api_key, snapshot["base_url"], instance_uuid,
            )
        except Exception:
            xiangongyun_instance_manager.resume_instance(instance_uuid)
            raise
        return _xgy_remove_pool_bindings(instance_uuid, updated_by)


@router.post("/xiangongyun/provision")
async def admin_provision_xiangongyun_instance(
    request: XgyProvisionRequest,
    auth_token: str = Header(None, alias="Authorization")
):
    """提交新实例 deploy；confirm 就绪后才加入池，避免选中未就绪实例。"""
    admin = await require_admin(auth_token)
    token = (request.token or "").strip()
    if not token:
        raise HTTPException(status_code=400, detail="请先粘贴仙宫云访问令牌")

    # 配置读取与容量检查也离开事件循环；满池/二次确认在产生费用前拦截。
    snapshot = await asyncio.to_thread(_xgy_provision_preflight, request.force)
    try:
        instance_uuid = await asyncio.to_thread(
            xiangongyun_instance_manager.deploy_instance, token, snapshot["base_url"]
        )
    except XiangongyunApiError as exc:
        logger.warning(f"仙宫云一键开通 deploy 失败: code={exc.code}")
        raise HTTPException(status_code=400, detail=_translate_xgy_provision_error(exc))
    except Exception as exc:
        logger.error(f"仙宫云一键开通 deploy 异常: {type(exc).__name__}")
        raise HTTPException(status_code=502, detail="仙宫云平台调用失败，请稍后重试；若持续失败请检查网络与平台状态")

    logger.info(f"仙宫云一键开通 deploy 已提交: uuid={instance_uuid}, admin={admin.id}")
    return {
        "code": 0,
        "message": "实例部署已提交，镜像拉取约需数分钟（部署期间不计费），请保持本窗口开启",
        "data": {
            "instance_uuid": instance_uuid,
            "pool_size": len(snapshot["members"]),
            "max_instances": COMFYUI_INSTANCE_POOL_MAX,
        },
    }


@router.post("/xiangongyun/provision/{instance_uuid}/confirm")
async def admin_confirm_xiangongyun_provision(
    instance_uuid: str = Path(...),
    request: XgyProvisionConfirmRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    """一键开通进度单步推进：查询实例状态与 ComfyUI 就绪，就绪即写入配置。

    前端约 15s 轮询一次；done=true 表示配置已写入、可直接提交 type 37 任务。
    token 仅用于平台查询与写配置，绝不写入日志或 URL。
    """
    admin = await require_admin(auth_token)
    token = ((request.token if request else "") or "").strip()
    if not token:
        raise HTTPException(status_code=400, detail="缺少仙宫云访问令牌")
    uuid = _validate_xgy_instance_uuid(instance_uuid)
    force = bool(request.force if request else False)

    snapshot = await asyncio.to_thread(xiangongyun_instance_manager.get_pool_snapshot)
    probe = await asyncio.to_thread(
        xiangongyun_instance_manager.probe_provision_status, token, snapshot["base_url"], uuid
    )
    status = str(probe.get("status") or "")
    comfy_ready = bool(probe.get("comfy_ready"))

    config_written = False
    binding = None
    if status == "running" and comfy_ready:
        binding = await asyncio.to_thread(
            _xgy_allocate_binding, uuid, token, force, admin.id
        )
        config_written = True
        await asyncio.to_thread(
            xiangongyun_instance_manager.register_provisioned_instance, uuid
        )
        logger.info(
            f"仙宫云实例已就绪并入池: uuid={uuid}, slot={binding['pool_index']}, admin={admin.id}"
        )

    data = {
        "status": status,
        "comfy_ready": comfy_ready,
        "config_written": config_written,
        "done": config_written,
        "config_key": "",
        "pool_index": None,
        "pool_size": len(snapshot["members"]),
    }
    if binding:
        data.update(binding)
    return {"code": 0, "data": data}


@router.post("/xiangongyun/provision/{instance_uuid}/destroy")
async def admin_destroy_xiangongyun_instance(
    instance_uuid: str = Path(...),
    auth_token: str = Header(None, alias="Authorization")
):
    """销毁平台实例并移除所有匹配池槽；活跃实例拒绝销毁。"""
    admin = await require_admin(auth_token)
    uuid = _validate_xgy_instance_uuid(instance_uuid)

    try:
        removal = await asyncio.to_thread(_xgy_destroy_instance_with_guard, uuid, admin.id)
    except XiangongyunApiError as exc:
        logger.warning(f"仙宫云实例销毁失败: uuid={uuid}, code={exc.code}")
        raise HTTPException(status_code=400, detail=_translate_xgy_provision_error(exc))
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"仙宫云实例销毁异常: uuid={uuid}, {type(exc).__name__}")
        raise HTTPException(status_code=502, detail="仙宫云平台调用失败，请稍后重试")
    logger.info(
        f"仙宫云实例已销毁并摘池: uuid={uuid}, admin={admin.id}, "
        f"binding_cleared={removal['binding_cleared']}"
    )
    return {
        "code": 0,
        "message": f"实例 {uuid} 已销毁" + ("，池配置已清理" if removal["binding_cleared"] else ""),
        "data": {"instance_uuid": uuid, **removal},
    }


# ==================== 通用自托管 ComfyUI 实例池管理 ====================

_POOL_INSTANCE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")


class ComfyUIInstancePoolMemberRequest(BaseModel):
    instance_id: str
    note: str = ""
    # 管理员禁用：实例保留在池里但不再分配新任务（None = 不改动该字段）。
    disabled: Optional[bool] = None
    # 强制解绑：实例上仍有活跃任务时，是否解除绑定并继续改配置。
    force: bool = False


class ComfyUIInstancePoolSettingsRequest(BaseModel):
    strategy: Optional[str] = None
    # 空闲自动关机总开关 / 阈值（None = 不修改）。关闭后实例不会因空闲自动关机、
    # 会持续计费，需人工或控制台定时关机。
    idle_shutdown_enabled: Optional[bool] = None
    idle_shutdown_minutes: Optional[int] = None


def _require_pool_provider(provider: str) -> PoolProviderSpec:
    spec = get_pool_provider(provider)
    if spec is None:
        raise HTTPException(status_code=404, detail=f"未知的 ComfyUI 实例池 provider: {provider}")
    return spec


def _pool_capabilities_payload(spec: PoolProviderSpec) -> dict:
    capabilities = spec.capabilities
    return {
        "provision": capabilities.provision,
        "destroy": capabilities.destroy,
        "provision_action": capabilities.provision_action,
        "destroy_url_template": capabilities.destroy_url_template,
    }


def _pool_member_payload(
    spec: PoolProviderSpec,
    slot: int,
    member,
    runtime: dict,
    active_tasks_db: int = 0,
    active_task_ids: Optional[list] = None,
) -> dict:
    now = datetime.now().timestamp()
    configured = bool(member and member.instance_id)
    if runtime.get("shutdown_in_progress"):
        state = "removing"
    elif runtime.get("permanently_dead"):
        state = "dead"
    elif runtime.get("circuit_open_until", 0) > now:
        state = "circuit_open"
    elif runtime.get("half_open_in_flight"):
        state = "half_open"
    elif runtime.get("busy_until", 0) > now:
        state = "busy"
    else:
        state = "enabled"
    disabled = bool(getattr(member, "disabled", False)) if member else False
    return {
        "slot": slot,
        "primary": slot == 0,
        "configured": configured,
        "instance_id": member.instance_id if configured else "",
        "note": member.note if configured else "",
        "disabled": disabled,
        "runtime": runtime,
        # DB 侧跨进程活跃任务数（与 409 拦截口径一致）；runtime.active_tasks
        # 是本进程内存计数，两者可能不同，管理页以 DB 口径为准。
        "active_tasks_db": active_tasks_db,
        "active_task_ids": list(active_task_ids or []),
        "state": state if configured else "empty",
    }


def _pool_snapshot_payload(spec: PoolProviderSpec) -> dict:
    snapshot = spec.manager.get_pool_snapshot()
    members = []
    active_tasks_total = 0
    for slot in range(spec.pool_max):
        member = next((item for item in snapshot["slots"] if item.slot == slot), None)
        runtime = (
            spec.manager.get_instance_runtime(member.instance_id)
            if member and member.instance_id else spec.manager.get_instance_runtime("")
        )
        active_tasks_db = 0
        active_task_ids = []
        if member and member.instance_id:
            active_rows = AIToolsModel.list_active_comfyui_instance_tasks(
                spec.provider, member.instance_id,
                legacy_implementation_id=spec.legacy_implementation_id,
            )
            active_tasks_db = len(active_rows)
            active_task_ids = [row.get("id") for row in active_rows if row.get("id")]
            active_tasks_total += active_tasks_db
        members.append(
            _pool_member_payload(spec, slot, member, runtime, active_tasks_db, active_task_ids)
        )
    return {
        "provider": spec.provider,
        "label": spec.label,
        "config_prefix": spec.config_prefix,
        "strategy": snapshot.get("strategy") or COMFYUI_POOL_STRATEGY_LEAST_BUSY,
        # 空闲自动关机设置（管理页开关初始化用；关闭后实例不会自动关机）
        "idle_shutdown_enabled": bool(snapshot.get("idle_shutdown_enabled", True)),
        "idle_shutdown_minutes": snapshot.get("idle_shutdown_minutes"),
        "api_key_configured": bool(snapshot.get("api_key")),
        "pool_size": len(snapshot["members"]),
        "pool_max": spec.pool_max,
        "capabilities": _pool_capabilities_payload(spec),
        "members": members,
        # 本池当前并发任务数（DB 跨进程口径，与 409 拦截一致）。
        "active_tasks_total": active_tasks_total,
    }


def _pool_provider_summary_payload(spec: PoolProviderSpec) -> dict:
    snapshot = spec.manager.get_pool_snapshot()
    return {
        "provider": spec.provider,
        "label": spec.label,
        "config_prefix": spec.config_prefix,
        "pool_size": len(snapshot["members"]),
        "pool_max": spec.pool_max,
        "api_key_configured": bool(snapshot.get("api_key")),
        "capabilities": _pool_capabilities_payload(spec),
    }


def _pool_member_config_key(spec: PoolProviderSpec, slot: int, field: str = "instance_uuid") -> str:
    """槽位配置键；槽位 0 是主实例（{prefix}.instance_uuid），其余字段走 {prefix}.{field}。"""
    if slot == 0:
        if field == "instance_uuid":
            return f"{spec.config_prefix}.instance_uuid"
        return f"{spec.config_prefix}.{field}"
    return f"{spec.config_prefix}.pool.{slot}.{field}"


def _validate_pool_slot(spec: PoolProviderSpec, slot: int) -> None:
    if slot < 0 or slot >= spec.pool_max:
        raise HTTPException(status_code=400, detail=f"槽位必须在 0..{spec.pool_max - 1} 之间")


def _validate_pool_instance_id(instance_id: str) -> str:
    value = (instance_id or "").strip()
    if not _POOL_INSTANCE_ID_RE.match(value):
        raise HTTPException(status_code=400, detail="实例 ID 格式不正确（4-64 位字母数字、下划线或中划线）")
    return value


def _pool_active_task_rows(spec: PoolProviderSpec, instance_id: str) -> list:
    """列出绑定到某实例的活跃任务（DB 跨进程口径，与 409 判定一致）。"""
    return AIToolsModel.list_active_comfyui_instance_tasks(
        spec.provider,
        instance_id,
        legacy_implementation_id=spec.legacy_implementation_id,
    )


def _pool_instance_platform_alive(spec: PoolProviderSpec, instance_id: str) -> Optional[bool]:
    """探测实例在平台侧是否还存在；None = 探测失败/未配置凭据（不阻断 409）。"""
    try:
        spec.manager.query_instance_status(instance_id)
    except InstancePoolDeadError:
        return False
    except Exception:
        return None
    return True


def _pool_instance_idle_conflict_detail(
    spec: PoolProviderSpec, instance_id: str, active_rows: list, mem_active: int,
) -> str:
    """构造带上下文的 409 文案：阻塞任务号 + 平台侧实例是否还存在。"""
    task_ids = [row.get("id") for row in active_rows if row.get("id")]
    ids_text = ", ".join(f"#{tid}" for tid in task_ids[:10]) or "未知"
    if len(task_ids) > 10:
        ids_text += f" 等 {len(task_ids)} 个"
    alive = _pool_instance_platform_alive(spec, instance_id)
    if alive is False:
        alive_text = "该实例在平台侧已不存在，建议强制摘池并重新配置实例"
    elif alive is None:
        alive_text = "平台侧状态探测失败，若实例已被释放请强制摘池"
    else:
        alive_text = "该实例在平台侧仍存在，可等待任务完成后重试，或强制解绑"
    count = max(len(active_rows), mem_active)
    return (
        f"实例 {instance_id} 仍有 {count} 个活跃任务（{ids_text}）；{alive_text}"
    )


def _assert_pool_instance_idle(
    spec: PoolProviderSpec, instance_id: str, force: bool = False,
) -> list:
    """校验实例无活跃任务；返回活跃任务行（供 force 解绑使用）。

    force=True 时不抛 409，交由调用方解绑后继续改配置。
    """
    active_rows = _pool_active_task_rows(spec, instance_id)
    mem_active = spec.manager.instance_active_tasks(instance_id)
    if len(active_rows) > 0 or mem_active > 0:
        if not force:
            raise HTTPException(
                status_code=409,
                detail=_pool_instance_idle_conflict_detail(
                    spec, instance_id, active_rows, mem_active,
                ),
            )
        return active_rows
    return active_rows


def _unbind_pool_instance_tasks(
    spec: PoolProviderSpec, instance_id: str, active_rows: list,
) -> list:
    """强制解绑：解除任务与实例的绑定（任务本身继续重试），并归还进程内计数。

    按决策口径：只解绑，不改任务 status —— 任务下一轮重试会重新 acquire 到
    池内其他实例；若实例在平台侧已不存在，由永久失效判定负责最终收敛。
    """
    unbound = []
    for row in active_rows:
        task_id = row.get("id")
        if not task_id:
            continue
        try:
            spec.manager.release_instance(task_id, instance_id)
        except Exception as exc:  # 计数归还失败不阻断解绑
            logger.warning(
                "强制解绑时归还实例计数失败: provider=%s, instance=%s, task=%s, error=%s",
                spec.provider, instance_id, task_id, exc,
            )
        ai_tool = AIToolsModel.get_by_id(task_id)
        if ai_tool is None:
            continue
        extra = parse_extra_config_dict(getattr(ai_tool, "extra_config", None))
        binding = extra.get("comfyui_instance")
        if isinstance(binding, dict) and binding.get("instance_id") == instance_id:
            extra.pop("comfyui_instance", None)
            AIToolsModel.update_only_fields(
                task_id, extra_config=json.dumps(extra, ensure_ascii=False),
            )
        unbound.append(task_id)
    return unbound


def _set_pool_member(
    spec: PoolProviderSpec,
    slot: int,
    request: ComfyUIInstancePoolMemberRequest,
    updated_by: int,
) -> dict:
    with _XGY_POOL_CONFIG_LOCK, _pool_db_lock(spec.provider):
        _validate_pool_slot(spec, slot)
        instance_id = _validate_pool_instance_id(request.instance_id)
        note = (request.note or "").strip()
        snapshot = spec.manager.get_pool_snapshot()
        current = next((item for item in snapshot["slots"] if item.slot == slot), None)
        current_id = current.instance_id if current else ""
        current_note = current.note if current else ""
        current_disabled = bool(getattr(current, "disabled", False)) if current else False
        disabled = current_disabled if request.disabled is None else bool(request.disabled)

        unbound_tasks = []
        if instance_id != current_id:
            duplicated = next(
                (item for item in snapshot["slots"] if item.slot != slot and item.instance_id == instance_id),
                None,
            )
            if duplicated:
                raise HTTPException(status_code=409, detail=f"实例已配置在槽位 {duplicated.slot}")
            if current_id:
                active_rows = _assert_pool_instance_idle(
                    spec, current_id, force=request.force,
                )
                if request.force:
                    unbound_tasks = _unbind_pool_instance_tasks(
                        spec, current_id, active_rows,
                    )

        configs = [(_pool_member_config_key(spec, slot), instance_id)]
        if slot > 0:
            configs.append((_pool_member_config_key(spec, slot, "note"), note))
        if disabled != current_disabled:
            configs.append((
                _pool_member_config_key(spec, slot, "disabled"),
                "1" if disabled else "0",
            ))
        result = batch_update_system_configs(
            env=get_current_env(), configs=configs, updated_by=updated_by,
        )
        if result.get("errors"):
            raise HTTPException(status_code=500, detail="实例池配置写入失败，请稍后重试")

        if current_id and current_id != instance_id:
            spec.manager.unregister_instance(current_id)
        if instance_id != current_id or current_note != note or disabled != current_disabled:
            spec.manager.register_provisioned_instance(instance_id)
        return {
            "updated": True,
            "slot": slot,
            "instance_id": instance_id,
            "disabled": disabled,
            "unbound_tasks": unbound_tasks,
        }


def _remove_pool_member(
    spec: PoolProviderSpec, slot: int, updated_by: int, force: bool = False,
) -> dict:
    with _XGY_POOL_CONFIG_LOCK, _pool_db_lock(spec.provider):
        _validate_pool_slot(spec, slot)
        snapshot = spec.manager.get_pool_snapshot()
        current = next((item for item in snapshot["slots"] if item.slot == slot), None)
        current_id = current.instance_id if current else ""
        current_note = current.note if current else ""
        if not current_id and not current_note:
            raise HTTPException(status_code=404, detail="该槽位未配置实例")
        unbound_tasks = []
        if current_id:
            active_rows = _assert_pool_instance_idle(spec, current_id, force=force)
            if force:
                unbound_tasks = _unbind_pool_instance_tasks(spec, current_id, active_rows)

        configs = []
        if current_id:
            configs.append((_pool_member_config_key(spec, slot), ""))
        if slot > 0 and current_note:
            configs.append((_pool_member_config_key(spec, slot, "note"), ""))
        if configs:
            result = batch_update_system_configs(
                env=get_current_env(), configs=configs, updated_by=updated_by,
            )
            if result.get("errors"):
                raise HTTPException(status_code=500, detail="实例池配置清理失败，请稍后重试")
        if current_id:
            spec.manager.unregister_instance(current_id)
        return {
            "removed": True,
            "slot": slot,
            "instance_id": current_id,
            "unbound_tasks": unbound_tasks,
        }


def _reset_pool_member_circuit(spec: PoolProviderSpec, slot: int) -> dict:
    with _XGY_POOL_CONFIG_LOCK, _pool_db_lock(spec.provider):
        _validate_pool_slot(spec, slot)
        snapshot = spec.manager.get_pool_snapshot()
        current = next((item for item in snapshot["slots"] if item.slot == slot), None)
        if not current or not current.instance_id:
            raise HTTPException(status_code=404, detail="该槽位未配置实例")
        spec.manager.reset_instance_circuit(current.instance_id)
        return {"reset": True, "slot": slot, "instance_id": current.instance_id}


def _shutdown_pool_member(spec: PoolProviderSpec, slot: int) -> dict:
    """手动关机：要求该实例上没有任何活跃任务（DB 跨进程 + 本进程内存都查）。

    与「销毁实例」不同：这里只停机（GPU 停费），实例与数据都保留，后续可再次
    开机使用。池锁覆盖"查活跃 → 平台关机"全过程，避免与调度器预留竞争。
    """
    with _XGY_POOL_CONFIG_LOCK, _pool_db_lock(spec.provider):
        _validate_pool_slot(spec, slot)
        snapshot = spec.manager.get_pool_snapshot()
        current = next((item for item in snapshot["slots"] if item.slot == slot), None)
        if not current or not current.instance_id:
            raise HTTPException(status_code=404, detail="该槽位未配置实例")
        instance_id = current.instance_id
        active_rows = _pool_active_task_rows(spec, instance_id)
        mem_active = spec.manager.instance_active_tasks(instance_id)
        if active_rows or mem_active:
            ids_text = ", ".join(
                f"#{row.get('id')}" for row in active_rows[:10] if row.get("id")
            ) or "未知"
            raise HTTPException(
                status_code=409,
                detail=(
                    f"实例 {instance_id} 仍有 {max(len(active_rows), mem_active)} 个活跃任务"
                    f"（{ids_text}），无法关机；可先禁用该实例，等任务跑完后再关机"
                ),
            )
        try:
            result = spec.manager.shutdown_instance(instance_id)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"slot": slot, "instance_id": instance_id, **result}


def _update_pool_settings(
    spec: PoolProviderSpec,
    request: ComfyUIInstancePoolSettingsRequest,
    updated_by: int,
) -> dict:
    configs = []
    response = {}
    if request.strategy is not None:
        strategy = (request.strategy or "").strip().lower()
        if strategy not in (COMFYUI_POOL_STRATEGY_LEAST_BUSY, COMFYUI_POOL_STRATEGY_ROUND_ROBIN):
            raise HTTPException(
                status_code=400,
                detail=f"strategy 必须为 {COMFYUI_POOL_STRATEGY_LEAST_BUSY} 或 {COMFYUI_POOL_STRATEGY_ROUND_ROBIN}",
            )
        configs.append((f"{spec.config_prefix}.pool.strategy", strategy))
        response["strategy"] = strategy
    if request.idle_shutdown_enabled is not None:
        configs.append((
            f"{spec.config_prefix}.idle_shutdown_enabled",
            "1" if request.idle_shutdown_enabled else "0",
        ))
        response["idle_shutdown_enabled"] = bool(request.idle_shutdown_enabled)
    if request.idle_shutdown_minutes is not None:
        minutes = int(request.idle_shutdown_minutes)
        if minutes < 1 or minutes > 1440:
            raise HTTPException(status_code=400, detail="idle_shutdown_minutes 必须在 1~1440 之间")
        configs.append((f"{spec.config_prefix}.idle_shutdown_minutes", str(minutes)))
        response["idle_shutdown_minutes"] = minutes
    if not configs:
        raise HTTPException(status_code=400, detail="未提供任何设置项（strategy / idle_shutdown_*）")
    with _XGY_POOL_CONFIG_LOCK, _pool_db_lock(spec.provider):
        result = batch_update_system_configs(
            env=get_current_env(),
            configs=configs,
            updated_by=updated_by,
        )
        if result.get("errors"):
            raise HTTPException(status_code=500, detail="实例池设置写入失败，请稍后重试")
        return response


@router.get("/comfyui-instance-pools")
async def admin_list_comfyui_instance_pools(
    auth_token: str = Header(None, alias="Authorization")
):
    await require_admin(auth_token)

    def _load():
        return [_pool_provider_summary_payload(spec) for spec in list_pool_providers()]

    return {"code": 0, "data": {"providers": await asyncio.to_thread(_load)}}


@router.get("/comfyui-instance-pools/{provider}")
async def admin_get_comfyui_instance_pool(
    provider: str = Path(...),
    auth_token: str = Header(None, alias="Authorization")
):
    await require_admin(auth_token)
    spec = _require_pool_provider(provider)
    return {"code": 0, "data": await asyncio.to_thread(_pool_snapshot_payload, spec)}


@router.put("/comfyui-instance-pools/{provider}/members/{slot}")
async def admin_set_comfyui_instance_pool_member(
    provider: str = Path(...),
    slot: int = Path(..., ge=0),
    request: ComfyUIInstancePoolMemberRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    admin = await require_admin(auth_token)
    spec = _require_pool_provider(provider)
    if request is None:
        raise HTTPException(status_code=400, detail="请求体不能为空")
    data = await asyncio.to_thread(_set_pool_member, spec, slot, request, admin.id)
    logger.info(
        "ComfyUI 实例池成员已更新: provider=%s, slot=%s, admin=%s",
        provider, slot, admin.id,
    )
    return {"code": 0, "message": "实例槽位已更新", "data": data}


@router.delete("/comfyui-instance-pools/{provider}/members/{slot}")
async def admin_remove_comfyui_instance_pool_member(
    provider: str = Path(...),
    slot: int = Path(..., ge=0),
    force: bool = False,
    auth_token: str = Header(None, alias="Authorization")
):
    admin = await require_admin(auth_token)
    spec = _require_pool_provider(provider)
    data = await asyncio.to_thread(_remove_pool_member, spec, slot, admin.id, force)
    logger.info(
        "ComfyUI 实例池成员已移除: provider=%s, slot=%s, admin=%s, force=%s, unbound=%s",
        provider, slot, admin.id, force, data.get("unbound_tasks"),
    )
    message = "实例已从池移除（平台实例未销毁）"
    if data.get("unbound_tasks"):
        message += f"；已解绑 {len(data['unbound_tasks'])} 个活跃任务"
    return {"code": 0, "message": message, "data": data}


@router.post("/comfyui-instance-pools/{provider}/members/{slot}/shutdown")
async def admin_shutdown_comfyui_instance_pool_member(
    provider: str = Path(...),
    slot: int = Path(..., ge=0),
    auth_token: str = Header(None, alias="Authorization")
):
    """手动关机（仅停机省 GPU 费，实例与数据保留）；与「销毁实例」语义不同。"""
    admin = await require_admin(auth_token)
    spec = _require_pool_provider(provider)
    data = await asyncio.to_thread(_shutdown_pool_member, spec, slot)
    logger.info(
        "ComfyUI 实例池成员已手动关机: provider=%s, slot=%s, admin=%s, result=%s",
        provider, slot, admin.id, data,
    )
    message = "实例已关机（实例与数据保留，可再次开机使用）" if data.get("shutdown") else "实例当前无需关机"
    return {"code": 0, "message": message, "data": data}


@router.post("/comfyui-instance-pools/{provider}/members/{slot}/reset-circuit")
async def admin_reset_comfyui_instance_pool_circuit(
    provider: str = Path(...),
    slot: int = Path(..., ge=0),
    auth_token: str = Header(None, alias="Authorization")
):
    await require_admin(auth_token)
    spec = _require_pool_provider(provider)
    data = await asyncio.to_thread(_reset_pool_member_circuit, spec, slot)
    return {"code": 0, "message": "实例熔断状态已重置", "data": data}


@router.put("/comfyui-instance-pools/{provider}/settings")
async def admin_update_comfyui_instance_pool_settings(
    provider: str = Path(...),
    request: ComfyUIInstancePoolSettingsRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    admin = await require_admin(auth_token)
    spec = _require_pool_provider(provider)
    if request is None:
        raise HTTPException(status_code=400, detail="请求体不能为空")
    data = await asyncio.to_thread(_update_pool_settings, spec, request, admin.id)
    return {"code": 0, "message": "实例池策略已更新", "data": data}


# ==================== 优云智算一键开通（运营方 AccessKey 创建 Postpay 实例） ====================
# 与仙宫云一键开通（用户粘贴自己的 token，费用归用户）的关键差异：compshare 用运营方
# AccessKey ID/Secret（系统配置 compshare.public_key/private_key，UI 称 AccessKey）创建实例，费用归运营方账号，
# 因此无 token 输入环节；SSH 密码取 compshare.ssh_password（开通后开机拉起 ComfyUI
# 与池共用同一密码）。流程：provision 提交（秒回实例 ID）→ 前端约 15s 轮询 confirm
# → 实例 running 且 ComfyUI 就绪时写入 compshare 槽位配置 → destroy 销毁并摘池。

_COMPSHARE_POOL_CONFIG_LOCK = threading.RLock()


class CompshareProvisionRequest(BaseModel):
    force: bool = False


class CompshareProvisionConfirmRequest(BaseModel):
    force: bool = False


def _validate_compshare_instance_id(instance_id: str) -> str:
    uuid = (instance_id or "").strip()
    if not _POOL_INSTANCE_ID_RE.match(uuid):
        raise HTTPException(status_code=400, detail="实例 ID 格式不正确")
    return uuid


def _translate_compshare_provision_error(exc: Exception) -> str:
    """只保留平台可操作错误信息，绝不包含 AccessKey/SSH 密码。"""
    msg = str(getattr(exc, "msg", "") or exc)
    lowered = msg.lower()
    if "签名" in msg or any(k in lowered for k in ("signature", "credential", "public key", "private key", "auth")):
        return ("优云智算 API 密钥无效：请到 console.compshare.cn 控制台 → 账户中心 → API 密钥"
                " 核对 AccessKey ID/Secret 后重新填写")
    if "余额" in msg or "balance" in lowered or "arrear" in lowered or "欠费" in msg:
        return ("优云智算账户余额不足或已欠费：请先充值后重试（Postpay 按小时计费，"
                "关机不收计算费；当前档位见系统配置 compshare.provision.*）")
    if any(k in msg for k in ("库存", "无货", "售罄", "资源不足", "不足")) or "stock" in lowered:
        return "当前 GPU 型号暂时无货：请稍后重试，或到优云智算控制台手动选择其他卡型"
    if "ProjectId" in msg or "project" in lowered:
        return "项目 ID 校验失败：请核对 compshare.project_id 是否为该账号的默认项目"
    return f"优云智算平台返回错误：{msg}" if msg else "优云智算平台调用失败，请稍后重试"


def _compshare_slot_config_key(slot: int, field: str = "instance_uuid") -> str:
    return "compshare.instance_uuid" if slot == 0 else f"compshare.pool.{slot}.{field}"


def _compshare_assert_instance_idle(instance_id: str) -> None:
    """同时检查 DB 持久化绑定和本进程计数，覆盖 acquire→提交全窗口。"""
    active = AIToolsModel.count_active_comfyui_instance_tasks(
        "compshare", instance_id, legacy_implementation_id=None
    )
    active = max(active, compshare_instance_manager.instance_active_tasks(instance_id))
    if active > 0:
        raise HTTPException(status_code=409, detail="实例仍有活跃任务，待任务完成后才能变更绑定")


def _compshare_conflict_detail(snapshot: dict, pool_full: bool = False) -> dict:
    members = snapshot["members"]
    return {
        "message": (
            f"优云智算实例池已满（{len(members)}/{COMFYUI_INSTANCE_POOL_MAX}）"
            if pool_full else
            f"已绑定 {len(members)} 台优云智算实例；继续将新开一台加入实例池，请确认后再试"
        ),
        "existing_uuid": members[0].instance_id if members else "",
        "pool_size": len(members),
        "max_instances": COMFYUI_INSTANCE_POOL_MAX,
        "pool_full": pool_full,
    }


def _compshare_assert_primary_replaceable(snapshot: dict) -> None:
    primary = next((m for m in snapshot["slots"] if m.slot == 0), None)
    if primary:
        _compshare_assert_instance_idle(primary.instance_id)


def _compshare_provision_preflight(force: bool) -> dict:
    """同步 DB 预检（凭据/满池/二次确认），整个函数由 Web 路由在线程中调用。"""
    readiness = compshare_instance_manager.provision_readiness()
    if not readiness["has_public_key"] or not readiness["has_private_key"]:
        raise HTTPException(
            status_code=400,
            detail="未配置优云智算 API 密钥：请先在系统配置填写 AccessKey ID/Secret（费用计入运营方账号）",
        )
    if not readiness["has_ssh_password"]:
        raise HTTPException(
            status_code=400,
            detail="未配置优云智算 SSH 密码：请先在系统配置填写 compshare.ssh_password"
                   "（创建实例的 root 密码，开机后拉起 ComfyUI 也用该密码）",
        )
    snapshot = compshare_instance_manager.get_pool_snapshot()
    members = snapshot["members"]
    if members and not force:
        raise HTTPException(
            status_code=409,
            detail=_compshare_conflict_detail(snapshot, len(members) >= COMFYUI_INSTANCE_POOL_MAX),
        )
    if len(members) >= COMFYUI_INSTANCE_POOL_MAX:
        _compshare_assert_primary_replaceable(snapshot)
    return snapshot


def _compshare_allocate_binding(instance_id: str, force: bool, updated_by: int) -> dict:
    """confirm 就绪后重新读池并分配最低空槽（凭据键不动）；池满 force 仅替换主绑定。"""
    with _COMPSHARE_POOL_CONFIG_LOCK, _pool_db_lock("compshare"):
        snapshot = compshare_instance_manager.get_pool_snapshot()
        slots = snapshot["slots"]
        members = snapshot["members"]
        existing = next((m for m in slots if m.instance_id == instance_id), None)
        if existing:
            return {
                "config_key": _compshare_slot_config_key(existing.slot),
                "pool_index": existing.slot,
                "pool_size": len(members),
                "already_bound": True,
                "replaced_uuid": "",
            }

        primary = next((m for m in slots if m.slot == 0), None)
        target_slot = None
        replaced_uuid = ""
        if primary is None and len(members) < COMFYUI_INSTANCE_POOL_MAX:
            target_slot = 0
        else:
            used_slots = {m.slot for m in slots}
            target_slot = next(
                (slot for slot in range(1, COMFYUI_INSTANCE_POOL_MAX) if slot not in used_slots),
                None,
            )
        if target_slot is None:
            if not force:
                raise HTTPException(
                    status_code=409,
                    detail=_compshare_conflict_detail(snapshot, pool_full=True),
                )
            _compshare_assert_primary_replaceable(snapshot)
            target_slot = 0
            replaced_uuid = primary.instance_id if primary else ""

        config_key = _compshare_slot_config_key(target_slot)
        result = batch_update_system_configs(
            env=get_current_env(),
            configs=[(config_key, instance_id)],
            updated_by=updated_by,
        )
        if result.get("errors"):
            raise HTTPException(
                status_code=500,
                detail="实例已就绪，但写入系统配置失败：请在管理后台手动填写优云智算配置",
            )
        return {
            "config_key": config_key,
            "pool_index": target_slot,
            "pool_size": len(members) if replaced_uuid else len(members) + 1,
            "already_bound": False,
            "replaced_uuid": replaced_uuid,
        }


def _compshare_remove_pool_bindings(instance_id: str, updated_by: int) -> dict:
    """在调用方持有的锁内清除该实例 ID 的主/扩展槽及备注，并注销运行态。"""
    with _COMPSHARE_POOL_CONFIG_LOCK:
        snapshot = compshare_instance_manager.get_pool_snapshot()
        matched = [m for m in snapshot["slots"] if m.instance_id == instance_id]
        configs = []
        for member in matched:
            configs.append((_compshare_slot_config_key(member.slot), ""))
            if member.slot > 0:
                configs.append((_compshare_slot_config_key(member.slot, "note"), ""))
        if configs:
            result = batch_update_system_configs(
                env=get_current_env(), configs=configs, updated_by=updated_by,
            )
            if result.get("errors"):
                raise HTTPException(
                    status_code=500,
                    detail="实例已销毁，但清理池配置失败：请手动清空对应优云智算实例槽位",
                )
        compshare_instance_manager.unregister_instance(instance_id)
        return {
            "binding_cleared": bool(matched),
            "removed_config_keys": [key for key, _value in configs],
            "pool_size": max(0, len(snapshot["members"]) - (1 if matched else 0)),
        }


def _compshare_prepare_destroy(instance_id: str) -> None:
    try:
        compshare_instance_manager.suspend_instance(instance_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    try:
        _compshare_assert_instance_idle(instance_id)
    except Exception:
        compshare_instance_manager.resume_instance(instance_id)
        raise


def _compshare_destroy_instance_with_guard(instance_id: str, updated_by: int) -> dict:
    """与调度器预留共用 DB 锁，覆盖活跃检查、平台销毁和摘池全过程。"""
    with _COMPSHARE_POOL_CONFIG_LOCK, _pool_db_lock("compshare"):
        snapshot = compshare_instance_manager.get_pool_snapshot()
        # get_pool_snapshot 的 api_key 即映射后的 AccessKey Secret（通用层凭据闸门）
        if not snapshot.get("api_key"):
            raise HTTPException(
                status_code=400,
                detail="未配置优云智算 AccessKey Secret，无法销毁实例：请先在系统配置填写 AccessKey ID/Secret",
            )
        _compshare_prepare_destroy(instance_id)
        try:
            compshare_instance_manager.destroy_instance(instance_id)
        except Exception:
            compshare_instance_manager.resume_instance(instance_id)
            raise
        return _compshare_remove_pool_bindings(instance_id, updated_by)


@router.post("/compshare/provision")
async def admin_provision_compshare_instance(
    request: CompshareProvisionRequest,
    auth_token: str = Header(None, alias="Authorization")
):
    """提交新实例创建（运营方账号 Postpay 计费）；confirm 就绪后才加入池。"""
    admin = await require_admin(auth_token)

    # 凭据校验与容量检查也离开事件循环；满池/二次确认在产生费用前拦截。
    snapshot = await asyncio.to_thread(_compshare_provision_preflight, request.force)
    try:
        instance_id = await asyncio.to_thread(compshare_instance_manager.create_instance)
    except CompshareApiError as exc:
        logger.warning(f"优云智算一键开通 create 失败: action={exc.action}, code={exc.code}")
        raise HTTPException(status_code=400, detail=_translate_compshare_provision_error(exc))
    except RuntimeError as exc:
        logger.error(f"优云智算一键开通 create 异常: {type(exc).__name__}")
        raise HTTPException(status_code=502, detail=str(exc))

    logger.info(f"优云智算一键开通 create 已提交: instance={instance_id}, admin={admin.id}")
    return {
        "code": 0,
        "message": "实例创建已提交，通常 1～3 分钟进入运行中（Postpay 关机不收计算费），请保持本窗口开启",
        "data": {
            "instance_uuid": instance_id,
            "pool_size": len(snapshot["members"]),
            "max_instances": COMFYUI_INSTANCE_POOL_MAX,
        },
    }


@router.post("/compshare/provision/{instance_uuid}/confirm")
async def admin_confirm_compshare_provision(
    instance_uuid: str = Path(...),
    request: CompshareProvisionConfirmRequest = None,
    auth_token: str = Header(None, alias="Authorization")
):
    """一键开通进度单步推进：查询实例状态与 ComfyUI 就绪，就绪即写入配置。

    前端约 15s 轮询一次；done=true 表示配置已写入。凭据用系统配置的运营方 AccessKey，
    敏感值绝不写入日志或 URL。
    """
    admin = await require_admin(auth_token)
    instance_id = _validate_compshare_instance_id(instance_uuid)
    force = bool(request.force if request else False)

    snapshot = await asyncio.to_thread(compshare_instance_manager.get_pool_snapshot)
    probe = await asyncio.to_thread(
        compshare_instance_manager.probe_provision_status, instance_id
    )
    status = str(probe.get("status") or "")
    comfy_ready = bool(probe.get("comfy_ready"))

    config_written = False
    binding = None
    if status == "running" and comfy_ready:
        binding = await asyncio.to_thread(
            _compshare_allocate_binding, instance_id, force, admin.id
        )
        config_written = True
        await asyncio.to_thread(
            compshare_instance_manager.register_provisioned_instance, instance_id
        )
        logger.info(
            f"优云智算实例已就绪并入池: instance={instance_id}, "
            f"slot={binding['pool_index']}, admin={admin.id}"
        )

    data = {
        "status": status,
        "comfy_ready": comfy_ready,
        "public_ip": str(probe.get("public_ip") or ""),
        "config_written": config_written,
        "done": config_written,
        "config_key": "",
        "pool_index": None,
        "pool_size": len(snapshot["members"]),
    }
    if binding:
        data.update(binding)
    return {"code": 0, "data": data}


@router.post("/compshare/provision/{instance_uuid}/destroy")
async def admin_destroy_compshare_instance(
    instance_uuid: str = Path(...),
    auth_token: str = Header(None, alias="Authorization")
):
    """销毁平台实例并移除所有匹配池槽；活跃实例拒绝销毁。"""
    admin = await require_admin(auth_token)
    instance_id = _validate_compshare_instance_id(instance_uuid)

    try:
        removal = await asyncio.to_thread(
            _compshare_destroy_instance_with_guard, instance_id, admin.id
        )
    except CompshareApiError as exc:
        logger.warning(
            f"优云智算实例销毁失败: instance={instance_id}, action={exc.action}, code={exc.code}"
        )
        raise HTTPException(status_code=400, detail=_translate_compshare_provision_error(exc))
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"优云智算实例销毁异常: instance={instance_id}, {type(exc).__name__}")
        raise HTTPException(status_code=502, detail="优云智算平台调用失败，请稍后重试")
    logger.info(
        f"优云智算实例已销毁并摘池: instance={instance_id}, admin={admin.id}, "
        f"binding_cleared={removal['binding_cleared']}"
    )
    return {
        "code": 0,
        "message": f"实例 {instance_id} 已销毁" + ("，池配置已清理" if removal["binding_cleared"] else ""),
        "data": {"instance_uuid": instance_id, **removal},
    }
