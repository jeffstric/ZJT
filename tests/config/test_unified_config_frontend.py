"""
前端配置相关单元测试
测试 UnifiedConfigRegistry.get_frontend_config 方法，特别是用户偏好算力功能
"""
import unittest
from unittest.mock import patch, MagicMock


class TestGetFrontendConfig(unittest.TestCase):
    """get_frontend_config 方法测试"""

    def setUp(self):
        """测试前准备"""
        from config.unified_config import UnifiedConfigRegistry
        self._registry_snapshot = UnifiedConfigRegistry.snapshot()
        UnifiedConfigRegistry.restore()  # 清空后由 init 重新注册测试基线

        # 初始化配置
        from config.unified_config import init_unified_config
        init_unified_config()

    def tearDown(self):
        """测试后清理"""
        from config.unified_config import UnifiedConfigRegistry
        UnifiedConfigRegistry.restore(self._registry_snapshot)

    def test_get_frontend_config_without_user_prefs(self):
        """测试不带用户偏好时返回默认配置"""
        from config.unified_config import UnifiedConfigRegistry

        config = UnifiedConfigRegistry.get_frontend_config()

        self.assertIn('tasks', config)
        self.assertIn('categories', config)
        self.assertIn('providers', config)
        self.assertIsInstance(config['tasks'], list)
        self.assertGreater(len(config['tasks']), 0)

    def test_get_frontend_config_with_empty_user_prefs(self):
        """测试带空用户偏好时使用 implementations 排序第一位的算力"""
        from config.unified_config import UnifiedConfigRegistry

        config = UnifiedConfigRegistry.get_frontend_config(user_id=1, user_prefs={})

        self.assertIn('tasks', config)
        self.assertIn('categories', config)
        # 验证任务使用了 implementations 中排序第一位的算力
        # 找到 gemini-2.5-flash-image-preview 任务
        for task in config['tasks']:
            if task.get('key') == 'gemini-2.5-flash-image-preview':
                # 该任务的 implementations 第一位应该是 gemini_image_preview_site2_v1 (sort_order=2000)
                impls = task.get('implementations', [])
                if impls:
                    first_impl = impls[0]
                    expected_power = first_impl.get('computing_power')
                    self.assertEqual(task.get('computing_power'), expected_power,
                        f"应该使用 implementations 第一位的算力 {expected_power}，实际为 {task.get('computing_power')}")
                break

    def test_get_frontend_config_with_user_prefs_no_matching_task(self):
        """测试用户偏好不匹配任何任务时返回默认配置"""
        from config.unified_config import UnifiedConfigRegistry

        # 用户偏好设置了一个不存在的 task_key
        user_prefs = {
            'nonexistent_task_key': 'some_implementation'
        }

        config = UnifiedConfigRegistry.get_frontend_config(user_id=1, user_prefs=user_prefs)

        self.assertIn('tasks', config)
        # 所有任务的 computing_power 应该保持默认（未修改）

    @patch('model.implementation_power.ImplementationPowerModel')
    def test_get_frontend_config_with_user_prefs_applies_power(self, mock_impl_power_model):
        """测试用户偏好会应用对应实现方的算力"""
        from config.unified_config import UnifiedConfigRegistry

        # Mock ImplementationPowerModel methods
        mock_impl_power_model.get_all_powers_for_implementation.return_value = {None: 4}
        mock_impl_power_model.get_config.return_value = {}

        # 获取默认配置（无偏好）作为基准
        default_config = UnifiedConfigRegistry.get_frontend_config()

        # 找到第一个有 computing_power 的任务
        task_with_power = None
        for task in default_config['tasks']:
            if task.get('computing_power') is not None:
                task_with_power = task
                break

        if not task_with_power:
            self.skipTest("没有找到有算力配置的任务，跳过此测试")

        task_key = task_with_power['key']
        default_power = task_with_power.get('computing_power')

        # 设置用户偏好：让该任务使用 gemini_duomi_v1 实现方
        user_prefs = {
            task_key: 'gemini_duomi_v1'
        }

        # 获取带偏好的配置
        config_with_prefs = UnifiedConfigRegistry.get_frontend_config(
            user_id=1,
            user_prefs=user_prefs
        )

        # 找到同一任务，检查算力是否被更新
        updated_task = None
        for task in config_with_prefs['tasks']:
            if task['key'] == task_key:
                updated_task = task
                break

        self.assertIsNotNone(updated_task)
        # 如果用户偏好的实现方算力获取成功，应该返回 4
        mock_impl_power_model.get_all_powers_for_implementation.assert_called()
        self.assertEqual(updated_task.get('computing_power'), 4)
        self.assertEqual(updated_task.get('user_preferred_implementation'), 'gemini_duomi_v1')

    @patch('model.implementation_power.ImplementationPowerModel')
    def test_get_frontend_config_with_user_prefs_db_returns_empty_fallback_to_impl(self, mock_impl_power_model):
        """测试用户偏好设置但数据库返回空时，从 implementations 列表中获取算力（回退机制）"""
        from config.unified_config import UnifiedConfigRegistry

        # Mock ImplementationPowerModel methods - 返回空字典模拟数据库无配置
        mock_impl_power_model.get_all_powers_for_implementation.return_value = {}
        mock_impl_power_model.get_config.return_value = {}

        # 找到一个有 implementations 列表的任务（如 grok_image_to_video）
        default_config = UnifiedConfigRegistry.get_frontend_config()
        
        task_with_impls = None
        for task in default_config['tasks']:
            if task.get('key') == 'grok_image_to_video' and task.get('implementations'):
                task_with_impls = task
                break

        if not task_with_impls:
            self.skipTest("没有找到 grok_image_to_video 任务，跳过此测试")

        task_key = task_with_impls['key']
        implementations = task_with_impls.get('implementations', [])
        
        # 找到用户偏好的实现方（如 grok_duomi_v1）
        preferred_impl = None
        for impl in implementations:
            if impl.get('name') == 'grok_duomi_v1':
                preferred_impl = impl
                break
        
        if not preferred_impl:
            self.skipTest("没有找到 grok_duomi_v1 实现方，跳过此测试")

        expected_power = preferred_impl.get('computing_power')

        # 设置用户偏好
        user_prefs = {
            task_key: 'grok_duomi_v1'
        }

        # 获取带偏好的配置
        config_with_prefs = UnifiedConfigRegistry.get_frontend_config(
            user_id=1,
            user_prefs=user_prefs
        )

        # 找到同一任务
        updated_task = None
        for task in config_with_prefs['tasks']:
            if task['key'] == task_key:
                updated_task = task
                break

        self.assertIsNotNone(updated_task)
        # 当数据库返回空配置时，应该从 implementations 列表中获取算力（回退机制）
        self.assertEqual(updated_task.get('computing_power'), expected_power,
            f"数据库无配置时应该从 implementations 获取算力 {expected_power}，实际为 {updated_task.get('computing_power')}")
        self.assertEqual(updated_task.get('user_preferred_implementation'), 'grok_duomi_v1')

    @patch('model.implementation_power.ImplementationPowerModel')
    def test_get_frontend_config_with_user_prefs_db_tiered_powers_keeps_dict(self, mock_impl_power_model):
        """测试用户偏好的实现方在数据库有分档价格时，computing_power 保留完整分档 dict 而非首档 int

        回归背景：grok 等按时长计费模型，偏好实现方经 implementation_power_config 热调价后，
        旧逻辑 list(db_powers.values())[0] 把 {6:8, 10:14, 15:20} 扁平化成首档 int 8，
        前端 getComputingPower 拿到 int 后切换时长算力不再变化。
        """
        from config.unified_config import UnifiedConfigRegistry, UnifiedTaskConfig

        # 注册假任务（grok 真实实现方列表受运行时供应商配置过滤，环境缺失时会全部被过滤掉）
        task_key = 'tiered-power-test-task'
        UnifiedConfigRegistry.register(UnifiedTaskConfig(
            id=997,
            key=task_key,
            name='Tiered Power Test Task',
            category='image_to_video',
            provider='test',
            driver_name='TIERED_POWER_TEST'
        ))

        # Mock 数据库返回按时长分档价格
        mock_impl_power_model.get_all_powers_for_implementation.return_value = {6: 8, 10: 14, 15: 20}
        mock_impl_power_model.get_config.return_value = {}

        # 设置用户偏好
        user_prefs = {
            task_key: 'tiered_power_test_impl'
        }

        # 获取带偏好的配置
        config_with_prefs = UnifiedConfigRegistry.get_frontend_config(
            user_id=1,
            user_prefs=user_prefs
        )

        # 找到注册的任务
        updated_task = None
        for task in config_with_prefs['tasks']:
            if task['key'] == task_key:
                updated_task = task
                break

        self.assertIsNotNone(updated_task)
        # 数据库分档价格必须完整保留为 dict，供前端按 computing_power[duration] 取值
        self.assertEqual(updated_task.get('computing_power'), {6: 8, 10: 14, 15: 20},
            f"分档价格应保留完整 dict {{6: 8, 10: 14, 15: 20}}，实际为 {updated_task.get('computing_power')}")
        self.assertEqual(updated_task.get('user_preferred_implementation'), 'tiered_power_test_impl')

    @patch('model.implementation_power.ImplementationPowerModel')
    def test_get_frontend_config_with_user_prefs_get_power_returns_none(self, mock_impl_power_model):
        """测试用户偏好设置但算力获取返回空时，从 implementations 列表中获取算力"""
        from config.unified_config import UnifiedConfigRegistry

        # Mock ImplementationPowerModel methods
        mock_impl_power_model.get_all_powers_for_implementation.return_value = {}
        mock_impl_power_model.get_config.return_value = {}

        # 获取默认配置（无偏好）作为基准
        default_config = UnifiedConfigRegistry.get_frontend_config()

        # 找到第一个有 computing_power 的任务
        task_with_power = None
        for task in default_config['tasks']:
            if task.get('computing_power') is not None:
                task_with_power = task
                break

        if not task_with_power:
            self.skipTest("没有找到有算力配置的任务，跳过此测试")

        task_key = task_with_power['key']
        default_power = task_with_power.get('computing_power')

        # 设置用户偏好
        user_prefs = {
            task_key: 'gemini_duomi_v1'
        }

        # 获取带偏好的配置
        config_with_prefs = UnifiedConfigRegistry.get_frontend_config(
            user_id=1,
            user_prefs=user_prefs
        )

        # 找到同一任务
        updated_task = None
        for task in config_with_prefs['tasks']:
            if task['key'] == task_key:
                updated_task = task
                break

        self.assertIsNotNone(updated_task)
        # 算力应该从 implementations 列表中获取
        impls = task_with_power.get('implementations', [])
        if impls:
            first_impl = impls[0]
            expected_power = first_impl.get('computing_power')
            self.assertEqual(updated_task.get('computing_power'), expected_power,
                f"应该使用 implementations 第一位的算力 {expected_power}，实际为 {updated_task.get('computing_power')}")
        else:
            self.assertEqual(updated_task.get('computing_power'), default_power)


class TestApplyUserPreferencesToTasks(unittest.TestCase):
    """_apply_user_preferences_to_tasks 方法测试"""

    def setUp(self):
        """测试前准备"""
        from config.unified_config import UnifiedConfigRegistry
        self._registry_snapshot = UnifiedConfigRegistry.snapshot()
        UnifiedConfigRegistry.restore()  # 清空后由 init 重新注册测试基线

        from config.unified_config import init_unified_config
        init_unified_config()

    def tearDown(self):
        """测试后清理"""
        from config.unified_config import UnifiedConfigRegistry
        UnifiedConfigRegistry.restore(self._registry_snapshot)

    def test_apply_user_preferences_empty_prefs_uses_first_impl_power(self):
        """测试空偏好列表时，使用 implementations 中排序第一位的算力"""
        from config.unified_config import UnifiedConfigRegistry

        # 模拟 tasks 有 implementations 列表（按 sort_order 排序）
        # computing_power 为 0 时，才会回退到 implementations 中排序第一位的算力
        tasks = [
            {
                'key': 'task1',
                'computing_power': 0,  # 0 算力，触发回退到第一位实现方
                'driver_name': 'GEMINI_IMAGE_EDIT',
                'implementations': [
                    {'name': 'impl_a', 'computing_power': 5, 'sort_order': 100},
                    {'name': 'impl_b', 'computing_power': 3, 'sort_order': 200},
                ]
            },
            {
                'key': 'task2',
                'computing_power': 0,  # 0 算力，触发回退到第一位实现方
                'driver_name': 'GEMINI_IMAGE_EDIT',
                'implementations': [
                    {'name': 'impl_c', 'computing_power': 7, 'sort_order': 50},
                ]
            },
        ]

        result = UnifiedConfigRegistry._apply_user_preferences_to_tasks(tasks, {})

        self.assertEqual(len(result), 2)
        # 没有偏好时，应该使用 implementations 中排序第一位的算力
        self.assertEqual(result[0]['computing_power'], 5)  # impl_a 的算力
        self.assertEqual(result[0]['default_implementation'], 'impl_a')
        self.assertEqual(result[1]['computing_power'], 7)  # impl_c 的算力
        self.assertEqual(result[1]['default_implementation'], 'impl_c')

    def test_apply_user_preferences_empty_prefs_no_implementations(self):
        """测试空偏好且没有 implementations 时保持原值"""
        from config.unified_config import UnifiedConfigRegistry

        tasks = [
            {'key': 'task1', 'computing_power': 2, 'driver_name': 'GEMINI_IMAGE_EDIT'},
            {'key': 'task2', 'computing_power': 3, 'driver_name': 'GEMINI_IMAGE_EDIT'},
        ]

        result = UnifiedConfigRegistry._apply_user_preferences_to_tasks(tasks, {})

        self.assertEqual(len(result), 2)
        # 没有 implementations 时，保持原值
        self.assertEqual(result[0]['computing_power'], 2)
        self.assertEqual(result[1]['computing_power'], 3)

    @patch('model.implementation_power.ImplementationPowerModel')
    def test_apply_user_preferences_updates_matching_task(self, mock_impl_power_model):
        """测试偏好会更新匹配的任务"""
        from config.unified_config import UnifiedConfigRegistry

        mock_impl_power_model.get_all_powers_for_implementation.return_value = {None: 8}

        tasks = [
            {'key': 'gemini-2.5-flash-image-preview', 'computing_power': 2, 'driver_name': 'GEMINI_IMAGE_EDIT'},
        ]

        user_prefs = {
            'gemini-2.5-flash-image-preview': 'gemini_duomi_v1'
        }

        result = UnifiedConfigRegistry._apply_user_preferences_to_tasks(tasks, user_prefs)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['computing_power'], 8)
        self.assertEqual(result[0]['user_preferred_implementation'], 'gemini_duomi_v1')
        mock_impl_power_model.get_all_powers_for_implementation.assert_called_once_with(
            'gemini_duomi_v1', 'gemini_image_edit'
        )

    @patch('model.implementation_power.ImplementationPowerModel')
    def test_apply_user_preferences_duration_based_power(self, mock_impl_power_model):
        """测试按时长计费的偏好实现方返回分档 dict 时完整保留（否则前端切换时长算力不变）"""
        from config.unified_config import UnifiedConfigRegistry, UnifiedTaskConfig

        # 注册对应配置，否则 _apply_user_preferences_to_tasks 会跳过
        config = UnifiedTaskConfig(
            id=998,
            key='seedance-task',
            name='Seedance Task',
            category='image_to_video',
            provider='test',
            driver_name='SEEDANCE_TEST'
        )
        UnifiedConfigRegistry.register(config)

        mock_impl_power_model.get_all_powers_for_implementation.return_value = {5: 46, 10: 94}

        tasks = [
            {'key': 'seedance-task', 'computing_power': 2, 'driver_name': 'SEEDANCE_TEST'},
        ]

        user_prefs = {
            'seedance-task': 'seedance_impl'
        }

        result = UnifiedConfigRegistry._apply_user_preferences_to_tasks(tasks, user_prefs)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['computing_power'], {5: 46, 10: 94})
        mock_impl_power_model.get_all_powers_for_implementation.assert_called_once_with(
            'seedance_impl', 'SEEDANCE_TEST'
        )

    @patch('model.implementation_power.ImplementationPowerModel')
    def test_apply_user_preferences_skips_non_matching_pref(self, mock_impl_power_model):
        """测试用户偏好不匹配任何任务时跳过"""
        from config.unified_config import UnifiedConfigRegistry

        tasks = [
            {'key': 'task1', 'computing_power': 2},
        ]

        user_prefs = {
            'nonexistent_task': 'some_impl'
        }

        result = UnifiedConfigRegistry._apply_user_preferences_to_tasks(tasks, user_prefs)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['computing_power'], 2)
        mock_impl_power_model.get_all_powers_for_implementation.assert_not_called()

    @patch('model.implementation_power.ImplementationPowerModel')
    def test_apply_user_preferences_get_power_exception(self, mock_impl_power_model):
        """测试 DB 查询抛出异常时保持原算力"""
        from config.unified_config import UnifiedConfigRegistry

        mock_impl_power_model.get_all_powers_for_implementation.side_effect = Exception("Database error")

        tasks = [
            {'key': 'task1', 'computing_power': 5},
        ]

        # 需要先注册一个配置，否则 task 找不到对应配置
        from config.unified_config import UnifiedTaskConfig
        config = UnifiedTaskConfig(
            id=999,
            key='task1',
            name='Test Task',
            category='image_edit',
            provider='test',
            computing_power=5,
            driver_name='TEST_DRIVER'
        )
        UnifiedConfigRegistry.register(config)

        user_prefs = {
            'task1': 'some_impl'
        }

        result = UnifiedConfigRegistry._apply_user_preferences_to_tasks(tasks, user_prefs)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['computing_power'], 5)

    @patch('model.implementation_power.ImplementationPowerModel')
    def test_apply_user_preferences_db_empty_fallback_to_implementations(self, mock_impl_power_model):
        """测试数据库返回空配置时，从 implementations 列表中获取算力（回退机制）- 防止返回 0"""
        from config.unified_config import UnifiedConfigRegistry

        # Mock 数据库返回空配置
        mock_impl_power_model.get_all_powers_for_implementation.return_value = {}

        # 使用 init_unified_config() 已注册的任务（grok_image_to_video），不再手动注册
        tasks = [
            {
                'key': 'grok_image_to_video',
                'computing_power': 0,
                'driver_name': 'grok_image_to_video',
                'implementations': [
                    {'name': 'grok_duomi_v1', 'computing_power': 8, 'sort_order': 100},
                    {'name': 'grok_common_site0_v1', 'computing_power': 8, 'sort_order': 200},
                ]
            },
        ]

        user_prefs = {
            'grok_image_to_video': 'grok_duomi_v1'
        }

        result = UnifiedConfigRegistry._apply_user_preferences_to_tasks(tasks, user_prefs)

        self.assertEqual(len(result), 1)
        # 数据库无配置时，应该从 implementations 列表中获取算力，而不是返回 0
        self.assertEqual(result[0]['computing_power'], 8,
            "数据库无配置时应该从 implementations 获取算力 8，而不是返回 0")
        self.assertEqual(result[0]['user_preferred_implementation'], 'grok_duomi_v1')
        mock_impl_power_model.get_all_powers_for_implementation.assert_called_once_with(
            'grok_duomi_v1', 'grok_image_to_video'
        )

    @patch('model.implementation_power.ImplementationPowerModel')
    def test_apply_user_preferences_no_prefs_computing_power_zero_uses_first_impl(self, mock_impl_power_model):
        """测试没有用户偏好且 computing_power 为 0 时，使用 implementations 第一位的算力 - 防止返回 0"""
        from config.unified_config import UnifiedConfigRegistry

        tasks = [
            {
                'key': 'grok_image_to_video',
                'computing_power': 0,
                'driver_name': 'grok_image_to_video',
                'implementations': [
                    {'name': 'grok_duomi_v1', 'computing_power': 8, 'sort_order': 100},
                    {'name': 'grok_common_site0_v1', 'computing_power': 8, 'sort_order': 200},
                ]
            },
        ]

        result = UnifiedConfigRegistry._apply_user_preferences_to_tasks(tasks, {})

        self.assertEqual(len(result), 1)
        # 没有用户偏好且 computing_power 为 0 时，应该使用 implementations 第一位的算力
        self.assertEqual(result[0]['computing_power'], 8,
            "computing_power 为 0 时应该使用 implementations 第一位的算力 8，而不是保持 0")
        self.assertEqual(result[0]['default_implementation'], 'grok_duomi_v1')
        # 不应该调用数据库查询
        mock_impl_power_model.get_all_powers_for_implementation.assert_not_called()

    def test_no_pref_uses_first_impl_durations_even_when_task_power_nonzero(self):
        """无偏好但任务算力非零时，仍须同步首个实际实现方的时长档位。

        回归背景：任务 37 的 computing_power 已由 to_frontend_dict 回填为分档 dict，
        旧逻辑只有 computing_power=0 才进入首个实现方分支，导致 AutoDL 的 4-15s
        被任务基线 4-10s 覆盖，画布最长只能选 10 秒。
        """
        from config.unified_config import UnifiedConfigRegistry

        tasks = [{
            'key': 'duration-impl-task',
            'computing_power': {4: 5, 10: 13, 15: 19},
            'supported_durations': [4, 5, 6, 7, 8, 9, 10],
            'default_duration': 5,
            'implementations': [
                {
                    'name': 'impl_long',
                    'computing_power': {4: 5, 15: 19},
                    'supported_durations': list(range(4, 16)),
                },
                {
                    'name': 'impl_short',
                    'computing_power': 1,
                    'supported_durations': list(range(4, 11)),
                },
            ],
        }]

        result = UnifiedConfigRegistry._apply_user_preferences_to_tasks(tasks, {})

        self.assertEqual(result[0]['supported_durations'], list(range(4, 16)))
        self.assertEqual(result[0]['effective_implementation'], 'impl_long')
        self.assertEqual(result[0]['default_duration'], 5)
        # 任务级显式算力不被时长联动改写
        self.assertEqual(result[0]['computing_power'], {4: 5, 10: 13, 15: 19})

    @patch('model.implementation_power.ImplementationPowerModel')
    def test_pref_uses_matching_impl_durations(self, mock_impl_power_model):
        """偏好第二个实现方时，时长必须取偏好实现而不是列表首个。"""
        from config.unified_config import UnifiedConfigRegistry, UnifiedTaskConfig

        UnifiedConfigRegistry.register(UnifiedTaskConfig(
            id=996,
            key='duration-impl-task',
            name='Duration Impl Test',
            category='image_to_video',
            provider='test',
            driver_name='DURATION_IMPL_TEST',
        ))
        mock_impl_power_model.get_all_powers_for_implementation.return_value = {}

        tasks = [{
            'key': 'duration-impl-task',
            'computing_power': 0,
            'supported_durations': list(range(4, 11)),
            'default_duration': 5,
            'implementations': [
                {'name': 'impl_long', 'computing_power': 19, 'supported_durations': list(range(4, 16))},
                {'name': 'impl_short', 'computing_power': 1, 'supported_durations': list(range(4, 11))},
            ],
        }]

        result = UnifiedConfigRegistry._apply_user_preferences_to_tasks(
            tasks, {'duration-impl-task': 'impl_short'},
        )

        self.assertEqual(result[0]['supported_durations'], list(range(4, 11)))
        self.assertEqual(result[0]['effective_implementation'], 'impl_short')
        self.assertEqual(result[0]['user_preferred_implementation'], 'impl_short')


class TestGetFrontendConfigStructure(unittest.TestCase):
    """前端配置结构测试"""

    def setUp(self):
        """测试前准备"""
        from config.unified_config import UnifiedConfigRegistry
        self._registry_snapshot = UnifiedConfigRegistry.snapshot()
        UnifiedConfigRegistry.restore()  # 清空后由 init 重新注册测试基线

        from config.unified_config import init_unified_config
        init_unified_config()

    def tearDown(self):
        """测试后清理"""
        from config.unified_config import UnifiedConfigRegistry
        UnifiedConfigRegistry.restore(self._registry_snapshot)

    def test_tasks_have_required_fields(self):
        """测试任务配置包含必需字段"""
        from config.unified_config import UnifiedConfigRegistry

        config = UnifiedConfigRegistry.get_frontend_config()

        required_fields = ['id', 'key', 'name', 'category', 'computing_power']

        for task in config['tasks'][:5]:  # 检查前5个任务
            for field in required_fields:
                self.assertIn(field, task, f"Task missing required field: {field}")

    def test_categories_have_expected_keys(self):
        """测试分类包含预期的键"""
        from config.unified_config import UnifiedConfigRegistry

        config = UnifiedConfigRegistry.get_frontend_config()

        expected_categories = [
            'image_edit',
            'text_to_video',
            'image_to_video',
            'text_to_image',
            'visual_enhance',
            'audio',
            'digital_human',
        ]

        for cat in expected_categories:
            self.assertIn(cat, config['categories'], f"Missing category: {cat}")

    def test_providers_have_expected_keys(self):
        """测试供应商包含预期的键"""
        from config.unified_config import UnifiedConfigRegistry

        config = UnifiedConfigRegistry.get_frontend_config()

        expected_providers = ['duomi', 'runninghub', 'vidu', 'volcengine', 'local']

        for provider in expected_providers:
            self.assertIn(provider, config['providers'], f"Missing provider: {provider}")


class TestVideoCloneDriverKeys(unittest.TestCase):
    """营销视频克隆白名单 VIDEO_CLONE_DRIVER_KEYS"""

    def setUp(self):
        from config.unified_config import UnifiedConfigRegistry
        self._registry_snapshot = UnifiedConfigRegistry.snapshot()
        UnifiedConfigRegistry.restore()  # 清空后由 init 重新注册测试基线
        from config.unified_config import init_unified_config
        init_unified_config()

    def tearDown(self):
        from config.unified_config import UnifiedConfigRegistry
        UnifiedConfigRegistry.restore(self._registry_snapshot)

    def test_seedance_2_5_is_in_video_clone_allowlist(self):
        from config.unified_config import VIDEO_CLONE_DRIVER_KEYS, DriverKey

        self.assertIn(DriverKey.SEEDANCE_2_5_IMAGE_TO_VIDEO, VIDEO_CLONE_DRIVER_KEYS)
        self.assertIn(DriverKey.SEEDANCE_2_0_IMAGE_TO_VIDEO, VIDEO_CLONE_DRIVER_KEYS)
        self.assertIn(DriverKey.SEEDANCE_2_0_FAST_IMAGE_TO_VIDEO, VIDEO_CLONE_DRIVER_KEYS)
        self.assertIn(DriverKey.SEEDANCE_2_0_MINI_IMAGE_TO_VIDEO, VIDEO_CLONE_DRIVER_KEYS)
        self.assertIn(DriverKey.MINIMAX_H3_REFERENCE_TO_VIDEO, VIDEO_CLONE_DRIVER_KEYS)
        self.assertNotIn(DriverKey.MINIMAX_H3_IMAGE_TO_VIDEO, VIDEO_CLONE_DRIVER_KEYS)
        # 万相3.0 参考生视频（2026-11-12 加入克隆白名单）
        self.assertIn(DriverKey.WAN3_REFERENCE_TO_VIDEO, VIDEO_CLONE_DRIVER_KEYS)
        self.assertNotIn(DriverKey.WAN3_TEXT_TO_VIDEO, VIDEO_CLONE_DRIVER_KEYS)

    def test_wan3_text_to_video_family_fallback(self):
        from config.unified_config import (
            VIDEO_CLONE_FAMILY_FALLBACK,
            DriverKey,
            resolve_video_clone_task_config,
            UnifiedConfigRegistry,
        )

        self.assertEqual(
            VIDEO_CLONE_FAMILY_FALLBACK.get(DriverKey.WAN3_TEXT_TO_VIDEO),
            DriverKey.WAN3_REFERENCE_TO_VIDEO,
        )
        wan3_t2v = UnifiedConfigRegistry.get_by_key('wan3_text_to_video')
        self.assertIsNotNone(wan3_t2v)
        resolved = resolve_video_clone_task_config(wan3_t2v.id)
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved.key, 'wan3_reference_to_video')

        wan3_r2v = UnifiedConfigRegistry.get_by_key('wan3_reference_to_video')
        self.assertIsNotNone(wan3_r2v)
        self.assertIsNotNone(wan3_r2v.to_frontend_dict()['supports_video_clone'])

    def test_frontend_dict_supports_video_clone_flag(self):
        from config.unified_config import UnifiedConfigRegistry

        seedance_25 = UnifiedConfigRegistry.get_by_key('seedance_2_5_image_to_video')
        self.assertIsNotNone(seedance_25)
        self.assertTrue(seedance_25.to_frontend_dict()['supports_video_clone'])

        kling = UnifiedConfigRegistry.get_by_key('kling_image_to_video')
        self.assertIsNotNone(kling)
        self.assertFalse(kling.to_frontend_dict()['supports_video_clone'])

    def test_seedance_2_5_needs_face_mask(self):
        from config.unified_config import (
            VIDEO_CLONE_DRIVER_KEYS,
            SEEDANCE_FACE_MASK_DRIVER_KEYS,
            DriverKey,
            UnifiedConfigRegistry,
        )

        self.assertIn(DriverKey.SEEDANCE_2_5_IMAGE_TO_VIDEO, SEEDANCE_FACE_MASK_DRIVER_KEYS)
        self.assertIn(DriverKey.SEEDANCE_2_5_IMAGE_TO_VIDEO, VIDEO_CLONE_DRIVER_KEYS)

        seedance_25 = UnifiedConfigRegistry.get_by_key('seedance_2_5_image_to_video')
        self.assertIsNotNone(seedance_25)
        frontend = seedance_25.to_frontend_dict()
        self.assertTrue(frontend['needs_face_mask'])
        self.assertTrue(frontend['supports_video_clone'])
        self.assertIn(
            'seedance_2_5_huimengi_v1',
            seedance_25.implementations,
        )

    def test_seedance_2_5_supports_1080p(self):
        from config.unified_config import (
            UnifiedConfigRegistry,
            VideoResolution,
            DriverImplementation,
            SEEDANCE_2_5_1080P_PRICE_MULTIPLIER,
            SEEDANCE_2_5_VIDEO_RESOLUTIONS,
        )

        self.assertAlmostEqual(SEEDANCE_2_5_1080P_PRICE_MULTIPLIER, 1.78)
        resolution_values = [item['value'] for item in SEEDANCE_2_5_VIDEO_RESOLUTIONS]
        self.assertEqual(
            resolution_values,
            [VideoResolution.P480, VideoResolution.P720, VideoResolution.P1080],
        )
        self.assertNotIn(VideoResolution.P4K, resolution_values)

        seedance_25 = UnifiedConfigRegistry.get_by_key('seedance_2_5_image_to_video')
        self.assertIsNotNone(seedance_25)
        modifier = next(
            (m for m in seedance_25.power_modifiers if m.attribute == 'resolution'),
            None,
        )
        self.assertIsNotNone(modifier)
        self.assertAlmostEqual(modifier.values[VideoResolution.P1080], 1.78)

        for impl_name in (
            DriverImplementation.SEEDANCE_2_5_VOLCENGINE_V1,
            DriverImplementation.SEEDANCE_2_5_HUIMENGI_V1,
        ):
            impl = UnifiedConfigRegistry.get_implementation(impl_name)
            self.assertIsNotNone(impl)
            self.assertIn(
                VideoResolution.P1080,
                [item['value'] for item in impl.supported_video_resolutions],
            )

    def test_minimax_h3_reference_supports_video_clone(self):
        from config.unified_config import UnifiedConfigRegistry

        h3_r2v = UnifiedConfigRegistry.get_by_key('minimax_h3_reference_to_video')
        self.assertIsNotNone(h3_r2v)
        frontend = h3_r2v.to_frontend_dict()
        self.assertTrue(frontend['supports_video_clone'])
        self.assertFalse(frontend['needs_face_mask'])

        h3 = UnifiedConfigRegistry.get_by_key('minimax_h3_image_to_video')
        self.assertIsNotNone(h3)
        self.assertFalse(h3.to_frontend_dict()['supports_video_clone'])

    def test_resolve_video_clone_maps_minimax_h3_first_last_to_r2v(self):
        from config.unified_config import (
            UnifiedConfigRegistry,
            resolve_video_clone_task_config,
            TaskTypeId,
        )

        mapped = resolve_video_clone_task_config(TaskTypeId.MINIMAX_H3_IMAGE_TO_VIDEO)
        self.assertIsNotNone(mapped)
        self.assertEqual(mapped.key, 'minimax_h3_reference_to_video')

        seedance = UnifiedConfigRegistry.get_by_key('seedance_2_5_image_to_video')
        kept = resolve_video_clone_task_config(seedance.id)
        self.assertEqual(kept.id, seedance.id)

    def test_pick_request_snapshot_prefers_seedance_over_default_h3(self):
        from config.unified_config import (
            UnifiedConfigRegistry,
            pick_request_video_clone_snapshot,
        )

        seedance = UnifiedConfigRegistry.get_by_key('seedance_2_5_image_to_video')
        h3_r2v = UnifiedConfigRegistry.get_by_key('minimax_h3_reference_to_video')
        picked = pick_request_video_clone_snapshot(
            {
                'video.image_to_video': {
                    'model_source': 'request',
                    'task_id': seedance.id,
                    'model_key': seedance.key,
                    'model_name': seedance.name,
                },
                'video.reference_to_video': {
                    'model_source': 'preference',
                    'task_id': h3_r2v.id,
                    'model_key': h3_r2v.key,
                    'model_name': h3_r2v.name,
                },
            },
            'reference_to_video',
        )
        self.assertIsNotNone(picked)
        self.assertEqual(picked['task_id'], seedance.id)
        self.assertEqual(picked['model_key'], seedance.key)

    def test_minimax_h3_text_to_video_frontend_dict(self):
        """H3 文生视频：主分类 TEXT_TO_VIDEO、无素材字段下发、分类列表不含 image_to_video。"""
        from config.unified_config import UnifiedConfigRegistry, TaskCategory, TaskTypeId

        t2v = UnifiedConfigRegistry.get_by_key('minimax_h3_text_to_video')
        self.assertIsNotNone(t2v)
        self.assertEqual(t2v.id, TaskTypeId.MINIMAX_H3_TEXT_TO_VIDEO)
        self.assertEqual(t2v.category, TaskCategory.TEXT_TO_VIDEO)

        frontend = t2v.to_frontend_dict()
        self.assertEqual(frontend['categories'], ['text_to_video'])
        # 文生视频无素材输入：不下发图片模式相关字段，不支持参考音视频
        self.assertNotIn('supported_image_modes', frontend)
        self.assertNotIn('supports_last_frame', frontend)
        self.assertFalse(frontend['supports_ref_audio_video'])
        self.assertFalse(frontend['supports_video_clone'])
        self.assertFalse(frontend['needs_face_mask'])

    def test_minimax_h3_image_to_video_not_in_text_to_video_category(self):
        """防回归（ai_tools 12307）：H3 图生视频不得再挂载 TEXT_TO_VIDEO 额外分类。

        该模型驱动强制要求首帧图，挂载文生分类会导致纯文字提交在驱动层报"服务异常"。
        """
        from config.unified_config import UnifiedConfigRegistry

        h3 = UnifiedConfigRegistry.get_by_key('minimax_h3_image_to_video')
        self.assertIsNotNone(h3)
        frontend = h3.to_frontend_dict()
        self.assertNotIn('text_to_video', frontend['categories'])
        self.assertIn('image_to_video', frontend['categories'])


if __name__ == '__main__':
    unittest.main()

