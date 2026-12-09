"""add script extract task lease

Revision ID: 20261208_add_script_extract_task
Revises: 20261208_add_character_appearanc
Create Date: 2026-12-08
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

import logging

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261208_add_script_extract_task'
down_revision: Union[str, None] = '20261208_add_character_appearanc'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(conn, table: str, column: str) -> bool:
    """MySQL 不支持 ALTER TABLE ... ADD COLUMN IF NOT EXISTS（那是 MariaDB 语法），
    先查 information_schema 再决定是否 ALTER，保证迁移幂等。"""
    row = conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND COLUMN_NAME = :c"
    ), {"t": table, "c": column}).scalar()
    return bool(row)


def _index_exists(conn, table: str, index: str) -> bool:
    row = conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.STATISTICS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND INDEX_NAME = :i"
    ), {"t": table, "i": index}).scalar()
    return bool(row)


def upgrade() -> None:
    """给 script_extract_task 增加执行进程租约列（worker_id / lease_until）。

    背景：提取任务原靠 updated_at 超 TTL 判定「执行进程失联」。服务重启后残留
    running 记录会占住单飞锁（用户报 409「已有剧本提取任务进行中」），需等满
    TTL（30 分钟）；且 LLM 阶段（最长 960s）无状态更新，长视频任务可能跑到
    一半被误判失联而误释放、导致双跑烧双份算力。

    租约模型：任务执行进程领取时写入 worker_id + lease_until，并定期续租
    （心跳）；只有租约过期才判定失联，可跨进程/多 worker 安全判定。
    """
    conn = op.get_bind()
    table = "script_extract_task"

    if not _column_exists(conn, table, "worker_id"):
        conn.execute(text(
            "ALTER TABLE script_extract_task "
            "ADD COLUMN worker_id VARCHAR(64) NULL "
            "COMMENT '执行进程标识（hostname-pid-uuid），持租约者'"
        ))
    if not _column_exists(conn, table, "lease_until"):
        conn.execute(text(
            "ALTER TABLE script_extract_task "
            "ADD COLUMN lease_until DATETIME NULL "
            "COMMENT '租约到期时间，NULL 或过期视为执行进程已失联'"
        ))
    if not _index_exists(conn, table, "idx_script_extract_lease"):
        conn.execute(text(
            "CREATE INDEX idx_script_extract_lease "
            "ON script_extract_task (status, lease_until)"
        ))


def downgrade() -> None:
    """回滚租约列。数据修复类迁移可留空（pass），避免误删数据"""
    conn = op.get_bind()
    table = "script_extract_task"
    if _index_exists(conn, table, "idx_script_extract_lease"):
        conn.execute(text("DROP INDEX idx_script_extract_lease ON script_extract_task"))
    for column in ("lease_until", "worker_id"):
        if _column_exists(conn, table, column):
            conn.execute(text(f"ALTER TABLE script_extract_task DROP COLUMN {column}"))
