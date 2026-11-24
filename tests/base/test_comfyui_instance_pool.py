"""通用自托管 ComfyUI 实例池：使用 fake adapter，不依赖任何真实平台。"""
import os
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from config.constant import (
    COMFYUI_INSTANCE_CIRCUIT_FAIL_THRESHOLD,
    COMFYUI_POOL_STRATEGY_ROUND_ROBIN,
)
from task.visual_drivers.comfyui_instance_pool import (
    BaseComfyUIInstanceManager,
    InstanceMember,
    InstancePoolBusyError,
    InstancePoolUnavailableError,
)

MODULE = "task.visual_drivers.comfyui_instance_pool"


class FakeInstanceManager(BaseComfyUIInstanceManager):
    config_prefix = "fake_comfyui"
    provider_name = "fake"
    api_base_default = "https://fake.example"
    status_poll_interval_seconds = 0
    boot_timeout_seconds = 1
    comfyui_ready_timeout_seconds = 1

    def __init__(self, instance_ids=("a", "b"), strategy="least_busy"):
        super().__init__()
        self.statuses = {instance_id: "running" for instance_id in instance_ids}
        self.queue_depths = {instance_id: 0 for instance_id in instance_ids}
        self.fail_boot = set()
        self.boot_calls = []
        self.shutdown_calls = []
        self._cfg = {
            "api_key": "token",
            "base_url": self.api_base_default,
            "instance_uuid": instance_ids[0] if instance_ids else "",
            "instances": [
                InstanceMember(self.provider_name, instance_id, slot)
                for slot, instance_id in enumerate(instance_ids)
            ],
            "pool_strategy": strategy,
            "idle_shutdown_minutes": 10,
        }

    def _read_config(self):
        return self._cfg

    def _ensure_watchdog(self):
        # 单测不创建真实 daemon 线程；fork/启动语义由 XGY 管理器测试覆盖。
        self._watchdog_started = True

    def _query_instance_status(self, member, cfg):
        return self.statuses.get(member.instance_id)

    def _request_boot(self, member, cfg):
        self.boot_calls.append(member.instance_id)
        if member.instance_id in self.fail_boot:
            raise RuntimeError("boot failed")
        self.statuses[member.instance_id] = "running"

    def _request_shutdown(self, member, cfg):
        self.shutdown_calls.append(member.instance_id)
        self.statuses[member.instance_id] = "shutdown"

    def _resolve_comfyui_base(self, member, cfg):
        return f"https://{member.instance_id}.comfyui.example"

    def _comfyui_queue_depth(self, comfyui_base):
        instance_id = comfyui_base.split("//", 1)[1].split(".", 1)[0]
        return self.queue_depths.get(instance_id)


@pytest.fixture(autouse=True)
def mock_ready_probe():
    with patch(f"{MODULE}.requests.get") as mock_get, \
         patch(f"{MODULE}.comfyui_instance_pool_db_lock", lambda _provider: nullcontext()):
        mock_get.return_value = SimpleNamespace(status_code=200)
        yield mock_get


def test_members_are_deduplicated_and_single_instance_keeps_queueing():
    manager = FakeInstanceManager(("a", "a"))
    assert manager.configured_instance_count() == 1
    manager.queue_depths["a"] = 2
    first = manager.acquire_instance("task-1")
    second = manager.acquire_instance("task-2")
    assert first[0] == second[0] == "a"
    assert manager.instance_active_tasks("a") == 2
    manager.release_instance("task-1", "a")
    manager.release_instance("task-2", "a")
    assert manager.active_tasks == 0


def test_least_busy_atomically_distributes_two_tasks():
    manager = FakeInstanceManager(("a", "b"))
    first = manager.acquire_instance("task-1")
    second = manager.acquire_instance("task-2")
    assert {first[0], second[0]} == {"a", "b"}
    assert manager.instance_active_tasks(first[0]) == 1
    assert manager.instance_active_tasks(second[0]) == 1


def test_round_robin_rotates_after_release():
    manager = FakeInstanceManager(("a", "b"), strategy=COMFYUI_POOL_STRATEGY_ROUND_ROBIN)
    first = manager.acquire_instance("task-1")[0]
    manager.release_instance("task-1", first)
    second = manager.acquire_instance("task-2")[0]
    manager.release_instance("task-2", second)
    third = manager.acquire_instance("task-3")[0]
    assert (first, second, third) == ("a", "b", "a")


def test_failed_boot_releases_reservation_and_exclude_selects_other_instance():
    manager = FakeInstanceManager(("a", "b"))
    manager.fail_boot.add("a")
    manager.statuses["a"] = "shutdown"
    with pytest.raises(RuntimeError, match="boot failed"):
        manager.acquire_instance("task-1")
    assert manager.active_tasks == 0
    assert manager.task_binding("task-1") is None
    assert manager._states["a"].fail_count == 1
    assert manager.acquire_instance("task-1", exclude=("a",))[0] == "b"


def test_reserved_callback_runs_before_boot_and_failure_releases_reservation():
    manager = FakeInstanceManager(("a",))
    manager.statuses["a"] = "shutdown"
    events = []
    original_boot = manager._request_boot

    def boot_with_event(member, cfg):
        events.append(f"boot:{member.instance_id}")
        original_boot(member, cfg)

    manager._request_boot = boot_with_event
    instance_id, _ = manager.acquire_instance(
        "task-1", on_reserved=lambda reserved: events.append(f"reserved:{reserved}")
    )
    assert instance_id == "a"
    assert events[:2] == ["reserved:a", "boot:a"]

    def failing_callback(_reserved):
        raise RuntimeError("bind persistence failed")

    with pytest.raises(RuntimeError, match="bind persistence failed"):
        manager.acquire_instance("task-2", on_reserved=failing_callback)
    assert manager.active_tasks == 1
    assert manager.task_binding("task-2") is None


def test_circuit_skips_failed_instance_and_half_open_success_recovers():
    manager = FakeInstanceManager(("a", "b"))
    for _ in range(COMFYUI_INSTANCE_CIRCUIT_FAIL_THRESHOLD):
        manager.report_instance_failure("a", "test")
    assert manager.acquire_instance("task-1")[0] == "b"
    manager.release_instance("task-1", "b")

    manager._states["a"].circuit_open_until = 1.0
    assert manager.acquire_instance("task-2", exclude=("b",))[0] == "a"
    manager.report_instance_success("a")
    assert manager._states["a"].fail_count == 0
    assert manager._states["a"].circuit_open_until == 0


def test_busy_cooldown_is_independent_from_circuit():
    manager = FakeInstanceManager(("a", "b"))
    manager.report_instance_busy("a")
    assert manager._states["a"].fail_count == 0
    assert manager.acquire_instance("task-1")[0] == "b"


def test_queue_busy_tries_next_instance_without_failing_task():
    manager = FakeInstanceManager(("a", "b"))
    manager.queue_depths["a"] = 1
    assert manager.acquire_instance("task-1")[0] == "b"
    assert manager._states["a"].busy_until > 0
    assert manager._states["a"].fail_count == 0
    assert manager.active_tasks == 1


def test_release_is_idempotent_and_cannot_release_wrong_instance():
    manager = FakeInstanceManager(("a", "b"))
    manager.acquire_instance("task-1")
    manager.release_instance("task-1", "b")
    assert manager.instance_active_tasks("a") == 1
    manager.release_instance("task-1", "a")
    manager.release_instance("task-1", "a")
    assert manager.active_tasks == 0


def test_multi_instance_capacity_rejects_when_all_reserved():
    manager = FakeInstanceManager(("a", "b"))
    manager.acquire_instance("task-1")
    manager.acquire_instance("task-2")
    with pytest.raises(InstancePoolUnavailableError):
        manager.acquire_instance("task-3")


def test_watchdog_shutdown_is_independent_per_instance():
    manager = FakeInstanceManager(("a", "b"))
    manager.acquire_instance("task-a")
    manager.acquire_instance("task-b")
    manager.release_instance("task-b", "b")
    manager._states["a"].last_activity = 0
    manager._states["b"].last_activity = 0
    manager._watchdog_tick()
    assert manager.shutdown_calls == ["b"]
    assert manager.statuses["a"] == "running"
    assert manager.statuses["b"] == "shutdown"


def test_forked_child_cannot_acquire_and_release_is_noop():
    manager = FakeInstanceManager(("a",))
    manager.acquire_instance("task-1")
    manager._owner_pid = os.getpid() + 1
    with pytest.raises(RuntimeError, match="主调度进程"):
        manager.acquire_instance("task-2")
    manager.release_instance("task-1", "a")
    manager._owner_pid = os.getpid()
    assert manager.instance_active_tasks("a") == 1


def test_half_open_busy_releases_probe_for_later_retry():
    manager = FakeInstanceManager(("a", "b"))
    with manager._lock:
        manager._state("a")
    manager._states["a"].circuit_open_until = 1.0
    manager._states["a"].cooldown_seconds = 60
    manager.queue_depths["a"] = 1
    with pytest.raises(InstancePoolBusyError):
        manager.acquire_instance("task-1", exclude=("b",))
    assert manager._states["a"].half_open_in_flight is False

    manager.queue_depths["a"] = 0
    manager._states["a"].busy_until = 0
    assert manager.acquire_instance("task-2", exclude=("b",))[0] == "a"
    manager.report_instance_success("a")
    assert manager._states["a"].circuit_open_until == 0


def test_submission_failures_accumulate_until_actual_prompt_success():
    manager = FakeInstanceManager(("a",))
    manager.acquire_instance("task-1")
    manager.report_instance_failure("a", "upload failed")
    manager.release_instance("task-1", "a")
    manager.acquire_instance("task-2")
    assert manager._states["a"].fail_count == 1
    manager.report_instance_failure("a", "upload failed again")
    manager.release_instance("task-2", "a")
    assert manager._states["a"].fail_count == 2

    manager.acquire_instance("task-3")
    manager.report_instance_success("a")
    assert manager._states["a"].fail_count == 0


def test_restored_terminal_task_cannot_decrement_new_tasks_reservation():
    manager = FakeInstanceManager(("a",))
    manager.restore_task_binding("old-task", "a")
    assert manager.instance_active_tasks("a") == 1
    manager.restore_task_binding("old-task", "a")
    assert manager.instance_active_tasks("a") == 1

    manager.acquire_instance("new-task")
    assert manager.instance_active_tasks("a") == 2
    manager.release_instance("old-task", "a")
    assert manager.instance_active_tasks("a") == 1
    manager.release_instance("new-task", "a")
    assert manager.instance_active_tasks("a") == 0
