#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
统一配置系统 - 整合任务类型、驱动、算力、模型参数等配置

使用方法：
1. 新增任务类型：在 ALL_TASK_CONFIGS 列表中添加一个 UnifiedTaskConfig
2. 查询配置：使用 UnifiedConfigRegistry 的方法获取配置
3. 前端接口：调用 get_frontend_config() 获取前端需要的格式

示例：
    # 获取单个任务配置
    config = UnifiedConfigRegistry.get_by_id(3)
    
    # 获取某分类的所有任务
    video_tasks = UnifiedConfigRegistry.get_by_category(TaskCategory.IMAGE_TO_VIDEO)
    
    # 获取前端配置格式
    frontend_config = UnifiedConfigRegistry.get_frontend_config()
"""

from dataclasses import dataclass, field
from typing import Optional, Union, Dict, List, Any, TYPE_CHECKING
import logging
import math

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class UserModuleRuntimeConfig:
    """用户模块运行时的稳定协议与资源边界。"""

    manifest_schema_version: int = 1
    rpc_protocol_version: str = "user-module-rpc/v1"
    media_driver_protocol: str = "media-driver/v1"
    sdk_version: str = "1.0.0"
    abi_file_relative: str = "config/user_module_abi.json"
    default_root_relative: str = "data/user_modules"
    root_env_name: str = "ZJT_USER_MODULES_DIR"
    enabled_env_name: str = "ZJT_USER_MODULES_ENABLED"
    callback_base_url_env_name: str = "ZJT_USER_MODULE_CALLBACK_BASE_URL"
    supervisor_host: str = "127.0.0.1"
    supervisor_port_env_name: str = "ZJT_MODULE_SUPERVISOR_PORT"
    supervisor_url_env_name: str = "ZJT_MODULE_SUPERVISOR_URL"
    supervisor_token_env_name: str = "ZJT_MODULE_SUPERVISOR_TOKEN"
    max_manifest_bytes: int = 256 * 1024
    max_rpc_message_bytes: int = 2 * 1024 * 1024
    rpc_connect_timeout_seconds: float = 3.0
    rpc_request_timeout_seconds: float = 120.0
    runner_health_timeout_seconds: float = 5.0
    supervisor_startup_timeout_seconds: float = 20.0
    runner_shutdown_timeout_seconds: float = 10.0
    max_operation_timeout_seconds: int = 1800
    db_operation_timeout_seconds: float = 15.0
    import_timeout_seconds: float = 120.0
    # 导入接口外层兜底预算相对内层导入预算的余量。
    # 内层（services/user_module_import_service.py）用 import_timeout_seconds
    # 做软截止，到点自行收尾并返回结构化结果；外层再加一段余量，保证正常路径下
    # 内层先返回，外层只用于「内层彻底卡死（如 DB 锁等待）」的兜底。
    # 余量必须 > 0，否则外层会先于内层超时，重现「接口报失败但后台仍在导入」。
    import_outer_grace_seconds: float = 30.0
    scheduler_interval_seconds: int = 3
    scheduler_batch_size: int = 50
    max_prefer_wait_seconds: int = 10
    generation_io_timeout_seconds: float = 30.0
    generation_revision_timeout_seconds: float = 5.0
    generation_validation_timeout_seconds: float = 60.0
    generation_lock_timeout_seconds: float = 10.0
    generation_max_file_bytes: int = 512 * 1024
    generation_max_total_bytes: int = 5 * 1024 * 1024
    generation_max_search_results: int = 200
    requirement_max_length: int = 50_000  # 生成任务需求文档上限（字符），会逐字注入智能体提示词
    agent_task_result_max_chars: int = 100_000
    agent_task_max_concurrency: int = 2
    agent_task_heartbeat_interval_seconds: float = 5.0
    agent_task_stale_timeout_seconds: float = 30.0
    agent_task_state_lock_timeout_seconds: float = 5.0
    # 单次 agent 任务的挂钟时间上限：LLM hang 时心跳仍会刷新，计数型限制无法兜底，
    # 必须有挂钟 deadline 强制置失败释放执行槽（见 review.md M4）。
    agent_task_wall_clock_timeout_seconds: int = 1800
    # 后台生成任务 ask_user 单次提问等待上限。会话版 mixin 写死 300s 太短；
    # 等待期间必须暂停墙钟，否则会与本字段打架。
    agent_task_question_timeout_seconds: int = 1800
    agent_task_max_questions: int = 15  # HTTP 供应商提问上限，与本地 ComfyUI 统一
    # 本地 ComfyUI 工作流节点确认需要更多轮问答。
    agent_task_max_questions_comfyui: int = 15
    agent_task_question_poll_interval_seconds: float = 3.0
    # 进度弹框里的 tool_call 等阶段事件上限，避免任务 JSON 无限膨胀。
    agent_task_max_progress_events: int = 200
    agent_task_progress_content_max_chars: int = 500
    # Supervisor 崩溃自愈：异常退出后带退避地 respawn，避免用户模块运行时静默永久失效
    # （见 review.md S1）。正常运行 supervisor_healthy_uptime_reset_seconds 后重置重试计数，
    # 防止偶发崩溃耗尽配额。
    supervisor_respawn_enabled: bool = True
    supervisor_max_respawn_attempts: int = 5
    supervisor_respawn_backoff_seconds: float = 2.0
    supervisor_respawn_max_backoff_seconds: float = 30.0
    supervisor_healthy_uptime_reset_seconds: int = 60
    # 用户模块代码审核智能体（方案七，用 AI 防 AI）。review_model 为空时复用创建
    # generation 的模型；显式配置后可改用独立审核模型，降低同模型盲区。
    review_enabled: bool = True
    # enabled 且 required 时，审核缺失、跳过或执行失败都会阻止批准发布。
    review_required: bool = True
    review_model: str = ""
    review_vendor_id: int = 0
    review_model_id: int = 0
    review_temperature: float = 0.1
    review_timeout_seconds: int = 120
    review_max_code_chars: int = 60000
    # 审核只输出结构化风险报告，限制输出规模以控制费用和线程占用。
    review_max_output_tokens: int = 4096
    # 修改审核 prompt、schema 或判定逻辑时必须递增；缓存与发布门都绑定此版本。
    # v3：checklist 新增第 10 项（secret_names 与用途一致性，声明即授权）。
    review_policy_version: str = "user-module-security-review/v3"
    # 跨 Web Worker 的全局审核并发上限；同一 generation 另有单航班文件锁。
    review_max_concurrency: int = 2
    # 外层挂钟上限略大于底层 HTTP deadline，超时后底层线程仍持锁至真实退出。
    review_operation_timeout_seconds: int = 130
    # 接口模块生成弹窗默认推荐的 LLM（vendor 名为 deepseek）。
    generation_preferred_model: str = "deepseek-v4-flash"
    generation_preferred_vendor: str = "deepseek"
    # 接口模块上传导入的病毒扫描（ClamAV clamd INSTREAM 协议）。
    # 开启后扫描服务不可用时导入失败（fail-closed）；关闭则跳过扫描。
    # 可用环境变量覆盖：ZJT_USER_MODULE_IMPORT_VIRUS_SCAN / _CLAMD_HOST / _CLAMD_PORT。
    import_virus_scan: bool = False
    import_clamd_host: str = "127.0.0.1"
    import_clamd_port: int = 3310
    import_clamd_timeout_seconds: float = 30.0


USER_MODULE_RUNTIME_CONFIG = UserModuleRuntimeConfig()

class VideoResolution:
    """视频分辨率标准值与各驱动参数值映射

    标准值（value / label / power_modifiers 键 / 校验 / 落库）统一使用大写常量。
    各供应商驱动实际下发的参数值通过 SEEDANCE_DRIVER_VALUES / HAPPY_HORSE_DRIVER_VALUES 转换。
    """
    _CONSTANT_GROUP = True
    _LABELS = {
        'P540': '540P',
        'P480': '480P',
        'P720': '720P',
        'P1080': '1080P',
        'P4K': '4K',
    }

    # 标准值（大写）
    P540 = '540P'
    P480 = '480P'
    P720 = '720P'
    P1080 = '1080P'
    P4K = '4K'

    # 全部标准值（按档位升序）
    ALL = [P540, P480, P720, P1080, P4K]

    # Seedance 火山驱动下发值（小写）
    SEEDANCE_DRIVER_VALUES = {
        P480: '480p',
        P720: '720p',
        P1080: '1080p',
        P4K: '4k',
    }

    # Happy Horse 阿里云驱动下发值（直接等于标准值，仅支持 720P/1080P）
    HAPPY_HORSE_DRIVER_VALUES = {
        P720: P720,
        P1080: P1080,
    }

    # Wan3.0 阿里云驱动下发值（直接等于标准值，支持 480P/720P/1080P）
    WAN3_DRIVER_VALUES = {
        P480: P480,
        P720: P720,
        P1080: P1080,
    }

    HAPPYWAN_DRIVER_VALUES = {
        P480: P480,
        P720: P720,
        P1080: P1080,
    }

    KLING_4_5_PREVIEW_DRIVER_VALUES = {
        P480: '480p',
        P1080: '1080p',
    }

    # Vidu Q3 官方驱动下发值（小写，支持 540P/720P/1080P）
    VIDU_Q3_DRIVER_VALUES = {
        P540: '540p',
        P720: '720p',
        P1080: '1080p',
    }

    # MiniMax H3 RunningHub 驱动下发值（megapixels：480P=0.4, 720P=0.9）
    MINIMAX_H3_DRIVER_VALUES = {
        P480: '0.4',
        P720: '0.9',
    }


HAPPYWAN_SUPPORTED_RATIOS = ['adaptive', '21:9', '16:9', '4:3', '1:1', '3:4', '9:16']
HAPPYWAN_SUPPORTED_DURATIONS = [2, 3, 5, 8, 10, 15, 20, 25, 30, 35, 40, 45]
HAPPYWAN_STANDARD_COMPUTING_POWER = {duration: 17 * duration for duration in HAPPYWAN_SUPPORTED_DURATIONS}
HAPPYWAN_PRIME_COMPUTING_POWER = {duration: 25 * duration for duration in HAPPYWAN_SUPPORTED_DURATIONS}

KLING_4_5_PREVIEW_SUPPORTED_RATIOS = ['adaptive', '21:9', '16:9', '4:3', '1:1', '3:4', '9:16']
KLING_4_5_PREVIEW_SUPPORTED_DURATIONS = list(range(3, 46))
# 官方 1080p 刊例价 1.57 Units/s；按 1 Unit≈0.15 美元、汇率 7.2、
# 1 算力=0.04 元及 1.1 利润系数换算。后台可按实际资源包价格覆盖。
KLING_4_5_PREVIEW_1080P_COMPUTING_POWER = {
    duration: math.ceil(duration * 1.57 * 0.15 * 7.2 / 0.04 * 1.1)
    for duration in KLING_4_5_PREVIEW_SUPPORTED_DURATIONS
}
KLING_4_5_PREVIEW_480P_PRICE_MULTIPLIER = 0.42 / 1.57

class HappyWanTopenrouterConfig:
    """贵州数据宝（TopenRouter）HappyWan 接口协议常量"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'MODEL_STANDARD': 'HappyWan 标准版模型 ID',
        'MODEL_PRIME': 'HappyWan Prime 优速版模型 ID',
        'CREATE_TASK_PATH': '创建视频任务接口路径',
        'TASKS_PATH': '按任务 ID 查询接口路径前缀',
    }
    MODEL_STANDARD = 'happywan'
    MODEL_PRIME = 'happywan-prime'
    CREATE_TASK_PATH = '/api/v1/services/aigc/video-generation/video-synthesis'
    TASKS_PATH = '/api/v1/tasks'
# Seedance 分辨率算力倍率（基价为 720P，其余档位为相对 720P 的价格比）
SEEDANCE_480P_PRICE_MULTIPLIER = 200880 / 432000
SEEDANCE_2_0_1080P_PRICE_MULTIPLIER = (972000 * 31) / (432000 * 28)
SEEDANCE_2_0_4K_PRICE_MULTIPLIER = (3888000 * 16) / (432000 * 28)
SEEDANCE_2_5_1080P_PRICE_MULTIPLIER = 1.78

# Seedance 2.6 / 2.6 Flash 分辨率算力倍率（基价 720P，其余档位为相对 720P 的价格比）
# 口径：每秒 token 量（宽×高×24÷1024）×「含视频输入」单价（元/百万 token）之比
# 2.6：720p 21600 token/s × 42；1080p 48600 × 46；4K 194400 × 19
SEEDANCE_2_6_1080P_PRICE_MULTIPLIER = (48600 * 46) / (21600 * 42)
SEEDANCE_2_6_4K_PRICE_MULTIPLIER = (194400 * 19) / (21600 * 42)
# 2.6 Flash：720p 21600 × 17；480p 9607.5 × 19；1080p 48600 × 15
SEEDANCE_2_6_FLASH_480P_PRICE_MULTIPLIER = (9607.5 * 19) / (21600 * 17)
SEEDANCE_2_6_FLASH_1080P_PRICE_MULTIPLIER = (48600 * 15) / (21600 * 17)

# Seedance 2.6 / 2.6 Flash 720P 按时长算力表（「含视频输入」最大上限口径）
# token = (输入视频时长 + 输出视频时长) × 宽 × 高 × 帧率 ÷ 1024（24fps），输入视频按官方
# 上限 30 秒计（即含视频输入的最高成本档）；1 算力 = 0.04 元。表落在实现方级
# （default_computing_power），便于按实现方在后台热调（网关加价等），故任务级不再写
# computing_power（任务级优先于实现方级，会挡住实现方级热调）。
# 2.6：算力 = ceil((30 + N) × 21600 × 42 ÷ 1e6 ÷ 0.04) = ceil((30 + N) × 22.68)
SEEDANCE_2_6_720P_COMPUTING_POWER = {
    4: 772, 5: 794, 6: 817, 7: 840, 8: 862, 9: 885, 10: 908,
    11: 930, 12: 953, 13: 976, 14: 998, 15: 1021, 16: 1044,
    17: 1066, 18: 1089, 19: 1112, 20: 1134, 21: 1157, 22: 1180,
    23: 1203, 24: 1225, 25: 1248, 26: 1271, 27: 1293, 28: 1316,
    29: 1339, 30: 1361,
}
# 2.6 Flash：算力 = ceil((30 + N) × 21600 × 17 ÷ 1e6 ÷ 0.04) = ceil((30 + N) × 9.18)
SEEDANCE_2_6_FLASH_720P_COMPUTING_POWER = {
    4: 313, 5: 322, 6: 331, 7: 340, 8: 349, 9: 359, 10: 368,
    11: 377, 12: 386, 13: 395, 14: 404, 15: 414, 16: 423,
    17: 432, 18: 441, 19: 450, 20: 459, 21: 469, 22: 478,
    23: 487, 24: 496, 25: 505, 26: 515, 27: 524, 28: 533,
    29: 542, 30: 551,
}

# MiniMax H3 分辨率算力倍率（基价为 720P，480P 约为 720P 的 42%）
MINIMAX_H3_480P_PRICE_MULTIPLIER = 0.42
# MiniMax H3 720P 按时长算力（秒 -> 算力）。仅视频去水印继续使用此历史表
# （去水印为不同功能，成本未重估，维持原价）。
# 仅 4-10 档：H3 webapp 默认实例上 11-15s 段处于显存边界（随机 OOM），
# 营销路由已回退 10s 上限，不放开更高档位（曾试 11-15 外推档，已撤）。
MINIMAX_H3_720P_COMPUTING_POWER = {4: 5, 5: 6, 6: 8, 7: 9, 8: 10, 9: 11, 10: 13}
# MiniMax H3 RunningHub 生视频 720P 算力（首尾帧/加速版/参考生/文生/关键帧参考 5 个实现方共用）。
# 2026-11-09 按实测成本贴本重定价：RH H3 720p 成本 ≈0.113 元/秒（用户实测口径），
# 算力 = ceil(秒×0.113/0.04) = ceil(秒×2.825)，毛利 0~6%；
# 480P 由任务级 0.42 倍率折算（恰为 RH 成本比 0.047/0.113≈0.416）。
# 旧表 720P 4s=5 算力（0.20 元）vs 成本 0.452 元，每单亏 0.25 元——本次修正。
MINIMAX_H3_RUNNINGHUB_720P_COMPUTING_POWER = {4: 12, 5: 15, 6: 17, 7: 20, 8: 23, 9: 26, 10: 29}
# H3 AutoDL.Art 算力（768p 档基准，按高峰价 0.05 元/秒：ceil(时长×0.05/0.04×1.1)）。
# 11-15s 为 2026-11-08 实测开放的档位（15s 成片实测 15.08s ✅，AutoDL 实例无 RunningHub
# webapp 的显存 OOM 问题；单次成功，稳定性待观察）。480p/768p 实际成本比 0.8
# （0.040/0.050 元/秒），与任务级 RunningHub 480P 倍率 0.42 不同，在两个 autodl 实现的
# ImplementationConfig.power_modifiers 里按实现覆盖为 0.8（DB implementation_power 可再覆盖）。
# 空闲时段（00:00-08:00）0.04/0.03 元/秒为利润冗余。
MINIMAX_H3_AUTODL_768P_COMPUTING_POWER = {
    # 2026-11-09 贴本重定价：ceil(秒×0.05/0.04) = ceil(秒×1.25)，毛利 0~4%
    # （原表含 1.1 毛利系数；480P 修饰符 0.8 = 精确成本比 0.040/0.050 不变）
    4: 5, 5: 7, 6: 8, 7: 9, 8: 10, 9: 12, 10: 13,
    11: 14, 12: 15, 13: 17, 14: 18, 15: 19,
}
MINIMAX_H3_AUTODL_480P_PRICE_MULTIPLIER = 0.8
# H3 仙宫云自托管 ComfyUI 算力（4090D 24G ¥1.59/h，2026-11-12 实测 124帧/640×1152 全片
# 313.55s ≈ ¥0.0268/视频秒；720p 档 0.9MP 成本 ~0.032 元/秒，上浮覆盖冷启动/空闲摊销
# → 0.044 元/秒：算力 = ceil(秒×0.044/0.04)。DB implementation_power 可再覆盖。
# 480p 档（0.41MP）成本 ~0.017 元/秒，倍率 0.5 ≈ 0.022 元/秒 收价（毛利 ~25%）。
MINIMAX_H3_XIANGONGYUN_720P_COMPUTING_POWER = {4: 5, 5: 6, 6: 7, 7: 8, 8: 9, 9: 10, 10: 11}
MINIMAX_H3_XIANGONGYUN_480P_PRICE_MULTIPLIER = 0.5
# H3 仙宫云数字人固定镜头算力：按 RunningHub 数字人表（上面）口径平移到自托管成本线
# ——4-15s 档，与 RUNNINGHUB 版数字人同梯度（时长=音频裁剪长度，计费按请求时长）。
# 11-15s 档在 24G 显存上未实测，E2E 验证前收价保守跟随（后台 implementation_power 可覆盖）。
MINIMAX_H3_XIANGONGYUN_DH_COMPUTING_POWER = {
    4: 5, 5: 6, 6: 8, 7: 9, 8: 10, 9: 11, 10: 13,
    11: 14, 12: 16, 13: 17, 14: 18, 15: 20,
}
# H3 数字人按时长算力：4-10 与上表同价；11-15 为显存充裕后恢复的档位
# （2026-10-19 起分段段长 15s，11-15s 单段重新可用），按既有梯度外推。
# 独立成表避免扩档连带放开去水印任务的时长范围。后台 implementation_power 可覆盖。
MINIMAX_H3_DIGITAL_HUMAN_COMPUTING_POWER = {
    4: 5, 5: 6, 6: 8, 7: 9, 8: 10, 9: 11, 10: 13,
    11: 14, 12: 16, 13: 17, 14: 18, 15: 20,
}
# AI 视频高清修复按时长算力：MiniMax H3 梯度（4-15 档，与数字人表同表）
# 的 **2 倍**——高清放大消耗约为 H3 生成的两倍算力。RunningHub 高清放大
# AI App 时长上限 15 秒，ffprobe 探测时长后向上取整到档位计费。
VIDEO_ENHANCE_COMPUTING_POWER = {
    seconds: power * 2 for seconds, power in MINIMAX_H3_DIGITAL_HUMAN_COMPUTING_POWER.items()
}
# 视频人物替换（AutoDL.Art minimax_h3_zm_titim）按时长算力（5-25 档）。
# 2026-11-18 按用户实测调价重定价：autodl 高峰实扣 5s=0.66 元（0.132 元/秒，
# 高于 11-16 页面标价 0.11 元/秒 20%，原表每单亏 ~15%）→ ceil(秒×0.132/0.04)
# = ceil(秒×3.3)，毛利 0~3%；空闲时段（00:00-08:00）为利润冗余。
# 输出仅 768p 一档（竖/横跟随参考视频方向），无 480p 档。
VIDEO_CHARACTER_REPLACE_COMPUTING_POWER = {
    5: 17, 6: 20, 7: 24, 8: 27, 9: 30, 10: 33,
    11: 37, 12: 40, 13: 43, 14: 47, 15: 50,
    16: 53, 17: 57, 18: 60, 19: 63, 20: 66,
    21: 70, 22: 73, 23: 76, 24: 80, 25: 83,
}

# AI 视频高清修复「用户可选参数」schema（配置驱动，前端按此渲染参数表单）。
# 这是参数的唯一事实来源：
# - GET /api/system/task-configs 把它挂在 video_enhance 任务配置的 params_schema 字段透出；
# - /api/video-enhance 的 params 字段按它校验（validate_video_enhance_params，非法即拒绝）；
# - video_enhance_runninghub_v1 驱动按 node_id/field_name 把值映射进 RunningHub 节点。
# 新增参数：只需在下方列表加一项（key/label/type/options/default + node_id/field_name），
# 前端表单、接口校验、驱动映射即自动生效。node 108（模型）与 instanceType 不开放：
# 108 合法值未确认；plus 是 2026-10-28 SeedVR2 爆显存事故后写死的（见驱动文件注释）。
VIDEO_ENHANCE_PARAMS_SCHEMA = [
    {
        "key": "max_resolution",
        "label": "最大输出分辨率",
        "type": "select",
        "options": [
            {"value": "720", "label": "720P"},
            {"value": "1080", "label": "1080P"},
            {"value": "1440", "label": "1440P"},
            {"value": "1920", "label": "1920P"},
        ],
        "default": "1920",
        # 映射到 RunningHub 节点
        "node_id": "112",
        "field_name": "value",
    },
]


# GPT Image 2.6 文生图用户可选参数 schema（配置驱动渲染前端参数表单，机制同
# VIDEO_ENHANCE_PARAMS_SCHEMA）：output_format/quality 由通用站点驱动从
# ai_tool.extra_config 读取并透传上游（gif/svg 为 2.6 系列独有能力，
# 故 schema 只挂在 2.6 的 sunburst / flare 两个任务类型上）。
GPT_IMAGE_2_6_PARAMS_SCHEMA = [
    {
        "key": "output_format",
        "label": "输出格式",
        "type": "select",
        "options": [
            {"value": "png", "label": "PNG"},
            {"value": "jpeg", "label": "JPEG"},
            {"value": "webp", "label": "WebP"},
            {"value": "gif", "label": "GIF 动图"},
            {"value": "svg", "label": "SVG 矢量"},
        ],
        "default": "png",
    },
    {
        "key": "quality",
        "label": "画质",
        "type": "select",
        "options": [
            {"value": "auto", "label": "自动"},
            {"value": "low", "label": "低（最快）"},
            {"value": "medium", "label": "中"},
            {"value": "high", "label": "高"},
            {"value": "xhigh", "label": "超高"},
            {"value": "max", "label": "最高"},
        ],
        "default": "auto",
    },
    {
        # 仅在 output_format=gif 时由驱动透传（frame_count，int）。
        # 实测 openlux 帧表模板受限（1K/1024 帧格）：9 帧→3072x3072 超像素预算，
        # 4/6 帧→4096x2048 超长边（>3840），仅 2 帧稳定可用（任务 158/159/160 实测）
        "key": "frame_count",
        "label": "GIF 帧数（仅 GIF 生效）",
        "type": "select",
        "options": [
            {"value": "2", "label": "2 帧（推荐）"},
            {"value": "4", "label": "4 帧（可能触发帧表尺寸限制）"},
            {"value": "6", "label": "6 帧（可能触发帧表尺寸限制）"},
            {"value": "9", "label": "9 帧（1K 下帧表超像素预算）"},
        ],
        "default": "2",
    },
]


def validate_video_enhance_params(raw_params: Dict[str, Any]) -> Dict[str, str]:
    """按 VIDEO_ENHANCE_PARAMS_SCHEMA 校验接口透传的用户参数（非法即拒绝）。

    Args:
        raw_params: 接口解析 params JSON 后的对象

    Raises:
        ValueError: 参数名不在 schema 中，或值不在 options 白名单中

    Returns:
        校验通过的 {key: str(value)}；只含实际提交的合法项，不补默认值
        （缺省回落 schema default 由驱动侧完成，库数据保持干净）
    """
    if not isinstance(raw_params, dict):
        raise ValueError('params 必须是 JSON 对象，如 {"max_resolution":"1080"}')
    schema_by_key = {item["key"]: item for item in VIDEO_ENHANCE_PARAMS_SCHEMA}
    validated: Dict[str, str] = {}
    for key, value in raw_params.items():
        item = schema_by_key.get(key)
        if item is None:
            allowed_keys = sorted(schema_by_key)
            raise ValueError(f"不支持的参数: {key}（可选: {allowed_keys}）")
        allowed = [opt["value"] for opt in item.get("options", [])]
        if value not in allowed:
            raise ValueError(f"参数 {key} 的值不合法: {value}（可选: {allowed}）")
        validated[key] = str(value)
    return validated

# Seedance 2.0 Fast / Mini 仅支持 480P / 720P（不支持 1080P）
SEEDANCE_FAST_MINI_VIDEO_RESOLUTIONS = [
    {'value': VideoResolution.P480, 'label': VideoResolution.P480},
    {'value': VideoResolution.P720, 'label': VideoResolution.P720},
]

# Seedance 2.0 标准版支持 480P / 720P / 1080P / 4K
SEEDANCE_2_0_VIDEO_RESOLUTIONS = [
    {'value': VideoResolution.P480, 'label': VideoResolution.P480},
    {'value': VideoResolution.P720, 'label': VideoResolution.P720},
    {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
    {'value': VideoResolution.P4K, 'label': VideoResolution.P4K},
]

# Seedance 2.5 支持 480P / 720P / 1080P（不支持 4K）
SEEDANCE_2_5_VIDEO_RESOLUTIONS = [
    {'value': VideoResolution.P480, 'label': VideoResolution.P480},
    {'value': VideoResolution.P720, 'label': VideoResolution.P720},
    {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
]

# Seedance 2.6 支持 720P / 1080P / 4K（官方不支持 480P）
SEEDANCE_2_6_VIDEO_RESOLUTIONS = [
    {'value': VideoResolution.P720, 'label': VideoResolution.P720},
    {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
    {'value': VideoResolution.P4K, 'label': VideoResolution.P4K},
]

# Seedance 2.6 Flash 火山直连支持 480P / 720P / 1080P（不支持 4K）
SEEDANCE_2_6_FLASH_VIDEO_RESOLUTIONS = [
    {'value': VideoResolution.P480, 'label': VideoResolution.P480},
    {'value': VideoResolution.P720, 'label': VideoResolution.P720},
    {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
]

# Seedance 2.6 Flash TopenRouter（数据宝）网关：接口文档仅列 720p / 1080p，按文档收窄档位
SEEDANCE_2_6_FLASH_TOPENROUTER_VIDEO_RESOLUTIONS = [
    {'value': VideoResolution.P720, 'label': VideoResolution.P720},
    {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
]


class TaskCategory:
    """任务分类"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'IMAGE_EDIT': '图片编辑',
        'TEXT_TO_VIDEO': '文生视频',
        'IMAGE_TO_VIDEO': '图生视频',
        'TEXT_TO_IMAGE': '文生图',
        'VISUAL_ENHANCE': '视觉增强',
        'VIDEO_EDIT': '视频编辑',
        'AUDIO': '音频',
        'DIGITAL_HUMAN': '数字人',
        'OTHER': '其他',
    }
    IMAGE_EDIT = 'image_edit'
    TEXT_TO_VIDEO = 'text_to_video'
    IMAGE_TO_VIDEO = 'image_to_video'
    TEXT_TO_IMAGE = 'text_to_image'
    VISUAL_ENHANCE = 'visual_enhance'
    VIDEO_EDIT = 'video_edit'
    AUDIO = 'audio'
    DIGITAL_HUMAN = 'digital_human'
    OTHER = 'other'


class ImageMode:
    """图片输入模式（图生视频）"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'FIRST_LAST_FRAME': '首尾帧模式',
        'MULTI_REFERENCE': '多参考图模式',
        'FIRST_LAST_WITH_REF': '首尾帧+参考图模式',
        'AUTO': '智能适配（由智能体按用户意图与素材自动判定）',
    }
    FIRST_LAST_FRAME = 'first_last_frame'
    MULTI_REFERENCE = 'multi_reference'
    FIRST_LAST_WITH_REF = 'first_last_with_ref'
    # 智能适配：营销智能体模式下的"未指定"语义。不是可落库的具体模式，
    # 不进 ALL_MODES；仅在工具入口层归一化为具体值后提交。
    AUTO = 'auto'

    ALL_MODES = [FIRST_LAST_FRAME, MULTI_REFERENCE, FIRST_LAST_WITH_REF]


# 注意：以下四个常量类虽然都与"驱动"相关，但层级不同，请勿混用：
# - TaskProvider: 高层供应商分类（duomi/runninghub/vidu/volcengine/local/zjt），
#   用于 UnifiedTaskConfig.provider 字段，决定任务属于哪个供应商平台
# - DriverKey: 业务层驱动名称（如 'kling_image_to_video'、'gemini_image_edit'），
#   用于 implementation_power 表的 driver_key 列，是任务类型到实现方的桥梁
# - DriverImplementation: 实际 Python 驱动类的标识字符串（如 'kling_duomi_v1'、'gemini_image_preview_site0_v1'），
#   用于 VideoDriverFactory 注册和实例化具体的驱动类
# - DriverImplementationId: 每个 DriverImplementation 在数据库中的数字 ID（如 kling_duomi_v1=2），
#   用于数据库存储和前端传输，比字符串更高效
#
# 层级关系：TaskProvider (1) → DriverKey (N) → DriverImplementation (N) → DriverImplementationId (1:1)

class TaskProvider:
    """任务供应商（高层分类，决定任务属于哪个平台）"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'DUOMI': '多米供应商',
        'RUNNINGHUB': 'RunningHub 供应商',
        'VIDU': 'Vidu 官方',
        'KLING_OFFICIAL': '可灵官方',
        'VOLCENGINE': '火山引擎',
        'LOCAL': '本地处理',
        'ZJT': 'ZJT API',
        'AUTODL': 'AutoDL.Art 供应商',
        'CHENYU': '晨羽智云供应商',
        'XIANGONGYUN': '仙宫云供应商',
        'COMPSHARE': '优云智算供应商',
        'AUTODL_PRO': 'AutoDL Pro 供应商',
        'YIJIANTONG': '智剧一键通供应商',
    }
    DUOMI = 'duomi'
    RUNNINGHUB = 'runninghub'
    VIDU = 'vidu'
    KLING_OFFICIAL = 'kling_official'
    VOLCENGINE = 'volcengine'
    LOCAL = 'local'
    ZJT = 'zjt'
    AUTODL = 'autodl'
    CHENYU = 'chenyu'
    XIANGONGYUN = 'xiangongyun'
    COMPSHARE = 'compshare'
    AUTODL_PRO = 'autodl_pro'
    YIJIANTONG = 'yijiantong'


class SceneVideoType:
    """分镜视频类型（分镜的呈现形式）"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'IMAGE': '图片分镜',
        'VIDEO': '视频分镜',
        'DIGITAL_HUMAN': '数字人分镜',
    }
    IMAGE = 'image'                  # 静态图片分镜（仅首帧，不生成视频）
    VIDEO = 'video'                  # AI 视频分镜（首帧 → 图生视频）
    DIGITAL_HUMAN = 'digital_human'  # 数字人分镜（人物形象图 + 配音 → 数字人视频）
    ALL_TYPES = [IMAGE, VIDEO, DIGITAL_HUMAN]


# ============ 异步任务实现 ID 常量 ============
class AsyncTaskImplementationId:
    """异步任务实现ID"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'UNKNOWN': '未知',
        'RUNNINGHUB_AUDIO': 'RunningHub 音频生成',
        'RUNNINGHUB_FACE_MASK': 'RunningHub 人脸遮盖视频生成',
        'RUNNINGHUB_IMAGE_FACE_MASK': 'RunningHub 人脸遮盖图片生成',
        'VOXCPM_AUDIO': 'VoxCPM2 自托管音频生成',
    }
    UNKNOWN = 0
    RUNNINGHUB_AUDIO = 1
    RUNNINGHUB_FACE_MASK = 2
    RUNNINGHUB_IMAGE_FACE_MASK = 3
    VOXCPM_AUDIO = 4


@dataclass
class AsyncTaskConfig:
    """异步任务配置类"""
    impl_id: int                      # 实现 ID
    name: str                         # 名称
    need_runninghub_slot: bool = False  # 是否需要 RunningHub 槽位
    slot_task_type: int = 0           # 槽位 task_type（对应 runninghub_slots.task_type）
    max_attempts: int = 60            # 轮询最大尝试次数（约 10s/次，60 次 ≈ 10 分钟）


# 异步任务配置表
ASYNC_TASK_CONFIGS: Dict[int, AsyncTaskConfig] = {
    AsyncTaskImplementationId.UNKNOWN: AsyncTaskConfig(
        impl_id=0, name="未知", need_runninghub_slot=False
    ),
    AsyncTaskImplementationId.RUNNINGHUB_AUDIO: AsyncTaskConfig(
        impl_id=1, name="RunningHub音频", need_runninghub_slot=True, slot_task_type=1
    ),
    AsyncTaskImplementationId.RUNNINGHUB_FACE_MASK: AsyncTaskConfig(
        impl_id=2, name="RunningHub人脸遮盖", need_runninghub_slot=True, slot_task_type=2,
        # 人脸遮盖工作流为逐帧检测，RH 侧实测耗时可超 10 分钟，放宽到约 20 分钟
        max_attempts=120
    ),
    AsyncTaskImplementationId.RUNNINGHUB_IMAGE_FACE_MASK: AsyncTaskConfig(
        impl_id=3, name="RunningHub图片人脸遮盖", need_runninghub_slot=True, slot_task_type=3
    ),
    # 自托管 VoxCPM2：不占 RunningHub 槽位、不进 key pool，提交阶段直接生成并落盘
    AsyncTaskImplementationId.VOXCPM_AUDIO: AsyncTaskConfig(
        impl_id=AsyncTaskImplementationId.VOXCPM_AUDIO,
        name="VoxCPM2音频",
        need_runninghub_slot=False,
    ),
}


def get_async_task_config(impl_id: int) -> AsyncTaskConfig:
    """获取异步任务配置"""
    return ASYNC_TASK_CONFIGS.get(impl_id, ASYNC_TASK_CONFIGS[AsyncTaskImplementationId.UNKNOWN])

@dataclass
class PowerModifier:
    """
    算力修饰符 - 根据额外属性（如 image_mode、resolution）动态调整算力

    算力计算公式: final_power = base_power(duration) × modifier1 × modifier2 × ...

    Attributes:
        attribute: 属性名，如 'image_mode', 'resolution'
        values: 属性值 -> 乘数映射，如 {'first_last_with_tail': 1.66, 'first_last_frame': 1.0}
        default: 未匹配时的默认乘数
    """
    attribute: str
    values: Dict[str, float]
    default: float = 1.0


# GPT Image 2.6（sunburst / flare）算力修饰符表，两个任务类型共用。
# 基准不在任务级（computing_power=0），按实现方下沉：通用站点 7（1K PNG 默认品质，
# 多米 2（渠道定价，见 ALL_IMPLEMENTATIONS 的 GPT Image 2.6 节）。
# 定价依据 2026-11-20 openlux 网关消费导出（consumption_export_by_key_20261120）实测：
# - 上游按输出 token 计费，约 $1.766e-5/token（模型倍率 2.5 × 补全倍率 6.0 × 分组倍率
#   0.59 ÷ 50 万额度/美元）；算力成本 = 美元 × 汇率 7.2 ÷ 0.04 元/算力 = 美元 × 180。
# - 实测样本（1K 档）：PNG 1024² 默认品质 1756 token = $0.031（成本 5.6 算力）；
#   GIF 2 帧 auto 2561 token = $0.045（8.2）；GIF 2 帧默认品质 5617 token = $0.099
#   （17.9）；GIF 6 帧 max 10241~22466 token = $0.181~0.397（32.6~71.4）。
# - 站点基准 7（成本 5.6，毛利 ~25%）；各档定价均 ≥ 实测成本（GIF 按最差样本），
#   任意维度递增无倒挂。2K/4K 暂无实测，按像素量（4×/8×）估算成本并取整
#   （2K medium 成本约 12.7、4K 约 20~26 算力）。
# 注意：quality 维度仅对通用站点实现方生效（多米不透传 quality，见
# utils/computing_power.build_image_task_billing_context）；GIF 帧格被驱动收敛
# ≤928，上游成本与 1K/2K/4K 档位无关，故 GIF 不计 resolution/quality 维度。
GPT_IMAGE_2_6_POWER_MODIFIERS = [
    # 分辨率（静态图）：像素量 2K≈4×1K、4K≈8×1K，无实测按成本估算取 2.0/4.0。
    # 键同时提供大小写两种写法：提交链路（build_image_task_billing_context）
    # 统一小写，退费回退链路原样透传 ai_tools.image_size（宫格链路落库大写 "2K"/"4K"）。
    PowerModifier(
        attribute='resolution',
        values={'1k': 1.0, '1K': 1.0, '2k': 2.0, '2K': 2.0, '4k': 4.0, '4K': 4.0},
        default=1.0,
    ),
    # 画质：按实测/估算 token 量排序（低 < 中 < 自动 < 高 < 超高 < 最高），
    # 倍率 × 基准 7 后各档均不低于对应成本（medium 5.6 / auto 8.2 / max 32.6）
    PowerModifier(
        attribute='quality',
        values={'low': 0.5, 'medium': 1.0, 'auto': 1.5, 'high': 2.0, 'xhigh': 3.5, 'max': 6.0},
        default=1.0,
    ),
    # 输出格式：GIF 动图附加系数（帧间一致性开销，叠加帧数维度）
    PowerModifier(
        attribute='output_format',
        values={'gif': 1.5},
        default=1.0,
    ),
    # GIF 帧数：上游按帧倍增 token。按实测最差样本定价：2 帧成本最高 17.9 算力、
    # 6 帧最高 71.4 算力（21/74 覆盖）；4/9 帧无实测，按帧数插值取整。
    # default=1.0：修饰符对所有任务生效，静态图（无帧数上下文）必须不吃帧数钱；
    # GIF 缺省帧数由 build_image_task_billing_context 显式补 "2"。
    PowerModifier(
        attribute='frame_count',
        values={'2': 2.0, '4': 4.5, '6': 7.0, '9': 10.0},
        default=1.0,
    ),
]


@dataclass
class ImplementationConfig:
    """
    实现方配置类 - 定义具体的实现方及其算力配置

    Attributes:
        name: 实现方名称（如 gemini_duomi_v1）
        display_name: 显示名称（如 "多米"）
        driver_class: 驱动类名
        default_computing_power: 默认算力（代码级后备值）
        enabled: 是否启用
        description: 描述
        driver_params: 驱动实例化参数（如 {'site_id': 'site_1'}）
        sort_order: 默认排序顺序（代码级后备值）
        site_number: 聚合站点编号（仅聚合站点有值，非聚合站点为 None）
        sync_mode: 是否为同步模式（同步API会阻塞，需要独立进程池处理）
        provider: 实现方供应商（TaskProvider 常量；None=继承所属任务类型的 provider）
    """
    name: str
    display_name: str
    driver_class: str
    default_computing_power: Union[int, Dict[int, int]] = 0
    enabled: bool = True
    description: str = ""
    driver_params: Dict[str, Any] = field(default_factory=dict)
    sort_order: float = 999999.0  # 默认排序到最后
    site_number: Optional[int] = None  # 仅聚合站点有值
    sync_mode: bool = False  # 是否为同步模式
    # 实现方供应商（TaskProvider 常量）。None = 继承所属任务类型的 provider（历史默认：
    # 实现方与任务类型同供应商）。跨供应商挂载的实现方必须显式标注（如 H3 任务类型下的
    # AutoDL 实现方标 autodl），供运行时供应商判定使用（见 is_runninghub_implementation）
    provider: Optional[str] = None
    required_config_keys: List[str] = field(default_factory=list)  # 依赖的动态配置键，全部存在且有值时才算配置完整；单项内可用 `|` 声明备选键（任一有值即通过，用于独立密钥+兼容回落）
    supported_video_resolutions: List[Dict[str, Any]] = field(default_factory=list)  # 视频分辨率选项
    default_video_resolution: str = ''  # 默认视频分辨率 value
    # 实现方级时长档位（空 = 跟随任务级 supported_durations）。
    # 用于同一任务下不同实现方支持时长不同的场景：如 H3 AutoDL 支持 1-15s、
    # RunningHub 因 webapp 11-15s 显存 OOM 风险仅 4-10s。get_frontend_config 会把
    # 偏好实现的档位替换进任务级 supported_durations，前端时长选项自动适配。
    supported_durations: List[int] = field(default_factory=list)
    # 实现方级算力修饰符（代码级默认，如 autodl 480P 成本比 0.8 不同于任务级 RunningHub 0.42）。
    # 生效顺序：任务级 power_modifiers → 实现级（此处）→ DB 覆盖（同 attribute 的 key 逐级覆盖）。
    power_modifiers: List["PowerModifier"] = field(default_factory=list)

    def get_computing_power(self, duration: Optional[int] = None, driver_key: Optional[str] = None, context: Optional[Dict[str, Any]] = None) -> int:
        """
        获取算力（优先数据库配置，其次代码默认值）

        Args:
            duration: 时长（秒），用于按时长计费的实现方
            driver_key: DriverKey，用于从数据库读取实现方算力配置
            context: 额外上下文参数（预留，用于修饰符计算）

        Returns:
            算力值
        """
        # 尝试从数据库读取（支持管理员热更新）
        try:
            from model.implementation_power import ImplementationPowerModel
            if driver_key:
                db_powers = ImplementationPowerModel.get_all_powers_for_implementation(self.name, driver_key)
                if db_powers:
                    if duration is not None and duration in db_powers:
                        return db_powers[duration]
                    if None in db_powers:
                        return db_powers[None]
                    if db_powers:
                        return list(db_powers.values())[0]
            else:
                # 兼容旧调用：未传 driver_key 时按原来的行为
                db_power = ImplementationPowerModel.get_power(self.name, duration)
                if db_power is not None:
                    return db_power
        except ImportError:
            pass
        except Exception:
            pass

        # 回退到代码默认值
        if isinstance(self.default_computing_power, dict):
            if duration and duration in self.default_computing_power:
                return self.default_computing_power[duration]
            return list(self.default_computing_power.values())[0] if self.default_computing_power else 0
        return self.default_computing_power

    def resolve_enabled(self, db_enabled: Optional[bool] = None) -> bool:
        """
        计算有效启用状态（与 is_enabled 同口径，供已持有数据库配置的调用方复用，不必再查库）

        优先级：代码 enabled=False 为硬禁用（不可被数据库覆盖）
        代码 enabled=True 时取数据库值；数据库没有值（无配置行或 enabled 为 NULL）则默认启用

        Args:
            db_enabled: 数据库 implementation_power_config.enabled，没有则为 None

        Returns:
            True 如果启用，False 如果禁用
        """
        if not self.enabled:
            return False
        return True if db_enabled is None else bool(db_enabled)

    def is_enabled(self, driver_key: Optional[str] = None) -> bool:
        """
        检查实现方是否启用

        优先级：代码 enabled=False 为硬禁用（不可被数据库覆盖）
        代码 enabled=True 时，再从数据库读取启用状态

        Args:
            driver_key: 业务驱动名称，用于数据库查询。如果不传则回退到代码默认值

        Returns:
            True 如果启用，False 如果禁用
        """
        # 代码级硬禁用：enabled=False 时强制禁止，不可被数据库覆盖
        if not self.enabled:
            return False

        if driver_key:
            try:
                from model.implementation_power import ImplementationPowerModel
                return self.resolve_enabled(ImplementationPowerModel.is_enabled(self.name, driver_key))
            except ImportError:
                pass
            except Exception:
                pass
        return self.resolve_enabled()

    def get_display_name(self) -> str:
        """
        获取显示名称（优先数据库配置，其次代码默认值）

        Returns:
            显示名称
        """
        try:
            from model.implementation_power import ImplementationPowerModel
            config = ImplementationPowerModel.get_config(self.name)
            if config and config.get('display_name'):
                return config['display_name']
        except ImportError:
            pass
        except Exception:
            pass
        # 回退到代码默认值
        return self.display_name

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典格式"""
        return {
            'name': self.name,
            'display_name': self.display_name,
            'default_computing_power': self.default_computing_power,
            'enabled': self.enabled,
            'description': self.description,
            'driver_params': self.driver_params,
            'sync_mode': self.sync_mode,
            'supported_video_resolutions': self.supported_video_resolutions,
            'default_video_resolution': self.default_video_resolution,
        }


@dataclass
class UnifiedTaskConfig:
    """
    统一任务配置类 - 整合所有任务相关配置

    Attributes:
        id: 任务类型ID（数据库中的 type 字段）
        key: 唯一标识符，用于代码引用（如 sora2_image_to_video）
        name: 任务条目名称（兼容历史接口，新界面不应直接使用）
        model_name: 统一的用户可见模型名，不包含任务 ID、供应商或“文生图/图片编辑”等能力后缀
        variant_label: 同一模型在同一能力下有多个任务条目时的区分标签（如“首帧”“多参考”）
        legacy_names: 历史名称别名，仅用于兼容旧请求/快照的名称反查
        category: 主分类，使用 TaskCategory 常量
        categories: 额外分类列表（可选），任务可同时属于多个分类
        provider: 供应商，使用 TaskProvider 常量
        driver_name: 业务驱动名称（用于 VIDEO_DRIVER_MAPPING）
        implementation: 默认实现驱动类名（用于 DRIVER_IMPLEMENTATION_MAPPING）
        implementations: 可选实现方列表（用户可选择），如果为空则只使用默认实现
        computing_power: 算力消耗覆盖值（优先使用），整数或按时长的字典。如果不设置则从实现方配置读取
        supported_ratios: 支持的比例列表
        supported_sizes: 支持的尺寸列表（图片类任务）
        supported_durations: 支持的时长列表（视频类任务）
        default_ratio: 默认比例
        default_size: 默认尺寸
        default_duration: 默认时长
        enabled: 是否启用
        sort_order: 排序顺序（用于前端展示）
        supports_grid_merge: 是否支持宫格合并生成视频（将多个分镜合并为一个视频）
    """
    id: int
    key: str
    name: str
    category: str
    # ⚠️ 任务类型 provider 描述「原生/默认供应商」，仅用于展示分组与统计分类；
    # 运行时供应商专属逻辑（RunningHub 密钥池注入/槽位占用/熔断上报）必须按实现方级
    # provider 判定（见 is_runninghub_task），禁止用任务类型 provider 判定——同一任务
    # 类型可挂多供应商实现方（事故 ai_tools 13439/13440：AutoDL 实现方挂在 RunningHub
    # 任务类型下，提交前被误注入 RunningHub 池密钥导致上游 401）。
    provider: str
    model_name: str = ''  # 纯模型名；绑定页和新接口优先使用
    variant_label: str = ''  # 仅区分同能力下的同名任务条目
    legacy_names: List[str] = field(default_factory=list)  # 兼容旧的用户可见名称
    legacy_keys: List[str] = field(default_factory=list)  # 兼容旧 key / short_key，供工作流重载
    driver_name: Optional[str] = None
    implementation: Optional[str] = None  # 默认实现方
    implementations: List[str] = field(default_factory=list)  # 可选实现方列表，注意，如果不配置，无法支持多实现方切换
    computing_power: Union[int, Dict[int, int]] = 0  # 算力覆盖值（优先使用）
    supported_ratios: List[str] = field(default_factory=lambda: ['9:16', '16:9'])
    supported_sizes: List[str] = field(default_factory=list)
    supported_durations: List[int] = field(default_factory=list)
    default_ratio: str = '9:16'
    default_size: Optional[str] = None
    default_duration: Optional[int] = None
    enabled: bool = True
    # sort_order 设计：使用间隔编号（10, 11, 12...），便于在中间插入新任务而不用全部重排
    # 范围：10-99 为内置任务，1000+ 为高级/特殊任务，3000+ 为营销任务，4000+ 为剧本创作任务
    sort_order: int = 0
    categories: List[str] = field(default_factory=list)  # 额外分类列表
    supported_image_modes: List[str] = field(default_factory=lambda: ['first_last_frame'])  # 支持的图片模式（图生视频任务）
    default_image_mode: str = 'first_last_frame'  # 默认图片模式
    short_key: str = ''  # 前端使用的短标识符（如 'wan22'），必须全局唯一
    supports_grid_merge: bool = False  # 是否支持宫格合并生成视频
    supports_grid_image: bool = False  # 是否支持宫格生图（一次生成多张图片）
    supports_last_frame: bool = True  # 是否支持尾帧（某些模型虽然支持首尾帧模式，但只使用首帧，忽略尾帧）
    # hidden=True 的任务：前端模型选择器 / 用户偏好槽位不显示，
    # 但直接生成 API 在请求显式传入 task_id 时仍可调用（如多角度内部模型）。
    # 常见用途：功能下线但保留配置常量、仅内部使用、测试任务。
    # 注意：disabled 与 hidden 不同，disabled 会拒绝一切新任务与重试。
    hidden: bool = False
    power_modifiers: List[PowerModifier] = field(default_factory=list)  # 算力修饰符列表
    supports_ref_audio_video: bool = False  # 是否支持参考音频和视频
    max_multi_ref_images: int = 5  # 多参考图模式最大图片数量
    # 是否支持角色音色参考输入：参考生视频时自动把角色默认音色（克隆源音频）
    # 作为参考音频下发，并在提示词追加音色说明，让视频模型保持角色同音色。
    # 不支持的模型（grok/kling 等）完全不注入音频与说明文字。
    supports_voice_input: bool = False

    # 用户可选参数 schema（配置驱动渲染前端参数表单），见 VIDEO_ENHANCE_PARAMS_SCHEMA /
    # GPT_IMAGE_2_6_PARAMS_SCHEMA。
    # 非空时在 to_frontend_dict 中作为 params_schema 透出，接口/驱动按此校验与映射。
    params_schema: List[Dict[str, Any]] = field(default_factory=list)

    def get_model_name(self) -> str:
        """获取统一的用户可见模型名。

        ``name`` 仍作为历史兼容字段；未迁移的内部/测试任务
        回退到 ``name``，避免破坏存量扩展。
        """
        return (self.model_name or self.name or '').strip()

    def get_model_display_name(self, include_variant: bool = False) -> str:
        """获取界面显示名；只在需要消除同名歧义时附加变体。"""
        model_name = self.get_model_name()
        if include_variant and self.variant_label:
            return f"{model_name} · {self.variant_label}"
        return model_name

    def matches_identifier(self, value: Any) -> bool:
        """兼容 key/新模型名/历史名的反查，不把显示名当唯一主键。"""
        candidate = str(value or '').strip()
        if not candidate:
            return False
        aliases = {
            str(self.id),
            self.key,
            self.short_key,
            self.name,
            self.get_model_name(),
            *(self.legacy_names or []),
            *(self.legacy_keys or []),
        }
        return candidate in {str(alias).strip() for alias in aliases if alias not in (None, '')}

    def get_computing_power(self, duration: Optional[int] = None, implementation: Optional[str] = None, context: Optional[Dict[str, Any]] = None) -> int:
        """
        获取算力消耗

        优先使用任务配置中的 computing_power，如果没有设置（或为0）则从实现方配置读取。
        先累积所有修饰符乘数，再进行一次向上取整（ceiling）。

        Args:
            duration: 时长（秒），用于按时长计费的任务
            implementation: 实现方名称，用于从实现方配置读取算力
            context: 额外上下文参数，用于修饰符计算（如 {'image_mode': 'first_last_with_tail'}）

        Returns:
            算力消耗值（整数）
        """
        import math

        # 优先使用任务配置中的算力覆盖值
        if self.computing_power:
            if isinstance(self.computing_power, dict):
                if duration and duration in self.computing_power:
                    base_power = self.computing_power[duration]
                else:
                    base_power = list(self.computing_power.values())[0] if self.computing_power else 0
            else:
                base_power = self.computing_power
        else:
            # 回退到实现方配置
            if not implementation:
                implementation = self.implementation

            impl_config = (
                UnifiedConfigRegistry.get_implementation(implementation)
                if implementation
                else None
            )
            if impl_config is None:
                # 占位 implementation（如 qwen_image_edit_pending）未注册时，
                # 改用已绑定的第一个真实实现方（用户模块等）。
                for name in self.implementations or []:
                    candidate = UnifiedConfigRegistry.get_implementation(name)
                    if candidate is not None:
                        implementation = name
                        impl_config = candidate
                        break
            if not impl_config:
                return 0

            base_power = impl_config.get_computing_power(duration, self.driver_name)

        # 应用修饰符：任务默认 × 该供应商 DB 覆盖（累积乘数，最后一次向上取整）
        effective_modifiers = self.effective_power_modifiers(implementation)
        if context and effective_modifiers:
            multiplier = 1.0
            for modifier in effective_modifiers:
                attr_value = context.get(modifier.attribute)
                matched = None
                if attr_value:
                    if attr_value in modifier.values:
                        matched = modifier.values[attr_value]
                    elif isinstance(attr_value, str):
                        # 大小写不敏感兜底：实现方 manifest 声明的档位写法
                        # （如 480p）与任务修饰符键（如 480P）语义相同，
                        # 精确匹配未命中时按小写归并，避免错走 default 倍率
                        folded = attr_value.lower()
                        for key, value in modifier.values.items():
                            if isinstance(key, str) and key.lower() == folded:
                                matched = value
                                break
                multiplier *= matched if matched is not None else modifier.default
            base_power = math.ceil(base_power * multiplier)

        return int(base_power)

    def effective_power_modifiers(self, implementation: Optional[str] = None) -> List["PowerModifier"]:
        """任务级 power_modifiers 与实现方（代码级 + DB 覆盖）合并，后一级同 attribute 的 key 覆盖前一级。"""
        merged: Dict[str, PowerModifier] = {}
        for modifier in self.power_modifiers or []:
            merged[modifier.attribute] = PowerModifier(
                attribute=modifier.attribute,
                values=dict(modifier.values or {}),
                default=float(modifier.default),
            )
        if not implementation or not self.driver_name:
            return list(merged.values())
        # 实现方级代码默认（ImplementationConfig.power_modifiers）：
        # 同 attribute 的 key 覆盖任务级取值（如 autodl 480P=0.8 覆盖任务级 RunningHub 0.42）
        impl_config = UnifiedConfigRegistry.get_implementation(implementation)
        for modifier in getattr(impl_config, "power_modifiers", None) or []:
            existing = merged.get(modifier.attribute)
            if existing is None:
                merged[modifier.attribute] = PowerModifier(
                    attribute=modifier.attribute,
                    values=dict(modifier.values or {}),
                    default=float(modifier.default),
                )
            else:
                existing.values.update(dict(modifier.values or {}))
        try:
            from model.implementation_power import ImplementationPowerModel

            db_modifiers = ImplementationPowerModel.get_modifiers(implementation, self.driver_name) or {}
        except Exception:
            db_modifiers = {}
        for attribute, spec in db_modifiers.items():
            if not isinstance(spec, dict):
                continue
            values: Dict[str, float] = {}
            default = None
            for key, raw in spec.items():
                if key == "_default":
                    try:
                        default = float(raw)
                    except (TypeError, ValueError):
                        default = 1.0
                    continue
                try:
                    values[str(key)] = float(raw)
                except (TypeError, ValueError):
                    continue
            existing = merged.get(attribute)
            if existing is None:
                merged[attribute] = PowerModifier(
                    attribute=str(attribute),
                    values=values,
                    default=1.0 if default is None else default,
                )
            else:
                existing.values.update(values)
                if default is not None:
                    existing.default = default
        return list(merged.values())
    
    def to_frontend_dict(self) -> Dict[str, Any]:
        """
        转换为前端需要的格式
        """
        all_categories = [self.category] + self.categories
        implementations_info = self._get_implementations_info()
        if not implementations_info and self.implementation:
            # 运行时实现方全部被过滤（驱动未注册 / 依赖配置键缺失）时，前端拿到空
            # 列表会导致分辨率档位等能力选项整体消失（独立图生视频页/画布节点直接
            # 隐藏分辨率下拉）。回落到默认实现方的静态能力声明并标记
            # runtime_unavailable——「能力展示」不随运行时可用性丢失，可用性由
            # 驱动解析阶段（resolve_implementation_for_user）负责拦截。
            impl_cfg = UnifiedConfigRegistry.get_implementation(self.implementation)
            if impl_cfg is not None:
                static_params = getattr(impl_cfg, "driver_params", None)
                implementations_info = [{
                    'name': self.implementation,
                    'display_name': impl_cfg.get_display_name(),
                    'computing_power': impl_cfg.default_computing_power,
                    'description': impl_cfg.description,
                    'is_default': True,
                    'sort_order': impl_cfg.sort_order,
                    'supported_video_resolutions': impl_cfg.supported_video_resolutions,
                    'default_video_resolution': impl_cfg.default_video_resolution,
                    'supported_durations': list(impl_cfg.supported_durations or self.supported_durations or []),
                    'operation': static_params.get("operation") if isinstance(static_params, dict) else None,
                    'power_modifiers': [
                        {
                            'attribute': modifier.attribute,
                            'values': modifier.values,
                            'default': modifier.default,
                        }
                        for modifier in self.effective_power_modifiers(self.implementation)
                    ],
                    'runtime_unavailable': True,
                }]
        # 任务级未配置算力（0）时，回落默认实现方的算力（与 get_computing_power
        # 的实现方回退语义一致），避免前端价格展示为 0。
        # 典型场景：GPT Image 2.6 按实现方计价（多米 2 / 通用站点 7）。
        default_impl_power = 0
        if not self.computing_power:
            for impl_info in implementations_info:
                if impl_info.get('is_default'):
                    default_impl_power = impl_info.get('computing_power') or 0
                    break
        result = {
            'id': self.id,
            'key': self.key,
            'short_key': self.short_key or self.key,
            'legacy_keys': list(self.legacy_keys or []),
            'name': self.name,
            'model_name': self.get_model_name(),
            'variant_label': self.variant_label,
            'category': self.category,
            'categories': all_categories,  # 包含主分类和额外分类
            'provider': self.provider,
            'supported_ratios': self.supported_ratios,
            'default_ratio': self.default_ratio,
            'enabled': self.enabled,
            'hidden': self.hidden,
            'sort_order': self.sort_order,
            'implementation': self.implementation,  # 默认实现方
            'implementations': implementations_info,  # 可选实现方列表
            'computing_power': self.computing_power or default_impl_power,  # 算力配置（可能是固定值或按时长映射）
        }

        # 始终下发，空列表表示该模型不支持选择分辨率（勿与缺省字段混淆）
        result['supported_sizes'] = self.supported_sizes
        result['default_size'] = self.default_size

        if self.supported_durations:
            result['supported_durations'] = self.supported_durations
            result['default_duration'] = self.default_duration or (
                self.supported_durations[0] if self.supported_durations else None
            )

        # 图生视频任务添加图片模式配置
        if self.category == TaskCategory.IMAGE_TO_VIDEO:
            result['supported_image_modes'] = self.supported_image_modes
            result['default_image_mode'] = self.default_image_mode
            result['supports_grid_merge'] = self.supports_grid_merge
            result['supports_last_frame'] = self.supports_last_frame
            result['max_multi_ref_images'] = self.max_multi_ref_images

        # 文生图任务添加宫格生图配置
        if TaskCategory.TEXT_TO_IMAGE in [self.category] + self.categories:
            result['supports_grid_image'] = self.supports_grid_image

        # 添加参考音频和视频支持标记
        result['supports_ref_audio_video'] = self.supports_ref_audio_video

        # 是否支持角色音色参考输入（参考生视频自动注入角色默认音色）
        result['supports_voice_input'] = self.supports_voice_input

        # 是否走人脸遮盖预处理（seedance 2.0 / 2.5），前端据此显隐「是否处理人脸」选项
        # 单一事实来源：模块级 SEEDANCE_FACE_MASK_DRIVER_KEYS
        result['needs_face_mask'] = self.key in SEEDANCE_FACE_MASK_DRIVER_KEYS

        # 是否允许营销视频克隆（单一事实来源：VIDEO_CLONE_DRIVER_KEYS）
        result['supports_video_clone'] = self.key in VIDEO_CLONE_DRIVER_KEYS

        # 用户可选参数 schema（非空才下发；前端据此动态渲染参数表单）
        if self.params_schema:
            result['params_schema'] = self.params_schema

        # 添加算力修饰符
        if self.power_modifiers:
            result['power_modifiers'] = [
                {
                    'attribute': m.attribute,
                    'values': m.values,
                    'default': m.default
                }
                for m in self.power_modifiers
            ]

        return result

    def _get_implementations_info(self) -> List[Dict[str, Any]]:
        """
        获取实现方列表及其算力信息

        对于支持 API 聚合器的任务，动态添加所有可用的聚合器实现方
        过滤条件：已注册 + 已启用（数据库） + 依赖配置键有值（运行时）
        按 sort_order 排序（排序值小的在前）
        """
        result = []
        impl_names = self.implementations if self.implementations else ([self.implementation] if self.implementation else [])

        for impl_name in impl_names:
            # 检查驱动是否已注册
            from task.visual_drivers import VideoDriverFactory
            if not VideoDriverFactory.is_driver_registered(impl_name):
                continue

            impl_config = UnifiedConfigRegistry.get_implementation(impl_name)
            if impl_config:
                # 检查实现方是否启用（从数据库读取）
                if not impl_config.is_enabled(self.driver_name):
                    continue

                # 检查依赖的配置键是否都有值（运行时动态检查，支持热更新）
                if impl_config.required_config_keys:
                    try:
                        from utils.config_checker import check_implementation_config_exists
                        if not check_implementation_config_exists(impl_name):
                            continue
                    except Exception:
                        pass

                # 获取排序值（从数据库读取，如果没有则使用默认值）
                try:
                    from model.implementation_power import ImplementationPowerModel
                    db_config = ImplementationPowerModel.get_config(impl_name, self.driver_name)
                    sort_order = db_config.get('sort_order') if db_config else None
                    if sort_order is None:
                        sort_order = impl_config.sort_order
                except Exception:
                    sort_order = impl_config.sort_order

                # 获取算力（从数据库读取，使用 driver_key 查询）
                try:
                    from model.implementation_power import ImplementationPowerModel
                    power_configs = ImplementationPowerModel.get_all_powers_for_implementation(impl_name, self.driver_name)
                    if power_configs:
                        duration_powers = {k: v for k, v in power_configs.items() if k is not None}
                        if duration_powers:
                            computing_power = duration_powers
                        elif None in power_configs:
                            computing_power = power_configs[None]
                        else:
                            computing_power = impl_config.default_computing_power
                    else:
                        computing_power = impl_config.default_computing_power
                except Exception:
                    computing_power = impl_config.default_computing_power

                operation = None
                params = getattr(impl_config, "driver_params", None)
                if isinstance(params, dict):
                    operation = params.get("operation")
                frontend_modifiers = [
                    {
                        'attribute': modifier.attribute,
                        'values': modifier.values,
                        'default': modifier.default,
                    }
                    for modifier in self.effective_power_modifiers(impl_name)
                ]
                result.append({
                    'name': impl_name,
                    'display_name': impl_config.get_display_name(),
                    'computing_power': computing_power,
                    'description': impl_config.description,
                    'is_default': impl_name == self.implementation,
                    'sort_order': sort_order,
                    'supported_video_resolutions': impl_config.supported_video_resolutions,
                    'default_video_resolution': impl_config.default_video_resolution,
                    # 实现级时长档位（空 = 跟随任务级 supported_durations）
                    'supported_durations': list(impl_config.supported_durations or self.supported_durations or []),
                    'operation': operation,
                    'power_modifiers': frontend_modifiers,
                })

        # 按 sort_order 排序（排序值小的在前）。
        # ⚠️ 必须用显式 None 判断：sort_order=0 是合法的「最高优先级」，用 `or 999999` 兜底会
        # 因 0 是 falsy 被当成「未设置」排到最后（后台把实现方设成最高优先级后，自动选择/重试链
        # 反而选不中它）。
        result.sort(key=lambda x: x['sort_order'] if x.get('sort_order') is not None else 999999)
        return result


class UnifiedConfigRegistry:
    """
    统一配置注册表 - 管理所有任务类型配置和实现方配置

    提供多种查询方式：
    - 按 ID 查询
    - 按 key 查询
    - 按分类查询
    - 按供应商查询
    - 按实现方查询
    """

    _configs: Dict[str, UnifiedTaskConfig] = {}  # key -> config
    _id_map: Dict[int, str] = {}                 # id -> key
    _implementations: Dict[str, ImplementationConfig] = {}  # 实现方配置

    @classmethod
    def snapshot(cls) -> dict:
        """测试辅助：快照当前注册表（三个映射的浅拷贝）。

        需要"清空注册表再注册测试数据"的测试必须在 setUp 快照、tearDown
        restore——清空不恢复会让同进程后续测试查不到任何真实任务
        （曾导致 CI 全量跑时 qwen_image_edit 等任务注册用例连锁失败）。
        """
        return {
            "configs": dict(cls._configs),
            "id_map": dict(cls._id_map),
            "implementations": dict(cls._implementations),
        }

    @classmethod
    def restore(cls, snapshot: Optional[dict] = None) -> None:
        """测试辅助：整体恢复快照（未传快照时仅清空）。"""
        cls._configs.clear()
        cls._id_map.clear()
        cls._implementations.clear()
        if snapshot:
            cls._configs.update(snapshot["configs"])
            cls._id_map.update(snapshot["id_map"])
            cls._implementations.update(snapshot["implementations"])

    @classmethod
    def register(cls, config: UnifiedTaskConfig) -> None:
        """注册任务配置"""
        if config.key in cls._configs:
            raise ValueError(f"任务配置 key '{config.key}' 已存在")
        if config.id in cls._id_map:
            raise ValueError(f"任务配置 id {config.id} 已存在")

        cls._configs[config.key] = config
        cls._id_map[config.id] = config.key

    @classmethod
    def register_implementation(cls, impl: ImplementationConfig) -> None:
        """注册实现方配置"""
        if impl.name in cls._implementations:
            raise ValueError(f"实现方配置 '{impl.name}' 已存在")
        cls._implementations[impl.name] = impl

    @classmethod
    def register_all_implementations(cls, implementations: List[ImplementationConfig]) -> None:
        """批量注册实现方配置"""
        for impl in implementations:
            cls.register_implementation(impl)

    @classmethod
    def unregister_implementation(cls, name: str) -> None:
        """注销实现方配置（仅用于用户模块动态实现方的重载卸载）"""
        cls._implementations.pop(name, None)

    @classmethod
    def get_implementation(cls, name: str) -> Optional[ImplementationConfig]:
        """获取实现方配置"""
        return cls._implementations.get(name)

    @classmethod
    def get_all_implementations(cls) -> Dict[str, ImplementationConfig]:
        """获取所有实现方配置"""
        return cls._implementations.copy()

    @classmethod
    def get_implementation_provider(cls, impl_name: str) -> Optional[str]:
        """实现方的有效供应商（TaskProvider 常量）。

        实现方显式标注 provider 时优先（跨供应商挂载，如 H3 任务类型下的 AutoDL
        实现方）；未标注时继承引用它的任务类型的 provider（历史默认：实现方与
        任务类型同供应商）。未注册的实现方返回 None（含用户模块动态实现方，
        其不在此注册表）。
        """
        impl = cls._implementations.get(impl_name)
        if impl is None:
            return None
        if impl.provider:
            return impl.provider
        for cfg in cls._configs.values():
            if impl_name == cfg.implementation or impl_name in (cfg.implementations or []):
                return cfg.provider
        return None

    @classmethod
    def get_enabled_implementations(cls) -> List[ImplementationConfig]:
        """获取所有启用的实现方配置"""
        return [impl for impl in cls._implementations.values() if impl.enabled]
    
    @classmethod
    def register_all(cls, configs: List[UnifiedTaskConfig]) -> None:
        """批量注册任务配置"""
        for config in configs:
            cls.register(config)
    
    @classmethod
    def get_by_id(cls, task_id: int) -> Optional[UnifiedTaskConfig]:
        """按 ID 获取配置"""
        key = cls._id_map.get(task_id)
        return cls._configs.get(key) if key else None
    
    @classmethod
    def get_by_key(cls, key: str) -> Optional[UnifiedTaskConfig]:
        """按 key 获取配置。未命中时再查 legacy_keys，供旧 short_key 重载。"""
        found = cls._configs.get(key)
        if found or not key:
            return found
        for config in cls._configs.values():
            if key in (config.legacy_keys or []):
                return config
        return None
    
    @classmethod
    def get_by_category(cls, category: str) -> List[UnifiedTaskConfig]:
        """获取指定分类的所有配置（支持多分类）"""
        return [c for c in cls._configs.values() 
                if c.category == category or category in c.categories]
    
    @classmethod
    def get_by_provider(cls, provider: str) -> List[UnifiedTaskConfig]:
        """获取指定供应商的所有配置"""
        return [c for c in cls._configs.values() if c.provider == provider]
    
    @classmethod
    def get_all(cls) -> List[UnifiedTaskConfig]:
        """获取所有配置"""
        return list(cls._configs.values())
    
    @classmethod
    def get_all_enabled(cls) -> List[UnifiedTaskConfig]:
        """获取所有启用的配置"""
        return [c for c in cls._configs.values() if c.enabled]
    
    @classmethod
    def get_ids_by_category(cls, category: str) -> List[int]:
        """获取指定分类的所有任务ID（支持多分类）"""
        return [c.id for c in cls._configs.values() 
                if c.category == category or category in c.categories]
    
    @classmethod
    def get_ids_by_provider(cls, provider: str) -> List[int]:
        """获取指定供应商的所有任务ID（向后兼容）"""
        return [c.id for c in cls._configs.values() if c.provider == provider]
    
    @classmethod
    def get_name_map(cls) -> Dict[int, str]:
        """获取 ID -> 名称 映射（向后兼容）"""
        return {c.id: c.name for c in cls._configs.values()}
    
    @classmethod
    def get_computing_power_map(cls) -> Dict[int, Union[int, Dict[int, int]]]:
        """
        获取 ID -> 默认算力 映射

        优先使用任务配置中的 computing_power，如果没有设置（或为0）则从实现方配置读取。

        Returns:
            Dict[int, Union[int, Dict[int, int]]]: 任务类型ID到算力的映射
            - 固定算力任务返回 int
            - 按时长计费任务返回 Dict[int, int]（时长->算力）
        """
        result = {}
        for c in cls._configs.values():
            # 优先使用任务配置中的算力覆盖值
            if c.computing_power:
                result[c.id] = c.computing_power
            elif c.implementation:
                impl_config = cls.get_implementation(c.implementation)
                if impl_config:
                    result[c.id] = impl_config.default_computing_power
                else:
                    result[c.id] = 0
            else:
                result[c.id] = 0
        return result

    @classmethod
    def get_power_modifiers_map(cls) -> Dict[int, List[Dict]]:
        """
        获取 ID -> 算力修饰符 映射

        Returns:
            Dict[int, List[Dict]]: 任务类型ID到修饰符列表的映射
        """
        result = {}
        for c in cls._configs.values():
            if c.power_modifiers:
                result[c.id] = [
                    {'attribute': m.attribute, 'values': m.values, 'default': m.default}
                    for m in c.power_modifiers
                ]
        return result

    @classmethod
    def get_driver_mapping(cls) -> Dict[int, str]:
        """获取 ID -> 业务驱动名称 映射（向后兼容）"""
        return {c.id: c.driver_name for c in cls._configs.values() if c.driver_name}
    
    @classmethod
    def get_implementation_mapping(cls) -> Dict[str, str]:
        """获取 业务驱动名称 -> 实现驱动 映射（向后兼容）"""
        return {c.driver_name: c.implementation for c in cls._configs.values() 
                if c.driver_name and c.implementation}
    
    @classmethod
    def get_duration_options(cls) -> Dict[str, List[int]]:
        """获取模型时长选项（向后兼容 VIDEO_MODEL_DURATION_OPTIONS）"""
        result = {}
        for config in cls._configs.values():
            if config.supported_durations:
                # 使用 key 的简化形式作为键
                model_key = config.key.split('_')[0]  # 如 sora2_image_to_video -> sora2
                if model_key not in result:
                    result[model_key] = config.supported_durations
        return result
    
    @classmethod
    def get_frontend_config(cls, user_id: int = None, user_prefs: Dict[str, str] = None) -> Dict[str, Any]:
        """
        获取前端需要的完整配置

        Args:
            user_id: 用户ID（可选，如果有则应用用户偏好）
            user_prefs: 用户实现方偏好字典（可选）

        Returns:
            {
                'tasks': [...],  # 所有任务配置
                'categories': {...},  # 分类信息
                'providers': {...},  # 供应商信息
            }
        """
        tasks = sorted(
            [c.to_frontend_dict() for c in cls._configs.values() if c.enabled],
            key=lambda x: (x['sort_order'], x['id'])
        )

        # 根据用户偏好更新 computing_power
        # 1. 如果有用户偏好，使用偏好实现方的算力
        # 2. 如果没有用户偏好（或未传入），使用 implementations 中排序第一位的算力
        tasks = cls._apply_user_preferences_to_tasks(tasks, user_prefs or {})

        categories = {
            TaskCategory.IMAGE_EDIT: '图片编辑',
            TaskCategory.TEXT_TO_VIDEO: '文生视频',
            TaskCategory.IMAGE_TO_VIDEO: '图生视频',
            TaskCategory.TEXT_TO_IMAGE: '文生图',
            TaskCategory.VISUAL_ENHANCE: '视觉增强',
            TaskCategory.AUDIO: '音频',
            TaskCategory.DIGITAL_HUMAN: '数字人',
            TaskCategory.OTHER: '其他',
        }

        providers = {
            TaskProvider.DUOMI: '多米',
            TaskProvider.RUNNINGHUB: 'RunningHub',
            TaskProvider.VIDU: 'Vidu',
            TaskProvider.KLING_OFFICIAL: '可灵官方',
            TaskProvider.VOLCENGINE: '火山引擎',
            TaskProvider.AUTODL: 'AutoDL.Art',
            TaskProvider.CHENYU: '晨羽智云',
            TaskProvider.LOCAL: '本地',
        }

        # 检查 runninghub 是否已配置（延迟导入以避免循环导入）
        runninghub_configured = False
        try:
            from config.config_util import get_dynamic_config_value
            runninghub_api_key = get_dynamic_config_value("runninghub", "api_key", default="")
            runninghub_configured = bool(runninghub_api_key)
        except Exception:
            pass

        # 是否为商业版（延迟导入以避免循环导入），前端据此对「是否处理人脸」等商业功能做置灰提示
        is_enterprise = True
        try:
            from config.constant import Edition
            is_enterprise = not Edition.is_community()
        except Exception:
            pass

        from config.model_catalog import annotate_task_models, scene_catalog_map

        tasks = annotate_task_models(tasks, None)
        return {
            'tasks': tasks,
            'categories': categories,
            'providers': providers,
            'runninghub_configured': runninghub_configured,
            'is_enterprise': is_enterprise,
            'catalog': scene_catalog_map(),
        }

    @staticmethod
    def select_effective_implementation_info(
        implementations: List[Dict[str, Any]],
        preferred_name: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """选择当前实际生效的实现方展示信息。

        与 ``VideoDriverFactory`` 的自动选择顺序保持一致：有效偏好优先，
        否则使用已按 sort_order 排序的第一个可用实现方。偏好不存在或已被
        过滤掉时回退首个实现方；固定偏好不可用时提交侧会另行拒绝任务。
        """
        if not implementations:
            return None
        if preferred_name:
            matched = next(
                (item for item in implementations if item.get('name') == preferred_name),
                None,
            )
            if matched:
                return matched
        return implementations[0]

    @classmethod
    def get_duration_options_for_implementation(
        cls,
        task_config: "UnifiedTaskConfig",
        implementation: Optional[str] = None,
    ) -> List[int]:
        """返回指定实现方实际可用的时长档位；未知实现方回退任务基线。"""
        baseline = list(getattr(task_config, 'supported_durations', None) or [])
        if not implementation:
            return baseline
        impl_cfg = cls.get_implementation(implementation)
        durations = getattr(impl_cfg, 'supported_durations', None) if impl_cfg else None
        return list(durations or baseline)

    @classmethod
    def _apply_user_preferences_to_tasks(cls, tasks: List[Dict], user_prefs: Dict[str, str]) -> List[Dict]:
        """
        根据用户偏好更新 tasks 中的 computing_power

        逻辑：
        1. 如果用户有偏好，使用偏好实现方的算力
        2. 如果没有偏好，使用 implementations 中排序第一位的算力

        Args:
            tasks: 任务配置列表
            user_prefs: 用户实现方偏好字典 {task_key: implementation_name}

        Returns:
            更新后的 tasks 列表
        """
        from model.implementation_power import ImplementationPowerModel

        for task in tasks:
            task_key = task.get('key')
            user_pref_impl = user_prefs.get(task_key)
            implementations = task.get('implementations', [])
            effective_impl_info = cls.select_effective_implementation_info(
                implementations, user_pref_impl,
            )

            # 时长必须跟随实际执行的实现方，而不是停留在任务级基线：
            # 例如任务 37 基线为 4-10s，但默认首选 AutoDL 实现支持 4-15s。
            # 无偏好、偏好命中、偏好失效回退三种情形统一在此处理。
            effective_durations = (effective_impl_info or {}).get('supported_durations') or []
            if effective_durations:
                task['supported_durations'] = list(effective_durations)
                task['effective_implementation'] = effective_impl_info.get('name')
                if task.get('default_duration') not in effective_durations:
                    task['default_duration'] = effective_durations[0]

            if user_pref_impl:
                # 有用户偏好，使用偏好实现方的算力
                config = cls._configs.get(task_key)
                if not config:
                    continue

                driver_name = config.driver_name if hasattr(config, 'driver_name') else None
                impl_power = None

                try:
                    db_powers = ImplementationPowerModel.get_all_powers_for_implementation(user_pref_impl, driver_name)
                    if db_powers:
                        # 与 _get_implementations_info 保持一致：分档价格必须保留完整 dict，
                        # 扁平化为首档 int 会导致前端 computing_power[duration] 失效（时长切换算力不变）
                        duration_powers = {k: v for k, v in db_powers.items() if k is not None}
                        if duration_powers:
                            impl_power = duration_powers
                        elif None in db_powers:
                            impl_power = db_powers[None]
                except Exception as e:
                    logger.debug(f"Failed to get implementation power for {user_pref_impl}: {e}")

                # 如果数据库中没有配置，从 implementations 列表中查找
                if not impl_power:
                    for impl in implementations:
                        if impl.get('name') == user_pref_impl:
                            impl_power = impl.get('computing_power')
                            break

                # 更新算力（int 或按时长 dict；空值/0 跳过）
                if impl_power:
                    task['computing_power'] = impl_power
                    task['user_preferred_implementation'] = user_pref_impl
            elif implementations and (task.get('computing_power') == 0 or not task.get('computing_power')):
                # 没有用户偏好，且任务的 computing_power 为 0 或未设置时，使用 implementations 中排序第一位的算力
                # implementations 已经按 sort_order 排序
                first_impl = implementations[0]
                impl_name = first_impl.get('name')
                impl_power = first_impl.get('computing_power')

                if impl_power is not None and impl_power != 0:
                    task['computing_power'] = impl_power
                    task['default_implementation'] = impl_name

        return tasks
    
    @classmethod
    def is_duration_supported_for_implementation(
        cls,
        task_config: "UnifiedTaskConfig",
        duration: int,
        implementation: Optional[str] = None,
    ) -> tuple[bool, str]:
        """校验时长档位在目标实现方下是否可用（提交侧入口校验 + 测试共用）。

        判定顺序：
        1. 任务级基线（supported_durations）内 → 直接放行（所有实现通用档）
        2. 超出基线 → 仅当目标实现声明了包含该档的实现级 supported_durations 时放行
           （如 H3 的 11-15s 仅 AutoDL 声明；RunningHub 未声明 → 拒绝）

        Args:
            task_config: 任务配置
            duration: 时长（秒）
            implementation: 实际将使用的实现方名称（用户偏好解析结果），可为 None

        Returns:
            (是否支持, 拒绝原因)；支持时原因为空字符串
        """
        baseline = task_config.supported_durations or []
        if not baseline:
            return True, ""  # 任务未声明档位约束（自由时长任务），不拦
        if duration in baseline:
            return True, ""
        impl_cfg = cls.get_implementation(implementation) if implementation else None
        impl_durations = getattr(impl_cfg, "supported_durations", None) or []
        if duration in impl_durations:
            return True, ""
        return False, (
            f"视频时长 {duration} 秒超出当前实现方的支持范围 {list(baseline)} 秒；"
            f"更长的时长请切换到支持该档位的实现方（如 AutoDL.Art 支持 4-15 秒）"
        )

    @classmethod
    def clear(cls) -> None:
        """清除所有注册（仅用于测试）"""
        cls._configs.clear()
        cls._id_map.clear()
        cls._implementations.clear()


# ============ 驱动实现类名常量 ============
class DriverImplementation:
    """驱动实现类名（实际 Python 驱动类的标识字符串，用于 VideoDriverFactory 注册和实例化）"""
    _CONSTANT_GROUP = True
    # Sora2
    SORA2_DUOMI_V1 = 'sora2_duomi_v1'

    # Kling
    KLING_4_5_PREVIEW_OFFICIAL_V1 = 'kling_4_5_preview_official_v1'
    KLING_DUOMI_V1 = 'kling_duomi_v1'
    KLING_COMMON_SITE0_V1 = 'kling_common_site0_v1'
    KLING_COMMON_SITE1_V1 = 'kling_common_site1_v1'
    KLING_COMMON_SITE2_V1 = 'kling_common_site2_v1'
    KLING_COMMON_SITE3_V1 = 'kling_common_site3_v1'
    KLING_COMMON_SITE4_V1 = 'kling_common_site4_v1'
    KLING_COMMON_SITE5_V1 = 'kling_common_site5_v1'

    # Gemini
    GEMINI_DUOMI_V1 = 'gemini_duomi_v1'
    GEMINI_NANO_BANANA_3_DUOMI_V1 = 'gemini_nano_banana_3_duomi_v1'
    GEMINI_IMAGE_PREVIEW_COMMON_V1 = 'gemini_image_preview_common_v1'
    GEMINI_IMAGE_PREVIEW_SITE0_V1 = 'gemini_image_preview_site0_v1'
    GEMINI_IMAGE_PREVIEW_SITE1_V1 = 'gemini_image_preview_site1_v1'
    GEMINI_IMAGE_PREVIEW_SITE2_V1 = 'gemini_image_preview_site2_v1'
    GEMINI_IMAGE_PREVIEW_SITE3_V1 = 'gemini_image_preview_site3_v1'
    GEMINI_IMAGE_PREVIEW_SITE4_V1 = 'gemini_image_preview_site4_v1'
    GEMINI_IMAGE_PREVIEW_SITE5_V1 = 'gemini_image_preview_site5_v1'

    # VEO3
    VEO3_DUOMI_V1 = 'veo3_duomi_v1'
    VEO3_COMMON_SITE0_V1 = 'veo3_common_site0_v1'
    VEO3_COMMON_SITE1_V1 = 'veo3_common_site1_v1'
    VEO3_COMMON_SITE2_V1 = 'veo3_common_site2_v1'
    VEO3_COMMON_SITE3_V1 = 'veo3_common_site3_v1'
    VEO3_COMMON_SITE4_V1 = 'veo3_common_site4_v1'
    VEO3_COMMON_SITE5_V1 = 'veo3_common_site5_v1'

    # LTX2
    LTX2_RUNNINGHUB_V1 = 'ltx2_runninghub_v1'
    LTX2_3_RUNNINGHUB_V1 = 'ltx2.3_runninghub_v1'

    # Wan22
    WAN22_RUNNINGHUB_V1 = 'wan22_runninghub_v1'

    # Digital Human
    DIGITAL_HUMAN_RUNNINGHUB_V1 = 'digital_human_runninghub_v1'

    # LTX2.3 With Voice
    LTX2_3_WITH_VOICE_RUNNINGHUB_V1 = 'ltx2_3_with_voice_runninghub_v1'

    # MiniMax H3
    MINIMAX_H3_RUNNINGHUB_V1 = 'minimax_h3_runninghub_v1'
    MINIMAX_H3_TURBO_RUNNINGHUB_V1 = 'minimax_h3_turbo_runninghub_v1'
    MINIMAX_H3_REFERENCE_RUNNINGHUB_V1 = 'minimax_h3_reference_runninghub_v1'
    MINIMAX_H3_TEXT_RUNNINGHUB_V1 = 'minimax_h3_text_runninghub_v1'
    MINIMAX_H3_KEYFRAME_REF_RUNNINGHUB_V1 = 'minimax_h3_keyframe_ref_runninghub_v1'

    # MiniMax H3 AutoDL.Art ComfyUI 工作流（两步异步：提交 /api/v1/comfyui/comfyui_workflow/{workflow_id} + 轮询 result/{task_id}）
    MINIMAX_H3_REFERENCE_AUTODL_V1 = 'minimax_h3_reference_autodl_v1'      # 参考生视频（minimax_h3_zm_u24，9图+3音频）
    MINIMAX_H3_FIRST_LAST_AUTODL_V1 = 'minimax_h3_first_last_autodl_v1'    # 首尾帧（minimax_h3_lightx2v，首尾帧双必填）
    # 视频人物替换（minimax_h3_zm_titim，参考视频必填 + 最多 9 参考图，5-25s）
    MINIMAX_H3_CHAR_REPLACE_AUTODL_V1 = 'minimax_h3_character_replace_autodl_v1'
    MINIMAX_H3_CHENYU_V1 = 'minimax_h3_chenyu_v1'                          # 图生视频仅首帧（晨羽智云工作流 API v2）

    # MiniMax H3 仙宫云自托管 ComfyUI（固定实例按需开关机，原生 API 图直提交）
    MINIMAX_H3_REFERENCE_XIANGONGYUN_V1 = 'minimax_h3_reference_xiangongyun_v1'  # 参考生视频（27 节点原生图，9图+3音频，首帧/语音/无字幕约束已实测）
    MINIMAX_H3_I2V_XIANGONGYUN_V1 = 'minimax_h3_i2v_xiangongyun_v1'            # 标准图生视频 FL2VA（首尾帧可选，RHMiniMaxH3FL2VA 节点族）
    MINIMAX_H3_KEYFRAME_REF_XIANGONGYUN_V1 = 'minimax_h3_keyframe_ref_xiangongyun_v1'  # 首帧参考混合（6 图槽 + 2 音频，混合 webapp 自托管版）

    # MiniMax H3 优云智算（Compshare）自托管 ComfyUI（与仙宫云同工作流同机制，仅池归属不同）
    MINIMAX_H3_REFERENCE_COMPSHARE_V1 = 'minimax_h3_reference_compshare_v1'  # 参考生视频（复用仙宫云 ref2v 图与素材逻辑）
    MINIMAX_H3_I2V_COMPSHARE_V1 = 'minimax_h3_i2v_compshare_v1'              # 标准图生视频 FL2VA（复用仙宫云 i2v 逻辑）
    MINIMAX_H3_KEYFRAME_REF_COMPSHARE_V1 = 'minimax_h3_keyframe_ref_compshare_v1'  # 首帧参考混合（复用仙宫云 kfref 逻辑）

    # MiniMax H3 AutoDL Pro 自托管 ComfyUI（api.autodl.com 容器实例 Pro，与仙宫云同 ref2v 图）
    MINIMAX_H3_REFERENCE_AUTODL_PRO_V1 = 'minimax_h3_reference_autodl_pro_v1'  # 参考生视频（复用仙宫云 ref2v 模板，实例池 autodl_pro）
    MINIMAX_H3_I2V_AUTODL_PRO_V1 = 'minimax_h3_i2v_autodl_pro_v1'  # 标准图生视频（复用仙宫云 FL2VA 模板，实例池 autodl_pro）

    # MiniMax H3 智剧一键通（任务式托管 API：POST /v1/h3/tasks + GET /v1/h3/tasks/{task_id}；
    # 独立项目由第三方实现，契约见docs/drivers/《对外接口文档-智剧一键通H3视频接口.md》）
    MINIMAX_H3_REFERENCE_YIJIANTONG_V1 = 'minimax_h3_reference_yijiantong_v1'  # 参考生视频（复用仙宫云 ref2v 素材逻辑）
    MINIMAX_H3_I2V_YIJIANTONG_V1 = 'minimax_h3_i2v_yijiantong_v1'  # 首尾帧（复用仙宫云 FL2VA 素材逻辑）
    MINIMAX_H3_KEYFRAME_REF_YIJIANTONG_V1 = 'minimax_h3_keyframe_ref_yijiantong_v1'  # 首帧参考混合（复用仙宫云 kfref 素材逻辑）
    MINIMAX_H3_CHAR_REPLACE_YIJIANTONG_V1 = 'minimax_h3_character_replace_yijiantong_v1'  # 视频人物替换（槽位口径同 AutoDL.Art zm_titim）

    # MiniMax H3 数字人
    DIGITAL_HUMAN_MINIMAX_H3_RUNNINGHUB_V1 = 'digital_human_minimax_h3_runninghub_v1'
    DIGITAL_HUMAN_MINIMAX_H3_XIANGONGYUN_V1 = 'digital_human_minimax_h3_xiangongyun_v1'  # 数字人固定镜头（音频驱动口型，仙宫云自托管）
    DIGITAL_HUMAN_MINIMAX_H3_COMPSHARE_V1 = 'digital_human_minimax_h3_compshare_v1'  # 数字人固定镜头（音频驱动口型，优云智算自托管）

    # 视频去水印
    VIDEO_WATERMARK_RUNNINGHUB_V1 = 'video_watermark_runninghub_v1'

    # 视频高清修复（RunningHub OpenAPI v2 AI App）
    VIDEO_ENHANCE_RUNNINGHUB_V1 = 'video_enhance_runninghub_v1'

    # Vidu
    VIDU_DEFAULT = 'vidu_default'
    VIDU_Q2 = 'vidu_q2'

    # Vidu Q3（turbo / pro，i2v / r2v / t2v）
    VIDU_Q3_I2V_TURBO_V1 = 'vidu_q3_i2v_turbo_v1'
    VIDU_Q3_I2V_PRO_V1 = 'vidu_q3_i2v_pro_v1'
    VIDU_Q3_R2V_TURBO_V1 = 'vidu_q3_r2v_turbo_v1'
    VIDU_Q3_R2V_PRO_V1 = 'vidu_q3_r2v_pro_v1'
    VIDU_Q3_T2V_TURBO_V1 = 'vidu_q3_t2v_turbo_v1'
    VIDU_Q3_T2V_PRO_V1 = 'vidu_q3_t2v_pro_v1'

    # Seedream 5.0
    SEEDREAM5_VOLCENGINE_V1 = 'seedream5_volcengine_v1'

    # Seedance (图生视频)
    SEEDANCE_1_5_PRO_VOLCENGINE_V1 = 'seedance_1_5_pro_volcengine_v1'
    SEEDANCE_2_0_FAST_VOLCENGINE_V1 = 'seedance_2_0_fast_volcengine_v1'
    SEEDANCE_2_0_VOLCENGINE_V1 = 'seedance_2_0_volcengine_v1'
    SEEDANCE_2_0_MINI_VOLCENGINE_V1 = 'seedance_2_0_mini_volcengine_v1'
    SEEDANCE_2_5_VOLCENGINE_V1 = 'seedance_2_5_volcengine_v1'

    # Volcengine Oversea (火山引擎海外版)
    SEEDREAM5_VOLCENGINE_OVERSEA_V1 = 'seedream5_volcengine_oversea_v1'
    SEEDANCE_2_0_FAST_VOLCENGINE_OVERSEA_V1 = 'seedance_2_0_fast_volcengine_oversea_v1'
    SEEDANCE_2_0_VOLCENGINE_OVERSEA_V1 = 'seedance_2_0_volcengine_oversea_v1'
    SEEDANCE_2_0_MINI_VOLCENGINE_OVERSEA_V1 = 'seedance_2_0_mini_volcengine_oversea_v1'

    # Seedance kkidc 网关（火山 Seedance 的二次封装，接口结构扁平化）
    SEEDANCE_2_0_FAST_KKIDC_V1 = 'seedance_2_0_fast_kkidc_v1'
    SEEDANCE_2_0_KKIDC_V1 = 'seedance_2_0_kkidc_v1'
    SEEDANCE_2_0_MINI_KKIDC_V1 = 'seedance_2_0_mini_kkidc_v1'

    # Seedance huimengi 网关（慧梦，Seedance 2.0 系列二次封装，扁平 {model, params{}} 结构）
    SEEDANCE_2_0_FAST_HUIMENGI_V1 = 'seedance_2_0_fast_huimengi_v1'
    SEEDANCE_2_0_HUIMENGI_V1 = 'seedance_2_0_huimengi_v1'
    SEEDANCE_2_0_MINI_HUIMENGI_V1 = 'seedance_2_0_mini_huimengi_v1'
    SEEDANCE_2_5_HUIMENGI_V1 = 'seedance_2_5_huimengi_v1'

    # Seedance TopenRouter（topenrouter.chinadatapay.com，火山方舟同构协议，
    # 真人素材经平台素材 Action 接口上传加白后以 asset:// 引用）
    SEEDANCE_2_0_FAST_TOPENROUTER_V1 = 'seedance_2_0_fast_topenrouter_v1'
    SEEDANCE_2_0_TOPENROUTER_V1 = 'seedance_2_0_topenrouter_v1'
    SEEDANCE_2_0_MINI_TOPENROUTER_V1 = 'seedance_2_0_mini_topenrouter_v1'
    SEEDANCE_2_5_TOPENROUTER_V1 = 'seedance_2_5_topenrouter_v1'
    SEEDANCE_2_5_FLASH_TOPENROUTER_V1 = 'seedance_2_5_flash_topenrouter_v1'
    SEEDANCE_2_6_TOPENROUTER_V1 = 'seedance_2_6_topenrouter_v1'
    SEEDANCE_2_6_FLASH_TOPENROUTER_V1 = 'seedance_2_6_flash_topenrouter_v1'

    # Seedance 2.5 Flash（2026-11-12 发布，火山引擎国内站；480P/720P 不支持 1080P，
    # 单段最长 30s，单次最多 10 个参考；文生/图生视频 46 元/百万 tokens）
    SEEDANCE_2_5_FLASH_VOLCENGINE_V1 = 'seedance_2_5_flash_volcengine_v1'

    # Seedance 2.6 / 2.6 Flash（doubao-seedance-2-6-261215 / doubao-seedance-2-6-flash-261215；
    # 2.6 支持 720P/1080P/4K，Flash 支持 480P/720P/1080P；参考音频/视频 2.6 为 10 个、Flash 为 5 个）
    SEEDANCE_2_6_VOLCENGINE_V1 = 'seedance_2_6_volcengine_v1'
    SEEDANCE_2_6_FLASH_VOLCENGINE_V1 = 'seedance_2_6_flash_volcengine_v1'

    # GPT Image
    DUOMI_GPT_IMAGE_V1 = 'duomi_gpt_image_v1'
    GPT_IMAGE_COMMON_SITE0_V1 = 'gpt_image_common_site0_v1'
    GPT_IMAGE_COMMON_SITE1_V1 = 'gpt_image_common_site1_v1'
    GPT_IMAGE_COMMON_SITE2_V1 = 'gpt_image_common_site2_v1'
    GPT_IMAGE_COMMON_SITE3_V1 = 'gpt_image_common_site3_v1'
    GPT_IMAGE_COMMON_SITE4_V1 = 'gpt_image_common_site4_v1'
    GPT_IMAGE_COMMON_SITE5_V1 = 'gpt_image_common_site5_v1'

    # GPT Image 2.5（拆分为 sunburst / flare 两个独立模型，接口与 GPT Image 2 一致，仅模型名不同；
    # 每个模型 7 个实现方：多米 + 聚合站点 site_0~site_5）
    DUOMI_GPT_IMAGE_2_5_SUNBURST_V1 = 'duomi_gpt_image_2_5_sunburst_v1'
    DUOMI_GPT_IMAGE_2_5_FLARE_V1 = 'duomi_gpt_image_2_5_flare_v1'
    GPT_IMAGE_2_5_COMMON_SUNBURST_SITE0_V1 = 'gpt_image_2_5_common_sunburst_site0_v1'
    GPT_IMAGE_2_5_COMMON_SUNBURST_SITE1_V1 = 'gpt_image_2_5_common_sunburst_site1_v1'
    GPT_IMAGE_2_5_COMMON_SUNBURST_SITE2_V1 = 'gpt_image_2_5_common_sunburst_site2_v1'
    GPT_IMAGE_2_5_COMMON_SUNBURST_SITE3_V1 = 'gpt_image_2_5_common_sunburst_site3_v1'
    GPT_IMAGE_2_5_COMMON_SUNBURST_SITE4_V1 = 'gpt_image_2_5_common_sunburst_site4_v1'
    GPT_IMAGE_2_5_COMMON_SUNBURST_SITE5_V1 = 'gpt_image_2_5_common_sunburst_site5_v1'
    GPT_IMAGE_2_5_COMMON_FLARE_SITE0_V1 = 'gpt_image_2_5_common_flare_site0_v1'
    GPT_IMAGE_2_5_COMMON_FLARE_SITE1_V1 = 'gpt_image_2_5_common_flare_site1_v1'
    GPT_IMAGE_2_5_COMMON_FLARE_SITE2_V1 = 'gpt_image_2_5_common_flare_site2_v1'
    GPT_IMAGE_2_5_COMMON_FLARE_SITE3_V1 = 'gpt_image_2_5_common_flare_site3_v1'
    GPT_IMAGE_2_5_COMMON_FLARE_SITE4_V1 = 'gpt_image_2_5_common_flare_site4_v1'
    GPT_IMAGE_2_5_COMMON_FLARE_SITE5_V1 = 'gpt_image_2_5_common_flare_site5_v1'

    # GPT Image 2.6（与 2.5 同构：sunburst / flare 两个独立模型，接口与 GPT Image 2 一致，
    # 仅模型名不同；每个模型 7 个实现方：多米 + 聚合站点 site_0~site_5）
    DUOMI_GPT_IMAGE_2_6_SUNBURST_V1 = 'duomi_gpt_image_2_6_sunburst_v1'
    DUOMI_GPT_IMAGE_2_6_FLARE_V1 = 'duomi_gpt_image_2_6_flare_v1'
    GPT_IMAGE_2_6_COMMON_SUNBURST_SITE0_V1 = 'gpt_image_2_6_common_sunburst_site0_v1'
    GPT_IMAGE_2_6_COMMON_SUNBURST_SITE1_V1 = 'gpt_image_2_6_common_sunburst_site1_v1'
    GPT_IMAGE_2_6_COMMON_SUNBURST_SITE2_V1 = 'gpt_image_2_6_common_sunburst_site2_v1'
    GPT_IMAGE_2_6_COMMON_SUNBURST_SITE3_V1 = 'gpt_image_2_6_common_sunburst_site3_v1'
    GPT_IMAGE_2_6_COMMON_SUNBURST_SITE4_V1 = 'gpt_image_2_6_common_sunburst_site4_v1'
    GPT_IMAGE_2_6_COMMON_SUNBURST_SITE5_V1 = 'gpt_image_2_6_common_sunburst_site5_v1'
    GPT_IMAGE_2_6_COMMON_FLARE_SITE0_V1 = 'gpt_image_2_6_common_flare_site0_v1'
    GPT_IMAGE_2_6_COMMON_FLARE_SITE1_V1 = 'gpt_image_2_6_common_flare_site1_v1'
    GPT_IMAGE_2_6_COMMON_FLARE_SITE2_V1 = 'gpt_image_2_6_common_flare_site2_v1'
    GPT_IMAGE_2_6_COMMON_FLARE_SITE3_V1 = 'gpt_image_2_6_common_flare_site3_v1'
    GPT_IMAGE_2_6_COMMON_FLARE_SITE4_V1 = 'gpt_image_2_6_common_flare_site4_v1'
    GPT_IMAGE_2_6_COMMON_FLARE_SITE5_V1 = 'gpt_image_2_6_common_flare_site5_v1'

    # Qwen Multi-Angle
    QWEN_MULTI_ANGLE_RUNNINGHUB_V1 = 'qwen_multi_angle_runninghub_v1'

    # qwenimage2.1（RunningHub AI App 实现，图片编辑 + 文生图）
    RUNNINGHUB_AI_APP_IMAGE_V1 = 'runninghub_ai_app_image_v1'

    # moss 文生图（RunningHub AI App 实现，仅文生图）
    RUNNINGHUB_AI_APP_MOSS_V1 = 'runninghub_ai_app_moss_v1'

    # Grok
    GROK_DUOMI_V1 = 'grok_duomi_v1'
    GROK_COMMON_SITE0_V1 = 'grok_common_site0_v1'
    GROK_COMMON_SITE1_V1 = 'grok_common_site1_v1'
    GROK_COMMON_SITE2_V1 = 'grok_common_site2_v1'
    GROK_COMMON_SITE3_V1 = 'grok_common_site3_v1'
    GROK_COMMON_SITE4_V1 = 'grok_common_site4_v1'
    GROK_COMMON_SITE5_V1 = 'grok_common_site5_v1'
    GROK_HUIMENGI_V1 = 'grok_huimengi_v1'

    # Happy Horse
    HAPPY_HORSE_DASHSCOPE_V1 = 'happy_horse_dashscope_v1'
    HAPPY_HORSE_DASHSCOPE_R2V_V1 = 'happy_horse_dashscope_r2v_v1'
    HAPPY_HORSE_DASHSCOPE_T2V_V1 = 'happy_horse_dashscope_t2v_v1'

    # Wan3.0（标准版 wan3.0-video / 高速版 wan3.0-video-prime）
    WAN3_VIDEO_DASHSCOPE_V1 = 'wan3_video_dashscope_v1'
    WAN3_VIDEO_DASHSCOPE_R2V_V1 = 'wan3_video_dashscope_r2v_v1'
    WAN3_VIDEO_DASHSCOPE_T2V_V1 = 'wan3_video_dashscope_t2v_v1'
    WAN3_VIDEO_PRIME_DASHSCOPE_V1 = 'wan3_video_prime_dashscope_v1'
    WAN3_VIDEO_PRIME_DASHSCOPE_R2V_V1 = 'wan3_video_prime_dashscope_r2v_v1'
    WAN3_VIDEO_PRIME_DASHSCOPE_T2V_V1 = 'wan3_video_prime_dashscope_t2v_v1'
    # Wan3.0 AutoDL.Art 转发（协议同 DashScope，使用 autodl_cheap.api_key）
    WAN3_VIDEO_AUTODL_V1 = 'wan3_video_autodl_v1'
    WAN3_VIDEO_AUTODL_R2V_V1 = 'wan3_video_autodl_r2v_v1'
    WAN3_VIDEO_AUTODL_T2V_V1 = 'wan3_video_autodl_t2v_v1'
    # Wan3.0 AutoDL.Art 转发 高速版（wan3.0-video-prime，与标准版同密钥/同端点）
    WAN3_VIDEO_PRIME_AUTODL_V1 = 'wan3_video_prime_autodl_v1'
    WAN3_VIDEO_PRIME_AUTODL_R2V_V1 = 'wan3_video_prime_autodl_r2v_v1'
    WAN3_VIDEO_PRIME_AUTODL_T2V_V1 = 'wan3_video_prime_autodl_t2v_v1'

    HAPPYWAN_DASHSCOPE_V1 = 'happywan_dashscope_v1'
    HAPPYWAN_DASHSCOPE_R2V_V1 = 'happywan_dashscope_r2v_v1'
    HAPPYWAN_DASHSCOPE_T2V_V1 = 'happywan_dashscope_t2v_v1'
    HAPPYWAN_PRIME_DASHSCOPE_V1 = 'happywan_prime_dashscope_v1'
    HAPPYWAN_PRIME_DASHSCOPE_R2V_V1 = 'happywan_prime_dashscope_r2v_v1'
    HAPPYWAN_PRIME_DASHSCOPE_T2V_V1 = 'happywan_prime_dashscope_t2v_v1'
    HAPPYWAN_TOPENROUTER_V1 = 'happywan_topenrouter_v1'
    HAPPYWAN_TOPENROUTER_R2V_V1 = 'happywan_topenrouter_r2v_v1'
    HAPPYWAN_TOPENROUTER_T2V_V1 = 'happywan_topenrouter_t2v_v1'
    HAPPYWAN_PRIME_TOPENROUTER_V1 = 'happywan_prime_topenrouter_v1'
    HAPPYWAN_PRIME_TOPENROUTER_R2V_V1 = 'happywan_prime_topenrouter_r2v_v1'
    HAPPYWAN_PRIME_TOPENROUTER_T2V_V1 = 'happywan_prime_topenrouter_t2v_v1'


# ============ 驱动实现 ID 常量（用于数据库存储） ============
class DriverImplementationId:
    """驱动实现 ID（每个 DriverImplementation 在数据库中的数字 ID，用于存储和前端传输）"""
    _CONSTANT_GROUP = True
    UNKNOWN = 0
    SORA2_DUOMI_V1 = 1
    KLING_DUOMI_V1 = 2
    GEMINI_DUOMI_V1 = 3
    GEMINI_IMAGE_PREVIEW_COMMON_V1 = 4
    GEMINI_IMAGE_PREVIEW_SITE0_V1 = 27
    GEMINI_IMAGE_PREVIEW_SITE1_V1 = 5
    GEMINI_IMAGE_PREVIEW_SITE2_V1 = 6
    GEMINI_IMAGE_PREVIEW_SITE3_V1 = 7
    GEMINI_IMAGE_PREVIEW_SITE4_V1 = 8
    GEMINI_IMAGE_PREVIEW_SITE5_V1 = 9
    VEO3_DUOMI_V1 = 10
    LTX2_RUNNINGHUB_V1 = 11
    WAN22_RUNNINGHUB_V1 = 12
    DIGITAL_HUMAN_RUNNINGHUB_V1 = 13
    LTX2_3_WITH_VOICE_RUNNINGHUB_V1 = 55
    VIDU_DEFAULT = 14
    VIDU_Q2 = 15
    SEEDREAM5_VOLCENGINE_V1 = 16
    LTX2_3_RUNNINGHUB_V1 = 17
    SEEDANCE_1_5_PRO_VOLCENGINE_V1 = 18
    SEEDANCE_2_0_FAST_VOLCENGINE_V1 = 19
    SEEDANCE_2_0_VOLCENGINE_V1 = 20
    QWEN_MULTI_ANGLE_RUNNINGHUB_V1 = 21
    VEO3_COMMON_SITE1_V1 = 22
    DUOMI_GPT_IMAGE_V1 = 29
    GPT_IMAGE_COMMON_SITE0_V1 = 30
    GPT_IMAGE_COMMON_SITE1_V1 = 31
    GPT_IMAGE_COMMON_SITE2_V1 = 32
    GPT_IMAGE_COMMON_SITE3_V1 = 33
    GPT_IMAGE_COMMON_SITE4_V1 = 34
    GPT_IMAGE_COMMON_SITE5_V1 = 35
    VEO3_COMMON_SITE2_V1 = 23
    VEO3_COMMON_SITE3_V1 = 24
    VEO3_COMMON_SITE4_V1 = 25
    VEO3_COMMON_SITE5_V1 = 26
    VEO3_COMMON_SITE0_V1 = 28

    # Kling Common
    KLING_COMMON_SITE0_V1 = 36
    KLING_COMMON_SITE1_V1 = 37
    KLING_COMMON_SITE2_V1 = 38
    KLING_COMMON_SITE3_V1 = 39
    KLING_COMMON_SITE4_V1 = 40
    KLING_COMMON_SITE5_V1 = 41

    GROK_COMMON_SITE0_V1 = 42
    GROK_COMMON_SITE1_V1 = 43
    GROK_COMMON_SITE2_V1 = 44
    GROK_COMMON_SITE3_V1 = 45
    GROK_COMMON_SITE4_V1 = 46
    GROK_COMMON_SITE5_V1 = 47
    GROK_DUOMI_V1 = 48
    HAPPY_HORSE_DASHSCOPE_V1 = 49
    HAPPY_HORSE_DASHSCOPE_R2V_V1 = 50
    HAPPY_HORSE_DASHSCOPE_T2V_V1 = 51

    # Volcengine Oversea
    SEEDREAM5_VOLCENGINE_OVERSEA_V1 = 52
    SEEDANCE_2_0_FAST_VOLCENGINE_OVERSEA_V1 = 53
    SEEDANCE_2_0_VOLCENGINE_OVERSEA_V1 = 54
    SEEDANCE_2_0_MINI_VOLCENGINE_V1 = 56
    SEEDANCE_2_0_MINI_VOLCENGINE_OVERSEA_V1 = 57

    # Seedance kkidc 网关
    SEEDANCE_2_0_FAST_KKIDC_V1 = 59
    SEEDANCE_2_0_KKIDC_V1 = 60
    SEEDANCE_2_0_MINI_KKIDC_V1 = 61

    # Seedance huimengi 网关
    SEEDANCE_2_0_FAST_HUIMENGI_V1 = 62
    SEEDANCE_2_0_HUIMENGI_V1 = 63
    SEEDANCE_2_0_MINI_HUIMENGI_V1 = 64

    # MiniMax H3
    MINIMAX_H3_RUNNINGHUB_V1 = 65
    MINIMAX_H3_TURBO_RUNNINGHUB_V1 = 71
    MINIMAX_H3_REFERENCE_RUNNINGHUB_V1 = 67

    # MiniMax H3 数字人
    DIGITAL_HUMAN_MINIMAX_H3_RUNNINGHUB_V1 = 66

    # Seedance 2.5：不可与 MiniMax H3 参考生视频共用 67，否则落库后再反查会变成 H3 驱动
    SEEDANCE_2_5_VOLCENGINE_V1 = 68
    # Seedance 2.5 Flash（2026-11-12 发布，火山引擎国内站）
    # 112 已由先合入的 GPT Image 2.6 Sunburst 占用，顺延到当前最大 ID 之后
    SEEDANCE_2_5_FLASH_VOLCENGINE_V1 = 126
    # Seedance 2.5 Flash TopenRouter 网关（与火山国内版共用 Task 58，实现方不同）
    SEEDANCE_2_5_FLASH_TOPENROUTER_V1 = 127
    SEEDANCE_2_5_HUIMENGI_V1 = 69

    # Grok huimengi 网关
    GROK_HUIMENGI_V1 = 70

    # Wan3.0（标准版 / 高速版，i2v / r2v / t2v）
    WAN3_VIDEO_DASHSCOPE_V1 = 72
    WAN3_VIDEO_DASHSCOPE_R2V_V1 = 73
    WAN3_VIDEO_DASHSCOPE_T2V_V1 = 74
    WAN3_VIDEO_PRIME_DASHSCOPE_V1 = 75
    WAN3_VIDEO_PRIME_DASHSCOPE_R2V_V1 = 76
    WAN3_VIDEO_PRIME_DASHSCOPE_T2V_V1 = 77

    # Vidu Q3（turbo / pro，i2v / r2v / t2v，不同实现不可共用 ID）
    VIDU_Q3_I2V_TURBO_V1 = 78
    VIDU_Q3_I2V_PRO_V1 = 79
    VIDU_Q3_R2V_TURBO_V1 = 80
    VIDU_Q3_R2V_PRO_V1 = 81
    VIDU_Q3_T2V_TURBO_V1 = 82
    VIDU_Q3_T2V_PRO_V1 = 83

    # MiniMax H3 文生视频（复用参考生视频工作流，素材槽位全空）
    MINIMAX_H3_TEXT_RUNNINGHUB_V1 = 84

    # GPT Image 2.5（sunburst / flare 两个独立模型）
    DUOMI_GPT_IMAGE_2_5_SUNBURST_V1 = 85
    DUOMI_GPT_IMAGE_2_5_FLARE_V1 = 86
    GPT_IMAGE_2_5_COMMON_SUNBURST_SITE0_V1 = 87
    GPT_IMAGE_2_5_COMMON_SUNBURST_SITE1_V1 = 89
    GPT_IMAGE_2_5_COMMON_SUNBURST_SITE2_V1 = 90
    GPT_IMAGE_2_5_COMMON_SUNBURST_SITE3_V1 = 91
    GPT_IMAGE_2_5_COMMON_SUNBURST_SITE4_V1 = 92
    GPT_IMAGE_2_5_COMMON_SUNBURST_SITE5_V1 = 93
    GPT_IMAGE_2_5_COMMON_FLARE_SITE0_V1 = 88
    GPT_IMAGE_2_5_COMMON_FLARE_SITE1_V1 = 94
    GPT_IMAGE_2_5_COMMON_FLARE_SITE2_V1 = 95
    GPT_IMAGE_2_5_COMMON_FLARE_SITE3_V1 = 96
    GPT_IMAGE_2_5_COMMON_FLARE_SITE4_V1 = 97
    GPT_IMAGE_2_5_COMMON_FLARE_SITE5_V1 = 98

    # 视频去水印
    VIDEO_WATERMARK_RUNNINGHUB_V1 = 99

    # MiniMax H3 首帧参考混合生视频（参考模式点名 @首帧图/@尾帧图 时提交，不进下拉）
    MINIMAX_H3_KEYFRAME_REF_RUNNINGHUB_V1 = 100

    # qwenimage2.1（RunningHub AI App 图片）。未登记时落库 implementation=0，
    # 历史反查 get_implementation_name 会显示 unknown，提交也会判实现方不可用。
    RUNNINGHUB_AI_APP_IMAGE_V1 = 101

    # 视频高清修复（RunningHub OpenAPI v2 AI App）
    VIDEO_ENHANCE_RUNNINGHUB_V1 = 102

    # Seedance TopenRouter（火山方舟同构协议网关）。103-106 与视频高清修复让位顺延。
    SEEDANCE_2_0_FAST_TOPENROUTER_V1 = 103
    SEEDANCE_2_0_TOPENROUTER_V1 = 104
    SEEDANCE_2_0_MINI_TOPENROUTER_V1 = 105
    SEEDANCE_2_5_TOPENROUTER_V1 = 106

    # moss 文生图（RunningHub OpenAPI v2 AI App）。未登记时落库 implementation=0，
    # 历史反查 get_implementation_name 会显示 unknown，提交也会判实现方不可用。
    RUNNINGHUB_AI_APP_MOSS_V1 = 107

    # MiniMax H3 AutoDL.Art ComfyUI 工作流（参考生 zm_u24 / 首尾帧 lightx2v）
    MINIMAX_H3_REFERENCE_AUTODL_V1 = 108
    MINIMAX_H3_FIRST_LAST_AUTODL_V1 = 109
    MINIMAX_H3_CHAR_REPLACE_AUTODL_V1 = 111
    MINIMAX_H3_CHENYU_V1 = 110

    # GPT Image 2.6（sunburst / flare 两个独立模型，各 7 个实现方）
    DUOMI_GPT_IMAGE_2_6_SUNBURST_V1 = 112
    DUOMI_GPT_IMAGE_2_6_FLARE_V1 = 113
    GPT_IMAGE_2_6_COMMON_SUNBURST_SITE0_V1 = 114
    GPT_IMAGE_2_6_COMMON_SUNBURST_SITE1_V1 = 115
    GPT_IMAGE_2_6_COMMON_SUNBURST_SITE2_V1 = 116
    GPT_IMAGE_2_6_COMMON_SUNBURST_SITE3_V1 = 117
    GPT_IMAGE_2_6_COMMON_SUNBURST_SITE4_V1 = 118
    GPT_IMAGE_2_6_COMMON_SUNBURST_SITE5_V1 = 119
    GPT_IMAGE_2_6_COMMON_FLARE_SITE0_V1 = 120
    GPT_IMAGE_2_6_COMMON_FLARE_SITE1_V1 = 121
    GPT_IMAGE_2_6_COMMON_FLARE_SITE2_V1 = 122
    GPT_IMAGE_2_6_COMMON_FLARE_SITE3_V1 = 123
    GPT_IMAGE_2_6_COMMON_FLARE_SITE4_V1 = 124
    GPT_IMAGE_2_6_COMMON_FLARE_SITE5_V1 = 125

    # MiniMax H3 仙宫云自托管 ComfyUI（128 起：112-127 已被上游 GPT Image 2.6 /
    # Seedance 2.5 Flash 占用，本线自 2026-11-19 起与之撞号，故整体顺延）
    MINIMAX_H3_REFERENCE_XIANGONGYUN_V1 = 128
    MINIMAX_H3_I2V_XIANGONGYUN_V1 = 129
    MINIMAX_H3_KEYFRAME_REF_XIANGONGYUN_V1 = 130
    DIGITAL_HUMAN_MINIMAX_H3_XIANGONGYUN_V1 = 131

    # MiniMax H3 优云智算（Compshare）自托管 ComfyUI（132 起，紧接仙宫云段）
    MINIMAX_H3_REFERENCE_COMPSHARE_V1 = 132
    MINIMAX_H3_I2V_COMPSHARE_V1 = 133
    MINIMAX_H3_KEYFRAME_REF_COMPSHARE_V1 = 134
    DIGITAL_HUMAN_MINIMAX_H3_COMPSHARE_V1 = 135

    # MiniMax H3 AutoDL Pro 自托管 ComfyUI（136 起，紧接优云智算段）
    MINIMAX_H3_REFERENCE_AUTODL_PRO_V1 = 136
    MINIMAX_H3_I2V_AUTODL_PRO_V1 = 137

    HAPPYWAN_DASHSCOPE_V1 = 138
    HAPPYWAN_DASHSCOPE_R2V_V1 = 139
    HAPPYWAN_DASHSCOPE_T2V_V1 = 140
    HAPPYWAN_PRIME_DASHSCOPE_V1 = 141
    HAPPYWAN_PRIME_DASHSCOPE_R2V_V1 = 142
    HAPPYWAN_PRIME_DASHSCOPE_T2V_V1 = 143

    GEMINI_NANO_BANANA_3_DUOMI_V1 = 144

    # Wan3.0 AutoDL.Art 转发（i2v / r2v / t2v）
    WAN3_VIDEO_AUTODL_V1 = 145
    WAN3_VIDEO_AUTODL_R2V_V1 = 146
    WAN3_VIDEO_AUTODL_T2V_V1 = 147
    WAN3_VIDEO_PRIME_AUTODL_V1 = 148
    WAN3_VIDEO_PRIME_AUTODL_R2V_V1 = 149
    WAN3_VIDEO_PRIME_AUTODL_T2V_V1 = 150

    # MiniMax H3 智剧一键通（151 起，紧接 Wan3.0 AutoDL 段；任务式托管 API）
    MINIMAX_H3_REFERENCE_YIJIANTONG_V1 = 151
    MINIMAX_H3_I2V_YIJIANTONG_V1 = 152
    MINIMAX_H3_KEYFRAME_REF_YIJIANTONG_V1 = 153
    MINIMAX_H3_CHAR_REPLACE_YIJIANTONG_V1 = 154

    # Seedance 2.6 / 2.6 Flash（155 起，紧接智剧一键通段；火山直连 + TopenRouter 网关）
    SEEDANCE_2_6_VOLCENGINE_V1 = 155
    SEEDANCE_2_6_FLASH_VOLCENGINE_V1 = 156
    SEEDANCE_2_6_TOPENROUTER_V1 = 157
    SEEDANCE_2_6_FLASH_TOPENROUTER_V1 = 158

    # HappyWan / HappyWan Prime TopenRouter 网关（文生、首尾帧、参考生各自独立实现）
    HAPPYWAN_TOPENROUTER_V1 = 159
    HAPPYWAN_TOPENROUTER_R2V_V1 = 160
    HAPPYWAN_TOPENROUTER_T2V_V1 = 161
    HAPPYWAN_PRIME_TOPENROUTER_V1 = 162
    HAPPYWAN_PRIME_TOPENROUTER_R2V_V1 = 163
    HAPPYWAN_PRIME_TOPENROUTER_T2V_V1 = 164

    # 可灵 4.5 Preview 官方（165 起，紧接 HappyWan TopenRouter 段；与 develop 并行开发时 159 已被占用）
    KLING_4_5_PREVIEW_OFFICIAL_V1 = 165

# implementation 字符串到 ID 的映射
IMPLEMENTATION_TO_ID = {
    'sora2_duomi_v1': DriverImplementationId.SORA2_DUOMI_V1,
    'kling_4_5_preview_official_v1': DriverImplementationId.KLING_4_5_PREVIEW_OFFICIAL_V1,
    'kling_duomi_v1': DriverImplementationId.KLING_DUOMI_V1,
    'gemini_duomi_v1': DriverImplementationId.GEMINI_DUOMI_V1,
    'gemini_nano_banana_3_duomi_v1': DriverImplementationId.GEMINI_NANO_BANANA_3_DUOMI_V1,
    'gemini_image_preview_common_v1': DriverImplementationId.GEMINI_IMAGE_PREVIEW_COMMON_V1,
    'gemini_image_preview_site0_v1': DriverImplementationId.GEMINI_IMAGE_PREVIEW_SITE0_V1,
    'gemini_image_preview_site1_v1': DriverImplementationId.GEMINI_IMAGE_PREVIEW_SITE1_V1,
    'gemini_image_preview_site2_v1': DriverImplementationId.GEMINI_IMAGE_PREVIEW_SITE2_V1,
    'gemini_image_preview_site3_v1': DriverImplementationId.GEMINI_IMAGE_PREVIEW_SITE3_V1,
    'gemini_image_preview_site4_v1': DriverImplementationId.GEMINI_IMAGE_PREVIEW_SITE4_V1,
    'gemini_image_preview_site5_v1': DriverImplementationId.GEMINI_IMAGE_PREVIEW_SITE5_V1,
    'veo3_duomi_v1': DriverImplementationId.VEO3_DUOMI_V1,
    'veo3_common_site0_v1': DriverImplementationId.VEO3_COMMON_SITE0_V1,
    'ltx2_runninghub_v1': DriverImplementationId.LTX2_RUNNINGHUB_V1,
    'wan22_runninghub_v1': DriverImplementationId.WAN22_RUNNINGHUB_V1,
    'digital_human_runninghub_v1': DriverImplementationId.DIGITAL_HUMAN_RUNNINGHUB_V1,
    'ltx2_3_with_voice_runninghub_v1': DriverImplementationId.LTX2_3_WITH_VOICE_RUNNINGHUB_V1,
    'vidu_default': DriverImplementationId.VIDU_DEFAULT,
    'vidu_q2': DriverImplementationId.VIDU_Q2,
    'seedream5_volcengine_v1': DriverImplementationId.SEEDREAM5_VOLCENGINE_V1,
    'ltx2.3_runninghub_v1': DriverImplementationId.LTX2_3_RUNNINGHUB_V1,
    'seedance_1_5_pro_volcengine_v1': DriverImplementationId.SEEDANCE_1_5_PRO_VOLCENGINE_V1,
    'seedance_2_0_fast_volcengine_v1': DriverImplementationId.SEEDANCE_2_0_FAST_VOLCENGINE_V1,
    'seedance_2_0_volcengine_v1': DriverImplementationId.SEEDANCE_2_0_VOLCENGINE_V1,
    'seedance_2_0_mini_volcengine_v1': DriverImplementationId.SEEDANCE_2_0_MINI_VOLCENGINE_V1,
    'qwen_multi_angle_runninghub_v1': DriverImplementationId.QWEN_MULTI_ANGLE_RUNNINGHUB_V1,
    'runninghub_ai_app_image_v1': DriverImplementationId.RUNNINGHUB_AI_APP_IMAGE_V1,
    'runninghub_ai_app_moss_v1': DriverImplementationId.RUNNINGHUB_AI_APP_MOSS_V1,
    'veo3_common_site1_v1': DriverImplementationId.VEO3_COMMON_SITE1_V1,
    'duomi_gpt_image_v1': DriverImplementationId.DUOMI_GPT_IMAGE_V1,
    'gpt_image_common_site0_v1': DriverImplementationId.GPT_IMAGE_COMMON_SITE0_V1,
    'gpt_image_common_site1_v1': DriverImplementationId.GPT_IMAGE_COMMON_SITE1_V1,
    'gpt_image_common_site2_v1': DriverImplementationId.GPT_IMAGE_COMMON_SITE2_V1,
    'gpt_image_common_site3_v1': DriverImplementationId.GPT_IMAGE_COMMON_SITE3_V1,
    'gpt_image_common_site4_v1': DriverImplementationId.GPT_IMAGE_COMMON_SITE4_V1,
    'gpt_image_common_site5_v1': DriverImplementationId.GPT_IMAGE_COMMON_SITE5_V1,
    'kling_common_site0_v1': DriverImplementationId.KLING_COMMON_SITE0_V1,
    'kling_common_site1_v1': DriverImplementationId.KLING_COMMON_SITE1_V1,
    'kling_common_site2_v1': DriverImplementationId.KLING_COMMON_SITE2_V1,
    'kling_common_site3_v1': DriverImplementationId.KLING_COMMON_SITE3_V1,
    'kling_common_site4_v1': DriverImplementationId.KLING_COMMON_SITE4_V1,
    'kling_common_site5_v1': DriverImplementationId.KLING_COMMON_SITE5_V1,
    'veo3_common_site2_v1': DriverImplementationId.VEO3_COMMON_SITE2_V1,
    'veo3_common_site3_v1': DriverImplementationId.VEO3_COMMON_SITE3_V1,
    'veo3_common_site4_v1': DriverImplementationId.VEO3_COMMON_SITE4_V1,
    'veo3_common_site5_v1': DriverImplementationId.VEO3_COMMON_SITE5_V1,
    'grok_common_site0_v1': DriverImplementationId.GROK_COMMON_SITE0_V1,
    'grok_common_site1_v1': DriverImplementationId.GROK_COMMON_SITE1_V1,
    'grok_common_site2_v1': DriverImplementationId.GROK_COMMON_SITE2_V1,
    'grok_common_site3_v1': DriverImplementationId.GROK_COMMON_SITE3_V1,
    'grok_common_site4_v1': DriverImplementationId.GROK_COMMON_SITE4_V1,
    'grok_common_site5_v1': DriverImplementationId.GROK_COMMON_SITE5_V1,
    'grok_duomi_v1': DriverImplementationId.GROK_DUOMI_V1,
    'grok_huimengi_v1': DriverImplementationId.GROK_HUIMENGI_V1,
    'happy_horse_dashscope_v1': DriverImplementationId.HAPPY_HORSE_DASHSCOPE_V1,
    'happy_horse_dashscope_r2v_v1': DriverImplementationId.HAPPY_HORSE_DASHSCOPE_R2V_V1,
    'happy_horse_dashscope_t2v_v1': DriverImplementationId.HAPPY_HORSE_DASHSCOPE_T2V_V1,
    'seedream5_volcengine_oversea_v1': DriverImplementationId.SEEDREAM5_VOLCENGINE_OVERSEA_V1,
    'seedance_2_0_fast_volcengine_oversea_v1': DriverImplementationId.SEEDANCE_2_0_FAST_VOLCENGINE_OVERSEA_V1,
    'seedance_2_0_volcengine_oversea_v1': DriverImplementationId.SEEDANCE_2_0_VOLCENGINE_OVERSEA_V1,
    'seedance_2_0_mini_volcengine_oversea_v1': DriverImplementationId.SEEDANCE_2_0_MINI_VOLCENGINE_OVERSEA_V1,
    'seedance_2_0_fast_kkidc_v1': DriverImplementationId.SEEDANCE_2_0_FAST_KKIDC_V1,
    'seedance_2_0_kkidc_v1': DriverImplementationId.SEEDANCE_2_0_KKIDC_V1,
    'seedance_2_0_mini_kkidc_v1': DriverImplementationId.SEEDANCE_2_0_MINI_KKIDC_V1,
    'seedance_2_0_fast_huimengi_v1': DriverImplementationId.SEEDANCE_2_0_FAST_HUIMENGI_V1,
    'seedance_2_0_huimengi_v1': DriverImplementationId.SEEDANCE_2_0_HUIMENGI_V1,
    'seedance_2_0_mini_huimengi_v1': DriverImplementationId.SEEDANCE_2_0_MINI_HUIMENGI_V1,
    'seedance_2_5_volcengine_v1': DriverImplementationId.SEEDANCE_2_5_VOLCENGINE_V1,
    'seedance_2_5_huimengi_v1': DriverImplementationId.SEEDANCE_2_5_HUIMENGI_V1,
    'seedance_2_0_fast_topenrouter_v1': DriverImplementationId.SEEDANCE_2_0_FAST_TOPENROUTER_V1,
    'seedance_2_0_topenrouter_v1': DriverImplementationId.SEEDANCE_2_0_TOPENROUTER_V1,
    'seedance_2_0_mini_topenrouter_v1': DriverImplementationId.SEEDANCE_2_0_MINI_TOPENROUTER_V1,
    'seedance_2_5_topenrouter_v1': DriverImplementationId.SEEDANCE_2_5_TOPENROUTER_V1,
    'seedance_2_5_flash_topenrouter_v1': DriverImplementationId.SEEDANCE_2_5_FLASH_TOPENROUTER_V1,
    'seedance_2_5_flash_volcengine_v1': DriverImplementationId.SEEDANCE_2_5_FLASH_VOLCENGINE_V1,
    'seedance_2_6_volcengine_v1': DriverImplementationId.SEEDANCE_2_6_VOLCENGINE_V1,
    'seedance_2_6_flash_volcengine_v1': DriverImplementationId.SEEDANCE_2_6_FLASH_VOLCENGINE_V1,
    'seedance_2_6_topenrouter_v1': DriverImplementationId.SEEDANCE_2_6_TOPENROUTER_V1,
    'seedance_2_6_flash_topenrouter_v1': DriverImplementationId.SEEDANCE_2_6_FLASH_TOPENROUTER_V1,
    'minimax_h3_runninghub_v1': DriverImplementationId.MINIMAX_H3_RUNNINGHUB_V1,
    'minimax_h3_turbo_runninghub_v1': DriverImplementationId.MINIMAX_H3_TURBO_RUNNINGHUB_V1,
    'minimax_h3_reference_runninghub_v1': DriverImplementationId.MINIMAX_H3_REFERENCE_RUNNINGHUB_V1,
    'minimax_h3_text_runninghub_v1': DriverImplementationId.MINIMAX_H3_TEXT_RUNNINGHUB_V1,
    'minimax_h3_keyframe_ref_runninghub_v1': DriverImplementationId.MINIMAX_H3_KEYFRAME_REF_RUNNINGHUB_V1,
    'minimax_h3_reference_autodl_v1': DriverImplementationId.MINIMAX_H3_REFERENCE_AUTODL_V1,
    'minimax_h3_first_last_autodl_v1': DriverImplementationId.MINIMAX_H3_FIRST_LAST_AUTODL_V1,
    'minimax_h3_character_replace_autodl_v1': DriverImplementationId.MINIMAX_H3_CHAR_REPLACE_AUTODL_V1,
    'minimax_h3_chenyu_v1': DriverImplementationId.MINIMAX_H3_CHENYU_V1,
    'minimax_h3_reference_xiangongyun_v1': DriverImplementationId.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1,
    'minimax_h3_i2v_xiangongyun_v1': DriverImplementationId.MINIMAX_H3_I2V_XIANGONGYUN_V1,
    'minimax_h3_keyframe_ref_xiangongyun_v1': DriverImplementationId.MINIMAX_H3_KEYFRAME_REF_XIANGONGYUN_V1,
    'digital_human_minimax_h3_xiangongyun_v1': DriverImplementationId.DIGITAL_HUMAN_MINIMAX_H3_XIANGONGYUN_V1,
    'minimax_h3_reference_compshare_v1': DriverImplementationId.MINIMAX_H3_REFERENCE_COMPSHARE_V1,
    'minimax_h3_i2v_compshare_v1': DriverImplementationId.MINIMAX_H3_I2V_COMPSHARE_V1,
    'minimax_h3_keyframe_ref_compshare_v1': DriverImplementationId.MINIMAX_H3_KEYFRAME_REF_COMPSHARE_V1,
    'digital_human_minimax_h3_compshare_v1': DriverImplementationId.DIGITAL_HUMAN_MINIMAX_H3_COMPSHARE_V1,
    'minimax_h3_reference_autodl_pro_v1': DriverImplementationId.MINIMAX_H3_REFERENCE_AUTODL_PRO_V1,
    'minimax_h3_i2v_autodl_pro_v1': DriverImplementationId.MINIMAX_H3_I2V_AUTODL_PRO_V1,
    'minimax_h3_reference_yijiantong_v1': DriverImplementationId.MINIMAX_H3_REFERENCE_YIJIANTONG_V1,
    'minimax_h3_i2v_yijiantong_v1': DriverImplementationId.MINIMAX_H3_I2V_YIJIANTONG_V1,
    'minimax_h3_keyframe_ref_yijiantong_v1': DriverImplementationId.MINIMAX_H3_KEYFRAME_REF_YIJIANTONG_V1,
    'minimax_h3_character_replace_yijiantong_v1': DriverImplementationId.MINIMAX_H3_CHAR_REPLACE_YIJIANTONG_V1,
    'digital_human_minimax_h3_runninghub_v1': DriverImplementationId.DIGITAL_HUMAN_MINIMAX_H3_RUNNINGHUB_V1,
    'wan3_video_dashscope_v1': DriverImplementationId.WAN3_VIDEO_DASHSCOPE_V1,
    'wan3_video_dashscope_r2v_v1': DriverImplementationId.WAN3_VIDEO_DASHSCOPE_R2V_V1,
    'wan3_video_dashscope_t2v_v1': DriverImplementationId.WAN3_VIDEO_DASHSCOPE_T2V_V1,
    'wan3_video_prime_dashscope_v1': DriverImplementationId.WAN3_VIDEO_PRIME_DASHSCOPE_V1,
    'wan3_video_prime_dashscope_r2v_v1': DriverImplementationId.WAN3_VIDEO_PRIME_DASHSCOPE_R2V_V1,
    'wan3_video_prime_dashscope_t2v_v1': DriverImplementationId.WAN3_VIDEO_PRIME_DASHSCOPE_T2V_V1,
    'wan3_video_autodl_v1': DriverImplementationId.WAN3_VIDEO_AUTODL_V1,
    'wan3_video_autodl_r2v_v1': DriverImplementationId.WAN3_VIDEO_AUTODL_R2V_V1,
    'wan3_video_autodl_t2v_v1': DriverImplementationId.WAN3_VIDEO_AUTODL_T2V_V1,
    'wan3_video_prime_autodl_v1': DriverImplementationId.WAN3_VIDEO_PRIME_AUTODL_V1,
    'wan3_video_prime_autodl_r2v_v1': DriverImplementationId.WAN3_VIDEO_PRIME_AUTODL_R2V_V1,
    'wan3_video_prime_autodl_t2v_v1': DriverImplementationId.WAN3_VIDEO_PRIME_AUTODL_T2V_V1,
    'happywan_dashscope_v1': DriverImplementationId.HAPPYWAN_DASHSCOPE_V1,
    'happywan_dashscope_r2v_v1': DriverImplementationId.HAPPYWAN_DASHSCOPE_R2V_V1,
    'happywan_dashscope_t2v_v1': DriverImplementationId.HAPPYWAN_DASHSCOPE_T2V_V1,
    'happywan_prime_dashscope_v1': DriverImplementationId.HAPPYWAN_PRIME_DASHSCOPE_V1,
    'happywan_prime_dashscope_r2v_v1': DriverImplementationId.HAPPYWAN_PRIME_DASHSCOPE_R2V_V1,
    'happywan_prime_dashscope_t2v_v1': DriverImplementationId.HAPPYWAN_PRIME_DASHSCOPE_T2V_V1,
    'happywan_topenrouter_v1': DriverImplementationId.HAPPYWAN_TOPENROUTER_V1,
    'happywan_topenrouter_r2v_v1': DriverImplementationId.HAPPYWAN_TOPENROUTER_R2V_V1,
    'happywan_topenrouter_t2v_v1': DriverImplementationId.HAPPYWAN_TOPENROUTER_T2V_V1,
    'happywan_prime_topenrouter_v1': DriverImplementationId.HAPPYWAN_PRIME_TOPENROUTER_V1,
    'happywan_prime_topenrouter_r2v_v1': DriverImplementationId.HAPPYWAN_PRIME_TOPENROUTER_R2V_V1,
    'happywan_prime_topenrouter_t2v_v1': DriverImplementationId.HAPPYWAN_PRIME_TOPENROUTER_T2V_V1,
    'vidu_q3_i2v_turbo_v1': DriverImplementationId.VIDU_Q3_I2V_TURBO_V1,
    'vidu_q3_i2v_pro_v1': DriverImplementationId.VIDU_Q3_I2V_PRO_V1,
    'vidu_q3_r2v_turbo_v1': DriverImplementationId.VIDU_Q3_R2V_TURBO_V1,
    'vidu_q3_r2v_pro_v1': DriverImplementationId.VIDU_Q3_R2V_PRO_V1,
    'vidu_q3_t2v_turbo_v1': DriverImplementationId.VIDU_Q3_T2V_TURBO_V1,
    'vidu_q3_t2v_pro_v1': DriverImplementationId.VIDU_Q3_T2V_PRO_V1,
    'duomi_gpt_image_2_5_sunburst_v1': DriverImplementationId.DUOMI_GPT_IMAGE_2_5_SUNBURST_V1,
    'duomi_gpt_image_2_5_flare_v1': DriverImplementationId.DUOMI_GPT_IMAGE_2_5_FLARE_V1,
    'gpt_image_2_5_common_sunburst_site0_v1': DriverImplementationId.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE0_V1,
    'gpt_image_2_5_common_sunburst_site1_v1': DriverImplementationId.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE1_V1,
    'gpt_image_2_5_common_sunburst_site2_v1': DriverImplementationId.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE2_V1,
    'gpt_image_2_5_common_sunburst_site3_v1': DriverImplementationId.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE3_V1,
    'gpt_image_2_5_common_sunburst_site4_v1': DriverImplementationId.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE4_V1,
    'gpt_image_2_5_common_sunburst_site5_v1': DriverImplementationId.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE5_V1,
    'gpt_image_2_5_common_flare_site0_v1': DriverImplementationId.GPT_IMAGE_2_5_COMMON_FLARE_SITE0_V1,
    'gpt_image_2_5_common_flare_site1_v1': DriverImplementationId.GPT_IMAGE_2_5_COMMON_FLARE_SITE1_V1,
    'gpt_image_2_5_common_flare_site2_v1': DriverImplementationId.GPT_IMAGE_2_5_COMMON_FLARE_SITE2_V1,
    'gpt_image_2_5_common_flare_site3_v1': DriverImplementationId.GPT_IMAGE_2_5_COMMON_FLARE_SITE3_V1,
    'gpt_image_2_5_common_flare_site4_v1': DriverImplementationId.GPT_IMAGE_2_5_COMMON_FLARE_SITE4_V1,
    'gpt_image_2_5_common_flare_site5_v1': DriverImplementationId.GPT_IMAGE_2_5_COMMON_FLARE_SITE5_V1,
    'duomi_gpt_image_2_6_sunburst_v1': DriverImplementationId.DUOMI_GPT_IMAGE_2_6_SUNBURST_V1,
    'duomi_gpt_image_2_6_flare_v1': DriverImplementationId.DUOMI_GPT_IMAGE_2_6_FLARE_V1,
    'gpt_image_2_6_common_sunburst_site0_v1': DriverImplementationId.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE0_V1,
    'gpt_image_2_6_common_sunburst_site1_v1': DriverImplementationId.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE1_V1,
    'gpt_image_2_6_common_sunburst_site2_v1': DriverImplementationId.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE2_V1,
    'gpt_image_2_6_common_sunburst_site3_v1': DriverImplementationId.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE3_V1,
    'gpt_image_2_6_common_sunburst_site4_v1': DriverImplementationId.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE4_V1,
    'gpt_image_2_6_common_sunburst_site5_v1': DriverImplementationId.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE5_V1,
    'gpt_image_2_6_common_flare_site0_v1': DriverImplementationId.GPT_IMAGE_2_6_COMMON_FLARE_SITE0_V1,
    'gpt_image_2_6_common_flare_site1_v1': DriverImplementationId.GPT_IMAGE_2_6_COMMON_FLARE_SITE1_V1,
    'gpt_image_2_6_common_flare_site2_v1': DriverImplementationId.GPT_IMAGE_2_6_COMMON_FLARE_SITE2_V1,
    'gpt_image_2_6_common_flare_site3_v1': DriverImplementationId.GPT_IMAGE_2_6_COMMON_FLARE_SITE3_V1,
    'gpt_image_2_6_common_flare_site4_v1': DriverImplementationId.GPT_IMAGE_2_6_COMMON_FLARE_SITE4_V1,
    'gpt_image_2_6_common_flare_site5_v1': DriverImplementationId.GPT_IMAGE_2_6_COMMON_FLARE_SITE5_V1,
    'video_watermark_runninghub_v1': DriverImplementationId.VIDEO_WATERMARK_RUNNINGHUB_V1,
    'video_enhance_runninghub_v1': DriverImplementationId.VIDEO_ENHANCE_RUNNINGHUB_V1,
}

# implementation ID 到字符串的映射
IMPLEMENTATION_FROM_ID = {v: k for k, v in IMPLEMENTATION_TO_ID.items()}


def _user_module_binding_service():
    """惰性解析用户模块绑定服务模块（恒为主仓版，分流层已移除）。

    惰性导入避免 config -> services 顶层循环依赖。两侧实现历史上读同一张绑定表
    （UserModuleTaskBindingModel）、implementation_id 来自 DB 跨侧一致，且
    enterprise 旧版绑定加载已被 services.user_module_bootstrap 的迁移期 shim
    中和（绑定只由主仓侧加载），恒读主仓版安全。
    """
    from services import user_module_binding_service

    return user_module_binding_service


def get_implementation_id(name: str) -> int:
    """获取 implementation 的 ID，不存在返回 0。

    静态映射未命中时兜底查询用户模块动态实现方注册表（由绑定服务维护）。
    """
    impl_id = IMPLEMENTATION_TO_ID.get(name)
    if impl_id:
        return impl_id
    try:
        return _user_module_binding_service().get_dynamic_impl_id(name) or 0
    except Exception:
        return 0


def get_implementation_name(id: int) -> str:
    """根据 ID 获取 implementation 名称，不存在返回 'unknown'。

    静态映射未命中时兜底查询用户模块动态实现方注册表（由绑定服务维护）。
    未知 ID 常见于动态绑定尚未在本进程重载（调度器 60 秒周期），打告警便于定位。
    """
    impl_name = IMPLEMENTATION_FROM_ID.get(id)
    if impl_name:
        return impl_name
    try:
        impl_name = _user_module_binding_service().get_dynamic_impl_name(id)
        if impl_name:
            return impl_name
    except Exception:
        # 测试环境可能缺依赖，保持静默按未知处理
        return 'unknown'
    logger.warning("get_implementation_name: 未知实现方 ID %s（可能为动态绑定尚未在本进程重载）", id)
    return 'unknown'


def is_runninghub_implementation(implementation) -> bool:
    """实现方是否 RunningHub 供应商（实现方级判定，跨供应商挂载的正确口径）。

    implementation 可传实现方名称字符串或实现方 ID。未知实现方 / 用户模块动态
    实现方返回 False（后者不在此注册表，且必然不走 RunningHub 密钥池/槽位——
    历史上曾因按任务类型判定被误注入池密钥，见 visual_task 401 事故）。
    """
    if isinstance(implementation, str):
        impl_name = implementation
    else:
        impl_name = get_implementation_name(implementation) if implementation else ''
    if not impl_name or impl_name == 'unknown':
        return False
    # 用户模块契约常量惰性导入：config.constant 模块级依赖本模块（TaskProvider），
    # 反向顶层 import 会循环；且主仓核心不应模块级依赖用户模块契约常量
    try:
        from config.constant import USER_MODULE_IMPL_NAME_PREFIX
        if impl_name.startswith(USER_MODULE_IMPL_NAME_PREFIX):
            return False
    except Exception:
        pass
    return UnifiedConfigRegistry.get_implementation_provider(impl_name) == TaskProvider.RUNNINGHUB


def is_runninghub_task(ai_tool, impl_name: Optional[str] = None) -> bool:
    """任务实际执行是否走 RunningHub 供应商（实现方级判定）。

    Args:
        ai_tool: AITool 对象（鸭子类型，需有 type；implementation 可缺省）
        impl_name: 实际执行实现方名称。提交/轮询路径应传 driver.driver_name
            （即真实发上游请求的实现方，优先于 ai_tool.implementation 记录值）。

    实现方未确定（impl_name 未传且 ai_tool.implementation 未记录/未知）时回退
    任务类型 provider——入队预占槽位场景实现方尚未选出，只能按任务类型默认供应
    商预估；若后续实际切到非 RunningHub 实现方，槽位由释放路径无条件回收，不泄漏。
    """
    if impl_name is None:
        recorded = getattr(ai_tool, 'implementation', None)
        impl_name = recorded if isinstance(recorded, str) else (
            get_implementation_name(recorded) if recorded else '')
    if not impl_name or impl_name == 'unknown':
        # 惰性导入避免循环依赖（config.constant 顶层 import 本模块）
        from config.constant import RUNNINGHUB_TASK_TYPES
        return getattr(ai_tool, 'type', 0) in RUNNINGHUB_TASK_TYPES
    return is_runninghub_implementation(impl_name)


# ============ 业务驱动名称常量 ============
class DriverKey:
    """业务驱动名称（任务类型到实现方的桥梁，用于 implementation_power 表的 driver_key 列）"""
    _CONSTANT_GROUP = True
    # Sora2 相关
    SORA2_TEXT_TO_VIDEO = 'sora2_text_to_video'
    SORA2_IMAGE_TO_VIDEO = 'sora2_image_to_video'

    # Kling 相关
    KLING_IMAGE_TO_VIDEO = 'kling_image_to_video'
    KLING_4_5_PREVIEW = 'kling_4_5_preview'

    # Gemini 相关
    GEMINI_IMAGE_EDIT = 'gemini_image_edit'
    GEMINI_IMAGE_EDIT_PRO = 'gemini_image_edit_pro'
    GEMINI_3_1_FLASH_IMAGE_EDIT = 'gemini_3_1_flash_image_edit'
    NANO_BANANA_2_1_IMAGE_EDIT = 'nano_banana_2_1_image_edit'
    NANO_BANANA_3_IMAGE_EDIT = 'nano_banana_3_image_edit'

    # VEO3 相关
    VEO3_IMAGE_TO_VIDEO = 'veo3_image_to_video'

    # LTX2 相关
    LTX2_IMAGE_TO_VIDEO = 'ltx2_image_to_video'
    LTX2_3_IMAGE_TO_VIDEO = 'ltx2_3_image_to_video'

    # MiniMax H3 相关
    MINIMAX_H3_IMAGE_TO_VIDEO = 'minimax_h3_image_to_video'
    MINIMAX_H3_REFERENCE_TO_VIDEO = 'minimax_h3_reference_to_video'
    MINIMAX_H3_TEXT_TO_VIDEO = 'minimax_h3_text_to_video'
    MINIMAX_H3_KEYFRAME_REF_TO_VIDEO = 'minimax_h3_keyframe_ref_to_video'

    # Wan22 相关
    WAN22_IMAGE_TO_VIDEO = 'wan22_image_to_video'

    # Vidu 相关
    VIDU_IMAGE_TO_VIDEO = 'vidu_image_to_video'
    VIDU_Q2_IMAGE_TO_VIDEO = 'vidu_q2_image_to_video'
    VIDU_Q3_IMAGE_TO_VIDEO = 'vidu_q3_image_to_video'
    VIDU_Q3_REFERENCE_TO_VIDEO = 'vidu_q3_reference_to_video'
    VIDU_Q3_TEXT_TO_VIDEO = 'vidu_q3_text_to_video'

    # 数字人
    DIGITAL_HUMAN = 'digital_human'
    DIGITAL_HUMAN_LTX2_3_VOICE = 'digital_human_ltx2_3_voice'
    DIGITAL_HUMAN_MINIMAX_H3 = 'digital_human_minimax_h3'

    # 视频去水印
    VIDEO_WATERMARK_REMOVE = 'video_watermark_remove'

    # 视频高清修复
    VIDEO_ENHANCE = 'video_enhance'

    # 视频编辑（人物替换等，视频进视频出）
    VIDEO_CHARACTER_REPLACE = 'video_character_replace'

    # Qwen Multi-Angle
    QWEN_MULTI_ANGLE_IMAGE_EDIT = 'qwen_multi_angle_image_edit'

    # Qwen Image Edit
    QWEN_IMAGE_EDIT = 'qwen_image_edit'

    # qwenimage2.1（同一工作流支持图片编辑与文生图）
    QWEN_2_1_IMAGE = 'qwen_2_1_image'

    # moss 文生图（仅文生图，不支持图片编辑与宫格）
    MOSS_IMAGE = 'moss_image'

    # 文生图
    SEEDREAM_TEXT_TO_IMAGE = 'seedream_text_to_image'
    GPT_IMAGE_2 = 'gpt_image_2'
    GPT_IMAGE_2_5_SUNBURST = 'gpt_image_2_5_sunburst'
    GPT_IMAGE_2_5_FLARE = 'gpt_image_2_5_flare'
    GPT_IMAGE_2_6_SUNBURST = 'gpt_image_2_6_sunburst'
    GPT_IMAGE_2_6_FLARE = 'gpt_image_2_6_flare'
    Z_INDEX_IMAGE_EDIT = 'z_index_image_edit'

    # Seedance 图生视频
    SEEDANCE_1_5_PRO_IMAGE_TO_VIDEO = 'seedance_1_5_pro_image_to_video'
    SEEDANCE_2_0_FAST_IMAGE_TO_VIDEO = 'seedance_2_0_fast_image_to_video'
    SEEDANCE_2_0_IMAGE_TO_VIDEO = 'seedance_2_0_image_to_video'
    SEEDANCE_2_0_MINI_IMAGE_TO_VIDEO = 'seedance_2_0_mini_image_to_video'
    SEEDANCE_2_5_IMAGE_TO_VIDEO = 'seedance_2_5_image_to_video'
    SEEDANCE_2_5_FLASH_IMAGE_TO_VIDEO = 'seedance_2_5_flash_image_to_video'
    SEEDANCE_2_6_IMAGE_TO_VIDEO = 'seedance_2_6_image_to_video'
    SEEDANCE_2_6_FLASH_IMAGE_TO_VIDEO = 'seedance_2_6_flash_image_to_video'

    # Grok 图生视频
    GROK_IMAGE_TO_VIDEO = 'grok_image_to_video'

    # Happy Horse 图生视频
    HAPPY_HORSE_IMAGE_TO_VIDEO = 'happy_horse_image_to_video'

    # Happy Horse 参考生视频
    HAPPY_HORSE_REFERENCE_TO_VIDEO = 'happy_horse_reference_to_video'

    # Happy Horse 文生视频
    HAPPY_HORSE_TEXT_TO_VIDEO = 'happy_horse_text_to_video'

    # Wan3.0 图生视频
    WAN3_IMAGE_TO_VIDEO = 'wan3_image_to_video'

    # Wan3.0 参考生视频
    WAN3_REFERENCE_TO_VIDEO = 'wan3_reference_to_video'

    # Wan3.0 文生视频
    WAN3_TEXT_TO_VIDEO = 'wan3_text_to_video'

    HAPPYWAN_IMAGE_TO_VIDEO = 'happywan_image_to_video'
    HAPPYWAN_REFERENCE_TO_VIDEO = 'happywan_reference_to_video'
    HAPPYWAN_TEXT_TO_VIDEO = 'happywan_text_to_video'
    HAPPYWAN_PRIME_IMAGE_TO_VIDEO = 'happywan_prime_image_to_video'
    HAPPYWAN_PRIME_REFERENCE_TO_VIDEO = 'happywan_prime_reference_to_video'
    HAPPYWAN_PRIME_TEXT_TO_VIDEO = 'happywan_prime_text_to_video'


# ============ 走 param_prepare 人脸遮盖预处理的 Seedance 任务 DriverKey 集合 ============
# 单一事实来源：server.py 闸门与 PipelineDriverFactory 均通过此集合判断
# 让某 Seedance 模型走人脸遮盖预处理，只需在此追加对应 DriverKey
SEEDANCE_FACE_MASK_DRIVER_KEYS = frozenset({
    DriverKey.SEEDANCE_2_0_IMAGE_TO_VIDEO,
    DriverKey.SEEDANCE_2_0_FAST_IMAGE_TO_VIDEO,
    DriverKey.SEEDANCE_2_0_MINI_IMAGE_TO_VIDEO,
    DriverKey.SEEDANCE_2_5_IMAGE_TO_VIDEO,
    DriverKey.SEEDANCE_2_5_FLASH_IMAGE_TO_VIDEO,
    DriverKey.SEEDANCE_2_6_IMAGE_TO_VIDEO,
    DriverKey.SEEDANCE_2_6_FLASH_IMAGE_TO_VIDEO,
})


# ============ 营销视频克隆允许的任务 DriverKey 集合 ============
# 单一事实来源：前端 supports_video_clone、智能体 [用户视频偏好]、SOP 白名单均以此为准
# 让某模型进入视频克隆白名单，只需在此追加对应 DriverKey
VIDEO_CLONE_DRIVER_KEYS = frozenset({
    DriverKey.SEEDANCE_2_0_IMAGE_TO_VIDEO,
    DriverKey.SEEDANCE_2_0_FAST_IMAGE_TO_VIDEO,
    DriverKey.SEEDANCE_2_0_MINI_IMAGE_TO_VIDEO,
    DriverKey.SEEDANCE_2_5_IMAGE_TO_VIDEO,
    DriverKey.SEEDANCE_2_5_FLASH_IMAGE_TO_VIDEO,
    DriverKey.SEEDANCE_2_6_IMAGE_TO_VIDEO,
    DriverKey.SEEDANCE_2_6_FLASH_IMAGE_TO_VIDEO,
    DriverKey.MINIMAX_H3_REFERENCE_TO_VIDEO,
    DriverKey.WAN3_REFERENCE_TO_VIDEO,
})

# 用户选了同系列但不支持参考视频的模型时，视频克隆落到可克隆型号
VIDEO_CLONE_FAMILY_FALLBACK = {
    DriverKey.MINIMAX_H3_IMAGE_TO_VIDEO: DriverKey.MINIMAX_H3_REFERENCE_TO_VIDEO,
    DriverKey.WAN3_TEXT_TO_VIDEO: DriverKey.WAN3_REFERENCE_TO_VIDEO,
}


def resolve_video_clone_task_config(task_id):
    """将用户选择的视频模型解析为可做视频克隆/参考生视频的任务配置。

    - 已在 VIDEO_CLONE_DRIVER_KEYS 中：原样返回
    - 同系列有克隆型号（如 MiniMax H3 首尾帧 → MiniMax H3 参考生视频）：返回克隆型号
    - 其他：返回原配置（调用方再做能力校验）
    """
    if task_id in (None, ''):
        return None
    try:
        normalized_id = int(task_id)
    except (TypeError, ValueError):
        return None
    config = UnifiedConfigRegistry.get_by_id(normalized_id)
    if config is None:
        return None
    if config.key in VIDEO_CLONE_DRIVER_KEYS:
        return config
    fallback_key = VIDEO_CLONE_FAMILY_FALLBACK.get(config.key)
    if fallback_key:
        fallback = UnifiedConfigRegistry.get_by_key(fallback_key)
        if fallback is not None:
            return fallback
    return config


def pick_request_video_clone_snapshot(snapshots: Optional[Dict[str, Any]], determined_mode: str):
    """从任务快照里选出本次应使用的视频模型。

    参考生视频槽若只是页面初始化留下的默认值（model_source=preference），
    而用户刚在界面选了可克隆模型（model_source=request），优先用后者。
    """
    if not snapshots:
        return None
    r2v = snapshots.get('video.reference_to_video')
    i2v = snapshots.get('video.image_to_video')
    t2v = snapshots.get('video.text_to_video')
    if determined_mode == 'reference_to_video':
        for snap in (r2v, i2v, t2v):
            if not isinstance(snap, dict) or snap.get('model_source') != 'request':
                continue
            if snap.get('task_id') in (None, ''):
                continue
            resolved = resolve_video_clone_task_config(snap.get('task_id'))
            if resolved is not None and resolved.key in VIDEO_CLONE_DRIVER_KEYS:
                picked = dict(snap)
                picked['task_id'] = int(resolved.id)
                picked['model_key'] = resolved.key
                picked['model_name'] = resolved.name
                return picked
        if isinstance(r2v, dict):
            return dict(r2v)
        if isinstance(i2v, dict):
            return dict(i2v)
        if isinstance(t2v, dict):
            return dict(t2v)
        return None
    if determined_mode == 'text_to_video':
        if isinstance(t2v, dict):
            return dict(t2v)
        return dict(i2v) if isinstance(i2v, dict) else None
    if isinstance(i2v, dict):
        return dict(i2v)
    return dict(t2v) if isinstance(t2v, dict) else None


# ============ Agent 相关常量 ============
ASK_USER_MAX_CONSECUTIVE_FAILS = 3  # ask_user 连续失败上限（不含超时），超过则终止任务
COMPUTING_POWER_CHECK_THRESHOLD = 1  # Agent 循环算力检查阈值，低于此值停止任务
# LLM 欠费熔断：每次付费 LLM 调用前检查用户算力余额，低于阈值直接拒绝本次调用。
# 背景：token 计费是后付费（task/token_task.py 扣减无下限），余额可被长任务
# （分段拆分/Agent 循环）扣穿为负。在 LLM 客户端统一入口拦截后，
# 损失被限制在"熔断前最后一次在途调用"，不会再无限穿透。
LLM_ARREARS_BREAKER_ENABLED = True
LLM_ARREARS_BREAKER_THRESHOLD = 1  # 余额低于该值时拒绝发起新的 LLM 调用（与 Agent 循环阈值一致）
AGENT_POWER_CONFIRM_THRESHOLD = 35  # 用户未自定义时的软阈值：本次/本轮累计超过才确认
AGENT_POWER_CONFIRM_HARD_THRESHOLD = 200  # 「本次对话不再询问」后仍强制确认的硬阈值
# 单次任务算力消耗上限（PowerBudget）：任务启动时快照余额，PM/专家循环逐迭代核对，
# 累计消耗达到上限自动暂停任务（充值或调高上限后发送新消息可继续）。
# 背景见 docs/backend/incidents/2026-09-01 与 2026-09-26：无人应答时
# ask_user「提问→300s 超时→LLM 重试」可无限空转扣费，余额熔断（阈值 1）兜底太晚。
AGENT_POWER_BUDGET_DEFAULT = 200  # 用户未自定义时的默认上限；0 表示不限制


# ============ 任务类型 ID 常量 ============
class TaskTypeId:
    """任务类型 ID（对应 ai_tools/tasks 表的 type 字段，每个任务类型有唯一的数字 ID）"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'GEMINI_2_5_FLASH_IMAGE': 'Gemini 2.5 Flash 图片编辑',
        'GEMINI_3_PRO_IMAGE': 'Gemini 3 Pro 图片编辑',
        'GEMINI_3_1_FLASH_IMAGE': 'Gemini 3.1 Flash 图片编辑',
        'NANO_BANANA_2_1_IMAGE': 'Nano Banana 2.1 图片编辑',
        'NANO_BANANA_3_IMAGE': 'Nano Banana 3 图片编辑',
        'SEEDREAM_TEXT_TO_IMAGE': 'Seedream 5.0 文生图',
        'SEEDREAM_4_5_IMAGE': 'Seedream 4.5 图片编辑',
        'SEEDREAM_5_0_PRO': 'Seedream 5.0 Pro 文生图',
        'SEEDREAM_5_5_IMAGE': 'Seedream 5.5 文生图',
        'QWEN_MULTI_ANGLE_IMAGE': 'Qwen 多角度图片编辑',
        'QWEN_IMAGE_EDIT': 'Qwen Image Edit',
        'QWEN_2_1_IMAGE': 'qwenimage2.1',
        'MOSS_IMAGE': 'moss 文生图',
        'GPT_IMAGE_2': 'GPT Image 2 文生图',
        'GPT_IMAGE_2_EDIT': 'GPT Image 2 图片编辑',
        'GPT_IMAGE_2_5_SUNBURST': 'GPT Image 2.5 Sunburst 图片编辑',
        'GPT_IMAGE_2_5_FLARE': 'GPT Image 2.5 Flare 图片编辑',
        'GPT_IMAGE_2_6_SUNBURST': 'GPT Image 2.6 Sunburst 图片编辑',
        'GPT_IMAGE_2_6_FLARE': 'GPT Image 2.6 Flare 图片编辑',
        'Z_INDEX_IMAGE_EDIT': 'Z-index 图片编辑',
        'SORA2_TEXT_TO_VIDEO': 'Sora2 文生视频',
        'SORA2_IMAGE_TO_VIDEO': 'Sora2 图生视频',
        'LTX2_IMAGE_TO_VIDEO': 'LTX2.0 图生视频',
        'LTX2_3_IMAGE_TO_VIDEO': 'LTX2.3 图生视频',
        'WAN22_IMAGE_TO_VIDEO': 'Wan2.2 图生视频',
        'KLING_IMAGE_TO_VIDEO': '可灵图生视频',
        'KLING_4_5_PREVIEW': '可灵 4.5 Preview 文生/图生视频',
        'VIDU_IMAGE_TO_VIDEO': 'Vidu 图生视频',
        'VEO3_IMAGE_TO_VIDEO': 'VEO3.1 图生视频',
        'VIDU_Q2_IMAGE_TO_VIDEO': 'Vidu Q2 图生视频',
        'SEEDANCE_1_5_PRO_IMAGE_TO_VIDEO': 'Seedance 1.5 Pro 图生视频',
        'SEEDANCE_2_0_FAST_IMAGE_TO_VIDEO': 'Seedance 2.0 Fast 图生视频',
        'SEEDANCE_2_0_IMAGE_TO_VIDEO': 'Seedance 2.0 图生视频',
        'SEEDANCE_2_0_MINI_IMAGE_TO_VIDEO': 'Seedance 2.0 Mini 图生视频',
        'SEEDANCE_2_5_IMAGE_TO_VIDEO': 'Seedance 2.5 图生视频',
        'SEEDANCE_2_5_FLASH_IMAGE_TO_VIDEO': 'Seedance 2.5 Flash 图生视频',
        'SEEDANCE_2_6_IMAGE_TO_VIDEO': 'Seedance 2.6 图生视频',
        'SEEDANCE_2_6_FLASH_IMAGE_TO_VIDEO': 'Seedance 2.6 Flash 图生视频',
        'GROK_IMAGE_TO_VIDEO': 'Grok 图生视频',
        'HAPPY_HORSE_IMAGE_TO_VIDEO': 'Happy Horse 图生视频',
        'HAPPY_HORSE_REFERENCE_TO_VIDEO': 'Happy Horse 参考生视频',
        'HAPPY_HORSE_TEXT_TO_VIDEO': 'Happy Horse 文生视频',
        'IMAGE_ENHANCE': '图片高清放大',
        'VIDEO_ENHANCE': 'AI视频高清修复',
        'CHARACTER_CARD': '创建角色卡',
        'AUDIO_GENERATE': '音频生成',
        'DIGITAL_HUMAN': '数字人生成',
        'DIGITAL_HUMAN_LTX2_3_VOICE': '数字人LTX2.3 With Voice',
        'DIGITAL_HUMAN_MINIMAX_H3': '数字人 MiniMax H3',
        'VIDEO_WATERMARK_REMOVE': '视频去水印',
        'MINIMAX_H3_IMAGE_TO_VIDEO': 'MiniMax H3 图生视频',
        'MINIMAX_H3_REFERENCE_TO_VIDEO': 'MiniMax H3 参考生视频',
        'MINIMAX_H3_TEXT_TO_VIDEO': 'MiniMax H3 文生视频',
        'MINIMAX_H3_KEYFRAME_REF_TO_VIDEO': 'MiniMax H3 首帧参考生视频',
        'WAN3_IMAGE_TO_VIDEO': '万相3.0 图生视频',
        'WAN3_REFERENCE_TO_VIDEO': '万相3.0 参考生视频',
        'WAN3_TEXT_TO_VIDEO': '万相3.0 文生视频',
        'HAPPYWAN_IMAGE_TO_VIDEO': 'HappyWan 图生视频',
        'HAPPYWAN_REFERENCE_TO_VIDEO': 'HappyWan 参考生视频',
        'HAPPYWAN_TEXT_TO_VIDEO': 'HappyWan 文生视频',
        'HAPPYWAN_PRIME_IMAGE_TO_VIDEO': 'HappyWan Prime 图生视频',
        'HAPPYWAN_PRIME_REFERENCE_TO_VIDEO': 'HappyWan Prime 参考生视频',
        'HAPPYWAN_PRIME_TEXT_TO_VIDEO': 'HappyWan Prime 文生视频',
        'VIDU_Q3_IMAGE_TO_VIDEO': 'Vidu Q3 图生视频',
        'VIDU_Q3_REFERENCE_TO_VIDEO': 'Vidu Q3 参考生视频',
        'VIDU_Q3_TEXT_TO_VIDEO': 'Vidu Q3 文生视频',
        'VIDEO_CHARACTER_REPLACE': '视频人物替换',
    }
    # 图片编辑
    GEMINI_2_5_FLASH_IMAGE = 1
    GEMINI_3_PRO_IMAGE = 7
    GEMINI_3_1_FLASH_IMAGE = 17
    NANO_BANANA_2_1_IMAGE = 51
    NANO_BANANA_3_IMAGE = 62
    SEEDREAM_TEXT_TO_IMAGE = 16
    SEEDREAM_4_5_IMAGE = 18
    SEEDREAM_5_0_PRO = 33
    QWEN_MULTI_ANGLE_IMAGE = 24
    QWEN_IMAGE_EDIT = 38
    QWEN_2_1_IMAGE = 52
    MOSS_IMAGE = 53
    GPT_IMAGE_2 = 25
    GPT_IMAGE_2_EDIT = 26
    GPT_IMAGE_2_5_SUNBURST = 46
    GPT_IMAGE_2_5_FLARE = 47
    GPT_IMAGE_2_6_SUNBURST = 55
    GPT_IMAGE_2_6_FLARE = 56
    Z_INDEX_IMAGE_EDIT = 48

    # 文生视频
    SORA2_TEXT_TO_VIDEO = 2

    # 图生视频
    SORA2_IMAGE_TO_VIDEO = 3
    LTX2_IMAGE_TO_VIDEO = 10
    LTX2_3_IMAGE_TO_VIDEO = 20
    WAN22_IMAGE_TO_VIDEO = 11
    KLING_IMAGE_TO_VIDEO = 12
    VIDU_IMAGE_TO_VIDEO = 14
    VEO3_IMAGE_TO_VIDEO = 15
    VIDU_Q2_IMAGE_TO_VIDEO = 19
    SEEDANCE_1_5_PRO_IMAGE_TO_VIDEO = 21
    SEEDANCE_2_0_FAST_IMAGE_TO_VIDEO = 22
    SEEDANCE_2_0_IMAGE_TO_VIDEO = 23
    SEEDANCE_2_0_MINI_IMAGE_TO_VIDEO = 31
    SEEDANCE_2_5_IMAGE_TO_VIDEO = 36
    SEEDREAM_5_5_IMAGE = 57
    SEEDANCE_2_5_FLASH_IMAGE_TO_VIDEO = 58
    # Seedance 2.6 / 2.6 Flash（66、67 空闲：现有最大为 65）
    SEEDANCE_2_6_IMAGE_TO_VIDEO = 66
    SEEDANCE_2_6_FLASH_IMAGE_TO_VIDEO = 67
    KLING_4_5_PREVIEW = 68
    HAPPYWAN_IMAGE_TO_VIDEO = 59
    HAPPYWAN_REFERENCE_TO_VIDEO = 60
    HAPPYWAN_TEXT_TO_VIDEO = 61
    HAPPYWAN_PRIME_IMAGE_TO_VIDEO = 63
    HAPPYWAN_PRIME_REFERENCE_TO_VIDEO = 64
    HAPPYWAN_PRIME_TEXT_TO_VIDEO = 65
    GROK_IMAGE_TO_VIDEO = 27
    HAPPY_HORSE_IMAGE_TO_VIDEO = 28
    HAPPY_HORSE_REFERENCE_TO_VIDEO = 29
    HAPPY_HORSE_TEXT_TO_VIDEO = 30
    MINIMAX_H3_IMAGE_TO_VIDEO = 34
    MINIMAX_H3_REFERENCE_TO_VIDEO = 37
    WAN3_TEXT_TO_VIDEO = 39
    WAN3_IMAGE_TO_VIDEO = 40
    WAN3_REFERENCE_TO_VIDEO = 41
    VIDU_Q3_TEXT_TO_VIDEO = 42
    VIDU_Q3_IMAGE_TO_VIDEO = 43
    VIDU_Q3_REFERENCE_TO_VIDEO = 44
    MINIMAX_H3_TEXT_TO_VIDEO = 45
    MINIMAX_H3_KEYFRAME_REF_TO_VIDEO = 50

    # 视频编辑
    VIDEO_CHARACTER_REPLACE = 54


    # 图片/视频 增强
    IMAGE_ENHANCE = 4
    VIDEO_ENHANCE = 5

    # 其他
    CHARACTER_CARD = 8

    # 音频
    AUDIO_GENERATE = 9

    # 数字人
    DIGITAL_HUMAN = 13
    DIGITAL_HUMAN_LTX2_3_VOICE = 32
    DIGITAL_HUMAN_MINIMAX_H3 = 35

    # 视频处理
    VIDEO_WATERMARK_REMOVE = 49



# ============ 所有任务配置（声明式定义）============
ALL_TASK_CONFIGS: List[UnifiedTaskConfig] = [
    # ==================== 图片编辑 ====================
    UnifiedTaskConfig(
        id=TaskTypeId.GEMINI_2_5_FLASH_IMAGE,
        key='gemini-2.5-flash-image-preview',
        short_key='gemini-2.5-flash',
        name='nano-banana',
        model_name='nano-banana',
        category=TaskCategory.IMAGE_EDIT,
        categories=[TaskCategory.TEXT_TO_IMAGE],  # 同时支持文生图
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.GEMINI_IMAGE_EDIT,
        implementation=DriverImplementation.GEMINI_DUOMI_V1,
        implementations=[
            DriverImplementation.GEMINI_DUOMI_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE0_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE1_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE2_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE3_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE4_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE5_V1,
        ],
        computing_power=2,
        supported_ratios=['9:16', '16:9', '1:1', '3:4', '4:3'],
        supported_sizes=['1K'],
        default_ratio='9:16',
        default_size='1K',
        sort_order=10,
        supports_grid_image=False,
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.GEMINI_3_PRO_IMAGE,
        key='gemini-3-pro-image-preview',
        short_key='gemini-3-pro',
        name='nano-banana-Pro',
        model_name='nano-banana Pro',
        legacy_names=['nano-banana-Pro'],
        category=TaskCategory.IMAGE_EDIT,
        categories=[TaskCategory.TEXT_TO_IMAGE],  # 同时支持文生图
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.GEMINI_IMAGE_EDIT_PRO,
        implementation=DriverImplementation.GEMINI_DUOMI_V1,
        implementations=[
            DriverImplementation.GEMINI_DUOMI_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE0_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE1_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE2_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE3_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE4_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE5_V1,
        ],
        computing_power=6,
        supported_ratios=['9:16', '16:9', '1:1', '3:4', '4:3'],
        supported_sizes=['1K', '2K', '4K'],
        default_ratio='9:16',
        default_size='1K',
        sort_order=11,
        supports_grid_image=True,  # 支持宫格生图
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.GEMINI_3_1_FLASH_IMAGE,
        key='gemini-3.1-flash-image-preview',
        short_key='gemini-3.1-flash',
        name='nano-banana-2',
        model_name='nano-banana 2',
        legacy_names=['nano-banana-2'],
        category=TaskCategory.IMAGE_EDIT,
        categories=[TaskCategory.TEXT_TO_IMAGE],  # 同时支持文生图
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.GEMINI_3_1_FLASH_IMAGE_EDIT,
        implementation=DriverImplementation.GEMINI_DUOMI_V1,
        implementations=[
            DriverImplementation.GEMINI_DUOMI_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE0_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE1_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE2_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE3_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE4_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE5_V1,
        ],
        computing_power=3,
        supported_ratios=['9:16', '16:9', '1:1', '3:4', '4:3', '21:9', '1:4', '4:1', '1:8', '8:1'],
        supported_sizes=['1K', '2K', '4K'],
        default_ratio='9:16',
        default_size='1K',
        sort_order=12,
        supports_grid_image=True,  # 支持宫格生图
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.NANO_BANANA_2_1_IMAGE,
        key='gemini-nano-banana-2.1',
        short_key='nano-banana-2.1',
        name='nano-banana-2.1',
        model_name='nano-banana 2.1',
        legacy_names=['nano-banana-2.1'],
        category=TaskCategory.IMAGE_EDIT,
        categories=[TaskCategory.TEXT_TO_IMAGE],  # 同时支持文生图
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.NANO_BANANA_2_1_IMAGE_EDIT,
        implementation=DriverImplementation.GEMINI_DUOMI_V1,
        implementations=[
            DriverImplementation.GEMINI_DUOMI_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE0_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE1_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE2_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE3_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE4_V1,
            DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE5_V1,
        ],
        computing_power=2,
        supported_ratios=['9:16', '16:9', '1:1', '3:4', '4:3', '21:9', '1:4', '4:1', '1:8', '8:1'],
        supported_sizes=['1K', '2K', '4K'],
        default_ratio='9:16',
        default_size='1K',
        sort_order=13,
        supports_grid_image=True,  # 支持宫格生图
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={'1K': 1.0, '2K': 2.0, '4K': 2.5},
                default=1.0,
            ),
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.NANO_BANANA_3_IMAGE,
        key='gemini-nano-banana-3',
        short_key='nano-banana-3',
        name='nano-banana-3',
        model_name='nano-banana 3',
        category=TaskCategory.IMAGE_EDIT,
        categories=[TaskCategory.TEXT_TO_IMAGE],
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.NANO_BANANA_3_IMAGE_EDIT,
        implementation=DriverImplementation.GEMINI_NANO_BANANA_3_DUOMI_V1,
        implementations=[DriverImplementation.GEMINI_NANO_BANANA_3_DUOMI_V1],
        # 多米官方 0.1 元/次，按 0.04 元/算力向上取整；1K/2K/4K 同价。
        computing_power=3,
        supported_ratios=['9:16', '16:9', '1:1', '3:4', '4:3', '21:9', '1:4', '4:1', '1:8', '8:1'],
        supported_sizes=['1K', '2K', '4K'],
        default_ratio='9:16',
        default_size='1K',
        sort_order=14,
        supports_grid_image=True,
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.SEEDREAM_TEXT_TO_IMAGE,
        key='seedream-5.0',
        short_key='seedream-5.0',
        # 2026-11-20：底层快照 doubao-seedream-5-0-260128 已被方舟下线关停，
        # 任务停用（hidden）：前端选择器/偏好槽位不再显示，历史任务展示与重试
        # 仍可用（重试经驱动 MODEL_MAPPING 兼容映射到在售 5-0-pro-260628）。
        # 任务 ID/key/名称/算力保持原样不动，新任务走 seedream-5.0-pro（Task 33）
        name='Seedream 5.0',
        model_name='Seedream 5.0',
        category=TaskCategory.IMAGE_EDIT,
        categories=[TaskCategory.TEXT_TO_IMAGE],  # 同时支持文生图
        provider=TaskProvider.VOLCENGINE,
        driver_name=DriverKey.SEEDREAM_TEXT_TO_IMAGE,
        implementation=DriverImplementation.SEEDREAM5_VOLCENGINE_V1,
        implementations=[
            DriverImplementation.SEEDREAM5_VOLCENGINE_V1,
            DriverImplementation.SEEDREAM5_VOLCENGINE_OVERSEA_V1,
        ],
        computing_power=6,
        supported_ratios=['1:1', '4:3', '3:4', '16:9', '9:16', '3:2', '2:3', '21:9'],
        supported_sizes=['2K', '3K'],
        default_ratio='9:16',
        default_size='2K',
        sort_order=13,
        supports_grid_image=True,  # 支持宫格生图
        hidden=True,  # 2026-11-20 停用：底层 5-0-260128 快照已被方舟下线
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.SEEDREAM_4_5_IMAGE,
        key='seedream-4.5',
        short_key='seedream-4.5',
        # 2026-11-20：底层快照 doubao-seedream-4-5-251128 已被方舟下线关停，
        # 任务停用（hidden）：前端选择器/偏好槽位不再显示，历史任务展示与重试
        # 仍可用（重试经驱动 MODEL_MAPPING 兼容映射到在售 5-0-pro-260628）。
        # 任务 ID/key/名称/算力保持原样不动，新任务走 seedream-5.0-pro（Task 33）
        name='Seedream 4.5',
        model_name='Seedream 4.5',
        category=TaskCategory.IMAGE_EDIT,
        categories=[TaskCategory.TEXT_TO_IMAGE],  # 同时支持文生图
        provider=TaskProvider.VOLCENGINE,
        driver_name=DriverKey.SEEDREAM_TEXT_TO_IMAGE,
        implementation=DriverImplementation.SEEDREAM5_VOLCENGINE_V1,
        implementations=[
            DriverImplementation.SEEDREAM5_VOLCENGINE_V1,
            DriverImplementation.SEEDREAM5_VOLCENGINE_OVERSEA_V1,
        ],
        computing_power=8,
        supported_ratios=['1:1', '4:3', '3:4', '16:9', '9:16', '3:2', '2:3', '21:9'],
        supported_sizes=['2K', '4K'],
        default_ratio='9:16',
        default_size='2K',
        sort_order=14,
        supports_grid_image=True,  # 支持宫格生图
        hidden=True,  # 2026-11-20 停用：底层 4-5-251128 快照已被方舟下线
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.SEEDREAM_5_0_PRO,
        key='seedream-5.0-pro',
        short_key='seedream-5.0-pro',
        name='Seedream 5.0 Pro',
        model_name='Seedream 5.0 Pro',
        category=TaskCategory.IMAGE_EDIT,
        categories=[TaskCategory.TEXT_TO_IMAGE],  # 同时支持文生图
        provider=TaskProvider.VOLCENGINE,
        driver_name=DriverKey.SEEDREAM_TEXT_TO_IMAGE,
        implementation=DriverImplementation.SEEDREAM5_VOLCENGINE_V1,
        implementations=[
            DriverImplementation.SEEDREAM5_VOLCENGINE_V1,
            DriverImplementation.SEEDREAM5_VOLCENGINE_OVERSEA_V1,
        ],
        computing_power=20,  # 成本 8毛 ÷ 0.04 = 20 算力
        supported_ratios=['1:1', '4:3', '3:4', '16:9', '9:16', '3:2', '2:3', '21:9'],
        supported_sizes=['2K', '3K', '4K'],
        default_ratio='9:16',
        default_size='2K',
        sort_order=15,
        supports_grid_image=True,  # 支持宫格生图
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.SEEDREAM_5_5_IMAGE,
        key='seedream-5.5',
        short_key='seedream-5.5',
        # 2026-11-09 发布：doubao-seedream-5-5-261028，支持文生图/单图编辑/
        # 多图融合/原生 RGBA 透明底/多轮精准编辑（官方约 0.28 元/张，
        # 定价页暂未列出，第三方核对口径；算力 = ceil(0.28/0.04) = 7，
        # 上线实测后可在后台热调）
        name='Seedream 5.5',
        model_name='Seedream 5.5',
        category=TaskCategory.IMAGE_EDIT,
        categories=[TaskCategory.TEXT_TO_IMAGE],  # 同时支持文生图
        provider=TaskProvider.VOLCENGINE,
        driver_name=DriverKey.SEEDREAM_TEXT_TO_IMAGE,
        implementation=DriverImplementation.SEEDREAM5_VOLCENGINE_V1,
        implementations=[
            DriverImplementation.SEEDREAM5_VOLCENGINE_V1,  # 暂仅国内站（海外快照未证实，实测后再挂）
        ],
        computing_power=7,
        supported_ratios=['1:1', '4:3', '3:4', '16:9', '9:16', '3:2', '2:3', '21:9'],
        # 5.5 输出总像素上限 4,624,220（官方文档，约 2K 方图），仅支持 1K/1.5K/2K
        # 档位；3K/4K 必被方舟 400（InvalidParameter: image area）拒绝
        supported_sizes=['1K', '2K'],
        default_ratio='9:16',
        default_size='2K',
        sort_order=16,
        supports_grid_image=True,  # 支持宫格生图
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.QWEN_MULTI_ANGLE_IMAGE,
        key='qwen-multi-angle',
        short_key='qwen-multi-angle',
        name='多角度图片编辑',
        model_name='Qwen Multi-Angle',
        variant_label='多角度',
        category=TaskCategory.IMAGE_EDIT,
        provider=TaskProvider.RUNNINGHUB,
        driver_name=DriverKey.QWEN_MULTI_ANGLE_IMAGE_EDIT,
        implementation=DriverImplementation.QWEN_MULTI_ANGLE_RUNNINGHUB_V1,
        computing_power=2,
        supported_ratios=['9:16', '16:9'],
        supported_sizes=['1K'],
        default_ratio='16:9',
        default_size='1K',
        sort_order=15,
        hidden=True,  # 隐藏，前端不显示
    ),
    UnifiedTaskConfig(
        # qwenimage2.1。模型标识是 TaskTypeId.QWEN_2_1_IMAGE / DriverKey.QWEN_2_1_IMAGE，
        # 数字 id 仍是 52。实现方仍是 RunningHub AI App（ai-app 2113539132868874242），
        # 类名与 implementation 字符串不改。同一工作流同时支持图片编辑
        # （nodeId 17-22 传 1-6 张图）与文生图（图片全填 None）。两种模式都按所选
        # 比例和分辨率写节点 28。编辑开启「原图无偏移」后画布跟随图 1，所以上传前
        # 把图 1 缩到所选画布；「使用图片尺寸」关闭。
        # 旧 key 放在 legacy_keys，已保存工作流重载仍能对上。
        id=TaskTypeId.QWEN_2_1_IMAGE,
        key='qwenimage2.1',
        short_key='qwenimage2.1',
        name='qwenimage2.1',
        model_name='qwenimage2.1',
        legacy_names=['RunningHub AI App 图片', 'RunningHub AI App'],
        legacy_keys=['runninghub-ai-app-image', 'runninghub-ai-app'],
        category=TaskCategory.IMAGE_EDIT,
        categories=[TaskCategory.TEXT_TO_IMAGE],  # 同时支持文生图
        provider=TaskProvider.RUNNINGHUB,
        driver_name=DriverKey.QWEN_2_1_IMAGE,
        implementation=DriverImplementation.RUNNINGHUB_AI_APP_IMAGE_V1,
        computing_power=2,
        supported_ratios=['1:1', '2:3', '3:2', '3:4', '4:3', '9:16', '16:9', '21:9'],
        supported_sizes=['1K', '2K', '4K'],  # 映射为工作流 megapixels 1/2/4（百万像素）
        default_ratio='1:1',
        default_size='2K',
        sort_order=18,
        supports_grid_image=False,
        max_multi_ref_images=6,  # 工作流图片节点 17-22 共 6 个
    ),
    UnifiedTaskConfig(
        # moss 文生图。RunningHub AI App 工作流（ai-app 2112932052181016578），
        # 仅支持文生图：主分类即 TEXT_TO_IMAGE、categories 留空，前端图片编辑
        # 列表不会出现；驱动对带参考图的提交直接拒绝。不支持宫格生图。
        # 节点映射：nodeId 8 aspect_ratio/megapixels、nodeId 1 提示词、
        # nodeId 13 步数、nodeId 18 Lora 权重。
        id=TaskTypeId.MOSS_IMAGE,
        key='moss',
        short_key='moss',
        name='moss',
        model_name='moss',
        category=TaskCategory.TEXT_TO_IMAGE,
        provider=TaskProvider.RUNNINGHUB,
        driver_name=DriverKey.MOSS_IMAGE,
        implementation=DriverImplementation.RUNNINGHUB_AI_APP_MOSS_V1,
        computing_power=1,
        supported_ratios=['1:1', '2:3', '3:2', '3:4', '4:3', '9:16', '16:9', '21:9'],
        supported_sizes=['1K', '2K', '4K'],  # 映射为工作流 megapixels 1/2/4（百万像素）
        default_ratio='9:16',  # 上游工作流默认 1088x1920（9:16 + 2MP）
        default_size='2K',
        sort_order=17,
        supports_grid_image=False,
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.QWEN_IMAGE_EDIT,
        key='qwen-image-edit',
        short_key='qwen-image-edit',
        name='Qwen Image Edit',
        model_name='Qwen Image Edit',
        category=TaskCategory.IMAGE_EDIT,
        provider=TaskProvider.LOCAL,  # 占位，接入供应商后再改
        driver_name=DriverKey.QWEN_IMAGE_EDIT,
        implementation='qwen_image_edit_pending',  # 仅满足校验，未注册驱动
        implementations=[],  # 绑定用户模块后动态追加
        computing_power=1,  # 扣费不能为 0；本地 ComfyUI 默认 1 点
        # 参考 ComfyUI 工作流 qwen_image_edit_api_0824：ImageScaleToTotalPixels(megapixels=1)
        # 跟随原图比例缩到约 1MP，无独立比例/分辨率参数
        supported_ratios=[],
        supported_sizes=[],
        default_ratio='',
        default_size=None,
        sort_order=16,
        supports_grid_image=False,
        max_multi_ref_images=3,  # 对齐官方 I2I 1–3 张参考图
        # 下拉框只保留可用的 qwenimage2.1（任务 52）。本空壳仍可用 task_id=38 显式调用。
        hidden=True,
    ),

    # ==================== 文生图/图片编辑 ====================
    UnifiedTaskConfig(
        id=TaskTypeId.GPT_IMAGE_2_EDIT,
        key='gpt-image-2-edit',
        short_key='gpt-image-2',
        name='GPT Image 2 图片编辑',
        model_name='GPT Image 2',
        legacy_names=['GPT Image 2 图片编辑'],
        category=TaskCategory.IMAGE_EDIT,
        categories=[TaskCategory.TEXT_TO_IMAGE],  # 同时支持文生图
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.GPT_IMAGE_2,
        implementation=DriverImplementation.DUOMI_GPT_IMAGE_V1,
        implementations=[
            DriverImplementation.DUOMI_GPT_IMAGE_V1,
            DriverImplementation.GPT_IMAGE_COMMON_SITE0_V1,
            DriverImplementation.GPT_IMAGE_COMMON_SITE1_V1,
            DriverImplementation.GPT_IMAGE_COMMON_SITE2_V1,
            DriverImplementation.GPT_IMAGE_COMMON_SITE3_V1,
            DriverImplementation.GPT_IMAGE_COMMON_SITE4_V1,
            DriverImplementation.GPT_IMAGE_COMMON_SITE5_V1,
        ],
        computing_power=2,
        supported_ratios=['1:1', '2:3', '3:2', '16:9', '9:16'],
        supported_sizes=['1k', '2k', '4k'],
        default_ratio='1:1',
        default_size='1k',
        # 类目首项即各端“图片编辑/文生图”默认模型（见 api/storyboard.py /models 排序说明）；
        # 调为 5 使 GPT Image 2 成为 IMAGE_EDIT / TEXT_TO_IMAGE 列表第一项
        sort_order=5,
        supports_grid_image=True,
        supports_grid_merge=False,
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.GPT_IMAGE_2_5_SUNBURST,
        key='gpt-image-2.5-sunburst-edit',
        short_key='gpt-image-2.5-sunburst',
        name='GPT Image 2.5 Sunburst 图片编辑',
        model_name='GPT Image 2.5 Sunburst',
        category=TaskCategory.IMAGE_EDIT,
        categories=[TaskCategory.TEXT_TO_IMAGE],  # 同时支持文生图
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.GPT_IMAGE_2_5_SUNBURST,
        implementation=DriverImplementation.DUOMI_GPT_IMAGE_2_5_SUNBURST_V1,
        implementations=[
            DriverImplementation.DUOMI_GPT_IMAGE_2_5_SUNBURST_V1,  # 多米（默认）
            DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE0_V1,  # ZJT 官方站点
            DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE1_V1,  # 聚合站点1
            DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE2_V1,  # 聚合站点2
            DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE3_V1,  # 聚合站点3
            DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE4_V1,  # 聚合站点4
            DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE5_V1,  # 聚合站点5
        ],
        computing_power=2,
        supported_ratios=['1:1', '2:3', '3:2', '16:9', '9:16'],
        supported_sizes=['1k', '2k', '4k'],
        default_ratio='1:1',
        default_size='1k',
        # 紧跟 GPT Image 2（sort_order=5）之后展示
        sort_order=6,
        supports_grid_image=True,
        supports_grid_merge=False,
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.GPT_IMAGE_2_5_FLARE,
        key='gpt-image-2.5-flare-edit',
        short_key='gpt-image-2.5-flare',
        name='GPT Image 2.5 Flare 图片编辑',
        model_name='GPT Image 2.5 Flare',
        category=TaskCategory.IMAGE_EDIT,
        categories=[TaskCategory.TEXT_TO_IMAGE],  # 同时支持文生图
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.GPT_IMAGE_2_5_FLARE,
        implementation=DriverImplementation.DUOMI_GPT_IMAGE_2_5_FLARE_V1,
        implementations=[
            DriverImplementation.DUOMI_GPT_IMAGE_2_5_FLARE_V1,  # 多米（默认）
            DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE0_V1,  # ZJT 官方站点
            DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE1_V1,  # 聚合站点1
            DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE2_V1,  # 聚合站点2
            DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE3_V1,  # 聚合站点3
            DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE4_V1,  # 聚合站点4
            DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE5_V1,  # 聚合站点5
        ],
        computing_power=2,
        supported_ratios=['1:1', '2:3', '3:2', '16:9', '9:16'],
        supported_sizes=['1k', '2k', '4k'],
        default_ratio='1:1',
        default_size='1k',
        sort_order=7,
        supports_grid_image=True,
        supports_grid_merge=False,
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.GPT_IMAGE_2_6_SUNBURST,
        key='gpt-image-2.6-sunburst-edit',
        short_key='gpt-image-2.6-sunburst',
        name='GPT Image 2.6 Sunburst 图片编辑',
        model_name='GPT Image 2.6 Sunburst',
        category=TaskCategory.IMAGE_EDIT,
        categories=[TaskCategory.TEXT_TO_IMAGE],  # 同时支持文生图
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.GPT_IMAGE_2_6_SUNBURST,
        implementation=DriverImplementation.DUOMI_GPT_IMAGE_2_6_SUNBURST_V1,
        implementations=[
            DriverImplementation.DUOMI_GPT_IMAGE_2_6_SUNBURST_V1,  # 多米（默认）
            DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE0_V1,  # ZJT 官方站点
            DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE1_V1,  # 聚合站点1
            DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE2_V1,  # 聚合站点2
            DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE3_V1,  # 聚合站点3
            DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE4_V1,  # 聚合站点4
            DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE5_V1,  # 聚合站点5
        ],
        computing_power=0,  # 按实现方计价：多米基准 2（渠道定价）、通用站点基准 7（openlux 实测成本，见下节实现方配置）
        power_modifiers=GPT_IMAGE_2_6_POWER_MODIFIERS,
        supported_ratios=['1:1', '2:3', '3:2', '16:9', '9:16'],
        supported_sizes=['1k', '2k', '4k'],
        default_ratio='1:1',
        default_size='1k',
        # 紧跟 GPT Image 2.5（sort_order=6/7）之后展示
        sort_order=9,
        supports_grid_image=True,
        supports_grid_merge=False,
        # 文生图页据此渲染输出格式/画质选择（gif/svg 为 2.6 独有，仅通用站点实现方生效）
        params_schema=GPT_IMAGE_2_6_PARAMS_SCHEMA,
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.GPT_IMAGE_2_6_FLARE,
        key='gpt-image-2.6-flare-edit',
        short_key='gpt-image-2.6-flare',
        name='GPT Image 2.6 Flare 图片编辑',
        model_name='GPT Image 2.6 Flare',
        category=TaskCategory.IMAGE_EDIT,
        categories=[TaskCategory.TEXT_TO_IMAGE],  # 同时支持文生图
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.GPT_IMAGE_2_6_FLARE,
        implementation=DriverImplementation.DUOMI_GPT_IMAGE_2_6_FLARE_V1,
        implementations=[
            DriverImplementation.DUOMI_GPT_IMAGE_2_6_FLARE_V1,  # 多米（默认）
            DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE0_V1,  # ZJT 官方站点
            DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE1_V1,  # 聚合站点1
            DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE2_V1,  # 聚合站点2
            DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE3_V1,  # 聚合站点3
            DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE4_V1,  # 聚合站点4
            DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE5_V1,  # 聚合站点5
        ],
        computing_power=0,  # 按实现方计价：多米基准 2（渠道定价）、通用站点基准 7（openlux 实测成本，见下节实现方配置）
        power_modifiers=GPT_IMAGE_2_6_POWER_MODIFIERS,
        supported_ratios=['1:1', '2:3', '3:2', '16:9', '9:16'],
        supported_sizes=['1k', '2k', '4k'],
        default_ratio='1:1',
        default_size='1k',
        sort_order=10,
        supports_grid_image=True,
        supports_grid_merge=False,
        # 文生图页据此渲染输出格式/画质选择（gif/svg 为 2.6 独有，仅通用站点实现方生效）
        params_schema=GPT_IMAGE_2_6_PARAMS_SCHEMA,
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.Z_INDEX_IMAGE_EDIT,
        key='z-index-image-edit',
        short_key='z-index',
        name='Z-index 图片编辑',
        model_name='Z-index',
        category=TaskCategory.IMAGE_EDIT,
        categories=[TaskCategory.TEXT_TO_IMAGE],  # 同时支持文生图
        provider=TaskProvider.LOCAL,  # 占位，接入供应商后再改
        driver_name=DriverKey.Z_INDEX_IMAGE_EDIT,
        implementation='z_index_pending',  # 仅满足校验，未注册驱动
        implementations=[],  # 空壳模型，接入实现方后再配置
        computing_power=1,  # 扣费不能为 0；接入供应商后再按实际定价调整
        supported_ratios=[],
        supported_sizes=[],
        default_ratio='',
        default_size=None,
        sort_order=8,
    ),

    # ==================== 文生视频 ====================
    UnifiedTaskConfig(
        id=TaskTypeId.SORA2_TEXT_TO_VIDEO,
        key='sora2_text_to_video',
        short_key='sora2-t2v',
        name='Sora2',
        model_name='Sora2',
        category=TaskCategory.TEXT_TO_VIDEO,
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.SORA2_TEXT_TO_VIDEO,
        implementation=DriverImplementation.SORA2_DUOMI_V1,
        computing_power=18,
        supported_ratios=['9:16', '16:9'],
        supported_durations=[10, 15],
        default_ratio='9:16',
        default_duration=10,
        sort_order=200,
        hidden=True,  # 该功能已下线，隐藏但保留配置常量
    ),

    # ==================== 图生视频 ====================
    UnifiedTaskConfig(
        id=TaskTypeId.WAN22_IMAGE_TO_VIDEO,
        key='wan22_image_to_video',
        short_key='wan22',
        name='Wan2.2',
        model_name='Wan2.2',
        category=TaskCategory.IMAGE_TO_VIDEO,
        provider=TaskProvider.RUNNINGHUB,
        driver_name=DriverKey.WAN22_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.WAN22_RUNNINGHUB_V1,
        computing_power={5: 8, 10: 18},
        supported_ratios=['9:16', '16:9'],
        supported_durations=[5, 10],
        default_ratio='9:16',
        default_duration=5,
        sort_order=32,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME],  # 支持首尾帧
        supports_last_frame=False,  # 当前仅支持单图（忽略尾帧）
        enabled=False,  # 该功能已关闭
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.SORA2_IMAGE_TO_VIDEO,
        key='sora2_image_to_video',
        short_key='sora2',
        name='Sora2',
        model_name='Sora2',
        category=TaskCategory.IMAGE_TO_VIDEO,
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.SORA2_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.SORA2_DUOMI_V1,
        computing_power=18,
        supported_ratios=['9:16', '16:9'],
        supported_durations=[10, 15],
        default_ratio='9:16',
        default_duration=10,
        sort_order=31,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME],  # 支持首尾帧
        supports_last_frame=False,  # 当前仅支持单图（忽略尾帧）
        supports_grid_merge=True,  # 支持宫格合并生成视频
        hidden=True,  # 该功能已下线，隐藏但保留配置常量
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.LTX2_IMAGE_TO_VIDEO,
        key='ltx2_image_to_video',
        short_key='ltx2',
        name='LTX2.0',
        model_name='LTX2.0',
        category=TaskCategory.IMAGE_TO_VIDEO,
        provider=TaskProvider.RUNNINGHUB,
        driver_name=DriverKey.LTX2_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.LTX2_RUNNINGHUB_V1,
        computing_power=6,
        supported_ratios=['9:16', '16:9'],
        supported_durations=[5, 8, 10],
        default_ratio='9:16',
        default_duration=5,
        sort_order=33,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME],  # 支持首尾帧
        supports_last_frame=False,  # 当前仅支持单图（忽略尾帧）
        enabled=False,  # 该功能已关闭
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.LTX2_3_IMAGE_TO_VIDEO,
        key='ltx2_3_image_to_video',
        short_key='ltx2_3',
        name='LTX2.3',
        model_name='LTX2.3',
        category=TaskCategory.IMAGE_TO_VIDEO,
        provider=TaskProvider.RUNNINGHUB,
        driver_name=DriverKey.LTX2_3_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.LTX2_3_RUNNINGHUB_V1,
        computing_power=0,
        supported_ratios=['9:16', '16:9'],
        supported_durations=[5, 8, 10],
        default_ratio='9:16',
        default_duration=5,
        sort_order=30,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME],  # 支持首尾帧
        supports_last_frame=False,  # 当前仅支持单图（忽略尾帧）
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.MINIMAX_H3_IMAGE_TO_VIDEO,
        key='minimax_h3_image_to_video',
        short_key='minimax_h3',
        name='MiniMax H3',
        model_name='MiniMax H3',
        variant_label='首尾帧',
        category=TaskCategory.IMAGE_TO_VIDEO,
        # 注意：H3 图生视频只有首尾帧图生模式（驱动强制要求首帧图），
        # 不得挂载 TEXT_TO_VIDEO 额外分类——纯文字提交会在驱动层报"服务异常"（事故 ai_tools 12307）。
        # 文生视频请使用 minimax_h3_text_to_video。
        provider=TaskProvider.RUNNINGHUB,
        driver_name=DriverKey.MINIMAX_H3_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.MINIMAX_H3_RUNNINGHUB_V1,
        implementations=[
            DriverImplementation.MINIMAX_H3_RUNNINGHUB_V1,          # 标准版（默认）
            DriverImplementation.MINIMAX_H3_TURBO_RUNNINGHUB_V1,    # 加速版
            DriverImplementation.MINIMAX_H3_FIRST_LAST_AUTODL_V1,   # AutoDL.Art 首尾帧（lightx2v，首尾帧双必填）
            DriverImplementation.MINIMAX_H3_CHENYU_V1,               # 晨羽智云（仅首帧，无尾帧/音频槽）
            DriverImplementation.MINIMAX_H3_I2V_XIANGONGYUN_V1,     # 仙宫云自托管 FL2VA（尾帧可选，需 xiangongyun 配置）
            DriverImplementation.MINIMAX_H3_I2V_AUTODL_PRO_V1,      # AutoDL Pro 自托管 FL2VA（尾帧可选，需 autodl_pro 配置）
            DriverImplementation.MINIMAX_H3_I2V_YIJIANTONG_V1,      # 智剧一键通托管 API FL2VA（尾帧可选，需 yijiantong 配置）
            # [搁置 2026-11-27] DriverImplementation.MINIMAX_H3_I2V_COMPSHARE_V1,  # 优云智算自托管 FL2VA（与仙宫云同工作流，需 compshare 凭据）
        ],
        computing_power=0,
        supported_ratios=['9:16', '16:9', '1:1', '4:3', '3:4'],
        supported_durations=[4, 5, 6, 7, 8, 9, 10],
        default_ratio='9:16',
        default_duration=5,
        sort_order=35,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME],  # 支持首尾帧
        supports_last_frame=True,  # 支持尾帧
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: MINIMAX_H3_480P_PRICE_MULTIPLIER,
                    VideoResolution.P720: 1.0,
                },
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.MINIMAX_H3_REFERENCE_TO_VIDEO,
        key='minimax_h3_reference_to_video',
        short_key='minimax_h3_r2v',
        name='MiniMax H3 参考生视频',
        model_name='MiniMax H3',
        variant_label='多参考',
        legacy_names=['MiniMax H3 参考生视频'],
        category=TaskCategory.IMAGE_TO_VIDEO,
        provider=TaskProvider.RUNNINGHUB,
        driver_name=DriverKey.MINIMAX_H3_REFERENCE_TO_VIDEO,
        implementation=DriverImplementation.MINIMAX_H3_REFERENCE_RUNNINGHUB_V1,
        implementations=[
            # 首帧参考混合实现方在没有参考视频时是参考生默认（排序首位）：同一混合 webapp
            # 点名时锁帧（KFRef 变体）、没点名全参考图（Ref2VA 变体），见
            # resolve_h3_prompt_variant。它和 AutoDL 参考生都没有参考视频槽，
            # 带 video_path 时选择阶段跳过，落到有视频槽的 RunningHub 参考生。
            # 用户固定了无视频槽的实现方时不静默换供应商。
            DriverImplementation.MINIMAX_H3_KEYFRAME_REF_RUNNINGHUB_V1,  # RunningHub 首帧参考（混合 webapp，默认）
            DriverImplementation.MINIMAX_H3_REFERENCE_RUNNINGHUB_V1,   # RunningHub 参考生（重试/固定备选）
            DriverImplementation.MINIMAX_H3_REFERENCE_AUTODL_V1,       # AutoDL.Art 参考生（zm_u24，9图+3音频）
            DriverImplementation.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1,  # 仙宫云自托管 ComfyUI（固定实例按需开关机，空闲 10 分钟自动关机停费）
            DriverImplementation.MINIMAX_H3_KEYFRAME_REF_XIANGONGYUN_V1,  # 仙宫云自托管首帧参考混合（6图槽+2音频，与 KFR 同语义）
            DriverImplementation.MINIMAX_H3_REFERENCE_AUTODL_PRO_V1,  # AutoDL Pro 自托管 ComfyUI（复用仙宫云 ref2v 模板，空闲自动关机停费）
            DriverImplementation.MINIMAX_H3_REFERENCE_YIJIANTONG_V1,  # 智剧一键通托管 API 参考生（复用仙宫云 ref2v 素材逻辑，需 yijiantong 配置）
            DriverImplementation.MINIMAX_H3_KEYFRAME_REF_YIJIANTONG_V1,  # 智剧一键通托管 API 首帧参考混合（6图槽+2音频，与 KFR 同语义）
            # [搁置 2026-11-27] DriverImplementation.MINIMAX_H3_REFERENCE_COMPSHARE_V1,  # 优云智算自托管参考生（与仙宫云同图，需 compshare 凭据）
            # [搁置 2026-11-27] DriverImplementation.MINIMAX_H3_KEYFRAME_REF_COMPSHARE_V1,  # 优云智算自托管首帧参考混合（仙宫云兜底后的次级备选）
        ],
        computing_power=0,
        supported_ratios=['9:16', '16:9', '1:1', '4:3', '3:4', '2:3', '3:2', '21:9'],
        supported_durations=[4, 5, 6, 7, 8, 9, 10],
        default_ratio='9:16',
        default_duration=5,
        sort_order=36,
        supported_image_modes=[ImageMode.MULTI_REFERENCE],  # 多参考图模式
        supports_last_frame=False,
        max_multi_ref_images=9,  # 最多 9 张参考图；首帧参考混合实现方选中时服务端裁到 3 张（两端保留）
        supports_ref_audio_video=True,  # 支持参考音频（≤2）和参考视频（≤2）
        supports_voice_input=True,  # 参考生自动带入角色音色（LoadAudio ≤2）
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: MINIMAX_H3_480P_PRICE_MULTIPLIER,
                    VideoResolution.P720: 1.0,
                },
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.MINIMAX_H3_TEXT_TO_VIDEO,
        key='minimax_h3_text_to_video',
        short_key='minimax_h3_t2v',
        name='MiniMax H3 (文生)',
        model_name='MiniMax H3',
        variant_label='文生',
        legacy_names=['MiniMax H3 文生视频'],
        category=TaskCategory.TEXT_TO_VIDEO,
        provider=TaskProvider.RUNNINGHUB,
        driver_name=DriverKey.MINIMAX_H3_TEXT_TO_VIDEO,
        implementation=DriverImplementation.MINIMAX_H3_TEXT_RUNNINGHUB_V1,
        computing_power=0,
        supported_ratios=['9:16', '16:9', '1:1', '4:3', '3:4', '2:3', '3:2', '21:9'],
        supported_durations=[4, 5, 6, 7, 8, 9, 10],
        default_ratio='9:16',
        default_duration=5,
        sort_order=37,
        supported_image_modes=[],  # 文生视频不需要任何图片/音频/视频输入（复用参考生工作流，素材槽位全空）
        supports_last_frame=False,
        supports_ref_audio_video=False,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: MINIMAX_H3_480P_PRICE_MULTIPLIER,
                    VideoResolution.P720: 1.0,
                },
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.MINIMAX_H3_KEYFRAME_REF_TO_VIDEO,
        key='minimax_h3_keyframe_ref_to_video',
        short_key='minimax_h3_kfr',
        name='MiniMax H3 首帧参考生视频',
        model_name='MiniMax H3',
        variant_label='首帧参考',
        category=TaskCategory.IMAGE_TO_VIDEO,
        provider=TaskProvider.RUNNINGHUB,
        driver_name=DriverKey.MINIMAX_H3_KEYFRAME_REF_TO_VIDEO,
        implementation=DriverImplementation.MINIMAX_H3_KEYFRAME_REF_RUNNINGHUB_V1,
        computing_power=0,
        supported_ratios=['9:16', '16:9', '1:1', '4:3', '3:4', '2:3', '3:2', '21:9'],
        supported_durations=[4, 5, 6, 7, 8, 9, 10],
        default_ratio='9:16',
        default_duration=5,
        default_image_mode=ImageMode.MULTI_REFERENCE,
        sort_order=38,
        # 历史任务收尾专用：新提交不再创建类型 50（首帧参考混合实现方已挂进类型 37 的
        # implementations）。在途 type=50 行仍靠 implementation=100 / 本配置找驱动轮询。
        supported_image_modes=[ImageMode.MULTI_REFERENCE],
        supports_last_frame=False,
        max_multi_ref_images=3,
        supports_ref_audio_video=True,  # 最多 2 路音频（节点 157/188）；参考视频由驱动丢弃
        supports_voice_input=True,
        hidden=True,
        # 代码级硬禁用：拒绝新的类型 50 创建（enabled=False 不能被 implementation_power_config
        # 重新打开）。旧页面仍提交 minimax_h3_kfr 时由提交入口翻译成类型 37 + 混合实现方。
        enabled=False,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: MINIMAX_H3_480P_PRICE_MULTIPLIER,
                    VideoResolution.P720: 1.0,
                },
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.KLING_IMAGE_TO_VIDEO,
        key='kling_image_to_video',
        short_key='kling',
        name='可灵v2.5-turbo',
        model_name='可灵 v2.5 Turbo',
        category=TaskCategory.IMAGE_TO_VIDEO,
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.KLING_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.KLING_DUOMI_V1,
        implementations=[
            DriverImplementation.KLING_DUOMI_V1,
            DriverImplementation.KLING_COMMON_SITE0_V1,
            DriverImplementation.KLING_COMMON_SITE1_V1,
            DriverImplementation.KLING_COMMON_SITE2_V1,
            DriverImplementation.KLING_COMMON_SITE3_V1,
            DriverImplementation.KLING_COMMON_SITE4_V1,
            DriverImplementation.KLING_COMMON_SITE5_V1,
        ],
        supported_ratios=['9:16', '16:9'],
        supported_durations=[5, 10],
        default_ratio='9:16',
        default_duration=5,
        sort_order=33,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME],  # 支持首尾帧
        supports_last_frame=True,  # 支持首尾帧
        supports_grid_merge=True,  # 支持宫格合并生成视频
        power_modifiers=[
            PowerModifier(
                attribute='image_mode',
                values={
                    'first_last_with_tail': 1.66,  # 前后帧（有2张图）比首帧贵 1.66 倍
                    'first_last_frame': 1.0,        # 仅首帧
                },
                default=1.0
            )
        ]
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.KLING_4_5_PREVIEW,
        key='kling_4_5_preview',
        short_key='kling_4_5_preview',
        name='kling_4.5_preview',
        model_name='可灵 4.5 Preview',
        category=TaskCategory.IMAGE_TO_VIDEO,
        categories=[TaskCategory.TEXT_TO_VIDEO],
        provider=TaskProvider.KLING_OFFICIAL,
        driver_name=DriverKey.KLING_4_5_PREVIEW,
        implementation=DriverImplementation.KLING_4_5_PREVIEW_OFFICIAL_V1,
        implementations=[DriverImplementation.KLING_4_5_PREVIEW_OFFICIAL_V1],
        supported_ratios=KLING_4_5_PREVIEW_SUPPORTED_RATIOS,
        supported_durations=KLING_4_5_PREVIEW_SUPPORTED_DURATIONS,
        default_ratio='16:9',
        default_duration=5,
        sort_order=56,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME, ImageMode.MULTI_REFERENCE],
        supports_last_frame=True,
        max_multi_ref_images=9,
        supports_ref_audio_video=False,
        supports_voice_input=False,
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.VIDU_IMAGE_TO_VIDEO,
        key='vidu_image_to_video',
        short_key='vidu',
        name='Vidu-q2-pro-fast',
        model_name='Vidu Q2 Pro Fast',
        category=TaskCategory.IMAGE_TO_VIDEO,
        provider=TaskProvider.VIDU,
        driver_name=DriverKey.VIDU_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.VIDU_DEFAULT,
        supported_ratios=['9:16', '16:9'],
        supported_durations=[5, 8],
        default_ratio='9:16',
        default_duration=5,
        sort_order=34,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME],  # 支持首尾帧（1-2张图片）
        supports_last_frame=True,  # 真正支持尾帧
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.VIDU_Q2_IMAGE_TO_VIDEO,
        key='vidu_q2_image_to_video',
        short_key='vidu_q2',
        name='Vidu-Q2',
        model_name='Vidu Q2',
        category=TaskCategory.IMAGE_TO_VIDEO,
        provider=TaskProvider.VIDU,
        driver_name=DriverKey.VIDU_Q2_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.VIDU_Q2,
        supported_ratios=['9:16', '16:9'],
        supported_durations=[5, 8],
        default_ratio='9:16',
        default_duration=5,
        sort_order=36,
        supported_image_modes=[ImageMode.MULTI_REFERENCE],  # 仅支持参考图模式
        supports_last_frame=False,  # 不支持尾帧（多参考图模式）
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.VEO3_IMAGE_TO_VIDEO,
        key='veo3_image_to_video',
        short_key='veo3',
        name='VEO3.1-fast',
        model_name='VEO 3.1 Fast',
        category=TaskCategory.IMAGE_TO_VIDEO,
        categories=[TaskCategory.TEXT_TO_VIDEO],  # 支持文生视频
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.VEO3_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.VEO3_DUOMI_V1,
        implementations=[
            DriverImplementation.VEO3_DUOMI_V1,
            DriverImplementation.VEO3_COMMON_SITE0_V1,
            DriverImplementation.VEO3_COMMON_SITE1_V1,
            DriverImplementation.VEO3_COMMON_SITE2_V1,
            DriverImplementation.VEO3_COMMON_SITE3_V1,
            DriverImplementation.VEO3_COMMON_SITE4_V1,
            DriverImplementation.VEO3_COMMON_SITE5_V1,
        ],
        supported_ratios=['9:16', '16:9'],
        supported_durations=[8],
        default_ratio='9:16',
        default_duration=8,
        sort_order=35,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME,ImageMode.MULTI_REFERENCE],  # 支持首尾帧
        supports_last_frame=True,  # 真正支持尾帧
        supports_grid_merge=True,  # 支持宫格合并生成视频
        enabled=False,
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.GROK_IMAGE_TO_VIDEO,
        key='grok_image_to_video',
        short_key='grok',
        name='Grok',
        model_name='Grok',
        category=TaskCategory.IMAGE_TO_VIDEO,
        categories=[TaskCategory.TEXT_TO_VIDEO],  # 支持文生视频
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.GROK_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.GROK_DUOMI_V1,
        implementations=[
            DriverImplementation.GROK_DUOMI_V1,
            DriverImplementation.GROK_COMMON_SITE0_V1,
            DriverImplementation.GROK_COMMON_SITE1_V1,
            DriverImplementation.GROK_COMMON_SITE2_V1,
            DriverImplementation.GROK_COMMON_SITE3_V1,
            DriverImplementation.GROK_COMMON_SITE4_V1,
            DriverImplementation.GROK_COMMON_SITE5_V1,
            DriverImplementation.GROK_HUIMENGI_V1,
        ],
        supported_ratios=['9:16', '16:9', '1:1'],
        supported_durations=[6, 10, 15],
        default_ratio='9:16',
        default_duration=10,
        sort_order=36,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME, ImageMode.MULTI_REFERENCE],
        max_multi_ref_images=7,  # 多参模式最多7张参考图
        supports_last_frame=False,  # 不支持尾帧
        supports_grid_merge=True,  # 支持宫格合并生成视频
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.SEEDANCE_1_5_PRO_IMAGE_TO_VIDEO,
        key='seedance_1_5_pro_image_to_video',
        short_key='seedance_1_5_pro',
        # 2026-11-24：模型已退役，任务停用（hidden）：前端选择器/偏好槽位不再显示，
        # 任务 ID/key/名称/算力保持原样不动，历史任务展示不受影响。
        # 新任务请引导至 Seedance 2.0 / 2.5 系列
        name='Seedance 1.5 Pro',
        model_name='Seedance 1.5 Pro',
        category=TaskCategory.IMAGE_TO_VIDEO,
        categories=[TaskCategory.TEXT_TO_VIDEO],  # 支持文生视频
        provider=TaskProvider.VOLCENGINE,
        driver_name=DriverKey.SEEDANCE_1_5_PRO_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.SEEDANCE_1_5_PRO_VOLCENGINE_V1,
        supported_ratios=['9:16', '16:9'],
        supported_durations=[5, 6, 7, 8, 9, 10, 11, 12],
        default_ratio='9:16',
        default_duration=5,
        sort_order=37,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME],  # 1.5 Pro 不支持多参考图
        supports_last_frame=True,  # 支持首尾帧
        supports_ref_audio_video=False,  # 1.5 Pro 不支持参考音频和视频
        hidden=True,  # 2026-11-24 退役：前端模型选择器/用户偏好槽位不再显示
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.SEEDANCE_2_0_FAST_IMAGE_TO_VIDEO,
        key='seedance_2_0_fast_image_to_video',
        short_key='seedance_2_0_fast',
        name='Seedance 2.0 Fast',
        model_name='Seedance 2.0 Fast',
        category=TaskCategory.IMAGE_TO_VIDEO,
        categories=[TaskCategory.TEXT_TO_VIDEO],  # 支持文生视频
        provider=TaskProvider.VOLCENGINE,
        driver_name=DriverKey.SEEDANCE_2_0_FAST_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.SEEDANCE_2_0_FAST_VOLCENGINE_V1,
        implementations=[
            DriverImplementation.SEEDANCE_2_0_FAST_VOLCENGINE_V1,
            DriverImplementation.SEEDANCE_2_0_FAST_VOLCENGINE_OVERSEA_V1,
            DriverImplementation.SEEDANCE_2_0_FAST_KKIDC_V1,
            DriverImplementation.SEEDANCE_2_0_FAST_HUIMENGI_V1,
            DriverImplementation.SEEDANCE_2_0_FAST_TOPENROUTER_V1,
        ],
        supported_ratios=['9:16', '16:9'],
        supported_durations=[5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
        default_ratio='9:16',
        default_duration=5,
        sort_order=38,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME, ImageMode.MULTI_REFERENCE],
        supports_last_frame=True,  # 支持首尾帧
        supports_ref_audio_video=True,  # 支持参考音频和视频
        supports_voice_input=True,  # 参考生自动带入角色音色
        max_multi_ref_images=9,
        supports_grid_merge=True,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: SEEDANCE_480P_PRICE_MULTIPLIER,
                    VideoResolution.P720: 1.0,
                },
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.SEEDANCE_2_0_IMAGE_TO_VIDEO,
        key='seedance_2_0_image_to_video',
        short_key='seedance_2_0',
        name='Seedance 2.0',
        model_name='Seedance 2.0',
        category=TaskCategory.IMAGE_TO_VIDEO,
        categories=[TaskCategory.TEXT_TO_VIDEO],  # 支持文生视频
        provider=TaskProvider.VOLCENGINE,
        driver_name=DriverKey.SEEDANCE_2_0_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.SEEDANCE_2_0_VOLCENGINE_V1,
        implementations=[
            DriverImplementation.SEEDANCE_2_0_VOLCENGINE_V1,
            DriverImplementation.SEEDANCE_2_0_VOLCENGINE_OVERSEA_V1,
            DriverImplementation.SEEDANCE_2_0_KKIDC_V1,
            DriverImplementation.SEEDANCE_2_0_HUIMENGI_V1,
            DriverImplementation.SEEDANCE_2_0_TOPENROUTER_V1,
        ],
        supported_ratios=['9:16', '16:9'],
        supported_durations=[5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
        default_ratio='9:16',
        default_duration=5,
        sort_order=39,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME, ImageMode.MULTI_REFERENCE],
        supports_last_frame=True,  # 支持首尾帧
        supports_ref_audio_video=True,  # 支持参考音频和视频
        supports_voice_input=True,  # 参考生自动带入角色音色
        max_multi_ref_images=9,
        supports_grid_merge=True,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: SEEDANCE_480P_PRICE_MULTIPLIER,
                    VideoResolution.P720: 1.0,
                    VideoResolution.P1080: SEEDANCE_2_0_1080P_PRICE_MULTIPLIER,
                    VideoResolution.P4K: SEEDANCE_2_0_4K_PRICE_MULTIPLIER,
                },
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.SEEDANCE_2_0_MINI_IMAGE_TO_VIDEO,
        key='seedance_2_0_mini_image_to_video',
        short_key='seedance_2_0_mini',
        name='Seedance 2.0 Mini',
        model_name='Seedance 2.0 Mini',
        category=TaskCategory.IMAGE_TO_VIDEO,
        categories=[TaskCategory.TEXT_TO_VIDEO],  # 支持文生视频
        provider=TaskProvider.VOLCENGINE,
        driver_name=DriverKey.SEEDANCE_2_0_MINI_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.SEEDANCE_2_0_MINI_VOLCENGINE_V1,
        implementations=[
            DriverImplementation.SEEDANCE_2_0_MINI_VOLCENGINE_V1,
            DriverImplementation.SEEDANCE_2_0_MINI_VOLCENGINE_OVERSEA_V1,
            DriverImplementation.SEEDANCE_2_0_MINI_KKIDC_V1,
            DriverImplementation.SEEDANCE_2_0_MINI_HUIMENGI_V1,
            DriverImplementation.SEEDANCE_2_0_MINI_TOPENROUTER_V1,
        ],
        supported_ratios=['9:16', '16:9'],
        supported_durations=[5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
        default_ratio='9:16',
        default_duration=5,
        sort_order=40,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME, ImageMode.MULTI_REFERENCE],
        supports_last_frame=True,  # 支持首尾帧
        supports_ref_audio_video=True,  # 支持参考音频和视频
        supports_voice_input=True,  # 参考生自动带入角色音色
        max_multi_ref_images=9,
        supports_grid_merge=True,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: SEEDANCE_480P_PRICE_MULTIPLIER,
                    VideoResolution.P720: 1.0,
                },
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.SEEDANCE_2_5_IMAGE_TO_VIDEO,
        key='seedance_2_5_image_to_video',
        short_key='seedance_2_5',
        name='Seedance 2.5',
        model_name='Seedance 2.5',
        category=TaskCategory.IMAGE_TO_VIDEO,
        categories=[TaskCategory.TEXT_TO_VIDEO],  # 支持文生视频
        provider=TaskProvider.VOLCENGINE,
        driver_name=DriverKey.SEEDANCE_2_5_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.SEEDANCE_2_5_VOLCENGINE_V1,
        implementations=[
            DriverImplementation.SEEDANCE_2_5_VOLCENGINE_V1,
            DriverImplementation.SEEDANCE_2_5_HUIMENGI_V1,
            DriverImplementation.SEEDANCE_2_5_TOPENROUTER_V1,
        ],
        supported_ratios=['9:16', '16:9'],
        # 输出视频时长 [4,30]s 或 -1（创建视频生成任务 API duration 参数）。
        # 注意：官方文档「2~30s」指参考视频/音频素材的时长限制，并非输出放开
        # 2~4s；2026-11 曾误读后上线 2/3s 档，实测被 API 拒绝任务直接失败，已收回。
        supported_durations=[4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30],
        default_ratio='9:16',
        default_duration=5,
        sort_order=41,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME, ImageMode.MULTI_REFERENCE],
        supports_last_frame=True,  # 支持首尾帧
        supports_ref_audio_video=True,  # 支持参考音频和视频（含纯音频输入）
        supports_voice_input=True,  # 参考生自动带入角色音色
        max_multi_ref_images=30,  # 2.5 支持最多 30 张参考图
        supports_grid_merge=True,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: SEEDANCE_480P_PRICE_MULTIPLIER,
                    VideoResolution.P720: 1.0,
                    VideoResolution.P1080: SEEDANCE_2_5_1080P_PRICE_MULTIPLIER,
                },
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.SEEDANCE_2_5_FLASH_IMAGE_TO_VIDEO,
        key='seedance_2_5_flash_image_to_video',
        short_key='seedance_2_5_flash',
        # 2026-11-12 发布：doubao-seedance-2-5-flash-261115，生成速度较 2.5 约 2 倍。
        # 仅 480P/720P（不支持 1080P）；单段最长 30s；单次最多 10 个参考。
        # 官方价 46 元/百万 tokens（文生/图生，不含视频输入），720P ≈ 0.99 元/秒
        # （较 2.5 便宜约 34%）；算力 = ceil(秒 × 0.99 ÷ 0.04)（贴本口径，720P 基价），
        # 480P 由 SEEDANCE_480P_PRICE_MULTIPLIER 倍率折算，上线实测后可后台热调
        name='Seedance 2.5 Flash',
        model_name='Seedance 2.5 Flash',
        category=TaskCategory.IMAGE_TO_VIDEO,
        categories=[TaskCategory.TEXT_TO_VIDEO],  # 支持文生视频
        provider=TaskProvider.VOLCENGINE,
        driver_name=DriverKey.SEEDANCE_2_5_FLASH_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.SEEDANCE_2_5_FLASH_VOLCENGINE_V1,
        implementations=[
            DriverImplementation.SEEDANCE_2_5_FLASH_VOLCENGINE_V1,   # 火山引擎国内版
            DriverImplementation.SEEDANCE_2_5_FLASH_TOPENROUTER_V1,  # TopenRouter 网关
        ],
        supported_ratios=['9:16', '16:9'],
        # 输出视频时长 [4,30]s 或 -1（与 2.5 一致；官方从未放开 2~4s 输出，
        # 文档中「2~30s」是参考素材时长限制）。2/3s 档实测被 API 拒绝已收回。
        supported_durations=[4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30],
        default_ratio='9:16',
        default_duration=5,
        computing_power={  # 720P 基价（元/秒 0.99 ÷ 0.04 = 24.75 算力/秒，ceil）
            4: 99,
            5: 124, 6: 149, 7: 174, 8: 198, 9: 223, 10: 248,
            11: 273, 12: 297, 13: 322, 14: 347, 15: 372, 16: 396,
            17: 421, 18: 446, 19: 471, 20: 495, 21: 520, 22: 545,
            23: 570, 24: 594, 25: 619, 26: 644, 27: 669, 28: 693,
            29: 718, 30: 743,
        },
        sort_order=42,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME, ImageMode.MULTI_REFERENCE],
        supports_last_frame=True,  # 支持首尾帧
        supports_ref_audio_video=True,  # 支持参考音频和视频
        supports_voice_input=True,  # 参考生自动带入角色音色
        max_multi_ref_images=10,  # Flash 官方限制单次最多 10 个参考
        supports_grid_merge=True,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: SEEDANCE_480P_PRICE_MULTIPLIER,
                    VideoResolution.P720: 1.0,
                    # Flash 官方不支持 1080P，不提供该档位
                },
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.SEEDANCE_2_6_IMAGE_TO_VIDEO,
        key='seedance_2_6_image_to_video',
        short_key='seedance_2_6',
        # doubao-seedance-2-6-261215：720P / 1080P / 4K（官方不支持 480P）；参考素材上限
        # 30 图 / 10 视频 / 10 音频，参考音频与视频总时长 ≤30s；输出时长 [4,30]s 或 -1。
        # 算力表落在实现方级（SEEDANCE_2_6_720P_COMPUTING_POWER，含视频输入 30s 上限口径），
        # 任务级不写 computing_power：任务级优先于实现方级，写了会挡住按实现方后台热调。
        name='Seedance 2.6',
        model_name='Seedance 2.6',
        category=TaskCategory.IMAGE_TO_VIDEO,
        categories=[TaskCategory.TEXT_TO_VIDEO],  # 支持文生视频
        provider=TaskProvider.VOLCENGINE,
        driver_name=DriverKey.SEEDANCE_2_6_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.SEEDANCE_2_6_VOLCENGINE_V1,
        implementations=[
            DriverImplementation.SEEDANCE_2_6_VOLCENGINE_V1,   # 火山引擎国内版
            DriverImplementation.SEEDANCE_2_6_TOPENROUTER_V1,  # TopenRouter 网关（数据宝）
        ],
        supported_ratios=['9:16', '16:9'],
        # 输出视频时长 [4,30]s 或 -1（官方 duration 下限 4s；「2~30s」是参考素材时长限制）
        supported_durations=[4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30],
        default_ratio='9:16',
        default_duration=5,
        sort_order=43,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME, ImageMode.MULTI_REFERENCE],
        supports_last_frame=True,  # 支持首尾帧
        supports_ref_audio_video=True,  # 支持参考音频和视频（含纯音频输入）
        supports_voice_input=True,  # 参考生自动带入角色音色
        max_multi_ref_images=30,  # 2.6 支持最多 30 张参考图
        supports_grid_merge=True,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P720: 1.0,
                    VideoResolution.P1080: SEEDANCE_2_6_1080P_PRICE_MULTIPLIER,
                    VideoResolution.P4K: SEEDANCE_2_6_4K_PRICE_MULTIPLIER,
                },
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.SEEDANCE_2_6_FLASH_IMAGE_TO_VIDEO,
        key='seedance_2_6_flash_image_to_video',
        short_key='seedance_2_6_flash',
        # doubao-seedance-2-6-flash-261215：火山直连 480P / 720P / 1080P（不支持 4K）；
        # TopenRouter（数据宝）接口文档仅列 720p / 1080p，按文档收窄该实现方档位。
        # 参考素材上限 10 图 / 5 视频 / 5 音频，总时长 ≤30s；输出时长 [4,30]s 或 -1。
        name='Seedance 2.6 Flash',
        model_name='Seedance 2.6 Flash',
        category=TaskCategory.IMAGE_TO_VIDEO,
        categories=[TaskCategory.TEXT_TO_VIDEO],  # 支持文生视频
        provider=TaskProvider.VOLCENGINE,
        driver_name=DriverKey.SEEDANCE_2_6_FLASH_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.SEEDANCE_2_6_FLASH_VOLCENGINE_V1,
        implementations=[
            DriverImplementation.SEEDANCE_2_6_FLASH_VOLCENGINE_V1,   # 火山引擎国内版
            DriverImplementation.SEEDANCE_2_6_FLASH_TOPENROUTER_V1,  # TopenRouter 网关（数据宝）
        ],
        supported_ratios=['9:16', '16:9'],
        supported_durations=[4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30],
        default_ratio='9:16',
        default_duration=5,
        sort_order=44,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME, ImageMode.MULTI_REFERENCE],
        supports_last_frame=True,  # 支持首尾帧
        supports_ref_audio_video=True,  # 支持参考音频和视频
        supports_voice_input=True,  # 参考生自动带入角色音色
        max_multi_ref_images=10,  # Flash 官方限制单次最多 10 个参考图
        supports_grid_merge=True,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: SEEDANCE_2_6_FLASH_480P_PRICE_MULTIPLIER,
                    VideoResolution.P720: 1.0,
                    VideoResolution.P1080: SEEDANCE_2_6_FLASH_1080P_PRICE_MULTIPLIER,
                },
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.HAPPY_HORSE_IMAGE_TO_VIDEO,
        key='happy_horse_image_to_video',
        short_key='happy_horse',
        name='Happy Horse (首帧)',
        model_name='Happy Horse',
        variant_label='首帧',
        legacy_names=['Happy Horse (首帧)'],
        category=TaskCategory.IMAGE_TO_VIDEO,
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.HAPPY_HORSE_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.HAPPY_HORSE_DASHSCOPE_V1,
        supported_ratios=['9:16', '16:9', '1:1', '2:3', '3:2'],
        supported_durations=[3, 5, 8, 10, 15],
        default_ratio='9:16',
        default_duration=5,
        sort_order=41,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME],  # 仅支持首帧（API限制有且仅有1张）
        supports_last_frame=False,  # 不支持尾帧
        supports_ref_audio_video=False,  # 支持参考音频和视频
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={VideoResolution.P720: 1.0, VideoResolution.P1080: 1.5},
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.HAPPY_HORSE_REFERENCE_TO_VIDEO,
        key='happy_horse_reference_to_video',
        short_key='happy_horse_r2v',
        name='Happy Horse (多参考)',
        model_name='Happy Horse',
        variant_label='多参考',
        legacy_names=['Happy Horse (多参考)'],
        category=TaskCategory.IMAGE_TO_VIDEO,
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.HAPPY_HORSE_REFERENCE_TO_VIDEO,
        implementation=DriverImplementation.HAPPY_HORSE_DASHSCOPE_R2V_V1,
        supported_ratios=['16:9', '9:16', '3:4', '4:3', '1:1'],
        supported_durations=[3, 5, 8, 10, 15],
        default_ratio='16:9',
        default_duration=5,
        sort_order=42,
        supported_image_modes=[ImageMode.MULTI_REFERENCE],  # 多参考图模式
        supports_last_frame=False,  # 不支持尾帧
        supports_ref_audio_video=False,  # 不支持参考音频和视频
        max_multi_ref_images=9,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={VideoResolution.P720: 1.0, VideoResolution.P1080: 1.5},
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.HAPPY_HORSE_TEXT_TO_VIDEO,
        key='happy_horse_text_to_video',
        short_key='happy_horse_t2v',
        name='Happy Horse',
        model_name='Happy Horse',
        category=TaskCategory.TEXT_TO_VIDEO,
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.HAPPY_HORSE_TEXT_TO_VIDEO,
        implementation=DriverImplementation.HAPPY_HORSE_DASHSCOPE_T2V_V1,
        supported_ratios=['16:9', '9:16', '1:1', '4:3', '3:4'],
        supported_durations=[3, 5, 8, 10, 15],
        default_ratio='16:9',
        default_duration=5,
        sort_order=43,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={VideoResolution.P720: 1.0, VideoResolution.P1080: 1.5},
                default=1.0
            )
        ],
    ),

    UnifiedTaskConfig(
        id=TaskTypeId.WAN3_IMAGE_TO_VIDEO,
        key='wan3_image_to_video',
        short_key='wan3_i2v',
        name='万相3.0 (首尾帧)',
        model_name='万相3.0',
        variant_label='首尾帧',
        category=TaskCategory.IMAGE_TO_VIDEO,
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.WAN3_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.WAN3_VIDEO_DASHSCOPE_V1,
        implementations=[
            DriverImplementation.WAN3_VIDEO_DASHSCOPE_V1,
            DriverImplementation.WAN3_VIDEO_PRIME_DASHSCOPE_V1,
            DriverImplementation.WAN3_VIDEO_AUTODL_V1,
            DriverImplementation.WAN3_VIDEO_PRIME_AUTODL_V1,
        ],
        supported_ratios=['adaptive', '16:9', '4:3', '1:1', '3:4', '9:16'],
        supported_durations=[2, 3, 5, 8, 10, 15, 20, 25, 30],
        default_ratio='adaptive',
        default_duration=5,
        sort_order=44,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME],
        supports_last_frame=True,  # 支持尾帧
        supports_ref_audio_video=False,  # 首尾帧模式不支持参考音频和视频
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: 0.5,
                    VideoResolution.P720: 1.0,
                    VideoResolution.P1080: 2.0,
                },
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.WAN3_REFERENCE_TO_VIDEO,
        key='wan3_reference_to_video',
        short_key='wan3_r2v',
        name='万相3.0 (参考生)',
        model_name='万相3.0',
        variant_label='参考生',
        category=TaskCategory.IMAGE_TO_VIDEO,
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.WAN3_REFERENCE_TO_VIDEO,
        implementation=DriverImplementation.WAN3_VIDEO_DASHSCOPE_R2V_V1,
        implementations=[
            DriverImplementation.WAN3_VIDEO_DASHSCOPE_R2V_V1,
            DriverImplementation.WAN3_VIDEO_PRIME_DASHSCOPE_R2V_V1,
            DriverImplementation.WAN3_VIDEO_AUTODL_R2V_V1,
            DriverImplementation.WAN3_VIDEO_PRIME_AUTODL_R2V_V1,
        ],
        supported_ratios=['adaptive', '16:9', '4:3', '1:1', '3:4', '9:16'],
        supported_durations=[2, 3, 5, 8, 10, 15, 20, 25, 30],
        default_ratio='adaptive',
        default_duration=5,
        sort_order=45,
        supported_image_modes=[ImageMode.MULTI_REFERENCE],  # 多参考图模式
        supports_last_frame=False,
        supports_ref_audio_video=True,  # 支持参考音频和视频
        max_multi_ref_images=10,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: 0.5,
                    VideoResolution.P720: 1.0,
                    VideoResolution.P1080: 2.0,
                },
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.WAN3_TEXT_TO_VIDEO,
        key='wan3_text_to_video',
        short_key='wan3_t2v',
        name='万相3.0 (文生)',
        model_name='万相3.0',
        variant_label='文生',
        category=TaskCategory.TEXT_TO_VIDEO,
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.WAN3_TEXT_TO_VIDEO,
        implementation=DriverImplementation.WAN3_VIDEO_DASHSCOPE_T2V_V1,
        implementations=[
            DriverImplementation.WAN3_VIDEO_DASHSCOPE_T2V_V1,
            DriverImplementation.WAN3_VIDEO_PRIME_DASHSCOPE_T2V_V1,
            DriverImplementation.WAN3_VIDEO_AUTODL_T2V_V1,
            DriverImplementation.WAN3_VIDEO_PRIME_AUTODL_T2V_V1,
        ],
        supported_ratios=['adaptive', '16:9', '4:3', '1:1', '3:4', '9:16'],
        supported_durations=[2, 3, 5, 8, 10, 15, 20, 25, 30],
        default_ratio='adaptive',
        default_duration=5,
        sort_order=46,
        supported_image_modes=[],  # 文生视频不需要图片输入
        supports_last_frame=False,
        supports_ref_audio_video=False,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: 0.5,
                    VideoResolution.P720: 1.0,
                    VideoResolution.P1080: 2.0,
                },
                default=1.0
            )
        ],
    ),

    # ==================== HappyWan ====================
    UnifiedTaskConfig(
        id=TaskTypeId.HAPPYWAN_IMAGE_TO_VIDEO,
        key='happywan_image_to_video',
        short_key='happywan_i2v',
        name='HappyWan (首尾帧)',
        model_name='HappyWan',
        variant_label='首尾帧',
        category=TaskCategory.IMAGE_TO_VIDEO,
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.HAPPYWAN_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.HAPPYWAN_DASHSCOPE_V1,
        implementations=[
            DriverImplementation.HAPPYWAN_DASHSCOPE_V1,
            DriverImplementation.HAPPYWAN_TOPENROUTER_V1,
        ],
        supported_ratios=HAPPYWAN_SUPPORTED_RATIOS,
        supported_durations=HAPPYWAN_SUPPORTED_DURATIONS,
        default_ratio='adaptive',
        default_duration=5,
        sort_order=50,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME],
        supports_last_frame=True,
        supports_ref_audio_video=False,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: 0.5,
                    VideoResolution.P720: 1.0,
                    VideoResolution.P1080: 2.0,
                },
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.HAPPYWAN_REFERENCE_TO_VIDEO,
        key='happywan_reference_to_video',
        short_key='happywan_r2v',
        name='HappyWan (参考生)',
        model_name='HappyWan',
        variant_label='参考生',
        category=TaskCategory.IMAGE_TO_VIDEO,
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.HAPPYWAN_REFERENCE_TO_VIDEO,
        implementation=DriverImplementation.HAPPYWAN_DASHSCOPE_R2V_V1,
        implementations=[
            DriverImplementation.HAPPYWAN_DASHSCOPE_R2V_V1,
            DriverImplementation.HAPPYWAN_TOPENROUTER_R2V_V1,
        ],
        supported_ratios=HAPPYWAN_SUPPORTED_RATIOS,
        supported_durations=HAPPYWAN_SUPPORTED_DURATIONS,
        default_ratio='adaptive',
        default_duration=5,
        sort_order=51,
        supported_image_modes=[ImageMode.MULTI_REFERENCE],
        supports_last_frame=False,
        supports_ref_audio_video=True,
        max_multi_ref_images=50,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: 0.5,
                    VideoResolution.P720: 1.0,
                    VideoResolution.P1080: 2.0,
                },
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.HAPPYWAN_TEXT_TO_VIDEO,
        key='happywan_text_to_video',
        short_key='happywan_t2v',
        name='HappyWan (文生)',
        model_name='HappyWan',
        variant_label='文生',
        category=TaskCategory.TEXT_TO_VIDEO,
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.HAPPYWAN_TEXT_TO_VIDEO,
        implementation=DriverImplementation.HAPPYWAN_DASHSCOPE_T2V_V1,
        implementations=[
            DriverImplementation.HAPPYWAN_DASHSCOPE_T2V_V1,
            DriverImplementation.HAPPYWAN_TOPENROUTER_T2V_V1,
        ],
        supported_ratios=HAPPYWAN_SUPPORTED_RATIOS,
        supported_durations=HAPPYWAN_SUPPORTED_DURATIONS,
        default_ratio='adaptive',
        default_duration=5,
        sort_order=52,
        supported_image_modes=[],
        supports_last_frame=False,
        supports_ref_audio_video=False,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: 0.5,
                    VideoResolution.P720: 1.0,
                    VideoResolution.P1080: 2.0,
                },
                default=1.0
            )
        ],
    ),

    # ==================== HappyWan Prime（独立模型，不与标准版共用任务） ====================
    UnifiedTaskConfig(
        id=TaskTypeId.HAPPYWAN_PRIME_IMAGE_TO_VIDEO,
        key='happywan_prime_image_to_video',
        short_key='happywan_prime_i2v',
        name='HappyWan Prime (首尾帧)',
        model_name='HappyWan Prime',
        variant_label='首尾帧',
        category=TaskCategory.IMAGE_TO_VIDEO,
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.HAPPYWAN_PRIME_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.HAPPYWAN_PRIME_DASHSCOPE_V1,
        implementations=[
            DriverImplementation.HAPPYWAN_PRIME_DASHSCOPE_V1,
            DriverImplementation.HAPPYWAN_PRIME_TOPENROUTER_V1,
        ],
        supported_ratios=HAPPYWAN_SUPPORTED_RATIOS,
        supported_durations=HAPPYWAN_SUPPORTED_DURATIONS,
        default_ratio='adaptive',
        default_duration=5,
        sort_order=53,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME],
        supports_last_frame=True,
        supports_ref_audio_video=False,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: 0.5,
                    VideoResolution.P720: 1.0,
                    VideoResolution.P1080: 2.0,
                },
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.HAPPYWAN_PRIME_REFERENCE_TO_VIDEO,
        key='happywan_prime_reference_to_video',
        short_key='happywan_prime_r2v',
        name='HappyWan Prime (参考生)',
        model_name='HappyWan Prime',
        variant_label='参考生',
        category=TaskCategory.IMAGE_TO_VIDEO,
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.HAPPYWAN_PRIME_REFERENCE_TO_VIDEO,
        implementation=DriverImplementation.HAPPYWAN_PRIME_DASHSCOPE_R2V_V1,
        implementations=[
            DriverImplementation.HAPPYWAN_PRIME_DASHSCOPE_R2V_V1,
            DriverImplementation.HAPPYWAN_PRIME_TOPENROUTER_R2V_V1,
        ],
        supported_ratios=HAPPYWAN_SUPPORTED_RATIOS,
        supported_durations=HAPPYWAN_SUPPORTED_DURATIONS,
        default_ratio='adaptive',
        default_duration=5,
        sort_order=54,
        supported_image_modes=[ImageMode.MULTI_REFERENCE],
        supports_last_frame=False,
        supports_ref_audio_video=True,
        max_multi_ref_images=50,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: 0.5,
                    VideoResolution.P720: 1.0,
                    VideoResolution.P1080: 2.0,
                },
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.HAPPYWAN_PRIME_TEXT_TO_VIDEO,
        key='happywan_prime_text_to_video',
        short_key='happywan_prime_t2v',
        name='HappyWan Prime (文生)',
        model_name='HappyWan Prime',
        variant_label='文生',
        category=TaskCategory.TEXT_TO_VIDEO,
        provider=TaskProvider.DUOMI,
        driver_name=DriverKey.HAPPYWAN_PRIME_TEXT_TO_VIDEO,
        implementation=DriverImplementation.HAPPYWAN_PRIME_DASHSCOPE_T2V_V1,
        implementations=[
            DriverImplementation.HAPPYWAN_PRIME_DASHSCOPE_T2V_V1,
            DriverImplementation.HAPPYWAN_PRIME_TOPENROUTER_T2V_V1,
        ],
        supported_ratios=HAPPYWAN_SUPPORTED_RATIOS,
        supported_durations=HAPPYWAN_SUPPORTED_DURATIONS,
        default_ratio='adaptive',
        default_duration=5,
        sort_order=55,
        supported_image_modes=[],
        supports_last_frame=False,
        supports_ref_audio_video=False,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: 0.5,
                    VideoResolution.P720: 1.0,
                    VideoResolution.P1080: 2.0,
                },
                default=1.0
            )
        ],
    ),

    # ==================== Vidu Q3 ====================
    UnifiedTaskConfig(
        id=TaskTypeId.VIDU_Q3_TEXT_TO_VIDEO,
        key='vidu_q3_text_to_video',
        short_key='vidu_q3_t2v',
        name='Vidu-Q3 (文生)',
        model_name='Vidu Q3',
        variant_label='文生',
        category=TaskCategory.TEXT_TO_VIDEO,
        provider=TaskProvider.VIDU,
        driver_name=DriverKey.VIDU_Q3_TEXT_TO_VIDEO,
        implementation=DriverImplementation.VIDU_Q3_T2V_TURBO_V1,
        supported_ratios=['16:9', '9:16', '3:4', '4:3', '1:1'],
        supported_durations=[3, 5, 8, 10, 16],
        default_ratio='16:9',
        default_duration=5,
        sort_order=47,
        supported_image_modes=[],  # 文生视频不需要图片输入
        supports_last_frame=False,
        supports_ref_audio_video=False,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    # turbo 档精确比例（540P 7积分/720P 12积分/1080P 13积分）；pro 档由 DB 实现方修饰符覆盖
                    VideoResolution.P540: 0.6363,
                    VideoResolution.P720: 1.0,
                    VideoResolution.P1080: 1.0909,
                },
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.VIDU_Q3_IMAGE_TO_VIDEO,
        key='vidu_q3_image_to_video',
        short_key='vidu_q3_i2v',
        name='Vidu-Q3 (首尾帧)',
        model_name='Vidu Q3',
        variant_label='首尾帧',
        category=TaskCategory.IMAGE_TO_VIDEO,
        provider=TaskProvider.VIDU,
        driver_name=DriverKey.VIDU_Q3_IMAGE_TO_VIDEO,
        implementation=DriverImplementation.VIDU_Q3_I2V_TURBO_V1,
        supported_ratios=['9:16', '16:9', '1:1'],
        supported_durations=[3, 5, 8, 10, 16],
        default_ratio='9:16',
        default_duration=5,
        sort_order=48,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME],  # 支持首尾帧（1-2张图片）
        supports_last_frame=True,  # 真正支持尾帧
        supports_ref_audio_video=False,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    # turbo 档精确比例（540P 7积分/720P 12积分/1080P 13积分）；pro 档由 DB 实现方修饰符覆盖
                    VideoResolution.P540: 0.6363,
                    VideoResolution.P720: 1.0,
                    VideoResolution.P1080: 1.0909,
                },
                default=1.0
            )
        ],
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.VIDU_Q3_REFERENCE_TO_VIDEO,
        key='vidu_q3_reference_to_video',
        short_key='vidu_q3_r2v',
        name='Vidu-Q3 (参考生)',
        model_name='Vidu Q3',
        variant_label='参考生',
        category=TaskCategory.IMAGE_TO_VIDEO,
        provider=TaskProvider.VIDU,
        driver_name=DriverKey.VIDU_Q3_REFERENCE_TO_VIDEO,
        implementation=DriverImplementation.VIDU_Q3_R2V_TURBO_V1,
        supported_ratios=['16:9', '9:16', '1:1'],
        supported_durations=[3, 5, 8, 10, 16],
        default_ratio='16:9',
        default_duration=5,
        sort_order=49,
        supported_image_modes=[ImageMode.MULTI_REFERENCE],  # 多参考图模式（1-7张）
        max_multi_ref_images=7,
        supports_last_frame=False,
        supports_ref_audio_video=False,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    # turbo 档精确比例（540P 4积分/720P 10积分/1080P 13积分）；pro 档由 DB 实现方修饰符覆盖
                    VideoResolution.P540: 0.4444,
                    VideoResolution.P720: 1.0,
                    VideoResolution.P1080: 1.3333,
                },
                default=1.0
            )
        ],
    ),

    # ==================== 数字人 ====================
    UnifiedTaskConfig(
        id=TaskTypeId.DIGITAL_HUMAN,
        key='digital_human',
        short_key='digital_human',
        name='wan2.2 数字人',
        model_name='Wan2.2',
        variant_label='数字人',
        category=TaskCategory.DIGITAL_HUMAN,
        provider=TaskProvider.RUNNINGHUB,
        driver_name=DriverKey.DIGITAL_HUMAN,
        implementation=DriverImplementation.DIGITAL_HUMAN_RUNNINGHUB_V1,
        supported_ratios=['9:16', '16:9', '1:1', '3:2', '2:3', '3:4', '4:3'],
        default_ratio='9:16',
        sort_order=40,
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.DIGITAL_HUMAN_LTX2_3_VOICE,
        key='digital_human_ltx2_3_voice',
        short_key='digital_human_ltx2_3_voice',
        name='LTX2.3 数字人',
        model_name='LTX2.3',
        variant_label='数字人',
        category=TaskCategory.DIGITAL_HUMAN,
        provider=TaskProvider.RUNNINGHUB,
        driver_name=DriverKey.DIGITAL_HUMAN_LTX2_3_VOICE,
        implementation=DriverImplementation.LTX2_3_WITH_VOICE_RUNNINGHUB_V1,
        supported_ratios=['9:16', '16:9', '1:1', '3:2', '2:3', '3:4', '4:3'],
        default_ratio='9:16',
        sort_order=41,
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.DIGITAL_HUMAN_MINIMAX_H3,
        key='digital_human_minimax_h3',
        short_key='digital_human_minimax_h3',
        name='MiniMax H3 数字人',
        model_name='MiniMax H3',
        variant_label='数字人',
        category=TaskCategory.DIGITAL_HUMAN,
        provider=TaskProvider.RUNNINGHUB,
        driver_name=DriverKey.DIGITAL_HUMAN_MINIMAX_H3,
        implementation=DriverImplementation.DIGITAL_HUMAN_MINIMAX_H3_RUNNINGHUB_V1,
        implementations=[
            DriverImplementation.DIGITAL_HUMAN_MINIMAX_H3_RUNNINGHUB_V1,   # RunningHub（默认）
            DriverImplementation.DIGITAL_HUMAN_MINIMAX_H3_XIANGONGYUN_V1,  # 仙宫云自托管固定镜头（需 xiangongyun 配置）
            # [搁置 2026-11-27] DriverImplementation.DIGITAL_HUMAN_MINIMAX_H3_COMPSHARE_V1,  # 优云智算自托管固定镜头（需 compshare 凭据）
        ],
        computing_power=0,
        # 显存充裕后恢复 4-15（官方规格）；>15s 走营销分段拼接
        supported_durations=[4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
        default_duration=10,
        sort_order=42,
    ),

    # ==================== 图片/视频增强 ====================
    UnifiedTaskConfig(
        id=TaskTypeId.IMAGE_ENHANCE,
        key='image_enhance',
        short_key='image_enhance',
        name='图片高清放大',
        model_name='图片高清放大',
        category=TaskCategory.VISUAL_ENHANCE,
        provider=TaskProvider.LOCAL,
        implementation='local_enhance',
        sort_order=50,
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.VIDEO_ENHANCE,
        key='video_enhance',
        short_key='video_enhance',
        name='AI视频高清修复',
        model_name='AI 视频高清修复',
        category=TaskCategory.VISUAL_ENHANCE,
        provider=TaskProvider.RUNNINGHUB,
        driver_name=DriverKey.VIDEO_ENHANCE,
        implementation=DriverImplementation.VIDEO_ENHANCE_RUNNINGHUB_V1,
        implementations=[DriverImplementation.VIDEO_ENHANCE_RUNNINGHUB_V1],
        # 按视频秒数计费（4-15 档），表见 VIDEO_ENHANCE_COMPUTING_POWER
        computing_power=VIDEO_ENHANCE_COMPUTING_POWER,
        supported_durations=sorted(VIDEO_ENHANCE_COMPUTING_POWER),
        default_duration=5,
        sort_order=51,
        # 用户可选参数 schema（唯一事实来源在模块顶部，见 VIDEO_ENHANCE_PARAMS_SCHEMA）
        params_schema=VIDEO_ENHANCE_PARAMS_SCHEMA,
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.VIDEO_WATERMARK_REMOVE,
        key='video_watermark_remove',
        short_key='video_watermark',
        name='视频去水印',
        model_name='视频去水印',
        category=TaskCategory.VISUAL_ENHANCE,
        provider=TaskProvider.RUNNINGHUB,
        driver_name=DriverKey.VIDEO_WATERMARK_REMOVE,
        implementation=DriverImplementation.VIDEO_WATERMARK_RUNNINGHUB_V1,
        implementations=[DriverImplementation.VIDEO_WATERMARK_RUNNINGHUB_V1],
        computing_power=0,
        supported_ratios=[],
        supported_durations=sorted(MINIMAX_H3_720P_COMPUTING_POWER),
        default_duration=5,
        # 基础接口已接入。模型选择器先隐藏，避免没有上传入口时被选中。
        hidden=True,
        sort_order=52,
    ),
    UnifiedTaskConfig(
        id=TaskTypeId.VIDEO_CHARACTER_REPLACE,
        key='video_character_replace',
        short_key='video_char_replace',
        name='视频人物替换',
        model_name='视频人物替换',
        variant_label='MiniMax H3',
        category=TaskCategory.VIDEO_EDIT,
        provider=TaskProvider.AUTODL,
        driver_name=DriverKey.VIDEO_CHARACTER_REPLACE,
        implementation=DriverImplementation.MINIMAX_H3_CHAR_REPLACE_AUTODL_V1,
        implementations=[
            DriverImplementation.MINIMAX_H3_CHAR_REPLACE_AUTODL_V1,      # AutoDL.Art 托管工作流 zm_titim（默认）
            DriverImplementation.MINIMAX_H3_CHAR_REPLACE_YIJIANTONG_V1,  # 智剧一键通托管 API（槽位口径同 zm_titim，需 yijiantong 配置）
        ],
        # 按输出秒数计费（5-25 档），表见 VIDEO_CHARACTER_REPLACE_COMPUTING_POWER
        computing_power=VIDEO_CHARACTER_REPLACE_COMPUTING_POWER,
        supported_durations=sorted(VIDEO_CHARACTER_REPLACE_COMPUTING_POWER),
        default_duration=5,
        # 视频编辑类：参考视频必填（成片动作/运镜/原声跟随视频）+ 最多 9 张角色参考图
        supported_ratios=[],
        sort_order=53,
    ),

    # ==================== 音频 ====================
    UnifiedTaskConfig(
        id=TaskTypeId.AUDIO_GENERATE,
        key='audio_generate',
        short_key='audio_generate',
        name='AI音频生成',
        model_name='AI 音频生成',
        category=TaskCategory.AUDIO,
        provider=TaskProvider.LOCAL,
        computing_power=0,  # 音频生成不消耗算力
        sort_order=70,
    ),
]


# ============ 静态实现方配置 ============
ALL_IMPLEMENTATIONS: List[ImplementationConfig] = [
    # ==================== 多米供应商 ====================
    ImplementationConfig(
        name='sora2_duomi_v1',
        display_name='多米',
        driver_class='Sora2DuomiV1Driver',
        default_computing_power=18,
        enabled=True,
        description='多米平台 Sora2 接口',
        sort_order=1000.0,
        required_config_keys=['duomi.token']
    ),
    ImplementationConfig(
        name='kling_duomi_v1',
        display_name='多米',
        driver_class='KlingDuomiV1Driver',
        default_computing_power={5: 38, 10: 70},
        enabled=True,
        description='多米平台 Kling 接口',
        sort_order=2010.0,
        required_config_keys=['duomi.token']
    ),
    # ==================== Kling 通用聚合站点 ====================
    ImplementationConfig(
        name='kling_common_site0_v1',
        display_name='ZJTapi',
        driver_class='KlingCommonSite0V1Driver',
        default_computing_power={5: 38, 10: 70},
        enabled=True,
        description='ZJTapi Kling 接口',
        sort_order=2000.0,
        site_number=0,
        required_config_keys=['api_aggregator.site_0.api_key']
    ),
    ImplementationConfig(
        name='kling_common_site1_v1',
        display_name='聚合站点1',
        driver_class='KlingCommonSite1V1Driver',
        default_computing_power={5: 38, 10: 70},
        enabled=True,
        description='聚合站点1 Kling 接口',
        sort_order=2020.0,
        site_number=1,
        required_config_keys=['api_aggregator.site_1.api_key', 'api_aggregator.site_1.base_url']
    ),
    ImplementationConfig(
        name='kling_common_site2_v1',
        display_name='聚合站点2',
        driver_class='KlingCommonSite2V1Driver',
        default_computing_power={5: 38, 10: 70},
        enabled=True,
        description='聚合站点2 Kling 接口',
        sort_order=2030.0,
        site_number=2,
        required_config_keys=['api_aggregator.site_2.api_key', 'api_aggregator.site_2.base_url']
    ),
    ImplementationConfig(
        name='kling_common_site3_v1',
        display_name='聚合站点3',
        driver_class='KlingCommonSite3V1Driver',
        default_computing_power={5: 38, 10: 70},
        enabled=True,
        description='聚合站点3 Kling 接口',
        sort_order=2040.0,
        site_number=3,
        required_config_keys=['api_aggregator.site_3.api_key', 'api_aggregator.site_3.base_url']
    ),
    ImplementationConfig(
        name='kling_common_site4_v1',
        display_name='聚合站点4',
        driver_class='KlingCommonSite4V1Driver',
        default_computing_power={5: 38, 10: 70},
        enabled=True,
        description='聚合站点4 Kling 接口',
        sort_order=2050.0,
        site_number=4,
        required_config_keys=['api_aggregator.site_4.api_key', 'api_aggregator.site_4.base_url']
    ),
    ImplementationConfig(
        name='kling_common_site5_v1',
        display_name='聚合站点5',
        driver_class='KlingCommonSite5V1Driver',
        default_computing_power={5: 38, 10: 70},
        enabled=True,
        description='聚合站点5 Kling 接口',
        sort_order=2060.0,
        site_number=5,
        required_config_keys=['api_aggregator.site_5.api_key', 'api_aggregator.site_5.base_url']
    ),
    ImplementationConfig(
        name='duomi_gpt_image_v1',
        display_name='多米',
        driver_class='GptImageDuomiV1Driver',
        default_computing_power=2,
        enabled=True,
        description='多米平台 GPT Image 2 接口（仅支持1K分辨率）',
        sort_order=3200.0,
        required_config_keys=['duomi.token']
    ),
    # ==================== GPT Image 2 通用聚合站点 ====================
    ImplementationConfig(
        name='gpt_image_common_site0_v1',
        display_name='ZJTapi',
        driver_class='GptImageCommonSite0V1Driver',
        default_computing_power=2,
        enabled=True,
        description='ZJT官方',
        sort_order=3100.0,
        sync_mode=True,  # 同步模式
        site_number=0,
        required_config_keys=['api_aggregator.site_0.api_key']
    ),
    ImplementationConfig(
        name='gpt_image_common_site1_v1',
        display_name='gpt_site1',
        driver_class='GptImageCommonSite1V1Driver',
        default_computing_power=2,
        enabled=True,
        description='site 1',
        sort_order=3210.0,
        sync_mode=True,
        site_number=1,
        required_config_keys=['api_aggregator.site_1.api_key', 'api_aggregator.site_1.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_common_site2_v1',
        display_name='gpt site2',
        driver_class='GptImageCommonSite2V1Driver',
        default_computing_power=2,
        enabled=True,
        description='site 2',
        sort_order=3220.0,
        sync_mode=True,
        site_number=2,
        required_config_keys=['api_aggregator.site_2.api_key', 'api_aggregator.site_2.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_common_site3_v1',
        display_name='gpt site3',
        driver_class='GptImageCommonSite3V1Driver',
        default_computing_power=2,
        enabled=True,
        description='site3',
        sort_order=3230.0,
        sync_mode=True,
        site_number=3,
        required_config_keys=['api_aggregator.site_3.api_key', 'api_aggregator.site_3.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_common_site4_v1',
        display_name='gpt site4',
        driver_class='GptImageCommonSite4V1Driver',
        default_computing_power=2,
        enabled=True,
        description='site 4',
        sort_order=3240.0,
        sync_mode=True,
        site_number=4,
        required_config_keys=['api_aggregator.site_4.api_key', 'api_aggregator.site_4.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_common_site5_v1',
        display_name='gpt site5',
        driver_class='GptImageCommonSite5V1Driver',
        default_computing_power=2,
        enabled=True,
        description='site 5',
        sort_order=3250.0,
        sync_mode=True,
        site_number=5,
        required_config_keys=['api_aggregator.site_5.api_key', 'api_aggregator.site_5.base_url']
    ),

    # ==================== GPT Image 2.5（sunburst / flare 各两个实现方：多米 + ZJT官方站点） ====================
    ImplementationConfig(
        name='duomi_gpt_image_2_5_sunburst_v1',
        display_name='多米',
        driver_class='GptImage25DuomiSunburstV1Driver',
        default_computing_power=2,
        enabled=True,
        description='多米平台 GPT Image 2.5 Sunburst 接口（异步任务轮询）',
        sort_order=3300.0,
        required_config_keys=['duomi.token']
    ),
    ImplementationConfig(
        name='duomi_gpt_image_2_5_flare_v1',
        display_name='多米',
        driver_class='GptImage25DuomiFlareV1Driver',
        default_computing_power=2,
        enabled=True,
        description='多米平台 GPT Image 2.5 Flare 接口（异步任务轮询）',
        sort_order=3310.0,
        required_config_keys=['duomi.token']
    ),
    ImplementationConfig(
        name='gpt_image_2_5_common_sunburst_site0_v1',
        display_name='ZJTapi',
        driver_class='GptImage25CommonSunburstSite0V1Driver',
        default_computing_power=2,
        enabled=True,
        description='ZJT官方 GPT Image 2.5 Sunburst 接口（同步）',
        sort_order=3400.0,
        sync_mode=True,
        site_number=0,
        required_config_keys=['api_aggregator.site_0.api_key']
    ),
    ImplementationConfig(
        name='gpt_image_2_5_common_sunburst_site1_v1',
        display_name='gpt_site1',
        driver_class='GptImage25CommonSunburstSite1V1Driver',
        default_computing_power=2,
        enabled=True,
        description='聚合站点1 GPT Image 2.5 Sunburst 接口（同步）',
        sort_order=3410.0,
        sync_mode=True,
        site_number=1,
        required_config_keys=['api_aggregator.site_1.api_key', 'api_aggregator.site_1.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_2_5_common_sunburst_site2_v1',
        display_name='gpt_site2',
        driver_class='GptImage25CommonSunburstSite2V1Driver',
        default_computing_power=2,
        enabled=True,
        description='聚合站点2 GPT Image 2.5 Sunburst 接口（同步）',
        sort_order=3420.0,
        sync_mode=True,
        site_number=2,
        required_config_keys=['api_aggregator.site_2.api_key', 'api_aggregator.site_2.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_2_5_common_sunburst_site3_v1',
        display_name='gpt_site3',
        driver_class='GptImage25CommonSunburstSite3V1Driver',
        default_computing_power=2,
        enabled=True,
        description='聚合站点3 GPT Image 2.5 Sunburst 接口（同步）',
        sort_order=3430.0,
        sync_mode=True,
        site_number=3,
        required_config_keys=['api_aggregator.site_3.api_key', 'api_aggregator.site_3.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_2_5_common_sunburst_site4_v1',
        display_name='gpt_site4',
        driver_class='GptImage25CommonSunburstSite4V1Driver',
        default_computing_power=2,
        enabled=True,
        description='聚合站点4 GPT Image 2.5 Sunburst 接口（同步）',
        sort_order=3440.0,
        sync_mode=True,
        site_number=4,
        required_config_keys=['api_aggregator.site_4.api_key', 'api_aggregator.site_4.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_2_5_common_sunburst_site5_v1',
        display_name='gpt_site5',
        driver_class='GptImage25CommonSunburstSite5V1Driver',
        default_computing_power=2,
        enabled=True,
        description='聚合站点5 GPT Image 2.5 Sunburst 接口（同步）',
        sort_order=3450.0,
        sync_mode=True,
        site_number=5,
        required_config_keys=['api_aggregator.site_5.api_key', 'api_aggregator.site_5.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_2_5_common_flare_site0_v1',
        display_name='ZJTapi',
        driver_class='GptImage25CommonFlareSite0V1Driver',
        default_computing_power=2,
        enabled=True,
        description='ZJT官方 GPT Image 2.5 Flare 接口（同步）',
        sort_order=3500.0,
        sync_mode=True,
        site_number=0,
        required_config_keys=['api_aggregator.site_0.api_key']
    ),
    ImplementationConfig(
        name='gpt_image_2_5_common_flare_site1_v1',
        display_name='gpt_site1',
        driver_class='GptImage25CommonFlareSite1V1Driver',
        default_computing_power=2,
        enabled=True,
        description='聚合站点1 GPT Image 2.5 Flare 接口（同步）',
        sort_order=3510.0,
        sync_mode=True,
        site_number=1,
        required_config_keys=['api_aggregator.site_1.api_key', 'api_aggregator.site_1.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_2_5_common_flare_site2_v1',
        display_name='gpt_site2',
        driver_class='GptImage25CommonFlareSite2V1Driver',
        default_computing_power=2,
        enabled=True,
        description='聚合站点2 GPT Image 2.5 Flare 接口（同步）',
        sort_order=3520.0,
        sync_mode=True,
        site_number=2,
        required_config_keys=['api_aggregator.site_2.api_key', 'api_aggregator.site_2.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_2_5_common_flare_site3_v1',
        display_name='gpt_site3',
        driver_class='GptImage25CommonFlareSite3V1Driver',
        default_computing_power=2,
        enabled=True,
        description='聚合站点3 GPT Image 2.5 Flare 接口（同步）',
        sort_order=3530.0,
        sync_mode=True,
        site_number=3,
        required_config_keys=['api_aggregator.site_3.api_key', 'api_aggregator.site_3.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_2_5_common_flare_site4_v1',
        display_name='gpt_site4',
        driver_class='GptImage25CommonFlareSite4V1Driver',
        default_computing_power=2,
        enabled=True,
        description='聚合站点4 GPT Image 2.5 Flare 接口（同步）',
        sort_order=3540.0,
        sync_mode=True,
        site_number=4,
        required_config_keys=['api_aggregator.site_4.api_key', 'api_aggregator.site_4.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_2_5_common_flare_site5_v1',
        display_name='gpt_site5',
        driver_class='GptImage25CommonFlareSite5V1Driver',
        default_computing_power=2,
        enabled=True,
        description='聚合站点5 GPT Image 2.5 Flare 接口（同步）',
        sort_order=3550.0,
        sync_mode=True,
        site_number=5,
        required_config_keys=['api_aggregator.site_5.api_key', 'api_aggregator.site_5.base_url']
    ),

    # ==================== GPT Image 2.6（sunburst / flare 两个独立模型，各 7 个实现方：多米 + site_0~5） ====================
    # 定价分流（2026-11-20 起，业务决定）：任务级 computing_power=0，基准下沉到实现方——
    # - 多米（异步）：2 点（渠道定价，低于 openlux 实测成本， knowingly）；
    # - 通用站点 site_0~5（同步，走 openlux 网关）：7 点 = 1K PNG 默认品质真实成本基准
    #   （$0.031 ≈ 5.6 算力 + ~25% 毛利，推导见 GPT_IMAGE_2_6_POWER_MODIFIERS），
    #   画质/GIF 帧数等修饰符维度仅对通用站点生效（多米不透传，见 build_image_task_billing_context）。
    ImplementationConfig(
        name='duomi_gpt_image_2_6_sunburst_v1',
        display_name='多米',
        driver_class='GptImage26DuomiSunburstV1Driver',
        default_computing_power=2,  # 渠道基准价，不按 openlux 成本定价
        enabled=True,
        description='多米平台 GPT Image 2.6 Sunburst 接口（异步任务轮询）',
        sort_order=3600.0,
        required_config_keys=['duomi.token']
    ),
    ImplementationConfig(
        name='duomi_gpt_image_2_6_flare_v1',
        display_name='多米',
        driver_class='GptImage26DuomiFlareV1Driver',
        default_computing_power=2,  # 渠道基准价，不按 openlux 成本定价
        enabled=True,
        description='多米平台 GPT Image 2.6 Flare 接口（异步任务轮询）',
        sort_order=3610.0,
        required_config_keys=['duomi.token']
    ),
    ImplementationConfig(
        name='gpt_image_2_6_common_sunburst_site0_v1',
        display_name='ZJTapi',
        driver_class='GptImage26CommonSunburstSite0V1Driver',
        default_computing_power=7,  # openlux 实测成本基准
        enabled=True,
        description='ZJT官方 GPT Image 2.6 Sunburst 接口（同步）',
        sort_order=3700.0,
        sync_mode=True,
        site_number=0,
        required_config_keys=['api_aggregator.site_0.api_key']
    ),
    ImplementationConfig(
        name='gpt_image_2_6_common_sunburst_site1_v1',
        display_name='gpt_site1',
        driver_class='GptImage26CommonSunburstSite1V1Driver',
        default_computing_power=7,  # openlux 实测成本基准
        enabled=True,
        description='聚合站点1 GPT Image 2.6 Sunburst 接口（同步）',
        sort_order=3710.0,
        sync_mode=True,
        site_number=1,
        required_config_keys=['api_aggregator.site_1.api_key', 'api_aggregator.site_1.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_2_6_common_sunburst_site2_v1',
        display_name='gpt_site2',
        driver_class='GptImage26CommonSunburstSite2V1Driver',
        default_computing_power=7,  # openlux 实测成本基准
        enabled=True,
        description='聚合站点2 GPT Image 2.6 Sunburst 接口（同步）',
        sort_order=3720.0,
        sync_mode=True,
        site_number=2,
        required_config_keys=['api_aggregator.site_2.api_key', 'api_aggregator.site_2.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_2_6_common_sunburst_site3_v1',
        display_name='gpt_site3',
        driver_class='GptImage26CommonSunburstSite3V1Driver',
        default_computing_power=7,  # openlux 实测成本基准
        enabled=True,
        description='聚合站点3 GPT Image 2.6 Sunburst 接口（同步）',
        sort_order=3730.0,
        sync_mode=True,
        site_number=3,
        required_config_keys=['api_aggregator.site_3.api_key', 'api_aggregator.site_3.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_2_6_common_sunburst_site4_v1',
        display_name='gpt_site4',
        driver_class='GptImage26CommonSunburstSite4V1Driver',
        default_computing_power=7,  # openlux 实测成本基准
        enabled=True,
        description='聚合站点4 GPT Image 2.6 Sunburst 接口（同步）',
        sort_order=3740.0,
        sync_mode=True,
        site_number=4,
        required_config_keys=['api_aggregator.site_4.api_key', 'api_aggregator.site_4.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_2_6_common_sunburst_site5_v1',
        display_name='gpt_site5',
        driver_class='GptImage26CommonSunburstSite5V1Driver',
        default_computing_power=7,  # openlux 实测成本基准
        enabled=True,
        description='聚合站点5 GPT Image 2.6 Sunburst 接口（同步）',
        sort_order=3750.0,
        sync_mode=True,
        site_number=5,
        required_config_keys=['api_aggregator.site_5.api_key', 'api_aggregator.site_5.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_2_6_common_flare_site0_v1',
        display_name='ZJTapi',
        driver_class='GptImage26CommonFlareSite0V1Driver',
        default_computing_power=7,  # openlux 实测成本基准
        enabled=True,
        description='ZJT官方 GPT Image 2.6 Flare 接口（同步）',
        sort_order=3800.0,
        sync_mode=True,
        site_number=0,
        required_config_keys=['api_aggregator.site_0.api_key']
    ),
    ImplementationConfig(
        name='gpt_image_2_6_common_flare_site1_v1',
        display_name='gpt_site1',
        driver_class='GptImage26CommonFlareSite1V1Driver',
        default_computing_power=7,  # openlux 实测成本基准
        enabled=True,
        description='聚合站点1 GPT Image 2.6 Flare 接口（同步）',
        sort_order=3810.0,
        sync_mode=True,
        site_number=1,
        required_config_keys=['api_aggregator.site_1.api_key', 'api_aggregator.site_1.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_2_6_common_flare_site2_v1',
        display_name='gpt_site2',
        driver_class='GptImage26CommonFlareSite2V1Driver',
        default_computing_power=7,  # openlux 实测成本基准
        enabled=True,
        description='聚合站点2 GPT Image 2.6 Flare 接口（同步）',
        sort_order=3820.0,
        sync_mode=True,
        site_number=2,
        required_config_keys=['api_aggregator.site_2.api_key', 'api_aggregator.site_2.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_2_6_common_flare_site3_v1',
        display_name='gpt_site3',
        driver_class='GptImage26CommonFlareSite3V1Driver',
        default_computing_power=7,  # openlux 实测成本基准
        enabled=True,
        description='聚合站点3 GPT Image 2.6 Flare 接口（同步）',
        sort_order=3830.0,
        sync_mode=True,
        site_number=3,
        required_config_keys=['api_aggregator.site_3.api_key', 'api_aggregator.site_3.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_2_6_common_flare_site4_v1',
        display_name='gpt_site4',
        driver_class='GptImage26CommonFlareSite4V1Driver',
        default_computing_power=7,  # openlux 实测成本基准
        enabled=True,
        description='聚合站点4 GPT Image 2.6 Flare 接口（同步）',
        sort_order=3840.0,
        sync_mode=True,
        site_number=4,
        required_config_keys=['api_aggregator.site_4.api_key', 'api_aggregator.site_4.base_url']
    ),
    ImplementationConfig(
        name='gpt_image_2_6_common_flare_site5_v1',
        display_name='gpt_site5',
        driver_class='GptImage26CommonFlareSite5V1Driver',
        default_computing_power=7,  # openlux 实测成本基准
        enabled=True,
        description='聚合站点5 GPT Image 2.6 Flare 接口（同步）',
        sort_order=3850.0,
        sync_mode=True,
        site_number=5,
        required_config_keys=['api_aggregator.site_5.api_key', 'api_aggregator.site_5.base_url']
    ),

    # ==================== API 聚合器站点 ====================
    ImplementationConfig(
        name='gemini_image_preview_site0_v1',
        display_name='ZJTapi',
        driver_class='GeminiImagePreviewSite0V1Driver',
        default_computing_power=2,
        enabled=True,
        description='ZJT官方',
        sort_order=10500.0,
        site_number=0,
        sync_mode=True,  # 同步模式
        required_config_keys=['api_aggregator.site_0.api_key']
    ),
    ImplementationConfig(
        name='gemini_duomi_v1',
        display_name='多米',
        driver_class='GeminiDuomiV1Driver',
        default_computing_power=2,
        enabled=True,
        description='多米平台 Gemini 接口',
        sort_order=10800.0,
        required_config_keys=['duomi.token']
    ),
    ImplementationConfig(
        name='gemini_nano_banana_3_duomi_v1',
        display_name='多米',
        driver_class='GeminiNanoBanana3DuomiV1Driver',
        default_computing_power=3,
        enabled=True,
        description='多米平台 gemini-nano-banana-3 图片生成/编辑接口（异步轮询）',
        sort_order=10810.0,
        required_config_keys=['duomi.token']
    ),
    ImplementationConfig(
        name='gemini_image_preview_site1_v1',
        display_name='Site 1',
        driver_class='GeminiImagePreviewSite1V1Driver',
        default_computing_power=2,
        enabled=True,
        description='API聚合器站点 1',
        sort_order=11000.0,
        site_number=1,
        sync_mode=True,  # 同步模式
        required_config_keys=['api_aggregator.site_1.api_key', 'api_aggregator.site_1.base_url']
    ),
    ImplementationConfig(
        name='gemini_image_preview_site2_v1',
        display_name='Site 2',
        driver_class='GeminiImagePreviewSite2V1Driver',
        default_computing_power=2,
        enabled=True,
        description='API聚合器站点 2',
        sort_order=12000.0,
        site_number=2,
        sync_mode=True,  # 同步模式
        required_config_keys=['api_aggregator.site_2.api_key', 'api_aggregator.site_2.base_url']
    ),
    ImplementationConfig(
        name='gemini_image_preview_site3_v1',
        display_name='Site 3',
        driver_class='GeminiImagePreviewSite3V1Driver',
        default_computing_power=2,
        enabled=True,
        description='API聚合器站点 3',
        sort_order=13000.0,
        site_number=3,
        sync_mode=True,  # 同步模式
        required_config_keys=['api_aggregator.site_3.api_key', 'api_aggregator.site_3.base_url']
    ),
    ImplementationConfig(
        name='gemini_image_preview_site4_v1',
        display_name='Site 4',
        driver_class='GeminiImagePreviewSite4V1Driver',
        default_computing_power=2,
        enabled=True,
        description='API聚合器站点 4',
        sort_order=14000.0,
        site_number=4,
        sync_mode=True,  # 同步模式
        required_config_keys=['api_aggregator.site_4.api_key', 'api_aggregator.site_4.base_url']
    ),
    ImplementationConfig(
        name='gemini_image_preview_site5_v1',
        display_name='Site 5',
        driver_class='GeminiImagePreviewSite5V1Driver',
        default_computing_power=2,
        enabled=True,
        description='API聚合器站点 5',
        sort_order=15000.0,
        site_number=5,
        sync_mode=True,  # 同步模式
        required_config_keys=['api_aggregator.site_5.api_key', 'api_aggregator.site_5.base_url']
    ),
    ImplementationConfig(
        name='veo3_duomi_v1',
        display_name='多米',
        driver_class='Veo3DuomiV1Driver',
        default_computing_power=6,
        enabled=False,
        description='多米平台 VEO3 接口（已禁用：成功率太低）',
        sort_order=4000.0,
        required_config_keys=['duomi.token']
    ),
    ImplementationConfig(
        name='veo3_common_site0_v1',
        display_name='ZJTapi',
        driver_class='Veo3CommonSite0V1Driver',
        default_computing_power=6,
        enabled=False,
        description='ZJTapi（已禁用：成功率太低）',
        sort_order=3900.0,
        site_number=0,
        required_config_keys=['api_aggregator.site_0.api_key']
    ),
    ImplementationConfig(
        name='veo3_common_site1_v1',
        display_name='聚合站点1',
        driver_class='Veo3CommonSite1V1Driver',
        default_computing_power=6,
        enabled=False,
        description='聚合站点1（已禁用：成功率太低）',
        sort_order=4510.0,
        site_number=1,
        required_config_keys=['api_aggregator.site_1.api_key', 'api_aggregator.site_1.base_url']
    ),
    ImplementationConfig(
        name='veo3_common_site2_v1',
        display_name='聚合站点2',
        driver_class='Veo3CommonSite2V1Driver',
        default_computing_power=6,
        enabled=False,
        description='聚合站点2（已禁用：成功率太低）',
        sort_order=4520.0,
        site_number=2,
        required_config_keys=['api_aggregator.site_2.api_key', 'api_aggregator.site_2.base_url']
    ),
    ImplementationConfig(
        name='veo3_common_site3_v1',
        display_name='聚合站点3',
        driver_class='Veo3CommonSite3V1Driver',
        default_computing_power=6,
        enabled=False,
        description='聚合站点3（已禁用：成功率太低）',
        sort_order=4530.0,
        site_number=3,
        required_config_keys=['api_aggregator.site_3.api_key', 'api_aggregator.site_3.base_url']
    ),
    ImplementationConfig(
        name='veo3_common_site4_v1',
        display_name='聚合站点4',
        driver_class='Veo3CommonSite4V1Driver',
        default_computing_power=6,
        enabled=False,
        description='聚合站点4（已禁用：成功率太低）',
        sort_order=4540.0,
        site_number=4,
        required_config_keys=['api_aggregator.site_4.api_key', 'api_aggregator.site_4.base_url']
    ),
    ImplementationConfig(
        name='veo3_common_site5_v1',
        display_name='聚合站点5',
        driver_class='Veo3CommonSite5V1Driver',
        default_computing_power=6,
        enabled=False,
        description='聚合站点5（已禁用：成功率太低）',
        sort_order=4550.0,
        site_number=5,
        required_config_keys=['api_aggregator.site_5.api_key', 'api_aggregator.site_5.base_url']
    ),
    ImplementationConfig(
        name='grok_duomi_v1',
        display_name='多米',
        driver_class='GrokDuomiV1Driver',
        default_computing_power={6: 8, 10: 8, 15: 16},
        enabled=True,
        description='多米平台 Grok 接口',
        sort_order=4500.0,
        required_config_keys=['duomi.token']
    ),
    ImplementationConfig(
        name='grok_common_site0_v1',
        display_name='ZJTapi',
        driver_class='GrokCommonSite0V1Driver',
        default_computing_power={6: 35, 10: 55, 15: 80},
        enabled=True,
        description='ZJTapi',
        sort_order=4450.0,
        required_config_keys=['api_aggregator.site_0.api_key']
    ),
    ImplementationConfig(
        name='grok_common_site1_v1',
        display_name='Grok 站点1',
        driver_class='GrokCommonSite1V1Driver',
        default_computing_power={6: 6, 10: 8, 15: 12},
        enabled=True,
        description='Grok 站点1',
        sort_order=4560.0,
        required_config_keys=['api_aggregator.site_1.api_key', 'api_aggregator.site_1.base_url']
    ),
    ImplementationConfig(
        name='grok_common_site2_v1',
        display_name='Grok 站点2',
        driver_class='GrokCommonSite2V1Driver',
        default_computing_power={6: 6, 10: 8, 15: 12},
        enabled=True,
        description='Grok 站点2',
        sort_order=4570.0,
        required_config_keys=['api_aggregator.site_2.api_key', 'api_aggregator.site_2.base_url']
    ),
    ImplementationConfig(
        name='grok_common_site3_v1',
        display_name='Grok 站点3',
        driver_class='GrokCommonSite3V1Driver',
        default_computing_power={6: 6, 10: 8, 15: 12},
        enabled=True,
        description='Grok 站点3',
        sort_order=4580.0,
        required_config_keys=['api_aggregator.site_3.api_key', 'api_aggregator.site_3.base_url']
    ),
    ImplementationConfig(
        name='grok_common_site4_v1',
        display_name='Grok 站点4',
        driver_class='GrokCommonSite4V1Driver',
        default_computing_power={6: 6, 10: 8, 15: 12},
        enabled=True,
        description='Grok 站点4',
        sort_order=4590.0,
        required_config_keys=['api_aggregator.site_4.api_key', 'api_aggregator.site_4.base_url']
    ),
    ImplementationConfig(
        name='grok_common_site5_v1',
        display_name='Grok 站点5',
        driver_class='GrokCommonSite5V1Driver',
        default_computing_power={6: 6, 10: 8, 15: 12},
        enabled=True,
        description='Grok 站点5',
        sort_order=4600.0,
        required_config_keys=['api_aggregator.site_5.api_key', 'api_aggregator.site_5.base_url']
    ),
    # 慧梦网关 Grok：成本 0.05 元/秒，1 算力 = 0.04 元，按 5% 利润向上取整
    # 6s: ceil(0.3/0.04*1.05)=8；10s: ceil(0.5/0.04*1.05)=14；15s: ceil(0.75/0.04*1.05)=20
    ImplementationConfig(
        name=DriverImplementation.GROK_HUIMENGI_V1,
        display_name='huimengi',
        driver_class='GrokHuimengiV1Driver',
        default_computing_power={6: 8, 10: 14, 15: 20},
        enabled=True,
        description='慧梦网关 Grok 视频（grok-video-channel）',
        sort_order=4610.0,
        required_config_keys=['huimengi.api_key']
    ),

    # ==================== RunningHub 供应商 ====================
    ImplementationConfig(
        name='ltx2_runninghub_v1',
        display_name='RunningHub',
        driver_class='Ltx2RunninghubV1Driver',
        default_computing_power=6,
        enabled=True,
        description='RunningHub LTX2.0 接口',
        sort_order=5000.0,
        required_config_keys=['runninghub.api_key']
    ),
    ImplementationConfig(
        name='ltx2.3_runninghub_v1',
        display_name='RunningHub',
        driver_class='Ltx2Dot3RunninghubV1Driver',
        default_computing_power=6,
        enabled=True,
        description='RunningHub LTX2.3 接口',
        sort_order=5100.0,
        required_config_keys=['runninghub.api_key']
    ),
    ImplementationConfig(
        name='wan22_runninghub_v1',
        display_name='RunningHub',
        driver_class='Wan22RunninghubV1Driver',
        default_computing_power={5: 8, 10: 18},
        enabled=True,
        description='RunningHub Wan2.2 接口',
        sort_order=6000.0,
        required_config_keys=['runninghub.api_key']
    ),
    ImplementationConfig(
        name='qwen_multi_angle_runninghub_v1',
        display_name='RunningHub',
        driver_class='QwenMultiAngleRunninghubV1Driver',
        default_computing_power=4,
        enabled=True,
        description='RunningHub Qwen 多角度图片编辑接口',
        sort_order=7500.0,
        required_config_keys=['runninghub.api_key']
    ),
    ImplementationConfig(
        name=DriverImplementation.RUNNINGHUB_AI_APP_IMAGE_V1,
        display_name='RunningHub',
        driver_class='RunninghubAiAppImageV1Driver',
        default_computing_power=2,
        enabled=True,
        description='qwenimage2.1 图片接口（图片编辑 + 文生图）',
        sort_order=7510.0,
        required_config_keys=['runninghub.api_key']
    ),
    ImplementationConfig(
        name=DriverImplementation.RUNNINGHUB_AI_APP_MOSS_V1,
        display_name='RunningHub',
        driver_class='RunninghubAiAppMossV1Driver',
        default_computing_power=1,
        enabled=True,
        description='moss 文生图接口（仅文生图）',
        sort_order=7511.0,
        required_config_keys=['runninghub.api_key']
    ),
    ImplementationConfig(
        name='digital_human_runninghub_v1',
        display_name='RunningHub',
        driver_class='DigitalHumanRunninghubV1Driver',
        default_computing_power=12,
        enabled=True,
        description='RunningHub 数字人接口',
        sort_order=7000.0,
        required_config_keys=['runninghub.api_key']
    ),
    ImplementationConfig(
        name='ltx2_3_with_voice_runninghub_v1',
        display_name='RunningHub',
        driver_class='Ltx23WithVoiceRunninghubV1Driver',
        default_computing_power=6,
        enabled=True,
        description='RunningHub LTX2.3 With Voice 接口（数字人）',
        sort_order=7001.0,
        required_config_keys=['runninghub.api_key']
    ),
    ImplementationConfig(
        name='minimax_h3_runninghub_v1',
        display_name='RunningHub',
        driver_class='MinimaxH3RunninghubV1Driver',
        default_computing_power=MINIMAX_H3_RUNNINGHUB_720P_COMPUTING_POWER,
        enabled=True,
        description='RunningHub MiniMax H3 首尾帧图生视频接口（FL2VA 音频修复版）',
        sort_order=5200.0,
        required_config_keys=['runninghub.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='minimax_h3_turbo_runninghub_v1',
        display_name='RunningHub（加速版）',
        driver_class='MinimaxH3TurboRunninghubV1Driver',
        default_computing_power=MINIMAX_H3_RUNNINGHUB_720P_COMPUTING_POWER,  # 复用 H3 首尾帧版算力表
        enabled=True,
        description='RunningHub MiniMax H3 图生视频加速版接口（webapp 2092199541612306434，支持首尾帧）',
        sort_order=5202.0,
        required_config_keys=['runninghub.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='minimax_h3_reference_runninghub_v1',
        display_name='RunningHub',
        driver_class='MinimaxH3ReferenceRunninghubV1Driver',
        default_computing_power=MINIMAX_H3_RUNNINGHUB_720P_COMPUTING_POWER,  # 复用 H3 首尾帧版算力表
        enabled=True,
        description='RunningHub MiniMax H3 参考生视频接口（多参考图，最多9张）',
        sort_order=5205.0,
        required_config_keys=['runninghub.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='minimax_h3_text_runninghub_v1',
        display_name='RunningHub',
        driver_class='MinimaxH3TextRunninghubV1Driver',
        default_computing_power=MINIMAX_H3_RUNNINGHUB_720P_COMPUTING_POWER,  # 复用 H3 首尾帧版算力表
        enabled=True,
        description='RunningHub MiniMax H3 文生视频接口（复用参考生工作流，素材槽位全空）',
        sort_order=5206.0,
        required_config_keys=['runninghub.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='minimax_h3_keyframe_ref_runninghub_v1',
        display_name='RunningHub（首帧参考）',
        driver_class='MinimaxH3KeyframeRefRunninghubV1Driver',
        default_computing_power=MINIMAX_H3_RUNNINGHUB_720P_COMPUTING_POWER,
        enabled=True,
        description='RunningHub MiniMax H3 首帧参考混合生视频（webapp 2108549232725680129，3 个图片槽 + 2 路音频）。挂载在参考生任务下，仅提示词点名「图N是首帧/尾帧」时兼容',
        # 排在参考生实现方（5205/5208）之前：未设偏好且点名首尾帧时，默认走能锁帧的混合模型
        sort_order=5204.0,
        required_config_keys=['runninghub.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720
    ),
    # MiniMax H3 AutoDL.Art ComfyUI 工作流（两步异步：提交 + 轮询，参考图/音频传公网 CDN URL）
    ImplementationConfig(
        name='minimax_h3_first_last_autodl_v1',
        display_name='AutoDL.Art',
        driver_class='MinimaxH3FirstLastAutodlV1Driver',
        default_computing_power=MINIMAX_H3_AUTODL_768P_COMPUTING_POWER,
        # 代码级硬禁用：上游 lightx2v 首帧和尾帧都必填，只有首帧会直接失败。
        # enabled=False 不能被 implementation_power_config 重新打开。
        enabled=False,
        description='AutoDL.Art MiniMax H3 首尾帧图生视频（默认关闭：工作流 minimax_h3_lightx2v 要求首帧和尾帧都有，不支持只有首帧）',
        sort_order=5203.0,
        # 跨供应商挂载：任务类型 34 原生供应商是 RunningHub，本实现方走 AutoDL.Art，
        # 必须显式标注，否则会被 RunningHub 密钥池/槽位逻辑误伤（401 事故根因）
        provider=TaskProvider.AUTODL,
        required_config_keys=['autodl.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720,
        # AutoDL 工作流支持 1-15s（15s 已实测出片），11-15s 为相对 RunningHub 的扩展档
        supported_durations=list(range(4, 16)),
        # autodl 480p/768p 成本比 0.8（0.040/0.050 元/秒），覆盖任务级 RunningHub 0.42 倍率，
        # 避免 480P 收价低于成本（DB implementation_power 可再覆盖）
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={VideoResolution.P480: MINIMAX_H3_AUTODL_480P_PRICE_MULTIPLIER},
                default=1.0
            )
        ]
    ),
    ImplementationConfig(
        name='minimax_h3_reference_autodl_v1',
        display_name='AutoDL.Art',
        driver_class='MinimaxH3ReferenceAutodlV1Driver',
        default_computing_power=MINIMAX_H3_AUTODL_768P_COMPUTING_POWER,  # 与首尾帧同价（0.05 元/秒 768p 高峰）
        enabled=True,
        description='AutoDL.Art MiniMax H3 参考生视频（工作流 minimax_h3_zm_u24，最多 9 参考图 + 3 参考音频，480p/768p）',
        sort_order=5208.0,
        # 跨供应商挂载：任务类型 37 原生供应商是 RunningHub，本实现方走 AutoDL.Art，
        # 必须显式标注，否则会被 RunningHub 密钥池/槽位逻辑误伤（401 事故根因）
        provider=TaskProvider.AUTODL,
        required_config_keys=['autodl.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720,
        supported_durations=list(range(4, 16)),
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={VideoResolution.P480: MINIMAX_H3_AUTODL_480P_PRICE_MULTIPLIER},
                default=1.0
            )
        ]
    ),
    # MiniMax H3 仙宫云自托管 ComfyUI（原生 ref2v 27 节点图直提交；实例生命周期
    # 由 XiangongyunInstanceManager 托管：任务到达自动开机、空闲 10 分钟自动关机停费）
    ImplementationConfig(
        name='minimax_h3_reference_xiangongyun_v1',
        display_name='仙宫云',
        driver_class='MinimaxH3ReferenceXiangongyunV1Driver',
        default_computing_power=MINIMAX_H3_XIANGONGYUN_720P_COMPUTING_POWER,
        enabled=True,
        description='仙宫云 MiniMax H3 参考生视频（自托管 ComfyUI 原生 ref2v 工作流，最多 9 参考图 + 3 参考音频；支持多实例池分配、按需开关机）',
        sort_order=5209.0,
        # 跨供应商挂载：任务类型 37 原生供应商是 RunningHub，本实现方走仙宫云，
        # 必须显式标注（口径同 AutoDL，防密钥池/槽位逻辑误伤）。
        # 实例可为成员 0 或任一 pool.N，具体至少一台的校验由驱动/池管理器完成。
        provider=TaskProvider.XIANGONGYUN,
        required_config_keys=['xiangongyun.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720,
        # 4-10s 收窄：24G 显存实测 640×1152@124帧 压线 23.8G，15s/360 帧必 OOM 不开放
        supported_durations=list(range(4, 11)),
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={VideoResolution.P480: MINIMAX_H3_XIANGONGYUN_480P_PRICE_MULTIPLIER},
                default=1.0
            )
        ]
    ),
    # MiniMax H3 仙宫云标准图生视频（FL2VA 首尾帧工作流，RHMiniMaxH3FL2VA 节点族自托管）
    ImplementationConfig(
        name='minimax_h3_i2v_xiangongyun_v1',
        display_name='仙宫云',
        driver_class='MinimaxH3I2vXiangongyunV1Driver',
        default_computing_power=MINIMAX_H3_XIANGONGYUN_720P_COMPUTING_POWER,
        enabled=True,
        description='仙宫云 MiniMax H3 标准图生视频（FL2VA 首帧+可选尾帧，模型生成音频；分辨率档位表与参考生一致 0.41/0.90MP）',
        sort_order=5211.0,
        # 跨供应商挂载：任务类型 34 原生供应商是 RunningHub，本实现方走仙宫云，
        # 必须显式标注（口径同 AutoDL，防密钥池/槽位逻辑误伤）。
        provider=TaskProvider.XIANGONGYUN,
        required_config_keys=['xiangongyun.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720,
        # 4-10s：与 RunningHub 版同口径（webapp 11-15s 段 OOM 风险 + 算力表无该档）
        supported_durations=list(range(4, 11)),
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={VideoResolution.P480: MINIMAX_H3_XIANGONGYUN_480P_PRICE_MULTIPLIER},
                default=1.0
            )
        ]
    ),
    # MiniMax H3 仙宫云首帧参考混合（6 图槽 + 2 音频，与 RunningHub KFR 同语义的自托管版）
    ImplementationConfig(
        name='minimax_h3_keyframe_ref_xiangongyun_v1',
        display_name='仙宫云（首帧参考）',
        driver_class='MinimaxH3KeyframeRefXiangongyunV1Driver',
        default_computing_power=MINIMAX_H3_XIANGONGYUN_720P_COMPUTING_POWER,
        enabled=True,
        description='仙宫云 MiniMax H3 首帧参考混合生视频（与 RunningHub 混合 webapp 同构：点名首尾帧锁帧/未点名全参考图，6 图槽 + 2 路音频）',
        sort_order=5213.0,
        # 跨供应商挂载口径同上；排序在仙宫云参考生（5209）之后，重试链末端兜底
        provider=TaskProvider.XIANGONGYUN,
        required_config_keys=['xiangongyun.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720,
        # 4-10s 收窄：与 ref2v 同一张 27 节点图，24G 显存约束一致
        supported_durations=list(range(4, 11)),
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={VideoResolution.P480: MINIMAX_H3_XIANGONGYUN_480P_PRICE_MULTIPLIER},
                default=1.0
            )
        ]
    ),
    # MiniMax H3 AutoDL Pro 自托管参考生（api.autodl.com 容器实例 Pro；与仙宫云同一
    # 张 ref2v 工作流图与素材逻辑（多重继承复用），仅实例池归属不同：autodl_pro 池
    # （开发者 Token 凭据、按需开关机、空闲自动关机停费）。算力口径照抄仙宫云同档
    # （同为自托管 4090 成本线，DB implementation_power 可覆盖）。
    ImplementationConfig(
        name='minimax_h3_reference_autodl_pro_v1',
        display_name='AutoDL Pro',
        driver_class='MinimaxH3ReferenceAutodlProV1Driver',
        default_computing_power=MINIMAX_H3_XIANGONGYUN_720P_COMPUTING_POWER,
        enabled=True,
        description='AutoDL Pro MiniMax H3 参考生视频（自托管 ComfyUI 原生 ref2v 工作流，与仙宫云同图；开发者 Token + 固定实例按需开关机，空闲自动关机停费）',
        sort_order=5215.0,
        # 跨供应商挂载：任务类型 37 原生供应商是 RunningHub，本实现方走 AutoDL Pro，
        # 必须显式标注（口径同仙宫云/AutoDL.Art，防密钥池/槽位逻辑误伤）。
        provider=TaskProvider.AUTODL_PRO,
        required_config_keys=['autodl_pro.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720,
        # 4-10s：与仙宫云同口径（同一张 27 节点 ref2v 图，显存约束一致）
        supported_durations=list(range(4, 11)),
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={VideoResolution.P480: MINIMAX_H3_XIANGONGYUN_480P_PRICE_MULTIPLIER},
                default=1.0
            )
        ]
    ),
    # MiniMax H3 AutoDL Pro 标准图生视频（复用仙宫云 FL2VA 工作流及算力档位）
    ImplementationConfig(
        name='minimax_h3_i2v_autodl_pro_v1',
        display_name='AutoDL Pro',
        driver_class='MinimaxH3I2vAutodlProV1Driver',
        default_computing_power=MINIMAX_H3_XIANGONGYUN_720P_COMPUTING_POWER,
        enabled=True,
        description='AutoDL Pro MiniMax H3 标准图生视频（自托管 ComfyUI FL2VA 工作流，首帧必填、尾帧可选，按需开关机）',
        sort_order=5216.0,
        provider=TaskProvider.AUTODL_PRO,
        required_config_keys=['autodl_pro.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720,
        supported_durations=list(range(4, 11)),
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={VideoResolution.P480: MINIMAX_H3_XIANGONGYUN_480P_PRICE_MULTIPLIER},
                default=1.0
            )
        ]
    ),
    ImplementationConfig(
        name='minimax_h3_character_replace_autodl_v1',
        display_name='AutoDL.Art',
        driver_class='MinimaxH3CharReplaceAutodlV1Driver',
        default_computing_power=VIDEO_CHARACTER_REPLACE_COMPUTING_POWER,
        enabled=True,
        description='AutoDL.Art MiniMax H3 视频人物替换（工作流 minimax_h3_zm_titim，参考视频必填 + 最多 9 参考图，5-25s，768p 竖/横跟随视频方向，原声保留）',
        sort_order=5210.0,
        # 任务类型 54 原生供应商即 AutoDL，仍显式标注（口径同上，防密钥池误伤）
        provider=TaskProvider.AUTODL,
        required_config_keys=['autodl.api_key'],
        # 输出仅 768p 一档（竖/横跟随参考视频方向，端点 ffprobe 探测后写入 extra_config）
        supported_video_resolutions=[
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720,
        supported_durations=list(range(5, 26)),
    ),
    # ==================== MiniMax H3 智剧一键通（任务式托管 API） ====================
    # 独立项目由第三方实现，契约见docs/drivers/《对外接口文档-智剧一键通H3视频接口.md》。
    # 传输层 = POST {base}/v1/h3/tasks + GET {base}/v1/h3/tasks/{task_id}（无实例池、
    # 无 ComfyUI 细节）；素材/提示词/时长/分辨率口径复用仙宫云子类（与 AutoDL Pro 同构的
    # 多重继承）。算力沿用 AutoDL 口径（MINIMAX_H3_AUTODL_768P_COMPUTING_POWER + 480P 倍率
    # 0.8 / 人物替换沿用 VIDEO_CHARACTER_REPLACE_COMPUTING_POWER），DB implementation_power 可覆盖。
    ImplementationConfig(
        name='minimax_h3_reference_yijiantong_v1',
        display_name='智剧一键通',
        driver_class='MinimaxH3ReferenceYijiantongV1Driver',
        default_computing_power=MINIMAX_H3_AUTODL_768P_COMPUTING_POWER,
        enabled=True,
        description='智剧一键通 MiniMax H3 参考生视频（任务式托管 API，素材逻辑复用仙宫云 ref2v：最多 9 参考图 + 3 参考音频，无参考视频槽）',
        sort_order=5217.0,
        # 跨供应商挂载：任务类型 37 原生供应商是 RunningHub，必须显式标注（口径同仙宫云/AutoDL）
        provider=TaskProvider.YIJIANTONG,
        # 只依赖密钥：base_url 走配置文件（后台不暴露），不作为实现方可见性门控
        required_config_keys=['yijiantong.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720,
        # 4-10s：与复用的仙宫云素材逻辑同口径（SelfHostedComfyBaseDriver 时长钳制 4-10）
        supported_durations=list(range(4, 11)),
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={VideoResolution.P480: MINIMAX_H3_AUTODL_480P_PRICE_MULTIPLIER},
                default=1.0
            )
        ]
    ),
    ImplementationConfig(
        name='minimax_h3_i2v_yijiantong_v1',
        display_name='智剧一键通',
        driver_class='MinimaxH3I2vYijiantongV1Driver',
        default_computing_power=MINIMAX_H3_AUTODL_768P_COMPUTING_POWER,
        enabled=True,
        description='智剧一键通 MiniMax H3 首尾帧图生视频（任务式托管 API，素材逻辑复用仙宫云 FL2VA：首帧必填、尾帧可选）',
        sort_order=5218.0,
        provider=TaskProvider.YIJIANTONG,
        required_config_keys=['yijiantong.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720,
        supported_durations=list(range(4, 11)),
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={VideoResolution.P480: MINIMAX_H3_AUTODL_480P_PRICE_MULTIPLIER},
                default=1.0
            )
        ]
    ),
    ImplementationConfig(
        name='minimax_h3_keyframe_ref_yijiantong_v1',
        display_name='智剧一键通（首帧参考）',
        driver_class='MinimaxH3KeyframeRefYijiantongV1Driver',
        default_computing_power=MINIMAX_H3_AUTODL_768P_COMPUTING_POWER,
        enabled=False,
        description='智剧一键通 MiniMax H3 首帧参考混合生视频（上游 keyframe_reference 本期未实现、提交必返 422，代码级硬禁用；与 KFR 同语义：点名首尾帧锁帧/未点名全参考图，6 图槽 + 2 路音频）',
        sort_order=5219.0,
        provider=TaskProvider.YIJIANTONG,
        required_config_keys=['yijiantong.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720,
        supported_durations=list(range(4, 11)),
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={VideoResolution.P480: MINIMAX_H3_AUTODL_480P_PRICE_MULTIPLIER},
                default=1.0
            )
        ]
    ),
    ImplementationConfig(
        name='minimax_h3_character_replace_yijiantong_v1',
        display_name='智剧一键通',
        driver_class='MinimaxH3CharReplaceYijiantongV1Driver',
        default_computing_power=VIDEO_CHARACTER_REPLACE_COMPUTING_POWER,
        enabled=True,
        description='智剧一键通 MiniMax H3 视频人物替换（任务式托管 API，槽位口径同 AutoDL.Art zm_titim：参考视频必填 + 最多 9 参考图，5-25s，768p 竖/横跟随视频方向，原声保留）',
        sort_order=5220.0,
        # 任务类型 54 原生供应商是 AutoDL，本实现方走智剧一键通，必须显式标注
        provider=TaskProvider.YIJIANTONG,
        required_config_keys=['yijiantong.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720,
        supported_durations=list(range(5, 26)),
    ),
    # MiniMax H3 图生视频 晨羽智云工作流（两步异步：submit + run/info 轮询，媒体直接传公网 URL）
    ImplementationConfig(
        name='minimax_h3_chenyu_v1',
        display_name='晨羽智云',
        driver_class='MinimaxH3ChenyuV1Driver',
        # 计费实测（2026-11-08 E2E 真实订单 wfrun_6d8c560538e1343a3b75）：
        # 提交时预冻结 quote 0.98 元/单仅为上限，实际按 GPU 分钟结算——4s@0.5MP
        # 实扣 0.156 元（GPU 实算 157s）；480P 实际档位 0.6MP（2026-11-09 修正，事故 13444）。
        # 2026-11-09 三家贴本重定价：720P(1MP) 成本口径 0.09 元/秒 → ceil(秒×2.25)；
        # 480P 成本口径取两实测较大者 0.039 元/秒（用户实测 0.0325 / 本方 E2E 0.039@0.5MP，
        # GPU 分钟计费存在 ±20% 波动，取上界防亏）→ 修饰符 0.44（ceil 后 0~25% 毛利）。
        # DB implementation_power 可再覆盖。
        default_computing_power={4: 9, 5: 12, 6: 14, 7: 16, 8: 18, 9: 21, 10: 23},
        enabled=True,
        description='晨羽智云 Minimax-H3 图生视频（工作流 wf_fe451b10caa4bf0a7c99，仅首帧，比例跟随首帧，480P/720P→0.6/1.0MP）',
        sort_order=5210.0,
        # 跨供应商挂载：任务类型 34 原生供应商是 RunningHub，本实现方走晨羽智云，
        # 必须显式标注，否则会被 RunningHub 密钥池/槽位逻辑误伤（同 AutoDL 401 事故教训）
        provider=TaskProvider.CHENYU,
        required_config_keys=['chenyu.api_key'],
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={VideoResolution.P480: 0.44},
                default=1.0
            )
        ],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720,
    ),
    ImplementationConfig(
        name='digital_human_minimax_h3_runninghub_v1',
        display_name='RunningHub',
        driver_class='DigitalHumanMinimaxH3RunninghubV1Driver',
        default_computing_power=MINIMAX_H3_DIGITAL_HUMAN_COMPUTING_POWER,
        enabled=True,
        description='RunningHub MiniMax H3 数字人接口（图片+音频+提示词）',
        sort_order=7002.0,
        required_config_keys=['runninghub.api_key'],
        # 分段任务走轮询模式：submit 快速下发各段并把段 taskId 写入 extra_config，
        # check_status 聚合各段状态、全部完成时拼接返回（RunningHub 原生异步习惯）
        # 分辨率经分镜偏好下发；驱动侧映射为 max_edge（480P→720, 720P→1280, 1080P→1920）
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P720,
    ),
    # MiniMax H3 仙宫云数字人固定镜头（音频驱动口型工作流自托管；成片时长=裁剪后音频实长）
    ImplementationConfig(
        name='digital_human_minimax_h3_xiangongyun_v1',
        display_name='仙宫云',
        driver_class='DigitalHumanMinimaxH3XiangongyunV1Driver',
        default_computing_power=MINIMAX_H3_XIANGONGYUN_DH_COMPUTING_POWER,
        enabled=True,
        description='仙宫云 MiniMax H3 数字人固定镜头（人台图+驱动音频+动作提示词；AudioCrop 裁剪 + VRGDG 口型驱动，成片时长严格等于音频实长）',
        sort_order=7003.0,
        # 跨供应商挂载：任务类型 35 原生供应商是 RunningHub，本实现方走仙宫云，
        # 必须显式标注（口径同 AutoDL，防密钥池/槽位逻辑误伤）。
        provider=TaskProvider.XIANGONGYUN,
        required_config_keys=['xiangongyun.api_key'],
        # 1080P（最长边 1920）在 24G 显存未实测，暂不开放（RunningHub 版保留 1080P）
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720,
        # 4-15 与 RunningHub 版同口径（时长=音频裁剪长度，计费按请求时长；
        # 11-15s 长片在 24G 显存待 E2E 验证，先保持档位开放由实现方配置兜底）
        supported_durations=list(range(4, 16)),
    ),
    # [搁置 2026-11-27] 优云智算（Compshare）四实现方已摘除注册：不挂入 ALL_IMPLEMENTATIONS，
    # 管理页不显示、调度不可达；定义整体移至文件尾部 COMPSHARE_IMPLEMENTATION_CONFIGS_SUSPENDED，
    # 重新启用时并回本列表，且恢复任务类型 implementations 与 constant.py
    # DRIVER_IMPLEMENTATION_MAPPING 中带 [搁置 2026-11-27] 注释的 compshare 行。
    ImplementationConfig(
        name='video_watermark_runninghub_v1',
        display_name='RunningHub',
        driver_class='VideoWatermarkRunninghubV1Driver',
        default_computing_power=MINIMAX_H3_720P_COMPUTING_POWER,
        enabled=True,
        description='RunningHub 视频去水印，按时长计费，算力与 MiniMax H3 720P 一致',
        sort_order=7100.0,
        required_config_keys=['runninghub.api_key']
    ),
    ImplementationConfig(
        name='video_enhance_runninghub_v1',
        display_name='RunningHub',
        driver_class='VideoEnhanceRunninghubV1Driver',
        default_computing_power=VIDEO_ENHANCE_COMPUTING_POWER,
        enabled=True,
        description='RunningHub 视频高清修复（OpenAPI v2 AI App），按时长计费，算力为 MiniMax H3 的 2 倍',
        sort_order=7110.0,
        required_config_keys=['runninghub.api_key']
    ),

    # ==================== Vidu 供应商 ====================
    ImplementationConfig(
        name='vidu_default',
        display_name='Vidu',
        driver_class='ViduDefaultDriver',
        default_computing_power={5: 16, 8: 22},
        enabled=True,
        description='Vidu 图生视频接口',
        sort_order=8000.0,
        required_config_keys=['vidu.token']
    ),
    ImplementationConfig(
        name='vidu_q2',
        display_name='Vidu Q2',
        driver_class='ViduQ2Driver',
        default_computing_power={5: 45, 8: 60},
        enabled=True,
        description='Vidu Q2 图生视频接口',
        sort_order=9000.0,
        required_config_keys=['vidu.token']
    ),

    # ==================== 火山引擎供应商 ====================
    ImplementationConfig(
        name='seedream5_volcengine_v1',
        display_name='火山引擎',
        driver_class='Seedream5VolcengineV1Driver',
        default_computing_power=6,
        enabled=True,
        description='火山引擎 Seedream 5.0 文生图接口',
        sort_order=10000.0,
        sync_mode=True,  # 同步模式
        required_config_keys=['volcengine.api_key']
    ),
    ImplementationConfig(
        name='seedance_1_5_pro_volcengine_v1',
        display_name='火山引擎',
        driver_class='Seedance15ProVolcengineV1Driver',
        default_computing_power={5: 46, 6: 56, 7: 66, 8: 76, 9: 85, 10: 94, 11: 103, 12: 112},
        enabled=True,
        description='火山引擎 Seedance 1.5 Pro 图生视频接口',
        sort_order=10500.0,
        required_config_keys=['volcengine.api_key']
    ),
    ImplementationConfig(
        name='seedance_2_0_fast_volcengine_v1',
        display_name='火山引擎',
        driver_class='Seedance20FastVolcengineV1Driver',
        default_computing_power={5: 238, 6: 250, 7: 262, 8: 274, 9: 285, 10: 297, 11: 309, 12: 321, 13: 333, 14: 345, 15: 357},
        enabled=True,
        description='火山引擎 Seedance 2.0 Fast 图生视频接口',
        sort_order=10600.0,
        required_config_keys=['volcengine.api_key'],
        supported_video_resolutions=SEEDANCE_FAST_MINI_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='seedance_2_0_volcengine_v1',
        display_name='火山引擎',
        driver_class='Seedance20VolcengineV1Driver',
        default_computing_power={5: 303, 6: 318, 7: 333, 8: 348, 9: 363, 10: 378, 11: 393, 12: 409, 13: 424, 14: 439, 15: 454},
        enabled=True,
        description='火山引擎 Seedance 2.0 图生视频接口',
        sort_order=10700.0,
        required_config_keys=['volcengine.api_key'],
        supported_video_resolutions=SEEDANCE_2_0_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='seedance_2_0_mini_volcengine_v1',
        display_name='火山引擎',
        driver_class='Seedance20MiniVolcengineV1Driver',
        default_computing_power={5: 152, 6: 159, 7: 167, 8: 174, 9: 182, 10: 189, 11: 197, 12: 204, 13: 212, 14: 220, 15: 227},
        enabled=True,
        description='火山引擎 Seedance 2.0 Mini 图生视频接口',
        sort_order=10650.0,
        required_config_keys=['volcengine.api_key'],
        supported_video_resolutions=SEEDANCE_FAST_MINI_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='seedance_2_5_volcengine_v1',
        display_name='火山引擎',
        driver_class='Seedance25VolcengineV1Driver',
        # 算力基于官方刊例价（单价 42 元/百万 token）推导，口径沿用 2.0「720p + 输入含视频且输入 15s」最高成本。
        # 公式：tokens = 38880×输出秒 + 21600×(15-4)；算力 = ceil(tokens×42÷40000) = ceil(40.824×N + 249.48)
        # 输出时长官方下限为 4s（[4,30]s 或 -1）；2/3s 档曾被误开放（把参考素材
        # 2~30s 限制误读为输出放开 2~4s），实测被 API 拒绝，已收回；4s=ceil(412.776)=413
        default_computing_power={4: 413, 5: 454, 6: 495, 7: 536, 8: 577, 9: 617, 10: 658, 11: 699, 12: 740, 13: 781, 14: 822, 15: 862, 16: 903, 17: 944, 18: 985, 19: 1026, 20: 1066, 21: 1107, 22: 1148, 23: 1189, 24: 1230, 25: 1271, 26: 1311, 27: 1352, 28: 1393, 29: 1434, 30: 1475},
        enabled=True,
        description='火山引擎 Seedance 2.5 图生视频接口',
        sort_order=10800.0,
        required_config_keys=['volcengine.api_key'],
        supported_video_resolutions=SEEDANCE_2_5_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='seedance_2_5_flash_volcengine_v1',
        display_name='火山引擎',
        driver_class='Seedance25FlashVolcengineV1Driver',
        # 算力口径沿用任务级 computing_power：720P 基价 0.99 元/秒 ÷ 0.04 = 24.75 算力/秒（ceil），
        # 480P 由任务级 SEEDANCE_480P_PRICE_MULTIPLIER 倍率折算
        default_computing_power={4: 99, 5: 124, 6: 149, 7: 174, 8: 198, 9: 223, 10: 248, 11: 273, 12: 297, 13: 322, 14: 347, 15: 372, 16: 396, 17: 421, 18: 446, 19: 471, 20: 495, 21: 520, 22: 545, 23: 570, 24: 594, 25: 619, 26: 644, 27: 669, 28: 693, 29: 718, 30: 743},
        enabled=True,
        description='火山引擎 Seedance 2.5 Flash 图生视频接口（仅 480P/720P）',
        sort_order=10810.0,
        required_config_keys=['volcengine.api_key'],
        supported_video_resolutions=SEEDANCE_FAST_MINI_VIDEO_RESOLUTIONS,  # Flash 不支持 1080P
        default_video_resolution=VideoResolution.P720
    ),

    ImplementationConfig(
        name='seedance_2_6_volcengine_v1',
        display_name='火山引擎',
        driver_class='Seedance26VolcengineV1Driver',
        # 720P 基价含视频输入最大上限口径（输入 30s）：算力 = ceil((30+N) × 22.68)，
        # 1080P / 4K 由任务级 SEEDANCE_2_6_1080P_PRICE_MULTIPLIER / SEEDANCE_2_6_4K_PRICE_MULTIPLIER 折算
        default_computing_power=SEEDANCE_2_6_720P_COMPUTING_POWER,
        enabled=True,
        description='火山引擎 Seedance 2.6 图生视频接口（720P/1080P/4K）',
        sort_order=10830.0,
        required_config_keys=['volcengine.api_key'],
        supported_video_resolutions=SEEDANCE_2_6_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='seedance_2_6_flash_volcengine_v1',
        display_name='火山引擎',
        driver_class='Seedance26FlashVolcengineV1Driver',
        # 720P 基价含视频输入最大上限口径（输入 30s）：算力 = ceil((30+N) × 9.18)，
        # 480P / 1080P 由任务级 SEEDANCE_2_6_FLASH_480P_PRICE_MULTIPLIER / SEEDANCE_2_6_FLASH_1080P_PRICE_MULTIPLIER 折算
        default_computing_power=SEEDANCE_2_6_FLASH_720P_COMPUTING_POWER,
        enabled=True,
        description='火山引擎 Seedance 2.6 Flash 图生视频接口（480P/720P/1080P）',
        sort_order=10840.0,
        required_config_keys=['volcengine.api_key'],
        supported_video_resolutions=SEEDANCE_2_6_FLASH_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),

    # ==================== 火山引擎海外版供应商 ====================
    ImplementationConfig(
        name='seedream5_volcengine_oversea_v1',
        display_name='火山引擎海外版',
        driver_class='Seedream5VolcengineOverseaV1Driver',
        default_computing_power=6,
        enabled=True,
        description='火山引擎海外版 Seedream 5.0/4.5 文生图接口',
        sort_order=10100.0,
        sync_mode=True,  # 同步模式
        required_config_keys=['volcengine_oversea.api_key']
    ),
    ImplementationConfig(
        name='seedance_2_0_fast_volcengine_oversea_v1',
        display_name='火山引擎海外版',
        driver_class='Seedance20FastVolcengineOverseaV1Driver',
        default_computing_power={5: 238, 6: 250, 7: 262, 8: 274, 9: 285, 10: 297, 11: 309, 12: 321, 13: 333, 14: 345, 15: 357},
        enabled=True,
        description='火山引擎海外版 Seedance 2.0 Fast 图生视频接口',
        sort_order=10650.0,
        required_config_keys=['volcengine_oversea.api_key'],
        supported_video_resolutions=SEEDANCE_FAST_MINI_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='seedance_2_0_volcengine_oversea_v1',
        display_name='火山引擎海外版',
        driver_class='Seedance20VolcengineOverseaV1Driver',
        default_computing_power={5: 303, 6: 318, 7: 333, 8: 348, 9: 363, 10: 378, 11: 393, 12: 409, 13: 424, 14: 439, 15: 454},
        enabled=True,
        description='火山引擎海外版 Seedance 2.0 图生视频接口',
        sort_order=10750.0,
        required_config_keys=['volcengine_oversea.api_key'],
        supported_video_resolutions=SEEDANCE_2_0_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='seedance_2_0_mini_volcengine_oversea_v1',
        display_name='火山引擎海外版',
        driver_class='Seedance20MiniVolcengineOverseaV1Driver',
        default_computing_power={5: 152, 6: 159, 7: 167, 8: 174, 9: 182, 10: 189, 11: 197, 12: 204, 13: 212, 14: 220, 15: 227},
        enabled=True,
        description='火山引擎海外版 Seedance 2.0 Mini 图生视频接口',
        sort_order=10680.0,
        required_config_keys=['volcengine_oversea.api_key'],
        supported_video_resolutions=SEEDANCE_FAST_MINI_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),

    # ==================== kkidc 网关供应商（Seedance 二次封装） ====================
    ImplementationConfig(
        name='seedance_2_0_fast_kkidc_v1',
        display_name='kkidc',
        driver_class='Seedance20FastKkidcV1Driver',
        default_computing_power={5: 238, 6: 250, 7: 262, 8: 274, 9: 285, 10: 297, 11: 309, 12: 321, 13: 333, 14: 345, 15: 357},
        enabled=True,
        description='kkidc 网关 Seedance 2.0 Fast 图生视频接口',
        sort_order=10910.0,
        required_config_keys=['kkidc.api_key'],
        supported_video_resolutions=SEEDANCE_FAST_MINI_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='seedance_2_0_kkidc_v1',
        display_name='kkidc',
        driver_class='Seedance20KkidcV1Driver',
        default_computing_power={5: 303, 6: 318, 7: 333, 8: 348, 9: 363, 10: 378, 11: 393, 12: 409, 13: 424, 14: 439, 15: 454},
        enabled=True,
        description='kkidc 网关 Seedance 2.0 图生视频接口',
        sort_order=10920.0,
        required_config_keys=['kkidc.api_key'],
        supported_video_resolutions=SEEDANCE_2_0_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='seedance_2_0_mini_kkidc_v1',
        display_name='kkidc',
        driver_class='Seedance20MiniKkidcV1Driver',
        default_computing_power={5: 152, 6: 159, 7: 167, 8: 174, 9: 182, 10: 189, 11: 197, 12: 204, 13: 212, 14: 220, 15: 227},
        enabled=True,
        description='kkidc 网关 Seedance 2.0 Mini 图生视频接口',
        sort_order=10930.0,
        required_config_keys=['kkidc.api_key'],
        supported_video_resolutions=SEEDANCE_FAST_MINI_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),

    # ==================== huimengi 网关供应商（慧梦，Seedance 2.0 系列二次封装） ====================
    # 真人素材模式挂 huimengi 组（默认 param_pass：网关内置 human_review 真人审核，
    # 用户勾选"处理人脸"时由网关处理并跳过本地遮盖；见 seedance_human_asset_mixin）
    ImplementationConfig(
        name='seedance_2_0_fast_huimengi_v1',
        display_name='huimengi',
        driver_class='Seedance20FastHuimengiV1Driver',
        default_computing_power={5: 238, 6: 250, 7: 262, 8: 274, 9: 285, 10: 297, 11: 309, 12: 321, 13: 333, 14: 345, 15: 357},
        enabled=True,
        description='huimengi 网关 Seedance 2.0 Fast 图生视频接口',
        sort_order=11010.0,
        required_config_keys=['huimengi.api_key'],
        supported_video_resolutions=SEEDANCE_FAST_MINI_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='seedance_2_0_huimengi_v1',
        display_name='huimengi',
        driver_class='Seedance20HuimengiV1Driver',
        default_computing_power={5: 303, 6: 318, 7: 333, 8: 348, 9: 363, 10: 378, 11: 393, 12: 409, 13: 424, 14: 439, 15: 454},
        enabled=True,
        description='huimengi 网关 Seedance 2.0 图生视频接口',
        sort_order=11020.0,
        required_config_keys=['huimengi.api_key'],
        supported_video_resolutions=SEEDANCE_2_0_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='seedance_2_0_mini_huimengi_v1',
        display_name='huimengi',
        driver_class='Seedance20MiniHuimengiV1Driver',
        default_computing_power={5: 152, 6: 159, 7: 167, 8: 174, 9: 182, 10: 189, 11: 197, 12: 204, 13: 212, 14: 220, 15: 227},
        enabled=True,
        description='huimengi 网关 Seedance 2.0 Mini 图生视频接口',
        sort_order=11030.0,
        required_config_keys=['huimengi.api_key'],
        supported_video_resolutions=SEEDANCE_FAST_MINI_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='seedance_2_5_huimengi_v1',
        display_name='huimengi',
        driver_class='Seedance25HuimengiV1Driver',
        # 输出时长官方下限为 4s（[4,30]s 或 -1，与 volcengine 实现方一致）；
        # 2/3s 档系误读官方文档开放、实测被 API 拒绝，已收回；4s=413
        default_computing_power={4: 413, 5: 454, 6: 495, 7: 536, 8: 577, 9: 617, 10: 658, 11: 699, 12: 740, 13: 781, 14: 822, 15: 862, 16: 903, 17: 944, 18: 985, 19: 1026, 20: 1066, 21: 1107, 22: 1148, 23: 1189, 24: 1230, 25: 1271, 26: 1311, 27: 1352, 28: 1393, 29: 1434, 30: 1475},
        enabled=True,
        description='huimengi 网关 Seedance 2.5 图生视频接口',
        sort_order=11040.0,
        required_config_keys=['huimengi.api_key'],
        supported_video_resolutions=SEEDANCE_2_5_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),

    # ==================== TopenRouter 供应商（火山方舟同构协议网关） ====================
    # 真人素材模式挂 topenrouter 组（默认 asset_library：勾选"处理人脸"时素材上传
    # 真人库加白并以 asset:// 引用，跳过本地遮盖；见 seedance_human_asset_mixin）
    ImplementationConfig(
        name='seedance_2_0_fast_topenrouter_v1',
        display_name='TopenRouter',
        driver_class='Seedance20FastTopenrouterV1Driver',
        default_computing_power={5: 238, 6: 250, 7: 262, 8: 274, 9: 285, 10: 297, 11: 309, 12: 321, 13: 333, 14: 345, 15: 357},
        enabled=True,
        description='TopenRouter Seedance 2.0 Fast 图生视频接口（火山方舟同构协议）',
        sort_order=11050.0,
        required_config_keys=['topenrouter.api_key'],
        supported_video_resolutions=SEEDANCE_FAST_MINI_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='seedance_2_0_topenrouter_v1',
        display_name='TopenRouter',
        driver_class='Seedance20TopenrouterV1Driver',
        default_computing_power={5: 303, 6: 318, 7: 333, 8: 348, 9: 363, 10: 378, 11: 393, 12: 409, 13: 424, 14: 439, 15: 454},
        enabled=True,
        description='TopenRouter Seedance 2.0 图生视频接口（火山方舟同构协议）',
        sort_order=11060.0,
        required_config_keys=['topenrouter.api_key'],
        supported_video_resolutions=SEEDANCE_2_0_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='seedance_2_0_mini_topenrouter_v1',
        display_name='TopenRouter',
        driver_class='Seedance20MiniTopenrouterV1Driver',
        default_computing_power={5: 152, 6: 159, 7: 167, 8: 174, 9: 182, 10: 189, 11: 197, 12: 204, 13: 212, 14: 220, 15: 227},
        enabled=True,
        description='TopenRouter Seedance 2.0 Mini 图生视频接口（火山方舟同构协议）',
        sort_order=11070.0,
        required_config_keys=['topenrouter.api_key'],
        supported_video_resolutions=SEEDANCE_FAST_MINI_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='seedance_2_5_topenrouter_v1',
        display_name='TopenRouter',
        driver_class='Seedance25TopenrouterV1Driver',
        # 输出时长官方下限为 4s（[4,30]s 或 -1，与 volcengine 实现方一致）；
        # 2/3s 档系误读官方文档开放、实测被 API 拒绝，已收回；4s=413
        default_computing_power={4: 413, 5: 454, 6: 495, 7: 536, 8: 577, 9: 617, 10: 658, 11: 699, 12: 740, 13: 781, 14: 822, 15: 862, 16: 903, 17: 944, 18: 985, 19: 1026, 20: 1066, 21: 1107, 22: 1148, 23: 1189, 24: 1230, 25: 1271, 26: 1311, 27: 1352, 28: 1393, 29: 1434, 30: 1475},
        enabled=True,
        description='TopenRouter Seedance 2.5 图生视频接口（火山方舟同构协议）',
        sort_order=11080.0,
        required_config_keys=['topenrouter.api_key'],
        supported_video_resolutions=SEEDANCE_2_5_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='seedance_2_5_flash_topenrouter_v1',
        display_name='TopenRouter',
        driver_class='Seedance25FlashTopenrouterV1Driver',
        # 算力口径与任务级 computing_power / 火山国内版实现方一致：
        # 720P 基价 0.99 元/秒 ÷ 0.04 = 24.75 算力/秒（ceil），480P 由任务级
        # SEEDANCE_480P_PRICE_MULTIPLIER 倍率折算；仅 480P/720P（不支持 1080P）
        default_computing_power={4: 99, 5: 124, 6: 149, 7: 174, 8: 198, 9: 223, 10: 248, 11: 273, 12: 297, 13: 322, 14: 347, 15: 372, 16: 396, 17: 421, 18: 446, 19: 471, 20: 495, 21: 520, 22: 545, 23: 570, 24: 594, 25: 619, 26: 644, 27: 669, 28: 693, 29: 718, 30: 743},
        enabled=True,
        description='TopenRouter Seedance 2.5 Flash 图生视频接口（火山方舟同构协议，仅 480P/720P）',
        sort_order=11090.0,
        required_config_keys=['topenrouter.api_key'],
        supported_video_resolutions=SEEDANCE_FAST_MINI_VIDEO_RESOLUTIONS,  # Flash 不支持 1080P
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='seedance_2_6_topenrouter_v1',
        display_name='TopenRouter',
        driver_class='Seedance26TopenrouterV1Driver',
        # 算力口径与火山国内版一致（网关加价可在后台按实现方热调：任务级未写 computing_power）
        default_computing_power=SEEDANCE_2_6_720P_COMPUTING_POWER,
        enabled=True,
        description='TopenRouter Seedance 2.6 图生视频接口（火山方舟同构协议，v3 任务路径）',
        sort_order=11100.0,
        required_config_keys=['topenrouter.api_key'],
        supported_video_resolutions=SEEDANCE_2_6_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='seedance_2_6_flash_topenrouter_v1',
        display_name='TopenRouter',
        driver_class='Seedance26FlashTopenrouterV1Driver',
        # 算力口径与火山国内版一致；数据宝接口文档仅列 720p / 1080p，按文档收窄档位
        default_computing_power=SEEDANCE_2_6_FLASH_720P_COMPUTING_POWER,
        enabled=True,
        description='TopenRouter Seedance 2.6 Flash 图生视频接口（火山方舟同构协议，v3 任务路径，仅 720P/1080P）',
        sort_order=11110.0,
        required_config_keys=['topenrouter.api_key'],
        supported_video_resolutions=SEEDANCE_2_6_FLASH_TOPENROUTER_VIDEO_RESOLUTIONS,
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='happy_horse_dashscope_v1',
        display_name='阿里云百炼',
        driver_class='HappyHorseDashscopeV1Driver',
        default_computing_power={3: 69, 5: 115, 8: 184, 10: 230, 15: 345},
        enabled=True,
        description='阿里云百炼 Happy Horse 图生视频接口',
        sort_order=10800.0,
        required_config_keys=['llm.qwen.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='happy_horse_dashscope_r2v_v1',
        display_name='阿里云百炼',
        driver_class='HappyHorseDashscopeR2VV1Driver',
        default_computing_power={3: 69, 5: 115, 8: 184, 10: 230, 15: 345},
        enabled=True,
        description='阿里云百炼 Happy Horse 参考生视频接口',
        sort_order=10810.0,
        required_config_keys=['llm.qwen.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='happy_horse_dashscope_t2v_v1',
        display_name='阿里云百炼',
        driver_class='HappyHorseDashscopeT2VV1Driver',
        default_computing_power={3: 69, 5: 115, 8: 184, 10: 230, 15: 345},
        enabled=True,
        description='阿里云百炼 Happy Horse 文生视频接口',
        sort_order=10820.0,
        required_config_keys=['llm.qwen.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='wan3_video_dashscope_v1',
        display_name='阿里云百炼',
        driver_class='Wan3DashscopeV1Driver',
        default_computing_power={2: 34, 3: 51, 5: 85, 8: 136, 10: 170, 15: 255, 20: 340, 25: 425, 30: 510},
        enabled=True,
        description='阿里云百炼 万相3.0 图生视频接口（标准版）',
        sort_order=1.0,
        required_config_keys=['llm.qwen.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),
    ImplementationConfig(
        name='wan3_video_prime_dashscope_v1',
        display_name='阿里云百炼',
        driver_class='Wan3VideoPrimeDashscopeV1Driver',
        default_computing_power={2: 50, 3: 75, 5: 125, 8: 200, 10: 250, 15: 375, 20: 500, 25: 625, 30: 750},
        enabled=True,
        description='阿里云百炼 万相3.0 图生视频接口（高速版）',
        sort_order=2.0,
        required_config_keys=['llm.qwen.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),
    ImplementationConfig(
        name='wan3_video_dashscope_r2v_v1',
        display_name='阿里云百炼',
        driver_class='Wan3DashscopeR2VV1Driver',
        default_computing_power={2: 34, 3: 51, 5: 85, 8: 136, 10: 170, 15: 255, 20: 340, 25: 425, 30: 510},
        enabled=True,
        description='阿里云百炼 万相3.0 参考生视频接口（标准版）',
        sort_order=1.0,
        required_config_keys=['llm.qwen.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),
    ImplementationConfig(
        name='wan3_video_prime_dashscope_r2v_v1',
        display_name='阿里云百炼',
        driver_class='Wan3VideoPrimeDashscopeR2VV1Driver',
        default_computing_power={2: 50, 3: 75, 5: 125, 8: 200, 10: 250, 15: 375, 20: 500, 25: 625, 30: 750},
        enabled=True,
        description='阿里云百炼 万相3.0 参考生视频接口（高速版）',
        sort_order=2.0,
        required_config_keys=['llm.qwen.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),
    ImplementationConfig(
        name='wan3_video_dashscope_t2v_v1',
        display_name='阿里云百炼',
        driver_class='Wan3DashscopeT2VV1Driver',
        default_computing_power={2: 34, 3: 51, 5: 85, 8: 136, 10: 170, 15: 255, 20: 340, 25: 425, 30: 510},
        enabled=True,
        description='阿里云百炼 万相3.0 文生视频接口（标准版）',
        sort_order=1.0,
        required_config_keys=['llm.qwen.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),
    ImplementationConfig(
        name='wan3_video_prime_dashscope_t2v_v1',
        display_name='阿里云百炼',
        driver_class='Wan3VideoPrimeDashscopeT2VV1Driver',
        default_computing_power={2: 50, 3: 75, 5: 125, 8: 200, 10: 250, 15: 375, 20: 500, 25: 625, 30: 750},
        enabled=True,
        description='阿里云百炼 万相3.0 文生视频接口（高速版）',
        sort_order=2.0,
        required_config_keys=['llm.qwen.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),

    # ==================== Wan3.0 AutoDL.Art 转发（Autodl特惠广场） ====================
    # AutoDL 将百炼万相3.0 API 透明转发到固定端点，协议与 DashScope 版一致。
    # 使用特惠广场通用密钥 autodl_cheap.api_key（非 AutoDL Pro），与 ComfyUI 密钥完全独立；
    # required_config_keys 仅声明该键，不允许回落到 autodl.api_key。
    # 算力暂按百炼标准版配置，若 AutoDL 对万相转发有加价需另行调整（官网未公开加价比例）。
    ImplementationConfig(
        name='wan3_video_autodl_v1',
        display_name='Autodl特惠广场',
        driver_class='Wan3AutodlV1Driver',
        default_computing_power={2: 34, 3: 51, 5: 85, 8: 136, 10: 170, 15: 255, 20: 340, 25: 425, 30: 510},
        enabled=True,
        description='AutoDL.Art 转发 万相3.0 图生视频接口（标准版）',
        sort_order=3.0,
        provider=TaskProvider.AUTODL,
        required_config_keys=['autodl_cheap.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),
    ImplementationConfig(
        name='wan3_video_autodl_r2v_v1',
        display_name='Autodl特惠广场',
        driver_class='Wan3AutodlR2VV1Driver',
        default_computing_power={2: 34, 3: 51, 5: 85, 8: 136, 10: 170, 15: 255, 20: 340, 25: 425, 30: 510},
        enabled=True,
        description='AutoDL.Art 转发 万相3.0 参考生视频接口（标准版）',
        sort_order=3.0,
        provider=TaskProvider.AUTODL,
        required_config_keys=['autodl_cheap.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),
    ImplementationConfig(
        name='wan3_video_autodl_t2v_v1',
        display_name='Autodl特惠广场',
        driver_class='Wan3AutodlT2VV1Driver',
        default_computing_power={2: 34, 3: 51, 5: 85, 8: 136, 10: 170, 15: 255, 20: 340, 25: 425, 30: 510},
        enabled=True,
        description='AutoDL.Art 转发 万相3.0 文生视频接口（标准版）',
        sort_order=3.0,
        provider=TaskProvider.AUTODL,
        required_config_keys=['autodl_cheap.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),

    # Wan3.0 AutoDL.Art 转发 高速版（wan3.0-video-prime）
    # 与标准版共用 autodl_cheap.api_key 与固定转发端点，仅模型名不同；
    # 算力对齐百炼 prime 档，若 AutoDL 对 prime 转发加价需另行调整。
    ImplementationConfig(
        name='wan3_video_prime_autodl_v1',
        display_name='Autodl特惠广场',
        driver_class='Wan3VideoPrimeAutodlV1Driver',
        default_computing_power={2: 50, 3: 75, 5: 125, 8: 200, 10: 250, 15: 375, 20: 500, 25: 625, 30: 750},
        enabled=True,
        description='AutoDL.Art 转发 万相3.0 图生视频接口（高速版）',
        sort_order=4.0,
        provider=TaskProvider.AUTODL,
        required_config_keys=['autodl_cheap.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),
    ImplementationConfig(
        name='wan3_video_prime_autodl_r2v_v1',
        display_name='Autodl特惠广场',
        driver_class='Wan3VideoPrimeAutodlR2VV1Driver',
        default_computing_power={2: 50, 3: 75, 5: 125, 8: 200, 10: 250, 15: 375, 20: 500, 25: 625, 30: 750},
        enabled=True,
        description='AutoDL.Art 转发 万相3.0 参考生视频接口（高速版）',
        sort_order=4.0,
        provider=TaskProvider.AUTODL,
        required_config_keys=['autodl_cheap.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),
    ImplementationConfig(
        name='wan3_video_prime_autodl_t2v_v1',
        display_name='Autodl特惠广场',
        driver_class='Wan3VideoPrimeAutodlT2VV1Driver',
        default_computing_power={2: 50, 3: 75, 5: 125, 8: 200, 10: 250, 15: 375, 20: 500, 25: 625, 30: 750},
        enabled=True,
        description='AutoDL.Art 转发 万相3.0 文生视频接口（高速版）',
        sort_order=4.0,
        provider=TaskProvider.AUTODL,
        required_config_keys=['autodl_cheap.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),

    # ==================== HappyWan 阿里云百炼 ====================
    ImplementationConfig(
        name='happywan_dashscope_v1',
        display_name='阿里云百炼',
        driver_class='HappyWanDashscopeV1Driver',
        default_computing_power=HAPPYWAN_STANDARD_COMPUTING_POWER,
        enabled=True,
        description='阿里云百炼 HappyWan 图生视频接口（标准版）',
        sort_order=1.0,
        required_config_keys=['llm.qwen.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),
    ImplementationConfig(
        name='happywan_prime_dashscope_v1',
        display_name='阿里云百炼',
        driver_class='HappyWanPrimeDashscopeV1Driver',
        default_computing_power=HAPPYWAN_PRIME_COMPUTING_POWER,
        enabled=True,
        description='阿里云百炼 HappyWan 图生视频接口（Prime 优速版）',
        sort_order=2.0,
        required_config_keys=['llm.qwen.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),
    ImplementationConfig(
        name='happywan_dashscope_r2v_v1',
        display_name='阿里云百炼',
        driver_class='HappyWanDashscopeR2VV1Driver',
        default_computing_power=HAPPYWAN_STANDARD_COMPUTING_POWER,
        enabled=True,
        description='阿里云百炼 HappyWan 参考生视频接口（标准版）',
        sort_order=1.0,
        required_config_keys=['llm.qwen.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),
    ImplementationConfig(
        name='happywan_prime_dashscope_r2v_v1',
        display_name='阿里云百炼',
        driver_class='HappyWanPrimeDashscopeR2VV1Driver',
        default_computing_power=HAPPYWAN_PRIME_COMPUTING_POWER,
        enabled=True,
        description='阿里云百炼 HappyWan 参考生视频接口（Prime 优速版）',
        sort_order=2.0,
        required_config_keys=['llm.qwen.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),
    ImplementationConfig(
        name='happywan_dashscope_t2v_v1',
        display_name='阿里云百炼',
        driver_class='HappyWanDashscopeT2VV1Driver',
        default_computing_power=HAPPYWAN_STANDARD_COMPUTING_POWER,
        enabled=True,
        description='阿里云百炼 HappyWan 文生视频接口（标准版）',
        sort_order=1.0,
        required_config_keys=['llm.qwen.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),
    ImplementationConfig(
        name='happywan_prime_dashscope_t2v_v1',
        display_name='阿里云百炼',
        driver_class='HappyWanPrimeDashscopeT2VV1Driver',
        default_computing_power=HAPPYWAN_PRIME_COMPUTING_POWER,
        enabled=True,
        description='阿里云百炼 HappyWan 文生视频接口（Prime 优速版）',
        sort_order=2.0,
        required_config_keys=['llm.qwen.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),

    # ==================== 可灵官方 4.5 Preview ====================
    ImplementationConfig(
        name=DriverImplementation.KLING_4_5_PREVIEW_OFFICIAL_V1,
        display_name='可灵官方',
        driver_class='Kling45PreviewOfficialV1Driver',
        default_computing_power=KLING_4_5_PREVIEW_1080P_COMPUTING_POWER,
        enabled=True,
        description='可灵官方 4.5 Preview 文生/首尾帧/多参考图视频接口（480P/1080P，默认 480P，不含 draft-to-video）',
        sort_order=1.0,
        provider=TaskProvider.KLING_OFFICIAL,
        required_config_keys=['kling_official.api_key'],
        supported_durations=KLING_4_5_PREVIEW_SUPPORTED_DURATIONS,
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P480,
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={
                    VideoResolution.P480: KLING_4_5_PREVIEW_480P_PRICE_MULTIPLIER,
                    VideoResolution.P1080: 1.0,
                },
                default=1.0,
            ),
        ],
    ),
    # ==================== HappyWan 贵州数据宝（TopenRouter） ====================
    ImplementationConfig(
        name='happywan_topenrouter_v1',
        display_name='TopenRouter',
        driver_class='HappyWanTopenrouterV1Driver',
        default_computing_power=HAPPYWAN_STANDARD_COMPUTING_POWER,
        enabled=True,
        description='贵州数据宝 HappyWan 首尾帧图生视频接口（标准版）',
        sort_order=2.0,
        required_config_keys=['topenrouter.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),
    ImplementationConfig(
        name='happywan_topenrouter_r2v_v1',
        display_name='TopenRouter',
        driver_class='HappyWanTopenrouterR2VV1Driver',
        default_computing_power=HAPPYWAN_STANDARD_COMPUTING_POWER,
        enabled=True,
        description='贵州数据宝 HappyWan 参考生视频接口（标准版）',
        sort_order=2.0,
        required_config_keys=['topenrouter.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),
    ImplementationConfig(
        name='happywan_topenrouter_t2v_v1',
        display_name='TopenRouter',
        driver_class='HappyWanTopenrouterT2VV1Driver',
        default_computing_power=HAPPYWAN_STANDARD_COMPUTING_POWER,
        enabled=True,
        description='贵州数据宝 HappyWan 文生视频接口（标准版）',
        sort_order=2.0,
        required_config_keys=['topenrouter.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),
    ImplementationConfig(
        name='happywan_prime_topenrouter_v1',
        display_name='TopenRouter',
        driver_class='HappyWanPrimeTopenrouterV1Driver',
        default_computing_power=HAPPYWAN_PRIME_COMPUTING_POWER,
        enabled=True,
        description='贵州数据宝 HappyWan 首尾帧图生视频接口（Prime 优速版）',
        sort_order=2.0,
        required_config_keys=['topenrouter.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),
    ImplementationConfig(
        name='happywan_prime_topenrouter_r2v_v1',
        display_name='TopenRouter',
        driver_class='HappyWanPrimeTopenrouterR2VV1Driver',
        default_computing_power=HAPPYWAN_PRIME_COMPUTING_POWER,
        enabled=True,
        description='贵州数据宝 HappyWan 参考生视频接口（Prime 优速版）',
        sort_order=2.0,
        required_config_keys=['topenrouter.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080
    ),
    ImplementationConfig(
        name='happywan_prime_topenrouter_t2v_v1',
        display_name='TopenRouter',
        driver_class='HappyWanPrimeTopenrouterT2VV1Driver',
        default_computing_power=HAPPYWAN_PRIME_COMPUTING_POWER,
        enabled=True,
        description='贵州数据宝 HappyWan 文生视频接口（Prime 优速版）',
        sort_order=2.0,
        required_config_keys=['topenrouter.api_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P1080    ),

    # ==================== Vidu Q3 官方供应商 ====================
    # 算力按高峰定价换算：500元/16000积分=0.03125元/积分，ceil(积分/秒×0.03125÷0.04×1.1)，720P 基准
    ImplementationConfig(
        name='vidu_q3_i2v_turbo_v1',
        display_name='Vidu Q3',
        driver_class='ViduQ3TurboV1Driver',
        default_computing_power={3: 33, 5: 55, 8: 88, 10: 110, 16: 176},
        enabled=True,
        description='Vidu Q3 图生视频接口（turbo，720P 12积分/秒）',
        sort_order=1.0,
        required_config_keys=['vidu.token'],
        supported_video_resolutions=[
            {'value': VideoResolution.P540, 'label': VideoResolution.P540},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='vidu_q3_i2v_pro_v1',
        display_name='Vidu Q3',
        driver_class='ViduQ3ProV1Driver',
        default_computing_power={3: 54, 5: 90, 8: 144, 10: 180, 16: 288},
        enabled=True,
        description='Vidu Q3 图生视频接口（pro，720P 20积分/秒）',
        sort_order=2.0,
        required_config_keys=['vidu.token'],
        supported_video_resolutions=[
            {'value': VideoResolution.P540, 'label': VideoResolution.P540},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='vidu_q3_r2v_turbo_v1',
        display_name='Vidu Q3',
        driver_class='ViduQ3TurboR2VV1Driver',
        default_computing_power={3: 27, 5: 45, 8: 72, 10: 90, 16: 144},
        enabled=True,
        description='Vidu Q3 参考生视频接口（turbo，720P 10积分/秒）',
        sort_order=1.0,
        required_config_keys=['vidu.token'],
        supported_video_resolutions=[
            {'value': VideoResolution.P540, 'label': VideoResolution.P540},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='vidu_q3_r2v_pro_v1',
        display_name='Vidu Q3',
        driver_class='ViduQ3ProR2VV1Driver',
        default_computing_power={3: 33, 5: 55, 8: 88, 10: 110, 16: 176},
        enabled=True,
        description='Vidu Q3 参考生视频接口（pro，720P 12积分/秒）',
        sort_order=2.0,
        required_config_keys=['vidu.token'],
        supported_video_resolutions=[
            {'value': VideoResolution.P540, 'label': VideoResolution.P540},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='vidu_q3_t2v_turbo_v1',
        display_name='Vidu Q3',
        driver_class='ViduQ3TurboT2VV1Driver',
        default_computing_power={3: 33, 5: 55, 8: 88, 10: 110, 16: 176},
        enabled=True,
        description='Vidu Q3 文生视频接口（turbo，720P 12积分/秒）',
        sort_order=1.0,
        required_config_keys=['vidu.token'],
        supported_video_resolutions=[
            {'value': VideoResolution.P540, 'label': VideoResolution.P540},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P720
    ),
    ImplementationConfig(
        name='vidu_q3_t2v_pro_v1',
        display_name='Vidu Q3',
        driver_class='ViduQ3ProT2VV1Driver',
        default_computing_power={3: 54, 5: 90, 8: 144, 10: 180, 16: 288},
        enabled=True,
        description='Vidu Q3 文生视频接口（pro，720P 20积分/秒）',
        sort_order=2.0,
        required_config_keys=['vidu.token'],
        supported_video_resolutions=[
            {'value': VideoResolution.P540, 'label': VideoResolution.P540},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
            {'value': VideoResolution.P1080, 'label': VideoResolution.P1080},
        ],
        default_video_resolution=VideoResolution.P720
    ),

    # ==================== 本地处理 ====================
    ImplementationConfig(
        name='local_enhance',
        display_name='本地处理',
        driver_class='LocalEnhanceDriver',
        default_computing_power=1,
        enabled=True,
        description='本地图片增强'
    ),
    ImplementationConfig(
        name='local_video_enhance',
        display_name='本地处理',
        driver_class='LocalVideoEnhanceDriver',
        default_computing_power=10,
        enabled=True,
        description='本地视频增强'
    ),
    ImplementationConfig(
        name='audio_generate',
        display_name='本地处理',
        driver_class='AudioGenerateDriver',
        default_computing_power=5,
        enabled=True,
        description='AI音频生成'
    ),
]


def init_unified_config():
    """
    初始化统一配置系统
    在应用启动时调用
    """
    if not UnifiedConfigRegistry._configs:
        UnifiedConfigRegistry.register_all(ALL_TASK_CONFIGS)
        UnifiedConfigRegistry.register_all_implementations(ALL_IMPLEMENTATIONS)


def validate_configs() -> List[str]:
    """
    验证所有配置的完整性
    
    Returns:
        错误信息列表，空列表表示验证通过
    """
    errors = []

    # 检查 short_key 唯一性
    short_keys = {}
    for config in ALL_TASK_CONFIGS:
        sk = config.short_key
        if not sk:
            errors.append(f"{config.key}: 缺少 short_key 配置")
            continue
        if sk in short_keys:
            errors.append(f"{config.key}: short_key '{sk}' 与 {short_keys[sk]} 重复")
        else:
            short_keys[sk] = config.key

    for config in ALL_TASK_CONFIGS:
        # 视频类任务必须有时长配置
        if config.category in [TaskCategory.IMAGE_TO_VIDEO, TaskCategory.TEXT_TO_VIDEO]:
            if not config.supported_durations:
                errors.append(f"{config.key}: 视频任务必须配置 supported_durations")
        
        # 有驱动的任务必须有实现
        if config.driver_name and not config.implementation:
            errors.append(f"{config.key}: 配置了 driver_name 但缺少 implementation")
        
        # 默认值必须在支持列表中；空列表表示该模型不提供该参数
        if config.supported_ratios and config.default_ratio not in config.supported_ratios:
            errors.append(f"{config.key}: default_ratio '{config.default_ratio}' 不在 supported_ratios 中")
        
        if config.supported_sizes and config.default_size not in config.supported_sizes:
            errors.append(f"{config.key}: default_size '{config.default_size}' 不在 supported_sizes 中")
        
        if config.supported_durations and config.default_duration:
            if config.default_duration not in config.supported_durations:
                errors.append(f"{config.key}: default_duration {config.default_duration} 不在 supported_durations 中")
    
    return errors


# 模块加载时自动初始化（基础配置）
init_unified_config()
# 注意：init_api_aggregator_implementations() 延迟到 register_all_drivers() 中调用
# 以避免循环导入问题（因为 get_dynamic_config_value -> model.system_config -> config.constant -> config.unified_config）


# ==================== 已搁置：优云智算（Compshare）实现方注册（2026-11-27 决定） ====================
# 搁置原因：优云智算镜像不自启 ComfyUI，且平台无命令执行通道（SDK 未实现
# RunCompShareInstanceCommand），只能 SSH 密码拉起；而手工创建的实例 root 密码各不相同，
# 多实例池运维复杂度过高（2026-11-27 任务 568 卡死循环事故复盘结论）。
# 处置：实现方摘除注册——本列表不并入 ALL_IMPLEMENTATIONS，任务类型 implementations 与
# constant.py DRIVER_IMPLEMENTATION_MAPPING 的 compshare 行已注释；管理页不显示、调度不可达。
# 驱动/管理器/池代码保留 dormant；枚举（DriverImplementation*/ID 116-119）与
# COMPSHARE_IMPLEMENTATION_IDS 常量保留以兼容历史任务行（如 568）的 ID 解析。
# 重新启用步骤：① 本列表并入 ALL_IMPLEMENTATIONS；② 恢复两处任务类型挂载与 mapping 行；
# ③ 配置 compshare.public_key/private_key + 池实例 + ssh_password；④ 补 E2E。
COMPSHARE_IMPLEMENTATION_CONFIGS_SUSPENDED = [
    # MiniMax H3 优云智算（Compshare）自托管四实现方：与仙宫云同一批工作流图与
    # 素材逻辑（CompshareComfyBaseDriver 多重继承复用），机制/双查判死全共用，
    # 仅实例池归属不同（compshare 池：公钥/私钥凭据、SSH 拉起 ComfyUI、空闲关机停费）。
    # 算力口径照抄仙宫云同档（同为 4090 24G 自托管，DB implementation_power 可覆盖）。
    ImplementationConfig(
        name='minimax_h3_reference_compshare_v1',
        display_name='优云智算',
        driver_class='MinimaxH3ReferenceCompshareV1Driver',
        default_computing_power=MINIMAX_H3_XIANGONGYUN_720P_COMPUTING_POWER,
        enabled=True,
        description='优云智算 MiniMax H3 参考生视频（自托管 ComfyUI 原生 ref2v 工作流，与仙宫云同图；支持多实例池、按需开关机）',
        sort_order=5209.5,
        # 跨供应商挂载口径同仙宫云；凭据为公钥+私钥对，两把都配齐才算配置完整
        provider=TaskProvider.COMPSHARE,
        required_config_keys=['compshare.public_key', 'compshare.private_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720,
        # 4-10s 与仙宫云同口径（24G 显存约束）
        supported_durations=list(range(4, 11)),
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={VideoResolution.P480: MINIMAX_H3_XIANGONGYUN_480P_PRICE_MULTIPLIER},
                default=1.0
            )
        ]
    ),
    ImplementationConfig(
        name='minimax_h3_i2v_compshare_v1',
        display_name='优云智算',
        driver_class='MinimaxH3I2vCompshareV1Driver',
        default_computing_power=MINIMAX_H3_XIANGONGYUN_720P_COMPUTING_POWER,
        enabled=True,
        description='优云智算 MiniMax H3 标准图生视频（FL2VA 首帧+可选尾帧，模型生成音频；与仙宫云同工作流）',
        sort_order=5211.5,
        provider=TaskProvider.COMPSHARE,
        required_config_keys=['compshare.public_key', 'compshare.private_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720,
        supported_durations=list(range(4, 11)),
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={VideoResolution.P480: MINIMAX_H3_XIANGONGYUN_480P_PRICE_MULTIPLIER},
                default=1.0
            )
        ]
    ),
    ImplementationConfig(
        name='minimax_h3_keyframe_ref_compshare_v1',
        display_name='优云智算（首帧参考）',
        driver_class='MinimaxH3KeyframeRefCompshareV1Driver',
        default_computing_power=MINIMAX_H3_XIANGONGYUN_720P_COMPUTING_POWER,
        enabled=True,
        description='优云智算 MiniMax H3 首帧参考混合生视频（与仙宫云同构：点名首尾帧锁帧/未点名全参考图，6 图槽 + 2 路音频）',
        sort_order=5213.5,
        provider=TaskProvider.COMPSHARE,
        required_config_keys=['compshare.public_key', 'compshare.private_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720,
        supported_durations=list(range(4, 11)),
        power_modifiers=[
            PowerModifier(
                attribute='resolution',
                values={VideoResolution.P480: MINIMAX_H3_XIANGONGYUN_480P_PRICE_MULTIPLIER},
                default=1.0
            )
        ]
    ),
    ImplementationConfig(
        name='digital_human_minimax_h3_compshare_v1',
        display_name='优云智算',
        driver_class='DigitalHumanMinimaxH3CompshareV1Driver',
        default_computing_power=MINIMAX_H3_XIANGONGYUN_DH_COMPUTING_POWER,
        enabled=True,
        description='优云智算 MiniMax H3 数字人固定镜头（人台图+驱动音频+动作提示词；与仙宫云同工作流，成片时长=音频实长）',
        sort_order=7003.5,
        provider=TaskProvider.COMPSHARE,
        required_config_keys=['compshare.public_key', 'compshare.private_key'],
        supported_video_resolutions=[
            {'value': VideoResolution.P480, 'label': VideoResolution.P480},
            {'value': VideoResolution.P720, 'label': VideoResolution.P720},
        ],
        default_video_resolution=VideoResolution.P720,
        supported_durations=list(range(4, 16)),
    ),
]
