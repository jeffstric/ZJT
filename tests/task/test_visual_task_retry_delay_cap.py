"""
visual_task 退避封顶单元测试

依赖替身由 tests/base/visual_task_stubs.py 提供。
"""
import unittest

from tests.base.visual_task_stubs import stubbed_visual_task, visual_task_stub_table

with stubbed_visual_task(visual_task_stub_table()) as visual_task:
    calculate_next_retry_delay = visual_task.calculate_next_retry_delay


class TestRetryDelayCap(unittest.TestCase):
    """退避斜坡 3*2^(n-1) 保持不变，封顶 96 秒"""

    def test_ramp_preserved(self):
        self.assertEqual(calculate_next_retry_delay(1), 3)
        self.assertEqual(calculate_next_retry_delay(2), 6)
        self.assertEqual(calculate_next_retry_delay(3), 12)
        self.assertEqual(calculate_next_retry_delay(4), 24)
        self.assertEqual(calculate_next_retry_delay(5), 48)

    def test_capped_at_96(self):
        # 斜坡第 6 次恰好到 96，之后不再增长（旧封顶 360 时代第 7 次为 192）
        self.assertEqual(calculate_next_retry_delay(6), 96)
        self.assertEqual(calculate_next_retry_delay(7), 96)
        self.assertEqual(calculate_next_retry_delay(20), 96)
        self.assertEqual(calculate_next_retry_delay(100), 96)

    def test_real_constant_value(self):
        # 真实常量（不经 stub）：防止误改回 360 级别
        from config.constant import VIDEO_TASK_RETRY_DELAY_MAX_SECONDS
        self.assertEqual(VIDEO_TASK_RETRY_DELAY_MAX_SECONDS, 96)


if __name__ == '__main__':
    unittest.main()
