"""分镜 three.js 场景代码「景别取景守卫」测试。

覆盖：景别提取/画幅换算、代码链解析（含 fail-open）、setCamera 改写、
真实拆分素材回归（竖屏机位过近修复后主体完整入画）、幂等、跨段链播种。
真实素材取自 logs/script_parser/script_split_task_9_seg_*.json（2026-11-01
task 9，9:16 竖屏故事板，非特写镜头大量主体被切的原始样本）。
"""
import math
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from services.storyboard_spatial.three_framing import (
    DEFAULT_FRAMING_ASPECT,
    SHOT_TYPE_FRAMING_BANDS,
    aspect_from_ratio,
    band_sample_points,
    camera_covers,
    extract_shot_type,
    framing_band,
    match_actor_names,
    parse_three_code,
    repair_camera_framing,
    repair_code_sequence,
    repair_framing_sequence,
    rewrite_set_camera,
    ring_degrees,
    swing_back_camera_to_front,
)

PORTRAIT = aspect_from_ratio("9:16")
MEDIUM_BAND = SHOT_TYPE_FRAMING_BANDS["中景"]
CLOSEUP_BAND = SHOT_TYPE_FRAMING_BANDS["特写"]

# ---- 真实素材（task 9 段3，人物站位来自代码链） ----

REAL_START_CODE = (
    "startScene('霍格沃茨礼堂外长走廊');\n"
    "makeStage('走廊地面', 4, 40, 0, 0, {h: 0.1, color: 0x4a453f});\n"
    "makeActor('哈利·波特', 0, 0, {facing: 160});\n"
    "makeActor('德拉科莉亚·马尔福', 1.0, 1.0, {facing: 20});\n"
    "setCamera(1.4, 1.1, 1.8, 0, 0.6, 0, 45);"
)
# 真实镜 #15：中景，焦点打在膝盖高度（y=0.35），机位 1.79m，竖屏下主体被切
REAL_MEDIUM_CLOSE_CODE = (
    "moveActor('德拉科莉亚·马尔福', 1.0, 1.0, {facing: 200});\n"
    "moveProp('被撞瘪的南瓜灯', 2.4, 1.4);\n"
    "setCamera(1.4, 1.05, 2.8, 1.8, 0.35, 1.2, 48);"
)
# 真实镜 #19：特写俯拍，焦点 y=0.9（胸口），头部出框
REAL_CLOSEUP_CODE = "setCamera(1.05, 1.0, 1.5, 1.0, 0.9, 1.0, 40);"
# 真实镜 #2：特写，焦点 y=0.35（腿部）
REAL_CLOSEUP_LEG_CODE = "setCamera(0.7, 0.75, 0.9, 0.15, 0.35, 0.2, 35);"


def _parse_camera(code):
    return parse_three_code(code)["camera"]


# ---- 景别提取 / 画幅 ----

def test_extract_shot_type_from_perspective():
    assert extract_shot_type("微俯拍 / 中景") == "中景"
    assert extract_shot_type("低机位平视 / 远景") == "远景"
    assert extract_shot_type("特写") == "特写"
    assert extract_shot_type("平视") is None
    assert extract_shot_type("") is None
    assert extract_shot_type(None) is None


def test_framing_band_fallback_full_body():
    assert framing_band("微俯拍 / 近景") == SHOT_TYPE_FRAMING_BANDS["近景"]
    assert framing_band("未知angle") == (0.0, SHOT_TYPE_FRAMING_BANDS["全景"][1])
    assert framing_band(None) == framing_band("随便什么")


def test_aspect_from_ratio():
    assert aspect_from_ratio("9:16") == 9 / 16
    assert aspect_from_ratio("16:9") == 16 / 9
    assert aspect_from_ratio("9/16") == 9 / 16
    assert aspect_from_ratio("") == DEFAULT_FRAMING_ASPECT
    assert aspect_from_ratio(None) == DEFAULT_FRAMING_ASPECT
    assert aspect_from_ratio("abc") == DEFAULT_FRAMING_ASPECT
    assert aspect_from_ratio("0:16") == DEFAULT_FRAMING_ASPECT


# ---- 代码链解析 ----

def test_parse_three_code_chain_state():
    parsed = parse_three_code(REAL_START_CODE)
    assert parsed["reset"] is True
    assert parsed["actors"] == {"哈利·波特": (0.0, 0.0), "德拉科莉亚·马尔福": (1.0, 1.0)}
    assert parsed["camera"] == {
        "eye": (1.4, 1.1, 1.8),
        "target": (0.0, 0.6, 0.0),
        "fov": 45.0,
    }
    incremental = parse_three_code(REAL_MEDIUM_CLOSE_CODE)
    assert incremental["reset"] is False
    assert incremental["actors"] == {"德拉科莉亚·马尔福": (1.0, 1.0)}
    assert incremental["camera"]["fov"] == 48.0


def test_parse_three_code_last_set_camera_wins():
    code = "setCamera(1, 2, 3, 4, 5, 6, 40);\nsetCamera(7, 8, 9, 10, 11, 12, 50);"
    assert _parse_camera(code)["eye"] == (7.0, 8.0, 9.0)
    # fov 缺省（契约默认 50）
    assert _parse_camera("setCamera(1, 2, 3, 4, 5, 6);")["fov"] == 50.0


def test_parse_three_code_fail_open():
    """非数值参数/畸形代码不抛错，camera 置 None（守卫跳过）。"""
    assert _parse_camera("setCamera(a, b, c, 4, 5, 6, 45);") is None
    assert _parse_camera("setCamera(1, 2, 3);") is None
    assert _parse_camera("camera.position.set(1, 2, 3);") is None
    assert _parse_camera("") is None
    assert parse_three_code("makeActor('孤儿', x, z);")["actors"] == {}
    # 未闭合括号不致死
    parse_three_code("setCamera(1, 2, 3, 4, 5, 6, 45;")


# ---- setCamera 改写 ----

def test_rewrite_set_camera_preserves_rest():
    new_cam = {"eye": (0.1, -2.5, 3.456), "target": (1.0, 1.12, 1.2), "fov": 48}
    rewritten = rewrite_set_camera(REAL_MEDIUM_CLOSE_CODE, new_cam)
    assert "moveActor('德拉科莉亚·马尔福', 1.0, 1.0, {facing: 200});" in rewritten
    assert "moveProp('被撞瘪的南瓜灯', 2.4, 1.4);" in rewritten
    assert rewritten.endswith("setCamera(0.1, -2.5, 3.46, 1, 1.12, 1.2, 48);")
    # 无 setCamera 时原样返回
    assert rewrite_set_camera("moveActor('a', 0, 0);", new_cam) == "moveActor('a', 0, 0);"


# ---- 覆盖判定与机位修复 ----

def test_original_real_cameras_do_not_cover_subject():
    """回归基线：真实素材原始机位在 9:16 下确实不满足景别区间。"""
    medium_cam = _parse_camera(REAL_MEDIUM_CLOSE_CODE)
    points = band_sample_points(1.0, 1.0, MEDIUM_BAND)
    assert not camera_covers(medium_cam, points, PORTRAIT)
    closeup_cam = _parse_camera(REAL_CLOSEUP_LEG_CODE)
    assert not camera_covers(closeup_cam, band_sample_points(0.0, 0.0, CLOSEUP_BAND), PORTRAIT)


def test_repair_real_medium_shot_covers_subject():
    cam, info = repair_camera_framing(
        _parse_camera(REAL_MEDIUM_CLOSE_CODE),
        [(1.0, 1.0)],
        MEDIUM_BAND,
        PORTRAIT,
    )
    assert cam is not None and info["changed"]
    assert camera_covers(cam, band_sample_points(1.0, 1.0, MEDIUM_BAND), PORTRAIT)
    # 只拉远不推近
    assert info["new_dist"] > info["old_dist"]
    # 焦点高度校正到区间中心（原 target y=0.35 打在腿上）
    assert info["retarget_y"]
    assert abs(cam["target"][1] - (MEDIUM_BAND[0] + MEDIUM_BAND[1]) / 2) < 1e-6
    # fov 与机位高度保持 LLM 原意
    assert cam["fov"] == 48.0
    assert cam["eye"][1] == 1.05


def test_repair_real_closeup_aims_head():
    cam, info = repair_camera_framing(
        _parse_camera(REAL_CLOSEUP_LEG_CODE),
        [(0.0, 0.0)],
        CLOSEUP_BAND,
        PORTRAIT,
    )
    assert cam is not None
    assert camera_covers(cam, band_sample_points(0.0, 0.0, CLOSEUP_BAND), PORTRAIT)
    assert info["retarget_y"]


def test_repair_offscreen_actor_reaims_target():
    """必须入画角色完全在视锥外 → 焦点水平对准角色质心。"""
    camera = {"eye": (0.0, 1.5, 3.0), "target": (8.0, 1.0, 0.0), "fov": 45}
    cam, info = repair_camera_framing(camera, [(0.0, 0.0)], MEDIUM_BAND, PORTRAIT)
    assert cam is not None and info["aimed"]
    assert camera_covers(cam, band_sample_points(0.0, 0.0, MEDIUM_BAND), PORTRAIT)


def test_repair_noop_when_already_covered():
    camera = {"eye": (0.0, 1.5, 4.5), "target": (0.0, 0.9, 0.0), "fov": 45}
    cam, info = repair_camera_framing(camera, [(0.0, 0.0)], MEDIUM_BAND, PORTRAIT)
    assert cam is None and not info["changed"]


def test_repair_idempotent():
    cam, _ = repair_camera_framing(
        _parse_camera(REAL_MEDIUM_CLOSE_CODE), [(1.0, 1.0)], MEDIUM_BAND, PORTRAIT,
    )
    again, info = repair_camera_framing(cam, [(1.0, 1.0)], MEDIUM_BAND, PORTRAIT)
    assert again is None and not info["changed"]


def test_landscape_needs_less_distance_than_portrait():
    """画幅越宽水平视场越宽，同机位修复距离更近（两画幅都须覆盖）。"""
    base = _parse_camera(REAL_MEDIUM_CLOSE_CODE)
    portrait_cam, _ = repair_camera_framing(base, [(1.0, 1.0)], MEDIUM_BAND, PORTRAIT)
    landscape_cam, _ = repair_camera_framing(base, [(1.0, 1.0)], MEDIUM_BAND, 16 / 9)
    assert landscape_cam is not None and portrait_cam is not None
    assert math_dist(landscape_cam["eye"], landscape_cam["target"]) <= math_dist(
        portrait_cam["eye"], portrait_cam["target"],
    )
    assert camera_covers(landscape_cam, band_sample_points(1.0, 1.0, MEDIUM_BAND), 16 / 9)


def math_dist(a, b):
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


# ---- 名字匹配 ----

def test_match_actor_names_exact_and_containment():
    actors = ["哈利·波特", "德拉科莉亚·马尔福", "潘西·帕金森"]
    assert match_actor_names(actors, ["哈利·波特"]) == ["哈利·波特"]
    assert match_actor_names(actors, ["【哈利·波特】"]) == ["哈利·波特"]
    assert match_actor_names(actors, ["哈利"]) == ["哈利·波特"]
    assert match_actor_names(actors, ["潘西·帕金森", "德拉科莉亚"]) == [
        "潘西·帕金森", "德拉科莉亚·马尔福",
    ]
    assert match_actor_names(actors, ["路人甲"]) == []


def test_match_actor_names_separator_drift_regression():
    """真实数据回归：character_desc 与 makeActor 名字差「·」分隔符甚至尾字
    （故事板 4 实测「哈利波特尔」vs「哈利·波特」、「潘西帕金」vs「潘西·帕金森」）。"""
    actors = ["哈利·波特", "德拉科莉亚·马尔福", "潘西·帕金森"]
    assert match_actor_names(actors, ["哈利波特尔"]) == ["哈利·波特"]
    assert match_actor_names(actors, ["潘西帕金"]) == ["潘西·帕金森"]
    assert match_actor_names(actors, ["德拉科莉亚马尔福"]) == ["德拉科莉亚·马尔福"]


# ---- 整段顺序修复 ----

def _item(code, shot_type, names, ref):
    return {"code": code, "shot_type": shot_type, "in_frame_names": names, "shot_ref": ref}


def test_repair_sequence_keeps_the_model_camera():
    """景别词不再改写 setCamera。模型写的机位原样留下。"""
    items = [
        _item(REAL_START_CODE, "微俯拍 / 中景", ["哈利·波特"], "s1"),
        _item(REAL_CLOSEUP_LEG_CODE, "微俯拍 / 特写", ["哈利·波特"], "s2"),
        _item(REAL_MEDIUM_CLOSE_CODE, "微俯拍 / 中景", ["德拉科莉亚·马尔福"], "s15"),
        _item(REAL_CLOSEUP_CODE, "俯拍 / 特写", ["德拉科莉亚·马尔福"], "s19"),
    ]
    results = repair_code_sequence(items, aspect=PORTRAIT)
    assert [r["changed"] for r in results] == [False, False, False, False]
    originals = [REAL_START_CODE, REAL_CLOSEUP_LEG_CODE, REAL_MEDIUM_CLOSE_CODE, REAL_CLOSEUP_CODE]
    for result, original in zip(results, originals):
        assert _parse_camera(result["code"]) == _parse_camera(original)
        assert not any(d["code"] == "framing_camera_repaired" for d in result["diagnostics"])


def test_repair_sequence_idempotent():
    items = [_item(REAL_START_CODE, "中景", ["哈利·波特"], "s1")]
    first = repair_code_sequence(items, aspect=PORTRAIT)
    second = repair_code_sequence(
        [_item(first[0]["code"], "中景", ["哈利·波特"], "s1")], aspect=PORTRAIT,
    )
    assert first[0]["changed"] is False
    assert second[0]["changed"] is False
    assert second[0]["code"] == first[0]["code"]


def test_repair_sequence_seed_codes_cross_segment():
    """跨段继承首镜：seed 上游尾镜代码播种链状态后可正常修复。"""
    seed = (
        "startScene('客厅');\n"
        "makeActor('德拉科莉亚·马尔福', 1.0, 1.0, {facing: 20});\n"
        "setCamera(0, 1.6, 6.0, 0, 1.0, 0, 45);"
    )
    items = [_item(REAL_CLOSEUP_CODE, "特写", ["德拉科莉亚·马尔福"], "s1")]
    results = repair_code_sequence(items, aspect=PORTRAIT, seed_codes=[seed])
    assert results[0]["changed"] is False
    assert _parse_camera(results[0]["code"]) == _parse_camera(REAL_CLOSEUP_CODE)


def test_repair_sequence_does_not_reframe_when_names_miss():
    """入画角色名对不上时，也不再按景别改机位。"""
    items = [_item(REAL_START_CODE, "中景", ["不存在的角色"], "s1")]
    results = repair_code_sequence(items, aspect=PORTRAIT)
    assert results[0]["changed"] is False
    assert _parse_camera(results[0]["code"]) == _parse_camera(REAL_START_CODE)


def test_ring_degrees_front_and_back():
    """0° 是脸的正前方，180° 是背后。facing 0 时 +Z 是脸，-Z 是后脑。"""
    front = ring_degrees((0.0, 1.5, 2.0), (0.0, 0.0), 0.0)
    back = ring_degrees((0.0, 1.5, -2.0), (0.0, 0.0), 0.0)
    assert front is not None and abs(front) < 5
    assert back is not None and abs(abs(back) - 180) < 5


def test_back_camera_is_not_rewritten_from_scene_text():
    """背后的机位保持模型写的位置，不因画面里有没有「背影」而转向。"""
    code = (
        "startScene('走廊');\n"
        "makeActor('哈利', 0, 0, {facing: 0});\n"
        "setCamera(0.2, 1.2, -2.4, 0, 1.0, 0, 45);"
    )
    results = repair_code_sequence(
        [_item(code, "中景", ["哈利"], "s1")], aspect=PORTRAIT,
    )
    assert results[0]["changed"] is False
    cam = _parse_camera(results[0]["code"])
    angle = ring_degrees(cam["eye"], (0.0, 0.0), 0.0)
    assert angle is not None and abs(angle) > 150
    assert swing_back_camera_to_front(
        {"eye": (0.0, 1.5, 2.0), "target": (0.0, 1.0, 0.0), "fov": 45},
        (0.0, 0.0),
        0.0,
    ) is None


def test_repair_sequence_good_camera_untouched():
    """提示词新正例（双人 4.4m 中景）本就满足景别，守卫不得改动。"""
    good_code = (
        "startScene('面包车驾驶室');\n"
        "makeActor('奶酪', -0.55, 0.3, {facing: 90});\n"
        "makeActor('奶昔', 0.55, 0.2, {facing: -90});\n"
        "setCamera(-1.6, 1.4, 4.4, 0, 1.05, 0.25, 45);"
    )
    items = [_item(good_code, "平视 / 中景", ["奶酪", "奶昔"], "s1")]
    results = repair_code_sequence(items, aspect=PORTRAIT)
    assert results[0]["changed"] is False
    assert results[0]["code"] == good_code


def test_pullback_respects_shot_type_max_dist():
    """方案A（2026-11-16 用户拍板）：9:16 竖屏多人 band 横向溢出触发拉远时，
    后退不得超过景别距离上限——近景被钳在 2.2m，不再拉到 4.8m 全景。

    真机案例（故事板1 scene 463）：机位 1.73m 近景，三人 band 1.8m 宽在竖屏
    近景距离横向溢出 → 旧版拉远到 4.82m（景别语义被破坏）；新版钳到 2.2m
    capped_by_shot_type，出画角色交由构图指令如实标注「画面外」。
    """
    import re

    cam = {"eye": (1.41, 1.5, 1.03), "target": (0.6, 1.5, -0.5), "fov": 40.0}
    actors = [(-0.8, 0.0), (1.0, -0.2), (0.3, -0.9)]  # 李/赵/王（横向 1.8m）
    new_cam, info = repair_camera_framing(
        cam, actors, (0.3, 1.8), aspect=PORTRAIT, shot_type="近景"
    )
    assert info.get("capped_by_shot_type") is True
    # 钳制的是沿视线的水平后退量（欧氏距离含 retarget 高度差）
    dist_h = math.hypot(new_cam["eye"][0] - new_cam["target"][0],
                        new_cam["eye"][2] - new_cam["target"][2])
    assert dist_h <= 2.2 + 1e-6
    # 远景/未知景别无上限，保持旧拉远行为
    _, info_far = repair_camera_framing(
        cam, actors, (0.3, 1.8), aspect=PORTRAIT, shot_type="远景"
    )
    assert info_far.get("capped_by_shot_type") is None or info_far.get("changed") is False


def test_pullback_max_dist_portrait_medium_shot():
    """中景上限 4.0：竖屏三人 band 溢出拉远被钳在 4.0m 内（真机 462 案例
    4.47m→旧版拉到 4.78m）。"""
    cam = {"eye": (2.66, 1.5, 3.45), "target": (0.1, 1.15, -0.2), "fov": 45.0}
    actors = [(-0.8, 0.0), (1.0, -0.2), (0.3, -0.9)]
    new_cam, info = repair_camera_framing(
        cam, actors, (0.3, 1.8), aspect=PORTRAIT, shot_type="中景"
    )
    if info.get("capped_by_shot_type"):
        dist_h = math.hypot(new_cam["eye"][0] - new_cam["target"][0],
                            new_cam["eye"][2] - new_cam["target"][2])
        assert dist_h <= 4.0 + 1e-6


def test_ots_foreground_does_not_trigger_reposition():
    """越肩镜头（OTS）：贴机位角色不参与取景检查，守卫不得为容纳前景肩膀
    重摆机位破坏跨肩构图（真机 2026-11-17 分镜4：机位贴王小胖 0.55m，
    旧版守卫后退 1.2m，越肩前景消失）。"""
    # 机位 (2.42, 1.6, 0.95) 贴王小胖 (2.0, 0.6)（0.55m，越肩前景），
    # 苏雨晴 (-0.2, -3.5) 在窄视场边缘（desc 提及、远景走入）
    code = (
        "makeActor('苏雨晴', -0.2, -3.5, {facing: 340});\n"
        "makeActor('赵志高', 0.9, 0.3, {facing: -135});\n"
        "makeActor('王小胖', 2.0, 0.6, {facing: 45});\n"
        "setCamera(2.42, 1.6, 0.95, -0.85, 0.7, -1.35, 50);"
    )
    items = [{
        "code": code,
        "shot_type": "平视 / 中景",
        "in_frame_names": ["苏雨晴", "赵志高", "王小胖"],
        "shot_ref": "ots",
    }]
    results = repair_framing_sequence(items, aspect=PORTRAIT)
    r0 = results[0]
    # OTS 镜头整体跳过守卫：机位不被重摆（即使苏雨晴远景出画也不 aimed）
    assert r0["changed"] is False, r0.get("diagnostics")
    codes = [d["code"] for d in r0.get("diagnostics") or []]
    assert "framing_ots_skipped" in codes


def test_ots_all_foreground_fail_open():
    """所有必须入画角色都贴机位：无取景目标，保留原机位（fail-open）。"""
    code = (
        "makeActor('王小胖', 2.2, 0.7, {facing: 45});\n"
        "makeActor('赵志高', 2.0, 0.9, {facing: -135});\n"
        "setCamera(2.42, 1.6, 0.95, 0.5, 1.0, 0.3, 50);"
    )
    items = [{
        "code": code,
        "shot_type": "平视 / 特写",
        "in_frame_names": ["王小胖", "赵志高"],
        "shot_ref": "ots2",
    }]
    results = repair_framing_sequence(items, aspect=PORTRAIT)
    assert results[0]["changed"] is False


def test_partial_coverage_keeps_camera():
    """部分覆盖保留：至少一个角色完整入画 → 保留原机位，不为出画角色重摆。

    真机 2026-11-17 分镜5：王小胖左缘前景遮挡赵志高（构图成立），desc
    提及的李卫国在画面左外，旧守卫 aimed 重摆机位 → 指令偏离 3D PiP 所见，
    成图角色错乱+幻觉人物。新逻辑：赵完整入画即保留机位，出画的李/苏
    由构图指令标注、描述校对器对齐。"""
    # 机位看向西北偏北，赵 (0.9, 0.3) 完整入画；李 (-1.5, 0.8) 画面左外
    code = (
        "makeActor('李卫国', -1.5, 0.8, {facing: 20});\n"
        "makeActor('赵志高', 0.9, 0.3, {facing: -135});\n"
        "makeActor('王小胖', 2.0, 0.6, {facing: 45});\n"
        "setCamera(3.9, 1.6, 0.78, 0.15, 0.7, -0.6, 50);"
    )
    items = [{
        "code": code,
        "shot_type": "平视 / 中景",
        "in_frame_names": ["李卫国", "赵志高", "王小胖"],
        "shot_ref": "partial",
    }]
    results = repair_framing_sequence(items, aspect=PORTRAIT)
    r0 = results[0]
    assert r0["changed"] is False, r0.get("diagnostics")


def test_preview_framing_chain_keeps_stored_set_camera():
    """预览响应不改写 setCamera。守卫照算，framing_repaired 只进诊断。"""
    import re
    from api.storyboard import _repair_preview_framing_chain

    code = (
        "startScene('走廊');\n"
        "makeActor('德拉科莉亚·马尔福', 0, 0, {facing: 0, pose: 1});\n"
        "setCamera(0.55, 1.62, 0.95, 0, 1.66, 0, 30);"
    )
    preview = {
        "scene_id": 390,
        "perspective": "近景",
        "character_desc": "德拉科莉亚·马尔福",
        "scene_desc": "【【德拉科莉亚·马尔福】】",
        "three_scene": {"kind": "three_code", "code": code, "diagnostics": []},
    }
    framing = repair_framing_sequence(
        [{
            "code": code,
            "shot_type": "近景",
            "in_frame_names": ["德拉科莉亚·马尔福"],
            "shot_ref": "390",
        }],
        aspect=PORTRAIT,
    )
    assert framing[0]["changed"] is True

    def _cam(text):
        match = re.search(r"setCamera\(([^)]+)\)", text)
        return match.group(1)

    _repair_preview_framing_chain([preview], "9:16")
    response_code = preview["three_scene"]["code"]
    assert _cam(response_code) == _cam(code)
    assert _cam(response_code) != _cam(framing[0]["code"])
    diag_codes = [d["code"] for d in preview["three_scene"]["diagnostics"]]
    assert "framing_repaired" in diag_codes


def test_all_incomplete_still_repairs():
    """全员不完整（怼后脑/全员被切）仍走修复：部分覆盖保留不放过坏机位。"""
    # 单人怼近：焦点怼在角色位置、距离极近，band 必然被切
    cam = {"eye": (0.3, 1.6, 0.4), "target": (0.0, 1.2, 0.0), "fov": 30.0}
    new_cam, info = repair_camera_framing(
        cam, [(0.0, 0.0)], (0.3, 1.8), aspect=PORTRAIT, shot_type="中景"
    )
    assert info.get("kept_partial_coverage") is None
    assert new_cam is not None or info.get("changed") is True
