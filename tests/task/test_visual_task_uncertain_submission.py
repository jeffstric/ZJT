"""上游提交结果未知时不得进入企业版实现方重试。"""
from types import SimpleNamespace
from unittest.mock import MagicMock

from model.implementation_attempts import ImplementationAttemptModel
from task import visual_task
from utils import computing_power


def _patch_failure_tail(monkeypatch, ai_tool):
    monkeypatch.setattr(
        visual_task.AIToolsModel,
        "get_by_id",
        lambda _task_id: SimpleNamespace(
            id=42, status=visual_task.AI_TOOL_STATUS_PROCESSING,
            extra_config=None, cancel_requested=0,
        ),
    )
    monkeypatch.setattr(visual_task, "cancel_requested_flag", lambda _tool: False)
    monkeypatch.setattr(
        visual_task.PipelineStepModel,
        "has_processing_for_ai_tool",
        lambda _task_id: False,
    )
    monkeypatch.setattr(
        ImplementationAttemptModel,
        "mark_active_attempt_completed",
        lambda *a, **kw: None,
    )
    monkeypatch.setattr(visual_task.AIToolsModel, "transition_status", lambda *a, **kw: 1)
    monkeypatch.setattr(visual_task.TasksModel, "update_by_task_id", lambda *a, **kw: None)
    monkeypatch.setattr(
        visual_task.RunningHubSlotsModel, "release_slot_by_project_id", lambda _project_id: None
    )
    monkeypatch.setattr(computing_power, "is_already_refunded", lambda _tool: True)


def test_uncertain_submission_skips_enterprise_implementation_retry(monkeypatch):
    _patch_failure_tail(monkeypatch, None)
    enterprise = MagicMock(return_value=True)
    monkeypatch.setattr(visual_task, "_enterprise_failure_handler", enterprise)
    result = visual_task._handle_task_failure(
        42, 37, "提交结果未知", 7, project_id="prompt-uncertain",
        allow_implementation_retry=False,
    )
    assert result == visual_task.PROCESS_RESULT_FAILED
    enterprise.assert_not_called()


def test_normal_submission_failure_still_enters_enterprise_implementation_retry(monkeypatch):
    _patch_failure_tail(monkeypatch, None)
    calls = []

    def enterprise_handler(*args, **kwargs):
        calls.append((args, kwargs))
        return True

    monkeypatch.setattr(visual_task, "_enterprise_failure_handler", enterprise_handler)
    result = visual_task._handle_task_failure(
        42, 37, "明确节点校验失败", 7, project_id="prompt-rejected",
        allow_implementation_retry=True,
    )
    assert result == visual_task.PROCESS_RESULT_FAILED
    assert len(calls) == 1
