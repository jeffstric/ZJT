"""派生空间事实（build_background_facts / background_segment_text）纯几何单测。

storyboard_spatial_prompt_plan.md P3：3D 镜生图/视频 prompt 的空间层 100%
来自本段——「入画大件包围盒中心」「角色身后背景物」「机位身后清单」必须
可由 makeStage/setCamera 确定性复算。
"""
from services.storyboard_spatial.three_composition import (
    build_background_facts,
    background_segment_text,
)
from services.storyboard_spatial.three_framing import parse_three_code


SHOT_CODE = "setCamera(0, 1.6, 4, 0, 1.2, 0, 45);"
WORLD_CODE = (
    "makeStage('地面', 12.0, 12.0, 0, 0, {h: 0.05});\n"
    "makeStage('后墙', 8.0, 0.2, 0, -3.0, {h: 3.0});\n"
    "makeStage('配电柜', 1.0, 1.0, 0, 5.5, {h: 2.0});\n"
)
ASPECT_WIDE = 16 / 9


def _camera(code=SHOT_CODE):
    return (parse_three_code(code) or {}).get("camera")


def _blocks():
    from services.storyboard_spatial.three_code import parse_stage_blocks, normalize_three_scene_code
    return list(parse_stage_blocks(normalize_three_scene_code(WORLD_CODE)) or [])
def test_in_frame_and_behind_camera_lists():
    facts = build_background_facts(_camera(), {}, _blocks(), ASPECT_WIDE)
    assert [item["name"] for item in facts["in_frame_blocks"]] == ["后墙"]
    assert facts["in_frame_blocks"][0]["zone"]
    assert facts["behind_camera"] == ["配电柜"]


def test_actor_backdrop_is_first_block_beyond_actor():
    actors = {"李卫国": (0.0, 0.0)}
    facts = build_background_facts(_camera(), actors, _blocks(), ASPECT_WIDE)
    # 胸口射线打到机位之后的后墙；配电柜在机位身后不挡角色背后
    assert facts["actor_backdrops"] == [{"name": "李卫国", "backdrop": "后墙"}]


def test_actor_backdrop_reports_gap_without_blocks():
    actors = {"李卫国": (0.0, 0.0)}
    facts = build_background_facts(_camera(), actors, [], ASPECT_WIDE)
    assert facts["actor_backdrops"] == [{"name": "李卫国", "backdrop": "布景缺口"}]
    assert facts["in_frame_blocks"] == []
    assert facts["behind_camera"] == []


def test_empty_camera_returns_empty_facts():
    facts = build_background_facts({}, {}, _blocks(), ASPECT_WIDE)
    assert facts == {"in_frame_blocks": [], "actor_backdrops": [], "behind_camera": []}


def test_max_items_truncates_each_list():
    world = WORLD_CODE + (
        "makeStage('机柜A', 1.0, 1.0, -2.0, 5.5, {h: 2.0});\n"
        "makeStage('机柜B', 1.0, 1.0, 2.0, 6.5, {h: 2.0});\n"
    )
    from services.storyboard_spatial.three_code import parse_stage_blocks, normalize_three_scene_code
    blocks = list(parse_stage_blocks(normalize_three_scene_code(world)) or [])
    facts = build_background_facts(_camera(), {}, blocks, ASPECT_WIDE, max_items=1)
    # 机位身后按距离排序截断：最近的一件（配电柜 5.5）保留
    assert facts["behind_camera"] == ["配电柜"]
    assert [item["name"] for item in facts["in_frame_blocks"]] == ["后墙"]
    assert facts["in_frame_blocks"][0]["zone"] == "画面中央"


def test_segment_text_marks_conflict_authority_and_behind_camera():
    facts = build_background_facts(_camera(), {"李卫国": (0.0, 0.0)}, _blocks(), ASPECT_WIDE)
    text = background_segment_text(facts, camera=_camera(), chain_codes=[WORLD_CODE, SHOT_CODE])
    assert text.startswith("【机位朝向与背景】")
    assert "后墙" in text and "李卫国" in text
    assert "配电柜" in text and "不得入画" in text
    assert "画面描述与本段冲突时以本段为准" in text


def test_segment_text_empty_facts_returns_empty_string():
    assert background_segment_text({}) == ""
    assert background_segment_text(None) == ""
    assert background_segment_text({"in_frame_blocks": [], "actor_backdrops": [], "behind_camera": []}) == ""


def test_segment_text_contains_in_frame_zone():
    facts = {"in_frame_blocks": [{"name": "后墙", "zone": "画面中央"}]}
    text = background_segment_text(facts)
    assert "后墙在画面中央" in text
