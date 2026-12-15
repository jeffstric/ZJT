"""分镜 three.js 场景代码「景别取景守卫」测试。

覆盖：景别提取/画幅换算、代码链解析（含 fail-open）、setCamera 改写、
真实拆分素材回归（竖屏机位过近修复后主体完整入画）、幂等、跨段链播种、
机位后退限位（不穿墙）、入画口径统一（救援与主路径同尺，不再翻转）。
真实素材取自 logs/script_parser/script_split_task_9_seg_*.json（2026-11-01
task 9，9:16 竖屏故事板，非特写镜头大量主体被切的原始样本）。
"""
import math
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest


@pytest.fixture(autouse=True)
def _register_enterprise_spatial_provider(monkeypatch):
    """本模块经主仓编排层（api/storyboard、split_engine）触发商业修复链，
    统一注册真实 Provider 并放行许可证 gate（本地无许可证）。"""
    import enterprise.services.license.runtime as license_runtime_module

    monkeypatch.setattr(license_runtime_module, "require_commercial_license", lambda: None)
    # Provider.available 走 is_commercial_license_allowed（与 test_script_split_engine
    # 一致）：只放行 require_commercial_license 时，provider 门控用例本机必红。
    monkeypatch.setattr(license_runtime_module, "is_commercial_license_allowed", lambda: True)
    from services.storyboard_spatial.commercial_provider import (
        EnterpriseStoryboardSpatialProvider,
    )
    from services.storyboard_spatial import provider as spatial_provider_module

    monkeypatch.setattr(
        spatial_provider_module, "_provider", EnterpriseStoryboardSpatialProvider()
    )


from services.storyboard_spatial.three_code import parse_stage_blocks
from services.storyboard_spatial.three_framing import (
    DEFAULT_FRAMING_ASPECT,
    SHOT_TYPE_FRAMING_BANDS,
    aspect_from_ratio,
    extract_shot_type,
    framing_band,
    match_actor_names,
    parse_three_code,
    rewrite_set_camera,
    ring_degrees,
    swing_back_camera_to_front,
)
from services.storyboard_spatial.three_framing_repair import (
    FRAMING_OTS_EMBEDDED_DIST,
    FRAMING_OTS_NEAR_DIST,
    band_sample_points,
    camera_covers,
    covered_actor_count,
    ensure_camera_clear_of_stage,
    portrait_coframe_facts,
    portrait_coframe_hint,
    repair_camera_framing,
    repair_code_sequence,
    repair_framing_sequence,
    retreat_limit_dist,
    visible_actor_count,
    VISIBILITY_TORSO_Y,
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
    """全员贴机位 + 整镜 0 人可见躯干 → 进入救援（changed=True）。

    2026-11-21 预期翻转（scene_3d_world_binding_design.md §2.2/§4-5，原为
    fail-open changed=False）：「整镜 0 人可见」不变量优先于贴肩构图——
    夹具里两名角色距机位均 <0.8m 且躯干点 (y=1.1) 全部出画，旧 fail-open
    会落库空景（真机分镜5 教训）。取舍记录：宁破坏贴肩构图不出空景；
    部分贴肩但 ≥1 人躯干可见的镜仍走 OTS 豁免
    （test_ots_foreground_does_not_trigger_reposition 预期不变）。"""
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
    r0 = results[0]
    # 救援接管：机位被改写，且诊断是「0 人可见放宽后退」而非 OTS 跳过
    assert r0["changed"] is True, r0.get("diagnostics")
    codes = [d["code"] for d in r0.get("diagnostics") or []]
    assert "framing_visibility_relaxed" in codes
    assert "framing_ots_skipped" not in codes
    # 救援后至少一人完整入画（2026-11-25 统一口径：救援停止条件 = 
    # covered_actor_count ≥1，与主路径「部分覆盖保留」同一把尺）。紧景别只
    # 拍到头肩时躯干点 (y=1.1) 本来就在画框下方，「躯干可见」不再作不变量。
    new_cam = parse_three_code(r0["code"])["camera"]
    assert covered_actor_count(
        new_cam, [(2.2, 0.7), (2.0, 0.9)], CLOSEUP_BAND, PORTRAIT,
    ) >= 1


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


# ---- P0-B「整镜 0 人可见」救援（scene_3d_world_binding_design.md §2.2/§4） ----

def test_visible_actor_count_frustum_categorization():
    """visible_actor_count 口径单测：躯干点 (x,1.1,z) 单点、无余量
    （tan=tan(fov/2)，与前端 cameraSeesActors 同公式）、近深复用
    FRAMING_MIN_DEPTH。锥内 / 相机后方 / 横向外 / 纵深近。"""
    camera = {"eye": (0.0, 1.5, 4.0), "target": (0.0, 1.1, 0.0), "fov": 45}
    # 锥内：机位正前方 3m，窄视场中心
    assert visible_actor_count(camera, [(0.0, 1.0)], PORTRAIT) == 1
    # 相机后方（z 大于 eye z、视线朝 -z）
    assert visible_actor_count(camera, [(0.0, 5.0)], PORTRAIT) == 0
    # 横向出画：9:16 水平视场 tan_h≈0.233，3m 处横向容纳 ±0.7m，x=2 出画
    assert visible_actor_count(camera, [(2.0, 1.0)], PORTRAIT) == 0
    # 纵深近：躯干点深度 < FRAMING_MIN_DEPTH 判不可见（比前端略保守）
    back_cam = {"eye": (0.0, 1.5, 0.0), "target": (0.0, 1.1, 4.0), "fov": 45}
    assert visible_actor_count(back_cam, [(0.0, 0.04)], PORTRAIT) == 0
    # 混合计数
    assert visible_actor_count(
        camera, [(0.0, 1.0), (2.0, 1.0), (0.0, 5.0)], PORTRAIT,
    ) == 1


def test_visibility_rescue_relaxes_pullback_beyond_shot_type_cap():
    """分镜5 真实数字回归（设计 §4-2）：9:16+fov45 双人 (-0.15,0.1)/(2.0,1.0)
    相距 2.33m，中景档内「全员完整入画」几何无解；原始机位躯干全出画。
    旧守卫触顶 4.0m 停止 → 落库空景（真机 scene 796）；救援要求触顶后
    继续后退直到 ≥1 人躯干可见。"""
    code = (
        "makeActor('李卫国', -0.15, 0.1, {facing: 45});\n"
        "makeActor('王小胖', 2.0, 1.0, {facing: -135});\n"
        "setCamera(-0.6, 1.55, 2.6, 0.8, 1.3, 0.5, 45);"
    )
    positions = [(-0.15, 0.1), (2.0, 1.0)]
    cam0 = parse_three_code(code)["camera"]
    assert visible_actor_count(cam0, positions, PORTRAIT) == 0
    items = [{
        "code": code,
        "shot_type": "平视 / 中景",
        "in_frame_names": ["李卫国", "王小胖"],
        "shot_ref": "s796",
    }]
    r0 = repair_framing_sequence(items, aspect=PORTRAIT)[0]
    assert r0["changed"] is True
    codes = [d["code"] for d in r0.get("diagnostics") or []]
    assert "framing_visibility_relaxed" in codes
    new_cam = parse_three_code(r0["code"])["camera"]
    # 不变量本身：救援后至少一人躯干可见
    assert visible_actor_count(new_cam, positions, PORTRAIT) >= 1
    # 放宽后退越过中景上限（触顶后继续），新机位距焦点 > 4.0m
    assert math.dist(new_cam["eye"], new_cam["target"]) > 4.0


def test_ots_rescue_excludes_foreground_shoulders():
    """OTS + 其余角色全出画 → 救援（设计 §4-4）：贴肩者（前景肩膀）
    从 band 名单剔除、不参与 aimed 质心与 pose band，剩余角色走救援后退；
    OTS 跳过诊断不再出现（救援接管，宁破坏贴肩构图不出空景）。"""
    # 机位贴近王小胖（0.33m，躯干点在近深内不可见），赵志高横向出画
    code = (
        "makeActor('赵志高', 3.5, -3.5, {facing: 135});\n"
        "makeActor('王小胖', 2.2, 0.7, {facing: 45});\n"
        "setCamera(2.42, 1.6, 0.95, -1.0, 1.1, -1.8, 50);"
    )
    positions = [(3.5, -3.5), (2.2, 0.7)]
    cam0 = parse_three_code(code)["camera"]
    # 夹具自检：整镜 0 人可见（王小胖贴肩且不可见、赵志高出画）
    assert visible_actor_count(cam0, positions, PORTRAIT) == 0
    items = [{
        "code": code,
        "shot_type": "平视 / 中景",
        "in_frame_names": ["赵志高", "王小胖"],
        "shot_ref": "ots3",
    }]
    r0 = repair_framing_sequence(items, aspect=PORTRAIT)[0]
    assert r0["changed"] is True, r0.get("diagnostics")
    codes = [d["code"] for d in r0.get("diagnostics") or []]
    assert "framing_ots_skipped" not in codes
    new_cam = parse_three_code(r0["code"])["camera"]
    # 救援后有人躯干可见（aimed 对准幸存者质心即可见，无需放宽）
    assert visible_actor_count(new_cam, positions, PORTRAIT) >= 1


def test_rescue_failure_reports_error(monkeypatch):
    """救援后仍无角色完整入画 → error 诊断 framing_no_actor_in_frame（设计 §4-6）。

    2026-11-25 口径变更：救援停止条件从「躯干可见」改为「band 完整入画」
    （covered_actor_count），原夹具把 visible_actor_count 打成恒 0 已构造不出
    失败——这里改成把统一口径 covered_actor_count 打成恒 0，守住「未来口径
    再变时失败仍报 error」；真实几何下的失败（小房间贴墙近拍）另见
    test_rescue_reports_error_when_wall_blocks_retreat。"""
    # 修复策略层已拆至 three_framing_repair：打桩目标必须是实现模块本身，
    # 否则 repair_framing_sequence 读不到被替换的口径函数。
    import services.storyboard_spatial.three_framing_repair as tf

    monkeypatch.setattr(tf, "visible_actor_count", lambda *a, **k: 0)
    monkeypatch.setattr(tf, "covered_actor_count", lambda *a, **k: 0)
    code = (
        "makeActor('李卫国', 0.0, 0.5, {facing: 0});\n"
        "setCamera(0.0, 1.5, 4.0, 0.0, 1.2, 0.0, 45);"
    )
    items = [{
        "code": code,
        "shot_type": "平视 / 全景",
        "in_frame_names": ["李卫国"],
        "shot_ref": "f1",
    }]
    r0 = tf.repair_framing_sequence(items, aspect=PORTRAIT)[0]
    codes = [d["code"] for d in r0.get("diagnostics") or []]
    assert "framing_no_actor_in_frame" in codes
    failed = r0["diagnostics"][codes.index("framing_no_actor_in_frame")]
    assert failed["severity"] == "error"
    # error 诊断非普通修复诊断
    assert "framing_visibility_relaxed" not in codes


# ---- 2026-11-25 后退限位 + 入画口径统一（真机故事板18 分镜4/5） ----

# 保安更衣室真实布景（location 10 世界，去掉颜色）：地面 6×9，右墙在 x=-3。
# 真机事故：李卫国 (1.35,0.6) 在长凳旁、王小胖 (0.2,-3.6) 在门口，9:16 下
# 分居视轴 ±30°，「0 人可见救援」沿视线放宽后退不读墙，把机位推出右墙外
# 4.8 米、退到 9.47 米；同一镜又在「救援后退」与「过远推进」之间每跑一次
# 翻一次（9.30 ↔ 4.52 ↔ 9.47）。
CHANGING_ROOM_WORLD = (
    "startScene(\"保安更衣室\");\n"
    "makeStage('地面', 6.0, 9.0, 0, 0, {h: 0.05});\n"
    "makeStage('左墙', 0.2, 9.0, 3.0, 0, {h: 3.0});\n"
    "makeStage('右墙', 0.2, 9.0, -3.0, 0, {h: 3.0});\n"
    "makeStage('远墙', 6.0, 0.2, 0, 4.5, {h: 3.0});\n"
    "makeStage('近墙左段', 2.3, 0.2, 1.85, -4.5, {h: 3.0});\n"
    "makeStage('近墙右段', 2.3, 0.2, -1.85, -4.5, {h: 3.0});\n"
    "makeStage('储物柜A', 0.5, 1.8, 2.7, -3.2, {h: 2.0});\n"
    "makeStage('储物柜B', 0.5, 1.8, 2.7, -1.4, {h: 2.0});\n"
    "makeStage('长凳', 0.6, 2.6, 0.6, 1.2, {h: 0.45});\n"
    "makeStage('洗手台', 0.6, 0.5, -2.6, 3.6, {h: 0.85});\n"
    "makeStage('门楣', 1.4, 0.2, 0, -4.5, {h: 0.6, y: 2.4});\n"
)
SHOT5_LLM_CAMERA = (  # 任务77 seg_0002 镜 s002 大模型原稿：室内洗手台一侧
    "makeActor('李卫国', 1.35, 0.6, {facing: 180});\n"
    "makeActor('王小胖', 0.2, -3.6, {facing: 8});\n"
    "setCamera(-2.5, 1.6, 0.0, 0.6, 1.15, -1.2, 45);"
)
SHOT5_POSITIONS = [(1.35, 0.6), (0.2, -3.6)]


def _shot5_items(code, stage_blocks):
    return [{
        "code": code,
        "shot_type": "中景",
        "in_frame_names": ["李卫国", "王小胖"],
        "shot_ref": "s005",
        "stage_blocks": stage_blocks,
    }]


def _inside_changing_room(cam):
    return abs(cam["eye"][0]) < 3.0 and abs(cam["eye"][2]) < 4.5


def test_real_shot5_rescue_keeps_camera_inside_room():
    """真机回归：救援不再穿墙。两人在竖屏里同不了框 → 机位留在室内原位，
    焦点改对离原焦点最近的角色（原稿焦点 (0.6,-1.2) 离李卫国更近），
    诊断 framing_rescue_retargeted；不给布景体块时才退到墙外（对照）。"""
    cam0 = _parse_camera(SHOT5_LLM_CAMERA)
    assert visible_actor_count(cam0, SHOT5_POSITIONS, PORTRAIT) == 0  # 夹具自检
    blocks = parse_stage_blocks(CHANGING_ROOM_WORLD)
    r0 = repair_framing_sequence(
        _shot5_items(SHOT5_LLM_CAMERA, blocks), aspect=PORTRAIT,
    )[0]
    assert r0["changed"] is True
    cam = _parse_camera(r0["code"])
    # 机位没动（仍在室内），只是重新对焦
    assert _inside_changing_room(cam)
    assert abs(cam["eye"][0] - cam0["eye"][0]) < 0.01
    assert abs(cam["eye"][2] - cam0["eye"][2]) < 0.01
    assert math_dist(cam["target"], (1.35, cam["target"][1], 0.6)) < 0.01
    assert covered_actor_count(cam, SHOT5_POSITIONS, MEDIUM_BAND, PORTRAIT) >= 1
    diags = r0["diagnostics"]
    assert [d["code"] for d in diags] == ["framing_rescue_retargeted"]
    assert diags[0]["severity"] == "warning"
    assert "李卫国" in diags[0]["message"] and "王小胖 在画面外" in diags[0]["message"]
    assert "墙体" in diags[0]["message"]
    # 对照：拿不到布景体块（legacy 段）不限位——退到右墙外才是旧行为
    r_no_blocks = repair_framing_sequence(
        _shot5_items(SHOT5_LLM_CAMERA, []), aspect=PORTRAIT,
    )[0]
    assert not _inside_changing_room(_parse_camera(r_no_blocks["code"]))


def test_framing_guard_is_idempotent_on_real_shot5():
    """真机回归：守卫不再来回翻转。修复前同一输入每跑一次在
    「放宽后退 9 米」与「过远推进 4.5 米」之间翻一次；修复后第 2 轮起零改动。"""
    blocks = parse_stage_blocks(CHANGING_ROOM_WORLD)
    code = SHOT5_LLM_CAMERA
    first = repair_framing_sequence(_shot5_items(code, blocks), aspect=PORTRAIT)[0]
    code = first["code"]
    for _ in range(3):
        again = repair_framing_sequence(_shot5_items(code, blocks), aspect=PORTRAIT)[0]
        assert again["changed"] is False, again["diagnostics"]
        assert again["code"] == code
    assert _inside_changing_room(_parse_camera(code))


def test_retreat_limit_dist_wall_and_non_blocking_blocks():
    """后退限位：挡视线的体块（墙/高柜）给出入射距离 − 留距；地面、长凳、
    门楣不挡视线；射线不进任何体块 / 焦点自己在体块内 → None。"""
    blocks = parse_stage_blocks(CHANGING_ROOM_WORLD)
    clearance = 0.1
    # 焦点 (0.6,1.2) 朝 -X（右墙）后退：右墙内侧面 x=-2.9 → 3.5 − 留距
    limit = retreat_limit_dist((0.6, 1.2), (-1.0, 0.0), 1.6, 1.125, blocks)
    assert limit is not None and abs(limit - (3.5 - clearance)) < 1e-6
    # 朝 +Z（远墙内侧面 z=4.4）：4.4 − 1.2 = 3.2 → 再减留距
    limit = retreat_limit_dist((0.6, 1.2), (0.0, 1.0), 1.6, 1.125, blocks)
    assert limit is not None and abs(limit - (3.2 - clearance)) < 1e-6
    # 斜向朝储物柜A（x∈[2.45,2.95]，z∈[-4.1,-2.3]）：停在柜前而不是柜后
    limit = retreat_limit_dist((2.7, -1.0), (0.0, -1.0), 1.6, 1.125, blocks)
    assert limit is not None and abs(limit - (1.3 - clearance)) < 1e-6
    # 无体块 / 空表 → 不限制
    assert retreat_limit_dist((0.6, 1.2), (-1.0, 0.0), 1.6, 1.125, []) is None
    assert retreat_limit_dist((0.6, 1.2), (-1.0, 0.0), 1.6, 1.125, None) is None
    # 只有不挡视线的体块（地面 0.05 / 长凳 0.45 / 门楣底 2.4）→ 不限制
    low_blocks = [
        b for b in blocks
        if b["name"] in ("地面", "长凳", "洗手台", "门楣")
    ]
    assert retreat_limit_dist((0.6, 1.2), (-1.0, 0.0), 1.6, 1.125, low_blocks) is None
    # 焦点自己站在高柜范围里：该柜不产生限位（限位无意义），射线继续到右墙
    # （x=-2.9）：2.7 + 2.9 = 5.6 → 再减留距
    limit = retreat_limit_dist((2.7, -3.2), (-1.0, 0.0), 1.6, 1.125, blocks)
    assert limit is not None and abs(limit - (5.6 - clearance)) < 1e-6


def test_pullback_stops_at_wall_on_main_path():
    """主路径拉远同样到墙即停：4×3 小房间，角色正前方 1.2 米中景拍不全，
    要退到 1.57 米才装得下，但背后 1.4 米处就是墙——机位停在墙内侧 1.3 米
    （留距 0.1），不再退到墙外；不传布景体块（legacy 段）才退到 1.57 米
    穿出房间。"""
    shallow_room = parse_stage_blocks(
        "makeStage('地面', 4, 3, 0, 0, {h: 0.05});\n"
        "makeStage('左墙', 0.2, 3, 2, 0, {h: 3});\n"
        "makeStage('右墙', 0.2, 3, -2, 0, {h: 3});\n"
        "makeStage('远墙', 4, 0.2, 0, 1.5, {h: 3});\n"
        "makeStage('近墙', 4, 0.2, 0, -1.5, {h: 3});\n"
    )
    camera = {"eye": (0.0, 1.5, 1.2), "target": (0.0, 1.125, 0.0), "fov": 45}
    assert visible_actor_count(camera, [(0.0, 0.0)], PORTRAIT) == 1  # 走主路径
    limited, info = repair_camera_framing(
        camera, [(0.0, 0.0)], MEDIUM_BAND, PORTRAIT, shot_type="中景",
        stage_blocks=shallow_room,
    )
    assert limited is not None and info["wall_limited"] is True and info["capped"] is True
    # 是墙先到，不是中景上限 4.0
    assert "capped_by_shot_type" not in info
    assert abs(limited["eye"][2] - 1.3) < 1e-6
    assert limited["eye"][1] == 1.5
    # 对照：不传体块 → 退到 1.57 米，穿出房间（远墙 z∈[1.4,1.6]）
    free, info_free = repair_camera_framing(
        camera, [(0.0, 0.0)], MEDIUM_BAND, PORTRAIT, shot_type="中景",
    )
    assert free["eye"][2] > 1.4 and "wall_limited" not in info_free
    assert camera_covers(free, band_sample_points(0.0, 0.0, MEDIUM_BAND), PORTRAIT)
    # 诊断文案点明已退至墙体
    items = [{
        "code": "makeActor('李卫国', 0, 0, {facing: 0});\n"
                "setCamera(0, 1.5, 1.2, 0, 1.125, 0, 45);",
        "shot_type": "中景", "in_frame_names": ["李卫国"],
        "shot_ref": "s1", "stage_blocks": shallow_room,
    }]
    r0 = repair_framing_sequence(items, aspect=PORTRAIT)[0]
    assert [d["code"] for d in r0["diagnostics"]] == ["framing_repaired"]
    assert "（已退至墙体）" in r0["diagnostics"][0]["message"]


def test_rescue_reports_error_when_wall_blocks_retreat():
    """真几何下的救援失败：2×2 小房间，相机背贴近墙朝墙外拍，角色站在身后
    0.9 米处（整镜空景）。救援把焦点转回角色，但中景区间要 1.5 米以外才装
    得下，背后就是墙退无可退；重瞄到最近角色（还是他）也无解 → error 诊断
    framing_no_actor_in_frame，文案点明被墙挡住；机位不穿墙。"""
    tiny_room = parse_stage_blocks(
        "makeStage('地面', 2, 2, 0, 0, {h: 0.05});\n"
        "makeStage('左墙', 0.2, 2, 1, 0, {h: 3});\n"
        "makeStage('右墙', 0.2, 2, -1, 0, {h: 3});\n"
        "makeStage('远墙', 2, 0.2, 0, 1, {h: 3});\n"
        "makeStage('近墙', 2, 0.2, 0, -1, {h: 3});\n"
    )
    code = (
        "makeActor('李卫国', 0.0, 0.0, {facing: 180});\n"
        "setCamera(0.0, 1.6, -0.9, 0.0, 1.125, -2.0, 45);"
    )
    cam0 = _parse_camera(code)
    assert visible_actor_count(cam0, [(0.0, 0.0)], PORTRAIT) == 0  # 角色在相机身后
    items = [{
        "code": code, "shot_type": "中景", "in_frame_names": ["李卫国"],
        "shot_ref": "tiny", "stage_blocks": tiny_room,
    }]
    r0 = repair_framing_sequence(items, aspect=PORTRAIT)[0]
    assert r0["changed"] is True
    codes = [d["code"] for d in r0["diagnostics"]]
    # 穿墙纠正可能额外产生 camera_wall_clamped；救援失败 error 必须仍在
    error_diag = next(d for d in r0["diagnostics"]
                      if d["code"] == "framing_no_actor_in_frame")
    assert error_diag["severity"] == "error"
    assert "墙体" in error_diag["message"]
    cam = _parse_camera(r0["code"])
    # 机位留在墙内侧并与墙面留出安全距离（原 -0.9 贴墙面，守卫推到 -0.8）
    assert -0.9 < cam["eye"][2] <= -0.7
    assert abs(cam["target"][0]) < 1e-6 and abs(cam["target"][2]) < 1e-6


def test_tight_closeup_with_torso_below_frame_is_untouched():
    """统一口径的收益：只拍到头肩的紧特写（特写区间完整入画，躯干点在画框
    下方）不是空景——旧救援入口只看「躯干可见」，会把它拉远；现在原样保留。

    夹具：fov 30（竖屏半高 15°），机位与角色等高差 0.025 米、1.3 米处拍脸；
    躯干点 (y=1.1) 在视轴下方 21° 出画，特写区间 (1.35～1.8) 完整入画。
    """
    code = (
        "makeActor('李卫国', 0.0, 0.0, {facing: 0});\n"
        "setCamera(-1.3, 1.6, 0.0, 0.0, 1.575, 0.0, 30);"
    )
    cam0 = _parse_camera(code)
    assert visible_actor_count(cam0, [(0.0, 0.0)], PORTRAIT) == 0  # 躯干点在画框下方
    assert covered_actor_count(cam0, [(0.0, 0.0)], CLOSEUP_BAND, PORTRAIT) == 1
    items = [{
        "code": code, "shot_type": "特写", "in_frame_names": ["李卫国"],
        "shot_ref": "closeup", "stage_blocks": parse_stage_blocks(CHANGING_ROOM_WORLD),
    }]
    r0 = repair_framing_sequence(items, aspect=PORTRAIT)[0]
    assert r0["changed"] is False, r0["diagnostics"]
    assert r0["code"] == code


def test_push_in_never_drops_subjects_out_of_frame():
    """过远推进受完整入画保护：全员只在 1.12 放宽视锥内入画、再近一步就有人
    出画时，不推进（保留原机位）；仍有余量时照常推近到景别占比达标。"""
    # 两人 ±0.9 米，机位 5 米：中景占比 0.325 < 0.35 该推进；但 band 外缘
    # 1.25/5 = 0.25 落在真实视锥 (0.233) 之外、放宽视锥 (0.261) 之内
    wide = {"eye": (0.0, 1.125, 5.0), "target": (0.0, 1.125, 0.0), "fov": 45}
    blocked, info = repair_camera_framing(
        wide, [(-0.9, 0.0), (0.9, 0.0)], MEDIUM_BAND, PORTRAIT, shot_type="中景",
    )
    assert blocked is None and info["changed"] is False
    assert info["push_blocked"] is True and "pushed" not in info
    # 对照：两人 ±0.5 米时推进不受影响（一步到位 4.65 米，仍全员入画）
    roomy = {"eye": (0.0, 1.125, 5.0), "target": (0.0, 1.125, 0.0), "fov": 45}
    pushed, info_ok = repair_camera_framing(
        roomy, [(-0.5, 0.0), (0.5, 0.0)], MEDIUM_BAND, PORTRAIT, shot_type="中景",
    )
    assert pushed is not None and info_ok["pushed"] is True
    assert info_ok["new_dist"] < info_ok["old_dist"]
    points = [p for pos in ((-0.5, 0.0), (0.5, 0.0))
              for p in band_sample_points(pos[0], pos[1], MEDIUM_BAND)]
    assert camera_covers(pushed, points, PORTRAIT, margin=1.0)


def test_covered_actor_count_is_the_shared_yardstick():
    """统一口径：covered_actor_count = band 完整入画的角色数；≥1 即主路径的
    「部分覆盖保留」，也是救援的停止条件。"""
    # 一人完整入画、一人只在画缘（横向 2.4 米超出 3 米深度处的画框）
    camera = {"eye": (0.0, 1.125, 3.0), "target": (0.0, 1.125, 0.0), "fov": 45}
    assert covered_actor_count(camera, [(0.0, 0.0)], MEDIUM_BAND, PORTRAIT) == 1
    assert covered_actor_count(camera, [(0.0, 0.0), (2.4, 0.0)], MEDIUM_BAND, PORTRAIT) == 1
    assert covered_actor_count(camera, [(2.4, 0.0)], MEDIUM_BAND, PORTRAIT) == 0
    # 空表 / 相机退化不抛错
    assert covered_actor_count(camera, [], MEDIUM_BAND, PORTRAIT) == 0
    assert covered_actor_count(
        {"eye": (0.0, 1.0, 0.0), "target": (0.0, 1.0, 0.0), "fov": 45},
        [(0.0, 0.0)], MEDIUM_BAND, PORTRAIT,
    ) == 0


def test_portrait_coframe_hint_numbers_and_gating():
    """竖屏同框提示：数值与守卫常量同源；横屏 / 画幅未知不占提示词；
    空间回看变体不提拆镜。"""
    hint = portrait_coframe_hint(PORTRAIT, "9:16")
    assert "本故事板画幅 9:16（竖屏）" in hint
    assert "水平视野只有约 26°" in hint          # 2·atan(tan(22.5°)·0.5625)
    assert "画面宽度 ≈ 0.47 × 机位距离" in hint  # 2·tan(22.5°)·0.5625
    assert "中景 4 米处约 1.9 米宽" in hint      # SHOT_TYPE_MAX_DIST['中景']
    assert "距离差不超过 1 米" in hint
    assert "横向并排" in hint and "拆成两个单人镜" in hint
    review = portrait_coframe_hint(PORTRAIT, "9:16", staging_only=True)
    assert "只让画面描述里的主体一人入画" in review
    assert "拆成两个单人镜" not in review
    assert "墙" in review
    # 横屏 / 未知画幅：零开销
    assert portrait_coframe_hint(16 / 9, "16:9") == ""
    assert portrait_coframe_hint(None, "") == ""
    assert portrait_coframe_hint("abc", "") == ""
    assert portrait_coframe_facts(16 / 9) == ""


# ---- 镜头嵌入人物（OTS 豁免下限，2026-11-28 板23 分镜3） ----

def test_embedded_actor_is_pushed_off_the_lens():
    """角色贴在镜头正前方 0.21m 不再按前景肩膀跳过：推离到 OTS 带内前景位，
    机位不再原样落库「镜头怼进身体」（真机：王小胖 (0.55,-3.6)，机位
    (0.6,1.6,-3.8)，人偶占满 3D 截图、构图指令却标「画面外」）。"""
    code = (
        "makeActor('李卫国', 1.25, 1.2, {facing: 0, pose: 1});\n"
        "makeActor('王小胖', 0.55, -3.6, {facing: 0, pose: 1});\n"
        "setCamera(0.6, 1.6, -3.8, 0.6, 1.3, 4, 45);"
    )
    items = [{
        "code": code,
        "shot_type": "平视 / 中景",
        "in_frame_names": ["李卫国", "王小胖"],
        "shot_ref": "embedded",
    }]
    r0 = repair_framing_sequence(items, aspect=PORTRAIT)[0]
    assert r0["changed"] is True, r0.get("diagnostics")
    codes = [d["code"] for d in r0.get("diagnostics") or []]
    assert "framing_embedded_actor_pushed" in codes
    parsed = parse_three_code(r0["code"])
    eye = parsed["camera"]["eye"]
    wang = parsed["actors"]["王小胖"]
    dist = math.hypot(wang[0] - eye[0], wang[1] - eye[2])
    # 推离后落在 OTS 带内（≥ 嵌入下限、< 越肩阈值）→ 下一轮幂等跳过
    assert FRAMING_OTS_EMBEDDED_DIST <= dist < FRAMING_OTS_NEAR_DIST
    # 推离方向沿机位→角色原方向（略偏画面右缘），李卫国站位不动
    assert wang[0] < 0.6 and wang[1] > -3.6
    assert parsed["actors"]["李卫国"] == (1.25, 1.2)
    # 幂等：再跑一轮走 OTS 豁免，不再改动
    again = repair_framing_sequence([{**items[0], "code": r0["code"]}], aspect=PORTRAIT)
    assert again[0]["changed"] is False, again[0].get("diagnostics")
    again_codes = [d["code"] for d in again[0]["diagnostics"] or []]
    assert "framing_embedded_actor_pushed" not in again_codes
    assert "framing_ots_skipped" in again_codes


def test_embedded_on_axis_actor_is_nudged_to_frame_edge():
    """恰在视轴正中的嵌入角色：推离后仍在画面中央（会整体挡住画面）时，
    再横向挪到画缘（|x_norm| ≥ 0.65）成前景肩膀。"""
    code = (
        "makeActor('李卫国', 1.25, 1.2, {facing: 0, pose: 1});\n"
        "makeActor('王小胖', 0.6, -3.6, {facing: 0, pose: 1});\n"
        "setCamera(0.6, 1.6, -3.8, 0.6, 1.3, 4, 45);"
    )
    items = [{
        "code": code,
        "shot_type": "平视 / 中景",
        "in_frame_names": ["李卫国", "王小胖"],
        "shot_ref": "embedded-axis",
    }]
    r0 = repair_framing_sequence(items, aspect=PORTRAIT)[0]
    assert r0["changed"] is True, r0.get("diagnostics")
    parsed = parse_three_code(r0["code"])
    eye = parsed["camera"]["eye"]
    wang = parsed["actors"]["王小胖"]
    dist = math.hypot(wang[0] - eye[0], wang[1] - eye[2])
    assert FRAMING_OTS_EMBEDDED_DIST <= dist < FRAMING_OTS_NEAR_DIST
    # 竖屏水平半视场 tan_h 下 |x_norm| ≥ 画缘档（不再整体挡住画面）
    tan_h = math.tan(math.radians(45) / 2) * PORTRAIT
    x_norm = abs(wang[0] - eye[0]) / dist / tan_h
    assert x_norm >= 0.65


def test_stand_description_resets_inherited_sit_pose_and_frames_standing_band():
    """前镜坐姿 pose0.55 被本镜继承，但描述明确「站」→ 补 pose:1 并按站姿修机位。

    真机 2026-12-03 故事板3 分镜4/5：低焦点 0.62 被坐姿 band 误判合理，
    3D 截图只剩裁切半身。
    """
    items = [
        {
            "code": "moveActor('程婉', 1.5, 1.95, {facing: 0, pose: 0.55});\n"
                    "setCamera(2.0, 1.4, 0.5, 1.5, 0.8, 1.95, 45);",
            "shot_type": "近景", "in_frame_names": ["程婉"],
            "scene_text": "她坐在电脑椅上", "shot_ref": "sit",
        },
        {
            "code": "moveActor('程婉', 1.2, 2.0, {facing: 24});\n"
                    "setCamera(2.77, 1.55, 1.69, 1.2, 0.62, 2, 45);",
            "shot_type": "中景", "in_frame_names": ["程婉"],
            "scene_text": "程婉站在门框内侧，左手把便签按在墙面上", "shot_ref": "stand",
        },
    ]
    results = repair_framing_sequence(items, aspect=16 / 9)
    second = results[1]["code"]
    assert "pose: 1" in second
    # 改写最后一条 moveActor，而不是再插一条重复行
    assert second.count("moveActor('程婉'") == 1
    camera = parse_three_code(second)["camera"]
    assert camera["target"][1] >= 1.0
    assert any(d["code"] == "stance_pose_reset_to_stand" for d in results[1]["diagnostics"])


def test_sit_description_keeps_inherited_pose():
    """描述仍含「坐/蹲」时不得擅自站起，机位按坐姿 band 处理。"""
    items = [{
        "code": "moveActor('程婉', 1.5, 1.95, {facing: 0});\n"
                "setCamera(2.0, 1.4, 0.5, 1.5, 0.8, 1.95, 45);",
        "shot_type": "近景", "in_frame_names": ["程婉"],
        "scene_text": "程婉坐在椅子上写便签", "shot_ref": "sit",
    }]
    results = repair_framing_sequence(items, aspect=16 / 9, seed_codes=[
        "moveActor('程婉', 1.5, 1.95, {facing: 0, pose: 0.55});",
    ])
    assert "pose: 1" not in results[0]["code"]
    assert not any(d["code"] == "stance_pose_reset_to_stand"
                   for d in results[0]["diagnostics"])


def test_ensure_camera_clear_of_stage_pulls_through_wall_eye_back():
    """orbit 把 eye 写到门墙另一侧时，必须绕回可视线一侧（tuple/dict 均支持）。"""
    world = (
        "startScene('305门前');\n"
        "makeStage('门墙', 3.2, 0.2, 0, 6.4, {h: 2.8});\n"
        "makeStage('地面', 3.2, 5.2, 0, 3.8, {h: 0.02});"
    )
    blocks = parse_stage_blocks(world)
    camera = {
        "eye": {"x": 0.06, "y": 1.5, "z": 6.8},
        "target": {"x": -0.55, "y": 1.45, "z": 5.55},
        "fov": 40,
    }
    new_cam, note = ensure_camera_clear_of_stage(camera, blocks)
    assert note
    assert new_cam["eye"] != camera["eye"]
    # 新位置看向 target 的线段不再穿过门墙
    ex, ez = new_cam["eye"]["x"], new_cam["eye"]["z"]
    tx, tz = camera["target"]["x"], camera["target"]["z"]
    dx, dz = ex - tx, ez - tz
    dist = math.hypot(dx, dz)
    wall = retreat_limit_dist((tx, tz), (dx / dist, dz / dist), 1.5, 1.45, blocks)
    assert wall is None or dist <= wall + 1e-6


def test_ensure_camera_clear_of_stage_keeps_clear_camera():
    world = "startScene('x'); makeStage('远端墙', 3.2, 0.2, 0, 6.4, {h: 2.8});"
    blocks = parse_stage_blocks(world)
    camera = {"eye": (0.0, 1.5, 4.2), "target": (0.0, 1.45, 5.5), "fov": 45}
    new_cam, note = ensure_camera_clear_of_stage(camera, blocks)
    assert note == "" and new_cam["eye"] == (0.0, 1.5, 4.2)


# ---- repair_code_sequence changed 口径（2026-12-04 道具-only 修复丢失案） ----
# 道具重合偏移（collision_prop_relocated）只改代码、不出站位诊断，旧口径
# changed=False 但 code 已变——消费端（拆分/预览/转换）按 changed 决定采纳
# 与否，修复代码被静默丢弃。修复后：代码与输入不同即 changed=True。

_PROP_ONLY_CODE = (
    "startScene('客厅');\n"
    "makeActor('哈利·波特', 0, 0);\n"
    "moveProp('折皱纸条', 0.0, 0.0);\n"
    "setCamera(0, 1.5, 4.5, 0, 0.9, 0, 45);"
)


def _prop_pos(code, name="折皱纸条"):
    from services.storyboard_spatial.three_collision import parse_prop_positions
    return parse_prop_positions(code).get(name)


def test_prop_only_relocation_marks_changed():
    """道具-only 修复：道具与角色完全重合 → 自动偏移到身前，changed 必须为
    True（旧口径 False 会让消费端丢弃修复）。"""
    results = repair_code_sequence([{"code": _PROP_ONLY_CODE, "shot_ref": "1"}])
    assert results[0]["changed"] is True
    assert results[0]["code"] != _PROP_ONLY_CODE
    assert any(d["code"] == "collision_prop_relocated"
               for d in results[0]["diagnostics"])
    # 偏移到角色身前（actor(0,0) + (0.35, 0.12) 口径）
    assert _prop_pos(results[0]["code"]) == (0.35, 0.12)


def test_prop_only_relocation_idempotent():
    """道具-only 修复幂等：修复后的代码再跑一趟零改动、changed=False。"""
    first = repair_code_sequence([{"code": _PROP_ONLY_CODE, "shot_ref": "1"}])
    second = repair_code_sequence([{"code": first[0]["code"], "shot_ref": "1"}])
    assert second[0]["changed"] is False
    assert second[0]["code"] == first[0]["code"]


def test_preview_chain_applies_prop_only_relocation():
    """预览消费端回归：道具-only 修复后 changed=True，预览响应代码同步更新
    （旧口径 changed=False → 预览仍显示重合旧码）。"""
    from api.storyboard import _repair_preview_framing_chain

    preview = {
        "scene_id": 391,
        "perspective": "中景",
        "character_desc": "哈利·波特",
        "scene_desc": "【【哈利·波特】】",
        "three_scene": {"kind": "three_code", "code": _PROP_ONLY_CODE, "diagnostics": []},
    }
    _repair_preview_framing_chain([preview], "9:16")
    response_code = preview["three_scene"]["code"]
    assert response_code != _PROP_ONLY_CODE
    assert _prop_pos(response_code) == (0.35, 0.12)
    diag_codes = [d["code"] for d in preview["three_scene"]["diagnostics"]]
    assert "collision_prop_relocated" in diag_codes


def test_split_engine_applies_prop_only_relocation():
    """拆分消费端回归：发布终检 _repair_three_scene_framing 把道具-only
    修复写回 shot.three_scene_code（旧口径 changed=False → 落库丢修复）。"""
    from services.script_split_engine import _repair_three_scene_framing

    parsed = {
        "characters": [{"id": "char_001", "name": "哈利·波特"}],
        "shot_groups": [{
            "group_id": "grp_001",
            "shots": [{
                "shot_id": "s001",
                "shot_type": "中景",
                "characters_present": ["char_001"],
                "opening_frame_description": "【【哈利·波特】】站在客厅里",
                "three_scene_code": _PROP_ONLY_CODE,
            }],
        }],
    }
    repaired = _repair_three_scene_framing(
        parsed, {"segment_id": "发布终检", "three_code_aspect": PORTRAIT},
    )
    assert repaired == 1
    code = parsed["shot_groups"][0]["shots"][0]["three_scene_code"]
    assert code != _PROP_ONLY_CODE
    assert _prop_pos(code) == (0.35, 0.12)


def test_conversion_applies_prop_only_relocation():
    """转换消费端回归：故事板→工作流 _repair_scene_three_framing 把道具-only
    修复写回 prompt_json.three_scene_code（旧口径 changed=False → 转换丢修复）。"""
    from api.storyboard_conversion import _repair_scene_three_framing

    scene = {
        "id": 9001,
        "prompt_json": {
            "three_scene_code": _PROP_ONLY_CODE,
            "perspective": "中景",
            "character_desc": "哈利·波特",
            "scene_desc": "【【哈利·波特】】",
        },
    }
    repaired = _repair_scene_three_framing([scene], "9:16")
    assert repaired == 1
    code = scene["prompt_json"]["three_scene_code"]
    assert code != _PROP_ONLY_CODE
    assert _prop_pos(code) == (0.35, 0.12)
