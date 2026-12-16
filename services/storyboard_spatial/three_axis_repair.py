"""相邻镜越轴（180° 轴线）**修复策略层**（商业实现）。

从社区公共层 ``three_axis.py`` 拆出的修复半边：机位关于轴线的水平镜像
（``mirror_camera``）、30° 规则沿圆弧推开（``rotate_camera_about``）、候选
机位三重校验（``validate_camera``：仍在画 / 不新增拍后脑 / 不穿墙不出界）
与整段顺序修复（``repair_axis_sequence``，含写回 three_scene_code 与诊断
生成）。解析、链重放与判定口径复用留守公共层 three_axis.py，配置常量
复用主仓 config（全局常量集中管理）。

分层同既有先例：``three_framing``（公共测量层）/ ``three_framing_repair``
（商业修复层）/ ``three_collision`` / ``three_slot_anchor``。社区无商业包
（或老商业包未提供本入口）时，调用方只出 ``axis_crossing`` 诊断、不改机位。

真机来源（2026-12-08 world311 第1集 storyboard 136）：分镜4 机位在
「赵志高-王小胖」轴线一侧 3.11m，分镜5 在另一侧 3.20m，绕焦点方位角相差
176.8°——观众看到的角色左右关系整体翻转。镜像后落点与分镜4 仅差 13.5°、
间距 0.76m（越轴没了但变成同机位跳切），故修复必须再走 30° 规则推开；
写回代码时坐标保留两位小数会带来约 0.2° 角度损失，故推开目标多留 1° 余量
（不留余量时落库机位实测只有 29.93°，等于规则没生效）。

唯一把返回代码写回 three_scene_code 的挂点是拆分发布终检
（script_split_engine._repair_axis_crossing）；预览只消费 diagnostics，
不采用返回的 code（落库 setCamera 是机位唯一真源）。
"""
import math
from typing import Any, Dict, List, Optional, Sequence

from config.three_scene_constants import ThreeSceneAxisConstants
from config.three_world_binding_constants import ThreeWorldBindingConstants

from services.storyboard_spatial.three_axis import (
    actor_in_frame,
    axis_crossing_message,
    azimuth_gap_deg,
    detect_axis_crossing,
    in_frame_names_for_state,
    replay_chain_state,
    resolve_axis,
)
from services.storyboard_spatial.three_code import normalize_three_scene_code
from services.storyboard_spatial.three_framing import (
    DEFAULT_FRAMING_ASPECT,
    RING_BACK_DEG,
    parse_three_code,
    rewrite_set_camera,
    ring_degrees,
)

_Camera = Dict[str, Any]


def mirror_camera(camera: _Camera, axis: Dict[str, Any]) -> _Camera:
    """机位关于轴线做水平镜像（eye 与 target 一起反射）。

    镜像保持到轴线的距离、机位高度、fov 与构图关系，是标准的跳轴修正；
    镜像后相机落到轴线另一侧，与上一镜同侧。
    """
    ax, az = float(axis["a"][0]), float(axis["a"][1])
    dx, dz = float(axis["dir"][0]), float(axis["dir"][1])

    def reflect(point: Sequence[float]) -> tuple:
        vx = float(point[0]) - ax
        vz = float(point[2]) - az
        along = vx * dx + vz * dz
        return (
            ax + along * dx - (vx - along * dx),
            float(point[1]),
            az + along * dz - (vz - along * dz),
        )

    return {
        "eye": reflect(camera["eye"]),
        "target": reflect(camera["target"]),
        "fov": camera.get("fov"),
    }


def rotate_camera_about(camera: _Camera, anchor, delta_deg: float) -> _Camera:
    """机位（eye 与 target）绕锚点在水平面内旋转 delta_deg，高度/fov 不变。"""
    rad = math.radians(float(delta_deg))
    cos_a, sin_a = math.cos(rad), math.sin(rad)

    def rotate(point: Sequence[float]) -> tuple:
        vx = float(point[0]) - float(anchor[0])
        vz = float(point[2]) - float(anchor[1])
        return (
            float(anchor[0]) + vx * cos_a - vz * sin_a,
            float(point[1]),
            float(anchor[1]) + vx * sin_a + vz * cos_a,
        )

    return {
        "eye": rotate(camera["eye"]),
        "target": rotate(camera["target"]),
        "fov": camera.get("fov"),
    }


def _point_in_block(point: Sequence[float], block: Dict[str, Any], margin: float) -> bool:
    try:
        min_x, max_x = float(block["min_x"]), float(block["max_x"])
        min_z, max_z = float(block["min_z"]), float(block["max_z"])
        base = float(block.get("y") or 0.0)
        height = float(block.get("h") or 0.0)
    except (KeyError, TypeError, ValueError):
        return False
    x, y, z = float(point[0]), float(point[1]), float(point[2])
    if not (min_x - margin <= x <= max_x + margin and min_z - margin <= z <= max_z + margin):
        return False
    return base <= y <= base + height


def _sight_blocked(camera: _Camera, stage_blocks: Sequence[Dict[str, Any]]) -> bool:
    """eye→target 连线是否被体块挡住（避开两端采样）。"""
    if not stage_blocks:
        return False
    eye, target = camera["eye"], camera["target"]
    samples = max(2, int(ThreeSceneAxisConstants.SIGHT_SAMPLES))
    t_start, t_end = ThreeSceneAxisConstants.SIGHT_T_RANGE
    for index in range(samples):
        t = t_start + (t_end - t_start) * index / float(samples - 1)
        point = (
            float(eye[0]) + (float(target[0]) - float(eye[0])) * t,
            float(eye[1]) + (float(target[1]) - float(eye[1])) * t,
            float(eye[2]) + (float(target[2]) - float(eye[2])) * t,
        )
        for block in stage_blocks:
            if _point_in_block(point, block, 0.0):
                return True
    return False


def validate_camera(
    camera: _Camera,
    actors: Dict[str, Any],
    facings: Dict[str, float],
    in_frame_names: Sequence[str],
    aspect: float = DEFAULT_FRAMING_ASPECT,
    original: Optional[_Camera] = None,
    stage_blocks: Sequence[Dict[str, Any]] = (),
    bounds: Optional[Dict[str, float]] = None,
) -> Optional[str]:
    """三重校验：通过返回 None，否则返回失败原因（供诊断文案）。

    1. 原机位在画的角色仍在画——以**原机位**的真实视锥为准（声明名单常含
       机位身后的角色，拿它当「必须入画」会让合法候选被误拒）；
    2. 不新增「拍后脑」——原机位就在背后的角色不追究（fail-open）；
    3. 不穿墙/不出界：eye 不嵌体块、不出世界地面范围、视线不被体块遮挡。
    """
    if original is not None:
        required = [
            name for name, pos in actors.items() if actor_in_frame(original, pos, aspect)
        ]
    else:
        required = [name for name in (in_frame_names or []) if name in actors]
    for name in required:
        if not actor_in_frame(camera, actors[name], aspect):
            return f"「{name}」不再入画"

    for name, pos in actors.items():
        if not actor_in_frame(camera, pos, aspect):
            continue
        ring = ring_degrees(camera["eye"], pos, float(facings.get(name, 0.0)))
        if ring is None or abs(ring) <= RING_BACK_DEG:
            continue
        if original is not None:
            original_ring = ring_degrees(original["eye"], pos, float(facings.get(name, 0.0)))
            if original_ring is not None and abs(original_ring) > RING_BACK_DEG:
                continue  # 原机位就在背后，不新增问题
        return f"「{name}」落到背后约 {abs(ring):.0f}°"

    if bounds:
        try:
            min_x, max_x = float(bounds["min_x"]), float(bounds["max_x"])
            min_z, max_z = float(bounds["min_z"]), float(bounds["max_z"])
        except (KeyError, TypeError, ValueError):
            min_x = max_x = min_z = max_z = None
        if min_x is not None:
            margin = float(ThreeWorldBindingConstants.CAMERA_OUTSIDE_MARGIN)
            ex, ez = float(camera["eye"][0]), float(camera["eye"][2])
            if (ex < min_x - margin or ex > max_x + margin
                    or ez < min_z - margin or ez > max_z + margin):
                return "机位落到场景世界地面范围外"

    for block in stage_blocks or ():
        if _point_in_block(camera["eye"], block, ThreeSceneAxisConstants.BLOCK_MARGIN_M):
            return f"机位嵌入体块「{block.get('name') or ''}」"

    if _sight_blocked(camera, stage_blocks or ()):
        return "机位到焦点的视线被体块遮挡"

    return None


def _repair_candidates(
    cur_camera: _Camera,
    prev_camera: _Camera,
    axis: Dict[str, Any],
) -> List[_Camera]:
    """修复候选（按优先级）：镜像+推开（远离上一镜方向）、镜像+推开（反方向）、纯镜像。"""
    mirrored = mirror_camera(cur_camera, axis)
    anchor = axis["anchor"]
    min_sep = (
        ThreeSceneAxisConstants.MIN_SEPARATION_DEG
        + ThreeSceneAxisConstants.SEPARATION_MARGIN_DEG
    )
    gap = azimuth_gap_deg(prev_camera, mirrored, anchor)
    if abs(gap) >= min_sep:
        return [mirrored]
    need = min_sep - abs(gap)
    direction = 1.0 if gap >= 0 else -1.0
    return [
        rotate_camera_about(mirrored, anchor, direction * need),
        rotate_camera_about(mirrored, anchor, -direction * need),
        mirrored,
    ]


def repair_axis_sequence(
    items: Sequence[Dict[str, Any]],
    aspect: float = DEFAULT_FRAMING_ASPECT,
    seed_codes: Sequence[Any] = (),
    diagnose_only: bool = False,
    stage_blocks: Sequence[Dict[str, Any]] = (),
    bounds: Optional[Dict[str, float]] = None,
) -> List[Dict[str, Any]]:
    """按镜序判定相邻越轴并修复，返回每镜 ``{'code','changed','diagnostics',
    'crossing','camera'}``（与公共层 detect_axis_crossings 同形态）。

    ``items`` 每项：``{'code', 'in_frame_names'?, 'shot_ref'?}``；``seed_codes``
    为段首镜的链头播种。``diagnose_only=True`` 只出诊断不改代码（预览读侧
    用，落库 setCamera 是机位唯一真源）。

    链式：修复后的机位作为下一镜的比较基准；跨 ``startScene``、无代码镜、
    定不出轴线的镜都是比较边界（不跨镜判定）。
    """
    results: List[Dict[str, Any]] = []
    chain: List[str] = [str(code or "") for code in (seed_codes or []) if str(code or "").strip()]
    prev_axis: Optional[Dict[str, Any]] = None
    prev_camera: Optional[_Camera] = None
    prev_ref = ""

    for item in items or []:
        code = str(item.get("code") or "")
        shot_ref = str(item.get("shot_ref") or "")
        result: Dict[str, Any] = {
            "code": code,
            "changed": False,
            "diagnostics": [],
            "crossing": False,
            "camera": None,
        }
        results.append(result)
        if not normalize_three_scene_code(code).strip():
            prev_axis, prev_camera, prev_ref = None, None, ""
            continue

        parsed = parse_three_code(code)
        if parsed.get("reset"):
            chain = []
            prev_axis, prev_camera, prev_ref = None, None, ""
        chain.append(code)
        camera = parsed.get("camera")
        result["camera"] = camera
        if not camera:
            prev_axis, prev_camera, prev_ref = None, None, ""
            continue

        actors, facings = replay_chain_state(chain)
        in_frame_names = in_frame_names_for_state(
            actors, item.get("in_frame_names"), camera, aspect,
        )
        axis = resolve_axis(actors, facings, in_frame_names, camera, aspect)
        crossing = detect_axis_crossing(prev_axis, prev_camera, axis, camera)
        if crossing and axis:
            result["crossing"] = True
            base_message = axis_crossing_message(crossing, prev_ref, shot_ref)
            repaired_camera: Optional[_Camera] = None
            reject_reason = ""
            if not diagnose_only:
                for candidate in _repair_candidates(camera, prev_camera, axis):
                    reason = validate_camera(
                        candidate, actors, facings, in_frame_names, aspect,
                        original=camera, stage_blocks=stage_blocks, bounds=bounds,
                    )
                    if reason:
                        reject_reason = reason
                        continue
                    if detect_axis_crossing(prev_axis, prev_camera, axis, candidate):
                        reject_reason = "候选机位仍然越轴"
                        continue
                    repaired_camera = candidate
                    break

            if repaired_camera is not None:
                code = rewrite_set_camera(code, repaired_camera)
                chain[-1] = code
                result["code"] = code
                result["changed"] = True
                result["camera"] = repaired_camera
                gap = abs(azimuth_gap_deg(prev_camera, repaired_camera, axis["anchor"]))
                result["diagnostics"].append({
                    "code": ThreeSceneAxisConstants.DIAG_REPAIRED,
                    "severity": "info",
                    "shot_ref": shot_ref,
                    "message": (
                        f"{base_message}；已把本镜机位调整到与上一镜同侧"
                        f"（eye=({repaired_camera['eye'][0]:.2f}, {repaired_camera['eye'][1]:.2f},"
                        f" {repaired_camera['eye'][2]:.2f})），与上一镜方位角差 {gap:.0f}°"
                    ),
                })
                if gap < ThreeSceneAxisConstants.MIN_SEPARATION_DEG:
                    result["diagnostics"].append({
                        "code": ThreeSceneAxisConstants.DIAG_JUMP_CUT,
                        "severity": "warning",
                        "shot_ref": shot_ref,
                        "message": (
                            f"越轴已修复，但本镜与上一镜（{prev_ref or '前一镜'}）机位方位角"
                            f"仅差 {gap:.0f}°（<{ThreeSceneAxisConstants.MIN_SEPARATION_DEG:.0f}°），"
                            "有同机位跳切风险，建议在 3D 编辑器里再拉开角度或改景别"
                        ),
                    })
                camera = repaired_camera
            else:
                suffix = f"；自动修复被拒（{reject_reason}）" if reject_reason else ""
                result["diagnostics"].append({
                    "code": ThreeSceneAxisConstants.DIAG_CROSSING,
                    "severity": "warning",
                    "shot_ref": shot_ref,
                    "message": f"{base_message}{suffix}",
                })

        prev_axis, prev_camera, prev_ref = axis, camera, shot_ref

    return results


__all__ = [
    "mirror_camera",
    "repair_axis_sequence",
    "rotate_camera_about",
    "validate_camera",
]
