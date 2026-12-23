"""消耗类统计查询排除分组管理员转移流水。

分组管理员转移算力的转出方流水 behavior='deduct'，但不属于消耗。四个统计
查询必须带 transaction_id NOT LIKE 'gat\\_%'（绑定参数），且参数顺序与 SQL
占位符顺序一致——尤其 get_monthly_group_user_power_stats 的排除条件在 ON
子句内，位于月份与分组参数之前。
"""
import contextlib
import unittest
from unittest.mock import patch

from config.constant import GROUP_ADMIN_TRANSFER_TXN_LIKE_PATTERN
from model.computing_power_log import ComputingPowerLogModel

EXCLUSION = "transaction_id IS NULL OR transaction_id NOT LIKE %s"
# 带表别名 c. 的同一条件（列名前有别名，OR 之后重复）
EXCLUSION_C = "c.transaction_id IS NULL OR c.transaction_id NOT LIKE %s"


@contextlib.contextmanager
def _capture():
    with patch("model.computing_power_log.execute_query") as mock_query:
        mock_query.return_value = []
        yield mock_query


class TestTransferLogsExcluded(unittest.TestCase):
    def test_count_monthly_active_users(self):
        with _capture() as mock_query:
            ComputingPowerLogModel.count_monthly_active_users(2026, 12)

        sql = " ".join(mock_query.call_args[0][0].split())
        self.assertIn(EXCLUSION, sql)
        self.assertEqual(
            mock_query.call_args[0][1],
            ("2026-12-01", "2027-01-01", GROUP_ADMIN_TRANSFER_TXN_LIKE_PATTERN),
        )

    def test_daily_user_power_stats(self):
        with _capture() as mock_query:
            ComputingPowerLogModel.get_daily_user_power_stats("2026-12-01", "2026-12-18")

        sql = " ".join(mock_query.call_args[0][0].split())
        self.assertIn(EXCLUSION_C, sql)
        self.assertEqual(
            mock_query.call_args[0][1],
            (GROUP_ADMIN_TRANSFER_TXN_LIKE_PATTERN, "2026-12-01", "2026-12-18"),
        )

    def test_daily_user_power_stats_without_dates_still_binds_pattern(self):
        with _capture() as mock_query:
            ComputingPowerLogModel.get_daily_user_power_stats()

        self.assertEqual(mock_query.call_args[0][1], (GROUP_ADMIN_TRANSFER_TXN_LIKE_PATTERN,))

    def test_monthly_group_power_stats(self):
        with _capture() as mock_query:
            ComputingPowerLogModel.get_monthly_group_power_stats("2026-10", "2026-12")

        sql = " ".join(mock_query.call_args[0][0].split())
        self.assertIn(EXCLUSION_C, sql)
        self.assertEqual(
            mock_query.call_args[0][1],
            (GROUP_ADMIN_TRANSFER_TXN_LIKE_PATTERN, "2026-10", "2026-12"),
        )

    def test_monthly_group_power_stats_without_months_still_binds_pattern(self):
        with _capture() as mock_query:
            ComputingPowerLogModel.get_monthly_group_power_stats()

        self.assertEqual(mock_query.call_args[0][1], (GROUP_ADMIN_TRANSFER_TXN_LIKE_PATTERN,))

    def test_monthly_group_user_power_stats_keeps_param_order(self):
        with _capture() as mock_query:
            ComputingPowerLogModel.get_monthly_group_user_power_stats("2026-12", group_id=3)

        sql = " ".join(mock_query.call_args[0][0].split())
        self.assertIn(EXCLUSION_C, sql)
        self.assertEqual(
            mock_query.call_args[0][1],
            (GROUP_ADMIN_TRANSFER_TXN_LIKE_PATTERN, "2026-12", "2026-12", 3),
        )

    def test_monthly_group_user_power_stats_ungrouped_bucket(self):
        with _capture() as mock_query:
            ComputingPowerLogModel.get_monthly_group_user_power_stats("2026-12", group_id=None)

        sql = " ".join(mock_query.call_args[0][0].split())
        self.assertIn("u.group_id IS NULL", sql)
        self.assertEqual(
            mock_query.call_args[0][1],
            (GROUP_ADMIN_TRANSFER_TXN_LIKE_PATTERN, "2026-12", "2026-12"),
        )

    def test_exclusion_sits_in_left_join_on_clause_so_zero_usage_users_remain(self):
        with _capture() as mock_query:
            ComputingPowerLogModel.get_monthly_group_user_power_stats("2026-12", group_id=3)

        sql = " ".join(mock_query.call_args[0][0].split())
        on_clause_start = sql.index("LEFT JOIN computing_power_log c")
        where_start = sql.index("WHERE u.group_id")
        self.assertIn(EXCLUSION_C, sql[on_clause_start:where_start])


if __name__ == "__main__":
    unittest.main()
