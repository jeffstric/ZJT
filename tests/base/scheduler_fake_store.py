"""调度循环 process_task_with_retry 的内存版 tasks / ai_tools / 槽位替身。

真实 MySQL 的条件更新与行锁由 tests/integration/test_cancel_concurrency.py 验证；
本替身只复刻 model 层的查询与条件写入语义（主键、状态、到期、实现方分流），
让单测能确定性地编排「候选快照之后记录被别的轮次改写」的时序：

- ``after_candidates``：候选查询取完快照、返回之前执行一次（模拟重叠轮次）。
- ``before_update``：下一次 TasksModel.update 落库之前执行一次（模拟重查后、
  写入前落终态）。
- ``fail_refresh_for``：指定 tasks.id 的按主键重查抛异常（模拟刷新时读库失败）。
"""
import threading
from datetime import datetime
from types import SimpleNamespace

from config.constant import (
    AI_TOOL_STATUS_PENDING,
    TASK_STATUS_PROCESSING,
    TASK_STATUS_QUEUED,
    TASK_TYPE_GENERATE_VIDEO,
)
from config.unified_config import DriverImplementationId

# 替身里的固定取值：ai_tools 行的属主；任务类型 -1 表示「不属于任何 RunningHub 类型」，
# 槽位判定因此只看实现方
DEFAULT_USER_ID = 1
NON_RUNNINGHUB_AI_TOOL_TYPE = -1


def _sec(value):
    """对齐 MySQL DATETIME(0) 与 NOW() 的秒级比较。"""
    return value.replace(microsecond=0)


def _as_tuple(value):
    """单个 int → 单元素元组；集合 → 元组；空集合视为无过滤。"""
    if isinstance(value, int):
        return (value,)
    return tuple(value)


class SchedulerFakeStore:
    def __init__(self):
        self._lock = threading.RLock()
        self.tasks = {}       # tasks.id -> dict
        self.ai_tools = {}    # ai_tools.id -> dict
        self.slots = {}       # (tasks.id, source) -> dict
        self.logs = []        # (ai_tool_id, event, kwargs)
        self.updates = []     # (record_id, fields, expected_statuses, due_only, affected)
        self.max_slots = 1
        self.after_candidates = None
        self.before_update = None
        self.fail_refresh_for = set()

    # ---- 造数据 ----
    def add_task(
        self, record_id, task_id, *, task_status=TASK_STATUS_QUEUED,
        ai_status=AI_TOOL_STATUS_PENDING,
        implementation=DriverImplementationId.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1,
        try_count=0, next_trigger=None, created_at=None, project_id=None, result_url=None,
        task_type=TASK_TYPE_GENERATE_VIDEO, ai_tool_type=NON_RUNNINGHUB_AI_TOOL_TYPE,
        **ai_tool_extra,
    ):
        now = datetime.now()
        self.tasks[record_id] = {
            "id": record_id, "task_type": task_type, "task_id": task_id,
            "status": task_status, "try_count": try_count,
            "next_trigger": next_trigger or now, "created_at": created_at or now,
        }
        self.ai_tools[task_id] = {
            "id": task_id, "type": ai_tool_type, "user_id": DEFAULT_USER_ID,
            "project_id": project_id, "implementation": implementation,
            "status": ai_status, "result_url": result_url,
        }
        self.ai_tools[task_id].update(ai_tool_extra)

    def set_ai_tool(self, task_id, **fields):
        with self._lock:
            self.ai_tools[task_id].update(fields)

    def set_task(self, record_id, **fields):
        with self._lock:
            self.tasks[record_id].update(fields)

    def task_row(self, record_id):
        with self._lock:
            return dict(self.tasks[record_id])

    def tool_row(self, task_id):
        with self._lock:
            return dict(self.ai_tools[task_id])

    def log_events(self, task_id, event):
        return [kw for tid, ev, kw in self.logs if tid == task_id and ev == event]

    # ---- TasksModel ----
    def list_by_type_and_status(
        self, task_type, status_list=None, implementation_id=None,
        exclude_implementation_id=None, record_id=None,
    ):
        if record_id in self.fail_refresh_for:
            self.fail_refresh_for.discard(record_id)
            raise RuntimeError("refresh read failed")
        if status_list is None:
            status_list = [TASK_STATUS_QUEUED, TASK_STATUS_PROCESSING]
        now = _sec(datetime.now())
        with self._lock:
            rows = []
            for row in self.tasks.values():
                if row["task_type"] != task_type or row["status"] not in status_list:
                    continue
                if _sec(row["next_trigger"]) > now:
                    continue
                if record_id is not None and row["id"] != record_id:
                    continue
                if implementation_id is not None or exclude_implementation_id is not None:
                    tool = self.ai_tools.get(row["task_id"])
                    if tool is None:  # INNER JOIN 不命中
                        continue
                    impl = tool["implementation"]
                    if implementation_id is not None:
                        wanted = _as_tuple(implementation_id)
                        if wanted and impl not in wanted:
                            continue
                    if exclude_implementation_id is not None:
                        excluded = _as_tuple(exclude_implementation_id)
                        if excluded and impl is not None and impl in excluded:
                            continue
                rows.append(SimpleNamespace(**row))
            rows.sort(key=lambda r: (r.created_at, r.id))
            snapshot = list(rows)
        if record_id is None and self.after_candidates is not None:
            hook, self.after_candidates = self.after_candidates, None
            hook()
        return snapshot

    def update(self, record_id, *, expected_statuses=None, due_only=False, **fields):
        if self.before_update is not None:
            hook, self.before_update = self.before_update, None
            hook()
        if expected_statuses is not None:
            expected_statuses = ((expected_statuses,) if isinstance(expected_statuses, int)
                                 else tuple(expected_statuses))
        with self._lock:
            row = self.tasks.get(record_id)
            affected = 0
            if (
                row is not None
                and (expected_statuses is None or row["status"] in expected_statuses)
                and (not due_only or _sec(row["next_trigger"]) <= _sec(datetime.now()))
            ):
                row.update(fields)
                affected = 1
            self.updates.append((record_id, dict(fields), expected_statuses, due_only, affected))
            return affected

    def update_by_task_id(self, task_id, **fields):
        with self._lock:
            affected = 0
            for row in self.tasks.values():
                if row["task_id"] == task_id:
                    row.update(fields)
                    affected += 1
            return affected

    def transition_status_by_task_id(self, task_id, from_statuses, to_status):
        with self._lock:
            affected = 0
            for row in self.tasks.values():
                if row["task_id"] == task_id and row["status"] in from_statuses:
                    row["status"] = to_status
                    affected += 1
            return affected

    # ---- AIToolsModel ----
    def get_ai_tool(self, task_id):
        with self._lock:
            tool = self.ai_tools.get(task_id)
            return SimpleNamespace(**tool) if tool else None

    def transition_ai_tool_status(self, task_id, from_statuses, to_status, **fields):
        with self._lock:
            tool = self.ai_tools.get(task_id)
            if tool is None or tool["status"] not in from_statuses:
                return 0
            tool["status"] = to_status
            tool.update(fields)
            return 1

    # ---- AIToolsLogModel ----
    def log(self, task_id, event, **kwargs):
        self.logs.append((task_id, event, kwargs))

    # ---- RunningHubSlotsModel ----
    def try_acquire_slot(self, task_id, task_type, source, max_slots=None, api_key_index=0):
        with self._lock:
            if (task_id, source) in self.slots:
                return True
            limit = self.max_slots if max_slots is None else max_slots
            if len(self.slots) >= limit:
                return False
            self.slots[(task_id, source)] = {"task_type": task_type, "api_key_index": api_key_index}
            return True

    def release_slot(self, task_id, source):
        with self._lock:
            return 1 if self.slots.pop((task_id, source), None) is not None else 0

    def release_slot_by_project_id(self, project_id):
        with self._lock:
            return 1 if self.slots.pop(("project", project_id), None) is not None else 0

    # ---- 安装 ----
    def install(self, monkeypatch, visual_task):
        monkeypatch.setattr(visual_task.TasksModel, "list_by_type_and_status", self.list_by_type_and_status)
        monkeypatch.setattr(visual_task.TasksModel, "update", self.update)
        monkeypatch.setattr(visual_task.TasksModel, "update_by_task_id", self.update_by_task_id)
        monkeypatch.setattr(
            visual_task.TasksModel, "transition_status_by_task_id", self.transition_status_by_task_id,
        )
        monkeypatch.setattr(visual_task.AIToolsModel, "get_by_id", self.get_ai_tool)
        monkeypatch.setattr(visual_task.AIToolsModel, "transition_status", self.transition_ai_tool_status)
        monkeypatch.setattr(visual_task.AIToolsLogModel, "log", self.log)
        monkeypatch.setattr(visual_task.RunningHubSlotsModel, "try_acquire_slot", self.try_acquire_slot)
        monkeypatch.setattr(visual_task.RunningHubSlotsModel, "release_slot", self.release_slot)
        monkeypatch.setattr(
            visual_task.RunningHubSlotsModel, "release_slot_by_project_id", self.release_slot_by_project_id,
        )
        # 过期/超限检查读动态配置，单测一律关闭
        monkeypatch.setattr(visual_task, "_check_task_expiration", lambda _task: False)
        monkeypatch.setattr(visual_task, "_check_max_retry_exceeded", lambda _task: False)
