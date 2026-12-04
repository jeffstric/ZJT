"""自托管 ComfyUI 实例池 provider 注册表。

管理界面与通用管理 API 只面向本注册表，不写死任何云平台。新增平台时实现
BaseComfyUIInstanceManager 子类并注册 label/config_prefix/capabilities 即可。
"""
from dataclasses import dataclass
from typing import Dict, List, Optional

from config.constant import COMFYUI_INSTANCE_POOL_MAX

from .autodl_pro_instance_manager import autodl_pro_instance_manager
from .compshare_instance_manager import compshare_instance_manager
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


# 当前注册 provider：仙宫云、优云智算、AutoDL Pro。新增 provider 在此追加注册。
register_pool_provider(PoolProviderSpec(
    provider="xiangongyun",
    label="仙宫云",
    manager=xiangongyun_instance_manager,
    config_prefix="xiangongyun",
    # 池化前的旧任务以 implementation=112 落库（2026-12-01 已随自托管 ID 顺延迁移到
    # 128，此处必须保持一致，否则旧任务会被漏统计进「活跃任务数」）
    legacy_implementation_id=128,
    capabilities=PoolProviderCapabilities(
        provision=True,
        destroy=True,
        provision_action="xgy_provision_modal",
        destroy_url_template="/api/admin/xiangongyun/provision/{instance_id}/destroy",
    ),
))

# 优云智算（Compshare，UCloud 旗下 GPU 云）：凭据用运营方 AccessKey ID/Secret（系统配置），
# 开通无需用户粘贴 token，前端走 confirm + 轮询的轻流程（见 admin.js openCompshareProvisionFlow）。
register_pool_provider(PoolProviderSpec(
    provider="compshare",
    label="优云智算",
    manager=compshare_instance_manager,
    config_prefix="compshare",
    capabilities=PoolProviderCapabilities(
        provision=True,
        destroy=True,
        provision_action="compshare_provision_flow",
        destroy_url_template="/api/admin/compshare/provision/{instance_id}/destroy",
    ),
))

# AutoDL Pro（api.autodl.com 容器实例 Pro，2026-11-30 入池）：凭据为开发者 Token
#（autodl_pro.api_key，is_sensitive）；一键开通/销毁端点尚未实现
#（见 docs/drivers/autodl_pro_comfyui_api_config.md 后续待办），capabilities 全 False——
# 管理页可做成员编辑/摘池/重置熔断，但不展示开通/销毁按钮；实例销毁走
# 平台控制台或 autodl_pro_instance_manager.destroy_instance。
register_pool_provider(PoolProviderSpec(
    provider="autodl_pro",
    label="AutoDL Pro",
    manager=autodl_pro_instance_manager,
    config_prefix="autodl_pro",
))
