"""分镜 three.js 场景代码「站位碰撞守卫」测试。

覆盖：人-人碰撞推开（本镜调用改写 / 链存量插入 moveActor / 首镜双人
对半推）、连锁碰撞迭代、手持道具不误伤、道具嵌身提示与链内去重、
startScene 重置、fail-open、与景别取景守卫的执行顺序（先修站位后修机位）。
坏例数据取自 storyboard 4 真实素材（潘西·帕金森 与 德拉科莉亚·马尔福
站位 0.10m 穿模持续多镜；魔杖@哈利·波特 0.16m 为合法手持语义）。
"""
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from services.storyboard_spatial.three_collision import (
    COLLISION_ACTOR_MIN_DIST,
    COLLISION_ACTOR_TARGET_DIST,
    compute_collision_pairs,
    insert_move_actor_before_camera,
    parse_actor_positions,
    parse_prop_positions,
    plan_push_apart,
    repair_collision_step,
    rewrite_actor_call,
)
from services.storyboard_spatial.three_framing import (
    parse_three_code,
)
from services.storyboard_spatial.three_framing_repair import (
    repair_code_sequence,
)


def _actors(code):
    return parse_actor_positions(code)


def _final_dist(code, a, b):
    """修复后代码链重放的两角色最终距离（复用 parse 的 dict 覆盖语义）。"""
    positions = _actors(code)
    ax, az = positions[a]
    bx, bz = positions[b]
    return ((ax - bx) ** 2 + (az - bz) ** 2) ** 0.5


# ---- 解析 ----

def test_parse_actor_and_prop_positions():
    code = (
        "startScene('礼堂');\n"
        "makeActor('哈利·波特', 0.5, 0.6, {facing: 90});\n"
        "makeProp('魔杖', 0.85, 0.6);\n"
        "moveActor('哈利·波特', 1.2, 0.3, {facing: 0});\n"
        "moveProp('魔杖', 1.5, 0.3, {y: 0.4});\n"
    )
    assert _actors(code) == {"哈利·波特": (1.2, 0.3)}
    assert parse_prop_positions(code) == {"魔杖": (1.5, 0.3)}


def test_parse_ignores_color_numbers_and_garbage():
    # options.color 的十六进制数字不允许污染 x/z；括号不配对的调用 fail-open 忽略
    code = "makeActor('A', 1.0, 2.0, {color: 0xff0000});\nmakeProp('B', 3, 4, nonsense("
    assert _actors(code) == {"A": (1.0, 2.0)}
    assert parse_prop_positions(code) == {}
    # 括号配对但参数含非数值 token：仍解析前两个数值参数
    code2 = "makeProp('C', 3, 4, {note: bad});"
    assert parse_prop_positions(code2) == {"C": (3.0, 4.0)}


# ---- 改写 ----

def test_rewrite_actor_call_updates_last_call_and_keeps_facing():
    code = (
        "makeActor('潘西·帕金森', -1.0, 1.0, {facing: 45});\n"
        "moveActor('潘西·帕金森', -0.9, 1.05, {facing: 200});\n"
        "setCamera(0, 1.4, 3.0, 0, 1.0, 0.5, 50);"
    )
    new_code = rewrite_actor_call(code, "潘西·帕金森", -1.55, 0.85)
    # 最后一次调用被改写（重放终态语义），facing 保留；首个 makeActor 原样
    assert "moveActor('潘西·帕金森', -1.55, 0.85, {facing: 200})" in new_code
    assert "makeActor('潘西·帕金森', -1.0, 1.0" in new_code
    assert _actors(new_code) == {"潘西·帕金森": (-1.55, 0.85)}


def test_rewrite_actor_call_name_normalized_match():
    # 链名与本镜调用名差一个分隔符时按归一化名匹配（真实数据存在两种写法）
    code = "moveActor('哈利波特尔', 0.9, 0.9);\nsetCamera(0, 1.4, 3.0, 0, 1.0, 0.5, 50);"
    new_code = rewrite_actor_call(code, "哈利·波特", 1.6, 0.9)
    assert "moveActor('哈利波特尔', 1.6, 0.9)" in new_code


def test_rewrite_actor_call_with_facing_updates_facing_and_keeps_pose():
    code = "moveActor('程婉', 1.42, 1.02, {facing: 0, pose: 0.62});\nsetCamera(0, 1.4, 3, 0, 1, 0.5, 50);"
    new_code = rewrite_actor_call(code, "程婉", 0.18, 0.86, facing=37)
    assert "moveActor('程婉', 0.18, 0.86, {facing: 37, pose: 0.62})" in new_code
    # 没有 options 时补一个只含 facing 的对象
    bare = "moveActor('程婉', 1.42, 1.02);\nsetCamera(0, 1.4, 3, 0, 1, 0.5, 50);"
    assert "moveActor('程婉', 0.18, 0.86, {facing: 0})" in rewrite_actor_call(
        bare, "程婉", 0.18, 0.86, facing=0)


def test_insert_move_actor_before_camera_keeps_indent():
    code = "makeActor('A', 0, 0);\n    setCamera(0, 1.4, 3.0, 0, 1.0, 0.5, 50);"
    new_code = insert_move_actor_before_camera(code, "B", 1.2, 0.8)
    assert "    moveActor('B', 1.2, 0.8);\n    setCamera(" in new_code


# ---- 推开策略 ----

def test_plan_push_apart_moves_only_touched_actor():
    positions = {"A": (0.0, 0.0), "B": (0.1, 0.0)}
    fixes = plan_push_apart(positions, touched={"B"})
    assert set(fixes) == {"B"}
    d = ((fixes["B"][0]) ** 2 + (fixes["B"][1]) ** 2) ** 0.5
    assert d >= COLLISION_ACTOR_TARGET_DIST


def test_plan_push_apart_splits_evenly_when_neither_touched():
    positions = {"A": (0.0, 0.0), "B": (0.1, 0.0)}
    fixes = plan_push_apart(positions, touched=set())
    assert set(fixes) == {"A", "B"}
    d = ((fixes["A"][0] - fixes["B"][0]) ** 2 + (fixes["A"][1] - fixes["B"][1]) ** 2) ** 0.5
    assert d >= COLLISION_ACTOR_TARGET_DIST


def test_plan_push_apart_chain_collision_with_third_actor():
    # 推开 B 不得把 B 压进旁边的 C（连锁迭代；A~C=1.5m 时 B 有合法落位区间）
    positions = {"A": (0.0, 0.0), "B": (0.1, 0.0), "C": (1.5, 0.0)}
    fixes = plan_push_apart(positions, touched={"B"})
    merged = {**positions, **fixes}
    assert not compute_collision_pairs(merged)


def test_plan_push_apart_unsolvable_gap_keeps_partial_progress():
    # A~C 仅 1.2m（< 0.65*2），B 无论怎么推都放不下：迭代耗尽后保留已推结果
    positions = {"A": (0.0, 0.0), "B": (0.1, 0.0), "C": (1.2, 0.0)}
    fixes = plan_push_apart(positions, touched={"B"})
    assert fixes  # 最严重的 A~B 至少被推开
    assert fixes["B"][0] > positions["B"][0]


def test_compute_collision_pairs_sorted_by_severity():
    positions = {"A": (0.0, 0.0), "B": (0.1, 0.0), "C": (0.6, 0.0)}
    pairs = compute_collision_pairs(positions)
    assert pairs[0][:2] == ("A", "B")           # 0.10m 最先修
    assert len(pairs) == 3                       # B~C(0.5m)、A~C(0.6m) 均为碰撞
    assert not compute_collision_pairs({"A": (0.0, 0.0), "B": (0.8, 0.0)})


# ---- 单镜修复入口 ----

def test_repair_step_rewrites_call_for_real_overlap_case():
    # 真实坏例：本镜 moveActor 把潘西写到德拉科身上（0.10m）
    code = (
        "moveActor('潘西·帕金森', -0.9, 1.05, {facing: 200});\n"
        "setCamera(0, 1.4, 3.5, -0.5, 1.0, 0.6, 50);"
    )
    actor_state = {"德拉科莉亚·马尔福": (-1.0, 1.0), "潘西·帕金森": (-0.9, 1.05)}
    prop_state = {}
    new_code, diagnostics, fixes = repair_collision_step(
        code, actor_state, prop_state, "112", set(),
    )
    assert fixes and actor_state["潘西·帕金森"] == fixes["潘西·帕金森"]
    # 修复后链状态里两人距离达标（德拉科位置来自上一镜，不在本镜代码里）
    import math
    pa = actor_state["潘西·帕金森"]
    pb = actor_state["德拉科莉亚·马尔福"]
    d = math.dist(pa, pb)
    assert d >= COLLISION_ACTOR_TARGET_DIST - 1e-6
    assert any(d_item["code"] == "collision_actors_repaired" for d_item in diagnostics)
    assert "0.11m" in diagnostics[0]["message"]


def test_repair_step_inserts_move_actor_for_seed_collision():
    # 链存量碰撞：本镜代码不涉及两人（seed 上游带入），应插入增量 moveActor
    code = "setCamera(0, 1.4, 3.5, -0.5, 1.0, 0.6, 50);"
    actor_state = {"A": (0.0, 0.0), "B": (0.1, 0.0)}
    new_code, diagnostics, fixes = repair_collision_step(code, actor_state, {}, "1", set())
    assert fixes
    assert "moveActor('A'," in new_code and "moveActor('B'," in new_code
    assert new_code.index("moveActor('A',") < new_code.index("setCamera(")
    d = _final_dist(new_code, "A", "B")
    assert d >= COLLISION_ACTOR_TARGET_DIST - 1e-6
    assert any(d_item["code"] == "collision_actors_repaired" for d_item in diagnostics)


def test_repair_step_handheld_prop_not_reported():
    # 魔杖 0.16m = 合法手持，不修复也不提示
    code = "makeProp('魔杖', 0.16, 0.0);"
    actor_state = {"哈利·波特": (0.0, 0.0)}
    _, diagnostics, _ = repair_collision_step(code, actor_state, {}, "1", set())
    assert not any(d_item["code"] == "collision_prop_embedded" for d_item in diagnostics)


def test_repair_step_prop_relocated_when_coincident():
    """道具与角色完全重合（<0.15m，手持语义摆错位）→ 自动偏移道具到身前
    消除取景歧义；偏移后 prop_state 更新，链内自然去重（下镜不再报）。"""
    actor_state = {"哈利·波特": (0.0, 0.0)}
    warn_keys = set()
    code = "moveProp('折皱纸条', 0.0, 0.0);"
    _, diag, _ = repair_collision_step(code, dict(actor_state), {}, "8", warn_keys)
    assert any(d["code"] == "collision_prop_relocated" for d in diag)
    # 道具位置被移到角色身前 0.35m+0.12（不再重合）
    _, diag2, _ = repair_collision_step("setCamera(0, 1.3, 3.5, 0, 1, 3, 45);", dict(actor_state), {}, "9", warn_keys)
    assert not any(
        d["code"] in ("collision_prop_relocated", "collision_prop_embedded")
        for d in diag2
    )


def test_repair_step_handheld_prop_not_relocated():
    """手持带（0.3m）：既不偏移也不提示（合法手持语义）。"""
    actor_state = {"哈利·波特": (0.0, 0.0)}
    code = "moveProp('魔杖', 0.3, 0.0);"
    _, diagnostics, fixes = repair_collision_step(code, dict(actor_state), {}, "1", set())
    assert not fixes
    assert not diagnostics


def test_repair_step_noop_for_healthy_layout():
    code = "setCamera(0, 1.4, 3.5, 0, 1.0, 0.6, 50);"
    actor_state = {"A": (0.0, 0.0), "B": (1.9, 0.0)}
    prop_state = {"魔杖": (0.45, 0.0)}
    new_code, diagnostics, fixes = repair_collision_step(
        code, actor_state, prop_state, "1", set(),
    )
    assert not fixes
    assert not diagnostics
    assert new_code == code


def test_repair_step_fail_open_on_garbage():
    code = "完全不是代码的文本 (("
    actor_state = {"A": (0.0, 0.0), "B": (0.1, 0.0)}
    new_code, diagnostics, _ = repair_collision_step(code, actor_state, {}, "1", set())
    # 无 setCamera 可插入、无调用点可改写 → 代码原样，只出不修改的提示或空
    assert new_code == code


# ---- 与取景守卫的串接 ----

def test_repair_code_sequence_collision_before_framing():
    # 站位修复后两角色拉开，取景机位不应再按重叠前的旧位置过度拉远
    first = (
        "startScene('走廊');\n"
        "makeActor('A', 0, 0, {facing: 90});\n"
        "makeActor('B', 0.1, 0, {facing: -90});\n"
        "setCamera(0, 1.4, 2.2, 0.05, 1.1, 0, 50);"
    )
    second = "setCamera(0, 1.4, 2.2, 0.05, 1.1, 0, 50);"
    results = repair_code_sequence(
        [
            {"code": first, "shot_type": "中景", "shot_ref": "1"},
            {"code": second, "shot_type": "中景", "shot_ref": "2"},
        ],
        aspect=9 / 16,
    )
    assert any(d["code"] == "collision_actors_repaired" for d in results[0]["diagnostics"])
    # 首镜站位被修，后续镜链状态继承修复结果（不再重复报碰撞）。
    # 机位不再按景别重算，第二镜的 setCamera 保持原样。
    assert not any(d["code"] == "collision_actors_repaired" for d in results[1]["diagnostics"])
    assert results[0]["changed"] is True
    assert results[1]["changed"] is False


def test_repair_code_sequence_seed_props_and_reset():
    seed = (
        "startScene('礼堂');\n"
        "makeActor('A', 0, 0);\n"
        "makeProp('南瓜灯', 0.0, 0.0);\n"
        "setCamera(0, 1.4, 3.0, 0, 1.0, 0, 50);"
    )
    item = (
        "startScene('新场景');\n"
        "makeActor('A', 0, 0);\n"
        "setCamera(0, 1.4, 3.0, 0, 1.0, 0, 50);"
    )
    results = repair_code_sequence(
        [{"code": item, "shot_type": "中景", "shot_ref": "1"}],
        seed_codes=[seed],
    )
    # startScene 重置道具状态：上一序列的南瓜灯不应跨序列报提示
    assert not any(d["code"] == "collision_prop_embedded" for d in results[0]["diagnostics"])


def test_parse_camera_untouched_by_collision_rewrite():
    # 碰撞改写不得影响 setCamera 参数（取景守卫读到的机位与原代码一致）
    code = (
        "moveActor('A', 0.05, 0.0, {facing: 90});\n"
        "setCamera(1.4, 1.1, 2.8, 0.05, 1.1, 0, 50);"
    )
    actor_state = {"A": (0.05, 0.0), "B": (0.0, 0.0)}
    new_code, _, fixes = repair_collision_step(code, actor_state, {}, "1", set())
    assert fixes
    assert parse_three_code(new_code)["camera"] == parse_three_code(code)["camera"]


# ---- 体块（makeStage）碰撞：站立角色不穿家具（2026-11-21） ----
# 坏例数据取自故事板16真机案例（scene 800 分镜1 李卫国站立进长凳，
# 站位中心 (0.4, -0.5) 落在长凳盒 x∈[-0.1,0.7]、z∈[-0.9,1.7] 内）；
# 分镜2/3 同一条长凳坐姿（pose 0.55）是合法语义，为活体回归夹具。
from services.storyboard_spatial.three_code import parse_stage_blocks
from services.storyboard_spatial.three_collision import (
    ACTOR_HALF_WIDTH,
    DIAG_ACTOR_IN_STAGE,
    DIAG_UNRESOLVED,
    find_stage_block_collisions,
    plan_stage_block_escapes,
)

# 本案布景：地板(4.2×6 全屋 h0.06) + 长凳 + 顶灯 + 门楣（y 区间豁免夹具）
_WORLD_BENCH = (
    "startScene('保安更衣室');\n"
    "makeStage('地板', 4.2, 6, 0, 0, {h: 0.06});\n"
    "makeStage('长凳', 0.6, 2.6, 0.4, 0.4, {h: 0.45});\n"
    "makeStage('顶灯', 0.5, 0.5, 0, 0, {y: 2.78, h: 0.2});\n"
    "makeStage('门楣', 1.0, 0.3, 2.0, -2.9, {y: 2.5, h: 0.3});\n"
)
_BENCH_BLOCKS = parse_stage_blocks(_WORLD_BENCH)
_BENCH = next(b for b in _BENCH_BLOCKS if b["name"] == "长凳")


def _in_box(x, z, block):
    """站位中心点是否落在体块 XZ 盒内（与守卫判定同口径：严格不等）。"""
    return (block["min_x"] < x < block["max_x"]
            and block["min_z"] < z < block["max_z"])


def test_stage_parse_blocks_keeps_name_and_reads_options_by_key():
    """C-1 体块解析：名字保留（_args_after_name 会剥掉）、h/y 按 options key
    读（换序 {y, h} 与 color 0x... 十六进制不污染）。"""
    blocks = parse_stage_blocks(
        "makeStage('窗', 1.2, 0.15, 0, -3, {y: 1.75, h: 0.9, color: 0x9aa0a5});"
    )
    assert blocks[0]["name"] == "窗"
    assert blocks[0]["h"] == 0.9
    assert blocks[0]["y"] == 1.75
    # 位置参数旧契约（无 options）兼容
    legacy = parse_stage_blocks("makeStage('台', 1.0, 1.0, 0, 0, 0.4, 0.2);")
    assert legacy[0]["h"] == 0.4 and legacy[0]["y"] == 0.2


def test_stage_actor_in_bench_repaired_real_case():
    """本案回归夹具：站立（pose:1）李卫国在 (0.4, -0.5) 嵌长凳 → 推出到
    全部可碰撞体块盒外 + 半宽余量，facing/pose 保留，诊断码出现。"""
    code = (
        "moveActor('李卫国', 0.4, -0.5, {facing: 0, pose: 1});\n"
        "setCamera(2.0, 1.5, 3.0, 0.4, 1.0, 0.0, 45);"
    )
    state = {"李卫国": (0.4, -0.5)}
    new_code, diagnostics, fixes = repair_collision_step(
        code, state, {}, "800", set(),
        stage_blocks=_BENCH_BLOCKS, pose_state={"李卫国": 1.0},
    )
    assert fixes and state["李卫国"] == fixes["李卫国"]
    nx, nz = state["李卫国"]
    assert not _in_box(nx, nz, _BENCH)
    # 推出目标 = 体外缘 + 人偶半宽余量（逃离方向 -z）
    assert nz <= _BENCH["min_z"] - ACTOR_HALF_WIDTH + 1e-6
    assert "{facing: 0, pose: 1}" in new_code          # facing/pose 保留
    assert f"{nx:g}, {nz:g}" in new_code               # 调用参数写回
    in_stage = [d for d in diagnostics if d["code"] == DIAG_ACTOR_IN_STAGE]
    assert in_stage and "李卫国" in in_stage[0]["message"]
    assert "长凳" in in_stage[0]["message"]
    assert "(0.4, -0.5)" in in_stage[0]["message"] and f"{nz:g}" in in_stage[0]["message"]
    # setCamera 不受影响
    assert parse_three_code(new_code)["camera"] == parse_three_code(code)["camera"]


def test_stage_sitting_pose_exempt_same_spot():
    """坐姿豁免（硬边界）：同一条长凳、同一坐标 pose 0.55 → 零改写零诊断
    （真机分镜2/3 坐长凳换衣服是合法语义）。"""
    code = "moveActor('李卫国', 0.4, -0.5, {facing: 0, pose: 0.55});"
    state = {"李卫国": (0.4, -0.5)}
    new_code, diagnostics, fixes = repair_collision_step(
        code, state, {}, "801", set(),
        stage_blocks=_BENCH_BLOCKS, pose_state={"李卫国": 0.55},
    )
    assert not fixes
    assert not diagnostics
    assert new_code == code


def test_stage_high_y_blocks_exempt():
    """y 区间豁免：站位嵌顶灯/门楣 XZ 盒（块底高于人偶头顶 1.75）→ 不触发。"""
    lamp = next(b for b in _BENCH_BLOCKS if b["name"] == "顶灯")
    lintel = next(b for b in _BENCH_BLOCKS if b["name"] == "门楣")
    # 顶灯 (±0.25) 盒心 (0, 0)
    _, diagnostics, fixes = repair_collision_step(
        "makeActor('李卫国', 0.0, 0.0, {pose: 1});",
        {"李卫国": (0.0, 0.0)}, {}, "1", set(),
        stage_blocks=[lamp, lintel], pose_state={},
    )
    assert not fixes and not diagnostics
    # 门楣盒心 (2.0, -2.9) 同理
    _, diagnostics2, fixes2 = repair_collision_step(
        "makeActor('李卫国', 2.0, -2.9, {pose: 1});",
        {"李卫国": (2.0, -2.9)}, {}, "2", set(),
        stage_blocks=[lamp, lintel], pose_state={},
    )
    assert not fixes2 and not diagnostics2


def test_stage_ground_block_exempt():
    """地面豁免：站立在全屋地面块（4.2×6 h0.06）中心 → 承载面不判碰撞。"""
    ground = next(b for b in _BENCH_BLOCKS if b["name"] == "地板")
    _, diagnostics, fixes = repair_collision_step(
        "makeActor('李卫国', 0.0, 0.0, {pose: 1});",
        {"李卫国": (0.0, 0.0)}, {}, "1", set(),
        stage_blocks=[ground], pose_state={},
    )
    assert not fixes and not diagnostics


def test_stage_chain_escape_between_cabinets():
    """连锁推出：柜阵夹具（本案更衣柜 -1.75 列语义）里主方向与四边全受阻
    → fail-open 保留主方向，重查后二次推出，终态在全部体块盒外。"""
    cabinets = parse_stage_blocks(
        "makeStage('柜A', 0.8, 2.0, -1.75, 0.0, {h: 2.0});\n"
        "makeStage('柜B', 0.8, 2.0, -1.75, 2.0, {h: 2.0});\n"
        "makeStage('柜C', 0.8, 2.0, -1.75, -2.0, {h: 2.0});\n"
        "makeStage('柜D', 1.8, 2.0, -3.05, 0.0, {h: 2.0});\n"
        "makeStage('柜E', 1.8, 2.0, -0.45, 0.0, {h: 2.0});\n"
    )
    # 站在柜A中心：逃离方向退化默认 +x（_DEGENERATE_DIR），主目标落进柜E，
    # 四边分别落进 柜D/柜E/柜C/柜B → 全受阻 → fail-open 主方向 → 重查二次推出
    fixes, escaped = plan_stage_block_escapes({"李卫国": (-1.75, 0.0)}, {}, cabinets)
    assert fixes and set(escaped) == {"李卫国"}
    nx, nz = fixes["李卫国"]
    assert not any(_in_box(nx, nz, b) for b in cabinets)
    # 走完整 repair 链路：诊断出现且终态在全部体块盒外
    code = "makeActor('李卫国', -1.75, 0.0, {pose: 1});"
    state = {"李卫国": (-1.75, 0.0)}
    _, diagnostics, _ = repair_collision_step(
        code, state, {}, "1", set(), stage_blocks=cabinets, pose_state={},
    )
    assert any(d["code"] == DIAG_ACTOR_IN_STAGE for d in diagnostics)
    in_stage_msgs = "；".join(
        d["message"] for d in diagnostics if d["code"] == DIAG_ACTOR_IN_STAGE
    )
    assert "柜A" in in_stage_msgs
    nx2, nz2 = state["李卫国"]
    assert not any(_in_box(nx2, nz2, b) for b in cabinets)


def test_stage_writeback_forms_call_and_insert():
    """写回形态：本镜 moveActor 改写该调用；上游带入（seed）角色在最后
    setCamera 前追加增量 moveActor 行。"""
    # 本镜有调用 → 原地改写（不新增调用行）
    code = (
        "moveActor('李卫国', 0.4, -0.5, {pose: 1});\n"
        "setCamera(2.0, 1.5, 3.0, 0.4, 1.0, 0.0, 45);"
    )
    new_code, diagnostics, _ = repair_collision_step(
        code, {"李卫国": (0.4, -0.5)}, {}, "800", set(),
        stage_blocks=_BENCH_BLOCKS, pose_state={"李卫国": 1.0},
    )
    assert new_code.count("moveActor('李卫国'") == 1
    assert new_code.index("moveActor('李卫国',") < new_code.index("setCamera(")
    assert any(d["code"] == DIAG_ACTOR_IN_STAGE for d in diagnostics)
    # 上游带入（seed 播种、本镜无调用）→ setCamera 前插入增量行
    results = repair_code_sequence(
        [{"code": "setCamera(2.0, 1.5, 3.0, 0.4, 1.0, 0.0, 45);",
          "shot_ref": "802", "stage_blocks": _BENCH_BLOCKS}],
        seed_codes=["makeActor('李卫国', 0.4, -0.5, {pose: 1});"],
    )
    assert results[0]["changed"] is True
    fixed_code = results[0]["code"]
    assert "moveActor('李卫国'," in fixed_code
    assert fixed_code.index("moveActor('李卫国',") < fixed_code.index("setCamera(")
    assert any(d["code"] == DIAG_ACTOR_IN_STAGE for d in results[0]["diagnostics"])


def test_stage_default_no_blocks_is_fail_open():
    """零回归门：stage_blocks 缺省（空）时不触发体块守卫——本案站立夹具
    代码原样、零诊断（无体块输入 fail-open，行为与既有版本一致）。"""
    code = "moveActor('李卫国', 0.4, -0.5, {facing: 0, pose: 1});"
    state = {"李卫国": (0.4, -0.5)}
    new_code, diagnostics, fixes = repair_collision_step(code, state, {}, "800", set())
    assert not fixes and not diagnostics
    assert new_code == code


def test_stage_diagnose_only_keeps_code_and_state():
    """预览口径（stage_diagnose_only=True）：只出 collision_actor_in_stage
    诊断，不改代码、不推进链状态（守卫写回挂点唯一）。"""
    code = "moveActor('李卫国', 0.4, -0.5, {pose: 1});"
    state = {"李卫国": (0.4, -0.5)}
    new_code, diagnostics, fixes = repair_collision_step(
        code, state, {}, "800", set(),
        stage_blocks=_BENCH_BLOCKS, pose_state={"李卫国": 1.0},
        stage_diagnose_only=True,
    )
    assert new_code == code
    assert not fixes and state["李卫国"] == (0.4, -0.5)
    assert any(d["code"] == DIAG_ACTOR_IN_STAGE for d in diagnostics)
    assert not any(d["code"] == DIAG_UNRESOLVED for d in diagnostics)


def test_stage_sequence_chain_inherits_and_pose_inherits():
    """序列链语义：首镜修复写回链状态，后续镜继承（不再重复报）；
    moveActor 不带 pose 沿用链姿态（坐姿豁免跨镜生效）。"""
    first = (
        "makeActor('李卫国', 0.4, -0.5, {facing: 0, pose: 1});\n"
        "setCamera(2.0, 1.5, 3.0, 0.4, 1.0, 0.0, 45);"
    )
    second = "setCamera(2.0, 1.5, 3.2, 0.4, 1.0, 0.0, 45);"   # 无调用，链继承
    results = repair_code_sequence(
        [
            {"code": first, "shot_ref": "1", "stage_blocks": _BENCH_BLOCKS},
            {"code": second, "shot_ref": "2", "stage_blocks": _BENCH_BLOCKS},
        ],
    )
    assert any(d["code"] == DIAG_ACTOR_IN_STAGE for d in results[0]["diagnostics"])
    assert results[0]["changed"] is True
    assert not any(d["code"] == DIAG_ACTOR_IN_STAGE for d in results[1]["diagnostics"])
    # 坐姿链继承：第三镜 moveActor 不带 pose，此前 pose 0.55 → 豁免
    sit_first = "makeActor('李卫国', 0.4, -0.5, {facing: 0, pose: 0.55});"
    third = (
        "moveActor('李卫国', 0.4, -0.5);\n"                    # 不带 pose → 沿用 0.55
        "setCamera(2.0, 1.5, 3.4, 0.4, 1.0, 0.0, 45);"
    )
    results_sit = repair_code_sequence(
        [
            {"code": sit_first, "shot_ref": "1", "stage_blocks": _BENCH_BLOCKS},
            {"code": third, "shot_ref": "2", "stage_blocks": _BENCH_BLOCKS},
        ],
    )
    assert not any(
        d["code"] in (DIAG_ACTOR_IN_STAGE, DIAG_UNRESOLVED)
        for d in results_sit[1]["diagnostics"]
    )


# ---- 判定升级（2026-12-01）：躯干嵌入线 + 坐具高度豁免（真机故事板3 分镜16） ----
# 坏例：程婉 pose 0.8（半蹲半站伸手触门把）站位 (0.3, 2.9)，门板盒
# x∈[-0.25,0.65]、z∈[3.02,3.08]——中心在盒外 0.12m，旧「中心点盒内」判据
# 与「pose<1 全豁免」双重放行，GLB 人偶躯干（半宽 ~0.2）与前伸手（z+0.33~0.39）
# 整段穿进门板（截图实锤：前臂横穿门模型）。
_WORLD_305_DOOR = (
    "startScene('305室内');\n"
    "makeStage('门板', 0.9, 0.06, 0.2, 3.05, {h: 2.05, color: 0x4a3322});\n"
    "makeStage('门框左', 0.1, 0.16, 0.7, 3.2, {h: 2.1});\n"
)
_DOOR_BLOCKS = parse_stage_blocks(_WORLD_305_DOOR)
_DOOR_PANEL = next(b for b in _DOOR_BLOCKS if b["name"] == "门板")


def _dist_outside_box(x, z, block):
    """站位中心到体块盒的（外）距离（0=在盒内/盒面上）。"""
    dx = max(block["min_x"] - x, 0.0, x - block["max_x"])
    dz = max(block["min_z"] - z, 0.0, z - block["max_z"])
    return (dx ** 2 + dz ** 2) ** 0.5


def test_stage_torso_penetration_outside_center_real_case():
    """真机分镜16 回归：pose 0.8 中心在门板盒外 0.12m → 躯干嵌入触发，
    沿「盒面最近点→站位」方向推到体块表面外 + 半宽余量，facing/pose 保留。"""
    code = "moveActor('程婉', 0.3, 2.9, {facing: -25, pose: 0.8});"
    state = {"程婉": (0.3, 2.9)}
    new_code, diagnostics, fixes = repair_collision_step(
        code, state, {}, "s171", set(),
        stage_blocks=_DOOR_BLOCKS, pose_state={"程婉": 0.8},
    )
    assert fixes and state["程婉"] == fixes["程婉"]
    nx, nz = state["程婉"]
    # 推出后中心距门板盒 ≥ 半宽余量（身体整体在门表面之外）
    assert _dist_outside_box(nx, nz, _DOOR_PANEL) >= ACTOR_HALF_WIDTH - 1e-6
    assert "{facing: -25, pose: 0.8}" in new_code   # facing/pose 保留
    in_stage = [d for d in diagnostics if d["code"] == DIAG_ACTOR_IN_STAGE]
    assert in_stage and "程婉" in in_stage[0]["message"] and "门板" in in_stage[0]["message"]


def test_stage_torso_brush_not_triggered():
    """手指轻触不触发：站立中心距盒面 0.30m（≥ 躯干半径 0.20）→ 零改写零诊断
    （贴靠合法，只有手臂可能擦到表面）。"""
    code = "moveActor('程婉', 0.3, 2.72, {facing: -25, pose: 1});"
    state = {"程婉": (0.3, 2.72)}
    new_code, diagnostics, fixes = repair_collision_step(
        code, state, {}, "s171", set(),
        stage_blocks=_DOOR_BLOCKS, pose_state={"程婉": 1.0},
    )
    assert not fixes and not diagnostics
    assert new_code == code


def test_stage_torso_boundary_exactly_at_radius():
    """触发线边界：中心距盒面恰 0.20m（= STAGE_TORSO_RADIUS）→ 不触发
    （判定为严格小于；手指尖级接触合法）。"""
    code = "moveActor('程婉', 0.3, 2.82, {facing: -25, pose: 1});"
    state = {"程婉": (0.3, 2.82)}
    new_code, diagnostics, fixes = repair_collision_step(
        code, state, {}, "s171", set(),
        stage_blocks=_DOOR_BLOCKS, pose_state={"程婉": 1.0},
    )
    assert not fixes and not diagnostics
    assert new_code == code


def test_stage_seated_pose_tall_block_no_longer_exempt():
    """坐姿豁免收窄：pose 0.55（坐）嵌门板高块（块顶 2.05 > 0.8）→ 仍判
    碰撞并推出（旧全豁免会放行穿门/穿墙）。"""
    code = "moveActor('程婉', 0.3, 3.0, {facing: 180, pose: 0.55});"
    state = {"程婉": (0.3, 3.0)}
    new_code, diagnostics, fixes = repair_collision_step(
        code, state, {}, "s171", set(),
        stage_blocks=_DOOR_BLOCKS, pose_state={"程婉": 0.55},
    )
    assert fixes
    nx, nz = state["程婉"]
    assert _dist_outside_box(nx, nz, _DOOR_PANEL) >= ACTOR_HALF_WIDTH - 1e-6
    assert any(d["code"] == DIAG_ACTOR_IN_STAGE for d in diagnostics)


def test_stage_seat_height_boundary():
    """坐具高度豁免边界：块顶 0.8m（桌面）pose<1 豁免；块顶 0.9m（高柜）
    pose<1 不豁免。两者中心都在盒内（坐具语义姿态）。"""
    table = parse_stage_blocks("makeStage('桌面', 1.0, 0.6, 0, 0, {h: 0.8});")[0]
    cabinet = parse_stage_blocks("makeStage('高柜', 1.0, 0.6, 0, 0, {h: 0.9});")[0]
    code = "moveActor('李卫国', 0.0, 0.0, {pose: 0.55});"
    _, diagnostics_t, fixes_t = repair_collision_step(
        code, {"李卫国": (0.0, 0.0)}, {}, "1", set(),
        stage_blocks=[table], pose_state={"李卫国": 0.55},
    )
    assert not fixes_t and not diagnostics_t          # 坐具豁免
    _, diagnostics_c, fixes_c = repair_collision_step(
        code, {"李卫国": (0.0, 0.0)}, {}, "2", set(),
        stage_blocks=[cabinet], pose_state={"李卫国": 0.55},
    )
    assert fixes_c                                    # 高块不豁免
    assert any(d["code"] == DIAG_ACTOR_IN_STAGE for d in diagnostics_c)


def test_stage_unresolved_when_no_escape_possible():
    """无解保底：迭代耗尽仍有站立角色嵌体块 → collision_unresolved 提示
    （保留已推结果，交人工处理，与既有语义同构）。

    5×5 柱阵（1×1×2 实心柱密排）：中心柱内的人偶每次 fail-open 推送都在
    阵内弹跳（四边候选全落进邻柱、主方向来回振荡），COLLISION_MAX_ITERS
    耗尽仍嵌在阵内 → 出 unresolved。"""
    grid_blocks = []
    for ix in range(-2, 3):
        for iz in range(-2, 3):
            grid_blocks.extend(parse_stage_blocks(
                f"makeStage('柱{ix}_{iz}', 1, 1, {ix}, {iz}, {{h: 2.0}});"
            ))
    assert len(grid_blocks) == 25
    # 柜阵可解对照：单柜 + 四邻（主方向与四边受阻 → fail-open 主方向，
    # 重查一轮后从邻柱自由边逃出，终态在全部体块盒外）
    cell = parse_stage_blocks(
        "makeStage('柜A', 0.8, 0.8, -1.75, 0.0, {h: 2.0});\n"
        "makeStage('墙B', 0.4, 0.4, -1.75, 0.75, {h: 2.0});\n"
        "makeStage('墙C', 0.4, 0.4, -1.75, -0.75, {h: 2.0});\n"
        "makeStage('墙D', 0.4, 0.4, -2.5, 0.0, {h: 2.0});\n"
        "makeStage('墙E', 0.4, 0.4, -1.0, 0.0, {h: 2.0});\n"
    )
    fixes, escaped = plan_stage_block_escapes({"李卫国": (-1.75, 0.0)}, {}, cell)
    assert fixes and "柜A" in escaped["李卫国"]
    nx, nz = fixes["李卫国"]
    assert not any(_in_box(nx, nz, b) for b in cell)
    # 5×5 柱阵：迭代耗尽 → repair 链路出 collision_unresolved
    state = {"李卫国": (0.0, 0.0)}
    _, diagnostics, _ = repair_collision_step(
        "makeActor('李卫国', 0.0, 0.0, {pose: 1});",
        state, {}, "1", set(), stage_blocks=grid_blocks, pose_state={},
    )
    assert any(d["code"] == DIAG_UNRESOLVED for d in diagnostics)
    stuck_msgs = [d["message"] for d in diagnostics if d["code"] == DIAG_UNRESOLVED]
    assert any("仍嵌在体块" in m for m in stuck_msgs)



# ---- 持握前伸（2026-12-01 第三层）：手掌穿体块（真机故事板6 分镜12） ----
# 坏例：陆鸣 facing -90（朝 -X 正对门）站位 (-0.32, 1.8) 持握 prop（右手），
# 307墨绿门盒 x∈[-0.71,-0.65]、z∈[1.4,2.3]——中心距盒面 0.33m（> 躯干半径
# 0.20，躯干层不触发），但持握扬起右手掌（GLB 实测局部 (-0.196, +0.370)）
# 世界坐标 (-0.69, 1.60) 落入盒内，前臂整段穿门（截图实锤）。
# （2026-12-04：夹具坐标随 Manny 实测 landmarks 重测同步，见
# web/tests/spatial_mannequin_landmarks.test.js）
from services.storyboard_spatial.three_collision import (
    apply_prop_hold_events,
    find_hold_reach_collisions,
)

_WORLD_307_DOOR = (
    "startScene('307门口');\n"
    "makeStage('307墨绿门', 0.06, 0.9, -0.68, 1.85, {h: 2.0});\n"
    "makeStage('桌面', 1.0, 0.6, 1.5, 1.5, {h: 0.75});\n"
    "makeStage('长凳', 0.6, 2.4, 2.5, 0.4, {h: 0.45});\n"
)
_DOOR307_BLOCKS = parse_stage_blocks(_WORLD_307_DOOR)
_DOOR307 = next(b for b in _DOOR307_BLOCKS if b["name"] == "307墨绿门")
_HOLD_CODE_185 = (
    "moveActor('陆鸣', -0.32, 1.8, {facing: -90, pose: 1});\n"
    "moveProp('prop_006', 0, 1.92, {y: 1.0, hold: '陆鸣', hand: 'right'});\n"
    "setCamera(-0.35, 1.6, -0.8, -0.3, 1.2, 1.8, 45);"
)


def test_hold_reach_penetration_real_case():
    """真机分镜12 回归：持握前伸手掌穿门 → 推出到手掌出盒，facing/pose/hold 保留。"""
    state = {"陆鸣": (-0.32, 1.8)}
    new_code, diagnostics, fixes = repair_collision_step(
        _HOLD_CODE_185, state, {}, "s185", set(),
        stage_blocks=_DOOR307_BLOCKS, pose_state={"陆鸣": 1.0},
    )
    assert fixes and state["陆鸣"] == fixes["陆鸣"]
    # 推出后手掌不再穿门（对修复后站位重算持握前伸应为零命中）
    holds = {"prop_006": ("陆鸣", "right")}
    assert not find_hold_reach_collisions(
        state, {"陆鸣": -90.0}, {"陆鸣": 1.0}, holds, _DOOR307_BLOCKS)
    assert "{facing: -90, pose: 1}" in new_code   # facing/pose 保留
    assert "hold: '陆鸣'" in new_code             # hold 选项不动
    in_stage = [d for d in diagnostics if d["code"] == DIAG_ACTOR_IN_STAGE]
    assert in_stage and "持握" in in_stage[0]["message"] and "307墨绿门" in in_stage[0]["message"]


def test_hold_reach_not_triggered_without_hold():
    """同站位同朝向但未持握（道具放坐标点）：躯干层 0.33m 不触发，前伸层也不触发。"""
    code = (
        "moveActor('陆鸣', -0.32, 1.8, {facing: -90, pose: 1});\n"
        "moveProp('prop_006', -0.6, 1.85, {y: 1.0});\n"   # 不带 hold = 放门上/放下
        "setCamera(-0.35, 1.6, -0.8, -0.3, 1.2, 1.8, 45);"
    )
    state = {"陆鸣": (-0.32, 1.8)}
    new_code, diagnostics, fixes = repair_collision_step(
        code, state, {}, "s185", set(),
        stage_blocks=_DOOR307_BLOCKS, pose_state={"陆鸣": 1.0},
    )
    assert not fixes
    assert not any(d["code"] == DIAG_ACTOR_IN_STAGE for d in diagnostics)


def test_hold_reach_back_facing_not_triggered():
    """背向门持握（facing 90，手掌甩向 +X 侧）：不触发——前伸只朝脸的方向。"""
    code = (
        "moveActor('陆鸣', -0.32, 1.8, {facing: 90, pose: 1});\n"
        "moveProp('prop_006', 0, 1.92, {y: 1.0, hold: '陆鸣', hand: 'right'});\n"
        "setCamera(-0.35, 1.6, -0.8, -0.3, 1.2, 1.8, 45);"
    )
    state = {"陆鸣": (-0.32, 1.8)}
    _, diagnostics, fixes = repair_collision_step(
        code, state, {}, "s185", set(),
        stage_blocks=_DOOR307_BLOCKS, pose_state={"陆鸣": 1.0},
    )
    assert not fixes
    assert not any(d["code"] == DIAG_ACTOR_IN_STAGE for d in diagnostics)


def test_hold_reach_sit_seat_exempt():
    """坐姿持握伸向坐具（长凳顶 0.45 ≤ 0.8）：坐具豁免放行（与躯干口径一致）。"""
    code = (
        "moveActor('陆鸣', 2.0, 0.4, {facing: 90, pose: 0.55});\n"
        "moveProp('prop_006', 2.5, 0.5, {y: 0.6, hold: '陆鸣', hand: 'left'});\n"
        "setCamera(0.0, 1.2, 0.4, 2.0, 0.6, 0.4, 45);"
    )
    state = {"陆鸣": (2.0, 0.4)}
    _, diagnostics, fixes = repair_collision_step(
        code, state, {}, "s_sit", set(),
        stage_blocks=_DOOR307_BLOCKS, pose_state={"陆鸣": 0.55},
    )
    assert not fixes
    assert not any(d["code"] == DIAG_ACTOR_IN_STAGE for d in diagnostics)


def test_hold_reach_stand_over_desk_not_triggered():
    """站姿持握伸向桌面（顶 0.75，不与站姿手臂带 [0.80,1.30] 相交）：不触发
    （站着把手伸到桌面上方是合法构图）。站位距桌盒 0.25m（躯干层不触发）。"""
    code = (
        "moveActor('陆鸣', 0.75, 1.5, {facing: 90, pose: 1});\n"
        "moveProp('prop_006', 1.5, 1.5, {y: 0.9, hold: '陆鸣', hand: 'right'});\n"
        "setCamera(0.0, 1.4, 1.5, 1.0, 1.0, 1.5, 45);"
    )
    state = {"陆鸣": (0.75, 1.5)}
    _, diagnostics, fixes = repair_collision_step(
        code, state, {}, "s_desk", set(),
        stage_blocks=_DOOR307_BLOCKS, pose_state={"陆鸣": 1.0},
    )
    assert not fixes
    assert not any(d["code"] == DIAG_ACTOR_IN_STAGE for d in diagnostics)


def test_hold_reach_moveprop_without_hold_drops():
    """链语义：前镜持握、本镜 moveProp 不带 hold = 放下（前端 clearHold），
    本镜站到门前不再判前伸。"""
    first = (
        "makeActor('陆鸣', 0.5, 1.8, {facing: -90, pose: 1});\n"
        "makeProp('prop_006', 0.2, 1.9, {y: 1.0, hold: '陆鸣', hand: 'right'});\n"
        "setCamera(1.5, 1.6, 1.8, 0.5, 1.2, 1.8, 45);"
    )
    second = (
        "moveActor('陆鸣', -0.35, 1.8);\n"                 # 走到门前（沿用 facing/pose）
        "moveProp('prop_006', -0.6, 1.85, {y: 1.0});\n"   # 不带 hold = 放下
        "setCamera(-0.35, 1.6, -0.8, -0.3, 1.2, 1.8, 45);"
    )
    results = repair_code_sequence(
        [
            {"code": first, "shot_ref": "1", "stage_blocks": _DOOR307_BLOCKS},
            {"code": second, "shot_ref": "2", "stage_blocks": _DOOR307_BLOCKS},
        ],
    )
    assert not any(
        d["code"] == DIAG_ACTOR_IN_STAGE for d in results[1]["diagnostics"])


def test_hold_reach_preview_diagnose_only():
    """预览口径（stage_diagnose_only=True）：只出诊断，不改代码不动链状态。"""
    state = {"陆鸣": (-0.32, 1.8)}
    new_code, diagnostics, fixes = repair_collision_step(
        _HOLD_CODE_185, state, {}, "s185", set(),
        stage_blocks=_DOOR307_BLOCKS, pose_state={"陆鸣": 1.0},
        stage_diagnose_only=True,
    )
    assert not fixes and new_code == _HOLD_CODE_185
    assert state["陆鸣"] == (-0.32, 1.8)
    in_stage = [d for d in diagnostics if d["code"] == DIAG_ACTOR_IN_STAGE]
    assert in_stage and "持握" in in_stage[0]["message"] and "自动挪出" in in_stage[0]["message"]


def test_hold_reach_chain_replay_via_sequence():
    """repair_code_sequence 链重放：seed 持握 + 本镜 moveActor 到门前（不写
    hold/facing）→ 链状态继承触发前伸判定并修复写回。"""
    seed = (
        "makeActor('陆鸣', 0.5, 1.8, {facing: -90, pose: 1});\n"
        "makeProp('prop_006', 0.2, 1.9, {y: 1.0, hold: '陆鸣', hand: 'right'});"
    )
    shot = (
        "moveActor('陆鸣', -0.32, 1.8);\n"
        "setCamera(-0.35, 1.6, -0.8, -0.3, 1.2, 1.8, 45);"
    )
    results = repair_code_sequence(
        [{"code": shot, "shot_ref": "2", "stage_blocks": _DOOR307_BLOCKS}],
        seed_codes=[seed],
    )
    assert results[0]["changed"]
    in_stage = [d for d in results[0]["diagnostics"] if d["code"] == DIAG_ACTOR_IN_STAGE]
    assert in_stage and "持握" in in_stage[0]["message"]


def test_hold_reach_narrow_corridor_no_oscillation():
    """窄走廊回归（2026-12-01 真机故事板6 分镜12 全量体块）：门/墙/门框 z 向
    相邻时，推出落点必须同时满足「手掌不嵌任何体块 + 站位不躯干嵌块」——
    沿墙 z 向推会在门↔墙之间震荡（旧实现只查站位点落盒），必须改选垂直
    墙面整体后撤的可行边。起始位为震荡中间态 (-0.30, 1.55)（2026-12-04 随
    Manny 实测手掌坐标重定：扬起右手掌 (-0.67, 1.35) 嵌门框近柱）。"""
    corridor = (
        "startScene('3号楼三层走廊');\n"
        "makeStage('走廊地面', 1.4, 3.6, 0, 1.5, {h: 0.02});\n"
        "makeStage('左墙近段', 0.1, 1.6, -0.7, 0.6, {h: 2.6});\n"
        "makeStage('左墙远段', 0.1, 0.9, -0.7, 2.75, {h: 2.6});\n"
        "makeStage('307墨绿门', 0.06, 0.9, -0.68, 1.85, {h: 2.0});\n"
        "makeStage('门框近柱', 0.08, 0.12, -0.66, 1.36, {h: 2.1});\n"
        "makeStage('门框远柱', 0.08, 0.12, -0.66, 2.34, {h: 2.1});\n"
        "makeStage('门楣', 0.08, 1.1, -0.66, 1.85, {y: 2.0, h: 0.2});\n"
        "makeStage('右墙', 0.1, 3.6, 0.7, 1.5, {h: 2.6});\n"
    )
    blocks = parse_stage_blocks(corridor)
    code = (
        "moveActor('陆鸣', -0.30, 1.55, {facing: -90, pose: 1});\n"
        "moveProp('prop_006', 0, 1.92, {y: 1.0, hold: '陆鸣', hand: 'right'});\n"
        "setCamera(-0.35, 1.6, -0.8, -0.3, 1.2, 1.8, 45);"
    )
    state = {"陆鸣": (-0.30, 1.55)}
    _, diagnostics, fixes = repair_collision_step(
        code, state, {}, "s185", set(),
        stage_blocks=blocks, pose_state={"陆鸣": 1.0},
    )
    assert fixes
    nx, nz = state["陆鸣"]
    # 终态：躯干零碰撞 + 持握前伸零命中（无震荡、无 unresolved）
    assert not find_stage_block_collisions(state, {"陆鸣": 1.0}, blocks)
    holds = {"prop_006": ("陆鸣", "right")}
    assert not find_hold_reach_collisions(
        state, {"陆鸣": -90.0}, {"陆鸣": 1.0}, holds, blocks)
    assert not any(d["code"] == DIAG_UNRESOLVED for d in diagnostics)
    # 落点在走廊内（垂直墙面向 +X 后撤，而非被沿墙推飞）
    assert -0.65 < nx < 0.65


# ---- 桌墙夹缝防震荡（2026-12-01 故事板8 发布终检案） ----
# 现场：程婉 (1, 1.69) 嵌旧木桌（盒面 z=1.5，躯干圈 0.19<0.20），逃逸主方向
# 落点 (1, 1.85) 贴进远端墙左段躯干圈（墙 z=2.0 起，距 0.15<0.20）——旧验收
# 只查「点不在盒内」放行该落点，下一轮又被墙推回 (1,1.69)，A→B→A 震荡至迭代
# 上限，遗留「未完全解开」坏站位直接发布。修正后验收与检测同口径（躯干净空），
# 主方向受阻改选横滑边，一次收敛。
_GAP_TABLE = parse_stage_blocks("makeStage('旧木桌', 1.0, 0.6, 1.0, 1.2, {h: 0.75});")[0]
_GAP_WALL = parse_stage_blocks("makeStage('远端墙左段', 4.0, 0.2, 0.0, 2.1, {h: 2.8});")[0]
_GAP_BLOCKS = [_GAP_TABLE, _GAP_WALL]


def test_stage_escape_gap_oscillation_slides_laterally():
    """桌墙夹缝：主方向落点贴墙（躯干圈内）被拒，改选横滑边一次推出，
    终态对两块都躯干级净空（旧代码此处返回 (1,1.85) 震荡弹回）。"""
    fixes, escaped = plan_stage_block_escapes({"程婉": (1.0, 1.69)}, {}, _GAP_BLOCKS)
    assert fixes and "旧木桌" in escaped["程婉"]
    nx, nz = fixes["程婉"]
    assert (round(nx, 6), round(nz, 6)) != (1.0, 1.85)   # 不再弹向墙侧
    assert not find_stage_block_collisions({"程婉": (nx, nz)}, None, _GAP_BLOCKS)


def test_stage_escape_gap_repair_step_converges_without_unresolved():
    """同一现场走单镜修复链：无 collision_unresolved 遗留（旧代码必出）。"""
    code = "moveActor('程婉', 1.0, 1.69, {facing: 0});\nsetCamera(1.0, 1.5, -0.5, 1.0, 1.2, 1.69, 45);"
    state = {"程婉": (1.0, 1.69)}
    _, diagnostics, fixes = repair_collision_step(
        code, state, {}, "s_gap", set(), stage_blocks=_GAP_BLOCKS)
    assert fixes
    assert not find_stage_block_collisions(state, None, _GAP_BLOCKS)
    assert not any(d["code"] == DIAG_UNRESOLVED for d in diagnostics)


# ---- _HOLD_HAND_LOCAL × mannequin_landmarks.json 镜像锁定（2026-12-04） ----

def test_hold_hand_local_mirrors_mannequin_landmarks_json():
    """_HOLD_HAND_LOCAL 必须镜像 mannequin_landmarks.json 的 raised hand (x, z)。

    JSON 由 web/tests/spatial_mannequin_landmarks.test.js 从现役
    manny_mannequin.glb 实测生成（WRITE_MANNEQUIN_LANDMARKS=1 重写）——
    换模型/改扬臂角度后两边必须同步，本测试锁死映射防漂移。
    """
    import json

    from services.storyboard_spatial.three_collision import _HOLD_HAND_LOCAL

    # mannequin_landmarks.json 已随商业实现回迁主仓（2026-12-13）
    path = PROJECT_ROOT / "services" / "storyboard_spatial" / "mannequin_landmarks.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    stand = data["stand"]
    crouch = data["crouch"]
    expected = {
        ("stand", "left"): (stand["hand_left_raised"][0], stand["hand_left_raised"][2]),
        ("stand", "right"): (stand["hand_right_raised"][0], stand["hand_right_raised"][2]),
        ("sit", "left"): (crouch["hand_left_raised"][0], crouch["hand_left_raised"][2]),
        ("sit", "right"): (crouch["hand_right_raised"][0], crouch["hand_right_raised"][2]),
    }
    assert _HOLD_HAND_LOCAL == expected


# ---- _find_last_actor_call 两档匹配（2026-12-04 张伟/张伟杰案） ----

def test_find_last_actor_call_exact_not_stolen_by_longer_name():
    """张伟/张伟杰同链：修张伟必须落在张伟自己的调用上（精确档优先），
    不被位置更靠后的张伟杰调用（归一化包含档）抢走。"""
    code = (
        "makeActor('张伟', 0, 0);\n"
        "moveActor('张伟杰', 1, 1);\n"
        "setCamera(0, 1.4, 3.0, 0, 1.0, 0.5, 50);"
    )
    new_code = rewrite_actor_call(code, "张伟", 2, 2)
    assert "makeActor('张伟', 2, 2)" in new_code          # 张伟自己的调用被改写
    assert "moveActor('张伟杰', 1, 1)" in new_code        # 张伟杰不动
    assert _actors(new_code) == {"张伟": (2.0, 2.0), "张伟杰": (1.0, 1.0)}


def test_find_last_actor_call_multiple_exact_takes_last():
    """精确档内仍取最后一次调用（重放终态语义不变）。"""
    code = (
        "moveActor('张伟', 0, 0);\n"
        "moveActor('张伟杰', 2, 2);\n"
        "moveActor('张伟', 1, 1);\n"
        "setCamera(0, 1.4, 3.0, 0, 1.0, 0.5, 50);"
    )
    new_code = rewrite_actor_call(code, "张伟", 3, 3)
    assert "moveActor('张伟', 0, 0);" in new_code
    assert "moveActor('张伟', 3, 3)" in new_code
    assert "moveActor('张伟杰', 2, 2);" in new_code


def test_find_last_actor_call_containment_fallback_only():
    """仅包含匹配（无精确调用）时包含档兜底——旧行为保留。"""
    code = "moveActor('德拉科莉亚', 0.9, 0.9);\nsetCamera(0, 1.4, 3.0, 0, 1.0, 0.5, 50);"
    new_code = rewrite_actor_call(code, "德拉科莉亚·马尔福", 1.6, 0.9)
    assert "moveActor('德拉科莉亚', 1.6, 0.9)" in new_code


def test_repair_code_sequence_exact_name_not_stolen_full_chain():
    """完整 repair_code_sequence 回归：张伟/张伟杰首镜双人写太近，
    对半推必须各自改写自己的调用（旧单档混排把张伟的修复写到张伟杰
    调用上，张伟原地不动、多趟后仍碰撞）。"""
    code = (
        "startScene('办公室');\n"
        "makeActor('张伟', 0, 0, {facing: 0});\n"
        "makeActor('张伟杰', 0.1, 0, {facing: 0});\n"
        "setCamera(0, 1.4, 3.0, 0, 1.0, 0.5, 50);"
    )
    results = repair_code_sequence([{"code": code, "shot_ref": "1"}])
    fixed = results[0]["code"]
    assert results[0]["changed"] is True
    actors = _actors(fixed)
    assert set(actors) == {"张伟", "张伟杰"}
    # 两人都被推开且终态达标（旧实现张伟滞留 (0,0)，多趟后仍 <0.65）
    assert actors["张伟"] != (0.0, 0.0)
    assert actors["张伟杰"] != (0.1, 0.0)
    assert _final_dist(fixed, "张伟", "张伟杰") >= COLLISION_ACTOR_TARGET_DIST - 1e-6
    assert not any(d["code"] == DIAG_UNRESOLVED for d in results[0]["diagnostics"])
    # 幂等：修复后的代码再跑一趟零改动
    again = repair_code_sequence([{"code": fixed, "shot_ref": "1"}])
    assert again[0]["changed"] is False
    assert again[0]["code"] == fixed
