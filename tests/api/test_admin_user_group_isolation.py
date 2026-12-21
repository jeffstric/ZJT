"""用户分组「组中组 + 分组管理员」多角色隔离测试（内存桩，不连数据库）。

场景定义在 tests/base/user_group_isolation.py，同一组场景还会原样跑在真实
MySQL 沙箱上（tests/api/test_admin_user_group_realdb.py）。这里验证的是接口层
的授权与范围计算：
- 每个管理员只能看到、改到「本组 + 全部后代」，兄弟分组、上下级、别的树互不影响
- 越权请求一律被拒，且不留下任何痕迹
- 分组管理员分配算力：只能把自己账户里的算力分给范围内的人，余额与流水严格守恒
- 多角色随机混合操作（含大量越权）后，接口返回与底层状态始终吻合
- 分组管理员身份不放开任何其他后台接口
"""

from collections import Counter
from typing import Any, Dict, Optional, Union, get_args, get_origin

import pytest
from fastapi.routing import APIRoute
from pydantic import BaseModel

from api import admin as admin_api
from tests.base import user_group_isolation as iso
from tests.base.user_group_fake_store import (
    FakeGroupModel,
    FakePowerModel,
    FakeTokensModel,
    FakeUsersModel,
    UserGroupFakeStore,
)

GROUP_PREFIX = '/api/admin/user-groups'


class FakeHarness(iso.IsolationHarness):
    def __init__(self, store: UserGroupFakeStore):
        super().__init__()
        self.store = store

    def seed(self, world: dict = iso.DEFAULT_WORLD):
        self.store.reset()
        for gid, name, parent in world['groups']:
            self.store.add_group(gid, name, parent)
        for spec in world['users']:
            self.store.add_user(**{'user_id': spec['id'], **{k: v for k, v in spec.items() if k != 'id'}})

    def token(self, user_id: int) -> str:
        token = f'tok-{user_id}'
        self.store.add_token(token, user_id)
        return token

    def raw_state(self):
        return (
            [dict(group) for group in self.store.groups.values()],
            [dict(user) for user in self.store.users.values()],
        )

    def raw_power(self):
        return dict(self.store.power)

    def power_logs(self):
        return [dict(log) for log in self.store.power_logs]

    def set_remark(self, user_id: int, remark: str):
        self.store.users[user_id]['remark'] = remark

    def set_power(self, user_id: int, amount: int):
        self.store.set_power(user_id, amount)


@pytest.fixture
def harness(monkeypatch):
    store = UserGroupFakeStore()
    monkeypatch.setattr(admin_api, 'UserGroupModel', FakeGroupModel(store))
    monkeypatch.setattr(admin_api, 'UsersModel', FakeUsersModel(store))
    monkeypatch.setattr(admin_api, 'UserTokensModel', FakeTokensModel(store))
    monkeypatch.setattr(admin_api, 'ComputingPowerModel', FakePowerModel(store))
    harness = FakeHarness(store)
    harness.seed()
    return harness


@pytest.mark.parametrize('name', sorted(iso.SCENARIOS))
def test_isolation_scenario(harness, name):
    iso.SCENARIOS[name](harness)


OPERATIONS = ('create', 'rename', 'move', 'delete', 'set_member', 'set_admin', 'members', 'candidates', 'transfer')


@pytest.mark.parametrize('seed', [20261220, 1, 2, 3])
def test_randomized_mixed_operations_stay_consistent(harness, seed):
    """多类角色混着发 400 个随机请求（约四成是越权/非法的），逐步对照独立判定器"""
    iso.run_randomized(harness, seed=seed, iterations=400, check_every=20)


def test_randomized_operations_cover_every_outcome(harness):
    """汇总四个种子后，每类操作都既出现过放行也出现过被拒——否则上面的对照只是空转"""
    total = Counter()
    for seed in (20261220, 1, 2, 3):
        harness.seed()
        total.update(iso.run_randomized(harness, seed=seed, iterations=400, check_every=400))
    stats = dict(total)
    for kind in OPERATIONS:
        assert stats.get(f'{kind}:200', 0) > 0, f'{kind} 没有出现过成功用例: {stats}'
        assert sum(count for key, count in stats.items()
                   if key.startswith(f'{kind}:') and not key.endswith(':200')) > 0, \
            f'{kind} 没有出现过被拒绝的用例: {stats}'
    # 越权拒绝（范围外按不存在处理）确实是随机操作的主体之一
    assert stats.get('rename:404', 0) > 0 and stats.get('set_member:404', 0) > 0
    assert stats.get('move:400', 0) > 0 and stats.get('set_admin:403', 0) > 0
    # 分配算力：既出现过成功，也出现过「范围外 404」与「余额不足 400」
    assert stats.get('transfer:404', 0) > 0 and stats.get('transfer:400', 0) > 0


# ============ 分组管理员身份不放开其他后台接口 ============

# 分组管理员可以走的路由：身份、分组及其成员归属、「用户管理 → 成员」页签的只读列表、
# 把自己账户里的算力分给成员。这份白名单与下面的 test_routes_open_to_group_admins_are_exactly_the_group_surface 配套。
GROUP_ADMIN_OPEN_ROUTES = (
    'GET /api/admin/me',
    'GET /api/admin/members',
    'POST /api/admin/members/{user_id}/power-transfer',
    'GET /api/admin/user-groups',
    'POST /api/admin/user-groups',
    'PUT /api/admin/user-groups/{group_id}',
    'DELETE /api/admin/user-groups/{group_id}',
    'GET /api/admin/user-groups/{group_id}/members',
    'GET /api/admin/user-groups/{group_id}/member-candidates',
    'PUT /api/admin/users/{user_id}/group',
    'PUT /api/admin/users/{user_id}/group-admin',
)


def _group_allowed(path: str) -> bool:
    return path in (iso.ME, GROUP_PREFIX, iso.SCOPE_MEMBERS) \
        or path.startswith(GROUP_PREFIX + '/') or path.startswith(iso.SCOPE_MEMBERS + '/') \
        or path.endswith('/group') or path.endswith('/group-admin')


def _admin_routes(method: str):
    for route in admin_api.router.routes:
        if isinstance(route, APIRoute) and method in route.methods and not _group_allowed(route.path):
            yield route


def test_routes_open_to_group_admins_are_exactly_the_group_surface():
    """对分组管理员放行的路由恰好是上面这些：往白名单里加路由必须同步改这里，防止悄悄放开别的接口"""
    allowed = sorted(
        f'{sorted(route.methods)[0]} {route.path}' for route in admin_api.router.routes
        if isinstance(route, APIRoute) and _group_allowed(route.path)
    )
    assert allowed == sorted(GROUP_ADMIN_OPEN_ROUTES)


def _fill_path(route: APIRoute) -> str:
    path = route.path
    for param in route.dependant.path_params:
        path = path.replace(f'{{{param.name}}}', '1' if param.type_ is int else 'x')
    return path


def _required_query(route: APIRoute) -> Dict[str, Any]:
    """给必填查询参数一个能通过校验的取值（月份参数要 YYYY-MM 格式）"""
    params = {}
    for param in route.dependant.query_params:
        if not param.required:
            continue
        if param.type_ in (int, float):
            params[param.name] = 1
        elif param.type_ is bool:
            params[param.name] = True
        elif 'month' in param.name:
            params[param.name] = '2026-12'
        else:
            params[param.name] = 'x'
    return params


def test_group_admin_cannot_read_any_other_admin_route(harness):
    """分组管理员的 token 打到除分组外的任何一个后台读接口，都只能是 403"""
    denied = []
    for route in _admin_routes('GET'):
        response = harness.get(iso.ADMIN_A1, _fill_path(route), params=_required_query(route))
        assert response.status_code == 403, f'GET {route.path} 对分组管理员返回 {response.status_code}'
        denied.append(route.path)
    assert len(denied) > 20, f'后台读接口数量异常: {len(denied)}'


def _sample(annotation) -> Any:
    """按类型给一个尽量能通过校验的取值；构造不出来返回 None"""
    origin = get_origin(annotation)
    if annotation is Any:
        return 'x'
    if origin is Union:
        for candidate in get_args(annotation):
            if candidate is type(None):
                continue
            value = _sample(candidate)
            if value is not None:
                return value
        return None
    if annotation is int:
        return 1
    if annotation is float:
        return 1.0
    if annotation is str:
        return 'x'
    if annotation is bool:
        return True
    if origin is list:
        return []
    if origin is dict:
        return {}
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return _minimal_body(annotation)
    return None


def _minimal_body(model: Optional[type]) -> Optional[dict]:
    """按请求模型填必填字段，并确认能通过校验；通不过返回 None"""
    if model is None or not isinstance(model, type) or not issubclass(model, BaseModel):
        return None
    body = {}
    for name, field in model.model_fields.items():
        if field.is_required():
            body[name] = _sample(field.annotation)
    try:
        model.model_validate(body)
    except Exception:
        return None
    return body


def test_group_admin_cannot_write_any_other_admin_route(harness):
    """后台的每一个写接口（除分组相关）对分组管理员都必须是 403，且底层状态不变"""
    before = harness.state()
    rejected, unverified = [], []
    for method in ('POST', 'PUT', 'DELETE', 'PATCH'):
        for route in _admin_routes(method):
            body = _minimal_body(getattr(getattr(route, 'body_field', None), 'type_', None))
            if method != 'DELETE' and body is None and getattr(route, 'body_field', None) is not None:
                unverified.append(f'{method} {route.path}')
                continue
            response = harness.request(method, iso.ADMIN_A1, _fill_path(route),
                                       params=_required_query(route), json=body)
            assert response.status_code == 403, f'{method} {route.path} 对分组管理员返回 {response.status_code}'
            rejected.append(f'{method} {route.path}')
    assert harness.state() == before, '被拒绝的写请求不应改动任何状态'
    assert len(rejected) > 20, f'后台写接口数量异常: {len(rejected)}'
    assert not unverified, f'这些写接口没能构造出合法请求体，无法确认鉴权: {unverified}'


def test_global_admin_still_passes_every_guard(harness):
    """收紧的只是分组管理员：全局管理员在分组接口上的行为与以前一致"""
    assert harness.visible_ids(iso.ROOT) == [1, 2, 3, 4, 5, 6]
    harness.post(iso.ROOT, GROUP_PREFIX, json={'name': '新顶级分组'}, expect=200)
    harness.put(iso.ROOT, f'{GROUP_PREFIX}/3', json={'name': 'A1a', 'parent_id': None}, expect=200)
    harness.put(iso.ROOT, f'/api/admin/users/{iso.U_UNGROUPED}/group', json={'group_id': iso.GROUP_B1}, expect=200)
    harness.put(iso.ROOT, f'/api/admin/users/{iso.U_B1}/group-admin', json={'is_group_admin': True}, expect=200)


def test_user_payload_never_leaks_group_admin_flag(harness):
    """users 上新增的标记不能随 User.to_dict 暴露到用户侧接口"""
    from model.users import User

    data = User(id=5, nickname='小明', group_id=2, is_group_admin=1).to_dict()
    assert 'is_group_admin' not in data and 'group_id' not in data
    # 模型对象上能读到（后台鉴权用）
    assert User(id=5, group_id=2, is_group_admin=1).is_group_admin is True
    assert User(id=5).is_group_admin is False and User(id=5).group_id is None
