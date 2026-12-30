"""
Seedance 2.6 / 2.6 Flash 火山引擎驱动单元测试
纯单元测试，不依赖数据库，使用 mock 替代所有外部依赖

测试结构：
- 初始化（model_name / driver_type / impl_name）
- build_create_request 的 model 字段与 2.5 接口兼容性
- 音频预算类属性（2.6 = 30s / 10 段；2.6 Flash = 30s / 5 段）
- 可选生成参数：output_format / web_search / omni_reference_task_type 透传；
  bitrate_mode 一律不下发（官方创建视频生成任务 API 参数表已无该项）
- 视频编辑自动判定（VIDEO_EDIT_BILLING_TASK_TYPES 含 Task 66 / 67）
- 注册表：实现方 ID、分辨率档位、算力表首尾档
"""
import os
import sys
import unittest
from unittest.mock import patch, MagicMock

# 必须在导入会触发 model/database 的模块前，给 config_unit.yml 塞进一个最小配置缓存。
os.environ.setdefault("comfyui_env", "unit")
from config import config_util  # noqa: E402

config_util._config_cache["config_unit.yml"] = {
    "database": {
        "host": "localhost",
        "port": 3306,
        "user": "root",
        "password": "",
        "database": "unit",
    },
    "server": {},
    "file_storage": {},
}

# Mock 外部依赖（在 import driver 之前；stub 随 with 块结束自动恢复，
# driver 模块导入后已缓存，继续持有 stub 模块的属性引用）
from tests.base.test_isolation import stub_modules  # noqa: E402

with stub_modules({
    'utils.sentry_util': MagicMock(),
    'utils.image_upload_utils': MagicMock(),
}):
    from task.visual_drivers.seedance_volcengine_v1_driver import (  # noqa: E402
        Seedance26FlashVolcengineV1Driver,
        Seedance26VolcengineV1Driver,
    )


def _create_driver(driver_cls):
    """创建 2.6 / 2.6 Flash 驱动实例（mock 所有外部依赖）"""
    with patch('task.visual_drivers.seedance_volcengine_v1_driver.get_dynamic_config_value') as mock_config, \
         patch('task.visual_drivers.seedance_volcengine_v1_driver.get_config', return_value={}):

        def side_effect(*keys, default=None):
            key_map = {
                ('volcengine', 'api_key'): 'test_api_key',
                ('timeout', 'request_timeout'): 30,
                ('server', 'is_local'): False,
                ('test_mode', 'enabled'): False,
                ('test_mode', 'mock_videos'): {},
            }
            return key_map.get(keys, default)

        mock_config.side_effect = side_effect
        return driver_cls()


def _make_tool(prompt='一只猫在草地上奔跑', extra_config=None, duration=5,
               ratio='9:16', video_path=None, reference_images=None, audio_path=None):
    """创建模拟的 ai_tool 对象（文生视频默认形态）"""
    tool = MagicMock()
    tool.id = 1001
    tool.prompt = prompt
    tool.image_path = None
    tool.extra_config = extra_config
    tool.duration = duration
    tool.reference_images = reference_images
    tool.audio_path = audio_path
    tool.video_path = video_path
    tool.ratio = ratio
    return tool


class TestSeedance26DriverInit(unittest.TestCase):
    """Seedance 2.6 驱动初始化测试"""

    def test_init_constants(self):
        """模型名 / 任务类型 / 实现方应为 2.6 专属值"""
        from config.unified_config import TaskTypeId, DriverImplementation
        driver = _create_driver(Seedance26VolcengineV1Driver)

        self.assertEqual(driver._model, 'doubao-seedance-2-6-261215')
        self.assertEqual(driver.driver_type, TaskTypeId.SEEDANCE_2_6_IMAGE_TO_VIDEO)
        self.assertEqual(driver.driver_name, DriverImplementation.SEEDANCE_2_6_VOLCENGINE_V1)

    def test_audio_budget(self):
        """2.6 参考音频预算：总时长 30s / 10 段"""
        driver = _create_driver(Seedance26VolcengineV1Driver)

        self.assertEqual(driver.R2V_AUDIO_MAX_TOTAL_SECONDS, 30.0)
        self.assertEqual(driver.R2V_AUDIO_MAX_COUNT, 10)


class TestSeedance26FlashDriverInit(unittest.TestCase):
    """Seedance 2.6 Flash 驱动初始化测试"""

    def test_init_constants(self):
        """模型名 / 任务类型 / 实现方应为 2.6 Flash 专属值"""
        from config.unified_config import TaskTypeId, DriverImplementation
        driver = _create_driver(Seedance26FlashVolcengineV1Driver)

        self.assertEqual(driver._model, 'doubao-seedance-2-6-flash-261215')
        self.assertEqual(driver.driver_type, TaskTypeId.SEEDANCE_2_6_FLASH_IMAGE_TO_VIDEO)
        self.assertEqual(driver.driver_name, DriverImplementation.SEEDANCE_2_6_FLASH_VOLCENGINE_V1)

    def test_audio_budget(self):
        """2.6 Flash 参考音频预算：总时长 30s / 5 段（官方上限 5 个）"""
        driver = _create_driver(Seedance26FlashVolcengineV1Driver)

        self.assertEqual(driver.R2V_AUDIO_MAX_TOTAL_SECONDS, 30.0)
        self.assertEqual(driver.R2V_AUDIO_MAX_COUNT, 5)


class TestSeedance26BuildRequest(unittest.TestCase):
    """Seedance 2.6 请求构建测试"""

    def setUp(self):
        self.driver = _create_driver(Seedance26VolcengineV1Driver)

    def test_build_create_request_uses_26_model(self):
        """文生视频 payload 的 model 字段应为 2.6 快照（接口与 2.5 兼容）"""
        payload = self.driver.build_create_request(_make_tool())['json']

        self.assertEqual(payload['model'], 'doubao-seedance-2-6-261215')
        self.assertEqual(payload['duration'], 5)
        self.assertEqual(payload['ratio'], '9:16')

    def test_output_format_mov_passes_through(self):
        payload = self.driver.build_create_request(
            _make_tool(extra_config={'output_format': 'mov'})
        )['json']
        self.assertEqual(payload['output_format'], 'mov')

    def test_output_format_invalid_ignored(self):
        """非法 output_format 告警后忽略，不 fail 任务"""
        payload = self.driver.build_create_request(
            _make_tool(extra_config={'output_format': 'avi'})
        )['json']
        self.assertNotIn('output_format', payload)

    def test_bitrate_mode_never_sent(self):
        """官方创建接口参数表已无 bitrate_mode：合法值也不下发（不下发即不会 400）"""
        payload = self.driver.build_create_request(
            _make_tool(extra_config={'bitrate_mode': 'high'})
        )['json']
        self.assertNotIn('bitrate_mode', payload)

    def test_bitrate_mode_invalid_also_not_sent(self):
        payload = self.driver.build_create_request(
            _make_tool(extra_config={'bitrate_mode': 'ultra'})
        )['json']
        self.assertNotIn('bitrate_mode', payload)

    def test_web_search_true_adds_tools(self):
        payload = self.driver.build_create_request(
            _make_tool(extra_config={'web_search': True})
        )['json']
        self.assertEqual(payload['tools'], [{'type': 'web_search'}])

    def test_web_search_absent_no_tools(self):
        payload = self.driver.build_create_request(_make_tool(extra_config={}))['json']
        self.assertNotIn('tools', payload)

    def test_explicit_reference_passes_through(self):
        payload = self.driver.build_create_request(
            _make_tool(extra_config={'omni_reference_task_type': 'reference'})
        )['json']
        self.assertEqual(payload['omni_reference_task_type'], 'reference')
        self.assertEqual(payload['ratio'], '9:16')
        self.assertEqual(payload['duration'], 5)

    def test_explicit_edit_forces_adaptive_and_minus_one(self):
        """显式 edit（自动判定未命中）：受接口约束，强制 ratio=adaptive、duration=-1"""
        payload = self.driver.build_create_request(
            _make_tool(extra_config={'omni_reference_task_type': 'edit'}, duration=10)
        )['json']
        self.assertEqual(payload['omni_reference_task_type'], 'edit')
        self.assertEqual(payload['ratio'], 'adaptive')
        self.assertEqual(payload['duration'], -1)

    def test_explicit_auto_not_sent(self):
        payload = self.driver.build_create_request(
            _make_tool(extra_config={'omni_reference_task_type': 'auto'})
        )['json']
        self.assertNotIn('omni_reference_task_type', payload)

    @patch('task.visual_drivers.seedance_volcengine_v1_driver.prepare_seedance_reference_video_sync',
           return_value=(True, 'http://example.com/video.mp4', None, []))
    @patch('task.visual_drivers.seedance_volcengine_v1_driver.upload_media_to_cdn_sync')
    def test_auto_edit_detection_hits(self, mock_upload_cdn, mock_prepare):
        """2.6 已在 VIDEO_EDIT_BILLING_TASK_TYPES：恰 1 个参考视频自动命中视频编辑，
        下发 edit / adaptive / -1（驱动与计价层同源）"""
        mock_upload_cdn.return_value = (True, 'https://cdn.example.com/ref.mp4', None)
        tool = _make_tool(
            prompt='把视频里的背景换成海边',
            extra_config={'image_mode': 'multi_reference'},
            video_path='http://example.com/ref.mp4',
        )
        payload = self.driver.build_create_request(tool)['json']
        self.assertEqual(payload['omni_reference_task_type'], 'edit')
        self.assertEqual(payload['ratio'], 'adaptive')
        self.assertEqual(payload['duration'], -1)

    @patch('task.visual_drivers.seedance_volcengine_v1_driver.prepare_seedance_reference_video_sync',
           return_value=(True, 'http://example.com/video.mp4', None, []))
    @patch('task.visual_drivers.seedance_volcengine_v1_driver.upload_media_to_cdn_sync')
    def test_auto_edit_wins_over_conflicting_explicit_value(self, mock_upload_cdn, mock_prepare):
        """自动编辑判定命中时，显式冲突值（reference）不得覆盖 edit"""
        mock_upload_cdn.return_value = (True, 'https://cdn.example.com/ref.mp4', None)
        tool = _make_tool(
            prompt='把视频里的背景换成海边',
            extra_config={'image_mode': 'multi_reference',
                          'omni_reference_task_type': 'reference'},
            video_path='http://example.com/ref.mp4',
        )
        payload = self.driver.build_create_request(tool)['json']
        self.assertEqual(payload['omni_reference_task_type'], 'edit')
        self.assertEqual(payload['ratio'], 'adaptive')
        self.assertEqual(payload['duration'], -1)


class TestSeedance26FlashBuildRequest(unittest.TestCase):
    """Seedance 2.6 Flash 请求构建测试"""

    def setUp(self):
        self.driver = _create_driver(Seedance26FlashVolcengineV1Driver)

    def test_build_create_request_uses_flash_model(self):
        payload = self.driver.build_create_request(_make_tool())['json']
        self.assertEqual(payload['model'], 'doubao-seedance-2-6-flash-261215')

    def test_bitrate_mode_never_sent(self):
        """Flash 继承 2.6 钩子：同样不下发 bitrate_mode"""
        payload = self.driver.build_create_request(
            _make_tool(extra_config={'bitrate_mode': 'high'})
        )['json']
        self.assertNotIn('bitrate_mode', payload)

    def test_optional_params_still_pass_through(self):
        payload = self.driver.build_create_request(
            _make_tool(extra_config={'output_format': 'mov', 'web_search': True})
        )['json']
        self.assertEqual(payload['output_format'], 'mov')
        self.assertEqual(payload['tools'], [{'type': 'web_search'}])


class TestSeedance26Registry(unittest.TestCase):
    """注册表：任务类型 / 实现方 ID / 分辨率档位 / 算力表"""

    def test_task_and_implementation_registration(self):
        from config.unified_config import (
            UnifiedConfigRegistry, IMPLEMENTATION_TO_ID, IMPLEMENTATION_FROM_ID,
            TaskTypeId, DriverImplementationId,
        )

        task = UnifiedConfigRegistry.get_by_id(TaskTypeId.SEEDANCE_2_6_IMAGE_TO_VIDEO)
        self.assertIsNotNone(task)
        self.assertEqual(task.short_key, 'seedance_2_6')
        self.assertEqual(
            task.implementations,
            ['seedance_2_6_volcengine_v1', 'seedance_2_6_topenrouter_v1'],
        )
        # 输出时长官方下限 4s、最长 30s
        self.assertEqual(min(task.supported_durations), 4)
        self.assertEqual(max(task.supported_durations), 30)

        impl = UnifiedConfigRegistry.get_implementation('seedance_2_6_volcengine_v1')
        self.assertIsNotNone(impl)
        self.assertEqual(impl.driver_class, 'Seedance26VolcengineV1Driver')
        self.assertEqual(impl.required_config_keys, ['volcengine.api_key'])
        # 2.6 官方不支持 480P
        self.assertEqual(
            [r['value'] for r in impl.supported_video_resolutions],
            ['720P', '1080P', '4K'],
        )
        # ID 155 正反向映射
        self.assertEqual(
            IMPLEMENTATION_TO_ID['seedance_2_6_volcengine_v1'],
            DriverImplementationId.SEEDANCE_2_6_VOLCENGINE_V1,
        )
        self.assertEqual(
            IMPLEMENTATION_FROM_ID[DriverImplementationId.SEEDANCE_2_6_VOLCENGINE_V1],
            'seedance_2_6_volcengine_v1',
        )

    def test_flash_implementation_registration(self):
        from config.unified_config import (
            UnifiedConfigRegistry, IMPLEMENTATION_TO_ID, TaskTypeId,
            DriverImplementationId,
        )

        task = UnifiedConfigRegistry.get_by_id(TaskTypeId.SEEDANCE_2_6_FLASH_IMAGE_TO_VIDEO)
        self.assertIsNotNone(task)
        self.assertEqual(task.short_key, 'seedance_2_6_flash')
        self.assertEqual(task.max_multi_ref_images, 10)

        impl = UnifiedConfigRegistry.get_implementation('seedance_2_6_flash_volcengine_v1')
        self.assertIsNotNone(impl)
        self.assertEqual(impl.driver_class, 'Seedance26FlashVolcengineV1Driver')
        # 火山直连 Flash 支持 480P/720P/1080P（不支持 4K）
        self.assertEqual(
            [r['value'] for r in impl.supported_video_resolutions],
            ['480P', '720P', '1080P'],
        )
        self.assertEqual(
            IMPLEMENTATION_TO_ID['seedance_2_6_flash_volcengine_v1'],
            DriverImplementationId.SEEDANCE_2_6_FLASH_VOLCENGINE_V1,
        )

    def test_computing_power_tables(self):
        """算力表：含视频输入 30s 上限口径，4s / 30s 首尾档 + 单调递增"""
        from config.unified_config import UnifiedConfigRegistry

        expected = {
            'seedance_2_6_volcengine_v1': (772, 1361),
            'seedance_2_6_flash_volcengine_v1': (313, 551),
        }
        for name, (first, last) in expected.items():
            impl = UnifiedConfigRegistry.get_implementation(name)
            power = impl.default_computing_power
            self.assertIsInstance(power, dict, f'{name} 算力应为按时长字典')
            self.assertEqual(power.get(4), first, f'{name} 4s 算力')
            self.assertEqual(power.get(30), last, f'{name} 30s 算力')
            self.assertGreaterEqual(min(power), 4, f'{name} 算力表含 <4s 档')
            durs = sorted(power)
            for a, b in zip(durs, durs[1:]):
                self.assertLess(power[a], power[b], f'{name} 算力未随时长递增')

    def test_resolution_power_multipliers(self):
        """分辨率倍率：相对 720P 基价（每秒 token × 含视频输入单价之比）"""
        from config.unified_config import (
            UnifiedConfigRegistry, TaskTypeId, VideoResolution,
        )

        t26 = UnifiedConfigRegistry.get_by_id(TaskTypeId.SEEDANCE_2_6_IMAGE_TO_VIDEO)
        mods26 = t26.power_modifiers[0].values
        self.assertEqual(mods26[VideoResolution.P720], 1.0)
        self.assertAlmostEqual(mods26[VideoResolution.P1080], (48600 * 46) / (21600 * 42))
        self.assertAlmostEqual(mods26[VideoResolution.P4K], (194400 * 19) / (21600 * 42))
        # 2.6 官方不支持 480P：倍率表不得出现该档
        self.assertNotIn(VideoResolution.P480, mods26)

        t26f = UnifiedConfigRegistry.get_by_id(TaskTypeId.SEEDANCE_2_6_FLASH_IMAGE_TO_VIDEO)
        mods26f = t26f.power_modifiers[0].values
        self.assertAlmostEqual(mods26f[VideoResolution.P480], (9607.5 * 19) / (21600 * 17))
        self.assertEqual(mods26f[VideoResolution.P720], 1.0)
        self.assertAlmostEqual(mods26f[VideoResolution.P1080], (48600 * 15) / (21600 * 17))

    def test_video_edit_billing_and_whitelists(self):
        """视频编辑计费集合 / 视频克隆白名单 / 真人处理闸门均含 2.6 两款"""
        from config.constant import VIDEO_EDIT_BILLING_TASK_TYPES
        from config.unified_config import (
            TaskTypeId, DriverKey, VIDEO_CLONE_DRIVER_KEYS, SEEDANCE_FACE_MASK_DRIVER_KEYS,
        )

        for tid in (TaskTypeId.SEEDANCE_2_6_IMAGE_TO_VIDEO,
                    TaskTypeId.SEEDANCE_2_6_FLASH_IMAGE_TO_VIDEO):
            self.assertIn(tid, VIDEO_EDIT_BILLING_TASK_TYPES)

        for key in (DriverKey.SEEDANCE_2_6_IMAGE_TO_VIDEO,
                    DriverKey.SEEDANCE_2_6_FLASH_IMAGE_TO_VIDEO):
            self.assertIn(key, VIDEO_CLONE_DRIVER_KEYS)
            self.assertIn(key, SEEDANCE_FACE_MASK_DRIVER_KEYS)


if __name__ == '__main__':
    unittest.main()
