"""自托管实例池「拥堵回队」路径契约测试（2026-12-01 事故补覆盖）。

背景：实例池内实例全部熔断/忙碌时，驱动返回
``retry=True + retry_reason="UPSTREAM_CONGESTED"``，调度器走
``task/visual_task.py`` 的拥堵回队分支：任务回到 QUEUED、``next_trigger``
推后 30 秒，**且不消耗 try_count**（平台忙不是用户的错，不能按失败次数判死）。

事故复盘（2026-12-01 AutoDL Pro 槽位 0）：实例在平台侧已被释放，熔断打开后
任务走这条路径无限回队（当日 691 次），既不落终态也不退款；若实例永久失效
没有独立的不可重试信号，管理员还会被 409「实例仍有活跃任务」锁死。

本文件锁住三件事：
1. 拥堵回队不涨 try_count（"不消耗失败次数"是这条路径的核心契约）；
2. 回队延迟 = ``COMFYUI_INSTANCE_BUSY_COOLDOWN_SECONDS``（30s）；
3. 池内实例全部永久失效时错误类型是 DeadError（不可重试），与 BusyError 分开。
"""

from datetime import datetime, timedelta
from unittest.mock import MagicMock

from task import visual_task
from task.visual_drivers.comfyui_instance_pool import (
    InstancePoolBusyError,
    InstancePoolDeadError,
    InstancePoolUnavailableError,
)


def _setup(monkeypatch):
    """搭好回队落库所需的最小环境，返回 (transitions, task_updates)。"""
    transitions = []
    monkeypatch.setattr(
        visual_task.AIToolsModel,
        "transition_status",
        lambda rid, froms, to, **kw: transitions.append((rid, list(froms), to, kw)) or 1,
    )
    updates = []
    monkeypatch.setattr(
        visual_task.TasksModel,
        "update_by_task_id",
        lambda *a, **kw: updates.append((a, kw)),
    )
    return transitions, updates


def test_congested_requeue_does_not_consume_try_count(monkeypatch):
    transitions, updates = _setup(monkeypatch)

    visual_task._requeue_upstream_congested(569, 30)

    # 不涨 try_count：任何 update 都不能带 try_count 字段
    for _args, kwargs in updates:
        assert "try_count" not in kwargs, "拥堵回队不得消耗失败重试次数"

    # 状态回滚到 PENDING（等待重新提交），且用 CAS 不覆盖取消终态
    assert transitions, "拥堵回队必须把 PROCESSING 回滚为 PENDING"
    _rid, froms, to, _kw = transitions[0]
    assert to == visual_task.AI_TOOL_STATUS_PENDING
    assert visual_task.AI_TOOL_STATUS_PROCESSING in froms

    # tasks 表回 QUEUED + 推后 next_trigger
    status_updates = [kw for _a, kw in updates if "status" in kw]
    assert status_updates
    assert status_updates[0]["status"] == visual_task.TASK_STATUS_QUEUED
    assert status_updates[0]["next_trigger"] is not None


def test_congested_requeue_uses_pool_busy_cooldown(monkeypatch):
    from config.constant import COMFYUI_INSTANCE_BUSY_COOLDOWN_SECONDS

    _transitions, updates = _setup(monkeypatch)

    visual_task._requeue_upstream_congested(569, COMFYUI_INSTANCE_BUSY_COOLDOWN_SECONDS)

    status_updates = [kw for _a, kw in updates if "status" in kw]
    assert status_updates
    delay = (status_updates[0]["next_trigger"] - datetime.now()).total_seconds()
    assert 0 < delay <= COMFYUI_INSTANCE_BUSY_COOLDOWN_SECONDS + 2


def test_congested_requeue_accepts_explicit_next_trigger(monkeypatch):
    """调用方已算好 next_trigger 时（如 RH 自定义延迟）必须原样使用。"""
    _transitions, updates = _setup(monkeypatch)
    target = datetime.now() + timedelta(seconds=99)

    visual_task._requeue_upstream_congested(569, 30, target)

    status_updates = [kw for _a, kw in updates if "status" in kw]
    assert status_updates[0]["next_trigger"] == target


def test_dead_error_is_distinct_from_busy_error():
    """池内实例全部永久失效 → DeadError（不可重试）；池满/熔断 → BusyError（可重试回队）。

    两者若混用：DeadError 走 BusyError 路径会让任务无限回队、永不落终态退款
    （2026-12-01 事故根因之一）。
    """
    assert issubclass(InstancePoolDeadError, InstancePoolUnavailableError)
    assert not issubclass(InstancePoolDeadError, InstancePoolBusyError)
    assert issubclass(InstancePoolBusyError, InstancePoolUnavailableError)


def test_requeue_helper_is_callable_without_driver_context(monkeypatch):
    """回队函数不得依赖驱动上下文（它可能在 acquire 失败后被调用）。"""
    transitions, updates = _setup(monkeypatch)
    assert callable(visual_task._requeue_upstream_congested)
    visual_task._requeue_upstream_congested(1, 30)
    assert transitions and updates
