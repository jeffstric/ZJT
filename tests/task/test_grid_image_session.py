"""
宫格生图 worker 与用户会话的单元测试（task/grid_image_task.py）。

背景（2026-12-06 批次 2903）：grid_image_tasks.auth_token 是任务创建时的快照。
单会话语义下用户重新登录即删旧 token，已提交的宫格任务轮询 get-status 连续 401，
即使图片其实已经生成完也会被判死，并联动把分镜批次项标记失败。

修复后：轮询/回写/重提交一律使用归属用户的「当前有效会话」token；
无会话时暂停轮询且不消耗 try_count，等用户重新登录后接着读；
超过 24 小时或账号不可用才终止。

验证点：
1. 轮询使用当前会话 token，且走 Authorization 头、不拼进 URL（红线）；
2. 无会话：不轮询、不消耗 try_count、不判死；恢复后接着轮询；
3. 等待超时 / 账号不可用：置 FAILED 并联动下游；
4. user_id 非法的历史任务沿用快照走旧行为；E2E 挡板任务不做会话解析；
5. 单轮内同一用户只解析一次会话。
"""
import time
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import requests

from tests.base.test_isolation import stub_modules

# 只 mock database 层，保持 model 包真实导入（与既有 grid_image_task 测试一致）
with stub_modules({"model.database": MagicMock()}):
    import task.grid_image_task as grid_mod  # noqa: E402

from config.constant import GridConfig, StoryboardAutoGenerateConstants  # noqa: E402

OK = StoryboardAutoGenerateConstants.SESSION_STATE_OK
WAITING = StoryboardAutoGenerateConstants.SESSION_STATE_WAITING
FORBIDDEN = StoryboardAutoGenerateConstants.SESSION_STATE_FORBIDDEN


def _session(state, token="fresh-token"):
    return grid_mod.BackgroundSession(state, token if state == OK else None)


def _make_task(task_key="grid:7:1:501", user_id=7, **overrides):
    kwargs = dict(
        id=501,
        task_key=task_key,
        item_type=0,
        item_name="501",
        user_id=user_id,
        world_id=1,
        project_id="501",
        try_count=1,
        max_attempts=120,
        comfyui_base_url="http://ailive.perseids.cn",
        auth_token="snapshot-token",
        prompt="a prompt",
        task_config_id=26,
        updated_at=datetime(2026, 12, 6, 12, 0, 0),
    )
    kwargs.update(overrides)
    return SimpleNamespace(**kwargs)


class _OkResponse:
    """get-status 成功响应：任务已 SUCCESS。"""

    def raise_for_status(self):
        return None

    def json(self):
        return {"tasks": [{"status": "SUCCESS", "results": [{"file_url": "http://h/a.png"}]}]}


class _GridSessionHarness(unittest.TestCase):
    """复用生产轮询循环 process_grid_image_tasks，收集各依赖的调用情况。"""

    def setUp(self):
        grid_mod._auth_failure_streaks.clear()
        grid_mod._session_unavailable_since.clear()

    def tearDown(self):
        grid_mod._auth_failure_streaks.clear()
        grid_mod._session_unavailable_since.clear()

    def _poll(self, tasks, session, response=None):
        calls = SimpleNamespace()
        with patch("task.mock_interceptor.is_mock_enabled", return_value=False), \
                patch.object(grid_mod, "resolve_background_session",
                             side_effect=lambda user_id: session) as mock_resolve, \
                patch.object(grid_mod.GridImageTasksModel, "get_pending_tasks", return_value=list(tasks)), \
                patch.object(grid_mod.GridImageTasksModel, "increment_try_count", return_value=1) as mock_increment, \
                patch.object(grid_mod.GridImageTasksModel, "touch_heartbeat", return_value=1) as mock_touch, \
                patch.object(grid_mod.GridImageTasksModel, "update_status") as mock_update, \
                patch.object(grid_mod, "_update_task_status_file"), \
                patch.object(grid_mod, "_mark_storyboard_grid_batch_items_failed") as mock_batch_failed, \
                patch.object(grid_mod, "_settle_pending_character_variants"), \
                patch.object(grid_mod, "_cleanup_orphan_grid_split_steps"), \
                patch.object(grid_mod, "_handle_task_success") as mock_success, \
                patch.object(grid_mod.requests, "get", return_value=response or _OkResponse()) as mock_get:
            grid_mod.process_grid_image_tasks(app=None)
        calls.resolve = mock_resolve
        calls.increment = mock_increment
        calls.touch = mock_touch
        calls.update = mock_update
        calls.batch_failed = mock_batch_failed
        calls.success = mock_success
        calls.get = mock_get
        return calls


class TestPollUsesCurrentSessionToken(_GridSessionHarness):
    """轮询凭证取当前会话，不再使用任务行里的快照。"""

    def test_poll_sends_current_token_in_authorization_header(self):
        task = _make_task()
        expected_try_count = task.try_count  # CAS 传的是递增前的快照值

        calls = self._poll([task], _session(OK))

        self.assertEqual(calls.resolve.call_count, 1)
        calls.resolve.assert_called_once_with(7)
        # 后续回写/重提交读到的 task.auth_token 也是当前会话
        self.assertEqual(task.auth_token, "fresh-token")
        url = calls.get.call_args.args[0]
        self.assertIn("/api/get-status/501", url)
        self.assertNotIn("auth_token", url)            # 红线：token 不得进 URL
        self.assertNotIn("snapshot-token", url)
        self.assertEqual(
            calls.get.call_args.kwargs["headers"],
            {"Authorization": "Bearer fresh-token"},
        )
        calls.increment.assert_called_once_with(task.task_key, task.updated_at, expected_try_count)
        calls.success.assert_called_once()

    def test_snapshot_token_is_never_sent(self):
        """建任务时的快照与当前会话不同时，发出去的只能是当前会话。"""
        task = _make_task(auth_token="deadbeef")

        calls = self._poll([task], _session(OK, "rotated-token"))

        self.assertEqual(calls.get.call_args.kwargs["headers"], {"Authorization": "Bearer rotated-token"})


class TestWaitingSessionPausesInsteadOfFailing(_GridSessionHarness):
    """无有效会话：暂停轮询、不消耗重试次数、不判死。"""

    def test_waiting_session_skips_poll_without_consuming_try_count(self):
        task = _make_task()

        calls = self._poll([task], _session(WAITING))

        calls.get.assert_not_called()
        calls.increment.assert_not_called()
        calls.update.assert_not_called()               # 不改任务状态
        calls.batch_failed.assert_not_called()
        self.assertIn(task.task_key, grid_mod._session_unavailable_since)
        # 快照不被改写：恢复前任务行保持原样
        self.assertEqual(task.auth_token, "snapshot-token")

    def test_waiting_session_touches_heartbeat_for_fair_rotation(self):
        """等待任务每轮 touch 心跳（只刷 updated_at）——不冻结在公平轮询队首。

        回归背景：等待会话的任务不轮询也不心跳，updated_at 冻结后按
        updated_at ASC 排序永久霸占轮询窗口队首，LIMIT 截断时其余任务
        全部饿死（2026-12-09 审查 H1）。
        """
        task = _make_task()

        first = self._poll([task], _session(WAITING))
        second = self._poll([task], _session(WAITING))

        # 首轮登记等待时刻 + touch；后续轮次持续 touch（参与公平轮转）
        first.touch.assert_called_once_with(task.task_key)
        second.touch.assert_called_once_with(task.task_key)
        # 心跳 touch 不等于轮询心跳：try_count 不被消耗
        first.increment.assert_not_called()
        second.increment.assert_not_called()

    def test_waiting_session_does_not_trip_max_attempts(self):
        """暂停期间连续多轮都不 increment：不会把 max_attempts 耗尽成超时。"""
        task = _make_task()

        for _ in range(5):
            calls = self._poll([task], _session(WAITING))
            calls.update.assert_not_called()           # 不改任务状态

        self.assertEqual(task.try_count, 1)

    def test_session_recovery_resumes_polling(self):
        task = _make_task()
        self._poll([task], _session(WAITING))

        calls = self._poll([task], _session(OK))

        self.assertNotIn(task.task_key, grid_mod._session_unavailable_since)
        calls.get.assert_called_once()
        calls.success.assert_called_once()

    def test_waiting_past_timeout_terminates_task(self):
        task = _make_task()
        grid_mod._session_unavailable_since[task.task_key] = (
            time.time() - StoryboardAutoGenerateConstants.SESSION_WAIT_TIMEOUT_SECONDS - 60
        )

        calls = self._poll([task], _session(WAITING))

        kwargs = calls.update.call_args.kwargs
        self.assertEqual(kwargs["status"], grid_mod.GridImageTaskStatus.FAILED)
        self.assertIn("24 小时", kwargs["error_message"])
        calls.batch_failed.assert_called_once()
        self.assertNotIn(task.task_key, grid_mod._session_unavailable_since)
        calls.get.assert_not_called()
        calls.touch.assert_not_called()                # 终态路径不再心跳

    def test_forbidden_session_terminates_task_immediately(self):
        """账号被禁用/删除：不等 24 小时，立即终止并联动批次项。"""
        task = _make_task()

        calls = self._poll([task], _session(FORBIDDEN))

        kwargs = calls.update.call_args.kwargs
        self.assertEqual(kwargs["status"], grid_mod.GridImageTaskStatus.FAILED)
        self.assertIn("禁用", kwargs["error_message"])
        calls.batch_failed.assert_called_once()
        calls.increment.assert_not_called()


class TestSessionResolutionScope(_GridSessionHarness):
    """解析范围：非法 user_id、E2E 挡板、单轮去重。"""

    def test_invalid_user_id_keeps_snapshot_and_old_behavior(self):
        """user_id 是 varchar 列：历史脏数据不得因解析失败被判死，沿用快照走旧行为。"""
        task = _make_task(user_id="not-a-number")

        calls = self._poll([task], _session(FORBIDDEN))

        calls.resolve.assert_not_called()
        calls.get.assert_called_once()
        self.assertEqual(
            calls.get.call_args.kwargs["headers"],
            {"Authorization": "Bearer snapshot-token"},
        )

    def test_same_user_resolved_once_per_round(self):
        tasks = [_make_task("grid:7:1:501"), _make_task("grid:7:1:502", id=502, project_id="502")]

        calls = self._poll(tasks, _session(OK))

        calls.resolve.assert_called_once_with(7)
        self.assertEqual(calls.get.call_count, 2)

    def test_different_users_resolved_separately(self):
        tasks = [_make_task("grid:7:1:501"), _make_task("grid:8:1:502", id=502, project_id="502", user_id=8)]

        calls = self._poll(tasks, _session(OK))

        self.assertEqual(
            sorted(call.args[0] for call in calls.resolve.call_args_list),
            [7, 8],
        )

    def test_mock_shortcut_bypasses_session_resolution(self):
        """E2E 挡板任务不对应真实用户会话：短路完成，不做会话解析。"""
        task = _make_task(project_id="mock_task_grid1")
        expected_try_count = task.try_count  # CAS 传的是递增前的快照值
        with patch("task.mock_interceptor.is_mock_enabled", return_value=True), \
                patch.object(grid_mod, "resolve_background_session") as mock_resolve, \
                patch.object(grid_mod.GridImageTasksModel, "get_pending_tasks", return_value=[task]), \
                patch.object(grid_mod.GridImageTasksModel, "increment_try_count", return_value=1) as mock_increment, \
                patch.object(grid_mod.GridImageTasksModel, "update_status"), \
                patch.object(grid_mod, "_update_task_status_file"), \
                patch.object(grid_mod, "_cleanup_orphan_grid_split_steps"), \
                patch.object(grid_mod, "_handle_task_success") as mock_success, \
                patch.object(grid_mod.requests, "get") as mock_get:
            grid_mod.process_grid_image_tasks(app=None)

        mock_resolve.assert_not_called()
        mock_get.assert_not_called()
        mock_success.assert_called_once()
        # 挡板任务的 try_count / PROCESSING 等原有行为不变
        mock_increment.assert_called_once_with(task.task_key, task.updated_at, expected_try_count)
        self.assertEqual(task.try_count, 2)

    def test_try_count_timeout_clears_session_marker(self):
        """因超过最大尝试次数终止时，顺带清掉会话等待起始时刻。"""
        task = _make_task(try_count=121, max_attempts=120)
        grid_mod._session_unavailable_since[task.task_key] = time.time()

        calls = self._poll([task], _session(OK))

        kwargs = calls.update.call_args.kwargs
        self.assertEqual(kwargs["status"], grid_mod.GridImageTaskStatus.TIMEOUT)
        self.assertNotIn(task.task_key, grid_mod._session_unavailable_since)
        calls.get.assert_not_called()


class TestAuthFailureStreakStillGuardsRace(_GridSessionHarness):
    """解析成功后 token 恰好被删（竞态）：连续 401 的兜底终止逻辑保持不变。"""

    def test_consecutive_401_terminates_even_with_session_ok(self):
        task = _make_task()
        response = MagicMock()
        response.raise_for_status.side_effect = requests.HTTPError(
            "401 Error", response=SimpleNamespace(status_code=401)
        )

        for _ in range(GridConfig.AUTH_FAILURE_TERMINATION_LIMIT):
            calls = self._poll([task], _session(OK), response=response)

        statuses = [
            call.kwargs.get("status") for call in calls.update.call_args_list
        ]
        self.assertIn(grid_mod.GridImageTaskStatus.FAILED, statuses)


if __name__ == "__main__":
    unittest.main()
