# -*- coding: utf-8 -*-
"""场景默认图 → 场景规格 JSON（§30 Phase 4：图→场景重建，编辑器侧拼装）。

与 location_world_generate 同一条 VLM 链路（vl_gateway 的挑模型 / 默认图
base64 / call_vl），但产物不是世界代码而是结构化「场景规格」：网页版编辑器
（editor.html）按规格拼装房间 + 原物体块，用户微调后点「💾 保存场景」把
GLB+锚点落库（POST /api/locations/{id}/scene-asset）。本服务只生成不落库。

规格形状（编辑器 buildSceneFromSpec 的拼装契约）：
{
  "room": {"width": 4.0, "depth": 5.0, "height": 2.8},  # 米；原点=房间地面中心
  "floor_color": "#8a7a66", "wall_color": "#d8d2c8",    # #rrggbb；空=编辑器默认
  "objects": [
    {"name": "床", "type": "box|cylinder|sphere|cone",
     "size": [w, h, d],        # 米；cylinder/cone 半径 = max(w,d)/2
     "position": [x, y, z],    # 物体中心；y=0 为地面，落地物 y=h/2
     "color": "#a08060", "rotation_y": 0.0}
  ],
  "summary": "一句话空间描述"
}

坐标系口径（提示词与编辑器一致）：原点 = 房间地面中心；+x 向右、+z 朝向
0° 照片机位（观察者站在门口看进去的方向）、+y 向上。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Dict, List, Optional

from config.constant import (
    LOCATION_WORLD_GEN_IMAGE_TIMEOUT,
    LOCATION_WORLD_GEN_LLM_TIMEOUT,
    LOCATION_WORLD_GEN_TOTAL_TIMEOUT,
)
from services.storyboard_spatial.exceptions import LocationWorldGenerateError
from services.storyboard_spatial.location_world_generate import (
    build_image_caption,
    pick_generation_model,
)
from services.vl_gateway import call_vl, image_url_to_base64

logger = logging.getLogger(__name__)

_MAX_OBJECTS = 80   # 外景立面窗格排布物件多（6 层 × 8 开间级），40 会截断立面
_OBJECT_TYPES = ("box", "cylinder", "sphere", "cone")
_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

# 小物件过滤（用户口径：杯瓶罐/遥控器/纸张海报这类杂物会干扰后续生成，不建模）
_MIN_MAJOR_SIZE = 0.4    # 最大边 < 0.4 米视为小物件丢弃
_MIN_SOLID_DIM = 0.04    # 薄于该尺寸且不落地 → 墙纸/海报/窗类薄板，丢弃（地毯贴地保留）
_FLOOR_EPS = 0.06        # 底面离地不超过该值视为落地
_SUPPORT_EPS = 0.18      # 底面与支撑面顶面的高度差容差（叠放判定）
# 外景挂墙件（空调外机/雨棚/门檐/落水管/立面主墙）挂在立面上，不参与「悬空拍回地面」
# 落位（用户外景口径：外景只做大致轮廓，挂接高度以 VLM 给定值为准）
_EXT_WALL_MOUNT_RE = re.compile(r"(外机|雨棚|门檐|落水管|雨水管|立面)")

SYSTEM_PROMPT = (
    "你是影视美术的 3D 场景布局师。看场景默认图，输出一份可直接拼装的「场景规格」JSON。"
    "只返回一个 JSON 对象，不要 Markdown、代码块标记或任何解释文字。\n"
    "\n"
    "坐标系：原点 = 房间地面中心；+x 向右、+z 朝向观察者（0° 照片机位方向）、"
    "+y 向上；单位米。\n"
    "\n"
    "JSON 字段：\n"
    '{"room": {"width": 宽, "depth": 进深, "height": 层高}, '
    '"floor_color": "#rrggbb", "wall_color": "#rrggbb", '
    '"objects": [{"name": 中文名, "type": "box|cylinder|sphere|cone", '
    '"size": [w, h, d], "position": [x, y, z], "color": "#rrggbb", '
    '"rotation_y": 弧度}], '
    '"summary": "一句话空间描述"}\n'
    "\n"
    "要求：\n"
    "1) room 按画面比例给合理值（普通房间 3~6 米见方，层高 2.6~3.2）。\n"
    "2) objects 只列画面里可见的主要大家具（床、桌、椅、柜、沙发、冰箱、电视等），"
    "6~20 个；每件用最接近的原体块表达（长方体 box、柱 cylinder、球 sphere、锥 cone），"
    "复杂家具可用相近尺寸的组合近似，不要引入列表之外的 type。\n"
    "   严禁建模小物件：杯子、瓶子、罐子、碗碟、遥控器、钥匙、水壶、玩具、书本、"
    "纸张、海报、挂历、奖状、贴纸等桌面/墙面/地面杂物一律不要出现在 objects 里"
    "（小物件会干扰后续生成）。\n"
    "   门和窗必须建模（空间关键元素）：门是关闭状态的贴墙薄长方体"
    "（约 0.9×2.0×0.08 米，中心 y≈1.0，贴在某面墙上）；窗是嵌墙薄板"
    "（约 1.2×1.2×0.06 米，中心 y≈1.3~1.6，贴墙）；name 里带「门」/「窗」字。\n"
    "3) size 是物块外廓尺寸（米）；position 是物块中心坐标，且必须落在房间内部："
    "x 在 -width/2 ~ width/2、z 在 -depth/2 ~ depth/2 之间（严禁超出墙面），"
    "y ≥ 0。每件家具必须落在地面上（y = h/2），或明确叠放在另一件家具的顶面上"
    "（如电视机在桌上：y = 桌面高 + h/2）；严禁悬空悬浮；家具之间不要互相穿插，"
    "留出通行空间；沿墙家具贴墙摆放（坐标贴近 ±width/2 或 ±depth/2）。\n"
    "4) rotation_y 只在物体不与房间轴向对齐时才给（如斜放的桌子）。\n"
    "5) color 用画面里该物体的主色（#rrggbb）。\n"
    "6) 看不清的物品宁缺毋滥；不要输出人物、动物。\n"
    "7) 默认图是**建筑外景**（立面/楼体外观/街景，没有室内房间语义）时改按外景口径："
    "room.width=立面宽、room.depth=10~14（地坪进深）、room.height=楼体真实高度"
    "（6 层楼约 18，上限 30）；严禁输出墙_北/墙_南/墙_西/墙_东四墙壳件和室内家具；"
    "objects 必须包含：立面主墙「墙_立面」大板（size=[立面宽, 楼高, 约0.24]，"
    "中心 y=楼高/2、z≈−depth/2+0.2）、窗格可省略（编辑器会按立面墙自动合成"
    "完整窗格排布，提交的窗件会被丢弃避免重复）、中央入口"
    "「单元门」+「单元门雨棚」+「台阶」2~3 级、窗下「空调外机」（隔户一个即可）、"
    "1~2 根通高「落水管」、室外「地板_室外」地坪；外景只要求大致轮廓"
    "（用户定稿），不要求室内级精细。\n"
)

USER_TEXT = (
    "请看这张场景默认图，输出场景规格 JSON。"
)

_RETRY_FEEDBACK = "上一次输出不是合法的场景规格 JSON（缺少 room/objects 或字段无法解析）。请只输出一个合法 JSON 对象。"


def _clamp(value: Any, low: float, high: float, fallback: float) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return fallback
    if num != num:  # NaN
        return fallback
    return max(low, min(high, num))


def _vec3(value: Any, fallbacks: List[float]) -> List[float]:
    if not isinstance(value, (list, tuple)) or len(value) < 3:
        return list(fallbacks)
    return [
        _clamp(value[0], -40.0, 40.0, fallbacks[0]),
        _clamp(value[1], -10.0, 40.0, fallbacks[1]),
        _clamp(value[2], -40.0, 40.0, fallbacks[2]),
    ]


def _color(value: Any) -> str:
    text = str(value or "").strip()
    return text if _HEX_COLOR.match(text) else ""


def _settle_to_supports(objects: List[Dict[str, Any]]) -> None:
    """垂直落位：VLM 偶发给出悬空坐标（用户实测：物块浮在半空）。

    按底面高度从低到高处理：贴地物块 snap 到地面（y=h/2）；底面与某件
    已落位物块顶面差不多高、且水平投影有重叠的视为叠放（如桌上电视），
    保持/修正到支撑面上；其余悬空物块一律 snap 回地面。薄板类（最薄边
    <0.15 米，门/窗/挂墙件）保持给定高度不落位。原地修改。
    """
    objects.sort(key=lambda o: o["position"][1] - o["size"][1] / 2.0)
    settled: List[tuple] = []  # (x, z, w, d, top)
    for o in objects:
        if _EXT_WALL_MOUNT_RE.search(str(o.get("name") or "")):
            continue  # 外景挂墙件保持给定高度，不拍回地面
        x, y, z = o["position"]
        w, h, d = o["size"]
        bottom = y - h / 2.0
        if bottom <= _FLOOR_EPS:
            y = h / 2.0
        elif min(w, h, d) < 0.15:
            pass  # 贴墙薄板（门/窗等）保持高度，不当悬空家具拍回地面
        else:
            for sx, sz, sw, sd, stop in settled:
                if (abs(bottom - stop) <= _SUPPORT_EPS
                        and abs(x - sx) < (w + sw) / 2.0
                        and abs(z - sz) < (d + sd) / 2.0):
                    y = stop + h / 2.0
                    break
            else:
                y = h / 2.0  # 无支撑 → 落地
        o["position"][1] = y
        settled.append((x, z, w, d, y + h / 2.0))


def parse_scene_spec(content: Any) -> Dict[str, Any]:
    """模型输出 → 归一化场景规格。非法/无法解析抛 LocationWorldGenerateError。

    宽松提取：剥掉 ``` 围栏，截取首个 '{' 到末个 '}' 再 json.loads。
    逐项清洗：type 白名单、尺寸/坐标夹取、颜色 #rrggbb 校验，脏字段丢弃
    而不是整体失败（VLM 偶发脏输出不该让整个生成失败）。
    另加两道用户口径的清洗：小物件（杯瓶罐/遥控器/墙上纸张等）不建模；
    悬空物块落回地面（叠放在他物顶面的除外，见 _settle_to_supports）。
    """
    text = str(content or "").strip()
    if not text:
        raise LocationWorldGenerateError(
            "视觉模型没有输出场景规格", code="spec_empty", status_code=502)
    text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise LocationWorldGenerateError(
            "视觉模型输出不是 JSON 对象", code="spec_not_json", status_code=502)
    try:
        data = json.loads(text[start:end + 1])
    except (TypeError, ValueError, json.JSONDecodeError) as e:
        raise LocationWorldGenerateError(
            f"场景规格 JSON 解析失败：{e}", code="spec_not_json", status_code=502) from e
    if not isinstance(data, dict):
        raise LocationWorldGenerateError(
            "场景规格必须是 JSON 对象", code="spec_not_json", status_code=502)

    room_raw = data.get("room") if isinstance(data.get("room"), dict) else {}
    room = {
        "width": _clamp(room_raw.get("width"), 1.0, 50.0, 4.0),
        "depth": _clamp(room_raw.get("depth"), 1.0, 50.0, 4.0),
        # 上限 30：外景立面/楼体场景（6~10 层 ~18-30m）需要；室内 spec 恒给 2.6~3.2
        "height": _clamp(room_raw.get("height"), 1.5, 30.0, 2.8),
    }

    # 物块中心夹进房间的边界（VLM 偶发给出越界坐标，超墙的按贴墙处理）
    half_w = room["width"] / 2.0
    half_d = room["depth"] / 2.0
    objects: List[Dict[str, Any]] = []
    raw_objects = data.get("objects")
    if isinstance(raw_objects, list):
        for item in raw_objects:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("type") or "").strip().lower()
            if kind not in _OBJECT_TYPES:
                continue
            size = _vec3(item.get("size"), [0.5, 0.5, 0.5])
            # 外廓至少一个维度是实体（全零物体在编辑器里不可见也没意义）
            if max(size) <= 0.01:
                continue
            position = _vec3(item.get("position"), [0.0, size[1] / 2, 0.0])
            position[0] = max(-half_w, min(half_w, position[0]))
            position[2] = max(-half_d, min(half_d, position[2]))
            position[1] = max(0.0, min(room["height"], position[1]))
            # 小物件过滤：最大边太小的杂物（杯/瓶/遥控器…）不建模
            if max(size) < _MIN_MAJOR_SIZE:
                continue
            name = str(item.get("name") or "").strip()[:24] or kind
            # 不落地的薄板（墙上纸张/海报）不建模；贴地薄物（地毯）保留；
            # 门/窗是空间关键元素，再薄也豁免（name 带门/窗字即认）
            if (min(size) < _MIN_SOLID_DIM and position[1] - size[1] / 2.0 > _FLOOR_EPS
                    and "门" not in name and "窗" not in name):
                continue
            obj: Dict[str, Any] = {
                "name": name,
                "type": kind,
                "size": size,
                "position": position,
            }
            color = _color(item.get("color"))
            if color:
                obj["color"] = color
            rotation_y = _clamp(item.get("rotation_y"), -12.57, 12.57, 0.0)
            if abs(rotation_y) > 1e-6:
                obj["rotation_y"] = rotation_y
            objects.append(obj)

    # 过滤后再截上限（避免小物件占掉名额），然后统一垂直落位
    objects = objects[:_MAX_OBJECTS]
    _settle_to_supports(objects)

    spec = {
        "room": room,
        "objects": objects,
        "summary": str(data.get("summary") or "").strip()[:120],
    }
    floor_color, wall_color = _color(data.get("floor_color")), _color(data.get("wall_color"))
    if floor_color:
        spec["floor_color"] = floor_color
    if wall_color:
        spec["wall_color"] = wall_color
    if not objects:
        raise LocationWorldGenerateError(
            "场景规格里没有任何可拼装的物体，请重试", code="spec_no_objects", status_code=502)
    return spec


async def generate_scene_spec(
    location: Any,
    *,
    auth_token: Optional[str] = None,
    model_hint: Optional[Dict[str, Any]] = None,
    max_attempts: int = 2,
) -> Dict[str, Any]:
    """场景默认图 → 场景规格。只生成不落库。

    返回 {'spec', 'model', 'attempts'}。失败抛 LocationWorldGenerateError
    （message 可直接展示；无默认图 400、无可用视觉模型 400、模型输出非法 502）。
    """
    photo = str(getattr(location, "reference_image", None) or "").strip()
    if not photo:
        raise LocationWorldGenerateError(
            "场景没有默认图：请先在「编辑场景」里上传默认图并保存，再来生成 3D 场景",
            code="no_reference_image", status_code=400,
        )
    scene_name = str(getattr(location, "name", None) or "").strip()

    picked = await pick_generation_model(model_hint)
    if not picked:
        raise LocationWorldGenerateError(
            "未配置可用的视觉模型（生成 3D 场景需要能看图的模型）",
            code="no_vl_model", status_code=400,
        )
    model_info = {
        "name": picked.get("name"),
        "vendor_id": picked.get("vendor_id"),
        "model_id": picked.get("model_id"),
    }

    # 默认图 → data URL：与 generate_location_world 同口径（不传 user_id，
    # 场景图在 upload/location 下）
    ok, data_url, err = await asyncio.wait_for(
        image_url_to_base64(
            photo,
            compress_timeout=LOCATION_WORLD_GEN_IMAGE_TIMEOUT,
            allow_remote=True,
            remote_timeout=LOCATION_WORLD_GEN_IMAGE_TIMEOUT,
            user_id=None,
        ),
        timeout=LOCATION_WORLD_GEN_IMAGE_TIMEOUT + 5,
    )
    if not ok or not data_url:
        raise LocationWorldGenerateError(
            f"默认图读取失败：{err or '未知错误'}", code="image_unavailable", status_code=400,
        )

    feedback: Optional[List[str]] = None
    attempts = 0
    while attempts < max_attempts:
        attempts += 1
        try:
            ok, content, err = await asyncio.wait_for(
                call_vl(
                    SYSTEM_PROMPT + ("\n" + feedback[0] if feedback else ""),
                    USER_TEXT + (f"（场景名：{scene_name}）" if scene_name else ""),
                    data_url,
                    model=str(picked.get("name") or ""),
                    llm_timeout=LOCATION_WORLD_GEN_LLM_TIMEOUT,
                    vendor_id=picked.get("vendor_id"),
                    model_id=picked.get("model_id"),
                    auth_token=auth_token,
                    temperature=0.3,
                    max_tokens=2500,
                    image_caption=build_image_caption(scene_name),
                ),
                timeout=LOCATION_WORLD_GEN_LLM_TIMEOUT + 15,
            )
        except asyncio.TimeoutError:
            feedback = [_RETRY_FEEDBACK]
            logger.warning("[scene-spec] location=%s 第 %s 次调用超时",
                           getattr(location, "id", None), attempts)
            continue
        if not ok:
            feedback = [_RETRY_FEEDBACK]
            logger.warning("[scene-spec] location=%s 第 %s 次调用失败: %s",
                           getattr(location, "id", None), attempts, err)
            continue
        try:
            spec = parse_scene_spec(content)
        except LocationWorldGenerateError as e:
            feedback = [str(e)]
            logger.warning("[scene-spec] location=%s 第 %s 次输出非法: %s",
                           getattr(location, "id", None), attempts, e)
            continue
        return {"spec": spec, "model": model_info, "attempts": attempts}

    raise LocationWorldGenerateError(
        "视觉模型多次未产出合法场景规格，请稍后重试或更换模型",
        code="spec_invalid", status_code=502,
    )


async def generate_scene_spec_with_total_timeout(location: Any, **kwargs: Any) -> Dict[str, Any]:
    """generate_scene_spec 的总超时包装（接口层用；红线兜底）。"""
    return await asyncio.wait_for(
        generate_scene_spec(location, **kwargs),
        timeout=LOCATION_WORLD_GEN_TOTAL_TIMEOUT,
    )