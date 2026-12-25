"""Tests for script_split_planner (anchorize + plan validation).

见 docs/script/script_parser_incremental_split_design.md §20.1。
"""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from services.script_split_planner import (
    anchorize_script,
    validate_segment_plan,
    extract_script_title_from_excluded,
    plan_to_segments,
)
from config.constant import ScriptSplitConstants
from llm.script_segment_planner import (
    build_dialogue_text_instruction,
    build_exclusion_instruction,
    build_planning_prompt,
    build_segment_content_instruction,
    compose_planning_prompt,
)


# ---- 锚点化 ----

def test_anchorize_preserves_content_and_order():
    script = "## 场景1：主卧 - 清晨\n晨光透过窗帘。\n\n苏晚醒来。\n\n林诚熟睡。"
    blocks = anchorize_script(script)
    assert len(blocks) >= 2
    # 拼接所有 block 内容（用双换行）应等于原文（去除首尾）
    rejoined = "\n\n".join(b["content"] for b in blocks)
    assert rejoined == script
    # block_id 按序递增
    for i, b in enumerate(blocks):
        assert b["block_id"] == f"block_{i+1:04d}"


def test_anchorize_empty():
    assert anchorize_script("") == []


def test_anchorize_no_blank_lines():
    """无空行也无标记 → 整篇一个 block。"""
    script = "第一行\n第二行\n第三行"
    blocks = anchorize_script(script)
    assert len(blocks) == 1
    assert blocks[0]["content"] == "第一行\n第二行\n第三行"


def test_anchorize_scene_marker_forces_boundary():
    script = "开场内容\n## 场景2：客厅\n客厅剧情"
    blocks = anchorize_script(script)
    # 场景标记应触发分段
    assert len(blocks) >= 2


def test_anchorize_oversized_no_blank_line_script_split():
    """超长无空行剧本（docx 粘贴丢空行）应被切细到 SEGMENT_MAX_SOURCE_CHARS 以内。

    2026-11-02 task 286/287 事故：docx 粘贴的剧本空行全部丢失且场景标记
    非 markdown 格式，整篇 2526 字成为一个 block；分段校验要求 block 恰好
    归属一段，quality 编译又要求 segment 原文 ≤ 上限，规划陷入无解死锁，
    PLAN_MAX_RETRIES 耗尽后任务暂停在 5%。锚点化必须兜底切细超长 block。
    """
    script = "\n".join(
        f"（【镜头{i}｜全景】李牧看着远方的九幽宗山门，心中杀机渐起。）"
        for i in range(200)
    )
    assert len(script) > ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS
    blocks = anchorize_script(script)
    assert len(blocks) > 1
    # 每个 block 都不超上限
    for b in blocks:
        assert len(b["content"]) <= ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS
    # 内容与顺序不变：切分点含行尾换行，顺序拼接可还原 rstrip 后的原文
    assert "".join(b["content"] for b in blocks) == script
    # block_id 按序递增；切细产生的多个 block 共享原行号范围
    total_lines = len(script.splitlines())
    for i, b in enumerate(blocks):
        assert b["block_id"] == f"block_{i+1:04d}"
        assert b["start_line"] == 1 and b["end_line"] == total_lines


def test_anchorize_oversized_single_paragraph_split_by_sentence():
    """超长且无换行的自然段按句读切细，不改变内容与顺序。"""
    sentence = "李牧拿出修真界律法卷册，天条显化压制赵无极修为。"
    script = sentence * 70
    assert len(script) > ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS
    blocks = anchorize_script(script)
    assert len(blocks) > 1
    for b in blocks:
        assert len(b["content"]) <= ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS
    assert "".join(b["content"] for b in blocks) == script


def test_anchorize_oversized_paragraph_keeps_short_blocks_untouched():
    """未超限的自然段不受兜底切分影响（行为与历史一致）。"""
    script = "第一行\n第二行\n第三行"
    blocks = anchorize_script(script)
    assert len(blocks) == 1
    assert blocks[0]["content"] == "第一行\n第二行\n第三行"


def test_anchorize_provides_backend_char_count():
    """char_count 由后端精确计算，等于 content 字符数（含空白），切细后同样成立。"""
    script = "## 场景1：主卧 - 清晨\n晨光透过窗帘。\n\n苏晚醒来。\n\n林诚熟睡。"
    blocks = anchorize_script(script)
    assert blocks
    for b in blocks:
        assert b["char_count"] == len(b["content"])


def test_anchorize_char_count_matches_backend_join_formula():
    """段字数口径：sum(char_count) + 2*(n-1) 必须等于后端空行拼接后的实际长度。

    quality 编译与 plan_to_segments 都用空行拼接各 block 后 len() 硬校验
    SEGMENT_MAX_SOURCE_CHARS；提示词公式与它不一致会让模型算出来不超限、
    后端却判超限（segment exceeds 1500 characters）。
    """
    script = "第一段内容。\n\n第二段内容。\n\n第三段内容。"
    blocks = anchorize_script(script)
    n = len(blocks)
    assert n >= 2
    joined = "\n\n".join(b["content"] for b in blocks)
    assert sum(b["char_count"] for b in blocks) + 2 * (n - 1) == len(joined)


# ---- 计划校验 ----

def _make_anchors(n=4):
    return [
        {"block_id": f"block_{i+1:04d}", "start_line": i+1, "end_line": i+1,
         "content_sha256": f"h{i}", "content": f"内容{i+1}"}
        for i in range(n)
    ]


def test_valid_plan():
    anchors = _make_anchors(4)
    plan = {"schema_version": 1, "segments": [
        {"segment_id": "seg_0001", "block_ids": ["block_0001", "block_0002"]},
        {"segment_id": "seg_0002", "block_ids": ["block_0003", "block_0004"]},
    ]}
    ok, errors = validate_segment_plan(plan, anchors)
    assert ok, f"应通过，错误: {errors}"
    assert errors == []


def test_plan_missing_block():
    anchors = _make_anchors(4)
    plan = {"segments": [
        {"segment_id": "seg_0001", "block_ids": ["block_0001", "block_0002"]},
        # 漏了 block_0003, block_0004
    ]}
    ok, errors = validate_segment_plan(plan, anchors)
    assert not ok
    assert any(e["code"] == "block_not_covered" for e in errors)


def test_plan_duplicate_block():
    anchors = _make_anchors(4)
    plan = {"segments": [
        {"segment_id": "seg_0001", "block_ids": ["block_0001", "block_0002"]},
        {"segment_id": "seg_0002", "block_ids": ["block_0002", "block_0003", "block_0004"]},
    ]}
    ok, errors = validate_segment_plan(plan, anchors)
    assert not ok
    assert any(e["code"] == "block_id_duplicate" for e in errors)


def test_plan_overlap_segments():
    anchors = _make_anchors(4)
    plan = {"segments": [
        {"segment_id": "seg_0001", "block_ids": ["block_0001", "block_0003"]},
        {"segment_id": "seg_0002", "block_ids": ["block_0002", "block_0004"]},
    ]}
    ok, errors = validate_segment_plan(plan, anchors)
    assert not ok
    # seg_0002 的 block_0002 顺序早于 seg_0001 的 block_0003 → 重叠
    assert any(e["code"] in ("segment_overlap", "segment_block_disorder") for e in errors)


def test_plan_empty_segment():
    anchors = _make_anchors(4)
    plan = {"segments": [
        {"segment_id": "seg_0001", "block_ids": []},
        {"segment_id": "seg_0002", "block_ids": ["block_0001", "block_0002", "block_0003", "block_0004"]},
    ]}
    ok, errors = validate_segment_plan(plan, anchors)
    assert not ok
    assert any(e["code"] == "segment_empty" for e in errors)


def test_plan_unknown_block_id():
    anchors = _make_anchors(2)
    plan = {"segments": [
        {"segment_id": "seg_0001", "block_ids": ["block_0001", "block_9999"]},
        {"segment_id": "seg_0002", "block_ids": ["block_0002"]},
    ]}
    ok, errors = validate_segment_plan(plan, anchors)
    assert not ok
    assert any(e["code"] == "block_id_unknown" for e in errors)


def test_plan_ignores_legacy_estimated_shot_count():
    anchors = _make_anchors(2)
    plan = {"segments": [
        {"segment_id": "seg_0001", "block_ids": ["block_0001"], "estimated_shot_count": 0},
        {"segment_id": "seg_0002", "block_ids": ["block_0002"]},
    ]}
    ok, errors = validate_segment_plan(plan, anchors)
    assert ok
    assert errors == []


def test_planning_prompt_does_not_request_estimated_shot_count():
    prompt = build_planning_prompt(_make_anchors(2))

    assert "estimated_shot_count" not in prompt
    assert "目标镜头数" not in prompt


def test_standard_strategy_build_planning_prompt_ignores_db_locations():
    """社区版 plan 为纯分段（schema v1），不产出 location；db_locations 参数仅做签名兼容。"""
    from services.script_split_strategy import StandardScriptSplitStrategy

    strategy = StandardScriptSplitStrategy()
    anchors = _make_anchors(2)
    # 旧签名仍可用
    assert strategy.build_planning_prompt(anchors, 65536) is None
    # 新签名（带 db_locations）向后兼容，社区版不构造 location prompt
    assert strategy.build_planning_prompt(
        anchors, 65536, db_locations=[{"id": 1, "name": "露台"}]
    ) is None


def test_plan_duplicate_segment_id():
    anchors = _make_anchors(2)
    plan = {"segments": [
        {"segment_id": "seg_0001", "block_ids": ["block_0001"]},
        {"segment_id": "seg_0001", "block_ids": ["block_0002"]},
    ]}
    ok, errors = validate_segment_plan(plan, anchors)
    assert not ok
    assert any(e["code"] == "segment_id_duplicate" for e in errors)


# ---- excluded_block_ids（非正文 block 排除）----

def _make_script_anchors():
    """模拟剧本头部元信息 + 正文的锚点结构。"""
    return [
        {"block_id": "block_0001", "start_line": 1, "end_line": 1,
         "content_sha256": "h1", "content": "# 第1集：《新来的保安有点怪》"},
        {"block_id": "block_0002", "start_line": 3, "end_line": 3,
         "content_sha256": "h2", "content": "## 核心爽点：商业洞察力降维打击"},
        {"block_id": "block_0003", "start_line": 5, "end_line": 5,
         "content_sha256": "h3", "content": "---"},
        {"block_id": "block_0004", "start_line": 7, "end_line": 8,
         "content_sha256": "h4", "content": "[场景 凌云大厦大厅 清晨]\n场景编号：A1"},
        {"block_id": "block_0005", "start_line": 10, "end_line": 10,
         "content_sha256": "h5", "content": "赵志高（叉着腰，大声呵斥）：李保国！你看看你扫的什么地！"},
    ]


def test_plan_with_excluded_header_blocks_ok():
    """头部标题/爽点/分隔线被排除，segments 覆盖正文 → 通过。"""
    anchors = _make_script_anchors()
    plan = {
        "schema_version": 1,
        "excluded_block_ids": ["block_0001", "block_0002", "block_0003"],
        "segments": [
            {"segment_id": "seg_0001", "block_ids": ["block_0004", "block_0005"]},
        ],
    }
    ok, errors = validate_segment_plan(plan, anchors)
    assert ok, f"应通过，错误: {errors}"
    assert errors == []


def test_plan_without_excluded_field_keeps_legacy_behavior():
    """旧模型输出无 excluded_block_ids 字段 → 行为与历史一致（必须全覆盖）。"""
    anchors = _make_script_anchors()
    plan = {"segments": [
        {"segment_id": "seg_0001", "block_ids": ["block_0004", "block_0005"]},
    ]}
    ok, errors = validate_segment_plan(plan, anchors)
    assert not ok
    assert any(e["code"] == "block_not_covered" for e in errors)


def test_plan_excluded_unknown_block_id():
    anchors = _make_anchors(2)
    plan = {
        "excluded_block_ids": ["block_9999"],
        "segments": [
            {"segment_id": "seg_0001", "block_ids": ["block_0001", "block_0002"]},
        ],
    }
    ok, errors = validate_segment_plan(plan, anchors)
    assert not ok
    assert any(e["code"] == "block_id_unknown" for e in errors)


def test_plan_excluded_invalid_type():
    anchors = _make_anchors(2)
    plan = {
        "excluded_block_ids": "block_0001",
        "segments": [
            {"segment_id": "seg_0001", "block_ids": ["block_0001", "block_0002"]},
        ],
    }
    ok, errors = validate_segment_plan(plan, anchors)
    assert not ok
    assert any(e["code"] == "excluded_block_ids_invalid" for e in errors)


def test_plan_excluded_same_block_twice():
    anchors = _make_script_anchors()
    plan = {
        "excluded_block_ids": ["block_0001", "block_0001"],
        "segments": [
            {"segment_id": "seg_0001", "block_ids": ["block_0002", "block_0003",
                                                     "block_0004", "block_0005"]},
        ],
    }
    ok, errors = validate_segment_plan(plan, anchors)
    assert not ok
    assert any(e["code"] == "block_id_duplicate" for e in errors)


def test_plan_excluded_conflicts_with_segment():
    """同一 block 同时出现在 excluded 与 segment → 报重复。"""
    anchors = _make_script_anchors()
    plan = {
        "excluded_block_ids": ["block_0001"],
        "segments": [
            {"segment_id": "seg_0001", "block_ids": ["block_0001", "block_0002",
                                                     "block_0003", "block_0004",
                                                     "block_0005"]},
        ],
    }
    ok, errors = validate_segment_plan(plan, anchors)
    assert not ok
    assert any(e["code"] == "block_id_duplicate" for e in errors)


def test_plan_excluded_all_blocks_leaves_no_segments():
    """全部 block 被排除 → segments 为空，报 plan_all_blocks_excluded（专门错误码）。"""
    anchors = _make_anchors(2)
    plan = {
        "excluded_block_ids": ["block_0001", "block_0002"],
        "segments": [],
    }
    ok, errors = validate_segment_plan(plan, anchors)
    assert not ok
    assert any(e["code"] == "plan_all_blocks_excluded" for e in errors)
    assert all("剧本" in e["message"] for e in errors if e["code"] == "plan_all_blocks_excluded")


def test_plan_no_segments_without_full_exclusion_keeps_generic_code():
    """segments 缺失/为空且未全排除 → 保持通用 plan_no_segments。"""
    anchors = _make_anchors(2)
    ok, errors = validate_segment_plan({}, anchors)
    assert not ok
    assert any(e["code"] == "plan_no_segments" for e in errors)

    ok, errors = validate_segment_plan({"segments": [], "excluded_block_ids": ["block_0001"]}, anchors)
    assert not ok
    assert any(e["code"] == "plan_no_segments" for e in errors)


def test_extract_script_title_from_excluded():
    anchors = _make_script_anchors()
    title = extract_script_title_from_excluded(anchors[:3])
    assert title == "第1集：《新来的保安有点怪》"


def test_extract_script_title_prefers_first_heading():
    blocks = [
        {"block_id": "block_0001", "content": "---"},
        {"block_id": "block_0002", "content": "## 核心爽点：降维打击"},
        {"block_id": "block_0003", "content": "# 第2集"},
    ]
    assert extract_script_title_from_excluded(blocks) == "核心爽点：降维打击"


def test_extract_script_title_empty_when_no_heading():
    assert extract_script_title_from_excluded(
        [{"block_id": "block_0001", "content": "---"}]
    ) == ""
    assert extract_script_title_from_excluded([]) == ""
    assert extract_script_title_from_excluded(None) == ""


def test_planning_prompt_contains_exclusion_instruction():
    prompt = build_planning_prompt(_make_script_anchors())
    assert "excluded_block_ids" in prompt
    # 正文类内容明确禁止排除
    assert "[场景" in prompt
    assert "场景编号" in prompt
    # 输出格式示例包含新字段
    assert '"excluded_block_ids": []' in prompt


def test_exclusion_instruction_is_self_contained():
    """共享指引可独立注入 enterprise 自定义提示词（prompt_override 路径）。"""
    instruction = build_exclusion_instruction()
    assert "excluded_block_ids" in instruction
    assert "不得排除" in instruction


def test_override_prompt_injects_shared_instructions():
    """自定义提示词（enterprise quality 等）必须同时注入三段共享指引。

    回归：历史上只注入排除指引，quality 模式规划从不输出
    declared_duration_seconds，总分镜时长控制退化为台词锚定口径
    （线上事故：3 分钟自述剧本拆出 8.9 分钟）。
    回归：2026-12-19 故事板 178——quality 规划同样不输出 dialogue_text，
    段预算整条退化为启发式行过滤（代码判断），不认「△」动作标记行，
    预算虚高到 218.1 秒（落库实际目标 106.5 秒），输出顶满 65536 token
    连续 3 次截断 → 段达到重试上限 3 进入 paused。
    """
    prompt = compose_planning_prompt(
        _make_script_anchors(), prompt_override="自定义质量模式提示词")
    assert "自定义质量模式提示词" in prompt
    assert "excluded_block_ids" in prompt
    assert "declared_duration_seconds" in prompt
    assert "dialogue_text" in prompt
    assert "不得单独成段" in prompt
    assert prompt.index("自定义质量模式提示词") < prompt.index("excluded_block_ids")


def test_segment_content_instruction_forbids_meta_only_segments():
    """分段内容下限指引可独立注入，且与排除指引不冲突（元信息不得排除、也不得单独成段）。

    回归：2026-12-19 故事板 180——anchorize 按空行切自然段，「[场景 …] + 场景编号：」
    独立成 block；quality 规划把它单独切成 seg_0001（原文仅 23 字符、剧情内容为 0），
    阶段二仍凭空编造 4 镜 31 秒。与 2026-09「纯标题段」事故同型。
    """
    instruction = build_segment_content_instruction()
    assert "不得单独成段" in instruction
    assert "场景编号" in instruction
    assert "凭空编造" in instruction
    # 默认 speed 提示词内嵌同一份文案（文案只此一份）
    assert build_segment_content_instruction() in build_planning_prompt(_make_script_anchors())


def test_segment_content_instruction_expands_segment_capacity():
    instruction = build_segment_content_instruction()
    assert "目标单段原文长度约 700~1300 字" in instruction
    assert "正文总量 ≤1500 字且全篇只有一个物理空间：优先 1 个 segment" in instruction
    assert "正文总量 >1500 且 ≤1800 字且全篇只有一个物理空间：优先 2 个 segment" in instruction
    assert "相邻两个 segment 的主物理空间不同" in instruction
    assert "spatial_scope.primary_space_unit_id" in instruction
    assert "related_space_unit_ids" in instruction
    assert "{SEGMENT_MAX_SOURCE_CHARS}" not in instruction
    assert str(ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS) in instruction

    default_prompt = build_planning_prompt(_make_script_anchors())
    assert "对白轮次与动作细节交由下游拆成镜头组" in default_prompt
    override_prompt = compose_planning_prompt(
        _make_script_anchors(), prompt_override="自定义质量模式提示词"
    )
    assert instruction in override_prompt


def test_segment_content_instruction_has_single_merge_criterion():
    """1300~1500 区间只保留一条合并判据，段数目标服从它，不得再出现冲突档位。"""
    instruction = build_segment_content_instruction()
    limit = str(ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS)
    assert "合并后 ≤1300 字：优先合并成 1 个 segment" in instruction
    assert f"合并后 >1300 且 ≤{limit} 字（硬上限）：仍可合并成 1 个 segment" in instruction
    assert f"合并后 >{limit} 字：必须拆段，不得合并" in instruction
    assert f"正文总量 ≤{limit} 字且全篇只有一个物理空间：优先 1 个 segment" in instruction
    # 旧冲突档位与不可执行的模糊表述都不得残留
    assert "正文总量 >1300 且 ≤1800 字" not in instruction
    assert "一般不超过 2 段" not in instruction


def test_dialogue_text_instruction_is_self_contained():
    """台词摘录指引可独立注入（prompt_override 路径），且与动作标记口径一致。"""
    instruction = build_dialogue_text_instruction()
    assert "dialogue_text" in instruction
    assert "逐字摘录" in instruction
    # 与后端启发式兜底同口径：△ 等动作标记行是画面描写，不得计入台词
    assert "△" in instruction


def test_default_prompt_embeds_dialogue_text_instruction():
    """默认 speed 提示词内嵌同一份台词摘录指引（文案只此一份）。"""
    prompt = build_planning_prompt(_make_script_anchors())
    assert "dialogue_text" in prompt
    assert build_dialogue_text_instruction() in prompt


def test_compose_prompt_without_override_keeps_default():
    """无 prompt_override 时使用默认 speed 提示词（自身已内嵌两段指引）。"""
    prompt = compose_planning_prompt(_make_script_anchors())
    assert "excluded_block_ids" in prompt
    assert "declared_duration_seconds" in prompt


def test_compose_prompt_appends_feedback_last():
    """上轮规划反馈拼在末尾，不覆盖已注入的共享指引。"""
    prompt = compose_planning_prompt(
        _make_script_anchors(),
        prompt_override="自定义提示词",
        feedback="segment 覆盖不完整",
    )
    assert "上轮规划反馈，请修正" in prompt
    assert "declared_duration_seconds" in prompt
    assert prompt.index("declared_duration_seconds") < prompt.index("上轮规划反馈")


# ---- plan_to_segments ----

def test_plan_to_segments():
    anchors = _make_anchors(4)
    plan = {"segments": [
        {"segment_id": "seg_A", "block_ids": ["block_0001", "block_0002"]},
        {"segment_id": "seg_B", "block_ids": ["block_0003", "block_0004"]},
    ]}
    segs = plan_to_segments(plan, anchors)
    assert len(segs) == 2
    assert segs[0]["segment_index"] == 1
    assert segs[0]["segment_id"] == "seg_A"
    assert "内容1" in segs[0]["source_content"]
    assert "内容3" in segs[1]["source_content"]


def test_plan_to_segments_keeps_llm_boundary_when_under_hard_limit():
    anchors = _make_anchors(2)
    plan = {"segments": [
        {"segment_id": "seg_A", "block_ids": ["block_0001", "block_0002"]},
    ]}

    segs = plan_to_segments(plan, anchors)

    assert len(segs) == 1
    assert segs[0]["segment_id"] == "seg_A"


def test_plan_to_segments_splits_oversized_multi_block_range_at_block_boundary():
    anchors = [
        {"block_id": "block_0001", "content": "甲" * 800},
        {"block_id": "block_0002", "content": "乙" * 800},
    ]
    plan = {"segments": [
        {"segment_id": "seg_A", "block_ids": ["block_0001", "block_0002"]},
    ]}

    segs = plan_to_segments(plan, anchors)

    assert len(segs) == 2
    assert [seg["source_block_ids"] for seg in segs] == [
        ["block_0001"],
        ["block_0002"],
    ]
    assert all(
        len(seg["source_content"]) <= ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS
        for seg in segs
    )
    assert "\n\n".join(seg["source_content"] for seg in segs) == "甲" * 800 + "\n\n" + "乙" * 800


def test_plan_to_segments_splits_single_oversized_block_without_losing_text():
    source = "甲说完一句话。" * 220
    anchors = [{"block_id": "block_0001", "content": source}]
    plan = {"segments": [
        {"segment_id": "seg_A", "block_ids": ["block_0001"]},
    ]}

    segs = plan_to_segments(plan, anchors)

    assert len(segs) > 1
    assert all(
        len(seg["source_content"]) <= ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS
        for seg in segs
    )
    assert "".join(seg["source_content"] for seg in segs) == source
