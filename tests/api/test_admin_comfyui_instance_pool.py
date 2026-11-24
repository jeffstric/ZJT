"""通用自托管 ComfyUI 实例池管理 API：fake provider 证明未绑定仙宫云。"""
import asyncio
import threading
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from api import admin as admin_api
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
        "last_activity": 1234567890.0,
        "shutdown_in_progress": False,
    }
    data.update(overrides)
    return data


def make_member(instance_id="", note="", slot=1):
    return SimpleNamespace(instance_id=instance_id, note=note, slot=slot)


def make_fake_spec(slots=None, *, active=0):
    snapshot = {
        "members": [item for item in (slots or []) if item.instance_id],
        "slots": list(slots or []),
        "base_url": "https://fake.example",
        "api_key": "token",
        "strategy": "least_busy",
    }
    manager = SimpleNamespace(
        snapshot=snapshot,
        get_pool_snapshot=MagicMock(side_effect=lambda: snapshot),
        get_instance_runtime=MagicMock(side_effect=lambda _id: make_runtime(active_tasks=active)),
        instance_active_tasks=MagicMock(return_value=active),
        register_provisioned_instance=MagicMock(),
        unregister_instance=MagicMock(),
        reset_instance_circuit=MagicMock(),
    )
    return PoolProviderSpec(
        provider="fake",
        label="Fake Provider",
        manager=manager,
        config_prefix="fake",
        capabilities=PoolProviderCapabilities(destroy=False),
    )


def patch_common(monkeypatch, spec, *, batch=None, active_db=0):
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
    assert data["members"][1]["configured"] is False
    assert data["members"][1]["state"] == "empty"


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
