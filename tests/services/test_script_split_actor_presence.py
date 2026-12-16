# -*- coding: utf-8 -*-
"""提示词提到的角色 vs 3D 链上人偶：候选检测、模型判定的确定性验收、检查点标记。

真机案（2026-12-10 故事板 144 分镜 13-15）：分镜 9 回到门厅时模型只为"本镜可见"
的夏朋捷太太写了 makeActor，13-16 又只写 setCamera，约瑟夫与德雷伯在链上不存在，
3D 空间里没有人偶而提示词里有。本文件锁定：

- 检测口径：段起点清空链；makeActor 与 moveActor 都算在链上（与预览一致）；
  候选来源是 characters_present + 画面/视频提示词的【【名】】，只认注册表角色，
  不含对白说话人（画外音）。
- **提到 ≠ 在场**：检测只出候选，是否补由模型判定；不在场只留诊断。
- 落码只增不改：候选名单外、坐标非法、越界、与人偶过近一律拒收。
- 候选按（名字, 锚点镜）配对：同一角色在多个场景段各有一条候选，只按名字索引
  会让后者覆盖前者（真机案：故事板 155 分镜2 的两个角色被分镜4/分镜5 顶掉）；
  没拿到判定的候选必须留诊断，不静默丢弃。
"""
import json

from services.storyboard_spatial.three_actor_presence import (
    ACTOR_FILL_DONE_CODE,
    DIAG_ACTOR_FILL_ABSENT,
    DIAG_ACTOR_FILL_ADDED,
    DIAG_ACTOR_FILL_FAILED,
    DIAG_ACTOR_NOT_ON_CHAIN,
    append_actor_fill_failed_diagnostics,
    append_missing_actor_diagnostics,
    apply_actor_fill_response,
    detect_missing_actors,
    is_actor_fill_done,
    mark_actor_fill_done,
)

# 门厅世界：地面 x∈[-2.1, 2.1]、z∈[-1.7, 2.9]
HALL_WORLD = (
    "startScene('门厅');\n"
    "makeStage('门厅地面', 4.2, 4.6, 0, 0.6, {h: 0.02});\n"
    "makeStage('左墙', 0.15, 4.6, 2.1, 0.6, {h: 3.2});\n"
    "makeStage('右墙', 0.15, 4.6, -2.1, 0.6, {h: 3.2});"
)
WORLDS = [{"name": "门厅", "world_code": HALL_WORLD}]

CAMERA = "setCamera(0.4, 1.5, -0.6, 0.2, 1.3, 0.6, 45);"


def _shot(shot_id, code, location_id="loc_hall", **extra):
    shot = {
        "shot_id": shot_id,
        "shot_type": "中景",
        "location_id": location_id,
        "location_name": "门厅",
        "three_scene_code": code,
    }
    shot.update(extra)
    return shot


def _parsed(shots, characters=None):
    return {
        "characters": characters or [
            {"id": "char_001", "name": "约瑟夫·斯坦杰逊"},
            {"id": "char_002", "name": "伊诺克·德雷伯"},
            {"id": "char_003", "name": "夏朋捷太太"},
        ],
        "shot_groups": [{"group_id": "grp_001", "shots": shots}],
    }


def _shots(parsed):
    return [shot for group in parsed["shot_groups"] for shot in group["shots"]]


def _reply(*items):
    return json.dumps({"characters": list(items)}, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 候选检测
# ---------------------------------------------------------------------------


def test_detect_flags_mentioned_character_missing_after_segment_start():
    """换 location 即断链：上一段创建的角色在新段里不存在，提到他就是候选。"""
    parsed = _parsed([
        _shot(
            "s001",
            f"makeActor('夏朋捷太太', 0, 0, {{facing: 0}});\n{CAMERA}",
            location_id="loc_living",
            location_name="客厅",
            opening_frame_description="【【夏朋捷太太】】坐在沙发上。",
        ),
        _shot(
            "s002",
            f"makeActor('夏朋捷太太', 0.6, -0.6, {{facing: 180}});\n{CAMERA}",
            opening_frame_description="【【夏朋捷太太】】抬头；【【约瑟夫·斯坦杰逊】】在楼梯上。",
        ),
        _shot(
            "s003",
            CAMERA,
            description="【【约瑟夫·斯坦杰逊】】回头；【【伊诺克·德雷伯】】在楼梯底部。",
        ),
    ])

    candidates = detect_missing_actors(parsed, None, WORLDS)

    assert [item["name"] for item in candidates] == ["约瑟夫·斯坦杰逊", "伊诺克·德雷伯"]
    joseph, dreber = candidates
    # 锚点镜 = 该段内最早被标记的那一镜；段内后续提到他的镜一并列出
    assert joseph["anchor_shot_ref"] == "s002"
    assert [m["shot_ref"] for m in joseph["mentioned_in"]] == ["s002", "s003"]
    assert dreber["anchor_shot_ref"] == "s003"
    # 锚点镜链上人偶（重放状态）与场景布景随候选一起交给模型/验收
    assert joseph["chain_actors"] == {"夏朋捷太太": (0.6, -0.6)}
    assert joseph["world_code"] == HALL_WORLD


def test_detect_does_not_flag_move_actor_implicit_creation():
    """moveActor 隐式创建的角色预览里有人偶，不算缺失（那类由段内链完整性诊断覆盖）。"""
    parsed = _parsed([
        _shot(
            "s001",
            f"moveActor('约瑟夫·斯坦杰逊', 0.3, -1.4, {{facing: 0}});\n{CAMERA}",
            opening_frame_description="【【约瑟夫·斯坦杰逊】】站在门内侧。",
        ),
        _shot("s002", CAMERA, description="【【约瑟夫·斯坦杰逊】】走向楼梯。"),
    ])

    assert detect_missing_actors(parsed, None, WORLDS) == []


def test_detect_sources_are_present_ids_and_prompt_brackets_only():
    """候选来源：characters_present、画面提示词、视频提示词；非注册表名与对白说话人不算。"""
    parsed = _parsed([
        _shot(
            "s001",
            CAMERA,
            characters_present=["char_001"],
            opening_frame_description="【【伊诺克·德雷伯】】扶着门框；【【画外音】】渐近。",
            action="【【夏朋捷太太】】在客厅抬头。",
            dialogue=[{"character_name": "【【夏朋捷太太】】", "text": "啊，你哥哥要到家了。"}],
        ),
    ])

    candidates = detect_missing_actors(parsed, None, WORLDS)

    assert sorted(item["name"] for item in candidates) == [
        "伊诺克·德雷伯", "夏朋捷太太", "约瑟夫·斯坦杰逊",
    ]


def test_detect_skips_characters_the_model_already_judged_absent():
    """模型已判"不在场"的角色带 name 标记，检测与发布期告警都不再重复报。"""
    parsed = _parsed([
        _shot(
            "s001",
            CAMERA,
            description="门外传来【【约瑟夫·斯坦杰逊】】的声音。",
            location_diagnostics=[{
                "code": DIAG_ACTOR_FILL_ABSENT,
                "severity": "info",
                "name": "约瑟夫·斯坦杰逊",
                "message": "模型判定不在场",
            }],
        ),
    ])

    assert detect_missing_actors(parsed, None, WORLDS) == []
    assert append_missing_actor_diagnostics(parsed, None, WORLDS) == 0


def test_detect_ignores_shots_without_code():
    parsed = _parsed([
        {"shot_id": "s001", "location_id": "loc_hall", "three_scene_code": ""},
    ])

    assert detect_missing_actors(parsed, None, WORLDS) == []


def test_detect_resolves_world_by_location_registry_when_shot_has_no_name():
    """段生成期镜头只有 location_id：靠 parsed['locations'] 换成场景名再匹配世界。

    多世界段拿不到世界就等于跳过站位边界校验（fail-open），必须靠注册表兜住。
    """
    parsed = _parsed([
        _shot(
            "s001", CAMERA, location_id="loc_hall",
            opening_frame_description="【【约瑟夫·斯坦杰逊】】在楼梯上。",
        ),
    ])
    parsed["shot_groups"][0]["shots"][0].pop("location_name")
    parsed["locations"] = [
        {"id": "loc_hall", "name": "门厅", "location_db_id": 6916},
        {"id": "loc_living", "name": "客厅", "location_db_id": 6915},
    ]
    worlds = [
        {"name": "客厅", "world_code": "startScene('客厅');\nmakeStage('地面', 7, 6, 0, 1, {h: 0.05});"},
        {"name": "门厅", "world_code": HALL_WORLD},
    ]

    candidates = detect_missing_actors(parsed, None, worlds)

    assert candidates[0]["world_name"] == "门厅"
    assert candidates[0]["world_code"] == HALL_WORLD


# ---------------------------------------------------------------------------
# 模型判定的确定性验收
# ---------------------------------------------------------------------------


def _candidate(parsed):
    candidates = detect_missing_actors(parsed, None, WORLDS)
    assert candidates
    return candidates


def test_apply_inserts_make_actor_before_camera_for_present_character():
    parsed = _parsed([
        _shot("s001", CAMERA, opening_frame_description="【【约瑟夫·斯坦杰逊】】站在楼梯中段。"),
    ])
    candidates = _candidate(parsed)

    result = apply_actor_fill_response(
        parsed,
        _reply({
            "name": "约瑟夫·斯坦杰逊", "present": True,
            "x": 0.2, "z": 1.5, "facing": 180, "pose": 1, "reason": "在楼梯中段",
        }),
        candidates,
    )

    code = _shots(result["parsed"])[0]["three_scene_code"]
    assert code.splitlines()[0] == (
        "makeActor('约瑟夫·斯坦杰逊', 0.2, 1.5, {facing: 180, pose: 1});"
    )
    assert code.splitlines()[1].startswith("setCamera(")
    assert result["added"] == ["约瑟夫·斯坦杰逊"]
    assert result["absent"] == [] and result["rejected"] == []
    diagnostics = _shots(result["parsed"])[0]["location_diagnostics"]
    assert [item["code"] for item in diagnostics] == [DIAG_ACTOR_FILL_ADDED]
    # 原对象不被修改（调用方拿的是副本）
    assert "makeActor" not in _shots(parsed)[0]["three_scene_code"]


def test_apply_absent_decision_only_writes_diagnostic():
    parsed = _parsed([
        _shot("s001", CAMERA, description="门外传来【【约瑟夫·斯坦杰逊】】的声音。"),
    ])
    candidates = _candidate(parsed)

    result = apply_actor_fill_response(
        parsed,
        _reply({"name": "约瑟夫·斯坦杰逊", "present": False, "reason": "画外音，人在门外"}),
        candidates,
    )

    assert result["added"] == [] and result["absent"] == ["约瑟夫·斯坦杰逊"]
    shot = _shots(result["parsed"])[0]
    assert shot["three_scene_code"] == CAMERA
    diagnostic = shot["location_diagnostics"][0]
    assert diagnostic["code"] == DIAG_ACTOR_FILL_ABSENT
    assert diagnostic["name"] == "约瑟夫·斯坦杰逊"
    assert "画外音" in diagnostic["message"]


def test_apply_rejects_out_of_bounds_and_crowded_positions():
    parsed = _parsed([
        _shot(
            "s001",
            f"makeActor('夏朋捷太太', 0.6, -0.6, {{facing: 180}});\n{CAMERA}",
            opening_frame_description="【【约瑟夫·斯坦杰逊】】在楼梯上；【【伊诺克·德雷伯】】在楼梯底部。",
        ),
    ])
    candidates = _candidate(parsed)

    result = apply_actor_fill_response(
        parsed,
        _reply(
            {"name": "约瑟夫·斯坦杰逊", "present": True, "x": 9.0, "z": 9.0},
            {"name": "伊诺克·德雷伯", "present": True, "x": 0.7, "z": -0.5},
        ),
        candidates,
    )

    assert result["added"] == []
    assert [name for name, _reason in result["rejected"]] == [
        "约瑟夫·斯坦杰逊", "伊诺克·德雷伯",
    ]
    shot = _shots(result["parsed"])[0]
    assert "makeActor('约瑟夫" not in shot["three_scene_code"]
    assert [item["code"] for item in shot["location_diagnostics"]] == [
        DIAG_ACTOR_FILL_FAILED, DIAG_ACTOR_FILL_FAILED,
    ]


def test_apply_ignores_unknown_names_and_unparsable_replies():
    parsed = _parsed([
        _shot("s001", CAMERA, opening_frame_description="【【约瑟夫·斯坦杰逊】】在楼梯上。"),
    ])
    candidates = _candidate(parsed)

    unknown = apply_actor_fill_response(
        parsed,
        _reply({"name": "路人甲", "present": True, "x": 0, "z": 0}),
        candidates,
    )
    assert unknown["added"] == [] and unknown["absent"] == [] and unknown["rejected"] == []

    broken = apply_actor_fill_response(parsed, "这不是 JSON", candidates)
    assert broken["parse_failed"] is True
    assert broken["parsed"] is parsed

    fenced = apply_actor_fill_response(
        parsed,
        "```json\n" + _reply({
            "name": "约瑟夫·斯坦杰逊", "present": True, "x": 0.2, "z": 1.5,
        }) + "\n```",
        candidates,
    )
    assert fenced["parse_failed"] is False and fenced["added"] == ["约瑟夫·斯坦杰逊"]


def test_apply_takes_only_the_first_entry_per_candidate():
    """模型偶发重复输出同一角色：只采纳第一条，不插两条 makeActor。"""
    parsed = _parsed([
        _shot("s001", CAMERA, opening_frame_description="【【约瑟夫·斯坦杰逊】】在楼梯上。"),
    ])
    candidates = _candidate(parsed)

    result = apply_actor_fill_response(
        parsed,
        _reply(
            {"name": "约瑟夫·斯坦杰逊", "present": True, "x": 0.2, "z": 1.5},
            {"name": "约瑟夫·斯坦杰逊", "present": True, "x": 1.2, "z": 1.5},
        ),
        candidates,
    )

    code = _shots(result["parsed"])[0]["three_scene_code"]
    assert code.count("makeActor('约瑟夫·斯坦杰逊'") == 1
    assert "0.2, 1.5" in code and "1.2, 1.5" not in code
    assert result["added"] == ["约瑟夫·斯坦杰逊"]


def _same_name_in_two_segments():
    """同一角色在两个场景段各缺一次（真机案：故事板 155 分镜2 与分镜4）。"""
    return _parsed([
        _shot(
            "s002", CAMERA, location_id="loc_living", location_name="客厅",
            opening_frame_description="【【夏朋捷太太】】坐在沙发上。",
        ),
        _shot("s003", CAMERA, location_id="loc_hall", location_name="门厅"),
        _shot(
            "s004", CAMERA, location_id="loc_living", location_name="客厅",
            opening_frame_description="【【夏朋捷太太】】抬头。",
        ),
    ])


def test_apply_matches_same_name_candidates_by_anchor_shot():
    """同名多段候选按（名字, 锚点镜）配对：两条都要补上，各自落到自己的锚点镜。"""
    parsed = _same_name_in_two_segments()
    candidates = _candidate(parsed)
    assert [item["anchor_shot_ref"] for item in candidates] == ["s002", "s004"]

    result = apply_actor_fill_response(
        parsed,
        _reply(
            {"name": "夏朋捷太太", "anchor_shot_ref": "s002",
             "present": True, "x": 0.4, "z": 1.5},
            {"name": "夏朋捷太太", "anchor_shot_ref": "s004",
             "present": True, "x": -0.4, "z": 1.5},
        ),
        candidates,
    )

    shots = _shots(result["parsed"])
    assert "makeActor('夏朋捷太太', 0.4, 1.5" in shots[0]["three_scene_code"]
    assert "makeActor('夏朋捷太太', -0.4, 1.5" in shots[2]["three_scene_code"]
    assert result["added"] == ["夏朋捷太太", "夏朋捷太太"]
    assert result["unhandled"] == []


def test_apply_does_not_guess_between_same_name_candidates_without_anchor():
    """老商业包回复不带锚点镜：同名候选不止一条时不猜，两条都留 failed 诊断。"""
    parsed = _same_name_in_two_segments()
    candidates = _candidate(parsed)

    result = apply_actor_fill_response(
        parsed,
        _reply(
            {"name": "夏朋捷太太", "present": True, "x": 0.4, "z": 1.5},
            {"name": "夏朋捷太太", "present": True, "x": -0.4, "z": 1.5},
        ),
        candidates,
    )

    shots = _shots(result["parsed"])
    assert result["added"] == []
    assert [name for name, _reason in result["unhandled"]] == ["夏朋捷太太", "夏朋捷太太"]
    for shot in (shots[0], shots[2]):
        assert "makeActor" not in shot["three_scene_code"]
        assert [item["code"] for item in shot["location_diagnostics"]] == [
            DIAG_ACTOR_FILL_FAILED,
        ]


def test_apply_reports_candidates_the_model_did_not_answer():
    """模型漏答或锚点镜写错：候选不被静默丢弃，逐条留 failed 诊断。"""
    parsed = _same_name_in_two_segments()
    candidates = _candidate(parsed)

    result = apply_actor_fill_response(
        parsed,
        _reply(
            {"name": "夏朋捷太太", "anchor_shot_ref": "s002",
             "present": True, "x": 0.4, "z": 1.5},
            {"name": "夏朋捷太太", "anchor_shot_ref": "s009",
             "present": True, "x": -0.4, "z": 1.5},
        ),
        candidates,
    )

    shots = _shots(result["parsed"])
    assert result["added"] == ["夏朋捷太太"]
    assert [name for name, _reason in result["unhandled"]] == ["夏朋捷太太"]
    assert "makeActor" in shots[0]["three_scene_code"]
    assert "makeActor" not in shots[2]["three_scene_code"]
    assert [item["code"] for item in shots[2]["location_diagnostics"]] == [
        DIAG_ACTOR_FILL_FAILED,
    ]


def test_apply_checks_spacing_against_actor_added_in_same_shot():
    """同一锚点镜里刚补进去的人偶要参与后续候选的间距校验。"""
    parsed = _parsed([
        _shot(
            "s001", CAMERA,
            opening_frame_description="【【约瑟夫·斯坦杰逊】】与【【伊诺克·德雷伯】】在楼梯上。",
        ),
    ])
    candidates = _candidate(parsed)

    result = apply_actor_fill_response(
        parsed,
        _reply(
            {"name": "约瑟夫·斯坦杰逊", "present": True, "x": 0.2, "z": 1.5},
            {"name": "伊诺克·德雷伯", "present": True, "x": 0.3, "z": 1.6},
        ),
        candidates,
    )

    assert result["added"] == ["约瑟夫·斯坦杰逊"]
    assert [name for name, _reason in result["rejected"]] == ["伊诺克·德雷伯"]


def test_append_failed_diagnostics_marks_every_anchor_shot():
    parsed = _parsed([
        _shot("s001", CAMERA, opening_frame_description="【【约瑟夫·斯坦杰逊】】在楼梯上。"),
    ])
    candidates = _candidate(parsed)

    touched = append_actor_fill_failed_diagnostics(parsed, candidates, "补写调用失败")

    assert touched == 1
    diagnostic = _shots(parsed)[0]["location_diagnostics"][0]
    assert diagnostic["code"] == DIAG_ACTOR_FILL_FAILED
    assert "补写调用失败" in diagnostic["message"]


# ---------------------------------------------------------------------------
# 发布期兜底与检查点标记
# ---------------------------------------------------------------------------


def test_append_missing_actor_diagnostics_warns_once_per_shot():
    parsed = _parsed([
        _shot("s001", CAMERA, opening_frame_description="【【约瑟夫·斯坦杰逊】】在楼梯上。"),
    ])

    assert append_missing_actor_diagnostics(parsed, None, WORLDS) == 1
    assert append_missing_actor_diagnostics(parsed, None, WORLDS) == 0
    diagnostics = _shots(parsed)[0]["location_diagnostics"]
    assert [item["code"] for item in diagnostics] == [DIAG_ACTOR_NOT_ON_CHAIN]
    assert diagnostics[0]["severity"] == "warning"


def test_actor_fill_done_marker_round_trip():
    pending = [{"code": "space_review_pending", "_space_review": 1}]

    assert is_actor_fill_done(pending) is False
    marked = mark_actor_fill_done(pending)
    assert is_actor_fill_done(marked) is True
    # 其余诊断（含回看 pending）原样保留，回看仍在下一 tick 执行
    assert marked[0]["code"] == "space_review_pending"
    assert marked[-1]["code"] == ACTOR_FILL_DONE_CODE
    assert marked[-1]["_space_actor_fill_done"] == 1
    assert marked[-1]["_qc_round"] == 0
    assert marked[-1]["_call_failure_count"] == 0
    assert marked[-1]["_character_hard_round"] == 0
