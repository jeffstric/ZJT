"""
AI Tools Model - Database operations for ai_tools table
"""
from typing import List, Optional, Dict, Any
from datetime import datetime
from .database import execute_query, execute_update, execute_insert
from config.constant import (
    AI_TOOL_ACTIVE_STATUSES,
    AI_TOOL_STATUS_PENDING,
    AI_TOOL_STATUS_PROCESSING,
    IMPLEMENTATION_LOCK_EXTRA_CONFIG_KEY,
)
from config.config_util import get_config
import logging
import os
import json

logger = logging.getLogger(__name__)


def parse_extra_config_dict(extra_config) -> Dict[str, Any]:
    """Parse ai_tools.extra_config (None / str / dict) into a dict. Invalid input → {}."""
    if not extra_config:
        return {}
    if isinstance(extra_config, dict):
        return dict(extra_config)
    if isinstance(extra_config, str):
        try:
            parsed = json.loads(extra_config)
        except (TypeError, ValueError, json.JSONDecodeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def is_segment_ai_tool(tool) -> bool:
    """是否为「分段数字人的单段」记录（extra_config.dh_segment=true）。

    段是拼接编排的中间产物：成片由 compose_job 拼接后再统一上传 CDN，
    段自身不需要 CDN 映射（否则 40 段 = 40 次无谓上传 + 40 条 mapping 记录）。
    见 docs/digital_human_compose_job_plan.md §4.7。
    """
    try:
        return bool(parse_extra_config_dict(getattr(tool, 'extra_config', None)).get('dh_segment'))
    except Exception:
        return False


def apply_implementation_lock_snapshot(extra_config, locked: bool):
    """
    把 implementation_lock 写入 extra_config JSON。
    已有该 key 时不覆盖；仅在 locked=True 时写入。失败不抛。
    """
    parsed = parse_extra_config_dict(extra_config)
    if IMPLEMENTATION_LOCK_EXTRA_CONFIG_KEY in parsed:
        if isinstance(extra_config, str) or extra_config is None:
            return extra_config
        return json.dumps(parsed, ensure_ascii=False)
    if not locked:
        return extra_config
    parsed[IMPLEMENTATION_LOCK_EXTRA_CONFIG_KEY] = True
    return json.dumps(parsed, ensure_ascii=False)


def merge_implementation_lock_into_extra_config(
    extra_config,
    user_id: Optional[int],
    task_type: Optional[int],
    implementation: Optional[int],
):
    """
    若用户固定了当前实现方，将 extra_config.implementation_lock=true。
    查找失败不影响建单。
    """
    try:
        parsed = parse_extra_config_dict(extra_config)
        if IMPLEMENTATION_LOCK_EXTRA_CONFIG_KEY in parsed:
            return extra_config if isinstance(extra_config, str) or extra_config is None else json.dumps(
                parsed, ensure_ascii=False
            )
        if not user_id or not task_type:
            return extra_config
        from config.unified_config import UnifiedConfigRegistry, get_implementation_name
        from model.users import UsersModel
        config = UnifiedConfigRegistry.get_by_id(task_type)
        if not config:
            return extra_config
        if not UsersModel.is_implementation_locked(user_id, config.key):
            return extra_config
        pref = UsersModel.get_implementation_preference(user_id, config.key)
        impl_name = get_implementation_name(implementation) if implementation else None
        if not pref or pref != impl_name:
            return extra_config
        return apply_implementation_lock_snapshot(extra_config, locked=True)
    except Exception as e:
        logger.warning(f"Failed to merge implementation lock snapshot: {e}")
        return extra_config


def _log_event(ai_tool_id, event_type, **kwargs):
    """写入事件日志的薄封装（延迟导入避免循环依赖；best-effort，绝不抛异常）"""
    try:
        from .ai_tools_log import AIToolsLogModel
        AIToolsLogModel.log(ai_tool_id, event_type, **kwargs)
    except Exception:
        pass


# 事件类型常量（延迟导入，避免模块加载阶段循环依赖）
from .ai_tools_log import AIToolsLogEvent  # noqa: E402


class AITool:
    """AI Tool model class"""

    def __init__(self, **kwargs):
        self.id = kwargs.get('id')
        self.prompt = kwargs.get('prompt')
        self.create_time = kwargs.get('create_time')
        self.update_time = kwargs.get('update_time')
        self.image_path = kwargs.get('image_path')
        self.duration = kwargs.get('duration')
        self.ratio = kwargs.get('ratio')
        self.project_id = kwargs.get('project_id')
        self.transaction_id = kwargs.get('transaction_id')
        self.result_url = kwargs.get('result_url')
        self.user_id = kwargs.get('user_id')
        self.type = kwargs.get('type')
        self.status = kwargs.get('status')
        self.cancel_requested = int(kwargs.get('cancel_requested') or 0)
        self.message = kwargs.get('message')
        self.image_size = kwargs.get('image_size')
        self.completed_time = kwargs.get('completed_time')
        self.extra_config = kwargs.get('extra_config')
        self.reference_images = kwargs.get('reference_images')
        self.implementation = kwargs.get('implementation')
        self.media_mapping_id = kwargs.get('media_mapping_id')
        self.audio_path = kwargs.get('audio_path')
        self.video_path = kwargs.get('video_path')

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary"""
        # 延迟导入避免循环依赖
        from config.unified_config import get_implementation_name, UnifiedConfigRegistry
        # 获取模型名称
        task_config = UnifiedConfigRegistry.get_by_id(self.type)
        model_name = task_config.name if task_config else None
        return {
            'id': self.id,
            'prompt': self.prompt,
            'create_time': self.create_time.isoformat() if self.create_time else None,
            'update_time': self.update_time.isoformat() if self.update_time else None,
            'image_path': self.image_path,
            'duration': self.duration,
            'ratio': self.ratio,
            'project_id': self.project_id,
            'transaction_id': self.transaction_id,
            'result_url': self.result_url,
            'user_id': self.user_id,
            'type': self.type,
            'status': self.status,
            'cancel_requested': self.cancel_requested,
            'message': self.message,
            'image_size': self.image_size,
            'completed_time': self.completed_time.isoformat() if self.completed_time else None,
            'extra_config': self.extra_config,
            'reference_images': self.reference_images,
            'implementation': self.implementation,
            'implementation_name': get_implementation_name(self.implementation),
            'model_name': model_name,
            'media_mapping_id': self.media_mapping_id,
            'audio_path': self.audio_path,
            'video_path': self.video_path
        }


class AIToolsModel:
    """AI Tools database operations"""
    
    @staticmethod
    def create(
        prompt: str,
        user_id: int,
        type: Optional[int] = None,
        image_path: Optional[str] = None,
        duration: Optional[int] = None,
        ratio: Optional[str] = None,
        project_id: Optional[str] = None,
        transaction_id: Optional[str] = None,
        result_url: Optional[str] = None,
        status: Optional[int] = AI_TOOL_STATUS_PENDING,
        message: Optional[str] = None,
        image_size: Optional[str] = None,
        completed_time: Optional[datetime] = None,
        extra_config: Optional[str] = None,
        reference_images: Optional[str] = None,
        implementation: Optional[int] = 0,
        audio_path: Optional[str] = None,
        video_path: Optional[str] = None
    ) -> int:
        """
        Create a new AI tool record

        Args:
            prompt: Prompt text
            user_id: User ID
            type: Type (1-图片编辑, 2-AI视频生成, 3-图片生成视频, 4-图片高清)
            image_path: Image path for first/last frames (optional)
            duration: Video duration (optional)
            ratio: Video ratio (9:16, 16:9, 1:1, 3:4, 4:3)
            project_id: Project ID (optional)
            transaction_id: Transaction ID (optional)
            result_url: Result URL (optional)
            status: Status (AI_TOOL_STATUS_PENDING-未处理, AI_TOOL_STATUS_PROCESSING-正在处理, AI_TOOL_STATUS_FAILED-处理失败, AI_TOOL_STATUS_COMPLETED-处理完成, default: AI_TOOL_STATUS_PENDING)
            message: Error message (optional)
            image_size: Image size (1K, 2K, 4K) (optional)
            completed_time: Completion time (optional)
            extra_config: Extra configuration in JSON format, includes image_mode (optional)
            reference_images: Reference images as JSON array string (optional)
            implementation: Implementation ID (optional, default 0)
            audio_path: Reference audio file path (optional)
            video_path: Reference video file path (optional)

        Returns:
            Inserted record ID
        """
        extra_config = merge_implementation_lock_into_extra_config(
            extra_config, user_id, type, implementation
        )
        sql = """
            INSERT INTO ai_tools
            (prompt, user_id, type, image_path, duration, ratio, project_id, transaction_id, result_url, status, message, image_size, completed_time, extra_config, reference_images, implementation, audio_path, video_path)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """
        params = (prompt, user_id, type, image_path, duration, ratio, project_id, transaction_id, result_url, status, message, image_size, completed_time, extra_config, reference_images, implementation, audio_path, video_path)

        try:
            record_id = execute_insert(sql, params)
            logger.info(f"Created AI tool record with ID: {record_id}")
            _log_event(record_id, AIToolsLogEvent.RECORD_CREATED, user_id=user_id,
                       project_id=project_id, status_to=status, implementation=implementation,
                       message="ai_tools 记录创建",
                       detail={'type': type, 'ratio': ratio, 'duration': duration})
            return record_id
        except Exception as e:
            logger.error(f"Failed to create AI tool record: {e}")
            raise

    @staticmethod
    def create_with_pipeline_steps(
        prompt: str,
        user_id: int,
        type: Optional[int] = None,
        image_path: Optional[str] = None,
        duration: Optional[int] = None,
        ratio: Optional[str] = None,
        project_id: Optional[str] = None,
        transaction_id: Optional[str] = None,
        result_url: Optional[str] = None,
        status: Optional[int] = AI_TOOL_STATUS_PENDING,
        message: Optional[str] = None,
        image_size: Optional[str] = None,
        completed_time: Optional[datetime] = None,
        extra_config: Optional[str] = None,
        reference_images: Optional[str] = None,
        implementation: Optional[int] = 0,
        audio_path: Optional[str] = None,
        video_path: Optional[str] = None,
        h3_chat_model: Optional[str] = None,
        h3_chat_vendor_id: Optional[int] = None
    ) -> int:
        """
        创建 AI tool 记录及关联的 pipeline steps（在同一事务内）

        当 video_path 包含逗号分隔的多个路径时，为每个路径创建一个 face_mask pipeline step。
        用于 Seedance 等需要人脸遮盖预处理的视频生成模型。

        Args:
            video_path: 参考视频路径，支持逗号分隔的多个路径

        Returns:
            Inserted record ID (ai_tools.id)
        """
        from .database import transaction, execute_insert_in_transaction
        from .ai_tool_pipeline_steps import PipelineStepModel, PipelineStepStatus, PipelineStepType, PipelineStage

        extra_config = merge_implementation_lock_into_extra_config(
            extra_config, user_id, type, implementation
        )
        sql = """
            INSERT INTO ai_tools
            (prompt, user_id, type, image_path, duration, ratio, project_id, transaction_id, result_url, status, message, image_size, completed_time, extra_config, reference_images, implementation, audio_path, video_path)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """
        params = (prompt, user_id, type, image_path, duration, ratio, project_id, transaction_id, result_url, status, message, image_size, completed_time, extra_config, reference_images, implementation, audio_path, video_path)

        try:
            with transaction() as conn:
                # 创建 ai_tools 记录
                ai_tool_id = execute_insert_in_transaction(conn, sql, params)
                logger.info(f"Created AI tool record with ID: {ai_tool_id}")

                created_step_count = 0

                # 创建 Seedance 2.0 前置处理步骤（仅商业版 + 仅 Seedance 2.0 系列任务类型）。
                # 注意：H3 等模型会因提示词优化进入本事务，不能为其创建人脸遮盖步骤，
                # 适配清单单一来源：config/unified_config.py::SEEDANCE_FACE_MASK_DRIVER_KEYS。
                from config.constant import Edition
                from task.pipeline_drivers import PipelineDriverFactory
                _is_seedance_face_mask = bool(type) and PipelineDriverFactory.is_seedance_face_mask_type(type)
                if not Edition.is_community() and _is_seedance_face_mask:
                    step_order = 0

                    from config.config_util import get_dynamic_config_value
                    face_mask_enabled = get_dynamic_config_value(
                        'pipeline',
                        'seedance_face_mask_enabled',
                        default=True
                    )
                    if face_mask_enabled:
                        from config.constant import FaceMaskPromptConstants
                        from task.pipeline_drivers import resolve_face_mask_reference_whitelist
                        # 参考图遮盖白名单：仅角色参考图需要人脸处理，道具/场景/画风图跳过；
                        # 白名单缺失（老调用方）时保持旧行为：全部参考图建遮盖步骤
                        reference_whitelist = resolve_face_mask_reference_whitelist(
                            extra_config,
                            key=FaceMaskPromptConstants.REFERENCE_URLS_WHITELIST_EXTRA_CONFIG_KEY,
                        )
                        if video_path:
                            video_paths = [v.strip() for v in video_path.split(",") if v.strip()]
                            for single_video_path in video_paths:
                                PipelineStepModel.create_in_transaction(
                                    conn,
                                    ai_tool_id=ai_tool_id,
                                    stage=PipelineStage.PARAM_PREPARE,
                                    step_type=PipelineStepType.FACE_MASK,
                                    step_order=step_order,
                                    params={'video_path': single_video_path},
                                    target=single_video_path
                                )
                                step_order += 1
                            logger.info(f"Created {len(video_paths)} face_mask pipeline steps for ai_tool {ai_tool_id}")
                        image_paths = [v.strip() for v in image_path.split(",") if v.strip()] if image_path else []
                        created_image_steps = 0
                        for idx, single_image_path in enumerate(image_paths):
                            PipelineStepModel.create_in_transaction(
                                conn,
                                ai_tool_id=ai_tool_id,
                                stage=PipelineStage.PARAM_PREPARE,
                                step_type=PipelineStepType.IMAGE_FACE_MASK,
                                step_order=step_order,
                                params={
                                    'image_path': single_image_path,
                                    'field': 'image_path',
                                    'index': idx,
                                },
                                target=single_image_path
                            )
                            step_order += 1
                            created_image_steps += 1

                        reference_image_paths = []
                        if reference_images:
                            try:
                                parsed_reference_images = json.loads(reference_images) if isinstance(reference_images, str) else reference_images
                                if isinstance(parsed_reference_images, list):
                                    reference_image_paths = [
                                        str(item).strip()
                                        for item in parsed_reference_images
                                        if str(item).strip()
                                    ]
                            except json.JSONDecodeError:
                                reference_image_paths = [
                                    item.strip()
                                    for item in reference_images.split(",")
                                    if item.strip()
                                ]

                        for idx, single_image_path in enumerate(reference_image_paths):
                            if reference_whitelist is not None and single_image_path not in reference_whitelist:
                                continue
                            PipelineStepModel.create_in_transaction(
                                conn,
                                ai_tool_id=ai_tool_id,
                                stage=PipelineStage.PARAM_PREPARE,
                                step_type=PipelineStepType.IMAGE_FACE_MASK,
                                step_order=step_order,
                                params={
                                    'image_path': single_image_path,
                                    'field': 'reference_images',
                                    'index': idx,
                                },
                                target=single_image_path
                            )
                            step_order += 1
                            created_image_steps += 1

                        if created_image_steps:
                            logger.info(f"Created {created_image_steps} image_face_mask pipeline steps for ai_tool {ai_tool_id}")

                    created_step_count = step_order

                # 创建 MiniMax H3 提示词优化步骤（图生视频 I2VA/FL2VA、参考生视频 Ref2VA、首帧参考 KFRef）。
                # build_h3_prompt_optimize_step_configs 为纯函数式（只读属性 + 查 config），
                # 事务内不发起 HTTP/IO，符合 transaction() 短事务约束。
                import types
                from config.unified_config import UnifiedConfigRegistry
                from task.pipeline_drivers import PipelineDriverFactory
                _task_config = UnifiedConfigRegistry.get_by_id(type) if type else None
                if _task_config and PipelineDriverFactory.is_h3_prompt_optimize_key(_task_config.key):
                    _ns = types.SimpleNamespace(
                        prompt=prompt, image_path=image_path,
                        reference_images=reference_images, extra_config=extra_config,
                        duration=duration, video_path=video_path, audio_path=audio_path,
                    )
                    _h3_configs = PipelineDriverFactory.build_h3_prompt_optimize_step_configs(
                        _ns, chat_model=h3_chat_model, chat_vendor_id=h3_chat_vendor_id,
                        task_key=_task_config.key,
                    )
                    for _idx, _cfg in enumerate(_h3_configs):
                        PipelineStepModel.create_in_transaction(
                            conn,
                            ai_tool_id=ai_tool_id,
                            stage=PipelineStage.PARAM_PREPARE,
                            step_type=_cfg['step_type'],
                            step_order=created_step_count + _idx,
                            params=_cfg.get('params'),
                            target=_cfg.get('target'),
                        )
                    if _h3_configs:
                        created_step_count += len(_h3_configs)
                        logger.info(f"Created {len(_h3_configs)} h3_prompt_optimize step(s) for ai_tool {ai_tool_id}")

                # 无任何 param_prepare 步骤（普通任务误入 / H3 但无首帧图）：
                # 在事务内回退 PENDING，避免任务卡在 WAITING_PARAM_PREPARE。
                # 调用方可统一传 WAITING_PARAM_PREPARE，状态由此处保证正确。
                if created_step_count == 0:
                    from .database import execute_update_in_transaction
                    execute_update_in_transaction(
                        conn,
                        "UPDATE ai_tools SET status=%s WHERE id=%s",
                        (AI_TOOL_STATUS_PENDING, ai_tool_id),
                    )

                committed_ai_tool_id = ai_tool_id
        except Exception as e:
            logger.error(f"Failed to create AI tool record with pipeline steps: {e}")
            raise

        # 事务提交后再写日志（独立连接，不随业务回滚）
        _log_event(committed_ai_tool_id, AIToolsLogEvent.RECORD_CREATED, user_id=user_id,
                   project_id=project_id, status_to=status, implementation=implementation,
                   message="ai_tools 记录创建（含流水线步骤）",
                   detail={'type': type, 'ratio': ratio, 'duration': duration})
        return committed_ai_tool_id

    @staticmethod
    def transition_status(
        record_id: int,
        from_statuses,
        to_status: int,
        message: Optional[str] = None,
        completed_time: Optional[datetime] = None,
        block_if_cancel_requested: bool = False,
        require_cancel_requested: bool = False,
        **extra_fields
    ) -> int:
        """
        条件状态迁移（CAS）：仅当当前 status 属于 from_statuses 时才更新为 to_status。

        排队任务取消互斥的基石（详见 docs/video/queued_task_cancel_design.md）：
          - 取消侧：from_statuses=AI_TOOL_CANCELLABLE_STATUSES, to_status=CANCELLED
          - 调度器提交侧：from_statuses=[PENDING], to_status=PROCESSING（抢占）
        两边在 DB 行锁上串行、先到先得，保证已取消的任务绝不会被再次提交上游。

        Args:
            record_id: ai_tools.id
            from_statuses: 允许迁出的状态集合（int 或 int 集合）
            to_status: 目标状态
            message: 可选，同时更新的 message 字段
            completed_time: 可选，同时更新的 completed_time 字段
            block_if_cancel_requested: 为真时附加 AND cancel_requested = 0，
                开工/推进（0→1、3→1、4→0）不会抢走已请求取消的任务
            require_cancel_requested: 为真时附加 AND cancel_requested = 1，
                延迟取消的终态落库只命中用户已经请求取消的行
            **extra_fields: 其他允许字段（project_id、implementation、result_url、extra_config）

        Returns:
            影响的行数（0 表示当前状态不在 from_statuses，迁移未发生）
        """
        if isinstance(from_statuses, int):
            from_statuses = [from_statuses]
        from_statuses = [int(s) for s in from_statuses]
        if not from_statuses:
            return 0

        allowed_extras = ('project_id', 'implementation', 'result_url', 'extra_config')
        update_fields = ["status = %s"]
        params = [to_status]
        if message is not None:
            update_fields.append("message = %s")
            params.append(message)
        if completed_time is not None:
            update_fields.append("completed_time = %s")
            params.append(completed_time)
        for field, value in extra_fields.items():
            if field in allowed_extras:
                update_fields.append(f"{field} = %s")
                params.append(value)

        placeholders = ','.join(['%s'] * len(from_statuses))
        # ⚠️ 参数顺序必须与 SQL 占位符顺序一致：SET 字段 → WHERE id → status IN (...)。
        # 此前 record_id 放在末尾导致 WHERE id 绑定到 from_statuses[0]（PENDING=0），
        # 条件更新永远 0 行命中——取消接口全 409、调度器提交闸门全数误判"已取消"
        # 拒绝提交（真实数据库复现发现，单测因断言了错序参数未拦截）。
        params.append(record_id)
        params.extend(from_statuses)
        where_extra = ""
        if block_if_cancel_requested:
            where_extra += " AND cancel_requested = 0"
        if require_cancel_requested:
            where_extra += " AND cancel_requested = 1"
        sql = (
            f"UPDATE ai_tools SET {', '.join(update_fields)} "
            f"WHERE id = %s AND status IN ({placeholders}){where_extra}"
        )
        try:
            affected = execute_update(sql, tuple(params))
            return affected
        except Exception as e:
            logger.error(f"Failed to transition AI tool {record_id} {from_statuses}->{to_status}: {e}")
            raise

    @staticmethod
    def request_cancel(record_id: int, from_status: int) -> int:
        """记下取消意图，不改 status。仅当任务仍处于 from_status 且尚未标记时命中。"""
        sql = (
            "UPDATE ai_tools SET cancel_requested = 1 "
            "WHERE id = %s AND status = %s AND cancel_requested = 0"
        )
        try:
            return execute_update(sql, (record_id, int(from_status)))
        except Exception as e:
            logger.error(f"Failed to request cancel for AI tool {record_id}: {e}")
            raise

    @staticmethod
    def transition_with_cdn_sync(
        record_id: int,
        from_statuses,
        to_status: int,
        result_url: Optional[str] = None,
        completed_time: Optional[datetime] = None,
        message: Optional[str] = None,
    ) -> int:
        """条件迁移到终态后再做 CDN 映射。CAS 未命中时不写 result_url、不建映射。"""
        extras = {}
        if result_url is not None:
            extras['result_url'] = result_url
        affected = AIToolsModel.transition_status(
            record_id,
            from_statuses,
            to_status,
            message=message,
            completed_time=completed_time,
            **extras,
        )
        if affected and result_url:
            AIToolsModel.update_only_fields_with_cdn_sync(record_id, result_url=result_url)
        return affected

    @staticmethod
    def get_by_id(record_id: int) -> Optional[AITool]:
        """
        Get AI tool record by ID
        
        Args:
            record_id: Record ID
        
        Returns:
            AITool object or None
        """
        sql = "SELECT * FROM ai_tools WHERE id = %s"
        
        try:
            result = execute_query(sql, (record_id,), fetch_one=True)
            if result:
                return AITool(**result)
            return None
        except Exception as e:
            logger.error(f"Failed to get AI tool record by ID {record_id}: {e}")
            raise
    
    @staticmethod
    def get_by_project_id(project_id: str) -> Optional[AITool]:
        """
        Get AI tool record by project ID
        
        Args:
            project_id: Project ID
        
        Returns:
            AITool object or None
        """
        sql = "SELECT * FROM ai_tools WHERE project_id = %s"
        
        try:
            result = execute_query(sql, (project_id,), fetch_one=True)
            if result:
                return AITool(**result)
            return None
        except Exception as e:
            logger.error(f"Failed to get AI tool record by project_id {project_id}: {e}")
            raise

    @staticmethod
    def count_active_comfyui_instance_tasks(
        provider: str,
        instance_id: str,
        legacy_implementation_id: Optional[int] = None,
    ) -> int:
        """跨进程统计绑定到某实例的活跃任务；主实例可选包含池化前无绑定旧任务。"""
        placeholders = ",".join(["%s"] * len(AI_TOOL_ACTIVE_STATUSES))
        json_config = "IF(JSON_VALID(extra_config), extra_config, NULL)"
        binding_clause = f"""
            (COALESCE(JSON_UNQUOTE(JSON_EXTRACT({json_config}, '$.comfyui_instance.provider')), '') = %s
             AND COALESCE(JSON_UNQUOTE(JSON_EXTRACT({json_config}, '$.comfyui_instance.instance_id')), '') = %s)
        """
        params = list(AI_TOOL_ACTIVE_STATUSES) + [provider, instance_id]
        if legacy_implementation_id is not None:
            binding_clause = f"""(
                {binding_clause}
                OR (implementation = %s
                    AND JSON_EXTRACT({json_config}, '$.comfyui_instance') IS NULL)
            )"""
            params.append(legacy_implementation_id)
        sql = f"""
            SELECT COUNT(*) AS total FROM ai_tools
            WHERE status IN ({placeholders})
            AND {binding_clause}
        """
        try:
            result = execute_query(sql, tuple(params), fetch_one=True)
            return int((result or {}).get("total") or 0)
        except Exception as e:
            logger.error(
                "Failed to count active ComfyUI tasks for provider=%s instance=%s: %s",
                provider, instance_id, e,
            )
            raise

    @staticmethod
    def list_active_comfyui_instance_tasks(
        provider: str,
        instance_id: str,
        legacy_implementation_id: Optional[int] = None,
    ) -> list:
        """列出绑定到某实例的活跃任务（管理端展示阻塞任务号 / 强制解绑用）。

        与 :meth:`count_active_comfyui_instance_tasks` 共用同一套 WHERE 口径，
        保证"页面显示的活跃任务数"与"409 拦截判定"永远是同一个数字。
        """
        placeholders = ",".join(["%s"] * len(AI_TOOL_ACTIVE_STATUSES))
        json_config = "IF(JSON_VALID(extra_config), extra_config, NULL)"
        binding_clause = f"""
            (COALESCE(JSON_UNQUOTE(JSON_EXTRACT({json_config}, '$.comfyui_instance.provider')), '') = %s
             AND COALESCE(JSON_UNQUOTE(JSON_EXTRACT({json_config}, '$.comfyui_instance.instance_id')), '') = %s)
        """
        params = list(AI_TOOL_ACTIVE_STATUSES) + [provider, instance_id]
        if legacy_implementation_id is not None:
            binding_clause = f"""(
                {binding_clause}
                OR (implementation = %s
                    AND JSON_EXTRACT({json_config}, '$.comfyui_instance') IS NULL)
            )"""
            params.append(legacy_implementation_id)
        sql = f"""
            SELECT id, implementation, status, message, user_id, create_time, update_time
            FROM ai_tools
            WHERE status IN ({placeholders})
            AND {binding_clause}
            ORDER BY id ASC
        """
        try:
            return execute_query(sql, tuple(params), fetch_all=True) or []
        except Exception as e:
            logger.error(
                "Failed to list active ComfyUI tasks for provider=%s instance=%s: %s",
                provider, instance_id, e,
            )
            raise

    @staticmethod
    def list_by_user(
        user_id: int,
        page: int = 1,
        page_size: int = 20,
        order_by: str = 'create_time',
        order_direction: str = 'DESC',
        type: Optional[int] = None,
        type_list: Optional[List[int]] = None,
        has_image_path: Optional[bool] = None,
        has_result_url: Optional[bool] = None
    ) -> Dict[str, Any]:
        """
        Get AI tool records list by user ID with pagination

        Args:
            user_id: User ID
            page: Page number (starting from 1)
            page_size: Number of records per page
            order_by: Order by field (create_time, update_time, id)
            order_direction: Order direction (ASC, DESC)
            type: Tool type filter (1-图片编辑, 2-AI视频生成, 3-图片生成视频, 4-图片高清放大)
            type_list: List of tool types to filter (alternative to type)
            has_image_path: Filter by whether image_path is not null (True=图片编辑, False=文生图)
            has_result_url: Filter by whether result_url is not null/non-empty

        Returns:
            Dictionary with 'total', 'page', 'page_size', 'data' keys
        """
        # Validate order_by and order_direction to prevent SQL injection
        valid_order_fields = ['id', 'create_time', 'update_time']
        valid_directions = ['ASC', 'DESC']

        if order_by not in valid_order_fields:
            order_by = 'create_time'
        if order_direction.upper() not in valid_directions:
            order_direction = 'DESC'

        # Build WHERE clause
        where_conditions = ["user_id = %s"]
        params = [user_id]

        if type_list is not None and len(type_list) > 0:
            # Use IN clause for multiple types
            placeholders = ','.join(['%s'] * len(type_list))
            where_conditions.append(f"type IN ({placeholders})")
            params.extend(type_list)
        elif type is not None:
            where_conditions.append("type = %s")
            params.append(type)

        if has_image_path is True:
            where_conditions.append("image_path IS NOT NULL AND image_path != ''")
        elif has_image_path is False:
            where_conditions.append("(image_path IS NULL OR image_path = '')")
            where_conditions.append("reference_images IS NULL")

        if has_result_url is True:
            where_conditions.append("result_url IS NOT NULL AND result_url != ''")
        elif has_result_url is False:
            where_conditions.append("(result_url IS NULL OR result_url = '')")

        where_clause = " AND ".join(where_conditions)
        
        # Get total count
        count_sql = f"SELECT COUNT(*) as total FROM ai_tools WHERE {where_clause}"
        count_result = execute_query(count_sql, tuple(params), fetch_one=True)
        total = count_result['total'] if count_result else 0
        
        # Get paginated data
        offset = (page - 1) * page_size
        data_sql = f"""
            SELECT * FROM ai_tools 
            WHERE {where_clause}
            ORDER BY {order_by} {order_direction}
            LIMIT %s OFFSET %s
        """
        
        params.extend([page_size, offset])
        
        try:
            results = execute_query(data_sql, tuple(params), fetch_all=True)
            tools = [AITool(**row).to_dict() for row in results] if results else []
            
            return {
                'total': total,
                'page': page,
                'page_size': page_size,
                'data': tools
            }
        except Exception as e:
            logger.error(f"Failed to list AI tools for user {user_id}: {e}")
            raise
    
    @staticmethod
    def list_processing_by_user(user_id: int) -> List[AITool]:
        """
        Get all processing AI tool records by user ID (status = 1)
        
        Args:
            user_id: User ID
        
        Returns:
            List of AITool objects
        """
        sql = """
            SELECT * FROM ai_tools 
            WHERE user_id = %s AND status = %s
            ORDER BY create_time DESC
        """
        
        try:
            results = execute_query(sql, (user_id, AI_TOOL_STATUS_PROCESSING), fetch_all=True)
            tools = [AITool(**row) for row in results] if results else []
            return tools
        except Exception as e:
            logger.error(f"Failed to list processing AI tools for user {user_id}: {e}")
            raise
     
    @staticmethod
    def _reject_status_field(fields: dict) -> None:
        """无条件 UPDATE 不能改 status，否则会覆盖 CANCELLED。"""
        if "status" in fields:
            raise TypeError(
                "update_only_fields 不能修改 status。"
                "状态迁移用 AIToolsModel.transition_status(from_statuses=...)"
                " 或 transition_with_cdn_sync。"
            )

    @staticmethod
    def update_only_fields(
        record_id: int,
        **fields_except_status
    ) -> int:
        """
        只更新非状态字段。签名里没有 status，传入会抛 TypeError。

        Args:
            record_id: Record ID
            **fields_except_status: prompt, type, image_path, duration, ratio,
                     project_id, transaction_id, result_url, user_id, message,
                     image_size, completed_time, extra_config, reference_images,
                     implementation, media_mapping_id, audio_path, video_path

        Returns:
            Number of affected rows
        """
        AIToolsModel._reject_status_field(fields_except_status)
        kwargs = fields_except_status
        allowed_fields = [
            'prompt', 'type', 'image_path', 'duration', 'ratio',
            'project_id', 'transaction_id', 'result_url', 'user_id', 'message', 'image_size', 'completed_time', 'extra_config', 'reference_images', 'implementation', 'media_mapping_id', 'audio_path', 'video_path'
        ]
        
        update_fields = []
        params = []
        
        for field, value in kwargs.items():
            if field in allowed_fields:
                update_fields.append(f"{field} = %s")
                params.append(value)
        
        if not update_fields:
            logger.warning("No valid fields to update")
            return 0
        
        params.append(record_id)
        sql = f"UPDATE ai_tools SET {', '.join(update_fields)} WHERE id = %s"
        
        try:
            affected_rows = execute_update(sql, tuple(params))
            logger.info(f"Updated AI tool record {record_id}, affected rows: {affected_rows}")
            return affected_rows
        except Exception as e:
            logger.error(f"Failed to update AI tool record {record_id}: {e}")
            raise

    @staticmethod
    def update_only_fields_with_cdn_sync(
        record_id: int,
        result_url: Optional[str] = None,
        **fields_except_status
    ) -> int:
        """
        更新非状态字段，并创建 media_file_mapping 触发 CDN 上传。不能改 status。

        - result_url 保持本地路径不变
        - 创建 media_file_mapping 记录用于 CDN 上传
        - CDN 上传由 MediaFileMappingModel 后台异步处理

        Args:
            record_id: Record ID
            result_url: 结果 URL（如果有）
            **fields_except_status: 其他非状态字段

        Returns:
            Number of affected rows
        """
        AIToolsModel._reject_status_field(fields_except_status)
        kwargs = fields_except_status
        # 检查是否已经有 media_mapping_id
        existing = AIToolsModel.get_by_id(record_id)
        if existing and existing.media_mapping_id:
            logger.info(f"record_id={record_id} 已有 media_mapping_id={existing.media_mapping_id}，跳过创建")
            if result_url is not None:
                kwargs['result_url'] = result_url
            return AIToolsModel.update_only_fields(record_id, **kwargs)

        media_mapping_id = None

        # 检查是否启用 CDN 上传
        enable_cdn = get_config().get("server", {}).get("auto_upload_to_cdn", False)

        # 只有启用 CDN 上传时，才创建 media_file_mapping 记录
        if enable_cdn and result_url and result_url.startswith("/upload/"):
            try:
                from model.media_file_mapping import MediaFileMappingModel, MediaFileEntity
                from config.media_file_policy import MediaFilePolicy

                local_path = result_url.lstrip("/")

                # 判断媒体类型（MIME type）
                from utils.mime_type import get_mime_type_from_extension
                ext = os.path.splitext(result_url)[1].lower()
                media_type = get_mime_type_from_extension(ext)

                # 获取文件大小
                file_size = None
                try:
                    if os.path.exists(local_path):
                        file_size = os.path.getsize(local_path)
                except Exception as e:
                    logger.warning(f"无法获取文件 {local_path} 的大小: {e}")

                # 创建映射记录
                mapping_id = MediaFileMappingModel.create(
                    user_id=kwargs.get('user_id'),
                    local_path=local_path,
                    cloud_path=None,
                    policy_code=MediaFilePolicy.MEDIA_CACHE,
                    entity_type=MediaFileEntity.AI_TOOLS,
                    source_id=record_id,
                    media_type=media_type,
                    original_url=None,
                    file_size=file_size
                )

                # 触发异步 CDN 上传
                from utils.cdn_util import CDNUtil
                CDNUtil.trigger_cdn_upload(mapping_id, local_path)

            except Exception as e:
                logger.error(f"创建 media_file_mapping 失败: {e}")
                # 异常时 media_mapping_id 保持为 None，不创建映射记录
            else:
                # 只有完全成功时才设置 media_mapping_id
                media_mapping_id = mapping_id
                logger.info(f"创建 media_file_mapping 记录 {mapping_id} 用于 ai_tools {record_id}")

        # 更新 ai_tools 记录
        if media_mapping_id is not None:
            kwargs['media_mapping_id'] = media_mapping_id

        # result_url 保持本地路径不变
        if result_url is not None:
            kwargs['result_url'] = result_url

        affected = AIToolsModel.update_only_fields(record_id, **kwargs)
        if media_mapping_id is not None:
            _log_event(record_id, AIToolsLogEvent.CDN_UPLOADED,
                       user_id=kwargs.get('user_id'),
                       message="CDN 上传完成",
                       detail={'mapping_id': media_mapping_id, 'result_url': result_url})
        return affected

    @staticmethod
    def update_only_fields_by_project_id(
        project_id: str,
        **fields_except_status
    ) -> int:
        """
        按 project_id 更新非状态字段。传入 status 会抛 TypeError。
        """
        AIToolsModel._reject_status_field(fields_except_status)
        kwargs = fields_except_status
        allowed_fields = [
            'prompt', 'type', 'image_path', 'duration', 'ratio',
            'transaction_id', 'result_url', 'user_id', 'message', 'image_size', 'completed_time', 'extra_config', 'reference_images', 'media_mapping_id', 'audio_path', 'video_path'
        ]
        
        update_fields = []
        params = []
        
        for field, value in kwargs.items():
            if field in allowed_fields:
                update_fields.append(f"{field} = %s")
                params.append(value)
        
        if not update_fields:
            logger.warning("No valid fields to update")
            return 0
        
        params.append(project_id)
        sql = f"UPDATE ai_tools SET {', '.join(update_fields)} WHERE project_id = %s"
        
        try:
            affected_rows = execute_update(sql, tuple(params))
            logger.info(f"Updated AI tool record with project_id {project_id}, affected rows: {affected_rows}")
            return affected_rows
        except Exception as e:
            logger.error(f"Failed to update AI tool record by project_id {project_id}: {e}")
            raise

    @staticmethod
    def update_only_fields_by_project_id_with_cdn_sync(
        project_id: str,
        result_url: Optional[str] = None,
        **fields_except_status
    ) -> int:
        """
        按 project_id 更新非状态字段，并创建 media_file_mapping。不能改 status。

        - result_url 保持本地路径不变
        - 创建 media_file_mapping 记录用于 CDN 上传
        - CDN 上传由 MediaFileMappingModel 后台异步处理

        Args:
            project_id: Project ID
            result_url: 结果 URL（如果有）
            **fields_except_status: 其他非状态字段

        Returns:
            Number of affected rows
        """
        AIToolsModel._reject_status_field(fields_except_status)
        kwargs = fields_except_status
        # 先查询获取 record_id
        tool = AIToolsModel.get_by_project_id(project_id)
        if not tool:
            logger.warning(f"未找到 project_id={project_id} 的 ai_tools 记录")
            return 0

        # 段记录（分段数字人中间产物）：只更新状态，不建 CDN 映射。
        # 成片由 compose_job 拼接后单独上传 CDN（见 compose 方案 §4.7）。
        if is_segment_ai_tool(tool):
            logger.info(f"project_id={project_id} 为分段中间产物，跳过 CDN 上传")
            if result_url is not None:
                kwargs['result_url'] = result_url
            return AIToolsModel.update_only_fields_by_project_id(project_id, **kwargs)

        # 如果已经有 media_mapping_id，不再重复创建
        if tool.media_mapping_id:
            logger.info(f"project_id={project_id} 已有 media_mapping_id={tool.media_mapping_id}，跳过创建")
            if result_url is not None:
                kwargs['result_url'] = result_url
            return AIToolsModel.update_only_fields_by_project_id(project_id, **kwargs)

        record_id = tool.id
        media_mapping_id = None

        # 检查是否启用 CDN 上传
        enable_cdn = get_config().get("server", {}).get("auto_upload_to_cdn", False)

        # 只有启用 CDN 上传时，才创建 media_file_mapping 记录
        if enable_cdn and result_url and result_url.startswith("/upload/"):
            try:
                from model.media_file_mapping import MediaFileMappingModel, MediaFileEntity
                from config.media_file_policy import MediaFilePolicy

                local_path = result_url.lstrip("/")

                # 判断媒体类型（MIME type）
                from utils.mime_type import get_mime_type_from_extension
                ext = os.path.splitext(result_url)[1].lower()
                media_type = get_mime_type_from_extension(ext)

                # 获取文件大小
                file_size = None
                try:
                    if os.path.exists(local_path):
                        file_size = os.path.getsize(local_path)
                except Exception as e:
                    logger.warning(f"无法获取文件 {local_path} 的大小: {e}")

                # 创建映射记录
                mapping_id = MediaFileMappingModel.create(
                    user_id=kwargs.get('user_id') or tool.user_id,
                    local_path=local_path,
                    cloud_path=None,
                    policy_code=MediaFilePolicy.MEDIA_CACHE,
                    entity_type=MediaFileEntity.AI_TOOLS,
                    source_id=record_id,
                    media_type=media_type,
                    original_url=None,
                    file_size=file_size
                )

                # 触发异步 CDN 上传
                from utils.cdn_util import CDNUtil
                CDNUtil.trigger_cdn_upload(mapping_id, local_path)

            except Exception as e:
                logger.error(f"创建 media_file_mapping 失败: {e}")
                # 异常时 media_mapping_id 保持为 None，不创建映射记录
            else:
                # 只有完全成功时才设置 media_mapping_id
                media_mapping_id = mapping_id
                logger.info(f"创建 media_file_mapping 记录 {mapping_id} 用于 ai_tools {record_id}")

        # 更新 ai_tools 记录
        if media_mapping_id is not None:
            kwargs['media_mapping_id'] = media_mapping_id

        # result_url 保持本地路径不变
        if result_url is not None:
            kwargs['result_url'] = result_url

        affected = AIToolsModel.update_only_fields_by_project_id(project_id, **kwargs)
        if media_mapping_id is not None:
            _log_event(record_id, AIToolsLogEvent.CDN_UPLOADED,
                       project_id=project_id,
                       user_id=kwargs.get('user_id') or tool.user_id,
                       message="CDN 上传完成",
                       detail={'mapping_id': media_mapping_id, 'result_url': result_url})
        return affected

    @staticmethod
    def delete(record_id: int) -> int:
        """
        Delete AI tool record by ID
        
        Args:
            record_id: Record ID
        
        Returns:
            Number of affected rows
        """
        sql = "DELETE FROM ai_tools WHERE id = %s"
        
        try:
            affected_rows = execute_update(sql, (record_id,))
            logger.info(f"Deleted AI tool record {record_id}, affected rows: {affected_rows}")
            return affected_rows
        except Exception as e:
            logger.error(f"Failed to delete AI tool record {record_id}: {e}")
            raise
    
    @staticmethod
    def delete_by_user(user_id: int) -> int:
        """
        Delete all AI tool records for a user
        
        Args:
            user_id: User ID
        
        Returns:
            Number of affected rows
        """
        sql = "DELETE FROM ai_tools WHERE user_id = %s"
        
        try:
            affected_rows = execute_update(sql, (user_id,))
            logger.info(f"Deleted AI tool records for user {user_id}, affected rows: {affected_rows}")
            return affected_rows
        except Exception as e:
            logger.error(f"Failed to delete AI tool records for user {user_id}: {e}")
            raise
    
    @staticmethod
    def get_by_transaction_ids(transaction_ids: List[str]) -> Dict[str, AITool]:
        """
        Batch get AI tool records by transaction IDs

        Args:
            transaction_ids: List of transaction IDs

        Returns:
            Dictionary mapping transaction_id to AITool object
        """
        if not transaction_ids:
            return {}

        placeholders = ','.join(['%s'] * len(transaction_ids))
        sql = f"SELECT * FROM ai_tools WHERE transaction_id IN ({placeholders})"

        try:
            results = execute_query(sql, tuple(transaction_ids), fetch_all=True)
            tools_map = {}
            if results:
                for row in results:
                    tool = AITool(**row)
                    if tool.transaction_id:
                        tools_map[tool.transaction_id] = tool
            return tools_map
        except Exception as e:
            logger.error(f"Failed to get AI tool records by transaction_ids: {e}")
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
        sql = "UPDATE ai_tools SET status = %s WHERE status = %s"

        try:
            affected_rows = execute_update(sql, (to_status, from_status))
            if affected_rows > 0:
                logger.info(f"Reset {affected_rows} AI tool records from status {from_status} to {to_status}")
            return affected_rows
        except Exception as e:
            logger.error(f"Failed to reset AI tool status: {e}")
            raise

    @staticmethod
    def get_implementation_stats(days: int = 7) -> List[Dict[str, Any]]:
        """
        获取各实现方的统计数据（系统级，不区分用户）

        统计逻辑：
        - 成功：status = 2 (AI_TOOL_STATUS_COMPLETED)
        - 失败：status = -1 (AI_TOOL_STATUS_FAILED)
        - 耗时：completed_time - create_time (毫秒)

        Args:
            days: 统计天数范围，默认7天

        Returns:
            [
                {
                    'type': 1,
                    'implementation': 3,
                    'total_count': 100,
                    'success_count': 95,
                    'fail_count': 5,
                    'success_rate': 95.0,
                    'avg_duration_ms': 45000
                },
                ...
            ]
        """
        from config.constant import AI_TOOL_STATUS_COMPLETED, AI_TOOL_STATUS_FAILED

        sql = """
            SELECT
                type,
                implementation,
                COUNT(*) as total_count,
                SUM(CASE WHEN status = %s THEN 1 ELSE 0 END) as success_count,
                SUM(CASE WHEN status = %s THEN 1 ELSE 0 END) as fail_count,
                AVG(TIMESTAMPDIFF(MICROSECOND, create_time, completed_time) / 1000) as avg_duration_ms
            FROM ai_tools
            WHERE create_time >= DATE_SUB(NOW(), INTERVAL %s DAY)
                AND status IN (%s, %s)
                AND implementation > 0
            GROUP BY type, implementation
            ORDER BY total_count DESC
        """

        try:
            results = execute_query(sql, (
                AI_TOOL_STATUS_COMPLETED,
                AI_TOOL_STATUS_FAILED,
                days,
                AI_TOOL_STATUS_COMPLETED,
                AI_TOOL_STATUS_FAILED
            ), fetch_all=True)

            stats = []
            for row in results:
                total = int(row['total_count'])
                success_count = int(row['success_count']) if row['success_count'] else 0
                fail_count = int(row['fail_count']) if row['fail_count'] else 0
                success_rate = (success_count / total * 100) if total > 0 else 0.0

                stats.append({
                    'type': row['type'],
                    'implementation': row['implementation'],
                    'total_count': total,
                    'success_count': success_count,
                    'fail_count': fail_count,
                    'success_rate': round(success_rate, 2),
                    'avg_duration_ms': int(row['avg_duration_ms']) if row['avg_duration_ms'] else 0
                })
            return stats
        except Exception as e:
            logger.error(f"Failed to get implementation stats: {e}")
            raise


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS `ai_tools` (
  `id` int NOT NULL AUTO_INCREMENT,
  `prompt` text CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci COMMENT '提示词',
  `create_time` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` timestamp NULL DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
  `image_path` text CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci COMMENT '图片路径',
  `duration` tinyint DEFAULT NULL COMMENT '时长',
  `ratio` varchar(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci DEFAULT NULL COMMENT '视频模式（9:16, 16:9, 1:1 ,3:4, 4:3）',
  `project_id` varchar(100) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci DEFAULT NULL COMMENT '任务id',
  `transaction_id` varchar(100) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci DEFAULT NULL COMMENT '交易id',
  `result_url` text CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci COMMENT '结果地址',
  `user_id` int DEFAULT NULL COMMENT '用户id',
  `type` tinyint DEFAULT NULL COMMENT '类型（1-图片编辑，2-ai视频生成，3-图片生成视频，4-图片高清）',
  `status` tinyint DEFAULT NULL COMMENT '状态: 0-未处理, 1-正在处理, -1-处理失败, 2-处理完成',
  `cancel_requested` tinyint NOT NULL DEFAULT 0 COMMENT '用户已请求取消（预处理在途时推迟终态与退款）',
  `message` text CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci COMMENT '错误信息',
  `image_size` varchar(20) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci DEFAULT NULL COMMENT '图片尺寸（1k,2k.4k）',
  `completed_time` datetime DEFAULT NULL COMMENT '完成时间',
  `extra_config` text COMMENT '额外配置（JSON格式）',
  `reference_images` text COMMENT '参考图URL列表，JSON数组格式，如["url1","url2"]',
  `implementation` int unsigned NOT NULL DEFAULT '0' COMMENT '服务商实现ID，参考 DriverImplementationId',
  `media_mapping_id` int DEFAULT NULL,
  `audio_path` text CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci DEFAULT NULL COMMENT '参考音频路径',
  `video_path` text CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci DEFAULT NULL COMMENT '参考视频路径',
  PRIMARY KEY (`id`),
  KEY `idx_user_id_type_create_time` (`user_id`,`type`,`create_time`),
  KEY `idx_status_create_time` (`status`,`create_time`),
  KEY `idx_impl_type_status_create` (`implementation`,`type`,`status`,`create_time`),
  KEY `idx_media_mapping_id` (`media_mapping_id`),
  CONSTRAINT `fk_ai_tools_media_mapping_id` FOREIGN KEY (`media_mapping_id`) REFERENCES `media_file_mapping` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
"""
