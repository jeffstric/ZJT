"""
Pipeline 编排器
负责创建、分发、检查流水线步骤，是 pipeline 系统的核心协调模块。

职责：
1. 创建 param_prepare / before_finish 步骤（委托 PipelineDriverFactory）
2. 分发步骤给对应驱动执行
3. 轮询处理中的步骤，推进状态
4. 将步骤结果应用回 ai_tool
"""
import logging
import json
from datetime import datetime
from typing import List, Optional, Dict, Any
import pymysql

from model import (
    PipelineStepModel, PipelineStep, PipelineStepStatus, PipelineStage,
    PipelineStepType, AIToolsModel, AITool, AsyncTasksModel, AsyncTaskStatus
)
from task.pipeline_drivers import PipelineDriverFactory
from config.unified_config import UnifiedConfigRegistry

logger = logging.getLogger(__name__)


class PipelineProcessor:
    """Pipeline 编排器"""

    @staticmethod
    def _is_grid_task_owned_step(step: PipelineStep) -> bool:
        """Steps dispatched by their owning task scheduler, not by the global pipeline flow."""
        return step.step_type == PipelineStepType.STORYBOARD_FIRST_FRAME_GRID_SPLIT

    @staticmethod
    def _is_single_candidate_retry_step(step: PipelineStep) -> bool:
        """是否为逐轮创建的单候选实现方重试步骤。"""
        if step.step_type != PipelineStepType.IMPLEMENTATION_RETRY:
            return False
        return step.get_params_dict().get('retry_mode') == 'single_candidate_v1'

    # ==================== 步骤创建（委托给 PipelineDriverFactory） ====================

    @staticmethod
    def create_param_prepare_steps(
        ai_tool_id: int,
        ai_tool_type: int
    ) -> List[int]:
        """
        根据任务类型自动创建 param_prepare 步骤

        委托给 PipelineDriverFactory.create_param_prepare_steps()

        Args:
            ai_tool_id: ai_tools.id
            ai_tool_type: ai_tools.type

        Returns:
            创建的步骤 ID 列表
        """
        return PipelineDriverFactory.create_param_prepare_steps(ai_tool_id, ai_tool_type)

    @staticmethod
    def attach_param_prepare_if_needed(ai_tool_id: int, ai_tool_type: int) -> bool:
        """创建 param_prepare 步骤；若有步骤则把 ai_tool 置为 WAITING_PARAM_PREPARE。"""
        step_ids = PipelineProcessor.create_param_prepare_steps(ai_tool_id, ai_tool_type)
        if not step_ids:
            return False
        from config.constant import AI_TOOL_STATUS_PENDING, AI_TOOL_STATUS_WAITING_PARAM_PREPARE
        AIToolsModel.transition_status(
            ai_tool_id, [AI_TOOL_STATUS_PENDING], AI_TOOL_STATUS_WAITING_PARAM_PREPARE,
            block_if_cancel_requested=True,
        )
        logger.info(
            "Attached %s param_prepare step(s) for ai_tool %s, status -> WAITING_PARAM_PREPARE",
            len(step_ids),
            ai_tool_id,
        )
        return True

    @staticmethod
    def is_seedance_face_mask_type(ai_tool_type: int) -> bool:
        """是否属于走 param_prepare 人脸遮盖的 Seedance 模型（委托 PipelineDriverFactory）。

        供 server.py 闸门查询，模型清单单一来源在 config/unified_config.py。
        """
        return PipelineDriverFactory.is_seedance_face_mask_type(ai_tool_type)

    @staticmethod
    def needs_h3_atomic_param_prepare(ai_tool_type: int) -> bool:
        """H3 任务（图生视频/参考生视频）是否需要走 create_with_pipeline_steps 原子创建提示词优化步骤。

        供 server.py / storyboard.py 单一来源判定，避免竞态：ai_tool 与 H3 step 必须
        在同一事务创建，否则调度器可能在两者之间抢先提交未优化的任务。
        仅 task type 命中且总开关开启时返回 True；variant 是否非空由
        create_with_pipeline_steps 内部决定（无步骤时自动置 PENDING）。
        """
        return (
            PipelineDriverFactory.is_h3_prompt_optimize_type(ai_tool_type)
            and PipelineDriverFactory.is_h3_prompt_optimize_enabled()
        )

    @staticmethod
    def needs_prompt_optimize_atomic_param_prepare(ai_tool_type: int) -> bool:
        """H3 或可灵任务是否需原子创建提示词优化步骤。"""
        return (
            PipelineDriverFactory.is_prompt_optimize_key(
                getattr(UnifiedConfigRegistry.get_by_id(ai_tool_type), 'key', None)
            )
            and PipelineDriverFactory.is_prompt_optimize_enabled(ai_tool_type)
        )

    @staticmethod
    def create_before_finish_steps(
        ai_tool_id: int,
        ai_tool_type: int,
        failed_implementation: int,
        failure_reason: str
    ) -> List[int]:
        """
        创建 before_finish 重试步骤

        委托给 PipelineDriverFactory.create_before_finish_steps()

        Args:
            ai_tool_id: ai_tools.id
            ai_tool_type: ai_tools.type
            failed_implementation: 失败时的实现方 ID
            failure_reason: 失败原因

        Returns:
            创建的步骤 ID 列表
        """
        return PipelineDriverFactory.create_before_finish_steps(
            ai_tool_id, ai_tool_type, failed_implementation, failure_reason
        )

    # ==================== 步骤查询 ====================

    @staticmethod
    def get_pending_steps(ai_tool_id: int, stage: str) -> List[PipelineStep]:
        """获取待处理步骤"""
        return PipelineStepModel.get_pending_steps(ai_tool_id, stage)

    @staticmethod
    def get_all_steps(ai_tool_id: int, stage: str) -> List[PipelineStep]:
        """获取某阶段所有步骤"""
        return PipelineStepModel.get_by_ai_tool_and_stage(ai_tool_id, stage)

    @staticmethod
    def has_steps(ai_tool_id: int, stage: str) -> bool:
        """检查是否存在步骤"""
        return PipelineStepModel.has_steps(ai_tool_id, stage)

    # ==================== 步骤分发 ====================

    @staticmethod
    async def dispatch_step(step: PipelineStep) -> bool:
        """
        分发步骤给对应驱动执行

        关键变更：槽位满时自动安排重试

        Args:
            step: PipelineStep 对象

        Returns:
            True 表示分发成功（步骤进入 PROCESSING），False 表示失败
        """
        driver = PipelineDriverFactory.create_driver(step.step_type)
        if not driver:
            logger.error(f"No driver for step type: {step.step_type}, step_id={step.id}")
            PipelineStepModel.update_status(
                step.id,
                PipelineStepStatus.FAILED,
                error_message=f'未知的步骤类型: {step.step_type}'
            )
            return False

        # 获取关联的 ai_tool
        ai_tool = AIToolsModel.get_by_id(step.ai_tool_id)
        if not ai_tool:
            logger.error(f"ai_tool {step.ai_tool_id} not found for step {step.id}")
            PipelineStepModel.update_status(
                step.id,
                PipelineStepStatus.FAILED,
                error_message='关联的 ai_tool 不存在'
            )
            return False

        # 用户已取消，或已请求取消：绝不执行（不调用步骤背后的 LLM/上游接口）。
        from config.constant import AI_TOOL_STATUS_CANCELLED
        from task.queued_cancel import cancel_requested_flag, commit_deferred_cancel
        if ai_tool.status == AI_TOOL_STATUS_CANCELLED or cancel_requested_flag(ai_tool):
            logger.info(f"Step {step.id} skipped: ai_tool {step.ai_tool_id} cancel before claim")
            PipelineStepModel.try_update_status(
                step.id, PipelineStepStatus.PENDING, PipelineStepStatus.CANCELLED,
                error_message='任务已被用户取消'
            )
            if cancel_requested_flag(ai_tool) and ai_tool.status != AI_TOOL_STATUS_CANCELLED:
                commit_deferred_cancel(step.ai_tool_id)
            return False

        # CAS PENDING→PROCESSING：与取消接口的步骤取消（PENDING→CANCELLED）互斥。
        # 抢占失败说明步骤已被取消/已被他方处理，跳过执行。
        if PipelineStepModel.try_update_status(
            step.id, PipelineStepStatus.PENDING, PipelineStepStatus.PROCESSING
        ) == 0:
            logger.info(f"Step {step.id} CAS PENDING->PROCESSING rejected (state changed), skip dispatch")
            return False

        # 抢到步骤之后、调用上游之前再读一次。取消可能刚落库或刚写下 cancel_requested。
        fresh = AIToolsModel.get_by_id(step.ai_tool_id)
        if fresh is None or fresh.status == AI_TOOL_STATUS_CANCELLED or cancel_requested_flag(fresh):
            logger.info(
                f"Step {step.id} aborted before execute: ai_tool {step.ai_tool_id} "
                f"status={getattr(fresh, 'status', None)} cancel_requested="
                f"{getattr(fresh, 'cancel_requested', None)}"
            )
            PipelineStepModel.try_update_status(
                step.id, PipelineStepStatus.PROCESSING, PipelineStepStatus.CANCELLED,
                error_message='任务已被用户取消'
            )
            if fresh is not None and cancel_requested_flag(fresh) and fresh.status != AI_TOOL_STATUS_CANCELLED:
                commit_deferred_cancel(step.ai_tool_id)
            return False

        # 执行步骤
        try:
            result = await driver.execute(step, fresh)

            if result.get('success'):
                async_task_id = result.get('async_task_id')
                if async_task_id:
                    # 步骤创建了 async_task，关联并等待
                    PipelineStepModel.update_async_task_id(step.id, async_task_id)
                    logger.info(f"Step {step.id} dispatched, async_task_id={async_task_id}")
                else:
                    # 步骤直接完成（如 implementation_retry / storyboard_grid_split）
                    result_data = result.get('result_data')
                    PipelineStepModel.update_status_with_retry(
                        step.id,
                        PipelineStepStatus.COMPLETED,
                        result_data=result_data
                    )
                    logger.info(f"Step {step.id} completed directly")
                    # 同步完成的步骤（如 storyboard_first_frame_grid_split）从不经过
                    # PROCESSING 轮询分支，必须在此显式检查阶段完成，否则 before_finish
                    # 阶段完成判定无法触发，父 ai_tool/tasks 状态将永久停滞。
                    await PipelineProcessor._check_ai_tool_stage_completion(
                        step.ai_tool_id, step.stage
                    )
                return True
            else:
                # 处理失败
                error = result.get('error', '未知错误')
                error_type = result.get('error_type', '')

                # 槽位满：安排重试
                if error_type == 'SLOT_FULL':
                    delay = PipelineProcessor._calculate_retry_delay(step.retry_count)
                    PipelineStepModel.schedule_retry(step.id, delay)
                    PipelineStepModel.update_status(step.id, PipelineStepStatus.PENDING)
                    logger.info(f"槽位满，步骤 {step.id} 安排 {delay}s 后重试")
                    return True

                # 其他失败：标记步骤失败
                logger.error(f"Step {step.id} execute failed: {error}")
                PipelineStepModel.update_status(
                    step.id,
                    PipelineStepStatus.FAILED,
                    error_message=error
                )
                return False

        except pymysql.MySQLError as e:
            logger.error(f"Step {step.id} DB error during execute: {e}", exc_info=True)
            PipelineStepModel.update_status(
                step.id,
                PipelineStepStatus.FAILED,
                error_message=f'数据库异常: {str(e)}'
            )
            return False
        except Exception as e:
            logger.error(f"Step {step.id} execute exception: {e}", exc_info=True)
            PipelineStepModel.update_status(
                step.id,
                PipelineStepStatus.FAILED,
                error_message=f'执行异常: {str(e)}'
            )
            return False

    @staticmethod
    def _calculate_retry_delay(retry_count: int) -> int:
        """
        计算重试延迟（指数退避）

        Args:
            retry_count: 当前重试次数

        Returns:
            延迟秒数
        """
        # retry_count=0: 30s, retry_count=1: 60s, retry_count=2: 120s, retry_count=3: 300s, 最多 5 分钟
        base_delays = [30, 60, 120, 300, 300]
        if retry_count < len(base_delays):
            return base_delays[retry_count]
        return 300  # 最多 5 分钟

    # ==================== 结果应用 ====================

    @staticmethod
    def apply_results(ai_tool: AITool, stage: str):
        """
        将步骤结果应用回 ai_tool

        Args:
            ai_tool: AITool 对象
            stage: 阶段名称
        """
        steps = PipelineStepModel.get_by_ai_tool_and_stage(ai_tool.id, stage)

        if stage == PipelineStage.PARAM_PREPARE:
            # 预处理阶段：将步骤结果写回 ai_tool 的对应字段
            updates = {}
            image_path_items = None
            reference_image_items = None

            for step in steps:
                if step.status == PipelineStepStatus.COMPLETED and step.step_type == 'face_mask':
                    masked_video_url = step.result_url
                    if masked_video_url:
                        # 更新 ai_tool 的 video_path 为遮盖后的视频
                        updates['video_path'] = masked_video_url
                        logger.info(
                            f"Applied face_mask result to ai_tool {ai_tool.id}: "
                            f"video_path -> {masked_video_url}"
                        )
                elif step.status == PipelineStepStatus.COMPLETED and step.step_type == PipelineStepType.H3_PROMPT_OPTIMIZE:
                    result = step.get_result_data_dict()
                    optimized = (result.get("optimized_prompt") or "").strip()
                    original = result.get("original_prompt")
                    if original is None:
                        original = getattr(ai_tool, "prompt", None) or ""
                    if not optimized:
                        optimized = original
                    from task.pipeline_drivers.h3_prompt_optimize_util import merge_h3_prompt_extra_config
                    _dialogue_flag = result.get("has_dialogue")
                    updates["prompt"] = optimized
                    updates["extra_config"] = merge_h3_prompt_extra_config(
                        getattr(ai_tool, "extra_config", None),
                        original_prompt=original,
                        optimized_prompt=optimized,
                        variant=result.get("variant") or "",
                        fallback=bool(result.get("fallback")),
                        # 保留 execute 已写入的 KFRef 台词标记；这里不带标记重merge
                        # 会把 has_dialogue 抹成 null，导致驱动永远回退正则。
                        has_dialogue=_dialogue_flag if isinstance(_dialogue_flag, bool) else None,
                    )
                    logger.info(
                        "Applied h3_prompt_optimize to ai_tool %s: fallback=%s variant=%s",
                        ai_tool.id,
                        result.get("fallback"),
                        result.get("variant"),
                    )
                elif step.status == PipelineStepStatus.COMPLETED and step.step_type == 'image_face_mask':
                    masked_image_url = step.result_url
                    if not masked_image_url:
                        continue

                    params = step.get_params_dict()
                    field = params.get('field')
                    index = params.get('index')
                    if not isinstance(index, int):
                        logger.warning(f"image_face_mask step {step.id} missing integer index, skipped")
                        continue

                    if field == 'image_path':
                        if image_path_items is None:
                            image_path_items = [
                                item.strip()
                                for item in (getattr(ai_tool, 'image_path', '') or '').split(',')
                                if item.strip()
                            ]
                        if 0 <= index < len(image_path_items):
                            image_path_items[index] = masked_image_url
                            updates['image_path'] = ','.join(image_path_items)
                            logger.info(
                                f"Applied image_face_mask result to ai_tool {ai_tool.id}: "
                                f"image_path[{index}] -> {masked_image_url}"
                            )
                    elif field == 'reference_images':
                        if reference_image_items is None:
                            raw_reference_images = getattr(ai_tool, 'reference_images', None)
                            try:
                                parsed = json.loads(raw_reference_images) if isinstance(raw_reference_images, str) else raw_reference_images
                            except json.JSONDecodeError:
                                parsed = []
                            reference_image_items = parsed if isinstance(parsed, list) else []
                        if 0 <= index < len(reference_image_items):
                            reference_image_items[index] = masked_image_url
                            updates['reference_images'] = json.dumps(reference_image_items, ensure_ascii=False)
                            logger.info(
                                f"Applied image_face_mask result to ai_tool {ai_tool.id}: "
                                f"reference_images[{index}] -> {masked_image_url}"
                            )

            if updates:
                AIToolsModel.update_only_fields(ai_tool.id, **updates)

    # ==================== 调度器入口 ====================

    @staticmethod
    async def process_all_pending_steps():
        """
        处理所有待处理的 pipeline 步骤（调度器入口）

        流程：
        0. 回收卡死的 PROCESSING 步骤（无 async_task_id 且超时），推进其所属 ai_tool 终态
        1. 获取所有 PENDING 状态的步骤，分发给驱动执行
        2. 获取所有 PROCESSING 状态的步骤，轮询 async_task 状态
        3. 处理重试步骤（next_retry_at <= NOW）
        4. 检查是否有 ai_tool 的所有步骤都完成了，推进 ai_tool 状态
        """
        # 0. 回收卡死步骤（幂等，无卡死时开销为一次走索引的查询）
        try:
            await PipelineProcessor._recover_stuck_processing_steps()
        except Exception as e:
            logger.error(f"Error recovering stuck processing steps: {e}", exc_info=True)

        # 1. 处理 PENDING 状态的步骤（分发任务）
        waiting_steps = PipelineStepModel.get_all_waiting_steps(limit=50)
        if waiting_steps:
            logger.info(f"Dispatching {len(waiting_steps)} waiting pipeline steps")
            # 旧版会一次预建多个 implementation_retry；同一轮只允许执行第一个。
            dispatched_before_finish = set()  # (ai_tool_id, stage) 去重
            for step in waiting_steps:
                try:
                    if PipelineProcessor._is_grid_task_owned_step(step):
                        logger.info(
                            "Skip storyboard grid split step %s in global pipeline scheduler; "
                            "grid_image_task dispatches it after grid image is ready",
                            step.id,
                        )
                        continue
                    key = (step.ai_tool_id, step.stage)
                    is_implementation_retry = (
                        step.stage == PipelineStage.BEFORE_FINISH
                        and step.step_type == PipelineStepType.IMPLEMENTATION_RETRY
                    )
                    if is_implementation_retry:
                        if key in dispatched_before_finish:
                            continue
                        dispatched_before_finish.add(key)

                    success = await PipelineProcessor.dispatch_step(step)

                    # 仅兼容升级前一次预建多个候选的旧步骤。新式单候选步骤的
                    # 下一轮由真实供应商失败后创建，绝不能被历史完成记录跳过。
                    if (
                        success
                        and is_implementation_retry
                        and not PipelineProcessor._is_single_candidate_retry_step(step)
                    ):
                        remaining = [
                            item
                            for item in PipelineStepModel.get_pending_steps(step.ai_tool_id, step.stage)
                            if (
                                item.step_type == PipelineStepType.IMPLEMENTATION_RETRY
                                and not PipelineProcessor._is_single_candidate_retry_step(item)
                            )
                        ]
                        for r in remaining:
                            PipelineStepModel.update_status(
                                r.id, PipelineStepStatus.COMPLETED,
                                result_data={'skipped': True, 'reason': 'legacy_multiple_candidates'}
                            )
                        logger.info(
                            f"Skipped {len(remaining)} legacy before_finish candidates "
                            f"for ai_tool {step.ai_tool_id}"
                        )
                except Exception as e:
                    logger.error(f"Error dispatching step {step.id}: {e}", exc_info=True)

        # 2. 处理 PROCESSING 状态的步骤
        processing_steps = PipelineStepModel.get_processing_steps(limit=50)

        if processing_steps:
            logger.info(f"Processing {len(processing_steps)} pipeline steps")

            # 记录已处理的 ai_tool_id，避免重复检查
            checked_ai_tools = set()

            for step in processing_steps:
                try:
                    await PipelineProcessor._process_single_step(step)

                    # 检查该步骤所属的 ai_tool 是否所有步骤都完成
                    if step.ai_tool_id not in checked_ai_tools:
                        checked_ai_tools.add(step.ai_tool_id)
                        await PipelineProcessor._check_ai_tool_stage_completion(
                            step.ai_tool_id, step.stage
                        )

                except Exception as e:
                    logger.error(f"Error processing step {step.id}: {e}", exc_info=True)

        # 处理重试步骤
        retry_steps = PipelineProcessor.get_ready_to_retry_steps(limit=50)
        if retry_steps:
            logger.info(f"Processing {len(retry_steps)} retry pipeline steps")
            for step in retry_steps:
                try:
                    if PipelineProcessor._is_grid_task_owned_step(step):
                        logger.info(
                            "Skip retrying storyboard grid split step %s in global pipeline scheduler; "
                            "grid_image_task owns this step",
                            step.id,
                        )
                        continue
                    await PipelineProcessor.dispatch_step(step)
                except Exception as e:
                    logger.error(f"Error retrying step {step.id}: {e}", exc_info=True)

    @staticmethod
    def get_ready_to_retry_steps(limit: int = 50) -> List[PipelineStep]:
        """获取可重试的步骤"""
        return PipelineStepModel.get_ready_to_retry_steps(limit)

    @staticmethod
    async def _recover_stuck_processing_steps() -> int:
        """
        回收卡死的 PROCESSING 步骤（无 async_task_id 且 updated_at 超过阈值）。

        dispatch_step 先把步骤置为 PROCESSING、执行后才写回 async_task_id；若进程在
        两者之间异常退出，该步骤将成为永久孤儿（PROCESSING + async_task_id NULL），
        所属 ai_tool 的阶段永久挂起、调度器每轮刷 WARNING（生产 step 6759 挂了 15+ 天）。

        ⚠️ 只把步骤置 FAILED，**不要**在此调用 _check_ai_tool_stage_completion 推进
        ai_tool：该函数的失败分支只改 ai_tools 表（不更新 tasks、不退款），会把
        ai_tool 置为 FAILED，导致 visual_task 的 _check_pipeline_stage 分支
        （要求 WAITING_PARAM_PREPARE/WAITING_BEFORE_FINISH）永远不再命中，退款与
        tasks 终结只能退化到 30 次 max-retry 指数退避兜底。正确路径是把终态化留给
        visual_task：其轮询周期（5s）内 _check_pipeline_stage 检测到步骤 FAILED 即
        一步完成 ai_tool/tasks FAILED + 退款。所有带 pipeline 步骤的任务均为
        TASK_TYPE_GENERATE_VIDEO（visual_task 轮询范围），此闭环完整。

        Returns:
            本轮回收的步骤数
        """
        from config.constant import PipelineConfig

        stuck_steps = PipelineStepModel.get_stuck_processing_steps_without_async_task(
            PipelineConfig.STUCK_PROCESSING_WITHOUT_ASYNC_TASK_TIMEOUT_SECONDS,
            limit=PipelineConfig.STUCK_PROCESSING_RECOVER_LIMIT,
        )
        if not stuck_steps:
            return 0

        from task.queued_cancel import cancel_requested_flag, commit_deferred_cancel

        logger.error(
            "Recovering %s stuck PROCESSING step(s) without async_task_id: ids=%s, "
            "ai_tools=%s (ai_tool 终态化与退款由 visual_task._check_pipeline_stage 完成)",
            len(stuck_steps), [s.id for s in stuck_steps],
            sorted({s.ai_tool_id for s in stuck_steps}),
        )
        stuck_message = (
            "步骤卡死回收：PROCESSING 状态超过 "
            f"{PipelineConfig.STUCK_PROCESSING_WITHOUT_ASYNC_TASK_TIMEOUT_SECONDS} 秒"
            "且无 async_task_id（dispatch 异常中断遗留），已自动标记失败"
        )
        fail_ids = []
        cancel_tool_ids = []
        for step in stuck_steps:
            tool = AIToolsModel.get_by_id(step.ai_tool_id)
            if cancel_requested_flag(tool):
                PipelineStepModel.try_update_status(
                    step.id,
                    PipelineStepStatus.PROCESSING,
                    PipelineStepStatus.CANCELLED,
                    error_message="任务已被用户取消",
                )
                cancel_tool_ids.append(step.ai_tool_id)
            else:
                fail_ids.append(step.id)
        if fail_ids:
            PipelineStepModel.fail_processing_steps_by_ids(fail_ids, error_message=stuck_message)
        for ai_tool_id in sorted(set(cancel_tool_ids)):
            commit_deferred_cancel(ai_tool_id)
        return len(stuck_steps)

    @staticmethod
    async def _process_single_step(step: PipelineStep):
        """处理单个步骤"""
        if not step.async_task_id:
            # 没有关联 async_task，可能是 implementation_retry 等直接执行的步骤
            # 这种情况应该在 dispatch_step 时就已经 COMPLETED 了
            # 如果还是 PROCESSING，可能是异常情况
            # （超过 PipelineConfig 卡死阈值后由 _recover_stuck_processing_steps 回收）
            stuck_seconds = None
            reference_time = step.updated_at or step.created_at
            if reference_time:
                stuck_seconds = max(0, int((datetime.now() - reference_time).total_seconds()))
            logger.warning(
                f"Step {step.id} is PROCESSING but has no async_task_id, "
                f"step_type={step.step_type}, stuck_seconds={stuck_seconds}"
            )
            return

        # 查询 async_task 状态
        async_task = AsyncTasksModel.get_by_id(step.async_task_id)
        if not async_task:
            logger.error(f"async_task {step.async_task_id} not found for step {step.id}")
            PipelineStepModel.update_status(
                step.id,
                PipelineStepStatus.FAILED,
                error_message=f'async_task {step.async_task_id} 不存在'
            )
            return

        if async_task.status == AsyncTaskStatus.COMPLETED:
            # async_task 完成，标记步骤完成
            result_data = {}
            if async_task.result_url:
                result_data['result_url'] = async_task.result_url
            if async_task.result_data:
                result_data.update(async_task.get_result_data_dict())

            PipelineStepModel.update_status(
                step.id,
                PipelineStepStatus.COMPLETED,
                result_data=result_data,
                result_url=async_task.result_url
            )
            logger.info(f"Step {step.id} completed (async_task {step.async_task_id})")

        elif async_task.status in (AsyncTaskStatus.FAILED, AsyncTaskStatus.TIMEOUT):
            # async_task 失败，标记步骤失败
            error = async_task.error_message or 'async_task 失败'
            PipelineStepModel.update_status(
                step.id,
                PipelineStepStatus.FAILED,
                error_message=error
            )
            logger.warning(f"Step {step.id} failed (async_task {step.async_task_id}): {error}")

        # 其他状态（QUEUED, PROCESSING）继续等待

    @staticmethod
    async def _check_ai_tool_stage_completion(ai_tool_id: int, stage: str):
        """
        检查 ai_tool 某阶段是否所有步骤都完成，据此推进 ai_tool 状态

        - param_prepare 全部完成 → ai_tool status 改回 PENDING(0)
        - param_prepare 有失败且无待处理 → ai_tool status 改为 FAILED(-1)

        Args:
            ai_tool_id: ai_tools.id
            stage: 阶段名称
        """
        steps = PipelineStepModel.get_by_ai_tool_and_stage(ai_tool_id, stage)
        if not steps:
            return
        managed_steps = [
            step for step in steps
            if not (
                stage == PipelineStage.BEFORE_FINISH
                and PipelineProcessor._is_grid_task_owned_step(step)
            )
        ]
        if not managed_steps:
            return

        pending = [s for s in managed_steps if s.status in (PipelineStepStatus.PENDING, PipelineStepStatus.PROCESSING)]
        failed = [s for s in managed_steps if s.status in (PipelineStepStatus.FAILED, PipelineStepStatus.TIMEOUT)]
        completed = [s for s in managed_steps if s.status == PipelineStepStatus.COMPLETED]

        total = len(managed_steps)
        logger.info(
            f"Pipeline stage {stage} for ai_tool {ai_tool_id}: "
            f"total={total}, completed={len(completed)}, pending={len(pending)}, failed={len(failed)}"
        )

        # 如果还有 PENDING/PROCESSING 步骤
        if pending:
            # implementation_retry 的下一轮必须由真实供应商失败后创建，并由全局
            # scheduler 分发；阶段检查不得递归执行另一个候选或依据历史完成行跳过。
            if (
                stage == PipelineStage.BEFORE_FINISH
                and any(s.step_type == PipelineStepType.IMPLEMENTATION_RETRY for s in pending)
            ):
                return

            if not any(s.status == PipelineStepStatus.PROCESSING for s in pending):
                from task.queued_cancel import cancel_requested_flag, commit_deferred_cancel
                current_for_cancel = AIToolsModel.get_by_id(ai_tool_id)
                if cancel_requested_flag(current_for_cancel):
                    commit_deferred_cancel(ai_tool_id)
                    return
                next_pending = next((s for s in managed_steps if s.status == PipelineStepStatus.PENDING), None)
                if next_pending:
                    logger.info(f"Dispatching next pending step {next_pending.id} for ai_tool {ai_tool_id}")
                    await PipelineProcessor.dispatch_step(next_pending)
            return

        # 所有步骤已结束（没有 PENDING/PROCESSING 了）
        if stage == PipelineStage.PARAM_PREPARE:
            from model import TasksModel
            from config.constant import (
                AI_TOOL_STATUS_PENDING,
                AI_TOOL_STATUS_FAILED,
                AI_TOOL_STATUS_CANCELLED,
                AI_TOOL_STATUS_WAITING_PARAM_PREPARE,
                TASK_STATUS_QUEUED,
            )

            current = AIToolsModel.get_by_id(ai_tool_id)
            if current and current.status == AI_TOOL_STATUS_CANCELLED:
                # 用户已取消：保持 CANCELLED 终态，不应用结果、不推进回 PENDING、
                # 不覆盖为 FAILED（否则任务会被重新提交上游，违反取消互斥）
                logger.info(f"ai_tool {ai_tool_id} cancelled during param_prepare, keep CANCELLED")
                return
            from task.queued_cancel import cancel_requested_flag, commit_deferred_cancel
            if cancel_requested_flag(current):
                commit_deferred_cancel(ai_tool_id)
                logger.info(f"ai_tool {ai_tool_id} cancel_requested, commit CANCELLED instead of advancing")
                return

            if len(completed) == total:
                # 全部完成：先回写步骤结果，再推进到 PENDING，避免 visual_task 抢先提交旧参数
                # CAS 4→0：与取消接口（4→CANCELLED）互斥，且 cancel_requested=0 才推进
                if current:
                    PipelineProcessor.apply_results(current, stage)
                if AIToolsModel.transition_status(
                    ai_tool_id, [AI_TOOL_STATUS_WAITING_PARAM_PREPARE], AI_TOOL_STATUS_PENDING,
                    block_if_cancel_requested=True,
                ) > 0:
                    TasksModel.update_by_task_id(ai_tool_id, status=TASK_STATUS_QUEUED)
                    logger.info(f"ai_tool {ai_tool_id} param_prepare all completed, status -> PENDING")
            elif failed:
                # 有失败：条件迁移，不覆盖 CANCELLED
                from config.constant import AI_TOOL_ACTIVE_STATUSES
                AIToolsModel.transition_status(
                    ai_tool_id, list(AI_TOOL_ACTIVE_STATUSES), AI_TOOL_STATUS_FAILED,
                    completed_time=datetime.now(),
                )
                logger.warning(f"ai_tool {ai_tool_id} param_prepare has {len(failed)} failed steps, status -> FAILED")

        elif stage == PipelineStage.BEFORE_FINISH:
            from model import TasksModel
            from config.constant import AI_TOOL_STATUS_PENDING, AI_TOOL_STATUS_FAILED, TASK_STATUS_QUEUED, TASK_STATUS_FAILED

            if len(completed) == total:
                # 全部完成：确保 tasks.status 同步（安全兜底）
                ai_tool = AIToolsModel.get_by_id(ai_tool_id)
                if ai_tool and ai_tool.status == AI_TOOL_STATUS_PENDING:
                    TasksModel.update_by_task_id(ai_tool_id, status=TASK_STATUS_QUEUED)
                    logger.info(f"ai_tool {ai_tool_id} before_finish all completed, tasks -> QUEUED")
            elif failed:
                # 所有重试耗尽 → 最终失败
                from config.constant import AI_TOOL_ACTIVE_STATUSES
                AIToolsModel.transition_status(
                    ai_tool_id, list(AI_TOOL_ACTIVE_STATUSES), AI_TOOL_STATUS_FAILED,
                    completed_time=datetime.now(),
                )
                TasksModel.update_by_task_id(ai_tool_id, status=TASK_STATUS_FAILED)
                logger.warning(f"ai_tool {ai_tool_id} before_finish all failed, status -> FAILED")
