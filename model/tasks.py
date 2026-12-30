"""
Tasks Model - ComfyUI 视频/图片生成任务调度队列

⚠️ 与其他任务表的区别（易混淆，修改前请确认目标表）：
  - tasks: 本表，ComfyUI 视频/图片生成轮询队列，task_id 为 int（指向 ai_tools.id）
  - agent_tasks: Agent 对话任务（跨进程共享），task_id 为 UUID 字符串
  - async_tasks: 外部服务异步任务（RunningHub 等），有 implementation 字段
  - grid_image_tasks: 宫格生图专用轮询，有 CANCELLED/DOWNLOAD_FAILED 状态
"""
from typing import Collection, List, Optional, Dict, Any, Union
from .database import execute_query, execute_update, execute_insert, execute_insert_in_transaction
from config.constant import (
    TASK_STATUS_QUEUED,
    TASK_STATUS_PROCESSING
)
import logging

logger = logging.getLogger(__name__)


class Task:
    """ComfyUI 任务调度队列记录（非通用任务模型）"""
    
    def __init__(self, **kwargs):
        self.id = kwargs.get('id')
        self.task_type = kwargs.get('task_type')
        self.task_id = kwargs.get('task_id')
        self.try_count = kwargs.get('try_count', 0)
        # 提交阶段「请求未送达上游」的连续失败次数（与 try_count 分开计，见
        # task/visual_task.py _count_submit_not_delivered）。迁移前的库没有该列，默认 0。
        self.submit_retry_count = kwargs.get('submit_retry_count', 0) or 0
        self.status = kwargs.get('status', TASK_STATUS_QUEUED)
        self.next_trigger = kwargs.get('next_trigger')
        self.created_at = kwargs.get('created_at')
        self.updated_at = kwargs.get('updated_at')
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary"""
        return {
            'id': self.id,
            'task_type': self.task_type,
            'task_id': self.task_id,
            'try_count': self.try_count,
            'submit_retry_count': self.submit_retry_count,
            'status': self.status,
            'next_trigger': self.next_trigger.isoformat() if self.next_trigger else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }


class TasksModel:
    """Tasks database operations"""
    
    @staticmethod
    def create(
        task_type: str,
        task_id: int,
        try_count: int = 0,
        status: int = TASK_STATUS_QUEUED
    ) -> int:
        """
        Create a new task record
        
        Args:
            task_type: Task type
            task_id: Task ID
            try_count: Failure retry count (default: 0)
            status: Status (TASK_STATUS_QUEUED-队列中, TASK_STATUS_PROCESSING-处理中, TASK_STATUS_COMPLETED-处理完成, TASK_STATUS_FAILED-处理失败, default: TASK_STATUS_QUEUED)
            next_trigger: Next execution time (optional)
        
        Returns:
            Inserted record ID
        """
        sql = """
            INSERT INTO tasks 
            (task_type, task_id, try_count, status)
            VALUES (%s, %s, %s, %s)
        """
        params = (task_type, task_id, try_count, status)
        
        try:
            record_id = execute_insert(sql, params)
            logger.info(f"Created task record with ID: {record_id}")
            return record_id
        except Exception as e:
            logger.error(f"Failed to create task record: {e}")
            raise

    @staticmethod
    def create_in_transaction(
        conn,
        task_type: str,
        task_id: int,
        try_count: int = 0,
        status: int = TASK_STATUS_QUEUED
    ) -> int:
        """
        ⚠️ 仅供事务型原子配音提交内部调用，禁止在此 conn 上执行网络/文件/TTS 等慢操作。

        事务必须保持毫秒级短事务。禁止在持有 conn 期间做 HTTP/文件/IO/sleep 等
        可能超过 ~50ms 的操作，否则行锁长期持有会阻塞并发更新。
        见 docs/storyboard/storyboard_auto_voiceover_after_split_design.md §8.1。

        SQL 与参数与 create() 完全一致，仅换 execute_insert_in_transaction。
        """
        sql = """
            INSERT INTO tasks
            (task_type, task_id, try_count, status)
            VALUES (%s, %s, %s, %s)
        """
        params = (task_type, task_id, try_count, status)
        return execute_insert_in_transaction(conn, sql, params)

    @staticmethod
    def get_by_id(record_id: int) -> Optional[Task]:
        """
        Get task record by ID
        
        Args:
            record_id: Record ID
        
        Returns:
            Task object or None
        """
        sql = "SELECT * FROM tasks WHERE id = %s"
        
        try:
            result = execute_query(sql, (record_id,), fetch_one=True)
            if result:
                return Task(**result)
            return None
        except Exception as e:
            logger.error(f"Failed to get task record by ID {record_id}: {e}")
            raise
    
    @staticmethod
    def get_by_task_id(task_id: int) -> Optional[Task]:
        """
        Get task record by task ID
        
        Args:
            task_id: Task ID
        
        Returns:
            Task object or None
        """
        sql = "SELECT * FROM tasks WHERE task_id = %s"
        
        try:
            result = execute_query(sql, (task_id,), fetch_one=True)
            if result:
                return Task(**result)
            return None
        except Exception as e:
            logger.error(f"Failed to get task record by task_id {task_id}: {e}")
            raise

    @staticmethod
    def get_by_type_and_task_id(task_type: str, task_id: int) -> Optional['Task']:
        """
        Get task record by (task_type, task_id).

        tasks 表混存多种业务行（generate_video 的 task_id=ai_tools.id、
        compose_job 的 task_id=compose_jobs.id），各业务表 id 独立自增、
        数值可重合；只按 task_id 查询/更新会撞号误中无关任务，必须带
        task_type 过滤后再按主键操作。

        Args:
            task_type: Task type
            task_id: Task ID (business record id)

        Returns:
            Task object or None
        """
        sql = "SELECT * FROM tasks WHERE task_type = %s AND task_id = %s"

        try:
            result = execute_query(sql, (task_type, task_id), fetch_one=True)
            if result:
                return Task(**result)
            return None
        except Exception as e:
            logger.error(
                f"Failed to get task record by task_type={task_type} task_id={task_id}: {e}")
            raise

    @staticmethod
    def list_by_type(
        task_type: str,
        page: int = 1,
        page_size: int = 20,
        order_by: str = 'created_at',
        order_direction: str = 'DESC'
    ) -> Dict[str, Any]:
        """
        Get task records list by task type with pagination
        
        Args:
            task_type: Task type
            page: Page number (starting from 1)
            page_size: Number of records per page
            order_by: Order by field (created_at, updated_at, next_trigger, id)
            order_direction: Order direction (ASC, DESC)
        
        Returns:
            Dictionary with 'total', 'page', 'page_size', 'data' keys
        """
        valid_order_fields = ['id', 'created_at', 'updated_at', 'next_trigger']
        valid_directions = ['ASC', 'DESC']
        
        if order_by not in valid_order_fields:
            order_by = 'created_at'
        if order_direction.upper() not in valid_directions:
            order_direction = 'DESC'
        
        count_sql = "SELECT COUNT(*) as total FROM tasks WHERE task_type = %s"
        count_result = execute_query(count_sql, (task_type,), fetch_one=True)
        total = count_result['total'] if count_result else 0
        
        offset = (page - 1) * page_size
        data_sql = f"""
            SELECT * FROM tasks 
            WHERE task_type = %s
            ORDER BY {order_by} {order_direction}
            LIMIT %s OFFSET %s
        """
        
        try:
            results = execute_query(data_sql, (task_type, page_size, offset), fetch_all=True)
            tasks = [Task(**row).to_dict() for row in results] if results else []
            
            return {
                'total': total,
                'page': page,
                'page_size': page_size,
                'data': tasks
            }
        except Exception as e:
            logger.error(f"Failed to list tasks for type {task_type}: {e}")
            raise
    
    @staticmethod
    def list_pending_tasks(limit: int = 100) -> List[Task]:
        """
        Get pending tasks that need to be executed (next_trigger <= now)
        
        Args:
            limit: Maximum number of tasks to return
        
        Returns:
            List of Task objects
        """
        sql = """
            SELECT * FROM tasks 
            WHERE next_trigger <= NOW()
            ORDER BY next_trigger ASC
            LIMIT %s
        """
        
        try:
            results = execute_query(sql, (limit,), fetch_all=True)
            tasks = [Task(**row) for row in results] if results else []
            return tasks
        except Exception as e:
            logger.error(f"Failed to list pending tasks: {e}")
            raise
    
    @staticmethod
    def list_by_type_and_status(
        task_type: str,
        status_list: List[int] = None,
        implementation_id: Union[int, Collection[int], None] = None,
        exclude_implementation_id: Union[int, Collection[int], None] = None,
        record_id: int = None,
    ) -> List[Task]:
        """按任务类型/状态取任务，可选按 ai_tools.implementation 分流。

        implementation_id / exclude_implementation_id 支持单个 int 或集合
        （list/tuple/set/frozenset；集合生成 IN / NOT IN 子句）。单值保持原
        SQL 形态不变，集合为仙宫云实现方多队列分流（112-115）新增。

        record_id 指定时按 tasks.id 限定单行（调度循环认领后的重查）：任务类型、
        活跃状态、next_trigger <= NOW()（数据库时钟）与实现方分流条件照常生效，
        任一不满足即返回空列表。按主键而非 task_id 定位，因为 tasks 表混存多种
        业务行，task_id 数值可重合（见 get_by_type_and_task_id）。
        """
        if status_list is None:
            status_list = [TASK_STATUS_QUEUED, TASK_STATUS_PROCESSING]

        def _as_tuple(value):
            if value is None or isinstance(value, int):
                return None, value
            ids = tuple(value)
            if not ids:
                return None, None  # 空集合视为无过滤，避免生成非法 IN ()
            return ids, None

        include_ids, include_single = _as_tuple(implementation_id)
        exclude_ids, exclude_single = _as_tuple(exclude_implementation_id)

        placeholders = ','.join(['%s'] * len(status_list))
        params = [task_type] + status_list
        if implementation_id is None and exclude_implementation_id is None:
            # 无过滤时保留原 SQL/参数契约，避免影响其他任务类型与测试 fake。
            sql = f"""
                SELECT * FROM tasks
                WHERE task_type = %s
                AND status IN ({placeholders})
                AND next_trigger <= NOW()
            """
            if record_id is not None:
                sql += " AND id = %s"
                params.append(record_id)
            sql += " ORDER BY created_at ASC"
        else:
            sql = f"""
                SELECT t.* FROM tasks t
                JOIN ai_tools a ON a.id = t.task_id
                WHERE t.task_type = %s
                AND t.status IN ({placeholders})
                AND t.next_trigger <= NOW()
            """
            if record_id is not None:
                sql += " AND t.id = %s"
                params.append(record_id)
            if include_single is not None:
                sql += " AND a.implementation = %s"
                params.append(include_single)
            elif include_ids is not None:
                in_placeholders = ','.join(['%s'] * len(include_ids))
                sql += f" AND a.implementation IN ({in_placeholders})"
                params.extend(include_ids)
            if exclude_single is not None:
                sql += " AND (a.implementation <> %s OR a.implementation IS NULL)"
                params.append(exclude_single)
            elif exclude_ids is not None:
                nin_placeholders = ','.join(['%s'] * len(exclude_ids))
                sql += f" AND (a.implementation NOT IN ({nin_placeholders}) OR a.implementation IS NULL)"
                params.extend(exclude_ids)
            sql += " ORDER BY t.created_at ASC"

        try:
            results = execute_query(sql, tuple(params), fetch_all=True)
            tasks = [Task(**row) for row in results] if results else []
            return tasks
        except Exception as e:
            logger.error(f"Failed to list tasks by type and status: {e}")
            raise
    
    @staticmethod
    def update(
        record_id: int,
        *,
        expected_statuses: Union[int, Collection[int], None] = None,
        due_only: bool = False,
        **kwargs
    ) -> int:
        """
        Update task record
        
        Args:
            record_id: Record ID
            expected_statuses: 允许的当前状态集合（单个 int 或集合）。指定时作为
                WHERE 前置条件，0 行表示状态已被其他 worker 改走，调用方不得
                按写入成功继续处理；显式传空集合视为无状态可满足，直接返回 0。
            due_only: True 时附加 next_trigger <= NOW()（数据库时钟），未到期的
                行不更新。
            **kwargs: Fields to update (task_type, task_id, try_count, submit_retry_count, status, next_trigger)

        省略 expected_statuses / due_only 时 SQL 与原接口完全一致。
        
        Returns:
            Number of affected rows
        """
        allowed_fields = ['task_type', 'task_id', 'try_count', 'submit_retry_count', 'status', 'next_trigger']
        
        update_fields = []
        params = []
        
        for field, value in kwargs.items():
            if field in allowed_fields:
                update_fields.append(f"{field} = %s")
                params.append(value)
        
        if not update_fields:
            logger.warning("No valid fields to update")
            return 0

        conditions = ["id = %s"]
        params.append(record_id)
        if expected_statuses is not None:
            if isinstance(expected_statuses, int):
                expected_statuses = [expected_statuses]
            expected_statuses = [int(s) for s in expected_statuses]
            if not expected_statuses:
                return 0
            placeholders = ','.join(['%s'] * len(expected_statuses))
            conditions.append(f"status IN ({placeholders})")
            params.extend(expected_statuses)
        if due_only:
            conditions.append("next_trigger <= NOW()")
        sql = f"UPDATE tasks SET {', '.join(update_fields)} WHERE {' AND '.join(conditions)}"
        
        try:
            affected_rows = execute_update(sql, tuple(params))
            logger.info(f"Updated task record {record_id}, affected rows: {affected_rows}")
            return affected_rows
        except Exception as e:
            logger.error(f"Failed to update task record {record_id}: {e}")
            raise
    
    @staticmethod
    def update_by_task_id(
        task_id: int,
        **kwargs
    ) -> int:
        """
        Update task record by task ID
        
        Args:
            task_id: Task ID
            **kwargs: Fields to update
        
        Returns:
            Number of affected rows
        """
        allowed_fields = ['task_type', 'try_count', 'submit_retry_count', 'status', 'next_trigger']
        
        update_fields = []
        params = []
        
        for field, value in kwargs.items():
            if field in allowed_fields:
                update_fields.append(f"{field} = %s")
                params.append(value)
        
        if not update_fields:
            logger.warning("No valid fields to update")
            return 0
        
        params.append(task_id)
        sql = f"UPDATE tasks SET {', '.join(update_fields)} WHERE task_id = %s"
        
        try:
            affected_rows = execute_update(sql, tuple(params))
            logger.info(f"Updated task record with task_id {task_id}, affected rows: {affected_rows}")
            return affected_rows
        except Exception as e:
            logger.error(f"Failed to update task record by task_id {task_id}: {e}")
            raise
    
    @staticmethod
    def transition_status_by_task_id(
        task_id: int,
        from_statuses,
        to_status: int
    ) -> int:
        """
        条件状态迁移（CAS）：仅当当前 status 属于 from_statuses 时才更新为 to_status。

        与 AIToolsModel.transition_status 配对使用（取消/提交抢占互斥，双表同步）。
        tasks 表按 task_id（= ai_tools.id）定位；行不存在时返回 0，调用方按幂等处理。

        Returns:
            影响的行数（0 表示当前状态不在 from_statuses 或记录不存在）
        """
        if isinstance(from_statuses, int):
            from_statuses = [from_statuses]
        from_statuses = [int(s) for s in from_statuses]
        if not from_statuses:
            return 0

        placeholders = ','.join(['%s'] * len(from_statuses))
        sql = (
            f"UPDATE tasks SET status = %s "
            f"WHERE task_id = %s AND status IN ({placeholders})"
        )
        params = [to_status, task_id] + from_statuses
        try:
            affected_rows = execute_update(sql, tuple(params))
            return affected_rows
        except Exception as e:
            logger.error(f"Failed to transition task {task_id} {from_statuses}->{to_status}: {e}")
            raise

    @staticmethod
    def increment_try_count(task_id: int) -> int:
        """
        Increment try_count for a task
        
        Args:
            task_id: Task ID
        
        Returns:
            Number of affected rows
        """
        sql = "UPDATE tasks SET try_count = try_count + 1 WHERE task_id = %s"
        
        try:
            affected_rows = execute_update(sql, (task_id,))
            logger.info(f"Incremented try_count for task {task_id}, affected rows: {affected_rows}")
            return affected_rows
        except Exception as e:
            logger.error(f"Failed to increment try_count for task {task_id}: {e}")
            raise
    
    @staticmethod
    def delete(record_id: int) -> int:
        """
        Delete task record by ID
        
        Args:
            record_id: Record ID
        
        Returns:
            Number of affected rows
        """
        sql = "DELETE FROM tasks WHERE id = %s"
        
        try:
            affected_rows = execute_update(sql, (record_id,))
            logger.info(f"Deleted task record {record_id}, affected rows: {affected_rows}")
            return affected_rows
        except Exception as e:
            logger.error(f"Failed to delete task record {record_id}: {e}")
            raise
    
    @staticmethod
    def delete_by_task_id(task_id: int) -> int:
        """
        Delete task record by task ID

        Args:
            task_id: Task ID

        Returns:
            Number of affected rows
        """
        sql = "DELETE FROM tasks WHERE task_id = %s"

        try:
            affected_rows = execute_update(sql, (task_id,))
            logger.info(f"Deleted task record with task_id {task_id}, affected rows: {affected_rows}")
            return affected_rows
        except Exception as e:
            logger.error(f"Failed to delete task record by task_id {task_id}: {e}")
            raise

    @staticmethod
    def reset_status(from_status: int, to_status: int) -> int:
        """
        Reset status for all records with a specific status

        Used for resetting orphan sync tasks when service restarts

        Args:
            from_status: Current status to match
            to_status: Target status to set

        Returns:
            Number of affected rows
        """
        sql = "UPDATE tasks SET status = %s WHERE status = %s"

        try:
            affected_rows = execute_update(sql, (to_status, from_status))
            if affected_rows > 0:
                logger.info(f"Reset {affected_rows} task records from status {from_status} to {to_status}")
            return affected_rows
        except Exception as e:
            logger.error(f"Failed to reset tasks status: {e}")
            raise


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS `tasks` (
  `id` int NOT NULL AUTO_INCREMENT,
  `task_type` varchar(50) NOT NULL COMMENT '任务类型',
  `task_id` int NOT NULL COMMENT '任务ID',
  `try_count` int DEFAULT '0' COMMENT '失败尝试次数',
  `next_trigger` datetime DEFAULT CURRENT_TIMESTAMP COMMENT '下一次执行时间',
  `created_at` datetime DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `updated_at` datetime DEFAULT CURRENT_TIMESTAMP COMMENT '更新时间',
  `status` tinyint DEFAULT '0' COMMENT '状态（0-队列中，1-处理中，2-处理完成，-1-处理失败）',
  `submit_retry_count` int NOT NULL DEFAULT '0' COMMENT '提交阶段请求未送达上游的连续失败次数（达 task_queue.submit_retry_count 即判失败）；切换实现方/孤儿重置时清零',
  PRIMARY KEY (`id`),
  KEY `idx_tasks_task_id` (`task_id`),
  KEY `idx_tasks_task_type` (`task_type`,`status`) USING BTREE,
  KEY `idx_status` (`status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='任务表';
"""
