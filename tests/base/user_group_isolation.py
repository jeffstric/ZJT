# -*- coding: utf-8 -*-
"""用户分组「组中组 + 分组管理员」的多角色隔离场景。

同一组场景跑两遍：内存桩（tests/api/test_admin_user_group_isolation.py，进 CI）
与真实 MySQL 沙箱（tests/api/test_admin_user_group_realdb.py，opt-in）。
场景只通过 HTTP 接口操作、只通过底层原始状态做断言，不依赖被测代码的内部实现。

世界（DEFAULT_WORLD）：
        1 A 大组                     5 B 大组
        ├── 2 A1 ── 3 A1a            └── 6 B1
        └── 4 A2
    管理员：9 全局；11 管 A；12 管 A1；13 管 A2；15 管 B；16 管 B1
    普通成员：20∈A1 21∈A1a 22∈A2 25∈B1 26∈A；30、31 未分组

期望结果由 Oracle 按文档规则独立实现，不复用 api/admin.py 的判断逻辑。
"""
import random
from typing import Any, Dict, List, Optional, Set, Tuple

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import admin as admin_api

ROOT = 9
ADMIN_A, ADMIN_A1, ADMIN_A2 = 11, 12, 13
ADMIN_B, ADMIN_B1 = 15, 16
U_A1, U_A1A, U_A2 = 20, 21, 22
U_B1, U_A = 25, 26
U_UNGROUPED, PLAIN = 30, 31

GROUP_A, GROUP_A1, GROUP_A1A, GROUP_A2, GROUP_B, GROUP_B1 = 1, 2, 3, 4, 5, 6

GROUPS = '/api/admin/user-groups'
ME = '/api/admin/me'
SCOPE_MEMBERS = '/api/admin/members'   # 「用户管理 → 成员」页签：调用者范围内的成员平铺列表
POWER_TRANSFER = SCOPE_MEMBERS + '/{uid}/power-transfer'   # 把调用者自己的算力分给成员

DEFAULT_WORLD = {
    'groups': [
        (GROUP_A, 'A 大组', None),
        (GROUP_A1, 'A1', GROUP_A),
        (GROUP_A1A, 'A1a', GROUP_A1),
        (GROUP_A2, 'A2', GROUP_A),
        (GROUP_B, 'B 大组', None),
        (GROUP_B1, 'B1', GROUP_B),
    ],
    'users': [
        dict(id=ROOT, role='admin'),
        dict(id=ADMIN_A, group_id=GROUP_A, is_group_admin=True),
        dict(id=ADMIN_A1, group_id=GROUP_A1, is_group_admin=True),
        dict(id=ADMIN_A2, group_id=GROUP_A2, is_group_admin=True),
        dict(id=ADMIN_B, group_id=GROUP_B, is_group_admin=True),
        dict(id=ADMIN_B1, group_id=GROUP_B1, is_group_admin=True),
        dict(id=U_A1, group_id=GROUP_A1),
        dict(id=U_A1A, group_id=GROUP_A1A),
        dict(id=U_A2, group_id=GROUP_A2),
        dict(id=U_B1, group_id=GROUP_B1),
        dict(id=U_A, group_id=GROUP_A),
        dict(id=U_UNGROUPED),
        dict(id=PLAIN),
    ],
}

# 参与随机混合操作的角色：全局、各层分组管理员、普通成员（后者恒 403）
ACTORS = (ROOT, ADMIN_A, ADMIN_A1, ADMIN_A2, ADMIN_B, ADMIN_B1, U_A1, U_B1, PLAIN)


# ---------- 纯函数：只看原始状态 ----------
def subtree_ids(groups: Dict[int, Dict[str, Any]], root: int) -> Set[int]:
    children: Dict[Optional[int], List[int]] = {}
    for gid, group in groups.items():
        children.setdefault(group['parent_id'], []).append(gid)
    result, stack = set(), [root]
    while stack:
        current = stack.pop()
        if current in result or current not in groups:
            continue
        result.add(current)
        stack.extend(children.get(current, ()))
    return result


def view(state: dict, root: int) -> dict:
    """某棵子树（及其成员）的快照，用于「这棵树没被别处的操作改动」的比对"""
    ids = subtree_ids(state['groups'], root)
    return {
        'groups': {gid: dict(state['groups'][gid]) for gid in ids},
        'users': {uid: dict(user) for uid, user in state['users'].items()
                  if user['group_id'] in ids},
    }


def relative_depth(groups: Dict[int, Dict[str, Any]], gid: int, stop: Optional[int]) -> int:
    """从 gid 向上走到 stop（None=走到顶级）经过的边数；父链断裂或成环时断言失败"""
    depth, current, seen = 0, gid, set()
    while current != stop:
        assert current in groups and current not in seen, '父链断裂或成环'
        seen.add(current)
        current = groups[current]['parent_id']
        if current is None:
            break
        depth += 1
    return depth


# ---------- 统一入口 ----------
class IsolationHarness:
    """隔离场景的统一入口。子类只负责造数据、发 token、读原始状态。"""

    def __init__(self):
        app = FastAPI()
        app.include_router(admin_api.router)
        self.client = TestClient(app)

    # --- 子类实现 ---
    def seed(self, world: dict = DEFAULT_WORLD) -> None:
        raise NotImplementedError

    def token(self, user_id: int) -> str:
        raise NotImplementedError

    def raw_state(self) -> Tuple[List[dict], List[dict]]:
        """返回 (分组行, 用户行)；分组行含 id/name/remark/parent_id，用户行含 id/role/group_id/is_group_admin"""
        raise NotImplementedError

    def set_remark(self, uid: int, remark: str) -> None:
        """直接改底层的管理员备注（不经过接口）"""
        raise NotImplementedError

    def raw_power(self) -> Dict[int, int]:
        """返回 {用户id: 算力余额}，只有拿到过算力的用户才在里面（computing_power 表）"""
        raise NotImplementedError

    def power_logs(self) -> List[dict]:
        """返回算力流水原始行：user_id / behavior / computing_power / from / to / message / note / transaction_id"""
        raise NotImplementedError

    def set_power(self, uid: int, amount: int) -> None:
        """直接设置某人的算力余额（不经过接口）"""
        raise NotImplementedError

    # --- 状态 ---
    def state(self) -> dict:
        group_rows, user_rows = self.raw_state()
        return {
            'groups': {
                int(row['id']): {'name': row['name'], 'remark': row['remark'], 'parent_id': row['parent_id']}
                for row in group_rows
            },
            'users': {
                int(row['id']): {
                    'role': row['role'], 'group_id': row['group_id'],
                    'is_group_admin': int(row['is_group_admin'] or 0),
                }
                for row in user_rows
            },
            # 算力余额与分配流水：只有「分配算力」会改它们，其余任何操作（含被拒绝的分配）前后必须原样
            'power': dict(self.raw_power()),
            'power_logs': [dict(log) for log in self.power_logs()],
        }

    def view(self, root: int) -> dict:
        return view(self.state(), root)

    def user(self, uid: int) -> dict:
        return self.state()['users'][uid]

    # --- HTTP ---
    def _headers(self, user: Optional[int]) -> dict:
        return {} if user is None else {'Authorization': f'Bearer {self.token(user)}'}

    def request(self, method: str, user: Optional[int], path: str, *, params=None, json=None, expect=None):
        response = self.client.request(method, path, params=params, json=json, headers=self._headers(user))
        if expect is not None:
            assert response.status_code == expect, (
                f'{method} {path} by user={user}: 期望 {expect}，实际 {response.status_code} '
                f'{response.text[:300]}'
            )
        return response

    def get(self, user, path, *, params=None, expect=None):
        return self.request('GET', user, path, params=params, expect=expect)

    def put(self, user, path, *, json=None, expect=None):
        return self.request('PUT', user, path, json=json, expect=expect)

    def post(self, user, path, *, json=None, expect=None):
        return self.request('POST', user, path, json=json, expect=expect)

    def delete(self, user, path, *, expect=None):
        return self.request('DELETE', user, path, expect=expect)

    # --- 常用读取 ---
    def me(self, user: int) -> dict:
        return self.get(user, ME, expect=200).json()['data']

    def visible_ids(self, user: int) -> List[int]:
        return [row['id'] for row in self.get(user, GROUPS, expect=200).json()['data']]

    def group_rows(self, user: int) -> Dict[int, dict]:
        return {row['id']: row for row in self.get(user, GROUPS, expect=200).json()['data']}

    def admin_flags(self, user: int) -> Dict[int, bool]:
        return {gid: row['can_manage_admins'] for gid, row in self.group_rows(user).items()}

    def names(self, user: int) -> Set[str]:
        return {row['name'] for row in self.group_rows(user).values()}

    def group_admin_ids(self, user: int, gid: int) -> Set[int]:
        return {admin['user_id'] for admin in self.group_rows(user)[gid]['group_admins']}

    def find_group(self, name: str) -> int:
        matched = [gid for gid, group in self.state()['groups'].items() if group['name'] == name]
        assert len(matched) == 1, f'按名称 {name!r} 应恰好命中一个分组，实际 {matched}'
        return matched[0]

    def member_ids(self, user: int, gid: int, include_descendants: bool = False) -> Set[int]:
        response = self.get(user, f'{GROUPS}/{gid}/members',
                            params={'include_descendants': str(include_descendants).lower(), 'page_size': 100},
                            expect=200)
        return {member['user_id'] for member in response.json()['data']['members']}

    def candidate_ids(self, user: int, gid: int) -> Set[int]:
        response = self.get(user, f'{GROUPS}/{gid}/member-candidates', params={'page_size': 100}, expect=200)
        return {candidate['user_id'] for candidate in response.json()['data']['candidates']}

    def scope_members(self, user: int, params: Optional[dict] = None) -> List[dict]:
        query = {'page_size': 100, **(params or {})}
        return self.get(user, SCOPE_MEMBERS, params=query, expect=200).json()['data']['members']

    def scope_member_ids(self, user: int, params: Optional[dict] = None) -> Set[int]:
        return {member['user_id'] for member in self.scope_members(user, params)}

    def my_power(self, user: int) -> int:
        """成员列表接口报告的「调用者自己的算力余额」"""
        return self.get(user, SCOPE_MEMBERS, expect=200).json()['data']['my_power']

    # --- 算力 ---
    def power(self, uid: int) -> int:
        """底层的算力余额；没有算力记录按 0 处理"""
        return self.raw_power().get(uid, 0)

    def transfer(self, user, target: int, amount: int, request_id: str, note: Optional[str] = None, expect=None):
        """把 user 自己的算力分给 target；request_id 用于幂等"""
        return self.post(
            user, POWER_TRANSFER.format(uid=target),
            json={'amount': amount, 'request_id': request_id, 'note': note}, expect=expect,
        )


# ---------- 固定场景 ----------
def scenario_visibility(h: IsolationHarness):
    """每个管理员只看到「本组 + 全部后代」：上级能看到下级，兄弟之间、两棵树之间互不可见"""
    assert h.visible_ids(ROOT) == [1, 2, 3, 4, 5, 6]
    assert h.visible_ids(ADMIN_A) == [1, 2, 3, 4]
    assert h.visible_ids(ADMIN_A1) == [2, 3]
    assert h.visible_ids(ADMIN_A2) == [4]
    assert h.visible_ids(ADMIN_B) == [5, 6]
    assert h.visible_ids(ADMIN_B1) == [6]
    # 管理员开关：只能动严格下级分组的，所在分组（含自己）锁定
    assert h.admin_flags(ADMIN_A) == {1: False, 2: True, 3: True, 4: True}
    assert h.admin_flags(ADMIN_A1) == {2: False, 3: True}
    assert h.admin_flags(ADMIN_A2) == {4: False}
    assert h.admin_flags(ADMIN_B) == {5: False, 6: True}
    # 身份接口如实报告范围
    assert h.me(ADMIN_A1) == {
        'user_id': ADMIN_A1, 'is_global_admin': False, 'is_group_admin': True,
        'scope_group_id': GROUP_A1, 'scope_group_name': 'A1',
    }
    assert h.me(ROOT)['is_global_admin'] is True and h.me(ROOT)['scope_group_id'] is None
    # 普通成员、未分组用户、未登录
    for user in (U_A1, PLAIN):
        h.get(user, GROUPS, expect=403)
        h.get(user, ME, expect=403)
    h.get(None, GROUPS, expect=401)
    # 成员视图只含自己范围内的人
    assert h.member_ids(ADMIN_A1, GROUP_A1, include_descendants=True) == {ADMIN_A1, U_A1, U_A1A}
    assert h.member_ids(ADMIN_A2, GROUP_A2, include_descendants=True) == {ADMIN_A2, U_A2}
    assert h.member_ids(ADMIN_B1, GROUP_B1) == {ADMIN_B1, U_B1}
    assert h.member_ids(ADMIN_A, GROUP_A, include_descendants=True) == {
        ADMIN_A, U_A, ADMIN_A1, U_A1, U_A1A, ADMIN_A2, U_A2,
    }
    # 范围外的分组按不存在处理：上级、兄弟、另一棵树
    for gid in (GROUP_A, GROUP_A2, GROUP_B, GROUP_B1, 999):
        h.get(ADMIN_A1, f'{GROUPS}/{gid}/members', expect=404)
        h.get(ADMIN_A1, f'{GROUPS}/{gid}/member-candidates', expect=404)


def scenario_edit_only_within_own_scope(h: IsolationHarness):
    """每个管理员对范围外的分组发起编辑一律 404，整体状态不变；范围内的编辑只影响该分组"""
    before = h.state()
    scopes = {
        ADMIN_A: {1, 2, 3, 4}, ADMIN_A1: {2, 3}, ADMIN_A2: {4},
        ADMIN_B: {5, 6}, ADMIN_B1: {6},
    }
    for actor, scope in scopes.items():
        for gid in list(before['groups']):
            if gid not in scope:
                h.put(actor, f'{GROUPS}/{gid}', json={'name': '越权改名'}, expect=404)
    assert h.state() == before

    h.put(ADMIN_A1, f'{GROUPS}/{GROUP_A1A}', json={'name': 'A1a 改名'}, expect=200)
    after = h.state()
    assert after['groups'][GROUP_A1A]['name'] == 'A1a 改名'
    # 只有这一个分组变了；用户归属与身份没有任何变化；B 树完全不变
    assert {k: v for k, v in after['groups'].items() if k != GROUP_A1A} == \
        {k: v for k, v in before['groups'].items() if k != GROUP_A1A}
    assert after['users'] == before['users']
    assert h.view(GROUP_B) == view(before, GROUP_B)
    # 上级看得到下级管理员做的修改，兄弟与另一棵树看不到
    assert 'A1a 改名' in h.names(ADMIN_A) and 'A1a 改名' in h.names(ADMIN_A1)
    assert 'A1a 改名' not in h.names(ADMIN_A2) and 'A1a 改名' not in h.names(ADMIN_B)


def scenario_create_lands_only_in_own_tree(h: IsolationHarness):
    """小组管理员新建的子分组只出现在自己和上级的树里；越权创建全部被拒且不留痕"""
    b_before, a2_before = h.view(GROUP_B), h.view(GROUP_A2)
    h.post(ADMIN_A1, GROUPS, json={'name': 'A1 新子组', 'parent_id': GROUP_A1}, expect=200)
    new_id = h.find_group('A1 新子组')
    assert h.state()['groups'][new_id]['parent_id'] == GROUP_A1
    assert h.visible_ids(ADMIN_A1) == [2, 3, new_id]
    assert new_id in h.visible_ids(ADMIN_A)
    assert new_id not in h.visible_ids(ADMIN_A2) and new_id not in h.visible_ids(ADMIN_B)
    assert h.view(GROUP_B) == b_before and h.view(GROUP_A2) == a2_before

    before = h.state()
    # 顶级 / 上级 / 兄弟 / 另一棵树 / 不存在的父分组
    h.post(ADMIN_A1, GROUPS, json={'name': '越权组'}, expect=403)
    for parent in (GROUP_A, GROUP_A2, GROUP_B, 999):
        h.post(ADMIN_A1, GROUPS, json={'name': '越权组', 'parent_id': parent}, expect=404)
    assert h.state() == before
    # 与另一棵树重名也会被拒（名称全局唯一），且不会改动对方
    h.post(ADMIN_A1, GROUPS, json={'name': 'B 大组', 'parent_id': GROUP_A1}, expect=400)
    h.put(ADMIN_A1, f'{GROUPS}/{GROUP_A1}', json={'name': 'B1'}, expect=400)
    assert h.state() == before


def scenario_move_group(h: IsolationHarness):
    """移动分组：小组管理员不能把分组挪出自己的子树；上级挪动后下级的范围随之变化，别的树不受影响"""
    b_before = h.view(GROUP_B)
    before = h.state()
    name = before['groups'][GROUP_A1A]['name']
    # 挪到上级 / 兄弟下面 → 404；挪到顶级、挪自己所在的分组 → 403
    h.put(ADMIN_A1, f'{GROUPS}/{GROUP_A1A}', json={'name': name, 'parent_id': GROUP_A}, expect=404)
    h.put(ADMIN_A1, f'{GROUPS}/{GROUP_A1A}', json={'name': name, 'parent_id': GROUP_A2}, expect=404)
    h.put(ADMIN_A1, f'{GROUPS}/{GROUP_A1A}', json={'name': name, 'parent_id': None}, expect=403)
    h.put(ADMIN_A1, f'{GROUPS}/{GROUP_A1}', json={'name': 'A1', 'parent_id': GROUP_A2}, expect=403)
    assert h.state() == before

    # 上级管理员把 A1a 从 A1 挪到 A2：A1 的范围缩小，A2 的范围扩大
    response = h.put(ADMIN_A, f'{GROUPS}/{GROUP_A1A}', json={'name': name, 'parent_id': GROUP_A2}, expect=200)
    assert response.json()['data']['parent_id'] == GROUP_A2
    assert h.visible_ids(ADMIN_A) == [1, 2, 4, 3]
    assert h.visible_ids(ADMIN_A1) == [2]
    assert h.visible_ids(ADMIN_A2) == [4, 3]
    assert h.view(GROUP_B) == b_before
    # 成员归属不变，但可见性跟着分组走
    assert h.user(U_A1A)['group_id'] == GROUP_A1A
    assert U_A1A in h.member_ids(ADMIN_A2, GROUP_A2, include_descendants=True)
    assert U_A1A not in h.member_ids(ADMIN_A1, GROUP_A1, include_descendants=True)
    # 失去 A1a 之后，A1 的管理员对它什么都做不了
    h.get(ADMIN_A1, f'{GROUPS}/{GROUP_A1A}/members', expect=404)
    h.put(ADMIN_A1, f'{GROUPS}/{GROUP_A1A}', json={'name': 'x'}, expect=404)
    h.delete(ADMIN_A1, f'{GROUPS}/{GROUP_A1A}', expect=404)
    # 全局管理员挪回去，A1 的管理员恢复
    h.put(ROOT, f'{GROUPS}/{GROUP_A1A}', json={'name': name, 'parent_id': GROUP_A1}, expect=200)
    assert h.visible_ids(ADMIN_A1) == [2, 3]
    assert h.view(GROUP_B) == b_before
    # 成环：挪到自己或自己的后代下面
    h.put(ROOT, f'{GROUPS}/{GROUP_A1}', json={'name': 'A1', 'parent_id': GROUP_A1A}, expect=400)
    h.put(ROOT, f'{GROUPS}/{GROUP_A1A}', json={'name': name, 'parent_id': GROUP_A1A}, expect=400)
    h.put(ROOT, f'{GROUPS}/{GROUP_A1A}', json={'name': name, 'parent_id': 999}, expect=404)
    # 不带 parent_id 的编辑不会移动
    h.put(ADMIN_A1, f'{GROUPS}/{GROUP_A1A}', json={'name': name, 'remark': '只改备注'}, expect=200)
    assert h.user(U_A1A)['group_id'] == GROUP_A1A and h.visible_ids(ADMIN_A1) == [2, 3]


def scenario_membership(h: IsolationHarness):
    """成员归属：只能在范围内挪动；未分组用户与范围外的人挪不动，也不会被改到"""
    b_before, a2_before = h.view(GROUP_B), h.view(GROUP_A2)
    # 候选：本范围内其他分组的成员；未分组用户一律不可见（分组管理员不能枚举全站未分组用户）
    assert h.candidate_ids(ADMIN_A1, GROUP_A1) == {U_A1A}
    assert h.candidate_ids(ADMIN_A2, GROUP_A2) == set()
    assert h.candidate_ids(ADMIN_B1, GROUP_B1) == set()
    assert h.candidate_ids(ADMIN_A, GROUP_A) == {ADMIN_A1, U_A1, U_A1A, ADMIN_A2, U_A2}
    everyone = set(h.state()['users'])
    assert h.candidate_ids(ROOT, GROUP_A1) == everyone - {ADMIN_A1, U_A1}

    before = h.state()
    # 树外的人（兄弟分组、另一棵树、上级分组的直属成员）与未分组用户：404，归属不变
    for target_user in (U_A2, U_B1, U_A, ADMIN_B, U_UNGROUPED, PLAIN, 999):
        h.put(ADMIN_A1, f'/api/admin/users/{target_user}/group', json={'group_id': GROUP_A1A}, expect=404)
    # 自己的人也不能挪到范围外（兄弟、另一棵树、不存在的分组）
    for target_group in (GROUP_A2, GROUP_B1, 999):
        h.put(ADMIN_A1, f'/api/admin/users/{U_A1}/group', json={'group_id': target_group}, expect=404)
    # 全局管理员的归属不归分组管理员管
    h.put(ADMIN_A1, f'/api/admin/users/{ROOT}/group', json={'group_id': GROUP_A1A}, expect=403)
    assert h.state() == before

    # 范围内挪动：A1a → A1
    h.put(ADMIN_A1, f'/api/admin/users/{U_A1A}/group', json={'group_id': GROUP_A1}, expect=200)
    assert h.user(U_A1A)['group_id'] == GROUP_A1
    # 移出到未分组：范围内的人可以移出，移出后分组管理员就管不到他了
    h.put(ADMIN_A1, f'/api/admin/users/{U_A1}/group', json={'group_id': None}, expect=200)
    assert h.user(U_A1)['group_id'] is None
    assert h.member_ids(ADMIN_A1, GROUP_A1, include_descendants=True) == {ADMIN_A1, U_A1A}
    # 别的分组、别的树一个都没变
    assert h.view(GROUP_B) == b_before and h.view(GROUP_A2) == a2_before
    assert h.user(U_A)['group_id'] == GROUP_A
    assert h.user(U_UNGROUPED)['group_id'] is None and h.user(PLAIN)['group_id'] is None
    # 候选随之更新：A1a 已空，移出的 U_A1 变成未分组后不可见
    assert h.candidate_ids(ADMIN_A1, GROUP_A1) == set()


def scenario_admin_appointment(h: IsolationHarness):
    """任命管理员：只能任命/移除严格下级分组的；任何越权尝试都不改变任何人的身份"""
    b_before = h.view(GROUP_B)
    before = h.state()
    appoint = f'/api/admin/users/{{uid}}/group-admin'
    # 本组（含自己）
    h.put(ADMIN_A1, appoint.format(uid=U_A1), json={'is_group_admin': True}, expect=403)
    h.put(ADMIN_A1, appoint.format(uid=ADMIN_A1), json={'is_group_admin': False}, expect=403)
    # 兄弟分组、另一棵树、上级分组的管理员：范围外，按「不存在」处理
    for target in (ADMIN_A2, ADMIN_B, ADMIN_B1, ADMIN_A):
        h.put(ADMIN_A1, appoint.format(uid=target), json={'is_group_admin': False}, expect=404)
    # 范围外的人不能被任命
    for target in (U_A, U_A2, U_B1):
        h.put(ADMIN_A1, appoint.format(uid=target), json={'is_group_admin': True}, expect=404)
    # 未分组的人同样按「不存在」处理（不能借 400/403 的差异探测未分组用户）；全局管理员 403
    h.put(ADMIN_A1, appoint.format(uid=U_UNGROUPED), json={'is_group_admin': True}, expect=404)
    h.put(ADMIN_A1, appoint.format(uid=ROOT), json={'is_group_admin': True}, expect=403)
    assert h.state() == before

    # 任命严格下级分组（A1a）的成员
    h.put(ADMIN_A1, appoint.format(uid=U_A1A), json={'is_group_admin': True}, expect=200)
    assert h.user(U_A1A)['is_group_admin'] == 1
    assert h.visible_ids(U_A1A) == [GROUP_A1A]
    assert h.admin_flags(U_A1A) == {GROUP_A1A: False}
    assert h.group_admin_ids(ADMIN_A, GROUP_A1A) == {U_A1A}
    # 重复任命必须幂等：MySQL 对「值没变化」的 UPDATE 返回 0 行，不能据此判成「用户未分组」
    h.put(ADMIN_A1, appoint.format(uid=U_A1A), json={'is_group_admin': True}, expect=200)
    assert h.user(U_A1A)['is_group_admin'] == 1
    # 新管理员同样管不到上级、兄弟和别的管理员（范围外一律 404）
    h.put(U_A1A, appoint.format(uid=ADMIN_A1), json={'is_group_admin': False}, expect=404)
    h.put(U_A1A, appoint.format(uid=ADMIN_A2), json={'is_group_admin': False}, expect=404)
    h.put(U_A1A, f'{GROUPS}/{GROUP_A1}', json={'name': 'x'}, expect=404)
    # 任命它的上级可以撤销它；撤销后立即失权
    h.put(ADMIN_A1, appoint.format(uid=U_A1A), json={'is_group_admin': False}, expect=200)
    h.get(U_A1A, GROUPS, expect=403)
    # 重复撤销同样幂等
    h.put(ADMIN_A1, appoint.format(uid=U_A1A), json={'is_group_admin': False}, expect=200)
    assert h.user(U_A1A)['is_group_admin'] == 0
    # 再往上：A 的管理员能撤销 A1 的管理员；A2 的管理员不受牵连
    h.put(ADMIN_A, appoint.format(uid=ADMIN_A1), json={'is_group_admin': False}, expect=200)
    h.get(ADMIN_A1, GROUPS, expect=403)
    assert h.visible_ids(ADMIN_A2) == [GROUP_A2]
    assert h.user(ADMIN_A2)['is_group_admin'] == 1
    assert h.view(GROUP_B) == b_before
    # 已失权的 A1 管理员再任命别人也不行
    h.put(ADMIN_A1, appoint.format(uid=U_A1A), json={'is_group_admin': True}, expect=403)


def scenario_admin_bound_to_membership(h: IsolationHarness):
    """管理员身份绑定归属：换组即失去原组管理权，也不会在新组自动获得管理权"""
    # 归属没变（设回同一个分组）：标记保留
    h.put(ROOT, f'/api/admin/users/{ADMIN_A2}/group', json={'group_id': GROUP_A2}, expect=200)
    assert h.user(ADMIN_A2)['is_group_admin'] == 1
    # 未分组用户再设为未分组：不报错
    h.put(ROOT, f'/api/admin/users/{PLAIN}/group', json={'group_id': None}, expect=200)

    # 上级管理员把 A2 的管理员挪到 A1：A2 不再有管理员，A1 也不会因此多出管理员
    h.put(ADMIN_A, f'/api/admin/users/{ADMIN_A2}/group', json={'group_id': GROUP_A1}, expect=200)
    assert h.user(ADMIN_A2) == {'role': 'user', 'group_id': GROUP_A1, 'is_group_admin': 0}
    h.get(ADMIN_A2, GROUPS, expect=403)
    assert h.group_admin_ids(ROOT, GROUP_A2) == set()
    assert h.group_admin_ids(ROOT, GROUP_A1) == {ADMIN_A1}
    # 挪回去不会自动恢复，需要重新任命
    h.put(ADMIN_A, f'/api/admin/users/{ADMIN_A2}/group', json={'group_id': GROUP_A2}, expect=200)
    assert h.user(ADMIN_A2)['is_group_admin'] == 0
    h.get(ADMIN_A2, GROUPS, expect=403)

    # 全局管理员把 B1 的管理员挪进 A 树：B 树少一个管理员，A 树不多出管理员
    h.put(ROOT, f'/api/admin/users/{ADMIN_B1}/group', json={'group_id': GROUP_A1}, expect=200)
    assert h.user(ADMIN_B1)['is_group_admin'] == 0
    h.get(ADMIN_B1, GROUPS, expect=403)
    assert h.group_admin_ids(ADMIN_B, GROUP_B1) == set()
    assert h.group_admin_ids(ADMIN_A, GROUP_A1) == {ADMIN_A1}
    assert h.visible_ids(ADMIN_B) == [5, 6]
    # B 的大组管理员给 B1 重新任命（只能选 B1 的成员），A 树不受影响
    h.put(ADMIN_B, f'/api/admin/users/{U_B1}/group-admin', json={'is_group_admin': True}, expect=200)
    assert h.visible_ids(U_B1) == [GROUP_B1]
    assert h.user(ADMIN_A1) == {'role': 'user', 'group_id': GROUP_A1, 'is_group_admin': 1}
    assert h.user(U_A1)['is_group_admin'] == 0


def scenario_delete(h: IsolationHarness):
    """删除：范围外 404；非空拒绝且不留痕；删掉的只是它自己"""
    b_before = h.view(GROUP_B)
    before = h.state()
    for gid in (GROUP_A, GROUP_A1, GROUP_A1A, GROUP_B, GROUP_B1):
        h.delete(ADMIN_A2, f'{GROUPS}/{gid}', expect=404)
    h.delete(ROOT, f'{GROUPS}/{GROUP_A}', expect=400)     # 有子分组
    h.delete(ADMIN_A2, f'{GROUPS}/{GROUP_A2}', expect=400)  # 有成员
    assert h.state() == before

    # 新建一个空子组再删：状态回到原样
    h.post(ADMIN_A2, GROUPS, json={'name': 'A2 临时', 'parent_id': GROUP_A2}, expect=200)
    h.delete(ADMIN_A2, f'{GROUPS}/{h.find_group("A2 临时")}', expect=200)
    assert h.state() == before

    # 清空 A2 后由全局管理员删除：A 的其他分支与 B 树都不变
    a1_before = h.view(GROUP_A1)
    h.put(ROOT, f'/api/admin/users/{U_A2}/group', json={'group_id': None}, expect=200)
    h.put(ROOT, f'/api/admin/users/{ADMIN_A2}/group', json={'group_id': None}, expect=200)
    assert h.user(ADMIN_A2)['is_group_admin'] == 0
    h.delete(ROOT, f'{GROUPS}/{GROUP_A2}', expect=200)
    assert GROUP_A2 not in h.state()['groups']
    assert h.view(GROUP_A1) == a1_before and h.view(GROUP_B) == b_before
    assert h.visible_ids(ADMIN_A) == [1, 2, 3]
    h.delete(ROOT, f'{GROUPS}/{GROUP_A2}', expect=404)


def scenario_global_admin_other_tree(h: IsolationHarness):
    """全局管理员在 B 树和新建顶级分组上的操作，不会改动 A 树的任何分组与成员"""
    a_before = h.view(GROUP_A)
    h.post(ROOT, GROUPS, json={'name': 'B1 子组', 'parent_id': GROUP_B1}, expect=200)
    h.post(ROOT, GROUPS, json={'name': 'C 大组'}, expect=200)
    h.put(ROOT, f'{GROUPS}/{GROUP_B}', json={'name': 'B 大组改名', 'remark': '改备注'}, expect=200)
    h.put(ROOT, f'/api/admin/users/{U_UNGROUPED}/group', json={'group_id': GROUP_B1}, expect=200)
    h.put(ROOT, f'/api/admin/users/{PLAIN}/group', json={'group_id': h.find_group("C 大组")}, expect=200)
    h.delete(ROOT, f'{GROUPS}/{h.find_group("B1 子组")}', expect=200)
    assert h.view(GROUP_A) == a_before
    assert h.visible_ids(ADMIN_A) == [1, 2, 3, 4]
    assert h.visible_ids(ADMIN_A1) == [2, 3]
    assert h.visible_ids(ADMIN_A2) == [4]


def scenario_candidate_search_privacy(h: IsolationHarness):
    """添加成员的候选搜索：全局管理员可按备注搜；分组管理员搜不到未分组用户与范围外的人，备注也不参与搜索"""
    h.set_remark(PLAIN, '内部标记-VIP')
    h.set_remark(U_B1, '内部标记-B')
    h.set_remark(U_A1A, '内部标记-A1a')
    path = f'{GROUPS}/{GROUP_A1}/member-candidates'
    keyword = {'keyword': '内部标记', 'page_size': 100}
    # 全局管理员：备注参与搜索
    found = h.get(ROOT, path, params=keyword, expect=200).json()['data']['candidates']
    assert {candidate['user_id'] for candidate in found} == {PLAIN, U_B1, U_A1A}
    # 分组管理员：备注不参与搜索
    assert h.get(ADMIN_A1, path, params=keyword, expect=200).json()['data']['candidates'] == []
    # 未分组用户对分组管理员完全不可见：按昵称也搜不到（不能枚举全站未分组用户）
    ungrouped = h.get(ADMIN_A1, path, params={'keyword': f'用户{PLAIN}', 'page_size': 100}, expect=200)
    assert ungrouped.json()['data']['candidates'] == []
    # 范围内其他分组的成员：命中，账号脱敏、备注可见
    by_nickname = h.get(ADMIN_A1, path, params={'keyword': f'用户{U_A1A}', 'page_size': 100}, expect=200)
    candidates = by_nickname.json()['data']['candidates']
    assert {candidate['user_id'] for candidate in candidates} == {U_A1A}
    candidate = candidates[0]
    assert candidate['display_name'] == '内部标记-A1a'
    assert candidate['phone'] == f'139****{U_A1A:04d}'
    assert candidate['current_group_id'] == GROUP_A1A
    # 搜范围外的人（兄弟分组成员）：命中不了
    outsider = h.get(ADMIN_A1, path, params={'keyword': f'用户{U_A2}', 'page_size': 100}, expect=200)
    assert outsider.json()['data']['candidates'] == []


def scenario_scope_member_list(h: IsolationHarness):
    """「用户管理 → 成员」平铺列表：只含调用者范围内的成员，搜不到范围外的人，账号脱敏，备注不可搜"""
    all_users = {ROOT, ADMIN_A, ADMIN_A1, ADMIN_A2, ADMIN_B, ADMIN_B1, U_A1, U_A1A, U_A2, U_B1, U_A,
                 U_UNGROUPED, PLAIN}
    # 范围：本组 + 全部后代；全局管理员看全部（含未分组）
    assert h.scope_member_ids(ADMIN_A) == {ADMIN_A, U_A, ADMIN_A1, U_A1, U_A1A, ADMIN_A2, U_A2}
    assert h.scope_member_ids(ADMIN_A1) == {ADMIN_A1, U_A1, U_A1A}
    assert h.scope_member_ids(ADMIN_A2) == {ADMIN_A2, U_A2}
    assert h.scope_member_ids(ADMIN_B) == {ADMIN_B, ADMIN_B1, U_B1}
    assert h.scope_member_ids(ADMIN_B1) == {ADMIN_B1, U_B1}
    assert h.scope_member_ids(ROOT) == all_users
    # 普通成员、未分组用户、未登录：一律拒绝
    for user in (U_A1, PLAIN):
        h.get(user, SCOPE_MEMBERS, expect=403)
    h.get(None, SCOPE_MEMBERS, expect=401)

    # 分页：按 id 升序
    data = h.get(ADMIN_A, SCOPE_MEMBERS, params={'page': 1, 'page_size': 3}, expect=200).json()['data']
    assert data['total'] == 7 and [row['user_id'] for row in data['members']] == [11, 12, 13]
    data = h.get(ADMIN_A, SCOPE_MEMBERS, params={'page': 3, 'page_size': 3}, expect=200).json()['data']
    assert data['total'] == 7 and [row['user_id'] for row in data['members']] == [26]

    # 关键字：昵称 / 手机号都能命中范围内的人；范围外的人命中不了
    for keyword in (f'用户{U_A1A}', f'139{U_A1A:08d}'):
        assert h.scope_member_ids(ADMIN_A1, {'keyword': keyword}) == {U_A1A}
        assert h.scope_member_ids(ADMIN_A2, {'keyword': keyword}) == set()
        assert h.scope_member_ids(ADMIN_B, {'keyword': keyword}) == set()
    # 分组管理员搜不了管理员备注（口径同候选搜索）；全局管理员可以
    h.set_remark(U_A1, '内部标记-成员')
    assert h.scope_member_ids(ADMIN_A1, {'keyword': '内部标记-成员'}) == set()
    assert h.scope_member_ids(ROOT, {'keyword': '内部标记-成员'}) == {U_A1}

    # 按分组筛选：只剩该分组的直属成员（不含下级）；范围外的分组按不存在处理
    assert h.scope_member_ids(ADMIN_A, {'group_id': GROUP_A1}) == {ADMIN_A1, U_A1}
    assert h.scope_member_ids(ADMIN_A, {'group_id': GROUP_A}) == {ADMIN_A, U_A}
    h.get(ADMIN_A2, SCOPE_MEMBERS, params={'group_id': GROUP_A}, expect=404)
    h.get(ADMIN_A1, SCOPE_MEMBERS, params={'group_id': GROUP_A2}, expect=404)

    # 行内容：带所属分组名；能否任命取决于所在分组是不是管理范围的根
    rows = {row['user_id']: row for row in h.scope_members(ADMIN_A)}
    assert rows[U_A1]['group_id'] == GROUP_A1 and rows[U_A1]['group_name'] == 'A1'
    assert rows[ADMIN_A]['is_group_admin'] is True and rows[ADMIN_A]['can_manage_admins'] is False
    assert rows[U_A1]['is_group_admin'] is False and rows[U_A1]['can_manage_admins'] is True
    # 范围内成员的备注对该管理员可见（与分组成员弹窗口径一致），展示时备注优先
    assert rows[U_A1]['display_name'] == '内部标记-成员'
    # 脱敏：分组管理员看到的是掩码，全局管理员看到完整账号
    masked = h.scope_members(ADMIN_A1, {'keyword': f'用户{U_A1}'})[0]['phone']
    full = h.scope_members(ROOT, {'keyword': f'用户{U_A1}'})[0]['phone']
    assert masked == f'139****{U_A1:04d}' and full == f'139{U_A1:08d}'

    # 范围内的全局管理员：会被列出，但标记为全局管理员且不可任命
    h.put(ROOT, f'/api/admin/users/{ROOT}/group', json={'group_id': GROUP_A1}, expect=200)
    rows = {row['user_id']: row for row in h.scope_members(ADMIN_A1)}
    assert rows[ROOT]['is_global_admin'] is True and rows[ROOT]['can_manage_admins'] is False
    assert rows[ROOT]['is_group_admin'] is False

    # 成员归属变化后列表随之更新：移出后不再出现在原管理员的列表里
    h.put(ADMIN_A1, f'/api/admin/users/{U_A1A}/group', json={'group_id': None}, expect=200)
    assert h.scope_member_ids(ADMIN_A1) == {ADMIN_A1, U_A1, ROOT}


def scenario_power_transfer(h: IsolationHarness):
    """分配算力：把调用者自己账户里的算力分给管理范围内的成员，自己扣多少、对方加多少。

    范围外的人（上级分组的直属成员、兄弟分组、另一棵树、未分组）与不存在的用户一律 404；
    给自己分、数量不为正、请求号不合法、备注超长一律 400；余额不足 400 且不写任何数据；
    同一请求号重复提交 409 且不会重复到账。普通成员与未分组用户没有这个权限。
    """
    h.set_power(ADMIN_A1, 100)
    h.set_power(ADMIN_A, 50)
    h.set_power(U_A1, 7)
    before = h.state()
    total = sum(before['power'].values())

    # 权限：未登录 401；普通成员、未分组用户 403
    path, body = POWER_TRANSFER.format(uid=U_A1A), {'amount': 5, 'request_id': 'denied-01'}
    h.post(None, path, json=body, expect=401)
    for user in (U_A1, PLAIN):
        h.post(user, path, json=body, expect=403)

    # 参数校验：数量不为正、给自己分、请求号不合法、备注超长
    h.transfer(ADMIN_A1, U_A1A, 0, 'req-00001', expect=400)
    h.transfer(ADMIN_A1, U_A1A, -5, 'req-00002', expect=400)
    h.transfer(ADMIN_A1, ADMIN_A1, 5, 'req-00003', expect=400)
    h.transfer(ADMIN_A1, U_A1A, 5, 'bad id!', expect=400)
    h.transfer(ADMIN_A1, U_A1A, 5, 'req-00005', note='长' * 201, expect=400)

    # 范围外：上级分组的直属成员、兄弟分组的成员与管理员、另一棵树、未分组、不存在
    for target in (U_A, U_A2, ADMIN_A2, U_B1, ADMIN_B, U_UNGROUPED, PLAIN, 999):
        h.transfer(ADMIN_A1, target, 5, f'out-{target:06d}', expect=404)

    # 余额不足（A1 的管理员只有 100）：拒绝
    h.transfer(ADMIN_A1, U_A1A, 101, 'over-0001', expect=400)
    # 以上全部不留痕：余额、流水、分组与成员归属都是原样。唯一例外是余额不足时会给还没有
    # 算力记录的双方各补一行 0 余额（转账实现先建行加锁、再查余额），这不算改动，比对时去掉
    def effective(state: dict) -> dict:
        return {**state, 'power': {uid: balance for uid, balance in state['power'].items() if balance}}

    assert effective(h.state()) == effective(before)
    assert h.power_logs() == []

    # 正常：A1 的管理员分 30 给下级分组 A1a 的成员，带备注
    response = h.transfer(ADMIN_A1, U_A1A, 30, 'ok-000001', note='项目补贴', expect=200)
    assert response.json()['data'] == {
        'amount': 30, 'from_before': 100, 'from_after': 70, 'to_before': 0, 'to_after': 30,
    }
    assert h.power(ADMIN_A1) == 70 and h.power(U_A1A) == 30
    assert sum(h.raw_power().values()) == total, '分配不产生也不销毁算力'
    logs = h.power_logs()
    assert [(log['user_id'], log['behavior'], log['computing_power'], log['transaction_id']) for log in logs] == [
        (ADMIN_A1, 'deduct', 30, 'gat_ok-000001:out'),
        (U_A1A, 'increase', 30, 'gat_ok-000001:in'),
    ]
    assert (logs[0]['from'], logs[0]['to'], logs[1]['from'], logs[1]['to']) == (100, 70, 0, 30)
    # 流水备注：转出方写明分给了谁与原因，接收方写明来自哪位管理员；都不带手机号
    assert f'UID {U_A1A}' in logs[0]['note'] and '项目补贴' in logs[0]['note']
    assert f'UID {ADMIN_A1}' in logs[1]['note']
    assert all('139' not in (log['note'] or '') for log in logs)

    # 同一请求号重复提交：409，不重复到账、不重复写流水
    h.transfer(ADMIN_A1, U_A1A, 30, 'ok-000001', expect=409)
    assert h.power(ADMIN_A1) == 70 and h.power(U_A1A) == 30 and len(h.power_logs()) == 2

    # 上级管理员可以分给下级分组的成员（下级分不了上级分组的，上面 404 已覆盖）
    h.transfer(ADMIN_A, U_A1A, 10, 'ok-000002', expect=200)
    assert h.power(ADMIN_A) == 40 and h.power(U_A1A) == 40
    # 另一棵树的管理员对 A 树的人：404，自己的余额不动
    h.set_power(ADMIN_B, 80)
    h.transfer(ADMIN_B, U_A1A, 5, 'bb-000001', expect=404)
    assert h.power(ADMIN_B) == 80

    # 全局管理员也可以把自己的算力分出去，范围是全部用户（含未分组）
    h.set_power(ROOT, 1000)
    h.transfer(ROOT, PLAIN, 100, 'root-00001', expect=200)
    assert h.power(ROOT) == 900 and h.power(PLAIN) == 100

    # 成员列表带余额，并报告调用者自己的余额；没有算力记录的成员按 0 显示
    rows = {row['user_id']: row for row in h.scope_members(ADMIN_A1)}
    assert rows[ADMIN_A1]['computing_power'] == 70
    assert rows[U_A1A]['computing_power'] == 40
    assert rows[U_A1]['computing_power'] == 7
    assert h.my_power(ADMIN_A1) == 70
    assert h.my_power(ADMIN_A2) == 0
    assert {row['user_id']: row['computing_power'] for row in h.scope_members(ROOT)}[U_UNGROUPED] == 0


# ---------- 期望结果判定（独立实现，不复用被测代码） ----------
_UNSET = object()


class Oracle:
    """按 docs/admin_panels.md 第 9 章的规则独立算出每个请求应有的状态码。

    判定顺序与接口一致：先身份、再目标是否在范围内、再名称冲突、最后才是动作本身的约束。
    """

    def __init__(self, state: dict):
        self.groups = state['groups']
        self.users = state['users']
        self.power = state.get('power', {})

    def scope_root(self, actor: int) -> Optional[int]:
        user = self.users.get(actor)
        if user is None or user['role'] == 'admin':
            return None
        return user['group_id']

    def scope(self, actor: Optional[int]) -> Optional[Set[int]]:
        """None=没有分组管理权限；否则是可管理的分组 id 集合（全局管理员为全部分组）"""
        user = self.users.get(actor)
        if user is None:
            return None
        if user['role'] == 'admin':
            return set(self.groups)
        if user['is_group_admin'] and user['group_id'] is not None:
            return subtree_ids(self.groups, user['group_id']) & set(self.groups)
        return None

    def _name_taken(self, name: str, exclude: int) -> bool:
        return any(gid != exclude and group['name'] == name for gid, group in self.groups.items())

    def create(self, actor: int, name: str, parent: Optional[int]) -> int:
        scope = self.scope(actor)
        if scope is None:
            return 403
        if self.scope_root(actor) is None:
            if parent is not None and parent not in self.groups:
                return 404
        else:
            if parent is None:
                return 403
            if parent not in scope:
                return 404
        return 400 if any(group['name'] == name for group in self.groups.values()) else 200

    def rename(self, actor: int, gid: int, name: str) -> int:
        return self.update(actor, gid, name)

    def move(self, actor: int, gid: int, name: str, parent: Optional[int]) -> int:
        return self.update(actor, gid, name, parent)

    def update(self, actor: int, gid: int, name: str, parent=_UNSET) -> int:
        scope = self.scope(actor)
        if scope is None:
            return 403
        if gid not in scope:
            return 404
        if self._name_taken(name, gid):
            return 400
        if parent is _UNSET or parent == self.groups[gid]['parent_id']:
            return 200
        root = self.scope_root(actor)
        if root is not None:
            if gid == root:
                return 403
            current = self.groups[gid]['parent_id']
            if current is None or current not in scope:
                return 403
            if parent is None:
                return 403
        if parent is not None:
            if parent not in self.groups:
                return 404
            if root is not None and parent not in scope:
                return 404
            if parent == gid or parent in subtree_ids(self.groups, gid):
                return 400
        return 200

    def delete(self, actor: int, gid: int) -> int:
        scope = self.scope(actor)
        if scope is None:
            return 403
        if gid not in scope:
            return 404
        if any(group['parent_id'] == gid for group in self.groups.values()):
            return 400
        if any(user['group_id'] == gid for user in self.users.values()):
            return 400
        return 200

    def set_member(self, actor: int, uid: int, target: Optional[int]) -> int:
        scope = self.scope(actor)
        if scope is None:
            return 403
        user = self.users.get(uid)
        if user is None:
            return 404
        if target is not None and target not in scope:
            return 404
        root = self.scope_root(actor)
        if root is not None:
            if user['role'] == 'admin':
                return 403
            # 未分组用户与范围外的用户一律按「不存在」处理
            if user['group_id'] is None or user['group_id'] not in scope:
                return 404
        return 200

    def set_admin(self, actor: int, uid: int, flag: bool) -> int:
        scope = self.scope(actor)
        if scope is None:
            return 403
        user = self.users.get(uid)
        if user is None:
            return 404
        root = self.scope_root(actor)
        if root is not None:
            if user['role'] == 'admin':
                return 403
            # 范围校验排在「未分组不能设为管理员」之前：未分组与范围外一律 404，
            # 否则 400/403 的差异就是未分组用户的探测通道
            if user['group_id'] is None or user['group_id'] not in scope:
                return 404
            if user['group_id'] == root:
                return 403
        if flag and user['group_id'] is None:
            return 400
        return 200

    def members(self, actor: int, gid: int, include_descendants: bool = True) -> Tuple[int, Optional[Set[int]]]:
        scope = self.scope(actor)
        if scope is None:
            return 403, None
        if gid not in scope:
            return 404, None
        in_view = subtree_ids(self.groups, gid) if include_descendants else {gid}
        return 200, {uid for uid, user in self.users.items() if user['group_id'] in in_view}

    def candidates(self, actor: int, gid: int) -> Tuple[int, Optional[Set[int]]]:
        scope = self.scope(actor)
        if scope is None:
            return 403, None
        if gid not in scope:
            return 404, None
        if self.scope_root(actor) is None:
            return 200, {uid for uid, user in self.users.items() if user['group_id'] != gid}
        # 分组管理员只看范围内其他分组的成员：未分组用户不可见（防枚举全站未分组用户）
        return 200, {
            uid for uid, user in self.users.items()
            if user['role'] != 'admin'
            and user['group_id'] is not None
            and user['group_id'] in scope and user['group_id'] != gid
        }

    def transfer(self, actor: int, uid: int, amount: int) -> int:
        """把自己账户里的算力分给成员：先身份，再参数，再目标是否在范围内，最后余额"""
        scope = self.scope(actor)
        if scope is None:
            return 403
        if amount <= 0 or uid == actor:
            return 400
        user = self.users.get(uid)
        root = self.scope_root(actor)
        # 全局管理员的范围是全部用户（含未分组）；分组管理员只能分给自己子树里的人
        if user is None or (root is not None and (user['group_id'] is None or user['group_id'] not in scope)):
            return 404
        if self.power.get(actor, 0) < amount:
            return 400
        return 200


# ---------- 整体一致性：接口返回必须与底层原始状态吻合 ----------
def check_invariants(h: IsolationHarness):
    state = h.state()
    groups, users = state['groups'], state['users']
    oracle = Oracle(state)
    # 结构：每个分组的父链都能走到顶（无环、无悬空）；管理员一定有归属
    for gid in groups:
        relative_depth(groups, gid, None)
    for uid, user in users.items():
        assert not user['is_group_admin'] or user['group_id'] in groups, f'用户 {uid} 是无归属的分组管理员'

    for uid in users:
        scope = oracle.scope(uid)
        if scope is None:
            h.get(uid, GROUPS, expect=403)
            continue
        # 成员列表报告的「我的余额」与底层一致
        assert h.my_power(uid) == state['power'].get(uid, 0)
        rows = h.get(uid, GROUPS, expect=200).json()['data']
        assert [row['id'] for row in rows] == [gid for gid in _preorder(groups, oracle.scope_root(uid))]
        assert len({row['id'] for row in rows}) == len(rows), '列表出现重复分组'
        for row in rows:
            gid = row['id']
            sub = subtree_ids(groups, gid)
            assert row['parent_id'] == groups[gid]['parent_id']
            assert row['depth'] == relative_depth(groups, gid, oracle.scope_root(uid))
            assert row['has_children'] == any(group['parent_id'] == gid for group in groups.values())
            assert row['member_count'] == sum(1 for user in users.values() if user['group_id'] == gid)
            assert row['total_member_count'] == sum(1 for user in users.values() if user['group_id'] in sub)
            assert {admin['user_id'] for admin in row['group_admins']} == {
                admin_id for admin_id, user in users.items()
                if user['is_group_admin'] and user['group_id'] == gid
            }
            root = oracle.scope_root(uid)
            assert row['can_manage_admins'] == (root is None or gid != root)
        # 成员视图（含下级）与原始归属一致
        for gid in rows[:3]:
            expected = oracle.members(uid, gid['id'])[1]
            assert h.member_ids(uid, gid['id'], include_descendants=True) == expected
            assert h.candidate_ids(uid, gid['id']) == oracle.candidates(uid, gid['id'])[1]

    # 算力：余额不为负；每笔分配的转出 / 转入流水成对出现、金额一致，且流水号不重复
    assert all(balance >= 0 for balance in state['power'].values()), '余额出现负数'
    logs = state['power_logs']
    by_key = {(log['transaction_id'], log['behavior']): log for log in logs}
    assert len(by_key) == len(logs), '流水号重复'
    outs = [log for log in logs if log['behavior'] == 'deduct']
    ins = [log for log in logs if log['behavior'] == 'increase']
    assert len(outs) == len(ins), '转出与转入流水不成对'
    for log in outs:
        base = log['transaction_id'][:-len(':out')]
        counterpart = by_key.get((base + ':in', 'increase'))
        assert counterpart is not None and counterpart['computing_power'] == log['computing_power']
        assert counterpart['user_id'] != log['user_id']


def _preorder(groups: Dict[int, Dict[str, Any]], scope_root: Optional[int]) -> List[int]:
    children: Dict[Optional[int], List[int]] = {}
    for gid in sorted(groups):
        children.setdefault(groups[gid]['parent_id'], []).append(gid)
    starts = [scope_root] if scope_root in groups else (
        [] if scope_root is not None else children.get(None, [])
    )
    result, stack = [], list(reversed(starts))
    while stack:
        gid = stack.pop()
        result.append(gid)
        stack.extend(reversed(children.get(gid, ())))
    return result


def run_randomized(h: IsolationHarness, *, seed: int = 20261220, iterations: int = 300, check_every: int = 10):
    """多个角色混合发起随机操作，逐步对照 Oracle，并反复核对整体一致性。

    角色偏向全局管理员与各级分组管理员，目标七成落在该角色的管理范围内、三成随机
    （含不存在的 id、范围外的分组与用户）：既让分组结构和管理员范围充分演变，
    又保证每一步都夹着大量越权请求。
    """
    rng = random.Random(seed)
    stats: Dict[str, int] = {}
    # 给每个角色一笔初始算力：分配操作要既能成功（小额）、也会因余额不足被拒（大额）
    for uid in h.state()['users']:
        h.set_power(uid, 200)
    for step in range(1, iterations + 1):
        state = h.state()
        oracle = Oracle(state)
        # 权重：全局 5、各分组管理员 3、普通成员 1（后者恒 403，保留少量）
        actor = rng.choices(ACTORS, weights=[5, 3, 3, 3, 3, 3, 1, 1, 1])[0]
        scope = oracle.scope(actor) or set()
        gids = list(state['groups']) + [999]
        uids = list(state['users']) + [999]
        reachable_users = sorted(
            uid for uid, user in state['users'].items()
            if user['group_id'] is None or user['group_id'] in scope
        )

        def pick_gid():
            if scope and rng.random() < 0.7:
                return rng.choice(sorted(scope))
            return rng.choice(gids)

        def pick_uid():
            if reachable_users and rng.random() < 0.7:
                return rng.choice(reachable_users)
            return rng.choice(uids)

        kind = rng.choice(('create', 'rename', 'move', 'delete', 'set_member',
                           'set_admin', 'members', 'candidates', 'transfer'))
        # 名称：大多数是新名字（让分组结构能不断生长、挪动、被删），少量故意用已有名称制造重名
        if rng.random() < 0.15 and state['groups']:
            name = rng.choice([group['name'] for group in state['groups'].values()])
        else:
            name = f'组-{step}-{rng.randrange(1000)}'
        if kind == 'create':
            parent = pick_gid() if rng.random() < 0.8 else rng.choice(gids + [None])
            expected = oracle.create(actor, name, parent)
            actual = h.post(actor, GROUPS, json={'name': name, 'parent_id': parent}).status_code
        elif kind in ('rename', 'move'):
            gid = pick_gid()
            parent = pick_gid() if rng.random() < 0.8 else rng.choice(gids + [None])
            body = {'name': name}
            if kind == 'move':
                body['parent_id'] = parent
            expected = oracle.update(actor, gid, name, parent if kind == 'move' else _UNSET)
            actual = h.put(actor, f'{GROUPS}/{gid}', json=body).status_code
        elif kind == 'delete':
            gid = pick_gid()
            expected, actual = oracle.delete(actor, gid), h.delete(actor, f'{GROUPS}/{gid}').status_code
        elif kind == 'set_member':
            uid, target = pick_uid(), pick_gid()
            expected = oracle.set_member(actor, uid, target)
            actual = h.put(actor, f'/api/admin/users/{uid}/group', json={'group_id': target}).status_code
        elif kind == 'set_admin':
            uid, flag = pick_uid(), rng.choice((True, False))
            expected = oracle.set_admin(actor, uid, flag)
            actual = h.put(actor, f'/api/admin/users/{uid}/group-admin',
                           json={'is_group_admin': flag}).status_code
        elif kind == 'transfer':
            # 金额：小额能成功，500 会让余额不足；目标偶尔是自己（恒 400）
            uid, amount = pick_uid(), rng.choice((1, 5, 20, 60, 500))
            expected = oracle.transfer(actor, uid, amount)
            actual = h.transfer(actor, uid, amount, f'rnd-{step:06d}').status_code
        elif kind == 'members':
            gid = pick_gid()
            expected, expected_ids = oracle.members(actor, gid)
            response = h.get(actor, f'{GROUPS}/{gid}/members', params={'include_descendants': 'true', 'page_size': 100})
            actual = response.status_code
            if actual == 200:
                assert {m['user_id'] for m in response.json()['data']['members']} == expected_ids
        else:
            gid = pick_gid()
            expected, expected_ids = oracle.candidates(actor, gid)
            response = h.get(actor, f'{GROUPS}/{gid}/member-candidates', params={'page_size': 100})
            actual = response.status_code
            if actual == 200:
                assert {c['user_id'] for c in response.json()['data']['candidates']} == expected_ids
        assert actual == expected, (
            f'第 {step} 步 {kind} by user={actor}: 期望 {expected}，实际 {actual} '
            f'{getattr(response, "text", "")[:200] if kind in ("members", "candidates") else ""}'
        )
        stats[f'{kind}:{expected}'] = stats.get(f'{kind}:{expected}', 0) + 1
        if step % check_every == 0:
            check_invariants(h)
    check_invariants(h)
    return stats


SCENARIOS = {
    'visibility': scenario_visibility,
    'edit_only_within_own_scope': scenario_edit_only_within_own_scope,
    'create_lands_only_in_own_tree': scenario_create_lands_only_in_own_tree,
    'move_group': scenario_move_group,
    'membership': scenario_membership,
    'admin_appointment': scenario_admin_appointment,
    'admin_bound_to_membership': scenario_admin_bound_to_membership,
    'delete': scenario_delete,
    'global_admin_other_tree': scenario_global_admin_other_tree,
    'candidate_search_privacy': scenario_candidate_search_privacy,
    'scope_member_list': scenario_scope_member_list,
    'power_transfer': scenario_power_transfer,
}
