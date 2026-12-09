"""后台任务会话解析（services/background_session_service.py）的单元测试。

背景（2026-12-06 批次 2903）：批次调度器与宫格 worker 复用创建任务那一刻的
auth_token 快照，而系统是单会话语义（重新登录/登出/改密/禁用都会删旧 token）。
批次排队 23 分钟期间用户重新登录，轮到它时快照已失效，首个请求即 401，整批判死。

验证点：
1. 解析结果三态——账号不存在/非正常状态为 FORBIDDEN，无有效 token 为 WAITING，
   状态正常且有 token 为 OK 并带回 token；
2. 先校验用户状态再取 token：被禁用账号即使残留 token 也不得继续；
3. 批次提交凭证优先取本轮解析出的当前会话，未解析时回落到快照列。
"""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from config.constant import StoryboardAutoGenerateConstants, UserStatus
import services.background_session_service as svc


@pytest.fixture()
def session_models(monkeypatch):
    """替换用户/令牌模型，返回可编程的替身。"""
    users = SimpleNamespace(get_by_id=MagicMock(return_value=None))
    tokens = SimpleNamespace(get_token_by_user_id=MagicMock(return_value=None))
    monkeypatch.setattr(svc, "UsersModel", users)
    monkeypatch.setattr(svc, "UserTokensModel", tokens)
    return SimpleNamespace(users=users, tokens=tokens)


def _user(status=UserStatus.NORMAL):
    return SimpleNamespace(id=7, status=status)


def test_ok_returns_current_token(session_models):
    session_models.users.get_by_id.return_value = _user()
    session_models.tokens.get_token_by_user_id.return_value = "fresh-token"

    session = svc.resolve_background_session(7)

    assert session.state == StoryboardAutoGenerateConstants.SESSION_STATE_OK
    assert session.auth_token == "fresh-token"


def test_waiting_when_user_has_no_valid_token(session_models):
    """登出/被顶号后尚未重新登录：返回 WAITING，调用方应等待而非判死。"""
    session_models.users.get_by_id.return_value = _user()
    session_models.tokens.get_token_by_user_id.return_value = None

    session = svc.resolve_background_session(7)

    assert session.state == StoryboardAutoGenerateConstants.SESSION_STATE_WAITING
    assert session.auth_token is None


def test_waiting_when_token_is_blank(session_models):
    session_models.users.get_by_id.return_value = _user()
    session_models.tokens.get_token_by_user_id.return_value = "   "

    session = svc.resolve_background_session(7)

    assert session.state == StoryboardAutoGenerateConstants.SESSION_STATE_WAITING


def test_forbidden_when_user_missing(session_models):
    session_models.users.get_by_id.return_value = None

    session = svc.resolve_background_session(7)

    assert session.state == StoryboardAutoGenerateConstants.SESSION_STATE_FORBIDDEN


def test_token_is_stripped(session_models):
    session_models.users.get_by_id.return_value = _user()
    session_models.tokens.get_token_by_user_id.return_value = "  fresh-token \n"

    session = svc.resolve_background_session(7)

    assert session.auth_token == "fresh-token"


@pytest.mark.parametrize("status", [UserStatus.DISABLED, UserStatus.PENDING])
def test_forbidden_for_non_normal_user_even_with_token(session_models, status):
    """被禁用/待审核账号即使残留 token 也必须终止：先校验状态，再取 token。"""
    session_models.users.get_by_id.return_value = _user(status)
    session_models.tokens.get_token_by_user_id.return_value = "leftover-token"

    session = svc.resolve_background_session(7)

    assert session.state == StoryboardAutoGenerateConstants.SESSION_STATE_FORBIDDEN
    session_models.tokens.get_token_by_user_id.assert_not_called()


@pytest.mark.parametrize("user_id", [0, None, -1])
def test_forbidden_for_invalid_user_id(session_models, user_id):
    session = svc.resolve_background_session(user_id)

    assert session.state == StoryboardAutoGenerateConstants.SESSION_STATE_FORBIDDEN
    session_models.users.get_by_id.assert_not_called()


def test_accepts_numeric_string_user_id(session_models):
    """grid_image_tasks.user_id 是 varchar 列，数字字符串必须照常解析。"""
    session_models.users.get_by_id.return_value = _user()
    session_models.tokens.get_token_by_user_id.return_value = "fresh-token"

    session = svc.resolve_background_session("7")

    assert session.state == StoryboardAutoGenerateConstants.SESSION_STATE_OK
    session_models.users.get_by_id.assert_called_once_with(7)


def test_job_session_token_prefers_bound_session_token():
    job = {"id": 88, "auth_token": "snapshot-token"}

    assert svc.job_session_token(job) == "snapshot-token"

    svc.bind_job_session_token(job, "fresh-token")

    assert svc.job_session_token(job) == "fresh-token"


def test_job_session_token_falls_back_to_snapshot_without_bound_token():
    """未经会话解析直接调用内部方法时回落到快照列，不因缺键而报错。"""
    assert svc.job_session_token({"id": 88}) == ""
    assert svc.job_session_token({"id": 88, "_session_auth_token": None, "auth_token": "snap"}) == "snap"
