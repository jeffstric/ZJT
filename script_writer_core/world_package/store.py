from contextlib import contextmanager
import re
from typing import Any, Dict, Iterable, List, Optional

from model.database import (
    execute_insert_in_transaction,
    execute_query,
    execute_query_in_transaction,
    execute_update_in_transaction,
    transaction,
)

from .schema import TABLE_SPECS


class MySQLWorldPackageStore:
    def __init__(self):
        self._conn = None

    @contextmanager
    def transaction(self):
        with transaction() as conn:
            self._conn = conn
            try:
                yield self
            finally:
                self._conn = None

    def fetch_one(self, table: str, column: str, value: Any) -> Optional[Dict[str, Any]]:
        rows = self.fetch_where_in(table, column, [value])
        return rows[0] if rows else None

    def fetch_where_in(self, table: str, column: str, values: Iterable[Any]) -> List[Dict[str, Any]]:
        self._validate_table(table)
        self._validate_column(column)
        items = list(dict.fromkeys(value for value in values if value is not None))
        if not items:
            return []
        placeholders = ', '.join(['%s'] * len(items))
        sql = f'SELECT * FROM `{table}` WHERE `{column}` IN ({placeholders}) ORDER BY `id`'
        if self._conn is not None:
            return list(execute_query_in_transaction(self._conn, sql, tuple(items)) or [])
        return list(execute_query(sql, tuple(items), fetch_all=True) or [])

    def lock_world(self, world_id: int) -> None:
        if self._conn is None:
            raise RuntimeError('世界锁必须在事务中执行')
        row = execute_query_in_transaction(
            self._conn, 'SELECT `id` FROM `world` WHERE `id` = %s FOR UPDATE',
            (world_id,), fetch_one=True,
        )
        if not row:
            raise FileNotFoundError(f'目标世界不存在: {world_id}')

    def replace_world_agent_history(self, world_id: int) -> None:
        if self._conn is None:
            raise RuntimeError('智能体历史替换必须在事务中执行')
        statements = (
            'DELETE FROM `agent_task_messages` WHERE `task_id` IN '
            '(SELECT `task_id` FROM `agent_tasks` WHERE `world_id` = %s)',
            'DELETE FROM `agent_verifications` WHERE `task_id` IN '
            '(SELECT `task_id` FROM `agent_tasks` WHERE `world_id` = %s)',
            'DELETE FROM `chat_history_summaries` WHERE `session_id` IN '
            '(SELECT `session_id` FROM `chat_sessions` WHERE `world_id` = %s)',
            'DELETE FROM `chat_messages` WHERE `session_id` IN '
            '(SELECT `session_id` FROM `chat_sessions` WHERE `world_id` = %s)',
        )
        for sql in statements:
            execute_update_in_transaction(self._conn, sql, (world_id,))
        execute_update_in_transaction(
            self._conn, 'DELETE FROM `agent_tasks` WHERE `world_id` = %s', (world_id,),
        )
        execute_update_in_transaction(
            self._conn, 'DELETE FROM `chat_sessions` WHERE `world_id` = %s', (world_id,),
        )

    def fetch_columns_where_in(
        self, table: str, columns: Iterable[str], column: str, values: Iterable[Any],
    ) -> List[Dict[str, Any]]:
        self._validate_table(table)
        self._validate_column(column)
        selected = list(columns)
        for item in selected:
            self._validate_column(item)
        items = list(dict.fromkeys(value for value in values if value is not None))
        if not items:
            return []
        placeholders = ', '.join(['%s'] * len(items))
        quoted_columns = ', '.join(f'`{item}`' for item in selected)
        sql = (
            f'SELECT {quoted_columns} FROM `{table}` '
            f'WHERE `{column}` IN ({placeholders}) ORDER BY `id`'
        )
        if self._conn is not None:
            return list(execute_query_in_transaction(self._conn, sql, tuple(items)) or [])
        return list(execute_query(sql, tuple(items), fetch_all=True) or [])

    def iter_batches(
        self, table: str, column: str, values: Iterable[Any], batch_size: int,
    ):
        self._validate_table(table)
        self._validate_column(column)
        items = list(dict.fromkeys(value for value in values if value is not None))
        for offset in range(0, len(items), batch_size):
            chunk = items[offset:offset + batch_size]
            last_id = 0
            while True:
                placeholders = ', '.join(['%s'] * len(chunk))
                sql = (
                    f'SELECT * FROM `{table}` WHERE `{column}` IN ({placeholders}) '
                    f'AND `id` > %s ORDER BY `id` LIMIT %s'
                )
                params = tuple(chunk) + (last_id, int(batch_size))
                if self._conn is not None:
                    rows = list(execute_query_in_transaction(self._conn, sql, params) or [])
                else:
                    rows = list(execute_query(sql, params, fetch_all=True) or [])
                if not rows:
                    break
                yield rows
                last_id = int(rows[-1]['id'])
                if len(rows) < batch_size:
                    break

    def insert(self, table: str, data: Dict[str, Any]) -> int:
        self._validate_table(table)
        if self._conn is None:
            raise RuntimeError('世界包写入必须在事务中执行')
        columns = list(data)
        for column in columns:
            self._validate_column(column)
        placeholders = ', '.join(['%s'] * len(columns))
        quoted_columns = ', '.join(f'`{column}`' for column in columns)
        sql = f'INSERT INTO `{table}` ({quoted_columns}) VALUES ({placeholders})'
        return int(execute_insert_in_transaction(
            self._conn, sql, tuple(data[column] for column in columns),
        ))

    def upsert_preference(self, data: Dict[str, Any]) -> int:
        if self._conn is None:
            raise RuntimeError('世界偏好写入必须在事务中执行')
        sql = (
            'INSERT INTO `user_preferences` '
            '(`user_id`, `world_id`, `pref_type`, `config_value`, `create_at`, `update_at`) '
            'VALUES (%s, %s, %s, %s, %s, %s) '
            'ON DUPLICATE KEY UPDATE `config_value` = VALUES(`config_value`), `update_at` = NOW()'
        )
        execute_insert_in_transaction(self._conn, sql, (
            data.get('user_id'), data.get('world_id'), data.get('pref_type'),
            data.get('config_value'), data.get('create_at'), data.get('update_at'),
        ))
        row = execute_query_in_transaction(
            self._conn,
            'SELECT `id` FROM `user_preferences` WHERE `user_id` = %s '
            'AND `world_id` = %s AND `pref_type` = %s',
            (data.get('user_id'), data.get('world_id'), data.get('pref_type')),
            fetch_one=True,
        )
        return int(row['id'])

    def update(self, table: str, record_id: int, data: Dict[str, Any]) -> None:
        self._validate_table(table)
        if self._conn is None:
            raise RuntimeError('世界包写入必须在事务中执行')
        if not data:
            return
        columns = list(data)
        for column in columns:
            self._validate_column(column)
        assignments = ', '.join(f'`{column}` = %s' for column in columns)
        sql = f'UPDATE `{table}` SET {assignments} WHERE `id` = %s'
        execute_update_in_transaction(
            self._conn, sql, tuple(data[column] for column in columns) + (record_id,),
        )

    @staticmethod
    def _validate_table(table: str) -> None:
        if table not in TABLE_SPECS:
            raise ValueError(f'未登记的世界包表: {table}')

    @staticmethod
    def _validate_column(column: str) -> None:
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', str(column)):
            raise ValueError(f'非法世界包字段: {column}')
