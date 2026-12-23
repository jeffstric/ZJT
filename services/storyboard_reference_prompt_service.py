"""
Storyboard reference image matching helpers.

Keep this module pure: API routes can call it from async handlers without DB work,
and tests can validate prompt/reference behavior without booting the server.
"""
from __future__ import annotations

import json
import logging
import math
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

from services.storyboard_spatial.three_code import extract_last_set_camera, normalize_entity_name
from utils.media_mapping_util import normalize_site_upload_image_url

from config.constant import (
    COMPOSITION_DIRECTIVE_PREFIX,
    H3_VOICE_CASTING_NOTE_MARKER,
    H3_VOICE_CASTING_NOTE_MAX_CHARS,
    MAX_VOICE_REFERENCE_AUDIOS,
    SCENE_NO_PEOPLE_GUARD_TEXT,
    SPATIAL_REFERENCE_CAMERA_TOLERANCE,
    SPATIAL_REFERENCE_LEGEND_TYPE,
    SPATIAL_REFERENCE_SOURCE_TYPE,
    STORYBOARD_LIMB_INTEGRITY_GUARD_TEXT,
    THREE_CHAIN_ACTOR_APPEARANCE_MAX_CHARS,
    THREE_CHAIN_ACTOR_REFERENCE_NOTE,
    THREE_CHAIN_ACTOR_SUPPLEMENT_HEADER,
    THREE_CHAIN_ACTOR_SUPPLEMENT_MARKER,
    THREE_CHAIN_ACTOR_SUPPLEMENT_MAX,
    THREE_CHAIN_ACTOR_SUPPLEMENT_TAIL,
    THREE_DIRECTIVE_OFFSCREEN_MARKS,
    SpatialPromptConstants,
    StoryboardAutoGenerateConstants,
    StoryboardFeatureFlags,
)


ROLE_TAG_RE = re.compile(r"【【([^】]+)】】")
PROP_TAG_RE = re.compile(r"〖〖([^〗]+)〗〗")
_PROP_TOKEN_RE = re.compile(r"〖〖[^〗]*〗〗")

# 「构图倾向：」提示词块前缀。构图倾向 2026-12-08 起下线（见
# StoryboardFeatureFlags.COMPOSITION_PREFERENCE_SUFFIX_ENABLED）。
COMPOSITION_PREFIX = "构图倾向："

# 提示词块标记分隔符。其余块标记（图片风格：/参考图说明：/画面要求：/…）均含它，
# 用于判断「构图倾向：」多行正文的结束位置。
BLOCK_MARKER_COLON = "："

# 单幅画面守卫：分镜首帧是"单张静止图像"，提示词若含先后多画面描述，
# 生图模型会画出宫格/多格拼图。所有分镜生图提交口统一追加此守卫。
SINGLE_FRAME_GUARD_TEXT = (
    "画面要求：单幅静止画面，只呈现一个定格瞬间的完整构图；"
    "禁止宫格、多格拼图、分屏、对比图、连环画式多个画面。"
)


def append_single_frame_guard(prompt: str) -> str:
    """Append the single-frame guard to an image prompt tail (idempotent)."""
    body = str(prompt or "").rstrip()
    if not body:
        return body
    if SINGLE_FRAME_GUARD_TEXT in body:
        return body
    return f"{body}\n\n{SINGLE_FRAME_GUARD_TEXT}"


def append_limb_integrity_guard(prompt: str) -> str:
    """Append the limb-integrity guard to an image prompt tail (idempotent).

    与单幅画面守卫并列：防拆分侧漏网的多手/多指描述被生图模型忠实复现。
    """
    body = str(prompt or "").rstrip()
    if not body:
        return body
    if STORYBOARD_LIMB_INTEGRITY_GUARD_TEXT in body:
        return body
    return f"{body}\n\n{STORYBOARD_LIMB_INTEGRITY_GUARD_TEXT}"


def append_scene_no_people_guard(prompt: str) -> str:
    """Append the scene no-people guard to a location image prompt tail (idempotent).

    场景参考图必须是无人的纯环境空镜：防场景描述带入的人物活动描写
    （如"守卫把守的大门"）被生图模型画成有人场景。
    """
    body = str(prompt or "").rstrip()
    if not body:
        return body
    if SCENE_NO_PEOPLE_GUARD_TEXT in body:
        return body
    return f"{body}\n\n{SCENE_NO_PEOPLE_GUARD_TEXT}"


def ensure_composition_directive(prompt: Any, directive: Any) -> str:
    """把 3D 构图指令固定拼在生图提示词最前面，调用方提示词排在它后面。

    构图指令由落库 ``three_scene_code`` 的机位**确定性投影**而来（谁在画面左、
    谁在画面右、离机位多远、什么朝向档位），是「画面左右以 3D 相机为准」的唯一
    真源。它不能被调用方自己拼的提示词覆盖掉：UI 直填生图、Agent 命令、宫格失败
    回退、智能体聊天都曾因为「传了 prompt 就不用后端现拼的 image_prompt」而丢掉
    构图指令，生图模型只剩描述里的左右词（真机 2026-12-10 故事板144分镜3：
    描述写「太太坐沙发左座」，成图左右与 3D 机位相反）。

    调用方提示词里自带的指令行（整行以段头开头，含 Agent 自造的「【构图指令…】」）
    整行剔除后换成最新指令，避免同一提示词出现两份互相矛盾的构图指令。

    ``directive`` 为空（无 3D 空间 / 商业能力不可用）时原样返回调用方提示词。
    """
    text = str(prompt or "")
    directive_text = str(directive or "").strip()
    if not directive_text:
        return text
    body = "\n".join(
        line
        for line in text.splitlines()
        if not line.lstrip().startswith(COMPOSITION_DIRECTIVE_PREFIX)
    ).strip()
    return f"{directive_text}\n{body}" if body else directive_text


def _as_dict(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def _clean_name(name: Any) -> str:
    return str(name or "").strip()


def _dedupe_keep_order(values: Iterable[str]) -> List[str]:
    seen = set()
    result = []
    for value in values:
        key = _clean_name(value)
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(key)
    return result


def _clean_role_tag_name(raw: str) -> str:
    """去掉角色标记捕获结果上多出来的括号。

    ``【【【赵志高】】】`` 被 ``【【([^】]+)】】`` 捕获成 ``【赵志高``，
    剥掉首尾括号后才是角色库全名。
    """
    name = str(raw or "").strip()
    cleaned = name.strip("【】").strip()
    return cleaned or name


def normalize_character_mention_tokens(text: str, names: Iterable[str]) -> str:
    """把已知角色的单层 ``【名】`` / 多层 ``【【【名】】】`` 收成 ``【【名】】``。

    只改写 ``names`` 里的全名。``【扫帚】`` 这类非角色括号保持原样。
    ``〖〖道具〗〗`` 内部不改，避免把嵌套角色标记从道具名里拆出去。
    已经是两层括号的标记原样保留。裸名字（没有括号）不在这里补标记。
    """
    raw = str(text or "")
    cleaned_names: List[str] = []
    for name in names or []:
        item = str(name or "").strip()
        if item and item not in cleaned_names:
            cleaned_names.append(item)
    if not raw or not cleaned_names:
        return raw
    cleaned_names.sort(key=len, reverse=True)

    def rewrite(segment: str) -> str:
        out = segment
        for name in cleaned_names:
            pattern = re.compile("【+" + re.escape(name) + "】+")
            canonical = f"【【{name}】】"
            out = pattern.sub(canonical, out)
        return out

    parts: List[str] = []
    last = 0
    for match in _PROP_TOKEN_RE.finditer(raw):
        parts.append(rewrite(raw[last:match.start()]))
        parts.append(match.group(0))
        last = match.end()
    parts.append(rewrite(raw[last:]))
    return "".join(parts)


def load_known_character_names(world_id: Any, loader: Optional[Callable[..., Iterable[str]]]) -> List[str]:
    """通过注入的 ``loader(world_id)`` 读取世界角色全名。loader 缺失或失败时返回空列表。"""
    if world_id in (None, "") or not callable(loader):
        return []
    try:
        raw = loader(int(world_id)) or []
    except Exception as exc:
        logger.warning(
            "[storyboard-ref] list character names failed world_id=%s err=%s",
            world_id,
            exc,
        )
        return []
    names: List[str] = []
    for item in raw:
        name = str(item or "").strip() if not isinstance(item, dict) else str(item.get("name") or "").strip()
        if name and name not in names:
            names.append(name)
    return names


def _extract_tagged_names(text: str, pattern: re.Pattern[str], *, clean_role: bool = False) -> List[str]:
    names = []
    for match in pattern.finditer(text or ""):
        name = match.group(1)
        if clean_role:
            name = _clean_role_tag_name(name)
        names.append(name)
    return _dedupe_keep_order(names)


def _plain_text_contains_name(text: str, name: str) -> bool:
    if not text or not name:
        return False
    return name in text


def _reference_url(asset: Dict[str, Any]) -> str:
    if not asset:
        return ""
    for key in ("selected_reference_image", "reference_image", "image_url", "avatar", "pic", "url"):
        value = asset.get(key)
        if value:
            return str(value)

    refs = asset.get("reference_images")
    if isinstance(refs, str):
        try:
            refs = json.loads(refs)
        except Exception:
            refs = []
    if isinstance(refs, list):
        for item in refs:
            if isinstance(item, str) and item:
                return item
            if isinstance(item, dict):
                for key in ("url", "file_url", "image_url", "reference_image"):
                    if item.get(key):
                        return str(item[key])
    return ""


def _reference_image_variants(asset: Dict[str, Any]) -> List[Dict[str, str]]:
    asset = asset or {}
    variants: List[Dict[str, str]] = []
    primary = ""
    for key in ("selected_reference_image", "reference_image", "image_url", "avatar", "pic", "url", "file_url", "path"):
        if asset.get(key):
            primary = asset[key]
            break
    if primary:
        variants.append({
            "url": str(primary),
            "label": "默认",
            "source": "reference_image",
            "angle": "",
        })
    refs = asset.get("reference_images")
    if isinstance(refs, str):
        try:
            refs = json.loads(refs)
        except Exception:
            refs = []
    if isinstance(refs, list):
        for index, item in enumerate(refs, start=1):
            if isinstance(item, str):
                url = item
                label = f"参考图{index}"
                angle = ""
            elif isinstance(item, dict):
                url = (
                    item.get("url")
                    or item.get("file_url")
                    or item.get("image_url")
                    or item.get("reference_image")
                    or item.get("path")
                    or ""
                )
                label = item.get("label") or item.get("name") or item.get("title") or item.get("caption") or item.get("angle") or item.get("view") or f"参考图{index}"
                angle = item.get("angle") or item.get("view") or ""
            else:
                continue
            if url and not any(variant["url"] == str(url) for variant in variants):
                variants.append({
                    "url": str(url),
                    "label": str(label or ""),
                    "source": "reference_images",
                    "angle": str(angle or ""),
                })
    return variants


def _selection_key(asset: Dict[str, Any]) -> str:
    asset_id = asset.get("id") or asset.get("db_id") or asset.get("character_db_id") or asset.get("location_db_id")
    if asset_id not in (None, ""):
        return str(asset_id)
    name = _clean_name(asset.get("name")).replace(" ", "")
    return f"name:{name}" if name else ""


def _selected_variant(asset: Dict[str, Any], selection: Optional[Dict[str, Any]]) -> Tuple[str, str, str]:
    variants = _reference_image_variants(asset)
    fallback = variants[0] if variants else {"url": "", "label": "", "source": ""}
    selected_url = str((selection or {}).get("url") or "")
    if selected_url:
        for variant in variants:
            if variant["url"] == selected_url:
                return variant["url"], variant.get("label") or str((selection or {}).get("label") or ""), variant.get("source") or ""
    return fallback.get("url", ""), fallback.get("label", ""), fallback.get("source", "")


def _reference_selections(prompt_json: Dict[str, Any]) -> Dict[str, Any]:
    selections = prompt_json.get("reference_selections")
    return selections if isinstance(selections, dict) else {}


def select_reference_variant_for_asset(
    prompt_json: Any,
    asset: Dict[str, Any],
    asset_type: str,
) -> Dict[str, str]:
    """Safely resolve a scene-level reference-image selection for one asset.

    The selected URL is accepted only when it still belongs to the asset's
    `reference_image` or `reference_images`; otherwise the asset's primary
    reference image is returned.
    """
    asset = asset or {}
    prompt = _as_dict(prompt_json)
    selections = _reference_selections(prompt)
    selection: Optional[Dict[str, Any]] = None
    if asset_type == "character":
        character_selections = selections.get("characters") if isinstance(selections.get("characters"), dict) else {}
        selection = character_selections.get(_selection_key(asset))
        if selection is None:
            name_key = f"name:{_clean_name(asset.get('name')).replace(' ', '')}"
            selection = character_selections.get(name_key)
    elif asset_type == "location":
        raw_location = selections.get("location")
        selection = raw_location if isinstance(raw_location, dict) else None
    url, label, source = _selected_variant(asset or {}, selection)
    return {
        "url": url,
        "label": label,
        "source": source,
    }


def _asset_by_name(assets: Iterable[Dict[str, Any]], name: str) -> Optional[Dict[str, Any]]:
    target = _clean_name(name)
    for asset in assets or []:
        if _clean_name(asset.get("name")) == target:
            return asset
    return None


def _asset_by_id_or_name(assets: Iterable[Dict[str, Any]], candidate: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    candidate_name = _clean_name(candidate.get("name"))
    candidate_ids = {
        str(candidate.get("id") or ""),
        str(candidate.get("db_id") or ""),
        str(candidate.get("props_db_id") or ""),
        str(candidate.get("character_db_id") or ""),
        str(candidate.get("location_db_id") or ""),
    }
    candidate_ids.discard("")

    for asset in assets or []:
        asset_ids = {
            str(asset.get("id") or ""),
            str(asset.get("db_id") or ""),
            str(asset.get("props_db_id") or ""),
            str(asset.get("character_db_id") or ""),
            str(asset.get("location_db_id") or ""),
        }
        asset_ids.discard("")
        if candidate_ids and asset_ids and candidate_ids.intersection(asset_ids):
            return asset
        if candidate_name and _clean_name(asset.get("name")) == candidate_name:
            return asset
    return None


def _prompt_text(prompt_json: Dict[str, Any], video_prompt: str = "") -> str:
    parts = [
        prompt_json.get("scene_desc") or "",
        prompt_json.get("opening_frame_description") or "",
        prompt_json.get("image_prompt") or "",
        video_prompt or prompt_json.get("video_prompt") or "",
    ]
    return "\n".join(str(part) for part in parts if part)


def _add_reference_item(
    items: List[Dict[str, str]],
    asset_type: str,
    name: str,
    url: str,
    *,
    variant_label: str = "",
    variant_source: str = "",
) -> None:
    if not name or not url:
        return
    if any(item["url"] == url or (item["type"] == asset_type and item["name"] == name) for item in items):
        return
    item = {"type": asset_type, "name": name, "url": url}
    if variant_label and variant_label != "默认":
        item["variant_label"] = variant_label
    if variant_source:
        item["variant_source"] = variant_source
    items.append(item)


def extract_storyboard_reference_names(
    prompt_json: Any,
    video_prompt: str = "",
    known_character_names: Optional[Iterable[str]] = None,
) -> Dict[str, List[str]]:
    """Extract ordered role/prop names explicitly referenced by a shot prompt.

    ``known_character_names`` 给定时，先把这些全名的单层/多层括号收成
    ``【【名】】`` 再提取。未给定时，多层括号仍会剥掉多余的 ``【】``，
    但单层 ``【名】`` 不会当成角色（避免把 ``【扫帚】`` 收成角色）。
    """
    prompt = _as_dict(prompt_json)
    text = _prompt_text(prompt, video_prompt)
    if known_character_names:
        text = normalize_character_mention_tokens(text, known_character_names)
    character_names = _extract_tagged_names(text, ROLE_TAG_RE, clean_role=True)
    prop_names = _extract_tagged_names(text, PROP_TAG_RE)
    if not prop_names:
        prompt_props = prompt.get("props") if isinstance(prompt.get("props"), list) else []
        for candidate in prompt_props:
            name = _clean_name(candidate.get("name")) if isinstance(candidate, dict) else ""
            if name and _plain_text_contains_name(text, name):
                prop_names.append(name)
    return {
        "characters": character_names,
        "props": _dedupe_keep_order(prop_names),
    }


def build_storyboard_reference_items(
    *,
    prompt_json: Any,
    video_prompt: str = "",
    characters: Optional[List[Dict[str, Any]]] = None,
    props: Optional[List[Dict[str, Any]]] = None,
    location: Optional[Dict[str, Any]] = None,
    known_character_names: Optional[Iterable[str]] = None,
) -> List[Dict[str, str]]:
    """Return minimal ordered reference items for a storyboard scene.

    Matching rules intentionally mirror the shot frame node:
    - characters come from `【【角色名】】` in current image/video prompt text;
      single-layer `【角色名】` and extra-layer `【【【角色名】】】` of a known
      library name are normalized to `【【角色名】】` before matching;
    - props come from `〖〖道具名〗〗`, and fall back to plain name mentions in prompt text;
    - `character_desc` and historical `prompt_json.props` do not add references by themselves;
    - at most one scene/location reference is appended after matched roles/props.
    """
    prompt = _as_dict(prompt_json)
    items: List[Dict[str, str]] = []
    characters = characters or []
    props = props or []
    mention_names = list(known_character_names or [])
    if not mention_names:
        mention_names = [_clean_name(item.get("name")) for item in characters if isinstance(item, dict)]

    referenced_names = extract_storyboard_reference_names(
        prompt,
        video_prompt,
        known_character_names=mention_names,
    )
    for name in referenced_names["characters"]:
        asset = _asset_by_name(characters, name)
        if asset:
            selected = select_reference_variant_for_asset(prompt, asset, "character")
            url, variant_label, variant_source = selected["url"], selected["label"], selected["source"]
        else:
            url, variant_label, variant_source = _reference_url({}), "", ""
        _add_reference_item(
            items,
            "角色",
            name,
            url,
            variant_label=variant_label,
            variant_source=variant_source,
        )

    for name in referenced_names["props"]:
        prompt_candidate = next(
            (item for item in (prompt.get("props") or []) if isinstance(item, dict) and _clean_name(item.get("name")) == name),
            {"name": name},
        )
        asset = _asset_by_id_or_name(props, prompt_candidate)
        _add_reference_item(items, "道具", name, _reference_url(asset or prompt_candidate))

    loc = location or prompt.get("location") or {}
    if not loc and isinstance(prompt.get("source"), dict):
        loc = {
            "id": prompt["source"].get("location_db_id") or prompt["source"].get("location_id"),
            "name": prompt["source"].get("location_name"),
        }
    loc_name = _clean_name(loc.get("name")) if isinstance(loc, dict) else ""
    if isinstance(loc, dict):
        selected = select_reference_variant_for_asset(prompt, loc, "location")
        url, variant_label, variant_source = selected["url"], selected["label"], selected["source"]
    else:
        url, variant_label, variant_source = "", "", ""
    _add_reference_item(
        items,
        "场景",
        loc_name,
        url,
        variant_label=variant_label,
        variant_source=variant_source,
    )

    return items


def build_reference_legend(items: List[Dict[str, str]], start_index: int = 1) -> str:
    if not items:
        return ""
    parts = []
    for index, item in enumerate(items, start=start_index):
        item_type = item.get("type") or "参考图"
        name = _clean_name(item.get("name"))
        variant_label = _clean_name(item.get("variant_label"))
        suffix = f"，{variant_label}" if variant_label else ""
        parts.append(f"图{index}是{item_type}：{name}{suffix}" if name else f"图{index}是{item_type}{suffix}")
    return "参考图说明：" + "。".join(parts) + "。"


# 末句「人物也不得离开 3D 标定的位置」已删：与构图指令站位句
# （「X 位于画面左侧/右侧、距机位约 N 米」）及固定尾段「画面左右与人物距机位的
# 远近都以这些数字为准」重复。2026-12-08 A/B 实测站位 12/12 全程成立。
REFERENCE_PRIORITY_WITH_3D = (
    "参考图使用优先级：3D 构图参考图决定机位、人物站位与画面构图；"
    "角色参考图只决定人物身份与外观；场景参考图只用于材质、色调和陈设外观，"
    "不得覆盖 3D 空间的结构、人物位置、门窗位置及开闭状态。"
)

# 门窗那句改为按需注入：只有构图指令含【门窗状态】（3D 几何判定本镜有门且为
# 关闭态）时才拼。本镜没有门、或门本来就是开的，这句是纯噪声。
# 事故背景：2026-12-03 分镜5 3D 截图不可读，模型照抄场景默认图里敞开的门并把
# 人物挪到门边；分镜1 两次复现「文字写保持关闭仍照抄开门」。
# 该场景下 generate_image 还会直接摘掉场景写实参考图并追加【本镜硬约束】，
# 这一句是第二层保险。
REFERENCE_PRIORITY_DOOR_NOTE = (
    "若场景图中的门/窗敞开，而 3D 空间与本镜文字表现为关闭，必须以 3D 空间"
    "和本镜文字为准，不得自行画成敞开。"
)


def has_3d_composition_reference(items: List[Dict[str, Any]]) -> bool:
    """是否含任意一种 3D 构图截图：预览快照或生图前自动机位截图（three_shot）。"""
    if has_spatial_reference_item(items):
        return True
    return any(item.get("source_type") == "three_shot" for item in items or [])


def append_reference_legend(
    prompt: str,
    items: List[Dict[str, str]],
    start_index: int = 1,
    *,
    include_door_note: bool = False,
) -> str:
    legend = build_reference_legend(items, start_index=start_index)
    if not legend:
        return prompt
    blocks = [legend]
    # 有 3D 构图参考时才声明优先级：纯角色/场景参考的旧流程不受影响。
    # 真机 2026-12-03 分镜5：3D 截图不可读，模型照抄场景默认图里敞开的门，
    # 并把人物从书桌旁移到门边。
    if has_3d_composition_reference(items):
        priority = REFERENCE_PRIORITY_WITH_3D
        if include_door_note:
            priority += REFERENCE_PRIORITY_DOOR_NOTE
        blocks.append(priority)
    return f"{prompt.rstrip()}\n\n" + "\n".join(blocks)


def append_storyboard_visual_suffix(
    prompt: str,
    *,
    style: Any = "",
    composition_preference: Any = "",
) -> str:
    """Append authoritative storyboard visual settings to the prompt tail.

    Existing identical suffix blocks are moved to the tail instead of duplicated.
    This keeps the helper safe to call both before and after optional LLM rewriting.

    构图倾向（composition_preference）2026-12-08 起默认不再注入：
    它与分镜级权威信息（3D 机位 / 3D 站位 / 分镜景别）抢方向盘，
    且 DB 列未删、数据仍在，开关一翻即可恢复旧行为。
    开关关闭时还会**主动清理**历史提示词里已落库的「构图倾向：」块——
    老 storyboard 的画面提示词是带着该块存进库的，不清理就会继续生效。
    """
    suffix_blocks = []
    style_text = _normalize_multiline_text(style)
    composition_text = _normalize_multiline_text(composition_preference)
    if style_text:
        suffix_blocks.append(f"图片风格：{style_text}")
    if composition_text and StoryboardFeatureFlags.COMPOSITION_PREFERENCE_SUFFIX_ENABLED:
        suffix_blocks.append(f"构图倾向：{composition_text}")

    body = remove_storyboard_visual_suffix(
        prompt,
        style=style_text,
        composition_preference=composition_text,
    )
    if not suffix_blocks:
        return body
    suffix = "\n".join(suffix_blocks)
    return f"{body}\n\n{suffix}" if body else suffix


def remove_storyboard_visual_suffix(
    prompt: str,
    *,
    style: Any = "",
    composition_preference: Any = "",
) -> str:
    """Remove exact storyboard-level visual blocks from a cell prompt."""
    suffix_blocks = []
    style_text = _normalize_multiline_text(style)
    composition_text = _normalize_multiline_text(composition_preference)
    if style_text:
        suffix_blocks.append(f"图片风格：{style_text}")
    if composition_text:
        suffix_blocks.append(f"构图倾向：{composition_text}")
    if suffix_blocks:
        prompt = _remove_exact_line_blocks(prompt, suffix_blocks)
    if not StoryboardFeatureFlags.COMPOSITION_PREFERENCE_SUFFIX_ENABLED:
        # 构图倾向已下线：清掉提示词里残留的「构图倾向：」块（含历史落库的老提示词）。
        prompt = _remove_composition_blocks(prompt)
    return str(prompt or "").rstrip()


def _remove_composition_blocks(text: Any) -> str:
    """删除提示词中的「构图倾向：」块。

    先按「构图倾向：<多行正文>」整块精确删除（_remove_exact_line_blocks 语义），
    再兜底删除剩余以「构图倾向：」开头的行——覆盖构图倾向正文被 LLM 改写、
    与世界字段不完全一致的情况。兜底会连带吸收构图正文的后续行，
    直到遇到下一个块标记行（其余提示词块标记均含「：」）。
    """
    normalized = _normalize_multiline_text(text)
    if not normalized or COMPOSITION_PREFIX not in normalized:
        return normalized
    lines = normalized.split("\n")
    kept: List[str] = []
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if stripped.startswith(COMPOSITION_PREFIX):
            index += 1
            while index < len(lines):
                nxt = lines[index]
                if not nxt.strip():
                    index += 1
                    continue
                if BLOCK_MARKER_COLON in nxt:
                    break
                index += 1
            continue
        kept.append(lines[index])
        index += 1
    return "\n".join(kept).rstrip()


def _normalize_multiline_text(value: Any) -> str:
    """Normalize textarea line endings without flattening its visual instructions."""
    return str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def _remove_exact_line_blocks(text: Any, blocks: Iterable[str]) -> str:
    """Remove complete, line-aligned blocks while preserving unrelated prompt lines."""
    lines = _normalize_multiline_text(text).split("\n")
    block_lines = [
        [line.strip() for line in block.split("\n")]
        for block in blocks
        if block
    ]
    kept_lines: List[str] = []
    index = 0
    while index < len(lines):
        matched_length = next(
            (
                len(candidate)
                for candidate in block_lines
                if [line.strip() for line in lines[index:index + len(candidate)]] == candidate
            ),
            0,
        )
        if matched_length:
            index += matched_length
            continue
        kept_lines.append(lines[index])
        index += 1
    return "\n".join(kept_lines).rstrip()


def reference_urls(items: List[Dict[str, str]]) -> List[str]:
    return [item["url"] for item in items if item.get("url")]


def _camera_values_match(left: Any, right: Any, tolerance: float) -> bool:
    if not isinstance(left, dict) or not isinstance(right, dict):
        return False
    for key in ("x", "y", "z"):
        try:
            if abs(float(left.get(key)) - float(right.get(key))) > tolerance:
                return False
        except (TypeError, ValueError):
            return False
    return True


def cameras_match(
    left: Any,
    right: Any,
    tolerance: float = SPATIAL_REFERENCE_CAMERA_TOLERANCE,
) -> bool:
    """两机位（{eye,target,fov}）是否在容差内一致（空间快照过期判定）。"""
    if not isinstance(left, dict) or not isinstance(right, dict):
        return False
    if not _camera_values_match(left.get("eye"), right.get("eye"), tolerance):
        return False
    if not _camera_values_match(left.get("target"), right.get("target"), tolerance):
        return False
    try:
        if abs(float(left.get("fov")) - float(right.get("fov"))) > tolerance:
            return False
    except (TypeError, ValueError):
        return False
    return True


THREE_SHOT_ACTOR_VISIBILITY_KEY = "three_shot_actor_visibility"


def resolve_three_shot_actor_visibility(prompt_json: Any, aspect: Any = None) -> Optional[Dict[str, bool]]:
    """读取前端截图时写入的真实角色视锥可见性（{角色名: bool}）。

    数据契约：``prompt_json.three_shot_actor_visibility = {camera, aspect,
    actors}``，与 ``three_shot_ref_image`` 同一次渲染产出。机位或画幅已经
    过期、元数据残缺时返回 None，调用方退回坐标投影，绝不沿用旧结果。
    """
    prompt = _as_dict(prompt_json)
    snapshot = prompt.get(THREE_SHOT_ACTOR_VISIBILITY_KEY)
    if not isinstance(snapshot, dict):
        return None
    code = prompt.get("three_scene_code")
    if isinstance(code, str) and code.strip():
        code_camera = extract_last_set_camera(code)
        if code_camera is not None and not cameras_match(snapshot.get("camera"), code_camera):
            return None
    if aspect is not None:
        try:
            snapshot_aspect = float(snapshot.get("aspect"))
            current_aspect = float(aspect)
        except (TypeError, ValueError):
            return None
        if snapshot_aspect <= 0 or current_aspect <= 0 or abs(snapshot_aspect - current_aspect) > 1e-6:
            return None
    actors = snapshot.get("actors")
    if not isinstance(actors, dict):
        return None
    visibility = {
        str(name): visible
        for name, visible in actors.items()
        if isinstance(visible, bool)
    }
    return visibility or None


_BASE36_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"


def hash_three_scene_code(code: Any) -> str:
    """与前端 hashThreeSceneCode 完全一致的 djb2（UTF-16 code unit）+ base36。

    输入必须是落库 prompt_json.three_scene_code 原字符串（前端 ensure 直接对它做哈希）。
    """
    text = str(code or "")
    h = 5381
    raw = text.encode("utf-16-le", errors="surrogatepass")
    for i in range(0, len(raw), 2):
        unit = raw[i] | (raw[i + 1] << 8)
        h = (h * 33 + unit) & 0xFFFFFFFF
    if h == 0:
        body = "0"
    else:
        chars = []
        value = h
        while value:
            value, rem = divmod(value, 36)
            chars.append(_BASE36_DIGITS[rem])
        body = "".join(reversed(chars))
    return "h" + body


def is_three_shot_ref_usable(
    prompt_json: Any,
    actor_colors_hash: Optional[str] = None,
) -> bool:
    """机位截图是否仍新鲜可用（生图与审查共用同一道新鲜度门）。

    必须同时满足：图 URL 与代码存在、capture_ver 为当前契约版本、代码 hash 与
    当前落库 three_scene_code 一致、截图记录的 actor_colors_hash 与后端当前
    颜色表 hash 一致（未传 actor_colors_hash 时至少要求非空）、visibility 中
    记录的机位与当前 setCamera 一致。任一不满足都视为不可用，杜绝旧色板/旧配色
    表截图与后端当前颜色身份行混搭。
    """
    prompt = _as_dict(prompt_json)
    code = str(prompt.get("three_scene_code") or "")
    url = str(prompt.get("three_shot_ref_image") or "").strip()
    if not code.strip() or not url:
        return False
    ver = prompt.get("three_shot_ref_capture_ver")
    if (
        isinstance(ver, bool)
        or not isinstance(ver, int)
        or ver != SpatialPromptConstants.THREE_SHOT_CAPTURE_VER
    ):
        return False
    if prompt.get("three_shot_ref_code_hash") != hash_three_scene_code(code):
        return False
    color_hash = prompt.get("three_shot_ref_actor_color_hash")
    if not isinstance(color_hash, str) or not color_hash:
        return False
    if actor_colors_hash is not None and (
        not isinstance(actor_colors_hash, str)
        or not actor_colors_hash
        or color_hash != actor_colors_hash
    ):
        return False
    snapshot = prompt.get(THREE_SHOT_ACTOR_VISIBILITY_KEY)
    saved_camera = snapshot.get("camera") if isinstance(snapshot, dict) else None
    current_camera = extract_last_set_camera(code)
    if saved_camera and current_camera and not cameras_match(saved_camera, current_camera):
        return False
    return True


def build_spatial_reference_item(prompt_json: Any) -> Optional[Dict[str, str]]:
    """从 prompt_json 解析可用的 3D 空间参考图（生图注入用）。

    数据契约：``prompt_json.spatial_reference_image = {url, camera, generated_at}``，
    由前端 3D 预览按本镜机位渲染上传后写入。过期防抖：快照记录的机位与
    ``three_scene_code`` 最后一次 setCamera 参数不一致（用户改过机位未重渲）
    时返回 None，不注入过期构图误导生图模型。
    """
    prompt = _as_dict(prompt_json)
    snapshot = prompt.get("spatial_reference_image")
    if not isinstance(snapshot, dict):
        return None
    url = str(snapshot.get("url") or "").strip()
    if not url:
        return None
    code = prompt.get("three_scene_code")
    if isinstance(code, str) and code.strip():
        code_camera = extract_last_set_camera(code)
        if code_camera is not None and not cameras_match(snapshot.get("camera"), code_camera):
            return None
    return {
        "type": SPATIAL_REFERENCE_LEGEND_TYPE,
        "name": "",
        "url": url,
        "source_type": SPATIAL_REFERENCE_SOURCE_TYPE,
    }


def has_spatial_reference_item(items: List[Dict[str, Any]]) -> bool:
    return any(item.get("source_type") == SPATIAL_REFERENCE_SOURCE_TYPE for item in items or [])


# 带本镜机位绿标的俯视鸟瞰图（2026-12-07 起全镜必传，不再限对面图镜）。
# 与 SPATIAL_REFERENCE_* 分键：两者同镜并存（3D构图截图=构图真源、鸟瞰=布局辅助），
# 复用 source_type 会被 generate_image 的 spatial 过滤误删。
SHOT_TOP_VIEW_SOURCE_TYPE = "shot_top_view"
SHOT_TOP_VIEW_LEGEND_TYPE = "3D俯视鸟瞰"


def build_shot_top_view_item(prompt_json: Any) -> Optional[Dict[str, str]]:
    """从 prompt_json 解析可用的带本镜机位绿标的俯视鸟瞰图（生图注入用）。

    数据契约：``prompt_json.shot_top_view_image = {url, camera, capture_ver, generated_at}``，
    由前端按 location 布景世界渲染鸟瞰、叠加本镜 setCamera 绿色机位标记与
    图例后上传写回（three_topview_capture.ensureShotTopViewUrl）。
    保鲜契约：capture_ver 必须为 SpatialPromptConstants.TOPVIEW_VER（色板/染色变更
    会升版本，避免旧色人偶鸟瞰与新截图同传），且快照 camera 与 ``three_scene_code``
    最后一次 setCamera 参数一致（用户改过机位未重渲则不注入）。
    """
    prompt = _as_dict(prompt_json)
    snapshot = prompt.get("shot_top_view_image")
    if not isinstance(snapshot, dict):
        return None
    url = str(snapshot.get("url") or "").strip()
    if not url:
        return None
    ver = snapshot.get("capture_ver")
    if (
        isinstance(ver, bool)
        or not isinstance(ver, int)
        or ver != SpatialPromptConstants.TOPVIEW_VER
    ):
        return None
    code = prompt.get("three_scene_code")
    if isinstance(code, str) and code.strip():
        code_camera = extract_last_set_camera(code)
        if code_camera is not None and not cameras_match(snapshot.get("camera"), code_camera):
            return None
    return {
        "type": SHOT_TOP_VIEW_LEGEND_TYPE,
        "name": "",
        "url": url,
        "source_type": SHOT_TOP_VIEW_SOURCE_TYPE,
    }


def has_shot_top_view_item(items: List[Dict[str, Any]]) -> bool:
    return any(item.get("source_type") == SHOT_TOP_VIEW_SOURCE_TYPE for item in items or [])


# 场景顶视图（由场景默认照片 AI 生成，替代默认照片作场景项参考）。
# source_type 与 location 分键：门状态/空间结构冲突剪枝只摘 location（写实照片），
# 顶视图是俯视布局图、没有平视视角的构图/门状态误导风险，必须活下来。
SCENE_PHOTO_TOPVIEW_SOURCE_TYPE = "scene_photo_top_view"
SCENE_PHOTO_TOPVIEW_LEGEND_TYPE = "场景顶视图"


def build_scene_photo_topview_item(
    location: Any,
    entry: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, str]]:
    """从 location 的顶视图条目构造参考图 item；不可用返回 None。

    ``entry`` 由调用方用 ``services.storyboard_spatial.find_usable_photo_topview``
    取（含源照片保鲜比对）；传 None 时直接返回 None——注入侧据此回退默认场景照片。
    """
    if not isinstance(entry, dict):
        return None
    url = str(entry.get("url") or "").strip()
    if not url:
        return None
    loc_name = ""
    if isinstance(location, dict):
        loc_name = str(location.get("name") or "").strip()
    return {
        "type": SCENE_PHOTO_TOPVIEW_LEGEND_TYPE,
        "name": loc_name,
        "url": url,
        "source_type": SCENE_PHOTO_TOPVIEW_SOURCE_TYPE,
    }


# 场景宽幅环境参考图（21:9 球面展开 equirectangular 风格）：叠加在顶视图之后，
# 只补陈设/材质/色调。source_type 独立，不与 location 或顶视图混用。
SCENE_WIDE_SOURCE_TYPE = StoryboardAutoGenerateConstants.SCENE_WIDE_SOURCE
SCENE_WIDE_LEGEND_TYPE = "场景宽幅环境图"


def build_scene_wide_item(
    location: Any,
    entry: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, str]]:
    """从 location 的宽幅环境图条目构造参考图 item；不可用返回 None。

    ``entry`` 由调用方用 ``services.storyboard_spatial.find_usable_scene_wide``
    取（含源照片保鲜比对）；传 None 或非 dict 时返回 None。
    """
    if not isinstance(entry, dict):
        return None
    url = str(entry.get("url") or "").strip()
    if not url:
        return None
    loc_name = ""
    if isinstance(location, dict):
        loc_name = str(location.get("name") or "").strip()
    elif location is not None:
        loc_name = str(getattr(location, "name", "") or "").strip()
    return {
        "type": SCENE_WIDE_LEGEND_TYPE,
        "name": loc_name,
        "url": url,
        "source_type": SCENE_WIDE_SOURCE_TYPE,
    }


# ===== 链上在画角色外观补充（3D 人偶照抄止血，2026-12-10 故事板144分镜19/25）=====
#
# 构图指令按「3D 空间是唯一标准」如实投影机位看得见的每个链上角色，画缘角色还带
# 「可见身体局部必须保留」；角色参考图却只按提示词【【名】】收集。前面镜头留在
# 链上、本镜描述没再提到的角色（分镜10 进门的男仆，分镜19 机位离他 0.4m）被要求
# 必须入画却没有任何外观依据，生图模型把 3D 截图里的人偶去色照抄成白色机器人。
# 生图时给这类角色补外观依据：有参考图的带图，没有的带角色库外观文本。


def _camera_distance(camera: Any, position: Any) -> Optional[float]:
    """角色站位到机位的水平距离（米）；机位或坐标不可用时返回 None。"""
    try:
        eye = (camera or {}).get("eye")
        return math.hypot(float(position[0]) - float(eye[0]), float(position[1]) - float(eye[2]))
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return None


def chain_frame_actors_to_supplement(
    directive: Any,
    chain_actors: Optional[Dict[Any, Any]],
    chain_camera: Optional[Dict[str, Any]],
    *,
    prompt_json: Optional[Dict[str, Any]] = None,
    video_prompt: str = "",
) -> List[Dict[str, Any]]:
    """构图指令判「在画」、画面文字却没提到的链上角色，按距机位由近到远。

    ``chain_actors`` / ``chain_camera`` 是 build_directive_for_scene 的第 2、3 个
    返回值。出画口径与指令文本一致：站位条目以「角色名 + 位于画面外 / 位于相机
    后方」开头的（指令用「、」「；」分隔条目，段头以「】」收尾）不算在画。按条目
    整词比对，不用正则反解名字——角色名里的「.」「・」或空格会把正则截断，出画
    角色被误判成在画就会让模型多画一个人；反过来，别的出画角色名字的后缀也不会
    被当成本角色出画。「提到」= 归一化后的角色名出现在画面描述或视频提示词里
    （带不带【【】】都算）：描述已经交代的人物不在补充范围，这类镜头的生图行为
    与此前完全一致。

    返回 ``[{"name": 链上角色名, "distance": 距机位米数或 None}]``，条数封顶
    THREE_CHAIN_ACTOR_SUPPLEMENT_MAX——贴机位的画缘人偶最容易被照抄，优先。
    """
    if not directive or not chain_actors:
        return []
    placements = re.split(r"[、；】]", str(directive))
    haystack = normalize_entity_name(_prompt_text(_as_dict(prompt_json), video_prompt))
    entries: List[Dict[str, Any]] = []
    for raw_name, position in chain_actors.items():
        name = str(raw_name or "").strip()
        key = normalize_entity_name(name)
        if not key or key in haystack:
            continue
        offscreen_marks = tuple(f"{name}{mark}" for mark in THREE_DIRECTIVE_OFFSCREEN_MARKS)
        if any(placement.startswith(offscreen_marks) for placement in placements):
            continue
        entries.append({"name": name, "distance": _camera_distance(chain_camera, position)})
    # sort 稳定：距离相同的保持链上顺序；测不出距离的排最后。
    entries.sort(key=lambda entry: (entry["distance"] is None, entry["distance"] or 0.0))
    return entries[:THREE_CHAIN_ACTOR_SUPPLEMENT_MAX]


def build_chain_actor_reference_item(
    prompt_json: Any,
    character: Optional[Dict[str, Any]],
    library_name: str,
) -> Optional[Dict[str, str]]:
    """链上在画角色的参考图项；没有可送出的站点图片时返回 None。

    选图规则与提示词点名角色一致（场景级选图 → 默认图 → 多图首张）。只收本站
    /upload/ 图片：生图提交口会整单拒绝非本站图片链接，补充不能让原本能出的图
    失败——外链/异常路径一律不带，改走外观文本。
    """
    if not library_name or not character:
        return None
    selected = select_reference_variant_for_asset(prompt_json, character, "character")
    url = str(selected.get("url") or "").strip()
    if not normalize_site_upload_image_url(url):
        return None
    variant_label = str(selected.get("label") or "")
    if variant_label == "默认":
        variant_label = ""
    label = f"角色：{library_name}" + (f"，{variant_label}" if variant_label else "")
    return {
        "type": "角色",
        "source_type": "character",
        "name": library_name,
        "variant_label": variant_label,
        "label": label,
        "url": url,
    }


def insert_chain_actor_reference_items(
    reference_items: List[Dict[str, Any]],
    items: Optional[Sequence[Dict[str, Any]]],
) -> None:
    """把补充角色参考图就地插进参考图清单。

    插入位：既有角色项之后、道具/场景项之前（图例顺序仍是「3D 构图 → 鸟瞰 →
    场景 → 角色 → 道具」）。与既有项同 URL 或同名的跳过：图例编号必须与实际
    送出的图片队列一一对应，重复 URL 会被去重丢图而留下错位图例。
    """
    if not items:
        return
    existing_urls = {str(item.get("url") or "") for item in reference_items}
    existing_keys = {
        (item.get("source_type"), str(item.get("name") or ""))
        for item in reference_items
    }
    insert_at = len(reference_items)
    last_character = -1
    for index, item in enumerate(reference_items):
        source_type = item.get("source_type")
        if source_type == "character":
            last_character = index
        elif source_type in ("prop", "location") and last_character < 0:
            insert_at = min(insert_at, index)
    if last_character >= 0:
        insert_at = last_character + 1
    for item in items:
        if not isinstance(item, dict) or not item.get("url"):
            continue
        url = str(item.get("url"))
        key = (item.get("source_type"), str(item.get("name") or ""))
        if url in existing_urls or key in existing_keys:
            continue
        existing_urls.add(url)
        existing_keys.add(key)
        reference_items.insert(insert_at, dict(item))
        insert_at += 1


def build_chain_actor_supplement_block(entries: Optional[Iterable[Dict[str, Any]]]) -> str:
    """把补充角色拼成一段提示词；没有可列的角色返回空串。

    每项 ``{"name", "appearance": 角色库外观文本（可空）, "has_reference": 是否
    已带参考图}``。外观文本压成一行并按 THREE_CHAIN_ACTOR_APPEARANCE_MAX_CHARS
    截断——角色库 appearance 是自由文本，可能带动作与手持物，段头已声明只取
    体貌与穿着。
    """
    lines: List[str] = []
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        appearance = " ".join(str(entry.get("appearance") or "").split()).rstrip("。．. ")
        if len(appearance) > THREE_CHAIN_ACTOR_APPEARANCE_MAX_CHARS:
            appearance = appearance[:THREE_CHAIN_ACTOR_APPEARANCE_MAX_CHARS].rstrip("，,、；;。 ") + "…"
        if appearance:
            lines.append(f"{name}：{appearance}。")
        elif entry.get("has_reference"):
            lines.append(f"{name}：{THREE_CHAIN_ACTOR_REFERENCE_NOTE}")
        else:
            lines.append(f"{name}。")
    if not lines:
        return ""
    return "\n".join([
        f"{THREE_CHAIN_ACTOR_SUPPLEMENT_MARKER}{THREE_CHAIN_ACTOR_SUPPLEMENT_HEADER}",
        *lines,
        THREE_CHAIN_ACTOR_SUPPLEMENT_TAIL,
    ])


def _strip_marked_block(text: str, marker: str) -> str:
    """删除以 ``marker`` 开头的行及其后续行，直到下一个空行。"""
    kept: List[str] = []
    in_block = False
    for line in text.split("\n"):
        if line.lstrip().startswith(marker):
            in_block = True
            continue
        if in_block:
            if not line.strip():
                in_block = False
            continue
        kept.append(line)
    return "\n".join(kept)


def append_chain_actor_supplement_block(prompt: str, block: str) -> str:
    """把补充段拼在提示词末尾；已带同一标记的旧段先整段剔除（幂等）。

    调用方回灌的提示词（UI 直填 / 宫格回退）可能带着上一次生成的旧补充段，
    站位或角色参考图变了以后，旧段落会与最新一份互相矛盾。
    """
    text = _strip_marked_block(str(prompt or ""), marker=THREE_CHAIN_ACTOR_SUPPLEMENT_MARKER)
    if not block:
        return text
    body = text.rstrip()
    return f"{body}\n\n{block}" if body else block


def has_scene_photo_topview_item(items: List[Dict[str, Any]]) -> bool:
    return any(
        item.get("source_type") == SCENE_PHOTO_TOPVIEW_SOURCE_TYPE for item in items or []
    )


def has_scene_wide_item(items: List[Dict[str, Any]]) -> bool:
    return any(
        item.get("source_type") == SCENE_WIDE_SOURCE_TYPE for item in items or []
    )


def _normalize_audio_urls(existing: Any) -> List[str]:
    """接受逗号拼接字符串或列表，归一为去空白、保序去重的 URL 列表。"""
    if not existing:
        return []
    raw = existing.split(",") if isinstance(existing, str) else existing
    return _dedupe_keep_order(str(url).strip() for url in raw if str(url or "").strip())


def extract_speaking_character_ids(dialogues: Any) -> set:
    """从分镜对话数据提取开口说话的角色 id 集合（text 非空才算台词）。

    H3 音色注入按台词说话人过滤的原料：scene_context['dialogues'] 来自
    storyboard_dialogue 表（character_id + text），前端结构化编辑保证台词
    与对话记录一致。text 为空的记录（占位/已清空）不算说话。
    """
    ids = set()
    for d in dialogues or []:
        if not isinstance(d, dict):
            continue
        if not str(d.get("text") or "").strip():
            continue
        try:
            cid = int(d.get("character_id"))
        except (TypeError, ValueError):
            continue
        ids.add(cid)
    return ids


def collect_character_voice_references(
    *,
    supports_voice_input: bool,
    characters: Optional[List[Dict[str, Any]]] = None,
    image_mode: str = "",
    existing_audio_urls: Any = None,
    max_audios: int = MAX_VOICE_REFERENCE_AUDIOS,
    speaking_character_ids: Optional[set] = None,
) -> Tuple[List[Dict[str, str]], str]:
    """收集参考生视频要注入的角色音色参考（default_voice 克隆源音频）。

    门控：multi_reference 模式 + 模型能力位 supports_voice_input，否则返回空。
    - 无 default_voice 的角色跳过；
    - 与已有参考音频（用户手动上传）按 URL 去重，音色排在其后；
    - 截断到 max_audios（MiniMax H3 LoadAudio 硬上限为 2）；
    - speaking_character_ids 非 None 时只收集开口说话的角色（H3 单人/少人说话
      镜头按台词过滤：不说话角色的音色上传后无声明目标，H3 会把它错误配对给
      画面中的可见人物或混入成片人声——线上 server8 分镜 2 事故）。None 表示
      不过滤（seedance 等链路维持现状）。

    Returns:
        (voice_items, prompt_note)：voice_items 为 [{"name", "url"}]，
        prompt_note 与参考图图例同构，例如
        "参考音频说明：音频1是角色：林月的音色样本，角色说话时请保持相同音色。"
    """
    if not supports_voice_input:
        return [], ""
    if str(image_mode or "").strip().lower() != "multi_reference":
        return [], ""

    existing_list = _normalize_audio_urls(existing_audio_urls)
    existing = set(existing_list)
    voice_items: List[Dict[str, str]] = []
    seen_urls = set(existing)
    for character in characters or []:
        url = str(character.get("default_voice") or "").strip() if isinstance(character, dict) else ""
        name = _clean_name(character.get("name")) if isinstance(character, dict) else ""
        if not url or url in seen_urls or not name:
            continue
        if speaking_character_ids is not None:
            try:
                character_id = int(character.get("id"))
            except (TypeError, ValueError):
                character_id = None
            if character_id not in speaking_character_ids:
                continue
        seen_urls.add(url)
        voice_items.append({"name": name, "url": url})
        if len(voice_items) >= max_audios:
            break

    if not voice_items:
        return [], ""
    # 序号按最终合并列表（已有音频在前、音色在后）中的实际位置：与音色 URL
    # 重复的已有音频不会重复出现在列表里，不计入前缀。
    voice_urls = {item["url"] for item in voice_items}
    prefix_count = sum(1 for url in existing_list if url not in voice_urls)
    note = build_voice_reference_note(voice_items, start_index=prefix_count + 1)
    return voice_items, note


def build_voice_reference_note(voice_items: List[Dict[str, str]], start_index: int = 1) -> str:
    if not voice_items:
        return ""
    parts = [
        f"音频{index}是角色：{_clean_name(item.get('name'))}的音色样本"
        for index, item in enumerate(voice_items, start=start_index)
        if _clean_name(item.get("name"))
    ]
    if not parts:
        return ""
    return "参考音频说明：" + "，".join(parts) + "，角色说话时请保持相同音色。"


def append_voice_reference_note(prompt: str, voice_items: List[Dict[str, str]], start_index: int = 1) -> str:
    """把音色说明追加到提示词尾部；已包含同一说明时幂等跳过。"""
    note = build_voice_reference_note(voice_items, start_index=start_index)
    if not note or note in str(prompt or ""):
        return str(prompt or "")
    return f"{str(prompt or '').rstrip()}\n\n{note}"


def build_voice_casting_note(characters: Optional[List[Dict[str, Any]]]) -> str:
    """把角色声学音色指纹（character.voice_desc）拼成「角色音色说明」提示词段。

    仅 MiniMax H3（KFRef / Ref2VA）调用——指纹是纯文本不占音频槽，随原文进入
    提示词优化，由优化 LLM 渲染为说话角色的声音描述；其他模型零变化。
    voice_desc 为空的角色跳过（存量角色未生成指纹时自然降级为无指纹注入）。
    不在此处过滤说话人：是否开口由优化 LLM 语义判断（has_dialogue / 说话人绑定），
    指令与模板明确「不说话的角色忽略其音色说明」。
    """
    parts: List[str] = []
    for character in characters or []:
        if not isinstance(character, dict):
            continue
        name = _clean_name(character.get("name"))
        desc = str(character.get("voice_desc") or "").strip()
        if not name or not desc:
            continue
        parts.append(f"{name}的音色特征：{desc}")
    if not parts:
        return ""
    # 指纹文本可能自带句号，拼接处避免出现「命令。。描述」双句号
    joined = "；".join(
        part if part.rstrip().endswith(("。", ".", "！", "？")) else part + "。"
        for part in parts
    )
    note = (
        H3_VOICE_CASTING_NOTE_MARKER
        + joined
        + "描述这些角色说话的声音时必须遵循对应音色特征。"
    )
    return note[:H3_VOICE_CASTING_NOTE_MAX_CHARS]


def append_voice_casting_note(prompt: str, note: str) -> str:
    """把「角色音色说明」追加到提示词尾部；空说明或已包含时幂等跳过。"""
    note = str(note or "").strip()
    if not note or note in str(prompt or ""):
        return str(prompt or "")
    return f"{str(prompt or '').rstrip()}\n\n{note}"
