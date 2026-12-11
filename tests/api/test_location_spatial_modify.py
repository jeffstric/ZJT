"""POST /api/locations/{id}/spatial/modify（按修改意见改写 3D 空间）单元测试
（location_3d_space_design.md §4.7）。

守护点：商业能力门；仅创建者可操作；空意见 / 无世界 / 自动生成中不触发 LLM；
模型解析（请求指定 > 世界默认对话模型）；LLM 拿到的是去掉 Bearer 前缀的原始
令牌；**任何路径都不写库**（改写结果只回前端预览）。
"""
import asyncio
import json
from types import SimpleNamespace

import pytest

import server
from server import modify_location_spatial

ORIGINAL = "startScene('保安更衣室');\nmakeStage('地面', 4.2, 6, 0, 0, {h: 0.06});"
NEW_WORLD = ORIGINAL + "\nmakeStage('沙发', 2, 1, 1, 1, {h: 0.5});"


@pytest.fixture(autouse=True)
def _register_spatial_provider(monkeypatch):
    """3D 空间是商业能力：注册一个占位 Provider 让能力门放行。

    本接口只用到「Provider 是否注册」这一位（生成/自动生成进行中判定都在
    server 层被 monkeypatch 掉），不依赖加密商业包，测试可在社区仓独立跑。
    """
    from services.storyboard_spatial import provider as spatial_provider_module

    monkeypatch.setattr(spatial_provider_module, "get_spatial_provider",
                        lambda: SimpleNamespace(available=True))


class _Request:
    def __init__(self, body):
        self._body = body

    async def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


def _row(*, user_id=1, code=ORIGINAL):
    return SimpleNamespace(id=10, user_id=user_id, world_id=3, name="保安更衣室",
                           reference_image="/upload/location/pic/995.png",
                           reference_yaw=None, three_scene_code=code)


def _call(monkeypatch, *, row, body=None, auth="Bearer raw-token", user_id=1, result=None,
          inflight=False):
    """直接调用接口协程；返回 (response, LLM 调用记录, 写库调用记录)。"""
    llm_calls, write_calls = [], []

    async def fake_modify(message, world_code, *, model=None, vendor_id=None,
                          model_id=None, auth_token=None):
        llm_calls.append({"message": message, "world_code": world_code, "model": model,
                          "vendor_id": vendor_id, "model_id": model_id,
                          "auth_token": auth_token})
        if asyncio.iscoroutine(result):
            await result
        return result or {"success": True, "world_code": NEW_WORLD, "warnings": [],
                          "model": model, "attempts": 1}

    monkeypatch.setattr(server.LocationModel, "get_by_id", lambda _id: row)
    monkeypatch.setattr(server.LocationModel, "update", lambda *a, **k: write_calls.append((a, k)))
    monkeypatch.setattr(server, "modify_location_world", fake_modify)
    monkeypatch.setattr(server, "is_auto_generate_world_inflight", lambda _id: inflight)
    response = asyncio.run(modify_location_spatial(
        10, request=_Request(body if body is not None else {"message": "加一张沙发"}),
        auth_token=auth, user_id=user_id))
    return response, llm_calls, write_calls


def test_owner_modifies_world_without_persisting(monkeypatch):
    monkeypatch.setattr(server, "get_default_llm_model",
                        lambda uid, wid: {"model": "世界默认", "model_id": 5, "vendor_id": 4})
    response, llm_calls, write_calls = _call(monkeypatch, row=_row())
    assert response.status_code == 200
    body = json.loads(response.body)
    assert body["code"] == 0
    assert body["data"]["three_scene_code"] == NEW_WORLD
    assert body["data"]["world_updated"] is False
    assert body["data"]["attempts"] == 1
    # 基准世界取库里的；模型来自世界默认对话模型；令牌已剥 Bearer
    assert llm_calls == [{"message": "加一张沙发", "world_code": ORIGINAL, "model": "世界默认",
                          "vendor_id": 4, "model_id": 5, "auth_token": "raw-token"}]
    assert write_calls == []


def test_request_world_code_and_model_take_priority(monkeypatch):
    looked = []
    monkeypatch.setattr(server, "get_default_llm_model",
                        lambda uid, wid: looked.append((uid, wid)) or {"model": "世界默认"})
    draft = ORIGINAL + "\nmakeProp('未保存的摆件', 0, 0, {shape: 'box'});"
    response, llm_calls, _writes = _call(monkeypatch, row=_row(), body={
        "message": "加一张沙发", "world_code": draft,
        "model": "glm-5.3-flash", "model_id": "21", "vendor_id": "4"})
    assert response.status_code == 200
    assert looked == []                                   # 请求指定了模型就不查世界默认
    assert llm_calls[0]["world_code"] == draft            # 代码框未保存内容也参与改写
    assert llm_calls[0]["model"] == "glm-5.3-flash"
    assert llm_calls[0]["vendor_id"] == 4 and llm_calls[0]["model_id"] == 21


def test_non_owner_and_missing_location(monkeypatch):
    response, llm_calls, _writes = _call(monkeypatch, row=_row(user_id=2), user_id=1)
    assert response.status_code == 403 and llm_calls == []
    response, llm_calls, _writes = _call(monkeypatch, row=None)
    assert response.status_code == 404 and llm_calls == []


def test_empty_message_and_missing_world(monkeypatch):
    monkeypatch.setattr(server, "get_default_llm_model", lambda uid, wid: {"model": "m"})
    response, llm_calls, _writes = _call(monkeypatch, row=_row(), body={"message": "  "})
    assert response.status_code == 400
    assert json.loads(response.body)["error_code"] == "message_required"
    assert llm_calls == []

    response, llm_calls, _writes = _call(monkeypatch, row=_row(code=""), body={"message": "加沙发"})
    assert response.status_code == 400
    assert json.loads(response.body)["error_code"] == "world_missing"
    assert llm_calls == []


def test_missing_model_is_400(monkeypatch):
    monkeypatch.setattr(server, "get_default_llm_model", lambda uid, wid: None)
    response, llm_calls, _writes = _call(monkeypatch, row=_row())
    assert response.status_code == 400
    assert json.loads(response.body)["error_code"] == "model_missing"
    assert llm_calls == []


def test_auto_generate_inflight_is_409(monkeypatch):
    monkeypatch.setattr(server, "get_default_llm_model", lambda uid, wid: {"model": "m"})
    response, llm_calls, _writes = _call(monkeypatch, row=_row(), inflight=True)
    assert response.status_code == 409
    assert json.loads(response.body)["error_code"] == "world_generating"
    assert llm_calls == []


def test_llm_failure_is_502_and_never_persists(monkeypatch):
    monkeypatch.setattr(server, "get_default_llm_model", lambda uid, wid: {"model": "m"})
    response, _llm_calls, write_calls = _call(monkeypatch, row=_row(), result={
        "success": False, "error": "模型调用失败，请重试或手动修改世界代码", "attempts": 1})
    assert response.status_code == 502
    body = json.loads(response.body)
    assert body["error_code"] == "modify_failed"
    assert "模型调用失败" in body["message"]
    assert write_calls == []


def test_timeout_is_504(monkeypatch):
    async def slow():
        await asyncio.sleep(1)

    monkeypatch.setattr(server, "get_default_llm_model", lambda uid, wid: {"model": "m"})
    monkeypatch.setattr(server, "LOCATION_WORLD_MODIFY_TOTAL_TIMEOUT", 0.02)
    response, _llm_calls, write_calls = _call(monkeypatch, row=_row(), result=slow())
    assert response.status_code == 504
    assert json.loads(response.body)["error_code"] == "modify_timeout"
    assert write_calls == []


def test_malformed_body_is_treated_as_empty(monkeypatch):
    monkeypatch.setattr(server, "get_default_llm_model", lambda uid, wid: {"model": "m"})
    for bad in (ValueError("bad json"), ["not", "a", "dict"]):
        response, llm_calls, _writes = _call(monkeypatch, row=_row(), body=bad)
        assert response.status_code == 400 and llm_calls == []


def test_enterprise_gate_is_fail_closed(monkeypatch):
    """未注册商业 Provider：统一 403，不触碰 LLM 也不写库。"""
    from services.storyboard_spatial import provider as spatial_provider_module

    monkeypatch.setattr(spatial_provider_module, "get_spatial_provider", lambda: None)
    response, llm_calls, write_calls = _call(monkeypatch, row=_row())
    assert response.status_code == 403
    assert json.loads(response.body)["code"] == "enterprise_only"
    assert llm_calls == [] and write_calls == []
