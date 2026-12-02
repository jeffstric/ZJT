"""优云智算（Compshare，UCloud 旗下 GPU 云）自托管 ComfyUI 平台适配器。

通用成员选择、原子预留、熔断、任务绑定与独立空闲看门狗位于
``comfyui_instance_pool.BaseComfyUIInstanceManager``；本文件只实现平台差异部分：
实例状态查询/开关机请求/ComfyUI 地址解析四个 hook + ComfyUI 拉起与端口自愈 +
一键开通/探测/销毁（供 api/admin.py 在 ``asyncio.to_thread`` 里调用）。

平台事实（2026-11-25 实测 + SDK 0.11.162 schema 源码核对，详见
docs/video/compshare_h3_deployment.md 与 docs/drivers/compshare_comfyui_api_config.md）：
  - 平台是 UCloud 轻量算力平台：SDK ``ucloud-sdk-python3`` 的 ``client.ucompshare()``
    子服务，Base URL ``https://api.compshare.cn``，Region ``cn-wlcb``，可用区
    ``cn-wlcb-01``（华北二A，社区镜像仅此区可部署）；凭据是控制台「账户中心 → API
    密钥」的 AccessKey ID/Secret（非裸 token）
  - 接口参数名大小写不统一：create 收 ``GPU``（大写），价格接口才是 ``Gpu``；
    describe 收 ``UHostIds``（复数数组），start/stop/terminate/update-ports 收
    ``UHostId``（单数）+ ``Zone``（必传，取实例自身 Zone，多可用区安全）
  - 实例状态枚举：Initializing/Starting/Running/Stopping/Stopped/Rebooting/Resizing/
    Install Fail（``State`` 字段，大小写混排，统一 lower 后交给通用层判断 running）
  - SSH：``ssh -p 23 root@<公网IP>``（端口固定 23 不是 22），root 密码登录
  - ComfyUI 地址 = ``http://{公网IP}:8188``（无仙宫云式域名公式；公网 BGP IP 来自
    describe 的 ``IPSet``）
  - 社区镜像（compshareImage-1y50vmx6jtie）部署后 ComfyUI 不会自启（容器 sleep
    infinity）：必须 SSH 执行 ``bash /root/start_comfy.sh`` 拉起。2026-11-27 起脚本
    升级为**幂等守护版**（守护循环 pid 文件探测，ComfyUI 进程死亡 5s 内自动重启，
    见 docs/video/compshare_h3_deployment.md「镜像守护化」节）：入口幂等且秒回，
    重复 SSH 执行不会打断运行中的服务（旧重启式脚本靠「先探测 refused 才允许
    SSH」保护，幂等版即使误判重复调用也安全）；冷却闸门保留用于减少无效 SSH
  - SDK 无远程执行命令类接口（RunCompShareInstanceCommand 文档有但 SDK 未实现），
    实例内操作一律 SSH；ComfyUI 拉起挂在地址解析路径上而非仅开机后——平台 Running
    ≠ 服务就绪（控制台手动开机/服务 OOM/首次 SSH 早于 sshd 就绪都会命中"已运行
    未就绪"），该路径无论实例怎么进入运行态都会经过
  - 公网 8188 可达性未实测（构建期走 SSH 隧道）：就绪探测做三态区分——连接拒绝
    （服务没起）→ SSH 拉起；连接超时（SYN 被丢，更像平台防火墙拦截）→ 用
    ``UpdateCompShareInstancePorts`` 放行 TCP 23/8188（整体替换语义，必须连同 SSH
    端口 23 一起提交，否则会把 SSH 锁死），失败降级日志不阻塞流程

线程模型：与 xiangongyun_instance_manager 同口径——调度器每任务新建事件循环，通用层
用纯线程同步实现；本管理器的同步方法一律由异步调用方经 ``asyncio.to_thread`` 隔离
（AGENTS.md 规则 1：异步函数内禁止直接调用同步网络请求）。ucloud SDK / paramiko 未
安装时模块仍可导入（注册表/管理页不受影响），仅对应操作抛出带安装提示的 RuntimeError。
"""
import base64
import logging
import time
import uuid as uuid_mod
from typing import Any, Optional

import requests

try:
    from ucloud.client import Client  # 可选依赖；缺失时仅生命周期操作不可用
except ImportError:  # pragma: no cover - 依赖缺失环境
    Client = None

try:
    from ucloud.core.exc import RetCodeException as _RetCodeException
except ImportError:  # pragma: no cover - 依赖缺失环境
    _RetCodeException = None

try:
    import paramiko  # 可选依赖；缺失时仅 SSH 拉起 ComfyUI 不可用
except ImportError:  # pragma: no cover - 依赖缺失环境
    paramiko = None

from config.config_util import get_dynamic_config_value
from config.constant import (
    COMPSHARE_API_TIMEOUT_SECONDS,
    COMPSHARE_BOOT_TIMEOUT_SECONDS,
    COMPSHARE_COMFYUI_PORT,
    COMPSHARE_COMFYUI_READY_TIMEOUT_SECONDS,
    COMPSHARE_IDLE_CHECK_INTERVAL_SECONDS,
    COMPSHARE_IDLE_SHUTDOWN_MINUTES_DEFAULT,
    COMPSHARE_INSTANCE_STATUS_CACHE_SECONDS,
    COMPSHARE_PROVISION_CPU,
    COMPSHARE_PROVISION_CHARGE_TYPE,
    COMPSHARE_PROVISION_DISK_SIZE_GB,
    COMPSHARE_PROVISION_DISK_TYPE,
    COMPSHARE_PROVISION_GPU_COUNT,
    COMPSHARE_PROVISION_GPU_TYPE,
    COMPSHARE_PROVISION_IMAGE_ID,
    COMPSHARE_PROVISION_LOGIN_MODE,
    COMPSHARE_PROVISION_MACHINE_TYPE,
    COMPSHARE_PROVISION_MEMORY_MB,
    COMPSHARE_PROVISION_NAME_PREFIX,
    COMPSHARE_PROVISION_TIMEOUT_SECONDS,
    COMPSHARE_REGION_DEFAULT,
    COMPSHARE_SSH_COMMAND_TIMEOUT_SECONDS,
    COMPSHARE_SSH_PORT,
    COMPSHARE_START_COMMAND,
    COMPSHARE_STATUS_POLL_INTERVAL_SECONDS,
    COMPSHARE_ZONE_DEFAULT,
)
from utils.sentry_util import AlertLevel, SentryUtil

from .comfyui_instance_pool import BaseComfyUIInstanceManager, InstanceMember

logger = logging.getLogger(__name__)

COMPSHARE_API_BASE_DEFAULT = "https://api.compshare.cn"

# 平台实例状态归一（State 枚举见模块 docstring；非 running 一律视为未就绪）
_STATUS_RUNNING = "running"

# IPSet 里的公网类型：BGP=大陆公网 IP，Internation=国际公网（内网为 Private，跳过）
_PUBLIC_IP_TYPES = frozenset({"BGP", "Internation"})

# 开机前状态预检里的"无需再发 start"状态：平台已在运行/已在启动流程中，发了也会被拒
# （或重复触发），交由通用层开机轮询等待即可
_BOOT_WAIT_STATES = frozenset({"running", "starting", "rebooting", "initializing", "resizing"})

# 就绪探测三态（见 _probe_comfyui）
_PROBE_READY = "ready"        # /system_stats 200
_PROBE_REFUSED = "refused"    # 连接拒绝/HTTP 非 200：端口通、服务没起（或异常）→ SSH 拉起
_PROBE_FILTERED = "filtered"  # 连接超时：SYN 被丢，更像平台防火墙拦截 → 尝试放行端口

# SSH 拉起 ComfyUI 的尝试冷却：confirm 轮询（约 15s 一次）期间不得反复 pkill 重启，
# 冷却窗口内只轮询就绪、不再发起拉起
_SSH_START_RETRY_COOLDOWN_SECONDS = 60.0

# UpdateCompShareInstancePorts 尝试冷却：接口语义/参数以平台实测为准，失败降级日志，
# 不在每轮轮询里重试轰炸
_PORT_OPEN_RETRY_COOLDOWN_SECONDS = 300.0

# SSH 连接建立超时（连接/横幅/鉴权各阶段共用一个兜底）
_SSH_CONNECT_TIMEOUT_SECONDS = 15


def _send_alert(alert_type: str, message: str, context: Optional[dict] = None) -> None:
    SentryUtil.send_alert(alert_type=alert_type, message=message, level=AlertLevel.ERROR, context=context)


class CompshareApiError(RuntimeError):
    """优云智算平台 API 业务失败（SDK RetCodeException 或防御性包装）。

    继承 RuntimeError 以兼容通用池层 ``except (requests.RequestException, RuntimeError)``
    调用点；action/code/message 供上层翻译成可操作文案。
    """

    def __init__(self, message: str, action: Optional[str] = None,
                 code: Optional[int] = None, msg: str = ""):
        super().__init__(message)
        self.action = action
        self.code = code
        self.msg = msg


class CompshareInstanceManager(BaseComfyUIInstanceManager):
    """优云智算平台 adapter：状态/开关机/地址解析 + ComfyUI 拉起自愈 + 开通销毁。"""

    config_prefix = "compshare"
    provider_name = "compshare"
    api_base_default = COMPSHARE_API_BASE_DEFAULT
    boot_timeout_seconds = COMPSHARE_BOOT_TIMEOUT_SECONDS
    comfyui_ready_timeout_seconds = COMPSHARE_COMFYUI_READY_TIMEOUT_SECONDS
    status_cache_seconds = COMPSHARE_INSTANCE_STATUS_CACHE_SECONDS
    idle_check_interval_seconds = COMPSHARE_IDLE_CHECK_INTERVAL_SECONDS
    idle_shutdown_minutes_default = COMPSHARE_IDLE_SHUTDOWN_MINUTES_DEFAULT
    status_poll_interval_seconds = COMPSHARE_STATUS_POLL_INTERVAL_SECONDS
    watchdog_thread_name = "compshare-idle-watchdog"

    def __init__(self):
        super().__init__()
        # SSH 拉起 ComfyUI 最近一次尝试时间（按实例 ID；见 _SSH_START_RETRY_COOLDOWN_SECONDS）
        self._ssh_start_attempted_at: dict[str, float] = {}
        # 放行端口最近一次尝试时间（按实例 ID；见 _PORT_OPEN_RETRY_COOLDOWN_SECONDS）
        self._port_open_attempted_at: dict[str, float] = {}

    # ==================== 配置 ====================

    def _read_config(self) -> dict:
        """读动态配置（热更新）；通用层以 ``api_key`` 作凭据闸门，映射 AccessKey 两把。"""
        cfg = super()._read_config()
        public_key = str(get_dynamic_config_value(
            self.config_prefix, "public_key", default=""
        ) or "").strip()
        private_key = str(get_dynamic_config_value(
            self.config_prefix, "private_key", default=""
        ) or "").strip()
        # 通用池层 6 处闸门（is_configured/acquire/reserve/query/watchdog/ensure）只认
        # api_key：AccessKey ID + Secret 齐备才放行，避免只配一把时进入半可用状态静默失败
        cfg["api_key"] = private_key if (public_key and private_key) else ""
        cfg["public_key"] = public_key
        cfg["private_key"] = private_key
        cfg["project_id"] = str(get_dynamic_config_value(
            self.config_prefix, "project_id", default=""
        ) or "").strip()
        cfg["region"] = str(get_dynamic_config_value(
            self.config_prefix, "region", default=COMPSHARE_REGION_DEFAULT
        ) or COMPSHARE_REGION_DEFAULT).strip()
        cfg["zone"] = str(get_dynamic_config_value(
            self.config_prefix, "zone", default=COMPSHARE_ZONE_DEFAULT
        ) or COMPSHARE_ZONE_DEFAULT).strip()
        cfg["ssh_password"] = str(get_dynamic_config_value(
            self.config_prefix, "ssh_password", default=""
        ) or "")
        return cfg

    def is_configured(self) -> bool:
        """凭据（AccessKey ID + Secret）与至少一个实例都已配置。"""
        cfg = self._read_config()
        return bool(cfg.get("public_key")) and bool(cfg.get("private_key")) \
            and bool(self._configured_members(cfg))

    def provision_readiness(self) -> dict:
        """一键开通凭据齐备情况（供 admin 预检给出可操作文案；只回布尔不回值本身）。"""
        cfg = self._read_config()
        return {
            "has_public_key": bool(cfg.get("public_key")),
            "has_private_key": bool(cfg.get("private_key")),
            "has_ssh_password": bool((cfg.get("ssh_password") or "").strip()),
        }

    # ==================== ucloud SDK 客户端 ====================

    def _get_client(self, cfg: dict):
        """构建 ucompshare 子服务客户端（每次调用现建：凭据热更新即时生效）。

        SDK 为可选依赖：未安装时抛带安装提示的 RuntimeError（模块导入不受影响，
        注册表/管理页仍可用）。
        """
        if Client is None:
            raise RuntimeError(
                "ucloud-sdk-python3 未安装，无法调用优云智算平台 API："
                "请先 pip install ucloud-sdk-python3（requirements.txt 已声明）"
            )
        client = Client({
            "public_key": cfg["public_key"],
            "private_key": cfg["private_key"],
            "project_id": cfg.get("project_id") or None,
            "region": cfg.get("region") or COMPSHARE_REGION_DEFAULT,
            "base_url": cfg.get("base_url") or COMPSHARE_API_BASE_DEFAULT,
            "timeout": int(COMPSHARE_API_TIMEOUT_SECONDS),
            "max_retries": 0,
        })
        return client.ucompshare()

    def _api_call(self, cfg: dict, method_name: str, params: dict,
                  timeout_seconds: Optional[int] = None) -> dict:
        """调用 SDK snake_case 方法并把 RetCodeException 翻译成 CompshareApiError。

        所有平台调用统一走此出口，便于测试在 ``_get_client`` 边界打桩。
        timeout_seconds 是 SDK invoke 的单请求超时选项（**kwargs，不进请求体）。
        """
        sub = self._get_client(cfg)
        options = {"timeout": timeout_seconds} if timeout_seconds else {}
        try:
            return getattr(sub, method_name)(dict(params), **options)
        except Exception as exc:
            raise self._translate_sdk_error(method_name, exc) from exc

    @staticmethod
    def _translate_sdk_error(method_name: str, exc: Exception) -> Exception:
        if isinstance(exc, CompshareApiError):
            return exc
        if _RetCodeException is not None and isinstance(exc, _RetCodeException):
            code = getattr(exc, "code", None)
            message = str(getattr(exc, "message", "") or exc)
            action = getattr(exc, "action", None) or method_name
            return CompshareApiError(
                f"优云智算 API 调用失败: {action} - {code}: {message}",
                action=action, code=code if isinstance(code, int) else None, msg=message,
            )
        return CompshareApiError(
            f"优云智算平台调用异常: {method_name} {type(exc).__name__}: {exc}",
            action=method_name,
        )

    # ==================== 平台 API 封装 ====================

    def _describe_instance(self, cfg: dict, instance_id: str) -> dict:
        """查询单实例详情；查无实例或平台失败均抛 CompshareApiError。

        实例列表键优先 ``UHostSet``；兼容 ``InstanceSet``（响应键名平台未在 SDK 校验，
        防御性双兼容，见 docs/drivers/compshare_comfyui_api_config.md 未验证清单）。
        """
        data = self._api_call(
            cfg, "describe_comp_share_instance", {"UHostIds": [instance_id]}
        )
        payload = data or {}
        hosts = payload.get("UHostSet") or payload.get("InstanceSet") or []
        for host in hosts:
            if str(host.get("UHostId") or "") == instance_id:
                return host
        raise CompshareApiError(
            f"优云智算实例不存在或不可见: id={instance_id}"
            f"（请确认实例属于当前配置的 AccessKey 账号与项目）",
            action="DescribeCompShareInstance",
        )

    @staticmethod
    def _instance_zone(host: dict, cfg: dict) -> str:
        """开关机/销毁/放行端口的 Zone 取实例自身（跨可用区安全），配置值仅兜底。"""
        return str(host.get("Zone") or "").strip() or cfg.get("zone") or COMPSHARE_ZONE_DEFAULT

    @staticmethod
    def _extract_public_ip(host: dict) -> str:
        """从 IPSet 提取公网 IP（BGP=大陆 / Internation=国际；跳过 Private 内网）。"""
        for item in host.get("IPSet") or []:
            ip = str(item.get("IP") or "").strip()
            ip_type = str(item.get("Type") or "").strip()
            if ip and (ip_type in _PUBLIC_IP_TYPES or (ip_type and ip_type != "Private")):
                return ip
        return ""

    # ==================== 通用池平台 hook ====================

    def _is_permanent_failure(self, exc: Exception) -> bool:
        """优云智算「实例在平台侧不可见」判定。

        ``describe_comp_share_instance`` 查不到实例（已销毁、或不属于当前
        AccessKey 账号/项目）时抛的 CompshareApiError 属永久性故障：重试永远
        不会成功，任务必须尽快落终态失败（并退款）。
        """
        if not isinstance(exc, CompshareApiError):
            return False
        message = f"{exc} {getattr(exc, 'msg', '') or ''}"
        return any(
            token in message
            for token in ("实例不存在", "不存在或不可见", "NotFound", "not found")
        )

    def _query_instance_status(self, member: InstanceMember, cfg: dict) -> Optional[str]:
        host = self._describe_instance(cfg, member.instance_id)
        return str(host.get("State") or "").strip().lower() or None

    def _request_boot(self, member: InstanceMember, cfg: dict) -> None:
        """先查状态再开机：Stopping 时 start 必被平台拒绝（还白计一次失败）；
        过渡态/运行中幂等返回，交由通用层开机轮询等待。"""
        host = self._describe_instance(cfg, member.instance_id)
        state = str(host.get("State") or "").strip().lower()
        if state == "stopping":
            raise RuntimeError(
                f"优云智算实例正在关机中（Stopping），无法发起开机，请稍后重试: "
                f"id={member.instance_id}"
            )
        if state in _BOOT_WAIT_STATES:
            return
        try:
            self._api_call(
                cfg, "start_comp_share_instance",
                {"UHostId": member.instance_id, "Zone": self._instance_zone(host, cfg)},
            )
        except CompshareApiError as exc:
            # describe→start 间隙状态可能变化：平台对运行中实例重复开机可能报错（含
            # running 字样），幂等成功继续轮询
            message = str(getattr(exc, "msg", "") or exc)
            if "running" in message.lower() or "运行" in message:
                return
            raise RuntimeError(f"优云智算开机请求失败: {exc}") from exc

    def _request_shutdown(self, member: InstanceMember, cfg: dict) -> None:
        # Postpay 关机不收计算费，数据保留——固定实例模式只关机不销毁
        host = self._describe_instance(cfg, member.instance_id)
        self._api_call(
            cfg, "stop_comp_share_instance",
            {"UHostId": member.instance_id, "Zone": self._instance_zone(host, cfg)},
        )

    def _resolve_comfyui_base(self, member: InstanceMember, cfg: dict) -> str:
        """地址 = http://{公网IP}:8188（每次现查 describe，规避开关机后 IP 漂移）。

        通用层无论走"刚开机"还是"本来就运行"的路径都会经过这里——ComfyUI 拉起挂在
        此处（而非仅开机后）才能覆盖"平台 Running 但服务没起"的场景。
        """
        comfyui_base = self._comfyui_base_for(member, cfg)
        self._ensure_comfyui_started(member, cfg, comfyui_base=comfyui_base)
        return comfyui_base

    def _on_shutdown_error(self, member: InstanceMember, exc: Exception) -> None:
        _send_alert(
            "COMPSHARE_IDLE_SHUTDOWN_FAILED",
            f"优云智算实例空闲自动关机失败（下一轮重试）: id={member.instance_id}, {exc}",
        )

    # ==================== ComfyUI 拉起与端口自愈 ====================

    def comfyui_base_url(self, instance_id: str = "") -> str:
        """驱动轮询用地址：describe 现查公网 IP → http://{ip}:8188。

        与仙宫云域名公式不同，公网 IP 开关机后可能漂移，必须每次现查；
        只做地址解析、不触发 SSH 拉起（轮询期绝不盲目拉起实例，拉起只在
        ensure/acquire 路径的 _ensure_comfyui_started）。
        """
        cfg = self._read_config()
        member = self._member_for_id(cfg, instance_id)
        return self._comfyui_base_for(member, cfg)

    def _comfyui_base_for(self, member: InstanceMember, cfg: dict) -> str:
        """仅解析地址（不触发拉起）：describe → 公网 IP → http://{ip}:8188。"""
        host = self._describe_instance(cfg, member.instance_id)
        ip = self._extract_public_ip(host)
        if not ip:
            raise RuntimeError(
                f"优云智算实例未返回公网 IP（IPSet 无 BGP/Internation 记录）: "
                f"id={member.instance_id}，请确认实例已完成开机且公网 IP 已分配"
            )
        return f"http://{ip}:{COMPSHARE_COMFYUI_PORT}"

    def _ensure_comfyui_started(self, member: InstanceMember, cfg: dict,
                                comfyui_base: Optional[str] = None) -> bool:
        """确保 ComfyUI 可达（幂等 + 冷却闸门），返回当前是否就绪。

        三态探测（见 _probe_comfyui）：
        - ready：清冷却直接返回；
        - refused（服务没起）：SSH 冷却闸门内执行镜像内启动脚本拉起（2026-11-27 起
          脚本为幂等守护版：守护循环已活则直接退出，不会打断/重复启动服务；
          ComfyUI 进程级自愈由实例内守护循环负责，本层只负责「循环也死了」的兜底）；
        - filtered（疑似防火墙拦截）：不重启（服务可能活着），端口放行冷却闸门内
          用 UpdateCompShareInstancePorts 放行 TCP 23/8188。

        未就绪返回 False，交由调用方的就绪轮询（通用层 _wait_comfyui_ready /
        probe_provision_status / 看门狗下一轮）确认。
        """
        if comfyui_base is None:
            comfyui_base = self._comfyui_base_for(member, cfg)
        probe = self._probe_comfyui(comfyui_base)
        now = time.time()
        if probe == _PROBE_READY:
            self._ssh_start_attempted_at.pop(member.instance_id, None)
            self._port_open_attempted_at.pop(member.instance_id, None)
            return True
        if probe == _PROBE_REFUSED:
            last = self._ssh_start_attempted_at.get(member.instance_id, 0.0)
            if now - last < _SSH_START_RETRY_COOLDOWN_SECONDS:
                logger.info(
                    "优云智算实例 ComfyUI 未就绪且距上次 SSH 拉起不足 %ss，仅继续等待: id=%s",
                    int(_SSH_START_RETRY_COOLDOWN_SECONDS), member.instance_id,
                )
                return False
            self._ssh_start_attempted_at[member.instance_id] = now
            self._start_comfyui_via_ssh(member, cfg)
            return False  # 服务仍在启动，交由上层就绪轮询确认
        # filtered：疑似平台防火墙拦截 8188
        last = self._port_open_attempted_at.get(member.instance_id, 0.0)
        if now - last < _PORT_OPEN_RETRY_COOLDOWN_SECONDS:
            return False
        self._port_open_attempted_at[member.instance_id] = now
        self._open_comfyui_port_if_needed(member, cfg)
        return False

    def _start_comfyui_via_ssh(self, member: InstanceMember, cfg: dict) -> None:
        """SSH（root@公网IP:23 密码登录）执行镜像内启动脚本拉起 ComfyUI。"""
        password = (cfg.get("ssh_password") or "").strip()
        if not password:
            raise RuntimeError(
                "优云智算实例 ComfyUI 未运行且无法 SSH 拉起：请先在系统配置填写 "
                "compshare.ssh_password（镜像容器不自启 ComfyUI，开机后需 SSH 执行 "
                f"{COMPSHARE_START_COMMAND}）"
            )
        host = self._describe_instance(cfg, member.instance_id)
        ip = self._extract_public_ip(host)
        if not ip:
            raise RuntimeError(f"优云智算实例未返回公网 IP，无法 SSH 拉起: id={member.instance_id}")
        logger.info(
            "优云智算实例 ComfyUI 未就绪，SSH 拉起中: id=%s, host=%s:%s",
            member.instance_id, ip, COMPSHARE_SSH_PORT,
        )
        output = self._ssh_run_command(ip, password, COMPSHARE_START_COMMAND)
        logger.info(
            "优云智算实例 ComfyUI 拉起命令已执行: id=%s, output=%s",
            member.instance_id, (output or "")[:120],
        )

    def _open_comfyui_port_if_needed(self, member: InstanceMember, cfg: dict) -> None:
        """UpdateCompShareInstancePorts 放行 TCP 23/8188。

        平台语义是"更改实例端口信息"（整体替换）：必须连同 SSH 端口 23 一起提交，
        否则会把 SSH 锁死、后续拉起彻底失效。失败降级日志不阻塞流程——由通用层
        就绪等待超时的提示引导人工到控制台放行。
        """
        host = self._describe_instance(cfg, member.instance_id)
        try:
            self._api_call(
                cfg, "update_comp_share_instance_ports",
                {
                    "UHostId": member.instance_id,
                    "Zone": self._instance_zone(host, cfg),
                    "TcpPorts": [COMPSHARE_SSH_PORT, COMPSHARE_COMFYUI_PORT],
                },
            )
            logger.info(
                "优云智算实例已请求放行 TCP %s/%s: id=%s",
                COMPSHARE_SSH_PORT, COMPSHARE_COMFYUI_PORT, member.instance_id,
            )
        except CompshareApiError as exc:
            logger.warning(
                "优云智算放行端口失败（不阻塞流程；若 8188 持续不可达请到控制台手动放行）: "
                "id=%s, %s", member.instance_id, exc,
            )

    @staticmethod
    def _probe_comfyui(comfyui_base: str) -> str:
        """三态探测（常量语义见模块顶部 _PROBE_*）。

        连接超时归 filtered：防火墙丢 SYN 的表现就是 connect 挂到超时；服务没起时
        内核通常立刻回 RST（ConnectionError）。非 200（如网关 502）归 refused。
        """
        try:
            resp = requests.get(f"{comfyui_base}/system_stats", timeout=8)
        except requests.exceptions.Timeout:
            return _PROBE_FILTERED
        except requests.exceptions.ConnectionError:
            return _PROBE_REFUSED
        except requests.RequestException:
            return _PROBE_REFUSED
        return _PROBE_READY if resp.status_code == 200 else _PROBE_REFUSED

    @staticmethod
    def _probe_comfyui_ready(comfyui_base: str) -> bool:
        return CompshareInstanceManager._probe_comfyui(comfyui_base) == _PROBE_READY

    def _wait_comfyui_ready(self, comfyui_base: str) -> str:
        """就绪等待超时附带上平台可操作的提示（8188 未放行是首要怀疑对象）。"""
        try:
            return super()._wait_comfyui_ready(comfyui_base)
        except RuntimeError as exc:
            raise RuntimeError(
                f"{exc}（优云智算提示：若 SSH 拉起已执行仍超时，多为平台防火墙拦截公网 "
                f"8188——请到优云智算控制台放行 TCP 8188/23，或检查实例内 ComfyUI 日志）"
            ) from exc

    def _on_watchdog(self, member: InstanceMember, cfg: dict) -> None:
        """空闲关机前确保 ComfyUI 存活：服务挂了先拉起，否则 /queue 查询失败会被
        通用层保守判忙、空闲关机永远无法执行（实例空烧计费）。未就绪（含冷却窗口
        与疑似防火墙拦截）抛错让本轮跳过关机，下一轮重试。"""
        if not self._ensure_comfyui_started(member, cfg):
            raise RuntimeError(f"ComfyUI 未就绪，本轮跳过空闲关机: id={member.instance_id}")

    @staticmethod
    def _ssh_run_command(host: str, password: str, command: str) -> str:
        """paramiko 单命令执行（连接即用即断；脚本内 setsid nohup 后台进程不受断连影响）。

        exec_command 的 timeout 只作用于 channel 读，不约束 recv_exit_status——远端
        命令挂起时必须按 deadline 轮询退出状态，否则调用线程（调度/看门狗）会被无限
        挂起。paramiko 异常不在通用池层 ``except (RequestException, RuntimeError)``
        名单里，统一包装成 RuntimeError 才能被正确计失败。
        """
        if paramiko is None:
            raise RuntimeError(
                "paramiko 未安装，无法 SSH 拉起 ComfyUI："
                "请先 pip install paramiko（requirements.txt 已声明）"
            )
        client = paramiko.SSHClient()
        try:
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            client.connect(
                hostname=host,
                port=COMPSHARE_SSH_PORT,
                username="root",
                password=password,
                timeout=_SSH_CONNECT_TIMEOUT_SECONDS,
                banner_timeout=_SSH_CONNECT_TIMEOUT_SECONDS,
                auth_timeout=_SSH_CONNECT_TIMEOUT_SECONDS,
                allow_agent=False,
                look_for_keys=False,
            )
            _stdin, stdout, _stderr = client.exec_command(
                command, timeout=COMPSHARE_SSH_COMMAND_TIMEOUT_SECONDS,
            )
            channel = stdout.channel
            deadline = time.time() + COMPSHARE_SSH_COMMAND_TIMEOUT_SECONDS
            while not channel.exit_status_ready():
                if time.time() >= deadline:
                    raise RuntimeError(
                        f"SSH 命令执行超时（{COMPSHARE_SSH_COMMAND_TIMEOUT_SECONDS}s）: {command}"
                    )
                # 持续排空 stdout/stderr，防止远端写满管道后命令本身卡死
                while channel.recv_ready():
                    channel.recv(4096)
                while channel.recv_stderr_ready():
                    channel.recv_stderr(4096)
                time.sleep(0.2)
            exit_status = channel.recv_exit_status()
            output = stdout.read().decode("utf-8", errors="replace").strip()
            if exit_status != 0:
                raise RuntimeError(
                    f"SSH 拉起命令退出码非 0（exit={exit_status}）: {command}"
                )
            return output
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(
                f"优云智算 SSH 执行失败: {type(exc).__name__}: {exc}"
            ) from exc
        finally:
            client.close()

    # ==================== 一键开通 / 探测 / 销毁（admin 端点经 to_thread 调用） ====================

    def _provision_setting(self, field: str, default: Any) -> Any:
        """一键开通参数读动态配置 ``compshare.provision.<field>``，空值/非法值回落默认值。"""
        value = get_dynamic_config_value(
            self.config_prefix, "provision", field, default=default
        )
        if value is None or (isinstance(value, str) and not value.strip()):
            return default
        if isinstance(default, int) and not isinstance(default, bool):
            try:
                return int(str(value).strip())
            except (TypeError, ValueError):
                logger.warning(
                    "优云智算一键开通配置 compshare.provision.%s=%r 不是整数，回落 %r",
                    field, value, default,
                )
                return default
        if isinstance(default, str):
            return str(value).strip()  # 后台录入常带首尾空格，原样发给平台会被拒
        return value

    def create_instance(self, cfg: Optional[dict] = None, name: str = "") -> str:
        """按 compshare.provision.* 配置创建 Postpay 实例，返回实例 ID（uhost- 开头）。

        费用归属运营方账号（AccessKey 来自系统配置）；create 非幂等（SDK 强制
        max_retries=0），调用方须防重复提交。密码必须取 compshare.ssh_password：
        开机后 SSH 拉起 ComfyUI 与本管理器共用同一密码。
        """
        cfg = cfg or self._read_config()
        password = (cfg.get("ssh_password") or "").strip()
        if not password:
            raise RuntimeError(
                "优云智算一键开通需要 compshare.ssh_password（创建实例的 root 密码，"
                "开机后 SSH 拉起 ComfyUI 也用该密码）；请先在系统配置填写"
            )
        if len(password) < 8:
            raise RuntimeError("compshare.ssh_password 长度不足：平台要求密码至少 8 位")
        body = {
            "Zone": cfg["zone"],
            "MachineType": self._provision_setting("machine_type", COMPSHARE_PROVISION_MACHINE_TYPE),
            # 平台参数名大小写不统一：create 收 GPU（大写），价格接口才是 Gpu
            "GPU": self._provision_setting("gpu_count", COMPSHARE_PROVISION_GPU_COUNT),
            "GpuType": self._provision_setting("gpu_type", COMPSHARE_PROVISION_GPU_TYPE),
            "CPU": self._provision_setting("cpu", COMPSHARE_PROVISION_CPU),
            "Memory": self._provision_setting("memory_mb", COMPSHARE_PROVISION_MEMORY_MB),
            "ChargeType": COMPSHARE_PROVISION_CHARGE_TYPE,
            "CompShareImageId": self._provision_setting("image_id", COMPSHARE_PROVISION_IMAGE_ID),
            "LoginMode": COMPSHARE_PROVISION_LOGIN_MODE,
            # 平台要求密码 base64 编码后提交
            "Password": base64.b64encode(password.encode("utf-8")).decode("ascii"),
            "Disks": [{
                "IsBoot": True,
                "Size": self._provision_setting("disk_size_gb", COMPSHARE_PROVISION_DISK_SIZE_GB),
                "Type": COMPSHARE_PROVISION_DISK_TYPE,
            }],
            "Name": name or (
                f"{self._provision_setting('name_prefix', COMPSHARE_PROVISION_NAME_PREFIX)}"
                f"-{time.strftime('%Y%m%d')}-{uuid_mod.uuid4().hex[:4]}"
            ),
        }
        data = self._api_call(
            cfg, "create_comp_share_instance", body,
            timeout_seconds=COMPSHARE_PROVISION_TIMEOUT_SECONDS,
        )
        ids = (data or {}).get("UHostIds") or []
        instance_id = str(ids[0]).strip() if ids else ""
        if not instance_id:
            raise RuntimeError(
                f"优云智算 create 响应未包含实例 ID（响应形态需人工核对平台文档）: {str(data)[:200]}"
            )
        return instance_id

    def probe_provision_status(self, instance_id: str, cfg: Optional[dict] = None) -> dict:
        """单步探测开通进度：平台状态 + ComfyUI 就绪（未就绪时按三态自愈：拉起/放行端口）。

        供 Web confirm 端点在 ``asyncio.to_thread`` 里轮询；探测失败返回空状态由前端
        下轮重试，绝不抛出（避免轮询被打断）。
        """
        cfg = cfg or self._read_config()
        try:
            host = self._describe_instance(cfg, instance_id)
        except (requests.RequestException, RuntimeError) as exc:
            logger.warning(
                "优云智算开通探测查询实例状态失败（下一轮重试）: id=%s, %s", instance_id, exc
            )
            return {"status": "", "comfy_ready": False, "public_ip": ""}
        status = str(host.get("State") or "").strip().lower()
        member = InstanceMember(self.provider_name, instance_id, 0)
        public_ip = self._extract_public_ip(host)
        comfy_ready = False
        if status == _STATUS_RUNNING and public_ip:
            comfyui_base = f"http://{public_ip}:{COMPSHARE_COMFYUI_PORT}"
            # _ensure_comfyui_started 内建三态探测/冷却闸门：ready 直接跳过；refused→
            # SSH 拉起（脚本幂等守护版，重复执行安全）；filtered→放行端口。
            # 失败降级日志，下一轮轮询重试。
            try:
                self._ensure_comfyui_started(member, cfg, comfyui_base=comfyui_base)
            except (requests.RequestException, RuntimeError) as exc:
                logger.warning(
                    "优云智算开通探测自愈失败（下一轮重试）: id=%s, %s", instance_id, exc
                )
            comfy_ready = self._probe_comfyui_ready(comfyui_base)
        return {"status": status, "comfy_ready": comfy_ready, "public_ip": public_ip}

    def destroy_instance(self, instance_id: str, cfg: Optional[dict] = None) -> dict:
        """平台销毁实例（数据不可恢复）；摘池由 admin 端点在成功后处理。

        实例在平台上已不存在（手动销毁/已释放）时幂等成功返回，让摘池流程继续。
        """
        cfg = cfg or self._read_config()
        try:
            host = self._describe_instance(cfg, instance_id)
        except CompshareApiError as exc:
            if exc.code == 230 or "不存在" in str(getattr(exc, "msg", "") or exc):
                logger.warning(
                    "优云智算销毁前查询实例已不存在，按已销毁处理: id=%s", instance_id
                )
                return {}
            raise
        return self._api_call(
            cfg, "terminate_comp_share_instance",
            {"UHostId": instance_id, "Zone": self._instance_zone(host, cfg)},
        )


# 模块级单例：注册表/看门狗共享（scheduler 进程内唯一）
compshare_instance_manager = CompshareInstanceManager()
