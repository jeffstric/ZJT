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


def upgrade() -> None:
    """location.entrances：门位结构化登记（2026-11-21 门位纠偏）。

    拆分落库/场景编辑器保存时把 audit_entrance 的入口候选固化成
    {code_hash, entries[]}，对面图生成直接读取确定门位置，不再每次
    生成时重跑几何检测——拆分时认可的门与对面图画出的门永久同口径。
    消费侧 hash 不匹配（场景被编辑过）自动回退实时检测，存量行为不变。
    """
    conn = op.get_bind()
    conn.execute(text(
        "ALTER TABLE `location` "
        "ADD COLUMN `entrances` text COLLATE utf8mb4_unicode_ci "
        "COMMENT '门位登记（2026-11-21 门位纠偏）：拆分落库/编辑器保存时 audit_entrance 的入口候选结构化固化 {code_hash, entries[]}，对面图生成直接读取确定门位置，hash 不匹配自动回退实时检测' "
        "AFTER `three_scene_code_initial`"
    ))


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("ALTER TABLE `location` DROP COLUMN `entrances`"))
