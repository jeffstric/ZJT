# -*- coding: utf-8 -*-
"""User Group Model - 用户分组表（支持无限层级嵌套）。

管理员在后台创建分组并把用户归入分组（单组制：users.group_id 一个用户
最多属于一个组，NULL=未分组）。分组通过 parent_id 无限层级嵌套；分组
管理员（users.is_group_admin）管理所在分组及其全部后代分组的结构与成员。
分组层级不改变用户登录与全局角色（users.role）。

删除规则：分组仍有子分组或成员时拒绝删除（delete 返回 GROUP_DELETE_HAS_CHILDREN /
GROUP_DELETE_HAS_MEMBERS），需先移走子分组与成员，避免误删和成员突然失去分组。
"""
import logging
from typing import Any, Dict, List, Optional, Sequence

import pymysql

from .database import (
    execute_query,
    execute_update,
    execute_insert,
    transaction,
    execute_update_in_transaction,
    execute_query_in_transaction,
)

logger = logging.getLogger(__name__)

# UserGroupModel.reparent() / delete() 的业务结果。用返回值而不是异常表达：在事务里
# 抛异常会被连接层按「Database connection error」记 ERROR 日志，把正常的业务拒绝
# （分组非空、移动成环）误报成数据库故障。
GROUP_REPARENT_MOVED = 'moved'              # 已更新
GROUP_REPARENT_NOT_FOUND = 'not_found'      # 分组或新父分组不存在
GROUP_REPARENT_CYCLE = 'cycle'              # 新父分组是自身或其后代
GROUP_DELETE_DELETED = 'deleted'            # 已删除
GROUP_DELETE_NOT_FOUND = 'not_found'        # 分组不存在
GROUP_DELETE_HAS_CHILDREN = 'has_children'  # 仍有子分组
GROUP_DELETE_HAS_MEMBERS = 'has_members'    # 仍有成员


class UserGroup:
    """用户分组记录"""

    def __init__(self, **kwargs):
        self.id = kwargs.get('id')
        self.name = kwargs.get('name')
        self.remark = kwargs.get('remark')
        self.parent_id = kwargs.get('parent_id')
        self.create_at = kwargs.get('create_at')
        self.update_at = kwargs.get('update_at')

    def to_dict(self) -> Dict[str, Any]:
        return {
            'id': self.id,
            'name': self.name,
            'remark': self.remark,
            'parent_id': self.parent_id,
            'create_at': self.create_at.isoformat() if hasattr(self.create_at, 'isoformat') else self.create_at,
            'update_at': self.update_at.isoformat() if hasattr(self.update_at, 'isoformat') else self.update_at,
        }


class UserGroupModel:
    """user_group 表数据库操作"""

    @staticmethod
    def create(
        name: str,
        remark: Optional[str] = None,
        parent_id: Optional[int] = None,
    ) -> int:
        """创建分组（parent_id 为 None 表示顶级分组），返回分组 ID。重名抛 pymysql.IntegrityError。"""
        sql = """
            INSERT INTO user_group (name, remark, parent_id)
            VALUES (%s, %s, %s)
        """
        try:
            return execute_insert(sql, (name, remark, parent_id))
        except pymysql.MySQLError as e:
            logger.error(f"Failed to create user group '{name}': {e}")
            raise

    @staticmethod
    def get_by_id(group_id: int) -> Optional[UserGroup]:
        """按主键获取分组"""
        sql = "SELECT * FROM user_group WHERE id = %s"
        try:
            row = execute_query(sql, (group_id,), fetch_one=True)
            return UserGroup(**row) if row else None
        except pymysql.MySQLError as e:
            logger.error(f"Failed to get user group {group_id}: {e}")
            raise

    @staticmethod
    def get_by_name(name: str) -> Optional[UserGroup]:
        """按名称精确查找（重名校验）"""
        sql = "SELECT * FROM user_group WHERE name = %s"
        try:
            row = execute_query(sql, (name,), fetch_one=True)
            return UserGroup(**row) if row else None
        except pymysql.MySQLError as e:
            logger.error(f"Failed to get user group by name '{name}': {e}")
            raise

    @staticmethod
    def list_group_admins() -> List[Dict[str, Any]]:
        """全部分组管理员（按用户 id 正序）；display_name 备注优先，便于管理员识别用户"""
        sql = """
            SELECT u.id AS user_id, u.group_id, u.nickname, u.remark
            FROM users u
            WHERE u.is_group_admin = 1 AND u.group_id IS NOT NULL
            ORDER BY u.id ASC
        """
        try:
            rows = execute_query(sql, (), fetch_all=True) or []
        except pymysql.MySQLError as e:
            logger.error(f"Failed to list user group admins: {e}")
            raise
        result = []
        for row in rows:
            user_id = row['user_id']
            result.append({
                'user_id': user_id,
                'group_id': row['group_id'],
                'display_name': (row.get('remark') or '').strip() or row.get('nickname') or f'用户{user_id}',
            })
        return result

    @staticmethod
    def list_all() -> List[Dict[str, Any]]:
        """列出全部分组（平铺，含直属成员数与直属管理员），按创建时间正序。

        不在这里做树形组装：调用方用 services.user_group_tree.build_index 建索引。
        member_count 只统计直接归属该组的用户，不含后代分组。
        """
        sql = """
            SELECT
                g.id,
                g.name,
                g.remark,
                g.parent_id,
                g.create_at,
                g.update_at,
                COUNT(u.id) AS member_count
            FROM user_group g
            LEFT JOIN users u ON u.group_id = g.id
            GROUP BY g.id, g.name, g.remark, g.parent_id, g.create_at, g.update_at
            ORDER BY g.create_at ASC, g.id ASC
        """
        try:
            rows = execute_query(sql, (), fetch_all=True) or []
            admins_by_group: Dict[Any, List[Dict[str, Any]]] = {}
            for admin in UserGroupModel.list_group_admins():
                admins_by_group.setdefault(admin['group_id'], []).append(
                    {'user_id': admin['user_id'], 'display_name': admin['display_name']}
                )
            for row in rows:
                row['group_admins'] = admins_by_group.pop(row['id'], [])
            return rows
        except pymysql.MySQLError as e:
            logger.error(f"Failed to list user groups: {e}")
            raise

    @staticmethod
    def update(group_id: int, name: Optional[str] = None, remark: Optional[str] = None) -> int:
        """更新分组名称/备注。传 None 表示不修改对应字段。"""
        sets: List[str] = []
        params: List[Any] = []
        if name is not None:
            sets.append("name = %s")
            params.append(name)
        if remark is not None:
            sets.append("remark = %s")
            params.append(remark)
        if not sets:
            return 0
        sql = f"UPDATE user_group SET {', '.join(sets)} WHERE id = %s"
        params.append(group_id)
        try:
            return execute_update(sql, tuple(params))
        except pymysql.MySQLError as e:
            logger.error(f"Failed to update user group {group_id}: {e}")
            raise

    @staticmethod
    def reparent(group_id: int, new_parent_id: Optional[int]) -> str:
        """把分组移到新父分组下（None=移到顶级）。

        事务内锁住全部分组行后重算父子关系，防止两个并发移动互相成环。
        返回 GROUP_REPARENT_MOVED（已更新）、GROUP_REPARENT_NOT_FOUND（分组或新父
        分组不存在）、GROUP_REPARENT_CYCLE（新父分组是自身或其后代）；后两种不落库。
        """
        with transaction() as conn:
            rows = execute_query_in_transaction(
                conn, "SELECT id, parent_id FROM user_group FOR UPDATE",
            )
            parent_of = {row['id']: row['parent_id'] for row in rows}
            if group_id not in parent_of:
                return GROUP_REPARENT_NOT_FOUND
            if new_parent_id is not None and new_parent_id not in parent_of:
                return GROUP_REPARENT_NOT_FOUND
            # 沿新父分组的父链向上，碰到自身即成环；visited 兜底存量脏环数据
            visited = {group_id}
            current = new_parent_id
            while current is not None and current not in visited:
                visited.add(current)
                current = parent_of.get(current)
            if current == group_id:
                return GROUP_REPARENT_CYCLE
            execute_update_in_transaction(
                conn,
                "UPDATE user_group SET parent_id = %s WHERE id = %s",
                (new_parent_id, group_id),
            )
            return GROUP_REPARENT_MOVED

    @staticmethod
    def delete(group_id: int) -> str:
        """删除空分组。

        返回 GROUP_DELETE_DELETED、GROUP_DELETE_NOT_FOUND、GROUP_DELETE_HAS_CHILDREN
        （仍有子分组）、GROUP_DELETE_HAS_MEMBERS（仍有成员）。检查与删除在同一事务内
        并加行锁，避免检查后被并发写入子分组或成员。
        """
        with transaction() as conn:
            row = execute_query_in_transaction(
                conn, "SELECT id FROM user_group WHERE id = %s FOR UPDATE",
                (group_id,), fetch_one=True,
            )
            if not row:
                return GROUP_DELETE_NOT_FOUND
            if execute_query_in_transaction(
                conn,
                "SELECT id FROM user_group WHERE parent_id = %s LIMIT 1 FOR UPDATE",
                (group_id,), fetch_one=True,
            ):
                return GROUP_DELETE_HAS_CHILDREN
            if execute_query_in_transaction(
                conn,
                "SELECT id FROM users WHERE group_id = %s LIMIT 1 FOR UPDATE",
                (group_id,), fetch_one=True,
            ):
                return GROUP_DELETE_HAS_MEMBERS
            execute_update_in_transaction(
                conn, "DELETE FROM user_group WHERE id = %s", (group_id,),
            )
            return GROUP_DELETE_DELETED

    @staticmethod
    def list_members(
        group_ids: Sequence[int],
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        """分页列出分组内用户（可传多个分组 id 聚合，用于「含子组」查看）。

        行内带 group_id 与 is_group_admin；display_name 由接口层组装。
        """
        ids = [int(gid) for gid in group_ids if gid is not None]
        page = max(page, 1)
        page_size = max(page_size, 1)
        if not ids:
            return {'total': 0, 'page': page, 'page_size': page_size, 'data': []}
        offset = (page - 1) * page_size
        placeholders = ', '.join(['%s'] * len(ids))
        count_sql = f"SELECT COUNT(*) AS total FROM users WHERE group_id IN ({placeholders})"
        data_sql = f"""
            SELECT
                u.id AS user_id,
                u.phone,
                u.email,
                u.nickname,
                u.remark,
                u.status,
                u.created_at,
                u.group_id,
                u.is_group_admin
            FROM users u
            WHERE u.group_id IN ({placeholders})
            ORDER BY u.id ASC
            LIMIT %s OFFSET %s
        """
        try:
            total_row = execute_query(count_sql, tuple(ids), fetch_one=True)
            total = int(total_row['total']) if total_row else 0
            rows = execute_query(data_sql, tuple(ids) + (page_size, offset), fetch_all=True) or []
            return {'total': total, 'page': page, 'page_size': page_size, 'data': rows}
        except pymysql.MySQLError as e:
            logger.error(f"Failed to list members of user groups {ids}: {e}")
            raise

    @staticmethod
    def list_member_candidates(
        exclude_group_id: int,
        allowed_group_ids: Optional[Sequence[int]],
        keyword: Optional[str] = None,
        search_remark: bool = True,
        exclude_global_admins: bool = False,
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        """列出可加入 exclude_group_id 分组的候选用户（不含已在该组的）。

        Args:
            exclude_group_id: 目标分组，已在其内的用户不作为候选。
            allowed_group_ids: 候选的当前归属范围。None 表示不限（全局管理员，含未分组）；
                传列表时只返回归属在该列表内的用户（组管理员）——未分组用户一律不返回，
                否则分组管理员可以翻页枚举全站未分组用户。
            keyword: 搜索关键词（手机号/邮箱/昵称，可选备注）。
            search_remark: 关键词是否匹配管理员备注。组管理员传 False，避免借搜索探测备注内容。
            exclude_global_admins: 排除全局管理员（组管理员不能调整其归属）。
        """
        page = max(page, 1)
        page_size = max(page_size, 1)
        offset = (page - 1) * page_size

        where: List[str] = []
        params: List[Any] = []
        if exclude_global_admins:
            where.append("(role IS NULL OR role <> 'admin')")
        if allowed_group_ids is None:
            # 全局管理员：除已在本组的外都可候选（含其他组的用户）
            where.append("(group_id IS NULL OR group_id <> %s)")
            params.append(exclude_group_id)
        else:
            allowed = [int(gid) for gid in allowed_group_ids if gid != exclude_group_id]
            if not allowed:
                # 范围内除目标分组外没有别的分组：没有可调入的人，直接返回空
                return {'total': 0, 'page': page, 'page_size': page_size, 'data': []}
            placeholders = ', '.join(['%s'] * len(allowed))
            # 只看范围内的分组：未分组用户对分组管理员不可见（防枚举全站未分组用户）
            where.append(f"group_id IN ({placeholders})")
            params.extend(allowed)

        if keyword:
            like = f"%{keyword}%"
            fields = ["phone LIKE %s", "email LIKE %s", "nickname LIKE %s"]
            if search_remark:
                fields.append("remark LIKE %s")
            where.append("(" + " OR ".join(fields) + ")")
            params.extend([like] * len(fields))

        where_clause = " AND ".join(where)
        columns = "id AS user_id, phone, email, nickname, remark, status, group_id, is_group_admin"
        count_sql = f"SELECT COUNT(*) AS total FROM users WHERE {where_clause}"
        data_sql = (
            f"SELECT {columns} FROM users WHERE {where_clause} "
            "ORDER BY id ASC LIMIT %s OFFSET %s"
        )
        try:
            total_row = execute_query(count_sql, tuple(params), fetch_one=True)
            total = int(total_row['total']) if total_row else 0
            rows = execute_query(data_sql, tuple(params) + (page_size, offset), fetch_all=True) or []
            return {'total': total, 'page': page, 'page_size': page_size, 'data': rows}
        except pymysql.MySQLError as e:
            logger.error(f"Failed to list member candidates for user group {exclude_group_id}: {e}")
            raise

    @staticmethod
    def search_members(
        group_ids: Optional[Sequence[int]],
        keyword: Optional[str] = None,
        search_remark: bool = True,
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        """按管理范围分页搜索成员（「用户管理 → 成员」页签的平铺列表）。

        Args:
            group_ids: 归属范围。None 表示不限（全局管理员看全部用户）；传列表时
                只返回归属在其内的用户（分组管理员看本组及全部后代分组）。
            keyword: 搜索关键词（手机号/邮箱/昵称，可选备注）。
            search_remark: 关键词是否匹配管理员备注。组管理员传 False，口径同候选搜索。

        每行带 computing_power（当前算力余额；分组管理员给成员分配算力时需要看到），
        没有算力记录的用户按 0 处理。
        """
        page = max(page, 1)
        page_size = max(page_size, 1)
        offset = (page - 1) * page_size
        ids = [] if group_ids is None else [int(gid) for gid in group_ids if gid is not None]
        if group_ids is not None and not ids:
            return {'total': 0, 'page': page, 'page_size': page_size, 'data': []}

        where: List[str] = []
        params: List[Any] = []
        if ids:
            placeholders = ', '.join(['%s'] * len(ids))
            where.append(f"u.group_id IN ({placeholders})")
            params.extend(ids)
        if keyword:
            like = f"%{keyword}%"
            fields = ["u.phone LIKE %s", "u.email LIKE %s", "u.nickname LIKE %s"]
            if search_remark:
                fields.append("u.remark LIKE %s")
            where.append("(" + " OR ".join(fields) + ")")
            params.extend([like] * len(fields))

        where_clause = (" WHERE " + " AND ".join(where)) if where else ""
        columns = (
            "u.id AS user_id, u.phone, u.email, u.nickname, u.remark, u.status, "
            "u.role, u.created_at, u.group_id, ug.name AS group_name, u.is_group_admin, "
            "cp.computing_power"
        )
        count_sql = f"SELECT COUNT(*) AS total FROM users u{where_clause}"
        data_sql = (
            f"SELECT {columns} FROM users u LEFT JOIN user_group ug ON ug.id = u.group_id"
            " LEFT JOIN computing_power cp ON cp.user_id = u.id"
            f"{where_clause} ORDER BY u.id ASC LIMIT %s OFFSET %s"
        )
        try:
            total_row = execute_query(count_sql, tuple(params), fetch_one=True)
            total = int(total_row['total']) if total_row else 0
            rows = execute_query(data_sql, tuple(params) + (page_size, offset), fetch_all=True) or []
            return {'total': total, 'page': page, 'page_size': page_size, 'data': rows}
        except pymysql.MySQLError as e:
            logger.error(f"Failed to search members of user groups {group_ids}: {e}")
            raise

    @staticmethod
    def clear_group_for_users(user_ids: List[int]) -> int:
        """批量移出分组（预留批量操作用）"""
        if not user_ids:
            return 0
        placeholders = ', '.join(['%s'] * len(user_ids))
        sql = f"UPDATE users SET group_id = NULL WHERE id IN ({placeholders})"
        try:
            return execute_update(sql, tuple(user_ids))
        except pymysql.MySQLError as e:
            logger.error(f"Failed to clear group for users {user_ids}: {e}")
            raise


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS `user_group` (
  `id` int NOT NULL AUTO_INCREMENT,
  `name` varchar(100) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci NOT NULL COMMENT '分组名称',
  `remark` varchar(500) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci DEFAULT NULL COMMENT '分组备注',
  `parent_id` int DEFAULT NULL COMMENT '父分组id（NULL=顶级分组）',
  `create_at` datetime DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `update_at` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  PRIMARY KEY (`id`) USING BTREE,
  UNIQUE KEY `uk_name` (`name`) USING BTREE,
  KEY `idx_parent_id` (`parent_id`) USING BTREE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='用户分组（管理员创建，支持层级嵌套）';
"""
