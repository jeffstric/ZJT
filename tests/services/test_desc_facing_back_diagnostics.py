# -*- coding: utf-8 -*-
"""引擎「正反面矛盾」落库诊断（desc_facing_back_conflict）测试。

拆分 LLM 声明「机位在角色正前方」却把机位写进角色背后（facing 与 setCamera
环位不自洽；2026-11-28 板24 分镜2/3/5/7，全库统计声明「正前方」落地背位约
五成）——描述照写脸/表情，成图跟描述画出正脸，与 3D 相反。回看是 LLM 补丁
可能不修；_store_parsed_segment 开头与发布整链终检后的纯几何复核保证残留
矛盾以 location_diagnostics 警告落到分镜上。本文件只测纯函数
_append_desc_facing_back_diagnostics，不跑引擎任务循环。
"""
from types import SimpleNamespace

import pytest

from services.script_split_engine import _append_desc_facing_back_diagnostics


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

# 板24 分镜3 真机代码：facing 0 + 机位在 -Z 侧 = 背位（camera_anchor 声明
# 「从李卫国正前方极近距离拍摄面部特写」）。
SHOT_935_CODE = (
    "makeActor('李卫国', 0.0, 0.0, {facing: 0, pose: 1});\n"
    "setCamera(0, 1.6, -1.37, 0, 1.6, 0, 45);"
)
DESC_935 = (
    "【【李卫国】】的面部特写，〖〖金丝细框眼镜〗〗架在鼻梁上，镜片反射着顶灯的白光，"
    "眼神沉静而锐利。"
)


def _make_parsed(desc=DESC_935, code=SHOT_935_CODE, with_diagnostics=None):
    shot = {
        "shot_number": 3,
        "shot_id": "s3",
        "location_id": "loc_001",
        "three_scene_code": code,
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
    context = {"three_code_aspect": 9.0 / 16.0}
    context.update(overrides)
    return context


def _run(parsed, context):
    task = SimpleNamespace(id=84)
    return _append_desc_facing_back_diagnostics(task, parsed, context)


def test_back_camera_with_face_desc_appends_diagnostic():
    parsed = _make_parsed()
    assert _run(parsed, _context()) == 1
    shot = parsed["shot_groups"][0]["shots"][0]
    entries = [
        item for item in shot["location_diagnostics"]
        if item["code"] == "desc_facing_back_conflict"
    ]
    assert len(entries) == 1
    assert entries[0]["severity"] == "warning"
    message = entries[0]["message"]
    assert "李卫国" in message
    assert "背后约180°" in message
    assert "与 3D 空间相反" in message


def test_front_camera_no_diagnostic():
    """机位在脸前（facing 0 + 机位 +Z 侧，板24 分镜4/6 形态）不报。"""
    code = (
        "makeActor('李卫国', 0.0, 0.0, {facing: 0, pose: 1});\n"
        "setCamera(0, 1.6, 1.37, 0, 1.6, 0, 45);"
    )
    parsed = _make_parsed(code=code)
    assert _run(parsed, _context()) == 0
    assert "location_diagnostics" not in parsed["shot_groups"][0]["shots"][0]


def test_dedupe_on_repeat_store():
    """回看路径会二次落库：同 message 幂等去重，不堆叠。"""
    parsed = _make_parsed()
    assert _run(parsed, _context()) == 1
    assert _run(parsed, _context()) == 0
    shot = parsed["shot_groups"][0]["shots"][0]
    assert len(shot["location_diagnostics"]) == 1


def test_appends_without_clobbering_existing_diagnostics():
    parsed = _make_parsed(with_diagnostics=[
        {"code": "location_world_reused", "severity": "info", "message": "复用世界"},
    ])
    assert _run(parsed, _context()) == 1
    shot = parsed["shot_groups"][0]["shots"][0]
    assert shot["location_diagnostics"][0]["code"] == "location_world_reused"


def test_fail_open_paths_return_zero():
    """缺画幅/缺描述/无机位代码：fail-open 返回 0，不写诊断。"""
    assert _run(_make_parsed(), _context(three_code_aspect=None)) == 0
    assert _run(_make_parsed(desc=""), _context()) == 0
    parsed = _make_parsed()
    parsed["shot_groups"][0]["shots"][0]["three_scene_code"] = ""
    assert _run(parsed, _context()) == 0


def test_segment_seed_chain_replays_prior_segment_actors():
    """跨段继承：段首镜只写 setCamera 时，角色来自 previous_three_scene_code 播种。"""
    seed = (
        "makeActor('李卫国', 0.0, 0.0, {facing: 0, pose: 1});\n"
        "setCamera(0, 1.6, 1.37, 0, 1.6, 0, 45);"
    )
    parsed = _make_parsed()
    parsed["shot_groups"][0]["shots"][0]["three_scene_code"] = (
        "setCamera(0, 1.6, -1.37, 0, 1.6, 0, 45);"
    )
    assert _run(parsed, _context(previous_three_scene_code=seed)) == 1
    # 不播种时链上无角色 → 无从判定，不报
    assert _run(_make_parsed(code="setCamera(0, 1.6, -1.37, 0, 1.6, 0, 45);"), _context()) == 0


def test_backshot_desc_without_face_glyphs_no_diagnostic():
    """叙述确要背影（分镜8「望着他的背影」类）无脸词 → 不报。"""
    desc = "更衣室门口，【【李卫国】】拎着半旧帆布包迈步走出门，身影被逆光勾勒。"
    parsed = _make_parsed(desc=desc)
    assert _run(parsed, _context()) == 0
