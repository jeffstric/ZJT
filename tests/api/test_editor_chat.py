"""网页编辑器「对话改建模」接口单测（POST/GET /api/locations/{id}/editor-chat）。

守护点（与 scene-spec / scene-asset 同口径的权限与校验）：
- 仅创建者可提交/轮询/回传；场景不存在 404；缺 X-User-Id 400；
- 提交校验：空内容 400、文字超长 400、附图超 4 张 400、非图片 data URL 400、
  非 JSON 请求体 400；spec 非 dict 按无 spec 处理（自动转新建模式）；
- mode 判定回传（modify/new）；请求落盘队列目录（upload/editor_chat/<rid>/）；
- GET 轮询：rid 非 32 位 hex 404（防路径穿越）、请求归属场景不符 404、
  pending/done 状态与 spec/图片 URL 回传；
- shot 回传：合法 png dataURL 落盘 + shot_ts，非法 400。
"""
import asyncio
import json
import os
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

import server
from server import (create_location_editor_chat, get_location_editor_chat,
                    post_location_editor_chat_shot)
from services.storyboard_spatial import editor_chat as ec

PNG_DATA_URL = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
                "AAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


class _FakeRequest:
    """接口层只用 request.json()；最小替身。"""

    def __init__(self, payload):
        self._payload = payload

    async def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def _location(*, user_id=1):
    return SimpleNamespace(id=10, user_id=user_id, name="保安更衣室",
                           reference_image=None)


@pytest.fixture
def chat_root(tmp_path):
    root = str(tmp_path / "editor_chat")
    with patch.object(ec, "EDITOR_CHAT_ROOT", root), \
         patch.object(ec, "process_request", new=AsyncMock()) as proc:
        yield root, proc


def _post(chat_root, payload, *, user_id=1, location=None):
    with patch.object(server.LocationModel, "get_by_id",
                      return_value=location if location is not None else _location()):
        resp = asyncio.run(create_location_editor_chat(
            10, _FakeRequest(payload), auth_token=None, user_id=user_id))
    return resp


def _get(chat_root, rid, *, user_id=1, location_id=10):
    with patch.object(server.LocationModel, "get_by_id", return_value=_location()):
        return asyncio.run(get_location_editor_chat(
            location_id, rid, user_id=user_id))


def _body(resp):
    return json.loads(resp.body)


# ==================== POST 提交 ====================

def test_create_request_owner_ok_modify_mode(chat_root):
    root, proc = chat_root
    resp = _post(root, {"text": "把床往左移一点", "images": [],
                        "spec": {"room": {"width": 4}, "objects": []}})
    assert resp.status_code == 200
    body = _body(resp)
    assert body["code"] == 0
    rid = body["data"]["id"]
    assert ec.RID_RE.match(rid)
    assert body["data"]["mode"] == "modify"
    # 队列落盘 + 后台任务已挂上
    msg = ec.read_message(root, rid)
    assert msg["status"] == "pending"
    assert msg["location_id"] == 10
    proc.assert_called_once()


def test_create_request_new_scene_flag_and_auto_new(chat_root):
    root, _ = chat_root
    r1 = _post(root, {"text": "生成一个书房", "new_scene": True, "spec": None})
    assert _body(r1)["data"]["mode"] == "new"
    # spec 非 dict（脏数据）→ 按无 spec 处理，自动转新建
    r2 = _post(root, {"text": "改一下", "spec": "not-a-dict"})
    assert _body(r2)["data"]["mode"] == "new"


def test_create_request_with_image_attachment(chat_root):
    root, _ = chat_root
    resp = _post(root, {"text": "照图改", "images": [{"name": "a.png", "data": PNG_DATA_URL}],
                        "spec": None, "new_scene": True})
    rid = _body(resp)["data"]["id"]
    assert set(os.listdir(os.path.join(root, rid))) == {"message.json", "img_0.png"}


def test_create_request_validation_400s(chat_root):
    root, _ = chat_root
    # 空内容
    assert _post(root, {"text": "  ", "images": []}).status_code == 400
    # 附图超上限
    many = [{"name": "a.png", "data": PNG_DATA_URL}] * (ec.MAX_IMAGES + 1)
    assert _post(root, {"text": "x", "images": many}).status_code == 400
    # 非图片 data URL
    assert _post(root, {"text": "x",
                        "images": [{"name": "a", "data": "data:text/plain,hi"}]}).status_code == 400
    # 文字超长
    assert _post(root, {"text": "字" * (ec.MAX_TEXT_CHARS + 1)}).status_code == 400
    # 非 JSON 请求体
    assert _post(root, ValueError("bad json")).status_code == 400


def test_create_request_permissions(chat_root):
    root, _ = chat_root
    payload = {"text": "改一下"}
    # 非创建者 403
    assert _post(root, payload, user_id=2, location=_location(user_id=1)).status_code == 403
    # 场景不存在 404
    with patch.object(server.LocationModel, "get_by_id", return_value=None):
        resp = asyncio.run(create_location_editor_chat(
            10, _FakeRequest(payload), auth_token=None, user_id=1))
    assert resp.status_code == 404
    # 缺 X-User-Id → 400
    with patch.object(server.LocationModel, "get_by_id", return_value=_location()), \
         pytest.raises(HTTPException) as exc_info:
        asyncio.run(create_location_editor_chat(
            10, _FakeRequest(payload), auth_token=None, user_id=None))
    assert exc_info.value.status_code == 400


# ==================== GET 轮询 ====================

def test_get_request_pending_then_done(chat_root):
    root, _ = chat_root
    rid = _body(_post(root, {"text": "改一下", "spec": {"objects": []}}))["data"]["id"]
    resp = _get(root, rid)
    assert resp.status_code == 200
    data = _body(resp)["data"]
    assert data["status"] == "pending"
    assert data["spec"] is None
    assert data["images"] == []
    # 模拟后台完成：状态 done + spec.json 落盘
    msg = ec.read_message(root, rid)
    msg["status"] = "done"
    msg["reply"] = "已更新"
    ec.write_message(root, msg)
    with open(os.path.join(root, rid, "spec.json"), "w", encoding="utf-8") as f:
        json.dump({"room": {"width": 4}, "objects": []}, f)
    data = _body(_get(root, rid))["data"]
    assert data["status"] == "done"
    assert data["reply"] == "已更新"
    assert data["spec"]["room"]["width"] == 4


def test_get_request_rejects_bad_rid_and_foreign_location(chat_root):
    root, _ = chat_root
    rid = _body(_post(root, {"text": "改一下"}))["data"]["id"]
    # 路径穿越样式 rid → 404
    assert _get(root, "../etc").status_code == 404
    assert _get(root, "z" * 32).status_code == 404
    # 请求归属场景不符 → 404
    assert _get(root, rid, location_id=11).status_code == 404
    # 非创建者 → 403
    with patch.object(server.LocationModel, "get_by_id", return_value=_location(user_id=2)):
        resp = asyncio.run(get_location_editor_chat(10, rid, user_id=1))
    assert resp.status_code == 403


# ==================== POST shot 回传 ====================

def test_post_shot_saves_png(chat_root):
    root, _ = chat_root
    rid = _body(_post(root, {"text": "改一下"}))["data"]["id"]
    with patch.object(server.LocationModel, "get_by_id", return_value=_location()):
        resp = asyncio.run(post_location_editor_chat_shot(
            10, rid, _FakeRequest({"data": PNG_DATA_URL}), user_id=1))
    assert resp.status_code == 200
    assert os.path.exists(os.path.join(root, rid, "shot.png"))
    assert ec.read_message(root, rid)["shot_ts"]


def test_post_shot_validation(chat_root):
    root, _ = chat_root
    rid = _body(_post(root, {"text": "改一下"}))["data"]["id"]
    with patch.object(server.LocationModel, "get_by_id", return_value=_location()):
        # 非法 data → 400
        resp = asyncio.run(post_location_editor_chat_shot(
            10, rid, _FakeRequest({"data": "data:image/gif;base64,AAA"}), user_id=1))
        assert resp.status_code == 400
        # 不存在的请求 → 404
        resp = asyncio.run(post_location_editor_chat_shot(
            10, "0" * 32, _FakeRequest({"data": PNG_DATA_URL}), user_id=1))
        assert resp.status_code == 404
        # 非创建者 → 403
        with patch.object(server.LocationModel, "get_by_id", return_value=_location(user_id=2)):
            resp = asyncio.run(post_location_editor_chat_shot(
                10, rid, _FakeRequest({"data": PNG_DATA_URL}), user_id=1))
        assert resp.status_code == 403


# ==================== 磁盘 IO 不占事件循环（AGENTS.md 规则 1） ====================

def test_editor_chat_disk_io_runs_off_event_loop():
    """editor_chat 的同步磁盘 IO 必须经 asyncio.to_thread 下放线程（源码守卫）。

    create_request（全量扫队列目录 + 解码落盘最多 4 张约 8MB 附图）、read_request /
    read_message（轮询接口）、save_shot（截图 base64 解码落盘）都是同步 IO，直接在
    async 接口里调用会阻塞整个事件循环——只许以函数引用形式交给 to_thread。
    """
    source = Path(server.__file__).read_text(encoding="utf-8")
    for name in ("create_request", "read_request", "read_message", "save_shot"):
        assert re.search(rf"asyncio\.to_thread\(\s*ec\.{name},", source), name
    direct_call = re.compile(
        r"\bec\.(?:create_request|read_request|read_message|save_shot)\s*\(")
    assert not direct_call.search(source), "editor_chat 同步 IO 不许在接口里直接调用"