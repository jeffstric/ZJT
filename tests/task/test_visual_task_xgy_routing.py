"""自托管 ComfyUI（仙宫云/优云智算）独立视频 job 的分流与同任务防重入。"""
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from config.constant import (
    AI_TOOL_STATUS_CANCELLED,
    AI_TOOL_STATUS_COMPLETED,
    AI_TOOL_STATUS_FAILED,
    AI_TOOL_STATUS_PENDING,
    AI_TOOL_STATUS_PROCESSING,
    TASK_STATUS_CANCELLED,
    TASK_STATUS_COMPLETED,
    TASK_STATUS_FAILED,
    TASK_STATUS_PROCESSING,
    TASK_STATUS_QUEUED,
    TASK_TYPE_GENERATE_VIDEO,
)
from config.unified_config import DriverImplementationId
from model.ai_tools_log import AIToolsLogEvent
from task import visual_task
from tests.base.scheduler_fake_store import (
    DEFAULT_USER_ID,
    NON_RUNNINGHUB_AI_TOOL_TYPE,
    SchedulerFakeStore,
)

# 自托管队列（generate_video_xgy）的两个 provider 各取一个参考生实现方
XGY_REF2V = DriverImplementationId.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1
AUTODL_PRO_REF2V = DriverImplementationId.MINIMAX_H3_REFERENCE_AUTODL_PRO_V1
# AutoDL.Art 托管工作流，走普通 generate_video 队列
AUTODL_ART_REF2V = DriverImplementationId.MINIMAX_H3_REFERENCE_AUTODL_V1


def _hosted_ids():
    """测试内现取（顶层快照与运行时现取在 stub 污染环境下可能不一致）。"""
    return frozenset(visual_task.SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS)


def test_video_entrypoints_route_by_implementation(monkeypatch):
    xgy_id = DriverImplementationId.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1
    cs_id = DriverImplementationId.MINIMAX_H3_REFERENCE_COMPSHARE_V1
    hosted_ids = _hosted_ids()

    calls = []
    monkeypatch.setattr(
        visual_task, "process_task_with_retry",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )
    visual_task.generate_video_task()
    visual_task.generate_video_xgy_task()
    assert calls[0][1] == {"exclude_implementation_id": hosted_ids}
    assert calls[1][1] == {"implementation_id": hosted_ids}
    assert xgy_id in hosted_ids
    assert cs_id in hosted_ids


def _patch_minimal_loop(monkeypatch, task, query_calls=None):
    ai_tool = SimpleNamespace(
        id=task.task_id, type=NON_RUNNINGHUB_AI_TOOL_TYPE, user_id=DEFAULT_USER_ID, project_id="p1",
        implementation=visual_task.DriverImplementationId.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1,
        status=visual_task.AI_TOOL_STATUS_PROCESSING,
    )

    def fake_list(_task_type, status_list=None, **kwargs):
        if query_calls is not None:
            query_calls.append((status_list, kwargs))
        if status_list == [visual_task.TASK_STATUS_WAITING_BEFORE_FINISH]:
            return []
        return [task]

    monkeypatch.setattr(visual_task.TasksModel, "list_by_type_and_status", fake_list)
    monkeypatch.setattr(visual_task, "_check_task_expiration", lambda _task: False)
    monkeypatch.setattr(visual_task, "_check_max_retry_exceeded", lambda _task: False)
    monkeypatch.setattr(visual_task.AIToolsModel, "get_by_id", lambda _task_id: ai_tool)
    monkeypatch.setattr(visual_task.TasksModel, "update_by_task_id", lambda *a, **kw: None)
    monkeypatch.setattr(visual_task.AIToolsLogModel, "log", lambda *a, **kw: None)


def test_implementation_filter_applies_to_main_and_recovery_queries(monkeypatch):
    task = SimpleNamespace(
        id=11, task_id=11, status=visual_task.TASK_STATUS_PROCESSING, try_count=0,
    )
    query_calls = []
    _patch_minimal_loop(monkeypatch, task, query_calls)
    xgy_id = visual_task.DriverImplementationId.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1
    visual_task.process_task_with_retry(
        TASK_TYPE_GENERATE_VIDEO, lambda _task: visual_task.PROCESS_RESULT_IN_FLIGHT,
        implementation_id=xgy_id,
    )
    # 候选查询 / 认领后按主键重查 / 末尾卡死恢复查询，三次都带同一组分流参数
    assert len(query_calls) == 3
    assert all(call[1].get("implementation_id") == xgy_id for call in query_calls)
    assert all("exclude_implementation_id" not in call[1] for call in query_calls)
    refresh_calls = [call for call in query_calls if call[1].get("record_id") == 11]
    assert len(refresh_calls) == 1
    assert refresh_calls[0][0] == [visual_task.TASK_STATUS_QUEUED, visual_task.TASK_STATUS_PROCESSING]


def test_parallel_ticks_claim_same_task_only_once_and_always_release(monkeypatch):
    task = SimpleNamespace(
        id=12, task_id=12, status=visual_task.TASK_STATUS_PROCESSING, try_count=0,
    )
    _patch_minimal_loop(monkeypatch, task)
    entered = threading.Event()
    allow_finish = threading.Event()
    calls = []
    results = []

    def process(_task):
        calls.append(task.id)
        entered.set()
        assert allow_finish.wait(timeout=5)
        return visual_task.PROCESS_RESULT_IN_FLIGHT

    first = threading.Thread(
        target=lambda: results.append(visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, process))
    )
    second = threading.Thread(
        target=lambda: results.append(visual_task.process_task_with_retry(TASK_TYPE_GENERATE_VIDEO, process))
    )
    first.start()
    assert entered.wait(timeout=5)
    second.start()
    second.join(timeout=5)
    assert not second.is_alive()
    assert calls == [12]
    allow_finish.set()
    first.join(timeout=5)
    assert not first.is_alive()
    assert not visual_task._TASK_IN_FLIGHT
    assert sorted(results) == sorted([(True, False), (False, False)])


# ---------------------------------------------------------------------------
# 重叠轮次 × 旧快照：同一 job 的较早一轮不得用循环开头的 QUEUED 快照
# 把已被后续轮次做完的任务写回处理中（2026-12 双表状态不一致事故）。
# 时序、驱动与数据库都用内存替身确定性地编排，不依赖计费实例。
# ---------------------------------------------------------------------------

def _install_fake_upstream(monkeypatch, store, calls, *, block_task_id=None,
                           entered=None, release=None):
    """用内存替身替换上游提交/轮询：提交写 PROCESSING+project_id，轮询写完成。"""

    async def fake_submit(ai_tool):
        calls.append(("submit", ai_tool.id))
        store.transition_ai_tool_status(
            ai_tool.id, [AI_TOOL_STATUS_PENDING], AI_TOOL_STATUS_PROCESSING,
            project_id=f"p-{ai_tool.id}",
        )
        if ai_tool.id == block_task_id:
            entered.set()
            assert release.wait(timeout=10), "第一轮的 A 一直没被放行"
        return visual_task.PROCESS_RESULT_IN_FLIGHT

    async def fake_check(ai_tool):
        calls.append(("poll", ai_tool.id))
        store.transition_ai_tool_status(
            ai_tool.id, [AI_TOOL_STATUS_PROCESSING], AI_TOOL_STATUS_COMPLETED,
            result_url="https://example.invalid/done.mp4",
        )
        record_id = next(r for r, row in store.tasks.items() if row["task_id"] == ai_tool.id)
        store.update(record_id, status=TASK_STATUS_COMPLETED)
        return visual_task.PROCESS_RESULT_SUCCESS

    monkeypatch.setattr(visual_task, "_submit_new_task", fake_submit)
    monkeypatch.setattr(visual_task, "_check_task_status", fake_check)


@pytest.mark.parametrize("implementation_id", [XGY_REF2V, AUTODL_PRO_REF2V],
                         ids=["xiangongyun", "autodl-pro"])
def test_overlapping_rounds_keep_completed_task_terminal(monkeypatch, implementation_id):
    """第一轮读到 A、B 都在排队后卡在 A；后续两轮提交 B 并写入完成。
    放行第一轮后，它手里的 B 仍是 QUEUED 快照——不得写回处理中、不得再次分发。"""
    store = SchedulerFakeStore()
    store.add_task(1, 101, implementation=implementation_id,
                   created_at=datetime.now() - timedelta(seconds=10))
    store.add_task(2, 102, implementation=implementation_id)
    store.install(monkeypatch, visual_task)

    a_entered, release_a = threading.Event(), threading.Event()
    calls = []
    _install_fake_upstream(
        monkeypatch, store, calls, block_task_id=101, entered=a_entered, release=release_a,
    )

    first_round = threading.Thread(target=visual_task.generate_video_xgy_task, daemon=True)
    first_round.start()
    assert a_entered.wait(timeout=10), "第一轮没有进入 A 的提交"

    # 第二轮：A 已被第一轮认领而跳过，B 从 QUEUED 提交；第三轮：B 轮询并写入完成
    visual_task.generate_video_xgy_task()
    visual_task.generate_video_xgy_task()
    assert calls == [("submit", 101), ("submit", 102), ("poll", 102)]
    assert store.task_row(2)["status"] == TASK_STATUS_COMPLETED
    try_count_when_completed = store.task_row(2)["try_count"]

    release_a.set()
    first_round.join(timeout=10)
    assert not first_round.is_alive()
    assert not visual_task._TASK_IN_FLIGHT

    # B 双表都保持已完成，提交/轮询各一次，重试计数与完成时相同
    assert calls == [("submit", 101), ("submit", 102), ("poll", 102)]
    assert store.task_row(2)["status"] == TASK_STATUS_COMPLETED
    assert store.tool_row(102)["status"] == AI_TOOL_STATUS_COMPLETED
    assert try_count_when_completed == 0
    assert store.task_row(2)["try_count"] == 0
    assert len(store.log_events(102, AIToolsLogEvent.TASK_STARTED)) == 1
    assert not store.log_events(102, AIToolsLogEvent.RETRY_SCHEDULED)


def _cancel_b(store):
    store.set_task(2, status=TASK_STATUS_CANCELLED)
    store.set_ai_tool(102, status=AI_TOOL_STATUS_CANCELLED)


def _requeue_b_into_future(store):
    store.set_task(2, status=TASK_STATUS_QUEUED, try_count=3,
                   next_trigger=datetime.now() + timedelta(seconds=120))


def _move_b_to_plain_queue(store):
    # 切到 AutoDL.Art 托管工作流，此后由普通 generate_video 队列处理
    store.set_ai_tool(102, implementation=AUTODL_ART_REF2V)


@pytest.mark.parametrize("mutate", [_cancel_b, _requeue_b_into_future, _move_b_to_plain_queue],
                         ids=["cancelled", "requeued-future", "moved-to-plain-queue"])
def test_claimed_task_skipped_when_row_changed_after_snapshot(monkeypatch, mutate):
    """候选快照之后记录被取消 / 重新排队到未来 / 切到另一条实现方队列：
    认领后按主键重查不命中即跳过，保留新状态与触发时间，不做任何写入。"""
    store = SchedulerFakeStore()
    store.add_task(2, 102, implementation=XGY_REF2V)
    store.install(monkeypatch, visual_task)
    calls = []
    _install_fake_upstream(monkeypatch, store, calls)
    store.after_candidates = lambda: mutate(store)

    visual_task.generate_video_xgy_task()

    assert calls == []
    assert store.updates == []
    assert store.logs == []
    assert not visual_task._TASK_IN_FLIGHT
    row = store.task_row(2)
    if mutate is _cancel_b:
        assert row["status"] == TASK_STATUS_CANCELLED
        assert store.tool_row(102)["status"] == AI_TOOL_STATUS_CANCELLED
    elif mutate is _requeue_b_into_future:
        assert row["status"] == TASK_STATUS_QUEUED
        assert row["try_count"] == 3
        assert row["next_trigger"] > datetime.now()
    else:
        assert store.tool_row(102)["implementation"] == AUTODL_ART_REF2V
        assert row["status"] == TASK_STATUS_QUEUED


def test_terminal_landed_between_refresh_and_claim_is_not_dispatched(monkeypatch):
    """重查命中时仍是排队，但条件写入之前别处已把任务写成完成：
    QUEUED→PROCESSING 的条件更新必须 0 行，且不调用处理函数。"""
    store = SchedulerFakeStore()
    store.add_task(2, 102, implementation=XGY_REF2V)
    store.install(monkeypatch, visual_task)
    calls = []
    _install_fake_upstream(monkeypatch, store, calls)

    def land_terminal_elsewhere():
        store.set_ai_tool(102, status=AI_TOOL_STATUS_COMPLETED, project_id="p-102",
                          result_url="https://example.invalid/done.mp4")
        store.set_task(2, status=TASK_STATUS_COMPLETED)

    store.before_update = land_terminal_elsewhere

    visual_task.generate_video_xgy_task()

    assert calls == []
    assert store.task_row(2)["status"] == TASK_STATUS_COMPLETED
    assert store.tool_row(102)["status"] == AI_TOOL_STATUS_COMPLETED
    claim_writes = [u for u in store.updates if u[1].get("status") == TASK_STATUS_PROCESSING]
    assert len(claim_writes) == 1 and claim_writes[0][4] == 0
    assert not store.log_events(102, AIToolsLogEvent.TASK_STARTED)
    assert not visual_task._TASK_IN_FLIGHT


@pytest.mark.parametrize("ai_status, task_status", [
    (AI_TOOL_STATUS_COMPLETED, TASK_STATUS_COMPLETED),
    (AI_TOOL_STATUS_FAILED, TASK_STATUS_FAILED),
    (AI_TOOL_STATUS_CANCELLED, TASK_STATUS_CANCELLED),
], ids=["completed", "failed", "cancelled"])
def test_terminal_ai_tool_only_backfills_scheduler_row(monkeypatch, ai_status, task_status):
    """历史异常记录：ai_tools 已终态、tasks 仍是到期的处理中。
    只补齐调度表状态，不分发、不退避、不退款、不释放资源、不计入本轮成功数。"""
    store = SchedulerFakeStore()
    store.add_task(2, 102, task_status=TASK_STATUS_PROCESSING, ai_status=ai_status,
                   implementation=XGY_REF2V, try_count=5, project_id="p-102",
                   result_url="https://example.invalid/done.mp4")
    original_trigger = store.tasks[2]["next_trigger"]
    store.install(monkeypatch, visual_task)
    process = MagicMock(return_value=visual_task.PROCESS_RESULT_SUCCESS)
    refund = MagicMock()
    release_instance = MagicMock()
    monkeypatch.setattr(visual_task, "_refund_computing_power", refund)
    monkeypatch.setattr(visual_task, "_release_comfyui_instance_for_task", release_instance)

    result = visual_task.process_task_with_retry(
        TASK_TYPE_GENERATE_VIDEO, process,
        implementation_id=visual_task.SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS,
    )

    assert result == (False, False)
    process.assert_not_called()
    refund.assert_not_called()
    release_instance.assert_not_called()
    assert store.logs == []
    assert store.slots == {}
    row = store.task_row(2)
    assert row["status"] == task_status
    assert row["try_count"] == 5
    assert row["next_trigger"] == original_trigger
    assert store.updates == [(
        2, {"status": task_status}, tuple(visual_task.TASK_STATUS_ACTIVE_STATUSES), False, 1,
    )]
