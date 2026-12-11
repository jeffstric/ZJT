"""异步 3D 任务服务（spatial_3d_task_service）单元测试。

覆盖 storyboard_spatial_prompt_plan.md P2 的关键守卫：
- create_for_storyboard：开关/商业门/无待生成镜三重门控 + 写回保护快照；
- spatial_3d_status：逐镜状态映射（three_scene_code → ready，progress 覆盖）；
- _write_back_shot：update_at 快照守卫 + video_prompt 派生段幂等追加。

不读库、不调模型：全部 DB 模型 monkeypatch（类属性替换）。
"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from config.constant import SpatialPromptConstants
from services.spatial_3d_task_service import (
    create_for_storyboard,
    spatial_3d_async_enabled,
    spatial_3d_status,
    _write_back_shot,
)


SCENE_SNAPSHOT_KEY = SpatialPromptConstants.SCENE_SNAPSHOT_CONFIG_KEY


def _scene(scene_id, *, sort_order=1.0, code="", spatial_prompt="机位在门口", update_at="2026-12-11 10:00:00", video_prompt=""):
    prompt = {"spatial_prompt": spatial_prompt}
    if code:
        prompt["three_scene_code"] = code
    return SimpleNamespace(
        id=scene_id, sort_order=sort_order, update_at=update_at,
        prompt_json=prompt, video_prompt=video_prompt,
    )


@pytest.fixture(autouse=True)
def _enable_spatial_prompt(monkeypatch):
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_PROMPT_ENABLED", True)
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_3D_ASYNC_ENABLED", True)


# ----------------------------- 创建门控 -----------------------------

def test_async_disabled_returns_none_without_db(monkeypatch):
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_3D_ASYNC_ENABLED", False)

    def _boom(*args, **kwargs):
        raise AssertionError("开关关闭时不允许触库")

    monkeypatch.setattr("model.spatial_3d_task.Spatial3dTaskModel.create_task", _boom)
    assert create_for_storyboard(1, 2) is None
    assert spatial_3d_async_enabled() is False


def test_create_without_commercial_access_returns_none(monkeypatch):
    import services.storyboard_spatial.provider as provider_module

    monkeypatch.setattr(provider_module, "is_available", lambda: False)
    assert create_for_storyboard(1, 2) is None


def test_create_skips_when_no_pending_shots(monkeypatch):
    import services.storyboard_spatial.provider as provider_module

    monkeypatch.setattr(provider_module, "is_available", lambda: True)
    scenes = [_scene(11, code="setCamera(0, 1.6, 3, 0, 1.2, 0, 45);"), _scene(12, code="x")]
    monkeypatch.setattr(
        "model.storyboard_scene.StoryboardSceneModel.list_by_storyboard",
        lambda storyboard_id: scenes,
    )
    assert create_for_storyboard(1, 2) is None


def test_create_records_update_at_snapshots_for_pending_shots(monkeypatch):
    import services.storyboard_spatial.provider as provider_module

    monkeypatch.setattr(provider_module, "is_available", lambda: True)
    scenes = [
        _scene(11, sort_order=0.0, update_at="old-11"),
        _scene(12, sort_order=1.0, code="setCamera(0, 1.6, 3, 0, 1.2, 0, 45);"),
        _scene(13, sort_order=2.0, update_at="old-13"),
    ]
    monkeypatch.setattr(
        "model.storyboard_scene.StoryboardSceneModel.list_by_storyboard",
        lambda storyboard_id: scenes,
    )
    captured = {}

    def _fake_create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(id=9)

    monkeypatch.setattr(
        "model.spatial_3d_task.Spatial3dTaskModel.create_task", _fake_create,
    )
    task = create_for_storyboard(1, 2, auth_token="tok", request={"model": "m"})
    assert getattr(task, "id") == 9
    # 只给待生成镜记快照（已有代码的 12 不写回，不需要保护）
    assert captured["config"][SCENE_SNAPSHOT_KEY] == {
        "11": "old-11", "13": "old-13",
    }
    assert captured["total_shots"] == 2
    assert captured["storyboard_id"] == 1
    assert captured["user_id"] == 2
    assert captured["auth_token"] == "tok"


# ----------------------------- 状态映射 -----------------------------

def test_status_maps_code_presence_to_shot_states(monkeypatch):
    scenes = [
        _scene(11, sort_order=0.0),
        _scene(12, sort_order=1.0, code="setCamera(0, 1.6, 3, 0, 1.2, 0, 45);"),
    ]
    monkeypatch.setattr(
        "model.storyboard_scene.StoryboardSceneModel.list_by_storyboard",
        lambda storyboard_id: scenes,
    )
    monkeypatch.setattr(
        "model.spatial_3d_task.Spatial3dTaskModel.get_active_by_storyboard",
        lambda storyboard_id: None,
    )
    payload = spatial_3d_status(1)
    assert payload["enabled"] is True
    assert payload["task"] is None
    assert payload["shots"] == {
        11: SpatialPromptConstants.SHOT_STATE_PENDING,
        12: SpatialPromptConstants.SHOT_STATE_READY,
    }


def test_status_progress_overrides_base_state(monkeypatch):
    scenes = [_scene(11), _scene(12)]
    monkeypatch.setattr(
        "model.storyboard_scene.StoryboardSceneModel.list_by_storyboard",
        lambda storyboard_id: scenes,
    )
    task = SimpleNamespace(
        id=5, status=SpatialPromptConstants.STATUS_RUNNING,
        phase=SpatialPromptConstants.PHASE_GENERATING,
        total_shots=2, done_shots=0, failed_shots=0,
        last_error_code=None, last_error_message=None,
        progress={
            "11": {"state": SpatialPromptConstants.SHOT_STATE_RUNNING},
            "12": {"state": SpatialPromptConstants.SHOT_STATE_FAILED},
        },
    )
    monkeypatch.setattr(
        "model.spatial_3d_task.Spatial3dTaskModel.get_active_by_storyboard",
        lambda storyboard_id: task,
    )
    payload = spatial_3d_status(1)
    assert payload["shots"] == {
        11: SpatialPromptConstants.SHOT_STATE_RUNNING,
        12: SpatialPromptConstants.SHOT_STATE_FAILED,
    }
    assert payload["task"]["id"] == 5
    assert payload["task"]["status"] == SpatialPromptConstants.STATUS_RUNNING


# ----------------------------- 写回守卫 -----------------------------

def _patch_write_back_models(monkeypatch, scene, affected, *, latest=None):
    calls = {}

    def _fake_patch(record_id, updates, expected, last_modified_user_id=None, video_prompt=None):
        calls["args"] = (record_id, dict(updates), expected, last_modified_user_id, video_prompt)
        return affected

    monkeypatch.setattr(
        "model.storyboard_scene.StoryboardSceneModel.patch_prompt_json_if_unchanged",
        _fake_patch,
    )
    monkeypatch.setattr(
        "model.storyboard_scene.StoryboardSceneModel.get_by_id",
        lambda record_id: scene if latest is None else latest,
    )
    monkeypatch.setattr(
        "services.spatial_3d_task_service._recomputed_diagnostics",
        lambda *args, **kwargs: [],
    )
    return calls


def test_write_back_appends_derived_video_segment_once(monkeypatch):
    scene = _scene(11, video_prompt="人物对白。")
    calls = _patch_write_back_models(monkeypatch, scene, affected=1)
    monkeypatch.setattr(
        "services.spatial_3d_task_service._derived_video_segment",
        lambda *args, **kwargs: "【机位朝向与背景】后墙在画面中央。",
    )
    outcome = asyncio.run(_write_back_shot(
        scene_id=11, storyboard_id=1, code="setCamera(0, 1.6, 3, 0, 1.2, 0, 45);",
        audit_result=None, snapshots={"11": "old-11"}, user_id=2,
    ))
    assert outcome == "written"
    record_id, updates, expected, user_id, video_prompt = calls["args"]
    assert record_id == 11
    assert updates["three_scene_code"].startswith("setCamera")
    assert updates["three_scene_code_initial"] == updates["three_scene_code"]
    assert expected == "old-11"
    assert user_id == 2
    # 派生段追加在原叙事之后（幂等标记由本函数保证只写一次）
    assert video_prompt == "人物对白。\n【机位朝向与背景】后墙在画面中央。"


def test_write_back_skips_video_segment_when_marker_present(monkeypatch):
    scene = _scene(11, video_prompt="【机位朝向与背景】已有的派生段。")
    calls = _patch_write_back_models(monkeypatch, scene, affected=1)
    monkeypatch.setattr(
        "services.spatial_3d_task_service._derived_video_segment",
        lambda *args, **kwargs: "【机位朝向与背景】重复生成的新段。",
    )
    asyncio.run(_write_back_shot(
        scene_id=11, storyboard_id=1, code="setCamera(0, 1.6, 3, 0, 1.2, 0, 45);",
        audit_result=None, snapshots={"11": "old-11"}, user_id=2,
    ))
    assert calls["args"][4] is None  # video_prompt 不动，避免重复段


def test_write_back_conflict_reports_scene_modified(monkeypatch):
    scene = _scene(11)
    latest = _scene(11, code="setCamera(9, 9, 9, 9, 9, 9, 99);")
    calls = _patch_write_back_models(monkeypatch, scene, affected=0, latest=latest)
    monkeypatch.setattr(
        "services.spatial_3d_task_service._derived_video_segment",
        lambda *args, **kwargs: "",
    )
    outcome = asyncio.run(_write_back_shot(
        scene_id=11, storyboard_id=1, code="setCamera(0, 1.6, 3, 0, 1.2, 0, 45);",
        audit_result=None, snapshots={"11": "old-11"}, user_id=2,
    ))
    assert outcome == "scene_modified"
    # 冲突时不写 video_prompt（叙事可能已被用户改写）
    assert calls["args"][4] is None


def test_write_back_zero_affected_with_same_code_is_idempotent(monkeypatch):
    scene = _scene(11)
    latest = _scene(11, code="setCamera(0, 1.6, 3, 0, 1.2, 0, 45);")
    calls = _patch_write_back_models(monkeypatch, scene, affected=0, latest=latest)
    monkeypatch.setattr(
        "services.spatial_3d_task_service._derived_video_segment",
        lambda *args, **kwargs: "",
    )
    outcome = asyncio.run(_write_back_shot(
        scene_id=11, storyboard_id=1, code="setCamera(0, 1.6, 3, 0, 1.2, 0, 45);",
        audit_result=None, snapshots={"11": "old-11"}, user_id=2,
    ))
    assert outcome == "written"


def test_write_back_missing_scene_raises_lookup_error(monkeypatch):
    monkeypatch.setattr(
        "model.storyboard_scene.StoryboardSceneModel.get_by_id",
        lambda record_id: None,
    )
    with pytest.raises(LookupError):
        asyncio.run(_write_back_shot(
            scene_id=404, storyboard_id=1, code="c",
            audit_result=None, snapshots={}, user_id=2,
        ))
