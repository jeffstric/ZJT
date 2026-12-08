"""批次调度器与用户会话的单元测试（services/storyboard_agent_cli_service.py）。

背景（2026-12-06 批次 2903）：批次 job 行存有创建那一刻的 auth_token 快照，调度器
每次提交都复用它。系统是单会话语义（重新登录/登出/改密/禁用都会删旧 token），批次
排队 23 分钟期间用户重新登录，轮到它时快照已失效，首个请求即 401，整批 7 项被判死，
且界面上只显示「补全中」、再点按钮得到一个被静默吞掉的 409。

验证点：
1. 提交凭证取归属用户的当前会话 token，不再使用快照（非 quality / 视频批次 /
   quality 宫格三条提交链）；
2. 无有效会话时批次原地等待：不提交、不判死，job 与 item 落等待标记供界面展示，
   且不重复写库；等待期间已提交项照常对账，运行超时不含等待时长；
3. 会话恢复后清标记、累计等待时长，并在同一轮直接续跑；
4. 等待超过上限 / 账号被禁用才失败收口；
5. 等待中的批次不占调度名额：单列扫描、与可推进批次按 id 去重、同用户只解析一次；
6. 状态接口与 409 载荷给出排队态（queued / waiting_session / running）与排队位次。
"""
import logging
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from config.constant import StoryboardAutoGenerateConstants as C

SNAPSHOT_TOKEN = "snapshot-token"
FRESH_TOKEN = "fresh-token"


@pytest.fixture()
def batch_store(monkeypatch):
    """内存版批次模型 + 可编程的会话解析。

    job/item 的替身 update 是整体替换语义（真实列是 JSON_MERGE_PATCH 局部合并），
    正好用来保证被测代码的进程内镜像不依赖「写库后原地合并」。
    """
    from services import storyboard_agent_cli_service as svc

    store = SimpleNamespace(
        jobs={}, items={}, job_updates=[], item_updates=[],
        active_rows=[], waiting_rows=[], count_active_before=0, resolve_calls=[],
    )

    class FakeJobModel:
        @staticmethod
        def get_by_id(record_id):
            return store.jobs.get(int(record_id))

        @staticmethod
        def list_active(limit=10):
            store.active_limit = limit
            return list(store.active_rows)[:limit]

        @staticmethod
        def list_session_waiting(limit=50):
            store.waiting_limit = limit
            return list(store.waiting_rows)[:limit]

        @staticmethod
        def list_active_by_storyboard(storyboard_id, asset_type=None, limit=20):
            rows = [*store.waiting_rows, *store.active_rows]
            return [
                job for job in rows
                if int(job["storyboard_id"]) == int(storyboard_id)
                and (not asset_type or job.get("asset_type") == asset_type)
            ][:limit]

        @staticmethod
        def count_active_before(job_id):
            store.counted_job = int(job_id)
            return store.count_active_before

        @staticmethod
        def update(record_id, **kwargs):
            store.job_updates.append((int(record_id), kwargs))
            store.jobs[int(record_id)].update(kwargs)
            return 1

    class FakeItemModel:
        @staticmethod
        def list_by_job(job_id):
            return [item for item in store.items.values() if int(item["job_id"]) == int(job_id)]

        @staticmethod
        def update(record_id, **kwargs):
            store.item_updates.append((int(record_id), kwargs))
            store.items[int(record_id)].update(kwargs)
            return 1

    monkeypatch.setattr(svc, "StoryboardImageBatchJobModel", FakeJobModel)
    monkeypatch.setattr(svc, "StoryboardImageBatchItemModel", FakeItemModel)
    store.svc = svc
    store.service = svc.StoryboardAgentCliService(submitter=SimpleNamespace())
    return store


def _add_job(store, job_id=88, user_id=7, **fields):
    job = {
        "id": job_id,
        "storyboard_id": 22,
        "user_id": user_id,
        "auth_token": SNAPSHOT_TOKEN,
        "asset_type": "first_frame",
        "sequence_mode": "balanced",
        "mode": "auto",
        "prompt": None,
        "source_image": None,
        "ratio": "16:9",
        "image_size": None,
        "count": 1,
        "stop_on_error": 0,
        "status": C.BATCH_JOB_STATUS_RUNNING,
        "extra_json": {},
    }
    job.update(fields)
    store.jobs[job_id] = job
    return job


def _add_item(store, item_id, job_id=88, scene_id=101, status=C.BATCH_ITEM_STATUS_PENDING, **fields):
    item = {
        "id": item_id,
        "job_id": job_id,
        "scene_id": scene_id,
        "status": status,
        "order_index": 1,
        "dependency_item_id": None,
        "error_code": None,
        "error_message": None,
        "extra_json": {},
    }
    item.update(fields)
    store.items[item_id] = item
    return item


@pytest.fixture()
def session(monkeypatch, batch_store):
    """session.state = 'ok' | 'waiting' | 'forbidden'，解析调用记在 batch_store.resolve_calls。"""
    svc = batch_store.svc
    knob = SimpleNamespace(state=C.SESSION_STATE_OK, token=FRESH_TOKEN)

    def fake_resolve(user_id):
        batch_store.resolve_calls.append(user_id)
        ok = knob.state == C.SESSION_STATE_OK
        return svc.BackgroundSession(knob.state, knob.token if ok else None)

    monkeypatch.setattr(svc, "resolve_background_session", fake_resolve)
    return knob


def _capture_generate(store, monkeypatch, name="generate_image", result=None):
    calls = []
    # 不带 asset_id：避免后续对账去查真实资产表
    payload = result or {"project_ids": [702], "asset_ids": [], "selected_asset_id": None}
    monkeypatch.setattr(
        store.service, name,
        lambda **kwargs: (calls.append(kwargs), payload)[1],
    )
    return calls


def _extra_updates(store, job_id=88):
    return [kwargs for record_id, kwargs in store.job_updates if record_id == job_id and "extra_json" in kwargs]


# ---------------------------------------------------------------------------
# 1. 提交凭证取当前会话，不再使用快照
# ---------------------------------------------------------------------------

def test_submit_uses_current_session_token_instead_of_snapshot(batch_store, session, monkeypatch):
    job = _add_job(batch_store)
    _add_item(batch_store, 1)
    _add_item(batch_store, 2, scene_id=102)
    calls = _capture_generate(batch_store, monkeypatch)

    result = batch_store.service._process_one_image_batch_job(job)

    assert result["submitted_count"] == 2
    assert [call["auth_token"] for call in calls] == [FRESH_TOKEN, FRESH_TOKEN]
    # 快照列原样保留，只作为兜底，不被改写
    assert job["auth_token"] == SNAPSHOT_TOKEN


def test_video_batch_uses_current_session_token(batch_store, session, monkeypatch):
    job = _add_job(batch_store, asset_type="video", sequence_mode="speed",
                   extra_json={"generation_snapshots": {}, "task_type": None})
    _add_item(batch_store, 1)
    calls = _capture_generate(
        batch_store, monkeypatch, name="generate_video",
        result={"project_ids": [802], "asset_ids": [], "selected_asset_id": None},
    )

    result = batch_store.service._process_one_image_batch_job(job)

    assert result["submitted_count"] == 1
    assert calls[0]["auth_token"] == FRESH_TOKEN


def test_grid_fallback_resubmit_uses_current_session_token(batch_store, session, monkeypatch):
    """事故链路：宫格失败 → 降级单图直出，历史上这一步复用快照被 401 打回。"""
    job = _add_job(
        batch_store, sequence_mode="quality", stop_on_error=1,
        extra_json={"generation_snapshots": {"image.image_edit": {"task_id": 26}}},
    )
    _add_item(
        batch_store, 1, status=C.BATCH_ITEM_STATUS_FAILED,
        error_code=C.ERROR_GRID_FIRST_FRAME_FAILED, error_message="宫格生图失败",
        extra_json={
            "generation_snapshots": {"image.image_edit": {"task_id": 26}},
            "previous_group_reference_url": "https://cdn.test/prev.png",
        },
    )
    calls = _capture_generate(batch_store, monkeypatch)

    class FakeGridService:
        def __init__(self, counts_updater=None):
            pass

        def process_job(self, job_arg):
            return {"submitted_count": 0, "updated_counts": False}

    monkeypatch.setattr(batch_store.svc, "StoryboardFirstFrameGridService", FakeGridService)

    batch_store.service._process_one_image_batch_job(job)

    assert len(calls) == 1
    assert calls[0]["auth_token"] == FRESH_TOKEN
    assert calls[0]["mode"] == "image_edit"


def test_quality_grid_service_reads_bound_session_token(batch_store, session, monkeypatch):
    """quality 宫格提交经 job dict 取凭证：调度器须先把当前会话 token 挂到 job 上。"""
    job = _add_job(batch_store, sequence_mode="quality")
    _add_item(batch_store, 1)
    seen = []

    class FakeGridService:
        def __init__(self, counts_updater=None):
            pass

        def process_job(self, job_arg):
            from services.background_session_service import job_session_token
            seen.append(job_session_token(job_arg))
            return {"submitted_count": 0, "updated_counts": False}

    monkeypatch.setattr(batch_store.svc, "StoryboardFirstFrameGridService", FakeGridService)

    batch_store.service._process_one_image_batch_job(job)

    assert seen == [FRESH_TOKEN]


# ---------------------------------------------------------------------------
# 2. 无有效会话：原地等待
# ---------------------------------------------------------------------------

def test_waiting_session_holds_batch_without_failing(batch_store, session, monkeypatch):
    session.state = C.SESSION_STATE_WAITING
    job = _add_job(batch_store)
    item = _add_item(batch_store, 1)
    _add_item(batch_store, 2, scene_id=102)
    calls = _capture_generate(batch_store, monkeypatch)

    result = batch_store.service._process_one_image_batch_job(job)

    assert result["submitted_count"] == 0
    assert calls == []                              # 不提交
    assert item["status"] == C.BATCH_ITEM_STATUS_PENDING   # 不判死
    assert item["error_code"] is None
    assert job["extra_json"]["session_waiting"] == 1
    assert job["extra_json"]["session_waiting_since"]
    assert item["extra_json"]["waiting"] == "user_session"
    # 首次拿到调度名额的标记照常落下：等待态不再是「排队中」
    assert job["extra_json"]["scheduled_at"]
    # 批次仍算活跃，计数照常汇总
    assert job["status"] == C.BATCH_JOB_STATUS_RUNNING


def test_waiting_session_waits_once_and_does_not_rewrite_each_tick(batch_store, session, monkeypatch):
    session.state = C.SESSION_STATE_WAITING
    job = _add_job(batch_store)
    _add_item(batch_store, 1)
    _add_item(batch_store, 2)
    _capture_generate(batch_store, monkeypatch)

    batch_store.service._process_one_image_batch_job(job)
    first_tick_item_writes = [
        record_id for record_id, kwargs in batch_store.item_updates if "extra_json" in kwargs
    ]
    batch_store.service._process_one_image_batch_job(job)

    # 等待标记只在进入等待时写一次：之后每轮不重复写 job / item
    waiting_job_writes = [
        kwargs for kwargs in _extra_updates(batch_store)
        if kwargs.get("extra_json", {}).get("session_waiting") == 1
    ]
    assert len(waiting_job_writes) == 1
    second_tick_item_writes = [
        record_id for record_id, kwargs in batch_store.item_updates[len(first_tick_item_writes):]
        if "extra_json" in kwargs
    ]
    assert second_tick_item_writes == []


def test_quality_batch_waiting_session_does_not_reach_grid_service(batch_store, session, monkeypatch):
    session.state = C.SESSION_STATE_WAITING
    job = _add_job(batch_store, sequence_mode="quality")
    _add_item(batch_store, 1)
    grid_calls = []

    class FakeGridService:
        def __init__(self, counts_updater=None):
            pass

        def process_job(self, job_arg):
            grid_calls.append(job_arg)
            return {"submitted_count": 0, "updated_counts": False}

    monkeypatch.setattr(batch_store.svc, "StoryboardFirstFrameGridService", FakeGridService)

    batch_store.service._process_one_image_batch_job(job)

    assert grid_calls == []
    assert job["extra_json"]["session_waiting"] == 1


def test_running_timeout_excludes_session_wait_time(batch_store, session, monkeypatch):
    """已提交项在等待会话期间不计时：实际运行 20 分钟不能被 2 小时超时误杀。"""
    session.state = C.SESSION_STATE_WAITING
    waited = timedelta(hours=2, minutes=40)
    job = _add_job(batch_store, extra_json={
        "session_waiting": 1,
        "session_waiting_since": (datetime.now() - waited).isoformat(timespec="seconds"),
    })
    # update_at 距今 3 小时，扣掉 2 小时 40 分的会话等待后只运行了 20 分钟
    item = _add_item(
        batch_store, 1, status=C.BATCH_ITEM_STATUS_RUNNING,
        update_at=(datetime.now() - timedelta(hours=3)).isoformat(),
    )
    _capture_generate(batch_store, monkeypatch)

    batch_store.service._process_one_image_batch_job(job)

    assert item["status"] == C.BATCH_ITEM_STATUS_RUNNING
    assert item["error_code"] is None


def test_running_timeout_still_applies_without_session_wait(batch_store, session, monkeypatch):
    """对照：没有会话等待时，陈旧的 RUNNING 项照旧被 2 小时超时收口。"""
    job = _add_job(batch_store)
    item = _add_item(
        batch_store, 1, status=C.BATCH_ITEM_STATUS_RUNNING,
        update_at=(datetime.now() - timedelta(hours=3)).isoformat(),
    )
    _capture_generate(batch_store, monkeypatch)

    batch_store.service._process_one_image_batch_job(job)

    assert item["status"] == C.BATCH_ITEM_STATUS_FAILED
    assert item["error_code"] == C.ERROR_BATCH_ITEM_RUNNING_TIMEOUT


# ---------------------------------------------------------------------------
# 3. 会话恢复
# ---------------------------------------------------------------------------

def test_session_recovery_clears_wait_marks_and_resumes_in_same_tick(batch_store, session, monkeypatch):
    waited = timedelta(minutes=10)
    job = _add_job(batch_store, extra_json={
        "session_waiting": 1,
        "session_waiting_since": (datetime.now() - waited).isoformat(timespec="seconds"),
        "session_waited_seconds": 120,       # 之前已累计等待 2 分钟
        "scheduled_at": "2026-12-06T15:36:30",
    })
    item = _add_item(batch_store, 1, extra_json={"waiting": "user_session"})
    calls = _capture_generate(batch_store, monkeypatch)

    result = batch_store.service._process_one_image_batch_job(job)

    assert result["submitted_count"] == 1                 # 同一轮直接续跑
    assert calls[0]["auth_token"] == FRESH_TOKEN
    extra = job["extra_json"]
    assert "session_waiting" not in extra
    assert "session_waiting_since" not in extra
    assert extra["session_waited_seconds"] >= 120 + waited.total_seconds()
    assert item["extra_json"]["waiting"] == ""
    assert item["status"] == C.BATCH_ITEM_STATUS_RUNNING
    # 其他键不受影响
    assert extra["scheduled_at"] == "2026-12-06T15:36:30"


def test_recovery_without_prior_wait_is_a_noop(batch_store, session, monkeypatch):
    job = _add_job(batch_store, extra_json={"scheduled_at": "2026-12-06T15:36:30"})
    _add_item(batch_store, 1, extra_json={"waiting": "location_grid_reference"})
    _capture_generate(batch_store, monkeypatch)

    batch_store.service._process_one_image_batch_job(job)

    assert _extra_updates(batch_store) == []            # 未等待过：不写 job extra
    assert job["extra_json"] == {"scheduled_at": "2026-12-06T15:36:30"}


# ---------------------------------------------------------------------------
# 4. 超时 / 禁用：失败收口
# ---------------------------------------------------------------------------

def test_waiting_past_timeout_fails_open_items_and_settles_job(batch_store, session, monkeypatch):
    session.state = C.SESSION_STATE_WAITING
    job = _add_job(batch_store, extra_json={
        "session_waiting": 1,
        # 刚超过 24 小时上限
        "session_waiting_since": (datetime.now() - timedelta(hours=24, minutes=5)).isoformat(timespec="seconds"),
    })
    pending = _add_item(batch_store, 1)
    running = _add_item(batch_store, 2, scene_id=102, status=C.BATCH_ITEM_STATUS_RUNNING)
    done = _add_item(batch_store, 3, scene_id=103, status=C.BATCH_ITEM_STATUS_COMPLETED)
    calls = _capture_generate(batch_store, monkeypatch)

    batch_store.service._process_one_image_batch_job(job)

    assert calls == []
    for item in (pending, running):
        assert item["status"] == C.BATCH_ITEM_STATUS_FAILED
        assert item["error_code"] == C.ERROR_SESSION_WAIT_TIMEOUT
        assert "24 小时" in item["error_message"]
        assert item["extra_json"]["waiting"] == ""
    assert done["status"] == C.BATCH_ITEM_STATUS_COMPLETED       # 已完成的不动
    assert "session_waiting" not in job["extra_json"]            # 等待标记清除
    assert job["status"] == C.BATCH_JOB_STATUS_PARTIAL            # 进入终态
    assert (job["completed_count"], job["failed_count"]) == (1, 2)


def test_waiting_within_timeout_keeps_waiting(batch_store, session, monkeypatch):
    session.state = C.SESSION_STATE_WAITING
    job = _add_job(batch_store, extra_json={
        "session_waiting": 1,
        "session_waiting_since": (datetime.now() - timedelta(hours=23, minutes=59)).isoformat(timespec="seconds"),
    })
    item = _add_item(batch_store, 1)
    _capture_generate(batch_store, monkeypatch)

    batch_store.service._process_one_image_batch_job(job)

    assert item["status"] == C.BATCH_ITEM_STATUS_PENDING
    assert job["extra_json"]["session_waiting"] == 1


def test_disabled_user_fails_open_items(batch_store, session, monkeypatch):
    session.state = C.SESSION_STATE_FORBIDDEN
    job = _add_job(batch_store)
    pending = _add_item(batch_store, 1)
    running = _add_item(batch_store, 2, scene_id=102, status=C.BATCH_ITEM_STATUS_RUNNING)
    calls = _capture_generate(batch_store, monkeypatch)

    batch_store.service._process_one_image_batch_job(job)

    assert calls == []
    for item in (pending, running):
        assert item["status"] == C.BATCH_ITEM_STATUS_FAILED
        assert item["error_code"] == C.ERROR_USER_UNAVAILABLE
    assert job["status"] == C.BATCH_JOB_STATUS_FAILED


def test_disabled_user_fails_even_when_job_was_waiting(batch_store, session, monkeypatch):
    """等待中账号被禁用：立即失败，不再继续等到 24 小时。"""
    session.state = C.SESSION_STATE_FORBIDDEN
    job = _add_job(batch_store, extra_json={
        "session_waiting": 1,
        "session_waiting_since": (datetime.now() - timedelta(minutes=5)).isoformat(timespec="seconds"),
    })
    item = _add_item(batch_store, 1)
    _capture_generate(batch_store, monkeypatch)

    batch_store.service._process_one_image_batch_job(job)

    assert item["error_code"] == C.ERROR_USER_UNAVAILABLE
    assert "session_waiting" not in job["extra_json"]


# ---------------------------------------------------------------------------
# 5. 等待中的批次不占调度名额
# ---------------------------------------------------------------------------

def test_process_jobs_scans_waiting_batches_separately_and_dedupes(batch_store, session, monkeypatch):
    waiting = _add_job(batch_store, job_id=87, user_id=7)
    active = _add_job(batch_store, job_id=90, user_id=7)
    _add_item(batch_store, 1, job_id=87)
    _add_item(batch_store, 2, job_id=90)
    # 两次查询之间状态翻转：87 同时出现在两个列表里，只能被处理一次
    batch_store.waiting_rows = [waiting]
    batch_store.active_rows = [waiting, active]
    monkeypatch.setattr(batch_store.svc, "get_dynamic_config_value", lambda *a, **k: 30)
    _capture_generate(batch_store, monkeypatch)

    result = batch_store.service.process_image_batch_jobs()

    assert result == {"success": True, "processed_count": 2, "submitted_count": 2}
    # 等待批次用独立上限读取，不挤占 BATCH_SCHEDULER_JOB_LIMIT 名额
    assert batch_store.waiting_limit == C.SESSION_WAITING_SCAN_LIMIT
    assert batch_store.active_limit == 30
    # 两个批次同属一个用户：单轮只解析一次会话
    assert batch_store.resolve_calls == [7]
    assert [item["status"] for item in batch_store.items.values()] == [1, 1]


def test_waiting_batch_recovers_via_dedicated_scan_and_submits(batch_store, session, monkeypatch):
    """被挪出主队列的等待批次靠独立扫描回到调度：恢复后当轮即提交。"""
    job = _add_job(batch_store, extra_json={
        "session_waiting": 1,
        "session_waiting_since": (datetime.now() - timedelta(minutes=3)).isoformat(timespec="seconds"),
    })
    item = _add_item(batch_store, 1)
    batch_store.waiting_rows = [job]
    batch_store.active_rows = []                       # 主查询里没有它
    calls = _capture_generate(batch_store, monkeypatch)

    result = batch_store.service.process_image_batch_jobs()

    assert result["submitted_count"] == 1
    assert calls[0]["auth_token"] == FRESH_TOKEN
    assert "session_waiting" not in job["extra_json"]
    assert item["status"] == C.BATCH_ITEM_STATUS_RUNNING


def test_process_jobs_with_explicit_job_id_resolves_session_too(batch_store, session, monkeypatch):
    job = _add_job(batch_store)
    _add_item(batch_store, 1)
    calls = _capture_generate(batch_store, monkeypatch)

    result = batch_store.service.process_image_batch_jobs(job_id=88)

    assert result["submitted_count"] == 1
    assert calls[0]["auth_token"] == FRESH_TOKEN


# ---------------------------------------------------------------------------
# 6. 排队态与位次
# ---------------------------------------------------------------------------

def _status(store, job_id=88, user_id=7):
    return store.service.storyboard_image_batch_status(job_id=job_id, user_id=user_id)


def test_status_reports_queued_with_position_before_first_tick(batch_store, session):
    """批次创建即 running：未拿到调度名额时必须报 queued，而不是让界面显示「生成中」。"""
    job = _add_job(batch_store)
    _add_item(batch_store, 1)
    _add_item(batch_store, 2)
    batch_store.count_active_before = 27

    status = _status(batch_store)

    assert status["status"] == "running"                # 对外 status 取值不变
    assert status["queue_state"] == C.QUEUE_STATE_QUEUED
    assert status["queue_ahead"] == 27
    assert batch_store.counted_job == 88
    assert status["scheduled_at"] is None


def test_status_reports_running_once_scheduled(batch_store, session):
    job = _add_job(batch_store, extra_json={"scheduled_at": "2026-12-06T15:59:26"})
    _add_item(batch_store, 1)
    batch_store.count_active_before = 27               # 不应被查询

    status = _status(batch_store)

    assert status["queue_state"] == C.QUEUE_STATE_RUNNING
    assert status["queue_ahead"] is None
    assert status["scheduled_at"] == "2026-12-06T15:59:26"
    assert not hasattr(batch_store, "counted_job")


def test_status_treats_legacy_batch_with_progress_as_started(batch_store, session):
    """scheduled_at 上线前创建的存量批次：已有运行/完成项即视为已开始。"""
    job = _add_job(batch_store)
    _add_item(batch_store, 1, status=C.BATCH_ITEM_STATUS_RUNNING)
    batch_store.count_active_before = 9

    assert _status(batch_store)["queue_state"] == C.QUEUE_STATE_RUNNING


def test_status_reports_waiting_session(batch_store, session):
    job = _add_job(batch_store, extra_json={
        "session_waiting": 1,
        "session_waiting_since": "2026-12-06T15:40:00",
        "scheduled_at": "2026-12-06T15:36:30",
    })
    _add_item(batch_store, 1, extra_json={"waiting": "user_session"})

    status = _status(batch_store)

    assert status["queue_state"] == C.QUEUE_STATE_WAITING_SESSION
    assert status["queue_ahead"] is None
    assert status["items"][0]["waiting"] == "user_session"


def test_status_passes_terminal_state_through(batch_store, session):
    job = _add_job(batch_store, status=C.BATCH_JOB_STATUS_FAILED)
    _add_item(batch_store, 1, status=C.BATCH_ITEM_STATUS_FAILED, error_code="grid_fallback_submit_failed")

    status = _status(batch_store)

    assert status["queue_state"] == "failed"
    assert status["queue_ahead"] is None


def test_active_batch_conflict_payload_carries_queue_state(batch_store, session):
    """409 载荷带上排队态：前端据此提示「已有任务排队中（前面还有 N 个）」。"""
    job = _add_job(batch_store, extra_json={"idempotency_key": "other-key"})
    batch_store.active_rows = [job]
    batch_store.count_active_before = 12

    with pytest.raises(batch_store.svc.StoryboardCliError) as exc_info:
        batch_store.service._active_image_batch_status_for_request(
            storyboard_id=22, asset_type="first_frame", idempotency_key="my-key",
        )

    payload = exc_info.value.payload
    assert exc_info.value.error_code == "active_batch_exists"
    assert payload["active_batch_id"] == 88
    assert payload["active_status"] == "running"
    assert payload["active_queue_state"] == C.QUEUE_STATE_QUEUED
    assert payload["active_queue_ahead"] == 12


def test_first_tick_persists_scheduled_at_with_status_update(batch_store, session, monkeypatch):
    job = _add_job(batch_store, extra_json={"idempotency_key": "k", "generation_snapshots": {"image.image_edit": {}}})
    _add_item(batch_store, 1)
    _capture_generate(batch_store, monkeypatch)

    batch_store.service._process_one_image_batch_job(job)

    assert job["extra_json"]["scheduled_at"]
    # 局部合并：既有键不丢（替身是整体替换，靠进程内镜像兜住）
    assert job["extra_json"]["idempotency_key"] == "k"
    assert "image.image_edit" in job["extra_json"]["generation_snapshots"]

    batch_store.service._process_one_image_batch_job(job)
    # scheduled_at 只在首次拿到调度名额时写一次
    scheduled_writes = [kwargs for kwargs in _extra_updates(batch_store) if "scheduled_at" in kwargs.get("extra_json", {})]
    assert len(scheduled_writes) == 1


def test_wait_and_recovery_log_once_per_transition(batch_store, session, monkeypatch, caplog):
    session.state = C.SESSION_STATE_WAITING
    job = _add_job(batch_store)
    _add_item(batch_store, 1)
    _capture_generate(batch_store, monkeypatch)

    # 恢复日志是 INFO 级，进入等待是 WARNING 级
    with caplog.at_level(logging.INFO):
        batch_store.service._process_one_image_batch_job(job)
        batch_store.service._process_one_image_batch_job(job)
        session.state = C.SESSION_STATE_OK
        batch_store.service._process_one_image_batch_job(job)

    entered = [rec for rec in caplog.records if "批次原地等待" in rec.getMessage()]
    recovered = [rec for rec in caplog.records if "会话已恢复" in rec.getMessage()]
    assert len(entered) == 1
    assert len(recovered) == 1
