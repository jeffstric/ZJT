"""
Nano Banana 3 多米供应商 v1 版本驱动实现

官方模型：gemini-nano-banana-3
复用 Gemini 多米驱动的异步提交、状态轮询和参数结构。
"""
from config.unified_config import DriverImplementation, TaskTypeId
from .gemini_duomi_v1_driver import GeminiDuomiV1Driver


class GeminiNanoBanana3DuomiV1Driver(GeminiDuomiV1Driver):
    MODEL_MAPPING = {
        TaskTypeId.NANO_BANANA_3_IMAGE: "gemini-nano-banana-3",
    }
    DEFAULT_MODEL = "gemini-nano-banana-3"

    def __init__(self):
        super().__init__()
        self.driver_name = DriverImplementation.GEMINI_NANO_BANANA_3_DUOMI_V1
        self.driver_type = TaskTypeId.NANO_BANANA_3_IMAGE
