"""
Grok 多米供应商 v1 版本驱动单元测试
纯单元测试，不依赖数据库，使用 mock 替代所有外部依赖

目前只覆盖提交阶段「请求未送达」的声明。驱动其余行为暂无单测。
"""
import unittest
from unittest.mock import MagicMock, patch

from tests.base.submit_delivery_helpers import SubmitNotDeliveredTests
from tests.base.test_isolation import stub_modules

with stub_modules({'utils.sentry_util': MagicMock()}):
    from task.visual_drivers.grok_duomi_v1_driver import GrokDuomiV1Driver


def _create_driver():
    key_map = {
        ('duomi', 'token'): 'test-duomi-token',
        ('timeout', 'request_timeout'): 30,
    }
    with patch(
        'task.visual_drivers.grok_duomi_v1_driver.get_dynamic_config_value',
        side_effect=lambda *keys, default=None: key_map.get(keys, default),
    ), patch('task.visual_drivers.grok_duomi_v1_driver.get_config', return_value={}):
        return GrokDuomiV1Driver()


def _make_ai_tool(**overrides):
    values = {
        'id': 3003,
        'prompt': '一只猫在草地上奔跑',
        'image_path': 'https://example.com/first.jpg',
        'ratio': '16:9',
        'duration': 10,
    }
    values.update(overrides)
    return MagicMock(**values)


class TestGrokDuomiSubmitNotDelivered(SubmitNotDeliveredTests, unittest.TestCase):
    """提交阶段「请求未送达」的声明：调度器据此快速判失败并允许切换实现方"""

    def setUp(self):
        self.driver = _create_driver()
        self.ai_tool = _make_ai_tool()
        # _request 会被替换成直接抛异常，请求参数不影响判定，这里不走真实的请求构建
        self.driver.build_create_request = lambda ai_tool: {
            'url': 'https://duomiapi.com/v1/video/generate', 'method': 'POST',
        }


if __name__ == '__main__':
    unittest.main()
