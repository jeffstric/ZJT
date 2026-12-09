"""add character appearance anchor

Revision ID: 20261208_add_character_appearanc
Revises: 20261121_location_entrances
Create Date: 2026-12-08
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

import logging

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261208_add_character_appearanc'
down_revision: Union[str, None] = '20261121_location_entrances'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(conn, table: str, column: str) -> bool:
    row = conn.execute(text(
        "SELECT COUNT(*) AS c FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND COLUMN_NAME = :c"
    ), {"t": table, "c": column}).fetchone()
    return bool(row and row[0])


def upgrade() -> None:
    """character 表新增生图外观锚点字段。

    锚点内容由 VL 读角色参考图自动提取（判别式外观特征），存成 JSON：
    {"features": "戴大檐帽、深蓝长袖制服、系领带", "source_url": "...",
     "model": "...", "extracted_at": "..."}
    生成分镜图时按本镜参考图顺序（图N）拼装进提示词，用于在多人、外观
    相似的镜头里防止角色身份串味。source_url 记录提取时所用的参考图，
    参考图一换该锚点即视为过期，不参与拼装。
    """
    conn = op.get_bind()
    if not _column_exists(conn, "character", "appearance_anchor"):
        conn.execute(text(
            "ALTER TABLE `character` "
            "ADD COLUMN `appearance_anchor` text COLLATE utf8mb4_unicode_ci "
            "COMMENT '生图外观锚点(JSON)：features/source_url/model/extracted_at；"
            "由 VL 读角色参考图自动提取，生图提示词按本镜图号拼装' "
            "AFTER `reference_images`"
        ))
        logger.info("[Migration] Added column character.appearance_anchor")
    else:
        logger.info("[Migration] character.appearance_anchor 已存在，跳过")


def downgrade() -> None:
    """回滚：删除字段。锚点可由参考图重新提取，无数据丢失风险。"""
    conn = op.get_bind()
    if _column_exists(conn, "character", "appearance_anchor"):
        conn.execute(text("ALTER TABLE `character` DROP COLUMN `appearance_anchor`"))
        logger.info("[Migration] Dropped column character.appearance_anchor")
