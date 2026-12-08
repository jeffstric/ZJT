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

提交/轮询/转存机制由 XiangongyunComfyBaseDriver 提供（i2v/kfref/数字人实现方共用），
本文件只保留参考生特有的素材解析与图构建。

实测口径（2026-11-12 v2 复测，temp/xgy_v2_audio.mp4）：
  - 首帧锁定：ref_image_0 + prompt "<Picture 1> is the EXACT starting key frame"
    → 第 0 帧与输入图几乎像素级一致
  - 音色参考：ref_audio 必须真人语音，正弦波等无效参考会导致音频分支空输出
  - 无字幕：prompt 尾部加 "Strictly no subtitles..." 可压制字幕烧录
"""
import copy
import json
import re
from typing import Any, Dict, Optional, Tuple

from config.unified_config import DriverImplementation, TaskTypeId
from task.pipeline_drivers.h3_prompt_optimize_util import (
    has_quoted_dialogue,
    h3_slot_source_prompt,
)

from .base_video_driver import ImageMode
from .xiangongyun_comfy_base_driver import XiangongyunComfyBaseDriver

# ===== 工作流图模板（task/visual_drivers/templates/，与镜像内环境配套，勿单独改图） =====
_TEMPLATE_FILENAME = "minimax_h3_xiangongyun_ref2v_api.json"

# 素材槽位上限（与 RunningHub/AutoDL 参考生口径一致）
MAX_REFERENCE_IMAGES = 9
MAX_REFERENCE_AUDIOS = 3
MAX_REFERENCE_VIDEOS = 3

# 注入侧写进提示词尾部的音色说明句（与 RunningHub/AutoDL 参考生驱动同源兜底剥除逻辑）
_VOICE_NOTE_LINE_RE = re.compile(r"\n*参考音频说明：[^\n]*")


class MinimaxH3ReferenceXiangongyunV1Driver(XiangongyunComfyBaseDriver):
    """
    MiniMax H3 参考生视频（仙宫云自托管 ComfyUI，原生 ref2v 工作流）

    素材槽位：参考图 0（必填）~8、参考音频 0~2（无对白镜头自动跳过音频，口径同
    RunningHub/AutoDL 参考生驱动）、参考视频 0~2（无视频参考任务的槽位自动摘除）。
    实例生命周期由 xiangongyun_instance_manager 托管（任务到达开机、空闲 10 分钟关机）。
    """

    _TEMPLATE_FILENAME = _TEMPLATE_FILENAME
    _TEMPLATE_IMAGE_SLOTS = ("137", "156", "187", "190", "191", "192")
    _TEMPLATE_AUDIO_SLOTS = ("157",)
    _TEMPLATE_VIDEO_SLOTS = ("196", "197", "198")

    def __init__(self):
        super().__init__(
            driver_name=DriverImplementation.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1,
            driver_type=TaskTypeId.MINIMAX_H3_REFERENCE_TO_VIDEO,
        )

    # ==================== 素材解析 ====================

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
                f"{self._PROVIDER_LABEL}参考生视频最多支持{MAX_REFERENCE_AUDIOS}个参考音频，已忽略多余的音频"
            )
            audios = audios[:MAX_REFERENCE_AUDIOS]

        llm_flag = prompt_meta.get("has_dialogue") if isinstance(prompt_meta, dict) else None
        has_dialogue = llm_flag if isinstance(llm_flag, bool) else has_quoted_dialogue(
            h3_slot_source_prompt(extra_config, getattr(ai_tool, "prompt", None) or "")
        )
        if audios and not has_dialogue:
            self.logger.info(
                f"{self._PROVIDER_LABEL}参考生视频镜头无对白（has_dialogue={llm_flag}），跳过 {len(audios)} 个参考音频"
            )
            audios = []
        if not has_dialogue and "参考音频说明" in prompt_text:
            prompt_text = _VOICE_NOTE_LINE_RE.sub("", prompt_text).strip()
            self.logger.info(f"{self._PROVIDER_LABEL}参考生视频无对白，已剥除提示词中的参考音频说明句")

        return prompt_text, audios

    # ==================== 输入兼容性 ====================

    def validate_input_compatibility(self, ai_tool) -> Tuple[bool, Optional[str]]:
        """参考生工作流已支持参考视频槽（ref_videos 0~2），视频素材不再判不兼容"""
        return True, None

    # ==================== 素材与图构建 ====================

    def _prepare_materials(self, ai_tool, extra_config: Dict[str, Any]) -> Dict[str, Any]:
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
                "failure": {
                    "success": False,
                    "error": f"{self._PROVIDER_LABEL}参考生视频任务需要至少1张参考图",
                    "error_type": "USER",
                    "retry": False,
                }
            }
        reference_images = reference_images[:MAX_REFERENCE_IMAGES]
        prompt_text, audios = self._resolve_prompt_and_audios(ai_tool, extra_config)
        videos = self._split_reference_paths(self.get_video_path(ai_tool))
        if len(videos) > MAX_REFERENCE_VIDEOS:
            self.logger.warning(
                f"{self._PROVIDER_LABEL}参考生视频最多支持{MAX_REFERENCE_VIDEOS}个参考视频，已忽略多余的视频"
            )
            videos = videos[:MAX_REFERENCE_VIDEOS]
        return {
            "context": {
                "prompt_text": prompt_text,
                "duration": self._clamp_duration(ai_tool),
                "ratio": getattr(ai_tool, "ratio", None) or '9:16',
                "image_paths": list(reference_images),
                "audio_paths": list(audios),
                "video_paths": list(videos),
            }
        }

    def _build_graph(
        self, prompt_text: str, duration: int, extra_config: Dict[str, Any], ratio: str,
        image_names: list, audio_names: list, video_names: Optional[list] = None,
    ) -> Dict[str, Any]:
        """
        模板打补丁生成提交图：

        - 节点 132：时长（秒）→ ComfyMathExpression 131 折算帧数
        - 节点 138：提示词（pipeline 优化结果优先，见 _resolve_prompt_and_audios）
        - 节点 136：width/height 直接写字面量（绕过 ResolutionSelector 的 UI combo 字符串）
        - 参考图/参考音频/参考视频槽位：见 XiangongyunComfyBaseDriver._patch_media_slots
        """
        graph = copy.deepcopy(self._load_template()["nodes"])
        graph["132"]["inputs"]["value"] = float(duration)
        graph["138"]["inputs"]["value"] = prompt_text

        width, height = self._resolve_dimensions(extra_config, ratio)
        main_inputs = graph["136"]["inputs"]
        main_inputs["width"] = int(width)
        main_inputs["height"] = int(height)

        self._patch_media_slots(graph, main_inputs, image_names, audio_names, video_names)
        return graph

    def _build_submission_graph(self, ctx: Dict[str, Any]) -> Dict[str, Any]:
        """基类提交钩子：按上传结果还原槽位文件名列表后复用 _build_graph。"""
        uploaded = ctx["uploaded"]
        image_names = [
            uploaded.get(f"image_{idx}", "")
            for idx in range(len(ctx.get("image_paths") or []))
        ]
        audio_names = [
            uploaded.get(f"audio_{idx}", "")
            for idx in range(len(ctx.get("audio_paths") or []))
        ]
        video_names = [
            uploaded.get(f"video_{idx}", "")
            for idx in range(len(ctx.get("video_paths") or []))
        ]
        return self._build_graph(
            prompt_text=ctx["prompt_text"],
            duration=ctx["duration"],
            extra_config=ctx["extra_config"],
            ratio=ctx["ratio"],
            image_names=image_names,
            audio_names=audio_names,
            video_names=video_names,
        )
