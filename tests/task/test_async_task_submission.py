"""
AsyncTaskSubmission 纯逻辑单元测试

测试重试延迟、driver 查找和提交成功后的状态转换。

只 mock model.database（不 mock model 包和 config.unified_config），
避免跨测试污染。
"""
import importlib
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

# 保存原始模块引用，防止污染后续测试
_saved_model_database = sys.modules.get('model.database')

# 只 mock database 层，不 mock model 包本身
sys.modules['model.database'] = MagicMock()

# 如果模块已被加载（可能被其他测试用不同 mock 加载过），reload
for _mod in [
    'model.ai_tool_pipeline_steps', 'model.ai_tools', 'model.async_tasks',
    'model.runninghub_slots',
    'task.async_task_submission',
]:
    if _mod in sys.modules:
        importlib.reload(sys.modules[_mod])

import task.async_task_submission as submission
from task.async_task_submission import (
    _calculate_retry_delay,
    _get_driver_class,
    _submit_task_with_retry,
)
from config.unified_config import AsyncTaskImplementationId

# 恢复 model.database，防止污染后续测试
if _saved_model_database is not None:
    sys.modules['model.database'] = _saved_model_database
else:
    sys.modules.pop('model.database', None)

_MAX_RETRIES = 5
_NO_SLOT_CONFIG = SimpleNamespace(need_runninghub_slot=False)


def _task(**overrides):
    """无槽位实现方的待提交任务。"""
    defaults = dict(
        id=1578,
        implementation=AsyncTaskImplementationId.VOXCPM_AUDIO,
        external_task_id=None,
        retry_count=0,
        max_retries=_MAX_RETRIES,
        get_params_dict=lambda: {
            'style_prompt': '低沉浑厚', 'text': '大家好',
            'character_id': 42, 'world_id': 'w1',
        },
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


class _SignatureDriver:
    """带真实签名的驱动：只收 style_prompt / text，用来验证参数过滤。"""

    def __init__(self, result):
        self._result = result
        self.received = None

    async def submit_task(self, style_prompt, text):
        self.received = {'style_prompt': style_prompt, 'text': text}
        return self._result


class _Context:
    """无槽位提交路径的公共 patch：关 mock、拦写库。"""

    def __init__(self, driver):
        self.patches = [
            patch('task.mock_interceptor.is_mock_enabled', return_value=False),
            patch.object(submission, '_get_driver_class', return_value=lambda: driver),
            patch.object(submission, 'get_async_task_config', return_value=_NO_SLOT_CONFIG),
            patch.object(submission.AsyncTasksModel, 'mark_submitted', create=True),
            patch.object(submission.AsyncTasksModel, 'schedule_retry', create=True),
            patch.object(submission.AsyncTasksModel, 'update_status', create=True),
        ]
        self.mark_submitted = self.schedule_retry = self.update_status = None

    def __enter__(self):
        started = [item.__enter__() for item in self.patches]
        self.mark_submitted, self.schedule_retry, self.update_status = started[3:]
        return self

    def __exit__(self, *exc):
        for item in reversed(self.patches):
            item.__exit__(*exc)
        return False


class TestCalculateRetryDelay(unittest.TestCase):
    """测试 _calculate_retry_delay() 的指数退避逻辑"""

    def test_retry_count_0_returns_30(self):
        """第 0 次重试返回 30 秒"""
        self.assertEqual(_calculate_retry_delay(0), 30)

    def test_retry_count_1_returns_60(self):
        """第 1 次重试返回 60 秒"""
        self.assertEqual(_calculate_retry_delay(1), 60)

    def test_retry_count_2_returns_120(self):
        """第 2 次重试返回 120 秒"""
        self.assertEqual(_calculate_retry_delay(2), 120)

    def test_retry_count_3_returns_300(self):
        """第 3 次重试返回 300 秒"""
        self.assertEqual(_calculate_retry_delay(3), 300)

    def test_retry_count_4_returns_300(self):
        """第 4 次重试返回 300 秒（base_delays 的最后一个值）"""
        self.assertEqual(_calculate_retry_delay(4), 300)

    def test_retry_count_exceeds_returns_300(self):
        """超过 base_delays 长度时返回默认值 300 秒"""
        self.assertEqual(_calculate_retry_delay(10), 300)

    def test_retry_count_negative_returns_300(self):
        """负数索引访问 base_delays[-1]，Python 返回最后一个元素 300"""
        self.assertEqual(_calculate_retry_delay(-1), 300)


class TestGetDriverClass(unittest.TestCase):
    """测试 _get_driver_class() 的实现查找逻辑"""

    def test_unknown_impl_returns_none(self):
        """未知的 implementation id 返回 None"""
        result = _get_driver_class(999)
        self.assertIsNone(result)

    def test_none_impl_returns_none(self):
        """None 作为 impl_id 返回 None"""
        result = _get_driver_class(None)
        self.assertIsNone(result)

    def test_zero_impl_returns_none(self):
        """0 作为 impl_id 返回 None（不在 DRIVER_MAP 中）"""
        result = _get_driver_class(0)
        self.assertIsNone(result)

    def test_voxcpm_audio_resolves_driver_class(self):
        """VoxCPM2 实现方登记在提交侧 DRIVER_MAP（字符串路径，延迟导入）"""
        driver_class = _get_driver_class(AsyncTaskImplementationId.VOXCPM_AUDIO)
        self.assertEqual(driver_class.__name__, 'VoxCpm2AudioDriver')


class TestSubmitTaskWithRetry(unittest.IsolatedAsyncioTestCase):
    """测试后台提交成功后的状态转换。"""

    async def test_success_marks_task_submitted_atomically(self):
        """成功提交后不能只更新 external_task_id 而继续留在重试队列。"""
        driver = SimpleNamespace(
            submit_task=AsyncMock(
                return_value={'success': True, 'project_id': 'rh-project-123'}
            )
        )
        task = SimpleNamespace(
            id=1578,
            implementation=next(iter(submission.DRIVER_MAP)),
            external_task_id=None,
            retry_count=1,
            get_params_dict=lambda: {'text': 'test'},
        )

        with patch('task.mock_interceptor.is_mock_enabled', return_value=False), \
                patch.object(submission, '_get_driver_class', return_value=lambda: driver), \
                patch.object(
                    submission,
                    'get_async_task_config',
                    return_value=SimpleNamespace(need_runninghub_slot=False),
                ), \
                patch.object(
                    submission.AsyncTasksModel,
                    'mark_submitted',
                    create=True,
                ) as mark_submitted, \
                patch.object(
                    submission.AsyncTasksModel,
                    'update_external_task_id',
                    create=True,
                ) as update_external_task_id:
            result = await _submit_task_with_retry(task)

        self.assertTrue(result['success'])
        mark_submitted.assert_called_once_with(task.id, 'rh-project-123', result_data=None)
        update_external_task_id.assert_not_called()


class TestNoSlotSubmission(unittest.IsolatedAsyncioTestCase):
    """无槽位实现方（VoxCPM2）的提交：参数过滤、结果存档与重试语义。"""

    async def test_only_submit_task_params_are_forwarded(self):
        """params 里的 character_id / world_id 是后处理用的，不能透传给驱动签名。"""
        driver = _SignatureDriver({'success': True, 'project_id': 'voxcpm_a'})
        task = _task()

        with _Context(driver) as ctx:
            result = await _submit_task_with_retry(task)

        self.assertTrue(result['success'])
        self.assertEqual(driver.received, {'style_prompt': '低沉浑厚', 'text': '大家好'})
        ctx.mark_submitted.assert_called_once_with(
            task.id, 'voxcpm_a', result_data=None
        )

    async def test_result_data_is_persisted_with_submission(self):
        """驱动回传的 X-Seed 等结果数据随提交一并落库。"""
        result_data = {'seed': 123, 'generation_mode': 'design'}
        driver = _SignatureDriver(
            {'success': True, 'project_id': 'voxcpm_a', 'result_data': result_data}
        )

        with _Context(driver) as ctx:
            await _submit_task_with_retry(_task())

        ctx.mark_submitted.assert_called_once_with(
            1578, 'voxcpm_a', result_data=result_data
        )
        ctx.update_status.assert_not_called()

    async def test_retryable_failure_stays_queued_with_backoff(self):
        """503 冷启动等瞬时故障：不判 FAILED，安排指数退避重试。"""
        driver = _SignatureDriver({'success': False, 'error': '服务暂不可用', 'retry': True})
        task = _task(retry_count=2)

        with _Context(driver) as ctx:
            result = await _submit_task_with_retry(task)

        self.assertFalse(result['success'])
        ctx.schedule_retry.assert_called_once_with(task.id, _calculate_retry_delay(2))
        ctx.update_status.assert_not_called()
        ctx.mark_submitted.assert_not_called()

    async def test_retry_exhausted_marks_failed_with_last_error(self):
        """重试次数用尽：标记 FAILED 并保留最后一次的真实错误。"""
        driver = _SignatureDriver({'success': False, 'error': '服务暂不可用', 'retry': True})
        task = _task(retry_count=_MAX_RETRIES - 1)

        with _Context(driver) as ctx:
            await _submit_task_with_retry(task)

        ctx.schedule_retry.assert_not_called()
        ctx.update_status.assert_called_once_with(
            record_id=task.id, status=submission.AsyncTaskStatus.FAILED, error_message='服务暂不可用'
        )

    async def test_non_retryable_failure_marks_failed(self):
        """不可重试的失败（401/400）：立即 FAILED，不进重试队列。"""
        driver = _SignatureDriver({'success': False, 'error': '鉴权失败', 'retry': False})

        with _Context(driver) as ctx:
            await _submit_task_with_retry(_task())

        ctx.schedule_retry.assert_not_called()
        ctx.update_status.assert_called_once_with(
            record_id=1578, status=submission.AsyncTaskStatus.FAILED, error_message='鉴权失败'
        )


class TestMockShortCircuit(unittest.IsolatedAsyncioTestCase):
    """E2E 挡板：参考音频入口走 create_and_schedule，提交处必须短路。"""

    async def test_mock_enabled_skips_submit_and_marks_mock_project(self):
        """挡板开启时不真实提交（驱动 submit_task 不被调用），直接写入 mock project_id。"""
        task = _task()
        driver = SimpleNamespace(submit_task=AsyncMock())

        with patch('task.mock_interceptor.is_mock_enabled', return_value=True), \
                patch.object(submission, '_get_driver_class', return_value=lambda: driver), \
                patch.object(submission.AsyncTasksModel, 'mark_submitted', create=True) as mark_submitted:
            result = await _submit_task_with_retry(task)

        driver.submit_task.assert_not_called()
        self.assertTrue(result['success'])
        self.assertTrue(result['mock'])
        self.assertTrue(result['project_id'].startswith('mock_task_'))
        mark_submitted.assert_called_once_with(task.id, result['project_id'])

    async def test_mock_enabled_unknown_implementation_still_reports_error(self):
        """短路排在驱动解析之后：未登记的实现方不会在挡板下变成永远 PROCESSING 的僵尸任务。"""
        with patch('task.mock_interceptor.is_mock_enabled', return_value=True), \
                patch.object(submission.AsyncTasksModel, 'mark_submitted', create=True) as mark_submitted:
            result = await _submit_task_with_retry(_task(implementation=9999))

        self.assertFalse(result['success'])
        mark_submitted.assert_not_called()


if __name__ == '__main__':
    unittest.main()
