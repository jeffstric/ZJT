"""通用自托管 ComfyUI 实例池 provider 注册表。"""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from task.visual_drivers.comfyui_instance_pool_registry import (
    PoolProviderCapabilities,
    PoolProviderSpec,
    get_pool_provider,
    list_pool_providers,
    register_pool_provider,
    unregister_pool_provider,
)


def test_xiangongyun_is_registered_by_default():
    spec = get_pool_provider("xiangongyun")
    assert spec is not None
    assert spec.label == "仙宫云"
    assert spec.config_prefix == "xiangongyun"
    assert spec.pool_max == 8
    assert spec.capabilities.provision is True
    assert spec.capabilities.destroy is True
    assert "xiangongyun" in [item.provider for item in list_pool_providers()]


def test_unknown_provider_returns_none():
    assert get_pool_provider("not-exists") is None


def test_register_and_unregister_fake_provider():
    spec = PoolProviderSpec(
        provider="fake_provider",
        label="Fake Provider",
        manager=MagicMock(),
        config_prefix="fake",
        capabilities=PoolProviderCapabilities(destroy=True),
    )
    register_pool_provider(spec)
    try:
        assert get_pool_provider("fake_provider") is spec
        assert "fake_provider" in [item.provider for item in list_pool_providers()]
    finally:
        unregister_pool_provider("fake_provider")
    assert get_pool_provider("fake_provider") is None


def test_duplicate_provider_registration_is_rejected():
    spec = PoolProviderSpec(
        provider="duplicate_provider",
        label="Duplicate",
        manager=MagicMock(),
        config_prefix="duplicate",
    )
    register_pool_provider(spec)
    try:
        with pytest.raises(ValueError, match="已注册"):
            register_pool_provider(SimpleNamespace(provider="duplicate_provider"))
    finally:
        unregister_pool_provider("duplicate_provider")
