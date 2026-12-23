"""中国移动 DeepSeek-V4.1-Flash-1017 客户端、路由、请求参数与计费默认值测试。"""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(os.path.dirname(current_dir))
sys.path.insert(0, project_root)

from config.constant import AdminBillingConstants, LLMModel, LLMVendor
from config.default_vendor_model_billing import get_default_for_vendor_model
from llm.llm_client_factory import LLMClientFactory
from llm.openai_china_mobile import ChinaMobileOpenAIClient

# 官方《DeepSeek模型API调用文档》模型表中 DeepSeek-V4.1-Flash-1017 的调用地址（去掉 chat/completions）
OFFICIAL_BASE_URL = "https://vip.moma.cmecloud.cn/v1"
# 官方《Token按量计费-自营模型》刊例价（元/百万 token）：(输入, 输出, 缓存命中)
PEAK_YUAN_PER_M = (2.0, 8.0, 0.04)
OFF_PEAK_YUAN_PER_M = (1.0, 4.0, 0.02)
# no_188 迁移写入的峰谷两档阈值，须与上面刊例价按 AdminBillingConstants 换算一致
PEAK_THRESHOLDS = (20000, 5000, 1000000)
OFF_PEAK_THRESHOLDS = (40000, 10000, 2000000)


class TestChinaMobileClient(unittest.TestCase):
    def _client(self):
        client = ChinaMobileOpenAIClient.__new__(ChinaMobileOpenAIClient)
        client.api_key = "test-key"
        client.base_url = OFFICIAL_BASE_URL
        client.vendor_name = LLMVendor.CHINA_MOBILE
        client.thinking_mode = "enable_thinking"
        return client

    def test_model_name_mapping(self):
        client = self._client()
        self.assertEqual(
            client._resolve_model_name(LLMModel.DEEPSEEK_V4_FLASH),
            "DeepSeek-V4.1-Flash-1017",
        )

    def test_thinking_params(self):
        client = self._client()
        for enabled in (True, False):
            kwargs = {}
            client._apply_thinking_params(kwargs, enabled, "medium")
            self.assertEqual(
                kwargs["extra_body"]["chat_template_kwargs"]["enable_thinking"],
                enabled,
            )

    def test_default_base_url_falls_back_to_official_model_endpoint(self):
        """未配置 base_url 时回落到官方模型表给 1017 的调用地址"""
        client = ChinaMobileOpenAIClient.__new__(ChinaMobileOpenAIClient)
        with patch(
            "llm.openai_china_mobile.get_dynamic_config_value",
            side_effect=lambda *args, **kwargs: kwargs.get("default", ""),
        ):
            client._refresh_config()
        self.assertEqual(client.base_url, OFFICIAL_BASE_URL)

    def test_config_files_declare_official_base_url(self):
        root = Path(project_root)
        for filename in ("config.example.yml", "config_prod.base.yaml"):
            with (root / filename).open("r", encoding="utf-8") as config_file:
                section = yaml.safe_load(config_file)["llm"]["china_mobile"]
            self.assertEqual(section["api_key"], "", filename)
            self.assertEqual(section["base_url"], OFFICIAL_BASE_URL, filename)

    def test_default_billing_matches_official_peak_valley_price(self):
        billing = get_default_for_vendor_model(
            LLMVendor.CHINA_MOBILE,
            LLMModel.DEEPSEEK_V4_FLASH,
        )
        self.assertIsNotNone(billing)
        tiers = {tier["time_period"]: tier for tier in billing["tiers"]}
        self.assertEqual(set(tiers), {"peak", "off_peak"})
        for period, prices, thresholds in (
            ("peak", PEAK_YUAN_PER_M, PEAK_THRESHOLDS),
            ("off_peak", OFF_PEAK_YUAN_PER_M, OFF_PEAK_THRESHOLDS),
        ):
            tier = tiers[period]
            self.assertIsNone(tier["raw_token_threshold"], period)
            self.assertEqual(
                (
                    tier["input_yuan_per_m"],
                    tier["out_yuan_per_m"],
                    tier["cache_yuan_per_m"],
                ),
                prices,
                period,
            )
            computed = tuple(
                round(
                    AdminBillingConstants.POWER_YUAN
                    * AdminBillingConstants.YUAN_PER_M_SCALE
                    / price
                )
                for price in prices
            )
            self.assertEqual(computed, thresholds, period)

    def test_explicit_vendor_routing(self):
        client = self._client()
        vendor = SimpleNamespace(vendor_name=LLMVendor.CHINA_MOBILE)
        with patch("model.vendor.VendorDAO.get_by_id", return_value=vendor):
            with patch.dict(
                LLMClientFactory._VENDOR_CLIENT_MAP,
                {LLMVendor.CHINA_MOBILE: lambda: client},
            ):
                resolved = LLMClientFactory.get_client(
                    LLMModel.DEEPSEEK_V4_FLASH,
                    vendor_id=123,
                )
        self.assertIs(resolved, client)

    def test_call_api_uses_china_mobile_model_and_thinking_payload(self):
        client = self._client()
        create_calls = []

        def create(**kwargs):
            create_calls.append(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(
                    message=SimpleNamespace(
                        content="ok",
                        tool_calls=None,
                        reasoning_content=None,
                    ),
                    finish_reason="stop",
                )],
                usage=SimpleNamespace(
                    prompt_tokens=3,
                    completion_tokens=1,
                    total_tokens=4,
                    prompt_tokens_details=None,
                ),
            )

        openai_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
            close=lambda: None,
        )
        with patch.object(client, "_build_openai_client", return_value=openai_client):
            with patch.object(client, "_enforce_arrears_breaker"):
                response = client.call_api(
                    model=LLMModel.DEEPSEEK_V4_FLASH,
                    messages=[{"role": "user", "content": "你好"}],
                    enable_thinking=True,
                )

        self.assertEqual(response.choices[0].message.content, "ok")
        self.assertEqual(create_calls[0]["model"], "DeepSeek-V4.1-Flash-1017")
        self.assertTrue(
            create_calls[0]["extra_body"]["chat_template_kwargs"]["enable_thinking"]
        )


if __name__ == "__main__":
    unittest.main()
