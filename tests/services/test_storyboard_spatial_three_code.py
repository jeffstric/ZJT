"""分镜 three.js 场景代码契约测试（LLM 直出 three.js 空间方案）。

覆盖：代码规范化、序列首镜判定、逐镜/整段校验诊断、API 预览载荷组装、
落库透传（build_storyboard_scenes_from_parsed_script → prompt_json）、
spatial handoff 携带上一镜代码。
"""
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from services.storyboard_spatial import (
    audit_three_scene_code,
    audit_three_scene_codes_for_shots,
    build_three_code_preview,
    extract_last_set_camera,
    is_sequence_start_code,
    normalize_three_scene_code,
)


FIRST_SHOT_CODE = (
    "startScene('面包车驾驶室');\n"
    "makeStage('车壳', 2.4, 1.5, 0, 0, {h: 1.6});\n"
    "makeActor('奶酪', -0.55, 0.3, {facing: 90});\n"
    "makeActor('奶昔', 0.55, 0.2, {facing: -90});\n"
    "setCamera(-1.8, 1.2, 0.5, 0, 0.9, 0, 55);"
)

INCREMENTAL_CODE = (
    "moveActor('奶酪', -1.2, 1.6, {facing: 180});\n"
    "setCamera(0, 1.6, 3.2, -0.8, 1.0, 1.2, 45);"
)


def test_normalize_strips_markdown_fences():
    wrapped = "```javascript\n" + FIRST_SHOT_CODE + "\n```"
    assert normalize_three_scene_code(wrapped) == FIRST_SHOT_CODE
    assert normalize_three_scene_code(None) == ""
    assert normalize_three_scene_code("   \n  ") == ""


def test_normalize_strips_single_line_fence():
    """单行围栏（无换行，如 LLM 输出 ```js code ```）不得残留开头围栏/语言标注。"""
    code = "setCamera(0, 1.2, 4.2, 0, 1.05, 0, 35);"
    assert normalize_three_scene_code(f"```js {code} ```") == code
    assert normalize_three_scene_code(f"```javascript {code}```") == code
    # 无语言标注、围栏后紧跟空格
    assert normalize_three_scene_code(f"``` {code} ```") == code
    # 空围栏块
    assert normalize_three_scene_code("```") == ""
    assert normalize_three_scene_code("```js") == ""
    # 未闭合围栏
    assert normalize_three_scene_code("```js\n" + code) == code


def test_normalize_single_line_fence_end_to_end_audit():
    """回归：单行围栏剥壳后须能通过整段代码链校验（修复前 audit 会通过
    但落库/前端执行被围栏污染）。"""
    shots = [{
        "shot_id": "s001",
        "three_scene_code": "```js " + FIRST_SHOT_CODE.replace("\n", " ") + " ```",
    }]
    issues = audit_three_scene_codes_for_shots(shots, first_shot_starts_sequence=True)
    assert issues == []
    assert normalize_three_scene_code(shots[0]["three_scene_code"]).startswith("startScene(")


def test_sequence_start_detection():
    assert is_sequence_start_code(FIRST_SHOT_CODE) is True
    assert is_sequence_start_code(INCREMENTAL_CODE) is False
    assert is_sequence_start_code("") is False


def test_audit_valid_first_shot_passes():
    assert audit_three_scene_code(FIRST_SHOT_CODE, is_first_shot=True) == []


def test_audit_valid_incremental_shot_passes():
    issues = audit_three_scene_code(
        INCREMENTAL_CODE, is_first_shot=False, previous_code=FIRST_SHOT_CODE,
    )
    assert issues == []


def test_audit_missing_code_is_error():
    issues = audit_three_scene_code("", is_first_shot=True)
    assert [i["code"] for i in issues] == ["three_code_missing"]
    assert issues[0]["severity"] == "error"


def test_audit_missing_camera_is_error():
    code = "moveActor('奶酪', -1.2, 1.6);"
    issues = audit_three_scene_code(code, is_first_shot=False)
    assert any(i["code"] == "three_code_camera_missing" and i["severity"] == "error"
               for i in issues)


def test_audit_first_shot_without_start_scene_is_error():
    code = (
        "makeStage('车壳', 2.4, 1.5, 0, 0, {h: 1.6});\n"
        "setCamera(-1.8, 1.2, 0.5, 0, 0.9, 0, 55);"
    )
    issues = audit_three_scene_code(code, is_first_shot=True)
    assert any(i["code"] == "three_code_scene_build_missing" for i in issues)


def test_audit_start_scene_without_build_is_error():
    code = "startScene('空场景');\nsetCamera(0, 1.5, 3, 0, 1, 0, 50);"
    issues = audit_three_scene_code(code, is_first_shot=True)
    assert any(i["code"] == "three_code_sequence_start_empty" for i in issues)


def test_chain_audit_marks_sequence_start_rollover():
    shots = [
        {"shot_id": "s001", "three_scene_code": FIRST_SHOT_CODE},
        {"shot_id": "s002", "three_scene_code": INCREMENTAL_CODE},
        # 场景切换：新序列首镜
        {"shot_id": "s003", "three_scene_code": FIRST_SHOT_CODE.replace("面包车", "天台")},
        {"shot_id": "s004", "three_scene_code": "setCamera(2, 1.4, 2, 0, 1, 0, 35);"},
    ]
    issues = audit_three_scene_codes_for_shots(shots, first_shot_starts_sequence=True)
    assert issues == []


def test_chain_audit_flags_incremental_chain_without_start():
    shots = [
        {"shot_id": "s001", "three_scene_code": INCREMENTAL_CODE},
        {"shot_id": "s002", "three_scene_code": INCREMENTAL_CODE},
    ]
    issues = audit_three_scene_codes_for_shots(shots, first_shot_starts_sequence=True)
    assert any(i["code"] == "three_code_scene_build_missing" and i["shot_ref"] == "s001"
               for i in issues)


def test_chain_audit_inherit_mode_allows_incremental_first_shot():
    shots = [{"shot_id": "s001", "three_scene_code": INCREMENTAL_CODE}]
    issues = audit_three_scene_codes_for_shots(shots, first_shot_starts_sequence=False)
    assert issues == []


def test_audit_prop_without_build_is_warning_not_error():
    code = (
        "startScene('走廊');\n"
        "makeActor('哈利', 0.3, 0.5);\n"
        "makeProp('魔杖', 0.75, 0.78, {y: 0.55});\n"
        "setCamera(0.9, 1.15, 3.0, 0.3, 0.8, 0.5, 45);"
    )
    issues = audit_three_scene_code(code, is_first_shot=True)
    assert [i["code"] for i in issues] == ["three_code_prop_build_missing"]
    assert issues[0]["severity"] == "warning"
    assert "魔杖" in issues[0]["message"]


def test_audit_prop_build_passes():
    code = (
        "startScene('走廊');\n"
        "makeActor('哈利', 0.3, 0.5);\n"
        "makeProp('糖果', 1.0, 17.5, {y: 0.5, build: function (group) {\n"
        "  group.add(new THREE.Mesh(new THREE.SphereGeometry(0.025, 10, 8), new THREE.MeshLambertMaterial({ color: 0xe85d4c })));\n"
        "}});\n"
        "setCamera(0.9, 1.15, 3.0, 0.3, 0.8, 0.5, 45);"
    )
    assert audit_three_scene_code(code, is_first_shot=True) == []


def test_audit_legacy_prop_shape_still_passes():
    code = (
        "startScene('走廊');\n"
        "makeActor('哈利', 0.3, 0.5);\n"
        "makeProp('南瓜灯', 0.45, 0.85, {y: 0.45, shape: 'sphere'});\n"
        "makeProp('魔杖', 0.75, 0.78, {y: 0.55, shape: 'rod', dir: 'z'});\n"
        "setCamera(0.9, 1.15, 3.0, 0.3, 0.8, 0.5, 45);"
    )
    assert audit_three_scene_code(code, is_first_shot=True) == []


def test_audit_unknown_prop_shape_is_warning():
    code = (
        "startScene('走廊');\n"
        "makeActor('哈利', 0.3, 0.5);\n"
        "makeProp('魔杖', 0.75, 0.78, {y: 0.55, shape: 'cone'});\n"
        "setCamera(0.9, 1.15, 3.0, 0.3, 0.8, 0.5, 45);"
    )
    issues = audit_three_scene_code(code, is_first_shot=True)
    assert [i["code"] for i in issues] == ["three_code_prop_shape_invalid"]
    assert issues[0]["severity"] == "warning"
    assert "cone" in issues[0]["message"]


def test_build_three_code_preview_payload():
    payload = build_three_code_preview("```js\n" + INCREMENTAL_CODE + "\n```")
    assert payload == {
        "kind": "three_code",
        "code": INCREMENTAL_CODE,
        "is_sequence_start": False,
        "diagnostics": [],
    }
    assert build_three_code_preview("") is None
    assert build_three_code_preview(None) is None
    assert build_three_code_preview(123) is None


def test_build_storyboard_scenes_passes_three_code_into_prompt_json():
    from api.storyboard import build_storyboard_scenes_from_parsed_script

    parsed = {
        "shot_groups": [{
            "group_id": "grp_001",
            "group_name": "开场",
            "shots": [{
                "shot_id": "s001",
                "shot_number": 1,
                "duration": 5.0,
                "characters_present": [],
                "three_scene_code": "```js\n" + FIRST_SHOT_CODE + "\n```",
            }],
        }],
    }
    scenes = build_storyboard_scenes_from_parsed_script(parsed)
    assert len(scenes) == 1
    assert scenes[0]["prompt"]["three_scene_code"] == FIRST_SHOT_CODE
    assert scenes[0]["prompt"]["three_scene_code_initial"] == FIRST_SHOT_CODE


def test_spatial_handoff_carries_upstream_three_code():
    from enterprise.services.script_split_quality.spatial_handoff import build_spatial_handoff

    upstream = {
        "shot_groups": [{
            "shots": [
                {"shot_id": "s001"},
                {"shot_id": "s002", "three_scene_code": INCREMENTAL_CODE,
                 "spatial_layout": {"camera_pose": {}}},
            ],
        }],
        "_spatial_final_state": {"entities": {}},
    }
    handoff = build_spatial_handoff(upstream, "seg_001")
    assert handoff["three_scene_code"] == INCREMENTAL_CODE
    assert handoff["source_shot_id"] == "s002"


def test_spatial_preview_endpoint_payload_prefers_three_code():
    from api.storyboard import _build_spatial_scene_preview

    scene = {
        "id": 7,
        "title": "分镜7",
        "sort_order": 7,
        "prompt_json": {
            "perspective": "平视 / 中景",
            "three_scene_code": FIRST_SHOT_CODE,
        },
    }
    payload = _build_spatial_scene_preview(scene)
    assert payload is not None
    assert payload["three_scene"]["kind"] == "three_code"
    assert payload["three_scene"]["is_sequence_start"] is True
    assert payload["three_scene"]["code"] == FIRST_SHOT_CODE
    assert payload["diagnostic_summary"] == {"errors": 0, "warnings": 0}


# ==================== extract_last_set_camera（空间参考图保鲜比对） ====================

def test_extract_last_set_camera_parses_eye_target_fov():
    camera = extract_last_set_camera(FIRST_SHOT_CODE)
    assert camera == {
        "eye": {"x": -1.8, "y": 1.2, "z": 0.5},
        "target": {"x": 0.0, "y": 0.9, "z": 0.0},
        "fov": 55,
    }


def test_extract_last_set_camera_takes_last_call_and_defaults_fov():
    camera = extract_last_set_camera(
        "setCamera(1, 2, 3, 0, 1, 0, 35);\n" + INCREMENTAL_CODE
    )
    # INCREMENTAL_CODE 的 setCamera(0, 1.6, 3.2, -0.8, 1.0, 1.2, 45) 在最后
    assert camera["eye"] == {"x": 0.0, "y": 1.6, "z": 3.2}
    assert camera["target"] == {"x": -0.8, "y": 1.0, "z": 1.2}
    assert camera["fov"] == 45

    no_fov = extract_last_set_camera("setCamera(1, 2, 3, 0, 1, 0);")
    assert no_fov["fov"] == 50


def test_extract_last_set_camera_returns_none_without_parseable_call():
    assert extract_last_set_camera("") is None
    assert extract_last_set_camera(None) is None
    # 非数字参数（表达式）无法字符串比对，返回 None 走「不可校验」口径
    assert extract_last_set_camera("setCamera(a, b, c, d, e, f);") is None
    # 直接操作 camera.position 的代码（无 setCamera）同样不可比对
    assert extract_last_set_camera("camera.position.set(1, 2, 3);") is None


def test_extract_last_set_camera_skips_markdown_fence_noise():
    wrapped = "```js\n" + INCREMENTAL_CODE + "\n```"
    assert extract_last_set_camera(wrapped) == extract_last_set_camera(INCREMENTAL_CODE)


def test_location_segment_starts_follows_read_side_rule():
    """段起点口径与读侧 _build_location_segment_map 逐条对齐。"""
    from services.storyboard_spatial.three_code import location_segment_starts

    codes = [
        "makeActor('甲', 0, 0);\nsetCamera(0, 1.5, 3, 0, 1, 0, 45);",  # 首镜
        "setCamera(1, 1.5, 3, 0, 1, 0, 45);",                          # 同段
        "setCamera(2, 1.5, 3, 0, 1, 0, 45);",                          # location 变更
        "setCamera(3, 1.5, 3, 0, 1, 0, 45);",                          # location 缺失：不切段
        "setCamera(4, 1.5, 3, 0, 1, 0, 45);",                          # 回到原 location：不切段
        "startScene('丙');\nmakeActor('乙', 0, 0);",                   # 显式 startScene
    ]
    starts = location_segment_starts([10, 10, 11, None, 11, 11], codes)
    assert starts == [True, False, True, False, False, True]


def test_location_segment_starts_treats_missing_code_as_boundary():
    """无代码镜是链边界：它自己不是段首，下一镜必须开新段。"""
    from services.storyboard_spatial.three_code import location_segment_starts

    codes = ["makeActor('甲', 0, 0);", "", "setCamera(0, 1.5, 3, 0, 1, 0, 45);"]
    assert location_segment_starts([10, 10, 10], codes) == [True, False, True]


def test_location_segment_starts_without_location_never_splits():
    """location 全缺失（存量/未资产化）时只按 startScene 与链边界切段。"""
    from services.storyboard_spatial.three_code import location_segment_starts

    codes = [FIRST_SHOT_CODE, INCREMENTAL_CODE, INCREMENTAL_CODE]
    assert location_segment_starts([None, None, None], codes) == [True, False, False]
    # location_ids 短于 codes：缺位按 None（不切段）
    assert location_segment_starts([10], codes) == [True, False, False]


def test_list_actor_calls_reports_api_and_name_in_order():
    from services.storyboard_spatial.three_code import list_actor_calls

    code = (
        "makeActor('李卫国', 1.29, 1.15, {facing: 0, pose: 1});\n"
        "moveActor('苏雨晴', 2, 1.15);\n"
        "setCamera(-0.74, 1.5, 4.52, 1.5, 1.12, 1.15, 45);"
    )
    assert list_actor_calls(code) == [
        {"api": "makeActor", "name": "李卫国"},
        {"api": "moveActor", "name": "苏雨晴"},
    ]
    assert list_actor_calls("") == []
    assert list_actor_calls(None) == []


# ---------------------------------------------------------------------------
# GLB 环境 loadEnv 确定性注入（2026-12-17 画布导演台「再次打开没有场景建模」
# 防复发）：GLB 绑定场景的房间环境唯一由序列首镜代码的 loadEnv 承载，拆分
# LLM 漏写时由 ensure_glb_load_env 在代码离开生成侧的边界统一补齐。
# ---------------------------------------------------------------------------

def test_ensure_glb_load_env_injects_after_start_scene():
    from services.storyboard_spatial.three_code import ensure_glb_load_env

    code = (
        "startScene('403室');\n"
        "makeActor('甲', 0, 0, {facing: 180});\n"
        "setCamera(0, 1.6, 3, 0, 1.4, 0, 50);"
    )
    out = ensure_glb_load_env(code, 'http://localhost:13018/upload/scene/glb/a.glb')
    lines = out.split('\n')
    assert lines[0] == "startScene('403室');"
    # 契约顺序：startScene 之后紧跟 loadEnv，其余代码原样保留
    assert lines[1] == "loadEnv('http://localhost:13018/upload/scene/glb/a.glb');"
    assert lines[2:] == code.split('\n')[1:]


def test_ensure_glb_load_env_prepends_without_start_scene():
    """段首写成纯增量（无 startScene）也补：置于代码首部（LLM 漏写形态）。"""
    from services.storyboard_spatial.three_code import ensure_glb_load_env

    code = "moveActor('甲', 1, 1);\nsetCamera(0, 1.5, 3, 0, 1, 0, 45);"
    out = ensure_glb_load_env(code, '/assets/env.glb')
    assert out == "loadEnv('/assets/env.glb');\n" + code


def test_ensure_glb_load_env_skips_when_already_present():
    from services.storyboard_spatial.three_code import ensure_glb_load_env

    code = "startScene('s');\nloadEnv('http://x/a.glb');\nsetCamera(0, 1.5, 3, 0, 1, 0, 45);"
    assert ensure_glb_load_env(code, 'http://y/b.glb') == code


def test_ensure_glb_load_env_skips_continuation():
    """续镜不注入：环境由段首 loadEnv 重放继承，重复注入会在 GLB 房间内双重加载。"""
    from services.storyboard_spatial.three_code import ensure_glb_load_env

    code = "moveActor('甲', 1, 1);\nsetCamera(0, 1.5, 3, 0, 1, 0, 45);"
    assert ensure_glb_load_env(code, 'http://x/a.glb', is_seq_start=False) == code


def test_ensure_glb_load_env_fail_open():
    from services.storyboard_spatial.three_code import ensure_glb_load_env

    code = "startScene('s');\nsetCamera(0, 1.5, 3, 0, 1, 0, 45);"
    # 无 GLB 绑定 / 空白 URL / 空代码 → 原样返回（仅规范化）
    assert ensure_glb_load_env(code, '') == code
    assert ensure_glb_load_env(code, '   ') == code
    assert ensure_glb_load_env('', 'http://x/a.glb') == ''
    assert ensure_glb_load_env(None, 'http://x/a.glb') == ''


def test_ensure_glb_load_env_idempotent():
    from services.storyboard_spatial.three_code import ensure_glb_load_env

    code = "startScene('s');\nmakeActor('甲', 0, 0);\nsetCamera(0, 1.5, 3, 0, 1, 0, 45);"
    once = ensure_glb_load_env(code, 'http://x/a.glb')
    assert ensure_glb_load_env(once, 'http://x/a.glb') == once


def test_refresh_load_env_urls_aligns_stale_baked_url():
    """烤死旧 GLB URL 对齐当前绑定（GLB 唯一权威 §30，2026-12-18 椅子不更新）。"""
    from services.storyboard_spatial.three_code import refresh_load_env_urls

    stale = "http://localhost:13018/upload/scene/glb/scene_glb_old111.glb"
    fresh = "http://localhost:13018/upload/scene/glb/scene_glb_new222.glb"
    code = (
        "startScene('s');\n"
        f"loadEnv('{stale}');\n"
        "makeActor('甲', 0, 0);\n"
        "setCamera(0, 1.5, 3, 0, 1, 0, 45);"
    )
    out = refresh_load_env_urls(code, fresh)
    assert f"loadEnv('{fresh}')" in out
    assert stale not in out
    # 幂等 + fail-open（空绑定原样）
    assert refresh_load_env_urls(out, fresh) == out
    assert refresh_load_env_urls(code, '') == code
    # 非 URL 实参（注册表场景名）不动
    named = "loadEnv('走廊');\nmakeActor('甲', 0, 0);"
    assert refresh_load_env_urls(named, fresh) == named
    # 双引号同口径且引号字符保留
    dq = 'loadEnv("http://x/old.glb");'
    assert refresh_load_env_urls(dq, fresh) == f'loadEnv("{fresh}");'
