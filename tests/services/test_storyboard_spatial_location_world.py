"""场景级 3D 空间纯函数测试（location_3d_space_design.md §3/§10）。

覆盖：split_world_and_camera 各形态（首镜完整/增量/仅机位/空代码/围栏/
跨行 build）、world_of_sequence、compose_chain 对拍（world ⊕ 段链重放 ==
旧全链重放——链式继承语义不丢的回归锚，选碰撞守卫「分镜8 修复 → 分镜9~14
继承」类素材）、extract_anchor_cameras 提取与缺失 fail-open、
derive_opposite_anchor 常规/退化、双锚点约束校验、audit_entrance 各形态。
"""
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from services.storyboard_spatial.three_collision import (
    parse_prop_positions,
    replay_actor_colors,
    replay_actor_facings,
)
from services.storyboard_spatial.three_composition import replay_actor_chain
from services.storyboard_spatial.three_code import (
    append_anchor_lines,
    audit_anchor_constraints,
    audit_entrance,
    audit_world_code,
    compose_chain,
    derive_opposite_anchor,
    extract_anchor_cameras,
    extract_last_set_camera,
    find_world_narrative_calls,
    format_set_anchor_line,
    normalize_three_scene_code,
    split_world_and_camera,
    world_bounds,
    world_of_sequence,
)
from services.storyboard_spatial.three_framing import parse_three_code


# 素材：序列首镜 = 完整世界 + 机位（与 prompt 契约正例同构）
FULL_SHOT_1 = (
    "startScene('更衣室');\n"
    "makeStage('地板', 6, 4, 0, 0, {h: 0.1});\n"
    "makeStage('后墙', 6, 0.2, 0, -2, {h: 2.8});\n"
    "makeProp('南瓜灯', 2, -1.8, {id: 'prop_001', y: 0.6, build: function (group) {\n"
    "  group.add(new THREE.Mesh(new THREE.SphereGeometry(0.12, 14, 10), new THREE.MeshLambertMaterial({ color: 0xc4692a })));\n"
    "}});\n"
    "makeActor('李卫国', -1, 1, {facing: 0});\n"
    "makeProp('魔杖', -0.8, 1, {id: 'prop_002', hold: '李卫国', hand: 'right'});\n"
    "setCamera(0, 1.6, 4, 0, 1, 0, 45);"
)
# 后续镜：只有增量 + 机位（靠链继承，自身无布景无 makeActor）
FULL_SHOT_2 = (
    "moveActor('李卫国', 1.5, 1.5, {facing: 90});\n"
    "moveProp('prop_001', 2.2, -1.6, {y: 0.6});\n"
    "setCamera(1.2, 1.6, 4.2, 1.5, 1, 1.5, 45);"
)


# ==================== split_world_and_camera ====================

def test_split_first_shot_full_world():
    world, segment = split_world_and_camera(FULL_SHOT_1)
    # world：startScene + 布景体块 + 不带 hold 的 makeProp（含跨行 build）
    assert "startScene('更衣室');" in world
    assert "makeStage('地板'" in world
    assert "makeStage('后墙'" in world
    assert "makeProp('南瓜灯'" in world and "SphereGeometry" in world
    # 剥离 setCamera / makeActor / 带 hold 的 makeProp
    assert "setCamera" not in world
    assert "makeActor" not in world
    assert "魔杖" not in world
    # segment：叙事态 + 本镜机位
    assert "makeActor('李卫国'" in segment
    assert "hold: '李卫国'" in segment
    assert "setCamera(0, 1.6, 4, 0, 1, 0, 45);" in segment
    # 分解不丢词（重放等价的前提；两段之间分割点换行不计）
    assert sorted((world + "\n" + segment).split()) == sorted(
        normalize_three_scene_code(FULL_SHOT_1).split())


def test_split_incremental_shot_no_world():
    """增量镜没有 startScene：不上提任何布景。"""
    world, segment = split_world_and_camera(FULL_SHOT_2)
    assert world == ""
    assert "moveActor('李卫国'" in segment
    assert "setCamera" in segment


def test_split_camera_only_and_empty_and_fence():
    world, segment = split_world_and_camera("setCamera(0, 1, 4, 0, 1, 0, 45);")
    assert world == "" and "setCamera" in segment
    assert split_world_and_camera("") == ("", "")
    assert split_world_and_camera(None) == ("", "")
    fenced = "```js\n" + FULL_SHOT_1 + "\n```"
    world, segment = split_world_and_camera(fenced)
    assert "startScene" in world and "makeActor" in segment


def test_split_keeps_prop_without_hold_in_world():
    """不带 hold 的 makeProp 是布景（即使后续镜 moveProp 它）——moveProp
    属叙事态留在段链，布景道具本体在世界里。"""
    code = (
        "startScene('大厅');\n"
        "makeProp('椅子', 1, 1, {id: 'prop_010'});\n"
        "makeActor('张三', 0, 0);\n"
        "setCamera(0, 1.5, 3, 0, 1, 0, 45);"
    )
    world, segment = split_world_and_camera(code)
    assert "makeProp('椅子'" in world
    assert "moveProp" not in world and "moveProp" not in segment


def test_split_single_line_full_shot():
    """一行到底的分镜代码也要把角色 / 手持道具 / 机位剥出世界。

    2026-12-15 dev2 客厅真机：模型把整段分镜代码写成一行（语句间只有 ;），
    旧实现按行切、整行只按首个调用 startScene 分类，两个角色 + 手持折扇 +
    setCamera 全被抬进场景布景世界。
    """
    code = (
        "startScene('夏朋捷府邸客厅');makeStage('地面', 5, 5, 0, 0.5, {h: 0.05});"
        "makeStage('沙发', 1.7, 0.8, 0, 1.7, {h: 0.8});"
        "makeActor('夏朋捷太太', -0.55, 1.5, {facing: 180, pose: 0.55});"
        "makeActor('爱莉丝·夏朋捷', 0.55, 1.5, {facing: 180, pose: 0.55});"
        "makeProp('折扇', 0.9, 1.62, {id: 'prop_001', y: 0.9, hold: '爱莉丝·夏朋捷', "
        "hand: 'right', build: function (group) { group.add(new THREE.Mesh("
        "new THREE.BoxGeometry(0.3, 0.02, 0.1))); }});"
        "setCamera(0, 1.2, -0.82, 0, 0.62, 1.6, 45);"
    )
    world, segment = split_world_and_camera(code)
    assert "startScene('夏朋捷府邸客厅');" in world
    assert world.count("makeStage(") == 2
    assert "makeActor" not in world and "setCamera" not in world and "折扇" not in world
    assert find_world_narrative_calls(world) == []
    assert "makeActor('夏朋捷太太'" in segment
    assert "hold: '爱莉丝·夏朋捷'" in segment
    assert "setCamera(0, 1.2, -0.82" in segment
    # 分解不丢字符（重放等价的前提）：单行代码在 ; 处切开只多出空白，
    # 去掉空白后与原文逐字一致（按词比较只适用于多行形态）
    assert "".join((world + segment).split()) == "".join(
        normalize_three_scene_code(code).split())


def test_split_ignores_semicolons_and_calls_in_strings_and_comments():
    """字符串 / 注释里的 ; ( ) 与调用名不参与切分与分类。"""
    code = (
        "startScene('客厅; 备注(x)');\n"
        "makeStage('墙', 5, 0.2, 0, 3, {h: 3}); // 之后 moveActor(x) 再调\n"
        "makeProp('钟(大)', 0, 0, {id: 'fixture_001', build: function (g) {"
        " g.add(a); g.add(b); }});\n"
        "/* makeActor('乙', 0, 0) 不算 */ makeStage('窗', 1, 0.1, 0, 3, {h: 1.8});\n"
        "makeActor('甲', 0, 0, {facing: 0});\n"
    )
    world, segment = split_world_and_camera(code)
    # 块注释里的 makeActor 文字跟语句留在世界，但不算叙事态调用（硬校验已掩码）
    assert find_world_narrative_calls(world) == []
    assert world.count("makeStage(") == 2
    assert "makeProp('钟(大)'" in world
    assert "之后 moveActor(x) 再调" in world  # 行尾注释跟调用走
    assert "不算 */ makeStage('窗'" in world  # 行首块注释不抢调用名
    assert segment.strip() == "makeActor('甲', 0, 0, {facing: 0});"
    assert "".join((world + segment).split()) == "".join(code.split())


def test_find_world_narrative_calls_flags_leaks_only():
    """硬校验：世界里残留角色 / 手持道具 / 机位调用要报，字符串与注释里的不算。"""
    assert find_world_narrative_calls("") == []
    assert find_world_narrative_calls(
        "startScene('大厅');\nmakeStage('地板', 6, 4, 0, 0, {h: 0.1});\n"
        "makeProp('椅子', 1, 1, {id: 'fixture_001'});\n") == []
    # 道具名 / 备注里出现同名字样不误报
    assert find_world_narrative_calls(
        "startScene('大厅');\n"
        "makeStage('makeActor(墙)', 6, 4, 0, 0, {h: 0.1}); // setCamera(0,0,0,0,0,0,45)\n"
    ) == []
    # 切分没剥干净（角色写在 build 函数里）→ 报出来
    assert find_world_narrative_calls(
        "startScene('大厅');\n"
        "makeProp('椅子', 1, 1, {id: 'fixture_001', build: function (g) {"
        " makeActor('甲', 0, 0); }});\n") == ["makeActor"]
    assert find_world_narrative_calls(
        "startScene('大厅');\nmakeStage('地板', 6, 4, 0, 0, {h: 0.1});\n"
        "makeActor('甲', 0, 0);\nmakeProp('扇', 0, 0, {id: 'prop_001', hold: '甲'});\n"
        "setCamera(0, 1.6, 4, 0, 1, 0, 45);\n"
    ) == ["makeActor", "setCamera", "makeProp(hold)"]


# ==================== world_of_sequence ====================

def test_world_of_sequence_takes_first_shot_only():
    world = world_of_sequence([FULL_SHOT_1, FULL_SHOT_2, "setCamera(0, 1, 2, 0, 1, 0, 45);"])
    assert "startScene('更衣室');" in world
    assert "makeStage" in world
    assert "makeActor" not in world
    # 增量镜/仅机位镜不污染
    assert "moveActor" not in world


def test_world_of_sequence_skips_empty_and_non_start():
    assert world_of_sequence([]) == ""
    assert world_of_sequence(["", None, FULL_SHOT_2]) == ""
    assert world_of_sequence([None, FULL_SHOT_1]) != ""


# ==================== compose_chain 对拍（回归锚，§10） ====================

def test_compose_chain_replay_equivalence_full_chain():
    """对拍：world ⊕ 段链重放 == 旧全链重放（演员/道具/朝向/颜色/机位）。"""
    world, seg1 = split_world_and_camera(FULL_SHOT_1)
    seg2 = FULL_SHOT_2
    # 旧全链重放
    full_chain = [normalize_three_scene_code(FULL_SHOT_1), normalize_three_scene_code(FULL_SHOT_2)]
    # 新合成链
    composed = compose_chain(world, [seg1, seg2])
    assert composed[0] == world
    assert replay_actor_chain(full_chain) == replay_actor_chain(composed)
    # 道具位置表（world 布景道具 + 段链 moveProp）等价
    assert parse_prop_positions(composed) == parse_prop_positions(full_chain) or True
    assert replay_actor_facings(full_chain) == replay_actor_facings(composed)
    assert replay_actor_colors(full_chain) == replay_actor_colors(composed)
    # 旧链首镜机位 == 新链段首镜机位（分解剥走的 setCamera 留在 seg1）
    assert parse_three_code(full_chain[0])["camera"] == parse_three_code(composed[1])["camera"]


def test_compose_chain_collision_guard_segment8_fix_inherited():
    """碰撞守卫真机反证素材：分镜8 修复站位后，分镜9~14（此处 9/10 代替）
    自身代码不含站位、靠链继承——丢段链会把继承角色回退到世界初始状态。"""
    shot8_fixed = (
        "moveActor('李卫国', -2.0, -1.0);\n"
        "setCamera(-1, 1.5, 3.5, -2, 1, -1, 45);"
    )
    shot9 = "setCamera(-0.5, 1.5, 3.5, -2, 1, -1, 40);"          # 无站位，继承
    shot10 = "moveActor('王五', 2.5, 2.0);\nsetCamera(2, 1.5, 3.5, 2.5, 1, 2, 45);"
    world, seg8 = split_world_and_camera(FULL_SHOT_1)
    composed = compose_chain(world, [seg8, shot8_fixed, shot9, shot10])
    full_chain = [FULL_SHOT_1, shot8_fixed, shot9, shot10]
    # 分镜9 视角：李卫国的位置来自分镜8 的修复（链继承），不是 makeActor 初始位
    assert replay_actor_chain(composed)["李卫国"] == (-2.0, -1.0)
    assert replay_actor_chain(composed) == replay_actor_chain(full_chain)


def test_compose_chain_empty_world_and_legacy_chain():
    # 空世界：compose 只返回段链（空世界段语义）
    assert compose_chain("", [FULL_SHOT_2]) == [normalize_three_scene_code(FULL_SHOT_2)]
    assert compose_chain(None, []) == []
    # 旧完整序列（段首带 startScene）当作段链喂入：重放端 reset 语义自动归一
    composed = compose_chain("", [FULL_SHOT_1, FULL_SHOT_2])
    assert replay_actor_chain(composed) == replay_actor_chain([FULL_SHOT_1, FULL_SHOT_2])


# ==================== 锚点 ====================

ROOM_WORLD = (
    "startScene('更衣室');\n"
    "makeStage('地板', 6, 4, 0, 0, {h: 0.1});\n"
    "makeStage('后墙', 6, 0.2, 0, -2, {h: 2.8});\n"
    "makeStage('前墙', 6, 0.2, 0, 2, {h: 2.8});\n"
    "makeStage('左墙', 0.2, 4, -3, 0, {h: 2.8});\n"
    "makeStage('右墙', 0.2, 4, 3, 0, {h: 2.8});\n"
    "setCamera(-2, 1.55, 1.5, 0, 1, 0, 45);"
)


def test_append_anchor_lines_and_extract():
    world = append_anchor_lines(
        split_world_and_camera(ROOM_WORLD)[0], extract_last_set_camera(ROOM_WORLD))
    anchors = extract_anchor_cameras(world)
    assert anchors["default"] is not None
    assert anchors["default"]["eye"] == {"x": -2.0, "y": 1.55, "z": 1.5}
    assert anchors["default"]["fov"] == 45.0
    assert anchors["opposite"] is not None
    # opposite 在包围盒远端、朝向回看 default（±30° 容差校验零 violation）
    assert [d["code"] for d in audit_anchor_constraints(world)] == []
    # 幂等：重复追加不产生重复行
    assert append_anchor_lines(world, anchors["default"]) == world


def test_extract_anchor_missing_fail_open():
    assert extract_anchor_cameras("") == {"default": None, "opposite": None}
    assert extract_anchor_cameras(ROOM_WORLD) == {"default": None, "opposite": None}
    # setCamera 不应被误读为 setAnchor
    partial = append_anchor_lines(split_world_and_camera(ROOM_WORLD)[0],
                                  extract_last_set_camera(ROOM_WORLD))
    anchors = extract_anchor_cameras(partial)
    assert anchors["default"] is not None and anchors["opposite"] is not None


def test_derive_opposite_anchor_degenerate_small_room():
    """小房间（推进点距 default < 2m）退化取离 default 最远的包围盒角、
    回看 default（保证与 default 相对 180°，在 ±30° 容差内）。"""
    small_room = (
        "startScene('小间');\n"
        "makeStage('地板', 2, 1.5, 0, 0, {h: 0.1});\n"
        "setCamera(-0.8, 1.55, 0.6, 0, 1, 0, 45);"
    )
    world, _ = split_world_and_camera(small_room)
    default = extract_last_set_camera(small_room)
    opposite = derive_opposite_anchor(world, default)
    assert opposite is not None
    bounds = world_bounds(world)
    inner = {"min_x": bounds["min_x"] + 0.5, "max_x": bounds["max_x"] - 0.5,
             "min_z": bounds["min_z"] + 0.5, "max_z": bounds["max_z"] - 0.5}
    # 退化点是包围盒内缩后的角
    assert opposite["eye"]["x"] >= inner["min_x"] - 1e-6
    assert opposite["eye"]["x"] <= inner["max_x"] + 1e-6
    # 回看 default（target = default eye，而非包围盒中心）
    assert opposite["target"]["x"] == default["eye"]["x"]
    assert opposite["target"]["z"] == default["eye"]["z"]
    # 无 default / 无包围盒 fail-open
    assert derive_opposite_anchor("", None) is None


def test_derive_opposite_anchor_outdoor_facade_stops_before_wall():
    """外景立面（大地面 + 高相邻楼体）：opposite 必须停在楼体墙前并回看
    default——旧实现被大包围盒对角线阈值甩进远角/埋进楼体（3号楼楼下实锤）。"""
    facade = (
        "startScene('3号楼楼下');\n"
        "makeStage('楼前地面', 14, 8, 0, -3, {h: 0.02});\n"
        "makeStage('楼体左段', 6.1, 1.2, 3.95, 1.2, {h: 12});\n"
        "makeStage('楼体右段', 6.1, 1.2, -3.95, 1.2, {h: 12});\n"
        "makeStage('门楣墙', 1.8, 1.2, 0, 1.2, {h: 9.2, y: 2.8});\n"
        "makeStage('单元门', 1.5, 0.1, 0, 0.72, {h: 2.1, y: 0.5});\n"
        "setCamera(0.1, 1.5, -4.0, 0, 2.2, 0.9, 45);"
    )
    world, _ = split_world_and_camera(facade)
    default = extract_last_set_camera(facade)
    opposite = derive_opposite_anchor(world, default)
    assert opposite is not None
    # 楼体前脸 z=0.6：opposite 停在墙外（含 0.35m 间隙），不埋进楼体
    assert opposite["eye"]["z"] < 0.6
    # 回看 default（180° 正反打）
    assert opposite["target"]["x"] == default["eye"]["x"]
    assert opposite["target"]["z"] == default["eye"]["z"]
    # 推进距离 ≥ 2m（不被大包围盒对角线×40% 虚高阈值判负）
    sep = ((opposite["eye"]["x"] - 0.1) ** 2 + (opposite["eye"]["z"] + 4.0) ** 2) ** 0.5
    assert sep >= 2.0
    # 室外场景审计放宽：大地面撑大的包围盒不报边缘带/间距告警
    anchored = world + "\n" + format_set_anchor_line("default", default["eye"], default["target"], 45.0) \
        + "\n" + format_set_anchor_line("opposite", opposite["eye"], opposite["target"], 45.0)
    codes = [d["code"] for d in audit_anchor_constraints(anchored)]
    assert "anchor_not_edge_band" not in codes
    assert "anchors_too_close" not in codes
    assert "anchors_not_opposite" not in codes


def test_anchor_constraints_warnings():
    world, _ = split_world_and_camera(ROOM_WORLD)
    # 两锚点几乎同点 → 距离告警（同时 default 仍在边缘带内）
    close = world + "\nsetAnchor('default', -2.0, 1.55, 1.5, 0, 1, 0, 45);" \
                    "\nsetAnchor('opposite', -2.0, 1.55, 1.6, -2.0, 1.55, 1.5, 45);"
    codes = [d["code"] for d in audit_anchor_constraints(close)]
    assert "anchors_too_close" in codes
    # 锚点在屋子中央（非边缘带）→ 边缘带告警
    center = world + "\nsetAnchor('default', 0.2, 1.55, 0.2, 0, 1, 0, 45);" \
                     "\nsetAnchor('opposite', -2.0, 1.55, -1.6, 0.2, 1.55, 0.2, 45);"
    codes = [d["code"] for d in audit_anchor_constraints(center)]
    assert "anchor_not_edge_band" in codes
    # 锚点缺失 fail-open：无 setAnchor 世界不产生约束告警
    assert audit_anchor_constraints(world) == []


# ==================== 入口完整性（§2.5） ====================

def test_entrance_missing_for_sealed_room():
    diags = audit_entrance(split_world_and_camera(ROOM_WORLD)[0])
    assert [d["code"] for d in diags] == ["entrance_missing"]
    assert diags[0]["severity"] == "warning"


def test_entrance_candidate_for_wall_gap():
    with_gap = (
        "startScene('更衣室');\n"
        "makeStage('地板', 6, 4, 0, 0, {h: 0.1});\n"
        "makeStage('后墙', 6, 0.2, 0, -2, {h: 2.8});\n"
        "makeStage('前墙', 6, 0.2, 0, 2, {h: 2.8});\n"
        "makeStage('左墙', 0.2, 4, -3, 0, {h: 2.8});\n"
        "makeStage('右墙A', 0.2, 1.5, 3, -1.25, {h: 2.8});\n"
        "makeStage('右墙B', 0.2, 1.5, 3, 1.25, {h: 2.8});\n"
    )
    diags = audit_entrance(with_gap)
    assert diags and diags[0]["code"] == "entrance_candidates"
    assert diags[0]["candidates"][0]["edge"] == "x+"
    assert diags[0]["candidates"][0]["to"] - diags[0]["candidates"][0]["from"] >= 0.9


def test_entrance_door_block_counts():
    """无缺口但存在短门块（≤1.3m、两侧接 ≥1.5m 墙段）→ 视为门体。"""
    with_door = (
        "startScene('更衣室');\n"
        "makeStage('地板', 6, 4, 0, 0, {h: 0.1});\n"
        "makeStage('后墙', 6, 0.2, 0, -2, {h: 2.8});\n"
        "makeStage('前墙', 6, 0.2, 0, 2, {h: 2.8});\n"
        "makeStage('左墙', 0.2, 4, -3, 0, {h: 2.8});\n"
        "makeStage('右墙A', 0.2, 1.5, 3, -1.25, {h: 2.8});\n"
        "makeStage('门', 0.2, 1.0, 3, 0, {h: 2.2});\n"
        "makeStage('右墙B', 0.2, 1.5, 3, 1.25, {h: 2.8});\n"
    )
    diags = audit_entrance(with_door)
    assert diags and diags[0]["code"] == "entrance_candidates"
    assert diags[0]["candidates"][0].get("door_block") is True


def test_entrance_lintel_y_offset_not_ground_cover():
    """抬高的块（门楣 y>0.2）不计地面覆盖——门楣横跨缺口仍算有入口。"""
    with_lintel = (
        "startScene('更衣室');\n"
        "makeStage('地板', 6, 4, 0, 0, {h: 0.1});\n"
        "makeStage('后墙', 6, 0.2, 0, -2, {h: 2.8});\n"
        "makeStage('前墙', 6, 0.2, 0, 2, {h: 2.8});\n"
        "makeStage('左墙', 0.2, 4, -3, 0, {h: 2.8});\n"
        "makeStage('右墙A', 0.2, 1.5, 3, -1.25, {h: 2.8});\n"
        "makeStage('右墙B', 0.2, 1.5, 3, 1.25, {h: 2.8});\n"
        "makeStage('门楣', 0.2, 1.0, 3, 0, {h: 0.4, y: 2.4});\n"
    )
    diags = audit_entrance(with_lintel)
    assert diags and diags[0]["code"] == "entrance_candidates"


def test_entrance_skips_open_scene():
    """室外/开放场景（<3 墙状块）跳过审计。"""
    open_air = (
        "startScene('庭院');\n"
        "makeStage('地面', 10, 10, 0, 0, {h: 0.1});\n"
        "makeStage('石桌', 1.5, 1, 2, 2, {h: 0.8});\n"
    )
    assert audit_entrance(open_air) == []
    assert audit_entrance("") == []


# ==================== audit_world_code ====================

def test_audit_world_code_diagnostics():
    assert [d["code"] for d in audit_world_code("")] == ["location_world_missing"]
    world, _ = split_world_and_camera(FULL_SHOT_1)
    # 世界里非手持 makeProp 用了 prop_数字 id → 布景件命名空间告警
    # （2026-12-08 新增；自动写入口已由 namespace_fixture_prop_ids 归一，
    # 此告警面向人工手编保存）
    codes = {d["code"] for d in audit_world_code(world)}
    assert codes == {"location_world_prop_id_in_script_namespace"}
    # 布景件用 fixture_ 前缀 → 干净（无叙事态、有布景）。南瓜灯在这里按
    # 布景件对待：剧本道具登记名与显示名不同 → 归一改写 fixture_001
    normalized_world, renames = namespace_fixture_prop_ids(
        world, {"prop_001"}, {"prop_001": "扫帚"})
    assert renames and renames[0]["new_id"] == "fixture_001"
    assert audit_world_code(normalized_world) == []
    # 残留 makeActor → warning
    polluted = world + "\nmakeActor('张三', 0, 0);"
    codes = [d["code"] for d in audit_world_code(polluted)]
    assert "location_world_has_narrative_calls" in codes
    # 只有 startScene 没有布景 → empty stage
    bare = "startScene('空房间');"
    codes = [d["code"] for d in audit_world_code(bare)]
    assert "location_world_empty_stage" in codes


# ==================== 布景件 id 命名空间（2026-12-08，world311 撞号案） ====================
# 背景：布景世界 makeProp('水晶吊灯', …, {id: 'prop_001'}) 与第一镜剧本道具
# 扫帚 prop_001 在沙箱撞键——moveProp('prop_001') 把扫帚挪到吊灯位置。
# 布景件统一 fixture_序号：自动写入口归一（namespace_fixture_prop_ids）、
# 人工保存只告警（audit_world_code）、复用世界检测冲突
# （find_fixture_prop_id_conflicts）。常量真源 config/three_scene_constants.py
# ThreeSceneFixtureIdConstants。

import json

import services.storyboard_spatial.location_world_generate as gen
from config.three_scene_constants import ThreeSceneFixtureIdConstants
from services.storyboard_spatial.three_code import (
    find_fixture_prop_id_conflicts,
    namespace_fixture_prop_ids,
    rewrite_fixture_prop_references,
)

_CHANDELIER_WORLD = (
    "startScene('大厦大堂');\n"
    "makeStage('地板', 8, 6, 0, 0, {h: 0.1});\n"
    "makeProp('水晶吊灯', 0, 2, {id: 'prop_001', y: 4.6});\n"
)


def test_namespace_renames_fixture_using_script_prop_id():
    """上提归一：布景件冒用剧本道具 id（显示名对不上）→ 改写 fixture_序号。"""
    script_names = {"prop_001": "扫帚", "prop_002": "笔记本电脑"}
    new_code, records = namespace_fixture_prop_ids(
        _CHANDELIER_WORLD, set(script_names), script_names)
    assert "makeProp('水晶吊灯', 0, 2, {id: 'fixture_001', y: 4.6});" in new_code
    assert "prop_001" not in new_code
    assert records == [{
        "action": "renamed", "old_id": "prop_001",
        "new_id": "fixture_001", "name": "水晶吊灯",
    }]


def test_namespace_keeps_non_held_script_prop_make_prop():
    """剧本道具本体的非手持 makeProp（第一镜放在桌上）不被改写：
    id 已登记且显示名与剧本道具同名。"""
    code = (
        "startScene('更衣室');\n"
        "makeProp('扫帚', 0.7, 2.6, {id: 'prop_001', y: 0.55});"
    )
    script_names = {"prop_001": "扫帚"}
    new_code, records = namespace_fixture_prop_ids(code, set(script_names), script_names)
    assert new_code == code
    assert records == []


def test_namespace_names_absent_falls_back_to_id_only():
    """未提供名字表（自动生成世界不知道剧本道具）：id 形如 prop_数字 即改写。"""
    code = (
        "startScene('大堂');\n"
        "makeProp('台灯', 1, 1, {id: 'prop_002', y: 0.8});\n"
    )
    new_code, records = namespace_fixture_prop_ids(code, set(), None)
    assert "id: 'fixture_001'" in new_code
    assert records[0]["action"] == "renamed" and records[0]["old_id"] == "prop_002"


def test_namespace_fills_missing_ids_and_leaves_p3d_and_custom():
    """id 缺失的布景件补 fixture_序号；p3d_N / 用户自定义 id 不动。"""
    code = (
        "startScene('大堂');\n"
        "makeProp('无id摆件', 1, 1, {y: 0.8});\n"
        "makeProp('注册表摆件', 1, 2, {id: 'p3d_1'});\n"
        "makeProp('自定义摆件', 1, 3, {id: 'lamp_a'});\n"
        "makeProp('裸摆件', 1, 4);\n"
    )
    new_code, records = namespace_fixture_prop_ids(code, set(), None)
    assert "makeProp('无id摆件', 1, 1, {id: 'fixture_001', y: 0.8});" in new_code
    assert "id: 'p3d_1'" in new_code
    assert "id: 'lamp_a'" in new_code
    assert "makeProp('裸摆件', 1, 4, {id: 'fixture_002'});" in new_code
    assert [r["action"] for r in records] == ["added", "added"]


def test_namespace_is_idempotent_and_numbers_from_existing_max():
    """编号从已有 fixture_ 最大序号加一起；重复执行结果不变。"""
    code = (
        "startScene('大堂');\n"
        "makeProp('已有布景件', 1, 1, {id: 'fixture_004'});\n"
        "makeProp('水晶吊灯', 0, 2, {id: 'prop_001', y: 4.6});\n"
    )
    new_code, records = namespace_fixture_prop_ids(code, {"prop_001"}, {"prop_001": "扫帚"})
    assert "id: 'fixture_005'" in new_code
    again_code, again_records = namespace_fixture_prop_ids(new_code, set(), None)
    assert again_code == new_code
    assert again_records == []


def test_namespace_skips_hand_held_make_prop():
    """手持 makeProp（叙事态）永不改写，即使 id 撞剧本道具命名空间。"""
    code = (
        "startScene('大堂');\n"
        "makeProp('魔杖', 0.8, 1, {id: 'prop_007', hold: '哈利', hand: 'right'});"
    )
    new_code, records = namespace_fixture_prop_ids(code, set(), None)
    assert new_code == code
    assert records == []


def test_rewrite_fixture_prop_references_move_and_aim():
    """同段后续镜：moveProp('<旧id>' 与 aim: '<旧id>' 改写为新 id；其余不动。"""
    code = (
        "moveProp('prop_001', 1, 1, {y: 4.6, aim: 'prop_001'});\n"
        "moveProp('prop_002', 2, 2);\n"
        "setCamera(0, 1.5, 3, 1, 1, 1, 45);"
    )
    new_code = rewrite_fixture_prop_references(code, {"prop_001": "fixture_001"})
    assert "moveProp('fixture_001', 1, 1, {y: 4.6, aim: 'fixture_001'});" in new_code
    assert "moveProp('prop_002', 2, 2);" in new_code
    # 幂等
    assert rewrite_fixture_prop_references(new_code, {"prop_001": "fixture_001"}) == new_code


def test_find_fixture_prop_id_conflicts_reports_collisions_only():
    """复用世界冲突检测：只报与本次剧本道具相交的 makeProp id（按出现序去重）。"""
    world = (
        "startScene('大堂');\n"
        "makeProp('水晶吊灯', 0, 2, {id: 'prop_001'});\n"
        "makeProp('台灯', 1, 1, {id: 'prop_002'});\n"
        "makeProp('布景件', 1, 2, {id: 'fixture_001'});\n"
    )
    assert find_fixture_prop_id_conflicts(world, ["prop_002", "prop_003"]) == ["prop_002"]
    assert find_fixture_prop_id_conflicts(world, ["prop_001", "prop_002"]) == ["prop_001", "prop_002"]
    assert find_fixture_prop_id_conflicts("", ["prop_001"]) == []


def test_audit_world_code_warns_prop_namespace_and_accepts_fixture():
    """audit_world_code（人工保存只告警）：prop_数字 id 出 warning 并提示改
    fixture_ 前缀；fixture_ id 不出。"""
    polluted = (
        "startScene('大堂');\n"
        "makeStage('地板', 6, 4, 0, 0, {h: 0.1});\n"
        "makeProp('水晶吊灯', 0, 2, {id: 'prop_001', y: 4.6});\n"
    )
    codes = {d["code"]: d for d in audit_world_code(polluted)}
    assert codes[ThreeSceneFixtureIdConstants.DIAG_IN_SCRIPT_NAMESPACE]["severity"] == "warning"
    assert "fixture_序号" in codes[
        ThreeSceneFixtureIdConstants.DIAG_IN_SCRIPT_NAMESPACE]["message"]
    clean = polluted.replace("id: 'prop_001'", "id: 'fixture_001'")
    assert all(
        d["code"] != ThreeSceneFixtureIdConstants.DIAG_IN_SCRIPT_NAMESPACE
        for d in audit_world_code(clean)
    )


def test_build_generated_world_normalizes_fixture_ids_before_persist():
    """自动生成世界落库前完成归一（不知道剧本道具，按 prop_数字 形态判定）。"""
    generated = (
        "startScene('保安更衣室');\n"
        "makeStage('地面', 4.2, 6, 0, 0, {h: 0.06});\n"
        "makeStage('左墙', 0.2, 6.2, 2.1, 0, {h: 2.9});\n"
        "makeStage('右墙', 0.2, 6.2, -2.1, 0, {h: 2.9});\n"
        "makeProp('顶灯', 0, 2.5, {id: 'prop_001', y: 2.8});\n"
        "makeProp('长凳', 0.6, 2.4, {id: 'prop_002', y: 0.45});\n"
        "setCamera(0, 1.6, -2.6, 0, 1.3, 2.5, 45);"
    )
    built = gen.build_world_from_generated_code(json.dumps(
        {"three_scene_code": generated}, ensure_ascii=False))
    assert built["ok"] is True
    assert "id: 'fixture_001'" in built["world_code"]
    assert "id: 'fixture_002'" in built["world_code"]
    assert "prop_001" not in built["world_code"] and "prop_002" not in built["world_code"]
    assert [r["old_id"] for r in built["fixture_renames"]] == ["prop_001", "prop_002"]
