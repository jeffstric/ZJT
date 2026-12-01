"""task.visual_task 顶层导入的共享 stub 表。

visual_task 顶层 import 面很宽（config 常量全清单、model 三件套、队列取消、
AIGC 烧录、内容审核、XGY 实例管理器……），真实版会连带加载 DB 配置与驱动
工厂重依赖。归一化/退避这类纯函数测试只需要模块可导入，不需要真实依赖。

历史教训（2026-11-25）：visual_task 顶层每次新增导入，各测试文件自带的
stub 表就会缺名字、模块级 collection error。集中到本表后只需改一处。
"""
from unittest.mock import MagicMock

from tests.base.test_isolation import module_stub


def visual_task_stub_table() -> dict:
    """返回 stub_modules({...}) 需要的完整 stub 字典（配合 purged_modules('task.visual_task')）。"""
    runninghub_slot_mock = MagicMock()
    runninghub_slot_mock.SOURCE_TASK = 'task'
    return {
        'model': module_stub(
            'model',
            TasksModel=MagicMock(),
            AIToolsModel=MagicMock(),
            RunningHubSlotsModel=MagicMock(),
        ),
        'model.runninghub_slots': module_stub(
            'model.runninghub_slots',
            RunningHubSlot=runninghub_slot_mock,
        ),
        'model.ai_tool_pipeline_steps': module_stub(
            'model.ai_tool_pipeline_steps',
            PipelineStepStatus=MagicMock(),
            PipelineStage=MagicMock(),
            PipelineStepType=MagicMock(),
            PipelineStepModel=MagicMock(),
        ),
        'model.ai_tools_log': module_stub(
            'model.ai_tools_log',
            AIToolsLogModel=MagicMock(),
            AIToolsLogEvent=MagicMock(),
        ),
        'model.ai_tools': module_stub(
            'model.ai_tools',
            parse_extra_config_dict=MagicMock(),
        ),
        'config.constant': module_stub(
            'config.constant',
            TASK_COMPUTING_POWER={},
            TASK_TYPE_GENERATE_VIDEO='generate_video',
            AI_TOOL_STATUS_PENDING=0,
            AI_TOOL_STATUS_PROCESSING=1,
            AI_TOOL_STATUS_COMPLETED=2,
            AI_TOOL_STATUS_FAILED=-1,
            AI_TOOL_STATUS_SYNC_QUEUED=3,
            AI_TOOL_STATUS_WAITING_PARAM_PREPARE=4,
            AI_TOOL_STATUS_WAITING_BEFORE_FINISH=5,
            AI_TOOL_STATUS_DOWNLOADING=6,
            AI_TOOL_STATUS_CANCELLED=-2,
            AI_TOOL_CANCELLABLE_STATUSES=(0, 3, 4),
            AI_TOOL_ACTIVE_STATUSES=(0, 1, 3, 4, 5, 6),
            # tasks 表非终态集合（visual_task 顶层引用；失败补齐调度状态时做 CAS 前置条件）
            TASK_STATUS_ACTIVE_STATUSES=(0, 1, 3, 4, 5),
            TASK_STATUS_QUEUED=0,
            TASK_STATUS_PROCESSING=1,
            TASK_STATUS_COMPLETED=2,
            TASK_STATUS_FAILED=-1,
            TASK_STATUS_SYNC_QUEUED=3,
            TASK_STATUS_WAITING_PARAM_PREPARE=4,
            TASK_STATUS_WAITING_BEFORE_FINISH=5,
            TASK_STATUS_CANCELLED=-2,
            RUNNINGHUB_TASK_TYPES=[],
            RUNNINGHUB_UPSTREAM_CONGEST_RETRY_DELAY_DEFAULT=30,
            VIDEO_TASK_RETRY_DELAY_MAX_SECONDS=96,
            # XGY 双队列分流（visual_task 顶层引用）：本表消费者不涉队列分流
            XIANGONGYUN_IMPLEMENTATION_IDS=frozenset({112, 113, 114, 115}),
            # 自托管实现方全集 = 仙宫云 112-115 ∪ 优云智算 116-119 ∪ AutoDL Pro 120-121。
            # ⚠️ 必须与 config/constant.py 的 SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS
            #    保持同步：本 stub 值会覆盖重建后的 visual_task 模块属性，若只写仙宫云段，
            #    后续用例断言「优云智算/AutoDL Pro 实现方属于自托管集合」会失败
            #    （tests/task/test_visual_task_xgy_routing.py:30）。
            SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS=frozenset(range(112, 122)),
            # XGY 实例池拥堵回队延迟
            COMFYUI_INSTANCE_BUSY_COOLDOWN_SECONDS=30,
            # AIGC 烧录超时（visual_task 顶层引用，本表消费者不涉烧录流程）
            AIGC_EXPLICIT_BURN_TIMEOUT_SECONDS=600,
            # f668 孤儿宽限：0 = 禁用（本表消费者只关注纯函数）
            get_sync_orphan_grace_seconds=MagicMock(return_value=0),
        ),
        'config.config_util': module_stub(
            'config.config_util',
            get_dynamic_config_value=MagicMock(return_value=False),
        ),
        # AIGC 显式标识烧录（visual_task 落盘后调用）：真实模块依赖 config 常量全量清单，mock 掉
        'utils.aigc_explicit_marker': module_stub(
            'utils.aigc_explicit_marker',
            maybe_burn_generated_media=MagicMock(),
            await_explicit_burn=MagicMock(),
        ),
        'perseids_server.client': module_stub(
            'perseids_server.client',
            make_perseids_request=MagicMock(),
        ),
        'task.queued_cancel': module_stub(
            'task.queued_cancel',
            cancel_requested_flag=MagicMock(return_value=False),
            commit_deferred_cancel=MagicMock(),
        ),
        'services.generated_video_face_grid_service': module_stub(
            'services.generated_video_face_grid_service',
            maybe_trim_generated_face_grid_prefix=MagicMock(),
        ),
        'utils.content_moderation_error': module_stub(
            'utils.content_moderation_error',
            # 形态级 fake：审核类文案返回 truthy、其余返回 None——保持真实函数的
            # 分支语义（SYSTEM + 审核特征 → 保留原文；SYSTEM 普通 → 屏蔽）
            classify_content_moderation=lambda error_message=None, **_: (
                {'category': 'stub'} if error_message and (
                    'safety system' in str(error_message) or '内容审核未通过' in str(error_message)
                ) else None
            ),
        ),
        'task.visual_drivers': module_stub(
            'task.visual_drivers',
            VideoDriverFactory=MagicMock(),
            register_all_drivers=MagicMock(),
        ),
        'task.visual_drivers.xiangongyun_instance_manager': module_stub(
            'task.visual_drivers.xiangongyun_instance_manager',
            xiangongyun_instance_manager=MagicMock(),
        ),
        # 自托管实例池 provider 注册表（visual_task 顶层引用；消费者不涉实例池）
        'task.visual_drivers.comfyui_instance_pool_registry': module_stub(
            'task.visual_drivers.comfyui_instance_pool_registry',
            get_pool_provider=MagicMock(),
        ),
    }
