# -*- coding: utf-8 -*-
"""
Seedance TopenRouter 供应商 v1 版本驱动实现
异步 API - 创建任务后轮询状态
支持 Seedance 2.0 Fast / 2.0 / 2.0 Mini / 2.5 / 2.5 Flash / 2.6 / 2.6 Flash 模型

TopenRouter（topenrouter.chinadatapay.com）的视频接口与火山方舟协议同构：
- 请求体一致（model + content[] 带 role + ratio/duration/resolution/seed/watermark）
- 响应体一致（创建返回 {"id"}；查询返回 status/content.video_url/usage）
- 鉴权一致（Bearer）
差异仅为任务路径（/v1/video/tasks）、模型名简化（doubao-seedance-2.0 系列）、
状态枚举扩展（cancelled/expired，映射为失败）。

继承自火山引擎国内版驱动，覆盖配置加载（topenrouter 配置节）、任务路径与
真人素材处理（SeedanceHumanAssetMixin：模式写死为官方真人库透传 asset_library，
该网关模式唯一、无需用户选择；素材经 utils/seedance_asset_client.py 上传真人库
加白后以 asset:// 引用；素材地址/Token 读 topenrouter.asset_base_url / asset_api_key）。
"""
import json
from typing import Any, Dict

from .base_video_driver import BaseVideoDriver
from .seedance_volcengine_v1_driver import (
    Seedance25VolcengineV1Driver,
    Seedance26VolcengineV1Driver,
    SeedanceVolcengineV1Driver,
)
from config.config_util import get_config, get_dynamic_config_value
from config.constant import (
    SEEDANCE_2_5_AUDIO_MAX_TOTAL_DURATION,
    SEEDANCE_HUMAN_ASSET_MODE_ASSET_LIBRARY,
    TOPENROUTER_API_BASE_URL,
    TOPENROUTER_SEEDANCE_MODEL_ALIASES,
    TOPENROUTER_SUBMIT_TIMEOUT_SECONDS,
)
from config.unified_config import DriverImplementation, TaskTypeId


class SeedanceTopenrouterV1Driver(SeedanceVolcengineV1Driver):
    """
    Seedance TopenRouter v1 版本驱动（基类）

    协议与火山方舟同构，仅覆盖任务路径与模型名；真人素材模式写死为官方真人库
    透传（asset_library，见 SeedanceHumanAssetMixin._human_asset_mode_fixed），
    素材经真人库加白后以 asset:// 引用。

    注意：不应直接实例化基类，应使用具体的子类。
    """

    # TopenRouter 任务接口路径（与火山方舟不同的唯二路径差异之一）
    _create_task_path = "/v1/video/tasks"
    _query_task_path = "/v1/video/tasks"
    # TopenRouter 状态枚举比火山多 cancelled / expired，均映射为失败
    _valid_task_statuses = ("queued", "running", "succeeded", "failed", "cancelled", "expired")

    # 真人素材挂 topenrouter 配置组（asset_base_url / asset_api_key 素材地址与 Token），
    # 模式写死 asset_library：不读 topenrouter.human_asset_mode 配置（该配置键已移除）
    _human_asset_config_group = "topenrouter"
    _human_asset_mode_fixed = SEEDANCE_HUMAN_ASSET_MODE_ASSET_LIBRARY

    # TopenRouter 文档未列出的模型名按惯例推测，可经 topenrouter.model_aliases 热修正
    DEFAULT_MODEL_ALIASES = dict(TOPENROUTER_SEEDANCE_MODEL_ALIASES)

    # 创建任务接口单独超时（秒）：上游网关同步预审慢（实测 9~10s+，见
    # config/constant.py::TOPENROUTER_SUBMIT_TIMEOUT_SECONDS 注释），仅放宽此一处，
    # 轮询 GET 等仍走全局 request_timeout。父类 submit_task 经
    # request_params.get("timeout", self._timeout) 消费该值。
    _submit_timeout_seconds = TOPENROUTER_SUBMIT_TIMEOUT_SECONDS

    def build_create_request(self, ai_tool) -> Dict[str, Any]:
        request_params = super().build_create_request(ai_tool)
        if isinstance(request_params, dict) and request_params.get("success") is not False:
            # 父类已塞全局 self._timeout，此处覆盖为本网关的提交专用超时
            request_params["timeout"] = self._submit_timeout_seconds
        return request_params

    def __init__(self, driver_type: int, model_name: str, impl_name: str):
        # 跳过父类 __init__，直接调用 BaseVideoDriver 避免加载火山国内配置
        BaseVideoDriver.__init__(
            self,
            driver_name=impl_name,
            driver_type=driver_type
        )

        # 从 TopenRouter 配置节加载
        self._api_key = get_dynamic_config_value("topenrouter", "api_key", default="")
        self._base_url = get_dynamic_config_value(
            "topenrouter", "base_url", default=""
        ).rstrip("/") or TOPENROUTER_API_BASE_URL
        self._timeout = get_dynamic_config_value("timeout", "request_timeout", default=30)

        # 模型名称：默认别名映射 + 配置覆盖（配置优先）
        model_aliases = dict(self.DEFAULT_MODEL_ALIASES)
        configured_aliases = get_dynamic_config_value("topenrouter", "model_aliases", default={})
        if isinstance(configured_aliases, str):
            try:
                configured_aliases = json.loads(configured_aliases)
            except (json.JSONDecodeError, TypeError):
                configured_aliases = {}
        if isinstance(configured_aliases, dict):
            model_aliases.update(configured_aliases)
        self._model = model_aliases.get(model_name, model_name)

        # 是否为本地环境
        self._is_local = get_dynamic_config_value("server", "is_local", default=False)
        self._config = get_config()

        # 测试模式配置
        self._test_mode_enabled = get_dynamic_config_value("test_mode", "enabled", default=False)
        self._mock_video_url = get_dynamic_config_value("test_mode", "mock_videos", default={}).get("image_to_video")

        self._validate_required({
            "TopenRouter API Key": self._api_key,
        })

    # ---------- 状态映射（cancelled/expired → failed） ----------

    def _map_task_status(self, status: str) -> str:
        if status in ("cancelled", "expired"):
            return "failed"
        return status


# ============ 具体模型实现类 ============

class Seedance20FastTopenrouterV1Driver(SeedanceTopenrouterV1Driver):
    """Seedance 2.0 Fast TopenRouter 驱动"""

    def __init__(self):
        super().__init__(
            driver_type=22,
            model_name="doubao-seedance-2-0-fast-260128",
            impl_name=DriverImplementation.SEEDANCE_2_0_FAST_TOPENROUTER_V1,
        )


class Seedance20TopenrouterV1Driver(SeedanceTopenrouterV1Driver):
    """Seedance 2.0 TopenRouter 驱动"""

    def __init__(self):
        super().__init__(
            driver_type=23,
            model_name="doubao-seedance-2-0-260128",
            impl_name=DriverImplementation.SEEDANCE_2_0_TOPENROUTER_V1,
        )


class Seedance20MiniTopenrouterV1Driver(SeedanceTopenrouterV1Driver):
    """Seedance 2.0 Mini TopenRouter 驱动"""

    def __init__(self):
        super().__init__(
            driver_type=31,
            model_name="doubao-seedance-2-0-mini-260615",
            impl_name=DriverImplementation.SEEDANCE_2_0_MINI_TOPENROUTER_V1,
        )


class Seedance25TopenrouterV1Driver(SeedanceTopenrouterV1Driver):
    """
    Seedance 2.5 全模态 TopenRouter 驱动

    接口与 2.0 系列完全兼容，参考音频限制与火山 2.5 一致：
    总时长 ≤30s 且 ≤10 段（见基类 R2V_AUDIO_MAX_* 注释）。
    """

    R2V_AUDIO_MAX_TOTAL_SECONDS = SEEDANCE_2_5_AUDIO_MAX_TOTAL_DURATION
    R2V_AUDIO_MAX_COUNT = 10

    def __init__(self):
        super().__init__(
            driver_type=36,
            model_name="doubao-seedance-2-5-260628",
            impl_name=DriverImplementation.SEEDANCE_2_5_TOPENROUTER_V1,
        )


class Seedance25FlashTopenrouterV1Driver(Seedance25TopenrouterV1Driver, Seedance25VolcengineV1Driver):
    """
    Seedance 2.5 Flash 全模态 TopenRouter 驱动（2026-11-12 发布）

    接口与 2.5 完全兼容，仅 model 名不同（网关渠道按火山原名
    doubao-seedance-2-5-flash-261115 注册，平台接口文档《Seedance 2.5 Flash
    视频生成接口》确认，无需别名映射，可被 topenrouter.model_aliases 配置热修正）。
    与 2.5 的差异同火山国内版：
    - 仅 480P / 720P（不支持 1080P，注册表分辨率档位不含 1080P）
    - 单次最多 10 个参考（参考图上限由任务级 max_multi_ref_images=10 约束）
    - 视频时长 [4, 30]s 或 -1（官方下限 4s，2/3s 档实测被 API 拒绝）
    - 视频编辑（omni_reference_task_type=edit）与 2.5 同一判定/计费入口
      （VIDEO_EDIT_BILLING_TASK_TYPES 按 driver_type 命中 Task 58）
    - 可选生成参数（output_format/bitrate_mode/web_search/omni_reference_task_type）
      经 _apply_generation_params 透传（第二基座引入，见
      Seedance25VolcengineV1Driver._apply_generation_params）

    第二基座 Seedance25VolcengineV1Driver 仅用于复用 2.5 可选参数钩子，
    其 __init__ 不会被调用（显式直调 SeedanceTopenrouterV1Driver.__init__），
    不会加载火山国内版配置。

    任务路径覆盖为火山方舟原生 /api/v3/contents/generations/tasks：
    平台接口文档明确 Flash 经该路径调用（2026-11-26 实测网关 /v1/video/tasks
    返回 400 model_not_found "No available channel for model ... under group
    default"——/v1/video/tasks 渠道组未接入 Flash）。响应/状态协议与
    /v1/video/tasks 一致（创建 {"id"}；查询 status + content.video_url），
    cancelled/expired 状态映射与素材库逻辑继承不变。
    """

    # Flash 在网关侧仅注册于 ark 原生路径（平台接口文档 1 节；
    # /v1/video/tasks 渠道组无 Flash，实测 400 model_not_found）
    _create_task_path = "/api/v3/contents/generations/tasks"
    _query_task_path = "/api/v3/contents/generations/tasks"

    def __init__(self):
        SeedanceTopenrouterV1Driver.__init__(
            self,
            driver_type=TaskTypeId.SEEDANCE_2_5_FLASH_IMAGE_TO_VIDEO,
            model_name="doubao-seedance-2-5-flash-261115",
            impl_name=DriverImplementation.SEEDANCE_2_5_FLASH_TOPENROUTER_V1,
        )


class Seedance26TopenrouterV1Driver(SeedanceTopenrouterV1Driver, Seedance26VolcengineV1Driver):
    """
    Seedance 2.6 全模态 TopenRouter 驱动（数据宝网关）

    接口与火山 2.6 完全兼容，仅配置节（topenrouter）、任务路径与鉴权不同。
    第二基座 Seedance26VolcengineV1Driver 仅用于复用 2.6 可选参数钩子
    （output_format / web_search / omni_reference_task_type，且不下发 bitrate_mode），
    其 __init__ 不会被调用（显式直调 SeedanceTopenrouterV1Driver.__init__），
    不会加载火山国内版配置。

    任务路径为火山方舟原生 /api/v3/contents/generations/tasks：数据宝《Seedance 2.6
    与 2.6 Flash 接口文档》以该路径创建任务（返回 {id, task_id, upstream_id}），
    与 2.5 Flash 同一写法；响应/状态协议一致，cancelled/expired 状态映射与素材库
    逻辑继承不变（真人素材写死 asset_library，经平台素材 Action 接口上传加白后
    以 asset:// 引用）。
    """

    # 数据宝文档以 ark 原生 v3 路径创建/查询任务（与 2.5 Flash 一致）
    _create_task_path = "/api/v3/contents/generations/tasks"
    _query_task_path = "/api/v3/contents/generations/tasks"

    R2V_AUDIO_MAX_TOTAL_SECONDS = SEEDANCE_2_5_AUDIO_MAX_TOTAL_DURATION
    R2V_AUDIO_MAX_COUNT = 10

    def __init__(self):
        SeedanceTopenrouterV1Driver.__init__(
            self,
            driver_type=TaskTypeId.SEEDANCE_2_6_IMAGE_TO_VIDEO,
            model_name="doubao-seedance-2-6-261215",
            impl_name=DriverImplementation.SEEDANCE_2_6_TOPENROUTER_V1,
        )


class Seedance26FlashTopenrouterV1Driver(Seedance26TopenrouterV1Driver):
    """
    Seedance 2.6 Flash 全模态 TopenRouter 驱动（数据宝网关）

    与 2.6 TopenRouter 仅模型名与参考素材上限不同：参考音频/视频上限 5 个
    （R2V_AUDIO_MAX_COUNT=5）。数据宝接口文档仅列 720p / 1080p，分辨率档位
    在实现方配置中按文档收窄（不含 480P）。
    """

    R2V_AUDIO_MAX_COUNT = 5

    def __init__(self):
        SeedanceTopenrouterV1Driver.__init__(
            self,
            driver_type=TaskTypeId.SEEDANCE_2_6_FLASH_IMAGE_TO_VIDEO,
            model_name="doubao-seedance-2-6-flash-261215",
            impl_name=DriverImplementation.SEEDANCE_2_6_FLASH_TOPENROUTER_V1,
        )
