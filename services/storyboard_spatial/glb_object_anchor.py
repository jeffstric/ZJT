"""GLB 场景参照物锚定守卫（glb_object_anchor）。

背景（真机 2026-12-20 画布工作流 14 分镜 1–2）：拆分提示词带着 GLB 场景的世界坐标
空间元数据（房间 5.02×4.5m、「顶部卷帘门」在 z=-2.17），模型仍把「站在半落铁卷闸
下」的角色摆到 z=2.6——出了房间，还在卷帘门的相反一侧。越界钳制只能把人拉回
房间内，修不了「点名了参照物却站反」。

与 three_slot_anchor 的分工：那边靠关键词从槽位文本猜 fixture，刻意只认触碰类、
不做家具邻接修正（怕误伤走位）。本守卫不猜——**由模型在角色调用里显式点名
参照物**（makeActor/moveActor 的 options 写 near: '<元数据清单里的物体名>'），
服务端只校验声明与坐标是否自洽：

- 站位离所点名的物体占地超过 MAX_ANCHOR_DISTANCE_METERS → 视为坐标写反/写飞，
  吸附到物体旁（落在角色当前所在的一侧；房间范围已知而该侧贴墙/出房间时改落
  另一侧）。已在物体附近的不动。
- 吸附前后站位分居房间中心两侧（模型把房间摆反了）→ 朝向沿该轴镜像：
  「背朝卷帘门、面向房间」吸附到真实的北侧卷帘门后仍面向房间。其余情况不动朝向。
- 点名的物体不在清单里、或匹配到多件 → 只出告警不动坐标（fail-open）。

facing 是 three.js rotation.y（0=+Z、90=+X），不是罗盘方位。纯函数、幂等、零 LLM。
挂点：发布终检（script_split_engine._run_publish_guard_repairs，先于取景守卫——
人先挪到参照物旁、机位再对准）与单镜 3D 补建/重新生成；提示词条款见
build_glb_anchor_clause。
"""
from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Tuple

from config.three_scene_constants import ThreeObjectAnchorConstants as _C

from services.storyboard_spatial.env_glbs import normalize_spatial_meta
from services.storyboard_spatial.three_code import (
    normalize_entity_name,
    normalize_three_scene_code,
)
from services.storyboard_spatial.three_collision import (
    _ACTOR_PROP_CALL_RE,
    _find_call_span,
    _split_top_level_args,
    rewrite_actor_call,
)

DIAG_SNAPPED = "three_code_anchor_snapped"                  # warning：站位已吸附到参照物旁
DIAG_FACING_MIRRORED = "three_code_anchor_facing_mirrored"  # warning：房间摆反，朝向已镜像
DIAG_UNRESOLVED = "three_code_anchor_object_unresolved"     # warning：点名的物体对不上，未校正

# 角色调用 options 里的参照物声明：near: '<物体名>'（只认字符串字面量）。
_NEAR_OPT_RE = re.compile(r"\bnear\s*:\s*['\"]([^'\"]+?)['\"]")
_FACING_OPT_RE = re.compile(r"\bfacing\s*:\s*([-+]?\d+(?:\.\d+)?)")
_NEAR_KEY_RE = re.compile(r"\bnear\s*:")  # 写了 near 键但值不是字符串字面量 → 只告警
_EPS = 1e-6


def _fmt(value: float) -> str:
    return f"{round(float(value), 2):g}"


# ----------------------------- 场景元数据 → 参照物清单 -----------------------------

def anchor_objects_from_spatial_meta(spatial_meta: Any) -> List[Dict[str, Any]]:
    """场景空间元数据（location.spatial_json 原文或已归一）→ 参照物清单。

    每件 {'name', 'key'（归一名，用于匹配）, 'x', 'z'（占地中心）, 'w', 'd'
    （占地宽/深，米）, 'rot'（绕 Y 轴弧度）, 'floor'（贴地薄物件：地毯/地垫——
    「旁边」=站到它上面）}；脏数据/空 → []（fail-open，守卫对该场景跳过）。
    """
    objects: List[Dict[str, Any]] = []
    for item in normalize_spatial_meta(spatial_meta).get("objects") or []:
        try:
            px, _py, pz = (float(v) for v in item["position"])
            w, h, d = (float(v) for v in item["size"])
        except (KeyError, TypeError, ValueError):
            continue
        if w <= 0 or d <= 0:
            continue
        key = normalize_entity_name(item.get("name"))
        if not key:
            continue
        objects.append({
            "name": str(item.get("name") or ""),
            "key": key,
            "x": px,
            "z": pz,
            "w": w,
            "d": d,
            "rot": float(item.get("rotation_y") or 0.0),
            "floor": h <= _C.FLOOR_MAX_HEIGHT and (_py - h / 2.0) <= 0.05,
        })
    return objects


# ----------------------------- 几何（物体局部坐标） -----------------------------

def _to_local(obj: Dict[str, Any], x: float, z: float) -> Tuple[float, float]:
    """世界 XZ → 物体局部坐标。rotation_y 为 three.js 绕 Y 轴弧度（世界 = R(y)·局部）。"""
    dx, dz = x - obj["x"], z - obj["z"]
    cos, sin = math.cos(obj["rot"]), math.sin(obj["rot"])
    return cos * dx - sin * dz, sin * dx + cos * dz


def _to_world(obj: Dict[str, Any], lx: float, lz: float) -> Tuple[float, float]:
    cos, sin = math.cos(obj["rot"]), math.sin(obj["rot"])
    return obj["x"] + cos * lx + sin * lz, obj["z"] - sin * lx + cos * lz


def _footprint_gap(lx: float, lz: float, obj: Dict[str, Any]) -> float:
    """站位到物体占地矩形（局部坐标）的距离；0 = 站在占地里。"""
    return math.hypot(
        max(abs(lx) - obj["w"] / 2.0, 0.0),
        max(abs(lz) - obj["d"] / 2.0, 0.0),
    )


def _clamp(value: float, low: float, high: float) -> float:
    return min(max(value, low), high)


def _in_room(x: float, z: float, room: Optional[Dict[str, float]]) -> bool:
    if not room:
        return True
    margin = _C.ROOM_EDGE_MARGIN_METERS
    return (
        room["min_x"] + margin <= x <= room["max_x"] - margin
        and room["min_z"] + margin <= z <= room["max_z"] - margin
    )


def _snap_target(
    obj: Dict[str, Any], lx: float, lz: float, room: Optional[Dict[str, float]],
) -> Tuple[float, float]:
    """吸附落点（物体局部坐标）：站到占地外 ANCHOR_REACH_METERS 处。

    沿「角色相对物体偏得更远」的那根轴贴近——贴墙的薄物件（卷帘门/挂画）恒沿
    进深轴，方桌按角色在它的哪一侧；另一根轴收进物体跨度内。贴地薄物件直接
    站到占地里离角色最近的点。
    """
    half_w, half_d = obj["w"] / 2.0, obj["d"] / 2.0
    if obj["floor"]:
        return _clamp(lx, -half_w, half_w), _clamp(lz, -half_d, half_d)
    along_x = abs(lx) / max(half_w, _EPS) >= abs(lz) / max(half_d, _EPS)
    side = -1.0 if (lx if along_x else lz) < 0 else 1.0

    def target(sign: float) -> Tuple[float, float]:
        if along_x:
            return sign * (half_w + _C.ANCHOR_REACH_METERS), _clamp(lz, -half_d, half_d)
        return _clamp(lx, -half_w, half_w), sign * (half_d + _C.ANCHOR_REACH_METERS)

    point = target(side)
    if not _in_room(*_to_world(obj, *point), room):
        point = target(-side)
    return point


def _mirrored_facing(facing: float, axis: str) -> float:
    """朝向沿轴镜像。facing 为 rotation.y 度（方向 = (sin, cos)）：
    z 轴翻转 → (sin, -cos) = 180° − facing；x 轴翻转 → (−sin, cos) = −facing。"""
    return (180.0 - facing) % 360.0 if axis == "z" else (-facing) % 360.0


# ----------------------------- 代码解析 -----------------------------

def _iter_actor_calls(text: str):
    """按出现顺序产出角色调用 (调用名, 角色名, 顶层参数列表)。

    参数列表即 [x, z, options…]（已 strip；角色名已被调用正则消费，作为第二项
    单独返回）；解析不了的调用跳过。
    """
    for match in _ACTOR_PROP_CALL_RE.finditer(text):
        call_name = match.group(1)
        if "Actor" not in call_name:
            continue
        name = (match.group(2) or "").strip()
        span = _find_call_span(text, match.end())
        if not name or span is None:
            continue
        yield call_name, name, [
            part.strip() for part in _split_top_level_args(text[span[0]:span[1]])
        ]


def _call_position(parts: List[str]) -> Optional[Tuple[float, float]]:
    """角色调用顶层参数 [x, z, options…] 里取 (x, z)；形态不规范 → None
    （按参数位取数，不从整段参数文本里捞数字）。"""
    if len(parts) < 2:
        return None
    try:
        return float(parts[0]), float(parts[1])
    except ValueError:
        return None


def _match_object(
    declared: str, objects: List[Dict[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """声明的物体名 → 清单里唯一的一件。先归一后精确匹配，再唯一包含匹配
    （「卷帘门」↔「顶部卷帘门」）；0 件 / 多于 1 件一律不成立。"""
    want = normalize_entity_name(declared)
    if not want:
        return None, "missing"
    exact = [obj for obj in objects if obj["key"] == want]
    if len(exact) == 1:
        return exact[0], None
    if exact:
        return None, "ambiguous"
    contained = [obj for obj in objects if want in obj["key"] or obj["key"] in want]
    if len(contained) == 1:
        return contained[0], None
    return None, ("ambiguous" if contained else "missing")


# ----------------------------- 守卫主函数 -----------------------------

def snap_code_actor_anchors(
    code: Any,
    objects: List[Dict[str, Any]],
    room: Optional[Dict[str, float]] = None,
    stats: Optional[Dict[str, int]] = None,
) -> Tuple[str, List[Dict[str, Any]]]:
    """按角色调用里的 near 声明校验站位，过远则吸附到参照物旁。

    每个角色只看本镜**最后一次** makeActor/moveActor（重放语义：最后一次生效；
    声明之后还有别的走位说明模型另有意图，不动）。返回 (new_code, diagnostics)，
    诊断形态同越界钳制（code/severity/message，warning 不阻断落库）。幂等。
    stats：传入 dict 则累计 calls（角色调用数）与 declared（其中点名 near 的
    数量）——模型守不守约定只能靠这组数看；不点名的角色分不出「无参照依据」
    和「漏写」，守卫对两者都不动坐标。
    """
    text = normalize_three_scene_code(code)
    if not text or not objects:
        return text, []
    last_calls: Dict[str, Tuple[str, str, List[str]]] = {}
    order: List[str] = []
    for call_name, name, parts in _iter_actor_calls(text):
        key = normalize_entity_name(name)
        if not key:
            continue
        if key not in last_calls:
            order.append(key)
        last_calls[key] = (call_name, name, parts)

    diagnostics: List[Dict[str, Any]] = []
    for key in order:
        call_name, name, parts = last_calls[key]
        if stats is not None:
            stats["calls"] = stats.get("calls", 0) + 1
        options = ",".join(parts[2:])
        declared_match = _NEAR_OPT_RE.search(options)
        if declared_match is None:
            if _NEAR_KEY_RE.search(options):
                diagnostics.append({
                    "code": DIAG_UNRESOLVED,
                    "severity": "warning",
                    "message": (
                        f"{call_name}('{name}') 的 near 不是引号包裹的物体名"
                        "（应写成 near: '<清单里的物体名>'），未校正站位"
                    ),
                })
            continue
        if stats is not None:
            stats["declared"] = stats.get("declared", 0) + 1
        declared = declared_match.group(1).strip()
        position = _call_position(parts)
        if not declared or position is None:
            continue
        x, z = position
        obj, reason = _match_object(declared, objects)
        if obj is None:
            diagnostics.append({
                "code": DIAG_UNRESOLVED,
                "severity": "warning",
                "message": (
                    f"{call_name}('{name}') 点名的参照物「{declared}」"
                    + ("在场景元数据清单里不止一件" if reason == "ambiguous"
                       else "不在场景元数据清单里")
                    + "，未校正站位"
                ),
            })
            continue
        lx, lz = _to_local(obj, x, z)
        gap = _footprint_gap(lx, lz, obj)
        if gap <= _C.MAX_ANCHOR_DISTANCE_METERS:
            continue
        # 先按写回精度（两位小数）取整再落笔：旋转物件算出的落点带浮点尾数，
        # 取整后文本稳定、也不会写出 -0
        nx, nz = (
            round(value, 2) + 0.0 for value in _to_world(obj, *_snap_target(obj, lx, lz, room))
        )
        new_facing: Optional[float] = None
        facing_match = _FACING_OPT_RE.search(options)
        if facing_match is not None and not obj["floor"]:
            # 房间摆反：吸附前后分居房间中心两侧 → 模型写朝向时的方向感沿该轴是反的
            axis = "z" if abs(nz - z) >= abs(nx - x) else "x"
            before, after = (z, nz) if axis == "z" else (x, nx)
            if before * after < 0 and min(abs(before), abs(after)) >= _C.FLIP_MIN_OFFSET_METERS:
                new_facing = _mirrored_facing(float(facing_match.group(1)), axis)
        text = rewrite_actor_call(text, name, nx, nz, facing=new_facing)
        diagnostics.append({
            "code": DIAG_SNAPPED,
            "severity": "warning",
            "message": (
                f"{call_name}('{name}') 声明站在「{obj['name']}」旁，站位 "
                f"({_fmt(x)}, {_fmt(z)}) 距它 {_fmt(gap)} 米，已吸附到 ({_fmt(nx)}, {_fmt(nz)})"
            ),
        })
        if new_facing is not None:
            diagnostics.append({
                "code": DIAG_FACING_MIRRORED,
                "severity": "warning",
                "message": (
                    f"{call_name}('{name}') 站位落在「{obj['name']}」的相反一侧（房间摆反），"
                    f"朝向 {facing_match.group(1)}° 已沿{'南北' if axis == 'z' else '东西'}轴"
                    f"镜像为 {_fmt(new_facing)}°"
                ),
            })
    return text, diagnostics


# ----------------------------- 提示词条款 -----------------------------

def build_glb_anchor_clause() -> str:
    """拆分 / 补建提示词的「参照物锚定」条款，紧跟场景世界坐标空间元数据小节之后。

    只描述输出约定（角色调用 options 里写 near: '<物体名>'）；校验与吸附在
    snap_code_actor_anchors，两处数值同源于 ThreeObjectAnchorConstants。
    """
    return (
        "【场景参照物锚定（角色站位以清单里某件物体为依据时必写）】\n"
        "上面「世界坐标空间元数据」清单里的物体是站位参照的唯一真源。某角色的站位以其中一件"
        "为依据时（站在它旁边/下缘/跟前、坐在它前、贴着它），必须在该角色 makeActor/moveActor"
        " 的 options 里用 near 点名它，名称与清单逐字一致：\n"
        f"- near: '<物体名>'：站位在它旁边（距物体占地约 {_C.ANCHOR_REACH_METERS:g} 米）；"
        "朝向照常另写 facing，与本项无关。\n"
        "坐标必须由该物体在清单里的位置与尺寸推算（物体中心 ± 半尺寸 + 站位余量），不要凭印象"
        "另估方位，更不要把清单里已有的固定件（门窗/柜台/卷帘门）再写成 makeProp 道具。"
        "系统会校验声明与坐标：站位离所点名的物体超过 "
        f"{_C.MAX_ANCHOR_DISTANCE_METERS:g} 米会被移到物体旁；点名清单里没有的物体不校正。"
        "没有参照依据的角色（在房间里自由走位）不要写 near。\n"
        "例：makeActor('角色甲', 0.6, 1.7, {facing: 0, pose: 1, near: '<清单里的物体名>'})"
    )
