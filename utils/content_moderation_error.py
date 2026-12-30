"""
内容审核 / 违禁内容错误识别与友好提示（方案 A）

将上游供应商返回的英文 code/message 识别为审核类错误，并生成可写入
ai_tools.message、经 /api/get-status 的 reason 展示的中文文案。

设计文档：docs/image/content_moderation_error_design.md
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple


SOURCE_PROMPT = "prompt"
SOURCE_REFERENCE_IMAGE = "reference_image"
SOURCE_REFERENCE_VIDEO = "reference_video"
SOURCE_OUTPUT = "output"
SOURCE_COPYRIGHT = "copyright"
SOURCE_GENERAL = "general"

FRIENDLY_PREFIX = "内容审核未通过"

# 网关（TopenRouter 等）把上游错误码加了 upstream_ 前缀后原样透传
# （如 upstream_InputVideoSensitiveContentDetected.PolicyViolation），
# 分类前必须剥掉，否则精确表匹配与来源推断都会退化。
_UPSTREAM_CODE_PREFIXES = ("upstream_", "upstream:", "upstream.")

_ERROR_CODE_SOURCE = {
    "moderation_blocked": SOURCE_GENERAL,
    "invalid_prompt": SOURCE_PROMPT,
    "content_filter": SOURCE_GENERAL,
    "content_policy_violation": SOURCE_GENERAL,
    "content_policy": SOURCE_GENERAL,
    "inputtextsensitivecontentdetected": SOURCE_PROMPT,
    "inputimagesensitivecontentdetected": SOURCE_REFERENCE_IMAGE,
    "inputvideosensitivecontentdetected": SOURCE_REFERENCE_VIDEO,
    "outputtextsensitivecontentdetected": SOURCE_OUTPUT,
    "outputimagesensitivecontentdetected": SOURCE_OUTPUT,
    "outputvideosensitivecontentdetected": SOURCE_OUTPUT,
    "outputaudiosensitivecontentdetected": SOURCE_OUTPUT,
    "sensitivecontentdetected": SOURCE_GENERAL,
    "textsensitivecontentdetected": SOURCE_PROMPT,
    "imagesensitivecontentdetected": SOURCE_REFERENCE_IMAGE,
}

_GEMINI_BLOCK_REASONS = {
    "image_safety": (SOURCE_OUTPUT, ["safety"]),
    "image_prohibited_content": (SOURCE_PROMPT, ["prohibited"]),
    "prohibited_content": (SOURCE_PROMPT, ["prohibited"]),
    "image_other": (SOURCE_COPYRIGHT, ["copyright"]),
    "image_recitation": (SOURCE_COPYRIGHT, ["copyright"]),
    "recitation": (SOURCE_COPYRIGHT, ["copyright"]),
}

_SAFETY_VIOLATION_LABELS = {
    "violence": "暴力",
    "sexual": "色情",
    "self_harm": "自残",
    "self-harm": "自残",
    "hate": "仇恨",
    "harassment": "骚扰",
    "illegal": "违法",
    "drugs": "毒品",
    "weapon": "武器",
    "weapons": "武器",
    "child": "未成年人相关",
    "political": "政治敏感",
    "safety": "安全策略",
    "prohibited": "违禁内容",
    "copyright": "版权/商标",
    "trademark": "版权/商标",
}

_MESSAGE_SOURCE_HINTS = (
    (SOURCE_COPYRIGHT, (
        "copyright",
        "trademark",
        "image_other",
        "image_recitation",
        "recitation",
        "版权",
        "商标",
    )),
    (SOURCE_OUTPUT, (
        "output image",
        "outputimage",
        "output video",
        "outputvideo",
        "output text",
        "output audio",
        "outputaudio",
        "generated image was blocked",
        "generated image contains",
        "generated image",
        "generated audio",
        "output may contain",
        "image_safety",
        "生成结果",
        "输出图片",
        "输出图像",
        "输出音频",
    )),
    (SOURCE_REFERENCE_VIDEO, (
        "input video",
        "inputvideo",
        "reference video",
        "video sensitive",
        "参考视频",
        "输入视频",
        "输入影片",
    )),
    (SOURCE_REFERENCE_IMAGE, (
        "input image",
        "inputimage",
        "reference image",
        "image sensitive",
        "green net check rejected image",
        "rejected image (input)",
        "参考图",
        "输入图片",
        "输入图像",
    )),
    (SOURCE_PROMPT, (
        "invalid_prompt",
        "input text",
        "inputtext",
        "modify your prompt",
        "please modify your prompt",
        "text sensitive",
        "text risk",
        "image_prohibited",
        "prohibited content",
        "prohibited material",
        # Gemini duomi 输入侧拒绝话术（2026-08 日志样本）
        "sensitive_words",
        "considered unsafe",
        "candidate stopped before producing",
        "文本",
        "提示词",
    )),
)

_MODERATION_MESSAGE_MARKERS = (
    "safety system",
    "safety_violations",
    "safety policy",
    "moderation_blocked",
    "moderation",
    "content policy",
    "content_filter",
    "sensitive content",
    "sensitive information",
    "sensitivecontent",
    # Gemini duomi / Grok 渠道原始话术（2026-08 日志样本）
    "sensitive_words",
    "unsafe",
    "content security",
    "gemini blocked",
    "candidate stopped before producing",
    "rejected by the safety",
    "datainspectionfailed",
    "green net check",
    "image generation blocked",
    "generation blocked",
    "generation was stopped",
    "blocked due to",
    "prohibited content",
    "prohibited material",
    "copyright",
    "trademark",
    "image_safety",
    "image_other",
    "image_prohibited",
    "policy violation",
    "violat",
    "内容安全",
    "内容审核",
    "敏感内容",
    "敏感信息",
    "违禁",
    "违规内容",
    "审核未通过",
    "审核不通过",
    "版权",
    "商标",
)

_SOURCE_HINT_MESSAGES = {
    SOURCE_PROMPT: f"{FRIENDLY_PREFIX}：提示词包含敏感/违禁内容，请修改提示词后重试",
    SOURCE_REFERENCE_IMAGE: f"{FRIENDLY_PREFIX}：参考图片包含敏感内容，请更换参考图后重试",
    SOURCE_REFERENCE_VIDEO: f"{FRIENDLY_PREFIX}：参考视频包含敏感内容，请更换参考视频后重试",
    SOURCE_OUTPUT: f"{FRIENDLY_PREFIX}：生成结果可能包含敏感内容，请调整提示词或参考图后重试",
    SOURCE_COPYRIGHT: f"{FRIENDLY_PREFIX}（版权/商标）：提示词或参考内容可能涉及受保护形象/标识，请修改后重试",
    SOURCE_GENERAL: f"{FRIENDLY_PREFIX}：请求被安全系统拦截，请检查提示词和参考图后重试",
}

# 输入参考视频版权限制专属文案（与前端 web/js/content_violation.js
# SOURCE_MESSAGES.video_copyright 对齐）：Seedance 等视频模型对输入视频做
# 版权风控（InputVideoSensitiveContentDetected.PolicyViolation），真实原因
# 是"参考视频疑似影视/他人作品"，给"换参考图"的提示会误导用户。
_INPUT_VIDEO_COPYRIGHT_MESSAGE = (
    f"{FRIENDLY_PREFIX}（参考视频版权）：参考视频可能涉及受版权保护的影视/动漫/他人作品，"
    "请更换参考视频或去掉参考视频后重试"
)

# 输出音频版权限制专属文案（与前端 web/js/content_violation.js SOURCE_MESSAGES 对齐）
_OUTPUT_AUDIO_COPYRIGHT_MESSAGE = (
    f"{FRIENDLY_PREFIX}（音频版权）：生成的音频可能涉及受版权保护的录音或音乐，"
    "请更换参考音频/视频或调整配乐描述后重试"
)


def _is_output_audio_copyright(code: str, message: str) -> bool:
    """识别"输出音频 + 版权限制"组合错误（音频生成模型特有）。"""
    text = f"{_normalize_code(code)} {_normalize_code(message)}".lower().replace(" ", "")
    has_output_audio = "outputaudio" in text or "generatedaudio" in text
    has_copyright = (
        "copyright" in text
        or "trademark" in text
        or "版权" in text
        or "商标" in text
    )
    return has_output_audio and has_copyright


def _is_input_video_copyright(code: str, message: str) -> bool:
    """识别"输入参考视频 + 版权限制"组合错误（Seedance 等视频模型特有）。

    上游原文示例（火山方舟经 TopenRouter 中转）：
        upstream_InputVideoSensitiveContentDetected.PolicyViolation
        The request failed because the input video 'content[3]'
        may be related to copyright restrictions.
    """
    text = f"{_normalize_code(code)} {_normalize_code(message)}".lower().replace(" ", "")
    has_input_video = (
        "inputvideo" in text
        or "referencevideo" in text
        or "input video" in text
        or "参考视频" in text
        or "输入视频" in text
    )
    has_copyright = (
        "copyright" in text
        or "trademark" in text
        or "版权" in text
        or "商标" in text
    )
    return has_input_video and has_copyright


def _strip_upstream_prefix(code: str) -> str:
    """剥掉网关加的上游错误码前缀（upstream_/upstream:/upstream.）。"""
    text = _normalize_code(code)
    lowered = text.lower()
    for prefix in _UPSTREAM_CODE_PREFIXES:
        if lowered.startswith(prefix):
            return text[len(prefix):]
    return text


_SAFETY_VIOLATIONS_RE = re.compile(
    r"safety_violations\s*=\s*\[([^\]]*)\]",
    re.IGNORECASE,
)
_GEMINI_BLOCK_RE = re.compile(
    r"(?:Gemini\s+)?image\s+generation\s+blocked\s*\[([^\]]+)\]",
    re.IGNORECASE,
)
_API_ERROR_CODE_RE = re.compile(
    r"API\s*错误\s*\[([^\]]+)\]",
    re.IGNORECASE,
)
_CODE_IN_TEXT_RE = re.compile(
    r"\b(moderation_blocked|invalid_prompt|content_filter|"
    r"channel:image_generation_failed|"
    r"DataInspectionFailed|"
    r"OutputImageSensitiveContentDetected|InputImageSensitiveContentDetected|"
    r"InputVideoSensitiveContentDetected|"
    r"OutputVideoSensitiveContentDetected|"
    r"InputTextSensitiveContentDetected|OutputTextSensitiveContentDetected|"
    r"OutputAudioSensitiveContentDetected|"
    r"SensitiveContentDetected|"
    r"IMAGE_SAFETY|IMAGE_OTHER|IMAGE_PROHIBITED_CONTENT|PROHIBITED_CONTENT)\b",
    re.IGNORECASE,
)


def _normalize_code(code: Any) -> str:
    if code is None:
        return ""
    return str(code).strip()


def _code_key(code: str) -> str:
    return (
        code.strip()
        .lower()
        .replace(" ", "")
        .replace("_", "")
        .replace("-", "")
        .replace(":", "")
    )


def is_content_moderation_user_message(message: Optional[str]) -> bool:
    """判断字符串是否为本模块生成的友好审核文案（驱动 USER 分支放行用）。"""
    if not message or not isinstance(message, str):
        return False
    return message.startswith(FRIENDLY_PREFIX)


def _infer_source_from_code(code: str) -> Optional[str]:
    if not code:
        return None
    code = _strip_upstream_prefix(code)
    raw_key = code.strip().lower()
    if raw_key in _ERROR_CODE_SOURCE:
        return _ERROR_CODE_SOURCE[raw_key]
    compact = _code_key(code)
    for known, source in _ERROR_CODE_SOURCE.items():
        if _code_key(known) == compact:
            return source
    if "input" in compact and "text" in compact:
        return SOURCE_PROMPT
    if "input" in compact and "video" in compact:
        return SOURCE_REFERENCE_VIDEO
    if "input" in compact and "image" in compact:
        return SOURCE_REFERENCE_IMAGE
    if "output" in compact and ("image" in compact or "video" in compact or "text" in compact or "audio" in compact):
        return SOURCE_OUTPUT
    if "prompt" in compact:
        return SOURCE_PROMPT
    if "moderation" in compact or "sensitive" in compact or "contentfilter" in compact:
        return SOURCE_GENERAL
    return None


def parse_gemini_block_reason(message: str) -> Optional[str]:
    if not message:
        return None
    match = _GEMINI_BLOCK_RE.search(message)
    if not match:
        return None
    return match.group(1).strip()


def _infer_source_from_message(message: str) -> Optional[str]:
    if not message:
        return None
    lower = message.lower()

    gemini_reason = parse_gemini_block_reason(message)
    if gemini_reason:
        mapped = _GEMINI_BLOCK_REASONS.get(gemini_reason.lower())
        if mapped:
            source, _ = mapped
            if source == SOURCE_COPYRIGHT or "copyright" in lower or "trademark" in lower:
                return SOURCE_COPYRIGHT if (
                    source == SOURCE_COPYRIGHT
                    or "copyright" in lower
                    or "trademark" in lower
                ) else source
            return source

    for source, hints in _MESSAGE_SOURCE_HINTS:
        for hint in hints:
            if hint.lower() in lower:
                return source
    return None


def _is_moderation_message(message: str) -> bool:
    if not message:
        return False
    lower = message.lower()
    return any(marker in lower for marker in _MODERATION_MESSAGE_MARKERS)


def parse_safety_violations(message: str) -> List[str]:
    if not message:
        return []
    parts: List[str] = []
    match = _SAFETY_VIOLATIONS_RE.search(message)
    if match:
        raw = match.group(1).strip()
        if raw:
            for item in raw.split(","):
                token = item.strip().strip("\"'").lower()
                if token:
                    parts.append(token)

    gemini_reason = parse_gemini_block_reason(message)
    if gemini_reason:
        mapped = _GEMINI_BLOCK_REASONS.get(gemini_reason.lower())
        if mapped:
            _, tags = mapped
            parts.extend(tags)
        lower = message.lower()
        if ("copyright" in lower or "trademark" in lower) and "copyright" not in parts:
            parts.append("copyright")

    seen = set()
    ordered: List[str] = []
    for p in parts:
        if p not in seen:
            seen.add(p)
            ordered.append(p)
    return ordered


def _format_violation_labels(violations: list) -> str:
    labels = [_SAFETY_VIOLATION_LABELS.get(v, v) for v in violations]
    seen = set()
    ordered = []
    for label in labels:
        if label not in seen:
            seen.add(label)
            ordered.append(label)
    return "、".join(ordered)


def _source_action_hint(source: str) -> str:
    if source == SOURCE_PROMPT:
        return "提示词包含敏感/违禁内容，请修改提示词后重试"
    if source == SOURCE_REFERENCE_IMAGE:
        return "参考图片包含敏感内容，请更换参考图后重试"
    if source == SOURCE_REFERENCE_VIDEO:
        return "参考视频包含敏感/受版权保护内容，请更换参考视频后重试"
    if source == SOURCE_OUTPUT:
        return "生成结果可能包含敏感内容，请调整提示词或参考图后重试"
    if source == SOURCE_COPYRIGHT:
        return "提示词或参考内容可能涉及受保护形象/标识，请修改后重试"
    return "请检查提示词和参考图后重试"


def classify_content_moderation(
    error_code: Any = None,
    error_message: Any = None,
    error_type: Any = None,
) -> Optional[Dict[str, Any]]:
    """
    判断是否为内容审核错误并分类。

    Returns:
        None 或 {
            "source", "violations", "error_code", "friendly_message"
        }
    """
    code = _normalize_code(error_code)
    message = _normalize_code(error_message)
    err_type = _normalize_code(error_type).lower()

    source = _infer_source_from_code(code)
    is_moderation = source is not None

    if not is_moderation and err_type in (
        "image_generation_user_error",
        "content_policy_violation",
        "moderation_error",
        "channel_error",
    ):
        if err_type in ("channel_error", "image_generation_user_error"):
            # image_generation_user_error 是 OpenAI 系"用户错误"总桶，既包含内容审核
            # 拦截，也包含参数错误（invalid size/param、GIF 帧表超像素预算等），
            # 仅消息特征确实像审核时才按内容审核处理（事故：openlux GIF 9 帧帧表
            # 3072x3072 超预算 400 被误报为"内容审核未通过"）；
            # content_policy_violation / moderation_error 类型名本身即审核语义，维持直接判定
            is_moderation = _is_moderation_message(message)
        else:
            is_moderation = True

    if not is_moderation and _is_moderation_message(message):
        is_moderation = True

    if not is_moderation and "image_generation_failed" in code.lower():
        is_moderation = _is_moderation_message(message)

    if not is_moderation:
        return None

    msg_source = _infer_source_from_message(message)
    if source in (None, SOURCE_GENERAL) and msg_source:
        source = msg_source
    elif source is None:
        source = SOURCE_GENERAL

    if code.lower() == "invalid_prompt":
        source = SOURCE_PROMPT

    if message and ("copyright" in message.lower() or "trademark" in message.lower()):
        if parse_gemini_block_reason(message) or source in (SOURCE_COPYRIGHT, SOURCE_REFERENCE_VIDEO):
            source = SOURCE_COPYRIGHT

    violations = parse_safety_violations(message)

    # 音频版权细分（2026-11-11）：Seedance 2.5 等带音频生成模型的
    # OutputAudioSensitiveContentDetected.PolicyViolation——AI 把参考素材中的
    # 版权音乐复刻进了输出音频被拦。通用版权文案（"提示词或参考内容…请修改
    # 提示词"）会误导用户去改提示词，实际应更换参考音频/视频，故单独成文案。
    if _is_output_audio_copyright(code, message):
        return {
            "source": SOURCE_COPYRIGHT,
            "violations": violations or ["音频版权"],
            "error_code": code,
            "friendly_message": _OUTPUT_AUDIO_COPYRIGHT_MESSAGE,
        }

    # 输入参考视频版权细分（2026-12-01）：Seedance 2.0/2.5 对输入视频做版权
    # 风控（InputVideoSensitiveContentDetected.PolicyViolation；TopenRouter 等
    # 网关透传时带 upstream_ 前缀），真实原因是参考视频疑似影视/动漫/他人作品。
    # 若沿用 reference_image 文案会提示"更换参考图"，用户换图无效 → 单独成文案。
    if _is_input_video_copyright(code, message):
        return {
            "source": SOURCE_COPYRIGHT,
            "violations": violations or ["版权/商标"],
            "error_code": code,
            "friendly_message": _INPUT_VIDEO_COPYRIGHT_MESSAGE,
        }

    if source == SOURCE_COPYRIGHT:
        friendly = _SOURCE_HINT_MESSAGES[SOURCE_COPYRIGHT]
    else:
        friendly = _SOURCE_HINT_MESSAGES.get(source, _SOURCE_HINT_MESSAGES[SOURCE_GENERAL])
        if violations:
            labels = _format_violation_labels(violations)
            if labels:
                friendly = f"{FRIENDLY_PREFIX}（{labels}）：{_source_action_hint(source)}"

    if "datainspectionfailed" in _code_key(code):
        friendly = f"{friendly}（错误码：{code}）"

    return {
        "source": source,
        "violations": violations,
        "error_code": code,
        "friendly_message": friendly,
    }


def format_user_facing_moderation_error(
    error_code: Any = None,
    error_message: Any = None,
    error_type: Any = None,
) -> Optional[str]:
    info = classify_content_moderation(
        error_code=error_code,
        error_message=error_message,
        error_type=error_type,
    )
    if not info:
        return None
    return info["friendly_message"]


def extract_api_error_fields(error_payload: Any) -> Tuple[str, str, str]:
    if isinstance(error_payload, dict):
        # OpenAI 兼容网关、AutoDL 等常把真实错误包在 error 对象中。
        # 合并时让内层 code/message/type 优先，同时保留外层可能存在的补充字段。
        if isinstance(error_payload.get("error"), dict):
            merged = {key: value for key, value in error_payload.items() if key != "error"}
            merged.update(error_payload["error"])
            return extract_api_error_fields(merged)

        code = error_payload.get("code") or error_payload.get("error_code") or ""
        name = _normalize_code(error_payload.get("name"))
        if _code_key(name) == "datainspectionfailed":
            code = f"{name} / {_normalize_code(code)}" if code else name
        message = (
            error_payload.get("message")
            or error_payload.get("msg")
            or error_payload.get("error")
            or ""
        )
        err_type = error_payload.get("type") or ""
        if isinstance(message, dict):
            message = message.get("message") or str(message)
        return _normalize_code(code), _normalize_code(message), _normalize_code(err_type)

    text = _normalize_code(error_payload)
    if text.startswith("{") and text.endswith("}"):
        try:
            parsed_payload = json.loads(text)
        except (json.JSONDecodeError, TypeError, ValueError):
            parsed_payload = None
        if isinstance(parsed_payload, dict):
            return extract_api_error_fields(parsed_payload)

    code = ""
    m = _API_ERROR_CODE_RE.search(text)
    if m:
        code = m.group(1).strip()
    else:
        m2 = _CODE_IN_TEXT_RE.search(text)
        if m2:
            code = m2.group(1)
    if not code:
        gemini_reason = parse_gemini_block_reason(text)
        if gemini_reason:
            code = gemini_reason
    return code, text, ""


def build_user_error_from_api_error(
    error_payload: Any,
    fallback_prefix: str = "任务提交失败",
) -> str:
    code, message, err_type = extract_api_error_fields(error_payload)
    friendly = format_user_facing_moderation_error(
        error_code=code,
        error_message=message,
        error_type=err_type,
    )
    if friendly:
        return friendly

    if code and message:
        return f"{fallback_prefix}: [{code}] {message}"
    if message:
        return f"{fallback_prefix}: {message}"
    if code:
        return f"{fallback_prefix}: {code}"
    return f"{fallback_prefix}: 未知错误"


def build_submit_error_from_http_exception(
    exc: Any,
    driver_label: str = "任务提交失败",
    include_business_errors: bool = False,
) -> Optional[Dict[str, Any]]:
    """把驱动层 HTTP 异常中的上游响应转成统一失败结构。

    base_video_driver._request 在 HTTPError 上挂了 response_body。默认只转换
    内容审核错误，保持既有驱动行为；include_business_errors=True 时，其他带
    有效 code/message 的 HTTP 4xx 也作为 USER 业务错误返回。非审核 5xx 仍返回
    None，由驱动按 SYSTEM 处理并保留内部详情。

    Returns:
        None 或 {"success": False, "error": 用户可读原因, "error_type": "USER",
                 "retry": False, "error_code": code, "error_detail": 内部详情}
    """
    body = getattr(exc, "response_body", None)
    if not isinstance(body, dict) or not body:
        return None
    code, message, err_type = extract_api_error_fields(body)
    friendly = format_user_facing_moderation_error(
        error_code=code,
        error_message=message,
        error_type=err_type,
    )

    if not friendly:
        response = getattr(exc, "response", None)
        status_code = getattr(response, "status_code", None)
        is_client_error = isinstance(status_code, int) and 400 <= status_code < 500
        if not include_business_errors or not is_client_error or not (code or message):
            return None
        user_error = build_user_error_from_api_error(body, fallback_prefix=driver_label)
        error_detail = f"{driver_label}: [{code}] {message}".strip()
    else:
        user_error = friendly
        error_detail = f"{driver_label}被内容安全审核拦截: [{code}] {message}".strip()

    request_id = body.get("request_id") or body.get("requestId") or ""
    if not request_id and isinstance(body.get("error"), dict):
        request_id = body["error"].get("request_id") or body["error"].get("requestId") or ""
    if request_id:
        error_detail = f"{error_detail} (request_id: {request_id})"

    return {
        "success": False,
        "error": user_error,
        "error_type": "USER",
        "retry": False,
        "error_code": code,
        "error_detail": error_detail,
    }


def rewrite_failure_reason_if_moderation(reason: str) -> str:
    if not reason or not isinstance(reason, str):
        return reason

    if reason.startswith(FRIENDLY_PREFIX):
        return reason

    code, message, err_type = extract_api_error_fields(reason)
    if "channel_error" in reason.lower() and not err_type:
        err_type = "channel_error"
    friendly = format_user_facing_moderation_error(
        error_code=code,
        error_message=message or reason,
        error_type=err_type,
    )
    if friendly:
        return friendly
    return reason


def should_suggest_reduce_violation(source: Optional[str] = None, message: Optional[str] = None) -> bool:
    """
    是否建议展示「降低违规」入口（方案 D）。
    prompt / general / output 建议；reference_image 不主推。
    """
    if source in (SOURCE_PROMPT, SOURCE_GENERAL, SOURCE_OUTPUT):
        return True
    if source in (SOURCE_REFERENCE_IMAGE, SOURCE_REFERENCE_VIDEO):
        return False
    if source == SOURCE_COPYRIGHT:
        return True  # 可选改写，UI 可弱提示
    if message and isinstance(message, str):
        if message.startswith(FRIENDLY_PREFIX):
            if "参考图片" in message or "参考视频" in message:
                return False
            return True
    return False
