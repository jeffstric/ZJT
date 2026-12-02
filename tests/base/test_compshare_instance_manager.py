"""优云智算（Compshare）实例生命周期管理器：平台 hook、ComfyUI 拉起自愈、开通/销毁契约。

打桩边界统一在 ``manager._get_client``（返回带 snake_case 方法的假 ucompshare 子服务），
不触网。SSH 拉起路径只验契约（命令/参数/幂等闸门/冷却），不真实连接（实例已按用户
指示关机）。平台契约（2026-11-25/26 实测 + SDK 0.11.162 schema 源码核对）：describe 收
``UHostIds``（复数）返回 ``UHostSet``；start/stop/terminate/update-ports 收 ``UHostId``
（单数）+ ``Zone``；create 收 ``GPU``（大写）+ base64 ``Password`` + ``Disks``；
业务失败为 RetCodeException。
"""
import base64
import time
from unittest.mock import MagicMock, patch

import pytest
import requests

import task.visual_drivers.compshare_instance_manager as compshare_module
from task.visual_drivers.compshare_instance_manager import (
    COMPSHARE_API_BASE_DEFAULT,
    COMPSHARE_COMFYUI_PORT,
    COMPSHARE_SSH_PORT,
    COMPSHARE_START_COMMAND,
    CompshareApiError,
    CompshareInstanceManager,
    compshare_instance_manager,
)
from task.visual_drivers.comfyui_instance_pool import InstanceMember
from task.visual_drivers.comfyui_instance_pool_registry import (
    get_pool_provider,
    list_pool_providers,
)

MODULE = "task.visual_drivers.compshare_instance_manager"
POOL_MODULE = "task.visual_drivers.comfyui_instance_pool"
PRIMARY_ID = "uhost-1y4vc7ap3cu8"
SLOT1_ID = "uhost-slot1abc"
PUBLIC_IP = "203.0.113.10"
COMFYUI_BASE = f"http://{PUBLIC_IP}:{COMPSHARE_COMFYUI_PORT}"

FULL_CONFIG = {
    "api_key": "sk-test-private-key",
    "private_key": "sk-test-private-key",
    "public_key": "pk-test-public-key",
    "project_id": "org-test",
    "base_url": COMPSHARE_API_BASE_DEFAULT,
    "region": "cn-wlcb",
    "zone": "cn-wlcb-01",
    "ssh_password": "ssh-pass-123",
    "instance_uuid": PRIMARY_ID,
    "instances": [InstanceMember("compshare", PRIMARY_ID, 0)],
    "pool_strategy": "least_busy",
    "idle_shutdown_minutes": 10.0,
}


def make_manager():
    """全新管理器实例（不走模块单例；不启动真实看门狗线程，避免全局 sleep mock 空转）"""
    manager = CompshareInstanceManager()
    manager._ensure_watchdog = lambda: setattr(manager, "_watchdog_started", True)
    return manager


def patch_config(manager, **overrides):
    """固定 _read_config 输出（绕过动态配置读取）"""
    cfg = dict(FULL_CONFIG)
    cfg.update(overrides)
    manager._read_config = MagicMock(return_value=cfg)
    return manager


def make_host(instance_id=PRIMARY_ID, state="Running", ip=PUBLIC_IP, zone="cn-wlcb-01"):
    """describe 响应里的单个实例（CompShareInstanceSet 形态，只取管理器用到的字段）"""
    ip_set = [{"IP": ip, "Type": "BGP"}] if ip else [{"IP": "10.0.0.5", "Type": "Private"}]
    return {
        "UHostId": instance_id,
        "State": state,
        "Zone": zone,
        "IPSet": ip_set,
        "SshLoginCommand": f"ssh -p {COMPSHARE_SSH_PORT} root@{ip or '10.0.0.5'}",
    }


def make_client_stub(*, describe=None, start=None, stop=None, terminate=None, create=None,
                     update_ports=None):
    """假 ucompshare 子服务：只实现管理器会调用的 snake_case 方法"""
    stub = MagicMock()
    stub.describe_comp_share_instance = (
        describe if describe is not None else MagicMock(return_value={"UHostSet": [make_host()]})
    )
    stub.start_comp_share_instance = start or MagicMock(return_value={"UHostId": PRIMARY_ID})
    stub.stop_comp_share_instance = stop or MagicMock(return_value={"UHostId": PRIMARY_ID})
    stub.terminate_comp_share_instance = terminate or MagicMock(return_value={"UHostId": PRIMARY_ID})
    stub.create_comp_share_instance = create or MagicMock(
        return_value={"UHostIds": ["uhost-new-instance"]}
    )
    stub.update_comp_share_instance_ports = update_ports or MagicMock(
        return_value={"UHostId": PRIMARY_ID}
    )
    return stub


def install_client(manager, stub):
    manager._get_client = MagicMock(return_value=stub)
    return stub


def install_fake_dynamic_config(monkeypatch, values):
    """同时替换通用池与 compshare 两处模块级绑定（均为 from-import 固定绑定）"""

    def fake(prefix, *keys, default=None):
        dotted = ".".join((prefix,) + tuple(str(k) for k in keys))
        if dotted in values:
            return values[dotted]
        return default

    import task.visual_drivers.comfyui_instance_pool as pool_mod

    monkeypatch.setattr(pool_mod, "get_dynamic_config_value", fake)
    monkeypatch.setattr(compshare_module, "get_dynamic_config_value", fake)
    return fake


# ==================== 配置与成员 ====================

def test_read_config_maps_private_key_to_api_key_gate(monkeypatch):
    """通用层以 api_key 作凭据闸门：compshare 公钥+私钥齐备时私钥映射进 api_key"""
    install_fake_dynamic_config(monkeypatch, {
        "compshare.public_key": "pk-test",
        "compshare.private_key": "sk-test",
        "compshare.instance_uuid": PRIMARY_ID,
        "compshare.project_id": "org-test",
        "compshare.ssh_password": "ssh-pass-123",
    })
    manager = make_manager()
    cfg = manager._read_config()
    assert cfg["api_key"] == "sk-test"
    assert cfg["private_key"] == "sk-test"
    assert cfg["public_key"] == "pk-test"
    assert cfg["zone"] == "cn-wlcb-01"
    assert cfg["region"] == "cn-wlcb"  # 未配置时回落常量默认
    assert cfg["ssh_password"] == "ssh-pass-123"
    assert cfg["base_url"].rstrip("/") == COMPSHARE_API_BASE_DEFAULT


def test_read_config_api_key_gate_requires_both_keys(monkeypatch):
    """只配一把钥时 api_key 闸门必须为空（防半可用状态静默失败）"""
    manager = make_manager()
    install_fake_dynamic_config(monkeypatch, {
        "compshare.private_key": "sk-test",
        "compshare.instance_uuid": PRIMARY_ID,
    })
    assert manager._read_config()["api_key"] == ""
    install_fake_dynamic_config(monkeypatch, {
        "compshare.public_key": "pk-test",
        "compshare.instance_uuid": PRIMARY_ID,
    })
    assert manager._read_config()["api_key"] == ""


def test_read_config_collects_pool_slots(monkeypatch):
    install_fake_dynamic_config(monkeypatch, {
        "compshare.public_key": "pk-test",
        "compshare.private_key": "sk-test",
        "compshare.instance_uuid": PRIMARY_ID,
        "compshare.pool.1.instance_uuid": SLOT1_ID,
        "compshare.pool.1.note": "48G 档",
    })
    manager = make_manager()
    members = manager.pool_members()
    assert [m.instance_id for m in members] == [PRIMARY_ID, SLOT1_ID]
    assert members[1].note == "48G 档"
    assert members[1].slot == 1
    snapshot = manager.get_pool_snapshot()
    assert snapshot["api_key"] == "sk-test"
    assert snapshot["base_url"] == COMPSHARE_API_BASE_DEFAULT


def test_is_configured_requires_credentials_and_members(monkeypatch):
    install_fake_dynamic_config(monkeypatch, {
        "compshare.public_key": "pk-test",
        "compshare.private_key": "sk-test",
        "compshare.instance_uuid": PRIMARY_ID,
    })
    manager = make_manager()
    assert manager.is_configured() is True
    # 缺私钥（凭据不完整）→ 不可用
    install_fake_dynamic_config(monkeypatch, {
        "compshare.public_key": "pk-test",
        "compshare.instance_uuid": PRIMARY_ID,
    })
    assert manager.is_configured() is False
    # 缺公钥 → 不可用
    install_fake_dynamic_config(monkeypatch, {
        "compshare.private_key": "sk-test",
        "compshare.instance_uuid": PRIMARY_ID,
    })
    assert manager.is_configured() is False


# ==================== 平台 hook 契约 ====================

def test_query_instance_status_normalizes_state():
    manager = patch_config(make_manager())
    stub = install_client(manager, make_client_stub(
        describe=MagicMock(return_value={"UHostSet": [make_host(state="Running")]})
    ))
    member = InstanceMember("compshare", PRIMARY_ID, 0)
    assert manager._query_instance_status(member, FULL_CONFIG) == "running"
    sent = stub.describe_comp_share_instance.call_args.args[0]
    assert sent["UHostIds"] == [PRIMARY_ID]  # describe 契约：UHostIds 复数数组


def test_query_instance_status_accepts_instanceset_fallback():
    """响应键名防御：UHostSet 缺失时兼容 InstanceSet（SDK 不校验响应键）"""
    manager = patch_config(make_manager())
    install_client(manager, make_client_stub(
        describe=MagicMock(return_value={"InstanceSet": [make_host(state="Running")]})
    ))
    member = InstanceMember("compshare", PRIMARY_ID, 0)
    assert manager._query_instance_status(member, FULL_CONFIG) == "running"


def test_query_instance_status_missing_instance_raises():
    manager = patch_config(make_manager())
    install_client(manager, make_client_stub(
        describe=MagicMock(return_value={"UHostSet": [make_host(instance_id="uhost-other")]})
    ))
    member = InstanceMember("compshare", PRIMARY_ID, 0)
    with pytest.raises(CompshareApiError, match="不存在"):
        manager._query_instance_status(member, FULL_CONFIG)


def test_request_boot_sends_uhost_id_and_zone():
    manager = patch_config(make_manager())
    stub = install_client(manager, make_client_stub(
        describe=MagicMock(return_value={"UHostSet": [make_host(state="Stopped")]}),
    ))
    member = InstanceMember("compshare", PRIMARY_ID, 0)
    manager._request_boot(member, FULL_CONFIG)
    sent = stub.start_comp_share_instance.call_args.args[0]
    assert sent["UHostId"] == PRIMARY_ID  # start 契约：UHostId 单数
    assert sent["Zone"] == "cn-wlcb-01"   # start 契约：Zone 必传


def test_request_boot_uses_instance_zone_over_config():
    """Zone 取实例自身（describe 返回值优先于全局配置，多可用区安全）"""
    manager = patch_config(make_manager())
    stub = install_client(manager, make_client_stub(
        describe=MagicMock(return_value={"UHostSet": [
            make_host(state="Stopped", zone="cn-sh2-02")
        ]}),
    ))
    member = InstanceMember("compshare", PRIMARY_ID, 0)
    manager._request_boot(member, FULL_CONFIG)
    assert stub.start_comp_share_instance.call_args.args[0]["Zone"] == "cn-sh2-02"


def test_request_boot_skips_start_when_transitioning():
    """Starting/Rebooting 等过渡态不再发 start（发了会被拒/重复触发），交轮询等待"""
    manager = patch_config(make_manager())
    for state in ("Starting", "Rebooting", "Initializing", "Running"):
        stub = install_client(manager, make_client_stub(
            describe=MagicMock(return_value={"UHostSet": [make_host(state=state)]}),
        ))
        member = InstanceMember("compshare", PRIMARY_ID, 0)
        manager._request_boot(member, FULL_CONFIG)  # 不抛异常且不发 start 即通过
        stub.start_comp_share_instance.assert_not_called()


def test_request_boot_raises_when_stopping():
    """Stopping 时 start 必被平台拒绝：提前报错让上层稍后重试，不白计失败"""
    manager = patch_config(make_manager())
    stub = install_client(manager, make_client_stub(
        describe=MagicMock(return_value={"UHostSet": [make_host(state="Stopping")]}),
    ))
    member = InstanceMember("compshare", PRIMARY_ID, 0)
    with pytest.raises(RuntimeError, match="正在关机"):
        manager._request_boot(member, FULL_CONFIG)
    stub.start_comp_share_instance.assert_not_called()


def test_request_boot_tolerates_already_running_error():
    """describe→start 间隙状态变化：平台对运行中重复开机报错（含 running）→ 幂等成功"""
    manager = patch_config(make_manager())
    install_client(manager, make_client_stub(
        describe=MagicMock(return_value={"UHostSet": [make_host(state="Stopped")]}),
        start=MagicMock(side_effect=CompshareApiError(
            "优云智算 API 调用失败: StartCompShareInstance - 2400: instance is running",
            action="StartCompShareInstance", code=2400, msg="instance is running",
        )),
    ))
    member = InstanceMember("compshare", PRIMARY_ID, 0)
    manager._request_boot(member, FULL_CONFIG)  # 不抛异常即幂等通过


def test_request_boot_raises_on_other_errors():
    manager = patch_config(make_manager())
    install_client(manager, make_client_stub(
        describe=MagicMock(return_value={"UHostSet": [make_host(state="Stopped")]}),
        start=MagicMock(side_effect=CompshareApiError(
            "优云智算 API 调用失败: StartCompShareInstance - 230: 实例不存在",
            action="StartCompShareInstance", code=230, msg="实例不存在",
        )),
    ))
    member = InstanceMember("compshare", PRIMARY_ID, 0)
    with pytest.raises(RuntimeError, match="开机请求失败"):
        manager._request_boot(member, FULL_CONFIG)


def test_request_shutdown_sends_stop():
    manager = patch_config(make_manager())
    stub = install_client(manager, make_client_stub())
    member = InstanceMember("compshare", PRIMARY_ID, 0)
    manager._request_shutdown(member, FULL_CONFIG)
    sent = stub.stop_comp_share_instance.call_args.args[0]
    assert sent["UHostId"] == PRIMARY_ID
    assert sent["Zone"] == "cn-wlcb-01"


def test_resolve_comfyui_base_uses_public_ip():
    manager = patch_config(make_manager())
    install_client(manager, make_client_stub(
        describe=MagicMock(return_value={"UHostSet": [make_host(
            state="Running", ip=PUBLIC_IP,
        )]})
    ))
    member = InstanceMember("compshare", PRIMARY_ID, 0)
    with patch(f"{MODULE}.requests.get", side_effect=[SimpleNamespaceResp(200)]):
        # resolve 会顺带做就绪探测（200=就绪，无需拉起）
        assert manager._resolve_comfyui_base(member, FULL_CONFIG) == COMFYUI_BASE


def test_resolve_comfyui_base_skips_private_ip():
    """IPSet 里只有内网 IP（未分配公网）时必须报错，不能用内网地址当 ComfyUI 地址"""
    manager = patch_config(make_manager())
    install_client(manager, make_client_stub(
        describe=MagicMock(return_value={"UHostSet": [make_host(ip="")]})
    ))
    member = InstanceMember("compshare", PRIMARY_ID, 0)
    with pytest.raises(RuntimeError, match="公网 IP"):
        manager._resolve_comfyui_base(member, FULL_CONFIG)


def test_api_call_translates_retcode_exception():
    """SDK RetCodeException 必须翻译成 CompshareApiError（通用层按 RuntimeError 捕获）"""
    pytest.importorskip("ucloud")
    from ucloud.core.exc import RetCodeException

    manager = patch_config(make_manager())
    install_client(manager, make_client_stub(
        stop=MagicMock(side_effect=RetCodeException(
            action="StopCompShareInstance", code=230, message="实例不存在",
        ))
    ))
    with pytest.raises(CompshareApiError) as exc_info:
        manager._api_call(FULL_CONFIG, "stop_comp_share_instance",
                          {"UHostId": PRIMARY_ID, "Zone": "cn-wlcb-01"})
    assert exc_info.value.code == 230
    assert exc_info.value.action == "StopCompShareInstance"
    assert "实例不存在" in exc_info.value.msg


def test_get_client_raises_without_sdk(monkeypatch):
    """ucloud SDK 未安装时：模块可导入，仅生命周期操作抛带安装提示的错误"""
    manager = make_manager()
    monkeypatch.setattr(compshare_module, "Client", None)
    with pytest.raises(RuntimeError, match="ucloud-sdk-python3"):
        manager._get_client(FULL_CONFIG)


def test_get_client_builds_ucompshare_sub_service():
    """装了真实 SDK 时：客户端可构建且返回 ucompshare 子服务（冒烟，不打网络请求）"""
    pytest.importorskip("ucloud")
    manager = patch_config(make_manager())
    sub = manager._get_client(FULL_CONFIG)
    assert hasattr(sub, "describe_comp_share_instance")
    assert hasattr(sub, "start_comp_share_instance")


# ==================== 开机流程（含 SSH 拉起 ComfyUI） ====================

def test_ensure_instance_running_boots_then_starts_comfyui():
    """关机 → 开机轮询 → 地址解析 → ComfyUI 未就绪时 SSH 拉起 → 就绪返回地址"""
    manager = patch_config(make_manager())
    # describe 消费序列：#1 通用层查询 Stopped → #2 开机预检仍 Stopped（发 start）
    # → #3 起轮询默认 Running
    states = iter(["Stopped", "Stopped"])

    def describe_side_effect(params):
        state = next(states, "Running")
        return {"UHostSet": [make_host(state=state, ip=PUBLIC_IP)]}

    stub = install_client(manager, make_client_stub(describe=MagicMock(
        side_effect=describe_side_effect)))
    ssh_mock = MagicMock(return_value="STARTED")
    manager._ssh_run_command = ssh_mock
    # 请求序列：resolve 内就绪探测 502（refused → SSH 拉起）→ 基类 _wait_comfyui_ready 200
    responses = [
        SimpleNamespaceResp(502),
        SimpleNamespaceResp(200),
    ]
    with patch(f"{MODULE}.requests.get", side_effect=responses), \
         patch(f"{POOL_MODULE}.time.sleep") as sleep_mock:
        sleep_mock.side_effect = lambda s: None
        comfyui_base = manager.ensure_instance_running(PRIMARY_ID)

    assert comfyui_base == COMFYUI_BASE
    # 开机请求契约
    start_sent = stub.start_comp_share_instance.call_args.args[0]
    assert start_sent["UHostId"] == PRIMARY_ID
    assert start_sent["Zone"] == "cn-wlcb-01"
    # SSH 拉起契约：root@公网IP:23 执行镜像内启动脚本
    assert ssh_mock.call_count == 1
    ssh_args = ssh_mock.call_args.args
    assert ssh_args[0] == PUBLIC_IP
    assert ssh_args[1] == "ssh-pass-123"
    assert ssh_args[2] == COMPSHARE_START_COMMAND


def test_ensure_instance_running_boot_timeout_raises():
    manager = patch_config(make_manager())
    install_client(manager, make_client_stub(
        describe=MagicMock(return_value={"UHostSet": [make_host(state="Stopped")]})
    ))
    with patch(f"{POOL_MODULE}.time.sleep") as sleep_mock, \
         patch.object(manager, "boot_timeout_seconds", 0.01):
        sleep_mock.side_effect = lambda s: None
        with pytest.raises(RuntimeError, match="开机超时"):
            manager.ensure_instance_running(PRIMARY_ID)


def test_ensure_instance_running_skips_boot_when_running():
    """已 running 时不开机，直接走地址解析 + 就绪探测"""
    manager = patch_config(make_manager())
    stub = install_client(manager, make_client_stub(
        describe=MagicMock(return_value={"UHostSet": [make_host(state="Running")]})
    ))
    ssh_mock = MagicMock()
    manager._ssh_run_command = ssh_mock
    # 响应序列：resolve 内探测 200（就绪）→ 基类 _wait_comfyui_ready 200
    with patch(f"{MODULE}.requests.get",
               side_effect=[SimpleNamespaceResp(200), SimpleNamespaceResp(200)]):
        comfyui_base = manager.ensure_instance_running(PRIMARY_ID)
    assert comfyui_base == COMFYUI_BASE
    stub.start_comp_share_instance.assert_not_called()
    ssh_mock.assert_not_called()


def test_ensure_instance_running_starts_comfyui_when_running_but_not_ready():
    """P0 回归：平台 Running 但 ComfyUI 没起（如控制台手动开机/服务崩溃）——不开机
    （状态已是 running）但必须经地址解析路径 SSH 拉起一次，然后等就绪"""
    manager = patch_config(make_manager())
    stub = install_client(manager, make_client_stub(
        describe=MagicMock(return_value={"UHostSet": [make_host(state="Running")]})
    ))
    ssh_mock = MagicMock(return_value="STARTED")
    manager._ssh_run_command = ssh_mock
    # 响应序列：resolve 内探测 502（refused → SSH 拉起）→ 基类 _wait_comfyui_ready 200
    with patch(f"{MODULE}.requests.get",
               side_effect=[SimpleNamespaceResp(502), SimpleNamespaceResp(200)]), \
         patch(f"{POOL_MODULE}.time.sleep") as sleep_mock:
        sleep_mock.side_effect = lambda s: None
        comfyui_base = manager.ensure_instance_running(PRIMARY_ID)
    assert comfyui_base == COMFYUI_BASE
    stub.start_comp_share_instance.assert_not_called()  # 状态已 running，不开机
    assert ssh_mock.call_count == 1                    # 但必须拉起 ComfyUI
    assert ssh_mock.call_args.args[2] == COMPSHARE_START_COMMAND


def test_ensure_instance_running_ready_timeout_mentions_firewall_hint():
    """SSH 已拉起但一直未就绪：超时报错必须带 8188 放行提示（首要怀疑对象）"""
    manager = patch_config(make_manager())
    install_client(manager, make_client_stub(
        describe=MagicMock(return_value={"UHostSet": [make_host(state="Running")]})
    ))
    manager._ssh_run_command = MagicMock(return_value="STARTED")
    # 探测每轮都 502（lambda 工厂每次返回新实例），直至就绪超时
    with patch(f"{MODULE}.requests.get",
               side_effect=lambda *a, **k: SimpleNamespaceResp(502)), \
         patch(f"{POOL_MODULE}.time.sleep") as sleep_mock, \
         patch.object(manager, "comfyui_ready_timeout_seconds", 0.01):
        sleep_mock.side_effect = lambda s: None
        with pytest.raises(RuntimeError, match="8188"):
            manager.ensure_instance_running(PRIMARY_ID)


def test_ssh_start_skipped_when_comfyui_already_ready():
    """镜像内 start_comfy.sh 是重启式脚本（先 pkill）→ 已就绪必须跳过，防打断运行任务"""
    manager = patch_config(make_manager())
    install_client(manager, make_client_stub())
    ssh_mock = MagicMock()
    manager._ssh_run_command = ssh_mock
    member = InstanceMember("compshare", PRIMARY_ID, 0)
    with patch(f"{MODULE}.requests.get", side_effect=[SimpleNamespaceResp(200)]):
        assert manager._ensure_comfyui_started(member, FULL_CONFIG) is True
    ssh_mock.assert_not_called()


def test_ssh_start_requires_password():
    manager = patch_config(make_manager(), ssh_password="")
    install_client(manager, make_client_stub())
    member = InstanceMember("compshare", PRIMARY_ID, 0)
    with patch(f"{MODULE}.requests.get", side_effect=[SimpleNamespaceResp(502)]):
        with pytest.raises(RuntimeError, match="compshare.ssh_password"):
            manager._ensure_comfyui_started(member, manager._read_config())


def test_ssh_start_cooldown_blocks_repeated_restarts():
    """冷却窗口内的未就绪轮询不得再次 pkill 重启（confirm 15s 轮询场景）"""
    manager = patch_config(make_manager())
    install_client(manager, make_client_stub())
    ssh_mock = MagicMock()
    manager._ssh_run_command = ssh_mock
    member = InstanceMember("compshare", PRIMARY_ID, 0)
    manager._ssh_start_attempted_at[PRIMARY_ID] = time.time()
    with patch(f"{MODULE}.requests.get", side_effect=[SimpleNamespaceResp(502)]):
        assert manager._ensure_comfyui_started(member, manager._read_config()) is False
    ssh_mock.assert_not_called()


# ==================== 端口自愈（filtered → UpdateCompShareInstancePorts） ====================

def test_port_open_attempted_when_probe_filtered():
    """连接超时（SYN 被丢）更像防火墙拦截：放行端口而非重启（服务可能活着）"""
    manager = patch_config(make_manager())
    stub = install_client(manager, make_client_stub())
    ssh_mock = MagicMock()
    manager._ssh_run_command = ssh_mock
    member = InstanceMember("compshare", PRIMARY_ID, 0)
    with patch(f"{MODULE}.requests.get",
               side_effect=requests.exceptions.ConnectTimeout("connect timeout")):
        assert manager._ensure_comfyui_started(member, manager._read_config()) is False
    sent = stub.update_comp_share_instance_ports.call_args.args[0]
    assert sent["UHostId"] == PRIMARY_ID
    # 整体替换语义：必须连同 SSH 端口 23 一起提交，否则会把 SSH 锁死
    assert sent["TcpPorts"] == [COMPSHARE_SSH_PORT, COMPSHARE_COMFYUI_PORT]
    assert sent["Zone"] == "cn-wlcb-01"
    ssh_mock.assert_not_called()  # 疑似拦截时不重启服务


def test_port_open_failure_is_swallowed():
    """放行失败降级日志不阻塞流程（参数/语义以平台实测为准）"""
    manager = patch_config(make_manager())
    install_client(manager, make_client_stub(update_ports=MagicMock(side_effect=CompshareApiError(
        "优云智算 API 调用失败: UpdateCompShareInstancePorts - 4100: 参数错误",
        action="UpdateCompShareInstancePorts", code=4100, msg="参数错误",
    ))))
    member = InstanceMember("compshare", PRIMARY_ID, 0)
    with patch(f"{MODULE}.requests.get",
               side_effect=requests.exceptions.ConnectTimeout("connect timeout")):
        assert manager._ensure_comfyui_started(member, manager._read_config()) is False


def test_port_open_cooldown_blocks_repeated_attempts():
    manager = patch_config(make_manager())
    stub = install_client(manager, make_client_stub())
    member = InstanceMember("compshare", PRIMARY_ID, 0)
    manager._port_open_attempted_at[PRIMARY_ID] = time.time()
    with patch(f"{MODULE}.requests.get",
               side_effect=requests.exceptions.ConnectTimeout("connect timeout")):
        manager._ensure_comfyui_started(member, manager._read_config())
    stub.update_comp_share_instance_ports.assert_not_called()


def test_probe_classifies_refused_vs_filtered():
    """非 200/连接拒绝归 refused（服务没起），连接超时归 filtered（疑似拦截）"""
    probe = compshare_module.CompshareInstanceManager._probe_comfyui
    with patch(f"{MODULE}.requests.get", side_effect=[SimpleNamespaceResp(200)]):
        assert probe("http://x") == "ready"
    with patch(f"{MODULE}.requests.get", side_effect=[SimpleNamespaceResp(502)]):
        assert probe("http://x") == "refused"
    with patch(f"{MODULE}.requests.get",
               side_effect=requests.exceptions.ConnectionError("refused")):
        assert probe("http://x") == "refused"
    with patch(f"{MODULE}.requests.get",
               side_effect=requests.exceptions.ConnectTimeout("timeout")):
        assert probe("http://x") == "filtered"


# ==================== 看门狗（空闲关机前确保服务存活） ====================

def test_on_watchdog_raises_when_comfyui_not_ready():
    """服务挂了先拉起；本轮未就绪（含拉起后仍在启动）时抛错跳过关机——避免 /queue
    查不到被保守判忙、空闲关机永远不执行、实例空烧计费（下一轮重试）"""
    manager = patch_config(make_manager())
    install_client(manager, make_client_stub())
    # SSH 拉起本身成功（脚本返回 STARTED），但服务需要启动时间 → 本轮仍视为未就绪
    manager._ssh_run_command = MagicMock(return_value="STARTED")
    member = InstanceMember("compshare", PRIMARY_ID, 0)
    with patch(f"{MODULE}.requests.get", side_effect=[SimpleNamespaceResp(502)]):
        with pytest.raises(RuntimeError, match="跳过空闲关机"):
            manager._on_watchdog(member, FULL_CONFIG)


def test_on_watchdog_proceeds_when_ready():
    manager = patch_config(make_manager())
    install_client(manager, make_client_stub())
    ssh_mock = MagicMock()
    manager._ssh_run_command = ssh_mock
    member = InstanceMember("compshare", PRIMARY_ID, 0)
    with patch(f"{MODULE}.requests.get", side_effect=[SimpleNamespaceResp(200)]):
        manager._on_watchdog(member, FULL_CONFIG)  # 不抛异常即放行后续队列检查
    ssh_mock.assert_not_called()


# ==================== SSH 执行（超时与异常包装） ====================

def test_ssh_run_command_raises_without_paramiko(monkeypatch):
    manager = make_manager()
    monkeypatch.setattr(compshare_module, "paramiko", None)
    with pytest.raises(RuntimeError, match="paramiko"):
        compshare_module.CompshareInstanceManager._ssh_run_command(
            "203.0.113.10", "pwd", COMPSHARE_START_COMMAND
        )


class _FakeChannel:
    def __init__(self, exit_ready):
        self._exit_ready = exit_ready

    def exit_status_ready(self):
        return self._exit_ready

    def recv_exit_status(self):
        return 0

    def recv_ready(self):
        return False

    def recv_stderr_ready(self):
        return False

    def recv(self, n):
        return b""

    def recv_stderr(self, n):
        return b""


class _FakeStdout:
    def __init__(self, channel):
        self.channel = channel

    def read(self):
        return b"STARTED"


class _FakeSshClient:
    def __init__(self, hang=False, connect_exc=None):
        self._hang = hang
        self._connect_exc = connect_exc

    def set_missing_host_key_policy(self, policy):
        pass

    def connect(self, **kwargs):
        if self._connect_exc is not None:
            raise self._connect_exc

    def exec_command(self, command, timeout=None):
        return (None, _FakeStdout(_FakeChannel(exit_ready=not self._hang)), None)

    def close(self):
        pass


class _FakeClock:
    """fake time 模块：sleep 直接推进时钟，用于驱动 deadline 轮询快进"""

    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += 10.0


def test_ssh_run_command_times_out_when_remote_hangs(monkeypatch):
    """远端命令挂起（exit 永不就绪）必须按 deadline 报超时，不得无限挂起调用线程"""
    # 注意给到模块的是类本身（不是实例）：类属性访问函数不绑定 self
    monkeypatch.setattr(
        compshare_module, "paramiko",
        type("M", (), {
            "SSHClient": lambda: _FakeSshClient(hang=True),
            "AutoAddPolicy": lambda: None,
        }),
    )
    monkeypatch.setattr(compshare_module, "time", _FakeClock())
    with pytest.raises(RuntimeError, match="SSH 命令执行超时"):
        compshare_module.CompshareInstanceManager._ssh_run_command(
            "203.0.113.10", "pwd", COMPSHARE_START_COMMAND
        )


def test_ssh_run_command_wraps_paramiko_exceptions(monkeypatch):
    """paramiko 异常不在通用池层 except (RequestException, RuntimeError) 名单里，
    必须包装成 RuntimeError 才能被正确计失败"""
    boom = type("BoomError", (Exception,), {})(("auth failed"))
    monkeypatch.setattr(
        compshare_module, "paramiko",
        type("M", (), {
            "SSHClient": lambda: _FakeSshClient(connect_exc=boom),
            "AutoAddPolicy": lambda: None,
        }),
    )
    with pytest.raises(RuntimeError, match="SSH 执行失败"):
        compshare_module.CompshareInstanceManager._ssh_run_command(
            "203.0.113.10", "pwd", COMPSHARE_START_COMMAND
        )


# ==================== 一键开通 / 探测 / 销毁 ====================

def test_create_instance_body_contract():
    """create 契约：GPU 大写、Password base64、Postpay、系统盘 300G；默认 4090 24G 档
    （产品以参考生为主）+ 94G 内存（4090 24G 档区间 64–94G 上限）"""
    manager = patch_config(make_manager())
    stub = install_client(manager, make_client_stub())
    instance_id = manager.create_instance(FULL_CONFIG)
    assert instance_id == "uhost-new-instance"
    body = stub.create_comp_share_instance.call_args.args[0]
    assert body["Zone"] == "cn-wlcb-01"
    assert body["MachineType"] == "G"
    assert body["GPU"] == 1                      # 创建接口收 GPU（大写）
    assert body["GpuType"] == "4090"
    assert body["CPU"] == 16
    assert body["Memory"] == 96256               # 94G（24G 档区间上限）
    assert body["ChargeType"] == "Postpay"       # 关机不收计算费
    assert body["CompShareImageId"].startswith("compshareImage-")
    assert body["LoginMode"] == "Password"
    assert base64.b64decode(body["Password"]).decode("utf-8") == "ssh-pass-123"
    assert body["Disks"] == [{"IsBoot": True, "Size": 300, "Type": "CLOUD_SSD"}]
    assert body["Name"].startswith("zjt-auto-compshare-")
    # SDK options：单请求超时经 kwargs 传（不得混入请求体）
    assert "timeout" not in body


def test_create_instance_requires_ssh_password():
    manager = patch_config(make_manager(), ssh_password="")
    install_client(manager, make_client_stub())
    with pytest.raises(RuntimeError, match="compshare.ssh_password"):
        manager.create_instance()  # 无 cfg 入参 → 走 mock 的 _read_config


def test_create_instance_rejects_short_password():
    manager = patch_config(make_manager(), ssh_password="short")
    install_client(manager, make_client_stub())
    with pytest.raises(RuntimeError, match="至少 8 位"):
        manager.create_instance()


def test_probe_provision_status_starts_comfyui_when_not_ready():
    """运行中但 ComfyUI 未起：按三态自愈（refused → SSH 拉起）后复测就绪"""
    manager = patch_config(make_manager())
    install_client(manager, make_client_stub())
    ssh_mock = MagicMock(return_value="STARTED")
    manager._ssh_run_command = ssh_mock
    # 探测序列：_ensure_comfyui_started 内建探测 502（触发 SSH 拉起）→ 最终复测 200
    with patch(f"{MODULE}.requests.get",
               side_effect=[SimpleNamespaceResp(502), SimpleNamespaceResp(200)]):
        probe = manager.probe_provision_status(PRIMARY_ID)
    assert probe["status"] == "running"
    assert probe["comfy_ready"] is True
    assert probe["public_ip"] == PUBLIC_IP
    assert ssh_mock.call_args.args[2] == COMPSHARE_START_COMMAND


def test_probe_provision_status_swallows_describe_failure():
    """探测查询失败返回空状态由前端下轮重试，绝不抛出（避免轮询被打断）"""
    manager = patch_config(make_manager())
    install_client(manager, make_client_stub(
        describe=MagicMock(side_effect=CompshareApiError(
            "优云智算 API 调用失败: DescribeCompShareInstance - 230: 实例不存在",
            action="DescribeCompShareInstance", code=230, msg="实例不存在",
        ))
    ))
    probe = manager.probe_provision_status(PRIMARY_ID)
    assert probe == {"status": "", "comfy_ready": False, "public_ip": ""}


def test_destroy_instance_sends_terminate():
    manager = patch_config(make_manager())
    stub = install_client(manager, make_client_stub())
    manager.destroy_instance(PRIMARY_ID)
    sent = stub.terminate_comp_share_instance.call_args.args[0]
    assert sent["UHostId"] == PRIMARY_ID
    assert sent["Zone"] == "cn-wlcb-01"


def test_destroy_instance_idempotent_when_missing():
    """实例已在平台不存在（手动销毁/已释放）→ 幂等成功，让摘池流程继续"""
    manager = patch_config(make_manager())
    install_client(manager, make_client_stub(
        describe=MagicMock(side_effect=CompshareApiError(
            "优云智算 API 调用失败: DescribeCompShareInstance - 230: 实例不存在",
            action="DescribeCompShareInstance", code=230, msg="实例不存在",
        ))
    ))
    assert manager.destroy_instance(PRIMARY_ID) == {}


def test_destroy_instance_reraises_other_describe_errors():
    """describe 的非"实例不存在"错误（如签名错误）必须原样抛出，不得静默当已销毁"""
    manager = patch_config(make_manager())
    install_client(manager, make_client_stub(
        describe=MagicMock(side_effect=CompshareApiError(
            "优云智算 API 调用失败: DescribeCompShareInstance - 340: 签名错误",
            action="DescribeCompShareInstance", code=340, msg="签名错误",
        ))
    ))
    with pytest.raises(CompshareApiError, match="签名错误"):
        manager.destroy_instance(PRIMARY_ID)


# ==================== 注册表与单例 ====================

def test_module_singleton_exists():
    assert isinstance(compshare_instance_manager, CompshareInstanceManager)


def test_compshare_registered_in_pool_registry():
    spec = get_pool_provider("compshare")
    assert spec is not None
    assert spec.label == "优云智算"
    assert spec.config_prefix == "compshare"
    assert spec.manager is compshare_instance_manager
    assert spec.capabilities.provision is True
    assert spec.capabilities.destroy is True
    assert spec.capabilities.provision_action == "compshare_provision_flow"
    assert spec.capabilities.destroy_url_template == \
        "/api/admin/compshare/provision/{instance_id}/destroy"
    assert "compshare" in [item.provider for item in list_pool_providers()]


def test_comfyui_base_port_is_8188():
    """公网直连端口契约：地址 = http://{公网IP}:8188（无仙宫云式域名公式）"""
    assert COMPSHARE_COMFYUI_PORT == 8188
    assert COMPSHARE_SSH_PORT == 23


class SimpleNamespaceResp:
    """requests.get 的最小响应替身（只用到 status_code）"""

    def __init__(self, status_code):
        self.status_code = status_code
