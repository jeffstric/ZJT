# -*- coding: utf-8 -*-
"""
Seedance 2.6 / 2.6 Flash TopenRouter（数据宝）驱动单元测试
纯单元测试，不依赖数据库，使用 mock 替代所有外部依赖

覆盖：初始化（模型名 / 任务类型 / 实现方）、v3 任务路径、提交超时、注册表
（ID 映射 / 分辨率档位 / required_config_keys）、可选参数透传与 bitrate_mode
不下发、真人素材组与模式写死、扩展状态映射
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
    from config.constant import TOPENROUTER_SUBMIT_TIMEOUT_SECONDS  # noqa: E402
    from task.visual_drivers.seedance_topenrouter_v1_driver import (  # noqa: E402
        Seedance26FlashTopenrouterV1Driver,
        Seedance26TopenrouterV1Driver,
    )


def _create_driver(driver_cls):
    """创建 2.6 / 2.6 Flash TopenRouter 驱动实例（mock 所有外部依赖）"""
    with patch('task.visual_drivers.seedance_topenrouter_v1_driver.get_dynamic_config_value') as mock_config, \
         patch('task.visual_drivers.seedance_topenrouter_v1_driver.get_config', return_value={}):

        def side_effect(*keys, default=None):
            key_map = {
                ('topenrouter', 'api_key'): 'k',
                ('topenrouter', 'base_url'): '',
                ('topenrouter', 'model_aliases'): {},
                ('timeout', 'request_timeout'): 30,
                ('server', 'is_local'): False,
                ('test_mode', 'enabled'): False,
                ('test_mode', 'mock_videos'): {},
            }
            return key_map.get(keys, default)

        mock_config.side_effect = side_effect
        return driver_cls()


def _make_ai_tool(prompt='测试提示词', image_path='http://example.com/first.jpg',
                  extra_config=None, duration=5, ratio='9:16'):
    """创建模拟的 ai_tool 对象"""
    tool = MagicMock()
    tool.id = 1001
    tool.prompt = prompt
    tool.image_path = image_path
    tool.extra_config = extra_config
    tool.duration = duration
    tool.ratio = ratio
    tool.reference_images = None
    tool.audio_path = None
    tool.video_path = None
    return tool


class TestSeedance26TopenrouterInit(unittest.TestCase):
    """初始化与类属性"""

    def test_init_constants(self):
        from config.unified_config import TaskTypeId, DriverImplementation
        driver = _create_driver(Seedance26TopenrouterV1Driver)

        self.assertEqual(driver._model, 'doubao-seedance-2-6-261215')
        self.assertEqual(driver.driver_type, TaskTypeId.SEEDANCE_2_6_IMAGE_TO_VIDEO)
        self.assertEqual(driver.driver_name, DriverImplementation.SEEDANCE_2_6_TOPENROUTER_V1)
        self.assertEqual(driver._base_url, 'https://tp-api.chinadatapay.com:8000')

    def test_flash_init_constants(self):
        from config.unified_config import TaskTypeId, DriverImplementation
        driver = _create_driver(Seedance26FlashTopenrouterV1Driver)

        self.assertEqual(driver._model, 'doubao-seedance-2-6-flash-261215')
        self.assertEqual(driver.driver_type, TaskTypeId.SEEDANCE_2_6_FLASH_IMAGE_TO_VIDEO)
        self.assertEqual(driver.driver_name, DriverImplementation.SEEDANCE_2_6_FLASH_TOPENROUTER_V1)

    def test_audio_budget(self):
        """参考音频预算：2.6 = 30s / 10 段；2.6 Flash = 30s / 5 段"""
        d26 = _create_driver(Seedance26TopenrouterV1Driver)
        self.assertEqual(d26.R2V_AUDIO_MAX_TOTAL_SECONDS, 30.0)
        self.assertEqual(d26.R2V_AUDIO_MAX_COUNT, 10)

        d26f = _create_driver(Seedance26FlashTopenrouterV1Driver)
        self.assertEqual(d26f.R2V_AUDIO_MAX_TOTAL_SECONDS, 30.0)
        self.assertEqual(d26f.R2V_AUDIO_MAX_COUNT, 5)

    def test_human_asset_group_and_fixed_mode(self):
        """真人素材挂 topenrouter 组，模式写死官方真人库透传（不读组配置）"""
        self.assertEqual(Seedance26TopenrouterV1Driver._human_asset_config_group, 'topenrouter')
        self.assertEqual(Seedance26TopenrouterV1Driver._human_asset_mode_fixed, 'asset_library')
        self.assertEqual(Seedance26FlashTopenrouterV1Driver._human_asset_config_group, 'topenrouter')
        self.assertEqual(Seedance26FlashTopenrouterV1Driver._human_asset_mode_fixed, 'asset_library')


class TestSeedance26TopenrouterTaskPath(unittest.TestCase):
    """任务路径：数据宝文档以 ark 原生 v3 路径创建/查询任务"""

    def test_uses_native_ark_task_paths(self):
        for cls in (Seedance26TopenrouterV1Driver, Seedance26FlashTopenrouterV1Driver):
            self.assertEqual(cls._create_task_path, '/api/v3/contents/generations/tasks')
            self.assertEqual(cls._query_task_path, '/api/v3/contents/generations/tasks')

    def test_legacy_models_keep_gateway_path(self):
        """回归保护：2.0 / 2.5 仍走 /v1/video/tasks，不受本次改动影响"""
        from task.visual_drivers.seedance_topenrouter_v1_driver import (
            Seedance25TopenrouterV1Driver,
            SeedanceTopenrouterV1Driver,
        )
        self.assertEqual(SeedanceTopenrouterV1Driver._create_task_path, '/v1/video/tasks')
        self.assertEqual(Seedance25TopenrouterV1Driver._create_task_path, '/v1/video/tasks')

    def test_map_task_status(self):
        """expired/cancelled → failed（继承基类）"""
        driver = _create_driver(Seedance26TopenrouterV1Driver)
        self.assertEqual(driver._map_task_status('expired'), 'failed')
        self.assertEqual(driver._map_task_status('cancelled'), 'failed')
        self.assertEqual(driver._map_task_status('running'), 'running')
        self.assertEqual(driver._map_task_status('succeeded'), 'succeeded')


class TestSeedance26TopenrouterBuildRequest(unittest.TestCase):
    """请求构建：模型名 / 路径 / 提交超时 / 可选参数"""

    @patch('task.visual_drivers.seedance_volcengine_v1_driver.compress_and_upload_image_sync')
    def test_build_create_request(self, mock_compress):
        mock_compress.return_value = (True, 'https://cdn.example.com/first.png', None)
        driver = _create_driver(Seedance26TopenrouterV1Driver)
        result = driver.build_create_request(
            _make_ai_tool(extra_config={'image_mode': 'first_last_frame'})
        )

        self.assertEqual(result['json']['model'], 'doubao-seedance-2-6-261215')
        self.assertTrue(result['url'].endswith('/api/v3/contents/generations/tasks'))
        self.assertNotIn('/v1/video/tasks', result['url'])
        self.assertEqual(result['timeout'], TOPENROUTER_SUBMIT_TIMEOUT_SECONDS)

    @patch('task.visual_drivers.seedance_volcengine_v1_driver.compress_and_upload_image_sync')
    def test_flash_build_create_request(self, mock_compress):
        mock_compress.return_value = (True, 'https://cdn.example.com/first.png', None)
        driver = _create_driver(Seedance26FlashTopenrouterV1Driver)
        result = driver.build_create_request(
            _make_ai_tool(extra_config={'image_mode': 'first_last_frame'})
        )

        self.assertEqual(result['json']['model'], 'doubao-seedance-2-6-flash-261215')
        self.assertTrue(result['url'].endswith('/api/v3/contents/generations/tasks'))
        self.assertEqual(result['timeout'], TOPENROUTER_SUBMIT_TIMEOUT_SECONDS)

    def test_optional_params_pass_through_without_bitrate_mode(self):
        """第二基座引入 2.6 可选参数钩子：output_format / web_search 透传；
        bitrate_mode 一律不下发（官方创建接口参数表已无该项）"""
        driver = _create_driver(Seedance26TopenrouterV1Driver)
        ai_tool = _make_ai_tool(image_path=None, extra_config={
            'output_format': 'mov',
            'bitrate_mode': 'high',
            'web_search': True,
        })
        payload = driver.build_create_request(ai_tool)['json']

        self.assertEqual(payload['output_format'], 'mov')
        self.assertEqual(payload['tools'], [{'type': 'web_search'}])
        self.assertNotIn('bitrate_mode', payload)


class TestSeedance26TopenrouterRegistry(unittest.TestCase):
    """实现方注册表（ID 映射 / 分辨率档位 / 依赖配置键）"""

    def test_factory_registration(self):
        from config.unified_config import (
            UnifiedConfigRegistry, IMPLEMENTATION_TO_ID, IMPLEMENTATION_FROM_ID,
            TaskTypeId, DriverImplementationId,
        )

        impl = UnifiedConfigRegistry.get_implementation('seedance_2_6_topenrouter_v1')
        self.assertIsNotNone(impl)
        self.assertEqual(impl.driver_class, 'Seedance26TopenrouterV1Driver')
        self.assertEqual(impl.required_config_keys, ['topenrouter.api_key'])
        self.assertEqual(
            [r['value'] for r in impl.supported_video_resolutions],
            ['720P', '1080P', '4K'],
        )
        self.assertEqual(
            IMPLEMENTATION_TO_ID['seedance_2_6_topenrouter_v1'],
            DriverImplementationId.SEEDANCE_2_6_TOPENROUTER_V1,
        )
        self.assertEqual(
            IMPLEMENTATION_FROM_ID[DriverImplementationId.SEEDANCE_2_6_TOPENROUTER_V1],
            'seedance_2_6_topenrouter_v1',
        )
        task_config = UnifiedConfigRegistry.get_by_id(TaskTypeId.SEEDANCE_2_6_IMAGE_TO_VIDEO)
        self.assertIn('seedance_2_6_topenrouter_v1', task_config.implementations)

    def test_flash_factory_registration(self):
        from config.unified_config import (
            UnifiedConfigRegistry, IMPLEMENTATION_TO_ID, IMPLEMENTATION_FROM_ID,
            TaskTypeId, DriverImplementationId,
        )

        impl = UnifiedConfigRegistry.get_implementation('seedance_2_6_flash_topenrouter_v1')
        self.assertIsNotNone(impl)
        self.assertEqual(impl.driver_class, 'Seedance26FlashTopenrouterV1Driver')
        self.assertEqual(impl.required_config_keys, ['topenrouter.api_key'])
        # 数据宝接口文档仅列 720p / 1080p：按文档收窄档位（不含 480P）
        self.assertEqual(
            [r['value'] for r in impl.supported_video_resolutions],
            ['720P', '1080P'],
        )
        self.assertEqual(
            IMPLEMENTATION_TO_ID['seedance_2_6_flash_topenrouter_v1'],
            DriverImplementationId.SEEDANCE_2_6_FLASH_TOPENROUTER_V1,
        )
        self.assertEqual(
            IMPLEMENTATION_FROM_ID[DriverImplementationId.SEEDANCE_2_6_FLASH_TOPENROUTER_V1],
            'seedance_2_6_flash_topenrouter_v1',
        )
        task_config = UnifiedConfigRegistry.get_by_id(TaskTypeId.SEEDANCE_2_6_FLASH_IMAGE_TO_VIDEO)
        self.assertIn('seedance_2_6_flash_topenrouter_v1', task_config.implementations)

    def test_implementation_ids_unique(self):
        """2.6 四个实现方 ID 互不重复，且不与既有实现方撞号"""
        from config.unified_config import IMPLEMENTATION_TO_ID

        names = [
            'seedance_2_6_volcengine_v1',
            'seedance_2_6_flash_volcengine_v1',
            'seedance_2_6_topenrouter_v1',
            'seedance_2_6_flash_topenrouter_v1',
        ]
        ids = [IMPLEMENTATION_TO_ID[n] for n in names]
        self.assertEqual(len(set(ids)), 4)
        others = {v: k for k, v in IMPLEMENTATION_TO_ID.items() if k not in names}
        for name, impl_id in zip(names, ids):
            self.assertNotIn(impl_id, others, f'{name} 与 {others.get(impl_id)} 撞号')


if __name__ == '__main__':
    unittest.main()
