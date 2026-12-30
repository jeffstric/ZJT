"""
Video generation task processing

⚠️ 核心模块 - 视频/图片生成任务的提交、状态检查、失败处理、重试调度全链路
修改此文件前务必理解以下架构：

【双状态系统】
  AI_TOOL_STATUS_*  → ai_tools 表（任务主记录，含 project_id、result_url 等）
  TASK_STATUS_*     → tasks 表（调度记录，含 try_count、next_trigger 等）
  两套状态值必须保持一一对应同步更新，否则会导致调度器行为异常。
  对应关系：PENDING↔QUEUED, PROCESSING↔PROCESSING, COMPLETED↔COMPLETED,
            FAILED↔FAILED, SYNC_QUEUED↔SYNC_QUEUED,
            WAITING_PARAM_PREPARE↔WAITING_PARAM_PREPARE,
            WAITING_BEFORE_FINISH↔WAITING_BEFORE_FINISH

【任务生命周期】
  _submit_new_task() → 提交任务（6条退出路径，见函数内注释）
  _check_task_status() → 轮询 PROCESSING 任务状态
  _check_pipeline_stage() → 处理流水线阶段（PARAM_PREPARE / BEFORE_FINISH）
  _handle_task_failure() → 统一失败入口（企业版重试 / 社区版直接失败 + 退费）
  process_task_with_retry() → 调度器主循环（RunningHub 槽位控制 + 过期检查 + 卡死恢复）

【企业版 vs 社区版】
  _enterprise_failure_handler 由企业版模块注册，社区版为 None。
  企业版失败时先尝试 before_finish 切换备用实现方，社区版直接失败+退费。
"""
import logging
import json
import asyncio
import threading
from datetime import datetime, timedelta
from typing import Optional
import uuid
from config.config_util import get_dynamic_config_value
from model import TasksModel, AIToolsModel, RunningHubSlotsModel
from model.runninghub_slots import RunningHubSlot
from config.constant import (
    TASK_TYPE_GENERATE_VIDEO,
    AI_TOOL_STATUS_PENDING,
    AI_TOOL_STATUS_PROCESSING,
    AI_TOOL_STATUS_COMPLETED,
    AI_TOOL_STATUS_FAILED,
    AI_TOOL_STATUS_SYNC_QUEUED,
    AI_TOOL_STATUS_WAITING_PARAM_PREPARE,
    AI_TOOL_STATUS_WAITING_BEFORE_FINISH,
    AI_TOOL_STATUS_DOWNLOADING,
    AI_TOOL_STATUS_CANCELLED,
    TASK_STATUS_QUEUED,
    TASK_STATUS_PROCESSING,
    TASK_STATUS_COMPLETED,
    TASK_STATUS_FAILED,
    TASK_STATUS_SYNC_QUEUED,
    TASK_STATUS_WAITING_PARAM_PREPARE,
    TASK_STATUS_WAITING_BEFORE_FINISH,
    TASK_STATUS_CANCELLED,
    COMFYUI_INSTANCE_BUSY_COOLDOWN_SECONDS,
    RUNNINGHUB_SLOT_FULL_RETRY_DELAY_SECONDS,
    RUNNINGHUB_SLOT_SKIP_GLOBAL_LIMIT,
    RUNNINGHUB_UPSTREAM_CONGEST_RETRY_DELAY_DEFAULT,
    VIDEO_TASK_RETRY_DELAY_MAX_SECONDS,
    TASK_SUBMIT_RETRY_COUNT_DEFAULT,
    TASK_SUBMIT_RETRY_COUNT_MIN,
    TASK_SUBMIT_RETRY_COUNT_MAX,
    SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS,
    get_sync_orphan_grace_seconds
)
from model.ai_tool_pipeline_steps import (
    PipelineStepStatus, PipelineStage, PipelineStepType, PipelineStepModel,
)
from model.ai_tools_log import AIToolsLogModel, AIToolsLogEvent
from model.ai_tools import parse_extra_config_dict
from config.constant import (
    AI_TOOL_CANCELLABLE_STATUSES,
    AI_TOOL_ACTIVE_STATUSES,
    TASK_STATUS_ACTIVE_STATUSES,
)
from task.queued_cancel import cancel_requested_flag, commit_deferred_cancel
from services.generated_video_face_grid_service import maybe_trim_generated_face_grid_prefix
from utils.aigc_explicit_marker import await_explicit_burn
from utils.content_moderation_error import classify_content_moderation
from config.unified_config import DriverImplementationId
from task.visual_drivers.comfyui_instance_pool_registry import get_pool_provider

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# 原视频 job 与 XGY 独立 job 共用的进程内任务认领，防止重叠 tick 重复轮询/转存。
_TASK_IN_FLIGHT_LOCK = threading.Lock()
_TASK_IN_FLIGHT = set()


def _release_comfyui_instance_for_task(ai_tool) -> None:
    """终态兜底回收自托管实例预留；驱动正常释放后再次调用为幂等 no-op。

    provider 经实例池注册表解析（仙宫云/优云智算/后续 AutoDL 池统一入口），
    未知 provider 静默跳过。"""
    if not ai_tool:
        return
    try:
        binding = parse_extra_config_dict(getattr(ai_tool, "extra_config", None)).get("comfyui_instance")
        if not isinstance(binding, dict):
            return
        provider = str(binding.get("provider") or "").strip()
        instance_id = str(binding.get("instance_id") or "").strip()
        if not provider or not instance_id:
            return
        spec = get_pool_provider(provider)
        if spec is None:
            return
        spec.manager.release_instance(ai_tool.id, instance_id)
    except Exception as exc:
        logger.warning(f"释放 ComfyUI 实例预留失败: task={getattr(ai_tool, 'id', None)}, {exc}")


# 企业版失败重试处理器钩子
# 企业版模块加载时通过 register_enterprise_failure_handler() 注册
# 社区版不注册，_enterprise_failure_handler 保持 None
_enterprise_failure_handler = None

# 任务失败 agent 通知器钩子（企业版注册：FAILED 终态后把失败原因回传发起会话的
# 大模型，营销链路用于"音频版权失败 → 询问用户去音轨重试"等引导；社区版不注册）
_agent_failure_notifier = None

# process_func 返回契约（process_task_with_retry 调度循环消费，见该函数文档）：
#   PROCESS_RESULT_SUCCESS   → 任务到达成功终态（COMPLETED/DOWNLOADING）
#   PROCESS_RESULT_FAILED    → 已被 _handle_task_failure 处理为终态失败
#                              （社区版标 FAILED+退费，或企业版接管进入重试流水线）
#   PROCESS_RESULT_IN_FLIGHT → 提交/流转成功但任务仍在进行（pipeline/sync/异步提交/
#                              拥堵重排队/轮询宽限/孤儿重置/结果获取重试），处理函数已自行维护状态
#   True（遗留）             → 兼容旧调用点，按成功计（新代码勿再返回裸 True）
#   False / None             → transient 失败或仍在轮询，调度循环按 try_count 退避后再调度
PROCESS_RESULT_SUCCESS = "SUCCESS"
PROCESS_RESULT_FAILED = "FAILED"
PROCESS_RESULT_IN_FLIGHT = "IN_FLIGHT"


def register_enterprise_failure_handler(handler):
    """
    注册企业版失败重试处理器

    由 enterprise/__init__.py 在加载时调用，将 before_finish 重试逻辑
    注入到主任务处理流程中。社区版不调用此函数，重试逻辑不生效。

    Args:
        handler: 重试处理函数，签名为:
            handler(task_id, ai_tool_type, reason, user_id, project_id=None) -> bool|None
            返回 True 表示已进入重试流程，返回 None/False 表示无可用重试
    """
    global _enterprise_failure_handler
    _enterprise_failure_handler = handler
    logger.info("[Enterprise] Failure retry handler registered")


def register_agent_failure_notifier(handler):
    """
    注册任务失败 agent 通知器

    由 enterprise/__init__.py 在加载时调用：任务到达 FAILED 终态（无可用重试）
    后，把失败原因通知到发起会话的大模型（见 enterprise/services/
    agent_failure_notifier.py）。社区版不调用此函数，通知不生效。

    Args:
        handler: 通知函数，签名为:
            handler(task_id, reason, project_id=None) -> None
            实现方自行保证幂等与自容错；主流程以 daemon 线程调用、不等待结果
    """
    global _agent_failure_notifier
    _agent_failure_notifier = handler
    logger.info("[Enterprise] Agent failure notifier registered")


def _notify_agent_failure_async(task_id, reason, project_id):
    """daemon 线程中调用通知器，异常只记日志（绝不影响失败主流程/调度循环）"""
    try:
        _agent_failure_notifier(task_id, reason, project_id=project_id)
    except Exception as e:
        logger.warning(f"Agent failure notifier error for task {task_id}: {e}")


def _log_cancel_guard_rejected(task_id, user_id, action):
    """提交前 CAS 抢占失败（任务已被用户取消）：记录日志并放弃调用上游。"""
    logger.info(f"Task {task_id} cancel guard rejected at '{action}', skipping (already cancelled or state changed)")
    try:
        AIToolsLogModel.log(task_id, AIToolsLogEvent.CANCEL_GUARD_REJECTED,
                            user_id=user_id,
                            message=f"提交前检查发现任务已取消，放弃调用上游（{action}）")
    except Exception:
        pass

def _is_test_mode_enabled():
    """动态获取测试模式状态"""
    return get_dynamic_config_value("test_mode", "enabled", default=False)

def _get_max_retry_count():
    """动态获取最大重试次数"""
    return get_dynamic_config_value("task_queue", "max_retry_count", default=30)

def _get_submit_retry_count():
    """提交阶段「请求未送达上游」失败的连续次数上限，支持管理后台热更新。

    读取链同 _get_max_retry_count：system_config(task_queue.submit_retry_count) →
    YAML → 常量默认值（TASK_SUBMIT_RETRY_COUNT_DEFAULT=3）。越界/非法值钳制到
    [MIN, MAX] 并告警，保证调度器永不因配置错误停摆。
    """
    default_count = int(TASK_SUBMIT_RETRY_COUNT_DEFAULT)
    raw = get_dynamic_config_value(
        "task_queue", "submit_retry_count", default=default_count
    )
    try:
        value = int(raw)
    except (TypeError, ValueError):
        logger.warning(
            "[submit-retry] task_queue.submit_retry_count 非法值 %r，回退默认 %s",
            raw, default_count,
        )
        return default_count
    min_count = int(TASK_SUBMIT_RETRY_COUNT_MIN)
    max_count = int(TASK_SUBMIT_RETRY_COUNT_MAX)
    if value < min_count or value > max_count:
        logger.warning(
            "[submit-retry] task_queue.submit_retry_count=%s 越界，钳制到 [%s, %s]",
            value, min_count, max_count,
        )
        return max(min_count, min(value, max_count))
    return value

def _get_task_expire_days():
    """动态获取任务过期天数"""
    return get_dynamic_config_value("task_queue", "task_expire_days", default=7)

def _is_expire_check_enabled():
    """动态获取是否启用过期检查"""
    return get_dynamic_config_value("task_queue", "enable_expire_check", default=True)


def _normalize_failure_reason(reason):
    """将外部驱动返回的失败原因转换成可写入数据库的字符串。

    内容审核/违禁类错误会改写为面向用户的中文提示（方案 A，见
    docs/image/content_moderation_error_design.md）。
    """
    from utils.content_moderation_error import (
        extract_api_error_fields,
        format_user_facing_moderation_error,
        rewrite_failure_reason_if_moderation,
    )

    if reason is None:
        return "任务失败"
    if isinstance(reason, str):
        return rewrite_failure_reason_if_moderation(reason)
    if isinstance(reason, dict):
        error_code, error_message, error_type = extract_api_error_fields(reason)
        friendly = format_user_facing_moderation_error(
            error_code=error_code,
            error_message=error_message,
            error_type=error_type,
        )
        if friendly:
            return friendly
        message = reason.get("message")
        if isinstance(message, str) and message:
            return rewrite_failure_reason_if_moderation(message)
    try:
        return rewrite_failure_reason_if_moderation(json.dumps(reason, ensure_ascii=False))
    except (TypeError, ValueError):
        return rewrite_failure_reason_if_moderation(str(reason))


def _resolve_submit_failure_reason(error, error_type, error_detail=None):
    """提交失败时计算写入 ai_tools.message 的失败原因。

    驱动归类为 SYSTEM 时也可能命中内容审核特征（部分供应商把审核拒绝归为系统错误），
    此时同样保留原文，避免违规信息被「服务异常」屏蔽导致前端无法识别。

    error_detail 参与判定（2026-12-01）：驱动把网关 4xx 业务错误响应体放进
    error_detail，而 error 固定成「服务异常，请联系技术支持」。例如火山 Seedance
    对输入参考视频的版权拦截（InputVideoSensitiveContentDetected.PolicyViolation）
    只存在于 error_detail 中，此前被整体吞成"服务异常"，用户与 Agent 均无法得知
    需要更换参考视频。详情命中审核特征时优先返回友好文案。
    """
    from utils.content_moderation_error import (
        is_content_moderation_user_message,
        rewrite_failure_reason_if_moderation,
    )

    if error_type == "USER" or classify_content_moderation(error_message=error or ""):
        return error

    if error_detail:
        rewritten = rewrite_failure_reason_if_moderation(str(error_detail))
        if is_content_moderation_user_message(rewritten):
            return rewritten

    return "服务异常，请联系技术支持"


def _resolve_poll_failure_reason(error, error_type, error_detail=None):
    """轮询失败时从内部详情恢复内容审核原因，其他错误保持现有文案。"""
    if error_type == "USER" or not error_detail:
        return error

    from utils.content_moderation_error import (
        is_content_moderation_user_message,
        rewrite_failure_reason_if_moderation,
    )

    rewritten = rewrite_failure_reason_if_moderation(str(error_detail))
    if is_content_moderation_user_message(rewritten):
        return rewritten
    return error


if _is_test_mode_enabled():
    logger.info("=" * 60)
    logger.info("TEST MODE ENABLED - Using mock API responses")
    logger.info("=" * 60)


def calculate_next_retry_delay(try_count):
    """
    Calculate next retry delay time

    RUNNING 轮询与失败重试共用此退避；封顶 VIDEO_TASK_RETRY_DELAY_MAX_SECONDS，
    保证上游任务完成到被调度器发现之间的空窗不超过该封顶值
    （360s 封顶时代实测成片跑完后最久 195s+ 才被发现，分镜长时间停在「生成中」）。

    Args:
        try_count: Number of attempts made

    Returns:
        Delay in seconds, maximum VIDEO_TASK_RETRY_DELAY_MAX_SECONDS
    """
    base_delay = 3
    delay_seconds = base_delay * (2 ** (try_count - 1))
    return min(delay_seconds, VIDEO_TASK_RETRY_DELAY_MAX_SECONDS)


def _refund_computing_power(ai_tool, reason: str) -> bool:
    """
    退还算力 - 两层回退机制

    ⚠️ 退费金额计算优先级（resolve_refund_amount，修改时必须保持）：
      1. ai_tools.transaction_id 关联扣费流水 → 实际扣减金额原额退还（推荐，
         免疫供应商切换/价格热更新的扣返不一致）
      2. get_computing_power_for_task() 重算 → 考虑实现方修饰符、分辨率等上下文
      3. TASK_COMPUTING_POWER[type] → 旧静态配置回退（不含修饰符，可能金额不准）

    退费流水号为 refund-{原扣费流水号}，天然幂等防重复退费。

    ⚠️ 此函数在异步上下文中被同步调用（_handle_task_failure 是同步函数），
    内部直调算力 service 是同步 DB 事务，会短暂占用调用线程（较原 HTTP 自调用
    少一次网络往返）。入账路径不依赖用户 auth_token——登出/被顶号/重置密码的
    用户同样能退（生产事故：无 token 用户退款被 NO_VALID_TOKEN 永久卡死）。

    Args:
        ai_tool: AITool 对象
        reason: 退还原因（仅用于日志）

    Returns:
        bool: True = 退费成功 / 幂等跳过（已退过）/ 无扣费主体（无 user_id），
              钱两讫，调用方无需提示；
              False = 退费尝试失败或金额无法解析（历史所有失败路径均静默
              return，取消接口的「退款处理中」提示因此成为死代码——退款失败
              用户无感知，只能靠对账兜底。现以返回值显式上报，调用方据此
              提示用户并落入补偿名单）。
    """
    try:
        user_id = ai_tool.user_id
        ai_tool_type = ai_tool.type
        task_id = ai_tool.id

        if not user_id:
            logger.warning(f"Task {task_id} has no user_id, skipping refund")
            return True

        from utils.computing_power import (
            resolve_refund_amount,
            build_refund_transaction_id,
            is_already_refunded,
            power_change_settled,
            apply_power_increase_internal,
        )

        if is_already_refunded(ai_tool):
            logger.info(f"Task {task_id} already refunded (idempotent transaction), skipping")
            return True

        computing_power = resolve_refund_amount(ai_tool, task_type=ai_tool_type)

        if not computing_power:
            # 金额解析失败：可能任务本免费，也可能扣费流水缺失导致无法原额退还。
            # 保守按失败上报（False），宁可让免费任务的用户多看一眼提示，
            # 不可让已扣费用户对退款失败无感知。
            logger.warning(f"Task {task_id} type {ai_tool_type} has no computing power config")
            return False

        transaction_id = build_refund_transaction_id(ai_tool) or str(uuid.uuid4())
        logger.info(f"Refunding {computing_power} computing power for user {user_id}, reason: {reason}")

        # 内部路径直调算力服务：不再先取用户 auth_token 换 user_id（登出/被顶号/
        # 改密用户会 NO_VALID_TOKEN 导致退款永久失败，只能靠补偿任务空转兜底）
        success, message, _ = apply_power_increase_internal(
            user_id=user_id,
            computing_power=computing_power,
            transaction_id=transaction_id,
        )

        if power_change_settled(success, message):
            logger.info(f"Task {task_id} refund ({computing_power}) processed successfully")
            return True

        logger.error(f"Task {task_id} refund ({computing_power}) failed: {message}")
        return False

    except Exception as e:
        logger.error(f"Failed to process refund for task {ai_tool.id}: {e}")
        return False


async def _submit_new_task(ai_tool):
    """
    使用驱动架构提交新任务 (status == AI_TOOL_STATUS_PENDING)

    ⚠️ 7条退出路径（修改时请逐一确认影响，返回值含义见模块级 PROCESS_RESULT_* 契约）：
      1. Pipeline PARAM_PREPARE → WAITING_PARAM_PREPARE, return IN_FLIGHT
      2. Sync mode → 提交到进程池, SYNC_QUEUED, return IN_FLIGHT
      3. Mock 短路 → 直接 PROCESSING, return IN_FLIGHT
      4. Driver 创建失败 → _handle_task_failure → FAILED
      5. 同步 API 成功 → 直接 COMPLETED（含媒体下载缓存）, return SUCCESS
      6. 异步提交成功 → PROCESSING + project_id, return IN_FLIGHT
      7. 提交失败/异常 → _handle_task_failure（企业版重试 / 社区版失败+退费）

    Args:
        ai_tool: AITool 对象

    Returns:
        PROCESS_RESULT_SUCCESS / PROCESS_RESULT_IN_FLIGHT / PROCESS_RESULT_FAILED / False
        （False 表示 transient 失败，调度循环按 try_count 退避后再调度）

    提交阶段请求未送达上游（驱动声明 request_sent=False，建连阶段就失败）的失败在
    tasks.submit_retry_count 单独计数：连续达到 task_queue.submit_retry_count 次即不再
    退避，改走 _handle_task_failure 并允许切换实现方（见 _count_submit_not_delivered）。
    """
    from task.visual_drivers import VideoDriverFactory
    from config.unified_config import (
        UnifiedConfigRegistry,
        get_implementation_id,
        get_implementation_name,
        is_runninghub_task,
    )
    from task.sync_task_executor import get_sync_task_executor

    ai_tool_type = ai_tool.type
    # ⚠️ 命名陷阱：task_id 实际上是 ai_tools 表的 id，不是 tasks 表的 id
    # tasks 表的 id 在 process_task_with_retry 中通过 task.id 获取
    # 后续重构应改为 ai_tools_id 以避免混淆
    task_id = ai_tool.id

    if _is_test_mode_enabled():
        logger.info(f"[TEST MODE] [DRIVER] Submitting task {task_id} (type: {ai_tool_type})")

    try:
        from task.mock_interceptor import is_mock_enabled, visual_async_submit_result
        mock_enabled = is_mock_enabled()

        # 0a. 检查 param_prepare 步骤（流水线预处理阶段）
        from task.pipeline_processor import PipelineProcessor
        pending_prep = PipelineProcessor.get_pending_steps(task_id, PipelineStage.PARAM_PREPARE)
        if pending_prep:
            # CAS 0→4：与用户取消（0/3/4→CANCELLED）互斥。抢占失败说明任务已被
            # 取消（或状态异常），放弃进入流水线，避免取消后仍分发预处理步骤。
            if AIToolsModel.transition_status(
                task_id, [AI_TOOL_STATUS_PENDING], AI_TOOL_STATUS_WAITING_PARAM_PREPARE,
                block_if_cancel_requested=True,
            ) == 0:
                _log_cancel_guard_rejected(task_id, ai_tool.user_id, 'param_prepare')
                return True
            TasksModel.update_by_task_id(task_id, status=TASK_STATUS_WAITING_PARAM_PREPARE)
            logger.info(f"Task {task_id} has {len(pending_prep)} param_prepare steps, entering pipeline")
            return PROCESS_RESULT_IN_FLIGHT  # 调度器会自动分发 PENDING 步骤

        # 0b. 获取 implementation 并立即记录（确保无论后续成功/失败/异常都有记录）
        # 优先使用已记录的 implementation（如由 retry driver 设置），回退到用户偏好
        implementation_name = None
        if ai_tool.implementation:
            existing_impl_name = get_implementation_name(ai_tool.implementation)
            if existing_impl_name and existing_impl_name != 'unknown':
                implementation_name = existing_impl_name
                logger.info(f"Using recorded implementation {existing_impl_name} (id: {ai_tool.implementation}) for task {task_id}")

        if implementation_name:
            compatible, incompat_reason = VideoDriverFactory.probe_input_compatibility(
                implementation_name, ai_tool,
            )
            if not compatible:
                if VideoDriverFactory.tool_has_implementation_lock(ai_tool):
                    logger.warning(
                        f"Task {task_id} locked implementation {implementation_name} "
                        f"rejects this input: {incompat_reason}"
                    )
                    return _handle_task_failure(
                        task_id=task_id, ai_tool_type=ai_tool_type,
                        reason=incompat_reason or "当前固定的实现方不支持该输入",
                        user_id=ai_tool.user_id,
                    )
                logger.info(
                    f"Task {task_id} recorded implementation {implementation_name} "
                    f"is input-incompatible ({incompat_reason}), re-selecting"
                )
                implementation_name = None

        if not implementation_name:
            implementation_name, select_error = VideoDriverFactory.resolve_implementation_for_user(
                ai_tool_type, ai_tool.user_id, compatibility_tool=ai_tool,
            )
            if not implementation_name:
                select_error = select_error or {}
                return _handle_task_failure(
                    task_id=task_id, ai_tool_type=ai_tool_type,
                    reason=select_error.get("message") or f"不支持的任务类型: {ai_tool_type}",
                    user_id=ai_tool.user_id,
                )

        if implementation_name:
            implementation_id = get_implementation_id(implementation_name)
            if implementation_id > 0:
                AIToolsModel.update_only_fields(task_id, implementation=implementation_id)
                ai_tool.implementation = implementation_id
                logger.info(f"Recorded implementation {implementation_name} (id: {implementation_id}) for task {task_id}")
                AIToolsLogModel.log(task_id, AIToolsLogEvent.IMPLEMENTATION_SELECTED,
                                   user_id=ai_tool.user_id,
                                   implementation=implementation_id,
                                   message=f"选用实现方: {implementation_name}",
                                   detail={'impl_name': implementation_name, 'impl_id': implementation_id})

                # 首次提交记录实现方尝试（attempt_number=1）。
                # 不能用 ai_tool.implementation 是否为空判断：画布创建时会预写 implementation
                # （用于分辨率/算力），预写后旧逻辑会漏写 attempt，导致仪表盘无统计。
                # 重试由 ImplementationRetryPipelineDriver 先写 attempt>=2 再入队，
                # 因此「已有任意 attempt」时跳过即可，避免重复 create。
                try:
                    from model.implementation_attempts import ImplementationAttemptModel
                    attempted = ImplementationAttemptModel.get_attempted_implementations(task_id)
                    if not attempted:
                        ImplementationAttemptModel.create(
                            ai_tool_id=task_id,
                            implementation=implementation_id,
                            attempt_number=1,
                            status=0,
                            started_at=datetime.now()
                        )
                except Exception as e:
                    logger.warning(f"Failed to record implementation attempt for task {task_id}: {e}")
            else:
                logger.warning(f"Implementation name '{implementation_name}' not found in IMPLEMENTATION_TO_ID mapping for task {task_id}")

            impl_config = UnifiedConfigRegistry.get_implementation(implementation_name)

            # 检查是否为同步模式 - 分流到进程池
            if impl_config and impl_config.sync_mode:
                # 先 CAS 0→3（SYNC_QUEUED）再入池：与用户取消互斥。抢占失败说明
                # 任务已被取消，不入池；worker 侧执行前还会 CAS 3→1 再校验一次。
                if AIToolsModel.transition_status(
                    task_id, [AI_TOOL_STATUS_PENDING], AI_TOOL_STATUS_SYNC_QUEUED,
                    block_if_cancel_requested=True,
                ) == 0:
                    _log_cancel_guard_rejected(task_id, ai_tool.user_id, 'sync_pool_dispatch')
                    return True
                TasksModel.update_by_task_id(task_id, status=TASK_STATUS_SYNC_QUEUED)
                executor = get_sync_task_executor()
                if executor.is_running():
                    submitted = executor.submit(task_id, ai_tool_type, implementation_name)
                    if submitted:
                        logger.info(f"[SyncTask] Task {task_id} submitted to sync task executor (sync_mode implementation: {impl_config.name})")
                        return PROCESS_RESULT_IN_FLIGHT

                    # 入池失败：回滚 3→0，让外层重试（CAS 防止覆盖期间发生的取消）
                    AIToolsModel.transition_status(
                        task_id, [AI_TOOL_STATUS_SYNC_QUEUED], AI_TOOL_STATUS_PENDING
                    )
                    TasksModel.update_by_task_id(task_id, status=TASK_STATUS_QUEUED)
                    logger.error(
                        f"[SyncTask] Submit failed for task {task_id} implementation={implementation_name}; outer retry will backoff"
                    )
                    return False
                else:
                    # 执行器未运行：回滚 3→0 走普通流程
                    AIToolsModel.transition_status(
                        task_id, [AI_TOOL_STATUS_SYNC_QUEUED], AI_TOOL_STATUS_PENDING
                    )
                    TasksModel.update_by_task_id(task_id, status=TASK_STATUS_QUEUED)
                    logger.warning(f"[SyncTask] Sync task executor not running, falling back to normal processing")

        # ===== E2E Mock 短路（保留 param_prepare 与 sync_mode 调度之后，仅拦截普通异步 driver）=====
        if mock_enabled:
            mock = visual_async_submit_result(ai_tool_type)
            project_id = mock["project_id"]
            if AIToolsModel.transition_status(
                task_id, [AI_TOOL_STATUS_PENDING], AI_TOOL_STATUS_PROCESSING,
                block_if_cancel_requested=True, project_id=project_id,
            ) == 0:
                _log_cancel_guard_rejected(task_id, ai_tool.user_id, 'mock_submit')
                return True
            TasksModel.update_by_task_id(task_id, status=TASK_STATUS_PROCESSING)
            logger.info(f"[MOCK] visual async submit short-circuit task={task_id} pid={project_id}")
            return PROCESS_RESULT_IN_FLIGHT
        # ==============================================================================

        # 1. 优先使用记录的 implementation 创建驱动，确保重试时使用正确的实现方
        driver = None
        create_error = None
        if ai_tool.implementation:
            impl_name = get_implementation_name(ai_tool.implementation)
            if impl_name and impl_name != 'unknown':
                driver, create_error = VideoDriverFactory.create_driver_by_implementation_result(impl_name)

        if not driver:
            driver, create_error = VideoDriverFactory.create_driver_by_type_result(
                ai_tool_type, user_id=ai_tool.user_id,
            )

        if not driver:
            # 使用同一次创建调用返回的原因，不在返回后再读类变量
            if create_error:
                error_message = create_error.get("message", f"不支持的任务类型: {ai_tool_type}")
                logger.error(f"Failed to create driver for type {ai_tool_type}: {error_message}")
            else:
                error_message = f"不支持的任务类型: {ai_tool_type}"
                logger.error(f"Unsupported driver type: {ai_tool_type}")
            # 尝试通过 before_finish 切换备用实现方重试
            return _handle_task_failure(
                task_id=task_id, ai_tool_type=ai_tool_type,
                reason=error_message, user_id=ai_tool.user_id
            )

        logger.info(f"Using driver: {driver.driver_name} for task {task_id}")

        # 多密钥轮换：从槽位表反查本任务领用的密钥 index，注入到 driver
        # （槽位在 generate_video_task 中获取时已写入 api_key_index；
        #  这里通过 slot 反查而非对象属性传递，因 ai_tool 是重新查询的新对象）
        # ⚠️ 按实现方级供应商判定：任务类型挂载的非 RunningHub 实现方（如 H3 的
        # AutoDL）绝不能注入 RunningHub 池密钥——会覆盖其自身 token 导致上游 401
        # （事故 ai_tools 13439/13440）
        from task import runninghub_key_pool
        from model.runninghub_slots import RunningHubSlot
        rh_key_index = runninghub_key_pool.RUNNINGHUB_GLOBAL_KEY_INDEX
        if is_runninghub_task(ai_tool, getattr(driver, 'driver_name', None)):
            _task_row = TasksModel.get_by_task_id(task_id)
            if _task_row:
                rh_key_index = await runninghub_key_pool.get_key_index_for_slot_async(
                    _task_row.id, RunningHubSlot.SOURCE_TASK
                )
            if rh_key_index != runninghub_key_pool.RUNNINGHUB_GLOBAL_KEY_INDEX:
                rh_api_key = await runninghub_key_pool.get_key_by_index_async(rh_key_index)
                if rh_api_key and hasattr(driver, '_apply_api_key'):
                    driver._apply_api_key(rh_api_key)
        
        # ⚠️ 取消互斥闸门（CAS 0→1）：必须在调用 driver.submit_task（上游 HTTP）之前执行。
        # 与取消接口的条件更新（status IN (0,3,4) → CANCELLED）在同一行上竞争，
        # DB 行锁保证串行：抢占成功则取消接口必然失败（409），取消成功则此处必然
        # affected=0 —— 已取消的任务绝不会再被调用上游接口。
        if AIToolsModel.transition_status(
            task_id, [AI_TOOL_STATUS_PENDING], AI_TOOL_STATUS_PROCESSING,
            block_if_cancel_requested=True,
        ) == 0:
            _log_cancel_guard_rejected(task_id, ai_tool.user_id, 'upstream_submit')
            return True
        TasksModel.update_by_task_id(task_id, status=TASK_STATUS_PROCESSING)

        # 2. 调用驱动提交任务
        import inspect
        if inspect.iscoroutinefunction(driver.submit_task):
            result = await driver.submit_task(ai_tool)
        else:
            result = driver.submit_task(ai_tool)
        
        # 3. 处理提交结果
        if not result.get("success"):
            error = result.get("error", "未知错误")
            error_type = result.get("error_type", "SYSTEM")
            error_detail = result.get("error_detail", "")

            logger.error(f"Task {task_id} submission failed: {error}")
            if error_detail:
                logger.error(f"Error detail: {error_detail}")
            AIToolsLogModel.log(task_id, AIToolsLogEvent.UPSTREAM_FAILED,
                               user_id=ai_tool.user_id,
                               message=f"提交失败: {error}",
                               detail={'error': error, 'error_type': error_type,
                                       'error_detail': error_detail,
                                       # None = 驱动未声明；False = 建连阶段就失败，请求未到上游
                                       'request_sent': result.get("request_sent")})

            # 多密钥熔断反馈：非上游拥堵的失败计入密钥失败计数（按实现方级供应商判定，
            # 非 RunningHub 实现方的失败不得污染 RunningHub 密钥熔断统计）
            is_upstream_congested = (
                result.get("retry") and result.get("retry_reason") == "UPSTREAM_CONGESTED"
            )
            is_runninghub = is_runninghub_task(ai_tool, getattr(driver, 'driver_name', None))
            is_xgy = ai_tool.implementation in SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS
            if not is_upstream_congested and is_runninghub:
                await runninghub_key_pool.report_failure_async(rh_key_index, error)

            # RH 上游限流 / XGY 实例池满：回 QUEUED 延迟重试，不消耗 try_count、
            # 不退算力、不切换实现方。XGY 未真正 acquire 时本地没有实例预留可释放。
            if is_upstream_congested and (is_runninghub or is_xgy):
                delay = COMFYUI_INSTANCE_BUSY_COOLDOWN_SECONDS
                if is_runninghub:
                    rh_task = TasksModel.get_by_task_id(task_id)
                    if rh_task:
                        RunningHubSlotsModel.release_slot(rh_task.id, source=RunningHubSlot.SOURCE_TASK)
                    await runninghub_key_pool.report_congested_async(rh_key_index)
                    delay = get_dynamic_config_value(
                        "runninghub", "upstream_congest_retry_delay",
                        default=RUNNINGHUB_UPSTREAM_CONGEST_RETRY_DELAY_DEFAULT
                    )
                next_trigger = datetime.now() + timedelta(seconds=delay)
                _requeue_upstream_congested(task_id, delay, next_trigger)
                return PROCESS_RESULT_IN_FLIGHT  # 已自行设置 next_trigger，外层不得再退避覆盖

            # 处理需要重试的情况（通常是网络异常）
            if result.get("retry"):
                # 请求确定没到上游（驱动声明 request_sent=False）：上游不可能受理，单独计数，
                # 连续达到 task_queue.submit_retry_count 即按明确失败收口。不能等到 try_count
                # 用满 max_retry_count——那 30 轮是给「已提交、等结果」的轮询预算
                # （2026-12-20 DNS 故障：单次提交 0.13s 即失败，任务却空等 43 分钟）。
                if result.get("request_sent") is False:
                    submit_failures = _count_submit_not_delivered(task_id)
                    if submit_failures is not None and submit_failures >= _get_submit_retry_count():
                        logger.warning(
                            f"Task {task_id} submission never reached upstream "
                            f"for {submit_failures} consecutive attempts, failing fast"
                        )
                        return _handle_task_failure(
                            task_id=task_id, ai_tool_type=ai_tool_type,
                            reason=(
                                f"{_resolve_submit_failure_reason(error, error_type, error_detail)}"
                                f"（请求未能送达供应商，已连续失败 {submit_failures} 次）"
                            ),
                            user_id=ai_tool.user_id,
                            # 请求没发出去，上游未受理：不存在跨供应商重复计费，允许切换实现方
                            allow_implementation_retry=True,
                        )

                logger.warning(f"Task {task_id} will retry later due to network error")
                # 回滚抢占的 PROCESSING(1) → PENDING(0)，让下一轮调度以 PENDING 重新提交
                AIToolsModel.transition_status(
                    task_id, [AI_TOOL_STATUS_PROCESSING], AI_TOOL_STATUS_PENDING
                )
                # 返回 False，让 process_task_with_retry 增加重试计数并设置延迟
                return False
            
            # 明确的提交失败可切换实现方；结果未知时上游可能已受理，禁止跨供应商重试。
            return _handle_task_failure(
                task_id=task_id, ai_tool_type=ai_tool_type,
                reason=_resolve_submit_failure_reason(error, error_type, error_detail),
                user_id=ai_tool.user_id,
                allow_implementation_retry=not result.get("submission_uncertain", False),
            )
        
        # 4. 提交成功，检查是否同步模式
        if result.get("sync_mode"):
            # 同步 API 直接返回结果，无需轮询
            result_url = result.get("result_url")

            media_type = "video"
            if result_url:
                ext = result_url.split('?')[0].split('.')[-1].lower()
                if ext in ['jpg', 'jpeg', 'png', 'gif', 'webp']:
                    media_type = "image"

            # 判断是否已经是本地路径（以 /upload/ 开头）
            # 如果是，则跳过下载，直接使用
            is_local_path = result_url and result_url.startswith("/upload/")

            if is_local_path:
                # 已经是本地路径，无需下载
                final_url = result_url
                logger.info(f"Sync task result is already local: {result_url}")
            else:
                # 下载并缓存媒体文件
                from utils.media_cache import download_and_cache

                AIToolsLogModel.log(task_id, AIToolsLogEvent.DOWNLOAD_STARTED,
                                   user_id=ai_tool.user_id,
                                   message="开始下载结果文件（同步任务）",
                                   detail={'source_url': result_url, 'media_type': media_type})
                download_start = datetime.now()
                # 下载并缓存，如果失败则使用原URL
                cached_url = await download_and_cache(result_url, task_id, media_type)
                final_url = cached_url if cached_url else result_url
                download_ms = int((datetime.now() - download_start).total_seconds() * 1000)

                logger.info(f"Sync task media cached: {result_url} -> {final_url}")
                AIToolsLogModel.log(task_id, AIToolsLogEvent.DOWNLOAD_COMPLETED,
                                   user_id=ai_tool.user_id,
                                   message="下载/缓存完成（同步任务）",
                                   duration_ms=download_ms,
                                   detail={'source_url': result_url, 'final_url': final_url})

            postprocess = await maybe_trim_generated_face_grid_prefix(
                ai_tool_id=task_id,
                result_url=final_url,
                media_type=media_type,
            )
            final_url = postprocess.result_url
            completed = AIToolsModel.transition_with_cdn_sync(
                task_id,
                [AI_TOOL_STATUS_PROCESSING],
                AI_TOOL_STATUS_COMPLETED,
                result_url=final_url,
                completed_time=datetime.now(),
            )
            if not completed:
                logger.info(f"Sync task {task_id} completion CAS missed, keep current state")
                return PROCESS_RESULT_SUCCESS
            TasksModel.update_by_task_id(task_id, status=TASK_STATUS_COMPLETED)

            # 标记当前实现方尝试为成功
            try:
                from model.implementation_attempts import ImplementationAttemptModel, ATTEMPT_STATUS_SUCCESS
                ImplementationAttemptModel.mark_active_attempt_completed(task_id, ATTEMPT_STATUS_SUCCESS)
            except Exception as e:
                logger.warning(f"Failed to mark attempt as success for sync task {task_id}: {e}")

            # 供应商切换差价结算（多扣退差/少扣补收，幂等；to_thread 避免阻塞事件循环）
            try:
                from utils.computing_power import settle_success_diff_for_task
                await asyncio.to_thread(settle_success_diff_for_task, task_id)
            except Exception as e:
                logger.warning(f"Settle diff failed for sync task {task_id}: {e}")

            logger.info(f"Sync task {task_id} completed with result: {final_url}")
            AIToolsLogModel.log(task_id, AIToolsLogEvent.TASK_COMPLETED,
                               user_id=ai_tool.user_id, status_to=AI_TOOL_STATUS_COMPLETED,
                               message="任务完成（同步任务）",
                               detail={'result_url': final_url})
            return PROCESS_RESULT_SUCCESS

        # 5. 异步模式，更新数据库
        project_id = result.get("project_id")

        if not project_id:
            logger.error(f"Task {task_id} submitted but no project_id returned")
            # 尝试通过 before_finish 切换备用实现方重试
            return _handle_task_failure(
                task_id=task_id, ai_tool_type=ai_tool_type,
                reason="服务异常，未返回任务ID",
                user_id=ai_tool.user_id
            )
        
        # 自托管 ComfyUI 驱动可返回通用实例绑定；与 project_id 在同一次 CAS 落库。
        persist_fields = {"project_id": project_id}
        instance_binding = result.get("instance_binding")
        if isinstance(instance_binding, dict) and instance_binding.get("instance_id"):
            extra_config = parse_extra_config_dict(getattr(ai_tool, "extra_config", None))
            extra_config["comfyui_instance"] = {
                "provider": str(instance_binding.get("provider") or ""),
                "instance_id": str(instance_binding["instance_id"]),
            }
            persist_fields["extra_config"] = json.dumps(extra_config, ensure_ascii=False)

        # 提交已成功。只在仍为 PROCESSING 时写下 project_id，避免覆盖期间落成的终态。
        if AIToolsModel.transition_status(
            task_id,
            [AI_TOOL_STATUS_PROCESSING],
            AI_TOOL_STATUS_PROCESSING,
            **persist_fields,
        ) == 0:
            logger.info(f"Task {task_id} project_id write skipped, status left PROCESSING")
            return PROCESS_RESULT_IN_FLIGHT
        TasksModel.update_by_task_id(task_id, status=TASK_STATUS_PROCESSING)
        
        # 如果是 RunningHub 任务（按实现方级判定），更新槽位的 project_id
        is_runninghub = is_runninghub_task(ai_tool, getattr(driver, 'driver_name', None))
        if is_runninghub:
            task = TasksModel.get_by_task_id(task_id)
            if task:
                RunningHubSlotsModel.update_project_id(task.id, project_id, source=RunningHubSlot.SOURCE_TASK)
                logger.info(f"Updated RunningHub slot project_id for task {task_id}")
            # 多密钥熔断反馈：提交成功
            await runninghub_key_pool.report_success_async(rh_key_index)
        
        logger.info(f"Task {task_id} submitted successfully with project_id: {project_id}")
        AIToolsLogModel.log(task_id, AIToolsLogEvent.SUBMITTED,
                           user_id=ai_tool.user_id, project_id=project_id,
                           status_to=AI_TOOL_STATUS_PROCESSING,
                           implementation=ai_tool.implementation,
                           message=f"已提交到上游，project_id={project_id}",
                           detail={'project_id': project_id, 'driver': driver.driver_name})
        return PROCESS_RESULT_IN_FLIGHT

    except Exception as e:
        # 捕获所有未预期的异常
        logger.error(f"Unexpected exception in _submit_new_task_with_driver for task {task_id}: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        AIToolsLogModel.log(task_id, AIToolsLogEvent.EXCEPTION,
                           user_id=getattr(ai_tool, 'user_id', None),
                           message=f"提交流程异常: {str(e)}")
        
        # 尝试通过 before_finish 切换备用实现方重试
        return _handle_task_failure(
            task_id=task_id, ai_tool_type=ai_tool_type,
            reason="服务异常，请联系技术支持", user_id=getattr(ai_tool, 'user_id', None)
        )


async def _check_task_status(ai_tool):
    """
    使用驱动架构检查任务状态 (status == AI_TOOL_STATUS_PROCESSING)

    ⚠️ 关键逻辑：
      - 先检查是否在同步执行器中运行（跳过，避免干扰）
      - 孤儿检测：PROCESSING + 无 project_id + 不在同步执行器 → 重置为 PENDING
      - Mock 短路：直接返回成功
      - 正常流程：调用驱动 check_status，根据结果更新状态

    Args:
        ai_tool: AITool 对象

    Returns:
        PROCESS_RESULT_SUCCESS: 任务成功终态（COMPLETED/DOWNLOADING）
        PROCESS_RESULT_FAILED: 上游失败/异常，已被 _handle_task_failure 处理为终态
        PROCESS_RESULT_IN_FLIGHT: 轮询宽限期或孤儿已重置，本轮无需退避
        False: 仍在处理中（sync 执行器中/RUNNING/未知状态），调度循环退避后再轮询
    """
    from task.visual_drivers import VideoDriverFactory
    from task.sync_task_executor import get_sync_task_executor
    
    project_id = ai_tool.project_id
    ai_tool_type = ai_tool.type
    task_id = ai_tool.id
    
    # 检查任务是否正在同步执行器中运行
    # 同步任务在执行器中会被设置为 PROCESSING 状态但没有 project_id，这是正常的
    executor = get_sync_task_executor()
    if executor.is_task_running(task_id):
        logger.debug(f"Task {task_id} is running in sync executor, skip status check")
        return False
    
    if not project_id:
        # ⚠️ 孤儿任务恢复：PROCESSING + 无 project_id + 不在同步执行器
        # 常见原因：同步执行器子进程崩溃/超时，结果未写回数据库
        # 处理：重置为 PENDING/QUEUED，try_count 清零，让调度器重新提交
        # 注意：不清零 try_count 可能导致快速触发 max_retry 失败
        #
        # 宽限保护：update_time 距今不足阈值时跳过重置。该状态组合也可能是
        # 「任务刚完成、终态正在落库」的时序窗口（check_results 先清理内存再写库），
        # 误判会导致同供应商重复提交/重复计费。宽限期内返回 True（本轮无需重试计数），
        # 宽限到期（真孤儿：update_time 长期停滞）后仍走原重置逻辑。
        grace_seconds = get_sync_orphan_grace_seconds()
        last_active = getattr(ai_tool, 'update_time', None)
        if grace_seconds > 0 and last_active:
            active_seconds = (datetime.now() - last_active).total_seconds()
            if active_seconds < grace_seconds:
                logger.debug(
                    f"AI tool {task_id} PROCESSING without project_id but active "
                    f"{active_seconds:.0f}s ago (<{grace_seconds}s grace), skip orphan reset"
                )
                return PROCESS_RESULT_IN_FLIGHT  # 本轮无需重试计数/退避
        logger.warning(f"AI tool {task_id} has no project_id while status=PROCESSING and not in sync executor, resetting to PENDING")
        if AIToolsModel.transition_status(
            task_id, [AI_TOOL_STATUS_PROCESSING], AI_TOOL_STATUS_PENDING
        ) == 0:
            logger.info(f"AI tool {task_id} orphan reset CAS missed, keep current state")
            return PROCESS_RESULT_IN_FLIGHT
        # 重新提交即新一轮提交失败计数，与 try_count 一同清零
        TasksModel.update_by_task_id(
            task_id, status=TASK_STATUS_QUEUED, try_count=0,
            submit_retry_count=0, next_trigger=datetime.now(),
        )
        return PROCESS_RESULT_IN_FLIGHT  # 已自行重置 try_count/next_trigger，外层不得再退避覆盖
    
    if _is_test_mode_enabled() and isinstance(project_id, str) and project_id.startswith("mock_task_"):
        logger.info(f"[TEST MODE] [DRIVER] Checking status for mock task {project_id}")

    # ===== E2E Mock 短路 =====
    from task.mock_interceptor import is_mock_enabled, is_mock_id, visual_async_status_result
    if is_mock_enabled() and is_mock_id(project_id):
        mock = visual_async_status_result(ai_tool_type)
        result_url = mock.get("result_url")
        if result_url:
            return await _handle_task_success(project_id, task_id, result_url)
        return _handle_task_failure(
            task_id, ai_tool_type, "mock 未配置 result_url", ai_tool.user_id, project_id=project_id)
    # =========================

    try:
        # 1. 优先使用任务提交时记录的 implementation 创建驱动，确保状态查询与提交使用同一实现方
        driver = None
        if ai_tool.implementation:
            from config.unified_config import get_implementation_name
            impl_name = get_implementation_name(ai_tool.implementation)
            if impl_name and impl_name != 'unknown':
                driver, create_error = VideoDriverFactory.create_driver_by_implementation_result(impl_name)
                if driver:
                    logger.info(f"Using recorded implementation {impl_name} (id: {ai_tool.implementation}) for status check, task {task_id}")

        # 如果没有记录的 implementation 或创建失败，回退到根据任务类型创建
        if not driver:
            driver, create_error = VideoDriverFactory.create_driver_by_type_result(
                ai_tool_type, user_id=ai_tool.user_id,
            )

        if not driver:
            # 使用同一次创建调用返回的原因，不在返回后再读类变量
            if create_error:
                error_message = create_error.get("message", f"不支持的任务类型: {ai_tool_type}")
                logger.error(f"Failed to create driver for type {ai_tool_type}: {error_message}")
            else:
                error_message = f"不支持的任务类型: {ai_tool_type}"
                logger.error(f"Unsupported driver type: {ai_tool_type}")
            # 尝试通过 before_finish 切换备用实现方重试
            return _handle_task_failure(
                task_id=task_id, ai_tool_type=ai_tool_type,
                reason=error_message, user_id=ai_tool.user_id, project_id=project_id
            )
        
        logger.info(f"Checking status for task {task_id} using driver: {driver.driver_name}")

        # 多密钥轮换：轮询前根据任务记录的密钥 index 切换 driver 密钥
        # （错误密钥无法获取结果）
        # ⚠️ 按实现方级供应商判定：非 RunningHub 实现方（如 AutoDL）不得注入池密钥
        from config.unified_config import is_runninghub_task
        if is_runninghub_task(ai_tool, getattr(driver, 'driver_name', None)):
            from task import runninghub_key_pool
            from model.runninghub_slots import RunningHubSlot
            task_row = TasksModel.get_by_task_id(task_id)
            if task_row:
                idx = await runninghub_key_pool.get_key_index_for_slot_async(
                    task_row.id, RunningHubSlot.SOURCE_TASK
                )
                if idx != runninghub_key_pool.RUNNINGHUB_GLOBAL_KEY_INDEX:
                    rh_api_key = await runninghub_key_pool.get_key_by_index_async(idx)
                    if rh_api_key and hasattr(driver, '_apply_api_key'):
                        driver._apply_api_key(rh_api_key)

        # 自托管 ComfyUI：轮询前恢复提交时的实例绑定，服务重启后也不能跨实例查 prompt_id。
        if hasattr(driver, '_apply_instance_binding'):
            extra_config = parse_extra_config_dict(getattr(ai_tool, 'extra_config', None))
            driver._apply_instance_binding(
                ai_tool.id, project_id, extra_config.get('comfyui_instance')
            )

        # 2. 调用驱动检查状态
        result = driver.check_status(project_id)

        # 记录每次状态轮询（含 running），便于排查轮询静默/调度积压
        AIToolsLogModel.log(task_id, AIToolsLogEvent.STATUS_CHECK,
                           user_id=ai_tool.user_id, project_id=project_id,
                           implementation=ai_tool.implementation,
                           message=f"状态轮询: {result.get('status')}",
                           detail={'state': result.get('status'),
                                   'progress': result.get('progress'),
                                   'message': result.get('message'),
                                   'error': result.get('error')})

        # 3. 处理状态检查结果
        status = result.get("status")
        
        if status == "SUCCESS":
            # 任务成功完成
            result_url = result.get("result_url")        
            if not result_url:
                logger.error(f"Task {task_id} succeeded but no result URL returned")
                return _handle_task_failure(
                    task_id, ai_tool_type, "任务成功但未返回结果URL", ai_tool.user_id,
                    project_id=project_id, allow_implementation_retry=False,
                )
            
            logger.info(f"Task {task_id} completed successfully, result_url: {result_url}")
            AIToolsLogModel.log(task_id, AIToolsLogEvent.UPSTREAM_SUCCEEDED,
                               user_id=ai_tool.user_id, project_id=project_id,
                               implementation=ai_tool.implementation,
                               message="上游返回成功",
                               detail={'result_url': result_url})
            return await _handle_task_success(project_id, task_id, result_url)

        elif status == "FAILED":
            # 任务失败
            # error 键为主契约；部分驱动（如晨羽 H3）FAILED 分支只回 message——
            # 兜底读取，避免真实失败原因（内容审核拒绝/GPU 异常等）丢失成"任务失败"
            error = result.get("error") or result.get("message") or "任务失败"
            error_type = result.get("error_type", "SYSTEM")
            error_detail = result.get("error_detail", "")
            error = _resolve_poll_failure_reason(error, error_type, error_detail)

            logger.error(f"Task {task_id} failed: {error} (type: {error_type})")
            if error_detail:
                logger.error(f"Task {task_id} failure detail: {error_detail}")
            AIToolsLogModel.log(task_id, AIToolsLogEvent.UPSTREAM_FAILED,
                               user_id=ai_tool.user_id, project_id=project_id,
                               implementation=ai_tool.implementation,
                               message=f"上游返回失败: {error}",
                               detail={'error': error, 'error_type': error_type,
                                       'error_detail': error_detail})
            return _handle_task_failure(
                task_id, ai_tool_type, error, ai_tool.user_id, project_id=project_id,
                allow_implementation_retry=not result.get("result_uncertain", False),
            )
            
        elif status == "RUNNING":
            # 任务仍在处理中
            message = result.get("message", "任务处理中...")
            logger.info(f"Task {task_id} still processing: {message}")
            if result.get("preserve_retry_count"):
                # 上游已成功、仅结果获取失败时，不能继续消耗生成阶段的
                # max_retry_count，否则长任务在一次 outputs 抖动后就会判死。
                # 自行安排下一次轮询并返回 IN_FLIGHT，任务过期检查仍负责终态兜底。
                task_row = TasksModel.get_by_task_id(task_id)
                try_count = max(1, int(getattr(task_row, 'try_count', 0) or 0))
                delay_seconds = calculate_next_retry_delay(try_count)
                TasksModel.update_by_task_id(
                    task_id,
                    next_trigger=datetime.now() + timedelta(seconds=delay_seconds),
                )
                return PROCESS_RESULT_IN_FLIGHT
            return False  # 返回 False 表示仍在处理中
            
        else:
            # 未知状态
            logger.warning(f"Task {task_id} returned unknown status: {status}")
            return False  # 继续等待
        
    except Exception as e:
        # 捕获所有未预期的异常
        logger.error(f"Unexpected exception in _check_task_status_with_driver for task {task_id}: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        AIToolsLogModel.log(task_id, AIToolsLogEvent.EXCEPTION,
                           user_id=getattr(ai_tool, 'user_id', None), project_id=project_id,
                           message=f"状态检查异常: {str(e)}")

        # 已有 project_id 时上游已接受任务，异常属于结果不确定，禁止跨实现方重试。
        return _handle_task_failure(
            task_id=task_id, ai_tool_type=ai_tool_type,
            reason=f"状态检查异常: {str(e)}", user_id=getattr(ai_tool, 'user_id', None),
            project_id=project_id, allow_implementation_retry=not bool(project_id)
        )


def _param_prepare_cancel_gate(ai_tool_id: int):
    """预处理阶段看到取消请求时：在途步骤则等待，否则落 CANCELLED 并退款。

    Returns:
        "wait": 仍有步骤 PROCESSING，本轮不改终态
        "done": 已是或已落成 CANCELLED
        None: 未请求取消
    """
    current = AIToolsModel.get_by_id(ai_tool_id)
    if current is None:
        return None
    if current.status == AI_TOOL_STATUS_CANCELLED:
        return "done"
    if not cancel_requested_flag(current):
        return None
    if PipelineStepModel.has_processing_for_ai_tool(ai_tool_id):
        logger.info(f"Task {ai_tool_id} cancel requested, wait for in-flight pipeline step")
        return "wait"
    commit_deferred_cancel(ai_tool_id)
    return "done"


def _check_pipeline_stage(ai_tool, stage):
    """
    检查流水线阶段状态，推进 ai_tool

    ⚠️ 两个阶段行为不同（极易混淆，修改前务必理解）：
      PARAM_PREPARE（预处理）:
        - 任何步骤失败 → 整个任务 FAILED + 退费（不允许重试）
        - 全部完成 → 应用结果，回到 PENDING 提交正式任务
      BEFORE_FINISH（失败重试）:
        - 步骤失败但仍有待处理步骤 → 继续等待（还有重试机会）
        - 所有步骤失败/无剩余 → 最终 FAILED + 退费
        - 全部完成 → implementation_retry_driver 已将 ai_tool 设回 PENDING

    Args:
        ai_tool: AITool 对象
        stage: PipelineStage 阶段名称

    Returns:
        PROCESS_RESULT_FAILED: 阶段失败且任务已标 FAILED+退费（终态，外层不再退避重试）
        PROCESS_RESULT_IN_FLIGHT: 阶段已推进/完成，任务回到主流程或等待中
        False: 仍有步骤待处理，调度循环退避后继续轮询
    """
    from task.pipeline_processor import PipelineProcessor

    if stage == PipelineStage.PARAM_PREPARE:
        gate = _param_prepare_cancel_gate(ai_tool.id)
        if gate == "wait":
            return False
        if gate == "done":
            return True

    all_steps = PipelineProcessor.get_all_steps(ai_tool.id, stage)
    if stage == PipelineStage.BEFORE_FINISH:
        all_steps = [
            step for step in all_steps
            if step.step_type != PipelineStepType.STORYBOARD_FIRST_FRAME_GRID_SPLIT
        ]
    if not all_steps:
        # 无步骤，直接回到主流程（CAS 4→0：任务被取消时不推进）
        if stage == PipelineStage.PARAM_PREPARE:
            if AIToolsModel.transition_status(
                ai_tool.id, [AI_TOOL_STATUS_WAITING_PARAM_PREPARE], AI_TOOL_STATUS_PENDING,
                block_if_cancel_requested=True,
            ) > 0:
                TasksModel.update_by_task_id(ai_tool.id, status=TASK_STATUS_QUEUED)
        return PROCESS_RESULT_IN_FLIGHT

    has_pending_or_processing = any(
        s.status in (PipelineStepStatus.PENDING, PipelineStepStatus.PROCESSING)
        for s in all_steps
    )
    has_failed = any(
        s.status in (PipelineStepStatus.FAILED, PipelineStepStatus.TIMEOUT)
        for s in all_steps
    )

    if has_failed:
        if stage == PipelineStage.PARAM_PREPARE:
            # 预处理失败 → 整个任务失败
            failed_step = next(
                (s for s in all_steps if s.status in (PipelineStepStatus.FAILED, PipelineStepStatus.TIMEOUT)),
                None
            )
            error_msg = failed_step.error_message if failed_step else "数据预处理失败"
            failed_affected = AIToolsModel.transition_status(
                ai_tool.id, list(AI_TOOL_ACTIVE_STATUSES), AI_TOOL_STATUS_FAILED,
                message=f"数据预处理失败: {error_msg}",
                completed_time=datetime.now(),
                block_if_cancel_requested=True,
            )
            if failed_affected == 0:
                gate = _param_prepare_cancel_gate(ai_tool.id)
                if gate == "wait":
                    return False
                if gate == "done":
                    return True
                fresh = AIToolsModel.get_by_id(ai_tool.id)
                if not fresh or fresh.status != AI_TOOL_STATUS_FAILED:
                    return True
                # 本次没有赢得 FAILED。赢家负责退款；赢家在退款前崩溃时由补偿任务补。
                logger.info(f"Task {ai_tool.id} param_prepare failure CAS missed, skip refund")
                return True
            TasksModel.update_by_task_id(ai_tool.id, status=TASK_STATUS_FAILED)
            _refund_computing_power(ai_tool, f"数据预处理失败: {error_msg}")
            logger.info(f"Task {ai_tool.id} failed: param_prepare step failed")
        elif stage == PipelineStage.BEFORE_FINISH:
            # 检查是否还有待处理的重试步骤
            remaining = [
                step for step in PipelineProcessor.get_pending_steps(ai_tool.id, stage)
                if step.step_type != PipelineStepType.STORYBOARD_FIRST_FRAME_GRID_SPLIT
            ]
            if remaining:
                # 还有重试机会，继续等待
                return False
            # 所有重试耗尽 → 最终失败（CAS，不覆盖 CANCELLED）
            retry_failed = AIToolsModel.transition_status(
                ai_tool.id,
                list(AI_TOOL_ACTIVE_STATUSES),
                AI_TOOL_STATUS_FAILED,
                message=ai_tool.message or "所有重试失败",
                completed_time=datetime.now(),
            )
            if retry_failed == 0:
                fresh = AIToolsModel.get_by_id(ai_tool.id)
                if not fresh or fresh.status != AI_TOOL_STATUS_FAILED:
                    return True
                logger.info(f"Task {ai_tool.id} retry-exhausted failure CAS missed, skip refund")
                return True
            TasksModel.update_by_task_id(ai_tool.id, status=TASK_STATUS_FAILED)
            _refund_computing_power(ai_tool, "所有重试失败")

            # 标记当前实现方尝试为失败
            try:
                from model.implementation_attempts import ImplementationAttemptModel, ATTEMPT_STATUS_FAILED
                ImplementationAttemptModel.mark_active_attempt_completed(
                    ai_tool.id, ATTEMPT_STATUS_FAILED, error_message="所有重试失败"
                )
            except Exception as e:
                logger.warning(f"Failed to mark attempt as failed for task {ai_tool.id}: {e}")

            logger.info(f"Task {ai_tool.id} failed: all retry attempts exhausted")
        return PROCESS_RESULT_FAILED

    if has_pending_or_processing:
        # 还有步骤在处理中或待处理，继续等待
        return False

    # 所有步骤已完成
    if stage == PipelineStage.PARAM_PREPARE:
        # 用户已取消：保持 CANCELLED 终态，不应用结果、不推进回 PENDING
        # （否则任务会被重新提交上游，违反取消互斥）
        current = AIToolsModel.get_by_id(ai_tool.id)
        if current and current.status == AI_TOOL_STATUS_CANCELLED:
            logger.info(f"Task {ai_tool.id} cancelled during param_prepare, skip advancing to PENDING")
            return True
        # 预处理完成：应用结果并回到 PENDING（CAS 4→0：与取消接口互斥）
        PipelineProcessor.apply_results(ai_tool, stage)
        if AIToolsModel.transition_status(
            ai_tool.id, [AI_TOOL_STATUS_WAITING_PARAM_PREPARE], AI_TOOL_STATUS_PENDING,
            block_if_cancel_requested=True,
        ) == 0:
            gate = _param_prepare_cancel_gate(ai_tool.id)
            if gate == "wait":
                return False
            logger.info(f"Task {ai_tool.id} cancel guard rejected param_prepare completion, skip advancing")
            return True
        TasksModel.update_by_task_id(ai_tool.id, status=TASK_STATUS_QUEUED)
        logger.info(f"Task {ai_tool.id} param_prepare completed, returning to PENDING")
    elif stage == PipelineStage.BEFORE_FINISH:
        # before_finish 的 implementation_retry 驱动已将 ai_tool 设回 PENDING
        # 此处无需额外操作
        logger.info(f"Task {ai_tool.id} before_finish completed, re-submitting with new implementation")
    return PROCESS_RESULT_IN_FLIGHT


async def _handle_task_success(project_id, task_id, media_url):
    """
    Handle successful task completion
    
    Args:
        project_id: Project ID
        task_id: Task ID
        media_url: Result media URL
    
    Returns:
        bool: True if handled successfully
    """
    try:
        # 下载并缓存媒体文件
        from utils.media_cache import download_and_cache
        
        # 判断媒体类型（根据任务类型或URL扩展名）
        media_type = "video"  # 默认为视频
        if media_url:
            ext = media_url.split('?')[0].split('.')[-1].lower()
            if ext in ['jpg', 'jpeg', 'png', 'gif', 'webp']:
                media_type = "image"
        
        # 下载并缓存，如果失败则使用原URL
        # mock 本地路径短路（download_and_cache 不识别 /upload/ 本地路径，见方案 §5.1 改动 C）
        is_local_path = media_url and media_url.startswith("/upload/")
        download_ms = None
        if is_local_path:
            final_url = media_url
            logger.info(f"[MOCK] local path, skip download_and_cache: {media_url}")
        else:
            # 派发到下载队列，解耦主循环：置 DOWNLOADING + tasks 退出主队列 + 入队。
            # M1：仅 DB 异常才 fallback 同步下载；正在处理/正常入队都直接 return True
            # （终态 COMPLETED + mark attempt + TASK_COMPLETED 日志由 worker 完成）
            from model.download_queue import DownloadQueueModel
            if AIToolsModel.transition_status(
                task_id, [AI_TOOL_STATUS_PROCESSING], AI_TOOL_STATUS_DOWNLOADING
            ) == 0:
                logger.info(f"Task {task_id} DOWNLOADING CAS missed, skip download dispatch")
                return True
            AIToolsLogModel.log(task_id, AIToolsLogEvent.DOWNLOAD_STARTED,
                               project_id=project_id,
                               message="上游成功，已派发到下载队列",
                               detail={'source_url': media_url, 'media_type': media_type})
            try:
                enqueue_result = DownloadQueueModel.enqueue(
                    ai_tool_id=task_id,
                    task_id=task_id,
                    remote_url=media_url,
                    media_type=media_type,
                    project_id=project_id,
                )
                TasksModel.update_by_task_id(task_id, status=TASK_STATUS_COMPLETED)
                logger.info(f"Task {task_id} dispatched to download_queue (result={enqueue_result})，"
                            f"ai_tools -> DOWNLOADING，主循环立即返回")
                return True
            except Exception as dispatch_err:
                # DB 异常：fallback 同步下载，任务不丢（state 已是 DOWNLOADING，下方共用更新会改回 COMPLETED）
                logger.warning(f"dispatch to download_queue failed for task {task_id}, "
                               f"fallback to sync download: {dispatch_err}")
                download_start = datetime.now()
                cached_url = await download_and_cache(media_url, task_id, media_type)
                final_url = cached_url if cached_url else media_url
                download_ms = int((datetime.now() - download_start).total_seconds() * 1000)

        postprocess = await maybe_trim_generated_face_grid_prefix(
            ai_tool_id=task_id,
            result_url=final_url,
            media_type=media_type,
        )
        final_url = postprocess.result_url
        logger.info(f"Media cached: {media_url} -> {final_url}")
        AIToolsLogModel.log(task_id, AIToolsLogEvent.DOWNLOAD_COMPLETED,
                           project_id=project_id,
                           message="下载/缓存完成",
                           duration_ms=download_ms,
                           detail={'source_url': media_url, 'final_url': final_url})

        # L1 显式标识（明水印）：入队失败走本同步下载兜底的漏斗补挂——与 download_queue
        # worker 同层：裁剪之后、transition_with_cdn_sync 之前。超时先取消烧录线程并
        # 等到退出，再上传 CDN。失败不阻断交付。
        if final_url and final_url.startswith('/upload/'):
            try:
                await await_explicit_burn(final_url, task_id, media_type)
            except Exception as be:  # noqa: BLE001
                logger.warning(
                    f"AIGC 显式标识烧录异常(不阻断交付): ai_tool={task_id} {final_url}: {be}")

        completed = AIToolsModel.transition_with_cdn_sync(
            task_id,
            [AI_TOOL_STATUS_PROCESSING, AI_TOOL_STATUS_DOWNLOADING],
            AI_TOOL_STATUS_COMPLETED,
            result_url=final_url,
            completed_time=datetime.now(),
        )
        if not completed:
            logger.info(f"Task {task_id} success CAS missed, keep current state")
            fresh = AIToolsModel.get_by_id(task_id)
            if fresh and fresh.status in (AI_TOOL_STATUS_CANCELLED, AI_TOOL_STATUS_COMPLETED):
                return True
            return False
        TasksModel.update_by_task_id(task_id, status=TASK_STATUS_COMPLETED)

        # 标记当前实现方尝试为成功
        try:
            from model.implementation_attempts import ImplementationAttemptModel, ATTEMPT_STATUS_SUCCESS
            ImplementationAttemptModel.mark_active_attempt_completed(task_id, ATTEMPT_STATUS_SUCCESS)
        except Exception as e:
            logger.warning(f"Failed to mark attempt as success for task {task_id}: {e}")

        # 供应商切换差价结算（多扣退差/少扣补收，幂等；to_thread 避免阻塞事件循环）
        try:
            from utils.computing_power import settle_success_diff_for_task
            await asyncio.to_thread(settle_success_diff_for_task, task_id)
        except Exception as e:
            logger.warning(f"Settle diff failed for task {task_id}: {e}")

        logger.info(f"Task {project_id} completed successfully")
        AIToolsLogModel.log(task_id, AIToolsLogEvent.TASK_COMPLETED,
                           project_id=project_id, status_to=AI_TOOL_STATUS_COMPLETED,
                           message="任务完成",
                           detail={'result_url': final_url})
        return True
    except Exception as db_error:
        logger.error(f"Failed to update records for success task {project_id}: {db_error}")
        return False
    finally:
        # 无论如何都释放 RunningHub 槽位
        RunningHubSlotsModel.release_slot_by_project_id(project_id)
        logger.info(f"Released RunningHub slot for project_id: {project_id}")


def _requeue_upstream_congested(task_id, delay_seconds: int, next_trigger=None) -> None:
    """上游拥堵回队：任务回 QUEUED + 推后 next_trigger。

    ⚠️ 本函数**不得**修改 try_count：平台限流 / 自托管实例池满不是用户的失败，
    按失败次数判死会让任务在平台恢复前就被判死退款。也不退算力、不切换实现方。

    独立成模块级函数是为了让这条"不消耗 try_count"的契约可被单测锁住
    （2026-12-01 事故：实例在平台侧被释放后任务在此路径无限回队 691 次）。
    """
    if next_trigger is None:
        next_trigger = datetime.now() + timedelta(seconds=delay_seconds)
    # 回滚抢占的 PROCESSING(1) → PENDING(0)（CAS：不覆盖期间发生的取消/终态）
    AIToolsModel.transition_status(
        task_id, [AI_TOOL_STATUS_PROCESSING], AI_TOOL_STATUS_PENDING
    )
    TasksModel.update_by_task_id(
        task_id, status=TASK_STATUS_QUEUED, next_trigger=next_trigger
    )
    logger.info(
        f"Task {task_id} upstream congested, re-queued, will retry in {delay_seconds}s"
    )


def _handle_task_failure(
    task_id, ai_tool_type, reason, user_id, project_id=None, allow_implementation_retry=True
):
    """
    统一失败处理入口 - 所有任务失败最终汇聚于此

    ⚠️ 处理流程（修改时必须保持此顺序）：
      1. 企业版重试：_enterprise_failure_handler 尝试 before_finish 切换备用实现方
         → 成功则进入 WAITING_BEFORE_FINISH，由 pipeline 驱动重试
         → 失败/异常则继续走社区版流程
      2. 社区版兜底：标记 FAILED + 退还算力 + 释放 RunningHub 槽位

    ⚠️ 退费三级回退（resolve_refund_amount）：
      优先：ai_tools.transaction_id 关联扣费流水原额退还（免疫供应商切换/价格热更新）
      回退1：get_computing_power_for_task() 重算（考虑实现方修饰符、分辨率等上下文）
      回退2：TASK_COMPUTING_POWER[ai_tool_type]（旧静态配置，不含修饰符）
    退费流水号为 refund-{原扣费流水号}，幂等防重复退费。

    Args:
        task_id: Task ID (ai_tools.id)
        ai_tool_type: AI tool type
        reason: Failure reason
        user_id: User ID for refund tracking
        project_id: Project ID (可选，提交阶段失败时为 None)

    Returns:
        PROCESS_RESULT_FAILED: 失败已处理为终态（企业版接管重试，或社区版标 FAILED+退费）
        False: 处理本身失败（DB 更新/退费异常），交由调度循环退避重试
    """
    # 尝试企业版重试处理器（before_finish 切换备用实现方）
    reason = _normalize_failure_reason(reason)

    # 用户已取消的排队任务：保留 CANCELLED 终态，不再覆盖为 FAILED、
    # 不触发企业版重试（重试会把任务推回 PENDING 导致取消后被重新提交）
    try:
        cancelled_check = AIToolsModel.get_by_id(task_id)
        _release_comfyui_instance_for_task(cancelled_check)
        if cancelled_check and cancelled_check.status == AI_TOOL_STATUS_CANCELLED:
            logger.info(f"Task {task_id} already cancelled by user, skip failure handling")
            return True
        if cancel_requested_flag(cancelled_check):
            if PipelineStepModel.has_processing_for_ai_tool(task_id):
                logger.info(f"Task {task_id} cancel requested, wait for in-flight step")
                return False
            if commit_deferred_cancel(task_id):
                return True
            fresh = AIToolsModel.get_by_id(task_id)
            if fresh and fresh.status == AI_TOOL_STATUS_CANCELLED:
                return True
    except Exception as e:
        logger.warning(f"Cancel check failed for task {task_id}: {e}")

    # submission_uncertain 时上游可能已生成，禁止切换实现方造成跨平台重复计费。
    if allow_implementation_retry and _enterprise_failure_handler:
        try:
            result = _enterprise_failure_handler(task_id, ai_tool_type, reason, user_id, project_id=project_id)
            if result:
                return PROCESS_RESULT_FAILED  # 企业版已处理（进入重试流程）
        except Exception as e:
            logger.warning(f"Enterprise failure handler error for task {task_id}: {e}")
            # 不阻断原有失败处理流程

    # 社区版 / 企业版兜底：直接标记失败
    try:
        from model.implementation_attempts import ImplementationAttemptModel, ATTEMPT_STATUS_FAILED
        ImplementationAttemptModel.mark_active_attempt_completed(
            task_id, ATTEMPT_STATUS_FAILED, error_message=reason
        )
    except Exception as e:
        logger.warning(f"Failed to mark attempt as failed for task {task_id}: {e}")

    try:
        failed_affected = AIToolsModel.transition_status(
            task_id,
            list(AI_TOOL_ACTIVE_STATUSES),
            AI_TOOL_STATUS_FAILED,
            message=reason,
            completed_time=datetime.now(),
        )
        won_failure = failed_affected > 0
        if failed_affected == 0:
            fresh = AIToolsModel.get_by_id(task_id)
            if fresh and fresh.status == AI_TOOL_STATUS_CANCELLED:
                logger.info(f"Task {task_id} became CANCELLED, skip failure write")
                return True
            if not fresh or fresh.status != AI_TOOL_STATUS_FAILED:
                logger.info(f"Task {task_id} failure CAS missed, keep current state")
                return True
            logger.info(f"Task {task_id} already FAILED by another worker, skip refund")
        if won_failure:
            TasksModel.update_by_task_id(task_id, status=TASK_STATUS_FAILED)
        
        # 释放 RunningHub 槽位（无条件：release 为幂等 no-op，未占用槽位的任务无副作用；
        # 不按实现方判定是为了覆盖「入队预占时实现方未记录、后切到非 RunningHub 实现方」
        # 的场景，避免槽位泄漏——与成功路径 _handle_task_success 的无条件释放口径一致）
        if project_id:
            RunningHubSlotsModel.release_slot_by_project_id(project_id)
        else:
            # 如果没有 project_id（提交失败），通过 task_id 释放
            task = TasksModel.get_by_task_id(task_id)
            if task:
                RunningHubSlotsModel.release_slot(task.id, source=RunningHubSlot.SOURCE_TASK)
        
    except Exception as db_error:
        logger.error(f"Failed to update records for failed task {project_id}: {db_error}")
        return False

    if not won_failure:
        return PROCESS_RESULT_FAILED

    # FAILED 终态确认：通知 agent 会话（营销链路大模型感知失败原因并按 SOP 引导，
    # 如音频版权 → 询问去音轨重试）。企业版重试接管的任务在上面提前 return 不会
    # 到这里——只有真正终态失败才通知，天然不会在重试期间打扰用户。
    # daemon 线程执行：通知内部有 HTTP 自调用，不能阻塞调度循环。
    if _agent_failure_notifier:
        try:
            threading.Thread(
                target=_notify_agent_failure_async,
                args=(task_id, reason, project_id),
                name=f"agent-failure-notify-{task_id}",
                daemon=True,
            ).start()
        except Exception as e:
            logger.warning(f"Failed to spawn agent failure notifier for task {task_id}: {e}")

    # Refund computing power (内部路径直调算力服务，不依赖用户 auth_token)
    try:
        # 获取 AI 工具详情
        ai_tool = AIToolsModel.get_by_id(task_id)
        if not ai_tool:
            logger.error(f"AI tool {task_id} not found for refund")
            return False

        # 退费金额优先按扣费流水原额退还，回退重算/静态配置（见 resolve_refund_amount）
        from utils.computing_power import (
            resolve_refund_amount,
            build_refund_transaction_id,
            is_already_refunded,
            power_change_settled,
            apply_power_increase_internal,
        )

        if is_already_refunded(ai_tool):
            logger.info(f"Task {task_id} already refunded (idempotent transaction), skipping")
            return PROCESS_RESULT_FAILED

        computing_power = resolve_refund_amount(ai_tool, task_type=ai_tool_type)

        if computing_power:
            transaction_id = build_refund_transaction_id(ai_tool) or str(uuid.uuid4())
            logger.info(f"Refunding computing power for user {user_id}")

            # 发起入账（补回）。原实现取 token 失败时会 return False 提前退出本函数，
            # 跳过下方失败终态日志并以 False 误报为 transient 失败——直调后不再有该分支
            success, message, _ = apply_power_increase_internal(
                user_id=user_id,
                computing_power=computing_power,
                transaction_id=transaction_id,
            )
            if power_change_settled(success, message):
                logger.info(f"Task {project_id} failed, computing power refund ({computing_power}) processed successfully")
            else:
                logger.error(f"Task {project_id} failed, computing power refund ({computing_power}) failed: {message}")
    except Exception as refund_error:
        logger.error(f"Failed to process refund for task {project_id}: {refund_error}")
    
    logger.info(f"Task {project_id} failed: {reason}")
    return PROCESS_RESULT_FAILED


async def process_generate_video(task):
    """
    单个视频/图片生成任务的状态分发入口

    ⚠️ 状态分发表（此处是任务生命周期的核心路由）：
      PENDING(0)              → _submit_new_task()    提交到驱动
      PROCESSING(1)           → _check_task_status()  轮询外部API状态
      WAITING_PARAM_PREPARE(3)→ _check_pipeline_stage(PARAM_PREPARE)  预处理流水线
      WAITING_BEFORE_FINISH(5)→ _check_pipeline_stage(BEFORE_FINISH) 失败重试流水线
      其他状态 → 警告日志（不应出现，说明状态机有bug）

    注意：此函数由 process_task_with_retry 通过 asyncio.run() 调用
    """
    try:
        logger.info(f"Processing video generation task: {task.task_id}")
        ai_tool = AIToolsModel.get_by_id(task.task_id)
        logger.info(f"AI tool {task.task_id} is {ai_tool}")

        if not ai_tool:
            logger.error(f"Failed to get AI tool record by ID {task.task_id}")
            return False

        status = ai_tool.status

        if status == AI_TOOL_STATUS_PENDING:
            return await _submit_new_task(ai_tool)
        elif status == AI_TOOL_STATUS_PROCESSING:
            return await _check_task_status(ai_tool)
        elif status == AI_TOOL_STATUS_WAITING_PARAM_PREPARE:
            return _check_pipeline_stage(ai_tool, PipelineStage.PARAM_PREPARE)
        elif status == AI_TOOL_STATUS_WAITING_BEFORE_FINISH:
            return _check_pipeline_stage(ai_tool, PipelineStage.BEFORE_FINISH)
        elif status == AI_TOOL_STATUS_CANCELLED:
            # 用户已取消：同步 tasks 表终态（防御双表不同步导致调度器空转拾取）
            TasksModel.update_by_task_id(task.task_id, status=TASK_STATUS_CANCELLED)
            logger.info(f"Task {task.task_id} cancelled by user, sync tasks status")
            return True
        else:
            logger.warning(f"Unexpected status {status} for task {task.task_id}")
            return False

    except Exception as e:
        logger.error(f"Failed to process video generation task: {str(e)}")
        return False


def _check_task_expiration(task):
    """
    检查任务是否已过期
    
    Args:
        task: Task对象
    
    Returns:
        bool: True表示任务已过期
    """
    if not _is_expire_check_enabled():
        return False
    
    if not task.created_at:
        return False
    
    task_age = datetime.now() - task.created_at
    if task_age.days >= _get_task_expire_days():
        logger.warning(f"Task {task.task_id} expired (created {task_age.days} days ago)")
        return True
    
    return False


def _check_max_retry_exceeded(task):
    """
    检查任务是否超过最大重试次数
    
    Args:
        task: Task对象
    
    Returns:
        bool: True表示超过最大重试次数
    """
    if task.try_count and task.try_count >= _get_max_retry_count():
        logger.warning(f"Task {task.task_id} exceeded max retry count ({task.try_count}/{_get_max_retry_count()})")
        return True
    
    return False


def _count_submit_not_delivered(task_id: int) -> Optional[int]:
    """提交阶段「请求未送达上游」失败计数 +1，返回自增后的次数；无法计数返回 None。

    只在驱动明确声明 request_sent=False（建连阶段就失败，上游不可能受理）时调用。
    与 try_count 分开计：try_count 是 RUNNING 轮询与失败重试共用的调度轮次预算，
    切换实现方后也不清零，不能当作「本实现方连续提交失败次数」。

    计数带活跃状态前置条件：调度行已被别处推进（切换实现方 / 终态 / 取消）时不动它。
    任何原因导致计数不可用（调度行缺失、前置条件未命中、读写异常）都返回 None，
    由调用方保守地照常退避重试——快速判失败是优化，失效时不得比没有它更糟
    （否则计数列缺失这类部署问题会让任务第一次建连失败就被判死）。
    """
    # 按 (task_type, task_id) 定位：tasks 表混存多种业务行，只按 task_id 会撞号
    # （见 TasksModel.get_by_type_and_task_id）。
    try:
        task_row = TasksModel.get_by_type_and_task_id(TASK_TYPE_GENERATE_VIDEO, task_id)
        if not task_row:
            logger.warning(f"Task {task_id} submit failure cannot be counted: scheduler row not found")
            return None
        submit_failures = int(getattr(task_row, 'submit_retry_count', 0) or 0) + 1
        affected = TasksModel.update(
            task_row.id,
            submit_retry_count=submit_failures,
            expected_statuses=TASK_STATUS_ACTIVE_STATUSES,
        )
    except Exception as exc:  # noqa: BLE001 - 计数失败不得升级为任务失败
        logger.warning(
            f"Task {task_id} submit failure count unavailable, keep legacy backoff: {exc}"
        )
        return None
    if not affected:
        logger.info(
            f"Task {task_id} submit failure count not written: "
            f"scheduler row no longer active"
        )
        return None
    return submit_failures


# ai_tools 终态 → tasks 对应终态。业务终态以 ai_tools 为准：调度循环认领后先读
# ai_tools，已终态只把 tasks 行补齐，不再分发/退避/退款（副作用由写终态的那一轮负责）。
_AI_TOOL_TERMINAL_TASK_STATUS = {
    AI_TOOL_STATUS_COMPLETED: TASK_STATUS_COMPLETED,
    AI_TOOL_STATUS_FAILED: TASK_STATUS_FAILED,
    AI_TOOL_STATUS_CANCELLED: TASK_STATUS_CANCELLED,
}


def _refresh_claimed_task(task_type, record_id, query_kwargs):
    """进程内认领之后按主键重查单行，返回数据库当前记录；None 表示跳过本条。

    ⚠️ 认领后必须重查，不能沿用循环开头的候选快照：同一 job 的轮次会重叠
    （generate_video_xgy 的 max_instances>1），本轮等待上游/实例期间，较晚的
    轮次可能已把快照里「排队」的任务提交并做完，旧快照会把终态写回处理中。

    重查沿用候选查询的同一组条件（任务类型、活跃状态、next_trigger<=NOW()、
    实现方分流），所以期间被取消 / 推迟到未来 / 切到另一条队列的记录都返回 None。

    刷新异常同样返回 None：调用方只跳过，绝不能拿候选快照进入退避回写。
    """
    try:
        rows = TasksModel.list_by_type_and_status(
            task_type,
            status_list=[TASK_STATUS_QUEUED, TASK_STATUS_PROCESSING],
            record_id=record_id,
            **query_kwargs,
        )
    except Exception as e:
        logger.warning(
            f"Refresh claimed task failed, skip: type={task_type}, table_id={record_id}: {e}"
        )
        return None
    if not rows:
        logger.info(
            f"Claimed task no longer eligible, skip: type={task_type}, table_id={record_id}"
        )
        return None
    return rows[0]


def _backfill_terminal_task_status(task, ai_tool) -> bool:
    """ai_tools 已是终态时，把 tasks 行按主键补齐到对应终态（只写状态）。

    前置条件用活跃状态集合而非快照状态（见 TASK_STATUS_ACTIVE_STATUSES 注释）。
    不改 try_count / next_trigger / 结果，不派发、不退费、不释放资源。

    Returns:
        ai_tools 是否终态（与补齐是否命中无关）
    """
    target = _AI_TOOL_TERMINAL_TASK_STATUS.get(getattr(ai_tool, "status", None))
    if target is None:
        return False
    affected = TasksModel.update(
        task.id, status=target, expected_statuses=TASK_STATUS_ACTIVE_STATUSES,
    )
    logger.info(
        f"Task {task.task_id} already terminal in ai_tools "
        f"(status={ai_tool.status}), tasks backfilled to {target}: affected={affected}"
    )
    return True


def _write_retry_backoff(task, new_try_count, next_trigger) -> bool:
    """退避落库：try_count 与 next_trigger 只在 tasks 行仍是「到期的排队/处理中」时写入。

    排队状态也要允许：同步任务入池失败后处理函数会把行改回 QUEUED 并返回 False。
    Returns: 是否写入命中（0 行 = 期间已被别处推进，调用方不得再记重试事件）
    """
    affected = TasksModel.update(
        task.id,
        try_count=new_try_count,
        next_trigger=next_trigger,
        expected_statuses=(TASK_STATUS_QUEUED, TASK_STATUS_PROCESSING),
        due_only=True,
    )
    logger.info(
        f"Task {task.task_id} backoff write: affected={affected}, "
        f"retry count: {new_try_count}, next trigger: {next_trigger}"
    )
    return bool(affected)


def _apply_transient_backoff(task, ai_tool) -> bool:
    """处理函数返回 False/None（transient 失败或仍在轮询）后的退避。

    处理期间 ai_tools 已落终态时只补齐调度表（事故：对已完成任务虚增 try_count）。

    Returns:
        是否记录了重试事件
    """
    latest_ai_tool = AIToolsModel.get_by_id(task.task_id)
    if latest_ai_tool is not None and _backfill_terminal_task_status(task, latest_ai_tool):
        return False

    new_try_count = (task.try_count or 0) + 1
    delay_seconds = calculate_next_retry_delay(new_try_count)
    next_trigger = datetime.now() + timedelta(seconds=delay_seconds)
    if not _write_retry_backoff(task, new_try_count, next_trigger):
        logger.info(
            f"Task {task.task_id} backoff skipped: scheduler row no longer active or due"
        )
        return False

    # 轮询中（RUNNING）的处理函数同样返回 False（见 _check_task_status_with_driver），
    # 与真实失败区分文案，避免任务时间线误报"处理失败"
    still_polling = bool(
        latest_ai_tool
        and latest_ai_tool.status == AI_TOOL_STATUS_PROCESSING
        and latest_ai_tool.project_id
    )
    retry_message = (
        f"任务处理中，安排下次轮询（第 {new_try_count} 次）"
        if still_polling
        else f"处理失败，安排重试（第 {new_try_count} 次）"
    )
    logger.info(f"Task failed: {task.task_id}, retry count: {new_try_count}, next trigger: {next_trigger}")
    AIToolsLogModel.log(task.task_id, AIToolsLogEvent.RETRY_SCHEDULED,
                       user_id=ai_tool.user_id if ai_tool else None,
                       project_id=ai_tool.project_id if ai_tool else None,
                       try_count=new_try_count,
                       message=retry_message,
                       detail={'try_count': new_try_count,
                               'delay_seconds': delay_seconds,
                               'next_trigger': next_trigger.isoformat() if next_trigger else None})
    return True


def _apply_exception_backoff(task, error) -> bool:
    """处理函数抛异常后的退避（口径同 _apply_transient_backoff，事件为 EXCEPTION）。"""
    try:
        latest_ai_tool = AIToolsModel.get_by_id(task.task_id)
    except Exception as e:
        logger.warning(f"Task {task.task_id} latest status read failed in exception backoff: {e}")
        latest_ai_tool = None
    if latest_ai_tool is not None and _backfill_terminal_task_status(task, latest_ai_tool):
        return False

    new_try_count = (task.try_count or 0) + 1
    delay_seconds = calculate_next_retry_delay(new_try_count)
    next_trigger = datetime.now() + timedelta(seconds=delay_seconds)
    if not _write_retry_backoff(task, new_try_count, next_trigger):
        logger.info(
            f"Task {task.task_id} exception backoff skipped: "
            f"scheduler row no longer active or due"
        )
        return False

    logger.info(
        f"Task exception backoff: {task.task_id}, retry count: {new_try_count}, next trigger: {next_trigger}"
    )
    AIToolsLogModel.log(task.task_id, AIToolsLogEvent.EXCEPTION,
                       user_id=latest_ai_tool.user_id if latest_ai_tool else None,
                       project_id=latest_ai_tool.project_id if latest_ai_tool else None,
                       try_count=new_try_count,
                       message=f"处理异常退避: {str(error)}",
                       detail={'try_count': new_try_count,
                               'delay_seconds': delay_seconds,
                               'next_trigger': next_trigger.isoformat() if next_trigger else None})
    return True


def _settle_unclaimed_task(task, *, uses_runninghub_slot: bool) -> None:
    """QUEUED→PROCESSING 条件写入未命中后的收尾（行已被别处推进，本轮不分发）。

    - ai_tools 已终态：补齐调度表，并幂等释放该任务的 RunningHub 槽位。
    - 仍在执行（另一轮接管 / 已被退避到未来）：保留其已有的槽位预留。
      try_acquire_slot 返回 True 也可能表示槽位早已存在，不能据此判断由本轮新建。
    """
    logger.info(
        f"Task {task.task_id} claim missed (table_id={task.id} no longer due QUEUED), "
        f"settle by latest state"
    )
    try:
        latest_ai_tool = AIToolsModel.get_by_id(task.task_id)
    except Exception as e:
        logger.warning(f"Task {task.task_id} latest status read failed while settling claim: {e}")
        return
    if latest_ai_tool is None:
        return
    if _backfill_terminal_task_status(task, latest_ai_tool) and uses_runninghub_slot:
        RunningHubSlotsModel.release_slot(task.id, source=RunningHubSlot.SOURCE_TASK)


def _recover_stuck_waiting_row(st, status: int) -> int:
    """卡死恢复：把仍停留在 WAITING_BEFORE_FINISH 的 tasks 行按主键改为 status。

    限定「仍是 5」才改，不覆盖期间已被别的轮次推进的行；按主键而非 task_id，
    理由同 _backfill_terminal_task_status。
    """
    return TasksModel.update(
        st.id, status=status, expected_statuses=(TASK_STATUS_WAITING_BEFORE_FINISH,),
    )


def process_task_with_retry(
    task_type, process_func, implementation_id=None, exclude_implementation_id=None
):
    """
    调度器主循环 - 每次触发时处理指定类型的所有待处理任务

    ⚠️ 处理顺序（每个 task 按此顺序检查）：
      0. 认领后按主键重查（_refresh_claimed_task）→ 以数据库当前状态处理。
         同一 job 的轮次会重叠，循环开头的候选快照只用来决定认领谁；期间被取消 /
         推迟到未来 / 切到另一条队列的记录直接跳过，绝不用旧快照回写
      0b. ai_tools 已终态（COMPLETED/FAILED/CANCELLED）→ 只补齐 tasks 状态后结束本轮，
          不分发、不退费、不计成功（业务终态以 ai_tools 为准）
      1. 过期检查 → FAILED + 退费 + 释放槽位
      2. 最大重试次数 → FAILED + 退费 + 释放槽位
      3. RunningHub 槽位控制（QUEUED 任务需先获取槽位才能提交）
      3b. QUEUED→PROCESSING 条件写入：仍是「到期的排队行」才命中并分发；
          未命中说明重查后行已被别处推进，按最新状态收尾
      4. 状态分发：
         - QUEUED(0) → _submit_new_task() 提交
         - PROCESSING(1) → _check_task_status() 轮询状态
         - WAITING_PARAM_PREPARE/WAITING_BEFORE_FINISH → _check_pipeline_stage()
      5. 失败处理 → _handle_task_failure()

    ⚠️ 调度表写入纪律：本函数对 tasks 表的认领 / 延时 / 退避写入一律带状态前置条件
    （TasksModel.update 的 expected_statuses / due_only），命中行数决定后续动作；
    业务状态仍由 ai_tools 的条件更新决定，tasks 只跟随。

    ⚠️ RunningHub 槽位机制：
      QUEUED 状态的 RunningHub 任务必须先通过 try_acquire_slot 获取槽位
      获取失败则跳过本次调度（延迟到下次重试），避免超发请求

    ⚠️ 卡死恢复（函数末尾）：
      检测 WAITING_BEFORE_FINISH 状态但 ai_tools 已 PENDING/FAILED 的任务
      说明 pipeline 步骤完成但 tasks 表状态未同步，自动修复

    ⚠️ process_func 返回值契约（模块级 PROCESS_RESULT_* 常量）：
      SUCCESS    → 任务成功终态，计入 success_count
      FAILED     → 已被 _handle_task_failure 处理为终态失败（含企业版接管重试），
                   不再安排退避重试（避免对已终态任务虚增 try_count/假重试日志）
      IN_FLIGHT  → 提交/流转成功但在途，处理函数已自行维护状态与 next_trigger
      False/None → transient 失败或仍在轮询，try_count+1 并按退避延迟再调度

    Args:
        task_type: Task type
        process_func: Specific task processing function

    Returns:
        Tuple of (has_task, any_succeeded) —— any_succeeded 仅统计真成功终态
    """
    try:
        query_kwargs = {}
        if implementation_id is not None:
            query_kwargs["implementation_id"] = implementation_id
        if exclude_implementation_id is not None:
            query_kwargs["exclude_implementation_id"] = exclude_implementation_id
        tasks = TasksModel.list_by_type_and_status(
            task_type, status_list=[TASK_STATUS_QUEUED, TASK_STATUS_PROCESSING], **query_kwargs
        )

        if not tasks:
            logger.info(f"No pending {task_type} tasks with status 0 or 1")
            return False, False

        logger.info(f"Found {len(tasks)} tasks to process for type: {task_type}")

        processed_count = 0
        success_count = 0
        delayed_count = 0
        expired_count = 0
        max_retry_exceeded_count = 0

        for candidate in tasks:
            claim_key = (task_type, candidate.id)
            with _TASK_IN_FLIGHT_LOCK:
                if claim_key in _TASK_IN_FLIGHT:
                    logger.info(f"Skip already claimed task: type={task_type}, table_id={candidate.id}")
                    continue
                _TASK_IN_FLIGHT.add(claim_key)
            # 刷新后的当前记录；保持 None 表示刷新失败/已不适用，异常分支不得拿候选快照退避
            task = None
            try:
                task = _refresh_claimed_task(task_type, candidate.id, query_kwargs)
                if task is None:
                    continue
                logger.info(f"Start processing task: task_id={task.task_id}, table_id={task.id}, status={task.status}, try_count={task.try_count}")

                # 业务终态以 ai_tools 为准，先于过期/重试/槽位/分发读取：已终态只补齐
                # 调度表，避免对已完成/失败/取消的任务重复分发、退款或计入成功数
                ai_tool = AIToolsModel.get_by_id(task.task_id)
                if not ai_tool:
                    logger.error(f"AI tool {task.task_id} not found")
                    continue
                if _backfill_terminal_task_status(task, ai_tool):
                    continue
                
                expired = _check_task_expiration(task)
                if expired:
                    failure_reason = "任务已过期"
                elif _check_max_retry_exceeded(task):
                    failure_reason = f"超过最大重试次数({_get_max_retry_count()})"
                else:
                    failure_reason = None

                if failure_reason:
                    # ai_tools 终态 CAS 决定哪个 worker 可以执行失败后的副作用。
                    failed_affected = AIToolsModel.transition_status(
                        task.task_id, list(AI_TOOL_ACTIVE_STATUSES), AI_TOOL_STATUS_FAILED,
                        message=failure_reason, completed_time=datetime.now(),
                    )
                    if not failed_affected:
                        # 上次可能在写入 ai_tools 后中断，或期间被取消/完成：仅补齐调度状态。
                        # 前置条件用活跃状态集合而非调度快照，且按 tasks.id 定位——
                        # 按 task_id 写会撞上共享 tasks 表的其他业务行（见 get_by_type_and_task_id）。
                        ai_tool = AIToolsModel.get_by_id(task.task_id)
                        if ai_tool:
                            _backfill_terminal_task_status(task, ai_tool)
                        logger.info(f"Task {task.task_id} failure CAS missed, keep current state")
                        continue
                    TasksModel.update(
                        task.id, status=TASK_STATUS_FAILED,
                        expected_statuses=TASK_STATUS_ACTIVE_STATUSES,
                    )

                    try:
                        from model.implementation_attempts import ImplementationAttemptModel, ATTEMPT_STATUS_FAILED
                        ImplementationAttemptModel.mark_active_attempt_completed(
                            task.task_id, ATTEMPT_STATUS_FAILED, error_message=failure_reason,
                        )
                    except Exception as e:
                        logger.warning(f"Failed to mark attempt as failed for task {task.task_id}: {e}")

                    ai_tool = AIToolsModel.get_by_id(task.task_id)
                    _release_comfyui_instance_for_task(ai_tool)
                    if ai_tool:
                        _refund_computing_power(ai_tool, failure_reason)
                        # 无条件释放，覆盖切换实现方之前已预占槽位的任务。
                        if ai_tool.project_id:
                            RunningHubSlotsModel.release_slot_by_project_id(ai_tool.project_id)
                        else:
                            RunningHubSlotsModel.release_slot(task.id, source=RunningHubSlot.SOURCE_TASK)
                        if not expired:
                            AIToolsLogModel.log(
                                task.task_id, AIToolsLogEvent.MAX_RETRY_EXCEEDED,
                                user_id=ai_tool.user_id, project_id=ai_tool.project_id,
                                status_to=AI_TOOL_STATUS_FAILED,
                                message=f"{failure_reason}，终态失败",
                            )
                    if expired:
                        expired_count += 1
                    else:
                        max_retry_exceeded_count += 1
                    logger.info(f"Task {task.task_id} marked as failed: {failure_reason}")
                    continue
                
                # 槽位按实现方级供应商判定：任务类型挂载的非 RunningHub 实现方
                # （如 H3 的 AutoDL、用户模块实现方）不占用也不受制于 RunningHub 槽位。
                # 实现方未记录时 is_runninghub_task 回退任务类型默认供应商（预占场景），
                # 用户模块实现方豁免由 helper 内部处理（原前缀特判收编于此）
                from config.unified_config import is_runninghub_task
                is_runninghub = is_runninghub_task(ai_tool)

                # ⚠️ RunningHub 槽位控制：QUEUED 状态必须先获取槽位
                # 获取失败 → 延迟 RUNNINGHUB_SLOT_FULL_RETRY_DELAY_SECONDS 后重试，不计入 try_count
                # 非 RunningHub 任务（如火山引擎等同步/异步 API）不经过此逻辑
                if is_runninghub and task.status == TASK_STATUS_QUEUED:
                    # 多密钥轮换：先从密钥池领用密钥
                    from task import runninghub_key_pool
                    acquired = runninghub_key_pool.acquire_key()
                    if acquired is not None:
                        api_key_index, _api_key, _ = acquired
                        slot_max_slots = RUNNINGHUB_SLOT_SKIP_GLOBAL_LIMIT
                    else:
                        api_key_index = runninghub_key_pool.RUNNINGHUB_GLOBAL_KEY_INDEX
                        slot_max_slots = None  # 用默认全局值

                    # 尝试获取槽位（带上领用的密钥 index，_submit_new_task 通过 slot 反查注入 driver）
                    slot_acquired = RunningHubSlotsModel.try_acquire_slot(
                        task_id=task.id,
                        task_type=ai_tool.type,
                        source=RunningHubSlot.SOURCE_TASK,
                        api_key_index=api_key_index,
                        max_slots=slot_max_slots
                    )
                    
                    if not slot_acquired:
                        # 槽位已满，延迟此任务。延时同样限定「仍是到期的排队行」：
                        # 期间已被别处推进（接管/终态/已退避）则不动它，也不记延时事件
                        delay_seconds = RUNNINGHUB_SLOT_FULL_RETRY_DELAY_SECONDS
                        next_trigger = datetime.now() + timedelta(seconds=delay_seconds)
                        delayed = TasksModel.update(
                            task.id,
                            next_trigger=next_trigger,
                            expected_statuses=(TASK_STATUS_QUEUED,),
                            due_only=True,
                        )
                        if delayed:
                            logger.info(f"Task {task.task_id} delayed by {delay_seconds}s due to slot limit, next_trigger: {next_trigger}")
                            AIToolsLogModel.log(task.task_id, AIToolsLogEvent.SLOT_DELAYED,
                                               user_id=ai_tool.user_id, project_id=ai_tool.project_id,
                                               message=f"槽位已满，延迟 {delay_seconds}s",
                                               detail={'delay_seconds': delay_seconds})
                            delayed_count += 1
                        continue  # 跳过此任务，处理下一个

                # ⚠️ 关键状态转换：QUEUED → PROCESSING（条件写入）
                # 此处仅更新 tasks 表，ai_tools 表的状态由 _submit_new_task / _check_task_status 内部更新
                # 两表状态必须同步，否则会导致调度器重复提交或遗漏任务
                # 只有仍是「到期的排队行」才命中并分发：重查之后、写入之前被别处
                # 推进的行（另一轮接管 / 已终态 / 已退避）不得再调用处理函数
                if task.status == TASK_STATUS_QUEUED:
                    claimed = TasksModel.update(
                        task.id,
                        status=TASK_STATUS_PROCESSING,
                        expected_statuses=(TASK_STATUS_QUEUED,),
                        due_only=True,
                    )
                    if not claimed:
                        _settle_unclaimed_task(task, uses_runninghub_slot=is_runninghub)
                        continue
                    logger.info(f"Updated task {task.task_id} status to TASK_STATUS_PROCESSING (处理中)")
                    AIToolsLogModel.log(task.task_id, AIToolsLogEvent.TASK_STARTED,
                                       user_id=ai_tool.user_id, project_id=ai_tool.project_id,
                                       implementation=ai_tool.implementation,
                                       try_count=task.try_count,
                                       status_to=AI_TOOL_STATUS_PROCESSING,
                                       message="调度器接管，开始处理",
                                       detail={'task_table_id': task.id, 'try_count': task.try_count})
                
                # Call the specific processing function
                # 检查是否为协程函数
                import inspect
                if inspect.iscoroutinefunction(process_func):
                    # 异步函数，使用 asyncio.run
                    result = asyncio.run(process_func(task))
                else:
                    # 同步函数，直接调用
                    result = process_func(task)
                processed_count += 1

                # 返回值契约见模块级 PROCESS_RESULT_* 常量：
                #   SUCCESS    → 真成功终态，计入 success_count
                #   FAILED     → 已被 _handle_task_failure 处理为终态失败，主循环不再干预
                #                （此前返回 True 会被误统计为成功，且对已 FAILED 任务虚增
                #                  try_count/打 RETRY_SCHEDULED 假重试日志）
                #   IN_FLIGHT  → 提交/流转成功但在途，处理函数已自行维护状态与 next_trigger
                #   True（遗留）→ 兼容旧调用点，按成功计
                #   False/None → transient 失败或仍在轮询，按 try_count 退避后再调度
                if result == PROCESS_RESULT_SUCCESS or result is True:
                    logger.info(f"Task completed successfully: {task.task_id}")
                    success_count += 1
                elif result == PROCESS_RESULT_FAILED:
                    logger.info(f"Task {task.task_id} terminated in failure "
                                f"(final state recorded by failure handler, no retry scheduling)")
                elif result == PROCESS_RESULT_IN_FLIGHT:
                    logger.info(f"Task {task.task_id} in flight "
                                f"(state transitions handled by processing function)")
                else:
                    # Failed / 仍在轮询 → 以刷新过的记录为基准退避；写入带状态前置条件，
                    # 处理期间 ai_tools 已终态时只补齐调度表（见 _apply_transient_backoff）
                    _apply_transient_backoff(task, ai_tool)

            except Exception as e:
                logger.error(f"Error processing task {candidate.task_id}: {str(e)}")
                import traceback
                logger.error(traceback.format_exc())
                if task is None:
                    # 认领后尚未拿到当前记录（刷新失败）：只跳过，不拿候选快照退避
                    continue
                _apply_exception_backoff(task, e)
            finally:
                with _TASK_IN_FLIGHT_LOCK:
                    _TASK_IN_FLIGHT.discard(claim_key)

        logger.info(
            f"Summary: processed={processed_count}, succeeded={success_count}, "
            f"delayed={delayed_count}, expired={expired_count}, "
            f"max_retry_exceeded={max_retry_exceeded_count}"
        )

        # ⚠️ 卡死恢复机制：修复 tasks 表与 ai_tools 表状态不同步的问题
        # 场景：pipeline before_finish 步骤完成后，implementation_retry_driver 更新了 ai_tools.status
        #       但 tasks.status 仍停留在 WAITING_BEFORE_FINISH(5)，导致任务永远不被调度
        # 修复：检测到 ai_tools 已 PENDING 但 tasks 仍 WAITING → 同步 tasks 为 QUEUED
        try:
            stuck_tasks = TasksModel.list_by_type_and_status(
                task_type, status_list=[TASK_STATUS_WAITING_BEFORE_FINISH], **query_kwargs
            )
            if stuck_tasks:
                for st in stuck_tasks:
                    st_ai_tool = AIToolsModel.get_by_id(st.task_id)
                    if not st_ai_tool:
                        continue
                    if st_ai_tool.status == AI_TOOL_STATUS_PENDING:
                        # pipeline 步骤已完成但 tasks.status 未更新 → 修复
                        _recover_stuck_waiting_row(st, TASK_STATUS_QUEUED)
                        logger.info(f"Recovered stuck task {st.task_id}: tasks.status 5->0")
                    elif st_ai_tool.status == AI_TOOL_STATUS_FAILED:
                        # 任务已失败但 tasks.status 未同步
                        _recover_stuck_waiting_row(st, TASK_STATUS_FAILED)
                        logger.info(f"Recovered stuck task {st.task_id}: tasks.status 5->FAILED")
                    elif st_ai_tool.status == AI_TOOL_STATUS_CANCELLED:
                        # 任务已取消但 tasks.status 未同步（取消落在 pipeline 阶段中途）
                        _recover_stuck_waiting_row(st, TASK_STATUS_CANCELLED)
                        logger.info(f"Recovered stuck task {st.task_id}: tasks.status 5->CANCELLED")
        except Exception as e:
            logger.warning(f"Recovery check error: {e}")

        return processed_count > 0, success_count > 0
            
    except Exception as e:
        logger.error(f"Task processing error: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        return False, False


def generate_video_task(app=None):
    """原视频任务入口：排除全部自托管 ComfyUI 实现方，未分配 implementation=0 仍由此首次分配。"""
    process_task_with_retry(
        TASK_TYPE_GENERATE_VIDEO,
        process_generate_video,
        exclude_implementation_id=SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS,
    )


def generate_video_xgy_task(app=None):
    """自托管 ComfyUI 独立入口：只处理已绑定仙宫云/优云智算/AutoDL Pro 实现方
    （128-137）的提交与轮询。"""
    process_task_with_retry(
        TASK_TYPE_GENERATE_VIDEO,
        process_generate_video,
        implementation_id=SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS,
    )
