"""
OpenAIBaseClient 单元测试

测试请求 payload 中的 base64 图片脱敏（截断）逻辑。
"""
import os
import sys
import unittest
from unittest.mock import patch, MagicMock

import httpx
from openai import APIConnectionError

current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(os.path.dirname(current_dir))
sys.path.insert(0, project_root)

from llm.openai_base_client import OpenAIBaseClient, _should_retry_without_proxy


class TestableOpenAIClient(OpenAIBaseClient):
    """测试用子类，不调用真实配置"""
    def _refresh_config(self):
        self.api_key = "sk-test12345678"
        self.base_url = "http://localhost:8080"
        self.vendor_name = "test"
        self.thinking_mode = None


class TestPayloadSanitization(unittest.TestCase):
    """测试日志脱敏逻辑"""

    def test_base64_image_truncated(self):
        """测试 base64 图片数据在日志中被截断"""
        with patch('llm.openai_base_client._get_llm_logger') as mock_get_logger:
            mock_logger = MagicMock()
            mock_get_logger.return_value = mock_logger

            with patch('llm.openai_base_client.OpenAI') as mock_openai_cls:
                mock_client = MagicMock()
                mock_openai_cls.return_value = mock_client
                mock_completion = MagicMock()
                mock_completion.choices = [MagicMock()]
                mock_completion.choices[0].message.content = "hi"
                mock_completion.choices[0].message.tool_calls = None
                mock_completion.usage = None
                mock_client.chat.completions.create.return_value = mock_completion

                client = TestableOpenAIClient()
                base64_data = "data:image/jpeg;base64," + "A" * 500
                messages = [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "describe this"},
                            {"type": "image_url", "image_url": {"url": base64_data}}
                        ]
                    }
                ]
                client.call_api("gpt-4", messages=messages)

                # 检查日志中是否包含截断标记
                found_truncated = False
                for call in mock_logger.info.call_args_list:
                    args = call[0]
                    if args and isinstance(args[0], str) and "base64 truncated" in args[0]:
                        found_truncated = True
                        break
                self.assertTrue(found_truncated, "base64 图片数据应在日志中被截断")

    def test_short_base64_not_truncated(self):
        """测试短 base64 数据不被截断"""
        with patch('llm.openai_base_client._get_llm_logger') as mock_get_logger:
            mock_logger = MagicMock()
            mock_get_logger.return_value = mock_logger

            with patch('llm.openai_base_client.OpenAI') as mock_openai_cls:
                mock_client = MagicMock()
                mock_openai_cls.return_value = mock_client
                mock_completion = MagicMock()
                mock_completion.choices = [MagicMock()]
                mock_completion.choices[0].message.content = "hi"
                mock_completion.choices[0].message.tool_calls = None
                mock_completion.usage = None
                mock_client.chat.completions.create.return_value = mock_completion

                client = TestableOpenAIClient()
                base64_data = "data:image/jpeg;base64,SHORT"
                messages = [
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": base64_data}}
                        ]
                    }
                ]
                client.call_api("gpt-4", messages=messages)

                found_original = False
                for call in mock_logger.info.call_args_list:
                    args = call[0]
                    if args and isinstance(args[0], str) and "SHORT" in args[0] and "base64 truncated" not in args[0]:
                        found_original = True
                        break
                self.assertTrue(found_original, "短 base64 数据应保持原样")

    def test_long_text_truncated(self):
        """测试超长文本在日志中被截断"""
        with patch('llm.openai_base_client._get_llm_logger') as mock_get_logger:
            mock_logger = MagicMock()
            mock_get_logger.return_value = mock_logger

            with patch('llm.openai_base_client.OpenAI') as mock_openai_cls:
                mock_client = MagicMock()
                mock_openai_cls.return_value = mock_client
                mock_completion = MagicMock()
                mock_completion.choices = [MagicMock()]
                mock_completion.choices[0].message.content = "hi"
                mock_completion.choices[0].message.tool_calls = None
                mock_completion.usage = None
                mock_client.chat.completions.create.return_value = mock_completion

                client = TestableOpenAIClient()
                long_text = "A" * 2500
                messages = [{"role": "user", "content": long_text}]
                client.call_api("gpt-4", messages=messages)

                found_truncated = False
                for call in mock_logger.info.call_args_list:
                    args = call[0]
                    if args and isinstance(args[0], str) and "truncated" in args[0] and "total 2500" in args[0]:
                        found_truncated = True
                        break
                self.assertTrue(found_truncated, "超长文本应在日志中被截断")

    def test_original_kwargs_unchanged(self):
        """测试原始 kwargs 不会被脱敏逻辑修改"""
        with patch('llm.openai_base_client._get_llm_logger'):
            with patch('llm.openai_base_client.OpenAI') as mock_openai_cls:
                mock_client = MagicMock()
                mock_openai_cls.return_value = mock_client
                mock_completion = MagicMock()
                mock_completion.choices = [MagicMock()]
                mock_completion.choices[0].message.content = "hi"
                mock_completion.choices[0].message.tool_calls = None
                mock_completion.usage = None
                mock_client.chat.completions.create.return_value = mock_completion

                client = TestableOpenAIClient()
                base64_data = "data:image/jpeg;base64," + "A" * 500
                messages = [
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": base64_data}}
                        ]
                    }
                ]
                client.call_api("gpt-4", messages=messages)

                call_kwargs = mock_client.chat.completions.create.call_args.kwargs
                original_url = call_kwargs["messages"][0]["content"][0]["image_url"]["url"]
                self.assertEqual(len(original_url), len(base64_data))
                self.assertTrue(original_url.endswith("A" * 500))

    def test_no_messages_no_crash(self):
        """测试空消息列表不崩溃"""
        with patch('llm.openai_base_client._get_llm_logger') as mock_get_logger:
            mock_logger = MagicMock()
            mock_get_logger.return_value = mock_logger

            with patch('llm.openai_base_client.OpenAI') as mock_openai_cls:
                mock_client = MagicMock()
                mock_openai_cls.return_value = mock_client
                mock_completion = MagicMock()
                mock_completion.choices = [MagicMock()]
                mock_completion.choices[0].message.content = "hi"
                mock_completion.choices[0].message.tool_calls = None
                mock_completion.usage = None
                mock_client.chat.completions.create.return_value = mock_completion

                client = TestableOpenAIClient()
                client.call_api("gpt-4", messages=[])
                mock_client.chat.completions.create.assert_called_once()


    def test_agent_id_and_reasoning_content_logged(self):
        with patch('llm.openai_base_client._get_llm_logger') as mock_get_logger:
            mock_logger = MagicMock()
            mock_get_logger.return_value = mock_logger

            with patch('llm.openai_base_client.OpenAI') as mock_openai_cls:
                mock_client = MagicMock()
                mock_openai_cls.return_value = mock_client
                mock_completion = MagicMock()
                mock_completion.choices = [MagicMock()]
                mock_completion.choices[0].message.content = "done"
                mock_completion.choices[0].message.tool_calls = None
                mock_completion.choices[0].message.reasoning_content = "expert private reasoning trace"
                mock_completion.usage = None
                mock_client.chat.completions.create.return_value = mock_completion

                client = TestableOpenAIClient()
                client.call_api(
                    "gpt-4",
                    messages=[{"role": "user", "content": "hello"}],
                    agent_id="expert_marketing-image",
                    agent_scope="expert",
                )

                logged = "\n".join(
                    str(call.args[0])
                    for call in mock_logger.info.call_args_list
                    if call.args
                )
                self.assertIn("Agent: expert_marketing-image", logged)
                self.assertIn("Agent scope: expert", logged)
                self.assertIn("expert private reasoning trace", logged)

    def test_direct_retry_only_for_proxy_connect_failure(self):
        error = APIConnectionError(request=MagicMock())
        error.__cause__ = httpx.ConnectError('proxy refused')
        with (
            patch('llm.openai_base_client.getproxies', return_value={'https': 'http://127.0.0.1:9'}),
            patch('llm.openai_base_client.proxy_bypass', return_value=False),
        ):
            self.assertTrue(_should_retry_without_proxy('https://example.com', error))

        error.__cause__ = httpx.ReadTimeout('response timeout')
        with patch('llm.openai_base_client.getproxies', return_value={'https': 'http://127.0.0.1:9'}):
            self.assertFalse(_should_retry_without_proxy('https://example.com', error))

    def test_proxy_connection_failure_retries_direct(self):
        proxy_client = MagicMock()
        proxy_client.chat.completions.create.side_effect = APIConnectionError(request=MagicMock())
        direct_client = MagicMock()
        completion = MagicMock()
        completion.choices = [MagicMock()]
        completion.choices[0].message.content = "direct ok"
        completion.choices[0].message.tool_calls = None
        completion.choices[0].message.reasoning_content = None
        completion.usage = None
        direct_client.chat.completions.create.return_value = completion

        with (
            patch('llm.openai_base_client._get_llm_logger'),
            patch('llm.openai_base_client._should_retry_without_proxy', return_value=True) as should_retry,
            patch('llm.openai_base_client.OpenAI', side_effect=[proxy_client, direct_client]) as openai_cls,
            patch('llm.openai_base_client.httpx.Client') as http_client_cls,
        ):
            TestableOpenAIClient().call_api("gpt-4", messages=[{"role": "user", "content": "hi"}])

        self.assertEqual(openai_cls.call_count, 2)
        self.assertIsInstance(should_retry.call_args.args[1], APIConnectionError)
        self.assertTrue(http_client_cls.call_args.kwargs['trust_env'] is False)
        proxy_client.close.assert_called_once()
        direct_client.close.assert_called_once()
        direct_client.chat.completions.create.assert_called_once()

    def test_connection_failure_without_proxy_does_not_retry(self):
        sdk_client = MagicMock()
        sdk_client.chat.completions.create.side_effect = APIConnectionError(request=MagicMock())

        with (
            patch('llm.openai_base_client._get_llm_logger'),
            patch('llm.openai_base_client._should_retry_without_proxy', return_value=False),
            patch('llm.openai_base_client.OpenAI', return_value=sdk_client) as openai_cls,
        ):
            with self.assertRaises(APIConnectionError):
                TestableOpenAIClient().call_api("gpt-4", messages=[{"role": "user", "content": "hi"}])

        self.assertEqual(openai_cls.call_count, 1)
        sdk_client.close.assert_called_once()


class TestRequestMaxRetries(unittest.TestCase):
    """request_max_retries 传输层重试控制（2026-12-04 单步统一预算）"""

    def _mock_completion(self):
        mock_completion = MagicMock()
        mock_completion.choices = [MagicMock()]
        mock_completion.choices[0].message.content = "hi"
        mock_completion.choices[0].message.tool_calls = None
        mock_completion.usage = None
        return mock_completion

    def test_request_max_retries_uses_with_options(self):
        """request_max_retries=0 → client.with_options(max_retries=0)，禁 SDK 隐式重试"""
        with patch('llm.openai_base_client._get_llm_logger'):
            with patch('llm.openai_base_client.OpenAI') as mock_openai_cls:
                mock_client = MagicMock()
                mock_openai_cls.return_value = mock_client
                mock_client.with_options.return_value = mock_client
                mock_client.chat.completions.create.return_value = self._mock_completion()

                client = TestableOpenAIClient()
                client.call_api(
                    "gpt-4",
                    messages=[{"role": "user", "content": "hi"}],
                    request_max_retries=0,
                )

                mock_client.with_options.assert_called_once_with(max_retries=0)
                mock_client.chat.completions.create.assert_called_once()

    def test_default_none_keeps_sdk_retry_behavior(self):
        """默认 None：不调用 with_options，保持 OpenAI SDK 默认重试行为"""
        with patch('llm.openai_base_client._get_llm_logger'):
            with patch('llm.openai_base_client.OpenAI') as mock_openai_cls:
                mock_client = MagicMock()
                mock_openai_cls.return_value = mock_client
                mock_client.chat.completions.create.return_value = self._mock_completion()

                client = TestableOpenAIClient()
                client.call_api("gpt-4", messages=[{"role": "user", "content": "hi"}])

                mock_client.with_options.assert_not_called()
                mock_client.chat.completions.create.assert_called_once()

    def test_proxy_direct_retry_keeps_request_max_retries(self):
        """代理直连重试后重建的 client 同样应用 request_max_retries（2026-12-09 修复）。

        回归背景：直连重试分支重建 client 后未重新 with_options，SDK 默认
        max_retries=2 静默恢复——显式传 0 的调用方（3D 空间回看，预算防击穿）
        走直连重试后单次调用最长 3×request_timeout。
        """
        proxy_client = MagicMock()
        # with_options 返回新对象（SDK 语义）：请求真正发出、抛错的是它
        proxy_effective = MagicMock()
        proxy_effective.chat.completions.create.side_effect = APIConnectionError(request=MagicMock())
        proxy_client.with_options.return_value = proxy_effective
        direct_client = MagicMock()
        direct_client.with_options.return_value = direct_client
        direct_client.chat.completions.create.return_value = self._mock_completion()

        with (
            patch('llm.openai_base_client._get_llm_logger'),
            patch('llm.openai_base_client._should_retry_without_proxy', return_value=True),
            patch('llm.openai_base_client.OpenAI', side_effect=[proxy_client, direct_client]),
            patch('llm.openai_base_client.httpx.Client'),
        ):
            TestableOpenAIClient().call_api(
                "gpt-4", messages=[{"role": "user", "content": "hi"}],
                request_max_retries=0,
            )

        # 首建与直连重建都应用预算：重建丢预算正是本修复点
        proxy_client.with_options.assert_called_once_with(max_retries=0)
        direct_client.with_options.assert_called_once_with(max_retries=0)
        direct_client.chat.completions.create.assert_called_once()


if __name__ == '__main__':
    unittest.main()
