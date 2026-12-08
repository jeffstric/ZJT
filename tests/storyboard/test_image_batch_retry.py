"""f1286 会话等待体系下的失败 item 手动重试与调度隔离测试。"""
from unittest.mock import MagicMock

import pytest

from config.constant import StoryboardAutoGenerateConstants
from services.storyboard_agent_cli_service import StoryboardAgentCliService


@pytest.fixture
def service():
    return StoryboardAgentCliService(submitter=MagicMock())


def _job(**overrides):
    job = {
        "id": 101,
        "storyboard_id": 23,
        "user_id": 7,
        "auth_token": "snapshot-token",
        "asset_type": "first_frame",
        "sequence_mode": "balanced",
        "status": StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_RUNNING,
        "extra_json": {
            "session_waiting": 1,
            "session_waiting_since": "2026-12-06T10:00:00",
        },
    }
    job.update(overrides)
    return job


def _failed_item(item_id=11, error_code="submit_failed", degraded=True):
    return {
        "id": item_id,
        "scene_id": 201,
        "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED,
        "error_code": error_code,
        "error_message": "mocked failure",
        "extra_json": {"degraded_from_grid_to_single": degraded},
    }


def test_retry_resets_failed_items_and_releases_session_wait(service, monkeypatch):
    job = _job()
    failed = _failed_item()
    completed = {
        "id": 12,
        "scene_id": 202,
        "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_COMPLETED,
        "error_code": None,
        "extra_json": {},
    }
    update_job = MagicMock()
    update_item = MagicMock()

    monkeypatch.setattr(
        "services.storyboard_agent_cli_service.StoryboardImageBatchJobModel.get_by_id",
        lambda job_id: job,
    )
    monkeypatch.setattr(
        "services.storyboard_agent_cli_service.StoryboardImageBatchJobModel.update",
        update_job,
    )
    monkeypatch.setattr(
        "services.storyboard_agent_cli_service.StoryboardImageBatchItemModel.list_by_job",
        lambda job_id: [failed, completed],
    )
    monkeypatch.setattr(
        "services.storyboard_agent_cli_service.StoryboardImageBatchItemModel.update",
        update_item,
    )
    monkeypatch.setattr(service, "_update_image_batch_job_counts", lambda job_id: None)
    monkeypatch.setattr(
        service,
        "storyboard_image_batch_status",
        lambda *args, **kwargs: {"status": "running", "items": []},
    )

    result = service.retry_image_batch(101, user_id=7)

    assert result["retried_count"] == 1
    update_item.assert_called_once()
    args, kwargs = update_item.call_args
    assert args[0] == 11
    assert kwargs["status"] == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING
    assert kwargs["error_code"] is None
    assert kwargs["error_message"] is None
    assert kwargs["asset_id"] is None
    assert kwargs["ai_tool_id"] is None
    # 普通提交失败重试清除一次性降级标记，重新走正常宫格/单图主路径。
    assert kwargs["extra_json"]["degraded_from_grid_to_single"] is False
    assert kwargs["extra_json"]["waiting"] == ""

    extra_calls = [call for call in update_job.call_args_list if "extra_json" in call.kwargs]
    assert extra_calls
    patch = extra_calls[0].kwargs["extra_json"]
    assert patch["session_waiting"] is None
    assert patch["session_waiting_since"] is None
    assert any(
        call.kwargs.get("status") == StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_RUNNING
        for call in update_job.call_args_list
    )


def test_retry_preserves_grid_fallback_degraded_flag(service, monkeypatch):
    job = _job(extra_json={})
    failed = _failed_item(
        error_code=StoryboardAutoGenerateConstants.ERROR_GRID_FALLBACK_SUBMIT_FAILED,
        degraded=True,
    )
    update_item = MagicMock()

    monkeypatch.setattr(
        "services.storyboard_agent_cli_service.StoryboardImageBatchJobModel.get_by_id",
        lambda job_id: job,
    )
    monkeypatch.setattr(
        "services.storyboard_agent_cli_service.StoryboardImageBatchJobModel.update",
        MagicMock(),
    )
    monkeypatch.setattr(
        "services.storyboard_agent_cli_service.StoryboardImageBatchItemModel.list_by_job",
        lambda job_id: [failed],
    )
    monkeypatch.setattr(
        "services.storyboard_agent_cli_service.StoryboardImageBatchItemModel.update",
        update_item,
    )
    monkeypatch.setattr(service, "_update_image_batch_job_counts", lambda job_id: None)
    monkeypatch.setattr(
        service,
        "storyboard_image_batch_status",
        lambda *args, **kwargs: {"status": "running", "items": []},
    )

    result = service.retry_image_batch(101, user_id=7)

    assert result["retried_count"] == 1
    kwargs = update_item.call_args.kwargs
    assert kwargs["extra_json"]["degraded_from_grid_to_single"] is True


def test_process_loop_isolates_single_job_exception(service, monkeypatch):
    jobs = [{"id": 1, "user_id": 7}, {"id": 2, "user_id": 7}]
    monkeypatch.setattr(service, "_resolve_batch_job_limit", lambda: 10)
    monkeypatch.setattr(
        "services.storyboard_agent_cli_service.StoryboardImageBatchJobModel.list_session_waiting",
        lambda limit: [],
    )
    monkeypatch.setattr(
        "services.storyboard_agent_cli_service.StoryboardImageBatchJobModel.list_active",
        lambda limit: jobs,
    )

    def fake_process(job, session_cache=None):
        if job["id"] == 1:
            raise RuntimeError("mocked broken job")
        return {"submitted_count": 1}

    monkeypatch.setattr(service, "_process_one_image_batch_job", fake_process)

    result = service.process_image_batch_jobs()

    assert result["success"] is True
    assert result["processed_count"] == 2
    assert result["submitted_count"] == 1
