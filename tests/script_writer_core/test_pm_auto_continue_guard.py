# -*- coding: utf-8 -*-
"""「继续」按钮自动触发轮次的 PM 委托拦截测试（2026-11-25）。

覆盖：
- 自动触发轮次（task.user_message 含 AUTO_CONTINUE_DIRECTIVE）下，用户通过
  ask_user 明确回答前，PM 不得执行 call_agent 与任何计费生成工具
- ask_user 非空回答解除限制；超时（user_input 为空）不解除
- 普通轮次（手打"继续"）不受影响
- 拦截是策略行为，不计入 consecutive_failures / total_failures
- 前后端 AUTO_CONTINUE_DIRECTIVE 字符串逐字一致
"""
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from config.constant import AUTO_CONTINUE_DIRECTIVE
from script_writer_core.agents.pm_agent import PMAgent
from script_writer_core.agents.task_manager import AgentTask


def _create_pm_agent(task_manager):
    file_manager = MagicMock()
    file_manager.get_context_for_ai.return_value = ""
    return PMAgent(
        model="test-model",
        allowed_tools=["call_agent", "ask_user", "load_sop"],
        task_manager=task_manager,
        file_manager=file_manager,
        tool_executor=MagicMock(),
        agents_config={
            "pm_agent": {"skills": []},
            "expert_agents": {
                "marketing-video": {
                    "skills": [],
                    "allowed_tools": [],
                    "model": "test-model",
                },
            },
        },
        user_id="1",
        world_id="1",
        auth_token="token",
        base_prompt="test prompt",
        skip_env_context=True,
    )


def _make_task(user_message: str) -> AgentTask:
    return AgentTask(
        task_id="task-1",
        session_id="session-1",
        user_message=user_message,
        user_id="1",
        world_id="1",
        auth_token="token",
        vendor_id=1,
        model_id=1,
    )


def _pm_and_task(user_message: str):
    task_manager = MagicMock()
    agent = _create_pm_agent(task_manager)
    task = _make_task(user_message)
    agent._init_auto_turn_state(task)
    return agent, task


def _call_marketing_video(agent, task):
    return agent._execute_tool(
        "call_agent",
        {"AgentName": "marketing-video", "task_description": "x"},
        task,
        {},
    )


def test_auto_turn_blocks_call_agent_before_user_answer():
    agent, task = _pm_and_task("继续" + AUTO_CONTINUE_DIRECTIVE)
    with patch("script_writer_core.agents.pm_agent.ExpertAgent") as expert_cls:
        result = _call_marketing_video(agent, task)
    assert result["success"] is False
    assert "ask_user" in result["error"]
    expert_cls.assert_not_called()


def test_auto_turn_allows_call_agent_after_explicit_user_answer():
    agent, task = _pm_and_task("继续" + AUTO_CONTINUE_DIRECTIVE)
    agent._explicit_user_answer_in_turn = True
    with patch("script_writer_core.agents.pm_agent.ExpertAgent") as expert_cls:
        expert = expert_cls.return_value
        expert.execute_task.return_value = {"success": True, "result": "ok", "project_ids": []}
        result = _call_marketing_video(agent, task)
    assert result["success"] is True
    expert_cls.assert_called_once()


def test_normal_turn_call_agent_not_blocked():
    # 手打"继续"（不含指令后缀）是真实用户指令，不受影响
    agent, task = _pm_and_task("继续")
    assert agent._auto_triggered_turn is False
    with patch("script_writer_core.agents.pm_agent.ExpertAgent") as expert_cls:
        expert = expert_cls.return_value
        expert.execute_task.return_value = {"success": True, "result": "ok", "project_ids": []}
        result = _call_marketing_video(agent, task)
    assert result["success"] is True


def test_auto_turn_does_not_block_ask_user_and_load_sop():
    agent, _task = _pm_and_task("继续" + AUTO_CONTINUE_DIRECTIVE)
    assert agent._block_auto_triggered_generation("ask_user") is None
    assert agent._block_auto_triggered_generation("load_sop") is None

    # load_sop 走正常执行路径（sop_loader 未初始化返回其自身错误，而非拦截文案）
    result = agent._execute_tool("load_sop", {"sop_name": "x"}, _make_task("m"), {})
    assert result == {"error": "SOP 加载器未初始化"}


def test_auto_turn_blocks_billable_generation_tool():
    agent, task = _pm_and_task("继续" + AUTO_CONTINUE_DIRECTIVE)
    # PM 默认 allowed_tools 不含生成工具；这里显式加入以验证拦截层本身
    agent.allowed_tools.append("generate_text_to_video")
    result = agent._execute_tool(
        "generate_text_to_video", {"prompt": "x"}, task, {}
    )
    assert result["success"] is False
    assert "ask_user" in result["error"]
    agent.tool_executor.execute_tool.assert_not_called()


def test_block_does_not_count_towards_failure_counters():
    agent, task = _pm_and_task("继续" + AUTO_CONTINUE_DIRECTIVE)
    _call_marketing_video(agent, task)
    assert agent.consecutive_failures == 0
    assert agent.total_failures == 0


def _make_ask_user_message(arguments):
    tool_call = MagicMock()
    tool_call.id = "call-1"
    tool_call.function.name = "ask_user"
    tool_call.function.arguments = arguments
    message = MagicMock()
    message.tool_calls = [tool_call]
    return message


def test_handle_tool_calls_user_answer_sets_explicit_flag():
    agent, _task = _pm_and_task("继续" + AUTO_CONTINUE_DIRECTIVE)
    result = {
        "user_input": "生成视频",
        "_verification_meta": {"verification_id": "v-1", "question": "下一步做什么？", "options": []},
    }
    with patch.object(agent, "_execute_tool", return_value=result), \
         patch.object(agent, "add_to_history"):
        agent._handle_tool_calls(_make_ask_user_message({}), _make_task("m"), {})
    assert agent._explicit_user_answer_in_turn is True


def test_handle_tool_calls_timeout_keeps_guard():
    # ask_user 超时返回 user_input 为空（无 _verification_meta），限制保持
    agent, _task = _pm_and_task("继续" + AUTO_CONTINUE_DIRECTIVE)
    result = {"error": "验证超时", "user_input": None}
    with patch.object(agent, "_execute_tool", return_value=result), \
         patch.object(agent, "add_to_history"):
        agent._handle_tool_calls(_make_ask_user_message({}), _make_task("m"), {})
    assert agent._explicit_user_answer_in_turn is False


def test_frontend_backend_directive_identical():
    # 前端 sendContinue 拼接的文字必须与后端 AUTO_CONTINUE_DIRECTIVE 逐字一致，
    # 漂移会导致 PM 识别不到自动触发轮次，拦截失效（事故会话 ffefba7a）
    js_path = Path(__file__).resolve().parents[2] / "web" / "js" / "marketing_agent.js"
    js_source = js_path.read_text(encoding="utf-8")
    assert AUTO_CONTINUE_DIRECTIVE in js_source
