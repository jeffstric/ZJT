"""3D 空间回看：实测坐标、坐标补丁，以及蹲姿贴地后的骨骼表。"""
from pathlib import Path

from config.constant import ScriptSplitConstants
from llm.script_parser import THREE_SCENE_CODE_REQUIREMENTS
from services.storyboard_spatial.three_space_review import (
    SPACE_REVIEW_SYSTEM,
    apply_review_response,
    build_space_digest,
    should_schedule_space_review,
)


ROOT = Path(__file__).resolve().parents[2]
SHOT1 = """
startScene('走廊');
makeActor('哈利', 0, 0, {facing: 90, pose: 0.62});
makeProp('被踩瘪的南瓜灯', 0.42, 0.06, {id: 'prop_001', y: 0.45, build: function (group) {
  group.add(new THREE.Mesh(new THREE.SphereGeometry(0.11, 16, 12), new THREE.MeshLambertMaterial({ color: 0xc4692a })));
}});
makeProp('魔杖', 0.3, -0.04, {id: 'prop_002', y: 0.5, hold: '哈利', hand: 'right', aim: 'prop_001', build: function (group) {
  var mesh = new THREE.Mesh(new THREE.CylinderGeometry(0.012, 0.01, 0.34, 8), new THREE.MeshLambertMaterial({ color: 0x6b3f1d }));
  mesh.rotation.x = Math.PI / 2;
  group.add(mesh);
}});
setCamera(-1.9, 1.25, 1.5, 5.5, 0.75, 0, 50);
"""
SHOT2 = """
makeProp('包糖纸的糖果', 0.5, 0.14, {id: 'prop_003', y: 0.47, build: function (group) {
  group.add(new THREE.Mesh(new THREE.SphereGeometry(0.025, 10, 8), new THREE.MeshLambertMaterial({ color: 0xe85d4c })));
}});
setCamera(0.95, 0.95, 0.85, 0.42, 0.45, 0.05, 40);
"""


def _parsed():
    return {
        "shot_groups": [{
            "shots": [
                {"title": "分镜1", "scene_desc": "南瓜搁在膝上", "three_scene_code": SHOT1},
                {"title": "分镜2", "scene_desc": "特写膝上的南瓜", "three_scene_code": SHOT2},
            ],
        }],
    }


def test_crouch_digest_uses_planted_knee_not_a_fixed_lap_height():
    digest = build_space_digest(_parsed())
    assert "左膝 (0.34, 0.52, -0.08)" in digest
    assert "左脚 (0.25, 0.07, -0.06)" in digest
    assert "头 (0.2, 1.39, 0)" in digest
    assert "prop_001" in digest
    assert "握在 哈利 的右手" in digest
    assert "坐标补丁不会移动手里的道具" in digest
    assert "蹲姿膝上 y≈0.45" not in THREE_SCENE_CODE_REQUIREMENTS


def test_review_moves_unheld_prop_and_keeps_its_build():
    response = """
    {"shots":[
      {"index": 0, "props": [{"id": "prop_001", "x": 0.34, "z": -0.02, "y": 0.56}]},
      {"index": 1, "props": [{"id": "prop_001", "y": 0.56}], "camera": {"eye": [0.9, 0.8, 0.6], "target": [0.34, 0.56, -0.02], "fov": 40}}
    ]}
    """
    updated = apply_review_response(_parsed(), response)
    shot1 = updated["shot_groups"][0]["shots"][0]["three_scene_code"]
    shot2 = updated["shot_groups"][0]["shots"][1]["three_scene_code"]
    assert "y: 0.56" in shot1
    assert "SphereGeometry(0.11, 16, 12)" in shot1
    assert "hold: '哈利'" in shot1
    assert "moveProp('prop_001', 0.42, 0.06, {y: 0.56});" in shot2
    assert "setCamera(0.9, 0.8, 0.6, 0.34, 0.56, -0.02, 40)" in shot2


def test_review_does_not_move_a_held_prop_and_keeps_the_draft_on_empty_json():
    original = _parsed()
    wand = '{"shots":[{"index":0,"props":[{"id":"prop_002","x":1,"z":1,"y":1}]}]}'
    updated = apply_review_response(original, wand)
    assert updated["shot_groups"][0]["shots"][0]["three_scene_code"] == SHOT1
    assert apply_review_response(original, "不是 json") is original
    assert apply_review_response(original, '{"shots":[]}') is original


def test_space_review_is_skipped_when_director_stage_is_off():
    parsed = _parsed()
    assert should_schedule_space_review(parsed, {}) is True
    assert should_schedule_space_review(parsed, {"enable_three_scene_code": False}) is False
    assert ScriptSplitConstants.SPACE_REVIEW_TIMEOUT_SECONDS < (
        ScriptSplitConstants.WORKER_STEP_TIMEOUT_SECONDS
    )


def test_digest_reports_a_later_shot_repeating_an_earlier_camera():
    parsed = {"shot_groups": [{"shots": [
        {"scene_desc": "看进瓜嘴里", "three_scene_code": "setCamera(0.85, 0.72, 1.2, 0.06, 0.6, 0.5, 38);"},
        {"scene_desc": "右前方看人", "three_scene_code": "setCamera(1.55, 1.0, 1.75, 0, 0.8, 0.15, 45);"},
        {"scene_desc": "杖尖压在侧面凹痕", "three_scene_code": "setCamera(0.8, 0.7, 1.1, 0.1, 0.56, 0.5, 36);"},
    ]}]}
    digest = build_space_digest(parsed)
    assert "与上一镜（镜头 1）机位：眼睛相距 1.04 米，焦点相距 0.44 米" in digest
    assert "与更早的镜头 0：眼睛相距 0.11 米，焦点相距 0.06 米" in digest
    assert "即使机位与上一镜完全相同也要显式写出" not in THREE_SCENE_CODE_REQUIREMENTS
    assert "不到本镜拍摄距离的两成" in THREE_SCENE_CODE_REQUIREMENTS
    assert "镜头固定" in THREE_SCENE_CODE_REQUIREMENTS
    assert "不到本镜拍摄距离的两成" in SPACE_REVIEW_SYSTEM
    assert "不要套用记过的眼高" in SPACE_REVIEW_SYSTEM
    assert "拍脸或头部就靠近头" in SPACE_REVIEW_SYSTEM


def test_crouch_plants_feet_with_the_foot_bone():
    source = (ROOT / "web/js/storyboard/spatial_mannequin_glb.js").read_text(encoding="utf-8")
    assert "crouchedFootY - standingFootY" in source
    assert "蒙皮形变后 Box3 仍是站姿盒子" in source
