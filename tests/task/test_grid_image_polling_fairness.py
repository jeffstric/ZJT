"""
宫格轮询公平性与 CAS 心跳回归测试（第10项宫格轮询僵死修复）。

修复点：
1. get_pending_tasks 改 ORDER BY updated_at ASC, id ASC（保留 LIMIT 50）：
   成功心跳（CAS increment_try_count 刷新 updated_at）后任务排到队尾，
   前 50 个任务不再永久霸占轮询名额。修复前按 created_at ASC 排序，
   前 50 个任务每轮刷新 updated_at 仍稳居队首，第 51+ 个任务永远饿死。
2. increment_try_count 改条件 CAS（task_key + status IN (QUEUED,PROCESSING)
   + expected updated_at + expected try_count）：同秒双心跳只有一个命中，
   CAS=0 的轮询者跳过且不发上游请求、不做任何下游联动。
3. mark_stale_processing_tasks 只处理 PROCESSING 并逐行原子 CAS 落锤：
   SELECT 后被心跳刷新/终态化的任务不误杀；老 QUEUED 视为排队不误杀。
"""
import itertools
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from config.constant import GridConfig
from model.grid_image_tasks import GridImageTaskStatus

import model.grid_image_tasks as grid_model_mod
import task.grid_image_task as grid_mod


def _running_response(url, **kwargs):
    """ComfyUI 侧仍在生成中的响应（非 SUCCESS/FAILED，任务留活继续轮询）。"""
    resp = MagicMock()
    resp.raise_for_status = lambda: None
    resp.json = lambda: {"tasks": [{"status": "RUNNING"}]}
    return resp


def _polled_project_ids(mock_get):
    """从 requests.get 调用记录解析被轮询的 project_id 列表（保持调用次序）。"""
    ids = []
    for call in mock_get.call_args_list:
        url = call.args[0]
        ids.append(url.split("/api/get-status/")[1].split("?")[0])
    return ids


class _FakeGridTasksModel:
    """内存版 grid_image_tasks：模拟 updated_at 公平排序出队 + CAS 心跳。

    updated_at 用可比较的 int：初始为任务序号（老任务值小），CAS 心跳成功后
    刷新为单调时钟值（大于一切初始值，排到队尾），与 MySQL 行为一致。
    """

    def __init__(self, tasks):
        self._tasks = {t.task_key: t for t in tasks}
        self._tick = itertools.count(1)
        self.increment_calls = []

    def get_pending_tasks(self, limit=100):
        active = [
            t for t in self._tasks.values()
            if t.status in (GridImageTaskStatus.QUEUED, GridImageTaskStatus.PROCESSING)
        ]
        active.sort(key=lambda t: (t.updated_at, t.id))
        return active[:limit]

    def increment_try_count(self, task_key, expected_updated_at, expected_try_count):
        self.increment_calls.append(task_key)
        t = self._tasks.get(task_key)
        if t is None:
            return 0
        if t.status not in (GridImageTaskStatus.QUEUED, GridImageTaskStatus.PROCESSING):
            return 0
        if t.updated_at != expected_updated_at or t.try_count != expected_try_count:
            return 0
        t.try_count += 1
        t.updated_at = 10 ** 9 + next(self._tick)  # 心跳刷新，排到队尾
        return 1

    def update_status(self, task_key, status, **kwargs):
        t = self._tasks.get(task_key)
        if t is not None:
            t.status = status
        return 1

    def mark_stale_processing_tasks(self, stale_seconds, limit=100):
        return []

    def cleanup_old_tasks(self, days=7):
        return 0


def _make_pending_task(index):
    return SimpleNamespace(
        id=index + 1,
        task_key=f"2_场景{index}",
        project_id=str(1000 + index),
        item_type=2,
        item_name=f"场景{index}",
        user_id="1",
        world_id="2",
        comfyui_base_url="http://inner",
        auth_token="token",
        status=GridImageTaskStatus.QUEUED,
        try_count=0,
        max_attempts=120,
        updated_at=index,  # 老任务值小，模拟 created_at/updated_at 先后
    )


class TestPollingFairness(unittest.TestCase):
    """120 个积压任务：公平排序保证有限轮次内全部轮到，无一饿死。"""

    def test_120_tasks_all_polled_within_rounds_no_starvation(self):
        tasks = [_make_pending_task(i) for i in range(120)]
        fake = _FakeGridTasksModel(tasks)

        rounds = []  # 每轮被轮询的 project_id 列表
        with patch.object(grid_mod, "GridImageTasksModel", fake), \
                patch("task.mock_interceptor.is_mock_enabled", return_value=False), \
                patch.object(grid_mod, "resolve_background_session",
                             side_effect=lambda user_id: grid_mod.BackgroundSession(
                                 grid_mod.StoryboardAutoGenerateConstants.SESSION_STATE_OK,
                                 "token",
                             )), \
                patch.object(grid_mod, "_update_task_status_file", MagicMock()), \
                patch.object(grid_mod, "_cleanup_orphan_grid_split_steps", lambda: 0), \
                patch.object(grid_mod.requests, "get", side_effect=_running_response) as mock_get:
            # LIMIT 50：120 任务需 ⌈120/50⌉=3 轮全覆盖；关键回归点是
            # 第 2 轮起不再重复——修复前按 created_at 排序，第 2 轮仍取到
            # 同样前 50 个（它们的 updated_at 已被心跳刷新但排序键不含它）。
            for _ in range(3):
                before = len(mock_get.call_args_list)
                grid_mod.process_grid_image_tasks(app=None)
                rounds.append(_polled_project_ids(mock_get)[before:])

        # 第 1 轮：最老的 50 个（project 1000-1049）
        self.assertEqual(rounds[0], [str(1000 + i) for i in range(50)])
        # 第 2 轮：与第 1 轮零重复，取到 1050-1099（修复前此处仍是 1000-1049）
        self.assertEqual(rounds[1], [str(1000 + i) for i in range(50, 100)])
        self.assertEqual(set(rounds[0]) & set(rounds[1]), set())
        # 3 轮后 120 个任务全部至少被轮询一次
        self.assertEqual(set(rounds[0]) | set(rounds[1]) | set(rounds[2]),
                         {str(1000 + i) for i in range(120)})
        # 每个被取出的任务都先过了 CAS 心跳（每轮 50 次）
        self.assertEqual(len(fake.increment_calls), 150)


class TestIncrementTryCountCas(unittest.TestCase):
    """model 层：increment_try_count 是条件 CAS，同秒双心跳仅一方成功。"""

    def _make_cas_execute_update(self, row):
        """模拟单行 CAS UPDATE：WHERE 条件匹配才应用（try_count+1 / updated_at 前进）。"""
        calls = []

        def _exec(sql, params=None):
            calls.append((sql, params))
            # 参数序：(task_key, QUEUED, PROCESSING, expected_updated_at, expected_try_count)
            _, queued, processing, exp_updated_at, exp_try_count = params
            if row["status"] not in (queued, processing):
                return 0
            if row["updated_at"] != exp_updated_at or row["try_count"] != exp_try_count:
                return 0
            row["try_count"] += 1
            row["updated_at"] = row["updated_at"] + timedelta(seconds=10)  # 心跳刷新
            return 1

        return _exec, calls

    def test_same_snapshot_double_heartbeat_only_one_wins(self):
        t0 = datetime(2026, 12, 4, 12, 0, 0)
        row = {"status": GridImageTaskStatus.PROCESSING, "updated_at": t0, "try_count": 5}
        exec_update, calls = self._make_cas_execute_update(row)

        with patch.object(grid_model_mod, "execute_update", side_effect=exec_update):
            # 两个轮询者持有同一秒的同一份快照（同 updated_at / try_count）
            first = grid_model_mod.GridImageTasksModel.increment_try_count("k", t0, 5)
            second = grid_model_mod.GridImageTasksModel.increment_try_count("k", t0, 5)

        self.assertEqual(first, 1)   # 先到的抢到本轮轮询权
        self.assertEqual(second, 0)  # 快照已失效，CAS 落空
        self.assertEqual(row["try_count"], 6)  # 只递增一次

        # SQL 即条件 CAS：状态限定活跃 + 双快照等值（<=> NULL 安全等于）
        sql, params = calls[0]
        self.assertIn("status IN", sql)
        self.assertIn("updated_at <=> %s", sql)
        self.assertIn("try_count <=> %s", sql)
        self.assertEqual(params[0], "k")

    def test_terminal_task_cas_never_hits(self):
        t0 = datetime(2026, 12, 4, 12, 0, 0)
        row = {"status": GridImageTaskStatus.COMPLETED, "updated_at": t0, "try_count": 5}
        exec_update, _ = self._make_cas_execute_update(row)

        with patch.object(grid_model_mod, "execute_update", side_effect=exec_update):
            affected = grid_model_mod.GridImageTasksModel.increment_try_count("k", t0, 5)

        self.assertEqual(affected, 0)
        self.assertEqual(row["try_count"], 5)


class TestCasZeroSkipsUpstreamAndDownstream(unittest.TestCase):
    """task 层：CAS=0（任务已被刷新/终态化）→ 不发上游请求、不做任何下游联动。"""

    def test_cas_zero_skips_upstream_and_downstream(self):
        task = SimpleNamespace(
            id=1,
            task_key="grid:1:2:9001",
            project_id="9001",
            item_type=8,  # STORYBOARD_FIRST_FRAME_GRID：覆盖 batch item 联动判断路径
            item_name="a,b,c,d",
            user_id="1",
            world_id="2",
            comfyui_base_url="http://inner",
            auth_token="token",
            status=GridImageTaskStatus.PROCESSING,
            try_count=5,
            max_attempts=120,
            updated_at=datetime(2026, 12, 4, 12, 0, 0),
        )
        fake = MagicMock()
        fake.get_pending_tasks.return_value = [task]
        fake.increment_try_count.return_value = 0  # CAS 未命中
        fake.mark_stale_processing_tasks.return_value = []

        with patch.object(grid_mod, "GridImageTasksModel", fake), \
                patch("task.mock_interceptor.is_mock_enabled", return_value=False), \
                patch.object(grid_mod, "resolve_background_session",
                             side_effect=lambda user_id: grid_mod.BackgroundSession(
                                 grid_mod.StoryboardAutoGenerateConstants.SESSION_STATE_OK,
                                 task.auth_token,
                             )), \
                patch.object(grid_mod, "_update_task_status_file") as mock_file, \
                patch.object(grid_mod, "_mark_storyboard_grid_batch_items_failed") as mock_batch, \
                patch.object(grid_mod, "_settle_pending_character_variants") as mock_settle, \
                patch.object(grid_mod, "_handle_task_success") as mock_success, \
                patch.object(grid_mod, "_cleanup_orphan_grid_split_steps"), \
                patch.object(grid_mod.requests, "get") as mock_get:
            grid_mod.process_grid_image_tasks(app=None)

        mock_get.assert_not_called()       # 不发上游请求
        mock_success.assert_not_called()
        mock_file.assert_not_called()      # 不写状态文件
        mock_batch.assert_not_called()     # 不联动分镜 batch item
        mock_settle.assert_not_called()    # 不联动角色变体 pending
        fake.update_status.assert_not_called()


class TestStaleScanCasProtection(unittest.TestCase):
    """model 层：stale 扫描只处理 PROCESSING；SELECT 后刷新/终态化不误杀。"""

    def test_stale_select_only_processing_not_queued(self):
        """老 QUEUED 不误杀：候选 SELECT 只查 PROCESSING。"""
        with patch.object(grid_model_mod, "execute_query", return_value=[]) as mock_query:
            grid_model_mod.GridImageTasksModel.mark_stale_processing_tasks(
                GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS
            )

        sql, params = mock_query.call_args.args
        self.assertIn("status = %s", sql)
        self.assertNotIn("status IN", sql)
        self.assertEqual(params[0], GridImageTaskStatus.PROCESSING)
        self.assertNotIn(GridImageTaskStatus.QUEUED, params)

    def test_select_then_refreshed_or_terminal_not_killed(self):
        """SELECT 取到冻结候选，但 UPDATE 前被心跳刷新/终态化：CAS affected=0，不标记。"""
        frozen = datetime.now() - timedelta(
            seconds=GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS + 60
        )
        candidate = grid_model_mod.GridImageTask(
            id=1, task_key="2_309门前", project_id="134", item_type=2,
            item_name="309门前", user_id="1", world_id="2",
            comfyui_base_url="http://inner", auth_token="token",
            status=GridImageTaskStatus.PROCESSING, try_count=3, updated_at=frozen,
        )

        with patch.object(grid_model_mod, "execute_query", return_value=[candidate.__dict__]), \
                patch.object(grid_model_mod, "execute_update", return_value=0) as mock_update:
            marked = grid_model_mod.GridImageTasksModel.mark_stale_processing_tasks(
                GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS
            )

        self.assertEqual(marked, [])
        # 落锤 SQL 为单行原子 CAS：锁状态 + 双快照 + 冻结阈值
        sql, params = mock_update.call_args.args
        self.assertIn("status = %s", sql)
        self.assertIn("updated_at <=> %s", sql)
        self.assertIn("try_count <=> %s", sql)
        self.assertIn("updated_at < DATE_SUB", sql)
        self.assertEqual(params[2], "2_309门前")
        self.assertEqual(params[3], GridImageTaskStatus.PROCESSING)
        self.assertEqual(params[4], frozen)
        self.assertEqual(params[5], 3)

    def test_select_then_cas_hit_marks_task(self):
        """CAS affected=1 才加入 marked（调用方据此触发状态文件/下游联动）。"""
        frozen = datetime.now() - timedelta(
            seconds=GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS + 60
        )
        candidate = grid_model_mod.GridImageTask(
            id=1, task_key="2_309门前", project_id="134", item_type=2,
            item_name="309门前", user_id="1", world_id="2",
            comfyui_base_url="http://inner", auth_token="token",
            status=GridImageTaskStatus.PROCESSING, try_count=3, updated_at=frozen,
        )

        with patch.object(grid_model_mod, "execute_query", return_value=[candidate.__dict__]), \
                patch.object(grid_model_mod, "execute_update", return_value=1):
            marked = grid_model_mod.GridImageTasksModel.mark_stale_processing_tasks(
                GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS
            )

        self.assertEqual(len(marked), 1)
        self.assertEqual(marked[0].task_key, "2_309门前")


class TestPendingTasksOrderingSql(unittest.TestCase):
    """model 层：get_pending_tasks 按 updated_at 公平排序（保留 LIMIT）。"""

    def test_orders_by_updated_at_then_id(self):
        with patch.object(grid_model_mod, "execute_query", return_value=[]) as mock_query:
            grid_model_mod.GridImageTasksModel.get_pending_tasks(limit=50)

        sql, params = mock_query.call_args.args
        self.assertIn("ORDER BY updated_at ASC, id ASC", sql)
        self.assertIn("LIMIT", sql)
        self.assertEqual(params[-1], 50)


if __name__ == "__main__":
    unittest.main()
