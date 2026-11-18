"""仙宫云实例生命周期管理器：开机保障、活跃任务保护、空闲自动关机。"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import requests

from task.visual_drivers.xiangongyun_instance_manager import XiangongyunInstanceManager

MODULE = "task.visual_drivers.xiangongyun_instance_manager"
UUID = "u4w430fjwu5avcqw"
COMFYUI_BASE = f"https://{UUID}-8188.container.x-gpu.com"


def make_manager():
    """全新管理器实例（不走模块单例，避免测试间状态串扰）"""
    return XiangongyunInstanceManager()


def patch_config(manager, idle_minutes=10.0):
    """固定 _read_config 输出（绕过动态配置读取）"""
    manager._read_config = MagicMock(return_value={
        "api_key": "test-token",
        "base_url": "https://api.xiangongyun.com",
        "instance_uuid": UUID,
        "idle_shutdown_minutes": idle_minutes,
    })
    return manager


def patch_platform_api(manager, status_sequence=None):
    """替换平台 API 静态方法与网络等待"""
    manager._api_get = MagicMock(side_effect=status_sequence or [{"status": "running"}])
    manager._api_post = MagicMock(return_value={})
    sleeps = []
    manager_sleep = patch(f"{MODULE}.time.sleep", side_effect=lambda s: sleeps.append(s))
    return manager, manager._api_get, manager._api_post


# ==================== 配置 ====================

def test_comfyui_base_url_formula():
    manager = patch_config(make_manager())
    assert manager.comfyui_base_url() == COMFYUI_BASE


def test_ensure_running_raises_without_config():
    manager = make_manager()
    manager._read_config = MagicMock(return_value={
        "api_key": "", "base_url": "https://api.xiangongyun.com",
        "instance_uuid": "", "idle_shutdown_minutes": 10.0,
    })
    with pytest.raises(RuntimeError, match="xiangongyun"):
        manager.ensure_running()


# ==================== 开机保障 ====================

def test_ensure_running_reuses_cached_running_state():
    manager = patch_config(make_manager())
    manager, api_get, api_post = patch_platform_api(manager)
    with patch(f"{MODULE}.requests.get") as mock_get:
        mock_get.return_value = SimpleNamespace(status_code=200)
        url = manager.ensure_running()
    assert url == COMFYUI_BASE
    api_post.assert_not_called()  # 已 running，无需开机


def test_ensure_running_boots_when_shutdown():
    manager = patch_config(make_manager())
    # 第一次查询 shutdown → 触发 boot → 轮询第二次 running
    manager, api_get, api_post = patch_platform_api(
        manager, status_sequence=[{"status": "shutdown"}, {"status": "running"}]
    )
    with patch(f"{MODULE}.requests.get") as mock_get, \
         patch(f"{MODULE}.time.sleep") as mock_sleep:
        mock_get.return_value = SimpleNamespace(status_code=200)
        mock_sleep.side_effect = lambda s: None
        url = manager.ensure_running()
    assert url == COMFYUI_BASE
    api_post.assert_called_once()
    assert "/open/instance/boot" in str(api_post.call_args)
    assert api_get.call_count >= 2  # 关机态查询 + 轮询


def test_ensure_running_boot_timeout_raises():
    manager = patch_config(make_manager())
    # 轮询期间始终 shutdown（用 return_value 避免 mock 序列耗尽抛 StopIteration）
    manager, api_get, _ = patch_platform_api(
        manager, status_sequence=None
    )
    manager._api_get = MagicMock(return_value={"status": "shutdown"})
    with patch(f"{MODULE}.requests.get") as mock_get, \
         patch(f"{MODULE}.time.sleep"), \
         patch(f"{MODULE}.XGY_BOOT_TIMEOUT_SECONDS", 0.01):
        mock_get.return_value = SimpleNamespace(status_code=200)
        with pytest.raises(RuntimeError, match="开机超时"):
            manager.ensure_running()


def test_ensure_running_waits_for_comfyui_ready():
    manager = patch_config(make_manager())
    manager, api_get, _ = patch_platform_api(manager)
    # ComfyUI 前两次不可达，第三次 200
    responses = [
        SimpleNamespace(status_code=502),
        requests.RequestException("boom"),
        SimpleNamespace(status_code=200),
    ]
    with patch(f"{MODULE}.requests.get", side_effect=responses) as mock_get, \
         patch(f"{MODULE}.time.sleep") as mock_sleep:
        mock_sleep.side_effect = lambda s: None
        url = manager.ensure_running()
    assert url == COMFYUI_BASE
    assert mock_get.call_count == 3  # /system_stats 轮询到就绪


# ==================== 任务计数 ====================

def test_task_started_finishes_balance():
    manager = patch_config(make_manager())
    assert manager.active_tasks == 0
    manager.task_started()
    assert manager.active_tasks == 1
    manager.task_started()
    assert manager.active_tasks == 2
    manager.task_finished()
    manager.task_finished()
    assert manager.active_tasks == 0


def test_task_finished_never_negative():
    manager = patch_config(make_manager())
    manager.task_finished()
    assert manager.active_tasks == 0


# ==================== 空闲看门狗 ====================

def _prime_idle(manager, idle_seconds=3600):
    """把 last_activity 拨回过去，构造已空闲状态"""
    with patch(f"{MODULE}.time") as mock_time:
        mock_time.time.return_value = 1000.0
        manager._last_activity = 1000.0 - idle_seconds


def test_watchdog_no_shutdown_when_tasks_active():
    manager = patch_config(make_manager())
    manager._api_post = MagicMock()
    manager.task_started()
    _prime_idle(manager)
    manager._watchdog_tick()
    manager._api_post.assert_not_called()


def test_watchdog_no_shutdown_within_idle_window():
    manager = patch_config(make_manager(), idle_minutes=10.0)
    manager._api_post = MagicMock()
    _prime_idle(manager, idle_seconds=60)  # 仅空闲 1 分钟
    manager._watchdog_tick()
    manager._api_post.assert_not_called()


def test_watchdog_no_shutdown_when_comfyui_queue_busy():
    manager = patch_config(make_manager())
    manager._api_get = MagicMock(return_value={"status": "running"})
    manager._api_post = MagicMock()
    _prime_idle(manager)
    with patch(f"{MODULE}.requests.get") as mock_get:
        mock_get.return_value = SimpleNamespace(
            status_code=200,
            json=lambda: {"queue_running": [{"x": 1}], "queue_pending": []},
        )
        manager._watchdog_tick()
    manager._api_post.assert_not_called()


def test_watchdog_shutdowns_when_idle_and_queue_empty():
    manager = patch_config(make_manager())
    manager._api_get = MagicMock(return_value={"status": "running"})
    manager._api_post = MagicMock()
    _prime_idle(manager)
    with patch(f"{MODULE}.requests.get") as mock_get:
        mock_get.return_value = SimpleNamespace(
            status_code=200, json=lambda: {"queue_running": [], "queue_pending": []},
        )
        manager._watchdog_tick()
    manager._api_post.assert_called_once()
    assert "/open/instance/shutdown_release_gpu" in str(manager._api_post.call_args)
    # 关机后状态缓存失效（下一轮查询不会再误判 running）
    assert manager._status_cache == "shutdown"


def test_watchdog_skips_when_instance_not_running():
    manager = patch_config(make_manager())
    manager._api_get = MagicMock(return_value={"status": "shutdown"})
    manager._api_post = MagicMock()
    _prime_idle(manager)
    with patch(f"{MODULE}.requests.get"):
        manager._watchdog_tick()
    manager._api_post.assert_not_called()


def test_watchdog_shutdown_failure_keeps_retrying():
    manager = patch_config(make_manager())
    manager._api_get = MagicMock(return_value={"status": "running"})
    manager._api_post = MagicMock(side_effect=requests.RequestException("network down"))
    _prime_idle(manager)
    with patch(f"{MODULE}.requests.get") as mock_get, \
         patch(f"{MODULE}._send_alert") as mock_alert:
        mock_get.return_value = SimpleNamespace(
            status_code=200, json=lambda: {"queue_running": [], "queue_pending": []},
        )
        manager._watchdog_tick()
    manager._api_post.assert_called_once()
    mock_alert.assert_called_once()  # 关机失败发 Sentry 告警
    # 状态缓存未被置为 shutdown → 下一轮 tick 会再尝试
    assert manager._status_cache != "shutdown"


# ==================== fork 安全（pid 守卫，口径同 download_io_pool） ====================

def test_forked_child_task_counters_are_isolated_noop():
    """fork 子进程的计数调用必须 no-op 且不污染父进程状态（先于取锁判 pid）"""
    import os
    manager = patch_config(make_manager())
    manager.task_started()
    assert manager.active_tasks == 1
    # 模拟 fork 漂移：子进程内 pid 变了
    manager._owner_pid = os.getpid() + 1
    manager.task_started()
    manager.task_finished()
    manager.task_started()
    # 回到父进程视角：子进程的调用全部被忽略，计数没有变化
    manager._owner_pid = os.getpid()
    assert manager.active_tasks == 1


def test_forked_child_active_tasks_reads_zero():
    import os
    manager = patch_config(make_manager())
    manager.task_started()
    manager._owner_pid = os.getpid() + 1
    assert manager.active_tasks == 0


def test_forked_child_ensure_running_raises():
    """fork 子进程禁止 boot/关机（防与父进程竞态操作同一实例）"""
    import os
    manager = patch_config(make_manager())
    manager._owner_pid = os.getpid() + 1
    with pytest.raises(RuntimeError, match="主调度进程"):
        manager.ensure_running()


def test_forked_child_query_bypasses_shared_cache():
    """子进程查状态绕过继承的缓存，且不回写父进程状态"""
    import os
    manager = patch_config(make_manager())
    manager._api_get = MagicMock(return_value={"status": "shutdown"})
    with manager._lock:
        manager._status_cache = "running"  # 模拟继承的父进程缓存
        manager._status_cached_at = 0.0    # 置 0 排除 TTL 干扰，锁死缓存语义
    manager._owner_pid = os.getpid() + 1
    with patch(f"{MODULE}.time.sleep"):
        status = manager.query_instance_status()
    assert status == "shutdown"        # 直查 API，未用缓存
    assert manager._status_cache == "running"  # 未回写继承的父进程缓存


def test_forked_child_never_starts_watchdog():
    """fork 子进程内 task_started 不得启动看门狗线程（继承的锁可能被父进程持有）"""
    import os
    import threading
    manager = patch_config(make_manager())
    manager._owner_pid = os.getpid() + 1
    threads_before = threading.enumerate()
    manager.task_started()
    threads_after = threading.enumerate()
    assert manager._watchdog_started is False
    assert len(threads_after) == len(threads_before)  # 没有新线程

