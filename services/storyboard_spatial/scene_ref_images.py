"""效果模式 3D 拆分附场景参考图。

复用营销 Agent 的本地图压缩：utils.image_compressor.compress_local_image_to_base64
（与 script_writer_core/mcp_tool.py fetch_image_as_base64 同一像素和体积上限）。
只读本机 upload，不下载外链。压缩失败或模型不支持视觉时返回空列表，调用方保持纯文字。
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Dict, Iterable, List, Optional

from config.constant import (
    IMAGE_STYLE_COMPRESS_TIMEOUT,
    VL_GATEWAY_DB_TIMEOUT,
    ScriptSplitConstants,
)
from config.three_scene_constants import ThreeSceneEntranceConstants
from model.model import ModelModel
from services.vl_gateway import resolve_upload_path
from utils.image_compressor import compress_local_image_to_base64

logger = logging.getLogger(__name__)

# startScene 的第一个参数是场景名。只在上一镜没有 location_id 时用来识别已参考过的场景。
_START_SCENE_RE = re.compile(r"startScene\(\s*(['\"])(?P<name>.*?)\1")


def _walk_locations(locations: Optional[Iterable[Any]]) -> Iterable[Dict[str, Any]]:
    for node in locations or []:
        if not isinstance(node, dict):
            continue
        yield node
        children = node.get("children") or []
        if isinstance(children, list):
            yield from _walk_locations(children)


def _location_image_url(node: Dict[str, Any]) -> Optional[str]:
    primary = node.get("reference_image")
    if isinstance(primary, str) and primary.strip():
        return primary.strip()
    images = node.get("reference_images") or []
    if not isinstance(images, list):
        return None
    for item in images:
        if isinstance(item, str) and item.strip():
            return item.strip()
        if isinstance(item, dict):
            url = item.get("url") or item.get("path") or ""
            if isinstance(url, str) and url.strip():
                return url.strip()
    return None


def carried_scene_from_context(
    segment_context: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """上一镜已经在用的场景。没有上一镜时返回 None。

    优先用上一镜 location_id 对照已接受场景注册表，取出名字和 location_db_id。
    注册表对不上时，再用上一镜 three_scene_code 里最后一次 startScene 的名字。
    """
    if not isinstance(segment_context, dict):
        return None
    name = ""
    db_id: Any = None
    tail = segment_context.get("previous_tail_summary") or []
    last = tail[-1] if isinstance(tail, list) and tail else None
    loc_id = ""
    if isinstance(last, dict):
        loc_id = str(last.get("location_id") or "").strip()
    registry = segment_context.get("accepted_registry") or {}
    locations = registry.get("locations") if isinstance(registry, dict) else None
    if loc_id and isinstance(locations, list):
        for loc in locations:
            if isinstance(loc, dict) and str(loc.get("id") or "") == loc_id:
                name = str(loc.get("name") or "").strip()
                db_id = loc.get("location_db_id")
                break
    if not name:
        code = str(segment_context.get("previous_three_scene_code") or "")
        found = list(_START_SCENE_RE.finditer(code))
        if found:
            name = found[-1].group("name").strip()
    if db_id == "":
        db_id = None
    if not name and db_id is None:
        return None
    return {"name": name, "db_id": db_id}


def _same_carried_scene(candidate: Dict[str, Any], carried: Dict[str, Any]) -> bool:
    carried_name = str(carried.get("name") or "").strip()
    if carried_name and candidate.get("name") == carried_name:
        return True
    carried_db = carried.get("db_id")
    candidate_db = candidate.get("db_id")
    if carried_db in (None, "") or candidate_db in (None, ""):
        return False
    try:
        return int(carried_db) == int(candidate_db)
    except (TypeError, ValueError):
        return str(carried_db) == str(candidate_db)


def select_scene_ref_candidates(
    locations: Optional[Iterable[Any]],
    script_content: str,
    *,
    max_count: int = ScriptSplitConstants.SCENE_REF_IMAGE_MAX_COUNT,
    min_name_chars: int = ScriptSplitConstants.SCENE_REF_IMAGE_MIN_NAME_CHARS,
    carried_scene: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, str]]:
    """挑出本段剧本里点到名字、并且库里有参考图的场景。

    名字按子串出现在剧本正文里才算。短于 min_name_chars 的名字略过。
    一个更长的已匹配名字包含这个短名时，丢掉短名（走廊全称优先于它的父级简称）。
    上一镜已经参考过的场景（同名或同一个 location_db_id）不再附图。
    同一图片地址只保留一次。按名字从长到短，最多 max_count 张。
    """
    script = script_content or ""
    found: List[Dict[str, str]] = []
    seen_names = set()
    for node in _walk_locations(locations):
        name = str(node.get("name") or "").strip()
        if len(name) < min_name_chars or name in seen_names:
            continue
        if name not in script:
            continue
        url = _location_image_url(node)
        if not url:
            continue
        seen_names.add(name)
        found.append({"name": name, "url": url, "db_id": node.get("id")})

    kept = [
        item for item in found
        if not any(
            item["name"] != other["name"] and item["name"] in other["name"]
            for other in found
        )
    ]
    if carried_scene:
        dropped = [item["name"] for item in kept if _same_carried_scene(item, carried_scene)]
        if dropped:
            logger.info("上一镜已参考过场景，不重复附图: %s", "、".join(dropped))
        kept = [item for item in kept if not _same_carried_scene(item, carried_scene)]
    kept.sort(key=lambda item: (-len(item["name"]), item["name"]))
    chosen: List[Dict[str, str]] = []
    seen_urls = set()
    for item in kept:
        if item["url"] in seen_urls:
            continue
        seen_urls.add(item["url"])
        chosen.append({"name": item["name"], "url": item["url"]})
        if len(chosen) >= max_count:
            break
    return chosen


def resolve_scene_image_path(image_url: str) -> Optional[str]:
    """把场景图解析到本机 upload 文件。不传 user_id，否则会被限制到 workflow 用户目录。"""
    local_path, _error = resolve_upload_path(image_url, user_id=None)
    return local_path


async def _model_supports_vision(model_name: str) -> bool:
    try:
        record = await asyncio.wait_for(
            asyncio.to_thread(ModelModel.get_by_name, model_name),
            timeout=VL_GATEWAY_DB_TIMEOUT,
        )
    except Exception:
        logger.warning("查询拆分模型视觉能力失败，场景参考图不附上: %s", model_name)
        return False
    if record is None:
        return False
    try:
        return int(getattr(record, "supports_vl", 0) or 0) == 1
    except (TypeError, ValueError):
        return False


async def _compress_scene_image(local_path: str) -> Optional[str]:
    try:
        ok, data_url, error = await asyncio.wait_for(
            asyncio.to_thread(
                compress_local_image_to_base64,
                local_path,
                ScriptSplitConstants.SCENE_REF_IMAGE_MAX_SIZE_MB,
                ScriptSplitConstants.SCENE_REF_IMAGE_MAX_PIXELS,
            ),
            timeout=IMAGE_STYLE_COMPRESS_TIMEOUT,
        )
    except asyncio.TimeoutError:
        logger.warning("场景参考图压缩超时: %s", local_path)
        return None
    except Exception:
        logger.warning("场景参考图压缩失败: %s", local_path, exc_info=True)
        return None
    if not ok or not data_url:
        logger.warning("场景参考图压缩未成功: %s %s", local_path, error or "")
        return None
    return data_url


async def load_scene_ref_images(
    locations: Optional[Iterable[Any]],
    script_content: str,
    model_name: str,
    segment_context: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, str]]:
    """返回 [{name, data_url}]。没有可附的图、模型不支持视觉、或压缩失败时返回空列表。"""
    try:
        candidates = select_scene_ref_candidates(
            locations,
            script_content,
            carried_scene=carried_scene_from_context(segment_context),
        )
        if not candidates:
            return []
        if not await _model_supports_vision(model_name):
            logger.info("拆分模型不支持视觉，场景参考图不附上: %s", model_name)
            return []
        loaded: List[Dict[str, str]] = []
        for item in candidates:
            local_path = resolve_scene_image_path(item["url"])
            if not local_path:
                logger.warning("场景参考图不在本机 upload: %s", item["name"])
                continue
            data_url = await _compress_scene_image(local_path)
            if not data_url:
                continue
            loaded.append({"name": item["name"], "data_url": data_url})
        return loaded
    except Exception:
        logger.warning("场景参考图准备失败，改为纯文字拆分", exc_info=True)
        return []


def scene_ref_image_caption(image_name: str, index: int = 1) -> str:
    """单张场景参考照片的附图说明（照片 → 世界坐标映射、按照片摆体块、门洞规则）。

    拆分附图（scene_ref_message_content）与场景 3D 空间按默认图生成
    （location_world_generate，经 vl_gateway.call_vl 的 image_caption）共用，
    文案单一真源——两处对「照片怎么映射成世界坐标」的说法必须一字不差。
    """
    # 门洞宽区间单一真源 = ThreeSceneEntranceConstants(拆分文案与 audit 校验
    # 同源,见 config/three_scene_constants.py 模块说明)
    gap_range = (
        f"{ThreeSceneEntranceConstants.GAP_MIN:g} 到 "
        f"{ThreeSceneEntranceConstants.GAP_MAX:g}"
    )
    return (
        f"图{index}是场景「{image_name}」的参考照片。"
        "这段说明对任何场景通用（内景/外景都适用）；具体有哪些家具和陈设，"
        "一切以照片为准，规则文案不列举任何场景特有的家具。"
        "用它定房间纵深与朝向，不要为了这一镜的叙事机位把房间转 90 度。"
        "照片里的大块（墙、门窗、固定陈设）按照片里的相对位置摆："
        "默认照片机位在 -Z 朝 +Z 看：照片左物体 x 为正、照片右物体 x 为负、近处 z 为负、深处 z 为正。"
        "判断家具属于哪面墙，看它贴着哪面墙、与谁同墙，不按画面左/右直接映射侧墙："
        "与门在同一面墙的家具（门边的桌子、门旁/门上方的便签海报）写到门那面端墙上——"
        "与门同一个 z、沿 X 排开贴着同一面墙（端墙 = 深处 +Z 那面）；"
        "只有确实贴在两侧墙上的家具才写 ±X 侧墙。判断远近以门、床等已知大件为参照"
        "（与门同墙 = 在深处 +Z 端），不要只看画面占比——大家具显大不等于离相机近"
        "（真机实锤：与门同墙的书桌被错放到 -Z 近端一整面墙之外）。"
        "画面左侧的沿 +X 摆（大件分成多段，颜色与墙明显不同，不要和墙合成同一块浅色长方体），"
        "画面右侧的贴 -X 侧的墙，画面深处的靠 +Z 远端；"
        "照片里没有的大件不要发明，照片里明显的大件不要漏掉。"
        "makeStage 的第一个尺寸是宽（左右），第二个尺寸是深（纵深）。"
        "顺着视线的长条家具长轴写在深上，短轴写在宽上，例如 makeStage('长凳', 0.6, 2.4, 0, 0)，"
        "不要写成 makeStage('长凳', 2.4, 0.6, 0, 0)（长凳只是写法示例，不是要求每个场景都摆长凳）。"
        "门的位置以照片为准：照片里能看到门或门框在哪面墙（包括贴着画面左右边缘的近处门），"
        "就把门洞写在哪面墙上；只有照片里看不到门时，才把门洞默认放在镜头这一端——"
        f"近墙拆成左右两段，中间留 {gap_range} 米门洞，并写门楣；"
        "露天或没有墙的场景自然没有门，不需要硬造。"
        "封闭房间必须至少留一个入口，禁止把入口那一端整面墙省掉、做成没有墙的开放侧。"
        "setCamera 仍写这一镜的叙事机位，不要把照片机位原样抄进去，也不要把照片贴到体块上。"
    )


def scene_ref_message_content(
    user_prompt: str,
    images: Optional[List[Dict[str, str]]],
) -> Any:
    """没有图时保持纯文字，避免改掉现有拆分消息形状。"""
    if not images:
        return user_prompt
    parts: List[Dict[str, Any]] = [{"type": "text", "text": user_prompt}]
    for index, image in enumerate(images, start=1):
        parts.append({"type": "text", "text": scene_ref_image_caption(image["name"], index)})
        parts.append({
            "type": "image_url",
            "image_url": {"url": image["data_url"]},
        })
    return parts
