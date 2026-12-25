# -*- coding: utf-8 -*-
"""3D 人偶颜色唯一计算方（纯 Python、确定性、不依赖浏览器/截图/VL）。

设计口径（后端唯一颜色表方案）：
- 配色算法只在这里实现一次，前端不再运行 assignActorColors；前端从
  GET /api/storyboard/{id}/spatial-previews 拿到 actor_colors 后只负责按表染色。
- 后端生图（storyboard_agent_cli_service）与审查（shot_conformity）也从 DB 场景
  列表调用同一个 compute_storyboard_actor_palette，得到与前端完全相同的颜色表
  与 actor_colors_hash——不再需要前端在截图时回写「实际颜色」元数据。
- 截图 prompt_json 只记录它拍摄时使用的 actor_colors_hash
  （three_shot_ref_actor_color_hash），后端消费截图前强制比对当前颜色表 hash；
  对不上说明截图是在旧配色表下拍的，拒绝使用并等下一次 ensure 重拍。
- 颜色算法输入的预览链与段边界语义对齐 spatial_3d_preview.js 的 replayToIndex /
  chainStartIndex；代码语句扫描掩码字符串与注释后按出现顺序执行 startScene 清场、
  makeActor / moveActor 入活集合（moveActor 未创建即隐式创建，对在场集合等价）。
  条件分支不做 JS 求值（宁多收不漏收，多收只会让配色约束更保守，不会让真实角色漏色）。

除 make_location_world_code_resolver 外本模块不触碰 DB，全部是纯函数。
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from config.constant import SpatialPromptConstants
from model.location import LocationModel
from services.storyboard_spatial.env_glbs import env_glb_of, location_world_code
from services.storyboard_spatial.three_code import (
    SCENE_START_MARKER,
    _mask_non_code,
    is_sequence_start_code,
    normalize_three_scene_code,
)
from services.storyboard_spatial.three_scene import build_three_scene

_CALL_SCAN_RE = re.compile(
    r"(?<![A-Za-z0-9_$])(startScene|makeActor|moveActor)\s*\("
)
_FIRST_STRING_ARG_RE = re.compile(r"\s*(?:'([^']*)'|\"([^\"]*)\")")


def _location_id_of(prompt: Dict[str, Any]) -> Any:
    loc = prompt.get("location")
    if not isinstance(loc, dict):
        return None
    value = loc.get("id")
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _prompt_dict(scene: Any) -> Dict[str, Any]:
    raw = scene.get("prompt_json") if isinstance(scene, dict) else getattr(scene, "prompt_json", None)
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return {}


def _scene_id(scene: Any) -> Any:
    return scene.get("id") if isinstance(scene, dict) else getattr(scene, "id", None)


def make_location_world_code_resolver() -> Callable[[Any], str]:
    """生成单次计算内带缓存的 location 可用世界代码解析器（同步 DB，fail-open）。

    与 _build_location_segment_map 同口径：绑定合法 env_glb 时 world_code 为空串，
    未绑定则取 location.three_scene_code；同步 DB 调用，异步路由须在 to_thread 中执行。
    """
    cache: Dict[str, str] = {}

    def _resolve(location_id: Any) -> str:
        if location_id is None:
            return ""
        key = str(location_id)
        if key in cache:
            return cache[key]
        try:
            row = LocationModel.get_by_id(location_id)
        except Exception:
            logging.getLogger(__name__).warning(
                "actor palette: load location %s failed", location_id, exc_info=True,
            )
            row = None
        if isinstance(row, dict):
            world = normalize_three_scene_code(row.get("three_scene_code")) or ""
            value = "" if env_glb_of(row) else world
        else:
            value = location_world_code(row) if row is not None else ""
        cache[key] = value
        return value

    return _resolve


def color_scan_previews_from_scenes(
    scenes: Sequence[Any],
    world_code_resolver: Optional[Callable[[Any], str]] = None,
) -> List[Dict[str, Any]]:
    """从 StoryboardSceneModel.list_by_storyboard 结果构造配色扫描用的统一预览列表。

    所有调用方（/spatial-previews 路由、生图 scene_context、审查 build_review_inputs）
    都基于同一份 DB scenes 调本函数，保证两端算出的颜色表与 hash 逐字节一致。
    """
    out: List[Dict[str, Any]] = []
    prev_location_id: Any = None
    current_segment: Optional[Dict[str, Any]] = None
    for scene in scenes or []:
        prompt = _prompt_dict(scene)
        code = normalize_three_scene_code(prompt.get("three_scene_code"))
        if not code:
            # 无代码镜是链边界（与 _build_location_segment_map 一致）
            current_segment = None
            prev_location_id = None
            spatial_layout = prompt.get("spatial_layout")
            if isinstance(spatial_layout, dict) and spatial_layout:
                spatial_world = (
                    prompt.get("spatial_world")
                    if isinstance(prompt.get("spatial_world"), dict) else None
                )
                out.append({
                    "scene_id": _scene_id(scene),
                    "three_scene": build_three_scene(spatial_layout, spatial_world),
                })
            continue

        location_id = _location_id_of(prompt)
        has_start = SCENE_START_MARKER in code
        is_segment_start = bool(
            has_start
            or current_segment is None
            or (location_id is not None and location_id != prev_location_id)
        )
        if is_segment_start:
            world_code = ""
            if not has_start and location_id is not None and world_code_resolver is not None:
                try:
                    world_code = str(world_code_resolver(location_id) or "")
                except Exception:
                    world_code = ""
            current_segment = {
                "location_id": location_id,
                "world_code": world_code,
            }

        seg_location_id = current_segment.get("location_id") if current_segment else location_id
        seg_world_code = str(current_segment.get("world_code") or "") if current_segment else ""
        if has_start:
            # legacy 完整序列（与 build_three_code_preview 对齐：无 world_code / is_segment_start）
            three_scene: Dict[str, Any] = {
                "kind": "three_code",
                "code": code,
                "is_sequence_start": bool(is_sequence_start_code(code)),
            }
        else:
            three_scene = {
                "kind": "three_code",
                "world_code": seg_world_code,
                "code": code,
                "is_segment_start": is_segment_start,
                "location_id": seg_location_id,
            }
        out.append({"scene_id": _scene_id(scene), "three_scene": three_scene})
        if location_id is not None:
            prev_location_id = location_id
    return out


def _is_code_preview(preview: Any) -> bool:
    return (
        isinstance(preview, dict)
        and isinstance(preview.get("three_scene"), dict)
        and preview["three_scene"].get("kind") == "three_code"
    )


def _chain_start_index(previews: Sequence[Dict[str, Any]], index: int) -> int:
    """与前端 replayToIndex / chainStartIndex 同口径的本镜链起点下标。"""
    scene = previews[index]["three_scene"]
    raw_world = scene.get("world_code")
    world_code = raw_world.strip() if isinstance(raw_world, str) else ""
    if world_code:
        if scene.get("is_segment_start"):
            return index
        start = index
        current_loc = scene.get("location_id")
        while start > 0:
            prev = previews[start - 1]
            if not _is_code_preview(prev):
                break
            ps = prev["three_scene"]
            if ps.get("is_segment_start"):
                start -= 1
                break
            if not isinstance(ps.get("world_code"), str):
                break
            prev_loc = ps.get("location_id")
            if current_loc is not None and prev_loc is not None and prev_loc != current_loc:
                break
            start -= 1
        return start

    start = index
    self_is_start = bool(scene.get("is_segment_start") or scene.get("is_sequence_start"))
    if not self_is_start:
        current_loc = scene.get("location_id")
        while start > 0:
            prev = previews[start - 1]
            if not _is_code_preview(prev):
                break
            ps = prev["three_scene"]
            if ps.get("is_segment_start") or ps.get("is_sequence_start"):
                start -= 1
                break
            prev_loc = ps.get("location_id")
            if current_loc is not None and prev_loc is not None and prev_loc != current_loc:
                break
            start -= 1
    return start


def _scan_code_into(code: Any, alive: Set[str], mark: Callable[[str], None]) -> None:
    """按语句出现顺序重放 startScene / makeActor / moveActor 对在场角色集合的影响。

    _mask_non_code 把字符串与注释替换为等长空格，返回串与原文下标严格一致：
    在掩码串上找调用（注释/字符串里的调用名不会误命中），在原文同位置提取首参字符串。
    """
    text = str(code or "")
    if not text.strip():
        return
    masked = _mask_non_code(text)
    for match in _CALL_SCAN_RE.finditer(masked):
        api = match.group(1)
        if api == "startScene":
            alive.clear()
            continue
        arg = _FIRST_STRING_ARG_RE.match(text, match.end())
        if not arg:
            continue
        raw_name = arg.group(1) if arg.group(1) is not None else arg.group(2)
        name = str(raw_name or "").strip()
        if name:
            alive.add(name)
            mark(name)


def _scan_previews(previews: Sequence[Any]) -> Tuple[List[str], List[Set[str]]]:
    items = [p for p in (previews or []) if isinstance(p, dict)]
    order: List[str] = []
    seen: Set[str] = set()

    def mark(name: str) -> None:
        if name not in seen:
            seen.add(name)
            order.append(name)

    shots: List[Set[str]] = []
    world_cache: Dict[Tuple[Any, str], Set[str]] = {}
    for index, preview in enumerate(items):
        scene = preview.get("three_scene") or {}
        if not _is_code_preview(preview):
            alive: Set[str] = set()
            for entity in scene.get("entities") or []:
                if not isinstance(entity, dict) or entity.get("kind") == "prop":
                    continue
                key = str(entity.get("name") or entity.get("id") or "").strip()
                if key:
                    mark(key)
                    alive.add(key)
            shots.append(alive)
            continue

        raw_world = scene.get("world_code")
        world_code = raw_world.strip() if isinstance(raw_world, str) else ""
        alive = set()
        if world_code:
            cache_key = (scene.get("location_id"), world_code)
            if cache_key not in world_cache:
                world_set: Set[str] = set()
                _scan_code_into(world_code, world_set, mark)
                world_cache[cache_key] = world_set
            alive.update(world_cache[cache_key])

        start = _chain_start_index(items, index)
        for j in range(start, index + 1):
            if _is_code_preview(items[j]):
                _scan_code_into(items[j]["three_scene"].get("code"), alive, mark)
        shots.append(alive)
    return order, shots


def _color_lab(hex_value: int) -> Tuple[float, float, float]:
    r8 = (int(hex_value) >> 16) & 0xFF
    g8 = (int(hex_value) >> 8) & 0xFF
    b8 = int(hex_value) & 0xFF
    channels = []
    for value in (r8, g8, b8):
        channel = value / 255.0
        channels.append(channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4)
    r, g, b = channels
    x = (r * 0.4124564 + g * 0.3575761 + b * 0.1804375) / 0.95047
    y = r * 0.2126729 + g * 0.7151522 + b * 0.072175
    z = (r * 0.0193339 + g * 0.119192 + b * 0.9503041) / 1.08883

    def f(t: float) -> float:
        # 立方根不用 math.cbrt：它 Python 3.11+ 才提供，而项目锁定 3.10（pyproject
        # requires-python == 3.10.*、CI python:3.10-slim），3.10 下调用直接 AttributeError。
        # 本分支 t > 0.008856 恒为正，幂运算与 math.cbrt / 前端 Math.cbrt 数值等价
        # （相对误差 ~1e-16，远小于跨端 ΔE00 对拍容差 abs=1e-5）。
        return t ** (1.0 / 3.0) if t > 0.008856 else 7.787 * t + 16 / 116

    fx, fy, fz = f(x), f(y), f(z)
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def actor_color_distance(left_hex: int, right_hex: int) -> float:
    """CIEDE2000 感知色差（与前端 actorColorDistance 同公式，仅用于离线测试对拍）。"""
    l1, a1, b1 = _color_lab(left_hex)
    l2, a2, b2 = _color_lab(right_hex)
    deg = math.pi / 180.0
    c1 = math.hypot(a1, b1)
    c2 = math.hypot(a2, b2)
    c_mean = (c1 + c2) / 2.0
    g = 0.5 * (1 - math.sqrt(c_mean ** 7 / (c_mean ** 7 + 25 ** 7)))
    ap1 = (1 + g) * a1
    ap2 = (1 + g) * a2
    cp1 = math.hypot(ap1, b1)
    cp2 = math.hypot(ap2, b2)
    cp_mean = (cp1 + cp2) / 2.0
    hp1 = math.atan2(b1, ap1) / deg
    hp2 = math.atan2(b2, ap2) / deg
    if hp1 < 0:
        hp1 += 360
    if hp2 < 0:
        hp2 += 360
    dh = hp2 - hp1 if (cp1 * cp2) else 0.0
    if dh > 180:
        dh -= 360
    if dh < -180:
        dh += 360
    dl = l2 - l1
    dc = cp2 - cp1
    dh_term = 2 * math.sqrt(cp1 * cp2) * math.sin(deg * dh / 2)
    l_mean = (l1 + l2) / 2.0
    h_mean = hp1 + hp2
    if cp1 * cp2:
        if abs(hp1 - hp2) > 180:
            h_mean += 360 if (hp1 + hp2 < 360) else -360
        h_mean /= 2.0
    t = (
        1
        - 0.17 * math.cos(deg * (h_mean - 30))
        + 0.24 * math.cos(deg * 2 * h_mean)
        + 0.32 * math.cos(deg * (3 * h_mean + 6))
        - 0.20 * math.cos(deg * (4 * h_mean - 63))
    )
    rt = (
        -math.sin(deg * 60 * math.exp(-((h_mean - 275) / 25) ** 2))
        * 2
        * math.sqrt(cp_mean ** 7 / (cp_mean ** 7 + 25 ** 7))
    )
    sl = 1 + 0.015 * (l_mean - 50) ** 2 / math.sqrt(20 + (l_mean - 50) ** 2)
    sc = 1 + 0.045 * cp_mean
    sh = 1 + 0.015 * cp_mean * t
    return math.sqrt(
        (dl / sl) ** 2 + (dc / sc) ** 2 + (dh_term / sh) ** 2
        + rt * (dc / sc) * (dh_term / sh)
    )


def _min_color_distance(hex_value: int, used_hexes: List[int], ignore_one_same: bool = False) -> float:
    skipped_same = False
    distances = []
    for used in used_hexes:
        if ignore_one_same and not skipped_same and used == hex_value:
            skipped_same = True
            continue
        distances.append(actor_color_distance(hex_value, used))
    return min(distances) if distances else float("inf")


def assign_actor_colors_for_previews(previews: Sequence[Any]) -> Dict[str, Any]:
    """全故事板确定性配色：返回 {colors: {名: {index, hex, colorName}}, warnings: [...]}。"""
    palette = SpatialPromptConstants.THREE_SHOT_ACTOR_PALETTE
    palette_len = len(palette)
    min_dist = float(SpatialPromptConstants.ACTOR_SHOT_MIN_COLOR_DISTANCE)
    order, shots = _scan_previews(previews)

    neighbors: Dict[str, Set[str]] = {}
    for shot in shots:
        for name in shot:
            neighbors.setdefault(name, set())
            for other in shot:
                if other != name:
                    neighbors[name].add(other)

    colors: Dict[str, Dict[str, Any]] = {}
    duplicated: List[str] = []
    too_close: List[str] = []
    for name in order:
        conflict_count = [0] * palette_len
        neighbor_hexes: List[int] = []
        for other in neighbors.get(name, ()):
            got = colors.get(other)
            if got:
                conflict_count[got["index"]] += 1
                neighbor_hexes.append(got["hex"])
        distances = [
            _min_color_distance(hex_value, neighbor_hexes, conflict_count[idx] > 0)
            for idx, (_cn, hex_value) in enumerate(palette)
        ]
        chosen = -1
        for candidate in range(palette_len):
            if conflict_count[candidate] == 0 and distances[candidate] >= min_dist:
                chosen = candidate
                break
        if chosen < 0:
            best_conflict = float("inf")
            best_distance = -1.0
            for candidate in range(palette_len):
                if (
                    conflict_count[candidate] < best_conflict
                    or (conflict_count[candidate] == best_conflict and distances[candidate] > best_distance)
                ):
                    chosen = candidate
                    best_conflict = conflict_count[candidate]
                    best_distance = distances[candidate]
            if conflict_count[chosen] > 0:
                duplicated.append(name)
            elif distances[chosen] < min_dist:
                too_close.append(name)

        color_name, hex_value = palette[chosen]
        colors[name] = {"index": chosen, "hex": int(hex_value), "colorName": color_name}

    warnings: List[str] = []
    if duplicated:
        warnings.append(
            f"以下角色在同镜中无法避免颜色重复（同镜角色数超过色板容量或全板约束冲突），"
            f"请减少同镜人数或人工核对外观：{'、'.join(duplicated)}"
        )
    if too_close:
        warnings.append(
            f"以下角色与同镜角色颜色区分度不足 ΔE00 {int(min_dist)}"
            f"（已选当前最远色，同镜人数较多时属色板容量限制）：{'、'.join(too_close)}"
        )
    return {"colors": colors, "warnings": warnings}


def _palette_hash(colors: Dict[str, Dict[str, Any]]) -> str:
    """颜色表内容哈希：与角色排序无关，颜色或色板版本变化必变。"""
    payload = {
        "version": int(SpatialPromptConstants.THREE_SHOT_ACTOR_COLORS_VERSION),
        "colors": {name: int(colors[name]["hex"]) for name in sorted(colors)},
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def compute_actor_palette(previews: Sequence[Any]) -> Dict[str, Any]:
    """完整配色结果：colors（下发前端）、hash（版本门）、prompt_colors（提示词）、warnings。"""
    assigned = assign_actor_colors_for_previews(previews)
    colors = assigned["colors"]
    prompt_colors = {
        name: f"{item['colorName']}色" for name, item in colors.items()
    }
    return {
        "colors": colors,
        "hash": _palette_hash(colors),
        "prompt_colors": prompt_colors,
        "warnings": assigned["warnings"],
    }


def compute_storyboard_actor_palette(
    scenes: Sequence[Any],
    world_code_resolver: Optional[Callable[[Any], str]] = None,
) -> Dict[str, Any]:
    """从 DB scenes 直接计算全故事板配色（路由下发与后端提示词共用同一入口）。"""
    previews = color_scan_previews_from_scenes(scenes, world_code_resolver)
    return compute_actor_palette(previews)
