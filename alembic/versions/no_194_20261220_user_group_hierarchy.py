"""用户分组层级（组中组）与分组管理员标记

- user_group 增加 parent_id（NULL=顶级分组），分组可无限层级嵌套；
- users 增加 is_group_admin：是否为其所在分组（含全部后代分组）的管理员。
  管理员身份绑定归属，换组时由应用层自动清零，不会产生悬空授权。
存量分组自动成为顶级分组，存量用户标记默认 0，无需数据迁移。

Revision ID: 20261220_user_group_hierarchy
Revises: 20261220_add_submit_retry_count
Create Date: 2026-12-20

改号与改挂说明（2026-12-23，rebase 到最新 develop 后）：
- 原文件名 no_189_20261220_user_group_hierarchy.py，down_revision 原为
  20261218_add_china_mobile_deepse（no_188）。develop 已合入的
  no_190_20261220_add_submit_retry_count 同样挂在 no_188 下，按原样合入会形成
  双 head，alembic upgrade head 整体报错，故改挂当前唯一 head。
- 编号 189 已被在途分支 develop_f1403（no_189_20261222_add_agent_task_cancellation_billing）
  占用，191/192 被 develop_f1380 占用，193 被已放弃的 develop_f1371 占用，故改用 194。
- revision id 保持不变：已经跑过本迁移的库不需要重跑。
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

import logging

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261220_user_group_hierarchy'
down_revision: Union[str, None] = '20261220_add_submit_retry_count'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(conn, table: str, column: str) -> bool:
    result = conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table AND COLUMN_NAME = :column"
    ), {"table": table, "column": column})
    return result.scalar() > 0


def _index_exists(conn, table: str, index: str) -> bool:
    result = conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.STATISTICS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table AND INDEX_NAME = :index"
    ), {"table": table, "index": index})
    return result.scalar() > 0


def upgrade() -> None:
    """user_group 加 parent_id 与索引；users 加 is_group_admin（幂等）"""
    conn = op.get_bind()

    if not _column_exists(conn, "user_group", "parent_id"):
        conn.execute(text(
            "ALTER TABLE `user_group` ADD COLUMN `parent_id` int DEFAULT NULL "
            "COMMENT '父分组id（NULL=顶级分组）' AFTER `remark`"
        ))
        logger.info("[Migration] added user_group.parent_id")

    if not _index_exists(conn, "user_group", "idx_parent_id"):
        conn.execute(text("CREATE INDEX `idx_parent_id` ON `user_group` (`parent_id`)"))
        logger.info("[Migration] added index user_group.idx_parent_id")

    if not _column_exists(conn, "users", "is_group_admin"):
        conn.execute(text(
            "ALTER TABLE `users` ADD COLUMN `is_group_admin` tinyint(1) NOT NULL DEFAULT '0' "
            "COMMENT '是否所在分组（含后代分组）的管理员：0-否，1-是；换组自动清零' AFTER `group_id`"
        ))
        logger.info("[Migration] added users.is_group_admin")


def downgrade() -> None:
    """回滚：删除 users.is_group_admin、user_group.parent_id 及其索引"""
    conn = op.get_bind()

    if _column_exists(conn, "users", "is_group_admin"):
        conn.execute(text("ALTER TABLE `users` DROP COLUMN `is_group_admin`"))
        logger.info("[Migration] dropped column users.is_group_admin")

    if _index_exists(conn, "user_group", "idx_parent_id"):
        conn.execute(text("DROP INDEX `idx_parent_id` ON `user_group`"))
        logger.info("[Migration] dropped index user_group.idx_parent_id")

    if _column_exists(conn, "user_group", "parent_id"):
        conn.execute(text("ALTER TABLE `user_group` DROP COLUMN `parent_id`"))
        logger.info("[Migration] dropped column user_group.parent_id")
