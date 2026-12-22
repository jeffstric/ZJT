from pathlib import Path

# 迁移注：本文件已归属 enterprise/tests；读取主仓源码断言需绝对定位主仓根。
MAIN_ROOT = Path(__file__).resolve().parents[2]

import math

from llm.script_parser import (
    JSON_FORMAT_EXAMPLE,
    SCRIPT_PARSER_SYSTEM_PROMPT,
    _should_repair_spatial_layout,
    repair_spatial_layout_continuity,
)
from services.storyboard_spatial.split_prompts import (  # noqa: E402
    THREE_SCENE_CODE_REQUIREMENTS,
)


def _register_enterprise_spatial_provider(monkeypatch) -> None:
    """把真实商业 Provider 注入门面并放行许可证 gate（本地无许可证）。"""
    import enterprise.services.license.runtime as license_runtime_module

    monkeypatch.setattr(license_runtime_module, "require_commercial_license", lambda: None)
    from services.storyboard_spatial.commercial_provider import (
        EnterpriseStoryboardSpatialProvider,
    )
    from services.storyboard_spatial import provider as spatial_provider_module

    monkeypatch.setattr(
        spatial_provider_module, "_provider", EnterpriseStoryboardSpatialProvider()
    )



def test_script_parser_prompt_requires_spatial_layout_schema():
    prompt = SCRIPT_PARSER_SYSTEM_PROMPT

    assert "spatial_layout" in prompt
    assert "location_path" not in prompt
    assert "containers" in prompt
    assert "loose_positions" in prompt
    assert "continuity" in prompt
    assert "camera_anchor" in prompt
    assert "camera_position" in prompt
    assert "shooting_direction" in prompt
    assert "screen_composition" in prompt

    example = JSON_FORMAT_EXAMPLE
    assert "seat_source_constraint" in prompt
    assert "真实" in prompt and "场景" in prompt and "道具" in prompt
    assert "透过车窗" in prompt
    assert "车外" in prompt
    assert "一致性自检" in prompt


def test_script_parser_prompt_drops_retired_structured_fields():
    """2026-12-22 退役结构化字段：示例与提示词均不得再要求模型输出。

    presentation / presentation_reason 由 storyboard_scene_type.resolve_scene_
    video_type 规则重算落库；focus_character_ids 无任何生产消费点；
    relative_to_character / orbit_degrees 环位角由 3D 派生（split_prompts
    条款 10），机位由 three_scene_code setCamera 承载；schema_version /
    view_direction 只透传无逻辑消费。
    """
    prompt = SCRIPT_PARSER_SYSTEM_PROMPT
    example = JSON_FORMAT_EXAMPLE
    source = (MAIN_ROOT / "llm" / "script_parser.py").read_text(encoding="utf-8")

    assert "orbit_degrees" not in example
    assert "relative_to_character" not in example
    assert "focus_character_ids" not in example
    assert '"presentation"' not in example
    assert "0°=角色脸正前方" not in source
    assert "±180°=正背面" not in source
    assert "orbit_degrees" not in prompt
    assert "relative_to_character" not in prompt
    assert "focus_character_ids" not in prompt


def test_script_parser_prompt_drops_retired_low_risk_fields():
    """2026-12-22 第二批退役：中低风险字段不再要求模型输出（读侧全部保留）。

    顶层 metadata 计数/时间/类型由服务端重算或自建；script_title 由规划阶段回填、
    total_duration 由 shots 求和；locations[].background_music/level、
    props[].description/category、space_units[].owner_type、shot 级
    time_of_day/weather/environment_sound/background_music、dialogue[].character_name
    无生产消费或可服务端派生；location_path、containers[].props_db_id/
    position_in_location、continuity.unchanged_slots/notes 与 changed_positions 的
    from_slot/to_slot/change_type/reason 只写不读或仅校验（缺失 fail-open）。
    """
    prompt = SCRIPT_PARSER_SYSTEM_PROMPT
    example = JSON_FORMAT_EXAMPLE

    for name in (
        "script_title",
        "total_duration",
        "created_at",
        "default_shot_duration",
        "total_shots",
        "total_characters",
        "total_locations",
        "genre",
        "style",
        "owner_type",
        "time_of_day",
        "weather",
        "background_music",
        "character_name",
        "location_path",
        "position_in_location",
        "unchanged_slots",
        "from_slot",
        "to_slot",
        "change_type",
        "level",
        "category",
    ):
        assert name not in prompt, name
        assert name not in example, name

    # 保留项：顶层 props_db_id、locations[].environment_sound、changed_positions 的角色与容器 id
    assert '"props_db_id"' in example
    assert '"environment_sound"' in example
    assert '"from_container_id": "prop_001"' in example
    assert '"to_container_id": null' in example
    # metadata 容器保留：服务端往里写 total_duration_control / 变体计划 / total_shots
    assert '"metadata": {}' in example


def test_v3_incremental_spatial_context_bypasses_legacy_repair():
    assert _should_repair_spatial_layout(None) is True
    assert _should_repair_spatial_layout({"spatial_state_version": 0}) is True
    assert _should_repair_spatial_layout({"spatial_state_version": 1}) is False


def test_script_parser_prompt_preserves_secondary_characters_in_closeups():
    prompt = SCRIPT_PARSER_SYSTEM_PROMPT

    assert "visibility" in prompt
    assert "framing_role" in prompt
    assert "secondary_continuity" in prompt
    assert "partial" in prompt
    assert "offscreen" in prompt
    assert "逐项核对上一镜头" in prompt
    assert "visible/partial" in prompt
    assert "changed_positions" in prompt
    assert "from_container_id" in prompt
    assert "to_container_id" in prompt
    assert "change_type" not in prompt
    assert "exited_scene" not in prompt
    assert "45" in prompt
    assert "slots[].slot" in prompt


def test_script_parser_prompt_requires_stable_physical_slot_coordinates():
    prompt = SCRIPT_PARSER_SYSTEM_PROMPT

    assert "slot_id" in prompt
    assert "physical_position" in prompt
    assert "position_basis" in prompt
    assert "screen_axis_mapping" in prompt
    assert "容器自身坐标" in prompt
    assert "screen_position 只是当前镜头投影" in prompt
    assert "不要把画面左/右反推成换座" in prompt


def test_script_parser_prompt_requires_episode_level_multi_space_registry():
    prompt = SCRIPT_PARSER_SYSTEM_PROMPT

    assert "spatial_world" in prompt
    assert "space_units" in prompt
    assert "space_unit_refs" in prompt
    assert "camera_pose" in prompt
    assert "anchor_id" in prompt
    assert "整集级空间注册表" in prompt
    assert "全局不是一个坐标系" in prompt
    assert "不能在 shot 内临时创造坐标系" in prompt


def test_three_scene_prompt_keeps_looked_at_prop_in_front_of_facing():
    text = THREE_SCENE_CODE_REQUIREMENTS
    assert "脸朝向的前方" in text
    assert "屁股后面" in text
    assert "sin(facing°)" in text
    assert "预览不会把身后的道具搬到面前" in text
    assert "makeActor('哈利·波特', -1.2, -0.6, {facing: 0, pose: 0.62})" in text
    assert "makeProp('被踩瘪的南瓜灯', -1.32, -0.2," in text
    assert "makeProp('被踩瘪的南瓜灯', -1.05, 0.2," not in text
    facing = 0.0
    forward_x = math.sin(math.radians(facing))
    forward_z = math.cos(math.radians(facing))
    offset_x = -1.32 - (-1.2)
    offset_z = -0.2 - (-0.6)
    ahead = offset_x * forward_x + offset_z * forward_z
    assert 0.25 <= ahead <= 0.55
    # 2026-12-11（D3）：环位档位说明与 orbit 数值条款删除，改一句紧凑口径
    assert "45° 前侧 3/4" not in text
    assert "180° 背位" not in text
    assert "环位从角色的脸量起" not in text
    assert "环位由 facing + setCamera 决定" in text
    assert "setCamera(-1.6, 1.0, 1.6, 0, 0.75, 0, 40)" not in text
    assert "站姿约 1.5" not in text
    assert "蹲姿约 0.9" not in text
    assert "坐姿约 1.0" not in text
    assert "坐姿约 1.1" not in text
    assert "不要套用记过的眼高" in text
    assert "即使机位与上一镜完全相同也要显式写出" not in text
    assert "画面信息不同的两镜不要写成同一个机位" in text


def test_split_multi_dialogue_prompt_allows_spatial_continuity_characters():
    source = (MAIN_ROOT / "llm" / "script_parser.py").read_text(encoding="utf-8")

    assert "focus_character_ids" in source
    assert "secondary_continuity" in source
    assert "非说话角色" in source
    assert "空间连续性" in source
    assert "严禁把非说话角色写成发言主体" in source
    assert "characters_present 只剩 1 个角色" not in source
    assert "唯一在场角色" not in source
    assert "并与 `characters_present` 保持一致" not in source
    assert "SPATIAL_EXIT_KEYWORDS" not in source
    assert "_shot_text_mentions_character_exit" not in source


def test_repair_spatial_layout_carries_missing_previous_character_slot_as_offscreen(monkeypatch):
    _register_enterprise_spatial_provider(monkeypatch)
    parsed = {
        "characters": [
            {"id": "char_001", "name": "奶昔_Milkshake", "character_db_id": 4},
            {"id": "char_002", "name": "奶酪_Cheese", "character_db_id": 5},
        ],
        "shot_groups": [
            {
                "group_id": "grp_001",
                "shots": [
                    {
                        "shot_id": "s001",
                        "characters_present": ["char_001", "char_002"],
                        "spatial_layout": {
                            "containers": [
                                {
                                    "container_type": "prop",
                                    "prop_id": "prop_001",
                                    "name": "泡泡蒸汽车",
                                    "area": "驾驶室",
                                    "slots": [
                                        {
                                            "slot": "驾驶座",
                                            "occupant_type": "character",
                                            "character_id": "char_001",
                                            "name": "奶昔_Milkshake",
                                            "visibility": "visible",
                                            "framing_role": "primary_subject",
                                        },
                                        {
                                            "slot": "副驾驶座",
                                            "occupant_type": "character",
                                            "character_id": "char_002",
                                            "name": "奶酪_Cheese",
                                            "visibility": "visible",
                                            "framing_role": "primary_subject",
                                        },
                                    ],
                                }
                            ],
                            "continuity": {"unchanged_slots": []},
                        },
                    },
                    {
                        "shot_id": "s002",
                        "characters_present": ["char_001"],
                        "focus_character_ids": ["char_001"],
                        "spatial_layout": {
                            "containers": [
                                {
                                    "container_type": "prop",
                                    "prop_id": "prop_001",
                                    "name": "泡泡蒸汽车",
                                    "area": "驾驶室",
                                    "slots": [
                                        {
                                            "slot": "驾驶座",
                                            "occupant_type": "character",
                                            "character_id": "char_001",
                                            "name": "奶昔_Milkshake",
                                            "visibility": "visible",
                                            "framing_role": "primary_subject",
                                        }
                                    ],
                                }
                            ],
                            "continuity": {"unchanged_slots": ["驾驶座"]},
                        },
                    },
                ],
            }
        ],
    }

    result = repair_spatial_layout_continuity(parsed)
    shot = result["shot_groups"][0]["shots"][1]
    slots = shot["spatial_layout"]["containers"][0]["slots"]
    carried = next(slot for slot in slots if slot.get("character_id") == "char_002")

    assert carried["slot"] == "副驾驶座"
    assert carried["visibility"] == "offscreen"
    assert carried["framing_role"] == "offscreen_continuity"
    assert shot["characters_present"] == ["char_001"]
    assert "副驾驶座" in shot["spatial_layout"]["continuity"]["unchanged_slots"]


def test_repair_spatial_layout_uses_llm_structured_changed_positions_instead_of_text_keywords(monkeypatch):
    _register_enterprise_spatial_provider(monkeypatch)
    parsed = {
        "characters": [
            {"id": "char_001", "name": "奶昔_Milkshake"},
            {"id": "char_002", "name": "奶酪_Cheese"},
        ],
        "shot_groups": [
            {
                "group_id": "grp_001",
                "shots": [
                    {
                        "shot_id": "s001",
                        "spatial_layout": {
                            "containers": [
                                {
                                    "container_type": "prop",
                                    "prop_id": "prop_001",
                                    "name": "泡泡蒸汽车",
                                    "area": "驾驶室",
                                    "slots": [
                                        {
                                            "slot": "副驾驶座",
                                            "occupant_type": "character",
                                            "character_id": "char_002",
                                            "name": "奶酪_Cheese",
                                            "visibility": "visible",
                                            "framing_role": "primary_subject",
                                        }
                                    ],
                                }
                            ]
                        },
                    },
                    {
                        "shot_id": "s002",
                        "description": "Cheese gets out and heads toward the syrup area.",
                        "spatial_layout": {
                            "containers": [
                                {
                                    "container_type": "prop",
                                    "prop_id": "prop_001",
                                    "name": "泡泡蒸汽车",
                                    "area": "驾驶室",
                                    "slots": [],
                                }
                            ],
                            "continuity": {
                                "unchanged_slots": [],
                                "changed_positions": [
                                    {
                                        "character_id": "char_002",
                                        "from_container_id": "prop_001",
                                        "from_slot": "副驾驶座",
                                        "to_container_id": None,
                                        "to_slot": None,
                                        "change_type": "exited_scene",
                                        "reason": "角色离开原空间位置",
                                    }
                                ],
                            },
                        },
                    },
                ],
            }
        ],
    }

    result = repair_spatial_layout_continuity(parsed)
    slots = result["shot_groups"][0]["shots"][1]["spatial_layout"]["containers"][0]["slots"]

    assert slots == []


def test_repair_spatial_layout_preserves_physical_slot_identity_without_copying_screen_position(monkeypatch):
    _register_enterprise_spatial_provider(monkeypatch)
    parsed = {
        "characters": [
            {"id": "char_001", "name": "奶昔_Milkshake"},
            {"id": "char_002", "name": "奶酪_Cheese"},
        ],
        "shot_groups": [
            {
                "group_id": "grp_001",
                "shots": [
                    {
                        "shot_id": "s001",
                        "spatial_layout": {
                            "containers": [
                                {
                                    "container_type": "prop",
                                    "prop_id": "prop_001",
                                    "name": "泡泡蒸汽车",
                                    "area": "驾驶室",
                                    "slots": [
                                        {
                                            "slot_id": "front_driver_seat",
                                            "slot": "驾驶座",
                                            "physical_position": {
                                                "row": "front",
                                                "side": "vehicle_right",
                                                "basis": "container_forward_direction",
                                            },
                                            "position_basis": "physical_slot",
                                            "screen_position": "画面右侧",
                                            "occupant_type": "character",
                                            "character_id": "char_001",
                                            "name": "奶昔_Milkshake",
                                            "visibility": "visible",
                                            "framing_role": "primary_subject",
                                        }
                                    ],
                                }
                            ],
                            "continuity": {"unchanged_slots": []},
                        },
                    },
                    {
                        "shot_id": "s002",
                        "spatial_layout": {
                            "containers": [
                                {
                                    "container_type": "prop",
                                    "prop_id": "prop_001",
                                    "name": "泡泡蒸汽车",
                                    "area": "驾驶室",
                                    "slots": [
                                        {
                                            "slot": "副驾驶座",
                                            "screen_position": "画面中央偏左（透过挡风玻璃）",
                                            "occupant_type": "character",
                                            "character_id": "char_001",
                                            "name": "奶昔_Milkshake",
                                            "visibility": "visible",
                                            "framing_role": "primary_subject",
                                        }
                                    ],
                                }
                            ],
                            "continuity": {"unchanged_slots": []},
                        },
                    },
                ],
            }
        ],
    }

    result = repair_spatial_layout_continuity(parsed)
    slot = result["shot_groups"][0]["shots"][1]["spatial_layout"]["containers"][0]["slots"][0]

    assert slot["slot_id"] == "front_driver_seat"
    assert slot["slot"] == "驾驶座"
    assert slot["physical_position"] == {
        "row": "front",
        "side": "vehicle_right",
        "basis": "container_forward_direction",
    }
    assert slot["position_basis"] == "physical_slot"
    assert slot["screen_position"] == "画面中央偏左（透过挡风玻璃）"
    assert "front_driver_seat" in result["shot_groups"][0]["shots"][1]["spatial_layout"]["continuity"]["unchanged_slots"]


# ===== facing 与照片机位对照（2026-11-28 板24 分镜2/3/5/7，temp/_invest_facing/）=====
#
# 「面朝照片机位写 180」此前从未显式写出；JSON 输出示例两镜的机位都在角色
# 背后（ring_degrees 实算 -145.8°/173.7°），示例被逐字模仿，声明「正前方」
# 落地背位的全库反转率约五成。


def test_prompt_rule_facing_180_means_facing_photo_camera():
    assert "面对照片机位、面向镜头，写 `facing: 180`" in THREE_SCENE_CODE_REQUIREMENTS
    assert "`facing: 0` 是背对照片机位" in THREE_SCENE_CODE_REQUIREMENTS
    # 2026-12-11 空间提示词改造（D3）：orbit/环位数值条款删除——环位由
    # facing + setCamera 决定，系统不再读取结构化字段重写 eye。
    assert "orbit_degrees" not in THREE_SCENE_CODE_REQUIREMENTS
    assert "环位由 facing + setCamera 决定" in THREE_SCENE_CODE_REQUIREMENTS


def test_three_code_examples_camera_in_front_of_actor():
    """JSON 输出示例不再注入 three_scene_code（示例注入随拆分侧 3D 契约移除，
    D2——3D 由异步任务生成）；机位环位正确性改由 3D 生成 prompt 的正例与
    audit_three_scene_code 兜底。原「示例两镜机位在脸前」的环位断言随
    _THREE_CODE_EXAMPLE_* 常量删除而退役（2026-12-11）。"""
    from llm.script_parser import JSON_FORMAT_EXAMPLE

    assert '"three_scene_code"' not in JSON_FORMAT_EXAMPLE
