"""保留自托管 H3 实现方编号调整的迁移节点。

已上线的 GPT Image 2.6 使用 112–125，新上线的自托管 H3 使用 128–137。
早期分支的 H3 测试编号与图片实现方重叠，不能按数字批量改写存量记录。
保留已推送的 revision，供停在该版本的开发库继续解析迁移链。
"""

revision: str = "20261201_remap_self_hosted_imple"
down_revision: str = "20261123_add_xiangongyun_instanc"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """保留任务和配置中的实现方编号。"""


def downgrade() -> None:
    """保留已按发布编号写入的实现方记录。"""
