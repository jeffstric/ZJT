"""add character name key

Revision ID: 20261211_add_character_name_key
Revises: 20261211_create_spatial_3d_task
Create Date: 2026-12-11
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

import logging

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261211_add_character_name_key'
down_revision: Union[str, None] = '20261211_create_spatial_3d_task'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# 匹配键表达式：去掉所有非「字母/数字」字符（间隔号、句点、空格、下划线、零宽字符
# 以及任何没见过的分隔符），只留完整值本身。空键（纯符号/emoji 名）退回原名，
# 否则同世界的纯符号角色会互相撞键。
# ⚠️ 与 model/character.py 的 _NAME_KEY_SQL 必须是同一口径，改一处必须同步另一处。
_NAME_KEY_EXPR = (
    "IF(REGEXP_REPLACE(`name`, '[^\\\\p{L}\\\\p{N}]', '') = '', `name`, "
    "REGEXP_REPLACE(`name`, '[^\\\\p{L}\\\\p{N}]', ''))"
)


def _column_exists(conn, table: str, column: str) -> bool:
    row = conn.execute(text(
        "SELECT COUNT(*) AS c FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND COLUMN_NAME = :c"
    ), {"t": table, "c": column}).fetchone()
    return bool(row and row[0])


def _index_exists(conn, table: str, index: str) -> bool:
    row = conn.execute(text(
        "SELECT COUNT(*) AS c FROM information_schema.STATISTICS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND INDEX_NAME = :i"
    ), {"t": table, "i": index}).fetchone()
    return bool(row and row[0])


def _require_regexp_replace(conn) -> None:
    """REGEXP_REPLACE 需要 MySQL >= 8.0.4；版本不够时给出明确报错而非语法错误。"""
    version = str(conn.execute(text("SELECT VERSION()")).fetchone()[0])
    parts = []
    for chunk in version.split('-')[0].split('.'):
        parts.append(int(chunk) if chunk.isdigit() else 0)
    while len(parts) < 3:
        parts.append(0)
    if tuple(parts[:3]) < (8, 0, 4):
        raise RuntimeError(
            f"character.name_key 迁移需要 MySQL >= 8.0.4（REGEXP_REPLACE），当前 {version}"
        )


def upgrade() -> None:
    """character 表新增名字匹配键 name_key（生成列）+ 普通索引。

    背景：分镜里的角色名与角色库只差一个分隔符时（「伊诺克.德雷伯」U+002E vs
    「伊诺克·德雷伯」U+00B7）按名精确查库互相查不到，生图参考图静默丢失。
    name_key 是 STORED 生成列：改名由数据库自动重算，不依赖任何写入路径同步；
    查库按 name_key 做完整匹配（不做子串/前缀匹配，「张三」不会命中「张三丰」）。

    本次只加普通索引 idx_world_name_key，不加唯一索引——存量仍有只差标点的
    重复角色，唯一索引要等存量合并完成后再单独上。
    """
    conn = op.get_bind()
    _require_regexp_replace(conn)
    if not _column_exists(conn, "character", "name_key"):
        conn.execute(text(
            "ALTER TABLE `character` "
            "ADD COLUMN `name_key` varchar(255) COLLATE utf8mb4_unicode_ci "
            f"GENERATED ALWAYS AS ({_NAME_KEY_EXPR}) STORED "
            "COMMENT '角色名匹配键：去掉空白与标点后的完整值（生成列，改名自动重算）；"
            "按名查库用完整匹配' AFTER `name`"
        ))
        logger.info("[Migration] Added generated column character.name_key")
    else:
        logger.info("[Migration] character.name_key 已存在，跳过")

    if not _index_exists(conn, "character", "idx_world_name_key"):
        conn.execute(text(
            "ALTER TABLE `character` ADD KEY `idx_world_name_key` (`world_id`,`name_key`)"
        ))
        logger.info("[Migration] Added index character.idx_world_name_key")
    else:
        logger.info("[Migration] character.idx_world_name_key 已存在，跳过")


def downgrade() -> None:
    """回滚：先删索引再删生成列。name_key 是派生值，删除不丢业务数据。"""
    conn = op.get_bind()
    if _index_exists(conn, "character", "idx_world_name_key"):
        conn.execute(text(
            "ALTER TABLE `character` DROP INDEX `idx_world_name_key`"
        ))
        logger.info("[Migration] Dropped index character.idx_world_name_key")
    if _column_exists(conn, "character", "name_key"):
        conn.execute(text("ALTER TABLE `character` DROP COLUMN `name_key`"))
        logger.info("[Migration] Dropped column character.name_key")
