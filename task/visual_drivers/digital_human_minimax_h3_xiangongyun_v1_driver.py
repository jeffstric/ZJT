"""
MiniMax H3 数字人固定镜头 仙宫云自托管 v1

对应 RunningHub webapp 2111473047642398722（h3数字人固定镜头，锁镜头版）的自托管
迁移版。核心机制与 RunningHub 版一致：

  - 人台图 209 → ImageResizeKJv2 195（最长边 213，等比缩放 + 32 对齐）
    → 247.ref_image_0，且 247.width/height 直接取自缩放结果（成片跟随图片比例）
  - 音频 215 → AudioCrop 224（按 开始说话秒数 ~ 开始+时长 裁剪）
  - SoundFlow_GetLength 217 读裁剪后音频实长 → 132 → 131 折算帧数 → 247.length
    （成片时长严格等于音频实长，保证口型同步）
  - VRGDG_MiniMaxH3AudioDrive 172 用音频 latent 驱动 247 输出的口型
  - 214.value 动作提示词（integrated_multimodal_description 格式，prepare 侧 VL 生成）

与 RunningHub 版的实现差异（语义等价）：
  - AudioCrop 的 start/end 不再走 Any To String + MathExpression 链（comfy-mtb 依赖），
    驱动直写字符串秒数：start=str(开始秒数)、end=str(开始秒数+时长)
  - 生成秒数 212 节点随之移除（仅被裁剪终点使用）
  - AILab_QwenVL 图片描述链在原 webapp 中即为死代码（SetNode 无消费者），不迁移

模型依赖：minimax_h3_ref2va_int8_convrot.safetensors（非 pruned ref2va DiT，源
webapp 原值）。不可换成 pruned 版——2026-11-25 实测换成 pruned 后流程照样跑完出片，
但成片画面冻结（数字人不说话），见 docs/video/xiangongyun_h3_workflows.md 第五节。
EasyCache 为新版 ComfyUI 核心节点。
"""
import copy
from typing import Any, Dict, Optional, Tuple

from config.unified_config import DriverImplementation, TaskTypeId

from .xiangongyun_comfy_base_driver import XiangongyunComfyBaseDriver

_TEMPLATE_FILENAME = "minimax_h3_xiangongyun_dh_api.json"

# 与 RunningHub 数字人驱动同口径（SUPPORTED_MAX_EDGES / DEFAULT_* / SUPPORTED_DURATIONS）
SUPPORTED_MAX_EDGES = {720, 1280, 1920}
DEFAULT_MAX_EDGE = 1280
DEFAULT_DURATION = 10
MIN_DURATION = 4
MAX_DURATION = 15
DEFAULT_START_SECOND = 0


class DigitalHumanMinimaxH3XiangongyunV1Driver(XiangongyunComfyBaseDriver):
    """
    MiniMax H3 数字人固定镜头（仙宫云自托管 ComfyUI，音频驱动口型工作流）

    时长参数（ai_tool.duration）仅用于音频裁剪终点；成片实际时长由裁剪后音频实长
    决定（SoundFlow_GetLength → 帧数），与 RunningHub 版一致。
    """

    _TEMPLATE_FILENAME = _TEMPLATE_FILENAME

    def __init__(self):
        super().__init__(
            driver_name=DriverImplementation.DIGITAL_HUMAN_MINIMAX_H3_XIANGONGYUN_V1,
            driver_type=TaskTypeId.DIGITAL_HUMAN_MINIMAX_H3,
        )

    def _clamp_duration(self, ai_tool) -> int:
        """数字人口径：非法/越界时长回退默认 10（与 RunningHub 驱动一致，不钳到边界）"""
        try:
            duration = int(ai_tool.duration or DEFAULT_DURATION)
        except (TypeError, ValueError):
            duration = DEFAULT_DURATION
        if not (MIN_DURATION <= duration <= MAX_DURATION):
            self.logger.warning(f"不支持的时长 {duration}，回退到默认 {DEFAULT_DURATION}")
            return DEFAULT_DURATION
        return duration

    def _resolve_max_edge(self, extra_config: Dict[str, Any]) -> int:
        # 优先 max_edge；否则从 resolution（480P/720P/1080P）映射
        raw = extra_config.get("max_edge")
        if raw is None or raw == "":
            resolution = str(
                extra_config.get("resolution")
                or extra_config.get("video_resolution")
                or ""
            ).strip().upper()
            res_map = {"480P": 720, "720P": 1280, "1080P": 1920}
            raw = res_map.get(resolution, DEFAULT_MAX_EDGE)
        try:
            max_edge = int(raw)
        except (TypeError, ValueError):
            max_edge = DEFAULT_MAX_EDGE
        if max_edge not in SUPPORTED_MAX_EDGES:
            self.logger.warning(f"不支持的最长边 {max_edge}，回退到默认 {DEFAULT_MAX_EDGE}")
            return DEFAULT_MAX_EDGE
        return max_edge

    def _resolve_start_second(self, extra_config: Dict[str, Any]) -> int:
        raw = extra_config.get("start_second", DEFAULT_START_SECOND)
        try:
            start_second = int(raw)
        except (TypeError, ValueError):
            start_second = DEFAULT_START_SECOND
        if start_second < 0:
            start_second = DEFAULT_START_SECOND
        return start_second

    def validate_input_compatibility(self, ai_tool) -> Tuple[bool, Optional[str]]:
        """数字人固定镜头必须有人台图与驱动音频（缺失属于确定性用户错误）"""
        image_path = self._resolve_image_path(ai_tool)
        audio_path = self._resolve_audio_path(ai_tool)
        if not image_path:
            return False, f"{self._PROVIDER_LABEL}数字人任务需要人台/人物图片"
        if not audio_path:
            return False, f"{self._PROVIDER_LABEL}数字人任务需要驱动音频（语音或歌曲）"
        return True, None

    @staticmethod
    def _resolve_image_path(ai_tool) -> str:
        image_path = getattr(ai_tool, "image_path", None) or ""
        if "," in image_path:
            image_path = image_path.split(",")[0].strip()
        return str(image_path).strip()

    @staticmethod
    def _resolve_audio_path(ai_tool) -> str:
        # 与 RunningHub 驱动同口径：audio_path 优先，message 兜底
        return str(getattr(ai_tool, "audio_path", None) or getattr(ai_tool, "message", None) or "").strip()

    def _prepare_materials(self, ai_tool, extra_config: Dict[str, Any]) -> Dict[str, Any]:
        image_path = self._resolve_image_path(ai_tool)
        audio_path = self._resolve_audio_path(ai_tool)
        if not image_path:
            return {
                "failure": {
                    "success": False,
                    "error": f"{self._PROVIDER_LABEL}数字人任务需要人台/人物图片",
                    "error_type": "USER",
                    "retry": False,
                }
            }
        if not audio_path:
            return {
                "failure": {
                    "success": False,
                    "error": f"{self._PROVIDER_LABEL}数字人任务需要驱动音频（语音或歌曲）",
                    "error_type": "USER",
                    "retry": False,
                }
            }

        duration = self._clamp_duration(ai_tool)
        max_edge = self._resolve_max_edge(extra_config)
        start_second = self._resolve_start_second(extra_config)
        end_time = start_second + duration

        self.logger.info(
            f"{self._PROVIDER_LABEL}数字人请求: duration=%ss start=%ss max_edge=%s prompt_len=%s",
            duration, start_second, max_edge, len(ai_tool.prompt or ""),
        )
        return {
            "context": {
                "prompt_text": ai_tool.prompt or "",
                "duration": duration,
                "image_paths": [image_path],
                "audio_paths": [audio_path],
                # 数字人专有：裁剪区间与最长边（图构建阶段消费）
                "max_edge": max_edge,
                "start_time": str(start_second),
                "end_time": str(end_time),
            }
        }

    def _build_submission_graph(self, ctx: Dict[str, Any]) -> Dict[str, Any]:
        uploaded = ctx["uploaded"]
        graph = copy.deepcopy(self._load_template()["nodes"])
        graph["209"]["inputs"]["image"] = uploaded["image_0"]
        graph["215"]["inputs"]["audio"] = uploaded["audio_0"]
        graph["214"]["inputs"]["value"] = ctx["prompt_text"]
        graph["213"]["inputs"]["value"] = int(ctx["max_edge"])
        graph["224"]["inputs"]["start_time"] = ctx["start_time"]
        graph["224"]["inputs"]["end_time"] = ctx["end_time"]
        return graph
