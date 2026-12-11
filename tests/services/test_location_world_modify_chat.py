"""场景 3D 空间「按修改意见改写」服务测试（location_3d_space_design.md §4.7）。

守护点：消息组装（现有世界代码 + 意见 + 校验反馈）、LLM 输出的确定性清洗
（围栏剥离 / 语句白名单 / 危险调用拒绝 / 锚点逐字沿用 / 硬校验）、无改动时
原样返回、以及校验失败带反馈重试。
"""
import asyncio
from types import SimpleNamespace

import pytest

from config.constant import (
    LOCATION_WORLD_MODIFY_MAX_MESSAGE_CHARS,
    LOCATION_WORLD_MODIFY_MAX_WORLD_CHARS,
)
from services import location_world_modify_chat as modify_chat
from services.location_world_modify_chat import (
    build_world_modify_messages,
    modify_location_world,
    sanitize_world_code,
)

ORIGINAL = (
    "startScene('保安更衣室');\n"
    "makeStage('地面', 4.2, 6, 0, 0, {h: 0.06});\n"
    "makeProp('台灯', 1, 2, {id: 'fixture_1', shape: 'box'});\n"
    "setAnchor('default', 0, 1.6, -2.6, 0, 1.3, 2.5, 45);\n"
    "setAnchor('opposite', 0.2, 1.6, 2.4, 0, 1.3, -2.5, 45);"
)


class _FakeClient:
    """记录每次调用并按预设回复序列返回。"""

    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = []

    def call_api(self, **kwargs):
        self.calls.append(kwargs)
        reply = self._replies.pop(0) if self._replies else ""
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=reply))])


def _patch_client(monkeypatch, replies):
    client = _FakeClient(replies)
    monkeypatch.setattr(modify_chat, "get_llm_client", lambda *a, **k: client)
    return client


def test_messages_carry_world_code_instruction_and_feedback():
    messages = build_world_modify_messages("把床移到窗边", ORIGINAL, feedback="输出缺少 startScene(...)")
    assert len(messages) == 1 and messages[0]["role"] == "user"
    content = messages[0]["content"]
    assert ORIGINAL in content
    assert "修改意见：把床移到窗边" in content
    assert "输出缺少 startScene(...)" in content


def test_message_is_truncated_to_constant():
    content = build_world_modify_messages("意" * (LOCATION_WORLD_MODIFY_MAX_MESSAGE_CHARS + 50), ORIGINAL)[0]["content"]
    assert "意" * LOCATION_WORLD_MODIFY_MAX_MESSAGE_CHARS in content
    assert "意" * (LOCATION_WORLD_MODIFY_MAX_MESSAGE_CHARS + 1) not in content


def test_sanitize_strips_fence_and_drops_narrative_calls():
    reply = (
        "```js\n"
        "startScene('保安更衣室');\n"
        "makeStage('地面', 4.2, 6, 0, 0, {h: 0.06});\n"
        "makeProp('沙发', -1.2, -1, {id: 'fixture_2'});\n"
        "makeActor('张三', 0, 0);\n"
        "moveProp('台灯', 2, 2);\n"
        "setCamera(0, 1.6, 3, 0, 1.2, 0, 50);\n"
        "setAnchor('default', 9, 9, 9, 0, 0, 0, 45);\n"
        "```"
    )
    code, warnings, error = sanitize_world_code(reply, ORIGINAL)
    assert error is None
    assert "```" not in code
    assert "makeProp('沙发'" in code
    # 叙事态与机位不进世界；模型写的锚点一律丢弃，换回原世界的
    assert "makeActor" not in code and "moveProp" not in code and "setCamera" not in code
    assert "setAnchor('default', 0.000, 1.600, -2.600" in code
    assert "setAnchor('opposite', 0.200, 1.600, 2.400" in code
    dropped = [w for w in warnings if w["code"] == "location_world_modify_dropped"]
    assert dropped and "makeActor" in dropped[0]["message"]
    # setAnchor 被系统替换，不算「丢弃的非布景语句」
    assert "setAnchor" not in dropped[0]["message"]


def test_sanitize_keeps_prop_hold_out_of_world():
    code, _warnings, error = sanitize_world_code(
        "startScene('x');\nmakeProp('水杯', 0, 0, {hold: '张三'});", ORIGINAL)
    assert error == "输出没有任何 makeStage/makeProp 布景"
    code, _warnings, error = sanitize_world_code(
        "startScene('x');\nmakeStage('地面', 4, 4, 0, 0);\nmakeProp('水杯', 0, 0, {hold: '张三'});",
        ORIGINAL)
    assert error is None and "水杯" not in code


def test_sanitize_rejects_dangerous_calls_but_not_names():
    assert sanitize_world_code(
        "startScene('x');\nmakeStage('地面', 4, 4, 0, 0);\nfetch('/api/x');", ORIGINAL)[2] \
        == "输出包含不允许的调用 fetch"
    assert sanitize_world_code(
        "startScene('x');\nmakeStage('地面', 4, 4, 0, 0);\nwindow.location = '/x';", ORIGINAL)[2] \
        == "输出包含不允许的调用 window"
    # 名字/注释里的同名词不误杀
    code, _warnings, error = sanitize_world_code(
        "startScene('x');\n// 窗户 window 旁边\nmakeProp('window', 1, 1, {shape: 'box'});", ORIGINAL)
    assert error is None and "makeProp('window'" in code


def test_sanitize_hard_validations():
    assert sanitize_world_code("", ORIGINAL)[2] == "模型没有返回世界代码"
    assert sanitize_world_code("makeStage('地面', 4, 4, 0, 0);", ORIGINAL)[2] == "输出缺少 startScene(...)"
    assert sanitize_world_code("startScene('x');\n// 只有注释", ORIGINAL)[2] \
        == "输出没有任何 makeStage/makeProp 布景"
    long_reply = "startScene('x');\nmakeStage('地面', 4, 4, 0, 0);\n" + "// 填充\n" * 5000
    assert "过长" in (sanitize_world_code(long_reply, ORIGINAL)[2] or "")
    assert len(long_reply) > LOCATION_WORLD_MODIFY_MAX_WORLD_CHARS


def test_sanitize_returns_original_verbatim_when_nothing_changed():
    for reply in (ORIGINAL, f"```js\n{ORIGINAL}\n```"):
        code, warnings, error = sanitize_world_code(reply, ORIGINAL)
        assert error is None and code == ORIGINAL and warnings == []


def test_modify_world_success(monkeypatch):
    client = _patch_client(monkeypatch, [
        "startScene('保安更衣室');\nmakeStage('地面', 4.2, 6, 0, 0, {h: 0.06});\n"
        "makeStage('沙发', 2, 1, 1, 1, {h: 0.5});"
    ])
    result = asyncio.run(modify_location_world("加一张沙发", ORIGINAL, model="m", vendor_id=4, model_id=5))
    assert result["success"] is True
    assert "makeStage('沙发'" in result["world_code"]
    assert result["attempts"] == 1 and result["model"] == "m"
    # 锚点逐字沿用原世界
    assert "setAnchor('default', 0.000, 1.600, -2.600" in result["world_code"]
    assert client.calls[0]["model"] == "m" and client.calls[0]["vendor_id"] == 4


def test_modify_world_retries_with_feedback_then_fails(monkeypatch):
    client = _patch_client(monkeypatch, ["makeStage('地面', 4, 4, 0, 0);", "还是不对"])
    result = asyncio.run(modify_location_world("加一张沙发", ORIGINAL, model="m"))
    assert result["success"] is False
    assert "未通过校验" in result["error"] and result["attempts"] == 2
    # 第二次调用带上了校验错误反馈
    assert "上一版输出未通过校验" in client.calls[1]["messages"][0]["content"]


def test_modify_world_retries_then_succeeds(monkeypatch):
    _patch_client(monkeypatch, [
        "makeStage('地面', 4, 4, 0, 0);",
        "startScene('x');\nmakeStage('地面', 4, 4, 0, 0);",
    ])
    result = asyncio.run(modify_location_world("加一张沙发", ORIGINAL, model="m"))
    assert result["success"] is True and result["attempts"] == 2


def test_modify_world_llm_failure_is_reported(monkeypatch):
    _patch_client(monkeypatch, [RuntimeError("gateway down")])
    result = asyncio.run(modify_location_world("加一张沙发", ORIGINAL, model="m"))
    assert result["success"] is False and "模型调用失败" in result["error"]


@pytest.mark.parametrize("message,world_code,model,expected", [
    ("   ", ORIGINAL, "m", "修改意见不能为空"),
    ("加沙发", "", "m", "还没有 3D 空间"),
    ("加沙发", ORIGINAL, "", "未找到可用的对话模型"),
])
def test_modify_world_input_guards(message, world_code, model, expected):
    result = asyncio.run(modify_location_world(message, world_code, model=model))
    assert result["success"] is False and expected in result["error"]
    assert result["attempts"] == 0
