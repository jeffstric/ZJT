"""平台无关的自托管 ComfyUI 实例池。

通用层负责成员解析、原子分配、熔断/拥堵、任务绑定与独立空闲关机；
平台子类只实现状态查询、开关机请求和 ComfyUI 地址解析。调度器会反复创建
事件循环，因此运行态同步统一使用 threading，而不是 asyncio.Lock。
"""
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

import requests

from config.config_util import get_dynamic_config_value
from services.comfyui_instance_pool_db import comfyui_instance_pool_db_lock
from config.constant import (
    COMFYUI_INSTANCE_BUSY_COOLDOWN_SECONDS,
    COMFYUI_INSTANCE_CIRCUIT_COOLDOWN_SECONDS,
    COMFYUI_INSTANCE_CIRCUIT_FAIL_THRESHOLD,
    COMFYUI_INSTANCE_CIRCUIT_MAX_COOLDOWN_SECONDS,
    COMFYUI_INSTANCE_POOL_MAX,
    COMFYUI_INSTANCE_UNREACHABLE_SHUTDOWN_TICKS,
    COMFYUI_POOL_STRATEGY_LEAST_BUSY,
    COMFYUI_POOL_STRATEGY_ROUND_ROBIN,
)

logger = logging.getLogger(__name__)

_STATUS_RUNNING = "running"
_STATUS_SHUTDOWN = "shutdown"


class InstancePoolUnavailableError(RuntimeError):
    """当前没有可分配的健康的 ComfyUI 实例。"""


class InstancePoolBusyError(InstancePoolUnavailableError):
    """池内实例均在忙碌/冷却中；调用方应延迟重试且不计任务失败次数。"""


class InstancePoolDeadError(InstancePoolUnavailableError):
    """池内实例在平台侧已永久失效（实例被释放/销毁）。

    与 :class:`InstancePoolBusyError` 的关键差别是**不可重试**：实例已不存在，
    重试永远不会成功，调用方应把任务落终态失败（并退款），而不是无限回队。
    """


@dataclass(frozen=True)
class InstanceMember:
    provider: str
    instance_id: str
    slot: int
    note: str = ""
    # 管理员禁用：实例仍留在池里保留配置，但不再被分配新任务。
    disabled: bool = False


@dataclass
class InstanceState:
    instance_id: str
    lifecycle_lock: Any = field(default_factory=threading.RLock)
    active_tasks: int = 0
    last_activity: float = field(default_factory=time.time)
    last_used_at: float = 0.0
    status_cache: Optional[str] = None
    status_cached_at: float = 0.0
    comfyui_base: Optional[str] = None
    fail_count: int = 0
    circuit_open_until: float = 0.0
    cooldown_seconds: int = 0
    half_open_in_flight: bool = False
    busy_until: float = 0.0
    queue_depth: int = 0
    # 看门狗连续「/queue 探不通」次数（区分服务死亡与队列繁忙；见 _watchdog_member）
    queue_unreachable_checks: int = 0
    shutdown_in_progress: bool = False
    # 平台侧实例已不存在（被释放/销毁）：重试无意义，跳过分配并快速判死。
    permanently_dead: bool = False
    dead_reason: str = ""


class BaseComfyUIInstanceManager:
    """自托管 ComfyUI 实例池基类；子类通过类属性提供平台超时与配置前缀。"""

    config_prefix = ""
    provider_name = ""
    api_base_default = ""
    pool_max = COMFYUI_INSTANCE_POOL_MAX
    boot_timeout_seconds = 180.0
    comfyui_ready_timeout_seconds = 120.0
    status_cache_seconds = 30.0
    idle_check_interval_seconds = 60.0
    idle_shutdown_minutes_default = 10.0
    status_poll_interval_seconds = 5.0
    watchdog_thread_name = "comfyui-instance-pool-watchdog"

    def __init__(self):
        self._owner_pid = os.getpid()
        self._lock = threading.RLock()
        self._states: Dict[str, InstanceState] = {}
        self._task_bindings: Dict[str, str] = {}
        # 只有实际持有计数的预留才入此表；恢复绑定与释放必须按 task_key 对账。
        self._task_reservations: Dict[str, str] = {}
        self._released_reservations = set()
        self._round_robin_cursor = 0
        self._watchdog_started = False

    # ==================== 平台 adapter 契约 ====================

    def _query_instance_status(self, member: InstanceMember, cfg: dict) -> Optional[str]:
        raise NotImplementedError

    def _request_boot(self, member: InstanceMember, cfg: dict) -> None:
        raise NotImplementedError

    def _request_shutdown(self, member: InstanceMember, cfg: dict) -> None:
        raise NotImplementedError

    def _resolve_comfyui_base(self, member: InstanceMember, cfg: dict) -> str:
        raise NotImplementedError

    def _before_boot(self, member: InstanceMember, cfg: dict) -> None:
        """平台可选开机前置检查（例如余额闸门）。"""

    def _on_watchdog(self, member: InstanceMember, cfg: dict) -> None:
        """平台可选看门狗扩展；不得改变通用空闲关机判定。"""

    def _ensure_service_started(self, member: InstanceMember, cfg: dict,
                                comfyui_base: str) -> bool:
        """平台可选：地址已知但 ComfyUI 可能没起时的兜底拉起，返回当前是否已就绪。

        触发场景：平台状态 ``running``（控制台手动开机/平台重启/进程 OOM）但实例内
        没有任何东西把 ComfyUI 拉起来——通用层见 running 就不再下发开机命令，若无
        本 hook 会一直等到就绪超时，且因状态永远 running 而**永不自愈**。
        实现方必须自带冷却闸门（就绪轮询每 status_poll_interval 走一轮，不得反复拉起）。
        优云智算已在 ``_resolve_comfyui_base`` 内实现同等兜底（含端口放行三态判定），
        故未接入本 hook。
        """
        return False

    def _on_comfyui_unreachable(self, member: InstanceMember, cfg: dict,
                                comfyui_base: str, consecutive_checks: int) -> None:
        """平台可选：看门狗判定服务死亡（连续 N 次探不通）时的告警扩展。"""

    def _on_shutdown_error(self, member: InstanceMember, exc: Exception) -> None:
        """平台可选关机失败告警。"""

    def _is_permanent_failure(self, exc: Exception) -> bool:
        """平台可选判定：异常是否代表「实例在平台侧已永久不存在」。

        实例被释放/销毁属于**不可重试**故障：重试永远不会成功，必须让任务尽快
        落终态失败（并退款），否则会被熔断指数退避拖成数小时的假活跃任务，
        连带把管理端「改槽位」锁死。子类按各自平台的错误码覆写。
        """

        return False

    def _mark_dead(self, instance_id: str, reason: str) -> None:
        """标记实例永久失效；后续分配直接跳过，不再做指数退避探测。"""
        final_reason = reason or "实例在平台侧已不存在"
        with self._lock:
            state = self._state(instance_id)
            state.permanently_dead = True
            state.dead_reason = final_reason
            state.half_open_in_flight = False
            state.circuit_open_until = 0.0
            state.busy_until = 0.0
        logger.warning(
            "ComfyUI 实例已永久失效（平台侧不存在），后续不再分配: provider=%s, id=%s, reason=%s",
            self.provider_name, instance_id, final_reason,
        )

    # ==================== 配置与成员 ====================

    def _in_forked_child(self) -> bool:
        """必须在触碰任何继承锁之前调用。"""
        return os.getpid() != self._owner_pid

    def _read_idle_minutes(self) -> float:
        raw = get_dynamic_config_value(
            self.config_prefix, "idle_shutdown_minutes", default=self.idle_shutdown_minutes_default
        )
        try:
            minutes = float(raw)
        except (TypeError, ValueError):
            minutes = float(self.idle_shutdown_minutes_default)
        return max(1.0, minutes)

    def _read_idle_shutdown_enabled(self) -> bool:
        """空闲自动关机总开关（``{prefix}.idle_shutdown_enabled``）。

        默认启用；``0/false/off/no`` 关闭。关闭后看门狗不再做关机判定
        （也不探测 /queue），但平台扩展 hook（如余额告警）照常执行。
        ⚠️ 关闭即放弃「无任务时自动停费」保护，实例会持续计费。
        """
        raw = get_dynamic_config_value(
            self.config_prefix, "idle_shutdown_enabled", default=True
        )
        if isinstance(raw, bool):
            return raw
        return str(raw or "").strip().lower() not in {"0", "false", "off", "no"}

    def _read_config(self) -> dict:
        prefix = self.config_prefix
        base_url = get_dynamic_config_value(prefix, "base_url", default=self.api_base_default)
        primary = (get_dynamic_config_value(prefix, "instance_uuid", default="") or "").strip()
        strategy = str(get_dynamic_config_value(
            prefix, "pool", "strategy", default=COMFYUI_POOL_STRATEGY_LEAST_BUSY
        ) or COMFYUI_POOL_STRATEGY_LEAST_BUSY).strip().lower()
        if strategy not in (COMFYUI_POOL_STRATEGY_LEAST_BUSY, COMFYUI_POOL_STRATEGY_ROUND_ROBIN):
            logger.warning("未知 ComfyUI 实例池策略 %s，回退 least_busy", strategy)
            strategy = COMFYUI_POOL_STRATEGY_LEAST_BUSY

        instances = []
        if primary:
            instances.append(InstanceMember(
                self.provider_name, primary, 0, "", self._read_disabled(prefix, 0),
            ))
        for slot in range(1, self.pool_max):
            instance_id = (get_dynamic_config_value(
                prefix, "pool", str(slot), "instance_uuid", default=""
            ) or "").strip()
            if not instance_id:
                continue
            note = str(get_dynamic_config_value(
                prefix, "pool", str(slot), "note", default=""
            ) or "").strip()
            instances.append(InstanceMember(
                self.provider_name, instance_id, slot, note, self._read_disabled(prefix, slot),
            ))
        return {
            "api_key": get_dynamic_config_value(prefix, "api_key", default=""),
            "base_url": (base_url or self.api_base_default).rstrip("/"),
            "instance_uuid": primary,
            "instances": instances,
            "pool_strategy": strategy,
            "idle_shutdown_minutes": self._read_idle_minutes(),
            "idle_shutdown_enabled": self._read_idle_shutdown_enabled(),
        }

    def _read_disabled(self, prefix: str, slot: int) -> bool:
        """读取槽位禁用标记；槽位 0 走 {prefix}.disabled，扩展槽位走 pool.{slot}.disabled。"""
        if slot == 0:
            raw = get_dynamic_config_value(prefix, "disabled", default="")
        else:
            raw = get_dynamic_config_value(prefix, "pool", str(slot), "disabled", default="")
        return str(raw or "").strip().lower() in ("1", "true", "yes", "on")

    @staticmethod
    def _configured_members(cfg: dict) -> list[InstanceMember]:
        """兼容旧测试/调用方只提供 instance_uuid 的配置字典，并按 ID 去重。"""
        raw_members = cfg.get("instances")
        if raw_members is None:
            primary = str(cfg.get("instance_uuid") or "").strip()
            raw_members = [InstanceMember("", primary, 0)] if primary else []
        members = []
        seen = set()
        for member in raw_members:
            instance_id = str(member.instance_id or "").strip()
            if not instance_id or instance_id in seen:
                continue
            seen.add(instance_id)
            members.append(member)
        return members

    def pool_members(self) -> list[InstanceMember]:
        return self._configured_members(self._read_config())

    def get_pool_snapshot(self) -> dict:
        """供管理端点/测试读取同一快照；members 去重，slots 保留原始配置槽。"""
        cfg = self._read_config()
        raw_slots = cfg.get("instances")
        if raw_slots is None:
            primary = str(cfg.get("instance_uuid") or "").strip()
            raw_slots = [InstanceMember(self.provider_name, primary, 0)] if primary else []
        return {
            "members": self._configured_members(cfg),
            "slots": raw_slots,
            "base_url": cfg.get("base_url") or self.api_base_default,
            "api_key": cfg.get("api_key") or "",
            "strategy": cfg.get("pool_strategy") or COMFYUI_POOL_STRATEGY_LEAST_BUSY,
            "idle_shutdown_enabled": bool(cfg.get("idle_shutdown_enabled", True)),
            "idle_shutdown_minutes": cfg.get("idle_shutdown_minutes"),
        }

    def find_instance_slots(self, instance_id: str) -> list[InstanceMember]:
        """返回所有原始槽位（含重复配置），供销毁时完整摘池。"""
        target = str(instance_id or "").strip()
        return [m for m in self.get_pool_snapshot()["slots"] if m.instance_id == target]

    def configured_instance_count(self) -> int:
        return len(self.pool_members())

    def is_configured(self) -> bool:
        cfg = self._read_config()
        return bool(cfg.get("api_key")) and bool(self._configured_members(cfg))

    def _member_for_id(self, cfg: dict, instance_id: str = "") -> InstanceMember:
        members = self._configured_members(cfg)
        target = str(instance_id or "").strip()
        if not target and members:
            return members[0]
        for member in members:
            if member.instance_id == target:
                return member
        raise RuntimeError(f"ComfyUI 实例未配置或已摘池: provider={self.provider_name}, id={target}")

    def _state(self, instance_id: str) -> InstanceState:
        state = self._states.get(instance_id)
        if state is None:
            state = InstanceState(instance_id)
            self._states[instance_id] = state
        return state

    def _sync_states(self, cfg: dict) -> list[InstanceMember]:
        members = self._configured_members(cfg)
        with self._lock:
            for member in members:
                self._state(member.instance_id)
        return members

    # ==================== 绑定与计数 ====================

    @staticmethod
    def _binding_key(task_key: Any) -> str:
        if task_key is None or str(task_key) == "":
            raise ValueError("task_key 不能为空")
        return str(task_key)

    def bind_task(self, task_key: Any, instance_id: str) -> None:
        """恢复任务绑定；不增加活跃计数，避免每轮轮询重复 +1。"""
        if self._in_forked_child():
            return
        key = self._binding_key(task_key)
        target = str(instance_id or "").strip()
        if not target:
            return
        with self._lock:
            self._state(target)
            self._task_bindings[key] = target

    def restore_task_binding(self, task_key: Any, instance_id: str) -> None:
        """重启后恢复一个计数预留；同一任务多轮轮询只恢复一次。"""
        if self._in_forked_child():
            return
        key = self._binding_key(task_key)
        target = str(instance_id or "").strip()
        if not target:
            return
        with self._lock:
            state = self._state(target)
            self._task_bindings[key] = target
            if key in self._task_reservations or key in self._released_reservations:
                return
            self._task_reservations[key] = target
            state.active_tasks += 1
            state.last_activity = time.time()

    def task_binding(self, task_key: Any) -> Optional[str]:
        if self._in_forked_child():
            return None
        key = self._binding_key(task_key)
        with self._lock:
            return self._task_bindings.get(key)

    def acquire_instance(
        self,
        task_key: Any,
        exclude: Iterable[str] = (),
        on_reserved: Optional[Callable[[str], None]] = None,
    ) -> Tuple[str, str]:
        """原子预留一个实例并确保就绪；on_reserved 在跨进程锁内同步落库。"""
        if self._in_forked_child():
            raise RuntimeError("ComfyUI 实例生命周期只允许主调度进程管理")
        key = self._binding_key(task_key)
        excluded = {str(item) for item in exclude}
        cfg = self._read_config()
        members = self._sync_states(cfg)
        if not cfg.get("api_key") or not members:
            raise InstancePoolUnavailableError(
                f"{self.provider_name} 驱动未配置：需要 API Token 与至少一个实例"
            )
        with self._lock:
            self._ensure_watchdog()
            bound = self._task_bindings.get(key)
        if bound and bound not in excluded:
            member = self._member_for_id(cfg, bound)
            return bound, self.ensure_instance_running(member.instance_id, cfg=cfg)

        busy_excluded = set(excluded)
        while True:
            try:
                member, cfg, multi_instance = self._reserve_and_notify(
                    key, busy_excluded, on_reserved
                )
            except Exception as exc:
                if getattr(exc, "status_code", None) == 503:
                    raise InstancePoolBusyError("实例池配置锁等待超时") from exc
                raise
            try:
                comfyui_base = self.ensure_instance_running(member.instance_id, cfg=cfg)
                if multi_instance:
                    queue_depth = self._comfyui_queue_depth(comfyui_base)
                    if queue_depth is None or queue_depth > 0:
                        self.report_instance_busy(member.instance_id)
                        self.release_instance(key, member.instance_id)
                        busy_excluded.add(member.instance_id)
                        continue
                # 就绪不等于提交成功：fail_count/半开状态仅在驱动确认 prompt_id 后复位。
                return member.instance_id, comfyui_base
            except (requests.RequestException, RuntimeError) as exc:
                self.report_instance_failure(member.instance_id, str(exc))
                self.release_instance(key, member.instance_id)
                exc.instance_id = member.instance_id
                raise
            except Exception:
                self.release_instance(key, member.instance_id)
                raise

    def _reserve_and_notify(self, task_key: str, excluded: set[str], on_reserved):
        """DB 命名锁覆盖选择+绑定落库，Admin 无法在此窗口误判实例空闲。"""
        with comfyui_instance_pool_db_lock(self.provider_name):
            cfg = self._read_config()
            members = self._sync_states(cfg)
            if not cfg.get("api_key") or not members:
                raise InstancePoolUnavailableError(
                    f"{self.provider_name} 驱动未配置：需要 API Token 与至少一个实例"
                )
            member = self._reserve_candidate(task_key, cfg, excluded, len(members) > 1)
            try:
                if on_reserved is not None:
                    on_reserved(member.instance_id)
            except Exception:
                self.release_instance(task_key, member.instance_id)
                raise
            return member, cfg, len(members) > 1

    def _reserve_candidate(
        self, task_key: str, cfg: dict, excluded: set[str], multi_instance: bool
    ) -> InstanceMember:
        now = time.time()
        members = self._configured_members(cfg)
        with self._lock:
            candidates = []
            half_open_candidates = []
            live_count = 0
            disabled_count = 0
            for member in members:
                instance_id = member.instance_id
                if instance_id in excluded:
                    # 本次排除只是不用它，不代表实例已失效。
                    live_count += 1
                    continue
                state = self._state(instance_id)
                if state.permanently_dead:
                    continue
                live_count += 1
                if member.disabled:
                    # 管理员禁用：保留在池里但不再派活。
                    disabled_count += 1
                    continue
                if state.shutdown_in_progress or state.half_open_in_flight:
                    continue
                if multi_instance and (state.active_tasks >= 1 or state.busy_until > now):
                    continue
                if state.circuit_open_until > now:
                    continue
                if state.circuit_open_until and state.circuit_open_until <= now:
                    half_open_candidates.append(member)
                else:
                    candidates.append(member)
            if not candidates:
                candidates = half_open_candidates
            if not candidates:
                # 池内实例全部永久失效：不可重试，调用方应落终态失败（并退款）。
                if live_count == 0:
                    raise InstancePoolDeadError(
                        f"{self.provider_name} 池内实例在平台侧均已不存在，请管理员重新配置实例池"
                    )
                # 全部实例被管理员禁用：等管理员恢复即可，按可重试处理（退避后重试）。
                if disabled_count == live_count:
                    raise InstancePoolUnavailableError(
                        f"{self.provider_name} 实例池内全部实例已被管理员禁用，暂无可用实例"
                    )
                raise InstancePoolBusyError(
                    f"{self.provider_name} 当前无可用 ComfyUI 实例（忙碌或熔断中）"
                )

            strategy = cfg.get("pool_strategy", COMFYUI_POOL_STRATEGY_LEAST_BUSY)
            if strategy == COMFYUI_POOL_STRATEGY_ROUND_ROBIN:
                candidates.sort(key=lambda item: item.slot)
                start = self._round_robin_cursor % len(candidates)
                candidates = candidates[start:] + candidates[:start]
            else:
                candidates.sort(key=lambda item: (
                    self._state(item.instance_id).active_tasks,
                    0 if self._state(item.instance_id).status_cache == _STATUS_RUNNING else 1,
                    self._state(item.instance_id).queue_depth,
                    self._state(item.instance_id).fail_count,
                    self._state(item.instance_id).last_used_at,
                    item.slot,
                ))
            member = candidates[0]
            state = self._state(member.instance_id)
            state.active_tasks += 1
            state.last_activity = now
            state.last_used_at = now
            if state.circuit_open_until and state.circuit_open_until <= now:
                state.half_open_in_flight = True
            self._task_bindings[task_key] = member.instance_id
            self._task_reservations[task_key] = member.instance_id
            self._released_reservations.discard(task_key)
            self._round_robin_cursor += 1
            return member

    def release_instance(self, task_key: Any, instance_id: Optional[str] = None) -> None:
        """只回收 task_key 自己持有的计数；重复终态/跨实例释放均为 no-op。"""
        if self._in_forked_child():
            return
        key = self._binding_key(task_key)
        with self._lock:
            bound = self._task_bindings.get(key)
            if bound is None or (instance_id and bound != instance_id):
                return
            self._task_bindings.pop(key, None)
            reserved = self._task_reservations.pop(key, None)
            if reserved:
                self._released_reservations.add(key)
            state = self._states.get(reserved or bound)
            if state is not None:
                if reserved:
                    state.active_tasks = max(0, state.active_tasks - 1)
                state.half_open_in_flight = False
                state.last_activity = time.time()

    def task_started(self, instance_id: str = "") -> None:
        """旧单实例计数入口；新驱动必须使用 acquire/release。"""
        if self._in_forked_child():
            return
        cfg = self._read_config()
        member = self._member_for_id(cfg, instance_id)
        with self._lock:
            state = self._state(member.instance_id)
            state.active_tasks += 1
            state.last_activity = time.time()
            self._ensure_watchdog()

    def task_finished(self, instance_id: str = "") -> None:
        if self._in_forked_child():
            return
        cfg = self._read_config()
        member = self._member_for_id(cfg, instance_id)
        with self._lock:
            state = self._state(member.instance_id)
            state.active_tasks = max(0, state.active_tasks - 1)
            state.last_activity = time.time()

    @property
    def active_tasks(self) -> int:
        if self._in_forked_child():
            return 0
        with self._lock:
            return sum(state.active_tasks for state in self._states.values())

    def instance_active_tasks(self, instance_id: str) -> int:
        if self._in_forked_child():
            return 0
        with self._lock:
            state = self._states.get(str(instance_id))
            return state.active_tasks if state else 0

    def suspend_instance(self, instance_id: str) -> None:
        """管理端销毁前阻止本进程新分配；其他进程由 DB 活跃绑定保护。"""
        if self._in_forked_child():
            return
        with self._lock:
            state = self._state(instance_id)
            if state.active_tasks > 0 or state.shutdown_in_progress:
                raise RuntimeError(f"实例仍有活跃任务或正在变更: {instance_id}")
            state.shutdown_in_progress = True

    def resume_instance(self, instance_id: str) -> None:
        if self._in_forked_child():
            return
        with self._lock:
            state = self._states.get(instance_id)
            if state:
                state.shutdown_in_progress = False

    # ==================== 熔断与拥堵 ====================

    def report_instance_success(self, instance_id: str) -> None:
        if self._in_forked_child():
            return
        with self._lock:
            state = self._state(instance_id)
            state.fail_count = 0
            state.circuit_open_until = 0.0
            state.cooldown_seconds = 0
            state.half_open_in_flight = False
            state.busy_until = 0.0
            state.last_activity = time.time()

    def report_instance_failure(self, instance_id: str, reason: str = "") -> None:
        if self._in_forked_child():
            return
        now = time.time()
        with self._lock:
            state = self._state(instance_id)
            if state.permanently_dead:
                # 永久失效实例不做指数退避探测：重试永远不会成功。
                return
            was_half_open = state.half_open_in_flight or (
                0 < state.circuit_open_until <= now
            )
            state.fail_count += 1
            state.half_open_in_flight = False
            should_open = was_half_open or state.fail_count >= COMFYUI_INSTANCE_CIRCUIT_FAIL_THRESHOLD
            if should_open:
                if was_half_open:
                    previous = state.cooldown_seconds or COMFYUI_INSTANCE_CIRCUIT_COOLDOWN_SECONDS
                    cooldown = min(previous * 2, COMFYUI_INSTANCE_CIRCUIT_MAX_COOLDOWN_SECONDS)
                else:
                    cooldown = COMFYUI_INSTANCE_CIRCUIT_COOLDOWN_SECONDS
                state.cooldown_seconds = cooldown
                state.circuit_open_until = now + cooldown
                logger.warning(
                    "ComfyUI 实例熔断: provider=%s, id=%s, cooldown=%ss, reason=%s",
                    self.provider_name, instance_id, cooldown, reason,
                )

    def report_instance_busy(self, instance_id: str) -> None:
        if self._in_forked_child():
            return
        with self._lock:
            state = self._state(instance_id)
            state.busy_until = time.time() + COMFYUI_INSTANCE_BUSY_COOLDOWN_SECONDS
            # 半开实例忙并不代表恢复失败，冷却后要允许重新探测。
            state.half_open_in_flight = False

    def get_instance_runtime(self, instance_id: str) -> dict:
        """管理界面聚合视图；fork 子进程只返回安全空态，不碰继承锁。"""
        now = time.time()
        if self._in_forked_child():
            return {
                "active_tasks": 0,
                "fail_count": 0,
                "circuit_open_until": 0.0,
                "busy_until": 0.0,
                "half_open_in_flight": False,
                "status_cache": None,
                "comfyui_base": None,
                "comfyui_ready": False,
                "queue_unreachable_checks": 0,
                "last_activity": now,
                "shutdown_in_progress": False,
                "permanently_dead": False,
                "dead_reason": "",
            }
        with self._lock:
            state = self._states.get(str(instance_id))
            if state is None:
                return {
                    "active_tasks": 0,
                    "fail_count": 0,
                    "circuit_open_until": 0.0,
                    "busy_until": 0.0,
                    "half_open_in_flight": False,
                    "status_cache": None,
                    "comfyui_base": None,
                    "comfyui_ready": False,
                    "queue_unreachable_checks": 0,
                    "last_activity": now,
                    "shutdown_in_progress": False,
                    "permanently_dead": False,
                    "dead_reason": "",
                }
            return {
                "active_tasks": state.active_tasks,
                "fail_count": state.fail_count,
                "circuit_open_until": state.circuit_open_until,
                "busy_until": state.busy_until,
                "half_open_in_flight": state.half_open_in_flight,
                "status_cache": state.status_cache,
                "comfyui_base": state.comfyui_base,
                # 就绪判据 = 曾经探活成功并缓存过地址（平台 running 不代表服务在跑）
                "comfyui_ready": bool(state.comfyui_base),
                "queue_unreachable_checks": state.queue_unreachable_checks,
                "last_activity": state.last_activity,
                "shutdown_in_progress": state.shutdown_in_progress,
                "permanently_dead": state.permanently_dead,
                "dead_reason": state.dead_reason,
            }

    def reset_instance_circuit(self, instance_id: str) -> None:
        """手动恢复实例分配资格；平台状态缓存保留，避免误触发重新开机。"""
        if self._in_forked_child():
            return
        with self._lock:
            state = self._state(instance_id)
            state.fail_count = 0
            state.circuit_open_until = 0.0
            state.cooldown_seconds = 0
            state.half_open_in_flight = False
            state.busy_until = 0.0

    # ==================== 生命周期 ====================

    def query_instance_status(self, instance_id: str = "", cfg: Optional[dict] = None) -> Optional[str]:
        # 兼容旧平台入口 query_instance_status(cfg)：首参允许直接传配置字典。
        if isinstance(instance_id, dict) and cfg is None:
            cfg = instance_id
            instance_id = ""
        cfg = cfg or self._read_config()
        member = self._member_for_id(cfg, instance_id)
        if not cfg.get("api_key"):
            return None
        forked = self._in_forked_child()
        if not forked:
            with self._lock:
                state = self._state(member.instance_id)
                if (state.status_cached_at
                        and time.time() - state.status_cached_at < self.status_cache_seconds
                        and state.status_cache is not None):
                    return state.status_cache
        try:
            status = self._query_instance_status(member, cfg)
        except Exception as exc:
            # 实例在平台侧已不存在属于永久性故障：标记后抛不可重试异常，
            # 让调用方立刻落终态失败（并退款），而不是按瞬时抖动退避重试。
            if self._is_permanent_failure(exc):
                if not forked:
                    self._mark_dead(member.instance_id, str(exc))
                raise InstancePoolDeadError(
                    f"{self.provider_name} 实例在平台侧已不存在: id={member.instance_id}"
                ) from exc
            raise
        status = str(status or "").lower() or None
        if not forked:
            with self._lock:
                state = self._state(member.instance_id)
                state.status_cache = status
                state.status_cached_at = time.time()
        return status

    def ensure_instance_running(self, instance_id: str = "", cfg: Optional[dict] = None) -> str:
        if self._in_forked_child():
            raise RuntimeError("ComfyUI 实例生命周期只允许主调度进程管理")
        cfg = cfg or self._read_config()
        member = self._member_for_id(cfg, instance_id)
        if not cfg.get("api_key"):
            raise RuntimeError(f"{self.provider_name} API Token 未配置")
        with self._lock:
            state = self._state(member.instance_id)
            self._ensure_watchdog()

        with state.lifecycle_lock:
            with self._lock:
                if (state.status_cache == _STATUS_RUNNING and state.comfyui_base
                        and time.time() - state.status_cached_at < self.status_cache_seconds):
                    return state.comfyui_base
            try:
                status = self.query_instance_status(member.instance_id, cfg=cfg)
            except InstancePoolDeadError:
                # 永久失效必须原样上抛：不可重试语义不能被降级成普通 RuntimeError。
                raise
            except (requests.RequestException, RuntimeError) as exc:
                with self._lock:
                    if state.status_cache == _STATUS_RUNNING and state.comfyui_base:
                        state.last_activity = time.time()
                        return state.comfyui_base
                raise RuntimeError(f"查询 ComfyUI 实例状态失败: {exc}") from exc
            already_running = status == _STATUS_RUNNING
            if not already_running:
                self._boot_instance(member, cfg)
            comfyui_base = self._resolve_comfyui_base(member, cfg)
            if already_running:
                # 平台说 running ≠ 服务就绪：控制台手动开机/平台重启后实例内可能没有
                # 任何东西拉起 ComfyUI（start_command 只在 create/power_on 时存进平台）。
                # 交给平台 hook 幂等兜底（自带冷却闸门），失败降级为继续等待就绪。
                self._ensure_service_started(member, cfg, comfyui_base)
            comfyui_base = self._wait_comfyui_ready(comfyui_base)
            with self._lock:
                state.status_cache = _STATUS_RUNNING
                state.status_cached_at = time.time()
                state.comfyui_base = comfyui_base
                state.last_activity = time.time()
            return comfyui_base

    def _boot_instance(self, member: InstanceMember, cfg: dict) -> None:
        self._before_boot(member, cfg)
        deadline = time.time() + self.boot_timeout_seconds
        self._request_boot(member, cfg)
        while time.time() < deadline:
            time.sleep(self.status_poll_interval_seconds)
            try:
                status = self._query_instance_status(member, cfg)
            except (requests.RequestException, RuntimeError):
                continue
            if str(status or "").lower() == _STATUS_RUNNING:
                with self._lock:
                    state = self._state(member.instance_id)
                    state.status_cache = _STATUS_RUNNING
                    state.status_cached_at = time.time()
                return
        raise RuntimeError(
            f"ComfyUI 实例开机超时（{self.boot_timeout_seconds}s）: "
            f"provider={self.provider_name}, id={member.instance_id}"
        )

    def _wait_comfyui_ready(self, comfyui_base: str) -> str:
        deadline = time.time() + self.comfyui_ready_timeout_seconds
        while time.time() < deadline:
            try:
                resp = requests.get(f"{comfyui_base}/system_stats", timeout=8)
                if resp.status_code == 200:
                    return comfyui_base
            except requests.RequestException:
                pass
            time.sleep(self.status_poll_interval_seconds)
        raise RuntimeError(
            f"ComfyUI 服务就绪等待超时（{self.comfyui_ready_timeout_seconds}s）: {comfyui_base}"
        )

    @staticmethod
    def _comfyui_queue_depth(comfyui_base: str) -> Optional[int]:
        try:
            resp = requests.get(f"{comfyui_base}/queue", timeout=10)
            if resp.status_code != 200:
                return None
            payload = resp.json()
            running = payload.get("queue_running") or []
            pending = payload.get("queue_pending") or []
            return len(running) + len(pending)
        except (requests.RequestException, ValueError):
            return None

    def _comfyui_queue_busy(self, comfyui_base: str) -> bool:
        depth = self._comfyui_queue_depth(comfyui_base)
        return depth is None or depth > 0

    # ==================== 开通状态登记 ====================

    def register_provisioned_instance(self, instance_id: str) -> None:
        if self._in_forked_child():
            return
        with self._lock:
            state = self._state(instance_id)
            state.status_cache = None
            state.status_cached_at = 0.0
            state.comfyui_base = None
            state.last_activity = time.time()
            state.fail_count = 0
            state.circuit_open_until = 0.0
            state.busy_until = 0.0
            # 管理员重新保存槽位 = 显式表达"我要继续用这台实例"，允许重新探测
            # 平台侧状态（可能管理员已在平台侧修复/重建了同名实例）。
            state.permanently_dead = False
            state.dead_reason = ""

    def unregister_instance(self, instance_id: str) -> None:
        if self._in_forked_child():
            return
        target = str(instance_id)
        with self._lock:
            state = self._states.get(target)
            if state and state.active_tasks:
                raise RuntimeError(f"实例仍有活跃任务，不能摘池: {target}")
            self._states.pop(target, None)
            for key, bound in list(self._task_bindings.items()):
                if bound == target:
                    self._task_bindings.pop(key, None)
            for key, bound in list(self._task_reservations.items()):
                if bound == target:
                    self._task_reservations.pop(key, None)

    # ==================== 管理端手动关机 ====================

    def shutdown_instance(self, instance_id: str) -> dict:
        """管理员手动关机（停机省 GPU 费，**实例与数据保留**，与"销毁实例"不同）。

        与空闲看门狗共用平台关机通路；要求本进程计数无活跃任务，且调用方已
        在外层用 DB 侧活跃绑定做过跨进程校验。已处于非运行状态时视为成功。
        """
        if self._in_forked_child():
            raise RuntimeError("ComfyUI 实例生命周期只允许主调度进程管理")
        cfg = self._read_config()
        member = self._member_for_id(cfg, instance_id)
        if not cfg.get("api_key"):
            raise RuntimeError(f"{self.provider_name} API Token 未配置")
        with self._lock:
            state = self._state(member.instance_id)
            if state.active_tasks > 0:
                raise RuntimeError(
                    f"实例仍有 {state.active_tasks} 个活跃任务，不能关机: {member.instance_id}"
                )
            if state.shutdown_in_progress:
                raise RuntimeError(f"实例正在变更中，请稍后重试: {member.instance_id}")

        with state.lifecycle_lock:
            with self._lock:
                if state.active_tasks > 0:
                    raise RuntimeError(
                        f"实例仍有 {state.active_tasks} 个活跃任务，不能关机: {member.instance_id}"
                    )
                state.shutdown_in_progress = True
            try:
                status = self.query_instance_status(member.instance_id, cfg=cfg)
                if status != _STATUS_RUNNING:
                    with self._lock:
                        state.status_cache = status or _STATUS_SHUTDOWN
                        state.status_cached_at = time.time()
                    return {"shutdown": False, "status": status, "instance_id": member.instance_id}
                self._request_shutdown(member, cfg)
                with self._lock:
                    state.status_cache = _STATUS_SHUTDOWN
                    state.status_cached_at = time.time()
                    state.comfyui_base = None
                logger.info(
                    "ComfyUI 实例已由管理员手动关机: provider=%s, id=%s",
                    self.provider_name, member.instance_id,
                )
                return {"shutdown": True, "status": _STATUS_SHUTDOWN, "instance_id": member.instance_id}
            except InstancePoolDeadError:
                # 实例在平台侧已不存在，等同于已关机。
                with self._lock:
                    state.status_cache = _STATUS_SHUTDOWN
                    state.status_cached_at = time.time()
                    state.comfyui_base = None
                return {"shutdown": False, "status": _STATUS_SHUTDOWN, "instance_id": member.instance_id}
            except (requests.RequestException, RuntimeError) as exc:
                logger.error(
                    "ComfyUI 实例手动关机失败: provider=%s, id=%s, error=%s",
                    self.provider_name, member.instance_id, exc,
                )
                self._on_shutdown_error(member, exc)
                raise
            finally:
                with self._lock:
                    state.shutdown_in_progress = False

    # ==================== 空闲看门狗 ====================

    def _ensure_watchdog(self) -> None:
        """须持有池锁调用。"""
        if self._watchdog_started:
            return
        self._watchdog_started = True
        thread = threading.Thread(
            target=self._watchdog_loop, name=self.watchdog_thread_name, daemon=True
        )
        thread.start()

    def _watchdog_loop(self) -> None:
        while True:
            time.sleep(self.idle_check_interval_seconds)
            try:
                self._watchdog_tick()
            except Exception as exc:
                logger.error("ComfyUI 实例池看门狗轮询异常: %s", exc)

    def _watchdog_tick(self) -> None:
        if self._in_forked_child():
            return
        cfg = self._read_config()
        if not cfg.get("api_key"):
            return
        members = self._sync_states(cfg)
        for member in members:
            try:
                self._watchdog_member(member, cfg)
            except Exception as exc:
                logger.error(
                    "ComfyUI 实例空闲看门狗异常: provider=%s, id=%s, error=%s",
                    self.provider_name, member.instance_id, exc,
                )

    def _watchdog_member(self, member: InstanceMember, cfg: dict) -> None:
        instance_id = member.instance_id
        with self._lock:
            state = self._state(instance_id)
            if state.permanently_dead:
                # 实例在平台侧已不存在：关机/状态查询都无意义，跳过避免刷错误日志。
                return
            if state.active_tasks > 0 or state.shutdown_in_progress:
                return
            idle_seconds = time.time() - state.last_activity
        if idle_seconds < cfg["idle_shutdown_minutes"] * 60:
            return
        try:
            status = self.query_instance_status(instance_id, cfg=cfg)
        except InstancePoolDeadError:
            return
        except (requests.RequestException, RuntimeError) as exc:
            logger.error("ComfyUI 空闲关机前查询状态失败: id=%s, error=%s", instance_id, exc)
            return
        if status != _STATUS_RUNNING:
            return
        self._on_watchdog(member, cfg)
        if not cfg.get("idle_shutdown_enabled", True):
            # 自动关机总开关关闭：不探测 /queue、不关机（余额告警等平台 hook 已在上面执行）。
            # 注意：此时实例不会因空闲停费，需人工/控制台定时关机。
            return

        with state.lifecycle_lock:
            with self._lock:
                if state.active_tasks > 0 or state.shutdown_in_progress:
                    return
                if time.time() - state.last_activity < cfg["idle_shutdown_minutes"] * 60:
                    return
                state.shutdown_in_progress = True
            try:
                comfyui_base = state.comfyui_base or self._resolve_comfyui_base(member, cfg)
                depth = self._comfyui_queue_depth(comfyui_base)
                if depth is None:
                    # 探不通 ≠ 繁忙：服务已死（进程退出/地址失效）时绝不能刷新
                    # last_activity，否则空闲关机永远无法执行、实例空烧计费。
                    # 连续 N 次仍不可达才判死关机，容忍偶发网络抖动。
                    with self._lock:
                        state.queue_unreachable_checks += 1
                        unreachable = state.queue_unreachable_checks
                    if unreachable < COMFYUI_INSTANCE_UNREACHABLE_SHUTDOWN_TICKS:
                        logger.warning(
                            "ComfyUI 服务探不通（%s/%s 次），继续观察: provider=%s, id=%s, base=%s",
                            unreachable, COMFYUI_INSTANCE_UNREACHABLE_SHUTDOWN_TICKS,
                            self.provider_name, instance_id, comfyui_base,
                        )
                        return
                    logger.error(
                        "ComfyUI 服务连续 %s 次不可达，判定已停止，执行空闲关机: provider=%s, id=%s",
                        unreachable, self.provider_name, instance_id,
                    )
                    self._on_comfyui_unreachable(member, cfg, comfyui_base, unreachable)
                elif depth > 0:
                    with self._lock:
                        # 探活成功：记录可用地址，管理页「ComfyUI 服务」列据此展示就绪
                        state.comfyui_base = comfyui_base
                        state.last_activity = time.time()
                        state.queue_unreachable_checks = 0
                    return
                else:
                    with self._lock:
                        state.comfyui_base = comfyui_base
                        state.queue_unreachable_checks = 0
                self._request_shutdown(member, cfg)
                with self._lock:
                    state.status_cache = _STATUS_SHUTDOWN
                    state.status_cached_at = time.time()
                    # 关机后地址失效：清空就绪标记，管理页「ComfyUI 服务」列随之归零
                    state.comfyui_base = None
                    state.queue_unreachable_checks = 0
                logger.info(
                    "ComfyUI 实例空闲 %.0f 分钟，已自动关机: provider=%s, id=%s",
                    cfg["idle_shutdown_minutes"], self.provider_name, instance_id,
                )
            except (requests.RequestException, RuntimeError) as exc:
                logger.error("ComfyUI 实例空闲自动关机失败: id=%s, error=%s", instance_id, exc)
                self._on_shutdown_error(member, exc)
            finally:
                with self._lock:
                    state.shutdown_in_progress = False
