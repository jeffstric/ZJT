"""引擎「描述-布景冲突」落库诊断（desc_stage_conflict）测试。

校对器是 LLM 改写、可能 fail-open；_store_parsed_segment 开头的纯几何复核
保证残留冲突以 location_diagnostics 警告落到分镜上（前端 3D 预览诊断列表
直接显示）。本文件只测纯函数 _append_desc_stage_conflict_diagnostics，
不跑引擎任务循环。
"""
from types import SimpleNamespace

import pytest

from services.script_split_engine import _append_desc_stage_conflict_diagnostics


@pytest.fixture(autouse=True)
def _register_enterprise_spatial_provider(monkeypatch):
    """3D 商业实现已迁 enterprise 包：本文件经主仓编排层触发商业链路，
    统一注册真实 Provider 并放行许可证 gate（本地无许可证）。"""
    import enterprise.services.license.runtime as license_runtime_module

    monkeypatch.setattr(license_runtime_module, "require_commercial_license", lambda: None)
    monkeypatch.setattr(license_runtime_module, "is_commercial_license_allowed", lambda: True)
    from enterprise.services.storyboard_spatial.provider import (
        EnterpriseStoryboardSpatialProvider,
    )
    from services.storyboard_spatial import provider as spatial_provider_module

    monkeypatch.setattr(
        spatial_provider_module, "_provider", EnterpriseStoryboardSpatialProvider()
    )


_STAGE_WORLD = """startScene('保安更衣室');
makeStage('地面', 6.0, 9.0, 0, 0, {h: 0.05});
makeStage('储物柜A', 0.5, 1.8, 2.7, -3.2, {h: 2.0});
makeStage('储物柜B', 0.5, 1.8, 2.7, -1.4, {h: 2.0});
makeStage('长凳', 0.6, 2.6, 0.6, 1.2, {h: 0.45});
makeStage('洗手台', 0.6, 0.5, -2.6, 3.6, {h: 0.85});"""

_STAGE_CODE = (
    "makeActor('李卫国', 0.0, -3.4, {facing: 0, pose: 1});\n"
    "setCamera(-1.9, 1.65, 3.6, 0.0, 1.15, -2.4, 45);"
)

_STAGE_DESC = (
    "全景：【【李卫国】】站在门内侧的通道上，前方沿墙排开一组灰色金属储物柜，"
    "房间中央横着一张深色木质长凳。"
)


def _make_parsed(desc=_STAGE_DESC, with_diagnostics=None):
    shot = {
        "shot_number": 1,
        "shot_id": "s1",
        "location_id": "loc_001",
        "three_scene_code": _STAGE_CODE,
        "opening_frame_description": desc,
        "scene_detail": "",
    }
    if with_diagnostics is not None:
        shot["location_diagnostics"] = with_diagnostics
    return {
        "characters": [{"id": "char_1", "name": "李卫国"}],
        "locations": [{"id": "loc_001", "name": "保安更衣室"}],
        "shot_groups": [{"group_id": "g1", "shots": [shot]}],
    }


def _context(**overrides):
    context = {
        "three_code_aspect": 9.0 / 16.0,
        "location_worlds": [{"name": "保安更衣室", "world_code": _STAGE_WORLD}],
    }
    context.update(overrides)
    return context


def _run(parsed, context):
    task = SimpleNamespace(id=81)
    return _append_desc_stage_conflict_diagnostics(task, parsed, context)


def test_conflict_appended_to_location_diagnostics():
    parsed = _make_parsed()
    assert _run(parsed, _context()) == 1
    shot = parsed["shot_groups"][0]["shots"][0]
    entries = [
        item for item in shot["location_diagnostics"]
        if item["code"] == "desc_stage_conflict"
    ]
    assert len(entries) == 2  # 储物柜（擦边）+ 长凳（擦边）
    assert all(item["severity"] == "warning" for item in entries)
    joined = "；".join(item["message"] for item in entries)
    assert "房间中央横着一张深色木质长凳" in joined
    assert "露出一角" in joined


def test_conflict_dedupe_on_repeat_store():
    """回看路径会二次落库：同 message 幂等去重，不堆叠。"""
    parsed = _make_parsed()
    assert _run(parsed, _context()) == 1
    assert _run(parsed, _context()) == 0
    shot = parsed["shot_groups"][0]["shots"][0]
    assert len(shot["location_diagnostics"]) == 2


def test_conflict_appends_without_clobbering_existing_diagnostics():
    parsed = _make_parsed(with_diagnostics=[
        {"code": "location_world_reused", "severity": "info", "message": "复用世界"},
    ])
    assert _run(parsed, _context()) == 1
    shot = parsed["shot_groups"][0]["shots"][0]
    assert shot["location_diagnostics"][0]["code"] == "location_world_reused"


def test_fail_open_paths_return_zero():
    """无世界/缺画幅/缺描述：fail-open 返回 0，不写诊断。"""
    assert _run(_make_parsed(), _context(location_worlds=[])) == 0
    assert _run(_make_parsed(), _context(three_code_aspect=None)) == 0
    assert _run(_make_parsed(desc=""), _context()) == 0
    # 无机位代码
    parsed = _make_parsed()
    parsed["shot_groups"][0]["shots"][0]["three_scene_code"] = ""
    assert _run(parsed, _context()) == 0


def test_landscape_no_conflict_no_diagnostics():
    parsed = _make_parsed()
    context = _context(three_code_aspect=16.0 / 9.0)
    # 16:9 下长凳入画；洗手台不在描述里 → 无冲突
    parsed["shot_groups"][0]["shots"][0]["opening_frame_description"] = (
        "全景：【【李卫国】】站在门内侧的通道上，房间中央横着一张深色木质长凳。"
    )
    assert _run(parsed, context) == 0
    assert "location_diagnostics" not in parsed["shot_groups"][0]["shots"][0]
