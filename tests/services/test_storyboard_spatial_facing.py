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
from services.storyboard_spatial.three_framing import parse_three_code
from services.storyboard_spatial.three_framing_repair import _camera_basis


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


def test_directive_tail_anchors_grounding_and_camera():
    """缺陷修复：构图指令尾部必须包含「脚踏实地（防悬浮）」与「机位视角锚定」禁则。"""
    camera = parse_three_code(
        "setCamera(0, 1.6, -4, 0, 1.1, 0, 45);"
    )["camera"]
    directive = build_composition_directive(
        camera, {"李卫国": (0, 0)}, tan_h=0.233,
    )
    assert directive
    assert "每个人物都必须脚踏实地" in directive
    assert "不得悬浮、漂浮" in directive
    assert "不得半截陷入地面" in directive
    assert "拍摄视角以本镜机位为准" in directive
    assert "不得切换成场景参考图的视角站位" in directive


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
    """真机分镜4（SB12）整链集成：微仰档 + 王小胖背位 + 截图映射的紫色身份。

    颜色不再从局部链推色号；即使角色由 moveActor 隐式创建，也直接使用截图
    同次保存的实际人偶颜色。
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
        actor_color_names={"王小胖": "紫色"},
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
    # 不传 tan_h：只做视轴附近贴脸判定，不再用固定人宽猜横向余量
    assert screen_side(basis, camera["eye"], (0.6, -3.75)) == SIDE_NEAR_LENS
    assert screen_side(basis, camera["eye"], (0.0, -3.75)) == SIDE_OFFSCREEN_SIDE


def test_screen_side_shot5_center_outside_portrait_is_offscreen():
    """板24分镜5回归：李卫国中心在 9:16 竖屏左界外，无实测元数据时不得误报画面左侧。"""
    camera = {"eye": (1.2, 1.6, 0.5), "target": (0.1, 1.5, -2.0), "fov": 45}
    basis = _camera_basis(camera["eye"], camera["target"])
    tan_h = tan_h_from(45, 9 / 16)

    assert screen_side(basis, camera["eye"], (0.15, -0.45), tan_h=tan_h) == SIDE_OFFSCREEN_SIDE
    assert screen_side(basis, camera["eye"], (0.0, -2.0), tan_h=tan_h) == "画面中央"


def test_directive_uses_shot_visibility_over_center_projection():
    """three_shot_ref_image 同次实测可见性优先：出画角色不进文字位置和颜色身份行。"""
    code = (
        "startScene('保安更衣室');\n"
        "makeActor('李卫国', 0.15, -0.45, {facing: 0, pose: 1});\n"
        "makeActor('王小胖', 0.0, -2.0, {facing: 0, pose: 1});\n"
        "setCamera(1.2, 1.6, 0.5, 0.1, 1.5, -2.0, 45);"
    )
    directive, _, _ = build_directive_for_scene(
        code, [], tan_h=tan_h_from(45, 9 / 16), include_color_identity=True,
        actor_visibility={"李卫国": False, "王小胖": True},
        actor_color_names={"李卫国": "蓝色", "王小胖": "橙色"},
    )

    assert directive
    assert "李卫国位于画面外、镜头拍不到" in directive
    assert "李卫国位于画面左侧" not in directive
    assert "蓝色人偶=李卫国" not in directive
    assert "橙色人偶=王小胖（画面中央）" in directive


def test_directive_visible_actor_at_frame_edge_gets_side_label():
    """实测网格部分入画但中心出画：按横向符号写左/右侧，不误标画面外。"""
    code = (
        "startScene('走廊');\n"
        "makeActor('李卫国', -1.5, 0, {facing: 0});\n"
        "setCamera(0, 1.6, -4, 0, 1.1, 0, 45);"
    )
    directive, _, _ = build_directive_for_scene(
        code, [], tan_h=tan_h_from(45, 9 / 16), include_color_identity=True,
        actor_visibility={"李卫国": True},
        actor_color_names={"李卫国": "蓝色"},
    )

    assert directive
    assert "李卫国位于画面右侧" in directive
    assert "李卫国位于画面外" not in directive
    assert "蓝色人偶=李卫国（画面右侧）" in directive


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


# ============ 正反面矛盾检测器（desc_facing_back_conflicts，2026-11-28） ============
#
# 真机板24 分镜2/3/5/7（调查数据 temp/_invest_facing/）：拆分 LLM 声明
# 「机位在角色正前方」，代码却 facing 0 + 机位在 -Z 侧 = 背位——描述照写
# 「面部特写/眼神/笑容」，成图跟描述画出正脸，与 3D 相反。

from services.storyboard_spatial.three_composition import desc_facing_back_conflicts
from services.storyboard_spatial.three_framing import ring_degrees
from services.storyboard_spatial.three_space_review import (
    SPACE_REVIEW_SYSTEM,
    build_space_digest,
)

# 板24 分镜3 真机代码与描述：facing 0 + 机位在 -Z 侧 = 背位。
_SHOT_935_CODE = (
    "moveActor('李卫国', 0.0, 0.0, {facing: 0, pose: 1});\n"
    "setCamera(0, 1.6, -1.37, 0, 1.6, 0, 45);"
)
_DESC_935 = (
    "【【李卫国】】的面部特写，〖〖金丝细框眼镜〗〗架在鼻梁上，镜片反射着顶灯的白光，"
    "眼神沉静而锐利，嘴角的憨厚笑意收敛。"
)


def _facing_conflicts(code, desc, tan_h=None):
    camera = parse_three_code(code)["camera"]
    _, actors, _ = build_directive_for_scene(code, [], tan_h=tan_h)
    facings = replay_actor_facings([code])
    return desc_facing_back_conflicts(desc, camera, actors, facings, tan_h=tan_h)


def test_board24_shot3_face_desc_back_camera_hits():
    """真机板24 分镜3 夹具：面部特写描述 + 背位机位 → 命中，环位近 180°。"""
    conflicts = _facing_conflicts(_SHOT_935_CODE, _DESC_935)
    assert len(conflicts) == 1
    assert conflicts[0]["name"] == "李卫国"
    assert abs(conflicts[0]["ring_degrees"]) >= 157.5


def test_front_camera_with_face_desc_no_conflict():
    """机位在脸前（facing 0 + 机位 +Z 侧）→ 不命中。"""
    code = (
        "moveActor('李卫国', 0.0, 0.0, {facing: 0, pose: 1});\n"
        "setCamera(0, 1.6, 1.37, 0, 1.6, 0, 45);"
    )
    assert _facing_conflicts(code, _DESC_935) == []


def test_back_camera_without_face_glyphs_no_conflict():
    """描述无脸/表情字素（叙述只要动作）→ 不命中。"""
    desc = "【【李卫国】】站在长凳旁，把外套搭在凳上慢慢整理袖口。"
    assert _facing_conflicts(_SHOT_935_CODE, desc) == []


def test_unmentioned_actor_not_reported():
    """角色未被【【】】点名（正文直呼）→ 不命中（点名过滤，防误报）。"""
    desc = "李卫国的面部特写，眼神沉静而锐利，嘴角的笑意收敛。"
    assert _facing_conflicts(_SHOT_935_CODE, desc) == []


def test_offscreen_actor_not_reported():
    """角色在机位身后（screen_side 相机后方）→ 出画矛盾另有检测器，不在此报。"""
    code = (
        "moveActor('李卫国', 0.0, 0.0, {facing: 0, pose: 1});\n"
        "setCamera(0, 1.6, 1.37, 0, 1.6, 3.5, 45);"
    )
    assert _facing_conflicts(code, _DESC_935) == []


def test_multiple_actors_reports_only_conflicted():
    """同镜两人一背一正 → 只报背位者。"""
    code = (
        "makeActor('李卫国', 0.0, 0.0, {facing: 0, pose: 1});\n"
        "makeActor('王小胖', 1.2, 0.0, {facing: 180, pose: 1});\n"
        "setCamera(0.6, 1.6, -1.37, 0.6, 1.6, 0, 45);"
    )
    desc = "【【李卫国】】和【【王小胖】】相视而笑，眼神交错。"
    conflicts = _facing_conflicts(code, desc)
    assert [c["name"] for c in conflicts] == ["李卫国"]


def test_digest_in_frame_line_carries_facing_label():
    """回看实测行带朝向档位（与构图指令 facing_camera_label 同源）。"""
    parsed = {"shot_groups": [{"shots": [
        {"scene_desc": "面部特写", "three_scene_code": _SHOT_935_CODE},
    ]}]}
    digest = build_space_digest(parsed, aspect=9.0 / 16.0)
    assert "李卫国 画面中央、背位（背对镜头）" in digest


def test_digest_front_camera_label_positive():
    code = (
        "moveActor('李卫国', 0.0, 0.0, {facing: 0, pose: 1});\n"
        "setCamera(0, 1.6, 1.37, 0, 1.6, 0, 45);"
    )
    parsed = {"shot_groups": [{"shots": [
        {"scene_desc": "面部特写", "three_scene_code": code},
    ]}]}
    digest = build_space_digest(parsed)
    assert "正位（面向镜头）" in digest


def test_space_review_system_has_facing_fix_rule():
    """回看系统提示词：机位在背后时的修法规则（要脸动机位、要背影转身）。"""
    assert "水平朝向档位" in SPACE_REVIEW_SYSTEM
    assert "把机位绕到该角色的脸前" in SPACE_REVIEW_SYSTEM
    assert "要脸就动机位，要背影就转身" in SPACE_REVIEW_SYSTEM


def test_ring_degrees_board24_geometry():
    """板24 几何锚：分镜3 背位（-180°）、分镜6 形态正位（0° 附近）——守卫
    沿视线推拉距离不改变环位角，重复拆分不漂移。"""
    back = ring_degrees((0.0, 1.6, -1.37), (0.0, 0.0), 0.0)
    front = ring_degrees((0.0, 1.5, -3.0), (0.0, -4.5), 0.0)
    assert abs(back) > 157.5
    assert abs(front) < 22.5
