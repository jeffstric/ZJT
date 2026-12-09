"""
自托管 ComfyUI 驱动通用机制基类（provider 中立）

四个实现方一组（参考生 ref2v / 图生 i2v / 首帧参考混合 kfref / 数字人 dh），
仙宫云 / 优云智算（Compshare）/ AutoDL Pro 各一组，共用一套实例池提交-轮询-
转存机制：差异只在「素材解析」「图模板打补丁」（子类钩子）与 provider 归属
（provider 层类属性，见 *_comfy_base_driver.py 三个薄覆盖层）。

  1. 实例保障：通用池 acquire 原子预留并自动开机；提交绑定立即持久化，轮询始终使用原实例
  2. 素材上传：POST {comfyui_base}/upload/image（multipart，本地/局域网/公网 URL 均支持）
  3. 任务提交：POST {comfyui_base}/prompt（原生 API 格式图打补丁）→ prompt_id
  4. 状态轮询：queue/history 双查判死（GET /history/{prompt_id} 主查，无条目再查 /queue，
     两处均无 = ComfyUI 服务重启过、任务必丢；见 _handle_missing）
  5. 成片转存：GET /view 下载 mp4（优先 -audio.mp4 音轨版）→ 七牛 CDN → result_url
     （必须先转存：实例空闲 10 分钟自动关机后 ComfyUI 地址即失效）

子类需要实现：
  - _prepare_materials(ai_tool, extra_config)：素材校验与上下文产出（在 acquire 之前
    执行，确定性 USER 错误不触发无意义开机）
  - _build_submission_graph(ctx)：上传完成后按模板打补丁产出提交图

provider 泛化：实例管理器经 _get_instance_manager() 类方法读取（provider 层必须
覆盖，经各自模块符号读取保持单测 patch 生效），其余归属信息（provider 名/配置
前缀/文案/告警前缀/上传文件名前缀）均为 provider 层类属性。

注：单测通过 patch 模块符号注入 mock——机制协作者（requests/httpx/_send_alert/
upload_media_to_cdn_sync/get_dynamic_config_value 等）patch 本模块
（self_hosted_comfy_base_driver），provider 实例管理器 patch 各 provider 模块
（如 xiangongyun_comfy_base_driver.xiangongyun_instance_manager）。
"""
import asyncio
import json
import os
import tempfile
import threading
import time
import traceback
import uuid as uuid_module
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import httpx
import requests

from config.config_util import get_config, get_dynamic_config_value
from config.constant import (
    LEGACY_RESOLUTION_EXTRA_CONFIG_KEY,
    VIDEO_RESOLUTION_EXTRA_CONFIG_KEY,
    XGY_DEAD_CONFIRM_ROUNDS,
    XGY_HISTORY_POLL_TIMEOUT_SECONDS,
    XGY_QUEUE_POLL_TIMEOUT_SECONDS,
    XGY_RESULT_DOWNLOAD_TIMEOUT_SECONDS,
    XGY_SUBMIT_TIMEOUT_SECONDS,
    XGY_TASK_MAX_AGE_SECONDS,
    XGY_UPLOAD_MAX_ATTEMPTS,
    XGY_UPLOAD_RETRY_DELAY_SECONDS,
)
from config.unified_config import DriverImplementation, VideoResolution
from model.ai_tools import AIToolsModel
from utils.image_upload_utils import upload_media_to_cdn_sync
from utils.sentry_util import AlertLevel, SentryUtil

from .base_video_driver import BaseVideoDriver
from .comfyui_instance_pool import InstancePoolBusyError, InstancePoolDeadError

# 模板目录（task/visual_drivers/templates/，与镜像内环境配套）
_TEMPLATE_DIR = Path(__file__).parent / "templates"

# 平台分辨率标准值 → 仙宫云画质段（0.41MP / 0.90MP 两档）
RESOLUTION_TIER_MAP = {
    VideoResolution.P480: '480p',
    VideoResolution.P720: '720p',
}

# 竖/横/(1:1) 判定（口径同 AutoDL 驱动：非原生比例按方向就近归并）
PORTRAIT_RATIOS = {'9:16', '3:4', '2:3'}
LANDSCAPE_RATIOS = {'16:9', '4:3', '3:2', '21:9'}
SQUARE_RATIOS = {'1:1'}

# 分辨率 → 宽高（32 的倍数；24G 显存实测 640×1152@124帧 峰值 23.8G 压线，
# 刻意不用 768×1376（1.06MP 必 OOM），720P 档给 704×1280（0.90MP））
RESOLUTION_DIMENSIONS = {
    '480p': {'portrait': (480, 864), 'landscape': (864, 480), 'square': (640, 640)},
    '720p': {'portrait': (704, 1280), 'landscape': (1280, 704), 'square': (960, 960)},
}
DEFAULT_RESOLUTION_TIER = '720p'


def _send_alert(alert_type: str, message: str, context: Optional[Dict[str, Any]] = None) -> None:
    SentryUtil.send_alert(alert_type=alert_type, message=message, level=AlertLevel.ERROR, context=context)


class SelfHostedComfyBaseDriver(BaseVideoDriver):
    """自托管 ComfyUI 驱动机制基类（提交/轮询/转存机制，素材与图构建由子类定义）。

    provider 中立：不得引用任何具体平台（仙宫云/优云智算/AutoDL Pro）的模块符号；
    provider 归属由 *_comfy_base_driver.py 薄覆盖层提供。
    """

    # 模板文件名（templates/ 下）；None 表示子类完全自定义 _build_submission_graph
    _TEMPLATE_FILENAME: Optional[str] = None
    # ComfyUI 客户端标识（provider 层覆盖以便日志区分实现方）
    _comfyui_client_id = "zjt-self-hosted-driver"

    # 时长安全区间（24G 显存约束，见各实现方 ImplementationConfig.supported_durations）
    DEFAULT_DURATION_SECONDS = 5
    MIN_DURATION_SECONDS = 4
    MAX_DURATION_SECONDS = 10

    # 模板图中媒体槽位的节点 id（通用打补丁逻辑用；None/空 = 子类不走通用槽位补丁）
    _TEMPLATE_IMAGE_SLOTS: Tuple[str, ...] = ()
    _TEMPLATE_AUDIO_SLOTS: Tuple[str, ...] = ()
    _TEMPLATE_VIDEO_SLOTS: Tuple[str, ...] = ()
    # 超出模板槽位时动态追加的 LoadImage/LoadAudio/VHS_LoadVideo 节点 id 基数
    _EXTRA_IMAGE_NODE_BASE_ID = 9000
    _EXTRA_AUDIO_NODE_BASE_ID = 9100
    _EXTRA_VIDEO_NODE_BASE_ID = 9200
    # 媒体槽位在主节点 inputs 上的引用键前缀
    _IMAGE_REF_KEY_FMT = "ref_images.ref_image_{index}"
    _AUDIO_REF_KEY_FMT = "ref_audios.ref_audio_{index}"
    _VIDEO_REF_KEY_FMT = "ref_videos.ref_video_{index}"
    # 动态追加 VHS_LoadVideo 节点的默认 inputs（与模板视频槽保持一致；
    # format='None' 不做 format 特定处理，帧率由 force_rate 统一到 24）
    _EXTRA_VIDEO_NODE_INPUTS: Dict[str, Any] = {
        "video": "",
        "force_rate": 24,
        "custom_width": 0,
        "custom_height": 0,
        "frame_load_cap": 0,
        "skip_first_frames": 0,
        "select_every_nth": 1,
        "format": "None",
    }

    # ==== provider 归属（provider 层必须覆盖这组类属性）====
    _PROVIDER: Optional[str] = None            # 持久化绑定/恢复校验的 provider 名
    _CONFIG_PREFIX: Optional[str] = None       # 动态配置前缀
    _PROVIDER_LABEL: Optional[str] = None      # 日志/错误文案中的平台名
    _ALERT_PREFIX: Optional[str] = None        # Sentry 告警类型前缀
    _UPLOAD_NAME_PREFIX: Optional[str] = None  # 实例内上传文件名前缀（仅日志/排查用）

    @classmethod
    def _get_instance_manager(cls):
        """池管理器单例。provider 层必须覆盖：经类方法读 provider 模块符号而非
        类属性绑定，保持单测 patch 各 provider 模块的 manager 符号生效。"""
        raise NotImplementedError(
            "SelfHostedComfyBaseDriver 子类必须实现 _get_instance_manager（provider 层）"
        )

    # ==== 轮询判死观测状态（类级共享）====
    # 调度器每轮新建驱动实例，跨轮计数必须挂在类上；进程重启丢观测 →
    # 退化为温和重试，由全局 max_retry_count 兜底，可接受。
    # ComfyUI 的 queue/history 均为内存态且出队+写历史同锁原子（execution.py
    # PromptQueue.task_done），因此「两处均无该 prompt_id」= 服务重启过、任务必丢。
    _OBSERVATIONS_LOCK = threading.Lock()
    _MISSING_OBSERVATIONS: Dict[str, int] = {}    # prompt_id → 连续 queue+history 均无轮数
    _UNREACHABLE_OBSERVATIONS: Dict[str, int] = {}  # prompt_id → 连续网关5xx/实例非running轮数
    _SUBMIT_ANCHORS: Dict[str, float] = {}        # prompt_id → 提交成功时间戳（绝对时限锚点）

    def __init__(self, driver_name: str, driver_type: str):
        super().__init__(driver_name=driver_name, driver_type=driver_type)
        self._config = get_config()
        self._api_key = get_dynamic_config_value(self._CONFIG_PREFIX, "api_key", default="")
        configured_members = self._get_instance_manager().pool_members()
        primary_uuid = (get_dynamic_config_value(self._CONFIG_PREFIX, "instance_uuid", default="") or "").strip()
        self._instance_uuid = primary_uuid or (configured_members[0].instance_id if configured_members else "")
        self._timeout = get_dynamic_config_value("timeout", "request_timeout", default=30)
        self._task_key = None
        self._bound_instance_id = None
        self._binding_error = None

        self._test_mode_enabled = get_dynamic_config_value("test_mode", "enabled", default=False)
        self._mock_video_url = get_dynamic_config_value("test_mode", "mock_videos", default={}).get("image_to_video")

        self._validate_required({
            **self._provider_credentials(),
            f"{self._PROVIDER_LABEL}实例 UUID（主实例或 pool.N）": self._instance_uuid,
        })

    def _provider_credentials(self) -> Dict[str, str]:
        """provider 必需凭据校验表 {展示名: 配置值}。

        默认按「单个 API Token（{prefix}.api_key）」校验（仙宫云/AutoDL Pro 适用）；
        凭据形态不同的 provider（如优云智算 AccessKey ID + Secret）覆盖本方法。
        """
        return {f"{self._PROVIDER_LABEL} API Token": self._api_key}

    # ==================== 报警 / 通用辅助 ====================

    def _send_alert(self, alert_type: str, message: str, context: Optional[Dict[str, Any]] = None) -> None:
        _send_alert(alert_type, message, context)

    def _parse_extra_config(self, ai_tool) -> Dict[str, Any]:
        """解析 extra_config JSON"""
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
        """解析参考媒体路径（ai_tools 落库格式为逗号分隔 URL 字符串）。"""
        if not raw:
            return []
        if isinstance(raw, list):
            return [str(item).strip() for item in raw if str(item).strip()]
        return [item.strip() for item in str(raw).split(",") if item.strip()]

    def _clamp_duration(self, ai_tool) -> int:
        """时长钳制到安全区间（默认 4-10 秒，24G 显存约束；子类可覆盖）"""
        try:
            duration = int(ai_tool.duration or self.DEFAULT_DURATION_SECONDS)
        except (TypeError, ValueError):
            duration = self.DEFAULT_DURATION_SECONDS
        return max(self.MIN_DURATION_SECONDS, min(self.MAX_DURATION_SECONDS, duration))

    def _resolve_dimensions(self, extra_config: Dict[str, Any], ratio: str) -> Tuple[int, int]:
        """平台分辨率 + 比例 → (width, height)；非原生比例按方向就近归并"""
        resolution = (
            extra_config.get(VIDEO_RESOLUTION_EXTRA_CONFIG_KEY)
            or extra_config.get(LEGACY_RESOLUTION_EXTRA_CONFIG_KEY)
        )
        tier = RESOLUTION_TIER_MAP.get(resolution)
        if not tier:
            if resolution:
                self.logger.warning(f"{self._PROVIDER_LABEL}驱动收到未知分辨率 {resolution}，回落 {DEFAULT_RESOLUTION_TIER}")
            tier = DEFAULT_RESOLUTION_TIER
        if ratio in SQUARE_RATIOS:
            direction = 'square'
        elif ratio in LANDSCAPE_RATIOS:
            direction = 'landscape'
        else:
            # 竖屏（含 9:16/3:4/2:3 及缺省）
            direction = 'portrait'
        if ratio not in ('9:16', '16:9', '1:1'):
            self.logger.warning(
                f"{self._PROVIDER_LABEL}工作流无 {ratio} 原生档位，已按方向归并为 {direction}（成片比例将与所选不一致）"
            )
        return RESOLUTION_DIMENSIONS[tier][direction]

    # ==================== 子类钩子 ====================

    def _prepare_materials(self, ai_tool, extra_config: Dict[str, Any]) -> Dict[str, Any]:
        """
        素材校验与提交上下文产出（acquire 之前执行）。

        返回 {"context": {...}} 或 {"failure": {success: False, ...}}：
        context 至少含 prompt_text / image_paths / audio_paths（空串 "" 槽位
        表示该槽不启用，通用打补丁逻辑会移除节点与引用，不触发上传）。
        """
        raise NotImplementedError(f"{self._PROVIDER_LABEL}驱动子类必须实现 _prepare_materials")

    def _build_submission_graph(self, ctx: Dict[str, Any]) -> Dict[str, Any]:
        """上传完成后按模板打补丁产出提交图；ctx["uploaded"] 为槽位 key → 实例文件名。"""
        raise NotImplementedError(f"{self._PROVIDER_LABEL}驱动子类必须实现 _build_submission_graph")

    def _material_uploads(self, ctx: Dict[str, Any]) -> list:
        """把 context 中的媒体路径展开为上传计划（key/path/base_name/description）。"""
        task_id = ctx.get("task_id")
        uploads = []
        for idx, path in enumerate(ctx.get("image_paths") or []):
            if not path:
                continue  # 空槽位：不上传，由图构建移除节点与引用
            uploads.append({
                "key": f"image_{idx}",
                "path": path,
                "base_name": f"{self._UPLOAD_NAME_PREFIX}_ref_{task_id}_{idx}",
                "description": f"参考图{idx + 1}",
            })
        for idx, path in enumerate(ctx.get("audio_paths") or []):
            if not path:
                continue
            uploads.append({
                "key": f"audio_{idx}",
                "path": path,
                "base_name": f"{self._UPLOAD_NAME_PREFIX}_audio_{task_id}_{idx}",
                "description": f"参考音频{idx + 1}",
            })
        for idx, path in enumerate(ctx.get("video_paths") or []):
            if not path:
                continue
            uploads.append({
                "key": f"video_{idx}",
                "path": path,
                "base_name": f"{self._UPLOAD_NAME_PREFIX}_video_{task_id}_{idx}",
                "description": f"参考视频{idx + 1}",
            })
        return uploads

    # ==================== 基类模板方法桩 ====================
    # 本基类不走 BaseVideoDriver 的 build_create_request/build_check_query 两步模板
    # （提交直连 ComfyUI 原生 API、成片在 check_status 内先转存 CDN），
    # 仅保留桩满足 ABC 契约；真实流程见 async submit_task / check_status。

    def build_create_request(self, ai_tool) -> Dict[str, Any]:
        raise NotImplementedError(f"{self._PROVIDER_LABEL}驱动不走基类请求模板，提交逻辑在 submit_task 内")

    def build_check_query(self, project_id: str) -> Dict[str, Any]:
        raise NotImplementedError(f"{self._PROVIDER_LABEL}驱动不走基类查询模板，轮询逻辑在 check_status 内")

    # ==================== 提交 ====================

    async def submit_task(self, ai_tool) -> Dict[str, Any]:
        """提交到池内实例；明确未受理的实例故障最多换机一次。"""
        task_id = getattr(ai_tool, "id", None)
        tracked_instance = None
        submitted = False
        manager = self._get_instance_manager()
        try:
            if self._test_mode_enabled:
                mock_project_id = f"test-{self._PROVIDER}-{ai_tool.id}"
                self.logger.info(f"[TEST MODE] 返回模拟prompt_id: {mock_project_id}")
                return {"success": True, "project_id": mock_project_id}

            # 用户输入先校验，避免无参考图等确定性错误触发无意义开机。
            extra_config = self._parse_extra_config(ai_tool)
            prepared = self._prepare_materials(ai_tool, extra_config)
            if not prepared.get("context"):
                return prepared.get("failure") or {
                    "success": False,
                    "error": "任务素材校验失败",
                    "error_type": "USER",
                    "retry": False,
                }
            ctx = {**prepared["context"], "task_id": task_id, "extra_config": extra_config}

            excluded = set()
            pool_size = len(manager.pool_members())
            for attempt in range(2):
                try:
                    # acquire 内部已有平台/ComfyUI 超时；外层 wait_for 只会造成后台预留泄漏。
                    instance_id, comfyui_base = await asyncio.to_thread(
                        manager.acquire_instance,
                        task_id,
                        tuple(excluded),
                        on_reserved=lambda reserved_id: self._persist_instance_binding(
                            ai_tool, extra_config, reserved_id
                        ),
                    )
                except (requests.RequestException, RuntimeError) as exc:
                    if isinstance(exc, InstancePoolDeadError):
                        # 实例在平台侧已不存在：重试永远不会成功，直接落终态失败
                        # （调度器按 retry=False 走 _handle_task_failure 退款）。
                        self._send_alert(
                            f"{self._ALERT_PREFIX}_INSTANCE_GONE",
                            f"{self._PROVIDER_LABEL}实例在平台侧已不存在，任务终止: "
                            f"task_id={task_id}, error={exc}",
                            {"task_id": task_id},
                        )
                        return {
                            "success": False,
                            "error": "生成实例已被平台释放，请联系管理员处理",
                            "error_type": "SYSTEM",
                            "error_detail": str(exc),
                            "retry": False,
                        }
                    if isinstance(exc, InstancePoolBusyError):
                        return {
                            "success": False,
                            "error": f"{self._PROVIDER_LABEL}实例池当前已满，任务将延迟重试",
                            "error_type": "SYSTEM",
                            "error_detail": str(exc),
                            "retry": True,
                            "retry_reason": "UPSTREAM_CONGESTED",
                        }
                    failed_id = getattr(exc, "instance_id", None)
                    if failed_id:
                        excluded.add(failed_id)
                    if attempt == 0 and pool_size > 1 and failed_id:
                        continue
                    raise

                tracked_instance = instance_id
                self._task_key = task_id
                self._bound_instance_id = instance_id
                result = await self._submit_to_single_instance(
                    ai_tool=ai_tool,
                    comfyui_base=comfyui_base,
                    ctx=ctx,
                )
                instance_fault = bool(result.pop("_instance_fault", False))
                if instance_fault:
                    manager.report_instance_failure(
                        instance_id, str(result.get("error_detail") or result.get("error") or "")
                    )
                if not result.get("success"):
                    if instance_fault and attempt == 0 and pool_size > 1:
                        manager.release_instance(task_id, instance_id)
                        tracked_instance = None
                        excluded.add(instance_id)
                        continue
                    return result

                manager.report_instance_success(instance_id)
                submitted = True
                # 绝对时限锚点：check_status 据此兜底判「生成超时」（防未知失败模式无限 RUNNING）
                self._record_submit_anchor(str(result["project_id"]))
                self.logger.info(
                    f"{self._PROVIDER_LABEL}任务提交成功: task_id={task_id}, instance={instance_id}, "
                    f"prompt_id={result['project_id']}"
                )
                return {
                    **result,
                    "instance_binding": {
                        "provider": self._PROVIDER,
                        "instance_id": instance_id,
                    },
                }

            raise RuntimeError(f"{self._PROVIDER_LABEL}实例池提交失败：已达到最大换机次数")

        except RuntimeError as exc:
            self._send_alert(
                f"{self._ALERT_PREFIX}_SUBMIT_RUNTIME_ERROR",
                f"{self._PROVIDER_LABEL}提交失败: {exc}", {"task_id": task_id},
            )
            return {
                "success": False,
                "error": "视频生成服务暂不可用（实例启动失败），请稍后重试",
                "error_type": "SYSTEM",
                "error_detail": str(exc),
                "retry": True,
            }
        except Exception as exc:
            self.logger.error(f"{self._PROVIDER_LABEL}提交异常: {traceback.format_exc()}")
            self._send_alert(
                f"{self._ALERT_PREFIX}_SUBMIT_UNEXPECTED_ERROR",
                f"{self._PROVIDER_LABEL}提交未预期异常: {exc}", {"task_id": task_id},
            )
            return {
                "success": False,
                "error": "服务异常，请联系技术支持",
                "error_type": "SYSTEM",
                "error_detail": str(exc),
                "retry": False,
            }
        finally:
            if tracked_instance is not None and not submitted:
                manager.release_instance(task_id, tracked_instance)

    def _persist_instance_binding(self, ai_tool, extra_config: dict, instance_id: str) -> None:
        """在池锁内同步落库；后续提交成功 CAS 再用同值写 project_id。"""
        merged = dict(extra_config)
        merged["comfyui_instance"] = {
            "provider": self._PROVIDER,
            "instance_id": instance_id,
        }
        serialized = json.dumps(merged, ensure_ascii=False)
        AIToolsModel.update_only_fields(ai_tool.id, extra_config=serialized)
        ai_tool.extra_config = serialized

    async def _submit_to_single_instance(
        self, ai_tool, comfyui_base: str, ctx: Dict[str, Any],
    ) -> Dict[str, Any]:
        """在一次 acquire 预留内上传全部素材并提交；私有 _instance_fault 不传出驱动。"""
        task_id = ctx.get("task_id")
        async with httpx.AsyncClient(timeout=XGY_SUBMIT_TIMEOUT_SECONDS) as client:
            # 提交前模型预检：实例刚起、/system_stats 已 200 但模型目录可能为空
            # （跨区实例的 autodl-fs 无数据、镜像里烙了填充标记跳过下载）。不做预检会在
            # /prompt 阶段拿到 400 value_not_in_list，按「提交结果不确定」终态失败。
            model_error = await self._preflight_instance_models(client, comfyui_base)
            if model_error:
                self._send_alert(
                    f"{self._ALERT_PREFIX}_INSTANCE_MODELS_MISSING",
                    f"{self._PROVIDER_LABEL}实例缺少模型，拒绝提交: {model_error}",
                    {"task_id": task_id, "instance_base": comfyui_base},
                )
                return {
                    "success": False, "error": "生成实例缺少模型文件",
                    "error_type": "SYSTEM",
                    "error_detail": f"{model_error}（请在实例内运行 /root/autodl_fill_models.sh "
                                    f"完成模型填充，或改派同区已填充实例）",
                    "retry": False, "_instance_fault": True,
                }

            uploaded: Dict[str, str] = {}
            for item in self._material_uploads(ctx):
                name, err, error_kind = await self._upload_media_to_comfyui(
                    client, comfyui_base, item["path"], item["base_name"], item["description"]
                )
                if err:
                    return self._submit_upload_error(err, error_kind)
                uploaded[item["key"]] = name

            graph = self._build_submission_graph({**ctx, "uploaded": uploaded})
            try:
                submit_resp = await asyncio.wait_for(
                    client.post(
                        f"{comfyui_base}/prompt",
                        json={"prompt": graph, "client_id": self._comfyui_client_id},
                    ),
                    timeout=XGY_SUBMIT_TIMEOUT_SECONDS,
                )
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                # 建连失败说明请求未进入 ComfyUI，可安全换机。
                return {
                    "success": False, "error": "视频生成服务连接失败",
                    "error_type": "SYSTEM", "error_detail": str(exc),
                    "retry": False, "_instance_fault": True,
                }
            except (asyncio.TimeoutError, httpx.HTTPError) as exc:
                # 读写超时/中断时上游可能已受理，驱动与外层供应商均禁止重试。
                return {
                    "success": False,
                    "error": "视频生成服务提交结果未知，请按原任务核查",
                    "error_type": "SYSTEM", "error_detail": str(exc), "retry": False,
                    "submission_uncertain": True,
                }

            if submit_resp.status_code != 200:
                body = (submit_resp.text or "")[:300]
                self._send_alert(
                    f"{self._ALERT_PREFIX}_SUBMIT_HTTP_ERROR",
                    f"ComfyUI /prompt HTTP {submit_resp.status_code}: {body}", {"task_id": task_id},
                )
                # 已收到 HTTP 响应也不能证明未入队（可能代理转发后 502），禁止盲目换机。
                return {
                    "success": False,
                    "error": "视频生成服务提交异常，请按原任务核查",
                    "error_type": "SYSTEM",
                    "error_detail": f"HTTP {submit_resp.status_code}: {body}",
                    "retry": False,
                    "submission_uncertain": True,
                }
            try:
                result = submit_resp.json()
            except ValueError as exc:
                return {
                    "success": False,
                    "error": "视频生成服务提交结果未知，请按原任务核查",
                    "error_type": "SYSTEM", "error_detail": str(exc), "retry": False,
                    "submission_uncertain": True,
                }

        is_valid, error_msg = self._validate_submit_response(result)
        if not is_valid:
            self._send_alert(
                f"{self._ALERT_PREFIX}_SUBMIT_INVALID_RESPONSE",
                f"ComfyUI /prompt 响应格式异常: {error_msg}",
                {"task_id": task_id, "response": result},
            )
            return {
                "success": False,
                "error": "视频生成服务响应异常，请稍后重试",
                "error_type": "SYSTEM", "error_detail": error_msg, "retry": False,
                # 只有明确节点/参数拒绝才允许外层切换实现方。
                "submission_uncertain": not isinstance(result, dict) or not (
                    result.get("node_errors") or result.get("error")
                ),
            }
        return {"success": True, "project_id": str(result.get("prompt_id"))}

    @staticmethod
    def _submit_upload_error(error: str, error_kind: str) -> Dict[str, Any]:
        if error_kind == "INSTANCE":
            return {
                "success": False, "error": "素材上传到生成实例失败",
                "error_type": "SYSTEM", "error_detail": error,
                "retry": False, "_instance_fault": True,
            }
        return {"success": False, "error": error, "error_type": "USER", "retry": False}

    # ==================== 状态轮询 ====================

    def _apply_instance_binding(self, task_key, project_id: str, binding) -> None:
        """调度器轮询前注入持久化绑定；不修改通用 BaseVideoDriver 签名。"""
        self._task_key = task_key
        self._binding_error = None
        self._bound_instance_id = None
        if not binding:
            return
        if not isinstance(binding, dict) or binding.get("provider") != self._PROVIDER:
            self._binding_error = "ComfyUI 实例绑定 provider 与当前驱动不匹配"
            return
        instance_id = str(binding.get("instance_id") or "").strip()
        if not instance_id:
            self._binding_error = "ComfyUI 实例绑定缺少 instance_id"
            return
        self._bound_instance_id = instance_id
        self._get_instance_manager().restore_task_binding(task_key, instance_id)

    def _resolve_status_binding(self, project_id: str) -> tuple[Any, str]:
        if self._binding_error:
            raise RuntimeError(self._binding_error)
        manager = self._get_instance_manager()
        task_key = self._task_key if self._task_key is not None else project_id
        instance_id = self._bound_instance_id or manager.task_binding(task_key)
        members = manager.pool_members()
        if not instance_id and len(members) == 1:
            # 池化前的单实例在途任务没有 comfyui_instance，兼容回退成员 0。
            instance_id = members[0].instance_id
        if not instance_id:
            raise RuntimeError("多实例任务缺少持久化实例绑定，不能盲目切换实例轮询")
        if instance_id not in {member.instance_id for member in members}:
            raise RuntimeError(f"任务绑定实例已摘池: {instance_id}")
        self._task_key = task_key
        self._bound_instance_id = instance_id
        manager.restore_task_binding(task_key, instance_id)
        return task_key, instance_id

    def check_status(self, project_id: str) -> Dict[str, Any]:
        """始终轮询提交时的同一实例；queue+history 双查判死，轮询期绝不盲目拉起实例。"""
        task_key = self._task_key if self._task_key is not None else project_id
        instance_id = self._bound_instance_id
        manager = self._get_instance_manager()
        try:
            task_key, instance_id = self._resolve_status_binding(project_id)

            # 绝对时限兜底：任何未预见失败模式最迟 MAX_AGE 内落终态，智剧通必见失败
            if self._task_age_exceeded(project_id):
                self._send_alert(
                    f"{self._ALERT_PREFIX}_TASK_AGE_TIMEOUT",
                    f"{self._PROVIDER_LABEL}任务超绝对时限判失败: prompt_id={project_id}, "
                    f"limit={XGY_TASK_MAX_AGE_SECONDS}s",
                    {"prompt_id": project_id, "instance_id": instance_id},
                )
                manager.release_instance(task_key, instance_id)
                self._clear_task_state(project_id)
                return self._task_lost_failure("视频生成超时，请重新发起")

            try:
                comfyui_base = manager.comfyui_base_url(instance_id)
            except (requests.RequestException, RuntimeError) as exc:
                # 地址解析失败（平台侧实例关机后公网域名可能为空/查询失败）：
                # 走「不可达」判定而非直接判失败——由实例状态探测确认关机/释放。
                self.logger.warning(
                    f"{self._PROVIDER_LABEL}实例地址解析失败: instance={instance_id}, {exc}"
                )
                return self._handle_unreachable(task_key, instance_id, project_id, "network")
            history, failure_kind = self._probe_history(comfyui_base, project_id)
            if history is None:
                return self._handle_unreachable(task_key, instance_id, project_id, failure_kind)

            entry = history.get(project_id) if isinstance(history, dict) else None
            if not isinstance(entry, dict):
                # history 只收终态；无条目时用 /queue 区分「在跑」与「已丢」
                in_queue = self._probe_in_queue(comfyui_base, project_id)
                if in_queue:
                    self._reset_observations(project_id)
                    return {"status": "RUNNING"}
                if in_queue is None:
                    return {"status": "RUNNING", "message": "实例短暂不可达，下一轮重试"}
                return self._handle_missing(task_key, instance_id, project_id)

            self._reset_observations(project_id)

            status_info = entry.get("status") or {}
            status_str = str(status_info.get("status_str") or "").lower()
            completed = bool(status_info.get("completed"))
            if status_str == "error":
                detail = self._extract_execution_errors(entry)
                self.logger.warning(f"{self._PROVIDER_LABEL}任务执行失败: prompt_id={project_id}, {detail}")
                manager.release_instance(task_key, instance_id)
                self._clear_task_state(project_id)
                return {
                    "status": "FAILED",
                    "error": f"ComfyUI 工作流执行失败: {detail}",
                    "error_type": "SYSTEM", "error_detail": detail,
                }
            if not completed:
                return {"status": "RUNNING"}

            chosen = self._pick_output_video(entry.get("outputs") or {})
            if not chosen:
                self._send_alert(
                    f"{self._ALERT_PREFIX}_NO_OUTPUT_VIDEO",
                    f"ComfyUI 输出中未找到 mp4 产物: prompt_id={project_id}",
                    {"outputs_keys": list((entry.get("outputs") or {}).keys())},
                )
                manager.release_instance(task_key, instance_id)
                self._clear_task_state(project_id)
                return {
                    "status": "FAILED", "error": "工作流执行完成但未找到视频输出",
                    "error_type": "SYSTEM",
                }

            filename, subfolder = chosen
            mp4_bytes = self._download_output(comfyui_base, filename, subfolder)
            cdn_url = self._upload_result_to_cdn(mp4_bytes, project_id)
            manager.release_instance(task_key, instance_id)
            self._clear_task_state(project_id)
            self.logger.info(
                f"{self._PROVIDER_LABEL}任务成功并已转存: prompt_id={project_id}, instance={instance_id}, "
                f"file={filename}, cdn={cdn_url}"
            )
            return {"status": "SUCCESS", "result_url": cdn_url}

        except Exception as exc:
            if instance_id:
                manager.release_instance(task_key, instance_id)
            self._clear_task_state(project_id)
            self._send_alert(
                f"{self._ALERT_PREFIX}_CHECK_STATUS_ERROR",
                f"{self._PROVIDER_LABEL}状态轮询异常: prompt_id={project_id}, {exc}",
            )
            return {
                "status": "FAILED",
                "error": "视频生成结果处理异常，请联系技术支持",
                "error_type": "SYSTEM", "error_detail": str(exc),
                # prompt 已提交后，下载/转存抖动属于结果不确定，禁止跨供应商重试。
                "result_uncertain": bool(instance_id),
            }

    # ==== 轮询判死：观测辅助 ====

    @classmethod
    def _bump_observation(cls, table: Dict[str, int], prompt_id: str) -> int:
        with cls._OBSERVATIONS_LOCK:
            table[prompt_id] = table.get(prompt_id, 0) + 1
            return table[prompt_id]

    @classmethod
    def _reset_observations(cls, prompt_id: str) -> None:
        """任务被确认「仍在跑/已入 history」时清空判死计数。"""
        with cls._OBSERVATIONS_LOCK:
            cls._MISSING_OBSERVATIONS.pop(prompt_id, None)
            cls._UNREACHABLE_OBSERVATIONS.pop(prompt_id, None)

    @classmethod
    def _clear_task_state(cls, prompt_id: str) -> None:
        """任务落终态后清观测与锚点，防类级 dict 无界增长。"""
        with cls._OBSERVATIONS_LOCK:
            cls._MISSING_OBSERVATIONS.pop(prompt_id, None)
            cls._UNREACHABLE_OBSERVATIONS.pop(prompt_id, None)
            cls._SUBMIT_ANCHORS.pop(prompt_id, None)

    @classmethod
    def _record_submit_anchor(cls, prompt_id: str) -> None:
        with cls._OBSERVATIONS_LOCK:
            if len(cls._SUBMIT_ANCHORS) > 1024:
                # 兜底：取消/异常任务可能不经终态清理；全清只丢旧锚点（在途任务会重新记录），安全
                cls._SUBMIT_ANCHORS.clear()
            cls._SUBMIT_ANCHORS[prompt_id] = time.time()
            cls._MISSING_OBSERVATIONS.pop(prompt_id, None)
            cls._UNREACHABLE_OBSERVATIONS.pop(prompt_id, None)

    @classmethod
    def _task_age_exceeded(cls, prompt_id: str) -> bool:
        with cls._OBSERVATIONS_LOCK:
            anchor = cls._SUBMIT_ANCHORS.get(prompt_id)
        return bool(anchor) and (time.time() - anchor) > XGY_TASK_MAX_AGE_SECONDS

    @staticmethod
    def _task_lost_failure(message: str) -> Dict[str, Any]:
        # 任务已确认丢失（非「结果不确定」）：不挡外层换实现方重试，帮用户更快拿到成片
        return {"status": "FAILED", "error": message, "error_type": "SYSTEM", "error_detail": message}

    # ==== 轮询判死：探测与分支处理 ====

    def _probe_history(
        self, comfyui_base: str, project_id: str
    ) -> Tuple[Optional[dict], Optional[str]]:
        """GET /history/{prompt_id}；返回 (payload, failure_kind)。

        failure_kind 仅在请求失败时非空：
          - "gateway_5xx"：网关 502/503/504，后端 8188 无进程监听 = ComfyUI 进程死亡信号
          - "service_down"：HTTP 404——活着的 ComfyUI 对 /history/{id} 永远返回 200（未知 id
            返回 {}），404 只可能来自平台代理「后端没监听」：实例关机或 ComfyUI 进程死亡。
            2026-12-01 实测 AutoDL Pro 关机后公网 6006 域名返回 404（不是 5xx），旧实现把它
            归为 network → 不查实例状态 → 任务一直 RUNNING 空转直到 30 轮重试/绝对时限。
          - "network"：超时/建连失败等瞬时网络抖动（不能单次据此判死）
        """
        url = f"{comfyui_base}/history/{project_id}"
        try:
            resp = requests.get(url, timeout=XGY_HISTORY_POLL_TIMEOUT_SECONDS)
            resp.raise_for_status()
            return resp.json(), None
        except requests.HTTPError as exc:
            status_code = getattr(getattr(exc, "response", None), "status_code", None)
            if status_code in (502, 503, 504):
                return None, "gateway_5xx"
            if status_code == 404:
                return None, "service_down"
            return None, "network"
        except (requests.RequestException, ValueError):
            return None, "network"

    def _probe_in_queue(self, comfyui_base: str, project_id: str) -> Optional[bool]:
        """GET /queue；prompt_id 是否在执行/排队中。请求失败返回 None（未知，不判死）。"""
        try:
            resp = requests.get(f"{comfyui_base}/queue", timeout=XGY_QUEUE_POLL_TIMEOUT_SECONDS)
            resp.raise_for_status()
            payload = resp.json()
        except (requests.RequestException, ValueError):
            return None
        for key in ("queue_running", "queue_pending"):
            items = payload.get(key) if isinstance(payload, dict) else None
            for item in items or []:
                # ComfyUI 队列项为序列化 tuple，item[1] 是 prompt_id（execution.py PromptQueue）
                if isinstance(item, (list, tuple)) and len(item) >= 2 and str(item[1]) == project_id:
                    return True
        return False

    def _handle_unreachable(
        self, task_key, instance_id: str, project_id: str, failure_kind: Optional[str]
    ) -> Dict[str, Any]:
        """history 请求失败：区分「实例已关机/释放」「ComfyUI 进程死亡」「瞬时网络抖动」。

        判死分层（2026-12-01 修复「关机后在途任务空转到 30 轮重试」）：
        - gateway_5xx / service_down（404）：首轮容忍、第二轮起同时探测实例平台状态——
          非 running → 判「实例已关机」；running → 判「ComfyUI 进程死亡」。
        - network（超时/建连失败）：连续 XGY_DEAD_CONFIRM_ROUNDS 轮后补一次平台状态探测
          （部分平台关机后代理直接断连/给非 5xx，单看 HTTP 码分不出来），非 running 同样
          判关机；running 则继续等待，不把瞬时网络抖动误判成服务死亡。

        轮询期绝不调 ensure_instance_running：实例 running 时 120s 就绪死等纯白等
        （ComfyUI 死了不会自愈）；实例关机时在途任务必丢，拉起也救不回、白烧开机费。
        """
        rounds = self._bump_observation(self._UNREACHABLE_OBSERVATIONS, project_id)
        if failure_kind == "network" and rounds < XGY_DEAD_CONFIRM_ROUNDS:
            return {"status": "RUNNING", "message": "实例短暂不可达，下一轮重试"}

        try:
            instance_status = self._get_instance_manager().query_instance_status(instance_id)
        except InstancePoolDeadError as exc:
            # 实例在平台侧已被释放：在途任务必丢，继续轮询没有意义，立即判失败。
            self._send_alert(
                f"{self._ALERT_PREFIX}_INSTANCE_GONE",
                f"{self._PROVIDER_LABEL}实例在平台侧已不存在，在途任务中断: instance={instance_id}",
                {"prompt_id": project_id, "instance_id": instance_id},
            )
            self._get_instance_manager().release_instance(task_key, instance_id)
            self._clear_task_state(project_id)
            return self._task_lost_failure("生成实例已被平台释放，任务已中断，请重新发起")
        except (requests.RequestException, RuntimeError) as exc:
            self.logger.warning(f"{self._PROVIDER_LABEL}实例状态查询失败: instance={instance_id}, {exc}")
            return {"status": "RUNNING", "message": "实例状态查询失败，下一轮重试"}

        if str(instance_status or "").lower() != "running":
            if rounds < XGY_DEAD_CONFIRM_ROUNDS:
                return {"status": "RUNNING", "message": "实例非运行状态，等待下一轮确认"}
            self._send_alert(
                f"{self._ALERT_PREFIX}_INSTANCE_STOPPED",
                f"{self._PROVIDER_LABEL}实例非运行状态，在途任务中断: instance={instance_id}, "
                f"status={instance_status}",
                {"prompt_id": project_id, "instance_id": instance_id,
                 "status": str(instance_status)},
            )
            self._get_instance_manager().release_instance(task_key, instance_id)
            self._clear_task_state(project_id)
            return self._task_lost_failure("生成实例已关机，任务已中断，请重新发起")

        if failure_kind == "network":
            # 实例 running 但网络连续不可达：继续等待，不判 ComfyUI 死亡
            return {"status": "RUNNING", "message": "实例网络不可达，下一轮重试"}
        if rounds < XGY_DEAD_CONFIRM_ROUNDS:
            return {"status": "RUNNING", "message": "实例短暂不可达，下一轮重试"}
        # 实例 running 但网关 5xx/404 = ComfyUI 进程死亡（平台不会自愈拉起），结果不可恢复
        self._send_alert(
            f"{self._ALERT_PREFIX}_COMFYUI_DEAD",
            f"{self._PROVIDER_LABEL}实例 ComfyUI 服务死亡（实例 running、请求不可达: "
            f"{failure_kind}）: instance={instance_id}",
            {"prompt_id": project_id, "instance_id": instance_id,
             "failure_kind": failure_kind},
        )
        self._get_instance_manager().release_instance(task_key, instance_id)
        self._clear_task_state(project_id)
        return self._task_lost_failure("生成服务异常退出，任务已中断，请重新发起")

    def _handle_missing(self, task_key, instance_id: str, project_id: str) -> Dict[str, Any]:
        """queue 与 history 均无该 prompt_id：ComfyUI 重启清空内存态队列/历史，任务必丢。

        连续 XGY_DEAD_CONFIRM_ROUNDS 轮确认后判 FAILED；首轮容忍出队→写 history 的
        毫秒级窗口与请求抖动（task_done 同锁原子，正常任务不可能连续两轮双缺失）。
        """
        rounds = self._bump_observation(self._MISSING_OBSERVATIONS, project_id)
        if rounds < XGY_DEAD_CONFIRM_ROUNDS:
            return {"status": "RUNNING", "message": "任务状态确认中（生成服务可能已重启）"}
        self._send_alert(
            f"{self._ALERT_PREFIX}_TASK_LOST_AFTER_RESTART",
            f"{self._PROVIDER_LABEL} queue/history 均无此任务（ComfyUI 服务重启，在途任务丢失）: "
            f"prompt_id={project_id}",
            {"prompt_id": project_id, "instance_id": instance_id},
        )
        self._get_instance_manager().release_instance(task_key, instance_id)
        self._clear_task_state(project_id)
        return self._task_lost_failure("生成服务重启，任务已中断，请重新发起")

    @staticmethod
    def _extract_execution_errors(entry: dict) -> str:
        """从 history 条目提取执行错误摘要（status.messages + node errors）"""
        fragments = []
        for msg in (entry.get("status") or {}).get("messages") or []:
            if isinstance(msg, list) and len(msg) >= 2 and str(msg[0]).lower() == "execution_error":
                fragments.append(str(msg[1]))
        node_errors = entry.get("node_errors") or {}
        if node_errors:
            fragments.append(f"node_errors={json.dumps(node_errors, ensure_ascii=False)[:300]}")
        return "; ".join(fragments)[:500] or "未知执行错误"

    @staticmethod
    def _pick_output_video(outputs: dict) -> Optional[Tuple[str, str]]:
        """
        从 ComfyUI outputs 中挑选视频产物（VHS_VideoCombine 输出 gifs 列表）

        有音轨时 VHS 同时输出 base.mp4 与 -audio.mp4 两份，优先取 -audio 版。
        """
        candidates = []
        for node_output in outputs.values():
            if not isinstance(node_output, dict):
                continue
            for item in node_output.get("gifs") or []:
                if not isinstance(item, dict):
                    continue
                filename = str(item.get("filename") or "")
                if filename.lower().endswith(".mp4"):
                    candidates.append((filename, str(item.get("subfolder") or "")))
        for filename, subfolder in candidates:
            if filename.lower().endswith("-audio.mp4"):
                return filename, subfolder
        return candidates[0] if candidates else None

    def _download_output(self, comfyui_base: str, filename: str, subfolder: str) -> bytes:
        """GET /view 下载成片字节流"""
        params = {"filename": filename, "subfolder": subfolder, "type": "output"}
        resp = requests.get(
            f"{comfyui_base}/view", params=params, timeout=XGY_RESULT_DOWNLOAD_TIMEOUT_SECONDS
        )
        resp.raise_for_status()
        if not resp.content:
            raise RuntimeError(f"成片下载内容为空: {filename}")
        return resp.content

    def _upload_result_to_cdn(self, mp4_bytes: bytes, project_id: str) -> str:
        """成片落临时文件后转七牛 CDN（实例空闲关机前必须完成转存）"""
        tmp_path = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=f"xgy_{project_id[:8]}_", suffix=".mp4")
            with os.fdopen(fd, "wb") as tmp_file:
                tmp_file.write(mp4_bytes)
            success, url, error = upload_media_to_cdn_sync(tmp_path, self._config)
            if not success or not url:
                raise RuntimeError(f"成片转存 CDN 失败: {error}")
            return url
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    self.logger.warning(f"临时成片文件清理失败: {tmp_path}")

    # ==================== 素材上传 ====================

    async def _upload_media_to_comfyui(
        self, client: "httpx.AsyncClient", comfyui_base: str, media_path: str,
        base_name: str, description: str,
    ) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        """返回 (文件名, 错误, 类别)；类别为 USER 或 INSTANCE，决定是否可换机。"""
        tmp_path = None
        phase = "USER"
        try:
            lower = str(media_path).lower()
            if lower.startswith("http://") or lower.startswith("https://"):
                ext = os.path.splitext(str(media_path).split("?")[0])[1] or ""
                fd, tmp_path = tempfile.mkstemp(prefix="xgy_src_", suffix=ext or ".bin")
                async with client.stream("GET", str(media_path)) as resp:
                    if resp.status_code != 200:
                        return None, f"{description}下载失败: HTTP {resp.status_code}", "USER"
                    with os.fdopen(fd, "wb") as tmp_file:
                        fd = None
                        async for chunk in resp.aiter_bytes():
                            tmp_file.write(chunk)
                source = tmp_path
            else:
                source = str(media_path)
                if not os.path.exists(source):
                    return None, f"{description}文件不存在: {media_path}", "USER"

            ext = os.path.splitext(source)[1] or ".bin"
            # 文件名只生成一次：重试复用同名 + overwrite=true，实例 input 目录不产生孤儿文件
            upload_name = f"{base_name}_{uuid_module.uuid4().hex[:8]}{ext}"
            phase = "INSTANCE"
            last_error = ""
            for attempt in range(1, XGY_UPLOAD_MAX_ATTEMPTS + 1):
                retryable = False
                try:
                    with open(source, "rb") as media_file:
                        files = {"image": (upload_name, media_file, "application/octet-stream")}
                        resp = await client.post(
                            f"{comfyui_base}/upload/image",
                            files=files,
                            data={"overwrite": "true", "type": "input"},
                        )
                except (httpx.HTTPError, OSError) as exc:
                    # AutoDL/优云智算公网代理上传大文件偶发中途断连；httpx 超时/断连异常
                    # 的 str 常为空，必须带类名否则日志只剩「上传实例异常: 」
                    last_error = f"{type(exc).__name__}: {exc}"
                    retryable = True
                else:
                    if resp.status_code == 200:
                        try:
                            payload = resp.json()
                        except ValueError as exc:
                            # 200 但响应体被截断（连接中途重置）：重试幂等
                            last_error = f"响应解析失败({type(exc).__name__})"
                            retryable = True
                        else:
                            uploaded_name = payload.get("name") or upload_name
                            subfolder = str(payload.get("subfolder") or "")
                            return (
                                f"{subfolder}/{uploaded_name}" if subfolder else uploaded_name
                            ), None, None
                    else:
                        last_error = f"HTTP {resp.status_code} {(resp.text or '')[:120]}"
                        # 网关/限流/无后端(404：AutoDL 代理在实例关机或后端未挂载时返回)可重试；
                        # 其余 4xx 属参数类错误，重试无意义
                        retryable = resp.status_code in (404, 429, 502, 503, 504)
                if retryable and attempt < XGY_UPLOAD_MAX_ATTEMPTS:
                    self.logger.warning(
                        f"{description}上传实例失败（第 {attempt}/{XGY_UPLOAD_MAX_ATTEMPTS} 次，"
                        f"{last_error}），{XGY_UPLOAD_RETRY_DELAY_SECONDS * attempt}s 后重试"
                    )
                    await asyncio.sleep(XGY_UPLOAD_RETRY_DELAY_SECONDS * attempt)
                    continue
                break
            return None, f"{description}上传实例失败: {last_error}", "INSTANCE"
        except (httpx.HTTPError, OSError, ValueError) as exc:
            prefix = "上传实例异常" if phase == "INSTANCE" else "读取/下载异常"
            return None, f"{description}{prefix}({type(exc).__name__}: {exc})", phase
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    self.logger.warning(f"临时素材文件清理失败: {tmp_path}")

    async def _preflight_instance_models(
        self, client: "httpx.AsyncClient", comfyui_base: str,
    ) -> Optional[str]:
        """提交前模型预检：实例是否至少挂着真实模型文件（查 ComfyUI /object_info/VAELoader）。

        背景（2026-12-01 任务 577）：跨区新实例的 autodl-fs 为空，但镜像里烙了填充完成
        标记 → 启动脚本跳过下载、ComfyUI 空模型起来了；提交时 /prompt 才返回
        ``400 value_not_in_list: vae_name ... not in ['pixel_space']``，任务按「提交结果
        不确定」终态失败（全额扣费后再退款）。VAELoader 内置的 ``pixel_space`` 是伪 VAE，
        列表只剩它即说明实例上一个模型都没有。

        返回错误描述或 None；探测失败（网络/接口变更）一律放行——预检只为提前暴露
        「实例没模型」，不得因探测本身失败误杀正常提交。
        """
        try:
            resp = await client.get(f"{comfyui_base}/object_info/VAELoader")
        except (httpx.HTTPError, RuntimeError):
            return None
        if getattr(resp, "status_code", None) != 200:
            return None
        try:
            info = resp.json()
            names = info["VAELoader"]["input"]["required"]["vae_name"][0]
        except (ValueError, KeyError, TypeError, IndexError):
            return None
        if not isinstance(names, list):
            return None
        if any(str(name) and str(name) != "pixel_space" for name in names):
            return None
        return "实例 VAE 模型列表为空（仅 pixel_space），ComfyUI 未挂载任何模型文件"

    # ==================== 工作流图构建 ====================

    def _load_template(self) -> Dict[str, Any]:
        """加载并缓存子类指定的 API 图模板"""
        if not self._TEMPLATE_FILENAME:
            raise RuntimeError(f"{type(self).__name__} 未声明 _TEMPLATE_FILENAME")
        template_path = _TEMPLATE_DIR / self._TEMPLATE_FILENAME
        with open(template_path, "r", encoding="utf-8") as template_file:
            return json.load(template_file)

    def _patch_media_slots(
        self, graph: Dict[str, Any], main_inputs: Dict[str, Any],
        image_names: list, audio_names: list, video_names: Optional[list] = None,
    ) -> None:
        """
        通用媒体槽位补丁（MiniMaxH3ReferenceToVideo 主节点系工作流共用）：

        - 图片：模板槽按序填充；空槽（路径为 "" 或槽位超出实际数量）连节点带引用
          一并移除；超出模板槽位时动态追加 LoadImage 节点（id 9000+）
        - 音频：同理（超出模板槽位动态追加 LoadAudio 节点，id 9100+）
        - 视频：同理（超出模板槽位动态追加 VHS_LoadVideo 节点，id 9200+）；
          video_names=None（未适配视频的旧子类）时跳过视频分支，行为不变
        """
        if self._TEMPLATE_IMAGE_SLOTS:
            if len(image_names) > len(self._TEMPLATE_IMAGE_SLOTS):
                for idx in range(len(self._TEMPLATE_IMAGE_SLOTS), len(image_names)):
                    extra_node_id = str(self._EXTRA_IMAGE_NODE_BASE_ID + idx)
                    graph[extra_node_id] = {
                        "class_type": "LoadImage",
                        "inputs": {"image": image_names[idx]},
                        "_meta": {"title": f"{self._PROVIDER_LABEL}参考图{idx + 1}"},
                    }
                    main_inputs[self._IMAGE_REF_KEY_FMT.format(index=idx)] = [extra_node_id, 0]
            for idx, slot in enumerate(self._TEMPLATE_IMAGE_SLOTS):
                key = self._IMAGE_REF_KEY_FMT.format(index=idx)
                if idx < len(image_names) and image_names[idx]:
                    graph[slot]["inputs"]["image"] = image_names[idx]
                else:
                    # 空槽：移除 LoadImage 节点 + 主节点上的引用（避免悬空引用导致执行图报错）
                    graph.pop(slot, None)
                    main_inputs.pop(key, None)

        if self._TEMPLATE_AUDIO_SLOTS:
            for idx, slot in enumerate(self._TEMPLATE_AUDIO_SLOTS):
                key = self._AUDIO_REF_KEY_FMT.format(index=idx)
                if idx < len(audio_names) and audio_names[idx]:
                    graph[slot]["inputs"]["audio"] = audio_names[idx]
                else:
                    graph.pop(slot, None)
                    main_inputs.pop(key, None)
            if len(audio_names) > len(self._TEMPLATE_AUDIO_SLOTS):
                for idx in range(len(self._TEMPLATE_AUDIO_SLOTS), len(audio_names)):
                    if not audio_names[idx]:
                        continue
                    extra_node_id = str(self._EXTRA_AUDIO_NODE_BASE_ID + idx)
                    graph[extra_node_id] = {
                        "class_type": "LoadAudio",
                        "inputs": {"audio": audio_names[idx]},
                        "_meta": {"title": f"{self._PROVIDER_LABEL}参考音频{idx + 1}"},
                    }
                    main_inputs[self._AUDIO_REF_KEY_FMT.format(index=idx)] = [extra_node_id, 0]

        if video_names is None or not self._TEMPLATE_VIDEO_SLOTS:
            return
        if len(video_names) > len(self._TEMPLATE_VIDEO_SLOTS):
            for idx in range(len(self._TEMPLATE_VIDEO_SLOTS), len(video_names)):
                if not video_names[idx]:
                    continue
                extra_node_id = str(self._EXTRA_VIDEO_NODE_BASE_ID + idx)
                extra_inputs = dict(self._EXTRA_VIDEO_NODE_INPUTS)
                extra_inputs["video"] = video_names[idx]
                graph[extra_node_id] = {
                    "class_type": "VHS_LoadVideo",
                    "inputs": extra_inputs,
                    "_meta": {"title": f"{self._PROVIDER_LABEL}参考视频{idx + 1}"},
                }
                main_inputs[self._VIDEO_REF_KEY_FMT.format(index=idx)] = [extra_node_id, 0]
        for idx, slot in enumerate(self._TEMPLATE_VIDEO_SLOTS):
            key = self._VIDEO_REF_KEY_FMT.format(index=idx)
            if idx < len(video_names) and video_names[idx]:
                graph[slot]["inputs"]["video"] = video_names[idx]
            else:
                # 空槽：移除 VHS_LoadVideo 节点 + 主节点上的引用（避免悬空引用/空文件执行报错）
                graph.pop(slot, None)
                main_inputs.pop(key, None)

    # ==================== 响应校验 ====================

    def _validate_submit_response(self, result: Any) -> tuple[bool, Optional[str]]:
        """校验 /prompt 响应：成功结构 {"prompt_id": ..., "number": ..., "node_errors": {}}"""
        if not isinstance(result, dict):
            return False, f"响应不是字典类型，实际类型: {type(result)}"
        if not result.get("prompt_id"):
            node_errors = result.get("node_errors")
            if node_errors:
                return False, f"提交被节点校验拒绝: {json.dumps(node_errors, ensure_ascii=False)[:300]}"
            if isinstance(result.get("error"), dict):
                return False, f"提交报错: {json.dumps(result['error'], ensure_ascii=False)[:300]}"
            return False, f"缺少 prompt_id，实际字段: {list(result.keys())}"
        return True, None

    def _validate_status_response(self, result: Any) -> tuple[bool, Optional[str]]:
        """校验 /history 响应：dict（键为 prompt_id，可为空 dict 表示尚未入历史）"""
        if not isinstance(result, dict):
            return False, f"响应不是字典类型，实际类型: {type(result)}"
        return True, None
