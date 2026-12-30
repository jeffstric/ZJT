import asyncio
import json
import math
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from config.constant import DRIVER_IMPLEMENTATION_MAPPING, KLING_MULTI_REFERENCE_NO_FRAME_GUARD
from config.constants_registry import build_constants_response
from config.unified_config import (
    DriverImplementation,
    DriverImplementationId,
    DriverKey,
    TaskProvider,
    TaskTypeId,
    UnifiedConfigRegistry,
)
from model.ai_tool_pipeline_steps import PipelineStepType
from task.pipeline_drivers import PipelineDriverFactory
from task.pipeline_drivers.kling_prompt_optimize_driver import KlingPromptOptimizePipelineDriver
from task.pipeline_drivers.kling_prompt_optimize_util import (
    build_kling_fallback_prompt,
    build_kling_optimize_user_content,
    build_kling_prompt_context,
    kling_prompt_image_urls,
    validate_kling_optimized_prompt,
)
from task.visual_drivers.base_video_driver import ImageMode
from task.visual_drivers.exceptions import DriverConfigError
from task.visual_drivers.kling_4_5_preview_official_v1_driver import Kling45PreviewOfficialV1Driver


def create_driver(api_key='test_kling_key', base_url='https://api-singapore.klingai.com/'):
    config_values = {
        ('kling_official', 'api_key'): api_key,
        ('kling_official', 'base_url'): base_url,
        ('timeout', 'request_timeout'): 30,
    }
    with patch(
        'task.visual_drivers.kling_4_5_preview_official_v1_driver.get_dynamic_config_value',
        side_effect=lambda *keys, default=None: config_values.get(keys, default),
    ), patch(
        'task.visual_drivers.kling_4_5_preview_official_v1_driver.get_config',
        return_value={},
    ):
        driver = Kling45PreviewOfficialV1Driver()
    driver._send_alert = Mock()
    return driver


def create_tool(**overrides):
    values = {
        'id': 1001,
        'prompt': '一只猫穿过雨后的街道',
        'image_path': None,
        'reference_images': [],
        'extra_config': None,
        'duration': 5,
        'ratio': '16:9',
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def mark_optimized(tool, optimized_prompt, original_prompt=None):
    extra_config = tool.extra_config
    if isinstance(extra_config, str):
        extra_config = json.loads(extra_config)
    extra_config = dict(extra_config or {})
    extra_config['kling_prompt_optimize'] = {
        'original_prompt': original_prompt if original_prompt is not None else tool.prompt,
        'optimized_prompt': optimized_prompt,
        'fallback': False,
    }
    tool.prompt = optimized_prompt
    tool.extra_config = json.dumps(extra_config, ensure_ascii=False)
    return tool


class Kling45PreviewRequestTests(unittest.TestCase):
    def setUp(self):
        self.driver = create_driver()

    def test_init_uses_official_config(self):
        self.assertEqual(self.driver.driver_name, 'kling_4_5_preview_official_v1')
        self.assertEqual(self.driver.driver_type, 68)
        self.assertEqual(self.driver._base_url, 'https://api-singapore.klingai.com')
        self.assertEqual(self.driver._headers()['Authorization'], 'Bearer test_kling_key')

    def test_missing_api_key_is_rejected(self):
        with self.assertRaises(DriverConfigError):
            create_driver(api_key='')

    def test_blank_base_url_uses_official_default(self):
        driver = create_driver(base_url='')
        self.assertEqual(driver._base_url, 'https://api-singapore.klingai.com')

    def test_text_to_video_request(self):
        request = self.driver.build_create_request(create_tool(ratio='adaptive'))

        self.assertTrue(request['url'].endswith('/text-to-video/kling-4.5-preview'))
        self.assertIn('原始创意与动作要求：一只猫穿过雨后的街道', request['json']['prompt'])
        self.assertIn('主体动作', request['json']['prompt'])
        self.assertEqual(request['json']['settings'], {
            'duration': 5,
            'resolution': '480p',
            'aspect_ratio': 'adaptive',
        })
        self.assertNotIn('draft', json.dumps(request).lower())

    def test_text_to_video_requires_prompt(self):
        result = self.driver.submit_task(create_tool(prompt=''))
        self.assertFalse(result['success'])
        self.assertEqual(result['error_type'], 'USER')

    def test_first_frame_request_omits_aspect_ratio(self):
        tool = create_tool(image_path='https://example.com/first.jpg')
        with patch.object(self.driver, 'ensure_public_urls', side_effect=lambda urls: urls):
            request = self.driver.build_create_request(tool)

        self.assertTrue(request['url'].endswith('/image-to-video/kling-4.5-preview'))
        self.assertIn('@image_1 是首帧', request['json']['contents'][0]['text'])
        self.assertIn(tool.prompt, request['json']['contents'][0]['text'])
        self.assertEqual(request['json']['contents'][1:], [
            {'type': 'first_frame', 'url': tool.image_path, 'id': 'image_1'},
        ])
        self.assertEqual(request['json']['settings'], {'duration': 5, 'resolution': '480p'})

    def test_first_and_last_frame_request(self):
        tool = create_tool(image_path='https://example.com/first.jpg,https://example.com/last.jpg', duration=45)
        with patch.object(self.driver, 'ensure_public_urls', side_effect=lambda urls: urls):
            request = self.driver.build_create_request(tool)

        self.assertEqual(
            [item['type'] for item in request['json']['contents']],
            ['prompt', 'first_frame', 'last_frame'],
        )
        self.assertEqual(request['json']['contents'][-1]['url'], 'https://example.com/last.jpg')
        self.assertEqual(request['json']['contents'][-1]['id'], 'image_2')
        self.assertIn('@image_1 是首帧，@image_2 是尾帧', request['json']['contents'][0]['text'])
        self.assertEqual(request['json']['settings']['duration'], 45)

    def test_multi_reference_request_uses_official_contents_and_ids(self):
        tool = create_tool(
            prompt='保持人物与车辆外观一致',
            reference_images=[
                'https://example.com/person.jpg',
                'https://example.com/car.jpg',
            ],
            extra_config=json.dumps({'image_mode': ImageMode.MULTI_REFERENCE}),
            ratio='9:16',
        )
        with patch.object(self.driver, 'ensure_public_urls', side_effect=lambda urls: urls):
            request = self.driver.build_create_request(tool)

        contents = request['json']['contents']
        self.assertEqual([item['type'] for item in contents], ['prompt', 'refer_image', 'refer_image'])
        self.assertEqual([item['id'] for item in contents[1:]], ['image_1', 'image_2'])
        self.assertIn('@image_1', contents[0]['text'])
        self.assertIn('@image_2', contents[0]['text'])
        self.assertEqual(request['json']['settings']['aspect_ratio'], '9:16')
        self.assertEqual(request['json']['settings']['resolution'], '480p')

    def test_explicit_1080p_for_first_last_and_multi_reference(self):
        first_last_tool = create_tool(
            image_path='https://example.com/first.jpg',
            extra_config=json.dumps({'video_resolution': '1080P'}),
        )
        with patch.object(self.driver, 'ensure_public_urls', side_effect=lambda urls: urls):
            first_last_request = self.driver.build_create_request(first_last_tool)
        self.assertEqual(first_last_request['json']['settings']['resolution'], '1080p')

        multi_tool = create_tool(
            reference_images=['https://example.com/ref.jpg'],
            extra_config=json.dumps({
                'image_mode': ImageMode.MULTI_REFERENCE,
                'video_resolution': '1080p',
            }),
        )
        with patch.object(self.driver, 'ensure_public_urls', side_effect=lambda urls: urls):
            multi_request = self.driver.build_create_request(multi_tool)
        self.assertEqual(multi_request['json']['settings']['resolution'], '1080p')

    def test_optimized_text_prompt_is_submitted_verbatim(self):
        optimized = '电影级写实风格。雨后的街道上，一只猫缓慢穿过积水，镜头低机位平稳跟随。'
        tool = mark_optimized(create_tool(), optimized)
        request = self.driver.build_create_request(tool)
        self.assertEqual(request['json']['prompt'], optimized)

    def test_optimized_first_last_prompt_preserves_frame_relationship(self):
        optimized = (
            '@image_1 是首帧，@image_2 是尾帧。模特从首帧姿势自然转身，'
            '最终停在尾帧构图中，镜头平滑推进，人物身份与光线保持一致。'
        )
        tool = mark_optimized(create_tool(
            image_path='https://example.com/first.jpg,https://example.com/last.jpg',
        ), optimized)
        with patch.object(self.driver, 'ensure_public_urls', side_effect=lambda urls: urls):
            request = self.driver.build_create_request(tool)
        self.assertEqual(request['json']['contents'][0]['text'], optimized)
        self.assertEqual(
            [(item['type'], item['id']) for item in request['json']['contents'][1:]],
            [('first_frame', 'image_1'), ('last_frame', 'image_2')],
        )

    def test_optimized_multi_reference_ids_match_actual_materials(self):
        optimized = (
            '【参考素材】@image_1 是驾驶员，@image_2 是同一辆红色跑车。'
            + KLING_MULTI_REFERENCE_NO_FRAME_GUARD
            + '【镜头与动作】人物驾驶跑车前行，镜头平稳跟随，保持两者外观一致。'
        )
        tool = create_tool(
            reference_images=['https://example.com/person.jpg', 'https://example.com/car.jpg'],
            extra_config=json.dumps({'image_mode': ImageMode.MULTI_REFERENCE}),
        )
        mark_optimized(tool, optimized)
        with patch.object(self.driver, 'ensure_public_urls', side_effect=lambda urls: urls):
            request = self.driver.build_create_request(tool)
        self.assertEqual(request['json']['contents'][0]['text'], optimized)
        self.assertEqual(
            [item['id'] for item in request['json']['contents'][1:]],
            ['image_1', 'image_2'],
        )

    def test_invalid_optimized_id_falls_back_to_original(self):
        optimized = '让 @image_3 中的人物向前走。'
        tool = create_tool(
            prompt='人物向前走',
            reference_images=['https://example.com/person.jpg'],
            extra_config=json.dumps({'image_mode': ImageMode.MULTI_REFERENCE}),
        )
        mark_optimized(tool, optimized)
        with patch.object(self.driver, 'ensure_public_urls', side_effect=lambda urls: urls):
            request = self.driver.build_create_request(tool)
        prompt = request['json']['contents'][0]['text']
        self.assertIn('@image_1', prompt)
        self.assertNotIn('@image_3', prompt)
        self.assertIn('【镜头与动作】人物向前走', prompt)

    def test_invalid_original_material_id_is_rejected_before_upstream(self):
        self.driver._request = Mock()
        result = self.driver.submit_task(create_tool(prompt='让 @image_2中的人物向前走'))
        self.assertFalse(result['success'])
        self.assertEqual(result['error_type'], 'USER')
        self.assertIn('不存在的素材', result['error'])
        self.driver._request.assert_not_called()

    def test_multi_reference_limit_and_duration_validation(self):
        tool = create_tool(
            reference_images=[f'https://example.com/{index}.jpg' for index in range(10)],
            extra_config=json.dumps({'image_mode': ImageMode.MULTI_REFERENCE}),
        )
        result = self.driver.submit_task(tool)
        self.assertFalse(result['success'])
        self.assertIn('最多支持 9 张', result['error'])

        result = self.driver.submit_task(create_tool(duration=46))
        self.assertFalse(result['success'])
        self.assertIn('3-45 秒', result['error'])

    def test_invalid_reference_data_does_not_fall_back_to_text(self):
        self.driver._request = Mock()
        tool = create_tool(
            reference_images='not-json',
            extra_config=json.dumps({'image_mode': ImageMode.MULTI_REFERENCE}),
        )
        result = self.driver.submit_task(tool)
        self.assertFalse(result['success'])
        self.assertIn('参考图数据格式无效', result['error'])
        self.driver._request.assert_not_called()


class Kling45PreviewPromptOptimizeTests(unittest.TestCase):
    def setUp(self):
        self.optimizer = KlingPromptOptimizePipelineDriver()

    def test_optimizer_accepts_official_style_prompt(self):
        context = {
            'mode': 'first_last_frame',
            'reference_ids': ['image_1', 'image_2'],
            'has_last_frame': True,
        }

        async def fake_llm(*args, **kwargs):
            return (
                '@image_1 是首帧，@image_2 是尾帧。电影级写实风格，模特自然转身，'
                '镜头平滑移动，保持人物身份、光线和场景连续。'
            )

        self.optimizer._call_llm = fake_llm
        optimized, fallback, error = asyncio.run(self.optimizer._optimize('模特转身', 5, context, {}))
        self.assertFalse(fallback)
        self.assertIsNone(error)
        self.assertIn('@image_1 是首帧', optimized)
        self.assertIn('@image_2 是尾帧', optimized)

    def test_multi_reference_uses_official_sections_and_forbids_image_first_frame(self):
        context = {
            'mode': 'multi_reference',
            'reference_ids': ['image_1', 'image_2'],
            'has_last_frame': False,
        }
        message = build_kling_optimize_user_content('人物在房间中回头', 5, context)
        self.assertIn('【参考素材】', message)
        self.assertIn('【镜头与动作】', message)
        self.assertIn(KLING_MULTI_REFERENCE_NO_FRAME_GUARD, message)

        invalid = (
            '【参考素材】@image_1 是房间，@image_2 是人物。'
            + KLING_MULTI_REFERENCE_NO_FRAME_GUARD
            + '【镜头与动作】起始画面为 @image_1，人物随后走入房间。'
        )
        self.assertFalse(validate_kling_optimized_prompt(invalid, context))

        valid = (
            '【参考素材】@image_1 是房间，@image_2 是人物。'
            + KLING_MULTI_REFERENCE_NO_FRAME_GUARD
            + '【镜头与动作】人物在房间中自然回头，镜头平稳跟随。'
        )
        self.assertTrue(validate_kling_optimized_prompt(valid, context))

        fallback = build_kling_fallback_prompt('人物在房间中回头', context)
        self.assertIn('【参考素材】', fallback)
        self.assertIn('【镜头与动作】人物在房间中回头', fallback)
        self.assertNotIn('起始画面为 @image_', fallback)

    def test_optimizer_retries_invalid_id_then_falls_back(self):
        context = {
            'mode': 'multi_reference',
            'reference_ids': ['image_1'],
            'has_last_frame': False,
        }

        async def fake_llm(*args, **kwargs):
            return '让 @image_9 中的人物行走'

        self.optimizer._call_llm = fake_llm
        optimized, fallback, error = asyncio.run(self.optimizer._optimize('人物行走', 5, context, {}))
        self.assertTrue(fallback)
        self.assertEqual(optimized, '人物行走')
        self.assertIn('material reference check', error)

    def test_optimizer_failure_falls_back_to_original(self):
        context = build_kling_prompt_context(create_tool())

        async def fake_llm(*args, **kwargs):
            raise TimeoutError('LLM timeout')

        self.optimizer._call_llm = fake_llm
        optimized, fallback, error = asyncio.run(self.optimizer._optimize('原提示词', 5, context, {}))
        self.assertTrue(fallback)
        self.assertEqual(optimized, '原提示词')
        self.assertIn('LLM timeout', error)

    def test_multi_reference_image_order_matches_driver(self):
        tool = create_tool(
            reference_images=['https://example.com/person.jpg'],
            image_path='https://example.com/car.jpg',
            extra_config=json.dumps({'image_mode': ImageMode.MULTI_REFERENCE}),
        )
        self.assertEqual(kling_prompt_image_urls(tool), [
            'https://example.com/person.jpg',
            'https://example.com/car.jpg',
        ])
        self.assertEqual(build_kling_prompt_context(tool)['reference_ids'], ['image_1', 'image_2'])

    def test_empty_text_prompt_does_not_create_optimizer(self):
        with patch('task.pipeline_drivers.get_dynamic_config_value', return_value=True):
            configs = PipelineDriverFactory.build_kling_prompt_optimize_step_configs(create_tool(prompt=''))
        self.assertEqual(configs, [])

    def test_pipeline_factory_registers_kling_optimizer(self):
        optimizer = PipelineDriverFactory.create_driver(PipelineStepType.KLING_PROMPT_OPTIMIZE)
        self.assertIsInstance(optimizer, KlingPromptOptimizePipelineDriver)

    def test_pipeline_step_uses_kling_type_and_honors_switch(self):
        tool = create_tool()
        with patch('task.pipeline_drivers.get_dynamic_config_value', return_value=True):
            configs = PipelineDriverFactory.build_kling_prompt_optimize_step_configs(tool)
        self.assertEqual(configs[0]['step_type'], PipelineStepType.KLING_PROMPT_OPTIMIZE)
        self.assertEqual(configs[0]['params']['context']['mode'], 'text_to_video')
        with patch('task.pipeline_drivers.get_dynamic_config_value', return_value=False):
            self.assertEqual(PipelineDriverFactory.build_kling_prompt_optimize_step_configs(tool), [])


class Kling45PreviewSubmitTests(unittest.TestCase):
    def setUp(self):
        self.driver = create_driver()
        self.tool = create_tool()

    def test_submit_success(self):
        self.driver._request = Mock(return_value={
            'code': 0,
            'message': 'success',
            'data': {'id': 'task_123', 'status': 'submitted'},
        })
        result = self.driver.submit_task(self.tool)
        self.assertEqual(result, {'success': True, 'project_id': 'task_123'})

    def test_text_to_video_submit_matches_official_request(self):
        driver = create_driver(base_url='https://api-beijing.klingai.com')
        prompt = '特写：一滴水从叶尖落下，砸进浅盘，涟漪一圈圈荡开，窗边暖光把水纹照成金色。微距，写实。'
        tool = create_tool(
            prompt=prompt,
            ratio='16:9',
            duration=5,
            extra_config=json.dumps({'video_resolution': '1080P'}),
        )
        mark_optimized(tool, prompt)
        driver._request = Mock(return_value={
            'code': 0,
            'message': 'success',
            'data': {'id': 'task_text_123', 'status': 'submitted'},
        })

        result = driver.submit_task(tool)

        self.assertEqual(result, {'success': True, 'project_id': 'task_text_123'})
        driver._request.assert_called_once_with(
            url='https://api-beijing.klingai.com/text-to-video/kling-4.5-preview',
            method='POST',
            json={
                'prompt': prompt,
                'settings': {
                    'duration': 5,
                    'resolution': '1080p',
                    'aspect_ratio': '16:9',
                },
            },
            headers={
                'Authorization': 'Bearer test_kling_key',
                'Content-Type': 'application/json',
            },
        )

    def test_submit_business_error(self):
        self.driver._request = Mock(return_value={'code': 1201, 'message': 'Invalid parameter'})
        result = self.driver.submit_task(self.tool)
        self.assertFalse(result['success'])
        self.assertEqual(result['error_type'], 'USER')
        self.assertFalse(result['retry'])

    def test_submit_invalid_response(self):
        self.driver._request = Mock(return_value={'code': 0, 'data': {}})
        result = self.driver.submit_task(self.tool)
        self.assertFalse(result['success'])
        self.assertEqual(result['error_type'], 'SYSTEM')
        self.driver._send_alert.assert_called_once()

    def test_submit_network_error_can_retry(self):
        self.driver._request = Mock(side_effect=ConnectionError('offline'))
        result = self.driver.submit_task(self.tool)
        self.assertFalse(result['success'])
        self.assertTrue(result['retry'])
        self.assertNotIn('request_sent', result)


class Kling45PreviewStatusTests(unittest.TestCase):
    def setUp(self):
        self.driver = create_driver()

    def mock_response(self, response):
        self.driver._request = Mock(return_value=response)

    def test_query_uses_task_ids(self):
        request = self.driver.build_check_query('task_123')
        self.assertEqual(request['method'], 'GET')
        self.assertEqual(request['params'], {'task_ids': 'task_123'})
        self.assertTrue(request['url'].endswith('/tasks'))

    def test_processing_and_submitted_are_running(self):
        for status in ('submitted', 'processing'):
            self.mock_response({'code': 0, 'data': [{'id': 'task_123', 'status': status}]})
            self.assertEqual(self.driver.check_status('task_123')['status'], 'RUNNING')

    def test_succeeded_returns_video_url(self):
        self.mock_response({
            'code': 0,
            'data': [{
                'id': 'task_123',
                'status': 'succeeded',
                'outputs': [
                    {'type': 'image', 'url': 'https://example.com/cover.jpg'},
                    {'type': 'video', 'url': 'https://example.com/video.mp4'},
                ],
            }],
        })
        result = self.driver.check_status('task_123')
        self.assertEqual(result['status'], 'SUCCESS')
        self.assertEqual(result['result_url'], 'https://example.com/video.mp4')

    def test_failed_returns_upstream_reason(self):
        self.mock_response({
            'code': 0,
            'data': [{'id': 'task_123', 'status': 'failed', 'message': '内容审核未通过'}],
        })
        result = self.driver.check_status('task_123')
        self.assertEqual(result['status'], 'FAILED')
        self.assertEqual(result['error'], '内容审核未通过')
        self.assertEqual(result['error_type'], 'USER')

    def test_missing_task_or_video_is_system_failure(self):
        self.mock_response({'code': 0, 'data': []})
        self.assertEqual(self.driver.check_status('task_123')['error_type'], 'SYSTEM')

        self.mock_response({
            'code': 0,
            'data': [{'id': 'task_123', 'status': 'succeeded', 'outputs': []}],
        })
        result = self.driver.check_status('task_123')
        self.assertEqual(result['status'], 'FAILED')
        self.assertEqual(result['error_type'], 'SYSTEM')

    def test_network_error_keeps_polling(self):
        self.driver._request = Mock(side_effect=TimeoutError('timeout'))
        self.assertEqual(self.driver.check_status('task_123')['status'], 'RUNNING')


class Kling45PreviewConfigTests(unittest.TestCase):
    def test_task_provider_mapping_and_constants_reference(self):
        config = UnifiedConfigRegistry.get_by_id(TaskTypeId.KLING_4_5_PREVIEW)
        implementation = UnifiedConfigRegistry.get_implementation(
            DriverImplementation.KLING_4_5_PREVIEW_OFFICIAL_V1
        )

        self.assertEqual(config.provider, TaskProvider.KLING_OFFICIAL)
        self.assertEqual(config.name, 'kling_4.5_preview')
        self.assertEqual(config.supported_durations, list(range(3, 46)))
        self.assertEqual(config.supported_image_modes, [ImageMode.FIRST_LAST_FRAME, ImageMode.MULTI_REFERENCE])
        self.assertEqual(config.max_multi_ref_images, 9)
        self.assertEqual(
            DRIVER_IMPLEMENTATION_MAPPING[DriverKey.KLING_4_5_PREVIEW],
            DriverImplementation.KLING_4_5_PREVIEW_OFFICIAL_V1,
        )
        self.assertEqual(implementation.provider, TaskProvider.KLING_OFFICIAL)
        self.assertFalse(implementation.sync_mode)
        self.assertEqual(implementation.required_config_keys, ['kling_official.api_key'])
        self.assertEqual(implementation.default_video_resolution, '480P')
        self.assertEqual(
            [item['value'] for item in implementation.supported_video_resolutions],
            ['480P', '1080P'],
        )
        self.assertEqual(
            DriverImplementationId.KLING_4_5_PREVIEW_OFFICIAL_V1,
            165,
        )

        modifier = next(item for item in implementation.power_modifiers if item.attribute == 'resolution')
        self.assertAlmostEqual(modifier.values['480P'], 0.42 / 1.57)
        self.assertEqual(modifier.values['1080P'], 1.0)
        with patch(
            'model.implementation_power.ImplementationPowerModel.get_modifiers',
            return_value={},
        ), patch(
            'model.implementation_power.ImplementationPowerModel.get_all_powers_for_implementation',
            return_value={},
        ):
            power_480 = config.get_computing_power(
                duration=5,
                implementation=config.implementation,
                context={'resolution': '480P'},
            )
            power_1080 = config.get_computing_power(
                duration=5,
                implementation=config.implementation,
                context={'resolution': '1080P'},
            )
        self.assertEqual(power_1080, implementation.default_computing_power[5])
        self.assertEqual(power_480, math.ceil(power_1080 * 0.42 / 1.57))

        constants = build_constants_response()
        entries = constants['mappings'][0]['entries']
        self.assertIn(
            {'name': 'kling_4_5_preview_official_v1', 'id': 165, 'label': ''},
            entries,
        )
        unified_group = next(group for group in constants['groups'] if group['group_id'] == 'config_unified')
        provider_class = next(item for item in unified_group['classes'] if item['class_name'] == 'TaskProvider')
        provider = next(item for item in provider_class['members'] if item['name'] == 'KLING_OFFICIAL')
        self.assertEqual(provider['value'], 'kling_official')
        self.assertEqual(provider['label'], '可灵官方')

        with patch(
            'model.implementation_power.ImplementationPowerModel.get_modifiers',
            return_value=[],
        ), patch(
            'model.implementation_power.ImplementationPowerModel.is_enabled',
            return_value=False,
        ), patch(
            'model.implementation_power.ImplementationPowerModel.get_config',
            return_value=None,
        ), patch(
            'model.implementation_power.ImplementationPowerModel.get_all_powers_for_implementation',
            return_value={},
        ), patch(
            'utils.config_checker.check_implementation_config_exists',
            return_value=False,
        ), patch(
            'config.config_util.get_dynamic_config_value',
            return_value='',
        ):
            frontend = UnifiedConfigRegistry.get_frontend_config()
        self.assertEqual(frontend['providers']['kling_official'], '可灵官方')
        frontend_task = next(task for task in frontend['tasks'] if task['id'] == 68)
        self.assertEqual(frontend_task['family'], '可灵')
        self.assertIn('text_to_video', frontend_task['categories'])
        self.assertIn('image_to_video', frontend_task['categories'])
        self.assertEqual(
            frontend_task['implementations'][0]['default_video_resolution'],
            '480P',
        )

    def test_driver_is_registered(self):
        from task.visual_drivers.driver_factory import VideoDriverFactory, register_all_drivers
        register_all_drivers()
        self.assertTrue(VideoDriverFactory.is_driver_registered(
            DriverImplementation.KLING_4_5_PREVIEW_OFFICIAL_V1
        ))
        with patch(
            'task.visual_drivers.kling_4_5_preview_official_v1_driver.get_dynamic_config_value',
            side_effect=lambda *keys, default=None: (
                'test_kling_key' if keys == ('kling_official', 'api_key') else default
            ),
        ), patch(
            'task.visual_drivers.kling_4_5_preview_official_v1_driver.get_config',
            return_value={},
        ):
            driver = VideoDriverFactory.create_driver_by_implementation(
                DriverImplementation.KLING_4_5_PREVIEW_OFFICIAL_V1
            )
        self.assertIsInstance(driver, Kling45PreviewOfficialV1Driver)
        self.assertEqual(driver.driver_type, TaskTypeId.KLING_4_5_PREVIEW)


if __name__ == '__main__':
    unittest.main()
