"""3D 空间回看：实测坐标、坐标补丁，以及蹲姿贴地后的骨骼表。"""
import json
from pathlib import Path

from config.constant import ScriptSplitConstants
from services.storyboard_spatial.split_prompts import THREE_SCENE_CODE_REQUIREMENTS
from services.storyboard_spatial.three_framing import parse_three_code
from services.storyboard_spatial.three_space_review import (
    SPACE_REVIEW_SYSTEM,
    apply_review_response,
    build_space_digest,
    should_schedule_space_review,
    verify_frame_coverage,
)


ROOT = Path(__file__).resolve().parents[2]
# 真机 2026-11-18 第1集分镜1：描述三人中景，9:16 机位只框住王小胖。
LOBBY_SHOT = (
    "startScene('凌云大厦大堂');\n"
    "makeActor('李卫国', -1.5, 0, {facing: 60, pose: 1});\n"
    "makeActor('赵志高', 1.5, 1.5, {facing: -120, pose: 1});\n"
    "makeActor('王小胖', 1.5, -1.2, {facing: -60, pose: 1});\n"
    "setCamera(0.05, 1.6, 4.07, 0.5, 1.1, 0.1, 45);"
)
LOBBY_DESC = (
    "中景：【【李卫国】】握着扫帚扫地，【【赵志高】】叉腰呵斥，"
    "【【王小胖】】在旁紧张旁观。"
)


def _lobby_parsed():
    return {"shot_groups": [{"shots": [
        {
            "shot_number": 1,
            "shot_id": "s001",
            "opening_frame_description": LOBBY_DESC,
            "scene_detail": "",
            "three_scene_code": LOBBY_SHOT,
        },
    ]}]}
SHOT1 = """
startScene('走廊');
makeActor('哈利', 0, 0, {facing: 90, pose: 0.62});
makeProp('被踩瘪的南瓜灯', 0.42, 0.06, {id: 'prop_001', y: 0.45, build: function (group) {
  group.add(new THREE.Mesh(new THREE.SphereGeometry(0.11, 16, 12), new THREE.MeshLambertMaterial({ color: 0xc4692a })));
}});
makeProp('魔杖', 0.3, -0.04, {id: 'prop_002', y: 0.5, hold: '哈利', hand: 'right', aim: 'prop_001', build: function (group) {
  var mesh = new THREE.Mesh(new THREE.CylinderGeometry(0.012, 0.01, 0.34, 8), new THREE.MeshLambertMaterial({ color: 0x6b3f1d }));
  mesh.rotation.x = Math.PI / 2;
  group.add(mesh);
}});
setCamera(-1.9, 1.25, 1.5, 5.5, 0.75, 0, 50);
"""
SHOT2 = """
makeProp('包糖纸的糖果', 0.5, 0.14, {id: 'prop_003', y: 0.47, build: function (group) {
  group.add(new THREE.Mesh(new THREE.SphereGeometry(0.025, 10, 8), new THREE.MeshLambertMaterial({ color: 0xe85d4c })));
}});
setCamera(0.95, 0.95, 0.85, 0.42, 0.45, 0.05, 40);
"""


def _parsed():
    return {
        "shot_groups": [{
            "shots": [
                {"title": "分镜1", "scene_desc": "南瓜搁在膝上", "three_scene_code": SHOT1},
                {"title": "分镜2", "scene_desc": "特写膝上的南瓜", "three_scene_code": SHOT2},
            ],
        }],
    }


def test_crouch_digest_uses_planted_knee_not_a_fixed_lap_height():
    digest = build_space_digest(_parsed())
    # 坐标来自 mannequin_landmarks.json（2026-12-04 起为 Manny 实测，
    # 由 web/tests/spatial_mannequin_landmarks.test.js 生成）
    assert "左膝 (0.37, 0.47, -0.12)" in digest
    assert "左脚 (0.26, 0.08, -0.14)" in digest
    assert "头 (0.13, 1.21, 0)" in digest
    assert "prop_001" in digest
    assert "握在 哈利 的右手" in digest
    assert "坐标补丁不会移动手里的道具" in digest
    assert "蹲姿膝上 y≈0.45" not in THREE_SCENE_CODE_REQUIREMENTS


def test_review_moves_unheld_prop_and_keeps_its_build():
    response = """
    {"shots":[
      {"index": 0, "props": [{"id": "prop_001", "x": 0.34, "z": -0.02, "y": 0.56}]},
      {"index": 1, "props": [{"id": "prop_001", "y": 0.56}], "camera": {"eye": [0.9, 0.8, 0.6], "target": [0.34, 0.56, -0.02], "fov": 40}}
    ]}
    """
    updated = apply_review_response(_parsed(), response)
    shot1 = updated["shot_groups"][0]["shots"][0]["three_scene_code"]
    shot2 = updated["shot_groups"][0]["shots"][1]["three_scene_code"]
    assert "y: 0.56" in shot1
    assert "SphereGeometry(0.11, 16, 12)" in shot1
    assert "hold: '哈利'" in shot1
    assert "moveProp('prop_001', 0.42, 0.06, {y: 0.56});" in shot2
    assert "setCamera(0.9, 0.8, 0.6, 0.34, 0.56, -0.02, 40)" in shot2


def test_review_does_not_move_a_held_prop_and_keeps_the_draft_on_empty_json():
    original = _parsed()
    wand = '{"shots":[{"index":0,"props":[{"id":"prop_002","x":1,"z":1,"y":1}]}]}'
    updated = apply_review_response(original, wand)
    assert updated["shot_groups"][0]["shots"][0]["three_scene_code"] == SHOT1
    assert apply_review_response(original, "不是 json") is original
    assert apply_review_response(original, '{"shots":[]}') is original


def test_space_review_is_skipped_when_three_code_not_requested():
    """判定同源（three_code_gate 三态）：未要求 3D 代码时一律不排回看。

    2026-12-22 前只看 enable_three_scene_code，许可证失效/资产缺失/异步 3D
    接管时仍会为一个必然不存在的字段排一次回看。
    """
    parsed = _parsed()
    assert should_schedule_space_review(parsed, {}) is False
    assert should_schedule_space_review(parsed, {"enable_three_scene_code": False}) is False
    assert should_schedule_space_review(
        parsed, {"quality_mode": True, "enable_three_scene_code": False},
    ) is False
    assert ScriptSplitConstants.SPACE_REVIEW_TIMEOUT_SECONDS < (
        ScriptSplitConstants.WORKER_STEP_TIMEOUT_SECONDS
    )


def test_digest_reports_a_later_shot_repeating_an_earlier_camera():
    parsed = {"shot_groups": [{"shots": [
        {"scene_desc": "看进瓜嘴里", "three_scene_code": "setCamera(0.85, 0.72, 1.2, 0.06, 0.6, 0.5, 38);"},
        {"scene_desc": "右前方看人", "three_scene_code": "setCamera(1.55, 1.0, 1.75, 0, 0.8, 0.15, 45);"},
        {"scene_desc": "杖尖压在侧面凹痕", "three_scene_code": "setCamera(0.8, 0.7, 1.1, 0.1, 0.56, 0.5, 36);"},
    ]}]}
    digest = build_space_digest(parsed)
    assert "与上一镜（镜头 1）机位：眼睛相距 1.04 米，焦点相距 0.44 米" in digest
    assert "与更早的镜头 0：眼睛相距 0.11 米，焦点相距 0.06 米" in digest
    assert "即使机位与上一镜完全相同也要显式写出" not in THREE_SCENE_CODE_REQUIREMENTS
    assert "不到本镜拍摄距离的两成" in THREE_SCENE_CODE_REQUIREMENTS
    assert "镜头固定" in THREE_SCENE_CODE_REQUIREMENTS
    assert "不到本镜拍摄距离的两成" in SPACE_REVIEW_SYSTEM
    assert "不要套用记过的眼高" in SPACE_REVIEW_SYSTEM
    assert "拍脸或头部就靠近头" in SPACE_REVIEW_SYSTEM


def test_crouch_plants_feet_with_the_foot_bone():
    source = (ROOT / "web/js/storyboard/spatial_mannequin_glb.js").read_text(encoding="utf-8")
    assert "crouchedFootY - standingFootY" in source
    assert "蒙皮形变后 Box3 仍是站姿盒子" in source


def test_digest_reports_offscreen_actors_with_coverage_width():
    """入画实测：按画幅投影标出完全出画的角色和焦点处横向可视宽度（只报数）。"""
    digest = build_space_digest(_lobby_parsed(), aspect=9.0 / 16.0)
    assert "入画实测" in digest
    assert "李卫国 完全出画" in digest
    assert "赵志高 完全出画" in digest
    assert "王小胖 画面右侧" in digest
    assert "横向可视约 ±0.94 米" in digest


def test_digest_coverage_degrades_to_behind_camera_without_aspect():
    """未传画幅时只做相机后方判定：横向出画不报（与校对器退化语义一致）。"""
    digest = build_space_digest(_lobby_parsed())
    assert "完全出画" not in digest


def test_verify_frame_coverage_flags_conflicts_and_clears_after_patch():
    """复验：描述写进画面却被判出画的角色被标出；回看补丁收紧站位后清零。"""
    conflicts = verify_frame_coverage(_lobby_parsed(), aspect=9.0 / 16.0)
    assert len(conflicts) == 1
    assert conflicts[0]["shot_ref"] == "s001"
    assert conflicts[0]["conflicts"] == ["李卫国", "赵志高"]

    response = json.dumps({"shots": [{"index": 0, "actors": [
        {"name": "李卫国", "x": 0.0, "z": 0},
        {"name": "赵志高", "x": 0.5, "z": 0.8},
    ]}]}, ensure_ascii=False)
    updated = apply_review_response(_lobby_parsed(), response)
    assert verify_frame_coverage(updated, aspect=9.0 / 16.0) == []


def test_verify_frame_coverage_ignores_unmentioned_offscreen():
    """描述没写进画面的出画角色不算矛盾（画外交代是合法叙事）。"""
    parsed = _lobby_parsed()
    parsed["shot_groups"][0]["shots"][0]["opening_frame_description"] = (
        "中景：【【王小胖】】站在大堂一侧紧张旁观。"
    )
    assert verify_frame_coverage(parsed, aspect=9.0 / 16.0) == []


def test_review_system_prompt_covers_offscreen_guidance():
    assert "入画实测" in SPACE_REVIEW_SYSTEM
    assert "优先收紧站位" in SPACE_REVIEW_SYSTEM


# ---- 2026-11-25 竖屏同框事实 + 场景布景范围（真机故事板18 分镜4/5） ----

CHANGING_ROOM_WORLD = (
    "startScene(\"保安更衣室\");\n"
    "makeStage('地面', 6, 9, 0, 0, {h: 0.05});\n"
    "makeStage('右墙', 0.2, 9, -3, 0, {h: 3});\n"
)


def test_review_system_prompt_tells_how_to_tighten_staging():
    """收紧站位的具体做法 + 机位不得出场景范围；回看只能改坐标，不提拆镜。"""
    assert "相对机位横向并排" in SPACE_REVIEW_SYSTEM
    assert "不是把他往镜头跟前挪" in SPACE_REVIEW_SYSTEM
    assert "机位 eye 不得写出场景布景范围" in SPACE_REVIEW_SYSTEM
    assert "以它给的数字为准" in SPACE_REVIEW_SYSTEM
    assert "拆成两个单人镜" not in SPACE_REVIEW_SYSTEM


def test_digest_carries_portrait_coframe_facts_and_scene_bounds():
    """摘要头部带两条事实：竖屏同框数字（与取景守卫同源）+ 场景布景范围。
    真机 2026-11-25 故事板18：回看模型已算出「两人相距 4.7 米要同框得退到
    10 米」，但摘要里没有数字与墙的范围可依。"""
    worlds = [{"name": "保安更衣室", "world_code": CHANGING_ROOM_WORLD}]
    digest = build_space_digest(
        _lobby_parsed(), aspect=9.0 / 16.0, scene_worlds=worlds, ratio_text="9:16",
    )
    assert "本故事板画幅 9:16（竖屏） · 多人同框硬约束" in digest
    assert "画面宽度 ≈ 0.47 × 机位距离" in digest
    assert "只让画面描述里的主体一人入画" in digest
    assert "拆成两个单人镜" not in digest
    # 布景包围盒含墙厚：地面 x∈[-3,3] ∪ 右墙 x∈[-3.1,-2.9] → x∈[-3.1,3]
    assert "场景「保安更衣室」布景范围 x∈[-3.1, 3]、z∈[-4.5, 4.5]" in digest
    assert "机位 eye 和角色站位都必须落在这个范围内" in digest
    # 两条事实都在逐镜实测之前
    assert digest.index("多人同框硬约束") < digest.index("场景「保安更衣室」布景范围") < digest.index(
        "【镜头 0】"
    )


def test_digest_omits_coframe_facts_for_landscape_or_without_world():
    # 未传画幅（should_schedule_space_review 的调用形态）：两条事实都不写
    plain = build_space_digest(_lobby_parsed())
    assert "多人同框硬约束" not in plain and "布景范围 x∈" not in plain
    assert "完全出画" not in plain
    # 只有宽高比、没有画幅原文（旧任务配置）：同框数字照给，标签退化为「竖屏画幅」
    portrait = build_space_digest(_lobby_parsed(), aspect=9.0 / 16.0)
    assert "本故事板是竖屏画幅 · 多人同框硬约束" in portrait
    assert "布景范围 x∈" not in portrait
    # 横屏：同框不是问题，不写同框数字；场景范围照写
    worlds = [{"name": "保安更衣室", "world_code": CHANGING_ROOM_WORLD}]
    landscape = build_space_digest(
        _lobby_parsed(), aspect=16.0 / 9.0, scene_worlds=worlds, ratio_text="16:9",
    )
    assert "多人同框硬约束" not in landscape
    assert "场景「保安更衣室」布景范围 x∈" in landscape
    # 世界为空 / 解析不出体块 / 条目不是 dict：不写范围，不抛错
    empty_world = build_space_digest(
        _lobby_parsed(), aspect=9.0 / 16.0,
        scene_worlds=[{"name": "空场景", "world_code": ""}, "not-a-dict"], ratio_text="9:16",
    )
    assert "布景范围 x∈" not in empty_world and "多人同框硬约束" in empty_world


# ---- 回看补丁「镜头嵌入人物」拒收（2026-11-28 板23 分镜3） ----

def test_review_patch_rejects_actor_landed_on_lens():
    """把角色挪到镜头正前方 0.21m 的补丁被拒收（真机：回看把王小胖挪到
    镜头跟前，人偶占满 3D 截图），同补丁里的正常条目照常落地。"""
    parsed = _lobby_parsed()  # 机位 eye (0.05, 1.6, 4.07)，王小胖 (1.5, -1.2)
    text = json.dumps({"shots": [{
        "index": 0,
        "camera": {"eye": [0.05, 1.6, 4.07], "target": [0.5, 1.1, 0.1], "fov": 45},
        "actors": [
            {"name": "王小胖", "x": 0.05, "z": 3.86},   # 距机位 0.21m → 拒收
            {"name": "赵志高", "x": 1.2, "z": 1.0},     # 正常 → 落地
        ],
    }]})
    out = apply_review_response(parsed, text)
    code = out["shot_groups"][0]["shots"][0]["three_scene_code"]
    actors = parse_three_code(code)["actors"]
    assert actors["王小胖"] == (1.5, -1.2)   # 原站位保留
    assert actors["赵志高"] == (1.2, 1.0)    # 正常补丁已应用


def test_review_patch_rejects_camera_landed_on_actor():
    """机位补丁贴进角色身体（<0.35m）同样拒收：机位保留原值，角色补丁
    按原机位校验后照常落地。"""
    parsed = _lobby_parsed()  # 赵志高 (1.5, 1.5)
    text = json.dumps({"shots": [{
        "index": 0,
        "camera": {"eye": [1.4, 1.6, 1.4], "target": [0.5, 1.1, 0.1], "fov": 45},
        "actors": [{"name": "王小胖", "x": 2.0, "z": -1.5}],
    }]})
    out = apply_review_response(parsed, text)
    code = out["shot_groups"][0]["shots"][0]["three_scene_code"]
    camera = parse_three_code(code)["camera"]
    assert camera["eye"] == (0.05, 1.6, 4.07)          # 机位补丁被拒收
    actors = parse_three_code(code)["actors"]
    assert actors["王小胖"] == (2.0, -1.5)             # 角色补丁仍落地
