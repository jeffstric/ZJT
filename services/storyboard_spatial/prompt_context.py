"""Build prompt-facing spatial context for storyboard first-frame generation."""

from typing import Any, Dict, List

from .projection import derive_screen_projection
from .schema import as_dict, first_non_empty, iter_loose_positions, iter_spatial_slots
from .world_builder import build_spatial_world_index


def _slot_visibility(item: Dict[str, Any]) -> str:
    return str(item.get("visibility") or "visible").strip().lower()


def _is_visible_spatial_item(item: Dict[str, Any]) -> bool:
    return _slot_visibility(item) in ("visible", "partial")


def _camera_pose(spatial_layout: Dict[str, Any]) -> Dict[str, Any]:
    if isinstance(spatial_layout.get("camera_pose"), dict):
        return spatial_layout["camera_pose"]
    anchor = as_dict(spatial_layout.get("camera_anchor"))
    if isinstance(anchor.get("camera_pose"), dict):
        return anchor["camera_pose"]
    return {}


def _append_entity(
    target_visible: List[Dict[str, Any]],
    target_hidden: List[Dict[str, Any]],
    raw: Dict[str, Any],
    *,
    container_name: str = "",
    camera_pose: Dict[str, Any],
    world_index: Dict[str, Any],
) -> None:
    if not isinstance(raw, dict):
        return
    name = first_non_empty(raw.get("name"), raw.get("prop_name"), raw.get("label"))
    if not name:
        return

    projection = derive_screen_projection(raw, camera_pose, world_index)
    derived_screen_position = projection.get("derived_screen_position")
    screen_position = first_non_empty(derived_screen_position, raw.get("screen_position"), raw.get("position"))

    entity = {
        "name": name,
        "slot": first_non_empty(
            raw.get("slot"),
            raw.get("point_id"),
            raw.get("anchor_id"),
            raw.get("slot_id"),
            raw.get("screen_position"),
            raw.get("position"),
        ),
        "screen_position": screen_position,
        "raw_screen_position": first_non_empty(raw.get("screen_position"), raw.get("position")),
        "derived_screen_position": derived_screen_position,
        "projection": projection.get("projection"),
        "pose": first_non_empty(raw.get("pose")),
        "visibility": _slot_visibility(raw),
        "framing_role": first_non_empty(raw.get("framing_role")),
        "container": container_name,
        "occupant_type": first_non_empty(raw.get("occupant_type"), "character"),
        "character_id": raw.get("character_id") or raw.get("occupant_character_id"),
        "db_id": raw.get("character_db_id") or raw.get("db_id"),
        "space_unit_id": raw.get("space_unit_id"),
        "anchor_id": raw.get("anchor_id"),
        "point_id": raw.get("point_id"),
        "position_2d": raw.get("position_2d"),
    }
    if _is_visible_spatial_item(raw):
        target_visible.append(entity)
    else:
        target_hidden.append(entity)


def build_spatial_prompt_context(
    spatial_layout: Dict[str, Any],
    spatial_world: Dict[str, Any] = None,
) -> Dict[str, Any]:
    spatial_layout = as_dict(spatial_layout)
    world_index = build_spatial_world_index({"spatial_world": spatial_world or spatial_layout.get("spatial_world") or {}})
    camera_pose = _camera_pose(spatial_layout)
    visible: List[Dict[str, Any]] = []
    hidden: List[Dict[str, Any]] = []

    for container, slot in iter_spatial_slots(spatial_layout):
        container_name = first_non_empty(container.get("name"), container.get("area"))
        _append_entity(
            visible,
            hidden,
            slot,
            container_name=container_name,
            camera_pose=camera_pose,
            world_index=world_index,
        )

    for position in iter_loose_positions(spatial_layout):
        _append_entity(
            visible,
            hidden,
            position,
            camera_pose=camera_pose,
            world_index=world_index,
        )

    return {
        "visible_entities": visible,
        "hidden_entities": hidden,
        "camera_pose": camera_pose,
        "world_index": world_index,
    }
