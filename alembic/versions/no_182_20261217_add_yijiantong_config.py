"""新增智剧一键通配置键（yijiantong.api_key / yijiantong.base_url）。

智剧一键通是独立项目、由第三方供应商按我方契约实现的任务式托管 API
（H3 参考生 / 首尾帧 / 首帧参考混合 / 视频人物替换），契约见docs/drivers/
《对外接口文档-智剧一键通H3视频接口.md》。本迁移只补两个 system_config 键：
- api_key：后台「快速配置」卡片唯一暴露的字段（is_sensitive）
- base_url：仅配置文件 / 「系统配置」可改；刻意留空待供应商就绪——驱动不设兜底域名，
  留空时提交阶段返回明确错误，避免静默打到错误地址。

Revision ID: 20261217_add_yijiantong_config
Revises: 20261215_disable_vllm_qwen38
Create Date: 2026-12-17
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

import logging

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261217_add_yijiantong_config'
down_revision: Union[str, None] = '20261215_disable_vllm_qwen38'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# (config_key, default_value, description, is_sensitive)
CONFIGS = [
    (
        'yijiantong.api_key',
        '',
        '智剧一键通 API Key（H3 参考生 / 首尾帧 / 首帧参考 / 视频人物替换；任务式托管 API）',
        1,
    ),
    (
        'yijiantong.base_url',
        '',
        '智剧一键通 API 基础 URL（供应商提供；留空时提交任务会明确报错，不使用兜底域名）',
        0,
    ),
]


def upgrade() -> None:
    """对已存在的每个 env 幂等种入智剧一键通配置键，已有值不覆盖。"""
    conn = op.get_bind()
    for config_key, default_value, description, is_sensitive in CONFIGS:
        result = conn.execute(text("""
            INSERT INTO system_config
                (env, config_key, config_value, value_type, description,
                 editable, is_sensitive, created_at, updated_at)
            SELECT e.env, :config_key, :config_value, 'string', :description,
                   1, :is_sensitive, NOW(), NOW()
            FROM (SELECT DISTINCT env FROM system_config) e
            WHERE NOT EXISTS (
                SELECT 1 FROM system_config sc
                WHERE sc.env = e.env AND sc.config_key = :config_key
            )
        """), {
            "config_key": config_key,
            "config_value": default_value,
            "description": description,
            "is_sensitive": is_sensitive,
        })
        if result.rowcount:
            logger.info("seeded %s rows for %s", result.rowcount, config_key)


def downgrade() -> None:
    """回滚：删除本次种入的配置键（值由管理员填写，删除会丢失密钥，谨慎执行）。"""
    conn = op.get_bind()
    for config_key, _default_value, _description, _is_sensitive in CONFIGS:
        conn.execute(
            text("DELETE FROM system_config WHERE config_key = :config_key"),
            {"config_key": config_key},
        )
