"""3D 空间商业能力的公共 Provider 门面。

主仓只依赖本模块声明的 ``StoryboardSpatialProvider`` 协议，不读取私有模块
（``enterprise.services.storyboard_spatial``）内部状态。商业包在 Web、独立
Scheduler、拆分 worker、同步任务子进程启动时经 ``register_provider`` 注入
同一套实现；加载失败或旧商业包缺新 Provider 时保持社区行为（``None``），
显式商业请求由 ``require_spatial_provider`` 抛出
``StoryboardEnterpriseFeatureRequired``（error_code=``enterprise_only``）。

许可证语义：Provider 注册成功只代表商业包可执行；每次调用是否放行由
商业侧按请求/任务执行时的授权状态判定（fail-closed），``available`` 为
动态属性，随许可证状态变化，``/api/edition`` 的
``storyboard_spatial_generation`` 能力位与本判定同源。
"""

import logging
from typing import Any, Dict, Optional, Protocol, runtime_checkable

logger = logging.getLogger(__name__)


@runtime_checkable
class StoryboardSpatialProvider(Protocol):
    """商业 3D 空间实现需要满足的最小协议（绑定任务 3 至 5 的业务入口）。

    方法签名与主仓既有公开函数保持一致，调用方以协议为准；
    ``available`` 允许随许可证状态动态变化。
    """

    available: bool

    # --- 空间上下文（预览 / 普通生图共用；社区版有 legacy 兼容实现） ---

    def build_spatial_prompt_context(
        self,
        spatial_layout: Dict[str, Any],
        spatial_world: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]: ...

    def build_spatial_world_index(
        self, parsed_or_prompt: Dict[str, Any]
    ) -> Dict[str, Any]: ...

    def derive_screen_projection(
        self,
        entity: Dict[str, Any],
        camera_pose: Dict[str, Any],
        world_index: Dict[str, Any],
    ) -> Dict[str, Any]: ...

    def repair_spatial_layout_continuity(
        self, parsed_data: Dict[str, Any]
    ) -> Dict[str, Any]: ...

    # 后续任务 3（空间生成/拆分/机位修复）与任务 4（生图决策/成图审查）
    # 的业务入口随迁移逐批补入本协议，保持既有函数签名不变。


_provider: Optional[StoryboardSpatialProvider] = None


def register_provider(provider: StoryboardSpatialProvider) -> None:
    """由已通过版本校验的商业包在进程启动时注册真实实现。

    幂等：重复注册以最后一次为准（商业包升级热切换/测试重复初始化）。
    不在注册时校验授权状态——许可证可后于 Provider 注册激活，
    放行判定在每次业务调用内 fail-closed。
    """
    if provider is None:
        raise ValueError("storyboard spatial Provider 不能为空")
    global _provider
    _provider = provider
    logger.info("[Enterprise] Storyboard spatial provider registered")


def reset_provider() -> None:
    """撤销商业实现，恢复社区行为。用于商业注册失败回滚和测试隔离。"""
    global _provider
    _provider = None


def get_spatial_provider() -> Optional[StoryboardSpatialProvider]:
    """返回当前注册的商业实现；未注册（社区版/旧商业包/注册失败）返回 None。"""
    return _provider


def require_spatial_provider() -> StoryboardSpatialProvider:
    """必需商业入口：未注册实现时抛出统一的 enterprise_only 错误。"""
    if _provider is None:
        from .exceptions import StoryboardEnterpriseFeatureRequired

        raise StoryboardEnterpriseFeatureRequired()
    return _provider


def is_available() -> bool:
    """``/api/edition`` 能力位同源判定：已注册且当前授权可用。"""
    provider = _provider
    if provider is None:
        return False
    try:
        return bool(getattr(provider, "available", False))
    except Exception:
        logger.exception("评估 storyboard spatial Provider 可用性失败")
        return False


__all__ = [
    "StoryboardSpatialProvider",
    "get_spatial_provider",
    "is_available",
    "register_provider",
    "require_spatial_provider",
    "reset_provider",
]
