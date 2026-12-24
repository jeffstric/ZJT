"""
MiniMax H3 智剧一键通驱动（任务式托管 API）

智剧一键通是**独立项目**，由第三方供应商按我方契约实现，契约见docs/drivers/
《对外接口文档-智剧一键通H3视频接口.md》。本文件只负责我方侧的参数组装、
提交、轮询与错误分类，不涉及实例池 / ComfyUI 细节：

  1. 素材解析：复用仙宫云子类钩子（多重继承，与 AutoDL Pro 同构）——
     参考图/音频槽位、提示词（优先 pipeline 优化结果）、无对白跳过音频、
     首尾帧/关键帧锚点语义、时长与分辨率口径全部零复制
  2. 素材转公网 URL：本地/局域网素材经七牛 CDN 转公网地址（供应商无上传 API）
  3. 提交：POST {base}/v1/h3/tasks（Authorization: Bearer + Idempotency-Key）
  4. 轮询：GET {base}/v1/h3/tasks/{task_id}；SUCCEEDED 后返回 result_url，
     由既有 download_queue 立即下载转存（成片 URL 短时效）
  5. 兜底：提交成功后记录锚点，超过 YIJIANTONG_TASK_MAX_AGE_SECONDS 判 FAILED
  6. 参考生「去油腻」LoRA：动态配置 yijiantong.realism_lora_strength > 0 时在请求体追加
     realism_lora_strength（契约选填字段），LoRA 节点与触发词由网关拼接；仅 reference_to_video 下发

与 AutoDL Pro 的差异只有传输层：AutoDL Pro 走「实例池 + ComfyUI 原生 API」，
本驱动走「智剧一键通任务式 REST API」，因此**不进** SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS、
不接实例池页面，任务走普通视频队列（与 AutoDL.Art 托管工作流同）。

配置：yijiantong.api_key（后台「快速配置 → 智剧一键通」填写，仅密钥）
      yijiantong.base_url（仅配置文件/系统配置，后台不暴露；留空时提交阶段报明确错误，
      刻意不设兜底域名，避免静默打到错误地址）
      yijiantong.realism_lora_strength（去油腻 LoRA 强度，0 = 关闭，建议 0.6）
"""
import json
import math
import threading
import time
import traceback
from typing import Any, Dict, List, Optional, Tuple

import requests

from config.config_util import get_config, get_dynamic_config_value
from config.constant import (
    LEGACY_RESOLUTION_EXTRA_CONFIG_KEY,
    VIDEO_CHAR_REPLACE_MAX_DURATION_SECONDS,
    VIDEO_CHAR_REPLACE_MIN_DURATION_SECONDS,
    VIDEO_RESOLUTION_EXTRA_CONFIG_KEY,
    YIJIANTONG_CHAR_REPLACE_PROMPT_MAX_CHARS,
    YIJIANTONG_CHAR_REPLACE_RESOLUTION_DEFAULT,
    YIJIANTONG_CHAR_REPLACE_RESOLUTION_EXTRA_KEY,
    YIJIANTONG_CHAR_REPLACE_RESOLUTION_VALUES,
    YIJIANTONG_MAX_KEYFRAME_REF_AUDIOS,
    YIJIANTONG_MAX_KEYFRAME_REF_PICTURES,
    YIJIANTONG_MAX_REFERENCE_AUDIOS,
    YIJIANTONG_MAX_REFERENCE_IMAGES,
    YIJIANTONG_REALISM_LORA_CAPABILITIES,
    YIJIANTONG_REALISM_LORA_FIELD,
    YIJIANTONG_REALISM_LORA_STRENGTH_MAX,
    YIJIANTONG_STATUS_POLL_TIMEOUT_SECONDS,
    YIJIANTONG_SUBMIT_TIMEOUT_SECONDS,
    YIJIANTONG_TASK_MAX_AGE_SECONDS,
    YIJIANTONG_TASKS_PATH,
)
from config.unified_config import DriverImplementation, TaskTypeId, VideoResolution
from utils.image_upload_utils import (
    compress_and_upload_image_sync,
    upload_media_to_cdn_sync,
)
from utils.sentry_util import AlertLevel, SentryUtil

from .base_video_driver import BaseVideoDriver
from .minimax_h3_i2v_xiangongyun_v1_driver import MinimaxH3I2vXiangongyunV1Driver
from .minimax_h3_keyframe_ref_xiangongyun_v1_driver import MinimaxH3KeyframeRefXiangongyunV1Driver
from .minimax_h3_xiangongyun_v1_driver import MinimaxH3ReferenceXiangongyunV1Driver
from .self_hosted_comfy_base_driver import (
    DEFAULT_RESOLUTION_TIER,
    LANDSCAPE_RATIOS,
    RESOLUTION_DIMENSIONS,
    RESOLUTION_TIER_MAP,
    SQUARE_RATIOS,
)

# 查询状态归一（契约枚举，见接口文档 §5；大小写不敏感）
_SUCCESS_STATES = {'SUCCEEDED', 'SUCCESS', 'COMPLETED'}
_FAILURE_STATES = {'FAILED', 'ERROR', 'CANCELED', 'CANCELLED'}
_RUNNING_STATES = {'QUEUED', 'PENDING', 'RUNNING', 'PROCESSING'}

# 网络异常（提交/轮询共用）。基类 BaseVideoDriver._request 会把 requests 的
# Timeout / ConnectionError 转成**内置** TimeoutError / ConnectionError 再抛，
# 所以只捕 requests.exceptions.* 永远匹配不上（会落到外层 except：提交变 SYSTEM 不重试、
# 查询直接判死退款）。两类都捕，兼容直接抛 requests 异常的路径。
_NETWORK_ERRORS = (
    ConnectionError,
    TimeoutError,
    requests.exceptions.Timeout,
    requests.exceptions.ConnectionError,
)


class MinimaxH3YijiantongBaseDriver(BaseVideoDriver):
    """
    MiniMax H3 智剧一键通驱动基类（任务式托管 API：提交 + 轮询）

    四个能力共用同一套提交/轮询协议，差异只在请求体槽位，由子类实现
    `_prepare_materials`（素材解析，前三个能力复用仙宫云子类）与 `_build_payload`。
    """

    # ==== provider 归属（与自托管 provider 层同名的类属性，便于日志/文案统一）====
    _PROVIDER = "yijiantong"
    _CONFIG_PREFIX = "yijiantong"
    _PROVIDER_LABEL = "智剧一键通"
    _ALERT_PREFIX = "YIJIANTONG"
    # 契约 capability 值（子类覆盖）
    _CAPABILITY = ""

    # 时长安全区间（与复用的仙宫云素材逻辑同口径：4-10s；人物替换子类覆盖为 5-25s）
    DEFAULT_DURATION_SECONDS = 5
    MIN_DURATION_SECONDS = 4
    MAX_DURATION_SECONDS = 10

    # 提交锚点：调度器每轮新建驱动实例，跨轮绝对时限必须挂类上（口径同自托管基类）
    _SUBMIT_ANCHORS: Dict[str, float] = {}
    _ANCHORS_LOCK = threading.Lock()

    def __init__(self, driver_name: str, driver_type: int):
        """
        Args:
            driver_name: 实现方名称（需与 IMPLEMENTATION_TO_ID 一致）
            driver_type: 任务类型（TaskTypeId / ai_tools.type）
        """
        # ⚠️ 显式调 BaseVideoDriver.__init__，不能用 super()：复合类的 MRO 里本类之后
        # 是仙宫云子类（__init__ 无参且会拉实例池配置），super() 会 TypeError/误校验。
        BaseVideoDriver.__init__(self, driver_name=driver_name, driver_type=driver_type)

        self._config = get_config()
        self._api_key = get_dynamic_config_value(self._CONFIG_PREFIX, "api_key", default="")
        # base_url 仅配置文件/系统配置；刻意不设兜底域名（留空 → 提交阶段明确报错）
        self._base_url = (get_dynamic_config_value(self._CONFIG_PREFIX, "base_url", default="") or "").strip().rstrip("/")
        self._timeout = get_dynamic_config_value("timeout", "request_timeout", default=30)
        # 本驱动超时常量是纯秒语义（YIJIANTONG_*_SECONDS），跳过基类毫秒换算
        self._skip_timeout_coerce = True

        self._test_mode_enabled = get_dynamic_config_value("test_mode", "enabled", default=False)
        self._mock_video_url = get_dynamic_config_value("test_mode", "mock_videos", default={}).get("image_to_video")

        # 只校验密钥：base_url 不作为实现方可见性门控（required_config_keys 同口径），
        # 否则后台「实现方管理」在供应商未就绪（base_url 留空）时看不到条目。
        self._validate_required({f"{self._PROVIDER_LABEL} API Key": self._api_key})

    # ==================== 报警 / 通用辅助 ====================

    def _send_alert(self, alert_type: str, message: str, context: Optional[Dict[str, Any]] = None) -> None:
        SentryUtil.send_alert(
            alert_type=alert_type,
            message=message,
            level=AlertLevel.ERROR,
            context=context,
        )

    def _parse_extra_config(self, ai_tool) -> Dict[str, Any]:
        """解析 extra_config JSON（口径同其他驱动）"""
        if not ai_tool.extra_config:
            return {}
        try:
            config = ai_tool.extra_config if isinstance(ai_tool.extra_config, dict) else json.loads(ai_tool.extra_config)
            return config if isinstance(config, dict) else {}
        except (json.JSONDecodeError, TypeError):
            self.logger.warning(f"无法解析 extra_config: {ai_tool.extra_config}")
            return {}

    @staticmethod
    def _split_reference_paths(raw) -> list:
        """解析参考媒体路径（ai_tools 落库格式为逗号分隔 URL 字符串）"""
        if not raw:
            return []
        if isinstance(raw, list):
            return [str(item).strip() for item in raw if str(item).strip()]
        return [item.strip() for item in str(raw).split(",") if item.strip()]

    def _clamp_duration(self, ai_tool) -> int:
        """时长钳制到本实现方合法区间（默认 4-10s，人物替换子类覆盖 5-25s）"""
        try:
            duration = int(ai_tool.duration or self.DEFAULT_DURATION_SECONDS)
        except (TypeError, ValueError):
            duration = self.DEFAULT_DURATION_SECONDS
        return max(self.MIN_DURATION_SECONDS, min(self.MAX_DURATION_SECONDS, duration))

    def _resolve_resolution_tier(self, extra_config: Dict[str, Any]) -> str:
        """平台分辨率标准值 → 契约 resolution 档位（480p / 720p）"""
        resolution = (
            extra_config.get(VIDEO_RESOLUTION_EXTRA_CONFIG_KEY)
            or extra_config.get(LEGACY_RESOLUTION_EXTRA_CONFIG_KEY)
        )
        tier = RESOLUTION_TIER_MAP.get(resolution)
        if not tier:
            if resolution:
                self.logger.warning(
                    f"{self._PROVIDER_LABEL}驱动收到未知分辨率 {resolution}，回落 {DEFAULT_RESOLUTION_TIER}"
                )
            tier = DEFAULT_RESOLUTION_TIER
        return tier

    def _resolve_dimensions(self, extra_config: Dict[str, Any], ratio: str) -> Tuple[int, int]:
        """平台分辨率 + 比例 → (width, height)；非原生比例按方向就近归并

        宽高表复用自托管基类的 RESOLUTION_DIMENSIONS（与仙宫云/AutoDL Pro 同一张表），
        保证同档位成片像素尺寸一致。
        """
        tier = self._resolve_resolution_tier(extra_config)
        if ratio in SQUARE_RATIOS:
            direction = 'square'
        elif ratio in LANDSCAPE_RATIOS:
            direction = 'landscape'
        else:
            direction = 'portrait'
        if ratio not in ('9:16', '16:9', '1:1'):
            self.logger.warning(
                f"{self._PROVIDER_LABEL}无 {ratio} 原生档位，已按方向归并为 {direction}（成片比例将与所选不一致）"
            )
        return RESOLUTION_DIMENSIONS[tier][direction]

    def _auth_headers(self, idempotency_key: Optional[str] = None) -> Dict[str, str]:
        """契约鉴权头：Bearer + 可选幂等键（防我方重试造成重复计费）"""
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {self._api_key}",
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    def _to_public_image_url(self, image_path: str, description: str) -> Tuple[Optional[str], Optional[str]]:
        """图片转公网 URL（本地/局域网压缩后上传七牛 CDN，外网 URL 由工具原样返回）"""
        success, url, error = compress_and_upload_image_sync(
            image_path, self._config, max_size_mb=10.0, is_local=True
        )
        if not success:
            return None, f"{description}处理失败: {error}"
        return url, None

    def _to_public_media_url(self, media_path: str, description: str) -> Tuple[Optional[str], Optional[str]]:
        """音频/视频转公网 URL（不压缩，口径同 AutoDL.Art 媒体上传）"""
        success, url, error = upload_media_to_cdn_sync(media_path, self._config)
        if not success:
            return None, f"{description}处理失败: {error}"
        return url, None

    # ==================== 素材上传（转公网 URL） ====================

    def _upload_materials(self, ctx: Dict[str, Any]) -> Tuple[Optional[Dict[str, str]], Optional[Dict[str, Any]]]:
        """
        把 context 里的本地/局域网素材转成公网 URL

        返回 (uploaded, error)：uploaded 键为 image_{i} / audio_{i} / video；
        空串槽位（不启用）跳过，不产生请求。
        """
        uploaded: Dict[str, str] = {}

        for idx, raw_path in enumerate(ctx.get("image_paths") or []):
            path = str(raw_path or "").strip()
            if not path:
                continue
            url, error = self._to_public_image_url(path, f"参考图{idx + 1}")
            if error:
                return None, {"success": False, "error": error, "error_type": "USER", "retry": False}
            uploaded[f"image_{idx}"] = url

        for idx, raw_path in enumerate(ctx.get("audio_paths") or []):
            path = str(raw_path or "").strip()
            if not path:
                continue
            url, error = self._to_public_media_url(path, f"参考音频{idx + 1}")
            if error:
                return None, {"success": False, "error": error, "error_type": "USER", "retry": False}
            uploaded[f"audio_{idx}"] = url

        video_path = str(ctx.get("video_path") or "").strip()
        if video_path:
            url, error = self._to_public_media_url(video_path, "参考视频")
            if error:
                return None, {"success": False, "error": error, "error_type": "USER", "retry": False}
            uploaded["video"] = url

        return uploaded, None

    # ==================== 去油腻 LoRA（契约选填字段） ====================

    def _resolve_realism_lora_strength(self) -> Optional[float]:
        """参考生「真人质感（去油腻）」LoRA 强度；None = 不下发（不启用）。

        读动态配置 yijiantong.realism_lora_strength（提交时读取，吃 TTL 热更新）：0 / 空 / 非法 = 关闭，
        超上限钳制并告警。只在契约支持的 capability 下发——其它能力带该字段网关直接 400。
        """
        if self._CAPABILITY not in YIJIANTONG_REALISM_LORA_CAPABILITIES:
            return None
        raw = get_dynamic_config_value(self._CONFIG_PREFIX, "realism_lora_strength", default=0)
        if raw is None or str(raw).strip() == "":
            return None
        try:
            if isinstance(raw, bool):
                raise ValueError("bool 不是合法强度")
            strength = float(raw)
        except (TypeError, ValueError):
            self.logger.warning(
                f"{self._PROVIDER_LABEL}去油腻 LoRA 强度配置非法"
                f"（yijiantong.realism_lora_strength={raw!r}），按关闭处理"
            )
            return None
        if not math.isfinite(strength) or strength <= 0:
            return None
        if strength > YIJIANTONG_REALISM_LORA_STRENGTH_MAX:
            self.logger.warning(
                f"{self._PROVIDER_LABEL}去油腻 LoRA 强度 {strength} 超上限，"
                f"已钳制为 {YIJIANTONG_REALISM_LORA_STRENGTH_MAX}"
            )
            strength = float(YIJIANTONG_REALISM_LORA_STRENGTH_MAX)
        return strength

    def _apply_realism_lora(self, payload: Dict[str, Any]) -> None:
        """启用时把 LoRA 强度写进请求体（基类一处生效，四个子类的 _build_payload 零复制）。"""
        strength = self._resolve_realism_lora_strength()
        if strength is not None:
            payload[YIJIANTONG_REALISM_LORA_FIELD] = strength

    # ==================== 请求构建（基类抽象钩子） ====================

    def build_create_request(self, ai_tool) -> Dict[str, Any]:
        """
        构建提交请求参数（url / method / json / headers）

        素材解析失败、base_url 未配置、素材转公网 URL 失败时直接返回
        `{"success": False, ...}` 失败字典（submit_task 原样透传，不产生外部请求）。
        """
        extra_config = self._parse_extra_config(ai_tool)
        prepare_materials = getattr(self, "_prepare_materials", None)
        if prepare_materials is None:
            raise NotImplementedError(f"{self._PROVIDER_LABEL}驱动子类必须实现 _prepare_materials")
        prepared = prepare_materials(ai_tool, extra_config)
        if "failure" in prepared:
            return prepared["failure"]
        ctx = dict(prepared.get("context") or {})
        ctx["extra_config"] = extra_config

        # base_url 留空 → 明确报错，不静默打兜底域名
        base_error = self._base_url_error()
        if base_error:
            return base_error

        uploaded, upload_error = self._upload_materials(ctx)
        if upload_error:
            return upload_error

        payload = self._build_payload(ctx, uploaded)
        self._apply_realism_lora(payload)
        task_id = getattr(ai_tool, "id", None)
        return {
            "url": f"{self._base_url}{YIJIANTONG_TASKS_PATH}",
            "method": "POST",
            "json": payload,
            # 幂等键 = 我方任务行 id：重试不会在供应商侧重复建单/重复计费
            "headers": self._auth_headers(idempotency_key=f"zjt-{task_id}" if task_id else None),
        }

    def build_check_query(self, project_id: str) -> Dict[str, Any]:
        """构建状态查询请求参数"""
        return {
            "url": f"{self._base_url}{YIJIANTONG_TASKS_PATH}/{project_id}",
            "method": "GET",
            "json": None,
            "headers": self._auth_headers(),
        }

    # ==================== 子类钩子 ====================
    # ⚠️ 本基类**不得**定义 `_prepare_materials`：前三个能力靠多重继承复用仙宫云子类的
    # 素材钩子，本类在 MRO 中排在仙宫云子类之前，一旦在此定义存根就会遮蔽真实实现。
    # 人物替换（无仙宫云子类可复用）自行实现该钩子。

    def _build_payload(self, ctx: Dict[str, Any], uploaded: Dict[str, str]) -> Dict[str, Any]:
        """按能力组装契约请求体（见接口文档 §3/§4）；四个子类全部覆盖"""
        raise NotImplementedError(f"{self._PROVIDER_LABEL}驱动子类必须实现 _build_payload")

    # ==================== 响应校验 ====================

    def _validate_submit_response(self, result: Any) -> Tuple[bool, Optional[str]]:
        """提交响应：{"code": 0, "data": {"task_id": ...}, "msg": "", "request_id": ...}"""
        if not isinstance(result, dict):
            return False, f"响应不是字典类型，实际类型: {type(result)}"
        if result.get("code") == 0:
            data = result.get("data")
            if not isinstance(data, dict) or not data.get("task_id"):
                return False, f"code=0 但缺少 data.task_id，实际字段: {list(result.keys())}"
            return True, None
        # 非 0：带 msg 视为格式有效的业务错误（submit 内走错误分支）
        if result.get("msg"):
            return True, None
        return False, f"未知响应结构，实际字段: {list(result.keys())}"

    def _validate_status_response(self, result: Any) -> Tuple[bool, Optional[str]]:
        """查询响应：{"code": 0, "data": {"status": ...}}"""
        if not isinstance(result, dict):
            return False, f"响应不是字典类型，实际类型: {type(result)}"
        if result.get("code") == 0:
            data = result.get("data")
            if not isinstance(data, dict) or not data.get("status"):
                return False, f"code=0 但缺少 data.status，实际字段: {list(result.keys())}"
            return True, None
        if result.get("msg"):
            return True, None
        return False, f"未知响应结构，实际字段: {list(result.keys())}"

    @staticmethod
    def _extract_task_id(result: Any) -> Optional[str]:
        if isinstance(result, dict):
            data = result.get("data")
            if isinstance(data, dict) and data.get("task_id"):
                return str(data["task_id"])
        return None

    def _extract_http_error_body(self, http_error) -> Optional[dict]:
        """从 HTTPError 中提取响应体 JSON（基类 _request 在 raise_for_status 时丢弃响应体）"""
        try:
            response = getattr(http_error, "response", None)
            if response is None:
                return None
            return response.json()
        except (ValueError, AttributeError):
            return None

    def _base_url_error(self) -> Optional[Dict[str, Any]]:
        """base_url 未配置时的明确错误（不重试：重试也不会变）"""
        if self._base_url:
            return None
        self.logger.error(f"{self._PROVIDER_LABEL} base_url 未配置（yijiantong.base_url），拒绝提交")
        return {
            "success": False,
            "error": f"{self._PROVIDER_LABEL}服务地址未配置，请联系管理员",
            "error_type": "USER",
            "error_detail": "yijiantong.base_url 为空（仅配置文件/系统配置可改，后台不暴露）",
            "retry": False,
        }

    # ==================== 提交任务 ====================

    def submit_task(self, ai_tool) -> Dict[str, Any]:
        """提交任务到智剧一键通（异步 API，返回 task_id 用于轮询）"""
        task_id = getattr(ai_tool, "id", None)
        try:
            # 1. 测试模式：返回 mock，避免实际 API 调用、素材上传和费用
            if self._test_mode_enabled:
                mock_project_id = f"test-yijiantong-{self._CAPABILITY}-{task_id}"
                self.logger.info(f"[TEST MODE] 返回模拟task_id: {mock_project_id}")
                return {"success": True, "project_id": mock_project_id}

            # 2. 构建请求参数（素材解析 / base_url 校验 / 素材转公网 URL / 槽位组装）
            #    确定性 USER 错误在此直接返回，不产生任何外部请求
            request_params = self.build_create_request(ai_tool)
            if "success" in request_params and not request_params["success"]:
                return request_params

            payload = request_params.get("json") or {}
            self.logger.info(
                f"{self._PROVIDER_LABEL}提交任务: capability={self._CAPABILITY} "
                f"duration={payload.get('duration')} resolution={payload.get('resolution')} "
                f"realism_lora={payload.get(YIJIANTONG_REALISM_LORA_FIELD)}"
            )

            # 3. 发送请求
            try:
                result = self._request(
                    url=request_params["url"],
                    method=request_params["method"],
                    json=request_params["json"],
                    headers=request_params["headers"],
                    timeout=YIJIANTONG_SUBMIT_TIMEOUT_SECONDS,
                )
            except requests.exceptions.HTTPError as http_error:
                return self._handle_submit_http_error(http_error, task_id)
            except _NETWORK_ERRORS as network_error:
                # 基类 _request 会把 requests 的超时/连接异常转成**内置** TimeoutError/ConnectionError
                # （base_video_driver.py），只捕 requests.exceptions.* 永远匹配不上 → 落到外层 except
                # 变成 SYSTEM + 不重试。两类都捕，行为不变且不再漏。
                # 幂等键保证重试安全（供应商侧返回同一 task_id），故允许重试
                self.logger.warning(f"{self._PROVIDER_LABEL}提交网络异常（幂等键保证可安全重试）: {network_error}")
                return {
                    "success": False,
                    "error": "网络连接异常，请稍后重试",
                    "error_type": "USER",
                    "retry": True,
                }

            # 4. 校验响应格式
            is_valid, validation_error = self._validate_submit_response(result)
            if not is_valid:
                self._send_alert(
                    f"{self._ALERT_PREFIX}_INVALID_RESPONSE_FORMAT",
                    f"{self._PROVIDER_LABEL}提交响应格式错误: {validation_error}",
                    {"task_id": task_id, "response": result},
                )
                return {
                    "success": False,
                    "error": "服务异常，请联系技术支持",
                    "error_type": "SYSTEM",
                    "error_detail": f"API响应格式错误: {validation_error}",
                    "retry": False,
                }

            # 5. 业务错误（code != 0）
            if isinstance(result, dict) and result.get("code") != 0:
                error_msg = str(result.get("msg") or result.get("code") or "任务提交失败")
                self.logger.warning(f"{self._PROVIDER_LABEL}提交失败: {error_msg}")
                return {
                    "success": False,
                    "error": f"任务提交失败: {error_msg}",
                    "error_type": "USER",
                    "retry": False,
                }

            # 6. 提取任务 ID 并记录绝对时限锚点
            project_id = self._extract_task_id(result)
            if not project_id:
                self._send_alert(
                    f"{self._ALERT_PREFIX}_MISSING_TASK_ID",
                    f"{self._PROVIDER_LABEL}提交成功但未返回任务ID",
                    {"task_id": task_id, "response": result},
                )
                return {
                    "success": False,
                    "error": "服务异常，请联系技术支持",
                    "error_type": "SYSTEM",
                    "error_detail": "API 未返回 data.task_id",
                    "retry": False,
                }

            self._record_submit_anchor(project_id)
            return {"success": True, "project_id": project_id}

        except Exception as e:
            self.logger.error(f"{self._PROVIDER_LABEL} submit_task 异常: {e}")
            self.logger.error(traceback.format_exc())
            self._send_alert(
                f"{self._ALERT_PREFIX}_UNEXPECTED_EXCEPTION",
                f"{self._PROVIDER_LABEL} submit_task 异常: {e}",
                {"task_id": task_id, "traceback": traceback.format_exc()},
            )
            return {
                "success": False,
                "error": "服务异常，请联系技术支持",
                "error_type": "SYSTEM",
                "error_detail": str(e),
                "retry": False,
            }

    def _handle_submit_http_error(self, http_error, task_id) -> Dict[str, Any]:
        """提交阶段 HTTP 错误分类（契约 §6 错误码表）"""
        status_code = getattr(getattr(http_error, "response", None), "status_code", None)
        error_body = self._extract_http_error_body(http_error)
        error_msg = ""
        if isinstance(error_body, dict):
            error_msg = str(error_body.get("msg") or error_body.get("message") or "")

        if status_code == 429:
            # 限流：走拥堵回队（不消耗用户重试次数），不发 Sentry
            self.logger.warning(f"{self._PROVIDER_LABEL}提交限流(429): {error_msg}")
            return self._build_upstream_congested_result()

        if status_code in (400, 401, 403, 404, 409, 422):
            # 参数错误 / 鉴权失败 / 资源不存在：用户侧问题，不重试
            self.logger.warning(f"{self._PROVIDER_LABEL}提交被拒绝({status_code}): {error_msg}")
            return {
                "success": False,
                "error": f"任务提交失败: {error_msg or status_code}",
                "error_type": "USER",
                "retry": False,
            }

        if isinstance(status_code, int) and 500 <= status_code < 600:
            # 上游 5xx：临时故障，幂等键保证可安全重试
            self.logger.warning(f"{self._PROVIDER_LABEL}提交上游 {status_code}（临时故障）: {error_msg}")
            return {
                "success": False,
                "error": "上游服务暂时不可用，请稍后重试",
                "error_type": "USER",
                "retry": True,
            }

        self._send_alert(
            f"{self._ALERT_PREFIX}_SUBMIT_HTTP_ERROR",
            f"{self._PROVIDER_LABEL}提交 HTTP 错误: {http_error}",
            {"task_id": task_id, "status_code": status_code, "body": error_body},
        )
        return {
            "success": False,
            "error": "服务异常，请联系技术支持",
            "error_type": "SYSTEM",
            "error_detail": str(http_error),
            "retry": False,
        }

    # ==================== 绝对时限锚点 ====================

    @classmethod
    def _record_submit_anchor(cls, project_id: str) -> None:
        with cls._ANCHORS_LOCK:
            cls._SUBMIT_ANCHORS[project_id] = time.time()

    @classmethod
    def _task_age_exceeded(cls, project_id: str) -> bool:
        with cls._ANCHORS_LOCK:
            anchor = cls._SUBMIT_ANCHORS.get(project_id)
        if anchor is None:
            # 进程重启丢了锚点：退化为温和重试，由调度层 max_retry_count 兜底
            return False
        return (time.time() - anchor) > YIJIANTONG_TASK_MAX_AGE_SECONDS

    @classmethod
    def _drop_submit_anchor(cls, project_id: str) -> None:
        with cls._ANCHORS_LOCK:
            cls._SUBMIT_ANCHORS.pop(project_id, None)

    # ==================== 查询状态 ====================

    def check_status(self, project_id: str) -> Dict[str, Any]:
        """
        查询智剧一键通任务状态

        契约状态（data.status，大小写归一）：
            QUEUED / RUNNING → 轮询等待
            SUCCEEDED → 成功，data.video_url 为成片地址（短时效）
            FAILED / CANCELED → 失败，data.error.message 为原因
        """
        try:
            self.logger.info(f"Checking {self._PROVIDER_LABEL} task status: project_id={project_id}")

            # 测试模式：返回 mock 结果
            if self._test_mode_enabled and self._mock_video_url:
                self.logger.info(f"[TEST MODE] 返回模拟视频结果: {self._mock_video_url}")
                return {"status": "SUCCESS", "result_url": self._mock_video_url}

            # 绝对时限兜底：保证最迟 MAX_AGE 内必见终态（上游 5xx/网络抖动不误判死）
            if self._task_age_exceeded(project_id):
                self._drop_submit_anchor(project_id)
                self.logger.warning(f"{self._PROVIDER_LABEL}任务超绝对时限判失败: project_id={project_id}")
                self._send_alert(
                    f"{self._ALERT_PREFIX}_TASK_AGE_TIMEOUT",
                    f"{self._PROVIDER_LABEL}任务超过 {YIJIANTONG_TASK_MAX_AGE_SECONDS}s 未完成",
                    {"project_id": project_id},
                )
                return {
                    "status": "FAILED",
                    "error": "视频生成超时",
                    "error_type": "USER",
                }

            # base_url 被清空/未配：无法查询，保持 RUNNING（不判死，避免上游仍在跑却退款）
            if not self._base_url:
                self.logger.warning(f"{self._PROVIDER_LABEL} base_url 未配置，状态查询降级为继续等待")
                return {"status": "RUNNING", "message": "服务地址未配置，稍后将重试"}

            try:
                result = self._request(
                    **self.build_check_query(project_id),
                    timeout=YIJIANTONG_STATUS_POLL_TIMEOUT_SECONDS,
                )
            except requests.exceptions.HTTPError as http_error:
                status_code = getattr(getattr(http_error, "response", None), "status_code", None)
                if status_code == 429:
                    self.logger.warning(f"{self._PROVIDER_LABEL}状态查询限流(429)，稍后重试")
                    return {"status": "RUNNING", "message": "上游限流，稍后将重试"}
                if status_code == 404:
                    # 任务刚提交可能存在上游传播延迟，按处理中等待（绝对时限负责终态兜底）
                    self.logger.warning(f"{self._PROVIDER_LABEL}状态查询 404（可能仍在传播）: {project_id}")
                    return {"status": "RUNNING", "message": "任务查询暂不可用，稍后将重试"}
                if isinstance(status_code, int) and 500 <= status_code < 600:
                    # 上游 5xx 为临时故障：判死会误退款且上游任务可能仍在跑（持续计费）
                    self.logger.warning(f"{self._PROVIDER_LABEL}状态查询上游 {status_code}，保持轮询")
                    return {"status": "RUNNING", "message": "上游服务暂时不可用，稍后将重试"}
                self._send_alert(
                    f"{self._ALERT_PREFIX}_STATUS_HTTP_ERROR",
                    f"{self._PROVIDER_LABEL} check_status HTTP 错误: {http_error}",
                    {"project_id": project_id, "status_code": status_code},
                )
                return {
                    "status": "FAILED",
                    "error": "服务异常，请联系技术支持",
                    "error_type": "SYSTEM",
                    "error_detail": str(http_error),
                }
            except _NETWORK_ERRORS as network_error:
                # 同提交：基类已把 requests 超时/连接异常转成内置异常，必须一起捕，
                # 否则落到外层 except → 任务被误判死并退款（本应保持 RUNNING 等绝对时限兜底）
                self.logger.warning(f"{self._PROVIDER_LABEL}状态查询网络异常: {network_error}")
                return {"status": "RUNNING", "message": "网络连接异常，稍后将重试"}

            # 校验响应格式
            is_valid, validation_error = self._validate_status_response(result)
            if not is_valid:
                self._send_alert(
                    f"{self._ALERT_PREFIX}_INVALID_STATUS_RESPONSE",
                    f"{self._PROVIDER_LABEL} check_status 响应格式错误: {validation_error}",
                    {"project_id": project_id, "response": result},
                )
                return {
                    "status": "FAILED",
                    "error": "服务异常，请联系技术支持",
                    "error_type": "SYSTEM",
                    "error_detail": f"API响应格式错误: {validation_error}",
                }

            # 查询业务错误（code != 0：任务不存在/鉴权失效等，非用户输入问题）
            if isinstance(result, dict) and result.get("code") != 0:
                error_msg = str(result.get("msg") or "查询任务状态失败")
                self.logger.warning(f"{self._PROVIDER_LABEL}状态查询失败: {error_msg}")
                return {
                    "status": "FAILED",
                    "error": f"查询任务状态失败: {error_msg}",
                    "error_type": "SYSTEM",
                }

            data = result.get("data") if isinstance(result, dict) else {}
            raw_status = str(data.get("status", ""))
            status_upper = raw_status.upper()
            self.logger.info(f"{self._PROVIDER_LABEL}任务状态: {raw_status}")

            if status_upper in _SUCCESS_STATES:
                result_url = str(data.get("video_url") or "").strip()
                if not result_url:
                    self._send_alert(
                        f"{self._ALERT_PREFIX}_NO_OUTPUT_VIDEO",
                        f"{self._PROVIDER_LABEL}任务成功但缺少成片地址",
                        {"project_id": project_id, "response": result},
                    )
                    return {
                        "status": "FAILED",
                        "error": "任务成功但未返回视频地址",
                        "error_type": "SYSTEM",
                    }
                self._drop_submit_anchor(project_id)
                # ⚠️ 成片 URL 短时效：SUCCESS 后由 download_queue 立即下载转存
                return {"status": "SUCCESS", "result_url": result_url}

            if status_upper in _FAILURE_STATES:
                self._drop_submit_anchor(project_id)
                error_obj = data.get("error") if isinstance(data.get("error"), dict) else {}
                fail_reason = str(error_obj.get("message") or data.get("message") or data.get("msg") or "任务失败")
                # 容错：过滤掉误填为 URL 的失败原因
                if fail_reason.startswith(("http://", "https://")):
                    fail_reason = "任务失败"
                return {"status": "FAILED", "error": fail_reason, "error_type": "USER"}

            if status_upper in _RUNNING_STATES:
                return {"status": "RUNNING", "message": "任务处理中..."}

            # 未知状态：不判死，继续轮询（绝对时限兜底终态）
            self.logger.warning(f"{self._PROVIDER_LABEL}返回未知状态 {raw_status}，继续等待")
            return {"status": "RUNNING", "message": f"任务状态: {raw_status}"}

        except Exception as e:
            self.logger.error(f"{self._PROVIDER_LABEL} check_status 未预期异常: {e}")
            self.logger.error(traceback.format_exc())
            self._send_alert(
                f"{self._ALERT_PREFIX}_UNEXPECTED_EXCEPTION",
                f"{self._PROVIDER_LABEL} check_status 异常: {e}",
                {"project_id": project_id, "traceback": traceback.format_exc()},
            )
            return {
                "status": "FAILED",
                "error": "服务异常，请联系技术支持",
                "error_type": "SYSTEM",
                "error_detail": f"未预期异常: {e}",
            }


class MinimaxH3ReferenceYijiantongV1Driver(
    MinimaxH3YijiantongBaseDriver, MinimaxH3ReferenceXiangongyunV1Driver
):
    """
    MiniMax H3 参考生视频（智剧一键通，任务类型 37）

    素材逻辑 100% 复用仙宫云 ref2v 子类（≤9 参考图 + ≤3 参考音频、无对白跳过音频、
    提示词优先 pipeline 优化结果、无参考视频槽），仅传输层换成智剧一键通 REST。
    """

    _CAPABILITY = "reference_to_video"

    def __init__(self):
        MinimaxH3YijiantongBaseDriver.__init__(
            self,
            driver_name=DriverImplementation.MINIMAX_H3_REFERENCE_YIJIANTONG_V1,
            driver_type=TaskTypeId.MINIMAX_H3_REFERENCE_TO_VIDEO,
        )

    def validate_input_compatibility(self, ai_tool) -> Tuple[bool, Optional[str]]:
        """契约不收参考视频：带视频的任务不能落到本实现方。

        仙宫云 ref2v 模板 2026-12-04 起加了 3 个参考视频槽，所以它的钩子恒返回 True；
        但本实现方的 payload 不带视频字段、网关也会 400 拒带视频的请求 → 落到这里只会
        「静默丢视频」或「明确失败」，都该提前判不兼容，让自动选择/重试链换一家。

        ⚠️ 只能定义在子类：基类在 MRO 中排在仙宫云子类之前，在基类定义会遮蔽仙宫云钩子。
        """
        ok, reason = super().validate_input_compatibility(ai_tool)
        if not ok:
            return False, reason
        if self._split_reference_paths(self.get_video_path(ai_tool)):
            return False, "智剧一键通不接收参考视频（契约只有参考图/音频槽）"
        return True, None

    def _build_payload(self, ctx: Dict[str, Any], uploaded: Dict[str, str]) -> Dict[str, Any]:
        extra_config = ctx.get("extra_config") or {}
        ratio = ctx.get("ratio") or "9:16"
        width, height = self._resolve_dimensions(extra_config, ratio)

        payload: Dict[str, Any] = {
            "capability": self._CAPABILITY,
            "prompt": ctx.get("prompt_text") or "",
            "duration": ctx.get("duration"),
            "resolution": self._resolve_resolution_tier(extra_config),
            "width": int(width),
            "height": int(height),
        }

        image_count = min(len(ctx.get("image_paths") or []), YIJIANTONG_MAX_REFERENCE_IMAGES)
        for idx in range(image_count):
            url = uploaded.get(f"image_{idx}")
            if url:
                payload[f"ref_image_{idx}"] = url

        audio_count = min(len(ctx.get("audio_paths") or []), YIJIANTONG_MAX_REFERENCE_AUDIOS)
        for idx in range(audio_count):
            url = uploaded.get(f"audio_{idx}")
            if url:
                payload[f"ref_audio_{idx}"] = url

        return payload


class MinimaxH3I2vYijiantongV1Driver(
    MinimaxH3YijiantongBaseDriver, MinimaxH3I2vXiangongyunV1Driver
):
    """
    MiniMax H3 首尾帧图生视频（智剧一键通，任务类型 34）

    素材逻辑 100% 复用仙宫云 FL2VA 子类（首帧必填、尾帧可选、多余参考图告警丢弃），
    仅传输层换成智剧一键通 REST。
    """

    _CAPABILITY = "first_last_frame"

    def __init__(self):
        MinimaxH3YijiantongBaseDriver.__init__(
            self,
            driver_name=DriverImplementation.MINIMAX_H3_I2V_YIJIANTONG_V1,
            driver_type=TaskTypeId.MINIMAX_H3_IMAGE_TO_VIDEO,
        )

    def validate_input_compatibility(self, ai_tool) -> Tuple[bool, Optional[str]]:
        """契约只有首帧/尾帧槽：带参考视频的任务判不兼容（否则视频被静默丢弃）。

        先走仙宫云钩子（首帧必填），再叠加视频检查；原因同 ref2v 子类。
        """
        ok, reason = super().validate_input_compatibility(ai_tool)
        if not ok:
            return False, reason
        if self._split_reference_paths(self.get_video_path(ai_tool)):
            return False, "智剧一键通首尾帧能力不接收参考视频"
        return True, None

    def _build_payload(self, ctx: Dict[str, Any], uploaded: Dict[str, str]) -> Dict[str, Any]:
        extra_config = ctx.get("extra_config") or {}
        ratio = ctx.get("ratio") or "9:16"
        width, height = self._resolve_dimensions(extra_config, ratio)

        payload: Dict[str, Any] = {
            "capability": self._CAPABILITY,
            "prompt": ctx.get("prompt_text") or "",
            "duration": ctx.get("duration"),
            "resolution": self._resolve_resolution_tier(extra_config),
            "width": int(width),
            "height": int(height),
            "first_frame": uploaded.get("image_0"),
        }
        # 尾帧可选：仙宫云 context 用空串占位，未上传则不带该字段
        last_frame = uploaded.get("image_1")
        if last_frame:
            payload["last_frame"] = last_frame
        return payload


class MinimaxH3KeyframeRefYijiantongV1Driver(
    MinimaxH3YijiantongBaseDriver, MinimaxH3KeyframeRefXiangongyunV1Driver
):
    """
    MiniMax H3 首帧参考混合生视频（智剧一键通，挂类型 37 参考生组）

    素材逻辑 100% 复用仙宫云 kfref 子类：6 图槽（P1 精确起始关键帧 / P6 精确结束
    关键帧 / P2-P5 参考）+ 2 音频槽，按提示词 `<Audio N>` 声明数截断音频。
    槽位语义按位置透传（picture_1..6），空槽不下发。
    """

    _CAPABILITY = "keyframe_reference"

    def __init__(self):
        MinimaxH3YijiantongBaseDriver.__init__(
            self,
            driver_name=DriverImplementation.MINIMAX_H3_KEYFRAME_REF_YIJIANTONG_V1,
            driver_type=TaskTypeId.MINIMAX_H3_REFERENCE_TO_VIDEO,
        )

    def _build_payload(self, ctx: Dict[str, Any], uploaded: Dict[str, str]) -> Dict[str, Any]:
        extra_config = ctx.get("extra_config") or {}
        ratio = ctx.get("ratio") or "9:16"
        width, height = self._resolve_dimensions(extra_config, ratio)

        payload: Dict[str, Any] = {
            "capability": self._CAPABILITY,
            "prompt": ctx.get("prompt_text") or "",
            "duration": ctx.get("duration"),
            "resolution": self._resolve_resolution_tier(extra_config),
            "width": int(width),
            "height": int(height),
        }

        # 图片槽按位置透传（picture_1 = P1 起始关键帧，picture_6 = P6 结束关键帧）
        picture_count = min(len(ctx.get("image_paths") or []), YIJIANTONG_MAX_KEYFRAME_REF_PICTURES)
        for idx in range(picture_count):
            url = uploaded.get(f"image_{idx}")
            if url:
                payload[f"picture_{idx + 1}"] = url

        audio_count = min(len(ctx.get("audio_paths") or []), YIJIANTONG_MAX_KEYFRAME_REF_AUDIOS)
        for idx in range(audio_count):
            url = uploaded.get(f"audio_{idx}")
            if url:
                payload[f"audio_{idx + 1}"] = url

        return payload


class MinimaxH3CharReplaceYijiantongV1Driver(MinimaxH3YijiantongBaseDriver):
    """
    MiniMax H3 视频人物替换（智剧一键通，任务类型 54）

    用参考图里的角色替换引导视频中的角色：动作、位置、节奏、镜头与原声全部跟随
    参考视频，只换被点名主体的身份（服装/配饰同样跟随参考图）。槽位口径与
    AutoDL.Art 工作流 minimax_h3_zm_titim 一致（无自托管模板可复用，故独立实现）：

    - ref_video（必填）：参考视频公网 URL（成片时长=duration，截取视频前 N 秒）
    - ref_image_0（必填）~ ref_image_8：最多 9 张角色参考图
    - prompt（选填）：指定谁换谁/保留什么/替换后走向（上游内置替换提示词）
    - video_subject_to_replace（选填）：检测主体类型，必须英文，默认 person
    - duration：5-25 整数；resolution：仅 768p竖 / 768p横（跟随参考视频方向，
      端点 ffprobe 探测后写入 extra_config.char_replace_resolution）
    """

    _CAPABILITY = "character_replace"
    MIN_DURATION_SECONDS = VIDEO_CHAR_REPLACE_MIN_DURATION_SECONDS
    MAX_DURATION_SECONDS = VIDEO_CHAR_REPLACE_MAX_DURATION_SECONDS

    def __init__(self):
        MinimaxH3YijiantongBaseDriver.__init__(
            self,
            driver_name=DriverImplementation.MINIMAX_H3_CHAR_REPLACE_YIJIANTONG_V1,
            driver_type=TaskTypeId.VIDEO_CHARACTER_REPLACE,
        )

    def validate_input_compatibility(self, ai_tool) -> Tuple[bool, Optional[str]]:
        """参考视频与角色图都必填：无视频/无参考图任务切到本实现必然 USER 失败，提前判不兼容"""
        raw_video = self.get_video_path(ai_tool)
        if not raw_video or not str(raw_video).strip():
            return False, "人物替换需要参考视频，当前任务无视频输入"
        if not self.get_reference_images(ai_tool):
            return False, "人物替换需要至少 1 张角色参考图"
        return True, None

    def _build_resolution_value(self, extra_config: Dict[str, Any]) -> str:
        """人物替换分辨率：端点 ffprobe 探测参考视频方向后写入 extra_config，此处原样透传"""
        resolution = extra_config.get(YIJIANTONG_CHAR_REPLACE_RESOLUTION_EXTRA_KEY)
        if resolution in YIJIANTONG_CHAR_REPLACE_RESOLUTION_VALUES:
            return resolution
        if resolution:
            self.logger.warning(
                f"{self._PROVIDER_LABEL}人物替换收到未知 resolution {resolution}，"
                f"回落 {YIJIANTONG_CHAR_REPLACE_RESOLUTION_DEFAULT}"
            )
        return YIJIANTONG_CHAR_REPLACE_RESOLUTION_DEFAULT

    def _prepare_materials(self, ai_tool, extra_config: Dict[str, Any]) -> Dict[str, Any]:
        raw_video = self.get_video_path(ai_tool)
        if not raw_video or not str(raw_video).strip():
            return {
                "failure": {
                    "success": False,
                    "error": "视频人物替换需要上传参考视频",
                    "error_type": "USER",
                    "retry": False,
                }
            }

        images: List[str] = self.get_reference_images(ai_tool)
        if not images:
            return {
                "failure": {
                    "success": False,
                    "error": "视频人物替换需要至少 1 张角色参考图",
                    "error_type": "USER",
                    "retry": False,
                }
            }
        if len(images) > YIJIANTONG_MAX_REFERENCE_IMAGES:
            self.logger.warning(
                f"{self._PROVIDER_LABEL}人物替换最多支持{YIJIANTONG_MAX_REFERENCE_IMAGES}张参考图，已忽略多余的图"
            )
            images = images[:YIJIANTONG_MAX_REFERENCE_IMAGES]

        # 提示词：上游已内置替换提示词，用户 prompt 仅作增量描述，不走 H3 提示词优化 pipeline
        prompt_text = (ai_tool.prompt or "").strip()[:YIJIANTONG_CHAR_REPLACE_PROMPT_MAX_CHARS]

        return {
            "context": {
                "prompt_text": prompt_text,
                "duration": self._clamp_duration(ai_tool),
                "resolution_value": self._build_resolution_value(extra_config),
                "image_paths": list(images),
                "audio_paths": [],
                "video_path": str(raw_video).strip(),
            }
        }

    def _build_payload(self, ctx: Dict[str, Any], uploaded: Dict[str, str]) -> Dict[str, Any]:
        extra_config = ctx.get("extra_config") or {}
        payload: Dict[str, Any] = {
            "capability": self._CAPABILITY,
            "prompt": ctx.get("prompt_text") or "",
            "duration": ctx.get("duration"),
            "resolution": ctx.get("resolution_value") or YIJIANTONG_CHAR_REPLACE_RESOLUTION_DEFAULT,
            "ref_video": uploaded.get("video"),
        }

        image_count = min(len(ctx.get("image_paths") or []), YIJIANTONG_MAX_REFERENCE_IMAGES)
        for idx in range(image_count):
            url = uploaded.get(f"image_{idx}")
            if url:
                payload[f"ref_image_{idx}"] = url

        # 检测主体类型（选填，必须英文）：extra_config.params.subject 透传，空则不上传（上游默认 person）
        params = extra_config.get("params") if isinstance(extra_config.get("params"), dict) else {}
        subject = str(params.get("subject") or "").strip()
        if subject:
            payload["video_subject_to_replace"] = subject

        return payload
