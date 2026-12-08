"""相邻分镜越轴（180° 轴线）判定与机位修复（社区/企业通用纯几何层）。

**为什么需要**：既有守卫（站位碰撞、景别取景、槽位锚定、desc_facing_back
正反面诊断）全是**单镜内部**检查——只看「这一镜拍得对不对」，从不比较相邻
两镜的机位关系。真机 2026-12-08 world311 第1集分镜4→5：分镜4 机位在
赵志高-王小胖轴线一侧 3.11m，分镜5 在另一侧 3.20m，绕焦点方位角相差
176.8°，观众看到的角色左右关系整体翻转，无人拦截。

**判定用「侧」不用「视线夹角」**：正反打两镜的视线方向天然接近 180°，但
相机始终在轴线同侧，是合法机位；按视线夹角判会把正反打全部误伤。因此本模块
只比较**相机位置相对轴线的带符号侧**。

**轴线选取**（解析不出就 fail-open 跳过，绝不误报）：
- 两镜共同在画角色 ≥2 人 → 两人连线（经典 180° 轴线）；
- 共同在画恰好 1 人 → 该角色的 facing 视线直线（脸左/脸右两侧）；
- 无共同在画角色、跨 location 段、无 setCamera → 豁免；
- 两镜之间轴线方向自身旋转 > ``MAX_AXIS_ROTATION_DEG``（角色站位重组或
  本人大幅转身）→ 豁免；
- 任一侧相机贴轴（≤ ``MIN_SIDE_DIST_M``）→ 骑轴豁免。

**修复**（纯几何、幂等、可回退）：把越轴那一镜的机位关于轴线做水平镜像
（eye/target 一起反射，高度/距离/fov 不变），再按 30° 规则沿绕轴线锚点的
圆弧推开，避免与上一镜变成同机位跳切；候选机位必须通过三重校验
（必须入画角色仍在画、不新增拍后脑、不穿墙/不出界/视线不被体块遮挡），
全部候选失败则**保留原机位只落诊断**（fail-open，绝不产出更差的机位）。

本模块只依赖 three_code / three_framing 的社区公共解析层，不 import 任何
商业修复实现，社区版与预览读侧都能直接调用。
"""
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from config.three_scene_constants import ThreeSceneAxisConstants

from .three_code import normalize_three_scene_code
from .three_framing import (
    DEFAULT_FRAMING_ASPECT,
    RING_BACK_DEG,
    match_actor_names,
    parse_three_code,
    rewrite_set_camera,
    ring_degrees,
    update_actor_facings,
)

_XZ = Tuple[float, float]
_Camera = Dict[str, Any]


# ---------------------------------------------------------------------------
# 链状态重放
# ---------------------------------------------------------------------------


def replay_chain_state(codes: Sequence[Any]) -> Tuple[Dict[str, _XZ], Dict[str, float]]:
    """按镜序重放链状态 → ({角色: (x, z)}, {角色: facing 度})。

    口径与前端重放一致：遇到 ``startScene(`` 清空（换场），``makeActor`` /
    ``moveActor`` 覆盖站位，``makeActor`` 未写 facing 取 0°、``moveActor``
    未写 facing 保留上一镜朝向。
    """
    actors: Dict[str, _XZ] = {}
    facings: Dict[str, float] = {}
    for raw in codes or []:
        text = str(raw or "")
        if not text.strip():
            continue
        parsed = parse_three_code(text)
        if parsed.get("reset"):
            actors.clear()
            facings.clear()
        actors.update(parsed.get("actors") or {})
        update_actor_facings(text, facings)
    return actors, facings


# ---------------------------------------------------------------------------
# 相机几何
# ---------------------------------------------------------------------------


def _camera_basis(camera: _Camera):
    """相机基向量 (forward, right, up)；退化（eye≈target）返回 None。"""
    eye, target = camera["eye"], camera["target"]
    fx = float(target[0]) - float(eye[0])
    fy = float(target[1]) - float(eye[1])
    fz = float(target[2]) - float(eye[2])
    norm = math.sqrt(fx * fx + fy * fy + fz * fz)
    if norm < 1e-6:
        return None
    fx, fy, fz = fx / norm, fy / norm, fz / norm
    # right = forward × up(0,1,0) = (-fz, 0, fx)；俯仰接近 ±90° 时退化取 +X
    rx, rz = -fz, fx
    rn = math.hypot(rx, rz)
    if rn < 1e-6:
        rx, rz = 1.0, 0.0
    else:
        rx, rz = rx / rn, rz / rn
    ry = 0.0
    # up = right × forward
    ux = ry * fz - rz * fy
    uy = rz * fx - rx * fz
    uz = rx * fy - ry * fx
    return (fx, fy, fz), (rx, ry, rz), (ux, uy, uz)


def actor_in_frame(
    camera: Optional[_Camera],
    actor_xz: _XZ,
    aspect: float = DEFAULT_FRAMING_ASPECT,
) -> bool:
    """角色是否在机位视锥内（任一身体采样高度命中即算在画）。

    镜像前端 ``cameraSeesActors`` 的视锥投影口径：three.js 的 fov 是垂直
    视场角，水平半视场正切 = tan(fov/2) × 画幅宽高比。
    """
    if not camera:
        return False
    basis = _camera_basis(camera)
    if not basis:
        return False
    (f, r, u) = basis
    try:
        fov = float(camera.get("fov") or 50.0)
    except (TypeError, ValueError):
        fov = 50.0
    tan_v = math.tan(math.radians(fov) / 2.0)
    tan_h = tan_v * float(aspect or DEFAULT_FRAMING_ASPECT)
    margin = ThreeSceneAxisConstants.FRUSTUM_MARGIN
    eye = camera["eye"]
    for height in ThreeSceneAxisConstants.VISIBLE_SAMPLE_HEIGHTS:
        px = float(actor_xz[0]) - float(eye[0])
        py = float(height) - float(eye[1])
        pz = float(actor_xz[1]) - float(eye[2])
        depth = px * f[0] + py * f[1] + pz * f[2]
        if depth <= ThreeSceneAxisConstants.MIN_DEPTH_M:
            continue
        x = px * r[0] + py * r[1] + pz * r[2]
        y = px * u[0] + py * u[1] + pz * u[2]
        if abs(x) <= depth * tan_h * margin and abs(y) <= depth * tan_v * margin:
            return True
    return False


def azimuth_deg(point: Sequence[float], anchor: _XZ) -> float:
    """点相对锚点的水平方位角（度，atan2(dz, dx)，范围 -180~180）。"""
    return math.degrees(
        math.atan2(float(point[2]) - float(anchor[1]), float(point[0]) - float(anchor[0]))
    )


def rotate_camera_about(camera: _Camera, anchor: _XZ, delta_deg: float) -> _Camera:
    """机位（eye 与 target）绕锚点在水平面内旋转 delta_deg，高度/fov 不变。"""
    rad = math.radians(float(delta_deg))
    cos_a, sin_a = math.cos(rad), math.sin(rad)

    def rotate(point: Sequence[float]) -> Tuple[float, float, float]:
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


def mirror_camera(camera: _Camera, axis: Dict[str, Any]) -> _Camera:
    """机位关于轴线做水平镜像（eye 与 target 一起反射）。

    镜像保持到轴线的距离、机位高度、fov 与构图关系，是标准的跳轴修正；
    镜像后相机落到轴线另一侧，与上一镜同侧。
    """
    ax, az = float(axis["a"][0]), float(axis["a"][1])
    dx, dz = float(axis["dir"][0]), float(axis["dir"][1])

    def reflect(point: Sequence[float]) -> Tuple[float, float, float]:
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


# ---------------------------------------------------------------------------
# 轴线
# ---------------------------------------------------------------------------


def resolve_axis(
    actors: Dict[str, _XZ],
    facings: Dict[str, float],
    in_frame_names: Optional[Sequence[str]] = None,
    camera: Optional[_Camera] = None,
    aspect: float = DEFAULT_FRAMING_ASPECT,
) -> Optional[Dict[str, Any]]:
    """本镜的轴线：``{'kind','names','a','b','anchor','dir'}``；定不出返回 None。

    - 共同在画角色 ≥2 → ``kind='pair'``：焦点角色（离 target 最近）与其最近
      的另一名在画角色连线；``names`` 按名字排序固定顺序，保证两镜的轴线
      方向可比（否则角色互换站位会假翻转）。
    - 恰好 1 人 → ``kind='single'``：该角色 facing 视线直线。
    - ``in_frame_names`` 缺失时按真实视锥几何兜底（不猜文字）。
    """
    if not actors:
        return None
    declared = match_actor_names(list(actors.keys()), list(in_frame_names or []))
    if camera:
        # 建轴只认真实在画的角色：声明名单（characters_present 等）常把
        # 机位身后的角色也列进去，拿它建轴会凭空造出一条轴线。
        visible = [name for name, pos in actors.items() if actor_in_frame(camera, pos, aspect)]
        names = [name for name in declared if name in visible] or visible
    else:
        names = declared
    if not names:
        return None

    if len(names) >= 2:
        if camera:
            target = camera["target"]
            focus = min(
                names,
                key=lambda n: math.hypot(
                    float(actors[n][0]) - float(target[0]),
                    float(actors[n][1]) - float(target[2]),
                ),
            )
        else:
            focus = sorted(names)[0]
        others = [name for name in names if name != focus]
        partner = min(
            others,
            key=lambda n: math.hypot(
                float(actors[n][0]) - float(actors[focus][0]),
                float(actors[n][1]) - float(actors[focus][1]),
            ),
        )
        ordered = sorted([focus, partner])
        a, b = actors[ordered[0]], actors[ordered[1]]
        span = math.hypot(float(b[0]) - float(a[0]), float(b[1]) - float(a[1]))
        if span < ThreeSceneAxisConstants.MIN_PAIR_DIST_M:
            return None
        return {
            "kind": "pair",
            "names": ordered,
            "a": (float(a[0]), float(a[1])),
            "b": (float(b[0]), float(b[1])),
            "anchor": ((float(a[0]) + float(b[0])) / 2.0, (float(a[1]) + float(b[1])) / 2.0),
            "dir": ((float(b[0]) - float(a[0])) / span, (float(b[1]) - float(a[1])) / span),
        }

    name = names[0]
    facing = float(facings.get(name, 0.0))
    rad = math.radians(facing)
    direction = (math.sin(rad), math.cos(rad))
    pos = (float(actors[name][0]), float(actors[name][1]))
    return {
        "kind": "single",
        "names": [name],
        "a": pos,
        "b": (pos[0] + direction[0], pos[1] + direction[1]),
        "anchor": pos,
        "dir": direction,
    }


def _axis_side(eye: Sequence[float], axis: Dict[str, Any]) -> float:
    """eye 相对轴线的带符号水平距离（米）：正负号即在哪一侧。"""
    vx = float(eye[0]) - float(axis["a"][0])
    vz = float(eye[2]) - float(axis["a"][1])
    dx, dz = float(axis["dir"][0]), float(axis["dir"][1])
    return dx * vz - dz * vx


def detect_axis_crossing(
    prev_axis: Optional[Dict[str, Any]],
    prev_camera: Optional[_Camera],
    cur_axis: Optional[Dict[str, Any]],
    cur_camera: Optional[_Camera],
) -> Optional[Dict[str, Any]]:
    """相邻两镜是否越轴；越轴返回事实字典，否则 None。

    判定链（任一不满足即放行）：轴线主体相同 → 轴线自身旋转未超限 →
    相机在轴线两侧（侧符号相反）→ 两侧都离轴足够远（骑轴豁免）。
    """
    if not prev_axis or not cur_axis or not prev_camera or not cur_camera:
        return None
    if prev_axis.get("kind") != cur_axis.get("kind"):
        return None
    if sorted(prev_axis.get("names") or []) != sorted(cur_axis.get("names") or []):
        return None

    prev_dir = prev_axis["dir"]
    cur_dir = cur_axis["dir"]
    dot = float(prev_dir[0]) * float(cur_dir[0]) + float(prev_dir[1]) * float(cur_dir[1])
    # 无向直线夹角（折叠到 0~90）：角色互换站位不改变直线，不算轴线旋转
    rotation = math.degrees(math.acos(min(1.0, abs(dot))))
    if rotation > ThreeSceneAxisConstants.MAX_AXIS_ROTATION_DEG:
        return None
    if dot < 0:
        cur_dir = (-float(cur_dir[0]), -float(cur_dir[1]))

    prev_side = _axis_side(prev_camera["eye"], {**prev_axis, "dir": prev_dir})
    cur_side = _axis_side(cur_camera["eye"], {**cur_axis, "dir": cur_dir})
    if prev_side * cur_side >= 0:
        return None
    if min(abs(prev_side), abs(cur_side)) < ThreeSceneAxisConstants.MIN_SIDE_DIST_M:
        return None
    return {
        "kind": prev_axis.get("kind"),
        "names": list(cur_axis.get("names") or []),
        "prev_side": prev_side,
        "cur_side": cur_side,
        "axis_rotation_deg": rotation,
        "prev_azimuth": azimuth_deg(prev_camera["eye"], prev_axis["anchor"]),
        "cur_azimuth": azimuth_deg(cur_camera["eye"], cur_axis["anchor"]),
    }


def azimuth_gap_deg(camera_a: _Camera, camera_b: _Camera, anchor: _XZ) -> float:
    """两机位绕锚点的方位角差（度，折叠到 -180~180）。"""
    diff = azimuth_deg(camera_b["eye"], anchor) - azimuth_deg(camera_a["eye"], anchor)
    return (diff + 180.0) % 360.0 - 180.0


# ---------------------------------------------------------------------------
# 修复候选校验
# ---------------------------------------------------------------------------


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
    actors: Dict[str, _XZ],
    facings: Dict[str, float],
    in_frame_names: Sequence[str],
    aspect: float = DEFAULT_FRAMING_ASPECT,
    original: Optional[_Camera] = None,
    stage_blocks: Sequence[Dict[str, Any]] = (),
    bounds: Optional[Dict[str, float]] = None,
) -> Optional[str]:
    """三重校验：通过返回 None，否则返回失败原因（供诊断文案）。

    1. 原本在画的角色仍在画——以**原机位**的真实视锥为准（声明名单常含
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
            from config.three_world_binding_constants import ThreeWorldBindingConstants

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


# ---------------------------------------------------------------------------
# 序列级入口
# ---------------------------------------------------------------------------


def _in_frame_names_for_state(
    actors: Dict[str, _XZ],
    declared: Optional[Sequence[str]],
    camera: Optional[_Camera],
    aspect: float,
) -> List[str]:
    """本镜参与建轴的在画角色名。

    ``declared``（characters_present / character_desc / 描述【【名】】）是
    「应该入画」的口径，LLM 常把机位身后的角色也列进去——真机分镜6
    character_desc 写了李卫国，但他站在机位背后。因此建轴只认**声明且真实
    在画**的角色；声明名单全都不在画时退回纯几何在画集合（不猜文字）。
    """
    if not camera:
        return match_actor_names(list(actors.keys()), list(declared or []))
    visible = [name for name, pos in actors.items() if actor_in_frame(camera, pos, aspect)]
    declared_names = match_actor_names(list(actors.keys()), list(declared or []))
    kept = [name for name in declared_names if name in visible]
    return kept or visible


def repair_axis_sequence(
    items: Sequence[Dict[str, Any]],
    aspect: float = DEFAULT_FRAMING_ASPECT,
    seed_codes: Sequence[Any] = (),
    diagnose_only: bool = False,
    stage_blocks: Sequence[Dict[str, Any]] = (),
    bounds: Optional[Dict[str, float]] = None,
) -> List[Dict[str, Any]]:
    """按镜序判定相邻越轴并修复，返回每镜 ``{'code','changed','diagnostics',
    'crossing','camera'}``（与 repair_code_sequence 同形态，调用方按序回写）。

    ``items`` 每项：``{'code', 'in_frame_names'?, 'shot_ref'?}``；``seed_codes``
    为段首镜的链头播种（上一镜代码/布景世界）。``diagnose_only=True`` 只出
    诊断不改代码（预览读侧用，落库 setCamera 是机位唯一真源）。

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
            # 无代码镜是链边界：不跨镜比较
            prev_axis, prev_camera, prev_ref = None, None, ""
            continue

        parsed = parse_three_code(code)
        if parsed.get("reset"):
            # startScene = 换场/新序列：坐标世界都换了，不跨镜比较
            chain = []
            prev_axis, prev_camera, prev_ref = None, None, ""
        chain.append(code)
        camera = parsed.get("camera")
        result["camera"] = camera
        if not camera:
            prev_axis, prev_camera, prev_ref = None, None, ""
            continue

        actors, facings = replay_chain_state(chain)
        in_frame_names = _in_frame_names_for_state(
            actors, item.get("in_frame_names"), camera, aspect,
        )
        axis = resolve_axis(actors, facings, in_frame_names, camera, aspect)
        crossing = detect_axis_crossing(prev_axis, prev_camera, axis, camera)
        if crossing and axis:
            result["crossing"] = True
            names_text = "、".join(crossing["names"])
            kind_text = "两人连线" if crossing["kind"] == "pair" else "视线"
            base_message = (
                f"与上一镜（{prev_ref or '前一镜'}）越轴：两镜共同在画角色"
                f"「{names_text}」的{kind_text}轴线两侧，机位分别在轴线两侧"
                f"（{abs(crossing['prev_side']):.2f}m / {abs(crossing['cur_side']):.2f}m），"
                f"绕轴线锚点方位角相差 {abs(crossing['cur_azimuth'] - crossing['prev_azimuth']):.0f}°"
            )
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
                        f"{base_message}；已把本镜机位关于该轴线镜像到上一镜同侧"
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
                    "message": (
                        f"{base_message}——观众看到的角色左右关系会整体翻转；"
                        f"应把本镜机位移到轴线另一侧（与上一镜同侧）{suffix}"
                    ),
                })

        prev_axis, prev_camera, prev_ref = axis, camera, shot_ref

    return results


__all__ = [
    "actor_in_frame",
    "azimuth_deg",
    "azimuth_gap_deg",
    "detect_axis_crossing",
    "mirror_camera",
    "repair_axis_sequence",
    "replay_chain_state",
    "resolve_axis",
    "rotate_camera_about",
    "validate_camera",
]
