# -*- coding: utf-8 -*-
"""场景 3D 空间「按修改意见改写」：单轮 LLM 整段重写世界代码（不落库）。

用户在剧本工作台 3D 空间编辑器里输入自然语言修改意见（如「把床移到窗边，
再加一张沙发」），本模块把「现有世界代码 + 意见」交给文本 LLM，拿到整段新
世界代码后在本端做确定性清洗与校验：

1. 剥 ```js 围栏（兼容 {"three_scene_code": ...} 的 JSON 回复）；
2. 语句级白名单：只保留 startScene / makeStage / 不带 hold 的 makeProp。
   演员站位、手持道具与机位（makeActor / moveActor / moveProp / 带 hold 的
   makeProp / setCamera）属分镜叙事态，一律丢弃；setAnchor 双锚点也不交给
   模型改（见第 4 条）；
3. 危险调用拒绝：剥离字符串与注释后出现 fetch / XMLHttpRequest / eval /
   window / document 等标识符即判无效（前端沙箱执行 LLM 代码，防御纵深）；
4. 锚点：以**原世界**的 default / opposite 逐字挂回（0° 场景照片拍摄点与
   180° 桶图拍摄点都不由模型决定）；布景改动后若锚点不再合适，
   audit_anchor_constraints 会出 warning，用户可在编辑器里拖拽调整；
5. 硬校验（非空 / 有 startScene / 有布景构建 / 长度上限）不过即失败并带
   错误反馈重试；软校验（audit_world_code / audit_anchor_constraints /
   audit_entrance）只出 warning，不阻断。

落库不在此处：前端拿到新代码写回代码框并沙箱重放预览，用户点「保存世界」
才走既有 PUT /api/locations/{id} 链路（规范化 / 补锚点 / 缓存失效 / 通知）。

与 storyboard_scene_adjust_chat（分镜级「对话调整站位/机位」，输出结构化
补丁）的区别：场景级世界是布景真源，增/删/移/改尺寸都只能整段重写代码。

全部阻塞调用经 asyncio.to_thread 包装（非阻塞红线）。
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from config.constant import (
    LOCATION_WORLD_MODIFY_LLM_TIMEOUT,
    LOCATION_WORLD_MODIFY_MAX_ATTEMPTS,
    LOCATION_WORLD_MODIFY_MAX_MESSAGE_CHARS,
    LOCATION_WORLD_MODIFY_MAX_TOKENS,
    LOCATION_WORLD_MODIFY_MAX_WORLD_CHARS,
    LOCATION_WORLD_MODIFY_TEMPERATURE,
)
from services.storyboard_spatial.three_code import (
    SCENE_START_MARKER,
    audit_anchor_constraints,
    audit_entrance,
    audit_world_code,
    extract_anchor_cameras,
    extract_three_scene_code_reply,
    format_set_anchor_line,
    normalize_three_scene_code,
    # 语句切分/调用名/hold 判定与 split_world_and_camera 同一套口径（私有助手，
    # 随 three_code 口径同步演进），保证「世界语句」的判定与合成链一致。
    _prop_call_has_hold,
    _split_statements,
    _statement_call_name,
)
from llm.llm_client_factory import get_llm_client

logger = logging.getLogger(__name__)

# 世界语句白名单：只有这三个调用能进布景世界（addGround 是历史遗留的分类
# 口径，沙箱里没有这个 helper，放行会让前端重放直接 ReferenceError）。
_ALLOWED_WORLD_CALLS = ("startScene", "makeStage", "makeProp")

# 剥离字符串与注释后出现即判无效的标识符（前端用 new Function 执行世界代码，
# 沙箱只屏蔽 window/document 形参，全局对象仍可达——这里做防御纵深）。
_DANGEROUS_IDENTIFIERS = (
    "fetch", "XMLHttpRequest", "WebSocket", "importScripts", "eval", "Function",
    "globalThis", "window", "document", "navigator", "localStorage",
    "sessionStorage", "indexedDB", "import",
)
_DANGEROUS_RE = re.compile(r"\b(?:%s)\b" % "|".join(_DANGEROUS_IDENTIFIERS))

SYSTEM_PROMPT = (
    "你是短剧场景的 3D 布景世界编辑师。布景世界是一段 three.js 代码，坐标系"
    "为 Y-up 米制：地面 y=0，x/z 为地面平面坐标。你会收到「现有世界代码」和"
    "「修改意见」，请按意见改写布景，输出**完整的新世界代码**。\n"
    "可用调用（只有这三种，其余一律不许写）：\n"
    "- startScene('场景名')：必须是第一行。\n"
    "- makeStage(name, width, depth, x, z, {h, y, color})：布景体块（地面、墙、"
    "床、沙发、柜子等大件），中心在 (x, z)，底面高度 y（默认 0），高 h"
    "（默认 1），color 为 0xRRGGBB。\n"
    "- makeProp(name, x, z, {y, shape, dir, build, id})：摆件/道具；y 是中心"
    "高度（默认 0.3），shape 只能填 sphere / rod / box，需要具体外形时用 "
    "build: (holder) => { holder.add(new THREE.Mesh(...)) } 写网格。\n"
    "规则：\n"
    "1. 只输出世界代码本身，不要 Markdown 围栏、不要解释文字。\n"
    "2. 只改修改意见涉及的部分，其余语句（名称、参数、顺序）逐字保留。\n"
    "3. 严禁写 makeActor / moveActor / moveProp / 带 hold 的 makeProp / "
    "setCamera / setAnchor：演员站位、手持道具与机位属于分镜，不在场景世界里；"
    "现有的 setAnchor 行原样保留即可，不要修改或删除。\n"
    "4. 布景件（不随剧情移动的摆件）id 用 fixture_序号；prop_数字 只对应剧本"
    "道具，不要新造 prop_ 数字 id。\n"
    "5. 尺寸与坐标要合理：体块宽/深/高不超过 60 米，x/z 绝对值不超过 30 米，"
    "新加的摆件不要与已有体块重叠或埋进墙里。\n"
    "6. 修改意见与布景无关或无法理解时，原样返回现有世界代码，不要编造改动。"
)


def build_world_modify_messages(
    message: str,
    world_code: str,
    feedback: Optional[str] = None,
) -> List[Dict[str, str]]:
    """组装单轮消息：现有世界代码 + 修改意见（+ 上一轮校验失败反馈）。"""
    instruction = str(message or "").strip()[:LOCATION_WORLD_MODIFY_MAX_MESSAGE_CHARS]
    code = str(world_code or "").strip()[:LOCATION_WORLD_MODIFY_MAX_WORLD_CHARS]
    lines = [f"现有世界代码：\n```js\n{code}\n```", f"修改意见：{instruction}"]
    if feedback:
        lines.append(
            "上一版输出未通过校验："
            f"{feedback}\n请修正后重新输出完整世界代码。"
        )
    lines.append("只输出完整的新世界代码（startScene 起，布景构建调用齐全）。")
    return [{"role": "user", "content": "\n\n".join(lines)}]


def _is_comment_statement(statement: str) -> bool:
    """整条语句是否只是注释/空行（保留，不参与调用名白名单）。"""
    text = (statement or "").strip()
    if not text:
        return True
    if text.startswith("//"):
        return True
    return text.startswith("/*") and text.endswith("*/")


def _strip_literals(text: str) -> str:
    """把字符串字面量与注释内容替换成空格，只留代码骨架供危险标识符扫描。

    道具/体块名里出现 window / document 这类词很常见（'窗户'、'window'），
    扫原文会误杀；剥掉字面量后只判真正的代码引用。反引号模板串整体当字面量
    处理（其中的 ${} 插值不展开扫描——本 DSL 不该出现模板串，宁可漏判也别
    误杀正常布景）。
    """
    out: List[str] = []
    index = 0
    length = len(text or "")
    while index < length:
        char = text[index]
        if char == "/" and index + 1 < length and text[index + 1] == "/":
            while index < length and text[index] != "\n":
                index += 1
            continue
        if char == "/" and index + 1 < length and text[index + 1] == "*":
            end = text.find("*/", index + 2)
            index = length if end == -1 else end + 2
            continue
        if char in ("'", '"', "`"):
            quote = char
            index += 1
            while index < length:
                if text[index] == "\\":
                    index += 2
                    continue
                if text[index] == quote:
                    index += 1
                    break
                index += 1
            out.append(" ")
            continue
        out.append(char)
        index += 1
    return "".join(out)


def _filter_world_statements(code: str) -> Tuple[str, List[str]]:
    """语句级白名单：返回 (世界语句文本, 被丢弃的调用名列表)。

    只留 startScene / makeStage / 不带 hold 的 makeProp 与注释；setAnchor 不进
    返回值（双锚点由调用方按原世界逐字挂回，模型无权改）。
    """
    kept: List[str] = []
    dropped: List[str] = []
    for statement in _split_statements(code):
        if _is_comment_statement(statement):
            kept.append(statement)
            continue
        name = _statement_call_name(statement)
        if name == "setAnchor":
            continue
        if name == "makeProp" and _prop_call_has_hold(statement):
            dropped.append("带 hold 的 makeProp")
            continue
        if name not in _ALLOWED_WORLD_CALLS:
            dropped.append(name or "无法识别的语句")
            continue
        kept.append(statement)
    return "\n".join(kept).strip(), dropped


def sanitize_world_code(
    reply: Any,
    original_world_code: Any = "",
) -> Tuple[str, List[Dict[str, Any]], Optional[str]]:
    """LLM 回复 → 可用的世界代码。

    返回 (code, warnings, error)：error 非空表示输出不可用（调用方据此重试或
    报错），code 此时为空串；warnings 是软校验诊断（不阻断）。
    """
    code = extract_three_scene_code_reply(reply)
    if not code.strip():
        return "", [], "模型没有返回世界代码"
    if len(code) > LOCATION_WORLD_MODIFY_MAX_WORLD_CHARS:
        return "", [], (
            f"模型返回的世界代码过长（{len(code)} 字符，上限 "
            f"{LOCATION_WORLD_MODIFY_MAX_WORLD_CHARS}）"
        )

    hit = _DANGEROUS_RE.search(_strip_literals(code))
    if hit:
        return "", [], f"输出包含不允许的调用 {hit.group(0)}"

    cleaned, dropped = _filter_world_statements(code)
    if not cleaned:
        return "", [], "模型输出里没有任何布景构建调用"
    if SCENE_START_MARKER not in cleaned:
        return "", [], "输出缺少 startScene(...)"
    if "makeStage(" not in cleaned and "makeProp(" not in cleaned:
        return "", [], "输出没有任何 makeStage/makeProp 布景"

    original = normalize_three_scene_code(original_world_code)
    # 模型没改任何布景语句（指令与布景无关 / 没听懂）：原样返回现有世界，
    # 既不重排锚点行的数字格式，也让前端能判定「未产生改动」。
    if original and _filter_world_statements(original)[0] == cleaned:
        return original, [], None

    warnings: List[Dict[str, Any]] = []
    if dropped:
        names = "、".join(dict.fromkeys(dropped))[:120]
        warnings.append({
            "code": "location_world_modify_dropped",
            "severity": "warning",
            "message": f"已丢弃 {len(dropped)} 条非布景语句（{names}）——"
                       "演员站位、手持道具与机位属分镜，不在场景世界里",
        })

    # 双锚点逐字沿用原世界：模型输出里的 setAnchor 已在白名单阶段丢弃。
    anchors = extract_anchor_cameras(original)
    lines = [cleaned]
    for name in ("default", "opposite"):
        anchor = anchors.get(name)
        if not isinstance(anchor, dict):
            continue
        eye = anchor.get("eye")
        target = anchor.get("target")
        if not isinstance(eye, dict) or not isinstance(target, dict):
            continue
        lines.append(format_set_anchor_line(
            name, eye, target, anchor.get("fov") or 45.0))
    world = "\n".join(lines)

    warnings.extend(audit_world_code(world))
    warnings.extend(audit_anchor_constraints(world))
    warnings.extend(audit_entrance(world))
    return world, warnings, None


def _reply_text(response: Any) -> str:
    if isinstance(response, str):
        return response
    if getattr(response, "choices", None):
        return response.choices[0].message.content or ""
    return ""


async def _call_llm(
    messages: List[Dict[str, str]],
    model: str,
    vendor_id: Optional[int],
    model_id: Optional[int],
    auth_token: Optional[str],
) -> Tuple[str, Optional[str]]:
    """单轮 LLM 调用；返回 (回复文本, 错误信息)。"""
    try:
        client = await asyncio.wait_for(
            asyncio.to_thread(get_llm_client, model, vendor_id),
            timeout=LOCATION_WORLD_MODIFY_LLM_TIMEOUT,
        )
    except asyncio.TimeoutError:
        return "", "模型客户端初始化超时，请重试"
    except Exception as exc:  # 上游 SDK 异常统一降级，不打断编辑器
        logger.warning("场景 3D 空间改写 LLM 客户端初始化失败: %s", exc)
        return "", "模型客户端初始化失败，请重试"

    call_kwargs: Dict[str, Any] = dict(
        model=model,
        messages=messages,
        temperature=LOCATION_WORLD_MODIFY_TEMPERATURE,
        max_tokens=LOCATION_WORLD_MODIFY_MAX_TOKENS,
        auth_token=auth_token or None,
        vendor_id=vendor_id,
        model_id=model_id,
    )
    if "request_timeout" in inspect.signature(client.call_api).parameters:
        call_kwargs["request_timeout"] = LOCATION_WORLD_MODIFY_LLM_TIMEOUT
    try:
        response = await asyncio.wait_for(
            asyncio.to_thread(client.call_api, **call_kwargs),
            timeout=LOCATION_WORLD_MODIFY_LLM_TIMEOUT + 15,
        )
    except asyncio.TimeoutError:
        return "", "模型响应超时，请重试或手动修改世界代码"
    except Exception as exc:
        logger.warning("场景 3D 空间改写 LLM 调用失败: %s", exc)
        return "", "模型调用失败，请重试或手动修改世界代码"
    return _reply_text(response), None


async def modify_location_world(
    message: str,
    world_code: str,
    *,
    model: Optional[str] = None,
    vendor_id: Optional[int] = None,
    model_id: Optional[int] = None,
    auth_token: Optional[str] = None,
) -> Dict[str, Any]:
    """按修改意见改写世界代码（不落库）。

    返回 {success, world_code?, warnings?, model?, attempts, error?}。
    """
    instruction = str(message or "").strip()[:LOCATION_WORLD_MODIFY_MAX_MESSAGE_CHARS]
    if not instruction:
        return {"success": False, "error": "修改意见不能为空", "attempts": 0}
    original = normalize_three_scene_code(world_code)
    if not original.strip():
        return {"success": False, "error": "该场景还没有 3D 空间，请先生成", "attempts": 0}
    if len(original) > LOCATION_WORLD_MODIFY_MAX_WORLD_CHARS:
        return {
            "success": False,
            "error": f"现有 3D 空间代码过长（{len(original)} 字符），无法改写",
            "attempts": 0,
        }
    use_model = str(model or "").strip()
    if not use_model:
        return {"success": False, "error": "未找到可用的对话模型", "attempts": 0}

    feedback: Optional[str] = None
    last_error = ""
    for attempt in range(1, max(1, LOCATION_WORLD_MODIFY_MAX_ATTEMPTS) + 1):
        messages = build_world_modify_messages(instruction, original, feedback=feedback)
        reply, error = await _call_llm(messages, use_model, vendor_id, model_id, auth_token)
        if error:
            return {"success": False, "error": error, "model": use_model, "attempts": attempt}
        new_code, warnings, sanitize_error = sanitize_world_code(reply, original)
        if not sanitize_error:
            return {
                "success": True,
                "world_code": new_code,
                "warnings": warnings,
                "model": use_model,
                "attempts": attempt,
            }
        logger.warning("场景 3D 空间改写输出未通过校验（第 %s 次）: %s", attempt, sanitize_error)
        last_error = sanitize_error
        feedback = sanitize_error

    return {
        "success": False,
        "error": f"模型输出未通过校验：{last_error}",
        "model": use_model,
        "attempts": max(1, LOCATION_WORLD_MODIFY_MAX_ATTEMPTS),
    }
