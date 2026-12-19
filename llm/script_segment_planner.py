"""
Script segment planner - 阶段一：模型语义分段规划。

见 docs/script/script_parser_incremental_split_design.md §6。
只决定「从哪里分段」，不生成角色/场景/道具/空间世界/分镜。
"""
import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

from llm.llm_client_factory import get_llm_client
from config.constant import ScriptSplitConstants

logger = logging.getLogger(__name__)

_last_log_timestamp: Optional[datetime] = None


@dataclass
class SegmentPlanLogContext:
    """一次分段规划尝试的诊断日志关联信息。"""

    task_id: int
    plan_kind: str
    attempt: int
    timestamp: str
    prefix: str
    parse_error: Optional[str] = None


def create_plan_log_context(
    task_id: int,
    plan_kind: str,
    attempt: int,
) -> Optional[SegmentPlanLogContext]:
    """创建无文件 I/O 的日志上下文；关闭开关时返回 None。"""
    if not ScriptSplitConstants.PLANNER_DIAGNOSTIC_LOGGING_ENABLED:
        return None

    global _last_log_timestamp
    now = datetime.now()
    if _last_log_timestamp is not None and now <= _last_log_timestamp:
        now = _last_log_timestamp + timedelta(microseconds=1)
    _last_log_timestamp = now
    timestamp = now.strftime("%Y%m%d_%H%M%S_%f")
    prefix = (
        f"script_segment_planner_task_{task_id}_{plan_kind}_"
        f"{timestamp}_attempt_{attempt}"
    )
    return SegmentPlanLogContext(
        task_id=task_id,
        plan_kind=plan_kind,
        attempt=attempt,
        timestamp=timestamp,
        prefix=prefix,
    )


def _write_text_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


async def _write_diagnostic_file(
    context: Optional[SegmentPlanLogContext],
    suffix: str,
    content: str,
) -> None:
    if context is None:
        return
    path = Path(ScriptSplitConstants.PLANNER_DIAGNOSTIC_LOG_DIR) / (
        f"{context.prefix}_{suffix}"
    )
    try:
        await asyncio.to_thread(_write_text_file, path, content)
    except Exception as exc:
        logger.warning("segment planner diagnostic log write failed: %s", exc)


async def _write_json_log(
    context: Optional[SegmentPlanLogContext],
    suffix: str,
    payload: Any,
) -> None:
    await _write_diagnostic_file(
        context,
        suffix,
        json.dumps(payload, ensure_ascii=False, indent=2),
    )


async def write_plan_validation_log(
    context: Optional[SegmentPlanLogContext],
    payload: Dict[str, Any],
) -> None:
    """写入编排层产生的业务校验结论。"""
    await _write_json_log(context, "05_validation.json", payload)


def build_exclusion_instruction() -> str:
    """非正文 block 排除指引（与规划输出顶层 excluded_block_ids 字段配套）。

    speed / quality 两种规划提示词共用，文案只此一份，避免双处漂移。
    背景：剧本头部的标题/爽点/分隔线等元信息一旦被切成独立分段，
    阶段二拆分模型会为这段「无米之炊」凭空编造分镜（线上事故：分镜重复）。
    """
    return """【非正文 block 排除（excluded_block_ids）】
- 顶层输出 `excluded_block_ids`：列出**不属于剧情正文**的 block——剧名/集标题、爽点/概要/风格/基调/时长等元信息说明、`---` 分隔线、创作备注等。这些 block 不参与分段、不生成任何分镜。
- 对白、旁白、括号动作描述、`[场景 …]` 场景声明行、`场景编号：` 行都属于正文，一律不得排除。
- 整个剧本都是正文时输出空数组 `[]`。
- `excluded_block_ids` 与 segments 的 block_ids 合起来必须覆盖全部 block：每个 block 恰好属于二者其一，不得重复、不得遗漏。"""


def build_declared_duration_instruction() -> str:
    """剧本自述标注总时长的提炼指引（输出顶层 declared_duration_seconds 字段）。

    与 build_exclusion_instruction 同理：speed / quality 两种规划提示词共用，
    文案只此一份，避免双处漂移。
    """
    return """【标注总时长提炼（declared_duration_seconds）】
- 顶层输出 `declared_duration_seconds`：剧本自述的成片预计总时长，统一换算成秒的数字。
- 在标题/头部元信息里找这类标注：「（30秒）」「时长：30秒 / 时长：30s」「预计1分钟」「总时长X秒」「片长X分钟」「片长：约3分钟」「时长90秒左右」等，支持「约/大约/大概」前缀与「左右/上下」后缀等近似写法；剧本没有标注总时长时输出 null。
- 正文/台词里的时间描述（如"他等了30秒"）不是总时长标注，不得提炼。
- 该标注常位于将被 excluded_block_ids 排除的元信息块（剧名/集标题行等）中，仍需正常提炼。"""


def build_dialogue_text_instruction() -> str:
    """分段台词逐字摘录指引（输出 segments[].dialogue_text 字段）。

    与 build_exclusion_instruction / build_declared_duration_instruction 同理：
    speed / quality 两种规划提示词共用，文案只此一份，避免双处漂移。
    背景：2026-12-19 故事板 178 事故——enterprise quality 规划提示词不输出
    dialogue_text，_segment_plan_dialogue_chars 返回 None，时长预算整条退化为
    启发式行过滤（代码判断），而该兜底不认「△」动作标记行，把 374 字符动作
    描写计入台词，段预算虚高到 218.1 秒（落库实际目标仅 106.5 秒），提示词
    据此要求 36~72 镜，单段输出连续 3 次顶满 65536 token 截断 → 段达到重试
    上限 3 进入 paused。补齐本指引让两种模式都由 LLM 判断台词口径。
    """
    return """【分段台词逐字摘录（segments[].dialogue_text）】
- 每个 segment 输出 `dialogue_text`：该段全部台词/旁白的逐字原文拼接，不含角色名、语气/动作标注（如「（低声）」「（皱眉）」）与画面描写。
- 动作/舞台提示行（以 △/▲/※/＊/* 开头或整行被括号包裹）属于画面描写，不得摘录；行内成对引号内的台词照常摘录。
- 仅用于后端估算时长：必须逐字摘录原文，不要改写、概括或补写。
- 该段没有任何台词/旁白时输出空字符串 ""。"""


def build_segment_content_instruction() -> str:
    """分段内容下限指引（禁止只有元信息行的空壳 segment）。

    与 build_exclusion_instruction 等同理：speed / quality 两种规划提示词共用，
    文案只此一份，避免双处漂移。
    背景：2026-12-19 故事板 180 事故——anchorize_script 按空行切自然段，剧本的
    「[场景 …] + 场景编号：2-2」恰好独立成一个 block；quality 规划把它单独切成
    seg_0001（标题「焦黑库房现场开场」），原文仅 23 字符、剧情内容为 0，阶段二
    仍为它凭空编造 4 个镜头 31 秒。与 2026-09「纯标题段」事故（工作流 1646 /
    任务 656）同型：那次用排除指引（纯提示词）修好，本次同理——元信息 block
    既不得排除（属正文），也不得单独成段，只能并入相邻剧情段。
    """
    return """【分段内容下限（禁止纯元信息空壳段）】
- 每个 segment 必须包含实际剧情内容：对白、旁白或动作描写。
- 场景声明行等元信息 block（`[场景 …]`、`场景编号：` 行，以及 `时间：/地点：/人物：/场景：/幕：/场：/章节：/备注：/BGM：/音效：` 等头部行）**不得单独成段**，必须与其紧随的剧情 block 归入同一个 segment。
- 判断依据是 block 的原文内容而非 block 数量：只含上述元信息行的 segment 即使 block_ids 非空也视为无效——阶段二会因没有可拍的剧情内容而凭空编造分镜（2026-12-19 故事板 180 事故）。
- 宁可把段切得稍长，也不要切出没有剧情内容的空壳段。"""


def build_planning_prompt(
    anchors: List[Dict[str, Any]],
    max_output_tokens: int = ScriptSplitConstants.SEGMENT_MAX_OUTPUT_TOKENS,
) -> str:
    """构建语义分段规划提示词。"""
    anchors_text = json.dumps(anchors, ensure_ascii=False, indent=2)
    return f"""你是一个剧本分段规划专家。下面是已经锚点化的完整剧本（按原文顺序排列的 block 列表）。
你的任务是把全部 block 划分为若干连续的**语义分段**，供后续逐段生成分镜。

【分段规则】
- 按场景/幕/地点/时间变化、完整叙事单元、对白轮次、动作—反应关系划分。
- 保持空间连续性与人物位置连续性。
- 不在一句对白、一个连续动作或关键转场中间切断。
- **严禁**用「每 N 个字符一段」或「每 N 个 block 一段」机械切割。
- 每个 segment 对应的原文字符总数不得超过 {ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS}；
  请在不破坏对白、连续动作和关键转场的前提下选择语义边界。
- 优先保证语义完整，但避免把大量高复杂度 spatial_layout 内容堆在同一段导致输出超限。
- 单段预估输出 token 不应超过 {max_output_tokens}。

{build_exclusion_instruction()}

{build_declared_duration_instruction()}

{build_dialogue_text_instruction()}

{build_segment_content_instruction()}

【输出格式】只输出纯 JSON，不要 markdown 标记，不要解释文字：
{{
  "schema_version": 1,
  "declared_duration_seconds": 30,
  "excluded_block_ids": [],
  "segments": [
    {{
      "segment_id": "seg_0001",
      "block_ids": ["block_0001", "block_0002"],
      "title": "该段简短标题",
      "summary": "该段发生了什么（一句话）",
      "continuity_notes": "结束时人物位置/空间状态（供下段参考）",
      "dialogue_text": "该段全部台词/旁白的逐字原文拼接（不含角色名/语气标注/画面描写）；无台词的段输出空字符串"
    }}
  ]
}}

【约束】
- segments 与 excluded_block_ids 合起来覆盖全部 block，每个 block 恰好属于其一。
- segment 顺序必须与原文一致。
- block_ids 必须来自下方锚点列表，连续不跳越。
- segment_id 全局唯一，按顺序编号 seg_0001、seg_0002……

【锚点化剧本】
```json
{anchors_text}
```
"""


def _strip_markdown(content: str) -> str:
    """移除可能的 markdown 代码块标记。"""
    s = content.strip()
    if s.startswith("```json"):
        s = s[7:]
    if s.startswith("```"):
        s = s[3:]
    if s.endswith("```"):
        s = s[:-3]
    return s.strip()


def compose_planning_prompt(
    anchors: List[Dict[str, Any]],
    prompt_override: Optional[str] = None,
    feedback: Optional[str] = None,
) -> str:
    """组装规划提示词。

    prompt_override（enterprise quality 等自定义提示词）统一追加非正文排除
    与标注总时长提炼两段共享指引，避免各模式自行维护造成漂移。历史上
    只注入了排除指引，quality 模式规划从未输出 declared_duration_seconds，
    总分镜时长控制因此退化为台词锚定口径（线上事故：3 分钟自述剧本拆出
    8.9 分钟）。feedback 为上轮规划校验失败的修正反馈。
    """
    prompt = prompt_override or build_planning_prompt(anchors)
    if prompt_override:
        # enterprise 代码不进 git，在核心仓库的必经点统一注入，避免双处维护。
        prompt = (
            f"{prompt}\n\n{build_exclusion_instruction()}"
            f"\n\n{build_declared_duration_instruction()}"
            f"\n\n{build_dialogue_text_instruction()}"
            f"\n\n{build_segment_content_instruction()}"
        )
    if feedback:
        prompt = f"{prompt}\n\n【上轮规划反馈，请修正】\n{feedback}\n\n请重新输出完整分段计划 JSON。"
    return prompt


async def plan_segments(
    anchors: List[Dict[str, Any]],
    model: str,
    auth_token: Optional[str],
    vendor_id: Optional[int],
    model_id: Optional[int],
    enable_thinking: bool = False,
    thinking_effort: str = "medium",
    temperature: float = 0.3,
    timeout_seconds: int = ScriptSplitConstants.LLM_TIMEOUT_SECONDS,
    feedback: Optional[str] = None,
    log_context: Optional[SegmentPlanLogContext] = None,
    prompt_override: Optional[str] = None,
) -> Tuple[Dict[str, Any], Optional[str]]:
    """调用模型生成语义分段计划。

    Returns:
        (plan, finish_reason): plan 解析失败时返回 ({}, finish_reason)。
        finish_reason 用于判断是否 MAX_TOKENS 截断。
    """
    prompt = compose_planning_prompt(anchors, prompt_override, feedback)

    messages = [
        {"role": "user", "content": prompt},
    ]
    await _write_json_log(log_context, "01_anchors.json", anchors)
    await _write_diagnostic_file(log_context, "02_prompt.txt", prompt)
    llm_client = get_llm_client(model, vendor_id=vendor_id)

    async def _call():
        return await asyncio.to_thread(
            llm_client.call_api,
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=ScriptSplitConstants.SEGMENT_MAX_OUTPUT_TOKENS,
            auth_token=auth_token,
            vendor_id=vendor_id,
            model_id=model_id,
            enable_thinking=enable_thinking,
            thinking_effort=thinking_effort,
        )

    try:
        response = await asyncio.wait_for(_call(), timeout=timeout_seconds)
    except Exception:
        await _write_diagnostic_file(log_context, "03_raw_response.txt", "")
        raise
    finish_reason = None
    try:
        finish_reason = response.choices[0].finish_reason
    except Exception:
        pass
    content = response.choices[0].message.content if response.choices else ""
    await _write_diagnostic_file(log_context, "03_raw_response.txt", content)
    cleaned = _strip_markdown(content)
    try:
        plan = json.loads(cleaned)
        await _write_json_log(log_context, "04_parsed_plan.json", plan)
        return plan, finish_reason
    except json.JSONDecodeError as e:
        if log_context is not None:
            log_context.parse_error = str(e)
        logger.warning("segment plan JSON parse failed: %s", e)
        return {}, finish_reason


__all__ = [
    "SegmentPlanLogContext",
    "build_declared_duration_instruction",
    "build_dialogue_text_instruction",
    "build_exclusion_instruction",
    "build_planning_prompt",
    "build_segment_content_instruction",
    "compose_planning_prompt",
    "create_plan_log_context",
    "plan_segments",
    "write_plan_validation_log",
]
