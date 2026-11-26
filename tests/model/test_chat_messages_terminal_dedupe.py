"""ChatMessagesModel.has_replaced_pending_task：失败终态判重的幂等键构造与判定。

背景（2026-11-26 会话 ae0435d2 事故）：失败任务 pending 行被替换为「视频生成失败」
文案后，恢复轮询再次调用 replace-pending-task 命中 0 行，has_generated_result 又
识别不了不含结果卡片 HTML 的失败文案，前端 fallback append 重复写入失败消息。
本方法凭 pending 行幂等键（pending:{session}:{event_type}:{sorted ids}，创建见
script_writer_core/agents/pm_agent.py）识别"终态已写入过"。
"""

from model import chat_messages as cm
from model.chat_messages import ChatMessagesModel


def _capture_query(monkeypatch, count):
    captured = {}

    def fake_execute_query(sql, params=None, fetch_one=False, fetch_all=False):
        captured["sql"] = sql
        captured["params"] = params
        return {"cnt": count}

    monkeypatch.setattr(cm, "execute_query", fake_execute_query)
    return captured


def test_builds_idempotency_key_aligned_with_pm_agent(monkeypatch):
    captured = _capture_query(monkeypatch, 1)
    assert ChatMessagesModel.has_replaced_pending_task("sess-1", "video_task_submitted", [14302]) is True
    assert captured["params"][:2] == ("sess-1", "pending:sess-1:video_task_submitted:14302")


def test_sorts_and_normalizes_project_ids(monkeypatch):
    captured = _capture_query(monkeypatch, 1)
    # 前端可能传乱序 / 字符串 id，必须与 pm_agent 建键时的 sorted(int) 数值序对齐
    assert ChatMessagesModel.has_replaced_pending_task("sess-1", "image_task_submitted", ["14305", "14302"]) is True
    assert captured["params"][1] == "pending:sess-1:image_task_submitted:14302,14305"


def test_returns_false_when_no_replaced_row(monkeypatch):
    _capture_query(monkeypatch, 0)
    assert ChatMessagesModel.has_replaced_pending_task("sess-1", "video_task_submitted", [14302]) is False


def test_sql_excludes_still_pending_rows(monkeypatch):
    captured = _capture_query(monkeypatch, 0)
    ChatMessagesModel.has_replaced_pending_task("sess-1", "video_task_submitted", [14302])
    # 仍是 __PENDING_TASK__ 标记的行（未被替换）不得判为已终结；
    # 已删除（context_state != active）的行同样不得误判
    assert "NOT LIKE" in captured["sql"]
    assert "context_state = 'active'" in captured["sql"]
    assert captured["params"][2] == '\\_\\_PENDING\\_TASK\\_\\_:%'


def test_non_numeric_project_id_returns_false_without_query(monkeypatch):
    def boom(*a, **kw):  # 不应触发任何 DB 查询
        raise AssertionError("execute_query should not be called")

    monkeypatch.setattr(cm, "execute_query", boom)
    assert ChatMessagesModel.has_replaced_pending_task("sess-1", "video_task_submitted", ["abc"]) is False


def test_empty_args_return_false(monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("execute_query should not be called")

    monkeypatch.setattr(cm, "execute_query", boom)
    assert ChatMessagesModel.has_replaced_pending_task("", "video_task_submitted", [1]) is False
    assert ChatMessagesModel.has_replaced_pending_task("sess-1", "", [1]) is False
    assert ChatMessagesModel.has_replaced_pending_task("sess-1", "video_task_submitted", []) is False
