# -*- coding: utf-8 -*-
"""用户分组树（组中组）的纯内存计算工具。

分组表体量很小（后台人工创建），因此一次取全表后在内存里算子树 / 祖先 /
先序平铺，不依赖 MySQL 8 递归 CTE。所有遍历都带 visited 保护：父链出现
脏数据（自指、成环、父分组已不存在）时只会截断并记日志，不会死循环。

行结构只要求含 ``id`` 与 ``parent_id``（NULL=顶级分组），其余字段原样保留。
"""
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GroupTreeIndex:
    """分组树索引。

    Attributes:
        by_id: 分组 id -> 原行（dict）。
        children: 父分组 id -> 直接子分组 id 列表（保持输入顺序）。
        roots: 顶级分组 id 列表（parent_id 为 NULL、自指或指向不存在的分组）。
    """

    by_id: Dict[int, Dict[str, Any]] = field(default_factory=dict)
    children: Dict[Optional[int], List[int]] = field(default_factory=dict)
    roots: List[int] = field(default_factory=list)


def _to_int(value: Any) -> Optional[int]:
    """分组 id 统一转 int；NULL/非法值返回 None。"""
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def build_index(rows: Iterable[Dict[str, Any]]) -> GroupTreeIndex:
    """把平铺的分组行建成树索引。

    - 父分组 id 指向不存在的分组、或等于自身 id：按顶级分组处理并告警；
    - 同一 id 重复出现：后者覆盖前者（防御异常数据）。
    """
    by_id: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        node_id = _to_int(row.get('id'))
        if node_id is None:
            continue
        by_id[node_id] = dict(row)

    children: Dict[Optional[int], List[int]] = {}
    roots: List[int] = []
    for node_id, node in by_id.items():
        parent_id = _to_int(node.get('parent_id'))
        node['parent_id'] = parent_id
        if parent_id is None:
            roots.append(node_id)
        elif parent_id == node_id:
            logger.warning("[UserGroupTree] 分组 %s 的 parent_id 指向自身，已按顶级分组处理", node_id)
            node['parent_id'] = None
            roots.append(node_id)
        elif parent_id not in by_id:
            logger.warning(
                "[UserGroupTree] 分组 %s 的父分组 %s 不存在，已按顶级分组处理", node_id, parent_id,
            )
            node['parent_id'] = None
            roots.append(node_id)
        else:
            children.setdefault(parent_id, []).append(node_id)

    index = GroupTreeIndex(by_id=by_id, children=children, roots=roots)
    _warn_unreachable(index)
    return index


def _warn_unreachable(index: GroupTreeIndex) -> None:
    """从各顶级分组出发不可达的分组只可能处在环里，列出以便排查。"""
    reachable = set(index.roots)
    stack = list(index.roots)
    while stack:
        for child in index.children.get(stack.pop(), ()):
            if child not in reachable:
                reachable.add(child)
                stack.append(child)
    stuck = [node_id for node_id in index.by_id if node_id not in reachable]
    if stuck:
        logger.warning("[UserGroupTree] 以下分组的父链成环，已被排除出分组树: %s", sorted(stuck))


def descendant_ids(
    index: GroupTreeIndex,
    root_id: int,
    include_self: bool = False,
) -> Set[int]:
    """求 root_id 的全部后代分组 id（不含环上不可达节点）。"""
    result: Set[int] = set()
    if include_self and root_id in index.by_id:
        result.add(root_id)
    stack = [root_id]
    visited: Set[int] = {root_id}
    while stack:
        for child in index.children.get(stack.pop(), ()):
            if child in visited:
                continue
            visited.add(child)
            result.add(child)
            stack.append(child)
    return result


def ancestor_ids(
    index: GroupTreeIndex,
    node_id: int,
    include_self: bool = False,
) -> List[int]:
    """沿父链向上收集祖先分组 id（自底向上）。父链成环时在重复节点处截断。"""
    chain: List[int] = []
    if include_self and node_id in index.by_id:
        chain.append(node_id)
    visited: Set[int] = {node_id}
    current = index.by_id.get(node_id)
    while current is not None:
        parent_id = current.get('parent_id')
        if parent_id is None or parent_id in visited:
            break
        chain.append(parent_id)
        visited.add(parent_id)
        current = index.by_id.get(parent_id)
    return chain


def in_subtree(index: GroupTreeIndex, root_id: Optional[int], node_id: Optional[int]) -> bool:
    """node_id 是否等于 root_id 或位于其子树内。任一为 None 直接返回 False。"""
    if root_id is None or node_id is None:
        return False
    return node_id == root_id or root_id in ancestor_ids(index, node_id)


def preorder(index: GroupTreeIndex, scope_root: Optional[int] = None) -> List[Dict[str, Any]]:
    """先序平铺分组树，每行附带 ``depth``（相对起点为 0）与 ``has_children``。

    Args:
        index: 分组树索引。
        scope_root: 只输出该分组的子树（它自己 depth=0）；None 输出全部顶级分组。
    """
    if scope_root is None:
        starts = list(index.roots)
    elif scope_root in index.by_id:
        starts = [scope_root]
    else:
        return []

    rows: List[Dict[str, Any]] = []
    visited: Set[int] = set()
    # 栈元素 (分组 id, depth)；子分组按输入顺序入栈，故逆序压栈以保持先序。
    stack: List[Any] = [(node_id, 0) for node_id in reversed(starts)]
    while stack:
        node_id, depth = stack.pop()
        if node_id in visited:
            continue
        visited.add(node_id)
        kids = [kid for kid in index.children.get(node_id, ()) if kid not in visited]
        row = dict(index.by_id[node_id])
        row['depth'] = depth
        row['has_children'] = bool(kids)
        rows.append(row)
        for kid in reversed(kids):
            stack.append((kid, depth + 1))
    return rows
