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
    """成员归属：只能吸收未分组用户、只能在范围内挪动；范围外的人挪不动，也不会被改到"""
    b_before, a2_before = h.view(GROUP_B), h.view(GROUP_A2)
    # 候选：未分组 + 本范围内其他分组的成员；叶子分组的管理员只能看到未分组的
    assert h.candidate_ids(ADMIN_A1, GROUP_A1) == {U_A1A, U_UNGROUPED, PLAIN}
    assert h.candidate_ids(ADMIN_A2, GROUP_A2) == {U_UNGROUPED, PLAIN}
    assert h.candidate_ids(ADMIN_B1, GROUP_B1) == {U_UNGROUPED, PLAIN}
    assert h.candidate_ids(ADMIN_A, GROUP_A) == {
        U_UNGROUPED, PLAIN, ADMIN_A1, U_A1, U_A1A, ADMIN_A2, U_A2,
    }
    everyone = set(h.state()['users'])
    assert h.candidate_ids(ROOT, GROUP_A1) == everyone - {ADMIN_A1, U_A1}

    before = h.state()
    # 树外的人（兄弟分组、另一棵树、上级分组的直属成员）：404，归属不变
    for target_user in (U_A2, U_B1, U_A, ADMIN_B, 999):
        h.put(ADMIN_A1, f'/api/admin/users/{target_user}/group', json={'group_id': GROUP_A1A}, expect=404)
    # 自己的人也不能挪到范围外（兄弟、另一棵树、不存在的分组）
    for target_group in (GROUP_A2, GROUP_B1, 999):
        h.put(ADMIN_A1, f'/api/admin/users/{U_A1}/group', json={'group_id': target_group}, expect=404)
    # 全局管理员的归属不归分组管理员管
    h.put(ADMIN_A1, f'/api/admin/users/{ROOT}/group', json={'group_id': GROUP_A1A}, expect=403)
    assert h.state() == before

    # 吸收未分组用户
    h.put(ADMIN_A1, f'/api/admin/users/{U_UNGROUPED}/group', json={'group_id': GROUP_A1A}, expect=200)
    assert h.user(U_UNGROUPED)['group_id'] == GROUP_A1A
    # 范围内挪动：A1a → A1
    h.put(ADMIN_A1, f'/api/admin/users/{U_UNGROUPED}/group', json={'group_id': GROUP_A1}, expect=200)
    assert h.user(U_UNGROUPED)['group_id'] == GROUP_A1
    # 移出到未分组
    h.put(ADMIN_A1, f'/api/admin/users/{U_A1}/group', json={'group_id': None}, expect=200)
    assert h.user(U_A1)['group_id'] is None
    assert h.member_ids(ADMIN_A1, GROUP_A1, include_descendants=True) == {ADMIN_A1, U_UNGROUPED, U_A1A}
    # 别的分组、别的树一个都没变
    assert h.view(GROUP_B) == b_before and h.view(GROUP_A2) == a2_before
    assert h.user(U_A)['group_id'] == GROUP_A
    # 候选随之更新，仍然不含范围外的人
    assert h.candidate_ids(ADMIN_A1, GROUP_A1) == {U_A1, U_A1A, PLAIN}


def scenario_admin_appointment(h: IsolationHarness):
    """任命管理员：只能任命/移除严格下级分组的；任何越权尝试都不改变任何人的身份"""
    b_before = h.view(GROUP_B)
    before = h.state()
    appoint = f'/api/admin/users/{{uid}}/group-admin'
    # 本组（含自己）
    h.put(ADMIN_A1, appoint.format(uid=U_A1), json={'is_group_admin': True}, expect=403)
    h.put(ADMIN_A1, appoint.format(uid=ADMIN_A1), json={'is_group_admin': False}, expect=403)
    # 兄弟分组、另一棵树、上级分组的管理员
    for target in (ADMIN_A2, ADMIN_B, ADMIN_B1, ADMIN_A):
        h.put(ADMIN_A1, appoint.format(uid=target), json={'is_group_admin': False}, expect=403)
    # 范围外的人不能被任命
    for target in (U_A, U_A2, U_B1):
        h.put(ADMIN_A1, appoint.format(uid=target), json={'is_group_admin': True}, expect=403)
    # 未分组的人 / 全局管理员
    h.put(ADMIN_A1, appoint.format(uid=U_UNGROUPED), json={'is_group_admin': True}, expect=400)
    h.put(ADMIN_A1, appoint.format(uid=ROOT), json={'is_group_admin': True}, expect=400)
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
    # 新管理员同样管不到上级、兄弟和别的管理员
    h.put(U_A1A, appoint.format(uid=ADMIN_A1), json={'is_group_admin': False}, expect=403)
    h.put(U_A1A, appoint.format(uid=ADMIN_A2), json={'is_group_admin': False}, expect=403)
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
    """添加成员的候选搜索：全局管理员可按备注搜；分组管理员搜不到未分组用户的备注，也搜不到范围外的人"""
    h.set_remark(PLAIN, '内部标记-VIP')
    h.set_remark(U_B1, '内部标记-B')
    path = f'{GROUPS}/{GROUP_A1}/member-candidates'
    keyword = {'keyword': '内部标记', 'page_size': 100}
    # 全局管理员：备注参与搜索
    found = h.get(ROOT, path, params=keyword, expect=200).json()['data']['candidates']
    assert {candidate['user_id'] for candidate in found} == {PLAIN, U_B1}
    # 分组管理员：备注不参与搜索（未分组用户的备注对它不可见），只能靠昵称/账号命中
    assert h.get(ADMIN_A1, path, params=keyword, expect=200).json()['data']['candidates'] == []
    by_nickname = h.get(ADMIN_A1, path, params={'keyword': f'用户{PLAIN}', 'page_size': 100}, expect=200)
    candidates = by_nickname.json()['data']['candidates']
    assert {candidate['user_id'] for candidate in candidates} == {PLAIN}
    # 命中未分组用户时只给昵称与脱敏账号，不给备注
    candidate = candidates[0]
    assert candidate['display_name'] == f'用户{PLAIN}'
    assert candidate['phone'] == f'139****{PLAIN:04d}'
    # 搜范围外的人（兄弟分组成员）：命中不了
    outsider = h.get(ADMIN_A1, path, params={'keyword': f'用户{U_A2}', 'page_size': 100}, expect=200)
    assert outsider.json()['data']['candidates'] == []


# ---------- 期望结果判定（独立实现，不复用被测代码） ----------
_UNSET = object()


class Oracle:
    """按 docs/admin_panels.md 第 9 章的规则独立算出每个请求应有的状态码。

    判定顺序与接口一致：先身份、再目标是否在范围内、再名称冲突、最后才是动作本身的约束。
    """

    def __init__(self, state: dict):
        self.groups = state['groups']
        self.users = state['users']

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
            if user['group_id'] is not None and user['group_id'] not in scope:
                return 404
        return 200

    def set_admin(self, actor: int, uid: int, flag: bool) -> int:
        scope = self.scope(actor)
        if scope is None:
            return 403
        user = self.users.get(uid)
        if user is None:
            return 404
        if flag and user['group_id'] is None:
            return 400
        root = self.scope_root(actor)
        if root is not None:
            if user['role'] == 'admin':
                return 403
            if user['group_id'] is None or user['group_id'] == root or user['group_id'] not in scope:
                return 403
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
        return 200, {
            uid for uid, user in self.users.items()
            if user['role'] != 'admin'
            and (user['group_id'] is None or (user['group_id'] in scope and user['group_id'] != gid))
        }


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
                           'set_admin', 'members', 'candidates'))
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
}
