import json
from contextlib import contextmanager

import pytest

from model import script_split_segment
from model.script_split_segment import ScriptSplitSegment, ScriptSplitSegmentModel


def test_replace_all_rejects_empty_segments_before_database_access():
    with pytest.raises(ValueError, match="segments must not be empty"):
        ScriptSplitSegmentModel.replace_all(2, [])


def test_save_failure_can_checkpoint_latest_complete_candidate(monkeypatch):
    calls = []
    monkeypatch.setattr(
        script_split_segment,
        "execute_update",
        lambda sql, params: calls.append((sql, params)),
    )
    monkeypatch.setattr(
        script_split_segment,
        "execute_query",
        lambda sql, params, fetch_one=True: {"validation_errors": None},
    )
    parsed = {"characters": [], "shot_groups": [{"shots": []}]}

    ScriptSplitSegmentModel.save_failure(
        7,
        1,
        [{"code": "QC_REJECTED", "message": "需要修复"}],
        parsed_result=parsed,
    )

    sql, params = calls[0]
    assert "parsed_result_json = %s" in sql
    assert json.dumps(parsed, ensure_ascii=False) in params


def test_save_failure_preserves_space_review_done_marker(monkeypatch):
    """回看 done 标记不被 QC/硬校验失败的新错误列表冲掉（2026-12-09 修复）。

    回归背景：save_post_processing_checkpoint 落 done 标记后，角色硬校验/
    场景结构/QC 失败走 save_failure 整体替换 validation_errors——标记丢失，
    恢复时重新 parse + 重新触发回看，二次付费 LLM 回看。
    """
    calls = []
    monkeypatch.setattr(
        script_split_segment,
        "execute_update",
        lambda sql, params: calls.append((sql, params)),
    )
    done_marker = {
        "code": "space_review_done", "severity": "info",
        "message": "3D 空间回看补丁已落库", "_space_review_done": 1,
    }
    monkeypatch.setattr(
        script_split_segment,
        "execute_query",
        lambda sql, params, fetch_one=True: {
            "validation_errors": json.dumps(
                [done_marker, {"code": "space_review_pending", "_space_review": 1}]),
        },
    )

    ScriptSplitSegmentModel.save_failure(
        7, 2, [{"code": "QC_REJECTED", "message": "需要修复"}],
    )

    _sql, params = calls[0]
    saved = json.loads(params[1])
    codes = [error.get("code") for error in saved]
    # done 标记保留（恢复时凭它跳过回看直接续跑 QC）
    assert "space_review_done" in codes and "QC_REJECTED" in codes
    # pending 标记不保留：回看未跑过时由 should_schedule_space_review 重新判定
    assert "space_review_pending" not in codes


def test_save_failure_preserves_actor_fill_done_marker(monkeypatch):
    """角色定向补写 done 标记同样不被后续失败的新错误列表冲掉。

    与回看 done 同理：补写落 done 后若角色硬校验/场景结构/QC 失败走
    save_failure，标记丢失会让恢复时重新触发一次付费补写。
    """
    calls = []
    monkeypatch.setattr(
        script_split_segment,
        "execute_update",
        lambda sql, params: calls.append((sql, params)),
    )
    fill_marker = {
        "code": "space_actor_fill_done", "severity": "info",
        "message": "3D 角色定向补写已落库", "_space_actor_fill_done": 1,
    }
    review_marker = {
        "code": "space_review_done", "severity": "info",
        "message": "3D 空间回看补丁已落库", "_space_review_done": 1,
    }
    monkeypatch.setattr(
        script_split_segment,
        "execute_query",
        lambda sql, params, fetch_one=True: {
            "validation_errors": json.dumps([fill_marker, review_marker]),
        },
    )

    ScriptSplitSegmentModel.save_failure(
        7, 2, [{"code": "QC_REJECTED", "message": "需要修复"}],
    )

    _sql, params = calls[0]
    saved = json.loads(params[1])
    codes = [error.get("code") for error in saved]
    assert codes == ["QC_REJECTED", "space_actor_fill_done", "space_review_done"]


def test_save_failure_without_existing_marker_keeps_errors_untouched(monkeypatch):
    """旧行无 done 标记时行为与修复前一致（原样写入，不附加任何东西）。"""
    calls = []
    monkeypatch.setattr(
        script_split_segment,
        "execute_update",
        lambda sql, params: calls.append((sql, params)),
    )
    monkeypatch.setattr(
        script_split_segment,
        "execute_query",
        lambda sql, params, fetch_one=True: {"validation_errors": None},
    )
    errors = [{"code": "QC_REJECTED", "message": "需要修复"}]

    ScriptSplitSegmentModel.save_failure(7, 3, errors)

    _sql, params = calls[0]
    assert json.loads(params[1]) == errors


def test_save_success_can_preserve_forced_accept_errors(monkeypatch):
    calls = []
    monkeypatch.setattr(
        script_split_segment,
        "execute_update",
        lambda sql, params: calls.append((sql, params)),
    )
    errors = [{
        "code": "QC_REJECTED",
        "message": "达到质检上限后采用最后候选",
        "_forced_accept": True,
    }]

    ScriptSplitSegmentModel.save_success(
        7,
        1,
        {"shot_groups": []},
        {},
        validation_errors=errors,
    )

    sql, params = calls[0]
    assert "validation_errors = %s" in sql
    assert json.dumps(errors, ensure_ascii=False) in params


def test_reset_retry_budget_preserves_feedback_and_resets_internal_counters(monkeypatch):
    calls = []
    segment = ScriptSplitSegment(
        task_id=15,
        segment_index=1,
        status="generating",
        attempt_count=2,
        validation_errors=[{
            "code": "TOO_MANY_EMPTY_DIALOGUE_SHOTS",
            "message": "旧规则错误",
            "_qc_round": 2,
            "_call_failure_count": 1,
        }],
        parsed_result_json={"shot_groups": []},
    )
    monkeypatch.setattr(
        ScriptSplitSegmentModel,
        "get_all_uncompleted",
        lambda _task_id: [segment],
    )
    monkeypatch.setattr(
        script_split_segment,
        "execute_update",
        lambda sql, params: calls.append((sql, params)),
    )

    stats = ScriptSplitSegmentModel.reset_retry_budget(15)

    assert stats == {"reset": 1, "preserved": 0}
    sql, params = calls[0]
    assert "status = %s" in sql
    assert "validation_errors = %s" in sql
    assert "attempt_count" not in sql
    # resume 后写回 pending，供效果模式依赖调度再次选中
    assert params[0] == "pending"
    reset_errors = json.loads(params[1])
    assert reset_errors[0]["code"] == "TOO_MANY_EMPTY_DIALOGUE_SHOTS"
    assert reset_errors[0]["_qc_round"] == 0
    assert reset_errors[0]["_call_failure_count"] == 0
    assert reset_errors[0]["_stale_recovery_count"] == 0


def _exhausted_segment(index, **overrides):
    """并行耗尽的段：3 次调用失败且无候选（欠费熔断等外部故障的典型检查点）。"""
    fields = dict(
        task_id=15,
        segment_index=index,
        status="failed",
        attempt_count=3,
        validation_errors=[{
            "code": "segment_call_failed",
            "message": "算力不足",
            "_qc_round": 0,
            "_call_failure_count": 3,
            "_character_hard_round": 0,
        }, {
            "code": "segment_interrupted",
            "severity": "warning",
            "message": "上一次生成被中断",
            "_stale_recovery_count": 2,
        }],
    )
    fields.update(overrides)
    return ScriptSplitSegment(**fields)


def _patch_reset_dependencies(monkeypatch, calls, segments):
    monkeypatch.setattr(
        ScriptSplitSegmentModel,
        "get_all_uncompleted",
        lambda _task_id: segments,
    )
    monkeypatch.setattr(
        script_split_segment,
        "execute_update",
        lambda sql, params: calls.append((sql, params)),
    )


def test_reset_retry_budget_resets_every_uncompleted_segment_without_candidate(monkeypatch):
    """效果模式并行耗尽：段 2、段 5 同时 3 次失败。只重置第一个未完成段时，
    段 5 恢复后零调用直接再次 paused（每点一次继续只推进一段）。
    从未失败的 pending 段没有计数可重置，不写库。"""
    calls = []
    segments = [
        _exhausted_segment(2),
        _exhausted_segment(5),
        _exhausted_segment(6, status="pending", validation_errors=None),
    ]
    _patch_reset_dependencies(monkeypatch, calls, segments)

    stats = ScriptSplitSegmentModel.reset_retry_budget(15)

    assert stats == {"reset": 2, "preserved": 0}
    assert [params[3] for _sql, params in calls] == [2, 5]
    for _sql, params in calls:
        assert params[0] == "pending"
        for error in json.loads(params[1]):
            assert error.get("_call_failure_count", 0) == 0
            assert error.get("_stale_recovery_count", 0) == 0


def test_reset_retry_budget_keeps_candidate_segments_when_budget_preserved(monkeypatch):
    """首个未完成段有候选（preserve_exhausted_budget=True）：有候选段保留周期
    计数供引擎下一 tick 直接强制接纳，无候选段照常重置。"""
    calls = []
    with_candidate = {
        "validation_errors": [{
            "code": "candidate_invalid",
            "_qc_round": 1,
            "_call_failure_count": 3,
        }],
        "parsed_result_json": {"shot_groups": []},
    }
    segments = [
        _exhausted_segment(1, **with_candidate),
        _exhausted_segment(2),
        _exhausted_segment(3, **with_candidate),
    ]
    _patch_reset_dependencies(monkeypatch, calls, segments)

    stats = ScriptSplitSegmentModel.reset_retry_budget(15, preserve_exhausted_budget=True)

    assert stats == {"reset": 1, "preserved": 2}
    assert [params[3] for _sql, params in calls] == [2]


def test_reset_retry_budget_keeps_legacy_rule_for_first_segment_with_candidate(monkeypatch):
    """preserve_exhausted_budget=False：首个未完成段沿用旧规则照常重置，
    其余有候选段保持不动。"""
    calls = []
    segments = [
        _exhausted_segment(1, parsed_result_json={"shot_groups": []}),
        _exhausted_segment(2, parsed_result_json={"shot_groups": []}),
    ]
    _patch_reset_dependencies(monkeypatch, calls, segments)

    stats = ScriptSplitSegmentModel.reset_retry_budget(15)

    assert stats == {"reset": 1, "preserved": 1}
    assert [params[3] for _sql, params in calls] == [1]


def test_release_generating_segments_only_flips_status(monkeypatch):
    """确定性暂停后还原残留 generating：只翻状态，检查点与 attempt_count 不动。"""
    calls = []
    monkeypatch.setattr(
        script_split_segment,
        "execute_update",
        lambda sql, params: calls.append((sql, params)) or 2,
    )

    released = ScriptSplitSegmentModel.release_generating_segments(15)

    assert released == 2
    sql, params = calls[0]
    assert "SET status = %s" in sql
    assert "validation_errors" not in sql
    assert "attempt_count" not in sql
    assert "parsed_result_json" not in sql
    assert params == ("failed", 15, "generating")


@pytest.mark.parametrize("method_name", ["get_all", "get_completed"])
def test_segment_list_queries_explicitly_fetch_all_rows(monkeypatch, method_name):
    calls = []
    row = {
        "task_id": 15,
        "segment_index": 1,
        "segment_id": "seg_0001",
        "status": "completed",
    }

    def fake_execute_query(sql, params=None, fetch_one=False, fetch_all=False):
        calls.append({
            "sql": sql,
            "params": params,
            "fetch_one": fetch_one,
            "fetch_all": fetch_all,
        })
        return [row] if fetch_all else None

    monkeypatch.setattr(script_split_segment, "execute_query", fake_execute_query)

    segments = getattr(ScriptSplitSegmentModel, method_name)(15)

    assert calls[0]["fetch_all"] is True
    assert len(segments) == 1
    assert segments[0].segment_id == "seg_0001"


def test_get_uncompleted_uses_bounded_ordered_batch(monkeypatch):
    calls = []

    def fake_execute_query(sql, params=None, fetch_one=False, fetch_all=False):
        calls.append((sql, params, fetch_one, fetch_all))
        return [{
            "task_id": 15,
            "segment_index": 2,
            "segment_id": "seg_0002",
            "status": "pending",
        }]

    monkeypatch.setattr(script_split_segment, "execute_query", fake_execute_query)

    segments = ScriptSplitSegmentModel.get_uncompleted(15, 3)

    assert "ORDER BY segment_index ASC LIMIT 3" in calls[0][0]
    assert calls[0][3] is True
    assert segments[0].segment_id == "seg_0002"


def test_reclaim_stale_generating_requires_current_lease_and_preserves_checkpoint(monkeypatch):
    executed = []

    class Cursor:
        _mode = ""

        def execute(self, sql, params):
            executed.append((sql, params))
            if "FROM script_split_task" in sql:
                self._mode = "owner"
            elif "FROM script_split_segment" in sql and "FOR UPDATE" in sql:
                self._mode = "segments"
            else:
                self._mode = "update"

        def fetchone(self):
            return {"id": 15} if self._mode == "owner" else None

        def fetchall(self):
            if self._mode != "segments":
                return []
            return [{
                "segment_index": 1,
                "validation_errors": json.dumps([
                    {"code": "QC_REJECTED", "message": "保留的业务反馈"},
                ], ensure_ascii=False),
            }]

    class Connection:
        def cursor(self):
            return Cursor()

    @contextmanager
    def fake_transaction():
        yield Connection()

    monkeypatch.setattr(script_split_segment, "transaction", fake_transaction, raising=False)

    result = ScriptSplitSegmentModel.reclaim_stale_generating(15, "owner-a", 3)

    assert result["lease_owned"] is True
    assert result["reclaimed_count"] == 1
    assert result["exhausted_segment_indexes"] == []
    update_sql, update_params = next(
        (sql, params) for sql, params in executed
        if sql.lstrip().startswith("UPDATE script_split_segment")
    )
    assert "attempt_count" not in update_sql
    assert update_params[0] == "failed"
    errors = json.loads(update_params[1])
    assert errors[0]["code"] == "QC_REJECTED"
    assert errors[-1]["code"] == "segment_interrupted"
    assert errors[-1]["_stale_recovery_count"] == 1


def test_reclaim_stale_generating_refuses_wrong_owner(monkeypatch):
    class Cursor:
        def execute(self, _sql, _params):
            pass

        def fetchone(self):
            return None

    class Connection:
        def cursor(self):
            return Cursor()

    @contextmanager
    def fake_transaction():
        yield Connection()

    monkeypatch.setattr(script_split_segment, "transaction", fake_transaction, raising=False)

    result = ScriptSplitSegmentModel.reclaim_stale_generating(15, "stale-owner", 3)

    assert result == {
        "lease_owned": False,
        "reclaimed_count": 0,
        "exhausted_segment_indexes": [],
    }


def test_reclaim_stale_generating_stops_after_recovery_limit(monkeypatch):
    executed = []

    class Cursor:
        _mode = ""

        def execute(self, sql, params):
            executed.append((sql, params))
            self._mode = "owner" if "FROM script_split_task" in sql else (
                "segments" if "FROM script_split_segment" in sql else "update"
            )

        def fetchone(self):
            return {"id": 15} if self._mode == "owner" else None

        def fetchall(self):
            return [{
                "segment_index": 2,
                "validation_errors": json.dumps([{
                    "code": "segment_interrupted",
                    "_stale_recovery_count": 2,
                }]),
            }] if self._mode == "segments" else []

    class Connection:
        def cursor(self):
            return Cursor()

    @contextmanager
    def fake_transaction():
        yield Connection()

    monkeypatch.setattr(script_split_segment, "transaction", fake_transaction, raising=False)

    result = ScriptSplitSegmentModel.reclaim_stale_generating(15, "owner-a", 3)

    assert result["exhausted_segment_indexes"] == [2]
    update_params = next(
        params for sql, params in executed
        if sql.lstrip().startswith("UPDATE script_split_segment")
    )
    errors = json.loads(update_params[1])
    assert errors[-1]["code"] == "segment_repeatedly_interrupted"
    assert errors[-1]["_stale_recovery_count"] == 3


def test_save_post_processing_checkpoint_does_not_increment_attempt_count(monkeypatch):
    """post-processing 检查点（如 space_review_done）：保存 parsed_result/阶段
    错误、status=failed，但不增加 attempt_count——回看/校对/QC 是一次生成后的
    后处理，不能虚耗 SEGMENT_MAX_RETRIES 重试预算。"""
    calls = []
    monkeypatch.setattr(
        script_split_segment,
        "execute_update",
        lambda sql, params: calls.append((sql, params)),
    )
    parsed = {"shot_groups": [{"shots": [{"three_scene_code": "y: 0.56"}]}]}
    errors = [{
        "code": "space_review_done",
        "severity": "info",
        "_space_review_done": 1,
        "_qc_round": 0,
        "_call_failure_count": 0,
    }]

    ScriptSplitSegmentModel.save_post_processing_checkpoint(
        7,
        1,
        errors,
        parsed_result=parsed,
    )

    sql, params = calls[0]
    assert "attempt_count" not in sql
    assert "parsed_result_json = %s" in sql
    assert params[0] == "failed"
    assert json.dumps(errors, ensure_ascii=False) in params
    assert json.dumps(parsed, ensure_ascii=False) in params


def test_reset_retry_budget_preserves_space_review_done_marker(monkeypatch):
    """用户恢复开启新重试周期时，space_review_done 标记必须保留：
    恢复后下一 tick 仍凭 done 直接续跑校对/QC，不重复付费回看。"""
    calls = []
    segment = ScriptSplitSegment(
        task_id=15,
        segment_index=1,
        status="failed",
        attempt_count=2,
        validation_errors=[{
            "code": "space_review_done",
            "severity": "info",
            "_space_review_done": 1,
            "_qc_round": 0,
            "_call_failure_count": 0,
        }],
        parsed_result_json={"shot_groups": []},
    )
    monkeypatch.setattr(
        ScriptSplitSegmentModel,
        "get_all_uncompleted",
        lambda _task_id: [segment],
    )
    monkeypatch.setattr(
        script_split_segment,
        "execute_update",
        lambda sql, params: calls.append((sql, params)),
    )

    ScriptSplitSegmentModel.reset_retry_budget(15)

    _sql, params = calls[0]
    reset_errors = json.loads(params[1])
    assert reset_errors[0]["code"] == "space_review_done"
    assert reset_errors[0]["_space_review_done"] == 1
    assert reset_errors[0]["_qc_round"] == 0
    assert reset_errors[0]["_call_failure_count"] == 0


def test_reclaim_stale_generating_preserves_space_review_done_marker(monkeypatch):
    """stale 回收只替换 segment_interrupted 诊断，done 标记必须保留：
    崩溃恢复后仍从已补丁 parsed 续跑，不再回看。"""
    executed = []

    class Cursor:
        _mode = ""

        def execute(self, sql, params):
            executed.append((sql, params))
            if "FROM script_split_task" in sql:
                self._mode = "owner"
            elif "FROM script_split_segment" in sql and "FOR UPDATE" in sql:
                self._mode = "segments"
            else:
                self._mode = "update"

        def fetchone(self):
            return {"id": 15} if self._mode == "owner" else None

        def fetchall(self):
            if self._mode != "segments":
                return []
            return [{
                "segment_index": 1,
                "validation_errors": json.dumps([
                    {"code": "space_review_done", "_space_review_done": 1},
                    {"code": "segment_interrupted", "_stale_recovery_count": 1},
                ], ensure_ascii=False),
            }]

    class Connection:
        def cursor(self):
            return Cursor()

    @contextmanager
    def fake_transaction():
        yield Connection()

    monkeypatch.setattr(script_split_segment, "transaction", fake_transaction, raising=False)

    result = ScriptSplitSegmentModel.reclaim_stale_generating(15, "owner-a", 3)

    assert result["reclaimed_count"] == 1
    update_sql, update_params = next(
        (sql, params) for sql, params in executed
        if sql.lstrip().startswith("UPDATE script_split_segment")
    )
    assert "attempt_count" not in update_sql
    errors = json.loads(update_params[1])
    codes = [error["code"] for error in errors]
    assert "space_review_done" in codes
    # 旧的 segment_interrupted 被替换为最新一次回收诊断
    assert codes.count("segment_interrupted") == 1
    assert errors[-1]["_stale_recovery_count"] == 2
