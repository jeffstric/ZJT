import unittest
from unittest.mock import MagicMock, patch

from tests.base.test_isolation import stub_modules

with stub_modules({
    'utils.sentry_util': MagicMock(),
    'utils.image_upload_utils': MagicMock(),
    'api.media': MagicMock(),
}):
    from task.visual_drivers.happywan_dashscope_v1_driver import (
        HappyWanDashscopeR2VV1Driver,
        HappyWanDashscopeT2VV1Driver,
        HappyWanDashscopeV1Driver,
        HappyWanPrimeDashscopeR2VV1Driver,
        HappyWanPrimeDashscopeT2VV1Driver,
        HappyWanPrimeDashscopeV1Driver,
    )

from config.constant import DRIVER_IMPLEMENTATION_MAPPING
from config.model_catalog import get_model_family
from config.unified_config import (
    DriverImplementation,
    DriverImplementationId,
    DriverKey,
    TaskTypeId,
    UnifiedConfigRegistry,
    validate_configs,
)


def _create_driver(cls=HappyWanDashscopeV1Driver):
    key_map = {
        ('llm', 'qwen', 'api_key'): 'test-api-key',
        ('wan3', 'workspace_id'): 'test-workspace',
        ('wan3', 'endpoint_region'): 'cn-beijing',
        ('timeout', 'request_timeout'): 30,
    }
    with patch(
        'task.visual_drivers.wan3_dashscope_v1_driver.get_dynamic_config_value',
        side_effect=lambda *keys, default=None: key_map.get(keys, default),
    ), patch('task.visual_drivers.wan3_dashscope_v1_driver.get_config', return_value={}):
        return cls()


def _make_ai_tool(**overrides):
    values = {
        'id': 3001,
        'prompt': '测试提示词',
        'image_path': 'https://example.com/first.jpg',
        'reference_images': None,
        'audio_path': None,
        'video_path': None,
        'extra_config': None,
        'duration': 5,
        'ratio': 'adaptive',
    }
    values.update(overrides)
    return MagicMock(**values)


class TestHappyWanDriver(unittest.TestCase):
    def test_standard_and_prime_driver_identities(self):
        cases = [
            (HappyWanDashscopeV1Driver, 'happywan', 'i2v', 59, 'happywan_dashscope_v1'),
            (HappyWanDashscopeR2VV1Driver, 'happywan', 'r2v', 60, 'happywan_dashscope_r2v_v1'),
            (HappyWanDashscopeT2VV1Driver, 'happywan', 't2v', 61, 'happywan_dashscope_t2v_v1'),
            (HappyWanPrimeDashscopeV1Driver, 'happywan-prime', 'i2v', 63, 'happywan_prime_dashscope_v1'),
            (HappyWanPrimeDashscopeR2VV1Driver, 'happywan-prime', 'r2v', 64, 'happywan_prime_dashscope_r2v_v1'),
            (HappyWanPrimeDashscopeT2VV1Driver, 'happywan-prime', 't2v', 65, 'happywan_prime_dashscope_t2v_v1'),
        ]
        for cls, model, mode, task_id, driver_name in cases:
            with self.subTest(driver=driver_name):
                driver = _create_driver(cls)
                self.assertEqual(driver.MODEL, model)
                self.assertEqual(driver.TASK_MODE, mode)
                self.assertEqual(driver.driver_type, task_id)
                self.assertEqual(driver.driver_name, driver_name)
                self.assertEqual(
                    driver._base_url,
                    'https://test-workspace.cn-beijing.maas.aliyuncs.com/api/v1',
                )

    def test_t2v_request_uses_happywan_official_parameters(self):
        driver = _create_driver(HappyWanPrimeDashscopeT2VV1Driver)
        ai_tool = _make_ai_tool(
            image_path=None,
            ratio='21:9',
            duration=45,
            extra_config={
                'video_resolution': '720P',
                'audio': False,
                'return_last_frame': True,
                'output_format': 'mov',
                'prompt_extend': True,
                'seed': 42,
            },
        )
        result = driver.build_create_request(ai_tool)
        payload = result['json']
        self.assertEqual(payload['model'], 'happywan-prime')
        self.assertEqual(payload['input'], {'prompt': '测试提示词'})
        self.assertEqual(payload['parameters']['reference_task_type'], 'auto')
        self.assertEqual(payload['parameters']['resolution'], '720P')
        self.assertEqual(payload['parameters']['ratio'], '21:9')
        self.assertEqual(payload['parameters']['duration'], 45)
        self.assertFalse(payload['parameters']['audio'])
        self.assertTrue(payload['parameters']['return_last_frame'])
        self.assertEqual(payload['parameters']['output_format'], 'mov')
        self.assertNotIn('prompt_extend', payload['parameters'])
        self.assertNotIn('seed', payload['parameters'])
        self.assertEqual(result['headers']['X-DashScope-Async'], 'enable')

    def test_i2v_request_supports_first_and_last_frame(self):
        driver = _create_driver()
        ai_tool = _make_ai_tool(image_path='https://example.com/first.jpg,https://example.com/last.jpg')
        with patch.object(driver, '_upload_media_to_cdn', side_effect=lambda urls, _label: urls):
            result = driver.build_create_request(ai_tool)
        self.assertEqual(
            result['json']['input']['media'],
            [
                {'type': 'first_frame', 'url': 'https://example.com/first.jpg'},
                {'type': 'last_frame', 'url': 'https://example.com/last.jpg'},
            ],
        )
        self.assertEqual(result['json']['parameters']['reference_task_type'], 'auto')

    def test_r2v_request_applies_official_media_limits(self):
        driver = _create_driver(HappyWanDashscopeR2VV1Driver)
        ai_tool = _make_ai_tool(
            image_path=','.join(f'https://example.com/{index}.jpg' for index in range(51)),
            video_path=','.join(f'https://example.com/{index}.mp4' for index in range(11)),
            audio_path=','.join(f'https://example.com/{index}.mp3' for index in range(11)),
        )
        with patch.object(driver, '_upload_media_to_cdn', side_effect=lambda urls, _label: urls), \
             patch.object(driver, '_sum_video_durations', return_value=20):
            result = driver.build_create_request(ai_tool)
        media = result['json']['input']['media']
        self.assertEqual(sum(item['type'] == 'reference_image' for item in media), 50)
        self.assertEqual(sum(item['type'] == 'reference_video' for item in media), 10)
        self.assertEqual(sum(item['type'] == 'reference_audio' for item in media), 10)
        self.assertEqual(result['json']['parameters']['reference_task_type'], 'reference')

    def test_r2v_rejects_reference_media_over_45_seconds(self):
        driver = _create_driver(HappyWanDashscopeR2VV1Driver)
        ai_tool = _make_ai_tool(image_path=None, video_path='https://example.com/input.mp4')
        with patch.object(driver, '_sum_video_durations', return_value=46):
            result = driver.build_create_request(ai_tool)
        self.assertFalse(result['success'])
        self.assertEqual(result['error_type'], 'USER')
        self.assertIn('45秒', result['error'])

    def test_submit_t2v_uses_task_mode_instead_of_wan3_type(self):
        driver = _create_driver(HappyWanDashscopeT2VV1Driver)
        ai_tool = _make_ai_tool(image_path=None)
        with patch.object(driver, '_request', return_value={
            'output': {'task_id': 'happywan-task-id', 'task_status': 'PENDING'},
        }):
            result = driver.submit_task(ai_tool)
        self.assertTrue(result['success'])
        self.assertEqual(result['project_id'], 'happywan-task-id')

    def test_duration_outside_official_range_falls_back_to_default(self):
        driver = _create_driver()
        self.assertEqual(driver._resolve_duration(_make_ai_tool(duration=46)), 5)
        self.assertEqual(driver._resolve_duration(_make_ai_tool(duration=45)), 45)


class TestHappyWanConfiguration(unittest.TestCase):
    def test_standard_and_prime_are_independent_model_tasks(self):
        cases = [
            (
                TaskTypeId.HAPPYWAN_IMAGE_TO_VIDEO,
                DriverKey.HAPPYWAN_IMAGE_TO_VIDEO,
                DriverImplementation.HAPPYWAN_DASHSCOPE_V1,
                DriverImplementation.HAPPYWAN_TOPENROUTER_V1,
                'HappyWan',
            ),
            (
                TaskTypeId.HAPPYWAN_REFERENCE_TO_VIDEO,
                DriverKey.HAPPYWAN_REFERENCE_TO_VIDEO,
                DriverImplementation.HAPPYWAN_DASHSCOPE_R2V_V1,
                DriverImplementation.HAPPYWAN_TOPENROUTER_R2V_V1,
                'HappyWan',
            ),
            (
                TaskTypeId.HAPPYWAN_TEXT_TO_VIDEO,
                DriverKey.HAPPYWAN_TEXT_TO_VIDEO,
                DriverImplementation.HAPPYWAN_DASHSCOPE_T2V_V1,
                DriverImplementation.HAPPYWAN_TOPENROUTER_T2V_V1,
                'HappyWan',
            ),
            (
                TaskTypeId.HAPPYWAN_PRIME_IMAGE_TO_VIDEO,
                DriverKey.HAPPYWAN_PRIME_IMAGE_TO_VIDEO,
                DriverImplementation.HAPPYWAN_PRIME_DASHSCOPE_V1,
                DriverImplementation.HAPPYWAN_PRIME_TOPENROUTER_V1,
                'HappyWan Prime',
            ),
            (
                TaskTypeId.HAPPYWAN_PRIME_REFERENCE_TO_VIDEO,
                DriverKey.HAPPYWAN_PRIME_REFERENCE_TO_VIDEO,
                DriverImplementation.HAPPYWAN_PRIME_DASHSCOPE_R2V_V1,
                DriverImplementation.HAPPYWAN_PRIME_TOPENROUTER_R2V_V1,
                'HappyWan Prime',
            ),
            (
                TaskTypeId.HAPPYWAN_PRIME_TEXT_TO_VIDEO,
                DriverKey.HAPPYWAN_PRIME_TEXT_TO_VIDEO,
                DriverImplementation.HAPPYWAN_PRIME_DASHSCOPE_T2V_V1,
                DriverImplementation.HAPPYWAN_PRIME_TOPENROUTER_T2V_V1,
                'HappyWan Prime',
            ),
        ]
        mounted = []
        for task_id, driver_key, implementation, topenrouter_implementation, model_name in cases:
            with self.subTest(driver_key=driver_key):
                task = UnifiedConfigRegistry.get_by_id(task_id)
                self.assertEqual(task.driver_name, driver_key)
                self.assertEqual(task.model_name, model_name)
                self.assertEqual(task.implementations, [implementation, topenrouter_implementation])
                self.assertEqual(
                    DRIVER_IMPLEMENTATION_MAPPING[driver_key],
                    [implementation, topenrouter_implementation],
                )
                self.assertIsNotNone(UnifiedConfigRegistry.get_implementation(implementation))
                self.assertIn(45, task.supported_durations)
                mounted.extend(task.implementations)

        self.assertEqual(len(mounted), len(set(mounted)))
        self.assertEqual(DriverImplementationId.HAPPYWAN_DASHSCOPE_V1, 138)
        self.assertEqual(DriverImplementationId.HAPPYWAN_PRIME_DASHSCOPE_T2V_V1, 143)
        self.assertEqual(get_model_family('happywan_i2v'), 'HappyWan')
        self.assertEqual(get_model_family('happywan_prime_i2v'), 'HappyWan Prime')
        self.assertEqual(validate_configs(), [])


if __name__ == '__main__':
    unittest.main()
