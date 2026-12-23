# -*- coding: utf-8 -*-
"""分镜成图「3D 一致性审查」独立模块（services/shot_conformity）测试。

不触真库、不调真 VL：模型行与 VL 链全部 monkeypatch。覆盖：
- parse_review：结论 JSON 容错解析 + 枚举归一 + 裁剪（纯函数）；
- plan_images / build_user_text：对照图顺序、图号、缺图提示（纯函数）；
- 指纹：代码/截图变化 → 指纹变化；无 3D 代码的镜不进结果；
- judge_review：多图装入顺序、单张参考图读失败只跳过、无 3D 截图追加降把握提示；
- review_shot_conformity：守卫短路、幂等（pending 存活 / 指纹未变）、指纹变化
  重审、force、判定失败落 error、busy 恢复旧结论不落 error、上传图无处落库；
- 只读查询：过期标记、审查中断；
- 落库只覆盖 shot_conformity 键（兄弟键保留）；
- 后台派发（队列 + 固定工作线程）fail-open；路由结构与手动审查接口。
"""
import ast
import asyncio
import json
import threading
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from config.constant import SpatialPromptConstants, StoryboardFeatureFlags
from services.storyboard_reference_prompt_service import hash_three_scene_code

try:
    from enterprise.services.license.errors import LicenseAccessDenied
    from services.shot_conformity.constants import ShotConformityConstants as C
    from services.shot_conformity.constants import ShotConformityPrompts as P
    from services.shot_conformity import api as api_mod
    from services.shot_conformity import inputs as inputs_mod
    from services.shot_conformity import judge as judge_mod
    from services.shot_conformity import service as svc
    from services.shot_conformity import store as store_mod
    from services.shot_conformity.inputs import ReviewInputs
    from services.shot_conformity.judge import (
        ReviewUnparsableError,
        build_user_text,
        judge_review,
        parse_review,
        plan_images,
    )
    from services.shot_conformity.service import (
        get_generation_inputs,
        get_shot_conformity,
        list_storyboard_conformity,
        review_shot_conformity,
        spawn_shot_conformity_review,
    )
    from services.shot_conformity.store import EXTRA_KEY
except ModuleNotFoundError as exc:
    # CI 测试镜像不含 enterprise 包（社区仓 .gitignore 忽略该目录），而
    # services/shot_conformity/__init__ → api.py 模块级 import 了它：缺包时上面
    # 整组 import 都会 ModuleNotFoundError，unittest loader 把整模块记成
    # _FailedTest（2026-12-15 CI 实测）。缺包时占位为 None 并整模块 skip（见下方
    # pytestmark）；只兜「顶层 enterprise 缺失」，enterprise 存在但子模块/符号
    # 缺失仍照常抛出，避免掩盖真实回归。
    if exc.name != "enterprise":
        raise
    LicenseAccessDenied = C = P = api_mod = inputs_mod = judge_mod = svc = store_mod = None
    ReviewInputs = ReviewUnparsableError = build_user_text = judge_review = None
    parse_review = plan_images = EXTRA_KEY = None
    get_generation_inputs = get_shot_conformity = list_storyboard_conformity = None
    review_shot_conformity = spawn_shot_conformity_review = None

_HAS_ENTERPRISE = LicenseAccessDenied is not None
pytestmark = pytest.mark.skipif(
    not _HAS_ENTERPRISE, reason="需要 enterprise 包（CI 测试镜像未提供）"
)

VALID = {
    "verdict": "fail",
    "summary": "成图多画了一个人",
    "confidence": "high",
    "observations": {"shot_image": "画面里有两个人", "three_ref": "截图里只有一个人偶"},
    "issues": [{
        "dimension": "actor_identity", "severity": "major",
        "expected": "只有王小胖", "actual": "出现两个人", "evidence": "图1 对比 图2",
    }],
}

FLAWED = {
    "verdict": "flawed",
    "summary": "整体空间关系一致，头脸朝向细节存疑",
    "confidence": "medium",
    "observations": {"shot_image": "人物略微侧头", "three_ref": "人偶颈部细节无法确认"},
    "issues": [{
        "dimension": "actor_position", "severity": "minor",
        "expected": "整体朝向一致", "actual": "头脸角度略有偏差",
        "evidence": "灰盒人偶无法提供颈部细节真源",
    }],
}


import pytest


@pytest.fixture(autouse=True)
def _register_enterprise_spatial_provider(monkeypatch):
    """商业链路用例统一注册真实 Provider 并放行许可证 gate（本地无许可证）。"""
    import enterprise.services.license.runtime as license_runtime_module

    monkeypatch.setattr(license_runtime_module, "require_commercial_license", lambda: None)
    from services.storyboard_spatial.commercial_provider import (
        EnterpriseStoryboardSpatialProvider,
    )
    from services.storyboard_spatial import provider as spatial_provider_module

    monkeypatch.setattr(
        spatial_provider_module, "_provider", EnterpriseStoryboardSpatialProvider()
    )


def _now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _inputs(**overrides):
    base = dict(
        scene_id=1, shot_url="http://x/shot.png", three_ref_url="http://x/three.png",
        scene_url="http://x/scene.png", scene_label="场景：更衣室",
        actor_refs=[{"name": "王小胖", "url": "http://x/a.png"}, {"name": "李卫国", "url": "http://x/b.png"}],
        top_view_url="", perspective="中景", character_desc="王小胖、李卫国",
        scene_desc="王小胖站在储物柜前", composition_directive="【构图指令】机位距焦点约 2.0 米",
        fingerprint="fp-1",
    )
    base.update(overrides)
    return ReviewInputs(**base)


# ==================== parse_review ====================

def test_parse_review_plain_json():
    out = parse_review(json.dumps(VALID, ensure_ascii=False))
    assert out["verdict"] == "fail"
    assert out["summary"] == "成图多画了一个人"
    assert out["confidence"] == "high"
    assert out["observations"]["shot_image"] == "画面里有两个人"
    assert out["issues"] == [VALID["issues"][0]]


def test_parse_review_tolerates_fence_and_noise():
    fenced = "```json\n" + json.dumps(VALID, ensure_ascii=False) + "\n```"
    assert parse_review(fenced)["verdict"] == "fail"
    noisy = "审查如下：" + json.dumps(VALID, ensure_ascii=False) + " 以上。"
    assert parse_review(noisy)["verdict"] == "fail"


def test_parse_review_pass_without_issues():
    out = parse_review('{"verdict":"pass","summary":"一致","issues":[]}')
    assert out["verdict"] == "pass"
    assert out["issues"] == []
    # 缺省枚举归一到安全值，不由代码推断
    assert out["confidence"] == "medium"
    assert out["observations"] == {"shot_image": "", "three_ref": ""}


def test_parse_review_accepts_flawed_with_minor_issue():
    out = parse_review(json.dumps(FLAWED, ensure_ascii=False))
    assert out["verdict"] == "flawed"
    assert out["summary"] == FLAWED["summary"]
    assert out["issues"] == FLAWED["issues"]


def test_prompt_contract_separates_minor_flaws_from_clear_mismatch():
    assert '"verdict": "pass 或 flawed 或 fail"' in P.OUTPUT_SCHEMA
    assert "只有 minor 时不得给 pass 或 fail" in P.OUTPUT_SCHEMA
    for rule in (
        "透视、纵深与遮挡",       # 不把「前方」机械等同于画面正前方
        "相机在哪里", "镜头朝哪里",  # 机位位置与拍摄方向分别找证据
        "脖子前伸", "头颈比例",      # 人偶不能提供这些细节真源
        "证据不足、无法可靠判断",   # 存疑落入 flawed，不猜成 fail
    ):
        assert rule in P.SYSTEM_PROMPT


def test_prompt_contract_covers_floating_and_camera_offset():
    """缺陷强化：审查必须逐项核对画面排位、脚底落地（防悬浮）与两类机位偏移。"""
    for rule in (
        "逐人核对",               # 每人画面排位与文字事实对齐
        "脚底与地面/家具",         # 落地检查看脚底接触，不得悬浮
        "机位被场景图带偏",        # 视角被场景参考图带跑
        "左右排布整体镜像",        # 机位绕轴偏移的系统性证据
    ):
        assert rule in P.SYSTEM_PROMPT


def test_prompt_contract_cross_validated_contradiction_is_major():
    """305室内 分镜2 误判案（2026-12-01）：文字事实与场景图相互印证、成图却直接
    矛盾（方位颠倒/对调）属证据明确的 major，必须判 fail；缺 3D 截图不豁免。"""
    for rule in (
        "相互印证",               # severity 定义承认交叉印证为明确证据
        "方位颠倒或对调",          # 规则4：颠倒/对调不是「字面差异」
        "不属猜报",               # 三档结论：交叉印证的矛盾不属猜报
    ):
        assert rule in P.SYSTEM_PROMPT
    for rule in (
        "相互印证",               # 缺截图时交叉印证的矛盾仍可判 major
        "不豁免",
    ):
        assert rule in P.NO_THREE_REF_NOTE


@pytest.mark.parametrize("content", [
    "", None, "看不出什么", '{"verdict":"maybe"}', "[]", '{"verdict":"pass"',
])
def test_parse_review_unparsable_returns_none(content):
    # 无法解析 → None（调用方记 error），绝不由代码补一个 verdict
    assert parse_review(content) is None


def test_parse_review_accepts_uppercase_verdict_with_trailing_noise():
    # verdict 大小写不敏感；花括号提取后是合法 JSON 即可
    assert parse_review('{"verdict":"PASS"} trailing')["verdict"] == "pass"


def test_parse_review_normalizes_enums_and_clips():
    raw = {
        "verdict": "Pass",
        "summary": "x" * (C.MAX_TEXT_CHARS + 50),
        "confidence": "very_sure",
        "observations": "not a dict",
        "issues": [
            {"dimension": "who_knows", "severity": "huge", "expected": "e", "actual": "a", "evidence": "v"},
            "garbage",
        ] * 20,
    }
    out = parse_review(json.dumps(raw))
    assert out["verdict"] == "pass"
    assert len(out["summary"]) == C.MAX_TEXT_CHARS
    assert out["confidence"] == "medium"
    assert out["observations"] == {"shot_image": "", "three_ref": ""}
    assert len(out["issues"]) == C.MAX_ISSUES
    assert all(i["dimension"] == "other" and i["severity"] == "minor" for i in out["issues"])


# ==================== 图片计划与用户消息（纯函数）====================

def test_plan_images_order():
    plan = plan_images(_inputs(top_view_url="http://x/top.png"))
    assert [entry["key"] for entry in plan] == ["three_ref", "scene", "actor", "actor", "top_view"]
    bare = plan_images(_inputs(three_ref_url="", actor_refs=[], top_view_url=""))
    assert [entry["key"] for entry in bare] == ["scene"]


def test_build_user_text_lists_loaded_images_from_number_two():
    plan = plan_images(_inputs())
    text = build_user_text(_inputs(), plan)
    assert "图2：本镜 3D 机位截图" in text
    assert "图3：场景图——场景：更衣室" in text
    assert "图4：角色「王小胖」的参考图" in text
    assert "图5：角色「李卫国」的参考图" in text
    assert "【构图指令】机位距焦点约 2.0 米" in text
    assert "王小胖站在储物柜前" in text
    assert P.LINE_NO_THREE_REF not in text and P.LINE_NO_ACTOR_REF not in text


def test_build_user_text_notes_missing_refs():
    text = build_user_text(_inputs(), plan_images(_inputs())[1:])   # 3D 截图没装上
    assert P.LINE_NO_THREE_REF in text
    assert "图2：场景图——场景：更衣室" in text   # 图号顺延
    text = build_user_text(_inputs(), [])
    assert P.LINE_NO_THREE_REF in text and P.LINE_NO_ACTOR_REF in text
    assert "图2" not in text      # 没有任何对照图装入


# ==================== 指纹 ====================

def test_space_fingerprint_changes_with_code_and_shot():
    base = inputs_mod.space_fingerprint(["world()", "moveActor('A',1,2)"], "setCamera(0,1.6,3,0,1,0)", "/upload/t.png")
    same = inputs_mod.space_fingerprint(["world()", "moveActor('A',1,2)"], "setCamera(0,1.6,3,0,1,0)", "/upload/t.png")
    assert base == same
    # 前序镜的站位变了
    assert base != inputs_mod.space_fingerprint(["world()", "moveActor('A',2,2)"], "setCamera(0,1.6,3,0,1,0)", "/upload/t.png")
    # 布景世界变了
    assert base != inputs_mod.space_fingerprint(["world2()", "moveActor('A',1,2)"], "setCamera(0,1.6,3,0,1,0)", "/upload/t.png")
    # 本镜机位变了（本镜代码不在合成链里，必须单独计入——首轮测试抓出的漏项）
    assert base != inputs_mod.space_fingerprint(["world()", "moveActor('A',1,2)"], "setCamera(0,1.6,5,0,1,0)", "/upload/t.png")
    # 3D 截图重拍了
    assert base != inputs_mod.space_fingerprint(["world()", "moveActor('A',1,2)"], "setCamera(0,1.6,3,0,1,0)", "/upload/t2.png")


def test_scene_fingerprints_skips_scenes_without_code(monkeypatch):
    monkeypatch.setattr(
        inputs_mod, "_compose_location_chain_for_scene",
        lambda scene, prompt, sort, rows: [f"code-{scene['id']}"],
    )
    rows = [
        {"id": 2, "sort_order": 2, "prompt_json": {"three_scene_code": "a()", "three_shot_ref_image": ""}},
        {"id": 1, "sort_order": 1, "prompt_json": {"three_scene_code": "b()", "three_shot_ref_image": ""}},
        {"id": 3, "sort_order": 3, "prompt_json": {"three_scene_code": ""}},
        {"id": 4, "sort_order": 4, "prompt_json": "{}"},   # JSON 字符串形态
    ]
    out = inputs_mod.scene_fingerprints(rows)
    assert set(out) == {1, 2}
    assert out[1] != out[2]


def test_build_review_inputs_uses_shot_actor_visibility(monkeypatch):
    """审查文字事实与生图同源：后端颜色表写色、实测出画角色不进颜色身份行。"""
    class _Cli:
        def scene_context(self, scene_id):
            return {
                "reference_image_items": [],
                "actor_colors_hash": "map-h1",
                "actor_prompt_colors": {"李卫国": "蓝色", "王小胖": "橙色"},
            }

    monkeypatch.setattr(inputs_mod, "StoryboardAgentCliService", lambda: _Cli())
    monkeypatch.setattr(inputs_mod, "build_shot_top_view_item", lambda prompt: None)
    code = (
        "startScene('保安更衣室');\n"
        "makeActor('李卫国', 0.15, -0.45, {facing: 0, pose: 1});\n"
        "makeActor('王小胖', 0.0, -2.0, {facing: 0, pose: 1});\n"
        "setCamera(1.2, 1.6, 0.5, 0.1, 1.5, -2.0, 45);"
    )
    prompt = {
        "three_scene_code": code,
        "three_shot_ref_image": "/upload/three.png",
        "three_shot_ref_capture_ver": SpatialPromptConstants.THREE_SHOT_CAPTURE_VER,
        "three_shot_ref_code_hash": hash_three_scene_code(code),
        "three_shot_ref_actor_color_hash": "map-h1",
        "three_shot_actor_visibility": {
            "camera": {
                "eye": {"x": 1.2, "y": 1.6, "z": 0.5},
                "target": {"x": 0.1, "y": 1.5, "z": -2.0},
                "fov": 45,
            },
            "aspect": 9 / 16,
            "actors": {"李卫国": False, "王小胖": True},
        },
    }
    scene = {"id": 963, "storyboard_id": 24, "prompt_json": prompt}
    storyboard = {"id": 24, "workflow_ratio": "9:16"}

    review_inputs = inputs_mod.build_review_inputs(
        scene, prompt, storyboard, shot_url="/upload/shot.png", chain_codes=[],
    )

    assert review_inputs is not None
    assert "李卫国位于画面外、镜头拍不到" in review_inputs.composition_directive
    assert "蓝色人偶=李卫国" not in review_inputs.composition_directive
    assert "橙色人偶=王小胖（画面中央）" in review_inputs.composition_directive

    # 截图拍摄时的配色表 hash 与当前后端表不一致：旧截图与颜色身份行一并拒用
    mismatch_prompt = {**prompt, "three_shot_ref_actor_color_hash": "old-map-hash"}
    mismatch_inputs = inputs_mod.build_review_inputs(
        scene, mismatch_prompt, storyboard, shot_url="/upload/shot.png", chain_codes=[],
    )
    assert mismatch_inputs is not None
    assert mismatch_inputs.three_ref_url == ""
    assert "机位距焦点" in mismatch_inputs.composition_directive
    assert "站位身份标识" not in mismatch_inputs.composition_directive

    # capture_ver 为 None（如缺房间超时写 null）同样视为不可用
    stale_ver_inputs = inputs_mod.build_review_inputs(
        scene, {**prompt, "three_shot_ref_capture_ver": None},
        storyboard, shot_url="/upload/shot.png", chain_codes=[],
    )
    assert stale_ver_inputs.three_ref_url == ""
    assert "站位身份标识" not in stale_ver_inputs.composition_directive


def test_build_review_inputs_passes_glb_boxes_of_generation_location(monkeypatch):
    """GLB 场景的「本镜入画清单」随构图指令进审查事实：物体盒取自生图同一份
    scene_context 里已解析的场景行；未绑定 GLB、或 scene_context 失败时不带。
    鸟瞰位同理：绑定 GLB 的场景放生图时注入的「3D 场景平面图」，其余放前端鸟瞰图。"""
    state = {"location": {"id": 13, "glb_url": "/upload/scene/glb/a.glb"}, "error": None}

    class _Cli:
        def scene_context(self, scene_id):
            if state["error"]:
                raise state["error"]
            return {"reference_image_items": [], "location": state["location"]}

    boxes = [{"name": "知县公案桌", "label": "知县公案桌", "kind": "major"}]
    plan_item = {"type": "3D场景平面图", "source_type": "shot_plan", "name": "", "label": "3D场景平面图",
                 "url": "/upload/three_plan/plan_abc.png"}
    top_view_item = {"type": "3D俯视鸟瞰", "source_type": "shot_top_view", "name": "", "url": "/upload/topview.png"}
    seen_locations, directive_calls, plan_calls = [], [], []

    def fake_load(location):
        seen_locations.append(location)
        return boxes if (location or {}).get("glb_url") else None

    def fake_directive(*args, **kwargs):
        directive_calls.append(kwargs)
        return ("DIRECTIVE", {}, {})

    def fake_plan(location, three_code, chain_codes, aspect, glb_boxes=None):
        plan_calls.append((location, glb_boxes))
        return plan_item if (location or {}).get("glb_url") else None

    monkeypatch.setattr(inputs_mod, "StoryboardAgentCliService", lambda: _Cli())
    monkeypatch.setattr(inputs_mod, "build_shot_top_view_item", lambda prompt: top_view_item)
    monkeypatch.setattr(inputs_mod, "load_location_glb_boxes", fake_load)
    monkeypatch.setattr(inputs_mod, "build_directive_for_scene", fake_directive)
    monkeypatch.setattr(inputs_mod, "build_shot_plan_item", fake_plan)
    prompt = {"three_scene_code": "setCamera(1.2, 1.6, 0.5, 0.1, 1.5, -2.0, 45);", "three_shot_ref_image": ""}
    scene = {"id": 963, "storyboard_id": 24, "prompt_json": prompt}
    storyboard = {"id": 24, "workflow_ratio": "16:9"}

    review_inputs = inputs_mod.build_review_inputs(
        scene, prompt, storyboard, shot_url="/upload/shot.png", chain_codes=[],
    )
    assert review_inputs.composition_directive == "DIRECTIVE"
    assert seen_locations == [{"id": 13, "glb_url": "/upload/scene/glb/a.glb"}]
    assert directive_calls[-1]["glb_boxes"] is boxes
    assert plan_calls == [(seen_locations[0], boxes)]                # 与构图指令共用同一份物体盒
    assert review_inputs.top_view_url == "/upload/three_plan/plan_abc.png"
    assert review_inputs.top_view_kind == "plan"

    state["location"] = {"id": 7, "glb_url": ""}                 # 未绑定 GLB
    review_inputs = inputs_mod.build_review_inputs(
        scene, prompt, storyboard, shot_url="/upload/shot.png", chain_codes=[],
    )
    assert directive_calls[-1]["glb_boxes"] is None
    assert review_inputs.top_view_url == "/upload/topview.png" and review_inputs.top_view_kind == ""

    state["error"] = RuntimeError("context down")                 # 取不到 scene_context：清单照旧不带，审查照常
    review_inputs = inputs_mod.build_review_inputs(
        scene, prompt, storyboard, shot_url="/upload/shot.png", chain_codes=[],
    )
    assert review_inputs.composition_directive == "DIRECTIVE"
    assert directive_calls[-1]["glb_boxes"] is None and seen_locations[-1] is None
    assert review_inputs.top_view_url == "/upload/topview.png" and review_inputs.top_view_kind == ""


def test_plan_images_caption_follows_top_view_kind():
    """审查模型拿到的鸟瞰位图注跟着图种走：平面图说蓝点 / 扇形 / 上方 = 画面深处，鸟瞰图说绿点。"""
    base = {"scene_id": 1, "shot_url": "/upload/shot.png", "top_view_url": "/upload/x.png"}

    def caption(inputs):
        return [entry for entry in judge_mod.plan_images(inputs) if entry["key"] == "top_view"][0]["caption"]

    assert "绿色标记" in caption(ReviewInputs(**base)) and "3D场景平面图" not in caption(ReviewInputs(**base))
    assert "3D场景平面图" in caption(ReviewInputs(**base, top_view_kind="plan"))
    assert "扇形外的不应入画" in caption(ReviewInputs(**base, top_view_kind="plan"))


# ==================== judge_review ====================

async def _fake_pick_model(pref_vendor, pref_model):
    return {"name": "vl-x", "vendor_id": 3, "model_id": 31}


def _patch_vl(monkeypatch, *, content, unreadable=(), model=True):
    calls = []

    async def fake_image(url, **kwargs):
        if url in unreadable:
            return False, None, "图片文件不存在"
        return True, f"data:image/png;base64,{url}", None

    async def fake_call(system_prompt, user_text, image_data_url, **kwargs):
        calls.append({"system": system_prompt, "user": user_text, "shot": image_data_url, **kwargs})
        return True, content, None

    async def fake_pick(pref_vendor, pref_model):
        return await _fake_pick_model(pref_vendor, pref_model) if model else None

    monkeypatch.setattr(judge_mod, "pick_vl_model", fake_pick)
    monkeypatch.setattr(judge_mod, "image_url_to_base64", fake_image)
    monkeypatch.setattr(judge_mod, "call_vl", fake_call)
    return calls


def test_judge_loads_images_in_order_with_captions(monkeypatch):
    inputs = _inputs(top_view_url="http://x/top.png")
    calls = _patch_vl(monkeypatch, content=json.dumps(VALID, ensure_ascii=False))
    result = asyncio.run(judge_review(inputs))
    call = calls[0]
    assert call["shot"] == "data:image/png;base64,http://x/shot.png"
    assert call["image_caption"] == "图1：分镜成图（待审查）"
    assert [e["caption"] for e in call["extra_images"]] == [
        "图2：本镜 3D 机位截图（灰盒布局图；彩色人偶=人物）",
        "图3：场景图——场景：更衣室",
        "图4：角色「王小胖」的参考图",
        "图5：角色「李卫国」的参考图",
        "图6：俯视鸟瞰图（绿色标记=本镜机位的位置与朝向）",
    ]
    assert call["temperature"] == C.TEMPERATURE and call["max_tokens"] == C.MAX_OUTPUT_TOKENS
    assert call["model"] == "vl-x"
    assert P.NO_THREE_REF_NOTE not in call["system"]
    assert result["verdict"] == "fail" and result["model"] == "vl-x"
    assert result["inputs"] == {
        "has_three_ref": True, "actor_ref_count": 2, "has_top_view": True, "has_wide_scene": False,
    }


def test_judge_skips_unreadable_ref_and_adds_low_confidence_note(monkeypatch):
    inputs = _inputs()
    calls = _patch_vl(
        monkeypatch, content=json.dumps(VALID, ensure_ascii=False),
        unreadable=("http://x/three.png", "http://x/a.png"),
    )
    result = asyncio.run(judge_review(inputs))
    call = calls[0]
    # 3D 截图读失败：不终止审查，跳过该图、图号顺延、追加「材料不全」提示
    assert [e["caption"][:2] for e in call["extra_images"]] == ["图2", "图3"]
    assert P.NO_THREE_REF_NOTE in call["system"]
    assert P.LINE_NO_THREE_REF in call["user"]
    assert result["inputs"]["has_three_ref"] is False
    assert result["inputs"]["actor_ref_count"] == 1


def test_judge_without_three_ref_url_warns_model(monkeypatch):
    calls = _patch_vl(monkeypatch, content=json.dumps(VALID, ensure_ascii=False))
    asyncio.run(judge_review(_inputs(three_ref_url="")))
    assert P.NO_THREE_REF_NOTE in calls[0]["system"]


def test_judge_explains_missing_color_identity_line(monkeypatch):
    """有截图但无颜色身份行（或身份行存在但截图读取失败）时，提示词不与材料打架。"""
    identity_text = (
        "【构图指令】机位距焦点约 2.0 米。"
        "【站位身份标识】附加参考图中的彩色人偶仅用于表示站位与身份：蓝色人偶=王小胖（画面中央）。"
        "请严格按人偶的左右排布安排人物站位；成图中人物穿剧本服装，人偶颜色不保留在成图里。"
    )
    calls = _patch_vl(monkeypatch, content=json.dumps(VALID, ensure_ascii=False))
    asyncio.run(judge_review(_inputs(composition_directive=identity_text)))
    assert "若文字事实里有「站位身份标识」" in calls[0]["system"]

    # 有截图但身份行被后端省略：system 明确禁止按颜色猜人名
    calls2 = _patch_vl(monkeypatch, content=json.dumps(VALID, ensure_ascii=False))
    asyncio.run(judge_review(_inputs()))
    assert "禁止按人偶颜色猜角色姓名" in calls2[0]["system"]

    # 身份行原本有、但 three_ref 图片加载失败：facts 中剔除身份段，不与 NO_THREE_REF_NOTE 矛盾
    calls3 = _patch_vl(
        monkeypatch, content=json.dumps(VALID, ensure_ascii=False),
        unreadable=("http://x/three.png",),
    )
    asyncio.run(judge_review(_inputs(composition_directive=identity_text)))
    assert P.NO_THREE_REF_NOTE in calls3[0]["system"]
    assert "站位身份标识" not in calls3[0]["user"]
    assert "附加参考图中的彩色人偶" not in calls3[0]["user"]
    assert "机位距焦点约 2.0 米" in calls3[0]["user"]


def test_judge_unparsable_reply_raises(monkeypatch):
    _patch_vl(monkeypatch, content="我觉得差不多")
    with pytest.raises(ReviewUnparsableError):
        asyncio.run(judge_review(_inputs()))


def test_judge_call_failure_raises(monkeypatch):
    async def fake_call(*args, **kwargs):
        return False, "", "视觉模型调用超时"

    _patch_vl(monkeypatch, content="")
    monkeypatch.setattr(judge_mod, "call_vl", fake_call)
    with pytest.raises(RuntimeError, match="超时"):
        asyncio.run(judge_review(_inputs()))


def test_judge_without_vl_model_raises(monkeypatch):
    _patch_vl(monkeypatch, content="{}", model=False)
    with pytest.raises(RuntimeError, match="未配置"):
        asyncio.run(judge_review(_inputs()))


# ==================== review_shot_conformity 编排 ====================

class _FakeCliService:
    """替身 scene_context：返回生图参考图清单与后端颜色表版本。"""

    def scene_context(self, scene_id):
        return {
            "actor_colors_hash": "map-h1",
            "actor_prompt_colors": {"王小胖": "橙色"},
            "reference_image_items": [
                {"type": "角色", "source_type": "character", "name": "王小胖", "url": "http://x/a.png"},
                {"type": "场景", "source_type": "location", "name": "更衣室", "url": "http://x/scene.png",
                 "label": "场景：更衣室"},
                {"type": "3D空间构图", "source_type": "three_shot", "name": "", "url": "http://x/three.png"},
            ],
        }


@pytest.fixture
def world(monkeypatch):
    """一套可审查的分镜 + 首帧 + 生成任务（全部内存替身）。"""
    scene = {
        "id": 1, "storyboard_id": 5, "sort_order": 1, "selected_first_frame_id": 2,
        "prompt_json": {
            "three_scene_code": "setCamera(0,1.6,3,0,1.0,0,50)",
            "three_shot_ref_image": "/upload/storyboard/pic/t.png",
            "three_shot_ref_capture_ver": SpatialPromptConstants.THREE_SHOT_CAPTURE_VER,
            "three_shot_ref_code_hash": hash_three_scene_code("setCamera(0,1.6,3,0,1.0,0,50)"),
            "three_shot_ref_actor_color_hash": "map-h1",
            "scene_desc": "x", "perspective": "中景", "character_desc": "王小胖",
        },
    }
    state = SimpleNamespace(
        scene=scene,
        asset=SimpleNamespace(id=2, scene_id=1, asset_type="first_frame", ai_tool_id=900,
                              result_url="http://x/shot.png"),
        tool=SimpleNamespace(id=900, result_url="", status=2),
        extra={"generation_snapshot": {"keep": True}},   # 兄弟键：回写后必须保留
        writes=[],           # 每次 extra_config 写入快照
        judge_calls=[],
        judge_result={"verdict": "fail", "summary": "多一个人", "confidence": "high",
                      "observations": {}, "issues": [VALID["issues"][0]],
                      "model": "vl-x", "inputs": {"has_three_ref": True, "actor_ref_count": 1,
                                                  "has_top_view": False}},
        judge_error=None,
    )

    def fake_update(_id, **kwargs):
        extra = json.loads(kwargs["extra_config"])
        state.writes.append(extra)
        state.extra = extra
        return 1

    monkeypatch.setattr(svc.StoryboardSceneModel, "get_by_id", staticmethod(lambda _id: state.scene))
    monkeypatch.setattr(svc.StoryboardSceneModel, "list_by_storyboard", staticmethod(lambda _id: [state.scene]))
    monkeypatch.setattr(svc.StoryboardModel, "get_by_id", staticmethod(lambda _id: SimpleNamespace(id=5, workflow_ratio="16:9")))
    monkeypatch.setattr(svc.StoryboardSceneAssetModel, "get_by_id", staticmethod(lambda _id: state.asset))
    monkeypatch.setattr(svc.AIToolsModel, "get_by_id", staticmethod(
        lambda _id: SimpleNamespace(id=900, extra_config=json.dumps(state.extra, ensure_ascii=False))))
    monkeypatch.setattr(svc.AIToolsModel, "update_only_fields", staticmethod(fake_update))

    async def fake_judge(inputs):
        state.judge_calls.append(inputs)
        if state.judge_error:
            raise state.judge_error
        return dict(state.judge_result)

    monkeypatch.setattr(svc, "judge_review", fake_judge)
    monkeypatch.setattr(inputs_mod, "StoryboardAgentCliService", _FakeCliService)
    monkeypatch.setattr(inputs_mod, "build_directive_for_scene", lambda *a, **k: ("DIRECTIVE", {}, {}))
    monkeypatch.setattr(inputs_mod, "build_shot_top_view_item", lambda _p: None)
    monkeypatch.setattr(inputs_mod, "_compose_location_chain_for_scene", lambda *a, **k: ["world()"])
    return state


def _stored(state):
    return state.extra.get(EXTRA_KEY) or {}


def test_review_writes_pending_then_final_and_keeps_sibling_keys(world):
    out = review_shot_conformity(1, 2, trigger="auto")
    assert out["verdict"] == "fail" and out["persisted"] is True
    assert out["major_count"] == 1 and out["stale"] is False
    assert "space_fingerprint" not in out            # 内部字段不外露
    assert [w[EXTRA_KEY]["verdict"] for w in world.writes] == ["pending", "fail"]
    assert world.extra["generation_snapshot"] == {"keep": True}   # 兄弟键未被覆盖
    assert _stored(world)["trigger"] == "auto"
    assert world.judge_calls[0].shot_url == "http://x/shot.png"


def test_review_skips_when_disabled(world, monkeypatch):
    monkeypatch.setattr(C, "ENABLED", False)
    assert review_shot_conformity(1, 2) == {"status": "skipped", "reason": "disabled"}
    assert world.judge_calls == [] and world.writes == []


def test_review_skips_without_three_code(world):
    world.scene["prompt_json"]["three_scene_code"] = ""
    assert review_shot_conformity(1, 2)["reason"] == "no_three_code"
    assert world.judge_calls == []


def test_review_skips_non_first_frame_or_missing_image(world):
    world.asset.asset_type = "video"
    assert review_shot_conformity(1, 2)["reason"] == "image_not_ready"
    world.asset.asset_type = "first_frame"
    world.asset.result_url = ""
    world.tool.result_url = ""
    assert review_shot_conformity(1, 2)["reason"] == "image_not_ready"
    assert world.judge_calls == []


def test_review_rejects_asset_of_other_scene(world):
    world.asset.scene_id = 99
    assert review_shot_conformity(1, 2)["reason"] == "image_not_ready"


def test_review_returns_cached_when_fingerprint_unchanged(world):
    review_shot_conformity(1, 2)
    again = review_shot_conformity(1, 2)
    assert again["verdict"] == "fail"
    assert len(world.judge_calls) == 1               # 指纹未变：不再调模型


def test_review_flawed_is_cached_final_and_can_become_stale(world):
    world.judge_result = FLAWED
    out = review_shot_conformity(1, 2)
    assert out["verdict"] == "flawed" and out["major_count"] == 0
    assert out["summary"] == FLAWED["summary"]
    assert out["observations"] == FLAWED["observations"]
    assert out["issues"] == FLAWED["issues"]
    assert [w[EXTRA_KEY]["verdict"] for w in world.writes] == ["pending", "flawed"]

    cached = review_shot_conformity(1, 2)
    assert cached["verdict"] == "flawed" and cached["summary"] == FLAWED["summary"]
    assert len(world.judge_calls) == 1

    world.scene["prompt_json"]["three_shot_ref_image"] = "/upload/storyboard/pic/new.png"
    stale = get_shot_conformity(1)["report"]
    assert stale["verdict"] == "flawed" and stale["stale"] is True


def test_review_reruns_when_space_changed(world):
    review_shot_conformity(1, 2)
    fingerprint_before = _stored(world)["space_fingerprint"]
    world.scene["prompt_json"]["three_scene_code"] = "setCamera(0,1.6,5,0,1.0,0,50)"   # 用户改了机位
    again = review_shot_conformity(1, 2)
    assert len(world.judge_calls) == 2
    assert again["verdict"] == "fail" and again["stale"] is False
    assert _stored(world)["space_fingerprint"] != fingerprint_before


def test_review_force_reruns_even_when_unchanged(world):
    review_shot_conformity(1, 2)
    review_shot_conformity(1, 2, trigger="manual", force=True)
    assert len(world.judge_calls) == 2
    assert _stored(world)["trigger"] == "manual"


def test_review_returns_alive_pending_without_duplicate_run(world):
    world.extra[EXTRA_KEY] = {"verdict": "pending", "trigger": "auto", "started_at": _now_text()}
    out = review_shot_conformity(1, 2)
    assert out["verdict"] == "pending"
    assert world.judge_calls == [] and world.writes == []


def test_review_takes_over_expired_pending(world, monkeypatch):
    monkeypatch.setattr(C, "PENDING_TTL_SECONDS", -1)
    world.extra[EXTRA_KEY] = {"verdict": "pending", "trigger": "auto", "started_at": _now_text()}
    out = review_shot_conformity(1, 2)
    assert out["verdict"] == "fail" and len(world.judge_calls) == 1


def test_review_persists_error_when_judge_fails(world):
    world.judge_error = TimeoutError()
    out = review_shot_conformity(1, 2)
    assert out["verdict"] == "error"
    assert _stored(world)["verdict"] == "error"


def test_review_busy_restores_previous_and_does_not_persist_error(world, monkeypatch):
    """并发名额等不到：不把 busy 落成永久 error（2026-11-27 批次尾部事故），
    恢复领取前的旧结论，返回 skipped。"""
    review_shot_conformity(1, 2)                       # 先产生一条 fail 终态结论
    previous_snapshot = dict(_stored(world))
    assert svc._SLOTS.acquire(blocking=False)
    assert svc._SLOTS.acquire(blocking=False)          # 占满全部并发名额
    try:
        monkeypatch.setattr(C, "CLAIM_WAIT_TIMEOUT", 0.05)
        out = review_shot_conformity(1, 2, trigger="manual", force=True)
        assert out == {"status": "skipped", "reason": "busy"}
        assert world.judge_calls and len(world.judge_calls) == 1   # 没有真的再审一次
        assert _stored(world) == previous_snapshot                # 旧结论原样恢复
        assert "error" not in _stored(world)
    finally:
        svc._SLOTS.release()
        svc._SLOTS.release()


def test_review_busy_first_review_clears_pending_stamp(world, monkeypatch):
    """首次审查（库里没有旧结论可恢复）撞上 busy：清掉刚盖的 pending 戳，
    不残留空转的「审查中」。"""
    assert svc._SLOTS.acquire(blocking=False)
    assert svc._SLOTS.acquire(blocking=False)          # 占满全部并发名额
    try:
        monkeypatch.setattr(C, "CLAIM_WAIT_TIMEOUT", 0.05)
        out = review_shot_conformity(1, 2, trigger="manual")
        assert out == {"status": "skipped", "reason": "busy"}
        assert _stored(world) == {}                    # pending 戳已被清掉
        assert get_shot_conformity(1)["report"] is None
    finally:
        svc._SLOTS.release()
        svc._SLOTS.release()


def test_review_uploaded_image_without_task_is_not_persisted(world):
    world.asset.ai_tool_id = None
    out = review_shot_conformity(1, 2, trigger="manual")
    assert out["verdict"] == "fail" and out["persisted"] is False
    assert world.writes == []


# ==================== 只读查询 ====================

def test_get_marks_stale_after_space_changed(world):
    review_shot_conformity(1, 2)
    assert get_shot_conformity(1)["report"]["stale"] is False
    world.scene["prompt_json"]["three_shot_ref_image"] = "/upload/storyboard/pic/new.png"
    result = get_shot_conformity(1)
    assert result["eligible"] is True and result["asset_id"] == 2
    assert result["report"]["stale"] is True and result["report"]["verdict"] == "fail"


def test_get_reports_interrupted_pending(world, monkeypatch):
    monkeypatch.setattr(C, "PENDING_TTL_SECONDS", -1)
    world.extra[EXTRA_KEY] = {"verdict": "pending", "trigger": "auto", "started_at": _now_text()}
    result = get_shot_conformity(1)
    assert result["report"] is None and result["reason"] == "review_interrupted"


def test_get_reports_ineligible_reasons(world):
    result = get_shot_conformity(1)
    assert result["eligible"] is True and result["report"] is None   # 可审查但尚未审查
    world.scene["prompt_json"]["three_scene_code"] = ""
    assert get_shot_conformity(1)["reason"] == "no_three_code"
    world.scene["prompt_json"]["three_scene_code"] = "setCamera(0,1.6,3,0,1.0,0,50)"
    world.asset.result_url = ""
    assert get_shot_conformity(1)["reason"] == "image_not_ready"
    world.asset.result_url = "http://x/shot.png"
    world.scene["selected_first_frame_id"] = None
    assert get_shot_conformity(1)["reason"] == "image_not_ready"


def test_list_only_covers_scenes_with_three_code(world, monkeypatch):
    review_shot_conformity(1, 2)
    world.scene["prompt_json"]["three_shot_ref_image"] = "/upload/storyboard/pic/new.png"   # 3D 截图重拍 → 过期
    other = {"id": 9, "sort_order": 2, "prompt_json": {"three_scene_code": ""}}            # 无 3D 代码的镜
    monkeypatch.setattr(svc.StoryboardSceneModel, "list_by_storyboard", staticmethod(lambda _id: [world.scene, other]))
    monkeypatch.setattr(svc, "load_selected_first_frame_rows", lambda _id: [
        {"scene_id": 1, "asset_id": 2, "extra_config": json.dumps(world.extra, ensure_ascii=False)},
        {"scene_id": 9, "asset_id": None, "extra_config": None},
    ])
    items = list_storyboard_conformity(5)
    assert set(items) == {"1"}                 # 场景 9 没有 3D 代码：不进结果（界面不出徽标）
    assert items["1"]["asset_id"] == 2
    assert items["1"]["report"]["verdict"] == "fail"
    assert items["1"]["report"]["stale"] is True


def test_list_empty_when_no_scene_has_three_code(world, monkeypatch):
    monkeypatch.setattr(svc.StoryboardSceneModel, "list_by_storyboard", staticmethod(lambda _id: [
        {"id": 7, "sort_order": 1, "prompt_json": {"three_scene_code": ""}},
    ]))
    monkeypatch.setattr(svc, "load_selected_first_frame_rows", lambda _id: [
        {"scene_id": 7, "asset_id": None, "extra_config": None},
    ])
    assert list_storyboard_conformity(5) == {}


# ==================== 后台派发 ====================

def test_spawn_respects_switches(world, monkeypatch):
    monkeypatch.setattr(C, "AUTO_REVIEW_ON_COMPLETE", False)
    assert spawn_shot_conformity_review(1, 2) is False
    monkeypatch.setattr(C, "AUTO_REVIEW_ON_COMPLETE", True)
    assert spawn_shot_conformity_review("x", 2) is False
    assert world.judge_calls == []


def test_spawn_runs_review_in_background(world, monkeypatch):
    done = threading.Event()
    seen = []

    def fake_review(scene_id, asset_id, *, trigger):
        seen.append((scene_id, asset_id, trigger))
        done.set()

    monkeypatch.setattr(svc, "review_shot_conformity", fake_review)
    assert spawn_shot_conformity_review("1", "2") is True
    assert done.wait(5)
    assert seen == [(1, 2, "auto")]


def test_spawn_swallows_exceptions(world, monkeypatch):
    done = threading.Event()

    def boom(*a, **k):
        done.set()
        raise RuntimeError("boom")

    monkeypatch.setattr(svc, "review_shot_conformity", boom)
    assert spawn_shot_conformity_review(1, 2) is True
    assert done.wait(5)        # 线程内异常只记日志，不向外抛


def test_spawn_swallows_thread_start_failure(world, monkeypatch):
    class _BadThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start")

    # 只替换模块命名空间里的 threading 引用，不动全局 threading 模块；
    # 重置启动标志强制重走 _ensure_workers 的启动路径
    monkeypatch.setattr(svc, "threading", SimpleNamespace(Thread=_BadThread))
    monkeypatch.setattr(svc, "_WORKERS_STARTED", threading.Event())
    assert spawn_shot_conformity_review(1, 2) is False


def test_spawn_queues_items_and_workers_drain_all(world, monkeypatch):
    """批次多镜同时触发：入队排队、固定工作线程逐个消费，全部跑完。"""
    done = threading.Event()
    seen = []

    def fake_review(scene_id, asset_id, *, trigger):
        seen.append((scene_id, asset_id, trigger))
        if len(seen) >= 3:
            done.set()

    monkeypatch.setattr(svc, "review_shot_conformity", fake_review)
    for scene_id in ("11", "12", "13"):
        assert spawn_shot_conformity_review(scene_id, 2) is True
    assert done.wait(10)
    assert sorted(seen) == [(11, 2, "auto"), (12, 2, "auto"), (13, 2, "auto")]


# ==================== 路由 ====================

_REVIEW_PATH = "/api/storyboard/shot-conformity/scenes/{scene_id:int}/review"


def _conformity_paths(app):
    return sorted(
        route.path for route in app.routes
        if route.path.startswith("/api/storyboard/shot-conformity/")
    )


def _full_matches(app, scope):
    from starlette.routing import Match

    return [
        route for route in app.routes
        for match in [route.matches(scope)[0]] if match is Match.FULL
    ]


def _route(router, method):
    return next(r for r in router.routes if getattr(r, "methods", None) == {method})


def test_router_exposes_four_endpoints():
    async def _ensure(scene_id, user_id, action):
        return object(), None

    router = api_mod.build_shot_conformity_router(ensure_scene_access=_ensure)
    # 模块路由只写相对前缀（挂进 /api/storyboard 主路由后才是完整路径）
    assert sorted(r.path for r in router.routes) == [
        "/shot-conformity/scenes/{scene_id:int}",
        "/shot-conformity/scenes/{scene_id:int}/inputs",
        "/shot-conformity/scenes/{scene_id:int}/review",
        "/shot-conformity/storyboards/{storyboard_id:int}",
    ]


def test_review_endpoint_waits_for_result_and_forwards_params(monkeypatch):
    seen = []

    def fake_review(scene_id, asset_id, *, trigger, force):
        seen.append((scene_id, asset_id, trigger, force))
        return {"verdict": "pass"}

    monkeypatch.setattr(api_mod, "review_shot_conformity", fake_review)

    async def _ensure(scene_id, user_id, action):
        seen.append(("access", scene_id, user_id, action))
        return object(), None

    class _Req:
        async def json(self):
            return {"asset_id": 7, "force": True}

    router = api_mod.build_shot_conformity_router(ensure_scene_access=_ensure)
    handler = _route(router, "POST").endpoint.__wrapped__
    response = asyncio.run(handler(_Req(), 3, user_id=11))
    assert json.loads(response.body) == {"success": True, "report": {"verdict": "pass"}}
    assert seen == [("access", 3, 11, "edit"), (3, 7, "manual", True)]


def test_review_endpoint_treats_empty_body_as_defaults(monkeypatch):
    seen = []
    monkeypatch.setattr(api_mod, "review_shot_conformity", lambda *a, **k: seen.append((a, k)) or {"verdict": "pass"})

    async def _ensure(scene_id, user_id, action):
        return object(), None

    class _Req:
        async def json(self):
            raise ValueError("no body")

    router = api_mod.build_shot_conformity_router(ensure_scene_access=_ensure)
    handler = _route(router, "POST").endpoint.__wrapped__
    asyncio.run(handler(_Req(), 3, user_id=11))
    assert seen == [((3, None), {"trigger": "manual", "force": False})]


def test_read_endpoints_do_not_call_the_model(monkeypatch):
    calls = []
    monkeypatch.setattr(api_mod, "list_storyboard_conformity", lambda sid: calls.append(("list", sid)) or {"1": {}})
    monkeypatch.setattr(
        api_mod, "get_shot_conformity",
        lambda sid, aid=None: calls.append(("get", sid, aid)) or {"scene_id": sid, "report": None},
    )
    monkeypatch.setattr(api_mod, "StoryboardModel", SimpleNamespace(
        get_by_id=staticmethod(lambda sid: calls.append(("sb", sid)) or SimpleNamespace(id=sid))))
    monkeypatch.setattr(api_mod, "ensure_resource_access", lambda *a, **k: calls.append(("access_board", k)) or None)

    async def _ensure(scene_id, user_id, action):
        calls.append(("access", scene_id, user_id, action))
        return object(), None

    router = api_mod.build_shot_conformity_router(ensure_scene_access=_ensure)
    board = next(r for r in router.routes if r.path.endswith("/storyboards/{storyboard_id:int}"))
    response = asyncio.run(board.endpoint.__wrapped__(None, 5, user_id=11))
    assert json.loads(response.body) == {"success": True, "items": {"1": {}}}
    scene = next(r for r in router.routes if r.path.endswith("/scenes/{scene_id:int}"))
    response = asyncio.run(scene.endpoint.__wrapped__(None, 3, asset_id=9, user_id=11))
    assert json.loads(response.body) == {"success": True, "scene_id": 3, "report": None}
    assert ("list", 5) in calls and ("get", 3, 9) in calls
    assert ("access", 3, 11, "view") in calls


def test_read_endpoints_return_storyboard_404_and_access_error(monkeypatch):
    async def _ensure(scene_id, user_id, action):
        return None, "ERR"

    monkeypatch.setattr(api_mod, "StoryboardModel", SimpleNamespace(get_by_id=staticmethod(lambda sid: None)))
    router = api_mod.build_shot_conformity_router(ensure_scene_access=_ensure)
    board = next(r for r in router.routes if r.path.endswith("/storyboards/{storyboard_id:int}"))
    response = asyncio.run(board.endpoint.__wrapped__(None, 5, user_id=11))
    assert response.status_code == 404
    scene = next(r for r in router.routes if r.path.endswith("/scenes/{scene_id:int}"))
    assert asyncio.run(scene.endpoint.__wrapped__(None, 3, user_id=11)) == "ERR"


def test_read_endpoint_returns_503_on_timeout(monkeypatch):
    # 只读查询每一步都有超时：卡住时返回 503，不无限等待（不拖住事件循环）
    monkeypatch.setattr(C, "READ_TIMEOUT", 0.01)

    async def _slow(scene_id, user_id, action):
        await asyncio.sleep(5)
        return object(), None

    router = api_mod.build_shot_conformity_router(ensure_scene_access=_slow)
    scene = next(r for r in router.routes if r.path.endswith("/scenes/{scene_id:int}"))
    response = asyncio.run(scene.endpoint.__wrapped__(None, 3, user_id=11))
    assert response.status_code == 503
    assert json.loads(response.body)["success"] is False


def test_judge_image_load_is_time_bounded(monkeypatch):
    # 取图自身超时 → 整条审查失败（fail-open），不会无限等
    async def hang(url, **kwargs):
        await asyncio.sleep(30)

    monkeypatch.setattr(judge_mod, "pick_vl_model", _fake_pick_model)
    monkeypatch.setattr(judge_mod, "image_url_to_base64", hang)
    monkeypatch.setattr(C, "FETCH_TIMEOUT", 0)
    with pytest.raises((asyncio.TimeoutError, TimeoutError)):
        asyncio.run(judge_review(_inputs()))


# ==================== 落库只覆盖单键 ====================

def test_store_write_report_only_overwrites_own_key(monkeypatch):
    captured = {}

    def fake_update(tool_id, **kwargs):
        captured["tool_id"] = tool_id
        captured["extra"] = json.loads(kwargs["extra_config"])

    monkeypatch.setattr(store_mod.AIToolsModel, "get_by_id", staticmethod(lambda _id: SimpleNamespace(
        id=900, extra_config='{"plate_isolation": {"verdict": "pass"}, "generation_snapshot": {"a": 1}}')))
    monkeypatch.setattr(store_mod.AIToolsModel, "update_only_fields", staticmethod(fake_update))
    assert store_mod.write_report(900, {"verdict": "fail"}) is True
    assert captured["tool_id"] == 900
    assert captured["extra"]["shot_conformity"] == {"verdict": "fail"}
    assert captured["extra"]["plate_isolation"] == {"verdict": "pass"}     # 兄弟键保留
    assert captured["extra"]["generation_snapshot"] == {"a": 1}


def test_store_write_report_fails_open(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(store_mod.AIToolsModel, "get_by_id", staticmethod(boom))
    assert store_mod.write_report(900, {"verdict": "fail"}) is False


def test_store_read_report_tolerates_missing_or_invalid_extra():
    assert store_mod.read_report(SimpleNamespace(extra_config=None)) == {}
    assert store_mod.read_report(SimpleNamespace(extra_config="not json")) == {}
    assert store_mod.read_report(SimpleNamespace(extra_config='{"shot_conformity": "x"}')) == {}
    stored = {"verdict": "pass"}
    assert store_mod.read_report(SimpleNamespace(extra_config=json.dumps({EXTRA_KEY: stored}))) == stored


# ==================== 现有代码里的挂点 ====================

_ROOT = Path(__file__).resolve().parents[2]


def test_review_router_mounts_only_after_provider_registration(monkeypatch):
    """挂载时机与挂载目标回归（2026-12-06 事故，两层）。

    生产顺序（server.py）是「import api.storyboard → app.include_router(主
    路由) → enterprise_loader.load(app) 注册商业 Provider → 挂载」。

    第一层：挂载写在 api.storyboard 模块顶层时，导入期 Provider 必为空，整组
    路由被当成社区版永久跳过，而注册之后没有补挂载的调用点——POST review
    405（落空到 SPA 兜底的 GET 路由）、GET 404，/api/edition 能力位却为 true。

    第二层：主路由早已被 include 进 app，而 include_router 是逐条复制——事后
    追加到主 router 上的路由进不了 app 的路由表。所以必须直接挂到 app。
    本用例按同一顺序搭建 app，并对 app 的路由表断言。
    """
    from fastapi import FastAPI
    from services.storyboard_spatial import provider as spatial_provider_module
    import api.storyboard as api_storyboard

    # server.py:694 —— 先 include 故事板主路由（此刻主路由上没有审查路由）
    app = FastAPI()
    app.include_router(api_storyboard.router)

    review_scope = {
        "type": "http", "method": "POST", "root_path": "", "path_params": {},
        "path": "/api/storyboard/shot-conformity/scenes/2816/review",
    }

    # 导入期的真实状态：Provider 未注册 → 不挂载（社区版行为），POST 无路由可接
    monkeypatch.setattr(spatial_provider_module, "_provider", None)
    assert api_storyboard.mount_shot_conformity_router(app) is False
    assert _conformity_paths(app) == []
    assert _full_matches(app, review_scope) == []

    # server.py:770 注册商业 Provider 后挂载：4 条路由进的是 app 的路由表
    from services.storyboard_spatial.commercial_provider import (
        EnterpriseStoryboardSpatialProvider,
    )

    monkeypatch.setattr(
        spatial_provider_module, "_provider", EnterpriseStoryboardSpatialProvider()
    )
    assert api_storyboard.mount_shot_conformity_router(app) is True
    assert _conformity_paths(app) == [
        "/api/storyboard/shot-conformity/scenes/{scene_id:int}",
        "/api/storyboard/shot-conformity/scenes/{scene_id:int}/inputs",
        "/api/storyboard/shot-conformity/scenes/{scene_id:int}/review",
        "/api/storyboard/shot-conformity/storyboards/{storyboard_id:int}",
    ]
    assert [route.path for route in _full_matches(app, review_scope)] == [_REVIEW_PATH]

    # 幂等（按 app）：重复调用不重复注册
    mounted = len(app.routes)
    assert api_storyboard.mount_shot_conformity_router(app) is True
    assert len(app.routes) == mounted
    # 另一个 app 独立计数：新 app 仍需（且可以）挂载
    other = FastAPI()
    assert api_storyboard.mount_shot_conformity_router(other) is True
    assert _conformity_paths(other) == _conformity_paths(app)


def test_router_builder_does_not_require_license(monkeypatch):
    """构建路由是注册期动作：许可证未激活也必须能挂上（构建若过许可证门，
    未激活的进程要么启动失败、要么这组路由永久缺失）。授权下沉到每个请求
    （见 test_review_endpoints_fail_closed_when_license_denied）；其它商业入口
    （如后台派发）仍按调用时的授权状态 fail-closed。"""
    import enterprise.services.license.runtime as license_runtime_module
    import services.storyboard_spatial as spatial_facade

    def deny():
        raise LicenseAccessDenied("许可证尚未启动")

    monkeypatch.setattr(license_runtime_module, "require_commercial_license", deny)

    async def _ensure(scene_id, user_id, action):
        return object(), None

    router = spatial_facade.build_shot_conformity_router(ensure_scene_access=_ensure)
    assert len(router.routes) == 4

    with pytest.raises(LicenseAccessDenied):
        spatial_facade.spawn_shot_conformity_review(1, 2)


def test_review_endpoints_fail_closed_when_license_denied(monkeypatch):
    """逐请求商业授权门：许可证未激活 / 运行中失效后 4 个端点一律 403。

    路由在注册期挂载，授权必须在每个请求上重判，否则许可证失效后审查接口
    仍会放行。拒绝响应不触达业务（不查库、不调模型）；登录校验在前——未带
    登录态仍回 401，不向匿名请求暴露授权状态。
    """
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse
    from fastapi.testclient import TestClient

    import perseids_server.utils.permission as permission_mod
    import enterprise.services.license.runtime as license_runtime_module

    async def fake_resolve(auth_value):
        if not auth_value:                      # 未带凭证：与真实解析一致回 401
            return None, JSONResponse(status_code=401, content={"detail": "未登录"})
        return 7, None

    monkeypatch.setattr(permission_mod, "resolve_authorization_user_id", fake_resolve)

    def deny():
        raise LicenseAccessDenied("商业授权已经过期")

    monkeypatch.setattr(license_runtime_module, "require_commercial_license", deny)

    reached = []

    def _record(name):
        def hit(*args, **kwargs):
            reached.append(name)
            return {}

        return hit

    async def _ensure(scene_id, user_id, action):
        reached.append("ensure_scene_access")
        return object(), None

    monkeypatch.setattr(api_mod, "StoryboardModel", SimpleNamespace(get_by_id=staticmethod(_record("StoryboardModel"))))
    for name in (
        "list_storyboard_conformity", "get_shot_conformity",
        "get_generation_inputs", "review_shot_conformity",
    ):
        monkeypatch.setattr(api_mod, name, _record(name))

    app = FastAPI()
    app.include_router(
        api_mod.build_shot_conformity_router(ensure_scene_access=_ensure),
        prefix="/api/storyboard",
    )
    client = TestClient(app)
    headers = {"Authorization": "Bearer short-lived-token"}
    endpoints = (
        ("GET", "/api/storyboard/shot-conformity/storyboards/21", None),
        ("GET", "/api/storyboard/shot-conformity/scenes/887", None),
        ("GET", "/api/storyboard/shot-conformity/scenes/887/inputs", None),
        ("POST", "/api/storyboard/shot-conformity/scenes/887/review", {}),
    )
    for method, path, body in endpoints:
        response = client.request(method, path, headers=headers, json=body)
        assert response.status_code == 403, f"{method} {path} -> {response.status_code}"
        assert response.json() == {
            "success": False, "error": "商业授权已经过期", "code": "COMMERCIAL_LICENSE_REQUIRED",
        }
        # 登录校验在授权门之前：未带登录态仍是 401
        anonymous = client.request(method, path, json=body)
        assert anonymous.status_code == 401, f"{method} {path} -> {anonymous.status_code}"
    assert reached == []


def test_routes_resolve_after_mounting_on_app():
    """挂到 app 后的真实路径必须是 /api/storyboard/shot-conformity/*。

    模块路由只写相对前缀：自带完整前缀再被 include 会拼成
    /api/storyboard/api/storyboard/...，三个接口全部 404（首轮测试抓出）。
    本机 FastAPI 用 _IncludedRouter 延迟解析嵌套路由，所以用真实请求验证。
    顺序与 server.py 一致：先 include 主路由，后挂载。
    """
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import api.storyboard as api_storyboard

    app = FastAPI()
    app.include_router(api_storyboard.router)
    assert api_storyboard.mount_shot_conformity_router(app) is True
    client = TestClient(app)
    for method, path in (
        ("GET", "/api/storyboard/shot-conformity/storyboards/5"),
        ("GET", "/api/storyboard/shot-conformity/scenes/3"),
        ("GET", "/api/storyboard/shot-conformity/scenes/3/inputs"),
        ("POST", "/api/storyboard/shot-conformity/scenes/3/review"),
    ):
        response = client.request(method, path)
        # 未带登录态：路由匹配上之后由权限装饰器拒绝（401），而不是 404/405
        assert response.status_code == 401, f"{method} {path} -> {response.status_code}"
    doubled = client.get("/api/storyboard/api/storyboard/shot-conformity/scenes/3")
    assert doubled.status_code == 404


def _module_level_include_args(source: str):
    """模块导入期（不含函数体）实际执行到的 router.include_router(X(...)) 的 X。

    if/try 容器里的语句在导入期照样执行，要一并下钻；函数体只在调用时执行。
    """
    names = []

    def visit(body):
        for stmt in body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if isinstance(stmt, ast.ClassDef):
                visit(stmt.body)
            for field in ("body", "orelse", "finalbody"):
                visit(getattr(stmt, field, None) or [])
            for handler in getattr(stmt, "handlers", None) or []:
                visit(handler.body)
            call = stmt.value if isinstance(stmt, ast.Expr) else None
            if (
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "include_router"
                and call.args
                and isinstance(call.args[0], ast.Call)
                and isinstance(call.args[0].func, ast.Name)
            ):
                names.append(call.args[0].func.id)

    visit(ast.parse(source).body)
    return names


_TAG_WINDOW_LINES = 20


def _has_tag_before(source: str, needle: str) -> bool:
    """挂点行上方若干行内带 [shot-conformity] 标记（摘除模块时按标记删行）。

    按行窗口而非字符窗口判定：标记与挂点之间夹着说明性注释，注释一扩写字符
    窗口就失效（2026-12-15 复核：标记就在挂点上方 9 行，字符距离已超 400）。
    """
    position = source.find(needle)
    if position < 0:
        return False
    lines = source[:position].splitlines()
    return any("[shot-conformity]" in line for line in lines[-_TAG_WINDOW_LINES:])


def test_spawn_hooks_present_in_existing_code():
    api_source = (_ROOT / "api" / "storyboard.py").read_text(encoding="utf-8")
    hook = "spawn_shot_conformity_review(scene_id, first_binding['selected_asset_id'])"
    assert api_source.count(hook) == 1 and _has_tag_before(api_source, hook)
    # 挂载不能发生在模块顶层：api.storyboard 先于商业 Provider 注册被导入，
    # 导入期挂载等于永久跳过（2026-12-06 事故）。必须由 server.py 在
    # enterprise 加载之后显式调用挂载函数。
    assert "build_shot_conformity_router" not in _module_level_include_args(api_source)
    assert "def mount_shot_conformity_router(app) -> bool:" in api_source
    # 挂载目标必须是 app：主路由早已被 include 进 app（逐条复制），事后追加到
    # 主 router 上的路由进不了 app 的路由表。
    assert "app.include_router(review_router, prefix=router.prefix)" in api_source
    assert "router.include_router(build_shot_conformity_router(" not in api_source
    server_source = (_ROOT / "server.py").read_text(encoding="utf-8")
    assert "mount_shot_conformity_router(app)" in server_source
    assert (
        server_source.index("enterprise_loader.load(app)")
        < server_source.index("mount_shot_conformity_router(app)")
    )

    cli_source = (_ROOT / "services" / "storyboard_agent_cli_service.py").read_text(encoding="utf-8")
    batch_hook = 'spawn_shot_conformity_review(int(item["scene_id"]), int(item["asset_id"]))'
    assert cli_source.count(batch_hook) == 1 and _has_tag_before(cli_source, batch_hook)


def test_batch_completion_hook_spawns_review(monkeypatch):
    # Provider 委托每次从 service 子模块读取属性，patch 必须打在子模块上。
    import services.shot_conformity.service as conformity_service_mod
    import services.storyboard_agent_cli_service as cli_mod

    calls = []
    monkeypatch.setattr(
        conformity_service_mod, "spawn_shot_conformity_review",
        lambda scene_id, asset_id: calls.append((scene_id, asset_id)) or True,
    )
    monkeypatch.setattr(cli_mod.StoryboardImageBatchItemModel, "update", staticmethod(lambda *a, **k: None))
    fake_service = SimpleNamespace(
        _select_completed_regeneration_asset=lambda item: None,
        _spawn_plate_isolation_check_thread=lambda *a: None,
    )
    cli_mod.StoryboardAgentCliService._complete_image_batch_item(
        fake_service, {"id": 5, "scene_id": 7, "asset_id": 9}, result_url="http://x/a.png",
    )
    assert calls == [(7, 9)]


def test_read_endpoints_resolve_user_from_authorization_without_x_user_id(monkeypatch):
    """纯 Bearer（无 X-User-Id 头）也必须能调只读接口——agent/HTTP 轮询形态。

    2026-11-28 验收发现：处理器原来只认 X-User-Id 头，agent 只带 Authorization
    时 400「user_id is required」，轮询全板结论的闭环被卡死。修复后 uid 取
    require_permission 注入的 request.state.user_id，X-User-Id 仅作兜底。
    """
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import perseids_server.utils.permission as permission_mod
    from services.shot_conformity import api as conformity_api

    async def fake_resolve(_auth_value):
        return 7, None

    monkeypatch.setattr(permission_mod, "resolve_authorization_user_id", fake_resolve)

    class FakeStoryboard:
        user_id = 7

    monkeypatch.setattr(
        conformity_api.StoryboardModel, "get_by_id",
        staticmethod(lambda record_id: FakeStoryboard()),
    )

    def fake_list(storyboard_id):
        return {"887": {"scene_id": 887, "asset_id": 1, "report": {"verdict": "pass"}}}

    monkeypatch.setattr(conformity_api, "list_storyboard_conformity", fake_list)
    monkeypatch.setattr(
        conformity_api, "get_shot_conformity",
        lambda scene_id, asset_id=None: {"eligible": True, "reason": None, "report": None},
    )

    async def fake_scene_access(scene_id, uid, action):
        return object(), None

    app = FastAPI()
    app.include_router(
        conformity_api.build_shot_conformity_router(ensure_scene_access=fake_scene_access),
        prefix="/api/storyboard",
    )
    client = TestClient(app)

    headers = {"Authorization": "Bearer short-lived-token"}  # 不带 X-User-Id

    resp = client.get("/api/storyboard/shot-conformity/storyboards/21", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["items"]["887"]["report"]["verdict"] == "pass"

    resp = client.get("/api/storyboard/shot-conformity/scenes/887", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["eligible"] is True

    # 旧形态（前端 X-User-Id + token）继续可用
    resp = client.get(
        "/api/storyboard/shot-conformity/scenes/887",
        headers={"Authorization": "Bearer short-lived-token", "X-User-Id": "7"},
    )
    assert resp.status_code == 200, resp.text


# ==================== get_generation_inputs（徽标弹窗数据源） ====================

def test_generation_inputs_full_chain(world, monkeypatch):
    """有生成任务的镜：对比两侧与审查同源，生成输入读 ai_tools 行。"""
    tool = SimpleNamespace(
        id=900, result_url="", status=2, prompt="FINAL PROMPT",
        image_path="http://x/three.png,http://x/scene.png",
        ratio="16:9", image_size="1K", create_time="2026-11-28 10:00:00",
        type=31,
        extra_config=json.dumps(
            {"generation_snapshot": {"model_name": "nano-banana", "mode": "image_edit"}},
            ensure_ascii=False,
        ),
    )
    monkeypatch.setattr(svc.AIToolsModel, "get_by_id", staticmethod(lambda _id: tool))
    out = get_generation_inputs(1)
    assert out["eligible"] is True and out["reason"] is None
    assert out["asset_id"] == 2
    assert out["shot_url"] == "http://x/shot.png"
    # 3D 侧来自审查同一函数（_FakeCliService 的 three_shot 项）
    assert out["three_ref_url"] == "http://x/three.png"
    assert out["composition_directive"] == "DIRECTIVE"
    assert out["actor_refs"][0]["name"] == "王小胖"
    gen = out["generation"]
    assert gen["source"] == "generated"
    assert gen["task_label"] == "nano-banana"
    assert gen["mode"] == "image_edit"
    assert gen["prompt"] == "FINAL PROMPT"
    assert gen["ref_images"] == ["http://x/three.png", "http://x/scene.png"]
    assert gen["ratio"] == "16:9"
    assert gen["created_at"] == "2026-11-28 10:00:00"


def test_review_and_dialog_wide_follow_tool_image_path(world, monkeypatch):
    """端到端：审查 VL 入参与弹窗 wide 图都以当次 ai_tools.image_path 为准（DB 有 wide 不背锅）。"""
    from services.storyboard_spatial.scene_plate_angle_cache import scene_photo_wide_record

    wide_url = "/upload/location/wide/scene_photo_wide_in_db.jpg"
    entry = scene_photo_wide_record(wide_url, "/upload/location/pic/main.png", ratio="21:9")
    location = {
        "id": 6951, "name": "更衣室", "reference_image": "/upload/location/pic/main.png",
        "reference_images": [entry],
    }

    class _CliWithLoc:
        def scene_context(self, scene_id):
            return {
                "reference_image_items": [
                    {"source_type": "three_shot", "url": "http://x/three.png"},
                    {"source_type": "location", "url": "/upload/location/pic/main.png"},
                ],
                "location": location,
            }

    holder = {"image_path": "http://x/three.png,/upload/location/pic/main.png"}
    monkeypatch.setattr(inputs_mod, "StoryboardAgentCliService", _CliWithLoc)
    monkeypatch.setattr(inputs_mod, "load_location_glb_boxes", lambda loc: None)
    monkeypatch.setattr(StoryboardFeatureFlags, "SCENE_WIDE_REFERENCE_ENABLED", True)
    monkeypatch.setattr(
        svc.AIToolsModel, "get_by_id",
        staticmethod(lambda _id: SimpleNamespace(
            id=900, image_path=holder["image_path"], prompt="", result_url="", status=2,
            extra_config=json.dumps(world.extra, ensure_ascii=False),
        )),
    )

    # 1) 当次 image_path 没有 wide，即使 DB location 里已有可用 wide，审查与弹窗都不带
    out_review = review_shot_conformity(1, 2, trigger="auto")
    assert out_review.get("persisted") is True
    assert world.judge_calls[-1].wide_scene_url == ""
    dialog = get_generation_inputs(1)
    assert dialog["wide_scene_url"] == ""
    assert wide_url not in dialog["generation"]["ref_images"]

    # 2) 当次 image_path 里实发了 wide（可能被服务端截断去重后保留在其中），审查与弹窗带同一张
    holder["image_path"] = f"http://x/three.png,{wide_url},/upload/location/pic/main.png"
    review_shot_conformity(1, 2, trigger="auto", force=True)
    assert world.judge_calls[-1].wide_scene_url == wide_url
    dialog = get_generation_inputs(1)
    assert dialog["wide_scene_url"] == wide_url
    assert dialog["wide_scene_url"] in dialog["generation"]["ref_images"]


def test_generation_inputs_uploaded_image(world, monkeypatch):
    """上传图没有生成任务：照常出对比两侧，generation.source=uploaded。"""
    asset = SimpleNamespace(id=2, scene_id=1, asset_type="first_frame", ai_tool_id=None,
                            result_url="http://x/shot.png")
    monkeypatch.setattr(svc.StoryboardSceneAssetModel, "get_by_id", staticmethod(lambda _id: asset))
    out = get_generation_inputs(1)
    assert out["eligible"] is True
    assert out["shot_url"] == "http://x/shot.png"
    assert out["generation"]["source"] == "uploaded"
    assert out["generation"]["prompt"] == ""
    assert out["generation"]["ref_images"] == []


def test_generation_inputs_guards(world):
    """与只读结论同样的守卫：无 3D 代码 / 图未就绪 / 镜不存在。"""
    world.scene["prompt_json"] = {"scene_desc": "x"}
    assert get_generation_inputs(1)["reason"] == "no_three_code"

    world.scene["prompt_json"] = {"three_scene_code": "setCamera(0,1.6,3,0,1.0,0,50)"}
    world.asset = SimpleNamespace(id=2, scene_id=1, asset_type="first_frame",
                                  ai_tool_id=None, result_url="")
    assert get_generation_inputs(1)["reason"] == "image_not_ready"


def test_generation_inputs_scene_missing(world, monkeypatch):
    monkeypatch.setattr(svc.StoryboardSceneModel, "get_by_id", staticmethod(lambda _id: None))
    out = get_generation_inputs(1)
    assert out["eligible"] is False and out["reason"] == "scene_not_found"


def test_generation_inputs_route(monkeypatch):
    """新只读路由：访问校验走注入的 ensure_scene_access，透传 asset_id。"""
    calls = []
    monkeypatch.setattr(
        api_mod, "get_generation_inputs",
        lambda sid, aid=None: calls.append(("inputs", sid, aid)) or {"scene_id": sid, "eligible": True},
    )

    async def _ensure(scene_id, user_id, action):
        calls.append(("access", scene_id, user_id, action))
        return object(), None

    router = api_mod.build_shot_conformity_router(ensure_scene_access=_ensure)
    route = next(r for r in router.routes if r.path.endswith("/scenes/{scene_id:int}/inputs"))
    response = asyncio.run(route.endpoint.__wrapped__(None, 3, asset_id=9, user_id=11))
    assert json.loads(response.body) == {"success": True, "scene_id": 3, "eligible": True}
    assert ("inputs", 3, 9) in calls
    assert ("access", 3, 11, "view") in calls


def test_generation_inputs_route_access_denied(monkeypatch):
    async def _ensure(scene_id, user_id, action):
        return None, "ERR"

    router = api_mod.build_shot_conformity_router(ensure_scene_access=_ensure)
    route = next(r for r in router.routes if r.path.endswith("/scenes/{scene_id:int}/inputs"))
    assert asyncio.run(route.endpoint.__wrapped__(None, 3, user_id=11)) == "ERR"
