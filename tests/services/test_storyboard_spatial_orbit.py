"""结构化角色环位（orbit_degrees → setCamera）纯函数测试。"""
import math

import pytest

from services.storyboard_spatial.three_framing import parse_three_code, ring_degrees
from services.storyboard_spatial.three_orbit import (
    apply_orbit_sequence,
    camera_from_orbit,
    get_camera_orbit_anchor,
    parse_orbit_degrees,
    validate_camera_orbit_structure,
)


def _camera():
    return {"eye": (0.0, 1.6, 2.0), "target": (0.0, 1.2, 0.0), "fov": 45.0}


def test_camera_from_orbit_front_side_back_for_facing_90():
    """facing=90（脸朝 +X）：0° 在 +X 脸前，180° 在 -X 背后。"""
    front = camera_from_orbit(
        _camera(), (0.0, 0.0), 90.0,
        {"name": "李卫国", "orbit_degrees": 0, "distance_m": 2, "eye_height_m": 1.5},
    )
    assert front["eye"] == pytest.approx((2.0, 1.5, 0.0))
    assert ring_degrees(front["eye"], (0.0, 0.0), 90.0) == pytest.approx(0.0)

    side = camera_from_orbit(
        _camera(), (0.0, 0.0), 90.0,
        {"name": "李卫国", "orbit_degrees": 45, "distance_m": 2, "eye_height_m": 1.5},
    )
    assert side["eye"] == pytest.approx((math.sqrt(2), 1.5, math.sqrt(2)))
    assert ring_degrees(side["eye"], (0.0, 0.0), 90.0) == pytest.approx(45.0)

    back = camera_from_orbit(
        _camera(), (0.0, 0.0), 90.0,
        {"name": "李卫国", "orbit_degrees": 180, "distance_m": 2, "eye_height_m": 1.5},
    )
    assert back["eye"] == pytest.approx((-2.0, 1.5, 0.0))
    assert abs(ring_degrees(back["eye"], (0.0, 0.0), 90.0)) == pytest.approx(180.0)


def test_camera_from_orbit_defaults_distance_and_height_from_current_camera():
    """distance_m / eye_height_m 缺省时沿用当前 setCamera。"""
    camera = camera_from_orbit(
        _camera(), (0.0, 0.0), 0.0,
        {"name": "李卫国", "orbit_degrees": 180},
    )
    assert camera["eye"] == pytest.approx((0.0, 1.6, -2.0))
    assert camera["target"] == _camera()["target"]
    assert camera["fov"] == _camera()["fov"]


def test_parse_orbit_degrees_normalizes_and_rejects_invalid():
    assert parse_orbit_degrees(0) == 0
    assert parse_orbit_degrees(360) == 0
    assert parse_orbit_degrees(-190) == 170
    assert parse_orbit_degrees(180) == 180
    assert parse_orbit_degrees("45") == 45
    assert parse_orbit_degrees(True) is None
    assert parse_orbit_degrees(float("inf")) is None
    assert parse_orbit_degrees("abc") is None


def test_get_camera_orbit_anchor_requires_name_and_orbit():
    layout = {
        "camera_anchor": {
            "relative_to_character": {
                "name": "李卫国",
                "orbit_degrees": -30,
                "distance_m": 1.5,
            }
        }
    }
    assert get_camera_orbit_anchor(layout) == {
        "name": "李卫国",
        "orbit_degrees": -30,
        "distance_m": 1.5,
    }
    assert get_camera_orbit_anchor({"camera_anchor": {"relative_to_character": {"name": "李卫国"}}}) is None
    assert get_camera_orbit_anchor({"camera_anchor": {"relative_to_character": {"orbit_degrees": 0}}}) is None


def test_apply_orbit_sequence_rewrites_camera_after_chain_replay():
    items = [
        {
            "code": "startScene('更衣室');\nmakeActor('李卫国', 0, 0, {facing: 90});\nsetCamera(0, 1.6, -2, 0, 1.2, 0, 45);",
            "shot_ref": "s001",
        },
        {
            "code": "moveActor('李卫国', 1, 0, {facing: 90});\nsetCamera(1, 1.6, -2, 1, 1.2, 0, 45);",
            "shot_ref": "s002",
            "orbit_anchor": {"name": "李卫国", "orbit_degrees": 0},
        },
    ]
    results = apply_orbit_sequence(items)
    assert results[0]["changed"] is False
    assert results[1]["changed"] is True
    camera = parse_three_code(results[1]["code"])["camera"]
    assert camera["eye"] == pytest.approx((3.0, 1.6, 0.0))
    assert ring_degrees(camera["eye"], (1.0, 0.0), 90.0) == pytest.approx(0.0)


def test_apply_orbit_sequence_uses_preview_default_facing_for_implicit_move_actor():
    """moveActor 隐式创建角色时前端默认 facing=0，orbit 求解保持同一口径。"""
    results = apply_orbit_sequence([{
        "code": "moveActor('李卫国', 1, 0);\nsetCamera(1, 1.6, -2, 1, 1.2, 0, 45);",
        "shot_ref": "s001",
        "orbit_anchor": {"name": "李卫国", "orbit_degrees": 0},
    }])
    assert results[0]["changed"] is True
    camera = parse_three_code(results[0]["code"])["camera"]
    assert camera["eye"] == pytest.approx((1.0, 1.6, 2.0))
    assert ring_degrees(camera["eye"], (1.0, 0.0), 0.0) == pytest.approx(0.0)


def test_apply_orbit_sequence_fails_open_for_missing_actor_or_camera():
    missing_actor = apply_orbit_sequence([{
        "code": "setCamera(0, 1.6, -2, 0, 1.2, 0, 45);",
        "shot_ref": "s001",
        "orbit_anchor": {"name": "李卫国", "orbit_degrees": 0},
    }])
    assert missing_actor[0]["changed"] is False
    assert missing_actor[0]["diagnostics"][0]["code"] == "camera_orbit_actor_missing"

    missing_camera = apply_orbit_sequence([{
        "code": "makeActor('李卫国', 0, 0, {facing: 0});",
        "shot_ref": "s001",
        "orbit_anchor": {"name": "李卫国", "orbit_degrees": 0},
    }])
    assert missing_camera[0]["changed"] is False
    assert missing_camera[0]["diagnostics"][0]["code"] == "camera_orbit_skipped"


def test_validate_camera_orbit_structure_reports_missing_and_invalid_fields():
    parsed = {"shot_groups": [{"shots": [
        {"shot_id": "s001", "spatial_layout": {"camera_anchor": {"relative_to_character": {"name": "李卫国"}}}},
        {"shot_id": "s002", "spatial_layout": {"camera_anchor": {"relative_to_character": {"name": "李卫国", "orbit_degrees": "abc"}}}},
        {"shot_id": "s003", "spatial_layout": {"camera_anchor": {"relative_to_character": {"name": "李卫国", "orbit_degrees": 0, "distance_m": "far"}}}},
    ]}]}
    errors = validate_camera_orbit_structure(parsed)
    assert [error["code"] for error in errors] == [
        "camera_orbit_missing",
        "camera_orbit_invalid",
        "camera_orbit_invalid",
    ]
    assert errors[0]["shot_ref"] == "s001"
    assert errors[1]["field"].endswith("orbit_degrees")
    assert errors[2]["field"].endswith("distance_m")


def test_validate_camera_orbit_structure_skips_empty_anchor():
    """空对象 {} / null / 缺字段都算「无 orbit 意图」，不参与硬门禁。

    与求解器 get_camera_orbit_anchor() 的 `if not relative: return None` 同口径：
    无在场角色的镜头模型用 {} 占位（真机 2026-12-07 task 313 段 10 s001），
    不应把整段任务硬阻断。写了部分意图（哪怕 name 为空）仍要报错。
    """
    parsed = {"shot_groups": [{"shots": [
        {"shot_id": "s001", "spatial_layout": {"camera_anchor": {"relative_to_character": {}}}},
        {"shot_id": "s002", "spatial_layout": {"camera_anchor": {"relative_to_character": None}}},
        {"shot_id": "s003", "spatial_layout": {"camera_anchor": {}}},
        {"shot_id": "s004", "spatial_layout": {}},
        {"shot_id": "s005", "spatial_layout": {"camera_anchor": {
            "relative_to_character": {"name": "", "orbit_degrees": 45},
        }}},
    ]}]}

    errors = validate_camera_orbit_structure(parsed)

    assert [error["code"] for error in errors] == ["camera_orbit_actor_missing"]
    assert errors[0]["shot_ref"] == "s005"
    assert get_camera_orbit_anchor(
        {"camera_anchor": {"relative_to_character": {}}}
    ) is None
