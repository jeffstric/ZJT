"""comfyui_instance_pool_db_lock 回归（任务 561 事故，2026-11-24）。

事故：连接池固定 DictCursor，锁函数却用 row[0] 读 GET_LOCK 结果 → 每次 acquire 必抛
KeyError: 0（被 model/database.py 兜底日志包装成 "Database connection error: 0"）；
且异常先于 RELEASE_LOCK，命名锁随池连接长期泄漏，跨进程的 Admin 池接口一并被堵。

其余池测试都把锁替换成 nullcontext，覆盖不到真实锁函数；本模块用真实测试库
（tests/base/db_test_config.py）+ 真实连接池执行，不 mock 锁与游标。
"""
import time
import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import pymysql
import pytest
from fastapi import HTTPException

import model.database as database
from config import config_util
from services import comfyui_instance_pool_db as lock_module
from services.comfyui_instance_pool_db import comfyui_instance_pool_db_lock
from tests.base.db_test_config import TEST_DB_CONFIG
from tests.base.test_comfyui_instance_pool import FakeInstanceManager

POOL_MODULE = "task.visual_drivers.comfyui_instance_pool"
# 命名锁是 MySQL 实例级全局量：每次运行用独立前缀，避免与并行运行的其他测试争锁。
RUN_ID = uuid.uuid4().hex[:8]


def _lock_name(provider: str) -> str:
    return f"{provider}_instance_pool_config"


@contextmanager
def _probe():
    """独立会话观察命名锁状态，不复用被测连接池。"""
    conn = pymysql.connect(**{
        key: TEST_DB_CONFIG[key]
        for key in ("host", "port", "user", "password", "database", "charset")
    })
    try:
        yield conn
    finally:
        conn.close()


def _lock_holder(lock_name: str):
    """返回持有该命名锁的会话 ID，无人持有为 None。"""
    with _probe() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT IS_USED_LOCK(%s)", (lock_name,))
        return cursor.fetchone()[0]


@pytest.fixture
def real_db_pool():
    """把 model.database 的连接池指向测试库；结束后关闭并还原，不污染其他用例。"""
    saved_config = dict(database.DB_CONFIG)
    saved_pool = (database._pool, database._pool_pid)
    database.DB_CONFIG.clear()
    database.DB_CONFIG.update(TEST_DB_CONFIG)
    database._pool = None
    database._pool_pid = None
    try:
        yield
    finally:
        pool = database._pool
        database._pool, database._pool_pid = saved_pool
        database.DB_CONFIG.clear()
        database.DB_CONFIG.update(saved_config)
        if pool is not None:
            pool.close()


@pytest.mark.parametrize("row, expected", [
    ({"acquired": 1}, 1),
    ({"acquired": 0}, 0),
    # GET_LOCK 出错返回 NULL：必须按未获锁处理，不能进入释放分支
    ({"acquired": None}, None),
    ((1,), 1),
    (None, None),
])
def test_lock_result_reads_by_column_and_maps_null(row, expected):
    assert lock_module._lock_result(row) == expected


def test_lock_acquires_and_releases_on_real_pool(real_db_pool):
    lock_name = _lock_name(f"pytest{RUN_ID}_roundtrip")
    assert _lock_holder(lock_name) is None

    with comfyui_instance_pool_db_lock(f"pytest{RUN_ID}_roundtrip"):
        assert _lock_holder(lock_name) is not None

    assert _lock_holder(lock_name) is None


def test_lock_released_when_body_raises(real_db_pool):
    provider = f"pytest{RUN_ID}_raise"
    lock_name = _lock_name(provider)

    with pytest.raises(RuntimeError, match="绑定落库失败"):
        with comfyui_instance_pool_db_lock(provider):
            raise RuntimeError("绑定落库失败")

    assert _lock_holder(lock_name) is None


def test_lock_invalidates_dynamic_config_cache_inside_critical_section(real_db_pool):
    provider = f"pytest{RUN_ID}_cache"
    config_util._dynamic_config_cache[f"pytest:{provider}"] = {
        "value": "stale", "expire_at": time.time() + 60,
    }
    observed = []

    with comfyui_instance_pool_db_lock(provider):
        observed.append(dict(config_util._dynamic_config_cache))

    assert observed == [{}]


def test_nested_pool_query_inside_lock_does_not_reuse_lock_connection(real_db_pool):
    """锁内 _read_config 会同线程嵌套查库：必须拿到另一条物理连接，不能复用持锁连接。"""
    provider = f"pytest{RUN_ID}_nested"
    lock_name = _lock_name(provider)

    with comfyui_instance_pool_db_lock(provider):
        row = database.execute_query(
            "SELECT IS_USED_LOCK(%s) AS holder, CONNECTION_ID() AS conn_id",
            (lock_name,), fetch_one=True,
        )

    assert row["holder"] is not None
    assert row["holder"] != row["conn_id"]
    assert _lock_holder(lock_name) is None


def test_lock_busy_raises_503_without_taking_lock(real_db_pool, monkeypatch):
    monkeypatch.setattr(lock_module, "XGY_POOL_CONFIG_LOCK_TIMEOUT_SECONDS", 1)
    provider = f"pytest{RUN_ID}_busy"
    lock_name = _lock_name(provider)

    with _probe() as owner:
        owner_cursor = owner.cursor()
        owner_cursor.execute("SELECT GET_LOCK(%s, 0)", (lock_name,))
        assert owner_cursor.fetchone()[0] == 1

        with pytest.raises(HTTPException) as exc_info:
            with comfyui_instance_pool_db_lock(provider):
                pytest.fail("锁被其他会话持有时不应进入临界区")
        assert exc_info.value.status_code == 503
        # 等待超时的会话不得影响持有者。
        assert _lock_holder(lock_name) is not None

        owner_cursor.execute("SELECT RELEASE_LOCK(%s)", (lock_name,))
        assert owner_cursor.fetchone()[0] == 1

    assert _lock_holder(lock_name) is None


def test_acquire_instance_reserves_binding_under_real_lock(real_db_pool):
    """任务 561 的原始调用栈：acquire_instance → _reserve_and_notify → 池锁。"""
    provider = f"pytest{RUN_ID}_acquire"
    manager = FakeInstanceManager(("a",))
    manager.provider_name = provider
    reserved = []

    def on_reserved(instance_id):
        # on_reserved 在锁内执行：此刻 provider 命名锁必须已被持有。
        reserved.append((_lock_holder(_lock_name(provider)), instance_id))

    with patch(f"{POOL_MODULE}.requests.get", return_value=SimpleNamespace(status_code=200)):
        instance_id, comfyui_base = manager.acquire_instance("task-561", on_reserved=on_reserved)

    assert (instance_id, comfyui_base) == ("a", "https://a.comfyui.example")
    assert len(reserved) == 1
    assert reserved[0][0] is not None
    assert reserved[0][1] == "a"
    assert manager.instance_active_tasks("a") == 1
    # 预留并落库绑定之后才开机；开机前 DB 锁必须已释放。
    assert _lock_holder(_lock_name(provider)) is None
