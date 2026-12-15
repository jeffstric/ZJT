"""Disable vllm × qwen3.8:27b（jeffS10 已换 Qwen4，vllm 供应商指向 S10 后必 404）

背景：2026-12-09 jeffS10 的 vLLM 由 qwen3.8:27b 换成 Qwen4-35B-A3B，
llm.vllm.base_url 随之指向 http://192.168.10.243:8000（见 no_178）；
vllm 供应商下残留的 qwen3.8:27b 关联已无实例可选，用户选中会直接 404。

处理：只删除 vllm × qwen3.8:27b 的 vendor_model 计费关联，模型即从 /api/models 下架。
- model 记录与 ollama × qwen3.8:27b 关联保持不变（Ollama 侧仍在用，不能连坐下架）
- vllm 供应商保留（qwen4-35b-a3b 在用）
- 同步从 config/default_vendor_model_billing.py 移除该 (vendor, model) 默认档位：
  后台「还原默认档位」会删除后重建关联，不摘掉默认档位会把已下架模型重新挂回来

Revision ID: 20261215_disable_vllm_qwen38
Revises: 20261215_add_qwen4_35b_a3b
Create Date: 2026-12-15
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

import logging

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261215_disable_vllm_qwen38'
down_revision: Union[str, None] = '20261215_add_qwen4_35b_a3b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Remove vllm × qwen3.8:27b vendor_model link（保留 model 记录与 ollama 关联）"""
    conn = op.get_bind()

    # 用 IN 而非 =：vendor_name 无唯一约束，历史脏数据可能产生多行
    conn.execute(text("""
        DELETE FROM `vendor_model`
        WHERE vendor_id IN (SELECT id FROM `vendor` WHERE vendor_name = 'vllm')
        AND model_id IN (SELECT id FROM `model` WHERE model_name = 'qwen3.8:27b')
    """))
    logger.info(
        "[Migration] Removed vllm x qwen3.8:27b vendor_model link "
        "(模型从 /api/models 下架，ollama 关联与 model 记录保留)"
    )


def downgrade() -> None:
    """Revert: 重新建立 vllm × qwen3.8:27b 计费关联（阈值与 ollama 同名模型一致）"""
    conn = op.get_bind()

    conn.execute(text("""
        INSERT INTO `vendor_model` (
            vendor_id, model_id, created_at,
            input_token_threshold, out_token_threshold, cache_read_threshold, raw_token_threshold
        )
        SELECT (SELECT MIN(id) FROM `vendor` WHERE vendor_name = 'vllm'), m.id, NOW(),
               200000, 10000, 100000, NULL
        FROM `model` m
        WHERE m.model_name = 'qwen3.8:27b'
        AND EXISTS (SELECT 1 FROM `vendor` WHERE vendor_name = 'vllm')
        AND NOT EXISTS (
            SELECT 1 FROM `vendor_model` vm
            WHERE vm.vendor_id = (SELECT MIN(id) FROM `vendor` WHERE vendor_name = 'vllm')
              AND vm.model_id = m.id
        )
    """))
    logger.info(
        "[Migration] Restored vllm x qwen3.8:27b billing: "
        "input=200000, out=10000, cache=100000"
    )
