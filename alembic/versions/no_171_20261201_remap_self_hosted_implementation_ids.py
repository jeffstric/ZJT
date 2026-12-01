"""自托管实现方 ID 搬号：112-121 → 128-137。

背景（2026-12-01）：上游 origin/develop 于 2026-11-19/20 先占用 112-127
（GPT Image 2.6 共 112-125、Seedance 2.5 Flash 126/127，已合入 develop 与 master），
本地自托管线同日也从 112 起排（仙宫云 112-115 / 优云智算 116-119 / AutoDL Pro
120-121）——同一 ID 在两条线上指向**不同实现方**，落库反查会串。

按上游既定做法（Seedance 2.5 Flash 撞号后顺延到 126/127）整体顺延：

    仙宫云     112→128  113→129  114→130  115→131
    优云智算   116→132  117→133  118→134  119→135
    AutoDL Pro 120→136  121→137

存量数据同步搬号（按 implementation 精确匹配，不依赖行类型）：
ai_tools / ai_tools_log / async_tasks / implementation_attempts /
user_module_task_binding 五张表。用户偏好（users.implementation_preferences）
存的是实现方**名字**而非数字，不受本迁移影响。

⚠️ 幂等：重复执行时旧号已不存在（UPDATE 命中 0 行），无副作用。
⚠️ 顺序：新号段 128-137 与旧号段 112-121 不重叠，可一次性 UPDATE。
"""
import logging
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
# ⚠️ revision 长度必须 <= 32 字符 (alembic_version.version_num 为 varchar(32))
revision: str = '20261201_remap_self_hosted_imple'
down_revision: Union[str, None] = '20261123_add_xiangongyun_instanc'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# 旧号 → 新号
ID_MAPPING = {
    112: 128,  # 仙宫云 ref2v
    113: 129,  # 仙宫云 i2v
    114: 130,  # 仙宫云 kfref
    115: 131,  # 仙宫云 dh
    116: 132,  # 优云智算 ref2v
    117: 133,  # 优云智算 i2v
    118: 134,  # 优云智算 kfref
    119: 135,  # 优云智算 dh
    120: 136,  # AutoDL Pro ref2v
    121: 137,  # AutoDL Pro i2v
}

# 存 implementation 数字 ID 的表（列名随表不同）
TARGET_TABLES = [
    ("ai_tools", "implementation"),
    ("ai_tools_log", "implementation"),
    ("async_tasks", "implementation"),
    ("implementation_attempts", "implementation"),
    ("user_module_task_binding", "implementation_id"),
]


def _table_exists(conn, table: str) -> bool:
    result = conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table"
    ), {"table": table})
    return bool(result.scalar())


def _column_exists(conn, table: str, column: str) -> bool:
    result = conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table AND COLUMN_NAME = :column"
    ), {"table": table, "column": column})
    return bool(result.scalar())


def upgrade() -> None:
    """把旧号段存量行搬到新号段（幂等：旧号搬空后再次执行命中 0 行）。"""
    conn = op.get_bind()
    for table, column in TARGET_TABLES:
        if not _table_exists(conn, table) or not _column_exists(conn, table, column):
            logger.info("skip %s.%s（表或列不存在）", table, column)
            continue
        moved = 0
        for old_id, new_id in ID_MAPPING.items():
            result = conn.execute(
                text(f"UPDATE `{table}` SET `{column}` = :new_id WHERE `{column}` = :old_id"),
                {"old_id": old_id, "new_id": new_id},
            )
            moved += result.rowcount or 0
        logger.info("remapped %s rows in %s.%s", moved, table, column)


def downgrade() -> None:
    """回搬（新号 → 旧号），数据与 upgrade 互逆。"""
    conn = op.get_bind()
    reverse = {new: old for old, new in ID_MAPPING.items()}
    for table, column in TARGET_TABLES:
        if not _table_exists(conn, table) or not _column_exists(conn, table, column):
            continue
        for new_id, old_id in reverse.items():
            conn.execute(
                text(f"UPDATE `{table}` SET `{column}` = :old_id WHERE `{column}` = :new_id"),
                {"old_id": old_id, "new_id": new_id},
            )
