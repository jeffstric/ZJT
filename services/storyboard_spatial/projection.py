"""Lightweight camera projection for storyboard spatial anchors."""

import math
from typing import Any, Dict, Optional, Tuple

from .schema import as_dict, as_vector2, as_vector3


def _sub(a: Dict[str, float], b: Dict[str, float]) -> Tuple[float, float, float]:
    return (a["x"] - b["x"], a["y"] - b["y"], a["z"] - b["z"])


def _dot(a: Tuple[float, float, float], b: Tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Tuple[float, float, float], b: Tuple[float, float, float]) -> Tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(v: Tuple[float, float, float]) -> float:
    return math.sqrt(_dot(v, v))


def _normalize(v: Tuple[float, float, float]) -> Optional[Tuple[float, float, float]]:
    length = _norm(v)
    if length <= 1e-8:
        return None
    return (v[0] / length, v[1] / length, v[2] / length)


def entity_position(entity: Dict[str, Any], world_index: Dict[str, Any]) -> Optional[Dict[str, float]]:
    """解析实体位置：position_3d → position_2d → point → (space_unit, anchor)。"""
    explicit = as_vector3(entity.get("position_3d"))
    if explicit:
        return explicit

    explicit_2d = as_vector2(entity.get("position_2d"))
    if explicit_2d:
        return {"x": explicit_2d["x"], "y": explicit_2d["y"], "z": 0.0}

    point_id = str(entity.get("point_id") or "").strip()
    point = as_dict(world_index.get("points", {}).get(point_id))
    point_2d = as_vector2(point.get("position_2d"))
    if point_2d:
        return {"x": point_2d["x"], "y": point_2d["y"], "z": 0.0}

    space_unit_id = str(entity.get("space_unit_id") or "").strip()
    anchor_id = str(entity.get("anchor_id") or "").strip()
    anchor = as_dict(world_index.get("anchors", {}).get((space_unit_id, anchor_id)))
    return as_vector3(anchor.get("position_3d"))


def derive_screen_projection(
    entity: Dict[str, Any],
    camera_pose: Dict[str, Any],
    world_index: Dict[str, Any],
) -> Dict[str, Any]:
    position = entity_position(entity, world_index)
    eye = as_vector3(as_dict(camera_pose).get("eye"))
    target = as_vector3(as_dict(camera_pose).get("target"))
    up = as_vector3(as_dict(camera_pose).get("up")) or {"x": 0.0, "y": 0.0, "z": 1.0}

    if not position or not eye or not target:
        return {}

    forward = _normalize(_sub(target, eye))
    up_vec = _normalize((up["x"], up["y"], up["z"]))
    if not forward or not up_vec:
        return {}

    right = _normalize(_cross(forward, up_vec))
    if not right:
        return {}

    rel = _sub(position, eye)
    screen_x = _dot(rel, right)
    depth = _dot(rel, forward)
    screen_y = _dot(rel, up_vec)

    if depth <= 0:
        derived = "画面外（相机后方）"
    elif screen_x < -0.12:
        derived = "画面左侧"
    elif screen_x > 0.12:
        derived = "画面右侧"
    else:
        derived = "画面中央"

    return {
        "derived_screen_position": derived,
        "projection": {
            "screen_x": round(screen_x, 4),
            "screen_y": round(screen_y, 4),
            "depth": round(depth, 4),
        },
    }
