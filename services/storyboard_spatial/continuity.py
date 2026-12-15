"""Spatial continuity repair for storyboard parser output."""

from typing import Any, Dict, List, Optional, Tuple

from .schema import (
    as_dict,
    as_list,
    first_non_empty,
    is_character_slot,
    iter_spatial_slots,
    slot_character_id,
    slot_label,
)


_STABLE_SPATIAL_SLOT_FIELDS = (
    "space_unit_id",
    "anchor_id",
    "frame_id",
    "position_3d",
    "slot_id",
    "slot",
    "physical_position",
    "position_basis",
)


def _normalize_asset_name(value: Any) -> str:
    return str(value or "").strip().lower()


def _spatial_container_key(container: Dict[str, Any]) -> Tuple[str, str, str, str]:
    return (
        str(container.get("container_type") or ""),
        str(container.get("prop_id") or ""),
        _normalize_asset_name(container.get("name")),
        _normalize_asset_name(container.get("area")),
    )


def _append_unique_text(values: List[Any], value: Any) -> None:
    text = str(value or "").strip()
    if text and text not in [str(item) for item in values]:
        values.append(text)


def _changed_positions_include_character(spatial: Dict[str, Any], character_id: str) -> bool:
    continuity = as_dict(spatial.get("continuity"))
    return any(
        isinstance(change, dict)
        and str(change.get("character_id") or change.get("occupant_character_id") or "") == character_id
        for change in as_list(continuity.get("changed_positions"))
    )


def _inherit_stable_slot_identity(current_slot: Dict[str, Any], previous_slot: Dict[str, Any]) -> bool:
    inherited = False
    for field in _STABLE_SPATIAL_SLOT_FIELDS:
        if field in previous_slot and current_slot.get(field) != previous_slot[field]:
            current_slot[field] = previous_slot[field]
            inherited = True
    return inherited


def _ensure_continuity(spatial: Dict[str, Any]) -> Dict[str, Any]:
    continuity = spatial.get("continuity")
    if not isinstance(continuity, dict):
        continuity = {}
        spatial["continuity"] = continuity
    unchanged_slots = continuity.get("unchanged_slots")
    if not isinstance(unchanged_slots, list):
        continuity["unchanged_slots"] = []
    return continuity


def _repair_shot_spatial_layout_from_previous(
    spatial: Dict[str, Any],
    previous_spatial: Dict[str, Any],
    valid_character_ids: set,
) -> None:
    current_containers = [container for container in as_list(spatial.get("containers")) if isinstance(container, dict)]
    previous_containers = [container for container in as_list(previous_spatial.get("containers")) if isinstance(container, dict)]
    if not current_containers or not previous_containers:
        return

    current_by_key = {_spatial_container_key(container): container for container in current_containers}
    current_character_ids = {
        slot_character_id(slot)
        for _, slot in iter_spatial_slots(spatial)
        if is_character_slot(slot)
    }

    continuity = _ensure_continuity(spatial)
    unchanged_slots = continuity["unchanged_slots"]
    carried_notes: List[str] = []

    for previous_container in previous_containers:
        current_container = current_by_key.get(_spatial_container_key(previous_container))
        if not current_container:
            continue

        current_slots = current_container.get("slots")
        if not isinstance(current_slots, list):
            current_slots = []
            current_container["slots"] = current_slots

        previous_slots_by_character = {
            slot_character_id(slot): slot
            for slot in as_list(previous_container.get("slots"))
            if isinstance(slot, dict) and is_character_slot(slot)
        }
        for current_slot in current_slots:
            if not is_character_slot(current_slot):
                continue
            character_id = slot_character_id(current_slot)
            previous_slot = previous_slots_by_character.get(character_id)
            if not previous_slot or _changed_positions_include_character(spatial, character_id):
                continue
            if _inherit_stable_slot_identity(current_slot, previous_slot):
                _append_unique_text(unchanged_slots, slot_label(current_slot))

        for previous_slot in as_list(previous_container.get("slots")):
            if not isinstance(previous_slot, dict) or not is_character_slot(previous_slot):
                continue
            character_id = slot_character_id(previous_slot)
            if valid_character_ids and character_id not in valid_character_ids:
                continue
            if character_id in current_character_ids:
                continue
            if _changed_positions_include_character(spatial, character_id):
                continue

            carried_slot = dict(previous_slot)
            carried_slot["visibility"] = "offscreen"
            carried_slot["framing_role"] = "offscreen_continuity"
            current_slots.append(carried_slot)
            current_character_ids.add(character_id)

            label = slot_label(carried_slot)
            _append_unique_text(unchanged_slots, label)
            name = first_non_empty(carried_slot.get("name"), character_id)
            if label:
                carried_notes.append(f"{name}仍在{label}，本镜头因构图裁切处于镜头外")
            else:
                carried_notes.append(f"{name}仍在上一镜头空间位置，本镜头因构图裁切处于镜头外")

    if carried_notes:
        old_notes = str(continuity.get("notes") or "").strip()
        addendum = "；".join(carried_notes)
        continuity["notes"] = f"{old_notes}；{addendum}" if old_notes else addendum


def repair_spatial_layout_continuity(parsed_data: Dict[str, Any]) -> Dict[str, Any]:
    valid_character_ids = {
        str(character.get("id"))
        for character in as_list(as_dict(parsed_data).get("characters"))
        if isinstance(character, dict) and character.get("id")
    }

    previous_spatial: Optional[Dict[str, Any]] = None
    for group in as_list(as_dict(parsed_data).get("shot_groups")):
        if not isinstance(group, dict):
            continue
        for shot in as_list(group.get("shots")):
            if not isinstance(shot, dict):
                continue
            spatial = shot.get("spatial_layout")
            if not isinstance(spatial, dict):
                previous_spatial = None
                continue
            if previous_spatial:
                _repair_shot_spatial_layout_from_previous(spatial, previous_spatial, valid_character_ids)
            previous_spatial = spatial

    return parsed_data
