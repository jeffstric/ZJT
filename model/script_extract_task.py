# -*- coding: utf-8 -*-
"""Script Extract Task Model - 剧本提取任务表（video_workflow 剧本提取节点）。

跨进程共享的任务状态表：gunicorn 多 worker 部署下，任务创建（POST）与状态
轮询（GET）可能落到不同进程，内存注册表会导致「任务不存在或已过期」404；
落库后任意 worker 均可查询状态，服务重启亦不再丢失已完成/失败的结果。

⚠️ 与其他任务表的区别（易混淆，修改前请确认目标表）：
  - tasks: ComfyUI 视频/图片生成轮询队列，task_id 为 int（指向 ai_tools.id）
  - agent_tasks: Agent 对话任务，task_id 为 UUID 字符串
  - async_tasks: 外部服务异步任务（RunningHub 等），有 implementation 字段
  - script_extract_task: 本表，视频→剧本提取（纯 LLM pipeline，进程内执行，
    状态跨进程共享；执行进程是否存活由租约 worker_id + lease_until 判定）
"""
import ctypes
import json
import logging
import os
import socket
import sys
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

import pymysql

from .database import execute_query, execute_update, execute_insert

logger = logging.getLogger(__name__)

_WORKER_ID_MAX_LEN = 64  # worker_id 列宽
_WORKER_UUID_LEN = 16


def _host_part(pid_len: int) -> str:
    """worker_id 的主机名段：超长时只截主机名，pid 与 uuid 始终完整保留。"""
    return socket.gethostname()[:_WORKER_ID_MAX_LEN - _WORKER_UUID_LEN - 2 - pid_len]


def new_worker_id() -> str:
    """生成执行进程标识 `{hostname}-{pid}-{uuid}`，用于任务租约。

    与 script_split_task 的租约令牌同思路：pid 标识进程实例，uuid 后缀保证同一
    进程内多次领取不共用标识（旧租约不会误伤新租约）。
    """
    pid_text = str(os.getpid())
    return f"{_host_part(len(pid_text))}-{pid_text}-{uuid.uuid4().hex[:_WORKER_UUID_LEN]}"


def _is_pid_alive(pid: int) -> bool:
    """探测进程是否存活。无法判定时一律返回 True（宁可晚释放，不可误杀）。"""
    if pid <= 0:
        return False
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except OSError:
            # PermissionError 等：进程存在但无权探测
            return True
        return True

    # ⚠️ Windows 上 os.kill(pid, 0) 不是探测：非 CTRL_* 信号会无条件 TerminateProcess，
    # 必须走 OpenProcess。
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    ERROR_ACCESS_DENIED = 5
    STILL_ACTIVE = 259
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    kernel32.GetExitCodeProcess.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong),
    ]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]

    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid)
    if not handle:
        # 进程存在但无权查询（如提权/系统进程）→ 视为存活
        return ctypes.get_last_error() == ERROR_ACCESS_DENIED
    try:
        exit_code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return True
        return exit_code.value == STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def is_worker_alive(worker_id: Optional[str]) -> Optional[bool]:
    """判断持有该租约的执行进程是否存活。

    返回 True / False；无法判定（worker_id 格式不符、非本机进程）返回 None，
    调用方须回退到租约过期判定——多主机共用一个库时，别的主机上的进程不能
    靠本机判断。
    """
    if not worker_id:
        return None
    try:
        host_part, pid_text, _suffix = worker_id.rsplit("-", 2)
        pid = int(pid_text)
    except ValueError:
        return None
    if not pid_text.isdigit() or host_part != _host_part(len(pid_text)):
        return None
    try:
        return _is_pid_alive(pid)
    except Exception:
        logger.warning("探测提取任务执行进程存活失败 worker=%s", worker_id, exc_info=True)
        return None


def _parse_json(value: Any) -> Any:
    """JSON 列经 pymysql 返回为 str，解析失败时容错返回原值。"""
    if isinstance(value, (dict, list)) or value is None:
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


class ScriptExtractTask:
    """剧本提取任务记录"""

    def __init__(self, **kwargs):
        self.task_id = kwargs.get('task_id')
        self.user_id = kwargs.get('user_id')
        self.status = kwargs.get('status', 'running')
        self.stage = kwargs.get('stage', 'frames')
        self.progress = _parse_json(kwargs.get('progress')) or {}
        self.error = kwargs.get('error')
        self.result = _parse_json(kwargs.get('result'))
        self.created_at = kwargs.get('created_at')
        self.updated_at = kwargs.get('updated_at')
        self.worker_id = kwargs.get('worker_id')
        self.lease_until = kwargs.get('lease_until')
        # DB 按其自身时钟算出的「租约是否已过期」（见 get_by_task_id）
        self.lease_expired = kwargs.get('lease_expired')

    def is_expired(self, ttl_seconds: int) -> bool:
        """running 任务的执行进程是否已失联，视为已过期。

        - 持租约的记录：只看租约是否过期（租约由心跳续期，与阶段推进无关）；
        - 无租约的历史记录（租约列上线前写入）：回退到「超过 ttl 未更新」。
        """
        if self.status != 'running':
            return False
        if self.lease_until is not None:
            if self.lease_expired is not None:
                return bool(self.lease_expired)
            # 无 DB 标记时（内存假模型）按应用时钟比较
            lease = self.lease_until
            if isinstance(lease, str):
                try:
                    lease = datetime.strptime(lease, '%Y-%m-%d %H:%M:%S')
                except ValueError:
                    lease = None
            if lease is not None:
                return datetime.now() > lease
            return False
        if self.updated_at is None:
            return False
        updated = self.updated_at
        if isinstance(updated, str):
            try:
                updated = datetime.strptime(updated, '%Y-%m-%d %H:%M:%S')
            except ValueError:
                return False
        return (datetime.now() - updated).total_seconds() > ttl_seconds


class ScriptExtractTaskModel:
    """剧本提取任务数据库操作（同步接口；异步上下文调用方需自行 to_thread 包装）"""

    @staticmethod
    def create(task_id: str, user_id: int, stage: str, worker_id: Optional[str] = None,
               lease_seconds: Optional[int] = None) -> int:
        """创建任务记录（可同时写入执行进程租约）"""
        sql = """
            INSERT INTO script_extract_task
                (task_id, user_id, status, stage, progress, worker_id, lease_until)
            VALUES (%s, %s, 'running', %s, '{}', %s,
                    CASE WHEN %s IS NULL THEN NULL
                         ELSE DATE_ADD(NOW(), INTERVAL %s SECOND) END)
        """
        try:
            affected = execute_update(
                sql,
                (task_id, user_id, stage, worker_id, lease_seconds, lease_seconds),
            )
            logger.info(f"Created script extract task: task_id={task_id}, user={user_id}")
            return affected
        except pymysql.MySQLError as e:
            logger.error(f"Failed to create script extract task {task_id}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to create script extract task {task_id} (unexpected): {e}")
            raise

    @staticmethod
    def get_by_task_id(task_id: str) -> Optional[ScriptExtractTask]:
        """根据任务 ID 获取任务。

        租约是否过期由 DB 用自己的时钟计算（lease_expired）：lease_until 是 DB 的
        NOW() 生成的，若拿应用时钟去比，App 与 DB 主机之间的时钟偏差会直接吃掉
        判定余量（租约只有 2 分钟，远小于旧的 30 分钟 TTL）。
        """
        sql = """
            SELECT t.*,
                   (t.lease_until IS NOT NULL AND t.lease_until < NOW()) AS lease_expired
            FROM script_extract_task t
            WHERE t.task_id = %s
        """
        try:
            row = execute_query(sql, (task_id,), fetch_one=True)
            return ScriptExtractTask(**row) if row else None
        except pymysql.MySQLError as e:
            logger.error(f"Failed to get script extract task {task_id}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to get script extract task {task_id} (unexpected): {e}")
            raise

    @staticmethod
    def update(task_id: str, **fields: Any) -> int:
        """更新任务字段（status/stage/progress/error/result；progress/result 自动序列化为 JSON）"""
        allowed = ('status', 'stage', 'progress', 'error', 'result')
        sets, params = [], []
        for key in allowed:
            if key not in fields:
                continue
            value = fields[key]
            if key in ('progress', 'result') and value is not None and not isinstance(value, str):
                value = json.dumps(value, ensure_ascii=False)
            sets.append(f"{key} = %s")
            params.append(value)
        if not sets:
            return 0
        params.append(task_id)
        sql = f"UPDATE script_extract_task SET {', '.join(sets)} WHERE task_id = %s"
        try:
            return execute_update(sql, tuple(params))
        except pymysql.MySQLError as e:
            logger.error(f"Failed to update script extract task {task_id}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to update script extract task {task_id} (unexpected): {e}")
            raise

    @staticmethod
    def renew_lease(task_id: str, worker_id: str, lease_seconds: int) -> int:
        """续租：执行进程心跳。lease_until 前移，updated_at 随之刷新。

        带 worker_id 条件，避免旧进程（或同名任务的旧租约）续期他人的任务。
        """
        sql = """
            UPDATE script_extract_task
            SET lease_until = DATE_ADD(NOW(), INTERVAL %s SECOND)
            WHERE task_id = %s AND worker_id = %s AND status = 'running'
        """
        try:
            return execute_update(sql, (lease_seconds, task_id, worker_id))
        except pymysql.MySQLError as e:
            logger.error(f"Failed to renew lease for script extract task {task_id}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to renew lease for script extract task {task_id} (unexpected): {e}")
            raise

    @staticmethod
    def get_running_by_user(user_id: int, stale_seconds: int) -> Optional[ScriptExtractTask]:
        """获取用户当前活跃（未过期）的 running 任务；过期 running 视为失联，不算占用。

        占用判定以租约为准：
          - 持有效租约（lease_until >= NOW()）→ 存活，占用；
          - 租约已过期（lease_until < NOW()）→ 执行进程失联，不占用；
          - 无租约的历史记录（lease_until IS NULL）→ 回退 updated_at 判定。
        """
        sql = """
            SELECT * FROM script_extract_task
            WHERE user_id = %s AND status = 'running'
              AND (
                    (lease_until IS NOT NULL AND lease_until >= NOW())
                 OR (lease_until IS NULL AND updated_at >= NOW() - INTERVAL %s SECOND)
              )
            ORDER BY created_at DESC
            LIMIT 1
        """
        try:
            row = execute_query(sql, (user_id, stale_seconds), fetch_one=True)
            return ScriptExtractTask(**row) if row else None
        except pymysql.MySQLError as e:
            logger.error(f"Failed to get running script extract task for user {user_id}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to get running script extract task for user {user_id} (unexpected): {e}")
            raise

    @staticmethod
    def mark_stale_running_failed(user_id: int, stale_seconds: int, error: str) -> int:
        """把用户失联的 running 任务标记为失败，释放并发占用。

        失联判定：租约已过期（lease_until < NOW()）即为失联；无租约的历史记录
        回退到 updated_at 超期判定。持有效租约的任务（执行进程仍存活并续租）
        不受影响——避免 LLM 长阶段把仍在跑的任务误判为失联而释放占用、导致双跑。
        """
        sql = """
            UPDATE script_extract_task
            SET status = 'failed', stage = 'done', error = %s
            WHERE user_id = %s AND status = 'running'
              AND (
                    (lease_until IS NOT NULL AND lease_until < NOW())
                 OR (lease_until IS NULL AND updated_at < NOW() - INTERVAL %s SECOND)
              )
        """
        try:
            affected = execute_update(sql, (error, user_id, stale_seconds))
            if affected:
                logger.warning(
                    f"Marked {affected} stale running script extract task(s) as failed for user {user_id}"
                )
            return affected
        except pymysql.MySQLError as e:
            logger.error(f"Failed to mark stale tasks failed for user {user_id}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to mark stale tasks failed for user {user_id} (unexpected): {e}")
            raise

    @staticmethod
    def release_orphan_running_tasks(error: str, null_lease_stale_seconds: int = 1800) -> int:
        """释放执行进程已不存在的 running 任务（服务启动时调用），返回释放条数。

        服务重启会打断进程内的提取后台任务，但 DB 记录仍在并占住单飞锁。两类
        记录视为孤儿：
          1. 无有效租约：lease_until 已过期；或 lease_until 为 NULL 且 updated_at
             冻结超过 null_lease_stale_seconds——新代码领任务必写租约，NULL 只剩
             租约上线前的历史记录与**滚动发布/混跑窗口内旧版本 worker 正在跑的
             任务**（旧代码不写租约但会推进阶段）。后者 updated_at 仍新鲜，加
             年龄门槛（取旧版失联 TTL 口径）避免误杀在跑任务（2026-12-09 审查
             修复：此前 NULL 一律判死，旧 worker 的任务被标 failed 后其 pipeline
             跑完还会把 failed 行覆盖回 success）；
          2. 租约仍有效，但 is_worker_alive 判定其执行进程已不存在——重启瞬间被
             打断的任务租约还没到期，只等租约过期的话，用户重启后最长仍会被
             单飞锁挡 LEASE_SECONDS。

        无法判定进程存活的（多主机部署下别的主机的进程、gunicorn 平滑重启中仍
        存活的旧 worker）一律不动，交给租约过期兜底，避免误杀。
        """
        released = 0
        try:
            released += execute_update(
                """
                UPDATE script_extract_task
                SET status = 'failed', stage = 'done', error = %s
                WHERE status = 'running'
                  AND (
                        lease_until < NOW()
                     OR (lease_until IS NULL AND updated_at < NOW() - INTERVAL %s SECOND)
                  )
                """,
                (error, int(null_lease_stale_seconds)),
            )
            rows = execute_query(
                """
                SELECT task_id, worker_id FROM script_extract_task
                WHERE status = 'running' AND worker_id IS NOT NULL
                  AND lease_until >= NOW()
                """,
                fetch_all=True,
            ) or []
            dead_ids = [
                row["task_id"] for row in rows
                if is_worker_alive(row.get("worker_id")) is False
            ]
            if dead_ids:
                placeholders = ", ".join(["%s"] * len(dead_ids))
                released += execute_update(
                    f"""
                    UPDATE script_extract_task
                    SET status = 'failed', stage = 'done', error = %s
                    WHERE status = 'running' AND task_id IN ({placeholders})
                    """,
                    (error, *dead_ids),
                )
        except pymysql.MySQLError as e:
            logger.error(f"Failed to release orphan script extract tasks: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to release orphan script extract tasks (unexpected): {e}")
            raise

        if released:
            logger.warning(
                "Released %d orphan running script extract task(s) on startup: %s",
                released, error,
            )
        return released

    @staticmethod
    def cleanup_expired(ttl_seconds: int, limit: int = 500) -> int:
        """惰性清理超过 TTL 的历史记录（含失联 running），防表膨胀。"""
        sql = """
            DELETE FROM script_extract_task
            WHERE updated_at < NOW() - INTERVAL %s SECOND
            ORDER BY updated_at ASC
            LIMIT %s
        """
        try:
            affected = execute_update(sql, (ttl_seconds, limit))
            if affected:
                logger.info(f"Cleaned up {affected} expired script extract task(s)")
            return affected
        except pymysql.MySQLError as e:
            logger.error(f"Failed to cleanup expired script extract tasks: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to cleanup expired script extract tasks (unexpected): {e}")
            raise

    @staticmethod
    def list_recent_by_user(user_id: int, limit: int = 10) -> List[ScriptExtractTask]:
        """获取用户最近任务（运维/排查用）。"""
        sql = """
            SELECT * FROM script_extract_task
            WHERE user_id = %s
            ORDER BY created_at DESC
            LIMIT %s
        """
        try:
            rows = execute_query(sql, (user_id, limit), fetch_all=True)
            return [ScriptExtractTask(**row) for row in rows] if rows else []
        except pymysql.MySQLError as e:
            logger.error(f"Failed to list script extract tasks for user {user_id}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to list script extract tasks for user {user_id} (unexpected): {e}")
            raise


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS `script_extract_task` (
  `task_id` varchar(64) NOT NULL COMMENT '任务ID（uuid hex）',
  `user_id` int NOT NULL COMMENT '用户 ID',
  `status` varchar(20) NOT NULL DEFAULT 'running' COMMENT '任务状态：running/success/failed',
  `stage` varchar(20) NOT NULL DEFAULT 'frames' COMMENT '当前阶段：frames/audio/asr/llm/done',
  `progress` json DEFAULT NULL COMMENT '进度明细（如 ASR 分段完成数）',
  `error` text COMMENT '错误信息',
  `result` json DEFAULT NULL COMMENT '提取结果（剧本 + 元信息）',
  `created_at` datetime DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `updated_at` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `worker_id` varchar(64) DEFAULT NULL COMMENT '执行进程标识（hostname-pid-uuid），持租约者',
  `lease_until` datetime DEFAULT NULL COMMENT '租约到期时间，NULL 或过期视为执行进程已失联',
  PRIMARY KEY (`task_id`),
  KEY `idx_user_status` (`user_id`, `status`),
  KEY `idx_updated_at` (`updated_at`),
  KEY `idx_script_extract_lease` (`status`, `lease_until`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='剧本提取任务表（跨进程共享状态）';
"""
