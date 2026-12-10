import json

from config.constant import StoryboardAutoGenerateConstants
from model.storyboard_image_batch import StoryboardImageBatchItemModel, StoryboardImageBatchJobModel


def test_list_active_by_storyboard_filters_storyboard_and_asset(monkeypatch):
    captured = {}

    def fake_execute_query(sql, params, fetch_one=False, fetch_all=False):
        captured["sql"] = sql
        captured["params"] = params
        captured["fetch_all"] = fetch_all
        return [
            {
                "id": 10,
                "storyboard_id": 5,
                "asset_type": "first_frame",
                "status": StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_PENDING,
                "extra_json": json.dumps({"idempotency_key": "key"}),
            }
        ]

    monkeypatch.setattr("model.storyboard_image_batch.execute_query", fake_execute_query)

    rows = StoryboardImageBatchJobModel.list_active_by_storyboard(5, asset_type="first_frame", limit=3)

    assert rows[0]["extra_json"]["idempotency_key"] == "key"
    assert "storyboard_id = %s" in captured["sql"]
    assert "asset_type = %s" in captured["sql"]
    assert captured["params"] == (
        5,
        StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_PENDING,
        StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_RUNNING,
        "first_frame",
        3,
    )
    assert captured["fetch_all"] is True


def test_find_running_by_grid_task_queries_extra_json(monkeypatch):
    captured = {}

    def fake_execute_query(sql, params, fetch_one=False, fetch_all=False):
        captured["sql"] = sql
        captured["params"] = params
        captured["fetch_one"] = fetch_one
        return {
            "id": 10,
            "job_id": 3,
            "storyboard_id": 5,
            "scene_id": 22,
            "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING,
            "project_ids": json.dumps(["pid"]),
            "extra_json": json.dumps({"grid_task_id": 88}),
        }

    monkeypatch.setattr("model.storyboard_image_batch.execute_query", fake_execute_query)

    row = StoryboardImageBatchItemModel.find_running_by_grid_task(88, 22)

    assert row["id"] == 10
    assert row["extra_json"]["grid_task_id"] == 88
    assert "JSON_EXTRACT(extra_json, '$.grid_task_id')" in captured["sql"]
    assert captured["params"] == (
        22,
        StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING,
        88,
    )
    assert captured["fetch_one"] is True


def test_find_by_grid_task_queries_extra_json_without_status_filter(monkeypatch):
    captured = {}

    def fake_execute_query(sql, params, fetch_one=False, fetch_all=False):
        captured["sql"] = sql
        captured["params"] = params
        captured["fetch_one"] = fetch_one
        return {
            "id": 11,
            "job_id": 3,
            "storyboard_id": 5,
            "scene_id": 22,
            "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED,
            "project_ids": json.dumps(["pid"]),
            "extra_json": json.dumps({"grid_task_id": 88}),
        }

    monkeypatch.setattr("model.storyboard_image_batch.execute_query", fake_execute_query)

    row = StoryboardImageBatchItemModel.find_by_grid_task(88, 22)

    assert row["id"] == 11
    assert row["extra_json"]["grid_task_id"] == 88
    assert "status =" not in captured["sql"]
    assert "JSON_EXTRACT(extra_json, '$.grid_task_id')" in captured["sql"]
    assert captured["params"] == (22, 88)
    assert captured["fetch_one"] is True


def test_list_active_excludes_session_waiting_batches(monkeypatch):
    """等待用户会话的批次不占调度名额：list_active 的 SQL 必须排除它们。"""
    captured = {}

    def fake_execute_query(sql, params, fetch_one=False, fetch_all=False):
        captured["sql"] = sql
        captured["params"] = params
        return []

    monkeypatch.setattr("model.storyboard_image_batch.execute_query", fake_execute_query)

    StoryboardImageBatchJobModel.list_active(20)

    constants = StoryboardAutoGenerateConstants
    assert "status IN (%s, %s)" in captured["sql"]
    # 键不存在 / extra_json 为 NULL 时 COALESCE 归零，照常算作可调度
    assert "COALESCE(JSON_EXTRACT(extra_json, '$.session_waiting'), 0) = 0" in captured["sql"]
    assert "ORDER BY id ASC" in captured["sql"]
    assert captured["params"] == (
        constants.BATCH_JOB_STATUS_PENDING,
        constants.BATCH_JOB_STATUS_RUNNING,
        20,
    )


def test_list_session_waiting_selects_marked_active_batches(monkeypatch):
    constants = StoryboardAutoGenerateConstants
    captured = {}

    def fake_execute_query(sql, params, fetch_one=False, fetch_all=False):
        captured["sql"] = sql
        captured["params"] = params
        captured["fetch_all"] = fetch_all
        return [
            {
                "id": 90,
                "storyboard_id": 5,
                "status": constants.BATCH_JOB_STATUS_RUNNING,
                "extra_json": json.dumps({"session_waiting": 1}),
            }
        ]

    monkeypatch.setattr("model.storyboard_image_batch.execute_query", fake_execute_query)

    rows = StoryboardImageBatchJobModel.list_session_waiting(200)

    assert rows[0]["extra_json"]["session_waiting"] == 1
    # 仍限定在活跃状态内：终态批次即使残留标记也不会被捞回
    assert "status IN (%s, %s)" in captured["sql"]
    assert "COALESCE(JSON_EXTRACT(extra_json, '$.session_waiting'), 0) <> 0" in captured["sql"]
    assert "ORDER BY id ASC" in captured["sql"]
    assert captured["params"] == (
        constants.BATCH_JOB_STATUS_PENDING,
        constants.BATCH_JOB_STATUS_RUNNING,
        200,
    )
    assert captured["fetch_all"] is True


def test_count_active_before_uses_same_filter_as_list_active(monkeypatch):
    """排队位次与 list_active 的过滤条件必须一致，否则位次与实际排队体验对不上。"""
    captured = {}

    def fake_execute_query(sql, params, fetch_one=False, fetch_all=False):
        captured["sql"] = sql
        captured["params"] = params
        captured["fetch_one"] = fetch_one
        return {"cnt": 27}

    constants = StoryboardAutoGenerateConstants
    monkeypatch.setattr("model.storyboard_image_batch.execute_query", fake_execute_query)

    assert StoryboardImageBatchJobModel.count_active_before(2903) == 27

    assert "COUNT(*)" in captured["sql"]
    assert "COALESCE(JSON_EXTRACT(extra_json, '$.session_waiting'), 0) = 0" in captured["sql"]
    assert "id < %s" in captured["sql"]
    assert captured["params"] == (
        constants.BATCH_JOB_STATUS_PENDING,
        constants.BATCH_JOB_STATUS_RUNNING,
        2903,
    )
    assert captured["fetch_one"] is True


def test_count_active_before_tolerates_missing_row(monkeypatch):
    monkeypatch.setattr(
        "model.storyboard_image_batch.execute_query",
        lambda sql, params, fetch_one=False, fetch_all=False: None,
    )

    assert StoryboardImageBatchJobModel.count_active_before(2903) == 0
