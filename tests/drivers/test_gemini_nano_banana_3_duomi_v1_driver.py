import unittest
from unittest.mock import MagicMock, patch

from tests.base.submit_delivery_helpers import SubmitNotDeliveredTests
from tests.base.test_isolation import stub_modules

with stub_modules({'utils.sentry_util': MagicMock()}):
    from task.visual_drivers.gemini_nano_banana_3_duomi_v1_driver import (
        GeminiNanoBanana3DuomiV1Driver,
    )

from config.constant import DRIVER_IMPLEMENTATION_MAPPING
from config.unified_config import (
    DriverImplementation,
    DriverImplementationId,
    DriverKey,
    TaskTypeId,
    UnifiedConfigRegistry,
    validate_configs,
)


def _create_driver():
    key_map = {
        ('duomi', 'token'): 'test-duomi-token',
        ('timeout', 'request_timeout'): 30,
    }
    with patch(
        'task.visual_drivers.gemini_duomi_v1_driver.get_dynamic_config_value',
        side_effect=lambda *keys, default=None: key_map.get(keys, default),
    ), patch('task.visual_drivers.gemini_duomi_v1_driver.get_config', return_value={}):
        return GeminiNanoBanana3DuomiV1Driver()


def _make_ai_tool(**overrides):
    values = {
        'id': 3002,
        'type': TaskTypeId.NANO_BANANA_3_IMAGE,
        'prompt': '生成一张产品宣传图',
        'image_path': 'https://example.com/first.jpg,https://example.com/second.jpg',
        'ratio': '16:9',
        'image_size': '4K',
    }
    values.update(overrides)
    return MagicMock(**values)


class TestGeminiNanoBanana3DuomiDriver(unittest.TestCase):
    def test_driver_identity_and_official_create_request(self):
        """驱动身份与官方建图请求参数"""
        driver = _create_driver()
        self.assertEqual(driver.driver_name, 'gemini_nano_banana_3_duomi_v1')
        self.assertEqual(driver.driver_type, TaskTypeId.NANO_BANANA_3_IMAGE)

        with patch.object(driver, 'ensure_public_urls', side_effect=lambda urls: urls):
            request = driver.build_create_request(_make_ai_tool())

        self.assertEqual(request['method'], 'POST')
        self.assertEqual(request['url'], 'https://duomiapi.com/api/gemini/nano-banana-edit')
        self.assertEqual(request['headers']['Authorization'], 'test-duomi-token')
        self.assertEqual(request['json'], {
            'model': 'gemini-nano-banana-3',
            'prompt': '生成一张产品宣传图',
            'aspect_ratio': '16:9',
            'image_urls': [
                'https://example.com/first.jpg',
                'https://example.com/second.jpg',
            ],
            'image_size': '4K',
        })

    def test_text_to_image_uses_official_default_size(self):
        """文生图未指定尺寸时使用官方默认值"""
        driver = _create_driver()
        request = driver.build_create_request(_make_ai_tool(image_path=None, image_size=None))
        self.assertIsNone(request['json']['image_urls'])
        self.assertEqual(request['json']['image_size'], '1K')

    def test_submit_uses_model_and_returns_project_id(self):
        """提交使用 nano-banana-3 模型并返回上游任务 ID"""
        driver = _create_driver()
        with patch.object(driver, 'ensure_public_urls', side_effect=lambda urls: urls), patch.object(
            driver,
            '_request',
            return_value={'code': 200, 'msg': 'success', 'data': {'task_id': 'banana-3-task'}},
        ) as request:
            result = driver.submit_task(_make_ai_tool())

        self.assertTrue(result['success'])
        self.assertEqual(result['project_id'], 'banana-3-task')
        self.assertEqual(request.call_args.kwargs['json']['model'], 'gemini-nano-banana-3')

    def test_status_query_and_result_mapping(self):
        """状态查询地址与成功结果映射"""
        driver = _create_driver()
        query = driver.build_check_query('banana-3-task')
        self.assertEqual(query['method'], 'GET')
        self.assertEqual(query['url'], 'https://duomiapi.com/api/gemini/nano-banana/banana-3-task')

        with patch.object(driver, '_request', return_value={
            'code': 200,
            'data': {
                'state': 'succeeded',
                'data': {'images': [{'url': 'https://example.com/result.png'}]},
            },
        }):
            result = driver.check_status('banana-3-task')
        self.assertEqual(result, {
            'status': 'SUCCESS',
            'result_url': 'https://example.com/result.png',
        })

    def test_processing_and_error_states_match_banana_protocol(self):
        """处理中与失败状态符合 Banana 协议"""
        driver = _create_driver()
        with patch.object(driver, '_request', return_value={
            'code': 200, 'data': {'state': 'processing'},
        }):
            self.assertEqual(driver.check_status('task')['status'], 'RUNNING')

        with patch.object(driver, '_request', return_value={
            'code': 200, 'data': {'state': 'error', 'msg': '内容违规'},
        }):
            result = driver.check_status('task')
        self.assertEqual(result['status'], 'FAILED')
        self.assertEqual(result['error'], '内容违规')


class TestGeminiNanoBanana3Configuration(unittest.TestCase):
    def test_task_implementation_and_flat_official_pricing(self):
        task = UnifiedConfigRegistry.get_by_id(TaskTypeId.NANO_BANANA_3_IMAGE)
        implementation = UnifiedConfigRegistry.get_implementation(
            DriverImplementation.GEMINI_NANO_BANANA_3_DUOMI_V1
        )

        self.assertEqual(TaskTypeId.NANO_BANANA_3_IMAGE, 62)
        self.assertEqual(DriverImplementationId.GEMINI_NANO_BANANA_3_DUOMI_V1, 144)
        self.assertEqual(task.key, 'gemini-nano-banana-3')
        self.assertEqual(task.implementations, [DriverImplementation.GEMINI_NANO_BANANA_3_DUOMI_V1])
        self.assertEqual(task.supported_sizes, ['1K', '2K', '4K'])
        self.assertEqual(task.power_modifiers, [])
        self.assertEqual(task.computing_power, 3)
        for size in task.supported_sizes:
            self.assertEqual(task.get_computing_power(context={'resolution': size}), 3)
        self.assertEqual(implementation.default_computing_power, 3)
        self.assertEqual(implementation.required_config_keys, ['duomi.token'])
        self.assertEqual(
            DRIVER_IMPLEMENTATION_MAPPING[DriverKey.NANO_BANANA_3_IMAGE_EDIT],
            DriverImplementation.GEMINI_NANO_BANANA_3_DUOMI_V1,
        )
        self.assertEqual(validate_configs(), [])


class TestGeminiNanoBanana3SubmitNotDelivered(SubmitNotDeliveredTests, unittest.TestCase):
    """提交阶段「请求未送达」的声明：submit_task 继承自 gemini_duomi_v1_driver，随父类一并接入"""

    def setUp(self):
        self.driver = _create_driver()
        self.ai_tool = _make_ai_tool()
        # _request 会被替换成直接抛异常，请求参数不影响判定，这里不走真实的请求构建
        self.driver.build_create_request = lambda ai_tool: {
            'url': 'https://duomiapi.com/api/gemini/nano-banana-edit', 'method': 'POST',
        }


if __name__ == '__main__':
    unittest.main()
