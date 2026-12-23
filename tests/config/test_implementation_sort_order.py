"""实现方排序回归测试：sort_order=0 必须排最前。

背景：`_get_implementations_info()` 曾用 `x.get('sort_order', 999999) or 999999` 排序，
0 是 falsy → 被当成「未设置」换成 999999 排到最后。后台把某个实现方设为最高优先级（sort_order=0）
后，自动选择 / 重试链都会跳过它去选 sort_order 更大的那家。
"""
import unittest
from unittest.mock import patch

from config.unified_config import (
    DriverImplementation,
    TaskTypeId,
    UnifiedConfigRegistry,
    init_unified_config,
)

YIJIANTONG_I2V = DriverImplementation.MINIMAX_H3_I2V_YIJIANTONG_V1
RUNNINGHUB_I2V = DriverImplementation.MINIMAX_H3_RUNNINGHUB_V1
TURBO_I2V = DriverImplementation.MINIMAX_H3_TURBO_RUNNINGHUB_V1


class TestImplementationSortOrder(unittest.TestCase):
    def setUp(self):
        self._registry_snapshot = UnifiedConfigRegistry.snapshot()
        UnifiedConfigRegistry.restore()
        init_unified_config()

    def tearDown(self):
        UnifiedConfigRegistry.restore(getattr(self, "_registry_snapshot", None))

    @staticmethod
    def _infos_with_db_sort_orders(sort_by_impl):
        """打桩掉所有 DB 依赖，只按给定 sort_order 走真实过滤 + 排序逻辑。"""
        config = UnifiedConfigRegistry.get_by_id(TaskTypeId.MINIMAX_H3_IMAGE_TO_VIDEO)

        def fake_get_config(impl_name, driver_key):
            return {"sort_order": sort_by_impl[impl_name]} if impl_name in sort_by_impl else None

        with patch(
            "model.implementation_power.ImplementationPowerModel.get_config",
            side_effect=fake_get_config,
        ), patch(
            "model.implementation_power.ImplementationPowerModel.is_enabled", return_value=True
        ), patch(
            "model.implementation_power.ImplementationPowerModel.get_all_powers_for_implementation",
            return_value={},
        ), patch(
            "model.implementation_power.ImplementationPowerModel.get_modifiers", return_value={}
        ), patch(
            "utils.config_checker.check_implementation_config_exists", return_value=True
        ), patch(
            "task.visual_drivers.VideoDriverFactory.is_driver_registered", return_value=True
        ):
            return config._get_implementations_info()

    def test_sort_order_zero_sorts_first(self):
        """sort_order=0 是最高优先级，必须排第一（回归：曾被 or 999999 排到最后）"""
        infos = self._infos_with_db_sort_orders(
            {YIJIANTONG_I2V: 0, RUNNINGHUB_I2V: 1, TURBO_I2V: 2}
        )
        names = [item["name"] for item in infos]
        self.assertEqual(names[0], YIJIANTONG_I2V)
        self.assertEqual(infos[0]["sort_order"], 0)
        self.assertLess(names.index(YIJIANTONG_I2V), names.index(RUNNINGHUB_I2V))
        self.assertLess(names.index(RUNNINGHUB_I2V), names.index(TURBO_I2V))

    def test_sort_order_none_falls_back_to_code_default(self):
        """DB 里没有 sort_order（None）时按代码默认值兜底，排在有明确值的后面"""
        infos = self._infos_with_db_sort_orders({YIJIANTONG_I2V: 0, RUNNINGHUB_I2V: 5})
        names = [item["name"] for item in infos]
        self.assertEqual(names[0], YIJIANTONG_I2V)
        self.assertEqual(names[1], RUNNINGHUB_I2V)
        # 其余实现方 DB 无配置 → 代码默认 5200+，全部排在后面
        self.assertNotIn(YIJIANTONG_I2V, names[2:])

    def test_negative_and_float_sort_orders_keep_order(self):
        """负数/小数同样按数值升序，不被当成未设置（-1.5 < 0 < 0.5）"""
        infos = self._infos_with_db_sort_orders(
            {YIJIANTONG_I2V: -1.5, RUNNINGHUB_I2V: 0.5, TURBO_I2V: 0}
        )
        self.assertEqual(
            [item["name"] for item in infos[:3]],
            [YIJIANTONG_I2V, TURBO_I2V, RUNNINGHUB_I2V],
        )


if __name__ == "__main__":
    unittest.main()
