"""merge_heads: 合并 user_group_hierarchy 与 merge_ref_yaw_heads 双 head

Revision ID: 20261223_merge_user_group_heads
Revises: 20261223_merge_ref_yaw_heads, 20261220_user_group_hierarchy
Create Date: 2026-12-23

背景：develop 上 no_194（user_group_hierarchy）挂在 no_190（add_submit_retry_count）
之后；develop_f1380b 的合并迁移 no_192（merge_ref_yaw_heads）合并了 no_190 与
no_191（ref_yaw_compass）。bc39fd80 将 develop_f1380b 合入 develop 后，no_192 与
no_194 形成两个并列 head，导致启动时 `alembic upgrade head` 报 Multiple head revisions。

此处不修改 no_192 / no_194 既有 down_revision、不新增其他列变更，仅新增合并节点收口：
- 已跑过 no_194 的库：只会增量执行 no_191、no_192 与本合并迁移，不重跑 no_194；
- 已跑过 no_192 的库：只会增量执行 no_194 与本合并迁移，不重跑不可逆换算的 no_191。
"""
from typing import Sequence, Union


# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = "20261223_merge_user_group_heads"
down_revision: Union[str, Sequence[str], None] = (
    "20261223_merge_ref_yaw_heads",  # 合并了 no_190 + no_191 的分支
    "20261220_user_group_hierarchy",  # develop 上的 no_194 分支
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """合并迁移：无 schema 变更"""
    pass


def downgrade() -> None:
    """合并迁移：无 schema 变更"""
    pass
