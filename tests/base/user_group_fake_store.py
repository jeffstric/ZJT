# -*- coding: utf-8 -*-
"""用户分组隔离测试用的内存「数据库」。

把 api/admin.py 分组接口依赖的模型方法，按 model/user_group.py、model/users.py、
model/user_tokens.py、model/computing_power.py 的 SQL 语义在内存里实现一遍，让同一组
多角色隔离场景既能在不连库的单测里跑（tests/api/test_admin_user_group_isolation.py），
也能原样跑在真实 MySQL 上（tests/api/test_admin_user_group_realdb.py）。

它只是 SQL 语义的镜像，不能证明 SQL 本身正确——SQL 文本与参数由
tests/model/test_user_group_model.py 断言，用户间划转的 SQL 由
tests/model/test_computing_power_transfer.py 断言。改了模型层的语义，这里要同步。
"""
from datetime import datetime
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence

import pymysql

from model.computing_power import TRANSFER_ALREADY_PROCESSED_MESSAGE
from model.user_group import (
    GROUP_DELETE_DELETED,
    GROUP_DELETE_HAS_CHILDREN,
    GROUP_DELETE_HAS_MEMBERS,
    GROUP_DELETE_NOT_FOUND,
    GROUP_REPARENT_CYCLE,
    GROUP_REPARENT_MOVED,
    GROUP_REPARENT_NOT_FOUND,
)


def _contains(haystack: Optional[str], needle: str) -> bool:
    """对应 SQL 的 LIKE '%kw%'（MySQL 默认排序规则不区分大小写；NULL 不命中）"""
    return bool(haystack) and needle.casefold() in haystack.casefold()


class UserGroupFakeStore:
    """只存 user_group / users / user_tokens 三张表里本功能用到的列。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.groups: Dict[int, Dict[str, Any]] = {}
        self.users: Dict[int, Dict[str, Any]] = {}
        self.tokens: Dict[str, Dict[str, Any]] = {}
        # computing_power：只有拿到过算力的用户才有记录（与真实表一致，没记录按 0 处理）
        self.power: Dict[int, int] = {}
        # computing_power_log：分配算力写的流水
        self.power_logs: List[Dict[str, Any]] = []
        self._next_group_id = 1
        self._next_user_id = 1

    # ---------- 造数据（测试夹具用，不属于模型接口） ----------
    def clear_all(self):
        self.groups.clear()
        self.users.clear()
        self.tokens.clear()
        self.power.clear()
        self.power_logs.clear()

    def add_group(self, gid: int, name: str, parent_id: Optional[int] = None, remark: Optional[str] = None):
        self.groups[gid] = {
            'id': gid, 'name': name, 'remark': remark, 'parent_id': parent_id,
            'create_at': datetime(2026, 1, 1), 'update_at': datetime(2026, 1, 1),
        }
        self._next_group_id = max(self._next_group_id, gid + 1)
        return gid

    def add_user(
        self,
        user_id: int,
        role: str = 'user',
        group_id: Optional[int] = None,
        is_group_admin: bool = False,
        nickname: Optional[str] = None,
        remark: Optional[str] = None,
    ):
        uid = user_id
        self.users[uid] = {
            'id': uid, 'role': role, 'group_id': group_id,
            'is_group_admin': 1 if is_group_admin else 0,
            'nickname': nickname if nickname is not None else f'用户{uid}',
            'remark': remark,
            'phone': f'139{uid:08d}', 'email': None, 'status': 1,
            'created_at': datetime(2026, 1, 1),
        }
        self._next_user_id = max(self._next_user_id, uid + 1)
        return uid

    def add_token(self, token: str, user_id: int, valid: bool = True):
        self.tokens[token] = {'user_id': user_id, 'valid': valid}

    def set_power(self, user_id: int, amount: int):
        """直接设置某人的算力余额（测试夹具用，不经过接口）"""
        self.power[user_id] = amount

    # ---------- 内部工具 ----------
    @staticmethod
    def _group_record(group: Dict[str, Any]) -> SimpleNamespace:
        return SimpleNamespace(**{key: group[key] for key in
                                  ('id', 'name', 'remark', 'parent_id', 'create_at', 'update_at')})

    @staticmethod
    def _paginate(rows: List[Dict[str, Any]], page: int, page_size: int) -> Dict[str, Any]:
        page, page_size = max(page, 1), max(page_size, 1)
        return {
            'total': len(rows), 'page': page, 'page_size': page_size,
            'data': rows[(page - 1) * page_size: page * page_size],
        }


class FakeGroupModel:
    """对应 UserGroupModel；方法名与签名保持一致。"""

    def __init__(self, store: UserGroupFakeStore):
        self._store = store

    def create(self, name: str, remark: Optional[str] = None, parent_id: Optional[int] = None) -> int:
        if any(group['name'] == name for group in self._store.groups.values()):
            raise pymysql.IntegrityError(1062, f"Duplicate entry '{name}' for key 'uk_name'")
        gid = self._store._next_group_id
        self._store._next_group_id += 1
        now = datetime.now()
        self._store.groups[gid] = {
            'id': gid, 'name': name, 'remark': remark, 'parent_id': parent_id,
            'create_at': now, 'update_at': now,
        }
        return gid

    def get_by_id(self, group_id: int) -> Optional[SimpleNamespace]:
        group = self._store.groups.get(group_id)
        return self._store._group_record(group) if group else None

    def get_by_name(self, name: str) -> Optional[SimpleNamespace]:
        for group in self._store.groups.values():
            if group['name'] == name:
                return self._store._group_record(group)
        return None

    def list_group_admins(self) -> List[Dict[str, Any]]:
        result = []
        for user in sorted(self._store.users.values(), key=lambda row: row['id']):
            if user['is_group_admin'] and user['group_id'] is not None:
                remark = (user.get('remark') or '').strip()
                result.append({
                    'user_id': user['id'],
                    'group_id': user['group_id'],
                    'display_name': remark or user.get('nickname') or f"用户{user['id']}",
                })
        return result

    def list_all(self) -> List[Dict[str, Any]]:
        admins_by_group: Dict[Any, List[Dict[str, Any]]] = {}
        for admin in self.list_group_admins():
            admins_by_group.setdefault(admin['group_id'], []).append(
                {'user_id': admin['user_id'], 'display_name': admin['display_name']}
            )
        rows = []
        ordered = sorted(self._store.groups.values(), key=lambda group: (group['create_at'], group['id']))
        for group in ordered:
            rows.append({
                **group,
                'member_count': sum(1 for user in self._store.users.values()
                                    if user['group_id'] == group['id']),
                'group_admins': admins_by_group.get(group['id'], []),
            })
        return rows

    def update(self, group_id: int, name: Optional[str] = None, remark: Optional[str] = None) -> int:
        group = self._store.groups.get(group_id)
        if group is None:
            return 0
        if name is not None:
            group['name'] = name
        if remark is not None:
            group['remark'] = remark
        group['update_at'] = datetime.now()
        return 1

    def reparent(self, group_id: int, new_parent_id: Optional[int]) -> str:
        groups = self._store.groups
        if group_id not in groups:
            return GROUP_REPARENT_NOT_FOUND
        if new_parent_id is not None and new_parent_id not in groups:
            return GROUP_REPARENT_NOT_FOUND
        visited = {group_id}
        current = new_parent_id
        while current is not None and current not in visited:
            visited.add(current)
            current = groups[current]['parent_id']
        if current == group_id:
            return GROUP_REPARENT_CYCLE
        groups[group_id]['parent_id'] = new_parent_id
        groups[group_id]['update_at'] = datetime.now()
        return GROUP_REPARENT_MOVED

    def delete(self, group_id: int) -> str:
        groups = self._store.groups
        if group_id not in groups:
            return GROUP_DELETE_NOT_FOUND
        if any(group['parent_id'] == group_id for group in groups.values()):
            return GROUP_DELETE_HAS_CHILDREN
        if any(user['group_id'] == group_id for user in self._store.users.values()):
            return GROUP_DELETE_HAS_MEMBERS
        del groups[group_id]
        return GROUP_DELETE_DELETED

    @staticmethod
    def _user_row(user: Dict[str, Any]) -> Dict[str, Any]:
        """对应 SQL 的 `u.id AS user_id`：行里用 user_id 而不是 id"""
        row = dict(user)
        row['user_id'] = row.pop('id')
        return row

    def list_members(self, group_ids: Sequence[int], page: int = 1, page_size: int = 20) -> Dict[str, Any]:
        ids = [int(gid) for gid in group_ids if gid is not None]
        if not ids:
            return {'total': 0, 'page': page, 'page_size': page_size, 'data': []}
        rows = [self._user_row(user) for user in sorted(self._store.users.values(), key=lambda row: row['id'])
                if user['group_id'] in ids]
        return self._store._paginate(rows, page, page_size)

    def list_member_candidates(
        self,
        exclude_group_id: int,
        allowed_group_ids: Optional[Sequence[int]],
        keyword: Optional[str] = None,
        search_remark: bool = True,
        exclude_global_admins: bool = False,
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        allowed = None if allowed_group_ids is None else {int(gid) for gid in allowed_group_ids} - {exclude_group_id}
        if allowed_group_ids is not None and not allowed:
            # 范围内除目标分组外没有别的分组：对应 SQL 的提前返回，不查库
            return {'total': 0, 'page': page, 'page_size': page_size, 'data': []}
        rows = []
        for user in sorted(self._store.users.values(), key=lambda row: row['id']):
            if exclude_global_admins and user['role'] == 'admin':
                continue
            if allowed is None:
                if user['group_id'] is not None and user['group_id'] == exclude_group_id:
                    continue
            elif user['group_id'] is None or user['group_id'] not in allowed:
                # 分组管理员只看范围内其他分组的成员：未分组用户不可见（防枚举）
                continue
            if keyword:
                fields = [user.get('phone'), user.get('email'), user.get('nickname')]
                if search_remark:
                    fields.append(user.get('remark'))
                if not any(_contains(value, keyword) for value in fields):
                    continue
            rows.append(self._user_row(user))
        return self._store._paginate(rows, page, page_size)

    def search_members(
        self,
        group_ids: Optional[Sequence[int]],
        keyword: Optional[str] = None,
        search_remark: bool = True,
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        """对应 SQL 的 LEFT JOIN user_group：行里多一个 group_name；范围用 IN，None 表示不限"""
        allowed = None if group_ids is None else [int(gid) for gid in group_ids if gid is not None]
        if group_ids is not None and not allowed:
            return {'total': 0, 'page': page, 'page_size': page_size, 'data': []}
        rows = []
        for user in sorted(self._store.users.values(), key=lambda row: row['id']):
            if allowed is not None and user['group_id'] not in allowed:
                continue
            if keyword:
                fields = [user.get('phone'), user.get('email'), user.get('nickname')]
                if search_remark:
                    fields.append(user.get('remark'))
                if not any(_contains(value, keyword) for value in fields):
                    continue
            group = self._store.groups.get(user['group_id'])
            rows.append({
                **self._user_row(user),
                'group_name': group['name'] if group else None,
                # 对应 LEFT JOIN computing_power：没有算力记录为 NULL，接口层按 0 处理
                'computing_power': self._store.power.get(user['id']),
            })
        return self._store._paginate(rows, page, page_size)


class FakeUsersModel:
    """对应 UsersModel 里分组接口用到的三个方法。"""

    def __init__(self, store: UserGroupFakeStore):
        self._store = store

    def get_by_id(self, user_id: int) -> Optional[SimpleNamespace]:
        user = self._store.users.get(user_id)
        if user is None:
            return None
        return SimpleNamespace(
            id=user['id'], role=user['role'], group_id=user['group_id'],
            is_group_admin=bool(user['is_group_admin']),
            nickname=user['nickname'], remark=user['remark'],
        )

    def set_group_membership(self, user_id: int, group_id: Optional[int]) -> int:
        user = self._store.users.get(user_id)
        if user is None:
            return 0
        # 同一条 UPDATE：归属变了才清零分组管理员标记（NULL 安全比较）
        if user['group_id'] != group_id:
            user['is_group_admin'] = 0
        user['group_id'] = group_id
        return 1

    def set_group_admin_flag(self, user_id: int, is_group_admin: bool) -> int:
        user = self._store.users.get(user_id)
        if user is None or user['group_id'] is None:
            return 0
        user['is_group_admin'] = 1 if is_group_admin else 0
        return 1


class FakeTokensModel:
    """对应 UserTokensModel.get_user_id_by_token。"""

    def __init__(self, store: UserGroupFakeStore):
        self._store = store

    def get_user_id_by_token(self, token: str) -> Optional[int]:
        record = self._store.tokens.get(token)
        if record is None or not record['valid']:
            return None
        user = self._store.users.get(record['user_id'])
        return user['id'] if user else None


class FakePowerModel:
    """对应 ComputingPowerModel 里分配算力用到的两个方法（语义镜像 model/computing_power.py）。

    transfer_between_users 的返回结构必须与真实实现一致：success / message /
    already_processed / data，接口层据此映射成 400 / 409 / 200。
    """

    def __init__(self, store: UserGroupFakeStore):
        self._store = store

    def get_by_user_id(self, user_id: int) -> Optional[SimpleNamespace]:
        """没有算力记录返回 None（与真实模型一致）"""
        if user_id not in self._store.power:
            return None
        return SimpleNamespace(user_id=user_id, computing_power=self._store.power[user_id])

    def transfer_between_users(
        self,
        from_user_id: int,
        to_user_id: int,
        amount: int,
        transaction_id: str,
        message: Optional[str] = None,
        from_note: Optional[str] = None,
        to_note: Optional[str] = None,
    ) -> Dict[str, Any]:
        store = self._store
        if amount <= 0:
            return {"success": False, "message": "算力值必须大于0", "already_processed": False}
        if from_user_id == to_user_id:
            return {"success": False, "message": "转出方与接收方不能相同", "already_processed": False}

        out_txn = f"{transaction_id}:out"
        in_txn = f"{transaction_id}:in"
        already_processed = {
            "success": False,
            "message": TRANSFER_ALREADY_PROCESSED_MESSAGE,
            "already_processed": True,
        }
        # 幂等预检：转出方流水已存在 → 已处理
        if any(log['transaction_id'] == out_txn for log in store.power_logs):
            return already_processed

        # 双方都保证有算力行（真实实现是 INSERT ... ON DUPLICATE KEY UPDATE）
        store.power.setdefault(from_user_id, 0)
        store.power.setdefault(to_user_id, 0)
        from_before = store.power[from_user_id]
        to_before = store.power[to_user_id]
        if from_before < amount:
            # 余额不足：不扣不减（上面新建的 0 余额行会留下，与真实实现一致）
            return {
                "success": False,
                "message": "算力不足，无法转移",
                "already_processed": False,
                "data": {
                    "amount": amount,
                    "from_before": from_before, "from_after": from_before,
                    "to_before": to_before, "to_after": to_before,
                },
            }

        from_after = from_before - amount
        to_after = to_before + amount
        store.power[from_user_id] = from_after
        store.power[to_user_id] = to_after
        store.power_logs.extend([
            {'user_id': from_user_id, 'behavior': 'deduct', 'computing_power': amount,
             'from': from_before, 'to': from_after, 'message': message, 'note': from_note,
             'transaction_id': out_txn},
            {'user_id': to_user_id, 'behavior': 'increase', 'computing_power': amount,
             'from': to_before, 'to': to_after, 'message': message, 'note': to_note,
             'transaction_id': in_txn},
        ])
        return {
            "success": True,
            "message": "算力转移成功",
            "already_processed": False,
            "data": {
                "amount": amount,
                "from_before": from_before, "from_after": from_after,
                "to_before": to_before, "to_after": to_after,
            },
        }
