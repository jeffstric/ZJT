"""
MiniMax H3 标准图生视频（FL2VA）仙宫云自托管 v1

对应 RunningHub webapp 2086436470516174849（支持音频的加速效果不佳的 H3 图生视频
工作流，标准图生视频/首尾帧）的自托管迁移版。与参考生 ref2v（MiniMaxH3ReferenceToVideo
单一超级节点）不同，FL2VA 系走 RunningHub 开源的 RHMiniMaxH3FL2VA* 节点族：

  加载器（模型/双 VAE/Qwen3-VL 文本编码器）
    → 首尾帧条件（RHMiniMaxH3FL2VAFirstFrameCondition，尾帧可选）
    → Target（时长/宽高）→ EmptyAVLatent → FL2VAEncode（提示词编码）
    → DualSigmaSampler（音视频双 sigma 采样）→ DecodeAV → VHS_VideoCombine

与 RunningHub 注入口径的映射：
  - 143.text=提示词（CR Text 换成核心 PrimitiveStringMultiline，语义等价少一个插件依赖）
  - 114.image=首帧；145.image=尾帧（无尾帧任务移除节点 + 5.last_frame 引用）
  - 115.megapixels/aspect_ratio=分辨率比例 → 改为直写 6.width/height 字面量
    （24G 显存安全档位表与 ref2v 一致：480p 0.41MP / 720p 0.90MP）
  - 136.value=时长 → 保留同 id 节点改为 PrimitiveFloat（INTConstant+SimpleMath+
    直通链合并，语义等价少两个插件依赖）；4-10s 钳制与 RunningHub 驱动一致

依赖（镜像需安装，见 docs/video/xiangongyun_h3_workflows.md）：
  RHMiniMaxH3FL2VA 节点包 + FL2VA 系模型（UNET/双 VAE/Qwen3-VL int8_convrot）
"""
import copy
from typing import Any, Dict, Optional, Tuple

from config.unified_config import DriverImplementation, TaskTypeId

from .base_video_driver import ImageMode
from .xiangongyun_comfy_base_driver import XiangongyunComfyBaseDriver

_TEMPLATE_FILENAME = "minimax_h3_xiangongyun_i2v_api.json"


class MinimaxH3I2vXiangongyunV1Driver(XiangongyunComfyBaseDriver):
    """MiniMax H3 标准图生视频（仙宫云自托管 ComfyUI，FL2VA 首尾帧工作流）"""

    _TEMPLATE_FILENAME = _TEMPLATE_FILENAME

    def __init__(self):
        super().__init__(
            driver_name=DriverImplementation.MINIMAX_H3_I2V_XIANGONGYUN_V1,
            driver_type=TaskTypeId.MINIMAX_H3_IMAGE_TO_VIDEO,
        )

    def validate_input_compatibility(self, ai_tool) -> Tuple[bool, Optional[str]]:
        """FL2VA 图生视频必须至少 1 张首帧图（与 RunningHub 驱动口径一致）"""
        image_info = self.get_all_images_by_mode(ai_tool)
        has_first = bool(image_info.get('first_frame')) or bool(image_info.get('reference_images'))
        if not has_first:
            return False, f"{self._PROVIDER_LABEL}图生视频任务需要至少1张首帧图片"
        return True, None

    def _prepare_materials(self, ai_tool, extra_config: Dict[str, Any]) -> Dict[str, Any]:
        """图片模式解析与 RunningHub i2v 驱动一致（尾帧可选，多余参考图告警丢弃）"""
        image_info = self.get_all_images_by_mode(ai_tool)
        img_mode = image_info['mode']
        first_image_path = None
        last_image_path = None

        if img_mode == ImageMode.FIRST_LAST_FRAME:
            first_image_path = image_info['first_frame']
            last_image_path = image_info['last_frame']  # 可能为 None
        elif img_mode == ImageMode.MULTI_REFERENCE:
            reference_images = image_info['reference_images']
            if reference_images:
                first_image_path = reference_images[0]
                if len(reference_images) >= 2:
                    last_image_path = reference_images[1]
                if len(reference_images) > 2:
                    self.logger.warning(f"{self._PROVIDER_LABEL}图生视频最多支持首尾帧2张图，已忽略多余的参考图")
        elif img_mode == ImageMode.FIRST_LAST_WITH_REF:
            first_image_path = image_info['first_frame']
            last_image_path = image_info['last_frame']
            if image_info['reference_images']:
                self.logger.warning(f"{self._PROVIDER_LABEL}图生视频不支持首尾帧+参考图模式，已忽略参考图")

        if not first_image_path:
            return {
                "failure": {
                    "success": False,
                    "error": f"{self._PROVIDER_LABEL}图生视频任务需要至少1张首帧图片",
                    "error_type": "USER",
                    "retry": False,
                }
            }

        # 提示词：优先使用 pipeline 优化结果（I2VA/FL2VA 改写），原文备份在 extra_config
        prompt_meta = extra_config.get("h3_prompt_optimize") if isinstance(extra_config, dict) else None
        if isinstance(prompt_meta, dict) and prompt_meta.get("optimized_prompt"):
            prompt_text = str(prompt_meta.get("optimized_prompt") or "")
        else:
            prompt_text = ai_tool.prompt or ""

        duration = self._clamp_duration(ai_tool)
        ratio = getattr(ai_tool, "ratio", None) or "9:16"
        self.logger.info(
            f"{self._PROVIDER_LABEL}图生视频请求: duration=%ss ratio=%s has_last_frame=%s prompt_len=%s",
            duration, ratio, bool(last_image_path), len(prompt_text),
        )
        return {
            "context": {
                "prompt_text": prompt_text,
                "duration": duration,
                "ratio": ratio,
                # 尾帧空槽用 "" 占位：不上传，图构建移除节点 145 与 5.last_frame 引用
                "image_paths": [first_image_path, last_image_path or ""],
                "audio_paths": [],
            }
        }

    def _build_submission_graph(self, ctx: Dict[str, Any]) -> Dict[str, Any]:
        uploaded = ctx["uploaded"]
        graph = copy.deepcopy(self._load_template()["nodes"])
        graph["114"]["inputs"]["image"] = uploaded["image_0"]

        if uploaded.get("image_1"):
            graph["145"]["inputs"]["image"] = uploaded["image_1"]
        else:
            # 无尾帧：移除 LoadImage 145 + 5.last_frame 引用（可选输入缺省 = 仅首帧模式）
            graph.pop("145", None)
            graph["5"]["inputs"].pop("last_frame", None)

        graph["136"]["inputs"]["value"] = float(ctx["duration"])
        graph["143"]["inputs"]["value"] = ctx["prompt_text"]

        width, height = self._resolve_dimensions(ctx["extra_config"], ctx["ratio"])
        graph["6"]["inputs"]["width"] = int(width)
        graph["6"]["inputs"]["height"] = int(height)
        return graph
