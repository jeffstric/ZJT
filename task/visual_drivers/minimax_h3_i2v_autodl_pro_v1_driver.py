"""MiniMax H3 首尾帧 AutoDL Pro 自托管驱动，复用仙宫云 FL2VA 工作流。"""
from config.unified_config import DriverImplementation, TaskTypeId

from .autodl_pro_comfy_base_driver import AutodlProComfyBaseDriver
from .minimax_h3_i2v_xiangongyun_v1_driver import MinimaxH3I2vXiangongyunV1Driver
from .xiangongyun_comfy_base_driver import XiangongyunComfyBaseDriver


class MinimaxH3I2vAutodlProV1Driver(
    AutodlProComfyBaseDriver, MinimaxH3I2vXiangongyunV1Driver
):
    """使用 AutoDL Pro 实例池执行 MiniMax H3 首帧或首尾帧图生视频。"""

    def __init__(self):
        XiangongyunComfyBaseDriver.__init__(
            self,
            driver_name=DriverImplementation.MINIMAX_H3_I2V_AUTODL_PRO_V1,
            driver_type=TaskTypeId.MINIMAX_H3_IMAGE_TO_VIDEO,
        )
