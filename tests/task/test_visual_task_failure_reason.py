"""
visual_task 失败原因归一化单元测试

依赖替身由 tests/base/visual_task_stubs.py 提供，内容审核使用真实规则。
"""
import unittest

from tests.base.visual_task_stubs import stubbed_visual_task, visual_task_stub_table

with stubbed_visual_task(visual_task_stub_table()) as visual_task:
    _normalize_failure_reason = visual_task._normalize_failure_reason
    _resolve_submit_failure_reason = visual_task._resolve_submit_failure_reason
    _resolve_poll_failure_reason = visual_task._resolve_poll_failure_reason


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

    def test_happywan_data_inspection_includes_reason_and_codes(self):
        raw = (
            '{"name": "DataInspectionFailed", "code": 400, '
            '"message": "Green net check rejected image (input)", '
            '"internal_name": "DataInspectionError"}'
        )
        expected = (
            '内容审核未通过：参考图片包含敏感内容，请更换参考图后重试'
            '（错误码：DataInspectionFailed / 400）'
        )
        self.assertEqual(_normalize_failure_reason(raw), expected)

    def test_happywan_data_inspection_dict_includes_reason_and_codes(self):
        reason = {
            'name': 'DataInspectionFailed',
            'code': 400,
            'message': 'Green net check rejected image (input)',
            'internal_name': 'DataInspectionError',
        }
        self.assertEqual(
            _normalize_failure_reason(reason),
            '内容审核未通过：参考图片包含敏感内容，请更换参考图后重试'
            '（错误码：DataInspectionFailed / 400）'
        )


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


class TestResolvePollFailureReason(unittest.TestCase):
    """轮询失败同样不能丢掉 error_detail 中的审核原因。"""

    def test_system_moderation_detail_rewritten(self):
        detail = (
            "400 Client Error | 上游响应: {\"error\": {"
            "\"code\": \"sensitive_words_detected\", "
            "\"message\": \"Your input contains content restricted by our safety guidelines.\"}}"
        )
        reason = _resolve_poll_failure_reason(
            '服务异常，请联系技术支持', 'SYSTEM', detail
        )
        self.assertIn('内容审核未通过', reason)

    def test_non_moderation_system_error_unchanged(self):
        self.assertEqual(
            _resolve_poll_failure_reason(
                'GPU worker failed', 'SYSTEM', 'InternalError: CUDA failure'
            ),
            'GPU worker failed'
        )

    def test_user_error_not_overridden_by_detail(self):
        self.assertEqual(
            _resolve_poll_failure_reason('任务已取消', 'USER', 'sensitive_words_detected'),
            '任务已取消'
        )


if __name__ == '__main__':
    unittest.main()
