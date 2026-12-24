"""合并迁移（rebase 收敛）：改挂上游唯一 head，无 schema 变更

背景：上游 develop 已新增 no_195（20261223_merge_user_group_heads）收敛
20261220_user_group_hierarchy 与 20261223_merge_ref_yaw_heads 这一对并行 head。
本分支 rebase 到最新 develop 后，原 no_195_20261224 合并的是同一对 head，
成为冗余合并节点，且与上游 no_195 编号重复、迁移图出现双 head
（CI lint M2/M3 报错，启动时 alembic upgrade head 报 Multiple heads）。

处理：文件编号改为 no_196，down_revision 改挂上游唯一 head
20261223_merge_user_group_heads；revision id 保持 20261224_merge_group_ref_yaw
不变，已应用过本 revision 的库仍可定位，不需要 stamp，也不重跑任何数据迁移。
本迁移无 schema/数据变更。

Revision ID: 20261224_merge_group_ref_yaw
Revises: 20261223_merge_user_group_heads
Create Date: 2026-12-24
"""
from typing import Sequence, Union

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261224_merge_group_ref_yaw'
down_revision: Union[str, Sequence[str], None] = (
    "20261223_merge_user_group_heads",  # 上游 no_195（当前唯一 head）
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """合并迁移：无 schema 变更"""
    pass


def downgrade() -> None:
    """合并迁移：无 schema 变更"""
    pass
