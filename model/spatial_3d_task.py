"""Spatial 3D task model - 异步 3D 空间生成任务（spatial_prompt -> three_scene_code）。

见 storyboard_spatial_prompt_plan.md（P2，D2）：拆分发布完即返回，3D 代码由
后台任务逐镜生成、审核、patch 写回 storyboard_scene.prompt_json。本表是
异步 3D 的根任务表，承载进度、租约与逐镜状态；租约/看门狗沿用
script_split_task 的模式（SpatialPromptConstants.TASK_LEASE_SECONDS）。

单镜生成/审核的实现在 services/spatial_3d_task_service.py（调度）与
enterprise/services/storyboard_spatial/（生成契约与 3D-vs-意图审核）。
"""
import json
import logging
import os
import socket
import uuid
from typing import Any, Dict, List, Optional

from config.constant import SpatialPromptConstants
from .database import (
    execute_query,
    execute_insert,
    execute_update,
    transaction,
    execute_query_in_transaction,
    execute_update_in_transaction,
)

logger = logging.getLogger(__name__)


def _get_worker_id() -> str:
    """为每次 claim 生成唯一租约令牌，避免旧步骤操作新租约。"""
    suffix = uuid.uuid4().hex[:16]
    prefix = f"{socket.gethostname()}-{os.getpid()}"
    return f"{prefix[:47]}-{suffix}"[:64]


def _load_json(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


class Spatial3dTask:
    """Spatial3dTask entity class."""

    def __init__(self, **kwargs):
        self.id = kwargs.get('id')
        self.storyboard_id = kwargs.get('storyboard_id')
        self.user_id = kwargs.get('user_id')
        self.script_split_task_id = kwargs.get('script_split_task_id')
        self.status = kwargs.get('status') or SpatialPromptConstants.STATUS_QUEUED
        self.phase = kwargs.get('phase')
        self.total_shots = kwargs.get('total_shots') or 0
        self.done_shots = kwargs.get('done_shots') or 0
        self.failed_shots = kwargs.get('failed_shots') or 0
        self.progress_json = kwargs.get('progress_json')
        self.request_json = kwargs.get('request_json')
        self.config_json = kwargs.get('config_json')
        self.last_error_code = kwargs.get('last_error_code')
        self.last_error_message = kwargs.get('last_error_message')
        self.auth_token = kwargs.get('auth_token')
        self.active_key = kwargs.get('active_key')
        self.worker_id = kwargs.get('worker_id')
        self.lease_until = kwargs.get('lease_until')
        self.create_at = kwargs.get('create_at')
        self.update_at = kwargs.get('update_at')

    @property
    def progress(self) -> Dict[str, Any]:
        return _load_json(self.progress_json)

    @property
    def request(self) -> Dict[str, Any]:
        return _load_json(self.request_json)

    @property
    def config(self) -> Dict[str, Any]:
        return _load_json(self.config_json)


class Spatial3dTaskModel:
    """Spatial3dTask CRUD 与租约管理（全部同步 DB，worker 在 to_thread 中调用）。"""

    @staticmethod
    def _row_to_entity(row: Optional[Dict[str, Any]]) -> Optional[Spatial3dTask]:
        if not row:
            return None
        return Spatial3dTask(**row)

    @staticmethod
    def get_by_id(record_id: int) -> Optional[Spatial3dTask]:
        sql = "SELECT * FROM spatial_3d_task WHERE id = %s"
        try:
            rows = execute_query(sql, (int(record_id),), fetch_all=True) or []
            return Spatial3dTaskModel._row_to_entity(rows[0] if rows else None)
        except Exception as e:
            logger.error(f"Failed to get spatial_3d_task {record_id}: {e}")
            return None

    @staticmethod
    def get_active_by_storyboard(storyboard_id: int) -> Optional[Spatial3dTask]:
        """故事板的活跃（queued/running）任务；同板同时只允许一个。"""
        sql = (
            "SELECT * FROM spatial_3d_task WHERE storyboard_id = %s "
            "AND status IN (%s, %s) ORDER BY id DESC LIMIT 1"
        )
        try:
            rows = execute_query(
                sql,
                (int(storyboard_id),
                 SpatialPromptConstants.STATUS_QUEUED,
                 SpatialPromptConstants.STATUS_RUNNING),
                fetch_all=True,
            ) or []
            return Spatial3dTaskModel._row_to_entity(rows[0] if rows else None)
        except Exception as e:
            logger.error(f"Failed to get active spatial_3d_task for storyboard {storyboard_id}: {e}")
            return None

    @staticmethod
    def _active_key(storyboard_id: int) -> str:
        """同板唯一活跃任务的幂等键（终态置 NULL；MySQL 唯一索引允许多个 NULL）。"""
        return str(int(storyboard_id))

    @staticmethod
    def create_task(
        *,
        storyboard_id: int,
        user_id: int,
        script_split_task_id: Optional[int] = None,
        total_shots: int = 0,
        request: Optional[Dict[str, Any]] = None,
        config: Optional[Dict[str, Any]] = None,
        auth_token: Optional[str] = None,
    ) -> Optional[Spatial3dTask]:
        """创建任务；同板已有活跃任务时直接复用（幂等），返回现有任务。

        「同板同时只允许一个活跃任务」由 active_key 唯一索引保证
        （uk_spatial_3d_active_key）：active_key 取 storyboard_id 的字符串形态，
        任务进入终态时置 NULL（MySQL 唯一索引允许多个 NULL）。并发创建撞唯一
        约束时回查复用已有任务。
        """
        existing = Spatial3dTaskModel.get_active_by_storyboard(storyboard_id)
        if existing is not None:
            return existing
        sql = (
            "INSERT INTO spatial_3d_task "
            "(storyboard_id, user_id, script_split_task_id, status, phase, "
            "total_shots, request_json, config_json, auth_token, active_key) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
        )
        params = (
            int(storyboard_id),
            int(user_id),
            int(script_split_task_id) if script_split_task_id else None,
            SpatialPromptConstants.STATUS_QUEUED,
            SpatialPromptConstants.PHASE_PENDING,
            int(total_shots or 0),
            json.dumps(request or {}, ensure_ascii=False),
            json.dumps(config or {}, ensure_ascii=False),
            auth_token,
            Spatial3dTaskModel._active_key(storyboard_id),
        )
        try:
            new_id = execute_insert(sql, params)
            logger.info(
                "Created spatial_3d_task for storyboard %s (id=%s, shots=%s)",
                storyboard_id, new_id, total_shots,
            )
            return Spatial3dTaskModel.get_by_id(new_id) if new_id else None
        except Exception as e:
            # 并发创建撞 active_key 唯一约束时回查复用
            logger.warning(
                "Failed to create spatial_3d_task for storyboard %s: %s",
                storyboard_id, e,
            )
            return Spatial3dTaskModel.get_active_by_storyboard(storyboard_id)

    @staticmethod
    def update_status(
        record_id: int,
        status: str,
        *,
        phase: Optional[str] = None,
        error_code: Optional[str] = None,
        error_message: Optional[str] = None,
    ) -> int:
        """更新状态；进入终态时清 worker_id/lease_until 与 active_key。"""
        set_clauses = ["status = %s", "worker_id = NULL", "lease_until = NULL"]
        params: List[Any] = [status]
        if status in SpatialPromptConstants.TERMINAL_STATUSES:
            # 终态释放同板唯一活跃键：该板可以再次入队新任务
            set_clauses.append("active_key = NULL")
        if phase is not None:
            set_clauses.append("phase = %s")
            params.append(phase)
        if error_code is not None:
            set_clauses.append("last_error_code = %s")
            params.append(error_code)
        if error_message is not None:
            message = str(error_message)[:1000]
            set_clauses.append("last_error_message = %s")
            params.append(message)
        params.append(int(record_id))
        sql = f"UPDATE spatial_3d_task SET {', '.join(set_clauses)} WHERE id = %s"
        try:
            affected = execute_update(sql, tuple(params))
            logger.info(
                "Updated spatial_3d_task %s status=%s phase=%s error=%s",
                record_id, status, phase, error_code,
            )
            return affected
        except Exception as e:
            logger.error(f"Failed to update spatial_3d_task {record_id}: {e}")
            raise

    @staticmethod
    def save_progress(
        record_id: int,
        *,
        progress: Optional[Dict[str, Any]] = None,
        total_shots: Optional[int] = None,
        done_shots: Optional[int] = None,
        failed_shots: Optional[int] = None,
        phase: Optional[str] = None,
        config: Optional[Dict[str, Any]] = None,
    ) -> int:
        """保存进度/逐镜状态快照（worker 每处理完一镜调用一次）。"""
        set_clauses: List[str] = []
        params: List[Any] = []
        if progress is not None:
            set_clauses.append("progress_json = %s")
            params.append(json.dumps(progress, ensure_ascii=False))
        if total_shots is not None:
            set_clauses.append("total_shots = %s")
            params.append(int(total_shots))
        if done_shots is not None:
            set_clauses.append("done_shots = %s")
            params.append(int(done_shots))
        if failed_shots is not None:
            set_clauses.append("failed_shots = %s")
            params.append(int(failed_shots))
        if phase is not None:
            set_clauses.append("phase = %s")
            params.append(phase)
        if config is not None:
            set_clauses.append("config_json = %s")
            params.append(json.dumps(config, ensure_ascii=False))
        if not set_clauses:
            return 0
        params.append(int(record_id))
        sql = f"UPDATE spatial_3d_task SET {', '.join(set_clauses)} WHERE id = %s"
        try:
            return execute_update(sql, tuple(params))
        except Exception as e:
            logger.error(f"Failed to save spatial_3d_task progress {record_id}: {e}")
            raise

    @staticmethod
    def claim_next_task(lease_seconds: Optional[int] = None) -> Optional[Spatial3dTask]:
        """原子领取一个可执行任务并写入租约（事务 + FOR UPDATE，同 script_split_task）。

        契约（移植时曾丢失，2026-12-15 复核修复）：
        - 可领取：queued **或 running 中间态**，且租约未持有/已过期
          （lease_until IS NULL OR < NOW()）。⚠️ 必须显式处理 lease_until IS NULL：
          MySQL 中 NULL < NOW() 求值为 NULL（falsy），只写 lease_until < NOW()
          会让 release_lease 置空后的任务永远无法被回收。
        - 中间态必须可领取：本服务一 tick 只推进一镜，推进完 release_lease 只清
          租约、不改状态；首次领取已把状态置为 running，若 claim 只认 queued，
          多镜任务会永久停在「running 1/N」，其余镜永不生成。
        - FOR UPDATE 行锁：同一行不会被两个 worker 同时领走（否则同一镜重复
          生成 = 双倍 LLM 费用 + progress 互踩）。
        """
        lease_seconds = int(lease_seconds or SpatialPromptConstants.TASK_LEASE_SECONDS)
        worker_id = _get_worker_id()
        select_sql = (
            "SELECT id FROM spatial_3d_task "
            "WHERE status IN (%s, %s) "
            "  AND (lease_until IS NULL OR lease_until < NOW()) "
            "ORDER BY id ASC LIMIT 1 FOR UPDATE"
        )
        update_sql = (
            "UPDATE spatial_3d_task "
            "SET status = %s, phase = %s, worker_id = %s, "
            "lease_until = DATE_ADD(NOW(), INTERVAL %s SECOND) "
            "WHERE id = %s AND status IN (%s, %s) "
            "  AND (lease_until IS NULL OR lease_until < NOW())"
        )
        try:
            with transaction() as conn:
                row = execute_query_in_transaction(
                    conn, select_sql,
                    (SpatialPromptConstants.STATUS_QUEUED,
                     SpatialPromptConstants.STATUS_RUNNING),
                    fetch_one=True,
                )
                if not row:
                    return None
                task_id = int(row["id"] if isinstance(row, dict) else row[0])
                affected = execute_update_in_transaction(conn, update_sql, (
                    SpatialPromptConstants.STATUS_RUNNING,
                    SpatialPromptConstants.PHASE_GENERATING,
                    worker_id,
                    lease_seconds,
                    task_id,
                    SpatialPromptConstants.STATUS_QUEUED,
                    SpatialPromptConstants.STATUS_RUNNING,
                ))
                if not affected:
                    return None
            return Spatial3dTaskModel.get_by_id(task_id)
        except Exception as e:
            logger.error(f"Failed to claim spatial_3d_task: {e}")
            return None

    @staticmethod
    def release_lease(record_id: int, worker_id: str) -> int:
        """释放租约（owner-checked；任务状态不变）。"""
        sql = (
            "UPDATE spatial_3d_task SET worker_id = NULL, lease_until = NULL "
            "WHERE id = %s AND worker_id = %s"
        )
        try:
            return execute_update(sql, (int(record_id), worker_id))
        except Exception as e:
            logger.error(f"Failed to release spatial_3d_task lease {record_id}: {e}")
            return 0

    @staticmethod
    def renew_lease(record_id: int, worker_id: str) -> bool:
        """续租（owner-checked）；失败返回 False（租约已被回收/抢占）。"""
        sql = (
            "UPDATE spatial_3d_task "
            "SET lease_until = DATE_ADD(NOW(), INTERVAL %s SECOND) "
            "WHERE id = %s AND worker_id = %s AND status = %s"
        )
        try:
            affected = execute_update(sql, (
                int(SpatialPromptConstants.TASK_LEASE_SECONDS),
                int(record_id),
                worker_id,
                SpatialPromptConstants.STATUS_RUNNING,
            ))
            return bool(affected)
        except Exception as e:
            logger.error(f"Failed to renew spatial_3d_task lease {record_id}: {e}")
            return False


# ==================== CREATE_TABLE_SQL ====================
CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS `spatial_3d_task` (
    `id` BIGINT NOT NULL AUTO_INCREMENT COMMENT 'Primary key',
    `storyboard_id` BIGINT NOT NULL COMMENT '所属故事板 ID（storyboard.id）',
    `user_id` BIGINT NOT NULL COMMENT '发起用户 ID（鉴权/商业授权门复核）',
    `script_split_task_id` BIGINT DEFAULT NULL COMMENT '来源拆分任务 ID（手动重建时为空）',
    `status` VARCHAR(24) NOT NULL DEFAULT 'queued' COMMENT 'queued/running/completed/failed/cancelled',
    `phase` VARCHAR(32) DEFAULT NULL COMMENT 'pending/generating/auditing/done',
    `total_shots` INT NOT NULL DEFAULT 0 COMMENT '本板待生成 3D 的分镜总数',
    `done_shots` INT NOT NULL DEFAULT 0 COMMENT '已成功写回 three_scene_code 的分镜数',
    `failed_shots` INT NOT NULL DEFAULT 0 COMMENT '重试耗尽仍未生成的分镜数',
    `progress_json` LONGTEXT DEFAULT NULL COMMENT '逐镜状态快照 JSON（{scene_id: {state, attempts, error_code}}）',
    `request_json` LONGTEXT DEFAULT NULL COMMENT '生成请求参数 JSON（model/model_id/vendor_id/选项）',
    `config_json` LONGTEXT DEFAULT NULL COMMENT '任务运行配置 JSON（写回前 update_at 快照等）',
    `last_error_code` VARCHAR(64) DEFAULT NULL COMMENT '最近错误码（见 SpatialPromptConstants.ERROR_*）',
    `last_error_message` VARCHAR(1024) DEFAULT NULL COMMENT '最近错误消息',
    `auth_token` VARCHAR(512) DEFAULT NULL COMMENT '用户 token（LLM 记费用），不输出到日志/响应',
    `active_key` VARCHAR(64) DEFAULT NULL COMMENT '同板唯一活跃任务幂等键（storyboard_id 字符串）；终态置 NULL',
    `worker_id` VARCHAR(128) DEFAULT NULL COMMENT '当前持租 worker 令牌（hostname-pid-uuid）',
    `lease_until` DATETIME DEFAULT NULL COMMENT '租约到期时间；过期可被其他 worker 回收',
    `create_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY `uk_spatial_3d_active_key` (`active_key`),
    INDEX `idx_storyboard_status` (`storyboard_id`, `status`),
    INDEX `idx_status_lease` (`status`, `lease_until`),
    INDEX `idx_user_id` (`user_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='分镜异步 3D 空间生成任务（spatial_prompt -> three_scene_code）';
"""

__all__ = [
    "Spatial3dTask",
    "Spatial3dTaskModel",
    "CREATE_TABLE_SQL",
]
