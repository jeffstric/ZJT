"""3D-vs-意图审核（spatial_intent_audit，storyboard_spatial_prompt_plan.md P2）。

3D 代码生成后、写回前，对照冻结的 ``spatial_prompt``（唯一空间意图来源）
逐条核对 3D 画面事实：一致才写回；不一致带反馈重生成
（``SpatialPromptConstants.SPATIAL_INTENT_AUDIT_MAX_RETRIES``），仍不一致落
``location_diagnostics[spatial_intent_unmet]`` 并保留最后一版代码。

审核材料（三层，全确定性派生 + 一次 LLM 语义判断，不引入词表）：
1. 本镜 ``three_scene_code`` 全文（机位 setCamera / 站位 / 道具 / 体块的
   唯一真源——审核判的是「代码实现了哪些空间关系」）；
2. 场景权威世界代码（布景大件的语义名：楼梯/大门/长凳……让 claim 里的
   「机位在楼梯上、朝大门」可与代码里的体块名对照）；
3. 派生事实（``build_intent_fact_lines``）：每个在画角色的水平环位档位
   （``facing_camera_label`` 五档）、入画/机位身后体块清单
   （``stage_block_visibility``）。数字事实锚定 LLM 判断，防止它只复述文本。

机位截图：前端离屏渲染（three_shot_capture）未来可作为附加材料传入
``snapshot_image``；CLI/后台任务无渲染沙箱，按计划用派生事实 + 代码文本
兜底（判定口径不受影响：审核对象是代码与派生事实，不是渲染像素）。
"""
import asyncio
import json
import logging
import re
from typing import Any, Dict, List, Optional

from config.constant import SpatialPromptConstants
from llm.llm_client_factory import get_llm_client
from services.storyboard_spatial.three_code import parse_stage_blocks

from .three_composition import (
    facing_camera_label,
    parse_three_code,
    replay_actor_facings,
    stage_block_visibility,
)

logger = logging.getLogger(__name__)

_INTENT_AUDIT_SYSTEM_PROMPT = """你是影视分镜的 3D 空间质检员。给定：一镜的空间意图声明（spatial_prompt）、
该镜的 3D 空间代码（three_scene_code）、场景权威世界代码（布景大件的名称与位置）、
以及由代码确定性派生的画面事实（环位档位/入画与机位身后体块清单）。

任务：把 spatial_prompt 逐条拆成可判定的空间断言（机位位置/机位朝向/人物站位与
相对方位/背景/接触与家具/门窗开闭），逐条判断 3D 代码是否实现了该断言。判定依据
优先级：派生事实 > 代码文本 > 世界代码。断言与代码矛盾（如「机位站在楼梯上」而
代码里机位在大门侧平地、楼梯在角色身后）判 false；代码未表达且派生事实也无法
证实或证伪的断言判 true（不得凭空扣分）。

只输出 JSON 对象（不要 markdown 代码块、不要解释文字）：
{"claims": [{"claim": "断言原文（精简）", "ok": true/false, "reason": "一句话依据"}]}
"""

# 派生事实条数上限：与 SPATIAL_DERIVED_FACTS_MAX_ITEMS 同源（防 prompt 膨胀）。
_FACT_LINES_MAX = SpatialPromptConstants.SPATIAL_DERIVED_FACTS_MAX_ITEMS

_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def _strip_json_fence(content: str) -> str:
    return _JSON_FENCE_RE.sub("", str(content or "")).strip()


def build_intent_fact_lines(
    code: str,
    world_code: str = "",
    aspect: Optional[float] = None,
) -> List[str]:
    """由本镜代码确定性派生画面事实行（环位档位 + 入画/机位身后体块清单）。

    纯几何，失败返回空表（审核退化为代码文本对照，不阻断）。
    """
    facts: List[str] = []
    try:
        parsed = parse_three_code(code) or {}
        camera = parsed.get("camera")
        if not camera:
            return facts
        actors: Dict[str, Any] = parsed.get("actors") or {}
        facings: Dict[str, Any] = replay_actor_facings([code]) or {}
        # 在画角色环位档位（五档：正位/前侧 3/4/侧位/后侧 3/4/背位）
        for name, pos in list(actors.items())[:_FACT_LINES_MAX]:
            facing = facings.get(name)
            label = facing_camera_label(facing, pos, tuple(camera.get("eye") or ()))
            if label:
                facts.append(f"角色「{name}」相对机位的环位档位：{label}")
        # 体块可见性：入画 / 机位身后（stage_block_visibility 自带 reason）
        blocks = parse_stage_blocks(world_code) if world_code else ()
        if blocks and aspect:
            vis = stage_block_visibility(camera, blocks, aspect=aspect) or []
            in_frame = [v for v in vis if v.get("visibility") == "in_frame"]
            behind = [v for v in vis if str(v.get("reason") or "").find("机位身后") >= 0]
            if in_frame:
                names = "、".join(str(v.get("name")) for v in in_frame[:_FACT_LINES_MAX])
                facts.append(f"画面内可见布景大件：{names}")
            if behind:
                names = "、".join(str(v.get("name")) for v in behind[:_FACT_LINES_MAX])
                facts.append(f"位于机位身后（不可能入画）：{names}")
    except Exception as exc:
        logger.warning("spatial_intent_audit: 派生事实失败（退化纯文本对照）: %s", exc)
    return facts


def _build_user_prompt(
    *,
    spatial_prompt: str,
    code: str,
    world_code: str,
    fact_lines: List[str],
    snapshot_image: Optional[str],
) -> List[Dict[str, Any]]:
    parts = [
        "【空间意图声明（spatial_prompt，审核基准）】",
        spatial_prompt,
        "",
        "【本镜 three_scene_code（审核对象）】",
        "```js",
        code,
        "```",
    ]
    if world_code:
        parts += [
            "【场景权威世界代码（布景大件语义名）】",
            "```js",
            world_code[:8000],
            "```",
        ]
    if fact_lines:
        parts += ["【确定性派生画面事实】"] + [f"- {line}" for line in fact_lines]
    if snapshot_image:
        parts.append("（另附本镜 3D 机位渲染截图，可对照，但以代码与派生事实为准）")
    parts.append("请逐条判定 spatial_prompt 的断言并输出 claims JSON。")
    content = "\n".join(parts)
    messages = [
        {"role": "system", "content": _INTENT_AUDIT_SYSTEM_PROMPT},
        {"role": "user", "content": content},
    ]
    if snapshot_image:
        messages[1] = {
            "role": "user",
            "content": [
                {"type": "text", "text": content},
                {"type": "image_url", "image_url": {"url": snapshot_image}},
            ],
        }
    return messages


def _call_audit_llm(
    *,
    model: str,
    model_id: Optional[int],
    vendor_id: Optional[int],
    messages: List[Dict[str, Any]],
    auth_token: Optional[str],
    enable_thinking: bool,
    thinking_effort: str,
    timeout_seconds: float,
) -> str:
    """同步 LLM 调用（asyncio.to_thread 包住，红线 R9/R10：显式超时）。"""
    client = get_llm_client(model, vendor_id=vendor_id)
    response = client.call_api(
        model=model,
        messages=messages,
        temperature=0.1,
        max_tokens=SpatialPromptConstants.SPATIAL_3D_MAX_OUTPUT_TOKENS,
        auth_token=auth_token,
        vendor_id=vendor_id,
        model_id=model_id,
        enable_thinking=enable_thinking,
        thinking_effort=thinking_effort,
        request_timeout=timeout_seconds,
        request_max_retries=0,
    )
    choices = getattr(response, "choices", None) or []
    if not choices:
        return ""
    return getattr(choices[0].message, "content", "") or ""


async def audit_spatial_intent(
    *,
    spatial_prompt: str,
    code: str,
    world_code: str = "",
    aspect: Optional[float] = None,
    model: str,
    model_id: Optional[int] = None,
    vendor_id: Optional[int] = None,
    auth_token: Optional[str] = None,
    enable_thinking: bool = False,
    thinking_effort: str = "medium",
    snapshot_image: Optional[str] = None,
) -> Dict[str, Any]:
    """逐条判定 3D 代码是否实现 spatial_prompt 的断言。

    返回 {"ok": bool, "claims": [{claim, ok, reason}]}；LLM 失败/输出不可解析
    时 fail-open 返回 {"ok": True, "claims": [], "error": ...}（审核不可用不
    阻塞写回——代码有效性已由 audit_three_scene_code + 守卫链兜底）。
    """
    fact_lines = build_intent_fact_lines(code, world_code=world_code, aspect=aspect)
    messages = _build_user_prompt(
        spatial_prompt=spatial_prompt,
        code=code,
        world_code=world_code,
        fact_lines=fact_lines,
        snapshot_image=snapshot_image,
    )
    timeout = float(SpatialPromptConstants.SPATIAL_3D_LLM_TIMEOUT_SECONDS)
    try:
        content = await asyncio.wait_for(
            asyncio.to_thread(
                _call_audit_llm,
                model=model,
                model_id=model_id,
                vendor_id=vendor_id,
                messages=messages,
                auth_token=auth_token,
                enable_thinking=enable_thinking,
                thinking_effort=thinking_effort,
                timeout_seconds=timeout,
            ),
            timeout=timeout + 15,
        )
    except Exception as exc:
        logger.warning("spatial_intent_audit: LLM 调用失败（fail-open 放行）: %s", exc)
        return {"ok": True, "claims": [], "error": str(exc)}
    try:
        data = json.loads(_strip_json_fence(content))
        claims = data.get("claims") if isinstance(data, dict) else None
        if not isinstance(claims, list):
            raise ValueError("claims 不是数组")
    except Exception as exc:
        logger.warning("spatial_intent_audit: 输出不可解析（fail-open 放行）: %s", exc)
        return {"ok": True, "claims": [], "error": str(exc)}
    normalized: List[Dict[str, Any]] = []
    for item in claims:
        if not isinstance(item, dict):
            continue
        normalized.append({
            "claim": str(item.get("claim") or ""),
            "ok": bool(item.get("ok", True)),
            "reason": str(item.get("reason") or ""),
        })
    ok = all(item["ok"] for item in normalized) if normalized else True
    return {"ok": ok, "claims": normalized}


def unmet_claims_feedback(result: Dict[str, Any]) -> List[str]:
    """审核不一致条目 → 重生成反馈文案（生成 prompt 追加用）。"""
    feedback: List[str] = []
    for item in result.get("claims") or []:
        if item.get("ok"):
            continue
        reason = str(item.get("reason") or "").strip()
        line = f"空间断言「{item.get('claim')}」未实现：{reason}" if reason else (
            f"空间断言「{item.get('claim')}」未实现"
        )
        feedback.append(line)
    return feedback


__all__ = [
    "audit_spatial_intent",
    "build_intent_fact_lines",
    "unmet_claims_feedback",
]
