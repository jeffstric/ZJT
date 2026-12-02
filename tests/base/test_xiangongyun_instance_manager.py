"""仙宫云实例生命周期管理器：开机保障、活跃任务保护、空闲自动关机、一键开通。"""
import os
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import requests

from config.constant import (
    XGY_PROVISION_DATA_CENTER_ID,
    XGY_PROVISION_IMAGE,
    XGY_PROVISION_IMAGE_TYPE,
    XGY_PROVISION_GPU_COUNT,
)
from task.visual_drivers.xiangongyun_instance_manager import (
    XiangongyunApiError,
    XiangongyunInstanceManager,
)

MODULE = "task.visual_drivers.xiangongyun_instance_manager"
UUID = "u4w430fjwu5avcqw"
COMFYUI_BASE = f"https://{UUID}-8188.container.x-gpu.com"


@pytest.fixture(autouse=True)
def _isolated_provision_config():
    """本文件不读真实动态配置：一律回落调用方传入的默认值。

    deploy_instance 的机型/机房/镜像走 get_dynamic_config_value；不隔离的话测试会去连
    真实数据库或读 YAML，断言就不再只取决于被 patch 的常量。覆盖用例自行 patch 返回值。
    """
    with patch(f"{MODULE}.get_dynamic_config_value", side_effect=lambda *keys, default=None: default):
        yield


def patch_provision_config(**overrides):
    """让 deploy_instance 的动态配置读取返回指定值；未覆盖的字段回落传入的默认值。"""
    def fake(*keys, default=None):
        return overrides.get(".".join(keys[2:]), default)
    return patch(f"{MODULE}.get_dynamic_config_value", side_effect=fake)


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
         patch.object(manager, "boot_timeout_seconds", 0.01):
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

def _state(manager, instance_uuid=UUID):
    with manager._lock:
        return manager._state(instance_uuid)


def _prime_idle(manager, idle_seconds=3600):
    """把该实例 last_activity 拨回过去，构造已空闲状态。"""
    _state(manager).last_activity = time.time() - idle_seconds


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
    assert _state(manager).status_cache == "shutdown"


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
    assert _state(manager).status_cache != "shutdown"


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
        _state(manager).status_cache = "running"  # 模拟继承的父进程缓存
        _state(manager).status_cached_at = 0.0    # 置 0 排除 TTL 干扰，锁死缓存语义
    manager._owner_pid = os.getpid() + 1
    with patch(f"{MODULE}.time.sleep"):
        status = manager.query_instance_status()
    assert status == "shutdown"        # 直查 API，未用缓存
    assert _state(manager).status_cache == "running"  # 未回写继承的父进程缓存


def test_forked_child_never_starts_watchdog():
    """fork 子进程内 task_started 不得启动看门狗线程（继承的锁可能被父进程持有）"""
    import threading
    manager = patch_config(make_manager())
    manager._owner_pid = os.getpid() + 1
    threads_before = threading.enumerate()
    manager.task_started()
    threads_after = threading.enumerate()
    assert manager._watchdog_started is False
    assert len(threads_after) == len(threads_before)  # 没有新线程


# ==================== 一键开通（deploy 公开镜像） ====================

def test_xiangongyun_api_error_is_runtime_error_subclass():
    """XiangongyunApiError 必须是 RuntimeError 子类：
    既有 except (requests.RequestException, RuntimeError) 调用点兼容性锁定"""
    assert issubclass(XiangongyunApiError, RuntimeError)


def test_deploy_instance_sends_provision_body_and_parses_id():
    manager = make_manager()
    manager._api_post = MagicMock(return_value={"id": "newinst123"})
    with patch(f"{MODULE}.XGY_PROVISION_GPU_MODEL", "Test GPU 4090"), \
         patch(f"{MODULE}.XGY_PROVISION_GPU_COUNT", 2), \
         patch(f"{MODULE}.XGY_PROVISION_DATA_CENTER_ID", 5), \
         patch(f"{MODULE}.XGY_PROVISION_IMAGE", "img-abc"), \
         patch(f"{MODULE}.XGY_PROVISION_IMAGE_TYPE", "community"), \
         patch(f"{MODULE}.XGY_PROVISION_NAME_PREFIX", "zjt-test"):
        uuid = manager.deploy_instance("user-token", "https://api.xiangongyun.com")
    assert uuid == "newinst123"
    args, kwargs = manager._api_post.call_args
    assert args[0] == "https://api.xiangongyun.com"
    assert args[1] == "user-token"
    assert args[2] == "/open/instance/deploy"
    body = args[3]
    assert body["gpu_model"] == "Test GPU 4090"
    assert body["gpu_count"] == 2
    assert body["data_center_id"] == 5  # 必传：缺省时平台误报"可用GPU不足"（2026-11-23 实测）
    assert body["image"] == "img-abc"
    assert body["image_type"] == "community"
    assert body["name"].startswith("zjt-test-")  # 未传 name 时默认前缀+日期


def test_deploy_instance_takes_provision_settings_from_dynamic_config():
    """镜像/类型/机型/机房以后台动态配置为准：换镜像不需要改代码发版"""
    manager = make_manager()
    manager._api_post = MagicMock(return_value={"id": "cfg-driven"})
    with patch_provision_config(
        image="img-10dce1bb", image_type="private",
        gpu_model="NVIDIA GeForce RTX 4090 D 48G", data_center_id="2",
    ):
        uuid = manager.deploy_instance("tok", "https://api.xiangongyun.com")
    assert uuid == "cfg-driven"
    body = manager._api_post.call_args.args[3]
    assert body["image"] == "img-10dce1bb"
    assert body["image_type"] == "private"
    assert body["gpu_model"] == "NVIDIA GeForce RTX 4090 D 48G"
    assert body["data_center_id"] == 2  # 后台存的是字符串，发给平台必须是整数
    assert body["gpu_count"] == XGY_PROVISION_GPU_COUNT  # 卡数不开放配置，保持常量
    assert body["name"].startswith("zjt-auto-provision-")


def test_deploy_instance_falls_back_to_defaults_on_blank_or_invalid_settings():
    """空值、非法镜像类型、非整数机房一律回落常量默认值，不把坏配置透传给平台"""
    manager = make_manager()
    manager._api_post = MagicMock(return_value={"id": "fallback"})
    with patch_provision_config(image="  ", image_type="whatever", gpu_model="", data_center_id="zhejiang"):
        manager.deploy_instance("tok", "https://api.xiangongyun.com")
    body = manager._api_post.call_args.args[3]
    assert body["image"] == XGY_PROVISION_IMAGE
    assert body["image_type"] == XGY_PROVISION_IMAGE_TYPE
    assert body["data_center_id"] == XGY_PROVISION_DATA_CENTER_ID


def test_deploy_instance_normalizes_case_and_spaces_in_settings():
    """后台录入的大小写与首尾空格不原样透传给平台"""
    manager = make_manager()
    manager._api_post = MagicMock(return_value={"id": "normalized"})
    with patch_provision_config(image_type=" Community ", image=" img-x ", data_center_id=" 3 "):
        manager.deploy_instance("tok", "https://api.xiangongyun.com")
    body = manager._api_post.call_args.args[3]
    assert body["image_type"] == "community"
    assert body["image"] == "img-x"
    assert body["data_center_id"] == 3


@pytest.mark.parametrize("payload,expected", [
    ({"id": "a1"}, "a1"),
    ({"instance_id": "a2"}, "a2"),
    ({"instanceId": "a3"}, "a3"),
    ({"uuid": "a4"}, "a4"),
    ({"instance": {"id": "a5"}}, "a5"),
    ("a6", "a6"),
])
def test_deploy_instance_parses_alternative_response_shapes(payload, expected):
    """deploy 响应字段名未见于平台文档：防御性解析多种形态"""
    manager = make_manager()
    manager._api_post = MagicMock(return_value=payload)
    assert manager.deploy_instance("tok", "https://api.xiangongyun.com") == expected


def test_deploy_instance_missing_instance_id_raises():
    manager = make_manager()
    manager._api_post = MagicMock(return_value={"foo": "bar"})
    with pytest.raises(RuntimeError, match="实例 ID"):
        manager.deploy_instance("tok", "https://api.xiangongyun.com")


def test_deploy_instance_platform_error_propagates_with_code_msg():
    manager = make_manager()
    manager._api_post = MagicMock(side_effect=XiangongyunApiError(
        "仙宫云 API 业务错误: code=1002, msg=余额不足", code=1002, msg="余额不足"))
    with pytest.raises(XiangongyunApiError) as exc_info:
        manager.deploy_instance("tok", "https://api.xiangongyun.com")
    assert exc_info.value.code == 1002
    assert exc_info.value.msg == "余额不足"


def test_destroy_instance_calls_shutdown_destroy():
    manager = make_manager()
    manager._api_post = MagicMock(return_value={})
    result = manager.destroy_instance("tok", "https://api.xiangongyun.com", "deadinst123")
    assert result == {}
    args, _ = manager._api_post.call_args
    assert args[0] == "https://api.xiangongyun.com"
    assert args[1] == "tok"
    assert args[2] == "/open/instance/shutdown_destroy"
    assert args[3] == {"id": "deadinst123"}


def test_api_get_success_false_raises_api_error_with_code_msg():
    """HTTP 200 但 success=false：错误响应 {code, msg} 需保留在异常上"""
    manager = make_manager()
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"success": False, "code": 1000, "msg": "访问令牌为空"}
    with patch(f"{MODULE}.requests.get", return_value=resp):
        with pytest.raises(XiangongyunApiError) as exc_info:
            manager._api_get("https://api.xiangongyun.com", "tok", "/open/instance/x")
    assert exc_info.value.code == 1000
    assert exc_info.value.msg == "访问令牌为空"


def test_api_get_http_error_with_platform_body_raises_api_error():
    """平台业务错误随 4xx 状态码返回时，从响应体提取 code/msg（供端点层翻译文案）"""
    manager = make_manager()
    resp = MagicMock(status_code=401)
    resp.json.return_value = {"success": False, "code": 1001, "msg": "令牌无效"}
    resp.text = '{"success": false, "code": 1001, "msg": "令牌无效"}'
    http_error = requests.HTTPError("401 Client Error")
    http_error.response = resp
    resp.raise_for_status.side_effect = http_error
    with patch(f"{MODULE}.requests.get", return_value=resp):
        with pytest.raises(XiangongyunApiError) as exc_info:
            manager._api_get("https://api.xiangongyun.com", "bad", "/open/instance/x")
    assert exc_info.value.code == 1001
    assert exc_info.value.msg == "令牌无效"
    assert "令牌无效" in exc_info.value.body  # body 保留原文（boot 幂等判定依赖）


def test_api_get_non_platform_http_error_reraises_original():
    """非平台形态的 HTTP 错误（非 JSON/非 success:false 体）维持原 HTTPError"""
    manager = make_manager()
    resp = MagicMock(status_code=502)
    resp.json.side_effect = ValueError("not json")
    http_error = requests.HTTPError("502 Bad Gateway")
    http_error.response = resp
    resp.raise_for_status.side_effect = http_error
    with patch(f"{MODULE}.requests.get", return_value=resp):
        with pytest.raises(requests.HTTPError):
            manager._api_get("https://api.xiangongyun.com", "tok", "/open/instance/x")


def test_probe_provision_status_booting_skips_comfy_probe():
    manager = make_manager()
    manager._api_get = MagicMock(return_value={"status": "booting"})
    with patch(f"{MODULE}.requests.get") as mock_get:
        result = manager.probe_provision_status("tok", "https://api.xiangongyun.com", UUID)
    assert result == {"status": "booting", "comfy_ready": False}
    mock_get.assert_not_called()  # 未 running 不探测 ComfyUI


def test_probe_provision_status_running_and_comfy_ready():
    manager = make_manager()
    manager._api_get = MagicMock(return_value={"status": "running"})
    with patch(f"{MODULE}.requests.get") as mock_get:
        mock_get.return_value = SimpleNamespace(status_code=200)
        result = manager.probe_provision_status("tok", "https://api.xiangongyun.com", UUID)
    assert result == {"status": "running", "comfy_ready": True}
    assert COMFYUI_BASE in str(mock_get.call_args)  # 探测地址用容器公式


def test_probe_provision_status_comfy_not_ready_yet():
    manager = make_manager()
    manager._api_get = MagicMock(return_value={"status": "running"})
    with patch(f"{MODULE}.requests.get", side_effect=requests.RequestException("warming up")):
        result = manager.probe_provision_status("tok", "https://api.xiangongyun.com", UUID)
    assert result == {"status": "running", "comfy_ready": False}


def test_probe_provision_status_platform_failure_degrades():
    """平台查询失败降级为未知状态（前端视为继续等待），不中断开通流程"""
    manager = make_manager()
    manager._api_get = MagicMock(side_effect=requests.RequestException("platform down"))
    result = manager.probe_provision_status("tok", "https://api.xiangongyun.com", UUID)
    assert result == {"status": "", "comfy_ready": False}


def test_register_provisioned_instance_resets_state():
    """开通完成登记：清该实例状态缓存 + 重置独立空闲计时。"""
    manager = patch_config(make_manager())
    state = _state(manager, "newinst123")
    state.status_cache = "shutdown"
    state.status_cached_at = 123.0
    state.last_activity = 0.0
    manager.register_provisioned_instance("newinst123")
    assert state.status_cache is None
    assert state.status_cached_at == 0.0
    assert state.last_activity == pytest.approx(time.time(), abs=5)


def test_forked_child_register_provisioned_instance_noop():
    """fork 子进程登记 no-op：先 pid 守卫再碰锁，不回写父进程状态。"""
    manager = patch_config(make_manager())
    state = _state(manager, "newinst123")
    state.status_cache = "running"
    manager._owner_pid = os.getpid() + 1
    manager.register_provisioned_instance("newinst123")
    assert state.status_cache == "running"

