"""
僵死宫格任务检测（缺陷：任务卡在 running、update_time 冻结时，
「该项目正在生成图片中」把重新提交永久挡在门外）回归测试。

对应修复：
- config/constant.py: GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS（心跳阈值）
- model/grid_image_tasks.py: GridImageTasksModel.mark_stale_processing_tasks
- script_writer_core/cron_task_manager.py: TaskManager.is_item_generating 僵死自愈
- task/grid_image_task.py: process_grid_image_tasks 每轮扫描僵死任务
"""
import sys
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock

from config.constant import GridConfig
from model.grid_image_tasks import GridImageTask, GridImageTasksModel, GridImageTaskStatus
from script_writer_core.cron_task_manager import TaskManager


def _task(status: int, updated_at: datetime, task_key: str = "2_309门前") -> GridImageTask:
    return GridImageTask(
        id=1,
        task_key=task_key,
        project_id="134",
        item_type=2,
        item_name="309门前",
        user_id="1",
        world_id="2",
        comfyui_base_url="http://inner",
        auth_token="token",
        status=status,
        updated_at=updated_at,
    )


class TestMarkStaleProcessingTasks(unittest.TestCase):
    """mark_stale_processing_tasks：把 updated_at 冻结的活跃任务标记为 TIMEOUT。"""

    def setUp(self):
        self._update_calls = []
        original_update = GridImageTasksModel.update_status

        def _spy_update(**kwargs):
            self._update_calls.append(kwargs)
            return 1

        self._spy_update = _spy_update
        self._original_update = original_update

    def tearDown(self):
        GridImageTasksModel.update_status = self._original_update

    def test_stale_processing_task_marked_timeout(self):
        frozen = datetime.now() - timedelta(seconds=GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS + 60)
        stale = _task(GridImageTaskStatus.PROCESSING, frozen)
        GridImageTasksModel.update_status = self._spy_update

        import model.grid_image_tasks as model_module

        saved_execute_query = model_module.execute_query
        model_module.execute_query = lambda *a, **k: [stale.__dict__]
        try:
            marked = GridImageTasksModel.mark_stale_processing_tasks(
                GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS
            )
        finally:
            model_module.execute_query = saved_execute_query

        self.assertEqual(len(marked), 1)
        self.assertEqual(marked[0].task_key, "2_309门前")
        self.assertEqual(len(self._update_calls), 1)
        self.assertEqual(self._update_calls[0]["status"], GridImageTaskStatus.TIMEOUT)
        self.assertIn("心跳超时", self._update_calls[0]["error_message"])

    def test_no_stale_tasks_no_updates(self):
        import model.grid_image_tasks as model_module

        saved_execute_query = model_module.execute_query
        model_module.execute_query = lambda *a, **k: []
        GridImageTasksModel.update_status = self._spy_update
        try:
            marked = GridImageTasksModel.mark_stale_processing_tasks(
                GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS
            )
        finally:
            model_module.execute_query = saved_execute_query

        self.assertEqual(marked, [])
        self.assertEqual(self._update_calls, [])


class TestIsItemGeneratingStaleSelfHeal(unittest.TestCase):
    """is_item_generating：活跃但心跳冻结的任务应先自愈（TIMEOUT）再返回 False。"""

    def setUp(self):
        self.manager = TaskManager.__new__(TaskManager)
        self._update_calls = []
        self._file_status = []

    def _patch(self, task):
        # 必须通过 cron_task_manager 模块自己的引用打补丁：兄弟测试会 reload
        # model.grid_image_tasks（模块双身份），按本文件导入路径打补丁可能打不到
        # cron 实际使用的类对象上。
        import script_writer_core.cron_task_manager as cron_module

        model_cls = cron_module.GridImageTasksModel
        original_get = model_cls.get_by_task_key
        original_update = model_cls.update_status
        original_sync = self.manager._update_task_status_file

        model_cls.get_by_task_key = lambda *a, **k: task
        model_cls.update_status = lambda **kwargs: self._update_calls.append(kwargs) or 1
        self.manager._update_task_status_file = (
            lambda *a, **k: self._file_status.append((a, k))
        )
        self._restore = lambda: (
            setattr(model_cls, "get_by_task_key", original_get),
            setattr(model_cls, "update_status", original_update),
            setattr(self.manager, "_update_task_status_file", original_sync),
        )

    def tearDown(self):
        self._restore()

    def test_fresh_processing_task_still_generating(self):
        fresh = _task(GridImageTaskStatus.PROCESSING, datetime.now())
        self._patch(fresh)
        self.assertTrue(self.manager.is_item_generating(2, "309门前", "1"))
        self.assertEqual(self._update_calls, [])

    def test_stale_processing_task_self_heals_and_allows_resubmit(self):
        frozen = datetime.now() - timedelta(seconds=GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS + 60)
        self._patch(_task(GridImageTaskStatus.PROCESSING, frozen))
        self.assertFalse(self.manager.is_item_generating(2, "309门前", "1"))
        self.assertEqual(len(self._update_calls), 1)
        self.assertEqual(self._update_calls[0]["status"], GridImageTaskStatus.TIMEOUT)
        self.assertEqual(len(self._file_status), 1)

    def test_terminal_task_not_generating(self):
        done = _task(GridImageTaskStatus.COMPLETED, datetime.now() - timedelta(days=1))
        self._patch(done)
        self.assertFalse(self.manager.is_item_generating(2, "309门前", "1"))
        self.assertEqual(self._update_calls, [])

    def test_stale_queued_task_self_heals(self):
        frozen = datetime.now() - timedelta(seconds=GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS + 60)
        self._patch(_task(GridImageTaskStatus.QUEUED, frozen))
        self.assertFalse(self.manager.is_item_generating(2, "309门前", "1"))
        self.assertEqual(self._update_calls[0]["status"], GridImageTaskStatus.TIMEOUT)

    def test_missing_updated_at_never_stale(self):
        task = _task(GridImageTaskStatus.PROCESSING, None)
        self._patch(task)
        self.assertTrue(self.manager.is_item_generating(2, "309门前", "1"))
        self.assertEqual(self._update_calls, [])


if __name__ == '__main__':
    unittest.main()
