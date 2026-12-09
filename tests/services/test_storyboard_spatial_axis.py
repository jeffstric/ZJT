"""相邻镜越轴（180° 轴线）**判定口径**测试（社区公共层 three_axis）。

真机来源：2026-12-08 world311 第1集分镜4→5——分镜4 机位在「赵志高-王小胖」
轴线一侧 3.11m、分镜5 在另一侧 3.20m，绕焦点方位角相差 176.8°，既有守卫
（全是单镜内部检查）无一拦截。本文件只测**公共测量/判定层**：轴线选取、
越轴判定与各类豁免、序列级只诊断。

修复策略（机位镜像 / 30° 推开 / 三重校验）属商业实现，测试在
``enterprise/tests/services/test_storyboard_spatial_axis_repair.py``。
"""
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.three_scene_constants import ThreeSceneAxisConstants
from services.storyboard_spatial.three_axis import (
    actor_in_frame,
    detect_axis_crossing,
    detect_axis_crossings,
    replay_chain_state,
    resolve_axis,
)

ASPECT = 9 / 16

# 真机 world311 第1集分镜4/5 的真实代码（storyboard 136 / scene 3075、3076）
SHOT4 = (
    "moveActor('赵志高', 1.05, 2.12, {facing: 40, pose: 1});\n"
    "makeActor('王小胖', 1.85, 2.55, {facing: 250, pose: 1});\n"
    "moveActor('李卫国', 0.3, 1.8, {facing: 20, pose: 1});\n"
    "setCamera(0.22, 1.6, 5.21, 1.45, 1.12, 2.33, 42);"
)
SHOT5 = (
    "moveActor('赵志高', 1.05, 2.12, {facing: 62, pose: 1});\n"
    "moveActor('王小胖', 1.85, 2.55, {facing: 250, pose: 0.95});\n"
    "setCamera(2.55, 1.5, -0.71, 1.45, 1.07, 2.33, 40);"
)


def _camera(code):
    from services.storyboard_spatial.three_framing import parse_three_code

    return parse_three_code(code)["camera"]


# ---------------- 轴线选取 ----------------


def test_resolve_axis_pair_uses_in_frame_names():
    actors, facings = replay_chain_state([SHOT4])
    axis = resolve_axis(actors, facings, ["赵志高", "王小胖"], _camera(SHOT4), ASPECT)
    assert axis["kind"] == "pair"
    assert axis["names"] == ["王小胖", "赵志高"]  # 名字排序固定，两镜方向可比
    assert axis["anchor"] == ((1.05 + 1.85) / 2, (2.12 + 2.55) / 2)


def test_resolve_axis_ignores_declared_but_offscreen_actor():
    """声明名单含机位身后的角色时不参与建轴（真机分镜6 误报根因）。"""
    code = (
        "makeActor('苏雨晴', 0, -3.8, {facing: 0});\n"
        "makeActor('李卫国', 0.3, 1.8, {facing: 20});\n"
        "setCamera(0, 1.5, -0.5, 0, 1.2, -3.8, 45);"
    )
    actors, facings = replay_chain_state([code])
    camera = _camera(code)
    assert not actor_in_frame(camera, actors["李卫国"], ASPECT)
    axis = resolve_axis(actors, facings, ["苏雨晴", "李卫国"], camera, ASPECT)
    assert axis["kind"] == "single"
    assert axis["names"] == ["苏雨晴"]


def test_resolve_axis_none_without_actors():
    assert resolve_axis({}, {}, [], None, ASPECT) is None


# ---------------- 越轴判定 ----------------


def _axes():
    actors4, facings4 = replay_chain_state([SHOT4])
    actors5, facings5 = replay_chain_state([SHOT4, SHOT5])
    axis4 = resolve_axis(actors4, facings4, ["赵志高", "王小胖"], _camera(SHOT4), ASPECT)
    axis5 = resolve_axis(actors5, facings5, ["赵志高", "王小胖"], _camera(SHOT5), ASPECT)
    return axis4, axis5


def test_detect_axis_crossing_on_real_shot4_shot5():
    axis4, axis5 = _axes()
    crossing = detect_axis_crossing(axis4, _camera(SHOT4), axis5, _camera(SHOT5))
    assert crossing is not None
    assert crossing["kind"] == "pair"
    # 轴线方向按名字排序固定（王小胖→赵志高），两侧符号相反即可
    assert crossing["prev_side"] * crossing["cur_side"] < 0
    assert abs(crossing["prev_side"]) > 3.0 and abs(crossing["cur_side"]) > 3.0


def test_detect_allows_shot_reverse_shot_same_side():
    """正反打：两镜视线方向接近 180°，但相机在轴线同侧 → 不判越轴。"""
    actors = {"甲": (0.0, 0.0), "乙": (2.0, 0.0)}
    facings = {"甲": 90, "乙": -90}
    axis = resolve_axis(actors, facings, ["甲", "乙"], None, ASPECT)
    front_of_a = {"eye": (0.2, 1.5, -2.0), "target": (0.0, 1.2, 0.0), "fov": 45}
    front_of_b = {"eye": (1.8, 1.5, -2.0), "target": (2.0, 1.2, 0.0), "fov": 45}
    assert detect_axis_crossing(axis, front_of_a, axis, front_of_b) is None


def test_detect_exempts_riding_the_axis():
    """贴轴机位（到轴线距离 ≤ MIN_SIDE_DIST_M）侧符号不稳定，豁免。"""
    actors = {"甲": (0.0, 0.0), "乙": (2.0, 0.0)}
    axis = resolve_axis(actors, {"甲": 90, "乙": -90}, ["甲", "乙"], None, ASPECT)
    on_axis = {"eye": (1.0, 1.5, 0.1), "target": (1.0, 1.2, 0.0), "fov": 45}
    other_side = {"eye": (1.0, 1.5, -2.0), "target": (1.0, 1.2, 0.0), "fov": 45}
    assert detect_axis_crossing(axis, on_axis, axis, other_side) is None


def test_detect_exempts_axis_rotation_beyond_limit():
    """角色站位重组 / 本人大幅转身导致轴线旋转超限 → 新机位关系，豁免。"""
    prev_actors = {"甲": (0.0, 0.0), "乙": (2.0, 0.0)}
    cur_actors = {"甲": (0.0, 0.0), "乙": (0.0, 2.0)}  # 轴线转了 90°
    prev_axis = resolve_axis(prev_actors, {}, ["甲", "乙"], None, ASPECT)
    cur_axis = resolve_axis(cur_actors, {}, ["甲", "乙"], None, ASPECT)
    cam_a = {"eye": (1.0, 1.5, -2.0), "target": (1.0, 1.2, 0.0), "fov": 45}
    cam_b = {"eye": (-2.0, 1.5, 1.0), "target": (0.0, 1.2, 1.0), "fov": 45}
    assert detect_axis_crossing(prev_axis, cam_a, cur_axis, cam_b) is None


def test_detect_exempts_different_axis_subjects():
    axis4, axis5 = _axes()
    other = resolve_axis({"甲": (0.0, 0.0)}, {"甲": 0}, ["甲"], None, ASPECT)
    assert detect_axis_crossing(axis4, _camera(SHOT4), other, _camera(SHOT5)) is None


# ---------------- 序列级只诊断 ----------------


def test_detect_crossings_reports_but_never_rewrites_code():
    items = [
        {"code": SHOT4, "in_frame_names": ["赵志高", "王小胖"], "shot_ref": "分镜4"},
        {"code": SHOT5, "in_frame_names": ["赵志高", "王小胖"], "shot_ref": "分镜5"},
    ]
    results = detect_axis_crossings(items, aspect=ASPECT)
    assert all(result["changed"] is False for result in results)
    assert results[1]["code"] == SHOT5
    assert results[1]["crossing"] is True
    assert results[1]["diagnostics"][0]["code"] == ThreeSceneAxisConstants.DIAG_CROSSING
    assert results[1]["diagnostics"][0]["severity"] == "warning"
    assert "越轴" in results[1]["diagnostics"][0]["message"]


def test_detect_crossings_no_code_shot_is_chain_boundary():
    items = [
        {"code": SHOT4, "in_frame_names": ["赵志高", "王小胖"], "shot_ref": "分镜4"},
        {"code": "", "shot_ref": "缺代码镜"},
        {"code": SHOT5, "in_frame_names": ["赵志高", "王小胖"], "shot_ref": "分镜5"},
    ]
    results = detect_axis_crossings(items, aspect=ASPECT)
    assert results[2]["crossing"] is False  # 跨无代码镜不比较


def test_detect_crossings_start_scene_resets_chain():
    items = [
        {"code": SHOT4, "in_frame_names": ["赵志高", "王小胖"], "shot_ref": "分镜4"},
        {"code": "startScene('新场景');\n" + SHOT5, "in_frame_names": ["赵志高", "王小胖"],
         "shot_ref": "分镜5"},
    ]
    results = detect_axis_crossings(items, aspect=ASPECT)
    assert results[1]["crossing"] is False


def test_detect_crossings_same_side_shots_not_reported():
    """分镜3→4：方位角差 143.8°，但共同在画只有赵志高且他本人转身 → 合法。"""
    shot3 = (
        "moveActor('李卫国', 0.3, 1.8, {facing: 20, pose: 1});\n"
        "moveActor('赵志高', 1.05, 2.12, {facing: 247, pose: 1});\n"
        "setCamera(0.02, 1.55, -0.5, 0.6, 1.12, 2, 45);"
    )
    items = [
        {"code": shot3, "in_frame_names": ["李卫国", "赵志高"], "shot_ref": "分镜3"},
        {"code": SHOT4, "in_frame_names": ["赵志高", "王小胖"], "shot_ref": "分镜4"},
    ]
    results = detect_axis_crossings(items, aspect=ASPECT)
    assert results[1]["crossing"] is False
