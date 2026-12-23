# -*- coding: utf-8 -*-
"""用户分组「组中组 + 分组管理员」在真实 MySQL 上的验证（opt-in，默认跳过）。

需要一次性 MySQL 测试库时显式开启，并把 model.database 指过去，例如：
    USER_GROUP_REALDB=1 DB_HOST=127.0.0.1 DB_PORT=13390 DB_USER=root DB_PASSWORD= \\
        DB_NAME=zjt_usergroup_unittest pytest tests/api/test_admin_user_group_realdb.py

目标库名必须以 _unittest / _test 结尾且只允许本机地址，否则直接拒绝运行——
本文件会清空并重建目标库里的 users / user_group / user_tokens 三张表。

验证内容：
- 迁移脚本在「升级前的表结构 + 存量数据」上执行：加列/索引正确、数据保持、可重复执行、可回滚再升级
- tests/base/user_group_isolation.py 的同一组多角色场景 + 随机混合操作，走真实 SQL 与真实 token 鉴权
- 两个各自合法、合起来会成环的移动并发提交：后提交的那个必须被锁内复查拦下
"""

import os

import pytest

if os.environ.get('USER_GROUP_REALDB') != '1':
    pytest.skip('需要显式开启（USER_GROUP_REALDB=1）并指向一次性 MySQL 测试库', allow_module_level=True)

import importlib.util
import logging
import re
import threading
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

import pymysql
from fastapi import FastAPI
from fastapi.testclient import TestClient

import model.computing_power
import model.computing_power_log
import model.user_group
import model.user_tokens
import model.users
from api import admin as admin_api
from model import database as model_database
from model.user_tokens import UserTokensModel
from tests.base import user_group_isolation as iso

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MIGRATION = PROJECT_ROOT / 'alembic' / 'versions' / 'no_194_20261220_user_group_hierarchy.py'
TABLES = ('user_tokens', 'user_group', 'users', 'computing_power_log', 'computing_power')
LEGACY_GROUPS = [(1, '设计组'), (2, '运营组'), (3, '外部合作')]
LEGACY_USERS = [(101, 'user', 2), (102, 'user', None), (103, 'admin', None)]


def _guard() -> dict:
    """只允许对一次性测试库运行：库名后缀 + 本机地址，缺一不可"""
    config = dict(model_database.DB_CONFIG)
    name = str(config.get('database') or '')
    assert name.endswith('_unittest') or name.endswith('_test'), (
        f'拒绝运行：目标库 {name!r} 不是测试库（名称须以 _unittest / _test 结尾）'
    )
    assert str(config.get('host')) in ('127.0.0.1', 'localhost'), f'拒绝运行：目标库不在本机 {config.get("host")!r}'
    return config


DB_CONFIG = _guard()
DB_NAME = DB_CONFIG['database']


def _connect(with_db: bool = True):
    return pymysql.connect(
        host=DB_CONFIG['host'], port=int(DB_CONFIG['port']), user=DB_CONFIG['user'],
        password=DB_CONFIG['password'] or '', charset='utf8mb4', autocommit=True,
        database=DB_NAME if with_db else None,
    )


def _strip_ddl(sql: str, markers) -> str:
    """从当前建表语句里去掉若干行，得到「升级前」的表结构（顺手修掉结尾多余的逗号）"""
    lines = [line for line in sql.splitlines() if not any(marker in line for marker in markers)]
    return re.sub(r',(\s*\)\s*ENGINE)', r'\1', '\n'.join(lines))


def _create_legacy_schema(conn):
    """按迁移 no_189 之前的结构建表：users 没有 is_group_admin，user_group 没有 parent_id"""
    ddl = {
        'users': _strip_ddl(model.users.CREATE_TABLE_SQL, ('`is_group_admin`',)),
        'user_group': _strip_ddl(model.user_group.CREATE_TABLE_SQL, ('`parent_id`',)),
        'user_tokens': model.user_tokens.CREATE_TABLE_SQL,
        # 分组管理员分配算力要用的两张表（结构不变，直接按当前建表语句建）
        'computing_power': model.computing_power.CREATE_TABLE_SQL,
        'computing_power_log': model.computing_power_log.CREATE_TABLE_SQL,
    }
    with conn.cursor() as cursor:
        cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
        for table in TABLES:
            cursor.execute(f"DROP TABLE IF EXISTS `{table}`")
        cursor.execute("SET FOREIGN_KEY_CHECKS = 1")
        # 建表顺序有讲究：user_tokens 外键引用 users，必须排在它后面（TABLES 是清理用的顺序）
        for table in ('users', 'user_group', 'user_tokens', 'computing_power', 'computing_power_log'):
            assert 'IF NOT EXISTS' in ddl[table]
            cursor.execute(ddl[table])


def _seed_legacy_rows(conn):
    with conn.cursor() as cursor:
        for gid, name in LEGACY_GROUPS:
            cursor.execute(
                "INSERT INTO user_group (id, name, remark, create_at) VALUES (%s, %s, %s, '2026-01-01 00:00:00')",
                (gid, name, f'备注{gid}'),
            )
        for uid, role, group_id in LEGACY_USERS:
            cursor.execute(
                "INSERT INTO users (id, phone, nickname, password_hash, status, role, invite_code, group_id) "
                "VALUES (%s, %s, %s, 'x', 1, %s, %s, %s)",
                (uid, f'139{uid:08d}', f'用户{uid}', role, f'INV{uid}', group_id),
            )


def _columns(conn, table):
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT, ORDINAL_POSITION "
            "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s", (DB_NAME, table),
        )
        return {row[0]: row[1:] for row in cursor.fetchall()}


def _indexes(conn, table):
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT DISTINCT INDEX_NAME FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s", (DB_NAME, table),
        )
        return {row[0] for row in cursor.fetchall()}


def _legacy_snapshot(conn):
    with conn.cursor() as cursor:
        cursor.execute("SELECT id, name, remark FROM user_group ORDER BY id")
        groups = cursor.fetchall()
        cursor.execute("SELECT id, role, group_id FROM users ORDER BY id")
        return groups, cursor.fetchall()


class _Result:
    def __init__(self, cursor):
        self._cursor = cursor

    def scalar(self):
        row = self._cursor.fetchone()
        return row[0] if row else None


class _Bind:
    """把 alembic 的 conn.execute(text(...), {:params}) 适配到 pymysql 游标"""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, statement, params=None):
        cursor = self._conn.cursor()
        cursor.execute(re.sub(r':(\w+)', r'%(\1)s', str(statement)), params or None)
        return _Result(cursor)


class _Op:
    """顶替 alembic.op：迁移脚本只用到 op.get_bind()"""

    def __init__(self, conn):
        self._bind = _Bind(conn)

    def get_bind(self):
        return self._bind


def _run_migration(conn, step: str):
    """加载真实的迁移脚本，把 op.get_bind() 换成指向测试库的适配器后执行 upgrade/downgrade"""
    spec = importlib.util.spec_from_file_location('no_189_user_group_hierarchy', MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.op = _Op(conn)
    getattr(module, step)()


@pytest.fixture(scope='module')
def sandbox():
    """准备一次性测试库：建「升级前」的三张表，再用真实迁移脚本升到最新结构。

    建表/迁移放在模块级夹具里而不是某个用例里：单独运行任意一个用例时表都要已就绪。
    """
    conn = _connect(with_db=False)
    with conn.cursor() as cursor:
        cursor.execute(f"CREATE DATABASE IF NOT EXISTS `{DB_NAME}`")
    # 迁移脚本用 DATABASE() 定位当前库，建表/迁移前必须先选中
    conn.select_db(DB_NAME)
    _create_legacy_schema(conn)
    _run_migration(conn, 'upgrade')
    conn.close()
    yield DB_NAME
    # 收尾：清掉本文件建的表，不在测试库里留数据
    conn = _connect()
    with conn.cursor() as cursor:
        cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
        for table in TABLES:
            cursor.execute(f"DROP TABLE IF EXISTS `{table}`")
        cursor.execute("SET FOREIGN_KEY_CHECKS = 1")
    conn.close()


class RealHarness(iso.IsolationHarness):
    """走真实模型层（连接池已由环境变量指向测试库）"""

    def __init__(self):
        super().__init__()
        self.conn = _connect()

    def execute(self, sql: str, params=None):
        with self.conn.cursor() as cursor:
            return cursor.execute(sql, params)

    def seed(self, world: dict = iso.DEFAULT_WORLD):
        self.execute("SET FOREIGN_KEY_CHECKS = 0")
        for table in TABLES:
            self.execute(f"DELETE FROM `{table}`")
        self.execute("SET FOREIGN_KEY_CHECKS = 1")
        for gid, name, parent in world['groups']:
            self.execute(
                "INSERT INTO user_group (id, name, remark, parent_id, create_at, update_at) "
                "VALUES (%s, %s, NULL, %s, '2026-01-01 00:00:00', '2026-01-01 00:00:00')",
                (gid, name, parent),
            )
        for spec in world['users']:
            self.execute(
                "INSERT INTO users (id, phone, nickname, password_hash, status, role, invite_code, "
                "group_id, is_group_admin) VALUES (%s, %s, %s, 'x', 1, %s, %s, %s, %s)",
                (spec['id'], f"139{spec['id']:08d}", f"用户{spec['id']}", spec.get('role', 'user'),
                 f"INV{spec['id']}", spec.get('group_id'), 1 if spec.get('is_group_admin') else 0),
            )

    def token(self, user_id: int) -> str:
        token = f'real-token-{user_id}'
        UserTokensModel.delete_by_user_id(user_id)
        UserTokensModel.create(user_id, token, datetime.now() + timedelta(days=30), f'device-{user_id}')
        return token

    def raw_state(self):
        with self.conn.cursor() as cursor:
            cursor.execute("SELECT id, name, remark, parent_id FROM user_group ORDER BY id")
            groups = [
                {'id': row[0], 'name': row[1], 'remark': row[2], 'parent_id': row[3]}
                for row in cursor.fetchall()
            ]
            cursor.execute("SELECT id, role, group_id, is_group_admin FROM users ORDER BY id")
            users = [
                {'id': row[0], 'role': row[1], 'group_id': row[2], 'is_group_admin': row[3]}
                for row in cursor.fetchall()
            ]
        return groups, users

    def set_remark(self, user_id: int, remark: str):
        self.execute("UPDATE users SET remark = %s WHERE id = %s", (remark, user_id))

    def raw_power(self):
        with self.conn.cursor() as cursor:
            cursor.execute("SELECT user_id, computing_power FROM computing_power ORDER BY user_id")
            return {row[0]: int(row[1] or 0) for row in cursor.fetchall()}

    def power_logs(self):
        keys = ('user_id', 'behavior', 'computing_power', 'from', 'to', 'message', 'note', 'transaction_id')
        with self.conn.cursor() as cursor:
            cursor.execute(
                "SELECT user_id, behavior, computing_power, `from`, `to`, message, note, transaction_id "
                "FROM computing_power_log ORDER BY id"
            )
            return [dict(zip(keys, row)) for row in cursor.fetchall()]

    def set_power(self, user_id: int, amount: int):
        self.execute(
            "INSERT INTO computing_power (user_id, computing_power) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE computing_power = VALUES(computing_power)",
            (user_id, amount),
        )


@pytest.fixture
def real_harness(sandbox):
    harness = RealHarness()
    harness.seed()
    yield harness
    harness.conn.close()


# ---------- 迁移脚本 ----------
def test_migration_on_legacy_schema(sandbox):
    conn = _connect()
    try:
        _create_legacy_schema(conn)
        assert 'is_group_admin' not in _columns(conn, 'users')
        assert 'parent_id' not in _columns(conn, 'user_group')
        _seed_legacy_rows(conn)
        legacy_groups, legacy_users = _legacy_snapshot(conn)

        _run_migration(conn, 'upgrade')
        user_cols = _columns(conn, 'users')
        group_cols = _columns(conn, 'user_group')
        assert user_cols['is_group_admin'][:3] == ('tinyint(1)', 'NO', '0')
        # 新列紧跟在 group_id 之后（AFTER group_id）
        assert user_cols['is_group_admin'][3] == user_cols['group_id'][3] + 1
        assert group_cols['parent_id'][:3] == ('int', 'YES', None)
        assert group_cols['parent_id'][3] == group_cols['remark'][3] + 1
        assert 'idx_parent_id' in _indexes(conn, 'user_group')
        # 存量数据原样保留：旧分组成为顶级分组，旧用户的标记默认为 0
        with conn.cursor() as cursor:
            cursor.execute("SELECT id, parent_id FROM user_group ORDER BY id")
            assert list(cursor.fetchall()) == [(gid, None) for gid, _ in LEGACY_GROUPS]
            cursor.execute("SELECT id, group_id, is_group_admin FROM users ORDER BY id")
            assert list(cursor.fetchall()) == [(uid, group_id, 0) for uid, _, group_id in LEGACY_USERS]
        assert _legacy_snapshot(conn) == (legacy_groups, legacy_users)

        # 可重复执行
        _run_migration(conn, 'upgrade')
        assert 'parent_id' in _columns(conn, 'user_group') and 'is_group_admin' in _columns(conn, 'users')
        assert _legacy_snapshot(conn) == (legacy_groups, legacy_users)

        # 可回滚，回滚不丢业务数据
        _run_migration(conn, 'downgrade')
        assert 'parent_id' not in _columns(conn, 'user_group')
        assert 'is_group_admin' not in _columns(conn, 'users')
        assert 'idx_parent_id' not in _indexes(conn, 'user_group')
        assert _legacy_snapshot(conn) == (legacy_groups, legacy_users)

        # 回滚后可再次升级
        _run_migration(conn, 'upgrade')
        assert 'parent_id' in _columns(conn, 'user_group') and 'is_group_admin' in _columns(conn, 'users')
        assert _legacy_snapshot(conn) == (legacy_groups, legacy_users)
    finally:
        conn.close()


# ---------- 多角色隔离场景：真实 SQL + 真实 token 鉴权 ----------
@pytest.mark.parametrize('name', sorted(iso.SCENARIOS))
def test_isolation_scenario_on_real_mysql(real_harness, name):
    iso.SCENARIOS[name](real_harness)


def test_randomized_mixed_operations_on_real_mysql(real_harness):
    """三个种子各 200 步随机混合操作：逐步对照判定器；汇总后每类操作都要出现过放行与拒绝"""
    total = Counter()
    for seed in (20261220, 1, 2):
        real_harness.seed()
        total.update(iso.run_randomized(real_harness, seed=seed, iterations=200, check_every=25))
    stats = dict(total)
    for kind in ('create', 'move', 'delete', 'set_member', 'set_admin', 'rename', 'transfer'):
        assert stats.get(f'{kind}:200', 0) > 0, f'{kind} 没有出现过成功用例: {stats}'
        assert sum(count for key, count in stats.items()
                   if key.startswith(f'{kind}:') and not key.endswith(':200')) > 0, \
            f'{kind} 没有出现过被拒绝的用例: {stats}'


def test_real_token_authentication(sandbox):
    """走真实 user_tokens 表：有效 token 放行，过期/已吊销的 token 一律 401"""
    harness = RealHarness()
    try:
        harness.seed()
        uid = iso.ADMIN_A2
        token = harness.token(uid)
        assert harness.get(uid, iso.GROUPS, expect=200).json()['data'][0]['id'] == iso.GROUP_A2

        expired = f'expired-{uid}'
        UserTokensModel.create(uid, expired, datetime.now() - timedelta(days=1), 'device-x')
        response = harness.client.get(iso.GROUPS, headers={'Authorization': f'Bearer {expired}'})
        assert response.status_code == 401

        UserTokensModel.delete_by_token(token)
        response = harness.client.get(iso.GROUPS, headers={'Authorization': f'Bearer {token}'})
        assert response.status_code == 401
        assert harness.client.get(iso.GROUPS, headers={'Authorization': 'Bearer not-a-token'}).status_code == 401
    finally:
        harness.conn.close()


def test_concurrent_conflicting_moves_never_form_cycle(sandbox, monkeypatch):
    """A1a 挪到 A2 下、A2 挪到 A1a 下各自都合法，同时提交会成环：
    事务内的行锁 + 复查必须让先到的成功、后到的 400，最终仍是一棵合法的树。

    刻意把「范围/成环预检查」与「落库」之间的时间窗口拉大到 50ms：没有锁内复查时，
    两个请求都会通过预检查然后各自写库，必然成环。
    """
    original_check = admin_api._check_group_move_allowed

    def slow_check(*args, **kwargs):
        original_check(*args, **kwargs)
        time.sleep(0.05)

    monkeypatch.setattr(admin_api, '_check_group_move_allowed', slow_check)

    app = FastAPI()
    app.include_router(admin_api.router)
    harness = RealHarness()
    try:
        outcomes = []
        for _ in range(20):
            harness.seed()
            token = harness.token(iso.ROOT)
            headers = {'Authorization': f'Bearer {token}'}
            barrier = threading.Barrier(2)
            results = []

            def move(gid, parent):
                client = TestClient(app)
                barrier.wait()
                results.append(client.put(f'{iso.GROUPS}/{gid}', headers=headers,
                                          json={'name': f'G{gid}', 'parent_id': parent}).status_code)

            threads = [threading.Thread(target=move, args=(iso.GROUP_A1A, iso.GROUP_A2)),
                       threading.Thread(target=move, args=(iso.GROUP_A2, iso.GROUP_A1A))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=30)
            assert sorted(results) == [200, 400], results
            state = harness.state()
            moved = [gid for gid, group in state['groups'].items() if group['parent_id'] in (iso.GROUP_A1A, iso.GROUP_A2)]
            assert len(moved) == 1, moved
            for gid in state['groups']:           # 整棵树仍然无环
                iso.relative_depth(state['groups'], gid, None)
            outcomes.append(tuple(results))
        assert outcomes, '至少完成一轮'
    finally:
        harness.conn.close()


def test_concurrent_power_transfers_never_double_credit_or_overspend(sandbox, monkeypatch):
    """两笔同时提交的分配只能靠数据库事务保证一致：

    ① 同一请求号重复提交两次 → 恰好一笔 200、一笔 409，只到账一次、只写一对流水；
    ② 两笔不同请求号、合计超过余额 → 恰好一笔 200、一笔 400，余额不会变成负数。

    刻意把「幂等预检之后、拿到行锁之前」的窗口拉大到 50ms：没有行锁与流水唯一索引
    兜底时，① 会重复到账、② 会超支。内存桩是串行的，看不出这两种问题。
    """
    original_upsert = model.computing_power.execute_update_in_transaction

    def slow_upsert(*args, **kwargs):
        time.sleep(0.05)
        return original_upsert(*args, **kwargs)

    monkeypatch.setattr(model.computing_power, 'execute_update_in_transaction', slow_upsert)

    app = FastAPI()
    app.include_router(admin_api.router)
    harness = RealHarness()
    try:
        for attempt in range(10):
            harness.seed()
            token = harness.token(iso.ADMIN_A1)
            headers = {'Authorization': f'Bearer {token}'}
            harness.set_power(iso.ADMIN_A1, 100)

            def transfer(target, amount, request_id, barrier, results):
                client = TestClient(app)
                barrier.wait()
                results.append(client.post(
                    iso.POWER_TRANSFER.format(uid=target), headers=headers,
                    json={'amount': amount, 'request_id': request_id},
                ).status_code)

            def fire(first, second):
                barrier, results = threading.Barrier(2), []
                threads = [
                    threading.Thread(target=transfer, args=(*first, barrier, results)),
                    threading.Thread(target=transfer, args=(*second, barrier, results)),
                ]
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join(timeout=30)
                return sorted(results)

            # ① 同一请求号发给同一个人两次：只到账一次
            same = f'race-{attempt}-same'
            assert fire((iso.U_A1, 30, same), (iso.U_A1, 30, same)) == [200, 409]
            assert harness.power(iso.ADMIN_A1) == 70 and harness.power(iso.U_A1) == 30
            assert len(harness.power_logs()) == 2

            # ② 两笔各 60、余额只有 70：只能成一笔
            outcome = fire(
                (iso.U_A1, 60, f'race-{attempt}-a'),
                (iso.U_A1A, 60, f'race-{attempt}-b'),
            )
            assert outcome == [200, 400], outcome
            assert harness.power(iso.ADMIN_A1) == 10
            assert harness.power(iso.U_A1) + harness.power(iso.U_A1A) == 90
            assert len(harness.power_logs()) == 4
    finally:
        harness.conn.close()


# ---------- 曾只在真实 MySQL 上暴露的问题：各自的确定性回归 ----------
def test_reappointing_group_admin_is_idempotent_on_real_mysql(real_harness):
    """重复任命、重复撤销都必须是 200，且结果立即生效。

    回归背景：MySQL 对「值没变化」的 UPDATE 返回 0 行，旧实现拿影响行数当结果，把重复
    任命误判成「用户未分组」返回 400。内存桩是独立实现，看不出这个问题；之前只有随机
    混合操作偶尔能碰到，这里固定下来。
    """
    h = real_harness
    appoint = f'/api/admin/users/{iso.U_A1A}/group-admin'
    assert h.user(iso.U_A1A)['is_group_admin'] == 0

    for _ in range(3):
        h.put(iso.ADMIN_A1, appoint, json={'is_group_admin': True}, expect=200)
    assert h.user(iso.U_A1A)['is_group_admin'] == 1
    h.get(iso.U_A1A, iso.GROUPS, expect=200)

    for _ in range(3):
        h.put(iso.ADMIN_A1, appoint, json={'is_group_admin': False}, expect=200)
    assert h.user(iso.U_A1A)['is_group_admin'] == 0
    h.get(iso.U_A1A, iso.GROUPS, expect=403)


def test_business_rejections_are_not_logged_as_database_errors(real_harness, caplog):
    """被拒绝的删除 / 移动返回 400 / 404、不留痕迹，且日志里不能出现「Database connection error」。

    回归背景：旧实现在事务里抛 ValueError 表达成环 / 非空，`get_db_connection` 会把 with
    体内的任何异常都记成数据库连接错误——接口返回虽然正确，排查时却会被日志带偏。
    """
    h = real_harness
    before = h.state()
    name_a1 = before['groups'][iso.GROUP_A1]['name']
    name_a1a = before['groups'][iso.GROUP_A1A]['name']

    with caplog.at_level(logging.ERROR, logger='model.database'):
        # 删除：有子分组 / 有成员 → 400；不存在 → 404
        has_children = h.delete(iso.ROOT, f'{iso.GROUPS}/{iso.GROUP_A}', expect=400).json()['detail']
        has_members = h.delete(iso.ROOT, f'{iso.GROUPS}/{iso.GROUP_A2}', expect=400).json()['detail']
        h.delete(iso.ROOT, f'{iso.GROUPS}/999', expect=404)
        # 移动：挪到自己 / 自己的后代下面 → 400；父分组或被移分组不存在 → 404
        h.put(iso.ROOT, f'{iso.GROUPS}/{iso.GROUP_A1}', json={'name': name_a1, 'parent_id': iso.GROUP_A1}, expect=400)
        h.put(iso.ROOT, f'{iso.GROUPS}/{iso.GROUP_A1}', json={'name': name_a1, 'parent_id': iso.GROUP_A1A}, expect=400)
        h.put(iso.ROOT, f'{iso.GROUPS}/{iso.GROUP_A1A}', json={'name': name_a1a, 'parent_id': iso.GROUP_A1A}, expect=400)
        h.put(iso.ROOT, f'{iso.GROUPS}/{iso.GROUP_A1A}', json={'name': name_a1a, 'parent_id': 999}, expect=404)
        h.put(iso.ROOT, f'{iso.GROUPS}/999', json={'name': '不存在的分组', 'parent_id': iso.GROUP_A1}, expect=404)

    assert '子分组' in has_children and '成员' in has_members
    assert h.state() == before, '被拒绝的操作不能留下任何改动'
    db_errors = [record.getMessage() for record in caplog.records
                 if record.name == 'model.database' and 'Database connection error' in record.getMessage()]
    assert db_errors == []

    # 对照：同一份捕获能看见 with 体内异常产生的「Database connection error」，证明上面的空列表不是捕获失效
    with pytest.raises(ValueError, match='probe'):
        with model_database.get_db_connection():
            raise ValueError('probe')
    assert any('Database connection error' in record.getMessage() for record in caplog.records)
