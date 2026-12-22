"""task.visual_task 顶层导入的共享 stub 表。

visual_task 顶层会加载 DB 配置、队列取消、AIGC 烧录和自托管实例池等依赖。
归一化、退避和提交逻辑测试共用此处的外部依赖替身。

历史教训（2026-11-25）：visual_task 顶层每次新增导入，各测试文件自带的
stub 表就会缺名字、模块级 collection error。集中到本表后只需改一处。
"""
from contextlib import contextmanager
from importlib.util import find_spec, module_from_spec
from unittest.mock import MagicMock

from tests.base.test_isolation import module_stub, stub_modules


def visual_task_stub_table() -> dict:
    """返回 visual_task 导入时需要的依赖替身。"""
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
            parse_extra_config_dict=MagicMock(return_value={}),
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
            # 调度循环 RunningHub 槽位常量（visual_task 顶层引用），值与 config/constant.py 对齐
            RUNNINGHUB_SLOT_FULL_RETRY_DELAY_SECONDS=30,
            RUNNINGHUB_SLOT_SKIP_GLOBAL_LIMIT=999999,
            VIDEO_TASK_RETRY_DELAY_MAX_SECONDS=96,
            # 提交阶段「请求未送达」快速判失败上限（visual_task 顶层引用），与 config/constant.py 对齐
            TASK_SUBMIT_RETRY_COUNT_DEFAULT=3,
            TASK_SUBMIT_RETRY_COUNT_MIN=1,
            TASK_SUBMIT_RETRY_COUNT_MAX=30,
            # XGY 双队列分流（visual_task 顶层引用）：本表消费者不涉队列分流
            XIANGONGYUN_IMPLEMENTATION_IDS=frozenset({128, 129, 130, 131}),
            # 自托管实现方包含仙宫云、优云智算和 AutoDL Pro，与 config/constant.py 对齐。
            SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS=frozenset(range(128, 138)),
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
        'task.queued_cancel': module_stub(
            'task.queued_cancel',
            cancel_requested_flag=MagicMock(return_value=False),
            commit_deferred_cancel=MagicMock(),
        ),
        'services.generated_video_face_grid_service': module_stub(
            'services.generated_video_face_grid_service',
            maybe_trim_generated_face_grid_prefix=MagicMock(),
        ),
        'task.visual_drivers': module_stub(
            'task.visual_drivers',
            VideoDriverFactory=MagicMock(),
        ),
        'task.visual_drivers.comfyui_instance_pool_registry': module_stub(
            'task.visual_drivers.comfyui_instance_pool_registry',
            get_pool_provider=MagicMock(return_value=None),
        ),
        # 自托管实例池 provider 注册表（visual_task 顶层引用；消费者不涉实例池）
        'task.visual_drivers.comfyui_instance_pool_registry': module_stub(
            'task.visual_drivers.comfyui_instance_pool_registry',
            get_pool_provider=MagicMock(),
        ),
    }


@contextmanager
def stubbed_visual_task(stubs: dict):
    """加载一份独立的 visual_task，退出时恢复原模块与依赖。"""
    spec = find_spec('task.visual_task')
    module = module_from_spec(spec)
    with stub_modules({**stubs, spec.name: module}):
        spec.loader.exec_module(module)
        yield module
