"""add submit retry count

tasks 表新增 submit_retry_count：提交阶段「请求未送达上游」的连续失败次数。
新增可热更新配置 task_queue.submit_retry_count（默认 3，合法范围 1-30）。

背景（2026-12-20 生产 DNS 故障）：提交时 DNS 解析不了供应商域名，请求根本没发出，
单次提交 0.13s 即失败。但调度器把这类失败当作「稍后重试」，复用 try_count /
max_retry_count=30 的调度轮次预算（退避封顶 96s ≈ 41 分钟，本意是给「已提交、
等结果」的轮询用的），79 个任务各空等 43 分钟才判失败，期间同一角色组合的重新
提交一直被去重保护拒绝。

修复后此类失败单独计数，连续达到上限即按明确失败收口（企业版可切换实现方）。
计数不能复用 try_count：try_count 在 RUNNING 轮询时也会增长，且切换实现方后不清零。

种入策略同 no_160：对 system_config 表中已存在的每个 env 幂等插入一行默认值，
保证部署后管理后台立即可见可编辑（config/default_configs.py 同步注册）。

Revision ID: 20261220_add_submit_retry_count
Revises: 20261218_add_china_mobile_deepse
Create Date: 2026-12-20
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

import logging

logger = logging.getLogger(__name__)

# revision identifiers, used by alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261220_add_submit_retry_count'
down_revision: Union[str, None] = '20261218_add_china_mobile_deepse'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CONFIG_KEY = 'task_queue.submit_retry_count'
CONFIG_DEFAULT = '3'

# 与 config/default_configs.py 中同名配置的 description 保持一致
CONFIG_DESCRIPTION = (
    '提交任务时未送达供应商（DNS 解析失败/连接被拒/连接超时）的连续失败次数上限，'
    '达到即判定失败并按失败流程处理（企业版可切换备用供应商）。'
    '仅统计请求确定未发出的提交失败；已提交后等结果的重试不受此影响。'
    '热更新生效（约 30 秒内）。默认 3，合法范围 1-30'
)


def _column_exists(conn, table: str, column: str) -> bool:
    row = conn.execute(text(
        "SELECT COUNT(*) AS c FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND COLUMN_NAME = :c"
    ), {"t": table, "c": column}).fetchone()
    return bool(row and row[0])


def upgrade() -> None:
    """tasks 新增 submit_retry_count 列，并对已存在的每个 env 幂等种入配置行。"""
    conn = op.get_bind()

    # 加在表尾：MySQL 8.0 全版本均为 INSTANT，不重建表、不阻塞读写。
    if not _column_exists(conn, "tasks", "submit_retry_count"):
        conn.execute(text(
            "ALTER TABLE `tasks` "
            "ADD COLUMN `submit_retry_count` int NOT NULL DEFAULT 0 "
            "COMMENT '提交阶段请求未送达上游的连续失败次数"
            "（达 task_queue.submit_retry_count 即判失败）；切换实现方/孤儿重置时清零'"
        ))
        logger.info("[Migration] Added column tasks.submit_retry_count")
    else:
        logger.info("[Migration] tasks.submit_retry_count 已存在，跳过")

    result = conn.execute(text("""
        INSERT INTO system_config
            (env, config_key, config_value, value_type, description,
             editable, is_sensitive, created_at, updated_at)
        SELECT e.env, :config_key, :config_default, 'int', :description, 1, 0, NOW(), NOW()
        FROM (SELECT DISTINCT env FROM system_config) e
        WHERE NOT EXISTS (
            SELECT 1 FROM system_config sc
            WHERE sc.env = e.env AND sc.config_key = :config_key
        )
    """), {
        "config_key": CONFIG_KEY,
        "config_default": CONFIG_DEFAULT,
        "description": CONFIG_DESCRIPTION,
    })
    if result.rowcount:
        logger.info("seeded %s rows for %s", result.rowcount, CONFIG_KEY)


def downgrade() -> None:
    """删除配置行并移除 tasks.submit_retry_count（纯计数列，无业务数据）。"""
    conn = op.get_bind()

    conn.execute(
        text("DELETE FROM system_config WHERE config_key = :config_key"),
        {"config_key": CONFIG_KEY},
    )

    if _column_exists(conn, "tasks", "submit_retry_count"):
        conn.execute(text("ALTER TABLE `tasks` DROP COLUMN `submit_retry_count`"))
        logger.info("[Migration] Dropped column tasks.submit_retry_count")
