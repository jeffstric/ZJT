# -*- coding: utf-8 -*-
"""场景照片机位推导（photo camera solver，§2.4 default 锚点生成口径升级）。

布景世界上提（decompose 空则上提）时，default 锚点旧口径取「段首镜
setCamera」——实现假设是拆分 LLM 给首镜写机位时会参照场景照片，但 LLM 的
首镜机位是叙事机位，与照片视角无关（真机故事板15：照片从门口看向窗户，
首镜机位却从右后角拍门口，0° 锚点正好反向约 180°）。2026-11-20 用户拍板：
default 锚点改为**多模态模型看照片推导**——照片 + 程序化布局清单 → VL
输出 JSON 机位 → 几何校验钳制（站位钳进边缘带内缩包围盒、视线距离下限）。
VL 失败/返回非法一律 fail-open 回退首镜机位（旧口径），绝不阻断拆分。

执行模型：``solve_photo_camera_sync`` 用 asyncio.run 包装异步 VL 链，只在
to_thread 的 worker 线程中调用（decompose 分解链的执行约定，该线程无事件
循环）；在事件循环线程直接调用会 RuntimeError，调用方按 None 回退处理。
"""
import asyncio
import json
import logging
import math
import re
from typing import Any, Dict, Optional

from config.constant import (
    IMAGE_DESCRIBE_PREFERRED_MODEL,
    IMAGE_DESCRIBE_PREFERRED_VENDOR,
    PHOTO_CAMERA_FETCH_TIMEOUT,
    PHOTO_CAMERA_LLM_TIMEOUT,
    PHOTO_CAMERA_TOTAL_TIMEOUT,
)
from services.vl_gateway import call_vl, image_url_to_base64, pick_vl_model
from .scene_plate_prompt import (
    _split_ground,
    replay_plate_state,
)
from services.storyboard_spatial.three_code import (
    _clamp_to_bounds,
    _shrink_bounds,
    normalize_three_scene_code,
    world_bounds,
)

logger = logging.getLogger(__name__)

# 锚点边缘带内缩（与 derive_opposite_anchor 同参，§2.4 摆放约束）
_ANCHOR_INSET = 0.5
# eye / target 的高度钳制范围（站位眼高、落点视高，米）
_EYE_HEIGHT_RANGE = (1.2, 2.2)
_TARGET_HEIGHT_RANGE = (0.4, 2.0)
# 视线水平距离下限：低于此值视为无效机位（贴脸看脚尖，VL 幻觉）
_MIN_SIGHT_DISTANCE = 1.0

_SYSTEM_PROMPT = (
    "你是影视空间定位师。给你一处内景的实景照片，以及该空间的 3D 布局清单。"
    "布局清单使用俯视坐标：+X=俯视图右（东），-X=俯视图左（西），"
    "-Z=近端（南），+Z=远端（北）。"
    "默认照片机位在 -Z 侧朝 +Z 看，因此：默认照片左侧 = +X，默认照片右侧 = -X；"
    "照片近处 = -Z，照片深处 = +Z。"
    "俯视图的左右与默认照片的左右相反，请按坐标轴而不是「照片看起来的左」来填 eye/target。"
    "\n判断要点：\n"
    "1. 照片中越大的物体离相机越近；被门框/柜体边缘裁切的物体在相机近处。\n"
    "2. 照片左侧的物体在世界 +X；照片右侧的物体在世界 -X；相机朝向 = 从 -Z 指向 +Z 的深处主体。\n"
    "3. 布局清单里两段同轴墙段（如近端墙左、近端墙右）之间的缺口通常是门洞，"
    "拍摄者常站在门洞附近向屋内拍摄。\n"
    "4. 坐标必须在地面范围内；eye 靠墙时距墙 0.3~1 米。\n"
    "只输出 JSON（禁止 markdown 代码块与任何解释）"
    '{"eye": {"x": 数字, "y": 数字, "z": 数字}, '
    '"target": {"x": 数字, "y": 数字, "z": 数字}}，'
    "eye 是拍摄者眼睛位置（y 取 1.4~1.8），target 是画面中心主体方向的落点"
    "（y 取 1.0~1.6）。"
)

_USER_TEXT_TMPL = (
    "布局清单（俯视坐标：+X=图右(东)，-X=图左(西)，-Z=近端(南)，+Z=远端(北)，"
    "单位米。默认照片：左=+X，右=-X，近=-Z，远=+Z）：\n{brief}\n"
    "请结合这张照片，推断拍摄机位的 eye 与 target，只输出 JSON。"
)


def _stage_side_note(x: float, z: float, bounds: Dict[str, float]) -> str:
    """体块的靠墙方位注记（同时标俯视与默认照片方向）。"""
    notes = []
    if x - bounds["min_x"] <= 0.6:
        notes.append("靠X-侧墙（俯视左，默认照片右）")
    if bounds["max_x"] - x <= 0.6:
        notes.append("靠X+侧墙（俯视右，默认照片左）")
    if bounds["max_z"] - z <= 0.6:
        notes.append("靠Z+远端墙")
    if z - bounds["min_z"] <= 0.6:
        notes.append("靠Z-近端墙")
    return f"（{'、'.join(notes)}）" if notes else ""


def _stage_is_wall(width: float, depth: float, height: float) -> bool:
    """薄而高的体块视为墙段（同轴两段之间的缺口=门洞，交给 VL 判断）。"""
    return min(abs(width), abs(depth)) <= 0.25 and float(height) >= 2.0


def _stage_is_high_window(height: float, y: Optional[float]) -> bool:
    """矮体块且架在高处视为窗（LLM 契约里窗是小薄片，y 是离地高度）。"""
    return float(height) <= 1.2 and (y is not None and y >= 1.2)


def build_layout_brief(world_code: Any) -> str:
    """把布景世界代码程序化转成 VL 可读的布局清单（纯函数，pytest 覆盖）。

    坐标系同时标注俯视方向与默认照片方向；地面单列尺寸；墙段/高窗/
    固定物逐行列中心坐标与尺寸并标注靠墙方位；道具列落点。手持道具跳过。
    无有效体块返回空串（调用方回退首镜机位）。
    """
    text = normalize_three_scene_code(world_code)
    if not text:
        return ""
    stages, props = replay_plate_state([text])
    if not stages:
        return ""
    bounds = world_bounds(text)
    if not bounds:
        return ""
    ground, others = _split_ground(stages)
    lines = [
        "坐标系：俯视图 +X=图右(东)，-X=图左(西)，-Z=近端(南)，+Z=远端(北)。"
        "默认照片机位在 -Z 朝 +Z：照片左=+X，照片右=-X。单位米。",
        f"地面范围：x∈[{bounds['min_x']:.1f}, {bounds['max_x']:.1f}]，"
        f"z∈[{bounds['min_z']:.1f}, {bounds['max_z']:.1f}]",
        "墙体与固定物（名称 中心(x,z) 宽×深 高度）：",
    ]
    for stage in others:
        name = str(stage.get("name") or "").strip()
        if not name:
            continue
        x = float(stage["x"])
        z = float(stage["z"])
        width = abs(float(stage["width"]))
        depth = abs(float(stage["depth"]))
        height = abs(float(stage["height"]))
        note = _stage_side_note(x, z, bounds)
        tag = ""
        if _stage_is_wall(width, depth, height):
            tag = "（墙段）"
        elif _stage_is_high_window(height, stage.get("y")):
            tag = f"（高窗，离地{float(stage.get('y') or 0):.1f}米）"
        lines.append(
            f"- {name}{tag} 中心({x:.1f}, {z:.1f}) {width:.1f}×{depth:.1f} "
            f"高{height:.1f}{note}"
        )
    prop_items = []
    for prop in props:
        if prop.get("held"):
            continue
        name = str(prop.get("name") or "").strip()
        if not name:
            continue
        prop_items.append(
            f"- {name} 位置({float(prop.get('x') or 0):.1f}, "
            f"{float(prop.get('z') or 0):.1f})"
        )
    if prop_items:
        lines.append("桌面/地面道具：")
        lines.extend(prop_items)
    return "\n".join(lines)


def parse_camera_json(text: Any) -> Optional[Dict[str, Dict[str, float]]]:
    """从 VL 回复中容错解析机位 JSON（纯函数，pytest 覆盖）。

    容忍 markdown 代码块包裹与前后噪声；eye/target 三坐标齐全且为有限数字
    才通过，否则返回 None。
    """
    content = str(text or "").strip()
    if not content:
        return None
    fenced = re.search(r"```(?:json)?\s*(.*?)```", content, re.DOTALL)
    if fenced:
        content = fenced.group(1).strip()
    braced = re.search(r"\{.*\}", content, re.DOTALL)
    if braced:
        content = braced.group(0)
    try:
        data = json.loads(content)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None

    def _vec3(value: Any) -> Optional[Dict[str, float]]:
        if not isinstance(value, dict):
            return None
        try:
            vec = {"x": float(value["x"]), "y": float(value["y"]), "z": float(value["z"])}
        except (KeyError, TypeError, ValueError):
            return None
        if any(math.isnan(v) or math.isinf(v) for v in vec.values()):
            return None
        return vec

    eye = _vec3(data.get("eye"))
    target = _vec3(data.get("target"))
    if not eye or not target:
        return None
    return {"eye": eye, "target": target}


def sanitize_photo_camera(
    camera: Optional[Dict[str, Dict[str, float]]],
    world_code: Any,
) -> Optional[Dict[str, Any]]:
    """几何校验与钳制（纯函数，pytest 覆盖）：VL 输出的坐标不可信。

    - eye 钳进边缘带内缩包围盒（§2.4 摆放约束，与 derive_opposite_anchor
      同参 0.5m）、高度钳 [1.2, 2.2]；
    - target 钳进包围盒、高度钳 [0.4, 2.0]；
    - eye→target 水平距离 < 1.0m 视为无效（贴脸幻觉），返回 None。
    """
    if not camera or not isinstance(camera.get("eye"), dict) or not isinstance(camera.get("target"), dict):
        return None
    bounds = world_bounds(world_code)
    if not bounds:
        return None
    inner = _shrink_bounds(bounds, _ANCHOR_INSET)
    eye = camera["eye"]
    target = camera["target"]
    ex, ez = _clamp_to_bounds(float(eye.get("x") or 0.0), float(eye.get("z") or 0.0), inner)
    ey = min(_EYE_HEIGHT_RANGE[1], max(_EYE_HEIGHT_RANGE[0], float(eye.get("y") or 1.6)))
    tx, tz = _clamp_to_bounds(float(target.get("x") or 0.0), float(target.get("z") or 0.0), bounds)
    ty = min(_TARGET_HEIGHT_RANGE[1], max(_TARGET_HEIGHT_RANGE[0], float(target.get("y") or 1.2)))
    if math.hypot(tx - ex, tz - ez) < _MIN_SIGHT_DISTANCE:
        return None
    return {
        "eye": {"x": ex, "y": ey, "z": ez},
        "target": {"x": tx, "y": ty, "z": tz},
    }


async def _solve_photo_camera(
    image_url: str,
    brief: str,
    *,
    user_id: Optional[int],
    auth_token: Optional[str],
    system_prompt: Optional[str] = None,
    user_text: Optional[str] = None,
) -> str:
    """异步 VL 链：挑模型 → 图片转 base64 → 识图返回原文。失败抛异常。

    system_prompt / user_text 缺省用体块世界口径的提示词；GLB 场景锚点生成
    （glb_anchor_service）传入自己的罗盘口径提示词复用同一条链。
    """
    picked = await asyncio.wait_for(
        pick_vl_model(IMAGE_DESCRIBE_PREFERRED_VENDOR, IMAGE_DESCRIBE_PREFERRED_MODEL),
        timeout=PHOTO_CAMERA_FETCH_TIMEOUT,
    )
    if not picked:
        raise RuntimeError("未配置可用的视觉模型")
    ok, data_url, err = await asyncio.wait_for(
        image_url_to_base64(
            str(image_url).strip(),
            compress_timeout=PHOTO_CAMERA_FETCH_TIMEOUT,
            allow_remote=True,
            remote_timeout=PHOTO_CAMERA_FETCH_TIMEOUT,
            user_id=user_id,
        ),
        timeout=PHOTO_CAMERA_FETCH_TIMEOUT + 5,
    )
    if not ok or not data_url:
        raise RuntimeError(f"照片读取失败: {err or '未知错误'}")
    ok, content, err = await asyncio.wait_for(
        call_vl(
            system_prompt or _SYSTEM_PROMPT,
            user_text or _USER_TEXT_TMPL.format(brief=brief),
            data_url,
            model=picked.get("name"),
            llm_timeout=PHOTO_CAMERA_LLM_TIMEOUT,
            vendor_id=picked.get("vendor_id"),
            model_id=picked.get("model_id"),
            auth_token=auth_token,
            temperature=0.2,
            max_tokens=220,
        ),
        timeout=PHOTO_CAMERA_LLM_TIMEOUT,
    )
    if not ok:
        raise RuntimeError(str(err or "视觉模型调用失败"))
    return str(content or "")


async def solve_camera_with_prompts(
    image_url: Any,
    *,
    system_prompt: str,
    user_text: str,
    user_id: Optional[int] = None,
    auth_token: Optional[str] = None,
) -> Optional[str]:
    """通用「照片 + 提示词 → VL 原文」入口（同一条 VL 链、同一组超时）。

    供其它锚点口径（GLB 场景，glb_anchor_service）复用：调用方自带提示词，
    自行解析与几何校验。照片地址为空、VL 失败、超时一律返回 None（fail-open）。
    """
    photo = str(image_url or "").strip()
    if not photo:
        return None
    try:
        content = await asyncio.wait_for(
            _solve_photo_camera(
                photo, "", user_id=user_id, auth_token=auth_token,
                system_prompt=system_prompt, user_text=user_text,
            ),
            timeout=PHOTO_CAMERA_TOTAL_TIMEOUT,
        )
    except Exception as exc:
        logger.warning("[photo-camera] VL 机位推导失败: %s", exc)
        return None
    return str(content or "")


async def solve_photo_camera(
    image_url: Any,
    world_code: Any,
    *,
    user_id: Optional[int] = None,
    auth_token: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """场景照片 → VL 推导照片机位 {'eye','target'}；任何失败返回 None（fail-open）。

    异步版：在事件循环线程直接 await（场景 3D 空间按默认图生成的接口用）。
    布局清单为空（世界无体块）、照片地址为空、VL 失败/返回非法时全部回退
    None，调用方按旧口径（代码里的 setCamera）生成 default 锚点。
    """
    text = normalize_three_scene_code(world_code)
    brief = build_layout_brief(text)
    photo = str(image_url or "").strip()
    if not brief or not photo:
        return None
    try:
        content = await asyncio.wait_for(
            _solve_photo_camera(photo, brief, user_id=user_id, auth_token=auth_token),
            timeout=PHOTO_CAMERA_TOTAL_TIMEOUT,
        )
    except Exception as exc:
        logger.warning("[photo-camera] 照片机位推导失败（回退首镜机位）: %s", exc)
        return None
    camera = sanitize_photo_camera(parse_camera_json(content), text)
    if camera is None:
        logger.warning(
            "[photo-camera] VL 返回不可用（回退首镜机位）: %s", content[:160]
        )
    return camera


def solve_photo_camera_sync(
    image_url: Any,
    world_code: Any,
    *,
    user_id: Optional[int] = None,
    auth_token: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """场景照片 → VL 推导照片机位 {'eye','target'}；任何失败返回 None（fail-open）。

    同步包装：只可在 to_thread worker 线程调用（asyncio.run 包装异步 VL 链，
    decompose 分解链的执行约定，该线程无事件循环）；逻辑见 solve_photo_camera。
    """
    try:
        return asyncio.run(
            solve_photo_camera(image_url, world_code, user_id=user_id, auth_token=auth_token)
        )
    except Exception as exc:
        logger.warning("[photo-camera] 照片机位推导失败（回退首镜机位）: %s", exc)
        return None
