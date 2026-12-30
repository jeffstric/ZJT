# -*- coding: utf-8 -*-
"""GLB 场景参照物锚定守卫单测（glb_object_anchor）。

真机背景（2026-12-20 画布工作流 14 分镜 1–2）：拆分提示词带着 GLB 房间
5.02×4.5m、「顶部卷帘门」在 z=-2.17 的世界坐标元数据，模型仍把「站在半落铁卷闸
下」的李健明摆到 (0, 2.6)——出了房间，还在卷帘门的相反一侧。越界钳制只能拉回
房间内（z=1.95），修不了「点名了参照物却站反」。

约定：模型在 makeActor/moveActor 的 options 里写 near: '<元数据清单里的物体名>'，
服务端只校验声明与坐标是否自洽——离所点名的物体占地超过 2.5 米视为写反/写飞，
吸附到物体旁；房间摆反（吸附前后分居房间中心两侧）时朝向沿该轴镜像。

守护点：
- 清单解析（原文 JSON / 已归一 / 脏数据 fail-open）；
- 事故形态吸附 + 朝向镜像；已在参照物旁不动；
- 物体不在清单 / 匹配到多件 / near 未加引号 → 只告警不动坐标；
- 归一后精确匹配与唯一包含匹配（「卷帘门」↔「顶部卷帘门」）；
- 吸附落点几何：沿偏得更远的轴、落在角色当前一侧、该侧出房间才翻到另一侧、
  旋转物件按其局部坐标、贴地薄物件站到它上面；
- 每个角色只看最后一次调用；其余 options 与机位原样保留；幂等；角色名带数字；
- 遵守率统计；提示词条款。
"""
import json
import math
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest

from config.three_scene_constants import ThreeObjectAnchorConstants as C
from services.storyboard_spatial import glb_object_anchor as anchor
from services.storyboard_spatial.three_collision import parse_actor_positions

# 场景 8「莲记云吞面店」GLB 元数据缩样（原点=地板中心）
DOOR = {"name": "顶部卷帘门", "type": "door", "position": [0.0, 1.25, -2.17],
        "size": [3.0, 2.5, 0.16], "rotation_y": 0, "color": "#888888"}
TABLE = {"name": "方形木桌", "type": "table", "position": [0.6, 0.4, 0.5],
         "size": [1.2, 0.8, 1.2], "rotation_y": 0, "color": "#aa7711"}
RUG = {"name": "门口地垫", "type": "rug", "position": [0.0, 0.01, -1.5],
       "size": [1.6, 0.02, 0.9], "rotation_y": 0, "color": "#553322"}
SPATIAL_META = {"room": {"width": 5.02, "depth": 4.5, "height": 3.2},
                "objects": [DOOR, TABLE, RUG]}
ROOM = {"min_x": -2.51, "max_x": 2.51, "min_z": -2.25, "max_z": 2.25}
OBJECTS = anchor.anchor_objects_from_spatial_meta(SPATIAL_META)
CAMERA = "setCamera(0, 1.5, 3.2, 0, 1.1, 0, 45);"


def _codes(diags):
    return [diag["code"] for diag in diags]


# ---------------------------------------------------------------------------
# 清单解析
# ---------------------------------------------------------------------------

def test_anchor_objects_come_from_spatial_meta_with_footprint_and_floor_flag():
    by_name = {obj["name"]: obj for obj in OBJECTS}

    assert by_name["顶部卷帘门"] == {
        "name": "顶部卷帘门", "key": "顶部卷帘门", "x": 0.0, "z": -2.17,
        "w": 3.0, "d": 0.16, "rot": 0.0, "floor": False,
    }
    assert by_name["门口地垫"]["floor"] is True          # 贴地薄物件：站到它上面
    assert by_name["方形木桌"]["floor"] is False
    # location.spatial_json 落库原文（JSON 字符串）与已归一结果同口径
    assert anchor.anchor_objects_from_spatial_meta(json.dumps(SPATIAL_META)) == OBJECTS


def test_anchor_objects_skip_bad_items_and_fail_open():
    meta = {
        "room": {"width": 5, "depth": 4, "height": 3},
        "objects": [
            {"name": "零尺寸柜", "position": [1, 0.5, 1], "size": [0, 1, 1]},
            {"name": "缺坐标", "size": [1, 1, 1]},
            "not-a-dict",
            {"name": "木柜", "position": [1, 0.5, 1], "size": [1, 1, 1]},
        ],
    }

    assert [obj["name"] for obj in anchor.anchor_objects_from_spatial_meta(meta)] == ["木柜"]
    assert anchor.anchor_objects_from_spatial_meta("not json") == []
    assert anchor.anchor_objects_from_spatial_meta(None) == []


# ---------------------------------------------------------------------------
# 事故形态与「不动」的边界
# ---------------------------------------------------------------------------

def test_incident_actor_declared_near_door_but_placed_opposite_side_is_snapped_and_mirrored():
    code = (
        "startScene('莲记云吞面店');\n"
        "loadEnv('http://localhost:13018/upload/scene/glb/scene_glb_x.glb');\n"
        "makeActor('李健明', 0.0, 2.6, {facing: 180, pose: 1, near: '顶部卷帘门'});\n"
        "makeActor('何秀莲', 0.8, 0.2, {facing: 0, pose: 2});\n" + CAMERA
    )

    new_code, diags = anchor.snap_code_actor_anchors(code, OBJECTS, room=ROOM)

    # 卷帘门在 z=-2.17（房间北侧）：人挪到门内侧 0.5 米处；模型按「门在南墙」写的
    # 「背朝门、面向房间」(facing 180) 沿南北轴镜像成面向房间 (facing 0)
    assert "makeActor('李健明', 0, -1.59, {facing: 0, pose: 1, near: '顶部卷帘门'});" in new_code
    # 其余行（机位、另一角色、场景构建）逐字节不变
    for line in code.split("\n")[:2] + code.split("\n")[3:]:
        assert line in new_code
    assert _codes(diags) == [
        anchor.DIAG_SNAPPED, anchor.DIAG_FACING_MIRRORED,
    ]
    assert all(diag["severity"] == "warning" for diag in diags)
    assert "顶部卷帘门" in diags[0]["message"] and "(0, 2.6)" in diags[0]["message"]
    assert "南北" in diags[1]["message"] and "180°" in diags[1]["message"] and "0°" in diags[1]["message"]


def test_actor_already_next_to_declared_object_is_left_alone():
    code = "makeActor('李健明', 0.5, -1.4, {facing: 0, pose: 1, near: '顶部卷帘门'});\n" + CAMERA

    assert anchor.snap_code_actor_anchors(code, OBJECTS, room=ROOM) == (code, [])


def test_threshold_is_distance_to_footprint_not_to_center():
    near_edge = "makeActor('李健明', 0.5, 0.3, {facing: 180, near: '顶部卷帘门'});\n" + CAMERA
    past_edge = "makeActor('李健明', 0.5, 0.6, {facing: 180, near: '顶部卷帘门'});\n" + CAMERA

    # 离门占地 2.39 米（不到 2.5）→ 不动
    assert anchor.snap_code_actor_anchors(near_edge, OBJECTS, room=ROOM) == (near_edge, [])
    # 离门占地 2.69 米 → 吸附；起点越过房间中心 0.6 米 → 判为房间摆反，朝向镜像
    new_code, diags = anchor.snap_code_actor_anchors(past_edge, OBJECTS, room=ROOM)
    assert "makeActor('李健明', 0.5, -1.59, {facing: 0, near: '顶部卷帘门'});" in new_code
    assert _codes(diags) == [anchor.DIAG_SNAPPED, anchor.DIAG_FACING_MIRRORED]


def test_without_near_declaration_nothing_moves():
    code = "makeActor('李健明', 0.0, 2.6, {facing: 180, pose: 1});\n" + CAMERA

    assert anchor.snap_code_actor_anchors(code, OBJECTS, room=ROOM) == (code, [])
    # 场景没有元数据物体 / 没有代码 → fail-open
    assert anchor.snap_code_actor_anchors(code, [], room=ROOM) == (code, [])
    assert anchor.snap_code_actor_anchors("", OBJECTS, room=ROOM) == ("", [])
    assert anchor.snap_code_actor_anchors(None, OBJECTS, room=ROOM) == ("", [])


def test_snap_is_idempotent():
    code = "makeActor('李健明', 0.0, 2.6, {facing: 180, pose: 1, near: '顶部卷帘门'});\n" + CAMERA

    once, _ = anchor.snap_code_actor_anchors(code, OBJECTS, room=ROOM)
    twice, diags = anchor.snap_code_actor_anchors(once, OBJECTS, room=ROOM)

    assert twice == once and diags == []


# ---------------------------------------------------------------------------
# 点名对不上：只告警
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("declared", ["铁卷闸", "木门"])
def test_declared_object_missing_from_meta_only_warns(declared):
    code = f"makeActor('李健明', 0.5, 0.2, {{facing: 180, near: '{declared}'}});\n" + CAMERA

    new_code, diags = anchor.snap_code_actor_anchors(code, OBJECTS, room=ROOM)

    assert new_code == code
    assert _codes(diags) == [anchor.DIAG_UNRESOLVED]
    assert f"「{declared}」不在场景元数据清单里" in diags[0]["message"]


@pytest.mark.parametrize(
    "names, declared",
    [
        (["左侧木门", "右侧木门"], "木门"),   # 唯一包含匹配不成立
        (["左侧木门", "右侧木门"], "门"),
        (["木门", "木门"], "木门"),           # 归一后精确匹配到两件
    ],
)
def test_declared_object_matching_more_than_one_only_warns(names, declared):
    objects = anchor.anchor_objects_from_spatial_meta({
        "objects": [
            {"name": name, "position": [1.0, 1.0, 0.0], "size": [1.0, 2.0, 0.1]}
            for name in names
        ],
    })
    code = f"makeActor('李健明', -2.0, 0.0, {{facing: 90, near: '{declared}'}});\n" + CAMERA

    new_code, diags = anchor.snap_code_actor_anchors(code, objects, room=ROOM)

    assert new_code == code
    assert _codes(diags) == [anchor.DIAG_UNRESOLVED]
    assert "不止一件" in diags[0]["message"]


def test_declared_name_matched_by_unique_containment():
    code = "makeActor('李健明', 0.5, 0.8, {facing: 180, near: '卷帘门'});\n" + CAMERA

    new_code, diags = anchor.snap_code_actor_anchors(code, OBJECTS, room=ROOM)

    assert "makeActor('李健明', 0.5, -1.59, {facing: 0, near: '卷帘门'});" in new_code
    assert _codes(diags) == [anchor.DIAG_SNAPPED, anchor.DIAG_FACING_MIRRORED]
    assert "顶部卷帘门" in diags[0]["message"]


def test_unquoted_near_value_only_warns():
    code = "makeActor('李健明', 0.0, 2.6, {facing: 180, near: 顶部卷帘门});\n" + CAMERA

    new_code, diags = anchor.snap_code_actor_anchors(code, OBJECTS, room=ROOM)

    assert new_code == code
    assert _codes(diags) == [anchor.DIAG_UNRESOLVED]
    assert "不是引号包裹的物体名" in diags[0]["message"]


# ---------------------------------------------------------------------------
# 吸附落点几何
# ---------------------------------------------------------------------------

def test_snaps_along_the_axis_the_actor_is_further_off_and_keeps_facing_on_same_side():
    code = "makeActor('李健明', -2.8, 0.2, {facing: 90, pose: 1, near: '方形木桌'});\n" + CAMERA

    new_code, diags = anchor.snap_code_actor_anchors(code, OBJECTS, room=ROOM)

    # 方桌在 (0.6, 0.5)：人被摆进西墙（离桌占地 2.8 米）→ 落到桌子西侧 0.5 米、
    # 进深对齐；仍在桌子西侧，朝向不动
    assert "makeActor('李健明', -0.5, 0.2, {facing: 90, pose: 1, near: '方形木桌'});" in new_code
    assert _codes(diags) == [anchor.DIAG_SNAPPED]


def test_stays_on_the_actor_side_of_the_object_unless_that_side_leaves_the_room():
    # 人被摆到卷帘门外侧很远（房间外 z=-5.0，离门占地 2.75 米）
    beyond_door = "makeActor('李健明', 0.0, -5.0, {facing: 0, near: '顶部卷帘门'});\n" + CAMERA

    # 人所在的外侧落点 z=-2.75 出房间 → 翻到房间内侧
    new_code, diags = anchor.snap_code_actor_anchors(beyond_door, OBJECTS, room=ROOM)
    assert "makeActor('李健明', 0, -1.59, {facing: 0, near: '顶部卷帘门'});" in new_code
    assert _codes(diags) == [anchor.DIAG_SNAPPED]

    # 房间范围未知：不判出界，保持角色所在的那一侧
    new_code, _ = anchor.snap_code_actor_anchors(beyond_door, OBJECTS, room=None)
    assert "makeActor('李健明', 0, -2.75, {facing: 0, near: '顶部卷帘门'});" in new_code


def test_rotated_object_snaps_in_its_local_frame_and_mirrors_facing_on_x_axis():
    # 东墙上的木门：绕 Y 轴 90°，局部 x（宽 3 米）顺世界 -Z 铺开、局部 z（厚 0.16）朝 +X
    objects = anchor.anchor_objects_from_spatial_meta({
        "objects": [{"name": "东侧木门", "position": [2.4, 1.25, 0.0],
                     "size": [3.0, 2.5, 0.16], "rotation_y": math.pi / 2}],
    })
    code = "makeActor('李健明', -2.2, 0.3, {facing: 90, pose: 1, near: '东侧木门'});\n" + CAMERA

    new_code, diags = anchor.snap_code_actor_anchors(code, objects, room=ROOM)

    # 落到门内侧（西侧）0.5 米处；模型按「门在西墙」写的「面向房间」(facing 90)
    # 沿东西轴镜像成 270
    assert "makeActor('李健明', 1.82, 0.3, {facing: 270, pose: 1, near: '东侧木门'});" in new_code
    assert _codes(diags) == [anchor.DIAG_SNAPPED, anchor.DIAG_FACING_MIRRORED]
    assert "东西" in diags[1]["message"]


def test_floor_object_snaps_onto_it_and_never_mirrors_facing():
    code = "makeActor('李健明', 2.3, 2.2, {facing: 180, near: '门口地垫'});\n" + CAMERA

    new_code, diags = anchor.snap_code_actor_anchors(code, OBJECTS, room=ROOM)

    # 「站在地垫上」= 站进地垫占地里离角色最近的点；地垫没有「背面」，朝向不动
    assert "makeActor('李健明', 0.8, -1.05, {facing: 180, near: '门口地垫'});" in new_code
    assert _codes(diags) == [anchor.DIAG_SNAPPED]


@pytest.mark.parametrize("declared", ["顶部卷帘门", "方形木桌", "门口地垫"])
def test_snapped_position_stays_inside_the_room(declared):
    margin = C.ROOM_EDGE_MARGIN_METERS
    for x in (-3.0, -1.0, 0.0, 1.0, 3.0):
        for z in (-3.0, -1.0, 0.0, 1.0, 3.0):
            code = f"makeActor('李健明', {x}, {z}, {{facing: 45, near: '{declared}'}});\n" + CAMERA
            new_code, _ = anchor.snap_code_actor_anchors(code, OBJECTS, room=ROOM)
            nx, nz = parse_actor_positions(new_code)["李健明"]
            if (nx, nz) == (x, z):
                continue   # 离占地不到 2 米：不动，出没出房间交给随后的越界钳制
            assert ROOM["min_x"] + margin - 0.01 <= nx <= ROOM["max_x"] - margin + 0.01, (declared, x, z)
            assert ROOM["min_z"] + margin - 0.01 <= nz <= ROOM["max_z"] - margin + 0.01, (declared, x, z)
            assert "-0," not in new_code


# ---------------------------------------------------------------------------
# 调用语义与写回
# ---------------------------------------------------------------------------

def test_only_the_last_call_of_each_actor_is_validated():
    # 声明之后还有别的走位：模型另有意图，不动
    walked_away = (
        "makeActor('李健明', 0.0, 2.6, {facing: 180, near: '顶部卷帘门'});\n"
        "moveActor('李健明', 0.3, 0.4, {facing: 90});\n" + CAMERA
    )
    assert anchor.snap_code_actor_anchors(walked_away, OBJECTS, room=ROOM) == (walked_away, [])

    # 最后一次调用带声明：只改写这一次，更早的调用与其他角色原样保留
    declared_on_move = (
        "makeActor('李健明', 0.0, 2.6, {facing: 180});\n"
        "moveActor('李健明', 0.0, 2.6, {facing: 180, near: '顶部卷帘门'});\n"
        "makeActor('何秀莲', 0.8, 0.2, {facing: 0, near: '不存在的柜子'});\n" + CAMERA
    )
    new_code, diags = anchor.snap_code_actor_anchors(declared_on_move, OBJECTS, room=ROOM)
    assert "makeActor('李健明', 0.0, 2.6, {facing: 180});\n" in new_code
    assert "moveActor('李健明', 0, -1.59, {facing: 0, near: '顶部卷帘门'});" in new_code
    assert "makeActor('何秀莲', 0.8, 0.2, {facing: 0, near: '不存在的柜子'});" in new_code
    assert _codes(diags) == [
        anchor.DIAG_SNAPPED, anchor.DIAG_FACING_MIRRORED, anchor.DIAG_UNRESOLVED,
    ]


def test_rewrite_keeps_other_options_and_camera_line():
    code = (
        "makeActor('李健明', 0.0, 2.6, {speed: 1.5, facing: 180, pose: 0.62, near: '顶部卷帘门'});\n"
        "setCamera(0.5, 1.6, -3.1, 0, 1.12, 0, 40);"
    )

    new_code, _ = anchor.snap_code_actor_anchors(code, OBJECTS, room=ROOM)

    assert new_code == (
        "makeActor('李健明', 0, -1.59, {speed: 1.5, facing: 0, pose: 0.62, near: '顶部卷帘门'});\n"
        "setCamera(0.5, 1.6, -3.1, 0, 1.12, 0, 40);"
    )


def test_actor_name_with_digits_is_not_mistaken_for_coordinates():
    code = "makeActor('警察2', 0.0, 2.6, {facing: 180, near: '顶部卷帘门'});\n" + CAMERA

    new_code, _ = anchor.snap_code_actor_anchors(code, OBJECTS, room=ROOM)

    assert "makeActor('警察2', 0, -1.59, {facing: 0, near: '顶部卷帘门'});" in new_code


def test_stats_count_actor_calls_and_near_declarations():
    code = (
        "makeActor('李健明', 0.5, -1.4, {facing: 0, near: '顶部卷帘门'});\n"
        "makeActor('何秀莲', 0.8, 0.2, {facing: 0});\n"
        "makeProp('雨伞', 1.0, 1.0, {id: 'prop_001'});\n" + CAMERA
    )
    stats = {}

    anchor.snap_code_actor_anchors(code, OBJECTS, room=ROOM, stats=stats)

    assert stats == {"calls": 2, "declared": 1}


# ---------------------------------------------------------------------------
# 提示词条款
# ---------------------------------------------------------------------------

def test_anchor_clause_states_the_near_convention_and_the_same_thresholds():
    clause = anchor.build_glb_anchor_clause()

    assert "near: '<物体名>'" in clause
    assert "makeActor/moveActor" in clause
    assert f"约 {C.ANCHOR_REACH_METERS:g} 米" in clause
    assert f"超过 {C.MAX_ANCHOR_DISTANCE_METERS:g} 米会被移到物体旁" in clause
    # 没有参照依据的角色不写 near；清单里的固定件不另造道具
    assert "不要写 near" in clause
    assert "makeProp" in clause
