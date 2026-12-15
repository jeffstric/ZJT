"""Add vLLM Qwen4-35B-A3B model (jeffS10)

jeffS10（192.168.10.243:8000）自 2026-12-09 起以 vLLM 0.3.x Docker 栈提供
Qwen4-35B-A3B（NVFP4 权重 + DFlash2 投机解码），OpenAI 兼容端点
/v1/chat/completions，served-model-name = Qwen4-35B-A3B-NVFP4
（客户端按 LLMModel.VLLM_QWEN_4_35B_A3B_SERVED 映射）。

复用既有 vllm 供应商（20260825_vllm_qwen38 创建），本迁移只补 model + vendor_model：
- model: qwen4-35b-a3b，262144 上下文（服务端 max_model_len），支持工具/思考/视觉
- vendor_model: vllm × qwen4-35b-a3b，阈值对齐既有本地模型
  input=200000 / out=10000 / cache=100000（1 点算力 = 0.04 元）

Revision ID: 20261215_add_qwen4_35b_a3b
Revises: 20261211_create_spatial_3d_task
Create Date: 2026-12-15
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

import logging

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261215_add_qwen4_35b_a3b'
down_revision: Union[str, None] = '20261211_create_spatial_3d_task'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add qwen4-35b-a3b model and vllm vendor_model billing"""
    conn = op.get_bind()

    # 1. 插入 model 记录（uk_model_name 唯一，用 NOT EXISTS 保证幂等）
    conn.execute(text("""
        INSERT INTO `model` (
            model_name, context_window, supports_tools, max_output_tokens,
            supports_thinking, supports_vl, enabled, created_at, note
        )
        SELECT 'qwen4-35b-a3b', 262144, 1, 131072, 1, 1, 1, NOW(),
               'vLLM Qwen4-35B-A3B（jeffS10 NVFP4，262K 上下文，支持工具/思考/视觉）'
        WHERE NOT EXISTS (SELECT 1 FROM `model` WHERE model_name = 'qwen4-35b-a3b')
    """))
    logger.info("[Migration] Inserted model qwen4-35b-a3b")

    # 2. vllm 供应商由 20260825_vllm_qwen38 创建；缺失时补建
    # （vendor_name 无唯一约束，ON DUPLICATE KEY 不生效，必须用 NOT EXISTS）
    conn.execute(text("""
        INSERT INTO vendor (vendor_name, created_at, note)
        SELECT 'vllm', NOW(), 'vllm 本地推理'
        WHERE NOT EXISTS (SELECT 1 FROM vendor WHERE vendor_name = 'vllm')
    """))

    # 3. vendor_model 计费关联：input=200000 / out=10000 / cache=100000
    # vendor_name 无唯一约束可能存在多行，取 MIN(id) 避免一次插入多条关联
    conn.execute(text("""
        INSERT INTO `vendor_model` (
            vendor_id, model_id, created_at,
            input_token_threshold, out_token_threshold, cache_read_threshold, raw_token_threshold
        )
        SELECT (SELECT MIN(id) FROM `vendor` WHERE vendor_name = 'vllm'), m.id, NOW(),
               200000, 10000, 100000, NULL
        FROM `model` m
        WHERE m.model_name = 'qwen4-35b-a3b'
        AND NOT EXISTS (
            SELECT 1 FROM `vendor_model` vm
            WHERE vm.vendor_id = (SELECT MIN(id) FROM `vendor` WHERE vendor_name = 'vllm')
              AND vm.model_id = m.id
        )
    """))
    logger.info(
        "[Migration] Added qwen4-35b-a3b billing under vllm: "
        "input=200000, out=10000, cache=100000"
    )


def downgrade() -> None:
    """Revert: Remove qwen4-35b-a3b vendor_model and model

    vllm 供应商为存量共享（qwen3.8:27b 仍在其下），不可删除。
    """
    conn = op.get_bind()

    # 用 IN 而非 =：vendor_name 无唯一约束，历史脏数据可能产生多行
    conn.execute(text("""
        DELETE FROM `vendor_model`
        WHERE vendor_id IN (SELECT id FROM `vendor` WHERE vendor_name = 'vllm')
        AND model_id IN (SELECT id FROM `model` WHERE model_name = 'qwen4-35b-a3b')
    """))
    logger.info("[Migration] Deleted vendor_model records for qwen4-35b-a3b under vllm")

    conn.execute(text("""
        DELETE FROM `model` WHERE model_name = 'qwen4-35b-a3b'
    """))
    logger.info("[Migration] Deleted model qwen4-35b-a3b")
