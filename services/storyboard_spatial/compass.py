# -*- coding: utf-8 -*-
"""故事板 3D 空间罗盘方位换算公共层（纯几何，无 IO）。

**罗盘约定（全链路唯一真源）**：
- 北 = +Z、东 = +X、南 = -Z、西 = -X；
- 方位角 azimuth：0~360°，0=北、90=东、180=南、270=西，绕 +Y 顺时针；
- 与角色 facing 完全同口径：facing 0=脸朝 +Z（北）、90=脸朝 +X（东）、
  180=南、270=西（three.js rotation.y 既有约定，见
  services/storyboard_scene_adjust_chat.py 的 SYSTEM_PROMPT）。

用途：把机位/实体坐标换算成「东南 40° 方向、仰 15°、距离 4m」这类
人机共用的方位话术——后端注入 LLM prompt（导演与模型用同一套方位语言，
「把机位移到东边」「人物朝南」可确定性换算），前端聊天气泡展示 reason。
上下/斜向由俯仰角（仰+/俯−）+ 距离表达，罗盘只管水平分量。
"""
from __future__ import annotations

import math
from typing import Any, Dict, Optional, Sequence

# 8 罗盘方位词表（45° 一档，就近归档）
COMPASS_8 = ("北", "东北", "东", "东南", "南", "西南", "西", "西北")

# prompt 注入用的约定文本（两个 chat service 共用，改口径只改这里）
COMPASS_PROMPT_NOTE = (
    "罗盘约定：北=+Z、东=+X、南=-Z、西=-X；方位角 0~360°（0=北、90=东、"
    "180=南、270=西），与角色 facing 完全同口径（facing 0=脸朝北、90=东、"
    "180=南、270=西）。导演说东西南北时按此直接换算，不必猜测坐标轴含义。"
)


def azimuth_deg(point_xz: Sequence[float], anchor_xz: Sequence[float]) -> float:
    """point 相对 anchor 的罗盘方位角（度，0~360，0=北/+Z、90=东/+X）。"""
    dx = float(point_xz[0]) - float(anchor_xz[0])
    dz = float(point_xz[1]) - float(anchor_xz[1])
    return math.degrees(math.atan2(dx, dz)) % 360.0


def compass_name(azimuth: float) -> str:
    """方位角 → 8 罗盘方位词（就近归档：22.5~67.5 均归东北，其余类推）。"""
    index = int(((float(azimuth) % 360.0) + 22.5) // 45.0) % 8
    return COMPASS_8[index]


def pitch_deg(eye_y: float, target_y: float, horizontal_dist: float) -> float:
    """机位相对注视点的俯仰角（度）：仰为正、俯为负、水平≈0。"""
    if horizontal_dist <= 1e-6:
        return 0.0
    return math.degrees(math.atan2(float(eye_y) - float(target_y), float(horizontal_dist)))


def describe_point(
    point_xz: Sequence[float],
    anchor_xz: Sequence[float],
    dist: Optional[float] = None,
) -> str:
    """「东南 40° 方向、距离 4m」话术；dist 缺省时自动算水平距离。"""
    az = azimuth_deg(point_xz, anchor_xz)
    if dist is None:
        dist = math.hypot(
            float(point_xz[0]) - float(anchor_xz[0]),
            float(point_xz[1]) - float(anchor_xz[1]),
        )
    name = compass_name(az)
    if abs(az - round(az / 45.0) * 45.0) < 0.5:
        return f"{name}方向、距离{dist:.1f}m"
    return f"{name}{az:.0f}°方向、距离{dist:.1f}m"


def describe_camera(camera: Dict[str, Any]) -> str:
    """机位相对注视点的完整方位话术：方位角 + 俯仰角 + 距离 + eye 高度。

    camera 兼容 eye/target 为 {x,y,z} 或 [x,y,z] 两种形态；解析不出返回空串。
    """
    eye, target = camera.get("eye"), camera.get("target")

    def _xyz(p: Any) -> Optional[tuple]:
        if isinstance(p, dict):
            try:
                return (float(p["x"]), float(p["y"]), float(p["z"]))
            except (KeyError, TypeError, ValueError):
                return None
        if isinstance(p, (list, tuple)) and len(p) >= 3:
            try:
                return (float(p[0]), float(p[1]), float(p[2]))
            except (TypeError, ValueError):
                return None
        return None

    e, t = _xyz(eye), _xyz(target)
    if not e or not t:
        return ""
    horiz = math.hypot(e[0] - t[0], e[2] - t[2])
    pitch = pitch_deg(e[1], t[1], horiz)
    pitch_text = "水平" if abs(pitch) < 1.0 else (f"仰{pitch:.0f}°" if pitch > 0 else f"俯{abs(pitch):.0f}°")
    return (
        f"在注视点{describe_point((e[0], e[2]), (t[0], t[2]), horiz)}、"
        f"{pitch_text}、eye高{e[1]:.1f}m"
    )


__all__ = [
    "COMPASS_PROMPT_NOTE",
    "azimuth_deg",
    "compass_name",
    "describe_camera",
    "describe_point",
    "pitch_deg",
]
