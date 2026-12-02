"""
排队任务取消 S0 不变量——真实 MySQL 并发验证（L2 层）

设计文档 docs/video/queued_task_cancel_design.md §8 事故复盘：CAS 参数错序
事故单测全绿但真库全错。因此取消互斥的正确性必须在真实 MySQL（InnoDB
行锁）上验证，mock 单测只能防回归不能证正确。

覆盖（见 docs/video/queued_task_cancel_rebase_test_plan.md 不变量 I1-I4）：
  D 系列（顺序确定性）：谓词逻辑的确定性证明——取消先落库则闸门必 0 行、
    闸门先抢占则取消必 0 行（409）、终态不被过期/超限 FAILED 覆盖。
  R 系列（屏障竞态）：两个线程在同一行上同时发起条件 UPDATE，验证
    「每轮恰好一方成功」的行锁串行化（I1/I2 的竞争窗口实证）。
  I3 系列：退费幂等键（refund-{扣费流水}）DB 层防重复退费。
  C 系列（2026-12-02 调度旧快照修复）：调度循环的 QUEUED→PROCESSING 认领与退避
    写入带状态前置条件，认领后按主键重查。mock 单测只锁 SQL 文本，这里验证
    「状态不匹配 / 未到期命中 0 行」「相同 task_id 只更新目标 tasks.id」与并发认领互斥。

运行方式（独立库，不触碰 zjt 开发数据）：
  python -m pytest tests/integration/test_cancel_concurrency.py --basetemp=.pytest_tmp/integ -q
  环境变量 CANCEL_TEST_DB（默认 zjt_cancel_test）/ CANCEL_TEST_PORT（默认 13314）。
  MySQL 不可达时整体 skip（不阻塞 CI 单测）。
"""
import os
import sys
import threading
import unittest
from datetime import datetime, timedelta

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

# ---- 指向隔离测试库（必须在任何 model 导入前完成；池懒加载前重置）----
_TEST_PORT = int(os.environ.get("CANCEL_TEST_PORT", "13314"))
_TEST_DB = os.environ.get("CANCEL_TEST_DB", "zjt_cancel_test")

import model.database as _dbmod  # noqa: E402

_dbmod.DB_CONFIG.update(host="127.0.0.1", port=_TEST_PORT, user="root",
                        password="3bTgThWP2xeX", database=_TEST_DB)
_dbmod._pool = None  # 强制下次取池时按测试库配置重建


def _mysql_available() -> bool:
    try:
        import pymysql
        pymysql.connect(host="127.0.0.1", port=_TEST_PORT, user="root",
                        password="3bTgThWP2xeX", database=_TEST_DB, connect_timeout=3)
        return True
    except Exception:
        return False


MYSQL_UP = _mysql_available()
if not MYSQL_UP:
    raise unittest.SkipTest(
        f"MySQL 测试库不可达(port={_TEST_PORT}, db={_TEST_DB})，真库并发测试整体跳过")

from config.constant import (  # noqa: E402
    AI_TOOL_STATUS_PENDING, AI_TOOL_STATUS_PROCESSING, AI_TOOL_STATUS_FAILED,
    AI_TOOL_STATUS_SYNC_QUEUED, AI_TOOL_STATUS_WAITING_PARAM_PREPARE,
    AI_TOOL_STATUS_WAITING_BEFORE_FINISH, AI_TOOL_STATUS_DOWNLOADING,
    AI_TOOL_STATUS_CANCELLED, AI_TOOL_CANCELLABLE_STATUSES,
    AI_TOOL_ACTIVE_STATUSES,
    TASK_STATUS_QUEUED, TASK_STATUS_PROCESSING, TASK_STATUS_COMPLETED,
    TASK_STATUS_FAILED, TASK_STATUS_CANCELLED, TASK_STATUS_ACTIVE_STATUSES,
    TASK_TYPE_GENERATE_VIDEO, TASK_TYPE_COMPOSE_JOB,
    SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS,
)
from config.unified_config import DriverImplementationId  # noqa: E402
from model.ai_tools import AIToolsModel  # noqa: E402
from model.tasks import TasksModel  # noqa: E402
from model.database import execute_query, execute_update, execute_insert  # noqa: E402

_NEXT_ID = [None]

# 自托管队列（仙宫云 / AutoDL Pro）与普通队列（AutoDL.Art）各取一个参考生实现方
XGY_REF2V = DriverImplementationId.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1
AUTODL_ART_REF2V = DriverImplementationId.MINIMAX_H3_REFERENCE_AUTODL_V1
# ai_tools.implementation 列的默认值：项目里没有对应常量，调度按 falsy 判定「未分配」
UNASSIGNED_IMPLEMENTATION_ID = 0


def _next_id() -> int:
    """测试 id 从 MAX(id)+1 起跳，支持重复运行不撞主键。"""
    if _NEXT_ID[0] is None:
        rows = execute_query("SELECT COALESCE(MAX(id), 9000000) AS m FROM ai_tools",
                             fetch_one=True)
        _NEXT_ID[0] = int(rows["m"]) + 1
    _NEXT_ID[0] += 1
    return _NEXT_ID[0]


def _new_ai_tool(status=AI_TOOL_STATUS_PENDING, **fields) -> int:
    """在测试库插入一条 ai_tools 并返回 id（自增段避开开发数据）。"""
    row_id = _next_id()
    cols = {"id": row_id, "type": 5, "status": status, "prompt": "s0-test",
            "user_id": None, "create_time": datetime.now(), "update_time": datetime.now()}
    cols.update(fields)
    placeholders = ", ".join(["%s"] * len(cols))
    execute_update(
        f"INSERT INTO ai_tools ({', '.join(cols)}) VALUES ({placeholders})",
        tuple(cols.values()))
    return row_id


def _get_status(row_id: int):
    row = execute_query("SELECT status FROM ai_tools WHERE id = %s", (row_id,),
                        fetch_one=True)
    return row["status"] if row else None


def _cancel(row_id: int) -> int:
    """取消侧条件更新（与 server.py cancel 接口同一原语）。"""
    return AIToolsModel.transition_status(
        row_id, list(AI_TOOL_CANCELLABLE_STATUSES), AI_TOOL_STATUS_CANCELLED,
        message="任务已被用户取消", completed_time=datetime.now())


def _gate(row_id: int, frm, to) -> int:
    """调度器侧提交闸门（与 visual_task 三处闸门同一原语）。"""
    return AIToolsModel.transition_status(row_id, [frm], to)


def _new_task_row(task_id: int, *, task_type=TASK_TYPE_GENERATE_VIDEO,
                  status=TASK_STATUS_QUEUED, next_trigger=None, try_count=0) -> int:
    """在测试库插入一条 tasks 行并返回主键；默认已到期（数据库时钟 NOW()）。"""
    if next_trigger is None:
        next_trigger = datetime.now() - timedelta(seconds=1)
    return execute_insert(
        "INSERT INTO tasks (task_type, task_id, status, next_trigger, try_count) "
        "VALUES (%s, %s, %s, %s, %s)",
        (task_type, task_id, status, next_trigger, try_count))


def _task_row(record_id: int):
    row = execute_query(
        "SELECT status, try_count, next_trigger FROM tasks WHERE id = %s",
        (record_id,), fetch_one=True)
    return row


def _claim_due_queued(record_id: int) -> int:
    """调度循环 QUEUED→PROCESSING 认领（与 visual_task 同一原语）。"""
    return TasksModel.update(
        record_id, status=TASK_STATUS_PROCESSING,
        expected_statuses=(TASK_STATUS_QUEUED,), due_only=True,
    )


def _set_task(record_id: int, **fields) -> int:
    """无条件直改 tasks 行，模拟另一轮调度 / 取消接口的落库。"""
    assignments = ", ".join(f"{name} = %s" for name in fields)
    return execute_update(
        f"UPDATE tasks SET {assignments} WHERE id = %s",
        tuple(fields.values()) + (record_id,))


class TestSequentialDeterminism(unittest.TestCase):
    """D 系列：谓词逻辑确定性（§8 参数错序事故的真库复现防线——
    该事故下 D1/D2 的行永远不会翻转，测试立即失败）。"""

    def test_d1_cancel_first_then_submit_gate_never_wins(self):
        """I1：取消先落库 → 主提交闸门 0→1 必 0 行，任务停在 CANCELLED。"""
        rid = _new_ai_tool(AI_TOOL_STATUS_PENDING)
        self.assertEqual(_cancel(rid), 1)
        self.assertEqual(_gate(rid, AI_TOOL_STATUS_PENDING, AI_TOOL_STATUS_PROCESSING), 0)
        self.assertEqual(_get_status(rid), AI_TOOL_STATUS_CANCELLED)

    def test_d2_gate_first_then_cancel_rejected(self):
        """I2：闸门先抢占 PROCESSING → 取消必 0 行（接口 409，不退费）。"""
        rid = _new_ai_tool(AI_TOOL_STATUS_PENDING)
        self.assertEqual(_gate(rid, AI_TOOL_STATUS_PENDING, AI_TOOL_STATUS_PROCESSING), 1)
        self.assertEqual(_cancel(rid), 0)
        self.assertEqual(_get_status(rid), AI_TOOL_STATUS_PROCESSING)

    def test_d3_cancel_during_param_prepare_blocks_completion(self):
        """预处理中取消（4 可取消）→ 完成推进 4→0 必 0 行，不复活。"""
        rid = _new_ai_tool(AI_TOOL_STATUS_WAITING_PARAM_PREPARE)
        self.assertEqual(_cancel(rid), 1)
        self.assertEqual(_gate(rid, AI_TOOL_STATUS_WAITING_PARAM_PREPARE, AI_TOOL_STATUS_PENDING), 0)
        self.assertEqual(_get_status(rid), AI_TOOL_STATUS_CANCELLED)

    def test_d4_cancel_in_sync_pool_blocks_worker_gate(self):
        """同步池排队中取消（3 可取消）→ worker 闸门 3→1 必 0 行，不调上游。"""
        rid = _new_ai_tool(AI_TOOL_STATUS_SYNC_QUEUED)
        self.assertEqual(_cancel(rid), 1)
        self.assertEqual(_gate(rid, AI_TOOL_STATUS_SYNC_QUEUED, AI_TOOL_STATUS_PROCESSING), 0)
        self.assertEqual(_get_status(rid), AI_TOOL_STATUS_CANCELLED)

    def test_d5_double_cancel_only_first_wins(self):
        """I3 前置：重复取消只有第一次 affected=1（第二次 409，不会二次退费）。"""
        rid = _new_ai_tool(AI_TOOL_STATUS_PENDING)
        self.assertEqual(_cancel(rid), 1)
        self.assertEqual(_cancel(rid), 0)

    def test_d6_terminal_cancel_not_overwritten_by_failure_writes(self):
        """C6/I4：过期/超限写 FAILED（条件更新 ACTIVE 集合）不覆盖 CANCELLED。"""
        rid = _new_ai_tool(AI_TOOL_STATUS_CANCELLED)
        affected = AIToolsModel.transition_status(
            rid, list(AI_TOOL_ACTIVE_STATUSES), AI_TOOL_STATUS_FAILED,
            message="任务已过期", completed_time=datetime.now())
        self.assertEqual(affected, 0)
        self.assertEqual(_get_status(rid), AI_TOOL_STATUS_CANCELLED)

    def test_d7_downloading_and_before_finish_not_cancellable(self):
        """设计内：DOWNLOADING / WAITING_BEFORE_FINISH 不可取消（上游成本已发生）。"""
        rid1 = _new_ai_tool(AI_TOOL_STATUS_DOWNLOADING)
        self.assertEqual(_cancel(rid1), 0)
        self.assertEqual(_get_status(rid1), AI_TOOL_STATUS_DOWNLOADING)
        rid2 = _new_ai_tool(AI_TOOL_STATUS_WAITING_BEFORE_FINISH)
        self.assertEqual(_cancel(rid2), 0)

    def test_d7b_active_status_failure_write_still_works(self):
        """对照：同一条件更新对 PROCESSING 行正常生效（防止 D6 假阳性——
        谓词写错成恒 0 行时 D6 也会通过）。"""
        rid = _new_ai_tool(AI_TOOL_STATUS_PROCESSING)
        affected = AIToolsModel.transition_status(
            rid, list(AI_TOOL_ACTIVE_STATUSES), AI_TOOL_STATUS_FAILED,
            message="任务已过期", completed_time=datetime.now())
        self.assertEqual(affected, 1)
        self.assertEqual(_get_status(rid), AI_TOOL_STATUS_FAILED)


class TestBarrierRaces(unittest.TestCase):
    """R 系列：屏障同步并发竞争，实证 InnoDB 行锁串行化「恰好一方成功」。

    每轮两个线程在 threading.Barrier 处对齐后同时发起 UPDATE；execute_update
    借独立池连接执行（与线上「取消接口线程 vs 调度器线程」同构）。
    """

    ROUNDS = 100

    def setUp(self):
        self._task_rows = []

    def tearDown(self):
        # tasks 行必须清理：留下到期的 generate_video 排队/处理中行，拿测试库起应用时
        # 会被真实调度器拾取。ai_tools 行沿用 _next_id 起跳式容忍残留的既有约定。
        if self._task_rows:
            execute_update(
                f"DELETE FROM tasks WHERE id IN ({','.join(['%s'] * len(self._task_rows))})",
                tuple(self._task_rows))

    def _race(self, ops):
        """ops: [(fn) -> affected, ...]；返回各线程 affected 与最终状态。"""
        return self._race_on(_new_ai_tool(AI_TOOL_STATUS_PENDING), ops, _get_status)

    def _race_on(self, target_id, ops, read_status):
        """屏障同步：对同一目标行（ai_tools 或 tasks）同时发起条件更新。"""
        n = len(ops)
        barrier = threading.Barrier(n)
        results = [None] * n
        errors = []

        def runner(i, fn):
            try:
                barrier.wait(timeout=10)
                results[i] = fn(target_id)
            except Exception as e:  # noqa: BLE001
                errors.append((i, repr(e)))

        threads = [threading.Thread(target=runner, args=(i, fn)) for i, fn in enumerate(ops)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertFalse(errors, f"竞态线程异常: {errors}")
        self.assertTrue(all(t.is_alive() is False for t in threads), "线程未退出（疑似死锁）")
        return target_id, results, read_status(target_id)

    def test_r1_cancel_vs_main_submit_gate(self):
        """I1/I2 核心：取消 vs 0→1 主提交，每轮恰好一方成功。"""
        cancel_won = gate_won = 0
        for _ in range(self.ROUNDS):
            rid, (c, g), final = self._race([
                _cancel,
                lambda r: _gate(r, AI_TOOL_STATUS_PENDING, AI_TOOL_STATUS_PROCESSING),
            ])
            self.assertTrue((c == 1) ^ (g == 1),
                            f"互斥被破坏: cancel={c} gate={g} final={final}")
            self.assertIn(final, (AI_TOOL_STATUS_CANCELLED, AI_TOOL_STATUS_PROCESSING))
            if c == 1:
                cancel_won += 1
                self.assertEqual(final, AI_TOOL_STATUS_CANCELLED)
            else:
                gate_won += 1
                self.assertEqual(final, AI_TOOL_STATUS_PROCESSING)
        # 两侧都应至少赢过（证明竞争真实发生而非调度总是串行同序）
        self.assertGreater(cancel_won, 0, "100 轮取消侧全败，竞争可能未真实发生")
        self.assertGreater(gate_won, 0, "100 轮闸门侧全败，竞争可能未真实发生")

    def test_r2_cancel_vs_sync_pool_enqueue(self):
        """0→3 与取消的目标状态重叠（3 仍可取消），合法结局：
        仅取消赢（未入池）/ 仅闸门赢（入池后取消 409）/ 双赢（入池后被取消）。
        S0 不变量：凡最终 CANCELLED，worker 闸门 3→1 必 0 行（绝不调上游）。"""
        both_won = 0
        for _ in range(self.ROUNDS):
            rid, (c, g), final = self._race([
                _cancel,
                lambda r: _gate(r, AI_TOOL_STATUS_PENDING, AI_TOOL_STATUS_SYNC_QUEUED),
            ])
            self.assertFalse(c == 0 and g == 0, "双方全败：竞争逻辑异常")
            if c == 1:
                self.assertEqual(final, AI_TOOL_STATUS_CANCELLED)
                # 取消终态下 worker 闸门必失败 → 上游绝不被调用（I1）
                self.assertEqual(
                    _gate(rid, AI_TOOL_STATUS_SYNC_QUEUED, AI_TOOL_STATUS_PROCESSING), 0)
                both_won += g == 1
            else:
                self.assertEqual(final, AI_TOOL_STATUS_SYNC_QUEUED)
                self.assertEqual(g, 1)
        self.assertGreater(both_won, 0, "未观测到「入池后被取消」时序，覆盖不足")

    def test_r3_cancel_vs_param_prepare(self):
        """同 R2 语义：凡最终 CANCELLED，完成推进 4→0 必 0 行（不复活重提交）。"""
        both_won = 0
        for _ in range(self.ROUNDS):
            rid, (c, g), final = self._race([
                _cancel,
                lambda r: _gate(r, AI_TOOL_STATUS_PENDING, AI_TOOL_STATUS_WAITING_PARAM_PREPARE),
            ])
            self.assertFalse(c == 0 and g == 0)
            if c == 1:
                self.assertEqual(final, AI_TOOL_STATUS_CANCELLED)
                self.assertEqual(
                    _gate(rid, AI_TOOL_STATUS_WAITING_PARAM_PREPARE, AI_TOOL_STATUS_PENDING), 0)
                both_won += g == 1
            else:
                self.assertEqual(final, AI_TOOL_STATUS_WAITING_PARAM_PREPARE)
                self.assertEqual(g, 1)
        self.assertGreater(both_won, 0, "未观测到「进入预处理后被取消」时序，覆盖不足")

    def test_r4_concurrent_double_cancel_exactly_one_refund_path(self):
        """I3：并发双取消，恰好一个 affected=1（只有胜者会走退费分支）。"""
        for _ in range(self.ROUNDS):
            rid, (c1, c2), final = self._race([_cancel, _cancel])
            self.assertEqual(c1 + c2, 1, f"双取消互斥破坏: {c1}+{c2}")
            self.assertEqual(final, AI_TOOL_STATUS_CANCELLED)

    def test_r5_overlapping_rounds_claim_same_queued_row_exactly_once(self):
        """两个重叠的调度轮次同时对同一到期的排队行做 QUEUED→PROCESSING 认领：
        每轮恰好一方命中，最终处理中——条件更新是进程内认领之外的最后一道闸。"""
        for _ in range(self.ROUNDS):
            task_id = _new_ai_tool(AI_TOOL_STATUS_PENDING)
            record_id = _new_task_row(task_id)
            self._task_rows.append(record_id)
            _, (a, b), final = self._race_on(
                record_id, [_claim_due_queued, _claim_due_queued], _task_row)
            self.assertEqual(a + b, 1, f"认领互斥破坏: {a}+{b} final={final}")
            self.assertEqual(final["status"], TASK_STATUS_PROCESSING)


class TestRefundIdempotency(unittest.TestCase):
    """I3：退费幂等键 DB 层验证（不触发真实 perseids 退款 HTTP）。"""

    def test_refund_key_format_and_guard(self):
        import uuid
        from utils.computing_power import build_refund_transaction_id, is_already_refunded
        from model.computing_power_log import ComputingPowerLogModel

        txn = f"s0-charge-{uuid.uuid4().hex[:10]}"
        rid = _new_ai_tool(AI_TOOL_STATUS_PENDING, transaction_id=txn, user_id=424242)
        tool = AIToolsModel.get_by_id(rid)
        self.assertEqual(build_refund_transaction_id(tool), f"refund-{txn}")

        # 未退费 → 守卫放行
        self.assertFalse(is_already_refunded(tool))
        # 写入退费流水（模拟 perseids 落库）→ 守卫拦截二次退费
        execute_update(
            "INSERT INTO computing_power_log (transaction_id, user_id, computing_power, "
            "behavior, message, created_at) VALUES (%s, %s, %s, %s, %s, %s)",
            (f"refund-{txn}", 424242, -10, 2, "用户取消排队任务", datetime.now()))
        self.assertTrue(is_already_refunded(tool))
        self.assertTrue(ComputingPowerLogModel.check_transaction_exists(f"refund-{txn}"))

    def test_cancelled_then_refunded_task_never_resurrects(self):
        """I1+I3 组合：取消退费后的任务，任何闸门/失败写入都无法复活。"""
        rid = _new_ai_tool(AI_TOOL_STATUS_PENDING, transaction_id="s0-charge-txn-002")
        self.assertEqual(_cancel(rid), 1)
        self.assertEqual(
            _gate(rid, AI_TOOL_STATUS_PENDING, AI_TOOL_STATUS_PROCESSING), 0)
        self.assertEqual(
            AIToolsModel.transition_status(
                rid, list(AI_TOOL_ACTIVE_STATUSES), AI_TOOL_STATUS_FAILED,
                message="任务已过期", completed_time=datetime.now()), 0)
        self.assertEqual(_get_status(rid), AI_TOOL_STATUS_CANCELLED)


class TestTasksTableConvergence(unittest.TestCase):
    """I4：ai_tools 权威迁移后 tasks 表同步（调度器查询依据），取消后不再拾取。"""

    def test_cancelled_task_not_picked_by_scheduler_query(self):
        from model.tasks import TasksModel
        rid = _new_ai_tool(AI_TOOL_STATUS_PENDING)
        execute_update(
            "INSERT INTO tasks (task_type, task_id, status, next_trigger) "
            "VALUES (%s, %s, %s, %s)",
            (2, rid, 0, datetime.now() - timedelta(seconds=1)))
        self.assertEqual(_cancel(rid), 1)
        # 模拟取消接口对 tasks 的同步写
        TasksModel.update_by_task_id(rid, status=-2)
        pending = TasksModel.list_by_type_and_status(
            TASK_TYPE_GENERATE_VIDEO, status_list=[TASK_STATUS_QUEUED, TASK_STATUS_PROCESSING])
        self.assertNotIn(rid, [t.task_id for t in pending],
                         "CANCELLED 任务仍会被调度器拾取")


class TestSchedulerConditionalWrites(unittest.TestCase):
    """C 系列：调度循环的认领 / 退避 / 终态补齐条件写入与按主键重查（真实 MySQL）。

    对应 task/visual_task.py:process_task_with_retry（2026-12-02 旧快照覆盖终态修复）。
    本类创建的 ai_tools / tasks 行在 tearDown 中删除，避免留下会被调度器拾取的
    generate_video 排队行。
    """

    HOSTED = SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS

    def setUp(self):
        self._task_rows = []
        self._ai_tools = []

    def tearDown(self):
        if self._task_rows:
            execute_update(
                f"DELETE FROM tasks WHERE id IN ({','.join(['%s'] * len(self._task_rows))})",
                tuple(self._task_rows))
        if self._ai_tools:
            execute_update(
                f"DELETE FROM ai_tools WHERE id IN ({','.join(['%s'] * len(self._ai_tools))})",
                tuple(self._ai_tools))

    def _new(self, *, implementation=XGY_REF2V, **task_fields):
        """建一对 ai_tools(PENDING) + tasks 行，返回 (ai_tools.id, tasks.id)。"""
        task_id = _new_ai_tool(AI_TOOL_STATUS_PENDING, implementation=implementation)
        self._ai_tools.append(task_id)
        record_id = _new_task_row(task_id, **task_fields)
        self._task_rows.append(record_id)
        return task_id, record_id

    def _refresh_ids(self, record_id, **routing):
        """调度循环认领后的按主键重查（同一原语），返回命中的 tasks.id 列表。"""
        rows = TasksModel.list_by_type_and_status(
            TASK_TYPE_GENERATE_VIDEO,
            status_list=[TASK_STATUS_QUEUED, TASK_STATUS_PROCESSING],
            record_id=record_id, **routing)
        return [row.id for row in rows]

    def test_claim_hits_due_queued_row_then_misses(self):
        _task_id, record_id = self._new()
        self.assertEqual(_claim_due_queued(record_id), 1)
        self.assertEqual(_task_row(record_id)["status"], TASK_STATUS_PROCESSING)
        # 已不是排队：再次认领 0 行（同一行不会被认领两次）
        self.assertEqual(_claim_due_queued(record_id), 0)

    def test_claim_misses_cancelled_row(self):
        """取消先落库（ai_tools CAS 成功后同步 tasks）→ 认领必 0 行，终态不被覆盖。"""
        task_id, record_id = self._new()
        self.assertEqual(_cancel(task_id), 1)
        TasksModel.update_by_task_id(task_id, status=TASK_STATUS_CANCELLED)
        self.assertEqual(_claim_due_queued(record_id), 0)
        self.assertEqual(_task_row(record_id)["status"], TASK_STATUS_CANCELLED)

    def test_claim_misses_completed_row_and_keeps_counters(self):
        """旧快照事故：行已被后续轮次写成完成 → 较早一轮的认领 0 行，计数与触发时间原样。"""
        _task_id, record_id = self._new()
        # DATETIME(0) 对带微秒的值四舍五入，写入前先截到秒，读回才能逐字段比对
        finished = (datetime.now() - timedelta(seconds=3)).replace(microsecond=0)
        _set_task(record_id, status=TASK_STATUS_COMPLETED, try_count=7, next_trigger=finished)
        self.assertEqual(_claim_due_queued(record_id), 0)
        row = _task_row(record_id)
        self.assertEqual(row["status"], TASK_STATUS_COMPLETED)
        self.assertEqual(row["try_count"], 7)
        self.assertEqual(row["next_trigger"], finished)

    def test_due_only_skips_future_trigger(self):
        _task_id, record_id = self._new(
            next_trigger=datetime.now() + timedelta(seconds=120))
        self.assertEqual(_claim_due_queued(record_id), 0)
        self.assertEqual(_task_row(record_id)["status"], TASK_STATUS_QUEUED)
        # 对照：去掉到期条件后同一行可写，证明 0 行来自到期条件而非谓词写错
        self.assertEqual(TasksModel.update(
            record_id, status=TASK_STATUS_PROCESSING,
            expected_statuses=(TASK_STATUS_QUEUED,)), 1)

    def test_backoff_write_allows_queued_and_processing_only(self):
        _task_id, record_id = self._new(try_count=3)
        backoff = datetime.now() + timedelta(seconds=30)

        def write_backoff(new_try_count):
            return TasksModel.update(
                record_id, try_count=new_try_count, next_trigger=backoff,
                expected_statuses=(TASK_STATUS_QUEUED, TASK_STATUS_PROCESSING), due_only=True)

        # 排队态允许退避（同步任务入池失败会回到 QUEUED 并返回 False）
        self.assertEqual(write_backoff(4), 1)
        self.assertEqual(_task_row(record_id)["try_count"], 4)
        _set_task(record_id, status=TASK_STATUS_PROCESSING, next_trigger=datetime.now() - timedelta(seconds=1))
        self.assertEqual(write_backoff(5), 1)
        # 终态：退避 0 行，计数保持
        _set_task(record_id, status=TASK_STATUS_COMPLETED, next_trigger=datetime.now() - timedelta(seconds=1))
        self.assertEqual(write_backoff(6), 0)
        self.assertEqual(_task_row(record_id)["try_count"], 5)
        # 未到期：0 行
        _set_task(record_id, status=TASK_STATUS_PROCESSING,
                  next_trigger=datetime.now() + timedelta(seconds=60))
        self.assertEqual(write_backoff(7), 0)
        self.assertEqual(_task_row(record_id)["try_count"], 5)

    def test_terminal_backfill_requires_active_status(self):
        """终态补齐以活跃状态集合为前置条件：已终态的行不会被另一种终态回写。"""
        _task_id, record_id = self._new()
        self.assertEqual(TasksModel.update(
            record_id, status=TASK_STATUS_COMPLETED,
            expected_statuses=TASK_STATUS_ACTIVE_STATUSES), 1)
        self.assertEqual(TasksModel.update(
            record_id, status=TASK_STATUS_FAILED,
            expected_statuses=TASK_STATUS_ACTIVE_STATUSES), 0)
        self.assertEqual(_task_row(record_id)["status"], TASK_STATUS_COMPLETED)
        # 显式空集合：0 行且不报错
        self.assertEqual(TasksModel.update(
            record_id, status=TASK_STATUS_FAILED, expected_statuses=()), 0)

    def test_primary_key_update_leaves_colliding_task_id_alone(self):
        """tasks 表混存多种业务行：generate_video 与 compose_job 的 task_id 数值重合时，
        按主键的认领只改目标行；按 task_id 的旧写法会同时改两行。"""
        task_id, video_row = self._new()
        other_row = _new_task_row(task_id, task_type=TASK_TYPE_COMPOSE_JOB)
        self._task_rows.append(other_row)

        self.assertEqual(_claim_due_queued(video_row), 1)
        self.assertEqual(_task_row(video_row)["status"], TASK_STATUS_PROCESSING)
        self.assertEqual(_task_row(other_row)["status"], TASK_STATUS_QUEUED)

        self.assertEqual(
            TasksModel.update_by_task_id(task_id, status=TASK_STATUS_FAILED), 2)
        self.assertEqual(_task_row(other_row)["status"], TASK_STATUS_FAILED)

    def test_refresh_by_record_id_follows_status_trigger_and_implementation(self):
        """认领后重查沿用候选查询的全部条件：类型、活跃状态、到期、实现方分流。"""
        task_id, record_id = self._new(implementation=XGY_REF2V)
        same_task_id_other_type = _new_task_row(task_id, task_type=TASK_TYPE_COMPOSE_JOB)
        self._task_rows.append(same_task_id_other_type)

        # 自托管队列（generate_video_xgy）命中；相同 task_id 的另一业务行不命中
        self.assertEqual(self._refresh_ids(record_id, implementation_id=self.HOSTED), [record_id])
        self.assertEqual(
            self._refresh_ids(same_task_id_other_type, implementation_id=self.HOSTED), [])
        # 不存在的主键
        self.assertEqual(self._refresh_ids(0, implementation_id=self.HOSTED), [])

        # 取消 → 不命中
        _set_task(record_id, status=TASK_STATUS_CANCELLED)
        self.assertEqual(self._refresh_ids(record_id, implementation_id=self.HOSTED), [])

        # 重新排队到未来 → 不命中；到期 → 命中
        _set_task(record_id, status=TASK_STATUS_QUEUED,
                  next_trigger=datetime.now() + timedelta(seconds=120))
        self.assertEqual(self._refresh_ids(record_id, implementation_id=self.HOSTED), [])
        _set_task(record_id, next_trigger=datetime.now() - timedelta(seconds=1))
        self.assertEqual(self._refresh_ids(record_id, implementation_id=self.HOSTED), [record_id])

        # 切到另一条实现方队列（AutoDL.Art 参考生属普通 generate_video 队列）→ 自托管队列不再命中
        execute_update("UPDATE ai_tools SET implementation = %s WHERE id = %s",
                       (AUTODL_ART_REF2V, task_id))
        self.assertEqual(self._refresh_ids(record_id, implementation_id=self.HOSTED), [])
        self.assertEqual(
            self._refresh_ids(record_id, exclude_implementation_id=self.HOSTED), [record_id])

        # 未分配（列默认值）同样留在普通队列
        execute_update("UPDATE ai_tools SET implementation = %s WHERE id = %s",
                       (UNASSIGNED_IMPLEMENTATION_ID, task_id))
        self.assertEqual(self._refresh_ids(record_id, implementation_id=self.HOSTED), [])
        self.assertEqual(
            self._refresh_ids(record_id, exclude_implementation_id=self.HOSTED), [record_id])

        # 候选查询（不带 record_id）仍返回整条队列，且同一 task_id 的另一业务行不在其中
        queue_ids = [
            row.id for row in TasksModel.list_by_type_and_status(
                TASK_TYPE_GENERATE_VIDEO, status_list=[TASK_STATUS_QUEUED, TASK_STATUS_PROCESSING],
                exclude_implementation_id=self.HOSTED)
        ]
        self.assertIn(record_id, queue_ids)
        self.assertNotIn(same_task_id_other_type, queue_ids)


if __name__ == "__main__":
    unittest.main()
