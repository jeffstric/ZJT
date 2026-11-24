"""
AutoDL Pro 容器实例生命周期管理器（api.autodl.com 开放 API）

固定实例模式：autodl_pro.instance_uuid 指向常驻"容器实例 Pro"（实例内预装 ComfyUI(6006 端口)
+ MiniMax H3 全套模型与节点包，构建工具包 temp/autodl_build_image.py），驱动只做开机/关机，
不销毁实例：
  1. 任务到达 → ensure_running()：实例非 running 则 power_on，等待 running + ComfyUI 就绪
  2. 空闲看门狗：活跃任务为 0 且 ComfyUI 队列空且超过 idle_shutdown_minutes
     → POST power_off 关机停止 GPU 计费（关机数据保留，连续关机 60 天才释放）
  3. 余额防护（AutoDL 特有）：开机前余额低于 autodl_pro.min_balance_yuan 拒绝开机；
     运行期余额低于阈值持续 Sentry 告警。AutoDL 欠费不会自动停机（余额 0 继续扣，欠超
     50 元平台才保留删除数据权利），且无平台级"GPU 闲置自动关机"——智剧通进程死亡时
     由实例内自杀守护（镜像内 /root/autodl_idle_shutdown.py，queue 空 + GPU 低利用率
     持续 15 分钟 → /usr/bin/shutdown）兜底，与仙宫云的平台闲置关机等位。

线程模型说明：调度器（task/scheduler.py _run_async_task）每次任务新建事件循环，
asyncio.Lock/后台协程会跨循环失效，因此本管理器必须用纯线程同步实现
（threading.RLock + daemon 看门狗线程）；异步驱动经 asyncio.to_thread 调用本管理器。

⚠️ fork 安全（pid 守卫，口径同 xiangongyun_instance_manager/utils/download_io_pool.py）：
- 本管理器持有一把跨入口共享的 threading.RLock 和一个 daemon 看门狗线程。sync worker
  的 worker_start_method 可回退 fork（默认 spawn），fork 只复制调用线程：
  - 子进程不继承看门狗线程，但继承 RLock——若父进程恰在 ensure_running（持锁可达分钟级）
    时 fork，子进程拿到的是"永远锁死的锁"；
  - 因此所有公开入口在触碰 self._lock 之前先做 pid 漂移检测：fork 子进程内 task_started/
    task_finished 为 no-op、ensure_running 直接抛错（生命周期只允许主调度进程管理，
    防子进程与父进程竞态 power_on/关机）、query_instance_status 绕过共享缓存直查 API、
    看门狗永不启动。

平台 API 契约（官方文档 https://www.autodl.com/docs/instance_pro_api/，2026-11-22 调研，
细节与实测清单见 docs/autodl_provision_feasibility_20261122.md；鉴权：Authorization 头
直接放开发者 Token，裸 token 无 Bearer 前缀；HOST https://api.autodl.com）：
  - 开机：    POST {base}/api/v1/dev/instance/pro/power_on
              body {"instance_uuid", "payload": "gpu", "start_command"}（start_command
              开机后执行、失败不关机、会覆盖创建时设置；API 暂不支持无卡开机）
  - 关机：    POST {base}/api/v1/dev/instance/pro/power_off    body {"instance_uuid"}
  - 释放：    POST {base}/api/v1/dev/instance/pro/release      body {"instance_uuid"}
              （须先 power_off，否则可能无法释放）
  - 状态：    GET  {base}/api/v1/dev/instance/pro/status?instance_uuid=...（官方文档为
              GET + JSON body 形态，第三方客户端实测后端同时接受 query string，此处用
              query string；响应 data 为状态字符串，官方仅示例 "running"，完整枚举未公布）
  - 详情：    GET  {base}/api/v1/dev/instance/pro/snapshot?instance_uuid=...
              （含 ssh/root_password、payg_price、pull_image_progress、
              service_6006_domain —— 6006 端口公网访问地址，即 ComfyUI 地址）
  - 余额：    POST {base}/api/v1/dev/wallet/balance → data.assets / 1000 = 元
响应统一封装 {"code": "Success", "data": ..., "msg": "", "request_id": ...}；
code != "Success" 视为业务失败（错误形态细节官方未展开，防御性解析）。

与仙宫云（xiangongyun_instance_manager）的关键差异：
  - ComfyUI 公网地址不是公式（仙宫云 https://{uuid}-8188.container.x-gpu.com 可计算），
    而是从 snapshot 的 service_6006_domain 读取——开机后必查一次 snapshot 并缓存
    （跨开关机稳定性未实测，每次开机刷新缓存规避）；
  - ComfyUI 监听端口是 6006（平台仅 6006/6008 有公网映射），非仙宫云的 8188；
  - 关机语义：AutoDL power_off 关机期间不收 GPU 费也不收磁盘费（磁盘费只在实例存在期间
    按日结算，与开关机无关），数据保留 60 天；仙宫云 shutdown_release_gpu 收微量磁盘费
    但数据无限保留。
"""
import logging
import os
import threading
import time
from typing import Any, Optional

import requests

from config.config_util import get_dynamic_config_value
from config.constant import (
    AUTODL_PRO_BALANCE_ALERT_THROTTLE_SECONDS,
    AUTODL_PRO_BALANCE_API_DIVISOR,
    AUTODL_PRO_BOOT_TIMEOUT_SECONDS,
    AUTODL_PRO_COMFYUI_READY_TIMEOUT_SECONDS,
    AUTODL_PRO_COMFYUI_PORT,
    AUTODL_PRO_IDLE_CHECK_INTERVAL_SECONDS,
    AUTODL_PRO_IDLE_SHUTDOWN_MINUTES_DEFAULT,
    AUTODL_PRO_INSTANCE_STATUS_CACHE_SECONDS,
    AUTODL_PRO_MIN_BALANCE_YUAN_DEFAULT,
    AUTODL_PRO_START_COMMAND,
    AUTODL_PRO_STATUS_POLL_INTERVAL_SECONDS,
)
from utils.sentry_util import AlertLevel, SentryUtil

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

    继承 RuntimeError 以兼容既有 ``except (requests.RequestException, RuntimeError)``
    调用点；code/msg 供上层翻译成可操作文案。body 保留原始响应文本供
    _boot_instance 的"已 running"幂等判定（平台错误响应形态未实测，防御性保留）。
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


class AutodlProInstanceManager:
    """AutoDL Pro 固定实例生命周期管理器（线程安全单例，见模块 docstring）"""

    def __init__(self):
        self._owner_pid = os.getpid()
        self._lock = threading.RLock()
        # 活跃任务计数：驱动 submit_task 成功前 +1，check_status 终态 -1
        self._active_tasks = 0
        # 空闲计时基准：进程启动即起算（服务重启后接管 running 实例，无任务时到期自动关停）
        self._last_activity = time.time()
        self._status_cache: Optional[str] = None
        self._status_cached_at = 0.0
        # ComfyUI 公网地址缓存（来自 snapshot.service_6006_domain，非公式可计算）
        self._comfyui_base_cache: Optional[str] = None
        self._comfyui_base_cached_at = 0.0
        self._last_balance_alert_at = 0.0
        self._watchdog_started = False

    def _in_forked_child(self) -> bool:
        """pid 漂移检测：当前进程不是创建本管理器的进程（fork 子进程）。

        必须在触碰 self._lock 之前调用——fork 时父进程可能正持锁（ensure_running
        可达分钟级），子进程继承的 RLock 是"永远锁死的锁"，先取锁再判 pid 必死锁。
        """
        return os.getpid() != self._owner_pid

    # ==================== 配置 ====================

    def _read_config(self) -> dict:
        """读动态配置（热更新；管理后台改完 30s 内生效）"""
        return {
            "api_key": get_dynamic_config_value("autodl_pro", "api_key", default=""),
            "base_url": (get_dynamic_config_value("autodl_pro", "base_url", default=AUTODL_PRO_API_BASE_DEFAULT)
                         or AUTODL_PRO_API_BASE_DEFAULT).rstrip("/"),
            "instance_uuid": (get_dynamic_config_value("autodl_pro", "instance_uuid", default="") or "").strip(),
            "idle_shutdown_minutes": self._read_idle_minutes(),
            "min_balance_yuan": self._read_min_balance_yuan(),
        }

    @staticmethod
    def _read_idle_minutes() -> float:
        raw = get_dynamic_config_value(
            "autodl_pro", "idle_shutdown_minutes", default=AUTODL_PRO_IDLE_SHUTDOWN_MINUTES_DEFAULT
        )
        try:
            minutes = float(raw)
        except (TypeError, ValueError):
            minutes = float(AUTODL_PRO_IDLE_SHUTDOWN_MINUTES_DEFAULT)
        return max(1.0, minutes)

    @staticmethod
    def _read_min_balance_yuan() -> float:
        """余额防护阈值（元）：≤0 视为禁用闸门（开机不检查、运行期不告警）"""
        raw = get_dynamic_config_value(
            "autodl_pro", "min_balance_yuan", default=AUTODL_PRO_MIN_BALANCE_YUAN_DEFAULT
        )
        try:
            yuan = float(raw)
        except (TypeError, ValueError):
            yuan = float(AUTODL_PRO_MIN_BALANCE_YUAN_DEFAULT)
        return yuan

    def is_configured(self) -> bool:
        cfg = self._read_config()
        return bool(cfg["api_key"]) and bool(cfg["instance_uuid"])

    # ==================== 任务计数 ====================

    def task_started(self) -> None:
        """驱动提交任务前调用：计数 +1，推迟空闲关机（fork 子进程 no-op）"""
        if self._in_forked_child():
            return  # 子进程不参与生命周期，也不碰继承的 RLock
        with self._lock:
            self._active_tasks += 1
            self._last_activity = time.time()
            self._ensure_watchdog()

    def task_finished(self) -> None:
        """驱动任务到终态（SUCCESS/FAILED）时调用：计数 -1，重置空闲计时（fork 子进程 no-op）"""
        if self._in_forked_child():
            return
        with self._lock:
            self._active_tasks = max(0, self._active_tasks - 1)
            self._last_activity = time.time()

    @property
    def active_tasks(self) -> int:
        if self._in_forked_child():
            return 0  # 子进程计数无意义（fork 只复制调用线程，计数是主进程簿记）
        with self._lock:
            return self._active_tasks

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

    def query_instance_status(self, cfg: Optional[dict] = None) -> Optional[str]:
        """查询实例状态；平台 API 不可达返回 None（交由调用方决定语义）

        fork 子进程内绕过共享缓存直查 API（继承的缓存/锁属于父进程，子进程不读写）。
        """
        cfg = cfg or self._read_config()
        if not cfg["instance_uuid"] or not cfg["api_key"]:
            return None
        forked = self._in_forked_child()
        if not forked:
            with self._lock:
                if (self._status_cached_at
                        and time.time() - self._status_cached_at < AUTODL_PRO_INSTANCE_STATUS_CACHE_SECONDS
                        and self._status_cache is not None):
                    return self._status_cache
        data = self._api_get_query(
            cfg["base_url"], cfg["api_key"], f"{_PRO_API_PREFIX}/status",
            {"instance_uuid": cfg["instance_uuid"]},
        )
        status = str(data or "").strip().lower() or None
        if not forked:
            with self._lock:
                self._status_cache = status
                self._status_cached_at = time.time()
        return status

    def _query_balance_yuan(self, cfg: dict) -> Optional[float]:
        """查询账户余额（元）；查询失败返回 None（防护降级，不阻塞主流程）"""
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

    # ==================== 开机保障 ====================

    def ensure_running(self) -> str:
        """
        确保实例 running 且 ComfyUI 就绪，返回 ComfyUI 公网地址。

        - 冷启动串行等待（power_on ~分钟级 + ComfyUI 就绪 ~分钟级），调用方应经
          asyncio.to_thread 包裹避免阻塞事件循环
        - 并发任务在 RLock 上串行化：首个任务完成开机后，后续任务命中
          状态缓存立即返回
        - 平台 API 短暂不可达时，若缓存仍为 running 则放行（宽限语义，
          避免平台抖动打断已运行任务的提交）
        - 开机前余额闸门：余额低于 autodl_pro.min_balance_yuan（阈值 >0 时）拒绝
          开机——AutoDL 欠费不停机，闸门防止在余额耗尽时继续拉起计费实例

        Raises:
            RuntimeError: 配置缺失、余额不足、当前处于 fork 子进程（生命周期只允许
                主调度进程管理——子进程开机/关机会与父进程竞态）、开机超时或
                snapshot 未返回 ComfyUI 公网地址
        """
        if self._in_forked_child():
            raise RuntimeError(
                "AutoDL Pro 实例生命周期只在主调度进程管理（fork 子进程禁止 power_on/关机，"
                "防止与父进程竞态；驱动不应在子进程内提交任务）"
            )
        cfg = self._read_config()
        if not cfg["api_key"] or not cfg["instance_uuid"]:
            raise RuntimeError(
                "AutoDL Pro 驱动未配置：需要 autodl_pro.api_key 与 autodl_pro.instance_uuid"
                "（管理后台系统配置搜索 autodl_pro. 填写）"
            )

        with self._lock:
            self._ensure_watchdog()
            cached = None
            if (self._status_cached_at
                    and time.time() - self._status_cached_at < AUTODL_PRO_INSTANCE_STATUS_CACHE_SECONDS
                    and self._status_cache is not None):
                cached = self._status_cache
            comfy_cached = (self._comfyui_base_cache
                            and time.time() - self._comfyui_base_cached_at
                            < AUTODL_PRO_INSTANCE_STATUS_CACHE_SECONDS * 20)
            if cached == _STATUS_RUNNING and comfy_cached:
                return self._comfyui_base_cache

            status = None
            try:
                status = self.query_instance_status(cfg)
            except (requests.RequestException, RuntimeError) as exc:
                # 平台 API 抖动：缓存若为 running 则放行，否则向上抛系统错
                if self._status_cache == _STATUS_RUNNING and self._comfyui_base_cache:
                    self._touch_activity()
                    return self._comfyui_base_cache
                raise RuntimeError(f"查询 AutoDL 实例状态失败: {exc}") from exc

            if status != _STATUS_RUNNING:
                self._boot_instance(cfg)

            comfyui_base = self._resolve_comfyui_base(cfg)
            # 就绪探测返回实际验证成功的地址（https 失败降级 http 时二者不同）
            comfyui_base = self._wait_comfyui_ready(comfyui_base)
            with self._lock:
                self._status_cache = _STATUS_RUNNING
                self._status_cached_at = time.time()
                self._comfyui_base_cache = comfyui_base
                self._comfyui_base_cached_at = time.time()
                self._last_activity = time.time()
            return comfyui_base

    def _boot_instance(self, cfg: dict) -> None:
        """开机并轮询至 running（调用方持有/不持有锁均可，内部自带锁语义）。

        含开机前余额闸门：余额低于阈值（阈值 >0 时）拒绝开机——AutoDL 欠费不会自动
        停机，必须在拉起计费实例前拦截。
        """
        uuid = cfg["instance_uuid"]
        min_balance = cfg["min_balance_yuan"]
        if min_balance > 0:
            balance = self._query_balance_yuan(cfg)
            if balance is not None and balance < min_balance:
                raise RuntimeError(
                    f"AutoDL 账户余额不足（{balance:.2f} 元 < 阈值 {min_balance:.2f} 元），"
                    f"已拒绝开机：请先充值（4090D 约 ¥2.2/时、4090 ¥1.88/时开机计费，"
                    f"关机期间不收 GPU 费）；AutoDL 欠费不会自动停机，请勿在余额耗尽时使用"
                )
        deadline = time.time() + AUTODL_PRO_BOOT_TIMEOUT_SECONDS
        try:
            self._api_post(
                cfg["base_url"], cfg["api_key"], f"{_PRO_API_PREFIX}/power_on",
                {
                    "instance_uuid": uuid,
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
        while time.time() < deadline:
            time.sleep(AUTODL_PRO_STATUS_POLL_INTERVAL_SECONDS)
            try:
                # 开机轮询必须直查平台：query_instance_status 会命中 shutdown 缓存，
                # 导致永远无法看到后续 running 状态。
                data = self._api_get_query(
                    cfg["base_url"], cfg["api_key"], f"{_PRO_API_PREFIX}/status",
                    {"instance_uuid": uuid},
                )
                status = str(data or "").strip().lower() or None
            except (requests.RequestException, RuntimeError):
                continue  # 轮询期平台抖动容忍，等下一轮
            if status == _STATUS_RUNNING:
                with self._lock:
                    self._status_cache = status
                    self._status_cached_at = time.time()
                return
            # 未知状态（完整枚举未公布，实测项 T4）：非 running 一律继续等至超时由外层报错
        raise RuntimeError(
            f"AutoDL 实例开机超时（{AUTODL_PRO_BOOT_TIMEOUT_SECONDS}s）：uuid={uuid}"
        )

    def _resolve_comfyui_base(self, cfg: dict) -> str:
        """从 snapshot 读取 6006 端口公网地址（ComfyUI 地址非公式，必须查平台）。

        snapshot 查询失败时若缓存仍有效则宽限放行（平台抖动不打断已运行任务）。
        """
        uuid = cfg["instance_uuid"]
        try:
            data = self._api_get_query(
                cfg["base_url"], cfg["api_key"], f"{_PRO_API_PREFIX}/snapshot",
                {"instance_uuid": uuid},
            )
        except (requests.RequestException, RuntimeError) as exc:
            if self._comfyui_base_cache:
                logger.warning(f"AutoDL snapshot 查询失败，宽限使用缓存地址: {type(exc).__name__}")
                return self._comfyui_base_cache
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

        返回实际验证成功的地址（https 失败降级 http 时与入参不同）。

        公网地址协议未实测（快照示例带 :8443、官方端口文档示例为 https，协议字段
        service_6006_port_protocol 样例为 http）：每轮先试 https、连接/SSL 失败立即
        降级 http 重试，避免单一协议耗尽等待窗口。
        """
        deadline = time.time() + AUTODL_PRO_COMFYUI_READY_TIMEOUT_SECONDS
        fallback = comfyui_base.replace("https://", "http://", 1)
        candidates = [comfyui_base] if fallback == comfyui_base else [comfyui_base, fallback]
        while time.time() < deadline:
            for base in candidates:
                try:
                    resp = requests.get(f"{base}/system_stats", timeout=8)
                    if resp.status_code == 200:
                        self._store_comfyui_base(base)
                        return base
                except requests.RequestException:
                    pass
            time.sleep(AUTODL_PRO_STATUS_POLL_INTERVAL_SECONDS)
        raise RuntimeError(
            f"ComfyUI 服务就绪等待超时（{AUTODL_PRO_COMFYUI_READY_TIMEOUT_SECONDS}s）: {comfyui_base}"
        )

    def _store_comfyui_base(self, base: str) -> None:
        """就绪探测成功后回写地址缓存（https/http 降级修正同步进缓存）"""
        with self._lock:
            self._comfyui_base_cache = base
            self._comfyui_base_cached_at = time.time()

    def comfyui_base_url(self) -> str:
        """返回缓存的 ComfyUI 公网地址（未开机过/缓存失效时抛错——地址来自 snapshot
        不可计算，调用方应先走 ensure_running）"""
        if not self._comfyui_base_cache:
            raise RuntimeError("AutoDL ComfyUI 公网地址未缓存：请先调用 ensure_running() 开机")
        return self._comfyui_base_cache

    def _touch_activity(self) -> None:
        with self._lock:
            self._last_activity = time.time()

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

    # ==================== 空闲看门狗 ====================

    def _ensure_watchdog(self) -> None:
        """惰性启动看门狗（须持有 self._lock 调用）"""
        if self._watchdog_started:
            return
        self._watchdog_started = True
        thread = threading.Thread(target=self._watchdog_loop, name="autodl-pro-idle-watchdog", daemon=True)
        thread.start()

    def _watchdog_loop(self) -> None:
        while True:
            time.sleep(AUTODL_PRO_IDLE_CHECK_INTERVAL_SECONDS)
            try:
                self._watchdog_tick()
            except Exception as exc:  # 看门狗永不退出：吞异常记日志，下一轮重试
                self._log_watchdog_error(f"空闲看门狗轮询异常: {exc}")

    def _watchdog_tick(self) -> None:
        cfg = self._read_config()
        if not cfg["api_key"] or not cfg["instance_uuid"]:
            return  # 未配置实例时看门狗空转（required_config_keys 已在上层拦截）
        with self._lock:
            if self._active_tasks > 0:
                return
            idle_seconds = time.time() - self._last_activity
        if idle_seconds < cfg["idle_shutdown_minutes"] * 60:
            return

        try:
            status = self.query_instance_status(cfg)
        except (requests.RequestException, RuntimeError) as exc:
            self._log_watchdog_error(f"空闲关机前查询实例状态失败: {exc}")
            return
        if status != _STATUS_RUNNING:
            return  # 已关机/未知：无事可做

        # 余额防护（AutoDL 欠费不停机，务必盯余额）：低于阈值持续告警（节流）；
        # 查询失败防护降级，不影响正常空闲关机
        balance = self._query_balance_yuan(cfg)
        if balance is not None and cfg["min_balance_yuan"] > 0 and balance < cfg["min_balance_yuan"]:
            self._alert_low_balance(balance, cfg["min_balance_yuan"])

        # 兜底防误杀：ComfyUI 队列仍有任务（如进程重启后计数丢失、任务在别处提交）则不关机
        if self._comfyui_queue_busy(self._comfyui_base_cache or ""):
            self._touch_activity()
            return

        try:
            self._api_post(
                cfg["base_url"], cfg["api_key"],
                f"{_PRO_API_PREFIX}/power_off", {"instance_uuid": cfg["instance_uuid"]},
            )
        except (requests.RequestException, RuntimeError) as exc:
            _send_alert(
                "AUTODL_PRO_IDLE_SHUTDOWN_FAILED",
                f"AutoDL Pro 实例空闲自动关机失败（下一轮重试）: uuid={cfg['instance_uuid']}, {exc}",
            )
            return
        with self._lock:
            self._status_cache = "shutdown"
            self._status_cached_at = time.time()
        self._log_watchdog_error(
            f"AutoDL Pro 实例空闲 {cfg['idle_shutdown_minutes']:.0f} 分钟，已自动关机停止 GPU 计费"
            f"（数据保留，连续关机 60 天后平台才释放）: uuid={cfg['instance_uuid']}",
            level="info",
        )

    def _alert_low_balance(self, balance: float, threshold: float) -> None:
        """余额低于阈值的节流告警（看门狗每分钟 tick，避免 Sentry 刷屏）"""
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

    def _comfyui_queue_busy(self, comfyui_base: str) -> bool:
        """ComfyUI /queue 是否存在运行/排队中的工作项（空队列 = {"queue_running":[], "queue_pending":[]}）"""
        if not comfyui_base:
            return True  # 地址未缓存（尚未成功开机过）时保守处理：不关机
        try:
            resp = requests.get(f"{comfyui_base}/queue", timeout=10)
            if resp.status_code != 200:
                return True  # 查不到队列状态时保守处理：不关机
            payload = resp.json()
            return bool(payload.get("queue_running") or payload.get("queue_pending"))
        except (requests.RequestException, ValueError):
            return True  # 网络异常保守处理：不关机

    @staticmethod
    def _log_watchdog_error(message: str, level: str = "error") -> None:
        if level == "info":
            logger.info(message)
        else:
            logger.error(message)


# 模块级单例：驱动与看门狗共享（scheduler 进程内唯一）
autodl_pro_instance_manager = AutodlProInstanceManager()
