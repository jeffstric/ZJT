"""相邻镜越轴（180° 轴线）**修复策略**测试（商业实现层 three_axis_repair）。

真机来源：2026-12-08 world311 第1集（storyboard 136）分镜4→5——分镜4 机位
在「赵志高-王小胖」轴线一侧 3.11m、分镜5 在另一侧 3.20m，绕焦点方位角相差
176.8°，观众看到的角色左右关系整体翻转。

本文件覆盖商业修复半边：机位关于轴线的水平镜像、30° 规则沿圆弧推开
（真机验证补：纯镜像落点与分镜4 只差 13.5°，越轴没了但变成同机位跳切）、
候选机位三重校验（仍在画 / 不新增拍后脑 / 不穿墙不出界视线被挡）与全部
候选被拒时「保留原机位只落诊断」的 fail-open 口径。

判定口径（轴线选取、侧符号、豁免）在社区公共层
services/storyboard_spatial/three_axis.py，测试见
tests/services/test_storyboard_spatial_axis.py。
"""
from config.three_scene_constants import ThreeSceneAxisConstants
from services.storyboard_spatial.three_axis import (
    azimuth_gap_deg,
    detect_axis_crossing,
    resolve_axis,
    replay_chain_state,
)
from services.storyboard_spatial.three_framing import parse_three_code

from services.storyboard_spatial.three_axis_repair import (
    mirror_camera,
    repair_axis_sequence,
    rotate_camera_about,
    validate_camera,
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
    return parse_three_code(code)["camera"]


def _axes():
    actors4, facings4 = replay_chain_state([SHOT4])
    actors5, facings5 = replay_chain_state([SHOT4, SHOT5])
    axis4 = resolve_axis(actors4, facings4, ["赵志高", "王小胖"], _camera(SHOT4), ASPECT)
    axis5 = resolve_axis(actors5, facings5, ["赵志高", "王小胖"], _camera(SHOT5), ASPECT)
    return axis4, axis5


def _items():
    return [
        {"code": SHOT4, "in_frame_names": ["赵志高", "王小胖"], "shot_ref": "分镜4"},
        {"code": SHOT5, "in_frame_names": ["赵志高", "王小胖"], "shot_ref": "分镜5"},
    ]


# ---------------- 镜像与 30° 规则 ----------------


def test_mirror_camera_keeps_distance_height_fov():
    _axis4, axis5 = _axes()
    camera = _camera(SHOT5)
    mirrored = mirror_camera(camera, axis5)
    assert mirrored["fov"] == camera["fov"]
    assert mirrored["eye"][1] == camera["eye"][1]
    assert mirrored["target"][1] == camera["target"][1]


def test_rotate_camera_about_preserves_radius():
    _axis4, axis5 = _axes()
    camera = _camera(SHOT5)
    rotated = rotate_camera_about(camera, axis5["anchor"], 30.0)
    before = (
        camera["eye"][0] - axis5["anchor"][0],
        camera["eye"][2] - axis5["anchor"][1],
    )
    after = (
        rotated["eye"][0] - axis5["anchor"][0],
        rotated["eye"][2] - axis5["anchor"][1],
    )
    assert abs((before[0] ** 2 + before[1] ** 2) - (after[0] ** 2 + after[1] ** 2)) < 1e-6


def test_repair_pushes_away_to_30_degrees():
    """真机：纯镜像落点与分镜4 只差 13.5°（跳切），修复必须推开到 ≥30°。"""
    axis4, axis5 = _axes()
    mirrored = mirror_camera(_camera(SHOT5), axis5)
    assert abs(azimuth_gap_deg(_camera(SHOT4), mirrored, axis5["anchor"])) < 30.0
    results = repair_axis_sequence(_items(), aspect=ASPECT)
    assert results[0]["changed"] is False
    assert results[1]["changed"] is True
    repaired = _camera(results[1]["code"])
    gap = abs(azimuth_gap_deg(_camera(SHOT4), repaired, axis5["anchor"]))
    assert gap >= ThreeSceneAxisConstants.MIN_SEPARATION_DEG - 1e-6
    # 修复后不再越轴
    assert detect_axis_crossing(axis4, _camera(SHOT4), axis5, repaired) is None
    codes = [d["code"] for d in results[1]["diagnostics"]]
    assert ThreeSceneAxisConstants.DIAG_REPAIRED in codes


def test_diagnose_only_never_rewrites_code():
    results = repair_axis_sequence(_items(), aspect=ASPECT, diagnose_only=True)
    assert all(result["changed"] is False for result in results)
    assert results[1]["code"] == SHOT5
    assert results[1]["diagnostics"][0]["code"] == ThreeSceneAxisConstants.DIAG_CROSSING
    assert results[1]["diagnostics"][0]["severity"] == "warning"


def test_repair_is_idempotent():
    once = repair_axis_sequence(_items(), aspect=ASPECT)
    twice = repair_axis_sequence(
        [
            {"code": once[0]["code"], "in_frame_names": ["赵志高", "王小胖"], "shot_ref": "分镜4"},
            {"code": once[1]["code"], "in_frame_names": ["赵志高", "王小胖"], "shot_ref": "分镜5"},
        ],
        aspect=ASPECT,
    )
    assert twice[1]["changed"] is False
    assert twice[1]["code"] == once[1]["code"]


# ---------------- 三重校验 ----------------


def test_validate_rejects_actor_leaving_frame():
    actors = {"甲": (0.0, 0.0)}
    camera = {"eye": (0.0, 1.5, 3.0), "target": (0.0, 1.2, 0.0), "fov": 40}
    away = {"eye": (0.0, 1.5, -3.0), "target": (0.0, 1.2, -6.0), "fov": 40}
    reason = validate_camera(away, actors, {"甲": 0}, ["甲"], ASPECT, original=camera)
    assert reason and "不再入画" in reason


def test_validate_rejects_new_back_of_head():
    actors = {"甲": (0.0, 0.0)}
    camera = {"eye": (0.0, 1.5, 3.0), "target": (0.0, 1.2, 0.0), "fov": 45}
    behind = {"eye": (0.0, 1.5, -2.5), "target": (0.0, 1.2, 0.0), "fov": 45}
    reason = validate_camera(behind, actors, {"甲": 0}, ["甲"], ASPECT, original=camera)
    assert reason and "背后" in reason


def test_validate_tolerates_actor_already_behind_in_original():
    """原机位就在角色背后时，候选不因此被拒（fail-open，不新增问题）。"""
    actors = {"甲": (0.0, 0.0)}
    original = {"eye": (0.0, 1.5, -2.5), "target": (0.0, 1.2, 0.0), "fov": 45}
    candidate = {"eye": (0.5, 1.5, -2.5), "target": (0.0, 1.2, 0.0), "fov": 45}
    assert validate_camera(candidate, actors, {"甲": 0}, ["甲"], ASPECT, original=original) is None


def test_validate_rejects_camera_inside_stage_block():
    actors = {"甲": (0.0, 0.0)}
    camera = {"eye": (0.0, 1.5, 3.0), "target": (0.0, 1.2, 0.0), "fov": 45}
    # 候选在角色前侧（不触发拍后脑），但机位正好嵌进一块墙里
    inside = {"eye": (2.0, 1.5, 3.0), "target": (0.0, 1.2, 0.0), "fov": 45}
    blocks = [{
        "name": "侧墙", "min_x": 1.8, "max_x": 2.2,
        "min_z": 2.8, "max_z": 3.2, "h": 2.8, "y": 0.0,
    }]
    reason = validate_camera(
        inside, actors, {"甲": 0}, ["甲"], ASPECT, original=camera, stage_blocks=blocks,
    )
    assert reason and "体块" in reason


def test_validate_rejects_camera_outside_world_bounds():
    actors = {"甲": (0.0, 0.0)}
    camera = {"eye": (0.0, 1.5, 3.0), "target": (0.0, 1.2, 0.0), "fov": 45}
    outside = {"eye": (0.0, 1.5, 9.0), "target": (0.0, 1.2, 0.0), "fov": 45}
    bounds = {"min_x": -4.0, "max_x": 4.0, "min_z": -4.0, "max_z": 4.0}
    reason = validate_camera(
        outside, actors, {"甲": 0}, ["甲"], ASPECT, original=camera, bounds=bounds,
    )
    assert reason and "地面范围外" in reason


def test_repair_falls_back_to_diagnostic_when_all_candidates_rejected():
    """全部候选被拒时保留原机位、只落 axis_crossing 诊断（绝不产出更差机位）。"""
    # 用一张把镜像落点整个包住的"墙"逼所有候选失败
    blocks = [{
        "name": "封死的大墙", "min_x": -20.0, "max_x": 20.0,
        "min_z": -20.0, "max_z": 20.0, "h": 4.0, "y": 0.0,
    }]
    results = repair_axis_sequence(_items(), aspect=ASPECT, stage_blocks=blocks)
    assert results[1]["changed"] is False
    assert results[1]["code"] == SHOT5
    assert results[1]["diagnostics"][0]["code"] == ThreeSceneAxisConstants.DIAG_CROSSING
    assert "自动修复被拒" in results[1]["diagnostics"][0]["message"]
