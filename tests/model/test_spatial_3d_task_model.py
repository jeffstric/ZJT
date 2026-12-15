"""Spatial3dTaskModel 租约/幂等契约回归测试（2026-12-15 复核修复）。

覆盖曾丢失的核心契约：
- claim 必须把 running 中间态纳入可领取范围——本服务一 tick 只推进一镜，
  推进完 release_lease 只清租约不改状态，只认 queued 会让多镜任务永久停在
  「running 1/N」；
- claim 必须在事务里用 FOR UPDATE 取候选（并发 tick 双领 = 同一镜重复生成）；
- 租约条件必须显式处理 lease_until IS NULL（release_lease 置空后可回收）；
- update_status 进入终态时清 active_key（同板可再次入队）；
- create_task 带 active_key 入库，撞唯一约束时回查复用已有活跃任务。
"""
from contextlib import contextmanager

from config.constant import SpatialPromptConstants
from model import spatial_3d_task
from model.spatial_3d_task import Spatial3dTask, Spatial3dTaskModel


def _patch_claim_db(monkeypatch, *, candidate, affected=1):
    """接管事务与事务内查询/更新，返回 (statements, updates)。"""
    statements = []
    updates = []

    @contextmanager
    def fake_transaction():
        yield object()

    def fake_select(conn, sql, params=None, fetch_one=False):
        statements.append((sql, params))
        return candidate

    def fake_update(conn, sql, params=None):
        updates.append((sql, params))
        return affected

    monkeypatch.setattr(spatial_3d_task, "transaction", fake_transaction)
    monkeypatch.setattr(spatial_3d_task, "execute_query_in_transaction", fake_select)
    monkeypatch.setattr(spatial_3d_task, "execute_update_in_transaction", fake_update)
    return statements, updates


def test_claim_takes_running_intermediate_state_with_row_lock(monkeypatch):
    """queued 与 running 都可领取；候选在事务内 FOR UPDATE 取，UPDATE 带同款守卫。"""
    statements, updates = _patch_claim_db(monkeypatch, candidate={"id": 41})
    monkeypatch.setattr(
        Spatial3dTaskModel, "get_by_id",
        staticmethod(lambda task_id: Spatial3dTask(id=task_id, status="running")),
    )

    task = Spatial3dTaskModel.claim_next_task(720)

    assert task is not None and task.id == 41
    select_sql = " ".join(statements[0][0].split())
    assert "status IN (%s, %s)" in select_sql
    assert "AND (lease_until IS NULL OR lease_until < NOW())" in select_sql
    assert select_sql.endswith("FOR UPDATE")
    assert statements[0][1] == (
        SpatialPromptConstants.STATUS_QUEUED,
        SpatialPromptConstants.STATUS_RUNNING,
    )

    update_sql = " ".join(updates[0][0].split())
    assert "AND (lease_until IS NULL OR lease_until < NOW())" in update_sql
    assert updates[0][1][0] == SpatialPromptConstants.STATUS_RUNNING
    assert updates[0][1][1] == SpatialPromptConstants.PHASE_GENERATING
    assert updates[0][1][3] == 720
    assert updates[0][1][4] == 41


def test_claim_returns_none_without_candidate_or_without_affected_rows(monkeypatch):
    _patch_claim_db(monkeypatch, candidate=None)
    assert Spatial3dTaskModel.claim_next_task(720) is None

    _patch_claim_db(monkeypatch, candidate={"id": 41}, affected=0)
    assert Spatial3dTaskModel.claim_next_task(720) is None


def test_claim_uses_fresh_owner_token_per_call(monkeypatch):
    """每次 claim 生成唯一 worker_id（旧步骤不能续租/释放新租约）。"""
    _, updates = _patch_claim_db(monkeypatch, candidate={"id": 41})
    monkeypatch.setattr(
        Spatial3dTaskModel, "get_by_id",
        staticmethod(lambda task_id: Spatial3dTask(id=task_id)),
    )
    Spatial3dTaskModel.claim_next_task(720)
    Spatial3dTaskModel.claim_next_task(720)
    first_owner, second_owner = updates[0][1][2], updates[1][1][2]
    assert first_owner != second_owner
    assert len(first_owner) <= 64


def test_terminal_status_clears_active_key(monkeypatch):
    calls = []
    monkeypatch.setattr(
        spatial_3d_task, "execute_update",
        lambda sql, params: (calls.append((sql, params)), 1)[1],
    )

    Spatial3dTaskModel.update_status(
        15, SpatialPromptConstants.STATUS_COMPLETED, phase="done",
    )
    assert "active_key = NULL" in calls[0][0]
    assert calls[0][1] == (SpatialPromptConstants.STATUS_COMPLETED, "done", 15)

    Spatial3dTaskModel.update_status(15, SpatialPromptConstants.STATUS_RUNNING)
    assert "active_key" not in calls[1][0]


def test_create_task_writes_active_key_and_reuses_existing_on_conflict(monkeypatch):
    inserted = []
    lookups = iter([None, Spatial3dTask(id=9, storyboard_id=7)])

    def fake_insert(sql, params):
        inserted.append((sql, params))
        raise RuntimeError("Duplicate entry '7' for key 'uk_spatial_3d_active_key'")

    monkeypatch.setattr(spatial_3d_task, "execute_insert", fake_insert)
    monkeypatch.setattr(
        Spatial3dTaskModel, "get_active_by_storyboard",
        staticmethod(lambda storyboard_id: next(lookups)),
    )

    task = Spatial3dTaskModel.create_task(storyboard_id=7, user_id=2, total_shots=3)

    assert task is not None and task.id == 9
    sql, params = inserted[0]
    assert "active_key" in sql
    assert params[-1] == "7"
