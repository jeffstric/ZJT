"""
Script split planner - 纯函数：锚点化、分段计划校验。

见 docs/script/script_parser_incremental_split_design.md §6。
本模块不依赖 DB / LLM，所有函数纯函数化，便于单元测试。
"""
from typing import List, Dict, Any, Tuple
import hashlib
import re

from config.constant import ScriptSplitConstants

# ---- 锚点化 ----

# 场景/幕标记（复用 script_parser.py 的标记识别思路，但不导入以避免循环依赖）
_SCENE_MARKER_RE = re.compile(r'^#{1,3}\s*(?:场景|Scene)\s*[\d一二三四五六七八九十]', re.IGNORECASE)
_ACT_MARKER_RE = re.compile(r'^#{1,3}\s*(?:幕|Act)\s*[\d一二三四五六七八九十]', re.IGNORECASE)


def anchorize_script(script_content: str) -> List[Dict[str, Any]]:
    """对原始剧本建立稳定锚点。

    锚点优先用自然段（空行分隔的块）；若单段过长，再按场景/幕标记或换行细化。
    超过 SEGMENT_MAX_SOURCE_CHARS 的单 block 按自然边界（空行/换行/句读）切细：
    block 是规划模型不可再分的引用单元——分段校验要求每个 block 恰好归属一段，
    而 quality 编译要求每个 segment 原文不超过该上限，超长 block 会让规划无解
    （重试必败，2026-11-02 task 286/287 事故）。
    锚点化绝不改变原文内容或顺序。每个 block 记录行号范围、内容 sha256、字符数
    char_count 和原文；切细产生的多个 block 共享原 block 的行号范围（仅辅助元数据，
    无下游消费）。

    char_count 由后端精确计算（len(content)，含空白与换行），供规划模型直接累加判断段
    容量，避免模型自行数字符产生误差。段原文字符数口径必须与后端拼接方式一致：
    sum(char_count) + 2 ×（block 数 − 1），因为后端用空行（两个换行符）拼接各 block。
    quality 编译（enterprise contract.py）与 plan_to_segments 都按该口径用 len() 硬校验
    SEGMENT_MAX_SOURCE_CHARS，口径不一致会让模型算出来不超限、后端却判超限。

    见设计文档 §6.1。
    """
    if not script_content:
        return []

    lines = script_content.splitlines()
    blocks: List[Dict[str, Any]] = []
    current: List[str] = []
    start_line = 1

    def _append_blocks(content: str, block_start_line: int, block_end_line: int) -> None:
        max_chars = ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS
        parts = (
            split_text_at_natural_boundaries(content, max_chars)
            if len(content) > max_chars
            else [content]
        )
        for part in parts:
            blocks.append({
                "block_id": f"block_{len(blocks) + 1:04d}",
                "start_line": block_start_line,
                "end_line": block_end_line,
                "content_sha256": hashlib.sha256(part.encode("utf-8")).hexdigest(),
                # 后端精确字符数（含空白）：段容量判断以它为准，口径与编译期 len() 一致
                "char_count": len(part),
                "content": part,
            })

    def _flush(end_line: int):
        nonlocal current
        if not current:
            return
        content = "\n".join(current).rstrip()
        current = []
        if content:
            _append_blocks(content, start_line, end_line)

    # 按空行切自然段；同时尊重场景/幕标记作为强制边界
    for i, line in enumerate(lines, start=1):
        is_marker = bool(_SCENE_MARKER_RE.match(line.strip()) or _ACT_MARKER_RE.match(line.strip()))
        if is_marker and current:
            # 标记行开启新段，先把已积累的冲掉
            _flush(i - 1)
            start_line = i
            current.append(line)
            continue
        if line.strip() == "":
            # 空行：自然段边界
            _flush(i - 1)
            start_line = i + 1
            continue
        current.append(line)
    _flush(len(lines))

    # 兜底：整个剧本无空行且无标记 → 整篇作为起始 block（超长时同样切细）
    if not blocks and script_content.strip():
        _append_blocks(script_content.rstrip(), 1, len(lines))
    return blocks


# ---- 分段计划校验 ----

def validate_segment_plan(
    plan: Dict[str, Any],
    anchors: List[Dict[str, Any]],
) -> Tuple[bool, List[Dict[str, Any]]]:
    """校验模型返回的分段计划。

    见设计文档 §6.4。只验证、不替模型重新分段：
    1. segment_id 唯一且顺序稳定。
    2. 所有 block_id 来自原始锚点集合。
    3. 每个锚点恰好出现一次（归属某个 segment 或 excluded_block_ids）。
    4. 分段顺序与原文一致。
    5. 单个分段的 block_id 连续，不跨未包含文本。
    6. 不允许空分段。
    7. excluded_block_ids（非正文 block，如剧名标题/爽点/分隔线）只做
       结构校验：id 合法、不与分段重复、与 segments 合计覆盖全部锚点；
       内容是否属于非正文由规划模型判断，此处不审核。

    Returns:
        (ok, errors): ok=True 时 errors 为空。
    """
    errors: List[Dict[str, Any]] = []
    if not isinstance(plan, dict):
        return False, [{"code": "plan_not_dict", "message": "分段计划不是合法 JSON 对象"}]

    segments = plan.get("segments")
    if not isinstance(segments, list) or not segments:
        # 区分「全部锚点被排除」：模型认为剧本没有任何正文（全部是标题/概要等
        # 非正文），segments 为空是模型的正确判断而非输出缺陷，重试不会改变结论。
        # 典型诱因是剧本内容被占位文本覆盖（2026-10-15 事故：正文仅剩 13 字探针）。
        # 给出专门错误码与可操作提示，替代含糊的「缺少 segments 数组」。
        raw_excluded_now = plan.get("excluded_block_ids")
        anchor_ids_now = {b["block_id"] for b in anchors}
        if (
            isinstance(segments, list)
            and anchor_ids_now
            and isinstance(raw_excluded_now, list)
            and anchor_ids_now <= set(raw_excluded_now)
        ):
            return False, [{
                "code": "plan_all_blocks_excluded",
                "message": (
                    "模型将剧本全部内容判定为非正文（如标题/概要/占位文本），"
                    "没有可拆分的正文分段；请检查剧本内容是否完整后再重试"
                ),
            }]
        return False, [{"code": "plan_no_segments", "message": "分段计划缺少 segments 数组"}]

    valid_block_ids = [b["block_id"] for b in anchors]
    block_order = {bid: idx for idx, bid in enumerate(valid_block_ids)}
    anchor_set = set(valid_block_ids)

    # 非正文排除区：旧模型输出无该字段，按空集处理（行为与历史完全一致）
    raw_excluded = plan.get("excluded_block_ids")
    if raw_excluded is None:
        raw_excluded = []
    if not isinstance(raw_excluded, list):
        errors.append({"code": "excluded_block_ids_invalid",
                       "message": "excluded_block_ids 必须是 block_id 字符串数组"})
        raw_excluded = []
    excluded_seen: set = set()
    for bid in raw_excluded:
        if not isinstance(bid, str):
            errors.append({"code": "excluded_block_id_invalid", "block_id": bid,
                           "message": f"excluded_block_ids 含非字符串项: {bid!r}"})
            continue
        if bid not in anchor_set:
            errors.append({"code": "block_id_unknown", "block_id": bid,
                           "message": f"excluded block_id 不在原始锚点集合: {bid}"})
            continue
        if bid in excluded_seen:
            errors.append({"code": "block_id_duplicate", "block_id": bid,
                           "message": f"excluded_block_ids 重复包含: {bid}"})
            continue
        excluded_seen.add(bid)

    seen_segment_ids = set()
    seen_block_ids = set()
    prev_max_order = -1

    for i, seg in enumerate(segments):
        if not isinstance(seg, dict):
            errors.append({"code": "segment_not_dict", "segment_index": i,
                           "message": f"第 {i+1} 段不是对象"})
            continue

        seg_id = seg.get("segment_id")
        if not seg_id:
            errors.append({"code": "segment_missing_id", "segment_index": i,
                           "message": f"第 {i+1} 段缺少 segment_id"})
        elif seg_id in seen_segment_ids:
            errors.append({"code": "segment_id_duplicate", "segment_index": i,
                           "segment_id": seg_id, "message": f"segment_id 重复: {seg_id}"})
        else:
            seen_segment_ids.add(seg_id)

        block_ids = seg.get("block_ids")
        if not isinstance(block_ids, list) or not block_ids:
            errors.append({"code": "segment_empty", "segment_index": i,
                           "segment_id": seg_id, "message": "分段为空或缺少 block_ids"})
            continue

        # 校验 block_id 来源合法性 + 连续性 + 顺序
        orders = []
        for bid in block_ids:
            if bid not in anchor_set:
                errors.append({"code": "block_id_unknown", "segment_index": i,
                               "segment_id": seg_id, "block_id": bid,
                               "message": f"block_id 不在原始锚点集合: {bid}"})
                continue
            if bid in excluded_seen:
                errors.append({"code": "block_id_duplicate", "segment_index": i,
                               "segment_id": seg_id, "block_id": bid,
                               "message": f"block_id 同时出现在 excluded_block_ids 与分段中: {bid}"})
                continue
            if bid in seen_block_ids:
                errors.append({"code": "block_id_duplicate", "segment_index": i,
                               "segment_id": seg_id, "block_id": bid,
                               "message": f"block_id 被多段重复包含: {bid}"})
                continue
            seen_block_ids.add(bid)
            orders.append(block_order[bid])

        # 连续性：本段 block 的原文顺序必须递增
        if orders and orders != sorted(orders):
            errors.append({"code": "segment_block_disorder", "segment_index": i,
                           "segment_id": seg_id, "message": "段内 block_id 顺序与原文不一致"})

        # 跨段顺序：本段最小序号必须 > 上一段最大序号
        if orders:
            seg_min = min(orders)
            seg_max = max(orders)
            if seg_min <= prev_max_order:
                errors.append({"code": "segment_overlap", "segment_index": i,
                               "segment_id": seg_id,
                               "message": f"分段与前一区间重叠或乱序"})
            prev_max_order = max(prev_max_order, seg_max)

    # 完整覆盖：每个锚点必须归属某个 segment 或 excluded_block_ids
    missing = anchor_set - seen_block_ids - excluded_seen
    if missing:
        errors.append({"code": "block_not_covered", "block_ids": sorted(missing),
                       "message": f"分段未覆盖全部锚点，缺少 {len(missing)} 个 block"})

    return (len(errors) == 0), errors


def extract_script_title_from_excluded(excluded_blocks: List[Dict[str, Any]]) -> str:
    """从被排除的非正文 block 中提取剧名标题。

    取首个 markdown 标题行（#{1,3} 开头）剥掉 # 前缀；无标题行时返回空串。
    标题 block 被排除后拆分模型看不到剧名，合并阶段用本函数结果回填 script_title。
    """
    for block in excluded_blocks or []:
        content = (block or {}).get("content") or ""
        for line in content.splitlines():
            matched = re.match(r"^#{1,3}\s+(.+)$", line.strip())
            if matched:
                title = matched.group(1).strip()
                if title:
                    return title
    return ""


def split_text_at_natural_boundaries(text: str, max_chars: int) -> List[str]:
    """在不改变字符顺序的前提下，把超长单 block 切到指定上限内。"""
    if max_chars <= 0:
        raise ValueError("max_chars must be positive")
    if len(text) <= max_chars:
        return [text]

    parts: List[str] = []
    offset = 0
    punctuation_re = re.compile(r"[。！？!?；;]")
    while len(text) - offset > max_chars:
        window = text[offset:offset + max_chars]
        cut = window.rfind("\n\n")
        if cut >= 0:
            cut += 2
        else:
            cut = window.rfind("\n")
            if cut >= 0:
                cut += 1
            else:
                matches = list(punctuation_re.finditer(window))
                cut = matches[-1].end() if matches else max_chars
        if cut <= 0:
            cut = max_chars
        parts.append(text[offset:offset + cut])
        offset += cut
    if offset < len(text):
        parts.append(text[offset:])
    return parts


def _segment_record(
    segment_index: int,
    segment_id: str,
    block_ids: List[str],
    content: str,
) -> Dict[str, Any]:
    return {
        "segment_index": segment_index,
        "segment_id": segment_id,
        "source_block_ids": list(block_ids),
        "source_content": content,
        "source_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest() if content else "",
    }


def plan_to_segments(plan: Dict[str, Any], anchors: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """将已校验的计划展开为段记录（按原文顺序）。

    每段包含：segment_index, segment_id, source_block_ids, source_content, source_sha256。
    """
    anchor_map = {b["block_id"]: b for b in anchors}
    result: List[Dict[str, Any]] = []
    segments = plan.get("segments") or []
    max_chars = ScriptSplitConstants.SEGMENT_MAX_SOURCE_CHARS
    for seg_position, seg in enumerate(segments):
        block_ids = seg.get("block_ids") or []
        base_segment_id = seg.get("segment_id", f"seg_{seg_position + 1:04d}")
        groups: List[Tuple[List[str], str]] = []
        current_ids: List[str] = []
        current_content = ""

        def flush_current() -> None:
            nonlocal current_ids, current_content
            if current_ids:
                groups.append((current_ids, current_content))
                current_ids = []
                current_content = ""

        for bid in block_ids:
            a = anchor_map.get(bid)
            if not a:
                continue
            content = a["content"]
            if len(content) > max_chars:
                flush_current()
                for part in split_text_at_natural_boundaries(content, max_chars):
                    groups.append(([bid], part))
                continue

            candidate = content if not current_content else f"{current_content}\n\n{content}"
            if current_ids and len(candidate) > max_chars:
                flush_current()
                current_ids = [bid]
                current_content = content
            else:
                current_ids.append(bid)
                current_content = candidate
        flush_current()

        was_split = len(groups) > 1
        for part_index, (group_ids, group_content) in enumerate(groups, start=1):
            segment_id = (
                f"{base_segment_id}_part_{part_index:02d}"
                if was_split else base_segment_id
            )
            result.append(_segment_record(
                len(result) + 1,
                segment_id,
                group_ids,
                group_content,
            ))
    return result


__all__ = [
    "anchorize_script",
    "validate_segment_plan",
    "extract_script_title_from_excluded",
    "plan_to_segments",
    "split_text_at_natural_boundaries",
]
