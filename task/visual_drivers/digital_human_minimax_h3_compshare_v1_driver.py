"""
MiniMax H3 数字人固定镜头 优云智算（Compshare）自托管 v1

与仙宫云同一套数字人工作流与素材逻辑（继承
DigitalHumanMinimaxH3XiangongyunV1Driver），仅实例池归属不同：优云智算池
（compshare_instance_manager）。

提交/轮询/转存机制与 queue/history 双查判死见 XiangongyunComfyBaseDriver。
"""
from config.unified_config import DriverImplementation, TaskTypeId

from .compshare_comfy_base_driver import CompshareComfyBaseDriver
from .digital_human_minimax_h3_xiangongyun_v1_driver import DigitalHumanMinimaxH3XiangongyunV1Driver
from .xiangongyun_comfy_base_driver import XiangongyunComfyBaseDriver


class DigitalHumanMinimaxH3CompshareV1Driver(
    CompshareComfyBaseDriver, DigitalHumanMinimaxH3XiangongyunV1Driver
):
    """MiniMax H3 数字人固定镜头（优云智算自托管 ComfyUI，音频驱动口型工作流）"""

    def __init__(self):
        XiangongyunComfyBaseDriver.__init__(
            self,
            driver_name=DriverImplementation.DIGITAL_HUMAN_MINIMAX_H3_COMPSHARE_V1,
            driver_type=TaskTypeId.DIGITAL_HUMAN_MINIMAX_H3,
        )
