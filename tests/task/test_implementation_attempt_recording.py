"""
visual_task 首次实现方 attempt 写入逻辑单元测试。

覆盖：画布创建时已预写 implementation 时，仍应写入 attempt_number=1；
已有 attempt（重试路径）时不重复写入。
"""
import asyncio
import unittest
from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock

from config.unified_config import DriverImplementationId
from tests.base.test_isolation import module_stub
from tests.base.visual_task_stubs import stubbed_visual_task, visual_task_stub_table


class TestImplementationAttemptRecording(unittest.TestCase):
    """_submit_new_task 首次 attempt 写入条件"""

    def setUp(self):
        stubs = visual_task_stub_table()
        self.AttemptModel = MagicMock()
        self.unified = module_stub(
            'config.unified_config',
            DriverImplementationId=DriverImplementationId,
            UnifiedConfigRegistry=MagicMock(),
            get_implementation_id=MagicMock(return_value=17),
            get_implementation_name=MagicMock(return_value='ltx2.3_runninghub_v1'),
            is_runninghub_task=MagicMock(return_value=False),
        )
        self.unified.UnifiedConfigRegistry.get_implementation.return_value = MagicMock(sync_mode=False)

        pipeline = MagicMock()
        pipeline.get_pending_steps.return_value = []
        stubs.update({
            'config.unified_config': self.unified,
            'model.implementation_attempts': module_stub(
                'model.implementation_attempts',
                ImplementationAttemptModel=self.AttemptModel,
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

        driver = MagicMock(driver_name='ltx2.3_runninghub_v1')
        driver.submit_task = AsyncMock(return_value={'success': True, 'project_id': 'proj-ltx-1'})
        factory = stubs['task.visual_drivers'].VideoDriverFactory
        factory.create_driver_by_implementation_result.return_value = (driver, None)
        factory.create_driver_by_type_result.return_value = (driver, None)
        factory.probe_input_compatibility.return_value = (True, None)
        factory.resolve_implementation_for_user.return_value = ('ltx2.3_runninghub_v1', None)
        stubs['model'].AIToolsModel.transition_status.return_value = 1

        stack = ExitStack()
        self.addCleanup(stack.close)
        self.visual_task = stack.enter_context(stubbed_visual_task(stubs))

    def _make_ai_tool(self, *, implementation=17):
        tool = MagicMock()
        tool.id = 9001
        tool.type = 20
        tool.user_id = 42
        tool.implementation = implementation
        tool.prompt = 'test'
        tool.image_path = None
        tool.ratio = '9:16'
        tool.duration = 5
        tool.extra_config = None
        tool.reference_images = None
        tool.audio_path = None
        tool.video_path = None
        tool.project_id = None
        tool.status = 0
        tool.message = None
        return tool

    def _run_submit(self, ai_tool):
        return asyncio.run(self.visual_task._submit_new_task(ai_tool))

    def test_create_attempt_when_implementation_preset(self):
        """画布预写 implementation 后，首次 submit 仍应 create attempt#1"""
        self.AttemptModel.get_attempted_implementations.return_value = set()
        self.AttemptModel.create.return_value = 1

        result = self._run_submit(self._make_ai_tool(implementation=17))

        self.assertEqual(result, self.visual_task.PROCESS_RESULT_IN_FLIGHT)
        self.AttemptModel.get_attempted_implementations.assert_called_with(9001)
        self.AttemptModel.create.assert_called_once()
        call_kwargs = self.AttemptModel.create.call_args.kwargs
        self.assertEqual(call_kwargs['ai_tool_id'], 9001)
        self.assertEqual(call_kwargs['implementation'], 17)
        self.assertEqual(call_kwargs['attempt_number'], 1)
        self.assertEqual(call_kwargs['status'], 0)

    def test_skip_create_when_attempts_already_exist(self):
        """重试路径已有 attempt 时，不再 create attempt#1"""
        self.AttemptModel.get_attempted_implementations.return_value = {17}

        result = self._run_submit(self._make_ai_tool(implementation=17))

        self.assertEqual(result, self.visual_task.PROCESS_RESULT_IN_FLIGHT)
        self.AttemptModel.get_attempted_implementations.assert_called_with(9001)
        self.AttemptModel.create.assert_not_called()

    def test_create_attempt_when_implementation_zero(self):
        """implementation=0 时按用户偏好解析后仍写 attempt#1"""
        self.AttemptModel.get_attempted_implementations.return_value = set()
        self.AttemptModel.create.return_value = 1
        self.unified.get_implementation_name.return_value = 'unknown'

        result = self._run_submit(self._make_ai_tool(implementation=0))

        self.assertEqual(result, self.visual_task.PROCESS_RESULT_IN_FLIGHT)
        self.AttemptModel.create.assert_called_once()
        call_kwargs = self.AttemptModel.create.call_args.kwargs
        self.assertEqual(call_kwargs['attempt_number'], 1)
        self.assertEqual(call_kwargs['implementation'], 17)


if __name__ == '__main__':
    unittest.main()
