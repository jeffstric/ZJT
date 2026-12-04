"""仙宫云独立 APScheduler job 注册。"""
from types import SimpleNamespace
from unittest.mock import MagicMock

from task import scheduler as scheduler_mod
from task.sync_task_executor import SyncTaskExecutor


def test_scheduler_registers_isolated_xgy_job_with_pool_snapshot(monkeypatch):
    fake_scheduler = MagicMock()
    monkeypatch.setattr(scheduler_mod, "_acquire_scheduler_lock", lambda: True)
    monkeypatch.setattr(scheduler_mod, "_reset_orphan_sync_tasks", lambda: None)
    monkeypatch.setattr(scheduler_mod, "_reset_orphan_processing_tasks", lambda: None)
    monkeypatch.setattr(scheduler_mod, "BackgroundScheduler", lambda: fake_scheduler)
    monkeypatch.setattr(scheduler_mod, "scheduler", None)
    monkeypatch.setattr(
        scheduler_mod.xiangongyun_instance_manager, "configured_instance_count", lambda: 2
    )
    monkeypatch.setattr(
        SyncTaskExecutor, "get_instance",
        lambda: SimpleNamespace(start=lambda: False),
    )

    def fake_dynamic(prefix, *keys, default=None, **kwargs):
        if prefix == "media_cache" and keys and keys[0] == "enabled":
            return False
        return default

    monkeypatch.setattr("config.config_util.get_dynamic_config_value", fake_dynamic)
    assert scheduler_mod.init_scheduler(None) is True

    jobs = {
        call.kwargs["id"]: call.kwargs
        for call in fake_scheduler.add_job.call_args_list
        if call.kwargs.get("id") in {"generate_video", "generate_video_xgy"}
    }
    assert jobs["generate_video"]["max_instances"] == 1
    assert jobs["generate_video_xgy"]["max_instances"] == 2
    for job_id in ("generate_video", "generate_video_xgy"):
        assert jobs[job_id]["coalesce"] is True
        assert jobs[job_id]["replace_existing"] is True
        assert jobs[job_id]["trigger"].interval.total_seconds() == 5
    fake_scheduler.start.assert_called_once()
