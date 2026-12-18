"""location 增加现成 3D 环境 GLB 地址列（glb_url）

场景（location）可绑定一个现成的 GLB 房间环境（如 web/assets/scenes/*.glb，
Blender 导出、Y-up 米制、原点在地板中心）。绑定后：
- 拆分/补全 3D 代码时该场景注入【现成 3D 环境清单】，首镜用
  startScene + loadEnv('<url>') 替代 makeStage 房间布景（GLB 优先于
  location.three_scene_code 体块世界）；
- 预览载荷不再叠加该场景的体块世界（避免 GLB 房间与体块房间双重渲染）。
写入路径：规划期 location JSON（create_location_json glb_url 字段）经
submit-to-database 发布；或直接 DB/API 更新。

Revision ID: 20261216_add_location_glb_u
Revises: 20261218_merge_no182_heads
Create Date: 2026-12-16

编号说明：rebase 到 develop 后由 no_182 顺延为 no_185（develop 上 no_182~184 已被
智剧一键通配置 / VoxCPM2 默认 Key / 其合并迁移占用），revision id 不变；
挂在合并迁移之后，保证迁移图单头。
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

import logging

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261216_add_location_glb_u'
down_revision: Union[str, None] = '20261218_merge_no182_heads'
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
    """location 加 glb_url（幂等）。

    新列从空开始：只有显式绑定 GLB 环境的场景才有值，无回填。
    """
    conn = op.get_bind()
    if not _column_exists(conn, 'glb_url'):
        op.execute(text(
            "ALTER TABLE `location` ADD COLUMN `glb_url` varchar(500) "
            "COLLATE utf8mb4_unicode_ci NULL "
            "COMMENT '现成 3D 环境 GLB 地址（站内 /assets/... 或 http(s) URL，.glb 结尾）。"
            "非空时 3D 代码用 loadEnv 加载该环境替代 makeStage 房间布景，GLB 优先于体块世界'"
        ))
        logger.info("location.glb_url added")


def downgrade() -> None:
    """数据类迁移回滚留空：避免误删用户绑定的 GLB 环境配置。"""
    pass