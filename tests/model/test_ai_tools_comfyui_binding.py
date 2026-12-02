"""提交成功 CAS 允许同时持久化 project_id 与 ComfyUI 实例绑定。"""
import json
from unittest.mock import patch

from model.ai_tools import AIToolsModel


@patch("model.ai_tools.execute_update", return_value=1)
def test_transition_status_persists_project_and_extra_config_in_one_update(execute):
    binding = json.dumps({
        "image_mode": "multi_reference",
        "comfyui_instance": {"provider": "xiangongyun", "instance_id": "b"},
    }, ensure_ascii=False)
    AIToolsModel.transition_status(
        7, [1], 1, project_id="prompt-1", extra_config=binding,
    )
    sql = execute.call_args.args[0]
    params = execute.call_args.args[1]
    assert "project_id = %s" in sql
    assert "extra_config = %s" in sql
    assert params == (1, "prompt-1", binding, 7, 1)


@patch("model.ai_tools.execute_query", return_value={"total": 2})
def test_active_instance_count_uses_persistent_binding_and_legacy_implementation(execute):
    count = AIToolsModel.count_active_comfyui_instance_tasks(
        "xiangongyun", "instance-a", legacy_implementation_id=128,
    )
    assert count == 2
    sql = execute.call_args.args[0]
    params = execute.call_args.args[1]
    assert "$.comfyui_instance.provider" in sql
    assert "$.comfyui_instance.instance_id" in sql
    assert "implementation = %s" in sql
    assert params[-3:] == ("xiangongyun", "instance-a", 128)
