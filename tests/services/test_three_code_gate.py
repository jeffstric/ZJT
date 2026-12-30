# -*- coding: utf-8 -*-
"""three_code_gate 三态判定（同源真源）单测。

背景（2026-12-22）：「本次是否要求 LLM 每镜输出 three_scene_code」此前散在
6 处各自回答（解析器段上下文+许可证、条款/示例注入分支的 config 常量、编排层
下发与合并剥离的 request_config、下游补写/道具锁定/回看只看段上下文），任意
两处漂移都不报错，只会表现为模型没写、诊断误报缺码、写完被合并阶段删掉。
本文件锁定三态语义与各分支归类。
"""
import importlib.util

import pytest

from config.constant import SpatialPromptConstants
from config.three_scene_constants import ThreeCodeGateConstants
from services.storyboard_spatial import provider as spatial_provider_module
from services.storyboard_spatial.three_code_gate import (
    missing_three_code_assets,
    three_code_gate,
)

_HAS_ENTERPRISE = importlib.util.find_spec("enterprise") is not None


@pytest.fixture
def commercial_provider(monkeypatch):
    """注册真实商业 Provider 并放行许可证 gate（本地无许可证）。"""
    import enterprise.services.license.runtime as license_runtime_module

    monkeypatch.setattr(license_runtime_module, "require_commercial_license", lambda: None)
    monkeypatch.setattr(license_runtime_module, "is_commercial_license_allowed", lambda: True)
    from services.storyboard_spatial.commercial_provider import (
        EnterpriseStoryboardSpatialProvider,
    )

    provider = EnterpriseStoryboardSpatialProvider()
    monkeypatch.setattr(spatial_provider_module, "_provider", provider)
    return provider


class _StubProvider:
    """只暴露部分资产的 Provider：缺的名字按 AttributeError 处理。"""

    available = True

    def __init__(self, assets):
        self._assets = assets

    def __getattr__(self, name):
        try:
            return self._assets[name]
        except KeyError:
            raise AttributeError(name)


def _all_assets():
    return {
        ThreeCodeGateConstants.CLAUSE_ASSET: "条款正文",
        ThreeCodeGateConstants.EXAMPLE_ASSET: lambda example: example,
        ThreeCodeGateConstants.DESC_STYLE_ASSET: lambda example: example,
    }


def test_not_requested_without_quality_mode_or_context():
    for context in ({}, None, "not-a-dict", {"quality_mode": False}):
        assert three_code_gate(context) == ThreeCodeGateConstants.NOT_REQUESTED


def test_not_requested_when_director_stage_off():
    assert three_code_gate(
        {"quality_mode": True, "enable_three_scene_code": False}
    ) == ThreeCodeGateConstants.NOT_REQUESTED


def test_not_requested_without_provider(monkeypatch):
    monkeypatch.setattr(spatial_provider_module, "_provider", None)
    assert three_code_gate({"quality_mode": True}) == ThreeCodeGateConstants.NOT_REQUESTED


def test_asset_missing_is_distinct_from_requested(monkeypatch):
    """缺任一必需资产 → ASSET_MISSING（不注入、不按缺码诊断）。"""
    assets = _all_assets()
    assets.pop(ThreeCodeGateConstants.CLAUSE_ASSET)
    monkeypatch.setattr(spatial_provider_module, "_provider", _StubProvider(assets))

    assert three_code_gate({"quality_mode": True}) == ThreeCodeGateConstants.ASSET_MISSING
    assert missing_three_code_assets() == [ThreeCodeGateConstants.CLAUSE_ASSET]


def test_requested_when_provider_and_assets_ready(monkeypatch):
    monkeypatch.setattr(spatial_provider_module, "_provider", _StubProvider(_all_assets()))

    assert three_code_gate({"quality_mode": True}) == ThreeCodeGateConstants.REQUESTED
    assert missing_three_code_assets() == []


@pytest.mark.skipif(not _HAS_ENTERPRISE, reason="依赖商业包（enterprise）")
def test_real_commercial_provider_exposes_required_assets(commercial_provider):
    """真 Provider 必须导出三个必需资产，否则线上恒为 ASSET_MISSING。"""
    assert missing_three_code_assets() == []
    assert three_code_gate({"quality_mode": True}) == ThreeCodeGateConstants.REQUESTED


@pytest.mark.skipif(not _HAS_ENTERPRISE, reason="依赖商业包（enterprise）")
def test_async_3d_takes_over_is_not_requested(monkeypatch, commercial_provider):
    """异步 3D 接管时拆分不再要求该字段（此前诊断与参考图仍按「要」执行）。"""
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_PROMPT_ENABLED", True)
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_3D_ASYNC_ENABLED", True)

    assert three_code_gate({"quality_mode": True}) == ThreeCodeGateConstants.NOT_REQUESTED
