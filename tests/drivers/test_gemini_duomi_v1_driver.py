"""
Gemini 多米供应商 v1 版本驱动单元测试
纯单元测试，不依赖数据库，使用 mock 替代所有外部依赖

目前只覆盖提交阶段「请求未送达」的声明（gemini_duomi_v1_driver 的这个提交方法同时被
gemini_nano_banana_3_duomi_v1_driver 继承）。驱动其余行为暂无单测。
"""
import unittest
from unittest.mock import MagicMock, patch

from tests.base.submit_delivery_helpers import SubmitNotDeliveredTests
from tests.base.test_isolation import stub_modules

with stub_modules({'utils.sentry_util': MagicMock()}):
    from task.visual_drivers.gemini_duomi_v1_driver import GeminiDuomiV1Driver


def _create_driver():
    key_map = {
        ('duomi', 'token'): 'test-duomi-token',
        ('timeout', 'request_timeout'): 30,
    }
    with patch(
        'task.visual_drivers.gemini_duomi_v1_driver.get_dynamic_config_value',
        side_effect=lambda *keys, default=None: key_map.get(keys, default),
    ), patch('task.visual_drivers.gemini_duomi_v1_driver.get_config', return_value={}):
        return GeminiDuomiV1Driver()


def _make_ai_tool(**overrides):
    values = {
        'id': 3001,
        'prompt': '生成一张产品宣传图',
        'image_path': 'https://example.com/first.jpg',
        'ratio': '16:9',
        'image_size': '1K',
    }
    values.update(overrides)
    return MagicMock(**values)


class TestGeminiDuomiSubmitNotDelivered(SubmitNotDeliveredTests, unittest.TestCase):
    """提交阶段「请求未送达」的声明：调度器据此快速判失败并允许切换实现方"""

    def setUp(self):
        self.driver = _create_driver()
        self.ai_tool = _make_ai_tool()
        # _request 会被替换成直接抛异常，请求参数不影响判定，这里不走真实的请求构建
        self.driver.build_create_request = lambda ai_tool: {
            'url': 'https://duomiapi.com/api/gemini/edit', 'method': 'POST',
        }


if __name__ == '__main__':
    unittest.main()
