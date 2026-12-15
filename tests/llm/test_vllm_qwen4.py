"""
VLLMClient Qwen4（jeffS10 vLLM 0.3.x Docker 栈）适配单元测试

覆盖 Qwen4 与 Qwen3.8 的三处差异：
1. model 表友好名 qwen4-35b-a3b -> served-model-name Qwen4-35B-A3B-NVFP4
2. 思考强度走顶层 reasoning_effort，且只接受 none/low/high/xhigh
3. 思考内容在响应 message.reasoning 字段（而非 reasoning_content）
"""
import unittest
from unittest.mock import patch, MagicMock


def _config_side_effect(overrides=None):
    """构造 llm.vllm.* 配置 mock（默认值对齐 Qwen3.8 官方思考模式）"""
    base = {
        ('llm', 'vllm', 'enabled'): True,
        ('llm', 'vllm', 'base_url'): 'http://192.168.10.243:8000',
        ('llm', 'vllm', 'temperature'): 1.0,
        ('llm', 'vllm', 'top_p'): 0.95,
        ('llm', 'vllm', 'top_k'): 20,
        ('llm', 'vllm', 'min_p'): 0.0,
        ('llm', 'vllm', 'presence_penalty'): 0.0,
        ('llm', 'vllm', 'repetition_penalty'): 1.0,
        ('llm', 'vllm', 'enable_thinking'): True,
    }
    if overrides:
        base.update(overrides)
    return lambda *args, default=None: base.get(args, default)


def _mock_openai_response(content="Test response", reasoning=None, field='reasoning'):
    """构造 mock 响应；field 指定思考内容所在字段（qwen4=reasoning，qwen3.8=reasoning_content）"""
    mock_openai = MagicMock()
    mock_choice = MagicMock()
    mock_choice.message.content = content
    mock_choice.message.tool_calls = None
    mock_choice.message.reasoning_content = reasoning if field == 'reasoning_content' else None
    mock_choice.message.reasoning = reasoning if field == 'reasoning' else None
    mock_choice.finish_reason = "stop"

    mock_response = MagicMock()
    mock_response.choices = [mock_choice]
    mock_response.usage.prompt_tokens = 10
    mock_response.usage.completion_tokens = 20
    mock_response.usage.total_tokens = 30
    mock_response.usage.prompt_tokens_details = None

    mock_openai.chat.completions.create.return_value = mock_response
    return mock_openai


class TestVLLMQwen4Constants(unittest.TestCase):
    """常量与前缀路由"""

    def test_model_constants(self):
        from config.constant import LLMModel

        self.assertEqual(LLMModel.VLLM_QWEN_4_35B_A3B, 'qwen4-35b-a3b')
        self.assertEqual(LLMModel.VLLM_QWEN_4_35B_A3B_SERVED, 'Qwen4-35B-A3B-NVFP4')
        self.assertEqual(LLMModel.QWEN4_REASONING_EFFORT_DISABLED, 'none')

    def test_effort_map_never_yields_medium(self):
        """Qwen4 服务端拒绝 medium/off，映射结果必须全部落在 none/low/high/xhigh"""
        from config.constant import LLMModel

        allowed = {'none', 'low', 'high', 'xhigh'}
        for effort in ('low', 'medium', 'high', 'xhigh', '', 'unknown'):
            self.assertIn(
                LLMModel.QWEN4_REASONING_EFFORT_MAP.get(effort, 'high'),
                allowed,
            )

    def test_prefix_map_routes_qwen4_to_vllm(self):
        """qwen4 前缀必须先于 qwen 命中，否则会被阿里云百炼截胡"""
        from config.constant import MODEL_PREFIX_VENDOR_MAP, LLMVendor
        from llm.llm_client_factory import LLMClientFactory

        keys = list(MODEL_PREFIX_VENDOR_MAP.keys())
        self.assertLess(keys.index('qwen4'), keys.index('qwen'))
        self.assertEqual(MODEL_PREFIX_VENDOR_MAP['qwen4'], LLMVendor.VLLM)
        self.assertEqual(
            LLMClientFactory._get_vendor_by_model('qwen4-35b-a3b'),
            LLMVendor.VLLM,
        )


class TestVLLMQwen4CallApi(unittest.TestCase):
    """call_api 的 Qwen4 分支"""

    @patch('llm.vllm_client.get_dynamic_config_value')
    @patch('llm.vllm_client.OpenAI')
    def test_model_name_mapped_to_served_name(self, mock_openai_class, mock_config):
        mock_config.side_effect = _config_side_effect()
        mock_openai_class.return_value = _mock_openai_response()

        from llm.vllm_client import VLLMClient
        VLLMClient().call_api(
            model="qwen4-35b-a3b",
            messages=[{"role": "user", "content": "Hello"}],
        )

        kwargs = mock_openai_class.return_value.chat.completions.create.call_args.kwargs
        self.assertEqual(kwargs["model"], "Qwen4-35B-A3B-NVFP4")

    @patch('llm.vllm_client.get_dynamic_config_value')
    @patch('llm.vllm_client.OpenAI')
    def test_vllm_prefix_stripped_then_mapped(self, mock_openai_class, mock_config):
        mock_config.side_effect = _config_side_effect()
        mock_openai_class.return_value = _mock_openai_response()

        from llm.vllm_client import VLLMClient
        VLLMClient().call_api(
            model="vllm:qwen4-35b-a3b",
            messages=[{"role": "user", "content": "Hello"}],
        )

        kwargs = mock_openai_class.return_value.chat.completions.create.call_args.kwargs
        self.assertEqual(kwargs["model"], "Qwen4-35B-A3B-NVFP4")

    @patch('llm.vllm_client.get_dynamic_config_value')
    @patch('llm.vllm_client.OpenAI')
    def test_effort_mapping_uses_top_level_field(self, mock_openai_class, mock_config):
        """low/medium/high -> low/high/xhigh，且走顶层 reasoning_effort（不走 chat_template_kwargs）"""
        mock_config.side_effect = _config_side_effect()
        mock_openai_class.return_value = _mock_openai_response()

        from llm.vllm_client import VLLMClient
        client = VLLMClient()

        for effort, expected in (('low', 'low'), ('medium', 'high'), ('high', 'xhigh')):
            client.call_api(
                model="qwen4-35b-a3b",
                messages=[{"role": "user", "content": "Hello"}],
                thinking_effort=effort,
            )
            kwargs = mock_openai_class.return_value.chat.completions.create.call_args.kwargs
            self.assertEqual(kwargs["reasoning_effort"], expected)
            self.assertNotIn("chat_template_kwargs", kwargs.get("extra_body", {}))

    @patch('llm.vllm_client.get_dynamic_config_value')
    @patch('llm.vllm_client.OpenAI')
    def test_thinking_disabled_sends_none(self, mock_openai_class, mock_config):
        """关闭思考必须显式下发 none（不下发参数时服务端仍会思考，off 会被 schema 拒绝）"""
        mock_config.side_effect = _config_side_effect()
        mock_openai_class.return_value = _mock_openai_response()

        from llm.vllm_client import VLLMClient
        VLLMClient().call_api(
            model="qwen4-35b-a3b",
            messages=[{"role": "user", "content": "Hello"}],
            enable_thinking=False,
        )

        kwargs = mock_openai_class.return_value.chat.completions.create.call_args.kwargs
        self.assertEqual(kwargs["reasoning_effort"], "none")

    @patch('llm.vllm_client.get_dynamic_config_value')
    @patch('llm.vllm_client.OpenAI')
    def test_global_thinking_off_sends_none(self, mock_openai_class, mock_config):
        mock_config.side_effect = _config_side_effect({('llm', 'vllm', 'enable_thinking'): False})
        mock_openai_class.return_value = _mock_openai_response()

        from llm.vllm_client import VLLMClient
        VLLMClient().call_api(
            model="qwen4-35b-a3b",
            messages=[{"role": "user", "content": "Hello"}],
        )

        kwargs = mock_openai_class.return_value.chat.completions.create.call_args.kwargs
        self.assertEqual(kwargs["reasoning_effort"], "none")

    @patch('llm.vllm_client.get_dynamic_config_value')
    @patch('llm.vllm_client.OpenAI')
    def test_reasoning_extracted_from_reasoning_field(self, mock_openai_class, mock_config):
        mock_config.side_effect = _config_side_effect()
        mock_openai_class.return_value = _mock_openai_response(
            content="最终回复", reasoning="思考过程", field='reasoning'
        )

        from llm.vllm_client import VLLMClient
        result = VLLMClient().call_api(
            model="qwen4-35b-a3b",
            messages=[{"role": "user", "content": "Hello"}],
        )

        self.assertEqual(result.choices[0].message.reasoning_content, "思考过程")

    @patch('llm.vllm_client.get_dynamic_config_value')
    @patch('llm.vllm_client.OpenAI')
    def test_reasoning_content_field_still_supported(self, mock_openai_class, mock_config):
        """Qwen3.8 / DeepSeek 走 reasoning_content 的旧路径不受影响"""
        mock_config.side_effect = _config_side_effect()
        mock_openai_class.return_value = _mock_openai_response(
            content="最终回复", reasoning="思考过程", field='reasoning_content'
        )

        from llm.vllm_client import VLLMClient
        result = VLLMClient().call_api(
            model="qwen3.8:27b",
            messages=[{"role": "user", "content": "Hello"}],
        )

        self.assertEqual(result.choices[0].message.reasoning_content, "思考过程")

    @patch('llm.vllm_client.get_dynamic_config_value')
    @patch('llm.vllm_client.OpenAI')
    def test_qwen38_keeps_chat_template_kwargs(self, mock_openai_class, mock_config):
        """Qwen3.8 仍走 extra_body.chat_template_kwargs，不下发顶层 reasoning_effort"""
        mock_config.side_effect = _config_side_effect()
        mock_openai_class.return_value = _mock_openai_response()

        from llm.vllm_client import VLLMClient
        VLLMClient().call_api(
            model="qwen3.8:27b",
            messages=[{"role": "user", "content": "Hello"}],
            thinking_effort="high",
        )

        kwargs = mock_openai_class.return_value.chat.completions.create.call_args.kwargs
        self.assertNotIn("reasoning_effort", kwargs)
        self.assertEqual(kwargs["extra_body"]["chat_template_kwargs"]["reasoning_effort"], "xhigh")


class TestVLLMQwen4DefaultBilling(unittest.TestCase):
    """默认档位目录：qwen4 已登记、vllm × qwen3.8:27b 已刻意摘除"""

    def test_qwen4_default_tier_registered(self):
        from config.default_vendor_model_billing import get_default_for_vendor_model

        item = get_default_for_vendor_model('vllm', 'qwen4-35b-a3b')
        self.assertIsNotNone(item)
        tier = item['tiers'][0]
        self.assertEqual(tier['input_token_threshold'], 200000)
        self.assertEqual(tier['out_token_threshold'], 10000)
        self.assertEqual(tier['cache_read_threshold'], 100000)

    def test_qwen38_removed_from_vllm_defaults(self):
        """停用后不得再登记 vllm × qwen3.8:27b，否则后台还原会把下架模型挂回来"""
        from config.default_vendor_model_billing import get_default_for_vendor_model

        self.assertIsNone(get_default_for_vendor_model('vllm', 'qwen3.8:27b'))
        self.assertIsNotNone(get_default_for_vendor_model('ollama', 'qwen3.8:27b'))


if __name__ == '__main__':
    unittest.main()
