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


