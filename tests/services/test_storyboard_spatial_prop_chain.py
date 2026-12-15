"""道具链重放与沙箱注册键对齐测试（2026-12-08 分镜7「笔记本应在画面外」误判案）。

根因：后端重放器只取 makeProp/moveProp 首参当键，不读 options.id——
``makeProp('笔记本电脑', …, {id: 'prop_002'})`` 登记为「笔记本电脑」，
``moveProp('prop_002', …)`` 另起一条裸 id 条目，道具被拆成两条、真实位置
挂在裸 id 上，构图指令与成图审查据此把画面中央的笔记本判成画面外。

修复口径（与前端沙箱 propKey = ``options.id || 首参`` 同口径）：
- makeProp 按注册键登记，键已存在整条覆盖；
- moveProp 按注册键解析，键不命中按显示名唯一匹配，再不命中隐式新建；
- moveProp 不带 hold = 放下；startScene 清空；
- 对外输出用显示名（重名时「显示名（注册键）」），不出现裸 id。

坏例数据取自 world 311 第 1 集（location 6901 大堂）：分镜6 创建笔记本
prop_002、分镜7 按 id 移动，旧实现拆成两条。
"""
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from services.storyboard_spatial.three_collision import (
    PropChainState,
    insert_move_prop_before_camera,
    parse_prop_positions,
    repair_collision_step,
    rewrite_prop_call,
)
from services.storyboard_spatial.three_composition import (
    build_directive_for_scene,
    replay_prop_chain,
    tan_h_from,
)
from services.storyboard_spatial.three_code import compose_chain
from services.storyboard_spatial.three_framing import aspect_from_ratio, parse_three_code


# 附录 A 关键代码样本（回归夹具；build 函数体省略）
_WORLD_6901 = (
    "startScene('大厦大堂');\n"
    "makeProp('水晶吊灯', 0, 2, {id: 'prop_001', y: 4.6});\n"
    "setAnchor('default', 0, 1.55, -3, 0, 1.2, 2, 45);\n"
    "setAnchor('opposite', 0, 1.55, 5, 0, 1.2, 2, 45);\n"
)
_SHOT_S001 = (
    "makeProp('扫帚', 0.7, 2.6, {id: 'prop_001', y: 0.55, hold: '李卫国', hand: 'right'});\n"
    "setCamera(0.61, 1.55, -0.92, 1, 1.2, 2.4, 45);"
)
_SHOT_S002 = "moveProp('prop_001', 0, 2, {y: 4.6});"
_SHOT_S008 = (
    "makeProp('笔记本电脑', -0.55, 1.62, {id: 'prop_002', y: 1.05, hold: '苏雨晴', hand: 'left'});\n"
    "setCamera(-0.9, 1.5, -1.6, -0.5, 0.7, 1.1, 45);"
)
_SHOT_S010 = (
    "moveActor('苏雨晴', 2.0, 2.2, {facing: 270, pose: 1});\n"
    "moveProp('prop_002', 1.75, 2.2, {y: 1.05, hold: '苏雨晴', hand: 'left'});\n"
    "makeProp('手机', 1.85, 2.35, {id: 'prop_003', y: 1.55, hold: '苏雨晴', hand: 'right'});\n"
    "setCamera(-0.38, 1.5, 2.53, 2, 1.12, 2.2, 45);"
)


# ---- 链重放按 id 归并 ----

def test_replay_prop_chain_merges_by_id():
    """makeProp 按 id 登记 + moveProp 按 id 移动 → 只有一条，位置/持握以最后一次为准。"""
    chain = PropChainState()
    chain.apply("makeProp('笔记本电脑', -0.55, 1.62, {id: 'prop_002', y: 1.05, hold: '苏雨晴', hand: 'left'});")
    chain.apply("moveProp('prop_002', 1.75, 2.2, {y: 1.05, hold: '苏雨晴', hand: 'left'});")
    assert list(chain.entries) == ["prop_002"]
    entry = chain.entries["prop_002"]
    assert (entry.x, entry.z) == (1.75, 2.2)
    assert entry.name == "笔记本电脑"
    assert entry.y_src == "1.05"
    assert (entry.holder, entry.hand) == ("苏雨晴", "left")
    assert chain.positions_by_name() == {"笔记本电脑": (1.75, 2.2)}
    assert chain.implicit_creates == []


def test_replay_prop_chain_display_name_move_hits_id_entry():
    """旧式按显示名 moveProp 能命中已按 id 登记的条目（兼容没有 id 的旧写法）。"""
    chain = PropChainState()
    chain.apply("makeProp('笔记本电脑', -0.55, 1.62, {id: 'prop_002'});")
    chain.apply("moveProp('笔记本电脑', 1.75, 2.2);")
    assert list(chain.entries) == ["prop_002"]
    assert chain.positions_by_name() == {"笔记本电脑": (1.75, 2.2)}


def test_replay_prop_chain_duplicate_names_not_guessed():
    """显示名命中多条时不猜，按隐式新建处理（沙箱 propKey 查不到即新建同款）。"""
    chain = PropChainState()
    chain.apply("makeProp('手机', 1.0, 1.0, {id: 'prop_003'});")
    chain.apply("makeProp('手机', 2.0, 2.0, {id: 'prop_005'});")
    chain.apply("moveProp('手机', 3.0, 3.0);")
    assert sorted(chain.entries) == ["prop_003", "prop_005", "手机"]
    assert chain.implicit_creates == ["手机"]
    # 重名输出带键区分（不出现裸 id 覆盖）
    assert chain.positions_by_name() == {
        "手机（prop_003）": (1.0, 1.0),
        "手机（prop_005）": (2.0, 2.0),
        "手机": (3.0, 3.0),
    }


def test_replay_prop_chain_move_without_hold_drops_and_startscene_clears():
    """moveProp 不带 hold = 放下（前端 clearHold）；startScene 清空全部条目。"""
    chain = PropChainState()
    chain.apply("makeProp('魔杖', 0.2, 1.9, {id: 'prop_006', hold: '陆鸣', hand: 'right'});")
    assert list(chain.holds_by_key()) == ["prop_006"]
    chain.apply("moveProp('prop_006', -0.6, 1.85, {y: 1.0});")
    assert chain.holds_by_key() == {}
    assert chain.entries["prop_006"].y_src == "1.0"
    chain.apply("startScene('新场景');")
    assert chain.entries == {}


def test_replay_prop_chain_make_same_key_overwrites():
    """makeProp 同键整条覆盖（位置、显示名、持握以本次为准，沙箱 ctx.props[key] 同语义）。"""
    chain = PropChainState()
    chain.apply("makeProp('魔杖', 0.2, 1.9, {id: 'p3d_1', hold: '陆鸣', hand: 'right'});")
    chain.apply("makeProp('魔杖', 3.0, 4.0, {id: 'p3d_1'});")
    entry = chain.entries["p3d_1"]
    assert (entry.x, entry.z) == (3.0, 4.0)
    assert entry.holder == ""
    assert chain.holds_by_key() == {}


def test_parse_prop_positions_single_shot_by_display_name():
    """单镜解析：makeProp 带 id 的条目按显示名输出（不再出现裸 id 键）。"""
    code = (
        "makeProp('扫帚', 0.7, 2.6, {id: 'prop_001', y: 0.55});\n"
        "moveProp('prop_001', 1.0, 2.0);\n"
    )
    assert parse_prop_positions(code) == {"扫帚": (1.0, 2.0)}


# ---- 构图指令回归（附录 A 真实代码链） ----

def test_directive_no_bare_id_clause_for_laptop():
    """分镜7 构图指令：笔记本按 id 归并后位于画面中央，不再出现裸 id 条目。

    （布景件的 prop_001 撞号——「扫帚被挪到吊灯位置」——由布景件 id 命名
    空间方案另行修复，不在本夹具断言范围。）
    """
    chain_codes = compose_chain(_WORLD_6901, [_SHOT_S001, _SHOT_S002, _SHOT_S008])
    camera = parse_three_code(_SHOT_S010)["camera"]
    tan_h = tan_h_from(camera.get("fov"), aspect_from_ratio("9:16"))
    directive, actors, cam = build_directive_for_scene(
        _SHOT_S010, chain_codes, tan_h=tan_h)
    assert "笔记本电脑位于画面中央、距机位约 2.2 米" in directive
    assert "prop_002位于" not in directive
    # 链上最终道具表：按显示名各一条，无裸 id 键
    props = replay_prop_chain(chain_codes + [_SHOT_S010])
    assert "prop_002" not in props
    assert props["笔记本电脑"] == (1.75, 2.2)
    assert props["手机"] == (1.85, 2.35)


def test_directive_duplicate_prop_names_labeled_with_key():
    """两件显示名相同的道具，指令输出带键区分（不互相覆盖）。"""
    code = (
        "makeProp('手机', 1.85, 2.35, {id: 'prop_003'});\n"
        "makeProp('手机', -1.85, 2.35, {id: 'prop_005'});\n"
        "setCamera(0, 1.5, 0.5, 0, 1.1, 2.3, 45);"
    )
    camera = parse_three_code(code)["camera"]
    tan_h = tan_h_from(camera.get("fov"), aspect_from_ratio("9:16"))
    directive, _actors, _cam = build_directive_for_scene(code, [], tan_h=tan_h)
    assert "手机（prop_003）位于画面" in directive
    assert "手机（prop_005）位于画面" in directive


# ---- repair_collision_step：链状态按注册键 + 继承道具写回（5.6 死代码修复） ----

def test_repair_step_prop_state_resolves_by_id():
    """本镜按 id 移动的道具，重合偏移写回时命中 id 调用（不再按显示名匹配失败）。"""
    code = (
        "makeProp('折皱纸条', 0.0, 0.0, {id: 'prop_009'});\n"
        "moveProp('prop_009', 0.0, 0.0);\n"
        "setCamera(0, 1.3, 3.5, 0, 1, 3, 45);"
    )
    chain = PropChainState()
    chain.apply(code)
    actor_state = {"哈利·波特": (0.0, 0.0)}
    new_code, diagnostics, _fixes = repair_collision_step(
        code, actor_state, chain, "8", set())
    assert any(d["code"] == "collision_prop_relocated" for d in diagnostics)
    assert "moveProp('prop_009', 0.35, 0.12" in new_code
    assert chain.entries["prop_009"].x == 0.35


def test_repair_step_inherited_prop_inserts_move_prop_with_y_hold_hand():
    """继承道具（本镜无调用点）与角色站位重合 → 插入增量 moveProp，
    且带上原有 y/hold/hand（否则手持道具会被插入行变成放下）。"""
    seed = (
        "makeActor('哈利·波特', 0.0, 0.0);\n"
        "makeProp('魔杖', 0.0, 0.0, {id: 'prop_001', y: 0.5, hold: '哈利·波特', hand: 'right'});"
    )
    shot = "setCamera(0, 1.3, 3.5, 0, 1, 3, 45);"
    chain = PropChainState()
    chain.apply(seed)
    actor_state = {"哈利·波特": (0.0, 0.0)}
    new_code, diagnostics, _fixes = repair_collision_step(
        shot, actor_state, chain, "2", set())
    assert any(d["code"] == "collision_prop_relocated" for d in diagnostics)
    assert (
        "moveProp('prop_001', 0.35, 0.12, "
        "{y: 0.5, hold: '哈利·波特', hand: 'right'});" in new_code
    )
    assert new_code.index("moveProp('prop_001'") < new_code.index("setCamera(")
    # 链状态同步更新，下镜不再重复报
    assert (chain.entries["prop_001"].x, chain.entries["prop_001"].z) == (0.35, 0.12)


def test_repair_step_prop_insert_idempotent_after_chain_apply():
    """插入的修正行被链吸收后（重放守卫多趟），不再重复插入。"""
    seed = (
        "makeActor('哈利·波特', 0.0, 0.0);\n"
        "makeProp('魔杖', 0.0, 0.0, {id: 'prop_001', y: 0.5, hold: '哈利·波特', hand: 'right'});"
    )
    shot = "setCamera(0, 1.3, 3.5, 0, 1, 3, 45);"
    chain = PropChainState()
    chain.apply(seed)
    first, diagnostics, _ = repair_collision_step(shot, {"哈利·波特": (0.0, 0.0)}, chain, "1", set())
    chain.apply(first)
    second, diagnostics2, _ = repair_collision_step(first, {"哈利·波特": (0.0, 0.0)}, chain, "2", set())
    assert second == first
    assert not any(d["code"] == "collision_prop_relocated" for d in diagnostics2)


# ---- 改写/插入工具函数 ----

def test_rewrite_prop_call_by_registration_key():
    """rewrite_prop_call 按注册键命中 id 调用，其余 options 原样保留。"""
    code = (
        "makeProp('笔记本电脑', -0.55, 1.62, {id: 'prop_002', y: 1.05, hold: '苏雨晴', hand: 'left'});\n"
        "moveProp('prop_002', 1.75, 2.2, {y: 1.05, hold: '苏雨晴', hand: 'left'});\n"
        "setCamera(0, 1.5, 2.5, 1.7, 1.1, 2.2, 45);"
    )
    new_code = rewrite_prop_call(code, "prop_002", 2.0, 2.5)
    assert "moveProp('prop_002', 2, 2.5, {y: 1.05, hold: '苏雨晴', hand: 'left'})" in new_code
    assert "makeProp('笔记本电脑'" in new_code  # 创建调用不动


def test_rewrite_prop_call_display_name_fallback():
    """键不命中时按显示名精确回退（旧式无 id 调用）。"""
    code = "makeProp('魔杖', 0.85, 0.6);\nsetCamera(0, 1.4, 3.0, 0, 1.0, 0.5, 50);"
    new_code = rewrite_prop_call(code, "魔杖", 1.5, 0.3)
    assert "makeProp('魔杖', 1.5, 0.3)" in new_code


def test_insert_move_prop_before_camera_writes_options():
    """插入行按需携带 y/hold/hand；全空时与旧形态一致。"""
    code = "makeActor('A', 0, 0);\n    setCamera(0, 1.4, 3.0, 0, 1.0, 0.5, 50);"
    new_code = insert_move_prop_before_camera(
        code, "prop_001", 1.2, 0.8, y_src="0.5", holder="A", hand="left")
    assert "    moveProp('prop_001', 1.2, 0.8, {y: 0.5, hold: 'A', hand: 'left'});" in new_code
    bare = insert_move_prop_before_camera(code, "prop_001", 1.2, 0.8)
    assert "    moveProp('prop_001', 1.2, 0.8);" in bare


def test_repair_code_sequence_prop_chain_by_id_across_shots():
    """整段守卫链：分镜按 id 归并后，重合偏移等道具语义按注册键跨镜生效。"""
    from services.storyboard_spatial.three_framing_repair import repair_code_sequence
    first = (
        "makeActor('苏雨晴', 2.0, 2.2);\n"
        "makeProp('笔记本电脑', 2.0, 2.2, {id: 'prop_002', y: 1.05});\n"
        "setCamera(0, 1.5, 2.5, 1.7, 1.1, 2.2, 45);"
    )
    second = "setCamera(0, 1.5, 2.5, 1.75, 1.1, 2.2, 45);"
    results = repair_code_sequence([
        {"code": first, "shot_ref": "s010"},
        {"code": second, "shot_ref": "s011"},
    ])
    assert any(d["code"] == "collision_prop_relocated" for d in results[0]["diagnostics"])
    # 本镜有调用点 → 原地改写该调用（注册键匹配，id 与 options 保留）
    assert "makeProp('笔记本电脑', 2.35, 2.32, {id: 'prop_002', y: 1.05})" in results[0]["code"]
    # 第二镜继承偏移后的链位置，不再重复报
    assert not any(
        d["code"] == "collision_prop_relocated" for d in results[1]["diagnostics"])
