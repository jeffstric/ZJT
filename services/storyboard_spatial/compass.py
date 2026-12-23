# -*- coding: utf-8 -*-
"""故事板 3D 空间罗盘方位换算公共层（纯几何，无 IO）。

**罗盘约定（全链路唯一真源，2026-12-18 起以 3D 场景世界元数据为准）**：
- 北 = -Z、东 = +X、南 = +Z、西 = -X（web 编辑器 GLB 墙节点名
  墙_北/墙_东 的实测几何方位：墙_北 在 -Z 侧、墙_东 在 +X 侧）；
- 方位角 azimuth：0~360°，0=北、90=东、180=南、270=西；
- 角色 facing（three.js rotation.y）：0=脸朝 +Z（南）、90=脸朝 +X（东）、
  180=北、270=西；facing → 罗盘词用 facing_compass_name（180-f）。
- 场景自带朝向元数据时（GLB 墙名解析的北/东世界向量，前端随对话请求
  传入）以元数据为准，默认约定只是其缺省回退。
- 机位朝向角同口径（2026-12-19 起）：对面图/锚点链路的 camera_yaw_deg、
  three_code._yaw_deg 与库内 location.reference_yaw 一律用本模块的
  azimuth_deg（历史为 atan2(dx, dz)：0=+Z、逆时针，存量值已由 alembic
  no_191 换算）。全链路只有这一套角度口径，改口径只改这里。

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
    "罗盘约定（与 3D 场景世界元数据一致）：北=-Z、东=+X、南=+Z、西=-X；"
    "方位角 0~360°（0=北、90=东、180=南、270=西）。角色 facing（three.js "
    "rotation.y）：0=脸朝 +Z 即南、90=东、180=北、270=西。导演说东西南北时"
    "按此直接换算，不必猜测坐标轴含义；给了场景朝向元数据时以元数据为准。"
)


def azimuth_deg(point_xz: Sequence[float], anchor_xz: Sequence[float]) -> float:
    """point 相对 anchor 的罗盘方位角（度，0~360，0=北/-Z、90=东/+X）。"""
    dx = float(point_xz[0]) - float(anchor_xz[0])
    dz = float(point_xz[1]) - float(anchor_xz[1])
    return math.degrees(math.atan2(dx, -dz)) % 360.0


def facing_compass_name(facing: Any) -> str:
    """角色 facing（rotation.y 度）→ 罗盘方位词（0=+Z=南、90=东、180=北）。"""
    try:
        value = float(facing)
    except (TypeError, ValueError):
        return ""
    return compass_name((180.0 - value) % 360.0)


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


# ---------------- 场景朝向元数据（3D 场景世界元数据） ----------------
#
# 2026-12-18 起「调整人偶位置」的东南西北以 3D 场景自己的朝向元数据为准：
# 前端从加载的 GLB 环境墙节点名（墙_北/墙_南/墙_东/墙_西）解析出北/东世界
# 单位向量，随对话请求传入。元数据缺失（默认图方块世界等）时回退
# DEFAULT_*（北=-Z、东=+X，与场景元数据同口径）。

DEFAULT_NORTH_XZ = (0.0, -1.0)
DEFAULT_EAST_XZ = (1.0, 0.0)

# 8 罗盘词 → (北方向分量, 东方向分量)
_COMPASS_NE_COMPONENTS = {
    "北": (1, 0), "东北": (1, 1), "东": (0, 1), "东南": (-1, 1),
    "南": (-1, 0), "西南": (-1, -1), "西": (0, -1), "西北": (1, -1),
}


def normalize_world_compass(raw: Any) -> Optional[tuple]:
    """前端世界元数据朝向 → ((北x, 北z), (东x, 东z)) 单位向量；缺省/脏返回 None。"""
    if not isinstance(raw, dict):
        return None

    def _unit(key: str) -> Optional[tuple]:
        vec = raw.get(key)
        if not (isinstance(vec, (list, tuple)) and len(vec) >= 2):
            return None
        try:
            x, z = float(vec[0]), float(vec[1])
        except (TypeError, ValueError):
            return None
        norm = math.hypot(x, z)
        if norm < 1e-6:
            return None
        return (x / norm, z / norm)

    north, east = _unit("north"), _unit("east")
    if north is None or east is None:
        return None
    return north, east


def compass_unit(word: Any, north=DEFAULT_NORTH_XZ, east=DEFAULT_EAST_XZ) -> Optional[tuple]:
    """8 罗盘词 → 世界坐标单位向量（north/east 为场景朝向元数据的世界单位向量）。"""
    comp = _COMPASS_NE_COMPONENTS.get(str(word or "").strip())
    if comp is None:
        return None
    nc, ec = comp
    x = north[0] * nc + east[0] * ec
    z = north[1] * nc + east[1] * ec
    norm = math.hypot(x, z)
    if norm < 1e-6:
        return None
    return (x / norm, z / norm)


def screen_basis(eye: Any, target: Any) -> Optional[tuple]:
    """当前机位地面投影：((画面右 x,z), (画面前/入屏 x,z)) 单位向量。

    画面右 = 视线水平投影 × up（即 (-dz, dx)），画面前 = 视线水平方向；
    画面左/朝相机 = 二者取反。解析不出或视线退化返回 None。
    """
    def _xz(p: Any) -> Optional[tuple]:
        if isinstance(p, dict):
            try:
                return (float(p["x"]), float(p["z"]))
            except (KeyError, TypeError, ValueError):
                return None
        if isinstance(p, (list, tuple)) and len(p) >= 3:
            try:
                return (float(p[0]), float(p[2]))
            except (TypeError, ValueError):
                return None
        return None

    e, t = _xz(eye), _xz(target)
    if e is None or t is None:
        return None
    dx, dz = t[0] - e[0], t[1] - e[1]
    norm = math.hypot(dx, dz)
    if norm < 1e-6:
        return None
    dx, dz = dx / norm, dz / norm
    return (-dz, dx), (dx, dz)


__all__ = [
    "COMPASS_PROMPT_NOTE",
    "DEFAULT_EAST_XZ",
    "DEFAULT_NORTH_XZ",
    "azimuth_deg",
    "compass_name",
    "compass_unit",
    "facing_compass_name",
    "describe_camera",
    "describe_point",
    "normalize_world_compass",
    "pitch_deg",
    "screen_basis",
]
