"""location.reference_yaw 角度口径统一为罗盘方位角

机位朝向角全链路统一到世界元数据罗盘约定（services/storyboard_spatial/
compass.py azimuth_deg：0=北=-Z、90=东=+X、180=南=+Z、顺时针）。本列历史上
按 atan2(dx, dz)（0=+Z、逆时针）写入，两套口径对同一世界方向的关系是
新值 = (180° − 旧值) mod 360——只换表示、方向不变。该换算是自反的
（再算一次回到旧值），downgrade 用同一条 SQL。

无结构变更：只换数据 + 同步列注释。column 不存在（未启用对面图机制的库）
时整体跳过。

⚠️ 数据换算只可执行一次（重复执行会换回旧口径）——alembic 版本表保证
每条迁移只跑一遍，不要手工重跑 upgrade()。

Revision ID: 20261219_ref_yaw_compass
Revises: 20261217_add_location_s
Create Date: 2026-12-19
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

import logging

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261219_ref_yaw_compass'
down_revision: Union[str, None] = '20261217_add_location_s'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COMMENT_COMPASS = (
    "朝向基准（度，罗盘方位角：0=北=-Z、90=东=+X，顺时针）："
    "场景照片对应机位方位角，取自 default 锚点（location.anchor_json）"
)
_COMMENT_LEGACY = "朝向基准（度）：场景照片对应机位 yaw，首次启用时由首镜机位写入"


def _column_exists(conn, column_name: str) -> bool:
    result = conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() "
        "AND TABLE_NAME = 'location' AND COLUMN_NAME = :col"
    ), {"col": column_name})
    return bool(result.scalar())


def _convert(conn) -> None:
    """atan2(dx,dz) 口径 ↔ 罗盘方位角口径：新值 = (180 − 旧值) mod 360（自反）。"""
    result = conn.execute(text(
        "UPDATE `location` "
        "SET `reference_yaw` = MOD(180.0 - `reference_yaw`, 360.0) "
        "WHERE `reference_yaw` IS NOT NULL"
    ))
    logger.info("location.reference_yaw 口径换算完成：影响 %s 行",
                getattr(result, "rowcount", None))


def _sync_comment(conn, comment: str) -> None:
    """同步列注释（纯元数据变更）。注释只是给人看的：失败只告警，不让它挡住
    启动期的数据换算。"""
    try:
        conn.execute(text(
            "ALTER TABLE `location` MODIFY `reference_yaw` FLOAT NULL DEFAULT NULL "
            "COMMENT '" + comment + "'"
        ))
    except Exception as exc:  # pragma: no cover - 依赖数据库权限/版本
        logger.warning("location.reference_yaw 列注释同步失败（不影响口径换算）: %s", exc)


def upgrade() -> None:
    """reference_yaw 旧口径 → 罗盘方位角，并同步列注释。"""
    conn = op.get_bind()
    if not _column_exists(conn, 'reference_yaw'):
        logger.info("location.reference_yaw 列不存在，跳过口径换算")
        return
    _convert(conn)
    _sync_comment(conn, _COMMENT_COMPASS)


def downgrade() -> None:
    """换算自反：同一条 SQL 换回旧口径；列注释还原。"""
    conn = op.get_bind()
    if not _column_exists(conn, 'reference_yaw'):
        return
    _convert(conn)
    _sync_comment(conn, _COMMENT_LEGACY)
