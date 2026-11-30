"""
Seedance 2.5 Flash 火山引擎驱动单元测试
纯单元测试，不依赖数据库，使用 mock 替代所有外部依赖

测试结构：
- 初始化（model_name / driver_type / impl_name）
- build_create_request 的 model 字段与 2.5 接口兼容性
- 2.5 音频预算类属性继承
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
        Seedance25FlashVolcengineV1Driver,
    )


def _create_flash_driver():
    """创建 Seedance25FlashVolcengineV1Driver 实例（mock 所有外部依赖）"""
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
        return Seedance25FlashVolcengineV1Driver()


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


class TestSeedance25FlashDriverInit(unittest.TestCase):
    """Seedance 2.5 Flash 驱动初始化测试"""

    def test_init_constants(self):
        """模型名 / 任务类型 / 实现方应为 Flash 专属值"""
        from config.unified_config import TaskTypeId, DriverImplementation
        driver = _create_flash_driver()

        self.assertEqual(driver._model, 'doubao-seedance-2-5-flash-261115')
        self.assertEqual(driver.driver_type, TaskTypeId.SEEDANCE_2_5_FLASH_IMAGE_TO_VIDEO)
        self.assertEqual(driver.driver_name, DriverImplementation.SEEDANCE_2_5_FLASH_VOLCENGINE_V1)

    def test_inherits_25_audio_budget(self):
        """接口与 2.5 完全兼容：音频预算沿用 30s / 10 条"""
        driver = _create_flash_driver()

        self.assertEqual(driver.R2V_AUDIO_MAX_TOTAL_SECONDS, 30.0)
        self.assertEqual(driver.R2V_AUDIO_MAX_COUNT, 10)


class TestSeedance25FlashBuildRequest(unittest.TestCase):
    """Seedance 2.5 Flash 请求构建测试"""

    def test_build_create_request_uses_flash_model(self):
        """文生视频 payload 的 model 字段应为 flash 快照（接口与 2.5 兼容）"""
        driver = _create_flash_driver()

        tool = MagicMock()
        tool.id = 1001
        tool.prompt = '一只猫在草地上奔跑'
        tool.image_path = None
        tool.extra_config = None
        tool.duration = 5
        tool.reference_images = None
        tool.audio_path = None
        tool.video_path = None
        tool.ratio = '9:16'

        req = driver.build_create_request(tool)

        self.assertEqual(req['json']['model'], 'doubao-seedance-2-5-flash-261115')
        self.assertEqual(req['json']['duration'], 5)
        self.assertEqual(req['json']['ratio'], '9:16')


class TestSeedance25FlashOptionalParams(unittest.TestCase):
    """Seedance 2.5 Flash 可选生成参数透传（接口文档 3.1 节，extra_config 白名单校验）"""

    def setUp(self):
        self.driver = _create_flash_driver()

    def test_output_format_mov_passes_through(self):
        tool = _make_tool(extra_config={'output_format': 'mov'})
        payload = self.driver.build_create_request(tool)['json']
        self.assertEqual(payload['output_format'], 'mov')

    def test_output_format_invalid_ignored(self):
        """非法 output_format 告警后忽略，不 fail 任务"""
        tool = _make_tool(extra_config={'output_format': 'avi'})
        payload = self.driver.build_create_request(tool)['json']
        self.assertNotIn('output_format', payload)

    def test_bitrate_mode_high_passes_through(self):
        tool = _make_tool(extra_config={'bitrate_mode': 'high'})
        payload = self.driver.build_create_request(tool)['json']
        self.assertEqual(payload['bitrate_mode'], 'high')

    def test_bitrate_mode_invalid_ignored(self):
        tool = _make_tool(extra_config={'bitrate_mode': 'ultra'})
        payload = self.driver.build_create_request(tool)['json']
        self.assertNotIn('bitrate_mode', payload)

    def test_web_search_true_adds_tools(self):
        tool = _make_tool(extra_config={'web_search': True})
        payload = self.driver.build_create_request(tool)['json']
        self.assertEqual(payload['tools'], [{'type': 'web_search'}])

    def test_web_search_absent_no_tools(self):
        tool = _make_tool(extra_config={})
        payload = self.driver.build_create_request(tool)['json']
        self.assertNotIn('tools', payload)


class TestSeedance25FlashOmniReferenceTaskType(unittest.TestCase):
    """Seedance 2.5 Flash 显式 omni_reference_task_type（auto/reference/edit/extend）"""

    def setUp(self):
        self.driver = _create_flash_driver()

    def test_explicit_reference_passes_through(self):
        tool = _make_tool(extra_config={'omni_reference_task_type': 'reference'})
        payload = self.driver.build_create_request(tool)['json']
        self.assertEqual(payload['omni_reference_task_type'], 'reference')
        # reference 无 edit 约束，保留用户比例/时长
        self.assertEqual(payload['ratio'], '9:16')
        self.assertEqual(payload['duration'], 5)

    def test_explicit_extend_passes_through(self):
        tool = _make_tool(extra_config={'omni_reference_task_type': 'extend'})
        payload = self.driver.build_create_request(tool)['json']
        self.assertEqual(payload['omni_reference_task_type'], 'extend')

    def test_explicit_edit_forces_adaptive_and_minus_one(self):
        """显式 edit（自动判定未命中）：受接口约束，强制 ratio=adaptive、duration=-1"""
        tool = _make_tool(extra_config={'omni_reference_task_type': 'edit'}, duration=10)
        payload = self.driver.build_create_request(tool)['json']
        self.assertEqual(payload['omni_reference_task_type'], 'edit')
        self.assertEqual(payload['ratio'], 'adaptive')
        self.assertEqual(payload['duration'], -1)

    def test_explicit_auto_not_sent(self):
        """auto 为缺省行为，不显式上送"""
        tool = _make_tool(extra_config={'omni_reference_task_type': 'auto'})
        payload = self.driver.build_create_request(tool)['json']
        self.assertNotIn('omni_reference_task_type', payload)

    def test_explicit_invalid_value_ignored(self):
        tool = _make_tool(extra_config={'omni_reference_task_type': 'bogus'})
        payload = self.driver.build_create_request(tool)['json']
        self.assertNotIn('omni_reference_task_type', payload)

    @patch('task.visual_drivers.seedance_volcengine_v1_driver.prepare_seedance_reference_video_sync',
           return_value=(True, 'http://example.com/video.mp4', None, []))
    @patch('task.visual_drivers.seedance_volcengine_v1_driver.upload_media_to_cdn_sync')
    def test_auto_edit_detection_hits_for_flash(self, mock_upload_cdn, mock_prepare):
        """Flash 已在 VIDEO_EDIT_BILLING_TASK_TYPES：恰 1 个参考视频自动命中
        视频编辑，下发 edit / adaptive / -1（驱动与计价层同源，无需 mock 谓词）"""
        mock_upload_cdn.return_value = (True, 'https://cdn.example.com/ref.mp4', None)
        tool = _make_tool(
            prompt='把视频里的背景换成海边',
            extra_config={'image_mode': 'multi_reference'},
            video_path='http://example.com/ref.mp4',
            ratio='9:16',
            duration=5,
        )
        payload = self.driver.build_create_request(tool)['json']
        self.assertEqual(payload['omni_reference_task_type'], 'edit')
        self.assertEqual(payload['ratio'], 'adaptive')
        self.assertEqual(payload['duration'], -1)

    @patch('task.visual_drivers.seedance_volcengine_v1_driver.prepare_seedance_reference_video_sync',
           return_value=(True, 'http://example.com/video.mp4', None, []))
    @patch('task.visual_drivers.seedance_volcengine_v1_driver.upload_media_to_cdn_sync')
    def test_auto_edit_wins_over_conflicting_explicit_value(self, mock_upload_cdn, mock_prepare):
        """自动编辑判定命中时，显式冲突值（reference）不得覆盖 edit：
        否则 API 按 edit 下发、算力按用户时长扣，驱动与计价层错位"""
        mock_upload_cdn.return_value = (True, 'https://cdn.example.com/ref.mp4', None)
        tool = _make_tool(
            prompt='把视频里的背景换成海边',
            extra_config={'image_mode': 'multi_reference',
                          'omni_reference_task_type': 'reference'},
            video_path='http://example.com/ref.mp4',
            ratio='9:16',
            duration=5,
        )
        payload = self.driver.build_create_request(tool)['json']
        self.assertEqual(payload['omni_reference_task_type'], 'edit')
        self.assertEqual(payload['ratio'], 'adaptive')
        self.assertEqual(payload['duration'], -1)


if __name__ == '__main__':
    unittest.main()
