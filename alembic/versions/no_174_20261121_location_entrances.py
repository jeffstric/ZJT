"""location entrances

Revision ID: 20261121_location_entrances
Revises: 20261119_add_location_three_scen
Create Date: 2026-11-21
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

import logging

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261121_location_entrances'
down_revision: Union[str, None] = '20261119_add_location_three_scen'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(conn, column_name: str) -> bool:
    """MySQL 不支持 ALTER TABLE ... ADD COLUMN IF NOT EXISTS（那是 MariaDB 语法），
    先查 information_schema 再决定是否 ALTER，保证迁移幂等（DDL 隐式提交不可回滚，
    部分完成后重跑需靠此检查避开 Duplicate column）。"""
    result = conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() "
        "AND TABLE_NAME = 'location' AND COLUMN_NAME = :col"
    ), {"col": column_name})
    return bool(result.scalar())


def upgrade() -> None:
    """location.entrances：门位结构化登记（2026-11-21 门位纠偏）。

    拆分落库/场景编辑器保存时把 audit_entrance 的入口候选固化成
    {code_hash, entries[]}，对面图生成直接读取确定门位置，不再每次
    生成时重跑几何检测——拆分时认可的门与对面图画出的门永久同口径。
    消费侧 hash 不匹配（场景被编辑过）自动回退实时检测，存量行为不变。
    """
    conn = op.get_bind()
    if not _column_exists(conn, 'entrances'):
        conn.execute(text(
            "ALTER TABLE `location` "
            "ADD COLUMN `entrances` text COLLATE utf8mb4_unicode_ci "
            "COMMENT '门位登记（2026-11-21 门位纠偏）：拆分落库/编辑器保存时 audit_entrance 的入口候选结构化固化 {code_hash, entries[]}，对面图生成直接读取确定门位置，hash 不匹配自动回退实时检测' "
            "AFTER `three_scene_code_initial`"
        ))
        logger.info("location.entrances added")


def downgrade() -> None:
    conn = op.get_bind()
    if _column_exists(conn, 'entrances'):
        conn.execute(text("ALTER TABLE `location` DROP COLUMN `entrances`"))
        logger.info("location.entrances dropped")
