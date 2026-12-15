"""reference_images 条目级合并原语（纯函数、零 IO、零重依赖）。

三类写入都归结为同一个动作：「丢掉某些来源的条目，其余保序保留，再追加新条目」。
  - 运行时落库（顶视图 / 对面图）：只丢自己的 source，再追加自己 → merge_entries
  - 入库发布（文件仓 → DB）：系统条目以 DB 为准、草稿条目以文件仓为准
    → merge_published_entries
所有权与规则见 docs/backend/reference_images_ownership.md。
"""
import json
from typing import Any, Dict, Iterable, List

from config.reference_images_constants import ReferenceImagesConstants


def parse_reference_images(raw: Any) -> List[Dict[str, Any]]:
    """text 列 / list / None → 条目列表。非 dict 条目丢弃，坏 JSON 当空。"""
    items = raw
    if isinstance(items, str):
        try:
            items = json.loads(items)
        except (TypeError, ValueError):
            items = []
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def is_system_entry(entry: Any) -> bool:
    """带系统 source 的条目归运行时（DB）所有，桥接写入不得当草稿条目处理。"""
    return (
        isinstance(entry, dict)
        and str(entry.get("source") or "") in ReferenceImagesConstants.SYSTEM_ENTRY_SOURCES
    )


def merge_entries(
    items: Any,
    *,
    drop_sources: Iterable[str],
    append: Iterable[Dict[str, Any]] = (),
) -> List[Dict[str, Any]]:
    """丢掉 source ∈ drop_sources 的条目，其余保序保留，末尾追加 append（拷贝）。"""
    drop = frozenset(drop_sources)
    kept = [
        entry for entry in parse_reference_images(items)
        if str(entry.get("source") or "") not in drop
    ]
    kept.extend(dict(entry) for entry in append)
    return kept


def merge_published_entries(db_raw: Any, draft_raw: Any) -> List[Dict[str, Any]]:
    """入库发布合并（文件仓 → DB）。

    草稿条目在前（保持文件仓顺序，文件仓里混进来的系统条目副本一律忽略），
    系统条目在后（保持 DB 内相对顺序）。草稿在前是因为
    storyboard_location_bootstrap_service._resolve_parent_reference_image 在父场景
    没有默认照片时兜底取 reference_images[0]，系统条目排前会把顶视图 / 对面图
    当成父场景参考图。
    """
    draft = [entry for entry in parse_reference_images(draft_raw) if not is_system_entry(entry)]
    system = [entry for entry in parse_reference_images(db_raw) if is_system_entry(entry)]
    return merge_entries(
        draft, drop_sources=ReferenceImagesConstants.SYSTEM_ENTRY_SOURCES, append=system
    )
