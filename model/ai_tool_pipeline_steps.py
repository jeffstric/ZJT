"""
AI Tool Pipeline Steps Model - Database operations for ai_tool_pipeline_steps table

流水线步骤模型 - 支持在 ai_tools 处理流程中插入预处理（param_prepare）和结束前处理（before_finish）步骤。
每个 ai_tool 可关联多个步骤（多对一），由 PipelineProcessor 编排执行。
"""
from typing import List, Optional, Dict, Any
from .database import execute_query, execute_update, execute_insert
import logging
import json
import pymysql

logger = logging.getLogger(__name__)


class PipelineStepStatus:
    """流水线步骤状态常量"""
    PENDING = 0          # 待处理
    PROCESSING = 1       # 处理中
    COMPLETED = 2        # 完成
    FAILED = -1          # 失败
    TIMEOUT = -2         # 超时
    CANCELLED = -3       # 用户取消排队任务时连带取消（未执行，不计失败）


class PipelineStage:
    """流水线阶段常量"""
    PARAM_PREPARE = 'param_prepare'      # 参数预处理阶段
    BEFORE_FINISH = 'before_finish'      # 结束前处理阶段


class PipelineStepType:
    """流水线步骤类型常量"""
    FACE_MASK = 'face_mask'                        # 人脸遮盖
    IMAGE_FACE_MASK = 'image_face_mask'            # 图片人脸遮盖
    IMPLEMENTATION_RETRY = 'implementation_retry'  # 实现方重试
    STORYBOARD_FIRST_FRAME_GRID_SPLIT = 'storyboard_first_frame_grid_split'
    H3_PROMPT_OPTIMIZE = 'h3_prompt_optimize'              # MiniMax H3 I2VA/FL2VA 提示词优化
    KLING_PROMPT_OPTIMIZE = 'kling_prompt_optimize'        # 可灵 4.5 Preview 镜头提示词优化


class PipelineStep:
    """流水线步骤模型"""

    def __init__(self, **kwargs):
        self.id = kwargs.get('id')
        self.ai_tool_id = kwargs.get('ai_tool_id')
        self.stage = kwargs.get('stage')
        self.step_type = kwargs.get('step_type')
        self.target = kwargs.get('target')
        self.step_order = kwargs.get('step_order', 0)
        self.status = kwargs.get('status', PipelineStepStatus.PENDING)
        self.params = kwargs.get('params')
        self.result_data = kwargs.get('result_data')
        self.result_url = kwargs.get('result_url')
        self.error_message = kwargs.get('error_message')
        self.async_task_id = kwargs.get('async_task_id')
        self.retry_count = kwargs.get('retry_count', 0)
        self.next_retry_at = kwargs.get('next_retry_at')
        self.max_retries = kwargs.get('max_retries', 5)
        self.created_at = kwargs.get('created_at')
        self.updated_at = kwargs.get('updated_at')
        self.completed_at = kwargs.get('completed_at')

    def get_params_dict(self) -> Dict[str, Any]:
        """获取解析后的 params 字典"""
        if isinstance(self.params, dict):
            return self.params
        if isinstance(self.params, str):
            try:
                return json.loads(self.params)
            except json.JSONDecodeError:
                logger.warning(f"Failed to parse pipeline step params: {self.params}")
                return {}
        return {}

    def get_result_data_dict(self) -> Dict[str, Any]:
        """获取解析后的 result_data 字典"""
        if isinstance(self.result_data, dict):
            return self.result_data
        if isinstance(self.result_data, str):
            try:
                return json.loads(self.result_data)
            except json.JSONDecodeError:
                return {}
        return {}

    def to_dict(self) -> Dict[str, Any]:
        return {
            'id': self.id,
            'ai_tool_id': self.ai_tool_id,
            'stage': self.stage,
            'step_type': self.step_type,
            'target': self.target,
            'step_order': self.step_order,
            'status': self.status,
            'params': self.get_params_dict(),
            'result_data': self.get_result_data_dict(),
            'result_url': self.result_url,
            'error_message': self.error_message,
            'async_task_id': self.async_task_id,
            'retry_count': self.retry_count,
            'next_retry_at': self.next_retry_at.isoformat() if self.next_retry_at else None,
            'max_retries': self.max_retries,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'completed_at': self.completed_at.isoformat() if self.completed_at else None,
        }


class PipelineStepModel:
    """流水线步骤数据库操作"""

    @staticmethod
    def create(
        ai_tool_id: int,
        stage: str,
        step_type: str,
        step_order: int = 0,
        params: Optional[Dict[str, Any]] = None,
        target: Optional[str] = None
    ) -> int:
        """
        创建流水线步骤

        Args:
            ai_tool_id: 关联的 ai_tools.id
            stage: 阶段（param_prepare / before_finish）
            step_type: 步骤类型（face_mask / implementation_retry）
            step_order: 同阶段内执行顺序（0 起始）
            params: 步骤参数（JSON 可序列化对象）
            target: 步骤目标（如对应的 video_path）

        Returns:
            插入的记录 ID
        """
        params_json = json.dumps(params) if params else None

        sql = """
            INSERT INTO ai_tool_pipeline_steps
            (ai_tool_id, stage, step_type, target, step_order, status, params)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """
        db_params = (ai_tool_id, stage, step_type, target, step_order, PipelineStepStatus.PENDING, params_json)

        try:
            record_id = execute_insert(sql, db_params)
            logger.info(f"Created pipeline step: id={record_id}, ai_tool_id={ai_tool_id}, stage={stage}, type={step_type}")
            return record_id
        except pymysql.MySQLError as e:
            logger.error(f"Failed to create pipeline step: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to create pipeline step (unexpected): {e}")
            raise

    @staticmethod
    def create_in_transaction(
        conn,
        ai_tool_id: int,
        stage: str,
        step_type: str,
        step_order: int = 0,
        params: Optional[Dict[str, Any]] = None,
        target: Optional[str] = None
    ) -> int:
        """
        在指定事务连接中创建流水线步骤（不自动 commit）

        Args:
            conn: transaction() 上下文中的数据库连接
            ai_tool_id: 关联的 ai_tools.id
            stage: 阶段（param_prepare / before_finish）
            step_type: 步骤类型（face_mask / implementation_retry）
            step_order: 同阶段内执行顺序（0 起始）
            params: 步骤参数（JSON 可序列化对象）
            target: 步骤目标（如对应的 video_path）

        Returns:
            插入的记录 ID
        """
        from .database import execute_insert_in_transaction as _exec_insert
        params_json = json.dumps(params) if params else None

        sql = """
            INSERT INTO ai_tool_pipeline_steps
            (ai_tool_id, stage, step_type, target, step_order, status, params)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """
        db_params = (ai_tool_id, stage, step_type, target, step_order, PipelineStepStatus.PENDING, params_json)

        try:
            record_id = _exec_insert(conn, sql, db_params)
            logger.info(f"Created pipeline step (in transaction): id={record_id}, ai_tool_id={ai_tool_id}, stage={stage}, type={step_type}, target={target}")
            return record_id
        except pymysql.MySQLError as e:
            logger.error(f"Failed to create pipeline step in transaction: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to create pipeline step in transaction (unexpected): {e}")
            raise

    @staticmethod
    def get_by_id(record_id: int) -> Optional[PipelineStep]:
        """根据 ID 获取步骤"""
        sql = "SELECT * FROM ai_tool_pipeline_steps WHERE id = %s"
        try:
            result = execute_query(sql, (record_id,), fetch_one=True)
            return PipelineStep(**result) if result else None
        except pymysql.MySQLError as e:
            logger.error(f"Failed to get pipeline step by id {record_id}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to get pipeline step by id {record_id} (unexpected): {e}")
            raise

    @staticmethod
    def has_completed_step_type(ai_tool_id: int, step_type: str) -> bool:
        """检查指定 AI 工具是否存在已完成的给定类型流水线步骤。"""
        sql = """
            SELECT COUNT(*) AS cnt
            FROM ai_tool_pipeline_steps
            WHERE ai_tool_id = %s
              AND step_type = %s
              AND status = %s
        """
        try:
            result = execute_query(
                sql,
                (ai_tool_id, step_type, PipelineStepStatus.COMPLETED),
                fetch_one=True,
            )
            return bool(result and result.get("cnt", 0))
        except pymysql.MySQLError as e:
            logger.error(f"Failed to check completed pipeline step: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to check completed pipeline step (unexpected): {e}")
            raise

    @staticmethod
    def get_by_ai_tool_and_stage(ai_tool_id: int, stage: str) -> List[PipelineStep]:
        """
        获取某 ai_tool 某阶段的所有步骤（按 step_order 排序）

        Args:
            ai_tool_id: ai_tools.id
            stage: 阶段名称

        Returns:
            PipelineStep 对象列表
        """
        sql = """
            SELECT * FROM ai_tool_pipeline_steps
            WHERE ai_tool_id = %s AND stage = %s
            ORDER BY step_order ASC
        """
        try:
            results = execute_query(sql, (ai_tool_id, stage), fetch_all=True)
            return [PipelineStep(**row) for row in results] if results else []
        except pymysql.MySQLError as e:
            logger.error(f"Failed to get pipeline steps for ai_tool_id={ai_tool_id}, stage={stage}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to get pipeline steps for ai_tool_id={ai_tool_id}, stage={stage} (unexpected): {e}")
            raise

    @staticmethod
    def get_pending_steps(ai_tool_id: int, stage: str) -> List[PipelineStep]:
        """
        获取某 ai_tool 某阶段的待处理步骤（status=PENDING，按 step_order 排序）

        Args:
            ai_tool_id: ai_tools.id
            stage: 阶段名称

        Returns:
            PipelineStep 对象列表
        """
        sql = """
            SELECT * FROM ai_tool_pipeline_steps
            WHERE ai_tool_id = %s AND stage = %s AND status = %s
            ORDER BY step_order ASC
        """
        try:
            results = execute_query(sql, (ai_tool_id, stage, PipelineStepStatus.PENDING), fetch_all=True)
            return [PipelineStep(**row) for row in results] if results else []
        except pymysql.MySQLError as e:
            logger.error(f"Failed to get pending pipeline steps: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to get pending pipeline steps (unexpected): {e}")
            raise

    @staticmethod
    def get_processing_steps(limit: int = 50) -> List[PipelineStep]:
        """
        获取所有处理中的步骤（调度器轮询用）

        Args:
            limit: 最大返回数量

        Returns:
            PipelineStep 对象列表
        """
        sql = """
            SELECT * FROM ai_tool_pipeline_steps
            WHERE status = %s
            ORDER BY created_at ASC
            LIMIT %s
        """
        try:
            results = execute_query(sql, (PipelineStepStatus.PROCESSING, limit), fetch_all=True)
            return [PipelineStep(**row) for row in results] if results else []
        except pymysql.MySQLError as e:
            logger.error(f"Failed to get processing pipeline steps: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to get processing pipeline steps (unexpected): {e}")
            raise

    @staticmethod
    def get_all_waiting_steps(limit: int = 100) -> List[PipelineStep]:
        """
        获取所有 PENDING 状态的步骤（调度器分发用）

        Args:
            limit: 最大返回数量

        Returns:
            PipelineStep 对象列表
        """
        sql = """
            SELECT * FROM ai_tool_pipeline_steps
            WHERE status = %s
            ORDER BY created_at ASC
            LIMIT %s
        """
        try:
            results = execute_query(sql, (PipelineStepStatus.PENDING, limit), fetch_all=True)
            return [PipelineStep(**row) for row in results] if results else []
        except pymysql.MySQLError as e:
            logger.error(f"Failed to get waiting pipeline steps: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to get waiting pipeline steps (unexpected): {e}")
            raise

    @staticmethod
    def update_status(
        record_id: int,
        status: int,
        error_message: Optional[str] = None,
        result_data: Optional[Dict[str, Any]] = None,
        result_url: Optional[str] = None
    ) -> int:
        """
        更新步骤状态

        Args:
            record_id: 记录 ID
            status: 新状态
            error_message: 错误信息（可选）
            result_data: 结果数据（可选，JSON 可序列化对象）
            result_url: 结果文件路径（可选）

        Returns:
            影响的行数
        """
        update_fields = ["status = %s"]
        params = [status]

        if error_message is not None:
            update_fields.append("error_message = %s")
            params.append(error_message)

        if result_data is not None:
            update_fields.append("result_data = %s")
            params.append(json.dumps(result_data))

        if result_url is not None:
            update_fields.append("result_url = %s")
            params.append(result_url)

        if status in (PipelineStepStatus.COMPLETED,):
            update_fields.append("completed_at = NOW()")

        params.append(record_id)
        sql = f"UPDATE ai_tool_pipeline_steps SET {', '.join(update_fields)} WHERE id = %s"

        try:
            affected = execute_update(sql, tuple(params))
            logger.info(f"Updated pipeline step {record_id} status to {status}")
            return affected
        except pymysql.MySQLError as e:
            logger.error(f"Failed to update pipeline step {record_id}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to update pipeline step {record_id} (unexpected): {e}")
            raise

    @staticmethod
    def try_update_status(
        record_id: int,
        from_status: int,
        to_status: int,
        error_message: Optional[str] = None
    ) -> int:
        """
        条件状态迁移（CAS）：仅当当前状态等于 from_status 时才更新为 to_status。

        用于「分发抢占」与「用户取消」的互斥（两者抢同一行）：
        分发侧 PENDING→PROCESSING，取消侧 PENDING→CANCELLED，谁先落库谁生效。

        Returns:
            影响的行数（0 表示当前状态不是 from_status，迁移未发生）
        """
        update_fields = ["status = %s"]
        params = [to_status]
        if error_message is not None:
            update_fields.append("error_message = %s")
            params.append(error_message)
        # ⚠️ 参数顺序与占位符一致：SET → WHERE id → WHERE status
        # （record_id 必须在 from_status 前，错序会导致 id 绑定到状态值、永不命中）
        params.extend([record_id, from_status])
        sql = (
            f"UPDATE ai_tool_pipeline_steps SET {', '.join(update_fields)} "
            f"WHERE id = %s AND status = %s"
        )
        try:
            affected = execute_update(sql, tuple(params))
            return affected
        except pymysql.MySQLError as e:
            logger.error(f"Failed to CAS pipeline step {record_id} {from_status}->{to_status}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to CAS pipeline step {record_id} {from_status}->{to_status} (unexpected): {e}")
            raise

    @staticmethod
    def cancel_pending_steps_by_ai_tool(ai_tool_id: int) -> int:
        """
        取消指定 ai_tool 下所有 PENDING 状态的流水线步骤（用户取消排队任务时调用）。

        已处于 PROCESSING 的步骤不改动（调用已在途，完成后由 ai_tool 终态检查丢弃结果）。
        CANCELLED 不计入失败统计，也不应触发 ai_tool 失败推进。

        Returns:
            影响的行数
        """
        sql = """
            UPDATE ai_tool_pipeline_steps
            SET status = %s, error_message = %s
            WHERE ai_tool_id = %s AND status = %s
        """
        try:
            affected = execute_update(sql, (PipelineStepStatus.CANCELLED, '任务已被用户取消', ai_tool_id, PipelineStepStatus.PENDING))
            if affected:
                logger.info(f"Cancelled {affected} pending pipeline steps for ai_tool {ai_tool_id}")
            return affected
        except pymysql.MySQLError as e:
            logger.error(f"Failed to cancel pending steps for ai_tool {ai_tool_id}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to cancel pending steps for ai_tool {ai_tool_id} (unexpected): {e}")
            raise

    @staticmethod
    def update_params(record_id: int, params: Dict[str, Any], ai_tool_id: Optional[int] = None) -> int:
        """
        更新步骤的 params（JSON 字段整体覆盖），可选同时更新 ai_tool_id（单条 UPDATE 原子完成）。

        用于宫格图成功后校准预建 step 的 params（补充 grid_image_path/grid_result_url/cells 等，
        尤其在宫格重试后图已更新的场景，确保 driver 用到最新数据）。

        宫格重试会令 grid_image_tasks.project_id 漂移为新 ai_tool_id，预建 step 的 ai_tool_id
        仍是旧值。调用方可传入 ai_tool_id 一并校正，使后续 dispatch_step 加载到正确的 ai_tool
        （其 result_url 指向最新宫格图）。

        Args:
            record_id: 记录 ID
            params: 新的 params 字典（整体覆盖）
            ai_tool_id: 可选，同时更新的 ai_tool_id（校正漂移）

        Returns:
            影响的行数
        """
        if ai_tool_id is not None:
            sql = """
                UPDATE ai_tool_pipeline_steps
                SET params = %s, ai_tool_id = %s
                WHERE id = %s
            """
            sql_params = (json.dumps(params), ai_tool_id, record_id)
        else:
            sql = """
                UPDATE ai_tool_pipeline_steps
                SET params = %s
                WHERE id = %s
            """
            sql_params = (json.dumps(params), record_id)
        try:
            affected = execute_update(sql, sql_params)
            if affected:
                logger.info(f"Updated pipeline step {record_id} params")
            return affected
        except pymysql.MySQLError as e:
            logger.error(f"Failed to update pipeline step {record_id} params: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to update pipeline step {record_id} params (unexpected): {e}")
            raise

    @staticmethod
    def update_status_with_retry(
        record_id: int,
        status: int,
        error_message: Optional[str] = None,
        result_data: Optional[Dict[str, Any]] = None,
        reset_retry: bool = False,
        result_url: Optional[str] = None
    ) -> int:
        """
        更新步骤状态，可选重置重试计数

        Args:
            record_id: 记录 ID
            status: 新状态
            error_message: 错误信息（可选）
            result_data: 结果数据（可选，JSON 可序列化对象）
            reset_retry: 是否重置重试计数
            result_url: 结果文件路径（可选）

        Returns:
            影响的行数
        """
        update_fields = ["status = %s"]
        params = [status]

        if error_message is not None:
            update_fields.append("error_message = %s")
            params.append(error_message)

        if result_data is not None:
            update_fields.append("result_data = %s")
            params.append(json.dumps(result_data))

        if result_url is not None:
            update_fields.append("result_url = %s")
            params.append(result_url)

        if reset_retry:
            update_fields.append("retry_count = 0")
            update_fields.append("next_retry_at = NULL")

        if status == PipelineStepStatus.COMPLETED:
            update_fields.append("completed_at = NOW()")

        params.append(record_id)
        sql = f"UPDATE ai_tool_pipeline_steps SET {', '.join(update_fields)} WHERE id = %s"

        try:
            affected = execute_update(sql, tuple(params))
            logger.info(f"Updated pipeline step {record_id} status to {status} (reset_retry={reset_retry})")
            return affected
        except pymysql.MySQLError as e:
            logger.error(f"Failed to update pipeline step {record_id}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to update pipeline step {record_id} (unexpected): {e}")
            raise

    @staticmethod
    def schedule_retry(record_id: int, delay_seconds: int) -> int:
        """
        安排步骤重试（指数退避）

        Args:
            record_id: 记录 ID
            delay_seconds: 延迟秒数

        Returns:
            影响的行数
        """
        from datetime import datetime, timedelta
        next_retry_at = datetime.now() + timedelta(seconds=delay_seconds)

        sql = """
            UPDATE ai_tool_pipeline_steps
            SET retry_count = retry_count + 1,
                next_retry_at = %s
            WHERE id = %s
        """
        try:
            affected = execute_update(sql, (next_retry_at, record_id))
            logger.info(f"Pipeline step {record_id} scheduled retry in {delay_seconds}s")
            return affected
        except pymysql.MySQLError as e:
            logger.error(f"Failed to schedule retry for step {record_id}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to schedule retry for step {record_id} (unexpected): {e}")
            raise

    @staticmethod
    def get_ready_to_retry_steps(limit: int = 50) -> List[PipelineStep]:
        """
        获取可重试的步骤（next_retry_at <= NOW 且 retry_count < max_retries）

        Args:
            limit: 最大返回数量

        Returns:
            PipelineStep 对象列表
        """
        sql = """
            SELECT * FROM ai_tool_pipeline_steps
            WHERE status = %s
              AND next_retry_at IS NOT NULL
              AND next_retry_at <= NOW()
              AND retry_count < max_retries
            ORDER BY next_retry_at ASC
            LIMIT %s
        """
        try:
            results = execute_query(sql, (PipelineStepStatus.PENDING, limit), fetch_all=True)
            return [PipelineStep(**row) for row in results] if results else []
        except pymysql.MySQLError as e:
            logger.error(f"Failed to get ready-to-retry steps: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to get ready-to-retry steps (unexpected): {e}")
            raise

    @staticmethod
    def update_async_task_id(record_id: int, async_task_id: int) -> int:
        """关联 async_task"""
        sql = "UPDATE ai_tool_pipeline_steps SET async_task_id = %s WHERE id = %s"
        try:
            return execute_update(sql, (async_task_id, record_id))
        except pymysql.MySQLError as e:
            logger.error(f"Failed to update async_task_id for pipeline step {record_id}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to update async_task_id for pipeline step {record_id} (unexpected): {e}")
            raise

    @staticmethod
    def has_processing_for_ai_tool(ai_tool_id: int) -> bool:
        """该任务是否已有步骤处于 PROCESSING（调用已在途或即将执行）。"""
        sql = """
            SELECT 1 AS hit FROM ai_tool_pipeline_steps
            WHERE ai_tool_id = %s AND status = %s
            LIMIT 1
        """
        try:
            result = execute_query(
                sql, (ai_tool_id, PipelineStepStatus.PROCESSING), fetch_one=True
            )
            return bool(result)
        except pymysql.MySQLError as e:
            logger.error(f"Failed to check processing steps for ai_tool {ai_tool_id}: {e}")
            raise
        except Exception as e:
            logger.error(
                f"Failed to check processing steps for ai_tool {ai_tool_id} (unexpected): {e}"
            )
            raise

    @staticmethod
    def has_steps(ai_tool_id: int, stage: str) -> bool:
        """检查某 ai_tool 某阶段是否存在步骤（不限状态）"""
        sql = """
            SELECT COUNT(*) as cnt FROM ai_tool_pipeline_steps
            WHERE ai_tool_id = %s AND stage = %s
        """
        try:
            result = execute_query(sql, (ai_tool_id, stage), fetch_one=True)
            return result and result['cnt'] > 0
        except pymysql.MySQLError as e:
            logger.error(f"Failed to check pipeline steps for ai_tool_id={ai_tool_id}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to check pipeline steps for ai_tool_id={ai_tool_id} (unexpected): {e}")
            raise

    @staticmethod
    def delete_by_ai_tool_id(ai_tool_id: int) -> int:
        """删除某 ai_tool 的所有步骤"""
        sql = "DELETE FROM ai_tool_pipeline_steps WHERE ai_tool_id = %s"
        try:
            affected = execute_update(sql, (ai_tool_id,))
            logger.info(f"Deleted {affected} pipeline steps for ai_tool_id={ai_tool_id}")
            return affected
        except pymysql.MySQLError as e:
            logger.error(f"Failed to delete pipeline steps for ai_tool_id={ai_tool_id}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to delete pipeline steps for ai_tool_id={ai_tool_id} (unexpected): {e}")
            raise

    @staticmethod
    def fail_pending_grid_split_step(ai_tool_id: int, error_message: str) -> int:
        """
        将某 ai_tool 下仍 PENDING 的 storyboard grid split 步骤标记为 FAILED。

        grid_image_task 进入失败终态时调用，避免对应的 pipeline step 永久卡在 PENDING，
        被全局调度器（task.pipeline_processor）每 13s 反复 skip 刷日志。
        幂等：只更新 status=PENDING 的行，已 COMPLETED/FAILED 的不受影响。

        Args:
            ai_tool_id: ai_tools.id（grid_image_tasks.project_id 的整数值）
            error_message: 失败原因（截断到 512 字符）

        Returns:
            影响的行数
        """
        sql = """
            UPDATE ai_tool_pipeline_steps
            SET status = %s, error_message = %s
            WHERE ai_tool_id = %s
              AND stage = %s
              AND step_type = %s
              AND status = %s
        """
        truncated_msg = (error_message or "")[:512]
        try:
            affected = execute_update(sql, (
                PipelineStepStatus.FAILED,
                truncated_msg,
                ai_tool_id,
                PipelineStage.BEFORE_FINISH,
                PipelineStepType.STORYBOARD_FIRST_FRAME_GRID_SPLIT,
                PipelineStepStatus.PENDING,
            ))
            if affected:
                logger.info(
                    "Failed %s pending storyboard grid split step(s) for ai_tool_id=%s",
                    affected, ai_tool_id,
                )
            return affected
        except pymysql.MySQLError as e:
            logger.error(f"Failed to fail pending grid split step for ai_tool_id={ai_tool_id}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to fail pending grid split step for ai_tool_id={ai_tool_id} (unexpected): {e}")
            raise

    @staticmethod
    def get_pending_grid_split_step_by_grid_task(grid_task_id: int) -> Optional['PipelineStep']:
        """
        按 grid_image_tasks 主键(id)查找仍 PENDING 的 storyboard grid split 步骤。

        grid_image_tasks.project_id 在宫格重试时会漂移为新 ai_tool_id（reset_for_retry），
        而 params.grid_task_id 存的是 grid_image_tasks.id 主键，重试中保持稳定。
        因此 grid split step 的查找应基于 grid_task_id，而非 ai_tool_id。

        Args:
            grid_task_id: grid_image_tasks.id

        Returns:
            PipelineStep 对象；未找到返回 None
        """
        sql = """
            SELECT * FROM ai_tool_pipeline_steps
            WHERE step_type = %s
              AND stage = %s
              AND status = %s
              AND JSON_UNQUOTE(JSON_EXTRACT(params, '$.grid_task_id')) = %s
            ORDER BY id ASC
            LIMIT 1
        """
        try:
            results = execute_query(sql, (
                PipelineStepType.STORYBOARD_FIRST_FRAME_GRID_SPLIT,
                PipelineStage.BEFORE_FINISH,
                PipelineStepStatus.PENDING,
                str(grid_task_id),
            ), fetch_all=True)
            return PipelineStep(**results[0]) if results else None
        except pymysql.MySQLError as e:
            logger.error(f"Failed to get pending grid split step by grid_task_id={grid_task_id}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to get pending grid split step by grid_task_id={grid_task_id} (unexpected): {e}")
            raise

    @staticmethod
    def fail_pending_grid_split_step_by_grid_task(grid_task_id: int, error_message: str) -> int:
        """
        按 grid_image_tasks 主键(id)将仍 PENDING 的 storyboard grid split 步骤标记为 FAILED。

        grid_image_task 进入失败终态时调用，避免对应 pipeline step 永久卡在 PENDING，
        被全局调度器（task.pipeline_processor）每 13s 反复 skip 刷日志。
        幂等：只更新 status=PENDING 的行。
        基于 params.grid_task_id（稳定主键）关联，不受 project_id 漂移影响。

        Args:
            grid_task_id: grid_image_tasks.id
            error_message: 失败原因（截断到 512 字符）

        Returns:
            影响的行数
        """
        sql = """
            UPDATE ai_tool_pipeline_steps
            SET status = %s, error_message = %s
            WHERE step_type = %s
              AND stage = %s
              AND status = %s
              AND JSON_UNQUOTE(JSON_EXTRACT(params, '$.grid_task_id')) = %s
        """
        truncated_msg = (error_message or "")[:512]
        try:
            affected = execute_update(sql, (
                PipelineStepStatus.FAILED,
                truncated_msg,
                PipelineStepType.STORYBOARD_FIRST_FRAME_GRID_SPLIT,
                PipelineStage.BEFORE_FINISH,
                PipelineStepStatus.PENDING,
                str(grid_task_id),
            ))
            if affected:
                logger.info(
                    "Failed %s pending storyboard grid split step(s) for grid_task_id=%s",
                    affected, grid_task_id,
                )
            return affected
        except pymysql.MySQLError as e:
            logger.error(f"Failed to fail pending grid split step for grid_task_id={grid_task_id}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to fail pending grid split step for grid_task_id={grid_task_id} (unexpected): {e}")
            raise

    @staticmethod
    def get_orphan_grid_split_steps(
        limit: int,
        grid_terminal_statuses: tuple,
    ) -> List['PipelineStep']:
        """
        查找孤儿 storyboard grid split 步骤：自身仍 PENDING，但绑定的 grid_image_tasks 已进入终态。

        通过 grid_image_tasks.id = ai_tool_pipeline_steps.params.grid_task_id 关联。
        grid_task_id 是 grid_image_tasks 主键，宫格重试中保持稳定（project_id 会漂移，不能用作关联键）。

        孤儿包含两类：
        1. grid 已进入失败终态（FAILED/TIMEOUT/DOWNLOAD_FAILED/CANCELLED），step 未被失败回写命中；
        2. grid 已 COMPLETED 但 step 仍未被 dispatch（宫格重试导致 project_id 漂移、
           预建 step 找不到时被 fallback 新建的兄弟 step 替代），属于僵尸 step。

        Args:
            limit: 最大返回数量
            grid_terminal_statuses: 视为终态的 grid_image_tasks 状态值元组
                                    （应包含 COMPLETED 以及各失败终态）

        Returns:
            孤儿 PipelineStep 对象列表
        """
        if not grid_terminal_statuses:
            return []
        placeholders = ",".join(["%s"] * len(grid_terminal_statuses))
        sql = f"""
            SELECT s.*, g.status AS grid_status
            FROM ai_tool_pipeline_steps s
            INNER JOIN grid_image_tasks g
              ON g.id = CAST(JSON_UNQUOTE(JSON_EXTRACT(s.params, '$.grid_task_id')) AS UNSIGNED)
            WHERE s.step_type = %s
              AND s.stage = %s
              AND s.status = %s
              AND g.status IN ({placeholders})
            ORDER BY s.created_at ASC
            LIMIT %s
        """
        params = (
            PipelineStepType.STORYBOARD_FIRST_FRAME_GRID_SPLIT,
            PipelineStage.BEFORE_FINISH,
            PipelineStepStatus.PENDING,
            *grid_terminal_statuses,
            limit,
        )
        try:
            results = execute_query(sql, params, fetch_all=True)
            return [PipelineStep(**row) for row in results] if results else []
        except pymysql.MySQLError as e:
            logger.error(f"Failed to get orphan grid split steps: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to get orphan grid split steps (unexpected): {e}")
            raise

    @staticmethod
    def fail_steps_by_ids(step_ids: List[int], error_message: str) -> int:
        """
        批量将指定 ID 的 PENDING 步骤标记为 FAILED（孤儿清理用）。

        Args:
            step_ids: 步骤 ID 列表
            error_message: 失败原因（截断到 512 字符）

        Returns:
            影响的行数
        """
        if not step_ids:
            return 0
        placeholders = ",".join(["%s"] * len(step_ids))
        truncated_msg = (error_message or "")[:512]
        sql = f"""
            UPDATE ai_tool_pipeline_steps
            SET status = %s, error_message = %s
            WHERE id IN ({placeholders}) AND status = %s
        """
        params = (
            PipelineStepStatus.FAILED,
            truncated_msg,
            *step_ids,
            PipelineStepStatus.PENDING,
        )
        try:
            affected = execute_update(sql, params)
            if affected:
                logger.info("Failed %s orphan storyboard grid split step(s): ids=%s", affected, step_ids)
            return affected
        except pymysql.MySQLError as e:
            logger.error(f"Failed to fail orphan grid split steps {step_ids}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to fail orphan grid split steps {step_ids} (unexpected): {e}")
            raise

    @staticmethod
    def get_stuck_processing_steps_without_async_task(
        timeout_seconds: int,
        limit: int = 20,
    ) -> List['PipelineStep']:
        """
        获取卡死的 PROCESSING 步骤：处理中、无 async_task_id、且 updated_at 超时。

        正常步骤在 dispatch_step 写回 async_task_id（或直接转终态）前只有秒级窗口，
        长期停留在该状态说明 dispatch 中途异常退出，属于永久孤儿（如生产 step 6759：
        PROCESSING 无 async_task_id 挂了 15+ 天，调度器每 13s 刷一条 WARNING）。

        超时判定用 DB 的 NOW() 与 timestamp 列直接比较，避免应用/数据库时区差异误判。

        Args:
            timeout_seconds: 卡死判定阈值（秒）
            limit: 最大返回数量

        Returns:
            卡死的 PipelineStep 对象列表
        """
        sql = """
            SELECT * FROM ai_tool_pipeline_steps
            WHERE status = %s
              AND async_task_id IS NULL
              AND updated_at < NOW() - INTERVAL %s SECOND
            ORDER BY created_at ASC
            LIMIT %s
        """
        try:
            results = execute_query(
                sql,
                (PipelineStepStatus.PROCESSING, int(timeout_seconds), int(limit)),
                fetch_all=True,
            )
            return [PipelineStep(**row) for row in results] if results else []
        except pymysql.MySQLError as e:
            logger.error(f"Failed to get stuck processing steps: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to get stuck processing steps (unexpected): {e}")
            raise

    @staticmethod
    def fail_processing_steps_by_ids(step_ids: List[int], error_message: str) -> int:
        """
        批量将指定 ID 的 PROCESSING 步骤标记为 FAILED（卡死回收用）。

        幂等：只更新 status=PROCESSING 的行，并发场景下已转终态的步骤不受影响。

        Args:
            step_ids: 步骤 ID 列表
            error_message: 失败原因（截断到 512 字符）

        Returns:
            影响的行数
        """
        if not step_ids:
            return 0
        placeholders = ",".join(["%s"] * len(step_ids))
        truncated_msg = (error_message or "")[:512]
        sql = f"""
            UPDATE ai_tool_pipeline_steps
            SET status = %s, error_message = %s
            WHERE id IN ({placeholders}) AND status = %s
        """
        params = (
            PipelineStepStatus.FAILED,
            truncated_msg,
            *step_ids,
            PipelineStepStatus.PROCESSING,
        )
        try:
            affected = execute_update(sql, params)
            if affected:
                logger.info("Recovered %s stuck PROCESSING step(s): ids=%s", affected, step_ids)
            return affected
        except pymysql.MySQLError as e:
            logger.error(f"Failed to fail stuck processing steps {step_ids}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to fail stuck processing steps {step_ids} (unexpected): {e}")
            raise


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS `ai_tool_pipeline_steps` (
  `id` int NOT NULL AUTO_INCREMENT,
  `ai_tool_id` int NOT NULL COMMENT '关联 ai_tools.id',
  `stage` varchar(32) NOT NULL COMMENT '阶段: param_prepare | before_finish',
  `step_type` varchar(64) NOT NULL COMMENT '步骤类型: face_mask | image_face_mask | implementation_retry | storyboard_first_frame_grid_split | h3_prompt_optimize | kling_prompt_optimize',
  `target` text DEFAULT NULL COMMENT '步骤目标（如对应的 video_path）',
  `step_order` int NOT NULL DEFAULT 0 COMMENT '同阶段内执行顺序（0 起始）',
  `status` tinyint NOT NULL DEFAULT 0 COMMENT '0=pending, 1=processing, 2=completed, -1=failed, -2=timeout',
  `params` json DEFAULT NULL COMMENT '步骤参数（JSON 格式）',
  `result_data` json DEFAULT NULL COMMENT '步骤结果数据（JSON 格式）',
  `result_url` text DEFAULT NULL COMMENT '结果文件路径（本地路径或远程 URL）',
  `error_message` text COMMENT '错误信息',
  `async_task_id` int DEFAULT NULL COMMENT '关联 async_tasks.id',
  `created_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `completed_at` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_ai_tool_stage_status` (`ai_tool_id`, `stage`, `status`),
  KEY `idx_status_updated` (`status`, `updated_at`),
  KEY `idx_async_task_id` (`async_task_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='AI工具流水线步骤表';
"""
