"""场景顶视图（照片衍生）注入与「未就绪」回退提示测试。

真机 2026-12-11 故事板 155：批量生图时两个场景的顶视图都还没生成好，后端静默
回退默认场景照片，门状态剪枝再把默认照片摘掉——用户完全不知道这次生图没有
场景参考。修复后回退状态随提交结果回传（``scene_photo_topview.status=fallback``），
前端据此给出提示。

覆盖：
- 就绪：场景项整项换成顶视图项（source_type=scene_photo_top_view），返回 ready；
- 未就绪：保留默认照片、触发一次后台生成、返回 fallback；
- 无场景 / 开关关闭：不触发、不改清单；
- generate_image：回退状态随 submission 回传，就绪时不带。
"""
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import services.storyboard_agent_cli_service as cli_mod
from config.constant import StoryboardFeatureFlags
from services.storyboard_agent_cli_service import StoryboardAgentCliService
from services.storyboard_reference_prompt_service import SCENE_PHOTO_TOPVIEW_SOURCE_TYPE

_LOCATION = {"id": 6951, "name": "夏朋捷府邸门厅"}
_TOPVIEW_URL = "/upload/location/topview/scene_photo_topview_x.png"


def _location_item():
    return {
        "type": "场景",
        "source_type": "location",
        "name": _LOCATION["name"],
        "url": "/upload/location/pic/main.png",
    }


def _character_item():
    return {
        "type": "角色",
        "source_type": "character",
        "name": "夏朋捷太太",
        "url": "/upload/character/pic/mrs.png",
    }


# ==================== _apply_scene_photo_topview ====================

def test_ready_replaces_location_item_with_topview(monkeypatch):
    monkeypatch.setattr(
        cli_mod, "find_usable_photo_topview", lambda location: {"url": _TOPVIEW_URL}
    )
    items = [_location_item(), _character_item()]

    state = StoryboardAgentCliService()._apply_scene_photo_topview(
        items, _LOCATION, insert_at=0, scene_id=1
    )

    assert state["status"] == "ready"
    assert state["location_id"] == "6951"
    assert items[0]["source_type"] == SCENE_PHOTO_TOPVIEW_SOURCE_TYPE
    assert items[0]["url"].endswith(_TOPVIEW_URL)
    # 默认照片整项摘掉，角色项原样保留
    assert all(item.get("source_type") != "location" for item in items)
    assert len(items) == 2


def test_fallback_keeps_default_photo_and_triggers_generation(monkeypatch):
    triggered = []
    monkeypatch.setattr(cli_mod, "find_usable_photo_topview", lambda location: None)
    monkeypatch.setattr(
        cli_mod,
        "schedule_auto_generate_photo_top_view",
        lambda location_id, auth_token="": triggered.append((location_id, auth_token)),
    )
    items = [_location_item()]

    state = StoryboardAgentCliService()._apply_scene_photo_topview(
        items, _LOCATION, insert_at=0, scene_id=1, auth_token="tok"
    )

    assert state == {"status": "fallback", "location_id": "6951"}
    assert triggered == [("6951", "tok")]
    assert items == [_location_item()]


def test_without_location_is_skipped(monkeypatch):
    triggered = []
    monkeypatch.setattr(
        cli_mod,
        "schedule_auto_generate_photo_top_view",
        lambda *args, **kwargs: triggered.append(args),
    )
    items = [_location_item()]

    state = StoryboardAgentCliService()._apply_scene_photo_topview(
        items, None, insert_at=0, scene_id=1
    )

    assert state == {"status": "skipped"}
    assert triggered == []
    assert items == [_location_item()]


def test_flag_off_is_noop(monkeypatch):
    monkeypatch.setattr(StoryboardFeatureFlags, "SCENE_PHOTO_TOPVIEW_ENABLED", False)
    items = [_location_item()]

    state = StoryboardAgentCliService()._apply_scene_photo_topview(
        items, _LOCATION, insert_at=0, scene_id=1
    )

    assert state == {"status": "disabled"}
    assert items == [_location_item()]


# ==================== generate_image 回传 ====================

class _FakeSubmitter:
    def __init__(self):
        self.calls = {}

    def image_edit(self, **kwargs):
        self.calls["image_edit"] = kwargs
        return {"project_ids": [900], "asset_ids": [901], "selected_asset_id": None}

    def text_to_image(self, **kwargs):
        self.calls["text_to_image"] = kwargs
        return {"project_ids": [900], "asset_ids": [901], "selected_asset_id": None}


def _patch_generate(monkeypatch, context):
    submitter = _FakeSubmitter()
    svc = StoryboardAgentCliService.__new__(StoryboardAgentCliService)
    svc.submitter = submitter
    monkeypatch.setattr(svc, "_finalize_submission", lambda **kwargs: {"success": True})
    monkeypatch.setattr(
        StoryboardAgentCliService,
        "scene_context",
        lambda self, scene_id, user_id=None: dict(context),
    )
    monkeypatch.setattr(
        StoryboardAgentCliService,
        "_check_location_grid_readiness",
        lambda self, ctx, sequence_mode=None, force_bypass=False: None,
    )
    monkeypatch.setattr(cli_mod, "_build_cli_generation_snapshots", lambda *a, **k: {})
    return svc, submitter


def _context():
    return {
        "storyboard": {"id": 155, "world_id": 316, "workflow_ratio": "16:9", "style": ""},
        "image_prompt": "分镜1\n门厅里两人对峙",
        "prompt_json": {"scene_desc": "门厅里两人对峙"},
        "location": dict(_LOCATION),
        "reference_image_items": [_location_item(), _character_item()],
    }


def test_generate_image_returns_fallback_state(monkeypatch):
    monkeypatch.setattr(cli_mod, "find_usable_photo_topview", lambda location: None)
    monkeypatch.setattr(
        cli_mod, "schedule_auto_generate_photo_top_view", lambda *a, **k: None
    )
    svc, _submitter = _patch_generate(monkeypatch, _context())

    submission = svc.generate_image(
        3645, 2, auth_token="t", mode="auto", asset_type="first_frame"
    )

    assert submission["scene_photo_topview"] == {
        "status": "fallback",
        "location_id": "6951",
    }


def test_generate_image_omits_state_when_topview_ready(monkeypatch):
    monkeypatch.setattr(
        cli_mod, "find_usable_photo_topview", lambda location: {"url": _TOPVIEW_URL}
    )
    svc, submitter = _patch_generate(monkeypatch, _context())

    submission = svc.generate_image(
        3645, 2, auth_token="t", mode="auto", asset_type="first_frame"
    )

    assert "scene_photo_topview" not in submission
    sent = submitter.calls["image_edit"]["image_url"].split(",")
    assert any(url.endswith(_TOPVIEW_URL) for url in sent), sent
    assert not any(url.endswith("/upload/location/pic/main.png") for url in sent), sent
