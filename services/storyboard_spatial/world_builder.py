"""Build indexes over episode-level storyboard spatial worlds."""

from typing import Any, Dict, Tuple

from .schema import as_dict, as_list


def build_spatial_world_index(parsed_or_prompt: Dict[str, Any]) -> Dict[str, Any]:
    payload = as_dict(parsed_or_prompt)
    spatial_world = as_dict(payload.get("spatial_world"))
    space_units = {}
    anchors: Dict[Tuple[str, str], Dict[str, Any]] = {}
    points: Dict[str, Dict[str, Any]] = {}
    frames = {}
    frames_2d = {}

    for unit in as_list(spatial_world.get("space_units")):
        if not isinstance(unit, dict):
            continue
        space_unit_id = str(unit.get("space_unit_id") or "").strip()
        if not space_unit_id:
            continue
        space_units[space_unit_id] = unit

        frame = as_dict(unit.get("coordinate_frame"))
        frame_id = str(frame.get("frame_id") or "").strip()
        if frame_id:
            frames[frame_id] = frame
        frame_2d = as_dict(unit.get("coordinate_frame_2d"))
        if frame_2d:
            frames_2d[space_unit_id] = frame_2d

        for anchor in as_list(unit.get("anchors")):
            if not isinstance(anchor, dict):
                continue
            anchor_id = str(anchor.get("anchor_id") or "").strip()
            if anchor_id:
                anchors[(space_unit_id, anchor_id)] = anchor
        for point in as_list(unit.get("points")):
            if not isinstance(point, dict):
                continue
            point_id = str(point.get("point_id") or "").strip()
            if point_id:
                points[point_id] = dict(point, space_unit_id=space_unit_id)

    return {
        "spatial_world": spatial_world,
        "space_units": space_units,
        "anchors": anchors,
        "points": points,
        "frames": frames,
        "frames_2d": frames_2d,
    }
