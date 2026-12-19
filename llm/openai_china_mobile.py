"""
中国移动一站式模型服务平台（MoMA） OpenAI 兼容格式 LLM 客户端
支持 DeepSeek-V4.1-Flash-1017 模型
"""
import logging

from config.config_util import get_dynamic_config_value
from config.constant import LLMModel
from .openai_base_client import OpenAIBaseClient

logger = logging.getLogger(__name__)


class ChinaMobileOpenAIClient(OpenAIBaseClient):
    """中国移动 OpenAI 兼容格式 LLM 客户端"""

    # model 表友好名称 -> 实际 API model ID 映射
    # 官方要求 model 参数严格使用标准模型名称，自定义名称会导致请求失败
    _MODEL_NAME_MAP = {
        LLMModel.DEEPSEEK_V4_FLASH: 'DeepSeek-V4.1-Flash-1017',
    }

    def _refresh_config(self):
        self.api_key = get_dynamic_config_value('llm', 'china_mobile', 'api_key', default='')
        # 官方模型表给 DeepSeek-V4.1-Flash-1017 的调用地址（其余模型为 zhenze-huhehaote 资源池）
        self.base_url = get_dynamic_config_value(
            'llm', 'china_mobile', 'base_url',
            default='https://vip.moma.cmecloud.cn/v1'
        )
        self.vendor_name = 'china_mobile'
        self.thinking_mode = 'enable_thinking'

        if self.api_key:
            logger.info(f"ChinaMobileOpenAIClient config loaded: base_url={self.base_url}")
        else:
            logger.warning("ChinaMobileOpenAIClient: API Key 未配置")

    def _resolve_model_name(self, model: str) -> str:
        actual = self._MODEL_NAME_MAP.get(model, model)
        if actual != model:
            logger.debug(f"ChinaMobileOpenAIClient model mapping: {model} -> {actual}")
        return actual

    def _apply_thinking_params(self, kwargs, enable_thinking, thinking_effort):
        # 1017 实测忽略该参数、始终思考（传 false 仍返回 reasoning_content，不报错）；
        # 仍按官方格式下发，待平台支持后自动生效
        kwargs.setdefault("extra_body", {})
        kwargs["extra_body"].setdefault("chat_template_kwargs", {})
        kwargs["extra_body"]["chat_template_kwargs"]["enable_thinking"] = enable_thinking


_china_mobile_client = None


def get_china_mobile_openai_client() -> ChinaMobileOpenAIClient:
    """获取中国移动 OpenAI 客户端单例"""
    global _china_mobile_client
    if _china_mobile_client is None:
        _china_mobile_client = ChinaMobileOpenAIClient()
    else:
        _china_mobile_client._refresh_config()
    return _china_mobile_client
