"""场景顶视图提交身份（user_id / token）测试。

真机 2026-12-11 故事板 155 / 世界 316：故事板属于 user 2、场景属于 user 111，
旧实现固定用 ``location.user_id`` 提交却带请求者令牌，``/api/image-edit`` 校验
``user_id_from_token != user_id`` → 400「用户ID不匹配」→ 顶视图永远生成不出来
（只记一行日志），直到场景主人自己触发生图才补上。

覆盖：
- 请求者令牌可解析：按请求者身份提交（谁触发谁用自己的算力）；
- 请求令牌缺失/失效：回退场景主人（主人令牌 + 主人 id，身份始终一致）；
- 场景没有主人 / 主人无令牌：返回空令牌，调用方按失败处理；
- generate_photo_top_view_sync 真正用请求者身份调 edit_image。
"""
from types import SimpleNamespace

import pytest

from services.storyboard_spatial import scene_photo_topview_service as svc


@pytest.fixture
def tokens(monkeypatch):
    """桩掉 user_tokens 查询：by_token=令牌→user_id，by_user=user_id→令牌。"""
    state = {"by_token": {}, "by_user": {}}
    monkeypatch.setattr(
        svc.UserTokensModel,
        "get_user_id_by_token",
        staticmethod(lambda token: state["by_token"].get(token)),
    )
    monkeypatch.setattr(
        svc.UserTokensModel,
        "get_token_by_user_id",
        staticmethod(lambda user_id: state["by_user"].get(int(user_id))),
    )
    return state


def test_prefers_requester_identity(tokens):
    tokens["by_token"]["requester-token"] = 2
    tokens["by_user"][111] = "owner-token"

    assert svc._submit_identity({"user_id": 111}, "requester-token") == (
        "2",
        "requester-token",
    )


def test_falls_back_to_owner_when_request_token_invalid(tokens):
    tokens["by_user"][111] = "owner-token"

    assert svc._submit_identity({"user_id": 111}, "expired-token") == (
        "111",
        "owner-token",
    )


def test_falls_back_to_owner_without_request_token(tokens):
    tokens["by_user"][111] = "owner-token"

    assert svc._submit_identity({"user_id": 111}, "") == ("111", "owner-token")


def test_no_owner_token_returns_empty_token(tokens):
    assert svc._submit_identity({"user_id": 111}, "") == ("111", "")
    assert svc._submit_identity({"user_id": ""}, "") == ("", "")


def test_generate_sync_submits_with_requester_identity(tokens, monkeypatch):
    tokens["by_token"]["requester-token"] = 2
    tokens["by_user"][111] = "owner-token"
    location = SimpleNamespace(
        id=6951,
        user_id=111,
        world_id=316,
        reference_image="/upload/location/pic/main.png",
        reference_images="[]",
    )
    monkeypatch.setattr(
        svc.LocationModel, "get_by_id", staticmethod(lambda location_id: location)
    )
    monkeypatch.setattr(
        svc, "resolve_upload_path", lambda photo, user_id=None: ("/tmp/main.png", None)
    )
    monkeypatch.setattr(svc.os.path, "isfile", lambda path: True)
    calls = {}

    def _fake_edit_image(**kwargs):
        calls.update(kwargs)
        # 提交即失败：只关心提交身份，不走轮询/落库。
        return {"success": False, "error": "stop"}

    monkeypatch.setattr(svc, "edit_image", _fake_edit_image)

    result = svc.generate_photo_top_view_sync(6951, "requester-token")

    assert result["status"] == "failed"
    assert calls["user_id"] == "2"
    assert calls["auth_token"] == "requester-token"
    assert calls["world_id"] == "316"
    assert calls["image_url"] == "/upload/location/pic/main.png"
