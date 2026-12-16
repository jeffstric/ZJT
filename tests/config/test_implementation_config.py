"""
实现方配置相关单元测试
测试 UnifiedConfigRegistry 的实现方管理功能和 ImplementationConfig 类
"""
import unittest
from unittest.mock import patch, MagicMock


class TestUnifiedConfigRegistryImplementations(unittest.TestCase):
    """UnifiedConfigRegistry 实现方管理功能测试"""

    def setUp(self):
        """测试前准备"""
        # 导入模块
        from config.unified_config import UnifiedConfigRegistry, ALL_IMPLEMENTATIONS, init_unified_config

        # 重新初始化配置（确保干净状态）
        self._registry_snapshot = UnifiedConfigRegistry.snapshot()
        UnifiedConfigRegistry.restore()

        # 初始化基础配置
        init_unified_config()

    def tearDown(self):
        """测试后清理"""
        from config.unified_config import UnifiedConfigRegistry
        UnifiedConfigRegistry.restore(getattr(self, "_registry_snapshot", None))

    def test_get_implementation_existing(self):
        """测试获取已存在的实现方配置"""
        from config.unified_config import UnifiedConfigRegistry

        impl = UnifiedConfigRegistry.get_implementation('sora2_duomi_v1')
        self.assertIsNotNone(impl)
        self.assertEqual(impl.name, 'sora2_duomi_v1')
        self.assertEqual(impl.display_name, '多米')

    def test_get_implementation_non_existing(self):
        """测试获取不存在的实现方配置"""
        from config.unified_config import UnifiedConfigRegistry

        impl = UnifiedConfigRegistry.get_implementation('nonexistent_impl')
        self.assertIsNone(impl)

    def test_get_all_implementations(self):
        """测试获取所有实现方配置"""
        from config.unified_config import UnifiedConfigRegistry

        all_impls = UnifiedConfigRegistry.get_all_implementations()
        self.assertIsInstance(all_impls, dict)
        self.assertGreater(len(all_impls), 0)

        # 验证包含已知的实现方
        self.assertIn('sora2_duomi_v1', all_impls)
        self.assertIn('gemini_duomi_v1', all_impls)
        self.assertIn('seedream5_volcengine_v1', all_impls)
        self.assertIn('seedance_2_5_huimengi_v1', all_impls)

    def test_get_enabled_implementations(self):
        """测试获取所有启用的实现方配置"""
        from config.unified_config import UnifiedConfigRegistry

        enabled_impls = UnifiedConfigRegistry.get_enabled_implementations()
        self.assertIsInstance(enabled_impls, list)
        self.assertGreater(len(enabled_impls), 0)

        # 验证所有返回的都是启用状态
        for impl in enabled_impls:
            self.assertTrue(impl.enabled or impl.is_enabled())

    def test_implementation_register_and_get(self):
        """测试注册和获取实现方"""
        from config.unified_config import UnifiedConfigRegistry, ImplementationConfig

        # 创建一个新实现方配置
        new_impl = ImplementationConfig(
            name='test_impl_v1',
            display_name='测试实现方',
            driver_class='TestDriver',
            default_computing_power=5,
            enabled=True,
            description='测试用实现方'
        )

        # 注册
        UnifiedConfigRegistry.register_implementation(new_impl)

        # 获取并验证
        retrieved = UnifiedConfigRegistry.get_implementation('test_impl_v1')
        self.assertIsNotNone(retrieved)
        self.assertEqual(retrieved.name, 'test_impl_v1')
        self.assertEqual(retrieved.display_name, '测试实现方')
        self.assertEqual(retrieved.default_computing_power, 5)

    def test_register_all_implementations(self):
        """测试批量注册实现方"""
        from config.unified_config import UnifiedConfigRegistry, ImplementationConfig

        # 创建多个测试实现方
        test_impls = [
            ImplementationConfig(
                name='test_impl_batch_1',
                display_name='批量测试1',
                driver_class='TestDriver1',
                default_computing_power=1,
                enabled=True
            ),
            ImplementationConfig(
                name='test_impl_batch_2',
                display_name='批量测试2',
                driver_class='TestDriver2',
                default_computing_power=2,
                enabled=True
            )
        ]

        # 批量注册
        UnifiedConfigRegistry.register_all_implementations(test_impls)

        # 验证注册成功
        self.assertIsNotNone(UnifiedConfigRegistry.get_implementation('test_impl_batch_1'))
        self.assertIsNotNone(UnifiedConfigRegistry.get_implementation('test_impl_batch_2'))


class TestImplementationConfig(unittest.TestCase):
    """ImplementationConfig 类测试"""

    def setUp(self):
        """测试前准备"""
        from config.unified_config import UnifiedConfigRegistry
        self._registry_snapshot = UnifiedConfigRegistry.snapshot()
        UnifiedConfigRegistry._implementations.clear()
        UnifiedConfigRegistry.register_all_implementations([
            ImplementationConfig(
                name='test_impl',
                display_name='测试实现方',
                driver_class='TestDriver',
                default_computing_power=5,
                enabled=True,
                description='测试用实现方'
            ),
            ImplementationConfig(
                name='test_impl_dict_power',
                display_name='按时长算力',
                driver_class='TestDriver2',
                default_computing_power={5: 10, 10: 20},
                enabled=True
            ),
            ImplementationConfig(
                name='test_impl_disabled',
                display_name='已禁用',
                driver_class='TestDriver3',
                default_computing_power=3,
                enabled=False
            )
        ])

    def tearDown(self):
        """测试后清理"""
        from config.unified_config import UnifiedConfigRegistry
        # 恢复注册表快照，避免清空状态泄漏到同进程后续测试
        UnifiedConfigRegistry.restore(self._registry_snapshot)

    def test_get_computing_power_simple(self):
        """测试固定算力获取"""
        from config.unified_config import UnifiedConfigRegistry

        impl = UnifiedConfigRegistry.get_implementation('test_impl')
        self.assertIsNotNone(impl)
        self.assertEqual(impl.get_computing_power(), 5)

    def test_get_computing_power_by_duration(self):
        """测试按时长算力获取"""
        from config.unified_config import UnifiedConfigRegistry

        impl = UnifiedConfigRegistry.get_implementation('test_impl_dict_power')
        self.assertIsNotNone(impl)

        # 指定时长
        self.assertEqual(impl.get_computing_power(duration=5), 10)
        self.assertEqual(impl.get_computing_power(duration=10), 20)

        # 不指定时长或时长不在映射中，返回第一个值
        self.assertEqual(impl.get_computing_power(duration=7), 10)  # 默认返回第一个
        self.assertEqual(impl.get_computing_power(), 10)  # 无时长参数

    def test_video_resolution_fields_default_to_empty_values(self):
        """实现方默认不支持视频分辨率选择"""
        from config.unified_config import UnifiedConfigRegistry

        impl = UnifiedConfigRegistry.get_implementation('test_impl')

        self.assertEqual(impl.supported_video_resolutions, [])
        self.assertEqual(impl.default_video_resolution, '')

    def test_video_resolution_fields_can_be_configured(self):
        """实现方可配置结构化视频分辨率选项"""
        from config.unified_config import ImplementationConfig

        impl = ImplementationConfig(
            name='test_video_resolution_impl',
            display_name='测试分辨率实现',
            driver_class='TestDriver',
            supported_video_resolutions=[
                {'value': '720P', 'label': '720P'},
                {'value': '1080P', 'label': '1080P'},
            ],
            default_video_resolution='720P',
        )

        self.assertEqual(impl.default_video_resolution, '720P')
        self.assertEqual(impl.supported_video_resolutions[1]['value'], '1080P')

    def test_seedance_2_0_implementations_expose_video_resolutions(self):
        """Seedance 2.0 系列实现方应暴露可选视频分辨率"""
        from config.unified_config import UnifiedConfigRegistry, init_unified_config

        UnifiedConfigRegistry.restore()
        init_unified_config()

        expected = {
            'seedance_2_0_fast_volcengine_v1': ['480P', '720P'],
            'seedance_2_0_fast_volcengine_oversea_v1': ['480P', '720P'],
            'seedance_2_0_mini_volcengine_v1': ['480P', '720P'],
            'seedance_2_0_mini_volcengine_oversea_v1': ['480P', '720P'],
            'seedance_2_0_volcengine_v1': ['480P', '720P', '1080P', '4K'],
            'seedance_2_0_volcengine_oversea_v1': ['480P', '720P', '1080P', '4K'],
        }

        for impl_name, expected_values in expected.items():
            impl = UnifiedConfigRegistry.get_implementation(impl_name)
            with self.subTest(impl_name=impl_name):
                self.assertIsNotNone(impl)
                self.assertEqual(impl.default_video_resolution, '720P')
                self.assertEqual(
                    [item['value'] for item in impl.supported_video_resolutions],
                    expected_values,
                )

    def test_is_enabled_default(self):
        """测试默认启用状态"""
        from config.unified_config import UnifiedConfigRegistry

        impl = UnifiedConfigRegistry.get_implementation('test_impl')
        self.assertTrue(impl.is_enabled())

    def test_is_enabled_disabled(self):
        """测试禁用状态"""
        from config.unified_config import UnifiedConfigRegistry

        impl = UnifiedConfigRegistry.get_implementation('test_impl_disabled')
        self.assertFalse(impl.is_enabled())

    def test_resolve_enabled_precedence(self):
        """有效启用状态：代码级硬禁用 > 数据库配置 > 默认启用"""
        from config.unified_config import ImplementationConfig

        enabled_impl = ImplementationConfig(name='tmp_enabled', display_name='启用', driver_class='TmpDriver')
        disabled_impl = ImplementationConfig(name='tmp_disabled', display_name='禁用', driver_class='TmpDriver', enabled=False)

        # 数据库没有值（无配置行，或 enabled 为 NULL）→ 跟随代码默认
        self.assertTrue(enabled_impl.resolve_enabled(None))
        self.assertFalse(disabled_impl.resolve_enabled(None))
        # 数据库有值 → 覆盖「代码默认启用」
        self.assertFalse(enabled_impl.resolve_enabled(False))
        self.assertTrue(enabled_impl.resolve_enabled(True))
        # 代码级硬禁用不可被数据库的 1 覆盖
        self.assertFalse(disabled_impl.resolve_enabled(True))

    def test_is_enabled_not_overridden_by_db_when_code_disabled(self):
        """代码级硬禁用时 is_enabled 不查库，也不被数据库的启用覆盖"""
        from config.unified_config import ImplementationConfig
        from model.implementation_power import ImplementationPowerModel

        impl = ImplementationConfig(name='tmp_disabled', display_name='禁用', driver_class='TmpDriver', enabled=False)
        with patch.object(ImplementationPowerModel, 'is_enabled', return_value=True) as mock_is_enabled:
            self.assertFalse(impl.is_enabled('tmp_driver'))
        mock_is_enabled.assert_not_called()

    def test_is_enabled_follows_db_when_code_enabled(self):
        """代码默认启用时以数据库为准"""
        from config.unified_config import ImplementationConfig
        from model.implementation_power import ImplementationPowerModel

        impl = ImplementationConfig(name='tmp_enabled', display_name='启用', driver_class='TmpDriver')
        with patch.object(ImplementationPowerModel, 'is_enabled', return_value=False):
            self.assertFalse(impl.is_enabled('tmp_driver'))
        with patch.object(ImplementationPowerModel, 'is_enabled', return_value=True):
            self.assertTrue(impl.is_enabled('tmp_driver'))

    def test_get_display_name(self):
        """测试获取显示名称"""
        from config.unified_config import UnifiedConfigRegistry

        impl = UnifiedConfigRegistry.get_implementation('test_impl')
        self.assertEqual(impl.get_display_name(), '测试实现方')

    def test_to_dict(self):
        """测试转换为字典"""
        from config.unified_config import UnifiedConfigRegistry

        impl = UnifiedConfigRegistry.get_implementation('test_impl')
        self.assertIsNotNone(impl)

        d = impl.to_dict()
        self.assertIsInstance(d, dict)
        self.assertEqual(d['name'], 'test_impl')
        self.assertEqual(d['display_name'], '测试实现方')
        self.assertEqual(d['default_computing_power'], 5)
        self.assertTrue(d['enabled'])

    @patch('model.implementation_power.ImplementationPowerModel')
    def test_get_computing_power_with_driver_key_db_override(self, mock_model):
        """传入 driver_key 时应使用数据库配置的算力覆盖值"""
        from config.unified_config import UnifiedConfigRegistry

        impl = UnifiedConfigRegistry.get_implementation('test_impl_dict_power')
        mock_model.get_all_powers_for_implementation.return_value = {5: 99, 10: 199}

        result = impl.get_computing_power(duration=5, driver_key='TEST_DRIVER')

        self.assertEqual(result, 99)
        mock_model.get_all_powers_for_implementation.assert_called_once_with(
            'test_impl_dict_power', 'TEST_DRIVER'
        )

    @patch('model.implementation_power.ImplementationPowerModel')
    def test_get_computing_power_with_driver_key_and_duration(self, mock_model):
        """数据库有对应时长的配置时应正确返回"""
        from config.unified_config import UnifiedConfigRegistry

        impl = UnifiedConfigRegistry.get_implementation('test_impl_dict_power')
        mock_model.get_all_powers_for_implementation.return_value = {5: 88}

        result = impl.get_computing_power(duration=5, driver_key='TEST_DRIVER')

        self.assertEqual(result, 88)

    @patch('model.implementation_power.ImplementationPowerModel')
    def test_get_computing_power_without_driver_key_uses_legacy_path(self, mock_model):
        """未传 driver_key 时应走旧的 get_power 路径（向后兼容）"""
        from config.unified_config import UnifiedConfigRegistry

        impl = UnifiedConfigRegistry.get_implementation('test_impl')
        mock_model.get_power.return_value = 42

        result = impl.get_computing_power()

        self.assertEqual(result, 42)
        mock_model.get_power.assert_called_once_with('test_impl', None)

    @patch('model.implementation_power.ImplementationPowerModel')
    def test_get_computing_power_db_empty_powers_falls_back(self, mock_model):
        """数据库返回空配置时应回退到代码默认值"""
        from config.unified_config import UnifiedConfigRegistry

        impl = UnifiedConfigRegistry.get_implementation('test_impl_dict_power')
        mock_model.get_all_powers_for_implementation.return_value = {}

        result = impl.get_computing_power(duration=5, driver_key='TEST_DRIVER')

        self.assertEqual(result, 10)


class TestUnifiedTaskConfigComputingPower(unittest.TestCase):
    """UnifiedTaskConfig 算力获取测试"""

    def setUp(self):
        """测试前准备"""
        from config.unified_config import UnifiedConfigRegistry, UnifiedTaskConfig
        self._registry_snapshot = UnifiedConfigRegistry.snapshot()
        UnifiedConfigRegistry.restore()

    def tearDown(self):
        """测试后清理"""
        from config.unified_config import UnifiedConfigRegistry
        UnifiedConfigRegistry.restore(getattr(self, "_registry_snapshot", None))

    def test_get_computing_power_from_task_config(self):
        """测试从任务配置获取算力（任务配置有权值时）"""
        from config.unified_config import UnifiedConfigRegistry, UnifiedTaskConfig

        config = UnifiedTaskConfig(
            id=999,
            key='test_task',
            name='测试任务',
            category='test',
            provider='test',
            computing_power=10
        )
        UnifiedConfigRegistry.register(config)

        retrieved = UnifiedConfigRegistry.get_by_id(999)
        self.assertIsNotNone(retrieved)
        self.assertEqual(retrieved.get_computing_power(), 10)

    def test_get_computing_power_with_implementation(self):
        """测试带 implementation 参数获取算力"""
        from config.unified_config import UnifiedConfigRegistry, UnifiedTaskConfig, ImplementationConfig

        # 注册实现方
        impl = ImplementationConfig(
            name='test_impl_for_power',
            display_name='测试',
            driver_class='TestDriver',
            default_computing_power=8,
            enabled=True
        )
        UnifiedConfigRegistry.register_implementation(impl)

        # 创建任务配置（无算力覆盖，从实现方读取）
        config = UnifiedTaskConfig(
            id=998,
            key='test_task_impl',
            name='测试任务',
            category='test',
            provider='test',
            implementation='test_impl_for_power',
            computing_power=0  # 无覆盖，使用实现方默认值
        )
        UnifiedConfigRegistry.register(config)

        retrieved = UnifiedConfigRegistry.get_by_id(998)
        self.assertIsNotNone(retrieved)
        # 应该从实现方读取
        self.assertEqual(retrieved.get_computing_power(implementation='test_impl_for_power'), 8)


class TestImplementationIdMappingFunctions(unittest.TestCase):
    """实现方 ID 映射函数测试"""

    def test_get_implementation_id(self):
        """测试 get_implementation_id 函数"""
        from config.unified_config import get_implementation_id

        # 已知的映射
        self.assertEqual(get_implementation_id('sora2_duomi_v1'), 1)
        self.assertEqual(get_implementation_id('kling_duomi_v1'), 2)
        self.assertEqual(get_implementation_id('gemini_duomi_v1'), 3)
        self.assertEqual(get_implementation_id('seedream5_volcengine_v1'), 16)

        # 未知的返回 0
        self.assertEqual(get_implementation_id('nonexistent'), 0)

    def test_get_implementation_name(self):
        """测试 get_implementation_name 函数"""
        from config.unified_config import get_implementation_name

        # 已知的映射
        self.assertEqual(get_implementation_name(1), 'sora2_duomi_v1')
        self.assertEqual(get_implementation_name(2), 'kling_duomi_v1')
        self.assertEqual(get_implementation_name(3), 'gemini_duomi_v1')
        self.assertEqual(get_implementation_name(16), 'seedream5_volcengine_v1')

        # 未知的返回 'unknown'
        self.assertEqual(get_implementation_name(999), 'unknown')


class TestHumanAssetModeConfig(unittest.TestCase):
    """实现方真人素材模式配置测试

    supports_auto_face 静态标识已移除：真人处理方式由中转站组配置
    human_asset_mode 三选一（face_mask/asset_library/param_pass），驱动类声明
    _human_asset_config_group 挂组（见 task/visual_drivers/seedance_human_asset_mixin.py）。
    """

    def setUp(self):
        """初始化完整配置（确保 huimengi 等实现方已注册）"""
        from config.unified_config import UnifiedConfigRegistry, init_unified_config
        self._registry_snapshot = UnifiedConfigRegistry.snapshot()
        UnifiedConfigRegistry.restore()
        init_unified_config()

    def tearDown(self):
        from config.unified_config import UnifiedConfigRegistry
        UnifiedConfigRegistry.restore(getattr(self, "_registry_snapshot", None))

    def test_implementation_config_has_no_supports_auto_face(self):
        """ImplementationConfig 不再有 supports_auto_face 字段（改为组配置模式推导）"""
        from config.unified_config import ImplementationConfig
        impl = ImplementationConfig(
            name='test_mode_config',
            display_name='测试',
            driver_class='TestDriver',
        )
        self.assertFalse(hasattr(impl, 'supports_auto_face'))

    def test_to_dict_excludes_supports_auto_face(self):
        """to_dict 不再输出 supports_auto_face"""
        from config.unified_config import UnifiedConfigRegistry
        impl = UnifiedConfigRegistry.get_implementation('seedance_2_0_huimengi_v1')
        self.assertIsNotNone(impl)
        d = impl.to_dict()
        self.assertNotIn('supports_auto_face', d)

    def test_seedance_2_5_huimengi_implementation(self):
        """Seedance 2.5 慧梦实现方已注册（真人模式由 huimengi 组配置驱动）"""
        from config.unified_config import UnifiedConfigRegistry, DriverImplementation

        impl = UnifiedConfigRegistry.get_implementation(
            DriverImplementation.SEEDANCE_2_5_HUIMENGI_V1
        )
        self.assertIsNotNone(impl)
        self.assertEqual(impl.display_name, 'huimengi')
        self.assertEqual(impl.driver_class, 'Seedance25HuimengiV1Driver')
        self.assertEqual(impl.required_config_keys, ['huimengi.api_key'])

    def test_seedance_2_5_short_duration_power(self):
        """Seedance 2.5 三个实现方 4s 档算力校验

        官方输出时长下限为 4s（[4,30]s 或 -1）；2026-11 曾误把参考素材
        2~30s 限制当成输出放开 2~4s，上线 2/3s 档后实测被 API 拒绝，
        任务直接失败，已收回。本守卫固定 4s 档算力并防止 2/3s 档回流。
        """
        from config.unified_config import UnifiedConfigRegistry

        # 公式口径（docs/drivers/seedance_volcengine_v1_driver.md）：
        # 算力 = ceil(tokens × 42 ÷ 40000)，tokens = 38880×秒 + 21600×(15-4)
        expected = {4: 413, 5: 454, 30: 1475}
        for name in ('seedance_2_5_volcengine_v1',
                     'seedance_2_5_huimengi_v1',
                     'seedance_2_5_topenrouter_v1'):
            impl = UnifiedConfigRegistry.get_implementation(name)
            self.assertIsNotNone(impl, f'{name} 未注册')
            power = impl.default_computing_power
            self.assertIsInstance(power, dict, f'{name} 算力应为按时长字典')
            for duration, value in expected.items():
                self.assertEqual(power.get(duration), value,
                                 f'{name} {duration}s 算力应为 {value}')
            # 官方 API 拒绝 2/3s 输出时长，算力表不得回流短于 4s 的档位
            self.assertGreaterEqual(min(power), 4,
                                    f'{name} 算力表含 <4s 档：{sorted(power)}')
            # 算力必须随时长单调递增
            durs = sorted(power)
            for a, b in zip(durs, durs[1:]):
                self.assertLess(power[a], power[b],
                                f'{name} 算力未随时长递增：{a}s={power[a]} {b}s={power[b]}')

    def test_seedance_2_5_series_min_duration_is_4s(self):
        """守卫：Seedance 2.5 / 2.5 Flash 输出时长不得短于 4s

        官方 duration 参数范围为 [4,30] 或 -1；2/3s 档实测被 API 拒绝
        （任务失败、用户无法产出视频），防止后续再次误开放。
        """
        from config.unified_config import UnifiedConfigRegistry, TaskTypeId

        for tid in (TaskTypeId.SEEDANCE_2_5_IMAGE_TO_VIDEO,
                    TaskTypeId.SEEDANCE_2_5_FLASH_IMAGE_TO_VIDEO):
            task = UnifiedConfigRegistry.get_by_id(tid)
            self.assertIsNotNone(task, f'Task {tid} 未注册')
            durations = task.supported_durations or []
            self.assertTrue(durations, f'{task.key} 未声明 supported_durations')
            self.assertGreaterEqual(min(durations), 4,
                                    f'{task.key} 含 <4s 时长档：{sorted(durations)}')
            self.assertEqual(max(durations), 30, f'{task.key} 最长应为 30s')

        # Flash 实现方算力表同样不得含 <4s 档（4s=99 为 720P 基价首档）
        flash_impl = UnifiedConfigRegistry.get_implementation('seedance_2_5_flash_volcengine_v1')
        self.assertIsNotNone(flash_impl, 'seedance_2_5_flash_volcengine_v1 未注册')
        self.assertGreaterEqual(min(flash_impl.default_computing_power), 4,
                                f'Flash 算力表含 <4s 档：{sorted(flash_impl.default_computing_power)}')
        self.assertEqual(flash_impl.default_computing_power.get(4), 99, 'Flash 4s 算力应为 99')

    def test_video_task_durations_covered_by_impl_power(self):
        """守卫：任务的每个 supported_duration 都必须命中实现方算力字典

        防止后续新增时长档位（如官方放开短时长）时漏配算力，导致前端
        兜底到首档价格（少收）或算力不随时长变化。
        """
        from config.unified_config import UnifiedConfigRegistry, ALL_TASK_CONFIGS

        problems = []
        for task in ALL_TASK_CONFIGS:
            durations = task.supported_durations or []
            if not durations:
                continue
            for impl_name in (task.implementations or [task.implementation] or []):
                impl = UnifiedConfigRegistry.get_implementation(impl_name)
                if not impl:
                    continue
                power = impl.default_computing_power
                if isinstance(power, dict):
                    missing = [d for d in durations if d not in power]
                    if missing:
                        problems.append(f'{task.key}/{impl_name} 缺档位 {missing}')
        self.assertEqual(problems, [])


class TestDriverImplementationIdConstants(unittest.TestCase):
    """DriverImplementationId 常量测试"""

    def test_all_implementations_have_id(self):
        """测试所有 DriverImplementation 都有对应的 ID"""
        from config.unified_config import (
            DriverImplementation,
            get_implementation_id,
            DriverImplementationId
        )

        # 检查所有 DriverImplementation 字符串都有对应的 ID（非 0）
        impl_attrs = [attr for attr in dir(DriverImplementation) if not attr.startswith('_')]

        for attr in impl_attrs:
            impl_name = getattr(DriverImplementation, attr)
            if isinstance(impl_name, str) and impl_name:
                impl_id = get_implementation_id(impl_name)
                self.assertNotEqual(impl_id, 0,
                    f"DriverImplementation.{attr} ({impl_name}) 没有对应的 ID")

    def test_id_mapping_consistency(self):
        """测试 ID 映射的一致性"""
        from config.unified_config import (
            DriverImplementation,
            DriverImplementationId,
            get_implementation_id,
            get_implementation_name
        )

        # 验证关键映射
        test_cases = [
            ('sora2_duomi_v1', 1),
            ('kling_duomi_v1', 2),
            ('gemini_duomi_v1', 3),
            ('veo3_duomi_v1', 10),
            ('ltx2_runninghub_v1', 11),
            ('wan22_runninghub_v1', 12),
            ('digital_human_runninghub_v1', 13),
            ('seedream5_volcengine_v1', 16),
        ]

        for impl_name, expected_id in test_cases:
            self.assertEqual(get_implementation_id(impl_name), expected_id)
            self.assertEqual(get_implementation_name(expected_id), impl_name)

    def test_implementation_ids_are_unique(self):
        """IMPLEMENTATION_TO_ID / DriverImplementationId 数字 ID 必须全局唯一。

        曾发生 Seedance 2.5 与 MiniMax H3 参考生视频共用 67：
        IMPLEMENTATION_FROM_ID 后写覆盖，落库后再反查会变成 H3 驱动。
        """
        from config.unified_config import (
            DriverImplementationId,
            IMPLEMENTATION_TO_ID,
            IMPLEMENTATION_FROM_ID,
            get_implementation_id,
            get_implementation_name,
        )

        seen_ids = {}
        for impl_name, impl_id in IMPLEMENTATION_TO_ID.items():
            self.assertIsInstance(impl_id, int)
            self.assertGreater(impl_id, 0, f"{impl_name} 的 ID 必须为正整数，实际: {impl_id}")
            previous = seen_ids.get(impl_id)
            self.assertIsNone(
                previous,
                f"实现 ID {impl_id} 被重复占用: {previous} 与 {impl_name}",
            )
            seen_ids[impl_id] = impl_name

        enum_ids = {}
        for attr in dir(DriverImplementationId):
            if attr.startswith('_'):
                continue
            value = getattr(DriverImplementationId, attr)
            if not isinstance(value, int):
                continue
            if attr == 'UNKNOWN':
                self.assertEqual(value, 0)
                continue
            previous = enum_ids.get(value)
            self.assertIsNone(
                previous,
                f"DriverImplementationId.{attr}={value} 与 DriverImplementationId.{previous} 冲突",
            )
            enum_ids[value] = attr

        self.assertEqual(len(IMPLEMENTATION_FROM_ID), len(IMPLEMENTATION_TO_ID))
        for impl_name, impl_id in IMPLEMENTATION_TO_ID.items():
            self.assertEqual(IMPLEMENTATION_FROM_ID[impl_id], impl_name)
            self.assertEqual(get_implementation_name(impl_id), impl_name)
            self.assertEqual(get_implementation_id(impl_name), impl_id)

        self.assertEqual(get_implementation_id('minimax_h3_reference_runninghub_v1'), 67)
        self.assertEqual(get_implementation_name(67), 'minimax_h3_reference_runninghub_v1')
        self.assertEqual(get_implementation_id('seedance_2_5_volcengine_v1'), 68)
        self.assertEqual(get_implementation_name(68), 'seedance_2_5_volcengine_v1')
        self.assertEqual(get_implementation_id('seedance_2_5_huimengi_v1'), 69)
        self.assertEqual(get_implementation_name(69), 'seedance_2_5_huimengi_v1')
        self.assertEqual(get_implementation_id('runninghub_ai_app_image_v1'), 101)
        self.assertEqual(get_implementation_name(101), 'runninghub_ai_app_image_v1')
        self.assertEqual(get_implementation_id('seedance_2_5_flash_volcengine_v1'), 126)
        self.assertEqual(get_implementation_name(126), 'seedance_2_5_flash_volcengine_v1')
        self.assertEqual(get_implementation_id('duomi_gpt_image_2_6_sunburst_v1'), 112)
        self.assertEqual(get_implementation_name(112), 'duomi_gpt_image_2_6_sunburst_v1')


# 需要先导入 ImplementationConfig
from config.unified_config import ImplementationConfig


if __name__ == '__main__':
    unittest.main()
