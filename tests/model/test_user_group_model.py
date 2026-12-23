"""user_group 模型：分组移动 / 删除 / 候选查询的事务与 SQL 行为测试（不连数据库）。

覆盖：reparent 的事务内成环与不存在校验、delete 的非空守卫、
list_members 多分组聚合、list_member_candidates 的范围 SQL、
list_all 附带直属管理员；以及 users 上与分组管理员相关的两条 SQL
（任命标记的幂等与行锁、换组时清零标记的 SET 求值顺序）。
"""

import re
from contextlib import contextmanager

import pytest

from model import user_group as ug
from model import users as users_model


def _install_tx(monkeypatch, *, rows, group_exists=True, child_hit=False, member_hit=False):
    """装上假事务连接，返回按顺序记录的事件列表（begin/update/commit/rollback）"""
    events = []

    @contextmanager
    def fake_transaction():
        events.append("begin")
        try:
            yield object()
        except Exception:
            events.append("rollback")
            raise
        else:
            events.append("commit")

    def fake_query(conn, sql, params=None, fetch_one=False):
        if "SELECT id, parent_id FROM user_group FOR UPDATE" in sql:
            return [{"id": gid, "parent_id": pid} for gid, pid in rows]
        if "SELECT id FROM user_group WHERE id = %s FOR UPDATE" in sql:
            return {"id": params[0]} if group_exists else None
        if "parent_id = %s LIMIT 1" in sql:
            return {"id": 99} if child_hit else None
        if "FROM users WHERE group_id = %s LIMIT 1" in sql:
            return {"id": 7} if member_hit else None
        raise AssertionError(f"unexpected SQL: {sql}")

    def fake_update(conn, sql, params=None):
        events.append(("update", " ".join(sql.split()), params))
        return 1

    monkeypatch.setattr(ug, "transaction", fake_transaction)
    monkeypatch.setattr(ug, "execute_query_in_transaction", fake_query)
    monkeypatch.setattr(ug, "execute_update_in_transaction", fake_update)
    return events


#   1
#   |
#   2
#   |
#   3
CHAIN = [(1, None), (2, 1), (3, 2)]


class TestReparent:
    def test_move_within_tree_commits(self, monkeypatch):
        events = _install_tx(monkeypatch, rows=CHAIN)
        assert ug.UserGroupModel.reparent(3, 1) == ug.GROUP_REPARENT_MOVED
        assert events == ["begin", ("update", "UPDATE user_group SET parent_id = %s WHERE id = %s", (1, 3)), "commit"]

    def test_move_to_top_level_passes_none(self, monkeypatch):
        events = _install_tx(monkeypatch, rows=CHAIN)
        assert ug.UserGroupModel.reparent(2, None) == ug.GROUP_REPARENT_MOVED
        assert events[-2][2] == (None, 2)
        assert events[-1] == "commit"

    @pytest.mark.parametrize("new_parent", [1, 3])
    def test_move_under_self_or_descendant_reports_cycle_without_update(self, monkeypatch, new_parent):
        # 业务结果用返回值表达：不在事务里抛异常，免得被连接层记成「数据库连接错误」
        events = _install_tx(monkeypatch, rows=CHAIN)
        assert ug.UserGroupModel.reparent(1, new_parent) == ug.GROUP_REPARENT_CYCLE
        assert events == ["begin", "commit"]
        assert not [event for event in events if isinstance(event, tuple)]

    def test_unknown_group_or_parent_reports_not_found(self, monkeypatch):
        events = _install_tx(monkeypatch, rows=CHAIN)
        assert ug.UserGroupModel.reparent(99, 1) == ug.GROUP_REPARENT_NOT_FOUND
        assert ug.UserGroupModel.reparent(1, 99) == ug.GROUP_REPARENT_NOT_FOUND
        assert not [event for event in events if isinstance(event, tuple)]

    def test_dirty_cycle_in_ancestors_terminates(self, monkeypatch):
        # 存量脏数据：2 与 3 互为父分组；把 4 挂到 2 下时向上遍历必须在重复节点处停下
        events = _install_tx(monkeypatch, rows=[(1, None), (2, 3), (3, 2), (4, 1)])
        assert ug.UserGroupModel.reparent(4, 2) == ug.GROUP_REPARENT_MOVED
        assert events[-1] == "commit"


class TestDelete:
    def test_empty_group_is_deleted(self, monkeypatch):
        events = _install_tx(monkeypatch, rows=CHAIN)
        assert ug.UserGroupModel.delete(3) == ug.GROUP_DELETE_DELETED
        assert events == ["begin", ("update", "DELETE FROM user_group WHERE id = %s", (3,)), "commit"]

    def test_group_with_children_is_rejected(self, monkeypatch):
        events = _install_tx(monkeypatch, rows=CHAIN, child_hit=True)
        assert ug.UserGroupModel.delete(2) == ug.GROUP_DELETE_HAS_CHILDREN
        assert events == ["begin", "commit"]

    def test_group_with_members_is_rejected(self, monkeypatch):
        events = _install_tx(monkeypatch, rows=CHAIN, member_hit=True)
        assert ug.UserGroupModel.delete(2) == ug.GROUP_DELETE_HAS_MEMBERS
        assert events == ["begin", "commit"]

    def test_missing_group_reports_not_found_without_delete(self, monkeypatch):
        events = _install_tx(monkeypatch, rows=CHAIN, group_exists=False)
        assert ug.UserGroupModel.delete(99) == ug.GROUP_DELETE_NOT_FOUND
        assert events == ["begin", "commit"]


class TestListMembers:
    def test_empty_ids_short_circuits(self, monkeypatch):
        def fail(*args, **kwargs):
            raise AssertionError("must not query")

        monkeypatch.setattr(ug, "execute_query", fail)
        assert ug.UserGroupModel.list_members([]) == {'total': 0, 'page': 1, 'page_size': 20, 'data': []}

    def test_multiple_groups_use_in_clause(self, monkeypatch):
        calls = []

        def fake_query(sql, params, fetch_one=False, fetch_all=False):
            calls.append((" ".join(sql.split()), params))
            return {"total": 3} if fetch_one else [{"user_id": 1, "is_group_admin": 1, "group_id": 4}]

        monkeypatch.setattr(ug, "execute_query", fake_query)
        result = ug.UserGroupModel.list_members([4, 7, 5], page=2, page_size=10)
        count_sql, count_params = calls[0]
        assert "WHERE group_id IN (%s, %s, %s)" in count_sql
        assert count_params == (4, 7, 5)
        data_sql, data_params = calls[1]
        assert "u.is_group_admin" in data_sql and "u.group_id" in data_sql
        assert data_params == (4, 7, 5, 10, 10)  # page=2 → offset 10
        assert result == {'total': 3, 'page': 2, 'page_size': 10,
                          'data': [{"user_id": 1, "is_group_admin": 1, "group_id": 4}]}


class TestListMemberCandidates:
    def _capture(self, monkeypatch):
        calls = []

        def fake_query(sql, params, fetch_one=False, fetch_all=False):
            calls.append((" ".join(sql.split()), params))
            return {"total": 0} if fetch_one else []

        monkeypatch.setattr(ug, "execute_query", fake_query)
        return calls

    def test_global_admin_sees_everyone_except_current_members(self, monkeypatch):
        calls = self._capture(monkeypatch)
        ug.UserGroupModel.list_member_candidates(5, None, keyword="张", page=1, page_size=20)
        count_sql, params = calls[0]
        assert "(group_id IS NULL OR group_id <> %s)" in count_sql
        assert count_sql.count("LIKE %s") == 4  # phone/email/nickname/remark
        assert params == (5, "%张%", "%张%", "%张%", "%张%")

    def test_group_admin_sees_in_scope_only(self, monkeypatch):
        calls = self._capture(monkeypatch)
        # 目标分组 5 自己要从可选范围里扣掉
        ug.UserGroupModel.list_member_candidates(5, [2, 4, 5, 7], keyword="张", search_remark=False,
                                                 exclude_global_admins=True, page=1, page_size=20)
        count_sql, params = calls[0]
        assert "(role IS NULL OR role <> 'admin')" in count_sql
        assert "group_id IN (%s, %s, %s)" in count_sql
        # 未分组用户不可见：分组管理员不能枚举全站未分组用户
        assert "group_id IS NULL" not in count_sql
        assert count_sql.count("LIKE %s") == 3  # 不含 remark，避免借搜索探测备注
        assert params == (2, 4, 7, "%张%", "%张%", "%张%")

    def test_group_admin_without_other_groups_sees_nobody(self, monkeypatch):
        calls = self._capture(monkeypatch)
        result = ug.UserGroupModel.list_member_candidates(2, [2])
        # 范围内除目标分组外没有别的分组：直接返回空，不查库
        assert calls == []
        assert result == {'total': 0, 'page': 1, 'page_size': 20, 'data': []}


class TestSearchMembers:
    """search_members：「用户管理 → 成员」页签的平铺列表，范围用 IN，分组名靠 LEFT JOIN 带出"""

    def _capture(self, monkeypatch):
        calls = []

        def fake_query(sql, params, fetch_one=False, fetch_all=False):
            calls.append((" ".join(sql.split()), params))
            return {"total": 0} if fetch_one else []

        monkeypatch.setattr(ug, "execute_query", fake_query)
        return calls

    def test_scoped_search_filters_by_group_ids_without_remark(self, monkeypatch):
        calls = self._capture(monkeypatch)
        result = ug.UserGroupModel.search_members([2, 4, 7], keyword="张", search_remark=False,
                                                   page=2, page_size=10)
        count_sql, count_params = calls[0]
        assert "FROM users u WHERE u.group_id IN (%s, %s, %s)" in count_sql
        assert count_sql.count("LIKE %s") == 3  # phone/email/nickname，不含 remark
        assert count_params == (2, 4, 7, "%张%", "%张%", "%张%")
        data_sql, data_params = calls[1]
        assert "LEFT JOIN user_group ug ON ug.id = u.group_id" in data_sql
        assert "ug.name AS group_name" in data_sql and "u.role" in data_sql
        # 算力余额靠 LEFT JOIN computing_power 带出（没有算力记录为 NULL，接口层按 0 处理）；
        # 只有取数的查询联表，计数查询不联
        assert "LEFT JOIN computing_power cp ON cp.user_id = u.id" in data_sql
        assert "cp.computing_power" in data_sql
        assert "computing_power" not in count_sql
        assert data_sql.endswith("ORDER BY u.id ASC LIMIT %s OFFSET %s")
        assert data_params == (2, 4, 7, "%张%", "%张%", "%张%", 10, 10)  # page=2 → offset 10
        assert result == {'total': 0, 'page': 2, 'page_size': 10, 'data': []}

    def test_global_search_has_no_scope_filter_and_matches_remark(self, monkeypatch):
        calls = self._capture(monkeypatch)
        ug.UserGroupModel.search_members(None, keyword="张", page=1, page_size=20)
        count_sql, params = calls[0]
        assert "IN (" not in count_sql
        assert count_sql.count("LIKE %s") == 4  # 全局管理员可按备注搜索
        assert params == ("%张%", "%张%", "%张%", "%张%")

    def test_no_filters_at_all(self, monkeypatch):
        calls = self._capture(monkeypatch)
        ug.UserGroupModel.search_members(None)
        count_sql, params = calls[0]
        assert "WHERE" not in count_sql and params == ()
        data_sql, data_params = calls[1]
        assert "WHERE" not in data_sql and data_params == (20, 0)

    def test_empty_scope_short_circuits(self, monkeypatch):
        def fail(*args, **kwargs):
            raise AssertionError("must not query")

        monkeypatch.setattr(ug, "execute_query", fail)
        assert ug.UserGroupModel.search_members([]) == {'total': 0, 'page': 1, 'page_size': 20, 'data': []}


class TestListAll:
    def test_attaches_direct_admins_to_their_group(self, monkeypatch):
        groups = [
            {"id": 1, "name": "总部", "remark": None, "parent_id": None, "create_at": None, "update_at": None,
             "member_count": 2},
            {"id": 2, "name": "华东", "remark": None, "parent_id": 1, "create_at": None, "update_at": None,
             "member_count": 0},
        ]
        admins = [
            {"user_id": 11, "group_id": 2, "nickname": "张三", "remark": "  大客户 "},
            {"user_id": 12, "group_id": 2, "nickname": None, "remark": None},
            {"user_id": 13, "group_id": 99, "nickname": "孤儿", "remark": None},  # 分组已不存在
        ]
        calls = []

        def fake_query(sql, params, fetch_one=False, fetch_all=False):
            calls.append(" ".join(sql.split()))
            return admins if "is_group_admin = 1" in sql else [dict(row) for row in groups]

        monkeypatch.setattr(ug, "execute_query", fake_query)
        rows = ug.UserGroupModel.list_all()
        assert rows[0]["group_admins"] == []
        assert rows[1]["group_admins"] == [
            {"user_id": 11, "display_name": "大客户"},
            {"user_id": 12, "display_name": "用户12"},
        ]
        # 分组查询带上了 parent_id，成员数仍是直属成员（第 1 条 SQL 是分组，第 2 条是管理员）
        groups_sql, admins_sql = calls
        assert "g.parent_id" in groups_sql and "COUNT(u.id) AS member_count" in groups_sql
        assert "is_group_admin = 1" in admins_sql


class TestSetGroupAdminFlag:
    """users.set_group_admin_flag：不能拿 UPDATE 的影响行数当结果。

    回归背景：MySQL 对「值没变化」的 UPDATE 返回 0 行，重复任命已是分组管理员的用户
    曾被误判成「用户未分组」而返回 400（真实 MySQL 上才会暴露，内存桩看不出来）。
    """

    def _install(self, monkeypatch, row):
        events = []

        @contextmanager
        def fake_transaction():
            events.append("begin")
            try:
                yield object()
            except Exception:
                events.append("rollback")
                raise
            else:
                events.append("commit")

        def fake_query(conn, sql, params=None, fetch_one=False):
            events.append(("select", " ".join(sql.split()), params, fetch_one))
            return row

        def fake_update(conn, sql, params=None):
            events.append(("update", " ".join(sql.split()), params))
            return 1

        monkeypatch.setattr(users_model, "transaction", fake_transaction)
        monkeypatch.setattr(users_model, "execute_query_in_transaction", fake_query)
        monkeypatch.setattr(users_model, "execute_update_in_transaction", fake_update)
        return events

    def test_reappointing_existing_admin_is_idempotent(self, monkeypatch):
        events = self._install(monkeypatch, {"group_id": 4, "is_group_admin": 1})
        assert users_model.UsersModel.set_group_admin_flag(20, True) == 1
        assert [event[0] if isinstance(event, tuple) else event for event in events] == ["begin", "select", "commit"]

    def test_revoking_non_admin_is_idempotent(self, monkeypatch):
        events = self._install(monkeypatch, {"group_id": 4, "is_group_admin": 0})
        assert users_model.UsersModel.set_group_admin_flag(20, False) == 1
        assert not [event for event in events if isinstance(event, tuple) and event[0] == "update"]

    def test_change_is_written_under_row_lock(self, monkeypatch):
        events = self._install(monkeypatch, {"group_id": 4, "is_group_admin": 0})
        assert users_model.UsersModel.set_group_admin_flag(20, True) == 1
        select = next(event for event in events if isinstance(event, tuple) and event[0] == "select")
        assert select[1].endswith("FOR UPDATE") and select[2] == (20,) and select[3] is True
        update = next(event for event in events if isinstance(event, tuple) and event[0] == "update")
        assert update == ("update", "UPDATE users SET is_group_admin = %s WHERE id = %s", (1, 20))
        assert events[-1] == "commit"

    @pytest.mark.parametrize("row", [None, {"group_id": None, "is_group_admin": 0}])
    def test_ungrouped_or_missing_user_returns_zero_without_update(self, monkeypatch, row):
        events = self._install(monkeypatch, row)
        assert users_model.UsersModel.set_group_admin_flag(20, True) == 0
        assert not [event for event in events if isinstance(event, tuple) and event[0] == "update"]


class TestSetGroupMembership:
    """users.set_group_membership：换组必须在同一条 UPDATE 里清掉分组管理员标记。

    MySQL 的 SET 按书写顺序求值，后面的列读到的是前面列更新后的值。is_group_admin
    的判断依赖「旧归属」，所以必须排在 group_id 赋值之前——两行一经调换，标记就
    永远不会被清零，而内存桩（独立实现）和接口层的打桩测试都看不出来。
    """

    def _install(self, monkeypatch, affected=1):
        calls = []

        def fake_update(sql, params=None):
            calls.append((" ".join(sql.split()), params))
            return affected

        monkeypatch.setattr(users_model, "execute_update", fake_update)
        return calls

    def test_clears_admin_flag_before_assigning_the_new_group(self, monkeypatch):
        calls = self._install(monkeypatch)
        assert users_model.UsersModel.set_group_membership(20, 6) == 1

        # 同一条语句完成「判断 + 改归属」，不存在先查后改的窗口
        assert len(calls) == 1
        sql, params = calls[0]
        assert sql.startswith("UPDATE users SET") and sql.endswith("WHERE id = %s")
        assert params == (6, 6, 20)

        flag = re.search(r"is_group_admin = IF\(group_id <=> %s, is_group_admin, 0\)", sql)
        assert flag, sql
        assert flag.start() < sql.index("group_id = %s"), "清零判断必须出现在 group_id 赋值之前"

    def test_passes_through_affected_rows(self, monkeypatch):
        self._install(monkeypatch, affected=0)
        assert users_model.UsersModel.set_group_membership(20, None) == 0
