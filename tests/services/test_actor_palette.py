# -*- coding: utf-8 -*-
"""后端唯一人偶配色模块（services/storyboard_spatial/actor_palette.py）单测。

全部纯函数测试，不依赖浏览器、不连 DB；world 代码通过注入的 resolver 提供。
"""
from types import SimpleNamespace

import pytest

from config.constant import SpatialPromptConstants
from services.storyboard_spatial import actor_palette as ap


def _code_scene(sid, code, location_id=None, extra=None):
    prompt = {"three_scene_code": code}
    if location_id is not None:
        prompt["location"] = {"id": location_id}
    if extra:
        prompt.update(extra)
    return {"id": sid, "sort_order": sid, "prompt_json": prompt}


def _code_preview(code, *, world_code=None, is_segment_start=False, location_id=None, is_sequence_start=False):
    three_scene = {"kind": "three_code", "code": code}
    if world_code is not None:
        three_scene["world_code"] = world_code
    if is_segment_start is not None:
        three_scene["is_segment_start"] = is_segment_start
    if is_sequence_start:
        three_scene["is_sequence_start"] = True
    if location_id is not None:
        three_scene["location_id"] = location_id
    return {"three_scene": three_scene}


def test_palette_cross_end_values_and_ciede2000_formula():
    palette = SpatialPromptConstants.THREE_SHOT_ACTOR_PALETTE
    assert len(palette) == 12
    hexes = [h for _, h in palette]
    min_all = min(
        ap.actor_color_distance(hexes[i], hexes[j])
        for i in range(12) for j in range(i + 1, 12)
    )
    min_first5 = min(
        ap.actor_color_distance(hexes[i], hexes[j])
        for i in range(5) for j in range(i + 1, 5)
    )
    assert min_all >= 25.0
    assert min_first5 >= SpatialPromptConstants.ACTOR_SHOT_MIN_COLOR_DISTANCE
    assert min_first5 == pytest.approx(35.4208268, abs=1e-5)


def test_five_person_single_shot_all_distinct_and_distance_ok():
    code = (
        "startScene('大厅');"
        + "".join(f"makeActor('角色{i}', {i}, 0);" for i in range(5))
        + "setCamera(0, 1.6, 5, 0, 1.4, 0, 45);"
    )
    result = ap.compute_storyboard_actor_palette([_code_scene(1, code, 10)])
    hexes = [result["colors"][f"角色{i}"]["hex"] for i in range(5)]
    assert len(set(hexes)) == 5
    assert result["warnings"] == []
    assert result["hash"] and all(result["prompt_colors"][f"角色{i}"] for i in range(5))


def test_conditional_guard_make_actor_is_not_missed():
    """if (!actors['乙']) makeActor('乙') 也必须分到与甲不同的色（修干跑 Proxy 漏扫）。"""
    code1 = (
        "startScene('会议室'); makeActor('甲', -1, 0);"
        " if (!actors['乙']) makeActor('乙', 1, 0);"
    )
    code2 = "startScene('停车场'); makeActor('乙', 0, 0);"
    result = ap.compute_storyboard_actor_palette([
        _code_scene(1, code1), _code_scene(2, code2),
    ])
    assert result["colors"]["甲"]["hex"] != result["colors"]["乙"]["hex"]
    assert result["warnings"] == []


def test_statement_scan_masks_comments_and_handles_statement_order():
    code = (
        "// makeActor('注释人', 0, 0);\n"
        "console.log(\"makeActor('字符串人', 0, 0)\");\n"
        "makeActor ( '甲', 0, 0 ); moveActor (\"乙\", 1, 0);\n"
        "startScene ('换房间');\n"
        "makeActor('丙', 0, 0);"
    )
    previews = [_code_preview(code, is_sequence_start=True)]
    order, shots = ap._scan_previews(previews)
    assert "注释人" not in order and "字符串人" not in order
    # 甲、乙在 startScene 前出现过，计入全板首次出场 order；但本镜最终在场只剩丙
    assert set(order) == {"甲", "乙", "丙"}
    assert shots[0] == {"丙"}


def test_move_actor_implicit_creation_and_cross_segment_isolation():
    scenes = [
        _code_scene(1, "makeActor('甲',0,0);", location_id=10),
        _code_scene(2, "moveActor('乙',1,0); moveActor('甲',2,0);", location_id=10),
        # location 切换 → 新段，不继承上一段的甲乙
        _code_scene(3, "makeActor('丙',0,0);", location_id=20),
        # 无代码镜切断段上下文 → 下一镜即便同 location 也重新成段首
        _code_scene(4, "", location_id=10),
        _code_scene(5, "makeActor('丁',0,0);", location_id=10),
    ]
    previews = ap.color_scan_previews_from_scenes(scenes, lambda loc: "")
    _, shots = ap._scan_previews(previews)
    assert shots[0] == {"甲"}
    assert shots[1] == {"甲", "乙"}
    assert shots[2] == {"丙"}
    assert shots[3] == {"丁"}


def test_world_code_seed_actors_included_and_glb_world_ignored():
    scenes = [
        _code_scene(1, "makeActor('甲',0,0);", location_id=10),
        _code_scene(2, "moveActor('乙',1,0);", location_id=10),
    ]
    previews = ap.color_scan_previews_from_scenes(
        scenes, lambda loc: "makeActor('世界人',0,0);",
    )
    _, shots = ap._scan_previews(previews)
    assert shots[0] == {"世界人", "甲"}
    assert shots[1] == {"世界人", "甲", "乙"}
    # 显式 startScene 的 legacy 段不使用 location world 种子
    legacy = ap.color_scan_previews_from_scenes(
        [_code_scene(1, "startScene('房'); makeActor('甲',0,0);", location_id=10)],
        lambda loc: "makeActor('世界人',0,0);",
    )
    _, legacy_shots = ap._scan_previews(legacy)
    assert legacy_shots[0] == {"甲"}


def test_non_code_entities_scan_and_prop_excluded():
    previews = [{
        "three_scene": {
            "kind": "three_scene",
            "entities": [
                {"kind": "character", "name": "甲"},
                {"kind": "prop", "name": "长桌"},
                {"kind": "character", "id": "乙"},
            ],
        },
    }]
    result = ap.compute_actor_palette(previews)
    assert set(result["colors"]) == {"甲", "乙"}


def test_map_hash_deterministic_and_changes_with_palette_assignment():
    scenes_a = [
        _code_scene(1, "makeActor('甲',0,0); makeActor('乙',1,0);"),
    ]
    scenes_b = [
        _code_scene(1, "makeActor('乙',0,0); makeActor('甲',1,0);"),
    ]
    r1 = ap.compute_storyboard_actor_palette(scenes_a)
    r2 = ap.compute_storyboard_actor_palette(scenes_a)
    r3 = ap.compute_storyboard_actor_palette(scenes_b)
    assert r1["hash"] == r2["hash"] and r1["colors"] == r2["colors"]
    assert r1["hash"] != r3["hash"]
    assert r1["prompt_colors"]["甲"].endswith("色")


def test_scene_input_and_direct_preview_input_produce_same_palette():
    scenes = [
        _code_scene(1, "startScene('走廊'); makeActor('甲',0,0);", location_id=10),
        _code_scene(2, "moveActor('乙',1,0);", location_id=10),
        _code_scene(3, "makeActor('丙',0,0);", location_id=20),
    ]
    resolver = lambda loc: ""
    from_scenes = ap.compute_storyboard_actor_palette(scenes, resolver)
    from_previews = ap.compute_actor_palette(ap.color_scan_previews_from_scenes(scenes, resolver))
    assert from_scenes["colors"] == from_previews["colors"]
    assert from_scenes["hash"] == from_previews["hash"]


def test_location_world_resolver_cache_dict_row_glb_and_fail_open(monkeypatch):
    calls = []

    def fake_get(location_id):
        calls.append(location_id)
        if location_id == 99:
            raise RuntimeError("db down")
        return {
            10: {"id": 10, "three_scene_code": "makeStage('墙',1,1,0,0);", "glb_url": ""},
            11: {"id": 11, "three_scene_code": "makeStage('旧墙',1,1,0,0);", "glb_url": "/assets/scenes/a.glb"},
        }.get(location_id)

    monkeypatch.setattr(ap.LocationModel, "get_by_id", staticmethod(fake_get))
    resolver = ap.make_location_world_code_resolver()
    assert resolver(10) == resolver(10) and calls.count(10) == 1
    assert resolver(11) == ""  # GLB 优先，体块 world 不叠加
    assert resolver(99) == ""  # DB 异常 fail-open
    assert resolver(None) == ""


def test_spatial_previews_route_returns_canonical_actor_palette(monkeypatch):
    """/spatial-previews 响应下发 actor_colors / hash，且与后端内部计算逐值一致。"""
    import asyncio
    import json as jsonlib

    import api.storyboard as storyboard_api

    code = "makeActor('甲',0,0); makeActor('乙',1,0); setCamera(0,1.6,3,0,1.5,0,45);"
    scenes = [_code_scene(1, code, location_id=10)]
    monkeypatch.setattr(
        storyboard_api.StoryboardModel, "get_by_id",
        staticmethod(lambda sid: SimpleNamespace(id=sid, workflow_ratio="16:9")),
    )
    monkeypatch.setattr(storyboard_api, "ensure_resource_access", lambda *a, **k: None)
    monkeypatch.setattr(storyboard_api, "get_user_id_from_header", lambda uid: uid or 1)
    monkeypatch.setattr(
        storyboard_api.StoryboardSceneModel, "list_by_storyboard", staticmethod(lambda sid: scenes),
    )
    monkeypatch.setattr(
        storyboard_api.LocationModel, "get_by_id",
        staticmethod(lambda lid: SimpleNamespace(id=lid, three_scene_code="", glb_url=None)),
    )
    monkeypatch.setattr(storyboard_api, "_repair_preview_framing_chain", lambda *a, **k: None)
    monkeypatch.setattr(
        storyboard_api, "make_location_world_code_resolver", lambda: (lambda loc_id: ""),
    )

    resp = asyncio.run(storyboard_api.get_storyboard_spatial_previews.__wrapped__(
        request=None, storyboard_id=5, user_id=1,
    ))
    body = jsonlib.loads(resp.body)
    expected = ap.compute_storyboard_actor_palette(scenes, lambda loc: "")
    assert body["success"] is True and body["actor_colors"] == expected["colors"]
    assert body["actor_colors_hash"] == expected["hash"]
    assert body["actor_color_warnings"] == expected["warnings"]
    assert len(body["previews"]) == 1


def test_scene_context_uses_backend_palette_for_fresh_shot_only(monkeypatch):
    """scene_context 直接用后端颜色表写颜色行；截图 color_hash 过期则图与颜色行都不传。"""
    import services.storyboard_agent_cli_service as cli_mod
    from services.storyboard_reference_prompt_service import hash_three_scene_code

    code1 = "moveActor('乙', -1, 0); setCamera(0, 1.6, 4, 0, 1.5, 0, 45);"
    code2 = "moveActor('甲', 1, 0); setCamera(0, 1.6, 4, 0, 1.5, 0, 45);"
    prompt_json = {
        "three_scene_code": code2,
        "three_shot_ref_image": "/upload/three_fresh.png",
        "three_shot_ref_capture_ver": SpatialPromptConstants.THREE_SHOT_CAPTURE_VER,
        "three_shot_ref_code_hash": hash_three_scene_code(code2),
    }
    scene = {"id": 2, "storyboard_id": 5, "sort_order": 2, "prompt_json": prompt_json}
    scenes = [
        {"id": 1, "sort_order": 1, "prompt_json": {"three_scene_code": code1}},
        scene,
    ]
    expected = ap.compute_storyboard_actor_palette(scenes, lambda loc: "")
    prompt_json["three_shot_ref_actor_color_hash"] = expected["hash"]

    monkeypatch.setattr(cli_mod, "_spatial_provider_available", lambda: True)
    monkeypatch.setattr(
        cli_mod.StoryboardDialogueModel, "list_by_scene", staticmethod(lambda sid: []),
    )
    monkeypatch.setattr(
        cli_mod.StoryboardSceneModel, "list_by_storyboard", staticmethod(lambda sbid: scenes),
    )
    monkeypatch.setattr(
        cli_mod, "make_location_world_code_resolver", lambda: (lambda loc_id: ""),
    )
    monkeypatch.setattr(cli_mod, "_compose_location_chain_for_scene", lambda *a, **k: [code1])
    # tan_h_from 在商业门面下走 Provider 委托；本测只验颜色表透传，桩掉纯几何换算
    monkeypatch.setattr(cli_mod, "tan_h_from", lambda fov, aspect: 0.3)
    monkeypatch.setattr(cli_mod, "load_location_glb_boxes", lambda loc: None)
    monkeypatch.setattr(cli_mod, "build_shot_plan_item", lambda *a, **k: None)
    monkeypatch.setattr(cli_mod, "load_known_character_names", lambda *a, **k: [])
    monkeypatch.setattr(cli_mod, "extract_storyboard_reference_names", lambda *a, **k: {"characters": []})
    monkeypatch.setattr(
        cli_mod.StoryboardFeatureFlags, "THREE_CHAIN_ACTOR_SUPPLEMENT_ENABLED", False,
    )
    monkeypatch.setattr(
        cli_mod.SpatialPromptConstants, "SPATIAL_PROMPT_ENABLED", False,
    )

    calls = []

    def fake_directive(*args, **kwargs):
        calls.append(kwargs)
        return ("DIRECTIVE", {"甲": (1.0, 0.0)}, {"fov": 45})

    monkeypatch.setattr(cli_mod, "build_directive_for_scene", fake_directive)

    svc = cli_mod.StoryboardAgentCliService.__new__(cli_mod.StoryboardAgentCliService)
    storyboard = {"id": 5, "world_id": 7, "workflow_ratio": "16:9", "style": ""}
    monkeypatch.setattr(svc, "_load_scene_pair", lambda sid: (scene, storyboard))
    monkeypatch.setattr(svc, "_resolve_prompt_characters_ex", lambda *a, **k: ([], []))
    monkeypatch.setattr(svc, "_merge_named_items", lambda a, b: [])
    monkeypatch.setattr(svc, "_resolve_location", lambda p: None)
    monkeypatch.setattr(svc, "_resolve_props", lambda *a, **k: [])
    monkeypatch.setattr(svc, "_selected_assets", lambda s: {})
    monkeypatch.setattr(svc, "_compose_image_prompt", lambda *a, **k: "IMG")
    monkeypatch.setattr(svc, "_collect_reference_image_items", lambda *a, **k: [])

    ctx = svc.scene_context(2, user_id=1)
    assert ctx["actor_colors_hash"] == expected["hash"]
    assert ctx["actor_prompt_colors"] == expected["prompt_colors"]
    assert calls[-1]["include_color_identity"] is True
    assert calls[-1]["actor_color_names"] == expected["prompt_colors"]
    # 颜色身份行色名与后端色表一致（甲、乙都是本次链上角色）
    assert set(expected["prompt_colors"]) >= {"甲", "乙"}

    # 截图是在旧配色表下拍的：scene_context 不带颜色行，_three_shot_ref_item 也不传旧图
    prompt_json["three_shot_ref_actor_color_hash"] = "old-map-hash"
    svc.scene_context(2, user_id=1)
    assert calls[-1]["include_color_identity"] is False
    assert calls[-1]["actor_color_names"] is None
    assert svc._three_shot_ref_item(prompt_json, actor_colors_hash=expected["hash"]) is None
