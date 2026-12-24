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
    """分段职责、空间边界与容量指引，并禁止只有元信息行的空壳 segment。

    与 build_exclusion_instruction 等同理：speed / quality 两种规划提示词共用，
    文案只此一份，避免双处漂移。
    背景：2026-12-19 故事板 180 事故——anchorize_script 按空行切自然段，剧本的
    「[场景 …] + 场景编号：2-2」恰好独立成一个 block；quality 规划把它单独切成
    seg_0001（标题「焦黑库房现场开场」），原文仅 23 字符、剧情内容为 0，阶段二
    仍为它凭空编造 4 个镜头 31 秒。与 2026-09「纯标题段」事故（工作流 1646 /
    任务 656）同型：那次用排除指引（纯提示词）修好，本次同理——元信息 block
    既不得排除（属正文），也不得单独成段，只能并入相邻剧情段。
    """
    return f"""【分段职责、空间边界与容量规则（高优先级·必须遵守）】

零、字数口径（char_count，由后端精确计算，禁止自行数字符）
1. 每个 block 的 `char_count` 是后端算好的原文字符数（含空白与换行），直接读取即可。
2. 一个 segment 的原文字符总数 = 该段全部 block 的 `char_count` 之和 + 2 ×（block 数 − 1）。后端用空行拼接各 block，每个拼接处占 2 个字符；单 block 段没有拼接开销。
3. 本指引中所有“字数”判断一律按该公式累加，不要凭印象估算；合并后超过 {ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS} 会被后端编译直接拒绝。

一、segment 的职责与总优先级
1. segment 是“供下游拆镜的大段原文批次”，不是分镜组（shot_group），也不是单个剧情小节拍。下游拆镜模型会自行把每个 segment 拆成多个 shot_group 和 shots。
2. 冲突时的规则优先级（从高到低严格执行）：
   - 第一优先：block 覆盖完整不重复、顺序连续、每段原文不超过 {ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS} 字、无纯元信息空壳段；
   - 第二优先：跨不同物理空间的依赖关系正确（禁止跨空间错误继承站位），且合并段空间契约字段能覆盖段内所有物理空间；
   - 第三优先：在同一物理空间内部尽量扩大单段容量、减少 segment 总数；不为凑段长而乱跨空间硬切或乱并。
3. 纯元信息空壳段防护：
   - 每个 segment 必须包含实际剧情内容：对白、旁白或动作描写。
   - 场景声明行等元信息 block（`[场景 …]`、`场景编号：` 行，以及 `时间：/地点：/人物：/场景：/幕：/场：/章节：/备注：/BGM：/音效：` 等头部行）**不得单独成段**，必须与其紧随的剧情 block 归入同一个 segment。
   - 判断依据是 block 的原文内容而非 block 数量：只含上述元信息行的 segment 即使 block_ids 非空也视为无效——阶段二会因没有可拍的剧情内容而凭空编造分镜。
   - 宁可把段切得稍长，也不要切出没有剧情内容的空壳段。

二、先区分“同一物理空间”还是“不同物理空间”
1. 同一物理空间：地点/空间单元相同（对应相同 location_db_id 或相同 space_unit）。即使剧本里时间从清晨变到深夜、灯光明暗变化（如“前厅-清晨”与“前厅-深夜”），只要物理房间/空间没变，仍属于同一物理空间，不构成切新 segment 的理由。
2. 不同物理空间：剧本场景切换到了不同的房间、不同建筑区域或室外不同地点（对应不同 location_db_id 或不同空间单元）。
3. 剧情先后顺序不等于空间依赖：A 空间演完接着演 B 空间，虽然在原文里一前一后，但两者空间状态彼此独立，不要因为“B 紧跟在 A 后面”就给 B 挂空间继承。

三、同一物理空间内部：扩大容量、禁止碎切
1. 同一段物理空间内的对白轮次、动作—反应、多个证据依次揭示（如第一格/第二格）、情绪升级、摊牌、结尾灯光/道具钩子，全部属于 segment 内部的镜头素材，不是切新 segment 的理由。
2. 合并判据（唯一判据，第 3 条段数目标服从本条；合并后段原文字符数按零节字数口径累加）：
   - 合并后 ≤1300 字：优先合并成 1 个 segment；
   - 合并后 >1300 且 ≤{ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS} 字（硬上限）：仍可合并成 1 个 segment，但切点必须落在自然的动作/语义停顿处，不得切在一句对白或一个连续动作中间；两段各自都已接近目标容量、合并后明显是两场戏时不强行合并；
   - 合并后 >{ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS} 字：必须拆段，不得合并。
3. 单物理空间短剧本段数目标（正文总量按零节字数口径累加）：
   - 正文总量 ≤{ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS} 字且全篇只有一个物理空间：优先 1 个 segment；
   - 正文总量 >{ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS} 且 ≤1800 字且全篇只有一个物理空间：优先 2 个 segment，切在自然的动作/语义停顿处；
   - 正文总量更长时按每段约 700~1300 字组织，不死卡等长字数，但避免一两百字的小段频繁出现。
4. 目标单段原文长度约 700~1300 字、非跨空间边界段软下限约 400 字；全篇只有一个物理空间且正文不超过硬上限时，允许整篇 1 段超出该目标上限（以第 2 条合并判据为准）。
5. 段长软下限的唯一例外：全篇正文本身不足 400 字时，整篇一段允许低于 400 字；或在多物理空间剧本中，某个物理空间本身是很短的独立场，允许该空间段短于 400 字（见第四节）。

四、不同物理空间之间：默认按空间分段 + mode='none'，允许受控合并极短过渡空间
1. 常规不同物理空间切换：
   - 优先在物理空间切换边界划分 segment，每个 segment 原则上只包含一个主物理空间；不同物理空间普通剧情不强行合并进同一个 segment。
   - 独立短物理空间段可以短于 400 字（例如一场只有 150~300 字的短戏），保持独立 segment 即可，不要为了凑够 400 字把它和另一个地点硬拼进同一段。
2. 跨物理空间段的依赖必须是 mode='none'：
   - 只要相邻两个 segment 的主物理空间不同，后一段的空间依赖必须使用 mode='none'（若当前计划协议包含 spatial_dependency 字段），不得使用 inherit；
   - mode='none' 段之间没有空间继承先后依赖，后端可以让它们并发执行，这比强行挂 inherit 串行等待更快、更准确。
3. 例外：连续多个极短过渡/蒙太奇空间的受控合并（仅当合并后仍 ≤{ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS} 字时允许）
   - 如果连续 2~3 个不同物理空间都只是极短的过场（每个空间只有一两句动作/一句话、合计几十到一百多字、没有复杂人物调度），允许把它们合并成 1 个 segment 以减少碎片段；
   - 一旦这样跨空间合并，合并段内部包含多个空间，必须在空间字段里如实声明全部涉及空间（见第六节），并且该合并段与其前后 segment 的衔接按实际空间连续性判断：只要起始物理空间与上游结束物理空间不同，就必须 mode='none'；
   - 如果不确定能否填全多空间字段，宁可不合并这些跨空间小段，分别成段并用 mode='none'，禁止“合并了多个空间却只声明一个空间”。

五、空间继承依赖（spatial_dependency）硬规则（若当前协议含该字段）
1. mode='inherit' 只允许用在：相邻两段的主物理空间相同、时间连续、人物位置和道具承接关系不变的切点。
2. 出现以下任一情况必须用 mode='none'：
   - 后一段起始物理空间与上一段结束物理空间不同（换场/换房间）；
   - 时间跳跃、闪回、硬切或段间人物位置有未直接承接的变化；
   - 不确定上下游空间状态能否严格对齐时，优先 mode='none'，不要强行 inherit。
3. mode='none' 的独立段必须根据本段原文给全其开场物理空间的初始人物/关键道具空间状态，不能照抄上一段其他空间的结束状态，也不能缺失初始空间单元。

六、输出字段完整性（合并段时必须同步重写，不能只留某一小段字段）
1. title / summary：概括合并后整段完整剧情，禁止只写最后一个节拍标题（例如不能把整段合并后标题还叫“灯灭灯亮”而漏掉前面的对峙）。
2. dialogue_text：必须是合并后所有 block 台词/旁白原文的逐字拼接合集，一句不漏、顺序不变，不要角色名/括号动作，也不要改写成摘要；无台词填空字符串 ""。
3. 若当前计划协议包含空间字段（如 spatial_world / spatial_scope / initial_spatial_state / planned_state_changes）：
   - 顶层 spatial_world.space_units 必须完整包含全剧所有 segment 用到的空间单元（含合并段里的次要空间）；
   - 每个 segment 的 spatial_scope.primary_space_unit_id 为本段主空间；若本段内还出现其他物理空间（包括受控合并的短空间段），必须把其余空间全部列入 related_space_unit_ids；
   - allowed_point_ids 必须是本段实际涉及的所有空间合法点位的合集，不能只给主空间的点位而漏掉段内其他空间的点位；
   - 合并同空间相邻段时：planned_state_changes 按顺序合并去重；段内若发生跨空间移动，必须用空间状态变化字段如实声明，不得省略。

七、输出前自检（输出 JSON 前逐项核对）
- 是否把同一物理空间内的对白轮次、线索揭示、动作节拍误切成了多个 segment？有则合并且按零节字数口径累加后不超 {ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS} 字；
- 是否有主物理空间相同、相邻且合并后仍 ≤{ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS} 字（按零节字数口径累加）的两个小碎段（如 <200 字 + <200 字）没有合并？有则合并；
- 是否有相邻段主物理空间不同却错误使用了 mode='inherit'？有则改为 mode='none'；
- 是否有 segment 内部出现多个物理空间，但 related_space_unit_ids / allowed_point_ids / spatial_world.space_units 漏写了其中一个？有则补全或改为按空间拆段 + mode='none'；
- segments 与 excluded_block_ids 是否完整、连续、不重复地覆盖全部 block，且每段 ≤{ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS} 字？dialogue_text 是否为该段全部台词逐字原文？

【对照示例】
示例 A（单空间不应碎切）：
- 错误：同一前厅 1200 字对峙戏切成“推胶卷(130字)”“规则对话(107字)”“第一格假发(142字)”“二三格笔迹(143字)”“丁绮摊牌(167字)”“灯灭手印(49字)”6 段并全部 inherit。
- 正确：全在同一前厅、原文合计约 1048 字 ≤1300 字（合并判据第一档），合并为 1 个 segment；线索揭示和结尾手印留给下游拆成多个 shot_group 与 shots。

示例 B（多个普通物理空间按空间拆 + mode='none' 并发）：
- 剧本：前厅对峙（约 700 字）→ 暗房验片（约 250 字）→ 门外街头追问（约 180 字），共约 1130 字、3 个不同物理空间。
- 错误：为了凑“总长 ≤1300 字只切 1 段”，把三个不同地点硬塞进 1 段；或切成 3 段但暗房和街头都 inherit 前厅。
- 正确：切成 3 个 segment（seg1 前厅、seg2 暗房、seg3 街头），暗房与街头虽 <400 字但属于独立短物理空间；seg1 mode='none'，seg2 mode='none'（不是 inherit seg1），seg3 mode='none'（不是 inherit seg2），各自带自己开场空间的 initial_spatial_state。三段互不空间继承，后端可并发拆分。

示例 C（极短蒙太奇过场允许受控合并）：
- 剧本：连续 3 个极短过场——巷口空镜（40 字）→ 电梯楼层灯跳变（50 字）→ 天台门被推开（60 字），共约 150 字。
- 正确做法二选一：若三个空间均无复杂站位，可合并为 1 个 segment，并在 spatial_scope.related_space_unit_ids 和 allowed_point_ids 中写全三个空间的单元与点位；若不想跨空间合并，也可拆成 3 个 mode='none' 小段并发。两种都合法，禁止合并后只声明一个空间。"""


def build_planning_prompt(
    anchors: List[Dict[str, Any]],
    max_output_tokens: int = ScriptSplitConstants.SEGMENT_MAX_OUTPUT_TOKENS,
) -> str:
    """构建语义分段规划提示词。"""
    anchors_text = json.dumps(anchors, ensure_ascii=False, indent=2)
    return f"""你是一个剧本分段规划专家。下面是已经锚点化的完整剧本（按原文顺序排列的 block 列表）。
你的任务是把全部 block 划分为若干连续的**语义分段**，供后续逐段生成分镜。

【分段规则】
- 优先按物理空间/场景边界划分；同一物理空间内的连续剧情尽量合并成大段，对白轮次与动作细节交由下游拆成镜头组。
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
每个 block 的 `char_count` 是后端算好的原文字符数（含空白）；段字数按共享指引「零、字数口径」累加，不要自行数字符。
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
