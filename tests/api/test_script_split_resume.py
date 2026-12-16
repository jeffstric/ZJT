import asyncio
import json

import pytest

from config.constant import ScriptSplitConstants
from model.script_split_segment import ScriptSplitSegment
from model.script_split_task import ScriptSplitTask
from api import script_split
from api.script_split import (
    _resume_target_state,
    _validate_world_scene_precondition,
    ScriptSplitPreconditionError,
)


@pytest.fixture(autouse=True)
def _mock_token_resolution(monkeypatch):
    """身份以 token 解析为准（"伪主人"修复后 X-User-Id 自报头不再是身份来源，
    直接调用端点函数时需 mock token 属主与 user_id 一致）。
    save_field 默认 no-op：带新 token 恢复任务时会持久化 token，测试不需要真写库；
    个别用例自行 monkeypatch 覆盖本默认。"""
    monkeypatch.setattr(
        "model.user_tokens.UserTokensModel.get_user_id_by_token",
        staticmethod(lambda token: 7 if token == "t7" else None),
    )
    monkeypatch.setattr(
        "api.script_split.ScriptSplitTaskModel.save_field",
        staticmethod(lambda *args, **kwargs: None),
    )


def test_resume_targets_publishing_when_final_result_exists():
    task = ScriptSplitTask(
        status=ScriptSplitConstants.STATUS_PAUSED,
        phase="publishing",
        segment_plan_json={"segments": [{}]},
        final_result_json={"shot_groups": []},
    )

    assert _resume_target_state(task) == ScriptSplitConstants.STATUS_PUBLISHING


def test_request_config_normalizes_sequence_mode():
    assert script_split._normalize_request_config({})["sequence_mode"] == "balanced"
    assert script_split._normalize_request_config({"sequence_mode": " QUALITY "})["sequence_mode"] == "quality"


def test_request_config_rejects_unknown_sequence_mode():
    try:
        script_split._normalize_request_config({"sequence_mode": "turbo"})
    except ValueError as exc:
        assert "sequence_mode" in str(exc)
    else:
        raise AssertionError("unknown sequence_mode should be rejected")


def _patch_location_counts(monkeypatch, total, with_image):
    monkeypatch.setattr(
        script_split.LocationModel, "count_by_world", lambda wid: total
    )
    monkeypatch.setattr(
        script_split.LocationModel,
        "count_with_image_by_world",
        lambda wid: with_image,
    )


def test_precondition_skips_when_world_id_missing(monkeypatch):
    """world_id 缺失（如 cli 来源）时跳过校验，且不查 DB。"""
    def boom(*args, **kwargs):
        raise AssertionError("should not query DB when world_id missing")
    monkeypatch.setattr(script_split.LocationModel, "count_by_world", boom)
    monkeypatch.setattr(script_split.LocationModel, "count_with_image_by_world", boom)

    asyncio.run(_validate_world_scene_precondition(None))
    asyncio.run(_validate_world_scene_precondition(""))


def test_precondition_raises_when_world_has_no_scene(monkeypatch):
    _patch_location_counts(monkeypatch, total=0, with_image=0)
    with pytest.raises(ScriptSplitPreconditionError) as exc:
        asyncio.run(_validate_world_scene_precondition(252))
    assert exc.value.code == "world_no_scene"


def test_precondition_raises_when_no_scene_has_image(monkeypatch):
    """有场景但全部无参考图 → 阻止（world_no_scene_image）。"""
    _patch_location_counts(monkeypatch, total=5, with_image=0)
    with pytest.raises(ScriptSplitPreconditionError) as exc:
        asyncio.run(_validate_world_scene_precondition(246))
    assert exc.value.code == "world_no_scene_image"


def test_precondition_passes_when_world_has_imaged_scene(monkeypatch):
    """至少 1 个场景有参考图 → 放行（不抛异常）。"""
    _patch_location_counts(monkeypatch, total=5, with_image=2)
    asyncio.run(_validate_world_scene_precondition(246))


def test_script_content_precondition_rejects_placeholder_text():
    """剧本内容信息不足（如被占位文本覆盖）→ 创建任务前直接拒绝。

    背景：2026-10-15 事故——剧本被 AI 探针文本覆盖为 13 字占位符后，
    拆分任务在规划阶段反复 plan_no_segments 失败；应创建时就 4xx 提示。
    """
    from api.script_split import _validate_script_content_precondition

    with pytest.raises(ScriptSplitPreconditionError) as exc:
        _validate_script_content_precondition("【PROBE-4】")
    assert exc.value.code == "script_content_insufficient"
    assert "剧本内容信息不足" in exc.value.message
    assert "请检查剧本内容" in exc.value.message

    with pytest.raises(ScriptSplitPreconditionError):
        _validate_script_content_precondition("")
    with pytest.raises(ScriptSplitPreconditionError):
        _validate_script_content_precondition(None)


def test_script_content_precondition_passes_for_normal_script():
    from api.script_split import _validate_script_content_precondition

    normal = "# 第2集：运河边的回声\n\n" + "王奶奶坐在运河边，慢慢讲起往事。" * 5
    _validate_script_content_precondition(normal)


def test_character_contract_pause_exposes_sanitized_validation_details(monkeypatch):
    task = ScriptSplitTask(
        id=22,
        user_id=7,
        status=ScriptSplitConstants.STATUS_PAUSED,
        last_error_code=ScriptSplitConstants.ERROR_CHARACTER_PROMPT_CONTRACT_INVALID,
        last_error_message="角色提示词硬校验失败",
    )
    segment = ScriptSplitSegment(
        task_id=22,
        segment_index=1,
        validation_errors=[{
            "code": "character_prompt_name_invalid",
            "message": "必须使用奶昔_Milkshake",
            "field": "opening_frame_description",
            "actual_name": "奶昔",
            "expected_name": "奶昔_Milkshake",
            "_hard_gate": True,
            "_hard_gate_type": "character_prompt",
            "_character_hard_round": 3,
        }],
    )
    monkeypatch.setattr(
        script_split.ScriptSplitSegmentModel,
        "get_first_uncompleted",
        lambda _task_id: segment,
    )

    data = asyncio.run(script_split._public_task_status(task))

    assert data["validation_errors"][0]["expected_name"] == "奶昔_Milkshake"
    assert data["validation_errors"][0]["actual_name"] == "奶昔"
    assert "_character_hard_round" not in data["validation_errors"][0]


def test_resume_targets_generating_when_plan_exists():
    task = ScriptSplitTask(
        status=ScriptSplitConstants.STATUS_PAUSED,
        phase="segment_generation",
        segment_plan_json={"segments": [{}]},
    )

    assert _resume_target_state(task) == ScriptSplitConstants.STATUS_GENERATING


def test_resume_targets_queued_without_plan():
    task = ScriptSplitTask(
        status=ScriptSplitConstants.STATUS_PAUSED,
        phase="planning",
    )

    assert _resume_target_state(task) == ScriptSplitConstants.STATUS_QUEUED


def test_resume_endpoint_restores_planned_task_to_generating(monkeypatch):
    task = ScriptSplitTask(
        id=23,
        user_id=7,
        status=ScriptSplitConstants.STATUS_PAUSED,
        phase="segment_generation",
        progress=42,
        segment_plan_json={"segments": [{}]},
    )
    updates = []
    reset_budgets = []

    async def fake_get_task(_task_id):
        return task

    monkeypatch.setattr(script_split, "_get_task_async", fake_get_task)
    monkeypatch.setattr(
        script_split.ScriptSplitTaskModel,
        "update_status",
        lambda *args, **kwargs: updates.append((args, kwargs)),
    )
    monkeypatch.setattr(
        script_split.ScriptSplitSegmentModel,
        "reset_retry_budget",
        lambda task_id, preserve_exhausted_budget=False: reset_budgets.append(
            (task_id, preserve_exhausted_budget)
        ),
        raising=False,
    )

    response = asyncio.run(script_split.resume_task(
        task_id=23,
        request=None,
        auth_token="t7",
        user_id=7,
    ))

    assert response["data"]["status"] == ScriptSplitConstants.STATUS_GENERATING
    assert reset_budgets == [(23, False)]
    assert updates == [
        ((23, ScriptSplitConstants.STATUS_GENERATING), {
            "phase": "segment_generation",
            "progress": 42,
            "clear_error": True,
        })
    ]


def test_resume_qc_exhausted_task_preserves_round_for_forced_accept(monkeypatch):
    task = ScriptSplitTask(
        id=24,
        user_id=7,
        status=ScriptSplitConstants.STATUS_PAUSED,
        phase="segment_generation",
        progress=42,
        segment_plan_json={"segments": [{}]},
        last_error_code="segment_qc_failed",
    )
    updates = []
    reset_budgets = []

    async def fake_get_task(_task_id):
        return task

    monkeypatch.setattr(script_split, "_get_task_async", fake_get_task)
    monkeypatch.setattr(
        script_split.ScriptSplitTaskModel,
        "update_status",
        lambda *args, **kwargs: updates.append((args, kwargs)),
    )
    monkeypatch.setattr(
        script_split.ScriptSplitSegmentModel,
        "reset_retry_budget",
        lambda task_id, preserve_exhausted_budget=False: reset_budgets.append(
            (task_id, preserve_exhausted_budget)
        ),
        raising=False,
    )

    response = asyncio.run(script_split.resume_task(
        task_id=24,
        request=None,
        auth_token="t7",
        user_id=7,
    ))

    assert response["data"]["status"] == ScriptSplitConstants.STATUS_GENERATING
    # 仍会调用（重置其余无候选段），但 preserve=True：有候选段的 QC 轮数保留，
    # 引擎下一 tick 直接强制接纳（逐段语义见 tests/model/test_script_split_segment.py）。
    assert reset_budgets == [(24, True)]
    assert updates == [
        ((24, ScriptSplitConstants.STATUS_GENERATING), {
            "phase": "segment_generation",
            "progress": 42,
            "clear_error": True,
        })
    ]


def test_resume_retry_exhausted_task_preserves_budget_when_candidate_exists(monkeypatch):
    task = ScriptSplitTask(
        id=25,
        user_id=7,
        status=ScriptSplitConstants.STATUS_PAUSED,
        phase="segment_generation",
        progress=42,
        segment_plan_json={"segments": [{}]},
        last_error_code="segment_max_retries",
    )
    segment = ScriptSplitSegment(
        task_id=25,
        segment_index=1,
        parsed_result_json={"shot_groups": [{"shots": []}]},
    )
    reset_budgets = []

    async def fake_get_task(_task_id):
        return task

    monkeypatch.setattr(script_split, "_get_task_async", fake_get_task)
    monkeypatch.setattr(
        script_split.ScriptSplitSegmentModel,
        "get_first_uncompleted",
        lambda _task_id: segment,
    )
    monkeypatch.setattr(
        script_split.ScriptSplitSegmentModel,
        "reset_retry_budget",
        lambda task_id, preserve_exhausted_budget=False: reset_budgets.append(
            (task_id, preserve_exhausted_budget)
        ),
    )
    monkeypatch.setattr(
        script_split.ScriptSplitTaskModel,
        "update_status",
        lambda *args, **kwargs: None,
    )

    response = asyncio.run(script_split.resume_task(
        task_id=25,
        request=None,
        auth_token="t7",
        user_id=7,
    ))

    assert response["data"]["status"] == ScriptSplitConstants.STATUS_GENERATING
    assert reset_budgets == [(25, True)]


def test_resume_resets_all_parallel_exhausted_segments(monkeypatch):
    """回归（task 364）：效果模式并行耗尽，段 2、段 5 同时 3 次调用失败且均无
    候选。此前只重置第一个未完成段，段 5 恢复后在下一 tick 零调用直接再次
    paused，每点一次「继续」只能推进一段。"""
    task = ScriptSplitTask(
        id=364,
        user_id=7,
        status=ScriptSplitConstants.STATUS_PAUSED,
        phase="segment_generation",
        segment_plan_json={"segments": [{}]},
        last_error_code="segment_max_retries",
    )
    segments = [
        ScriptSplitSegment(
            task_id=364,
            segment_index=index,
            status="failed",
            validation_errors=[{
                "code": "segment_call_failed",
                "message": "算力不足",
                "_call_failure_count": 3,
            }],
        )
        for index in (2, 5)
    ]
    segment_updates = []

    async def fake_get_task(_task_id):
        return task

    monkeypatch.setattr(script_split, "_get_task_async", fake_get_task)
    monkeypatch.setattr(
        script_split.ScriptSplitSegmentModel,
        "get_first_uncompleted",
        lambda _task_id: segments[0],
    )
    monkeypatch.setattr(
        script_split.ScriptSplitSegmentModel,
        "get_all_uncompleted",
        lambda _task_id: segments,
    )
    monkeypatch.setattr(
        "model.script_split_segment.execute_update",
        lambda sql, params: segment_updates.append(params),
    )
    monkeypatch.setattr(
        script_split.ScriptSplitTaskModel,
        "update_status",
        lambda *args, **kwargs: None,
    )

    response = asyncio.run(script_split.resume_task(
        task_id=364,
        request=None,
        auth_token="t7",
        user_id=7,
    ))

    assert response["data"]["status"] == ScriptSplitConstants.STATUS_GENERATING
    assert [params[3] for params in segment_updates] == [2, 5]
    for params in segment_updates:
        assert params[0] == "pending"
        assert json.loads(params[1])[0]["_call_failure_count"] == 0


def test_duplicate_submission_auto_resumes_paused_task(monkeypatch):
    paused_task = ScriptSplitTask(
        id=31,
        user_id=7,
        status=ScriptSplitConstants.STATUS_PAUSED,
        phase="segment_generation",
        progress=36,
        segment_plan_json={"segments": [{}]},
    )
    updates = []
    saved_fields = []
    reset_budgets = []

    monkeypatch.setattr(
        script_split.ScriptSplitTaskModel,
        "create_or_get_active",
        lambda *_args, **_kwargs: (31, False),
    )
    monkeypatch.setattr(
        script_split.ScriptSplitTaskModel,
        "get_by_id",
        lambda _task_id: paused_task,
    )
    monkeypatch.setattr(
        script_split.ScriptSplitTaskModel,
        "save_field",
        lambda *args, **kwargs: saved_fields.append((args, kwargs)),
    )
    monkeypatch.setattr(
        script_split.ScriptSplitTaskModel,
        "update_status",
        lambda *args, **kwargs: updates.append((args, kwargs)),
    )
    monkeypatch.setattr(
        script_split.ScriptSplitSegmentModel,
        "reset_retry_budget",
        lambda task_id, preserve_exhausted_budget=False: reset_budgets.append(
            (task_id, preserve_exhausted_budget)
        ),
        raising=False,
    )

    task_id, is_new = asyncio.run(script_split.create_split_task(
        user_id=7,
        source_type=ScriptSplitConstants.SOURCE_TYPE_STORYBOARD,
        source_id=9,
        source_node_key=None,
        script_content="同一份用于幂等键与恢复校验的完整测试剧本正文",
        request_config={"model": "test-model"},
        auth_token="fresh-token",
    ))

    assert (task_id, is_new) == (31, False)
    assert reset_budgets == [(31, False)]
    assert saved_fields == [((31,), {"auth_token": "fresh-token"})]
    assert updates == [
        ((31, ScriptSplitConstants.STATUS_GENERATING), {
            "phase": "segment_generation",
            "progress": 36,
            "clear_error": True,
        })
    ]


def test_duplicate_submission_does_not_restart_running_task(monkeypatch):
    running_task = ScriptSplitTask(
        id=32,
        user_id=7,
        status=ScriptSplitConstants.STATUS_GENERATING,
        phase="segment_generation",
        segment_plan_json={"segments": [{}]},
    )
    updates = []

    monkeypatch.setattr(
        script_split.ScriptSplitTaskModel,
        "create_or_get_active",
        lambda *_args, **_kwargs: (32, False),
    )
    monkeypatch.setattr(
        script_split.ScriptSplitTaskModel,
        "get_by_id",
        lambda _task_id: running_task,
    )
    monkeypatch.setattr(
        script_split.ScriptSplitTaskModel,
        "update_status",
        lambda *args, **kwargs: updates.append((args, kwargs)),
    )

    task_id, is_new = asyncio.run(script_split.create_split_task(
        user_id=7,
        source_type=ScriptSplitConstants.SOURCE_TYPE_STORYBOARD,
        source_id=9,
        source_node_key=None,
        script_content="同一份用于幂等键与恢复校验的完整测试剧本正文",
        request_config={"model": "test-model"},
    ))

    assert (task_id, is_new) == (32, False)
    assert updates == []


def test_create_task_replaces_client_character_contract_with_server_snapshot(monkeypatch):
    captured = {}
    server_snapshot = {
        "version": 1,
        "world_id": 823,
        "characters": [{
            "character_db_id": 17,
            "canonical_name": "奶昔_Milkshake",
        }],
    }

    async def no_precondition(_world_id):
        return None

    def fake_active_key(*_args):
        captured["active_key_config"] = dict(_args[-1])
        return "safe-key"

    def fake_create(*args):
        captured["persisted_config"] = args[7]
        return 91, True

    monkeypatch.setattr(script_split, "_validate_world_scene_precondition", no_precondition)
    monkeypatch.setattr(script_split, "compute_active_key", fake_active_key)
    monkeypatch.setattr(
        script_split,
        "build_character_contract_snapshot",
        lambda world_id: server_snapshot if world_id == 823 else None,
    )
    monkeypatch.setattr(
        script_split.ScriptSplitTaskModel,
        "create_or_get_active",
        fake_create,
    )

    task_id, is_new = asyncio.run(script_split.create_split_task(
        user_id=7,
        source_type=ScriptSplitConstants.SOURCE_TYPE_STORYBOARD,
        source_id=9,
        source_node_key=None,
        script_content="用于角色契约快照注入校验的完整测试剧本正文内容",
        request_config={
            "world_id": 823,
            "_character_contract": {
                "characters": [{"canonical_name": "奶昔"}],
            },
        },
    ))

    assert (task_id, is_new) == (91, True)
    assert "_character_contract" not in captured["active_key_config"]
    assert captured["persisted_config"]["_character_contract"] == server_snapshot


def test_duplicate_submission_refreshes_token_and_resumes_waiting_auth(monkeypatch):
    waiting_task = ScriptSplitTask(
        id=33,
        user_id=7,
        status=ScriptSplitConstants.STATUS_WAITING_AUTH,
        phase="planning",
        progress=8,
    )
    updates = []
    saved_fields = []

    monkeypatch.setattr(
        script_split.ScriptSplitTaskModel,
        "create_or_get_active",
        lambda *_args, **_kwargs: (33, False),
    )
    monkeypatch.setattr(
        script_split.ScriptSplitTaskModel,
        "get_by_id",
        lambda _task_id: waiting_task,
    )
    monkeypatch.setattr(
        script_split.ScriptSplitTaskModel,
        "save_field",
        lambda *args, **kwargs: saved_fields.append((args, kwargs)),
    )
    monkeypatch.setattr(
        script_split.ScriptSplitTaskModel,
        "update_status",
        lambda *args, **kwargs: updates.append((args, kwargs)),
    )

    task_id, is_new = asyncio.run(script_split.create_split_task(
        user_id=7,
        source_type=ScriptSplitConstants.SOURCE_TYPE_STORYBOARD,
        source_id=9,
        source_node_key=None,
        script_content="同一份用于幂等键与恢复校验的完整测试剧本正文",
        request_config={"model": "test-model"},
        auth_token="renewed-token",
    ))

    assert (task_id, is_new) == (33, False)
    assert saved_fields == [((33,), {"auth_token": "renewed-token"})]
    assert updates == [
        ((33, ScriptSplitConstants.STATUS_QUEUED), {
            "phase": "queued",
            "progress": 5,
            "clear_error": True,
        })
    ]


def test_resume_without_plan_resets_plan_retry_checkpoint(monkeypatch):
    """恢复到 queued（重新规划）时清除规划重试检查点，给满重试预算。"""
    task = ScriptSplitTask(
        id=26,
        user_id=7,
        status=ScriptSplitConstants.STATUS_PAUSED,
        phase="planning",
        request_config={
            "sequence_mode": "quality",
            ScriptSplitConstants.PLAN_CHECKPOINT_CONFIG_KEY: {
                "attempt": 2,
                "last_errors": [
                    {"code": "segment_gap", "message": "未覆盖全部 block"},
                ],
            },
        },
    )
    saved_fields = []

    async def fake_get_task(_task_id):
        return task

    monkeypatch.setattr(script_split, "_get_task_async", fake_get_task)
    monkeypatch.setattr(
        script_split.ScriptSplitTaskModel,
        "update_status",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        script_split.ScriptSplitTaskModel,
        "save_field",
        lambda task_id, **fields: saved_fields.append((task_id, fields)),
    )
    monkeypatch.setattr(
        script_split.ScriptSplitSegmentModel,
        "reset_retry_budget",
        lambda *_args, **_kwargs: None,
        raising=False,
    )

    response = asyncio.run(script_split.resume_task(
        task_id=26,
        request=None,
        auth_token="t7",
        user_id=7,
    ))

    assert response["data"]["status"] == ScriptSplitConstants.STATUS_QUEUED
    cleared = [
        fields for _task_id, fields in saved_fields
        if "request_config" in fields
    ]
    assert len(cleared) == 1
    assert (
        ScriptSplitConstants.PLAN_CHECKPOINT_CONFIG_KEY
        not in cleared[0]["request_config"]
    )
    assert cleared[0]["request_config"]["sequence_mode"] == "quality"
