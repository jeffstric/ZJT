"""用户分组层级接口的路由级冒烟测试（真实 FastAPI 路由 + TestClient，不连数据库）。

直调端点函数的用例见 test_admin_user_group_hierarchy.py；这里守护 HTTP 接线语义：
- Authorization 头 → token → 身份解析走的是真实 require_group_admin
- JSON 请求体里显式的 "parent_id": null 会被识别为「移动到顶级」，不带字段则不移动
- 查询参数 include_descendants / keyword 的绑定与上限校验
- HTTPException → {"detail": ...} 与状态码
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import admin as admin_api

AUTH = {"Authorization": "Bearer tok"}


def _row(gid, parent_id, member_count=0):
    return {'id': gid, 'name': f'G{gid}', 'remark': None, 'parent_id': parent_id,
            'create_at': None, 'update_at': None, 'member_count': member_count, 'group_admins': []}


# 1 → 2 → 4 → 7、2 → 5、1 → 3；6 独立顶级
ROWS = [_row(1, None), _row(2, 1), _row(3, 1), _row(4, 2), _row(5, 2), _row(6, None), _row(7, 4)]


def _client(monkeypatch, identity):
    """identity: global（全局管理员）/ scoped（2 的分组管理员）/ plain（普通用户）"""
    app = FastAPI()
    app.include_router(admin_api.router)

    person = {
        'global': SimpleNamespace(id=9, role='admin'),
        'scoped': SimpleNamespace(id=11, role='user', group_id=2, is_group_admin=True),
        'plain': SimpleNamespace(id=12, role='user', group_id=None, is_group_admin=False),
    }[identity]
    tokens = MagicMock()
    tokens.get_user_id_by_token.return_value = person.id
    users = MagicMock()
    users.get_by_id.side_effect = lambda uid: person if uid == person.id else None
    users.set_group_membership.return_value = 1
    groups = MagicMock()
    groups.list_all.return_value = [dict(row) for row in ROWS]
    groups.get_by_name.return_value = None
    groups.get_by_id.side_effect = lambda gid: next(
        (SimpleNamespace(id=row['id'], name=row['name']) for row in ROWS if row['id'] == gid), None)
    groups.create.return_value = 99
    groups.update.return_value = 1
    groups.reparent.return_value = 'moved'
    groups.delete.return_value = 'deleted'
    groups.list_members.return_value = {'total': 0, 'page': 1, 'page_size': 20, 'data': []}
    groups.list_member_candidates.return_value = {'total': 0, 'page': 1, 'page_size': 20, 'data': []}

    monkeypatch.setattr(admin_api, "UserTokensModel", tokens)
    monkeypatch.setattr(admin_api, "UsersModel", users)
    monkeypatch.setattr(admin_api, "UserGroupModel", groups)
    return TestClient(app), groups, users


def test_me_reports_identity_per_token(monkeypatch):
    client, _, _ = _client(monkeypatch, 'scoped')
    body = client.get('/api/admin/me', headers=AUTH).json()
    assert body == {'code': 0, 'data': {
        'user_id': 11, 'is_global_admin': False, 'is_group_admin': True,
        'scope_group_id': 2, 'scope_group_name': 'G2',
    }}


def test_me_rejects_plain_user_and_missing_token(monkeypatch):
    client, _, _ = _client(monkeypatch, 'plain')
    resp = client.get('/api/admin/me', headers=AUTH)
    assert resp.status_code == 403 and resp.json() == {'detail': '需要管理员权限'}
    assert client.get('/api/admin/me').status_code == 401


def test_group_tree_route_returns_preorder_rows(monkeypatch):
    client, groups, _ = _client(monkeypatch, 'scoped')
    body = client.get('/api/admin/user-groups', headers=AUTH).json()
    assert [row['id'] for row in body['data']] == [2, 4, 7, 5]
    assert body['data'][0]['depth'] == 0 and body['data'][0]['can_manage_admins'] is False
    groups.list_all.assert_called_once_with()


def test_explicit_null_parent_moves_to_top_level(monkeypatch):
    client, groups, _ = _client(monkeypatch, 'global')
    resp = client.put('/api/admin/user-groups/4', headers=AUTH,
                      json={'name': '上海', 'remark': None, 'parent_id': None})
    assert resp.status_code == 200 and resp.json()['data']['parent_id'] is None
    groups.reparent.assert_called_once_with(4, None)


def test_omitted_parent_field_does_not_move(monkeypatch):
    client, groups, _ = _client(monkeypatch, 'global')
    resp = client.put('/api/admin/user-groups/4', headers=AUTH, json={'name': '上海'})
    assert resp.status_code == 200
    groups.reparent.assert_not_called()
    groups.update.assert_called_once_with(4, name='上海', remark='')


def test_create_as_group_admin_without_parent_is_403(monkeypatch):
    client, groups, _ = _client(monkeypatch, 'scoped')
    resp = client.post('/api/admin/user-groups', headers=AUTH, json={'name': 'x', 'parent_id': None})
    assert resp.status_code == 403 and '子分组' in resp.json()['detail']
    groups.create.assert_not_called()


def test_create_as_global_admin_defaults_to_top_level(monkeypatch):
    client, groups, _ = _client(monkeypatch, 'global')
    resp = client.post('/api/admin/user-groups', headers=AUTH, json={'name': 'x'})
    assert resp.status_code == 200 and resp.json()['data'] == {'id': 99, 'name': 'x', 'remark': '', 'parent_id': None}
    groups.create.assert_called_once_with('x', '', None)


def test_members_query_params_are_bound(monkeypatch):
    client, groups, _ = _client(monkeypatch, 'scoped')
    resp = client.get('/api/admin/user-groups/2/members', headers=AUTH,
                      params={'include_descendants': 'true', 'page': '2', 'page_size': '5'})
    assert resp.status_code == 200
    groups.list_members.assert_called_once_with([2, 4, 5, 7], 2, 5)
    assert resp.json()['data']['can_manage_admins'] is False


def test_members_page_size_over_limit_is_422(monkeypatch):
    client, groups, _ = _client(monkeypatch, 'global')
    resp = client.get('/api/admin/user-groups/2/members', headers=AUTH, params={'page_size': '101'})
    assert resp.status_code == 422
    groups.list_members.assert_not_called()


def test_candidates_keyword_is_trimmed_to_none(monkeypatch):
    client, groups, _ = _client(monkeypatch, 'scoped')
    resp = client.get('/api/admin/user-groups/4/member-candidates', headers=AUTH,
                      params={'keyword': '   ', 'page': '1', 'page_size': '20'})
    assert resp.status_code == 200 and resp.json()['data']['candidates'] == []
    groups.list_member_candidates.assert_called_once_with(
        4, [2, 4, 5, 7], keyword=None, search_remark=False, exclude_global_admins=True,
        page=1, page_size=20)


def test_out_of_scope_group_is_404_over_http(monkeypatch):
    client, groups, _ = _client(monkeypatch, 'scoped')
    for path in ('/api/admin/user-groups/3/members', '/api/admin/user-groups/1/member-candidates'):
        resp = client.get(path, headers=AUTH)
        assert resp.status_code == 404 and resp.json() == {'detail': '分组不存在'}, path


def test_group_admin_is_still_rejected_by_other_admin_routes(monkeypatch):
    """分组管理员身份不放开其他后台接口：仪表盘仍只认全局管理员"""
    client, _, _ = _client(monkeypatch, 'scoped')
    resp = client.get('/api/admin/dashboard', headers=AUTH)
    assert resp.status_code == 403 and resp.json() == {'detail': '需要管理员权限'}


@pytest.mark.parametrize('identity', ['global', 'scoped'])
def test_body_missing_name_fails_validation_over_http(monkeypatch, identity):
    client, _, _ = _client(monkeypatch, identity)
    resp = client.post('/api/admin/user-groups', headers=AUTH, json={})
    # FastAPI 先做必填字段校验（缺 name）
    assert resp.status_code == 422
