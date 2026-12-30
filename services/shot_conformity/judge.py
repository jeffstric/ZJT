# -*- coding: utf-8 -*-
"""审查判定：把材料喂给视觉大模型，解析结构化结论。

判定 100% 由模型完成（判断规则全在提示词 config/shot_conformity_constants.py
的 ShotConformityPrompts 里）；本文件只做取图、调用、JSON 解析与裁剪规整，
不含任何「人数/角度/阈值」式的代码判定。
"""
import asyncio
import json
import logging
import re
from dataclasses import replace
from typing import Any, Dict, List, Optional

from .constants import ShotConformityConstants as _C
from .constants import ShotConformityPrompts as _P
from .inputs import ReviewInputs
from services.vl_gateway import call_vl, image_url_to_base64, pick_vl_model

logger = logging.getLogger(__name__)


class ReviewUnparsableError(RuntimeError):
    """模型回复不是可用的结论 JSON（记 error：不猜测、不由代码补判）。"""


def _clip(value: Any) -> str:
    return str(value or "").strip()[: _C.MAX_TEXT_CHARS]


def _one_of(value: Any, allowed, default: str) -> str:
    text = str(value or "").strip().lower()
    return text if text in allowed else default


def parse_review(content: Any) -> Optional[Dict[str, Any]]:
    """容错解析模型回复（纯函数）：只校验结构、归一枚举、裁剪长度。

    容忍 markdown 代码块包裹与前后噪声；verdict 不是 pass/flawed/fail、JSON 缺失
    或非法时返回 None——调用方记 verdict=error，不由代码推断结论。
    """
    text = str(content or "").strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()
    braced = re.search(r"\{.*\}", text, re.DOTALL)
    if braced:
        text = braced.group(0)
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    verdict = str(data.get("verdict") or "").strip().lower()
    if verdict not in ("pass", "flawed", "fail"):
        return None
    observations_raw = data.get("observations")
    observations = observations_raw if isinstance(observations_raw, dict) else {}
    issues_raw = data.get("issues")
    issues: List[Dict[str, str]] = []
    for item in (issues_raw if isinstance(issues_raw, list) else []):
        if len(issues) >= _C.MAX_ISSUES:
            break
        if not isinstance(item, dict):
            continue
        issues.append({
            "dimension": _one_of(item.get("dimension"), _P.DIMENSIONS, "other"),
            "severity": _one_of(item.get("severity"), ("major", "minor"), "minor"),
            "expected": _clip(item.get("expected")),
            "actual": _clip(item.get("actual")),
            "evidence": _clip(item.get("evidence")),
        })
    return {
        "verdict": verdict,
        "summary": _clip(data.get("summary")),
        "confidence": _one_of(data.get("confidence"), _P.CONFIDENCE_LEVELS, "medium"),
        "observations": {
            "shot_image": _clip(observations.get("shot_image")),
            "three_ref": _clip(observations.get("three_ref")),
        },
        "issues": issues,
    }


def plan_images(inputs: ReviewInputs) -> List[Dict[str, str]]:
    """主图（成图）之外的对照图清单与顺序（纯函数）。"""
    plan: List[Dict[str, str]] = []
    if inputs.three_ref_url:
        plan.append({"key": "three_ref", "url": inputs.three_ref_url, "caption": _P.CAPTION_THREE_REF})
    if inputs.scene_url:
        plan.append({
            "key": "scene", "url": inputs.scene_url, "caption": _P.CAPTION_SCENE,
            "label": inputs.scene_label,
        })
    if inputs.wide_scene_url:
        plan.append({
            "key": "wide_scene", "url": inputs.wide_scene_url, "caption": _P.CAPTION_WIDE_SCENE,
        })
    for ref in inputs.actor_refs:
        if ref.get("url"):
            plan.append({
                "key": "actor", "url": str(ref["url"]), "caption": _P.CAPTION_ACTOR,
                "name": str(ref.get("name") or ""),
            })
    if inputs.top_view_url:
        plan.append({
            "key": "top_view", "url": inputs.top_view_url,
            "caption": _P.CAPTION_PLAN if inputs.top_view_kind == "plan" else _P.CAPTION_TOP_VIEW,
        })
    return plan


def _caption(entry: Dict[str, str], number: int) -> str:
    return entry["caption"].format(
        n=number, label=entry.get("label", ""), name=entry.get("name", ""),
    )


def build_user_text(inputs: ReviewInputs, loaded: List[Dict[str, str]]) -> str:
    """用户消息：本镜信息 + 文字事实 + 实际装入的图片顺序（纯函数）。

    lines 不会为空：没装上 3D 截图时必有一行「本镜没有 3D 机位截图」说明。
    空间核对清单非空时走清单模板（无画面描述行——叙事空间词退出审查）。
    """
    lines: List[str] = []
    if not any(entry["key"] == "three_ref" for entry in loaded):
        lines.append(_P.LINE_NO_THREE_REF)
    number = 2
    for entry in loaded:
        lines.append(_caption(entry, number))
        number += 1
    if inputs.actor_refs and not any(entry["key"] == "actor" for entry in loaded):
        lines.append(_P.LINE_NO_ACTOR_REF)
    if inputs.checklist:
        return _P.USER_TEXT_CHECKLIST_TMPL.format(
            perspective=inputs.perspective or "（未标注）",
            character_desc=inputs.character_desc or "（无）",
            checklist="\n".join(
                f"{index}. {claim}" for index, claim in enumerate(inputs.checklist, 1)
            ),
            facts=inputs.composition_directive or "（本镜没有可用的构图指令）",
            image_lines="\n".join(lines),
        )
    return _P.USER_TEXT_TMPL.format(
        perspective=inputs.perspective or "（未标注）",
        character_desc=inputs.character_desc or "（无）",
        scene_desc=inputs.scene_desc or "（无）",
        facts=inputs.composition_directive or "（本镜没有可用的构图指令）",
        image_lines="\n".join(lines),
    )


async def _load_image(url: str) -> str:
    """URL → 压缩后的 base64 data URL（站内 upload 路径或 http(s) 远程）。"""
    ok, data_url, err = await asyncio.wait_for(
        image_url_to_base64(
            str(url or "").strip(),
            compress_timeout=_C.FETCH_TIMEOUT,
            allow_remote=True,
            remote_timeout=_C.FETCH_TIMEOUT,
        ),
        timeout=_C.FETCH_TIMEOUT + 5,
    )
    if not ok or not data_url:
        raise RuntimeError(f"图片读取失败: {err or '未知错误'}")
    return data_url


async def judge_review(inputs: ReviewInputs) -> Dict[str, Any]:
    """异步判定链：挑模型 → 取图 → 多图调用 → 解析。失败抛异常（调用方 fail-open）。

    对照图逐张容错：单张读不到只跳过该图并记入 inputs 缺失标记，不终止审查；
    待审成图读不到直接失败（没有它无从审查）。
    """
    picked = await asyncio.wait_for(
        pick_vl_model(_C.PREFERRED_VENDOR, _C.PREFERRED_MODEL), timeout=_C.FETCH_TIMEOUT,
    )
    if not picked:
        raise RuntimeError("未配置可用的视觉模型")

    shot_data_url = await asyncio.wait_for(
        _load_image(inputs.shot_url), timeout=_C.FETCH_TIMEOUT + 10,
    )

    extras: List[Dict[str, str]] = []
    loaded: List[Dict[str, str]] = []
    number = 2
    for entry in plan_images(inputs):
        try:
            data_url = await asyncio.wait_for(_load_image(entry["url"]), timeout=_C.FETCH_TIMEOUT + 10)
        except Exception as exc:
            logger.warning(
                "[shot-conformity] scene=%s 参考图读取失败（跳过该图继续审查）%s: %s",
                inputs.scene_id, entry["key"], exc,
            )
            continue
        loaded.append(entry)
        extras.append({"caption": _caption(entry, number), "data_url": data_url})
        number += 1

    has_three_ref = any(entry["key"] == "three_ref" for entry in loaded)
    has_color_identity = "【站位身份标识】" in (inputs.composition_directive or "")
    system_prompt = _P.SYSTEM_PROMPT + ("" if has_three_ref else _P.NO_THREE_REF_NOTE)
    user_inputs = inputs
    if not has_three_ref and has_color_identity:
        # 截图读取失败被跳过时，文字事实里也不能残留「附加参考图中的人偶」指引
        cleaned_facts = re.sub(
            r"【站位身份标识】.*?人偶颜色不保留在成图里。", "", inputs.composition_directive,
        )
        user_inputs = replace(inputs, composition_directive=cleaned_facts)
    if inputs.checklist:
        # 空间核对清单模式（P3）：机位/场景两项改逐条 yes/no（见 addendum）
        system_prompt += _P.CHECKLIST_ADDENDUM
    ok, content, err = await asyncio.wait_for(
        call_vl(
            system_prompt,
            build_user_text(user_inputs, loaded),
            shot_data_url,
            model=picked.get("name"),
            llm_timeout=_C.LLM_TIMEOUT,
            vendor_id=picked.get("vendor_id"),
            model_id=picked.get("model_id"),
            temperature=_C.TEMPERATURE,
            max_tokens=_C.MAX_OUTPUT_TOKENS,
            image_caption=_P.CAPTION_SHOT.format(n=1),
            extra_images=extras,
        ),
        timeout=_C.LLM_TIMEOUT + 10,
    )
    if not ok:
        raise RuntimeError(str(err or "视觉模型调用失败"))
    parsed = parse_review(content)
    if parsed is None:
        raise ReviewUnparsableError("vl_response_unparsable")
    parsed["model"] = str(picked.get("name") or "")
    parsed["inputs"] = {
        "has_three_ref": has_three_ref,
        "actor_ref_count": sum(1 for entry in loaded if entry["key"] == "actor"),
        "has_top_view": any(entry["key"] == "top_view" for entry in loaded),
        "has_wide_scene": any(entry["key"] == "wide_scene" for entry in loaded),
    }
    return parsed
