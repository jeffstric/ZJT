"""场景顶视图/宽幅共用提交身份 ``_submit_identity`` 测试。

真机 2026-12-11 故事板 155 / 世界 316：故事板属于 user 2、场景属于 user 111，
旧实现固定用 ``location.user_id`` 提交却带请求者令牌，``/api/image-edit`` 校验
``user_id_from_token != user_id`` → 400「用户ID不匹配」。
修复原则：只使用请求者本人的有效令牌（谁触发谁用自己的算力）；
**不再回退场景主人 ``location.user_id`` 的 DB token**（场景主人不是发起人，
回退会越权扣场景主人的算力）；兼容 ``Bearer `` 前缀输入并返回裸 token。

覆盖：
- 请求者令牌（裸 token / 带 Bearer 前缀）可解析：按请求者身份提交；
- 请求令牌缺失/失效/查询异常：返回 ``("", "")``，绝不调用 get_token_by_user_id 回退主人；
- generate_photo_top_view_sync 真正用请求者身份调 edit_image，无有效令牌时不调 edit_image。
"""
from types import SimpleNamespace

import pytest

from services.storyboard_spatial import scene_photo_topview_service as svc


@pytest.fixture
def tokens(monkeypatch):
    """桩掉 user_tokens 查询，并记录是否发生过「按 user_id 捞主人 token」的回退查询。"""
    state = {"by_token": {}, "by_user": {}, "by_user_calls": []}
    monkeypatch.setattr(
        svc.UserTokensModel,
        "get_user_id_by_token",
        staticmethod(lambda token: state["by_token"].get(token)),
    )

    def _by_user(user_id):
        state["by_user_calls"].append(user_id)
        return state["by_user"].get(int(user_id))

    monkeypatch.setattr(
        svc.UserTokensModel, "get_token_by_user_id", staticmethod(_by_user)
    )
    return state


def test_prefers_requester_identity(tokens):
    tokens["by_token"]["requester-token"] = 2
    tokens["by_user"][111] = "owner-token"

    assert svc._submit_identity({"user_id": 111}, "requester-token") == (
        "2",
        "requester-token",
    )
    assert tokens["by_user_calls"] == []


def test_bearer_prefixed_request_token_resolves_requester(tokens):
    """带 'Bearer ' 的 Authorization 原值剥前缀后命中请求者，不误入回退。"""
    tokens["by_token"]["requester-token"] = 2
    tokens["by_user"][111] = "owner-token"

    assert svc._submit_identity({"user_id": 111}, "Bearer requester-token") == (
        "2",
        "requester-token",
    )
    assert tokens["by_user_calls"] == []


def test_invalid_request_token_never_falls_back_to_owner(tokens):
    """token 失效/被顶号：即使主人有 token 也绝不回退，返回空 token 不扣主人钱。"""
    tokens["by_user"][111] = "owner-token"

    assert svc._submit_identity({"user_id": 111}, "expired-token") == ("", "")
    assert tokens["by_user_calls"] == []


def test_missing_request_token_never_falls_back_to_owner(tokens):
    tokens["by_user"][111] = "owner-token"

    assert svc._submit_identity({"user_id": 111}, "") == ("", "")
    assert svc._submit_identity({"user_id": 111}, "   ") == ("", "")
    assert svc._submit_identity({"user_id": ""}, "") == ("", "")
    assert tokens["by_user_calls"] == []


def test_token_db_exception_returns_empty_without_owner_fallback(tokens, monkeypatch):
    monkeypatch.setattr(
        svc.UserTokensModel,
        "get_user_id_by_token",
        staticmethod(lambda token: (_ for _ in ()).throw(RuntimeError("db down"))),
    )
    assert svc._submit_identity({"user_id": 111}, "some-token") == ("", "")
    assert tokens["by_user_calls"] == []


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


def test_generate_sync_never_submits_with_owner_token_when_request_invalid(tokens, monkeypatch):
    """顶视图端到端防回归：请求 token 失效时，绝不拿主人 token 去调 edit_image。"""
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
    monkeypatch.setattr(
        svc, "edit_image",
        lambda **k: pytest.fail("请求令牌失效时不应使用场景主人 token 提交扣费"),
    )

    result = svc.generate_photo_top_view_sync(6951, "expired-token")

    assert result["status"] == "failed"
    assert tokens["by_user_calls"] == []
