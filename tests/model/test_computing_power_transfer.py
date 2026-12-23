"""ComputingPowerModel.transfer_between_users（分组管理员转移算力）。

覆盖：成功路径的 SQL 顺序与加锁顺序、余额不足不写、幂等重放不写、
并发重复由唯一索引兜底归一为「已处理」、非法入参不进事务。
"""
import contextlib
import unittest
from unittest.mock import patch

import pymysql

from model import computing_power as cp
from model.computing_power import (
    TRANSFER_ALREADY_PROCESSED_MESSAGE,
    ComputingPowerModel,
    _is_duplicate_transaction_error,
)

DUPLICATE_TXN_ERROR = pymysql.err.IntegrityError(
    1062, "Duplicate entry 'gat_abc:out' for key 'computing_power_log.uk_transaction_id'"
)
OTHER_INTEGRITY_ERROR = pymysql.err.IntegrityError(
    1062, "Duplicate entry '3' for key 'computing_power.user_id'"
)


class _TxnRecorder:
    """替换 model/computing_power 的事务工具，按余额脚本返回行锁查询结果。"""

    def __init__(self, *, balances=None, existing_log=None, insert_error=None):
        self.calls = []
        self.commits = 0
        self.balances = balances or {}
        self.existing_log = existing_log
        self.insert_error = insert_error

    @contextlib.contextmanager
    def transaction(self):
        self.calls.append(("begin", None, None))
        yield object()
        self.calls.append(("commit", None, None))
        self.commits += 1

    def query(self, conn, sql, params=None, fetch_one=False):
        normalized = " ".join(sql.split())
        self.calls.append(("query", normalized, params))
        if "FROM computing_power_log" in sql:
            return self.existing_log
        if "FOR UPDATE" in sql:
            return [
                {"user_id": uid, "computing_power": self.balances[uid]}
                for uid in params if uid in self.balances
            ]
        return None

    def update(self, conn, sql, params=None):
        self.calls.append(("update", " ".join(sql.split()), params))
        return 1

    def insert(self, conn, sql, params=None):
        self.calls.append(("insert", " ".join(sql.split()), params))
        if self.insert_error is not None:
            raise self.insert_error
        return 1

    def kinds(self):
        return [kind for kind, _, _ in self.calls]

    def __enter__(self):
        self._patcher = patch.multiple(
            cp,
            transaction=self.transaction,
            execute_query_in_transaction=self.query,
            execute_update_in_transaction=self.update,
            execute_insert_in_transaction=self.insert,
        )
        self._patcher.start()
        return self

    def __exit__(self, *exc_info):
        self._patcher.stop()
        return False


def _transfer(**overrides):
    kwargs = dict(
        from_user_id=20, to_user_id=3, amount=50, transaction_id="gat_abc",
        message="分组管理员转移算力", from_note="转给 小美", to_note="来自分组管理员 组长",
    )
    kwargs.update(overrides)
    return ComputingPowerModel.transfer_between_users(**kwargs)


class TestTransferSuccess(unittest.TestCase):
    def test_debits_and_credits_in_one_transaction_with_ordered_locks(self):
        # 转出方 id(20) 大于接收方 id(3)：加锁仍按 user_id 升序
        rec = _TxnRecorder(balances={20: 100, 3: 7})

        with rec:
            result = _transfer()

        self.assertTrue(result["success"])
        self.assertFalse(result["already_processed"])
        self.assertEqual(result["data"], {
            "amount": 50, "from_before": 100, "from_after": 50,
            "to_before": 7, "to_after": 57,
        })
        self.assertEqual(rec.kinds(), [
            "begin", "query", "update", "update", "query", "update", "update",
            "insert", "insert", "commit",
        ])
        self.assertIn("FROM computing_power_log WHERE transaction_id = %s", rec.calls[1][1])
        self.assertEqual(rec.calls[1][2], ("gat_abc:out",))
        # 先确保双方都有算力行（upsert），顺序 3 → 20
        self.assertEqual((rec.calls[2][2], rec.calls[3][2]), ((3,), (20,)))
        self.assertIn("ON DUPLICATE KEY UPDATE", rec.calls[2][1])
        # 当前读取余额
        self.assertIn("FOR UPDATE", rec.calls[4][1])
        self.assertEqual(sorted(rec.calls[4][2]), [3, 20])
        # 扣减转出方、到账接收方
        self.assertEqual(rec.calls[5][2], (50, 20))
        self.assertEqual(rec.calls[6][2], (57, 3))

    def test_writes_two_logs_sharing_transaction_id(self):
        rec = _TxnRecorder(balances={20: 100, 3: 7})

        with rec:
            _transfer()

        out_log, in_log = rec.calls[7], rec.calls[8]
        self.assertEqual(out_log[2], (20, "deduct", 50, 100, 50,
                                      "分组管理员转移算力", "转给 小美", "gat_abc:out"))
        self.assertEqual(in_log[2], (3, "increase", 50, 7, 57,
                                     "分组管理员转移算力", "来自分组管理员 组长", "gat_abc:in"))

    def test_full_amount_transfers_to_recipient_without_existing_row(self):
        rec = _TxnRecorder(balances={20: 100})

        with rec:
            result = _transfer(amount=100)

        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["from_after"], 0)
        self.assertEqual(result["data"]["to_before"], 0)
        self.assertEqual(result["data"]["to_after"], 100)


class TestTransferRejections(unittest.TestCase):
    def test_insufficient_balance_writes_nothing(self):
        rec = _TxnRecorder(balances={20: 10, 3: 0})

        with rec:
            result = _transfer(amount=50)

        self.assertFalse(result["success"])
        self.assertIn("算力不足", result["message"])
        self.assertFalse(result["already_processed"])
        self.assertNotIn("insert", rec.kinds())
        balance_updates = [c for c in rec.calls if c[0] == "update" and c[1].startswith("UPDATE computing_power SET computing_power")]
        self.assertEqual(balance_updates, [])

    def test_replayed_transaction_is_already_processed(self):
        rec = _TxnRecorder(balances={20: 100, 3: 7}, existing_log={"id": 1})

        with rec:
            result = _transfer()

        self.assertFalse(result["success"])
        self.assertTrue(result["already_processed"])
        self.assertEqual(result["message"], TRANSFER_ALREADY_PROCESSED_MESSAGE)
        # 只有幂等预检这一条查询，没有任何写入
        self.assertEqual(rec.kinds(), ["begin", "query", "commit"])

    def test_invalid_amount_does_not_open_transaction(self):
        rec = _TxnRecorder()

        with rec:
            result = _transfer(amount=0)

        self.assertFalse(result["success"])
        self.assertEqual(rec.calls, [])

    def test_same_user_does_not_open_transaction(self):
        rec = _TxnRecorder()

        with rec:
            result = _transfer(to_user_id=20)

        self.assertFalse(result["success"])
        self.assertEqual(rec.calls, [])


class TestTransferRaceOnUniqueIndex(unittest.TestCase):
    def test_concurrent_duplicate_is_normalized_to_already_processed(self):
        rec = _TxnRecorder(balances={20: 100, 3: 7}, insert_error=DUPLICATE_TXN_ERROR)

        with rec:
            result = _transfer()

        self.assertFalse(result["success"])
        self.assertTrue(result["already_processed"])
        # 事务已回滚（未提交）
        self.assertEqual(rec.commits, 0)

    def test_other_integrity_errors_are_reraised(self):
        rec = _TxnRecorder(balances={20: 100, 3: 7}, insert_error=OTHER_INTEGRITY_ERROR)

        with rec, self.assertRaises(pymysql.err.IntegrityError):
            _transfer()

        self.assertEqual(rec.commits, 0)

    def test_duplicate_detector(self):
        self.assertTrue(_is_duplicate_transaction_error(DUPLICATE_TXN_ERROR))
        self.assertFalse(_is_duplicate_transaction_error(OTHER_INTEGRITY_ERROR))
        self.assertFalse(_is_duplicate_transaction_error(ValueError("transaction_id")))


if __name__ == "__main__":
    unittest.main()
