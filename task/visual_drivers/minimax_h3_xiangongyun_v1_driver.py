"""
MiniMax H3 仙宫云自托管 ComfyUI 参考生视频驱动

与 AutoDL.Art 包装 API 不同，本驱动直接对接仙宫云实例池中的原生 ComfyUI
（镜像 fec1c28f-8408-4a4e-bf2a-b943d581a1e6：ComfyUI 0.43.2 + H3 全套模型 +
KJNodes/rgthree/VideoHelperSuite，2026-11-12 实测 124帧/640×1152 全片 313.55s）：

  1. 实例保障：通用池 acquire 原子预留并自动开机；提交绑定立即持久化，轮询始终使用原实例
  2. 素材上传：POST {comfyui_base}/upload/image（multipart，本地/局域网/公网 URL 均支持）
  3. 任务提交：POST {comfyui_base}/prompt（原生 27 节点 ref2v 图打补丁）→ prompt_id
  4. 状态轮询：GET {comfyui_base}/history/{prompt_id}
  5. 成片转存：GET /view 下载 mp4（优先 -audio.mp4 音轨版）→ 七牛 CDN → result_url
     （必须先转存：实例空闲 10 分钟自动关机后 ComfyUI 地址即失效）

实测口径（2026-11-12 v2 复测，temp/xgy_v2_audio.mp4）：
  - 首帧锁定：ref_image_0 + prompt "<Picture 1> is the EXACT starting key frame"
    → 第 0 帧与输入图几乎像素级一致
  - 音色参考：ref_audio 必须真人语音，正弦波等无效参考会导致音频分支空输出
  - 无字幕：prompt 尾部加 "Strictly no subtitles..." 可压制字幕烧录
"""
import asyncio
import copy
import json
import os
import re
import tempfile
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
    XGY_HISTORY_POLL_TIMEOUT_SECONDS,
    XGY_RESULT_DOWNLOAD_TIMEOUT_SECONDS,
    XGY_SUBMIT_TIMEOUT_SECONDS,
)
from config.unified_config import DriverImplementation, TaskTypeId, VideoResolution
from model.ai_tools import AIToolsModel
from task.pipeline_drivers.h3_prompt_optimize_util import (
    has_quoted_dialogue,
    h3_slot_source_prompt,
)
from utils.image_upload_utils import upload_media_to_cdn_sync
from utils.sentry_util import AlertLevel, SentryUtil

from .base_video_driver import BaseVideoDriver, ImageMode
from .comfyui_instance_pool import InstancePoolBusyError
from .xiangongyun_instance_manager import xiangongyun_instance_manager

# ===== 工作流图模板（task/visual_drivers/templates/，与镜像内环境配套，勿单独改图） =====
_TEMPLATE_PATH = Path(__file__).parent / "templates" / "minimax_h3_xiangongyun_ref2v_api.json"
_TEMPLATE_CACHE: Optional[dict] = None

# ComfyUI /prompt 客户端标识（仅用于日志与队列归属，无鉴权语义）
_COMFYUI_CLIENT_ID = "zjt-xiangongyun-driver"

# 素材槽位上限（与 RunningHub/AutoDL 参考生口径一致）
MAX_REFERENCE_IMAGES = 9
MAX_REFERENCE_AUDIOS = 3
# 模板图中已接线的槽位（第 7-9 张参考图槽位动态追加 LoadImage 节点，见 _build_graph）
_TEMPLATE_IMAGE_SLOTS = ["137", "156", "187", "190", "191", "192"]
_EXTRA_IMAGE_NODE_BASE_ID = 9000
_EXTRA_AUDIO_NODE_BASE_ID = 9100

DEFAULT_DURATION_SECONDS = 5
MIN_DURATION_SECONDS = 4
MAX_DURATION_SECONDS = 10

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

# 平台分辨率标准值 → 仙宫云画质段（0.41MP / 0.90MP 两档）
RESOLUTION_TIER_MAP = {
    VideoResolution.P480: '480p',
    VideoResolution.P720: '720p',
}

# 注入侧写进提示词尾部的音色说明句（与 RunningHub/AutoDL 参考生驱动同源兜底剥除逻辑）
_VOICE_NOTE_LINE_RE = re.compile(r"\n*参考音频说明：[^\n]*")


def _send_alert(alert_type: str, message: str, context: Optional[Dict[str, Any]] = None) -> None:
    SentryUtil.send_alert(alert_type=alert_type, message=message, level=AlertLevel.ERROR, context=context)


class MinimaxH3ReferenceXiangongyunV1Driver(BaseVideoDriver):
    """
    MiniMax H3 参考生视频（仙宫云自托管 ComfyUI，原生 ref2v 工作流）

    素材槽位：参考图 0（必填）~8、参考音频 0~2（无对白镜头自动跳过音频，口径同
    RunningHub/AutoDL 参考生驱动）；无参考视频槽（带视频任务判不兼容）。
    实例生命周期由 xiangongyun_instance_manager 托管（任务到达开机、空闲 10 分钟关机）。
    """

    def __init__(self):
        super().__init__(
            driver_name=DriverImplementation.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1,
            driver_type=TaskTypeId.MINIMAX_H3_REFERENCE_TO_VIDEO,
        )
        self._config = get_config()
        self._api_key = get_dynamic_config_value("xiangongyun", "api_key", default="")
        configured_members = xiangongyun_instance_manager.pool_members()
        primary_uuid = (get_dynamic_config_value("xiangongyun", "instance_uuid", default="") or "").strip()
        self._instance_uuid = primary_uuid or (configured_members[0].instance_id if configured_members else "")
        self._timeout = get_dynamic_config_value("timeout", "request_timeout", default=30)
        self._task_key = None
        self._bound_instance_id = None
        self._binding_error = None

        self._test_mode_enabled = get_dynamic_config_value("test_mode", "enabled", default=False)
        self._mock_video_url = get_dynamic_config_value("test_mode", "mock_videos", default={}).get("image_to_video")

        self._validate_required({
            "仙宫云 API Token": self._api_key,
            "仙宫云实例 UUID（主实例或 pool.N）": self._instance_uuid,
        })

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
        """解析参考音频路径（ai_tools 落库格式为逗号分隔 URL 字符串）。"""
        if not raw:
            return []
        if isinstance(raw, list):
            return [str(item).strip() for item in raw if str(item).strip()]
        return [item.strip() for item in str(raw).split(",") if item.strip()]

    def _resolve_prompt_and_audios(self, ai_tool, extra_config: Dict[str, Any]) -> Tuple[str, list]:
        """
        解析提示词与参考音频（口径与 RunningHub/AutoDL 参考生驱动一致）

        - 提示词优先使用 pipeline 优化结果（Ref2VA 改写），原文备份在 extra_config.original_prompt
        - 无对白镜头不上传参考音频（MiniMax 音色参考必须绑定说话内容），
          有无用 LLM 语义判断（extra_config.h3_prompt_optimize.has_dialogue），
          旧任务/优化禁用/回退原文时回退正则引号判断
        - 无对白且文本中残留音色说明句时剥掉（避免诱导模型让角色发声）
        """
        prompt_meta = extra_config.get("h3_prompt_optimize") if isinstance(extra_config, dict) else None
        if isinstance(prompt_meta, dict) and prompt_meta.get("optimized_prompt"):
            prompt_text = str(prompt_meta.get("optimized_prompt") or "")
        else:
            prompt_text = ai_tool.prompt or ""

        audios = self._split_reference_paths(self.get_audio_path(ai_tool))
        if len(audios) > MAX_REFERENCE_AUDIOS:
            self.logger.warning(
                f"仙宫云参考生视频最多支持{MAX_REFERENCE_AUDIOS}个参考音频，已忽略多余的音频"
            )
            audios = audios[:MAX_REFERENCE_AUDIOS]

        llm_flag = prompt_meta.get("has_dialogue") if isinstance(prompt_meta, dict) else None
        has_dialogue = llm_flag if isinstance(llm_flag, bool) else has_quoted_dialogue(
            h3_slot_source_prompt(extra_config, getattr(ai_tool, "prompt", None) or "")
        )
        if audios and not has_dialogue:
            self.logger.info(
                f"仙宫云参考生视频镜头无对白（has_dialogue={llm_flag}），跳过 {len(audios)} 个参考音频"
            )
            audios = []
        if not has_dialogue and "参考音频说明" in prompt_text:
            prompt_text = _VOICE_NOTE_LINE_RE.sub("", prompt_text).strip()
            self.logger.info("仙宫云参考生视频无对白，已剥除提示词中的参考音频说明句")

        return prompt_text, audios

    def _clamp_duration(self, ai_tool) -> int:
        """时长钳制到 4-10 秒（24G 显存约束收窄，见 ImplementationConfig.supported_durations）"""
        try:
            duration = int(ai_tool.duration or DEFAULT_DURATION_SECONDS)
        except (TypeError, ValueError):
            duration = DEFAULT_DURATION_SECONDS
        return max(MIN_DURATION_SECONDS, min(MAX_DURATION_SECONDS, duration))

    def _resolve_dimensions(self, extra_config: Dict[str, Any], ratio: str) -> Tuple[int, int]:
        """平台分辨率 + 比例 → (width, height)；非原生比例按方向就近归并"""
        resolution = (
            extra_config.get(VIDEO_RESOLUTION_EXTRA_CONFIG_KEY)
            or extra_config.get(LEGACY_RESOLUTION_EXTRA_CONFIG_KEY)
        )
        tier = RESOLUTION_TIER_MAP.get(resolution)
        if not tier:
            if resolution:
                self.logger.warning(f"仙宫云驱动收到未知分辨率 {resolution}，回落 {DEFAULT_RESOLUTION_TIER}")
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
                f"仙宫云工作流无 {ratio} 原生档位，已按方向归并为 {direction}（成片比例将与所选不一致）"
            )
        return RESOLUTION_DIMENSIONS[tier][direction]

    # ==================== 输入兼容性 ====================

    def validate_input_compatibility(self, ai_tool) -> Tuple[bool, Optional[str]]:
        """原生 ref2v 图无参考视频槽：带视频任务判不兼容（口径同 AutoDL 参考生驱动）"""
        raw_video = self.get_video_path(ai_tool)
        if raw_video and str(raw_video).strip():
            return False, "仙宫云参考生工作流无参考视频槽，带参考视频的任务不适用"
        return True, None

    # ==================== 基类模板方法桩 ====================
    # 本驱动不走基类的 build_create_request/build_check_query 两步模板
    # （提交直连 ComfyUI 原生 API、成片在 check_status 内先转存 CDN），
    # 仅保留桩满足 ABC 契约；真实流程见 async submit_task / check_status。

    def build_create_request(self, ai_tool) -> Dict[str, Any]:
        raise NotImplementedError("仙宫云驱动不走基类请求模板，提交逻辑在 submit_task 内")

    def build_check_query(self, project_id: str) -> Dict[str, Any]:
        raise NotImplementedError("仙宫云驱动不走基类查询模板，轮询逻辑在 check_status 内")

    # ==================== 提交 ====================

    async def submit_task(self, ai_tool) -> Dict[str, Any]:
        """提交到池内实例；明确未受理的实例故障最多换机一次。"""
        task_id = getattr(ai_tool, "id", None)
        tracked_instance = None
        submitted = False
        try:
            if self._test_mode_enabled:
                mock_project_id = f"test-xiangongyun-{ai_tool.id}"
                self.logger.info(f"[TEST MODE] 返回模拟prompt_id: {mock_project_id}")
                return {"success": True, "project_id": mock_project_id}

            # 用户输入先校验，避免无参考图等确定性错误触发无意义开机。
            extra_config = self._parse_extra_config(ai_tool)
            image_info = self.get_all_images_by_mode(ai_tool)
            img_mode = image_info['mode']
            reference_images = image_info.get('reference_images', [])
            if not reference_images and img_mode in (ImageMode.FIRST_LAST_FRAME, ImageMode.FIRST_LAST_WITH_REF):
                first_frame = image_info.get('first_frame')
                last_frame = image_info.get('last_frame')
                if first_frame:
                    reference_images = [first_frame]
                    if last_frame:
                        reference_images.append(last_frame)
            if not reference_images:
                return {
                    "success": False,
                    "error": "仙宫云参考生视频任务需要至少1张参考图",
                    "error_type": "USER",
                    "retry": False,
                }
            reference_images = reference_images[:MAX_REFERENCE_IMAGES]
            prompt_text, audios = self._resolve_prompt_and_audios(ai_tool, extra_config)

            excluded = set()
            pool_size = len(xiangongyun_instance_manager.pool_members())
            for attempt in range(2):
                try:
                    # acquire 内部已有平台/ComfyUI 超时；外层 wait_for 只会造成后台预留泄漏。
                    instance_id, comfyui_base = await asyncio.to_thread(
                        xiangongyun_instance_manager.acquire_instance,
                        task_id,
                        tuple(excluded),
                        on_reserved=lambda reserved_id: self._persist_instance_binding(
                            ai_tool, extra_config, reserved_id
                        ),
                    )
                except (requests.RequestException, RuntimeError) as exc:
                    if isinstance(exc, InstancePoolBusyError):
                        return {
                            "success": False,
                            "error": "仙宫云实例池当前已满，任务将延迟重试",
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
                    reference_images=reference_images,
                    prompt_text=prompt_text,
                    audios=audios,
                    extra_config=extra_config,
                )
                instance_fault = bool(result.pop("_instance_fault", False))
                if instance_fault:
                    xiangongyun_instance_manager.report_instance_failure(
                        instance_id, str(result.get("error_detail") or result.get("error") or "")
                    )
                if not result.get("success"):
                    if instance_fault and attempt == 0 and pool_size > 1:
                        xiangongyun_instance_manager.release_instance(task_id, instance_id)
                        tracked_instance = None
                        excluded.add(instance_id)
                        continue
                    return result

                xiangongyun_instance_manager.report_instance_success(instance_id)
                submitted = True
                self.logger.info(
                    f"仙宫云任务提交成功: task_id={task_id}, instance={instance_id}, "
                    f"prompt_id={result['project_id']}"
                )
                return {
                    **result,
                    "instance_binding": {
                        "provider": "xiangongyun",
                        "instance_id": instance_id,
                    },
                }

            raise RuntimeError("仙宫云实例池提交失败：已达到最大换机次数")

        except RuntimeError as exc:
            self._send_alert(
                "XIANGONGYUN_SUBMIT_RUNTIME_ERROR",
                f"仙宫云提交失败: {exc}", {"task_id": task_id},
            )
            return {
                "success": False,
                "error": "视频生成服务暂不可用（实例启动失败），请稍后重试",
                "error_type": "SYSTEM",
                "error_detail": str(exc),
                "retry": True,
            }
        except Exception as exc:
            self.logger.error(f"仙宫云提交异常: {traceback.format_exc()}")
            self._send_alert(
                "XIANGONGYUN_SUBMIT_UNEXPECTED_ERROR",
                f"仙宫云提交未预期异常: {exc}", {"task_id": task_id},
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
                xiangongyun_instance_manager.release_instance(task_id, tracked_instance)

    def _persist_instance_binding(self, ai_tool, extra_config: dict, instance_id: str) -> None:
        """在池锁内同步落库；后续提交成功 CAS 再用同值写 project_id。"""
        merged = dict(extra_config)
        merged["comfyui_instance"] = {
            "provider": "xiangongyun",
            "instance_id": instance_id,
        }
        serialized = json.dumps(merged, ensure_ascii=False)
        AIToolsModel.update_only_fields(ai_tool.id, extra_config=serialized)
        ai_tool.extra_config = serialized

    async def _submit_to_single_instance(
        self, ai_tool, comfyui_base: str, reference_images: list,
        prompt_text: str, audios: list, extra_config: Dict[str, Any],
    ) -> Dict[str, Any]:
        """在一次 acquire 预留内上传全部素材并提交；私有 _instance_fault 不传出驱动。"""
        task_id = getattr(ai_tool, "id", None)
        async with httpx.AsyncClient(timeout=XGY_SUBMIT_TIMEOUT_SECONDS) as client:
            image_names = []
            for idx, image_path in enumerate(reference_images):
                name, err, error_kind = await self._upload_media_to_comfyui(
                    client, comfyui_base, image_path, f"xgy_ref_{task_id}_{idx}", f"参考图{idx + 1}"
                )
                if err:
                    return self._submit_upload_error(err, error_kind)
                image_names.append(name)

            audio_names = []
            for idx, audio_path in enumerate(audios):
                name, err, error_kind = await self._upload_media_to_comfyui(
                    client, comfyui_base, audio_path, f"xgy_audio_{task_id}_{idx}", f"参考音频{idx + 1}"
                )
                if err:
                    return self._submit_upload_error(err, error_kind)
                audio_names.append(name)

            graph = self._build_graph(
                prompt_text=prompt_text,
                duration=self._clamp_duration(ai_tool),
                extra_config=extra_config,
                ratio=getattr(ai_tool, "ratio", None) or '9:16',
                image_names=image_names,
                audio_names=audio_names,
            )
            try:
                submit_resp = await asyncio.wait_for(
                    client.post(
                        f"{comfyui_base}/prompt",
                        json={"prompt": graph, "client_id": _COMFYUI_CLIENT_ID},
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
                    "XIANGONGYUN_SUBMIT_HTTP_ERROR",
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
                "XIANGONGYUN_SUBMIT_INVALID_RESPONSE",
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
        if not isinstance(binding, dict) or binding.get("provider") != "xiangongyun":
            self._binding_error = "ComfyUI 实例绑定 provider 与当前驱动不匹配"
            return
        instance_id = str(binding.get("instance_id") or "").strip()
        if not instance_id:
            self._binding_error = "ComfyUI 实例绑定缺少 instance_id"
            return
        self._bound_instance_id = instance_id
        xiangongyun_instance_manager.restore_task_binding(task_key, instance_id)

    def _resolve_status_binding(self, project_id: str) -> tuple[Any, str]:
        if self._binding_error:
            raise RuntimeError(self._binding_error)
        task_key = self._task_key if self._task_key is not None else project_id
        instance_id = self._bound_instance_id or xiangongyun_instance_manager.task_binding(task_key)
        members = xiangongyun_instance_manager.pool_members()
        if not instance_id and len(members) == 1:
            # 池化前的单实例在途任务没有 comfyui_instance，兼容回退成员 0。
            instance_id = members[0].instance_id
        if not instance_id:
            raise RuntimeError("多实例任务缺少持久化实例绑定，不能盲目切换实例轮询")
        if instance_id not in {member.instance_id for member in members}:
            raise RuntimeError(f"任务绑定实例已摘池: {instance_id}")
        self._task_key = task_key
        self._bound_instance_id = instance_id
        xiangongyun_instance_manager.restore_task_binding(task_key, instance_id)
        return task_key, instance_id

    def check_status(self, project_id: str) -> Dict[str, Any]:
        """始终轮询提交时的同一实例，并在终态幂等释放该实例。"""
        task_key = self._task_key if self._task_key is not None else project_id
        instance_id = self._bound_instance_id
        try:
            task_key, instance_id = self._resolve_status_binding(project_id)
            comfyui_base = xiangongyun_instance_manager.comfyui_base_url(instance_id)
            history = self._fetch_history(comfyui_base, project_id, instance_id)
            if history is None:
                return {"status": "RUNNING", "message": "实例短暂不可达，下一轮重试"}

            entry = history.get(project_id) if isinstance(history, dict) else None
            if not isinstance(entry, dict):
                return {"status": "RUNNING", "message": "任务尚未进入历史（排队/执行中）"}

            status_info = entry.get("status") or {}
            status_str = str(status_info.get("status_str") or "").lower()
            completed = bool(status_info.get("completed"))
            if status_str == "error":
                detail = self._extract_execution_errors(entry)
                self.logger.warning(f"仙宫云任务执行失败: prompt_id={project_id}, {detail}")
                xiangongyun_instance_manager.release_instance(task_key, instance_id)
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
                    "XIANGONGYUN_NO_OUTPUT_VIDEO",
                    f"ComfyUI 输出中未找到 mp4 产物: prompt_id={project_id}",
                    {"outputs_keys": list((entry.get("outputs") or {}).keys())},
                )
                xiangongyun_instance_manager.release_instance(task_key, instance_id)
                return {
                    "status": "FAILED", "error": "工作流执行完成但未找到视频输出",
                    "error_type": "SYSTEM",
                }

            filename, subfolder = chosen
            mp4_bytes = self._download_output(comfyui_base, filename, subfolder)
            cdn_url = self._upload_result_to_cdn(mp4_bytes, project_id)
            xiangongyun_instance_manager.release_instance(task_key, instance_id)
            self.logger.info(
                f"仙宫云任务成功并已转存: prompt_id={project_id}, instance={instance_id}, "
                f"file={filename}, cdn={cdn_url}"
            )
            return {"status": "SUCCESS", "result_url": cdn_url}

        except Exception as exc:
            if instance_id:
                xiangongyun_instance_manager.release_instance(task_key, instance_id)
            self._send_alert(
                "XIANGONGYUN_CHECK_STATUS_ERROR",
                f"仙宫云状态轮询异常: prompt_id={project_id}, {exc}",
            )
            return {
                "status": "FAILED",
                "error": "视频生成结果处理异常，请联系技术支持",
                "error_type": "SYSTEM", "error_detail": str(exc),
                # prompt 已提交后，下载/转存抖动属于结果不确定，禁止跨供应商重试。
                "result_uncertain": bool(instance_id),
            }

    def _fetch_history(
        self, comfyui_base: str, project_id: str, instance_id: str
    ) -> Optional[dict]:
        """实例不可达时只拉起原绑定实例，绝不重新 acquire。"""
        url = f"{comfyui_base}/history/{project_id}"
        try:
            resp = requests.get(url, timeout=XGY_HISTORY_POLL_TIMEOUT_SECONDS)
            resp.raise_for_status()
            return resp.json()
        except (requests.RequestException, ValueError):
            self.logger.warning(f"仙宫云 history 查询失败，尝试拉起原实例: prompt_id={project_id}")
        try:
            comfyui_base = xiangongyun_instance_manager.ensure_instance_running(instance_id)
            resp = requests.get(
                f"{comfyui_base}/history/{project_id}", timeout=XGY_HISTORY_POLL_TIMEOUT_SECONDS
            )
            resp.raise_for_status()
            return resp.json()
        except (requests.RequestException, RuntimeError, ValueError) as exc:
            self.logger.warning(f"仙宫云 history 重试仍失败: prompt_id={project_id}, {exc}")
            return None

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
            upload_name = f"{base_name}_{uuid_module.uuid4().hex[:8]}{ext}"
            with open(source, "rb") as media_file:
                files = {"image": (upload_name, media_file, "application/octet-stream")}
                phase = "INSTANCE"
                resp = await client.post(
                    f"{comfyui_base}/upload/image",
                    files=files,
                    data={"overwrite": "true", "type": "input"},
                )
            if resp.status_code != 200:
                return (
                    None,
                    f"{description}上传实例失败: HTTP {resp.status_code} {(resp.text or '')[:120]}",
                    "INSTANCE",
                )
            payload = resp.json()
            uploaded_name = payload.get("name") or upload_name
            subfolder = str(payload.get("subfolder") or "")
            return (f"{subfolder}/{uploaded_name}" if subfolder else uploaded_name), None, None
        except (httpx.HTTPError, OSError, ValueError) as exc:
            prefix = "上传实例异常" if phase == "INSTANCE" else "读取/下载异常"
            return None, f"{description}{prefix}: {exc}", phase
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    self.logger.warning(f"临时素材文件清理失败: {tmp_path}")

    # ==================== 工作流图构建 ====================

    def _load_template(self) -> Dict[str, Any]:
        """加载并缓存 27 节点 ref2v API 图模板"""
        global _TEMPLATE_CACHE
        if _TEMPLATE_CACHE is None:
            with open(_TEMPLATE_PATH, "r", encoding="utf-8") as template_file:
                _TEMPLATE_CACHE = json.load(template_file)
        return _TEMPLATE_CACHE

    def _build_graph(
        self, prompt_text: str, duration: int, extra_config: Dict[str, Any], ratio: str,
        image_names: list, audio_names: list,
    ) -> Dict[str, Any]:
        """
        模板打补丁生成提交图：

        - 节点 132：时长（秒）→ ComfyMathExpression 131 折算帧数
        - 节点 138：提示词（pipeline 优化结果优先，见 _resolve_prompt_and_audios）
        - 节点 136：width/height 直接写字面量（绕过 ResolutionSelector 的 UI combo 字符串）
        - 参考图：模板 6 槽按序填充，多余槽位连节点带引用一并移除；
          超过 6 张时动态追加 LoadImage 节点（id 9000+）
        - 参考音频：槽 0 用模板节点 157；第 2/3 段动态追加 LoadAudio（id 9100+）；
          全无音频时移除节点 157 及对应引用
        """
        graph = copy.deepcopy(self._load_template()["nodes"])
        graph["132"]["inputs"]["value"] = float(duration)
        graph["138"]["inputs"]["value"] = prompt_text

        width, height = self._resolve_dimensions(extra_config, ratio)
        main_inputs = graph["136"]["inputs"]
        main_inputs["width"] = int(width)
        main_inputs["height"] = int(height)

        # 参考图：模板 6 槽 + 动态追加（7-9 张）
        if len(image_names) > len(_TEMPLATE_IMAGE_SLOTS):
            for idx in range(len(_TEMPLATE_IMAGE_SLOTS), len(image_names)):
                extra_node_id = str(_EXTRA_IMAGE_NODE_BASE_ID + idx)
                graph[extra_node_id] = {
                    "class_type": "LoadImage",
                    "inputs": {"image": image_names[idx]},
                    "_meta": {"title": f"仙宫云参考图{idx + 1}"},
                }
                main_inputs[f"ref_images.ref_image_{idx}"] = [extra_node_id, 0]
        for idx, slot in enumerate(_TEMPLATE_IMAGE_SLOTS):
            if idx < len(image_names):
                graph[slot]["inputs"]["image"] = image_names[idx]
            else:
                # 空槽：移除 LoadImage 节点 + 136 上的引用（避免悬空引用导致执行图报错）
                del graph[slot]
                main_inputs.pop(f"ref_images.ref_image_{idx}", None)

        # 参考音频：槽 0 模板节点 157，槽 1/2 动态追加；全无时移除槽 0
        if audio_names:
            graph["157"]["inputs"]["audio"] = audio_names[0]
        else:
            del graph["157"]
            main_inputs.pop("ref_audios.ref_audio_0", None)
        for idx in range(1, len(audio_names)):
            extra_node_id = str(_EXTRA_AUDIO_NODE_BASE_ID + idx)
            graph[extra_node_id] = {
                "class_type": "LoadAudio",
                "inputs": {"audio": audio_names[idx]},
                "_meta": {"title": f"仙宫云参考音频{idx + 1}"},
            }
            main_inputs[f"ref_audios.ref_audio_{idx}"] = [extra_node_id, 0]

        return graph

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
