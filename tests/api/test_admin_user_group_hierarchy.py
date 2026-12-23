"""用户分组层级（组中组）+ 分组管理员接口回归测试（不连数据库）。

分组树夹具：
             1 总部
            / \\
           2   3          6 外部合作（独立顶级分组）
          / \\
         4   5
         |
         7

分组管理员的范围是「所在分组 + 全部后代」。以 2 的分组管理员为例：能管
2/4/5/7，管不到 1（上级）、3（兄弟）、6（无关）以及它们的成员。

覆盖：分级鉴权矩阵、列表按范围裁剪、创建 / 移动 / 删除的范围与成环校验、
成员列表脱敏、设组的源/目标双向校验、任命管理员的严格后代约束、候选范围、
以及所有同步 DB 调用都经 asyncio.to_thread 卸载。
"""

import asyncio
from functools import partial
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from api import admin as admin_api
from config.constant import (
    COMPUTING_POWER_LOG_NOTE_MAX_LEN,
    GROUP_ADMIN_TRANSFER_LOG_MESSAGE,
)

TOKEN = "Bearer test"


def _row(gid, name, parent_id, member_count=0, admins=None):
    return {
        'id': gid, 'name': name, 'remark': None, 'parent_id': parent_id,
        'create_at': None, 'update_at': None,
        'member_count': member_count, 'group_admins': admins or [],
    }


TREE_ROWS = [
    _row(1, '总部', None, member_count=2),
    _row(2, '华东大区', 1, member_count=3, admins=[{'user_id': 11, 'display_name': '张三'}]),
    _row(3, '华北大区', 1, member_count=1),
    _row(4, '上海', 2, member_count=1),
    _row(5, '江苏', 2, member_count=1),
    _row(6, '外部合作', None),
    _row(7, '浦东', 4),
]


def _person(uid, role='user', group_id=None, is_group_admin=False, nickname=None, remark=None):
    return SimpleNamespace(
        id=uid, role=role, group_id=group_id, is_group_admin=is_group_admin,
        nickname=f'用户{uid}' if nickname is None else nickname, remark=remark,
    )


GLOBAL_ADMIN = _person(9, role='admin')
SCOPED_ADMIN = _person(11, group_id=2, is_group_admin=True)


def _as(monkeypatch, admin, scope_root):
    """把接口的分级鉴权替换成指定身份（真实鉴权另有一组专门测试）"""
    async def fake_require_group_admin(auth_token):
        return admin, scope_root

    monkeypatch.setattr(admin_api, "require_group_admin", fake_require_group_admin)


def _groups(monkeypatch, rows=None):
    rows = TREE_ROWS if rows is None else rows
    groups = MagicMock()
    groups.list_all.return_value = [dict(row) for row in rows]
    groups.get_by_name.return_value = None
    groups.get_by_id.side_effect = lambda gid: next(
        (SimpleNamespace(id=row['id'], name=row['name']) for row in rows if row['id'] == gid), None,
    )
    groups.create.return_value = 99
    groups.update.return_value = 1
    groups.reparent.return_value = 'moved'
    groups.delete.return_value = 'deleted'
    monkeypatch.setattr(admin_api, "UserGroupModel", groups)
    return groups


def _users(monkeypatch, people):
    users = MagicMock()
    # 按用户 id 查表而不是按调用顺序出队：to_thread 里的 future 不会因列表耗尽而挂死
    users.get_by_id.side_effect = lambda uid: people.get(uid)
    users.set_group_membership.return_value = 1
    users.set_group_admin_flag.return_value = 1
    monkeypatch.setattr(admin_api, "UsersModel", users)
    return users


def _tokens(monkeypatch, token_user=9):
    """token → 用户 id 的解析桩；token_user=None 表示 token 无效"""
    tokens = MagicMock()
    tokens.get_user_id_by_token.return_value = token_user
    monkeypatch.setattr(admin_api, "UserTokensModel", tokens)


def _power(monkeypatch, balances=None, transfer_result=None):
    """算力模型的桩：余额按用户 id 查（没有算力记录返回 None）；划转按给定结果返回"""
    power = MagicMock()
    balances = balances or {}
    power.get_by_user_id.side_effect = lambda uid: (
        SimpleNamespace(user_id=uid, computing_power=balances[uid]) if uid in balances else None
    )
    power.transfer_between_users.return_value = transfer_result or {
        'success': True, 'message': '算力转移成功', 'already_processed': False,
        'data': {'amount': 30, 'from_before': 100, 'from_after': 70, 'to_before': 0, 'to_after': 30},
    }
    monkeypatch.setattr(admin_api, "ComputingPowerModel", power)
    return power


def _record_to_thread(monkeypatch):
    calls = []

    async def fake_to_thread(func, /, *args, **kwargs):
        calls.append(func)
        return func(*args, **kwargs)

    monkeypatch.setattr(admin_api.asyncio, "to_thread", fake_to_thread)
    return calls


def _rejected(fn):
    """运行端点，返回 (status_code, detail)；未抛 HTTPException 则测试失败"""
    with pytest.raises(HTTPException) as exc:
        asyncio.run(fn())
    return exc.value.status_code, exc.value.detail


def _ids(result):
    return [row['id'] for row in result['data']]


# ============ 分级鉴权（真实 require_group_admin / require_admin / _authenticate_token） ============

class TestGroupAdminAuth:
    def test_missing_token_is_401(self, monkeypatch):
        _tokens(monkeypatch)
        with pytest.raises(HTTPException) as exc:
            asyncio.run(admin_api.require_group_admin(""))
        assert exc.value.status_code == 401

    def test_invalid_token_is_401(self, monkeypatch):
        _tokens(monkeypatch, token_user=None)
        with pytest.raises(HTTPException) as exc:
            asyncio.run(admin_api.require_group_admin("Bearer bad"))
        assert exc.value.status_code == 401

    def test_deleted_user_is_401(self, monkeypatch):
        _tokens(monkeypatch)
        _users(monkeypatch, {})
        with pytest.raises(HTTPException) as exc:
            asyncio.run(admin_api.require_group_admin("Bearer t"))
        assert exc.value.status_code == 401

    def test_plain_user_is_403_for_both_guards(self, monkeypatch):
        _tokens(monkeypatch)
        _users(monkeypatch, {9: _person(9)})
        assert _rejected(partial(admin_api.require_group_admin, "Bearer t"))[0] == 403
        assert _rejected(partial(admin_api.require_admin, "Bearer t"))[0] == 403

    def test_group_admin_flag_without_group_is_403(self, monkeypatch):
        _tokens(monkeypatch)
        _users(monkeypatch, {9: _person(9, group_id=None, is_group_admin=True)})
        assert _rejected(partial(admin_api.require_group_admin, "Bearer t"))[0] == 403

    def test_scoped_admin_gets_own_group_as_scope(self, monkeypatch):
        _tokens(monkeypatch, token_user=11)
        _users(monkeypatch, {11: SCOPED_ADMIN})
        user, scope_root = asyncio.run(admin_api.require_group_admin("Bearer t"))
        assert user is SCOPED_ADMIN and scope_root == 2

    def test_global_admin_scope_is_unlimited(self, monkeypatch):
        _tokens(monkeypatch)
        _users(monkeypatch, {9: GLOBAL_ADMIN})
        user, scope_root = asyncio.run(admin_api.require_group_admin("Bearer t"))
        assert user is GLOBAL_ADMIN and scope_root is None

    def test_group_admin_still_rejected_by_require_admin(self, monkeypatch):
        """分组管理员身份不放开其他后台接口（它们仍走 require_admin）"""
        _tokens(monkeypatch, token_user=11)
        _users(monkeypatch, {11: SCOPED_ADMIN})
        assert _rejected(partial(admin_api.require_admin, "Bearer t"))[0] == 403

    def test_token_without_bearer_prefix_is_accepted(self, monkeypatch):
        _tokens(monkeypatch)
        _users(monkeypatch, {9: GLOBAL_ADMIN})
        _, scope_root = asyncio.run(admin_api.require_group_admin("raw-token"))
        assert scope_root is None


class TestAdminMe:
    def test_global_admin(self, monkeypatch):
        _tokens(monkeypatch, 9)
        _users(monkeypatch, {9: GLOBAL_ADMIN})
        result = asyncio.run(admin_api.admin_me("Bearer t"))
        assert result['code'] == 0
        assert result['data'] == {
            'user_id': 9, 'is_global_admin': True, 'is_group_admin': False,
            'scope_group_id': None, 'scope_group_name': None,
        }

    def test_group_admin_reports_scope_group(self, monkeypatch):
        _tokens(monkeypatch, 11)
        _users(monkeypatch, {11: SCOPED_ADMIN})
        groups = _groups(monkeypatch)
        result = asyncio.run(admin_api.admin_me("Bearer t"))
        assert result['data'] == {
            'user_id': 11, 'is_global_admin': False, 'is_group_admin': True,
            'scope_group_id': 2, 'scope_group_name': '华东大区',
        }
        groups.get_by_id.assert_called_once_with(2)

    def test_plain_user_is_403(self, monkeypatch):
        _tokens(monkeypatch)
        _users(monkeypatch, {9: _person(9)})
        assert _rejected(partial(admin_api.admin_me, "Bearer t"))[0] == 403


# ============ 列表 ============

class TestListGroupTree:
    def test_global_admin_sees_whole_tree_in_preorder(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        _groups(monkeypatch)
        result = asyncio.run(admin_api.admin_list_user_groups(auth_token=TOKEN))
        assert result['code'] == 0
        assert _ids(result) == [1, 2, 4, 7, 5, 3, 6]
        by_id = {row['id']: row for row in result['data']}
        assert by_id[7]['depth'] == 3 and by_id[7]['parent_id'] == 4
        assert by_id[1]['has_children'] is True and by_id[6]['has_children'] is False
        # member_count 只算直属，total_member_count 含全部后代
        assert by_id[1]['member_count'] == 2 and by_id[1]['total_member_count'] == 8
        assert by_id[2]['member_count'] == 3 and by_id[2]['total_member_count'] == 5
        assert by_id[7]['total_member_count'] == 0
        assert by_id[2]['group_admins'] == [{'user_id': 11, 'display_name': '张三'}]
        assert all(row['can_manage_admins'] is True for row in result['data'])

    def test_group_admin_sees_only_own_subtree(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        _groups(monkeypatch)
        result = asyncio.run(admin_api.admin_list_user_groups(auth_token=TOKEN))
        by_id = {row['id']: row for row in result['data']}
        assert _ids(result) == [2, 4, 7, 5]          # 不含上级 1、兄弟 3、无关 6
        assert by_id[2]['depth'] == 0 and by_id[7]['depth'] == 2
        assert by_id[2]['can_manage_admins'] is False  # 不能动所在分组（含自己）的管理员
        assert by_id[4]['can_manage_admins'] is True

    def test_group_list_query_runs_off_event_loop(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        calls = _record_to_thread(monkeypatch)
        asyncio.run(admin_api.admin_list_user_groups(auth_token=TOKEN))
        assert calls == [groups.list_all]
        assert groups.list_all.call_count == 1


# ============ 创建 ============

class TestCreateGroup:
    def _req(self, name='新分组', parent_id=None, include_parent=True):
        kwargs = {'name': name}
        if include_parent:
            kwargs['parent_id'] = parent_id
        return admin_api.SaveUserGroupRequest(**kwargs)

    def test_global_admin_creates_top_level(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        result = asyncio.run(admin_api.admin_create_user_group(
            request=self._req(parent_id=None), auth_token=TOKEN))
        assert result['data'] == {'id': 99, 'name': '新分组', 'remark': '', 'parent_id': None}
        groups.create.assert_called_once_with('新分组', '', None)

    def test_global_admin_creates_under_parent(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        asyncio.run(admin_api.admin_create_user_group(request=self._req(parent_id=3), auth_token=TOKEN))
        groups.create.assert_called_once_with('新分组', '', 3)

    def test_global_admin_unknown_parent_is_404(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        status, detail = _rejected(partial(
            admin_api.admin_create_user_group, request=self._req(parent_id=99), auth_token=TOKEN))
        assert (status, detail) == (404, '父分组不存在')
        groups.create.assert_not_called()

    def test_group_admin_cannot_create_top_level(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        groups = _groups(monkeypatch)
        status, detail = _rejected(partial(
            admin_api.admin_create_user_group, request=self._req(parent_id=None), auth_token=TOKEN))
        assert status == 403
        groups.create.assert_not_called()

    def test_group_admin_parent_outside_scope_is_404(self, monkeypatch):
        # 兄弟分组 3、上级 1、无关 6 都不在范围内；按「不存在」返回，避免探测
        _as(monkeypatch, SCOPED_ADMIN, 2)
        groups = _groups(monkeypatch)
        for parent in (3, 1, 6, 99):
            status, detail = _rejected(partial(
                admin_api.admin_create_user_group, request=self._req(parent_id=parent), auth_token=TOKEN))
            assert (status, detail) == (404, '父分组不存在'), parent
        groups.create.assert_not_called()

    def test_group_admin_creates_sub_group_in_scope(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        groups = _groups(monkeypatch)
        asyncio.run(admin_api.admin_create_user_group(request=self._req(parent_id=4), auth_token=TOKEN))
        groups.create.assert_called_once_with('新分组', '', 4)

    def test_duplicate_name_is_400(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        groups.get_by_name.return_value = SimpleNamespace(id=5)
        status, detail = _rejected(partial(
            admin_api.admin_create_user_group, request=self._req(name='江苏'), auth_token=TOKEN))
        assert (status, detail) == (400, '分组名称已存在')
        groups.create.assert_not_called()

    def test_missing_body_and_blank_name_are_400(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        _groups(monkeypatch)
        assert _rejected(partial(admin_api.admin_create_user_group, request=None, auth_token=TOKEN))[0] == 400
        assert _rejected(partial(
            admin_api.admin_create_user_group, request=self._req(name='   '), auth_token=TOKEN))[0] == 400


# ============ 更新 / 移动 ============

class TestUpdateAndMoveGroup:
    def test_rename_without_parent_field_does_not_move(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        request = admin_api.SaveUserGroupRequest(name='上海市')  # 未带 parent_id
        result = asyncio.run(admin_api.admin_update_user_group(group_id=4, request=request, auth_token=TOKEN))
        assert result['data']['parent_id'] == 2
        groups.reparent.assert_not_called()
        groups.update.assert_called_once_with(4, name='上海市', remark='')

    def test_global_admin_moves_group(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        request = admin_api.SaveUserGroupRequest(name='上海', parent_id=3)
        result = asyncio.run(admin_api.admin_update_user_group(group_id=4, request=request, auth_token=TOKEN))
        assert result['data']['parent_id'] == 3
        groups.reparent.assert_called_once_with(4, 3)

    def test_global_admin_moves_group_to_top_level_with_null(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        request = admin_api.SaveUserGroupRequest(name='上海', parent_id=None)  # 显式传 null
        result = asyncio.run(admin_api.admin_update_user_group(group_id=4, request=request, auth_token=TOKEN))
        assert result['data']['parent_id'] is None
        groups.reparent.assert_called_once_with(4, None)

    def test_same_parent_is_a_noop_move(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        request = admin_api.SaveUserGroupRequest(name='上海', parent_id=2)
        asyncio.run(admin_api.admin_update_user_group(group_id=4, request=request, auth_token=TOKEN))
        groups.reparent.assert_not_called()

    @pytest.mark.parametrize("new_parent", [4, 7])
    def test_move_under_self_or_descendant_is_400(self, monkeypatch, new_parent):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        request = admin_api.SaveUserGroupRequest(name='上海', parent_id=new_parent)
        status, detail = _rejected(partial(
            admin_api.admin_update_user_group, group_id=4, request=request, auth_token=TOKEN))
        assert (status, detail) == (400, '不能把分组移动到自身或其子分组下')
        groups.reparent.assert_not_called()
        groups.update.assert_not_called()  # 拒绝时不落任何修改

    def test_move_to_unknown_parent_is_404(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        request = admin_api.SaveUserGroupRequest(name='上海', parent_id=99)
        assert _rejected(partial(
            admin_api.admin_update_user_group, group_id=4, request=request, auth_token=TOKEN))[0] == 404
        groups.reparent.assert_not_called()

    def test_group_admin_moves_descendant_within_scope(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        groups = _groups(monkeypatch)
        request = admin_api.SaveUserGroupRequest(name='江苏', parent_id=4)  # 5 → 4，当前父 2 也在范围内
        asyncio.run(admin_api.admin_update_user_group(group_id=5, request=request, auth_token=TOKEN))
        groups.reparent.assert_called_once_with(5, 4)

    def test_group_admin_cannot_move_to_top_level(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        groups = _groups(monkeypatch)
        request = admin_api.SaveUserGroupRequest(name='江苏', parent_id=None)
        assert _rejected(partial(
            admin_api.admin_update_user_group, group_id=5, request=request, auth_token=TOKEN))[0] == 403
        groups.reparent.assert_not_called()

    def test_group_admin_cannot_move_group_out_of_scope(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        groups = _groups(monkeypatch)
        for new_parent in (3, 1, 6):
            request = admin_api.SaveUserGroupRequest(name='江苏', parent_id=new_parent)
            status, detail = _rejected(partial(
                admin_api.admin_update_user_group, group_id=5, request=request, auth_token=TOKEN))
            assert (status, detail) == (404, '父分组不存在'), new_parent
        groups.reparent.assert_not_called()

    def test_group_admin_cannot_move_own_group(self, monkeypatch):
        # 所在分组 2 的上级是 1（范围外）：能改名字，但不能挪走自己的分组
        _as(monkeypatch, SCOPED_ADMIN, 2)
        groups = _groups(monkeypatch)
        request = admin_api.SaveUserGroupRequest(name='华东', parent_id=3)
        status, detail = _rejected(partial(
            admin_api.admin_update_user_group, group_id=2, request=request, auth_token=TOKEN))
        assert status == 403
        groups.reparent.assert_not_called()
        groups.update.assert_not_called()

    def test_group_admin_cannot_edit_out_of_scope_or_unknown_group(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        groups = _groups(monkeypatch)
        for group_id in (1, 3, 6, 99):
            request = admin_api.SaveUserGroupRequest(name='改名')
            status, detail = _rejected(partial(
                admin_api.admin_update_user_group, group_id=group_id, request=request, auth_token=TOKEN))
            assert (status, detail) == (404, '分组不存在'), group_id
        groups.update.assert_not_called()

    def test_cycle_detected_under_lock_maps_to_400(self, monkeypatch):
        # 校验与落库之间被并发移动插队：模型层在锁内复查报告 cycle
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        groups.reparent.return_value = 'cycle'
        request = admin_api.SaveUserGroupRequest(name='上海', parent_id=3)
        status, detail = _rejected(partial(
            admin_api.admin_update_user_group, group_id=4, request=request, auth_token=TOKEN))
        assert (status, detail) == (400, '不能把分组移动到自身或其子分组下')
        groups.update.assert_not_called()

    def test_unknown_group_under_lock_maps_to_404(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        groups.reparent.return_value = 'not_found'
        request = admin_api.SaveUserGroupRequest(name='上海', parent_id=3)
        assert _rejected(partial(
            admin_api.admin_update_user_group, group_id=4, request=request, auth_token=TOKEN))[0] == 404

    def test_duplicate_name_is_400_and_nothing_written(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        groups.get_by_name.return_value = SimpleNamespace(id=5)
        request = admin_api.SaveUserGroupRequest(name='上海', parent_id=3)
        assert _rejected(partial(
            admin_api.admin_update_user_group, group_id=4, request=request, auth_token=TOKEN))[0] == 400
        groups.reparent.assert_not_called()
        groups.update.assert_not_called()


# ============ 删除 ============

class TestDeleteGroup:
    def test_empty_group_is_deleted(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        result = asyncio.run(admin_api.admin_delete_user_group(group_id=7, auth_token=TOKEN))
        assert result['data'] == {'id': 7, 'deleted': True}
        groups.delete.assert_called_once_with(7)

    @pytest.mark.parametrize("outcome,fragment", [
        ('has_children', '子分组'),
        ('has_members', '成员'),
    ])
    def test_non_empty_group_is_rejected(self, monkeypatch, outcome, fragment):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        groups.delete.return_value = outcome
        status, detail = _rejected(partial(admin_api.admin_delete_user_group, group_id=2, auth_token=TOKEN))
        assert status == 400 and fragment in detail

    def test_group_admin_cannot_delete_out_of_scope(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        groups = _groups(monkeypatch)
        for group_id in (1, 3, 6):
            assert _rejected(partial(admin_api.admin_delete_user_group, group_id=group_id, auth_token=TOKEN))[0] == 404
        groups.delete.assert_not_called()

    def test_unknown_group_is_404(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        assert _rejected(partial(admin_api.admin_delete_user_group, group_id=99, auth_token=TOKEN))[0] == 404
        groups.delete.assert_not_called()


# ============ 成员列表 ============

def _member(uid, group_id, phone='13812345678', email='alice@example.com', **overrides):
    row = {
        'user_id': uid, 'phone': phone, 'email': email, 'nickname': '小红', 'remark': '重点客户',
        'status': 1, 'created_at': None, 'group_id': group_id, 'is_group_admin': 0,
    }
    row.update(overrides)
    return row


class TestListMembers:
    def _call(self, include_descendants):
        return asyncio.run(admin_api.admin_list_user_group_members(
            group_id=2, page=1, page_size=20, include_descendants=include_descendants, auth_token=TOKEN))

    def test_direct_members_only_by_default(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        groups.list_members.return_value = {'total': 1, 'page': 1, 'page_size': 20,
                                            'data': [_member(20, 2)]}
        result = self._call(False)['data']
        groups.list_members.assert_called_once_with([2], 1, 20)
        assert result['include_descendants'] is False and result['can_manage_admins'] is True
        member = result['members'][0]
        # 全局管理员看到完整账号
        assert member['phone'] == '13812345678' and member['email'] == 'alice@example.com'
        assert member['display_name'] == '重点客户' and member['is_group_admin'] is False
        assert member['group_id'] == 2

    def test_include_descendants_aggregates_sub_tree(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        groups.list_members.return_value = {'total': 0, 'page': 1, 'page_size': 20, 'data': []}
        result = self._call(True)['data']
        groups.list_members.assert_called_once_with([2, 4, 5, 7], 1, 20)
        assert result['include_descendants'] is True and result['members'] == []

    def test_group_admin_sees_masked_account(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        groups = _groups(monkeypatch)
        groups.list_members.return_value = {'total': 2, 'page': 1, 'page_size': 20,
                                            'data': [_member(20, 4, is_group_admin=1), _member(21, 5, phone=None, email=None)]}
        result = self._call(False)['data']
        first, second = result['members']
        assert first['phone'] == '138****5678' and first['email'] == 'a***e@example.com'
        assert first['is_group_admin'] is True
        assert second['phone'] == '' and second['email'] == ''
        # 所在分组：不能任命/移除管理员
        assert result['can_manage_admins'] is False

    def test_group_admin_can_manage_admins_on_descendant(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        groups = _groups(monkeypatch)
        groups.list_members.return_value = {'total': 0, 'page': 1, 'page_size': 20, 'data': []}
        result = asyncio.run(admin_api.admin_list_user_group_members(
            group_id=7, page=1, page_size=20, include_descendants=False, auth_token=TOKEN))
        assert result['data']['can_manage_admins'] is True

    def test_group_admin_cannot_list_out_of_scope(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        groups = _groups(monkeypatch)
        for group_id in (1, 3, 6, 99):
            assert _rejected(partial(
                admin_api.admin_list_user_group_members, group_id=group_id, page=1, page_size=20,
                include_descendants=False, auth_token=TOKEN))[0] == 404
        groups.list_members.assert_not_called()


# ============ 设组（成员归属） ============

class TestSetUserGroup:
    def _call(self, user_id, group_id):
        return asyncio.run(admin_api.admin_set_user_group(
            user_id=user_id, request=admin_api.UpdateUserGroupMembershipRequest(group_id=group_id),
            auth_token=TOKEN))

    def test_global_admin_moves_any_user_anywhere(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        _groups(monkeypatch)
        users = _users(monkeypatch, {20: _person(20, group_id=3)})
        result = self._call(20, 6)
        assert result['data'] == {'target_user_id': 20, 'group_id': 6}
        users.set_group_membership.assert_called_once_with(20, 6)

    def test_global_admin_removes_from_group_with_null(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        _groups(monkeypatch)
        users = _users(monkeypatch, {20: _person(20, group_id=3)})
        self._call(20, None)
        users.set_group_membership.assert_called_once_with(20, None)

    def test_unknown_target_group_or_user_is_404(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        _groups(monkeypatch)
        users = _users(monkeypatch, {20: _person(20)})
        assert _rejected(partial(self._call, 20, 99))[0] == 404
        assert _rejected(partial(self._call, 77, 1))[0] == 404
        users.set_group_membership.assert_not_called()

    def test_group_admin_cannot_absorb_ungrouped_user(self, monkeypatch):
        # 未分组用户不在范围内：按「不存在」处理，避免逐个 id 试探出全站未分组用户
        _as(monkeypatch, SCOPED_ADMIN, 2)
        _groups(monkeypatch)
        users = _users(monkeypatch, {20: _person(20, group_id=None)})
        status, detail = _rejected(partial(self._call, 20, 4))
        assert (status, detail) == (404, '目标用户不存在')
        users.set_group_membership.assert_not_called()

    def test_group_admin_moves_member_within_scope_or_out_to_ungrouped(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        _groups(monkeypatch)
        users = _users(monkeypatch, {20: _person(20, group_id=5)})
        self._call(20, 7)
        self._call(20, None)  # 移出到未分组允许
        assert [c.args for c in users.set_group_membership.call_args_list] == [(20, 7), (20, None)]

    def test_group_admin_cannot_pull_user_from_other_group(self, monkeypatch):
        # 用户在兄弟分组 3 / 上级 1 / 无关 6：按「不存在」处理，不泄露其归属
        _as(monkeypatch, SCOPED_ADMIN, 2)
        _groups(monkeypatch)
        users = _users(monkeypatch, {20: _person(20, group_id=3), 21: _person(21, group_id=1), 22: _person(22, group_id=6)})
        for user_id in (20, 21, 22):
            status, detail = _rejected(partial(self._call, user_id, 4))
            assert (status, detail) == (404, '目标用户不存在'), user_id
        users.set_group_membership.assert_not_called()

    def test_group_admin_cannot_push_member_out_of_scope(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        _groups(monkeypatch)
        users = _users(monkeypatch, {20: _person(20, group_id=5)})
        for group_id in (3, 1, 6, 99):
            assert _rejected(partial(self._call, 20, group_id))[0] == 404
        users.set_group_membership.assert_not_called()

    def test_group_admin_cannot_touch_global_admin(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        _groups(monkeypatch)
        users = _users(monkeypatch, {20: _person(20, role='admin', group_id=5)})
        assert _rejected(partial(self._call, 20, 4))[0] == 403
        users.set_group_membership.assert_not_called()

    def test_queries_run_off_event_loop_in_order(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        groups = _groups(monkeypatch)
        # 用户必须在范围内（未分组用户会被 404 拦下，走不到写库那一步）
        users = _users(monkeypatch, {20: _person(20, group_id=5)})
        calls = _record_to_thread(monkeypatch)
        self._call(20, 4)
        assert calls == [groups.list_all, users.get_by_id, users.set_group_membership]


# ============ 任命 / 移除分组管理员 ============

class TestSetGroupAdmin:
    def _call(self, user_id, flag=True):
        return asyncio.run(admin_api.admin_set_user_group_admin(
            user_id=user_id, request=admin_api.UpdateUserGroupAdminRequest(is_group_admin=flag),
            auth_token=TOKEN))

    def test_global_admin_appoints_member_of_any_group(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        _groups(monkeypatch)
        users = _users(monkeypatch, {20: _person(20, group_id=1)})
        result = self._call(20, True)
        assert result['data'] == {'target_user_id': 20, 'group_id': 1, 'is_group_admin': True}
        users.set_group_admin_flag.assert_called_once_with(20, True)

    def test_ungrouped_user_cannot_become_group_admin(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        _groups(monkeypatch)
        users = _users(monkeypatch, {20: _person(20, group_id=None)})
        status, detail = _rejected(partial(self._call, 20, True))
        assert status == 400
        users.set_group_admin_flag.assert_not_called()

    def test_lost_group_between_lookup_and_update_is_400(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        _groups(monkeypatch)
        users = _users(monkeypatch, {20: _person(20, group_id=1)})
        users.set_group_admin_flag.return_value = 0
        assert _rejected(partial(self._call, 20, True))[0] == 400

    def test_group_admin_appoints_admin_of_strict_descendant(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        _groups(monkeypatch)
        users = _users(monkeypatch, {20: _person(20, group_id=4), 21: _person(21, group_id=7)})
        for user_id in (20, 21):
            asyncio.run(admin_api.admin_set_user_group_admin(
                user_id=user_id, request=admin_api.UpdateUserGroupAdminRequest(is_group_admin=True),
                auth_token=TOKEN))
        assert [c.args for c in users.set_group_admin_flag.call_args_list] == [(20, True), (21, True)]

    def test_group_admin_revokes_admin_of_strict_descendant(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        _groups(monkeypatch)
        users = _users(monkeypatch, {20: _person(20, group_id=4, is_group_admin=True)})
        self._call(20, False)
        users.set_group_admin_flag.assert_called_once_with(20, False)

    def test_group_admin_cannot_touch_own_group_including_self(self, monkeypatch):
        # 给自己或同组其他人加冕/摘除都等于绕过上级任命
        _as(monkeypatch, SCOPED_ADMIN, 2)
        _groups(monkeypatch)
        users = _users(monkeypatch, {11: SCOPED_ADMIN, 20: _person(20, group_id=2, is_group_admin=False)})
        for user_id in (11, 20):
            for flag in (True, False):
                assert _rejected(partial(self._call, user_id, flag))[0] == 403
        users.set_group_admin_flag.assert_not_called()

    def test_group_admin_cannot_touch_sibling_parent_or_unrelated(self, monkeypatch):
        # 兄弟分组 / 上级分组 / 无关分组 / 未分组：一律按「不存在」处理（404），
        # 避免借 400/403 的差异探测未分组用户
        _as(monkeypatch, SCOPED_ADMIN, 2)
        _groups(monkeypatch)
        users = _users(monkeypatch, {
            20: _person(20, group_id=3), 21: _person(21, group_id=1), 22: _person(22, group_id=6),
            23: _person(23, group_id=None),
        })
        for user_id in (20, 21, 22, 23):
            for flag in (True, False):
                assert _rejected(partial(self._call, user_id, flag))[0] == 404, (user_id, flag)
        users.set_group_admin_flag.assert_not_called()

    def test_group_admin_cannot_touch_global_admin(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        _groups(monkeypatch)
        users = _users(monkeypatch, {20: _person(20, role='admin', group_id=4)})
        assert _rejected(partial(self._call, 20, True))[0] == 403
        users.set_group_admin_flag.assert_not_called()

    def test_unknown_user_is_404(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        _groups(monkeypatch)
        users = _users(monkeypatch, {})
        assert _rejected(partial(self._call, 77, True))[0] == 404
        users.set_group_admin_flag.assert_not_called()


# ============ 添加成员候选 ============

class TestMemberCandidates:
    def _call(self, group_id, keyword='张'):
        return asyncio.run(admin_api.admin_list_user_group_member_candidates(
            group_id=group_id, keyword=keyword, page=1, page_size=20, auth_token=TOKEN))

    def test_global_admin_searches_everyone_with_remark(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        groups.list_member_candidates.return_value = {'total': 1, 'page': 1, 'page_size': 20,
                                                      'data': [_member(20, 3)]}
        result = self._call(5)['data']
        groups.list_member_candidates.assert_called_once_with(
            5, None, keyword='张', search_remark=True, exclude_global_admins=False, page=1, page_size=20)
        candidate = result['candidates'][0]
        assert candidate['phone'] == '13812345678' and candidate['email'] == 'alice@example.com'
        assert candidate['current_group_name'] == '华北大区' and candidate['display_name'] == '重点客户'

    def test_group_admin_scope_and_masking(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        groups = _groups(monkeypatch)
        groups.list_member_candidates.return_value = {
            'total': 2, 'page': 1, 'page_size': 20,
            'data': [_member(20, 5), _member(21, None)],
        }
        result = self._call(4)['data']
        groups.list_member_candidates.assert_called_once_with(
            4, [2, 4, 5, 7], keyword='张', search_remark=False, exclude_global_admins=True,
            page=1, page_size=20)
        in_scope, ungrouped = result['candidates']
        # 范围内用户：备注优先展示
        assert in_scope['display_name'] == '重点客户' and in_scope['current_group_name'] == '江苏'
        # 未分组用户：不暴露备注，账号脱敏
        assert ungrouped['display_name'] == '小红' and ungrouped['current_group_name'] is None
        assert ungrouped['phone'] == '138****5678' and ungrouped['email'] == 'a***e@example.com'

    def test_blank_keyword_becomes_none(self, monkeypatch):
        _as(monkeypatch, GLOBAL_ADMIN, None)
        groups = _groups(monkeypatch)
        groups.list_member_candidates.return_value = {'total': 0, 'page': 1, 'page_size': 20, 'data': []}
        self._call(5, keyword='   ')
        assert groups.list_member_candidates.call_args.kwargs['keyword'] is None

    def test_group_admin_cannot_search_for_out_of_scope_group(self, monkeypatch):
        _as(monkeypatch, SCOPED_ADMIN, 2)
        groups = _groups(monkeypatch)
        for group_id in (1, 3, 6, 99):
            assert _rejected(partial(self._call, group_id))[0] == 404
        groups.list_member_candidates.assert_not_called()


# ============ 「用户管理 → 成员」页签：调用者范围内的成员平铺列表 ============

def _scope_member(uid, group_id, group_name, role='user', **overrides):
    return {**_member(uid, group_id, **overrides), 'group_name': group_name, 'role': role}


class TestScopeMembers:
    """GET /api/admin/members：范围只从 token 推导，接口不接收任何范围参数"""

    def _call(self, **overrides):
        params = dict(keyword=None, group_id=None, page=1, page_size=20, auth_token=TOKEN)
        params.update(overrides)
        return asyncio.run(admin_api.admin_list_scope_members(**params))

    def test_requires_login_then_group_admin(self, monkeypatch):
        _tokens(monkeypatch, token_user=None)
        assert _rejected(self._call)[0] == 401
        _tokens(monkeypatch)
        _users(monkeypatch, {9: _person(9)})
        assert _rejected(self._call)[0] == 403

    def test_group_admin_lists_own_subtree_masked_without_remark_search(self, monkeypatch):
        groups = _groups(monkeypatch)
        groups.search_members.return_value = {
            'total': 3, 'page': 1, 'page_size': 20,
            'data': [
                _scope_member(11, 2, '华东大区', is_group_admin=1, computing_power=150),
                _scope_member(20, 4, '上海', remark='', computing_power=7),
                _scope_member(21, 7, '浦东', role='admin'),
            ],
        }
        thread_calls = _record_to_thread(monkeypatch)
        _power(monkeypatch, {11: 150})
        _as(monkeypatch, SCOPED_ADMIN, 2)

        result = self._call(keyword=' 张 ')['data']

        # 范围 = 所在分组 + 全部后代；关键字去首尾空白；分组管理员不按备注搜索
        assert groups.search_members.call_args.args == ([2, 4, 5, 7],)
        assert groups.search_members.call_args.kwargs == {
            'keyword': '张', 'search_remark': False, 'page': 1, 'page_size': 20}
        # 三处同步 DB 调用（取分组树、查成员、读调用者自己的余额）都经 to_thread 卸载
        assert thread_calls == [
            admin_api.UserGroupModel.list_all,
            admin_api.UserGroupModel.search_members,
            admin_api.ComputingPowerModel.get_by_user_id,
        ]
        assert result['scope_group_id'] == 2 and result['total'] == 3
        # 「我的余额」：分配算力从自己的余额转出，界面要显示还能分多少
        assert result['my_power'] == 150
        root_admin, member, global_admin = result['members']
        # 账号脱敏
        assert root_admin['phone'] == '138****5678' and root_admin['email'] == 'a***e@example.com'
        # 所在分组就是管理范围的根 → 不能任命；下级分组的成员 → 可以
        assert root_admin['is_group_admin'] is True and root_admin['can_manage_admins'] is False
        assert member['can_manage_admins'] is True and member['group_name'] == '上海'
        # 范围内的全局管理员：如实标记，且不可任命
        assert global_admin['is_global_admin'] is True and global_admin['can_manage_admins'] is False
        # 成员的算力余额；没有算力记录的按 0 处理
        assert (root_admin['computing_power'], member['computing_power'], global_admin['computing_power']) == (150, 7, 0)

    def test_global_admin_lists_everyone_unmasked(self, monkeypatch):
        groups = _groups(monkeypatch)
        groups.search_members.return_value = {
            'total': 2, 'page': 1, 'page_size': 20,
            'data': [_scope_member(30, None, None), _scope_member(9, 2, '华东大区', role='admin')],
        }
        _power(monkeypatch)
        _as(monkeypatch, GLOBAL_ADMIN, None)

        result = self._call()['data']

        assert groups.search_members.call_args.args == (None,)
        assert groups.search_members.call_args.kwargs['search_remark'] is True
        assert result['scope_group_id'] is None
        # 没有算力记录 → 我的余额为 0
        assert result['my_power'] == 0
        ungrouped, global_admin = result['members']
        assert ungrouped['phone'] == '13812345678' and ungrouped['group_name'] is None
        assert ungrouped['can_manage_admins'] is True and global_admin['can_manage_admins'] is False

    def test_group_filter_must_be_in_scope(self, monkeypatch):
        groups = _groups(monkeypatch)
        groups.search_members.return_value = {'total': 0, 'page': 1, 'page_size': 20, 'data': []}
        power = _power(monkeypatch)
        _as(monkeypatch, SCOPED_ADMIN, 2)
        # 上级、兄弟、别的树、不存在 → 一律按不存在处理，且不查库
        for group_id in (1, 3, 6, 99):
            assert _rejected(partial(self._call, group_id=group_id))[0] == 404
        groups.search_members.assert_not_called()
        power.get_by_user_id.assert_not_called()
        # 范围内 → 只查该分组的直属成员（不含下级）
        self._call(group_id=4)
        assert groups.search_members.call_args.args == ([4],)

    def test_blank_keyword_becomes_none(self, monkeypatch):
        groups = _groups(monkeypatch)
        groups.search_members.return_value = {'total': 0, 'page': 1, 'page_size': 20, 'data': []}
        _power(monkeypatch)
        _as(monkeypatch, SCOPED_ADMIN, 2)
        self._call(keyword='   ')
        assert groups.search_members.call_args.kwargs['keyword'] is None


# ============ 分配算力：把调用者自己账户里的算力分给管理范围内的成员 ============

# 以 2（华东大区）的分组管理员 11 为调用者：20 在下级分组、21 在更深的后代、22 在上级分组、
# 23 在兄弟分组、30 未分组
TRANSFER_PEOPLE = {
    9: _person(9, role='admin'),
    11: _person(11, group_id=2, is_group_admin=True, nickname='李四', remark='组长'),
    20: _person(20, group_id=4, nickname='王五', remark='VIP客户'),
    21: _person(21, group_id=7),
    22: _person(22, group_id=1),
    23: _person(23, group_id=3),
    30: _person(30),
}

TRANSFER_DONE = {
    'success': True, 'message': '算力转移成功', 'already_processed': False,
    'data': {'amount': 30, 'from_before': 100, 'from_after': 70, 'to_before': 0, 'to_after': 30},
}


class TestPowerTransfer:
    """POST /api/admin/members/{user_id}/power-transfer：范围只从 token 推导，转出方恒为调用者自己"""

    def _call(self, user_id=20, amount=30, request_id='req-00000001', note=None):
        """运行端点并返回响应体（用户表与分组树由各用例自行布置）"""
        request = admin_api.GroupAdminPowerTransferRequest(amount=amount, request_id=request_id, note=note)
        return asyncio.run(admin_api.admin_transfer_power_to_member(
            user_id=user_id, request=request, auth_token=TOKEN))

    def _rejected(self, **overrides):
        """运行端点，返回 (status_code, detail)；未抛 HTTPException 则测试失败"""
        params = dict(user_id=20, amount=30, request_id='req-00000001', note=None)
        params.update(overrides)
        request = admin_api.GroupAdminPowerTransferRequest(
            amount=params['amount'], request_id=params['request_id'], note=params['note'])
        with pytest.raises(HTTPException) as exc:
            asyncio.run(admin_api.admin_transfer_power_to_member(
                user_id=params['user_id'], request=request, auth_token=TOKEN))
        return exc.value.status_code, exc.value.detail

    def test_requires_login_then_group_admin(self, monkeypatch):
        _tokens(monkeypatch, token_user=None)
        assert _rejected(lambda: self._call())[0] == 401
        _tokens(monkeypatch)
        _users(monkeypatch, {9: _person(9)})  # 登录了，但既不是全局管理员也不是分组管理员
        assert _rejected(lambda: self._call())[0] == 403

    def test_invalid_requests_are_rejected_before_touching_the_database(self, monkeypatch):
        thread_calls = _record_to_thread(monkeypatch)
        groups = _groups(monkeypatch)
        power = _power(monkeypatch)
        _as(monkeypatch, SCOPED_ADMIN, 2)

        # 缺少请求体
        with pytest.raises(HTTPException) as exc:
            asyncio.run(admin_api.admin_transfer_power_to_member(user_id=20, request=None, auth_token=TOKEN))
        assert (exc.value.status_code, exc.value.detail) == (400, "缺少请求体")
        # 数量不为正
        assert self._rejected(amount=0)[0] == 400
        assert self._rejected(amount=-5)[0] == 400
        # 给自己分
        assert self._rejected(user_id=11)[0] == 400
        # 请求号：太短、含非法字符、太长、为空
        for request_id in ('short', 'has space', 'x' * 65, ''):
            assert self._rejected(request_id=request_id)[0] == 400, request_id
        # 备注超长
        status, detail = self._rejected(note='长' * 201)
        assert status == 400 and '200' in detail

        assert thread_calls == []
        groups.list_all.assert_not_called()
        power.transfer_between_users.assert_not_called()

    def test_target_must_be_inside_the_callers_subtree(self, monkeypatch):
        _groups(monkeypatch)
        power = _power(monkeypatch)
        _users(monkeypatch, TRANSFER_PEOPLE)
        _as(monkeypatch, SCOPED_ADMIN, 2)

        # 上级分组、兄弟分组、未分组、不存在 → 一律按不存在处理（防探测），且不动余额
        for target in (22, 23, 30, 99):
            assert self._rejected(user_id=target)[0] == 404, target
        power.transfer_between_users.assert_not_called()

        # 下级分组与更深的后代都可以
        for target in (20, 21):
            assert self._call(user_id=target)['code'] == 0
        assert [call.kwargs['to_user_id'] for call in power.transfer_between_users.call_args_list] == [20, 21]

    def test_happy_path_moves_callers_own_power_and_writes_both_notes(self, monkeypatch):
        _groups(monkeypatch)
        power = _power(monkeypatch, transfer_result=TRANSFER_DONE)
        _users(monkeypatch, TRANSFER_PEOPLE)
        thread_calls = _record_to_thread(monkeypatch)
        # 调用者本人：备注「组长」、昵称「李四」——流水里的称呼应取备注
        _as(monkeypatch, TRANSFER_PEOPLE[11], 2)

        result = self._call(user_id=20, amount=30, request_id='req-00000001', note='  项目补贴  ')

        kwargs = power.transfer_between_users.call_args.kwargs
        # 转出方恒为调用者本人；接收方是指定成员；幂等号带固定前缀
        assert kwargs['from_user_id'] == 11 and kwargs['to_user_id'] == 20
        assert kwargs['amount'] == 30 and kwargs['transaction_id'] == 'gat_req-00000001'
        assert kwargs['message'] == GROUP_ADMIN_TRANSFER_LOG_MESSAGE
        # 流水备注：称呼备注优先；转出方写明分给谁与原因（去首尾空白），接收方写明来自哪位管理员
        assert kwargs['from_note'] == '分给 VIP客户（UID 20，分组「上海」）｜项目补贴'
        assert kwargs['to_note'] == '来自分组管理员 组长（UID 11，分组「华东大区」）'
        assert result == {'code': 0, 'message': '算力分配成功', 'data': TRANSFER_DONE['data']}
        # 三处同步 DB 调用（取分组树、查目标用户、划转）都经 to_thread 卸载
        assert thread_calls == [
            admin_api.UserGroupModel.list_all,
            admin_api.UsersModel.get_by_id,
            admin_api.ComputingPowerModel.transfer_between_users,
        ]

    def test_long_names_do_not_overflow_the_log_column(self, monkeypatch):
        _groups(monkeypatch)
        power = _power(monkeypatch)
        _users(monkeypatch, {**TRANSFER_PEOPLE, 20: _person(20, group_id=4, nickname='名' * 600)})
        _as(monkeypatch, SCOPED_ADMIN, 2)

        self._call(note='长' * 200)

        kwargs = power.transfer_between_users.call_args.kwargs
        assert len(kwargs['from_note']) == COMPUTING_POWER_LOG_NOTE_MAX_LEN
        assert kwargs['from_note'].startswith('分给 名名名')
        assert len(kwargs['to_note']) <= COMPUTING_POWER_LOG_NOTE_MAX_LEN

    def test_model_outcomes_map_to_status_codes(self, monkeypatch):
        _groups(monkeypatch)
        power = _power(monkeypatch)
        _users(monkeypatch, TRANSFER_PEOPLE)
        _as(monkeypatch, SCOPED_ADMIN, 2)

        power.transfer_between_users.return_value = {
            'success': False, 'message': '该转移已处理，请勿重复提交', 'already_processed': True,
        }
        assert self._rejected() == (409, '该转移已处理，请勿重复提交')
        power.transfer_between_users.return_value = {
            'success': False, 'message': '算力不足，无法转移', 'already_processed': False,
        }
        assert self._rejected() == (400, '算力不足，无法转移')
        # 模型没给文案时用接口自己的兜底
        power.transfer_between_users.return_value = {'success': False, 'already_processed': False}
        assert self._rejected() == (400, '算力分配失败')
        power.transfer_between_users.return_value = {'success': False, 'already_processed': True}
        assert self._rejected() == (409, '该分配已处理')

    def test_global_admin_may_transfer_to_anyone(self, monkeypatch):
        _groups(monkeypatch)
        power = _power(monkeypatch)
        _users(monkeypatch, TRANSFER_PEOPLE)
        _as(monkeypatch, GLOBAL_ADMIN, None)

        self._call(user_id=30)  # 未分组用户也可以

        kwargs = power.transfer_between_users.call_args.kwargs
        assert kwargs['from_user_id'] == 9 and kwargs['to_user_id'] == 30
        # 全局管理员不是分组管理员，也没有所在分组
        assert kwargs['to_note'] == '来自管理员 用户9（UID 9）'

    def test_database_failure_is_500(self, monkeypatch):
        _groups(monkeypatch)
        power = _power(monkeypatch)
        power.transfer_between_users.side_effect = RuntimeError('boom')
        _users(monkeypatch, TRANSFER_PEOPLE)
        _as(monkeypatch, SCOPED_ADMIN, 2)
        assert self._rejected() == (500, 'boom')
