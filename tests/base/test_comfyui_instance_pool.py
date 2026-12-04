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
    InstancePoolDeadError,
    InstancePoolUnavailableError,
)

MODULE = "task.visual_drivers.comfyui_instance_pool"


class InstanceGoneError(RuntimeError):
    """模拟平台侧"实例已不存在"的业务错误。"""


class FakeInstanceManager(BaseComfyUIInstanceManager):
    config_prefix = "fake_comfyui"
    provider_name = "fake"
    api_base_default = "https://fake.example"
    status_poll_interval_seconds = 0
    boot_timeout_seconds = 1
    comfyui_ready_timeout_seconds = 1

    def __init__(self, instance_ids=("a", "b"), strategy="least_busy", disabled_ids=()):
        super().__init__()
        self.statuses = {instance_id: "running" for instance_id in instance_ids}
        self.queue_depths = {instance_id: 0 for instance_id in instance_ids}
        self.fail_boot = set()
        # 模拟"平台侧实例已不存在"：查询状态时抛 InstanceGoneError。
        self.gone = set()
        self.boot_calls = []
        self.shutdown_calls = []
        self._cfg = {
            "api_key": "token",
            "base_url": self.api_base_default,
            "instance_uuid": instance_ids[0] if instance_ids else "",
            "instances": [
                InstanceMember(
                    self.provider_name, instance_id, slot, "",
                    instance_id in set(disabled_ids),
                )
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
        if member.instance_id in self.gone:
            raise InstanceGoneError(f"未查询到相关实例: {member.instance_id}")
        return self.statuses.get(member.instance_id)

    def _is_permanent_failure(self, exc):
        return isinstance(exc, InstanceGoneError)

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


# ==================== 永久失效实例（平台侧已不存在） ====================


def test_permanent_failure_marks_dead_and_raises_dead_error():
    manager = FakeInstanceManager(("a",))
    manager.gone.add("a")
    with pytest.raises(InstancePoolDeadError):
        manager.query_instance_status("a")
    assert manager._states["a"].permanently_dead is True
    assert manager._states["a"].dead_reason


def test_dead_instance_is_skipped_and_live_instance_takes_over():
    manager = FakeInstanceManager(("a", "b"))
    manager.gone.add("a")
    # 探测 a 时被标记为永久失效，随后分配应直接落到 b。
    with pytest.raises(InstancePoolDeadError):
        manager.query_instance_status("a")
    assert manager.acquire_instance("task-1")[0] == "b"


def test_all_dead_instances_raise_dead_error_not_busy_error():
    manager = FakeInstanceManager(("a",))
    manager.gone.add("a")
    with pytest.raises(InstancePoolDeadError):
        manager.acquire_instance("task-1")
    # 不可重试语义：不是 BusyError（BusyError 会走拥堵回队、不消耗 try_count）。
    assert not isinstance(InstancePoolDeadError("x"), InstancePoolBusyError)


def test_dead_instance_does_not_reopen_circuit_on_repeated_failures():
    manager = FakeInstanceManager(("a",))
    manager.gone.add("a")
    with pytest.raises(InstancePoolDeadError):
        manager.query_instance_status("a")
    for _ in range(5):
        manager.report_instance_failure("a", "gone")
    assert manager._states["a"].fail_count == 0
    assert manager._states["a"].circuit_open_until == 0


def test_watchdog_skips_dead_instance_without_querying_platform():
    manager = FakeInstanceManager(("a",))
    manager.gone.add("a")
    with manager._lock:
        manager._state("a")
    manager._states["a"].last_activity = 0
    manager._watchdog_tick()
    assert manager.shutdown_calls == []


def test_register_provisioned_instance_clears_dead_marker():
    manager = FakeInstanceManager(("a",))
    manager.gone.add("a")
    with pytest.raises(InstancePoolDeadError):
        manager.query_instance_status("a")
    assert manager._states["a"].permanently_dead is True
    # 管理员重新保存槽位 = 显式表达"继续用这台"，允许重新探测平台侧状态。
    manager.register_provisioned_instance("a")
    assert manager._states["a"].permanently_dead is False


# ==================== 禁用实例 ====================


def test_disabled_instance_is_not_assigned():
    manager = FakeInstanceManager(("a", "b"), disabled_ids=("a",))
    assert manager.acquire_instance("task-1")[0] == "b"


def test_all_disabled_instances_raise_unavailable_error():
    manager = FakeInstanceManager(("a",), disabled_ids=("a",))
    with pytest.raises(InstancePoolUnavailableError) as excinfo:
        manager.acquire_instance("task-1")
    # 全部禁用属"等管理员恢复"，不能是 DeadError（那会立刻判死退款）。
    assert not isinstance(excinfo.value, InstancePoolDeadError)
    assert not isinstance(excinfo.value, InstancePoolBusyError)


# ==================== 看门狗：探不通 ≠ 繁忙 ====================


def test_watchdog_shuts_down_after_consecutive_unreachable_checks():
    """ComfyUI 探不通时不能刷新 last_activity（否则永不关机、实例空烧）。"""
    from config.constant import COMFYUI_INSTANCE_UNREACHABLE_SHUTDOWN_TICKS

    manager = FakeInstanceManager(("a",))
    with manager._lock:
        manager._state("a")
    manager.queue_depths["a"] = None  # /queue 不可达 = 服务已死
    manager._states["a"].last_activity = 0

    for _ in range(COMFYUI_INSTANCE_UNREACHABLE_SHUTDOWN_TICKS - 1):
        manager._watchdog_tick()
        assert manager.shutdown_calls == []
        assert manager._states["a"].last_activity == 0  # 探不通不得续命
    assert manager._states["a"].queue_unreachable_checks == (
        COMFYUI_INSTANCE_UNREACHABLE_SHUTDOWN_TICKS - 1
    )

    manager._watchdog_tick()
    assert manager.shutdown_calls == ["a"]
    assert manager.statuses["a"] == "shutdown"
    assert manager._states["a"].queue_unreachable_checks == 0
    # 关机后地址失效：就绪标记必须清空，否则管理页会显示「已关机但 ComfyUI 就绪」
    assert manager._states["a"].comfyui_base is None
    assert manager.get_instance_runtime("a")["comfyui_ready"] is False


def test_watchdog_unreachable_counter_resets_when_queue_reachable_again():
    manager = FakeInstanceManager(("a",))
    with manager._lock:
        manager._state("a")
    manager._states["a"].last_activity = 0
    manager.queue_depths["a"] = None
    manager._watchdog_tick()
    assert manager._states["a"].queue_unreachable_checks == 1

    # 服务恢复且队列有任务 → 计数清零、last_activity 续命、不关机
    manager.queue_depths["a"] = 2
    manager._watchdog_tick()
    assert manager._states["a"].queue_unreachable_checks == 0
    assert manager._states["a"].last_activity > 0
    assert manager.shutdown_calls == []


def test_watchdog_busy_queue_refreshes_activity_not_shutdown():
    manager = FakeInstanceManager(("a",))
    with manager._lock:
        manager._state("a")
    manager._states["a"].last_activity = 0
    manager.queue_depths["a"] = 2
    manager._watchdog_tick()
    assert manager.shutdown_calls == []
    assert manager._states["a"].last_activity > 0
    # 探活成功要缓存地址：管理页「ComfyUI 服务」列 = comfyui_ready（bool(comfyui_base)）
    assert manager._states["a"].comfyui_base == "https://a.comfyui.example"
    assert manager.get_instance_runtime("a")["comfyui_ready"] is True


# ==================== 自动关机总开关（idle_shutdown_enabled） ====================


def test_watchdog_skips_shutdown_when_idle_shutdown_disabled():
    """关闭自动关机后：即使空闲 + 队列空/探不通，也不关机、不探队列。"""
    manager = FakeInstanceManager(("a",))
    manager._cfg["idle_shutdown_enabled"] = False
    with manager._lock:
        manager._state("a")
    manager._states["a"].last_activity = 0

    # 队列空（正常关机条件）不关
    manager.queue_depths["a"] = 0
    manager._watchdog_tick()
    assert manager.shutdown_calls == []

    # 队列探不通（服务死亡路径）也不关
    manager.queue_depths["a"] = None
    for _ in range(5):
        manager._watchdog_tick()
    assert manager.shutdown_calls == []
    assert manager._states["a"].queue_unreachable_checks == 0  # 压根没探队列


def test_read_idle_shutdown_enabled_parses_switch(monkeypatch):
    manager = FakeInstanceManager(("a",))
    values = {"raw": True}

    def fake_dynamic(prefix, *keys, default=None):
        return values["raw"]

    monkeypatch.setattr(
        "task.visual_drivers.comfyui_instance_pool.get_dynamic_config_value", fake_dynamic,
    )
    assert manager._read_idle_shutdown_enabled() is True  # 未配置/布尔 True
    values["raw"] = "1"
    assert manager._read_idle_shutdown_enabled() is True
    for raw in ("0", "false", "OFF", "no"):
        values["raw"] = raw
        assert manager._read_idle_shutdown_enabled() is False


# ==================== 平台 running 但服务未起：兜底拉起 hook ====================


def test_ensure_running_invokes_service_start_hook_when_platform_already_running():
    """平台说 running（缓存过期）→ 通用层不再开机，但必须给平台一次兜底拉起机会。"""
    calls = []

    class HookManager(FakeInstanceManager):
        def _ensure_service_started(self, member, cfg, comfyui_base):
            calls.append((member.instance_id, comfyui_base))
            return True

    manager = HookManager(("a",))
    # 状态缓存过期，迫使走平台查询（返回 running）
    manager._states = {}
    manager.acquire_instance("task-1")
    manager.release_instance("task-1", "a")
    assert calls == [("a", "https://a.comfyui.example")]
    assert manager.boot_calls == []  # 已是 running，不重复开机


def test_ensure_running_does_not_call_service_start_hook_after_boot():
    """平台原本关机 → 本次开机已下发 start_command，不再走 SSH 兜底。"""
    calls = []

    class HookManager(FakeInstanceManager):
        def _ensure_service_started(self, member, cfg, comfyui_base):
            calls.append(member.instance_id)
            return True

    manager = HookManager(("a",))
    manager.statuses["a"] = "shutdown"
    manager.acquire_instance("task-1")
    assert manager.boot_calls == ["a"]
    assert calls == []



# ==================== 管理端手动关机 ====================


def test_shutdown_instance_stops_instance_and_keeps_it_in_pool():
    manager = FakeInstanceManager(("a",))
    result = manager.shutdown_instance("a")
    assert result["shutdown"] is True
    assert manager.shutdown_calls == ["a"]
    assert manager.statuses["a"] == "shutdown"
    # 实例仍在池里（没有被摘掉）。
    assert manager.configured_instance_count() == 1


def test_shutdown_instance_rejects_when_active_tasks_exist():
    manager = FakeInstanceManager(("a",))
    manager.acquire_instance("task-1")
    with pytest.raises(RuntimeError, match="活跃任务"):
        manager.shutdown_instance("a")
    assert manager.shutdown_calls == []


def test_shutdown_instance_is_noop_when_already_stopped():
    manager = FakeInstanceManager(("a",))
    manager.statuses["a"] = "shutdown"
    result = manager.shutdown_instance("a")
    assert result["shutdown"] is False
    assert manager.shutdown_calls == []
