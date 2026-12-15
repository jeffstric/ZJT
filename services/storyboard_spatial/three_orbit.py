"""角色相对机位 orbit 结构化求解（纯函数，无 IO）。

`spatial_layout.camera_anchor.relative_to_character.orbit_degrees` 是角色相对
镜头水平环位的唯一真源：0°=脸正前方，正值=角色右侧，负值=角色左侧，
±180°=正背面。后端按最终 actor 站位/facing 重写 setCamera 的 eye，target/fov
继续沿用代码；distance_m / eye_height_m 缺省时沿用当前 setCamera 的距离与高度。

本模块不做自然语言解析；「要脸还是背影」由结构化 orbit 字段表达。
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from services.storyboard_spatial.three_code import normalize_three_scene_code
from services.storyboard_spatial.three_framing import (
    parse_three_code,
    rewrite_set_camera,
    update_actor_facings,
)
from .three_framing_repair import (
    ensure_camera_clear_of_stage,
)


def _finite_number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def parse_orbit_degrees(value: Any) -> Optional[float]:
    """归一 orbit 角度到 (-180, 180]；非法/非数值返回 None。"""
    number = _finite_number(value)
    if number is None:
        return None
    normalized = (number + 180.0) % 360.0 - 180.0
    if normalized == -180.0:
        return 180.0
    return normalized


def _relative_anchor(spatial_layout: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(spatial_layout, dict):
        return None
    camera_anchor = spatial_layout.get("camera_anchor")
    if not isinstance(camera_anchor, dict):
        return None
    relative = camera_anchor.get("relative_to_character")
    return relative if isinstance(relative, dict) else None


def get_camera_orbit_anchor(spatial_layout: Any) -> Optional[Dict[str, Any]]:
    """读取结构化 orbit 意图；缺角色名或 orbit_degrees 时返回 None。"""
    relative = _relative_anchor(spatial_layout)
    if not relative:
        return None
    name = str(relative.get("name") or "").strip()
    orbit = parse_orbit_degrees(relative.get("orbit_degrees"))
    if not name or orbit is None:
        return None
    anchor: Dict[str, Any] = {"name": name, "orbit_degrees": orbit}
    for key in ("distance_m", "eye_height_m"):
        if key in relative and relative.get(key) is not None:
            number = _finite_number(relative.get(key))
            if number is None:
                return None
            anchor[key] = number
    return anchor


def camera_from_orbit(
    camera: Dict[str, Any],
    actor_pos: Tuple[float, float],
    facing_deg: float,
    anchor: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """按 orbit 意图重算 eye；保留 target/fov。非法输入返回 None。"""
    if not isinstance(camera, dict):
        return None
    try:
        eye = tuple(float(v) for v in camera["eye"])
        target = tuple(float(v) for v in camera["target"])
        fov = float(camera["fov"])
        actor_x, actor_z = float(actor_pos[0]), float(actor_pos[1])
    except (KeyError, TypeError, ValueError):
        return None
    orbit = parse_orbit_degrees(anchor.get("orbit_degrees"))
    if orbit is None:
        return None
    distance = _finite_number(anchor.get("distance_m"))
    if distance is None:
        distance = math.hypot(eye[0] - actor_x, eye[2] - actor_z)
    if distance <= 0.05:
        return None
    eye_height = _finite_number(anchor.get("eye_height_m"))
    if eye_height is None:
        eye_height = eye[1]

    facing = math.radians(float(facing_deg))
    forward_x, forward_z = math.sin(facing), math.cos(facing)
    right_x, right_z = -math.cos(facing), math.sin(facing)
    orbit_rad = math.radians(orbit)
    offset_x = math.cos(orbit_rad) * forward_x + math.sin(orbit_rad) * right_x
    offset_z = math.cos(orbit_rad) * forward_z + math.sin(orbit_rad) * right_z
    return {
        "eye": (actor_x + offset_x * distance, eye_height, actor_z + offset_z * distance),
        "target": target,
        "fov": fov,
    }


def apply_orbit_sequence(
    items: Sequence[Dict[str, Any]],
    seed_codes: Sequence[Any] = (),
) -> List[Dict[str, Any]]:
    """按链重放 actor/facing，把 orbit 意图写成最终 setCamera。

    items: [{'code', 'orbit_anchor', 'shot_ref'}]；seed_codes 只贡献链状态。
    无机位/角色缺失/非法参数时保留原 code 并给 warning 诊断（fail-open）。
    """
    actors: Dict[str, Tuple[float, float]] = {}
    facings: Dict[str, float] = {}
    for seed in seed_codes or ():
        seed_text = normalize_three_scene_code(seed)
        if not seed_text:
            continue
        parsed = parse_three_code(seed_text)
        if parsed["reset"]:
            actors.clear()
            facings.clear()
        actors.update(parsed["actors"])
        update_actor_facings(seed_text, facings)

    results: List[Dict[str, Any]] = []
    for index, item in enumerate(items or []):
        code = normalize_three_scene_code((item or {}).get("code"))
        shot_ref = str((item or {}).get("shot_ref") or f"shot_{index + 1}")
        diagnostics: List[Dict[str, Any]] = []
        if not code:
            results.append({"code": code, "diagnostics": diagnostics, "changed": False})
            continue
        parsed = parse_three_code(code)
        if parsed["reset"]:
            actors.clear()
            facings.clear()
        actors.update(parsed["actors"])
        update_actor_facings(code, facings)

        anchor = (item or {}).get("orbit_anchor")
        if not isinstance(anchor, dict):
            results.append({"code": code, "diagnostics": diagnostics, "changed": False})
            continue
        camera = parsed.get("camera")
        if not camera:
            diagnostics.append({
                "code": "camera_orbit_skipped",
                "severity": "warning",
                "message": "结构化 orbit 机位缺少可改写的 setCamera，保留原代码",
                "shot_ref": shot_ref,
            })
            results.append({"code": code, "diagnostics": diagnostics, "changed": False})
            continue
        name = str(anchor.get("name") or "").strip()
        actor_pos = actors.get(name)
        # 前端沙箱对 moveActor 隐式创建的角色默认 facing=0；这里保持同口径。
        facing = facings.get(name, 0.0)
        if actor_pos is None:
            diagnostics.append({
                "code": "camera_orbit_actor_missing",
                "severity": "warning",
                "message": f"结构化 orbit 指向的角色「{name}」不在当前链状态，保留原机位",
                "shot_ref": shot_ref,
            })
            results.append({"code": code, "diagnostics": diagnostics, "changed": False})
            continue
        next_camera = camera_from_orbit(camera, actor_pos, facing, anchor)
        if next_camera is None:
            diagnostics.append({
                "code": "camera_orbit_invalid",
                "severity": "warning",
                "message": f"角色「{name}」的结构化 orbit 参数非法，保留原机位",
                "shot_ref": shot_ref,
            })
            results.append({"code": code, "diagnostics": diagnostics, "changed": False})
            continue
        # orbit 只按角色环位/距离求 eye，不看墙体：门在人物前方时会把相机
        # 甩到门墙另一侧（真机 2026-12-03 故事板3 分镜7/10）。统一做视线
        # 穿墙检查，必要时绕焦点旋转到墙前的可行角度。
        next_camera, wall_note = ensure_camera_clear_of_stage(
            next_camera, (item or {}).get("stage_blocks") or ())
        if wall_note:
            diagnostics.append({
                "code": "camera_wall_clamped",
                "severity": "warning",
                "message": wall_note,
                "shot_ref": shot_ref,
            })
        next_code = rewrite_set_camera(code, next_camera)
        results.append({
            "code": next_code,
            "diagnostics": diagnostics,
            "changed": next_code != code,
        })
    return results


def validate_camera_orbit_structure(parsed: Dict[str, Any]) -> List[Dict[str, Any]]:
    """校验 relative_to_character 的结构化 orbit 字段（硬门禁输入）。"""
    errors: List[Dict[str, Any]] = []
    for group in (parsed.get("shot_groups") or []):
        if not isinstance(group, dict):
            continue
        for shot in (group.get("shots") or []):
            if not isinstance(shot, dict):
                continue
            relative = _relative_anchor(shot.get("spatial_layout"))
            if not relative:
                # 空对象 {} 与 null/缺字段同义：模型在没有在场角色的镜头用 {} 占位，
                # 求解器 get_camera_orbit_anchor() 同样按「无 orbit 意图」跳过（见
                # 上方 `if not relative: return None`）。这里保持同一口径，只对真正
                # 写了部分意图的 relative_to_character 做硬门禁，避免 {} 把整段
                # 任务硬阻断（真机 2026-12-07 task 313 段 10 s001 无人物镜头）。
                continue
            shot_ref = str(shot.get("shot_id") or shot.get("shot_number") or "")
            field = "spatial_layout.camera_anchor.relative_to_character"
            name = str(relative.get("name") or "").strip()
            if not name:
                errors.append({
                    "code": "camera_orbit_actor_missing",
                    "severity": "error",
                    "field": f"{field}.name",
                    "shot_ref": shot_ref,
                    "message": "角色相对机位缺少 character name，无法按 orbit 重算 setCamera",
                })
                continue
            if "orbit_degrees" not in relative or relative.get("orbit_degrees") is None:
                errors.append({
                    "code": "camera_orbit_missing",
                    "severity": "error",
                    "field": f"{field}.orbit_degrees",
                    "shot_ref": shot_ref,
                    "message": f"角色「{name}」的相对机位缺少数值 orbit_degrees",
                })
            elif parse_orbit_degrees(relative.get("orbit_degrees")) is None:
                errors.append({
                    "code": "camera_orbit_invalid",
                    "severity": "error",
                    "field": f"{field}.orbit_degrees",
                    "shot_ref": shot_ref,
                    "message": f"角色「{name}」的 orbit_degrees 不是有限数值",
                })
            for key in ("distance_m", "eye_height_m"):
                if key in relative and relative.get(key) is not None and _finite_number(relative.get(key)) is None:
                    errors.append({
                        "code": "camera_orbit_invalid",
                        "severity": "error",
                        "field": f"{field}.{key}",
                        "shot_ref": shot_ref,
                        "message": f"角色「{name}」的 {key} 不是有限数值",
                    })
    return errors
