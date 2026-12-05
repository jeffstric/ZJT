"""
僵死宫格任务检测（缺陷：任务卡在 running、update_time 冻结时，
「该项目正在生成图片中」把重新提交永久挡在门外）回归测试。

对应修复（第10项宫格轮询僵死修复）：
- config/constant.py: GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS（心跳阈值）
- model/grid_image_tasks.py: mark_stale_processing_tasks 只扫描 PROCESSING
  （老 QUEUED 视为排队不误杀），逐行经 mark_stale_task_if_frozen 单行原子
  CAS 落锤（status=PROCESSING + 原 updated_at + 原 try_count + 冻结阈值），
  SELECT 后被心跳刷新/终态化的任务不误杀
- script_writer_core/cron_task_manager.py: TaskManager.is_item_generating
  复用同一 CAS helper；CAS 失败时重读，已终态放行、仍活跃拒绝重复提交
- task/grid_image_task.py: process_grid_image_tasks 每轮扫描僵死任务
"""
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from config.constant import GridConfig


def _module():
    """取当前 sys.modules 里的 model.grid_image_tasks 模块对象。

    兄弟测试会 reload model.grid_image_tasks（模块双身份）；patch/调用一律
    走模块对象属性，保证补丁落在被测方法实际查找的命名空间上。
    """
    import model.grid_image_tasks as m
    return m


def _task(status: int, updated_at: datetime, task_key: str = "2_309门前", try_count: int = 3):
    return _module().GridImageTask(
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
        try_count=try_count,
        updated_at=updated_at,
    )


class TestMarkStaleProcessingTasks(unittest.TestCase):
    """mark_stale_processing_tasks：只处理 PROCESSING，逐行原子 CAS 落锤 TIMEOUT。"""

    def _run_scan(self, rows, cas_results):
        """执行扫描。rows: SELECT 返回的候选行(dict)；cas_results: 逐行 CAS UPDATE 的 affected。"""
        m = _module()
        update_calls = []

        def _fake_update(sql, params=None):
            update_calls.append((sql, params))
            idx = len(update_calls) - 1
            return cas_results[idx] if idx < len(cas_results) else 0

        with patch.object(m, "execute_query", return_value=rows) as mock_query, \
                patch.object(m, "execute_update", side_effect=_fake_update):
            marked = m.GridImageTasksModel.mark_stale_processing_tasks(
                GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS
            )
        return marked, mock_query, update_calls

    def test_stale_processing_task_marked_timeout(self):
        frozen = datetime.now() - timedelta(seconds=GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS + 60)
        stale = _task(_module().GridImageTaskStatus.PROCESSING, frozen)

        marked, _, update_calls = self._run_scan([stale.__dict__], cas_results=[1])

        self.assertEqual(len(marked), 1)
        self.assertEqual(marked[0].task_key, "2_309门前")
        self.assertEqual(len(update_calls), 1)
        sql, params = update_calls[0]
        # 单行原子 CAS：SET TIMEOUT + failed_at，WHERE 锁状态/快照/冻结阈值
        self.assertIn("status = %s", sql)
        self.assertIn("updated_at <=> %s", sql)
        self.assertIn("try_count <=> %s", sql)
        self.assertIn("updated_at < DATE_SUB", sql)
        status_enum = _module().GridImageTaskStatus
        # params: (TIMEOUT, error_message, task_key, PROCESSING, expected_updated_at, expected_try_count, stale_seconds)
        self.assertEqual(params[0], status_enum.TIMEOUT)
        self.assertIn("心跳超时", params[1])
        self.assertEqual(params[2], "2_309门前")
        self.assertEqual(params[3], status_enum.PROCESSING)
        self.assertEqual(params[4], frozen)
        self.assertEqual(params[5], 3)
        self.assertEqual(params[6], GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS)

    def test_cas_miss_after_refresh_or_terminal_not_marked(self):
        """SELECT 后任务被心跳刷新/终态化：CAS affected=0，不标记、不返回（调用方不做联动）。"""
        frozen = datetime.now() - timedelta(seconds=GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS + 60)
        stale = _task(_module().GridImageTaskStatus.PROCESSING, frozen)

        marked, _, update_calls = self._run_scan([stale.__dict__], cas_results=[0])

        self.assertEqual(marked, [])
        self.assertEqual(len(update_calls), 1)  # CAS 尝试过但未命中

    def test_no_stale_tasks_no_updates(self):
        marked, _, update_calls = self._run_scan([], cas_results=[])

        self.assertEqual(marked, [])
        self.assertEqual(update_calls, [])

    def test_select_only_processing_not_queued(self):
        """老 QUEUED 视为排队不误杀：SELECT 候选只查 PROCESSING。"""
        status_enum = _module().GridImageTaskStatus
        marked, mock_query, _ = self._run_scan([], cas_results=[])

        sql, params = mock_query.call_args.args
        self.assertIn("status = %s", sql)
        self.assertNotIn("status IN", sql)
        self.assertEqual(params[0], status_enum.PROCESSING)
        self.assertNotIn(status_enum.QUEUED, params)
        self.assertEqual(marked, [])


class TestIsItemGeneratingStaleSelfHeal(unittest.TestCase):
    """is_item_generating：心跳冻结的 PROCESSING 先 CAS 自愈（TIMEOUT）再放行；
    老 QUEUED 视为排队不误杀；CAS 未命中重读后按真实状态放行/拒绝。"""

    def setUp(self):
        # 必须通过 cron_task_manager 模块自己的引用打补丁：兄弟测试会 reload
        # model.grid_image_tasks（模块双身份），按本文件导入路径打补丁可能打不到
        # cron 实际使用的类对象上。
        import script_writer_core.cron_task_manager as cron_module

        self.cron_module = cron_module
        self.manager = cron_module.TaskManager.__new__(cron_module.TaskManager)
        self._cas_calls = []
        self._file_status = []

    def _patch(self, task, cas_result=True, reread_task=None):
        model_cls = self.cron_module.GridImageTasksModel
        original_get = model_cls.get_by_task_key
        original_cas = model_cls.mark_stale_task_if_frozen
        original_sync = self.manager._update_task_status_file

        # get_by_task_key 第一次返回快照任务；CAS 失败后的重读返回 reread_task
        get_results = [task, reread_task if reread_task is not None else task]
        model_cls.get_by_task_key = lambda *a, **k: (
            get_results.pop(0) if len(get_results) > 1 else get_results[0]
        )
        model_cls.mark_stale_task_if_frozen = (
            lambda **kwargs: self._cas_calls.append(kwargs) or cas_result
        )
        self.manager._update_task_status_file = (
            lambda *a, **k: self._file_status.append((a, k))
        )
        self._restore = lambda: (
            setattr(model_cls, "get_by_task_key", original_get),
            setattr(model_cls, "mark_stale_task_if_frozen", original_cas),
            setattr(self.manager, "_update_task_status_file", original_sync),
        )

    def tearDown(self):
        self._restore()

    def test_fresh_processing_task_still_generating(self):
        fresh = _task(_module().GridImageTaskStatus.PROCESSING, datetime.now())
        self._patch(fresh)
        self.assertTrue(self.manager.is_item_generating(2, "309门前", "1"))
        self.assertEqual(self._cas_calls, [])
        self.assertEqual(self._file_status, [])

    def test_stale_processing_task_self_heals_and_allows_resubmit(self):
        frozen = datetime.now() - timedelta(seconds=GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS + 60)
        stale = _task(_module().GridImageTaskStatus.PROCESSING, frozen, try_count=7)
        self._patch(stale, cas_result=True)
        self.assertFalse(self.manager.is_item_generating(2, "309门前", "1"))
        # 复用同一单行 CAS helper，快照参数原样传入
        self.assertEqual(len(self._cas_calls), 1)
        cas_kwargs = self._cas_calls[0]
        self.assertEqual(cas_kwargs["task_key"], "2_309门前")
        self.assertEqual(cas_kwargs["expected_updated_at"], frozen)
        self.assertEqual(cas_kwargs["expected_try_count"], 7)
        self.assertEqual(cas_kwargs["stale_seconds"], GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS)
        self.assertEqual(len(self._file_status), 1)

    def test_stale_cas_miss_terminal_allows_resubmit(self):
        """CAS 未命中且重读已终态：放行重新提交。"""
        status_enum = _module().GridImageTaskStatus
        frozen = datetime.now() - timedelta(seconds=GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS + 60)
        stale = _task(status_enum.PROCESSING, frozen)
        terminal = _task(status_enum.COMPLETED, datetime.now())
        self._patch(stale, cas_result=False, reread_task=terminal)
        self.assertFalse(self.manager.is_item_generating(2, "309门前", "1"))
        self.assertEqual(len(self._cas_calls), 1)
        self.assertEqual(self._file_status, [])  # CAS 未命中不做任何联动

    def test_stale_cas_miss_still_active_rejects_resubmit(self):
        """CAS 未命中但重读仍活跃（刚被其他进程心跳刷新）：拒绝重复提交。"""
        status_enum = _module().GridImageTaskStatus
        frozen = datetime.now() - timedelta(seconds=GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS + 60)
        stale = _task(status_enum.PROCESSING, frozen)
        refreshed = _task(status_enum.PROCESSING, datetime.now(), try_count=8)
        self._patch(stale, cas_result=False, reread_task=refreshed)
        self.assertTrue(self.manager.is_item_generating(2, "309门前", "1"))
        self.assertEqual(len(self._cas_calls), 1)
        self.assertEqual(self._file_status, [])

    def test_terminal_task_not_generating(self):
        done = _task(_module().GridImageTaskStatus.COMPLETED, datetime.now() - timedelta(days=1))
        self._patch(done)
        self.assertFalse(self.manager.is_item_generating(2, "309门前", "1"))
        self.assertEqual(self._cas_calls, [])

    def test_stale_queued_task_not_killed(self):
        """老 QUEUED 视为排队不误杀：直接视为生成中，不做 CAS、不写状态文件。"""
        frozen = datetime.now() - timedelta(seconds=GridConfig.STALE_PROCESSING_TIMEOUT_SECONDS + 60)
        self._patch(_task(_module().GridImageTaskStatus.QUEUED, frozen))
        self.assertTrue(self.manager.is_item_generating(2, "309门前", "1"))
        self.assertEqual(self._cas_calls, [])
        self.assertEqual(self._file_status, [])

    def test_missing_updated_at_never_stale(self):
        task = _task(_module().GridImageTaskStatus.PROCESSING, None)
        self._patch(task)
        self.assertTrue(self.manager.is_item_generating(2, "309门前", "1"))
        self.assertEqual(self._cas_calls, [])


if __name__ == '__main__':
    unittest.main()
