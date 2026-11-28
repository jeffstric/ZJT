"""构图指令的「水平镜头角度」朝向档位（2026-11-18，真机分镜10）。

真机案例：分镜10 的 3D 里李卫国背对镜头（facing=-90，机位在其东北侧），
构图指令却只有位置与距离、描述不写镜头相对朝向，「背对镜头」只由机位
截图的像素承载，被正面角色参考图的人脸偏置压过 → 成图画正脸。
修复：构图指令对每个画面内角色追加确定性测量的五档机位
（正位/前侧 3/4 位/侧位/后侧 3/4 位/背位，档界 ±22.5°，摄影惯例），
3/4 位与侧位附露脸侧（左/右）。
"""
import math

from services.storyboard_spatial.three_collision import (
    parse_actor_facings,
    replay_actor_facings,
)
from services.storyboard_spatial.three_composition import (
    SIDE_NEAR_LENS,
    SIDE_OFFSCREEN_SIDE,
    build_composition_directive,
    build_directive_for_scene,
    facing_camera_label,
    mentioned_frame_conflicts,
    screen_side,
    tan_h_from,
)
from services.storyboard_spatial.three_framing import _camera_basis, parse_three_code


def _eye_at(bearing_deg: float, dist: float = 5.0) -> tuple:
    """机位放在演员四周：bearing 从 +Z（演员 facing=0 的正前方）起算。"""
    rad = math.radians(bearing_deg)
    return (math.sin(rad) * dist, 1.6, math.cos(rad) * dist)


def test_facing_label_five_buckets():
    """正位/前侧 3/4 位/侧位/后侧 3/4 位/背位五档（演员 facing=0 面向 +Z）。"""
    assert facing_camera_label(0, (0, 0), _eye_at(0)) == "正位（面向镜头）"
    assert facing_camera_label(0, (0, 0), _eye_at(45)) == "前侧 3/4 位（露左脸）"
    assert facing_camera_label(0, (0, 0), _eye_at(90)) == "侧位（露左脸）"
    assert facing_camera_label(0, (0, 0), _eye_at(135)) == "后侧 3/4 位（露左脸）"
    assert facing_camera_label(0, (0, 0), _eye_at(180)) == "背位（背对镜头）"


def test_facing_label_right_side_and_boundaries():
    """负 bearing（镜头在另一侧）露右脸；档界 ±22.5° 归相邻档。"""
    assert facing_camera_label(0, (0, 0), _eye_at(-45)) == "前侧 3/4 位（露右脸）"
    assert facing_camera_label(0, (0, 0), _eye_at(-90)) == "侧位（露右脸）"
    assert facing_camera_label(0, (0, 0), _eye_at(22.4)) == "正位（面向镜头）"
    assert facing_camera_label(0, (0, 0), _eye_at(22.6)) == "前侧 3/4 位（露左脸）"
    assert facing_camera_label(0, (0, 0), _eye_at(157.4)) == "后侧 3/4 位（露左脸）"
    assert facing_camera_label(0, (0, 0), _eye_at(157.6)) == "背位（背对镜头）"


def test_facing_label_none_when_coincident_or_invalid():
    assert facing_camera_label(0, (1, 2), (1, 1.6, 2)) is None
    assert facing_camera_label("abc", (0, 0), _eye_at(0)) is None


def test_facing_label_respects_actor_facing():
    """档位角是「角色前向 vs 角色→机位」夹角：角色转身后档位跟着变。"""
    # 角色 facing=90（前向 +X），机位在 -Z 方向 → 夹角 90°
    assert facing_camera_label(90, (0, 0), _eye_at(180)) == "侧位（露左脸）"
    # 角色 facing=180（前向 -Z），机位也在 -Z → 面向镜头
    assert facing_camera_label(180, (0, 0), _eye_at(180)) == "正位（面向镜头）"
    # 角色 facing=-90（前向 -X），机位在 +X → 背对镜头
    assert facing_camera_label(-90, (0, 0), _eye_at(90)) == "背位（背对镜头）"


def test_replay_actor_facings_chain_semantics():
    codes = [
        "startScene('更衣室');\nmakeActor('甲', 0, 0);"
        "\nmakeActor('乙', 1, 0, {facing: 60});",
        "moveActor('甲', 0.5, 0, {facing: -90});\nmoveActor('乙', 1.5, 0);",
    ]
    facings = replay_actor_facings(codes)
    assert facings == {"甲": -90.0, "乙": 60.0}  # makeActor 默认 0、move 不带沿用
    cleared = replay_actor_facings([codes[0], "startScene('大堂');", codes[1]])
    assert cleared == {"甲": -90.0}  # startScene 清空后 moveActor 隐式重建不登记
    assert parse_actor_facings(codes[0]) == {"乙": 60.0}  # 只收录显式 facing


def test_directive_labels_back_view_shot10_real_geometry():
    """真机分镜10：facing=-90、机位在东北侧（夹角 137.6°）→ 后侧 3/4 位。"""
    code = (
        "startScene('更衣室');\n"
        "makeActor('李卫国', 1.7, 0.3, {facing: -90, pose: 1});\n"
        "setCamera(4.0, 1.5, 2.4, 1.4, 1.1, 0.3, 45);"
    )
    directive, _, _ = build_directive_for_scene(code, [], tan_h=0.233)
    assert directive
    assert "李卫国位于画面中央、距机位约 3.1 米、后侧 3/4 位（露左脸）" in directive
    assert "正位/前侧 3/4 位/侧位/后侧 3/4 位/背位是人物相对镜头的水平朝向" in directive


def test_directive_facings_follow_chain_updates():
    """链内 moveActor 改朝向后，本镜指令标注新档位。"""
    chain = ["startScene('更衣室');\nmakeActor('李卫国', 0, 0, {facing: 0});"]
    scene = (
        "moveActor('李卫国', 0, 0, {facing: 90});\n"
        "setCamera(0, 1.6, -4, 0, 1.1, 0, 45);"
    )
    directive, _, _ = build_directive_for_scene(scene, chain, tan_h=0.233)
    assert directive
    # 机位在 -Z，角色 facing=90（+X）→ 夹角 90°，镜头在其左侧 → 侧位露左脸
    assert "李卫国位于画面中央、距机位约 4.0 米、侧位（露左脸）" in directive


def test_directive_without_facings_keeps_old_shape():
    """不传 actor_facings（校对器/复验等旧调用点）→ 不带朝向标注，向后兼容。"""
    camera = parse_three_code(
        "setCamera(0, 1.6, -4, 0, 1.1, 0, 45);"
    )["camera"]
    directive = build_composition_directive(
        camera, {"李卫国": (0, 0)}, tan_h=0.233,
    )
    assert directive
    assert "背位" not in directive and "正位" not in directive
    assert "李卫国位于画面中央、距机位约 4.0 米" in directive


def test_vertical_label_pitch_buckets():
    """垂直描述 = 机位绝对高度（米）+ 俯仰档（eye→target 仰俯角）。"""
    from services.storyboard_spatial.three_composition import _vertical_label

    # 真机分镜4：eye 1.2m、target 1.55m、水平约 2.64m → 7.6° 微仰
    assert _vertical_label((2.3, 1.2, 3.3), (1.2, 1.55, 0.9)) == "机位高 1.2 米、微仰"
    # 同高 = 平视，无俯仰档
    assert _vertical_label((0, 1.6, -4), (0, 1.6, 0)) == "机位高 1.6 米"
    # 微俯 / 俯拍 / 仰拍
    assert _vertical_label((0, 1.6, -4), (0, 1.2, 0)) == "机位高 1.6 米、微俯"
    assert _vertical_label((0, 2.6, -4), (0, 0.8, 0)) == "机位高 2.6 米、俯拍"
    assert _vertical_label((0, 0.6, -4), (0, 2.4, 0)) == "机位高 0.6 米、仰拍"


def test_directive_shot4_real_chain_vertical_facing_and_color():
    """真机分镜4（SB12）整链集成：微仰档 + 王小胖背位 + 身份行含紫色人偶。

    回归 2026-11-18 分镜4：低机位被旧分档报成「视线高度」（成图丢微仰）、
    王小胖 moveActor 隐式创建导致后端颜色链漏色号（身份行缺紫色人偶）。
    """
    chain = [
        "startScene('大厦大堂');\n"
        "makeActor('李卫国', -1.2, 0.5, {facing: 120});\n"
        "makeActor('赵志高', 2.2, -1.2, {facing: -63});\n"
        "makeActor('上班族们', 3.2, 3.0, {facing: 180});",
        "setCamera(-0.76, 1.48, -1.14, -1.2, 1.55, 0.5, 40);",
        "moveActor('李卫国', -1.2, 0.5, {facing: 160, pose: 1});\n"
        "moveActor('赵志高', 0.9, 0.4, {facing: 42, pose: 1});\n"
        "moveActor('王小胖', 1.9, 1.5, {facing: 223, pose: 1});\n"
        "setCamera(-1.9, 1.55, 2.6, 1.0, 1.15, 0.9, 45);",
    ]
    scene = (
        "moveActor('赵志高', 0.9, 0.4, {facing: 30, pose: 1});\n"
        "moveActor('王小胖', 1.75, 1.45, {facing: 210, pose: 1});\n"
        "moveActor('李卫国', -1.2, 0.5, {facing: 160, pose: 1});\n"
        "setCamera(2.3, 1.2, 3.3, 1.2, 1.55, 0.9, 45);"
    )
    directive, _, _ = build_directive_for_scene(
        scene, chain, tan_h=0.233, include_color_identity=True,
    )
    assert directive
    assert "机位距焦点约 2.7 米、机位高 1.2 米、微仰" in directive
    assert "王小胖位于画面中偏右、距机位约 1.9 米、背位（背对镜头）" in directive
    assert "紫色人偶=王小胖（画面中偏右）" in directive


def test_screen_side_near_lens_axis_vs_off_axis():
    """贴机位带分档（2026-11-28 板23 分镜3）：视轴附近的贴脸实体挡在镜头
    正前方、占满画面，不再误标「画面外」；横向离开视锥的贴脸实体（从镜头
    旁经过）仍按画面外处理。"""
    camera = {"eye": (0.6, 1.6, -3.8), "target": (0.6, 1.3, 4), "fov": 45}
    basis = _camera_basis(camera["eye"], camera["target"])
    tan_h = tan_h_from(45, 9 / 16)
    # 视轴上贴脸（正前方 0.05m）：贴脸遮挡画面
    assert screen_side(basis, camera["eye"], (0.6, -3.75), tan_h=tan_h) == SIDE_NEAR_LENS
    # 镜头旁 0.6m、前方 0.05m：近侧边缘已出视锥，仍是画面外
    assert screen_side(basis, camera["eye"], (0.0, -3.75), tan_h=tan_h) == SIDE_OFFSCREEN_SIDE
    # 不传 tan_h：退化口径（横向不超过人偶半宽算贴脸）
    assert screen_side(basis, camera["eye"], (0.6, -3.75)) == SIDE_NEAR_LENS
    assert screen_side(basis, camera["eye"], (0.0, -3.75)) == SIDE_OFFSCREEN_SIDE


def test_directive_near_lens_phrase_not_marked_offscreen():
    """贴脸档位进入构图指令后不得被当「画面外」解析（校对器预筛 /
    mentioned_frame_conflicts 口径）：视轴贴脸的角色在描述里提及不算矛盾。"""
    camera = {"eye": (0.6, 1.6, -3.8), "target": (0.6, 1.3, 4), "fov": 45}
    directive = build_composition_directive(
        camera,
        {"李卫国": (1.25, 1.2), "王小胖": (0.6, -3.6)},
        {},
        tan_h=tan_h_from(45, 9 / 16),
    )
    assert "王小胖位于" + SIDE_NEAR_LENS in directive
    assert "王小胖位于画面外" not in directive and "王小胖位于相机后方" not in directive
    desc = "【【王小胖】】贴在镜头前，【【李卫国】】站在长凳旁。"
    assert mentioned_frame_conflicts(desc, directive) == []
