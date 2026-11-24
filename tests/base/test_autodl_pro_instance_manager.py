"""AutoDL Pro 实例生命周期管理器：开机保障、余额防护、活跃任务保护、空闲自动关机、销毁。"""
import os
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import requests

from task.visual_drivers.autodl_pro_instance_manager import (
    AUTODL_PRO_API_BASE_DEFAULT,
    AutodlProApiError,
    AutodlProInstanceManager,
)

MODULE = "task.visual_drivers.autodl_pro_instance_manager"
UUID = "pro-76419909953e"
# snapshot.service_6006_domain 样例形态（域名自带 :8443 端口，官方端口文档示例为 https）
SNAPSHOT_DOMAIN = "u1-h1tr7dnhvxyvm4uacvq9.autodl.com:8443"
COMFYUI_BASE = f"https://{SNAPSHOT_DOMAIN}"
SNAPSHOT_DATA = {"service_6006_domain": SNAPSHOT_DOMAIN, "ssh_port": 34222}


def make_manager():
    """全新管理器实例（不走模块单例；不启动真实看门狗线程，避免全局 sleep mock 空转）"""
    manager = AutodlProInstanceManager()
    manager._ensure_watchdog = lambda: setattr(manager, "_watchdog_started", True)
    return manager


def patch_config(manager, idle_minutes=10.0, min_balance=2.0):
    """固定 _read_config 输出（绕过动态配置读取）"""
    manager._read_config = MagicMock(return_value={
        "api_key": "test-token",
        "base_url": AUTODL_PRO_API_BASE_DEFAULT,
        "instance_uuid": UUID,
        "idle_shutdown_minutes": idle_minutes,
        "min_balance_yuan": min_balance,
    })
    return manager


def prime_running_cache(manager):
    """预置 running 状态 + ComfyUI 地址缓存（命中后 ensure_running 不打平台）"""
    now = time.time()
    manager._status_cache = "running"
    manager._status_cached_at = now
    manager._comfyui_base_cache = COMFYUI_BASE
    manager._comfyui_base_cached_at = now
    return manager


def _prime_idle(manager, idle_seconds=3600):
    """把 last_activity 拨回过去，构造已空闲状态（用真实时钟，避免 patch-time 失真）"""
    manager._last_activity = time.time() - idle_seconds


# ==================== 配置 ====================

def test_is_configured_requires_api_key_and_uuid():
    manager = make_manager()
    manager._read_config = MagicMock(return_value={
        "api_key": "t", "base_url": AUTODL_PRO_API_BASE_DEFAULT,
        "instance_uuid": UUID, "idle_shutdown_minutes": 10.0, "min_balance_yuan": 2.0,
    })
    assert manager.is_configured() is True
    manager._read_config = MagicMock(return_value={
        "api_key": "", "base_url": AUTODL_PRO_API_BASE_DEFAULT,
        "instance_uuid": UUID, "idle_shutdown_minutes": 10.0, "min_balance_yuan": 2.0,
    })
    assert manager.is_configured() is False


def test_ensure_running_raises_without_config():
    manager = make_manager()
    manager._read_config = MagicMock(return_value={
        "api_key": "", "base_url": AUTODL_PRO_API_BASE_DEFAULT,
        "instance_uuid": "", "idle_shutdown_minutes": 10.0, "min_balance_yuan": 2.0,
    })
    with pytest.raises(RuntimeError, match="autodl_pro"):
        manager.ensure_running()


# ==================== 开机保障 ====================

def test_ensure_running_reuses_cached_running_state():
    manager = prime_running_cache(patch_config(make_manager()))
    manager._api_get_query = MagicMock()
    manager._api_post = MagicMock()
    url = manager.ensure_running()
    assert url == COMFYUI_BASE
    manager._api_get_query.assert_not_called()  # 状态与地址缓存均命中，无平台调用
    manager._api_post.assert_not_called()       # 已 running，无需开机


def test_ensure_running_boots_when_shutdown():
    manager = patch_config(make_manager())
    # 初始查询 shutdown → 触发开机 → 轮询 running → snapshot 返回 6006 域名
    manager._api_get_query = MagicMock(side_effect=["shutdown", "running", SNAPSHOT_DATA])
    manager._api_post = MagicMock(return_value={"assets": 5000})  # 余额 5 元 > 阈值 2 元
    with patch(f"{MODULE}.requests.get") as mock_get, \
         patch(f"{MODULE}.time.sleep") as mock_sleep:
        mock_get.return_value = SimpleNamespace(status_code=200)
        mock_sleep.side_effect = lambda s: None
        url = manager.ensure_running()
    assert url == COMFYUI_BASE
    # _api_post 依次调用：余额查询（开机闸门）→ power_on
    power_on_calls = [c for c in manager._api_post.call_args_list if "/power_on" in str(c)]
    assert len(power_on_calls) == 1
    # power_on 契约（位置参数：base_url, api_key, path, body）：payload=gpu + start_command
    sent = power_on_calls[0].args[3]
    assert sent["payload"] == "gpu"
    assert "/root/autodl_start.sh" in sent["start_command"]
    assert manager._api_get_query.call_count >= 3  # 状态 + 轮询 + snapshot


def test_ensure_running_boot_timeout_raises():
    manager = patch_config(make_manager())
    # 轮询期间始终 shutdown（用 return_value 避免 mock 序列耗尽抛 StopIteration）
    manager._api_get_query = MagicMock(return_value="shutdown")
    manager._api_post = MagicMock(return_value={"assets": 5000})
    with patch(f"{MODULE}.requests.get") as mock_get, \
         patch(f"{MODULE}.time.sleep"), \
         patch(f"{MODULE}.AUTODL_PRO_BOOT_TIMEOUT_SECONDS", 0.01):
        mock_get.return_value = SimpleNamespace(status_code=200)
        with pytest.raises(RuntimeError, match="开机超时"):
            manager.ensure_running()


def test_ensure_running_waits_for_comfyui_ready():
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(side_effect=["shutdown", "running", SNAPSHOT_DATA])
    manager._api_post = MagicMock(return_value={"assets": 5000})
    # ComfyUI 前两次不可达（502 / 网络异常），第三次 200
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
    assert manager._comfyui_base_cache == COMFYUI_BASE  # 就绪地址回写缓存


def test_ensure_running_falls_back_to_http_when_https_fails():
    """协议未实测：https 连接类失败每轮降级 http 重试，成功后缓存 http 地址"""
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(side_effect=["shutdown", "running", SNAPSHOT_DATA])
    manager._api_post = MagicMock(return_value={"assets": 5000})
    http_base = COMFYUI_BASE.replace("https://", "http://", 1)
    # https 每轮都网络异常，http 第一次就 200
    responses = [requests.RequestException("ssl broken"),
                 SimpleNamespace(status_code=200)]
    with patch(f"{MODULE}.requests.get", side_effect=responses), \
         patch(f"{MODULE}.time.sleep") as mock_sleep:
        mock_sleep.side_effect = lambda s: None
        url = manager.ensure_running()
    assert url == http_base
    assert manager._comfyui_base_cache == http_base  # 降级地址同步进缓存


def test_ensure_running_raises_without_snapshot_domain():
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(side_effect=["shutdown", "running", {}])
    manager._api_post = MagicMock(return_value={"assets": 5000})
    with patch(f"{MODULE}.requests.get"), \
         patch(f"{MODULE}.time.sleep"):
        with pytest.raises(RuntimeError, match="service_6006_domain"):
            manager.ensure_running()


def test_ensure_running_snapshot_failure_falls_back_to_cached_base():
    """snapshot 查询失败但地址缓存仍有效 → 宽限使用缓存地址（平台抖动不打断任务）"""
    manager = patch_config(make_manager())
    prime_running_cache(manager)
    # 状态缓存过期（30s TTL）→ 重新查状态（仍 running）→ snapshot 查询失败 → 缓存放行
    manager._status_cached_at = time.time() - 60
    manager._api_get_query = MagicMock(side_effect=["running", requests.RequestException("net down")])
    with patch(f"{MODULE}.requests.get") as mock_get, \
         patch(f"{MODULE}.time.sleep"):
        mock_get.return_value = SimpleNamespace(status_code=200)  # 就绪探测立即成功
        url = manager.ensure_running()
    assert url == COMFYUI_BASE


def test_ensure_running_raises_when_status_query_fails_without_cache():
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(side_effect=requests.RequestException("net down"))
    with pytest.raises(RuntimeError, match="查询 AutoDL 实例状态失败"):
        manager.ensure_running()


# ==================== 余额防护（AutoDL 欠费不停机，开机前必须拦截） ====================

def test_boot_blocked_when_balance_below_threshold():
    manager = patch_config(make_manager(), min_balance=2.0)
    manager._api_get_query = MagicMock(return_value="shutdown")
    manager._api_post = MagicMock()
    manager._query_balance_yuan = MagicMock(return_value=1.0)  # 1 元 < 2 元阈值
    with pytest.raises(RuntimeError, match="余额不足"):
        manager.ensure_running()
    manager._api_post.assert_not_called()  # 开机请求未发出


def test_boot_allowed_when_balance_above_threshold():
    manager = patch_config(make_manager(), min_balance=2.0)
    manager._api_get_query = MagicMock(side_effect=["shutdown", "running", SNAPSHOT_DATA])
    manager._api_post = MagicMock(return_value={"assets": 5000})
    manager._query_balance_yuan = MagicMock(return_value=5.0)
    with patch(f"{MODULE}.requests.get") as mock_get, \
         patch(f"{MODULE}.time.sleep"):
        mock_get.return_value = SimpleNamespace(status_code=200)
        url = manager.ensure_running()
    assert url == COMFYUI_BASE
    manager._query_balance_yuan.assert_called_once()


def test_boot_gate_disabled_when_threshold_zero():
    manager = patch_config(make_manager(), min_balance=0.0)
    manager._api_get_query = MagicMock(side_effect=["shutdown", "running", SNAPSHOT_DATA])
    manager._api_post = MagicMock(return_value={"assets": 5000})
    manager._query_balance_yuan = MagicMock()
    with patch(f"{MODULE}.requests.get") as mock_get, \
         patch(f"{MODULE}.time.sleep"):
        mock_get.return_value = SimpleNamespace(status_code=200)
        manager.ensure_running()
    manager._query_balance_yuan.assert_not_called()  # 阈值 ≤0 禁用闸门，不查余额


def test_balance_query_parses_assets_divisor():
    manager = patch_config(make_manager())
    manager._api_post = MagicMock(return_value={"assets": 5000, "accumulate": 100})
    assert manager._query_balance_yuan(manager._read_config()) == pytest.approx(5.0)


def test_balance_query_failure_returns_none():
    manager = patch_config(make_manager())
    manager._api_post = MagicMock(side_effect=requests.RequestException("net down"))
    assert manager._query_balance_yuan(manager._read_config()) is None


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

def test_watchdog_no_shutdown_when_tasks_active():
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock()
    manager._api_post = MagicMock()
    manager._query_balance_yuan = MagicMock()
    manager.task_started()
    _prime_idle(manager)
    manager._watchdog_tick()
    manager._api_get_query.assert_not_called()  # 活跃任务 >0 时连状态查询都不做
    manager._api_post.assert_not_called()


def test_watchdog_no_shutdown_within_idle_window():
    manager = patch_config(make_manager(), idle_minutes=10.0)
    manager._api_get_query = MagicMock()
    manager._api_post = MagicMock()
    _prime_idle(manager, idle_seconds=60)  # 仅空闲 1 分钟
    manager._watchdog_tick()
    manager._api_get_query.assert_not_called()
    manager._api_post.assert_not_called()


def test_watchdog_no_shutdown_when_comfyui_queue_busy():
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(return_value="running")
    manager._api_post = MagicMock()
    manager._query_balance_yuan = MagicMock(return_value=None)
    manager._comfyui_base_cache = COMFYUI_BASE
    _prime_idle(manager)
    with patch(f"{MODULE}.requests.get") as mock_get:
        mock_get.return_value = SimpleNamespace(
            status_code=200,
            json=lambda: {"queue_running": [{"x": 1}], "queue_pending": []},
        )
        manager._watchdog_tick()
    manager._api_post.assert_not_called()


def test_watchdog_no_shutdown_when_comfyui_base_not_cached():
    """地址未缓存（从未成功开机过）时保守不关机"""
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(return_value="running")
    manager._api_post = MagicMock()
    manager._query_balance_yuan = MagicMock(return_value=None)
    _prime_idle(manager)
    manager._watchdog_tick()
    manager._api_post.assert_not_called()


def test_watchdog_shutdowns_when_idle_and_queue_empty():
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(return_value="running")
    manager._api_post = MagicMock()
    manager._query_balance_yuan = MagicMock(return_value=None)
    manager._comfyui_base_cache = COMFYUI_BASE
    _prime_idle(manager)
    with patch(f"{MODULE}.requests.get") as mock_get:
        mock_get.return_value = SimpleNamespace(
            status_code=200, json=lambda: {"queue_running": [], "queue_pending": []},
        )
        manager._watchdog_tick()
    manager._api_post.assert_called_once()
    assert "/power_off" in str(manager._api_post.call_args)
    # 关机后状态缓存失效（下一轮查询不会再误判 running）
    assert manager._status_cache == "shutdown"


def test_watchdog_skips_when_instance_not_running():
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(return_value="shutdown")
    manager._api_post = MagicMock()
    _prime_idle(manager)
    with patch(f"{MODULE}.requests.get"):
        manager._watchdog_tick()
    manager._api_post.assert_not_called()


def test_watchdog_shutdown_failure_keeps_retrying():
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(return_value="running")
    manager._api_post = MagicMock(side_effect=requests.RequestException("network down"))
    manager._query_balance_yuan = MagicMock(return_value=None)
    manager._comfyui_base_cache = COMFYUI_BASE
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


def test_watchdog_alerts_low_balance_throttled():
    """余额低于阈值时告警（AutoDL 欠费不停机），且节流防止看门狗每分钟刷屏"""
    manager = patch_config(make_manager(), min_balance=2.0)
    manager._api_get_query = MagicMock(return_value="running")
    manager._api_post = MagicMock()
    manager._query_balance_yuan = MagicMock(return_value=1.0)  # 1 元 < 2 元
    manager._comfyui_base_cache = COMFYUI_BASE
    _prime_idle(manager)
    with patch(f"{MODULE}.requests.get") as mock_get, \
         patch(f"{MODULE}._send_alert") as mock_alert:
        mock_get.return_value = SimpleNamespace(
            status_code=200, json=lambda: {"queue_running": [], "queue_pending": []},
        )
        manager._watchdog_tick()  # 低余额告警 + 正常空闲关机
        assert mock_alert.call_count == 1
        # 节流：紧接的第二轮告警被抑制
        manager._last_balance_alert_at = 0.0  # 重置节流窗口再触发一次
        manager._alert_low_balance(1.0, 2.0)
        manager._alert_low_balance(1.0, 2.0)  # 300s 内第二次 → 被节流
        assert mock_alert.call_count == 2
    manager._api_post.assert_called_once()  # 低余额走告警而非强杀，关机仍按空闲路径


# ==================== 销毁（power_off → release，一键开通/清理配套） ====================

def test_destroy_instance_powers_off_then_releases():
    manager = make_manager()
    manager._api_post = MagicMock(return_value=None)
    with patch(f"{MODULE}.time.sleep"):
        manager.destroy_instance("tok", AUTODL_PRO_API_BASE_DEFAULT, UUID)
    paths = [call.kwargs.get("path") or call.args[2] for call in manager._api_post.call_args_list]
    assert any("/power_off" in p for p in paths)
    assert any("/release" in p for p in paths)
    assert paths.index([p for p in paths if "/power_off" in p][0]) < \
        paths.index([p for p in paths if "/release" in p][0])  # 先关机后释放


def test_destroy_instance_tolerates_already_shutdown_error():
    """已关机时重复 power_off 的平台拒绝被容忍，继续 release"""
    manager = make_manager()
    manager._api_post = MagicMock(side_effect=[
        AutodlProApiError("already shutdown", code="Error", msg="已关机", body='{"msg":"shutdown"}'),
        None,
    ])
    with patch(f"{MODULE}.time.sleep"):
        manager.destroy_instance("tok", AUTODL_PRO_API_BASE_DEFAULT, UUID)  # 不抛


def test_destroy_instance_power_off_error_propagates():
    manager = make_manager()
    manager._api_post = MagicMock(side_effect=requests.RequestException("net down"))
    with patch(f"{MODULE}.time.sleep"):
        with pytest.raises(requests.RequestException):
            manager.destroy_instance("tok", AUTODL_PRO_API_BASE_DEFAULT, UUID)


# ==================== 平台 API 封装与错误解析 ====================

def test_autodl_pro_api_error_is_runtime_error_subclass():
    """AutodlProApiError 必须是 RuntimeError 子类：
    既有 except (requests.RequestException, RuntimeError) 调用点兼容性锁定"""
    assert issubclass(AutodlProApiError, RuntimeError)


def _mock_http_response(payload, status_error=None):
    resp = SimpleNamespace(
        json=lambda: payload,
        text='{"fake": true}',
        raise_for_status=lambda: (_ for _ in ()).throw(status_error) if status_error else None,
    )
    return resp


def test_api_post_non_success_code_raises_with_code_msg():
    with patch(f"{MODULE}.requests.post") as mock_post:
        mock_post.return_value = _mock_http_response({"code": "InvalidToken", "msg": "bad token"})
        with pytest.raises(AutodlProApiError) as exc_info:
            AutodlProInstanceManager._api_post(
                AUTODL_PRO_API_BASE_DEFAULT, "tok", "/api/v1/dev/wallet/balance"
            )
    assert exc_info.value.code == "InvalidToken"
    assert exc_info.value.msg == "bad token"


def test_api_get_query_non_success_raises():
    with patch(f"{MODULE}.requests.get") as mock_get:
        mock_get.return_value = _mock_http_response({"code": "Error", "message": "boom"})
        with pytest.raises(AutodlProApiError) as exc_info:
            AutodlProInstanceManager._api_get_query(
                AUTODL_PRO_API_BASE_DEFAULT, "tok", "/api/v1/dev/instance/pro/status",
                {"instance_uuid": UUID},
            )
    assert exc_info.value.code == "Error"
    assert exc_info.value.msg == "boom"


def test_api_post_http_error_with_platform_body_raises_api_error():
    """HTTP 4xx/5xx 且响应体为平台错误形态 → 提取 code/msg 抛业务错误"""
    exc = requests.HTTPError("500 Server Error")
    exc.response = SimpleNamespace(
        json=lambda: {"code": "NoStock", "msg": "GPU 库存不足"},
        text='{"code": "NoStock"}',
    )
    with patch(f"{MODULE}.requests.post", side_effect=exc):
        with pytest.raises(AutodlProApiError) as exc_info:
            AutodlProInstanceManager._api_post(
                AUTODL_PRO_API_BASE_DEFAULT, "tok", "/api/v1/dev/instance/pro/power_on",
                {"instance_uuid": UUID, "payload": "gpu"},
            )
    assert exc_info.value.msg == "GPU 库存不足"


def test_api_post_http_error_non_platform_reraises_original():
    """纯网络层 HTTP 错误（非 JSON 体）→ 维持原 HTTPError 不吞"""
    exc = requests.HTTPError("502 Bad Gateway")
    exc.response = SimpleNamespace(json=lambda: (_ for _ in ()).throw(ValueError("not json")))
    with patch(f"{MODULE}.requests.post", side_effect=exc):
        with pytest.raises(requests.HTTPError):
            AutodlProInstanceManager._api_post(
                AUTODL_PRO_API_BASE_DEFAULT, "tok", "/api/v1/dev/wallet/balance"
            )


def test_power_on_body_includes_start_command_contract():
    """power_on 请求体契约锁定（payload=gpu + start_command 幂等脚本）"""
    manager = patch_config(make_manager())
    captured = {}
    manager._api_post = MagicMock(side_effect=lambda base, key, path, body=None, timeout=30.0:
                                  captured.update(path=path, body=body))
    manager._query_balance_yuan = MagicMock(return_value=10.0)
    manager._api_get_query = MagicMock(side_effect=["shutdown", "running"])
    with patch(f"{MODULE}.time.sleep"):
        manager._boot_instance(manager._read_config())
    assert captured["path"].endswith("/power_on")
    assert captured["body"]["instance_uuid"] == UUID
    assert captured["body"]["payload"] == "gpu"
    assert captured["body"]["start_command"] == "bash /root/autodl_start.sh"


# ==================== fork 安全（pid 守卫，口径同 xiangongyun/download_io_pool） ====================

def test_forked_child_task_counters_are_isolated_noop():
    """fork 子进程的计数调用必须 no-op 且不污染父进程状态（先于取锁判 pid）"""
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
    manager = patch_config(make_manager())
    manager.task_started()
    manager._owner_pid = os.getpid() + 1
    assert manager.active_tasks == 0


def test_forked_child_ensure_running_raises():
    """fork 子进程禁止 power_on/关机（防与父进程竞态操作同一实例）"""
    manager = patch_config(make_manager())
    manager._owner_pid = os.getpid() + 1
    with pytest.raises(RuntimeError, match="主调度进程"):
        manager.ensure_running()


def test_forked_child_query_bypasses_shared_cache():
    """子进程查状态绕过继承的缓存，且不回写父进程状态"""
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(return_value="shutdown")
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
    manager = patch_config(make_manager())
    manager._owner_pid = os.getpid() + 1
    threads_before = threading.enumerate()
    manager.task_started()
    threads_after = threading.enumerate()
    assert manager._watchdog_started is False
    assert len(threads_after) == len(threads_before)  # 没有新线程
