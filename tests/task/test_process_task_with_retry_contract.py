"""调度循环 process_task_with_retry 的返回值五态契约回归测试。

背景（fix 36b927be「修复失败任务被统计为成功」）：处理函数返回值由
True/False 二分演进为 SUCCESS/FAILED/IN_FLIGHT/True/False 五态。此前
FAILED 被计入 success_count，且对已被失败处理器落成终态的任务虚增
try_count、打 RETRY_SCHEDULED 假重试日志。既有测试只覆盖各处理函数
「返回什么」，本文件守护调度循环「如何消费」这些值：

- SUCCESS / True(遗留) → 计入 success_count，不安排重试
- FAILED  → 终态失败，不计成功、不退避、不增 try_count
- IN_FLIGHT → 在途，不动 try_count（处理函数自己维护 next_trigger）
- False/None → transient，try_count+1 + 退避 + RETRY_SCHEDULED 日志
  （且轮询中 vs 真失败文案区分）
- False/None 但 ai_tools 已终态 → 只补齐调度表，不涨 try_count、不记重试

2026-12 旧快照覆盖终态事故后，调度循环以「认领后按主键重查 + 条件写入」
处理任务，本文件同时锁住退避 / 异常 / RunningHub 槽位几条路径的收敛口径。
数据库与上游用 tests/base/scheduler_fake_store.py 的内存替身。
"""

from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest

from config.constant import RUNNINGHUB_SLOT_FULL_RETRY_DELAY_SECONDS, TASK_TYPE_GENERATE_VIDEO
from config.unified_config import DriverImplementationId
from model.ai_tools_log import AIToolsLogEvent
from model.implementation_attempts import ImplementationAttemptModel
from model.runninghub_slots import RunningHubSlot
from task import visual_task
from tests.base.scheduler_fake_store import DEFAULT_USER_ID, SchedulerFakeStore
from utils import computing_power

TID = "t-contract-1"  # ai_tools.id 用字符串，强调调度写入按 tasks.id 主键而非 task_id
RID = 101
ACTIVE = tuple(visual_task.TASK_STATUS_ACTIVE_STATUSES)
# 自托管队列成员（仙宫云参考生），用于带实现方分流的调度循环
XGY_REF2V = DriverImplementationId.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1


def _setup(monkeypatch, result_value, *, ai_status=None, project_id="p1", try_count=0,
           task_status=visual_task.TASK_STATUS_PROCESSING, implementation=None):
    """搭好调度循环最小环境，返回 (store, process_func)。"""
    store = SchedulerFakeStore()
    store.add_task(RID, TID, task_status=task_status, ai_status=ai_status,
                   project_id=project_id, try_count=try_count,
                   implementation=implementation)
    store.install(monkeypatch, visual_task)

    def process_func(_task):
        return result_value

    return store, process_func


def _retry_logs(store):
    return [kw.get("message", "") for kw in store.log_events(TID, AIToolsLogEvent.RETRY_SCHEDULED)]


def _retry_writes(store):
    """退避写入 = 带 try_count 的条件更新，返回 (fields, expected_statuses, due_only, affected)。"""
    return [u for u in store.updates if "try_count" in u[1]]


def _as_runninghub(monkeypatch):
    """把任务判成 RunningHub（实现方级判定在循环内按模块属性现取）。"""
    monkeypatch.setattr("config.unified_config.is_runninghub_task", lambda ai_tool, impl_name=None: True)
    monkeypatch.setattr("task.runninghub_key_pool.acquire_key", lambda: None)


@pytest.mark.parametrize("expired", [True, False], ids=["expired", "retry-limit"])
@pytest.mark.parametrize("status", [
    visual_task.AI_TOOL_STATUS_COMPLETED,
    visual_task.AI_TOOL_STATUS_FAILED,
    visual_task.AI_TOOL_STATUS_PROCESSING,
], ids=["completed", "already-failed", "active"])
def test_scheduler_only_refunds_when_failure_transition_wins(monkeypatch, expired, status):
    store, func = _setup(monkeypatch, True, ai_status=status)
    store.set_ai_tool(TID, transaction_id="original-charge")
    monkeypatch.setattr(visual_task, "_check_task_expiration", lambda _task: expired)
    monkeypatch.setattr(visual_task, "_check_max_retry_exceeded", lambda _task: not expired)
    monkeypatch.setattr(visual_task, "_get_max_retry_count", lambda: 10)

    attempt_completed = MagicMock()
    release_slot = MagicMock(side_effect=store.release_slot_by_project_id)
    refund = MagicMock(return_value=(True, "ok", {}))
    monkeypatch.setattr(ImplementationAttemptModel, "mark_active_attempt_completed", attempt_completed)
    monkeypatch.setattr(visual_task.RunningHubSlotsModel, "release_slot_by_project_id", release_slot)
    monkeypatch.setattr(computing_power, "is_already_refunded", lambda _tool: False)
    monkeypatch.setattr(computing_power, "resolve_refund_amount", lambda _tool, **_kwargs: 55)
    monkeypatch.setattr(computing_power, "apply_power_increase_internal", refund)

    visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, func)

    if status != visual_task.AI_TOOL_STATUS_PROCESSING:
        assert store.tool_row(TID)["status"] == status
        assert store.task_row(RID)["status"] == status
        refund.assert_not_called()
        attempt_completed.assert_not_called()
        release_slot.assert_not_called()
        assert store.logs == []
        # 终态以 ai_tools 为准：过期/超限检查之前就把 tasks 补齐，不做任何失败副作用。
        # 前置条件是 tasks 活跃状态集合，不能用调度快照 task.status（见常量注释）
        assert store.updates == [(RID, {"status": status}, ACTIVE, False, 1)]
    else:
        assert store.tool_row(TID)["status"] == visual_task.AI_TOOL_STATUS_FAILED
        # 失败终态按 tasks.id 写入，前置条件为活跃状态集合（不按 task_id：会撞其他业务行）
        assert store.updates == [(RID, {"status": visual_task.TASK_STATUS_FAILED}, ACTIVE, False, 1)]
        refund.assert_called_once_with(
            user_id=DEFAULT_USER_ID, computing_power=55, transaction_id="refund-original-charge")
        attempt_completed.assert_called_once()
        release_slot.assert_called_once_with("p1")


def test_cancel_landing_during_failure_cas_is_not_overwritten(monkeypatch):
    """过期/超限的失败 CAS 期间任务被取消：CAS 0 行 → 不退款，只按主键把 tasks 补齐为已取消。"""
    store, func = _setup(monkeypatch, True, ai_status=visual_task.AI_TOOL_STATUS_PROCESSING)
    monkeypatch.setattr(visual_task, "_check_task_expiration", lambda _task: True)
    refund = MagicMock()
    monkeypatch.setattr(visual_task, "_refund_computing_power", refund)

    def cancel_lands_during_cas(_task_id, _froms, _to, **_fields):
        store.set_ai_tool(TID, status=visual_task.AI_TOOL_STATUS_CANCELLED)
        return 0

    monkeypatch.setattr(visual_task.AIToolsModel, "transition_status", cancel_lands_during_cas)
    monkeypatch.setattr(ImplementationAttemptModel, "mark_active_attempt_completed", MagicMock())
    monkeypatch.setattr(visual_task.RunningHubSlotsModel, "release_slot_by_project_id", MagicMock())

    visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, func)

    refund.assert_not_called()
    assert store.updates == [(
        RID, {"status": visual_task.TASK_STATUS_CANCELLED}, ACTIVE, False, 1,
    )]
    assert store.task_row(RID)["status"] == visual_task.TASK_STATUS_CANCELLED
    assert store.logs == []


def test_success_result_counts_as_succeeded(monkeypatch):
    store, func = _setup(monkeypatch, visual_task.PROCESS_RESULT_SUCCESS)
    has_task, any_succeeded = visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, func)
    assert (has_task, any_succeeded) == (True, True)
    assert not _retry_logs(store)
    assert not _retry_writes(store)


def test_legacy_true_still_counts_as_success(monkeypatch):
    store, func = _setup(monkeypatch, True)
    has_task, any_succeeded = visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, func)
    assert (has_task, any_succeeded) == (True, True)
    assert not _retry_logs(store)


def test_failed_result_not_counted_as_success(monkeypatch):
    """FAILED 不得计入 success_count（回归 36b927be 修复的统计 bug）。"""
    store, func = _setup(monkeypatch, visual_task.PROCESS_RESULT_FAILED)
    has_task, any_succeeded = visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, func)
    assert (has_task, any_succeeded) == (True, False)
    # 已是终态失败：不得虚增 try_count / 打假 RETRY_SCHEDULED 日志
    assert not _retry_logs(store)
    assert not _retry_writes(store)


def test_in_flight_leaves_retry_state_untouched(monkeypatch):
    store, func = _setup(monkeypatch, visual_task.PROCESS_RESULT_IN_FLIGHT)
    has_task, any_succeeded = visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, func)
    assert (has_task, any_succeeded) == (True, False)
    assert not store.updates  # 状态由处理函数自行维护
    assert not _retry_logs(store)


def test_in_flight_keeps_delay_set_by_processing_function(monkeypatch):
    """IN_FLIGHT（拥堵回队 / 孤儿恢复 / preserve_retry_count）自行维护触发时间，外层不得覆盖。"""
    store, _func = _setup(monkeypatch, None, ai_status=visual_task.AI_TOOL_STATUS_PROCESSING)
    own_trigger = datetime.now() + timedelta(seconds=30)

    def process(_task):
        store.set_task(RID, next_trigger=own_trigger)
        return visual_task.PROCESS_RESULT_IN_FLIGHT

    visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, process)
    assert store.task_row(RID)["next_trigger"] == own_trigger
    assert store.task_row(RID)["try_count"] == 0
    assert not store.updates


def test_false_transient_schedules_backoff_retry(monkeypatch):
    """真正的失败仍按规则重试：提交网络失败把 ai_tools 回滚到 PENDING 并返回 False。"""
    store, func = _setup(
        monkeypatch, False,
        ai_status=visual_task.AI_TOOL_STATUS_PENDING, project_id=None,
    )
    has_task, any_succeeded = visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, func)
    assert (has_task, any_succeeded) == (True, False)

    writes = _retry_writes(store)
    assert len(writes) == 1
    _rid, fields, expected, due_only, affected = writes[0]
    assert fields["try_count"] == 1
    assert "next_trigger" in fields
    # 写入限定 tasks 仍是到期的排队或处理中
    assert expected == (visual_task.TASK_STATUS_QUEUED, visual_task.TASK_STATUS_PROCESSING)
    assert due_only is True and affected == 1
    messages = _retry_logs(store)
    assert len(messages) == 1
    assert "处理失败" in messages[0]


def test_false_after_sync_pool_failure_backs_off_requeued_row(monkeypatch):
    """同步任务入池失败：处理函数把行改回 QUEUED 并返回 False，退避写入必须仍允许排队状态。"""
    store, _func = _setup(
        monkeypatch, None, ai_status=visual_task.AI_TOOL_STATUS_PENDING, project_id=None,
        task_status=visual_task.TASK_STATUS_QUEUED,
    )

    def process(_task):
        store.set_task(RID, status=visual_task.TASK_STATUS_QUEUED)
        return False

    visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, process)
    writes = _retry_writes(store)
    assert len(writes) == 1
    assert writes[0][4] == 1
    assert store.task_row(RID)["try_count"] == 1
    assert store.task_row(RID)["status"] == visual_task.TASK_STATUS_QUEUED
    assert len(_retry_logs(store)) == 1


def test_none_while_polling_uses_polling_copy(monkeypatch):
    """轮询中的 False/None（RUNNING）文案须为「任务处理中」，不误报处理失败。"""
    store, func = _setup(
        monkeypatch, None,
        ai_status=visual_task.AI_TOOL_STATUS_PROCESSING, project_id="p1",
    )
    has_task, any_succeeded = visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, func)
    assert (has_task, any_succeeded) == (True, False)

    messages = _retry_logs(store)
    assert len(messages) == 1
    assert "任务处理中" in messages[0]
    assert "处理失败" not in messages[0]

    assert _retry_writes(store)[0][1]["try_count"] == 1


def test_try_count_increments_from_existing(monkeypatch):
    store, func = _setup(
        monkeypatch, False, try_count=3,
        ai_status=visual_task.AI_TOOL_STATUS_PENDING, project_id=None,
    )
    visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, func)
    assert _retry_writes(store)[0][1]["try_count"] == 4


def test_try_count_increments_from_refreshed_row_not_snapshot(monkeypatch):
    """候选快照 try_count=0；快照之后别的 worker 已把计数推到 7 → 退避必须写 8。"""
    store, func = _setup(
        monkeypatch, False,
        ai_status=visual_task.AI_TOOL_STATUS_PENDING, project_id=None,
    )
    store.after_candidates = lambda: store.set_task(RID, try_count=7)
    visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, func)
    assert _retry_writes(store)[0][1]["try_count"] == 8


@pytest.mark.parametrize("ai_status, task_status", [
    (visual_task.AI_TOOL_STATUS_COMPLETED, visual_task.TASK_STATUS_COMPLETED),
    (visual_task.AI_TOOL_STATUS_FAILED, visual_task.TASK_STATUS_FAILED),
    (visual_task.AI_TOOL_STATUS_CANCELLED, visual_task.TASK_STATUS_CANCELLED),
], ids=["completed", "failed", "cancelled"])
def test_transient_result_on_terminal_ai_tool_only_backfills(monkeypatch, ai_status, task_status):
    """处理期间 ai_tools 已落终态而处理函数回了 False/None：
    只补齐调度表，不涨 try_count、不打 RETRY_SCHEDULED、不计成功。"""
    store, _func = _setup(
        monkeypatch, None, ai_status=visual_task.AI_TOOL_STATUS_PROCESSING, try_count=4,
    )

    def lands_terminal_then_returns_false(_task):
        store.set_ai_tool(TID, status=ai_status)
        return False

    has_task, any_succeeded = visual_task.process_task_with_retry(
        TASK_TYPE_GENERATE_VIDEO, lands_terminal_then_returns_false)
    assert (has_task, any_succeeded) == (True, False)
    assert store.task_row(RID)["status"] == task_status
    assert store.task_row(RID)["try_count"] == 4
    assert store.updates == [(RID, {"status": task_status}, ACTIVE, False, 1)]
    assert not _retry_logs(store)


def test_backoff_write_miss_logs_no_retry_event(monkeypatch):
    """退避落库前 tasks 行已被别的 worker 推迟到未来：条件写入 0 行，不记重试事件。"""
    store, func = _setup(
        monkeypatch, False,
        ai_status=visual_task.AI_TOOL_STATUS_PROCESSING, project_id="p1",
    )
    other_trigger = datetime.now() + timedelta(seconds=120)
    store.before_update = lambda: store.set_task(RID, next_trigger=other_trigger)

    visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, func)
    writes = _retry_writes(store)
    assert len(writes) == 1 and writes[0][4] == 0
    assert not _retry_logs(store)
    assert store.task_row(RID)["try_count"] == 0
    assert store.task_row(RID)["next_trigger"] == other_trigger


def test_process_func_exception_backoff(monkeypatch):
    """处理函数抛异常 → 捕获后条件退避（try_count+1），不让整个循环崩掉。"""
    store, _func = _setup(monkeypatch, None, ai_status=None, project_id=None)

    def boom(_task):
        raise RuntimeError("driver exploded")

    # 异常发生在 processed_count += 1 之前 → has_task=False，但退避更新仍落库
    has_task, any_succeeded = visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, boom)
    assert (has_task, any_succeeded) == (False, False)
    writes = _retry_writes(store)
    assert len(writes) == 1
    assert writes[0][1]["try_count"] == 1
    assert writes[0][2] == (visual_task.TASK_STATUS_QUEUED, visual_task.TASK_STATUS_PROCESSING)
    assert writes[0][3] is True and writes[0][4] == 1
    exception_logs = store.log_events(TID, AIToolsLogEvent.EXCEPTION)
    assert len(exception_logs) == 1
    assert "driver exploded" in exception_logs[0]["message"]


def test_exception_after_terminal_landing_only_backfills(monkeypatch):
    """处理函数抛异常但 ai_tools 已终态：补齐调度表，不涨 try_count、不记异常退避。"""
    store, _func = _setup(monkeypatch, None, ai_status=visual_task.AI_TOOL_STATUS_PROCESSING,
                          try_count=2)

    def lands_terminal_then_booms(_task):
        store.set_ai_tool(TID, status=visual_task.AI_TOOL_STATUS_COMPLETED)
        raise RuntimeError("late failure after completion")

    visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, lands_terminal_then_booms)
    assert store.task_row(RID)["status"] == visual_task.TASK_STATUS_COMPLETED
    assert store.task_row(RID)["try_count"] == 2
    assert not _retry_writes(store)
    assert not store.log_events(TID, AIToolsLogEvent.EXCEPTION)


def test_refresh_failure_skips_task_without_backoff(monkeypatch):
    """按主键重查读库异常：只记诊断日志并跳过，绝不能拿候选快照回写退避。"""
    store, func = _setup(monkeypatch, False, ai_status=visual_task.AI_TOOL_STATUS_PENDING,
                         project_id=None, task_status=visual_task.TASK_STATUS_QUEUED)
    store.fail_refresh_for.add(RID)

    assert visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, func) == (False, False)
    assert store.updates == []
    assert store.logs == []
    assert store.task_row(RID)["status"] == visual_task.TASK_STATUS_QUEUED
    assert store.task_row(RID)["try_count"] == 0
    assert not visual_task._TASK_IN_FLIGHT


def test_no_pending_tasks_returns_false_false(monkeypatch):
    store = SchedulerFakeStore()
    store.install(monkeypatch, visual_task)
    has_task, any_succeeded = visual_task.process_task_with_retry(
        TASK_TYPE_GENERATE_VIDEO, lambda _t: visual_task.PROCESS_RESULT_SUCCESS)
    assert (has_task, any_succeeded) == (False, False)


# ---------------------------------------------------------------------------
# RunningHub 槽位：无空闲（延时重排）与条件写入未命中两条路径都要收敛
# ---------------------------------------------------------------------------

def test_slot_full_delays_only_due_queued_row(monkeypatch):
    """槽位已满：延时 30s 的写入限定「仍是到期的排队行」，不计 try_count。"""
    _as_runninghub(monkeypatch)
    store, func = _setup(monkeypatch, None, task_status=visual_task.TASK_STATUS_QUEUED)
    store.max_slots = 0

    visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, func)
    delay_writes = [u for u in store.updates if "next_trigger" in u[1]]
    assert len(delay_writes) == 1
    _rid, fields, expected, due_only, affected = delay_writes[0]
    assert expected == (visual_task.TASK_STATUS_QUEUED,) and due_only is True and affected == 1
    assert 0 < (fields["next_trigger"] - datetime.now()).total_seconds() <= RUNNINGHUB_SLOT_FULL_RETRY_DELAY_SECONDS
    assert store.task_row(RID)["try_count"] == 0
    assert store.task_row(RID)["status"] == visual_task.TASK_STATUS_QUEUED
    assert len(store.log_events(TID, AIToolsLogEvent.SLOT_DELAYED)) == 1
    assert not store.log_events(TID, AIToolsLogEvent.TASK_STARTED)


def test_slot_full_delay_miss_logs_nothing(monkeypatch):
    """槽位满、但延时落库前该行已被另一轮接管（处理中）：不动它，也不记延时事件。"""
    _as_runninghub(monkeypatch)
    store, func = _setup(monkeypatch, None, task_status=visual_task.TASK_STATUS_QUEUED)
    store.max_slots = 0
    store.before_update = lambda: store.set_task(RID, status=visual_task.TASK_STATUS_PROCESSING)

    visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, func)
    delay_writes = [u for u in store.updates if "next_trigger" in u[1]]
    assert len(delay_writes) == 1 and delay_writes[0][4] == 0
    assert store.logs == []
    assert store.task_row(RID)["status"] == visual_task.TASK_STATUS_PROCESSING


def _spy_slot_release(monkeypatch, store):
    """记录 RunningHub 槽位释放调用（仍落到替身，便于断言最终槽位状态）。"""
    releases = []
    real_release = store.release_slot

    def spy_release(task_id, source):
        releases.append((task_id, source))
        return real_release(task_id, source)

    monkeypatch.setattr(visual_task.RunningHubSlotsModel, "release_slot", spy_release)
    return releases


def test_claim_miss_with_terminal_ai_tool_releases_slot(monkeypatch):
    """槽位已预留，但 QUEUED→PROCESSING 条件写入前任务被取消：
    不分发，补齐调度表并幂等释放该任务的槽位。"""
    _as_runninghub(monkeypatch)
    store, func = _setup(monkeypatch, None, task_status=visual_task.TASK_STATUS_QUEUED)
    releases = _spy_slot_release(monkeypatch, store)

    def cancel_elsewhere():
        # 走到这里说明槽位已在本轮预留成功
        assert (RID, RunningHubSlot.SOURCE_TASK) in store.slots
        store.set_ai_tool(TID, status=visual_task.AI_TOOL_STATUS_CANCELLED)
        store.set_task(RID, status=visual_task.TASK_STATUS_CANCELLED)

    store.before_update = cancel_elsewhere

    visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, func)
    claim_writes = [u for u in store.updates if u[1].get("status") == visual_task.TASK_STATUS_PROCESSING]
    assert len(claim_writes) == 1 and claim_writes[0][4] == 0
    assert store.task_row(RID)["status"] == visual_task.TASK_STATUS_CANCELLED
    assert releases == [(RID, RunningHubSlot.SOURCE_TASK)]
    assert store.slots == {}
    assert not store.log_events(TID, AIToolsLogEvent.TASK_STARTED)
    assert not visual_task._TASK_IN_FLIGHT


def test_claim_miss_with_running_ai_tool_keeps_slot(monkeypatch):
    """条件写入未命中但任务仍在执行（另一轮接管）：保留其已有槽位预留，不分发。"""
    _as_runninghub(monkeypatch)
    store, func = _setup(
        monkeypatch, None, task_status=visual_task.TASK_STATUS_QUEUED,
        ai_status=visual_task.AI_TOOL_STATUS_PROCESSING, project_id="p1",
    )
    releases = _spy_slot_release(monkeypatch, store)
    store.before_update = lambda: store.set_task(RID, status=visual_task.TASK_STATUS_PROCESSING)

    visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, func)
    assert releases == []
    assert (RID, RunningHubSlot.SOURCE_TASK) in store.slots
    assert store.task_row(RID)["status"] == visual_task.TASK_STATUS_PROCESSING
    assert store.logs == []


def test_queued_claim_hit_dispatches_and_logs_task_started_once(monkeypatch):
    """对照：正常排队行条件写入命中 → 记一次 TASK_STARTED 并分发。"""
    store, func = _setup(monkeypatch, visual_task.PROCESS_RESULT_IN_FLIGHT,
                         task_status=visual_task.TASK_STATUS_QUEUED)
    has_task, any_succeeded = visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, func)
    assert (has_task, any_succeeded) == (True, False)
    claim_writes = [u for u in store.updates if u[1].get("status") == visual_task.TASK_STATUS_PROCESSING]
    assert claim_writes == [(
        RID, {"status": visual_task.TASK_STATUS_PROCESSING},
        (visual_task.TASK_STATUS_QUEUED,), True, 1,
    )]
    started = store.log_events(TID, AIToolsLogEvent.TASK_STARTED)
    assert len(started) == 1
    assert started[0]["detail"]["task_table_id"] == RID


# ---------------------------------------------------------------------------
# 卡死恢复：tasks 停在 WAITING_BEFORE_FINISH 而 ai_tools 已被流水线推进
# ---------------------------------------------------------------------------

STUCK_ID, STUCK_TID = 202, "t-stuck-1"
WAITING = visual_task.TASK_STATUS_WAITING_BEFORE_FINISH


def _setup_stuck_row(monkeypatch, ai_status):
    """一条正常处理中的记录 + 一条停在 WAITING_BEFORE_FINISH 的记录（不在候选里）。"""
    store, func = _setup(monkeypatch, visual_task.PROCESS_RESULT_IN_FLIGHT,
                         ai_status=visual_task.AI_TOOL_STATUS_PROCESSING, implementation=XGY_REF2V)
    store.add_task(STUCK_ID, STUCK_TID, task_status=WAITING, ai_status=ai_status,
                   implementation=XGY_REF2V)
    return store, func


@pytest.mark.parametrize("ai_status, recovered", [
    (visual_task.AI_TOOL_STATUS_PENDING, visual_task.TASK_STATUS_QUEUED),
    (visual_task.AI_TOOL_STATUS_FAILED, visual_task.TASK_STATUS_FAILED),
    (visual_task.AI_TOOL_STATUS_CANCELLED, visual_task.TASK_STATUS_CANCELLED),
], ids=["back-to-queued", "failed", "cancelled"])
def test_stuck_recovery_rewrites_waiting_row_by_primary_key(monkeypatch, ai_status, recovered):
    store, func = _setup_stuck_row(monkeypatch, ai_status)

    visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, func, implementation_id=XGY_REF2V)

    stuck_writes = [u for u in store.updates if u[0] == STUCK_ID]
    assert stuck_writes == [(STUCK_ID, {"status": recovered}, (WAITING,), False, 1)]
    assert store.task_row(STUCK_ID)["status"] == recovered


def test_stuck_recovery_leaves_row_already_moved_on(monkeypatch):
    """恢复写入前该行已被别的轮次推进（不再是 WAITING_BEFORE_FINISH）→ 条件更新 0 行。"""
    store, func = _setup_stuck_row(monkeypatch, visual_task.AI_TOOL_STATUS_PENDING)
    store.before_update = lambda: store.set_task(STUCK_ID, status=visual_task.TASK_STATUS_PROCESSING)

    visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, func, implementation_id=XGY_REF2V)

    stuck_writes = [u for u in store.updates if u[0] == STUCK_ID]
    assert len(stuck_writes) == 1 and stuck_writes[0][4] == 0
    assert store.task_row(STUCK_ID)["status"] == visual_task.TASK_STATUS_PROCESSING
