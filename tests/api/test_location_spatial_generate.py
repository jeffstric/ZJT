"""POST /api/locations/{id}/spatial/generate（根据默认图生成 3D 空间）单元测试
（location_3d_space_design.md §4.6）。

守护点：仅创建者可操作；已有世界必须显式 overwrite=true（用户手编过的世界
不被一键静默替换）；模型解析（请求指定 > 世界默认对话模型）；LLM 调用拿到
的是去掉 Bearer 前缀的原始令牌；生成失败/超时映射成可区分的错误码。
"""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

import server
from server import generate_location_spatial
from services.storyboard_spatial.exceptions import LocationWorldGenerateError

WORLD = "startScene('保安更衣室');\nmakeStage('地面', 4.2, 6, 0, 0, {h: 0.06});\nsetAnchor('default', 0, 1.6, -2.6, 0, 1.3, 2.5, 45);"
GENERATED = {
    "world_code": WORLD,
    "diagnostics": [{"code": "location_world_generated", "severity": "info", "message": "已生成"}],
    "model": {"name": "deepseek-v4-flash", "vendor_id": 7, "model_id": 11},
    "attempts": 1,
    "camera_source": "photo_vl",
    "stage_count": 4,
}


import pytest


@pytest.fixture(autouse=True)
def _register_enterprise_spatial_provider(monkeypatch):
    """3D 商业实现已迁 enterprise 包：本文件经主仓编排层触发商业链路，
    统一注册真实 Provider 并放行许可证 gate（本地无许可证）。"""
    import enterprise.services.license.runtime as license_runtime_module

    monkeypatch.setattr(license_runtime_module, "require_commercial_license", lambda: None)
    monkeypatch.setattr(license_runtime_module, "is_commercial_license_allowed", lambda: True)
    from services.storyboard_spatial.commercial_provider import (
        EnterpriseStoryboardSpatialProvider,
    )
    from services.storyboard_spatial import provider as spatial_provider_module

    monkeypatch.setattr(
        spatial_provider_module, "_provider", EnterpriseStoryboardSpatialProvider()
    )


class _Request:
    def __init__(self, body):
        self._body = body

    async def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


def _row(*, user_id=1, code=None, glb_url=None):
    return SimpleNamespace(id=10, user_id=user_id, world_id=3, name="保安更衣室",
                           reference_image="/upload/location/pic/995.png",
                           reference_yaw=None, three_scene_code=code,
                           glb_url=glb_url)


def _call(monkeypatch, *, row, body=None, auth="Bearer raw-token", user_id=1, generated=None, persist=True):
    """直接调用接口协程；返回 (response, 生成调用记录, 落库调用记录)。"""
    gen_calls, persist_calls = [], []

    async def fake_generate(location, *, auth_token=None, model_hint=None):
        gen_calls.append({"location_id": location.id, "auth_token": auth_token, "model_hint": model_hint})
        if isinstance(generated, Exception):
            raise generated
        if asyncio.iscoroutine(generated):
            await generated
        return generated or dict(GENERATED)

    def fake_persist(location_id, new_world, *, previous):
        persist_calls.append({"location_id": location_id, "world": new_world, "previous_yaw": previous.reference_yaw})
        return {"id": location_id, "three_scene_code": new_world}

    monkeypatch.setattr(server.LocationModel, "get_by_id", lambda _id: row)
    monkeypatch.setattr(server, "generate_location_world", fake_generate)
    if persist:
        monkeypatch.setattr(server, "persist_generated_world", fake_persist)
    response = asyncio.run(generate_location_spatial(
        10, request=_Request(body if body is not None else {}), auth_token=auth, user_id=user_id))
    return response, gen_calls, persist_calls


def test_owner_generates_and_persists_world(monkeypatch):
    hints = []
    monkeypatch.setattr(server, "get_default_llm_model", lambda uid, wid: {"model": "世界默认", "model_id": 5, "vendor_id": 4})
    monkeypatch.setattr(server, "build_model_hint", lambda body, default: hints.append((body, default)) or {"model": "世界默认", "vendor_id": 4})
    response, gen_calls, persist_calls = _call(monkeypatch, row=_row())
    assert response.status_code == 200
    body = json.loads(response.body)
    assert body["code"] == 0
    assert body["world_updated"] is True
    assert body["world_warnings"] == GENERATED["diagnostics"]
    assert body["generated"]["model"] == GENERATED["model"]
    assert body["data"]["three_scene_code"] == WORLD
    # LLM 调用拿到的是去掉 Bearer 前缀的原始令牌；模型来自世界默认对话模型
    assert gen_calls == [{"location_id": 10, "auth_token": "raw-token",
                         "model_hint": {"model": "世界默认", "vendor_id": 4}}]
    assert persist_calls[0]["world"] == WORLD and persist_calls[0]["previous_yaw"] is None
    assert hints and hints[0][1]["model"] == "世界默认"


def test_request_model_skips_world_default_lookup(monkeypatch):
    looked = []
    monkeypatch.setattr(server, "get_default_llm_model", lambda uid, wid: looked.append((uid, wid)) or {"model": "世界默认"})
    monkeypatch.setattr(server, "build_model_hint",
                        lambda body, default: {"model": body["model"], "vendor_id": int(body["vendor_id"])})
    _resp, gen_calls, _persist = _call(monkeypatch, row=_row(),
                                       body={"model": "glm-5.3-flash", "model_id": "21", "vendor_id": "4"})
    assert looked == []                                   # 请求指定了模型就不查世界默认
    assert gen_calls[0]["model_hint"] == {"model": "glm-5.3-flash", "vendor_id": 4}


def test_existing_world_requires_explicit_overwrite(monkeypatch):
    monkeypatch.setattr(server, "get_default_llm_model", lambda uid, wid: None)
    monkeypatch.setattr(server, "build_model_hint", lambda body, default: None)
    existing = _row(code="startScene('x');\nmakeStage('地面', 4, 4, 0, 0);")
    response, gen_calls, persist_calls = _call(monkeypatch, row=existing, body={})
    assert response.status_code == 409
    assert json.loads(response.body)["error_code"] == "world_exists"
    assert gen_calls == [] and persist_calls == []
    # "true" 字符串 / 1 都不算显式确认
    for fake_true in ("true", 1, "yes"):
        response, gen_calls, _persist = _call(monkeypatch, row=existing, body={"overwrite": fake_true})
        assert response.status_code == 409 and gen_calls == []
    # 显式布尔 true 才覆盖
    response, gen_calls, persist_calls = _call(monkeypatch, row=existing, body={"overwrite": True})
    assert response.status_code == 200 and len(gen_calls) == 1 and len(persist_calls) == 1


def test_non_owner_and_missing_location(monkeypatch):
    response, gen_calls, _persist = _call(monkeypatch, row=_row(user_id=2), user_id=1)
    assert response.status_code == 403 and gen_calls == []
    response, gen_calls, _persist = _call(monkeypatch, row=None)
    assert response.status_code == 404 and gen_calls == []


def test_missing_user_id_header_is_400(monkeypatch):
    monkeypatch.setattr(server.LocationModel, "get_by_id", lambda _id: _row())
    with patch.object(server, "generate_location_world") as generate_mock, pytest.raises(HTTPException) as exc_info:
        asyncio.run(generate_location_spatial(10, request=_Request({}), auth_token="Bearer x", user_id=None))
    assert exc_info.value.status_code == 400
    generate_mock.assert_not_called()


@pytest.mark.parametrize("error,expected_status,expected_code", [
    (LocationWorldGenerateError("场景没有默认图", code="no_reference_image", status_code=400), 400, "no_reference_image"),
    (LocationWorldGenerateError("未配置视觉模型", code="no_vl_model", status_code=400), 400, "no_vl_model"),
    (LocationWorldGenerateError("模型输出不构成有效的 3D 空间", code="invalid_output", status_code=502), 502, "invalid_output"),
])
def test_generate_errors_keep_code_and_never_persist(monkeypatch, error, expected_status, expected_code):
    monkeypatch.setattr(server, "get_default_llm_model", lambda uid, wid: None)
    monkeypatch.setattr(server, "build_model_hint", lambda body, default: None)
    response, _gen_calls, persist_calls = _call(monkeypatch, row=_row(), generated=error)
    assert response.status_code == expected_status
    assert json.loads(response.body)["error_code"] == expected_code
    assert persist_calls == []


def test_generate_timeout_is_504(monkeypatch):
    async def slow():
        await asyncio.sleep(1)

    monkeypatch.setattr(server, "get_default_llm_model", lambda uid, wid: None)
    monkeypatch.setattr(server, "build_model_hint", lambda body, default: None)
    monkeypatch.setattr(server, "LOCATION_WORLD_GEN_TOTAL_TIMEOUT", 0.02)
    response, _gen_calls, persist_calls = _call(monkeypatch, row=_row(), generated=slow())
    assert response.status_code == 504
    assert json.loads(response.body)["error_code"] == "generate_timeout"
    assert persist_calls == []


def test_manual_generate_conflicts_with_auto_inflight(monkeypatch):
    """后台自动生成进行中，手动生成返回 409 world_generating（防双跑）。"""
    monkeypatch.setattr(server, "is_auto_generate_world_inflight", lambda _id: True)
    response, gen_calls, persist_calls = _call(monkeypatch, row=_row())
    assert response.status_code == 409
    assert json.loads(response.body)["error_code"] == "world_generating"
    assert gen_calls == [] and persist_calls == []


def test_glb_bound_scene_rejected_409(monkeypatch):
    """GLB 唯一权威（§30）：绑定 GLB 环境的场景拒绝体块世界生成，
    即使显式 overwrite=true 也不放行（先删 3D 空间解绑后才可生成）。"""
    monkeypatch.setattr(server, "get_default_llm_model", lambda uid, wid: None)
    monkeypatch.setattr(server, "build_model_hint", lambda body, default: None)
    row = _row(glb_url="/assets/scenes/hall.glb")
    response, gen_calls, persist_calls = _call(monkeypatch, row=row, body={"overwrite": True})
    assert response.status_code == 409
    body = json.loads(response.body)
    assert body["error_code"] == "env_glb_bound"
    assert "网页版编辑器" in body["message"]
    assert gen_calls == [] and persist_calls == []


def test_malformed_body_is_treated_as_empty(monkeypatch):
    monkeypatch.setattr(server, "get_default_llm_model", lambda uid, wid: None)
    hints = []
    monkeypatch.setattr(server, "build_model_hint", lambda body, default: hints.append(body) or None)
    response, _gen_calls, _persist = _call(monkeypatch, row=_row(), body=ValueError("bad json"))
    assert response.status_code == 200
    assert hints == [{}]
    response, _gen_calls, _persist = _call(monkeypatch, row=_row(), body=["not", "a", "dict"])
    assert response.status_code == 200 and hints[-1] == {}
