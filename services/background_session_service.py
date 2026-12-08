"""后台任务会话解析：按任务归属用户取「当前有效会话」，替代创建时刻的 token 快照。

背景（2026-12-06 批次 2903）：批次调度器与宫格 worker 把用户发起任务那一刻的
auth_token 快照进任务行，之后每次提交/轮询都复用它。而系统是单会话语义——
重新登录、登出、改密、管理员禁用都会删除旧 token。批次在调度队列里排队 23 分钟
期间用户重新登录，轮到它时快照 token 已失效，首个请求即 401，整批 7 项被判死。

本模块是批次调度器与宫格 worker 的公共咽喉，返回三种状态：

- ``OK``       用户状态正常且有有效 token，调用方以该 token 继续推进；
- ``WAITING``  用户当前没有任何有效 token（登出/被顶号后尚未重新登录），
               调用方应让任务原地等待，不得判死；
- ``FORBIDDEN`` 用户不存在或已被禁用/待审核，调用方应终止任务。

任务均以 user_id 归属，以其当前会话身份推进等价于「用户继续执行自己发起的任务」，
不构成越权；计费仍落在同一用户上。
"""
import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional

from config.constant import StoryboardAutoGenerateConstants, UserStatus
from model.user_tokens import UserTokensModel
from model.users import UsersModel

logger = logging.getLogger(__name__)

# 批次 job dict 上的进程内键：本轮 tick 解析出的当前会话 token（不落库）。
# 提交点经 job_session_token 读取；未经会话解析直接调用内部方法时回落到快照列。
_JOB_SESSION_TOKEN_KEY = "_session_auth_token"


@dataclass(frozen=True)
class BackgroundSession:
    """resolve_background_session 的结果；仅 OK 态携带 auth_token。"""

    state: str
    auth_token: Optional[str] = None


def resolve_background_session(user_id: Any) -> BackgroundSession:
    """解析任务归属用户的当前有效会话。

    先校验用户状态再取 token：被禁用/待审核的账号即使残留 token 也不得继续消耗算力。
    每次调用两条主键查询，调用方应在单轮内按 user_id 去重；不做跨轮缓存，保证
    用户重新登录后下一轮即恢复。
    """
    constants = StoryboardAutoGenerateConstants
    uid = int(user_id or 0)
    if uid <= 0:
        return BackgroundSession(constants.SESSION_STATE_FORBIDDEN)

    user = UsersModel.get_by_id(uid)
    if user is None or int(getattr(user, "status", 0) or 0) != UserStatus.NORMAL:
        return BackgroundSession(constants.SESSION_STATE_FORBIDDEN)

    token = str(UserTokensModel.get_token_by_user_id(uid) or "").strip()
    if not token:
        return BackgroundSession(constants.SESSION_STATE_WAITING)
    return BackgroundSession(constants.SESSION_STATE_OK, token)


def bind_job_session_token(job: Dict[str, Any], auth_token: Optional[str]) -> None:
    """把本轮解析出的会话 token 挂到批次 job 上，供后续提交点读取。"""
    job[_JOB_SESSION_TOKEN_KEY] = auth_token


def job_session_token(job: Dict[str, Any]) -> str:
    """批次提交凭证：优先本轮解析出的当前会话 token，未解析时回落到创建时快照。"""
    return str(job.get(_JOB_SESSION_TOKEN_KEY) or job.get("auth_token") or "")


__all__ = [
    "BackgroundSession",
    "bind_job_session_token",
    "job_session_token",
    "resolve_background_session",
]
