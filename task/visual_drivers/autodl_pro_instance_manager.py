"""AutoDL Pro（api.autodl.com 开放 API）自托管 ComfyUI 平台适配器。

通用成员选择、原子预留、熔断、任务绑定与独立空闲看门狗位于
``comfyui_instance_pool.BaseComfyUIInstanceManager``（通用层零改动，接入套路同
compshare）；本文件只实现平台差异部分：实例状态查询/开关机请求/ComfyUI 地址解析
四个 hook + 开机前余额闸门 + 看门狗余额告警 + 平台 API 封装（含 https/http
协议降级）+ 实例销毁（一键开通配套，当前无调用方）。

平台事实（2026-11-22 调研，完整能力矩阵与仙宫云对照见
docs/autodl_provision_feasibility_20261122.md；接入配置见
docs/drivers/autodl_pro_comfyui_api_config.md）：
  - 载体必须是"容器实例 Pro"（普通容器实例无开放 API），HOST https://api.autodl.com；
    鉴权 ``Authorization: <裸 token>``（无 Bearer 前缀，需个人实名认证）
  - 固定实例模式：autodl_pro.instance_uuid 指向常驻实例（实例内预装 ComfyUI(6006 端口)
    + MiniMax H3 全套模型与节点包，构建工具包 temp/autodl_build_image.py），
    驱动按需开机、空闲自动关机停费，不销毁实例
  - ComfyUI 公网地址不是公式（仙宫云 https://{uuid}-8188.container.x-gpu.com 可计算），
    而是从 snapshot 的 service_6006_domain 读取——开机后必查一次 snapshot（跨开关机
    稳定性未实测，每次解析现查规避漂移）；协议未实测，就绪探测 https 失败自动降级 http
  - 开机：POST /api/v1/dev/instance/pro/power_on，body {"instance_uuid","payload":"gpu",
    "start_command"}（start_command 开机后执行、失败不关机、会覆盖创建时设置；
    API 暂不支持无卡开机）；关机：POST .../power_off（关机即停 GPU 计费，数据保留 60 天）
  - 状态：GET .../status?instance_uuid=...（官方为 GET+JSON body，第三方实测同时接受
    query string；响应 data 为状态字符串，官方仅示例 "running"，完整枚举未公布）；
    详情：GET .../snapshot（含 ssh/root_password、service_6006_domain 等）
  - **欠费不停机**：余额到 0 实例继续计费，欠超 ¥50 平台才保留删除数据权利（仙宫云欠费
    自动销毁）→ 开机前余额闸门（autodl_pro.min_balance_yuan，低于阈值拒绝开机）+
    看门狗运行期余额告警（节流 5 分钟）；无平台级闲置自动关机 → 实例内自杀守护兜底
    （镜像内 /root/autodl_idle_shutdown.py，独立于智剧通进程）
  - 响应统一封装 {"code": "Success", "data": ..., "msg": ...}；code != "Success" 为
    业务失败（错误响应形态官方未展开，防御性解析并保留原文）

线程模型与 fork 安全同通用层口径：调度器每任务新建事件循环，通用层用纯线程同步实现；
异步调用方经 asyncio.to_thread 进入（AGENTS.md 规则 1）。所有公开入口先做 pid 漂移
检测再碰继承锁，fork 子进程内生命周期调用为 no-op 或直接抛错。
"""
import logging
import time
from typing import Any, Optional

import requests

from config.config_util import get_dynamic_config_value
from config.constant import (
    AUTODL_PRO_BALANCE_ALERT_THROTTLE_SECONDS,
    AUTODL_PRO_BALANCE_API_DIVISOR,
    AUTODL_PRO_BOOT_TIMEOUT_SECONDS,
    AUTODL_PRO_COMFYUI_PORT,
    AUTODL_PRO_COMFYUI_READY_TIMEOUT_SECONDS,
    AUTODL_PRO_IDLE_CHECK_INTERVAL_SECONDS,
    AUTODL_PRO_IDLE_SHUTDOWN_MINUTES_DEFAULT,
    AUTODL_PRO_INSTANCE_STATUS_CACHE_SECONDS,
    AUTODL_PRO_MIN_BALANCE_YUAN_DEFAULT,
    AUTODL_PRO_START_COMMAND,
    AUTODL_PRO_STATUS_POLL_INTERVAL_SECONDS,
)
from utils.sentry_util import AlertLevel, SentryUtil

from .comfyui_instance_pool import BaseComfyUIInstanceManager, InstanceMember

logger = logging.getLogger(__name__)

AUTODL_PRO_API_BASE_DEFAULT = "https://api.autodl.com"

_PRO_API_PREFIX = "/api/v1/dev/instance/pro"

# 平台实例状态归一（官方仅示例 "running"，其余枚举未公布——非 running 一律视为未就绪）
_STATUS_RUNNING = "running"

# snapshot 响应中的 ComfyUI 公网地址字段（端口与平台公网映射端口一致，6006）
_SNAPSHOT_SERVICE_DOMAIN_KEY = f"service_{AUTODL_PRO_COMFYUI_PORT}_domain"


def _send_alert(alert_type: str, message: str, context: Optional[dict] = None) -> None:
    SentryUtil.send_alert(alert_type=alert_type, message=message, level=AlertLevel.ERROR, context=context)


class AutodlProApiError(RuntimeError):
    """AutoDL 开放 API 业务失败（响应 code != "Success"，或 HTTP 层错误携带平台错误体）。

    继承 RuntimeError 以兼容通用池层 ``except (requests.RequestException, RuntimeError)``
    调用点；code/msg 供上层翻译成可操作文案。body 保留原始响应文本供
    _request_boot 的"已 running"幂等判定（平台错误响应形态未实测，防御性保留）。
    """

    def __init__(self, message: str, code: Optional[str] = None, msg: str = "", body: str = ""):
        super().__init__(message)
        self.code = code
        self.msg = msg
        self.body = body


def _parse_platform_error(exc: requests.HTTPError) -> Optional[AutodlProApiError]:
    """AutoDL 业务错误可能随 4xx/5xx 状态码返回（错误响应形态官方未展开，实测项 T6）：
    尝试从响应体提取 {"code": 非 Success, "msg": ...}（仙宫云形态）或 {"msg"/"message": ...}
    等常见形态；均不匹配（纯网络层 HTTP 错误/非 JSON 体）返回 None 维持原 HTTPError。"""
    response = getattr(exc, "response", None)
    if response is None:
        return None
    try:
        payload = response.json()
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    code = payload.get("code")
    msg = str(payload.get("msg") or payload.get("message") or "")
    if code in (None, "Success") and not msg:
        return None
    try:
        body = response.text or ""
    except Exception:
        body = ""
    return AutodlProApiError(
        f"AutoDL API 业务错误: code={code}, msg={msg}",
        code=code if isinstance(code, str) else None,
        msg=msg,
        body=body,
    )


class AutodlProInstanceManager(BaseComfyUIInstanceManager):
    """AutoDL Pro 平台 adapter；旧单实例方法由通用池成员 0 兼容实现。"""

    config_prefix = "autodl_pro"
    provider_name = "autodl_pro"
    api_base_default = AUTODL_PRO_API_BASE_DEFAULT
    boot_timeout_seconds = AUTODL_PRO_BOOT_TIMEOUT_SECONDS
    comfyui_ready_timeout_seconds = AUTODL_PRO_COMFYUI_READY_TIMEOUT_SECONDS
    status_cache_seconds = AUTODL_PRO_INSTANCE_STATUS_CACHE_SECONDS
    idle_check_interval_seconds = AUTODL_PRO_IDLE_CHECK_INTERVAL_SECONDS
    idle_shutdown_minutes_default = AUTODL_PRO_IDLE_SHUTDOWN_MINUTES_DEFAULT
    status_poll_interval_seconds = AUTODL_PRO_STATUS_POLL_INTERVAL_SECONDS
    watchdog_thread_name = "autodl-pro-idle-watchdog"

    def __init__(self):
        super().__init__()
        # 余额告警节流基准（看门狗每分钟 tick，避免 Sentry 刷屏）
        self._last_balance_alert_at = 0.0

    # ==================== 配置 ====================

    def _read_config(self) -> dict:
        """读动态配置（热更新）；在通用层配置（凭据/成员/策略/空闲阈值）上追加
        AutoDL 特有的余额防护阈值。"""
        cfg = super()._read_config()
        cfg["min_balance_yuan"] = self._read_min_balance_yuan()
        return cfg

    def _read_min_balance_yuan(self) -> float:
        """余额防护阈值（元）：≤0 视为禁用闸门（开机不检查、运行期不告警）。"""
        raw = get_dynamic_config_value(
            self.config_prefix, "min_balance_yuan", default=AUTODL_PRO_MIN_BALANCE_YUAN_DEFAULT
        )
        try:
            yuan = float(raw)
        except (TypeError, ValueError):
            yuan = float(AUTODL_PRO_MIN_BALANCE_YUAN_DEFAULT)
        return yuan

    # ==================== 旧单实例公开入口 ====================

    def ensure_running(self, instance_id: str = "") -> str:
        """兼容旧调用方：等价于 ensure_instance_running（成员 0 或指定实例）。"""
        return self.ensure_instance_running(instance_id)

    def comfyui_base_url(self, instance_id: str = "") -> str:
        """驱动轮询用地址：snapshot 现查 service_6006_domain（地址跨开关机可能漂移，
        每次现查；只做地址解析，不触发开机——轮询期绝不盲目拉起实例）。"""
        cfg = self._read_config()
        member = self._member_for_id(cfg, instance_id)
        return self._resolve_comfyui_base(member, cfg)

    # ==================== 平台 API ====================

    @staticmethod
    def _api_post(base_url: str, api_key: str, path: str, body: Optional[dict] = None,
                  timeout: float = 30.0) -> Any:
        """POST 平台接口并校验统一响应封装 {"code": "Success", "data": ...}，返回 data。"""
        try:
            resp = requests.post(
                f"{base_url}{path}",
                headers={"Authorization": api_key, "Content-Type": "application/json"},
                json=body if body is not None else {},
                timeout=timeout,
            )
            resp.raise_for_status()
        except requests.HTTPError as exc:
            # 平台错误可能随 4xx/5xx 状态码返回（令牌无效/库存不足等），提取业务错误
            platform_error = _parse_platform_error(exc)
            if platform_error is not None:
                raise platform_error from exc
            raise
        payload = resp.json()
        if not isinstance(payload, dict) or payload.get("code") != "Success":
            error = payload if isinstance(payload, dict) else {}
            code = error.get("code")
            raise AutodlProApiError(
                f"AutoDL API 调用失败: {path} {str(payload)[:200]}",
                code=code if isinstance(code, str) else None,
                msg=str(error.get("msg") or error.get("message") or ""),
            )
        return payload.get("data")

    @staticmethod
    def _api_get_query(base_url: str, api_key: str, path: str, params: dict,
                       timeout: float = 30.0) -> Any:
        """GET 平台接口（query string 形态；status/snapshot 官方文档为 GET + JSON body，
        第三方客户端实测 Go 后端同时接受 query string，此处用 query string 走标准 requests）。"""
        try:
            resp = requests.get(
                f"{base_url}{path}",
                headers={"Authorization": api_key},
                params=params,
                timeout=timeout,
            )
            resp.raise_for_status()
        except requests.HTTPError as exc:
            platform_error = _parse_platform_error(exc)
            if platform_error is not None:
                raise platform_error from exc
            raise
        payload = resp.json()
        if not isinstance(payload, dict) or payload.get("code") != "Success":
            error = payload if isinstance(payload, dict) else {}
            code = error.get("code")
            raise AutodlProApiError(
                f"AutoDL API 响应异常: {path} {str(payload)[:200]}",
                code=code if isinstance(code, str) else None,
                msg=str(error.get("msg") or error.get("message") or ""),
            )
        return payload.get("data")

    def _query_balance_yuan(self, cfg: dict) -> Optional[float]:
        """查询账户余额（元）；查询失败返回 None（防护降级，不阻塞主流程）。"""
        try:
            data = self._api_post(cfg["base_url"], cfg["api_key"], "/api/v1/dev/wallet/balance")
            assets = (data or {}).get("assets")
            if isinstance(assets, (int, float)):
                return float(assets) / AUTODL_PRO_BALANCE_API_DIVISOR
            logger.warning(f"AutoDL 余额响应形态异常（防护降级）: {str(data)[:200]}")
            return None
        except (requests.RequestException, AutodlProApiError, RuntimeError) as exc:
            logger.warning(f"AutoDL 余额查询失败（防护降级）: {type(exc).__name__}")
            return None

    # ==================== 通用池平台 hook ====================

    def _query_instance_status(self, member: InstanceMember, cfg: dict) -> Optional[str]:
        data = self._api_get_query(
            cfg["base_url"], cfg["api_key"], f"{_PRO_API_PREFIX}/status",
            {"instance_uuid": member.instance_id},
        )
        return str(data or "").strip().lower() or None

    def _request_boot(self, member: InstanceMember, cfg: dict) -> None:
        try:
            self._api_post(
                cfg["base_url"], cfg["api_key"], f"{_PRO_API_PREFIX}/power_on",
                {
                    "instance_uuid": member.instance_id,
                    "payload": "gpu",
                    # start_command 幂等拉起 ComfyUI(6006) + 空闲自杀守护（镜像内约定路径）
                    "start_command": AUTODL_PRO_START_COMMAND,
                },
            )
        except (requests.HTTPError, AutodlProApiError) as exc:
            # 幂等：已处于开机中/运行中时平台可能拒绝重复开机，视作继续轮询
            # （错误响应形态未实测：AutodlProApiError.body / HTTPError 响应文本双重保留，
            # 关键字判定 "running"；平台语义变更时在此处适配）
            body = getattr(exc, "body", "") or getattr(getattr(exc, "response", None), "text", "") or ""
            if "running" not in body.lower():
                raise RuntimeError(f"AutoDL 开机请求失败: {exc}; {body[:200]}") from exc

    def _request_shutdown(self, member: InstanceMember, cfg: dict) -> None:
        # power_off 关机期间不收 GPU 费也不收磁盘费（磁盘费按日结算、与开关机无关），
        # 数据保留 60 天——固定实例模式只关机不销毁
        self._api_post(
            cfg["base_url"], cfg["api_key"],
            f"{_PRO_API_PREFIX}/power_off", {"instance_uuid": member.instance_id},
        )

    def _resolve_comfyui_base(self, member: InstanceMember, cfg: dict) -> str:
        """从 snapshot 读取 6006 端口公网地址（ComfyUI 地址非公式，必须查平台）。

        snapshot 查询失败时若该实例仍缓存有上次就绪验证过的地址则宽限放行（平台抖动
        不打断已运行任务）。
        """
        try:
            data = self._api_get_query(
                cfg["base_url"], cfg["api_key"], f"{_PRO_API_PREFIX}/snapshot",
                {"instance_uuid": member.instance_id},
            )
        except (requests.RequestException, RuntimeError) as exc:
            with self._lock:
                state = self._states.get(member.instance_id)
                cached_base = state.comfyui_base if state else None
            if cached_base:
                logger.warning(
                    "AutoDL snapshot 查询失败，宽限使用缓存地址: id=%s, %s",
                    member.instance_id, type(exc).__name__,
                )
                return cached_base
            raise RuntimeError(f"查询 AutoDL 实例详情（snapshot）失败: {exc}") from exc
        domain = str((data or {}).get(_SNAPSHOT_SERVICE_DOMAIN_KEY) or "").strip()
        if not domain:
            raise RuntimeError(
                "AutoDL 实例未返回 6006 端口公网地址（snapshot.service_6006_domain 为空）："
                "确认实例为容器实例 Pro 且已完成开机，或平台契约变更需人工核对"
            )
        return f"https://{domain}"

    def _wait_comfyui_ready(self, comfyui_base: str) -> str:
        """轮询 ComfyUI /system_stats 直至服务可访问（开机后 start_command 自启服务）。

        返回实际验证成功的地址（https 失败降级 http 时与入参不同，由通用层存入
        state.comfyui_base）。公网地址协议未实测（快照示例带 :8443、官方端口文档示例
        为 https，协议字段 service_6006_port_protocol 样例为 http）：每轮先试 https、
        连接/SSL 失败立即降级 http 重试，避免单一协议耗尽等待窗口。
        """
        deadline = time.time() + self.comfyui_ready_timeout_seconds
        fallback = comfyui_base.replace("https://", "http://", 1)
        candidates = [comfyui_base] if fallback == comfyui_base else [comfyui_base, fallback]
        while time.time() < deadline:
            for base in candidates:
                try:
                    resp = requests.get(f"{base}/system_stats", timeout=8)
                    if resp.status_code == 200:
                        return base
                except requests.RequestException:
                    pass
            time.sleep(self.status_poll_interval_seconds)
        raise RuntimeError(
            f"ComfyUI 服务就绪等待超时（{self.comfyui_ready_timeout_seconds}s）: {comfyui_base}"
        )

    def _before_boot(self, member: InstanceMember, cfg: dict) -> None:
        """开机前余额闸门（阈值 >0 时）：AutoDL 欠费不停机，必须防止在余额耗尽时
        继续拉起计费实例。"""
        min_balance = float(cfg.get("min_balance_yuan") or 0.0)
        if min_balance <= 0:
            return  # ≤0 禁用闸门，不查余额
        balance = self._query_balance_yuan(cfg)
        if balance is not None and balance < min_balance:
            raise RuntimeError(
                f"AutoDL 账户余额不足（{balance:.2f} 元 < 阈值 {min_balance:.2f} 元），"
                f"已拒绝开机：请先充值（4090D 约 ¥2.2/时、4090 ¥1.88/时开机计费，"
                f"关机期间不收 GPU 费）；AutoDL 欠费不会自动停机，请勿在余额耗尽时使用"
            )

    def _on_watchdog(self, member: InstanceMember, cfg: dict) -> None:
        """看门狗平台扩展（通用空闲关机判定之前）：运行期余额低于阈值持续告警
        （节流 5 分钟）；查询失败防护降级，不影响正常空闲关机。"""
        min_balance = float(cfg.get("min_balance_yuan") or 0.0)
        if min_balance <= 0:
            return
        balance = self._query_balance_yuan(cfg)
        if balance is not None and balance < min_balance:
            self._alert_low_balance(balance, min_balance)

    def _on_shutdown_error(self, member: InstanceMember, exc: Exception) -> None:
        _send_alert(
            "AUTODL_PRO_IDLE_SHUTDOWN_FAILED",
            f"AutoDL Pro 实例空闲自动关机失败（下一轮重试）: uuid={member.instance_id}, {exc}",
        )

    def _alert_low_balance(self, balance: float, threshold: float) -> None:
        """余额低于阈值的节流告警（看门狗每分钟 tick，避免 Sentry 刷屏）。"""
        now = time.time()
        with self._lock:
            if now - self._last_balance_alert_at < AUTODL_PRO_BALANCE_ALERT_THROTTLE_SECONDS:
                return
            self._last_balance_alert_at = now
        _send_alert(
            "AUTODL_PRO_LOW_BALANCE",
            f"AutoDL 账户余额偏低: {balance:.2f} 元 < 阈值 {threshold:.2f} 元"
            f"（AutoDL 欠费不会自动停机，请及时充值；实例空闲超阈值会自动关机）",
        )

    # ==================== 实例销毁（一键开通/清理配套，当前无调用方） ====================

    def destroy_instance(self, api_key: str, base_url: str, instance_uuid: str) -> None:
        """释放实例（数据全丢、不可恢复）：官方契约要求先关机再 release。

        平台契约：POST power_off（幂等容忍：已关机再关不报错即继续）→ POST release。
        必须用该实例所属账号的 token（实例归属谁，谁的 token 才能操作）。

        Raises:
            AutodlProApiError: 平台业务失败（实例不存在/令牌无权操作该实例等）
        """
        try:
            self._api_post(
                base_url, api_key, f"{_PRO_API_PREFIX}/power_off", {"instance_uuid": instance_uuid}
            )
        except (requests.HTTPError, AutodlProApiError) as exc:
            body = getattr(exc, "body", "") or getattr(getattr(exc, "response", None), "text", "") or ""
            # 已关机时平台可能拒绝重复关机，容忍后继续 release（错误形态未实测，宽松判定）
            if "shutdown" not in body.lower() and "关机" not in body:
                raise
        # 官方要求 release 前实例已关机；关机动作到生效存在时延，短暂等待降低 release 失败率
        time.sleep(AUTODL_PRO_STATUS_POLL_INTERVAL_SECONDS)
        self._api_post(
            base_url, api_key, f"{_PRO_API_PREFIX}/release", {"instance_uuid": instance_uuid}
        )


# 模块级单例：注册表/看门狗共享（scheduler 进程内唯一）
autodl_pro_instance_manager = AutodlProInstanceManager()
