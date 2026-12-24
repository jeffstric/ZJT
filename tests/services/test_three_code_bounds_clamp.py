# -*- coding: utf-8 -*-
"""three.js 站位越界钳制守卫测试（2026-12-17 故事板3 分镜3「人物跑到场景外」防复发）。

覆盖三层：
1. audit_three_scene_codes_for_shots 的 segment_starts 参数（Fix 2a）：
   location 段首镜即使有上游播种也按空间序列首镜审计，纯增量 → error；
   不传 segment_starts 时保持既有链式语义（零回归）；
2. clamp_three_scene_code_positions 纯函数（Fix 3）：makeActor/moveActor/
   makeProp/moveProp 的 XZ 站位钳进房间包围盒（margin 内收、退化房间取
   中线、options/机位/建房行不动、名字内数字不污染坐标解析、fail-open、
   幂等、诊断告警形态）；
3. 数据流接线：room_bounds_from_spatial_meta（spatial_json.room → XZ 包围盒）、
   发布终检 _load_room_bounds_by_location / _clamp_three_scene_bounds、
   补建链 _location_room_bounds（spatial_json 缺失/查询失败 → None fail-open）。
"""
from pathlib import Path
import sys
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest

from services import script_split_engine
from services.script_split_engine import (
    _clamp_three_scene_bounds,
    _load_room_bounds_by_location,
)
from services.storyboard_spatial import shot_three_scene_generate as stg
from services.storyboard_spatial.env_glbs import room_bounds_from_spatial_meta
from services.storyboard_spatial.three_code import (
    audit_three_scene_codes_for_shots,
    clamp_three_scene_code_positions,
    world_bounds,
)

DELTA_CODE = "moveActor('A', 1, 2, {facing: 90});\nsetCamera(0, 1.6, 4, 0, 1, 0, 45);"
# 房间 XZ 包围盒（原点=地板中心）：x∈[-2,2]、z∈[-3,3]；margin 0.3 → [-1.7,1.7]×[-2.7,2.7]
BOUNDS = {"min_x": -2.0, "max_x": 2.0, "min_z": -3.0, "max_z": 3.0}


# ---------------------------------------------------------------------------
# Fix 2a：audit_three_scene_codes_for_shots 的 segment_starts 参数
# ---------------------------------------------------------------------------

def test_audit_segment_starts_forces_build_at_marked_head():
    """location 段首（starts[1]=True）即使链未断也按序列首镜审计：纯增量 → error。"""
    shots = [
        {"shot_id": "a1", "three_scene_code": DELTA_CODE},
        {"shot_id": "a2", "three_scene_code": DELTA_CODE},
    ]
    errors = audit_three_scene_codes_for_shots(
        shots, first_shot_starts_sequence=False, segment_starts=[False, True]
    )
    assert [item["code"] for item in errors] == ["three_code_scene_build_missing"]
    assert errors[0]["shot_ref"] == "a2"
    assert errors[0]["severity"] == "error"


def test_audit_without_segment_starts_keeps_chain_semantics():
    """不传 segment_starts：既有链式语义零回归（增量链无 error）。"""
    shots = [
        {"shot_id": "a1", "three_scene_code": DELTA_CODE},
        {"shot_id": "a2", "three_scene_code": DELTA_CODE},
    ]
    diagnostics = audit_three_scene_codes_for_shots(
        shots, first_shot_starts_sequence=False
    )
    assert [item for item in diagnostics if item["severity"] == "error"] == []


def test_audit_segment_starts_pending_chain_still_enforced():
    """断链 + 段首标记双通道：pending_sequence_start 与 starts 取或，不互相削弱。"""
    shots = [
        {"shot_id": "a1", "three_scene_code": ""},          # 断链 → 下一镜 pending
        {"shot_id": "a2", "three_scene_code": DELTA_CODE},  # pending=True → 强制自建
    ]
    errors = audit_three_scene_codes_for_shots(
        shots, first_shot_starts_sequence=False, segment_starts=[False, False]
    )
    assert "three_code_scene_build_missing" in [item["code"] for item in errors]
    assert next(i for i in errors if i["code"] == "three_code_scene_build_missing")["shot_ref"] == "a2"


# ---------------------------------------------------------------------------
# Fix 3：clamp_three_scene_code_positions 纯函数
# ---------------------------------------------------------------------------

def test_clamp_out_of_bounds_actor():
    code = "makeActor('陈野', 5, -4.5, {facing: 90});"
    new_code, diags = clamp_three_scene_code_positions(code, BOUNDS)
    assert new_code == "makeActor('陈野', 1.7, -2.7, {facing: 90});"
    assert len(diags) == 1
    assert diags[0]["code"] == "three_code_position_clamped"
    assert diags[0]["severity"] == "warning"
    assert "站位 (5.00, -4.50)" in diags[0]["message"]
    assert "已钳制到 (1.70, -2.70)" in diags[0]["message"]


def test_clamp_in_bounds_untouched():
    code = "makeActor('陈野', 1, 2, {facing: 90});"
    new_code, diags = clamp_three_scene_code_positions(code, BOUNDS)
    assert new_code == code
    assert diags == []


def test_clamp_preserves_options_camera_and_in_bounds_actors():
    code = (
        "makeActor('A', 9, 0, {facing: 130, pose: 1, y: 0.5});\n"
        "moveProp('prop_006', 0.2, -1.8, {y: 0.9, hold: '老周', hand: 'right'});\n"
        "setCamera(-1.16, 1.15, 0.29, 0.3, 0.9, -1.45, 45);"
    )
    new_code, diags = clamp_three_scene_code_positions(code, BOUNDS)
    # 只越界的 x 被钳制；z=0 在界内原样；options/机位/界内语句一律不动
    assert new_code.startswith("makeActor('A', 1.7, 0, {facing: 130, pose: 1, y: 0.5});")
    assert "moveProp('prop_006', 0.2, -1.8, {y: 0.9, hold: '老周', hand: 'right'});" in new_code
    assert "setCamera(-1.16, 1.15, 0.29, 0.3, 0.9, -1.45, 45);" in new_code
    assert len(diags) == 1


def test_clamp_prop_name_digits_do_not_pollute_coords():
    """名字 'prop_006' 里的数字不参与坐标解析（先剥离字符串名参数）。"""
    code = "makeProp('prop_006', 8, 0.5, {y: 0.9});"
    new_code, diags = clamp_three_scene_code_positions(code, BOUNDS)
    assert new_code == "makeProp('prop_006', 1.7, 0.5, {y: 0.9});"
    assert len(diags) == 1


def test_clamp_build_lines_untouched():
    """startScene/loadEnv/makeStage/setCamera 建房与机位行不被改写（loadEnv URL 数字安全）。"""
    code = (
        "startScene('房间');\n"
        "loadEnv('http://localhost:13018/upload/scene/a.glb');\n"
        "makeActor('A', 9, 9);\n"
        "setCamera(0, 1.6, 5, 0, 1, 0, 45);"
    )
    new_code, diags = clamp_three_scene_code_positions(code, BOUNDS)
    lines = new_code.split("\n")
    assert lines[0] == "startScene('房间');"
    assert lines[1] == "loadEnv('http://localhost:13018/upload/scene/a.glb');"
    assert lines[2] == "makeActor('A', 1.7, 2.7);"
    assert lines[3] == "setCamera(0, 1.6, 5, 0, 1, 0, 45);"
    assert len(diags) == 1


def test_clamp_fail_open_on_bad_bounds():
    code = "makeActor('A', 9, 9);"
    for bounds in (None, {}, {"min_x": 1}, {"min_x": "a", "max_x": 2, "min_z": -3, "max_z": 3}):
        new_code, diags = clamp_three_scene_code_positions(code, bounds)
        assert new_code == code
        assert diags == []


def test_clamp_empty_or_none_code():
    assert clamp_three_scene_code_positions("", BOUNDS) == ("", [])
    assert clamp_three_scene_code_positions(None, BOUNDS) == ("", [])


def test_clamp_idempotent():
    code = "makeActor('A', 9, -9);\nmoveActor('B', 0.5, 8);"
    once, diags1 = clamp_three_scene_code_positions(code, BOUNDS)
    twice, diags2 = clamp_three_scene_code_positions(once, BOUNDS)
    assert twice == once
    assert diags2 == []
    assert len(diags1) == 2


def test_clamp_degenerate_room_collapses_to_midpoint():
    """房间过小（margin 内收后区间反转）→ 退化为中线点，不把站位甩到反转端点。"""
    tiny = {"min_x": -0.1, "max_x": 0.1, "min_z": -0.1, "max_z": 0.1}
    new_code, diags = clamp_three_scene_code_positions("makeActor('A', 5, -5);", tiny)
    assert new_code == "makeActor('A', 0, 0);"
    assert "已钳制到 (0.00, 0.00)" in diags[0]["message"]


def test_clamp_moves_outside_bounds_to_insides():
    """moveActor 同样被钳制（多语句从后往前替换，偏移不失效）。"""
    code = "moveActor('A', 9, 0);\nmoveActor('B', -9, 0);"
    new_code, diags = clamp_three_scene_code_positions(code, BOUNDS)
    assert new_code == "moveActor('A', 1.7, 0);\nmoveActor('B', -1.7, 0);"
    assert len(diags) == 2


# ---------------------------------------------------------------------------
# room_bounds_from_spatial_meta：spatial_json.room → XZ 包围盒
# ---------------------------------------------------------------------------

def test_room_bounds_from_spatial_meta_valid():
    meta = {"room": {"width": 4, "depth": 4.5}}
    assert room_bounds_from_spatial_meta(meta) == {
        "min_x": -2.0, "max_x": 2.0, "min_z": -2.25, "max_z": 2.25,
    }
    # JSON 原文形态同样接受
    assert room_bounds_from_spatial_meta('{"room": {"width": 5, "depth": 3}}') == {
        "min_x": -2.5, "max_x": 2.5, "min_z": -1.5, "max_z": 1.5,
    }


def test_room_bounds_from_spatial_meta_invalid_returns_none():
    for meta in (None, {}, {"room": {}}, {"room": {"width": 0, "depth": 3}},
                 {"room": {"width": -4, "depth": 3}},
                 {"room": {"width": "abc", "depth": 3}}, "not json"):
        assert room_bounds_from_spatial_meta(meta) is None


# ---------------------------------------------------------------------------
# 发布终检接线：_load_room_bounds_by_location / _clamp_three_scene_bounds
# ---------------------------------------------------------------------------

def _parsed_shot(db_location_id, code, shot_id="x1"):
    shot = {"shot_id": shot_id, "three_scene_code": code}
    if db_location_id is not None:
        shot["db_location_id"] = db_location_id
    return {"shot_groups": [{"shots": [shot]}]}


def test_load_room_bounds_spatial_json_then_world_fallback(monkeypatch):
    rows = {
        1: SimpleNamespace(spatial_json={"room": {"width": 5, "depth": 3}},
                           three_scene_code=None),
        2: SimpleNamespace(three_scene_code="makeStage('地面', 4, 6, 0, 0, {h: 0.06});"),
        3: SimpleNamespace(spatial_json=None, three_scene_code=None),
    }
    monkeypatch.setattr(
        "model.location.LocationModel.get_by_id", lambda loc_id: rows[int(loc_id)]
    )
    parsed = _parsed_shot(1, "makeActor('A', 0, 0);")
    parsed["shot_groups"][0]["shots"].append(
        {"shot_id": "x2", "db_location_id": 2, "three_scene_code": "makeActor('A', 0, 0);"})
    parsed["shot_groups"][0]["shots"].append(
        {"shot_id": "x3", "db_location_id": 3, "three_scene_code": "makeActor('A', 0, 0);"})
    bounds = _load_room_bounds_by_location(parsed)
    assert bounds[1] == {"min_x": -2.5, "max_x": 2.5, "min_z": -1.5, "max_z": 1.5}
    # 无 spatial_json.room → 回退 world_bounds(three_scene_code)
    assert bounds[2] == world_bounds("makeStage('地面', 4, 6, 0, 0, {h: 0.06});")
    # 两者皆无 → 不入表（钳制守卫 fail-open 跳过）
    assert 3 not in bounds


def test_load_room_bounds_no_location_ids_zero_db(monkeypatch):
    def _boom(loc_id):
        raise AssertionError("无 db_location_id 时不应查库")

    monkeypatch.setattr("model.location.LocationModel.get_by_id", _boom)
    parsed = _parsed_shot(None, "makeActor('A', 9, 9);")
    assert _load_room_bounds_by_location(parsed) == {}
    assert _load_room_bounds_by_location({}) == {}


def test_clamp_three_scene_bounds_rewrites_and_attaches_diagnostics():
    parsed = _parsed_shot(1, "makeActor('A', 9, 9);")
    repaired = _clamp_three_scene_bounds(parsed, {1: BOUNDS})
    assert repaired == 1
    shot = parsed["shot_groups"][0]["shots"][0]
    assert shot["three_scene_code"] == "makeActor('A', 1.7, 2.7);"
    diags = shot["location_diagnostics"]
    assert len(diags) == 1
    assert diags[0]["code"] == "three_code_position_clamped"
    assert diags[0]["severity"] == "warning"


def test_clamp_three_scene_bounds_skips_unbound_shots():
    # 空包围盒表 → 0 且不动代码
    parsed = _parsed_shot(1, "makeActor('A', 9, 9);")
    assert _clamp_three_scene_bounds(parsed, {}) == 0
    assert parsed["shot_groups"][0]["shots"][0]["three_scene_code"] == "makeActor('A', 9, 9);"
    # 无 db_location_id → 跳过
    parsed2 = _parsed_shot(None, "makeActor('A', 9, 9);")
    assert _clamp_three_scene_bounds(parsed2, {1: BOUNDS}) == 0
    # 有 id 但表中无包围盒 → 跳过
    parsed3 = _parsed_shot(7, "makeActor('A', 9, 9);")
    assert _clamp_three_scene_bounds(parsed3, {1: BOUNDS}) == 0


def test_clamp_three_scene_bounds_in_bounds_code_untouched():
    parsed = _parsed_shot(1, "makeActor('A', 1, 2);")
    assert _clamp_three_scene_bounds(parsed, {1: BOUNDS}) == 0
    shot = parsed["shot_groups"][0]["shots"][0]
    assert "location_diagnostics" not in shot


# ---------------------------------------------------------------------------
# 补建链接线：_location_room_bounds（fail-open）
# ---------------------------------------------------------------------------

def test_supplement_location_room_bounds(monkeypatch):
    monkeypatch.setattr(
        "services.storyboard_spatial.shot_three_scene_generate.LocationModel.get_by_id",
        lambda loc_id: SimpleNamespace(
            spatial_json={"room": {"width": 4, "depth": 20}}),
    )
    assert stg._location_room_bounds(4) == {
        "min_x": -2.0, "max_x": 2.0, "min_z": -10.0, "max_z": 10.0,
    }
    # 无 location / 无 spatial_json / 查询失败 → None（钳制跳过，fail-open）
    assert stg._location_room_bounds(None) is None
    assert stg._location_room_bounds(0) is None
    monkeypatch.setattr(
        "services.storyboard_spatial.shot_three_scene_generate.LocationModel.get_by_id",
        lambda loc_id: SimpleNamespace(spatial_json=None),
    )
    assert stg._location_room_bounds(4) is None

    def _boom(loc_id):
        raise RuntimeError("db down")

    monkeypatch.setattr(
        "services.storyboard_spatial.shot_three_scene_generate.LocationModel.get_by_id", _boom
    )
    assert stg._location_room_bounds(4) is None