"""GET /api/user/role 的 is_group_admin：首页据此对所有管理员显示「管理后台」入口。

背景：首页的入口原先只认 role == 'admin'，分组管理员（role 仍是 user）登录后看不到
按钮，只能手输 /admin。现在身份接口多返回一个「是否分组管理员」，判定与后台的
require_group_admin 一致：有归属分组且 users.is_group_admin 为真。只告知用户自己的
身份，不带分组 id、备注等信息。
"""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

TOKENS = {
    'group-admin': 11,
    'flagged-but-ungrouped': 12,
    'plain': 20,
    'global-admin': 9,
    'global-admin-also-group-admin': 10,
}


def _person(uid, role='user', group_id=None, is_group_admin=0):
    return SimpleNamespace(
        id=uid, role=role, nickname=f'用户{uid}', group_id=group_id,
        is_group_admin=bool(is_group_admin), remark='内部标记-不得外泄', phone='13900000000',
    )


PEOPLE = {
    9: _person(9, role='admin'),
    10: _person(10, role='admin', group_id=2, is_group_admin=1),
    11: _person(11, group_id=2, is_group_admin=1),
    12: _person(12, is_group_admin=1),          # 被标记但未分组：不算分组管理员
    20: _person(20, group_id=3),
}


@pytest.fixture(scope='module')
def server_module():
    import server

    return server


@pytest.fixture
def client(monkeypatch, server_module):
    users = SimpleNamespace()
    users.get_by_id = staticmethod(lambda uid: PEOPLE.get(uid))
    monkeypatch.setattr(
        'model.user_tokens.UserTokensModel.get_user_id_by_token',
        staticmethod(lambda token: TOKENS.get(token)),
    )
    monkeypatch.setattr(server_module, 'UsersModel', users)
    monkeypatch.setattr(server_module, 'CHECK_AUTH_TOKEN', False)
    return TestClient(server_module.app)


def _role(client, token):
    response = client.get('/api/user/role', headers={'Authorization': f'Bearer {token}'})
    assert response.status_code == 200
    return response.json()


def test_group_admin_flag_is_reported_while_role_stays_user(client):
    body = _role(client, 'group-admin')
    assert body['code'] == 0
    assert body['data']['role'] == 'user'
    assert body['data']['is_group_admin'] is True
    # 只告知身份：不带分组归属与备注
    assert set(body['data']) == {'id', 'role', 'nickname', 'display_name', 'is_group_admin'}


def test_flag_without_group_membership_is_not_a_group_admin(client):
    assert _role(client, 'flagged-but-ungrouped')['data']['is_group_admin'] is False


def test_plain_user_is_not_a_group_admin(client):
    body = _role(client, 'plain')
    assert body['data']['role'] == 'user' and body['data']['is_group_admin'] is False


def test_global_admin_unaffected(client):
    body = _role(client, 'global-admin')
    assert body['data']['role'] == 'admin' and body['data']['is_group_admin'] is False


def test_global_admin_who_is_also_group_admin(client):
    """首页按钮对两种身份都显示；这里如实带出标记，后台仍以全局身份优先"""
    body = _role(client, 'global-admin-also-group-admin')
    assert body['data']['role'] == 'admin' and body['data']['is_group_admin'] is True


@pytest.mark.parametrize('headers', [
    {},                                                   # 未带凭据
    {'Authorization': 'Bearer not-a-token'},              # 无效凭据
])
def test_without_valid_token_no_identity_is_returned(client, headers):
    body = client.get('/api/user/role', headers=headers).json()
    assert body['code'] != 0
    assert 'data' not in body
