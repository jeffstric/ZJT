"""人物图批次在生图前提交空镜底图：2 到 4 镜宫格，只剩 1 镜单张，失败不回退。"""
import json
import os
from types import SimpleNamespace

from config.constant import (
    AI_TOOL_STATUS_COMPLETED,
    AI_TOOL_STATUS_DOWNLOADING,
    StoryboardAutoGenerateConstants,
)
from script_writer_core.constant import ItemType
from services.storyboard_spatial.scene_plate_batch import (
    advance_scene_plates,
    character_image_continues_after_plate_failure,
    group_plate_scenes,
    plate_followup,
)
from services.storyboard_spatial.scene_plate_job import chain_plate_prompts
from tests.services.test_scene_plate_prompt import SHOT1, SHOT2  # tests/ 是带 __init__ 的包，须走包路径导入


def _valid_snapshot_token(monkeypatch):
    """调度器提交前会按 job.user_id 校验快照 token（登录轮换兜底）。

    约定快照 token 恒属 user 1（= 测试 job 的 user_id），避免用例连真实库。
    """
    import services.storyboard_agent_cli_service as cli_mod

    monkeypatch.setattr(
        cli_mod,
        "UserTokensModel",
        SimpleNamespace(
            get_user_id_by_token=lambda token: 1,
            get_latest_valid_token=lambda user_id: None,
        ),
    )

PENDING = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING
FAILED = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED


def test_group_plate_scenes_chunks_same_location_by_four():
    scenes = [
        {"id": 1, "location_id": 15},
        {"id": 2, "location_id": 15},
        {"id": 3, "location_id": 16},
        {"id": 4, "location_id": 15},
        {"id": 5, "location_id": 15},
        {"id": 6, "location_id": 15},
        {"id": 7, "location_id": None},
    ]
    groups = [[scene["id"] for scene in group] for group in group_plate_scenes(scenes)]
    assert groups == [[1, 2, 4, 5], [6], [3]]


def test_plate_followup_decisions():
    assert plate_followup(has_plate=True, project_id=None, tool_status=None, wait_count=0, max_ticks=60) == "ready"
    assert plate_followup(has_plate=False, project_id=None, tool_status=None, wait_count=0, max_ticks=60) == "submit"
    assert plate_followup(has_plate=False, project_id=9, tool_status=None, wait_count=0, max_ticks=60) == "fail"
    assert plate_followup(has_plate=False, project_id=9, tool_status=-1, wait_count=0, max_ticks=60) == "fail"
    assert plate_followup(
        has_plate=False, project_id=9, tool_status=AI_TOOL_STATUS_COMPLETED, wait_count=60, max_ticks=60,
    ) == "store"
    assert plate_followup(has_plate=False, project_id=9, tool_status=1, wait_count=3, max_ticks=60) == "wait"
    assert plate_followup(has_plate=False, project_id=9, tool_status=1, wait_count=60, max_ticks=60) == "fail"
    max_ticks = StoryboardAutoGenerateConstants.SCENE_PLATE_WAIT_MAX_TICKS
    assert StoryboardAutoGenerateConstants.SCENE_PLATE_WAIT_TIMEOUT_SECONDS == 8 * 60
    assert max_ticks == 69
    assert plate_followup(
        has_plate=False, project_id=9, tool_status=AI_TOOL_STATUS_DOWNLOADING,
        wait_count=max_ticks - 1, max_ticks=max_ticks,
    ) == "wait"
    assert plate_followup(
        has_plate=False, project_id=9, tool_status=AI_TOOL_STATUS_DOWNLOADING,
        wait_count=max_ticks, max_ticks=max_ticks,
    ) == "fail"
    assert character_image_continues_after_plate_failure(
        {"error_code": StoryboardAutoGenerateConstants.ERROR_SCENE_PLATE_FAILED},
    ) is True
    assert character_image_continues_after_plate_failure({"error_code": "generation_failed"}) is False


def test_chain_replay_for_a_single_plate_does_not_say_grid_cell():
    ordered = [
        {"id": 1, "sort_order": 1, "code": SHOT1},
        {"id": 2, "sort_order": 2, "code": SHOT2},
    ]
    text = chain_plate_prompts(ordered, [2], in_grid=False)[0]
    assert "这一张是这条走廊的空镜底图" in text
    assert "左上" not in text
    assert "2×2" not in text
    assert "礼堂橡木门" in text
    assert "机位背后" not in text
    assert "埃文" not in text


class _Location:
    def __init__(self, photo):
        self.reference_image = photo


class _Tool:
    def __init__(self, status, result_url=""):
        self.status = status
        self.result_url = result_url


class _GridTask:
    def __init__(self, status):
        self.status = status


def _prompt_row(scene_id, sort_order, code, location_id=15, plate_url=""):
    prompt = {"three_scene_code": code}
    if location_id is not None:
        prompt["location"] = {"id": location_id}
    if plate_url:
        prompt["scene_background_plate"] = {"url": plate_url}
    return {
        "id": scene_id,
        "sort_order": sort_order,
        "title": f"分镜{scene_id}",
        "prompt_json": json.dumps(prompt, ensure_ascii=False),
    }


def _job():
    return {
        "id": 55,
        "storyboard_id": 4,
        "user_id": 1,
        "auth_token": "tok",
        "extra_json": {"generation_snapshots": {"image.image_edit": {"task_id": 26}}},
    }


def _items(scene_ids):
    return [
        {"id": 100 + index, "scene_id": scene_id, "status": PENDING, "extra_json": {}}
        for index, scene_id in enumerate(scene_ids)
    ]


def _bind(monkeypatch, rows, *, photo="/upload/location/pic/hall.png", tools=None, grids=None):
    import services.storyboard_spatial.scene_plate_batch as batch

    monkeypatch.setattr(
        batch.StoryboardSceneModel, "list_by_storyboard",
        staticmethod(lambda storyboard_id: rows),
    )
    monkeypatch.setattr(
        batch.LocationModel, "get_by_id",
        staticmethod(lambda location_id: _Location(photo)),
    )
    monkeypatch.setattr(
        batch.AIToolsModel, "get_by_id",
        staticmethod(lambda project_id: (tools or {}).get(int(project_id))),
    )
    monkeypatch.setattr(
        batch.GridImageTasksModel, "get_by_id",
        staticmethod(lambda grid_id: (grids or {}).get(int(grid_id))),
    )
    monkeypatch.setattr(
        batch.StoryboardImageBatchItemModel, "update",
        staticmethod(lambda *args, **kwargs: 1),
    )
    return batch


def test_four_shots_submit_one_grid_then_wait(monkeypatch):
    rows = [
        _prompt_row(14, 4, SHOT2),
        _prompt_row(11, 1, SHOT1),
        _prompt_row(13, 3, SHOT2),
        _prompt_row(12, 2, SHOT2),
    ]
    batch = _bind(monkeypatch, rows, tools={541: _Tool(1)}, grids={236: _GridTask(1)})
    calls = []

    def fake_grid(scene_ids, **kwargs):
        calls.append((list(scene_ids), kwargs))
        return {"success": True, "project_ids": [541], "grid_task_id": 236, "scene_ids": [11, 12, 13, 14]}

    monkeypatch.setattr(batch, "submit_scene_plate_grid", fake_grid)
    monkeypatch.setattr(batch, "submit_single_scene_plate", lambda *a, **k: (_ for _ in ()).throw(AssertionError("single")))
    items = _items([14, 13, 12, 11])
    blocked = advance_scene_plates(_job(), items)
    assert blocked == {11, 12, 13, 14}
    assert calls[0][0] == [11, 12, 13, 14]
    assert calls[0][1]["task_type"] == 26
    assert items[0]["extra_json"]["scene_plate"]["kind"] == "grid"
    assert items[0]["extra_json"]["scene_plate"]["scene_ids"] == [11, 12, 13, 14]
    assert items[0]["status"] == PENDING

    blocked_again = advance_scene_plates(_job(), items)
    assert blocked_again == {11, 12, 13, 14}
    assert len(calls) == 1
    assert items[0]["extra_json"]["scene_plate_wait_count"] == 1


def test_failed_grid_image_degrades_to_singles_and_one_failure_stays_local(monkeypatch):
    rows = [_prompt_row(scene_id, index, SHOT1 if index == 1 else SHOT2) for index, scene_id in enumerate([11, 12, 13, 14], start=1)]
    tools = {541: _Tool(-1), 811: _Tool(1), 813: _Tool(1), 814: _Tool(1)}
    batch = _bind(monkeypatch, rows, tools=tools, grids={236: _GridTask(1)})
    grids = []
    singles = []

    def fake_single(scene_id, **kwargs):
        singles.append(int(scene_id))
        if int(scene_id) == 12:
            return {"success": False, "error": "single down"}
        return {"success": True, "project_ids": [800 + int(scene_id)]}

    monkeypatch.setattr(batch, "submit_scene_plate_grid", lambda *a, **k: grids.append(1))
    monkeypatch.setattr(batch, "submit_single_scene_plate", fake_single)
    items = _items([11, 12, 13, 14])
    for item in items:
        item["extra_json"] = {
            "waiting": "scene_plate",
            "scene_plate_wait_count": 2,
            "scene_plate": {
                "kind": "grid",
                "project_id": 541,
                "grid_task_id": 236,
                "scene_ids": [11, 12, 13, 14],
            },
        }
    blocked = advance_scene_plates(_job(), items)
    by_scene = {item["scene_id"]: item for item in items}
    assert grids == []
    assert singles == [11, 12, 13, 14]
    assert blocked == {11, 12, 13, 14}
    assert by_scene[11]["status"] == PENDING
    assert by_scene[11]["extra_json"]["plate_grid_degraded"] is True
    assert by_scene[11]["extra_json"]["scene_plate"]["kind"] == "single"
    assert by_scene[12]["status"] == FAILED
    assert by_scene[12]["error_code"] == StoryboardAutoGenerateConstants.ERROR_SCENE_PLATE_FAILED
    assert by_scene[13]["status"] == PENDING
    assert by_scene[14]["status"] == PENDING

    blocked_again = advance_scene_plates(_job(), items)
    assert grids == []
    assert singles == [11, 12, 13, 14]
    assert blocked_again == {11, 13, 14}
    assert by_scene[11]["status"] == PENDING


def test_failed_grid_task_does_not_store(monkeypatch):
    rows = [_prompt_row(11, 1, SHOT1)]
    batch = _bind(monkeypatch, rows, tools={8: _Tool(1), 99: _Tool(1)}, grids={3: _GridTask(-1)})
    stored = []
    singles = []
    monkeypatch.setattr(
        batch, "submit_single_scene_plate",
        lambda *a, **k: singles.append(1) or {"success": True, "project_ids": [99]},
    )
    monkeypatch.setattr(batch, "store_plates_from_grid", lambda *a, **k: stored.append(1) or {"stored": True})
    items = _items([11])
    items[0]["extra_json"] = {
        "scene_plate": {"kind": "grid", "project_id": 8, "grid_task_id": 3, "scene_ids": [11, 12, 13, 14]},
    }
    blocked = advance_scene_plates(_job(), items)
    assert blocked == {11}
    assert stored == []
    assert singles == [1]
    assert items[0]["status"] == PENDING
    assert items[0]["extra_json"]["scene_plate"]["kind"] == "single"


def test_completed_grid_stores_and_unblocks(monkeypatch):
    rows = [_prompt_row(scene_id, index, SHOT1 if index == 1 else SHOT2) for index, scene_id in enumerate([11, 12, 13, 14], start=1)]
    batch = _bind(
        monkeypatch, rows,
        tools={541: _Tool(AI_TOOL_STATUS_COMPLETED, "/upload/cache/grid.png")},
        grids={236: _GridTask(2)},
    )
    stored = []

    def fake_store(scene_ids, result_url, grid_task_id=None):
        stored.append((list(scene_ids), result_url, grid_task_id))
        return {"stored": True, "plates": []}

    monkeypatch.setattr(batch, "store_plates_from_grid", fake_store)
    monkeypatch.setattr(batch, "submit_scene_plate_grid", lambda *a, **k: (_ for _ in ()).throw(AssertionError("resubmit")))
    items = _items([11, 12, 13, 14])
    for item in items:
        item["extra_json"] = {
            "waiting": "scene_plate",
            "scene_plate": {
                "kind": "grid",
                "project_id": 541,
                "grid_task_id": 236,
                "scene_ids": [11, 12, 13, 14],
            },
        }
    blocked = advance_scene_plates(_job(), items)
    assert blocked == set()
    assert stored == [([11, 12, 13, 14], "/upload/cache/grid.png", 236)]
    assert items[0]["status"] == PENDING
    assert items[0]["extra_json"]["waiting"] == ""


def test_invalid_grid_fails_without_resubmit(monkeypatch):
    rows = [_prompt_row(scene_id, index, SHOT2) for index, scene_id in enumerate([11, 12, 13, 14], start=1)]
    rows[0] = _prompt_row(11, 1, SHOT1)
    batch = _bind(
        monkeypatch, rows,
        tools={541: _Tool(AI_TOOL_STATUS_COMPLETED, "/upload/cache/grid.png")},
        grids={236: _GridTask(2)},
    )
    submits = []
    singles = []
    monkeypatch.setattr(batch, "submit_scene_plate_grid", lambda *a, **k: submits.append(1))
    monkeypatch.setattr(
        batch, "submit_single_scene_plate",
        lambda scene_id, **kwargs: singles.append(int(scene_id)) or {"success": True, "project_ids": [900 + int(scene_id)]},
    )
    monkeypatch.setattr(
        batch, "store_plates_from_grid",
        lambda *a, **k: {"stored": False, "reason": "格子不均匀"},
    )
    items = _items([11, 12, 13, 14])
    for item in items:
        item["extra_json"] = {
            "scene_plate": {"kind": "grid", "project_id": 541, "grid_task_id": 236, "scene_ids": [11, 12, 13, 14]},
        }
    advance_scene_plates(_job(), items)
    assert submits == []
    assert singles == [11, 12, 13, 14]
    assert items[0]["status"] == PENDING
    assert items[0]["extra_json"]["plate_grid_degraded"] is True
    assert "格子不均匀" in items[0]["extra_json"]["plate_grid_degraded_reason"]


def test_existing_plate_and_missing_camera_or_photo_are_not_blocked(monkeypatch):
    rows = [
        _prompt_row(11, 1, SHOT1, plate_url="/upload/storyboard/scene_plate/a.png"),
        _prompt_row(12, 2, "startScene('走廊');"),
        _prompt_row(13, 3, SHOT2, location_id=16),
    ]
    batch = _bind(monkeypatch, rows, photo="")
    monkeypatch.setattr(batch.LocationModel, "get_by_id", staticmethod(lambda location_id: _Location("" if location_id == 16 else "/upload/x.png")))
    called = []
    monkeypatch.setattr(batch, "submit_single_scene_plate", lambda *a, **k: called.append(1) or {"success": True, "project_ids": [1]})
    monkeypatch.setattr(batch, "submit_scene_plate_grid", lambda *a, **k: called.append(1) or {"success": True, "project_ids": [1]})
    blocked = advance_scene_plates(_job(), _items([11, 12, 13]))
    assert blocked == set()
    assert called == []


def test_two_or_three_shots_submit_one_grid(monkeypatch):
    rows = [
        _prompt_row(11, 1, SHOT1),
        _prompt_row(12, 2, SHOT2),
        _prompt_row(13, 3, SHOT2),
    ]
    batch = _bind(monkeypatch, rows, tools={8: _Tool(1)}, grids={3: _GridTask(1)})
    calls = []

    def fake_grid(scene_ids, **kwargs):
        calls.append((list(scene_ids), kwargs.get("task_type")))
        return {"success": True, "project_ids": [8], "grid_task_id": 3, "scene_ids": list(scene_ids)}

    monkeypatch.setattr(batch, "submit_scene_plate_grid", fake_grid)
    monkeypatch.setattr(
        batch, "submit_single_scene_plate",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("single")),
    )
    two_items = _items([12, 11])
    two_items.append({"id": 201, "scene_id": 11, "status": PENDING, "extra_json": {}})
    blocked = advance_scene_plates(_job(), two_items)
    assert blocked == {11, 12}
    assert calls == [([11, 12], 26)]
    assert two_items[2]["extra_json"]["scene_plate"]["kind"] == "grid"
    assert two_items[2]["extra_json"]["scene_plate"]["project_id"] == 8

    blocked_again = advance_scene_plates(_job(), two_items)
    assert calls == [([11, 12], 26)]
    assert blocked_again == {11, 12}

    three_items = _items([13, 11, 12])
    advance_scene_plates(_job(), three_items)
    assert calls[1][0] == [11, 12, 13]


def test_shrunk_grid_does_not_start_singles(monkeypatch):
    rows = [_prompt_row(scene_id, index, SHOT2) for index, scene_id in enumerate([11, 12, 13], start=1)]
    batch = _bind(monkeypatch, rows, tools={541: _Tool(1)}, grids={236: _GridTask(1)})
    singles = []
    grids = []
    monkeypatch.setattr(batch, "submit_single_scene_plate", lambda *a, **k: singles.append(1))
    monkeypatch.setattr(batch, "submit_scene_plate_grid", lambda *a, **k: grids.append(1))
    items = _items([11, 12, 13])
    for item in items:
        item["extra_json"] = {
            "scene_plate": {
                "kind": "grid",
                "project_id": 541,
                "grid_task_id": 236,
                "scene_ids": [11, 12, 13, 14],
            },
        }
    blocked = advance_scene_plates(_job(), items)
    assert blocked == {11, 12, 13}
    assert singles == []
    assert grids == []


def test_submit_error_fails_the_group(monkeypatch):
    rows = [_prompt_row(11, 1, SHOT1)]
    batch = _bind(monkeypatch, rows)

    def explode(*args, **kwargs):
        raise RuntimeError("driver missing")

    monkeypatch.setattr(batch, "submit_single_scene_plate", explode)
    items = _items([11])
    blocked = advance_scene_plates(_job(), items)
    assert blocked == {11}
    assert items[0]["status"] == FAILED
    assert "driver missing" in items[0]["error_message"]


def test_grid_submit_is_item_type_9_and_single_edit_is_not(monkeypatch):
    import services.storyboard_spatial.scene_plate_job as jobmod

    scenes = [
        SimpleNamespace(id=scene_id, title=f"分镜{index}", sort_order=index, storyboard_id=4)
        for index, scene_id in enumerate([11, 12, 13, 14], start=1)
    ]
    def fake_load(scene_ids):
        wanted = {int(scene_id) for scene_id in scene_ids}
        return {
            "scenes": [scene for scene in scenes if scene.id in wanted],
            "storyboard": SimpleNamespace(id=4, user_id=1, world_id=9),
            "photo": "/upload/location/pic/hall.png",
            "auth_token": "db-token",
            "aspect_ratio": "9:16",
            "cell_prompts": ["unused"] * 4,
        }

    monkeypatch.setattr(jobmod, "load_scene_plate_request", fake_load)
    monkeypatch.setattr(jobmod, "ordered_scene_codes", lambda storyboard_id: [
        {"id": 11, "sort_order": 1, "code": SHOT1},
        {"id": 12, "sort_order": 2, "code": SHOT2},
        {"id": 13, "sort_order": 3, "code": SHOT2},
        {"id": 14, "sort_order": 4, "code": SHOT2},
    ])
    monkeypatch.setattr(jobmod, "_public_photo_url", lambda photo: "http://localhost:13003" + photo)
    captured = {}

    def fake_grid(**kwargs):
        captured["grid"] = kwargs
        return {"success": True, "project_ids": [1], "grid_task_id": 2}

    def fake_edit(**kwargs):
        captured["edit"] = kwargs
        return {"success": True, "project_ids": [3]}

    monkeypatch.setattr(jobmod, "submit_grid_image_task", fake_grid)
    monkeypatch.setattr(jobmod, "edit_image", fake_edit)

    grid = jobmod.submit_scene_plate_grid([14, 11, 13, 12], task_type=26, auth_token="")
    single = jobmod.submit_single_scene_plate(11, task_type=26, auth_token="")

    assert captured["grid"]["item_type"] == ItemType.STORYBOARD_SCENE_PLATE_GRID == 9
    assert captured["grid"]["task_type"] == 26
    assert captured["grid"]["image_size"] == "2K"
    assert captured["grid"]["aspect_ratio"] == "9:16"
    assert captured["grid"]["auth_token"] == "db-token"
    assert captured["grid"]["reference_images"] == [{
        "url": "/upload/location/pic/hall.png",
        "role_description": jobmod.PLATE_REFERENCE_ROLE,
    }]
    assert all(cell["placeholder"] is False for cell in captured["grid"]["grid_cells"])
    assert "左上格" in captured["grid"]["prompts"][0]
    assert "礼堂橡木门" in captured["grid"]["prompts"][1]
    assert grid["kind"] == "grid"

    jobmod.submit_scene_plate_grid([12, 11], task_type=26, auth_token="")
    padded = captured["grid"]
    assert padded["item_names"][-2:] == ["placeholder", "placeholder"]
    assert padded["target_entity_ids"][:2] == [11, 12]
    assert padded["target_entity_ids"][2:] == [None, None]
    assert [cell["placeholder"] for cell in padded["grid_cells"]] == [False, False, True, True]
    assert "纯黑空位" in padded["prompts"][2]
    assert "纯黑空位" in padded["prompts"][3]

    assert "item_type" not in captured["edit"]
    assert captured["edit"]["task_type"] == 26
    assert captured["edit"]["image_size"] == "2K"
    assert captured["edit"]["count"] == 1
    assert captured["edit"]["image_url"] == "http://localhost:13003/upload/location/pic/hall.png"
    assert "左上" not in captured["edit"]["prompt"]
    assert "2×2" not in captured["edit"]["prompt"]
    assert "四格" not in captured["edit"]["prompt"]
    assert single["kind"] == "single"


def test_store_plates_from_three_scenes_splits_four_cells(monkeypatch):
    import tempfile

    import services.storyboard_spatial.scene_plate_job as jobmod
    from config.constant import GridConfig
    from utils.image_grid_validator import GridValidationResult

    output_root = tempfile.mkdtemp(prefix="scene_plate_split_")
    monkeypatch.setattr(jobmod, "_plates_for_task", lambda scene_ids, grid_task_id: [])
    monkeypatch.setattr(jobmod, "_local_grid_file", lambda result_url, grid_task_id: os.path.join(output_root, "grid.png"))
    monkeypatch.setattr(jobmod, "get_upload_dir", lambda: output_root)
    monkeypatch.setattr(
        jobmod,
        "validate_grid_image",
        lambda path, grid_size: GridValidationResult(
            is_valid=True,
            grid_size=grid_size,
            rows=2,
            cols=2,
            confidence=1.0,
            reason="ok",
        ),
    )
    captured = {}

    class Splitter:
        def split_grid(self, **kwargs):
            captured.update(kwargs)
            return [os.path.join(output_root, f"cell{index}.png") for index in range(len(kwargs["output_names"]))]

    monkeypatch.setattr(jobmod, "ImageGridSplitter", Splitter)
    written = {}

    def fake_write(entries, grid_task_id=None):
        written["entries"] = entries
        written["grid_task_id"] = grid_task_id
        return entries

    monkeypatch.setattr(jobmod, "write_scene_background_plates", fake_write)

    result = jobmod.store_plates_from_grid(
        [335, 336, 337],
        "/upload/cache/grid.png",
        grid_task_id=239,
    )

    assert result["stored"] is True
    assert len(captured["output_names"]) == GridConfig.SIZE_2X2 == 4
    assert captured["grid_size"] == GridConfig.SIZE_2X2
    assert [entry["scene_id"] for entry in written["entries"]] == [335, 336, 337]
    assert [entry["grid_index"] for entry in written["entries"]] == [0, 1, 2]
    assert written["grid_task_id"] == 239
    assert all(
        entry["url"].startswith("/upload/storyboard/scene_plate/cell")
        for entry in written["entries"]
    )


def test_image_batch_submits_shots_without_empty_scene_plates(monkeypatch):
    import services.storyboard_agent_cli_service as cli_mod

    class FakeGridService:
        def __init__(self, counts_updater=None):
            self.counts_updater = counts_updater

        def process_job(self, job, skip_scene_ids=None):
            return {"submitted_count": 0, "updated_counts": False}

    monkeypatch.setattr(cli_mod, "StoryboardFirstFrameGridService", FakeGridService)
    monkeypatch.setattr(cli_mod.StoryboardFeatureFlags, "QUALITY_GRID_FIRST_FRAME_ENABLED", True)
    _valid_snapshot_token(monkeypatch)
    svc = cli_mod.StoryboardAgentCliService.__new__(cli_mod.StoryboardAgentCliService)
    monkeypatch.setattr(cli_mod.StoryboardAgentCliService, "_normalize_sequence_mode", lambda self, mode: mode or "quality")
    monkeypatch.setattr(cli_mod.StoryboardAgentCliService, "_collect_three_scene_ids", lambda self, job: {301, 302})
    monkeypatch.setattr(cli_mod.StoryboardAgentCliService, "_grid_single_fallback_enabled_for_job", lambda self, job: False)
    monkeypatch.setattr(cli_mod.StoryboardAgentCliService, "_update_image_batch_job_counts", lambda self, job_id: None)
    monkeypatch.setattr(cli_mod.StoryboardAgentCliService, "_reconcile_running_image_batch_items", lambda self, job, items: None)
    monkeypatch.setattr(cli_mod.StoryboardAgentCliService, "_asset_info", lambda self, asset_id: None)
    submitted = []

    def fake_generate(scene_id, user_id, **kwargs):
        submitted.append(scene_id)
        return {"project_ids": [1], "asset_ids": [2], "selected_asset_id": None, "reference_images": []}

    svc.generate_image = fake_generate
    job = {
        "id": 55,
        "storyboard_id": 4,
        "user_id": 1,
        "auth_token": "t",
        "asset_type": "first_frame",
        "sequence_mode": "quality",
        "mode": "auto",
        "extra_json": {},
    }
    items = [
        {"id": 1, "scene_id": 301, "status": PENDING},
        {"id": 2, "scene_id": 302, "status": PENDING},
    ]
    monkeypatch.setattr(cli_mod.StoryboardImageBatchItemModel, "list_by_job", staticmethod(lambda job_id: [dict(item) for item in items]))
    monkeypatch.setattr(cli_mod.StoryboardImageBatchJobModel, "update", staticmethod(lambda *args, **kwargs: None), raising=False)
    monkeypatch.setattr(cli_mod.StoryboardImageBatchItemModel, "update", staticmethod(lambda *args, **kwargs: 1), raising=False)
    svc._process_one_image_batch_job(job)
    assert submitted == [301, 302]


def test_video_batch_does_not_wait_for_plates(monkeypatch):
    import services.storyboard_agent_cli_service as cli_mod

    svc = cli_mod.StoryboardAgentCliService.__new__(cli_mod.StoryboardAgentCliService)
    _valid_snapshot_token(monkeypatch)
    monkeypatch.setattr(cli_mod.StoryboardAgentCliService, "_reconcile_running_image_batch_items", lambda self, job, items: None)
    monkeypatch.setattr(
        cli_mod.StoryboardAgentCliService, "_process_one_video_batch_job",
        lambda self, job, items, **kwargs: {"submitted_count": 0},
    )
    monkeypatch.setattr(cli_mod.StoryboardImageBatchJobModel, "update", staticmethod(lambda *args, **kwargs: None), raising=False)
    monkeypatch.setattr(cli_mod.StoryboardImageBatchItemModel, "list_by_job", staticmethod(lambda job_id: []))
    job = {"id": 7, "storyboard_id": 4, "asset_type": "video", "extra_json": {}}
    result = svc._process_one_image_batch_job(job)
    assert result == {"submitted_count": 0}


_VIEW_A = "setCamera(0.2, 1.5, 3.4, 0.2, 1.33, 2.0, 45);"
_VIEW_A_NEAR = "setCamera(0.2, 1.55, 3.2, 0.2, 1.3, 1.1, 45);"
_VIEW_B = "setCamera(1.4, 1.62, -0.6, 0.2, 1.45, 2.3, 45);"
_VIEW_C = "setCamera(1.75, 1.45, -0.3, -0.55, 1.32, -1.4, 45);"


def _quality_job():
    job = _job()
    job["sequence_mode"] = "quality"
    return job


def test_quality_same_view_submits_one_plate_not_a_grid(monkeypatch):
    rows = [_prompt_row(11, 1, _VIEW_A), _prompt_row(12, 2, _VIEW_A_NEAR)]
    batch = _bind(monkeypatch, rows)
    calls = []
    monkeypatch.setattr(batch, "submit_scene_plate_grid", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("grid")))
    monkeypatch.setattr(
        batch, "submit_quality_view_plate",
        lambda scene_id, **kwargs: calls.append((scene_id, kwargs)) or {"success": True, "project_ids": [9]},
    )
    items = _items([11, 12])
    blocked = advance_scene_plates(_quality_job(), items)
    assert [call[0] for call in calls] == [11]
    assert calls[0][1]["from_master"] is True
    assert calls[0][1]["reference_url"] == "/upload/location/pic/hall.png"
    assert blocked == {11, 12}
    assert items[0]["extra_json"]["scene_plate"]["kind"] == "view"
    assert items[1]["extra_json"] == {}


def test_quality_different_views_wait_for_the_first_angle(monkeypatch):
    rows = [_prompt_row(11, 1, _VIEW_B), _prompt_row(12, 2, _VIEW_C)]
    batch = _bind(monkeypatch, rows)
    calls = []
    monkeypatch.setattr(
        batch, "submit_quality_view_plate",
        lambda scene_id, **kwargs: calls.append(scene_id) or {"success": True, "project_ids": [9]},
    )
    items = _items([11, 12])
    blocked = advance_scene_plates(_quality_job(), items)
    assert calls == [11]
    assert blocked == {11, 12}
    assert items[1]["extra_json"] == {}


def test_quality_reuses_existing_plate_for_the_same_view(monkeypatch):
    rows = [
        _prompt_row(11, 1, _VIEW_A, plate_url="/upload/storyboard/scene_plate/a.png"),
        _prompt_row(12, 2, _VIEW_A_NEAR),
    ]
    batch = _bind(monkeypatch, rows)
    reused = []
    monkeypatch.setattr(
        batch, "reuse_scene_plate",
        lambda source, targets: reused.append((source, list(targets))) or {"stored": True, "plates": []},
    )
    monkeypatch.setattr(
        batch, "submit_quality_view_plate",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("submit")),
    )
    blocked = advance_scene_plates(_quality_job(), _items([12]))
    assert reused == [(11, [12])]
    assert blocked == set()


def test_quality_regenerate_clears_old_plates_once(monkeypatch):
    rows = [
        _prompt_row(11, 1, _VIEW_A, plate_url="/upload/storyboard/scene_plate/old.png"),
        _prompt_row(12, 2, _VIEW_A_NEAR, plate_url="/upload/storyboard/scene_plate/old2.png"),
    ]
    batch = _bind(monkeypatch, rows)
    cleared = []

    def fake_clear(scene_id):
        cleared.append(int(scene_id))
        for row in rows:
            if int(row["id"]) != int(scene_id):
                continue
            prompt = json.loads(row["prompt_json"])
            prompt.pop("scene_background_plate", None)
            row["prompt_json"] = json.dumps(prompt, ensure_ascii=False)
        return True

    calls = []
    monkeypatch.setattr(batch, "clear_scene_background_plate", fake_clear)
    monkeypatch.setattr(
        batch, "submit_quality_view_plate",
        lambda scene_id, **kwargs: calls.append(kwargs.get("from_master")) or {"success": True, "project_ids": [9]},
    )
    job = _quality_job()
    job["extra_json"]["existing_policy"] = "regenerate"
    items = _items([11, 12])
    blocked = advance_scene_plates(job, items)
    assert cleared == [11, 12]
    assert calls == [True]
    assert blocked == {11, 12}
    advance_scene_plates(job, items)
    assert cleared == [11, 12]


def test_quality_keeps_an_in_flight_grid_on_the_old_path(monkeypatch):
    rows = [_prompt_row(11, 1, _VIEW_A), _prompt_row(12, 2, _VIEW_B)]
    batch = _bind(monkeypatch, rows)
    grids = []
    monkeypatch.setattr(
        batch, "submit_scene_plate_grid",
        lambda scene_ids, **kwargs: grids.append(list(scene_ids)) or {
            "success": True, "project_ids": [3], "grid_task_id": 8, "scene_ids": list(scene_ids),
        },
    )
    monkeypatch.setattr(
        batch, "submit_quality_view_plate",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("view")),
    )
    items = _items([11, 12])
    for item in items:
        item["extra_json"] = {"scene_plate": {"kind": "grid", "scene_ids": [11, 12]}}
    blocked = advance_scene_plates(_quality_job(), items)
    assert grids == [[11, 12]]
    assert blocked == {11, 12}


def test_balanced_mode_still_uses_the_grid(monkeypatch):
    rows = [
        _prompt_row(11, 1, _VIEW_A),
        _prompt_row(12, 2, _VIEW_B),
        _prompt_row(13, 3, _VIEW_C),
        _prompt_row(14, 4, _VIEW_A_NEAR),
    ]
    batch = _bind(monkeypatch, rows)
    grids = []
    monkeypatch.setattr(
        batch, "submit_scene_plate_grid",
        lambda scene_ids, **kwargs: grids.append(list(scene_ids)) or {
            "success": True, "project_ids": [3], "grid_task_id": 8, "scene_ids": list(scene_ids),
        },
    )
    monkeypatch.setattr(
        batch, "submit_quality_view_plate",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("view")),
    )
    job = _job()
    job["sequence_mode"] = "balanced"
    blocked = advance_scene_plates(job, _items([11, 12, 13, 14]))
    assert grids == [[11, 12, 13, 14]]
    assert blocked == {11, 12, 13, 14}
