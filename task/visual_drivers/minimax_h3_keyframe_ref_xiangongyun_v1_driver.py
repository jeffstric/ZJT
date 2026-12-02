"""
MiniMax H3 首帧参考混合生视频 仙宫云自托管 v1

对应 RunningHub webapp 2108549232725680129（全能参考+首帧+音频）的自托管迁移版，
模板为原生 27 节点 ref2v API 图 + ref_audio_1 第二音频槽接线（188）。

槽位语义（与 RunningHub 首帧参考混合驱动代码行为一致，见
assign_h3_keyframe_ref_pictures：首帧固定 P1、尾帧固定 P6）：
  - node 137  Picture 1：精确起始关键帧；没有首帧时是第一张参考，或空
  - node 156/187/190/191  Picture 2~5：角色/场景/道具参考，永远不是尾帧
  - node 192  Picture 6：精确结束关键帧；没有尾帧时是普通参考，或空
  - node 157  Audio 1；node 188  Audio 2；无台词时两路音频都不上传（音色参考必须绑台词）
  - node 138  优化后的提示词；node 132  时长（秒）；136.width/height 直写字面量

差异说明：RunningHub 版时长 4-15s 由上游 webapp 保障；仙宫云 24G 显存与 ref2v
同一张图，收窄到 4-10s（口径同 minimax_h3_reference_xiangongyun_v1）。
"""
import copy
import re
from typing import Any, Dict, Optional, Tuple

from config.constant import MAX_VOICE_REFERENCE_AUDIOS
from config.unified_config import DriverImplementation, TaskTypeId
from task.pipeline_drivers.h3_prompt_optimize_util import (
    assign_h3_keyframe_ref_pictures,
    has_quoted_dialogue,
    h3_slot_source_prompt,
)

from .minimax_h3_reference_runninghub_v1_driver import _VOICE_NOTE_LINE_RE
from .xiangongyun_comfy_base_driver import XiangongyunComfyBaseDriver

_TEMPLATE_FILENAME = "minimax_h3_xiangongyun_kfref_api.json"

# 混合 webapp 的 6 个图片节点（P1~P6）与 2 个音频节点，与 RunningHub 版注入点一一对应
_PICTURE_NODE_IDS = ("137", "156", "187", "190", "191", "192")
_AUDIO_NODE_IDS = ("157", "188")

# 优化结果里的音频绑定声明（<Audio 1> / <Audio 2>）：声明几路上传几路
_AUDIO_DECL_RE = re.compile(r"<Audio\s*([0-9]+)>")


def _declared_audio_count(prompt_text: str) -> int:
    matches = _AUDIO_DECL_RE.findall(prompt_text or "")
    return max((int(m) for m in matches), default=0)


class MinimaxH3KeyframeRefXiangongyunV1Driver(XiangongyunComfyBaseDriver):
    """
    MiniMax H3 首帧参考混合生视频（仙宫云自托管 ComfyUI，原生 kfref 工作流）

    挂载在类型 37 参考生实现方链：提示词点名首尾帧时锁帧（KFRef 变体）、没点名时
    全参考图（Ref2VA 变体），与 RunningHub 混合 webapp 同构。无参考视频槽。
    """

    _TEMPLATE_FILENAME = _TEMPLATE_FILENAME
    _TEMPLATE_IMAGE_SLOTS = _PICTURE_NODE_IDS
    _TEMPLATE_AUDIO_SLOTS = _AUDIO_NODE_IDS

    def __init__(self):
        super().__init__(
            driver_name=DriverImplementation.MINIMAX_H3_KEYFRAME_REF_XIANGONGYUN_V1,
            driver_type=TaskTypeId.MINIMAX_H3_REFERENCE_TO_VIDEO,
        )

    def validate_input_compatibility(self, ai_tool) -> Tuple[bool, Optional[str]]:
        """混合 webapp 没有参考视频槽。带视频时不要选中本实现方，也不要静默丢掉视频。"""
        videos = self._split_reference_paths(self.get_video_path(ai_tool))
        if videos:
            return False, "首帧参考混合模型不支持参考视频"
        return True, None

    def _prepare_materials(self, ai_tool, extra_config: Dict[str, Any]) -> Dict[str, Any]:
        image_urls = [str(item).strip() for item in self.get_reference_images(ai_tool) if str(item or "").strip()]
        slot_prompt = h3_slot_source_prompt(extra_config, getattr(ai_tool, "prompt", None) or "")
        plan = assign_h3_keyframe_ref_pictures(image_urls, slot_prompt)
        pictures = [plan[f"picture_{index}"] for index in range(1, len(_PICTURE_NODE_IDS) + 1)]
        if not any(pictures):
            return {
                "failure": {
                    "success": False,
                    "error": f"{self._PROVIDER_LABEL}首帧参考生视频至少需要一张图片",
                    "error_type": "USER",
                    "retry": False,
                }
            }

        unused = plan.get("unused_urls") or []
        if unused:
            self.logger.warning(
                f"{self._PROVIDER_LABEL}首帧参考混合模型图片槽已满，已忽略 %s 张参考图", len(unused)
            )

        # 提示词要在音频处理之前取值：按声明数截断音频要解析它里面的 <Audio N>。
        prompt_meta = extra_config.get("h3_prompt_optimize") if isinstance(extra_config, dict) else None
        if isinstance(prompt_meta, dict) and prompt_meta.get("optimized_prompt"):
            prompt_text = str(prompt_meta.get("optimized_prompt") or "")
        else:
            prompt_text = getattr(ai_tool, "prompt", None) or ""

        # 无对白镜头不上传音频（必须在上传之前清空）：<Audio N> 只有绑到要说新台词的
        # 角色身上才是音色参考，没有目标台词时连上的语音会被当成成片声音。台词有无
        # 优先取优化步骤的 LLM 语义判断，旧任务/优化禁用/回退原文时回退正则引号判断。
        audios = self._split_reference_paths(self.get_audio_path(ai_tool))
        if len(audios) > MAX_VOICE_REFERENCE_AUDIOS:
            self.logger.warning(
                f"{self._PROVIDER_LABEL}首帧参考混合模型最多保留 %s 个参考音频，已忽略其余 %s 个",
                MAX_VOICE_REFERENCE_AUDIOS, len(audios) - MAX_VOICE_REFERENCE_AUDIOS,
            )
            audios = audios[:MAX_VOICE_REFERENCE_AUDIOS]
        llm_flag = prompt_meta.get("has_dialogue") if isinstance(prompt_meta, dict) else None
        has_dialogue = llm_flag if isinstance(llm_flag, bool) else has_quoted_dialogue(slot_prompt)
        if audios and not has_dialogue:
            self.logger.info(
                f"{self._PROVIDER_LABEL}首帧参考混合模型镜头无对白（has_dialogue=%s），跳过 %s 个参考音频",
                llm_flag, len(audios),
            )
            audios = []
        elif audios:
            # 有对白时按优化结果实际声明的 <Audio N> 数上传：优化只给开口说话的
            # 角色写绑定句，未声明的音频不传——单人说话镜头不再把非说话人的音色挂槽。
            # 回退原文/无优化记录时声明为 0，同样不上传（干净降级为模型自动配音）。
            declared_count = _declared_audio_count(prompt_text)
            if len(audios) > declared_count:
                self.logger.info(
                    f"{self._PROVIDER_LABEL}首帧参考混合模型按提示词声明的 %s 路音频上传（audio_path 有 %s 路，未声明的不上传）",
                    declared_count, len(audios),
                )
                audios = audios[:declared_count]

        # 无对白且文本中残留音色说明句时剥掉（优化回退原文/旧任务兜底）：
        # 「角色说话时请保持相同音色」会诱导视频模型让角色发声。
        if not has_dialogue and "参考音频说明" in prompt_text:
            prompt_text = _VOICE_NOTE_LINE_RE.sub("", prompt_text).strip()
            self.logger.info(f"{self._PROVIDER_LABEL}首帧参考混合模型无对白，已剥除提示词中的参考音频说明句")

        duration = self._clamp_duration(ai_tool)
        roles = plan.get("roles") or {}
        self.logger.info(
            f"{self._PROVIDER_LABEL}首帧参考请求: duration=%ss ratio=%s roles=%s audios=%s prompt_len=%s",
            duration,
            getattr(ai_tool, "ratio", None) or "9:16",
            roles,
            len(audios),
            len(prompt_text),
        )
        return {
            "context": {
                "prompt_text": prompt_text,
                "duration": duration,
                "ratio": getattr(ai_tool, "ratio", None) or "9:16",
                # 空槽保留 ""（占位），通用打补丁逻辑会移除对应节点与引用
                "image_paths": list(pictures),
                "audio_paths": list(audios),
            }
        }

    def _build_submission_graph(self, ctx: Dict[str, Any]) -> Dict[str, Any]:
        uploaded = ctx["uploaded"]
        image_names = [
            uploaded.get(f"image_{idx}", "")
            for idx in range(len(ctx.get("image_paths") or []))
        ]
        audio_names = [
            uploaded.get(f"audio_{idx}", "")
            for idx in range(len(ctx.get("audio_paths") or []))
        ]
        graph = copy.deepcopy(self._load_template()["nodes"])
        graph["132"]["inputs"]["value"] = float(ctx["duration"])
        graph["138"]["inputs"]["value"] = ctx["prompt_text"]

        width, height = self._resolve_dimensions(ctx["extra_config"], ctx["ratio"])
        main_inputs = graph["136"]["inputs"]
        main_inputs["width"] = int(width)
        main_inputs["height"] = int(height)

        self._patch_media_slots(graph, main_inputs, image_names, audio_names)
        return graph
