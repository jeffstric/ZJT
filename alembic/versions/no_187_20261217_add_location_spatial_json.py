"""location 增加世界坐标空间元数据列（spatial_json）

GLB 唯一权威改造（§30）后续：编辑器「保存场景」除 GLB + 双锚点外，另把
serializeSceneToSpec 的世界坐标布局（房间尺寸 + 家具世界中心/尺寸/Y 角）
落库本列。故事板/画布 3D 拆分镜的 prompt 注入该元数据（split_prompts.
_build_env_glb_prompt / shot_three_scene_generate._build_user_prompt），
LLM 写 makeActor 站位与 setCamera 时按真实房间布局落点，不再按参考图
常识猜（Image #81 人物站位混乱根因）。

结构（serializeSceneToSpec 同形）::

    {"room": {"width":.., "depth":.., "height":..},
     "objects": [{"name":.., "type":"box", "size":[w,h,d],
                  "position":[x,y,z], "rotation_y":..?, "color":..}, ...],
     "summary": ".."}

坐标口径：世界坐标，Y-up 米制，原点=房间地面中心（与 GLB 环境一致）。
仅编辑器保存时写入；读取方对缺失/脏数据 fail-open（无元数据=维持旧行为）。

Revision ID: 20261217_add_location_s
Revises: 20261216_add_location_a
Create Date: 2026-12-17
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

import logging

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261217_add_location_s'
down_revision: Union[str, None] = '20261216_add_location_a'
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
    """location 加 spatial_json（幂等）。

    新列从空开始：只有编辑器保存过带家具场景的才有值，无回填
    （下游 prompt 注入 fail-open，无元数据维持旧行为）。
    """
    conn = op.get_bind()
    if not _column_exists(conn, 'spatial_json'):
        op.execute(text(
            "ALTER TABLE `location` ADD COLUMN `spatial_json` text "
            "COLLATE utf8mb4_unicode_ci NULL "
            "COMMENT '世界坐标空间元数据 JSON（编辑器保存落库）："
            "{room{width,depth,height},objects[{name,type,size,position,"
            "rotation_y,color}]}，世界坐标 Y-up 米制原点=地板中心；"
            "故事板/画布 3D 拆分镜 prompt 注入据此摆人物站位与机位'"
        ))
        logger.info("location.spatial_json added")


def downgrade() -> None:
    """数据类迁移回滚留空：避免误删编辑器落库的空间元数据。"""
    pass