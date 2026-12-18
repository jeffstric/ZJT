# -*- coding: utf-8 -*-
"""拆分引擎 3D 守卫链的「段边界不可跨越」测试（发布终检 / 段生成共用挂点）。

真机事故（2026-12-07 world311 第2集）：分镜13（天台）创建的苏雨晴被写进
分镜14（凌云大厦门口）的 three_scene_code——画面提示词只有李卫国，3D 空间却
多出一个人偶。根因：场景级 3D 方案把 startScene 上提到 location 后，落库分镜
代码不再有链清空点，而 _repair_three_scene_framing 仍整链重放三个守卫；体块
碰撞守卫按**本镜 location 的世界**判定「嵌家具」，把上一个场景泄漏进链状态的
角色挪出来并往本镜插入 moveActor。

本文件断言：换 location 即断链（不注入、不改本镜站位/机位），同 location 段内
继承照旧，段内链完整性诊断能暴露跨段增量。
"""
import pytest

from services.script_split_engine import (
    _append_segment_chain_integrity_diagnostics,
    _repair_three_scene_framing,
)
from services.storyboard_spatial.three_code import parse_stage_blocks


@pytest.fixture(autouse=True)
def _register_enterprise_spatial_provider(monkeypatch):
    """3D 商业实现已迁 enterprise 包：本文件经主仓编排层触发商业链路，
    统一注册真实 Provider 并放行许可证 gate（本地无许可证）。"""
    import enterprise.services.license.runtime as license_runtime_module

    monkeypatch.setattr(license_runtime_module, "require_commercial_license", lambda: None)
    monkeypatch.setattr(license_runtime_module, "is_commercial_license_allowed", lambda: True)
    # 商业 Provider 已迁至主仓 shim（2026-12-13），enterprise 侧旧路径失效
    from services.storyboard_spatial.commercial_provider import (
        EnterpriseStoryboardSpatialProvider,
    )
    from services.storyboard_spatial import provider as spatial_provider_module

    monkeypatch.setattr(
        spatial_provider_module, "_provider", EnterpriseStoryboardSpatialProvider()
    )


# 天台世界：地面 h=0.1 属贴地薄块（豁免），不参与碰撞
ROOF_WORLD = "startScene('天台');\nmakeStage('天台地面', 14, 10, 0, 0, {h: 0.1});"
# 凌云大厦门口世界：入口平台 h=0.18 > 贴地豁免线 0.15，参与碰撞；
# 泄漏进来的 (2.0, 3.8) 正好落在平台内（x∈[-3,6]、z∈[1.5,5.5]）
ENTRANCE_WORLD = (
    "startScene('凌云大厦门口');\n"
    "makeStage('入口平台', 9, 4, 1.5, 3.5, {h: 0.18});"
)

ROOF_SHOT_CODE = (
    "makeActor('苏雨晴', 2.0, 3.8, {facing: 0, pose: 1});\n"
    "setCamera(2, 2, -2.8, 2, 1.3, 3.8, 45);"
)
ENTRANCE_SHOT_CODE = (
    "makeActor('李卫国', 1.5, 1.15, {facing: 0, pose: 1});\n"
    "setCamera(-0.58, 1.5, 4.61, 1.5, 1.12, 1.15, 45);"
)
SITTING_SHOT_CODE = (
    "makeActor('李卫国', 1.5, 1.15, {facing: 0, pose: 0.55});\n"
    "setCamera(-0.58, 1.5, 4.61, 1.5, 1.12, 1.15, 45);"
)


def _shot(shot_id, code, location_id, location_name, characters):
    return {
        "shot_id": shot_id,
        "shot_type": "中景",
        "characters_present": characters,
        "db_location_id": location_id,
        "location_name": location_name,
        "three_scene_code": code,
    }


def _parsed(shots):
    return {
        "characters": [
            {"id": "char_001", "name": "李卫国"},
            {"id": "char_003", "name": "苏雨晴"},
        ],
        "shot_groups": [{"group_id": "grp_001", "shots": shots}],
    }


def _publish_context():
    return {
        "segment_id": "发布终检",
        "three_code_aspect": 0.5625,
        "location_blocks": {
            6902: parse_stage_blocks(ROOF_WORLD),
            6898: parse_stage_blocks(ENTRANCE_WORLD),
        },
    }


def test_publish_recheck_does_not_leak_actor_across_locations():
    """换场景即断链：上一场景的角色不得被写进本场景分镜的代码。"""
    roof = _shot("s014", ROOF_SHOT_CODE, 6902, "天台", ["char_003"])
    entrance = _shot("s016", ENTRANCE_SHOT_CODE, 6898, "凌云大厦门口", ["char_001"])
    parsed = _parsed([roof, entrance])

    _repair_three_scene_framing(parsed, _publish_context())

    assert "苏雨晴" not in entrance["three_scene_code"]
    # 本镜站位与机位都不该被跨段泄漏的角色牵动（人-人推开 / 取景重算）
    assert "makeActor('李卫国', 1.5, 1.15" in entrance["three_scene_code"]
    assert "setCamera(-0.58, 1.5, 4.61, 1.5, 1.12, 1.15, 45)" in entrance["three_scene_code"]


def test_same_location_segment_still_inherits_chain():
    """同 location 段内继承照旧：后续镜的守卫仍看得到段首创建的角色。

    第一镜让李卫国坐下（pose 0.55），第二镜只写机位但描述明确「站在平台前」
    ——取景守卫按继承的坐姿补一条带 pose 的 moveActor（insert_move_actor_
    before_camera）。若链状态被段边界误切断，第二镜拿不到李卫国，不会插入。
    """
    first = _shot("s016", SITTING_SHOT_CODE, 6898, "凌云大厦门口", ["char_001"])
    second = _shot(
        "s017",
        "setCamera(-1.2, 1.5, 4.2, 1.5, 1.12, 1.15, 45);",
        6898, "凌云大厦门口", ["char_001"],
    )
    second["opening_frame_description"] = "【【李卫国】】站在入口平台前，抬头望向高处。"
    parsed = _parsed([first, second])

    _repair_three_scene_framing(parsed, _publish_context())

    assert "moveActor('李卫国'" in second["three_scene_code"]


def test_segment_chain_integrity_flags_cross_segment_increment():
    """LLM 自己写错跨段 moveActor/moveProp → 段内链完整性 warning。"""
    roof = _shot("s014", ROOF_SHOT_CODE, 6902, "天台", ["char_003"])
    entrance = _shot(
        "s016",
        "makeActor('李卫国', 1.5, 1.15, {facing: 0, pose: 1});\n"
        "moveActor('苏雨晴', 2, 1.15);\n"
        "moveProp('prop_003', 1, 1);\n"
        "setCamera(-0.58, 1.5, 4.61, 1.5, 1.12, 1.15, 45);",
        6898, "凌云大厦门口", ["char_001"],
    )
    parsed = _parsed([roof, entrance])

    touched = _append_segment_chain_integrity_diagnostics(
        parsed, [{"name": "凌云大厦门口", "world_code": ENTRANCE_WORLD}],
    )

    assert touched == 1
    codes = [d["code"] for d in entrance["location_diagnostics"]]
    assert codes == ["three_code_entity_not_in_segment"] * 2
    messages = " ".join(d["message"] for d in entrance["location_diagnostics"])
    assert "苏雨晴" in messages and "prop_003" in messages


def test_segment_chain_integrity_ignores_in_segment_increment():
    """段内合法增量（同段 makeActor 后 moveActor）不报。"""
    first = _shot("s016", ENTRANCE_SHOT_CODE, 6898, "凌云大厦门口", ["char_001"])
    second = _shot(
        "s017",
        "moveActor('李卫国', 1.6, 1.15);\n"
        "setCamera(-1.2, 1.5, 4.2, 1.5, 1.12, 1.15, 45);",
        6898, "凌云大厦门口", ["char_001"],
    )
    parsed = _parsed([first, second])

    touched = _append_segment_chain_integrity_diagnostics(
        parsed, [{"name": "凌云大厦门口", "world_code": ENTRANCE_WORLD}],
    )

    assert touched == 0
    assert "location_diagnostics" not in second


def test_segment_chain_integrity_counts_world_props_as_created():
    """布景世界里上提的道具（不带 hold 的 makeProp）算已创建，段内 moveProp 不报。"""
    world = (
        "startScene('凌云大厦门口');\n"
        "makeStage('入口平台', 9, 4, 1.5, 3.5, {h: 0.18});\n"
        "makeProp('隔离柱', -1.5, 0.5, {id: 'prop_007'});"
    )
    shot = _shot(
        "s016",
        "moveProp('prop_007', -1.4, 0.5);\n"
        "setCamera(-0.58, 1.5, 4.61, 1.5, 1.12, 1.15, 45);",
        6898, "凌云大厦门口", ["char_001"],
    )
    parsed = _parsed([shot])

    touched = _append_segment_chain_integrity_diagnostics(
        parsed, [{"name": "凌云大厦门口", "world_code": world}],
    )

    assert touched == 0
