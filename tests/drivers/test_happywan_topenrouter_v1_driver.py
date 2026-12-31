import unittest
from unittest.mock import MagicMock, patch

from tests.base.test_isolation import stub_modules

with stub_modules({
    'utils.sentry_util': MagicMock(),
    'utils.image_upload_utils': MagicMock(),
    'api.media': MagicMock(),
}):
    from task.visual_drivers.happywan_topenrouter_v1_driver import (
        HappyWanPrimeTopenrouterR2VV1Driver,
        HappyWanPrimeTopenrouterT2VV1Driver,
        HappyWanPrimeTopenrouterV1Driver,
        HappyWanTopenrouterR2VV1Driver,
        HappyWanTopenrouterT2VV1Driver,
        HappyWanTopenrouterV1Driver,
    )

from config.constant import DRIVER_IMPLEMENTATION_MAPPING, TOPENROUTER_API_BASE_URL
from config.constants_registry import build_constants_response
from config.unified_config import (
    DriverImplementation,
    DriverImplementationId,
    DriverKey,
    HappyWanTopenrouterConfig,
    IMPLEMENTATION_FROM_ID,
    IMPLEMENTATION_TO_ID,
    TaskTypeId,
    UnifiedConfigRegistry,
    validate_configs,
)


DRIVER_CASES = [
    (HappyWanTopenrouterV1Driver, 'happywan', 'i2v', 59, 'happywan_topenrouter_v1'),
    (HappyWanTopenrouterR2VV1Driver, 'happywan', 'r2v', 60, 'happywan_topenrouter_r2v_v1'),
    (HappyWanTopenrouterT2VV1Driver, 'happywan', 't2v', 61, 'happywan_topenrouter_t2v_v1'),
    (HappyWanPrimeTopenrouterV1Driver, 'happywan-prime', 'i2v', 63, 'happywan_prime_topenrouter_v1'),
    (HappyWanPrimeTopenrouterR2VV1Driver, 'happywan-prime', 'r2v', 64, 'happywan_prime_topenrouter_r2v_v1'),
    (HappyWanPrimeTopenrouterT2VV1Driver, 'happywan-prime', 't2v', 65, 'happywan_prime_topenrouter_t2v_v1'),
]


def _create_driver(cls=HappyWanTopenrouterV1Driver):
    key_map = {
        ('topenrouter', 'api_key'): 'test-topenrouter-key',
        ('topenrouter', 'base_url'): TOPENROUTER_API_BASE_URL,
    }
    with patch(
        'task.visual_drivers.happywan_topenrouter_v1_driver.get_dynamic_config_value',
        side_effect=lambda *keys, default=None: key_map.get(keys, default),
    ), patch(
        'task.visual_drivers.wan3_dashscope_v1_driver.get_dynamic_config_value',
        return_value=30,
    ), patch('task.visual_drivers.wan3_dashscope_v1_driver.get_config', return_value={}):
        return cls()


def _make_ai_tool(**overrides):
    values = {
        'id': 3001,
        'prompt': '固定镜头拍摄海边清晨',
        'image_path': None,
        'reference_images': None,
        'audio_path': None,
        'video_path': None,
        'extra_config': None,
        'duration': 5,
        'ratio': '16:9',
    }
    values.update(overrides)
    return MagicMock(**values)


class TestHappyWanTopenrouterDriver(unittest.TestCase):
    def test_standard_and_prime_driver_identities(self):
        for cls, model, mode, task_id, driver_name in DRIVER_CASES:
            with self.subTest(driver=driver_name):
                driver = _create_driver(cls)
                self.assertEqual(driver.MODEL, model)
                self.assertEqual(driver.TASK_MODE, mode)
                self.assertEqual(driver.driver_type, task_id)
                self.assertEqual(driver.driver_name, driver_name)
                self.assertEqual(driver._base_url, TOPENROUTER_API_BASE_URL)

    def test_t2v_request_uses_gateway_protocol_without_dashscope_header(self):
        driver = _create_driver(HappyWanPrimeTopenrouterT2VV1Driver)
        result = driver.build_create_request(_make_ai_tool(
            duration=6,
            ratio='21:9',
            extra_config={'video_resolution': '720P', 'audio': False},
        ))
        self.assertEqual(
            result['url'],
            f'{TOPENROUTER_API_BASE_URL}/api/v1/services/aigc/video-generation/video-synthesis',
        )
        self.assertEqual(result['json']['model'], 'happywan-prime')
        self.assertEqual(result['json']['input'], {'prompt': '固定镜头拍摄海边清晨'})
        self.assertEqual(result['json']['parameters']['duration'], 6)
        self.assertEqual(result['json']['parameters']['ratio'], '21:9')
        self.assertEqual(result['json']['parameters']['resolution'], '720P')
        self.assertFalse(result['json']['parameters']['audio'])
        self.assertEqual(result['headers']['Authorization'], 'Bearer test-topenrouter-key')
        self.assertNotIn('X-DashScope-Async', result['headers'])

    def test_i2v_request_preserves_first_and_last_frames(self):
        driver = _create_driver()
        ai_tool = _make_ai_tool(image_path='https://example.com/first.jpg,https://example.com/last.jpg')
        with patch.object(driver, '_upload_media_to_cdn', side_effect=lambda urls, _label: urls):
            result = driver.build_create_request(ai_tool)
        self.assertEqual(result['json']['model'], 'happywan')
        self.assertEqual(result['json']['input']['media'], [
            {'type': 'first_frame', 'url': 'https://example.com/first.jpg'},
            {'type': 'last_frame', 'url': 'https://example.com/last.jpg'},
        ])

    def test_r2v_request_preserves_reference_media(self):
        driver = _create_driver(HappyWanPrimeTopenrouterR2VV1Driver)
        ai_tool = _make_ai_tool(
            image_path='https://example.com/reference.jpg',
            video_path='https://example.com/reference.mp4',
            audio_path='https://example.com/reference.mp3',
        )
        with patch.object(driver, '_upload_media_to_cdn', side_effect=lambda urls, _label: urls), \
             patch.object(driver, '_sum_video_durations', return_value=4):
            result = driver.build_create_request(ai_tool)
        self.assertEqual(result['json']['model'], 'happywan-prime')
        self.assertEqual(result['json']['parameters']['reference_task_type'], 'reference')
        self.assertEqual([item['type'] for item in result['json']['input']['media']], [
            'reference_image', 'reference_video', 'reference_audio',
        ])

    def test_submit_and_check_status_use_documented_task_id_and_url(self):
        driver = _create_driver(HappyWanTopenrouterT2VV1Driver)
        with patch.object(driver, '_request', return_value={
            'output': {'task_id': 'task_example_01', 'task_status': 'PENDING'},
        }) as mock_request:
            submitted = driver.submit_task(_make_ai_tool())
        self.assertTrue(submitted['success'])
        self.assertEqual(submitted['project_id'], 'task_example_01')
        self.assertNotIn('X-DashScope-Async', mock_request.call_args.kwargs['headers'])

        with patch.object(driver, '_request', return_value={
            'output': {
                'task_id': 'task_example_01',
                'task_status': 'SUCCEEDED',
                'video_url': 'https://media.example.com/results/video.mp4',
            },
        }) as mock_request:
            status = driver.check_status('task_example_01')
        self.assertEqual(status, {
            'status': 'SUCCESS',
            'result_url': 'https://media.example.com/results/video.mp4',
        })
        self.assertEqual(
            mock_request.call_args.kwargs['url'],
            f'{TOPENROUTER_API_BASE_URL}/api/v1/tasks/task_example_01',
        )

    def test_check_status_maps_processing_and_terminal_failures(self):
        driver = _create_driver()
        cases = [
            ({'output': {'task_status': 'PENDING'}}, 'RUNNING'),
            ({'output': {'task_status': 'RUNNING'}}, 'RUNNING'),
            ({'output': {'task_status': 'FAILED', 'code': 'InvalidParameter', 'message': '参数错误'}}, 'FAILED'),
            ({'output': {'task_status': 'CANCELED'}}, 'FAILED'),
            ({'output': {'task_status': 'UNKNOWN'}}, 'FAILED'),
        ]
        for response, expected in cases:
            with self.subTest(response=response), patch.object(driver, '_request', return_value=response):
                self.assertEqual(driver.check_status('task_example_01')['status'], expected)


class TestHappyWanTopenrouterRegistration(unittest.TestCase):
    def test_tasks_mapping_ids_and_constant_reference(self):
        cases = [
            (TaskTypeId.HAPPYWAN_IMAGE_TO_VIDEO, DriverKey.HAPPYWAN_IMAGE_TO_VIDEO,
             DriverImplementation.HAPPYWAN_TOPENROUTER_V1, 159, 'HappyWan'),
            (TaskTypeId.HAPPYWAN_REFERENCE_TO_VIDEO, DriverKey.HAPPYWAN_REFERENCE_TO_VIDEO,
             DriverImplementation.HAPPYWAN_TOPENROUTER_R2V_V1, 160, 'HappyWan'),
            (TaskTypeId.HAPPYWAN_TEXT_TO_VIDEO, DriverKey.HAPPYWAN_TEXT_TO_VIDEO,
             DriverImplementation.HAPPYWAN_TOPENROUTER_T2V_V1, 161, 'HappyWan'),
            (TaskTypeId.HAPPYWAN_PRIME_IMAGE_TO_VIDEO, DriverKey.HAPPYWAN_PRIME_IMAGE_TO_VIDEO,
             DriverImplementation.HAPPYWAN_PRIME_TOPENROUTER_V1, 162, 'HappyWan Prime'),
            (TaskTypeId.HAPPYWAN_PRIME_REFERENCE_TO_VIDEO, DriverKey.HAPPYWAN_PRIME_REFERENCE_TO_VIDEO,
             DriverImplementation.HAPPYWAN_PRIME_TOPENROUTER_R2V_V1, 163, 'HappyWan Prime'),
            (TaskTypeId.HAPPYWAN_PRIME_TEXT_TO_VIDEO, DriverKey.HAPPYWAN_PRIME_TEXT_TO_VIDEO,
             DriverImplementation.HAPPYWAN_PRIME_TOPENROUTER_T2V_V1, 164, 'HappyWan Prime'),
        ]
        for task_id, driver_key, implementation, implementation_id, model_name in cases:
            with self.subTest(implementation=implementation):
                task = UnifiedConfigRegistry.get_by_id(task_id)
                impl_config = UnifiedConfigRegistry.get_implementation(implementation)
                self.assertEqual(task.model_name, model_name)
                self.assertIn(implementation, task.implementations)
                self.assertIn(implementation, DRIVER_IMPLEMENTATION_MAPPING[driver_key])
                self.assertEqual(impl_config.display_name, 'TopenRouter')
                self.assertEqual(impl_config.required_config_keys, ['topenrouter.api_key'])
                self.assertEqual(IMPLEMENTATION_TO_ID[implementation], implementation_id)
                self.assertEqual(IMPLEMENTATION_FROM_ID[implementation_id], implementation)

        self.assertEqual(DriverImplementationId.HAPPYWAN_TOPENROUTER_V1, 159)
        self.assertEqual(DriverImplementationId.HAPPYWAN_PRIME_TOPENROUTER_T2V_V1, 164)
        self.assertEqual(validate_configs(), [])

        constants = build_constants_response()
        unified_group = next(group for group in constants['groups'] if group['group_id'] == 'config_unified')
        classes = {item['class_name']: item for item in unified_group['classes']}
        self.assertIn('HappyWanTopenrouterConfig', classes)
        protocol_members = {member['name'] for member in classes['HappyWanTopenrouterConfig']['members']}
        self.assertEqual(protocol_members, {
            'MODEL_STANDARD', 'MODEL_PRIME', 'CREATE_TASK_PATH', 'TASKS_PATH',
        })
        self.assertEqual(HappyWanTopenrouterConfig.MODEL_STANDARD, 'happywan')
        self.assertEqual(HappyWanTopenrouterConfig.MODEL_PRIME, 'happywan-prime')
        mapping_entries = constants['mappings'][0]['entries']
        for _, _, implementation, implementation_id, _ in cases:
            self.assertIn({'name': implementation, 'id': implementation_id, 'label': ''}, mapping_entries)

    def test_factory_registration(self):
        from task.visual_drivers.driver_factory import VideoDriverFactory, register_all_drivers
        register_all_drivers()
        for cls, _, _, _, driver_name in DRIVER_CASES:
            with self.subTest(driver=driver_name):
                self.assertIs(VideoDriverFactory._registered_drivers[driver_name], cls)


if __name__ == '__main__':
    unittest.main()
