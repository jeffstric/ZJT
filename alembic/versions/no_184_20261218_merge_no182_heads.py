"""merge_heads: 合并 no_182 撞号产生的双 head（add_yijiantong_config / seed_voxcpm_api_key）

Revision ID: 20261218_merge_no182_heads
Revises: 20261217_add_yijiantong_config, 20261217_seed_voxcpm_api_key
Create Date: 2026-12-18

背景：develop_f1365 的智剧一键通配置（add_yijiantong_config）与 develop_f1362 的
VoxCPM2 默认 Key（seed_voxcpm_api_key）并行开发时都取了 no_182、都挂在
20261215_disable_vllm_qwen38（no_181）之下，先后合入 develop 后同号且形成
Multiple heads——启动时 `alembic upgrade head` 整体报错（同 no_125 先例）。
按 no_ 单头约定：后合入的 seed_voxcpm_api_key 改名 no_183（revision id 不变），
本迁移仅合并两条分支，无 schema/数据变更。

develop 既有顺序（旧→新）：
1. 20261217_add_yijiantong_config   ← develop_f1365（先合入，在前）
2. 20261217_seed_voxcpm_api_key     ← develop_f1362（后合入，在后）
"""
from typing import Sequence, Union


# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = "20261218_merge_no182_heads"
down_revision: Union[str, Sequence[str], None] = (
    "20261217_add_yijiantong_config",  # develop_f1365 在前
    "20261217_seed_voxcpm_api_key",  # develop_f1362 在后
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """合并迁移：无 schema 变更"""
    pass


def downgrade() -> None:
    """合并迁移：无 schema 变更"""
    pass
