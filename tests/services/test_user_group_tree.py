"""用户分组树（组中组）纯内存计算测试（不连数据库）。

覆盖：先序平铺与深度、子树 / 祖先、范围判定、任意层级、脏数据（自指、
成环、父分组不存在）不死循环。
"""

from services.user_group_tree import (
    ancestor_ids,
    build_index,
    descendant_ids,
    in_subtree,
    preorder,
)


def _rows(spec):
    """[(id, parent_id 或 None), ...] -> 分组行列表（parent_id 已是 int/None）"""
    return [
        {'id': gid, 'parent_id': pid, 'name': f'G{gid}', 'member_count': 1}
        for gid, pid in spec
    ]


#         1
#       / | \
#      2  3
#     / \
#    4   5
#    |
#    7          6（独立顶级分组）
TREE = [(1, None), (2, 1), (3, 1), (4, 2), (5, 2), (6, None), (7, 4)]


def _ids(rows):
    return [row['id'] for row in rows]


def test_build_index_keeps_rows_and_children_in_input_order():
    index = build_index(_rows(TREE))
    assert set(index.by_id) == {1, 2, 3, 4, 5, 6, 7}
    assert index.roots == [1, 6]
    assert index.children[1] == [2, 3]
    assert index.children[2] == [4, 5]
    assert index.children.get(3) is None


def test_preorder_full_tree_has_depth_and_has_children():
    index = build_index(_rows(TREE))
    rows = preorder(index)
    assert _ids(rows) == [1, 2, 4, 7, 5, 3, 6]
    assert {row['id']: row['depth'] for row in rows} == {
        1: 0, 2: 1, 4: 2, 7: 3, 5: 2, 3: 1, 6: 0,
    }
    assert {row['id']: row['has_children'] for row in rows} == {
        1: True, 2: True, 4: True, 7: False, 5: False, 3: False, 6: False,
    }
    # 原行字段原样保留
    assert rows[3]['name'] == 'G7' and rows[3]['parent_id'] == 4


def test_preorder_scoped_to_subtree_starts_at_depth_zero():
    index = build_index(_rows(TREE))
    rows = preorder(index, scope_root=2)
    assert _ids(rows) == [2, 4, 7, 5]
    assert {row['id']: row['depth'] for row in rows} == {2: 0, 4: 1, 7: 2, 5: 1}


def test_preorder_scoped_to_unknown_root_is_empty():
    index = build_index(_rows(TREE))
    assert preorder(index, scope_root=999) == []


def test_descendant_ids():
    index = build_index(_rows(TREE))
    assert descendant_ids(index, 2) == {4, 7, 5}
    assert descendant_ids(index, 2, include_self=True) == {2, 4, 7, 5}
    assert descendant_ids(index, 7) == set()
    assert descendant_ids(index, 1) == {2, 3, 4, 5, 7}  # 不含独立顶级分组 6


def test_ancestor_ids():
    index = build_index(_rows(TREE))
    assert ancestor_ids(index, 7) == [4, 2, 1]
    assert ancestor_ids(index, 7, include_self=True) == [7, 4, 2, 1]
    assert ancestor_ids(index, 1) == []  # 顶级分组没有祖先


def test_in_subtree():
    index = build_index(_rows(TREE))
    assert in_subtree(index, 2, 7) is True
    assert in_subtree(index, 2, 2) is True
    assert in_subtree(index, 2, 3) is False   # 兄弟分组
    assert in_subtree(index, 2, 1) is False   # 祖先分组
    assert in_subtree(index, 6, 1) is False   # 另一棵树
    assert in_subtree(index, None, 1) is False
    assert in_subtree(index, 1, None) is False


def test_arbitrary_depth_chain():
    depth = 60
    spec = [(1, None)] + [(n, n - 1) for n in range(2, depth + 1)]
    index = build_index(_rows(spec))
    rows = preorder(index)
    assert _ids(rows) == list(range(1, depth + 1))
    assert rows[-1]['depth'] == depth - 1
    assert len(descendant_ids(index, 1)) == depth - 1
    assert in_subtree(index, 1, depth) is True
    assert in_subtree(index, depth - 1, 1) is False


def test_self_parent_is_treated_as_root():
    index = build_index(_rows([(1, 1), (2, None)]))
    assert sorted(index.roots) == [1, 2]
    assert index.by_id[1]['parent_id'] is None
    assert _ids(preorder(index)) == [1, 2]           # 不死循环
    assert descendant_ids(index, 1) == set()
    assert in_subtree(index, 1, 1) is True


def test_missing_parent_is_treated_as_root():
    index = build_index(_rows([(1, 99)]))
    assert index.roots == [1]
    assert index.by_id[1]['parent_id'] is None
    assert ancestor_ids(index, 1) == []


def test_unreachable_cycle_is_excluded_and_logged(caplog):
    # 1 与 2 互为父分组：从任何顶级分组都不可达，应被排除出树并告警
    index = build_index(_rows([(1, 2), (2, 1), (3, None)]))
    assert index.roots == [3]
    assert _ids(preorder(index)) == [3]
    assert '成环' in caplog.text


def test_cycle_nodes_are_terminated_when_scoped_directly():
    # 分组管理员所在分组恰好处于脏环里：遍历必须在重复节点处截断
    index = build_index(_rows([(1, 2), (2, 1)]))
    assert _ids(preorder(index, scope_root=1)) == [1, 2]
    assert ancestor_ids(index, 1) == [2]
    assert descendant_ids(index, 1) == {2}
    assert in_subtree(index, 1, 2) is True


def test_duplicate_id_last_wins_and_bad_rows_skipped():
    rows = _rows([(1, None), (2, 1)]) + [
        {'id': 2, 'parent_id': None, 'name': 'dup'},
        {'id': None, 'parent_id': 1},
        {'id': 'abc', 'parent_id': 1},
    ]
    index = build_index(rows)
    assert set(index.by_id) == {1, 2}
    assert index.by_id[2]['name'] == 'dup'
    assert sorted(index.roots) == [1, 2]
