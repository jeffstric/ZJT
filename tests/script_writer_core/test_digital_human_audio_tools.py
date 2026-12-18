from unittest.mock import patch

from config.unified_config import AsyncTaskImplementationId
from script_writer_core.agents.tool_executor import ToolExecutor
from script_writer_core.mcp_tool import MCP_TOOLS


def test_digital_human_expert_tools_are_visible_to_llm():
    executor = ToolExecutor(file_manager=None)

    definitions = executor.get_tool_definitions([
        "generate_digital_human",
        "generate_reference_audio",
        "check_reference_audio_status",
        "get_user_computing_power",
    ])
    names = {tool["function"]["name"] for tool in definitions}

    assert "generate_digital_human" in names
    assert "generate_reference_audio" in names
    assert "check_reference_audio_status" in names
    assert "get_user_computing_power" in names


def test_digital_human_config_does_not_allow_character_audio_tool():
    import json
    from pathlib import Path

    config = json.loads(Path("script_writer_core/config/agents_config.json").read_text(encoding="utf-8"))
    allowed_tools = config["expert_agents"]["digital-human-creator"]["allowed_tools"]

    assert "generate_character_reference_audio" not in allowed_tools
    assert "generate_reference_audio" in allowed_tools
    assert "check_reference_audio_status" in allowed_tools


def _dynamic_config(values):
    """按配置键返回预设值的动态配置桩（通道开关与 RunningHub Key 都走 utils.reference_audio_util）。"""
    import utils.reference_audio_util as reference_audio_util

    def fake_get(*keys, default=None):
        return values.get(".".join(keys), default)

    return patch.object(reference_audio_util, "get_dynamic_config_value", fake_get)


def test_generate_reference_audio_schedules_audio_without_character_lookup():
    from script_writer_core import mcp_tool

    with _dynamic_config({
        "tts.reference_audio_provider": "runninghub",
        "runninghub.api_key": "runninghub-key",
    }), patch(
        "model.AsyncTasksModel.create_and_schedule",
        return_value=123,
    ) as create_and_schedule, patch.object(
        mcp_tool, "get_file_manager"
    ) as get_file_manager:
        result = mcp_tool.generate_reference_audio(
            user_id="7",
            world_id="marketing",
            auth_token="token",
            text="hello world",
            style_prompt="natural calm voice",
        )

    assert result["success"] is True
    assert result["task_id"] == 123
    get_file_manager.assert_not_called()
    assert create_and_schedule.call_args.kwargs["implementation"] == (
        AsyncTaskImplementationId.RUNNINGHUB_AUDIO)
    params = create_and_schedule.call_args.kwargs["params"]
    assert params["text"] == "hello world"
    assert params["style_prompt"] == "natural calm voice"
    assert "character_name" not in params


def test_generate_reference_audio_defaults_to_voxcpm_without_any_config():
    """缺省（无任何配置）走 VoxCPM2：地址与 Key 都有内置默认值，不需要 RunningHub Key。"""
    from script_writer_core import mcp_tool

    with _dynamic_config({}), patch(
        "model.AsyncTasksModel.create_and_schedule", return_value=456,
    ) as create_and_schedule:
        result = mcp_tool.generate_reference_audio(
            user_id="7", world_id="marketing", auth_token="token", text="hello",
        )

    assert result["success"] is True
    assert result["task_id"] == 456
    assert create_and_schedule.call_args.kwargs["implementation"] == (
        AsyncTaskImplementationId.VOXCPM_AUDIO)


def test_generate_reference_audio_uses_voxcpm_when_provider_switched():
    """开关显式切到 voxcpm：落 VoxCPM2 实现方，且不再要求 RunningHub Key。"""
    from script_writer_core import mcp_tool

    with _dynamic_config({"tts.reference_audio_provider": "voxcpm"}), patch(
        "model.AsyncTasksModel.create_and_schedule", return_value=321,
    ) as create_and_schedule:
        result = mcp_tool.generate_reference_audio(
            user_id="7", world_id="marketing", auth_token="token", text="hello",
        )

    assert result["success"] is True
    assert result["task_id"] == 321
    assert create_and_schedule.call_args.kwargs["implementation"] == (
        AsyncTaskImplementationId.VOXCPM_AUDIO)


def test_generate_reference_audio_blocks_when_runninghub_key_missing():
    """应急回退到 RunningHub 通道但没配 Key：提交前快速失败，不落任务。"""
    from script_writer_core import mcp_tool

    with _dynamic_config({"tts.reference_audio_provider": "runninghub"}), patch(
        "model.AsyncTasksModel.create_and_schedule",
    ) as create_and_schedule:
        result = mcp_tool.generate_reference_audio(
            user_id="7", world_id="marketing", auth_token="token", text="hello",
        )

    assert result["success"] is False
    assert "runninghub.api_key" in result["error"]
    create_and_schedule.assert_not_called()


def test_generate_reference_audio_is_registered_in_mcp_tools():
    names = {tool["name"] for tool in MCP_TOOLS}

    assert "generate_reference_audio" in names
    assert "generate_digital_human" in names
