"""spatial 3d active key

spatial_3d_task 增加 active_key 唯一索引：落实「同板同时只允许一个活跃任务」
（create_task 的幂等复用此前只有应用层先查后插，并发发布同板会产生双活跃任务）。
active_key 取 storyboard_id 的字符串形态，任务进入终态时置 NULL（MySQL 唯一
索引允许多个 NULL），与 script_split_task.active_key 同一模式。

Revision ID: 20261215_spatial_3d_active_key
Revises: 20261211_add_character_name_key
Create Date: 2026-12-15
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

import logging

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261215_spatial_3d_active_key'
down_revision: Union[str, None] = '20261211_add_character_name_key'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = 'spatial_3d_task'
INDEX_NAME = 'uk_spatial_3d_active_key'
# 活跃态字面量（迁移不 import 应用常量，避免常量演进后历史迁移漂移）
ACTIVE_SQL = "'queued', 'running'"


def _table_exists(conn, table: str) -> bool:
    result = conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table"
    ), {"table": table})
    return result.scalar() > 0


def _column_exists(conn, table: str, column: str) -> bool:
    result = conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table "
        "AND COLUMN_NAME = :column"
    ), {"table": table, "column": column})
    return result.scalar() > 0


def _index_exists(conn, table: str, index_name: str) -> bool:
    result = conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.STATISTICS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table "
        "AND INDEX_NAME = :index_name"
    ), {"table": table, "index_name": index_name})
    return result.scalar() > 0


def upgrade() -> None:
    """加 active_key 列 + 存量去重回填 + 唯一索引（全程幂等）。"""
    conn = op.get_bind()
    if not _table_exists(conn, TABLE):
        logger.info("%s 不存在，跳过 active_key 迁移", TABLE)
        return

    if not _column_exists(conn, TABLE, 'active_key'):
        conn.execute(text(
            "ALTER TABLE `spatial_3d_task` "
            "ADD COLUMN `active_key` VARCHAR(64) DEFAULT NULL "
            "COMMENT '同板唯一活跃任务幂等键（storyboard_id 字符串）；终态置 NULL'"
        ))
        logger.info("%s.active_key 列已创建", TABLE)

    # 存量去重：同板多个活跃任务只保留 id 最大的一条，其余置 failed（superseded），
    # 否则唯一索引建不出来。子查询再套一层派生表，规避 MySQL 1093
    # （You can't specify target table for update in FROM clause）。
    conn.execute(text(
        "UPDATE `spatial_3d_task` "
        "SET status = 'failed', phase = 'done', worker_id = NULL, lease_until = NULL, "
        "    active_key = NULL, last_error_code = 'superseded', "
        "    last_error_message = '同板存在更新的活跃任务，本任务被取代' "
        "WHERE status IN (" + ACTIVE_SQL + ") "
        "  AND id NOT IN ("
        "    SELECT keep_id FROM ("
        "      SELECT MAX(id) AS keep_id FROM `spatial_3d_task` "
        "      WHERE status IN (" + ACTIVE_SQL + ") GROUP BY storyboard_id"
        "    ) AS keep"
        "  )"
    ))

    # 回填活跃任务的 active_key（去重后每板至多一条，不会撞唯一索引）
    # ⚠️ 比较两侧必须转 BINARY：active_key 列沿用表级 utf8mb4_unicode_ci，而
    # CAST(... AS CHAR) 取连接排序规则（MySQL 8 默认 utf8mb4_0900_ai_ci），两个
    # IMPLICIT 直接比较会抛 1267 Illegal mix of collations（2026-12-15 CI 全量
    # DB 测试因此在建库阶段整体失败）。按字节比较与两侧排序规则无关，也不必硬编码
    # 排序规则名；赋值本身不受影响，无需改列定义。
    conn.execute(text(
        "UPDATE `spatial_3d_task` "
        "SET active_key = CAST(storyboard_id AS CHAR) "
        "WHERE status IN (" + ACTIVE_SQL + ") "
        "  AND (active_key IS NULL "
        "       OR CAST(active_key AS BINARY) <> CAST(CAST(storyboard_id AS CHAR) AS BINARY))"
    ))

    if not _index_exists(conn, TABLE, INDEX_NAME):
        conn.execute(text(
            "CREATE UNIQUE INDEX `uk_spatial_3d_active_key` "
            "ON `spatial_3d_task` (`active_key`)"
        ))
        logger.info("%s 唯一索引 %s 已创建", TABLE, INDEX_NAME)


def downgrade() -> None:
    """删唯一索引与 active_key 列（任务态数据不动）。"""
    conn = op.get_bind()
    if not _table_exists(conn, TABLE):
        return
    if _index_exists(conn, TABLE, INDEX_NAME):
        conn.execute(text(
            "DROP INDEX `uk_spatial_3d_active_key` ON `spatial_3d_task`"
        ))
        logger.info("%s 唯一索引 %s 已删除", TABLE, INDEX_NAME)
    if _column_exists(conn, TABLE, 'active_key'):
        conn.execute(text(
            "ALTER TABLE `spatial_3d_task` DROP COLUMN `active_key`"
        ))
        logger.info("%s.active_key 列已删除", TABLE)
