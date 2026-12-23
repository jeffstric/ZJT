import asyncio
from types import SimpleNamespace

import pytest

from llm import script_parser
from llm import script_segment_planner
from llm.script_split_qc_agent import QcIssue, QcReport
from config.constant import ScriptSplitConstants, ScriptSplitQcConstants
from model.script_split_segment import ScriptSplitSegment
from model.script_split_task import ScriptSplitTask
from services import script_split_engine
from services.storyboard_spatial.three_framing import ring_degrees


PLAN_ANCHORS = [
    {
        "block_id": "block_0001",
        "start_line": 1,
        "end_line": 1,
        "summary": "开场",
        "content": "INT. ROOM - DAY",
    }
]


import pytest


@pytest.fixture(autouse=True)
def _register_enterprise_spatial_provider(monkeypatch):
    """3D 商业实现已迁 enterprise 包：本文件经主仓编排层触发商业链路，
    统一注册真实 Provider 并放行许可证 gate（本地无许可证）。"""
    import enterprise.services.license.runtime as license_runtime_module

    monkeypatch.setattr(license_runtime_module, "require_commercial_license", lambda: None)
    monkeypatch.setattr(license_runtime_module, "is_commercial_license_allowed", lambda: True)
    from services.storyboard_spatial.commercial_provider import (
        EnterpriseStoryboardSpatialProvider,
    )
    from services.storyboard_spatial import provider as spatial_provider_module

    monkeypatch.setattr(
        spatial_provider_module, "_provider", EnterpriseStoryboardSpatialProvider()
    )


def _segment_plan():
    return {
        "schema_version": 1,
        "segments": [
            {
                "segment_id": "seg_0001",
                "block_ids": ["block_0001"],
                "title": "开场",
                "summary": "角色进入房间",
                "continuity_notes": "角色站在门边",
            }
        ],
    }


def _planning_task(**overrides):
    values = {
        "id": 81,
        "script_content": "INT. ROOM - DAY",
        "request_config": {},
        "auth_token": "secret-token",
        "plan_revision": 0,
    }
    values.update(overrides)
    return ScriptSplitTask(**values)


def _disable_plan_persistence(monkeypatch):
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "update_plan",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "update_status",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "replace_all",
        lambda *_args, **_kwargs: None,
    )


async def _empty_db_locations(_config=None):
    return []


def _mock_db_locations(monkeypatch, locations=None):
    result = list(locations or [])

    async def _loader(_config=None):
        return result

    monkeypatch.setattr(
        script_split_engine,
        "_load_current_db_locations",
        _loader,
    )


def test_step_plan_correlates_retry_attempts_and_validation_logs(monkeypatch):
    """规划重试跨 tick：一次 step_plan 只调一次 LLM，失败检查点持久化后让出 tick。"""
    # plan_segments / write_plan_validation_log 均被 mock，开启诊断开关只为
    # 拿到真实 log_context 上下文，不会产生文件写入。
    monkeypatch.setattr(ScriptSplitConstants, "PLANNER_DIAGNOSTIC_LOGGING_ENABLED", True)
    task = _planning_task()
    plan_calls = []
    validation_logs = []
    saved_fields = []

    async def fake_plan_segments(**kwargs):
        plan_calls.append(kwargs)
        if len(plan_calls) == 1:
            return {}, "stop"
        return _segment_plan(), "stop"

    async def fake_write_validation(context, payload):
        validation_logs.append((context, payload))

    monkeypatch.setattr(script_segment_planner, "plan_segments", fake_plan_segments)
    monkeypatch.setattr(
        script_segment_planner,
        "write_plan_validation_log",
        fake_write_validation,
    )
    monkeypatch.setattr(script_split_engine, "anchorize_script", lambda _script: PLAN_ANCHORS)
    monkeypatch.setattr(script_split_engine, "_is_cancelled", lambda _task_id: False)
    _mock_db_locations(monkeypatch, [])
    validation_results = iter([
        (False, [{"code": "segment_gap", "message": "未覆盖全部 block"}]),
        (True, []),
    ])
    monkeypatch.setattr(
        script_split_engine,
        "validate_segment_plan",
        lambda _plan, _anchors: next(validation_results),
    )
    monkeypatch.setattr(
        script_split_engine,
        "plan_to_segments",
        lambda _plan, _anchors: [{"segment_index": 1}],
    )
    _disable_plan_persistence(monkeypatch)
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "save_field",
        lambda task_id, **fields: saved_fields.append((task_id, fields)),
    )

    # tick 1：首次尝试校验失败，检查点持久化，本 tick 正常返回
    asyncio.run(script_split_engine.step_plan(task))

    assert len(plan_calls) == 1
    assert plan_calls[0]["log_context"].attempt == 1
    assert validation_logs[0][1]["passed"] is False
    assert validation_logs[0][1]["errors"][0]["code"] == "segment_gap"
    checkpoint_fields = [
        fields for _task_id, fields in saved_fields
        if "request_config" in fields
    ]
    assert len(checkpoint_fields) == 1
    checkpoint = checkpoint_fields[0]["request_config"][
        ScriptSplitConstants.PLAN_CHECKPOINT_CONFIG_KEY
    ]
    assert checkpoint["attempt"] == 1
    assert checkpoint["last_errors"][0]["code"] == "segment_gap"

    # tick 2：从检查点恢复，带 feedback 重试并成功，检查点被清除
    task2 = _planning_task(request_config=dict(checkpoint_fields[0]["request_config"]))
    saved_fields.clear()

    asyncio.run(script_split_engine.step_plan(task2))

    assert len(plan_calls) == 2
    assert plan_calls[1]["log_context"].attempt == 2
    assert "segment_gap" in plan_calls[1]["feedback"]
    assert validation_logs[1][1]["passed"] is True
    assert validation_logs[1][1]["segments"][0]["segment_id"] == "seg_0001"
    cleared = [
        fields for _task_id, fields in saved_fields
        if "request_config" in fields
    ]
    assert len(cleared) == 1
    assert (
        ScriptSplitConstants.PLAN_CHECKPOINT_CONFIG_KEY
        not in cleared[0]["request_config"]
    )


def test_step_plan_pauses_when_retry_budget_exhausted(monkeypatch):
    """第 PLAN_MAX_RETRIES 次尝试仍失败：持久化检查点后立即 TaskPaused。"""
    task = _planning_task()
    plan_calls = []

    async def fake_plan_segments(**kwargs):
        plan_calls.append(kwargs)
        return {}, "stop"

    async def fake_write_validation(*_args, **_kwargs):
        return None

    monkeypatch.setattr(script_segment_planner, "plan_segments", fake_plan_segments)
    monkeypatch.setattr(
        script_segment_planner,
        "write_plan_validation_log",
        fake_write_validation,
    )
    monkeypatch.setattr(script_split_engine, "anchorize_script", lambda _script: PLAN_ANCHORS)
    monkeypatch.setattr(script_split_engine, "_is_cancelled", lambda _task_id: False)
    _mock_db_locations(monkeypatch, [])
    monkeypatch.setattr(
        script_split_engine,
        "validate_segment_plan",
        lambda _plan, _anchors: (
            False,
            [{"code": "segment_gap", "message": "未覆盖全部 block"}],
        ),
    )
    _disable_plan_persistence(monkeypatch)
    saved_fields = []
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "save_field",
        lambda task_id, **fields: saved_fields.append((task_id, fields)),
    )

    # 前两次失败让出 tick；第三次（本轮首次调用即达到上限）应 TaskPaused
    for attempt_index in range(ScriptSplitConstants.PLAN_MAX_RETRIES - 1):
        asyncio.run(script_split_engine.step_plan(task))
        cfg = task.get_request_config()
        task = _planning_task(request_config=cfg)

    with pytest.raises(script_split_engine.TaskPaused) as exc_info:
        asyncio.run(script_split_engine.step_plan(task))

    assert exc_info.value.code == "segment_gap"
    assert exc_info.value.message == "未覆盖全部 block"
    assert len(plan_calls) == ScriptSplitConstants.PLAN_MAX_RETRIES


def test_step_plan_immediately_pauses_when_checkpoint_exhausted(monkeypatch):
    """检查点已达上限：不再调用 LLM，直接以持久化的首个错误暂停。"""
    task = _planning_task(request_config={
        ScriptSplitConstants.PLAN_CHECKPOINT_CONFIG_KEY: {
            "attempt": ScriptSplitConstants.PLAN_MAX_RETRIES,
            "last_errors": [
                {"code": "segment_gap", "message": "未覆盖全部 block"},
            ],
        },
    })
    plan_calls = []

    async def fake_plan_segments(**kwargs):
        plan_calls.append(kwargs)
        return _segment_plan(), "stop"

    monkeypatch.setattr(script_segment_planner, "plan_segments", fake_plan_segments)
    monkeypatch.setattr(script_split_engine, "anchorize_script", lambda _script: PLAN_ANCHORS)
    _mock_db_locations(monkeypatch, [])

    with pytest.raises(script_split_engine.TaskPaused) as exc_info:
        asyncio.run(script_split_engine.step_plan(task))

    assert exc_info.value.code == "segment_gap"
    assert plan_calls == []


def test_step_plan_logs_timeout_without_auth_token(monkeypatch):
    task = _planning_task()
    validation_logs = []

    async def timeout_plan(**_kwargs):
        raise asyncio.TimeoutError

    async def fake_write_validation(_context, payload):
        validation_logs.append(payload)

    monkeypatch.setattr(script_segment_planner, "plan_segments", timeout_plan)
    monkeypatch.setattr(
        script_segment_planner,
        "write_plan_validation_log",
        fake_write_validation,
    )
    monkeypatch.setattr(script_split_engine, "anchorize_script", lambda _script: PLAN_ANCHORS)
    monkeypatch.setattr(script_split_engine, "_is_cancelled", lambda _task_id: False)
    _mock_db_locations(monkeypatch, [])

    with pytest.raises(script_split_engine.EngineError) as exc_info:
        asyncio.run(script_split_engine.step_plan(task))

    assert exc_info.value.code == "plan_timeout"
    assert validation_logs[0]["errors"][0]["code"] == "plan_timeout"
    assert "secret-token" not in str(validation_logs)


def test_step_plan_uses_strategy_prompt_and_persists_compiled_registry(monkeypatch):
    task = _planning_task(request_config={"sequence_mode": "quality"})
    raw_plan = _segment_plan()
    compiled_plan = dict(
        raw_plan,
        compiled_registry={
            "characters": [],
            "locations": [],
            "props": [],
            "spatial_world": {"space_units": []},
        },
    )
    plan_calls = []
    saved_fields = []

    class FakeStrategy:
        def build_planning_prompt(self, anchors, max_output_tokens, db_locations=None):
            assert anchors == PLAN_ANCHORS
            assert max_output_tokens > 0
            return "enterprise-quality-prompt"

        def compile_plan(self, plan, anchors, db_locations=None):
            assert plan == raw_plan
            assert anchors == PLAN_ANCHORS
            assert db_locations == []
            return compiled_plan

    async def fake_plan_segments(**kwargs):
        plan_calls.append(kwargs)
        return raw_plan, "stop"

    async def fake_write_validation(*_args, **_kwargs):
        return None

    monkeypatch.setattr(
        script_split_engine,
        "get_script_split_strategy",
        lambda _mode: FakeStrategy(),
    )
    monkeypatch.setattr(script_segment_planner, "plan_segments", fake_plan_segments)
    monkeypatch.setattr(
        script_segment_planner,
        "write_plan_validation_log",
        fake_write_validation,
    )
    monkeypatch.setattr(script_split_engine, "anchorize_script", lambda _script: PLAN_ANCHORS)
    monkeypatch.setattr(script_split_engine, "_is_cancelled", lambda _task_id: False)
    _mock_db_locations(monkeypatch, [])
    monkeypatch.setattr(
        script_split_engine,
        "validate_segment_plan",
        lambda _plan, _anchors: (True, []),
    )
    monkeypatch.setattr(
        script_split_engine,
        "plan_to_segments",
        lambda plan, _anchors: [{"segment_index": 1}] if plan is compiled_plan else [],
    )
    _disable_plan_persistence(monkeypatch)
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "save_field",
        lambda task_id, **fields: saved_fields.append((task_id, fields)),
    )

    asyncio.run(script_split_engine.step_plan(task))

    assert plan_calls[0]["prompt_override"] == "enterprise-quality-prompt"
    assert saved_fields == [(81, {"accepted_registry_json": compiled_plan["compiled_registry"]})]


def test_quality_parallel_batch_starts_multiple_segments_together(monkeypatch):
    task = ScriptSplitTask(id=91, total_segment_count=4)
    segments = [
        ScriptSplitSegment(
            task_id=91,
            segment_index=index,
            segment_id=f"seg_{index:04d}",
            source_content=f"segment {index}",
        )
        for index in range(1, 4)
    ]
    started = []
    release = asyncio.Event()
    saved_fields = []

    async def fake_generate(
        _task, _segment=None, _parallel_child=False, _all_segments=None,
        step_deadline=None,
    ):
        assert _parallel_child is True
        assert _all_segments == segments
        started.append(_segment.segment_index)
        if len(started) == 3:
            release.set()
        await asyncio.wait_for(release.wait(), timeout=1)

    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "get_all",
        lambda _task_id: segments,
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "get_uncompleted",
        lambda _task_id, _limit: segments,
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "count_by_status",
        lambda *_args: 2,
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "get_first_uncompleted",
        lambda _task_id: segments[2],
    )
    monkeypatch.setattr(script_split_engine, "_is_cancelled", lambda _task_id: False)
    monkeypatch.setattr(script_split_engine, "step_generate_segment", fake_generate)
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "save_field",
        lambda task_id, **fields: saved_fields.append((task_id, fields)),
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "update_status",
        lambda *_args, **_kwargs: None,
    )
    def fake_sync(task_id, total, previous_progress=None, current_segment_index=None):
        fields = {
            "completed_segment_count": 2,
            "current_segment_index": current_segment_index,
        }
        saved_fields.append((task_id, fields))
        return (50, 2)

    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "sync_generation_progress",
        fake_sync,
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "count_completed_segments",
        lambda _task_id: 2,
    )

    asyncio.run(script_split_engine._step_generate_parallel_batch(task, object()))

    assert started == [1, 2, 3]
    assert saved_fields[-1][1]["completed_segment_count"] == 2
    assert saved_fields[-1][1]["current_segment_index"] == 3


def test_parallel_forced_accept_preserves_planned_continuity_contract(monkeypatch):
    parsed = {
        "characters": [], "locations": [], "props": [],
        "spatial_world": {"space_units": []}, "shot_groups": [],
    }
    segment = ScriptSplitSegment(
        task_id=72,
        segment_index=2,
        segment_id="seg_0002",
        source_content="短剧本",
    )
    task = ScriptSplitTask(id=72, continuity_state_json={"legacy": True})
    continuity_in = {"location_id": "loc_001", "characters": ["char_001"]}
    forced_errors = [{"code": "QC_REJECTED", "_forced_accept": True}]
    saved = []

    class QualityStrategy:
        @staticmethod
        def build_segment_context(_plan, segment_id):
            assert segment_id == "seg_0002"
            return {"spatial_contract": {"continuity_in": continuity_in}}

    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_success",
        lambda *args, **kwargs: saved.append((args, kwargs)),
    )

    script_split_engine._complete_segment_result(
        task=task,
        seg=segment,
        parsed=parsed,
        strategy=QualityStrategy(),
        plan={"segments": []},
        registry=script_split_engine.AcceptedRegistry(),
        total=3,
        parallel_child=True,
        validation_errors=forced_errors,
    )

    assert len(saved) == 1
    assert saved[0][1]["continuity_in"] == continuity_in
    assert saved[0][1]["validation_errors"] == forced_errors


def test_segment_retry_passes_previous_parsed_result(monkeypatch):
    first_parsed = {
        "characters": [],
        "locations": [],
        "props": [],
        "spatial_world": {"space_units": []},
        "shot_groups": [],
        "attempt": 1,
    }
    second_parsed = {
        "characters": [],
        "locations": [],
        "props": [],
        "spatial_world": {"space_units": []},
        "shot_groups": [],
        "attempt": 2,
    }
    parse_calls = []
    parse_results = iter([first_parsed, second_parsed])

    async def fake_parse_script_to_shots(**kwargs):
        parse_calls.append(kwargs)
        return next(parse_results)

    validation_results = iter([
        (False, [{"code": "candidate_invalid", "message": "first failed"}]),
        (True, []),
    ])

    segment = ScriptSplitSegment(
        task_id=7,
        segment_index=1,
        segment_id="seg_0001",
        source_block_ids=["block_0001"],
        source_content="INT. ROOM - DAY",
    )
    task = ScriptSplitTask(
        id=7,
        request_config={"enable_qc": True, "qc_max_rounds": 2},
        accepted_registry_json={},
        continuity_state_json={},
        total_segment_count=1,
        completed_segment_count=0,
    )

    monkeypatch.setattr(script_parser, "parse_script_to_shots", fake_parse_script_to_shots)
    monkeypatch.setattr(script_split_engine, "_is_cancelled", lambda _task_id: False)
    _mock_db_locations(monkeypatch, [])
    monkeypatch.setattr(
        script_split_engine,
        "_validate_segment",
        lambda _parsed, _registry: next(validation_results),
    )
    async def passing_qc(**_kwargs):
        return QcReport(passed=True)
    monkeypatch.setattr(script_split_engine, "run_script_split_qc", passing_qc, raising=False)
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "get_first_uncompleted",
        lambda _task_id: segment,
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "get_completed",
        lambda _task_id: [],
    )
    for method_name in ("mark_generating", "save_success"):
        monkeypatch.setattr(
            script_split_engine.ScriptSplitSegmentModel,
            method_name,
            lambda *args, **kwargs: None,
        )
    def fake_save_failure(_task_id, _segment_index, errors, **kwargs):
        segment.attempt_count += 1
        segment.validation_errors = errors
        if kwargs.get("parsed_result") is not None:
            segment.parsed_result_json = kwargs["parsed_result"]

    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_failure",
        fake_save_failure,
    )
    for method_name in ("save_field", "increment_completed", "update_status", "sync_generation_progress"):
        monkeypatch.setattr(
            script_split_engine.ScriptSplitTaskModel,
            method_name,
            lambda *args, **kwargs: None,
        )

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(parse_calls) == 1
    assert parse_calls[0]["previous_parsed_result"] is None
    assert segment.get_parsed_result() is first_parsed
    assert segment.get_validation_errors()[0]["code"] == "candidate_invalid"

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(parse_calls) == 2
    assert parse_calls[1]["previous_parsed_result"] is first_parsed
    assert parse_calls[1]["qc_feedback"]["issues"][0]["code"] == "candidate_invalid"


def test_segment_llm_timeout_is_shorter_than_outer_step_watchdog():
    assert ScriptSplitConstants.LLM_CALL_TIMEOUT_SECONDS < (
        ScriptSplitConstants.WORKER_STEP_TIMEOUT_SECONDS
    )


def test_call_failure_does_not_consume_qc_round_budget(monkeypatch):
    parsed = {
        "characters": [], "locations": [], "props": [],
        "spatial_world": {"space_units": []}, "shot_groups": [],
    }
    segment = ScriptSplitSegment(
        task_id=71,
        segment_index=1,
        segment_id="seg_0001",
        source_content="短剧本",
        attempt_count=1,
        validation_errors=[{
            "code": "segment_call_failed",
            "severity": "error",
            "message": "network reset",
        }],
    )
    task = ScriptSplitTask(
        id=71,
        request_config={"enable_qc": True, "qc_max_rounds": 2},
        total_segment_count=1,
    )
    saved_failures = []

    async def fake_parse(**_kwargs):
        return parsed

    async def failing_qc(**_kwargs):
        return QcReport(passed=False, issues=[
            QcIssue(code="QC_REJECTED", severity="error", message="需要修复"),
        ])

    monkeypatch.setattr(script_parser, "parse_script_to_shots", fake_parse)
    monkeypatch.setattr(script_split_engine, "_validate_segment", lambda *_args: (True, []))
    monkeypatch.setattr(script_split_engine, "run_script_split_qc", failing_qc)
    _prepare_segment_generation_test(monkeypatch, task, segment)
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_failure",
        lambda *args, **kwargs: saved_failures.append((args, kwargs)),
    )

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(saved_failures) == 1
    assert saved_failures[0][1]["parsed_result"] is parsed


def test_retry_exhaustion_reuses_last_parseable_candidate(monkeypatch):
    parsed = {
        "characters": [], "locations": [], "props": [],
        "spatial_world": {"space_units": []},
        "shot_groups": [{"group_id": "grp_001", "shots": [{"shot_id": "s001"}]}],
    }
    segment = ScriptSplitSegment(
        task_id=72,
        segment_index=1,
        segment_id="seg_0001",
        source_content="短剧本",
        attempt_count=3,
        parsed_result_json=parsed,
        validation_errors=[{
            "code": "segment_call_failed",
            "severity": "error",
            "message": "invalid JSON response",
            "_call_failure_count": 2,
            "_qc_round": 1,
        }],
    )
    task = ScriptSplitTask(
        id=72,
        request_config={"enable_qc": True, "qc_max_rounds": 2},
        accepted_registry_json={},
        continuity_state_json={},
        total_segment_count=1,
    )
    saved = []

    async def failing_parse(**_kwargs):
        raise ValueError("invalid control character")

    monkeypatch.setattr(script_parser, "parse_script_to_shots", failing_parse)
    _prepare_segment_generation_test(monkeypatch, task, segment)
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_success",
        lambda *args, **kwargs: saved.append((args, kwargs)),
    )

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(saved) == 1
    assert saved[0][0][2] == parsed
    accepted_errors = saved[0][1]["validation_errors"]
    assert accepted_errors[0]["code"] == "segment_call_failed"
    assert accepted_errors[0]["_call_failure_count"] == 3
    assert accepted_errors[0]["_forced_accept"] is True


def _prepare_segment_generation_test(monkeypatch, task, segment):
    monkeypatch.setattr(script_split_engine, "_is_cancelled", lambda _task_id: False)
    _mock_db_locations(monkeypatch, [])
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "get_first_uncompleted",
        lambda _task_id: segment,
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "get_completed",
        lambda _task_id: [],
    )
    for method_name in (
        "mark_generating",
        "save_failure",
        "save_success",
        "save_post_processing_checkpoint",
    ):
        monkeypatch.setattr(
            script_split_engine.ScriptSplitSegmentModel,
            method_name,
            lambda *args, **kwargs: None,
        )
    for method_name in (
        "save_field",
        "increment_completed",
        "update_status",
        "sync_generation_progress",
        "get_by_id",
    ):
        monkeypatch.setattr(
            script_split_engine.ScriptSplitTaskModel,
            method_name,
            lambda *args, **kwargs: None,
        )


def _enable_quality_segment_context(monkeypatch):
    """给段上下文补 quality_mode：3D 回看/角色补写链路只在效果模式发生。

    2026-12-22 判定同源（three_code_gate 三态）后，回看排期、角色补写、
    道具锁定都要求 REQUESTED；这些用例用 speed 策略夹具，需显式声明效果
    模式，否则按「未要求 3D 代码」整链跳过。
    """
    original = script_split_engine._build_segment_context

    def _build(*args, **kwargs):
        context = original(*args, **kwargs)
        context["quality_mode"] = True
        return context

    monkeypatch.setattr(script_split_engine, "_build_segment_context", _build)


def test_segment_generation_materializes_before_all_validators_and_qc(monkeypatch):
    events = []
    raw = {
        "characters": [], "locations": [], "props": [],
        "shot_groups": [{"shots": [{"shot_id": "shot_raw"}]}],
    }
    materialized = {
        "characters": [], "locations": [], "props": [],
        "shot_groups": [{"shots": [{"shot_id": "shot_materialized"}]}],
    }
    segment = ScriptSplitSegment(
        task_id=800, segment_index=1, segment_id="seg_0001",
        source_content="短剧本",
    )
    task = ScriptSplitTask(
        id=800,
        request_config={"enable_qc": True, "qc_max_rounds": 2},
        segment_plan_json={"segments": [{"segment_id": "seg_0001"}]},
        accepted_registry_json={}, continuity_state_json={},
        total_segment_count=1,
    )

    class Strategy:
        parallel_enabled = False

        def build_segment_context(self, _plan, _segment_id):
            return {"upstream_spatial_handoff": {"canonical_state": {}}}

        def materialize_segment_result(self, parsed, *_args):
            assert parsed is raw
            events.append("materialize")
            return SimpleNamespace(parsed=materialized)

        def validate_segment_result(self, parsed, *_args):
            assert parsed is materialized
            events.append("segment")
            return []

        def validate_cross_segment(self, parsed, *_args):
            assert parsed is materialized
            events.append("cross")
            return []

    async def fake_parse(**_kwargs):
        return raw

    async def fake_structure(parsed, _cfg, plan=None):
        assert parsed is materialized
        events.append("structure")
        return []

    async def fake_qc(**kwargs):
        assert kwargs["parsed"] is materialized
        events.append("qc")
        return []

    monkeypatch.setattr(script_parser, "parse_script_to_shots", fake_parse)
    monkeypatch.setattr(script_split_engine, "get_script_split_strategy", lambda _mode: Strategy())
    monkeypatch.setattr(script_split_engine, "_validate_segment_location_structure", fake_structure)
    monkeypatch.setattr(script_split_engine, "_run_enabled_segment_qc", fake_qc)
    _prepare_segment_generation_test(monkeypatch, task, segment)

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert events == ["materialize", "structure", "segment", "cross", "qc"]


def test_disabled_qc_skips_local_and_agent_checks(monkeypatch):
    parsed = {
        "characters": [], "locations": [], "props": [],
        "spatial_world": {"space_units": []}, "shot_groups": [],
    }
    segment = ScriptSplitSegment(
        task_id=8, segment_index=1, segment_id="seg_0001",
        source_block_ids=["block_0001"], source_content="短剧本",
    )
    task = ScriptSplitTask(
        id=8, request_config={"enable_qc": False}, accepted_registry_json={},
        continuity_state_json={}, total_segment_count=1, completed_segment_count=0,
    )
    saved = []

    async def fake_parse(**_kwargs):
        return parsed

    def forbidden_local(*_args, **_kwargs):
        raise AssertionError("disabled QC must skip _validate_segment")

    async def forbidden_agent(**_kwargs):
        raise AssertionError("disabled QC must skip qc_agent")

    monkeypatch.setattr(script_parser, "parse_script_to_shots", fake_parse)
    monkeypatch.setattr(script_split_engine, "_validate_segment", forbidden_local)
    monkeypatch.setattr(script_split_engine, "run_script_split_qc", forbidden_agent, raising=False)
    _prepare_segment_generation_test(monkeypatch, task, segment)
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_success",
        lambda *args, **kwargs: saved.append((args, kwargs)),
    )

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(saved) == 1
    assert saved[0][0][2] is parsed


def test_space_review_waits_for_the_next_tick(monkeypatch):
    """导演台开启时，第一拍只落检查点；下一拍只做一次坐标回看，不再拆段。"""
    code = (
        "startScene('走廊');\n"
        "makeActor('哈利', 0, 0, {facing: 90, pose: 0.62});\n"
        "makeProp('南瓜灯', 0.42, 0.06, {id: 'prop_001', y: 0.45});\n"
        "setCamera(-1.9, 1.25, 1.5, 5.5, 0.75, 0, 50);\n"
    )
    parsed = {
        "characters": [],
        "locations": [],
        "props": [],
        "spatial_world": {"space_units": []},
        "shot_groups": [{"shots": [{"three_scene_code": code}]}],
    }
    segment = ScriptSplitSegment(
        task_id=91,
        segment_index=1,
        segment_id="seg_0001",
        source_block_ids=["block_0001"],
        source_content="短剧本",
    )
    task = ScriptSplitTask(
        id=91,
        request_config={"enable_qc": False, "enable_director_stage": True},
        accepted_registry_json={},
        continuity_state_json={},
        total_segment_count=1,
        completed_segment_count=0,
    )
    parse_calls = []
    review_calls = []
    failures = []
    successes = []

    async def fake_parse(**kwargs):
        parse_calls.append(kwargs)
        return parsed

    def fake_review(_cfg, _task, digest, _request_timeout=None):
        review_calls.append(digest)
        return (
            '{"shots":[{"index":0,"props":[{"id":"prop_001","y":0.56}]}]}'
        )

    def fake_save_failure(_task_id, _segment_index, errors, **kwargs):
        failures.append(errors)
        segment.attempt_count += 1
        segment.validation_errors = errors
        if kwargs.get("parsed_result") is not None:
            segment.parsed_result_json = kwargs["parsed_result"]

    monkeypatch.setattr(script_parser, "parse_script_to_shots", fake_parse)
    monkeypatch.setattr(script_split_engine, "_call_space_review_llm", fake_review)
    _prepare_segment_generation_test(monkeypatch, task, segment)
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_failure",
        fake_save_failure,
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_success",
        lambda *args, **kwargs: successes.append((args, kwargs)),
    )

    _enable_quality_segment_context(monkeypatch)
    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(parse_calls) == 1
    assert review_calls == []
    assert successes == []
    assert failures[0][0]["code"] == "space_review_pending"
    assert failures[0][0]["_space_review"] == 1
    assert failures[0][0]["_qc_round"] == 0
    assert failures[0][0]["_call_failure_count"] == 0
    assert failures[0][0]["_character_hard_round"] == 0
    assert "y: 0.45" in segment.get_parsed_result()["shot_groups"][0]["shots"][0]["three_scene_code"]

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(parse_calls) == 1
    assert len(review_calls) == 1
    assert "左膝" in review_calls[0]
    assert len(successes) == 1
    saved_code = successes[0][0][2]["shot_groups"][0]["shots"][0]["three_scene_code"]
    assert "makeProp('南瓜灯', 0.42, 0.06" in saved_code
    assert "y: 0.56" in saved_code


def _actor_fill_parsed():
    return {
        "characters": [{"id": "char_001", "name": "约瑟夫·斯坦杰逊"}],
        "locations": [],
        "props": [],
        "spatial_world": {"space_units": []},
        "shot_groups": [{"shots": [{
            "shot_id": "s013",
            "shot_type": "中景",
            "location_id": "loc_hall",
            "opening_frame_description": "【【约瑟夫·斯坦杰逊】】站在楼梯中段。",
            "three_scene_code": "setCamera(0.4, 1.5, -0.6, 0.2, 1.3, 0.6, 45);",
        }]}],
    }


def _review_pending_errors():
    return [{
        "code": "space_review_pending",
        "severity": "info",
        "message": "3D 空间已生成，下一轮对照实测坐标修订",
        "_space_review": 1,
        "_qc_round": 0,
        "_call_failure_count": 0,
        "_character_hard_round": 0,
    }]


def _actor_fill_task_and_segment(parsed, errors):
    segment = ScriptSplitSegment(
        task_id=91,
        segment_index=1,
        segment_id="seg_0001",
        source_block_ids=["block_0001"],
        source_content="短剧本",
        status="failed",
        parsed_result_json=parsed,
        validation_errors=errors,
    )
    task = ScriptSplitTask(
        id=91,
        request_config={"enable_qc": False, "enable_director_stage": True},
        accepted_registry_json={},
        continuity_state_json={},
        total_segment_count=1,
        completed_segment_count=0,
    )
    return task, segment


def _prepare_actor_fill_test(monkeypatch, task, segment, fill_llm, review_llm):
    """补写/回看 tick 的最小夹具：两个 LLM 调用都拦下，检查点写回 segment。"""
    fill_calls = []
    review_calls = []
    checkpoints = []

    def fake_fill(_cfg, _task, digest, _request_timeout=None):
        fill_calls.append(digest)
        return fill_llm()

    def fake_review(_cfg, _task, digest, _request_timeout=None):
        review_calls.append(digest)
        return review_llm()

    def fake_checkpoint(_task_id, _segment_index, errors, parsed_result=None):
        checkpoints.append((errors, parsed_result))
        segment.validation_errors = errors
        if parsed_result is not None:
            segment.parsed_result_json = parsed_result

    async def _no_reconcile(*args, **kwargs):
        return None

    def _forbid_parse(**kwargs):
        raise AssertionError("补写/回看 tick 不应重新拆段")

    monkeypatch.setattr(script_split_engine, "_call_actor_fill_llm", fake_fill)
    monkeypatch.setattr(script_split_engine, "_call_space_review_llm", fake_review)
    monkeypatch.setattr(script_split_engine, "_reconcile_desc_sides_logged", _no_reconcile)
    _prepare_segment_generation_test(monkeypatch, task, segment)
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_post_processing_checkpoint",
        fake_checkpoint,
    )
    monkeypatch.setattr(script_parser, "parse_script_to_shots", _forbid_parse)
    _enable_quality_segment_context(monkeypatch)
    return fill_calls, review_calls, checkpoints


def test_actor_fill_runs_before_space_review_and_waits_for_next_tick(monkeypatch):
    """有候选时本 tick 只做一次定向补写并落 done 检查点；回看推到下一 tick。"""
    task, segment = _actor_fill_task_and_segment(
        _actor_fill_parsed(), _review_pending_errors(),
    )
    fill_calls, review_calls, checkpoints = _prepare_actor_fill_test(
        monkeypatch, task, segment,
        fill_llm=lambda: (
            '{"characters":[{"name":"约瑟夫·斯坦杰逊","present":true,'
            '"x":0.2,"z":1.5,"facing":180,"pose":1}]}'
        ),
        review_llm=lambda: '{"shots":[]}',
    )

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(fill_calls) == 1
    assert "【候选 1】角色「约瑟夫·斯坦杰逊」" in fill_calls[0]
    assert review_calls == []
    errors, filled = checkpoints[0]
    # 回看 pending 原样保留，补写 done 追加在后面
    assert [error.get("code") for error in errors] == [
        "space_review_pending", "space_actor_fill_done",
    ]
    shot = filled["shot_groups"][0]["shots"][0]
    assert "makeActor('约瑟夫·斯坦杰逊', 0.2, 1.5" in shot["three_scene_code"]
    assert shot["location_diagnostics"][0]["code"] == "three_actor_fill_added"

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(fill_calls) == 1  # done 标记在，不重复付费
    assert len(review_calls) == 1


def test_actor_fill_skipped_without_candidates(monkeypatch):
    """没有"提到但链上没有"的角色时零开销：本 tick 直接进回看。"""
    parsed = _actor_fill_parsed()
    parsed["shot_groups"][0]["shots"][0]["opening_frame_description"] = "门厅空无一人。"
    task, segment = _actor_fill_task_and_segment(parsed, _review_pending_errors())
    fill_calls, review_calls, _checkpoints = _prepare_actor_fill_test(
        monkeypatch, task, segment,
        fill_llm=lambda: '{"characters":[]}',
        review_llm=lambda: '{"shots":[]}',
    )

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert fill_calls == []
    assert len(review_calls) == 1


def test_actor_fill_fail_open_keeps_first_draft(monkeypatch):
    """补写调用失败：保留第一稿 + failed 诊断 + 仍落 done，下一 tick 照常回看。"""
    task, segment = _actor_fill_task_and_segment(
        _actor_fill_parsed(), _review_pending_errors(),
    )

    def _boom():
        raise RuntimeError("LLM 502")

    fill_calls, review_calls, checkpoints = _prepare_actor_fill_test(
        monkeypatch, task, segment, fill_llm=_boom, review_llm=lambda: '{"shots":[]}',
    )

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(fill_calls) == 1 and review_calls == []
    errors, filled = checkpoints[0]
    assert any(error.get("code") == "space_actor_fill_done" for error in errors)
    shot = filled["shot_groups"][0]["shots"][0]
    assert "makeActor" not in shot["three_scene_code"]
    assert shot["location_diagnostics"][0]["code"] == "three_actor_fill_failed"

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(fill_calls) == 1
    assert len(review_calls) == 1


def test_actor_fill_not_repeated_after_done(monkeypatch):
    """done 标记已在检查点里（崩溃恢复/校验失败重入）时不再补写。"""
    errors = _review_pending_errors() + [{
        "code": "space_actor_fill_done",
        "severity": "info",
        "message": "3D 角色定向补写已落库",
        "_space_actor_fill_done": 1,
        "_qc_round": 0,
        "_call_failure_count": 0,
        "_character_hard_round": 0,
    }]
    task, segment = _actor_fill_task_and_segment(_actor_fill_parsed(), errors)
    fill_calls, review_calls, _checkpoints = _prepare_actor_fill_test(
        monkeypatch, task, segment,
        fill_llm=lambda: '{"characters":[]}',
        review_llm=lambda: '{"shots":[]}',
    )

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert fill_calls == []
    assert len(review_calls) == 1


def test_actor_fill_skipped_when_commercial_entry_missing(monkeypatch):
    """老商业包没有补写入口时整段跳过，流程与改动前一致。"""
    task, segment = _actor_fill_task_and_segment(
        _actor_fill_parsed(), _review_pending_errors(),
    )
    fill_calls, review_calls, _checkpoints = _prepare_actor_fill_test(
        monkeypatch, task, segment,
        fill_llm=lambda: '{"characters":[]}',
        review_llm=lambda: '{"shots":[]}',
    )
    monkeypatch.setattr(script_split_engine, "_actor_fill_available", lambda: False)

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert fill_calls == []
    assert len(review_calls) == 1


def test_character_prompt_hard_gate_runs_when_qc_disabled_and_never_completes(monkeypatch):
    monkeypatch.setattr(ScriptSplitConstants, "CHARACTER_CONTRACT_STRICT_MODE", True)
    parsed = {
        "characters": [{
            "id": "char_001",
            "character_db_id": 101,
            "name": "奶昔",
        }],
        "locations": [],
        "props": [],
        "spatial_world": {"space_units": []},
        "shot_groups": [{
            "group_id": "grp_001",
            "shots": [{
                "shot_id": "shot_005",
                "characters_present": ["char_001"],
                "opening_frame_description": "近景：【【奶昔】】握住操作杆。",
                "scene_detail": "车厢内蓝光增强。",
                "description": "【【奶昔】】直视前方。",
                "action": "【【奶昔】】握紧项链。",
            }],
        }],
    }
    contract = {
        "version": 1,
        "world_id": 823,
        "characters": [{
            "character_db_id": 101,
            "canonical_name": "奶昔_Milkshake",
        }],
    }
    segment = ScriptSplitSegment(
        task_id=801,
        segment_index=1,
        segment_id="seg_0001",
        source_content="短剧本",
    )
    task = ScriptSplitTask(
        id=801,
        request_config={
            "enable_qc": False,
            "_character_contract": contract,
        },
        accepted_registry_json={},
        continuity_state_json={},
        total_segment_count=1,
    )
    failures = []
    successes = []

    async def fake_parse(**kwargs):
        assert kwargs["character_contract"] == contract
        return parsed

    def fake_save_failure(_task_id, _segment_index, errors, **kwargs):
        failures.append(errors)
        segment.attempt_count += 1
        segment.validation_errors = errors
        segment.parsed_result_json = kwargs.get("parsed_result")

    monkeypatch.setattr(script_parser, "parse_script_to_shots", fake_parse)
    _prepare_segment_generation_test(monkeypatch, task, segment)
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_failure",
        fake_save_failure,
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_success",
        lambda *args, **kwargs: successes.append((args, kwargs)),
    )

    asyncio.run(script_split_engine.step_generate_segment(task))
    asyncio.run(script_split_engine.step_generate_segment(task))
    with pytest.raises(script_split_engine.TaskPaused) as exc_info:
        asyncio.run(script_split_engine.step_generate_segment(task))

    assert exc_info.value.code == "character_prompt_contract_invalid"
    assert len(failures) == 3
    assert failures[-1][0]["_character_hard_round"] == 3
    assert all(error["_hard_gate"] is True for error in failures[-1])
    assert successes == []
    assert not any(error.get("_forced_accept") for error in failures[-1])


def test_enabled_qc_combines_local_and_agent_issues(monkeypatch):
    parsed_results = [
        {"characters": [], "locations": [], "props": [],
         "spatial_world": {"space_units": []}, "shot_groups": [], "round": 1},
        {"characters": [], "locations": [], "props": [],
         "spatial_world": {"space_units": []}, "shot_groups": [], "round": 2},
    ]
    parse_calls = []
    local_results = iter([
        (False, [{"code": "entity_invalid", "severity": "error", "message": "实体错误"}]),
        (True, []),
    ])
    agent_results = iter([
        QcReport(passed=False, issues=[
            QcIssue(code="STRUCTURE_INVALID", severity="error", message="结构错误"),
        ]),
        QcReport(passed=True),
    ])
    agent_calls = []
    segment = ScriptSplitSegment(
        task_id=9, segment_index=1, segment_id="seg_0001",
        source_block_ids=["block_0001"], source_content="短剧本",
    )
    task = ScriptSplitTask(
        id=9, request_config={"enable_qc": True, "qc_max_rounds": 2},
        accepted_registry_json={}, continuity_state_json={},
        total_segment_count=1, completed_segment_count=0,
    )

    async def fake_parse(**kwargs):
        parse_calls.append(kwargs)
        return parsed_results[len(parse_calls) - 1]

    async def fake_agent(**kwargs):
        agent_calls.append(kwargs)
        return next(agent_results)

    monkeypatch.setattr(script_parser, "parse_script_to_shots", fake_parse)
    monkeypatch.setattr(
        script_split_engine, "_validate_segment",
        lambda _parsed, _registry: next(local_results),
    )
    monkeypatch.setattr(script_split_engine, "run_script_split_qc", fake_agent, raising=False)
    _prepare_segment_generation_test(monkeypatch, task, segment)
    def fake_save_failure(_task_id, _segment_index, errors, **kwargs):
        segment.attempt_count += 1
        segment.validation_errors = errors
        if kwargs.get("parsed_result") is not None:
            segment.parsed_result_json = kwargs["parsed_result"]

    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_failure",
        fake_save_failure,
    )

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(agent_calls) == 1
    assert {issue["code"] for issue in segment.get_validation_errors()} == {
        "entity_invalid", "STRUCTURE_INVALID",
    }

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(agent_calls) == 2
    issue_codes = {
        issue["code"] for issue in parse_calls[1]["qc_feedback"]["issues"]
    }
    assert issue_codes == {"entity_invalid", "STRUCTURE_INVALID"}
    assert parse_calls[1]["previous_parsed_result"] is parsed_results[0]


def test_qc_round_exhaustion_forces_latest_candidate_completion(monkeypatch):
    parsed = {
        "characters": [], "locations": [], "props": [],
        "spatial_world": {"space_units": []}, "shot_groups": [],
    }
    segment = ScriptSplitSegment(
        task_id=10, segment_index=1, segment_id="seg_0001",
        source_block_ids=["block_0001", "block_0002"], source_content="短剧本",
    )
    task = ScriptSplitTask(
        id=10, request_config={"enable_qc": True, "qc_max_rounds": 1},
        accepted_registry_json={}, continuity_state_json={}, plan_revision=0,
        total_segment_count=1, completed_segment_count=0,
    )

    async def fake_parse(**_kwargs):
        return parsed

    async def failing_agent(**_kwargs):
        return QcReport(passed=False, issues=[
            QcIssue(code="QC_REJECTED", severity="error", message="未通过"),
        ])

    monkeypatch.setattr(script_parser, "parse_script_to_shots", fake_parse)
    monkeypatch.setattr(script_split_engine, "_validate_segment", lambda *_args: (True, []))
    monkeypatch.setattr(script_split_engine, "run_script_split_qc", failing_agent)
    _prepare_segment_generation_test(monkeypatch, task, segment)
    saved = []
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_success",
        lambda *args, **kwargs: saved.append((args, kwargs)),
    )

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(saved) == 1
    assert saved[0][0][2] is parsed
    accepted_errors = saved[0][1]["validation_errors"]
    assert accepted_errors[0]["code"] == "QC_REJECTED"
    assert accepted_errors[0]["_qc_round"] == 1
    assert accepted_errors[0]["_forced_accept"] is True


def test_existing_exhausted_qc_checkpoint_is_completed_without_llm(monkeypatch):
    parsed = {
        "characters": [], "locations": [], "props": [],
        "spatial_world": {"space_units": []}, "shot_groups": [],
    }
    segment = ScriptSplitSegment(
        task_id=13,
        segment_index=1,
        segment_id="seg_0001",
        source_block_ids=["block_0001"],
        source_content="短剧本",
        attempt_count=2,
        parsed_result_json=parsed,
        validation_errors=[{
            "code": "QC_REJECTED",
            "severity": "error",
            "message": "上一轮仍未通过",
            "_qc_round": 2,
            "_call_failure_count": 0,
        }],
    )
    task = ScriptSplitTask(
        id=13,
        request_config={"enable_qc": True, "qc_max_rounds": 2},
        accepted_registry_json={},
        continuity_state_json={},
        total_segment_count=1,
        completed_segment_count=0,
    )

    async def forbidden_parse(**_kwargs):
        raise AssertionError("QC 已耗尽且存在完整候选时不应再次调用 LLM")

    monkeypatch.setattr(script_parser, "parse_script_to_shots", forbidden_parse)
    _prepare_segment_generation_test(monkeypatch, task, segment)
    saved = []
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_success",
        lambda *args, **kwargs: saved.append((args, kwargs)),
    )

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(saved) == 1
    assert saved[0][0][2] == parsed
    accepted_errors = saved[0][1]["validation_errors"]
    assert accepted_errors[0]["code"] == "QC_REJECTED"
    assert accepted_errors[0]["_forced_accept"] is True


def test_step_plan_retries_on_new_root_from_compile(monkeypatch):
    """L0：compile 因新顶层失败时进入规划重试，反馈含错误码。"""
    task = _planning_task(request_config={"sequence_mode": "quality"})
    plan_calls = []
    attempts = {"n": 0}

    class FakeStrategy:
        def build_planning_prompt(self, anchors, max_output_tokens, db_locations=None):
            return "prompt"

        def compile_plan(self, plan, anchors, db_locations=None):
            attempts["n"] += 1
            if attempts["n"] < 2:
                raise ValueError(
                    "new_root_location_forbidden: 拆分流程不允许创建顶层场景：酒店办公室"
                )
            return dict(plan, compiled_registry={"locations": [], "characters": [], "props": []})

    async def fake_plan_segments(**kwargs):
        plan_calls.append(kwargs)
        return _segment_plan(), "stop"

    async def fake_write_validation(*_a, **_k):
        return None

    monkeypatch.setattr(
        script_split_engine,
        "get_script_split_strategy",
        lambda _mode: FakeStrategy(),
    )
    monkeypatch.setattr(script_segment_planner, "plan_segments", fake_plan_segments)
    monkeypatch.setattr(
        script_segment_planner, "write_plan_validation_log", fake_write_validation,
    )
    monkeypatch.setattr(script_split_engine, "anchorize_script", lambda _s: PLAN_ANCHORS)
    monkeypatch.setattr(script_split_engine, "_is_cancelled", lambda _t: False)
    _mock_db_locations(monkeypatch, [])
    monkeypatch.setattr(
        script_split_engine, "validate_segment_plan", lambda _p, _a: (True, []),
    )
    monkeypatch.setattr(
        script_split_engine, "plan_to_segments", lambda _p, _a: [{"segment_index": 1}],
    )
    _disable_plan_persistence(monkeypatch)
    saved_configs = []

    def fake_save_field(_task_id, **fields):
        if "request_config" in fields:
            saved_configs.append(fields["request_config"])

    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "save_field",
        fake_save_field,
    )

    # tick 1：compile 因新顶层失败，检查点持久化后让出 tick
    asyncio.run(script_split_engine.step_plan(task))
    assert attempts["n"] == 1

    # tick 2：携带反馈重试并成功
    task = _planning_task(request_config=saved_configs[0])
    asyncio.run(script_split_engine.step_plan(task))

    assert attempts["n"] == 2
    assert plan_calls[1].get("feedback")
    assert "new_root_location_forbidden" in plan_calls[1]["feedback"]


def test_segment_extended_allows_space_unit_registry_new_root(monkeypatch):
    """L1：locations 合法 + space_unit 引用规划新顶层 → 政策放行，段正常落库。

    政策变更（见 location_structure_guard.validate_segment_new_roots 文档）：
    DB 无法复用的新顶层场景不再硬拒绝（历史硬门禁在空世界/新地点剧本上必然
    死锁），改由 publish 阶段 BootstrapService 自动落库。
    """
    parsed = {
        "characters": [],
        "locations": [{
            "id": "loc_001",
            "name": "城南酒店大堂",
            "location_db_id": 565,
            "parent_id": None,
        }],
        "props": [],
        "spatial_world": {
            "space_units": [{
                "space_unit_id": "space_unit:office",
                "name": "酒店办公室",
                "owner_id": "loc_004",
                "location_ids": ["loc_004"],
            }]
        },
        "shot_groups": [],
    }
    plan = {
        "compiled_registry": {
            "locations": [
                {"id": "loc_001", "name": "城南酒店大堂", "location_db_id": 565},
                {
                    "id": "loc_004",
                    "name": "酒店办公室",
                    "location_db_id": None,
                    "parent_id": None,
                },
            ]
        }
    }
    segment = ScriptSplitSegment(
        task_id=201,
        segment_index=1,
        segment_id="seg_0001",
        source_content="短剧本",
    )
    task = ScriptSplitTask(
        id=201,
        request_config={"enable_qc": False, "world_id": 6},
        segment_plan_json=plan,
        accepted_registry_json={},
        continuity_state_json={},
        total_segment_count=1,
    )
    saved_failures = []

    async def fake_parse(**_kwargs):
        return parsed

    monkeypatch.setattr(script_parser, "parse_script_to_shots", fake_parse)
    _prepare_segment_generation_test(monkeypatch, task, segment)
    _mock_db_locations(monkeypatch, [
        {"id": 565, "name": "城南酒店大堂", "parent_id": None, "children": []},
    ])
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_failure",
        lambda *args, **kwargs: saved_failures.append((args, kwargs)),
    )
    saved_successes = []
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_success",
        lambda *args, **kwargs: saved_successes.append((args, kwargs)),
    )

    # 新顶层政策放行后 L1 不再报 new_root_location_forbidden：
    # space_unit 引用的 loc_004 能从规划 registry 解析（collect_segment_location_graph
    # 拉入），无悬挂引用，段直接完成落库。
    asyncio.run(script_split_engine.step_generate_segment(task))

    assert saved_failures == []
    assert len(saved_successes) == 1
    assert saved_successes[0][0][2]["locations"][0]["location_db_id"] == 565


def test_disabled_qc_allows_new_root_location_candidate(monkeypatch):
    """QC 关闭时段级新顶层场景照常落库（政策放行，publish 层负责落库）。

    历史行为是 new_root_location_forbidden 硬门禁暂停；政策变更后
    validate_segment_new_roots 恒空，本测试锁定「不再误伤新地点剧本」。
    """
    parsed = {
        "characters": [],
        "locations": [{
            "location_id": "loc_001",
            "location_name": "模型擅自创建的顶层场景",
            "location_db_id": None,
            "parent_id": None,
        }],
        "props": [],
        "spatial_world": {"space_units": []},
        "shot_groups": [],
    }
    segment = ScriptSplitSegment(
        task_id=101,
        segment_index=1,
        segment_id="seg_0001",
        source_content="短剧本",
    )
    task = ScriptSplitTask(
        id=101,
        request_config={"enable_qc": False},
        accepted_registry_json={},
        continuity_state_json={},
        total_segment_count=1,
    )
    saved_failures = []
    saved_successes = []

    async def fake_parse(**_kwargs):
        return parsed

    monkeypatch.setattr(script_parser, "parse_script_to_shots", fake_parse)
    _prepare_segment_generation_test(monkeypatch, task, segment)
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_failure",
        lambda *args, **kwargs: saved_failures.append((args, kwargs)),
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_success",
        lambda *args, **kwargs: saved_successes.append((args, kwargs)),
    )

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert saved_failures == []
    assert len(saved_successes) == 1
    saved_parsed = saved_successes[0][0][2]
    # 新顶层候选原样落库（location_db_id 保持 None，publish 阶段落库）
    assert saved_parsed["locations"][0]["location_db_id"] is None


def test_exhausted_qc_checkpoint_cannot_force_accept_hard_location_error(monkeypatch):
    """硬门禁轮次耗尽仍暂停：强制接纳不能绕过真硬错误（父级成环）。

    新顶层政策放行后，历史 new_root_location_forbidden 检查点可正常恢复完成
    （见 engine 恢复分支对白名单）；「硬错误不可被强制接纳绕过」的覆盖改用
    仍然硬门禁的 location_parent_invalid（环）场景。
    """
    parsed = {
        "characters": [],
        "locations": [
            {
                "location_id": "loc_001",
                "location_name": "环形走廊A",
                "location_db_id": None,
                "parent_id": "loc_002",
            },
            {
                "location_id": "loc_002",
                "location_name": "环形走廊B",
                "location_db_id": None,
                "parent_id": "loc_001",
            },
        ],
        "props": [],
        "spatial_world": {"space_units": []},
        "shot_groups": [],
    }
    segment = ScriptSplitSegment(
        task_id=102,
        segment_index=1,
        segment_id="seg_0001",
        source_content="短剧本",
        attempt_count=2,
        parsed_result_json=parsed,
        validation_errors=[{
            "code": "location_parent_invalid",
            "severity": "error",
            "message": "场景父级形成环：loc_001 -> loc_002 -> loc_001",
            "location_id": "loc_001",
            "involved_location_ids": ["loc_001", "loc_002", "loc_001"],
            "_hard_gate": True,
            "_qc_round": 2,
            "_call_failure_count": 0,
        }],
    )
    task = ScriptSplitTask(
        id=102,
        request_config={"enable_qc": True, "qc_max_rounds": 2},
        accepted_registry_json={},
        continuity_state_json={},
        total_segment_count=1,
    )
    saved_successes = []

    async def forbidden_parse(**_kwargs):
        raise AssertionError("硬门禁轮次耗尽时不应继续调用 LLM")

    monkeypatch.setattr(script_parser, "parse_script_to_shots", forbidden_parse)
    _prepare_segment_generation_test(monkeypatch, task, segment)
    # 恢复分支复检全量图需要历史段候选（_revalidate_saved_full_location_graph）
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "get_all",
        lambda _task_id: [segment],
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_success",
        lambda *args, **kwargs: saved_successes.append((args, kwargs)),
    )

    with pytest.raises(script_split_engine.TaskPaused) as exc_info:
        asyncio.run(script_split_engine.step_generate_segment(task))

    assert exc_info.value.code == "location_parent_invalid"
    assert saved_successes == []


def test_reopened_full_graph_error_is_not_cleared_by_segment_only_validation(monkeypatch):
    parsed = {
        "characters": [],
        "locations": [{
            "id": "loc_child",
            "name": "孤儿子场景",
            "location_db_id": None,
            "parent_id": "loc_missing",
        }],
        "props": [],
        "spatial_world": {"space_units": []},
        "shot_groups": [],
    }
    segment = ScriptSplitSegment(
        task_id=103,
        segment_index=1,
        segment_id="seg_0001",
        source_content="短剧本",
        attempt_count=2,
        parsed_result_json=parsed,
        validation_errors=[{
            "code": "location_parent_invalid",
            "severity": "error",
            "message": "父级不存在",
            "_hard_gate": True,
            "_qc_round": 2,
            "_call_failure_count": 0,
        }],
    )
    task = ScriptSplitTask(
        id=103,
        request_config={"enable_qc": True, "qc_max_rounds": 2},
        accepted_registry_json={},
        continuity_state_json={},
        total_segment_count=1,
    )
    _prepare_segment_generation_test(monkeypatch, task, segment)
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "get_all",
        lambda _task_id: [segment],
    )

    with pytest.raises(script_split_engine.TaskPaused) as exc_info:
        asyncio.run(script_split_engine.step_generate_segment(task))

    assert exc_info.value.code == "location_parent_invalid"


def test_explicitly_reset_qc_round_does_not_fall_back_to_attempt_count(monkeypatch):
    parsed = {
        "characters": [], "locations": [], "props": [],
        "spatial_world": {"space_units": []}, "shot_groups": [],
    }
    parse_calls = []
    segment = ScriptSplitSegment(
        task_id=12,
        segment_index=1,
        segment_id="seg_0001",
        source_block_ids=["block_0001"],
        source_content="短剧本",
        attempt_count=2,
        parsed_result_json=parsed,
        validation_errors=[{
            "code": "QC_REJECTED",
            "severity": "error",
            "message": "上一周期未通过",
            "_qc_round": 0,
            "_call_failure_count": 0,
        }],
    )
    task = ScriptSplitTask(
        id=12,
        request_config={"enable_qc": True, "qc_max_rounds": 2},
        accepted_registry_json={},
        continuity_state_json={},
        total_segment_count=1,
        completed_segment_count=0,
    )

    async def fake_parse(**kwargs):
        parse_calls.append(kwargs)
        return parsed

    monkeypatch.setattr(script_parser, "parse_script_to_shots", fake_parse)
    monkeypatch.setattr(script_split_engine, "_validate_segment", lambda *_args: (True, []))
    async def passing_agent(**_kwargs):
        return QcReport(passed=True)

    monkeypatch.setattr(script_split_engine, "run_script_split_qc", passing_agent)
    _prepare_segment_generation_test(monkeypatch, task, segment)

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(parse_calls) == 1
    assert parse_calls[0]["previous_parsed_result"] == parsed
    assert parse_calls[0]["qc_feedback"]["issues"][0]["code"] == "QC_REJECTED"


def test_qc_agent_exception_is_returned_as_validation_error(monkeypatch):
    async def broken_agent(**_kwargs):
        raise RuntimeError("agent unavailable")

    monkeypatch.setattr(script_split_engine, "_validate_segment", lambda *_args: (True, []))
    monkeypatch.setattr(script_split_engine, "run_script_split_qc", broken_agent)
    segment = ScriptSplitSegment(source_content="短剧本")
    task = ScriptSplitTask(id=11, request_config={}, auth_token="token")

    errors = asyncio.run(script_split_engine._run_enabled_segment_qc(
        parsed={"shot_groups": []},
        registry=script_split_engine.AcceptedRegistry(),
        segment=segment,
        config={},
        task=task,
    ))

    assert errors == [{
        "code": "qc_agent_failed",
        "severity": "error",
        "message": "agent unavailable",
    }]


def test_enabled_qc_passes_registry_characters_to_agent(monkeypatch):
    # DIAGNOSTIC_LOGGING_ENABLED=False 是已提交默认值（log_context 恒 None）。
    # 本测试验证 create_qc_log_context 的字段透传，测试内临时打开开关。
    monkeypatch.setattr(ScriptSplitQcConstants, "DIAGNOSTIC_LOGGING_ENABLED", True)
    captured = {}

    async def passing_agent(**kwargs):
        captured.update(kwargs)
        return QcReport(passed=True)

    registry = script_split_engine.AcceptedRegistry()
    registry.commit_entity(
        "character",
        "char_001",
        {"id": "char_001", "name": "林诚"},
    )
    monkeypatch.setattr(script_split_engine, "_validate_segment", lambda *_args: (True, []))
    monkeypatch.setattr(script_split_engine, "run_script_split_qc", passing_agent)

    errors = asyncio.run(script_split_engine._run_enabled_segment_qc(
        parsed={"shot_groups": []},
        registry=registry,
        segment=ScriptSplitSegment(source_content="短剧本"),
        config={},
        task=ScriptSplitTask(id=13, request_config={}),
    ))

    assert errors == []
    assert captured["known_characters"] == [{"id": "char_001", "name": "林诚"}]
    assert captured["log_context"].task_id == 13
    assert captured["log_context"].segment_id == ""
    assert captured["log_context"].segment_index is None
    assert captured["log_context"].qc_round == 1


def test_qc_feedback_preserves_issue_location_and_severity():
    segment = ScriptSplitSegment(segment_index=1, segment_id="seg_0001")

    feedback = script_split_engine._build_qc_feedback([{
        "code": "CHAR_NOT_IN_FRAME",
        "severity": "warning",
        "shot_ref": "grp_001/shot_2",
        "field": "opening_frame_description",
        "message": "角色未点名",
    }], segment)

    assert feedback["issues"] == [{
        "code": "CHAR_NOT_IN_FRAME",
        "severity": "warning",
        "shot_ref": "grp_001/shot_2",
        "field": "opening_frame_description",
        "message": "角色未点名",
    }]


def test_segment_exhaustion_pauses_without_replanning():
    task = _planning_task(plan_revision=0)
    segment = ScriptSplitSegment(
        task_id=task.id,
        segment_index=1,
        source_block_ids=["block_0001", "block_0002"],
    )

    with pytest.raises(script_split_engine.TaskPaused) as exc_info:
        script_split_engine._handle_segment_exhausted(
            task, segment, script_split_engine.AcceptedRegistry()
        )

    assert exc_info.value.code == "segment_max_retries"


def test_step_merge_rejects_incomplete_checkpoint_state(monkeypatch):
    task = ScriptSplitTask(id=12, total_segment_count=2)
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "get_completed",
        lambda _task_id: [],
    )

    with pytest.raises(script_split_engine.EngineError) as exc_info:
        asyncio.run(script_split_engine.step_merge(task))

    assert exc_info.value.code == "invalid_segment_checkpoint_state"


def test_step_merge_preserves_existing_database_location_references(monkeypatch):
    """合并阶段必须用当前世界的场景树核实 DB id，不能把真实场景当成伪造 ID 删除。"""
    monkeypatch.setattr(ScriptSplitConstants, "CHARACTER_CONTRACT_STRICT_MODE", True)
    task = ScriptSplitTask(
        id=13,
        total_segment_count=1,
        request_config={
            "sequence_mode": "speed",
            "world_id": 6,
            "max_group_duration": 15,
        },
    )
    segment = ScriptSplitSegment(
        task_id=13,
        segment_index=1,
        segment_id="seg_0001",
        parsed_result_json={
            "locations": [
                {
                    "id": "loc_001",
                    "name": "城南酒店大堂",
                    "location_db_id": 565,
                }
            ],
            "shot_groups": [
                {
                    "group_id": "grp_001",
                    "shots": [
                        {
                            "shot_id": "s001",
                            "duration": 5,
                            "location_id": "loc_001",
                        }
                    ],
                }
            ],
        },
    )
    saved = {}
    location_queries = []

    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "get_completed",
        lambda _task_id: [segment],
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "save_field",
        lambda _task_id, **kwargs: saved.update(kwargs),
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "update_status",
        lambda *args, **kwargs: None,
    )

    from model.location import LocationModel

    def fake_get_tree_by_world(world_id, limit=None):
        location_queries.append((world_id, limit))
        return [{"id": 565, "name": "城南酒店大堂", "children": []}]

    monkeypatch.setattr(LocationModel, "get_tree_by_world", fake_get_tree_by_world)

    from model.props import PropsModel

    monkeypatch.setattr(
        PropsModel,
        "list_by_world",
        lambda *_args, **_kwargs: {"data": []},
    )
    monkeypatch.setattr(
        script_parser, "sanitize_parsed_prop_references", lambda parsed, *args: parsed
    )
    monkeypatch.setattr(
        script_parser, "repair_spatial_layout_continuity", lambda parsed: parsed
    )
    monkeypatch.setattr(
        script_parser, "reorganize_shot_groups", lambda parsed, _duration: parsed
    )
    monkeypatch.setattr(script_split_engine, "renumber_global", lambda parsed: parsed)

    asyncio.run(script_split_engine.step_merge(task))

    final_result = saved["final_result_json"]
    assert location_queries == [(6, None)]
    assert final_result["locations"][0]["location_db_id"] == 565
    assert final_result["shot_groups"][0]["shots"][0]["location_id"] == "loc_001"


def _mock_merge_common(monkeypatch, task, segment, saved):
    """step_merge 公共 mock：段检查点、任务落库、无变化的后处理。"""
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "get_completed",
        lambda _task_id: [segment],
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "save_field",
        lambda _task_id, **kwargs: saved.update(kwargs),
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "update_status",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        script_parser, "repair_spatial_layout_continuity", lambda parsed: parsed
    )
    monkeypatch.setattr(
        script_parser, "reorganize_shot_groups", lambda parsed, _duration: parsed
    )
    monkeypatch.setattr(script_split_engine, "renumber_global", lambda parsed: parsed)


def test_step_merge_preserves_and_binds_props_with_db_view(monkeypatch):
    """合并阶段必须带 DB 道具视图与剧本原文清洗，否则道具被全部误判成幻觉丢弃。"""
    task = ScriptSplitTask(
        id=18,
        total_segment_count=1,
        script_content="裁判吹响哨子，球员把签名球衣递给球迷。",
        request_config={
            "sequence_mode": "speed",
            "world_id": 6,
            "max_group_duration": 15,
        },
    )
    segment = ScriptSplitSegment(
        task_id=18,
        segment_index=1,
        segment_id="seg_0001",
        parsed_result_json={
            "locations": [
                {"id": "loc_001", "name": "城南酒店大堂", "location_db_id": 565}
            ],
            "props": [
                {"id": "prop_001", "name": "裁判哨子", "props_db_id": None},
                {"id": "prop_002", "name": "签名球衣", "props_db_id": None},
                {"id": "prop_003", "name": "幻觉激光剑", "props_db_id": None},
            ],
            "shot_groups": [
                {
                    "group_id": "grp_001",
                    "shots": [
                        {
                            "shot_id": "s001",
                            "duration": 5,
                            "location_id": "loc_001",
                            "props_present": ["prop_001", "prop_002", "prop_003"],
                        }
                    ],
                }
            ],
        },
    )
    saved = {}
    _mock_merge_common(monkeypatch, task, segment, saved)

    from model.location import LocationModel
    from model.props import PropsModel

    monkeypatch.setattr(
        LocationModel,
        "get_tree_by_world",
        lambda _world_id, _limit=None: [
            {"id": 565, "name": "城南酒店大堂", "children": []}
        ],
    )
    monkeypatch.setattr(
        PropsModel,
        "list_by_world",
        lambda *_args, **_kwargs: {"data": [{"id": 900, "name": "裁判哨子"}]},
    )

    asyncio.run(script_split_engine.step_merge(task))

    final_result = saved["final_result_json"]
    # DB 命中：绑定真实 props_db_id；剧本文本命中：保留为 null；两者都无：丢弃
    assert [p["name"] for p in final_result["props"]] == ["裁判哨子", "签名球衣"]
    assert final_result["props"][0]["props_db_id"] == 900
    assert final_result["props"][1]["props_db_id"] is None
    shot = final_result["shot_groups"][0]["shots"][0]
    assert shot["props_present"] == ["prop_001", "prop_002"]


def test_step_merge_enriches_shot_location_fields_for_workflow_source(monkeypatch):
    """视频工作流来源不经过发布 bootstrap，合并阶段必须回填 shot 级场景字段。

    前端 syncShotFramesToShots 依赖 shot.db_location_id/location_name/db_location_pic
    匹配世界场景；子场景未入库时沿 parent_id 向上递归（对齐旧 _match_location_to_db）。
    """
    task = ScriptSplitTask(
        id=19,
        total_segment_count=1,
        script_content="INT. ROOM - DAY",
        request_config={
            "sequence_mode": "speed",
            "world_id": 6,
            "max_group_duration": 15,
        },
    )
    segment = ScriptSplitSegment(
        task_id=19,
        segment_index=1,
        segment_id="seg_0001",
        parsed_result_json={
            "locations": [
                {"id": "loc_001", "name": "城南酒店大堂", "location_db_id": 565},
                {
                    "id": "loc_002",
                    "name": "大堂角落",
                    "location_db_id": None,
                    "parent_id": "loc_001",
                    "level": 1,
                },
            ],
            "shot_groups": [
                {
                    "group_id": "grp_001",
                    "shots": [
                        {"shot_id": "s001", "duration": 5, "location_id": "loc_001"},
                        {"shot_id": "s002", "duration": 5, "location_id": "loc_002"},
                    ],
                }
            ],
        },
    )
    saved = {}
    _mock_merge_common(monkeypatch, task, segment, saved)

    from model.location import LocationModel
    from model.props import PropsModel

    monkeypatch.setattr(
        LocationModel,
        "get_tree_by_world",
        lambda _world_id, _limit=None: [
            {
                "id": 565,
                "name": "城南酒店大堂",
                "reference_image": "https://cdn.example.com/loc565.jpg",
                "children": [],
            }
        ],
    )
    monkeypatch.setattr(
        PropsModel,
        "list_by_world",
        lambda *_args, **_kwargs: {"data": []},
    )

    asyncio.run(script_split_engine.step_merge(task))

    shots = saved["final_result_json"]["shot_groups"][0]["shots"]
    # 直接命中 DB 场景
    assert shots[0]["db_location_id"] == 565
    assert shots[0]["location_name"] == "城南酒店大堂"
    assert shots[0]["db_location_pic"] == "https://cdn.example.com/loc565.jpg"
    # 子场景未入库：沿 parent_id 递归命中父级 DB 场景
    assert shots[1]["db_location_id"] == 565
    assert shots[1]["location_name"] == "城南酒店大堂"
    assert shots[1]["db_location_pic"] == "https://cdn.example.com/loc565.jpg"


def test_step_merge_converts_quality_strategy_error_to_engine_error(monkeypatch):
    task = ScriptSplitTask(
        id=14,
        total_segment_count=1,
        request_config={"sequence_mode": "quality"},
        segment_plan_json={"schema_version": 2},
    )
    segment = ScriptSplitSegment(
        task_id=14,
        segment_index=1,
        segment_id="seg_0001",
        parsed_result_json={"shot_groups": []},
    )

    class BrokenQualityStrategy:
        parallel_enabled = True

        def repair_merged_result(self, _merged, _plan):
            raise ValueError("entity id conflict: loc_001")

    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "get_completed",
        lambda _task_id: [segment],
    )
    monkeypatch.setattr(
        script_split_engine,
        "get_script_split_strategy",
        lambda _mode: BrokenQualityStrategy(),
    )
    monkeypatch.setattr(
        script_parser,
        "sanitize_parsed_prop_references",
        lambda parsed, *args: parsed,
    )
    monkeypatch.setattr(
        script_parser,
        "sanitize_parsed_location_references",
        lambda parsed: parsed,
    )

    with pytest.raises(script_split_engine.EngineError) as exc_info:
        asyncio.run(script_split_engine.step_merge(task))

    assert exc_info.value.code == "quality_merge_invalid"
    assert "loc_001" in exc_info.value.message


def test_step_merge_reopens_completed_segment_when_location_graph_is_illegal(monkeypatch):
    task = ScriptSplitTask(
        id=15,
        total_segment_count=1,
        request_config={"sequence_mode": "speed"},
    )
    segment = ScriptSplitSegment(
        task_id=15,
        segment_index=1,
        segment_id="seg_0001",
        status="completed",
        parsed_result_json={
            # 新顶层政策放行后，合并阶段仍然硬门禁的非法图是父级成环
            "locations": [
                {
                    "id": "loc_001",
                    "name": "环形走廊A",
                    "location_db_id": None,
                    "parent_id": "loc_002",
                },
                {
                    "id": "loc_002",
                    "name": "环形走廊B",
                    "location_db_id": None,
                    "parent_id": "loc_001",
                },
            ],
            "shot_groups": [],
        },
    )
    reopened = []
    saved = []

    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "get_completed",
        lambda _task_id: [segment],
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "reopen_completed_for_hard_errors",
        lambda task_id, errors_by_segment: reopened.append((task_id, errors_by_segment)) or 0,
        raising=False,
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "save_field",
        lambda _task_id, **kwargs: saved.append(kwargs),
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "update_status",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(script_parser, "sanitize_parsed_prop_references", lambda parsed, *args: parsed)
    monkeypatch.setattr(
        script_parser,
        "sanitize_parsed_location_references",
        lambda parsed, _db_locations=None: parsed,
    )
    monkeypatch.setattr(script_parser, "repair_spatial_layout_continuity", lambda parsed: parsed)
    monkeypatch.setattr(script_parser, "reorganize_shot_groups", lambda parsed, _duration: parsed)
    monkeypatch.setattr(script_split_engine, "renumber_global", lambda parsed: parsed)

    with pytest.raises(script_split_engine.TaskPaused) as exc_info:
        asyncio.run(script_split_engine.step_merge(task))

    assert exc_info.value.code == "location_parent_invalid"
    assert reopened[0][0] == 15
    assert reopened[0][1][1][0]["location_id"] == "loc_001"
    assert not any("final_result_json" in fields for fields in saved)


def _short_character_prompt_result():
    return {
        "characters": [{
            "id": "char_001",
            "character_db_id": 101,
            "name": "奶昔_Milkshake",
        }],
        "shot_groups": [{
            "group_id": "grp_001",
            "shots": [{
                "shot_id": "shot_005",
                "duration": 5,
                "characters_present": ["char_001"],
                "opening_frame_description": "近景：【【奶昔】】握住操作杆。",
                "description": "【【奶昔】】直视前方。",
                "scene_detail": "车厢内蓝光增强。",
                "action": "【【奶昔】】握紧项链。",
            }],
        }],
    }


def _character_contract_config(**extra):
    config = {
        "sequence_mode": "speed",
        "_character_contract": {
            "version": 1,
            "world_id": 823,
            "characters": [{
                "character_db_id": 101,
                "canonical_name": "奶昔_Milkshake",
            }],
        },
    }
    config.update(extra)
    return config


def test_step_merge_reopens_segment_when_character_prompt_uses_short_name(monkeypatch):
    monkeypatch.setattr(ScriptSplitConstants, "CHARACTER_CONTRACT_STRICT_MODE", True)
    task = ScriptSplitTask(
        id=16,
        total_segment_count=1,
        request_config=_character_contract_config(),
    )
    segment = ScriptSplitSegment(
        task_id=16,
        segment_index=1,
        segment_id="seg_0001",
        status="completed",
        parsed_result_json=_short_character_prompt_result(),
    )
    reopened = []
    saved = []

    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "get_completed",
        lambda _task_id: [segment],
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "reopen_completed_for_hard_errors",
        lambda task_id, errors: reopened.append((task_id, errors)) or 1,
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "save_field",
        lambda _task_id, **fields: saved.append(fields),
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "update_status",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(script_parser, "sanitize_parsed_prop_references", lambda parsed, *args: parsed)
    monkeypatch.setattr(
        script_parser,
        "sanitize_parsed_location_references",
        lambda parsed, _db_locations=None: parsed,
    )
    monkeypatch.setattr(script_parser, "repair_spatial_layout_continuity", lambda parsed: parsed)
    monkeypatch.setattr(script_parser, "reorganize_shot_groups", lambda parsed, _duration: parsed)
    monkeypatch.setattr(script_split_engine, "renumber_global", lambda parsed: parsed)

    with pytest.raises(script_split_engine.TaskPaused) as exc_info:
        asyncio.run(script_split_engine.step_merge(task))

    assert exc_info.value.code == ScriptSplitConstants.ERROR_CHARACTER_PROMPT_CONTRACT_INVALID
    assert reopened[0][0] == 16
    assert reopened[0][1][1][0]["_hard_gate_type"] == "character_prompt"
    assert not any("final_result_json" in fields for fields in saved)


def test_step_publish_clears_final_result_before_short_name_can_reach_storyboard(monkeypatch):
    monkeypatch.setattr(ScriptSplitConstants, "CHARACTER_CONTRACT_STRICT_MODE", True)
    final_result = _short_character_prompt_result()
    task = ScriptSplitTask(
        id=17,
        user_id=7,
        total_segment_count=1,
        request_config=_character_contract_config(
            source="storyboard",
            storyboard_id=99,
        ),
        final_result_json=final_result,
    )
    segment = ScriptSplitSegment(
        task_id=17,
        segment_index=1,
        segment_id="seg_0001",
        status="completed",
        parsed_result_json=final_result,
    )
    reopened = []
    cleared = []

    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "get_completed",
        lambda _task_id: [segment],
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "reopen_completed_for_hard_errors",
        lambda task_id, errors: reopened.append((task_id, errors)) or 1,
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "clear_final_result",
        lambda task_id: cleared.append(task_id),
    )

    with pytest.raises(script_split_engine.TaskPaused) as exc_info:
        asyncio.run(script_split_engine.step_publish(task))

    assert exc_info.value.code == ScriptSplitConstants.ERROR_CHARACTER_PROMPT_CONTRACT_INVALID
    assert reopened and reopened[0][0] == 17
    assert cleared == [17]


def test_step_publish_does_not_wait_for_character_variants(monkeypatch):
    """变体未全部终态也必须落库：不再提前 return，pending 记入分镜并继续配音对账。

    见 docs/storyboard/script_split_character_variant.md §4/§5（发布不等待终态）。
    """
    from services.script_split_character_variant_service import PLAN_METADATA_KEY

    final_result = {
        "characters": [
            {"id": "char_001", "name": "小林_Xiaolin", "character_db_id": 17},
        ],
        "locations": [{"id": "loc_001", "name": "宴会厅", "location_db_id": 23}],
        "shot_groups": [{
            "group_id": "grp_001",
            "shots": [{
                "shot_id": "s001", "shot_number": 1, "duration": 5,
                "location_id": "loc_001", "description": "镜头",
                "characters_present": ["char_001"],
                "_effective_appearance_changes": [
                    {"character_id": "char_001", "label": "晚礼服", "description": ""},
                ],
            }],
        }],
        "metadata": {},
    }
    task = ScriptSplitTask(
        id=21,
        user_id=7,
        total_segment_count=1,
        request_config={
            "source": "storyboard",
            "storyboard_id": 99,
            "world_id": 3,
            "enable_character_variant": True,
        },
        final_result_json=final_result,
    )

    async def _contract_noop(*_args, **_kwargs):
        return {}

    async def _locations_noop(*_args, **_kwargs):
        return []

    monkeypatch.setattr(
        script_split_engine, "_ensure_task_character_contract", _contract_noop)
    monkeypatch.setattr(
        script_split_engine, "_load_current_db_locations", _locations_noop)
    monkeypatch.setattr(
        script_split_engine, "validate_segment_character_contract",
        lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        script_split_engine, "validate_full_location_structure",
        lambda *_args, **_kwargs: [])

    status_updates = []
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel, "update_status",
        lambda _task_id, status, **kwargs: status_updates.append((status, kwargs)))
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel, "save_field",
        lambda _task_id, **fields: None)
    monkeypatch.setattr(
        "model.storyboard.StoryboardModel.count_scenes_by_split_task",
        staticmethod(lambda _task_id: 0))
    monkeypatch.setattr(
        "model.storyboard.StoryboardSceneModel.list_by_storyboard",
        staticmethod(lambda _storyboard_id: []))
    monkeypatch.setattr(
        "model.storyboard.StoryboardModel.get_by_id",
        staticmethod(lambda _storyboard_id: None))
    created = {}
    monkeypatch.setattr(
        "model.storyboard.StoryboardModel.create_scenes",
        staticmethod(lambda storyboard_id, user_id, payload, split_task_id:
                     created.update(payload=payload) or len(payload)))

    # 变体推进挡板：每轮都未终态（submitted），发布不得 return
    ensure_calls = []

    def _fake_ensure(_task, result):
        ensure_calls.append(True)
        result.setdefault("metadata", {})[PLAN_METADATA_KEY] = [{
            "character_db_id": 17, "character_name": "小林_Xiaolin",
            "label": "晚礼服", "description": "", "status": "submitted",
            "task_key": "k1", "url": "", "error": "",
            "submitted_at": "2026-10-26T00:00:00",
        }]
        return {"total": 1, "all_settled": False, "pending": 0, "submitted": 1,
                "ready": 0, "failed": 0, "skipped": 0}

    monkeypatch.setattr(
        "services.script_split_character_variant_service.ensure_character_variants",
        _fake_ensure)

    monkeypatch.setattr(
        "services.storyboard_character_bootstrap_service"
        ".StoryboardCharacterBootstrapService.bootstrap",
        lambda self, *_args, **_kwargs: {
            "created_character_count": 0, "reused_character_count": 0,
            "renamed": {}, "warnings": [],
        })
    monkeypatch.setattr(
        "services.storyboard_location_bootstrap_service"
        ".StoryboardLocationBootstrapService.bootstrap",
        lambda self, *_args, **_kwargs: None)
    reconciled = []

    async def _fake_reconcile(_task, _result):
        reconciled.append(True)

    monkeypatch.setattr(
        script_split_engine, "_reconcile_voiceover_and_finalize", _fake_reconcile)

    asyncio.run(script_split_engine.step_publish(task))

    # 两轮推进（提交 + 落库前）、落库发生、pending 记入分镜、继续到配音对账
    assert len(ensure_calls) == 2
    assert reconciled == [True]
    assert created["payload"], "变体未终态也必须落库"
    prompt = created["payload"][0]["prompt"]
    assert prompt["pending_reference_selections"] == {
        "schema_version": 1, "characters": {"17": {"label": "晚礼服"}}}
    assert "reference_selections" not in prompt
    # 不再进入 phase=character_variant 的 publishing 等待
    assert status_updates == []


def test_planned_location_hard_errors_writes_back_realigned_locations():
    """P2：L0 复检把按 DB 对齐后的 locations 回写 compiled_registry，并报告 changed。"""
    plan = {
        "compiled_registry": {
            "locations": [
                {"id": "loc_001", "name": "酒店B", "location_db_id": 11, "parent_id": None},
                {"id": "loc_002", "name": "套房阳台", "location_db_id": 20, "parent_id": "loc_001"},
            ]
        }
    }
    db_locations = [
        {"id": 10, "name": "酒店A", "parent_id": None, "children": []},
        {"id": 11, "name": "酒店B", "parent_id": None, "children": []},
        {"id": 20, "name": "套房阳台", "parent_id": 10, "children": []},
    ]

    errors, changed = script_split_engine._planned_location_hard_errors(plan, db_locations)

    assert errors == []
    assert changed is True
    balcony = plan["compiled_registry"]["locations"][1]
    # DB 真父“酒店A”不在 registry 中 → parent_id 置 None
    assert balcony["parent_id"] is None

    # 再次复检：已按 DB 对齐，无变化（幂等，调用方不会重复持久化）
    errors2, changed2 = script_split_engine._planned_location_hard_errors(plan, db_locations)
    assert errors2 == []
    assert changed2 is False


def test_persist_realigned_plan_locations_updates_accepted_registry_by_id(monkeypatch):
    """P2：持久化修复后的 plan，并按 id 同步 accepted registry（保留段级新实体）。"""
    plan = {
        "compiled_registry": {
            "locations": [
                {"id": "loc_001", "name": "酒店B", "location_db_id": 11, "parent_id": None},
                {"id": "loc_002", "name": "套房阳台", "location_db_id": 20, "parent_id": None},
            ]
        }
    }
    accepted = {
        "locations": [
            {"id": "loc_002", "name": "套房阳台", "location_db_id": 20, "parent_id": "loc_001"},
            {"id": "loc_900", "name": "段级新场景", "location_db_id": None, "parent_id": None},
        ],
        "characters": [{"id": "char_001", "name": "张三"}],
    }
    task = _planning_task(segment_plan_json=plan, accepted_registry_json=accepted)
    saved = []
    monkeypatch.setattr(
        script_split_engine.ScriptSplitTaskModel,
        "save_field",
        lambda *args, **kwargs: saved.append(kwargs),
    )

    script_split_engine._persist_realigned_plan_locations(task, plan)

    assert any(kwargs.get("segment_plan_json") is plan for kwargs in saved)
    accepted_calls = [
        kwargs["accepted_registry_json"] for kwargs in saved
        if "accepted_registry_json" in kwargs
    ]
    assert len(accepted_calls) == 1
    locations_by_id = {item["id"]: item for item in accepted_calls[0]["locations"]}
    assert locations_by_id["loc_002"]["parent_id"] is None
    assert "loc_900" in locations_by_id  # 段级新实体不被覆盖
    assert accepted_calls[0]["characters"] == [{"id": "char_001", "name": "张三"}]


class TestEnsureMetadataDict:
    """metadata 非 dict（模型输出 null/[]）防御：按缺省重置，不把成功规划拖成 failed。"""

    @pytest.mark.parametrize("bad_value", [None, [], "x", 3])
    def test_non_dict_values_reset_to_empty_dict(self, bad_value):
        holder = {"metadata": bad_value}
        result = script_split_engine._ensure_metadata_dict(holder)
        assert result == {}
        assert holder["metadata"] == {}

    def test_existing_dict_kept_in_place(self):
        meta = {"script_title": "剧名"}
        holder = {"metadata": meta}
        assert script_split_engine._ensure_metadata_dict(holder) is meta

    def test_missing_key_initialized(self):
        holder = {}
        result = script_split_engine._ensure_metadata_dict(holder)
        assert result == {}
        assert holder["metadata"] == {}


class TestDirectorStageSwitch:
    """「生成 3D 导演台」开关（enable_director_stage，效果模式 three_scene_code）。"""

    def test_director_stage_enabled_parsing(self):
        assert script_split_engine._director_stage_enabled({}) is False
        assert script_split_engine._director_stage_enabled({"enable_director_stage": True}) is True
        assert script_split_engine._director_stage_enabled({"enable_director_stage": False}) is False
        assert script_split_engine._director_stage_enabled({"enable_director_stage": "true"}) is True
        assert script_split_engine._director_stage_enabled({"enable_director_stage": "0"}) is False

    def test_director_stage_is_frozen_at_split_time(self, monkeypatch):
        """拆分开始时固化开关：合并/发布阶段只读 plan，cfg 中途变更不再影响剥离。"""
        saved = {}
        monkeypatch.setattr(
            script_split_engine.ScriptSplitTaskModel,
            "save_field",
            lambda task_id, **fields: saved.update(fields),
        )
        monkeypatch.setattr(
            script_split_engine.ScriptSplitSegmentModel,
            "get_completed",
            lambda task_id: [],
        )
        task = _planning_task(request_config={"enable_director_stage": True})
        task.segment_plan_json = {"schema_version": 1}
        seg = SimpleNamespace(
            segment_id="seg_0001", segment_index=0,
            get_block_ids=lambda: ["block_0001"],
        )
        registry = SimpleNamespace(to_context=lambda: {}, id_reservations=lambda: {})
        script_split_engine._build_segment_context(task, seg, registry)

        assert saved["segment_plan_json"]["director_stage_enabled"] is True
        # cfg 中途被关：固化值仍是「开」，不会把模型写出的代码整段 pop 掉
        assert script_split_engine._director_stage_frozen(
            task, {"enable_director_stage": False},
        ) is True
        # 老任务没有固化值：回退实时判定
        legacy = _planning_task(request_config={"enable_director_stage": False})
        assert script_split_engine._director_stage_frozen(
            legacy, {"enable_director_stage": False},
        ) is False

    def test_strip_three_scene_code_removes_code_and_seq_start(self):
        parsed = {
            "shot_groups": [{
                "shots": [
                    {"shot_id": "s1", "three_scene_code": "setCamera(0,1,2,0,1,0,50);", "three_scene_seq_start": True},
                    {"shot_id": "s2", "three_scene_code": ""},
                    {"shot_id": "s3"},
                ],
            }],
        }
        stripped = script_split_engine._strip_three_scene_code(parsed)
        assert stripped == 2
        shots = parsed["shot_groups"][0]["shots"]
        assert "three_scene_code" not in shots[0]
        assert "three_scene_seq_start" not in shots[0]
        assert "three_scene_code" not in shots[1]
        assert shots[2] == {"shot_id": "s3"}

    def _context(self, monkeypatch, request_config):
        monkeypatch.setattr(
            script_split_engine.ScriptSplitSegmentModel,
            "get_completed",
            lambda task_id: [],
        )
        task = _planning_task(request_config=request_config)
        seg = SimpleNamespace(
            segment_id="seg_0001",
            segment_index=0,
            get_block_ids=lambda: ["block_0001"],
        )
        registry = SimpleNamespace(to_context=lambda: {}, id_reservations=lambda: {})
        return script_split_engine._build_segment_context(task, seg, registry)

    def test_segment_context_flags_three_code_disabled(self, monkeypatch):
        ctx = self._context(monkeypatch, {"enable_director_stage": False})
        assert ctx.get("enable_three_scene_code") is False
        assert "previous_three_scene_code" not in ctx

    def test_segment_context_omits_flag_when_enabled(self, monkeypatch):
        """开启时不下发 enable_three_scene_code（下游默认按生成处理）。"""
        ctx = self._context(monkeypatch, {"enable_director_stage": True})
        assert "enable_three_scene_code" not in ctx
        assert "locked_prop_builds" not in ctx
        assert "locked_prop_entries" not in ctx

    def test_segment_context_carries_workflow_ratio_text(self, monkeypatch):
        """画幅原文随宽高比一起下发：拆分提示词的竖屏同框约束要写
        「本故事板画幅 9:16」（宽高比只是数字，拼不回原文）。"""
        ctx = self._context(
            monkeypatch, {"enable_director_stage": True, "workflow_ratio": "9:16"},
        )
        assert ctx["three_code_aspect"] == 9 / 16
        assert ctx["workflow_ratio"] == "9:16"
        blank = self._context(monkeypatch, {"enable_director_stage": True})
        assert "three_code_aspect" not in blank and "workflow_ratio" not in blank

    def test_segment_context_locks_previous_prop_ids(self, monkeypatch):
        code = (
            "startScene('走廊');\n"
            "makeProp('被踩瘪的南瓜灯', 1.05, 17.65, "
            "{id: 'prop_001', y: 0.45, build: function (group) { group.add(1); }});\n"
            "makeProp('糖果', 1.2, 17.5, "
            "{id: 'prop_002', y: 0.5, build: function (group) { group.add(2); }});\n"
        )

        class _Prev:
            def get_parsed_result(self):
                return {"shot_groups": [{"shots": [{"three_scene_code": code}]}]}

        monkeypatch.setattr(
            script_split_engine.ScriptSplitSegmentModel,
            "get_completed",
            lambda task_id: [_Prev()],
        )
        task = _planning_task(request_config={"enable_director_stage": True})
        seg = SimpleNamespace(
            segment_id="seg_0002",
            segment_index=1,
            get_block_ids=lambda: ["block_0001"],
        )
        registry = SimpleNamespace(to_context=lambda: {}, id_reservations=lambda: {})
        ctx = script_split_engine._build_segment_context(task, seg, registry)
        assert ctx["locked_prop_entries"] == [
            ("prop_001", "被踩瘪的南瓜灯"),
            ("prop_002", "糖果"),
        ]
        assert "function" in ctx["locked_prop_builds"][0][2]
        assert ctx["previous_three_scene_code"] == code.strip()

    def test_segment_context_skips_prop_lock_when_director_off(self, monkeypatch):
        class _Prev:
            def get_parsed_result(self):
                return {"shot_groups": [{"shots": [{
                    "three_scene_code": "makeProp('魔杖', 1, 1, {id: 'prop_003', y: 0.5});",
                }]}]}

        monkeypatch.setattr(
            script_split_engine.ScriptSplitSegmentModel,
            "get_completed",
            lambda task_id: [_Prev()],
        )
        task = _planning_task(request_config={"enable_director_stage": False})
        seg = SimpleNamespace(
            segment_id="seg_0002",
            segment_index=1,
            get_block_ids=lambda: ["block_0001"],
        )
        registry = SimpleNamespace(to_context=lambda: {}, id_reservations=lambda: {})
        ctx = script_split_engine._build_segment_context(task, seg, registry)
        assert ctx.get("enable_three_scene_code") is False
        assert "locked_prop_builds" not in ctx
        assert "locked_prop_entries" not in ctx
        assert "previous_three_scene_code" not in ctx

    def test_lock_prop_builds_assigns_distinct_ids(self):
        parsed = {"shot_groups": [{"shots": [{
            "three_scene_code": (
                "startScene('走廊');\n"
                "makeProp('糖果', 1, 2, {y: 0.4, build: function (group) { group.add(1); }});\n"
                "makeProp('糖果', 2, 2, {y: 0.4, build: function (group) { group.add(2); }});\n"
            ),
        }]}]}
        changed = script_split_engine._lock_prop_builds(parsed, {"quality_mode": True})
        code = parsed["shot_groups"][0]["shots"][0]["three_scene_code"]
        assert changed == 1
        assert "id: 'p3d_1'" in code
        assert "id: 'p3d_2'" in code

    def test_lock_prop_builds_second_shot_reuses_first_id(self):
        parsed = {"shot_groups": [{"shots": [
            {"three_scene_code": (
                "startScene('走廊');\n"
                "makeProp('糖果', 1, 2, {id: 'prop_002', y: 0.4, "
                "build: function (group) { group.add(1); }});\n"
            )},
            {"three_scene_code": (
                "makeProp('糖果', 3, 4, {y: 0.5, "
                "build: function (group) { group.add(9); }});\n"
            )},
        ]}]}
        script_split_engine._lock_prop_builds(parsed, {"quality_mode": True})
        second = parsed["shot_groups"][0]["shots"][1]["three_scene_code"]
        assert "moveProp('prop_002', 3, 4, {y: 0.5})" in second
        assert "group.add(9)" not in second

    def test_lock_prop_builds_skipped_when_three_code_disabled(self):
        parsed = {"shot_groups": [{"shots": [{
            "three_scene_code": "makeProp('糖果', 1, 2, {y: 0.4});",
        }]}]}
        changed = script_split_engine._lock_prop_builds(
            parsed, {"enable_three_scene_code": False},
        )
        assert changed == 0
        assert "p3d_" not in parsed["shot_groups"][0]["shots"][0]["three_scene_code"]


# ---- 3D 空间回看：场景范围 / 画幅下发 + 空补丁告警（2026-11-25 真机故事板18 分镜4/5） ----

def test_space_review_digest_carries_scene_bounds_and_ratio(monkeypatch):
    """回看摘要带上画幅原文与场景布景范围：回看模型改机位 / 站位时知道墙在哪、
    竖屏里两人并排要留多宽。"""
    seen = {}

    def fake_digest(parsed, seed=None, aspect=None, seed_chain_codes=None,
                    scene_worlds=None, ratio_text=""):
        seen.update(aspect=aspect, scene_worlds=scene_worlds, ratio_text=ratio_text)
        return "digest"

    monkeypatch.setattr(script_split_engine, "build_space_digest", fake_digest)
    monkeypatch.setattr(
        script_split_engine, "_call_space_review_llm",
        lambda cfg, task, digest, request_timeout=None: "",
    )
    monkeypatch.setattr(
        script_split_engine, "apply_review_response", lambda parsed, text, seed: parsed,
    )
    monkeypatch.setattr(
        script_split_engine, "verify_frame_coverage",
        lambda parsed, seed, aspect=None: [],
    )
    worlds = [{"name": "保安更衣室", "world_code": "makeStage('地面', 6, 9, 0, 0, {h: 0.05});"}]
    parsed = {"shot_groups": []}
    result = asyncio.run(script_split_engine._run_three_space_review(
        SimpleNamespace(id=91),
        SimpleNamespace(segment_id="seg_0002"),
        parsed,
        {
            "three_code_aspect": 9 / 16,
            "workflow_ratio": "9:16",
            "location_worlds": worlds,
        },
        {},
    ))
    assert result is parsed
    assert seen == {"aspect": 9 / 16, "scene_worlds": worlds, "ratio_text": "9:16"}


def test_space_review_llm_warns_when_reasoning_starves_the_patch(monkeypatch, caplog):
    """推理模型的思维链计入 max_tokens：推理把额度耗尽时正文为空。返回空串
    并告警，不再静默成「无需修改」。输出额度提到 163840 后仍保留该告警，
    防止供应商上限或异常长推理再次造成空补丁。"""
    import logging

    calls = {}

    class _Client:
        def call_api(self, **kwargs):
            calls.update(kwargs)
            message = SimpleNamespace(
                content="", reasoning_content="推演" * 5000, tool_calls=None,
            )
            return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    monkeypatch.setattr(
        script_split_engine, "get_llm_client", lambda model, vendor_id=None: _Client(),
    )
    with caplog.at_level(logging.WARNING, logger="services.script_split_engine"):
        text = script_split_engine._call_space_review_llm(
            {"model": "deepseek-v4-flash", "enable_thinking": True},
            SimpleNamespace(id=91),
            "digest",
        )
    assert text == ""
    assert calls["max_tokens"] == ScriptSplitConstants.SPACE_REVIEW_MAX_OUTPUT_TOKENS
    assert ScriptSplitConstants.SPACE_REVIEW_MAX_OUTPUT_TOKENS == 163840
    # 回看禁 SDK 隐式重试：正常时间边界靠传输 timeout + request_max_retries=0
    assert calls["request_max_retries"] == 0
    assert calls["request_timeout"] == ScriptSplitConstants.SPACE_REVIEW_TIMEOUT_SECONDS
    assert any("空补丁" in record.getMessage() for record in caplog.records)


def test_space_review_llm_returns_patch_without_warning_when_model_answers(monkeypatch, caplog):
    """正文非空（含模型明确回 {"shots":[]}）：不告警，原样返回。"""
    import logging

    class _Client:
        def call_api(self, **kwargs):
            message = SimpleNamespace(
                content='{"shots":[]}', reasoning_content="想一想", tool_calls=None,
            )
            return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    monkeypatch.setattr(
        script_split_engine, "get_llm_client", lambda model, vendor_id=None: _Client(),
    )
    with caplog.at_level(logging.WARNING, logger="services.script_split_engine"):
        text = script_split_engine._call_space_review_llm(
            {"model": "deepseek-v4-flash"}, SimpleNamespace(id=91), "digest",
        )
    assert text == '{"shots":[]}'
    assert not [record for record in caplog.records if "空补丁" in record.getMessage()]


def test_repair_three_scene_framing_rewrites_camera_from_structured_orbit():
    """首稿 setCamera 在角色背后，但 orbit=0 时最终机位必须回到脸前。"""
    parsed = {
        "characters": [],
        "shot_groups": [{"shots": [{
            "shot_id": "s001",
            "three_scene_code": (
                "startScene('更衣室');\n"
                "makeActor('李卫国', 0, 0, {facing: 90});\n"
                "setCamera(-2, 1.6, 0, 0, 1.2, 0, 45);"
            ),
            "spatial_layout": {
                "camera_anchor": {
                    "relative_to_character": {
                        "name": "李卫国",
                        "orbit_degrees": 0,
                    }
                }
            },
        }]}],
    }

    repaired = script_split_engine._repair_three_scene_framing(parsed, {})

    assert repaired == 1
    camera = script_split_engine.parse_three_code(
        parsed["shot_groups"][0]["shots"][0]["three_scene_code"]
    )["camera"]
    assert camera["eye"] == pytest.approx((2.0, 1.6, 0.0))
    assert ring_degrees(camera["eye"], (0.0, 0.0), 90.0) == pytest.approx(0.0)


def test_camera_orbit_structure_validation_blocks_missing_orbit():
    parsed = {
        "shot_groups": [{"shots": [{
            "shot_id": "s001",
            "spatial_layout": {
                "camera_anchor": {
                    "relative_to_character": {"name": "李卫国"}
                }
            },
        }]}],
    }

    errors = script_split_engine.validate_camera_orbit_structure(parsed)

    assert [error["code"] for error in errors] == ["camera_orbit_missing"]
    assert errors[0]["severity"] == "error"


def test_camera_orbit_structure_validation_skips_empty_anchor():
    """无在场角色镜头的 relative_to_character={} 不触发硬门禁（2026-12-07 task 313）。"""
    parsed = {
        "shot_groups": [{"shots": [
            {
                "shot_id": "s001",
                "characters_present": [],
                "spatial_layout": {
                    "camera_anchor": {"relative_to_character": {}}
                },
            },
            {
                "shot_id": "s002",
                "spatial_layout": {
                    "camera_anchor": {"relative_to_character": None}
                },
            },
            {
                "shot_id": "s003",
                "spatial_layout": {"camera_anchor": {}},
            },
        ]}],
    }

    assert script_split_engine.validate_camera_orbit_structure(parsed) == []


# ===== 2026-12-04 第12项：回看 post-processing 检查点 + 单步统一预算 =====

_REVIEW_CODE = (
    "startScene('走廊');\n"
    "makeActor('哈利', 0, 0, {facing: 90, pose: 0.62});\n"
    "makeProp('南瓜灯', 0.42, 0.06, {id: 'prop_001', y: 0.45});\n"
    "setCamera(-1.9, 1.25, 1.5, 5.5, 0.75, 0, 50);\n"
)


def _review_parsed():
    return {
        "characters": [],
        "locations": [],
        "props": [],
        "spatial_world": {"space_units": []},
        "shot_groups": [{"shots": [{"three_scene_code": _REVIEW_CODE}]}],
    }


def _review_task():
    return ScriptSplitTask(
        id=91,
        request_config={"enable_qc": False, "enable_director_stage": True},
        accepted_registry_json={},
        continuity_state_json={},
        total_segment_count=1,
        completed_segment_count=0,
    )


def _pending_segment():
    return ScriptSplitSegment(
        task_id=91,
        segment_index=1,
        segment_id="seg_0001",
        source_block_ids=["block_0001"],
        source_content="短剧本",
        attempt_count=1,
        validation_errors=[{
            "code": "space_review_pending",
            "severity": "info",
            "message": "3D 空间已生成，下一轮对照实测坐标修订",
            "_space_review": 1,
            "_qc_round": 0,
            "_call_failure_count": 0,
            "_character_hard_round": 0,
        }],
        parsed_result_json=_review_parsed(),
    )


def test_step_budget_constants_fit_within_worker_step_timeout():
    """预算关系（config/constant.py）：校对总预算/回看上限 + 落库QC预留 +
    安全余量都必须小于 540s 看门狗，保证检查点写入先于看门狗完成。"""
    reserve = (
        ScriptSplitConstants.SEGMENT_STORE_QC_RESERVE_SECONDS
        + ScriptSplitConstants.WORKER_STEP_BUDGET_MARGIN_SECONDS
    )
    assert reserve > 0
    assert (
        ScriptSplitConstants.DESC_RECONCILE_TOTAL_TIMEOUT_SECONDS + reserve
        < ScriptSplitConstants.WORKER_STEP_TIMEOUT_SECONDS
    )
    assert (
        ScriptSplitConstants.SPACE_REVIEW_TIMEOUT_SECONDS + reserve
        < ScriptSplitConstants.WORKER_STEP_TIMEOUT_SECONDS
    )
    assert (
        ScriptSplitConstants.ACTOR_FILL_TIMEOUT_SECONDS + reserve
        < ScriptSplitConstants.WORKER_STEP_TIMEOUT_SECONDS
    )


def test_step_budget_helpers_share_absolute_deadline():
    """回看取自身上限与剩余预算较小值；QC 只使用剩余时间；无 deadline 时
    维持旧常量行为。"""
    async def _check():
        loop = asyncio.get_running_loop()
        deadline = loop.time() + ScriptSplitConstants.WORKER_STEP_TIMEOUT_SECONDS
        review = script_split_engine._review_timeout_seconds(deadline)
        assert review == min(
            ScriptSplitConstants.SPACE_REVIEW_TIMEOUT_SECONDS,
            ScriptSplitConstants.WORKER_STEP_TIMEOUT_SECONDS
            - ScriptSplitConstants.DESC_RECONCILE_TOTAL_TIMEOUT_SECONDS
            - ScriptSplitConstants.SEGMENT_STORE_QC_RESERVE_SECONDS
            - ScriptSplitConstants.WORKER_STEP_BUDGET_MARGIN_SECONDS,
        )
        budget = script_split_engine._desc_reconcile_budget_seconds(deadline)
        assert 0 < budget <= ScriptSplitConstants.DESC_RECONCILE_TOTAL_TIMEOUT_SECONDS
        fill = script_split_engine._actor_fill_timeout_seconds(deadline)
        assert fill == min(
            ScriptSplitConstants.ACTOR_FILL_TIMEOUT_SECONDS,
            ScriptSplitConstants.WORKER_STEP_TIMEOUT_SECONDS
            - ScriptSplitConstants.DESC_RECONCILE_TOTAL_TIMEOUT_SECONDS
            - ScriptSplitConstants.SEGMENT_STORE_QC_RESERVE_SECONDS
            - ScriptSplitConstants.WORKER_STEP_BUDGET_MARGIN_SECONDS,
        )
        qc = script_split_engine._qc_timeout_seconds(deadline)
        assert 0 < qc <= (
            ScriptSplitConstants.WORKER_STEP_TIMEOUT_SECONDS
            - ScriptSplitConstants.WORKER_STEP_BUDGET_MARGIN_SECONDS
        )
        # deadline 耗尽：回看/校对预算 <= 0（调用方 fail-open 跳过），QC 兜底 1s
        exhausted = loop.time() - 1
        assert script_split_engine._review_timeout_seconds(exhausted) <= 0
        assert script_split_engine._desc_reconcile_budget_seconds(exhausted) <= 0
        assert script_split_engine._actor_fill_timeout_seconds(exhausted) <= 0
        assert script_split_engine._qc_timeout_seconds(exhausted) == 1.0
        # 无 deadline（旧调用方/测试）：维持旧常量行为
        assert script_split_engine._review_timeout_seconds(None) == (
            ScriptSplitConstants.SPACE_REVIEW_TIMEOUT_SECONDS
        )
        assert script_split_engine._actor_fill_timeout_seconds(None) == (
            ScriptSplitConstants.ACTOR_FILL_TIMEOUT_SECONDS
        )
        assert script_split_engine._qc_timeout_seconds(None) == (
            ScriptSplitConstants.WORKER_STEP_TIMEOUT_SECONDS
        )

    asyncio.run(_check())


def test_reconcile_desc_sides_skipped_when_step_budget_exhausted(monkeypatch):
    """校对预算耗尽 → fail-open 跳过（不发 LLM 调用）；预算充足时按剩余
    deadline 收窄 total_budget_seconds 传给校对器。"""
    called = []

    async def fake_reconcile(parsed, **kwargs):
        called.append(kwargs)
        return 0

    # desc_side_reconciler 已迁 enterprise 包：引擎经门面 Provider 委托，
    # Provider 每次从子模块读属性，patch 打在子模块上才能拦截。
    import services.storyboard_spatial.desc_side_reconciler as _reconciler_mod
    monkeypatch.setattr(
        _reconciler_mod, "reconcile_desc_sides", fake_reconcile,
    )

    async def _run():
        loop = asyncio.get_running_loop()
        exhausted = loop.time() - 1
        result = await script_split_engine._reconcile_desc_sides(
            {"shot_groups": []}, {}, {},
            SimpleNamespace(id=1, auth_token=None),
            step_deadline=exhausted,
        )
        assert result == 0
        assert called == []
        deadline = loop.time() + ScriptSplitConstants.WORKER_STEP_TIMEOUT_SECONDS
        await script_split_engine._reconcile_desc_sides(
            {"shot_groups": []}, {}, {},
            SimpleNamespace(id=1, auth_token=None),
            step_deadline=deadline,
        )

    asyncio.run(_run())
    assert len(called) == 1
    assert 0 < called[0]["total_budget_seconds"] <= (
        ScriptSplitConstants.DESC_RECONCILE_TOTAL_TIMEOUT_SECONDS
    )


def test_space_review_done_checkpoint_saved_before_reconcile_and_qc(monkeypatch):
    """回看返回并 framing 后、描述校对/QC 前，立即保存已补丁 parsed + done
    标记（不增加 attempt_count 的 post-processing 检查点）。"""
    segment = _pending_segment()
    task = _review_task()
    events = []

    def fake_review(_cfg, _task, digest, _request_timeout=None):
        return '{"shots":[{"index":0,"props":[{"id":"prop_001","y":0.56}]}]}'

    def fake_checkpoint(_task_id, _segment_index, errors, parsed_result=None):
        events.append(("checkpoint", errors, parsed_result))

    async def fake_reconcile(_task, _seg, _parsed, _ctx, _cfg, step_deadline=None):
        events.append(("reconcile", None, None))

    async def fake_store(**kwargs):
        events.append(("store", None, kwargs["parsed"]))

    monkeypatch.setattr(script_split_engine, "_call_space_review_llm", fake_review)
    _prepare_segment_generation_test(monkeypatch, task, segment)
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_post_processing_checkpoint",
        fake_checkpoint,
    )
    monkeypatch.setattr(
        script_split_engine, "_reconcile_desc_sides_logged", fake_reconcile,
    )
    monkeypatch.setattr(script_split_engine, "_store_parsed_segment", fake_store)

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert [event[0] for event in events] == ["checkpoint", "reconcile", "store"]
    checkpoint_errors = events[0][1]
    assert any(
        error.get("code") == "space_review_done" and error.get("_space_review_done")
        for error in checkpoint_errors
    )
    # pending 标记已被 done 取代，避免恢复时重复付费回看
    assert not any(
        error.get("code") == "space_review_pending" or error.get("_space_review")
        for error in checkpoint_errors
    )
    # 落库的是回看补丁后的 parsed（y: 0.56），不是首稿（y: 0.45）
    saved_code = events[0][2]["shot_groups"][0]["shots"][0]["three_scene_code"]
    assert "y: 0.56" in saved_code
    assert events[2][2] is events[0][2]


def test_space_review_done_resume_after_pause_skips_parse_and_review(monkeypatch):
    """看门狗在回看补丁落库后、校对/落库完成前暂停：恢复时凭 done 直接从
    已补丁 parsed 续跑，首稿 parse 与付费回看各只发生一次。"""
    parsed = _review_parsed()
    segment = ScriptSplitSegment(
        task_id=91,
        segment_index=1,
        segment_id="seg_0001",
        source_block_ids=["block_0001"],
        source_content="短剧本",
    )
    task = _review_task()
    parse_calls = []
    review_calls = []
    store_calls = []

    async def fake_parse(**kwargs):
        parse_calls.append(kwargs)
        return parsed

    def fake_review(_cfg, _task, digest, _request_timeout=None):
        review_calls.append(digest)
        return '{"shots":[{"index":0,"props":[{"id":"prop_001","y":0.56}]}]}'

    def fake_save_failure(_task_id, _segment_index, errors, **kwargs):
        segment.attempt_count += 1
        segment.validation_errors = errors
        if kwargs.get("parsed_result") is not None:
            segment.parsed_result_json = kwargs["parsed_result"]

    def fake_checkpoint(_task_id, _segment_index, errors, parsed_result=None):
        segment.validation_errors = errors
        if parsed_result is not None:
            segment.parsed_result_json = parsed_result

    async def fake_reconcile(_task, _seg, _parsed, _ctx, _cfg, step_deadline=None):
        return None

    async def fake_store(**kwargs):
        store_calls.append(kwargs)
        if len(store_calls) == 1:
            # 模拟看门狗在校对/落库阶段到点暂停
            raise asyncio.TimeoutError

    monkeypatch.setattr(script_parser, "parse_script_to_shots", fake_parse)
    monkeypatch.setattr(script_split_engine, "_call_space_review_llm", fake_review)
    _prepare_segment_generation_test(monkeypatch, task, segment)
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel, "save_failure", fake_save_failure,
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_post_processing_checkpoint",
        fake_checkpoint,
    )
    monkeypatch.setattr(
        script_split_engine, "_reconcile_desc_sides_logged", fake_reconcile,
    )
    monkeypatch.setattr(script_split_engine, "_store_parsed_segment", fake_store)

    _enable_quality_segment_context(monkeypatch)

    # tick 1：首稿 parse → space_review_pending 检查点
    asyncio.run(script_split_engine.step_generate_segment(task))
    assert len(parse_calls) == 1
    assert review_calls == []

    # tick 2：付费回看 → done 检查点落库；随后模拟看门狗暂停
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(script_split_engine.step_generate_segment(task))
    assert len(review_calls) == 1
    assert any(
        error.get("code") == "space_review_done"
        for error in segment.get_validation_errors()
    )

    # tick 3（恢复）：识别 done，直接从已补丁 parsed 续跑——不再 parse/回看
    asyncio.run(script_split_engine.step_generate_segment(task))
    assert len(parse_calls) == 1
    assert len(review_calls) == 1
    assert len(store_calls) == 2
    saved_code = store_calls[-1]["parsed"]["shot_groups"][0]["shots"][0]["three_scene_code"]
    assert "y: 0.56" in saved_code


def test_space_review_failure_marks_done_and_is_not_retried(monkeypatch):
    """回看 LLM 失败 fail-open 保留第一稿，同样落 done：恢复后不再重复付费回看。"""
    segment = _pending_segment()
    task = _review_task()
    review_calls = []
    store_calls = []

    def fake_review(_cfg, _task, digest, _request_timeout=None):
        review_calls.append(digest)
        raise RuntimeError("upstream 5xx")

    def fake_checkpoint(_task_id, _segment_index, errors, parsed_result=None):
        segment.validation_errors = errors
        if parsed_result is not None:
            segment.parsed_result_json = parsed_result

    async def fake_reconcile(_task, _seg, _parsed, _ctx, _cfg, step_deadline=None):
        return None

    async def fake_store(**kwargs):
        store_calls.append(kwargs)

    monkeypatch.setattr(script_split_engine, "_call_space_review_llm", fake_review)
    _prepare_segment_generation_test(monkeypatch, task, segment)
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_post_processing_checkpoint",
        fake_checkpoint,
    )
    monkeypatch.setattr(
        script_split_engine, "_reconcile_desc_sides_logged", fake_reconcile,
    )
    monkeypatch.setattr(script_split_engine, "_store_parsed_segment", fake_store)

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(review_calls) == 1
    assert any(
        error.get("code") == "space_review_done"
        for error in segment.get_validation_errors()
    )
    assert len(store_calls) == 1
    # fail-open：落库的是首稿（y: 0.45 未被补丁改写）
    first_draft_code = store_calls[0]["parsed"]["shot_groups"][0]["shots"][0]["three_scene_code"]
    assert "y: 0.45" in first_draft_code

    # 恢复 tick：凭 done 直接续跑，不再回看
    asyncio.run(script_split_engine.step_generate_segment(task))
    assert len(review_calls) == 1
    assert len(store_calls) == 2


def _space_review_done_segment(attempt_count=3, qc_round=1):
    """构造「回看已完成 + 已发生 qc_round 轮质检」的失败检查点。"""
    return ScriptSplitSegment(
        task_id=91,
        segment_index=1,
        segment_id="seg_0001",
        source_block_ids=["block_0001"],
        source_content="短剧本",
        attempt_count=attempt_count,
        validation_errors=[
            {
                "code": "DIALOGUE_NOT_IN_VIDEO_PROMPT",
                "severity": "error",
                "message": "视频提示词缺少完整台词",
                "_qc_round": qc_round,
                "_call_failure_count": 0,
                "_character_hard_round": 0,
            },
            {
                "code": "space_review_done",
                "severity": "info",
                "_space_review_done": 1,
                "_qc_round": 0,
                "_call_failure_count": 0,
                "_character_hard_round": 0,
            },
        ],
        parsed_result_json=_review_parsed(),
    )


def test_space_review_done_branch_preserves_qc_round_counter(monkeypatch):
    """回归 2026-12-11 任务 345 事故：done 恢复分支必须传持久化 qc_rounds。

    写死 0 时 _store_parsed_segment 落库的 _qc_round 永远是 1，既到不了
    qc_max_rounds（强制接纳）也到不了 SEGMENT_MAX_RETRIES（_call_failure_count
    恒为 0），段保持 failed 被每个 tick 重新领取并重复付费 LLM 调用——线上单段
    重试 8397 次、烧掉 2992 算力。
    """
    segment = _space_review_done_segment(attempt_count=3, qc_round=1)
    task = _review_task()
    store_calls = []

    async def fake_reconcile(*_args, **_kwargs):
        return None

    async def fake_store(**kwargs):
        store_calls.append(kwargs)

    _prepare_segment_generation_test(monkeypatch, task, segment)
    monkeypatch.setattr(
        script_split_engine, "_reconcile_desc_sides_logged", fake_reconcile,
    )
    monkeypatch.setattr(script_split_engine, "_store_parsed_segment", fake_store)

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(store_calls) == 1
    # 关键断言：传入的是持久化轮次，不是硬编码 0
    assert store_calls[0]["qc_rounds"] == 1
    assert store_calls[0]["call_failure_count"] == 0


def test_segment_attempt_hard_limit_pauses_before_any_llm_call(monkeypatch):
    """纵深防御：attempt_count 触顶必须在任何付费 LLM 调用前暂停。"""
    limit = ScriptSplitConstants.SEGMENT_ATTEMPT_HARD_LIMIT
    segment = _space_review_done_segment(attempt_count=limit)
    task = _review_task()
    paid_calls = []

    async def fake_parse(**_kwargs):
        paid_calls.append("parse")
        return _review_parsed()

    def fake_review(*_args, **_kwargs):
        paid_calls.append("review")
        return "{}"

    async def fake_reconcile(*_args, **_kwargs):
        paid_calls.append("reconcile")

    async def fake_store(**_kwargs):
        paid_calls.append("store")

    monkeypatch.setattr(script_parser, "parse_script_to_shots", fake_parse)
    monkeypatch.setattr(script_split_engine, "_call_space_review_llm", fake_review)
    _prepare_segment_generation_test(monkeypatch, task, segment)
    monkeypatch.setattr(
        script_split_engine, "_reconcile_desc_sides_logged", fake_reconcile,
    )
    monkeypatch.setattr(script_split_engine, "_store_parsed_segment", fake_store)

    with pytest.raises(script_split_engine.TaskPaused) as exc:
        asyncio.run(script_split_engine.step_generate_segment(task))

    assert exc.value.code == ScriptSplitConstants.ERROR_SEGMENT_ATTEMPT_LIMIT
    # 零付费调用：守卫必须发生在 parse / 回看 / 校对 / 落库之前
    assert paid_calls == []


def test_segment_attempt_below_hard_limit_still_runs(monkeypatch):
    """硬上界不能误伤正常重试：未触顶时照常推进。"""
    limit = ScriptSplitConstants.SEGMENT_ATTEMPT_HARD_LIMIT
    segment = _space_review_done_segment(attempt_count=limit - 1)
    task = _review_task()
    store_calls = []

    async def fake_reconcile(*_args, **_kwargs):
        return None

    async def fake_store(**kwargs):
        store_calls.append(kwargs)

    _prepare_segment_generation_test(monkeypatch, task, segment)
    monkeypatch.setattr(
        script_split_engine, "_reconcile_desc_sides_logged", fake_reconcile,
    )
    monkeypatch.setattr(script_split_engine, "_store_parsed_segment", fake_store)

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(store_calls) == 1


def test_segment_attempt_limit_blocks_blind_resume():
    """触顶暂停后 resume 必须走 force：attempt_count 不归零，盲目重跑只会再触顶。"""
    assert (
        ScriptSplitConstants.ERROR_SEGMENT_ATTEMPT_LIMIT
        in ScriptSplitConstants.RESUME_BLOCKED_ERROR_CODES
    )
