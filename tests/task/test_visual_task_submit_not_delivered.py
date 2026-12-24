"""
提交阶段「请求未送达上游」失败的快速判失败（2026-12-20 生产 DNS 故障修复）。

背景：提交时 DNS 解析不了供应商域名，请求根本没发出，单次提交 0.13s 即失败。但驱动
把它归为「网络异常，可重试」，调度器对这类失败复用 try_count / max_retry_count=30 的
调度轮次预算（退避封顶 96s ≈ 41 分钟，本意是给「已提交、等结果」的轮询用的），
79 个任务各空等 43 分钟才判失败，期间同一角色组合的重新提交一直被去重保护拒绝。

修复：驱动明确声明 request_sent=False（建连阶段就失败）时，在 tasks.submit_retry_count
单独计数，连续达到 task_queue.submit_retry_count（默认 3）即走 _handle_task_failure
并允许切换实现方。

本文件锁住：
1. 计数与 try_count 分开，按 (task_type, task_id) 定位调度行，带活跃状态前置条件；
2. 未达上限：照常退避重试（与修复前行为一致），不进入失败处理；
3. 达到上限：按明确失败收口，且 allow_implementation_retry=True；
4. 驱动未声明 / 声明「可能已送达」：完全保持旧行为——读超时这类上游可能已受理，
   跨供应商重提会重复生成、重复扣费。
"""
import asyncio
import unittest
import unittest.mock
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from pymysql.err import OperationalError

from config.unified_config import DriverImplementationId
from tests.base.test_isolation import module_stub
from tests.base.visual_task_stubs import stubbed_visual_task, visual_task_stub_table

TASK_ID = 9001
SCHEDULER_ROW_ID = 7301
NETWORK_ERROR_RESULT = {
    "success": False,
    "error": "网络连接异常，请稍后重试",
    "error_type": "USER",
    "retry": True,
}


def _network_error_result(**extra):
    return {**NETWORK_ERROR_RESULT, **extra}


class _SubmitNotDeliveredHarness(unittest.TestCase):
    """搭好能跑通 _submit_new_task 的最小环境。"""

    submit_limit = 3

    def setUp(self):
        stubs = visual_task_stub_table()
        self.stubs = stubs
        self.tasks_model = stubs['model'].TasksModel
        self.scheduler_row = SimpleNamespace(id=SCHEDULER_ROW_ID, submit_retry_count=0)
        self.tasks_model.get_by_type_and_task_id.return_value = self.scheduler_row
        self.tasks_model.get_by_task_id.return_value = self.scheduler_row
        self.tasks_model.update.return_value = 1

        # 只对提交失败上限返回 self.submit_limit，其余键（test_mode.enabled 等）走调用方的 default
        stubs['config.config_util'].get_dynamic_config_value = MagicMock(
            side_effect=lambda *keys, default=None: (
                self.submit_limit if keys == ("task_queue", "submit_retry_count") else default
            )
        )

        self.unified = module_stub(
            'config.unified_config',
            DriverImplementationId=DriverImplementationId,
            UnifiedConfigRegistry=MagicMock(),
            get_implementation_id=MagicMock(return_value=29),
            get_implementation_name=MagicMock(return_value='duomi_gpt_image_v1'),
            is_runninghub_task=MagicMock(return_value=False),
        )
        self.unified.UnifiedConfigRegistry.get_implementation.return_value = MagicMock(sync_mode=False)
        pipeline = MagicMock()
        pipeline.get_pending_steps.return_value = []
        stubs.update({
            'config.unified_config': self.unified,
            'model.implementation_attempts': module_stub(
                'model.implementation_attempts',
                ImplementationAttemptModel=MagicMock(),
            ),
            'task.pipeline_processor': module_stub(
                'task.pipeline_processor', PipelineProcessor=pipeline,
            ),
            'task.sync_task_executor': module_stub(
                'task.sync_task_executor', get_sync_task_executor=MagicMock(),
            ),
            'task.mock_interceptor': module_stub(
                'task.mock_interceptor',
                is_mock_enabled=MagicMock(return_value=False),
                visual_async_submit_result=MagicMock(),
            ),
            'task.runninghub_key_pool': module_stub(
                'task.runninghub_key_pool', RUNNINGHUB_GLOBAL_KEY_INDEX=0,
            ),
        })

        self.driver = MagicMock(driver_name='duomi_gpt_image_v1')
        self.driver.submit_task = AsyncMock(return_value=_network_error_result())
        factory = stubs['task.visual_drivers'].VideoDriverFactory
        factory.create_driver_by_implementation_result.return_value = (self.driver, None)
        factory.create_driver_by_type_result.return_value = (self.driver, None)
        factory.probe_input_compatibility.return_value = (True, None)
        factory.resolve_implementation_for_user.return_value = ('duomi_gpt_image_v1', None)
        stubs['model'].AIToolsModel.transition_status.return_value = 1

        stack = ExitStack()
        self.addCleanup(stack.close)
        self.visual_task = stack.enter_context(stubbed_visual_task(stubs))
        self.visual_task._handle_task_failure = MagicMock(
            return_value=self.visual_task.PROCESS_RESULT_FAILED
        )

    def _make_ai_tool(self):
        tool = MagicMock()
        tool.id = TASK_ID
        tool.type = 26
        tool.user_id = 42
        tool.implementation = 29
        tool.prompt = 'test'
        tool.image_path = None
        tool.ratio = '16:9'
        tool.duration = 5
        tool.extra_config = None
        tool.reference_images = None
        tool.audio_path = None
        tool.video_path = None
        tool.project_id = None
        tool.status = 0
        tool.message = None
        return tool

    def _run_submit(self, result):
        self.driver.submit_task = AsyncMock(return_value=result)
        return asyncio.run(self.visual_task._submit_new_task(self._make_ai_tool()))

    def _rolled_back_to_pending(self):
        """是否把抢占的 PROCESSING 回滚成 PENDING（即走了「稍后重试」而不是判失败）。"""
        self.stubs['model'].AIToolsModel.transition_status.assert_any_call(
            TASK_ID,
            [self.visual_task.AI_TOOL_STATUS_PROCESSING],
            self.visual_task.AI_TOOL_STATUS_PENDING,
        )

    def _assert_not_rolled_back_to_pending(self):
        self.assertNotIn(
            unittest.mock.call(
                TASK_ID,
                [self.visual_task.AI_TOOL_STATUS_PROCESSING],
                self.visual_task.AI_TOOL_STATUS_PENDING,
            ),
            self.stubs['model'].AIToolsModel.transition_status.call_args_list,
        )


class TestCountSubmitNotDelivered(_SubmitNotDeliveredHarness):
    """_count_submit_not_delivered：计数落库方式"""

    def test_increments_and_writes_with_active_status_guard(self):
        self.scheduler_row.submit_retry_count = 1

        count = self.visual_task._count_submit_not_delivered(TASK_ID)

        self.assertEqual(count, 2)
        self.tasks_model.update.assert_called_once_with(
            SCHEDULER_ROW_ID,
            submit_retry_count=2,
            expected_statuses=self.visual_task.TASK_STATUS_ACTIVE_STATUSES,
        )

    def test_locates_scheduler_row_by_type_and_task_id(self):
        """tasks 表混存多种业务行，task_id 数值可重合，只按 task_id 会撞号。"""
        self.visual_task._count_submit_not_delivered(TASK_ID)

        self.tasks_model.get_by_type_and_task_id.assert_called_once_with(
            self.visual_task.TASK_TYPE_GENERATE_VIDEO, TASK_ID
        )
        self.tasks_model.get_by_task_id.assert_not_called()

    def test_starts_from_zero_before_migration(self):
        """迁移前的库没有该列：getattr 取不到时从 0 起计。"""
        self.scheduler_row = SimpleNamespace(id=SCHEDULER_ROW_ID)
        self.tasks_model.get_by_type_and_task_id.return_value = self.scheduler_row

        count = self.visual_task._count_submit_not_delivered(TASK_ID)

        self.assertEqual(count, 1)

    def test_returns_none_when_scheduler_row_missing(self):
        self.tasks_model.get_by_type_and_task_id.return_value = None

        count = self.visual_task._count_submit_not_delivered(TASK_ID)

        self.assertIsNone(count)
        self.tasks_model.update.assert_not_called()

    def test_returns_none_when_row_no_longer_active(self):
        """调度行已被切换实现方/终态推进：CAS 未命中，不得当作已计数。"""
        self.scheduler_row.submit_retry_count = 2
        self.tasks_model.update.return_value = 0

        count = self.visual_task._count_submit_not_delivered(TASK_ID)

        self.assertIsNone(count)

    def test_returns_none_when_count_write_raises(self):
        """代码先于迁移生效（列不存在）等读写异常：计数不可用，而不是把异常抛给调用方。"""
        self.tasks_model.update.side_effect = OperationalError(
            1054, "Unknown column 'submit_retry_count' in 'field list'"
        )

        count = self.visual_task._count_submit_not_delivered(TASK_ID)

        self.assertIsNone(count)


class TestGetSubmitRetryCount(_SubmitNotDeliveredHarness):
    """_get_submit_retry_count：默认值与钳制"""

    def _config_value(self, raw):
        # visual_task 顶层已把 get_dynamic_config_value 绑定进自己的命名空间，
        # 改 stub 模块属性不影响它，必须直接替换被测模块上的引用。
        self.visual_task.get_dynamic_config_value = MagicMock(return_value=raw)

    def test_reads_configured_value(self):
        self._config_value("5")
        self.assertEqual(self.visual_task._get_submit_retry_count(), 5)

    def test_falls_back_to_default_on_invalid_value(self):
        self._config_value("abc")
        self.assertEqual(
            self.visual_task._get_submit_retry_count(),
            self.visual_task.TASK_SUBMIT_RETRY_COUNT_DEFAULT,
        )
        self._config_value(None)
        self.assertEqual(
            self.visual_task._get_submit_retry_count(),
            self.visual_task.TASK_SUBMIT_RETRY_COUNT_DEFAULT,
        )

    def test_clamps_out_of_range_value(self):
        self._config_value(0)
        self.assertEqual(self.visual_task._get_submit_retry_count(), self.visual_task.TASK_SUBMIT_RETRY_COUNT_MIN)
        self._config_value(999)
        self.assertEqual(self.visual_task._get_submit_retry_count(), self.visual_task.TASK_SUBMIT_RETRY_COUNT_MAX)


class TestSubmitNotDeliveredFastFail(_SubmitNotDeliveredHarness):
    """_submit_new_task 提交失败分支"""

    def test_below_limit_backs_off_without_failing(self):
        """第 1 次未送达：计数 +1、回滚 PENDING 退避重试，不进入失败处理。"""
        result = self._run_submit(_network_error_result(request_sent=False))

        self.assertFalse(result)
        self.tasks_model.update.assert_called_once_with(
            SCHEDULER_ROW_ID, submit_retry_count=1,
            expected_statuses=self.visual_task.TASK_STATUS_ACTIVE_STATUSES,
        )
        self._rolled_back_to_pending()
        self.visual_task._handle_task_failure.assert_not_called()

    def test_reaching_limit_fails_fast_and_allows_implementation_retry(self):
        """已连续失败 2 次，第 3 次仍未送达：立即按明确失败收口，允许切换实现方。"""
        self.scheduler_row.submit_retry_count = 2

        result = self._run_submit(_network_error_result(request_sent=False))

        self.assertEqual(result, self.visual_task.PROCESS_RESULT_FAILED)
        self.visual_task._handle_task_failure.assert_called_once()
        kwargs = self.visual_task._handle_task_failure.call_args.kwargs
        self.assertIs(kwargs['allow_implementation_retry'], True)
        self.assertEqual(kwargs['task_id'], TASK_ID)
        self.assertEqual(kwargs['ai_tool_type'], 26)
        self.assertEqual(kwargs['user_id'], 42)
        self.assertNotIn('project_id', kwargs)
        # 保留驱动给的面向用户文案，并说明已重试几次（用户/Agent 据此知道不是偶发抖动）
        self.assertTrue(kwargs['reason'].startswith(NETWORK_ERROR_RESULT['error']))
        self.assertIn('请求未能送达供应商，已连续失败 3 次', kwargs['reason'])
        # 不再回滚 PENDING 空等下一轮
        self._assert_not_rolled_back_to_pending()

    def test_driver_without_declaration_keeps_legacy_backoff(self):
        """驱动未声明 request_sent：无法判断是否送达，保持旧行为（退避重试，不计数不切换）。"""
        self.scheduler_row.submit_retry_count = 29

        result = self._run_submit(dict(NETWORK_ERROR_RESULT))

        self.assertFalse(result)
        self.tasks_model.get_by_type_and_task_id.assert_not_called()
        self.tasks_model.update.assert_not_called()
        self._rolled_back_to_pending()
        self.visual_task._handle_task_failure.assert_not_called()

    def test_driver_saying_request_sent_keeps_legacy_backoff(self):
        """驱动声明请求可能已发出（如读超时）：上游可能已受理，禁止按未送达判失败后切换。"""
        self.scheduler_row.submit_retry_count = 29

        result = self._run_submit(_network_error_result(request_sent=True))

        self.assertFalse(result)
        self.tasks_model.get_by_type_and_task_id.assert_not_called()
        self._rolled_back_to_pending()
        self.visual_task._handle_task_failure.assert_not_called()

    def test_uncountable_failure_keeps_legacy_backoff(self):
        """计数写不进去（调度行缺失/已被并发推进）：保守照常退避，不误判失败。"""
        self.scheduler_row.submit_retry_count = 2
        self.tasks_model.update.return_value = 0

        result = self._run_submit(_network_error_result(request_sent=False))

        self.assertFalse(result)
        self._rolled_back_to_pending()
        self.visual_task._handle_task_failure.assert_not_called()

    def test_count_column_missing_keeps_legacy_backoff(self):
        """计数列不存在（迁移未执行）：必须退回旧行为。

        否则异常会被 _submit_new_task 的兜底 except 当成「服务异常」，任务第一次
        建连失败就被判死——比修复前更糟。
        """
        self.tasks_model.update.side_effect = OperationalError(
            1054, "Unknown column 'submit_retry_count' in 'field list'"
        )

        result = self._run_submit(_network_error_result(request_sent=False))

        self.assertFalse(result)
        self._rolled_back_to_pending()
        self.visual_task._handle_task_failure.assert_not_called()

    def test_upstream_failed_log_records_request_sent(self):
        """任务时间线要能看出这次提交失败是否送达上游，便于事后归因。"""
        self._run_submit(_network_error_result(request_sent=False))

        log_model = self.stubs['model.ai_tools_log'].AIToolsLogModel
        event = self.stubs['model.ai_tools_log'].AIToolsLogEvent
        upstream_failed = [
            call for call in log_model.log.call_args_list
            if call.args[1] is event.UPSTREAM_FAILED
        ]
        self.assertEqual(len(upstream_failed), 1)
        self.assertIs(upstream_failed[0].kwargs['detail']['request_sent'], False)

    def test_non_network_failure_never_counts_as_not_delivered(self):
        """明确失败（retry=False）本就走失败处理，不参与未送达计数。"""
        result = self._run_submit({
            "success": False, "error": "参数错误", "error_type": "USER",
            "retry": False, "request_sent": False,
        })

        self.assertEqual(result, self.visual_task.PROCESS_RESULT_FAILED)
        self.tasks_model.get_by_type_and_task_id.assert_not_called()
        self.visual_task._handle_task_failure.assert_called_once()


if __name__ == '__main__':
    unittest.main()
