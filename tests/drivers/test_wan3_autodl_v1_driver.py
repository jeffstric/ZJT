"""
Wan3.0 AutoDL.Art 转发驱动单元测试
纯单元测试，不依赖数据库，使用 mock 替代所有外部依赖

测试覆盖：
- 初始化：密钥来源 autodl_cheap.api_key、base_url 为 AutoDL 转发端点、无需业务空间 ID
- 与百炼密钥解耦：未配置 llm.qwen.api_key 时仍可初始化（区别于 DashScope 版）
- 特惠广场密钥为空时抛 DriverConfigError，ComfyUI 密钥不参与回落
- 提交/查询请求结构与鉴权头（Bearer + AutoDL 转发地址）
- i2v/r2v/t2v 请求构建与 payload 口径（与 DashScope 版一致）
- check_status 状态映射（继承自父类，冒烟验证）
- 三个驱动类的 MODEL / driver_type / driver_name
"""
import json
import unittest
from unittest.mock import patch, MagicMock

from tests.base.test_isolation import stub_modules

from config.constant import AUTODL_ALIYUN_WAN3_API_BASE

# Mock 外部依赖（在 import driver 之前；与 dashscope 版测试同口径）
with stub_modules({
    'utils.sentry_util': MagicMock(),
    'utils.image_upload_utils': MagicMock(),
    'api.media': MagicMock(),
}):
    from task.visual_drivers.wan3_autodl_v1_driver import (
        Wan3AutodlV1Driver,
        Wan3AutodlR2VV1Driver,
        Wan3AutodlT2VV1Driver,
        Wan3VideoPrimeAutodlV1Driver,
        Wan3VideoPrimeAutodlR2VV1Driver,
        Wan3VideoPrimeAutodlT2VV1Driver,
    )
from task.visual_drivers.base_video_driver import DriverConfigError

_AUTODL_CONFIG_NS = 'task.visual_drivers.wan3_autodl_v1_driver.get_dynamic_config_value'
_DASHSCOPE_CONFIG_NS = 'task.visual_drivers.wan3_dashscope_v1_driver.get_dynamic_config_value'
_DASHSCOPE_GET_CONFIG_NS = 'task.visual_drivers.wan3_dashscope_v1_driver.get_config'


def _create_driver(cls=Wan3AutodlV1Driver, autodl_cheap_key='cheap-test-token', autodl_key=''):
    """创建 AutoDL Wan3 驱动实例，分别模拟特惠广场与 ComfyUI 密钥。"""
    config_map = {
        ('autodl_cheap', 'api_key'): autodl_cheap_key,
        ('autodl', 'api_key'): autodl_key,
    }
    dashscope_key_map = {
        ('timeout', 'request_timeout'): 30,
    }

    with patch(_AUTODL_CONFIG_NS) as mock_autodl_config, \
         patch(_DASHSCOPE_CONFIG_NS) as mock_dashscope_config, \
         patch(_DASHSCOPE_GET_CONFIG_NS, return_value={}):
        mock_autodl_config.side_effect = lambda *keys, default=None: config_map.get(keys, default)
        mock_dashscope_config.side_effect = lambda *keys, default=None: dashscope_key_map.get(keys, default)
        return cls()


def _make_ai_tool(prompt='测试提示词', image_path='http://example.com/first.jpg',
                  extra_config=None, duration=5, ratio='adaptive',
                  reference_images=None, audio_path=None, video_path=None):
    """创建模拟的 ai_tool 对象"""
    tool = MagicMock()
    tool.id = 3001
    tool.prompt = prompt
    tool.image_path = image_path
    tool.extra_config = extra_config
    tool.duration = duration
    tool.ratio = ratio
    tool.reference_images = reference_images
    tool.audio_path = audio_path
    tool.video_path = video_path
    return tool


# ============================================================
# 驱动初始化测试
# ============================================================
class TestWan3AutodlDriverInit(unittest.TestCase):
    """测试 AutoDL 转发驱动初始化"""

    def test_i2v_init_uses_autodl_cheap_key_and_forward_base_url(self):
        """密钥来自 autodl_cheap.api_key，base_url 为 AutoDL 转发端点（无需业务空间）"""
        driver = _create_driver(Wan3AutodlV1Driver, autodl_cheap_key='token-abc')
        self.assertEqual(driver._api_key, 'token-abc')
        self.assertEqual(driver._base_url, AUTODL_ALIYUN_WAN3_API_BASE)
        self.assertEqual(driver._base_url, 'https://www.autodl.art/api/v1/ali/api/v1')
        self.assertEqual(driver.MODEL, 'wan3.0-video')

    def test_init_independent_of_qwen_key(self):
        """未配置 llm.qwen.api_key / 业务空间也可初始化（与 DashScope 版解耦）"""
        # AutoDL 模块只返回 autodl_cheap.api_key，DashScope 模块只返回 timeout；
        # 任何 wan3.workspace_id / llm.qwen.* 查询都回落 default，不应抛异常。
        driver = _create_driver(Wan3AutodlV1Driver)
        self.assertTrue(driver._api_key)

    def test_missing_autodl_cheap_key_raises(self):
        """特惠广场 Token 为空时抛出 DriverConfigError"""
        with patch(_AUTODL_CONFIG_NS, return_value=''), \
             patch(_DASHSCOPE_CONFIG_NS, return_value=30), \
             patch(_DASHSCOPE_GET_CONFIG_NS, return_value={}):
            with self.assertRaises(DriverConfigError):
                Wan3AutodlV1Driver()


# ============================================================
# Autodl特惠广场通用密钥（autodl_cheap.api_key）解析测试
# ============================================================
class TestWan3AutodlKeyResolution(unittest.TestCase):
    """万相只读取特惠广场密钥，不回落到 ComfyUI 密钥"""

    def test_autodl_cheap_key_is_used(self):
        """同时配置两种 Token 时使用 autodl_cheap.api_key"""
        driver = _create_driver(
            Wan3AutodlV1Driver, autodl_key='comfyui-token', autodl_cheap_key='cheap-token'
        )
        self.assertEqual(driver._api_key, 'cheap-token')

    def test_comfyui_key_is_not_used_as_fallback(self):
        """只有 autodl.api_key 时不能初始化万相驱动"""
        with self.assertRaises(DriverConfigError):
            _create_driver(
                Wan3AutodlV1Driver, autodl_key='comfyui-token', autodl_cheap_key=''
            )

    def test_autodl_cheap_key_only_without_comfyui_key(self):
        """只配置 autodl_cheap.api_key 即可初始化"""
        driver = _create_driver(
            Wan3AutodlV1Driver, autodl_key='', autodl_cheap_key='cheap-token'
        )
        self.assertEqual(driver._api_key, 'cheap-token')


class TestWan3AutodlRequiredConfigKeys(unittest.TestCase):
    """实现方可用性检查只接受 autodl_cheap.api_key"""

    def _check_with(self, config_map):
        from utils.config_checker import check_implementation_config_exists
        with patch('config.config_util.get_dynamic_config_value',
                   side_effect=lambda *keys, default="": config_map.get(keys, default)):
            return check_implementation_config_exists('wan3_video_autodl_v1')

    def test_available_with_dedicated_cheap_key_only(self):
        self.assertTrue(self._check_with({('autodl_cheap', 'api_key'): 'cheap-token'}))

    def test_unavailable_with_comfyui_key_only(self):
        self.assertFalse(self._check_with({('autodl', 'api_key'): 'comfyui-token'}))

    def test_unavailable_when_all_keys_empty(self):
        self.assertFalse(self._check_with({}))

    def test_all_autodl_implementations_require_only_cheap_key(self):
        from config.unified_config import UnifiedConfigRegistry

        implementation_names = (
            'wan3_video_autodl_v1',
            'wan3_video_autodl_r2v_v1',
            'wan3_video_autodl_t2v_v1',
            'wan3_video_prime_autodl_v1',
            'wan3_video_prime_autodl_r2v_v1',
            'wan3_video_prime_autodl_t2v_v1',
        )
        for name in implementation_names:
            with self.subTest(implementation=name):
                implementation = UnifiedConfigRegistry.get_implementation(name)
                self.assertIsNotNone(implementation)
                self.assertEqual(implementation.required_config_keys, ['autodl_cheap.api_key'])


# ============================================================
# 请求构建测试（提交 / 查询结构与鉴权）
# ============================================================
class TestWan3AutodlRequestBuilding(unittest.TestCase):
    """测试 AutoDL 转发驱动的请求结构与鉴权头"""

    def test_i2v_create_request_url_and_auth(self):
        """i2v 提交请求：AutoDL 转发地址 + Bearer Token + 异步头"""
        driver = _create_driver(Wan3AutodlV1Driver)
        ai_tool = _make_ai_tool(prompt='一只猫在跳舞', duration=5)
        with patch.object(driver, 'get_first_last_frames',
                          return_value=('http://example.com/first.jpg', None)), \
             patch.object(driver, '_upload_media_to_cdn',
                          side_effect=lambda urls, t: urls):
            result = driver.build_create_request(ai_tool)

        self.assertEqual(
            result['url'],
            f'{AUTODL_ALIYUN_WAN3_API_BASE}/services/aigc/video-generation/video-synthesis'
        )
        self.assertEqual(result['method'], 'POST')
        self.assertEqual(result['headers']['Authorization'], 'Bearer cheap-test-token')
        self.assertEqual(result['headers']['X-DashScope-Async'], 'enable')
        self.assertEqual(result['headers']['Content-Type'], 'application/json')

        payload = result['json']
        self.assertEqual(payload['model'], 'wan3.0-video')
        self.assertEqual(payload['input']['prompt'], '一只猫在跳舞')
        self.assertEqual(payload['parameters']['duration'], 5)
        media = payload['input']['media']
        self.assertEqual(len(media), 1)
        self.assertEqual(media[0]['type'], 'first_frame')

    def test_check_query_url_and_auth(self):
        """状态查询请求：AutoDL 转发 tasks 端点 + Bearer Token"""
        driver = _create_driver(Wan3AutodlV1Driver)
        result = driver.build_check_query('task-abc-123')

        self.assertEqual(result['method'], 'GET')
        self.assertEqual(result['url'], f'{AUTODL_ALIYUN_WAN3_API_BASE}/tasks/task-abc-123')
        self.assertEqual(result['headers']['Authorization'], 'Bearer cheap-test-token')
        self.assertNotIn('X-DashScope-Async', result['headers'])

    def test_t2v_payload_matches_dashscope_contract(self):
        """t2v payload 与 DashScope 版口径一致（纯 prompt，无 media）"""
        driver = _create_driver(Wan3AutodlT2VV1Driver)
        ai_tool = _make_ai_tool(prompt='一只狗在奔跑', duration=8, ratio='16:9')
        result = driver.build_create_request(ai_tool)

        payload = result['json']
        self.assertEqual(payload['model'], 'wan3.0-video')
        self.assertEqual(payload['input']['prompt'], '一只狗在奔跑')
        self.assertNotIn('media', payload['input'])
        self.assertEqual(payload['parameters']['duration'], 8)
        self.assertEqual(payload['parameters']['ratio'], '16:9')
        self.assertTrue(payload['parameters']['audio'])
        self.assertFalse(payload['parameters']['watermark'])
        self.assertTrue(payload['parameters']['prompt_extend'])

    def test_r2v_media_order(self):
        """r2v media 顺序：参考图 → 参考视频 → 参考音频"""
        driver = _create_driver(Wan3AutodlR2VV1Driver)
        ai_tool = _make_ai_tool(
            prompt='参考生成',
            image_path='http://example.com/ref1.jpg',
            video_path='http://example.com/v1.mp4',
            audio_path='http://example.com/a1.mp3',
            duration=5,
        )
        with patch.object(driver, '_upload_media_to_cdn',
                          side_effect=lambda urls, t: urls), \
             patch('task.visual_drivers.wan3_dashscope_v1_driver._get_media_duration_seconds',
                   return_value=3.0):
            result = driver.build_create_request(ai_tool)

        media = result['json']['input']['media']
        self.assertEqual(
            [m['type'] for m in media],
            ['reference_image', 'reference_video', 'reference_audio']
        )

    def test_t2v_empty_prompt_returns_user_error(self):
        """t2v 空提示词返回 USER 错误（继承父类校验）"""
        driver = _create_driver(Wan3AutodlT2VV1Driver)
        result = driver.submit_task(_make_ai_tool(prompt=''))

        self.assertFalse(result['success'])
        self.assertEqual(result['error_type'], 'USER')
        self.assertIn('提示词', result['error'])


# ============================================================
# submit_task / check_status 冒烟测试（继承父类，验证转发口径下行为一致）
# ============================================================
class TestWan3AutodlSubmitAndStatus(unittest.TestCase):
    """提交与状态轮询冒烟测试"""

    def test_submit_success_returns_project_id(self):
        """提交成功返回 output.task_id 作为 project_id"""
        driver = _create_driver(Wan3AutodlT2VV1Driver)
        ai_tool = _make_ai_tool(prompt='测试', duration=5)
        with patch.object(driver, '_request', return_value={
            "output": {"task_status": "PENDING", "task_id": "task-autodl-123"},
            "request_id": "r1",
        }):
            result = driver.submit_task(ai_tool)

        self.assertTrue(result['success'])
        self.assertEqual(result['project_id'], 'task-autodl-123')

    def test_submit_business_error(self):
        """顶层 code/message 业务错误 → USER 失败（阿里云原生错误格式）"""
        driver = _create_driver(Wan3AutodlT2VV1Driver)
        ai_tool = _make_ai_tool(prompt='测试', duration=5)
        with patch.object(driver, '_request', return_value={
            "code": "InvalidApiKey",
            "message": "No API-key provided.",
            "request_id": "r1",
        }):
            result = driver.submit_task(ai_tool)

        self.assertFalse(result['success'])
        self.assertEqual(result['error_type'], 'USER')
        self.assertIn('No API-key provided', result['error'])

    def test_check_status_succeeded(self):
        """SUCCEEDED + video_url → SUCCESS + result_url"""
        driver = _create_driver(Wan3AutodlV1Driver)
        with patch.object(driver, '_request', return_value={
            "output": {
                "task_id": "task-autodl-123",
                "task_status": "SUCCEEDED",
                "video_url": "http://example.com/result.mp4",
            }
        }):
            result = driver.check_status('task-autodl-123')

        self.assertEqual(result['status'], 'SUCCESS')
        self.assertEqual(result['result_url'], 'http://example.com/result.mp4')

    def test_check_status_running_and_failed(self):
        """PENDING → RUNNING；FAILED 取 output.message"""
        driver = _create_driver(Wan3AutodlV1Driver)

        with patch.object(driver, '_request', return_value={
            "output": {"task_id": "t1", "task_status": "PENDING"}
        }):
            self.assertEqual(driver.check_status('t1')['status'], 'RUNNING')

        with patch.object(driver, '_request', return_value={
            "output": {"task_id": "t1", "task_status": "FAILED",
                       "code": "ContentFiltered", "message": "内容审核未通过"}
        }):
            result = driver.check_status('t1')
        self.assertEqual(result['status'], 'FAILED')
        self.assertIn('内容审核未通过', result['error'])


# ============================================================
# 子类元数据测试
# ============================================================
class TestWan3AutodlSubclasses(unittest.TestCase):
    """测试三个驱动类的 MODEL / driver_type / driver_name"""

    def test_i2v_subclass(self):
        driver = _create_driver(Wan3AutodlV1Driver)
        self.assertEqual(driver.MODEL, 'wan3.0-video')
        self.assertEqual(driver.driver_type, 40)
        self.assertEqual(driver.driver_name, 'wan3_video_autodl_v1')

    def test_r2v_subclass(self):
        driver = _create_driver(Wan3AutodlR2VV1Driver)
        self.assertEqual(driver.MODEL, 'wan3.0-video')
        self.assertEqual(driver.driver_type, 41)
        self.assertEqual(driver.driver_name, 'wan3_video_autodl_r2v_v1')

    def test_t2v_subclass(self):
        driver = _create_driver(Wan3AutodlT2VV1Driver)
        self.assertEqual(driver.MODEL, 'wan3.0-video')
        self.assertEqual(driver.driver_type, 39)
        self.assertEqual(driver.driver_name, 'wan3_video_autodl_t2v_v1')

    def test_implementation_id_mapping_registered(self):
        """实现方名称到 ID 的映射已注册（防漏改 IMPLEMENTATION_TO_ID）"""
        from config.unified_config import IMPLEMENTATION_TO_ID, DriverImplementationId

        self.assertEqual(
            IMPLEMENTATION_TO_ID['wan3_video_autodl_v1'],
            DriverImplementationId.WAN3_VIDEO_AUTODL_V1,
        )
        self.assertEqual(
            IMPLEMENTATION_TO_ID['wan3_video_autodl_r2v_v1'],
            DriverImplementationId.WAN3_VIDEO_AUTODL_R2V_V1,
        )
        self.assertEqual(
            IMPLEMENTATION_TO_ID['wan3_video_autodl_t2v_v1'],
            DriverImplementationId.WAN3_VIDEO_AUTODL_T2V_V1,
        )


# ============================================================
# 高速版（wan3.0-video-prime）测试
# ============================================================
class TestWan3AutodlPrime(unittest.TestCase):
    """测试 AutoDL 高速版驱动：模型名、与标准版区分、复用 autodl_cheap 密钥与端点"""

    def test_prime_i2v_subclass(self):
        driver = _create_driver(Wan3VideoPrimeAutodlV1Driver)
        self.assertEqual(driver.MODEL, 'wan3.0-video-prime')
        self.assertEqual(driver.driver_type, 40)
        self.assertEqual(driver.driver_name, 'wan3_video_prime_autodl_v1')

    def test_prime_r2v_subclass(self):
        driver = _create_driver(Wan3VideoPrimeAutodlR2VV1Driver)
        self.assertEqual(driver.MODEL, 'wan3.0-video-prime')
        self.assertEqual(driver.driver_type, 41)
        self.assertEqual(driver.driver_name, 'wan3_video_prime_autodl_r2v_v1')

    def test_prime_t2v_subclass(self):
        driver = _create_driver(Wan3VideoPrimeAutodlT2VV1Driver)
        self.assertEqual(driver.MODEL, 'wan3.0-video-prime')
        self.assertEqual(driver.driver_type, 39)
        self.assertEqual(driver.driver_name, 'wan3_video_prime_autodl_t2v_v1')

    def test_prime_reuses_autodl_cheap_key_and_forward_base_url(self):
        """prime 与标准版复用同一 autodl_cheap.api_key 与固定转发端点，无需业务空间"""
        driver = _create_driver(Wan3VideoPrimeAutodlV1Driver, autodl_cheap_key='token-prime')
        self.assertEqual(driver._api_key, 'token-prime')
        self.assertEqual(driver._base_url, AUTODL_ALIYUN_WAN3_API_BASE)

    def test_prime_missing_autodl_cheap_key_raises(self):
        """prime 的特惠广场密钥为空时同样抛 DriverConfigError"""
        with patch(_AUTODL_CONFIG_NS, return_value=''), \
             patch(_DASHSCOPE_CONFIG_NS, return_value=30), \
             patch(_DASHSCOPE_GET_CONFIG_NS, return_value={}):
            with self.assertRaises(DriverConfigError):
                Wan3VideoPrimeAutodlV1Driver()

    def test_prime_i2v_request_uses_prime_model(self):
        """prime i2v 提交请求 model 字段为 wan3.0-video-prime（区别于标准版）"""
        driver = _create_driver(Wan3VideoPrimeAutodlV1Driver)
        ai_tool = _make_ai_tool(prompt='一只猫在跳舞', duration=5)
        with patch.object(driver, 'get_first_last_frames',
                          return_value=('http://example.com/first.jpg', None)), \
             patch.object(driver, '_upload_media_to_cdn',
                          side_effect=lambda urls, t: urls):
            result = driver.build_create_request(ai_tool)

        self.assertEqual(result['json']['model'], 'wan3.0-video-prime')
        # 鉴权与端点与标准版一致
        self.assertIn('/services/aigc/video-generation/video-synthesis', result['url'])
        self.assertTrue(result['url'].startswith(AUTODL_ALIYUN_WAN3_API_BASE))

    def test_prime_implementation_id_mapping_registered(self):
        """prime 实现方 ID 已注册（148/149/150）"""
        from config.unified_config import IMPLEMENTATION_TO_ID, DriverImplementationId

        self.assertEqual(
            IMPLEMENTATION_TO_ID['wan3_video_prime_autodl_v1'],
            DriverImplementationId.WAN3_VIDEO_PRIME_AUTODL_V1,
        )
        self.assertEqual(
            IMPLEMENTATION_TO_ID['wan3_video_prime_autodl_r2v_v1'],
            DriverImplementationId.WAN3_VIDEO_PRIME_AUTODL_R2V_V1,
        )
        self.assertEqual(
            IMPLEMENTATION_TO_ID['wan3_video_prime_autodl_t2v_v1'],
            DriverImplementationId.WAN3_VIDEO_PRIME_AUTODL_T2V_V1,
        )
        self.assertEqual(int(DriverImplementationId.WAN3_VIDEO_PRIME_AUTODL_V1), 148)
        self.assertEqual(int(DriverImplementationId.WAN3_VIDEO_PRIME_AUTODL_R2V_V1), 149)
        self.assertEqual(int(DriverImplementationId.WAN3_VIDEO_PRIME_AUTODL_T2V_V1), 150)

    def test_prime_and_standard_registered_in_task_implementations(self):
        """prime 与标准版均注册进三个 wan3 任务的 implementations 列表"""
        from config.unified_config import (
            UnifiedConfigRegistry, DriverImplementation, TaskTypeId,
        )
        for task_id, prime_impl, std_impl in [
            (TaskTypeId.WAN3_IMAGE_TO_VIDEO,
             DriverImplementation.WAN3_VIDEO_PRIME_AUTODL_V1,
             DriverImplementation.WAN3_VIDEO_AUTODL_V1),
            (TaskTypeId.WAN3_REFERENCE_TO_VIDEO,
             DriverImplementation.WAN3_VIDEO_PRIME_AUTODL_R2V_V1,
             DriverImplementation.WAN3_VIDEO_AUTODL_R2V_V1),
            (TaskTypeId.WAN3_TEXT_TO_VIDEO,
             DriverImplementation.WAN3_VIDEO_PRIME_AUTODL_T2V_V1,
             DriverImplementation.WAN3_VIDEO_AUTODL_T2V_V1),
        ]:
            config = UnifiedConfigRegistry.get_by_id(int(task_id))
            self.assertIn(std_impl, config.implementations)
            self.assertIn(prime_impl, config.implementations)


if __name__ == '__main__':
    unittest.main()
