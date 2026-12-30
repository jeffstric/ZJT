"""merge_heads: 合并 add_submit_retry_count 与 ref_yaw_compass 双 head

Revision ID: 20261223_merge_ref_yaw_heads
Revises: 20261220_add_submit_retry_count, 20261219_ref_yaw_compass
Create Date: 2026-12-23

背景：develop_f1380 的 no_188（ref_yaw_compass）与 develop 的 no_188
（add_china_mobile_deepseek）/ no_190（add_submit_retry_count）并行挂在
20261217_add_location_s（no_187）上，rebase 后 Multiple heads、启动时
alembic upgrade head 整体报错。按 no_ 单头约定：ref_yaw_compass 已改名
no_191（revision id 不变，已迁移库零影响），本迁移仅合并两条分支，
无 schema/数据变更。

⚠️ ref_yaw_compass 的 reference_yaw 口径换算自反、只可执行一次——本合并
迁移不重跑它（alembic 版本表按 revision id 去重）。
"""
from typing import Sequence, Union


# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 ≤ 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = "20261223_merge_ref_yaw_heads"
down_revision: Union[str, Sequence[str], None] = (
    "20261220_add_submit_retry_count",  # develop 分支
    "20261219_ref_yaw_compass",  # develop_f1380 分支
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """合并迁移：无 schema 变更"""
    pass


def downgrade() -> None:
    """合并迁移：无 schema 变更"""
    pass
