"""location scene plate fields

场景朝向分桶缓存（scene_plate_angle_cache）：location 表新增
reference_yaw（朝向基准，度）与 material_caption（材质描述文本缓存）。
分镜机位与基准差 ≥ 阈值时按桶复用/新建 t2i 空场景图，
桶图条目继续存已有字段 reference_images（JSON text）。

Revision ID: 20261119_location_scene_plate_fi
Revises: 20261201_remap_self_hosted_imple
Create Date: 2026-11-19
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

import logging

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261119_location_scene_plate_fi'
down_revision: Union[str, None] = '20261201_remap_self_hosted_imple'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """location 新增 reference_yaw / material_caption 两列（幂等：检查 information_schema）"""
    conn = op.get_bind()
    existing = {
        row[0]
        for row in conn.execute(text(
            "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'location'"
        ))
    }
    if 'reference_yaw' not in existing:
        op.execute(text(
            "ALTER TABLE `location` ADD COLUMN `reference_yaw` FLOAT NULL "
            "DEFAULT NULL COMMENT '朝向基准（度）：场景照片对应机位 yaw，首次启用时由首镜机位写入'"
        ))
        logger.info("location.reference_yaw 列已添加")
    if 'material_caption' not in existing:
        op.execute(text(
            "ALTER TABLE `location` ADD COLUMN `material_caption` TEXT NULL "
            "COMMENT '材质描述缓存：t2i 空场景 prompt 的材质段，一次生成后写库复用，可人工修改'"
        ))
        logger.info("location.material_caption 列已添加")


def downgrade() -> None:
    """回滚删除两列（桶图数据存于 reference_images，不在此清理）"""
    conn = op.get_bind()
    existing = {
        row[0]
        for row in conn.execute(text(
            "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'location'"
        ))
    }
    if 'material_caption' in existing:
        op.execute(text("ALTER TABLE `location` DROP COLUMN `material_caption`"))
    if 'reference_yaw' in existing:
        op.execute(text("ALTER TABLE `location` DROP COLUMN `reference_yaw`"))
