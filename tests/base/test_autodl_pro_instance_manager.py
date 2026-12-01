"""AutoDL Pro（api.autodl.com 容器实例 Pro）实例池适配器：平台 hook、余额防护、
协议降级、销毁契约。

打桩边界统一在 ``manager._api_post`` / ``manager._api_get_query``（模块内 requests
封装），不触网；就绪探测打桩 ``requests.get``，开机轮询的 sleep 打桩在通用池模块
（``comfyui_instance_pool.time``）。通用池行为（成员解析/预留/熔断/看门狗）由
tests/base/test_comfyui_instance_pool.py 的 fake adapter 覆盖，本文件只锁 AutoDL
平台契约。平台契约（2026-11-22 调研）：power_on 收 payload=gpu + start_command；
power_off 关机停费；status/snapshot 为 GET + query string；响应封装
{"code": "Success", "data": ...}；ComfyUI 地址 = snapshot.service_6006_domain。
"""
import os
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import requests

import task.visual_drivers.autodl_pro_instance_manager as autodl_pro_module
from task.visual_drivers.autodl_pro_instance_manager import (
    AUTODL_PRO_API_BASE_DEFAULT,
    AutodlProApiError,
    AutodlProInstanceManager,
    autodl_pro_instance_manager,
)
from task.visual_drivers.comfyui_instance_pool import (
    InstanceMember,
    InstancePoolDeadError,
)
from task.visual_drivers.comfyui_instance_pool_registry import (
    get_pool_provider,
    list_pool_providers,
)

MODULE = "task.visual_drivers.autodl_pro_instance_manager"
POOL_MODULE = "task.visual_drivers.comfyui_instance_pool"
UUID = "pro-76419909953e"
SLOT1_ID = "pro-slot1abcd"
# snapshot.service_6006_domain 样例形态（域名自带 :8443 端口，官方端口文档示例为 https）
SNAPSHOT_DOMAIN = "u1-h1tr7dnhvxyvm4uacvq9.autodl.com:8443"
COMFYUI_BASE = f"https://{SNAPSHOT_DOMAIN}"
SNAPSHOT_DATA = {"service_6006_domain": SNAPSHOT_DOMAIN, "ssh_port": 34222}

FULL_CONFIG = {
    "api_key": "test-token",
    "base_url": AUTODL_PRO_API_BASE_DEFAULT,
    "instance_uuid": UUID,
    "instances": [InstanceMember("autodl_pro", UUID, 0)],
    "pool_strategy": "least_busy",
    "idle_shutdown_minutes": 10.0,
    "min_balance_yuan": 2.0,
}


def make_manager():
    """全新管理器实例（不走模块单例；不启动真实看门狗线程，避免全局 sleep mock 空转）"""
    manager = AutodlProInstanceManager()
    manager._ensure_watchdog = lambda: setattr(manager, "_watchdog_started", True)
    return manager


def patch_config(manager, **overrides):
    """固定 _read_config 输出（绕过动态配置读取）"""
    cfg = dict(FULL_CONFIG)
    cfg.update(overrides)
    manager._read_config = MagicMock(return_value=cfg)
    return manager


def install_fake_dynamic_config(monkeypatch, values):
    """同时替换通用池与 autodl_pro 两处模块级绑定（均为 from-import 固定绑定）"""

    def fake(prefix, *keys, default=None):
        dotted = ".".join((prefix,) + tuple(str(k) for k in keys))
        if dotted in values:
            return values[dotted]
        return default

    import task.visual_drivers.comfyui_instance_pool as pool_mod

    monkeypatch.setattr(pool_mod, "get_dynamic_config_value", fake)
    monkeypatch.setattr(autodl_pro_module, "get_dynamic_config_value", fake)
    return fake


def prime_running_state(manager):
    """预置成员 0 的 running 缓存（命中后 ensure_instance_running 不打平台）"""
    state = manager._state(UUID)
    state.status_cache = "running"
    state.status_cached_at = time.time()
    state.comfyui_base = COMFYUI_BASE
    return manager


class SimpleNamespaceResp:
    """requests.get 的最小响应替身（只用到 status_code）"""

    def __init__(self, status_code):
        self.status_code = status_code


# ==================== 配置与成员 ====================

def test_read_config_includes_min_balance_yuan(monkeypatch):
    install_fake_dynamic_config(monkeypatch, {
        "autodl_pro.api_key": "tok",
        "autodl_pro.instance_uuid": UUID,
        "autodl_pro.min_balance_yuan": "5.5",
    })
    manager = make_manager()
    cfg = manager._read_config()
    assert cfg["api_key"] == "tok"
    assert cfg["min_balance_yuan"] == 5.5
    assert cfg["base_url"].rstrip("/") == AUTODL_PRO_API_BASE_DEFAULT


def test_read_config_idle_shutdown_enabled_switch(monkeypatch):
    """自动关机总开关：默认启用；配置 0/false/off 关闭（关闭后看门狗不关机）。"""
    install_fake_dynamic_config(monkeypatch, {
        "autodl_pro.api_key": "tok",
        "autodl_pro.instance_uuid": UUID,
    })
    manager = make_manager()
    assert manager._read_config()["idle_shutdown_enabled"] is True

    for raw in ("0", "false", "off"):
        install_fake_dynamic_config(monkeypatch, {
            "autodl_pro.api_key": "tok",
            "autodl_pro.instance_uuid": UUID,
            "autodl_pro.idle_shutdown_enabled": raw,
        })
        assert manager._read_config()["idle_shutdown_enabled"] is False

    install_fake_dynamic_config(monkeypatch, {
        "autodl_pro.api_key": "tok",
        "autodl_pro.instance_uuid": UUID,
        "autodl_pro.idle_shutdown_enabled": "1",
    })
    assert manager._read_config()["idle_shutdown_enabled"] is True


def test_read_config_min_balance_invalid_falls_back_default(monkeypatch):
    install_fake_dynamic_config(monkeypatch, {
        "autodl_pro.api_key": "tok",
        "autodl_pro.instance_uuid": UUID,
        "autodl_pro.min_balance_yuan": "abc",
    })
    manager = make_manager()
    assert manager._read_config()["min_balance_yuan"] == 2.0


def test_read_config_collects_pool_slots(monkeypatch):
    install_fake_dynamic_config(monkeypatch, {
        "autodl_pro.api_key": "tok",
        "autodl_pro.instance_uuid": UUID,
        "autodl_pro.pool.1.instance_uuid": SLOT1_ID,
        "autodl_pro.pool.1.note": "5090 32G 档",
    })
    manager = make_manager()
    members = manager.pool_members()
    assert [m.instance_id for m in members] == [UUID, SLOT1_ID]
    assert members[1].note == "5090 32G 档"
    assert members[1].slot == 1


def test_is_configured_requires_api_key_and_member():
    manager = patch_config(make_manager())
    assert manager.is_configured() is True
    manager = patch_config(make_manager(), api_key="")
    assert manager.is_configured() is False
    manager = patch_config(make_manager(), instances=[])
    assert manager.is_configured() is False


# ==================== 平台 hook 契约 ====================

def test_query_instance_status_normalizes_and_uses_query_string():
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(return_value="Running")
    member = InstanceMember("autodl_pro", UUID, 0)
    assert manager._query_instance_status(member, FULL_CONFIG) == "running"
    args = manager._api_get_query.call_args.args
    assert args[2].endswith("/status")
    assert args[3] == {"instance_uuid": UUID}  # query string 形态


def test_request_boot_power_on_body_contract():
    """power_on 请求体契约锁定（payload=gpu + start_command 幂等脚本）"""
    manager = patch_config(make_manager())
    captured = {}
    manager._api_post = MagicMock(
        side_effect=lambda base, key, path, body=None, timeout=30.0: captured.update(path=path, body=body)
    )
    member = InstanceMember("autodl_pro", UUID, 0)
    manager._request_boot(member, FULL_CONFIG)
    assert captured["path"].endswith("/power_on")
    assert captured["body"]["instance_uuid"] == UUID
    assert captured["body"]["payload"] == "gpu"
    assert captured["body"]["start_command"] == "bash /root/autodl_start.sh"


def test_request_boot_tolerates_already_running_error():
    """已 running 时平台拒绝重复开机（body 含 running）→ 幂等成功继续轮询"""
    manager = patch_config(make_manager())
    manager._api_post = MagicMock(side_effect=AutodlProApiError(
        "business rejected", code="Error", msg="running", body='{"msg":"instance is running"}'
    ))
    member = InstanceMember("autodl_pro", UUID, 0)
    manager._request_boot(member, FULL_CONFIG)  # 不抛异常即幂等通过


def test_request_boot_raises_on_other_errors():
    manager = patch_config(make_manager())
    manager._api_post = MagicMock(side_effect=AutodlProApiError(
        "business rejected", code="Error", msg="无库存", body='{"msg":"无库存"}'
    ))
    member = InstanceMember("autodl_pro", UUID, 0)
    with pytest.raises(RuntimeError, match="开机请求失败"):
        manager._request_boot(member, FULL_CONFIG)


def test_request_shutdown_sends_power_off():
    manager = patch_config(make_manager())
    manager._api_post = MagicMock()
    member = InstanceMember("autodl_pro", UUID, 0)
    manager._request_shutdown(member, FULL_CONFIG)
    args = manager._api_post.call_args.args
    assert args[2].endswith("/power_off")
    assert args[3] == {"instance_uuid": UUID}


def test_resolve_comfyui_base_from_snapshot():
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(return_value=SNAPSHOT_DATA)
    member = InstanceMember("autodl_pro", UUID, 0)
    assert manager._resolve_comfyui_base(member, FULL_CONFIG) == COMFYUI_BASE
    args = manager._api_get_query.call_args.args
    assert args[2].endswith("/snapshot")
    assert args[3] == {"instance_uuid": UUID}


def test_resolve_comfyui_base_empty_domain_raises():
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(return_value={})
    member = InstanceMember("autodl_pro", UUID, 0)
    with pytest.raises(RuntimeError, match="service_6006_domain"):
        manager._resolve_comfyui_base(member, FULL_CONFIG)


def test_resolve_comfyui_base_snapshot_failure_falls_back_to_state_cache():
    """snapshot 查询失败但实例仍缓存有上次就绪地址 → 宽限放行（平台抖动不打断任务）"""
    manager = patch_config(make_manager())
    prime_running_state(manager)
    manager._api_get_query = MagicMock(side_effect=requests.RequestException("net down"))
    member = InstanceMember("autodl_pro", UUID, 0)
    assert manager._resolve_comfyui_base(member, FULL_CONFIG) == COMFYUI_BASE


def test_resolve_comfyui_base_snapshot_failure_without_cache_raises():
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(side_effect=requests.RequestException("net down"))
    member = InstanceMember("autodl_pro", UUID, 0)
    with pytest.raises(RuntimeError, match="snapshot"):
        manager._resolve_comfyui_base(member, FULL_CONFIG)


# ==================== 开机流程（通用层驱动 + 平台 hook） ====================

def test_ensure_instance_running_boots_when_shutdown():
    """关机 → 余额闸门 → power_on → 轮询 running → snapshot 地址 → ComfyUI 就绪"""
    manager = patch_config(make_manager())
    # _api_get_query 消费序列：状态查询 shutdown → 开机轮询 running → snapshot
    manager._api_get_query = MagicMock(side_effect=["shutdown", "running", SNAPSHOT_DATA])
    manager._api_post = MagicMock(return_value={"assets": 5000})
    manager._query_balance_yuan = MagicMock(return_value=5.0)  # 5 元 > 阈值 2 元
    with patch(f"{MODULE}.requests.get", return_value=SimpleNamespaceResp(200)) as mock_get, \
         patch(f"{POOL_MODULE}.time.sleep"), \
         patch(f"{MODULE}.time.sleep"):
        url = manager.ensure_instance_running(UUID)
    assert url == COMFYUI_BASE
    power_on_calls = [c for c in manager._api_post.call_args_list if "/power_on" in str(c)]
    assert len(power_on_calls) == 1
    mock_get.assert_called()  # /system_stats 就绪探测


def test_ensure_instance_running_reuses_cached_running_state():
    manager = patch_config(make_manager())
    prime_running_state(manager)
    manager._api_get_query = MagicMock()
    manager._api_post = MagicMock()
    assert manager.ensure_instance_running(UUID) == COMFYUI_BASE
    manager._api_get_query.assert_not_called()
    manager._api_post.assert_not_called()


def test_ensure_instance_running_boot_timeout_raises():
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(return_value="shutdown")  # 轮询始终未 running
    manager._api_post = MagicMock()
    manager._query_balance_yuan = MagicMock(return_value=5.0)
    with patch(f"{MODULE}.requests.get"), \
         patch(f"{POOL_MODULE}.time.sleep"), \
         patch(f"{MODULE}.time.sleep"), \
         patch.object(manager, "boot_timeout_seconds", 0.01):
        with pytest.raises(RuntimeError, match="开机超时"):
            manager.ensure_instance_running(UUID)


def test_ensure_instance_running_waits_comfyui_ready():
    """ComfyUI 前两次不可达（502 / 网络异常），第三次 200"""
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(side_effect=["shutdown", "running", SNAPSHOT_DATA])
    manager._api_post = MagicMock()
    manager._query_balance_yuan = MagicMock(return_value=5.0)
    responses = [
        SimpleNamespaceResp(502),
        requests.RequestException("boom"),
        SimpleNamespaceResp(200),
    ]
    with patch(f"{MODULE}.requests.get", side_effect=responses) as mock_get, \
         patch(f"{POOL_MODULE}.time.sleep"), \
         patch(f"{MODULE}.time.sleep"):
        url = manager.ensure_instance_running(UUID)
    assert url == COMFYUI_BASE
    assert mock_get.call_count == 3


def test_ensure_instance_running_falls_back_to_http_when_https_fails():
    """协议未实测：https 连接类失败每轮降级 http 重试，成功后通用层缓存 http 地址"""
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(side_effect=["shutdown", "running", SNAPSHOT_DATA])
    manager._api_post = MagicMock()
    manager._query_balance_yuan = MagicMock(return_value=5.0)
    http_base = COMFYUI_BASE.replace("https://", "http://", 1)
    responses = [requests.RequestException("ssl broken"), SimpleNamespaceResp(200)]
    with patch(f"{MODULE}.requests.get", side_effect=responses), \
         patch(f"{POOL_MODULE}.time.sleep"), \
         patch(f"{MODULE}.time.sleep"):
        url = manager.ensure_instance_running(UUID)
    assert url == http_base
    assert manager._state(UUID).comfyui_base == http_base  # 降级地址由通用层存入 state


def test_ensure_instance_running_raises_without_snapshot_domain():
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(side_effect=["shutdown", "running", {}])
    manager._api_post = MagicMock()
    manager._query_balance_yuan = MagicMock(return_value=5.0)
    with patch(f"{MODULE}.requests.get"), \
         patch(f"{POOL_MODULE}.time.sleep"), \
         patch(f"{MODULE}.time.sleep"):
        with pytest.raises(RuntimeError, match="service_6006_domain"):
            manager.ensure_instance_running(UUID)


# ==================== 余额防护（AutoDL 欠费不停机，开机前必须拦截） ====================

def test_before_boot_blocked_when_balance_below_threshold():
    manager = patch_config(make_manager(), min_balance_yuan=2.0)
    manager._query_balance_yuan = MagicMock(return_value=1.0)  # 1 元 < 2 元阈值
    member = InstanceMember("autodl_pro", UUID, 0)
    with pytest.raises(RuntimeError, match="余额不足"):
        manager._before_boot(member, manager._read_config())
    manager._query_balance_yuan.assert_called_once()


def test_before_boot_allowed_when_balance_above_threshold():
    manager = patch_config(make_manager(), min_balance_yuan=2.0)
    manager._query_balance_yuan = MagicMock(return_value=5.0)
    member = InstanceMember("autodl_pro", UUID, 0)
    manager._before_boot(member, manager._read_config())  # 不抛


def test_before_boot_disabled_when_threshold_zero():
    manager = patch_config(make_manager(), min_balance_yuan=0.0)
    manager._query_balance_yuan = MagicMock()
    member = InstanceMember("autodl_pro", UUID, 0)
    manager._before_boot(member, manager._read_config())
    manager._query_balance_yuan.assert_not_called()  # 阈值 ≤0 禁用闸门，不查余额


def test_balance_query_parses_assets_divisor():
    manager = patch_config(make_manager())
    manager._api_post = MagicMock(return_value={"assets": 5000, "accumulate": 100})
    assert manager._query_balance_yuan(manager._read_config()) == pytest.approx(5.0)


def test_balance_query_failure_returns_none():
    manager = patch_config(make_manager())
    manager._api_post = MagicMock(side_effect=requests.RequestException("net down"))
    assert manager._query_balance_yuan(manager._read_config()) is None


# ==================== 看门狗平台扩展（余额告警） ====================

def test_on_watchdog_alerts_low_balance_throttled():
    """余额低于阈值时告警（AutoDL 欠费不停机），且节流防止看门狗每分钟刷屏"""
    manager = patch_config(make_manager(), min_balance_yuan=2.0)
    manager._query_balance_yuan = MagicMock(return_value=1.0)
    member = InstanceMember("autodl_pro", UUID, 0)
    with patch(f"{MODULE}._send_alert") as mock_alert:
        manager._on_watchdog(member, manager._read_config())
        assert mock_alert.call_count == 1
        manager._on_watchdog(member, manager._read_config())  # 300s 内第二次 → 被节流
        assert mock_alert.call_count == 1


def test_on_watchdog_no_alert_when_balance_ok_or_gate_disabled():
    manager = patch_config(make_manager(), min_balance_yuan=2.0)
    manager._query_balance_yuan = MagicMock(return_value=5.0)
    member = InstanceMember("autodl_pro", UUID, 0)
    with patch(f"{MODULE}._send_alert") as mock_alert:
        manager._on_watchdog(member, manager._read_config())
        mock_alert.assert_not_called()

    manager = patch_config(make_manager(), min_balance_yuan=0.0)
    manager._query_balance_yuan = MagicMock()
    with patch(f"{MODULE}._send_alert") as mock_alert:
        manager._on_watchdog(member, manager._read_config())
        mock_alert.assert_not_called()
        manager._query_balance_yuan.assert_not_called()


def test_on_watchdog_balance_query_failure_degrades():
    """余额查询失败防护降级：不告警也不影响正常空闲关机（不得抛错打断看门狗）"""
    manager = patch_config(make_manager(), min_balance_yuan=2.0)
    manager._query_balance_yuan = MagicMock(return_value=None)
    member = InstanceMember("autodl_pro", UUID, 0)
    with patch(f"{MODULE}._send_alert") as mock_alert:
        manager._on_watchdog(member, manager._read_config())  # 不抛
        mock_alert.assert_not_called()


def test_on_shutdown_error_sends_alert():
    manager = patch_config(make_manager())
    member = InstanceMember("autodl_pro", UUID, 0)
    with patch(f"{MODULE}._send_alert") as mock_alert:
        manager._on_shutdown_error(member, RuntimeError("power_off rejected"))
    mock_alert.assert_called_once()
    assert mock_alert.call_args.args[0] == "AUTODL_PRO_IDLE_SHUTDOWN_FAILED"


# ==================== 旧单实例公开入口 ====================

def test_ensure_running_compat_delegates_to_pool_member_zero():
    manager = patch_config(make_manager())
    prime_running_state(manager)
    manager._api_get_query = MagicMock()
    assert manager.ensure_running() == COMFYUI_BASE
    manager._api_get_query.assert_not_called()


def test_comfyui_base_url_resolves_via_snapshot_without_boot():
    """轮询地址入口：snapshot 现查地址，不触发开机/就绪等待"""
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(return_value=SNAPSHOT_DATA)
    manager._api_post = MagicMock()
    with patch(f"{MODULE}.requests.get") as mock_get:
        assert manager.comfyui_base_url() == COMFYUI_BASE
    manager._api_post.assert_not_called()
    mock_get.assert_not_called()


def test_comfyui_base_url_unknown_instance_raises():
    manager = patch_config(make_manager())
    with pytest.raises(RuntimeError, match="未配置或已摘池"):
        manager.comfyui_base_url("pro-not-exists")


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


# ==================== ComfyUI 兜底拉起（平台 running ≠ 服务就绪） ====================
# 2026-12-01 事故：控制台开机（create 未带 start_command）→ 实例内 ComfyUI 未启动，
# 通用层见 running 直接等就绪 → 永远超时。平台 side 用 SSH 执行镜像内幂等入口兜底。

SSH_SNAPSHOT = dict(SNAPSHOT_DATA, ssh_command="ssh -p 47193 root@connect.weste.seetacloud.com",
                    root_password="pw")


def test_parse_ssh_command_variants():
    from task.visual_drivers.autodl_pro_instance_manager import _parse_ssh_command

    assert _parse_ssh_command("ssh -p 47193 root@connect.weste.seetacloud.com") == (
        "connect.weste.seetacloud.com", 47193,
    )
    assert _parse_ssh_command("ssh root@1.2.3.4") == ("1.2.3.4", 22)
    assert _parse_ssh_command("") == ("", 0)


def test_ensure_service_started_ready_skips_ssh():
    manager = patch_config(make_manager())
    member = InstanceMember("autodl_pro", UUID, 0)
    manager._start_comfyui_via_ssh = MagicMock()
    with patch.object(manager, "_probe_comfyui_ready", return_value=True):
        assert manager._ensure_service_started(member, FULL_CONFIG, COMFYUI_BASE) is True
    manager._start_comfyui_via_ssh.assert_not_called()


def test_ensure_service_started_ssh_fallback_and_cooldown():
    """探不通 → SSH 执行启动入口；冷却窗口内重复调用不再 SSH。"""
    manager = patch_config(make_manager())
    member = InstanceMember("autodl_pro", UUID, 0)
    manager._start_comfyui_via_ssh = MagicMock()
    with patch.object(manager, "_probe_comfyui_ready", return_value=False):
        assert manager._ensure_service_started(member, FULL_CONFIG, COMFYUI_BASE) is False
        manager._start_comfyui_via_ssh.assert_called_once()
        # 冷却闸门：就绪轮询下一轮（status_poll_interval=5s）不得重复 SSH
        assert manager._ensure_service_started(member, FULL_CONFIG, COMFYUI_BASE) is False
    manager._start_comfyui_via_ssh.assert_called_once()


def test_ensure_service_started_ssh_failure_degrades_without_raising():
    manager = patch_config(make_manager())
    member = InstanceMember("autodl_pro", UUID, 0)
    manager._start_comfyui_via_ssh = MagicMock(side_effect=RuntimeError("ssh refused"))
    with patch.object(manager, "_probe_comfyui_ready", return_value=False):
        assert manager._ensure_service_started(member, FULL_CONFIG, COMFYUI_BASE) is False


def test_start_comfyui_via_ssh_uses_snapshot_credentials():
    manager = patch_config(make_manager())
    member = InstanceMember("autodl_pro", UUID, 0)
    manager._api_get_query = MagicMock(return_value=SSH_SNAPSHOT)
    manager._ssh_run_command = MagicMock(return_value="START_ENTRY_OK")
    manager._start_comfyui_via_ssh(member, FULL_CONFIG)
    args = manager._ssh_run_command.call_args.args
    assert args[0] == "connect.weste.seetacloud.com"
    assert args[1] == 47193
    assert args[2] == "pw"
    assert args[3] == "bash /root/autodl_start.sh"


def test_start_comfyui_via_ssh_without_credentials_raises():
    manager = patch_config(make_manager())
    member = InstanceMember("autodl_pro", UUID, 0)
    manager._api_get_query = MagicMock(return_value=SNAPSHOT_DATA)  # 无 ssh_command/root_password
    manager._ssh_run_command = MagicMock()
    with pytest.raises(RuntimeError, match="SSH"):
        manager._start_comfyui_via_ssh(member, FULL_CONFIG)
    manager._ssh_run_command.assert_not_called()


def test_ensure_instance_running_running_but_unreachable_triggers_ssh_then_ready():
    """端到端：平台 running + /system_stats 不通 → SSH 兜底 → 就绪成功。"""
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(side_effect=["running", SNAPSHOT_DATA, SSH_SNAPSHOT])
    manager._query_balance_yuan = MagicMock(return_value=5.0)
    manager._ssh_run_command = MagicMock(return_value="START_ENTRY_OK")
    # 第 1 次 probe（兜底前）不通；之后 _wait_comfyui_ready 的 requests.get 返 200
    with patch.object(manager, "_probe_comfyui_ready", return_value=False), \
         patch(f"{MODULE}.requests.get", return_value=SimpleNamespaceResp(200)), \
         patch(f"{POOL_MODULE}.time.sleep"), \
         patch(f"{MODULE}.time.sleep"):
        assert manager.ensure_instance_running(UUID) == COMFYUI_BASE
    manager._ssh_run_command.assert_called_once()
    assert manager._ssh_run_command.call_args.args[3] == "bash /root/autodl_start.sh"


def test_probe_comfyui_ready_falls_back_to_http():
    """仅支持 http 的实例不能被误判未就绪（否则会触发无效 SSH 拉起）。"""
    manager = make_manager()
    calls = []

    def fake_get(url, timeout=None):
        calls.append(url)
        if url.startswith("http://"):
            return SimpleNamespaceResp(200)
        raise requests.ConnectionError("ssl handshake failed")

    with patch(f"{MODULE}.requests.get", side_effect=fake_get):
        assert manager._probe_comfyui_ready("https://x.autodl.com:8443") is True
    assert calls[0].startswith("https://") and calls[1].startswith("http://")


def test_on_comfyui_unreachable_sends_alert():
    manager = patch_config(make_manager())
    member = InstanceMember("autodl_pro", UUID, 0)
    with patch(f"{MODULE}._send_alert") as mock_alert:
        manager._on_comfyui_unreachable(member, FULL_CONFIG, COMFYUI_BASE, 3)
    mock_alert.assert_called_once()
    assert mock_alert.call_args.args[0] == "AUTODL_PRO_COMFYUI_UNREACHABLE"


def test_get_instance_runtime_exposes_comfyui_ready():
    manager = patch_config(make_manager())
    with manager._lock:
        manager._state(UUID)
    assert manager.get_instance_runtime(UUID)["comfyui_ready"] is False
    with manager._lock:
        manager._states[UUID].comfyui_base = COMFYUI_BASE
    assert manager.get_instance_runtime(UUID)["comfyui_ready"] is True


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
    通用池层 except (requests.RequestException, RuntimeError) 调用点兼容性锁定"""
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


# ==================== fork 安全（pid 守卫，口径同通用层） ====================

def test_forked_child_task_counters_are_isolated_noop():
    """fork 子进程的计数调用必须 no-op 且不污染父进程状态（先于取锁判 pid）"""
    manager = patch_config(make_manager())
    manager.task_started()
    assert manager.active_tasks == 1
    manager._owner_pid = os.getpid() + 1  # 模拟 fork 漂移
    manager.task_started()
    manager.task_finished()
    manager._owner_pid = os.getpid()
    assert manager.active_tasks == 1  # 子进程的调用全部被忽略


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
    state = manager._state(UUID)
    state.status_cache = "running"   # 模拟继承的父进程缓存
    state.status_cached_at = 0.0     # 置 0 排除 TTL 干扰，锁死缓存语义
    manager._owner_pid = os.getpid() + 1
    status = manager.query_instance_status()
    assert status == "shutdown"           # 直查 API，未用缓存
    assert state.status_cache == "running"  # 未回写继承的父进程缓存


def test_forked_child_never_starts_watchdog():
    """fork 子进程内 task_started 不得启动看门狗线程（继承的锁可能被父进程持有）"""
    manager = patch_config(make_manager())
    manager._owner_pid = os.getpid() + 1
    threads_before = threading.enumerate()
    manager.task_started()
    threads_after = threading.enumerate()
    assert manager._watchdog_started is False
    assert len(threads_after) == len(threads_before)  # 没有新线程


# ==================== 注册表与单例 ====================

def test_module_singleton_exists():
    assert isinstance(autodl_pro_instance_manager, AutodlProInstanceManager)


def test_autodl_pro_registered_in_pool_registry():
    spec = get_pool_provider("autodl_pro")
    assert spec is not None
    assert spec.label == "AutoDL Pro"
    assert spec.config_prefix == "autodl_pro"
    assert spec.manager is autodl_pro_instance_manager
    # 一键开通/销毁端点尚未实现：管理页不展示开通/销毁按钮（capabilities 全 False）
    assert spec.capabilities.provision is False
    assert spec.capabilities.destroy is False
    assert spec.capabilities.provision_action is None
    assert spec.capabilities.destroy_url_template is None
    assert spec.legacy_implementation_id is None
    assert "autodl_pro" in [item.provider for item in list_pool_providers()]


# ==================== 永久失效判定（实例在平台侧已不存在） ====================

def test_record_not_found_is_permanent_failure():
    """RecordNotFoundError = 实例已被释放/销毁，重试永远不会成功。"""
    manager = make_manager()
    exc = AutodlProApiError("AutoDL API 响应异常", code="RecordNotFoundError", msg="未查询到相关实例")
    assert manager._is_permanent_failure(exc) is True


def test_other_platform_errors_are_not_permanent():
    manager = make_manager()
    assert manager._is_permanent_failure(
        AutodlProApiError("boom", code="SomeOtherError", msg="余额不足")
    ) is False
    assert manager._is_permanent_failure(RuntimeError("网络抖动")) is False


def test_missing_instance_message_without_code_is_permanent():
    manager = make_manager()
    exc = AutodlProApiError("boom", code=None, msg="未查询到相关实例")
    assert manager._is_permanent_failure(exc) is True


def test_query_instance_status_raises_dead_error_and_marks_dead():
    """查询到实例不存在时：标记 permanently_dead 并抛不可重试的 InstancePoolDeadError。"""
    manager = patch_config(make_manager())
    manager._api_get_query = MagicMock(
        side_effect=AutodlProApiError(
            "AutoDL API 响应异常: /api/v1/dev/instance/pro/status",
            code="RecordNotFoundError",
            msg="未查询到相关实例",
        )
    )
    member = InstanceMember("autodl_pro", UUID, 0)
    with pytest.raises(InstancePoolDeadError):
        manager.query_instance_status(UUID)
    assert manager._states[UUID].permanently_dead is True
    assert manager._states[UUID].dead_reason
