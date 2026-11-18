"""
仙宫云自托管 ComfyUI 实例生命周期管理器

固定实例模式：xiangongyun.instance_uuid 指向常驻实例（镜像 fec1c28f-8408-4a4e-bf2a-b943d581a1e6，
内含 ComfyUI 0.43.2 + MiniMax H3 全套模型与节点包），驱动只做开机/关机，不销毁实例：
  1. 任务到达 → ensure_running()：实例关机则 boot，等待 running + ComfyUI 就绪
  2. 空闲看门狗：活跃任务为 0 且 ComfyUI 队列空且超过 idle_shutdown_minutes
     → POST /open/instance/shutdown_release_gpu 释放 GPU 停止计费（磁盘费 ~0.00003 元/GB/h）

线程模型说明：调度器（task/scheduler.py _run_async_task）每次任务新建事件循环，
asyncio.Lock/后台协程会跨循环失效，因此本管理器必须用纯线程同步实现
（threading.RLock + daemon 看门狗线程）；异步驱动经 asyncio.to_thread 调用本管理器。

⚠️ fork 安全（pid 守卫，口径同 utils/download_io_pool.py 与 model/database.py _pool_pid）：
- 本管理器持有一把跨入口共享的 threading.RLock 和一个 daemon 看门狗线程。sync worker
  的 worker_start_method 可回退 fork（默认 spawn），fork 只复制调用线程：
  - 子进程不继承看门狗线程，但继承 RLock——若父进程恰在 ensure_running（持锁可达分钟级）
    时 fork，子进程拿到的是"永远锁死的锁"；
  - 因此所有公开入口在触碰 self._lock 之前先做 pid 漂移检测（事故范式参照
    2026-10-18 zjt_trial task 1186 假超时，见 docs/backend/sync_worker_spawn_cutover.md）：
  - fork 子进程内：task_started/task_finished 为 no-op、ensure_running 直接抛错
    （生命周期只允许主调度进程管理，防子进程与父进程竞态 boot/关机）、
    query_instance_status 绕过共享缓存直查 API、看门狗永不启动。

平台 API（认证：Authorization 头直接放开发者 Token，裸 token 无 Bearer 前缀）：
  - 实例状态：GET  {base_url}/open/instance/{uuid}      （data.status ∈ running/shutdown/...）
  - 开机：    POST {base_url}/open/instance/boot           body {"id": uuid}
  - 关机释放：POST {base_url}/open/instance/shutdown_release_gpu  body {"id": uuid}
ComfyUI 公网地址公式：https://{uuid}-{port}.container.x-gpu.com（端口默认 8188）
"""
import logging
import os
import threading
import time
from typing import Optional

import requests

from config.config_util import get_dynamic_config_value
from config.constant import (
    XGY_BOOT_TIMEOUT_SECONDS,
    XGY_COMFYUI_PORT,
    XGY_COMFYUI_READY_TIMEOUT_SECONDS,
    XGY_IDLE_CHECK_INTERVAL_SECONDS,
    XGY_IDLE_SHUTDOWN_MINUTES_DEFAULT,
    XGY_INSTANCE_STATUS_CACHE_SECONDS,
    XGY_STATUS_POLL_INTERVAL_SECONDS,
)
from utils.sentry_util import AlertLevel, SentryUtil

logger = logging.getLogger(__name__)

XGY_API_BASE_DEFAULT = "https://api.xiangongyun.com"

# 平台实例状态归一
_STATUS_RUNNING = "running"


def _send_alert(alert_type: str, message: str, context: Optional[dict] = None) -> None:
    SentryUtil.send_alert(alert_type=alert_type, message=message, level=AlertLevel.ERROR, context=context)


class XiangongyunInstanceManager:
    """仙宫云固定实例生命周期管理器（线程安全单例，见模块 docstring）"""

    def __init__(self):
        self._owner_pid = os.getpid()
        self._lock = threading.RLock()
        # 活跃任务计数：驱动 submit_task 成功前 +1，check_status 终态 -1
        self._active_tasks = 0
        # 空闲计时基准：进程启动即起算（服务重启后接管 running 实例，无任务时到期自动关停）
        self._last_activity = time.time()
        self._status_cache: Optional[str] = None
        self._status_cached_at = 0.0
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
            "api_key": get_dynamic_config_value("xiangongyun", "api_key", default=""),
            "base_url": (get_dynamic_config_value("xiangongyun", "base_url", default=XGY_API_BASE_DEFAULT)
                         or XGY_API_BASE_DEFAULT).rstrip("/"),
            "instance_uuid": (get_dynamic_config_value("xiangongyun", "instance_uuid", default="") or "").strip(),
            "idle_shutdown_minutes": self._read_idle_minutes(),
        }

    @staticmethod
    def _read_idle_minutes() -> float:
        raw = get_dynamic_config_value(
            "xiangongyun", "idle_shutdown_minutes", default=XGY_IDLE_SHUTDOWN_MINUTES_DEFAULT
        )
        try:
            minutes = float(raw)
        except (TypeError, ValueError):
            minutes = float(XGY_IDLE_SHUTDOWN_MINUTES_DEFAULT)
        return max(1.0, minutes)

    def comfyui_base_url(self, instance_uuid: str = "") -> str:
        """ComfyUI 容器公网地址公式：https://{uuid}-{port}.container.x-gpu.com"""
        uuid = (instance_uuid or self._read_config()["instance_uuid"]).strip()
        if not uuid:
            raise RuntimeError("仙宫云实例 UUID 未配置（xiangongyun.instance_uuid）")
        return f"https://{uuid}-{XGY_COMFYUI_PORT}.container.x-gpu.com"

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
    def _api_get(base_url: str, api_key: str, path: str, timeout: float = 15.0) -> dict:
        resp = requests.get(
            f"{base_url}{path}",
            headers={"Authorization": api_key},
            timeout=timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, dict) or not payload.get("success"):
            raise RuntimeError(f"仙宫云 API 响应异常: {str(payload)[:200]}")
        return payload.get("data") or {}

    @staticmethod
    def _api_post(base_url: str, api_key: str, path: str, body: dict, timeout: float = 30.0) -> dict:
        resp = requests.post(
            f"{base_url}{path}",
            headers={"Authorization": api_key, "Content-Type": "application/json"},
            json=body,
            timeout=timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, dict) or not payload.get("success"):
            raise RuntimeError(f"仙宫云 API 调用失败: {path} {str(payload)[:200]}")
        return payload.get("data") or {}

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
                        and time.time() - self._status_cached_at < XGY_INSTANCE_STATUS_CACHE_SECONDS
                        and self._status_cache is not None):
                    return self._status_cache
        data = self._api_get(cfg["base_url"], cfg["api_key"], f"/open/instance/{cfg['instance_uuid']}")
        status = str(data.get("status") or "").lower() or None
        if not forked:
            with self._lock:
                self._status_cache = status
                self._status_cached_at = time.time()
        return status

    # ==================== 开机保障 ====================

    def ensure_running(self) -> str:
        """
        确保实例 running 且 ComfyUI 就绪，返回 ComfyUI 公网地址。

        - 冷启动串行等待（boot ~90s + ComfyUI 就绪 ~30s），调用方应经
          asyncio.to_thread 包裹避免阻塞事件循环
        - 并发任务在 RLock 上串行化：首个任务完成开机后，后续任务命中
          状态缓存立即返回
        - 平台 API 短暂不可达时，若缓存仍为 running 则放行（宽限语义，
          避免平台抖动打断已运行任务的提交）

        Raises:
            RuntimeError: 配置缺失，或当前处于 fork 子进程（生命周期只允许
                主调度进程管理——子进程 boot/关机会与父进程竞态）
        """
        if self._in_forked_child():
            raise RuntimeError(
                "仙宫云实例生命周期只在主调度进程管理（fork 子进程禁止 boot/关机，"
                "防止与父进程竞态；驱动不应在子进程内提交任务）"
            )
        cfg = self._read_config()
        if not cfg["api_key"] or not cfg["instance_uuid"]:
            raise RuntimeError(
                "仙宫云驱动未配置：需要 xiangongyun.api_key 与 xiangongyun.instance_uuid"
                "（管理后台系统配置搜索 xiangongyun. 填写）"
            )

        with self._lock:
            self._ensure_watchdog()
            cached = None
            if (self._status_cached_at
                    and time.time() - self._status_cached_at < XGY_INSTANCE_STATUS_CACHE_SECONDS
                    and self._status_cache is not None):
                cached = self._status_cache
            if cached == _STATUS_RUNNING:
                return self.comfyui_base_url(cfg["instance_uuid"])

            status = None
            try:
                status = self.query_instance_status(cfg)
            except (requests.RequestException, RuntimeError) as exc:
                # 平台 API 抖动：缓存若为 running 则放行，否则向上抛系统错
                if self._status_cache == _STATUS_RUNNING:
                    self._touch_activity()
                    return self.comfyui_base_url(cfg["instance_uuid"])
                raise RuntimeError(f"查询仙宫云实例状态失败: {exc}") from exc

            if status != _STATUS_RUNNING:
                self._boot_instance(cfg)

            comfyui_base = self.comfyui_base_url(cfg["instance_uuid"])
            self._wait_comfyui_ready(comfyui_base)
            with self._lock:
                self._status_cache = _STATUS_RUNNING
                self._status_cached_at = time.time()
                self._last_activity = time.time()
            return comfyui_base

    def _boot_instance(self, cfg: dict) -> None:
        """开机并轮询至 running（调用方持有/不持有锁均可，内部自带锁语义）"""
        uuid = cfg["instance_uuid"]
        deadline = time.time() + XGY_BOOT_TIMEOUT_SECONDS
        try:
            self._api_post(cfg["base_url"], cfg["api_key"], "/open/instance/boot", {"id": uuid})
        except requests.HTTPError as exc:
            # 幂等：已处于开机中/运行中时平台可能拒绝重复开机，视作继续轮询
            body = getattr(getattr(exc, "response", None), "text", "") or ""
            if "running" not in body.lower():
                raise RuntimeError(f"仙宫云开机请求失败: {exc}; {body[:200]}") from exc
        while time.time() < deadline:
            time.sleep(XGY_STATUS_POLL_INTERVAL_SECONDS)
            try:
                data = self._api_get(cfg["base_url"], cfg["api_key"], f"/open/instance/{uuid}")
            except (requests.RequestException, RuntimeError):
                continue  # 轮询期平台抖动容忍，等下一轮
            status = str(data.get("status") or "").lower()
            if status == _STATUS_RUNNING:
                with self._lock:
                    self._status_cache = status
                    self._status_cached_at = time.time()
                return
            if status in ("shutdown", "shutdown_backing_up", "booting"):
                continue
            # 未知状态（如已销毁）：继续等至超时由外层报错
        raise RuntimeError(f"仙宫云实例开机超时（{XGY_BOOT_TIMEOUT_SECONDS}s）：uuid={uuid}")

    def _wait_comfyui_ready(self, comfyui_base: str) -> None:
        """轮询 ComfyUI /system_stats 直至服务可访问（开机后容器服务自启）"""
        deadline = time.time() + XGY_COMFYUI_READY_TIMEOUT_SECONDS
        while time.time() < deadline:
            try:
                resp = requests.get(f"{comfyui_base}/system_stats", timeout=8)
                if resp.status_code == 200:
                    return
            except requests.RequestException:
                pass
            time.sleep(XGY_STATUS_POLL_INTERVAL_SECONDS)
        raise RuntimeError(f"ComfyUI 服务就绪等待超时（{XGY_COMFYUI_READY_TIMEOUT_SECONDS}s）: {comfyui_base}")

    def _touch_activity(self) -> None:
        with self._lock:
            self._last_activity = time.time()

    # ==================== 空闲看门狗 ====================

    def _ensure_watchdog(self) -> None:
        """惰性启动看门狗（须持有 self._lock 调用）"""
        if self._watchdog_started:
            return
        self._watchdog_started = True
        thread = threading.Thread(target=self._watchdog_loop, name="xgy-idle-watchdog", daemon=True)
        thread.start()

    def _watchdog_loop(self) -> None:
        while True:
            time.sleep(XGY_IDLE_CHECK_INTERVAL_SECONDS)
            try:
                self._watchdog_tick()
            except Exception as exc:  # 看门狗永不退出：吞异常记日志，下一轮重试
                self._log_watchdog_error(f"空闲看门狗轮询异常: {exc}")

    def _watchdog_tick(self) -> None:
        cfg = self._read_config()
        if not cfg["api_key"] or not cfg["instance_uuid"]:
            return  # 未配置实例时看门狗空转（required_config_keys 已在 admin 层拦截）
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
            return  # 已关机/关机中/未知：无事可做

        # 兜底防误杀：ComfyUI 队列仍有任务（如进程重启后计数丢失、任务在别处提交）则不关机
        if self._comfyui_queue_busy(self.comfyui_base_url(cfg["instance_uuid"])):
            self._touch_activity()
            return

        try:
            self._api_post(
                cfg["base_url"], cfg["api_key"],
                "/open/instance/shutdown_release_gpu", {"id": cfg["instance_uuid"]},
            )
        except (requests.RequestException, RuntimeError) as exc:
            _send_alert(
                "XIANGONGYUN_IDLE_SHUTDOWN_FAILED",
                f"仙宫云实例空闲自动关机失败（下一轮重试）: uuid={cfg['instance_uuid']}, {exc}",
            )
            return
        with self._lock:
            self._status_cache = "shutdown"
            self._status_cached_at = time.time()
        self._log_watchdog_error(
            f"仙宫云实例空闲 {cfg['idle_shutdown_minutes']:.0f} 分钟，已自动关机释放 GPU 停止计费"
            f": uuid={cfg['instance_uuid']}",
            level="info",
        )

    def _comfyui_queue_busy(self, comfyui_base: str) -> bool:
        """ComfyUI /queue 是否存在运行/排队中的工作项（空队列 = {"queue_running":[], "queue_pending":[]}）"""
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
xiangongyun_instance_manager = XiangongyunInstanceManager()
