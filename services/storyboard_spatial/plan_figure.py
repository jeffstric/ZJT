# -*- coding: utf-8 -*-
"""GLB 场景的「3D 场景平面图」：按 GLB 物体盒 + 本镜机位 + 人物站位画一张俯视平面示意（PNG）。

为什么要它：分镜生图原本注入前端渲染的「3D 俯视鸟瞰图」（prompt_json.shot_top_view_image：
按 location 布景世界渲染 + 绿色机位标记）。绑定 GLB 的场景没有布景世界，这张图几乎
空白（只剩人偶名字和机位绿标），对布局没有信息量。2026-12-19 用户拍板：这类场景
改用平面示意图——与「本镜入画清单」（frame_list.py）用同一份 GLB 物体盒、同一个机位。

画法（是画图不是渲染）：
- 朝向：本镜拍摄方向朝上。图的上方 = 画面深处，左右与成图一致；蓝色扇形就是成图
  拍到的范围（水平视角按机位 fov 与画幅宽高比算，与 frame_list.FrameCamera 同式），
  裁在房间（地板 + 墙的范围）之内。
- 每件物体按四个角点投影成多边形：平面图随机位朝向旋转，用屏幕外接矩形画会把
  斜着的墙撑成盖住房间的大方块。墙深色细线，地板 / 台基浅色面，梁、顶不画。
- 陈设：大件家具褐色块并写名字，柱子深色圆点，门绿、窗黄、立牌红、栏杆橙；小件
  浅灰不写名字；吊灯吊扇不画。名字先给扇形内的物体，找不到不压别人的位置就不写；
  同名物体最多标两处（楼外楼道口 38 扇窗不能全是字）。
- 机位、人物圆点的名字必须写出来：紧邻的四个位置都被占时向外一圈圈找空位并画引线，
  不压在别的字或圆点上；指北针占的位置也算障碍物。
- 机位：蓝色圆点 + 扇形 + 朝向箭头；人物：带名字的圆点；右上角指北针；底部图例。

产物按内容寻址落在 upload/three_plan/plan_<sha1>.png：GLB 文件、机位、人物站位、
画幅、画法版本任一变化都是另一张图，不存在「过期」问题。Pillow / 字体缺失、任何
异常都返回 None，调用方回退到原来的鸟瞰图（fail-open）。字体用仓库自带的
NotoSansSC（与 AIGC 角标同一份），Windows / Linux / macOS 不依赖系统字体。

坐标：GLB 世界坐标，Y 向上，单位米；罗盘口径 0=北=-Z、90=东=+X（compass.py）。
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import math
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFont

from config.constant import AIGC_EXPLICIT_FONT_REL, SpatialPromptConstants, StoryboardFeatureFlags
from services.storyboard_spatial.frame_list import FrameCamera
from services.storyboard_spatial.glb_layout import (
    KIND_DOOR,
    KIND_MAJOR,
    KIND_MINOR,
    KIND_PILLAR,
    KIND_RAIL,
    KIND_SHELL,
    KIND_SIGN,
    KIND_WINDOW,
    ROLE_FLOOR,
    ROLE_WALL,
    load_location_glb_boxes,
    location_glb_url,
    shell_role,
)
from services.storyboard_spatial.three_code import normalize_three_scene_code
from services.storyboard_spatial.three_composition import replay_actor_chain
from services.storyboard_spatial.three_framing import parse_three_code
from utils.project_path import get_project_root, get_upload_dir

logger = logging.getLogger(__name__)

SHOT_PLAN_SOURCE_TYPE = "shot_plan"          # 与 shot_top_view 分键：两者的提示词使用说明不同
SHOT_PLAN_LEGEND_TYPE = "3D场景平面图"
PLAN_SUBDIR = "three_plan"

Rect = Tuple[float, float, float, float]     # (min_x, max_x, min_z, max_z)
Point = Tuple[float, float]
Box = Tuple[float, float, float, float]      # 画布上的外接矩形 (x0, y0, x1, y1)

_SS = 2                                      # 超采样：先画 2 倍尺寸再缩小，线条和文字才有抗锯齿
_MARGIN_PX = 44
_TITLE_PX = 50
_LEGEND_PX = 64
_LABEL_RATIO = 0.026                         # 名字号 = 画布宽 × 它（1024 宽 → 27 px）
_LABEL_LIMIT_PER_NAME = 2
_LABEL_MAX = 14
_PAD_M = 0.3                                 # 内容四周留白（米）
_CONE_ALPHA = 46
_CONE_MIN_ARROW_PX = 40
_LABEL_RING_STEP_PX = 6                    # 圆点的名字四个紧邻位置都被占时，向外一圈圈找空位，每圈 6 像素
_LABEL_RING_MAX_PX = 96
_LABEL_RING_DIRS = 16

_BG = (250, 249, 246)
_FLOOR = (238, 234, 226)
_WALL = (45, 45, 45)
_TEXT = (28, 30, 33)
_HALO = (255, 255, 255)
_LEADER = (150, 150, 150)
_CAMERA = (31, 111, 235)
_PILLAR = (77, 60, 52)
_ACTOR_COLORS = (
    (142, 68, 173), (192, 57, 43), (22, 160, 133),
    (41, 128, 185), (214, 130, 24), (72, 143, 53),
)
# 类别 → (填充, 描边, 是否写名字)
_KIND_STYLE = {
    KIND_MAJOR: ((168, 112, 74), (120, 76, 46), True),
    KIND_MINOR: ((214, 212, 208), (176, 174, 170), False),
    KIND_DOOR: ((86, 150, 96), (54, 110, 66), True),
    KIND_WINDOW: ((226, 192, 86), (160, 128, 40), True),
    KIND_SIGN: ((176, 60, 60), (120, 36, 36), True),
    KIND_RAIL: ((206, 142, 66), (150, 96, 34), True),
}
_LEGEND = (
    ("camera", "机位"), ("cone", "拍摄范围"), ("actor", "人物"),
    (KIND_MAJOR, "家具"), (KIND_PILLAR, "立柱"), (KIND_DOOR, "门"),
    (KIND_WINDOW, "窗"), (KIND_SIGN, "立牌"), (KIND_RAIL, "栏杆"),
)


# ============================ 字体与文字 ============================
_font_cache: Dict[int, Optional[Any]] = {}


def _font(size_px: int) -> Optional[Any]:
    """仓库自带的中文字体；缺失返回 None（调用方不画文字，图照出）。"""
    size_px = max(10, int(size_px))
    if size_px not in _font_cache:
        font = None
        try:
            path = Path(get_project_root()) / AIGC_EXPLICIT_FONT_REL
            if path.is_file():
                font = ImageFont.truetype(str(path), size_px)
        except Exception:
            font = None
        _font_cache[size_px] = font
    return _font_cache[size_px]


def _text_box(
    draw: ImageDraw.ImageDraw, text: str, font: Any, xy: Sequence[float] = (0.0, 0.0), halo: bool = True,
) -> Box:
    """文字的盒子 (left, top, right, bottom)：含 1px 白描边（halo），以 xy 为锚。"""
    return draw.textbbox((xy[0], xy[1]), text, font=font, stroke_width=_SS if halo else 0)


def _text_size(draw: ImageDraw.ImageDraw, text: str, font: Any) -> Tuple[int, int]:
    left, top, right, bottom = _text_box(draw, text, font)
    return right - left, bottom - top


def _put_text(
    draw: ImageDraw.ImageDraw, xy: Sequence[float], text: str, font: Any,
    fill: Sequence[int] = _TEXT, halo: bool = True,
) -> Box:
    """把文字盒子的左上角对到 xy（textbbox 的 left/top 可能非 0，这里抵消掉）；返回文字占的盒子。"""
    left, top, right, bottom = _text_box(draw, text, font)
    draw.text(
        (xy[0] - left, xy[1] - top), text, font=font, fill=tuple(fill),
        stroke_width=_SS if halo else 0, stroke_fill=_HALO,
    )
    return (xy[0], xy[1], xy[0] + (right - left), xy[1] + (bottom - top))


# ============================ 几何 ============================
def _box_rect(box: Dict[str, Any]) -> Optional[Rect]:
    """物体盒的 (min_x, max_x, min_z, max_z)；缺字段 / 非数字 → None。"""
    try:
        min_x, max_x = float(box["min_x"]), float(box["max_x"])
        min_z, max_z = float(box["min_z"]), float(box["max_z"])
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (min_x, max_x, min_z, max_z)):
        return None
    return min(min_x, max_x), max(min_x, max_x), min(min_z, max_z), max(min_z, max_z)


def _bbox(points: Sequence[Point]) -> Box:
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return min(xs), min(ys), max(xs), max(ys)


def _overlap(a: Sequence[float], b: Sequence[float], gap: float = 0.0) -> bool:
    return a[0] < b[2] + gap and b[0] < a[2] + gap and a[1] < b[3] + gap and b[1] < a[3] + gap


def _clip_poly(subject: Sequence[Point], boundary: Sequence[Point]) -> List[Point]:
    """凸多边形 subject 裁到凸多边形 boundary 内（Sutherland–Hodgman，逐边）。"""
    if len(boundary) < 3 or len(subject) < 3:
        return []
    area = sum(
        boundary[index][0] * boundary[(index + 1) % len(boundary)][1]
        - boundary[(index + 1) % len(boundary)][0] * boundary[index][1]
        for index in range(len(boundary))
    )
    edge_from = list(boundary) if area > 0 else list(reversed(boundary))

    def side(point: Point, a: Point, ex: float, ey: float) -> float:
        return ex * (point[1] - a[1]) - ey * (point[0] - a[0])

    def intersect(p: Point, q: Point, a: Point, ex: float, ey: float) -> Point:
        dx, dy = q[0] - p[0], q[1] - p[1]
        denominator = ex * dy - ey * dx
        if abs(denominator) < 1e-12:
            return q
        ratio = (ey * (p[0] - a[0]) - ex * (p[1] - a[1])) / denominator
        return (p[0] + dx * ratio, p[1] + dy * ratio)

    out: List[Point] = [tuple(point) for point in subject]
    for index, a in enumerate(edge_from):
        if not out:
            break
        b = edge_from[(index + 1) % len(edge_from)]
        ex, ey = b[0] - a[0], b[1] - a[1]
        clipped: List[Point] = []
        for position, cur in enumerate(out):
            prev = out[position - 1]
            if side(cur, a, ex, ey) >= 0:
                if side(prev, a, ex, ey) < 0:
                    clipped.append(intersect(prev, cur, a, ex, ey))
                clipped.append(cur)
            elif side(prev, a, ex, ey) >= 0:
                clipped.append(intersect(prev, cur, a, ex, ey))
        out = clipped
    return out


class _Plan:
    """世界坐标 → 超采样画布像素；本镜拍摄方向朝上，画面右侧朝右。

    (u, v) 是点相对机位的平面坐标：u 画面右侧为正，v 沿机位朝向为正（FrameCamera.rel）。
    """

    def __init__(self, cam: FrameCamera, scale: float, min_u: float, max_v: float, ox: float, oy: float) -> None:
        self.cam, self.scale, self.min_u, self.max_v, self.ox, self.oy = cam, scale, min_u, max_v, ox, oy

    def px(self, x: float, z: float) -> Point:
        return self.px_uv(*self.cam.rel(x, z))

    def px_uv(self, u: float, v: float) -> Point:
        return self.ox + (u - self.min_u) * self.scale, self.oy + (self.max_v - v) * self.scale

    def vec(self, dx: float, dz: float) -> Point:
        """世界方向向量 → 画布方向（像素/米）。"""
        u, v = self.cam.vec(dx, dz)
        return u * self.scale, -v * self.scale

    def quad(self, rect: Rect) -> List[Point]:
        """物体盒四个角（世界坐标的矩形，画出来是随机位朝向旋转的四边形）。"""
        return [
            self.px(rect[0], rect[2]), self.px(rect[1], rect[2]),
            self.px(rect[1], rect[3]), self.px(rect[0], rect[3]),
        ]


# ============================ 画图 ============================
def _draw_box(
    draw: ImageDraw.ImageDraw, quad: Sequence[Point],
    fill: Sequence[int], outline: Optional[Sequence[int]] = None, line: int = _SS,
) -> None:
    draw.polygon(quad, fill=tuple(fill))
    if outline is not None:
        draw.line(list(quad) + [quad[0]], fill=tuple(outline), width=line, joint="curve")


def _arrow_head(tip: Point, direction: Point, size: float) -> List[Point]:
    norm = math.hypot(*direction) or 1.0
    ux, uy = direction[0] / norm, direction[1] / norm
    return [
        tip,
        (tip[0] - ux * size * 2 - uy * size, tip[1] - uy * size * 2 + ux * size),
        (tip[0] - ux * size * 2 + uy * size, tip[1] - uy * size * 2 - ux * size),
    ]


def _legend_glyph(draw: ImageDraw.ImageDraw, kind: str, cx: float, cy: float, size: float) -> None:
    if kind in ("camera", "actor"):
        radius = size * 0.42
        draw.ellipse(
            (cx - radius, cy - radius, cx + radius, cy + radius),
            fill=_CAMERA if kind == "camera" else _ACTOR_COLORS[0], outline=_HALO, width=_SS,
        )
    elif kind == "cone":
        draw.polygon(
            [(cx - size * 0.45, cy + size * 0.42), (cx, cy - size * 0.46), (cx + size * 0.45, cy + size * 0.42)],
            fill=_CAMERA,
        )
    elif kind == KIND_PILLAR:
        radius = size * 0.4
        draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=_PILLAR)
    else:
        fill, outline, _labeled = _KIND_STYLE.get(kind, ((120, 120, 120), (80, 80, 80), False))
        half = size * 0.38
        draw.rectangle((cx - half, cy - half, cx + half, cy + half), fill=fill, outline=outline, width=_SS)


def _collect(
    boxes: Any, actors: Any,
) -> Tuple[List[Rect], List[Rect], List[Tuple[str, str, Rect]], List[Tuple[str, Tuple[float, float]]]]:
    """物体盒 → (墙, 面, 陈设 [(类别, 名字, 矩形)])；人物站位 → [(名字, (x, z))]。"""
    walls: List[Rect] = []
    floors: List[Rect] = []
    objects: List[Tuple[str, str, Rect]] = []
    for raw in boxes or []:
        if not isinstance(raw, dict):
            continue
        rect = _box_rect(raw)
        if rect is None:
            continue
        kind = str(raw.get("kind") or "")
        name = str(raw.get("label") or raw.get("name") or "").strip()
        if kind == KIND_SHELL:
            try:
                height = float(raw.get("h") or 0.0)
            except (TypeError, ValueError):
                height = 0.0
            role = shell_role(name, rect[1] - rect[0], rect[3] - rect[2], height)
            if role == ROLE_WALL:
                walls.append(rect)
            elif role == ROLE_FLOOR:
                floors.append(rect)
            continue
        if kind in _KIND_STYLE or kind == KIND_PILLAR:
            objects.append((kind, name, rect))
    people: List[Tuple[str, Tuple[float, float]]] = []
    entries = sorted(actors.items(), key=lambda item: str(item[0])) if isinstance(actors, dict) else []
    for raw_name, pos in entries:
        try:
            x, z = float(pos[0]), float(pos[1])
        except (TypeError, ValueError, IndexError):
            continue
        if math.isfinite(x) and math.isfinite(z):
            people.append((str(raw_name), (x, z)))
    return walls, floors, objects, people


def _label_spot(box: Box, text_w: int, text_h: int, obstacles: Sequence[Box], limit: Box) -> Optional[Box]:
    """物体外写名字的位置：依次试右、左、下、上（横长的物体先试上下），不压障碍物、不出内容区。"""
    x0, y0, x1, y1 = box
    gap = 4 * _SS
    middle_x, middle_y = (x0 + x1) / 2 - text_w / 2, (y0 + y1) / 2 - text_h / 2
    candidates: List[Box] = [
        (x1 + gap, middle_y, x1 + gap + text_w, middle_y + text_h),
        (x0 - gap - text_w, middle_y, x0 - gap, middle_y + text_h),
        (middle_x, y1 + gap, middle_x + text_w, y1 + gap + text_h),
        (middle_x, y0 - gap - text_h, middle_x + text_w, y0 - gap),
    ]
    if x1 - x0 > y1 - y0:
        candidates = [candidates[2], candidates[3], candidates[0], candidates[1]]
    for candidate in candidates:
        if candidate[0] < limit[0] or candidate[1] < limit[1] or candidate[2] > limit[2] or candidate[3] > limit[3]:
            continue
        if any(_overlap(candidate, obstacle, gap) for obstacle in obstacles):
            continue
        return candidate
    return None


def _ring_spot(
    center: Point, text_w: int, text_h: int, obstacles: Sequence[Box], limit: Box,
) -> Optional[Tuple[Box, Point]]:
    """围绕圆点由近及远找一块不压任何东西的写字位置。

    返回 (文字框, 文字框上离圆点最近的点——引线画到这里)；找遍为止都没有返回 None。
    """
    cx, cy = center
    for step in range(1, _LABEL_RING_MAX_PX // _LABEL_RING_STEP_PX + 1):
        radius = step * _LABEL_RING_STEP_PX * _SS
        for index in range(_LABEL_RING_DIRS):
            theta = 2 * math.pi * index / _LABEL_RING_DIRS + math.pi / _LABEL_RING_DIRS
            x, y = cx + radius * math.cos(theta), cy + radius * math.sin(theta)
            candidate: Box = (x - text_w / 2, y - text_h / 2, x + text_w / 2, y + text_h / 2)
            if candidate[0] < limit[0] or candidate[1] < limit[1] or candidate[2] > limit[2] or candidate[3] > limit[3]:
                continue
            if any(_overlap(candidate, obstacle, 2 * _SS) for obstacle in obstacles):
                continue
            anchor: Point = (min(max(cx, candidate[0]), candidate[2]), min(max(cy, candidate[1]), candidate[3]))
            return candidate, anchor
    return None


def render_plan_figure(
    camera: Any,
    boxes: Optional[List[Dict[str, Any]]],
    actors: Optional[Dict[str, Tuple[float, float]]],
    aspect: Any,
) -> Optional[bytes]:
    """本镜机位 + GLB 物体盒 + 人物站位 → 平面示意 PNG 字节；机位无效返回 None。"""
    cam = FrameCamera.from_camera(camera, aspect)
    if cam is None:
        return None
    walls, floors, objects, people = _collect(boxes, actors)

    # ---- 取景：要画的东西 + 机位 + 人物，四周留白 ----
    us, vs = [0.0], [0.0]
    for rect in walls + floors + [item[2] for item in objects]:
        for x in (rect[0], rect[1]):
            for z in (rect[2], rect[3]):
                u, v = cam.rel(x, z)
                us.append(u)
                vs.append(v)
    for _name, (x, z) in people:
        u, v = cam.rel(x, z)
        us.append(u)
        vs.append(v)
    min_u, min_v = min(us) - _PAD_M, min(vs) - _PAD_M
    span_u = max(max(us) + _PAD_M - min_u, 0.5)
    span_v = max(max(vs) + _PAD_M - min_v, 0.5)

    width = int(SpatialPromptConstants.SPATIAL_PLAN_WIDTH_PX)
    W, M, TITLE, LEGEND = width * _SS, _MARGIN_PX * _SS, _TITLE_PX * _SS, _LEGEND_PX * _SS
    scale = min(
        (W - 2 * M) / span_u,
        (int(SpatialPromptConstants.SPATIAL_PLAN_MAX_HEIGHT_PX) * _SS - 2 * M) / span_v,
    )
    content_h = int(round(span_v * scale)) + 2 * M
    content_h = max(
        int(SpatialPromptConstants.SPATIAL_PLAN_MIN_HEIGHT_PX) * _SS,
        min(int(SpatialPromptConstants.SPATIAL_PLAN_MAX_HEIGHT_PX) * _SS, content_h),
    )
    plan = _Plan(
        cam, scale, min_u, min_v + span_v,
        M + (W - 2 * M - span_u * scale) / 2,
        TITLE + M + (content_h - 2 * M - span_v * scale) / 2,
    )
    limit: Box = (M, TITLE + M, W - M, TITLE + content_h - M)
    label_px = max(16, int(round(width * _LABEL_RATIO)))
    font, small = _font(label_px * _SS), _font(max(12, int(label_px * 0.86)) * _SS)

    image = Image.new("RGB", (W, TITLE + content_h + LEGEND), _BG)
    draw = ImageDraw.Draw(image)

    # ---- 面、墙、小件、柱子、其余陈设（都按四角投影成多边形）----
    for rect in floors:
        _draw_box(draw, plan.quad(rect), _FLOOR)
    for rect in walls:
        _draw_box(draw, plan.quad(rect), _WALL, _WALL, line=3 * _SS)
    for kind, _name, rect in objects:
        if kind == KIND_MINOR:
            _draw_box(draw, plan.quad(rect), _KIND_STYLE[kind][0], _KIND_STYLE[kind][1])
    for kind, _name, rect in objects:
        if kind == KIND_PILLAR:
            cx, cy = plan.px((rect[0] + rect[1]) / 2, (rect[2] + rect[3]) / 2)
            x0, y0, x1, y1 = _bbox(plan.quad(rect))
            radius = max(5 * _SS, min(x1 - x0, y1 - y0) / 2)
            draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=_PILLAR)
    for kind, _name, rect in objects:
        if kind in (KIND_MINOR, KIND_PILLAR):
            continue
        fill, outline, _labeled = _KIND_STYLE[kind]
        _draw_box(draw, plan.quad(rect), fill, outline)

    # ---- 拍摄范围扇形：半透明叠加，裁在房间（地板 + 墙的范围）内 ----
    apex = plan.px(cam.x, cam.z)
    far = max(span_u, span_v) * 1.5
    half_rad = math.radians(cam.half)                        # 水平视半角：左负右正
    room: List[Point] = []
    if walls or floors:
        room_rect: Rect = (
            min(rect[0] for rect in walls + floors), max(rect[1] for rect in walls + floors),
            min(rect[2] for rect in walls + floors), max(rect[3] for rect in walls + floors),
        )
        room = plan.quad(room_rect)
    cone = _clip_poly(
        [
            apex,
            plan.px_uv(-math.sin(half_rad) * far, math.cos(half_rad) * far),
            plan.px_uv(math.sin(half_rad) * far, math.cos(half_rad) * far),
        ],
        room or [(limit[0], limit[1]), (limit[2], limit[1]), (limit[2], limit[3]), (limit[0], limit[3])],
    )
    if len(cone) >= 3:
        overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
        ImageDraw.Draw(overlay).polygon(cone, fill=_CAMERA + (_CONE_ALPHA,))
        image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
        draw = ImageDraw.Draw(image)
        draw.line(cone + [cone[0]], fill=_CAMERA, width=2 * _SS, joint="curve")

    # ---- 机位、朝向箭头、人物 ----
    _vec_x, vec_y = plan.vec(cam.fx, cam.fz)                   # 拍摄方向在画布里恒为竖直向上
    arrow_len = max(_CONE_MIN_ARROW_PX * _SS, -vec_y * 0.9)
    draw.line((apex[0], apex[1], apex[0], apex[1] - arrow_len), fill=_CAMERA, width=5 * _SS)
    draw.polygon(_arrow_head((apex[0], apex[1] - arrow_len), (0.0, -1.0), 5 * _SS), fill=_CAMERA)
    draw.ellipse(
        (apex[0] - 9 * _SS, apex[1] - 9 * _SS, apex[0] + 9 * _SS, apex[1] + 9 * _SS),
        fill=_CAMERA, outline=_HALO, width=3 * _SS,
    )
    # 指北针（右上角）占的位置先算出来登记成障碍物：陈设名字不能写到它上面
    compass = (W - M - 30 * _SS, TITLE + M + 30 * _SS)
    north_x, north_y = plan.vec(0.0, -1.0)                 # 北 = -Z
    norm = math.hypot(north_x, north_y) or 1.0
    unit_x, unit_y = north_x / norm, north_y / norm
    tip = (compass[0] + unit_x * 14 * _SS, compass[1] + unit_y * 14 * _SS)
    compass_north = small or font
    north_w, north_h = _text_size(draw, "北", compass_north) if compass_north is not None else (0, 0)
    north_xy = (compass[0] + unit_x * 42 * _SS - north_w / 2, compass[1] + unit_y * 42 * _SS - north_h / 2)

    obstacles: List[Box] = [
        (compass[0] - 22 * _SS, compass[1] - 22 * _SS, compass[0] + 22 * _SS, compass[1] + 22 * _SS),
        (north_xy[0], north_xy[1], north_xy[0] + north_w, north_xy[1] + north_h),
    ] + [
        _bbox(plan.quad(rect)) for kind, _name, rect in objects if kind != KIND_MINOR
    ] + [
        (cx - 10 * _SS, cy - 10 * _SS, cx + 10 * _SS, cy + 10 * _SS)
        for cx, cy in (
            plan.px((rect[0] + rect[1]) / 2, (rect[2] + rect[3]) / 2)
            for kind, _name, rect in objects if kind == KIND_PILLAR
        )
    ] + [(apex[0] - 7 * _SS, apex[1] - arrow_len - 12 * _SS, apex[0] + 7 * _SS, apex[1])]
    # 记号（圆点、箭头、指北针、已写出的名字）单独记一份：写在物体里的名字压到邻居家具的
    # 色块上没关系（斜着的物体外接矩形偏大，按它查会把公案桌的名字整个查掉），但不能压记号。
    marks: List[Box] = list(obstacles[:2]) + [obstacles[-1]]

    # 圆点（机位、人物）先画，名字不都在这时写：谁先写谁挑位置。机位的名字先写（镜头脚下
    # 基本是空的）；人物站位只有几个又必须写出来，放到陈设名字之后挑——紧邻的四个位置都被占
    # 就外移并画引线，不能压在别的字上（2026-12-19 分镜14：人名叠在「知县公案桌」上）。
    dots: List[Tuple[str, float, float, float]] = [("机位", apex[0], apex[1], 9 * _SS)]
    marks.append((apex[0] - 9 * _SS, apex[1] - 9 * _SS, apex[0] + 9 * _SS, apex[1] + 9 * _SS))
    obstacles.append(marks[-1])
    for index, (name, (x, z)) in enumerate(people):
        px, py = plan.px(x, z)
        radius = 8 * _SS
        draw.ellipse(
            (px - radius, py - radius, px + radius, py + radius),
            fill=_ACTOR_COLORS[index % len(_ACTOR_COLORS)], outline=_HALO, width=3 * _SS,
        )
        dots.append((name, px, py, radius))
        marks.append((px - radius, py - radius, px + radius, py + radius))
        obstacles.append(marks[-1])

    def _dot_label(text: str, cx: float, cy: float, radius: float) -> None:
        """圆点的名字：先试紧邻的四个方向；都被占就向外一圈圈找空位并画引线；再没有才写在右边。"""
        if font is None:
            return
        text_w, text_h = _text_size(draw, text, font)
        spot = _label_spot((cx - radius, cy - radius, cx + radius, cy + radius), text_w, text_h, obstacles, limit)
        if spot is None:
            found = _ring_spot(
                (cx, cy), text_w, text_h,
                obstacles + [(cx - radius, cy - radius, cx + radius, cy + radius)], limit,
            )
            if found is not None:
                spot, anchor = found
                length = math.hypot(anchor[0] - cx, anchor[1] - cy) or 1.0
                draw.line(
                    (cx + (anchor[0] - cx) / length * radius, cy + (anchor[1] - cy) / length * radius,
                     anchor[0], anchor[1]),
                    fill=_LEADER, width=_SS,
                )
            else:
                spot = (cx + radius + 4 * _SS, cy - text_h / 2, cx + radius + 4 * _SS + text_w, cy + text_h / 2)
        _put_text(draw, (spot[0], spot[1]), text, font)
        marks.append(spot)
        obstacles.append(spot)

    _dot_label("机位", apex[0], apex[1], 9 * _SS)

    # ---- 陈设名字：扇形内的先标，放得下才写 ----
    if font is not None:
        labeled = [(kind, name, rect) for kind, name, rect in objects if name and _KIND_STYLE.get(kind, (None, None, False))[2]]
        labeled.sort(key=lambda item: not _in_cone(cam, item[2]))            # 稳定排序：扇形内的排前
        counts: Dict[str, int] = {}
        for kind, name, rect in labeled[:_LABEL_MAX * 3]:
            if len(counts) >= _LABEL_MAX and name not in counts:
                break
            if counts.get(name, 0) >= _LABEL_LIMIT_PER_NAME:
                continue
            box = _bbox(plan.quad(rect))
            inside_font = None
            # 写在物体里的条件按物体的长短边算（不按外接矩形）：细长的匾额、栏杆转过角度后
            # 外接矩形会变大，但字压上去一半悬在物体外面
            short_px = min(rect[1] - rect[0], rect[3] - rect[2]) * scale
            long_px = max(rect[1] - rect[0], rect[3] - rect[2]) * scale
            for candidate in (font, small):                                   # 写不下就换小一号
                if candidate is None:
                    continue
                text_w, text_h = _text_size(draw, name, candidate)
                if long_px >= text_w + 6 * _SS and short_px >= text_h + 4 * _SS:
                    inside_font = candidate
                    break
            if inside_font is not None:
                text_box: Box = (
                    (box[0] + box[2] - text_w) / 2, (box[1] + box[3] - text_h) / 2,
                    (box[0] + box[2] + text_w) / 2, (box[1] + box[3] + text_h) / 2,
                )
                if any(_overlap(text_box, mark) for mark in marks):
                    inside_font = None                    # 字会压到圆点或前面写的名字：改写在外面
            if inside_font is not None:
                _put_text(draw, ((box[0] + box[2] - text_w) / 2, (box[1] + box[3] - text_h) / 2), name, inside_font, fill=_HALO, halo=False)
                marks.append(text_box)
                obstacles.append(box)
            else:
                spot = _label_spot(box, text_w, text_h, obstacles, limit)
                if spot is None:
                    continue
                _put_text(draw, (spot[0], spot[1]), name, font)
                marks.append(spot)
                obstacles.append(spot)
            counts[name] = counts.get(name, 0) + 1

    # ---- 人物圆点的名字（放在陈设名字之后挑位置）----
    for text, cx, cy, radius in dots[1:]:
        _dot_label(text, cx, cy, radius)

    # ---- 标题、指北针、图例 ----
    if font is not None:
        _put_text(draw, (M, 12 * _SS), "俯视平面示意（按 3D 场景布局绘制；上方 = 本镜画面深处）", font)
        draw.ellipse(
            (compass[0] - 22 * _SS, compass[1] - 22 * _SS, compass[0] + 22 * _SS, compass[1] + 22 * _SS),
            fill=_HALO, outline=(120, 120, 120), width=_SS,
        )
        draw.line((*compass, *tip), fill=_TEXT, width=2 * _SS)
        draw.polygon(_arrow_head(tip, (tip[0] - compass[0], tip[1] - compass[1]), 4 * _SS), fill=_TEXT)
        _put_text(draw, north_xy, "北", compass_north)
    if small is not None:
        kinds = {kind for kind, _name, _rect in objects}
        cursor, base_y = M, TITLE + content_h + LEGEND / 2
        for kind, word in _LEGEND:
            if kind not in ("camera", "cone", "actor") and kind not in kinds:
                continue
            glyph = label_px * 0.9 * _SS
            _legend_glyph(draw, kind, cursor + glyph / 2, base_y, glyph)
            cursor += glyph + 5 * _SS
            word_w, word_h = _text_size(draw, word, small)
            _put_text(draw, (cursor, base_y - word_h / 2), word, small, halo=False)
            cursor += word_w + 22 * _SS
            if cursor > W - M:
                break

    buffer = io.BytesIO()
    image.resize((width, (TITLE + content_h + LEGEND) // _SS), Image.LANCZOS).save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _in_cone(cam: FrameCamera, rect: Rect) -> bool:
    """物体中心在本镜拍摄范围内（机位前方、水平视角内）。"""
    angle, depth = cam.angle((rect[0] + rect[1]) / 2, (rect[2] + rect[3]) / 2)
    return depth > 0 and abs(angle) <= cam.half


# ============================ 落盘与入口 ============================
def _plan_key(camera: Dict[str, Any], boxes: Any, actors: Any, aspect: Any) -> str:
    """内容寻址的文件名：机位、人物站位、物体盒、画幅、画法版本任一变化都是另一个名字。"""
    def rounded(values: Any) -> List[float]:
        return [round(float(v), 3) for v in values]

    payload = {
        "v": int(SpatialPromptConstants.SPATIAL_PLAN_VERSION),
        "camera": rounded(camera.get("eye") or ()) + rounded(camera.get("target") or ())
        + [round(float(camera.get("fov") or 0), 3)],
        "aspect": round(float(aspect), 4),
        "actors": sorted(
            [str(name), round(float(pos[0]), 2), round(float(pos[1]), 2)]
            for name, pos in (actors or {}).items()
        ),
        "boxes": [
            [str(box.get("label") or box.get("name") or ""), str(box.get("kind") or "")]
            + [round(float(box[key]), 3) for key in ("min_x", "max_x", "min_z", "max_z")]
            for box in (boxes or []) if isinstance(box, dict)
        ],
    }
    digest = hashlib.sha1(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return digest[:20]


def _write_atomic(path: str, data: bytes) -> None:
    """先写同目录临时文件再 os.replace：并发生图不会读到半张图。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    handle_fd, tmp_path = tempfile.mkstemp(prefix="plan_", suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(handle_fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def ensure_plan_figure_url(
    camera: Dict[str, Any],
    boxes: List[Dict[str, Any]],
    actors: Dict[str, Tuple[float, float]],
    aspect: Any,
) -> Optional[str]:
    """画平面图并落盘（内容寻址：内容相同的一张图直接复用）；返回站内 /upload/three_plan/… 地址，失败 None。"""
    try:
        name = "plan_%s.png" % _plan_key(camera, boxes, actors, aspect)
        target = os.path.join(get_upload_dir(), PLAN_SUBDIR, name)
        if not (os.path.isfile(target) and os.path.getsize(target) > 0):
            data = render_plan_figure(camera, boxes, actors, aspect)
            if not data:
                return None
            _write_atomic(target, data)
        return "/upload/%s/%s" % (PLAN_SUBDIR, name)
    except Exception:
        logger.warning("plan-figure: 3D 场景平面图生成失败，回退鸟瞰图", exc_info=True)
        return None


def build_shot_plan_item(
    location: Any,
    three_code: Any,
    chain_codes: Optional[List[str]],
    aspect: Any,
    glb_boxes: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, str]]:
    """分镜 → 「3D 场景平面图」参考图项；未绑定 GLB、没有机位、画不出来 → None（调用方回退鸟瞰图）。

    glb_boxes：调用方已取好的 GLB 物体盒（与构图指令共用一份）；不传则按场景行现取。
    人物站位与构图指令同口径：链重放（chain_codes ⊕ 本镜代码）的最终站位。
    """
    if not StoryboardFeatureFlags.SHOT_PLAN_FOR_GLB_ENABLED or not location_glb_url(location):
        return None
    try:
        boxes = glb_boxes if glb_boxes is not None else load_location_glb_boxes(location)
        if not boxes:
            return None
        code = str(three_code or "")
        camera = (parse_three_code(code) or {}).get("camera")
        if not camera:
            return None
        codes = [c for c in (chain_codes or []) if normalize_three_scene_code(c)]
        codes.append(code)
        url = ensure_plan_figure_url(camera, boxes, replay_actor_chain(codes), aspect)
    except Exception:
        logger.warning("plan-figure: 3D 场景平面图准备失败，回退鸟瞰图", exc_info=True)
        return None
    if not url:
        return None
    return {
        "type": SHOT_PLAN_LEGEND_TYPE,
        "source_type": SHOT_PLAN_SOURCE_TYPE,
        "name": "",
        "label": SHOT_PLAN_LEGEND_TYPE,
        "url": url,
    }


def has_shot_plan_item(items: List[Dict[str, Any]]) -> bool:
    return any(item.get("source_type") == SHOT_PLAN_SOURCE_TYPE for item in items or [])


__all__ = [
    "SHOT_PLAN_SOURCE_TYPE", "SHOT_PLAN_LEGEND_TYPE", "PLAN_SUBDIR",
    "render_plan_figure", "ensure_plan_figure_url", "build_shot_plan_item", "has_shot_plan_item",
]
