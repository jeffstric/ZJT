"""three.js 场景转换与空间一致性审计单测。

实现为社区确定性模块 services/storyboard_spatial/three_scene.py（唯一真源，
社区版/企业版行为一致，不进 edition 分发）；测试直接导入该模块与 facade
导出，任何版本环境都执行（含 Community CI）。
"""
import copy
import unittest

from services.storyboard_spatial.three_scene import (
    audit_spatial_layout,
    build_three_scene,
)


def _cabin_layout():
    """双座位车舱 + 车外左前方机位（与 prompt schema 示例同构）。"""
    return {
        "schema_version": 2,
        "space_unit_refs": ["space_prop_001_cabin"],
        "camera_pose": {
            "space_unit_id": "space_prop_001_cabin",
            "eye": {"x": 0.0, "y": -0.8, "z": 0.6},
            "target": {"x": 0.3, "y": 0.45, "z": 0.35},
            "up": {"x": 0, "y": 0, "z": 1},
            "fov": "medium",
        },
        "containers": [
            {
                "container_type": "prop",
                "prop_id": "prop_001",
                "name": "泡泡蒸汽车",
                "slots": [
                    {
                        "space_unit_id": "space_prop_001_cabin",
                        "slot_id": "front_left_seat",
                        "position_3d": {"x": -0.55, "y": 0.45, "z": 0.25},
                        "screen_position": "画面左侧",
                        "occupant_type": "character",
                        "character_id": "char_001",
                        "name": "奶酪_Cheese",
                        "visibility": "visible",
                        "framing_role": "primary_subject",
                    },
                    {
                        "space_unit_id": "space_prop_001_cabin",
                        "slot_id": "front_right_seat",
                        "position_3d": {"x": 0.55, "y": 0.45, "z": 0.25},
                        "screen_position": "画面右侧",
                        "occupant_type": "character",
                        "character_id": "char_002",
                        "name": "奶昔_Milkshake",
                        "visibility": "visible",
                    },
                ],
            }
        ],
        "loose_positions": [],
    }


def _cabin_world():
    return {
        "space_units": [
            {
                "space_unit_id": "space_prop_001_cabin",
                "name": "泡泡蒸汽车驾驶室",
                "anchors": [
                    {
                        "anchor_id": "front_driver_seat",
                        "label": "驾驶座",
                        "position_3d": {"x": 0.55, "y": 0.45, "z": 0.25},
                    },
                    {
                        "anchor_id": "front_passenger_seat",
                        "label": "副驾驶座",
                        "position_3d": {"x": -0.55, "y": 0.45, "z": 0.25},
                    },
                ],
            }
        ]
    }


def _room403_layout():
    """真实数据形态（storyboard 2 / scene 47 简化）：slot 只有 position_2d
    + point_id，camera_pose.fov 为词汇 "close"。"""
    return {
        "schema_version": 2,
        "space_unit_refs": ["space_unit:room_403"],
        "camera_pose": {
            "space_unit_id": "space_unit:room_403",
            "eye": {"x": -1.2, "y": 3.2, "z": 1.2},
            "target": {"x": -1.5, "y": 3.5, "z": 1.1},
            "up": {"x": 0, "y": 0, "z": 1},
            "fov": "close",
        },
        "containers": [
            {
                "name": "403房门",
                "container_id": "container:door_403",
                "space_unit_id": "space_unit:room_403",
                "slots": [
                    {
                        "name": "程野",
                        "slot_id": "inside_handle_side",
                        "point_id": "point:403_door_inside",
                        "visibility": "visible",
                        "entity_type": "character",
                        "position_2d": {"x": -1.5, "y": 3.5},
                        "character_id": "char_001",
                        "container_id": "container:door_403",
                        "framing_role": "primary_subject",
                        "occupant_type": "character",
                        "space_unit_id": "space_unit:room_403",
                        "position_basis": "planned_point_2d",
                        "screen_position": "画面中心",
                    },
                ],
            },
        ],
        "loose_positions": [
            {
                "name": "作业本纸条",
                "prop_id": "prop_011",
                "visibility": "visible",
                "entity_type": "prop",
                "framing_role": "primary_subject",
                "occupant_type": "prop",
                "space_unit_id": "space_unit:room_403",
                "holder_character_id": "char_001",
            },
        ],
    }


def _room403_world():
    """真实世界形态：anchors 为空，几何全在 points。"""
    return {
        "space_units": [
            {
                "name": "403室",
                "space_unit_id": "space_unit:room_403",
                "coordinate_frame_2d": {"x_positive": "east", "y_positive": "north"},
                "points": [
                    {
                        "label": "403门内侧把手处",
                        "slot_id": "inside_handle_side",
                        "point_id": "point:403_door_inside",
                        "position_2d": {"x": -1.5, "y": 3.5},
                        "container_id": "container:door_403",
                    },
                    {
                        "label": "403室中央",
                        "slot_id": "center",
                        "point_id": "point:403_floor_center",
                        "position_2d": {"x": 0.0, "y": 2.2},
                        "container_id": "container:floor_403",
                    },
                ],
                "anchors": [],
                "containers": [],
            }
        ]
    }


class TestBuildThreeScene(unittest.TestCase):
    def test_entities_projected_to_expected_screen_sides(self):
        scene = build_three_scene(_cabin_layout(), _cabin_world())
        by_id = {e["id"]: e for e in scene["entities"]}
        self.assertEqual(by_id["char_001"]["derived_screen_position"], "画面左侧")
        self.assertEqual(by_id["char_002"]["derived_screen_position"], "画面右侧")
        # 与 LLM 写的 screen_position 一致时不应有左右冲突诊断
        codes = [d["code"] for d in scene["diagnostics"]]
        self.assertNotIn("screen_position_conflict", codes)

    def test_camera_metadata_and_fov_mapping(self):
        scene = build_three_scene(_cabin_layout(), _cabin_world())
        camera = scene["camera"]
        self.assertTrue(camera["present"])
        self.assertEqual(camera["eye"], {"x": 0.0, "y": -0.8, "z": 0.6})
        self.assertEqual(camera["fov_deg"], 50.0)

    def test_anchors_from_referenced_space_units_only(self):
        scene = build_three_scene(_cabin_layout(), _cabin_world())
        anchor_ids = {a["id"] for a in scene["anchors"]}
        self.assertEqual(anchor_ids, {"front_driver_seat", "front_passenger_seat"})

    def test_missing_camera_pose_falls_back_with_warning(self):
        layout = _cabin_layout()
        del layout["camera_pose"]
        scene = build_three_scene(layout, _cabin_world())
        codes = [d["code"] for d in scene["diagnostics"]]
        self.assertIn("camera_pose_missing", codes)
        # 相机缺失时投影为空，实体仍保留位置供渲染
        self.assertEqual(len(scene["entities"]), 2)
        self.assertTrue(all(e["position"] for e in scene["entities"]))

    def test_position_resolved_from_world_anchor_when_slot_omits_3d(self):
        layout = _cabin_layout()
        # 槽位缺 position_3d，但可通过 anchor 解析（驾驶座锚点 x=0.55）
        layout["containers"][0]["slots"][0].pop("position_3d")
        layout["containers"][0]["slots"][0]["anchor_id"] = "front_driver_seat"
        scene = build_three_scene(layout, _cabin_world())
        by_id = {e["id"]: e for e in scene["entities"]}
        self.assertEqual(by_id["char_001"]["position"], {"x": 0.55, "y": 0.45, "z": 0.25})

    def test_screen_position_left_right_reversal_reports_error(self):
        layout = _cabin_layout()
        # 奶昔在 3D 右侧（x=0.55），但 screen_position 写成左侧 → 左右反转
        layout["containers"][0]["slots"][1]["screen_position"] = "画面左侧"
        scene = build_three_scene(layout, _cabin_world())
        conflicts = [d for d in scene["diagnostics"] if d["code"] == "screen_position_conflict"]
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["severity"], "error")
        self.assertEqual(conflicts[0]["entity_id"], "char_002")
        self.assertEqual(conflicts[0]["written_side"], "left")
        self.assertEqual(conflicts[0]["derived_side"], "right")

    def test_center_boundary_mismatch_is_warning_not_error(self):
        layout = _cabin_layout()
        # 奶昔 3D 推导右侧，screen_position 写中央 → 模糊边界降级 warning
        layout["containers"][0]["slots"][1]["screen_position"] = "画面中央"
        scene = build_three_scene(layout, _cabin_world())
        mismatches = [
            d for d in scene["diagnostics"] if d["code"] == "screen_position_center_mismatch"
        ]
        self.assertEqual(len(mismatches), 1)
        self.assertEqual(mismatches[0]["severity"], "warning")
        codes = [d["code"] for d in scene["diagnostics"]]
        self.assertNotIn("screen_position_conflict", codes)

    def test_unresolvable_position_emits_warning(self):
        layout = _cabin_layout()
        layout["containers"][0]["slots"][0].pop("position_3d")
        scene = build_three_scene(layout, None)
        codes = [d["code"] for d in scene["diagnostics"]]
        self.assertIn("entity_position_missing", codes)

    def test_malformed_input_degrades_without_raising(self):
        scene = build_three_scene({"containers": "not-a-list", "camera_pose": 42}, None)
        self.assertEqual(scene["entities"], [])
        self.assertTrue(any(d["code"] == "camera_pose_missing" for d in scene["diagnostics"]))

    def test_scene_is_json_serializable(self):
        import json

        scene = build_three_scene(_cabin_layout(), _cabin_world())
        json.dumps(scene, ensure_ascii=False)  # 不抛错即可


class TestAuditSpatialLayout(unittest.TestCase):
    def test_visible_entity_behind_camera_reported(self):
        layout = _cabin_layout()
        # 奶昔挪到相机身后（eye y=-0.8 后方更远），仍标记 visible
        layout["containers"][0]["slots"][1]["position_3d"] = {"x": 0.55, "y": -2.5, "z": 0.25}
        diagnostics = audit_spatial_layout(layout, _cabin_world())
        behind = [d for d in diagnostics if d["code"] == "behind_camera_visible"]
        self.assertEqual(len(behind), 1)
        self.assertEqual(behind[0]["entity_id"], "char_002")

    def test_clean_layout_has_no_behind_camera(self):
        diagnostics = audit_spatial_layout(_cabin_layout(), _cabin_world())
        self.assertEqual(
            [d for d in diagnostics if d["code"] == "behind_camera_visible"],
            [],
        )

    def test_audit_does_not_mutate_input(self):
        layout = _cabin_layout()
        snapshot = copy.deepcopy(layout)
        audit_spatial_layout(layout, _cabin_world())
        self.assertEqual(layout, snapshot)


class TestRealWorldShape(unittest.TestCase):
    """真实数据形态回归（storyboard 2 / scene 47 简化）：slot 只有 position_2d
    + point_id，世界以 points 为载体、anchors 为空，存在手持道具。"""

    def test_position_2d_resolves_to_z0_plane(self):
        scene = build_three_scene(_room403_layout(), _room403_world())
        by_id = {e["id"]: e for e in scene["entities"]}
        char = by_id["char_001"]
        self.assertEqual(char["kind"], "character")
        self.assertEqual(char["position"], {"x": -1.5, "y": 3.5, "z": 0.0})
        self.assertTrue(char["derived_screen_position"])
        self.assertEqual(scene["camera"]["fov_deg"], 35.0)  # fov "close"

    def test_point_id_resolves_via_world_points_when_inline_2d_missing(self):
        layout = _room403_layout()
        layout["containers"][0]["slots"][0].pop("position_2d")
        scene = build_three_scene(layout, _room403_world())
        by_id = {e["id"]: e for e in scene["entities"]}
        self.assertEqual(by_id["char_001"]["position"], {"x": -1.5, "y": 3.5, "z": 0.0})

    def test_held_prop_inherits_holder_position(self):
        scene = build_three_scene(_room403_layout(), _room403_world())
        by_id = {e["id"]: e for e in scene["entities"]}
        prop = by_id["prop_011"]
        self.assertEqual(prop["kind"], "prop")
        self.assertEqual(prop["position"], by_id["char_001"]["position"])
        codes = [d["code"] for d in scene["diagnostics"]]
        self.assertNotIn("entity_position_missing", codes)

    def test_world_points_surface_as_anchor_markers(self):
        scene = build_three_scene(_room403_layout(), _room403_world())
        anchor_ids = {a["id"] for a in scene["anchors"]}
        self.assertEqual(anchor_ids, {"point:403_door_inside", "point:403_floor_center"})
        by_id = {a["id"]: a for a in scene["anchors"]}
        self.assertEqual(by_id["point:403_door_inside"]["position"], {"x": -1.5, "y": 3.5, "z": 0.0})
        self.assertEqual(by_id["point:403_door_inside"]["name"], "403门内侧把手处")

    def test_slot_resolves_via_container_unique_point_when_slot_id_differs(self):
        """真机形态（分镜1-5）：slot 只有 container_id+slot_id，槽位名与规划点
        不一致（doorstep vs door_outside）但容器只有一个点 → 解析到该点。"""
        layout = _room403_layout()
        slot = layout["containers"][0]["slots"][0]
        slot.pop("position_2d")
        slot.pop("point_id")
        slot["container_id"] = "container:corridor_403_doorway"
        slot["slot_id"] = "doorstep"
        slot["space_unit_id"] = "space_unit:anheli_corridor"
        world = _room403_world()
        corridor = {
            "name": "安和里楼道",
            "space_unit_id": "space_unit:anheli_corridor",
            "points": [{
                "label": "403房门外",
                "slot_id": "door_outside",
                "point_id": "point:corridor_403_door",
                "position_2d": {"x": -4.0, "y": 0.0},
                "container_id": "container:corridor_403_doorway",
            }],
            "anchors": [],
        }
        world["space_units"].insert(0, corridor)

        scene = build_three_scene(layout, world)
        by_id = {e["id"]: e for e in scene["entities"]}
        self.assertEqual(by_id["char_001"]["position"], {"x": -4.0, "y": 0.0, "z": 0.0})

    def test_slot_resolves_via_exact_container_slot_point_match(self):
        layout = _room403_layout()
        slot = layout["containers"][0]["slots"][0]
        slot.pop("position_2d")
        slot.pop("point_id")
        slot["container_id"] = "container:corridor_403_doorway"
        slot["slot_id"] = "door_outside"
        slot["space_unit_id"] = "space_unit:anheli_corridor"
        world = _room403_world()
        corridor = {
            "name": "安和里楼道",
            "space_unit_id": "space_unit:anheli_corridor",
            "points": [
                {
                    "label": "403房门外",
                    "slot_id": "door_outside",
                    "point_id": "point:corridor_403_door",
                    "position_2d": {"x": -4.0, "y": 0.0},
                    "container_id": "container:corridor_403_doorway",
                },
                {
                    "label": "走廊中段",
                    "slot_id": "mid_corridor",
                    "point_id": "point:corridor_mid",
                    "position_2d": {"x": 0.0, "y": 0.0},
                    "container_id": "container:corridor_passage",
                },
            ],
            "anchors": [],
        }
        world["space_units"].insert(0, corridor)

        scene = build_three_scene(layout, world)
        by_id = {e["id"]: e for e in scene["entities"]}
        self.assertEqual(by_id["char_001"]["position"], {"x": -4.0, "y": 0.0, "z": 0.0})

    def test_ambiguous_container_with_unmatched_slot_stays_unresolved(self):
        """同容器多个规划点且槽位名对不上 → 不猜，出 entity_position_missing。"""
        layout = _room403_layout()
        slot = layout["containers"][0]["slots"][0]
        slot.pop("position_2d")
        slot.pop("point_id")
        slot["container_id"] = "container:corridor_passage"
        slot["slot_id"] = "doorstep"
        slot["space_unit_id"] = "space_unit:anheli_corridor"
        world = _room403_world()
        corridor = {
            "name": "安和里楼道",
            "space_unit_id": "space_unit:anheli_corridor",
            "points": [
                {
                    "label": "走廊中段",
                    "slot_id": "mid_corridor",
                    "point_id": "point:corridor_mid",
                    "position_2d": {"x": 0.0, "y": 0.0},
                    "container_id": "container:corridor_passage",
                },
                {
                    "label": "走廊尽头",
                    "slot_id": "far_end",
                    "point_id": "point:corridor_end",
                    "position_2d": {"x": 12.0, "y": 0.0},
                    "container_id": "container:corridor_passage",
                },
            ],
            "anchors": [],
        }
        world["space_units"].insert(0, corridor)

        scene = build_three_scene(layout, world)
        by_id = {e["id"]: e for e in scene["entities"]}
        self.assertIsNone(by_id["char_001"]["position"])
        codes = [d["code"] for d in scene["diagnostics"]]
        self.assertIn("entity_position_missing", codes)


class TestFacadeExport(unittest.TestCase):
    """回归：facade 必须直接导出社区 three_scene 实现（不进 edition 分发）。

    真机事故（2026-11-30）：facade 把 build_three_scene 分发到企业包，老投递包
    缺 three_scene 模块 → AttributeError 冒成 spatial-previews 接口 500。
    """

    def test_facade_exports_community_impl(self):
        import services.storyboard_spatial as facade
        from services.storyboard_spatial import three_scene

        self.assertIs(facade.build_three_scene, three_scene.build_three_scene)
        self.assertIs(facade.audit_spatial_layout, three_scene.audit_spatial_layout)

    def test_facade_build_three_scene_smoke(self):
        from services.storyboard_spatial import build_three_scene

        scene = build_three_scene(_cabin_layout(), _cabin_world())
        self.assertEqual(scene["kind"], "three_scene")
        self.assertEqual(len(scene["entities"]), 2)
        self.assertTrue(scene["camera"]["present"])
        self.assertEqual(scene["camera"]["fov_deg"], 50.0)


if __name__ == "__main__":
    unittest.main()
