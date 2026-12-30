#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
常量配置模块

⚠️ 注意：任务类型相关配置已迁移到 unified_config.py
新增或修改任务类型请编辑 config/unified_config.py 中的 ALL_TASK_CONFIGS

本文件保留向后兼容的常量别名，逐步废弃中。
"""

import random
from datetime import datetime
from typing import Any, Union, Dict, List, Optional

# 从统一配置系统导入（新系统）
from config.unified_config import (
    TaskTypeId,
    TaskCategory,
    TaskProvider,
    DriverKey,
    DriverImplementation,
    DriverImplementationId,
    UnifiedConfigRegistry,
    UnifiedTaskConfig,
    AGENT_POWER_CONFIRM_THRESHOLD,
    AGENT_POWER_CONFIRM_HARD_THRESHOLD,
    AGENT_POWER_BUDGET_DEFAULT,
    USER_MODULE_RUNTIME_CONFIG,
)


# timeout.request_timeout 的配置说明单位是毫秒（默认 10000 = 10 秒）。
# requests / httpx 的 timeout 单位是秒。大于等于该阈值时按毫秒换算，
# 避免把 10000 直接传给 requests 后单次不返回的请求占住调度线程近 3 小时。
# 小于阈值的值视为已经是秒（单测里的 30、同步接口的 300/600）。
HTTP_REQUEST_TIMEOUT_MS_THRESHOLD = 1000
HTTP_REQUEST_TIMEOUT_DEFAULT_SECONDS = 30
# HTTP 非 2xx 响应附加到异常详情时的最大字符数，避免大型 base64/HTML 响应撑爆日志与任务记录。
UPSTREAM_HTTP_ERROR_DETAIL_MAX_CHARS = 2000


def coerce_http_timeout_seconds(value, default=None) -> float:
    """把 timeout.request_timeout 换成 HTTP 客户端需要的秒。

    已入库的 10000（毫秒）会变成 10 秒；显式传入的 10、30、300 保持不变。
    """
    if default is None:
        default = HTTP_REQUEST_TIMEOUT_DEFAULT_SECONDS
    if value is None:
        return float(default)
    try:
        raw = float(value)
    except (TypeError, ValueError):
        return float(default)
    if raw <= 0:
        return float(default)
    if raw >= HTTP_REQUEST_TIMEOUT_MS_THRESHOLD:
        return raw / 1000.0
    return raw


# ===== 用户模块运行时 =====
# 稳定协议与超时值由 unified_config 中的不可变配置统一维护；此处提供便于业务代码引用的别名。
USER_MODULE_MANIFEST_SCHEMA_VERSION = USER_MODULE_RUNTIME_CONFIG.manifest_schema_version
USER_MODULE_RPC_PROTOCOL_VERSION = USER_MODULE_RUNTIME_CONFIG.rpc_protocol_version
USER_MODULE_MEDIA_DRIVER_PROTOCOL = USER_MODULE_RUNTIME_CONFIG.media_driver_protocol
USER_MODULE_SDK_VERSION = USER_MODULE_RUNTIME_CONFIG.sdk_version
USER_MODULE_ABI_FILE_RELATIVE = USER_MODULE_RUNTIME_CONFIG.abi_file_relative
USER_MODULE_DEFAULT_ROOT_RELATIVE = USER_MODULE_RUNTIME_CONFIG.default_root_relative
USER_MODULE_ROOT_ENV_NAME = USER_MODULE_RUNTIME_CONFIG.root_env_name
USER_MODULE_ENABLED_ENV_NAME = USER_MODULE_RUNTIME_CONFIG.enabled_env_name
USER_MODULE_CALLBACK_BASE_URL_ENV_NAME = USER_MODULE_RUNTIME_CONFIG.callback_base_url_env_name
USER_MODULE_SUPERVISOR_HOST = USER_MODULE_RUNTIME_CONFIG.supervisor_host
USER_MODULE_SUPERVISOR_PORT_ENV_NAME = USER_MODULE_RUNTIME_CONFIG.supervisor_port_env_name
USER_MODULE_SUPERVISOR_URL_ENV_NAME = USER_MODULE_RUNTIME_CONFIG.supervisor_url_env_name
USER_MODULE_SUPERVISOR_TOKEN_ENV_NAME = USER_MODULE_RUNTIME_CONFIG.supervisor_token_env_name
USER_MODULE_MAX_MANIFEST_BYTES = USER_MODULE_RUNTIME_CONFIG.max_manifest_bytes
USER_MODULE_MAX_RPC_MESSAGE_BYTES = USER_MODULE_RUNTIME_CONFIG.max_rpc_message_bytes
# Runner 端协议校验失败的固定错误码（消息只含 pydantic 字段路径/类型概要）
MODULE_PROTOCOL_VIOLATION = "MODULE_PROTOCOL_VIOLATION"
# 商业许可证未激活时用户模块（接口模块）的统一拒绝错误码；HTTP 守卫与
# 执行链检查点（路由/驱动/服务/Supervisor RPC）共用，保证各层报错一致
COMMERCIAL_LICENSE_REQUIRED = "COMMERCIAL_LICENSE_REQUIRED"
USER_MODULE_RPC_CONNECT_TIMEOUT_SECONDS = USER_MODULE_RUNTIME_CONFIG.rpc_connect_timeout_seconds
USER_MODULE_RPC_REQUEST_TIMEOUT_SECONDS = USER_MODULE_RUNTIME_CONFIG.rpc_request_timeout_seconds
USER_MODULE_RUNNER_HEALTH_TIMEOUT_SECONDS = USER_MODULE_RUNTIME_CONFIG.runner_health_timeout_seconds
USER_MODULE_SUPERVISOR_STARTUP_TIMEOUT_SECONDS = USER_MODULE_RUNTIME_CONFIG.supervisor_startup_timeout_seconds
USER_MODULE_RUNNER_SHUTDOWN_TIMEOUT_SECONDS = USER_MODULE_RUNTIME_CONFIG.runner_shutdown_timeout_seconds
USER_MODULE_MAX_OPERATION_TIMEOUT_SECONDS = USER_MODULE_RUNTIME_CONFIG.max_operation_timeout_seconds
USER_MODULE_DB_OPERATION_TIMEOUT_SECONDS = USER_MODULE_RUNTIME_CONFIG.db_operation_timeout_seconds
USER_MODULE_IMPORT_TIMEOUT_SECONDS = USER_MODULE_RUNTIME_CONFIG.import_timeout_seconds
USER_MODULE_IMPORT_OUTER_GRACE_SECONDS = USER_MODULE_RUNTIME_CONFIG.import_outer_grace_seconds
USER_MODULE_SCHEDULER_INTERVAL_SECONDS = USER_MODULE_RUNTIME_CONFIG.scheduler_interval_seconds
USER_MODULE_SCHEDULER_BATCH_SIZE = USER_MODULE_RUNTIME_CONFIG.scheduler_batch_size
USER_MODULE_MAX_PREFER_WAIT_SECONDS = USER_MODULE_RUNTIME_CONFIG.max_prefer_wait_seconds
USER_MODULE_GENERATION_IO_TIMEOUT_SECONDS = USER_MODULE_RUNTIME_CONFIG.generation_io_timeout_seconds
USER_MODULE_GENERATION_REVISION_TIMEOUT_SECONDS = USER_MODULE_RUNTIME_CONFIG.generation_revision_timeout_seconds
USER_MODULE_GENERATION_VALIDATION_TIMEOUT_SECONDS = USER_MODULE_RUNTIME_CONFIG.generation_validation_timeout_seconds
USER_MODULE_GENERATION_LOCK_TIMEOUT_SECONDS = USER_MODULE_RUNTIME_CONFIG.generation_lock_timeout_seconds
USER_MODULE_GENERATION_MAX_FILE_BYTES = USER_MODULE_RUNTIME_CONFIG.generation_max_file_bytes
USER_MODULE_GENERATION_MAX_TOTAL_BYTES = USER_MODULE_RUNTIME_CONFIG.generation_max_total_bytes
USER_MODULE_GENERATION_MAX_SEARCH_RESULTS = USER_MODULE_RUNTIME_CONFIG.generation_max_search_results
USER_MODULE_AGENT_TASK_RESULT_MAX_CHARS = USER_MODULE_RUNTIME_CONFIG.agent_task_result_max_chars
USER_MODULE_AGENT_TASK_MAX_CONCURRENCY = USER_MODULE_RUNTIME_CONFIG.agent_task_max_concurrency
USER_MODULE_AGENT_TASK_HEARTBEAT_INTERVAL_SECONDS = USER_MODULE_RUNTIME_CONFIG.agent_task_heartbeat_interval_seconds
USER_MODULE_AGENT_TASK_STALE_TIMEOUT_SECONDS = USER_MODULE_RUNTIME_CONFIG.agent_task_stale_timeout_seconds
USER_MODULE_AGENT_TASK_STATE_LOCK_TIMEOUT_SECONDS = USER_MODULE_RUNTIME_CONFIG.agent_task_state_lock_timeout_seconds
USER_MODULE_AGENT_TASK_WALL_CLOCK_TIMEOUT_SECONDS = USER_MODULE_RUNTIME_CONFIG.agent_task_wall_clock_timeout_seconds
USER_MODULE_AGENT_TASK_QUESTION_TIMEOUT_SECONDS = USER_MODULE_RUNTIME_CONFIG.agent_task_question_timeout_seconds
USER_MODULE_AGENT_TASK_MAX_QUESTIONS = USER_MODULE_RUNTIME_CONFIG.agent_task_max_questions
USER_MODULE_AGENT_TASK_MAX_QUESTIONS_COMFYUI = (
    USER_MODULE_RUNTIME_CONFIG.agent_task_max_questions_comfyui
)
USER_MODULE_COMFYUI_CONNECTOR = "local_comfyui"
USER_MODULE_HTTP_CONNECTOR = "http"
USER_MODULE_REQUIREMENT_MIN_LENGTH = 10
USER_MODULE_REQUIREMENT_MAX_LENGTH = USER_MODULE_RUNTIME_CONFIG.requirement_max_length
USER_MODULE_AGENT_TASK_QUESTION_POLL_INTERVAL_SECONDS = USER_MODULE_RUNTIME_CONFIG.agent_task_question_poll_interval_seconds
USER_MODULE_AGENT_TASK_MAX_PROGRESS_EVENTS = USER_MODULE_RUNTIME_CONFIG.agent_task_max_progress_events
USER_MODULE_AGENT_TASK_PROGRESS_CONTENT_MAX_CHARS = USER_MODULE_RUNTIME_CONFIG.agent_task_progress_content_max_chars
USER_MODULE_SUPERVISOR_RESPAWN_ENABLED = USER_MODULE_RUNTIME_CONFIG.supervisor_respawn_enabled
USER_MODULE_SUPERVISOR_MAX_RESPAWN_ATTEMPTS = USER_MODULE_RUNTIME_CONFIG.supervisor_max_respawn_attempts
USER_MODULE_SUPERVISOR_RESPAWN_BACKOFF_SECONDS = USER_MODULE_RUNTIME_CONFIG.supervisor_respawn_backoff_seconds
USER_MODULE_SUPERVISOR_RESPAWN_MAX_BACKOFF_SECONDS = USER_MODULE_RUNTIME_CONFIG.supervisor_respawn_max_backoff_seconds
USER_MODULE_SUPERVISOR_HEALTHY_UPTIME_RESET_SECONDS = USER_MODULE_RUNTIME_CONFIG.supervisor_healthy_uptime_reset_seconds
USER_MODULE_REVIEW_ENABLED = USER_MODULE_RUNTIME_CONFIG.review_enabled
USER_MODULE_REVIEW_REQUIRED = USER_MODULE_RUNTIME_CONFIG.review_required
USER_MODULE_REVIEW_MODEL = USER_MODULE_RUNTIME_CONFIG.review_model
USER_MODULE_REVIEW_VENDOR_ID = USER_MODULE_RUNTIME_CONFIG.review_vendor_id
USER_MODULE_REVIEW_MODEL_ID = USER_MODULE_RUNTIME_CONFIG.review_model_id
USER_MODULE_REVIEW_TEMPERATURE = USER_MODULE_RUNTIME_CONFIG.review_temperature
USER_MODULE_REVIEW_TIMEOUT_SECONDS = USER_MODULE_RUNTIME_CONFIG.review_timeout_seconds
USER_MODULE_REVIEW_MAX_CODE_CHARS = USER_MODULE_RUNTIME_CONFIG.review_max_code_chars
USER_MODULE_REVIEW_MAX_OUTPUT_TOKENS = USER_MODULE_RUNTIME_CONFIG.review_max_output_tokens
USER_MODULE_REVIEW_POLICY_VERSION = USER_MODULE_RUNTIME_CONFIG.review_policy_version
USER_MODULE_REVIEW_MAX_CONCURRENCY = USER_MODULE_RUNTIME_CONFIG.review_max_concurrency
USER_MODULE_REVIEW_OPERATION_TIMEOUT_SECONDS = USER_MODULE_RUNTIME_CONFIG.review_operation_timeout_seconds
USER_MODULE_GENERATION_PREFERRED_MODEL = USER_MODULE_RUNTIME_CONFIG.generation_preferred_model
USER_MODULE_GENERATION_PREFERRED_VENDOR = USER_MODULE_RUNTIME_CONFIG.generation_preferred_vendor
# 模块密钥名与后台动态配置键的映射不再使用手工别名表，改由
# config/default_configs.py 中 user_module_grantable=True 的配置项自动生成
# （规范名 = config_key 大写并把 '.' 换成 '_'，如 runninghub.api_key →
# RUNNINGHUB_API_KEY），见 module_runtime/secret_resolver.py。
# 未列入可授权集合的密钥仍可通过同名 OS 环境变量（Supervisor 进程）提供，
# 但不会读取任意动态配置项。
# 候选 Release 校验错误只允许使用固定摘要。Driver health 的 message/details
# 属于模块可控输入，禁止直接进入日志、HTTP 响应或持久化状态。
USER_MODULE_RELEASE_VALIDATION_ERROR_MESSAGES = {
    "RELEASE_HEALTH_UNHEALTHY": "候选 Release 的 Driver health 返回不健康",
    "RELEASE_HEALTH_CALL_FAILED": "候选 Release 的 Driver health 调用失败",
    "RELEASE_RUNTIME_VALIDATION_FAILED": "候选 Release 未通过运行时健康校验",
    "RELEASE_VALIDATION_TIMEOUT": "候选 Release 运行时校验超时",
    "RELEASE_VALIDATION_UNAVAILABLE": "候选 Release 运行时校验服务不可用",
    "RELEASE_VALIDATION_INTERNAL_ERROR": "候选 Release 运行时校验发生内部错误",
}
USER_MODULE_HEALTH_SAFE_MISSING_SECRETS_MAX_ITEMS = 64
USER_MODULE_HEALTH_SAFE_SECRET_NAME_MAX_CHARS = 128

# ===== 用户模块接入核心模型链路（实现方绑定） =====
# 动态实现方数字 ID 预留区间起点。核心实现方 ID 为小数字常量，二者不会冲突；
# 按文档约定动态模块不得占用核心数字 implementation ID。
USER_MODULE_IMPL_ID_BASE = 9000
# 动态实现方名前缀，完整格式 user_module:<module_id>:<operation>
USER_MODULE_IMPL_NAME_PREFIX = "user_module:"
# 挂到 computing_power=0 的任务条目时，用户模块实现方的代码级默认算力。
# 管理员仍可在「实现方管理」覆盖。
USER_MODULE_DEFAULT_COMPUTING_POWER = 1
# 支持绑定的 operation → 任务分类（TaskCategory）映射；
# 值须与 config/unified_config.py 中 TaskCategory 的字符串保持一致。
USER_MODULE_OPERATION_CATEGORIES = {
    "text_to_video": "text_to_video",
    "image_to_video": "image_to_video",
    "text_to_image": "text_to_image",
    "image_edit": "image_edit",
}
USER_MODULE_OPERATION_LABELS = {
    "text_to_image": "文生图",
    "image_edit": "图片编辑",
    "text_to_video": "文生视频",
    "image_to_video": "图生视频",
}
# operation → media_kind（module_runtime.protocol.MediaKind）
USER_MODULE_OPERATION_MEDIA_KINDS = {
    "text_to_video": "video",
    "image_to_video": "video",
    "text_to_image": "image",
    "image_edit": "image",
}
# scheduler 周期性重载绑定注册的间隔：web 进程创建/删除绑定即时生效，
# scheduler 等其他进程最长经过该间隔后感知。
USER_MODULE_BINDING_RELOAD_INTERVAL_SECONDS = 60
# 接口模块「从磁盘导入」单次扫描的 Release 目录上限（防误配/恶意目录拖垮扫描）。
USER_MODULE_IMPORT_MAX_SCAN_ENTRIES = 500
# 接口模块「上传导入」的压缩包安全限制（防压缩炸弹/超大文件/路径穿越）。
USER_MODULE_IMPORT_MAX_UPLOAD_BYTES = 32 * 1024 * 1024
USER_MODULE_IMPORT_MAX_TOTAL_UNCOMPRESSED_BYTES = 128 * 1024 * 1024
USER_MODULE_IMPORT_MAX_FILES = 2000
USER_MODULE_IMPORT_MAX_FILE_BYTES = 16 * 1024 * 1024
USER_MODULE_EXPORT_ARCHIVE_TIMEOUT_SECONDS = 120
USER_MODULE_RAR_EXECUTABLE_ENV_NAME = "ZJT_USER_MODULE_RAR_EXECUTABLE"
USER_MODULE_RELEASE_NOISE_FILENAMES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})
# 工具缓存目录：跑过 pytest/mypy/ruff 的工作目录会留下这些目录，
# 它们既不是模块产物，也不该进 Release 摘要（否则同一份代码在不同机器上
# 摘要不同，跨环境导入要靠 reseal 才能过）。
USER_MODULE_RELEASE_NOISE_DIRNAMES = frozenset({
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".ipynb_checkpoints",
})
USER_MODULE_RELEASE_APPLEDOUBLE_PREFIX = "._"
# 导入 Release 的顶层内容白名单（与发布产物布局一致）；其余一律视为杂物拒绝。
USER_MODULE_IMPORT_ALLOWED_TOP_LEVEL = frozenset({"manifest.json", "README.md", "src", "tests", "vendor"})
# 导入拒绝的可执行/二进制后缀（防止压缩包夹带可执行杂物）。大小写不敏感。
USER_MODULE_IMPORT_FORBIDDEN_SUFFIXES = frozenset({
    ".exe", ".dll", ".so", ".dylib", ".bat", ".cmd", ".ps1", ".com",
    ".msi", ".scr", ".pif", ".apk", ".deb", ".rpm", ".jar", ".war",
})
POWER_MODIFIER_ATTRIBUTE_RESOLUTION = "resolution"
POWER_MODIFIER_MIN = 0.01
POWER_MODIFIER_MAX = 100.0


IMAGE_UPLOAD_SYNC_WRAPPER_TIMEOUT = 180
IMAGE_UPLOAD_STORAGE_UPLOAD_TIMEOUT = 120

# 历史缺陷回放：临时副本里跑一条永久测试的上限（秒）。
# 补丁把缺陷改回去之后，测试应当失败；到点仍不结束视为没有通过。
BUG_REPLAY_PYTEST_TIMEOUT_SECONDS = 180

# Agent 对话模式上传视频/音频总时长的平台级上限（秒）兜底默认值。
# 实际生效上限由前端按 min(该配置, 所选视频模型最大生成时长) 计算；
# /api/system/server-config（前端取值）与 /api/upload-agent-video（服务端校验）
# 必须共用本默认值，否则前后端时长上限分叉。
UPLOAD_MAX_VIDEO_DURATION_SECONDS_DEFAULT = 30

# 上传大小限制统一口径（唯一实现见 utils/media_upload.py）：
# 动态配置 upload.max_{image,video,audio}_size_mb 缺失时的兜底默认值（MB）。
# 实际生效上限 = min(动态配置, MediaUploadSafetyConstants 安全硬上限)，
# /api/system/server-config 与 /api/config/upload 下发的就是该生效值，
# 因此各上传入口校验与前端提示同源，不会再出现提示值与实际生效上限分叉。
UPLOAD_MAX_IMAGE_SIZE_MB_DEFAULT = 10
UPLOAD_MAX_VIDEO_SIZE_MB_DEFAULT = 50
UPLOAD_MAX_AUDIO_SIZE_MB_DEFAULT = 20

SEEDANCE_REFERENCE_VIDEO_TRANSCODE_TIMEOUT = 300
SEEDANCE_REFERENCE_VIDEO_DOWNLOAD_CONNECT_TIMEOUT = 10
SEEDANCE_REFERENCE_VIDEO_DOWNLOAD_READ_TIMEOUT = 120

# ===== Seedance 真人素材处理三模式（中转站级策略，配置在供应商组 <group>.human_asset_mode）=====
# face_mask：本地人脸遮盖预处理（默认。直连火山/无真人库网关，遮盖规避真人审核）
# asset_library：官方真人库透传（素材 Action 接口上传 + asset:// 引用，需配 <group>.asset_base_url）
# param_pass：human_review 参数直传（如 huimengi 网关，由网关服务端真人审核加白）
SEEDANCE_HUMAN_ASSET_MODE_FACE_MASK = "face_mask"
SEEDANCE_HUMAN_ASSET_MODE_ASSET_LIBRARY = "asset_library"
SEEDANCE_HUMAN_ASSET_MODE_PARAM_PASS = "param_pass"
SEEDANCE_HUMAN_ASSET_MODES = (
    SEEDANCE_HUMAN_ASSET_MODE_FACE_MASK,
    SEEDANCE_HUMAN_ASSET_MODE_ASSET_LIBRARY,
    SEEDANCE_HUMAN_ASSET_MODE_PARAM_PASS,
)
SEEDANCE_HUMAN_ASSET_MODE_DEFAULT = SEEDANCE_HUMAN_ASSET_MODE_FACE_MASK

# ===== Seedance 素材 Action 接口（/v1/api/assets/?Action=...，火山方舟真人库标准协议）=====
# 素材上传后 Processing → Active 需轮询等待（官方建议间隔 ≥1s）；
# 单素材最长等待与轮询间隔（秒），驱动提交任务前同步等待，跑在同步执行器内不阻塞事件循环。
# 协议级参数对所有同构网关通用；素材库地址无协议级默认值，按供应商组配置 asset_base_url。
SEEDANCE_ASSET_POLL_INTERVAL_SECONDS = 1.5
SEEDANCE_ASSET_WAIT_ACTIVE_TIMEOUT_SECONDS = 120
SEEDANCE_ASSET_REQUEST_TIMEOUT_SECONDS = 30
# 素材在视频生成 content 中的引用协议前缀（真人素材加白，服务端按 asset id 命中素材库）
SEEDANCE_ASSET_URL_SCHEME = "asset://"
# TopenRouter 网关视频 API 兜底地址（topenrouter.base_url 未配置时使用；
# 该网关视频与素材接口同址，素材地址另有 asset_base_url 回落链）
TOPENROUTER_API_BASE_URL = "https://tp-api.chinadatapay.com:8000"
# TopenRouter 创建视频任务接口单独超时（秒）。Seedance 上游网关同步做参数预审，
# 实测正常响应就要 9~10 秒+，全局 request_timeout（10s）
# 会导致提交反复 Read timed out（2026-11-12 dev3：单任务重试 12+ 次）。仅放宽
# 创建任务这一处，轮询 GET/素材库上传仍走全局超时；>=1000 会被
# coerce_http_timeout_seconds 当毫秒换算，故常量保持秒语义（60 < 1000 阈值）。
TOPENROUTER_SUBMIT_TIMEOUT_SECONDS = 60
# TopenRouter Seedance 模型名默认映射（火山原生名 → TopenRouter 名）。
# 平台文档仅明确 doubao-seedance-2.0，fast/mini/2.5 为命名惯例推测，
# 可通过动态配置 topenrouter.model_aliases（JSON）热修正，配置优先于本默认表。
# TopenRouter 网关模型名：/v1/models 实测原生支持火山原名（doubao-seedance-2-0-*-260xxx），
# 无需别名映射（2026-10-29 实测：简化名 doubao-seedance-2.0-mini 会被 400 model_not_found）。
# 网关渠道后续若改名，用 topenrouter.model_aliases 配置热修正，不动此表。
TOPENROUTER_SEEDANCE_MODEL_ALIASES = {}

# ===== 火山方舟直连素材库（私域素材库/真人人像库，AK/SK 签名形态）=====
# 直连火山与网关（TopenRouter）素材 Action 接口协议同构（/v1/api/assets/?Action=...），
# 差异仅在鉴权：网关为 Bearer Token，直连火山为 AK/SK HMAC-SHA256 V4 签名。
# 签名 scope 参数（对齐 volcengine 官方 SDK 惯例，region 固定 cn-beijing）；
# 素材库地址缺省回落：各组 asset_base_url > 各组 base_url > 组默认地址表。
VOLCENGINE_ARK_REGION = "cn-beijing"
VOLCENGINE_ARK_SIGN_SERVICE = "ark"
VOLCENGINE_ARK_BASE_URL = "https://ark.cn-beijing.volces.com"
SEEDANCE_ASSET_GROUP_DEFAULT_BASE_URL = {
    "volcengine": VOLCENGINE_ARK_BASE_URL,
}

# ===== Seedance 2.5 视频编辑任务（omni_reference_task_type=edit）=====
# 视频编辑任务的输出时长由参考视频决定（API 下发 duration=-1、ratio=adaptive），
# 计费时长须按参考视频总时长吸附档位，而非用户输入时长。
# 判定唯一入口：utils/computing_power.is_video_edit_billing_task（驱动层下发 edit
# 与计价层计费时长共用），禁止调用方自写条件；新增任务类型只改此集合。
VIDEO_EDIT_BILLING_TASK_TYPES = {
    TaskTypeId.SEEDANCE_2_5_IMAGE_TO_VIDEO,
    # Flash 与 2.5 同接口同约束：视频编辑 duration 仅 -1、ratio 仅 adaptive，
    # 计费时长同样按参考视频总时长吸附档位（Seedance 2.5 Flash 接口文档 2.1 节）
    TaskTypeId.SEEDANCE_2_5_FLASH_IMAGE_TO_VIDEO,
    # 2.6 / 2.6 Flash 与 2.5 同接口同约束（创建任务 API omni_reference_task_type=edit：
    # duration 仅 -1、ratio 仅 adaptive），计费时长同样按参考视频总时长吸附档位
    TaskTypeId.SEEDANCE_2_6_IMAGE_TO_VIDEO,
    TaskTypeId.SEEDANCE_2_6_FLASH_IMAGE_TO_VIDEO,
}
# 火山 Seedance 2.5 / 2.5 Flash 全模态参考任务类型：显式 edit 使接口提交时提前校验参数限制，
# 消除 auto 自动判定错型导致的异步报错（InvalidParameter.TaskTypeConstraint/Mismatch）
OMNI_REFERENCE_TASK_TYPE_EDIT = "edit"
# 全模态参考子任务类型（接口文档 3.1 节 omni_reference_task_type；auto 为缺省行为，不显式上送）
OMNI_REFERENCE_TASK_TYPE_AUTO = "auto"
OMNI_REFERENCE_TASK_TYPE_REFERENCE = "reference"
OMNI_REFERENCE_TASK_TYPE_EXTEND = "extend"
SEEDANCE_VALID_OMNI_REFERENCE_TASK_TYPES = (
    OMNI_REFERENCE_TASK_TYPE_AUTO,
    OMNI_REFERENCE_TASK_TYPE_REFERENCE,
    OMNI_REFERENCE_TASK_TYPE_EDIT,
    OMNI_REFERENCE_TASK_TYPE_EXTEND,
)
# Seedance 2.5 / 2.5 Flash 可选生成参数（接口文档 3.1 节，extra_config 透传，驱动按白名单校验，
# 非法值告警后忽略，不 fail 任务；output_format 复用通用键 IMAGE_OUTPUT_FORMAT_EXTRA_CONFIG_KEY）
SEEDANCE_VALID_OUTPUT_FORMATS = ("mp4", "mov")
SEEDANCE_VALID_BITRATE_MODES = ("standard", "high")
OMNI_REFERENCE_TASK_TYPE_EXTRA_CONFIG_KEY = "omni_reference_task_type"
VIDEO_BITRATE_MODE_EXTRA_CONFIG_KEY = "bitrate_mode"
WEB_SEARCH_EXTRA_CONFIG_KEY = "web_search"
# 计费前 ffprobe 探测单个参考视频时长的超时（秒）
REFERENCE_VIDEO_DURATION_PROBE_TIMEOUT = 10
# 图片编辑（/api/image-edit）单次任务的参考图张数上限（增强模型的多图输入上限）。
# 先去重再截断：同一张图以绝对 / 相对两种形态重复出现时，重复项不得占名额
# （2026-12-12 任务 88870：10 个名额里 4 个被重复图占掉）。
IMAGE_EDIT_MAX_REFERENCE_IMAGES = 10

# ===== 参考生视频角色音色注入（supports_voice_input 能力位门控）=====
# 单次生成最多注入的角色音色参考音频数：受 MiniMax H3 LoadAudio 槽位硬上限（2）约束，
# 注入侧统一截断；驱动层对超限音频另有兜底截断。
MAX_VOICE_REFERENCE_AUDIOS = 2
# KFRef 优化步骤携带的「分镜画面构成」原料（生成分镜图所用提示词）截断上限：
# 说话人绑定句的外观/站位信息主要在前段，超长截断以控制优化调用 token 预算。
H3_KFREF_IMAGE_PROMPT_NOTE_MAX_CHARS = 600
# 注入提示词的「角色音色说明」（voice_desc 声学指纹，仅 MiniMax H3）总长截断上限：
# 指纹每条约几十至一二百字，超过上限说明数据异常，截断以保住靠前角色。
H3_VOICE_CASTING_NOTE_MAX_CHARS = 1200
# 「角色音色说明」块标记：注入侧（storyboard_reference_prompt_service）拼前缀，
# 优化侧（h3_prompt_optimize_util）按它检测原文携带指纹并追加渲染指令。
H3_VOICE_CASTING_NOTE_MARKER = "角色音色说明："

# ===== 3D 空间参考图（three_scene_code 按机位渲染快照）注入生图 =====
# prompt_json.spatial_reference_image = {url, camera{eye,target,fov}, generated_at}，
# 由前端 3D 预览重放渲染上传后落库；生图时作为多参考图之一注入。
SPATIAL_REFERENCE_SOURCE_TYPE = "spatial"
SPATIAL_REFERENCE_LEGEND_TYPE = "3D空间参考"
# 快照机位与 three_scene_code 最后 setCamera 参数的匹配容差：超过视为过期
# （用户改过机位但未重渲快照），注入侧跳过该快照避免误导生图模型。
SPATIAL_REFERENCE_CAMERA_TOLERANCE = 0.02
# 空间参考图使用说明：素色人偶只是站位/朝向示意，外观必须以角色参考图为准，
# 防止生图模型把人偶造型/灰蓝色调当成最终画面。
# 2026-12-08 精简（删 60 字）：原第 1 句「景别/机位角度/构图/站位/朝向必须与该图
# 一致」与参考图使用优先级第 1 句重复，删除；人偶残留实测 12/12 全程成立。
# **第 2 句后半「人物外观…以角色/场景参考图为准」保留**：它与优先级第 2 句、
# 鸟瞰说明原第 3 句共三处重复，但 2026-12-08 实测中把后两处也删掉后，
# 分镜4（王小胖低头侧位、脸被挡）出现 4/4 把左侧人物整套套用图4 赵志高外观的失败。
# 重复本身在强化「外观必须来自角色参考图」这条绑定，故此句不删。
SPATIAL_REFERENCE_USAGE_NOTE = (
    "3D空间参考图使用说明：图中素色人偶与体块仅表示角色/场景的空间位置，"
    "人物外观、服装、表情与整体画风必须以对应的角色/场景参考图和图片风格为准。"
)

# ===== 3D 俯视鸟瞰图（prompt_json.shot_top_view_image）注入生图 =====
# 2026-12-07 起改为**所有 3D 分镜必传**（不再只在 |Δyaw|≥90° 对面图镜注入）。
# 绿标语义原先靠 scene_plate 的「机位归属」隔离指令段传达，对面图停用后
# 该段不再生成，故在此补一条常驻说明段，由注入侧在含鸟瞰项时追加。
# 2026-12-08 精简（删 90 字）：第 2 句与 SPATIAL_REFERENCE_USAGE_NOTE 原第 1 句
# 有 26 字逐字重复；第 3 句与该段原第 2 句后半语义重复。只保留本段独有的
# 「绿点=本镜机位、绿短线=机位朝向」语义。
SHOT_TOP_VIEW_USAGE_NOTE = (
    "3D俯视鸟瞰图使用说明：该图是本镜所在空间的俯视布局示意图，"
    "图中绿色圆点标出本镜机位所在位置，绿色短线标出本镜机位的朝向。"
)

# GLB 场景的「3D 场景平面图」使用说明（替换空白鸟瞰图，2026-12-19 拍板）：
# 绑定 GLB 的场景没有布景世界，前端鸟瞰几乎空白，生图改注入后端按 GLB 物体盒
# 画的平面示意图（services/storyboard_spatial/plan_figure.py）。平面图朝向 =
# 本镜拍摄方向朝上，左右与成图一致。由注入侧在含该项时追加。
SHOT_PLAN_USAGE_NOTE = (
    "3D场景平面图使用说明：该图是本镜所在场景的俯视平面示意，图的上方是本镜画面深处，"
    "左右与成图一致。蓝色圆点是本镜机位，蓝色扇形是本镜拍到的范围：扇形里的陈设按位置入画，"
    "扇形外的不入画；带名字的圆点是人物站位。该图只说明布局，"
    "不要把图中的线条、色块和文字画进成图，也不要画成俯视构图。"
)

# ===== 场景顶视图（由场景默认照片 AI 生成的俯视图）注入生图 =====
# 替代场景默认照片作为场景项参考（默认照片的平视视角会带偏成图构图/门状态）。
# 落 location.reference_images（source=SCENE_PHOTO_TOPVIEW_SOURCE），location 级一张。
# 资产相关常量（source / label / ratio / 提示词 / 超时）在
# StoryboardAutoGenerateConstants 内与 scene_plate 同处维护。
# 2026-12-08 精简（删 79 字）：第 1 句与参考图使用优先级第 3 句语义重复；
# 第 2 句后半与该句有 15 字逐字重复。
# **「严禁照抄它的视角与构图」保留**：它是唯一直接禁止照抄顶视图俯视构图的句子，
# 整包删掉它的那一轮里分镜1 出现过成图照抄场景顶视图的明确失败形态。
# 但统计上收益未能证实：4 次/臂的噪声约 ±2 张，整包删（视角 9/12）与保留它的
# 精简版（11/12）差异不显著（p=0.590）；对照组同一条提示词两轮分别为 12/12 与
# 10/12。保留属保守取舍，若要证伪需把每臂样本加到 8 次以上。
SCENE_PHOTO_TOPVIEW_USAGE_NOTE = (
    "场景顶视图使用说明：严禁照抄它的视角与构图。"
)

# 场景宽幅环境参考图（21:9 球面展开 / equirectangular 风格，与画布 360° 全景节点同一投影画法）。
# 只补陈设、材质与色调线索，不覆盖本镜透视、机位、3D 构图与入画清单。
SCENE_WIDE_USAGE_NOTE = (
    "场景宽幅环境参考图使用说明：该图是球面展开（等距圆柱投影）风格的场景全景图，"
    "画面里梁架、墙面、地面的弯曲属于全景投影变形，严禁照抄这种弯曲透视，也不代表本镜机位视角。"
    "只参考其中的陈设样式、材质与色调；本镜透视、构图、人物站位、物体是否入画仍以3D机位、"
    "构图指令和入画清单为准，不要把全景图四周的内容全部画进本镜，与3D空间冲突时以3D空间为准。"
)

# ===== 链上在画角色外观补充（3D 人偶照抄止血，生图提示词拼装）=====
# 背景（2026-12-10 故事板144 分镜19/25）：构图指令按「3D 空间是唯一标准」如实
# 投影机位看得见的每个链上角色，画缘角色还带「可见身体局部必须保留」；角色
# 参考图却只按提示词【【名】】收集。前面镜头留在链上、本镜描述没再提到的角色
# （分镜10 进门的男仆，分镜19 机位离他 0.4m）被要求必须入画却没有任何外观依据，
# 生图模型把 3D 截图里的人偶去色照抄成白色机器人。生图时给这类角色补外观依据：
# 角色库有参考图的带图，没有的带角色库外观文本，并追加「不得画成人偶」禁则。
# 段头标记：提示词回灌时按它整段剔除再重拼，避免同一提示词出现两份。
THREE_CHAIN_ACTOR_SUPPLEMENT_MARKER = "【画内角色补充】"
THREE_CHAIN_ACTOR_SUPPLEMENT_HEADER = (
    "以下角色没有出现在画面描述里，但按 3D 站位在本镜画面内，必须画成符合角色"
    "设定与图片风格的真人（只露出局部身体时也一样）；外观设定只用于确定体貌与"
    "穿着，不表示本镜的动作或手持物。"
)
THREE_CHAIN_ACTOR_REFERENCE_NOTE = "外观以角色参考图为准。"
THREE_CHAIN_ACTOR_SUPPLEMENT_TAIL = (
    "成图中的每个人物都必须是符合角色设定与图片风格的真人；不得把 3D 构图参考图"
    "里的人偶、素色体块原样画进成图，也不得画成人偶、机器人或没有五官的塑料人形。"
)
# 单镜最多补充的链上角色数（按距机位由近到远）：防止群像镜的参考图与提示词膨胀。
THREE_CHAIN_ACTOR_SUPPLEMENT_MAX = 4
# 单个角色外观文本的截断长度：角色库 appearance 是自由文本，只取体貌与穿着的概述。
THREE_CHAIN_ACTOR_APPEARANCE_MAX_CHARS = 80
# 构图指令里标注实体「不在画面内」的两种措辞（生成侧是 three_composition 的
# build_composition_directive）。补充名单按「完整角色名 + 措辞」比对指令里的站位
# 条目：不用正则反解名字，角色名里的「.」「・」或空格不会把名字截断。
THREE_DIRECTIVE_OFFSCREEN_MARKS = ("位于画面外", "位于相机后方")

# ===== Windows uv 托盘启动器 =====
# launcher bootstrap 运行在 Web 服务启动之前；所有外部进程仍必须有硬超时，
# 防止首次安装或损坏的依赖环境让启动窗口永久卡住。
UV_BUNDLED_PYTHON_REQUEST = "cpython-3.10.20-windows-x86_64-none"
UV_LAUNCHER_ENV_SCHEMA_VERSION = 2
UV_LAUNCHER_BOOTSTRAP_LOCK_TIMEOUT_SECONDS = 600
UV_LAUNCHER_ENV_CREATE_TIMEOUT_SECONDS = 300
UV_LAUNCHER_DEPENDENCY_SYNC_TIMEOUT_SECONDS = 900
UV_LAUNCHER_IMPORT_PROBE_TIMEOUT_SECONDS = 30
UV_LAUNCHER_PROCESS_PROBE_TIMEOUT_SECONDS = 3
LAUNCHER_PORT_POLL_SECONDS = 1
LAUNCHER_STATUS_REFRESH_SECONDS = 15
LAUNCHER_SLOW_START_WARNING_SECONDS = 1800
LAUNCHER_SERVICE_HARD_TIMEOUT_SECONDS = 3600
LAUNCHER_STOP_SCRIPT_TIMEOUT_SECONDS = 30
LAUNCHER_TASKKILL_TIMEOUT_SECONDS = 10
MYSQL_STARTUP_LOCK_TIMEOUT_SECONDS = 60
MYSQL_INITIALIZE_TIMEOUT_SECONDS = 180
RUNTIME_FILE_LOCK_POLL_SECONDS = 0.1

# ===== 画风识别（上传图片 → vl 模型识别 → 写入 world.json）=====
# 图片压缩转 base64 的同步包装超时（秒），PIL 为 CPU 密集。
IMAGE_STYLE_COMPRESS_TIMEOUT = 30
# 单次 LLM（如 doubao）画风识别调用超时（秒）：作为 transport 超时传入 call_api。
IMAGE_STYLE_LLM_TIMEOUT = 120
# 默认推荐模型：火山引擎（volcengine）的 doubao-seed-2-0-lite（须已配置密钥才会出现）。
IMAGE_STYLE_PREFERRED_VENDOR = "volcengine"
IMAGE_STYLE_PREFERRED_MODEL = "doubao-seed-2-0-lite"

# ===== VL 调用共享网关（services/vl_gateway.py）=====
# 三处 VL 识图链路（画风识别 recognize-style / 导演台环境对齐 director_stage_env_fit /
# 图片描述 image_describe）共用的超时常量。
# 可用 VL 模型列表查询（DB）超时（秒）。
VL_GATEWAY_DB_TIMEOUT = 10
# VL 客户端初始化超时（秒）。
VL_GATEWAY_CLIENT_INIT_TIMEOUT = 10
# 远程图片下载压缩默认超时（秒）。
VL_GATEWAY_REMOTE_FETCH_TIMEOUT = 30

# ===== 图片描述（任意图片 → vl 模型生成场景描述提示词）=====
# 视频工作流画布：360 全景节点连入图片节点且图片无提示词时，调用 VL 识图生成场景描述。
# 图片压缩转 base64 的同步包装超时（秒）；远程 URL 场景含下载时间。
IMAGE_DESCRIBE_COMPRESS_TIMEOUT = 15
# 单次 VL 描述调用超时（秒）：作为 transport 超时传入 call_api。
IMAGE_DESCRIBE_LLM_TIMEOUT = 60
# 图片获取（本地压缩/远程下载）外层总超时（秒）。
IMAGE_DESCRIBE_FETCH_TIMEOUT = 45
# 默认推荐模型：与画风识别一致（volcengine doubao-seed-2-0-lite，须已配置密钥）。
IMAGE_DESCRIBE_PREFERRED_VENDOR = "volcengine"
IMAGE_DESCRIBE_PREFERRED_MODEL = "doubao-seed-2-0-lite"

# ===== 构图指令段落标记（供提示词拼装侧按需注入）=====
# 构图指令由 enterprise/services/storyboard_spatial/three_composition.py 生成：
# 3D 几何判定「门板与门框共面 = 关闭」且本镜文字未要求开门时，才输出【门窗状态】段。
# 提示词拼装侧用这两个标记做确定性字符串判断（不调模型）。
COMPOSITION_DOOR_STATE_MARKER = "【门窗状态】"
COMPOSITION_SPACE_STRUCTURE_MARKER = "【空间结构】"
# 构图指令段头前缀：生成侧（three_composition）据此拼段头；拼装侧据此识别调用方
# 提示词里自带的指令行（含 Agent 自造的「【构图指令…】」）并整行替换为按当前
# 落库机位算出的最新指令——构图指令是「画面左右以 3D 相机为准」的唯一真源，
# 任何入口都不能用自己拼的提示词把它覆盖掉。
COMPOSITION_DIRECTIVE_PREFIX = "【构图指令"

# ===== 角色生图外观锚点（services/character_appearance_anchor_service.py）=====
# 多人、外观相似的镜头里，生图模型容易把两个角色画成同一个（身份串味）。
# 锚点由 VL 读角色参考图提取「判别式外观特征」，生成分镜图时按本镜参考图
# 顺序（图N）拼进提示词。模型偏好复用 IMAGE_DESCRIBE_PREFERRED_*（同一 VL 通道）。
# 参考图获取（本地压缩/远程下载）超时（秒）。
CHARACTER_ANCHOR_FETCH_TIMEOUT = 30
# 单次 VL 提取调用超时（秒）。
CHARACTER_ANCHOR_LLM_TIMEOUT = 60
# 挑模型 + 取图 + 提取整链外层总超时（秒）。
CHARACTER_ANCHOR_TOTAL_TIMEOUT = 120
# 提取结果字数上限：超过即视为提取异常，不入库（防 VL 返回长篇描述）。
CHARACTER_ANCHOR_MAX_CHARS = 60
# 注入提示词所需的最少「有锚点的在画角色」数：单人镜头不存在串味风险，不注入。
CHARACTER_ANCHOR_MIN_CHARACTERS = 2
# 存量回填脚本的并发上限：避免一次性把 VL 通道打满。
CHARACTER_ANCHOR_BACKFILL_CONCURRENCY = 2
# 锚点读/写 character 表的超时（秒）。
CHARACTER_ANCHOR_DB_TIMEOUT = 15
# 提取提示词：只要判别式特征（帽子/眼镜/袖长/领带等），不要两人共有的体型脸型。
CHARACTER_ANCHOR_SYSTEM_PROMPT = (
    "你是影视美术指导，负责从角色定妆参考图里提取「可用于区分同一场景中其他角色」"
    "的判别式外观特征。\n"
    "只返回一段中文特征串，不要 JSON、Markdown、标题、序号或任何解释。\n"
    "要求：\n"
    "1) 只写这个角色独有、能被一眼辨认的外观特征：头饰/帽子、发型、眼镜等面部配饰、"
    "上衣与袖长（长袖/短袖/袖口挽起）、领带/领口、外套、标志性配件。\n"
    "2) 不写体型、脸型、肤色、年龄、气质、表情、姿态、动作等多人容易共有的特征。\n"
    "3) 不写手持物、腰带、鞋袜、随身小物件——它们要么与分镜描述的动作冲突"
    "（如「双手垂在身侧」却写「手持饮料」），要么是同类角色普遍共有的。\n"
    "4) 同类角色普遍共有的特征不要写（如都穿藏蓝制服、都有皮带），"
    "只写能与同场景其他角色区分开的那几项。\n"
    "5) 不写环境、背景、构图、镜头、光线、画风。\n"
    "6) 不写「图中可见」「这张图」等措辞，不描述画框或多宫格；"
    "不要输出思考过程、核对说明或任何前缀后缀。\n"
    "7) 3~5 个特征，用顿号分隔，总长不超过 40 字。"
)
CHARACTER_ANCHOR_USER_TEXT = (
    "请看这张角色定妆参考图，提取用于区分该角色与其他角色的判别式外观特征。"
    "只返回特征串本身。"
)
# 拼装模板：头部声明以角色参考图为准（避免与文字设定冲突），尾部堵住
# 「两人归并成同一套外观」的默认路径，并点名历史上最常串味的三类属性。
CHARACTER_ANCHOR_HEADER = "角色外观（以角色参考图为准）："
CHARACTER_ANCHOR_TAIL = (
    "两个角色外观必须区分开，不得画成同一个人；"
    "每个角色只穿自己参考图里的服装，不得借用其他角色的帽子、眼镜或服装。"
)

# ===== 场景照片机位推导（photo_camera_solver，§2.4 default 锚点 VL 口径）=====
# 布景世界上提时多模态模型看照片推导 0°（default）锚点；失败回退首镜机位。
# 模型偏好复用 IMAGE_DESCRIBE_PREFERRED_*（同一 VL 通道）。
# 照片获取（本地压缩/远程下载）超时（秒）。
PHOTO_CAMERA_FETCH_TIMEOUT = 30
# 单次 VL 推导调用超时（秒）。
PHOTO_CAMERA_LLM_TIMEOUT = 60
# 挑模型 + 取图 + 推导整链外层总超时（秒），超过即回退首镜机位。
PHOTO_CAMERA_TOTAL_TIMEOUT = 100

# ===== GLB 场景双锚点生成（services/storyboard_spatial/glb_anchor_service.py）=====
# 绑定 GLB 且没有 anchor_json 的场景：default（0° 场景照片机位）= VL 看场景照片 +
# spatial_json 世界元数据布局清单推导，opposite（180° 对面机位）= 几何推导；
# 生成一次即锁定。超时沿用 PHOTO_CAMERA_*。
# 同一场景推导失败（VL 不可用 / 返回非法）后的重试间隔（秒）：避免每次读取
# 场景 3D 空间、每次保存都打一次 VL。
GLB_ANCHOR_ENSURE_RETRY_SECONDS = 600
# 显式生成接口（POST /api/locations/{id}/anchors/generate）同步等待的整体超时（秒）：
# 盖住 VL 整链（PHOTO_CAMERA_TOTAL_TIMEOUT）+ 前后几次 DB 读写与朝向基准同步。
GLB_ANCHOR_GENERATE_API_TIMEOUT = PHOTO_CAMERA_TOTAL_TIMEOUT + 20

# ===== 场景 3D 空间「根据默认图生成」（services/storyboard_spatial/location_world_generate.py）=====
# 剧本工作台场景编辑处一键按默认图生成布景世界，不依赖剧本拆分上提。
# 生成参数在 config/location_world_generate_constants.py（提示词正文属商业资产，
# 已迁入企业包 enterprise/services/storyboard_spatial/location_world_generate_prompts.py）；
# 模型偏好复用
# IMAGE_DESCRIBE_PREFERRED_*（世界默认对话模型支持视觉时优先用它）。
# 默认图获取（本地压缩/远程下载）超时（秒）。
LOCATION_WORLD_GEN_IMAGE_TIMEOUT = 30
# 单次生成调用超时（秒）：输出是一整份世界代码，比识图 JSON 慢。
LOCATION_WORLD_GEN_LLM_TIMEOUT = 240
# 整个生成流程外层总超时（秒）：含一次重试与照片机位推导，超过即返回失败。
LOCATION_WORLD_GEN_TOTAL_TIMEOUT = 420
# 保存后自动生成（剧本/资产库「生成完场景」同步出 3D 空间）的全局并发上限：
# 批量提交入库可能带几十个场景，VL 生成按此信号量排队，避免并发打满供应商。
LOCATION_WORLD_GEN_AUTO_MAX_CONCURRENT = 2

# ===== 场景 3D 空间「对话调整布景」（location_world_adjust_chat）=====
# 在场景 3D 编辑器里用自然语言对 makeStage 体块 / makeProp 物件做移动、删除
# 与新增。LLM 只输出结构化操作，由前端精确改写世界代码（不整份重写，避免
# 破坏 build 外形函数与 setAnchor 双锚点）；调整后仅预览，保存仍走 PUT 场景。
LOCATION_WORLD_ADJUST_LLM_TIMEOUT = 90       # 单次 LLM 请求超时（秒）
LOCATION_WORLD_ADJUST_TOTAL_TIMEOUT = 120    # 端点整链外层兜底（秒）
LOCATION_WORLD_ADJUST_MAX_MESSAGE_CHARS = 500
LOCATION_WORLD_ADJUST_MAX_HISTORY_TURNS = 6  # 最多携带的历史消息条数（user+assistant 合计）
LOCATION_WORLD_ADJUST_MAX_OBJECTS = 80       # 注入 prompt 的物件/物块清单上限
LOCATION_WORLD_ADJUST_MAX_OPERATIONS = 12    # 单条指令最多执行的操作数
LOCATION_WORLD_ADJUST_MAX_CODE_CHARS = 200_000  # 客户端可提交的当前世界代码上限
LOCATION_WORLD_ADJUST_POS_ABS_MAX = 30.0     # x/z 坐标绝对值上限（米）
LOCATION_WORLD_ADJUST_Y_MIN = 0.0            # y（stage 底 / prop 中心）下限
LOCATION_WORLD_ADJUST_Y_MAX = 10.0           # y 上限（高柜/墙挂）
LOCATION_WORLD_ADJUST_STAGE_SIZE_MIN = 0.05  # 新增体块宽深下限
LOCATION_WORLD_ADJUST_STAGE_SIZE_MAX = 30.0  # 新增体块宽深上限
LOCATION_WORLD_ADJUST_STAGE_H_MIN = 0.05
LOCATION_WORLD_ADJUST_STAGE_H_MAX = 10.0
LOCATION_WORLD_ADJUST_NAME_MAX_CHARS = 40    # 新增对象名称/注册键长度上限
LOCATION_WORLD_ADJUST_TEMPERATURE = 0.2
LOCATION_WORLD_ADJUST_MAX_TOKENS = 1200

# ===== 对面图机位隔离 VL 自检（plate_isolation_check，路线A兜底）=====
# 分镜成图完成后 VL 判定「点名实体（真机位身后/身旁不可见）是否入画」；
# FAIL 自动重试一次、仍 FAIL 降级不传写实图（阈值在
# config/scene_plate_isolation_constants.py）。模型偏好复用
# IMAGE_DESCRIBE_PREFERRED_*（同一 VL 通道）。
# 成图获取（本地压缩/远程下载）超时（秒）。
PLATE_ISOLATION_FETCH_TIMEOUT = 30
# 单次 VL 判定调用超时（秒）。
PLATE_ISOLATION_LLM_TIMEOUT = 60
# 挑模型 + 取图 + 判定整链外层总超时（秒），超过按无判定处理（fail-open）。
PLATE_ISOLATION_TOTAL_TIMEOUT = 100

# ===== 角色形象图历史归档（暂存区 character_*.json 的 image_history 字段）=====
# 替换 reference_image 时旧图自动插入 image_history 头部；超过上限后丢弃最旧的。
CHARACTER_IMAGE_HISTORY_FIELD = "image_history"
CHARACTER_IMAGE_HISTORY_MAX_ENTRIES = 20

# 用户级 VL 模型偏好默认值（user_preferences.pref_type='vl_model'，结构 {model, model_id, vendor_id}）：
# 画风识别（script_writer.html 识别模型下拉）与资产检查专家（asset-readiness-checker）
# 等看图场景共用同一偏好；用户在画风识别处切换模型即更新。
# 选中优先级：已存偏好 > 本默认值（须在可用 VL 列表中）> 推荐⭐ > 第一个
# （与 LLMModel.DEEPSEEK_V4_FLASH_VISION_EXP 同值；此处用字面量避免前向引用）
VL_MODEL_PREFERRED_DEFAULT = 'deepseek-v4-flash-vision-exp'

# ===== Agent LLM 调用 token 控制 =====
# max_tokens 静态保险丝：DB model.max_output_tokens 可能写入接近 context_window 量级的
# 数值（如 deepseek-v4-flash-vision-exp 为 384000），全量透传会使 prompt+completion
# 超模型上下文上限报 400（事故：messages 744825 + completion 384000 > 1048576）。
# 该上限只降不升；真正的防超限由动态收缩完成（见 agents/output_token_budget.py）：
# max_tokens = min(DB 值, 本上限, context_window - 估算输入 - 安全余量)。
AGENT_LLM_MAX_OUTPUT_TOKENS_CAP = 32768
# 动态收缩的安全余量：覆盖"估算输入"到实际调用之间单轮新增的输入
# （工具结果、新注入图片、tool schema 等未计入字符估算的部分）。
AGENT_LLM_CONTEXT_SAFETY_MARGIN_TOKENS = 65536
# 动态收缩的输出下限：上下文接近占满时仍保证模型能短回复（如 ask_user / 收尾），
# 避免算出 0 或负数导致 API 直接拒绝。
AGENT_LLM_MIN_OUTPUT_TOKENS = 4096
# 专家对话历史中保留的最大图片数（fetch_image_as_base64 注入的多模态 user 消息）。
# 无上限累积会击穿上下文（事故：16 张图 messages 达 74 万 tokens）。
# 超出后最旧图片替换为文本占位，LLM 需要时可重新调用 fetch_image_as_base64 获取。
EXPERT_HISTORY_MAX_IMAGES = 6
# 单张图片输入 token 的估算值（用于 max_tokens 动态收缩的输入估算，只做保守上界）。
# 2026-09-27 官方 API 实测（deepseek-flash）：1280×720 单图 prompt 差值 ≈ 1000 tokens，
# 官方文档明确"每张图片存在 1024 token 上限"（大图缩放至约 1300×1300 后计量）；
# doubao 系按 tile 计量同量级。历史事故中"单图 4~5 万 tokens"实为 tool 消息
# base64 文本泄漏 + 旧实验模型计量共同造成（见 docs/backend/incidents/
# 2026-09-09-asset-readiness-context-overflow.md 复核段），并非图片正常计量。
# 估算仍取 2 倍安全系数，真实输入以 last_api_input_tokens 兜底（两者取大）。
AGENT_LLM_IMAGE_TOKEN_ESTIMATE = 2048

# ===== Agent 状态轮询工具等待与死循环豁免 =====
# （事故：会话 3d07080b 数字人流程中，专家每 3~4 秒轮询一次 check_reference_audio_status，
# 连续 3 次相同签名即被 ExpertAgent._check_progress 判为死循环并优雅关闭；
# 而 RunningHub TTS 实际耗时 44 秒，音频在 agent 退出 30 秒后才完成，
# generate_digital_human 从未提交。修复：工具内置有界等待拉长单次轮询间隔，
# 同时 _check_progress 豁免"纯状态轮询"轮次，双保险防误杀。）
# check_*_status / get_task_status 工具在任务仍为进行中状态（见下方
# AGENT_TASK_IN_PROGRESS_STATUSES）时，服务端同步等待终态的最长时间（秒）。
# agent 循环跑在 task_manager 的 daemon 线程，同步 sleep 不阻塞事件循环。
# 60s：图片生成通常 30-120s，排队场景更久；20s 时单次调用几乎永远等不到终态，
# LLM 只能高频重查、很快失去耐心转 ask_user 打断创作（真机 2026-11-30 缺陷：
# 排队生图较多时「场景道具设计 向您提问」误报）。单次等满 60s 配合 5s 重查间隔
# 把 LLM 轮询节奏压到 1 次/分钟左右，远低于死循环保护阈值。
AGENT_CHECK_TOOL_WAIT_SECONDS = 60
# 等待期间重新查库的间隔（秒）。
AGENT_CHECK_TOOL_POLL_INTERVAL_SECONDS = 5
# 纯状态轮询轮次的独立豁免上限：轮询类工具 + 结果仍在进行中时不计入
# consecutive_no_progress，改计连续轮询轮数，达到本值才判死循环。
# 须小于相关专家的 max_iterations（数字人专家为 20）。
# 轮数上限隐含"每轮≈一次工具等待"的前提，故轮询工具必须内置有界等待：
# get_task_status 在 2026-12-21 前漏掉等待，15 轮≈14 秒即误判卡住（单图需 70-120 秒），
# 现已接入 mcp_tool._wait_for_terminal_task_status。
AGENT_STATUS_POLL_MAX_ROUNDS = 15
# "仍在进行中"的任务状态词汇表（expert_agent._is_status_poll_round 与
# mcp_tool._is_in_progress_status 共用）。状态文件实际写入的中间态还包括
# retrying（ComfyUI 提交失败自动重投，task/grid_image_task.py）与
# scheduled（定时排队，script_writer_core/cron_task_manager.py）——漏掉会被
# 死循环检测误杀。
AGENT_TASK_IN_PROGRESS_STATUSES = (
    'queued', 'processing', 'pending', 'running', 'retrying', 'scheduled',
)

# 剧本创作等入口无偏好时的默认生图模型：GPT Image 2（short_key=gpt-image-2）
DEFAULT_TEXT_TO_IMAGE_TASK_ID = TaskTypeId.GPT_IMAGE_2_EDIT


# ===== 七牛云 SDK 网络超时 =====
# qiniu SDK 内部 requests 单请求超时（秒）；SDK 默认 30。
# 显式设置避免依赖 SDK 内部默认，且便于统一调优。
QINIU_HTTP_CONNECTION_TIMEOUT = 30
# _sync_upload_file 单次调用硬看门狗（秒）：qiniu.put_file 内部可能重试/分片，
# 单请求 30s 超时会被穿透累积；给一个明确的上限，超过则视为失败上抛。
QINIU_UPLOAD_HARD_TIMEOUT = 90

# ===== 数据库连接池超时（红线：超时常量统一在此维护，AGENTS.md 第9条）=====
# 新建底层 MySQL 连接的 connect_timeout（秒）：仅约束 TCP 握手阶段，
# 10s 内连不上视为端口耗尽/网络故障，快速失败而非无限等待。
DB_POOL_CONNECT_TIMEOUT = 10
# 管理后台单次批量配置数量上限。数据库批处理在线程中执行，异步路由会等待
# 该有限批次真实提交完成后再返回，避免“HTTP 已超时但后台线程仍继续落库”。
ADMIN_CONFIG_BATCH_MAX_ITEMS = 100

# ===== 七牛云前端直传（大世界文件上传）=====
# 上传区域域名（按 bucket 所在区域选择；华东 https://upload.qiniup.com）。
# 完整区域列表参考 https://developer.qiniu.com/kodo/1671/region-endpoint-fq
QINIU_UPLOAD_REGION_URL = "https://upload.qiniup.com"
# 直传上传 token 有效期（秒）：前端拿到后直传七牛，短期过期避免泄露。
QINIU_DIRECT_UPLOAD_TOKEN_EXPIRES = 1800
# 前端直传 key 前缀，便于后台批量清理与统计。
WORLD_IMPORT_KEY_PREFIX = "world_import"

# ===== 工作流素材前端直传（视频/图片/音频；省服务器进出带宽，根治播放 206→302 切换竞态）=====
# 流程：upload-token（经 BaseFileStorage.get_browser_upload_info 颁发直传凭证，
# 各存储后端的直传协议细节封装在各自实现内）→ 浏览器 XHR 直传存储 →
# upload-confirm 时服务端从存储回源下载到本地（大小 + 魔数校验）→ 本地落盘成功
# 才插入 media_file_mapping（cloud_path 直接置位）。本地文件为主副本、CDN 为加速层，
# mapping 建立时 CDN 上已有文件，首个播放请求即 302 命中，无"本地 206→302"中途换源窗口。
# server.auto_upload_to_cdn=false 时 token 接口直接返回 direct_upload=false，
# 前端降级走既有 multipart 上传，行为与直传功能上线前完全一致。
# confirm 回源下载总超时（秒）：asyncio.wait_for 硬上限（超时红线第 9/10 条）。
WORKFLOW_DIRECT_UPLOAD_CONFIRM_TIMEOUT = 300
# 直传后未 confirm 的七牛对象清理宽限（秒）。必须大于上传 token 有效期，
# 避免挪走仍在上传或尚未 confirm 的对象。只处理 upload/workflow/ 且无 mapping 的对象。
QINIU_DIRECT_UPLOAD_ORPHAN_GRACE_SECONDS = 24 * 3600
QINIU_DIRECT_UPLOAD_ORPHAN_SCAN_LIMIT = 2000
# 单次运行里，挪入待删目录和真正删除各自的上限。
QINIU_DIRECT_UPLOAD_ORPHAN_DELETE_LIMIT = 200
QINIU_DIRECT_UPLOAD_ORPHAN_INTERVAL_HOURS = 6
QINIU_WORKFLOW_UPLOAD_KEY_PREFIX = "upload/workflow/"
# 待删对象先挪到该前缀下，路径为 wait_delete/YYYY-MM-DD/<原 key>。
QINIU_DIRECT_UPLOAD_WAIT_DELETE_PREFIX = "wait_delete/"
# 待删目录里的对象再保留这么多天，之后才真正删除。
QINIU_DIRECT_UPLOAD_WAIT_DELETE_RETAIN_DAYS = 7
# 回源下载 httpx 空闲超时（秒）：约束单次读阻塞上限，避免 wait_for 超时后
# 工作线程仍在无进度地挂着（线程无法被取消，只能靠 httpx 自身超时收敛）。
WORKFLOW_DIRECT_DOWNLOAD_HTTP_TIMEOUT = 60

# ===== 大世界导入：后端限速下载与共享文件任务 =====
# 限速下载速率上限（字节/秒）：避免拉取大 zip 打满服务器出口带宽影响其他接口/用户。
WORLD_IMPORT_DOWNLOAD_RATE_BPS = 20 * 1024 * 1024   # 默认 20 MB/s
# 限速下载单 chunk 大小（字节）
WORLD_IMPORT_DOWNLOAD_CHUNK_BYTES = 256 * 1024       # 256 KB / chunk
# 限速下载总超时（秒）：asyncio.wait_for 保护，遵守超时红线。
WORLD_IMPORT_DOWNLOAD_TIMEOUT = 1800
# 导入任务进度刷新粒度（百分比），避免高频重写 job 文件
WORLD_IMPORT_PROGRESS_STEP = 5
# job 状态文件目录名，位于项目根 UploadPathConstants.TEMP_DIR 下。
# gunicorn 多 worker 进程共享同一目录，任一 worker 都能查到其他 worker 创建的 job；
# 若改用进程内存字典，轮询请求落到别的 worker 会 404（前端误报"导入失败"）。
WORLD_IMPORT_JOB_DIR_NAME = "world_import_jobs"
# 读取 job 文件恰好撞上原子替换瞬间（JSON 不完整 / Windows 上 PermissionError）时的重试次数与间隔（秒）
WORLD_IMPORT_JOB_READ_RETRIES = 3
WORLD_IMPORT_JOB_READ_RETRY_INTERVAL = 0.02
# job 文件保留时长（秒），过期由后台清理协程淘汰；统计并发上限时超过该时长未更新的 job 也不再计入
WORLD_IMPORT_JOB_TTL = 3600
# job 清理协程轮询间隔（秒）
WORLD_IMPORT_JOB_CLEANUP_INTERVAL = 300
# 同时进行的导入任务上限（跨 worker 统计），超限返回 429
WORLD_IMPORT_JOB_MAX_CONCURRENT = 2
# zip 内所有 entry 声明的未压缩总大小上限，超过直接拒绝导入（防 zip 炸弹写满磁盘）
WORLD_IMPORT_MAX_TOTAL_UNCOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024   # 2 GB
# 单个 entry 声明的未压缩大小上限
WORLD_IMPORT_MAX_ENTRY_UNCOMPRESSED_BYTES = 512 * 1024 * 1024        # 512 MB

# 世界包（5类基础数据）中场景需要保留的 3D 空间字段（DB 权威，随 locations JSON 导出并在提交时写回）
LOCATION_SPATIAL_FIELDS = (
    "three_scene_code",
    "three_scene_code_initial",
    "glb_url",
    "anchor_json",
    "spatial_json",
    "entrances",
)
# 世界包 zip 内本地 3D 环境 GLB 存放目录（glbs/<filename> 与 glb_mapping.json 对应）
LOCATION_GLB_ZIP_DIR = "glbs"

# ===== 图片 URL 过期保护（签名 URL 自动刷新/转存）=====
# 探测只针对「非自有 CDN」的第三方 URL（自有 CDN 走重签名，不探测）。
# 过期 URL 会立即返回 401（不等超时）；只有「不可达」(DNS/连接失败) 才卡满 connect。
IMAGE_URL_PROBE_TOTAL_TIMEOUT = 3       # 第三方URL主动探测总超时(秒)，Range GET 1字节
IMAGE_URL_PROBE_CONNECT_TIMEOUT = 2     # 探测连接超时(秒)：不可达URL在connect阶段快速失败
IMAGE_URL_PROBE_CONCURRENCY = 5         # A类多图探测并发上限，避免串行累积卡住调度
IMAGE_URL_REFRESH_SYNC_WRAPPER_TIMEOUT = 200  # 刷新(含探测/重签)同步包装超时

SYNC_TASK_STALE_TIMEOUT_DEFAULT = None
SYNC_TASK_STALE_TIMEOUT_BY_DRIVER = {
    DriverImplementation.SEEDREAM5_VOLCENGINE_V1: 180,
    DriverImplementation.SEEDREAM5_VOLCENGINE_OVERSEA_V1: 180,
}

# SyncTask worker 进程池默认启动方式。spawn：worker 为全新解释器，结构性根治
# 整类 fork 继承问题——线程池假空闲 token 假超时（2026-09-13 七牛上传 / 2026-10-18
# seedream 下载写盘，均为 fork 继承的模块级 ThreadPoolExecutor 在子进程"有账无线程"）、
# 继承锁死锁（2026-09-08）、管道/FD 继承放大（2026-09-12）。Windows/macOS 默认本就是
# spawn，此处仅改变 Linux 行为（worker 冷启动毫秒→秒级，长寿池摊销）。可用动态配置
# sync_task.worker_start_method=fork 回退（Windows 不支持 fork，自动回落 spawn）。
SYNC_WORKER_DEFAULT_START_METHOD = "spawn"

# ProcessPool worker initializer 看门狗超时（秒）。
# fork 只复制调用线程，但会复制所有锁的当前状态：若 fork 瞬间父进程其他线程
# 正持有某把锁，子进程会继承一把永远无人释放的锁，initializer 卡死后该 worker
# 永久占用进程池名额（事故 2026-09-08：19:20 重启后 19:50 任务洪峰一次性 fork
# 的 12 个 worker 中 11 个死锁，全部同步任务退化为单 worker 串行）。
# 超时未完成初始化的 worker 强制退出，由父进程 submit 路径清理死亡进程并补 fork。
SYNC_WORKER_INIT_WATCHDOG_TIMEOUT = 90

# 旧进程池 worker 回收宽限（秒）。池 broken 后 rebuild/关停时，shutdown(wait=False)
# 无法通知卡死在废弃 call queue 上的 worker 退出，必须显式 SIGTERM→宽限等待→SIGKILL
# 并 join 回收；否则 worker 进程与旧池队列管道随每次重建累积，最终打满 FD 上限
# （事故 2026-09-12：scheduler 重建 46 次后累积 996 根管道，EMFILE 全进程崩溃）。
# 仅影响「已判定 broken 被替换的池」的 worker 回收速度，正常任务路径不触及。
SYNC_WORKER_RECLAIM_GRACE_SECONDS = 1.0
# 回收时对单个 worker 的 join 上限（秒），用于 reap 僵尸进程，避免 test/CI 卡死
SYNC_WORKER_RECLAIM_JOIN_TIMEOUT = 1.0


def _parse_optional_timeout(value) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"", "0", "none", "null", "false"}:
            return None
        return int(normalized)
    if value == 0 or value is False:
        return None
    return int(value)


def get_sync_task_stale_timeout(driver_name: str) -> Optional[int]:
    if not driver_name:
        return SYNC_TASK_STALE_TIMEOUT_DEFAULT
    try:
        from config.config_util import get_dynamic_config_value

        value = get_dynamic_config_value(
            "sync_task",
            "stale_timeout",
            driver_name,
            default=SYNC_TASK_STALE_TIMEOUT_BY_DRIVER.get(
                driver_name,
                SYNC_TASK_STALE_TIMEOUT_DEFAULT,
            ),
        )
    except Exception:
        value = SYNC_TASK_STALE_TIMEOUT_BY_DRIVER.get(
            driver_name,
            SYNC_TASK_STALE_TIMEOUT_DEFAULT,
        )
    return _parse_optional_timeout(value)


# 同步任务孤儿恢复宽限（秒）：ai_tools.update_time 距今超过该值，才允许把
# 「PROCESSING + 无 project_id + 不在同步执行器」的任务判定为孤儿（子进程崩溃）。
# 目的：防御终态落库与内存元数据清理之间的时序窗口被孤儿恢复误判，
# 导致同供应商重复提交/重复计费。driver 侧 HTTP 超时由 timeout.sync_request_timeout*2
# 兜底，孤儿恢复延迟数分钟不影响正确性；服务重启场景由启动时 _reset_orphan_sync_tasks
# 处理，不受本宽限影响。0 表示禁用宽限（恢复旧行为）。
SYNC_ORPHAN_GRACE_SECONDS_DEFAULT = 300


def get_sync_orphan_grace_seconds() -> int:
    """读取孤儿恢复宽限阈值，支持动态配置 sync_task.orphan_grace_seconds 覆盖。"""
    try:
        from config.config_util import get_dynamic_config_value

        value = get_dynamic_config_value(
            "sync_task",
            "orphan_grace_seconds",
            default=SYNC_ORPHAN_GRACE_SECONDS_DEFAULT,
        )
        return max(int(value), 0)
    except Exception:
        return SYNC_ORPHAN_GRACE_SECONDS_DEFAULT


# extra_config 字段名
IMAGE_MODE_EXTRA_CONFIG_KEY = "image_mode"
VIDEO_RESOLUTION_EXTRA_CONFIG_KEY = "video_resolution"
LEGACY_RESOLUTION_EXTRA_CONFIG_KEY = "resolution"
IMPLEMENTATION_LOCK_EXTRA_CONFIG_KEY = "implementation_lock"
# GPT Image 2.6 图片任务计费键（与 GPT_IMAGE_2_6_PARAMS_SCHEMA /
# gpt_image_common_v1_driver 透传键保持一致，算力修饰符上下文据此取值）
IMAGE_QUALITY_EXTRA_CONFIG_KEY = "quality"
IMAGE_OUTPUT_FORMAT_EXTRA_CONFIG_KEY = "output_format"
IMAGE_FRAME_COUNT_EXTRA_CONFIG_KEY = "frame_count"
ASSET_LIST_MAX_PAGE_SIZE = 1000

# 用户固定供应商后，所选实现方不可用时的驱动错误
DRIVER_ERROR_FIXED_IMPLEMENTATION_UNAVAILABLE = "FIXED_IMPLEMENTATION_UNAVAILABLE"
FIXED_IMPLEMENTATION_UNAVAILABLE_MESSAGE = (
    "已固定供应商「{display_name}」，但当前不可用（未配置或已禁用）。请更换供应商或取消固定。"
)

# 候选实现方全部不可用、且默认实现方也被禁用/未注册时的驱动错误。
# 管理员明确禁用的实现方绝不能被兜底逻辑静默放行，宁可让任务失败也要尊重禁用。
DRIVER_ERROR_NO_IMPLEMENTATION_AVAILABLE = "NO_IMPLEMENTATION_AVAILABLE"
NO_IMPLEMENTATION_AVAILABLE_MESSAGE = (
    "模型 {task} 当前没有可用实现方（候选均未启用或未注册），"
    "请在后台「实现方管理」检查各实现方的启用状态。"
)

# 用户固定了某个实现方，但当前这次输入（如参考视频）该实现方不支持。
# 与「供应商已下线」不同：不清除固定偏好，也不静默换成别的供应商。
DRIVER_ERROR_FIXED_IMPLEMENTATION_INPUT_INCOMPATIBLE = "FIXED_IMPLEMENTATION_INPUT_INCOMPATIBLE"
FIXED_IMPLEMENTATION_INPUT_INCOMPATIBLE_MESSAGE = (
    "已固定供应商「{display_name}」，但该供应商不支持当前输入：{reason}。"
    "请更换供应商、取消固定，或去掉不支持的素材后再提交。"
)
DRIVER_ERROR_INPUT_INCOMPATIBLE = "INPUT_INCOMPATIBLE"

# Agent 算力确认：软阈值优先读 user_preferences.power_confirm，
# 未设置时回退动态配置 agent.power_confirm_threshold，再回退 AGENT_POWER_CONFIRM_THRESHOLD。
# AGENT_POWER_CONFIRM_THRESHOLD / AGENT_POWER_CONFIRM_HARD_THRESHOLD 从 unified_config 再导出。
# 单次任务算力上限：优先读 user_preferences.power_budget，
# 未设置时回退动态配置 agent.power_budget_default，再回退 AGENT_POWER_BUDGET_DEFAULT
# （AGENT_POWER_BUDGET_DEFAULT 已在文件顶部从 unified_config 导入）。
PREF_WORLD_ID_GLOBAL = "_global"  # 用户级（非世界级）偏好使用的 sentinel world_id

# 自动替换实现方价格差异上限（用户级开关，存 user_preferences.retry_price_tolerance）。
# 语义：失败自动换供应商时，候选算力相对基准（任务首次提交所用实现方的算力）
# 的差异百分比 <= 阈值才可选，超过的直接跳过；100 表示最多贵一倍。
# 边界为防御性校验用：下限 10（用户口径"从 10% 起"），上限允许任意大数。
RETRY_PRICE_TOLERANCE_MIN_PERCENT = 10
RETRY_PRICE_TOLERANCE_MAX_PERCENT = 1_000_000
# 未存过阈值时的默认值：开启开关即预填 130%（2026-12-15 用户拍板）
RETRY_PRICE_TOLERANCE_DEFAULT_PERCENT = 130

# ---------------------------------------------------------------------------
# Agent 生成类工具统一注册表（单一数据源，新增/修改生成工具必须在此登记）
#
# 同一批工具名曾散落 3 个文件共 6 份清单（expert_agent 的 project_ids 收集
# 白名单、power_confirm 的计费/图片/视频/标签清单、pm_agent 的视频专家技能
# 清单），两段式数字人上线时 confirm_digital_human 漏配 project_ids 白名单，
# 参考视频去音轨（strip_reference_audio，音频版权失败重试用）超时：
# 下载参考视频 / ffmpeg 流复制重封装（-c:v copy -an）各自的兜底上限
STRIP_AUDIO_DOWNLOAD_TIMEOUT_SECONDS = 300
STRIP_AUDIO_FFMPEG_TIMEOUT_SECONDS = 300

# video_task_submitted 事件不推送，前端全程看不到"视频生成中"（事故：dev2
# 会话 cf028375，project 12752 视频实际生成成功但界面无感知）。现集中于此，
# 各使用点只允许从下方派生常量取用，禁止再在业务模块手写工具名清单。
# 字段说明：
#   emits_project_ids — 返回结构含 project_ids 且需推送前端轮询
#       （expert_agent 收集进 pending_project_ids → pm_agent 推
#       image/video_task_submitted SSE 事件）。四宫格三件套走独立前端
#       展示且不返回 project_ids，故为 False。
#   estimate — 算力预估分流类别："image"（_estimate_image）/ "video"
#       （_estimate_video）/ "digital_human"（_estimate_digital_human 固定
#       预估，与按参数预估的视频类分开）/ ""（不参与预估：不弹门或无
#       独立预估规则）。
#   billable — 是否纳入算力确认门（提交前弹窗确认）。两段式数字人
#       prepare/confirm 流程自带 UI 确认、generate_marketing_video 的
#       内部子工具各自过门，故二者不重复弹门（False）。
#   label   — 算力确认弹窗等处的中文展示名。
GENERATION_TOOL_REGISTRY: Dict[str, Dict[str, Union[bool, str]]] = {
    "generate_text_to_image":           {"emits_project_ids": True, "estimate": "image", "billable": True, "label": "文生图"},
    "edit_image":                       {"emits_project_ids": True, "estimate": "image", "billable": True, "label": "图片编辑"},
    "generate_character_variant_image": {"emits_project_ids": True, "estimate": "image", "billable": True, "label": "角色变体图"},
    "generate_4grid_character_images":  {"emits_project_ids": False, "estimate": "image", "billable": True, "label": "角色四宫格"},
    "generate_4grid_location_images":   {"emits_project_ids": False, "estimate": "image", "billable": True, "label": "场景四宫格"},
    "generate_4grid_prop_images":       {"emits_project_ids": False, "estimate": "image", "billable": True, "label": "道具四宫格"},
    "generate_text_to_video":           {"emits_project_ids": True, "estimate": "video", "billable": True, "label": "文生视频"},
    "image_to_video":                   {"emits_project_ids": True, "estimate": "video", "billable": True, "label": "图生视频"},
    "generate_digital_human":           {"emits_project_ids": True, "estimate": "digital_human", "billable": True, "label": "数字人"},
    "prepare_digital_human_draft":      {"emits_project_ids": False, "estimate": "", "billable": False, "label": "数字人口播草案"},
    "confirm_digital_human":            {"emits_project_ids": True, "estimate": "", "billable": False, "label": "数字人提交生成"},
    "generate_marketing_video":         {"emits_project_ids": True, "estimate": "", "billable": False, "label": "图文转视频"},
}

# —— 以下派生常量供业务代码直接引用 ——
# 会返回 project_ids 并推送前端轮询的工具（expert_agent 收集白名单）
GENERATION_TOOLS_EMIT_PROJECT_IDS = frozenset(
    name for name, meta in GENERATION_TOOL_REGISTRY.items() if meta["emits_project_ids"]
)
# 纳入算力确认门的计费生成工具
GENERATION_TOOLS_BILLABLE = frozenset(
    name for name, meta in GENERATION_TOOL_REGISTRY.items() if meta["billable"]
)
# 图片 / 视频类生成工具（算力预估分流，见 power_confirm.estimate_tool_computing_power；
# generate_digital_human 属 digital_human 分流，故意不在 VIDEO 一列）
GENERATION_TOOLS_IMAGE = frozenset(
    name for name, meta in GENERATION_TOOL_REGISTRY.items() if meta["estimate"] == "image"
)
GENERATION_TOOLS_VIDEO = frozenset(
    name for name, meta in GENERATION_TOOL_REGISTRY.items() if meta["estimate"] == "video"
)
# 数字人固定预估分流
GENERATION_TOOLS_ESTIMATE_DIGITAL_HUMAN = frozenset(
    name for name, meta in GENERATION_TOOL_REGISTRY.items() if meta["estimate"] == "digital_human"
)
# 生成工具中文展示名（算力确认弹窗等）
GENERATION_TOOL_LABELS = {
    name: meta["label"] for name, meta in GENERATION_TOOL_REGISTRY.items()
}

# 产出视频类生成任务的专家技能清单（skill_name 维度，非工具名）：其
# project_ids 必须以 video_task_submitted 推送，前端按视频任务轮询并在完成后
# 渲染 <video>。漏配会把视频任务当图片轮询，任务完成后图片 URL 为空，前端
# 误报"图片生成失败"（事故：会话 5847bc38）。新增视频类专家技能时必须登记。
VIDEO_GENERATION_EXPERT_SKILLS = (
    "marketing-video",
    "article-to-video",
    "digital-human-creator",
)

# ============ 营销智能体「继续」按钮：自动触发轮次 ============
# 「继续」按钮不是用户指令。前端 sendContinue 把这段文字原样拼在按钮文案后，
# 作为一条消息发送（入库即「继续（…）」）；PM 以它出现在 task.user_message 中
# 为准识别本轮为自动触发：用户在本轮通过 ask_user 明确回答前，不执行
# call_agent 与任何计费生成工具（见 pm_agent._block_auto_triggered_generation）。
# ⚠️ web/js/marketing_agent.js 里有一份逐字相同的副本，两边必须同步修改，
#    由 tests/script_writer_core/test_pm_auto_continue_guard.py 校验一致。
AUTO_CONTINUE_DIRECTIVE = (
    "（本轮由“继续”按钮自动触发，不是用户指令："
    "不要据此发起新的生成任务；上一轮未完成的，先用 ask_user 让用户确认下一步）"
)

# 失败通知文案分流：UnifiedTaskConfig.category → 媒体类型
# （enterprise/services/agent_failure_notifier.py）。未登记的分类走中性文案「生成任务」。
TASK_FAILURE_NOTIFY_MEDIA_KIND_BY_CATEGORY = {
    TaskCategory.TEXT_TO_IMAGE: "image",
    TaskCategory.IMAGE_EDIT: "image",
    TaskCategory.VISUAL_ENHANCE: "image",
    TaskCategory.TEXT_TO_VIDEO: "video",
    TaskCategory.IMAGE_TO_VIDEO: "video",
    TaskCategory.VIDEO_EDIT: "video",
}


class MediaGenerationSurface:
    """媒体生成模型偏好的调用入口。"""

    MARKETING_UI = "marketing_ui"
    STORYBOARD_UI = "storyboard_ui"
    STORYBOARD_CLI = "storyboard_cli"
    ALL = (MARKETING_UI, STORYBOARD_UI, STORYBOARD_CLI)


class MediaGenerationType:
    IMAGE = "image"
    VIDEO = "video"
    ALL = (IMAGE, VIDEO)


class MediaGenerationMode:
    TEXT_TO_IMAGE = "text_to_image"
    IMAGE_EDIT = "image_edit"
    TEXT_TO_VIDEO = "text_to_video"
    IMAGE_TO_VIDEO = "image_to_video"
    REFERENCE_TO_VIDEO = "reference_to_video"

    IMAGE_MODES = (TEXT_TO_IMAGE, IMAGE_EDIT)
    VIDEO_MODES = (TEXT_TO_VIDEO, IMAGE_TO_VIDEO, REFERENCE_TO_VIDEO)
    ALL = IMAGE_MODES + VIDEO_MODES


class MediaGenerationPreferenceConstants:
    SCHEMA_VERSION = 1
    PREF_TYPE_PREFIX = "media_pref"
    SNAPSHOTS_KEY = "generation_snapshots"
    SNAPSHOT_AUDIT_KEY = "generation_snapshot"
    FIRST_LAST_WITH_REF = "first_last_with_ref"


class MediaGenerationErrorCode:
    MODEL_REQUIRED = "MODEL_REQUIRED"
    MODEL_NOT_FOUND = "MODEL_NOT_FOUND"
    MODEL_DISABLED = "MODEL_DISABLED"
    MODEL_HIDDEN = "MODEL_HIDDEN"
    MODEL_MODE_UNSUPPORTED = "MODEL_MODE_UNSUPPORTED"
    MODEL_INPUT_UNSUPPORTED = "MODEL_INPUT_UNSUPPORTED"
    SNAPSHOT_MISMATCH = "SNAPSHOT_MISMATCH"
ASSET_LIST_DB_QUERY_TIMEOUT = 30
# 资产库写操作（更新/删除 DB 记录、解绑分镜 script_id）
ASSET_MUTATION_DB_TIMEOUT = 30
# 删除已入库资产时顺带删除暂存 JSON
ASSET_STAGING_IO_TIMEOUT = 15
# 网页编辑器「对话改建模」磁盘队列（services/storyboard_spatial/editor_chat.py）的 IO 超时：
# 轮询接口读 message.json / spec.json
EDITOR_CHAT_READ_IO_TIMEOUT = 15
# 建请求目录 + base64 解码落盘附件（最多 4 张约 8MB）、视口截图回传落盘
EDITOR_CHAT_WRITE_IO_TIMEOUT = 60
# 对话改建模附图的保留期（秒）：附图读入内存后即删；创建超过该时长仍没终态的
# 遗弃请求（进程被杀、旧版本遗留），建新请求巡检时兜底删除
EDITOR_CHAT_ATTACHMENT_TTL_SECONDS = 7 * 24 * 60 * 60

# SSE 任务流（/task/{id}/stream）单条事件发送超时（秒）。
# 客户端链路静默假死时（TCP 不报错、发送背压冻结生成器协程），超过该时长判定连接已死，
# 关闭生成器回收协程；健康连接有服务端心跳（秒级），单条事件发送远低于该值。
SSE_STREAM_SEND_TIMEOUT_SECONDS = 90

# 音频时长探测（ffprobe）单次执行超时（秒）。用于分镜配音完成后探测时长并回写。
FFPROBE_AUDIO_DURATION_TIMEOUT = 30

# 角色参考音频上传后自动裁剪的最大时长（秒）——唯一口径：
# server.py _trim_audio_if_needed（画布创建/编辑角色）与 api/script_writer.py
# _trim_character_audio（剧本智能体上传/预置音色）共用本常量；
# /api/system/server-config 以 character_voice_max_duration 下发同一值，
# 前端裁剪提示读下发值，不再各自写死 20。
CHARACTER_VOICE_MAX_DURATION = 20.0
# 角色参考音频裁剪时 ffmpeg/ffprobe 单次执行超时（秒）
CHARACTER_VOICE_TRIM_TIMEOUT = 30

# Seedance r2v 参考音频总时长预算（秒）。官方 2.0 系列（含 mini）r2v 音频总时长 ≤15s
# （API 容差 15.2s，即线上报错值）；2.5 系列 ≤30s。角色上传侧裁剪到 20s（TTS 需要），
# 因此驱动提交前需按预算对超长音频自动截断。
SEEDANCE_R2V_AUDIO_MAX_TOTAL_DURATION = 15.0
SEEDANCE_2_5_AUDIO_MAX_TOTAL_DURATION = 30.0
# 总时长预算的安全余量（秒）：均分配额 = (总上限 - 余量) / 音频条数，
# 用于覆盖 -acodec copy 帧对齐导致的截断点正偏差。
SEEDANCE_R2V_AUDIO_TOTAL_DURATION_SAFETY_MARGIN = 0.5
# Seedance 参考音频截断时 ffmpeg 单次执行超时（秒）
SEEDANCE_R2V_AUDIO_TRIM_TIMEOUT = 30

# MiniMax H3 提交前提示词优化（param_prepare）
# 单次 LLM 调用外层 wait_for 超时；_call_llm 会把同一值作为底层 request_timeout 传入，
# 使 httpx 超时与外层对齐，避免超时后底层线程残留空跑到 LLM_HTTP_TIMEOUT_SECONDS。
H3_PROMPT_OPTIMIZE_TIMEOUT = 90
H3_PROMPT_OPTIMIZE_MAX_TOKENS = 4096
H3_PROMPT_OPTIMIZE_TEMPERATURE = 0.3
# 优化调用注入参考图的防御上限（与 MiniMax H3 参考生 max_multi_ref_images=9 对齐）。
# 提交侧驱动同样按 9 截断，两侧一致保证 <picture_N> 与第 N 张参考图对应不错位。
# DeepSeek 视觉计量每张 ≤1024 token（服务端自动缩放），9 张最坏 ~9K token。
H3_PROMPT_OPTIMIZE_MAX_IMAGES = 9
H3_PROMPT_OPTIMIZE_VARIANT_I2VA = "I2VA"
H3_PROMPT_OPTIMIZE_VARIANT_FL2VA = "FL2VA"
# 全参考（多参考图/参考视频/参考音频）生视频的提示词变体，对应官方 ref-en.txt 六段格式
H3_PROMPT_OPTIMIZE_VARIANT_REF2VA = "Ref2VA"
# 首帧/尾帧关键帧与参考图、参考音频混合。仍用 Ref2VA 六段模板，但槽位按实际 Picture 角色说明，
# 不能走 FL2VA（FL2VA 会把 Picture 2 写成尾帧）。
H3_PROMPT_OPTIMIZE_VARIANT_KF_REF = "KFRef"

# 可灵 4.5 Preview 提交前镜头提示词优化（param_prepare）
KLING_PROMPT_OPTIMIZE_TIMEOUT = 90
KLING_PROMPT_OPTIMIZE_MAX_TOKENS = 4096
KLING_PROMPT_OPTIMIZE_TEMPERATURE = 0.3
KLING_PROMPT_OPTIMIZE_MAX_IMAGES = 9
KLING_PROMPT_MODE_TEXT = "text_to_video"
KLING_PROMPT_MODE_FIRST_LAST = "first_last_frame"
KLING_PROMPT_MODE_MULTI_REFERENCE = "multi_reference"
KLING_MULTI_REFERENCE_NO_FRAME_GUARD = "参考图仅用于提取主体外观与场景风格，不得作为首帧或拼入视频画面。"

# [已废弃] 原双模型路由阈值（Wan2.2 / LTX2.3）。分镜对口型已统一为 MiniMax H3，不再使用。
# 保留常量以免外部引用硬崩；新代码请勿依赖。
WAN_MAX_SPEECH_DURATION_SECONDS = 1.0

# ===== 营销数字人时长自动路由（H3 单段/分段拼接，2026-10-16 v3）=====
# 实测背景：H3 webapp 默认实例上 15s/720P 曾处于显存边界（torch.OutOfMemoryError
# 随机出现：322/323 同参数成功、324/326/329 首选段失败，见 RunningHub outputs
# failedReason），10s 档长期生产稳定。2026-10-19 用户确认显存充裕后恢复 15s 档：
# ≤15s H3 单段；15-30s 分段拼接（每段 15s，driver 内置 OOM 按 10s 降档兜底）；
# >30s 拒绝提示拆分。
# LTX2.3 数字人因效果问题自营销路由撤下。
DIGITAL_HUMAN_H3_MAX_DURATION_SECONDS = 15
# 分段拼接的口播时长软上限。分段架构无技术上限（段数=ceil(时长/10s)），
# 此值仅作为异常超长音频的兜底拒绝线（防 TTS 异常产物拖垮流水线）；
# 实际时长由 prepare 的口播文案上限（2000 字 ≈ 6-7 分钟）自然约束，
# 段数越多生成耗时越长。prepare 草案按每段 4~10 分钟预告总耗时区间
# （段数 × DIGITAL_HUMAN_SEGMENT_EST_MINUTES_MIN ~ 段数 × MAX）
DIGITAL_HUMAN_SEGMENT_MAX_TOTAL_SECONDS = 600
# 每段目标时长（整数秒，H3 duration 节点粒度）。2026-10-19 显存充裕后恢复
# 15s（官方上限，减少切割次数）；若个别实例仍 OOM，driver 内置按 10s 降档重切兜底
DIGITAL_HUMAN_SEGMENT_LENGTH_SECONDS = 15
# wan2.2 参考音色模式（generate_digital_human）适用的口播时长上限（秒）：
# 超过则引导改走两段式 H3 链路
DIGITAL_HUMAN_WAN22_MAX_TEXT_SECONDS = 10
# 口播时长估算速率（字/秒），营销数字人草案在缺实测时长时按文案长度估算
DIGITAL_HUMAN_SPEECH_CHARS_PER_SECOND = 4
# 营销数字人分段生成的耗时预估（分钟/段）。prepare 草案在分段模式下写出区间：
# 总耗时约 段数×MIN ~ 段数×MAX
DIGITAL_HUMAN_SEGMENT_EST_MINUTES_MIN = 4
DIGITAL_HUMAN_SEGMENT_EST_MINUTES_MAX = 10

# ===== 数字人 VL 锁镜头提示词生成重试（2026-10-21，修复 12815「背景/衣服漂移」）=====
# 背景：VL 看角色图生成 H3 锁镜头提示词时，角色图走远程下载；内网环境自访问
# frp 公网地址偶发瞬时不通（12815 实证 12:02:44 httpx ConnectError
# "All connection attempts failed"），单次失败即降级为无约束兜底模板 →
# H3 丢失服装/背景约束、逐段自由发挥（段 1 灰衬衫演播室 vs 段 2-4 白大褂诊所）。
# 整体重试次数（含首次尝试）；相邻尝试间隔秒数
DIGITAL_HUMAN_VL_PROMPT_MAX_ATTEMPTS = 3
DIGITAL_HUMAN_VL_PROMPT_RETRY_DELAY_SECONDS = 2


class AgentAuthConstants:
    """Agent/API token exchange constants."""
    TOKEN_TYPE_AGENT = "agent"
    TOKEN_TYPE_COMMERCIAL = "commercial"
    TOKEN_TYPE_ZJT = "zjt"
    TOKEN_TYPE_INTEGRATION = "integration"
    SCOPE_AUTH_EXCHANGE = "auth:exchange"
    SCOPE_STORYBOARD_READ = "storyboard:read"
    SCOPE_STORYBOARD_GENERATE = "storyboard:generate"
    DEFAULT_SESSION_EXPIRE_HOURS = 24
    DEFAULT_AGENT_TOKEN_EXPIRE_DAYS = 30
    STORYBOARD_AGENT_API_VERSION = "storyboard-agent-api/v1"
    DEFAULT_DEVICE_UUID = "agent-api"
    RAW_TOKEN_PREFIX = "zjt_agent_"


# ===== 认证 error_code（perseids 内部调用 + 对前端响应）=====
# perseids_server/client.py 是进程内本地路由，无 HTTP code 可用；
# 在源头往返回 data 里放结构化 error_code，下游判定只查 error_code，不做 message 文案匹配。
# token 校验失败（AuthService.verify_token 未通过），确证无效
PERSEIDS_ERR_INVALID_AUTH_TOKEN = 'INVALID_AUTH_TOKEN'
# 按 user_id 查不到有效 token，确证无效（单会话策略下意味着被顶号/登出/重置密码）
PERSEIDS_ERR_NO_VALID_TOKEN = 'NO_VALID_TOKEN'
# 对前端响应：token 确证失效（前端各页面识别此前缀做登出处理）
ERROR_CODE_TOKEN_EXPIRED = 'TOKEN_EXPIRED'
# 对前端响应：认证服务自身故障（非 token 问题，前端按普通服务异常处理，不清登录态）
ERROR_CODE_AUTH_SERVICE_UNAVAILABLE = 'AUTH_SERVICE_UNAVAILABLE'


# ===== 用户登录 token 生命周期（docs/security/xss_stored_chain_fix_plan.md 阶段 3b）=====
# 有效期：由旧 30 天缩短；滑动续期：校验通过且剩余有效期低于阈值时顺延到完整有效期，
# 持续活跃的用户免登录，闲置 token 自然过期淘汰。
USER_TOKEN_EXPIRE_DAYS = 7
USER_TOKEN_RENEW_THRESHOLD_DAYS = 2

# ===== HttpOnly 认证 cookie（阶段 3c）=====
# 登录成功后以 HttpOnly cookie 下发 token，浏览器会话凭据不再进 JS 可读存储
# （localStorage 仅为旧版本兼容的过渡读取通道）。SameSite=Strict 兼防 CSRF。
AUTH_COOKIE_NAME = 'auth_token'
AUTH_COOKIE_MAX_AGE_SECONDS = USER_TOKEN_EXPIRE_DAYS * 86400

# 同机多端口部署的 cookie 隔离（见 utils/resource_access.get_auth_cookie_name）：
# 浏览器 cookie 作用域只按 host 不按端口，localhost:13003/13004 会互相覆盖同名
# auth_token。带显式非默认端口访问时 cookie 名追加该后缀（auth_token_13003），
# 各环境互不可见；无端口/默认端口（80/443 反代部署）保持基础名，存量会话不失效。
AUTH_COOKIE_PORT_SUFFIX_TEMPLATE = '_{port}'
AUTH_COOKIE_DEFAULT_PORTS = (80, 443)


# ============ 向后兼容：使用 UnifiedConfigRegistry 提供旧 API ============

class TaskTypeRegistry:
    """
    向后兼容的任务类型注册表
    
    ⚠️ 已废弃：请使用 UnifiedConfigRegistry
    """
    
    @classmethod
    def get(cls, task_type: int):
        """获取指定任务类型的配置"""
        return UnifiedConfigRegistry.get_by_id(task_type)
    
    @classmethod
    def get_all(cls) -> Dict[int, UnifiedTaskConfig]:
        """获取所有任务类型配置"""
        return {c.id: c for c in UnifiedConfigRegistry.get_all()}
    
    @classmethod
    def get_by_category(cls, category: str) -> List[int]:
        """获取指定分类的所有任务类型ID"""
        return UnifiedConfigRegistry.get_ids_by_category(category)
    
    @classmethod
    def get_by_provider(cls, provider: str) -> List[int]:
        """获取指定供应商的所有任务类型ID"""
        return UnifiedConfigRegistry.get_ids_by_provider(provider)
    
    @classmethod
    def get_name_map(cls) -> Dict[int, str]:
        """获取任务类型ID到名称的映射"""
        return UnifiedConfigRegistry.get_name_map()
    
    @classmethod
    def get_driver_mapping(cls) -> Dict[int, str]:
        """获取任务类型ID到业务驱动名称的映射"""
        return UnifiedConfigRegistry.get_driver_mapping()
    
    @classmethod
    def get_computing_power_map(cls) -> Dict[int, Union[int, Dict[int, int]]]:
        """获取任务类型ID到算力消耗的映射"""
        return UnifiedConfigRegistry.get_computing_power_map()


class Action:
    """资源操作类型"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'VIEW': '查看权限',
        'EDIT': '编辑权限',
        'DELETE': '删除权限',
    }
    VIEW = "view"
    EDIT = "edit"
    DELETE = "delete"


class StoryType:
    """World story type."""
    _CONSTANT_GROUP = True
    _LABELS = {
        'DIALOGUE': '对话剧情',
        'NARRATION': '旁白解说',
        'MUSIC_MV': '音乐MV',
    }
    DIALOGUE = "dialogue"
    NARRATION = "narration"
    MUSIC_MV = "music_mv"
    VALID_TYPES = (DIALOGUE, NARRATION, MUSIC_MV)

    @classmethod
    def normalize(cls, value: str) -> str:
        if not value:
            return cls.DIALOGUE
        normalized = str(value).strip()
        return normalized if normalized in cls.VALID_TYPES else cls.DIALOGUE


class SceneDifficulty:
    """分镜难易程度（由 LLM 根据人物数量、动作复杂度、时长、道具、镜头运动综合判定）。"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'EASY': '易',
        'MEDIUM': '中',
        'HARD': '难',
    }
    EASY = "易"
    MEDIUM = "中"
    HARD = "难"
    VALID_VALUES = (EASY, MEDIUM, HARD)
    DEFAULT = MEDIUM

    @classmethod
    def normalize(cls, value) -> str:
        if value is None:
            return cls.DEFAULT
        normalized = str(value).strip()
        return normalized if normalized in cls.VALID_VALUES else cls.DEFAULT


# 社区版（开源版）最大激活用户数（users.status = 1 计数；禁用/待审核不计入，
# 管理员可禁用用户释放名额）。商业版由 enterprise 模块注入 Provider 按许可证
# edition 分档限制，见 services/registration_quota.py
COMMUNITY_MAX_ACTIVE_USERS = 1


class UserStatus:
    """用户状态（users.status 取值；登录仅允许 NORMAL，其余状态拒绝登录）"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'DISABLED': '禁用',
        'NORMAL': '正常',
        'PENDING': '待审核',
    }
    DISABLED = 0    # 禁用（登录拒绝；不计入激活用户数配额）
    NORMAL = 1      # 正常（唯一允许登录的状态）
    PENDING = 2     # 待审核（注册后待管理员审批，登录拒绝）


class Edition:
    """版本模式"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'COMMUNITY': '社区版',
        'ENTERPRISE': '企业版',
    }

    # 版本模式常量
    COMMUNITY = "community"
    ENTERPRISE = "enterprise"

    _enterprise_available = None  # 缓存：enterprise/ 目录是否存在

    @staticmethod
    def _is_enterprise_available() -> bool:
        """检查 enterprise/ 代码目录是否实际存在（结果缓存）"""
        if Edition._enterprise_available is None:
            import os
            project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            Edition._enterprise_available = os.path.isdir(
                os.path.join(project_root, "enterprise")
            )
        return Edition._enterprise_available

    @staticmethod
    def get_mode() -> str:
        """获取当前版本模式

        企业版需要同时满足：
        1. 配置文件 edition.mode = enterprise
        2. enterprise/ 目录实际存在
        """
        from config.config_util import get_config_value
        mode = get_config_value("edition", "mode", default=Edition.COMMUNITY)
        if mode == Edition.ENTERPRISE and not Edition._is_enterprise_available():
            return Edition.COMMUNITY
        return mode

    @staticmethod
    def is_community() -> bool:
        """判断是否为开源/社区版"""
        return Edition.get_mode() == Edition.COMMUNITY

    @staticmethod
    def is_enterprise() -> bool:
        """判断是否为商业版"""
        return not Edition.is_community()

    @staticmethod
    def get_label() -> str:
        """获取版本模式标签"""
        mode = Edition.get_mode()
        return "社区版" if mode == Edition.COMMUNITY else "商业版"

    @staticmethod
    def is_space_isolated() -> bool:
        """
        判断是否为独立空间模式（用户数据隔离）

        - 社区版：默认为共享空间，可在 YAML 配置 edition.shared_space=false 启用独立空间。
        - 商业版：默认为独立空间（返回 True），
          但可通过 edition.shared_space=true 配置为共享空间（返回 False）
        """
        from config.config_util import get_config_value, get_dynamic_config_value
        if Edition.is_community():
            return get_config_value('edition', 'shared_space', default=True) is False
        shared = get_dynamic_config_value('edition', 'shared_space', default=False)
        return not shared


class TaskType:
    """任务类型"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'GENERATE_VIDEO': '生成视频',
        'GENERATE_AUDIO': '生成音频',
        'COMPOSE_JOB': '数字人分段拼接',
    }
    GENERATE_VIDEO = 'generate_video'
    GENERATE_AUDIO = 'generate_audio'
    # 数字人分段拼接编排任务（task/compose_task.py 专用主循环消费）
    COMPOSE_JOB = 'compose_job'


# 向后兼容别名
TASK_TYPE_GENERATE_VIDEO = TaskType.GENERATE_VIDEO
TASK_TYPE_GENERATE_AUDIO = TaskType.GENERATE_AUDIO
TASK_TYPE_COMPOSE_JOB = TaskType.COMPOSE_JOB

# ============ 从 TaskTypeRegistry 动态生成的向后兼容常量 ============
# 
# 新代码请直接使用 TaskTypeRegistry 的方法，参见文件末尾的替代方案说明
#

# 算力配置（已废弃，请使用 TaskTypeRegistry.get_computing_power_map()）
TASK_COMPUTING_POWER = TaskTypeRegistry.get_computing_power_map()

# 视频驱动映射配置（已废弃，请使用 TaskTypeRegistry.get_driver_mapping()）
# 任务类型 -> 业务驱动名称
VIDEO_DRIVER_MAPPING = TaskTypeRegistry.get_driver_mapping()

# 业务驱动名称到具体实现驱动的映射
# 修改这里可以切换不同的供应商或驱动版本
# 格式：业务驱动名称 -> 实现驱动类名
DRIVER_IMPLEMENTATION_MAPPING = {
    # Sora2 相关驱动
    DriverKey.SORA2_TEXT_TO_VIDEO: DriverImplementation.SORA2_DUOMI_V1,      # 使用多米供应商的 Sora2 v1 版本
    DriverKey.SORA2_IMAGE_TO_VIDEO: DriverImplementation.SORA2_DUOMI_V1,     # 使用多米供应商的 Sora2 v1 版本
    
    # Kling 相关驱动
    DriverKey.KLING_4_5_PREVIEW: DriverImplementation.KLING_4_5_PREVIEW_OFFICIAL_V1,
    DriverKey.KLING_IMAGE_TO_VIDEO: [
        DriverImplementation.KLING_DUOMI_V1,          # 使用多米供应商的 Kling v1 版本
        DriverImplementation.KLING_COMMON_SITE0_V1,   # 智剧通API Kling
        DriverImplementation.KLING_COMMON_SITE1_V1,   # 通用聚合站点 1
        DriverImplementation.KLING_COMMON_SITE2_V1,   # 通用聚合站点 2
        DriverImplementation.KLING_COMMON_SITE3_V1,   # 通用聚合站点 3
        DriverImplementation.KLING_COMMON_SITE4_V1,   # 通用聚合站点 4
        DriverImplementation.KLING_COMMON_SITE5_V1,   # 通用聚合站点 5
    ],
    
    # Gemini 相关驱动
    DriverKey.GEMINI_IMAGE_EDIT: [
        DriverImplementation.GEMINI_DUOMI_V1,       # 使用多米供应商的 Gemini v1 版本（标准版）
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE0_V1,  # 智剧通API官方站点
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE1_V1,  # API聚合器站点 1
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE2_V1,  # API聚合器站点 2
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE3_V1,  # API聚合器站点 3
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE4_V1,  # API聚合器站点 4
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE5_V1,  # API聚合器站点 5
    ],
    DriverKey.GEMINI_IMAGE_EDIT_PRO: [
        DriverImplementation.GEMINI_DUOMI_V1,       # 使用多米供应商的 Gemini v1 版本（Pro模型）
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE0_V1,  # 智剧通API官方站点
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE1_V1,  # API聚合器站点 1
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE2_V1,  # API聚合器站点 2
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE3_V1,  # API聚合器站点 3
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE4_V1,  # API聚合器站点 4
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE5_V1,  # API聚合器站点 5
    ],
    DriverKey.GEMINI_3_1_FLASH_IMAGE_EDIT: [
        DriverImplementation.GEMINI_DUOMI_V1,       # 使用多米供应商的 Gemini 3.1 Flash 版本
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE0_V1,  # 智剧通API官方站点
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE1_V1,  # API聚合器站点 1
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE2_V1,  # API聚合器站点 2
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE3_V1,  # API聚合器站点 3
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE4_V1,  # API聚合器站点 4
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE5_V1,  # API聚合器站点 5
    ],
    DriverKey.NANO_BANANA_2_1_IMAGE_EDIT: [
        DriverImplementation.GEMINI_DUOMI_V1,       # 使用多米供应商的 Nano Banana 2.1 版本
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE0_V1,  # 智剧通API官方站点
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE1_V1,  # API聚合器站点 1
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE2_V1,  # API聚合器站点 2
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE3_V1,  # API聚合器站点 3
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE4_V1,  # API聚合器站点 4
        DriverImplementation.GEMINI_IMAGE_PREVIEW_SITE5_V1,  # API聚合器站点 5
    ],
    DriverKey.NANO_BANANA_3_IMAGE_EDIT: DriverImplementation.GEMINI_NANO_BANANA_3_DUOMI_V1,

    # VEO3 相关驱动
    DriverKey.VEO3_IMAGE_TO_VIDEO: [
        DriverImplementation.VEO3_DUOMI_V1,       # 使用多米供应商的 VEO3 v1 版本
        DriverImplementation.VEO3_COMMON_SITE0_V1,  # 智剧通API VEO3
        DriverImplementation.VEO3_COMMON_SITE1_V1,  # 通用聚合站点 1
        DriverImplementation.VEO3_COMMON_SITE2_V1,  # 通用聚合站点 2
        DriverImplementation.VEO3_COMMON_SITE3_V1,  # 通用聚合站点 3
        DriverImplementation.VEO3_COMMON_SITE4_V1,  # 通用聚合站点 4
        DriverImplementation.VEO3_COMMON_SITE5_V1,  # 通用聚合站点 5
    ],

    # RunningHub 相关驱动
    DriverKey.LTX2_IMAGE_TO_VIDEO: DriverImplementation.LTX2_RUNNINGHUB_V1,  # 使用 RunningHub 的 LTX2 v1 版本
    DriverKey.LTX2_3_IMAGE_TO_VIDEO: DriverImplementation.LTX2_3_RUNNINGHUB_V1,  # 使用 RunningHub 的 LTX2.3 v1 版本
    # 使用 RunningHub 的 MiniMax H3（标准版 / 加速版可切换）+ AutoDL.Art 首尾帧 + 仙宫云自托管
    DriverKey.MINIMAX_H3_IMAGE_TO_VIDEO: [
        DriverImplementation.MINIMAX_H3_RUNNINGHUB_V1,       # 标准版（默认）
        DriverImplementation.MINIMAX_H3_TURBO_RUNNINGHUB_V1,  # 加速版
        DriverImplementation.MINIMAX_H3_FIRST_LAST_AUTODL_V1,  # AutoDL.Art 首尾帧（lightx2v，代码级默认关闭）
        DriverImplementation.MINIMAX_H3_CHENYU_V1,             # 晨羽智云（仅首帧）
        DriverImplementation.MINIMAX_H3_I2V_XIANGONGYUN_V1,    # 仙宫云自托管 FL2VA（尾帧可选，sort 5211）
        DriverImplementation.MINIMAX_H3_I2V_AUTODL_PRO_V1,     # AutoDL Pro 自托管 FL2VA（尾帧可选，sort 5216）
        DriverImplementation.MINIMAX_H3_I2V_YIJIANTONG_V1,     # 智剧一键通托管 API FL2VA（尾帧可选，sort 5218）
        # [搁置 2026-11-27] 优云智算实现方已摘除注册（不自启+仅 SSH 拉起，复杂度过高），见 unified_config 顶部说明
    ],
    # MiniMax H3 参考生视频（RunningHub 默认 + AutoDL.Art zm_u24 + 首帧参考混合实现方）
    DriverKey.MINIMAX_H3_REFERENCE_TO_VIDEO: [
        DriverImplementation.MINIMAX_H3_KEYFRAME_REF_RUNNINGHUB_V1,  # RunningHub 首帧参考混合（点名首尾帧时兼容，sort 5204）
        DriverImplementation.MINIMAX_H3_REFERENCE_RUNNINGHUB_V1,  # RunningHub（未点名时默认）
        DriverImplementation.MINIMAX_H3_REFERENCE_AUTODL_V1,      # AutoDL.Art 参考生（9图+3音频）
        DriverImplementation.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1,  # 仙宫云自托管 ComfyUI（固定实例按需开关机，sort 5209）
        DriverImplementation.MINIMAX_H3_KEYFRAME_REF_XIANGONGYUN_V1,  # 仙宫云自托管首帧参考混合（6图槽+2音频，sort 5213）
        DriverImplementation.MINIMAX_H3_REFERENCE_AUTODL_PRO_V1,  # AutoDL Pro 自托管 ComfyUI（复用仙宫云 ref2v 模板，sort 5215）
        DriverImplementation.MINIMAX_H3_REFERENCE_YIJIANTONG_V1,  # 智剧一键通托管 API 参考生（复用仙宫云 ref2v 素材逻辑，sort 5217）
        DriverImplementation.MINIMAX_H3_KEYFRAME_REF_YIJIANTONG_V1,  # 智剧一键通托管 API 首帧参考混合（6图槽+2音频，sort 5219）
        # [搁置 2026-11-27] 优云智算实现方已摘除注册（不自启+仅 SSH 拉起，复杂度过高），见 unified_config 顶部说明
    ],
    DriverKey.MINIMAX_H3_TEXT_TO_VIDEO: DriverImplementation.MINIMAX_H3_TEXT_RUNNINGHUB_V1,  # 使用 RunningHub 的 MiniMax H3 文生视频（复用参考生工作流）
    # 注意：历史类型 50（KFRef）不在此映射挂条目——它在实现方管理页会渲染出
    # 冗余的 minimax_h3_keyframe_ref_to_video 分组（混合实现方已挂在类型 37 组）。
    # 历史在途 type=50 行的驱动解析走 create_driver_by_implementation（按实现方名
    # 查 _registered_drivers），不依赖本映射；类型 50 配置本身保留在 unified_config。
    DriverKey.WAN22_IMAGE_TO_VIDEO: DriverImplementation.WAN22_RUNNINGHUB_V1, # 使用 RunningHub 的 Wan22 v1 版本
    DriverKey.DIGITAL_HUMAN: DriverImplementation.DIGITAL_HUMAN_RUNNINGHUB_V1,  # 使用 RunningHub 的数字人 v1 版本
    DriverKey.DIGITAL_HUMAN_LTX2_3_VOICE: DriverImplementation.LTX2_3_WITH_VOICE_RUNNINGHUB_V1,  # 使用 RunningHub 的 LTX2.3 With Voice 版本
    DriverKey.DIGITAL_HUMAN_MINIMAX_H3: [
        DriverImplementation.DIGITAL_HUMAN_MINIMAX_H3_RUNNINGHUB_V1,   # RunningHub 数字人（默认，sort 7002）
        DriverImplementation.DIGITAL_HUMAN_MINIMAX_H3_XIANGONGYUN_V1,  # 仙宫云自托管固定镜头（音频驱动口型，sort 7003）
        # [搁置 2026-11-27] 优云智算实现方已摘除注册（不自启+仅 SSH 拉起，复杂度过高），见 unified_config 顶部说明
    ],
    DriverKey.VIDEO_WATERMARK_REMOVE: DriverImplementation.VIDEO_WATERMARK_RUNNINGHUB_V1,  # RunningHub 视频去水印
    DriverKey.VIDEO_ENHANCE: DriverImplementation.VIDEO_ENHANCE_RUNNINGHUB_V1,  # RunningHub 视频高清修复（OpenAPI v2 AI App）
    DriverKey.QWEN_2_1_IMAGE: DriverImplementation.RUNNINGHUB_AI_APP_IMAGE_V1,  # qwenimage2.1（图片编辑 + 文生图）
    DriverKey.MOSS_IMAGE: DriverImplementation.RUNNINGHUB_AI_APP_MOSS_V1,  # moss 文生图（仅文生图）
    
    # Vidu 相关驱动
    DriverKey.VIDU_IMAGE_TO_VIDEO: DriverImplementation.VIDU_DEFAULT,         # 使用 Vidu 官方 API
    
    # Seedream 相关驱动
    DriverKey.SEEDREAM_TEXT_TO_IMAGE: [
        DriverImplementation.SEEDREAM5_VOLCENGINE_V1,           # 火山引擎国内版
        DriverImplementation.SEEDREAM5_VOLCENGINE_OVERSEA_V1,   # 火山引擎海外版
    ],

    # Seedance 相关驱动
    DriverKey.SEEDANCE_1_5_PRO_IMAGE_TO_VIDEO: DriverImplementation.SEEDANCE_1_5_PRO_VOLCENGINE_V1,  # 使用火山引擎 Seedance 1.5 Pro
    DriverKey.SEEDANCE_2_0_FAST_IMAGE_TO_VIDEO: [
        DriverImplementation.SEEDANCE_2_0_FAST_VOLCENGINE_V1,           # 火山引擎国内版
        DriverImplementation.SEEDANCE_2_0_FAST_VOLCENGINE_OVERSEA_V1,   # 火山引擎海外版
        DriverImplementation.SEEDANCE_2_0_FAST_KKIDC_V1,                # kkidc 网关
        DriverImplementation.SEEDANCE_2_0_FAST_HUIMENGI_V1,             # huimengi 网关
        DriverImplementation.SEEDANCE_2_0_FAST_TOPENROUTER_V1,          # TopenRouter 网关
    ],
    DriverKey.SEEDANCE_2_0_IMAGE_TO_VIDEO: [
        DriverImplementation.SEEDANCE_2_0_VOLCENGINE_V1,           # 火山引擎国内版
        DriverImplementation.SEEDANCE_2_0_VOLCENGINE_OVERSEA_V1,   # 火山引擎海外版
        DriverImplementation.SEEDANCE_2_0_KKIDC_V1,                # kkidc 网关
        DriverImplementation.SEEDANCE_2_0_HUIMENGI_V1,             # huimengi 网关
        DriverImplementation.SEEDANCE_2_0_TOPENROUTER_V1,          # TopenRouter 网关
    ],
    DriverKey.SEEDANCE_2_0_MINI_IMAGE_TO_VIDEO: [
        DriverImplementation.SEEDANCE_2_0_MINI_VOLCENGINE_V1,           # 火山引擎国内版
        DriverImplementation.SEEDANCE_2_0_MINI_VOLCENGINE_OVERSEA_V1,   # 火山引擎海外版
        DriverImplementation.SEEDANCE_2_0_MINI_KKIDC_V1,                # kkidc 网关
        DriverImplementation.SEEDANCE_2_0_MINI_HUIMENGI_V1,             # huimengi 网关
        DriverImplementation.SEEDANCE_2_0_MINI_TOPENROUTER_V1,          # TopenRouter 网关
    ],
    DriverKey.SEEDANCE_2_5_IMAGE_TO_VIDEO: [
        DriverImplementation.SEEDANCE_2_5_VOLCENGINE_V1,    # 火山引擎国内版
        DriverImplementation.SEEDANCE_2_5_HUIMENGI_V1,      # huimengi 网关
        DriverImplementation.SEEDANCE_2_5_TOPENROUTER_V1,   # TopenRouter 网关
    ],
    DriverKey.SEEDANCE_2_5_FLASH_IMAGE_TO_VIDEO: [
        DriverImplementation.SEEDANCE_2_5_FLASH_VOLCENGINE_V1,   # 火山引擎国内版
        DriverImplementation.SEEDANCE_2_5_FLASH_TOPENROUTER_V1,  # TopenRouter 网关
    ],
    DriverKey.SEEDANCE_2_6_IMAGE_TO_VIDEO: [
        DriverImplementation.SEEDANCE_2_6_VOLCENGINE_V1,   # 火山引擎国内版
        DriverImplementation.SEEDANCE_2_6_TOPENROUTER_V1,  # TopenRouter 网关（数据宝）
    ],
    DriverKey.SEEDANCE_2_6_FLASH_IMAGE_TO_VIDEO: [
        DriverImplementation.SEEDANCE_2_6_FLASH_VOLCENGINE_V1,   # 火山引擎国内版
        DriverImplementation.SEEDANCE_2_6_FLASH_TOPENROUTER_V1,  # TopenRouter 网关（数据宝）
    ],

    # GPT Image 相关驱动
    DriverKey.GPT_IMAGE_2: [
        DriverImplementation.DUOMI_GPT_IMAGE_V1,  # 使用多米供应商的 GPT Image 2 版本
        DriverImplementation.GPT_IMAGE_COMMON_SITE0_V1,  # ZJT API 站点0
        DriverImplementation.GPT_IMAGE_COMMON_SITE1_V1,  # ZJT API 站点1
        DriverImplementation.GPT_IMAGE_COMMON_SITE2_V1,  # ZJT API 站点2
        DriverImplementation.GPT_IMAGE_COMMON_SITE3_V1,  # ZJT API 站点3
        DriverImplementation.GPT_IMAGE_COMMON_SITE4_V1,  # ZJT API 站点4
        DriverImplementation.GPT_IMAGE_COMMON_SITE5_V1,  # ZJT API 站点5
    ],

    # GPT Image 2.5 相关驱动（sunburst / flare 两个独立模型，各 7 个实现方：多米 + site_0~5）
    DriverKey.GPT_IMAGE_2_5_SUNBURST: [
        DriverImplementation.DUOMI_GPT_IMAGE_2_5_SUNBURST_V1,  # 多米（默认）
        DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE0_V1,  # ZJT API 官方站点
        DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE1_V1,  # 聚合站点1
        DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE2_V1,  # 聚合站点2
        DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE3_V1,  # 聚合站点3
        DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE4_V1,  # 聚合站点4
        DriverImplementation.GPT_IMAGE_2_5_COMMON_SUNBURST_SITE5_V1,  # 聚合站点5
    ],
    DriverKey.GPT_IMAGE_2_5_FLARE: [
        DriverImplementation.DUOMI_GPT_IMAGE_2_5_FLARE_V1,  # 多米（默认）
        DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE0_V1,  # ZJT API 官方站点
        DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE1_V1,  # 聚合站点1
        DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE2_V1,  # 聚合站点2
        DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE3_V1,  # 聚合站点3
        DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE4_V1,  # 聚合站点4
        DriverImplementation.GPT_IMAGE_2_5_COMMON_FLARE_SITE5_V1,  # 聚合站点5
    ],

    # GPT Image 2.6 相关驱动（sunburst / flare 两个独立模型，各 7 个实现方：多米 + site_0~5）
    DriverKey.GPT_IMAGE_2_6_SUNBURST: [
        DriverImplementation.DUOMI_GPT_IMAGE_2_6_SUNBURST_V1,  # 多米（默认）
        DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE0_V1,  # ZJT API 官方站点
        DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE1_V1,  # 聚合站点1
        DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE2_V1,  # 聚合站点2
        DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE3_V1,  # 聚合站点3
        DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE4_V1,  # 聚合站点4
        DriverImplementation.GPT_IMAGE_2_6_COMMON_SUNBURST_SITE5_V1,  # 聚合站点5
    ],
    DriverKey.GPT_IMAGE_2_6_FLARE: [
        DriverImplementation.DUOMI_GPT_IMAGE_2_6_FLARE_V1,  # 多米（默认）
        DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE0_V1,  # ZJT API 官方站点
        DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE1_V1,  # 聚合站点1
        DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE2_V1,  # 聚合站点2
        DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE3_V1,  # 聚合站点3
        DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE4_V1,  # 聚合站点4
        DriverImplementation.GPT_IMAGE_2_6_COMMON_FLARE_SITE5_V1,  # 聚合站点5
    ],

    # Grok 相关驱动
    DriverKey.GROK_IMAGE_TO_VIDEO: [
        DriverImplementation.GROK_DUOMI_V1,         # 使用多米供应商的 Grok 版本
        DriverImplementation.GROK_COMMON_SITE0_V1,  # ZJT API 站点0
        DriverImplementation.GROK_COMMON_SITE1_V1,  # 通用聚合站点 1
        DriverImplementation.GROK_COMMON_SITE2_V1,  # 通用聚合站点 2
        DriverImplementation.GROK_COMMON_SITE3_V1,  # 通用聚合站点 3
        DriverImplementation.GROK_COMMON_SITE4_V1,  # 通用聚合站点 4
        DriverImplementation.GROK_COMMON_SITE5_V1,  # 通用聚合站点 5
        DriverImplementation.GROK_HUIMENGI_V1,      # 慧梦网关
    ],

    # Happy Horse 相关驱动
    DriverKey.HAPPY_HORSE_IMAGE_TO_VIDEO: DriverImplementation.HAPPY_HORSE_DASHSCOPE_V1,
    DriverKey.HAPPY_HORSE_REFERENCE_TO_VIDEO: DriverImplementation.HAPPY_HORSE_DASHSCOPE_R2V_V1,
    DriverKey.HAPPY_HORSE_TEXT_TO_VIDEO: DriverImplementation.HAPPY_HORSE_DASHSCOPE_T2V_V1,

    # Wan3.0 相关驱动（标准版 / 高速版可切换）
    DriverKey.WAN3_IMAGE_TO_VIDEO: [
        DriverImplementation.WAN3_VIDEO_DASHSCOPE_V1,        # 标准版（默认）
        DriverImplementation.WAN3_VIDEO_PRIME_DASHSCOPE_V1,  # 高速版
        DriverImplementation.WAN3_VIDEO_AUTODL_V1,           # AutoDL.Art 转发 标准版
        DriverImplementation.WAN3_VIDEO_PRIME_AUTODL_V1,     # AutoDL.Art 转发 高速版
    ],
    DriverKey.WAN3_REFERENCE_TO_VIDEO: [
        DriverImplementation.WAN3_VIDEO_DASHSCOPE_R2V_V1,        # 标准版（默认）
        DriverImplementation.WAN3_VIDEO_PRIME_DASHSCOPE_R2V_V1,  # 高速版
        DriverImplementation.WAN3_VIDEO_AUTODL_R2V_V1,           # AutoDL.Art 转发 标准版
        DriverImplementation.WAN3_VIDEO_PRIME_AUTODL_R2V_V1,     # AutoDL.Art 转发 高速版
    ],
    DriverKey.WAN3_TEXT_TO_VIDEO: [
        DriverImplementation.WAN3_VIDEO_DASHSCOPE_T2V_V1,        # 标准版（默认）
        DriverImplementation.WAN3_VIDEO_PRIME_DASHSCOPE_T2V_V1,  # 高速版
        DriverImplementation.WAN3_VIDEO_AUTODL_T2V_V1,           # AutoDL.Art 转发 标准版
        DriverImplementation.WAN3_VIDEO_PRIME_AUTODL_T2V_V1,     # AutoDL.Art 转发 高速版
    ],

    DriverKey.HAPPYWAN_IMAGE_TO_VIDEO: [
        DriverImplementation.HAPPYWAN_DASHSCOPE_V1,
        DriverImplementation.HAPPYWAN_TOPENROUTER_V1,
    ],
    DriverKey.HAPPYWAN_REFERENCE_TO_VIDEO: [
        DriverImplementation.HAPPYWAN_DASHSCOPE_R2V_V1,
        DriverImplementation.HAPPYWAN_TOPENROUTER_R2V_V1,
    ],
    DriverKey.HAPPYWAN_TEXT_TO_VIDEO: [
        DriverImplementation.HAPPYWAN_DASHSCOPE_T2V_V1,
        DriverImplementation.HAPPYWAN_TOPENROUTER_T2V_V1,
    ],
    DriverKey.HAPPYWAN_PRIME_IMAGE_TO_VIDEO: [
        DriverImplementation.HAPPYWAN_PRIME_DASHSCOPE_V1,
        DriverImplementation.HAPPYWAN_PRIME_TOPENROUTER_V1,
    ],
    DriverKey.HAPPYWAN_PRIME_REFERENCE_TO_VIDEO: [
        DriverImplementation.HAPPYWAN_PRIME_DASHSCOPE_R2V_V1,
        DriverImplementation.HAPPYWAN_PRIME_TOPENROUTER_R2V_V1,
    ],
    DriverKey.HAPPYWAN_PRIME_TEXT_TO_VIDEO: [
        DriverImplementation.HAPPYWAN_PRIME_DASHSCOPE_T2V_V1,
        DriverImplementation.HAPPYWAN_PRIME_TOPENROUTER_T2V_V1,
    ],

    # Vidu Q3 相关驱动（turbo / pro 可切换）
    DriverKey.VIDU_Q3_IMAGE_TO_VIDEO: [
        DriverImplementation.VIDU_Q3_I2V_TURBO_V1,  # turbo（默认）
        DriverImplementation.VIDU_Q3_I2V_PRO_V1,    # pro
    ],
    DriverKey.VIDU_Q3_REFERENCE_TO_VIDEO: [
        DriverImplementation.VIDU_Q3_R2V_TURBO_V1,  # turbo（默认）
        DriverImplementation.VIDU_Q3_R2V_PRO_V1,    # pro
    ],
    DriverKey.VIDU_Q3_TEXT_TO_VIDEO: [
        DriverImplementation.VIDU_Q3_T2V_TURBO_V1,  # turbo（默认）
        DriverImplementation.VIDU_Q3_T2V_PRO_V1,    # pro
    ],

    # Qwen Image Edit（空壳任务，待接入实现方）
    DriverKey.QWEN_IMAGE_EDIT: [],

    # Z-index（空壳任务，待接入实现方）
    DriverKey.Z_INDEX_IMAGE_EDIT: [],

}

# 视频模型时长选项配置
# 注意：时长选项从算力配置中自动获取
def _build_duration_options():
    """构建视频模型时长选项"""
    power = TASK_COMPUTING_POWER
    return {
        'ltx2': [5, 8, 10],  # LTX2.0 固定算力，支持5/8/10秒
        'wan22': list(power[11].keys()) if isinstance(power.get(11), dict) else [5, 10],
        'kling': list(power[12].keys()) if isinstance(power.get(12), dict) else [5, 10],
        'vidu': list(power[14].keys()) if isinstance(power.get(14), dict) else [5, 8],
        'sora2': [15, 10],  # Sora2 固定算力
        'veo3': [8],  # VEO3 固定算力
    }

VIDEO_MODEL_DURATION_OPTIONS = _build_duration_options()

# ============ 向后兼容常量（已废弃，请使用新 API） ============
# 
# 以下常量保留仅为向后兼容，新代码请使用 TaskTypeRegistry 的方法：
#
# 替代方案：
#   IMAGE_TO_VIDEO_TYPES  -> TaskTypeRegistry.get_by_category(TaskCategory.IMAGE_TO_VIDEO)
#   IMAGE_EDIT_TYPES      -> TaskTypeRegistry.get_by_category(TaskCategory.IMAGE_EDIT)
#   RUNNINGHUB_TASK_TYPES -> TaskTypeRegistry.get_by_provider(TaskProvider.RUNNINGHUB)
#   TASK_TYPE_NAME_MAP    -> TaskTypeRegistry.get_name_map()
#   TASK_COMPUTING_POWER  -> TaskTypeRegistry.get_computing_power_map()
#   VIDEO_DRIVER_MAPPING  -> TaskTypeRegistry.get_driver_mapping()
#
# 查询单个任务类型：
#   TaskTypeRegistry.get(task_type_id)  -> TaskTypeConfig 对象
#

# 图生视频任务类型列表（已废弃）
IMAGE_TO_VIDEO_TYPES = TaskTypeRegistry.get_by_category(TaskCategory.IMAGE_TO_VIDEO)

# 图片编辑任务类型列表（已废弃）
IMAGE_EDIT_TYPES = TaskTypeRegistry.get_by_category(TaskCategory.IMAGE_EDIT)

# RunningHub 平台任务类型列表（已废弃）
RUNNINGHUB_TASK_TYPES = TaskTypeRegistry.get_by_provider(TaskProvider.RUNNINGHUB)

# RunningHub 上游并发超限（队列上限）错误码
# RunningHub 服务端在账号并发达上限时返回该 errorCode，判定为「上游拥堵」可重试错误，
# 触发自动延迟重试（不消耗用户重试次数、不退算力）
RUNNINGHUB_QUEUE_LIMIT_ERROR_CODE = '421'

# ==================== 视频高清修复（RunningHub OpenAPI v2 AI App） ====================
# AI App「视频高清放大」的 app id 与节点参数常量在驱动文件内维护
# （task/visual_drivers/video_enhance_runninghub_v1_driver.py，仅驱动使用）。
# 时长档位边界与 ffprobe 探测超时由提交端点与驱动共用，保留在此：
# ffprobe 探测后向上取整吸附到 [4, 15] 档，算力随档位递增
VIDEO_ENHANCE_MIN_DURATION_SECONDS = 4
VIDEO_ENHANCE_MAX_DURATION_SECONDS = 15
# ffprobe 探测视频时长的超时（秒），本地文件与远程 URL 共用
VIDEO_ENHANCE_PROBE_TIMEOUT_SECONDS = 15

# ==================== 视频生成时长 ====================
# 视频工具（enterprise/tools/video_tools.py::_resolve_video_duration_seconds）在调用方
# 未传时长、且模型既无 default_duration 也无 supported_durations 时的兜底时长（秒）；
# 与算力预估 power_confirm._resolve_estimate_duration 的末级兜底值保持一致
VIDEO_FALLBACK_DURATION_SECONDS = 5

# ==================== 视频编辑（AutoDL.Art H3 人物替换等） ====================
# 视频人物替换（minimax_h3_zm_titim）：duration 为输出时长（截取参考视频前 N 秒），
# 工作流合法区间 5-25 秒；参考视频超出 25s 时仅取前 N 秒，短于输出时长时
# 无参考段由模型自由发挥（上游文档口径）。分辨率仅 768p，竖/横跟随视频方向。
VIDEO_CHAR_REPLACE_MIN_DURATION_SECONDS = 5
VIDEO_CHAR_REPLACE_MAX_DURATION_SECONDS = 25
# 替换主体检测类型默认值（必须英文，上游对照表见工作流页；一次只填一种）
VIDEO_CHAR_REPLACE_DEFAULT_SUBJECT = 'person'
# 参考图槽位上限（ref_image_0 ~ ref_image_8）
VIDEO_CHAR_REPLACE_MAX_REF_IMAGES = 9

# RunningHub 上游拥堵自动重试的默认延迟（秒）
# 可通过动态配置 runninghub.upstream_congest_retry_delay 覆盖
RUNNINGHUB_UPSTREAM_CONGEST_RETRY_DELAY_DEFAULT = 30

# ==================== AutoDL.Art 阿里云万相3.0 转发 ====================
# AutoDL 将阿里云百炼万相3.0 API 透明转发到固定端点（无需业务空间 ID），
# 协议与 DashScope 版完全一致（X-DashScope-Async 异步 + output.task_id 轮询），
# 仅 base_url 与密钥来源（autodl_cheap.api_key）不同。路径拼接复用父类：
# 提交 = base + /services/aigc/video-generation/video-synthesis
# 查询 = base + /tasks/{task_id}
AUTODL_ALIYUN_WAN3_API_BASE = "https://www.autodl.art/api/v1/ali/api/v1"

# 调度循环（visual_task.process_task_with_retry）侧的 RunningHub 槽位常量
# 本地槽位表（runninghub_slots）已满时，把排队任务推后的时长（秒）：
# 只推迟 next_trigger，不计 try_count，不退算力
RUNNINGHUB_SLOT_FULL_RETRY_DELAY_SECONDS = 30
# 多密钥模式下传给 try_acquire_slot(max_slots=) 的「实际上限」：单密钥并发上限
# 已由 runninghub_key_pool.acquire_key() 检查，这里跳过全局槽位总数检查
RUNNINGHUB_SLOT_SKIP_GLOBAL_LIMIT = 999999

# ==================== 仙宫云自托管 ComfyUI（H3 参考生实现方） ====================
# 实例生命周期常量（XiangongyunInstanceManager 使用；金额/时长红线统一在本文件维护）
# 固定实例模式：xiangongyun.instance_uuid 指向常驻实例（镜像 fec1c28f-8408-4a4e-bf2a-b943d581a1e6），
# 驱动按需 boot / 空闲自动 shutdown_release_gpu，不销毁实例
XGY_BOOT_TIMEOUT_SECONDS = 180          # 开机等待上限（实测 ~90s 进入 running）
XGY_COMFYUI_READY_TIMEOUT_SECONDS = 120  # ComfyUI /system_stats 就绪等待上限（开机后服务自启）
XGY_INSTANCE_STATUS_CACHE_SECONDS = 30  # 实例状态缓存 TTL（避免逐任务打平台 API）
XGY_IDLE_CHECK_INTERVAL_SECONDS = 60    # 空闲看门狗轮询间隔
XGY_IDLE_SHUTDOWN_MINUTES_DEFAULT = 10  # 空闲关机默认阈值（可被动态配置 xiangongyun.idle_shutdown_minutes 覆盖）
XGY_COMFYUI_PORT = 8188                 # ComfyUI 容器公网端口（地址公式 https://{uuid}-{port}.container.x-gpu.com）
XGY_STATUS_POLL_INTERVAL_SECONDS = 5    # 开机/就绪轮询步长
XGY_SUBMIT_TIMEOUT_SECONDS = 60         # 提交/上传素材单请求超时
# 素材上传到实例的重试次数与退避基数：AutoDL 公网代理上传大文件偶发中途连接重置
# （2026-12-01 实测：同一张 2MB 参考图一次 45s 被 reset、一次 3.3s 成功），单次失败
# 会让整个任务落终态。重试是幂等的（文件名固定 + overwrite=true，不产生孤儿文件）。
XGY_UPLOAD_MAX_ATTEMPTS = 3             # 单件素材上传最大尝试次数（含首次）
XGY_UPLOAD_RETRY_DELAY_SECONDS = 2      # 第 N 次失败后等待 base×N 秒再试
XGY_HISTORY_POLL_TIMEOUT_SECONDS = 30   # 历史查询单请求超时
XGY_RESULT_DOWNLOAD_TIMEOUT_SECONDS = 120  # 成片从实例下载超时（5s 片 ~1.5MB）
XGY_QUEUE_POLL_TIMEOUT_SECONDS = 30     # 队列查询单请求超时（/queue 与 history 同级）
# 轮询判死常量：ComfyUI 的 queue/history 均为内存态，服务重启即清零；
# 「实例 running 但 8188 网关 5xx」= ComfyUI 进程死亡（平台不会自愈拉起）。
# 连续 N 轮（轮询退避间隔下约数分钟）确认缺失/5xx/实例非 running 才判 FAILED，
# 防毫秒级竞态与平台 API 抖动误杀；任何未预见失败模式由绝对时限兜底，
# 保证智剧通最迟 MAX_AGE 内必见终态（720P 冷启动全程约 10 分钟，默认 30 分钟留足余量）。
XGY_DEAD_CONFIRM_ROUNDS = 2             # 判死连续确认轮数（missing / 网关 5xx / 实例非 running）
XGY_TASK_MAX_AGE_SECONDS = 1800         # 提交成功后任务绝对时限（超时判 FAILED「生成超时」）

# 仙宫云实现方全集（ai_tools.implementation 的 int id）：
# 128=参考生 ref2v、129=图生 i2v、130=首帧参考混合 kfref、131=数字人固定镜头 dh。
# 视频调度双队列（visual_task.generate_video_task / generate_video_xgy_task）与
# 提交失败拥堵判定均按本集合分流——新增仙宫云实现方必须登记到这里，否则任务
# 会被普通队列拿走（普通队列会在驱动 init 阶段失败）或漏掉 XGY 拥堵回队逻辑。
XIANGONGYUN_IMPLEMENTATION_IDS = frozenset({
    DriverImplementationId.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1,
    DriverImplementationId.MINIMAX_H3_I2V_XIANGONGYUN_V1,
    DriverImplementationId.MINIMAX_H3_KEYFRAME_REF_XIANGONGYUN_V1,
    DriverImplementationId.DIGITAL_HUMAN_MINIMAX_H3_XIANGONGYUN_V1,
})

# 优云智算（Compshare）实现方全集：132=参考生 ref2v、133=图生 i2v、
# 134=首帧参考混合 kfref、135=数字人固定镜头 dh。登记口径同仙宫云
# （双队列分流/拥堵回队，见 SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS）。
COMPSHARE_IMPLEMENTATION_IDS = frozenset({
    DriverImplementationId.MINIMAX_H3_REFERENCE_COMPSHARE_V1,
    DriverImplementationId.MINIMAX_H3_I2V_COMPSHARE_V1,
    DriverImplementationId.MINIMAX_H3_KEYFRAME_REF_COMPSHARE_V1,
    DriverImplementationId.DIGITAL_HUMAN_MINIMAX_H3_COMPSHARE_V1,
})

# AutoDL Pro 自托管 ComfyUI 实现方全集：136=参考生 ref2v、137=图生 i2v。登记口径同仙宫云
# （双队列分流/拥堵回队，见 SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS）。
AUTODL_PRO_IMPLEMENTATION_IDS = frozenset({
    DriverImplementationId.MINIMAX_H3_REFERENCE_AUTODL_PRO_V1,
    DriverImplementationId.MINIMAX_H3_I2V_AUTODL_PRO_V1,
})

# 自托管 ComfyUI 实现方全集（仙宫云 ∪ 优云智算 ∪ AutoDL Pro）：视频调度双队列
# （visual_task.generate_video_task / generate_video_xgy_task）与提交失败
# 拥堵回队判定按本集合分流——新增自托管实现方（如 AutoDL 池）必须登记进
# SELF_HOSTED 集合（其 provider 专属集合仅用于 provider 自身的聚合查询）。
SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS = (
    XIANGONGYUN_IMPLEMENTATION_IDS | COMPSHARE_IMPLEMENTATION_IDS
    | AUTODL_PRO_IMPLEMENTATION_IDS
)

# 通用自托管 ComfyUI 实例池（平台 adapter 只负责生命周期 API 与地址解析）
COMFYUI_INSTANCE_POOL_MAX = 8                    # 全池实例上限（包含成员 0）
COMFYUI_POOL_STRATEGY_LEAST_BUSY = "least_busy"
COMFYUI_POOL_STRATEGY_ROUND_ROBIN = "round_robin"
COMFYUI_INSTANCE_CIRCUIT_FAIL_THRESHOLD = 3      # 连续基础设施失败达到阈值后熔断
COMFYUI_INSTANCE_CIRCUIT_COOLDOWN_SECONDS = 60   # 首次熔断冷却
COMFYUI_INSTANCE_CIRCUIT_MAX_COOLDOWN_SECONDS = 1800  # 半开失败指数退避封顶
COMFYUI_INSTANCE_BUSY_COOLDOWN_SECONDS = 30      # ComfyUI 队列拥堵冷却（与熔断独立）
# 空闲看门狗区分「队列繁忙」与「服务探不通」：探不通不刷新 last_activity，
# 连续 N 次（N×idle_check_interval）仍不可达 → 判定服务已死，直接关机止烧。
# 2026-12-01 事故：平台 running 但实例内 ComfyUI 未启动，旧逻辑把探不通当繁忙，
# 实例永远不关机（¥1.68/时空烧）。
COMFYUI_INSTANCE_UNREACHABLE_SHUTDOWN_TICKS = 3
XGY_POOL_CONFIG_LOCK_TIMEOUT_SECONDS = 10        # Admin 跨进程池配置变更锁等待上限

# 一键开通（admin 粘贴用户自己的仙宫云 Token 自动 deploy 公开镜像，费用归属该用户）
# deploy 是异步操作：响应用户提交 → 返回实例 id → 镜像拉取数分钟（部署期间不计费）→ running
# ⚠️ data_center_id 必传（2026-11-23 实测）：缺省时平台报误导性"可用GPU不足"，
#    dc=1（浙江一区）实测有货——此前两天 544 次"无货"全是此参数缺失所致
# 下面四项是默认值，可被动态配置 xiangongyun.provision.{gpu_model,data_center_id,image,image_type}
# 覆盖（后台「系统配置」可改，热更新，换镜像/机型不需要改代码发版）。
XGY_PROVISION_DATA_CENTER_ID = 1                     # 数据中心（1=浙江一区，H3 镜像所在区）
XGY_PROVISION_GPU_MODEL = "NVIDIA GeForce RTX 4090 D"  # 默认档位（24G 显存，¥1.59/时）；须用平台长格式卡名
XGY_PROVISION_GPU_COUNT = 1
XGY_PROVISION_IMAGE = "fec1c28f-8408-4a4e-bf2a-b943d581a1e6"  # 默认镜像（ComfyUI 0.43.2 + H3 四模型，69.91GB；仅支持参考生/首帧参考）
XGY_PROVISION_IMAGE_TYPE = "community"               # public | community | private
XGY_PROVISION_NAME_PREFIX = "zjt-auto-provision"       # 实例名前缀（拼接部署日期便于控制台辨认）
XGY_PROVISION_DEPLOY_TIMEOUT_SECONDS = 30              # deploy 单请求超时（异步接口应秒回）
# 切换到全工作流镜像 10dce1bb-da11-47b0-b8ce-89e1485a6ae9（ref2v/kfref/i2v/dh，173.7GB，
# 2026-11-25 构建）：把后台配置 xiangongyun.provision.image / image_type 改掉即可。两个前置条件：
# ① 须先在仙宫云控制台把它分享为社区镜像——一键开通用的是终端用户自己的 Token，私有镜像
#    别人部署不了；② 默认的 24G 档跑不了 i2v（主机内存 OOM 会杀掉 ComfyUI 进程且不自恢复，
#    实例瘫到重启），需先有 i2v 准入保护；ref2v/kfref/dh 在该档已实测可用。
#    详见 docs/video/xiangongyun_h3_workflows.md 第六、七节。


# ==================== AutoDL Pro 自托管 ComfyUI（H3 参考生实现方） ====================
# 实例生命周期常量（AutodlProInstanceManager 使用；金额/时长红线统一在本文件维护）。
# 载体必须是"容器实例 Pro"（普通容器实例无开放 API，见官方 instance_pro 对比页）；
# 固定实例模式：autodl_pro.instance_uuid 指向常驻实例，驱动按需 power_on / 空闲自动
# power_off，不销毁实例。平台契约：https://www.autodl.com/docs/instance_pro_api/。
# ⚠️ 与仙宫云的关键差异：AutoDL 欠费不会自动停机（余额 0 继续扣，欠超 50 元才可能删数据），
# 且无平台级"GPU 闲置自动关机"——防烧穿靠 ①开机前余额闸门 ②空闲看门狗（唯一关机来源）。
# 2026-12-01 起镜像**不再内置实例内自杀守护**（旧 /root/autodl_idle_shutdown.py 已改为
# 停用存根）：避免双重关机语义，代价是智剧通进程死亡时实例不会自行关机。
AUTODL_PRO_BOOT_TIMEOUT_SECONDS = 240            # 开机等待上限（Pro 存算分离，首次含镜像挂载；待实测校准）
AUTODL_PRO_COMFYUI_READY_TIMEOUT_SECONDS = 180   # ComfyUI /system_stats 就绪等待上限
AUTODL_PRO_INSTANCE_STATUS_CACHE_SECONDS = 30    # 实例状态/ComfyUI 公网地址缓存 TTL
AUTODL_PRO_IDLE_CHECK_INTERVAL_SECONDS = 60      # 空闲看门狗轮询间隔
AUTODL_PRO_IDLE_SHUTDOWN_MINUTES_DEFAULT = 10    # 空闲关机默认阈值（可被 autodl_pro.idle_shutdown_minutes 覆盖）
AUTODL_PRO_STATUS_POLL_INTERVAL_SECONDS = 5      # 开机/就绪轮询步长
AUTODL_PRO_COMFYUI_PORT = 6006                   # ComfyUI 公网映射端口（平台仅 6006/6008 有公网域名映射，任意端口需企业认证）
AUTODL_PRO_MIN_BALANCE_YUAN_DEFAULT = 2.0        # 余额防护阈值（元，可被 autodl_pro.min_balance_yuan 覆盖；≤0 视为禁用闸门）
AUTODL_PRO_BALANCE_API_DIVISOR = 1000            # 平台余额字段 assets 除以该值 = 元（官方文档原文口径）
AUTODL_PRO_BALANCE_ALERT_THROTTLE_SECONDS = 300  # 余额告警节流（避免看门狗每分钟重复上报）
# power_on 附带启动命令：镜像内约定 /root/autodl_start.sh 幂等拉起 ComfyUI(6006 端口) + 空闲自杀守护。
# 官方语义：start_command 开机后执行、失败不关机、会覆盖创建时的设置——固定传镜像内脚本路径保证确定性。
# ⚠️ 只有 create/power_on 能带 start_command；控制台手动开机走的是实例上持久化的启动命令
#   （控制台新建时未填则为空）→ 平台状态 running 但实例内无服务（2026-12-01 事故）。
#   驱动因此增加 SSH 兜底：地址可达性探活失败时直接 SSH 执行本命令（幂等入口，见 _ensure_service_started）。
AUTODL_PRO_START_COMMAND = "bash /root/autodl_start.sh"
# SSH 兜底拉起（snapshot 的 ssh_command/root_password，无需新配置项）：同一实例两次拉起尝试
# 的最小间隔，避免就绪轮询窗口内反复 SSH。
AUTODL_PRO_SSH_START_RETRY_COOLDOWN_SECONDS = 60
AUTODL_PRO_SSH_CONNECT_TIMEOUT_SECONDS = 15      # SSH 连接/横幅/鉴权各阶段超时
AUTODL_PRO_SSH_COMMAND_TIMEOUT_SECONDS = 60      # 单条启动命令执行上限（脚本内后台起服务，应秒回）

# ==================== 智剧一键通（任务式托管 API，H3 四能力） ====================
# 独立项目，由第三方供应商实现；契约见docs/drivers/《对外接口文档-智剧一键通H3视频接口.md》。
# 形态：提交 POST {base}/v1/h3/tasks → 轮询 GET {base}/v1/h3/tasks/{task_id}，
# 素材一律传公网 HTTPS URL（我方七牛 CDN），成片 URL 短时效（SUCCESS 后由 download_queue 转存）。
# 无实例池/无 ComfyUI 细节：base_url 走配置文件（yijiantong.base_url，后台不暴露），
# 刻意**不设兜底默认域名**——留空时驱动在提交阶段报明确配置错误，避免静默打到错误地址。
YIJIANTONG_TASKS_PATH = "/v1/h3/tasks"          # 提交与查询（查询拼 /{task_id}）统一路径前缀
YIJIANTONG_SUBMIT_TIMEOUT_SECONDS = 60          # 提交单请求超时（含素材 URL 校验，供应商侧可能同步拉取素材）
YIJIANTONG_STATUS_POLL_TIMEOUT_SECONDS = 30     # 状态查询单请求超时
YIJIANTONG_TASK_MAX_AGE_SECONDS = 1800          # 提交成功后任务绝对时限（超时判 FAILED「生成超时」，口径同自托管）
YIJIANTONG_MAX_REFERENCE_IMAGES = 9             # 参考生视频图片槽上限（ref_image_0..8）
YIJIANTONG_MAX_REFERENCE_AUDIOS = 3             # 参考生视频音频槽上限（ref_audio_0..2）
YIJIANTONG_MAX_KEYFRAME_REF_PICTURES = 6        # 首帧参考混合图片槽上限（picture_1..6：P1/P6 锚点 + P2-P5 参考）
YIJIANTONG_MAX_KEYFRAME_REF_AUDIOS = 2          # 首帧参考混合音频槽上限（audio_1..2）
YIJIANTONG_CHAR_REPLACE_PROMPT_MAX_CHARS = 2048  # 人物替换提示词长度上限（上游内置替换提示词，仅增量描述）
# 人物替换分辨率：仅 768p 竖/横两档（跟随参考视频方向，端点 ffprobe 探测后写入 extra_config）
YIJIANTONG_CHAR_REPLACE_RESOLUTION_EXTRA_KEY = 'char_replace_resolution'
YIJIANTONG_CHAR_REPLACE_RESOLUTION_VALUES = ('768p竖', '768p横')
YIJIANTONG_CHAR_REPLACE_RESOLUTION_DEFAULT = '768p竖'
# 参考生「真人质感（去油腻）」LoRA（fal/MiniMax-H3-Realism-People-LoRA）：强度走动态配置
# yijiantong.realism_lora_strength（0 / 非法 = 关闭；建议 0.6，1.0 质感最强但脸型略收窄、镜头偏特写）。
# LoraLoaderModelOnly 节点与触发词（r34l1sm）由网关拼接，我方只在契约支持的 capability 下透传强度；
# 不传 = 不启用（旧网关不认该字段会 400，所以发布顺序必须是网关先升级）。
YIJIANTONG_REALISM_LORA_FIELD = 'realism_lora_strength'          # 契约字段名
YIJIANTONG_REALISM_LORA_CAPABILITIES = ('reference_to_video',)   # 契约仅参考生支持（其它能力带该字段网关返 400）
YIJIANTONG_REALISM_LORA_STRENGTH_MAX = 1.0                       # 强度上限（超出钳制并告警）

# ==================== 优云智算（Compshare）自托管 ComfyUI（H3 四工作流） ====================
# 实例生命周期常量（CompshareInstanceManager 使用）。优云智算是 UCloud 旗下 GPU 云
# （api.compshare.cn，Region cn-wlcb），Postpay 按小时后付费、关机不收计算费；凭据是
# 控制台「账户中心 → API 密钥」的公钥/私钥对（非裸 token）。调研与 E2E 记录见
# docs/video/compshare_h3_deployment.md（2026-11-25 实测）。
COMPSHARE_BOOT_TIMEOUT_SECONDS = 300            # 开机等待上限（含平台 Starting→Running 轮询）
COMPSHARE_COMFYUI_READY_TIMEOUT_SECONDS = 180   # ComfyUI /system_stats 就绪等待上限
COMPSHARE_INSTANCE_STATUS_CACHE_SECONDS = 30    # 实例状态/ComfyUI 公网地址缓存 TTL
COMPSHARE_IDLE_CHECK_INTERVAL_SECONDS = 60      # 空闲看门狗轮询间隔
COMPSHARE_IDLE_SHUTDOWN_MINUTES_DEFAULT = 10    # 空闲关机默认阈值（可被 compshare.idle_shutdown_minutes 覆盖）
COMPSHARE_STATUS_POLL_INTERVAL_SECONDS = 5      # 开机/就绪轮询步长
COMPSHARE_COMFYUI_PORT = 8188                   # ComfyUI 端口（地址 = http://{公网IP}:8188，无域名公式）
COMPSHARE_SSH_PORT = 23                         # SSH 端口（平台固定 23，不是 22；root 密码登录）
# 自托管实例供应商 → ComfyUI 端口注册表（地址解析/端口放行统一引用，禁止散落硬编码端口）。
# TODO(后续)：优云智算平台默认防火墙仅放行 8888（8188 被拦截且 uhost 型无官方放行接口，
# 见 docs/drivers/compshare_comfyui_api_config.md 已知限制 1），后续把 compshare 默认启动
# 端口切到 8888——涉及镜像启动脚本 COMPSHARE_START_COMMAND、地址解析、端口放行三处，
# 切完只需把 COMPSHARE_COMFYUI_PORT 改为 8888，即可免控制台手动放行。
SELF_HOSTED_PROVIDER_COMFYUI_PORTS = {
    "xiangongyun": XGY_COMFYUI_PORT,       # 8188（地址公式 https://{uuid}-{port}.container.x-gpu.com）
    "compshare": COMPSHARE_COMFYUI_PORT,   # 当前 8188；后续切 8888（平台默认防火墙放行口）
    "autodl_pro": AUTODL_PRO_COMFYUI_PORT, # 6006（平台仅 6006/6008 有公网域名映射）
}
COMPSHARE_REGION_DEFAULT = "cn-wlcb"            # 默认地域（华北二）
COMPSHARE_ZONE_DEFAULT = "cn-wlcb-01"           # 默认可用区（华北二A；社区镜像仅此区可部署）
COMPSHARE_PROJECT_ID_DEFAULT = ""              # 项目 ID 默认留空（SDK 用凭据所属账号的默认项目；多账号换钥无需改代码，可被 compshare.project_id 覆盖）
# 镜像内社区镜像不自启 ComfyUI（容器 sleep infinity）：开机后 SSH 执行该脚本拉起
# （脚本先 pkill 再启动——重启式，必须在 8188 未就绪时才允许调用，见管理器幂等闸门）
COMPSHARE_START_COMMAND = "bash /root/start_comfy.sh"
COMPSHARE_SSH_COMMAND_TIMEOUT_SECONDS = 60      # SSH 拉起单命令超时
COMPSHARE_API_TIMEOUT_SECONDS = 30              # 平台 API 单请求超时
COMPSHARE_PROVISION_TIMEOUT_SECONDS = 60        # 一键开通 create 单请求超时（异步接口应秒回）
# 一键开通默认机型档（2026-11-26 按产品口径定为 4090 24G：产品绝大部分是参考生，
# 24G 显存够用；i2v 需要时后台把 compshare.provision.gpu_type 改成 4090_48G）。
# 4090 24G 档单卡 CPU 16 核、内存 64–94G 可选（DescribeAvailableCompShareInstanceTypes
# 2026-11-26 实测），内存取区间上限 94G=96256MB——最接近已通过 E2E 的 96G 内存配置，
# i2v 的约束主要在主机内存（≥80G）。可被 compshare.provision.* 动态配置覆盖。
# 参数名注意：create 收 GPU（大写），价格接口才是 Gpu。
COMPSHARE_PROVISION_MACHINE_TYPE = "G"
COMPSHARE_PROVISION_GPU_TYPE = "4090"
COMPSHARE_PROVISION_GPU_COUNT = 1
COMPSHARE_PROVISION_CPU = 16                    # 4090 各档位单卡 16 核（2026-11-25/26 实测）
COMPSHARE_PROVISION_MEMORY_MB = 96256           # 94G 主机内存（4090 24G 档区间 64–94G 上限）
COMPSHARE_PROVISION_DISK_SIZE_GB = 300          # 系统盘 300G（¥0.09/时；镜像 190G + 模型余量）
COMPSHARE_PROVISION_DISK_TYPE = "CLOUD_SSD"
COMPSHARE_PROVISION_CHARGE_TYPE = "Postpay"     # 按小时后付费：关机不收计算费
COMPSHARE_PROVISION_LOGIN_MODE = "Password"
COMPSHARE_PROVISION_IMAGE_ID = "compshareImage-1y50vmx6jtie"  # 社区镜像：ComfyUI 0.43.2 + H3 四模型（minimax-h3-4in1-comfyui-0432）
COMPSHARE_PROVISION_NAME_PREFIX = "zjt-auto-compshare"         # 实例名前缀（拼接部署日期便于控制台辨认）

# ==================== RunningHub 密钥池 / 熔断 ====================
# 密钥池相关常量说明：
#   密钥配置与运行态全部复用 system_config 动态配置（config_key 前缀 runninghub.key.{N}.*）
#   index 含义：0 = 全局兜底密钥(runninghub.api_key)，1~N = 密钥池第 N 个密钥
RUNNINGHUB_KEY_POOL_MAX = 10  # 密钥池最多支持的密钥数量
RUNNINGHUB_GLOBAL_KEY_INDEX = 0  # 全局兜底密钥的 index（对应 runninghub.api_key）

# 密钥运行态 circuit_status 取值
RUNNINGHUB_KEY_STATUS_ENABLED = 1       # 正常可用
RUNNINGHUB_KEY_STATUS_DISABLED = 0      # 手动停用（enabled=false，不参与分配）
RUNNINGHUB_KEY_STATUS_CIRCUIT_OPEN = -1  # 熔断中（连续失败达阈值，冷却期内不参与分配）
RUNNINGHUB_KEY_STATUS_HALF_OPEN = -2    # 半开探测（冷却到期，允许少量探测请求验证恢复）

# 熔断参数（均可在 default_configs.py 注册为可编辑配置后热更新）
RUNNINGHUB_KEY_CIRCUIT_FAIL_THRESHOLD = 5       # 连续失败多少次触发熔断
RUNNINGHUB_KEY_CIRCUIT_COOLDOWN_SECONDS = 300   # 熔断初始冷却（秒）
RUNNINGHUB_KEY_CIRCUIT_MAX_COOLDOWN_SECONDS = 1800  # 冷却封顶（30 分钟，半开探测失败后指数退避）
RUNNINGHUB_KEY_HALF_OPEN_PROBE_LIMIT = 1        # 半开状态下同时允许的探测请求数

# 拥堵冷却参数（421 上游并发超限）
# 与熔断独立：熔断管「key 坏」（鉴权/参数错误），冷却管「账号忙」（421 并发满），互不干扰
# 可通过动态配置 runninghub.key_pool.congest_cooldown_seconds 热更新
RUNNINGHUB_KEY_CONGEST_COOLDOWN_SECONDS = 90    # 拥堵密钥冷却时长（秒）

# 密钥类型（config_key = runninghub.key.{N}.key_type）
#   standard = 普通密钥：并发小、便宜，平时参与正常轮换分配
#   wallet   = 钱包密钥：并发大、按量计费较贵，仅在所有普通密钥并发占满时兜底使用
RUNNINGHUB_KEY_TYPE_STANDARD = 'standard'
RUNNINGHUB_KEY_TYPE_WALLET = 'wallet'
RUNNINGHUB_KEY_TYPES = (RUNNINGHUB_KEY_TYPE_STANDARD, RUNNINGHUB_KEY_TYPE_WALLET)

# 任务类型名称映射（已废弃）
TASK_TYPE_NAME_MAP = TaskTypeRegistry.get_name_map()

# 注意：以下状态类用于不同的数据库表，数值含义有差异，请勿混用：
# - AIToolStatus: ai_tools 表（图片/视频生成任务）
# - TaskStatus: tasks 表（定时任务队列）
# - GridImageTaskStatus: grid_image_tasks 表（宫格生图任务，独有 TIMEOUT/CANCELLED/DOWNLOAD_FAILED 状态）
# - AIAudioStatus: ai_audio 表（音频/TTS 生成任务）
# - ComposeJobStatus: compose_jobs 表（数字人分段拼接编排，纯编排不涉及计费）
#
# 数值对比：
#                  PENDING/QUEUED  PROCESSING  COMPLETED  FAILED  特有状态
# AIToolStatus:    0               1           2          -1      SYNC_QUEUED(3), WAITING_PARAM_PREPARE(4), WAITING_BEFORE_FINISH(5)
# TaskStatus:      0               1           2          -1      SYNC_QUEUED(3), WAITING_PARAM_PREPARE(4), WAITING_BEFORE_FINISH(5)
# GridImageTaskStatus: 0           1           2          -1      TIMEOUT(-2), CANCELLED(-3), DOWNLOAD_FAILED(-4)
# AIAudioStatus:   0               1           2          -1      （无特有状态）
# ComposeJobStatus: 0(PENDING)    1(COMPOSING) 2         -1      （无特有状态）

class AIToolStatus:
    """AI工具任务状态（用于 ai_tools 表，跟踪图片/视频生成任务）"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'PENDING': '未处理',
        'PROCESSING': '正在处理',
        'SYNC_QUEUED': '已提交到同步任务进程池',
        'FAILED': '处理失败',
        'COMPLETED': '处理完成',
        'WAITING_PARAM_PREPARE': '等待参数预处理',
        'WAITING_BEFORE_FINISH': '等待结束前处理',
        'DOWNLOADING': '结果下载中',
        'CANCELLED': '用户取消（排队阶段）',
    }
    PENDING = 0
    PROCESSING = 1
    SYNC_QUEUED = 3
    FAILED = -1
    COMPLETED = 2
    WAITING_PARAM_PREPARE = 4
    WAITING_BEFORE_FINISH = 5
    DOWNLOADING = 6
    CANCELLED = -2


class ComposeJobStatus:
    """数字人分段拼接编排状态（用于 compose_jobs 表，纯编排不涉及计费）"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'PENDING': '待拼接',
        'COMPOSING': '拼接中',
        'COMPLETED': '拼接完成',
        'FAILED': '拼接失败',
    }
    PENDING = 0
    COMPOSING = 1
    COMPLETED = 2
    FAILED = -1


class TaskStatus:
    """任务状态（用于 tasks 表，跟踪定时任务队列）"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'QUEUED': '队列中',
        'PROCESSING': '处理中',
        'SYNC_QUEUED': '已提交到同步任务进程池',
        'COMPLETED': '处理完成',
        'FAILED': '处理失败',
        'WAITING_PARAM_PREPARE': '等待参数预处理',
        'WAITING_BEFORE_FINISH': '等待结束前处理',
        'CANCELLED': '用户取消（排队阶段）',
    }
    QUEUED = 0
    PROCESSING = 1
    SYNC_QUEUED = 3
    COMPLETED = 2
    FAILED = -1
    WAITING_PARAM_PREPARE = 4
    WAITING_BEFORE_FINISH = 5
    CANCELLED = -2


class GridImageTaskStatus:
    """宫格生图任务状态（用于 grid_image_tasks 表，独有 TIMEOUT(-2)/CANCELLED(-3)/DOWNLOAD_FAILED(-4) 状态）"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'QUEUED': '队列中',
        'PROCESSING': '处理中',
        'COMPLETED': '完成',
        'FAILED': '失败',
        'TIMEOUT': '超时',
        'CANCELLED': '取消',
        'DOWNLOAD_FAILED': '下载失败',
    }
    QUEUED = 0
    PROCESSING = 1
    COMPLETED = 2
    FAILED = -1
    TIMEOUT = -2
    CANCELLED = -3
    DOWNLOAD_FAILED = -4


class AIAudioStatus:
    """AI音频任务状态（用于 ai_audio 表，跟踪 TTS/音频生成任务，无特有状态）"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'PENDING': '未处理',
        'PROCESSING': '处理中',
        'FAILED': '处理失败',
        'COMPLETED': '处理完成',
    }
    PENDING = 0
    PROCESSING = 1
    FAILED = -1
    COMPLETED = 2



# 向后兼容别名 - AI Tools 状态
AI_TOOL_STATUS_PENDING = AIToolStatus.PENDING
AI_TOOL_STATUS_PROCESSING = AIToolStatus.PROCESSING
AI_TOOL_STATUS_FAILED = AIToolStatus.FAILED
AI_TOOL_STATUS_COMPLETED = AIToolStatus.COMPLETED
AI_TOOL_STATUS_SYNC_QUEUED = AIToolStatus.SYNC_QUEUED
AI_TOOL_STATUS_WAITING_PARAM_PREPARE = AIToolStatus.WAITING_PARAM_PREPARE
AI_TOOL_STATUS_WAITING_BEFORE_FINISH = AIToolStatus.WAITING_BEFORE_FINISH
AI_TOOL_STATUS_DOWNLOADING = AIToolStatus.DOWNLOADING
AI_TOOL_STATUS_CANCELLED = AIToolStatus.CANCELLED

# 排队阶段可取消的 ai_tools 状态集合（尚未调用主生成上游接口）：
#   PENDING(0)             调度队列等待提交。取消接口立即 CAS 到 CANCELLED 并退款。
#   SYNC_QUEUED(3)         已入同步进程池队列、worker 尚未执行。同上，立即取消。
#   WAITING_PARAM_PREPARE(4) 预处理流水线中。步骤尚未 PROCESSING 时立即取消；
#     已有步骤在途时只记 cancel_requested=1，该步骤结束后再落 CANCELLED 并退款。
# 开工/推进闸门（0→1、3→1、4→0 等）附加 AND cancel_requested = 0。
# 状态迁移走 AIToolsModel.transition_status，字段更新走 update_only_fields（不接受 status）。
AI_TOOL_CANCELLABLE_STATUSES = (
    AI_TOOL_STATUS_PENDING,
    AI_TOOL_STATUS_SYNC_QUEUED,
    AI_TOOL_STATUS_WAITING_PARAM_PREPARE,
)

# 非终态（活跃）ai_tools 状态集合：调度器把任务标记为 FAILED（过期/超最大重试等）
# 时必须以此集合做条件更新（CAS），避免覆盖用户刚写入的 CANCELLED 终态。
AI_TOOL_ACTIVE_STATUSES = (
    AI_TOOL_STATUS_PENDING,
    AI_TOOL_STATUS_PROCESSING,
    AI_TOOL_STATUS_SYNC_QUEUED,
    AI_TOOL_STATUS_WAITING_PARAM_PREPARE,
    AI_TOOL_STATUS_WAITING_BEFORE_FINISH,
    AI_TOOL_STATUS_DOWNLOADING,
)

# 非终态（活跃）tasks 状态集合：补齐调度状态（ai_tools 已终态、tasks 还停在
# 活跃态）时以此集合做条件更新（CAS）。
# ⚠️ 不可用调度循环的快照状态（task.status）当 CAS 前置条件：快照是循环开始
# 时的读值，期间可能已被别的 worker 改成另一个活跃态，用它做前置条件会 CAS
# 不命中，tasks 状态永远补不上，任务卡在非终态、槽位不释放。
TASK_STATUS_ACTIVE_STATUSES = (
    TaskStatus.QUEUED,
    TaskStatus.PROCESSING,
    TaskStatus.SYNC_QUEUED,
    TaskStatus.WAITING_PARAM_PREPARE,
    TaskStatus.WAITING_BEFORE_FINISH,
)

# 取消落库后的用户可见文案。退款未完成时写入 message，轮询/重载据此展示，
# 不再把「算力已退还」写死。补偿任务退款成功后，若消息仍是待退款文案，改回已取消文案。
CANCELLED_BY_USER_MESSAGE = "任务已被用户取消"
CANCEL_REFUND_PENDING_MESSAGE = "任务已取消（退款处理中，如未到账请联系客服）"

# 失败/取消后退款补偿：只处理近期、有扣费流水、且没有 refund-{原流水} 的任务。
# 无 transaction_id 的任务不进入补偿（静态价兜底可能给从未扣费的任务加钱）。
REFUND_COMPENSATION_LOOKBACK_DAYS = 7
REFUND_COMPENSATION_BATCH_LIMIT = 50
REFUND_COMPENSATION_INTERVAL_HOURS = 1
# 对账告警窗口：lookback 窗口（7 天）会把长期未结算项静默甩出监控，
# 每日按此宽窗口统计一次未结算数，>0 打 WARNING（生产环境曾靠它才发现沉默积压）
REFUND_COMPENSATION_RECONCILIATION_LOOKBACK_DAYS = 90


# ===== 视觉任务调度退避封顶 =====
# calculate_next_retry_delay 按 3 * 2^(try_count-1) 爬坡，封顶此值。
# RUNNING 轮询与失败重试共用：上游任务完成到被调度器发现之间的空窗最坏 = 此封顶值
# （360s 时代实测成片跑完后最久 195s+ 才被发现，分镜长时间停在「生成中」）。
VIDEO_TASK_RETRY_DELAY_MAX_SECONDS = 96


# ===== 提交阶段「请求未送达」失败的快速判失败上限 =====
# 提交时连供应商都没连上（DNS 解析失败 / 连接被拒 / 连接超时）：HTTP 请求还没写出，
# 上游不可能受理，结果确定。此类失败在 tasks.submit_retry_count 单独计数，连续达到
# 该上限即按明确失败收口（企业版可切换实现方），不再占用 try_count——那是 RUNNING
# 轮询与失败重试共用的调度轮次预算（max_retry_count=30 轮、退避封顶 96s ≈ 41 分钟），
# 是给「已提交、等结果」用的。
# 2026-12-20 生产 DNS 故障：单次提交 0.13s 即失败，79 个任务却各空等 43 分钟才判失败。
TASK_SUBMIT_RETRY_COUNT_DEFAULT = 3
# 支持管理后台热更新（system_config: task_queue.submit_retry_count），此为合法区间钳制边界。
# 上限与 max_retry_count 默认值对齐：提交失败次数没有理由超过调度轮次预算。
TASK_SUBMIT_RETRY_COUNT_MIN = 1
TASK_SUBMIT_RETRY_COUNT_MAX = 30


# ===== 智能体 CLI 直接生图接口（POST /api/agent-auth/generate-image）=====
# 用户从首页「智能体连接」弹窗复制的 CLI 信息（含 agent_token）可直接调用本接口生图。
# 服务端编排见 services/agent_image_service.py + api/agent_auth.py；文档见
# docs/backend/agent_image_generation_api.md
AGENT_CLI_IMAGE_POLL_INTERVAL_SECONDS = 3   # wait=true 时的 ai_tools 轮询间隔（秒）
AGENT_CLI_IMAGE_WAIT_TIMEOUT_SECONDS = 180  # wait=true 的同步等待上限（秒），超时返回 submitted 供继续轮询
AGENT_CLI_IMAGE_MAX_COUNT = 4               # 单次生成图片张数上限（与前端文生图一致）
# 连接信息是弹窗复制的短文本（约数 KB）。超限直接 422，避免未鉴权路由上的配平扫描吃满线程。
AGENT_CLI_CONNECTION_INFO_MAX_CHARS = 8192


# ===== 下载队列（download_queue）解耦配置 =====
# visual_task 主循环检测到上游生成完成后，不再同步 await 分钟级下载，而是把下载意图
# 写入 download_queue 表、状态置 DOWNLOADING，由独立 job download_queue_worker 异步消费。
# 详见 docs/backend/download_queue_decouple.md
DOWNLOAD_POLL_INTERVAL = 5                    # 消费者 job 轮询间隔（秒）
DOWNLOAD_DISPATCHER_CONCURRENCY = 6           # 单批并发下载数（asyncio.gather）
DOWNLOAD_MAX_BATCHES_PER_TICK = 20            # 单次 job 最多处理批数，防 while 无界阻塞（M2）
DOWNLOAD_PER_ATTEMPT_TIMEOUT = 300            # 单次下载外层 wait_for 超时（秒）
DOWNLOAD_LEASE_SECONDS = 1200                 # 抢占租约（秒）。⚠️硬约束：必须 > DOWNLOAD_PER_ATTEMPT_TIMEOUT，否则正在跑的下载会被下个 tick 误回收导致重复处理（M3）
DOWNLOAD_MAX_TRY = 3                          # 单条下载最大尝试次数（达上限后用 remote_url 兜底 COMPLETED，H3）
DOWNLOAD_BACKOFF_SECONDS = (20, 60, 180)      # 重试指数退避（秒），按 try_count 取，越界取末值
DOWNLOAD_WRITE_CHUNK_TIMEOUT = 30             # 单次写盘 chunk 的 wait_for 超时（秒）
DOWNLOAD_IO_POOL_MAX_WORKERS = 8              # 下载写盘线程池大小（模块级长寿 executor，禁止 with，CLAUDE.md 第10条）

# download_queue 必须满足：
# DOWNLOAD_LEASE_SECONDS > DOWNLOAD_PER_ATTEMPT_TIMEOUT
#   + GeneratedVideoFaceGridTrimConstants.MAX_PROCESSING_SECONDS
#   + DOWNLOAD_COMPLETION_MARGIN_SECONDS
DOWNLOAD_COMPLETION_MARGIN_SECONDS = 60

# 下载已成功但写库阶段被商业许可证拦截（许可证校验失败的非瞬态错误）时的长退避（秒）。
# 此类错误非瞬态：租约回收重试只会按 DOWNLOAD_LEASE_SECONDS 周期循环失败
# 并重复下载（2026-09-15 事故：许可证租约过期后 31 个任务 20 分钟一次循环卡死）。
# 长退避置回 pending，待商业许可证续租后自然消费；不计入 try_count（非下载本身的过错）。
# 错误是否为许可证类由续租门面（task/license_rebootstrap_task）判定。
LICENSE_DENIED_RESCHEDULE_SECONDS = 600

# ===== AIGC 生成合成内容隐式标识（深度合成合规） =====
# 依据：《互联网信息服务深度合成管理规定》第16条（隐式标识）+《人工智能生成合成内容标识办法》
# 第5条（文件元数据：内容属性/服务提供者名称或编码/内容编号）+ GB 45438-2025 附录E（XMP 包格式）。
# 写入实现见 utils/aigc_marking.py；挂点：media_cache.download_and_cache（落盘）、
# download_queue worker（宫格裁剪后兜底）、/api/download（下载出口兜底）、compose/TTS 直接落盘点。
# 显式标识（视频起始画面/音频提示/图片角标）为后续阶段，见 docs/compliance/aigc_labeling_plan.md
AIGC_MARK_ENABLED = True
# 服务提供者名称或编码（标识办法第5条允许二选一）。⚠️占位值：标识服务平台（aigc.cac.gov.cn）
# 申请到正式编码后必须替换。
AIGC_CONTENT_PRODUCER = "zjt"
# Label 枚举：1 = AI 生成合成内容（GB 45438-2025 附录E）
AIGC_LABEL_VALUE = "1"
# 单文件标识写入超时（秒）：ffmpeg remux（-c copy，秒级）+ Pillow 写入的兜底上限
AIGC_MARK_TIMEOUT_SECONDS = 90
# XMP AIGC 命名空间（TC260 实践指南），XMP 属性键 Xmp.TC260.AIGC，值为 JSON 字符串
AIGC_XMP_NS_URI = "http://www.tc260.org.cn/ns/AIGC/1.0/"
AIGC_XMP_NS_PREFIX = "TC260"
# PNG XMP 承载：iTXt 块 keyword（Adobe 规范固定值）
AIGC_PNG_XMP_KEYWORD = "XML:com.adobe.xmp"
# JPEG XMP 承载：APP1 段 namespace（含结尾 \x00，Adobe 规范固定值）
AIGC_JPEG_APP1_XMP_NS = b"http://ns.adobe.com/xap/1.0/\x00"

# ===== AIGC 显式标识（明水印）烧录 =====
# 依据：《深度合成规定》第17条 +《标识办法》第4条（视频起始画面/图片适当位置/音频语音或节奏提示）。
# 分级（docs/compliance/aigc_labeling_plan.md 3.3；2026-11-11 产品决策）：
# - L1 强制默认烧录：数字人视频（人脸生成）、TTS 合成人声、**全部生成图片与生成视频**
#   （系统无法检测产出是否含人脸，保守按"人脸生成/可能混淆"对待，全量默认烧录；
#   用户可申请关闭，第9条留痕表 aigc_explicit_opt_out_log 用户级状态机）。
#   生成链挂点：download_queue worker / visual_task 入队失败兜底 / sync_task_executor
#   （统一走 utils/aigc_explicit_marker.maybe_burn_generated_media），**必须先于
#   transition_with_cdn_sync 执行**——保证 CDN 上传对象与本地文件一致带标。
# - L2 提供功能：结果卡按钮按需烧录保留（覆盖存量内容与 opt-out 恢复后的单件需求）。
# 实现 utils/aigc_explicit_marker.py；烧录会重编码丢原元数据，统一以 extra_fields={'ExplicitLabel':'1'}
# 重写隐式标识（幂等判定依据）。⚠️显式关闭功能的前置条件是用户协议含 AIGC 标识条款（第8条）。
AIGC_EXPLICIT_LABEL_TEXT = "AI生成"
AIGC_EXPLICIT_VIDEO_DISPLAY_SECONDS = 3      # 视频起始画面提示展示时长（秒）
AIGC_EXPLICIT_BURN_TIMEOUT_SECONDS = 600     # 视频重编码超时（秒）：全片 libx264 转码
# 外层超时后杀掉 ffmpeg，并等到烧录线程退出再上传 CDN。
# 只靠 wait_for 取消不了线程，线程晚一步 os.replace 会把已上传的无标文件换成有标本地文件。
AIGC_EXPLICIT_BURN_CANCEL_JOIN_SECONDS = 30
AIGC_EXPLICIT_FONT_REL = "files/fonts/NotoSansSC-Regular.otf"   # 中文角标字体（相对项目根）
AIGC_EXPLICIT_NOTICE_AUDIO_REL = "files/audio/aigc_notice_v2.mp3"  # 音频节奏提示资产（相对项目根；v2 提升响度，文件名带版本号以强制各环境重新生成——_ensure_notice_audio 仅在文件缺失时合成）
AIGC_EXPLICIT_FONT_SIZE_RATIO = 0.045        # 角标字号占画面高度比例（实践指南：不超画面高度 1/10）
# 生成图片默认烧录总开关（Pillow 角标，单张几十~几百 ms，成本可忽略）
AIGC_EXPLICIT_IMAGE_BURN_ENABLED = True
# 生成视频默认烧录总开关（drawtext 全片重编码，1080p 10s 片约 10~40s/条，占 CPU；
# worker 吞吐吃紧时可独立关闭，图片烧录不受影响。观测点：download_queue "tick done" 日志）
AIGC_EXPLICIT_VIDEO_BURN_ENABLED = True
AIGC_EXPLICIT_X264_PRESET = "fast"   # 重编码 preset：调 'veryfast' 可降 CPU（同画质下文件略大）
AIGC_EXPLICIT_VIDEO_CRF = 20         # 重编码 CRF：18≈视觉无损（画质敏感时下调，文件变大）

# ===== 商业许可证周期续租（scheduler job 触发间隔） =====
# scheduler 等非 ASGI 进程的事件循环是短生命周期的，无法常驻后台续租任务；
# 进程启动时获取的短期许可证租约（约 24h）到期后，进程内商业能力校验会全部
# 失败（2026-09-15 生产事故：结果交付链路被卡、任务积压，每天租约到期时刻复发，
# 只能人工重启恢复）。由 scheduler job（commercial_license_rebootstrap）按本间隔
# 触发续租门面。续租的具体实现在商业版仓库注册，主仓门面在社区版为空操作。
LICENSE_REBOOTSTRAP_INTERVAL_SECONDS = 6 * 3600   # 续租触发间隔（秒），远小于租约有效期，留足失败重试余量


class QueueBacklogConstants:
    """管理后台首页队列积压看板阈值。

    后端 `services/queue_backlog.py` 用这些阈值给每张卡片打 ok/warn/danger。
    停滞判定分钟数优先读动态配置 `download_queue_health.stale_minutes`。
    """
    _CONSTANT_GROUP = True
    _LABELS = {
        'STALE_MINUTES': '处理中超过该分钟数视为停滞',
        'ZERO_PROGRESS_MINUTES': '下载队列近期成功窗口（分钟）',
        'OVERDUE_GRACE_SECONDS': '排队任务超过 next_trigger 的宽限秒数',
        'DOWNLOAD_WARN_OPEN': '下载队列积压告警条数',
        'VIDEO_WARN_OPEN': '视频生成队列积压告警条数',
        'AUDIO_WARN_OPEN': '音频生成队列积压告警条数',
        'ASYNC_WARN_OPEN': '异步任务队列积压告警条数',
        'GRID_WARN_OPEN': '宫格生图队列积压告警条数',
        'SCRIPT_SPLIT_WARN_OPEN': '剧本拆分队列积压告警条数',
        'PIPELINE_WARN_OPEN': '流水线步骤积压告警条数',
        'AGENT_WARN_OPEN': 'Agent 对话任务积压告警条数',
        'RUNNINGHUB_WARN_RATIO': 'RunningHub 槽位占用告警比例',
        'POLL_INTERVAL_SECONDS': '管理后台看板轮询间隔（秒）',
    }
    STALE_MINUTES = 30
    ZERO_PROGRESS_MINUTES = 10
    OVERDUE_GRACE_SECONDS = 60
    DOWNLOAD_WARN_OPEN = 20
    VIDEO_WARN_OPEN = 50
    AUDIO_WARN_OPEN = 30
    ASYNC_WARN_OPEN = 30
    GRID_WARN_OPEN = 30
    SCRIPT_SPLIT_WARN_OPEN = 8
    PIPELINE_WARN_OPEN = 50
    AGENT_WARN_OPEN = 20
    RUNNINGHUB_WARN_RATIO = 0.8
    POLL_INTERVAL_SECONDS = 15


STORYBOARD_FIRST_FRAME_GRID_ITEM_TYPE = 8
# 同一场景的空镜底图宫格。切图写回 prompt_json.scene_background_plate，
# 不覆盖 location.reference_image，也不选成首帧。
STORYBOARD_SCENE_PLATE_GRID_ITEM_TYPE = 9


class StoryboardConversionConstants:
    """故事板与画布互转参数。"""
    # 故事板转画布时剧本节点的默认「镜头组时长」上限（秒）。
    DEFAULT_MAX_GROUP_DURATION = 15.0
    # 浮点时长求和比较容差，避免 5.1+4.9 因二进制误差被误判超限。
    DURATION_EPSILON = 1e-6


# ===== 故事板补充参考图上传（/api/upload-agent-image 固定会话值）=====
# 前端 web/js/storyboard/api.js uploadReferenceImage 从 2026-07 起固定传
# session_id='storyboard'（故事板无 chat 会话）。upload-agent-image 对
# session_id 做 UUID 严格校验（防目录穿越 issue 2869）后，该固定值会被
# 400「无效的会话ID」拒绝，3D 机位截图/手动上传参考图链路全挂。
# 白名单放行该固定值并落盘到 upload/storyboard/pic/（独立于
# upload/marketing/pic/ 的会话孤儿清理范围，保证参考图持久）。
AGENT_UPLOAD_STORYBOARD_SESSION_ID = 'storyboard'
STORYBOARD_UPLOAD_PIC_RELATIVE_DIR = ('upload', 'storyboard', 'pic')

# ===== 场景多角度生图任务（location_multi_angle_tasks）=====
# 单个角度提交失败的最大重试次数，达到上限后跳过该角度继续下一个；
# 全部角度零产出时任务终态置 FAILED（详见 docs/script/location_multi_angle_task.md）
LOCATION_MULTI_ANGLE_SUBMIT_MAX_RETRY = 3


class StoryboardFeatureFlags:
    """Storyboard feature flags."""
    _CONSTANT_GROUP = True

    # quality 首帧宫格（2x2/3x3 拼图，多分镜拼一张图再切图）主路径总开关。
    # 2026-11-19 起语义收窄为「纯宫格批总开关」：只对整批无 three_scene_code
    # （3D 空间）的故事板生效（含降级链）。开启 3D 的批由
    # QUALITY_3D_SINGLE_DIRECT_ONLY 决定是否整批单镜直出。
    # False = 整批强制单镜直出（实验临时态）。
    QUALITY_GRID_FIRST_FRAME_ENABLED = True
    # 3D 批（本批故事板存在 three_scene_code 镜）跑 quality 首帧时整批单镜直出、
    # 宫格路径整体退出——单写者（单镜循环）按构造消除双路竞态
    # （2026-11-19 故事板12 分镜13/14 同镜双图事故）。
    # 无 3D 的镜由单镜循环既有路径处理（前一镜成图作参考）。
    # False = 回退 2026-11-03 按镜分流旧行为（宫格只管无 3D 镜 + 单镜循环交 3D 镜，
    # 存在双路竞态窗口），仅作紧急回滚用。
    QUALITY_3D_SINGLE_DIRECT_ONLY = True
    # quality 宫格首帧失败后是否降级为逐场景单图直出。
    # 关闭后回到旧行为：宫格失败 → fail_downstream 级联判死整条串行链。
    # （仅宫格主路径开启时生效；宫格关闭后本降级链自然不触发，保留备查。）
    GRID_FIRST_FRAME_SINGLE_FALLBACK_ENABLED = True
    # 对面空场景图（scene_plate）生图注入总开关。
    # 2026-12-07 拍板停用：3D 俯视鸟瞰图改为全镜必传、场景项改传「场景顶视图」
    # （由场景默认照片 AI 生成），对面图不再是必需的机位补偿信号。
    # False = 生图注入侧不解析/不注入对面图与机位隔离指令段（API/service/DB 资产
    # 全部保留，随时可恢复）。置 True 即回滚到 2026-12-07 之前的行为。
    SCENE_PLATE_INJECTION_ENABLED = False
    # 3D 俯视鸟瞰图是否全镜必传（2026-12-07 拍板）。
    # False = 回滚到「仅 |Δyaw|≥90° 对面图镜注入」的旧口径。
    SHOT_TOP_VIEW_ALWAYS_INJECT = True
    # 绑定 GLB 的场景生图是否改注入后端画的「3D 场景平面图」替代前端鸟瞰图
    # （GLB 场景没有布景世界，前端鸟瞰几乎空白；2026-12-19 拍板）。
    # False = 回滚到只注入前端鸟瞰图（prompt_json.shot_top_view_image）。
    SHOT_PLAN_FOR_GLB_ENABLED = True
    # 场景顶视图（照片衍生）是否替代场景默认照片作为场景项参考。
    # False = 始终回退传默认场景照片（等价于该功能未上线）。
    SCENE_PHOTO_TOPVIEW_ENABLED = True
    # 场景宽幅环境参考图（默认照片向左右扩写为 21:9，非真 360°）是否自动准备并注入分镜生图。
    # False = 不预生成、不注入，已有资产保留，恢复无宽幅图的老行为。
    SCENE_WIDE_REFERENCE_ENABLED = True
    # 注：曾有「后台补齐存量场景顶视图」的 scheduler 任务（task/location_photo_topview_task）
    # 与开关 SCENE_PHOTO_TOPVIEW_BACKFILL_ENABLED，2026-12-07 事故后**整体删除**：
    # scheduler 全局任务没有请求上下文 → 必然跨用户跨世界扫场景、在用户不知情下扣其
    # 算力（真机任务 15123）。场景顶视图只由两条有用户上下文的路径触发：
    # ① 场景保存时预生成（PATCH/POST /api/locations、剧本入库）；
    # ② 生图前 ensure 兜底（POST /location/{id}/photo-top-view/ensure，前端短轮询）。
    # 构图倾向（world.composition_preference / storyboard.composition_preference）
    # 是否作为常驻后缀注入生图/生视频提示词。
    # 2026-12-08 拍板下线：构图倾向与分镜级权威信息抢方向盘——镜头角度/构图方式/
    # 景别/景深四项分别与 3D 机位、3D 站位、分镜景别词、3D 取景范围冲突，
    # 而项目既定原则是「3D 空间是唯一标准」。第 4 轮 A/B（构图倾向与 3D 指令
    # 四维冲突）用户判读两臂无区别，说明移除无可见损失。
    # False = 完全不注入，并且**主动清理**历史提示词里已存的「构图倾向：」块
    # （老 storyboard 的画面提示词是带该块落库的，不清理会继续生效）。
    # True = 恢复旧行为（拼「构图倾向：」行）；DB 列未删、数据仍在，可一键回滚。
    COMPOSITION_PREFERENCE_SUFFIX_ENABLED = False
    # 生图时给「构图指令判在画、画面描述却没提到」的链上角色补外观依据
    # （角色库参考图 / 外观文本 + 不得画成人偶的禁则）。2026-12-10 止血开关：
    # False = 不补，回到「只按提示词【【名】】带角色参考图」的旧行为。
    THREE_CHAIN_ACTOR_SUPPLEMENT_ENABLED = True


class StoryboardTimeouts:
    """Storyboard timeout constants in seconds."""
    _CONSTANT_GROUP = True

    # 覆盖 QS 改写、二维空间复核及命中冲突时的一次定向返修。
    FIRST_FRAME_GRID_LLM_PROMPT_TIMEOUT_SECONDS = 120
    # 故事板导出：单资源下载 / ffmpeg 单步 / 整片任务总超时
    EXPORT_MEDIA_DOWNLOAD_TIMEOUT_SECONDS = 120
    EXPORT_FFMPEG_TIMEOUT_SECONDS = 300
    EXPORT_PACKAGE_TOTAL_TIMEOUT_SECONDS = 600
    EXPORT_FULL_VIDEO_TOTAL_TIMEOUT_SECONDS = 1800
    # 数字人多段 TTS 音频 ffmpeg 合并超时（秒）。独立于导出流程超时，避免相互影响。
    DIGITAL_HUMAN_AUDIO_MERGE_TIMEOUT_SECONDS = 120


class StoryboardExportConstants:
    """故事板导出路径与命名相关常量。"""
    _CONSTANT_GROUP = True

    # 相对 upload 目录
    WORK_SUBDIR = "storyboard_export"
    JOBS_SUBDIR = "storyboard_export/jobs"
    DEFAULT_FALLBACK_SPAN_SECONDS = 2.0
    DEFAULT_VIDEO_WIDTH = 1080
    DEFAULT_VIDEO_HEIGHT = 1920
    # 导出音频统一规格：所有 segment 强制对齐到该参数，避免 concat 拼接时各分镜
    # 采样率/声道/编码不一致导致"滋滋"噪音。TTS 输出采样率由远程服务决定（通常
    # 24000Hz/mono），音画同出视频原音轨可能为 48000Hz/任意声道，故必须在混流与
    # 整片合成时统一。详见 services/storyboard_export_service.py。
    EXPORT_AUDIO_SAMPLE_RATE = 44100          # Hz
    EXPORT_AUDIO_CHANNELS = 2                 # stereo
    EXPORT_AUDIO_BITRATE = "192k"             # aac 比特率
    # 分镜「声音同出」开关（storyboard_scene.audio_embedded）：
    # =1 时该镜选中视频已内嵌对话声音（如数字人 LTX2.3 产物），
    # 导出完整视频保留视频原音轨、跳过 TTS 混音。digital_human 默认 1。
    AUDIO_EMBEDDED_ON = 1
    AUDIO_EMBEDDED_OFF = 0


class TimelineVideoExportConstants:
    """时间轴「导出成品视频」（web/video_workflow.html 时间轴 → ffmpeg 烧录 mp4）。

    详见 services/timeline_video_service.py 与 docs/timeline_v2_multitrack_and_trash.md。
    """
    _CONSTANT_GROUP = True

    # 相对 upload 目录：产物与 job 状态文件
    WORK_SUBDIR = "timeline_video_export"
    JOBS_SUBDIR = "timeline_video_export/jobs"

    OUTPUT_FPS = 24                    # 成片帧率（用户指定默认 24fps）
    FFMPEG_TIMEOUT_SECONDS = 1800      # 单条合成命令总超时（与 EXPORT_FULL_VIDEO_TOTAL_TIMEOUT_SECONDS 同量级）
    MAX_CLIPS = 100                    # 视频+音频片段总数上限（防恶意/误操作超大 filter_complex）
    JOB_RETENTION_SECONDS = 86400      # job 状态文件保留时长（超期轮询按不存在处理）

    # 音频统一规格（与故事板导出同口径，防各源采样率/声道不一致导致混音异常）
    AUDIO_SAMPLE_RATE = 44100
    AUDIO_CHANNELS = 2
    AUDIO_BITRATE = "192k"


class StoryboardSubtitleConstants:
    """整片导出硬烧字幕：版式与超长分页。"""
    _CONSTANT_GROUP = True

    MAX_LINES = 3
    # 相对画面宽的可排版宽度（左右各留边）
    MAX_WIDTH_RATIO = 0.86
    SIDE_MARGIN_RATIO = 0.07
    BOTTOM_MARGIN_RATIO = 0.08
    # 字号 = clamp(height / FONT_SIZE_DIVISOR, FONT_SIZE_MIN, FONT_SIZE_MAX)
    FONT_SIZE_DIVISOR = 28
    FONT_SIZE_MIN = 28
    FONT_SIZE_MAX = 56
    # 中文近似字宽系数（相对字号）
    CHAR_WIDTH_RATIO = 1.0
    MIN_CHARS_PER_LINE = 10
    # 时间轴分页：单页最短展示秒数
    MIN_PAGE_DURATION_SECONDS = 0.8
    # 无探测时长时的单条对白默认秒数
    DEFAULT_CUE_DURATION_SECONDS = 2.0
    # 内置 CJK 字体（相对项目根），烧录时拷贝到 work_dir 并传 fontsdir=
    # 规避宿主机无中文字体 / Windows fontconfig 解析失败导致中文渲染为豆腐块（蚂蚁文）
    # 字体放 files/（非 web 公开目录，避免被外部下载），程序通过文件系统直接读取
    BUILTIN_FONT_SUBDIR = "files/fonts"
    BUILTIN_FONT_FILENAME = "NotoSansSC-Regular.otf"
    BUILTIN_FONT_FAMILY = "Noto Sans SC"
    # 烧录时拷贝到 work_dir 下的子目录名（相对路径规避 Windows 盘符冒号转义）
    WORK_FONT_SUBDIR = "fonts"

    # ---- 字幕模式 ----
    # smart: 按语音时间轴逐句显示（ASR 句级时间戳，见 asr_sentence_client）；
    # block: 整条对白折行分页（旧行为）。
    SUBTITLE_MODE_SMART = "smart"
    SUBTITLE_MODE_BLOCK = "block"
    SUBTITLE_MODE_DEFAULT = SUBTITLE_MODE_SMART
    # smart 模式下单句 ASR 时间轴与对白 audio.duration 的比例缩放下限：
    # ASR 识别时长与 TTS 音频实际时长偏差超过该比例时按比例缩放对齐
    ASR_SENTS_SCALE_MIN = 0.5
    ASR_SENTS_SCALE_MAX = 2.0
    # 原文按 ASR 句占比切分时，切点向就近标点吸附的搜索窗口（字符）
    ASR_SPLIT_SNAP_WINDOW = 3
    # smart 单条 cue 最大行数：单条 ASR 句折行超过该行数时按标点二级细分。
    # 场景：SenseVoice 把句末感叹号转写成逗号导致 ASR 句粒度过粗（一句 30+ 字），
    # 竖屏折 3 行同屏，观感回到 block 整段堆积
    SMART_CUE_MAX_LINES = 2

    # ---- 左右边距（用户可在前端调整，导出时透传）----
    SIDE_MARGIN_RATIO_MIN = 0.0
    SIDE_MARGIN_RATIO_MAX = 0.18
    # 前端可选档位（画面宽比例），与前端滑杆保持一致
    SIDE_MARGIN_RATIO_STEP = 0.01


class StoryboardAsrConstants:
    """整片导出 smart 字幕：句级 ASR（SenseVoice）调用约束。

    ASR 服务地址在 config.yml 的 asr.api_url（内网 SenseVoice 服务，如
    http://192.168.10.108:7861）；**缺省不启用**（opt-in）：未配置 asr 段的
    环境一律回退 block 分页字幕，避免对不可达内网地址每条对白等 30s 连接
    超时、以及用户音频被默认外发到未知地址。由 services/asr_sentence_client
    读取；服务不可达/失败时逐条回退 block 分页，不影响导出。
    """
    _CONSTANT_GROUP = True

    # 单条对白音频的 ASR 超时
    SENTENCES_TIMEOUT_SECONDS = 30
    # 一次导出全片 ASR 总预算：超预算后剩余对白直接回退 block 分页，避免导出被拖死
    SENTENCES_TOTAL_BUDGET_SECONDS = 300
    # ASR 服务返回句级时间轴时允许的最小句数（0 表示不限制）
    SENTENCES_MIN_COUNT = 1
    # asr.api_url 未配置时的兜底地址（l3 内网 SenseVoice；仅 asr.enabled 显式
    # 开启后才会用到，见 is_asr_enabled 的 opt-in 语义）
    DEFAULT_API_URL = "http://192.168.10.108:7861"


class ScriptParserConstants:
    """剧本解析（llm/script_parser）诊断日志相关常量。

    开启后会将 system/user prompt、原始响应、清洗结果、解析 JSON 等
    详细内容写入 DIAGNOSTIC_LOG_DIR，便于排查拆分问题，但磁盘占用很大。
    日常运行默认关闭；需要排查时改为 True。
    """
    _CONSTANT_GROUP = True

    # 是否写入 script_parser 详细诊断文件（logs/script_parser/script_parser_*）
    DIAGNOSTIC_LOGGING_ENABLED = False
    DIAGNOSTIC_LOG_DIR = "logs/script_parser"

    # 系统提示词 skill 名称（script_writer_core/skills/<name>/SKILL.md，可用户级覆盖）
    SKILL_NAME = "script-parser"


class ScriptSplitQcConstants:
    """剧本拆分质检循环与阈值。"""
    _CONSTANT_GROUP = True

    # 段级 QC 诊断日志：规则说明/实际输入/质检报告。
    # 默认关闭以减少 logs/script_parser 磁盘占用；排查 QC 问题时改为 True。
    DIAGNOSTIC_LOGGING_ENABLED = False
    DIAGNOSTIC_LOG_DIR = "logs/script_parser"

    DEFAULT_MAX_ROUNDS = 2
    MIN_MAX_ROUNDS = 1
    MAX_MAX_ROUNDS = 5
    # 提示词/对话语言检测：拉丁字符占比超过该值视为「偏英文」
    LATIN_RATIO_THRESHOLD = 0.45
    # 中文检测：CJK 占比低于该值且文本够长 → 不像中文
    CJK_RATIO_MIN_FOR_ZH = 0.25
    # 参与语言检测的最短文本长度
    LANG_CHECK_MIN_CHARS = 12
    # 压缩上一轮结果写入 prompt 时的大致字符上限
    PREVIOUS_RESULT_MAX_CHARS = 120000


class ScriptDurationRateConstants:
    """剧本朗读速率常量（生成端预算 / 拆分端锚定 / 前端估算三端共用）。

    见 docs/script/story_writer_duration_budget.md。修改任一数值必须同步：
    - web/js/storyboard/render.js（estimateScriptDurationSeconds 附近）
    - web/js/script_node.js（同公式副本）
    - tests/js/test_storyboard_script_split_static.js 静态防漂移断言
    """
    _CONSTANT_GROUP = True

    # CJK（含假名）朗读速率（字/秒），每分钟 270 字
    CJK_CHARS_PER_SECOND = 4.5
    # 拉丁朗读速率（字符/秒，统计不含空格），每分钟 660 字符
    LATIN_CHARS_PER_SECOND = 11.0
    # 台词占成片总时长经验比例：台词预算秒数 = 片长 × 该值
    # （成片其余时长为画面描写/动作/停顿/转场；与拆分端
    # ScriptSplitConstants.TOTAL_DURATION_DIALOGUE_SHARE 同源同值）
    DIALOGUE_SHARE = 0.6
    # 生成端允许超出台词字数预算的比例（超过即要求 story-writer 删减）
    DIALOGUE_BUDGET_TOLERANCE = 0.2
    # 动作/舞台提示行首标记：这类行是画面描写而非口播，启发式台词过滤时
    # 只保留行内成对引号台词与「首个冒号后的正文」（内心独白等），其余不计入台词。
    # 背景：2026-12-19 故事板 178 事故——14 行「△…」动作描写（374 字符）被整行
    # 计入台词，段时长预算虚高到 218.1 秒（落库阶段逐镜台词锚定的实际目标仅
    # 106.5 秒），提示词据此要求 36~72 个镜头，单段输出连续 3 次顶满 65536
    # token 被截断 → JSON 解析失败 → 段达到重试上限 3 进入 paused。
    # 修改必须同步：web/js/storyboard/render.js、web/js/script_node.js。
    STAGE_DIRECTION_MARKERS = "△▲※＊*"


class ScriptSplitConstants:
    """剧本分段拆分与断点续传（持久化任务）相关常量。

    见 docs/script/script_parser_incremental_split_design.md。
    注意：分段边界由模型按语义决定，本类不包含任何「每 N 个字符一段」的固定切割常量。
    """
    _CONSTANT_GROUP = True

    # ---- 任务创建前置校验 ----
    # 剧本正文字符数下限（strip 后）。低于该值视为「内容信息不足」：
    # 规划阶段唯一锚点必然被模型整体归入 excluded_block_ids（非正文），
    # segments 为空 → plan_all_blocks_excluded 重试耗尽后 paused。
    # 与其在用户等待多轮规划 LLM 后才失败，不如创建任务时直接 4xx 提示补全剧本。
    # 背景：2026-10-15 事故——剧本被 AI 探针文本覆盖为 13 字占位符后反复拆分失败。
    MIN_SCRIPT_SPLIT_CHARS = 20

    # ---- 分段规划诊断日志 ----
    # 记录第一阶段语义分段的输入、提示词、原始响应、解析结果和业务校验结果。
    # 默认关闭以减少 logs/script_parser 磁盘占用；排查分段规划问题时改为 True。
    PLANNER_DIAGNOSTIC_LOGGING_ENABLED = False
    PLANNER_DIAGNOSTIC_LOG_DIR = "logs/script_parser"

    # ---- 重试与上界 ----
    # 阶段一规划失败的最大重试次数（同一边界重试规划）。
    # 规划同样遵守「一个 tick 最多一次 LLM 调用」：失败尝试的轮次与错误
    # 持久化到 request_config[PLAN_CHECKPOINT_CONFIG_KEY]，下一 tick 携带
    # feedback 重试，避免多轮调用共享 WORKER_STEP_TIMEOUT_SECONDS 看门狗
    # 预算（效果模式 + thinking 模型单次规划可达数分钟，二次重试必然撞
    # 540s 看门狗被误杀为 step_watchdog_timeout）。
    PLAN_MAX_RETRIES = 3
    # 规划重试检查点在 request_config 中的保留键：{"attempt": N, "last_errors": [...]}
    PLAN_CHECKPOINT_CONFIG_KEY = "_plan_checkpoint"
    # 单段拆分失败的最大重试次数（同一边界重试当前段）
    SEGMENT_MAX_RETRIES = 3
    # 单段全生命周期尝试次数硬上界（纵深防御，2026-12-11）。
    # attempt_count 由 save_failure 每次落库 +1，且 resume 不归零（见
    # ScriptSplitSegmentModel.reset_retry_budget），是唯一单调递增的计数器。
    # 正常单周期上界 ≈ SEGMENT_MAX_RETRIES(3) + qc_max_rounds(≤5) +
    # CHARACTER_PROMPT_VALIDATION_MAX_RETRIES(3) + STALE_SEGMENT_MAX_RECOVERIES(3)
    # ≈ 14，这里取约 2 倍余量。
    # 背景：2026-12-11 事故——任务 345 的「空间回看已完成」恢复分支把 QC 轮次
    # 写死为 0，_qc_round 永远停在 1，既触发不了强制接纳（qc_max_rounds）也触发
    # 不了重试上限（_call_failure_count 恒为 0），段保持 failed 被每个 tick 重新
    # 领取，单段重试 8397 次、烧掉 2992 算力。本上界保证任何计数器失灵时最多
    # 再付 30 次 LLM 调用的代价就暂停，而不是无限付费。
    SEGMENT_ATTEMPT_HARD_LIMIT = 30
    # 角色名称/图片提示词/视频提示词硬契约失败后的当前段定向修复次数。
    # 与可选 QC 独立；达到上限后必须暂停，禁止强制接纳非法候选。
    CHARACTER_PROMPT_VALIDATION_MAX_RETRIES = 3
    # 创建拆分任务时分页快照世界角色，避免只读取前 50 个角色。
    CHARACTER_CONTRACT_PAGE_SIZE = 100
    # 合并阶段快照世界道具的分页大小（同理，避免只读取前 50 个道具导致名称匹配失效）。
    MERGE_PROPS_PAGE_SIZE = 200
    CHARACTER_CONTRACT_CONFIG_KEY = "_character_contract"
    CHARACTER_CONTRACT_VERSION = 1
    # 角色契约校验严格模式。False（默认）：名称/提示词不匹配仅记录 warning 日志，
    # 不阻塞拆分；True：恢复严格全等硬门禁，失败重试后暂停任务。
    CHARACTER_CONTRACT_STRICT_MODE = False

    # ---- 角色形象变化变体（见 docs/storyboard/script_split_character_variant.md）----
    # 请求参数 enable_character_variant 的服务端默认值：拆分时检测角色形象变化
    # （换装/变身等持续性造型改变）并自动生成角色变体参考图。
    ENABLE_CHARACTER_VARIANT_DEFAULT = True
    # 变体标签长度上限（LLM 输出的 label 会被截断到该长度，保证 task_key 可控）
    CHARACTER_VARIANT_LABEL_MAX_LENGTH = 24
    # 单个拆分任务最多生成的变体数（防 LLM 输出泛滥，超出部分降级用主图）
    CHARACTER_VARIANT_MAX_COUNT = 20
    # 单个 worker tick 最多提交的变体生图任务数（edit_image 提交含同步 HTTP，需限批）
    CHARACTER_VARIANT_SUBMIT_BATCH_SIZE = 4
    # 单个变体生图任务从提交到终态的等待上限（秒）；超时按失败降级，不阻塞拆分
    CHARACTER_VARIANT_TASK_TIMEOUT_SECONDS = 900
    # 变体图生图宽高比，与角色变体既有管线（generate_character_variant_image）一致
    CHARACTER_VARIANT_ASPECT_RATIO = "16:9"
    # 发布阶段变体生成的子阶段 phase（前端进度步骤归入「发布分镜」）
    PHASE_CHARACTER_VARIANT = "character_variant"

    # ---- 3D 导演台（three.js 空间代码）----
    # 请求参数 enable_director_stage 的服务端默认值：效果模式拆分时是否为每镜
    # 生成 three_scene_code（three.js 空间代码）。该数据是故事板「3D 空间预览」
    # 与视频工作流「导演台」节点的唯一数据源；关闭后拆分仍保留 spatial_layout
    # 空间一致性约束（画面构图用），但不产出任何 3D 导演台数据。
    # 注意：仅效果模式（quality）会生成 three_scene_code，速度/均衡模式天然无此产物。
    ENABLE_DIRECTOR_STAGE_DEFAULT = False
    # segment_plan_json 里固化「生成 3D 导演台」开关的键：拆分开始时判定一次并
    # 持久化，合并/发布阶段只读它，不再重判 request_config（见
    # services/script_split_engine.py _freeze_director_stage）。
    PLAN_KEY_DIRECTOR_STAGE = "director_stage_enabled"
    # 3D 空间回看单独占一个调度 tick，因此可以用接近段级调用的预算。
    # 必须小于 WORKER_STEP_TIMEOUT_SECONDS。失败则保留第一稿。
    SPACE_REVIEW_TIMEOUT_SECONDS = 420
    # 回看的输出额度（含推理模型的思维链）。4096 与 16384 都在真机出现过
    # 推理耗尽额度、正文 0 字符的空补丁（故事板18 seg_0002、任务88 seg_0001：
    # 模型已算出机位补丁却没来得及输出）。2026-11-29 将 16384 提高 10 倍，
    # 降低长段多镜回看时思维链挤占正文额度的风险。
    SPACE_REVIEW_MAX_OUTPUT_TOKENS = 163840
    # 角色定向补写（提示词提到但 3D 链上没有的角色，是否补由模型判定）单独占一个
    # 调度 tick，与回看同款预算口径：自身上限 + 校对总预算 + 落库/QC 预留 + 安全
    # 余量 < WORKER_STEP_TIMEOUT_SECONDS。失败 fail-open 保留第一稿并落 done。
    ACTOR_FILL_TIMEOUT_SECONDS = 180
    # 补写的输出额度（含推理模型的思维链）。输出只有每个候选角色一条 JSON，
    # 但开启思维链时推理可能挤占正文额度，4096/16384 在回看上出过空正文事故，
    # 这里取两者之间偏宽的一档。
    ACTOR_FILL_MAX_OUTPUT_TOKENS = 32768
    # 3D 拆分附场景参考图。口径与 script_writer_core/mcp_tool.py
    # fetch_image_as_base64 一致：max_pixels=250_000、max_size_mb=2.0。
    # 像素封顶用来限制视觉 token（DeepSeek 视觉每张图服务端再封顶约 1024 token）。
    # 压缩超时复用 IMAGE_STYLE_COMPRESS_TIMEOUT，不另设。
    SCENE_REF_IMAGE_MAX_PIXELS = 250_000
    SCENE_REF_IMAGE_MAX_SIZE_MB = 2.0
    SCENE_REF_IMAGE_MAX_COUNT = 2
    SCENE_REF_IMAGE_MIN_NAME_CHARS = 2
    # 效果模式按段并发生成的批次上限。单个批次仍受 worker watchdog 保护。
    QUALITY_SEGMENT_PARALLELISM = 3
    # 运行时 spatial handoff JSON 序列化字节上限（超出时压缩软描述字段，见设计文档 §9.3）
    HANDOFF_MAX_BYTES = 30000
    # 单个持久化分段允许包含的原文字符硬上限；LLM 负责主语义边界，后端仅切细超限段。
    SEGMENT_MAX_SOURCE_CHARS = 1500
    # ---- 模型输出预算 ----
    # 控制单段模型输出的 token 上限，传给 call_api 的 max_tokens。
    # 2026-12-20 由 65536 提升到 131072：deepseek-flash（V4.1-Flash）输出上限
    # 384K、thinking 模式默认 64K，65536 只是默认值而非模型硬墙。2026-12-19
    # 故事板 180 / 任务 404 事故：quality + 3D 导演台 + thinking 下 924 字符长段
    # 连续 3 次顶满 65536（第 1 次思维链 15.4 万字符耗尽额度、正文 0 字符）被
    # 截断 → JSON 解析失败 → segment_max_retries 暂停。超时链路同步翻倍。
    SEGMENT_MAX_OUTPUT_TOKENS = 131072

    # ---- 超时（秒）----
    # 层级约束（必须满足）：
    #   LLM_HTTP / LLM_TIMEOUT < LLM_CALL < WORKER_STEP < TASK_LEASE
    # 2026-12-20 随输出额度 128K 整链翻倍：65536 token 实测约 3.5 分钟，
    # 131072 token 需 ~7-8 分钟生成时间，原 480/540s 会先撞上限被误杀为
    # segment_timeout / step_watchdog_timeout。效果模式 + thinking 模型单段
    # 可能 8～16 分钟。
    # 单次模型调用的 transport 超时，传给底层同步 HTTP 请求
    LLM_TIMEOUT_SECONDS = 900
    # OpenAI 兼容客户端（DeepSeek/通义/Claude 等）的 HTTP 请求超时。
    # 专供 OpenAI SDK 的 client.chat.completions.create(timeout=...) 使用，
    # 防止 TCP 连接建立后等待响应体时永久挂起。
    LLM_HTTP_TIMEOUT_SECONDS = 900
    # 单次段级 LLM coroutine 外层超时；必须大于 HTTP timeout，且小于整个 worker step
    # watchdog，为异常转换、检查点写入和租约释放预留时间。
    LLM_CALL_TIMEOUT_SECONDS = 960
    # worker 单步（规划/单段/合并/发布之一）的外层 wait_for 预算，
    # 必须 > LLM_CALL_TIMEOUT_SECONDS，确保段级调用先结束再触发外层取消
    WORKER_STEP_TIMEOUT_SECONDS = 1080
    # ---- 单步统一预算（2026-12-04，见设计文档 §17）----
    # 单步开始即建立 loop.time() + WORKER_STEP_TIMEOUT_SECONDS 的绝对 deadline，
    # 串行与 quality 并行子任务共享；以下三个常量把 deadline 内的剩余时间
    # 分配给回看之后的环节，保证「回看补丁落库 → 描述校对 → 校验/QC → 写检查点」
    # 能在看门狗到点前完成，避免恢复后重复付费回看。
    # 描述方位校对（desc_side_reconciler）两次应用层尝试共享的总预算上限；
    # 每次尝试的传输 request_timeout 取剩余预算，且 request_max_retries=0。
    DESC_RECONCILE_TOTAL_TIMEOUT_SECONDS = 150
    # 描述方位校对的输出额度（含思维链）。原写死 16384：2026-12-10 故事板144
    # 任务343 两次调用都被思维链吃满（正文 0 字符/半截），fail-open 保留原
    # 描述，矛盾原样进 prompt。48000 降低长段多镜校对被思维链挤占的风险
    # （移植自 develop_f1231b fa60dbff7；企业包 reconciler 按本名引用）。
    DESC_RECONCILE_MAX_OUTPUT_TOKENS = 48000
    # 回看/校对之后为落库与 QC 保留的预算：回看与校对计算自身可用时间时
    # 必须先把该预留扣除，QC 只使用剩余时间。
    SEGMENT_STORE_QC_RESERVE_SECONDS = 60
    # 单步预算安全余量：异常转换、检查点写入与租约释放。
    WORKER_STEP_BUDGET_MARGIN_SECONDS = 30
    # 任务租约时长，必须 > WORKER_STEP_TIMEOUT_SECONDS
    # （2026-12-20 随 WORKER_STEP 1080s 同步由 720 翻倍；续租周期 120s 仍满足
    #   <= TASK_LEASE_SECONDS / 3 = 480s，无需调整）
    TASK_LEASE_SECONDS = 1440
    # 长步骤续租周期；必须满足 0 < interval <= TASK_LEASE_SECONDS / 3。
    LEASE_RENEW_INTERVAL_SECONDS = 120
    # 单次租约数据库续期的异步等待上限，必须小于续租周期。
    LEASE_RENEW_DB_TIMEOUT_SECONDS = 15
    # 同一段连续被 worker 崩溃/中断回收达到该次数后暂停，避免无限重跑。
    STALE_SEGMENT_MAX_RECOVERIES = 3
    # scheduler tick 间隔
    SCHEDULER_INTERVAL_SECONDS = 5

    # ---- 多 worker 分片（id MOD WORKER_TOTAL = WORKER_INDEX 才被本进程领取）----
    # 由独立 worker 进程入口（run_script_split_worker.py）在启动时覆盖。
    # 默认 0/0 = 不分片（单进程兼容旧行为，主调度器内 claim 所有任务）。
    # 主调度器进程不会覆盖这两个值，因此 worker_total>0 时它仍走不分片路径——
    # 但此时主调度器已通过开关跳过 script split job，不会与 worker 竞争。
    WORKER_TOTAL = 0
    WORKER_INDEX = 0

    # ---- 轮询 ----
    DEFAULT_POLL_MS = 3000
    # 上下文携带的上一段尾部镜头摘要数量
    HISTORY_TAIL_SHOTS = 2

    # ---- 总分镜时长控制（见 docs/script/script_split_total_duration_control.md）----
    # 剧本基准时长估算：中文旁白/对话朗读速率（字/秒）。
    # 速率数值统一收敛到 ScriptDurationRateConstants（生成/拆分/前端三端共用），
    # 此处保留旧名引用，避免散落引用漏改。
    SCRIPT_DURATION_CJK_CHARS_PER_SECOND = ScriptDurationRateConstants.CJK_CHARS_PER_SECOND
    # 拉丁字符朗读速率（字符/秒，统计不含空格）
    SCRIPT_DURATION_LATIN_CHARS_PER_SECOND = ScriptDurationRateConstants.LATIN_CHARS_PER_SECOND
    # 剧本基准时长下限（秒），避免短文本估出过小预算
    SCRIPT_DURATION_MIN_SECONDS = 10.0
    # 有对白镜头的时长下限（秒）：台词锚定时不得低于该值，防止台词念不完
    SCRIPT_DURATION_DIALOGUE_SHOT_MIN_SECONDS = 2.0
    # 台词占成片总时长的经验比例：总时长目标 = 台词总时长 ÷ 该值
    # （同 ScriptDurationRateConstants.DIALOGUE_SHARE，保留旧名引用）
    TOTAL_DURATION_DIALOGUE_SHARE = ScriptDurationRateConstants.DIALOGUE_SHARE
    # 剧本自述标注总时长的有效区间（秒）：超出视为误识别（如正文里的时间描述）
    SCRIPT_DURATION_DECLARED_MIN_SECONDS = 5.0
    SCRIPT_DURATION_DECLARED_MAX_SECONDS = 10800.0
    # total_duration_multiplier 合法范围；0/缺省表示不限制总时长
    TOTAL_DURATION_MULTIPLIER_MIN = 0.5
    TOTAL_DURATION_MULTIPLIER_MAX = 10.0
    # 归一化允许超出目标的容差比例（LLM 结果在容差内不干预）
    TOTAL_DURATION_TOLERANCE = 0.15
    # 归一化按比例压缩时单镜头时长下限（秒）
    TOTAL_DURATION_SHOT_MIN_SECONDS = 1.5
    # 归一化放大时单镜头时长上限（秒）：增加总时长靠增加镜头数而非拉长
    # 单镜头（与 prompt 引导的 3~8 秒正常叙事节奏配套，留少量余量）
    TOTAL_DURATION_SHOT_EXPAND_MAX_SECONDS = 10.0
    # 单段时长预算下限（秒）：至少容纳 2 个最短镜头，避免短段预算被压到无法拆分
    TOTAL_DURATION_SEGMENT_BUDGET_MIN_SECONDS = 3.0
    # 归一化兜底合并相邻镜头的迭代上限（防极端情况死循环）
    TOTAL_DURATION_MERGE_MAX_ITERATIONS = 200
    # 归一化放大方向缺口再分配（水床补齐）的迭代上限
    TOTAL_DURATION_EXPAND_MAX_ITERATIONS = 8

    # ---- 来源类型 ----
    SOURCE_TYPE_VIDEO_WORKFLOW = "video_workflow"
    SOURCE_TYPE_STORYBOARD = "storyboard"
    SOURCE_TYPE_CLI = "cli"

    # ---- 任务状态 ----
    STATUS_QUEUED = "queued"
    STATUS_PLANNING = "planning"
    STATUS_GENERATING = "generating"
    STATUS_MERGING = "merging"
    STATUS_VALIDATING = "validating"
    STATUS_PUBLISHING = "publishing"
    STATUS_COMPLETED = "completed"
    STATUS_PAUSED = "paused"
    STATUS_WAITING_AUTH = "waiting_auth"
    STATUS_CANCELLING = "cancelling"
    STATUS_FAILED = "failed"
    STATUS_CANCELLED = "cancelled"

    # ---- 可恢复错误码 ----
    # 旧版本可能以该错误暂停；恢复时必须保留段 QC 轮数，让引擎直接接纳最后候选。
    ERROR_SEGMENT_QC_FAILED = "segment_qc_failed"
    ERROR_SEGMENT_MAX_RETRIES = "segment_max_retries"
    ERROR_SEGMENT_REPEATEDLY_INTERRUPTED = "segment_repeatedly_interrupted"
    ERROR_CHARACTER_PROMPT_CONTRACT_INVALID = "character_prompt_contract_invalid"
    # 单段全生命周期尝试次数达到 SEGMENT_ATTEMPT_HARD_LIMIT（纵深防御）。
    ERROR_SEGMENT_ATTEMPT_LIMIT = "segment_attempt_limit"

    # 不可恢复终态：进入后释放 active_key（置 NULL），允许同来源新建任务
    TERMINAL_STATUSES = (
        STATUS_COMPLETED,
        STATUS_FAILED,
        STATUS_CANCELLED,
    )

    # ---- resume 拦截分类 ----
    # paused/waiting_auth 调 resume 时，按 last_error_code 判断根因是否已清除。
    # 根因在外部依赖或硬门禁的错误码：盲目重跑必然再次 paused（死循环），
    # 必须由调用方确认根因已排除（如 LLM key 已修复、场景资产已补齐）后再 force 重试。
    RESUME_BLOCKED_ERROR_CODES = (
        "plan_call_failed",                # LLM 网关 4xx/5xx（如 highwayapi 403）
        "plan_timeout",                    # LLM 调用超时
        "step_watchdog_timeout",           # worker 单步 wall-clock 超时
        "new_root_location_forbidden",     # 硬门禁：剧本含 DB 缺失的顶层场景
        "location_parent_invalid",         # 硬门禁：场景父级关系非法
        # 注：location_parent_conflict 已降级为按数据库层级自动对齐（warning），
        # 不再作为硬门禁产生，无需拦截 resume。
        # 合并阶段实体身份冲突：根治后正常不触发（renumber 自动归并）；
        # 一旦触发说明规划真源级异常，盲目 resume 必然死循环，需 force 排查。
        "quality_merge_invalid",
        # 单段全生命周期尝试次数触顶（SEGMENT_ATTEMPT_HARD_LIMIT）。attempt_count
        # 在 resume 时不归零，盲目 resume 只会继续累加并再次触顶，需 force 排查
        # 该段反复失败的根因（模型/剧本/校验规则）。
        "segment_attempt_limit",
    )
    # waiting_auth 特殊：根因是 token 过期，resume 时带新 auth_token 即可解除；
    # 不带新 token 调 resume 会被拦截，要求先 /api/agent-auth/exchange 换取。
    RESUME_NEEDS_AUTH_ERROR_CODES = ("waiting_auth",)
    # 活跃态：active_key 唯一索引保护，重复提交返回同任务
    ACTIVE_STATUSES = (
        STATUS_QUEUED,
        STATUS_PLANNING,
        STATUS_GENERATING,
        STATUS_MERGING,
        STATUS_VALIDATING,
        STATUS_PUBLISHING,
        STATUS_PAUSED,
        STATUS_WAITING_AUTH,
        STATUS_CANCELLING,
    )


class SpatialPromptConstants:
    """分镜「空间提示词」改造开关与异步 3D 任务参数。

    见 storyboard_spatial_prompt_plan.md（2026-12-11）。三个已拍板决策：
    - D1：非 3D 模式也写 ``spatial_prompt`` 并原样进生图 prompt；
    - D2：3D 生成走独立调用且异步——拆分发布完即返回，3D 由后台任务生成；
    - D3：删除 ``orbit_degrees``，机位相对角色脸的环位角由 3D 派生。

    灰度顺序（P6）：先消费侧隔离（P3）→ 拆分新 schema（P1）→ 异步 3D（P2）
    → 写入侧（P4）→ 清理（P5）。各阶段独立开关，全关时旧链路行为不变。
    """
    _CONSTANT_GROUP = True

    # ---- 阶段开关（默认全关：旧链路逐字节不变）----
    # 总开关：拆分新 schema（每镜输出 spatial_prompt，拆分不再产出
    # three_scene_code / camera_anchor 自由文本等空间字段）+ 消费侧隔离
    # （3D 镜生图/视频 prompt 的空间层只来自派生事实）。
    SPATIAL_PROMPT_ENABLED = False
    # 异步 3D 生成任务（依赖 SPATIAL_PROMPT_ENABLED；关闭时回到 P1 之前的
    # 形态——拆分内联产出 three_scene_code 的旧路径）。
    SPATIAL_3D_ASYNC_ENABLED = False
    # 3D-vs-意图审核：3D 生成后对照 spatial_prompt + 派生事实逐条核对渲染
    # 画面，不一致即重生成（次数上限见下）。
    SPATIAL_INTENT_AUDIT_ENABLED = True
    SPATIAL_INTENT_AUDIT_MAX_RETRIES = 2
    # 派生事实段单独开关（P3 回退位；只关派生段，不影响 prompt schema）。
    SPATIAL_DERIVED_FACTS_ENABLED = True

    # ---- 派生事实（构图指令【机位朝向与背景】段）----
    # 派生事实条数上限（入画大件 + 角色身后背景 + 机位身后清单合计），
    # 防止 prompt 膨胀。
    SPATIAL_DERIVED_FACTS_MAX_ITEMS = 8

    # ---- GLB 场景「本镜入画清单」（【机位朝向与背景】段的追加部分）----
    # 只对绑定 glb_url 的场景生效：物体盒取自场景 GLB（与 3D 机位截图同源），
    # 按本镜机位算出「画面里应有 / 不该有」。未绑定 GLB 的场景沿用旧体块
    # 世界的派生事实，逐字节不变。依据：2026-12-19 余杭县衙大堂三镜八轮
    # 对照（40 张）——加清单后不该入画的公案 0/20 入画（不加清单 14/20）。
    SPATIAL_FRAME_LIST_ENABLED = True
    # 清单规则版本：规则变更时 +1，日志与单测据此确认线上提示词用的是哪一版。
    SPATIAL_FRAME_LIST_VERSION = 1
    # 「画面里应有」列哪几类物体。第一批只列最稳的立柱与门洞；贴边陈设的
    # 措辞和人物遮挡验证后，再把 sign / window / rail / major 加进来。
    SPATIAL_FRAME_LIST_IN_KINDS = ('pillar', 'door')
    # 「画面里不该有」只列大件、立牌与门（少提：列多了反而把东西「提」进画面）。
    # 机位身后的门照旧点名，不要改成不点名：2026-12-19 试过（分镜 14 各 5 张），
    # 不点名门并不会少（5/5 都有门），反而从左缘（大堂正门一侧）挪到画面中间
    # （点名 5/5 在左缘，不点名 4/5 在中间）。
    SPATIAL_FRAME_LIST_OUT_KINDS = ('major', 'sign', 'door')
    # 「不该有」只列出界这个角度以内、或在机位身后的物体（度）。
    SPATIAL_FRAME_LIST_OUT_MAX_GAP_DEG = 30.0
    # 离机位这么近的「不该有」物体，补一句「在镜头左/右手边」（米）。
    SPATIAL_FRAME_LIST_NEAR_M = 1.0
    # 柱心离机位不足这个距离的入画柱子不用粗分档，单独写「紧贴镜头…」；
    # 其余这么近的入画物体不写（米）。
    SPATIAL_FRAME_LIST_NEAR_SKIP_M = 0.5
    # 大件判定：包围盒水平最长边不小于该值（米）；椅子、凳子一类不算大件。
    SPATIAL_FRAME_LIST_MAJOR_MIN_M = 0.6
    # 柱子按圆柱算遮挡时的半径（米）：取包围盒水平短边的一半，夹在这个区间内。
    SPATIAL_FRAME_LIST_PILLAR_R_MIN_M = 0.08
    SPATIAL_FRAME_LIST_PILLAR_R_MAX_M = 0.6
    # 名字里的「左侧/右侧」按 GLB 世界坐标换算成「西侧/东侧」（罗盘口径：
    # +X = 东、-X = 西）：物体中心离房间中轴至少这么远才按坐标判东西，否则
    # 按编辑器约定（面向场景照片时左 = 西）（米）。
    SPATIAL_FRAME_LIST_SIDE_MIN_X_M = 0.3
    # 「应有」「不该有」各最多列几条（防 prompt 膨胀）。
    SPATIAL_FRAME_LIST_MAX_ITEMS = 8
    # 进程内缓存的 GLB 布局条数上限（按文件路径 + mtime + size 失效）。
    SPATIAL_FRAME_LIST_CACHE_MAX = 64

    # ---- 站内 glb_url → 本地路径（glb_layout._glb_local_path）----
    # 两类站内地址都要能落到本地文件，否则「本镜入画清单」与「3D 场景平面图」
    # 静默失效（读不到物体盒只返回 None，不报错、不告警）：
    # - /upload/…         3D 编辑器导出的随机名 GLB，落 upload 根；
    # - /assets/scenes/…  随仓库分发的现成房间，web 静态服务直出——前端
    #   ENV_GLB_REGISTRY 与 MCP 绑定入口用的就是这个形态。
    GLB_UPLOAD_URL_PREFIXES = ("/upload/", "upload/")
    GLB_ASSET_URL_PREFIXES = ("/assets/scenes/", "assets/scenes/")
    # /assets/scenes/ 对应的项目内目录（相对项目根）。
    GLB_ASSET_DIR = "web/assets/scenes"

    # ---- GLB 场景「3D 场景平面图」（替换空白的前端鸟瞰图，生图参考图之一）----
    # 绑定 GLB 的场景没有布景世界，前端渲染的俯视鸟瞰图几乎空白。2026-12-19
    # 拍板：这类场景改注入后端按 GLB 物体盒 + 本镜机位 + 人物站位画的平面
    # 示意图（services/storyboard_spatial/plan_figure.py），与「本镜入画清单」
    # 同一份数据。未绑定 GLB 的场景仍用前端鸟瞰图。
    # 画法版本：改动画法时 +1（产物按内容寻址落盘，版本号参与文件名）。
    #   1 首版；2 人物名字不让位置、改外移画引线（分镜14 人名叠在家具名上）。
    SPATIAL_PLAN_VERSION = 2
    SPATIAL_PLAN_WIDTH_PX = 1024
    SPATIAL_PLAN_MIN_HEIGHT_PX = 640
    SPATIAL_PLAN_MAX_HEIGHT_PX = 1400

    # ---- 3D 人偶颜色唯一真源（后端计算下发，前端只按表染色）----
    # 后端 services/storyboard_spatial/actor_palette.py 是全链路唯一配色方；
    # 前端不再自行分配颜色，只消费 /spatial-previews 下发的 actor_colors。
    # 顺序/色值与前端 spatial_actor_palette.js 的 ACTOR_PALETTE 保持一致。
    THREE_SHOT_ACTOR_COLORS_VERSION = 1
    # 同镜颜色感知色差（CIEDE2000）门槛，与配色算法配套。
    ACTOR_SHOT_MIN_COLOR_DISTANCE = 35
    # 机位截图渲染契约版本：后端配色表唯一化后升到 5。前端 three_shot_capture.js
    # CAPTURE_VER 与此保持一致（跨端测试对拍），后端消费截图时也强制校验。
    THREE_SHOT_CAPTURE_VER = 5
    # 带人偶的俯视鸟瞰渲染契约版本：色板/染色变更时同步 +1，避免旧色人偶鸟瞰与新截图同传。
    TOPVIEW_VER = 3
    THREE_SHOT_ACTOR_PALETTE = (
        ("蓝", 0x2563EB),
        ("橙", 0xF97316),
        ("绿", 0x4D7C0F),
        ("粉", 0xF9A8D4),
        ("青", 0x2DD4BF),
        ("紫", 0xC026D3),
        ("黄", 0xFBBF24),
        ("天蓝", 0x38BDF8),
        ("红", 0xE11D48),
        ("青柠", 0xA3E635),
        ("灰", 0x737373),
        ("银白", 0xF8FAFC),
    )

    # ---- 异步 3D 任务（spatial_3d_task）----
    # 任务租约：单镜 3D 生成（LLM + 守卫链 + 审核）可能到分钟级，租约按
    # 「段内串行逐镜推进」的整体任务发放，必须大于单镜 LLM 调用链预算。
    TASK_LEASE_SECONDS = 900
    LEASE_RENEW_INTERVAL_SECONDS = 120
    LEASE_RENEW_DB_TIMEOUT_SECONDS = 15
    # 单镜生成尝试上限（含传输失败）；仍失败留空 + 诊断，不阻塞其余镜。
    SHOT_MAX_ATTEMPTS = 2
    # 单次 3D 生成 LLM 调用超时与输出额度（文本生成，与世界生成不同源）。
    SPATIAL_3D_LLM_TIMEOUT_SECONDS = 240
    SPATIAL_3D_MAX_OUTPUT_TOKENS = 8192
    # 单个 3D 任务整体 wall-clock 上限（秒）：超时后任务置 failed，
    # 已写回的镜保留。必须 > TASK_LEASE_SECONDS（租约按任务发放）。
    SPATIAL_3D_TASK_TIMEOUT_SECONDS = 7200
    # 单镜单步预算（秒，worker tick 看门狗）：生成重试 + 审核重试的 LLM 链
    # 最坏情况上界；超出后本镜以当前状态收尾，租约释放、下个 tick 继续。
    SHOT_STEP_BUDGET_SECONDS = 1200
    # scheduler tick 间隔（与 script_split worker 同节奏）
    SCHEDULER_INTERVAL_SECONDS = 5

    # ---- 任务状态 ----
    STATUS_QUEUED = "queued"
    STATUS_RUNNING = "running"
    STATUS_COMPLETED = "completed"
    STATUS_FAILED = "failed"
    STATUS_CANCELLED = "cancelled"
    TERMINAL_STATUSES = (STATUS_COMPLETED, STATUS_FAILED, STATUS_CANCELLED)
    ACTIVE_STATUSES = (STATUS_QUEUED, STATUS_RUNNING)

    # ---- 任务阶段 ----
    PHASE_PENDING = "pending"
    PHASE_GENERATING = "generating"
    PHASE_AUDITING = "auditing"
    PHASE_DONE = "done"

    # ---- 单镜 3D 状态（分镜列表徽标 / 状态接口 per-shot）----
    SHOT_STATE_PENDING = "pending"      # 未生成（拆分后无 three_scene_code）
    SHOT_STATE_RUNNING = "running"      # 生成中
    SHOT_STATE_READY = "ready"          # 就绪（three_scene_code 非空）
    SHOT_STATE_FAILED = "failed"        # 失败（重试耗尽，可手动重试）

    # ---- 错误码 ----
    ERROR_SCENE_GONE = "scene_gone"                     # 写回前校验：分镜已删除/改序
    ERROR_SCENE_MODIFIED = "scene_modified"             # 写回前校验：update_at 已变
    ERROR_GENERATION_FAILED = "generation_failed"       # LLM 输出无效/守卫失败
    ERROR_INTENT_UNMET = "spatial_intent_unmet"         # 审核不一致且重试耗尽
    ERROR_LICENSE_REQUIRED = "enterprise_only"          # 商业授权门
    # 诊断 code（落 location_diagnostics，前端诊断面板可见）
    DIAG_INTENT_UNMET = "spatial_intent_unmet"

    # ---- 写回保护 ----
    # 写回前分镜 update_at 快照的检查键（任务 metadata 内）。
    SCENE_SNAPSHOT_CONFIG_KEY = "_scene_snapshots"
    # 审核重试计数键
    AUDIT_RETRY_CONFIG_KEY = "_audit_retries"


class CharacterConstants:
    """角色资产常量（model/character 与剧本拆分角色自动入库共用）。"""
    _CONSTANT_GROUP = True

    # 角色来源：用户手动创建（历史存量与角色卡提交，默认值）
    SOURCE_MANUAL = "manual"
    # 角色来源：剧本拆分发布时自动入库（见 services/storyboard_character_bootstrap_service.py，
    # 该类角色缺参考图，前端需提示用户补充）
    SOURCE_SCRIPT_SPLIT = "script_split"


class StoryboardAutoGenerateConstants:
    """Storyboard auto frame generation limits."""
    # 总览批量操作一次允许携带的最大分镜数。生成任务仍由调度器分 tick 推进，
    # 该限制主要防止异常请求构造超大的 IN 条件和响应体。
    MAX_SELECTED_SCENE_COUNT = 500
    DEFAULT_BATCH_LIMIT = 5
    MAX_BATCH_LIMIT = 20
    # limit=0（或调用方不传 limit）表示「无限制」：规划全部缺失场景，不硬截断。
    # 调度器仍按 per-tick 吞吐量（QUALITY_GRID_BATCHES_PER_TICK 等）控速，不会一次性压垮系统。
    # 显式传正整数 limit 时，才按该值截断（并受 MAX_BATCH_LIMIT 封顶）。
    UNLIMITED_BATCH_LIMIT = 0
    DEFAULT_ASSET_TYPE = "first_frame"
    RUNNING_STATUSES = (AI_TOOL_STATUS_PENDING, AI_TOOL_STATUS_PROCESSING)
    SEQUENCE_MODE_SPEED = "speed"
    SEQUENCE_MODE_BALANCED = "balanced"
    SEQUENCE_MODE_QUALITY = "quality"
    DEFAULT_SEQUENCE_MODE = SEQUENCE_MODE_BALANCED
    VALID_SEQUENCE_MODES = (
        SEQUENCE_MODE_SPEED,
        SEQUENCE_MODE_BALANCED,
        SEQUENCE_MODE_QUALITY,
    )
    IMAGE_EXISTING_POLICY_SKIP = "skip"
    IMAGE_EXISTING_POLICY_REGENERATE = "regenerate"
    VALID_IMAGE_EXISTING_POLICIES = (
        IMAGE_EXISTING_POLICY_SKIP,
        IMAGE_EXISTING_POLICY_REGENERATE,
    )
    # quality 模式下，子场景缺图时阻止首帧生图的重试上限（tick 次数）。
    # 无运行中的场景九宫格且超过上限时严格失败，禁止降级无参考生图。
    # 调度器默认 10s/tick，30 次 ≈ 5 分钟。
    QUALITY_WAIT_MAX_TICKS = 30
    # quality mode waits for the previous group's last first-frame before submitting
    # the next group grid. Cap that wait too, otherwise one missing previous frame
    # can keep the whole batch active forever.
    QUALITY_PREVIOUS_REFERENCE_WAIT_MAX_TICKS = 30
    # balanced/speed 模式：location 参考图等待超时 tick 数。
    # 缺参考图且有运行中（可能已卡死的）九宫格任务时，保持 PENDING 等待；
    # 超过此上限后放弃等待，降级为 t2i 文生图（保证生图不卡住）。
    # 与 QUALITY_WAIT_MAX_TICKS 对齐，30 次 ≈ 5 分钟。
    BALANCED_LOCATION_REFERENCE_WAIT_MAX_TICKS = 30
    # 空镜底图等待预算在 BATCH_SCHEDULER_INTERVAL_SECONDS 之后计算。
    QUALITY_GRID_BATCHES_PER_TICK = 2
    ERROR_GRID_FIRST_FRAME_FAILED = "grid_first_frame_failed"
    # 登录会 delete_by_user_id 全量轮换 user_tokens（AuthService.login），批次 job
    # 快照的 auth_token 可能在批次执行中途失效（真机 2026-11-20 故事板15 分镜10/11
    # 尾镜 401「登录已过期」终态失败）。调度器提交前按 job.user_id 重新解析该用户
    # 当前有效 token；存量「登录已过期」终态失败 item 允许复活一次，标记写进
    # item.extra_json 防复活循环。
    LOGIN_EXPIRED_ERROR_KEYWORD = "登录已过期"
    LOGIN_TOKEN_RECOVERED_ONCE_FLAG = "login_token_recovered_once"
    # 宫格失败降级单图时，单图提交本身失败的错误码（与宫格失败码区分，不再二次降级）。
    ERROR_GRID_FALLBACK_SUBMIT_FAILED = "grid_fallback_submit_failed"
    ERROR_LOCATION_REFERENCE_GENERATION_FAILED = "location_reference_generation_failed"
    ERROR_PREVIOUS_GROUP_FAILED = "previous_group_failed"
    ERROR_PREVIOUS_GROUP_REFERENCE_TIMEOUT = "previous_group_reference_timeout"
    ERROR_BATCH_ITEM_RUNNING_TIMEOUT = "batch_item_running_timeout"
    ERROR_QUALITY_PARENT_REFERENCE_MISSING = "quality_parent_reference_missing"
    ERROR_SCENE_PLATE_FAILED = "scene_plate_failed"
    ERROR_WAITING_LOCATION_REFERENCES = "waiting_location_references"
    # 等待用户会话超时 / 账号不可用（见 SESSION_WAIT_TIMEOUT_SECONDS）。
    ERROR_SESSION_WAIT_TIMEOUT = "session_wait_timeout"
    ERROR_USER_UNAVAILABLE = "user_unavailable"
    LOCATION_REFERENCE_RETRY_AFTER_MS = 3000
    BATCH_RUNNING_ITEM_TIMEOUT_SECONDS = 2 * 60 * 60
    # 后台批次/宫格任务不复用创建时刻的 auth_token 快照，而是按归属用户解析
    # 「当前有效会话」（services/background_session_service.py）。单会话语义下
    # 重新登录/登出/改密都会删旧 token，排队或运行中的任务若沿用快照必然 401 判死
    # （2026-12-06 批次 2903：排队 23 分钟期间用户重新登录，轮到时整批失败）。
    # 用户暂时没有有效会话时任务原地等待而非判死；自开始等待起累计超过此时长
    # 仍无会话，才按 SESSION_WAIT_TIMEOUT 失败收口。等待期间不计入
    # BATCH_RUNNING_ITEM_TIMEOUT_SECONDS。
    SESSION_WAIT_TIMEOUT_SECONDS = 24 * 60 * 60
    SESSION_STATE_OK = "ok"
    SESSION_STATE_WAITING = "waiting"
    SESSION_STATE_FORBIDDEN = "forbidden"
    # 单轮 tick 额外轻处理「等待会话」批次的读取上限。等待中的批次不占
    # BATCH_SCHEDULER_JOB_LIMIT 名额，只做对账/恢复/超时检查，不提交生成。
    SESSION_WAITING_SCAN_LIMIT = 200
    # 状态接口/409 载荷的 queue_state：批次创建即置 running，单看 status 分不清
    # 「还没排到」和「已在生成」，故单独给出排队态。
    QUEUE_STATE_QUEUED = "queued"                  # 已创建，尚未拿到调度名额
    QUEUE_STATE_WAITING_SESSION = "waiting_session"  # 等待用户重新登录
    QUEUE_STATE_RUNNING = "running"                # 已被调度器处理过
    BATCH_JOB_STATUS_PENDING = 0
    BATCH_JOB_STATUS_RUNNING = 1
    BATCH_JOB_STATUS_COMPLETED = 2
    BATCH_JOB_STATUS_FAILED = -1
    BATCH_JOB_STATUS_PARTIAL = 3
    BATCH_ITEM_STATUS_PENDING = 0
    BATCH_ITEM_STATUS_RUNNING = 1
    BATCH_ITEM_STATUS_COMPLETED = 2
    BATCH_ITEM_STATUS_FAILED = -1
    BATCH_ITEM_STATUS_SKIPPED = 3
    BATCH_SCHEDULER_INTERVAL_SECONDS = 7
    # 人物生图前等待空镜底图。上游仍在处理或下载时继续等。
    # 失败终态马上结束这次宫格；满 8 分钟仍无终态视为卡住。
    # 宫格失败后改逐镜单张，不退回场景库照片加 3D 截图。
    # 效果模式改按视线夹角共用一张底图。夹角不超过该度数的镜头不重复生图。
    SCENE_PLATE_SAME_VIEW_DEGREES = 15
    SCENE_PLATE_WAIT_TIMEOUT_SECONDS = 8 * 60
    SCENE_PLATE_WAIT_MAX_TICKS = (
        SCENE_PLATE_WAIT_TIMEOUT_SECONDS + BATCH_SCHEDULER_INTERVAL_SECONDS - 1
    ) // BATCH_SCHEDULER_INTERVAL_SECONDS
    # ---- 场景朝向分桶缓存（scene_plate_angle_cache，t2i/image_edit 空场景图） ----
    # 偏角 = normalize180(机位罗盘方位角 - location.reference_yaw)，范围 (-180°, 180°]；
    # 两个角度同口径（compass.azimuth_deg：0=北=-Z、90=东=+X，顺时针）。
    # |Δ| < DELTA_MIN（90°）用场景库默认照片；|Δ| ≥ 90° 用该场景该画幅的一张对面图。
    # 对面半圈不再按 60° 分格起名或分库存。标签固定为 SCENE_PLATE_OPPOSITE_LABEL。
    # 每场景 (location, 画幅) 只保留这一张，已有则复用，绝不另建（多图会互相矛盾）。
    # 生成带 3D 俯视鸟瞰图做参考（image_edit），无鸟瞰或失败降级纯 t2i。
    SCENE_PLATE_DELTA_MIN = 90
    SCENE_PLATE_OPPOSITE_LABEL = "对面"
    # t2i 出图等待上限（前端轮询 budget；超时前端静默降级默认照片，不阻断生图）
    SCENE_PLATE_T2I_WAIT_TIMEOUT_SECONDS = 5 * 60
    # ---- 场景顶视图（由场景默认照片 AI 生成，替代默认照片作场景项参考） ----
    # 每场景一张（location 级，跨故事板共享），生成一次复用；默认照片变更即失效重做。
    SCENE_PHOTO_TOPVIEW_SOURCE = "scene_photo_top_view"
    SCENE_PHOTO_TOPVIEW_LABEL = "顶视图"
    SCENE_PHOTO_TOPVIEW_RATIO = "16:9"
    # 生成提示词：用户拍板口径——一句「我需要本图的顶视图」即可。
    SCENE_PHOTO_TOPVIEW_PROMPT = "我需要本图的顶视图"
    # 生图前兜底 ensure 时前端最多等这么久，仍未就绪就放行（后端回退默认照片）。
    # 2026-12-07 实测校准：单张 edit_image 从提交到落库约 **155 秒**
    # （20:19:43 提交 → 20:22:18 落库），旧值 60s 必然超时 → 首次生图踩空
    # （没有场景参考图、各分镜纹理不一致）。180s 留 25s 余量。
    # 前端常量 PHOTO_TOPVIEW_WAIT_TIMEOUT_MS 与此对齐（web/js/storyboard/photo_topview_cache.js）。
    PHOTO_TOPVIEW_WAIT_SECONDS = 180
    PHOTO_TOPVIEW_POLL_INTERVAL_SECONDS = 3
    # 后台预生成（场景照片落库后 fire-and-forget）并发上限，防一次性打爆生图队列。
    PHOTO_TOPVIEW_AUTO_MAX_CONCURRENT = 2
    # 单张 edit_image 提交 + 轮询终态的硬超时（超时常量统一在此维护）。
    PHOTO_TOPVIEW_GENERATE_TIMEOUT_SECONDS = 10 * 60
    PHOTO_TOPVIEW_POLL_INTERVAL_SECONDS_BACKEND = 5
    # ---- 场景宽幅环境参考图（默认照片向左右扩写，21:9；非真 360°） ----
    # 每场景一张，与顶视图并列存 location.reference_images；默认照片变更即失效。
    SCENE_WIDE_SOURCE = "scene_photo_wide"
    # 落盘目录（upload 下相对子路径与对应 URL 前缀）：落库与审查按前缀识别
    # 当次实际发出的宽幅图共用同一份真源，避免路径漂移。
    SCENE_WIDE_UPLOAD_SUBDIR = ("location", "wide")
    SCENE_WIDE_URL_PREFIX = "/upload/" + "/".join(SCENE_WIDE_UPLOAD_SUBDIR) + "/"
    SCENE_WIDE_LABEL = "宽幅环境图"
    SCENE_WIDE_RATIO = "21:9"
    # 条目风格版本：画法/投影变化时递增/改名，旧版本条目直接判为不可用并自动重做。
    # 首个无版本号的直线扩写版（旧）自动失效；当前为球面展开 equirectangular + 严格无人版。
    SCENE_WIDE_STYLE_VERSION = "equirect_no_people_v1"
    SCENE_WIDE_PROMPT = (
        "以参考照片为场景依据，生成同一个空房间的360°等距圆柱全景环境图（equirectangular panorama），"
        "水平方向环绕房间一周、左右边缘尽量无缝衔接，地平线位于画面垂直中线。"
        "保持参考照片的建筑结构、门窗位置、原有陈设样式、材质、色调和光照方向一致，"
        "把照片两侧及身后未拍到的同一房间空间自然补全为完整的球面展开全景。"
        "【硬性禁人】画面中绝对禁止出现任何人物、人影、人像、背影、剪影、人群或身体局部，"
        "参考照片里如果有任何人也必须全部移除，只保留空无一人的房间、家具与陈设，不添加水印。"
        "no people, no persons, no human figures, no silhouettes, no crowds, empty scene without people. "
        "360 degree equirectangular panorama, spherical projection, seamless horizontal wrap, "
        "horizon at the vertical center, VR ready"
    )
    SCENE_WIDE_IMAGE_SIZE = "1K"
    # 必须显式锁定支持 21:9 的模型（默认 nano-banana-3，id=62）：不传 task_type 时 edit_image
    # 会落到用户默认图片编辑模型（GPT Image 2，不支持 21:9），驱动再把未知比例回退成 1:1 方图。
    SCENE_WIDE_TASK_TYPE_ID = TaskTypeId.NANO_BANANA_3_IMAGE
    # 落库前按实际像素校验宽高比，允许模型输出的 21:9 取整偏差（相对容差 ±5%）。
    SCENE_WIDE_RATIO_TOLERANCE = 0.05
    # 与顶视图同一生成队列口径；内层同步轮询也必须能自行到时退出。
    SCENE_WIDE_AUTO_MAX_CONCURRENT = 2
    SCENE_WIDE_GENERATE_TIMEOUT_SECONDS = PHOTO_TOPVIEW_GENERATE_TIMEOUT_SECONDS
    SCENE_WIDE_POLL_INTERVAL_SECONDS_BACKEND = PHOTO_TOPVIEW_POLL_INTERVAL_SECONDS_BACKEND
    # 生图参考图只做按体积保质压缩，不使用 VL 读图的强制像素上限。
    SCENE_WIDE_MAX_SIZE_MB = 10.0
    SCENE_WIDE_JPEG_QUALITY_MIN = 75
    BATCH_SCHEDULER_JOB_LIMIT = 10
    # BATCH_SCHEDULER_JOB_LIMIT 支持管理后台热更新（system_config:
    # storyboard.batch_scheduler_job_limit），此为其合法区间钳制边界。
    # 上限防止误填超大值导致单轮 tick 对账查询过多拖慢调度器。
    BATCH_SCHEDULER_JOB_LIMIT_MIN = 1
    BATCH_SCHEDULER_JOB_LIMIT_MAX = 200


class StoryboardAudioGenerateConstants:
    """Storyboard dialogue audio generation limits and stable skip reasons."""
    ENABLE_AUTO_AFTER_SCRIPT_SPLIT = True
    MAX_AUTO_SUBMIT_PER_SPLIT = 100
    # 单个 publishing step 的配音对账批量大小（非整次拆分永久上限）。
    # remaining>0 时保持 publishing，下个 worker tick 继续对账，不会永久 skip。
    # 见 docs/storyboard/storyboard_auto_voiceover_after_split_design.md §10。
    AUTO_VOICEOVER_SUBMIT_BATCH_SIZE = 100
    SKIP_REASON_EMPTY_TEXT = "empty_text"
    SKIP_REASON_MISSING_REFERENCE_AUDIO = "missing_reference_audio"
    SKIP_REASON_ALREADY_HAS_SELECTED_AUDIO = "already_has_selected_audio"
    SKIP_REASON_LIMIT_REACHED = "limit_reached"
    SKIP_REASON_SUBMIT_FAILED = "submit_failed"
    SKIP_REASON_NARRATION_WITHOUT_VOICE = "narration_without_voice"
    SKIP_REASON_NO_DIALOGUE = "no_dialogue"
    SKIP_REASON_USES_VIDEO_AUDIO = "uses_video_audio"


class VoiceReplaceJobStatus:
    """video_voice_replace_job.status 取值。"""
    QUEUED = "queued"
    ASR = "asr"
    MATCHING = "matching"
    WAIT_CONFIRM = "wait_confirm"
    CONVERTING = "converting"
    MUXING = "muxing"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class VoiceReplaceConstants:
    """成片对白音色替换：对齐阈值、超时、本机推理地址。"""
    _CONSTANT_GROUP = True

    SCORE_AUTO = 0.45
    SCORE_LLM = 0.25
    UNMATCHED_ASR_RATIO_CONFIRM = 0.40
    SUBSTRING_SCORE = 1.0
    WEIGHT_RECALL = 0.4
    WEIGHT_PRECISION = 0.4
    WEIGHT_PINYIN_RECALL = 0.2
    WINDOW_GAP_PENALTY = 0.01

    METHOD_SINGLE_SPEAKER = "single_speaker"
    METHOD_TEXT = "text"
    METHOD_PINYIN = "pinyin"
    METHOD_ORDER = "order"
    METHOD_SKIPPED = "skipped"

    STATUS_AUTO = "auto"
    STATUS_NEEDS_LLM = "needs_llm"
    STATUS_WAIT_CONFIRM = "wait_confirm"
    STATUS_SKIP = "skip"

    SKIP_NO_DIALOGUE = "no_dialogue"
    SKIP_NO_SPEECH = "no_speech"
    SKIP_NO_VIDEO = "no_video"
    SKIP_DIGITAL_HUMAN = "digital_human"
    SKIP_MISSING_REFERENCE_AUDIO = "missing_reference_audio"
    SKIP_ALREADY_COMPLETED = "already_completed"

    SOURCE_STORYBOARD_SCENE = "storyboard_scene"
    SOURCE_WORKFLOW_NODE = "workflow_node"

    IN_FLIGHT_STATUSES = (
        VoiceReplaceJobStatus.QUEUED,
        VoiceReplaceJobStatus.ASR,
        VoiceReplaceJobStatus.MATCHING,
        VoiceReplaceJobStatus.CONVERTING,
        VoiceReplaceJobStatus.MUXING,
    )

    # 推理服务兜底地址（公网入口）。生产可经 yaml voice_replace.* 或环境变量覆盖；禁止前端直连。
    ASR_BASE_URL = "http://47.98.190.124:60000"
    ASR_SEGMENTS_PATH = "/api/v1/asr_segments"
    UVR_BASE_URL = "http://47.98.190.124:60001"
    UVR_SEPARATE_PATH = "/api/v1/uvr"
    # VC 后端：Vevo2（Amphion style-preserved VC，效果优于 Seed-VC，主力）。
    VEVO2_BASE_URL = "http://47.98.190.124:60002"
    VEVO2_CONVERT_PATH = "/api/v1/convert"
    # Seed-VC（Gradio）保留作回退。
    SEEDVC_BASE_URL = "http://150.158.44.98:17860"
    SEEDVC_PREDICT_PATH = "/gradio_api/call/predict"

    ASR_TIMEOUT = 60
    UVR_TIMEOUT = 180
    VEVO2_TIMEOUT = 300
    SEEDVC_TIMEOUT = 180
    FFMPEG_TIMEOUT = 120
    HTTP_CONNECT_TIMEOUT = 10
    DOWNLOAD_TIMEOUT = 120
    SEEDVC_MAX_CONCURRENCY = 1

    CROSSFADE_MS = 60
    # 切段送 VC 时前后各留的上下文（秒）。~1.5s 纯对白会转糊；整段含静音又会把环境声变成胡话。
    VC_CONTEXT_PAD_SECONDS = 1.5
    SCHEDULER_INTERVAL_SECONDS = 8
    JOB_BATCH_LIMIT = 1

    # Vevo2 flow-matching 采样步数（官方默认 32）。
    VEVO2_FM_STEPS = 32
    SEEDVC_STEPS = 30
    SEEDVC_LENGTH = 1.0
    SEEDVC_CLARITY = 0.5
    SEEDVC_SIMILARITY = 0.5
    SEEDVC_TOP_P = 0.9
    SEEDVC_TEMPERATURE = 1.0
    SEEDVC_REPETITION = 1.0

    AUDIO_SAMPLE_RATE = 44100
    AUDIO_CHANNELS = 1
    WORK_SUBDIR = "voice_replace"
    RESULT_FILENAME = "result.mp4"
    EXTRACTED_WAV = "source.wav"
    UVR_VOCALS_FILENAME = "vocals.wav"
    UVR_INSTRUMENTAL_FILENAME = "instrumental.wav"


class EmotionVectorConstants:
    """IndexTTS 情感向量维度约定（与 web/js/pages/audio_generate.js 对齐）。

    算法与启用门禁在 enterprise 的 dialogue_emotion Provider 中；
    此处仅公开标签/上限，供前端摘要与文档引用。
    """
    LABELS = ("喜", "怒", "哀", "惧", "厌恶", "低落", "惊喜", "平静")
    DIM = 8
    MAX_SUM = 1.5
    MAX_EACH = 1.5
    DEFAULT_VEC = (0.0,) * 8
    CONTROL_METHOD_SAME_AS_REF = 0
    CONTROL_METHOD_VECTOR = 2


class StoryboardDigitalHumanConstants:
    """Storyboard digital-human (lip-sync) — 统一 MiniMax H3。"""
    # 分镜对口型固定 MiniMax H3（task_type=35）；不再路由 Wan2.2 / LTX2.3。
    TASK_TYPE = TaskTypeId.DIGITAL_HUMAN_MINIMAX_H3
    # 手部微动用条件从句表达、由视频模型对照首帧自行判断（分镜链无 VL 分析步骤，
    # 不新增 LLM 调用）：无手图片不生效，避免凭空"长出手"；幅度限定手指/手腕级别，
    # 身体其余部分锁定，避免引入段间漂移（同 12815 教训）
    DEFAULT_PROMPT = ("图片1中的角色在说话。如画面中可见手部，手部配合说话有细微自然的动作"
                      "（手指轻动、手腕微转），身体其余部分保持不动。")
    ERROR_AUDIO_REQUIRED = "audio_required"
    ERROR_AUDIO_PENDING = "audio_pending"
    ERROR_AUDIO_FAILED = "audio_failed"
    ERROR_NO_DIALOGUE = "no_dialogue"
    ERROR_MISSING_IMAGE = "missing_image"
    ERROR_MULTI_SPEAKER = "multi_speaker"
    ERROR_MODEL_UNAVAILABLE = "digital_human_model_unavailable"
    ERROR_UNSUPPORTED_RATIO = "unsupported_ratio"
    ERROR_AUDIO_MERGE_FAILED = "audio_merge_failed"
    SKIP_REASON_MISSING_AUDIO = "missing_audio"
    SKIP_REASON_AUDIO_PENDING = "audio_pending"
    SKIP_REASON_MISSING_IMAGE = "missing_image"
    SOURCE = "storyboard_digital_human"
    # 可观测原因（历史兼容字段名 routing_reason）
    ROUTING_REASON_MINIMAX = "minimax_h3_only"
    # [已废弃] 原双模型路由原因，仅兼容旧 extra_config / 测试
    ROUTING_REASON_LTE_1S = "speech_duration_lte_1s"
    ROUTING_REASON_GT_1S = "speech_duration_gt_1s"
    ROUTING_REASON_UNKNOWN = "speech_duration_unknown"
    # 模型标识（plan.model / extra_config.digital_human_model）
    MODEL_MINIMAX_H3 = "minimax_h3"
    # [已废弃] 历史模型标识
    MODEL_WAN = "wan2.2"
    MODEL_LTX = "ltx2.3"
    # 音频输入角色（extra_config.audio_input_role）
    AUDIO_ROLE_VOICE_REFERENCE = "voice_reference"  # 已不用于 MiniMax
    AUDIO_ROLE_SPEECH_AUDIO = "speech_audio"
    # MiniMax 视频时长（秒）
    MIN_VIDEO_DURATION = 4
    MAX_VIDEO_DURATION = 10
    DEFAULT_VIDEO_DURATION = 10
    # 分辨率 → 最长边（node 213）
    DEFAULT_RESOLUTION = "720P"
    DEFAULT_MAX_EDGE = 1280
    DEFAULT_START_SECOND = 0
    RESOLUTION_TO_MAX_EDGE = {
        "480P": 720,
        "480p": 720,
        "720P": 1280,
        "720p": 1280,
        "1080P": 1920,
        "1080p": 1920,
    }


class ComposeJobConstants:
    """数字人分段拼接编排（task/compose_task.py）。

    编排任务自身不生成内容、不计费：只轮询各段状态、补缺口段、拼成片。
    重试预算与「等待」解耦——等待段完成不消耗 try_count（否则长任务未跑完
    就被判死），只有补段/拼接等真实动作失败才消耗。
    """
    # 对外 project_id 前缀（前端按不透明字符串透传，get-status 据此分发到 compose_jobs）
    PROJECT_ID_PREFIX = "compose_"
    # 编排主循环间隔（秒），与 generate_video 同频
    POLL_INTERVAL_SECONDS = 5
    # 等待段完成时的重新调度间隔（秒）；段平均 4-10 分钟，无需高频空转
    WAIT_RESCHEDULE_SECONDS = 10
    # 补段/拼接失败的重试预算（次）。按段数上限 40 段、每段最多补 2 次估算，
    # 留足余量；超过则整单 FAILED。
    MAX_RETRY_COUNT = 100
    # 段已完成但 result_url 为远端地址（download_queue 兜底残留）时，
    # compose 侧自行下载的最大尝试次数，超过则降级为缺口补段
    SEGMENT_REMOTE_DOWNLOAD_MAX_ATTEMPTS = 3
    # 每轮主循环最多自愈几个远端残留段（自愈是同步 HTTP 下载，串行做法会在
    # 40 段全残留时把调度线程堵上数十分钟，导致其他编排单停摆）
    SEGMENT_HEAL_PER_ROUND = 2
    # 拼接失败重试上限（独立于补段的 MAX_RETRY_COUNT）。
    # 拼接失败多为确定性错误（文件损坏/缺音轨），用 100 次补段预算重试会
    # 在退避封顶 96s 下空转数小时并反复吃 CPU
    CONCAT_MAX_ATTEMPTS = 3
    # ffmpeg 拼接超时（秒）与执行线程池大小（AGENTS.md R9/R10：模块级长寿
    # executor，future.result 必须显式 timeout）
    CONCAT_TIMEOUT_SECONDS = 600
    CONCAT_EXECUTOR_MAX_WORKERS = 2


class StoryboardAgentReadConstants:
    """Read-only discovery limits for storyboard agent commands."""
    DEFAULT_PAGE_SIZE = 20
    MAX_PAGE_SIZE = 200
    DEFAULT_WORLD_CONTEXT_PAGE_SIZE = 100
    STORY_OUTLINE_PREVIEW_CHARS = 50


class StoryboardAgentCommandConstants:
    """Storyboard agent command fallback values."""
    # 2026-08：gemini-3-flash-preview 已下线（20260825_disable_gem3flash 迁移），默认切 deepseek-v4-flash
    DEFAULT_SCRIPT_SPLIT_MODEL = "deepseek-v4-flash"
    SCRIPT_SPLIT_MODEL_PREFERENCE_TYPE = "script_split_llm_model"
    # split-from-script 的 max_group_duration（每幕/段最长时长，秒）范围。
    # 强制 10~15：镜头过短（<10）会让分段碎、画面增多，导致同世界画风一致性下降；
    # 上限 15 与视频模型单段时长上限对齐。默认值 15（最大限度保留画风一致）。
    MAX_GROUP_DURATION_DEFAULT = 15
    MAX_GROUP_DURATION_MIN = 10
    MAX_GROUP_DURATION_MAX = 15


class DialogueTtsSpeedConstants:
    """对话配音语速常量。

    speed 为「语速」语义：1.0 正常，>1 更快，<1 更慢。
    IndexTTS-2.5 POST /tts_url 的 duration_factor（时长因子，>1 变慢）取值范围
    0.5~2.0；换算 duration_factor = 1/speed 后两者范围恰好对称，不会越界。
    """
    DEFAULT = 1.0
    MIN = 0.5
    MAX = 2.0


def normalize_dialogue_tts_speed(value) -> float:
    """语速归一化：非法/越界值收敛到 [MIN, MAX]，非法输入返回 DEFAULT。"""
    try:
        speed = float(value)
    except (TypeError, ValueError):
        return DialogueTtsSpeedConstants.DEFAULT
    if speed != speed:  # NaN
        return DialogueTtsSpeedConstants.DEFAULT
    return round(min(DialogueTtsSpeedConstants.MAX,
                     max(DialogueTtsSpeedConstants.MIN, speed)), 2)


# 向后兼容别名 - Tasks 状态
TASK_STATUS_QUEUED = TaskStatus.QUEUED
TASK_STATUS_PROCESSING = TaskStatus.PROCESSING
TASK_STATUS_COMPLETED = TaskStatus.COMPLETED
TASK_STATUS_FAILED = TaskStatus.FAILED
TASK_STATUS_SYNC_QUEUED = TaskStatus.SYNC_QUEUED
TASK_STATUS_WAITING_PARAM_PREPARE = TaskStatus.WAITING_PARAM_PREPARE
TASK_STATUS_WAITING_BEFORE_FINISH = TaskStatus.WAITING_BEFORE_FINISH
TASK_STATUS_CANCELLED = TaskStatus.CANCELLED

# 向后兼容别名 - AI Audio 状态
AI_AUDIO_STATUS_PENDING = AIAudioStatus.PENDING
AI_AUDIO_STATUS_PROCESSING = AIAudioStatus.PROCESSING
AI_AUDIO_STATUS_FAILED = AIAudioStatus.FAILED
AI_AUDIO_STATUS_COMPLETED = AIAudioStatus.COMPLETED

class GridConfig:
    """宫格拆分配置常量"""
    SIZE_2X2 = 4                          # 2x2 宫格（标准版）
    SIZE_3X3 = 9                          # 3x3 宫格（加强版）
    VALID_SIZES = (4, 9)                  # 允许的宫格大小
    DEFAULT_SIZE_BY_TYPE = {1: 4, 7: 9}   # AI工具类型 → 默认宫格大小
    LOCK_TIMEOUT_SECONDS = 120            # 文件锁超时（秒）
    IMAGE_DOWNLOAD_TIMEOUT = 60.0         # 下载原图超时（秒）
    MAX_ATTEMPTS = 120                    # grid 生图轮询最大尝试次数：scheduler 每 10s 轮询一次，120 次 ≈ 20 分钟总超时
    VALIDATION_MAX_SCAN_SIZE = 1024       # 宫格几何校验时的最长边缩放上限
    VALIDATION_POSITION_TOLERANCE_RATIO = 0.05  # 分割线允许偏离理论位置的比例
    VALIDATION_SEPARATOR_HALF_WIDTH = 1    # 搜索分割线时取中心线两侧像素宽度
    VALIDATION_SEPARATOR_SIDE_WIDTH = 5    # 计算分割线两侧对比时的采样宽度
    VALIDATION_MIN_LINE_COVERAGE = 0.75    # 分割线贯穿比例阈值（细线友好采样后真实宫格普遍≥0.9；普通照片单格可达0.7，不宜再低）
    VALIDATION_MIN_CELL_UNIFORMITY = 0.90  # 同方向 cell 尺寸最小/最大比例阈值
    # 占位格识别阈值：中位数 + 极暗/极亮像素占比 双条件判定。中位数不受占位格里穿过的
    # 白色分割线干扰（分割线像素占比小）；但夜景/暗场等真实场景 cell 中位数也可能 ≤15，
    # 故叠加占比条件：纯黑占位格极暗像素占比实测 >0.97，纯白占位格极亮占比实测 ≈0.84，
    # 而暗色场景格极暗占比 ≤0.5（月亮/灯光/反射面拉高分布）。
    VALIDATION_PLACEHOLDER_DARK_MAX = 15.0    # 极暗像素灰度上限（median 与占比共用）
    VALIDATION_PLACEHOLDER_BRIGHT_MIN = 240.0 # 极亮像素灰度下限（median 与占比共用）
    VALIDATION_PLACEHOLDER_DARK_RATIO_MIN = 0.90   # 极暗像素占比 ≥ 此值才算纯黑占位格
    VALIDATION_PLACEHOLDER_BRIGHT_RATIO_MIN = 0.75 # 极亮像素占比 ≥ 此值才算纯白占位格
    # 占位格友好旁路的宽松阈值（仅旁路使用，严格校验绝不用）：
    # 旁路已确认图像含占位格，对占位区缺失的分割线用理论位置兜底后，仍需校验有内容段的
    # 分割线质量。此处放宽以容忍占位格边缘对 coverage 的轻微影响，但不能低到让普通照片
    # 蒙混（普通照片无占位格，根本进不了旁路，故此阈值不影响严格校验对普通照片的拦截）。
    VALIDATION_PLACEHOLDER_TOLERANT_MIN_COVERAGE = 0.60
    VALIDATION_PLACEHOLDER_TOLERANT_MIN_UNIFORMITY = 0.80
    STORYBOARD_FIRST_FRAME_VALIDATION_MAX_RETRIES = 2  # 分镜首帧宫格几何校验失败后的重试次数
    LOCATION_REFERENCE_VALIDATION_MAX_RETRIES = 2      # 场景参考图宫格(item_type=5)几何校验失败后的重试次数（原 max_retries=0 零重试直接判死刑）

    # 孤立 grid split pipeline step 兜底清理：每轮扫描的上限。
    # 用于清理「grid_image_tasks 已进入失败终态，但绑定的 ai_tool_pipeline_steps 仍卡在 PENDING」的孤儿记录，
    # 避免全局调度器（task.pipeline_processor）每 13s 反复 skip 刷日志。
    GRID_SPLIT_ORPHAN_CLEANUP_LIMIT = 50

    # 轮询 ComfyUI 时连续认证失败（401/403）的终止阈值：
    # grid_image_tasks.auth_token 是任务创建时的快照，用户 token 失效/轮换后轮询必然 401，
    # 重试毫无意义。连续失败达到该次数即把任务标记为 FAILED 终态，避免每 10s 无限刷
    # 401 WARNING（生产事故见 app.2026-09-29：任务 1337_0_50937 连续 401 共 105 次）。
    # 3 次 × 10s 轮询间隔 ≈ 30s，足以排除 ComfyUI 侧瞬时 401 误伤（如网关抖动）。
    AUTH_FAILURE_TERMINATION_LIMIT = 3

    # 任务心跳超时（秒）：scheduler 每轮轮询都会对 QUEUED/PROCESSING 任务
    # increment_try_count（会刷新 updated_at），正常进行时 updated_at 最多
    # 落后一个轮询周期。若 updated_at 长时间（默认 30 分钟）未变，说明轮询
    # 链已断（scheduler 重启丢任务/进程卡死/任务行沦为孤儿），此时
    # 「该项目正在生成图片中」的互斥拒绝是误报——把这种僵死任务标记为
    # TIMEOUT 终态并放行重新提交（真机 2026-11-30：任务 2_309门前 卡在
    # running、update_time 冻结，用户无法覆盖提交）。
    STALE_PROCESSING_TIMEOUT_SECONDS = 1800

    # 分镜首帧宫格（i2i）目标分辨率映射：4宫格→2K，9宫格→4K。
    # 模型不支持目标值时，由 _pick_grid_image_size 自动降级到不超过目标的最大支持档位。
    GRID_SIZE_IMAGE_SIZE_MAP = {
        SIZE_2X2: "2K",
        SIZE_3X3: "4K",
    }

    # 占位符名称：不足 grid_size 个时补位用，切图回写时跳过（不创建/不回写 location）
    PLACEHOLDER_NAMES = frozenset({'placeholder', 'pure black background'})

    @classmethod
    def is_placeholder(cls, name: str) -> bool:
        """判断名称是否为宫格占位符（大小写不敏感）。"""
        return bool(name) and str(name).strip().lower() in cls.PLACEHOLDER_NAMES

    # 宫格生图全局防文字指令：附加在 grid_prompt JSON 中，抑制生图模型在格子内/格子间输出文字、字幕、镜头编号
    GRID_OUTPUT_CONSTRAINTS_NO_TEXT = (
        "High-quality image grid. Strictly NO TEXT, NO CAPTIONS, NO SUBTITLES, "
        "NO SCRIPT NARRATION, NO NUMBERS, NO SHOT LABELS anywhere in the image "
        "(including below/under each cell). Clean visual composition only, pure "
        "grid of images with no text areas or blank caption bars."
    )

    # 向后兼容：旧名称语义含混，新的宫格 prompt 不再输出 style_guidance 字段。
    STYLE_GUIDANCE_NO_TEXT = GRID_OUTPUT_CONSTRAINTS_NO_TEXT


# 向后兼容别名 - 宫格拆分
GRID_SIZE_2X2 = GridConfig.SIZE_2X2
GRID_SIZE_3X3 = GridConfig.SIZE_3X3
GRID_VALID_SIZES = GridConfig.VALID_SIZES
GRID_DEFAULT_SIZE_BY_TYPE = GridConfig.DEFAULT_SIZE_BY_TYPE
GRID_LOCK_TIMEOUT_SECONDS = GridConfig.LOCK_TIMEOUT_SECONDS
GRID_IMAGE_DOWNLOAD_TIMEOUT = GridConfig.IMAGE_DOWNLOAD_TIMEOUT

class PipelineConfig:
    """ai_tool_pipeline_steps 卡死步骤回收配置。

    背景（生产事故 app.2026-09-14 起）：step 6759（h3_prompt_optimize）长期停留在
    PROCESSING 且 async_task_id 为 NULL——dispatch 将状态置为 PROCESSING 后、建立
    async_task 关联前进程异常退出，留下永久孤儿。调度器每 13s 扫到即刷一条 WARNING，
    且所属 ai_tool 的 param_prepare 阶段永久挂起（15+ 天、日均 ~6600 条日志）。

    回收策略：updated_at 超过超时阈值仍无 async_task_id 的 PROCESSING 步骤，由调度器
    每轮开始时批量标记为 FAILED；下游 visual_task._check_pipeline_stage 检测到步骤
    失败后会终结 ai_tool/tasks 并退款（走正常失败链路，无需特殊处理）。
    超时判定在 SQL 层用 NOW() - INTERVAL 完成，不受应用与数据库时区差异影响。
    """
    # 卡死判定阈值（秒）：PROCESSING 且无 async_task_id 持续超过该时长即回收。
    # 正常步骤 dispatch 后 13s 内就会写回 async_task_id 或转终态，1 小时余量充足。
    STUCK_PROCESSING_WITHOUT_ASYNC_TASK_TIMEOUT_SECONDS = 3600
    # 单轮最大回收条数，避免一次回收过多导致日志/下游处理突刺。
    STUCK_PROCESSING_RECOVER_LIMIT = 20

class LocationReferenceStatus:
    """
    分镜首帧生图对 location 参考图的依赖状态。

    用于 Phase 6「外部 location grid readiness check」：当子场景 location.reference_image
    尚未就绪时，决定首帧生图是等待、降级还是兜底。
    """
    READY = 'ready'                              # 子场景 reference_image 已就绪，正常生图
    WAITING_GRID = 'waiting_location_grid_reference'   # 九宫格任务仍在 QUEUED/PROCESSING，本 tick 等待
    FALLBACK_PARENT = 'fallback_parent_location_reference'  # 九宫格失败，降级用父场景图
    MISSING = 'missing_location_reference'       # 父子场景均无图，走纯文生图兜底


# ==================== 实体文件安全写入相关常量 ====================
# 受保护的元数据字段：写入实体（角色/场景/道具/剧本）JSON 时，若新内容缺失这些字段，
# 自动从旧文件补回，避免 world_id/user_id/创建时间/更新时间 等被覆盖丢失
ENTITY_PROTECTED_META_FIELDS = (
    'world_id', 'user_id',
    'created_at', 'create_time',
    'updated_at', 'update_time',
)

# 角色/场景/剧本名称会参与跨平台文件名构造，统一拒绝路径分隔符及 Windows 非法字符。
ENTITY_NAME_MAX_LENGTH = 200
ENTITY_NAME_INVALID_CHARS_PATTERN = r'[<>:"/\\|?*\x00-\x1f]'

# 实体类型 -> JSON 文件名前缀映射（文件名规则：{prefix}{name}.json）
ENTITY_FILE_PREFIX_MAP = {
    'character': 'character_',
    'location': 'location_',
    'prop': 'prop_',
}


class FilePathConstants:
    """文件路径相关常量 - 兼容Windows的跨平台路径配置"""
    
    # 路径常量（相对路径）
    _TTS_AUDIO_SUBDIR = "files/tmp/tts/tmp_ref_audio"
    _JIANYING_EXPORT_SUBDIR = "files/tmp/jianying_export"
    _PIC_TMP_SUBDIR = "files/tmp/pic"
    _SCRIPT_WRITER_USER_DATA_SUBDIR = "files/script_writer"  # 剧本创作系统用户数据根目录

    # /files 静态挂载中禁止匿名访问的首段目录（安全审计 BUG-R2-S1-A2-H2）：
    # script_writer/ 是各用户创作数据树，tmp/ 是运行期临时产物（TTS 参考音频、
    # 图片缓存、剪译导出）；前端仅引用 /files 根下的品牌资源（logo/字体/条款等）。
    FILES_STATIC_BLOCKED_FIRST_SEGMENTS = frozenset({"script_writer", "tmp"})

    @staticmethod
    def get_pic_tmp_dir(app_dir: str) -> str:
        """
        获取图片临时目录的完整路径（自动按年月日分组，自动创建目录）

        Args:
            app_dir: 应用根目录路径

        Returns:
            完整的图片临时目录路径，格式：files/tmp/pic/2026-02-26/
        """
        import os
        from datetime import datetime
        date_folder = datetime.now().strftime('%Y-%m-%d')
        path = os.path.join(app_dir, FilePathConstants._PIC_TMP_SUBDIR, date_folder)
        os.makedirs(path, exist_ok=True)
        return path
    
    @staticmethod
    def get_tts_audio_dir(app_dir: str) -> str:
        """
        获取TTS音频目录的完整路径（自动按当前日期分组，自动创建目录）
        
        Args:
            app_dir: 应用根目录路径
            
        Returns:
            完整的TTS音频目录路径，格式：files/tmp/tts/tmp_ref_audio/2026-02-24/
        """
        import os
        from datetime import datetime
        date_folder = datetime.now().strftime('%Y-%m-%d')
        path = os.path.join(app_dir, FilePathConstants._TTS_AUDIO_SUBDIR, date_folder)
        os.makedirs(path, exist_ok=True)
        return path
    
    @staticmethod
    def get_jianying_export_dir(app_dir: str, draft_name: str) -> str:
        """
        获取剪映导出目录的完整路径（自动按当前日期分组，自动创建目录）
        
        Args:
            app_dir: 应用根目录路径
            draft_name: 草稿名称
            
        Returns:
            完整的剪映导出目录路径，格式：files/tmp/jianying_export/2026-02-24/草稿名/
        """
        import os
        from datetime import datetime
        date_folder = datetime.now().strftime('%Y-%m-%d')
        path = os.path.join(app_dir, FilePathConstants._JIANYING_EXPORT_SUBDIR, date_folder, draft_name)
        os.makedirs(path, exist_ok=True)
        return path


class UploadPathConstants:
    """上传路径相关常量"""

    # 上传根目录名
    UPLOAD_ROOT = "upload"

    # 子目录名
    TEMP_DIR = "temp"           # 临时目录（每天定时清理，由 media_cache.cleanup_temp_dir 执行）
    DRAFT_DIR = "draft"         # 草稿目录
    CHARACTER_VOICE_DIR = "character/voice"
    FACE_MASK_DIR = "face_mask"     # 人脸遮盖视频结果目录
    BRANDING_DIR = "branding"      # 品牌定制资源目录（Logo / Favicon / 用户手册，永久存放）
    ASSET_LIBRARY_DIR = "asset_library"  # 资产库目录（永久存放，不受媒体缓存清理策略影响）

    # 文件名前缀
    MEDIA_PREFIX = "media"      # 媒体文件前缀（图生视频上传）
    UPLOAD_PREFIX = "upload"    # 通用上传文件前缀
    CONCAT_PREFIX = "concat"    # 拼接图片文件前缀

    # Agent 模式上传数量限制
    AGENT_IMAGE_MAX_COUNT = 9   # Agent 模式最多上传图片数
    AGENT_VIDEO_MAX_COUNT = 3   # Agent 模式最多上传视频数


class AssetLibraryConstants:
    """资产库相关常量（见 docs/backend/asset_library.md）

    资产库与媒体缓存（utils/media_cache.py）是两套独立的存储生命周期：
    资产文件永久存放（不受存储容量限制、不被清理任务删除），
    但按用户维度记录已用容量（asset_library_quota），由管理员逐人控制配额。
    """

    # ===== 权限可见性枚举（asset_library.view_permission / edit_permission）=====
    PERMISSION_PRIVATE = "private"      # 仅自己
    PERMISSION_SPECIFIED = "specified"  # 指定成员
    PERMISSION_PUBLIC = "public"        # 所有人（登录用户）
    PERMISSION_CHOICES = (PERMISSION_PRIVATE, PERMISSION_SPECIFIED, PERMISSION_PUBLIC)

    # ===== 指定成员权限类型（asset_permission_member.perm_type）=====
    PERM_TYPE_VIEW = "view"             # 可看
    PERM_TYPE_EDIT = "edit"             # 可编辑
    PERM_TYPE_CHOICES = (PERM_TYPE_VIEW, PERM_TYPE_EDIT)

    # ===== 资产类型（当前仅图片，预留视频/音频）=====
    ASSET_TYPE_IMAGE = "image"
    ASSET_TYPE_VIDEO = "video"   # 预留
    ASSET_TYPE_AUDIO = "audio"   # 预留
    ASSET_TYPE_CHOICES = (ASSET_TYPE_IMAGE, ASSET_TYPE_VIDEO, ASSET_TYPE_AUDIO)
    ASSET_TYPE_EXTENSIONS = {
        ASSET_TYPE_IMAGE: ('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp'),
    }

    # ===== 容量配额（asset_library_quota）=====
    # 默认单人资产库容量 2GB；quota_bytes=0 表示不限制（管理员可逐人调整）
    DEFAULT_QUOTA_BYTES = 2 * 1024 * 1024 * 1024
    QUOTA_UNLIMITED = 0

    # 单个资产文件大小上限（50MB，图片足够；视频/音频接入时再评估调整）
    MAX_FILE_SIZE_BYTES = 50 * 1024 * 1024

    # ===== 列表分页 =====
    DEFAULT_PAGE_SIZE = 24
    MAX_PAGE_SIZE = 100

    # ===== 文件名 / 引用 token =====
    FILENAME_PREFIX = "asset"
    # @ 引用 token：`@资产:{id}`（id 为 asset_library.id）。
    # 前端提及菜单插入该字面 token，提交前由 window.AssetLibrary.resolveMentionTokens
    # 解析为 markdown 图片注入上下文；服务端见到该 token 同样按资产 URL 还原。
    MENTION_TOKEN_PREFIX = "@资产:"

    # ===== 下载/写盘超时（加入资产库时把远程 URL 持久化到本地）=====
    DOWNLOAD_CONNECT_TIMEOUT_SECONDS = 10
    DOWNLOAD_TOTAL_TIMEOUT_SECONDS = 120
    DOWNLOAD_WRITE_CHUNK_TIMEOUT_SECONDS = 30
    DOWNLOAD_IO_CHUNK_BYTES = 65536

    # ===== 分组 =====
    GROUP_NAME_MAX_LENGTH = 50
    ASSET_NAME_MAX_LENGTH = 200
    # 用户搜索（指定成员选择）返回上限
    MEMBER_SEARCH_LIMIT = 20

    # ===== 功能开关（system_config，管理员在 admin「资产管理」配置）=====
    # get_dynamic_config_value('asset_library', <key>) 读取；写入走
    # SystemConfigModel.upsert + invalidate_dynamic_cache
    CONFIG_KEY_ENABLED = 'enabled'              # bool，默认 False：总开关
    CONFIG_KEY_TOTAL_QUOTA_GB = 'total_quota_gb'  # number，默认 0=不限：全站总磁盘上限
    CONFIG_KEY_ALLOW_ALL_USERS = 'allow_all_users'  # bool，默认 False：全员可用（关闭则逐用户 quota.enabled）
    CONFIG_NAMESPACE = 'asset_library'
    GLOBAL_QUOTA_EXCEEDED_MSG = '资产库总容量已满，请联系管理员调整'


class ProxyFetchSafetyConstants:
    """服务端代理抓取（/api/download、/api/proxy-image 等 SSRF 收口）相关常量

    安全审计 BUG-R2-S1-A5-H1：代理端点此前对任意 URL 直接 httpx 抓取回传，
    构成全响应 SSRF/开放代理。以下常量配合 server.py 的
    _assert_proxy_fetch_target / _safe_proxy_fetch 使用。
    """
    # 单次代理抓取响应体上限（防内存耗尽 DoS）
    MAX_BYTES = 256 * 1024 * 1024
    TIMELINE_DOWNLOAD_TIMEOUT = 300.0
    REFERENCE_VIDEO_DOWNLOAD_TIMEOUT = 30.0
    REFERENCE_VIDEO_PROBE_TIMEOUT = 10.0
    REFERENCE_VIDEO_EXTRACT_TIMEOUT = 60.0
    REFERENCE_VIDEO_MAX_BYTES = 40 * 1024 * 1024
    REFERENCE_VIDEO_MAX_SECONDS = 20
    # 重定向跳数上限（每一跳都会重新做目标校验）
    MAX_REDIRECTS = 5


class MediaConstants:
    """媒体处理相关常量"""
    # /api/media/validate-duration 单次请求允许的文件总数上限（安全审计 BUG-R2-S1-A2-H4：
    # 匿名无上限 multipart 上传可打满内存/磁盘；配合 utils/media_upload.py 的分块大小上限）
    VALIDATE_DURATION_MAX_FILES = 10
    ALLOWED_VIDEO_EXTENSIONS = {'.mp4', '.mov', '.webm', '.avi', '.mkv'}
    # 图片后缀白名单（tuple，适配 str.endswith）；含 webp/gif/bmp，避免下载图片时被兜底改名导致扩展名与内容错配
    ALLOWED_IMAGE_EXTENSIONS = ('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp')
    # 分镜候选区手工上传：首版采用浏览器兼容性稳定的图片与视频格式。
    # jfif 即 JPEG 容器（同魔数），入口放行、落盘前归一化为 .jpg
    STORYBOARD_IMAGE_UPLOAD_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.gif', '.webp', '.jfif'}
    STORYBOARD_VIDEO_UPLOAD_EXTENSIONS = {'.mp4', '.webm'}
    STORYBOARD_ASSET_UPLOAD_CHUNK_BYTES = 1024 * 1024
    # 分镜候选区大小/时长上限已并入全局统一口径（utils/media_upload.py resolve_upload_limit_mb
    # 与 UPLOAD_MAX_VIDEO_DURATION_SECONDS_DEFAULT），不再保留分镜私有默认值
    VIDEO_COMPRESS_TARGET_HEIGHT = 480  # 前端压缩目标分辨率（480p）
    VIDEO_COMPRESS_THRESHOLD_MB = 10    # 超过此大小的视频触发前端压缩
    VIDEO_REFERENCE_MIN_PIXEL_COUNT = 409600  # Seedance r2v 参考视频最低总像素数
    # Seedance r2v 参考视频最大帧率。doubao-seedance 系列要求参考视频帧率 ≤60fps，
    # 否则上游返回 InvalidParameter（如高刷屏上浏览器 Canvas+MediaRecorder 产出的
    # 120fps 视频）。统一归一化至 30fps，留足安全余量。
    VIDEO_REFERENCE_MAX_FPS = 30
    # 人脸遮罩叠加：原视频与遮罩视频统一重采样后的固定帧率（CFR）。
    # 帧率元数据对 VFR webm 不可信（可能误报 1000fps 或看似合理的 60fps），
    # 叠加前由 ffmpeg 按帧 PTS 重采样到该帧率，与 RunningHub 遮罩输出帧率一致。
    FACE_MASK_CFR_FPS = 24
    # 人脸遮罩上传 RunningHub 前的短边上限（像素）。仅上传侧生效，本地融合仍用原尺寸；
    # 遮罩融合时 resize 回原尺寸。防止 1080p 等大视频在 RH 端全量加载时爆显存。
    FACE_MASK_UPLOAD_MAX_SHORT_SIDE = 512

    # ===== 视频帧提取（video_workflow 提取帧节点，services/video_frame_extract_service.py）=====
    # 尾帧回退窗口：-sseof -<窗口> 定位后 -update 1 覆盖写，留下窗口内最后一帧。
    # 旧实现 -sseof -0.1 + -vframes 1 在音轨长于视频轨（容器时长取最长流）或流时长
    # 元数据虚高时，定位点落在视频流最后一帧之后 → "Output file is empty" → 接口 500。
    VIDEO_FRAME_TAIL_SEEK_WINDOW_SECONDS = 1.5
    # 单帧提取兜底超时（秒）：select 滤镜全解码 / 全片尾帧兜底均按帧数全量解码，耗时高于快路径。
    VIDEO_FRAME_FALLBACK_TIMEOUT_SECONDS = 90
    # 场景切换检测阈值（ffmpeg select=gt(scene,TH)）。
    VIDEO_FRAME_SCENE_THRESHOLD = 0.3
    # 关键帧候选上限（超出均匀抽稀，保首尾）。
    VIDEO_FRAME_KEYFRAME_MAX_COUNT = 9
    # 单镜头视频（检不出场景切换）的均匀采样点数（含首尾）。
    VIDEO_FRAME_KEYFRAME_UNIFORM_SAMPLES = 6
    # 超过该时长（秒）跳过场景检测（需全片解码），退化为均匀采样。
    # 实测 720p/30fps 250s 视频全片检测约 2s，600s 上限对应几十秒内可完成，有超时兜底。
    VIDEO_FRAME_SCENE_DETECT_MAX_DURATION_SECONDS = 600.0
    # 相邻候选时间点最小间隔（秒），低于该值的点合并。
    VIDEO_FRAME_MIN_POINT_GAP_SECONDS = 0.2


class VideoScriptExtractConstants:
    """
    视频提取剧本（工作流剧本提取节点 / 剧本智能体视频改写）。

    链路：视频 → 关键帧多批收集 + 音轨提取 → SenseVoice 分段 ASR →
    关键帧图片（压缩 base64）+ 带时间戳转写稿 → 多模态 VL 模型一次性生成文字剧本。
    任务状态落 script_extract_task 表，前端轮询进度。
    """

    # 任务执行阶段（前端轮询展示进度）
    STAGE_FRAMES = "frames"   # 关键帧提取
    STAGE_AUDIO = "audio"     # 音轨提取
    STAGE_ASR = "asr"         # 语音转写
    STAGE_LLM = "llm"         # 剧本生成
    STAGE_DONE = "done"

    # 支持的视频时长上限（秒）。关键帧按时长取点、音频分段转写，耗时随时长线性增长；
    # 超长视频建议先剪辑。超出即拒绝创建任务。
    MAX_VIDEO_DURATION_SECONDS = 900.0
    # 送入多模态模型的关键帧数量与分辨率开放为节点参数（用户自调，默认值按常用场景定，
    # 后续按使用反馈优化）。这里只定义默认值与防呆边界。
    # 默认帧数：多批收集（复用 build_keyframe_points 翻页语义）后按时间均匀抽稀；
    # 帧数防呆上限：官方单请求 ≤600 图，payload 与提帧耗时随帧数线性增长。
    DEFAULT_MAX_FRAMES = 24
    MIN_FRAMES_LIMIT = 4
    MAX_FRAMES_LIMIT = 200
    # 帧分辨率档位（短边高度）→ (压缩像素上限, 压缩体积上限 MB)。
    # 对齐目标模型视觉规格：deepseek 缩放上限约 169 万像素、每图 ≤1024 token，
    # token 随面积线性下降（720p≈1000 / 480p≈520 / 360p≈290），payload 同步下降；
    # 像素上限即帧高 × 16/9 宽度，实测典型 JPEG q85 体积远低于上限（上限防异常大图）。
    DEFAULT_FRAME_HEIGHT = 720
    FRAME_HEIGHT_ALLOWED = (720, 480, 360)
    FRAME_BUDGET_BY_HEIGHT = {
        720: (921_600, 0.5),
        480: (409_600, 0.25),
        360: (230_400, 0.15),
    }
    # 音频分段转写每段时长（秒）：SenseVoice 单次请求读超时 60s（ASR_TIMEOUT），
    # 长音频按段切开逐段转写，时间戳加段偏移还原为全片时间。
    ASR_SLICE_SECONDS = 60.0
    # 分段转写并发上限（httpx 异步请求，asyncio.Semaphore）。
    ASR_CONCURRENCY = 3
    # 单帧压缩外层超时（秒）。
    FRAME_COMPRESS_TIMEOUT = 20
    # 剧本生成 LLM 超时（秒）与输出 token 上限（多场景长剧本）。
    # LLM_TIMEOUT 为保底超时（短视频/少镜头场景）；长视频分镜数多，剧本输出
    # 规模随镜头数线性增长，超时按镜头切换点数动态放宽（见
    # estimate_llm_timeout：每镜追加 LLM_TIMEOUT_PER_SCENE_SECOND 秒，
    # 上限 LLM_TIMEOUT_MAX）。实测依据：
    # - 2026-11-12：84.2s 视频 57 镜 pro 档生成耗时 336s（含模型默认思考），
    #   固定 180s 时该场景必然超时失败；
    # - 2026-12-01：doubao-seed-2-0-pro 已映射到 doubao-seed-2-1-pro-260915
    #   （默认深度思考），35.2s 视频 9 个切换点按旧公式仅 234s，单次请求
    #   234s 未返回即判失败（workflow 292 剧本提取事故）。深度思考 token
    #   随分镜数增长，旧 180s + 6s/镜 不足以覆盖。
    LLM_TIMEOUT = 360
    # 动态超时：每镜头切换点追加的超时秒数。旧 57 镜实测 336s ≈ 5.9s/镜，
    # 2.1-pro 默认思考后单镜耗时更高，取 12s/镜留足思考与输出余量。
    LLM_TIMEOUT_PER_SCENE_SECOND = 12.0
    # 动态超时上限（秒）：LLM_MAX_TOKENS=48000 在最坏生成速率（约 20 token/s，
    # 即 2400s）之上叠加 2.1-pro 深度思考与波动余量。
    LLM_TIMEOUT_MAX = 3600
    # 输出 token 上限（2026-12-10 事故复盘后 6 倍放宽）：doubao-seed-2-1-pro
    # 默认深度思考（无法关闭），思考 token 挤占正文预算，8000 时 253s/76 镜
    # 视频的剧本正文被 finish_reason=length 截断到约 1.5 分钟且静默入库。
    # 48000 按实测 22000+ token 全剧本需求 ×2 余量取值；调用方必须配合
    # finish_reason 截断检测，不允许静默落库半截剧本。
    LLM_MAX_TOKENS = 48000
    LLM_TEMPERATURE = 0.4
    # 剧本文本长度上限（字符），超出截断，防止异常输出撑爆 workflow JSON。
    # 2026-12-10 与 LLM_MAX_TOKENS 同步 6 倍放宽（30000→180000），避免输出
    # token 放开后又在字符层二次静默截断；前端 textarea maxlength 与 i18n
    # 文案中的数字需保持一致（nodes.js / script_node.js / script_extract_node.js）。
    MAX_SCRIPT_CHARS = 180000
    # 内存任务记录保留时长（秒），超期惰性清理；服务重启任务即失联（前端提示重新提取）。
    TASK_TTL_SECONDS = 1800
    # ---- 执行进程租约（worker_id + lease_until）----
    # 提取任务由 Web 进程内的 asyncio 后台任务执行，状态落库供多 worker 共享。
    # 占用判定「执行进程是否还活着」原靠 updated_at 超时，但 LLM 阶段（最长
    # LLM_TIMEOUT_MAX=960s）无状态更新，updated_at 会冻结，长视频任务跑到一半
    # 会被误判失联而释放占用，用户可提交第二个任务 → 双跑烧双份 LLM 算力；
    # 服务重启后残留的 running 记录也会一直占住单飞锁（用户见 409
    # 「已有剧本提取任务进行中」）直到 TTL（30 分钟）到期。
    # 改为租约模型：执行进程领取任务时写入 worker_id + lease_until，并按
    # HEARTBEAT_INTERVAL_SECONDS 续租；只有租约过期才判定失联。
    # 租约时长须显著大于心跳间隔（留出抖动余量），同时大于单次 DB 续租耗时。
    LEASE_SECONDS = 120
    # 心跳间隔（秒）：执行进程续租周期。取 LEASE_SECONDS 的 1/3，
    # 单次续租失败仍有 2 次重试机会。
    HEARTBEAT_INTERVAL_SECONDS = 40
    # 默认推荐模型（须已在模型表配置密钥且 supports_vl）。
    # 分镜级提取需要识别景别/机位/站位等镜头语言并推断说话人，pro 档明显优于
    # lite 档；节点上仍可手动切换任意已配置密钥的 VL 模型，成本敏感场景可选回 lite。
    PREFERRED_VENDOR = "volcengine"
    PREFERRED_MODEL = "doubao-seed-2-0-pro"
    # ---- 运动信号分析（注入 user prompt 的「逐镜头运动信号表」，见
    # services/video_motion_analysis_service.py）：让分镜的表演/运镜/光线描述
    # 从"模型猜"变为"实测"（帧间差/亮度/位移均为确定性计算）。 ----
    # 低分辨率灰度帧采样帧率（fps）；总帧数超 MOTION_MAX_FRAMES 时自动降 fps。
    MOTION_SAMPLE_FPS = 8.0
    # 采样总帧数上限（900s 长视频自动降到 ~1.7fps，节拍定位精度 ±0.3s 可接受）。
    MOTION_MAX_FRAMES = 1500
    # 灰度采样分辨率（宽×高）；rawvideo pipe 单帧字节数 = 宽×高。
    MOTION_FRAME_WIDTH = 128
    MOTION_FRAME_HEIGHT = 72
    # 镜头切点保护带（秒）：切点 ± 此范围内的帧间差视为转场尖峰，剔除后不计镜内均值。
    MOTION_CUT_GUARD_SECONDS = 0.2
    # 平行镜头判定阈值：镜头首帧灰度平均绝对差（0-255）低于该值视为构图高度相似。
    MOTION_PARALLEL_DIFF_THRESHOLD = 6.0
    # 平行镜头只向前回看的镜头数（防远距离误报）。
    MOTION_PARALLEL_LOOKBACK = 3
    # 位移报告阈值（px，采样分辨率基准）：首尾净位移低于该值视为无位移（固定镜头）。
    MOTION_SHIFT_REPORT_PX = 3
    # 投影互相关的最大搜索位移（px），超过即视为无匹配。
    MOTION_SHIFT_MAX_LAG_PX = 16
    # 运动分析 ffmpeg 子进程与整体外层超时（秒）；失败降级为空表，不阻塞主链路。
    MOTION_ANALYSIS_TIMEOUT = 60.0


class BrandingConstants:
    """
    品牌定制相关常量（仅商业版可用）。

    商业版管理员可在后台「品牌设置」修改系统名称、Logo、Favicon、用户手册，
    配置写入 system_config 表（branding.* 键），由 server.py 的 _get_processed_html
    在返回 HTML 时做 SSR 占位符替换（进缓存，改后重启服务生效）。
    社区版或未配置时，全部回退到这里的默认值。
    """

    # 默认系统名称（社区版 / 商业版未配置时显示）
    DEFAULT_SITE_NAME = "智剧通"

    # 默认资源 URL（社区版 / 商业版未配置时使用，指向项目自带 files/ 目录）
    DEFAULT_LOGO_URL = "/files/logo.svg"
    DEFAULT_FAVICON_URL = "/files/logo.ico"

    # 默认用户手册/服务条款 URL（中/英两份，由前端 loadTermsContent 拉取渲染）
    DEFAULT_TERMS_URL_ZH = "/files/AI工具服务使用条款.txt"
    DEFAULT_TERMS_URL_EN = "/files/AI Tool Service Terms.txt"

    # 上传限制
    LOGO_MAX_SIZE_MB = 2
    FAVICON_MAX_SIZE_MB = 1
    TERMS_MAX_SIZE_MB = 2
    WX_GROUP_QR_MAX_SIZE_MB = 2

    # 允许的文件扩展名（小写，tuple 适配 str.endswith）
    LOGO_ALLOWED_EXTENSIONS = ('.svg', '.png')
    FAVICON_ALLOWED_EXTENSIONS = ('.ico', '.png')
    TERMS_ALLOWED_EXTENSIONS = ('.txt', '.md')
    WX_GROUP_QR_ALLOWED_EXTENSIONS = ('.jpg', '.jpeg', '.png')

    # system_config 中的配置键前缀
    CONFIG_KEY_SITE_NAME = 'branding.site_name'
    CONFIG_KEY_LOGO_URL = 'branding.logo_url'
    CONFIG_KEY_FAVICON_URL = 'branding.favicon_url'
    CONFIG_KEY_TERMS_URL_ZH = 'branding.terms_url_zh'
    CONFIG_KEY_TERMS_URL_EN = 'branding.terms_url_en'
    CONFIG_KEY_WX_GROUP_QR_URL = 'branding.wx_group_qr_url'

    # 可上传的资产类型（用于 admin 接口 asset_type 参数校验）
    ASSET_TYPE_LOGO = 'logo'
    ASSET_TYPE_FAVICON = 'favicon'
    ASSET_TYPE_TERMS_ZH = 'terms_zh'
    ASSET_TYPE_TERMS_EN = 'terms_en'
    ASSET_TYPE_WX_GROUP_QR = 'wx_group_qr'
    VALID_ASSET_TYPES = (ASSET_TYPE_LOGO, ASSET_TYPE_FAVICON, ASSET_TYPE_TERMS_ZH, ASSET_TYPE_TERMS_EN, ASSET_TYPE_WX_GROUP_QR)


class FaceMaskPromptConstants:
    """
    人脸遮盖「黑框还原句」提示词常量

    提示词基线（智能体/用户生成）不含黑框还原句；还原句的唯一写入方是
    task/visual_drivers/face_mask_prompt.py::ensure_face_mask_hint（素材被本地
    遮盖时按 RESTORE_HINT 常量原文追加），huimengi 侧按同一常量原文精确移除。
    追加/移除依据素材实际遮盖状态（pipeline steps 中已完成的
    face_mask / image_face_mask 步骤），保证供应商轮换（跨实现方重试）下
    「提示词内容」与「素材状态」始终一致。
    """
    # 黑框还原句：素材被本地遮盖（人脸位置为黑色方框）时，由消费遮盖结果的 driver
    # （volcengine / oversea / kkidc）追加到提示词末尾，指示模型将黑框还原为真人人脸
    RESTORE_HINT = "将人脸位置的黑色方框修改为真人人脸。"
    # 与基线提示词的衔接符：基线末尾为非句终符时以逗号衔接（与历史提示词模板
    # 「...视频复刻，将人脸位置的黑色方框...」的写法保持一致），否则直接拼接
    HINT_JOINER = "，"
    # 句终符与衔接符集合：基线末尾为其中任一字符时直接拼接还原句，否则加 HINT_JOINER
    TERMINATORS_OR_JOINER = '。！？!?\n\r；;，,'
    # ai_tools.extra_config 中「允许参与人脸遮盖的参考图 URL 白名单」键。
    # 参考生视频的参考图含角色/场景/道具/画风等，人脸遮盖只对角色参考图有意义；
    # 提交方（storyboard generate-video / ai-app-run-image）把角色参考图 URL 列表
    # 写入该键，create_with_pipeline_steps / _build_seedance_param_prepare_steps 据此
    # 只给白名单内的参考图建 image_face_mask 步骤。键缺失时保持旧行为（全部参考图遮盖）。
    REFERENCE_URLS_WHITELIST_EXTRA_CONFIG_KEY = 'face_mask_reference_urls'


class RunningHubImageFaceMaskConstants:
    """RunningHub 图片人脸遮盖工作流常量"""
    APP_ID = "2067560129192620033"
    IMAGE_NODE_ID = "3"
    IMAGE_FIELD_NAME = "image"
    FINAL_STATUSES = ("SUCCESS", "FAILED", "ERROR", "CANCELED", "CANCELLED")


class ImageFaceGridConstants:
    """图片人脸红色网格后处理常量"""

    GRID_COLOR_BGR = (0, 0, 255)
    GRID_SIZE_TIERS = ((80, 3), (160, 5), (320, 8))
    GRID_MAX_DIVISIONS = 10
    BLACK_PIXEL_THRESHOLD = 32
    PIXEL_DIFF_THRESHOLD = 24
    MIN_FACE_WIDTH = 4
    MIN_FACE_HEIGHT = 4
    MIN_FACE_AREA = 16
    MIN_RECT_FILL_RATIO = 0.25
    # 线宽按吞噬后的最终人脸矩形数量统一分档（与人脸数量相关）：
    # 1–5 脸 → 3px，6–10 脸 → 4px，11+ 脸 → 5px。更粗线宽会抬高视频侧 fill ratio。
    GRID_LINE_WIDTH_TIERS = ((5, 3), (10, 4))
    GRID_MAX_LINE_WIDTH = 5


class GeneratedVideoFaceGridTrimConstants:
    """生成视频前缀中人脸红色网格检测的常量。"""

    ENABLED = True
    SCAN_SECONDS = 0.5
    FRAME_LOOKAHEAD_SECONDS = 0.5
    FFPROBE_TIMEOUT_SECONDS = 10.0
    FFMPEG_DECODE_TIMEOUT_SECONDS = 20.0
    FFMPEG_TRANSCODE_TIMEOUT_SECONDS = 60.0
    FRAME_ANALYSIS_TIMEOUT_SECONDS = 10.0
    GATE_QUERY_TIMEOUT_SECONDS = 10.0
    GATE_QUERY_POOL_MAX_WORKERS = 2
    SINGLEFLIGHT_LOCK_WAIT_SECONDS = 70.0
    SINGLEFLIGHT_LOCK_POLL_SECONDS = 0.05
    # 门控、单飞锁、探测/解码、帧分析、转码、产物校验及少量文件 I/O 的总预算。
    # download_queue 的 batch 超时和租约约束必须覆盖该值。
    MAX_PROCESSING_SECONDS = 300.0
    # ffprobe(PTS 显示序) 与 ffmpeg -t rawvideo(解码墙钟) 在窗口边界可能差 1~2 帧；
    # 不一致时取公共前缀对齐，并由本开关控制是否打 warning（便于观察 B 帧/VFR 场景）。
    FRAME_COUNT_MISMATCH_LOG_ENABLED = True
    HSV_RED_LOWER_1 = (0, 100, 100)
    HSV_RED_UPPER_1 = (10, 255, 255)
    HSV_RED_LOWER_2 = (170, 100, 100)
    HSV_RED_UPPER_2 = (180, 255, 255)
    # JPEG/H.264 压缩会显著降低单像素红线的亮度与通道差，保留可见网格。
    MIN_RED_CHANNEL = 120
    MIN_RED_CHANNEL_ADVANTAGE = 60
    MIN_LINE_COUNT = 3
    MIN_LINE_LENGTH_RATIO = 0.6
    MIN_INTERSECTION_COUNT = 4
    # 稀疏细线网格 vs 实心红块的 fill 上限。480p/H.264 + 粗线宽(3–5px，随人脸数分档)
    # + 8x8 高密度网格时，真实网格组件 fill 实测可达 ~0.46–0.60（ai_tool=12000），
    # 0.4 会误杀；0.7 仍远低于实心色块 fill≈1.0。实心块仍由线/交点结构判据兜底拒绝。
    MAX_COMPONENT_FILL_RATIO = 0.7
    MASK_ON_VALUE = 255
    CONNECTED_COMPONENT_CONNECTIVITY = 8


# ============ 剪映（CapCut）草稿导出常量 ============
# 画布比例 → 分辨率（宽, 高）映射，未知比例回退 JIANYING_DEFAULT_RATIO
JIANYING_RATIO_RESOLUTION = {
    '9:16': (1080, 1920),  # 竖屏
    '16:9': (1920, 1080),  # 横屏
    '1:1':  (1080, 1080),  # 正方形
    '3:4':  (1080, 1440),  # 竖屏（3:4）
    '4:3':  (1440, 1080),  # 横屏（4:3）
}
JIANYING_DEFAULT_RATIO = '16:9'


RECHARGE_PACKAGES = [
    {
        "package_id": 1,
        "computing_power": 88,
        "price": 9.9,
        "description": "算力包 88"
    },
    {
        "package_id": 2,
        "computing_power": 508,
        "price": 49.9,
        "description": "算力包 508"
    },
    {
        "package_id": 3,
        "computing_power": 1358,
        "price": 109.0,
        "description": "算力包 1358"
    },
    {
        "package_id": 4,
        "computing_power": 2988,
        "price": 209.0,
        "description": "算力包 2988"
    }
]


# ==================== 月度订阅（微信委托代扣·周期扣费） ====================
# 商户产品参数（协议模板ID / V2密钥等）见 config/subscription_config.py（临时 hardcode）。
class SubscriptionConstants:
    """月度订阅业务常量"""
    # 开发联调验签旁路的显式确认串：pay.wxpay.dev_skip_callback_sign 的值
    # 必须精确等于本串才生效（填 true/1/随手字符串均不放行），防止管理台
    # 误配置绕过微信回调验签。生产环境严禁配置该键。
    DEV_CALLBACK_SIGN_BYPASS_PHRASE = 'DEV-OK-I-KNOW-THE-RISK'
    # HTTP 调用微信支付接口的超时（秒）
    HTTP_TIMEOUT_SECONDS = 30
    # 订阅周期长度（天）：每月=30天
    PERIOD_DAYS = 30
    # 预扣费通知提前量（天）：到期前 N 天下发预扣费通知（第1天通知、第2天等待期、第3天起可扣费）
    PRE_NOTIFY_LEAD_DAYS = 2
    # 续期扣款失败重试窗口（天）：到期日起 N 天内每日重试，窗口耗尽则关闭订单（订阅过期）
    DEDUCT_RETRY_WINDOW_DAYS = 7
    # 允许发起预扣费通知/申请扣款的时间窗（北京时间，含边界）
    DEDUCT_ALLOWED_HOUR_START = 7
    DEDUCT_ALLOWED_HOUR_END = 22
    # 续期任务调度间隔（分钟）
    SCHEDULER_INTERVAL_MINUTES = 30
    # 扣款受理成功后无回调时，主动查单的间隔（小时）
    DEDUCT_CONFIRM_QUERY_DELAY_HOURS = 26
    # 订阅订单号 / 签约协议号前缀
    ORDER_ID_PREFIX = "SUB"
    CONTRACT_CODE_PREFIX = "SUBC"
    # 签约中状态的超时清理（小时）：超过视为签约失败
    PENDING_SIGN_EXPIRE_HOURS = 2
    # "支付成功但签约结果通知未到"的合约，主动查询微信签约关系的宽限时间（分钟）：
    # 首期订单已支付超过该时长合约仍签约中 → 查单收尾（已签约则补激活/未签约则终止），先于上面的超时清理
    PENDING_SIGN_CONFIRM_GRACE_MINUTES = 10
    # 查单确认"支付成功但签约未生效"后的合约终止备注（单期已付权益保留，无自动续费）；
    # 订阅状态视图据此返回 sign_not_effective，前端展示"重新开通订阅"引导
    SIGN_FAILED_TERMINATE_REMARK = '支付成功但签约未生效(查询微信确认)，无自动续费'
    # 扣费模式（必须与商户平台模板的「扣费模式」一致）：
    #   direct     延迟24小时扣费（模板默认，无需额外权限）
    #   pre_notify 预扣费通知（需另行开通微信侧权限）
    DEDUCT_MODE = 'direct'
    # 签约页「开通账号」展示前缀（后接用户标识；不支持表情符号）
    CONTRACT_DISPLAY_ACCOUNT_PREFIX = '会员'
    # 委托代扣商品描述前缀
    BODY_PREFIX = '智剧通会员订阅'
    # ==================== 套餐升级（无需退订，低→高） ====================
    # 升级签约单结算时是否发放首期加赠（first_period_bonus）：默认关闭。
    # 注：首订加赠全局仅限首次订阅（无历史已支付订阅订单，见 subscription_service._settle_and_grant），
    # 升级单本身必有历史已支付订单、天然不发；此开关仅作升级单独立兜底
    UPGRADE_GRANT_FIRST_BONUS = False
    # 升级支付成功后被替换旧合约的解约备注（精确匹配，补偿任务据此识别待确认解约）
    UPGRADE_TERMINATE_REMARK = '套餐升级自动解约'
    UPGRADE_TERMINATE_REMARK_CONFIRMED = '套餐升级自动解约(微信侧已解除)'
    # 新订阅签约生效后解约其它旧签约的备注（含残留签约清理；精确匹配，补偿任务据此重试）
    DEDUP_TERMINATE_REMARK = '新订阅生效自动解约旧签约'
    DEDUP_TERMINATE_REMARK_CONFIRMED = '新订阅生效自动解约旧签约(微信侧已解除)'



class WxContractStatus:
    """微信委托代扣签约关系状态"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'PENDING': '签约中',
        'ACTIVE': '已签约',
        'TERMINATED': '已解约',
    }
    PENDING = 0     # 签约中（已下发支付中签约，等待微信回调）
    ACTIVE = 1      # 已签约
    TERMINATED = 2  # 已解约


class SubscriptionOrderStatus:
    """订阅订单状态（每周期一条）"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'PENDING_PAY': '待支付/待扣款',
        'PAID': '已支付(算力已发放)',
        'CONFIRMING': '已受理待确认(24小时自动扣费模式)',
        'FAILED': '扣款失败(待重试)',
        'CLOSED': '已关闭',
    }
    PENDING_PAY = 0   # 待支付/待扣款
    PAID = 1          # 已支付（算力已发放）
    CONFIRMING = 4    # 已受理待确认（direct 模式受理成功，等回调/查单）
    FAILED = 2        # 扣款失败（待重试）
    CLOSED = 3        # 已关闭（重试窗口耗尽 / 手动关闭）


# ==================== 邀请佣金相关（商业版） ====================
class Commission:
    """邀请佣金配置（仅商业版启用；社区版由代码层 IS_COMMUNITY_EDITION 守卫跳过）"""
    MIN_RATE = 0.0                # 最低佣金比例（0=关闭抽佣）
    MAX_RATE = 0.5                # 最高佣金比例（50%）
    STEP = 0.01                   # 比例设置步长（1%）
    MIN_WITHDRAW_AMOUNT = 10.0    # 最低提现金额（元）
    FIRST_RECHARGE_PACKAGE_ID = 5  # 已下线的首充福利套餐ID（0.1元/99算力）。不再出现在 RECHARGE_PACKAGES，禁止新下单；历史已付款订单回调仍用它识别
    # ==================== 抽佣档位阶梯（新价目方案写死，2026-09-11） ====================
    # 渠道（邀请人）佣金按订单档位写死，不再由邀请人自调。
    #   ladder_rate   渠道比例（对外说明；= 渠道算力占不抽成到账的比例）
    #   channel_cash  渠道现金佣金（元）= 渠道算力 × 0.04 元/算力成本
    #   full_power    不抽成到账（无渠道时用户到账）
    #   invited_power 渠道存在时用户到账（尾数8口径）
    #   注：首充福利包（package_id=5，FIRST_RECHARGE_PACKAGE_ID）不定义档位——
    #   settle() 走「档位未定义→不抽佣全额到账」分支，与首充不抽佣语义一致。
    COMMISSION_TIERS = {
        # 直充（一次性）
        1:   dict(ladder_rate=0.30, full_power=122,  invited_power=88,   channel_cash=1.46,  name='算力包 88'),
        2:   dict(ladder_rate=0.27, full_power=700,  invited_power=508,  channel_cash=7.56,  name='算力包 508'),
        3:   dict(ladder_rate=0.22, full_power=1741, invited_power=1358, channel_cash=15.32, name='算力包 1358'),
        4:   dict(ladder_rate=0.18, full_power=3647, invited_power=2988, channel_cash=26.26, name='算力包 2988'),
        # 订阅（月付）
        101: dict(ladder_rate=0.25, full_power=428,  invited_power=328,  channel_cash=4.28,  name='订阅入门版'),
        102: dict(ladder_rate=0.19, full_power=1000, invited_power=808,  channel_cash=7.60,  name='订阅标准版'),
        103: dict(ladder_rate=0.15, full_power=2524, invited_power=2148, channel_cash=15.15, name='订阅专业版'),
        104: dict(ladder_rate=0.10, full_power=6216, invited_power=5598, channel_cash=24.86, name='订阅旗舰版'),
    }
    # 订阅佣金提现冻结天数（自佣金产生起）
    WITHDRAW_FREEZE_DAYS = 30
    # 订阅套餐 plan_id 下限（>= 该值视为订阅来源）
    SUBSCRIPTION_PLAN_ID_MIN = 100


class ChannelLevel:
    """用户渠道推广等级。

    默认用户始终可以使用邀请链接获取算力奖励；渠道现金佣金必须由管理员开启。
    社区版抽佣整体跳过，本字段仅商业版结算读取。
    """
    NONE = 0          # 默认：邀请链接仅算力奖励，不展示渠道佣金
    INVITE = 1        # 兼容历史：推广链接（仅算力奖励）
    COMMISSION = 2    # 管理员开启后：渠道现金佣金
    VALID = (0, 1, 2)
    CUSTOMER_SERVICE_WECHAT = 'jeffstric'

    @classmethod
    def is_commission_enabled(cls, level) -> bool:
        try:
            return int(level or 0) >= cls.COMMISSION
        except (TypeError, ValueError):
            return False


class CommissionLogStatus:
    """佣金明细状态"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'AVAILABLE': '可用(未提现)',
        'WITHDRAWN': '已提现',
        'REVERSED': '已冲正',
    }
    AVAILABLE = 0   # 可用（未提现）
    WITHDRAWN = 1   # 已提现
    REVERSED = 2    # 已冲正（退款预留）


class CommissionWithdrawStatus:
    """佣金提现申请状态"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'PENDING': '待审核',
        'PAID': '已打款',
        'REJECTED': '已驳回',
    }
    PENDING = 0     # 待审核
    PAID = 1        # 已打款
    REJECTED = 2    # 已驳回


# 系统配置相关常量
class SystemConfigConstants:
    """系统配置相关常量"""
    CONFIG_KEY_MAX_LENGTH = 256  # 配置键最大长度


# 向后兼容别名
CONFIG_KEY_MAX_LENGTH = SystemConfigConstants.CONFIG_KEY_MAX_LENGTH


# 营销智能体固定 world_id（营销场景不需要多世界概念）
MARKETING_WORLD_ID = "1"


# 会话历史配置相关常量
class SessionHistoryConstants:
    """会话历史配置相关常量"""
    MAX_HISTORY_MESSAGES = 100  # 最大历史消息数量（剧本创作需要较多上下文）
    MIN_HISTORY_MESSAGES = 10   # 最小保留的历史消息数量（确保上下文连续性）
    TRUNCATION_KEEP_SYSTEM = True  # 截断时保留系统提示
    SESSION_EXPIRE_HOURS_SCRIPT = 72      # 剧本智能体过期时长（小时，3天）
    SESSION_EXPIRE_HOURS_MARKETING = 336  # 营销智能体过期时长（14天 = 336小时）


# 向后兼容别名
MAX_HISTORY_MESSAGES = SessionHistoryConstants.MAX_HISTORY_MESSAGES
MIN_HISTORY_MESSAGES = SessionHistoryConstants.MIN_HISTORY_MESSAGES


# Gemini API URL 格式常量
GEMINI_URL_FORMATS = {
    "proxy": "/gemini/v1/models/{model}:generateContent",      # 第三方代理格式（如 jiekou.ai）
    "official": "/v1beta/models/{model}:generateContent"       # Google 官方格式
}


# 外部链接常量
class ExternalLinks:
    """外部链接常量"""
    USER_MANUAL_URL = 'https://bq3mlz1jiae.feishu.cn/wiki/W1h2wCK3mi1CgDk36LEcVqggnLe'  # 使用手册
    # 官方微信群二维码（注册引导 / 常驻入口）
    # 注意：该图床仅提供 HTTP，HTTPS 会连接失败（ERR_CONNECTION_REFUSED）
    WX_GROUP_QR_URL = 'http://ailive.perseids.cn/upload/assert/wx_group.jpg'
    # HTTPS 站点下由后端代理拉取，避免浏览器混合内容拦截
    WX_GROUP_QR_PROXY_PATH = '/api/system/wx-group-qr'
    WX_GROUP_QR_PROXY_CONNECT_TIMEOUT = 5   # 秒
    WX_GROUP_QR_PROXY_READ_TIMEOUT = 15     # 秒
    WX_GROUP_QR_PROXY_MAX_BYTES = 2 * 1024 * 1024  # 2MB
    WX_GROUP_QR_PROXY_CACHE_TTL = 3600      # 内存缓存秒数
    # 意见反馈个人微信二维码（右下角 FAB / 弹窗；与官方群二维码无关）
    # 可通过 frontend.feedback_qr_url 覆盖；支持 /files/... 同源路径或可公网访问的图片 URL
    FEEDBACK_QR_URL = '/files/二维码.jpg'
    # 渠道推广申请弹窗中的客服微信二维码（扫码添加客服，申请开通渠道佣金）
    # 可通过 frontend.customer_service_qr_url 覆盖；支持 /files/... 同源路径或可公网访问的图片 URL
    CUSTOMER_SERVICE_QR_URL = '/files/二维码.jpg'


# 阿里云百炼（DashScope）BaseURL 常量
# 用户只配置基础 URL；大模型走 OpenAI 兼容接口时自动追加 DASHSCOPE_COMPATIBLE_MODE_SUFFIX，
# 生图/生视频走 DashScope 原生异步接口时自动追加 DASHSCOPE_API_V1_SUFFIX。
# 规范化逻辑见 config/config_util.py 的 normalize_aliyun_bailian_base_url()
DASHSCOPE_BASE_URL_DEFAULT = 'https://dashscope.aliyuncs.com'
DASHSCOPE_COMPATIBLE_MODE_SUFFIX = '/compatible-mode/v1'
DASHSCOPE_API_V1_SUFFIX = '/api/v1'


# vLLM 服务地址占位默认值：各环境部署时必须把 llm.vllm.base_url 配成实际地址。
# 不内置任何一台机器的内网地址——该模型由多客户共用。
VLLM_BASE_URL_DEFAULT = 'http://vllm-host:8000'


# LLM 模型和供应商常量
class LLMVendor:
    """LLM 供应商"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'JIEKOU': '接口供应商（Gemini 模型）',
        'ALIYUN': '阿里云百炼（通义千问 Qwen 模型）',
        'OLLAMA': '本地运行供应商（Ollama 模型）',
        'VOLCENGINE': '火山引擎供应商（Doubao / DeepSeek-V4 / GLM-5.3 模型）',
        'CLAUDE': 'Claude 供应商（Anthropic 模型）',
        'ZJT_API': 'ZJT API 供应商（Qwen3.5/3.6 模型）',
        'DEEPSEEK': 'DeepSeek 供应商（DeepSeek-V4 模型）',
        'AGNES': 'Agnes 供应商（Agnes 2.5 对话模型）',
        'MIMO': '小米 MiMo 供应商（mimo-v2.5 / mimo-v2.6 系列，Token Plan 套餐）',
        'VLLM': '本地推理供应商（vLLM 模型）',
        'GLMCN': '智谱 BigModel 国内站供应商（GLM-5.3 / GLM-5.3-Flash 模型）',
        'CHINA_MOBILE': '中国移动一站式模型服务平台（DeepSeek-V4.1-Flash 模型）',
    }
    JIEKOU = 'jiekou'
    ALIYUN = 'aliyun'
    OLLAMA = 'ollama'
    VOLCENGINE = 'volcengine'
    CLAUDE = 'claude'
    ZJT_API = 'zjt_api'
    DEEPSEEK = 'deepseek'
    AGNES = 'agnes'
    MIMO = 'mimo'
    VLLM = 'vllm'
    GLMCN = 'glmcn'
    CHINA_MOBILE = 'china_mobile'


class LLMModel:
    """LLM 模型名称"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'GEMINI_3_FLASH': 'Gemini 3 Flash Preview',
        'GEMINI_3_5_FLASH': 'Gemini 3.5 Flash',
        'GEMINI_3_1_PRO': 'Gemini 3.1 Pro Preview',
        'QWEN_3_5_PLUS': 'Qwen 3.5 Plus',
        'QWEN_3_6_PLUS': 'Qwen 3.6 Plus',
        'QWEN_PLUS': 'Qwen Plus',
        'OLLAMA_QWEN_3_6_35B': 'Ollama Qwen 3.6 35B',
        'OLLAMA_QWEN_3_8_27B': 'Ollama Qwen 3.8 27B',
        'VLLM_QWEN_3_8_27B': 'vLLM Qwen 3.8 27B',
        'VLLM_QWEN_4_35B_A3B': 'vLLM Qwen4 35B A3B（NVFP4）',
        'DOUBAO_SEED_2_0_PRO': 'Doubao Seed 2.0 Pro',
        'DOUBAO_SEED_2_0_LITE': 'Doubao Seed 2.0 Lite',
        'GLM_5_3_FLASH': 'GLM 5.3 Flash（火山方舟 / 智谱 BigModel 双供应商）',
        'GLM_5_3': 'GLM 5.3（智谱 BigModel 国内站）',
        'CLAUDE_HAIKU_4_5': 'Claude Haiku 4.5',
        'DEEPSEEK_V4_FLASH': 'DeepSeek V4 Flash',
        'DEEPSEEK_V4_PRO': 'DeepSeek V4 Pro',
        'AGNES_2_5_FLASH': 'Agnes 2.5 Flash',
        'AGNES_2_5_PRO': 'Agnes 2.5 Pro',
        'MIMO_V2_5': '小米 MiMo V2.5',
        'MIMO_V2_5_PRO': '小米 MiMo V2.5 Pro',
        'MIMO_V2_6_FLASH': '小米 MiMo V2.6 Flash',
        'MIMO_V2_6_PRO': '小米 MiMo V2.6 Pro',
        'REDUCE_VIOLATION_DEFAULT': '内容安全提示词改写默认模型（reduce-violation 兜底）',
    }
    # Gemini 模型
    GEMINI_3_FLASH = 'gemini-3-flash-preview'
    GEMINI_3_5_FLASH = 'gemini-3.5-flash'
    GEMINI_3_1_PRO = 'gemini-3.1-pro-preview'

    # Qwen 模型
    QWEN_3_5_PLUS = 'qwen3.5-plus'
    QWEN_3_6_PLUS = 'qwen3.6-plus'
    QWEN_PLUS = 'qwen-plus'

    # Ollama 模型
    OLLAMA_QWEN_3_6_35B = 'qwen3.6:35b-a3b'
    OLLAMA_QWEN_3_8_27B = 'qwen3.8:27b'

    # vLLM 模型（本地 vLLM 推理服务，复用同一 model 记录，按 vendor 区分）
    VLLM_QWEN_3_8_27B = 'qwen3.8:27b'

    # vLLM Qwen4（自建 vLLM 0.3.x Docker 栈，NVFP4 权重 + DFlash2 投机解码）
    # model 表友好名称 -> vLLM served-model-name（服务端 served 名带 NVFP4 后缀）
    VLLM_QWEN_4_35B_A3B = 'qwen4-35b-a3b'
    VLLM_QWEN_4_35B_A3B_SERVED = 'Qwen4-35B-A3B-NVFP4'

    # Doubao 模型
    DOUBAO_SEED_2_0_PRO = 'doubao-seed-2-0-pro'
    DOUBAO_SEED_2_0_LITE = 'doubao-seed-2-0-lite'

    # GLM 模型（火山方舟上架的智谱 GLM-5.3-Flash，API ID 带版本后缀，
    # 由 volcengine 客户端 _MODEL_NAME_MAP 映射）
    GLM_5_3_FLASH = 'glm-5.3-flash'

    # GLM 模型（智谱 BigModel 国内站官方 GLM-5.3 旗舰，纯文本，
    # API model ID 即 glm-5.3，无需映射）
    GLM_5_3 = 'glm-5.3'

    # Claude 模型
    CLAUDE_HAIKU_4_5 = 'claude-haiku-4-5'

    # DeepSeek 模型
    DEEPSEEK_V4_FLASH = 'deepseek-v4-flash'
    DEEPSEEK_V4_PRO = 'deepseek-v4-pro'
    # VL 实验模型：支持图片理解，计费与 deepseek-v4-flash 一致
    DEEPSEEK_V4_FLASH_VISION_EXP = 'deepseek-v4-flash-vision-exp'

    # Agnes 模型
    AGNES_2_5_FLASH = 'agnes-2.5-flash'
    AGNES_2_5_PRO = 'agnes-2.5-pro'

    # 小米 MiMo 模型（Token Plan 套餐，OpenAI 兼容端点 token-plan-cn.xiaomimimo.com/v1）
    MIMO_V2_5 = 'mimo-v2.5'
    MIMO_V2_5_PRO = 'mimo-v2.5-pro'
    MIMO_V2_6_FLASH = 'mimo-v2.6-flash'
    MIMO_V2_6_PRO = 'mimo-v2.6-pro'

    # 内容安全提示词改写（reduce-violation）的默认兜底模型
    # 前端未传/所选拆分模型供应商未配置时使用；复用剧本拆分默认模型，走 DEEPSEEK 供应商独立 key
    # （2026-08：原默认 gemini-3-flash-preview 已下线）
    REDUCE_VIOLATION_DEFAULT = 'deepseek-v4-flash'

    # Qwen3.8 思考强度映射：前端 thinking_effort 值 -> chat template 的 reasoning_effort
    # （Qwen 官方模型卡 / vLLM 官方部署配方使用的参数名）。
    # Qwen3.8 官方支持 low/medium/xhigh（无 "high"），前端沿用 low/medium/high 三档，
    # 故 "high" 需映射为 "xhigh"。
    QWEN_REASONING_EFFORT_MAP = {
        'low': 'low',
        'medium': 'medium',
        'high': 'xhigh',
        'xhigh': 'xhigh',
    }

    # Qwen4 思考强度映射：前端 thinking_effort 值 -> 顶层 reasoning_effort。
    # vLLM 0.34（reasoning parser=qwen4）只接受 none/low/high/xhigh：
    # medium 会被 normalize_thinking_controls 拒绝（400），off 在 schema 层即 400。
    # 前端沿用 low/medium/high 三档，这里保持强度单调：medium→high、high→xhigh。
    QWEN4_REASONING_EFFORT_MAP = {
        'low': 'low',
        'medium': 'high',
        'high': 'xhigh',
        'xhigh': 'xhigh',
    }
    # Qwen4 关闭思考的唯一可用值：不下发参数时服务端仍会思考，
    # 而 'off' 会被 schema 拒绝；实测 'none' → reasoning_tokens=0。
    QWEN4_REASONING_EFFORT_DISABLED = 'none'

    # GLM-5.3 思考强度映射：前端 thinking_effort 值 -> 方舟 reasoning_effort。
    # GLM-5.3 始终启用思考（thinking.type 仅支持 enabled，默认即开，无法关闭），
    # reasoning_effort 仅支持 low/high/max（无 "medium"，默认 max）；前端沿用
    # low/medium/high 三档，"medium"→"high"、"high"→"max" 保持强度单调。
    GLM_REASONING_EFFORT_MAP = {
        'low': 'low',
        'medium': 'high',
        'high': 'max',
        'max': 'max',
    }


# 供应商图标映射（前端显示用）
VENDOR_ICONS = {
    'jiekou': '☁️',
    'aliyun': '🌐',
    'ollama': '🖥️',
    'volcengine': '🌋',
    'zjt_api': '🚀',
    'deepseek': '🔍',
    'agnes': '✨',
    'mimo': '📱',
    'vllm': '⚡',
    'glmcn': '🤖',
    'china_mobile': '📡',
}

# 模型前缀 -> 供应商映射（用于 LLMClientFactory 路由）
MODEL_PREFIX_VENDOR_MAP = {
    'gemini': LLMVendor.JIEKOU,
    # 'qwen4' 必须先于 'qwen'：前缀按插入序先命中先路由，
    # 否则 qwen4-35b-a3b 会被 'qwen' 通配路由到阿里云百炼
    'qwen4': LLMVendor.VLLM,  # 自建 vLLM 的 Qwen4-35B-A3B
    'qwen': LLMVendor.ALIYUN,
    'gpt': LLMVendor.ALIYUN,
    'claude': LLMVendor.CLAUDE,
    'ollama': LLMVendor.OLLAMA,
    'vllm': LLMVendor.VLLM,  # 本地 vLLM 推理服务
    'doubao': LLMVendor.VOLCENGINE,
    # 前缀按插入序先命中先路由：方舟 glm-5.3-flash 必须先于下方 'glm' 通配项，
    # 否则会被前缀重叠路由到智谱 BigModel（glm-5.3-flash 以 glm-5.3 开头）
    'glm-5.3-flash': LLMVendor.VOLCENGINE,  # 方舟上架的智谱 GLM-5.3-Flash
    'glm': LLMVendor.GLMCN,  # 智谱 BigModel 国内站的 GLM 系列（glm-5.3 等）
    'qwen3.5': LLMVendor.ZJT_API,  # ZJT API 的 Qwen 3.5 Plus 模型
    'qwen3.6': LLMVendor.ZJT_API,  # ZJT API 的 Qwen 3.6 Plus 模型
    'deepseek': LLMVendor.DEEPSEEK,  # DeepSeek 的 DeepSeek-V4 模型
    'agnes': LLMVendor.AGNES,  # Agnes AI 对话模型
    'mimo': LLMVendor.MIMO,  # 小米 MiMo 的 mimo-v2.5 / mimo-v2.6 系列模型
}


# ============ 管理后台 · 大模型分段计费 ============

class AdminBillingConstants:
    """管理后台 LLM 分段计费 / AI 改档常量"""
    _CONSTANT_GROUP = True
    # 1 点算力 = 0.04 元
    POWER_YUAN = 0.04
    # 元/百万 token ↔ threshold 换算：threshold = POWER_YUAN * 1e6 / yuan_per_m
    YUAN_PER_M_SCALE = 1_000_000
    # AI 改档默认引擎：deepseek 供应商 + deepseek-v4-pro
    AI_DEFAULT_VENDOR = LLMVendor.DEEPSEEK
    AI_DEFAULT_MODEL = LLMModel.DEEPSEEK_V4_PRO
    # LLM 调用超时（秒）
    AI_TIMEOUT_SEC = 60
    # 抽成上限 100%
    MAX_COMMISSION_RATE = 1.0


class TokenRefundCalcConstants:
    """缓存双重计费历史退费测算常量（script/token_cache_refund_calc.py）"""
    _CONSTANT_GROUP = True
    # 支付订单状态：1-已支付（枚举定义见 model/payment_orders.py）
    PAYMENT_STATUS_PAID = 1
    # 退费资格线：累计实付 <= 该金额（元）的用户不退（未充值或仅 0.1 元首充体验包）
    MIN_RECHARGE_YUAN = 0.1


class PeakValleyBillingConstants:
    """大模型峰谷计费常量（北京时间，UTC+8）

    DeepSeek 官方自 2026-08-17 起采用峰谷定价：高峰时段价格为空闲时段的 2 倍。
    自 2026-08-23 00:00（北京时间）起高峰时段为周一至周五 9:00-12:00、14:00-18:00，
    其余（含周末全天）为空闲时段；此前高峰窗口不区分星期，周末同时段同为高峰。
    历史补扣 / 对账重算时按 WEEKEND_OFF_PEAK_FROM 区分新旧规则。
    其他模型默认 time_period='normal'，不参与峰谷，完全向后兼容。
    """
    _CONSTANT_GROUP = True
    # 计费时段枚举
    PERIOD_NORMAL = 'normal'        # 不分峰谷（向后兼容，现有模型默认值）
    PERIOD_PEAK = 'peak'            # 高峰时段
    PERIOD_OFF_PEAK = 'off_peak'    # 空闲时段
    ALL_PERIODS = (PERIOD_NORMAL, PERIOD_PEAK, PERIOD_OFF_PEAK)

    # AI 改档「目标计费模式」（UI 层概念，非数据库时段）
    # normal=通用价格（一组价，不分时段）；peak_valley=高峰/低谷（两组价，按时段扣费）
    # 两种模式互斥：选其一生成方案时，AI 会自动清理另一模式的冲突档位
    TARGET_MODE_NORMAL = 'normal'
    TARGET_MODE_PEAK_VALLEY = 'peak_valley'
    ALL_TARGET_MODES = (TARGET_MODE_NORMAL, TARGET_MODE_PEAK_VALLEY)

    # 高峰时段（左闭右开 [start_hour, end_hour)），北京时间 UTC+8
    # DeepSeek 官方：9:00-12:00、14:00-18:00；其余为空闲
    PEAK_TIME_RANGES = ((9, 12), (14, 18))

    # 高峰仅限周一至周五（ISO 星期，周一=1..周日=7）；周六日全天空闲
    PEAK_WEEKDAYS = (1, 2, 3, 4, 5)
    # 周末全天空闲的生效时刻：北京时间 2026-08-23 00:00（naive，与 to_bjt_naive 同基准）。
    # 此前周末 9-12 / 14-18 仍为高峰档，8-23 前的 token_log 补扣按旧规则算
    WEEKEND_OFF_PEAK_FROM = datetime(2026, 8, 23)


# ============ 一体包 MySQL binlog 保留 ============

class MysqlBinlogConstants:
    """一体包内置 MySQL 的 binlog 保留策略（仅写配置文件，无运行时 SQL）"""
    # 约 7 天；对应 my.ini/my.cnf 中 binlog_expire_logs_seconds
    EXPIRE_LOGS_SECONDS = 7 * 24 * 3600  # 604800


# ============ 自动升级相关常量 ============

class UpgradeConstants:
    """自动升级配置常量"""
    ENABLED = True                          # 是否启用启动时检查更新
    CHECK_ON_STARTUP = True                 # 启动时是否检查
    AUTO_UPDATE = False                     # 是否静默自动更新
    BRANCH = "main"                         # 跟踪分支
    TIMEOUT_SECONDS = 30                    # git fetch/pull 超时（秒）
    DEFAULT_REPO_URL = ""                   # 默认仓库地址（为空时跳过检查）


# ============ 通知系统常量 ============

class NotificationConstants:
    """通知系统常量"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'TYPE_ANNOUNCEMENT': '公告',
        'TYPE_MAINTENANCE': '维护',
        'TYPE_FEATURE': '新功能',
        'TYPE_SECURITY': '安全',
        'LEVEL_INFO': '信息',
        'LEVEL_WARNING': '警告',
        'LEVEL_ERROR': '错误',
        'LEVEL_SUCCESS': '成功',
    }
    REMOTE_API_BASE = "https://ailive.perseids.cn:11443/api/v1"
    CHECK_INTERVAL = 3600

    # 通知类型
    TYPE_ANNOUNCEMENT = "announcement"
    TYPE_MAINTENANCE = "maintenance"
    TYPE_FEATURE = "feature"
    TYPE_SECURITY = "security"

    # 通知级别
    LEVEL_INFO = "info"
    LEVEL_WARNING = "warning"
    LEVEL_ERROR = "error"
    LEVEL_SUCCESS = "success"


class AnnouncementConstants:
    """本站公告（announcements 表）常量"""
    _CONSTANT_GROUP = True
    _LABELS = {
        'STATUS_DRAFT': '草稿',
        'STATUS_PUBLISHED': '已发布',
        'STATUS_OFFLINE': '已下线',
    }

    # 公告状态（draft -> published -> offline，offline/draft 可重新发布）
    STATUS_DRAFT = "draft"
    STATUS_PUBLISHED = "published"
    STATUS_OFFLINE = "offline"

    # 公告级别（model/announcements.py 的 VALID_LEVELS 引用此处，避免双处定义）
    VALID_LEVELS = ('info', 'success', 'warning', 'error')

    # publish_at/expire_at 归一化后允许的 datetime 格式（datetime-local 前端值
    # 秒位可选）；不合法值在服务层拒绝，避免 SQL 报错原文透出客户端
    DATETIME_FORMATS = ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M')

    # 公告图片上传
    UPLOAD_CATEGORY = "announcement"                              # upload/ 下子目录
    MAX_IMAGE_SIZE = 10 * 1024 * 1024                             # 单张图片大小上限 10MB
    ALLOWED_IMAGE_EXTS = ('.jpg', '.jpeg', '.png', '.gif', '.webp')

    # 用户侧列表/轮询
    DEFAULT_LIST_LIMIT = 50                                       # 用户侧单次拉取公告条数上限


class MediaUploadSafetyConstants:
    """上传媒体文件安全校验常量（防存储型 XSS / 内存磁盘滥用）

    背景：/upload/ 由 StaticFiles 直接对外提供，若放任 .html/.svg 等落盘，
    会以 text/html 同域返回形成存储型 XSS。所有接收用户上传媒体文件的
    端点必须走 utils/media_upload.py 的扩展名白名单 + 魔数校验 + 大小上限。
    """
    _CONSTANT_GROUP = True
    _LABELS = {
        'BLOCKED_EXTS': '显式拒绝的危险扩展名（浏览器可执行/可渲染）',
        'IMAGE_EXTS': '图片扩展名白名单',
        'VIDEO_EXTS': '视频扩展名白名单',
        'AUDIO_EXTS': '音频扩展名白名单',
        'SCENE_3D_EXTS': '3D 场景资产扩展名白名单（GLB）',
        'MAX_IMAGE_SIZE': '单张图片大小上限',
        'MAX_VIDEO_SIZE': '单个视频大小上限',
        'MAX_AUDIO_SIZE': '单个音频大小上限',
        'MAX_SCENE_3D_SIZE': '单个 3D 场景 GLB 大小上限',
        'CHUNK_SIZE': '分块读取块大小',
        'MAGIC_SCAN_BYTES': '魔数校验读取的头部字节数',
        'TIFF_EXTS': '允许上传但落盘前必须转码的 TIFF 扩展名',
        'TIFF_CONVERT_TARGET_EXT': 'TIFF 转码目标扩展名（浏览器可解码）',
        'JFIF_EXTS': '允许上传但落盘前必须重命名的 JFIF 扩展名',
        'JFIF_CONVERT_TARGET_EXT': 'JFIF 归一化目标扩展名（内容同为 JPEG，仅重命名）',
    }

    # 显式拒绝：命中时返回针对性错误信息（白名单本身已排除，这里用于精确提示）
    BLOCKED_EXTS = ('.html', '.htm', '.svg', '.xhtml', '.xml', '.js', '.mjs', '.css')

    # 扩展名白名单（与 _MEDIA_EXTENSIONS / StaticFiles 服务范围保持媒体类型）。
    # tif/tiff 浏览器 <img> 无法解码、CDN 扩展名表也不认，放行仅用于上传入口，
    # 落盘前由 utils/media_upload.convert_tiff_file_to_png 统一转 PNG 后再对外服务
    # jfif 内容即标准 JPEG（同 FF D8 FF 魔数），放行仅用于上传入口，
    # 落盘前由 utils/media_upload.normalize_uploaded_image_file 重命名为 .jpg
    IMAGE_EXTS = ('.jpg', '.jpeg', '.png', '.webp', '.gif', '.bmp', '.tif', '.tiff', '.jfif')
    VIDEO_EXTS = ('.mp4', '.mov', '.webm', '.avi', '.mkv')
    AUDIO_EXTS = ('.mp3', '.wav', '.m4a', '.aac', '.ogg', '.flac')
    # 3D 场景资产（GLB 唯一权威改造 §30）：3D 空间编辑器导出的场景 GLB，
    # 魔数 'glTF'（glTF 容器头 4 字节）。二进制模型文件不可被浏览器执行，
    # 但 Content-Type 由 StaticFiles 按扩展名给出，仍需白名单+魔数双校验。
    SCENE_3D_EXTS = ('.glb',)
    DOWNLOAD_MEDIA_MIMES = {
        ".mov": ("video/quicktime",),
        ".avi": ("video/x-msvideo",),
        ".webm": ("video/webm",),
        ".mkv": ("video/x-matroska",),
        ".wav": ("audio/wav", "audio/x-wav", "audio/wave"),
        ".m4a": ("audio/mp4", "audio/x-m4a"),
        ".aac": ("audio/aac",),
        ".ogg": ("audio/ogg", "application/ogg"),
        ".flac": ("audio/flac", "audio/x-flac"),
    }

    # 大小上限（按媒体类别分档；分块读取累计校验，超限即中断并清理半成品）
    MAX_IMAGE_SIZE = 20 * 1024 * 1024                             # 图片 20MB（安全硬上限；业务上限由 upload.max_image_size_mb 控制）
    MAX_VIDEO_SIZE = 200 * 1024 * 1024                            # 视频 200MB
    MAX_AUDIO_SIZE = 50 * 1024 * 1024                             # 音频 50MB
    MAX_SCENE_3D_SIZE = 50 * 1024 * 1024                          # 场景 GLB 50MB（体块级房间环境远低于此）

    # 分块读取参数
    CHUNK_SIZE = 1024 * 1024                                      # 每块 1MB
    MAGIC_SCAN_BYTES = 32                                         # 头部魔数扫描字节数

    # TIFF 专用：上传按 10MB 图片上限校验，但落盘后必须转码（浏览器 <img>
    # 不解码 TIFF、CDN/proxy 的 MIME 表也不含 tif），upload 目录不得残留 .tif 文件。
    # 转码取第一帧；16bit 降为 8bit；CMYK 转 RGB；转码产物体积不设上限（限制的是上传原文件）
    TIFF_EXTS = ('.tif', '.tiff')
    TIFF_CONVERT_TARGET_EXT = '.png'

    # JFIF 专用：.jfif 内容即标准 JPEG（JPEG/JFIF 是同一文件格式的正式名称），
    # 浏览器 <img> 可正常解码，但部分 CDN/proxy 的 MIME 表不含 jfif，
    # 与 TIFF 同策略：上传入口放行、落盘后归一化为 .jpg（无损，仅重命名），
    # upload 目录不得残留 .jfif 文件。
    JFIF_EXTS = ('.jfif',)
    JFIF_CONVERT_TARGET_EXT = '.jpg'


# ============ 智能插入分镜 ============
SMART_INSERT_SHOT_TIMEOUT = 30  # 智能体调用超时（秒）
# 无斜杠形式：DeepSeek 客户端不剥离 'deepseek/' 前缀（_resolve_model_name 为纯字典映射），
# 斜杠形式会原样透传给 API 导致 404；工厂按 MODEL_PREFIX_VENDOR_MAP['deepseek'] 前缀路由
SMART_INSERT_SHOT_DEFAULT_MODEL = 'deepseek-v4-flash'  # 降级默认模型

# ============ 默认 LLM 模型选择策略 ============
# 当数据库没有配置默认 LLM 模型时，使用以下优先级选择：
# 1. 首选供应商 + 首选模型
# 2. 首选供应商 + 任意模型
# 3. 列表第一项
# 场景级性价比/效果双档见 config/model_catalog.py，本常量仅作无目录时的回退。
DEFAULT_LLM_MODEL_PREFERRED_VENDORS = ['deepseek']  # 首选供应商列表（按优先级排序）
DEFAULT_LLM_MODEL_PREFERRED_MODEL = 'deepseek-v4-flash'  # 首选模型名称


# ============ 智能体语言指令常量 ============

LANGUAGE_INSTRUCTIONS = {
    "en": "\n\n" + "="*60 + "\n"
          "【CRITICAL LANGUAGE REQUIREMENT - HIGHEST PRIORITY】\n"
          "You MUST respond ENTIRELY in English. This is MANDATORY.\n"
          "- ALL output text, questions, explanations, and interactions MUST be in English\n"
          "- Do NOT use Chinese characters in your response AT ALL\n"
          "- Ignore any Chinese language bias from the system prompt above\n"
          "- The user interface is in English, so ALL communication must be in English\n"
          "="*60,
}


# ============ 素材输出语言（marketing_agent 输出语言设置） ============
# 前端 marketing_agent.html「输出语言」下拉，随 /api/session/{id}/task 请求体的
# output_language 字段传入，由 API 层拼成 [输出语言要求] 指令块注入任务 user_message，
# 经 PM Agent 传导给图片/视频/数字人/文案等专家智能体，控制素材中呈现文字与口播的语言。
# 与 TaskCreateRequest.language（UI 界面语言，控制 agent 对话回复语言）语义分离。
# - 前端默认「自动」：不传该字段，由后端按界面语言回落（MATERIAL_LANGUAGE_LOCALE_FALLBACK）
# - zh 系/未知界面语言不注入任何指令，维持现状默认中文语境，对存量用户零影响

# 「自动」档按 UI locale 回落的素材语言表；未命中的 locale（含 zh 系）返回空 = 不注入
MATERIAL_LANGUAGE_LOCALE_FALLBACK = {
    'en': 'English',
}
# 自定义语言名长度上限（防止超长/恶意文本塞进 user_message）
MATERIAL_OUTPUT_LANGUAGE_MAX_LENGTH = 50
# 输出语言指令块模板（注入任务 user_message，PM 与专家智能体均可见）
OUTPUT_LANGUAGE_INSTRUCTION_TEMPLATE = (
    "\n\n[输出语言要求]\n"
    "用户指定本次生成素材的输出语言为：{language}。请遵守：\n"
    "1. 生成的图片/视频素材中呈现给观众的所有文字（海报文案、店招、字幕、包装、招牌等）必须使用{language}\n"
    "2. 视频口播旁白、数字人播报文案必须使用{language}\n"
    "3. 营销文案类交付物（带货脚本、广告创意、产品文案）使用{language}\n"
    "4. 品牌名、店名等专有名词按用户提供的原文保留，不翻译\n"
    "5. 本要求优先级高于技能文件中「提示词用英文」的默认规则：提示词可继续用英文编写，"
    "但其中引用的画面文字与口播内容必须按{language}原样书写\n"
    "6. PM 委托专家智能体时，必须在 task_description 中明确传达本输出语言要求"
)


# ============ 供应商切换差价结算（"贵扣便宜用"修复） ============
# 任务按供应商A价格扣费、失败切换到供应商B后成功时，按B的实际价格双向结算差价：
#   多扣 → 退差  diff-refund-{原扣费流水号}（behavior=increase）
#   少扣 → 补收  diff-charge-{原扣费流水号}（behavior=deduct，best-effort 不追债）
# 结算逻辑见 utils/computing_power.py: settle_task_success_diff
DIFF_REFUND_TXN_PREFIX = 'diff-refund-'
DIFF_CHARGE_TXN_PREFIX = 'diff-charge-'


# ============ AI 介入程度（intervention_level） ============
# 前端 script_writer.html 顶栏「AI 介入程度」选择器，随 /api/session/{id}/task 请求体传入，
# 由 PM Agent 随任务 user 消息注入生效（见 pm_agent.execute）。
# - balanced：标准（默认，不注入指令，维持 SOP 默认行为：资产创建一步到位）
# - concise：简洁·少提问（需求收集项（题材/集数/时长/画风）与大纲、剧本定稿仍必须询问，其余决策自行完成）
# - detailed：精细·多确认（角色卡/场景道具创建后恢复满意度确认与形象生成对象选择）
INTERVENTION_LEVEL_BALANCED = 'balanced'
INTERVENTION_LEVEL_CONCISE = 'concise'
INTERVENTION_LEVEL_DETAILED = 'detailed'
VALID_INTERVENTION_LEVELS = {
    INTERVENTION_LEVEL_BALANCED, INTERVENTION_LEVEL_CONCISE, INTERVENTION_LEVEL_DETAILED,
}
INTERVENTION_LEVEL_DEFAULT = INTERVENTION_LEVEL_BALANCED

# 各档位随任务注入的行为指令（balanced 不注入）
INTERVENTION_LEVEL_INSTRUCTIONS = {
    INTERVENTION_LEVEL_CONCISE: (
        "\n\n[系统指令·AI介入程度：简洁·少提问]\n"
        "用户希望尽量少被打断，请遵守：\n"
        "1. 需求收集阶段的基础创作参数（题材/风格、集数与每集时长、画风类型）属于必须确认项："
        "用户消息中未明确给出的，仍须使用 ask_user 依次询问，不得自行决定；已明确给出的不要重复询问\n"
        "2. 除上述需求收集项和大纲、剧本定稿等必要节点外，其余决策自行完成并在进度消息中汇报，不使用 ask_user\n"
        "3. 角色卡、场景道具创建后直接一步到位生成形象（SOP 默认行为）\n"
        "4. 遇到必须二选一且影响成本或风格的决策时（第1条豁免项除外），选择最稳妥的方案并在进度消息中说明理由"
    ),
    INTERVENTION_LEVEL_DETAILED: (
        "\n\n[系统指令·AI介入程度：精细·多确认]\n"
        "用户希望在关键节点进行更多确认，请遵守（SOP 中「资产创建一步到位、不询问用户」的规则在本模式下让位于以下流程）：\n"
        "1. 角色卡创建完成后：先使用 ask_user 展示角色清单并确认是否满意；"
        "满意后再使用 ask_user 让用户选择需要生成形象的角色（options 只列 reference_image 为空的角色，multiSelect），"
        "然后才调用 character-image-designer\n"
        "2. 场景和道具创建完成后：同样先使用 ask_user 确认满意度，"
        "再让用户选择需要生成形象的场景和道具，然后才调用 location-prop-image-designer\n"
        "3. 大纲、剧本的确认步骤照常执行"
    ),
}


# ============ 单元测试基础设施 ============
# 隔离执行模式下单个测试模块的子进程超时（秒）：
# 防止个别测试模块挂死拖垮整轮 CI（scripts/testing/run_unit_tests.py --isolate）。
# 600s 的依据：本地无 MySQL 时部分驱动测试每用例要等 ~4s 连接拒绝，
# 大模块（如 test_seedance_volcengine_v1_driver 82 用例 ≈ 330s）需要余量；
# DB 集成类模块（crud/driver_integration）含 alembic 迁移与建表，耗时更长，
# 如仍遇合理超时可用 --module-timeout 覆盖。
UNIT_TEST_MODULE_TIMEOUT_SECONDS = 600


# ============ 导演台全景环境尺度对齐（services/director_stage_env_fit.py） ============
# 用 VL 视觉模型估计 360 全景背景的 horizonY / sceneScale / groundY，把 3D 人偶对齐到全景场景。
# 数值范围与该模块 SYSTEM_PROMPT 中的约定保持一致：
#   horizonY（米）：0=照片地平线在脚边，1.5=平视，范围 0~2.5
#   sceneScale（相对当前身高倍率）：人偶像玩具则增大、像巨人则减小，范围 0.5~4
#   groundY（米）：人偶脚底相对 3D 地面，脚悬空为负（如 -0.8~-1.5）、陷地为正
DS_ENV_FIT_PREFERRED_VENDOR = 'volcengine'
DS_ENV_FIT_PREFERRED_MODEL = 'doubao-seed-2-0-lite'
DS_ENV_FIT_DEFAULT_HORIZON = 1.5
DS_ENV_FIT_HORIZON_MIN = 0.0
DS_ENV_FIT_HORIZON_MAX = 2.5
DS_ENV_FIT_DEFAULT_SCALE = 1.0
DS_ENV_FIT_SCALE_MIN = 0.5
DS_ENV_FIT_SCALE_MAX = 4.0
DS_ENV_FIT_DEFAULT_GROUND = 0.0
DS_ENV_FIT_GROUND_MIN = -2.0
DS_ENV_FIT_GROUND_MAX = 1.0
DS_ENV_FIT_ALLOWED_IMAGE_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.webp')
# 预览图压缩（asyncio.to_thread 执行）与 VL 请求（wait_for 整体超时 = LLM_TIMEOUT + 10）的超时（秒）
DS_ENV_FIT_COMPRESS_TIMEOUT = 15
DS_ENV_FIT_LLM_TIMEOUT = 60

# ── 故事板 3D 预览「对话改机位」（单轮 LLM 参数提取，仿导演台 env_fit 轻量模式）──
# 机位参数模型与 spatial_3d_preview.js setCamera(ex,ey,ez,tx,ty,tz,fov) 一致：Y-up 米制，地面 y=0
SB_CAMERA_CHAT_LLM_TIMEOUT = 60             # LLM 请求超时（秒），wait_for 整体兜底 = LLM_TIMEOUT + 15
SB_CAMERA_CHAT_MAX_MESSAGE_CHARS = 300      # 用户指令最大长度
SB_CAMERA_CHAT_MAX_ENTITIES = 40            # 注入 prompt 的空间对象清单上限
SB_CAMERA_CHAT_POS_ABS_MAX = 30.0           # eye/target 任意分量绝对值上限（米）
SB_CAMERA_CHAT_EYE_Y_MIN = 0.05
SB_CAMERA_CHAT_EYE_Y_MAX = 12.0
SB_CAMERA_CHAT_TARGET_Y_MIN = -2.0
SB_CAMERA_CHAT_TARGET_Y_MAX = 12.0
SB_CAMERA_CHAT_FOV_DEFAULT = 50
SB_CAMERA_CHAT_FOV_MIN = 15
SB_CAMERA_CHAT_FOV_MAX = 120
SB_CAMERA_CHAT_TEMPERATURE = 0.2
SB_CAMERA_CHAT_MAX_TOKENS = 400

# ── 故事板 3D 预览「对话调整站位/机位」（单轮 LLM 参数提取，扩展 camera_chat 到实体移动）──
# 与 SB_CAMERA_CHAT_* 同口径：Y-up 米制，坐标 clamp 到 ±POS_ABS_MAX；moves 只许动
# 清单内已有实体（角色站位/朝向、道具落点），机位可同帧一起改（null=不改）。
SB_SCENE_ADJUST_LLM_TIMEOUT = 60            # LLM 请求超时（秒），wait_for 整体兜底 = +15
SB_SCENE_ADJUST_MAX_MESSAGE_CHARS = 300     # 用户指令最大长度
SB_SCENE_ADJUST_MAX_ENTITIES = 40           # 注入 prompt 的空间对象清单上限
SB_SCENE_ADJUST_MAX_MOVES = 8               # 单条指令最多移动的实体数（防批量漂移）
SB_SCENE_ADJUST_POS_ABS_MAX = 30.0          # x/z/y 任意分量绝对值上限（米）
SB_SCENE_ADJUST_PROP_Y_MIN = 0.0            # 道具落点高度下限（地面）
SB_SCENE_ADJUST_PROP_Y_MAX = 3.0            # 道具落点高度上限（高柜/墙挂）
SB_SCENE_ADJUST_TEMPERATURE = 0.2
SB_SCENE_ADJUST_MAX_TOKENS = 800
# 角色姿态 pose（与前端 resolvePose 同口径：身体高度比例，只开放站/蹲/坐三档）
SB_SCENE_ADJUST_POSE_STAND = 1.0
SB_SCENE_ADJUST_POSE_CROUCH = 0.62
SB_SCENE_ADJUST_POSE_SIT = 0.55
SB_SCENE_ADJUST_POSE_VALUES = (
    SB_SCENE_ADJUST_POSE_STAND,
    SB_SCENE_ADJUST_POSE_CROUCH,
    SB_SCENE_ADJUST_POSE_SIT,
)
# 中文/英文别名 → 标准 pose（LLM 与前端清单上报都可能用别名）
SB_SCENE_ADJUST_POSE_ALIASES = {
    "站": SB_SCENE_ADJUST_POSE_STAND,
    "站姿": SB_SCENE_ADJUST_POSE_STAND,
    "站立": SB_SCENE_ADJUST_POSE_STAND,
    "stand": SB_SCENE_ADJUST_POSE_STAND,
    "standing": SB_SCENE_ADJUST_POSE_STAND,
    "蹲": SB_SCENE_ADJUST_POSE_CROUCH,
    "蹲姿": SB_SCENE_ADJUST_POSE_CROUCH,
    "蹲下": SB_SCENE_ADJUST_POSE_CROUCH,
    "crouch": SB_SCENE_ADJUST_POSE_CROUCH,
    "坐": SB_SCENE_ADJUST_POSE_SIT,
    "坐姿": SB_SCENE_ADJUST_POSE_SIT,
    "坐下": SB_SCENE_ADJUST_POSE_SIT,
    "sit": SB_SCENE_ADJUST_POSE_SIT,
    "sitting": SB_SCENE_ADJUST_POSE_SIT,
}
SB_SCENE_ADJUST_POSE_LABELS = {
    SB_SCENE_ADJUST_POSE_STAND: "站立",
    SB_SCENE_ADJUST_POSE_CROUCH: "蹲",
    SB_SCENE_ADJUST_POSE_SIT: "坐",
}

# ── 图文抓取（article_to_video，公众号/小红书 → 营销视频脚本）──
# 公众号：mp.weixin.qq.com 服务端渲染页免登录可抓（2026-09 实测）；图片 mmbiz.qpic.cn 服务端下载无防盗链拦截，仍统一带 Referer 保险
# 小红书：免登录纯 HTTP 不可行（WAF 按 TLS 指纹拦截 + PC web 强制登录态），本期仅保留 XhsProvider 抽象接口
ARTICLE_FETCH_HTTP_TIMEOUT = 20              # 公众号文章页 HTTP 超时（秒）
ARTICLE_FETCH_IMAGE_TIMEOUT = 30             # 图片下载超时（秒）
ARTICLE_FETCH_XHS_TIMEOUT = 30               # 小红书抓取超时（秒，下期 provider 实现启用）
ARTICLE_FETCH_XHS_MIN_INTERVAL = 10          # 同来源两次小红书抓取最小间隔（秒，下期启用）
ARTICLE_FETCH_MAX_IMAGES = 24                # 单篇图片上限（对齐抖音图文实际上限；Agent 按 VL 识图描述选相关图作参考）
ARTICLE_FETCH_MAX_TEXT_CHARS = 8000          # 正文注入 LLM 的最大字符数
ARTICLE_FETCH_IMAGE_MAX_BYTES = 15 * 1024 * 1024   # 单图大小上限
ARTICLE_FETCH_RATE_LIMIT_PER_USER_HOUR = 10  # 每用户每小时抓取次数上限（进程内滑动窗口）
ARTICLE_FETCH_ALLOWED_HOSTS = (
    'mp.weixin.qq.com',        # 微信公众号
    'xiaohongshu.com',         # 小红书（www./探查页）
    'www.xiaohongshu.com',
    'xhslink.com',             # 小红书分享短链（先跟随跳转再校验最终域名）
    'douyin.com',              # 抖音（www./note|video 页）
    'www.douyin.com',
    'v.douyin.com',            # 抖音分享短链（整链传供应商解析）
    'iesdouyin.com',           # 抖音分享链接备用域
)
ARTICLE_FETCH_WECHAT_UA = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36'
)
# 公众号图片下载 Referer（mmbiz.qpic.cn 防盗链白名单域）
ARTICLE_FETCH_WECHAT_REFERER = 'https://mp.weixin.qq.com/'
# 微信内置浏览器 UA：部分受限文章仅微信内可见
ARTICLE_FETCH_WECHAT_INAPP_UA = (
    'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) '
    'Chrome/124.0.0.0 Mobile Safari/537.36 MicroMessenger/8.0.49.2600(0x28003135) XWEB/1160'
)

# ── 信息采集供应商（article_fetch 第三方通道，TikHub）──
# 按次计费 $0.01/次；官方建议客户端超时 30s（过小会"已扣费但收不到响应"），且禁止自动重试（重试=重复扣费）
ARTICLE_FETCH_TIKHUB_BASE_URL = 'https://api.tikhub.io'
ARTICLE_FETCH_TIKHUB_TIMEOUT = 35            # TikHub 官方建议 30s，留 5s 网络余量
ARTICLE_FETCH_COMMENTS_TOP_N = 10            # 评论抓取保留条数（按点赞排序取首页精选）
# 公众号抓取通道模式（article_fetch.wechat_provider）：
#   ''      = 跟随 TikHub key 状态（默认）：配置了 key → auto，未配置 → self（零成本现状）
#   self    = 仅自研免登录通道（零成本，受限文章不可得）
#   auto    = 自研优先，命中访问限制/失败时自动走 TikHub 兜底（需配置 key，按次计费）
#   tikhub  = 全部走 TikHub（最稳，每篇 $0.01）
ARTICLE_FETCH_WECHAT_PROVIDER = ''
# 小红书抓取通道（article_fetch.xhs_provider）：空=未开通（默认）；tikhub=启用
ARTICLE_FETCH_XHS_PROVIDER = ''

# ============ 用户昵称/备注（model/users.py、api/user.py、api/admin.py） ============
# 昵称长度上限（DB 列 VARCHAR(50)，用户输入按 UTF-8 字符数校验）
NICKNAME_MAX_LEN = 30
# 管理员备注长度上限（DB 列 VARCHAR(500)）
REMARK_MAX_LEN = 500

# ============ 用户分组（model/user_group.py、api/admin.py） ============
# 分组名称长度上限（DB 列 VARCHAR(100)）
USER_GROUP_NAME_MAX_LEN = 100
# 分组备注长度上限（DB 列 VARCHAR(500)）
USER_GROUP_REMARK_MAX_LEN = 500
# 报表"未分组"桶的虚拟分组 id（users.group_id IS NULL 的用户归入此桶）
REPORT_UNGROUPED_GROUP_ID = 0

# ============ 分组管理员分配算力（model/computing_power.py、api/admin.py） ============
# 分组管理员把自有算力分给成员的流水号前缀：一次划转写两条 computing_power_log，
# gat_<request_id>:out（转出方 deduct）/ gat_<request_id>:in（接收方 increase）。
# 消耗类统计（每日统计/月度分组报表/月活）按此前缀排除，避免自有算力的组内划转被算成消耗。
GROUP_ADMIN_TRANSFER_TXN_PREFIX = 'gat'
# 上述排除用的 LIKE 模式（绑定参数传入；\_ 转义下划线，只匹配字面 gat_ 前缀）
GROUP_ADMIN_TRANSFER_TXN_LIKE_PATTERN = GROUP_ADMIN_TRANSFER_TXN_PREFIX + r'\_%'
# 分配流水的 message 文案（转出/接收两条流水相同，方向由 behavior 与 note 体现）
GROUP_ADMIN_TRANSFER_LOG_MESSAGE = '分组管理员转移算力'
# 分配备注长度上限（落 computing_power_log.note，DB 列 VARCHAR(500)）
GROUP_ADMIN_TRANSFER_NOTE_MAX_LEN = 200
# 前端每次打开分配弹窗生成的请求号格式（幂等用：同一请求号重复提交返回 409）
GROUP_ADMIN_TRANSFER_REQUEST_ID_PATTERN = r'^[A-Za-z0-9_-]{8,64}$'
# computing_power_log.note 列长度：分配备注加上「分给谁 / 来自谁」后落库前的截断上限
COMPUTING_POWER_LOG_NOTE_MAX_LEN = 500

# ============ 管理端报表（api/admin.py /reports/*） ============
# 月度分组算力报表默认查询月数
REPORT_MONTHLY_DEFAULT_MONTHS = 6
# 月度分组算力报表最大查询月数
REPORT_MONTHLY_MAX_MONTHS = 24
# 分组成员分页每页上限
USER_GROUP_MEMBERS_PAGE_SIZE_MAX = 100
# 默认昵称（随机趣味名，如"机智的熊猫"= 形容词 + 动物，不带数字）去重尝试次数
NICKNAME_GENERATE_MAX_ATTEMPTS = 10

NICKNAME_ADJECTIVES = (
    '机智的', '勇敢的', '快乐的', '神秘的', '温柔的', '活泼的', '安静的', '闪亮的', '可爱的', '认真的',
    '幸运的', '甜甜的', '酷酷的', '呆萌的', '灵巧的', '热情的', '悠闲的', '可靠的', '聪慧的', '好奇的',
    '元气的', '软软的', '毛茸茸的', '圆滚滚的', '暖乎乎的', '亮晶晶的', '笑眯眯的', '蹦蹦跳跳的', '灵动的', '乖巧的',
    '调皮的', '憨憨的', '软萌的', '慢悠悠的', '懒洋洋的', '兴高采烈的', '无忧无虑的', '自由自在的', '神采奕奕的', '朝气蓬勃的',
    '憨态可掬的', '古灵精怪的', '天真烂漫的', '纯真的', '善良的', '诚实的', '幽默的', '开朗的', '乐观的', '积极的',
    '勤奋的', '细心的', '耐心的', '体贴的', '大方的', '谦虚的', '坚强的', '坚定的', '执着的', '专注的',
    '灵敏的', '敏捷的', '轻快的', '优雅的', '从容的', '淡定的', '洒脱的', '爽朗的', '明媚的', '灿烂的',
    '温暖的', '贴心的', '治愈的', '萌萌的', '水灵灵的', '亮闪闪的', '金灿灿的', '喜洋洋的', '美滋滋的', '暖洋洋的',
    '静悄悄的', '轻盈的', '飘逸的', '清新的', '淡雅的', '精致的', '巧妙的', '聪明的', '睿智的', '敏锐的',
    '爽快的', '干练的', '麻利的', '机灵的', '活跃的', '精力充沛的', '笑哈哈的', '慢性子的', '急性子的', '乐呵呵的',
)
NICKNAME_ANIMALS = (
    '熊猫', '小猫', '小狗', '兔子', '狐狸', '松鼠', '海豚', '企鹅', '刺猬', '小鹿',
    '老虎', '狮子', '考拉', '仓鼠', '水獭', '鹦鹉', '浣熊', '柴犬', '北极熊', '小熊',
    '大象', '长颈鹿', '斑马', '河马', '猴子', '金丝猴', '树懒', '袋鼠', '白鲸', '虎鲸',
    '海獭', '海豹', '海龟', '海星', '水母', '章鱼', '乌龟', '蜗牛', '蝴蝶', '蜜蜂',
    '萤火虫', '蜻蜓', '瓢虫', '金鱼', '锦鲤', '金丝雀', '百灵鸟', '黄鹂', '喜鹊', '燕子',
    '天鹅', '白鹭', '火烈鸟', '猫头鹰', '啄木鸟', '蜂鸟', '孔雀', '鸳鸯', '丹顶鹤', '白鸽',
    '海鸥', '云雀', '麻雀', '山羊', '绵羊', '小羊', '羊驼', '骆驼', '小马', '毛驴',
    '驯鹿', '狍子', '麋鹿', '豹子', '猎豹', '雪豹', '狼', '水豚', '旱獭', '土拨鼠',
    '花栗鼠', '龙猫', '豚鼠', '河狸', '棕熊', '蜜獾', '穿山甲', '食蚁兽', '小熊猫', '狐猴',
    '眼镜猴', '懒猴', '松鼠猴', '柯基', '比熊', '博美', '边牧', '金毛', '哈士奇', '萨摩耶',
)

# ============ 分镜图肢体结构守卫（services/storyboard_reference_prompt_service.py） ============
# 分镜图肢体结构守卫：拼在生图 prompt 尾部的固定正向约束（火山 images/generations 接口
# 无 negative_prompt，只能正向声明）。防拆分侧漏网的多手/多指描述（如"双手撑伞+另一只手
# 推门"=3 只手）被生图模型忠实复现成多手畸变（2026-11-24）。
STORYBOARD_LIMB_INTEGRITY_GUARD_TEXT = (
    "人物肢体结构准确：单个人物只出现两只手，每只手五根手指；"
    "画面中不得出现多余的手臂、手指或肢体。"
)

# ============ 场景图纯环境守卫（services/storyboard_reference_prompt_service.py） ============
# 场景参考图必须是无人的纯环境空镜：场景描述若带人物活动（如"守卫把守的大门"、"顾客
# 盈门的咖啡厅"），生图模型会把人画进场景参考图，污染后续子场景 i2i / 首帧参考链
# （2026-11-24，与肢体守卫同期）。
SCENE_NO_PEOPLE_GUARD_TEXT = (
    "纯环境空镜：画面中不出现任何人物、人形轮廓、手部或身体局部；"
    "仅呈现场景空间、物品与光照本身。"
)

# ============ 资产参考图画幅锁定（script_writer_core/mcp_tool.py） ============
# 角色/场景/道具参考图（单图、2x2/3x3 宫格、角色造型变体）固定横屏 16:9，与成片画幅解耦：
# 资产参考图是分镜首帧 / 子场景 i2i / 角色参考链的素材底图，画幅必须稳定。LLM 传参、
# 世界图片偏好、任务快照里的画幅（如竖屏短剧的 workflow_ratio=9:16）对资产图一律不生效
# （2026-12-07 事故：竖屏世界里 PM 给场景设计师下达「构图：竖屏 9:16」，设计师显式传
# aspect_ratio=9:16，场景参考图出成竖图）。分镜首帧/空镜底图（item_type 8/9）与不绑定
# item 的通用生图不受此约束，仍跟随故事板画幅/界面偏好。
ASSET_REFERENCE_IMAGE_ASPECT_RATIO = "16:9"
# 资产图被强制拉回 16:9 时，给自由文本提示词补的横向构图声明（仅当原请求画幅不是 16:9
# 时追加）：抵消提示词里可能已写入的竖屏构图描述（如 "vertical 9:16 composition"）。
# 宫格提示词是 JSON，不追加。
ASSET_REFERENCE_LANDSCAPE_GUARD_TEXT = (
    "Wide 16:9 landscape frame: compose the image horizontally across the full width. "
    "横屏 16:9 宽画幅，按横向构图组织画面。"
)
# 原提示词已很长时不再追加守卫，避免把逼近模型提示词上限（如 5000 字符）的提示词顶超限。
ASSET_REFERENCE_LANDSCAPE_GUARD_MAX_PROMPT_CHARS = 4000


def generate_default_nickname(used_names=None) -> str:
    """生成随机趣味默认昵称（如"机智的熊猫"，形容词 + 动物，不带数字）。

    纯函数、无 DB 依赖（Alembic 迁移脚本直接 import 使用）。
    used_names 为调用方已占用的昵称集合（迁移批量回填时传入避免批内重复）；
    运行时路径由 UsersModel 负责查库去重。组合空间 100*100=10000，
    尝试 NICKNAME_GENERATE_MAX_ATTEMPTS 次仍撞名则直接返回（昵称不要求唯一，重复无碍）。
    """
    used = used_names if isinstance(used_names, set) else set()
    for _ in range(NICKNAME_GENERATE_MAX_ATTEMPTS):
        name = random.choice(NICKNAME_ADJECTIVES) + random.choice(NICKNAME_ANIMALS)
        if name not in used:
            return name
    return random.choice(NICKNAME_ADJECTIVES) + random.choice(NICKNAME_ANIMALS)

# ==================== 微信内 openid 中转（固定出口 IP）====================
class WechatOpenidRelayConstants:
    """微信内 openid 中转（固定出口 IP）常量。

    背景：`sns/oauth2/access_token` 属公众号接口，受公众号后台「API IP 白名单」
    约束；主站出口 IP 不固定，故可选用一台固定出口 IP 的中转节点（squid 正向
    代理，仅放行 `CONNECT api.weixin.qq.com:443`）发起该请求。

    配置键路径：`pay.wxpay.openid_relay.*`（动态配置：DB 优先 + YAML 兜底）。
    真实 `proxy_url`（含代理凭据）只写 `config_prod.yml`，禁止提交、禁止入日志。

    未配置 / `enabled=false` 时，行为与改动前完全一致（直连、超时 30s、不传 proxy）。
    运维手册见 docs/backend/wechat_openid_relay.md。
    """

    # —— 配置键（相对 pay.wxpay.openid_relay 之下）——
    KEY_ENABLED = 'enabled'
    KEY_PROXY_URL = 'proxy_url'
    KEY_CA_BUNDLE = 'ca_bundle'
    KEY_TIMEOUT_SECONDS = 'timeout_seconds'
    KEY_FALLBACK_DIRECT = 'fallback_direct'
    KEY_EXPECTED_EGRESS_IP = 'expected_egress_ip'

    # —— 默认值 ——
    ENABLED_DEFAULT = False
    PROXY_URL_DEFAULT = ''
    CA_BUNDLE_DEFAULT = ''
    TIMEOUT_SECONDS_DEFAULT = 30
    FALLBACK_DIRECT_DEFAULT = False
    EXPECTED_EGRESS_IP_DEFAULT = ''

    # 改动前的直连超时（秒）：中转关闭时固定用它，保证零行为变化
    DIRECT_TIMEOUT_SECONDS = 30.0

    # 微信换取 openid 接口（全项目唯一受公众号 IP 白名单影响的调用点）
    WECHAT_OPENID_URL = 'https://api.weixin.qq.com/sns/oauth2/access_token'
    GRANT_TYPE = 'authorization_code'

    # 微信返回码：40164 = 调用来源 IP 不在公众号「API IP 白名单」
    ERRCODE_IP_NOT_IN_WHITELIST = 40164
    # 微信返回码：40029 = code 无效（正常业务错误，照旧返回）
    ERRCODE_INVALID_CODE = 40029

    # —— HTTP 状态码 ——
    HTTP_CONFIG_INCOMPLETE = 500
    HTTP_RELAY_NOT_CONFIGURED = 503
    HTTP_RELAY_UNAVAILABLE = 502
    HTTP_WECHAT_BUSINESS_ERROR = 400

    # —— 提示文案 ——
    MSG_CONFIG_INCOMPLETE = '微信配置不完整'
    MSG_RELAY_NOT_CONFIGURED = 'openid 中转节点未配置'
    MSG_RELAY_UNAVAILABLE = 'openid 中转节点不可用'
    MSG_WHITELIST_HINT = (
        'openid 换取被微信拒绝（40164）：中转出口 IP 不在公众号「API IP 白名单」，'
        '请把中转出口 IP 加入白名单'
    )

    # 代理跳 TLS 前缀：proxy_url 以此开头时用 httpx.Proxy + 自签 CA 校验
    HTTPS_PROXY_SCHEME = 'https://'

    @staticmethod
    def parse_bool(value: Any, default: bool = False) -> bool:
        """把 YAML/DB 返回的开关值解析成 bool。

        DB 动态配置（value_type=bool）已是真 bool；YAML 里若写成带引号的
        "false"/"0" 字符串，裸 bool() 会得到 True，必须按字符串语义解析。

        Args:
            value: 配置原始值（bool / 数字 / 字符串 / None）
            default: 无法识别时返回的默认值

        Returns:
            解析后的布尔值
        """
        if value is None:
            return default
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        text = str(value).strip().lower()
        if text in ('true', '1', 'yes', 'on'):
            return True
        if text in ('false', '0', 'no', 'off', ''):
            return False
        return default

