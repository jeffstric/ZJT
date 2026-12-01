"""存量结构化 spatial_layout → three_scene 场景 JSON 的确定性转换（第一期方案）。

现行空间表达载体是 LLM 直出的 three.js 代码（three_scene_code）；本模块只服务
存量分镜（prompt_json 只有结构化 spatial_layout、无代码）的 3D 预览回退路径：
GET /api/storyboard/{id}/spatial-previews 的 legacy 分支（docs/storyboard/
spatial_3d_preview_design.md §4）。转换为纯确定性几何计算，社区版/企业版行为
一致，不进 edition 分发（facade 直接导出；2026-11-30 起社区实现为唯一真源——
此前经 facade 分发到企业包，老投递包缺 three_scene 模块导致接口 500）。

真实数据模型（docs/script/script_split_quality_incremental_spatial_state_design.md
§7.5，与单测夹具的旧车舱样例不同）：
- slot 通常只有 `position_2d`（俯视物理坐标）+ `point_id`，`position_3d`
  仅在明确变化且有坐标依据时给出（常常缺省，不得伪造坐标）；
- 世界 `space_units[].points[]` 是规划期稳定物理点（point_id → position_2d +
  label），`anchors` 在新数据里为空；
- 站位解析顺序：position_3d → point_id（经世界 points 查规划值）→ 内联
  position_2d → anchor_id → 持有角色位置（holder_character_id 匹配）；二维
  坐标按 §7.5 视为本局部空间 z=0 平面；
- 手持道具（holder_character_id，自身无坐标）继承持有角色站位渲染。

坐标系：spatial_layout 为 Z-up（camera_pose.up 约定 (0,0,1)，x 横向、y 纵深、
z 高度），与前端存量渲染路径 toThree() 的换算约定一致。画面左/右按机位
eye/target 投影推导（右轴 = cross(forward, up)），与 three.js 相机系
（spatial_camera_edit.js cameraSeesActors）同符号约定：投影 screen_x > 0 =
画面右侧。
"""

import math
from typing import Any, Dict, List, Optional, Tuple

from config.three_scene_constants import ThreeSceneLayoutConvConstants

_C = ThreeSceneLayoutConvConstants

# Z-up  schema 坐标系的默认上方向（camera_pose.up 缺省时使用）。
_SCHEMA_UP = (0.0, 0.0, 1.0)

_SIDE_LABELS = {"left": "画面左侧", "right": "画面右侧", "center": "画面中央"}

# 可见性口径与 community.build_spatial_prompt_context 一致：visible/partial
# 视为「在画面中」，参与左右冲突与相机后方审计。
_VISIBLE_STATES = ("visible", "partial")

_DIAG_CAMERA_MISSING = {
    "code": "camera_pose_missing",
    "severity": "warning",
    "message": "spatial_layout 缺少可用的 camera_pose（eye/target 三维坐标），"
               "无法推导画面左右；实体保留位置按无投影渲染",
}


def _as_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _first_non_empty(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _vec3(value: Any) -> Optional[Tuple[float, float, float]]:
    if not isinstance(value, dict):
        return None
    raw = (value.get("x"), value.get("y"), value.get("z"))
    if not all(
        isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
        for v in raw
    ):
        return None
    return (float(raw[0]), float(raw[1]), float(raw[2]))


def _vec2(value: Any) -> Optional[Tuple[float, float]]:
    """俯视二维物理坐标（position_2d）；按 §7.5 视为本局部空间 z=0 平面。"""
    if not isinstance(value, dict):
        return None
    raw = (value.get("x"), value.get("y"))
    if not all(
        isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
        for v in raw
    ):
        return None
    return (float(raw[0]), float(raw[1]))


def _vec3_dict(vec: Tuple[float, float, float]) -> Dict[str, float]:
    return {"x": vec[0], "y": vec[1], "z": vec[2]}


def _sub(a: Tuple[float, float, float], b: Tuple[float, float, float]) -> Tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a: Tuple[float, float, float], b: Tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Tuple[float, float, float], b: Tuple[float, float, float]) -> Tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(vec: Tuple[float, float, float]) -> Optional[Tuple[float, float, float]]:
    length = math.sqrt(_dot(vec, vec))
    if length <= _C.FLOAT_EPS:
        return None
    return (vec[0] / length, vec[1] / length, vec[2] / length)


def _resolve_fov_deg(raw: Any) -> float:
    """camera_pose.fov 词汇/数值 → 垂直视场角（度），clamp 到合法机位范围。"""
    if isinstance(raw, bool):
        deg = _C.FOV_DEG_MEDIUM
    elif isinstance(raw, (int, float)) and math.isfinite(raw):
        deg = float(raw)
    else:
        key = str(raw or "").strip().lower()
        if key in ("close", "closeup", "narrow", "特写"):
            deg = _C.FOV_DEG_CLOSE
        elif key in ("wide", "全景"):
            deg = _C.FOV_DEG_WIDE
        elif key in ("medium", "中景"):
            deg = _C.FOV_DEG_MEDIUM
        else:
            try:
                deg = float(key)
            except ValueError:
                deg = _C.FOV_DEG_MEDIUM
    return min(max(deg, _C.FOV_DEG_MIN), _C.FOV_DEG_MAX)


class _Camera:
    """camera_pose 的解析结果：位置 + three.js 同符号的相机基。"""

    __slots__ = ("eye", "target", "up", "forward", "right", "fov_deg")

    def __init__(self, pose: Dict[str, Any]) -> None:
        self.eye = _vec3(pose.get("eye"))
        self.target = _vec3(pose.get("target"))
        self.up = _vec3(pose.get("up")) or _SCHEMA_UP
        self.fov_deg = _resolve_fov_deg(pose.get("fov"))
        forward = _norm(_sub(self.target, self.eye)) if self.target is not None else None
        right = _norm(_cross(forward, self.up)) if forward is not None else None
        if right is None and forward is not None:
            # 视线与 up 近平行（正顶/正底机位）时换参考轴构造右方向。
            right = _norm(_cross(forward, (0.0, 1.0, 0.0)))
        if forward is None or right is None:
            raise ValueError("camera_pose 缺可用的 eye/target")
        self.forward = forward
        self.right = right


def _parse_camera(layout: Dict[str, Any]) -> Optional[_Camera]:
    pose = layout.get("camera_pose")
    if not isinstance(pose, dict):
        return None
    try:
        return _Camera(pose)
    except ValueError:
        return None


def _world_units(spatial_world: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """索引世界 space_units：anchors（三维/二维）与 points（规划期稳定物理点）。"""
    units: Dict[str, Dict[str, Any]] = {}
    for unit in _as_list(spatial_world.get("space_units")):
        if not isinstance(unit, dict):
            continue
        unit_id = str(unit.get("space_unit_id") or "").strip()
        if not unit_id:
            continue
        anchors: Dict[str, Dict[str, Any]] = {}
        for anchor in _as_list(unit.get("anchors")):
            if not isinstance(anchor, dict):
                continue
            anchor_id = str(anchor.get("anchor_id") or "").strip()
            if not anchor_id:
                continue
            position = _vec3(anchor.get("position_3d"))
            if position is None:
                pos2d = _vec2(anchor.get("position_2d"))
                position = (pos2d[0], pos2d[1], 0.0) if pos2d is not None else None
            if position is not None:
                anchors[anchor_id] = {
                    "position": position,
                    "label": _first_non_empty(anchor.get("label"), anchor_id),
                }
        points: Dict[str, Dict[str, Any]] = {}
        for point in _as_list(unit.get("points")):
            if not isinstance(point, dict):
                continue
            point_id = str(point.get("point_id") or "").strip()
            pos2d = _vec2(point.get("position_2d"))
            if point_id and pos2d is not None:
                points[point_id] = {
                    "position_2d": pos2d,
                    "label": _first_non_empty(point.get("label"), point_id),
                    "container_id": str(point.get("container_id") or "").strip(),
                    "slot_id": str(point.get("slot_id") or "").strip(),
                }
        units[unit_id] = {
            "name": _first_non_empty(unit.get("name"), unit_id),
            "anchors": anchors,
            "points": points,
        }
    return units


def _unit_lookup_order(
    slot_unit_id: str,
    ref_unit_ids: List[str],
    units: Dict[str, Dict[str, Any]],
) -> List[str]:
    """解析引用的查找顺序：slot 所属单元 → 布局引用单元 → 世界其余单元。"""
    ordered: List[str] = []
    if slot_unit_id:
        ordered.append(slot_unit_id)
    for unit_id in ref_unit_ids:
        if unit_id not in ordered:
            ordered.append(unit_id)
    for unit_id in units:
        if unit_id not in ordered:
            ordered.append(unit_id)
    return ordered


def _iter_layout_slots(layout: Dict[str, Any]) -> List[Tuple[Dict[str, Any], str]]:
    """展开 containers[].slots 与 loose_positions，返回 (slot, 容器名)。"""
    slots: List[Tuple[Dict[str, Any], str]] = []
    for container in _as_list(layout.get("containers")):
        if not isinstance(container, dict):
            continue
        container_name = _first_non_empty(container.get("name"), container.get("area"))
        for slot in _as_list(container.get("slots")):
            if isinstance(slot, dict):
                slots.append((slot, container_name))
    for position in _as_list(layout.get("loose_positions")):
        if isinstance(position, dict):
            slots.append((position, ""))
    return slots


def _referenced_unit_ids(layout: Dict[str, Any], slots: List[Dict[str, Any]]) -> List[str]:
    """布局引用到的空间单元：space_unit_refs ∪ 各 slot 的 space_unit_id（保序去重）。"""
    ordered: List[str] = []

    def append(unit_id: Any) -> None:
        text = str(unit_id or "").strip()
        if text and text not in ordered:
            ordered.append(text)

    for ref in _as_list(layout.get("space_unit_refs")):
        append(ref)
    for slot in slots:
        append(slot.get("space_unit_id"))
    return ordered


def _resolve_slot_position(
    slot: Dict[str, Any],
    units: Dict[str, Dict[str, Any]],
    ref_unit_ids: List[str],
) -> Optional[Tuple[float, float, float]]:
    """站位解析（documented 顺序）：

    1. position_3d（LLM 明确变化且坐标有依据时给出，优先）；
    2. point_id → 世界 points 的规划值（§7.5：阶段二只选点不输出坐标，
       后端以规划值为准）；
    3. 内联 position_2d（物化时已被覆盖为规划值）；
    4. anchor_id → 世界 anchors；
    5. container_id(+slot_id) → 世界 points（规划点按 容器+槽位 登记；先精确
       (container, slot)，未命中退同容器唯一 point）；
       以上二维坐标一律视为本局部空间 z=0 平面（§7.5）。
    6. 手持道具无自身坐标 → 由调用方做 holder 兜底（_apply_holder_fallback）。
    全部未命中返回 None（不伪造坐标，调用方出 warning）。
    """
    position = _vec3(slot.get("position_3d"))
    if position is not None:
        return position

    slot_unit = str(slot.get("space_unit_id") or "").strip()
    lookup_order = _unit_lookup_order(slot_unit, ref_unit_ids, units)

    point_id = str(slot.get("point_id") or "").strip()
    if point_id:
        for unit_id in lookup_order:
            point = units.get(unit_id, {}).get("points", {}).get(point_id)
            if point is not None:
                return (point["position_2d"][0], point["position_2d"][1], 0.0)

    pos2d = _vec2(slot.get("position_2d"))
    if pos2d is not None:
        return (pos2d[0], pos2d[1], 0.0)

    anchor_id = str(slot.get("anchor_id") or "").strip()
    if anchor_id:
        for unit_id in lookup_order:
            anchor = units.get(unit_id, {}).get("anchors", {}).get(anchor_id)
            if anchor is not None:
                return anchor["position"]

    # 5. container_id(+slot_id) → 世界 points：规划点按 容器+槽位 登记（§7.5
    #    「没有合适 point 时才使用允许的 container+slot」）。先精确匹配
    #    (container_id, slot_id)；未命中退到同容器唯一 point（真机数据里
    #    slot_id 写法与规划点常不一致，但容器只有一个规划点，如 doorstep →
    #    door_outside）；同容器多点且槽位对不上则不猜，交给 holder/告警。
    container_id = str(slot.get("container_id") or "").strip()
    slot_id = str(slot.get("slot_id") or "").strip()
    if container_id:
        exact: Optional[Dict[str, Any]] = None
        in_container: List[Dict[str, Any]] = []
        for unit_id in lookup_order:
            unit = units.get(unit_id)
            if unit is None:
                continue
            for point in unit["points"].values():
                if point["container_id"] != container_id:
                    continue
                if slot_id and point["slot_id"] == slot_id:
                    exact = point
                    break
                if point not in in_container:
                    in_container.append(point)
            if exact is not None:
                break
        chosen = exact if exact is not None else (
            in_container[0] if len(in_container) == 1 else None
        )
        if chosen is not None:
            return (chosen["position_2d"][0], chosen["position_2d"][1], 0.0)
    return None


def _holder_candidates(entity: Dict[str, Any]) -> List[str]:
    """holder_character_id 的匹配键：原值 + 去 'character:' 前缀后缀。"""
    holder = str(entity.get("holder_character_id") or "").strip()
    if not holder:
        return []
    keys = [holder]
    if holder.startswith("character:"):
        keys.append(holder[len("character:"):])
    return keys


def _apply_holder_fallback(entities: List[Dict[str, Any]]) -> None:
    """手持道具（自身无坐标）继承持有角色站位（同一布局内匹配）。

    holder_character_id 与 character_id 同命名空间时直接命中（真机数据
    15/15 如此）；'character:<slug>' 形态再尝试匹配 character_id 或角色名。
    持有角色不在本镜布局时保持未解析（出 warning，不伪造坐标）。
    """
    by_character: Dict[str, Dict[str, Any]] = {}
    by_name: Dict[str, Dict[str, Any]] = {}
    for entity in entities:
        character_id = str(entity.get("character_id") or "").strip()
        if character_id and character_id not in by_character:
            by_character[character_id] = entity
        name_key = str(entity.get("name") or "").strip().lower()
        if name_key and name_key not in by_name:
            by_name[name_key] = entity

    for entity in entities:
        if entity["position"] is not None:
            continue
        holder_keys = _holder_candidates(entity)
        if not holder_keys:
            continue
        holder = None
        for key in holder_keys:
            holder = by_character.get(key)
            if holder is None:
                holder = by_name.get(key.lower())
            if holder is not None:
                break
        if holder is not None and holder["position"] is not None:
            entity["position"] = holder["position"]
            entity["position_from_holder"] = holder["id"]


def _resolve_entities(
    layout: Dict[str, Any],
    spatial_world: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], List[str], Dict[str, Dict[str, Any]]]:
    """解析布局实体：返回 (实体记录, 引用空间单元 id 有序列表, 世界索引)。

    实体记录含解析后的三维 position（不可解析为 None）与原始槽位字段；
    本函数只读输入，不写回 spatial_layout / spatial_world。
    """
    slots = _iter_layout_slots(layout)
    ref_unit_ids = _referenced_unit_ids(layout, [slot for slot, _ in slots])
    units = _world_units(spatial_world)

    entities: List[Dict[str, Any]] = []
    for index, (slot, container_name) in enumerate(slots):
        entity_type = _first_non_empty(slot.get("entity_type"), slot.get("occupant_type"), "character")
        is_prop = entity_type == "prop" or bool(slot.get("prop_id")) and entity_type != "character"
        entity_id = _first_non_empty(
            slot.get("character_id"),
            slot.get("prop_id"),
            slot.get("name"),
            slot.get("slot_id"),
            slot.get("point_id"),
            f"entity_{index + 1}",
        )
        name = _first_non_empty(slot.get("name"), entity_id)
        entities.append({
            "id": entity_id,
            "name": name,
            "kind": "prop" if is_prop else "character",
            "entity_type": entity_type,
            "container": container_name,
            "slot": _first_non_empty(slot.get("slot"), slot.get("slot_id")),
            "space_unit_id": str(slot.get("space_unit_id") or ""),
            "anchor_id": str(slot.get("anchor_id") or ""),
            "point_id": str(slot.get("point_id") or ""),
            "character_id": slot.get("character_id"),
            "holder_character_id": slot.get("holder_character_id"),
            "visibility": _first_non_empty(slot.get("visibility"), "visible") or "visible",
            "framing_role": _first_non_empty(slot.get("framing_role")),
            "screen_position": _first_non_empty(slot.get("screen_position"), slot.get("position")),
            "shape": slot.get("shape"),
            "dir": slot.get("dir"),
            "position": _resolve_slot_position(slot, units, ref_unit_ids),
            "position_from_holder": None,
        })
    _apply_holder_fallback(entities)
    return entities, ref_unit_ids, units


def _project(point: Tuple[float, float, float], camera: _Camera) -> Optional[Dict[str, Any]]:
    """三维点 → 画面投影；相机后方/贴面无画面方位（返回 None，由审计另行告警）。"""
    delta = _sub(point, camera.eye)
    depth = _dot(delta, camera.forward)
    if depth <= _C.FLOAT_EPS:
        return None
    screen_x = _dot(delta, camera.right) / depth
    if abs(screen_x) <= _C.CENTER_TAN:
        side = "center"
    elif screen_x > 0:
        side = "right"
    else:
        side = "left"
    return {"screen_x": screen_x, "depth": depth, "side": side}


def _written_side(text: str) -> Optional[str]:
    written = str(text or "").strip()
    if not written:
        return None
    if "左" in written:
        return "left"
    if "右" in written:
        return "right"
    if any(key in written for key in ("中央", "中间", "中部", "中心")):
        return "center"
    return None


def _side_diagnostics(entity: Dict[str, Any], projection: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """画面方位一致性：LLM 写的 screen_position vs 机位投影 derived side。

    两侧同为左/右且相反 → screen_position_conflict（error，硬矛盾）；
    任一侧为中央而另一侧偏左/右 → screen_position_center_mismatch（warning，
    中央是模糊边界，不构成对立）。
    """
    written = _written_side(entity.get("screen_position") or "")
    if written is None or projection is None:
        return []
    derived = projection["side"]
    if written == derived:
        return []
    base = {
        "entity_id": entity["id"],
        "entity_name": entity["name"],
        "written_side": written,
        "derived_side": derived,
    }
    if written == "center" or derived == "center":
        return [{
            **base,
            "code": "screen_position_center_mismatch",
            "severity": "warning",
            "message": f"【{entity['name']}】画面方位写的是{_SIDE_LABELS[written]}，"
                       f"机位投影在{_SIDE_LABELS[derived]}，中央带边界不一致",
        }]
    return [{
        **base,
        "code": "screen_position_conflict",
        "severity": "error",
        "message": f"【{entity['name']}】画面方位写的是{_SIDE_LABELS[written]}，"
                   f"机位投影在{_SIDE_LABELS[derived]}，左右相反",
    }]


def build_three_scene(spatial_layout: Any, spatial_world: Any = None) -> Dict[str, Any]:
    """结构化 spatial_layout → three_scene 场景 JSON（前端存量渲染路径载荷）。

    输入畸形时降级不抛错：实体尽量保留位置供渲染，问题全部进 diagnostics。
    """
    layout = spatial_layout if isinstance(spatial_layout, dict) else {}
    world = spatial_world if isinstance(spatial_world, dict) else {}

    diagnostics: List[Dict[str, Any]] = []
    camera = {
        "present": False,
        "eye": None,
        "target": None,
        "up": None,
        "fov": None,
        "fov_deg": None,
    }
    camera_obj = _parse_camera(layout)
    if camera_obj is None:
        diagnostics.append(dict(_DIAG_CAMERA_MISSING))
    else:
        pose = layout.get("camera_pose")
        camera.update({
            "present": True,
            "eye": _vec3_dict(camera_obj.eye),
            "target": _vec3_dict(camera_obj.target),
            "up": _vec3_dict(camera_obj.up),
            "fov": pose.get("fov") if isinstance(pose, dict) else None,
            "fov_deg": camera_obj.fov_deg,
        })

    entities, ref_unit_ids, units = _resolve_entities(layout, world)

    out_entities: List[Dict[str, Any]] = []
    for entity in entities:
        projection = _project(entity["position"], camera_obj) if (
            camera_obj is not None and entity["position"] is not None
        ) else None
        if entity["position"] is None:
            diagnostics.append({
                "code": "entity_position_missing",
                "severity": "warning",
                "message": f"【{entity['name']}】站位无坐标（position_3d/point_id/"
                           f"position_2d/anchor 均不可用）且持有角色不在本镜布局，"
                           f"无法定位",
                "entity_id": entity["id"],
                "entity_name": entity["name"],
            })
        diagnostics.extend(_side_diagnostics(entity, projection))
        out_entities.append({
            "id": entity["id"],
            "name": entity["name"],
            "kind": entity["kind"],
            "entity_type": entity["entity_type"],
            "container": entity["container"],
            "slot": entity["slot"],
            "space_unit_id": entity["space_unit_id"],
            "anchor_id": entity["anchor_id"],
            "point_id": entity["point_id"],
            "character_id": entity["character_id"],
            "holder_character_id": entity["holder_character_id"],
            "visibility": entity["visibility"],
            "framing_role": entity["framing_role"],
            "screen_position": entity["screen_position"] or None,
            "derived_screen_position": _SIDE_LABELS[projection["side"]] if projection else None,
            "position": _vec3_dict(entity["position"]) if entity["position"] is not None else None,
            "projection": projection,
        })

    # 空间标记：引用单元的规划点（points，真机数据的主体）+ 存量 anchors，
    # 二维点按 z=0 平面输出，供前端存量渲染路径画位置标记。
    anchors: List[Dict[str, Any]] = []
    for unit_id in ref_unit_ids:
        unit = units.get(unit_id)
        if unit is None:
            continue
        for point_id, point in unit["points"].items():
            anchors.append({
                "id": point_id,
                "name": point["label"],
                "space_unit_id": unit_id,
                "position": {
                    "x": point["position_2d"][0],
                    "y": point["position_2d"][1],
                    "z": 0.0,
                },
            })
        for anchor_id, anchor in unit["anchors"].items():
            anchors.append({
                "id": anchor_id,
                "name": anchor["label"],
                "space_unit_id": unit_id,
                "position": _vec3_dict(anchor["position"]),
            })

    return {
        "kind": "three_scene",
        "entities": out_entities,
        "anchors": anchors,
        "camera": camera,
        "diagnostics": diagnostics,
    }


def audit_spatial_layout(spatial_layout: Any, spatial_world: Any = None) -> List[Dict[str, Any]]:
    """空间一致性审计：可见实体在相机后方等确定性硬矛盾。

    与 build_three_scene 同源解析（只读输入，不改写）；诊断码：
    camera_pose_missing / entity_position_missing / behind_camera_visible。
    """
    layout = spatial_layout if isinstance(spatial_layout, dict) else {}
    world = spatial_world if isinstance(spatial_world, dict) else {}

    diagnostics: List[Dict[str, Any]] = []
    camera_obj = _parse_camera(layout)
    if camera_obj is None:
        return [dict(_DIAG_CAMERA_MISSING)]

    entities, _, _ = _resolve_entities(layout, world)
    for entity in entities:
        if entity["position"] is None:
            diagnostics.append({
                "code": "entity_position_missing",
                "severity": "warning",
                "message": f"【{entity['name']}】站位无坐标（position_3d/point_id/"
                           f"position_2d/anchor 均不可用）且持有角色不在本镜布局",
                "entity_id": entity["id"],
                "entity_name": entity["name"],
            })
            continue
        if str(entity["visibility"]).strip().lower() not in _VISIBLE_STATES:
            continue
        depth = _dot(_sub(entity["position"], camera_obj.eye), camera_obj.forward)
        if depth <= _C.FLOAT_EPS:
            diagnostics.append({
                "code": "behind_camera_visible",
                "severity": "error",
                "message": f"【{entity['name']}】标记为在画面中，但站位在机位后方，"
                           f"本镜取景不可见",
                "entity_id": entity["id"],
                "entity_name": entity["name"],
            })
    return diagnostics
