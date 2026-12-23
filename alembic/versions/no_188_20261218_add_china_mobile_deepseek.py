"""新增中国移动供应商并关联 deepseek-v4-flash（官方峰谷两档计价）。

中国移动一站式模型服务平台（MoMA）使用 OpenAI 兼容接口，内部模型名
deepseek-v4-flash 在客户端映射为官方标准名 DeepSeek-V4.1-Flash-1017。
计费按官方刊例价（《Token按量计费-自营模型》，2026-12-17）建峰谷两档：
  高峰（北京时间周一至周五 9:00-12:00、14:00-18:00）：输入/输出/缓存命中 2/8/0.04 元/百万
  空闲（其余时段及周末）：                          输入/输出/缓存命中 1/4/0.02 元/百万
时段窗口与 PeakValleyBillingConstants 一致，扣费按 token_log.created_at 判定。

threshold 换算（1 点算力 = 0.04 元）：threshold = round(40000 / 单价(元/百万))
  peak:     in 20000 / out 5000 / cache 1000000
  off_peak: in 40000 / out 10000 / cache 2000000

Revision ID: 20261218_add_china_mobile_deepse
Revises: 20261217_add_location_s
Create Date: 2026-12-18
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

import logging

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261218_add_china_mobile_deepse'
down_revision: Union[str, None] = '20261217_add_location_s'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# 峰谷两档阈值（官方刊例价折算）
_PEAK_TIER = {'in_th': 20000, 'out_th': 5000, 'cache_th': 1000000}
_OFF_PEAK_TIER = {'in_th': 40000, 'out_th': 10000, 'cache_th': 2000000}


def _insert_tier_if_missing(conn, tier: dict, period: str) -> None:
    """幂等插入 china_mobile × deepseek-v4-flash 指定时段的无上限档"""
    conn.execute(text("""
        INSERT INTO `vendor_model` (
            vendor_id, model_id, created_at, input_token_threshold,
            out_token_threshold, cache_read_threshold, raw_token_threshold,
            commission_rate, time_period
        )
        SELECT v.id, m.id, NOW(), :in_th, :out_th, :cache_th, NULL, 0, :period
        FROM `vendor` v, `model` m
        WHERE v.vendor_name = 'china_mobile' AND m.model_name = 'deepseek-v4-flash'
        AND NOT EXISTS (
            SELECT 1 FROM vendor_model vm
            WHERE vm.vendor_id = v.id AND vm.model_id = m.id
            AND vm.raw_token_threshold IS NULL AND vm.time_period = :period
        )
    """), {**tier, 'period': period})


def upgrade() -> None:
    """新增 china_mobile 供应商，并按官方峰谷价写入 deepseek-v4-flash 两档计费。"""
    conn = op.get_bind()

    conn.execute(text("""
        INSERT INTO vendor (vendor_name, created_at, note)
        SELECT 'china_mobile', NOW(), '中国移动一站式模型服务平台 MoMA（DeepSeek-V4.1-Flash-1017，OpenAI 兼容接口）'
        FROM DUAL
        WHERE NOT EXISTS (SELECT 1 FROM vendor WHERE vendor_name = 'china_mobile')
    """))
    logger.info("[Migration] Ensured china_mobile vendor")

    _insert_tier_if_missing(conn, _PEAK_TIER, 'peak')
    _insert_tier_if_missing(conn, _OFF_PEAK_TIER, 'off_peak')
    logger.info(
        "[Migration] Linked china_mobile/deepseek-v4-flash peak/off_peak tiers: "
        "peak(in=20000, out=5000, cache=1000000), "
        "off_peak(in=40000, out=10000, cache=2000000), raw_threshold=NULL"
    )


def downgrade() -> None:
    """删除中国移动供应商关联（含 peak/off_peak 两档），保留共用模型记录。"""
    conn = op.get_bind()

    conn.execute(text("""
        DELETE FROM `vendor_model`
        WHERE model_id IN (SELECT id FROM `model` WHERE model_name = 'deepseek-v4-flash')
        AND vendor_id IN (SELECT id FROM vendor WHERE vendor_name = 'china_mobile')
    """))
    logger.info("[Migration] Deleted china_mobile/deepseek-v4-flash billing")

    conn.execute(text("""
        DELETE FROM vendor WHERE vendor_name = 'china_mobile'
    """))
    logger.info("[Migration] Deleted china_mobile vendor")
