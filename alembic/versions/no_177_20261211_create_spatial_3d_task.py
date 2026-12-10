"""create spatial 3d task

新建 spatial_3d_task 表：分镜「空间提示词」改造的异步 3D 生成任务
（storyboard_spatial_prompt_plan.md P2，D2——拆分发布完即返回，three_scene_code
由后台任务逐镜生成、审核、patch 写回）。租约/看门狗沿用 script_split_task 模式。

Revision ID: 20261211_create_spatial_3d_task
Revises: 20261208_add_script_extract_task
Create Date: 2026-12-11
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

import logging

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261211_create_spatial_3d_task'
down_revision: Union[str, None] = '20261208_add_script_extract_task'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(conn, table: str) -> bool:
    """Check if a table exists"""
    result = conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table"
    ), {"table": table})
    return result.scalar() > 0


def upgrade() -> None:
    """新建 spatial_3d_task（幂等：表存在即跳过）。"""
    conn = op.get_bind()
    if _table_exists(conn, 'spatial_3d_task'):
        logger.info("spatial_3d_task 已存在，跳过建表")
        return
    conn.execute(text("""
        CREATE TABLE `spatial_3d_task` (
          `id` BIGINT NOT NULL AUTO_INCREMENT COMMENT 'Primary key',
          `storyboard_id` BIGINT NOT NULL COMMENT '所属故事板 ID（storyboard.id）',
          `user_id` BIGINT NOT NULL COMMENT '发起用户 ID（鉴权/商业授权门复核）',
          `script_split_task_id` BIGINT DEFAULT NULL COMMENT '来源拆分任务 ID（script_split_task.id，手动重建时为空）',

          `status` VARCHAR(24) NOT NULL DEFAULT 'queued' COMMENT 'queued/running/completed/failed/cancelled',
          `phase` VARCHAR(32) DEFAULT NULL COMMENT 'pending/generating/auditing/done',
          `total_shots` INT NOT NULL DEFAULT 0 COMMENT '本板待生成 3D 的分镜总数',
          `done_shots` INT NOT NULL DEFAULT 0 COMMENT '已成功写回 three_scene_code 的分镜数',
          `failed_shots` INT NOT NULL DEFAULT 0 COMMENT '重试耗尽仍未生成的分镜数',
          `progress_json` LONGTEXT DEFAULT NULL COMMENT '逐镜状态快照 JSON（{scene_id: {state, attempts, error_code}}）',
          `request_json` LONGTEXT DEFAULT NULL COMMENT '生成请求参数 JSON（model/model_id/vendor_id/选项）',
          `config_json` LONGTEXT DEFAULT NULL COMMENT '任务运行配置 JSON（写回前 update_at 快照等）',

          `last_error_code` VARCHAR(64) DEFAULT NULL COMMENT '最近一次错误码（见 SpatialPromptConstants.ERROR_*）',
          `last_error_message` VARCHAR(1024) DEFAULT NULL COMMENT '最近一次错误消息',
          `auth_token` VARCHAR(512) DEFAULT NULL COMMENT '用户 token（LLM 记费用），不输出到日志/响应',

          `worker_id` VARCHAR(128) DEFAULT NULL COMMENT '当前持租 worker 令牌（hostname-pid-uuid）',
          `lease_until` DATETIME DEFAULT NULL COMMENT '租约到期时间；过期可被其他 worker 回收',

          `create_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          `update_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

          PRIMARY KEY (`id`),
          KEY `idx_storyboard_status` (`storyboard_id`, `status`),
          KEY `idx_status_lease` (`status`, `lease_until`),
          KEY `idx_user_id` (`user_id`)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='分镜异步 3D 空间生成任务（spatial_prompt -> three_scene_code）'
    """))
    logger.info("spatial_3d_task 表已创建")


def downgrade() -> None:
    """删除 spatial_3d_task（任务态数据，可安全重建）。"""
    conn = op.get_bind()
    if _table_exists(conn, 'spatial_3d_task'):
        conn.execute(text("DROP TABLE `spatial_3d_task`"))
        logger.info("spatial_3d_task 表已删除")
