from pathlib import Path
import sys
import asyncio
from types import SimpleNamespace

import pytest
from fastapi.responses import JSONResponse

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from api import storyboard as storyboard_api


class _FakeRequest:
    def __init__(self, payload):
        self.payload = payload

    async def json(self):
        return self.payload


def _scene():
    return SimpleNamespace(
        id=11,
        storyboard_id=22,
        video_type="video",
        video_prompt="固定镜头，人物抬头",
        duration=5,
        video_config_json=None,
        selected_first_frame_id=None,
        selected_last_frame_id=None,
    )


def _patch_successful_submission(monkeypatch, created):
    scene = _scene()
    sb = SimpleNamespace(id=22, world_id=2, workflow_ratio="16:9", style="")

    async def fake_ensure_access(*_args, **_kwargs):
        return scene, None

    async def fake_recalc(*_args, **_kwargs):
        return None

    async def fake_deduct(*_args, **_kwargs):
        return True, "ok"

    monkeypatch.setattr(storyboard_api, "_ensure_scene_access", fake_ensure_access)
    monkeypatch.setattr(storyboard_api, "recalc_scene_duration_if_all_completed", fake_recalc)
    monkeypatch.setattr(storyboard_api, "_deduct_computing_power", fake_deduct)
    monkeypatch.setattr(storyboard_api.StoryboardModel, "get_by_id", lambda _id: sb)
    monkeypatch.setattr(storyboard_api.StoryboardSceneModel, "update", lambda *_a, **_k: 1)
    monkeypatch.setattr(storyboard_api, "_merge_scene_video_config_json", lambda *_a, **_k: {})
    monkeypatch.setattr(storyboard_api, "_resolve_storyboard_video_duration_seconds", lambda *_a, **_k: 5)
    monkeypatch.setattr(storyboard_api, "_video_resolution_options_from_task", lambda *_a, **_k: ([], None))
    monkeypatch.setattr(
        storyboard_api,
        "_resolve_storyboard_generation_snapshot_sync",
        lambda *_a, **_k: {
            "task_id": 34,
            "ratio": "16:9",
            "duration_seconds": 5,
            "resolution": None,
            "image_mode": "first_last_frame",
        },
    )

    video_config = SimpleNamespace(
        key="test-video-model",
        supported_durations=[5],
        get_computing_power=lambda **_kwargs: 7,
    )
    monkeypatch.setattr(storyboard_api.UnifiedConfigRegistry, "get_by_id", lambda _id: video_config)
    monkeypatch.setattr(
        "task.visual_drivers.VideoDriverFactory.resolve_implementation_for_user",
        lambda *_a, **_k: ("test_impl", None),
    )
    monkeypatch.setattr("config.unified_config.get_implementation_id", lambda _name: 1)
    monkeypatch.setattr(
        "task.pipeline_processor.PipelineProcessor.needs_h3_atomic_param_prepare",
        lambda _task_type: False,
    )
    monkeypatch.setattr(storyboard_api, "_storyboard_needs_face_mask_pipeline", lambda **_kwargs: False)

    def fake_create(**kwargs):
        created.update(kwargs)
        return 901

    monkeypatch.setattr(storyboard_api.AIToolsModel, "create", fake_create)
    monkeypatch.setattr(storyboard_api.TasksModel, "create", lambda **_kwargs: 1)
    monkeypatch.setattr(storyboard_api.StoryboardSceneAssetModel, "create", lambda **_kwargs: 55)
    return scene


@pytest.mark.parametrize("payload_kind", ["explicit_frame_fields", "ordered_reference_urls"])
def test_first_last_uses_request_slot_without_selected_scene_asset(monkeypatch, payload_kind):
    created = {}
    _patch_successful_submission(monkeypatch, created)
    first = "https://cdn.test/upload/first.png"
    last = "https://cdn.test/upload/last.png"
    payload = {
        "task_type": 34,
        "prompt": "固定镜头，人物抬头",
        "image_mode": "first_last_frame",
        "ratio": "16:9",
    }
    if payload_kind == "explicit_frame_fields":
        payload.update({"frame_first_url": first, "frame_last_url": last})
    else:
        payload["reference_image_urls"] = [first, last]

    endpoint = storyboard_api.generate_scene_video.__wrapped__
    response = asyncio.run(endpoint(_FakeRequest(payload), 11, 7))

    assert isinstance(response, JSONResponse)
    assert response.status_code == 200, response.body.decode("utf-8")
    assert created["image_path"] == f"{first},{last}"
    assert created["type"] == 34


def test_selected_first_asset_fallback_remains_compatible(monkeypatch):
    created = {}
    scene = _patch_successful_submission(monkeypatch, created)
    scene.selected_first_frame_id = 101
    selected_url = "https://cdn.test/upload/selected-first.png"
    monkeypatch.setattr(
        storyboard_api.StoryboardSceneAssetModel,
        "get_by_id",
        lambda _asset_id: SimpleNamespace(result_url=selected_url, ai_tool_id=None),
    )
    payload = {
        "task_type": 34,
        "prompt": "测试",
        "image_mode": "first_last_frame",
    }

    endpoint = storyboard_api.generate_scene_video.__wrapped__
    response = asyncio.run(endpoint(_FakeRequest(payload), 11, 7))

    assert response.status_code == 200, response.body.decode("utf-8")
    assert created["image_path"] == selected_url


def test_explicit_empty_first_slot_is_rejected_even_if_scene_has_selected_asset(monkeypatch):
    scene = _scene()
    scene.selected_first_frame_id = 101

    async def fake_ensure_access(*_args, **_kwargs):
        return scene, None

    monkeypatch.setattr(storyboard_api, "_ensure_scene_access", fake_ensure_access)
    payload = {
        "task_type": 34,
        "prompt": "测试",
        "image_mode": "first_last_frame",
        "frame_first_url": "",
        "frame_last_url": "",
    }

    endpoint = storyboard_api.generate_scene_video.__wrapped__
    response = asyncio.run(endpoint(_FakeRequest(payload), 11, 7))

    assert response.status_code == 400
    assert "首帧图片" in response.body.decode("utf-8")
