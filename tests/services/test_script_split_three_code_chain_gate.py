# -*- coding: utf-8 -*-
"""拆分引擎 three.js 代码链权威审计门禁测试（2026-12-17 分镜 8-12「空舞台」事故防复发）。

真机事故（2026-12-16 任务 7 seg_0002）：拆分 LLM 把「一楼配电房」段首镜
（分镜 8，s013）写成纯增量（moveActor/moveProp/setCamera，无
startScene/loadEnv/角色站位），decompose 层只挂
location_segment_start_missing_scene_build 警告后照常落库，故事板 8-12 的
3D 预览成了角色悬空/空舞台。

本文件断言修复后的行为：
1. _audit_segment_three_code_chain 复用 audit_three_scene_codes_for_shots
   权威审计：段首镜必须自建序列；上游留码播种时允许增量；只返回 error 级；
2. 提示词未要求每镜产出代码（非质量模式/导演台关闭）时审计恒空、零开销；
3. 段级集成：审计未通过的段不排 3D 回看、不做描述校对，直接走 QC 重试
   通道（下一 tick 带 qc_feedback 重拆），修好后正常 save_success；
   qc_max_rounds 耗尽时强制接纳兜底，任务不挂死。
"""
import asyncio
from types import SimpleNamespace

import pytest

from config.three_scene_constants import ThreeCodeGateConstants
from llm import script_parser
from model.script_split_segment import ScriptSplitSegment
from model.script_split_task import ScriptSplitTask
from services import script_split_engine
from services.script_split_engine import (
    _audit_segment_three_code_chain,
    _effective_qc_max_rounds,
)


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


# 真机事故代码（任务 7 seg_0002 段首镜 s013 原样）：纯增量，无序列自建
BROKEN_HEAD_CODE = (
    "moveActor('程野', -1.45, -0.35, {facing: 130, pose: 1});\n"
    "moveActor('老周', 0.35, -1.45, {facing: 240, pose: 0.62});\n"
    "moveProp('prop_003', 0.20, -1.80, {y: 0.90, hold: '老周', hand: 'right'});\n"
    "setCamera(-1.16, 1.15, 0.29, 0.3, 0.9, -1.45, 45);"
)
# 合规段首镜：startScene + loadEnv（GLB 权威）+ 角色站位 + 机位
GOOD_HEAD_CODE = (
    "startScene('一楼配电房');\n"
    "loadEnv('http://localhost:13018/upload/scene/glb/"
    "scene_glb_4bf85a7b67ae4b9797bdf5e29a3d5285.glb');\n"
    "makeActor('程野', -1.45, -0.35, {facing: 130, pose: 1});\n"
    "makeActor('老周', 0.35, -1.45, {facing: 240, pose: 0.62});\n"
    "makeProp('老式总闸刀闸', 0.20, -1.80, "
    "{id: 'prop_003', y: 0.90, hold: '老周', hand: 'right'});\n"
    "setCamera(-1.16, 1.15, 0.29, 0.3, 0.9, -1.45, 45);"
)
DELTA_CODE = "setCamera(-1.16, 1.15, 0.29, 0.3, 0.9, -1.45, 45);"


def _quality_ctx(**overrides):
    """质量模式段上下文：_three_code_requested 口径的三个条件齐备。"""
    ctx = {"quality_mode": True, "enable_three_scene_code": True}
    ctx.update(overrides)
    return ctx


def _parsed_with_codes(*codes):
    return {
        "characters": [], "locations": [], "props": [],
        "spatial_world": {"space_units": []},
        "shot_groups": [{"shots": [
            {"shot_id": f"s{13 + index:03d}", "three_scene_code": code}
            for index, code in enumerate(codes)
        ]}],
    }


# ---------------------------------------------------------------------------
# 单元：_audit_segment_three_code_chain（纯函数，无 DB/LLM）
# ---------------------------------------------------------------------------

def test_compliant_segment_head_passes_audit():
    parsed = _parsed_with_codes(GOOD_HEAD_CODE, DELTA_CODE)
    assert _audit_segment_three_code_chain(parsed, _quality_ctx()) == []


def test_delta_only_head_flagged_as_scene_build_missing():
    # 真机事故形态：段首镜纯增量、无 startScene → error 级阻断落库
    parsed = _parsed_with_codes(BROKEN_HEAD_CODE, DELTA_CODE)
    errors = _audit_segment_three_code_chain(parsed, _quality_ctx())
    assert [item["code"] for item in errors] == ["three_code_scene_build_missing"]
    assert errors[0]["shot_ref"] == "s013"
    assert errors[0]["field"] == "three_scene_code"
    assert errors[0]["severity"] == "error"


def test_inherited_segment_delta_head_allowed():
    # 上游段留有代码（效果模式代码链播种）：段首镜允许增量，
    # 与补建链 is_first_shot = not previous_code 口径一致
    parsed = _parsed_with_codes(BROKEN_HEAD_CODE, DELTA_CODE)
    ctx = _quality_ctx(previous_three_scene_code="moveActor('程野', 0, 0, {facing: 90});")
    assert _audit_segment_three_code_chain(parsed, ctx) == []


def test_missing_head_code_flagged():
    parsed = _parsed_with_codes("", DELTA_CODE)
    errors = _audit_segment_three_code_chain(parsed, _quality_ctx())
    assert "three_code_missing" in [item["code"] for item in errors]


def test_midchain_break_requires_rebuild():
    # 中间镜断链（无代码）：下一镜失去可继承基座，必须 startScene 自建序列
    parsed = _parsed_with_codes(GOOD_HEAD_CODE, "", DELTA_CODE)
    errors = _audit_segment_three_code_chain(parsed, _quality_ctx())
    codes = [item["code"] for item in errors]
    assert "three_code_missing" in codes               # 第 2 镜无代码
    assert "three_code_scene_build_missing" in codes   # 第 3 镜按新序列首镜判
    refs = {item["code"]: item.get("shot_ref") for item in errors}
    assert refs["three_code_scene_build_missing"] == "s015"


def test_warning_diagnostics_do_not_block():
    # makeProp 未提供 build 只有 warning（three_code_prop_build_missing，
    # 「不阻断质检」）：审计只返回 error 级，warning 不触发重拆
    parsed = _parsed_with_codes(
        "startScene('一楼配电房');\n"
        "makeActor('程野', 0, 0, {facing: 90, pose: 1});\n"
        "makeProp('抹布', 0.2, -1.5, {y: 0.9});\n"
        "setCamera(-1, 1, 1, 0, 0.9, -1.5, 45);"
    )
    assert _audit_segment_three_code_chain(parsed, _quality_ctx()) == []


def test_audit_skipped_when_code_not_requested():
    broken = _parsed_with_codes(BROKEN_HEAD_CODE, DELTA_CODE)
    # 非质量模式（速度/均衡）：提示词不要求每镜代码，审计不触发
    assert _audit_segment_three_code_chain(broken, {}) == []
    # 上下文缺失（社区版/旧任务恢复）同样恒空
    assert _audit_segment_three_code_chain(broken, None) == []
    # 导演台关闭：enable_three_scene_code=False
    assert _audit_segment_three_code_chain(
        broken, _quality_ctx(enable_three_scene_code=False)) == []


# ---------------------------------------------------------------------------
# 集成：step_generate_segment 段级链路（假 LLM/假 DB，双 tick 模拟调度）
# ---------------------------------------------------------------------------

class _QualityStrategy:
    """质量模式策略桩：只注入 quality_mode（审计门禁口径），校验全放行。"""

    parallel_enabled = False

    def build_segment_context(self, _plan, _segment_id):
        return {"quality_mode": True}

    def materialize_segment_result(self, parsed, *_args):
        return SimpleNamespace(parsed=parsed)

    def validate_segment_result(self, parsed, *_args):
        return []


class _OrdinaryErrorStrategy(_QualityStrategy):
    """校验层返回一条普通（非代码链）error：用于验证保底轮不外溢。"""

    def validate_segment_result(self, parsed, *_args):
        return [{
            "code": "entity_unknown",
            "severity": "error",
            "message": "引用了未登记的实体",
        }]


def _prepare(monkeypatch, task, segment, responses, schedule_review,
              strategy=None):
    """搭好 step_generate_segment 的全套桩；返回各桩的调用记录。

    strategy：替换默认质量模式策略桩（用于注入非代码链 error 的校验层）。
    """
    parse_calls = []
    failures = []
    successes = []
    reconcile_calls = []
    review_calls = []
    remaining = list(responses)

    async def fake_parse(**kwargs):
        parse_calls.append(kwargs)
        return remaining.pop(0)

    def fake_save_failure(_task_id, _segment_index, errors, **kwargs):
        failures.append(errors)
        segment.attempt_count += 1
        segment.validation_errors = errors
        if kwargs.get("parsed_result") is not None:
            segment.parsed_result_json = kwargs["parsed_result"]

    async def fake_reconcile(*_args, **_kwargs):
        reconcile_calls.append(1)

    def fake_review_llm(*_args, **_kwargs):
        review_calls.append(1)
        return '{"shots":[]}'

    async def fake_structure(_parsed, _cfg, plan=None):
        return []

    async def fake_locations(_config=None):
        return []

    monkeypatch.setattr(script_parser, "parse_script_to_shots", fake_parse)
    monkeypatch.setattr(
        script_split_engine, "get_script_split_strategy",
        lambda _mode: strategy or _QualityStrategy(),
    )
    monkeypatch.setattr(
        script_split_engine, "should_schedule_space_review",
        lambda *_args, **_kwargs: schedule_review,
    )
    monkeypatch.setattr(
        script_split_engine, "_validate_segment_location_structure", fake_structure,
    )
    monkeypatch.setattr(
        script_split_engine, "_reconcile_desc_sides_logged", fake_reconcile,
    )
    monkeypatch.setattr(
        script_split_engine, "_call_space_review_llm", fake_review_llm,
    )
    monkeypatch.setattr(script_split_engine, "_is_cancelled", lambda _task_id: False)
    monkeypatch.setattr(
        script_split_engine, "_load_current_db_locations", fake_locations,
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "get_first_uncompleted", lambda _task_id: segment,
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "get_completed", lambda _task_id: [],
    )
    for method_name in ("mark_generating", "save_post_processing_checkpoint"):
        monkeypatch.setattr(
            script_split_engine.ScriptSplitSegmentModel,
            method_name, lambda *args, **kwargs: None,
        )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_failure", fake_save_failure,
    )
    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "save_success", lambda *args, **kwargs: successes.append((args, kwargs)),
    )
    for method_name in (
        "save_field", "increment_completed", "update_status",
        "sync_generation_progress", "get_by_id",
    ):
        monkeypatch.setattr(
            script_split_engine.ScriptSplitTaskModel,
            method_name, lambda *args, **kwargs: None,
        )
    return {
        "parse_calls": parse_calls,
        "failures": failures,
        "successes": successes,
        "reconcile_calls": reconcile_calls,
        "review_calls": review_calls,
    }


def _make_task_and_segment(task_id, **config_overrides):
    segment = ScriptSplitSegment(
        task_id=task_id, segment_index=1, segment_id="seg_0001",
        source_block_ids=["block_0001"], source_content="短剧本",
    )
    request_config = {"enable_qc": False, "enable_director_stage": True}
    request_config.update(config_overrides)
    task = ScriptSplitTask(
        id=task_id,
        request_config=request_config,
        accepted_registry_json={}, continuity_state_json={},
        total_segment_count=1, completed_segment_count=0,
    )
    return task, segment


def test_audit_failure_suppresses_review_and_reconcile(monkeypatch):
    """审计未通过：即使回看想排期也不花钱排（本 tick 直接落 QC 错误）。"""
    task, segment = _make_task_and_segment(901)
    broken = _parsed_with_codes(BROKEN_HEAD_CODE, DELTA_CODE)
    calls = _prepare(monkeypatch, task, segment, [broken], schedule_review=True)

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(calls["parse_calls"]) == 1
    assert calls["parse_calls"][0]["qc_feedback"] is None
    # 回看被审计抑制：没有 space_review_pending 标记，也没有任何回看调用
    assert calls["review_calls"] == []
    assert calls["reconcile_calls"] == []
    assert calls["successes"] == []
    assert len(calls["failures"]) == 1
    codes = [item["code"] for item in calls["failures"][0]]
    assert "three_code_scene_build_missing" in codes
    assert "space_review_pending" not in codes
    assert calls["failures"][0][0]["_qc_round"] == 1


def test_audit_failure_resplits_with_qc_feedback_then_completes(monkeypatch):
    """坏段首 → QC 重拆（qc_feedback 指向事故镜）→ 修好后正常落库。"""
    task, segment = _make_task_and_segment(902)
    broken = _parsed_with_codes(BROKEN_HEAD_CODE, DELTA_CODE)
    fixed = _parsed_with_codes(GOOD_HEAD_CODE, DELTA_CODE)
    calls = _prepare(monkeypatch, task, segment, [broken, fixed],
                     schedule_review=False)

    asyncio.run(script_split_engine.step_generate_segment(task))
    assert len(calls["failures"]) == 1
    assert calls["successes"] == []

    # 第二 tick：带 qc_feedback 重拆，issues 精确指向事故镜
    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(calls["parse_calls"]) == 2
    feedback = calls["parse_calls"][1]["qc_feedback"]
    assert feedback is not None
    issues = feedback["issues"]
    target = [
        item for item in issues
        if item["code"] == "three_code_scene_build_missing"
    ]
    assert target and target[0]["shot_ref"] == "s013"
    assert len(calls["successes"]) == 1
    saved_parsed = calls["successes"][0][0][2]
    saved_code = saved_parsed["shot_groups"][0]["shots"][0]["three_scene_code"]
    assert "startScene" in saved_code
    # 审计通过段恢复常规链路：描述校对照常执行
    assert calls["reconcile_calls"]


def test_chain_error_gets_one_correction_round_then_force_accepts(monkeypatch):
    """qc_max_rounds=1（enable_qc=false 的默认形态）+ 代码链 error：
    第 1 轮不再直接强制采用，保底给 1 轮带 qc_feedback 的重拆；第 2 轮仍不合规
    才强制接纳兜底（带 _forced_accept），任务不挂死。"""
    task, segment = _make_task_and_segment(
        903, qc_max_rounds=1,
    )
    broken = _parsed_with_codes(BROKEN_HEAD_CODE, DELTA_CODE)
    calls = _prepare(monkeypatch, task, segment, [broken, broken],
                     schedule_review=False)

    asyncio.run(script_split_engine.step_generate_segment(task))

    # 第 1 轮：保底修正轮生效，落失败检查点而不是强制采用
    assert len(calls["failures"]) == 1
    assert calls["successes"] == []
    first_error = calls["failures"][0][0]
    assert first_error["_qc_round"] == 1
    assert first_error[ThreeCodeGateConstants.CHAIN_ERROR_TAG]

    # 第 2 轮：带 qc_feedback 重拆后仍不合规 → 强制接纳兜底
    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(calls["parse_calls"]) == 2
    assert calls["parse_calls"][1]["qc_feedback"] is not None
    assert len(calls["successes"]) == 1
    saved_args, saved_kwargs = calls["successes"][0]
    validation_errors = saved_kwargs.get("validation_errors") or []
    codes = [item["code"] for item in validation_errors]
    assert "three_code_scene_build_missing" in codes
    assert all(item.get("_forced_accept") for item in validation_errors)
    # 强制接纳的候选仍是坏段首（降级可见：错误已记录在 validation_errors）
    saved_code = saved_args[2]["shot_groups"][0]["shots"][0]["three_scene_code"]
    assert "startScene" not in saved_code


def test_chain_error_correction_round_can_fix_segment(monkeypatch):
    """保底修正轮真的能救回段：qc_max_rounds=1 下第 1 轮坏段首、第 2 轮修好
    → 正常落库（不带 _forced_accept）。"""
    task, segment = _make_task_and_segment(904, qc_max_rounds=1)
    broken = _parsed_with_codes(BROKEN_HEAD_CODE, DELTA_CODE)
    fixed = _parsed_with_codes(GOOD_HEAD_CODE, DELTA_CODE)
    calls = _prepare(monkeypatch, task, segment, [broken, fixed],
                     schedule_review=False)

    asyncio.run(script_split_engine.step_generate_segment(task))
    assert len(calls["failures"]) == 1
    assert calls["successes"] == []

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert len(calls["successes"]) == 1
    saved_args, saved_kwargs = calls["successes"][0]
    assert not (saved_kwargs.get("validation_errors") or [])
    saved_code = saved_args[2]["shot_groups"][0]["shots"][0]["three_scene_code"]
    assert "startScene" in saved_code


def test_non_chain_error_still_force_accepts_first_round(monkeypatch):
    """非代码链 error 不享受保底轮：qc_max_rounds=1 时首次失败即强制采用（零回归）。"""
    task, segment = _make_task_and_segment(905, qc_max_rounds=1)
    good = _parsed_with_codes(GOOD_HEAD_CODE, DELTA_CODE)
    calls = _prepare(monkeypatch, task, segment, [good], schedule_review=False,
                     strategy=_OrdinaryErrorStrategy())

    asyncio.run(script_split_engine.step_generate_segment(task))

    assert calls["failures"] == []
    assert len(calls["successes"]) == 1
    validation_errors = calls["successes"][0][1].get("validation_errors") or []
    assert [item["code"] for item in validation_errors] == ["entity_unknown"]
    assert all(item.get("_forced_accept") for item in validation_errors)


# ---------------------------------------------------------------------------
# 单元：保底修正轮下界（_effective_qc_max_rounds，2026-12-22）
# ---------------------------------------------------------------------------

def test_chain_errors_carry_marker_tag():
    """代码链审计产出的 error 带标记键，供编排层识别。"""
    parsed = _parsed_with_codes(BROKEN_HEAD_CODE, DELTA_CODE)
    errors = _audit_segment_three_code_chain(parsed, _quality_ctx())
    assert errors
    assert all(item.get(ThreeCodeGateConstants.CHAIN_ERROR_TAG) for item in errors)


def test_floor_lifts_rounds_for_chain_errors_when_requested():
    """判定为 requested：qc_max_rounds=1 抬到 2（首次生成 + 保底 1 轮修正）；
    用户显式配置的更高轮数不被压低。"""
    chain = _audit_segment_three_code_chain(
        _parsed_with_codes(BROKEN_HEAD_CODE, DELTA_CODE), _quality_ctx())
    assert _effective_qc_max_rounds(1, chain, _quality_ctx()) == 2
    assert _effective_qc_max_rounds(5, chain, _quality_ctx()) == 5


def test_floor_ignores_non_chain_errors():
    ordinary = [{"code": "entity_unknown", "severity": "error"}]
    assert _effective_qc_max_rounds(1, ordinary, _quality_ctx()) == 1


def test_floor_ignored_when_code_not_requested():
    """判定非 requested（导演台关闭 / 上下文缺失）时原样返回，零行为变化。"""
    chain = [{
        "code": "three_code_missing", "severity": "error",
        ThreeCodeGateConstants.CHAIN_ERROR_TAG: True,
    }]
    assert _effective_qc_max_rounds(1, chain, {}) == 1
    assert _effective_qc_max_rounds(1, chain, None) == 1
    assert _effective_qc_max_rounds(
        1, chain, _quality_ctx(enable_three_scene_code=False)) == 1

# ---------------------------------------------------------------------------
# 单元：location 感知段首审计（2026-12-17 故事板3 分镜3「人物跑到场景外」防复发）
# startScene 上提到 location 后，场景切换后的首镜被写成纯增量时 3D 预览
# 没有房间基座——段首审计必须与读侧 location_segment_starts 同口径强制自建。
# ---------------------------------------------------------------------------

def _parsed_with_located_codes(*pairs):
    """pairs: (location_id, code)。shots 带 location_id（_shot_location_key 口径）。"""
    return {
        "characters": [], "locations": [], "props": [],
        "spatial_world": {"space_units": []},
        "shot_groups": [{"shots": [
            {"shot_id": f"s{13 + index:03d}", "location_id": loc,
             "three_scene_code": code}
            for index, (loc, code) in enumerate(pairs)
        ]}],
    }


def test_location_switch_mid_segment_forces_scene_build():
    """段内 location 变更（3→4）的下一镜按空间序列首镜判：纯增量 → error。"""
    parsed = _parsed_with_located_codes((3, GOOD_HEAD_CODE), (4, BROKEN_HEAD_CODE))
    errors = _audit_segment_three_code_chain(parsed, _quality_ctx())
    assert [item["code"] for item in errors] == ["three_code_scene_build_missing"]
    assert errors[0]["shot_ref"] == "s014"


def test_cross_segment_switch_with_seed_forces_scene_build():
    """播种（上一段尾镜有代码）+ 跨段 location 切换（3→4）：段首仍强制自建。"""
    parsed = _parsed_with_located_codes((4, BROKEN_HEAD_CODE))
    ctx = _quality_ctx(
        previous_three_scene_code="moveActor('程野', 0, 0, {facing: 90});",
        previous_location_key="3",
    )
    errors = _audit_segment_three_code_chain(parsed, ctx)
    assert [item["code"] for item in errors] == ["three_code_scene_build_missing"]
    assert errors[0]["shot_ref"] == "s013"


def test_same_location_with_seed_allows_delta():
    """播种 + 与上一段尾镜同场景连续（int location_id vs str 键归一）：
    增量段首放行，与既有播种语义零回归。"""
    parsed = _parsed_with_located_codes((4, BROKEN_HEAD_CODE))
    ctx = _quality_ctx(
        previous_three_scene_code="moveActor('程野', 0, 0, {facing: 90});",
        previous_location_key="4",
    )
    assert _audit_segment_three_code_chain(parsed, ctx) == []


def test_unknown_previous_location_fails_open():
    """播种但 previous_location_key 缺失（运行时交接未提供）：fail-open 允许增量。"""
    parsed = _parsed_with_located_codes((4, BROKEN_HEAD_CODE))
    ctx = _quality_ctx(previous_three_scene_code="moveActor('程野', 0, 0, {facing: 90});")
    assert _audit_segment_three_code_chain(parsed, ctx) == []


def test_located_compliant_chain_passes():
    """location 变更但段首合规（startScene+loadEnv 自建）：零误报。"""
    parsed = _parsed_with_located_codes((3, GOOD_HEAD_CODE), (4, GOOD_HEAD_CODE))
    assert _audit_segment_three_code_chain(parsed, _quality_ctx()) == []
