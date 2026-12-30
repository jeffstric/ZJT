# -*- coding: utf-8 -*-
"""GLB 场景双锚点生成（以世界元数据为准，2026-12-19）。

绑定 GLB 的场景只认 ``location.anchor_json``（spatial_3d_preview_design.md
§30 / §30.7.26）：此前没有 anchor_json 的场景靠迁移期回退到退役的体块世界
setAnchor，而体块世界与 GLB 是两套世界（真机大堂：体块世界公案在 +Z、GLB
在 -Z，差 180°），拿它当朝向基准会把机位偏角整圈算反。§30.7.26 起不再
回退，这类场景就没有朝向基准。本模块补上生成通道，口径沿用 §2.4「锚点由
系统写」：

- ``default``（0° 场景照片机位）：VL 看场景照片 + GLB 世界元数据布局清单
  （``location.spatial_json``：房间尺寸 + 家具世界坐标）推导，落到 GLB 坐标；
- ``opposite``（180° 对面机位）：复用 ``derive_opposite_anchor`` 的几何推导
  （沿 default 视线推进到内缩包围盒边缘 / 第一面挡视线的物体前，回看
  default）。

与体块世界的照片机位推导（photo_camera_solver）的区别只在提示词口径：
体块世界约定「照片机位在 -Z 侧朝 +Z 看」，GLB 场景没有这个预设，布局清单
改用罗盘俯视坐标（北=-Z 在上、东=+X 在右，与 compass.py 世界元数据约定、
系统俯视鸟瞰同手性），由 VL 按照片里的主体自行判断拍摄方向。

生成一次即锁定（§30.7.22「锚点 = 生成后锁定的机位」）：anchor_json 只在为
空时写入，已有任一侧锚点永不覆盖。也正因为锁定，落库前宁缺勿错——站位落进
挡视线的物体里、布局里一件家具都没有，都不生成（留给下次触发）。触发点见
``ensure_location_glb_anchors`` 调用方：**保存场景**（唯一的自动触发点——
2026-12-19 用户定稿「摆完再首次保存」，保存时机由用户掌握，读取场景 3D 空间
不触发）、显式生成接口、对面图 ensure 前置。任何失败 fail-open：不抛、不阻断
调用方，按 ``GLB_ANCHOR_ENSURE_RETRY_SECONDS`` 退避后再试（保存会清退避）。
DB 与 VL 都是同步/耗时调用，统一 ``asyncio.to_thread`` + ``wait_for`` 包装，
不进事件循环。
"""
import asyncio
import logging
import math
import re
import time
from typing import Any, Dict, Optional, Set, Tuple

from config.constant import GLB_ANCHOR_ENSURE_RETRY_SECONDS
from config.three_scene_constants import ThreeSceneEntranceConstants
from model.location import LocationModel
from services.storyboard_spatial.env_glbs import env_glb_of, normalize_spatial_meta
from services.storyboard_spatial.location_anchors import has_any_anchor, parse_anchor_json
from services.storyboard_spatial.photo_camera_solver import (
    parse_camera_json,
    sanitize_photo_camera,
    solve_camera_with_prompts,
)
from services.storyboard_spatial.scene_plate_angle_service import (
    sync_reference_yaw_to_default_anchor,
)
from services.storyboard_spatial.three_code import derive_opposite_anchor

logger = logging.getLogger(__name__)

# 判「贴墙」的阈值（米）：物体中心距房间对应边不超过它，布局清单里标「贴×墙」
_NEAR_WALL = 0.6
# 架空物（牌匾 / 高窗）离地超过它才在布局清单里标离地高度
_RAISED_MIN = 1.0
# 锚点视场角（与编辑器 ANCHOR_FOV / derive_opposite_anchor 同口径）
_ANCHOR_FOV = 45.0
# 与 derive_opposite_anchor 的「墙高阈值」同口径：高过它的物体才可能挡机位
_WALL_HEIGHT_MIN = float(ThreeSceneEntranceConstants.WALL_HEIGHT_MIN)
# 竖直范围判「挡眼高」的容差（米）
_EYE_COVER_EPS = 0.05

_GLB_SYSTEM_PROMPT = (
    "你是影视空间定位师。给你一处内景的实景照片，以及该空间 3D 场景的布局清单。"
    "布局清单采用罗盘俯视坐标：北=-Z 在俯视图上方，南=+Z 在下方，"
    "东=+X 在右，西=-X 在左；地面 y=0，单位米。"
    "照片的拍摄方向没有预设——必须根据照片里物体在布局清单中的位置来推断。"
    "\n判断要点：\n"
    "1. 先认出照片深处（画面中央偏远处）最主要的主体（正对的桌子、床、柜台、"
    "牌匾、窗墙等），在布局清单里找到它：target 落在它的位置，高度 y 取 1.0~1.6。\n"
    "2. 拍摄者站在该主体的对侧、朝它看：eye 在 target 的对面方向上后退 2~6 米，"
    "靠墙时离身后的墙 0.3~1 米；eye 高度 y 取 1.4~1.8。"
    "eye 不得落在布局清单里高 ≥ 1.2 米的物体（柜、柱、门等）的占地范围内。\n"
    "3. 照片里的主体若明显偏向房间一侧，eye 可沿同侧横向偏移；"
    "左右一律按罗盘俯视坐标判断，不要套用别的左右规则。\n"
    "4. eye 与 target 都必须落在房间地面范围内。"
    "\n只输出 JSON（禁止 markdown 代码块与任何解释）"
    '{"eye": {"x": 数字, "y": 数字, "z": 数字}, '
    '"target": {"x": 数字, "y": 数字, "z": 数字}}。'
)

_GLB_USER_TEXT_TMPL = (
    "布局清单（罗盘俯视坐标：北=-Z 在上、南=+Z 在下、东=+X 在右、西=-X 在左，"
    "单位米）：\n{brief}\n"
    "请结合这张照片，推断拍摄机位的 eye 与 target，只输出 JSON。"
)


# ============ 纯函数：世界元数据 → 布局清单 / 等价体块代码 ============


def _stage_name(raw: Any) -> str:
    """物体名 → makeStage 字符串实参：去掉会破坏参数解析的字符。"""
    text = re.sub(r"[\r\n'\\\(\){},]", "", str(raw or "")).strip()
    return text or "物件"


def _rotated_extents(size_x: float, size_z: float, rotation_y: float) -> Tuple[float, float]:
    """绕 Y 轴旋转后的轴对齐占地（东西向宽、南北向深）。"""
    cos_v, sin_v = abs(math.cos(rotation_y)), abs(math.sin(rotation_y))
    return size_x * cos_v + size_z * sin_v, size_x * sin_v + size_z * cos_v


def _footprint(item: Dict[str, Any]) -> Tuple[float, float, float, float, float, float]:
    """物体 → (x, z, 东西向宽, 南北向深, 底面离地, 高度)。"""
    x, y, z = item["position"]
    size_x, size_y, size_z = (abs(float(value)) for value in item["size"])
    width, depth = _rotated_extents(size_x, size_z, float(item.get("rotation_y") or 0.0))
    return float(x), float(z), width, depth, float(y) - size_y / 2.0, size_y


def _is_occluder(item: Dict[str, Any], eye_y: float) -> bool:
    """物体的竖直范围是否覆盖眼高且高过墙高阈值——只有这种物体挡机位。

    derive_opposite_anchor 沿视线遇「第一面高体块」即停，该规则为体块世界的
    墙段设计、只看 h≥阈值不看竖直范围；GLB 家具里顶面低于眼高的矮柜、桌床
    不挡视线，不能把 180° 机位拦在半路。
    """
    *_ignore, bottom, height = _footprint(item)
    return (
        height >= _WALL_HEIGHT_MIN
        and bottom - _EYE_COVER_EPS <= eye_y <= bottom + height + _EYE_COVER_EPS
    )


def _room_floor_code(room: Dict[str, Any]) -> str:
    return (
        f"makeStage('地面', {float(room['width']):.3f}, {float(room['depth']):.3f}, "
        "0, 0, {h: 0.05});"
    )


def _world_code(spatial_meta: Any, eye_y: Optional[float]) -> str:
    meta = normalize_spatial_meta(spatial_meta)
    room = meta.get("room")
    if not room:
        return ""
    lines = [_room_floor_code(room)]
    for item in meta.get("objects") or []:
        x, z, width, depth, bottom, height = _footprint(item)
        if eye_y is not None and not _is_occluder(item, eye_y):
            height = 0.05  # 不挡眼高：压成矮块，对面推导不再把它当墙
        lines.append(
            f"makeStage('{_stage_name(item['name'])}', {width:.3f}, {depth:.3f}, "
            f"{x:.3f}, {z:.3f}, {{h: {height:.3f}, y: {bottom:.3f}}});"
        )
    return "\n".join(lines)


def spatial_meta_to_world_code(spatial_meta: Any) -> str:
    """spatial_json → 等价的体块世界代码（纯函数，供 three_code 几何工具复用）。

    地面一块（房间宽×深，h=0.05）+ 每件家具一个轴对齐体块（占地取旋转后的
    轴对齐范围，y 为体块底面离地高度）。无房间尺寸返回 ""。
    """
    return _world_code(spatial_meta, None)


def occluder_world_code(spatial_meta: Any, eye_y: float) -> str:
    """遮挡码：只保留竖直范围覆盖 eye_y 的高物体原高度，其余压成矮块。

    专供 derive_opposite_anchor 推 180° 机位：推进途中只在真正挡视线的物体
    （挂钟墙、门、柱、到顶的柜）前停下。
    """
    return _world_code(spatial_meta, float(eye_y))


def eye_inside_occluder(camera: Any, spatial_meta: Any) -> bool:
    """机位 eye 是否落在挡眼高的物体占地内（VL 把站位放进了柜/柱里）。"""
    eye = (camera or {}).get("eye") if isinstance(camera, dict) else None
    if not isinstance(eye, dict):
        return False
    try:
        ex, eye_y, ez = float(eye["x"]), float(eye["y"]), float(eye["z"])
    except (KeyError, TypeError, ValueError):
        return False
    for item in normalize_spatial_meta(spatial_meta).get("objects") or []:
        x, z, width, depth, _bottom, _height = _footprint(item)
        if (
            _is_occluder(item, eye_y)
            and abs(ex - x) <= width / 2.0 + _EYE_COVER_EPS
            and abs(ez - z) <= depth / 2.0 + _EYE_COVER_EPS
        ):
            return True
    return False


def _compass_note(x: float, z: float, room: Dict[str, Any]) -> str:
    """物体在房间里的罗盘方位注记：贴墙写「贴×墙」，否则写三分区（如「房间西北部」）。"""
    half_w, half_d = float(room["width"]) / 2.0, float(room["depth"]) / 2.0
    # 北=-Z（z 最小）、南=+Z（z 最大）、东=+X（x 最大）、西=-X（x 最小）
    near = []
    if z + half_d <= _NEAR_WALL:
        near.append("北")
    if half_d - z <= _NEAR_WALL:
        near.append("南")
    if x + half_w <= _NEAR_WALL:
        near.append("西")
    if half_w - x <= _NEAR_WALL:
        near.append("东")
    if near:
        return "贴" + "、".join(near) + "墙"
    lat = "北" if z < -half_d / 3.0 else ("南" if z > half_d / 3.0 else "")
    lon = "西" if x < -half_w / 3.0 else ("东" if x > half_w / 3.0 else "")
    if not lat and not lon:
        return "房间正中"
    return "房间" + lat + lon + "部"


def build_glb_layout_brief(spatial_meta: Any) -> str:
    """spatial_json → VL 可读的布局清单（纯函数，pytest 覆盖）。

    坐标系按罗盘俯视（北=-Z 在上、东=+X 在右，真实俯视手性）；房间单列
    尺寸与四面墙的坐标；家具逐行列位置、占地、高度与罗盘方位注记。
    无房间尺寸返回空串（调用方按缺世界元数据跳过）。
    """
    meta = normalize_spatial_meta(spatial_meta)
    room = meta.get("room")
    if not room:
        return ""
    half_w, half_d = float(room["width"]) / 2.0, float(room["depth"]) / 2.0
    lines = [
        "坐标系（罗盘俯视，真实俯视手性）：北=-Z 在俯视图上方，南=+Z 在下方，"
        "东=+X 在右方，西=-X 在左方；地面 y=0，单位米。",
        f"房间：东西宽 {float(room['width']):.1f} 米，南北深 {float(room['depth']):.1f} 米，"
        f"高 {float(room['height']):.1f} 米；地面范围 x∈[{-half_w:.1f}, {half_w:.1f}]、"
        f"z∈[{-half_d:.1f}, {half_d:.1f}]"
        f"（z={-half_d:.1f} 是北墙，z={half_d:.1f} 是南墙，"
        f"x={-half_w:.1f} 是西墙，x={half_w:.1f} 是东墙）。",
        "物体（名称 位置(x,z) 东西向宽×南北向深 高度[，离地高度] 方位）：",
    ]
    for item in meta.get("objects") or []:
        x, z, width, depth, bottom, height = _footprint(item)
        raised = f"，离地 {bottom:.1f} 米" if bottom >= _RAISED_MIN else ""
        lines.append(
            f"- {_stage_name(item['name'])} ({x:.1f},{z:.1f}) "
            f"{width:.1f}×{depth:.1f} 高 {height:.1f}{raised}（{_compass_note(x, z, room)}）"
        )
    return "\n".join(lines)


def derive_glb_anchors(
    default_camera: Optional[Dict[str, Any]],
    spatial_meta: Any,
) -> Optional[Dict[str, Any]]:
    """已钳制的 default 机位 + 世界元数据 → 双锚点（同 anchor_json 结构）。

    opposite 复用 derive_opposite_anchor（房间内缩包围盒 + 挡视线物体让位，
    眼高取 default 的 eye 高度）；推导不出时 opposite 为 None（下游
    fail-open）。站位落进挡眼高的物体里、或 default 不可用，返回 None。
    """
    eye = (default_camera or {}).get("eye")
    target = (default_camera or {}).get("target")
    if not isinstance(eye, dict) or not isinstance(target, dict):
        return None
    if eye_inside_occluder({"eye": eye}, spatial_meta):
        return None
    world_code = occluder_world_code(spatial_meta, float(eye.get("y") or 1.6))
    if not world_code:
        return None
    default_anchor = {"eye": dict(eye), "target": dict(target), "fov": _ANCHOR_FOV}
    return {
        "default": default_anchor,
        "opposite": derive_opposite_anchor(world_code, default_anchor),
    }


# ============ VL 推导 + 落库 ============


async def solve_glb_photo_camera(
    image_url: Any,
    spatial_meta: Any,
    *,
    auth_token: Optional[str] = None,
) -> Optional[Dict[str, Dict[str, float]]]:
    """场景照片 + GLB 世界元数据 → VL 推导照片机位 {'eye','target'}；失败返回 None。

    VL 原文经 parse_camera_json 容错解析，再按房间包围盒几何钳制
    （sanitize_photo_camera：站位钳进内缩房间、高度钳制、视线距离下限）；
    站位落进挡眼高的物体里视为不可用。无房间尺寸 / 无照片 / VL 失败 /
    返回非法一律 None（fail-open）。

    取图**不带 user_id**：场景照片在共享目录 ``/upload/location/pic``，VL 链的
    取图函数一旦收到 user_id 就把可读范围限定到该用户的 workflow 目录，会报
    「非法的图片路径」（2026-12-19 真机茶寮：相对路径照片全部失败，只有绝对
    URL 的大堂靠远程下载兜底碰巧通过）。体块世界链路同样传 None。计费归因
    走 auth_token，不依赖 user_id。
    """
    photo = str(image_url or "").strip()
    brief = build_glb_layout_brief(spatial_meta)
    if not photo or not brief:
        return None
    meta = normalize_spatial_meta(spatial_meta)
    content = await solve_camera_with_prompts(
        photo,
        system_prompt=_GLB_SYSTEM_PROMPT,
        user_text=_GLB_USER_TEXT_TMPL.format(brief=brief),
        auth_token=auth_token,
    )
    if not content:
        return None
    camera = sanitize_photo_camera(
        parse_camera_json(content), _room_floor_code(meta["room"]))
    if camera is None:
        logger.warning("[glb-anchor] VL 返回不可用机位: %s", str(content)[:160])
        return None
    if eye_inside_occluder(camera, meta):
        logger.warning("[glb-anchor] 站位落在挡视线物体内，按不可用处理: %s", camera)
        return None
    return camera


async def generate_glb_anchors(
    location: Any,
    *,
    auth_token: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """location 行 → 双锚点（不落库）。缺照片 / 世界元数据或 VL 失败返回 None。"""
    photo = str(getattr(location, "reference_image", None) or "").strip()
    if not photo:
        return None
    spatial_meta = getattr(location, "spatial_json", None)
    camera = await solve_glb_photo_camera(photo, spatial_meta, auth_token=auth_token)
    return derive_glb_anchors(camera, spatial_meta)


async def ensure_location_glb_anchors(
    location_id: int,
    *,
    user_id: Optional[int] = None,
    auth_token: Optional[str] = None,
    _claimed: bool = False,
) -> Dict[str, Any]:
    """场景缺锚点则按世界元数据生成并锁定；已有锚点原样返回。

    只处理「绑定 GLB 且没有任何一侧锚点」的场景。返回 ``status``：
    - ``ready``：已有锚点（锚点生成后锁定，永不重算/覆盖）；
    - ``generated``：本次推导成功并落库，同时把朝向基准 reference_yaw 对齐
      到新 default 锚点（sync_reference_yaw_to_default_anchor，同一规则）；
    - ``skipped``：不满足条件（未绑定 GLB / 场景不存在 / 缺照片 / 缺世界
      元数据 / 布局里没有家具 / 正在生成 / 失败退避期内），附 ``reason``；
    - ``failed``：VL 不可用或返回不可用机位，记退避时间。
    进程内同一场景单飞（_INFLIGHT）；落库前重读确认仍无锚点（并发下只锁一次）。
    ``_claimed`` 由 schedule_location_glb_anchors 传入：排程方已同步占了单飞
    位，这里不再判 inflight、也不再释放（由排程方的包装 finally 释放）。
    ``user_id`` 只作调用方统一传参用，不参与推导（取图不带它，见
    solve_glb_photo_camera）。
    """
    location_id = int(location_id)
    owns_slot = not _claimed
    location = await asyncio.to_thread(LocationModel.get_by_id, location_id)
    if not location:
        return {"status": "skipped", "reason": "location_not_found", "anchors": None}
    if not env_glb_of(location):
        return {"status": "skipped", "reason": "not_glb_bound", "anchors": None}
    if has_any_anchor(getattr(location, "anchor_json", None)):
        return {
            "status": "ready",
            "anchors": parse_anchor_json(getattr(location, "anchor_json", None)),
        }
    if owns_slot and location_id in _INFLIGHT:
        return {"status": "skipped", "reason": "inflight", "anchors": None}
    failed_at = _FAILED_AT.get(location_id)
    if failed_at is not None and time.monotonic() - failed_at < GLB_ANCHOR_ENSURE_RETRY_SECONDS:
        return {"status": "skipped", "reason": "retry_backoff", "anchors": None}
    if not str(getattr(location, "reference_image", None) or "").strip():
        return {"status": "skipped", "reason": "missing_photo", "anchors": None}
    spatial_meta = getattr(location, "spatial_json", None)
    if not build_glb_layout_brief(spatial_meta):
        return {"status": "skipped", "reason": "missing_world_metadata", "anchors": None}
    if not normalize_spatial_meta(spatial_meta).get("objects"):
        # 空房间没有可对的照片主体：锁一个瞎猜的机位不如不生成，留待摆完家具再触发
        return {"status": "skipped", "reason": "empty_layout", "anchors": None}

    _INFLIGHT.add(location_id)
    try:
        anchors = await generate_glb_anchors(location, auth_token=auth_token)
        if not anchors or not anchors.get("default"):
            _FAILED_AT[location_id] = time.monotonic()
            logger.warning("[glb-anchor] location=%s 锚点推导失败（退避后再试）", location_id)
            return {"status": "failed", "reason": "vl_unavailable", "anchors": None}
        # 落库前重读：并发触发（保存 + 读取同时到）时只让先到的一次写入
        latest = await asyncio.to_thread(LocationModel.get_by_id, location_id)
        if latest is not None and has_any_anchor(getattr(latest, "anchor_json", None)):
            return {
                "status": "ready",
                "anchors": parse_anchor_json(getattr(latest, "anchor_json", None)),
            }
        payload = {
            name: (dict(anchor) if anchor else None)
            for name, anchor in anchors.items()
        }
        await asyncio.to_thread(LocationModel.update, location_id, anchor_json=payload)
        latest = await asyncio.to_thread(LocationModel.get_by_id, location_id)
        if latest is not None:
            # 朝向基准对齐新 default 锚点（罗盘方位角；与对面图 ensure 同一规则）
            await asyncio.to_thread(sync_reference_yaw_to_default_anchor, latest)
        logger.info("[glb-anchor] location=%s 双锚点已生成并锁定", location_id)
        return {"status": "generated", "anchors": anchors}
    except Exception as exc:
        _FAILED_AT[location_id] = time.monotonic()
        logger.warning("[glb-anchor] location=%s 锚点生成异常（退避后再试）: %s", location_id, exc)
        return {"status": "failed", "reason": "error", "error": str(exc), "anchors": None}
    finally:
        if owns_slot:
            _INFLIGHT.discard(location_id)


async def _ensure_claimed(location_id: int, **kwargs: Any) -> Dict[str, Any]:
    """后台任务主体：单飞位由排程方同步占好，这里只负责跑完释放、吞掉异常。"""
    try:
        return await ensure_location_glb_anchors(location_id, _claimed=True, **kwargs)
    except Exception as exc:
        _FAILED_AT[location_id] = time.monotonic()
        logger.warning("[glb-anchor] location=%s 后台补锚点异常（退避后再试）: %s", location_id, exc)
        return {"status": "failed", "reason": "error", "anchors": None}
    finally:
        _INFLIGHT.discard(location_id)


def is_glb_anchor_generation_inflight(location_id: Any) -> bool:
    """该场景是否正在后台补锚点（进程内单飞表；读取接口据此回报 pending）。"""
    try:
        return int(location_id) in _INFLIGHT
    except (TypeError, ValueError):
        return False


def reset_glb_anchor_backoff(location_id: Any) -> None:
    """清掉某场景的失败退避：场景保存后调用（输入可能已变，应立刻重试）。"""
    try:
        location_id = int(location_id)
    except (TypeError, ValueError):
        return
    _FAILED_AT.pop(location_id, None)


def schedule_location_glb_anchors(
    location_id: Any,
    *,
    user_id: Optional[int] = None,
    auth_token: Optional[str] = None,
) -> bool:
    """事件循环线程内调用：后台补锚点（fire-and-forget），返回是否「生成中」。

    True：已排程，或同场景已有生成任务在跑（对调用方等同 pending）；False：
    不满足排程条件（id 非法 / 失败退避期内 / 不在事件循环线程）。其余条件
    （是否绑定 GLB、是否已有锚点、缺照片等）都在任务里判，排程方零 DB、
    零阻塞。单飞位在排程时同步占好：同场景并发的触发不会再排一个任务白打
    一次 VL。任务持有强引用直到结束，避免被垃圾回收中断。``user_id`` 只作
    调用方统一传参用，不参与推导。
    """
    try:
        location_id = int(location_id)
    except (TypeError, ValueError):
        return False
    if location_id <= 0:
        return False
    if location_id in _INFLIGHT:
        return True
    failed_at = _FAILED_AT.get(location_id)
    if failed_at is not None and time.monotonic() - failed_at < GLB_ANCHOR_ENSURE_RETRY_SECONDS:
        return False
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False
    _INFLIGHT.add(location_id)
    task = loop.create_task(
        _ensure_claimed(location_id, user_id=user_id, auth_token=auth_token))
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return True


# 进程内单飞与失败退避（多进程部署下各进程各一份：最坏是多推导一次，
# 落库前的重读保证只锁一次）
_INFLIGHT: Set[int] = set()
# VL 失败后的退避起点（场景保存会清掉它立刻重试）
_FAILED_AT: Dict[int, float] = {}
_BACKGROUND_TASKS: Set[asyncio.Task] = set()
