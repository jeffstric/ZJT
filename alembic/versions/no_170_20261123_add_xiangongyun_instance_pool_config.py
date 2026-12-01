"""新增仙宫云 ComfyUI 实例池配置键。

Revision ID: 20261123_add_xiangongyun_instanc
Revises: 20261120_update_gpt_image_2_6_po
Create Date: 2026-11-23
"""
import logging
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

revision: str = '20261123_add_xiangongyun_instanc'
down_revision: Union[str, None] = '20261120_update_gpt_image_2_6_po'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


CONFIGS = [
    (
        'xiangongyun.pool.strategy',
        'least_busy',
        '仙宫云实例池分配策略：least_busy（最少忙碌优先，默认）或 round_robin（轮询）',
    ),
    *[
        (
            f'xiangongyun.pool.{slot}.instance_uuid',
            '',
            f'仙宫云实例池扩展成员 {slot} UUID（全池含主实例最多 8 台）',
        )
        for slot in range(1, 8)
    ],
    *[
        (
            f'xiangongyun.pool.{slot}.note',
            '',
            f'仙宫云实例池扩展成员 {slot} 备注（卡型/用途）',
        )
        for slot in range(1, 8)
    ],
]


def upgrade() -> None:
    """对已存在的每个 env 幂等种入池配置，已有值不覆盖。"""
    conn = op.get_bind()
    for config_key, default_value, description in CONFIGS:
        result = conn.execute(text("""
            INSERT INTO system_config
                (env, config_key, config_value, value_type, description,
                 editable, is_sensitive, created_at, updated_at)
            SELECT e.env, :config_key, :config_value, 'string', :description,
                   1, 0, NOW(), NOW()
            FROM (SELECT DISTINCT env FROM system_config) e
            WHERE NOT EXISTS (
                SELECT 1 FROM system_config sc
                WHERE sc.env = e.env AND sc.config_key = :config_key
            )
        """), {
            "config_key": config_key,
            "config_value": default_value,
            "description": description,
        })
        if result.rowcount:
            logger.info("seeded %s rows for %s", result.rowcount, config_key)


def downgrade() -> None:
    conn = op.get_bind()
    for config_key, _default_value, _description in CONFIGS:
        conn.execute(
            text("DELETE FROM system_config WHERE config_key = :config_key"),
            {"config_key": config_key},
        )
