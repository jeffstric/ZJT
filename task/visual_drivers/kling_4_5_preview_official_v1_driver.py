"""可灵官方 4.5 Preview 文生/图生视频驱动。"""
import json
import traceback
from typing import Any, Dict, List, Optional

from .base_video_driver import BaseVideoDriver, ImageMode, request_never_reached_upstream
from config.config_util import get_config, get_dynamic_config_value
from config.constant import LEGACY_RESOLUTION_EXTRA_CONFIG_KEY, VIDEO_RESOLUTION_EXTRA_CONFIG_KEY
from config.unified_config import (
    DriverImplementation,
    KLING_4_5_PREVIEW_SUPPORTED_DURATIONS,
    KLING_4_5_PREVIEW_SUPPORTED_RATIOS,
    TaskTypeId,
    VideoResolution,
)
from task.pipeline_drivers.kling_prompt_optimize_util import (
    build_kling_prompt_context,
    prepare_kling_prompt,
)
from utils.sentry_util import AlertLevel, SentryUtil


class Kling45PreviewOfficialV1Driver(BaseVideoDriver):
    """可灵 4.5 Preview 官方 API，支持 480P/1080P，默认 480P。"""

    TEXT_TO_VIDEO_PATH = '/text-to-video/kling-4.5-preview'
    IMAGE_TO_VIDEO_PATH = '/image-to-video/kling-4.5-preview'
    QUERY_PATH = '/tasks'
    DEFAULT_RESOLUTION = VideoResolution.P480
    MAX_REFERENCE_IMAGES = 9

    agent_hint = '可灵 4.5 Preview 支持文生、首尾帧和最多 9 张参考图；支持 480P/1080P，默认 480P，时长 3-45 秒。'

    def __init__(self):
        super().__init__(
            driver_name=DriverImplementation.KLING_4_5_PREVIEW_OFFICIAL_V1,
            driver_type=TaskTypeId.KLING_4_5_PREVIEW,
        )
        self._api_key = get_dynamic_config_value('kling_official', 'api_key', default='')
        self._base_url = (
            get_dynamic_config_value(
                'kling_official', 'base_url', default='https://api-singapore.klingai.com'
            ) or 'https://api-singapore.klingai.com'
        ).rstrip('/')
        self._timeout = get_dynamic_config_value('timeout', 'request_timeout', default=30)
        self._config = get_config()
        self._validate_required({'可灵官方 API Key': self._api_key})

    def _headers(self) -> Dict[str, str]:
        return {
            'Authorization': f'Bearer {self._api_key}',
            'Content-Type': 'application/json',
        }

    def _send_alert(self, alert_type: str, message: str, context: Optional[Dict[str, Any]] = None):
        SentryUtil.send_alert(
            alert_type=alert_type,
            message=message,
            level=AlertLevel.ERROR,
            context=context,
        )

    def _resolve_resolution(self, ai_tool) -> str:
        extra_config = getattr(ai_tool, 'extra_config', None)
        try:
            config = json.loads(extra_config) if isinstance(extra_config, str) else extra_config
        except (json.JSONDecodeError, TypeError):
            config = None
        if not isinstance(config, dict):
            config = {}
        resolution = (
            config.get(VIDEO_RESOLUTION_EXTRA_CONFIG_KEY)
            or config.get(LEGACY_RESOLUTION_EXTRA_CONFIG_KEY)
        )
        if isinstance(resolution, str):
            driver_value = VideoResolution.KLING_4_5_PREVIEW_DRIVER_VALUES.get(resolution.upper())
            if driver_value:
                return driver_value
        return VideoResolution.KLING_4_5_PREVIEW_DRIVER_VALUES[self.DEFAULT_RESOLUTION]

    def _settings(self, ai_tool, include_ratio: bool) -> Dict[str, Any]:
        duration = ai_tool.duration or 5
        if isinstance(duration, bool) or not isinstance(duration, int):
            raise ValueError('视频时长必须为整数')
        if duration not in KLING_4_5_PREVIEW_SUPPORTED_DURATIONS:
            raise ValueError('可灵 4.5 Preview 视频时长须为 3-45 秒')

        settings = {'duration': duration, 'resolution': self._resolve_resolution(ai_tool)}
        if include_ratio:
            ratio = ai_tool.ratio or '16:9'
            if ratio not in KLING_4_5_PREVIEW_SUPPORTED_RATIOS:
                raise ValueError(f'不支持的视频比例: {ratio}')
            settings['aspect_ratio'] = ratio
        return settings

    @staticmethod
    def _reference_images(ai_tool) -> List[str]:
        images = []
        reference_images = getattr(ai_tool, 'reference_images', None) or []
        if isinstance(reference_images, str):
            try:
                reference_images = json.loads(reference_images)
            except (json.JSONDecodeError, TypeError) as error:
                raise ValueError('参考图数据格式无效') from error
        if not isinstance(reference_images, list):
            raise ValueError('参考图数据格式无效')
        images.extend(str(url).strip() for url in reference_images if str(url).strip())

        image_path = getattr(ai_tool, 'image_path', None)
        if isinstance(image_path, str):
            images.extend(url.strip() for url in image_path.split(',') if url.strip())
        elif isinstance(image_path, list):
            images.extend(str(url).strip() for url in image_path if str(url).strip())
        return list(dict.fromkeys(images))

    @staticmethod
    def _prompt_content(prompt: str) -> Dict[str, str]:
        return {'type': 'prompt', 'text': prompt}

    def _build_text_to_video_request(self, ai_tool, prompt: str) -> Dict[str, Any]:
        if not prompt:
            raise ValueError('文生视频提示词不能为空')
        return {
            'url': f'{self._base_url}{self.TEXT_TO_VIDEO_PATH}',
            'method': 'POST',
            'json': {
                'prompt': prompt,
                'settings': self._settings(ai_tool, include_ratio=True),
            },
            'headers': self._headers(),
        }

    def _build_first_last_request(self, ai_tool, prompt: str) -> Dict[str, Any]:
        first_frame, last_frame = self.get_first_last_frames(ai_tool)
        if not first_frame:
            raise ValueError('首尾帧模式需要至少 1 张首帧图片')
        reference_images = getattr(ai_tool, 'reference_images', None)
        if isinstance(reference_images, str):
            try:
                reference_images = json.loads(reference_images)
            except (json.JSONDecodeError, TypeError) as error:
                raise ValueError('参考图数据格式无效') from error
        if reference_images:
            raise ValueError('可灵 4.5 Preview 不支持首尾帧与参考图混用')

        public_urls = self.ensure_public_urls([first_frame] + ([last_frame] if last_frame else []))
        if not public_urls or not public_urls[0]:
            raise ValueError('首帧图片上传失败')
        contents = []
        if prompt:
            contents.append(self._prompt_content(prompt))
        contents.append({'type': 'first_frame', 'url': public_urls[0], 'id': 'image_1'})
        if last_frame:
            if len(public_urls) < 2 or not public_urls[1]:
                raise ValueError('尾帧图片上传失败')
            contents.append({'type': 'last_frame', 'url': public_urls[1], 'id': 'image_2'})

        return {
            'url': f'{self._base_url}{self.IMAGE_TO_VIDEO_PATH}',
            'method': 'POST',
            'json': {
                'contents': contents,
                'settings': self._settings(ai_tool, include_ratio=False),
            },
            'headers': self._headers(),
        }

    def _build_multi_reference_request(self, ai_tool, prompt: str) -> Dict[str, Any]:
        reference_images = self._reference_images(ai_tool)
        if not reference_images:
            raise ValueError('多参考图模式需要至少 1 张参考图')
        if len(reference_images) > self.MAX_REFERENCE_IMAGES:
            raise ValueError('可灵 4.5 Preview 最多支持 9 张参考图')
        if not prompt:
            raise ValueError('多参考图模式提示词不能为空')

        public_urls = self.ensure_public_urls(reference_images)
        if len(public_urls) != len(reference_images) or any(not url for url in public_urls):
            raise ValueError('参考图片上传失败')

        reference_ids = [f'image_{index}' for index in range(1, len(public_urls) + 1)]
        contents = [self._prompt_content(prompt)]
        contents.extend(
            {'type': 'refer_image', 'url': url, 'id': reference_id}
            for reference_id, url in zip(reference_ids, public_urls)
        )
        return {
            'url': f'{self._base_url}{self.IMAGE_TO_VIDEO_PATH}',
            'method': 'POST',
            'json': {
                'contents': contents,
                'settings': self._settings(ai_tool, include_ratio=True),
            },
            'headers': self._headers(),
        }

    @staticmethod
    def _prepare_prompt(ai_tool, context: Dict[str, Any]) -> str:
        prompt = (ai_tool.prompt or '').strip()
        if not prompt and context.get('mode') in ('text_to_video', 'multi_reference'):
            raise ValueError('提示词不能为空')
        extra_config = getattr(ai_tool, 'extra_config', None)
        if isinstance(extra_config, str):
            try:
                extra_config = json.loads(extra_config)
            except (json.JSONDecodeError, TypeError):
                extra_config = {}
        if not isinstance(extra_config, dict):
            extra_config = {}
        meta = extra_config.get('kling_prompt_optimize')
        optimized = bool(
            isinstance(meta, dict)
            and not meta.get('fallback')
            and str(meta.get('optimized_prompt') or '').strip() == prompt
        )
        original_prompt = None
        if isinstance(meta, dict):
            original_prompt = str(meta.get('original_prompt') or prompt)
        return prepare_kling_prompt(
            prompt,
            context,
            optimized=optimized,
            original_prompt=original_prompt,
        )

    def build_create_request(self, ai_tool) -> Dict[str, Any]:
        context = build_kling_prompt_context(ai_tool)
        prompt = self._prepare_prompt(ai_tool, context)
        image_mode = self.parse_image_mode(ai_tool)
        if image_mode == ImageMode.MULTI_REFERENCE:
            if self._reference_images(ai_tool):
                return self._build_multi_reference_request(ai_tool, prompt)
            return self._build_text_to_video_request(ai_tool, prompt)
        if image_mode == ImageMode.FIRST_LAST_WITH_REF:
            raise ValueError('可灵 4.5 Preview 不支持首尾帧与参考图混用')

        first_frame, _ = self.get_first_last_frames(ai_tool)
        if first_frame:
            return self._build_first_last_request(ai_tool, prompt)
        return self._build_text_to_video_request(ai_tool, prompt)

    def build_check_query(self, project_id: str) -> Dict[str, Any]:
        return {
            'url': f'{self._base_url}{self.QUERY_PATH}',
            'method': 'GET',
            'params': {'task_ids': project_id},
            'json': None,
            'headers': self._headers(),
        }

    def _validate_submit_response(self, result: Any) -> tuple[bool, Optional[str]]:
        if not isinstance(result, dict):
            return False, f'响应不是字典类型: {type(result)}'
        if 'code' not in result:
            return False, '响应缺少 code 字段'
        if result.get('code') != 0:
            return True, None
        data = result.get('data')
        if not isinstance(data, dict):
            return False, 'data 字段不是对象'
        if not isinstance(data.get('id'), str) or not data.get('id'):
            return False, 'data.id 必须是非空字符串'
        return True, None

    def _validate_status_response(self, result: Any) -> tuple[bool, Optional[str]]:
        if not isinstance(result, dict):
            return False, f'响应不是字典类型: {type(result)}'
        if 'code' not in result:
            return False, '响应缺少 code 字段'
        if result.get('code') != 0:
            return True, None
        data = result.get('data')
        if not isinstance(data, list):
            return False, 'data 字段不是数组'
        for task in data:
            if not isinstance(task, dict) or not isinstance(task.get('status'), str):
                return False, '任务项缺少有效的 status 字段'
            if task.get('status') == 'succeeded':
                outputs = task.get('outputs')
                if not isinstance(outputs, list):
                    return False, '成功任务缺少 outputs 数组'
                videos = [item for item in outputs if isinstance(item, dict) and item.get('type') == 'video']
                if not videos or not isinstance(videos[0].get('url'), str) or not videos[0]['url']:
                    return False, '成功任务缺少视频 URL'
        return True, None

    def submit_task(self, ai_tool) -> Dict[str, Any]:
        try:
            request_params = self.build_create_request(ai_tool)
            try:
                result = self._request(**request_params)
            except (ConnectionError, TimeoutError) as network_error:
                failure = {
                    'success': False,
                    'error': '网络连接异常，请稍后重试',
                    'error_type': 'USER',
                    'retry': True,
                }
                if request_never_reached_upstream(network_error):
                    failure['request_sent'] = False
                return failure

            is_valid, validation_error = self._validate_submit_response(result)
            if not is_valid:
                self._send_alert(
                    'INVALID_RESPONSE_FORMAT',
                    f'可灵官方任务提交响应格式错误: {validation_error}',
                    {'response': result, 'ai_tool_id': ai_tool.id},
                )
                return {
                    'success': False,
                    'error': '服务异常，请联系技术支持',
                    'error_type': 'SYSTEM',
                    'error_detail': f'API响应格式错误: {validation_error}',
                    'retry': False,
                }
            if result.get('code') != 0:
                return {
                    'success': False,
                    'error': f"任务提交失败: {result.get('message', '未知错误')}",
                    'error_type': 'USER',
                    'retry': False,
                }
            return {'success': True, 'project_id': result['data']['id']}
        except ValueError as error:
            return {'success': False, 'error': str(error), 'error_type': 'USER', 'retry': False}
        except Exception as error:
            self.logger.error(f'可灵官方任务提交异常: {error}\n{traceback.format_exc()}')
            self._send_alert(
                'UNEXPECTED_EXCEPTION',
                f'可灵官方任务提交异常: {error}',
                {'exception': str(error), 'traceback': traceback.format_exc(), 'ai_tool_id': ai_tool.id},
            )
            return {
                'success': False,
                'error': '服务异常，请联系技术支持',
                'error_type': 'SYSTEM',
                'error_detail': f'未预期异常: {error}',
                'retry': False,
            }

    def check_status(self, project_id: str) -> Dict[str, Any]:
        try:
            try:
                result = self._request(**self.build_check_query(project_id))
            except (ConnectionError, TimeoutError):
                return {'status': 'RUNNING', 'message': '网络连接异常，稍后将重试'}

            is_valid, validation_error = self._validate_status_response(result)
            if not is_valid:
                self._send_alert(
                    'INVALID_STATUS_RESPONSE',
                    f'可灵官方任务查询响应格式错误: {validation_error}',
                    {'response': result, 'project_id': project_id},
                )
                return {
                    'status': 'FAILED',
                    'error': '服务异常，请联系技术支持',
                    'error_type': 'SYSTEM',
                    'error_detail': f'API响应格式错误: {validation_error}',
                }
            if result.get('code') != 0:
                return {
                    'status': 'FAILED',
                    'error': f"查询任务状态失败: {result.get('message', '未知错误')}",
                    'error_type': 'SYSTEM',
                }

            task = next(
                (item for item in result['data'] if str(item.get('id')) == str(project_id)),
                None,
            )
            if task is None:
                return {
                    'status': 'FAILED',
                    'error': '未查询到可灵任务',
                    'error_type': 'SYSTEM',
                    'error_detail': f'任务查询结果中不存在 ID: {project_id}',
                }

            status = task['status']
            if status == 'succeeded':
                video = next(item for item in task['outputs'] if item.get('type') == 'video')
                return {'status': 'SUCCESS', 'result_url': video['url']}
            if status == 'failed':
                return {
                    'status': 'FAILED',
                    'error': task.get('message') or '任务生成失败',
                    'error_type': 'USER',
                }
            return {'status': 'RUNNING', 'message': task.get('message') or '任务处理中'}
        except Exception as error:
            self.logger.error(f'可灵官方任务查询异常: {error}\n{traceback.format_exc()}')
            self._send_alert(
                'UNEXPECTED_EXCEPTION',
                f'可灵官方任务查询异常: {error}',
                {'exception': str(error), 'traceback': traceback.format_exc(), 'project_id': project_id},
            )
            return {
                'status': 'FAILED',
                'error': '服务异常，请联系技术支持',
                'error_type': 'SYSTEM',
                'error_detail': f'未预期异常: {error}',
            }
