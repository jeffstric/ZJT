"""
HappyWan 阿里云百炼驱动
支持 happywan / happywan-prime 的文生视频、首尾帧和全模态参考生视频。
"""
import json
from typing import Any, Dict

from config.unified_config import VideoResolution
from .wan3_dashscope_v1_driver import Wan3DashscopeV1Driver


class HappyWanDashscopeV1Driver(Wan3DashscopeV1Driver):
    MODEL = "happywan"
    TASK_MODE = "i2v"
    SUPPORTED_RATIOS = ('adaptive', '21:9', '16:9', '4:3', '1:1', '3:4', '9:16')
    MIN_DURATION = 2
    MAX_DURATION = 45
    MAX_REF_IMAGES = 50
    MAX_REF_MEDIA_COUNT = 10
    MAX_REF_MEDIA_TOTAL_SECONDS = 45

    def __init__(self, driver_name: str = "happywan_dashscope_v1", driver_type: int = 59):
        super().__init__(driver_name=driver_name, driver_type=driver_type)

    def _parse_extra_params(self, ai_tool) -> Dict[str, Any]:
        params = {
            "resolution": VideoResolution.P1080,
            "audio": True,
            "watermark": False,
        }
        if not ai_tool.extra_config:
            return params

        try:
            config = json.loads(ai_tool.extra_config) if isinstance(ai_tool.extra_config, str) else ai_tool.extra_config
            if not isinstance(config, dict):
                return params
            resolution = config.get("video_resolution") or config.get("resolution")
            if resolution in VideoResolution.HAPPYWAN_DRIVER_VALUES:
                params["resolution"] = resolution
            for key in ("audio", "watermark", "return_last_frame"):
                if key in config:
                    params[key] = bool(config[key])
            if config.get("output_format") in ("mp4", "mov"):
                params["output_format"] = config["output_format"]
        except (json.JSONDecodeError, TypeError, ValueError):
            self.logger.warning(f"无法解析 extra_config: {ai_tool.extra_config}")
        return params

    def _resolve_ratio(self, ai_tool) -> str:
        ratio = ai_tool.ratio or 'adaptive'
        return ratio if ratio in self.SUPPORTED_RATIOS else 'adaptive'

    def _resolve_duration(self, ai_tool) -> int:
        duration = ai_tool.duration or 5
        if not (self.MIN_DURATION <= duration <= self.MAX_DURATION):
            return 5
        return duration

    def _build_parameters(self, ai_tool, extra_params: Dict[str, Any], duration: int) -> Dict[str, Any]:
        parameters = {
            "reference_task_type": "reference" if self.TASK_MODE == "r2v" else "auto",
            "resolution": extra_params["resolution"],
            "ratio": self._resolve_ratio(ai_tool),
            "duration": duration,
            "audio": extra_params["audio"],
            "watermark": extra_params["watermark"],
        }
        for key in ("return_last_frame", "output_format"):
            if key in extra_params:
                parameters[key] = extra_params[key]
        return parameters

    def _build_r2v_request(self, ai_tool) -> Dict[str, Any]:
        duration = self._resolve_duration(ai_tool)
        image_urls = self._get_r2v_image_urls(ai_tool)
        if len(image_urls) > self.MAX_REF_IMAGES:
            self.logger.warning(f"参考图数量超过{self.MAX_REF_IMAGES}张，已截取前{self.MAX_REF_IMAGES}张")
            image_urls = image_urls[:self.MAX_REF_IMAGES]

        video_paths = self._split_paths(self.get_video_path(ai_tool))
        if len(video_paths) > self.MAX_REF_MEDIA_COUNT:
            self.logger.warning(f"参考视频超过{self.MAX_REF_MEDIA_COUNT}段，已截取前{self.MAX_REF_MEDIA_COUNT}段")
            video_paths = video_paths[:self.MAX_REF_MEDIA_COUNT]

        audio_paths = self._split_paths(self.get_audio_path(ai_tool))
        if len(audio_paths) > self.MAX_REF_MEDIA_COUNT:
            self.logger.warning(f"参考音频超过{self.MAX_REF_MEDIA_COUNT}段，已截取前{self.MAX_REF_MEDIA_COUNT}段")
            audio_paths = audio_paths[:self.MAX_REF_MEDIA_COUNT]

        for media_type, paths in (("视频", video_paths), ("音频", audio_paths)):
            total_seconds = self._sum_video_durations(paths)
            if total_seconds > self.MAX_REF_MEDIA_TOTAL_SECONDS:
                return {
                    "success": False,
                    "error": f"参考{media_type}总时长({total_seconds:.1f}秒)超过{self.MAX_REF_MEDIA_TOTAL_SECONDS}秒限制",
                    "error_type": "USER",
                    "retry": False
                }

        prompt = (ai_tool.prompt or "").strip()
        if not image_urls and not video_paths and not audio_paths and not prompt:
            return {
                "success": False,
                "error": "缺少参考素材或提示词",
                "error_type": "USER",
                "retry": False
            }

        media_list = []
        for paths, media_type, label in (
            (image_urls, "reference_image", "参考图"),
            (video_paths, "reference_video", "参考视频"),
            (audio_paths, "reference_audio", "参考音频"),
        ):
            if not paths:
                continue
            uploaded_urls = self._upload_media_to_cdn(paths, label)
            for url in uploaded_urls:
                if url:
                    media_list.append({"type": media_type, "url": url})

        self.logger.info(
            f"HappyWan r2v 素材: 参考图={len(image_urls)}, 参考视频={len(video_paths)}, 参考音频={len(audio_paths)}"
        )
        payload = {
            "model": self.MODEL,
            "input": {
                "prompt": ai_tool.prompt or "",
                "media": media_list
            },
            "parameters": self._build_parameters(ai_tool, self._parse_extra_params(ai_tool), duration)
        }
        return self._build_request_result(payload)


class HappyWanDashscopeR2VV1Driver(HappyWanDashscopeV1Driver):
    TASK_MODE = "r2v"

    def __init__(self):
        super().__init__(driver_name="happywan_dashscope_r2v_v1", driver_type=60)


class HappyWanDashscopeT2VV1Driver(HappyWanDashscopeV1Driver):
    TASK_MODE = "t2v"

    def __init__(self):
        super().__init__(driver_name="happywan_dashscope_t2v_v1", driver_type=61)


class HappyWanPrimeDashscopeV1Driver(HappyWanDashscopeV1Driver):
    MODEL = "happywan-prime"

    def __init__(self):
        super().__init__(driver_name="happywan_prime_dashscope_v1", driver_type=59)


class HappyWanPrimeDashscopeR2VV1Driver(HappyWanDashscopeR2VV1Driver):
    MODEL = "happywan-prime"

    def __init__(self):
        HappyWanDashscopeV1Driver.__init__(
            self, driver_name="happywan_prime_dashscope_r2v_v1", driver_type=60
        )


class HappyWanPrimeDashscopeT2VV1Driver(HappyWanDashscopeT2VV1Driver):
    MODEL = "happywan-prime"

    def __init__(self):
        HappyWanDashscopeV1Driver.__init__(
            self, driver_name="happywan_prime_dashscope_t2v_v1", driver_type=61
        )
