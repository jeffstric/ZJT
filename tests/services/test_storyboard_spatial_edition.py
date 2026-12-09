"""3D 空间商业 Provider 门面的社区/商业分发断言。

社区版（未注册 Provider）：legacy 兼容行为保持，显式商业入口抛
``StoryboardEnterpriseFeatureRequired``（error_code=``enterprise_only``）。
商业版（已注册 Provider）：门面按协议委托真实实现，注册幂等，
``available`` 随授权状态动态评估。
"""

import pytest

from services.storyboard_spatial import (
    StoryboardEnterpriseFeatureRequired,
    build_spatial_prompt_context,
    derive_screen_projection,
    repair_spatial_layout_continuity,
)
from services.storyboard_spatial import provider as spatial_provider_module
from services.storyboard_spatial.provider import (
    get_spatial_provider,
    is_available,
    register_provider,
    require_spatial_provider,
    reset_provider,
)


class _FakeSpatialProvider:
    """协议形状的最小商业桩：记录调用并把 available 设为可变状态。"""

    def __init__(self, *, available: bool = True):
        self._available = available
        self.calls = []

    @property
    def available(self) -> bool:
        return self._available

    def build_spatial_prompt_context(self, spatial_layout, spatial_world=None):
        self.calls.append(("build_spatial_prompt_context", spatial_layout))
        return {"source": "fake-enterprise"}

    def build_spatial_world_index(self, parsed_or_prompt):
        return {"source": "fake-enterprise"}

    def derive_screen_projection(self, entity, camera_pose, world_index):
        return {"source": "fake-enterprise"}

    def repair_spatial_layout_continuity(self, parsed_data):
        return {"repaired": True, "input": parsed_data}


@pytest.fixture(autouse=True)
def _isolated_provider_state(monkeypatch):
    """隔离模块级 Provider 全局状态，测试后自动还原。"""
    monkeypatch.setattr(spatial_provider_module, "_provider", None)


def test_community_without_provider_rejects_enterprise_projection():
    assert get_spatial_provider() is None

    with pytest.raises(StoryboardEnterpriseFeatureRequired) as exc:
        derive_screen_projection({}, {}, {})

    assert exc.value.error_code == "enterprise_only"
    assert "效果模式" in str(exc.value)


def test_community_without_provider_keeps_legacy_layout_compatible():
    context = build_spatial_prompt_context(
        {
            "containers": [
                {
                    "name": "泡泡蒸汽车",
                    "slots": [
                        {
                            "occupant_type": "character",
                            "name": "奶昔_Milkshake",
                            "slot": "驾驶座",
                            "screen_position": "画面右侧",
                            "visibility": "visible",
                        }
                    ],
                }
            ]
        }
    )

    assert context["visible_entities"][0]["screen_position"] == "画面右侧"
    assert context["visible_entities"][0]["derived_screen_position"] is None


def test_community_without_provider_repair_remains_passthrough():
    parsed = {"characters": [], "shot_groups": []}

    assert repair_spatial_layout_continuity(parsed) is parsed


def test_registered_provider_delegates_facade_calls():
    fake = _FakeSpatialProvider()
    register_provider(fake)

    assert get_spatial_provider() is fake
    assert build_spatial_prompt_context({"containers": []}) == {
        "source": "fake-enterprise"
    }
    assert derive_screen_projection({}, {}, {}) == {"source": "fake-enterprise"}
    assert repair_spatial_layout_continuity({"a": 1}) == {
        "repaired": True,
        "input": {"a": 1},
    }
    assert fake.calls == [("build_spatial_prompt_context", {"containers": []})]
    assert is_available() is True


def test_registration_is_idempotent_and_last_provider_wins():
    first = _FakeSpatialProvider()
    second = _FakeSpatialProvider(available=False)

    register_provider(first)
    register_provider(second)

    assert get_spatial_provider() is second
    assert is_available() is False


def test_reset_provider_restores_community_behavior():
    register_provider(_FakeSpatialProvider())
    reset_provider()

    assert get_spatial_provider() is None
    assert is_available() is False
    parsed = {"characters": []}
    assert repair_spatial_layout_continuity(parsed) is parsed


def test_license_loss_flips_availability_without_reregistration():
    fake = _FakeSpatialProvider(available=True)
    register_provider(fake)
    assert is_available() is True

    # 授权失效：Provider 仍在册，但动态 available 翻转，能力位同步变 false。
    fake._available = False
    assert is_available() is False
    assert get_spatial_provider() is fake


def test_require_provider_raises_enterprise_only_when_missing():
    with pytest.raises(StoryboardEnterpriseFeatureRequired):
        require_spatial_provider()
