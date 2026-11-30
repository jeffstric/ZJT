"""3D 回看结构化 orbit 补丁测试。"""
import json

import pytest

from services.storyboard_spatial.three_framing import parse_three_code, ring_degrees
from services.storyboard_spatial.three_space_review import (
    apply_review_response,
    build_space_digest,
)


def _parsed():
    return {"shot_groups": [{"shots": [{
        "shot_id": "s001",
        "scene_desc": "李卫国整理领带",
        "three_scene_code": (
            "startScene('更衣室');\n"
            "makeActor('李卫国', 0, 0, {facing: 90});\n"
            "setCamera(-2, 1.6, 0, 0, 1.2, 0, 45);"
        ),
        "spatial_layout": {
            "camera_anchor": {
                "relative_to_character": {
                    "name": "李卫国",
                    "orbit_degrees": -30,
                }
            }
        },
    }]}]}


def test_digest_reports_current_ring_and_structured_orbit_intent():
    digest = build_space_digest(_parsed(), aspect=9.0 / 16.0)

    assert "机位实测：相对 李卫国 环位 180°" in digest
    assert "机位意图：相对 李卫国 orbit -30°" in digest


def test_orbit_patch_rewrites_camera_and_spatial_layout():
    response = json.dumps({"shots": [{
        "index": 0,
        "camera": {
            "orbit": {"orbit_degrees": 0, "distance_m": 1.5, "eye_height_m": 1.55},
            "target": [0, 1.1, 0],
            "fov": 40,
        },
    }]}, ensure_ascii=False)

    updated = apply_review_response(_parsed(), response)
    shot = updated["shot_groups"][0]["shots"][0]
    camera = parse_three_code(shot["three_scene_code"])["camera"]

    assert camera["eye"] == pytest.approx((1.5, 1.55, 0.0))
    assert camera["target"] == pytest.approx((0.0, 1.1, 0.0))
    assert camera["fov"] == pytest.approx(40.0)
    assert ring_degrees(camera["eye"], (0.0, 0.0), 90.0) == pytest.approx(0.0)
    relative = shot["spatial_layout"]["camera_anchor"]["relative_to_character"]
    assert relative["orbit_degrees"] == 0
    assert relative["distance_m"] == 1.5
    assert relative["eye_height_m"] == 1.55


def test_orbit_patch_takes_precedence_over_raw_eye():
    response = json.dumps({"shots": [{
        "index": 0,
        "camera": {
            "eye": [-2, 1.6, 0],
            "target": [0, 1.2, 0],
            "fov": 45,
            "orbit": {"orbit_degrees": 0},
        },
    }]}, ensure_ascii=False)

    updated = apply_review_response(_parsed(), response)
    camera = parse_three_code(
        updated["shot_groups"][0]["shots"][0]["three_scene_code"]
    )["camera"]

    assert camera["eye"] == pytest.approx((2.0, 1.6, 0.0))
    assert ring_degrees(camera["eye"], (0.0, 0.0), 90.0) == pytest.approx(0.0)


def test_orbit_uses_actor_state_after_actor_patch():
    response = json.dumps({"shots": [{
        "index": 0,
        "actors": [{"name": "李卫国", "x": 1, "z": 0, "facing": 90}],
        "camera": {"orbit": {"orbit_degrees": 0}},
    }]}, ensure_ascii=False)

    updated = apply_review_response(_parsed(), response)
    camera = parse_three_code(
        updated["shot_groups"][0]["shots"][0]["three_scene_code"]
    )["camera"]

    assert camera["eye"] == pytest.approx((4.0, 1.6, 0.0))
    assert ring_degrees(camera["eye"], (1.0, 0.0), 90.0) == pytest.approx(0.0)
