# -*- coding: utf-8 -*-
"""构图指令「人物与家具关系行」（makeStage 前景遮挡注入）单测。

背景：真机 2026-11-23 分镜2/scene808 嵌凳——makeStage 家具此前零文字锚定
（指令只翻 actors+props），生图模型在「侧视横贯近景前景家具+人物贴后方」
构成下把 0.45m 凳面画到人物髋部、吞掉双腿；A/B 实验尾部加关系行 2/2 翻正。
"""
import sys

sys.path.insert(0, r"G:\code\comfyui_server3")

from services.storyboard_spatial.three_composition import (  # noqa: E402
    build_composition_directive,
    build_directive_for_scene,
    replay_stage_blocks,
)

# 真机 808 同构成：长凳足印 x∈[0.1,0.7] z∈[-0.9,1.7]、李卫国 (-0.3,0.4)、
# 机位 (1.55,-1.1) 望 (0,0.5) —— 视线穿凳足印、凳在人物与镜头之间。
BENCH_WORLD = "addGround(6, 8)\nmakeStage('长凳', 0.6, 2.6, 0.4, 0.4, {h: 0.45})"
SHOT_808 = (
    "moveActor('李卫国', -0.3, 0.4, {facing: 90, pose: 1})\n"
    "setCamera(1.55, 1.6, -1.1, 0, 0.95, 0.5, 45)"
)


def test_bench_front_of_actor_emits_relation():
    """808 主案例：凳在人物与镜头之间 → 出关系行（档词/近距/禁则齐全）。"""
    directive, _, _ = build_directive_for_scene(SHOT_808, [BENCH_WORLD], tan_h=0.233)
    assert directive is not None
    assert "【人物与家具关系】" in directive
    assert "长凳（高约0.45米、约到站立者的膝盖）" in directive
    assert "最近处距机位约0.9米" in directive
    assert "长凳最多遮挡李卫国的膝盖以下" in directive
    assert "躯干不得与长凳相接" in directive


def test_stage_block_behind_actor_not_emitted():
    """块在角色身后（视线先遇角色后遇块）是背景，不出关系行。"""
    code = (
        "moveActor('李卫国', 0, 0)\n"
        "setCamera(0, 1.6, -3, 0, 1.0, 0, 45)"
    )
    world = "makeStage('柜子', 1.0, 1.0, 0, 2, {h: 1.2})"
    directive, _, _ = build_directive_for_scene(code, [world], tan_h=0.233)
    assert directive is not None
    assert "【人物与家具关系】" not in directive


def test_no_stage_blocks_keeps_legacy_output():
    """无 makeStage（纯角色镜）与 blocks 缺省时行为不变（无关系段）。"""
    code = (
        "moveActor('李卫国', -0.3, 0.4)\n"
        "setCamera(1.55, 1.6, -1.1, 0, 0.95, 0.5, 45)"
    )
    directive, _, _ = build_directive_for_scene(code, [], tan_h=0.233)
    assert directive is not None
    assert "【人物与家具关系】" not in directive
    assert "李卫国位于画面中偏右、距机位约 2.4 米" in directive


def test_actor_inside_block_not_emitted():
    """角色站在块内（嵌入）由碰撞守卫管辖，关系行不出（语义不成立）。"""
    code = (
        "moveActor('李卫国', 0.4, 0.4)\n"
        "setCamera(1.55, 1.6, -1.1, 0, 0.95, 0.5, 45)"
    )
    directive, _, _ = build_directive_for_scene(SHOT_808.replace(
        "moveActor('李卫国', -0.3, 0.4, {facing: 90, pose: 1})",
        "moveActor('李卫国', 0.4, 0.4, {facing: 90, pose: 1})",
    ), [BENCH_WORLD], tan_h=0.233)
    assert directive is not None
    assert "【人物与家具关系】" not in directive


def test_height_labels():
    """块高→档词映射：台面 0.85→大腿中部、吧台 1.1→腰部、矮块 0.2→脚踝。"""
    # 低机位让脚踝/小腿的遮挡交点也进入视锥，专注验证本例的文本/数量语义。
    camera = {"eye": (1.55, 0.8, -1.1), "target": (0.0, 0.3, 0.5)}
    actors = {"李卫国": (-0.3, 0.4)}
    for h, label in ((0.85, "大腿中部"), (1.1, "腰部"), (0.2, "脚踝")):
        blocks = [{
            "name": "台面", "min_x": 0.1, "max_x": 0.7,
            "min_z": -0.9, "max_z": 1.7, "h": h, "y": 0.0, "w": 0.6, "d": 2.6,
        }]
        directive = build_composition_directive(
            camera, actors, tan_h=0.233, stage_blocks=blocks,
        )
        assert directive is not None
        assert f"台面（高约{h:.2f}米、约到站立者的{label}）" in directive
        assert f"最多遮挡李卫国的{label}以下" in directive


def test_same_name_block_last_wins():
    """链上同名 makeStage 后者覆盖（LLM 后镜改写家具以最终形态为准）。"""
    seg = "makeStage('长凳', 0.6, 2.6, 0.4, 0.4, {h: 1.1})"
    blocks = replay_stage_blocks([BENCH_WORLD, seg])
    assert len(blocks) == 1
    assert blocks[0]["h"] == 1.1
    directive, _, _ = build_directive_for_scene(SHOT_808, [BENCH_WORLD, seg], tan_h=0.233)
    assert directive is not None
    assert "约到站立者的腰部" in directive


def test_max_blocks_per_scene():
    """多个前景块只报最近 MAX_BLOCKS_PER_SCENE 个（防噪）。"""
    # 低机位让脚踝/小腿的遮挡交点也进入视锥，专注验证本例的文本/数量语义。
    camera = {"eye": (1.55, 0.8, -1.1), "target": (0.0, 0.3, 0.5)}
    actors = {"李卫国": (-0.3, 0.4)}
    blocks = [
        {"name": "近凳", "min_x": 0.5, "max_x": 0.9, "min_z": -0.9, "max_z": 1.0,
         "h": 0.45, "y": 0.0, "w": 0.4, "d": 1.9},
        {"name": "远桌", "min_x": 0.0, "max_x": 0.4, "min_z": -0.9, "max_z": 1.0,
         "h": 0.8, "y": 0.0, "w": 0.4, "d": 1.9},
        {"name": "更远柜", "min_x": -0.5, "max_x": -0.1, "min_z": -0.9, "max_z": 1.0,
         "h": 0.9, "y": 0.0, "w": 0.4, "d": 1.9},
    ]
    directive = build_composition_directive(
        camera, actors, tan_h=0.233, stage_blocks=blocks,
    )
    assert directive is not None
    assert "近凳" in directive
    assert "远桌" in directive
    assert "更远柜" not in directive


def test_two_actors_both_occluded():
    """两角色同被一块遮挡 → 各出一句。"""
    # 低机位让脚踝/小腿的遮挡交点也进入视锥，专注验证本例的文本/数量语义。
    camera = {"eye": (1.55, 0.8, -1.1), "target": (0.0, 0.3, 0.5)}
    actors = {"李卫国": (-0.3, 0.4), "王小胖": (-0.6, 0.4)}
    blocks = [{
        "name": "长凳", "min_x": 0.1, "max_x": 0.7,
        "min_z": -0.9, "max_z": 1.7, "h": 0.45, "y": 0.0, "w": 0.6, "d": 2.6,
    }]
    directive = build_composition_directive(
        camera, actors, tan_h=0.233, stage_blocks=blocks,
    )
    assert directive is not None
    assert "长凳最多遮挡李卫国的膝盖以下" in directive
    assert "长凳最多遮挡王小胖的膝盖以下" in directive


def test_overhead_block_not_emitted_with_y_axis_check():
    """xz 足印相交但体块高于全部角色身体射线 → 不报前景遮挡。"""
    world = (
        "addGround(6, 8)\n"
        "makeStage('悬空柜', 0.6, 2.6, 0.4, 0.4, {h: 0.5, y: 3.0})"
    )
    directive, _, _ = build_directive_for_scene(SHOT_808, [world], tan_h=0.233)
    assert directive is not None
    assert "【人物与家具关系】" not in directive


def test_scene827_low_bench_outside_visible_rays_not_emitted():
    """故事板18分镜2反例：矮凳相交段低于画面，不再强制补出前景长凳。"""
    world = (
        "addGround(6, 9)\n"
        "makeStage('长凳', 0.6, 2.6, 0.6, 1.2, {h: 0.45})"
    )
    code = (
        "moveActor('李卫国', 1.3, 1.5, {facing: 270, pose: 1})\n"
        "setCamera(-0.9, 1.5, 1.0, 1.3, 1.2, 1.5, 45)"
    )
    directive, _, _ = build_directive_for_scene(code, [world], tan_h=0.233)
    assert directive is not None
    assert "李卫国位于画面中央" in directive
    assert "【人物与家具关系】" not in directive


# ---- 门窗开闭状态（2026-12-03 分镜1/3：场景默认图开门，成图照抄） ----

CLOSED_DOOR_WORLD = (
    "makeStage('门框左', 0.1, 0.16, 0.7, 3.2, {h: 2.1});\n"
    "makeStage('门框右', 0.1, 0.16, -0.3, 3.2, {h: 2.1});\n"
    "makeStage('门板', 0.9, 0.06, 0.2, 3.05, {h: 2.05});"
)
OPEN_DOOR_WORLD = (
    "makeStage('门框左', 0.1, 0.16, 0.7, 3.2, {h: 2.1});\n"
    "makeStage('门框右', 0.1, 0.16, -0.3, 3.2, {h: 2.1});\n"
    # 门轴旋转到与门墙垂直：宽轴沿 Z，视为开启，不强制关闭
    "makeStage('门板', 0.06, 0.9, 0.75, 2.8, {h: 2.05});"
)


def test_closed_door_emits_state_fact_even_if_scene_photo_is_open():
    directive, _, _ = build_directive_for_scene(
        SHOT_808, [CLOSED_DOOR_WORLD], tan_h=0.233,
        scene_text="程婉坐在桌前，朝门口看了一眼",
    )
    assert directive is not None
    assert "【门窗状态】" in directive
    assert "门板处于关闭状态" in directive
    assert "场景参考照片只用于材质与色调" in directive


def test_open_door_geometry_does_not_emit_closed_fact():
    directive, _, _ = build_directive_for_scene(
        SHOT_808, [OPEN_DOOR_WORLD], tan_h=0.233, scene_text="她站在门口",
    )
    assert directive is not None
    assert "【门窗状态】" not in directive


def test_explicit_open_door_text_overrides_closed_geometry():
    directive, _, _ = build_directive_for_scene(
        SHOT_808, [CLOSED_DOOR_WORLD], tan_h=0.233,
        scene_text="她推开门走到走廊里",
    )
    assert directive is not None
    assert "【门窗状态】" not in directive


def test_walled_scene_emits_no_extra_structure_fact():
    world = (
        "makeStage('左墙', 0.2, 4.2, 1.6, 4.3, {h: 2.8});\n"
        "makeStage('右墙', 0.2, 4.2, -1.6, 4.3, {h: 2.8});\n"
        "makeStage('门墙', 3.2, 0.2, 0, 6.4, {h: 2.8});"
    )
    directive, _, _ = build_directive_for_scene(SHOT_808, [world], tan_h=0.233)
    assert directive is not None
    assert "【空间结构】" in directive
    assert "不得新增 3D 中不存在的拐角" in directive


def test_furniture_only_scene_has_no_structure_fact():
    directive, _, _ = build_directive_for_scene(SHOT_808, [BENCH_WORLD], tan_h=0.233)
    assert directive is not None
    assert "【空间结构】" not in directive
