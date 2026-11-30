"""location 增加场景级 3D 布景世界列（three_scene_code / three_scene_code_initial）

场景（location）持有唯一的 3D 世界代码；分镜只保留段内增量与本镜 setCamera。
见 docs/storyboard/location_3d_space_design.md §2.1：
- three_scene_code：布景世界（startScene + makeStage/不带 hold 的 makeProp
  + 系统 setAnchor 双锚点），不含演员站位与逐镜机位；
- three_scene_code_initial：世界初始副本，供场景 3D 编辑器「返回初始」
  （对齐分镜侧 prompt_json.three_scene_code_initial 语义）。

Revision ID: 20261119_add_location_three_scen
Revises: 20261119_location_scene_plate_fi
Create Date: 2026-11-19
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

import logging

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261119_add_location_three_scen'
down_revision: Union[str, None] = '20261119_location_scene_plate_fi'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(conn, column_name: str) -> bool:
    result = conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() "
        "AND TABLE_NAME = 'location' AND COLUMN_NAME = :col"
    ), {"col": column_name})
    return bool(result.scalar())


def upgrade() -> None:
    """location 加 three_scene_code / three_scene_code_initial（幂等）。

    功能未上线无存量，两列从空开始，只由拆分落库分解写入（无回填）。
    """
    conn = op.get_bind()
    if not _column_exists(conn, 'three_scene_code'):
        op.execute(text(
            "ALTER TABLE `location` ADD COLUMN `three_scene_code` text "
            "COLLATE utf8mb4_unicode_ci NULL "
            "COMMENT '3D 布景世界代码：该场景的静态布景（体块/道具，不含演员站位），"
            "分镜 3D 读取此世界叠加段内增量与各自 setCamera'"
        ))
        logger.info("location.three_scene_code added")
    if not _column_exists(conn, 'three_scene_code_initial'):
        op.execute(text(
            "ALTER TABLE `location` ADD COLUMN `three_scene_code_initial` text "
            "COLLATE utf8mb4_unicode_ci NULL "
            "COMMENT '3D 世界初始副本：首次写入 three_scene_code 时保存，"
            "场景 3D 编辑器「返回初始」用，不随后续编辑更新'"
        ))
        logger.info("location.three_scene_code_initial added")


def downgrade() -> None:
    """数据修复类迁移回滚留空：避免误删用户手编的布景世界。"""
    pass
