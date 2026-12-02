"""replace-pending-task 端点：失败终态的服务端判重（duplicate）OR 逻辑。

背景（2026-11-26 会话 ae0435d2 事故）：任务失败的 pending 行被替换为失败文案后，
刷新/切换会话触发的恢复轮询再次调用本端点，replaced=0 且 has_generated_result
（只识别成功结果卡片）为 False，前端据 duplicate=False 走 fallback append，
重复写入「视频生成失败」。端点必须在 affected=0 时追加 has_replaced_pending_task
判重（凭 pending 幂等键识别终态已写入）。
"""

import asyncio
import json
from types import SimpleNamespace

from api import script_writer as sw
from model.chat_messages import ChatMessagesModel
from model.chat_sessions import ChatSessionsModel


def _patch_common(monkeypatch, *, replaced, has_result, has_replaced):
    session = SimpleNamespace(user_id=1, session_type=2)
    monkeypatch.setattr(
        ChatSessionsModel, "get_by_session_id", staticmethod(lambda sid: session)
    )
    monkeypatch.setattr(sw, "ensure_owner", lambda uid, auth_uid: None)
    monkeypatch.setattr(sw, "get_auth_user_id", lambda request: 1)
    monkeypatch.setattr(
        ChatMessagesModel, "replace_pending_task", staticmethod(lambda *a, **kw: replaced)
    )
    monkeypatch.setattr(
        ChatMessagesModel, "has_generated_result", staticmethod(lambda *a, **kw: has_result)
    )
    monkeypatch.setattr(
        ChatMessagesModel, "has_replaced_pending_task", staticmethod(lambda *a, **kw: has_replaced)
    )
    monkeypatch.setattr(sw.session_storage, "invalidate_cache", lambda sid: None)


class _FakeRequest:
    def __init__(self, body):
        self._body = body

    async def json(self):
        return self._body


def _call(monkeypatch, *, replaced, has_result, has_replaced):
    _patch_common(
        monkeypatch,
        replaced=replaced,
        has_result=has_result,
        has_replaced=has_replaced,
    )
    body = {
        "task_type": "video_task_submitted",
        "project_ids": [14302],
        "content": "视频生成失败，请稍后重试。",
    }
    resp = asyncio.run(
        sw.replace_pending_task.__wrapped__(_FakeRequest(body), "s-1")
    )
    assert resp.status_code == 200
    return json.loads(resp.body)


def test_pending_row_replaced_normally(monkeypatch):
    data = _call(monkeypatch, replaced=1, has_result=False, has_replaced=False)
    assert data["success"] is True
    assert data["replaced"] == 1
    assert data["duplicate"] is False


def test_success_result_card_still_detected(monkeypatch):
    # 原有判重：历史已有成功结果卡片
    data = _call(monkeypatch, replaced=0, has_result=True, has_replaced=False)
    assert data["replaced"] == 0
    assert data["duplicate"] is True


def test_failure_terminal_detected_by_idempotency_key(monkeypatch):
    # 新增判重：pending 行已被替换为失败文案（无结果卡片），凭幂等键判重
    data = _call(monkeypatch, replaced=0, has_result=False, has_replaced=True)
    assert data["replaced"] == 0
    assert data["duplicate"] is True


def test_no_pending_and_no_terminal_is_not_duplicate(monkeypatch):
    # pending 行从未存在且无任何终态写入（如老会话直接 clean 过）：不判重，
    # 放行前端 append，避免吞掉合法的终态消息
    data = _call(monkeypatch, replaced=0, has_result=False, has_replaced=False)
    assert data["replaced"] == 0
    assert data["duplicate"] is False
