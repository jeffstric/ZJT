"""场景宽幅环境参考图注入、剪枝、上限降级、视频隔离与审查同图测试（零 DB、零生图）。

覆盖：
- 参考图顺序：3D 机位截图 → 鸟瞰/平面图 → 场景顶视图 → 宽幅环境图 → 角色/道具；
- 未就绪触发后台生成且本次不加图；开关关闭 / enabled_by_plate=False 不动清单；
- 社区版门面 fail-open 返回 disabled / None；
- 使用说明 SCENE_WIDE_USAGE_NOTE 仅在宽幅图实际送出时追加；
- suppress_scene_plate 与门/结构冲突同时摘掉 location 和宽幅图（顶视图豁免）；
- 参考图上限超限时首个丢弃宽幅图，保住机位/顶视图/角色/道具；
- 不进视频 multi-reference（scene_context 参考清单不被污染）；
- shot_conformity 只带当次实发参考图（ai_tools.image_path）里的那张宽幅图，未实发则不带。
"""
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest

import services.storyboard_agent_cli_service as cli_mod
import services.storyboard_spatial as spatial_facade
from config.constant import SCENE_WIDE_USAGE_NOTE, StoryboardFeatureFlags
from services.storyboard_agent_cli_service import StoryboardAgentCliService
from services.storyboard_reference_prompt_service import (
    SCENE_WIDE_SOURCE_TYPE,
    build_scene_wide_item,
    has_scene_wide_item,
)
from services.storyboard_spatial.scene_photo_wide_service import (
    find_usable_scene_wide as real_find_usable_scene_wide,
)
from services.storyboard_spatial.scene_plate_angle_cache import scene_photo_wide_record

# shot_conformity 包 __init__ → api.py 依赖 enterprise（CI 干净检出不含该目录）：
# 顶层裸 import 会让 unittest.TestLoader 把整模块记成 _FailedTest（同 test_shot_conformity_review.py）。
try:
    import services.shot_conformity.inputs as inputs_mod
    import services.shot_conformity.judge as judge_mod
except ModuleNotFoundError as exc:
    if exc.name != "enterprise":
        raise
    inputs_mod = judge_mod = None

_HAS_SHOT_CONFORMITY = inputs_mod is not None

_LOCATION = {"id": 6951, "name": "夏朋捷府邸门厅", "reference_image": "/upload/location/pic/main.png"}
_WIDE_URL = "/upload/location/wide/scene_photo_wide_test.jpg"
_TOPVIEW_URL = "/upload/location/topview/scene_photo_topview_x.png"
_THREE_URL = "/upload/three/shot3d.png"
_PLAN_URL = "/upload/topview/bird.png"


def _location_item():
    return {"type": "场景", "source_type": "location", "name": _LOCATION["name"], "url": "/upload/location/pic/main.png"}


def _character_item():
    return {"type": "角色", "source_type": "character", "name": "夏朋捷太太", "url": "/upload/character/pic/mrs.png"}


def _prop_item():
    return {"type": "道具", "source_type": "prop", "name": "公案", "url": "/upload/prop/pic/desk.png"}


def test_item_builder_and_has_helper():
    item = build_scene_wide_item(_LOCATION, {"url": _WIDE_URL})
    assert item["source_type"] == SCENE_WIDE_SOURCE_TYPE == "scene_photo_wide"
    assert item["name"] == "夏朋捷府邸门厅" and item["url"] == _WIDE_URL
    assert has_scene_wide_item([item]) is True
    assert has_scene_wide_item([_location_item()]) is False
    assert build_scene_wide_item(_LOCATION, None) is None
    assert build_scene_wide_item(_LOCATION, {"url": "  "}) is None


# ==================== _apply_scene_wide 单测 ====================

def test_apply_wide_inserts_after_topview_before_roles_props(monkeypatch):
    monkeypatch.setattr(cli_mod, "find_usable_scene_wide", lambda loc: {"url": _WIDE_URL})
    items = [
        {"type": "3D空间构图", "source_type": "three_shot", "url": "/upload/three.png"},
        {"type": "3D俯视鸟瞰", "source_type": "shot_top_view", "url": "/upload/bird.png"},
        {"type": "场景顶视图", "source_type": "scene_photo_top_view", "url": _TOPVIEW_URL},
        _character_item(), _prop_item(),
    ]
    state = StoryboardAgentCliService()._apply_scene_wide(items, _LOCATION, scene_id=1)
    assert state["status"] == "ready"
    assert [i["source_type"] for i in items] == [
        "three_shot", "shot_top_view", "scene_photo_top_view", SCENE_WIDE_SOURCE_TYPE, "character", "prop",
    ]


def test_apply_wide_missing_triggers_background_without_waiting(monkeypatch):
    triggered = []
    monkeypatch.setattr(cli_mod, "find_usable_scene_wide", lambda loc: None)
    monkeypatch.setattr(
        cli_mod, "schedule_auto_generate_scene_wide",
        lambda lid, auth_token="": triggered.append((str(lid), auth_token)),
    )
    items = [_character_item()]
    state = StoryboardAgentCliService()._apply_scene_wide(
        items, _LOCATION, scene_id=1, auth_token="tok",
    )
    assert state == {"status": "fallback", "location_id": "6951"}
    assert triggered == [("6951", "tok")]
    assert items == [_character_item()]


def test_apply_wide_flag_off_or_plate_disabled(monkeypatch):
    monkeypatch.setattr(cli_mod, "find_usable_scene_wide", lambda loc: {"url": _WIDE_URL})
    monkeypatch.setattr(StoryboardFeatureFlags, "SCENE_WIDE_REFERENCE_ENABLED", False)
    items = [_character_item()]
    svc = StoryboardAgentCliService()
    assert svc._apply_scene_wide(items, _LOCATION)["status"] == "disabled"
    assert items == [_character_item()]

    monkeypatch.setattr(StoryboardFeatureFlags, "SCENE_WIDE_REFERENCE_ENABLED", True)
    assert svc._apply_scene_wide(items, _LOCATION, enabled_by_plate=False)["status"] == "disabled"
    assert items == [_character_item()]


def test_community_facade_fail_open(monkeypatch):
    monkeypatch.setattr(spatial_facade, "get_spatial_provider", lambda: None)
    assert spatial_facade.scene_wide_state(_LOCATION) == {"status": "disabled"}
    assert spatial_facade.find_usable_scene_wide(_LOCATION) is None
    assert spatial_facade.schedule_auto_generate_scene_wide(6951) is None
    assert spatial_facade.is_scene_wide_inflight(6951) is False
    assert spatial_facade.generate_scene_wide_sync(6951)["status"] == "disabled"


# ==================== generate_image 端到端（捕获提交器） ====================

class _FakeSubmitter:
    def __init__(self):
        self.calls = {}

    def image_edit(self, **kwargs):
        self.calls["image_edit"] = kwargs
        return {"project_ids": [900], "asset_ids": [901], "selected_asset_id": None}

    def text_to_image(self, **kwargs):
        self.calls["text_to_image"] = kwargs
        return {"project_ids": [900], "asset_ids": [901], "selected_asset_id": None}


def _patch_generate(monkeypatch, context, *, wide_entry={"url": _WIDE_URL}, top_entry={"url": _TOPVIEW_URL}, three_ref=True):
    submitter = _FakeSubmitter()
    svc = StoryboardAgentCliService.__new__(StoryboardAgentCliService)
    svc.submitter = submitter
    monkeypatch.setattr(StoryboardFeatureFlags, "SCENE_WIDE_REFERENCE_ENABLED", True)
    monkeypatch.setattr(StoryboardFeatureFlags, "SHOT_TOP_VIEW_ALWAYS_INJECT", True)
    monkeypatch.setattr(StoryboardFeatureFlags, "SCENE_PLATE_INJECTION_ENABLED", False)
    monkeypatch.setattr(cli_mod, "find_usable_scene_wide", lambda loc: wide_entry)
    monkeypatch.setattr(cli_mod, "find_usable_photo_topview", lambda loc: top_entry)
    monkeypatch.setattr(
        cli_mod, "build_shot_top_view_item",
        lambda p: {"type": "3D俯视鸟瞰", "source_type": "shot_top_view", "url": _PLAN_URL},
    )
    monkeypatch.setattr(
        StoryboardAgentCliService, "_three_shot_ref_item",
        lambda self, p: ({"type": "3D空间构图", "source_type": "three_shot", "url": _THREE_URL} if three_ref else None),
    )
    monkeypatch.setattr(
        StoryboardAgentCliService, "_chain_actor_supplement_block", lambda self, *a, **k: "",
    )
    monkeypatch.setattr(svc, "_finalize_submission", lambda **kwargs: {"success": True})
    monkeypatch.setattr(
        StoryboardAgentCliService, "scene_context",
        lambda self, scene_id, user_id=None: context,
    )
    monkeypatch.setattr(
        StoryboardAgentCliService, "_check_location_grid_readiness",
        lambda self, ctx, sequence_mode=None, force_bypass=False: None,
    )
    monkeypatch.setattr(cli_mod, "_build_cli_generation_snapshots", lambda *a, **k: {})
    return svc, submitter


def _context(**overrides):
    ctx = {
        "storyboard": {"id": 155, "world_id": 316, "workflow_ratio": "16:9", "style": ""},
        "image_prompt": "分镜1\n门厅里两人对峙",
        "prompt_json": {"scene_desc": "门厅里两人对峙"},
        "location": dict(_LOCATION),
        "reference_image_items": [_character_item(), _prop_item(), _location_item()],
    }
    ctx.update(overrides)
    return ctx


def test_generate_image_order_usage_note_and_video_isolation(monkeypatch):
    ctx = _context()
    original_items = list(ctx["reference_image_items"])
    svc, submitter = _patch_generate(monkeypatch, ctx)

    submission = svc.generate_image(3645, 2, auth_token="t", mode="image_edit", asset_type="first_frame")
    sent_urls = submitter.calls["image_edit"]["image_url"].split(",")
    assert [u.split("/upload/")[-1] for u in sent_urls] == [
        "three/shot3d.png",
        "topview/bird.png",
        "location/topview/scene_photo_topview_x.png",
        "location/wide/scene_photo_wide_test.jpg",
        "character/pic/mrs.png",
        "prop/pic/desk.png",
    ], sent_urls
    prompt = submitter.calls["image_edit"]["prompt"]
    assert SCENE_WIDE_USAGE_NOTE in prompt
    assert "场景宽幅环境图" in prompt
    assert "scene_photo_wide" not in submission

    # 视频 multi-reference 读的是 scene_context.reference_image_items：不含宽幅图
    assert ctx["reference_image_items"] == original_items
    video_urls, _ = svc._collect_video_reference_bundle(ctx, "multi_reference")
    assert all("scene_photo_wide" not in u for u in video_urls)


def test_generate_image_missing_wide_falls_back_unchanged(monkeypatch):
    triggered = []
    svc, submitter = _patch_generate(monkeypatch, _context(), wide_entry=None)
    monkeypatch.setattr(
        cli_mod, "schedule_auto_generate_scene_wide",
        lambda lid, auth_token="": triggered.append(str(lid)),
    )
    submission = svc.generate_image(3645, 2, auth_token="t", mode="image_edit", asset_type="first_frame")
    sent_urls = submitter.calls["image_edit"]["image_url"].split(",")
    assert all("scene_photo_wide" not in u for u in sent_urls)
    assert SCENE_WIDE_USAGE_NOTE not in submitter.calls["image_edit"]["prompt"]
    assert triggered == ["6951"]
    assert submission["scene_photo_wide"] == {"status": "fallback", "location_id": "6951"}


def test_generate_image_suppress_scene_plate_drops_location_and_wide(monkeypatch):
    svc, submitter = _patch_generate(monkeypatch, _context())
    svc.generate_image(
        3645, 2, auth_token="t", mode="image_edit", asset_type="first_frame",
        suppress_scene_plate=True,
    )
    sent_urls = submitter.calls["image_edit"]["image_url"].split(",")
    assert all("scene_photo_wide" not in u and "main.png" not in u for u in sent_urls)
    assert SCENE_WIDE_USAGE_NOTE not in submitter.calls["image_edit"]["prompt"]


def test_generate_image_door_conflict_drops_location_and_wide_keeps_topview(monkeypatch):
    ctx = _context(image_prompt="分镜1\n【门窗状态】门关闭")
    svc, submitter = _patch_generate(monkeypatch, ctx)
    svc.generate_image(3645, 2, auth_token="t", mode="image_edit", asset_type="first_frame")
    sent_urls = submitter.calls["image_edit"]["image_url"].split(",")
    assert any("topview/scene_photo_topview_x.png" in u for u in sent_urls)
    assert all("scene_photo_wide" not in u and "location/pic/main.png" not in u for u in sent_urls)
    assert SCENE_WIDE_USAGE_NOTE not in submitter.calls["image_edit"]["prompt"]


def test_generate_image_limit_drops_wide_first(monkeypatch):
    extra_chars = [
        {"type": "角色", "source_type": "character", "name": f"角色{i}", "url": f"/upload/character/pic/c{i}.png"}
        for i in range(9)
    ]
    ctx = _context(reference_image_items=extra_chars + [_location_item()])
    svc, submitter = _patch_generate(monkeypatch, ctx)
    monkeypatch.setattr(cli_mod, "IMAGE_EDIT_MAX_REFERENCE_IMAGES", 12)
    svc.generate_image(3645, 2, auth_token="t", mode="image_edit", asset_type="first_frame")
    sent_urls = submitter.calls["image_edit"]["image_url"].split(",")
    # 3D截图 + 鸟瞰 + 顶视图 + 9角色 共 12 张保住；第 13 张宽幅图被丢弃
    assert len(sent_urls) == 12
    assert all("scene_photo_wide" not in u for u in sent_urls)
    assert sum("c" in u and "character/pic" in u for u in sent_urls) == 9


# ==================== 审查同图（严格按当次实发参考图） ====================

def _location_with_usable_wide(monkeypatch):
    """构造 DB 当前确有「可用」宽幅图的 location，并证明真实查询能查到它。"""
    monkeypatch.setattr(StoryboardFeatureFlags, "SCENE_WIDE_REFERENCE_ENABLED", True)
    photo = _LOCATION["reference_image"]
    entry = scene_photo_wide_record(_WIDE_URL, photo, ratio="21:9")
    location = dict(_LOCATION, reference_images=[entry])
    assert real_find_usable_scene_wide(location)["url"] == _WIDE_URL
    return location


def _patch_review_context(monkeypatch, location, directive="构图事实"):
    scene = {
        "id": 963, "storyboard_id": 24,
        "prompt_json": {
            "three_scene_code": "startScene('门厅');\nsetCamera(1, 1.6, 0.5, 1, 1.5, -2, 45);",
            "three_shot_ref_image": _THREE_URL,
        },
    }

    class _Cli:
        def scene_context(self, scene_id):
            return {
                "reference_image_items": [
                    {"source_type": "three_shot", "url": _THREE_URL},
                    {"source_type": "location", "url": "/upload/location/pic/main.png"},
                ],
                "location": location,
            }

    monkeypatch.setattr(inputs_mod, "StoryboardAgentCliService", lambda: _Cli())
    monkeypatch.setattr(inputs_mod, "build_directive_for_scene", lambda *a, **k: (directive, {}, {}))
    monkeypatch.setattr(inputs_mod, "build_shot_plan_item", lambda *a, **k: None)
    monkeypatch.setattr(inputs_mod, "build_shot_top_view_item", lambda p: {"url": _PLAN_URL})
    monkeypatch.setattr(inputs_mod, "load_location_glb_boxes", lambda loc: None)
    monkeypatch.setattr(inputs_mod, "resolve_three_shot_actor_visibility", lambda *a, **k: None)
    return scene


@pytest.mark.skipif(not _HAS_SHOT_CONFORMITY, reason="需要 enterprise 包（CI 测试镜像未提供）")
@pytest.mark.parametrize("case", ["late_generated", "dropped_by_limit_or_gate", "not_passed"])
def test_review_inputs_omits_wide_not_sent_in_generation(monkeypatch, case):
    """DB 当前已有可用 wide，但当次成图生成时未实发 → 审查绝不带 wide。

    覆盖原 bug 主路径：生图时 wide 未就绪本次不加、后台随后落库，审查时现查 DB 误带；
    以及生图超上限/门冲突/suppress 摘掉 wide 后审查又复刻失败误带。
    """
    location = _location_with_usable_wide(monkeypatch)
    scene = _patch_review_context(
        monkeypatch, location,
        # 即使构图指令带结构标记，只要当次实发里有 wide 也不该由审查侧乱剪（见下条用例）；
        # 这里反向验证「当次实发无 wide 时，指令没标记也不会凭空加图」。
        directive="构图事实",
    )
    gen_refs = {
        "late_generated": [_THREE_URL, "/upload/location/pic/main.png", _TOPVIEW_URL],
        # 前缀边界：不能误认非本目录的相似路径
        "dropped_by_limit_or_gate": [
            _THREE_URL, "/upload/location/wide_extra/not_wide.jpg", "/upload/location/wide",
        ],
        "not_passed": [_THREE_URL],
    }[case]
    kwargs = {} if case == "not_passed" else {"generation_ref_urls": gen_refs}

    review_inputs = inputs_mod.build_review_inputs(
        scene, scene["prompt_json"], {"id": 24, "workflow_ratio": "16:9"},
        shot_url="/upload/shot.png", chain_codes=[], **kwargs,
    )
    assert review_inputs.wide_scene_url == ""
    assert all(e["key"] != "wide_scene" for e in judge_mod.plan_images(review_inputs))


@pytest.mark.skipif(not _HAS_SHOT_CONFORMITY, reason="需要 enterprise 包（CI 测试镜像未提供）")
def test_review_inputs_uses_exact_wide_sent_at_generation(monkeypatch):
    """当次实发了 wide → 审查带当次那张；即使 DB 已换源重做或带 host 绝对 URL 也不串图。"""
    location = _location_with_usable_wide(monkeypatch)  # DB 当前可用的是 _WIDE_URL
    scene = _patch_review_context(
        monkeypatch, location, directive="构图事实 【空间结构】墙A",
    )
    sent_wide = "https://api.example.com/upload/location/wide/scene_photo_wide_old.jpg"
    review_inputs = inputs_mod.build_review_inputs(
        scene, scene["prompt_json"], {"id": 24, "workflow_ratio": "16:9"},
        shot_url="/upload/shot.png", chain_codes=[],
        generation_ref_urls=[_THREE_URL, sent_wide],
    )
    # 用当次 image_path 里那张原 URL，不用 DB 现存的 _WIDE_URL；directive 带标记也不误剪
    assert review_inputs.wide_scene_url == sent_wide
    wide_entries = [e for e in judge_mod.plan_images(review_inputs) if e["key"] == "wide_scene"]
    assert len(wide_entries) == 1 and wide_entries[0]["url"] == sent_wide
    assert "球面展开全景投影" in wide_entries[0]["caption"]
