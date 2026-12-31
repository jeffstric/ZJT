"""可灵 4.5 Preview 镜头提示词构建、素材引用校验与失败回退。"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Union

from config.constant import (
    KLING_MULTI_REFERENCE_NO_FRAME_GUARD,
    KLING_PROMPT_MODE_FIRST_LAST,
    KLING_PROMPT_MODE_MULTI_REFERENCE,
    KLING_PROMPT_MODE_TEXT,
)

_IMAGE_REF_RE = re.compile(r"@image_(\d+)(?![A-Za-z0-9_])", re.IGNORECASE)
_FENCE_RE = re.compile(r"^```(?:\w+)?\s*|\s*```$", re.MULTILINE)
_MULTI_REFERENCE_FRAME_BINDING_RE = re.compile(
    r"(?:起始|开场)画面(?:为|是|以)?\s*@image_\d+"
    r"|@image_\d+\s*(?:作为|为|是)\s*(?:视频)?首帧",
    re.IGNORECASE,
)

_SYSTEM_PROMPT = (
    "你是可灵 4.5 Preview 的镜头提示词改写器。把用户原文改写为可直接提交给视频模型的"
    "镜头生成提示词，依次交代视觉风格与场景、主体外观和身份一致性、主体动作、镜头运动、"
    "光影连续性、物理真实感及需要避免的突变或畸形。保留原文的创意、人物、事件、台词、"
    "画面文字、时长和运镜要求，不得新增人物、对白、事件或镜头。描述使用原文语言；"
    "台词、歌词、专名和画面可见文字逐字保留。素材引用只能使用用户提供的 @image_N，"
    "不得创造、删除或调换素材编号。只输出最终提示词，不要解释、标题、JSON 或 Markdown 围栏。"
)


def _media_paths(value: Any) -> List[str]:
    if not value:
        return []
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list):
                value = parsed
            else:
                value = value.split(",")
        except (json.JSONDecodeError, TypeError):
            value = value.split(",")
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item or "").strip()]


def _parse_extra_config(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw:
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except (json.JSONDecodeError, TypeError):
            return {}
    return {}


def _extra_config(ai_tool: Any) -> Dict[str, Any]:
    return _parse_extra_config(getattr(ai_tool, "extra_config", None))


def kling_prompt_image_urls(ai_tool: Any) -> List[str]:
    """返回与可灵驱动实际上传顺序一致的图片列表。"""
    config = _extra_config(ai_tool)
    image_mode = str(config.get("image_mode") or "first_last_frame")
    if image_mode == "multi_reference":
        references = list(dict.fromkeys(_media_paths(getattr(ai_tool, "reference_images", None))))
        references.extend(
            url for url in _media_paths(getattr(ai_tool, "image_path", None))
            if url not in references
        )
        return references
    return _media_paths(getattr(ai_tool, "image_path", None))[:2]


def build_kling_prompt_context(ai_tool: Any) -> Dict[str, Any]:
    """按最终提交顺序声明素材 ID；首尾帧与多参考图使用同一套 image_N 编号。"""
    config = _extra_config(ai_tool)
    image_mode = str(config.get("image_mode") or "first_last_frame")
    images = kling_prompt_image_urls(ai_tool)
    if image_mode == "multi_reference" and images:
        ids = [f"image_{index}" for index in range(1, len(images) + 1)]
        return {
            "mode": KLING_PROMPT_MODE_MULTI_REFERENCE,
            "reference_ids": ids,
            "has_last_frame": False,
        }

    if images:
        ids = ["image_1"] + (["image_2"] if len(images) > 1 else [])
        return {
            "mode": KLING_PROMPT_MODE_FIRST_LAST,
            "reference_ids": ids,
            "has_last_frame": len(ids) == 2,
        }
    return {"mode": KLING_PROMPT_MODE_TEXT, "reference_ids": [], "has_last_frame": False}


def strip_kling_prompt_fences(text: Any) -> str:
    cleaned = str(text or "").strip()
    if cleaned.startswith("```"):
        cleaned = _FENCE_RE.sub("", cleaned).strip()
    return cleaned


def _required_reference_ids(context: Dict[str, Any]) -> List[str]:
    return [str(item) for item in (context.get("reference_ids") or []) if str(item)]


def validate_kling_prompt_references(prompt: Any, context: Dict[str, Any]) -> bool:
    """所有实际素材都必须被引用，且不得出现超出本次素材范围的 image_N。"""
    text = strip_kling_prompt_fences(prompt)
    if not text:
        return False
    required = _required_reference_ids(context)
    actual = [f"image_{match}" for match in _IMAGE_REF_RE.findall(text)]
    allowed = set(required)
    if any(reference not in allowed for reference in actual):
        return False
    return all(reference in actual for reference in required)


def validate_kling_optimized_prompt(prompt: Any, context: Dict[str, Any]) -> bool:
    text = strip_kling_prompt_fences(prompt)
    if not validate_kling_prompt_references(text, context):
        return False
    if context.get("mode") == KLING_PROMPT_MODE_FIRST_LAST:
        if "@image_1 是首帧" not in text:
            return False
        if context.get("has_last_frame") and "@image_2 是尾帧" not in text:
            return False
    if context.get("mode") == KLING_PROMPT_MODE_MULTI_REFERENCE:
        if "【参考素材】" not in text or "【镜头与动作】" not in text:
            return False
        if KLING_MULTI_REFERENCE_NO_FRAME_GUARD not in text:
            return False
        if _MULTI_REFERENCE_FRAME_BINDING_RE.search(text):
            return False
    return True


def build_kling_fallback_prompt(original_prompt: Any, context: Dict[str, Any]) -> str:
    """LLM 不可用时的确定性官方风格模板，仍保留用户原文和全部素材绑定。"""
    original = strip_kling_prompt_fences(original_prompt)
    allowed = set(_required_reference_ids(context))
    invalid = sorted({
        match for match in _IMAGE_REF_RE.findall(original)
        if f"image_{match}" not in allowed
    }, key=int)
    if invalid:
        raise ValueError(f"提示词引用了不存在的素材: {', '.join('@image_' + item for item in invalid)}")
    original = _IMAGE_REF_RE.sub(lambda match: f"@image_{match.group(1)}", original)

    mode = context.get("mode")
    if mode == KLING_PROMPT_MODE_FIRST_LAST:
        if context.get("has_last_frame"):
            lead = (
                "@image_1 是首帧，@image_2 是尾帧。以 @image_1 中的主体、构图、场景和光线作为起始画面，"
                "保持人物身份、外观、服装、配饰与道具一致，自然流畅地过渡到 @image_2 展示的最终姿势和场景。"
            )
            tail = "确保首尾帧无缝衔接，动作、表情、光影和场景保持连续，镜头运动平滑；避免突兀切镜、肢体变形和不自然动作。"
        else:
            lead = (
                "@image_1 是首帧。以 @image_1 的画面作为视频起点，保持主体身份、外观、服装、"
                "场景构图与光线一致，动作从首帧姿态自然延展。"
            )
            tail = "主体动作流畅，镜头运动平滑，光影与场景保持连续，符合物理真实感；避免突兀切镜、主体突变和肢体畸形。"
    elif mode == KLING_PROMPT_MODE_MULTI_REFERENCE:
        ids = _required_reference_ids(context)
        references = "、".join(f"@{item}" for item in ids)
        lead = (
            f"【参考素材】{references}。每个素材引用只指向相同 ID 的图片，"
            "保持所引用人物、物体、场景和画风的外观与身份一致，不得交换素材对应关系。"
            f"{KLING_MULTI_REFERENCE_NO_FRAME_GUARD}"
            "视频从主体在目标场景中自然运动的连续画面开始，不展示参考图原图、白底或角色设定图排版。"
        )
        tail = "主体动作自然，运镜符合原文要求，时空、光影和物理运动保持连续；避免素材串位、主体突变、突兀切镜和肢体畸形。"
    else:
        lead = "以连贯的镜头呈现以下创意，明确视觉风格、场景、主体动作、镜头运动和光影变化。"
        tail = "保持原文的人物、事件、台词、画面文字与运镜要求，不新增人物或事件；动作和光影连续，符合物理真实感，避免突兀切镜与主体畸形。"

    if mode == KLING_PROMPT_MODE_MULTI_REFERENCE:
        action = original or "根据已提供的参考素材生成主体在目标场景中自然运动的连续视频。"
        return f"{lead}\n【镜头与动作】{action}\n{tail}"

    body = f"原始创意与动作要求：{original}" if original else "根据已提供的画面素材生成自然、连贯的视频。"
    return f"{lead}\n{body}\n{tail}"


def prepare_kling_prompt(
    prompt: Any,
    context: Dict[str, Any],
    *,
    optimized: bool = False,
    original_prompt: Optional[str] = None,
) -> str:
    cleaned = strip_kling_prompt_fences(prompt)
    if optimized and validate_kling_optimized_prompt(cleaned, context):
        return cleaned
    fallback_source = original_prompt if original_prompt is not None else cleaned
    return build_kling_fallback_prompt(fallback_source, context)


def build_kling_optimize_user_content(
    original_prompt: str,
    duration: float,
    context: Dict[str, Any],
    image_data_urls: Optional[List[str]] = None,
) -> Union[str, List[Dict[str, Any]]]:
    mode = context.get("mode")
    ids = _required_reference_ids(context)
    if mode == KLING_PROMPT_MODE_FIRST_LAST:
        material_rule = "@image_1 是首帧"
        if context.get("has_last_frame"):
            material_rule += "，@image_2 是尾帧；这两个精确短句必须原样出现在结果中。"
        else:
            material_rule += "；这个精确短句必须原样出现在结果中。"
        material_rule += "首帧是视频起点，尾帧存在时是视频终点，不得把两者写成普通外观参考。"
    elif mode == KLING_PROMPT_MODE_MULTI_REFERENCE:
        material_rule = (
            "可用参考素材依次为 " + "、".join(f"@{item}" for item in ids) + "。"
            "每个素材都必须在正文中至少引用一次，并说明其中需要保持的主体、物体、场景或画风；"
            "不得引用未提供的编号。输出采用官方示例的两段结构：【参考素材】逐项说明图片中的"
            "主体、车辆、场景或道具及其外观；【镜头与动作】按目标时长描述连续镜头、人物动作、"
            "台词与运镜。以下约束短句必须原样出现在结果中："
            f"{KLING_MULTI_REFERENCE_NO_FRAME_GUARD}"
            "视频开场必须直接呈现主体在目标场景中的连续画面，不得展示参考图原图、白底、"
            "角色设定图排版、拼图或分屏，也不得把任何 @image_N 描述为首帧或起始画面。"
        )
    else:
        material_rule = "本任务没有图片素材，结果不得出现任何 @image_N 引用。"

    images = [str(url) for url in (image_data_urls or []) if str(url).startswith("data:image/")]
    image_rule = ""
    if images:
        image_rule = (
            f"\n本消息按顺序附上 {len(images)} 张图片，与上述 @image_N 编号一一对应。"
            "主体外观必须以图片实际内容为准；文字与图片冲突时，图片决定外观，文字只提供动作和叙事意图。"
        )
    body = original_prompt.strip() or "(原文为空，可依据所附首帧描述自然动作，不得编造具体人物身份或事件)"
    shot_requirements = "整体视觉风格、主体动作"
    if mode != KLING_PROMPT_MODE_MULTI_REFERENCE:
        shot_requirements = "整体视觉风格、起始画面、主体动作"
    text = (
        "请将下面的原始提示词改写为可灵 4.5 Preview 官方示例风格的镜头生成提示词。\n"
        f"目标视频时长为 {float(duration or 5):g} 秒，但不要在结果中重复声明分辨率或修改时长。\n"
        f"素材硬约束：{material_rule}{image_rule}\n"
        f"结果需涵盖{shot_requirements}、镜头运动、光影与场景连续性、物理真实感，"
        "以及避免突兀切换、身份漂移和肢体畸形等约束。保留原文已有要求，不得用通用描述替换具体细节。\n\n"
        f"原始提示词：\n{body}\n"
    )
    if not images:
        return text
    parts: List[Dict[str, Any]] = [{"type": "text", "text": text}]
    parts.extend({"type": "image_url", "image_url": {"url": url}} for url in images)
    return parts


def merge_kling_prompt_extra_config(
    extra_config: Any,
    *,
    original_prompt: str,
    optimized_prompt: str,
    context: Dict[str, Any],
    fallback: bool,
    used_reference_images: int,
) -> str:
    data = _parse_extra_config(extra_config)
    if not data.get("original_prompt"):
        data["original_prompt"] = original_prompt
    data["kling_prompt_optimize"] = {
        "original_prompt": original_prompt,
        "optimized_prompt": optimized_prompt,
        "context": context,
        "fallback": bool(fallback),
        "used_reference_images": used_reference_images,
    }
    return json.dumps(data, ensure_ascii=False)


KLING_PROMPT_SYSTEM_PROMPT = _SYSTEM_PROMPT
