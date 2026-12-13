"""效果模式空镜：同一视线共用，差一个直角的两镜分开。"""
from services.storyboard_spatial.scene_plate_views import (
    build_quality_plate_prompt,
    cluster_scenes_by_view,
    view_angle_degrees,
    camera_forward,
)

SHOT8 = "setCamera(1.4, 1.62, -0.6, 0.2, 1.45, 2.3, 45);"
SHOT9 = "setCamera(1.75, 1.45, -0.3, -0.55, 1.32, -1.4, 45);"
SHOT12 = "setCamera(0.2, 1.5, 3.4, 0.2, 1.33, 2.0, 45);"
SHOT14 = "setCamera(0.2, 1.55, 3.2, 0.2, 1.3, 1.1, 45);"


def _scene(scene_id, code):
    return {"id": scene_id, "code": code, "sort_order": scene_id}


def test_locker_shots_8_and_9_are_different_views_12_and_14_match():
    angle = view_angle_degrees(camera_forward(SHOT8), camera_forward(SHOT9))
    assert angle > 80
    same = view_angle_degrees(camera_forward(SHOT12), camera_forward(SHOT14))
    assert same < 1
    groups = cluster_scenes_by_view([
        _scene(8, SHOT8),
        _scene(9, SHOT9),
        _scene(12, SHOT12),
        _scene(14, SHOT14),
    ])
    ids = [[scene["id"] for scene in group] for group in groups]
    assert ids == [[8], [9], [12, 14]]


def test_quality_prompt_locks_furniture_and_does_not_say_corridor():
    master = build_quality_plate_prompt(SHOT8, from_master=True, location_name="保安更衣室")
    follow = build_quality_plate_prompt(SHOT9, from_master=False, location_name="保安更衣室")
    assert "不要人" in master
    assert "保安更衣室" in master
    assert "去掉人" in master
    assert "走廊" not in master
    assert "不要改长凳底下有没有格" in follow
    assert "走廊" not in follow
    assert "1.40, 1.62, -0.60" in master
