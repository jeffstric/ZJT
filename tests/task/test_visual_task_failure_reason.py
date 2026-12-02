"""
visual_task 失败原因归一化单元测试

依赖 stub 全部通过 tests/base/test_isolation.py 官方工具安装：
- with 块内即使 import 中断，离开时也必然恢复 sys.modules 与父包属性；
- purged_modules 保证 stub 绑定版 task.visual_task 不会驻留，
  后续测试重新 import 时按真实依赖加载。
"""
import unittest
from unittest.mock import MagicMock

from tests.base.test_isolation import module_stub, purged_modules, stub_modules

_runninghub_slot_mock = MagicMock()
_runninghub_slot_mock.SOURCE_TASK = 'task'

with purged_modules('task.visual_task'), stub_modules({
    'model': module_stub(
        'model',
        TasksModel=MagicMock(),
        AIToolsModel=MagicMock(),
        RunningHubSlotsModel=MagicMock(),
    ),
    'model.runninghub_slots': module_stub(
        'model.runninghub_slots',
        RunningHubSlot=_runninghub_slot_mock,
    ),
    'model.ai_tool_pipeline_steps': module_stub(
        'model.ai_tool_pipeline_steps',
        PipelineStepStatus=MagicMock(),
        PipelineStage=MagicMock(),
        PipelineStepType=MagicMock(),
        PipelineStepModel=MagicMock(),
    ),
    'model.ai_tools_log': module_stub(
        'model.ai_tools_log',
        AIToolsLogModel=MagicMock(),
        AIToolsLogEvent=MagicMock(),
    ),
    'config.constant': module_stub(
        'config.constant',
        TASK_COMPUTING_POWER={},
        TASK_TYPE_GENERATE_VIDEO='generate_video',
        AI_TOOL_STATUS_PENDING=0,
        AI_TOOL_STATUS_PROCESSING=1,
        AI_TOOL_STATUS_COMPLETED=2,
        AI_TOOL_STATUS_FAILED=-1,
        AI_TOOL_STATUS_SYNC_QUEUED=3,
        AI_TOOL_STATUS_WAITING_PARAM_PREPARE=4,
        AI_TOOL_STATUS_WAITING_BEFORE_FINISH=5,
        AI_TOOL_STATUS_DOWNLOADING=6,
        AI_TOOL_STATUS_CANCELLED=-2,
        AI_TOOL_CANCELLABLE_STATUSES=(0, 3, 4),
        AI_TOOL_ACTIVE_STATUSES=(0, 1, 3, 4, 5, 6),
        # tasks 表非终态集合（visual_task 顶层引用；补齐调度状态时做 CAS 前置条件）
        TASK_STATUS_ACTIVE_STATUSES=(0, 1, 3, 4, 5),
        TASK_STATUS_QUEUED=0,
        TASK_STATUS_PROCESSING=1,
        TASK_STATUS_COMPLETED=2,
        TASK_STATUS_FAILED=-1,
        TASK_STATUS_SYNC_QUEUED=3,
        TASK_STATUS_WAITING_PARAM_PREPARE=4,
        TASK_STATUS_WAITING_BEFORE_FINISH=5,
        TASK_STATUS_CANCELLED=-2,
        RUNNINGHUB_TASK_TYPES=[],
        RUNNINGHUB_UPSTREAM_CONGEST_RETRY_DELAY_DEFAULT=30,
        VIDEO_TASK_RETRY_DELAY_MAX_SECONDS=96,
        # AIGC 烧录超时（visual_task 顶层引用，本测试不涉烧录流程，给真实值即可）
        AIGC_EXPLICIT_BURN_TIMEOUT_SECONDS=600,
        # f668 孤儿宽限：0 = 禁用（本测试只关注失败原因归一化，不涉及孤儿恢复）
        get_sync_orphan_grace_seconds=MagicMock(return_value=0),
    ),
    'config.config_util': module_stub(
        'config.config_util',
        get_dynamic_config_value=MagicMock(return_value=False),
    ),
    # AIGC 显式标识烧录（visual_task 落盘后调用）：真实模块依赖 config 常量全量清单，mock 掉
    'utils.aigc_explicit_marker': module_stub(
        'utils.aigc_explicit_marker',
        maybe_burn_generated_media=MagicMock(),
        await_explicit_burn=MagicMock(),
    ),
    'perseids_server.client': module_stub(
        'perseids_server.client',
        make_perseids_request=MagicMock(),
    ),
}):
    from task.visual_task import _normalize_failure_reason, _resolve_submit_failure_reason


class TestNormalizeFailureReason(unittest.TestCase):
    """测试外部 API 返回的失败原因可安全写入数据库"""

    def test_dict_error_uses_message_text(self):
        reason = {
            'code': 'task_failed',
            'message': '任务处理异常崩溃: Redis timeout'
        }

        self.assertEqual(
            _normalize_failure_reason(reason),
            '任务处理异常崩溃: Redis timeout'
        )

    def test_dict_without_message_serializes_to_json(self):
        reason = {'code': 'task_failed', 'detail': {'phase': 'query'}}

        self.assertEqual(
            _normalize_failure_reason(reason),
            '{"code": "task_failed", "detail": {"phase": "query"}}'
        )

    def test_none_uses_default_message(self):
        self.assertEqual(_normalize_failure_reason(None), '任务失败')


class TestResolveSubmitFailureReason(unittest.TestCase):
    """提交失败原因计算：SYSTEM 归类不得屏蔽内容审核违规信息"""

    def test_user_error_keeps_original(self):
        self.assertEqual(
            _resolve_submit_failure_reason('普通用户错误', 'USER'),
            '普通用户错误'
        )

    def test_system_error_shielded_by_default(self):
        self.assertEqual(
            _resolve_submit_failure_reason('Redis connection timeout', 'SYSTEM'),
            '服务异常，请联系技术支持'
        )

    def test_system_moderation_error_keeps_original(self):
        error = (
            'Your request was rejected by the safety system. '
            'safety_violations=[sexual]. (request id: xxx)'
        )
        self.assertEqual(
            _resolve_submit_failure_reason(error, 'SYSTEM'),
            error
        )

    def test_system_friendly_message_kept(self):
        error = '内容审核未通过：提示词包含敏感/违禁内容，请修改提示词后重试'
        self.assertEqual(
            _resolve_submit_failure_reason(error, 'SYSTEM'),
            error
        )

    def test_none_error_shielded(self):
        self.assertEqual(
            _resolve_submit_failure_reason(None, 'SYSTEM'),
            '服务异常，请联系技术支持'
        )

    def test_system_error_detail_moderation_rewritten(self):
        """error 被兜底成"服务异常"但 error_detail 命中参考视频版权 → 透出可操作文案。

        火山 Seedance 对输入参考视频的版权拦截以 HTTP 400 返回，驱动把响应体
        放进 error_detail；若只看 error，用户与 Agent 只会看到"服务异常"。
        """
        detail = (
            "400 Client Error: Bad Request for url: "
            "https://tp-api.chinadatapay.com:8000/v1/video/tasks"
            " | 响应体: {'code': 'upstream_InputVideoSensitiveContentDetected.PolicyViolation', "
            "'message': \"status_code=400, The request failed because the input video "
            "'content[3]' may be related to copyright restrictions.\"}"
        )
        reason = _resolve_submit_failure_reason(
            '服务异常，请联系技术支持', 'SYSTEM', detail
        )
        self.assertIn('参考视频', reason)
        self.assertIn('版权', reason)

    def test_system_error_non_moderation_detail_keeps_generic(self):
        self.assertEqual(
            _resolve_submit_failure_reason(
                '服务异常，请联系技术支持', 'SYSTEM', 'model_not_found: foo'
            ),
            '服务异常，请联系技术支持'
        )

    def test_user_error_with_detail_keeps_error(self):
        self.assertEqual(
            _resolve_submit_failure_reason('参数错误', 'USER', '任意详情'),
            '参数错误'
        )


if __name__ == '__main__':
    unittest.main()
