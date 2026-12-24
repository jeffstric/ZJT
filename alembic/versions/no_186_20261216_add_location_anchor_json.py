"""location 增加双锚点机位列（anchor_json）

3D 空间彻底替换为「网页版编辑器 + GLB 唯一权威」（§30）：0° 场景照 /
180° 桶图所需的双锚点不再从 location.three_scene_code 世界代码的
setAnchor 行解析，改由 3D 空间编辑器摆锚点后直接落库本列。

结构（与 three_code.extract_anchor_cameras 输出同构）::

    {"default": {"eye": {"x":..,"y":..,"z":..}, "target": {...}, "fov": 45.0},
     "opposite": 同构 | null}

读取统一走 services.storyboard_spatial.location_anchors.resolve_location_anchors：
anchor_json 优先，迁移期回退世界代码 setAnchor（存量场景在编辑器重新摆点后移除）。
three_scene_code / three_scene_code_initial 两列保留不动（不破坏性迁移）。

Revision ID: 20261216_add_location_a
Revises: 20261216_add_location_glb_u
Create Date: 2026-12-16
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

import logging

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261216_add_location_a'
down_revision: Union[str, None] = '20261216_add_location_glb_u'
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
    """location 加 anchor_json（幂等）。

    新列从空开始：只有编辑器摆过锚点的场景才有值，无回填
    （存量锚点在 resolve_location_anchors 迁移期回退世界代码解析）。
    """
    conn = op.get_bind()
    if not _column_exists(conn, 'anchor_json'):
        op.execute(text(
            "ALTER TABLE `location` ADD COLUMN `anchor_json` text "
            "COLLATE utf8mb4_unicode_ci NULL "
            "COMMENT '双锚点机位 JSON（GLB 唯一权威改造）：编辑器摆点落库 "
            "{default,opposite}，每项 {eye{x,y,z},target{x,y,z},fov}，"
            "0° 场景照 / 180° 桶相机位读取，替代世界代码 setAnchor 解析'"
        ))
        logger.info("location.anchor_json added")


def downgrade() -> None:
    """数据类迁移回滚留空：避免误删用户摆好的锚点配置。"""
    pass