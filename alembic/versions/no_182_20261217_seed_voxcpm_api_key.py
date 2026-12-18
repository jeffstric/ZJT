"""seed voxcpm api key

种入自托管 VoxCPM2 语音合成服务的默认 API Key（tts.voxcpm_api_key）。
角色参考音频生成缺省全部走 VoxCPM2 文字音色设计（tts.reference_audio_provider=voxcpm），
部署后无需在管理后台额外配置 Key。

种入策略：对 system_config 表中已存在的每个 env，缺行或值为空时补上默认 Key
（空行来自 init_default_configs 按 YAML 空值初始化），管理员已填写的值不覆盖。
全新环境此时还没有 env 行，由代码内置的同一默认值兜底（VoxCpm2Constants.DEFAULT_API_KEY）。

Revision ID: 20261217_seed_voxcpm_api_key
Revises: 20261215_disable_vllm_qwen38
Create Date: 2026-12-17
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

import logging

from config.tts_constants import VoxCpm2Constants

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261217_seed_voxcpm_api_key'
down_revision: Union[str, None] = '20261215_disable_vllm_qwen38'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CONFIG_KEY = f"{VoxCpm2Constants.CONFIG_SECTION}.{VoxCpm2Constants.API_KEY_CONFIG_KEY}"

# 与 config/default_configs.py 中同名配置的 description 保持一致
CONFIG_DESCRIPTION = 'VoxCPM2 语音合成 API Key（公网入口鉴权头 X-API-Key；已内置默认值，一般无需填写）'


def upgrade() -> None:
    """对已存在的每个 env 补齐默认 Key：缺行插入、空值填充，已有值不覆盖。"""
    conn = op.get_bind()
    params = {
        "config_key": CONFIG_KEY,
        "config_value": VoxCpm2Constants.DEFAULT_API_KEY,
        "description": CONFIG_DESCRIPTION,
    }
    result = conn.execute(text("""
        INSERT INTO system_config
            (env, config_key, config_value, value_type, description,
             editable, is_sensitive, created_at, updated_at)
        SELECT e.env, :config_key, :config_value, 'string', :description, 1, 1, NOW(), NOW()
        FROM (SELECT DISTINCT env FROM system_config) e
        WHERE NOT EXISTS (
            SELECT 1 FROM system_config sc
            WHERE sc.env = e.env AND sc.config_key = :config_key
        )
    """), params)
    if result.rowcount:
        logger.info("seeded %s rows for %s", result.rowcount, CONFIG_KEY)

    result = conn.execute(text("""
        UPDATE system_config
        SET config_value = :config_value
        WHERE config_key = :config_key
          AND (config_value IS NULL OR config_value = '')
    """), params)
    if result.rowcount:
        logger.info("filled %s empty rows for %s", result.rowcount, CONFIG_KEY)


def downgrade() -> None:
    """只删除仍是种入默认值的行；管理员改过的 Key 保留。"""
    conn = op.get_bind()
    conn.execute(
        text("""
            DELETE FROM system_config
            WHERE config_key = :config_key AND config_value = :config_value
        """),
        {"config_key": CONFIG_KEY, "config_value": VoxCpm2Constants.DEFAULT_API_KEY},
    )
