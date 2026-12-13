"""Schema helpers for storyboard spatial JSON payloads."""

from typing import Any, Dict, Iterable, List, Optional, Tuple


Vector3 = Dict[str, float]
Vector2 = Dict[str, float]


def as_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def as_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def first_non_empty(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def as_vector3(value: Any) -> Optional[Vector3]:
    if not isinstance(value, dict):
        return None
    try:
        return {
            "x": float(value.get("x", 0)),
            "y": float(value.get("y", 0)),
            "z": float(value.get("z", 0)),
        }
    except (TypeError, ValueError):
        return None


def as_vector2(value: Any) -> Optional[Vector2]:
    if not isinstance(value, dict):
        return None
    try:
        return {
            "x": float(value["x"]),
            "y": float(value["y"]),
        }
    except (KeyError, TypeError, ValueError):
        return None


def slot_character_id(slot: Dict[str, Any]) -> str:
    return first_non_empty(
        slot.get("character_id"),
        slot.get("occupant_character_id"),
    )


def is_character_slot(slot: Dict[str, Any]) -> bool:
    occupant_type = str(slot.get("occupant_type") or "character").lower()
    return isinstance(slot, dict) and occupant_type == "character" and bool(slot_character_id(slot))


def slot_label(slot: Dict[str, Any]) -> str:
    return first_non_empty(
        slot.get("point_id"),
        slot.get("anchor_id"),
        slot.get("slot_id"),
        slot.get("slot"),
        slot.get("screen_position"),
    )


def iter_spatial_slots(spatial_layout: Dict[str, Any]) -> Iterable[Tuple[Dict[str, Any], Dict[str, Any]]]:
    for container in as_list(spatial_layout.get("containers")):
        if not isinstance(container, dict):
            continue
        for slot in as_list(container.get("slots")):
            if isinstance(slot, dict):
                yield container, slot


def iter_loose_positions(spatial_layout: Dict[str, Any]) -> Iterable[Dict[str, Any]]:
    for position in as_list(spatial_layout.get("loose_positions")):
        if isinstance(position, dict):
            yield position
