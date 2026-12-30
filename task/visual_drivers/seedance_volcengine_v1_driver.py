"""
Seedance 火山引擎供应商 v1 版本驱动实现
异步 API - 创建任务后轮询状态
支持 Seedance 1.5 Pro / 2.0 Fast / 2.0 / 2.0 Mini / 2.5 / 2.5 Flash / 2.6 / 2.6 Flash 模型
支持图生视频（首尾帧 / 多参考图）、文生视频（纯文本）与全模态参考（参考图/视频/音频/纯音频）

基类 SeedanceVolcengineV1Driver 包含核心逻辑，
子类通过 driver_type 和 model_name 区分不同模型。
"""
from typing import Dict, Any, Optional
import os
import traceback
import json
import uuid
from .base_video_driver import BaseVideoDriver, ImageMode
from .seedance_human_asset_mixin import SeedanceHumanAssetMixin
from config.config_util import get_config, get_dynamic_config_value
from config.constant import (
    IMAGE_OUTPUT_FORMAT_EXTRA_CONFIG_KEY,
    LEGACY_RESOLUTION_EXTRA_CONFIG_KEY,
    OMNI_REFERENCE_TASK_TYPE_AUTO,
    OMNI_REFERENCE_TASK_TYPE_EDIT,
    OMNI_REFERENCE_TASK_TYPE_EXTRA_CONFIG_KEY,
    SEEDANCE_2_5_AUDIO_MAX_TOTAL_DURATION,
    SEEDANCE_R2V_AUDIO_MAX_TOTAL_DURATION,
    SEEDANCE_VALID_BITRATE_MODES,
    SEEDANCE_VALID_OMNI_REFERENCE_TASK_TYPES,
    SEEDANCE_VALID_OUTPUT_FORMATS,
    VIDEO_BITRATE_MODE_EXTRA_CONFIG_KEY,
    VIDEO_RESOLUTION_EXTRA_CONFIG_KEY,
    WEB_SEARCH_EXTRA_CONFIG_KEY,
)
from config.unified_config import DriverImplementation, VideoResolution, TaskTypeId
from utils.sentry_util import SentryUtil, AlertLevel
from utils.audio_duration_util import (
    cleanup_prepared_reference_audio,
    prepare_reference_audio_budget_sync,
)
from utils.computing_power import is_video_edit_billing_task
from utils.image_upload_utils import compress_and_upload_image_sync, upload_media_to_cdn_sync
from utils.video_compressor import prepare_seedance_reference_video_sync
from utils.content_moderation_error import build_submit_error_from_http_exception
from model.ai_tool_pipeline_steps import PipelineStepModel, PipelineStepStatus, PipelineStepType, PipelineStage
from .face_mask_prompt import ensure_face_mask_hint


# 接口文档 https://www.volcengine.com/docs/82379/1520757?lang=zh

# 各分辨率标准值 → 火山 API 下发值（统一由 VideoResolution 维护）
SEEDANCE_RESOLUTION_DRIVER_VALUES = VideoResolution.SEEDANCE_DRIVER_VALUES


def _cleanup_seedance_reference_video_temps(paths):
    for path in paths or []:
        try:
            if path and os.path.exists(path):
                os.remove(path)
        except OSError:
            pass


class SeedanceVolcengineV1Driver(SeedanceHumanAssetMixin, BaseVideoDriver):
    """
    Seedance 火山引擎供应商 v1 版本驱动（基类）
    异步 API - 图生视频 / 文生视频

    子类通过不同的 driver_type 和 model_name 区分模型。
    混入 SeedanceHumanAssetMixin：火山直连已接入真人素材配置组（声明
    _human_asset_config_group = "volcengine"），按 volcengine 组三键分派
    （human_asset_mode：默认 face_mask 本地遮盖；asset_library 官方私域素材库
    透传，需配 access_key + secret_key 走 AK/SK 签名鉴权，见
    utils/volcengine_signer.py）。

    注意：不应直接实例化基类，应使用具体的子类。
    """

    # 真人素材三模式挂 volcengine 配置组（human_asset_mode / access_key /
    # secret_key / asset_base_url），未配置时默认 face_mask，行为同未接入
    _human_asset_config_group = "volcengine"

    # r2v 参考音频限制（火山官方，子类按模型覆盖）：
    # 2.0 系列总时长 ≤15s（API 容差 15.2s）且 ≤3 段；2.5 总时长 ≤30s 且 ≤10 段。
    # 提交前按「(总上限-安全余量)/条数」均分配额自动截断，见 prepare_reference_audio_budget_sync。
    R2V_AUDIO_MAX_TOTAL_SECONDS = SEEDANCE_R2V_AUDIO_MAX_TOTAL_DURATION
    R2V_AUDIO_MAX_COUNT = 3

    # 任务接口路径（火山方舟原生），兼容网关类供应商（如 TopenRouter）子类按需覆盖
    _create_task_path = "/api/v3/contents/generations/tasks"
    _query_task_path = "/api/v3/contents/generations/tasks"
    # 任务状态合法枚举与状态映射钩子（网关类供应商可覆盖以支持 expired/cancelled 等扩展状态）
    _valid_task_statuses = ("queued", "running", "succeeded", "failed")

    def _map_task_status(self, status: str) -> str:
        """查询状态到判定状态的映射（默认恒等，子类按需覆盖，如 expired → failed）"""
        return status

    def _apply_generation_params(self, payload: Dict[str, Any], extra_config: Dict[str, Any],
                                 is_video_edit: bool = False) -> None:
        """模型可选生成参数钩子（基类无额外参数；2.5 系列子类覆盖透传接口文档参数）"""
        return

    def __init__(self, driver_type: int, model_name: str, impl_name: str = DriverImplementation.SEEDANCE_2_0_VOLCENGINE_V1):
        """
        初始化驱动

        Args:
            driver_type: 驱动类型（对应 TaskTypeId）
            model_name: 模型名称（如 doubao-seedance-1-5-pro-251215）
            impl_name: 实现方名称，需与 IMPLEMENTATION_TO_ID 映射一致
        """
        super().__init__(driver_name=impl_name, driver_type=driver_type)

        # 加载配置
        self._api_key = get_dynamic_config_value("volcengine", "api_key", default="")
        self._base_url = "https://ark.cn-beijing.volces.com"
        self._timeout = get_dynamic_config_value("timeout", "request_timeout", default=30)

        # 模型名称
        self._model = model_name

        # 是否为本地环境
        self._is_local = get_dynamic_config_value("server", "is_local", default=False)
        self._config = get_config()

        # 测试模式配置
        self._test_mode_enabled = get_dynamic_config_value("test_mode", "enabled", default=False)
        self._mock_video_url = get_dynamic_config_value("test_mode", "mock_videos", default={}).get("image_to_video")

        self._validate_required({
            "Volcengine API Key": self._api_key,
        })

    def _send_alert(self, alert_type: str, message: str, context: Optional[Dict[str, Any]] = None):
        """发送报警信息"""
        SentryUtil.send_alert(
            alert_type=alert_type,
            message=message,
            level=AlertLevel.ERROR,
            context=context
        )

    def _resolve_video_path_with_face_mask(self, ai_tool, video_path: str) -> str:
        """
        查找 face_mask pipeline step 的遮盖结果替换原始视频路径

        如果 ai_tool_pipeline_steps 中存在 target 匹配的已完成 face_mask 步骤，
        使用其 result_url（人脸遮盖后的视频）替代原始路径，避免 seedance 2.0 审核不通过。
        """
        try:
            steps = PipelineStepModel.get_by_ai_tool_and_stage(ai_tool.id, PipelineStage.PARAM_PREPARE)
            for step in steps:
                if (step.step_type == PipelineStepType.FACE_MASK
                        and step.status == PipelineStepStatus.COMPLETED
                        and step.target == video_path
                        and step.result_url):
                    result_url = step.result_url
                    # result_url 是本地路径（如 /upload/cache/...），去掉前导 / 变成相对路径
                    if result_url.startswith("/"):
                        result_url = result_url.lstrip('/')
                    if not os.path.exists(result_url):
                        self.logger.warning(f"face_mask 结果文件不存在: {result_url}，使用原始路径")
                        return video_path
                    self.logger.info(f"使用 face_mask 结果替换视频: {video_path} -> {result_url}")
                    return result_url
        except Exception as e:
            self.logger.warning(f"查询 face_mask pipeline step 失败，使用原始路径: {e}")
        return video_path

    def _resolve_image_path_with_face_mask(self, ai_tool, image_path: str) -> str:
        """
        查找 image_face_mask pipeline step 的遮盖结果替换原始图片路径

        与 _resolve_video_path_with_face_mask 对称：若 ai_tool_pipeline_steps 中存在
        target 匹配的已完成 image_face_mask 步骤，使用其 result_url（人脸遮盖后的图片）
        替代原始路径，避免 seedance 2.0 审核不通过。

        主动查询 step 而非依赖 apply_results 对 ai_tool 字段的回写，规避并发调度下
        回写未及时生效导致提交原始（带人脸）图片的问题。无论回写是否生效均鲁棒：
        - 回写未生效：step.target(原始URL) == 当前图片路径(原始URL)，命中遮盖结果
        - 回写已生效：当前图片路径已是遮盖路径，target 不匹配，原样返回（仍是遮盖图）
        """
        if not image_path:
            return image_path
        try:
            steps = PipelineStepModel.get_by_ai_tool_and_stage(ai_tool.id, PipelineStage.PARAM_PREPARE)
            for step in steps:
                if (step.step_type == PipelineStepType.IMAGE_FACE_MASK
                        and step.status == PipelineStepStatus.COMPLETED
                        and step.target == image_path
                        and step.result_url):
                    self.logger.info(f"使用 image_face_mask 结果替换图片: {image_path} -> {step.result_url}")
                    return step.result_url
        except Exception as e:
            self.logger.warning(f"查询 image_face_mask pipeline step 失败，使用原始路径: {e}")
        return image_path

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

    def _get_resolution_for_payload(self, extra_config: Dict[str, Any]) -> Optional[str]:
        """获取火山 API 的 resolution 参数值，优先使用新 video_resolution 字段。"""
        resolution = (
            extra_config.get(VIDEO_RESOLUTION_EXTRA_CONFIG_KEY)
            or extra_config.get(LEGACY_RESOLUTION_EXTRA_CONFIG_KEY)
        )
        if not resolution:
            return None
        return SEEDANCE_RESOLUTION_DRIVER_VALUES.get(str(resolution).upper())

    def _validate_submit_response(self, result: Any) -> tuple[bool, Optional[str]]:
        """
        验证 submit_task API 响应格式

        期望格式:
        { "id": "cgt-2026xxxx-xxxx" }
        """
        if not isinstance(result, dict):
            return False, f"响应不是字典类型，实际类型: {type(result)}"

        if "error" in result:
            from utils.content_moderation_error import format_user_facing_moderation_error

            error_info = result.get("error", {})
            if not isinstance(error_info, dict):
                error_info = {"message": str(error_info)}
            friendly = format_user_facing_moderation_error(
                error_code=error_info.get("code"),
                error_message=error_info.get("message"),
                error_type=error_info.get("type"),
            )
            if friendly:
                return False, friendly
            error_code = error_info.get("code", "Unknown")
            error_message = error_info.get("message", "未知错误")
            return False, f"API 错误 [{error_code}]: {error_message}"

        if "id" not in result:
            return False, f"响应缺少 'id' 字段，实际字段: {list(result.keys())}"

        return True, None

    def _validate_status_response(self, result: Any) -> tuple[bool, Optional[str]]:
        """
        验证 check_status API 响应格式

        期望格式:
        {
            "id": "cgt-xxx",
            "status": "queued"|"running"|"succeeded"|"failed",
            "content": { "video_url": "https://..." },  # succeeded 时
            ...
        }
        """
        if not isinstance(result, dict):
            return False, f"响应不是字典类型，实际类型: {type(result)}"

        if "id" not in result:
            return False, f"响应缺少 'id' 字段，实际字段: {list(result.keys())}"

        if "status" not in result:
            return False, f"响应缺少 'status' 字段，实际字段: {list(result.keys())}"

        status = result.get("status")
        if status not in self._valid_task_statuses:
            return False, f"'status' 值无效: {status}"

        if status == "succeeded":
            content = result.get("content")
            if not content or not isinstance(content, dict):
                return False, "任务成功但缺少 'content' 字段"
            if "video_url" not in content:
                return False, "任务成功但缺少 'content.video_url' 字段"

        return True, None

    def build_create_request(self, ai_tool) -> Dict[str, Any]:
        """
        构建 Seedance 创建任务请求（图生视频 / 文生视频）

        模式（互斥）：
        - text_to_video: 文生视频，无任何图片/音视频输入，content 只放 text
        - first_last_frame: 首帧/首尾帧模式，content 中放 first_frame/last_frame
        - multi_reference: 多模态参考模式，content 中放 reference_image + reference_video + reference_audio
        - first_last_with_ref: 首尾帧+参考图模式（暂不支持，降级为首尾帧）

        文生视频判定：无首/尾帧、无参考图、无参考视频/音频，且 extra_config 未声明 image_mode
        （文生视频接口不写 extra_config，图生视频接口必写 {'image_mode': ...}）。
        """
        # 1. 解析 extra_config 和图片模式
        extra_config = self._parse_extra_config(ai_tool)
        all_images_info = self.get_all_images_by_mode(ai_tool)
        img_mode = all_images_info['mode']
        first_frame = all_images_info.get('first_frame')
        last_frame = all_images_info.get('last_frame')
        reference_images = all_images_info.get('reference_images', [])

        prompt = ai_tool.prompt or ""
        # 素材被本地人脸遮盖（黑框）时自动在提示词末尾追加黑框还原句（幂等）。
        # 提示词基线（智能体/用户生成）不写该句，由执行时按 pipeline steps 的
        # 实际遮盖状态动态决定，保证供应商轮换下提示词与素材状态一致
        prompt = ensure_face_mask_hint(prompt, ai_tool)
        content = []

        # 2. 根据输入分支构建 content
        # 文生视频判定：无任何图片/音视频输入，且 extra_config 未声明 image_mode
        # （文生视频接口 /api/ai-app-run 不写 extra_config；图生视频接口必写 {'image_mode': ...}）
        reference_video_raw = self.get_video_path(ai_tool) or extra_config.get('reference_video')
        reference_audio_raw = self.get_audio_path(ai_tool) or extra_config.get('reference_audio')
        is_text_to_video = (
            not first_frame and not last_frame and not reference_images
            and not reference_video_raw and not reference_audio_raw
            and 'image_mode' not in extra_config
        )

        # 纯音视频参考（无任何图片输入）：强制走多参考模式，确保音频/视频正确下发
        # 适用 Seedance 2.0 系列及 2.5 的「仅音频/仅视频」输入场景（含 CLI、storyboard 等非 server 入口）
        has_media_ref = bool(reference_video_raw or reference_audio_raw)
        has_any_image = bool(first_frame or last_frame or reference_images)
        if has_media_ref and not has_any_image and not is_text_to_video:
            img_mode = ImageMode.MULTI_REFERENCE

        if is_text_to_video:
            # ---- 文生视频模式（纯文本，无图片/音视频输入）----
            self.logger.info("文生视频模式: 无任何图片/音视频输入")
            if not prompt.strip():
                return {
                    "success": False,
                    "error": "文生视频模式需要输入提示词",
                    "error_type": "USER",
                    "retry": False
                }
            content.append({"type": "text", "text": prompt})

        elif img_mode == ImageMode.FIRST_LAST_FRAME or img_mode == ImageMode.FIRST_LAST_WITH_REF:
            # ---- 首帧/首尾帧模式 ----
            self.logger.info(f"首尾帧模式: first_frame={first_frame}, last_frame={last_frame}")

            if not first_frame:
                return {
                    "success": False,
                    "error": "首尾帧模式需要至少1张首帧图片",
                    "error_type": "USER",
                    "retry": False
                }

            # 处理首帧图片
            first_frame = self._resolve_image_path_with_face_mask(ai_tool, first_frame)
            success, processed_url, error = compress_and_upload_image_sync(
                first_frame, self._config, max_size_mb=10.0, is_local=True
            )
            if not success:
                self.logger.error(f"处理首帧图片失败: {error}")
                return {
                    "success": False,
                    "error": f"处理首帧图片失败: {error}",
                    "error_type": "USER",
                    "retry": False
                }

            # 处理尾帧图片（可选）
            processed_last_frame = None
            if last_frame:
                last_frame = self._resolve_image_path_with_face_mask(ai_tool, last_frame)
                success_lf, url_lf, error_lf = compress_and_upload_image_sync(
                    last_frame, self._config, max_size_mb=10.0, is_local=True
                )
                if success_lf:
                    processed_last_frame = url_lf
                else:
                    self.logger.warning(f"处理尾帧图片失败，跳过: {error_lf}")

            # 文本
            if prompt:
                content.append({"type": "text", "text": prompt})

            # 有尾帧时：首帧带 role: "first_frame"，尾帧带 role: "last_frame"
            # 无尾帧时：首帧不带 role 字段（API 文档规范）
            if processed_last_frame:
                content.append({
                    "type": "image_url",
                    "image_url": {"url": processed_url},
                    "role": "first_frame"
                })
                content.append({
                    "type": "image_url",
                    "image_url": {"url": processed_last_frame},
                    "role": "last_frame"
                })
            else:
                content.append({
                    "type": "image_url",
                    "image_url": {"url": processed_url}
                })

        elif img_mode == ImageMode.MULTI_REFERENCE:
            # ---- 多模态参考模式 ----
            self.logger.info(f"多参考图模式: reference_images={len(reference_images)}张")

            # 处理参考图列表（图片可选，多参考模式下视频/音频也可独立使用）
            processed_reference_images = []
            for ref_img in reference_images:
                resolved_ref = self._resolve_image_path_with_face_mask(ai_tool, ref_img)
                success, new_url, error = compress_and_upload_image_sync(
                    resolved_ref, self._config, max_size_mb=10.0, is_local=True
                )
                if success:
                    processed_reference_images.append(new_url)
                else:
                    self.logger.warning(f"处理参考图失败，跳过: {error}")

            # 文本
            if prompt:
                content.append({"type": "text", "text": prompt})

            # 参考图（如有）
            for ref_img_url in processed_reference_images:
                content.append({
                    "type": "image_url",
                    "image_url": {"url": ref_img_url},
                    "role": "reference_image"
                })

            # 参考视频（仅多参考图模式下添加，需上传到 CDN）
            # 处理失败（规范化/上传 CDN）直接 fail-fast 返回 USER 错误，不静默跳过：
            # 视频编辑任务的编辑对象不可丢，跳过后会以 edit 类型提交却无参考视频，
            # 被火山 400 拒绝；个别网关放行时更糟——按编辑计费、实际按图生视频出片
            reference_video_raw = self.get_video_path(ai_tool) or extra_config.get('reference_video')
            if reference_video_raw:
                video_paths = [v.strip() for v in reference_video_raw.split(",") if v.strip()]
                for video_path in video_paths:
                    # 查找 face_mask 遮盖结果，如有则使用遮盖后的视频
                    actual_path = self._resolve_video_path_with_face_mask(ai_tool, video_path)
                    prep_success, prepared_path, prep_error, cleanup_paths = prepare_seedance_reference_video_sync(
                        actual_path, self._config
                    )
                    try:
                        if not prep_success or not prepared_path:
                            self.logger.error(f"参考视频规范化失败: {prep_error}")
                            return {
                                "success": False,
                                "error": "参考视频处理失败，请重新上传视频",
                                "error_type": "USER",
                                "retry": False
                            }

                        success, cdn_url, error = upload_media_to_cdn_sync(prepared_path, self._config)
                        if not (success and cdn_url):
                            self.logger.error(f"参考视频上传 CDN 失败: {error}")
                            return {
                                "success": False,
                                "error": "参考视频处理失败，请重新上传视频",
                                "error_type": "USER",
                                "retry": False
                            }
                        content.append({
                            "type": "video_url",
                            "video_url": {"url": cdn_url},
                            "role": "reference_video"
                        })
                    finally:
                        _cleanup_seedance_reference_video_temps(cleanup_paths)

            # 参考音频（仅多参考图模式下添加，需上传到 CDN）
            # 火山 r2v 限制音频总时长与条数（见类属性 R2V_AUDIO_MAX_*），超限自动截断/截条
            reference_audio_raw = self.get_audio_path(ai_tool) or extra_config.get('reference_audio')
            if reference_audio_raw:
                audio_paths = [a.strip() for a in reference_audio_raw.split(",") if a.strip()]
                max_count = self.R2V_AUDIO_MAX_COUNT
                if max_count and len(audio_paths) > max_count:
                    self.logger.warning(
                        f"参考音频超出条数上限 {max_count}，忽略多余 {len(audio_paths) - max_count} 条"
                    )
                    audio_paths = audio_paths[:max_count]
                budget_items = prepare_reference_audio_budget_sync(
                    audio_paths, self.R2V_AUDIO_MAX_TOTAL_SECONDS
                )
                try:
                    for audio_item in budget_items:
                        success, cdn_url, error = upload_media_to_cdn_sync(audio_item['path'], self._config)
                        if success and cdn_url:
                            content.append({
                                "type": "audio_url",
                                "audio_url": {"url": cdn_url},
                                "role": "reference_audio"
                            })
                        else:
                            self.logger.warning(f"参考音频上传 CDN 失败，跳过: {error}")
                finally:
                    cleanup_prepared_reference_audio(budget_items)

        else:
            # ---- 未知模式，降级为首尾帧 ----
            self.logger.warning(f"未知的 image_mode: {img_mode}，降级为首尾帧模式")
            img_mode = ImageMode.FIRST_LAST_FRAME
            if not first_frame:
                return {
                    "success": False,
                    "error": "未找到可用的图片",
                    "error_type": "USER",
                    "retry": False
                }
            first_frame = self._resolve_image_path_with_face_mask(ai_tool, first_frame)
            success, processed_url, error = compress_and_upload_image_sync(
                first_frame, self._config, max_size_mb=10.0, is_local=True
            )
            if not success:
                return {
                    "success": False,
                    "error": f"处理图片失败: {error}",
                    "error_type": "USER",
                    "retry": False
                }
            if prompt:
                content.append({"type": "text", "text": prompt})
            content.append({
                "type": "image_url",
                "image_url": {"url": processed_url}
            })

        # 3. 构建 payload（所有模式通用）
        payload = {
            "model": self._model,
            "content": content
        }

        if extra_config.get('generate_audio') is not None:
            payload["generate_audio"] = extra_config['generate_audio']

        if extra_config.get('watermark') is not None:
            payload["watermark"] = extra_config['watermark']

        resolution = self._get_resolution_for_payload(extra_config)
        if resolution:
            payload["resolution"] = resolution

        ratio = extra_config.get('ratio') or ai_tool.ratio
        # 首帧/首尾帧模式（含未知模式降级为首尾帧）：输出比例跟随首帧图片，
        # 火山禁止显式传 ratio（400 InvalidParameter.TaskTypeConstraint），必须省略；
        # 文生视频无首帧图，必须保留 ratio
        if not is_text_to_video and img_mode in (ImageMode.FIRST_LAST_FRAME, ImageMode.FIRST_LAST_WITH_REF):
            ratio = None

        # Seedance 2.5 带参考视频为视频编辑任务：显式 omni_reference_task_type=edit
        # 使接口提交时提前校验参数限制（ratio 必须 adaptive、duration 必须 -1），
        # 消除 auto 自动判定错型导致的异步报错。判定入口与计价层共用同一函数。
        # edit 以「实际进入 content 的参考视频恰好 1 个」为准（火山 edit 要求
        # exactly one）：处理失败已在 MULTI_REFERENCE 分支 fail-fast，此处计数
        # 兜底 reference_video_raw 为纯分隔符等极端输入；多视频走 auto 判定，
        # 此时 ai_tool.duration 已是计价层吸附的视频总时长，计费一致。
        video_url_count = sum(1 for c in content if c.get("type") == "video_url")
        is_25_video_edit = (
            is_video_edit_billing_task(self.driver_type, reference_video_raw)
            and video_url_count == 1
        )
        if is_25_video_edit:
            payload["omni_reference_task_type"] = OMNI_REFERENCE_TASK_TYPE_EDIT
            payload["ratio"] = "adaptive"
            payload["duration"] = -1
            self.logger.info(
                f"视频编辑模式: omni_reference_task_type={OMNI_REFERENCE_TASK_TYPE_EDIT}, "
                "ratio=adaptive duration=-1"
            )
        else:
            if ratio:
                payload["ratio"] = ratio
            if ai_tool.duration:
                payload["duration"] = ai_tool.duration

        # 4. 模型可选生成参数（2.5 系列透传接口文档参数，基类为 no-op）
        self._apply_generation_params(payload, extra_config, is_video_edit=is_25_video_edit)

        self.logger.info(f"使用模型: {self._model}, driver_type: {self.driver_type}, 模式: {img_mode}, content 元素数: {len(content)}")

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._api_key}"
        }

        return self._apply_human_asset_pipeline({
            "url": f"{self._base_url}{self._create_task_path}",
            "method": "POST",
            "json": payload,
            "headers": headers,
            "timeout": self._timeout
        }, ai_tool)

    def build_check_query(self, project_id: str) -> Dict[str, Any]:
        """
        构建查询 Seedance 任务状态的请求参数
        """
        return {
            "url": f"{self._base_url}{self._query_task_path}/{project_id}",
            "method": "GET",
            "json": None,
            "headers": {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._api_key}"
            }
        }

    def submit_task(self, ai_tool) -> Dict[str, Any]:
        """
        提交 Seedance 图生视频任务
        异步 API - 返回 task_id 用于后续轮询
        """
        task_id = ai_tool.id

        try:
            # 1. 构建请求参数
            request_params = self.build_create_request(ai_tool)

            # build_create_request 可能返回错误（如图片处理失败）
            if "success" in request_params and not request_params["success"]:
                return request_params

            # 测试模式：返回mock数据，避免实际API调用和费用
            if self._test_mode_enabled:
                mock_project_id = f"test-{uuid.uuid4().hex[:8]}"
                self.logger.info(f"[TEST MODE] 返回模拟task_id: {mock_project_id}")
                return {
                    "success": True,
                    "project_id": mock_project_id
                }

            # 2. 发送请求
            try:
                result = self._request(
                    url=request_params["url"],
                    method=request_params["method"],
                    json=request_params["json"],
                    headers=request_params["headers"],
                    timeout=request_params.get("timeout", self._timeout)
                )
            except (ConnectionError, TimeoutError) as network_error:
                self.logger.warning(f"Network error during Seedance task submission: {str(network_error)}")
                return {
                    "success": False,
                    "error": "网络连接异常，请稍后重试",
                    "error_type": "USER",
                    "retry": True
                }

            # 3. 验证响应格式
            is_valid, error_msg = self._validate_submit_response(result)
            if not is_valid:
                from utils.content_moderation_error import is_content_moderation_user_message

                if "API 错误" in error_msg or is_content_moderation_user_message(error_msg):
                    return {
                        "success": False,
                        "error": error_msg,
                        "error_type": "USER",
                        "retry": False
                    }

                self._send_alert(
                    alert_type="INVALID_RESPONSE_FORMAT",
                    message=f"Seedance API 响应格式错误: {error_msg}",
                    context={"task_id": task_id, "response": result}
                )
                return {
                    "success": False,
                    "error": "服务异常，请联系技术支持",
                    "error_type": "SYSTEM",
                    "error_detail": error_msg,
                    "retry": False
                }

            # 4. 提取任务 ID
            project_id = result.get("id")
            if not project_id:
                return {
                    "success": False,
                    "error": "服务异常，请联系技术支持",
                    "error_type": "SYSTEM",
                    "error_detail": "Seedance API未返回任务ID",
                    "retry": False
                }

            return {
                "success": True,
                "project_id": project_id
            }

        except Exception as e:
            error_msg = str(e)
            self.logger.error(f"Seedance submit_task error: {error_msg}")
            self.logger.error(traceback.format_exc())

            # 网关 4xx 业务错误（内容审核/版权拦截等）优先转成 USER 友好文案：
            # 只 str(e) 会丢掉 response_body 里的真实原因，最终被兜底成
            # "服务异常，请联系技术支持"，用户与 Agent 都无法知道该换素材。
            moderation_error = build_submit_error_from_http_exception(
                e, driver_label="Seedance 任务提交"
            )
            if moderation_error:
                self.logger.warning(
                    f"Seedance 提交被内容审核拦截: "
                    f"{moderation_error.get('error_detail', '')}"
                )
                return moderation_error

            if "timeout" in error_msg.lower() or "connection" in error_msg.lower():
                return {
                    "success": False,
                    "error": "网络连接异常，请稍后重试",
                    "error_type": "USER",
                    "retry": True
                }

            self._send_alert(
                alert_type="UNEXPECTED_EXCEPTION",
                message=f"Seedance submit_task 异常: {error_msg}",
                context={"task_id": task_id, "traceback": traceback.format_exc()}
            )
            # 网关 4xx/5xx 的响应体含具体业务原因（如 model_not_found），拼入详情便于排障
            detail = error_msg
            response_body = getattr(e, "response_body", None)
            if isinstance(response_body, dict) and response_body:
                try:
                    detail = f"{error_msg} | 响应体: {json.dumps(response_body, ensure_ascii=False)[:500]}"
                except Exception:
                    pass
            return {
                "success": False,
                "error": "服务异常，请联系技术支持",
                "error_type": "SYSTEM",
                "error_detail": detail,
                "retry": False
            }

    def check_status(self, project_id: str) -> Dict[str, Any]:
        """
        检查 Seedance 任务状态
        status 映射: processing -> RUNNING, succeeded -> SUCCESS, failed -> FAILED
        """
        try:
            self.logger.info(f"Checking Seedance task status: project_id={project_id}")

            # 测试模式：返回mock数据，避免实际API调用
            if self._test_mode_enabled and self._mock_video_url:
                self.logger.info(f"[TEST MODE] 返回模拟视频结果: {self._mock_video_url}")
                return {
                    "status": "SUCCESS",
                    "result_url": self._mock_video_url
                }

            # 1. 构建请求并发送
            request_params = self.build_check_query(project_id)

            try:
                result = self._request(**request_params)
            except (ConnectionError, TimeoutError) as network_error:
                self.logger.warning(f"Network error during Seedance status check: {str(network_error)}")
                return {
                    "status": "RUNNING",
                    "message": "网络连接异常，稍后将重试"
                }

            self.logger.info(f"Seedance status API response: status={result.get('status')}")

            # 2. 验证响应格式
            is_valid, validation_error = self._validate_status_response(result)
            if not is_valid:
                self._send_alert(
                    alert_type="INVALID_RESPONSE_FORMAT",
                    message=f"Seedance check_status 响应格式错误: {validation_error}",
                    context={"project_id": project_id, "response": result}
                )
                return {
                    "status": "FAILED",
                    "error": "服务异常，请联系技术支持",
                    "error_type": "SYSTEM",
                    "error_detail": f"API响应格式错误: {validation_error}"
                }

            # 3. 映射状态
            status = self._map_task_status(result.get("status"))
            self._cleanup_assets_if_terminal(status)

            if status == "succeeded":
                video_url = result.get("content", {}).get("video_url")
                return {
                    "status": "SUCCESS",
                    "result_url": video_url
                }
            elif status == "failed":
                error_info = result.get("error", {})
                if isinstance(error_info, dict):
                    error_code = error_info.get("code", "")
                    error_msg = error_info.get("message", "任务失败")
                elif isinstance(error_info, str):
                    error_code = ""
                    error_msg = error_info
                else:
                    error_code = ""
                    error_msg = "任务失败"
                # 保留上游错误码（如 OutputAudioSensitiveContentDetected.PolicyViolation）：
                # 错误码是内容审核分类最可靠信号。与提交阶段 _validate_submit_response
                # 的 "API 错误 [code]: message" 格式一致，_normalize_failure_reason
                # 可经 _API_ERROR_CODE_RE 提取后改写为准确的用户文案
                if error_code:
                    error_msg = f"API 错误 [{error_code}]: {error_msg}"
                return {
                    "status": "FAILED",
                    "error": error_msg,
                    "error_type": "USER"
                }
            else:
                # running 或其他中间状态
                return {
                    "status": "RUNNING",
                    "message": "任务处理中..."
                }

        except Exception as e:
            self.logger.error(f"Unexpected exception in Seedance check_status: {str(e)}")
            self.logger.error(traceback.format_exc())

            self._send_alert(
                alert_type="UNEXPECTED_EXCEPTION",
                message=f"Seedance check_status 发生未预期异常: {str(e)}",
                context={"project_id": project_id, "traceback": traceback.format_exc()}
            )
            return {
                "status": "FAILED",
                "error": "服务异常，请联系技术支持",
                "error_type": "SYSTEM",
                "error_detail": f"未预期异常: {str(e)}"
            }


# ============ 具体模型实现类 ============

class Seedance15ProVolcengineV1Driver(SeedanceVolcengineV1Driver):
    """Seedance 1.5 Pro 图生视频驱动"""

    def __init__(self):
        super().__init__(driver_type=21, model_name="doubao-seedance-1-5-pro-251215", impl_name=DriverImplementation.SEEDANCE_1_5_PRO_VOLCENGINE_V1)


class Seedance20FastVolcengineV1Driver(SeedanceVolcengineV1Driver):
    """Seedance 2.0 Fast 图生视频驱动"""

    def __init__(self):
        super().__init__(driver_type=22, model_name="doubao-seedance-2-0-fast-260128", impl_name=DriverImplementation.SEEDANCE_2_0_FAST_VOLCENGINE_V1)


class Seedance20VolcengineV1Driver(SeedanceVolcengineV1Driver):
    """Seedance 2.0 图生视频驱动"""

    def __init__(self):
        super().__init__(driver_type=23, model_name="doubao-seedance-2-0-260128", impl_name=DriverImplementation.SEEDANCE_2_0_VOLCENGINE_V1)


class Seedance20MiniVolcengineV1Driver(SeedanceVolcengineV1Driver):
    """Seedance 2.0 Mini 图生视频驱动"""

    def __init__(self):
        super().__init__(driver_type=31, model_name="doubao-seedance-2-0-mini-260615", impl_name=DriverImplementation.SEEDANCE_2_0_MINI_VOLCENGINE_V1)


class Seedance25VolcengineV1Driver(SeedanceVolcengineV1Driver):
    """
    Seedance 2.5 全模态视频驱动

    接口与 2.0 系列完全兼容（content 数组结构、role 取值、状态轮询一致），
    仅 model_name 不同。2.5 额外支持：
    - 纯音频输入（无图无视频，仅参考音频）
    - 最多 30 张参考图 / 10 个参考视频 / 10 段参考音频
    - 参考音频总时长 ≤30s（2.0 系列为 ≤15s）
    - 视频时长 [4, 30]s 或 -1（官方 duration 参数下限 4s；文档中「2~30s」
      指参考素材时长限制，2/3s 输出档实测被 API 拒绝，已收回）
    支持分辨率 480P / 720P / 1080P（不支持 4K）。
    """

    R2V_AUDIO_MAX_TOTAL_SECONDS = SEEDANCE_2_5_AUDIO_MAX_TOTAL_DURATION
    R2V_AUDIO_MAX_COUNT = 10

    def __init__(self):
        super().__init__(
            driver_type=TaskTypeId.SEEDANCE_2_5_IMAGE_TO_VIDEO,
            model_name="doubao-seedance-2-5-260628",
            impl_name=DriverImplementation.SEEDANCE_2_5_VOLCENGINE_V1,
        )

    def _apply_generation_params(self, payload: Dict[str, Any], extra_config: Dict[str, Any],
                                 is_video_edit: bool = False) -> None:
        """
        2.5 / 2.5 Flash 可选生成参数透传（Seedance 2.5 Flash 接口文档 3.1 节）。

        全部来自 extra_config，白名单校验，非法值告警后忽略（不 fail 任务，
        与 generate_audio / watermark 同风格）：
        - output_format: mp4 / mov（缺省 mp4，mov 适用于后期制作）
        - bitrate_mode: standard / high
        - web_search: 真值 → tools=[{"type": "web_search"}]（联网搜索）
        - omni_reference_task_type: auto / reference / edit / extend 显式指定；
          显式 edit 同样强制 ratio=adaptive、duration=-1（接口对 edit 的约束）。
          与自动 edit 判定（is_video_edit）冲突时以自动判定为准：计费层按
          VIDEO_EDIT_BILLING_TASK_TYPES 同源计费，显式值不可绕过（否则会出现
          「API 按 edit 下发、算力按用户时长扣」的错位）。
        """
        output_format = str(extra_config.get(IMAGE_OUTPUT_FORMAT_EXTRA_CONFIG_KEY) or "").strip().lower()
        if output_format:
            if output_format in SEEDANCE_VALID_OUTPUT_FORMATS:
                payload["output_format"] = output_format
            else:
                self.logger.warning(
                    f"无效的 output_format 值: {output_format}，有效值: {SEEDANCE_VALID_OUTPUT_FORMATS}，已忽略"
                )

        bitrate_mode = str(extra_config.get(VIDEO_BITRATE_MODE_EXTRA_CONFIG_KEY) or "").strip().lower()
        if bitrate_mode:
            if bitrate_mode in SEEDANCE_VALID_BITRATE_MODES:
                payload["bitrate_mode"] = bitrate_mode
            else:
                self.logger.warning(
                    f"无效的 bitrate_mode 值: {bitrate_mode}，有效值: {SEEDANCE_VALID_BITRATE_MODES}，已忽略"
                )

        if extra_config.get(WEB_SEARCH_EXTRA_CONFIG_KEY):
            payload["tools"] = [{"type": "web_search"}]

        explicit_type = str(extra_config.get(OMNI_REFERENCE_TASK_TYPE_EXTRA_CONFIG_KEY) or "").strip().lower()
        if explicit_type and explicit_type not in SEEDANCE_VALID_OMNI_REFERENCE_TASK_TYPES:
            self.logger.warning(
                f"无效的 omni_reference_task_type 值: {explicit_type}，"
                f"有效值: {SEEDANCE_VALID_OMNI_REFERENCE_TASK_TYPES}，已忽略"
            )
            explicit_type = None

        if is_video_edit:
            # 自动判定命中视频编辑（恰 1 个参考视频 + 计费任务类型）：基类已下发
            # omni_reference_task_type=edit / ratio=adaptive / duration=-1，
            # 显式冲突值不得覆盖（驱动下发与计价层必须同源）
            if explicit_type and explicit_type != OMNI_REFERENCE_TASK_TYPE_EDIT:
                self.logger.warning(
                    f"显式 omni_reference_task_type={explicit_type} 与视频编辑判定冲突，"
                    "以 edit 为准（驱动下发与计价层同源）"
                )
            return

        if explicit_type and explicit_type != OMNI_REFERENCE_TASK_TYPE_AUTO:
            payload["omni_reference_task_type"] = explicit_type
            if explicit_type == OMNI_REFERENCE_TASK_TYPE_EDIT:
                # 显式 edit（自动判定未命中）：同样受接口约束，强制 adaptive / -1
                payload["ratio"] = "adaptive"
                payload["duration"] = -1


class Seedance25FlashVolcengineV1Driver(Seedance25VolcengineV1Driver):
    """
    Seedance 2.5 Flash 全模态视频驱动（2026-11-12 发布）

    接口与 2.5 完全兼容（content 数组结构、role 取值、状态轮询一致），
    仅 model_name 不同。与 2.5 的差异：
    - 生成速度约 2 倍，官方价 46 元/百万 tokens（文生/图生，不含视频输入）
    - 仅 480P / 720P（不支持 1080P，配置层不含该档位）
    - 单次最多 10 个参考（配置层 max_multi_ref_images=10）
    - 视频时长 [4, 30]s 或 -1（与 2.5 一致，官方下限 4s，2/3s 档实测被 API 拒绝）
    - 视频编辑（omni_reference_task_type=edit）与 2.5 同一判定/计费入口
      （VIDEO_EDIT_BILLING_TASK_TYPES 含本任务类型）
    - 可选生成参数经 extra_config 透传（_apply_generation_params 钩子继承 2.5）：
      output_format(mp4/mov) / bitrate_mode(standard/high) / web_search /
      omni_reference_task_type(reference/extend/edit 显式指定)
    """

    def __init__(self):
        SeedanceVolcengineV1Driver.__init__(
            self,
            driver_type=TaskTypeId.SEEDANCE_2_5_FLASH_IMAGE_TO_VIDEO,
            model_name="doubao-seedance-2-5-flash-261115",
            impl_name=DriverImplementation.SEEDANCE_2_5_FLASH_VOLCENGINE_V1,
        )


class Seedance26VolcengineV1Driver(Seedance25VolcengineV1Driver):
    """
    Seedance 2.6 全模态视频驱动（doubao-seedance-2-6-261215）

    接口与 2.5 完全兼容（content 数组结构、role 取值、状态轮询一致），仅 model_name 不同。
    与 2.5 的差异：
    - 支持 720P / 1080P / 4K（官方不支持 480P，配置层档位不含 480P）
    - 参考素材上限 30 图 / 10 视频 / 10 音频，参考音频与视频总时长 ≤30s
    - 视频时长 [4, 30]s 或 -1（与 2.5 一致，官方下限 4s）
    - 视频编辑（omni_reference_task_type=edit）与 2.5 同一判定/计费入口
      （VIDEO_EDIT_BILLING_TASK_TYPES 含 Task 66）
    - 可选生成参数复用 2.5 钩子（output_format / web_search / omni_reference_task_type），
      但不下发 bitrate_mode：官方创建视频生成任务 API 参数表已无该参数
    """

    R2V_AUDIO_MAX_TOTAL_SECONDS = SEEDANCE_2_5_AUDIO_MAX_TOTAL_DURATION
    R2V_AUDIO_MAX_COUNT = 10

    def __init__(self):
        SeedanceVolcengineV1Driver.__init__(
            self,
            driver_type=TaskTypeId.SEEDANCE_2_6_IMAGE_TO_VIDEO,
            model_name="doubao-seedance-2-6-261215",
            impl_name=DriverImplementation.SEEDANCE_2_6_VOLCENGINE_V1,
        )

    def _apply_generation_params(self, payload: Dict[str, Any], extra_config: Dict[str, Any],
                                 is_video_edit: bool = False) -> None:
        """
        2.6 可选生成参数：复用 2.5 钩子后剔除 bitrate_mode。

        官方《创建视频生成任务 API》参数表已无 bitrate_mode（output_format / web_search /
        omni_reference_task_type 仍在），下发会被上游判非法参数，故一律不下发；
        用户显式传入时仅告警忽略，不 fail 任务。
        """
        super()._apply_generation_params(payload, extra_config, is_video_edit=is_video_edit)
        if payload.pop("bitrate_mode", None) is not None:
            self.logger.warning(
                "Seedance 2.6 创建任务接口参数表已无 bitrate_mode，已忽略该参数"
            )


class Seedance26FlashVolcengineV1Driver(Seedance26VolcengineV1Driver):
    """
    Seedance 2.6 Flash 全模态视频驱动（doubao-seedance-2-6-flash-261215）

    接口与 2.6 完全兼容，仅 model_name 不同。与 2.6 的差异：
    - 火山直连支持 480P / 720P / 1080P（不支持 4K）
    - 参考素材上限 10 图 / 5 视频 / 5 音频，参考音频与视频总时长 ≤30s
      （参考音频条数上限由 R2V_AUDIO_MAX_COUNT=5 约束）
    - 视频编辑与可选参数判定同 2.6（VIDEO_EDIT_BILLING_TASK_TYPES 含 Task 67；
      同样不下发 bitrate_mode）
    """

    R2V_AUDIO_MAX_TOTAL_SECONDS = SEEDANCE_2_5_AUDIO_MAX_TOTAL_DURATION
    R2V_AUDIO_MAX_COUNT = 5

    def __init__(self):
        SeedanceVolcengineV1Driver.__init__(
            self,
            driver_type=TaskTypeId.SEEDANCE_2_6_FLASH_IMAGE_TO_VIDEO,
            model_name="doubao-seedance-2-6-flash-261215",
            impl_name=DriverImplementation.SEEDANCE_2_6_FLASH_VOLCENGINE_V1,
        )
