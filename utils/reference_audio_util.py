"""参考音频生成的通道选择与 VoxCPM2 客户端配置。

角色参考音频生成有三个业务入口（角色编辑页 REST、角色 MCP 工具、通用 MCP 工具），
统一通过本模块按动态配置 ``tts.reference_audio_provider`` 选择异步任务实现方：
缺省 ``voxcpm``（自托管 VoxCPM2 文字音色设计，地址与 Key 都有内置默认值，开箱即用），
``runninghub``（RunningHub AI App）仅作应急回退。
VoxCPM2 驱动也从这里读服务地址与密钥。

方案与上线说明见 docs/audio/voxcpm2_reference_audio_migration_handoff.md。
"""
import logging
from typing import Dict, Optional

from config.config_util import get_dynamic_config_value
from config.tts_constants import ReferenceAudioConstants, VoxCpm2Constants
from config.unified_config import AsyncTaskImplementationId

logger = logging.getLogger(__name__)

# 通道取值 → 异步任务实现方
_PROVIDER_IMPLEMENTATIONS = {
    ReferenceAudioConstants.PROVIDER_RUNNINGHUB: AsyncTaskImplementationId.RUNNINGHUB_AUDIO,
    ReferenceAudioConstants.PROVIDER_VOXCPM: AsyncTaskImplementationId.VOXCPM_AUDIO,
}


def get_reference_audio_provider() -> str:
    """读取参考音频生成通道（voxcpm / runninghub）；未配置或非法值回退缺省通道。"""
    provider = get_dynamic_config_value(
        ReferenceAudioConstants.PROVIDER_CONFIG_SECTION,
        ReferenceAudioConstants.PROVIDER_CONFIG_KEY,
        default=ReferenceAudioConstants.PROVIDER_DEFAULT,
    )
    normalized = str(provider or '').strip().lower()
    if normalized in _PROVIDER_IMPLEMENTATIONS:
        return normalized
    if normalized:
        logger.warning(
            f"Unknown reference_audio_provider '{provider}', "
            f"falling back to {ReferenceAudioConstants.PROVIDER_DEFAULT}"
        )
    return ReferenceAudioConstants.PROVIDER_DEFAULT


def get_reference_audio_implementation() -> int:
    """当前通道对应的异步任务实现方 ID（AsyncTaskImplementationId）。"""
    return _PROVIDER_IMPLEMENTATIONS[get_reference_audio_provider()]


def get_voxcpm_config() -> Dict[str, str]:
    """读取 VoxCPM2 服务配置（DB 优先 YAML 兜底，支持热更新）。

    两项留空都回退内置默认值（公网入口 + 默认 Key），部署即用、无需额外配置；
    在管理后台覆盖 api_url 可切到内网/自建实例（内网直连免鉴权）。
    """
    api_url = (
        get_dynamic_config_value(
            VoxCpm2Constants.CONFIG_SECTION,
            VoxCpm2Constants.API_URL_CONFIG_KEY,
            default=VoxCpm2Constants.DEFAULT_API_URL,
        )
        or ''
    ).strip().rstrip('/') or VoxCpm2Constants.DEFAULT_API_URL
    api_key = (
        get_dynamic_config_value(
            VoxCpm2Constants.CONFIG_SECTION,
            VoxCpm2Constants.API_KEY_CONFIG_KEY,
            default='',
        )
        or ''
    ).strip() or VoxCpm2Constants.DEFAULT_API_KEY
    return {'api_url': api_url, 'api_key': api_key}


def check_reference_audio_provider_configured() -> Optional[str]:
    """当前通道不可用时返回给调用方看的错误文案，可用返回 None。

    供 MCP 工具在落任务前快速失败，避免智能体空等一个注定失败的任务。
    缺省的 VoxCPM2 通道地址与 Key 都有内置默认值，鉴权/连通性问题由任务状态回报，这里不拦。
    """
    if get_reference_audio_provider() == ReferenceAudioConstants.PROVIDER_VOXCPM:
        return None
    if not get_dynamic_config_value("runninghub", "api_key", default=""):
        return (
            '参考音频生成功能依赖 RunningHub 服务，但尚未配置 RunningHub API Key。'
            '请在系统设置的快速配置中填写 runninghub.api_key 后重试。'
        )
    return None
