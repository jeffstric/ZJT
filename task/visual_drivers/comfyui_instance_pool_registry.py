"""自托管 ComfyUI 实例池 provider 注册表。

管理界面与通用管理 API 只面向本注册表，不写死任何云平台。新增平台时实现
BaseComfyUIInstanceManager 子类并注册 label/config_prefix/capabilities 即可。
"""
from dataclasses import dataclass
from typing import Dict, List, Optional

from config.constant import COMFYUI_INSTANCE_POOL_MAX

from .comfyui_instance_pool import BaseComfyUIInstanceManager
from .xiangongyun_instance_manager import xiangongyun_instance_manager


@dataclass(frozen=True)
class PoolProviderCapabilities:
    provision: bool = False
    destroy: bool = False
    # provider 特有端点；{instance_id} 由前端 encodeURIComponent 后替换。
    provision_action: Optional[str] = None
    destroy_url_template: Optional[str] = None


@dataclass(frozen=True)
class PoolProviderSpec:
    provider: str
    label: str
    manager: BaseComfyUIInstanceManager
    config_prefix: str
    pool_max: int = COMFYUI_INSTANCE_POOL_MAX
    legacy_implementation_id: Optional[int] = None
    capabilities: PoolProviderCapabilities = PoolProviderCapabilities()


_PROVIDERS: Dict[str, PoolProviderSpec] = {}


def register_pool_provider(spec: PoolProviderSpec) -> None:
    """注册 provider；重复 provider 视为配置错误，立即暴露。"""
    provider = (spec.provider or "").strip()
    if not provider:
        raise ValueError("provider 不能为空")
    if provider in _PROVIDERS:
        raise ValueError(f"ComfyUI 实例池 provider 已注册: {provider}")
    _PROVIDERS[provider] = spec


def unregister_pool_provider(provider: str) -> None:
    _PROVIDERS.pop(provider, None)


def get_pool_provider(provider: str) -> Optional[PoolProviderSpec]:
    return _PROVIDERS.get(provider)


def list_pool_providers() -> List[PoolProviderSpec]:
    return sorted(_PROVIDERS.values(), key=lambda item: item.label)


# 当前生产 provider：仙宫云。后续 CompShare/AutoDL Pro 等在此追加注册。
register_pool_provider(PoolProviderSpec(
    provider="xiangongyun",
    label="仙宫云",
    manager=xiangongyun_instance_manager,
    config_prefix="xiangongyun",
    legacy_implementation_id=112,
    capabilities=PoolProviderCapabilities(
        provision=True,
        destroy=True,
        provision_action="xgy_provision_modal",
        destroy_url_template="/api/admin/xiangongyun/provision/{instance_id}/destroy",
    ),
))
