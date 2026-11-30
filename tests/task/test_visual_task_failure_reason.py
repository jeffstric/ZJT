"""
visual_task 失败原因归一化单元测试

依赖 stub 统一在 tests/base/visual_task_stubs.py 维护（visual_task 顶层导入面宽，
各测试自带 stub 表会随顶层新增导入陆续失修——2026-11-25 已收敛到共享表）：
- with 块内即使 import 中断，离开时也必然恢复 sys.modules 与父包属性；
- purged_modules 保证 stub 绑定版 task.visual_task 不会驻留，
  后续测试重新 import 时按真实依赖加载。
"""
import unittest

from tests.base.test_isolation import purged_modules, stub_modules
from tests.base.visual_task_stubs import visual_task_stub_table

with purged_modules('task.visual_task'), stub_modules(visual_task_stub_table()):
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
