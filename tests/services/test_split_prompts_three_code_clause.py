"""拆分侧 3D 条款口径与 JSON 示例 three_scene_code 注入（2026-12-22 缺码修复）。

真机背景：2026-12-17~19 线上 8 起缺码现场，8/8 的 json_example_mentions_three_code
为 false，且注入的条款自称「3D 生成任务产物约定」并引用拆分根本不要求的
spatial_prompt——模型据此判定该字段不属于本次拆分输出，整段/整镜省略。
"""
from llm.script_parser import JSON_FORMAT_EXAMPLE
from services.storyboard_spatial.split_prompts import (
    SPLIT_THREE_SCENE_CODE_REQUIREMENTS,
    THREE_SCENE_CODE_REQUIREMENTS,
    _inject_three_code_example,
)


def test_split_clause_drops_generation_task_wording():
    """拆分口径不再自称「3D 生成任务产物约定」，并明确每镜必须输出。"""
    assert "3D 生成任务产物约定" not in SPLIT_THREE_SCENE_CODE_REQUIREMENTS
    assert "每镜必须输出 three_scene_code" in SPLIT_THREE_SCENE_CODE_REQUIREMENTS
    assert "本次剧本拆分必须为**每一个分镜**输出" in SPLIT_THREE_SCENE_CODE_REQUIREMENTS


def test_split_clause_has_no_spatial_prompt_reference():
    """默认配置下拆分不要求 spatial_prompt，条款不得引用它。"""
    assert "spatial_prompt" not in SPLIT_THREE_SCENE_CODE_REQUIREMENTS
    # 3D 生成任务真源不受影响
    assert "spatial_prompt" in THREE_SCENE_CODE_REQUIREMENTS


def test_split_clause_keeps_technical_rules():
    """派生只换口径，不丢技术条款（锚点全部命中即整段保留）。"""
    for helper in ("startScene", "makeStage", "makeActor", "makeProp", "setCamera", "loadEnv"):
        assert helper in SPLIT_THREE_SCENE_CODE_REQUIREMENTS
    assert len(SPLIT_THREE_SCENE_CODE_REQUIREMENTS) > len(THREE_SCENE_CODE_REQUIREMENTS) * 0.9


def test_example_injection_adds_field_to_both_shots():
    injected = _inject_three_code_example(JSON_FORMAT_EXAMPLE)
    assert injected.count('"three_scene_code":') == 2
    assert "startScene(" in injected
    assert "setCamera(" in injected
    # 非 3D 调用不注入：原示例不含该字段
    assert '"three_scene_code"' not in JSON_FORMAT_EXAMPLE
