"""异步 3D 任务服务（spatial_3d_task_service）单元测试。

覆盖 storyboard_spatial_prompt_plan.md P2 的关键守卫：
- create_for_storyboard：开关/商业门/无待生成镜三重门控 + 写回保护快照；
- spatial_3d_status：逐镜状态映射（three_scene_code → ready，progress 覆盖）；
- _write_back_shot：update_at 快照守卫 + video_prompt 派生段幂等追加；
- dict 行形态：list_by_storyboard 返回 to_dict() 行，worker 全链按真实
  scene_id 推进（一 tick 一镜、单镜失败不连坐）。

不读库、不调模型：全部 DB 模型 monkeypatch（类属性替换）。
"""
import asyncio
import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from config.constant import SpatialPromptConstants
from model.storyboard_scene import StoryboardScene
from services.spatial_3d_task_service import (
    _advance_one_shot,
    _derived_video_segment,
    _scene_states,
    _sort_key,
    _update_at_snapshot,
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


# ----------------------------- dict 行形态（list_by_storyboard 的真实返回） -----------------------------

def _scene_row(scene_id, *, sort_order=1.0, code="", spatial_prompt="机位在门口",
               update_at=None, video_prompt=""):
    """list_by_storyboard 的真实行形态：StoryboardScene(**row).to_dict()。

    prompt_json 已解析成 dict、update_at 是 ISO 串——与 get_by_id 的实体形态
    不同。worker 曾整链用 getattr 读这种行，全板分镜 id 折叠成 0（任务只建
    1 镜、逐镜恒报「分镜不存在」、单镜失败连坐全板）。
    """
    prompt = {"spatial_prompt": spatial_prompt}
    if code:
        prompt["three_scene_code"] = code
    return StoryboardScene(
        id=scene_id, storyboard_id=1, sort_order=sort_order, title="", duration=5.0,
        prompt_json=json.dumps(prompt, ensure_ascii=False), video_prompt=video_prompt,
        update_at=update_at or datetime(2026, 12, 15, 10, 11, 12),
    ).to_dict()


def test_dict_rows_keep_every_scene_id_in_sort_and_states():
    rows = [
        _scene_row(13, sort_order=2.0),
        _scene_row(12, sort_order=1.0, code="setCamera(0, 1.6, 3, 0, 1.2, 0, 45);"),
        _scene_row(11, sort_order=0.0),
    ]
    assert [_sort_key(row) for row in rows] == [(2.0, 13), (1.0, 12), (0.0, 11)]
    assert _scene_states(sorted(rows, key=_sort_key)) == {
        11: SpatialPromptConstants.SHOT_STATE_PENDING,
        12: SpatialPromptConstants.SHOT_STATE_READY,
        13: SpatialPromptConstants.SHOT_STATE_PENDING,
    }


def test_create_counts_pending_shots_and_snapshots_per_real_scene_id(monkeypatch):
    import services.storyboard_spatial.provider as provider_module

    monkeypatch.setattr(provider_module, "is_available", lambda: True)
    scenes = [
        _scene_row(11, sort_order=0.0),
        _scene_row(12, sort_order=1.0, code="setCamera(0, 1.6, 3, 0, 1.2, 0, 45);"),
        _scene_row(13, sort_order=2.0, update_at=datetime(2026, 12, 15, 10, 11, 13)),
    ]
    monkeypatch.setattr(
        "model.storyboard_scene.StoryboardSceneModel.list_by_storyboard",
        lambda storyboard_id: scenes,
    )
    captured = {}
    monkeypatch.setattr(
        "model.spatial_3d_task.Spatial3dTaskModel.create_task",
        lambda **kwargs: captured.update(kwargs) or SimpleNamespace(id=9),
    )

    create_for_storyboard(1, 2)

    # 全板 3 镜里 2 镜待生成（旧实现全板折叠成 {0: …}，只建 1 镜的任务）
    assert captured["total_shots"] == 2
    # 快照按真实 scene_id 记；行里的 update_at 是 to_dict 的 ISO 串（T 分隔），
    # 落成 SQL 等值比较用的 MySQL 字面量
    assert captured["config"][SCENE_SNAPSHOT_KEY] == {
        "11": "2026-12-15 10:11:12", "13": "2026-12-15 10:11:13",
    }


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (datetime(2026, 12, 15, 10, 11, 12), "2026-12-15 10:11:12"),
        (datetime(2026, 12, 15, 10, 11, 12, 345678), "2026-12-15 10:11:12.345678"),
        ("2026-12-15T10:11:12", "2026-12-15 10:11:12"),
        ("2026-12-15T10:11:12.345678", "2026-12-15 10:11:12.345678"),
        ("2026-12-15 10:11:12", "2026-12-15 10:11:12"),
        ("old-11", "old-11"),  # 解析不了的原样保留
        (None, ""),
    ],
)
def test_update_at_snapshot_normalizes_to_mysql_literal(value, expected):
    assert _update_at_snapshot(value) == expected


def test_status_reports_every_scene_for_dict_rows(monkeypatch):
    scenes = [
        _scene_row(11, sort_order=0.0),
        _scene_row(12, sort_order=1.0, code="setCamera(0, 1.6, 3, 0, 1.2, 0, 45);"),
        _scene_row(13, sort_order=2.0),
    ]
    monkeypatch.setattr(
        "model.storyboard_scene.StoryboardSceneModel.list_by_storyboard",
        lambda storyboard_id: scenes,
    )
    monkeypatch.setattr(
        "model.spatial_3d_task.Spatial3dTaskModel.get_active_by_storyboard",
        lambda storyboard_id: None,
    )
    assert spatial_3d_status(1)["shots"] == {
        11: SpatialPromptConstants.SHOT_STATE_PENDING,
        12: SpatialPromptConstants.SHOT_STATE_READY,
        13: SpatialPromptConstants.SHOT_STATE_PENDING,
    }


def _patch_worker_deps(monkeypatch, scenes, task, *, generate_impl):
    """worker 一 tick 推进所需的全部外部依赖打桩；返回调用记录。"""
    import services.storyboard_spatial.provider as provider_module

    calls = {"generated": [], "written": []}
    monkeypatch.setattr(provider_module, "is_available", lambda: True)
    monkeypatch.setattr(
        "model.storyboard.StoryboardModel.get_by_id",
        lambda storyboard_id: SimpleNamespace(id=storyboard_id, workflow_ratio="16:9"),
    )
    monkeypatch.setattr(
        "model.storyboard_scene.StoryboardSceneModel.list_by_storyboard",
        lambda storyboard_id: list(scenes),
    )

    async def _fake_generate(**kwargs):
        calls["generated"].append(kwargs["scene_id"])
        return await generate_impl(kwargs["scene_id"])

    async def _fake_write_back(**kwargs):
        calls["written"].append(kwargs["scene_id"])
        return "written"

    def _fake_save_progress(record_id, *, progress=None, **kwargs):
        # 真实实现落库后下个 tick 从 task.progress 续跑，这里同步回写实体
        task.progress = dict(progress or {})
        for field in ("total_shots", "done_shots", "failed_shots"):
            if kwargs.get(field) is not None:
                setattr(task, field, kwargs[field])
        return 1

    monkeypatch.setattr("services.spatial_3d_task_service._generate_one_shot", _fake_generate)
    monkeypatch.setattr("services.spatial_3d_task_service._write_back_shot", _fake_write_back)
    monkeypatch.setattr(
        "services.spatial_3d_task_service._purify_scene_narrative",
        lambda **kwargs: asyncio.sleep(0),
    )
    monkeypatch.setattr("model.spatial_3d_task.Spatial3dTaskModel.save_progress", _fake_save_progress)
    return calls


def _new_task():
    return SimpleNamespace(
        id=5, storyboard_id=1, auth_token="tok", user_id=2, request={}, config={},
        progress={}, total_shots=2, done_shots=0, failed_shots=0,
    )


async def _generate_ok(scene_id):
    return "setCamera(0, 1.6, 3, 0, 1.2, 0, 45);", None


def test_worker_advances_each_pending_scene_by_real_id(monkeypatch):
    scenes = [
        _scene_row(11, sort_order=0.0),
        _scene_row(12, sort_order=1.0, code="setCamera(0, 1.6, 3, 0, 1.2, 0, 45);"),
        _scene_row(13, sort_order=2.0),
    ]
    task = _new_task()
    calls = _patch_worker_deps(monkeypatch, scenes, task, generate_impl=_generate_ok)
    statuses = []
    monkeypatch.setattr(
        "model.spatial_3d_task.Spatial3dTaskModel.update_status",
        lambda record_id, status, **kwargs: statuses.append((status, kwargs)),
    )
    ready = SpatialPromptConstants.SHOT_STATE_READY

    # 一 tick 一镜：第 1 tick 推进 11（旧实现恒生成 scene_id=0，逐镜报「分镜不存在」）
    assert asyncio.run(_advance_one_shot(task)) is False
    assert calls["generated"] == [11] and calls["written"] == [11]
    assert task.progress == {"11": {"state": ready}}

    # 第 2 tick：12 已有代码按 ready 收尾，13 正常生成——各记在各自 id 下
    assert asyncio.run(_advance_one_shot(task)) is False
    assert calls["generated"] == [11, 13] and calls["written"] == [11, 13]
    assert task.progress == {
        "11": {"state": ready}, "12": {"state": ready}, "13": {"state": ready},
    }
    assert (task.done_shots, task.failed_shots) == (3, 0)

    # 第 3 tick：全部镜终态 → 任务 completed
    assert asyncio.run(_advance_one_shot(task)) is True
    assert calls["generated"] == [11, 13]
    assert statuses == [(
        SpatialPromptConstants.STATUS_COMPLETED,
        {"phase": SpatialPromptConstants.PHASE_DONE, "error_code": None, "error_message": None},
    )]


def test_worker_one_failed_scene_does_not_skip_the_rest(monkeypatch):
    scenes = [
        _scene_row(11, sort_order=0.0),
        _scene_row(12, sort_order=1.0),
        _scene_row(13, sort_order=2.0),
    ]
    task = _new_task()
    statuses = []

    async def _generate_12_fails(scene_id):
        if scene_id == 12:
            raise RuntimeError("上游超时")
        return await _generate_ok(scene_id)

    calls = _patch_worker_deps(monkeypatch, scenes, task, generate_impl=_generate_12_fails)
    monkeypatch.setattr(
        "model.spatial_3d_task.Spatial3dTaskModel.update_status",
        lambda record_id, status, **kwargs: statuses.append(status),
    )

    # 旧实现：失败镜与余镜共享 progress 键 "0"，首镜失败后余镜全被跳过
    assert [asyncio.run(_advance_one_shot(task)) for _ in range(4)] == [False, False, False, True]
    assert calls["generated"] == [11, 12, 13]
    assert calls["written"] == [11, 13]  # 12 生成失败，不写回
    assert task.progress["12"] == {
        "state": SpatialPromptConstants.SHOT_STATE_FAILED,
        "error_code": SpatialPromptConstants.ERROR_GENERATION_FAILED,
        "error": "上游超时",
    }
    assert task.progress["13"] == {"state": SpatialPromptConstants.SHOT_STATE_READY}
    assert (task.done_shots, task.failed_shots) == (2, 1)
    assert statuses == [SpatialPromptConstants.STATUS_COMPLETED]


def test_derived_video_segment_locates_scene_among_dict_rows(monkeypatch):
    import services.storyboard_spatial.provider as provider_module

    rows = [_scene_row(11, sort_order=0.0), _scene_row(12, sort_order=1.0)]
    seen = {}

    class _Provider:
        def segment_chain_codes(self, ordered, index, world_code):
            seen["index"] = index
            return ["setCamera(0, 1.6, 3, 0, 1.2, 0, 45);"], ""

        def build_background_facts(self, camera, actors, blocks, aspect):
            return ["fact"]

        def background_segment_text(self, facts, camera=None, chain_codes=None, anchors=None):
            # 生产调用点按 resolve_location_anchors 口径透传 anchors（None=未解析）
            seen["anchors"] = anchors
            return "【机位朝向与背景】后墙在画面中央。"

    monkeypatch.setattr(provider_module, "get_spatial_provider", lambda: _Provider())
    monkeypatch.setattr(
        "model.storyboard_scene.StoryboardSceneModel.list_by_storyboard",
        lambda storyboard_id: list(rows),
    )

    text = _derived_video_segment(1, 12, {}, "setCamera(0, 1.6, 3, 0, 1.2, 0, 45);", 16 / 9)

    # 旧实现在 dict 行里永远找不到 12（id 恒 0），派生段静默返回空串
    assert seen["index"] == 1
    # prompt 无 location → 未解析锚点，anchors 原样为 None（fake 此前漏收该参数， TypeError 被吞成空串）
    assert seen["anchors"] is None
    assert text == "【机位朝向与背景】后墙在画面中央。"
