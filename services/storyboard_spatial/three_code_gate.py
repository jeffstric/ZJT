"""「本次是否要求 LLM 每镜输出 three_scene_code」的唯一判定真源。

背景（2026-12-22）：同一个问题此前散在 6 处各自回答——解析器
``_three_code_requested``（段上下文 + 许可证）、条款/示例注入分支
（config 常量）、编排层下发与合并剥离（request_config）、下游角色补写/
道具锁定/空间回看（只看段上下文）。任意两处漂移都不报错，只会表现为
模型没写、诊断误报缺码、写完被合并阶段删掉。

本模块把判定收敛成三态（``ThreeCodeGateConstants``）：

- ``NOT_REQUESTED``：不要求（速度/均衡模式、导演台关闭、异步 3D 接管、
  社区版或许可证失效）——不注入、不诊断、不做 3D 后处理；
- ``ASSET_MISSING``：要求但商业资产缺失——同样不注入，但诊断明确记
  「未要求」而非「要求但缺码」；
- ``REQUESTED``：要求且资产齐备——注入条款与示例、附场景参考图、缺码
  时落现场快照。

调用方一律只读 ``three_code_gate`` 的返回值，不再各自读段上下文 /
request_config / config 常量（见 docs/storyboard/storyboard_script_split_qc.md）。
"""
import logging
from typing import Any, Dict, List, Optional

from config.constant import SpatialPromptConstants
from config.three_scene_constants import ThreeCodeGateConstants

from .provider import get_spatial_provider, is_available

logger = logging.getLogger(__name__)


def provider_asset(name: str):
    """读取商业提示词资产；取不到（未注册/缺资产/许可证失效）返回 None。

    老商业包可能缺少后加的资产（AttributeError）、缺实现模块（ImportError）
    或许可证在能力判定后瞬间失效（LicenseAccessDenied）——统一按「取不到」
    处理，只告警不抛，不能让整个拆分因附加条款缺失崩掉（真机事故模式：
    老投递包缺模块导致接口 500）。
    """
    provider = get_spatial_provider()
    if provider is None:
        return None
    try:
        return getattr(provider, name)
    except Exception:
        logger.warning("商业提示词资产不可用，跳过注入：%s", name, exc_info=True)
        return None


def spatial_prompt_mode() -> bool:
    """空间提示词新 schema 是否生效（storyboard_spatial_prompt_plan.md P1）。

    总开关 SpatialPromptConstants.SPATIAL_PROMPT_ENABLED + 商业资产可用
    （老商业包没有 SPATIAL_PROMPT_REQUIREMENTS 时降级回旧链路，避免「示例
    要求 spatial_prompt 却没有条款解释」的半启用态）。
    """
    if not SpatialPromptConstants.SPATIAL_PROMPT_ENABLED:
        return False
    return bool(provider_asset("SPATIAL_PROMPT_REQUIREMENTS"))


def spatial_3d_async_enabled() -> bool:
    """3D 是否改由异步任务生成（D2；依赖空间提示词模式开启）。

    开启时拆分不再要求/消费 three_scene_code——3D 代码条款、上一镜代码、
    布景世界、取景守卫都不进拆分，由 spatial_3d_task 后台补齐。
    """
    return bool(
        SpatialPromptConstants.SPATIAL_3D_ASYNC_ENABLED
        and SpatialPromptConstants.SPATIAL_PROMPT_ENABLED
    )


def missing_three_code_assets() -> List[str]:
    """拆分口径 3D 链路缺失的必需资产名（齐备时返回空表）。"""
    return [
        name
        for name in ThreeCodeGateConstants.REQUIRED_ASSETS
        if not provider_asset(name)
    ]


def three_code_gate(segment_context: Optional[Dict[str, Any]]) -> str:
    """本次调用是否要求 LLM 每镜输出 three_scene_code（三态）。

    条款注入、示例注入、场景参考图、缺码诊断、代码链审计、角色补写、
    道具 id 锁定、空间回看共用本判定。
    """
    ctx = segment_context if isinstance(segment_context, dict) else {}
    if not (ctx.get("quality_mode") and ctx.get("enable_three_scene_code", True)):
        return ThreeCodeGateConstants.NOT_REQUESTED
    if spatial_prompt_mode() and spatial_3d_async_enabled():
        # 异步 3D（D2）：three_scene_code 由后台任务生成，拆分不要求。
        # 此前该分支只换条款、不参与判定，诊断与场景参考图仍按「要」执行，
        # 每次调用都误报缺码。
        return ThreeCodeGateConstants.NOT_REQUESTED
    if not is_available():
        # 社区版/旧商业包/注册失败/许可证失效：整链跳过，标准拆分照常。
        return ThreeCodeGateConstants.NOT_REQUESTED
    if missing_three_code_assets():
        return ThreeCodeGateConstants.ASSET_MISSING
    return ThreeCodeGateConstants.REQUESTED


__all__ = [
    "missing_three_code_assets",
    "provider_asset",
    "spatial_3d_async_enabled",
    "spatial_prompt_mode",
    "three_code_gate",
]
