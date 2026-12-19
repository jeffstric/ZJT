# -*- coding: utf-8 -*-
"""GLB 场景的「本镜入画清单」：按 GLB 物体盒 + 本镜机位算出「画面里应有 / 不该有」。

接在构图指令【机位朝向与背景】段里（three_composition.background_segment_text）。
为什么要有它：绑定 GLB 的场景没有旧体块世界，派生事实为空；全景图 + 说明能
让陈设一致，却管不住布局——不该入画的大件（正对镜头的公案）反复入画。
2026-12-19 余杭县衙大堂三镜八轮对照（40 张）：只加这一段，不该入画的公案
0/20 入画（不加清单 14/20），立柱位置 18/20、入口 17/20 相符；只换新截图、
不加清单的对照组与不加清单时几乎一样——起作用的是清单，不是截图。

规则（纯函数；取值见 SpatialPromptConstants.SPATIAL_FRAME_LIST_*）：
- 物体盒沿包围盒四边采样，机位前方的采样点给出画面横向角度范围。位置只给
  粗分档（画面左侧 / 中部偏左 / 中部 / 中部偏右 / 右侧，贴边写「贴着画面
  左/右缘」），不给百分比。
- 「不该有」只列大件、立牌与门，而且只列出界 30° 以内或在机位身后的；离机位
  1 米以内的补「在镜头左/右手边」。少提——列多了反而把东西「提」进画面。
  机位身后的门也照旧点名：2026-12-19 试过不点名（分镜 14 各 5 张），门并不会少
  （都是 5/5 有门），反而从画面左缘挪到了中间。
- 柱子按圆柱算轮廓：角度范围整个落在某根更近的柱子里的物体不写进「应有」
  （2026-12-19 分镜12：清单把被贴镜头的柱子挡住的东侧立牌写成「贴着画面
  左缘」，模型 5/5 照着画错）；柱心离机位不足 0.5 米的入画柱子单独写
  「紧贴镜头左/右侧，占据画面左/右缘」。
- 机位落进物体范围里的不写（脚下的台基、贴身的柜子没有位置信息量）。
- 同一个名字整段只说一处（楼道里几扇门都叫「西侧门」）：已在「应有」里的不进
  「不该有」，「不该有」里同名的只留出界最少的那件。
- 第一批只把立柱与门洞写进「应有」（SPATIAL_FRAME_LIST_IN_KINDS）。

已知局限：只算了柱子遮挡，人物和家具的遮挡没算；GLB 里没有节点的东西
（兵器架、堂鼓一类只在材质描述或全景图里有）清单管不到。
"""
from __future__ import annotations

import logging
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from config.constant import SpatialPromptConstants
from services.storyboard_spatial.glb_layout import KIND_DOOR, KIND_PILLAR, KIND_SHELL

logger = logging.getLogger(__name__)

FRAME_LIST_LEAD = "本镜入画清单（按 3D 场景坐标与本镜机位算出，成图背景以此为准）："

_EXTENT_STEP_M = 0.05                     # 包围盒四边采样间距（米）
_EXTENT_MAX_DIVISIONS = 64                # 特大物体（室外立面）每条边最多分成几段
_FRONT_MIN_M = 0.05                       # 沿机位朝向的距离不超过它不算「机位前方」
_POSITION_BOUNDS = (0.2, 0.4, 0.6, 0.8)   # 画面横向位置（0~1）的分档边界
_POSITION_WORDS = ("画面左侧", "画面中部偏左", "画面中部", "画面中部偏右", "画面右侧")
_EDGE_LEFT = (0.02, 0.35)                 # 贴着画面左缘：左缘几乎压边，右缘不越过 35%
_EDGE_RIGHT = (0.98, 0.65)                # 贴着画面右缘：右缘几乎压边，左缘不早于 65%


class FrameCamera:
    """本镜机位的水平几何（Y-up，米）。angle() 给物体相对画面中轴的角度（右正左负）与沿轴距离。"""

    __slots__ = ("x", "z", "fx", "fz", "rx", "rz", "half", "_x_scale")

    def __init__(self, eye: Sequence[float], target: Sequence[float], fov: float, aspect: float) -> None:
        self.x, self.z = float(eye[0]), float(eye[2])
        forward_x, forward_z = float(target[0]) - self.x, float(target[2]) - self.z
        length = math.hypot(forward_x, forward_z)
        if length < 1e-9 or fov <= 0 or aspect <= 0:
            raise ValueError("机位无效")
        self.fx, self.fz = forward_x / length, forward_z / length      # 画面中轴方向
        self.rx, self.rz = -self.fz, self.fx                            # 画面右侧方向
        tan_half = math.tan(math.radians(fov) / 2.0) * float(aspect)   # 与 three_composition.tan_h_from 同式
        self.half = math.degrees(math.atan(tan_half))                  # 水平视半角
        self._x_scale = 1.0 / (2.0 * tan_half)                         # screen_x = 0.5 + tan(角) × 它

    @classmethod
    def from_camera(cls, camera: Any, aspect: Any) -> Optional["FrameCamera"]:
        """parse_three_code(code)["camera"]（eye / target / fov）+ 画幅宽高比 → 机位；无效返回 None。"""
        if not isinstance(camera, dict) or aspect is None:
            return None
        try:
            return cls(camera["eye"], camera["target"], float(camera.get("fov") or 0), float(aspect))
        except (KeyError, TypeError, ValueError, IndexError):
            return None

    def angle(self, x: float, z: float) -> Tuple[float, float]:
        dx, dz = x - self.x, z - self.z
        return (
            math.degrees(math.atan2(dx * self.rx + dz * self.rz, dx * self.fx + dz * self.fz)),
            dx * self.fx + dz * self.fz,
        )

    def screen_x(self, angle_deg: float) -> float:
        return 0.5 + math.tan(math.radians(angle_deg)) * self._x_scale

    def rel(self, x: float, z: float) -> Tuple[float, float]:
        """点相对机位的平面坐标 (u, v)，米：u 画面右侧为正，v 沿机位朝向为正（plan_figure 画平面图用）。"""
        dx, dz = x - self.x, z - self.z
        return dx * self.rx + dz * self.rz, dx * self.fx + dz * self.fz

    def vec(self, dx: float, dz: float) -> Tuple[float, float]:
        """世界方向向量 → (u, v) 方向向量（与 rel 同一组基）。"""
        return dx * self.rx + dz * self.rz, dx * self.fx + dz * self.fz


def box_extent(cam: FrameCamera, box: Dict[str, Any]) -> Dict[str, Any]:
    """物体盒在画面里的横向角度范围（沿包围盒四边采样，只取机位前方的点）。

    返回 {behind, contains_camera, in_frame, angles, depth, xs, gap}：
    - contains_camera：机位落在包围盒范围里（脚下的台基、贴身的柜子）；
    - behind：整体在机位身后；
    - angles=(最小角, 最大角)，右正左负；depth=机位前方最近采样点的距离；
    - xs=(左缘, 右缘) 的画面横向位置（0~1，可越界）；in_frame=与视场有重叠；
    - gap=与视场边界的角度间隙（0 = 有重叠）。
    不可用的字段为 None。
    """
    min_x, max_x = float(box["min_x"]), float(box["max_x"])
    min_z, max_z = float(box["min_z"]), float(box["max_z"])
    empty: Dict[str, Any] = {
        "behind": False, "contains_camera": False, "in_frame": False,
        "angles": None, "depth": None, "xs": None, "gap": None,
    }
    if min_x <= cam.x <= max_x and min_z <= cam.z <= max_z:
        return dict(empty, contains_camera=True)
    width, depth_span = max_x - min_x, max_z - min_z
    step = max(_EXTENT_STEP_M, max(width, depth_span) / _EXTENT_MAX_DIVISIONS)
    nx = max(1, min(_EXTENT_MAX_DIVISIONS, int(round(width / step))))
    nz = max(1, min(_EXTENT_MAX_DIVISIONS, int(round(depth_span / step))))
    xs = [min_x + width * i / nx for i in range(nx + 1)]
    zs = [min_z + depth_span * i / nz for i in range(nz + 1)]
    samples = (
        [(x, min_z) for x in xs] + [(x, max_z) for x in xs]
        + [(min_x, z) for z in zs] + [(max_x, z) for z in zs]
    )
    # 机位前方的点 |角| < 90°，不会跨 ±180°，可以直接取最小 / 最大
    front = [angled for angled in (cam.angle(x, z) for x, z in samples) if angled[1] > _FRONT_MIN_M]
    if not front:
        return dict(empty, behind=True)
    low = min(angle for angle, _ in front)
    high = max(angle for angle, _ in front)
    gap = max(low - cam.half, -cam.half - high, 0.0)
    return dict(
        empty,
        in_frame=gap == 0.0,
        angles=(low, high),
        depth=min(dist for _, dist in front),
        xs=(cam.screen_x(low), cam.screen_x(high)),
        gap=gap,
    )


def _position_phrase(low: float, high: float) -> str:
    """物体在画面里的横向范围（0~1，可越界）→ 粗分档措辞。"""
    clipped_low, clipped_high = max(low, 0.0), min(high, 1.0)
    center = (clipped_low + clipped_high) / 2.0
    text = _POSITION_WORDS[-1]
    for bound, word in zip(_POSITION_BOUNDS, _POSITION_WORDS):
        if center < bound:
            text = word
            break
    if low < _EDGE_LEFT[0] and high < _EDGE_LEFT[1]:
        text = "贴着画面左缘"
    if high > _EDGE_RIGHT[0] and low > _EDGE_RIGHT[1]:
        text = "贴着画面右缘"
    return text


def _at(phrase: str) -> str:
    """「贴着…」直接用，其余位置前加「在」。"""
    return phrase if phrase.startswith("贴") else "在" + phrase


def _out_phrase(cam: FrameCamera, extent: Dict[str, Any], near_m: float) -> str:
    """不在画面里的物体 → 它相对画面与镜头的位置。"""
    if extent["behind"]:
        return "在镜头身后"
    low, high = extent["angles"]
    near = float(extent["depth"]) < near_m
    if high < -cam.half:
        return "在镜头左手边，画面左侧外" if near else "在画面左侧外"
    return "在镜头右手边，画面右侧外" if near else "在画面右侧外"


def _pillar_radius(box: Dict[str, Any]) -> float:
    """柱子按圆柱算遮挡时的半径：包围盒水平短边的一半，夹在常量区间内。"""
    half_short = min(float(box["w"]), float(box["d"])) / 2.0
    return min(
        max(half_short, float(SpatialPromptConstants.SPATIAL_FRAME_LIST_PILLAR_R_MIN_M)),
        float(SpatialPromptConstants.SPATIAL_FRAME_LIST_PILLAR_R_MAX_M),
    )


def _pillar_silhouettes(cam: FrameCamera, objects: List[Dict[str, Any]]) -> Dict[int, Tuple[float, float, float, float]]:
    """各柱子按圆柱算出的轮廓 {物体序号: (角度下限, 角度上限, 柱心到机位的距离, 半径)}。柱心在机位身后的不返回。"""
    out: Dict[int, Tuple[float, float, float, float]] = {}
    for index, obj in enumerate(objects):
        if obj["kind"] != KIND_PILLAR:
            continue
        box = obj["box"]
        angle, depth = cam.angle(box["cx"], box["cz"])
        if depth <= 0:
            continue
        dist = math.hypot(box["cx"] - cam.x, box["cz"] - cam.z)
        radius = _pillar_radius(box)
        wide = math.degrees(math.asin(min(1.0, radius / dist))) if dist > 1e-6 else 90.0
        out[index] = (angle - wide, angle + wide, dist, radius)
    return out


def _hidden_by_pillar(
    silhouettes: Dict[int, Tuple[float, float, float, float]],
    low: float,
    high: float,
    depth: float,
    skip: Optional[int] = None,
) -> Optional[int]:
    """角度范围 [low, high] 整个落在某根更近的柱子轮廓里 → 返回那根柱子的序号，否则 None。"""
    for index, (pillar_low, pillar_high, dist, radius) in silhouettes.items():
        if index != skip and dist + radius < depth and pillar_low <= low and high <= pillar_high:
            return index
    return None


def _merge(entries: Sequence[Tuple[str, str]]) -> str:
    """[(名, 措辞)] → 「甲、乙在…；丙在…」。同一措辞的物体名合并，重复的（名, 措辞）只留一个。"""
    groups: Dict[str, List[str]] = {}
    seen = set()
    for name, phrase in entries:
        if (name, phrase) in seen:
            continue
        seen.add((name, phrase))
        groups.setdefault(phrase, []).append(name)
    return "；".join("%s%s" % ("、".join(names), phrase) for phrase, names in groups.items())


def build_frame_list(camera: Any, boxes: Optional[List[Dict[str, Any]]], aspect: Any) -> Dict[str, Any]:
    """本镜机位 + GLB 物体盒 → 入画清单。返回 {"text": 正文（没有可列的为空串）, "items": 明细}。

    明细每项 {name, kind, list, phrase, …}，list ∈ {in, out, hidden, dropped}，供核对与单测。
    """
    empty = {"text": "", "items": []}
    cam = FrameCamera.from_camera(camera, aspect)
    if cam is None or not boxes:
        return empty
    in_kinds = tuple(SpatialPromptConstants.SPATIAL_FRAME_LIST_IN_KINDS or ())
    out_kinds = tuple(SpatialPromptConstants.SPATIAL_FRAME_LIST_OUT_KINDS or ())
    out_max_gap = float(SpatialPromptConstants.SPATIAL_FRAME_LIST_OUT_MAX_GAP_DEG)
    near_m = float(SpatialPromptConstants.SPATIAL_FRAME_LIST_NEAR_M)
    near_skip_m = float(SpatialPromptConstants.SPATIAL_FRAME_LIST_NEAR_SKIP_M)
    max_items = max(1, int(SpatialPromptConstants.SPATIAL_FRAME_LIST_MAX_ITEMS))

    objects: List[Dict[str, Any]] = []
    for raw in boxes:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("label") or raw.get("name") or "").strip()
        kind = str(raw.get("kind") or "")
        if not name or kind == KIND_SHELL or kind not in in_kinds + out_kinds:
            continue
        try:
            box = dict(
                raw,
                w=float(raw["max_x"]) - float(raw["min_x"]),
                d=float(raw["max_z"]) - float(raw["min_z"]),
                cx=(float(raw["min_x"]) + float(raw["max_x"])) / 2.0,
                cz=(float(raw["min_z"]) + float(raw["max_z"])) / 2.0,
            )
        except (KeyError, TypeError, ValueError):
            continue
        objects.append({"box": box, "name": name, "kind": kind, "extent": box_extent(cam, box)})

    silhouettes = _pillar_silhouettes(cam, objects)
    in_entries: List[Tuple[float, str, str, Dict[str, Any]]] = []       # (画面横向位置, 名, 措辞, 明细)
    out_entries: List[Tuple[float, str, str, Dict[str, Any]]] = []      # (出界角度, 名, 措辞, 明细)
    items: List[Dict[str, Any]] = []
    for index, obj in enumerate(objects):
        kind, extent = obj["kind"], obj["extent"]
        if extent["contains_camera"]:
            continue
        if extent["in_frame"]:
            if kind not in in_kinds:
                continue
            low, high = extent["angles"]
            if kind == KIND_PILLAR:
                silhouette = silhouettes.get(index)
                if silhouette is None:
                    continue                                    # 柱心在机位身后：不写
                pillar_low, pillar_high, dist, radius = silhouette
                hidden_by = _hidden_by_pillar(silhouettes, pillar_low, pillar_high, dist + radius, skip=index)
                if hidden_by is not None:
                    items.append({"name": obj["name"], "kind": kind, "list": "hidden", "hidden_by": objects[hidden_by]["name"]})
                    continue
                if dist < near_skip_m:
                    if pillar_high < -cam.half or pillar_low > cam.half:
                        continue                                # 紧贴镜头但不在画面里
                    side = "左" if pillar_low + pillar_high < 0 else "右"
                    phrase = "紧贴镜头%s侧，占据画面%s缘" % (side, side)
                    xs = (cam.screen_x(max(pillar_low, -cam.half)), cam.screen_x(min(pillar_high, cam.half)))
                elif float(extent["depth"]) >= near_skip_m:
                    phrase = _at(_position_phrase(*extent["xs"]))
                    xs = extent["xs"]
                else:
                    continue
            else:
                if float(extent["depth"]) < near_skip_m:
                    continue                                    # 这么近的入画物体没有位置信息量
                hidden_by = _hidden_by_pillar(silhouettes, low, high, float(extent["depth"]))
                if hidden_by is not None:
                    items.append({"name": obj["name"], "kind": kind, "list": "hidden", "hidden_by": objects[hidden_by]["name"]})
                    continue
                phrase = _at(_position_phrase(*extent["xs"]))
                xs = extent["xs"]
            center = max(0.0, min(1.0, (xs[0] + xs[1]) / 2.0))
            item = {
                "name": obj["name"], "kind": kind, "list": "in", "phrase": phrase,
                "angles": [round(low, 1), round(high, 1)], "depth": round(float(extent["depth"]), 2),
                "xs": [round(xs[0], 3), round(xs[1], 3)],
            }
            in_entries.append((center, obj["name"], phrase, item))
            continue
        if kind not in out_kinds:
            continue
        if extent["behind"]:
            phrase, sort_gap = "在镜头身后", 180.0
        else:
            gap, depth = float(extent["gap"]), float(extent["depth"])
            if gap > out_max_gap and not depth < near_m:
                continue
            phrase, sort_gap = _out_phrase(cam, extent, near_m), gap
        item = {
            "name": obj["name"], "kind": kind, "list": "out", "phrase": phrase,
            "gap": None if extent["gap"] is None else round(float(extent["gap"]), 1),
            "depth": None if extent["depth"] is None else round(float(extent["depth"]), 2),
        }
        out_entries.append((sort_gap, obj["name"], phrase, item))

    # 「应有」从左到右；「不该有」出界越少越靠前（越容易被模型顺手画出来），机位身后的排最后
    in_entries.sort(key=lambda entry: entry[0])
    out_entries.sort(key=lambda entry: entry[0])
    kept_in = in_entries[:max_items]
    kept_out: List[Tuple[float, str, str, Dict[str, Any]]] = []
    # 同一个名字整段只说一处：楼道、走廊里好几扇门同名（都叫「西侧门」），一扇入画、
    # 另一扇在画外时，既写「西侧门贴着画面右缘」又写「不该有——西侧门」会自相矛盾。
    # 已在「应有」里的名字不进「不该有」；「不该有」里同名的只留出界最少的那件。
    named = {entry[1] for entry in kept_in}
    dropped: List[Dict[str, Any]] = []
    for entry in out_entries:
        if entry[1] in named or len(kept_out) >= max_items:
            entry[3]["list"] = "dropped"
            dropped.append(entry[3])
            continue
        named.add(entry[1])
        kept_out.append(entry)

    text = ""
    in_text = _merge([(name, phrase) for _, name, phrase, _ in kept_in])
    out_text = _merge([(name, phrase) for _, name, phrase, _ in kept_out])
    if in_text:
        text += "画面里应有——" + in_text + "。"
    if out_text:
        text += "画面里不该有——" + out_text + "。以上都不入画，不要画。"
    return {
        "text": FRAME_LIST_LEAD + text if text else "",
        "items": items + [entry[3] for entry in kept_in] + [entry[3] for entry in kept_out] + dropped,
    }


def glb_frame_list_text(camera: Any, boxes: Optional[List[Dict[str, Any]]], aspect: Any) -> str:
    """构图指令入口：开关关闭、没有物体盒、计算失败都返回空串，调用方逐字节保持老行为。"""
    if not SpatialPromptConstants.SPATIAL_FRAME_LIST_ENABLED or not boxes:
        return ""
    try:
        return build_frame_list(camera, boxes, aspect)["text"]
    except Exception:
        logger.warning("frame-list: 入画清单计算失败，本镜不带入画清单", exc_info=True)
        return ""


__all__ = ["FRAME_LIST_LEAD", "FrameCamera", "build_frame_list", "box_extent", "glb_frame_list_text"]
