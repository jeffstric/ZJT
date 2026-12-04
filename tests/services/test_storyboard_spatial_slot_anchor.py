"""分镜 three.js 场景代码「站位-槽位锚定守卫」测试。

覆盖（真机 2026-12-01 故事板8 分镜15/16 案：程婉指派「309门体表面/猫眼
外侧」，代码写在 (1.42, 1.02) 走廊侧墙边；同板分镜18 同槽位 (0.18, 0.92)
正确；分镜15/16/19 把门上布景道具「黄铜猫眼」(prop_001) 抓进程婉手里）：
- 世界 fixture 解析（体块/道具落点/地面-实心分类）
- 触碰类槽位绑定（peephole→猫眼 唯一匹配；多义不绑）
- 期望站位候选（贴门唯一有效点；其余候选被实心体块/地面范围排除）
- 序列修复：偏离锚定（增量 moveActor 带 facing 插 setCamera 前）/
  容差内不动/链上无站位出诊断/链继承正确站位不误伤
- 布景道具抓持撤销：moveProp hold 还原世界落点；makeProp 新定义不碰
- 回看摘要事实行（含 fixture 实测坐标）与补丁后复验
"""
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from services.storyboard_spatial.three_slot_anchor import (
    collect_slot_bindings,
    expected_anchor_candidates,
    parse_world_fixtures,
    repair_fixture_holds,
    repair_slot_anchor_sequence,
    resolve_slot_binding,
    slot_anchor_fact_lines,
    verify_slot_anchor_conflicts,
)

# 简化版「309门前」世界（结构同 location 8 真实世界）：走廊 + 端墙 +
# 朱红防盗门 + 门框 + 黄铜猫眼/发黄胶带/门把手。
WORLD_309_DOOR = """
startScene("309门前");
makeStage('走廊地面', 4.0, 3.0, 0, 0, {h: 0.02, color: 0x6b6b6b});
makeStage('端墙', 4.0, 0.2, 0, 1.5, {h: 2.8, y: 0, color: 0x9a9a92});
makeStage('左墙', 0.2, 3.0, 1.9, 0, {h: 2.8, y: 0, color: 0x8f8f87});
makeStage('右墙', 0.2, 3.0, -1.9, 0, {h: 2.8, y: 0, color: 0x8f8f87});
makeStage('门框左', 0.12, 0.25, 0.62, 1.38, {h: 2.1, y: 0, color: 0x5a1a12});
makeStage('门框右', 0.12, 0.25, -0.62, 1.38, {h: 2.1, y: 0, color: 0x5a1a12});
makeStage('门楣', 1.36, 0.25, 0, 1.38, {h: 0.15, y: 2.1, color: 0x5a1a12});
makeStage('朱红防盗门', 1.12, 0.08, 0, 1.32, {h: 2.05, y: 0, color: 0x7a1f16});
makeProp('黄铜猫眼', 0.18, 1.28, {id: 'prop_001', y: 1.55, build: function (group) {
  group.add(new THREE.Mesh(new THREE.CylinderGeometry(0.035, 0.035, 0.02, 16), new THREE.MeshLambertMaterial({ color: 0xb08d3a })));
}});
makeProp('发黄胶带', 0.18, 1.27, {id: 'prop_002', y: 1.55, build: function (group) {
  group.add(new THREE.Mesh(new THREE.BoxGeometry(0.09, 0.09, 0.005), new THREE.MeshLambertMaterial({ color: 0xc9b06a })));
}});
makeProp('门把手', -0.32, 1.28, {id: 'prop_003', y: 1.05, build: function (group) {
  group.add(new THREE.Mesh(new THREE.CylinderGeometry(0.03, 0.03, 0.06, 12), new THREE.MeshLambertMaterial({ color: 0x8a6a2a })));
}});
setAnchor('default', 0.000, 1.500, -0.400, 0.000, 1.200, 1.300, 45.0);
"""

SPATIAL_WORLD = {
    "space_units": [
        {
            "space_unit_id": "space_unit:309门前",
            "name": "309门前",
            "containers": [
                {
                    "container_id": "container:309_door_face",
                    "name": "309门体表面",
                    "slots": [
                        {"slot_id": "door_surface", "label": "门面"},
                        {"slot_id": "peephole", "label": "猫眼外侧"},
                    ],
                },
                {
                    "container_id": "container:309_door_front_area",
                    "name": "309门前区域",
                    "slots": [{"slot_id": "door_front", "label": "门前站位"}],
                },
            ],
        },
    ],
}


def _layout_peephole(visibility="visible", name="程婉"):
    """程婉指派 309门体表面/猫眼外侧 的布局。"""
    return {
        "containers": [
            {
                "name": "309门体表面",
                "container_id": "container:309_door_face",
                "space_unit_id": "space_unit:309门前",
                "slots": [
                    {
                        "name": name,
                        "slot_id": "peephole",
                        "container_id": "container:309_door_face",
                        "space_unit_id": "space_unit:309门前",
                        "entity_type": "character",
                        "character_id": "char_001",
                        "visibility": visibility,
                        "pose": "右手手机压在猫眼上",
                    },
                ],
            },
        ],
    }


def _fixtures():
    return parse_world_fixtures(WORLD_309_DOOR)


# ----------------------------- fixture 解析 -----------------------------

def test_parse_world_fixtures_stage_prop_floor_classification():
    parsed = _fixtures()
    names = {f["name"] for f in parsed["fixtures"]}
    assert {"朱红防盗门", "门框左", "走廊地面", "黄铜猫眼", "门把手"} <= names
    # 世界道具落点按 id 索引（布景固定件抓持撤销的数据源）
    assert parsed["prop_points"]["prop_001"] == (0.18, 1.28, 1.55)
    # 地面（h<0.45）与实心体块分类
    floor_names = {f["name"] for f in parsed["floors"]}
    assert "走廊地面" in floor_names
    assert "朱红防盗门" not in floor_names


# ----------------------------- 槽位绑定 -----------------------------

def test_peephole_slot_binds_unique_cat_eye_fixture():
    parsed = _fixtures()
    labels = {"container:309_door_face": {}}
    slot = _layout_peephole()["containers"][0]["slots"][0]
    from services.storyboard_spatial.three_slot_anchor import _world_slot_labels
    world_labels = _world_slot_labels(SPATIAL_WORLD)
    binding = resolve_slot_binding(
        slot, "309门体表面", world_labels, parsed["fixtures"])
    assert binding is not None
    assert binding["fixture"]["name"] == "黄铜猫眼"
    assert binding["kind"] == "touch"
    assert binding["label"] == "猫眼外侧"


def test_ambiguous_fixture_match_binds_nothing():
    """世界里有两个「猫眼」时唯一匹配不成立（fail-open，不误挪）。"""
    world = WORLD_309_DOOR + (
        "makeProp('备用猫眼', 0.5, 1.28, {id: 'prop_009', y: 1.55, build: function (group) {\n"
        "  group.add(new THREE.Mesh(new THREE.SphereGeometry(0.03, 8, 6), new THREE.MeshLambertMaterial({ color: 0xb08d3a })));\n"
        "}});"
    )
    parsed = parse_world_fixtures(world)
    slot = _layout_peephole()["containers"][0]["slots"][0]
    binding = resolve_slot_binding(slot, "309门体表面", {}, parsed["fixtures"])
    assert binding is None


def test_generic_front_area_slot_binds_nothing():
    """泛容器（门前区域）不在触碰类规则内，不绑定。"""
    parsed = _fixtures()
    layout = {
        "containers": [
            {
                "name": "309门前区域",
                "container_id": "container:309_door_front_area",
                "slots": [
                    {
                        "name": "韩露",
                        "slot_id": "door_front",
                        "container_id": "container:309_door_front_area",
                        "entity_type": "character",
                        "character_id": "char_005",
                        "visibility": "visible",
                    },
                ],
            },
        ],
    }
    bindings = collect_slot_bindings(layout, SPATIAL_WORLD, parsed["fixtures"])
    assert len(bindings) == 1
    assert bindings[0]["binding"] is None


# ----------------------------- 期望候选 -----------------------------

def test_expected_candidates_only_front_of_door_is_walkable():
    """猫眼贴靠点：门内（墙外）/门框内/门板内均被排除，只剩走廊一侧。"""
    parsed = _fixtures()
    binding = {
        "fixture": next(f for f in parsed["fixtures"] if f["name"] == "黄铜猫眼"),
        "kind": "touch",
    }
    candidates = expected_anchor_candidates(
        binding, parsed["floors"], parsed["solids"])
    assert len(candidates) == 1
    x, z = candidates[0]
    assert x == 0.18
    assert 0.8 < z < 0.95  # 猫眼 z=1.28 前 TOUCH_REACH 处


# ----------------------------- 序列修复 -----------------------------

def test_repair_anchors_actor_written_away_from_peephole():
    """真机案复现：程婉写飞（1.42, 1.02）→ 挪回猫眼前（增量 moveActor）。"""
    items = [
        {
            "code": (
                "moveActor('程婉', 1.42, 1.02, {facing: 0});\n"
                "setCamera(1.28, 1.68, 0.86, 0.12, 1.5, 1.1, 45);"
            ),
            "spatial_layout": _layout_peephole(),
            "shot_ref": "镜15",
        },
    ]
    results = repair_slot_anchor_sequence(
        items, world_code=WORLD_309_DOOR,
        seed_codes=[WORLD_309_DOOR], spatial_world=SPATIAL_WORLD,
    )
    assert results[0]["changed"]
    code = results[0]["code"]
    assert "moveActor('程婉', 0.18, 0.86, {facing: 0});" in code
    # 增量插在 setCamera 前
    assert code.index("moveActor('程婉', 0.18") < code.index("setCamera(")


def test_repair_rewrites_last_actor_call_without_adding_duplicate_lines():
    """碰撞↔锚定互搏回归：本镜已有多条 moveActor 时只改写最后一条，不新增行。

    此前每轮在 setCamera 前插入一条新 moveActor，故事板8 分镜220/221 因此
    累积 10+ 条重复旧坐标。行数必须恒定，终态仍锚定到猫眼。
    """
    code = (
        "moveActor('程婉', 0.18, 0.86, {facing: 0});\n"
        "moveActor('程婉', 0.2, 0.31, {facing: 0});\n"
        "setCamera(1.28, 1.68, 0.86, 0.12, 1.5, 1.1, 45);"
    )
    items = [{"code": code, "spatial_layout": _layout_peephole(), "shot_ref": "镜221"}]
    results = repair_slot_anchor_sequence(
        items, world_code=WORLD_309_DOOR,
        seed_codes=[WORLD_309_DOOR], spatial_world=SPATIAL_WORLD,
    )
    assert results[0]["changed"]
    repaired = results[0]["code"]
    assert len(repaired.splitlines()) == len(code.splitlines()) == 3
    assert repaired.count("moveActor('程婉'") == 2
    assert repaired.splitlines()[-2] == "moveActor('程婉', 0.18, 0.86, {facing: 0});"


def test_repair_inserts_when_actor_only_exists_from_previous_shot():
    """角色站位来自前镜、本镜没有 actor 调用：仍在本镜 setCamera 前插入增量。"""
    items = [
        {
            "code": (
                "moveActor('程婉', 1.42, 1.02, {facing: 0});\n"
                "setCamera(1.28, 1.68, 0.86, 0.12, 1.5, 1.1, 45);"
            ),
            "spatial_layout": {},
            "shot_ref": "前镜",
        },
        {
            "code": "setCamera(1.28, 1.68, 0.86, 0.12, 1.5, 1.1, 45);",
            "spatial_layout": _layout_peephole(),
            "shot_ref": "本镜",
        },
    ]
    results = repair_slot_anchor_sequence(
        items, world_code=WORLD_309_DOOR,
        seed_codes=[WORLD_309_DOOR], spatial_world=SPATIAL_WORLD,
    )
    assert not results[0]["changed"]
    assert results[1]["changed"]
    assert results[1]["code"].count("moveActor('程婉'") == 1
    assert "moveActor('程婉', 0.18, 0.86" in results[1]["code"]


def test_repair_skips_actor_already_at_peephole():
    """容差内不动（同板分镜18 的正确站位 (0.18, 0.92) 不被误修）。"""
    items = [
        {
            "code": (
                "makeActor('程婉', 0.18, 0.92, {facing: 0});\n"
                "setCamera(1.28, 1.68, 0.86, 0.12, 1.5, 1.1, 45);"
            ),
            "spatial_layout": _layout_peephole(),
            "shot_ref": "镜17",
        },
    ]
    results = repair_slot_anchor_sequence(
        items, world_code=WORLD_309_DOOR,
        seed_codes=[WORLD_309_DOOR], spatial_world=SPATIAL_WORLD,
    )
    assert not results[0]["changed"]
    assert results[0]["code"] == items[0]["code"]


def test_repair_skips_offscreen_slot():
    """画外连续性槽位不参与锚定（只在场可见角色才必须贴着装置）。"""
    items = [
        {
            "code": (
                "moveActor('程婉', 1.42, 1.02, {facing: 0});\n"
                "setCamera(1.28, 1.68, 0.86, 0.12, 1.5, 1.1, 45);"
            ),
            "spatial_layout": _layout_peephole(visibility="offscreen_continuity"),
            "shot_ref": "镜X",
        },
    ]
    results = repair_slot_anchor_sequence(
        items, world_code=WORLD_309_DOOR,
        seed_codes=[WORLD_309_DOOR], spatial_world=SPATIAL_WORLD,
    )
    assert not results[0]["changed"]


def test_repair_warns_actor_missing_from_chain():
    """链上没有站位语句的可见指派角色：出诊断，不改代码。"""
    items = [
        {
            "code": "setCamera(1.28, 1.68, 0.86, 0.12, 1.5, 1.1, 45);",
            "spatial_layout": _layout_peephole(),
            "shot_ref": "镜Y",
        },
    ]
    results = repair_slot_anchor_sequence(
        items, world_code=WORLD_309_DOOR,
        seed_codes=[WORLD_309_DOOR], spatial_world=SPATIAL_WORLD,
    )
    assert not results[0]["changed"]
    assert any("链上没有其站位语句" in d["message"] for d in results[0]["diagnostics"])


def test_repair_chain_carry_does_not_repair_next_shot():
    """前镜锚定的站位被后镜继承时，后镜不再重复挪动（幂等/不动点）。"""
    items = [
        {
            "code": (
                "moveActor('程婉', 1.42, 1.02, {facing: 0});\n"
                "setCamera(1.28, 1.68, 0.86, 0.12, 1.5, 1.1, 45);"
            ),
            "spatial_layout": _layout_peephole(),
            "shot_ref": "镜15",
        },
        {
            "code": (
                "moveActor('韩露', 0.75, 0.55, {facing: 57});\n"
                "setCamera(1.72, 1.55, -1.28, 0.75, 1.42, 0.8, 45);"
            ),
            "spatial_layout": _layout_peephole(),
            "shot_ref": "镜16",
        },
    ]
    results = repair_slot_anchor_sequence(
        items, world_code=WORLD_309_DOOR,
        seed_codes=[WORLD_309_DOOR], spatial_world=SPATIAL_WORLD,
    )
    assert results[0]["changed"]
    assert not results[1]["changed"]


def test_repair_fail_open_without_world():
    results = repair_slot_anchor_sequence(
        [{"code": "setCamera(0,1,0,0,1,0,45);", "spatial_layout": _layout_peephole(), "shot_ref": "s"}],
        world_code="",
    )
    assert not results[0]["changed"]


# ----------------------------- 布景道具抓持撤销 -----------------------------

def test_fixture_hold_move_prop_restored():
    """真机案：moveProp 把世界布景「黄铜猫眼」(prop_001) 抓进程婉手里。"""
    code = (
        "moveActor('程婉', 0.18, 0.86, {facing: 0});\n"
        "moveProp('prop_001', 0.02, 1.42, {y: 1.62, hold: '程婉', hand: 'right'});\n"
        "setCamera(1.28, 1.68, 0.86, 0.12, 1.5, 1.1, 45);"
    )
    parsed = _fixtures()
    new_code, messages = repair_fixture_holds(code, parsed["prop_points"])
    assert new_code != code
    assert "moveProp('prop_001', 0.18, 1.28, {y: 1.55});" in new_code
    assert "hold" not in new_code.split("setCamera")[0].split("prop_001")[-1]
    assert any("布景固定件" in m for m in messages)


def test_fixture_hold_make_prop_definition_untouched():
    """makeProp 新定义（哪怕 id 与世界固定件撞名）不撤销——那是新道具。"""
    code = (
        "makeProp('手机', 0.02, 1.42, {id: 'prop_001', y: 1.5, hold: '程婉', hand: 'right', "
        "build: function (group) {\n"
        "  group.add(new THREE.Mesh(new THREE.BoxGeometry(0.07, 0.14, 0.008), new THREE.MeshLambertMaterial({ color: 0x333333 })));\n"
        "}});"
    )
    parsed = _fixtures()
    new_code, messages = repair_fixture_holds(code, parsed["prop_points"])
    assert new_code == code
    assert messages == []


# ----------------------------- 摘要事实与复验 -----------------------------

def test_fact_lines_include_binding_with_fixture_coordinates():
    lines = slot_anchor_fact_lines(
        _layout_peephole(), SPATIAL_WORLD, WORLD_309_DOOR)
    assert len(lines) == 1
    assert "程婉" in lines[0]
    assert "猫眼外侧" in lines[0]
    assert "黄铜猫眼(0.18, 1.28)" in lines[0]


def test_verify_conflicts_reports_deviation_and_missing():
    layout = _layout_peephole()
    conflicts = verify_slot_anchor_conflicts(
        [( {"shot_id": 15, "spatial_layout": layout}, {"程婉": {"x": 1.42, "z": 1.02}} )],
        world_code=WORLD_309_DOOR, spatial_world=SPATIAL_WORLD,
    )
    assert len(conflicts) == 1
    assert conflicts[0]["name"] == "程婉"
    assert conflicts[0]["distance"] is not None and conflicts[0]["distance"] > 0.45

    conflicts = verify_slot_anchor_conflicts(
        [( {"shot_id": 16, "spatial_layout": layout}, {} )],
        world_code=WORLD_309_DOOR, spatial_world=SPATIAL_WORLD,
    )
    assert conflicts[0]["distance"] is None
