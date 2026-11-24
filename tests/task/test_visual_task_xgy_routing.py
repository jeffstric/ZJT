"""仙宫云独立视频 job 的分流与同任务防重入。"""
import threading
from types import SimpleNamespace

from task import visual_task

XGY_ID = visual_task.DriverImplementationId.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1


def test_video_entrypoints_route_by_implementation(monkeypatch):
    calls = []
    monkeypatch.setattr(
        visual_task, "process_task_with_retry",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )
    visual_task.generate_video_task()
    visual_task.generate_video_xgy_task()
    assert calls[0][1] == {"exclude_implementation_id": XGY_ID}
    assert calls[1][1] == {"implementation_id": XGY_ID}


def _patch_minimal_loop(monkeypatch, task, query_calls=None):
    ai_tool = SimpleNamespace(
        id=task.task_id, type=-1, user_id=1, project_id="p1",
        implementation=XGY_ID, status=visual_task.AI_TOOL_STATUS_PROCESSING,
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
    visual_task.process_task_with_retry(
        "generate_video", lambda _task: visual_task.PROCESS_RESULT_IN_FLIGHT,
        implementation_id=XGY_ID,
    )
    assert len(query_calls) == 2
    assert all(call[1] == {"implementation_id": XGY_ID} for call in query_calls)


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
        target=lambda: results.append(visual_task.process_task_with_retry("generate_video", process))
    )
    second = threading.Thread(
        target=lambda: results.append(visual_task.process_task_with_retry("generate_video", process))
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
