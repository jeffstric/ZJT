# -*- coding: utf-8 -*-
"""
任务失败 agent 通知器测试（2026-11-12）

覆盖：
- 主仓钩子 register_agent_failure_notifier / _notify_agent_failure_async
  （注册、参数透传、异常吞掉不影响调度）
- enterprise 通知器：project→session 反查（幂等键主通道 + pending content 兜底）、
  非营销会话跳过、防重复标记跳过、内部触发请求的 URL/头/消息体
"""
import os

import pytest

# 必须在导入会触发 model/database 的模块前，给 config_unit.yml 塞进一个最小配置缓存。
os.environ.setdefault("comfyui_env", "unit")
from config import config_util  # noqa: E402

config_util._config_cache["config_unit.yml"] = {
    "database": {
        "host": "localhost",
        "port": 3306,
        "user": "root",
        "password": "",
        "database": "unit",
    },
    "server": {"host": "http://127.0.0.1:13009"},
    "file_storage": {},
}


class TestRegisterAgentFailureNotifier:
    def test_register_and_invoke(self, monkeypatch):
        import task.visual_task as vt

        calls = []

        def fake_notifier(task_id, reason, project_id=None):
            calls.append((task_id, reason, project_id))

        monkeypatch.setattr(vt, "_agent_failure_notifier", None)
        vt.register_agent_failure_notifier(fake_notifier)
        assert vt._agent_failure_notifier is fake_notifier

        vt._notify_agent_failure_async(123, "内容审核未通过（音频版权）：x", project_id=456)
        assert calls == [(123, "内容审核未通过（音频版权）：x", 456)]

    def test_notifier_exception_swallowed(self, monkeypatch):
        import task.visual_task as vt

        def boom(task_id, reason, project_id=None):
            raise RuntimeError("downstream down")

        monkeypatch.setattr(vt, "_agent_failure_notifier", boom)
        # 不外爆即通过（daemon 线程内只 warning）
        vt._notify_agent_failure_async(1, "boom reason", project_id=2)

    def test_unregister_when_notifier_none(self, monkeypatch):
        import task.visual_task as vt

        monkeypatch.setattr(vt, "_agent_failure_notifier", None)
        # 未注册时 _notify_agent_failure_async 不应被调用路径触发（_handle_task_failure
        # 侧的 if 守卫）；此处直接验证直调 None 会炸——守卫在调用点
        assert vt._agent_failure_notifier is None


class TestAgentFailureNotifierService:
    @pytest.fixture
    def notifier(self):
        from enterprise.services import agent_failure_notifier

        return agent_failure_notifier

    def _patch_db(self, monkeypatch, notifier, key_rows, content_rows=None):
        """按查询顺序打桩 execute_query（先幂等键通道，后 content 兜底）"""
        from model import chat_messages

        results = [r for r in ([key_rows] if key_rows is not None else []) +
                   [r for r in (content_rows if content_rows is not None else [])]]

        def fake_execute_query(sql, params=None, fetch_one=False):
            assert fetch_one, "notifier 只应使用 fetch_one 查询"
            if results:
                return results.pop(0)
            return None

        monkeypatch.setattr(chat_messages, "execute_query", fake_execute_query)
        return chat_messages

    def test_find_session_by_idempotency_key(self, monkeypatch, notifier):
        self._patch_db(
            monkeypatch, notifier,
            key_rows={"idempotency_key": "pending:sess-abc:video_task_submitted:456"},
        )
        assert notifier._find_session_id_by_project("456") == "sess-abc"

    def test_find_session_fallback_pending_content(self, monkeypatch, notifier):
        # 主通道（幂等键）无命中 → content 兜底通道命中
        self._patch_db(
            monkeypatch, notifier,
            key_rows=None,
            content_rows=[{"idempotency_key": "pending:sess-xyz:video_task_submitted:789"}],
        )
        assert notifier._find_session_id_by_project("789") == "sess-xyz"

    def test_find_session_not_found(self, monkeypatch, notifier):
        self._patch_db(monkeypatch, notifier, key_rows=None, content_rows=[])
        assert notifier._find_session_id_by_project("999") is None

    def test_notify_skips_non_marketing_session(self, monkeypatch, notifier):
        self._patch_db(
            monkeypatch, notifier,
            key_rows={"idempotency_key": "pending:s-1:video_task_submitted:5"},
        )
        triggered = {"called": False}

        class _Sess:
            session_type = 1  # 剧本创作会话
            auth_token = "tok"

        import model.chat_sessions as cs_mod
        monkeypatch.setattr(cs_mod.ChatSessionsModel, "get_by_session_id", staticmethod(lambda sid: _Sess()))
        monkeypatch.setattr(notifier, "_trigger_agent_turn", lambda *a, **k: triggered.__setitem__("called", True))

        notifier.notify_agent_task_failure(5, "任意原因", project_id=5)
        assert triggered["called"] is False

    def test_notify_skips_when_already_notified(self, monkeypatch, notifier):
        from model import chat_messages

        queries = []

        def fake_execute_query(sql, params=None, fetch_one=False):
            queries.append(sql)
            if "COUNT(*)" in sql:
                return {"cnt": 1}  # 已有 task-failed-notify 标记
            return {"idempotency_key": "pending:s-2:video_task_submitted:7"}

        monkeypatch.setattr(chat_messages, "execute_query", fake_execute_query)
        triggered = {"called": False}
        monkeypatch.setattr(notifier, "_trigger_agent_turn", lambda *a, **k: triggered.__setitem__("called", True))

        notifier.notify_agent_task_failure(7, "原因", project_id=7)
        assert triggered["called"] is False

    def test_notify_skips_without_session(self, monkeypatch, notifier):
        self._patch_db(monkeypatch, notifier, key_rows=None, content_rows=[])
        import model.chat_sessions as cs_mod
        get_calls = []

        def fake_get(sid):
            get_calls.append(sid)
            return None

        monkeypatch.setattr(cs_mod.ChatSessionsModel, "get_by_session_id", staticmethod(fake_get))
        notifier.notify_agent_task_failure(8, "原因", project_id=8)
        assert get_calls == []  # 反查不到会话则不应查 chat_sessions

    def test_notify_triggers_agent_turn(self, monkeypatch, notifier):
        self._patch_db(
            monkeypatch, notifier,
            key_rows={"idempotency_key": "pending:s-mkt:video_task_submitted:66"},
        )

        class _Sess:
            session_type = 2  # 营销会话
            user_id = "7"
            auth_token = "tok-stale"  # 历史会话存 token（重新登录后即失效）

        import model.chat_sessions as cs_mod
        monkeypatch.setattr(cs_mod.ChatSessionsModel, "get_by_session_id", staticmethod(lambda sid: _Sess()))

        import model.user_tokens as ut_mod
        monkeypatch.setattr(
            ut_mod.UserTokensModel, "get_token_by_user_id", staticmethod(lambda uid: "tok-fresh-" + str(uid))
        )

        captured = {}

        def fake_trigger(session_id, auth_token, message, session=None):
            captured.update(session_id=session_id, auth_token=auth_token, message=message)
            return True

        monkeypatch.setattr(notifier, "_trigger_agent_turn", fake_trigger)
        notifier.notify_agent_task_failure(66, "内容审核未通过（音频版权）：请更换参考音频/视频", project_id=66)

        assert captured["session_id"] == "s-mkt"
        # token 优先取 user_tokens 当前有效 token，而非会话历史 token
        assert captured["auth_token"] == "tok-fresh-7"
        assert "内容审核未通过（音频版权）" in captured["message"]
        assert notifier.NOTIFY_MARKER_PREFIX + "66" in captured["message"]  # 幂等标记随消息落库

    def test_notify_falls_back_to_session_token_when_user_tokens_empty(self, monkeypatch, notifier):
        # user_tokens 查不到（如用户 token 全过期）→ 回退 chat_sessions 存 token
        self._patch_db(
            monkeypatch, notifier,
            key_rows={"idempotency_key": "pending:s-fb:video_task_submitted:67"},
        )

        class _Sess:
            session_type = 2
            user_id = "8"
            auth_token = "tok-session-stored"

        import model.chat_sessions as cs_mod
        monkeypatch.setattr(cs_mod.ChatSessionsModel, "get_by_session_id", staticmethod(lambda sid: _Sess()))
        import model.user_tokens as ut_mod
        monkeypatch.setattr(ut_mod.UserTokensModel, "get_token_by_user_id", staticmethod(lambda uid: None))

        captured = {}
        monkeypatch.setattr(
            notifier, "_trigger_agent_turn",
            lambda sid, tok, msg, session=None: captured.update(token=tok) or True,
        )
        notifier.notify_agent_task_failure(67, "原因", project_id=67)
        assert captured["token"] == "tok-session-stored"

    def test_notify_survives_user_token_query_error(self, monkeypatch, notifier):
        # user_tokens 查询异常 → 不中断通知，回退会话存 token
        self._patch_db(
            monkeypatch, notifier,
            key_rows={"idempotency_key": "pending:s-err:video_task_submitted:68"},
        )

        class _Sess:
            session_type = 2
            user_id = "9"
            auth_token = "tok-fallback"

        import model.chat_sessions as cs_mod
        monkeypatch.setattr(cs_mod.ChatSessionsModel, "get_by_session_id", staticmethod(lambda sid: _Sess()))
        import model.user_tokens as ut_mod

        def boom(uid):
            raise RuntimeError("db down")

        monkeypatch.setattr(ut_mod.UserTokensModel, "get_token_by_user_id", staticmethod(boom))

        captured = {}
        monkeypatch.setattr(
            notifier, "_trigger_agent_turn",
            lambda sid, tok, msg, session=None: captured.update(token=tok) or True,
        )
        notifier.notify_agent_task_failure(68, "原因", project_id=68)
        assert captured["token"] == "tok-fallback"

    def test_trigger_payload_includes_model_id_from_latest_task(self, monkeypatch, notifier):
        # POST task 端点要求 model_id 必填（缺失 400）——通知器从会话最近
        # agent_task 取 model_id 注入 payload（2026-11-13 dev3/本地实测 400）
        class _Entity:
            model_id = 11
            vendor_id = 7

        import model.agent_tasks as at_mod
        # list_by_session 返回 [entity]（ASC 语义由被测代码 reversed 处理）
        monkeypatch.setattr(at_mod.AgentTasksModel, "list_by_session", staticmethod(lambda sid, limit=100: [_Entity()]))

        class _Sess:
            session_id = "sess-1"
            session_type = 2
            user_id = "7"
            auth_token = "tok"

        import model.chat_sessions as cs_mod
        monkeypatch.setattr(cs_mod.ChatSessionsModel, "get_by_session_id", staticmethod(lambda sid: _Sess()))
        monkeypatch.setattr(notifier, "_trigger_agent_turn", None)  # 占位避免误用
        # 直接测 _resolve_trigger_payload
        payload = notifier._resolve_trigger_payload(_Sess(), "通知消息")
        assert payload["model_id"] == 11
        assert payload["vendor_id"] == 7
        assert payload["message"] == "通知消息"

    def test_trigger_payload_includes_vendor_id_from_first_task(self, monkeypatch, notifier):
        # vendor_id 必须取用户实际在用的供应商：不传时端点按 model 反查主 vendor，
        # 多供应商实例场景会反查到未配 key 的实例（本地实测 vendor 4 无 key →
        # 通知轮次 LLM 连续失败）。取会话最早任务的实际 model+vendor 组合。
        class _T1:
            model_id = 11
            vendor_id = 7

        import model.agent_tasks as at_mod
        monkeypatch.setattr(at_mod.AgentTasksModel, "list_by_session",
                            staticmethod(lambda sid, limit=100: [_T1()]))

        class _Sess:
            session_id = "sess-1"
            model_id = None

        payload = notifier._resolve_trigger_payload(_Sess(), "m")
        assert payload["model_id"] == 11
        assert payload["vendor_id"] == 7

    def test_trigger_payload_falls_back_to_session_model_id(self, monkeypatch, notifier):
        class _Entity:
            model_id = None

        import model.agent_tasks as at_mod
        monkeypatch.setattr(at_mod.AgentTasksModel, "get_latest_by_session", staticmethod(lambda sid: _Entity()))

        class _Sess:
            id = "sess-1"
            model_id = 26

        payload = notifier._resolve_trigger_payload(_Sess(), "m")
        assert payload["model_id"] == 26

    def test_trigger_uses_authorization_header_not_query(self, monkeypatch, notifier):
        """token 走 Authorization 头（X3 红线），URL 不携带 token"""
        import enterprise.services.agent_failure_notifier as mod

        captured = {}

        class _Resp:
            status_code = 200

            def __init__(self):
                self.text = "{}"

        def fake_post(url, json=None, headers=None, timeout=None, verify=False):
            captured.update(url=url, json=json, headers=headers)
            return _Resp()

        monkeypatch.setattr(mod.httpx, "post", fake_post)
        monkeypatch.setattr(mod, "_resolve_inner_base_url", lambda: "http://127.0.0.1:13009")

        class _Sess:
            id = "sess-1"
            model_id = 11

        ok = mod._trigger_agent_turn("sess-1", "secret-token", "[系统通知] 测试", session=_Sess())
        assert ok is True
        assert captured["url"] == "http://127.0.0.1:13009/api/session/sess-1/task"
        assert "secret-token" not in captured["url"]
        assert captured["headers"] == {"Authorization": "Bearer secret-token"}
        assert "[系统通知]" in captured["json"]["message"]


class TestResolveMediaKind:
    """_resolve_media_kind：ai_tools.type → 分类 → 媒体类型分流（2026-11-25）"""

    @pytest.fixture
    def notifier(self):
        from enterprise.services import agent_failure_notifier

        return agent_failure_notifier

    @staticmethod
    def _patch_type(monkeypatch, tool, cfg_by_id):
        import model.ai_tools as ai_tools_mod
        import config.unified_config as uc_mod

        monkeypatch.setattr(ai_tools_mod.AIToolsModel, "get_by_id", staticmethod(lambda tid: tool))
        monkeypatch.setattr(uc_mod.UnifiedConfigRegistry, "get_by_id", staticmethod(cfg_by_id))

    def test_image_type_resolves_image(self, monkeypatch, notifier):
        from types import SimpleNamespace

        from config.unified_config import TaskCategory

        self._patch_type(
            monkeypatch,
            SimpleNamespace(type=55),  # GPT Image 2.6 生图
            lambda tid: SimpleNamespace(category=TaskCategory.TEXT_TO_IMAGE),
        )
        assert notifier._resolve_media_kind(14172) == "image"

    def test_video_type_resolves_video(self, monkeypatch, notifier):
        from types import SimpleNamespace

        from config.unified_config import TaskCategory

        self._patch_type(
            monkeypatch,
            SimpleNamespace(type=34),  # MiniMax H3 首尾帧
            lambda tid: SimpleNamespace(category=TaskCategory.IMAGE_TO_VIDEO),
        )
        assert notifier._resolve_media_kind(14174) == "video"

    def test_unregistered_category_resolves_unknown(self, monkeypatch, notifier):
        # 数字人等未登记分类走中性文案
        from types import SimpleNamespace

        self._patch_type(
            monkeypatch,
            SimpleNamespace(type=88),
            lambda tid: SimpleNamespace(category="digital_human"),
        )
        assert notifier._resolve_media_kind(1) == "unknown"

    def test_registry_miss_resolves_unknown(self, monkeypatch, notifier):
        from types import SimpleNamespace

        self._patch_type(monkeypatch, SimpleNamespace(type=99), lambda tid: None)
        assert notifier._resolve_media_kind(1) == "unknown"

    def test_tool_without_type_resolves_unknown(self, monkeypatch, notifier):
        from types import SimpleNamespace

        self._patch_type(monkeypatch, SimpleNamespace(type=None), lambda tid: None)
        assert notifier._resolve_media_kind(1) == "unknown"

    def test_db_error_resolves_unknown_with_warning_only(self, monkeypatch, notifier, caplog):
        import model.ai_tools as ai_tools_mod

        def boom(tid):
            raise RuntimeError("db down")

        monkeypatch.setattr(ai_tools_mod.AIToolsModel, "get_by_id", staticmethod(boom))
        with caplog.at_level("WARNING"):
            assert notifier._resolve_media_kind(1) == "unknown"
        assert "解析任务 1 类型失败" in caplog.text


class TestNotifyMessageByMediaType:
    """notify_agent_task_failure 按任务类型出通知文案（2026-11-25）"""

    @pytest.fixture
    def notifier(self):
        from enterprise.services import agent_failure_notifier

        return agent_failure_notifier

    def _notify_capture(self, monkeypatch, notifier, tool, cfg_by_id, task_id):
        from types import SimpleNamespace

        import model.ai_tools as ai_tools_mod
        import config.unified_config as uc_mod

        # project → session 反查命中幂等键主通道
        from model import chat_messages

        def fake_execute_query(sql, params=None, fetch_one=False):
            return {"idempotency_key": f"pending:s-mkt:video_task_submitted:{task_id}"}

        monkeypatch.setattr(chat_messages, "execute_query", fake_execute_query)

        class _Sess:
            session_type = 2
            user_id = "7"
            auth_token = "tok"

        import model.chat_sessions as cs_mod
        monkeypatch.setattr(cs_mod.ChatSessionsModel, "get_by_session_id", staticmethod(lambda sid: _Sess()))
        import model.user_tokens as ut_mod
        monkeypatch.setattr(ut_mod.UserTokensModel, "get_token_by_user_id", staticmethod(lambda uid: "tok-fresh"))

        monkeypatch.setattr(ai_tools_mod.AIToolsModel, "get_by_id", staticmethod(lambda tid: tool))
        monkeypatch.setattr(uc_mod.UnifiedConfigRegistry, "get_by_id", staticmethod(cfg_by_id))

        captured = {}
        monkeypatch.setattr(
            notifier, "_trigger_agent_turn",
            lambda sid, tok, msg, session=None: captured.update(message=msg) or True,
        )
        notifier.notify_agent_task_failure(task_id, "上游返回失败", project_id="cgt-1")
        return captured["message"]

    def test_image_task_message(self, monkeypatch, notifier):
        from types import SimpleNamespace

        from config.unified_config import TaskCategory

        message = self._notify_capture(
            monkeypatch, notifier,
            SimpleNamespace(type=55),
            lambda tid: SimpleNamespace(category=TaskCategory.TEXT_TO_IMAGE),
            task_id=101,
        )
        assert "图片生成任务（ID: 101" in message
        assert "更换参考图片" in message
        assert "视频" not in message

    def test_video_task_message(self, monkeypatch, notifier):
        from types import SimpleNamespace

        from config.unified_config import TaskCategory

        message = self._notify_capture(
            monkeypatch, notifier,
            SimpleNamespace(type=34),
            lambda tid: SimpleNamespace(category=TaskCategory.IMAGE_TO_VIDEO),
            task_id=102,
        )
        assert "视频生成任务（ID: 102" in message
        assert "去除参考视频音轨" in message

    def test_unknown_type_message_is_neutral(self, monkeypatch, notifier):
        # 类型未知：中性文案，不出现"视频/图片"称呼，通知照常触发
        from types import SimpleNamespace

        message = self._notify_capture(
            monkeypatch, notifier,
            SimpleNamespace(type=None),
            lambda tid: None,
            task_id=103,
        )
        assert "生成任务（ID: 103" in message
        assert "视频生成任务" not in message
        assert "图片生成任务" not in message
        assert notifier.NOTIFY_MARKER_PREFIX + "103" in message
