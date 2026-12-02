"""仙宫云一键开通端点：deploy 提交 / confirm 进度推进与配置写入。

红线口径：
- 平台 HTTP 全部经 asyncio.to_thread 隔离（部署调用线程 != 事件循环线程）
- token 是敏感凭据：绝不进日志/错误文案
- 幂等保护：已绑定实例未 force 时 409
"""
import asyncio
import logging
import threading
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import requests
from fastapi import HTTPException

from api import admin_comfyui_instance_pool as admin_api
from task.visual_drivers.xiangongyun_instance_manager import XiangongyunApiError

ADMIN_ID = 23
USER_TOKEN = "xgy-user-token-never-log"
EXISTING_UUID = "u4w430fjwu5avcqw"
NEW_UUID = "newinst12345"


def make_snapshot(primary="", pool=None, api_key=USER_TOKEN):
    slots = []
    if primary:
        slots.append(SimpleNamespace(instance_id=primary, slot=0))
    for slot, instance_id in (pool or []):
        slots.append(SimpleNamespace(instance_id=instance_id, slot=slot))
    return {
        "members": list(slots),
        "slots": list(slots),
        "base_url": "https://api.xiangongyun.com",
        "api_key": api_key,
    }


def make_manager_stub(*, deploy=None, probe=None, destroy=None, snapshot=None):
    stub = SimpleNamespace(
        deploy_instance=deploy or MagicMock(return_value=NEW_UUID),
        probe_provision_status=probe or MagicMock(return_value={"status": "booting", "comfy_ready": False}),
        destroy_instance=destroy or MagicMock(return_value={}),
        register_provisioned_instance=MagicMock(),
        unregister_instance=MagicMock(),
        instance_active_tasks=MagicMock(return_value=0),
        suspend_instance=MagicMock(),
        resume_instance=MagicMock(),
    )
    stub.snapshot = snapshot or make_snapshot()
    stub.get_pool_snapshot = MagicMock(side_effect=lambda: stub.snapshot)
    return stub


def patch_common(monkeypatch, *, existing_uuid="", manager_stub=None, batch=None):
    async def require_admin(_auth_token):
        return SimpleNamespace(id=ADMIN_ID)

    monkeypatch.setattr(admin_api, "require_admin", require_admin)
    monkeypatch.setattr(admin_api, "get_current_env", lambda: "test")
    monkeypatch.setattr(admin_api, "_xgy_pool_db_lock", lambda: nullcontext())
    monkeypatch.setattr(
        admin_api.AIToolsModel,
        "count_active_comfyui_instance_tasks",
        MagicMock(return_value=0),
    )
    if manager_stub is not None:
        if existing_uuid:
            manager_stub.snapshot = make_snapshot(existing_uuid)
        monkeypatch.setattr(admin_api, "xiangongyun_instance_manager", manager_stub)
    if batch is not None:
        monkeypatch.setattr(admin_api, "batch_update_system_configs", batch)


# ==================== POST /xiangongyun/provision ====================

def test_provision_route_rejects_empty_token(monkeypatch):
    stub = make_manager_stub()
    patch_common(monkeypatch, manager_stub=stub)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(admin_api.admin_provision_xiangongyun_instance(
            admin_api.XgyProvisionRequest(token="  "), auth_token="token"))
    assert exc_info.value.status_code == 400
    stub.deploy_instance.assert_not_called()


def test_provision_route_conflicts_without_force(monkeypatch):
    """已绑定实例且未 force：409 并返回 existing_uuid，绝不重复 deploy"""
    stub = make_manager_stub()
    patch_common(monkeypatch, existing_uuid=EXISTING_UUID, manager_stub=stub)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(admin_api.admin_provision_xiangongyun_instance(
            admin_api.XgyProvisionRequest(token=USER_TOKEN), auth_token="token"))
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["existing_uuid"] == EXISTING_UUID
    stub.deploy_instance.assert_not_called()


def test_provision_route_force_bypasses_conflict(monkeypatch):
    stub = make_manager_stub()
    patch_common(monkeypatch, existing_uuid=EXISTING_UUID, manager_stub=stub)

    response = asyncio.run(admin_api.admin_provision_xiangongyun_instance(
        admin_api.XgyProvisionRequest(token=USER_TOKEN, force=True), auth_token="token"))
    assert response["code"] == 0
    assert response["data"]["instance_uuid"] == NEW_UUID
    stub.deploy_instance.assert_called_once()


def test_provision_route_offloads_deploy_to_worker_thread(monkeypatch):
    """deploy（同步 requests）必须在工作线程执行，不得阻塞事件循环（规则 1）"""
    main_thread_id = threading.get_ident()
    worker_thread_ids = []

    def deploy(*_args, **_kwargs):
        worker_thread_ids.append(threading.get_ident())
        return NEW_UUID

    stub = make_manager_stub(deploy=deploy)
    patch_common(monkeypatch, manager_stub=stub)

    response = asyncio.run(admin_api.admin_provision_xiangongyun_instance(
        admin_api.XgyProvisionRequest(token=USER_TOKEN), auth_token="token"))
    assert response["code"] == 0
    assert worker_thread_ids and worker_thread_ids[0] != main_thread_id


def test_provision_route_translates_platform_error(monkeypatch, caplog):
    """平台业务错误翻译成可操作文案；token 与文案互不掺杂"""
    def deploy(*_args, **_kwargs):
        raise XiangongyunApiError("仙宫云 API 业务错误: code=1002, msg=余额不足",
                                  code=1002, msg="余额不足")

    stub = make_manager_stub(deploy=deploy)
    patch_common(monkeypatch, manager_stub=stub)

    with caplog.at_level(logging.WARNING):
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(admin_api.admin_provision_xiangongyun_instance(
                admin_api.XgyProvisionRequest(token=USER_TOKEN), auth_token="token"))
    assert exc_info.value.status_code == 400
    assert "充值" in exc_info.value.detail
    assert USER_TOKEN not in exc_info.value.detail
    assert USER_TOKEN not in caplog.text


@pytest.mark.parametrize("msg,expect_keyword", [
    ("访问令牌为空", "令牌"),
    ("余额不足", "充值"),
    ("GPU库存不足", "无货"),
    ("可用GPU不足", "无货"),
])
def test_provision_route_error_translation_keywords(monkeypatch, msg, expect_keyword):
    def deploy(*_args, **_kwargs):
        raise XiangongyunApiError(f"仙宫云 API 业务错误: msg={msg}", msg=msg)

    stub = make_manager_stub(deploy=deploy)
    patch_common(monkeypatch, manager_stub=stub)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(admin_api.admin_provision_xiangongyun_instance(
            admin_api.XgyProvisionRequest(token=USER_TOKEN), auth_token="token"))
    assert expect_keyword in exc_info.value.detail


def test_provision_route_generic_exception_returns_502(monkeypatch):
    def deploy(*_args, **_kwargs):
        raise requests.RequestException("network down")

    stub = make_manager_stub(deploy=deploy)
    patch_common(monkeypatch, manager_stub=stub)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(admin_api.admin_provision_xiangongyun_instance(
            admin_api.XgyProvisionRequest(token=USER_TOKEN), auth_token="token"))
    assert exc_info.value.status_code == 502


# ==================== POST /xiangongyun/provision/{uuid}/confirm ====================

def test_confirm_route_writes_config_and_registers_when_ready(monkeypatch):
    """running + ComfyUI 就绪：写两键配置 → 登记新实例 → done=true"""
    stub = make_manager_stub(probe=MagicMock(return_value={"status": "running", "comfy_ready": True}))
    batch_calls = []

    def run_batch(*, env, configs, updated_by):
        batch_calls.append((env, list(configs), updated_by))
        return {"results": [{"key": k, "status": "updated"} for k, _ in configs], "errors": []}

    patch_common(monkeypatch, manager_stub=stub, batch=run_batch)

    response = asyncio.run(admin_api.admin_confirm_xiangongyun_provision(
        instance_uuid=NEW_UUID,
        request=admin_api.XgyProvisionConfirmRequest(token=USER_TOKEN),
        auth_token="token"))
    assert response["code"] == 0
    assert response["data"]["done"] is True
    assert response["data"]["config_written"] is True
    # 两键写入：api_key=用户 token（is_sensitive 由 default_configs 定义）、instance_uuid
    assert batch_calls[0][1] == [
        ("xiangongyun.api_key", USER_TOKEN),
        ("xiangongyun.instance_uuid", NEW_UUID),
    ]
    assert batch_calls[0][2] == ADMIN_ID
    stub.register_provisioned_instance.assert_called_once_with(NEW_UUID)


def test_confirm_route_booting_does_not_write_config(monkeypatch):
    stub = make_manager_stub(probe=MagicMock(return_value={"status": "booting", "comfy_ready": False}))
    batch = MagicMock(return_value={"results": [], "errors": []})
    patch_common(monkeypatch, manager_stub=stub, batch=batch)

    response = asyncio.run(admin_api.admin_confirm_xiangongyun_provision(
        instance_uuid=NEW_UUID,
        request=admin_api.XgyProvisionConfirmRequest(token=USER_TOKEN),
        auth_token="token"))
    assert response["data"]["done"] is False
    assert response["data"]["status"] == "booting"
    batch.assert_not_called()
    stub.register_provisioned_instance.assert_not_called()


def test_confirm_route_running_but_comfy_not_ready_keeps_polling(monkeypatch):
    stub = make_manager_stub(probe=MagicMock(return_value={"status": "running", "comfy_ready": False}))
    batch = MagicMock(return_value={"results": [], "errors": []})
    patch_common(monkeypatch, manager_stub=stub, batch=batch)

    response = asyncio.run(admin_api.admin_confirm_xiangongyun_provision(
        instance_uuid=NEW_UUID,
        request=admin_api.XgyProvisionConfirmRequest(token=USER_TOKEN),
        auth_token="token"))
    assert response["data"]["done"] is False
    assert response["data"]["comfy_ready"] is False
    batch.assert_not_called()


def test_confirm_route_rejects_malformed_uuid(monkeypatch):
    stub = make_manager_stub()
    patch_common(monkeypatch, manager_stub=stub)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(admin_api.admin_confirm_xiangongyun_provision(
            instance_uuid="bad uuid!@",
            request=admin_api.XgyProvisionConfirmRequest(token=USER_TOKEN),
            auth_token="token"))
    assert exc_info.value.status_code == 400
    stub.probe_provision_status.assert_not_called()


def test_confirm_route_rejects_empty_token(monkeypatch):
    stub = make_manager_stub()
    patch_common(monkeypatch, manager_stub=stub)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(admin_api.admin_confirm_xiangongyun_provision(
            instance_uuid=NEW_UUID,
            request=admin_api.XgyProvisionConfirmRequest(token=""),
            auth_token="token"))
    assert exc_info.value.status_code == 400
    stub.probe_provision_status.assert_not_called()


def test_confirm_route_config_write_error_surfaces(monkeypatch):
    """实例已就绪但写配置失败：500 提示手动填写（不能静默丢配置）"""
    stub = make_manager_stub(probe=MagicMock(return_value={"status": "running", "comfy_ready": True}))
    batch = MagicMock(return_value={"results": [], "errors": ["xiangongyun.api_key: 更新失败"]})
    patch_common(monkeypatch, manager_stub=stub, batch=batch)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(admin_api.admin_confirm_xiangongyun_provision(
            instance_uuid=NEW_UUID,
            request=admin_api.XgyProvisionConfirmRequest(token=USER_TOKEN),
            auth_token="token"))
    assert exc_info.value.status_code == 500
    assert "手动填写" in exc_info.value.detail
    stub.register_provisioned_instance.assert_not_called()


def _ready_stub(snapshot):
    return make_manager_stub(
        probe=MagicMock(return_value={"status": "running", "comfy_ready": True}),
        snapshot=snapshot,
    )


def test_confirm_route_adds_new_instance_to_first_pool_slot(monkeypatch):
    stub = _ready_stub(make_snapshot(EXISTING_UUID))
    batch = MagicMock(return_value={"results": [], "errors": []})
    patch_common(monkeypatch, manager_stub=stub, batch=batch)
    response = asyncio.run(admin_api.admin_confirm_xiangongyun_provision(
        instance_uuid=NEW_UUID,
        request=admin_api.XgyProvisionConfirmRequest(token=USER_TOKEN),
        auth_token="token"))
    assert response["data"]["config_key"] == "xiangongyun.pool.1.instance_uuid"
    assert response["data"]["pool_size"] == 2
    assert batch.call_args.kwargs["configs"] == [
        ("xiangongyun.api_key", USER_TOKEN),
        ("xiangongyun.pool.1.instance_uuid", NEW_UUID),
    ]


def test_confirm_route_existing_uuid_is_idempotent(monkeypatch):
    stub = _ready_stub(make_snapshot(NEW_UUID))
    batch = MagicMock(return_value={"results": [], "errors": []})
    patch_common(monkeypatch, manager_stub=stub, batch=batch)
    response = asyncio.run(admin_api.admin_confirm_xiangongyun_provision(
        instance_uuid=NEW_UUID,
        request=admin_api.XgyProvisionConfirmRequest(token=USER_TOKEN),
        auth_token="token"))
    assert response["data"]["done"] is True
    assert response["data"]["already_bound"] is True
    batch.assert_not_called()


def test_confirm_route_full_pool_without_force_rejects(monkeypatch):
    snapshot = make_snapshot("primary0", pool=[(slot, f"instance{slot}") for slot in range(1, 8)])
    stub = _ready_stub(snapshot)
    batch = MagicMock(return_value={"results": [], "errors": []})
    patch_common(monkeypatch, manager_stub=stub, batch=batch)
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(admin_api.admin_confirm_xiangongyun_provision(
            instance_uuid=NEW_UUID,
            request=admin_api.XgyProvisionConfirmRequest(token=USER_TOKEN),
            auth_token="token"))
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["pool_full"] is True
    batch.assert_not_called()


def test_confirm_route_full_pool_force_replaces_primary(monkeypatch):
    snapshot = make_snapshot("primary0", pool=[(slot, f"instance{slot}") for slot in range(1, 8)])
    stub = _ready_stub(snapshot)
    batch = MagicMock(return_value={"results": [], "errors": []})
    patch_common(monkeypatch, manager_stub=stub, batch=batch)
    response = asyncio.run(admin_api.admin_confirm_xiangongyun_provision(
        instance_uuid=NEW_UUID,
        request=admin_api.XgyProvisionConfirmRequest(token=USER_TOKEN, force=True),
        auth_token="token"))
    assert response["data"]["config_key"] == "xiangongyun.instance_uuid"
    assert response["data"]["replaced_uuid"] == "primary0"
    assert batch.call_args.kwargs["configs"][1] == ("xiangongyun.instance_uuid", NEW_UUID)


def test_confirm_route_full_pool_force_rejects_busy_primary(monkeypatch):
    snapshot = make_snapshot("primary0", pool=[(slot, f"instance{slot}") for slot in range(1, 8)])
    stub = _ready_stub(snapshot)
    stub.instance_active_tasks.return_value = 1
    patch_common(monkeypatch, manager_stub=stub)
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(admin_api.admin_confirm_xiangongyun_provision(
            instance_uuid=NEW_UUID,
            request=admin_api.XgyProvisionConfirmRequest(token=USER_TOKEN, force=True),
            auth_token="token"))
    assert exc_info.value.status_code == 409


def test_provision_route_full_pool_rejected_before_deploy(monkeypatch):
    snapshot = make_snapshot("primary0", pool=[(slot, f"instance{slot}") for slot in range(1, 8)])
    stub = make_manager_stub(snapshot=snapshot)
    patch_common(monkeypatch, manager_stub=stub)
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(admin_api.admin_provision_xiangongyun_instance(
            admin_api.XgyProvisionRequest(token=USER_TOKEN), auth_token="token"))
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["pool_full"] is True
    stub.deploy_instance.assert_not_called()


# ==================== POST /xiangongyun/provision/{uuid}/destroy ====================

def _patch_destroy_common(
    monkeypatch, *, api_key=USER_TOKEN, bound_uuid="", manager_stub=None, batch=None, snapshot=None,
):
    async def require_admin(_auth_token):
        return SimpleNamespace(id=ADMIN_ID)

    monkeypatch.setattr(admin_api, "require_admin", require_admin)
    monkeypatch.setattr(admin_api, "get_current_env", lambda: "test")
    monkeypatch.setattr(admin_api, "_xgy_pool_db_lock", lambda: nullcontext())
    monkeypatch.setattr(
        admin_api.AIToolsModel,
        "count_active_comfyui_instance_tasks",
        MagicMock(return_value=0),
    )
    if manager_stub is not None:
        manager_stub.snapshot = (
            snapshot if snapshot is not None else make_snapshot(bound_uuid, api_key=api_key)
        )
        monkeypatch.setattr(admin_api, "xiangongyun_instance_manager", manager_stub)
    if batch is not None:
        monkeypatch.setattr(admin_api, "batch_update_system_configs", batch)


def test_destroy_route_destroys_and_clears_binding(monkeypatch):
    """销毁主实例后清主槽并注销该实例运行态。"""
    stub = make_manager_stub()
    batch_calls = []

    def run_batch(*, env, configs, updated_by):
        batch_calls.append(list(configs))
        return {"results": [{"key": k, "status": "updated"} for k, _ in configs], "errors": []}

    _patch_destroy_common(monkeypatch, bound_uuid=NEW_UUID, manager_stub=stub, batch=run_batch)
    response = asyncio.run(admin_api.admin_destroy_xiangongyun_instance(
        instance_uuid=NEW_UUID, auth_token="token"))
    assert response["code"] == 0
    assert response["data"]["binding_cleared"] is True
    stub.destroy_instance.assert_called_once()
    assert batch_calls == [[("xiangongyun.instance_uuid", "")]]
    stub.unregister_instance.assert_called_once_with(NEW_UUID)


def test_destroy_route_keeps_binding_when_other_instance(monkeypatch):
    """销毁 UUID 不在池配置中：不动现有绑定。"""
    stub = make_manager_stub()
    batch = MagicMock(return_value={"results": [], "errors": []})
    _patch_destroy_common(monkeypatch, bound_uuid=EXISTING_UUID, manager_stub=stub, batch=batch)
    response = asyncio.run(admin_api.admin_destroy_xiangongyun_instance(
        instance_uuid=NEW_UUID, auth_token="token"))
    assert response["data"]["binding_cleared"] is False
    batch.assert_not_called()


def test_destroy_route_removes_extension_slot_and_note(monkeypatch):
    stub = make_manager_stub()
    batch = MagicMock(return_value={"results": [], "errors": []})
    snapshot = make_snapshot(EXISTING_UUID, pool=[(1, NEW_UUID)])
    _patch_destroy_common(monkeypatch, manager_stub=stub, batch=batch, snapshot=snapshot)
    response = asyncio.run(admin_api.admin_destroy_xiangongyun_instance(
        instance_uuid=NEW_UUID, auth_token="token"))
    assert response["data"]["binding_cleared"] is True
    assert response["data"]["pool_size"] == 1
    assert batch.call_args.kwargs["configs"] == [
        ("xiangongyun.pool.1.instance_uuid", ""),
        ("xiangongyun.pool.1.note", ""),
    ]


def test_destroy_route_rejects_active_instance(monkeypatch):
    stub = make_manager_stub()
    stub.instance_active_tasks.return_value = 1
    _patch_destroy_common(monkeypatch, bound_uuid=NEW_UUID, manager_stub=stub)
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(admin_api.admin_destroy_xiangongyun_instance(
            instance_uuid=NEW_UUID, auth_token="token"))
    assert exc_info.value.status_code == 409
    stub.destroy_instance.assert_not_called()


def test_destroy_route_rejects_persistent_active_binding_from_other_process(monkeypatch):
    stub = make_manager_stub()
    stub.instance_active_tasks.return_value = 0
    _patch_destroy_common(monkeypatch, bound_uuid=NEW_UUID, manager_stub=stub)
    admin_api.AIToolsModel.count_active_comfyui_instance_tasks.return_value = 1
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(admin_api.admin_destroy_xiangongyun_instance(
            instance_uuid=NEW_UUID, auth_token="token"))
    assert exc_info.value.status_code == 409
    stub.destroy_instance.assert_not_called()


def test_destroy_route_rejects_missing_api_key(monkeypatch):
    stub = make_manager_stub()
    _patch_destroy_common(monkeypatch, api_key="", manager_stub=stub)
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(admin_api.admin_destroy_xiangongyun_instance(
            instance_uuid=NEW_UUID, auth_token="token"))
    assert exc_info.value.status_code == 400
    stub.destroy_instance.assert_not_called()


def test_destroy_route_offloads_to_worker_thread(monkeypatch):
    """销毁（同步 requests）必须在工作线程执行（规则 1）"""
    main_thread_id = threading.get_ident()
    worker_thread_ids = []

    def destroy(*_args, **_kwargs):
        worker_thread_ids.append(threading.get_ident())
        return {}

    stub = make_manager_stub(destroy=destroy)
    _patch_destroy_common(monkeypatch, bound_uuid=EXISTING_UUID, manager_stub=stub)
    asyncio.run(admin_api.admin_destroy_xiangongyun_instance(
        instance_uuid=NEW_UUID, auth_token="token"))
    assert worker_thread_ids and worker_thread_ids[0] != main_thread_id
