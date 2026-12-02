"""通用自托管 ComfyUI 实例池管理 API：fake provider 证明未绑定仙宫云。"""
import asyncio
import threading
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from api import admin_comfyui_instance_pool as admin_api
from task.visual_drivers.comfyui_instance_pool import InstancePoolDeadError
from task.visual_drivers.comfyui_instance_pool_registry import (
    PoolProviderCapabilities,
    PoolProviderSpec,
)

ADMIN_ID = 99


def make_runtime(**overrides):
    data = {
        "active_tasks": 0,
        "fail_count": 0,
        "circuit_open_until": 0.0,
        "busy_until": 0.0,
        "half_open_in_flight": False,
        "status_cache": "running",
        "comfyui_base": "https://fake.example",
        "comfyui_ready": True,
        "queue_unreachable_checks": 0,
        "last_activity": 1234567890.0,
        "shutdown_in_progress": False,
    }
    data.update(overrides)
    return data


def make_member(instance_id="", note="", slot=1, disabled=False):
    return SimpleNamespace(
        instance_id=instance_id, note=note, slot=slot, disabled=disabled,
    )


def make_fake_spec(slots=None, *, active=0):
    snapshot = {
        "members": [item for item in (slots or []) if item.instance_id],
        "slots": list(slots or []),
        "base_url": "https://fake.example",
        "api_key": "token",
        "strategy": "least_busy",
        "idle_shutdown_enabled": True,
        "idle_shutdown_minutes": 10.0,
    }
    manager = SimpleNamespace(
        snapshot=snapshot,
        get_pool_snapshot=MagicMock(side_effect=lambda: snapshot),
        get_instance_runtime=MagicMock(side_effect=lambda _id: make_runtime(active_tasks=active)),
        instance_active_tasks=MagicMock(return_value=active),
        register_provisioned_instance=MagicMock(),
        unregister_instance=MagicMock(),
        reset_instance_circuit=MagicMock(),
        release_instance=MagicMock(),
        query_instance_status=MagicMock(return_value="running"),
        shutdown_instance=MagicMock(
            return_value={"shutdown": True, "status": "shutdown", "instance_id": "inst-a"},
        ),
    )
    return PoolProviderSpec(
        provider="fake",
        label="Fake Provider",
        manager=manager,
        config_prefix="fake",
        capabilities=PoolProviderCapabilities(destroy=False),
    )


def patch_common(monkeypatch, spec, *, batch=None, active_db=0, active_rows=None):
    async def require_admin(_auth_token):
        return SimpleNamespace(id=ADMIN_ID)

    monkeypatch.setattr(admin_api, "require_admin", require_admin)
    monkeypatch.setattr(admin_api, "get_pool_provider", lambda provider: spec if provider == spec.provider else None)
    monkeypatch.setattr(admin_api, "_pool_db_lock", lambda _provider: nullcontext())
    monkeypatch.setattr(admin_api, "get_current_env", lambda: "test")
    monkeypatch.setattr(
        admin_api.AIToolsModel,
        "count_active_comfyui_instance_tasks",
        MagicMock(return_value=active_db),
    )
    monkeypatch.setattr(
        admin_api.AIToolsModel,
        "list_active_comfyui_instance_tasks",
        MagicMock(return_value=list(active_rows or [])),
    )
    if batch is not None:
        monkeypatch.setattr(admin_api, "batch_update_system_configs", batch)


def run(coroutine):
    return asyncio.run(coroutine)


def test_provider_list_returns_registered_summaries(monkeypatch):
    spec = make_fake_spec([make_member("inst-a", slot=0)])
    monkeypatch.setattr(admin_api, "list_pool_providers", lambda: [spec])
    patch_common(monkeypatch, spec)

    response = run(admin_api.admin_list_comfyui_instance_pools(auth_token="token"))
    provider = response["data"]["providers"][0]
    assert provider["provider"] == "fake"
    assert provider["label"] == "Fake Provider"
    assert provider["pool_size"] == 1
    assert provider["pool_max"] == 8
    assert provider["api_key_configured"] is True
    assert provider["capabilities"]["destroy"] is False


def test_get_pool_returns_eight_slots_and_runtime(monkeypatch):
    spec = make_fake_spec([make_member("inst-a", "primary", 0), make_member("", "", 1)])
    patch_common(monkeypatch, spec)

    response = run(admin_api.admin_get_comfyui_instance_pool(
        provider="fake", auth_token="token"))
    data = response["data"]
    assert data["provider"] == "fake"
    assert data["strategy"] == "least_busy"
    assert len(data["members"]) == 8
    assert data["members"][0]["configured"] is True
    assert data["members"][0]["primary"] is True
    assert data["members"][0]["runtime"]["status_cache"] == "running"
    # 平台 running ≠ 服务就绪：管理页需要 comfyui_ready 单独展示（2026-12-01 事故）
    assert data["members"][0]["runtime"]["comfyui_ready"] is True
    assert data["members"][1]["configured"] is False
    assert data["members"][1]["state"] == "empty"


def test_pool_snapshot_distinguishes_platform_running_from_comfyui_not_ready(monkeypatch):
    """实例开机但 ComfyUI 未就绪：status_cache=running 且 comfyui_ready=False。"""
    spec = make_fake_spec([make_member("inst-a", "primary", 0)])
    spec.manager.get_instance_runtime = MagicMock(
        side_effect=lambda _id: make_runtime(comfyui_base=None, comfyui_ready=False)
    )
    patch_common(monkeypatch, spec)

    response = run(admin_api.admin_get_comfyui_instance_pool(
        provider="fake", auth_token="token"))
    runtime = response["data"]["members"][0]["runtime"]
    assert runtime["status_cache"] == "running"
    assert runtime["comfyui_ready"] is False


def test_set_pool_member_writes_generic_slot_and_note(monkeypatch):
    spec = make_fake_spec([])
    batch_calls = []

    def run_batch(*, env, configs, updated_by):
        batch_calls.append(list(configs))
        return {"results": [], "errors": []}

    patch_common(monkeypatch, spec, batch=run_batch)
    response = run(admin_api.admin_set_comfyui_instance_pool_member(
        provider="fake",
        slot=1,
        request=admin_api.ComfyUIInstancePoolMemberRequest(instance_id="inst-new", note="GPU A"),
        auth_token="token",
    ))
    assert response["data"]["instance_id"] == "inst-new"
    assert batch_calls == [[
        ("fake.pool.1.instance_uuid", "inst-new"),
        ("fake.pool.1.note", "GPU A"),
    ]]
    spec.manager.register_provisioned_instance.assert_called_once_with("inst-new")


def test_set_pool_member_rejects_duplicate_and_active_replacement(monkeypatch):
    spec = make_fake_spec([make_member("inst-old", slot=1), make_member("inst-dup", slot=2)])
    patch_common(monkeypatch, spec)

    with pytest.raises(HTTPException) as exc_info:
        run(admin_api.admin_set_comfyui_instance_pool_member(
            provider="fake", slot=1,
            request=admin_api.ComfyUIInstancePoolMemberRequest(instance_id="inst-dup"),
            auth_token="token"))
    assert exc_info.value.status_code == 409
    assert "槽位 2" in exc_info.value.detail

    spec.manager.instance_active_tasks.return_value = 1
    with pytest.raises(HTTPException) as exc_info:
        run(admin_api.admin_set_comfyui_instance_pool_member(
            provider="fake", slot=1,
            request=admin_api.ComfyUIInstancePoolMemberRequest(instance_id="inst-new"),
            auth_token="token"))
    assert exc_info.value.status_code == 409


def test_remove_pool_member_only_clears_binding(monkeypatch):
    spec = make_fake_spec([make_member("inst-old", "note", 1)])
    batch_calls = []

    def run_batch(*, env, configs, updated_by):
        batch_calls.append(list(configs))
        return {"results": [], "errors": []}

    patch_common(monkeypatch, spec, batch=run_batch)
    response = run(admin_api.admin_remove_comfyui_instance_pool_member(
        provider="fake", slot=1, auth_token="token"))
    assert response["message"].find("未销毁") >= 0
    assert batch_calls == [[
        ("fake.pool.1.instance_uuid", ""),
        ("fake.pool.1.note", ""),
    ]]
    spec.manager.unregister_instance.assert_called_once_with("inst-old")


def test_remove_pool_member_rejects_active_instance(monkeypatch):
    spec = make_fake_spec([make_member("inst-old", slot=1)], active=1)
    patch_common(monkeypatch, spec)
    with pytest.raises(HTTPException) as exc_info:
        run(admin_api.admin_remove_comfyui_instance_pool_member(
            provider="fake", slot=1, auth_token="token"))
    assert exc_info.value.status_code == 409


def test_reset_pool_member_circuit(monkeypatch):
    spec = make_fake_spec([make_member("inst-a", slot=3)])
    patch_common(monkeypatch, spec)
    response = run(admin_api.admin_reset_comfyui_instance_pool_circuit(
        provider="fake", slot=3, auth_token="token"))
    assert response["data"] == {"reset": True, "slot": 3, "instance_id": "inst-a"}
    spec.manager.reset_instance_circuit.assert_called_once_with("inst-a")


def test_update_pool_settings_validates_and_writes(monkeypatch):
    spec = make_fake_spec([])
    batch_calls = []

    def run_batch(*, env, configs, updated_by):
        batch_calls.append(list(configs))
        return {"results": [], "errors": []}

    patch_common(monkeypatch, spec, batch=run_batch)
    with pytest.raises(HTTPException) as exc_info:
        run(admin_api.admin_update_comfyui_instance_pool_settings(
            provider="fake",
            request=admin_api.ComfyUIInstancePoolSettingsRequest(strategy="bad"),
            auth_token="token"))
    assert exc_info.value.status_code == 400

    response = run(admin_api.admin_update_comfyui_instance_pool_settings(
        provider="fake",
        request=admin_api.ComfyUIInstancePoolSettingsRequest(strategy="round_robin"),
        auth_token="token"))
    assert response["data"]["strategy"] == "round_robin"
    assert batch_calls == [[("fake.pool.strategy", "round_robin")]]


def test_update_pool_settings_idle_shutdown_switch(monkeypatch):
    """空闲自动关机开关/阈值：与策略同端点写入（含关闭告警语义）。"""
    spec = make_fake_spec([])
    batch_calls = []

    def run_batch(*, env, configs, updated_by):
        batch_calls.append(list(configs))
        return {"results": [], "errors": []}

    patch_common(monkeypatch, spec, batch=run_batch)
    response = run(admin_api.admin_update_comfyui_instance_pool_settings(
        provider="fake",
        request=admin_api.ComfyUIInstancePoolSettingsRequest(
            idle_shutdown_enabled=False, idle_shutdown_minutes=45),
        auth_token="token"))
    assert response["data"]["idle_shutdown_enabled"] is False
    assert response["data"]["idle_shutdown_minutes"] == 45
    assert batch_calls == [[
        ("fake.idle_shutdown_enabled", "0"),
        ("fake.idle_shutdown_minutes", "45"),
    ]]

    # 越界阈值 400
    with pytest.raises(HTTPException) as exc_info:
        run(admin_api.admin_update_comfyui_instance_pool_settings(
            provider="fake",
            request=admin_api.ComfyUIInstancePoolSettingsRequest(idle_shutdown_minutes=0),
            auth_token="token"))
    assert exc_info.value.status_code == 400

    # 空请求 400（至少一个设置项）
    with pytest.raises(HTTPException) as exc_info:
        run(admin_api.admin_update_comfyui_instance_pool_settings(
            provider="fake",
            request=admin_api.ComfyUIInstancePoolSettingsRequest(),
            auth_token="token"))
    assert exc_info.value.status_code == 400


def test_pool_snapshot_exposes_idle_shutdown_settings(monkeypatch):
    spec = make_fake_spec([make_member("inst-a", slot=0)])
    patch_common(monkeypatch, spec)
    response = run(admin_api.admin_get_comfyui_instance_pool(
        provider="fake", auth_token="token"))
    assert response["data"]["idle_shutdown_enabled"] is True
    assert response["data"]["idle_shutdown_minutes"] == 10


def test_unknown_provider_returns_404(monkeypatch):
    async def require_admin(_auth_token):
        return SimpleNamespace(id=ADMIN_ID)

    monkeypatch.setattr(admin_api, "require_admin", require_admin)
    monkeypatch.setattr(admin_api, "get_pool_provider", lambda _provider: None)
    with pytest.raises(HTTPException) as exc_info:
        run(admin_api.admin_get_comfyui_instance_pool(
            provider="missing", auth_token="token"))
    assert exc_info.value.status_code == 404


def test_pool_writes_run_in_worker_thread(monkeypatch):
    spec = make_fake_spec([])
    main_thread_id = threading.get_ident()
    worker_thread_ids = []

    def run_batch(*, env, configs, updated_by):
        worker_thread_ids.append(threading.get_ident())
        return {"results": [], "errors": []}

    patch_common(monkeypatch, spec, batch=run_batch)
    run(admin_api.admin_set_comfyui_instance_pool_member(
        provider="fake", slot=0,
        request=admin_api.ComfyUIInstancePoolMemberRequest(instance_id="inst-main"),
        auth_token="token"))
    assert worker_thread_ids and worker_thread_ids[0] != main_thread_id


# ==================== 409 上下文（阻塞任务号 + 平台侧存活） ====================

def test_conflict_detail_lists_blocking_task_ids(monkeypatch):
    """409 必须说明是哪些任务在挡路，管理员才能自助解套。"""
    spec = make_fake_spec([make_member("inst-old", slot=0)])
    patch_common(monkeypatch, spec, active_rows=[{"id": 569}])

    with pytest.raises(HTTPException) as exc_info:
        run(admin_api.admin_set_comfyui_instance_pool_member(
            provider="fake", slot=0,
            request=admin_api.ComfyUIInstancePoolMemberRequest(instance_id="inst-new"),
            auth_token="token"))
    assert exc_info.value.status_code == 409
    detail = exc_info.value.detail
    assert "#569" in detail
    assert "inst-old" in detail
    assert "仍存在" in detail


def test_conflict_detail_flags_missing_platform_instance(monkeypatch):
    """平台侧实例已不存在时，409 明确给出「建议强制摘池」。"""
    spec = make_fake_spec([make_member("inst-old", slot=0)])
    patch_common(monkeypatch, spec, active_rows=[{"id": 569}])
    spec.manager.query_instance_status.side_effect = InstancePoolDeadError("gone")

    with pytest.raises(HTTPException) as exc_info:
        run(admin_api.admin_remove_comfyui_instance_pool_member(
            provider="fake", slot=0, auth_token="token"))
    assert exc_info.value.status_code == 409
    assert "已不存在" in exc_info.value.detail
    assert "强制摘池" in exc_info.value.detail


# ==================== 强制解绑摘池（只解绑，任务继续重试） ====================

def test_force_remove_unbinds_tasks_without_changing_status(monkeypatch):
    spec = make_fake_spec([make_member("inst-old", slot=0)])
    patch_common(monkeypatch, spec, active_rows=[{"id": 569}])
    ai_tool = SimpleNamespace(extra_config='{"comfyui_instance": {"provider": "fake", "instance_id": "inst-old"}}')
    monkeypatch.setattr(admin_api.AIToolsModel, "get_by_id", MagicMock(return_value=ai_tool))
    update_calls = []
    monkeypatch.setattr(
        admin_api.AIToolsModel,
        "update_only_fields",
        MagicMock(side_effect=lambda rid, **kw: update_calls.append((rid, kw))),
    )
    batch_calls = []

    def run_batch(*, env, configs, updated_by):
        batch_calls.append(list(configs))
        return {"results": [], "errors": []}

    patch_common(monkeypatch, spec, batch=run_batch, active_rows=[{"id": 569}])
    response = run(admin_api.admin_remove_comfyui_instance_pool_member(
        provider="fake", slot=0, force=True, auth_token="token"))

    assert response["data"]["unbound_tasks"] == [569]
    # 计数归还 + extra_config 解绑
    spec.manager.release_instance.assert_called_once_with(569, "inst-old")
    assert update_calls and update_calls[0][0] == 569
    assert "comfyui_instance" not in update_calls[0][1]["extra_config"]
    # 任务状态未被改动（只解绑，任务继续重试）
    assert not hasattr(admin_api.AIToolsModel, "transition_status_calls")
    # 槽位配置照常清理
    assert batch_calls == [[("fake.instance_uuid", "")]]


def test_force_set_member_replaces_instance_even_with_active_tasks(monkeypatch):
    spec = make_fake_spec([make_member("inst-old", slot=0)])
    patch_common(monkeypatch, spec, active_rows=[{"id": 569}])
    monkeypatch.setattr(
        admin_api.AIToolsModel, "get_by_id",
        MagicMock(return_value=SimpleNamespace(extra_config="{}")),
    )
    update_calls = []
    monkeypatch.setattr(
        admin_api.AIToolsModel, "update_only_fields",
        MagicMock(side_effect=lambda rid, **kw: update_calls.append((rid, kw))),
    )
    batch_calls = []

    def run_batch(*, env, configs, updated_by):
        batch_calls.append(list(configs))
        return {"results": [], "errors": []}

    patch_common(monkeypatch, spec, batch=run_batch, active_rows=[{"id": 569}])
    response = run(admin_api.admin_set_comfyui_instance_pool_member(
        provider="fake", slot=0,
        request=admin_api.ComfyUIInstancePoolMemberRequest(
            instance_id="inst-new", force=True,
        ),
        auth_token="token"))
    assert response["data"]["instance_id"] == "inst-new"
    assert response["data"]["unbound_tasks"] == [569]
    assert batch_calls == [[("fake.instance_uuid", "inst-new")]]


# ==================== 禁用实例 ====================

def test_set_pool_member_writes_disabled_flag(monkeypatch):
    spec = make_fake_spec([make_member("inst-a", slot=1)])
    batch_calls = []

    def run_batch(*, env, configs, updated_by):
        batch_calls.append(list(configs))
        return {"results": [], "errors": []}

    patch_common(monkeypatch, spec, batch=run_batch)
    response = run(admin_api.admin_set_comfyui_instance_pool_member(
        provider="fake", slot=1,
        request=admin_api.ComfyUIInstancePoolMemberRequest(
            instance_id="inst-a", disabled=True,
        ),
        auth_token="token"))
    assert response["data"]["disabled"] is True
    assert ("fake.pool.1.disabled", "1") in batch_calls[0]


def test_slot_zero_disabled_key_does_not_clobber_instance_uuid(monkeypatch):
    """槽位 0 的 disabled 必须写到 {prefix}.disabled，不能覆盖 .instance_uuid。"""
    spec = make_fake_spec([make_member("inst-a", slot=0)])
    batch_calls = []

    def run_batch(*, env, configs, updated_by):
        batch_calls.append(list(configs))
        return {"results": [], "errors": []}

    patch_common(monkeypatch, spec, batch=run_batch)
    run(admin_api.admin_set_comfyui_instance_pool_member(
        provider="fake", slot=0,
        request=admin_api.ComfyUIInstancePoolMemberRequest(
            instance_id="inst-a", disabled=True,
        ),
        auth_token="token"))
    keys = dict(batch_calls[0])
    assert keys["fake.instance_uuid"] == "inst-a"
    assert keys["fake.disabled"] == "1"


def test_pool_snapshot_exposes_db_scoped_active_tasks(monkeypatch):
    """页面显示的活跃任务数必须与 409 拦截同口径（DB 跨进程计数）。"""
    spec = make_fake_spec([make_member("inst-a", slot=0)])
    patch_common(monkeypatch, spec, active_rows=[{"id": 11}, {"id": 12}])

    response = run(admin_api.admin_get_comfyui_instance_pool(
        provider="fake", auth_token="token"))
    data = response["data"]
    member = data["members"][0]
    assert member["active_tasks_db"] == 2
    assert member["active_task_ids"] == [11, 12]
    assert data["active_tasks_total"] == 2


# ==================== 手动关机 ====================

def test_shutdown_member_succeeds_when_no_active_tasks(monkeypatch):
    spec = make_fake_spec([make_member("inst-a", slot=0)])
    patch_common(monkeypatch, spec)
    response = run(admin_api.admin_shutdown_comfyui_instance_pool_member(
        provider="fake", slot=0, auth_token="token"))
    assert response["data"]["shutdown"] is True
    spec.manager.shutdown_instance.assert_called_once_with("inst-a")


def test_shutdown_member_rejects_when_active_tasks_exist(monkeypatch):
    spec = make_fake_spec([make_member("inst-a", slot=0)])
    patch_common(monkeypatch, spec, active_rows=[{"id": 7}])
    with pytest.raises(HTTPException) as exc_info:
        run(admin_api.admin_shutdown_comfyui_instance_pool_member(
            provider="fake", slot=0, auth_token="token"))
    assert exc_info.value.status_code == 409
    assert "#7" in exc_info.value.detail
    spec.manager.shutdown_instance.assert_not_called()
