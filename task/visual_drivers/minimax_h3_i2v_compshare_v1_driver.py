"""
MiniMax H3 标准图生视频（FL2VA）优云智算（Compshare）自托管 v1

与仙宫云同一套 FL2VA 工作流与素材逻辑（继承 MinimaxH3I2vXiangongyunV1Driver），
仅实例池归属不同：优云智算池（compshare_instance_manager）。

提交/轮询/转存机制与 queue/history 双查判死见 XiangongyunComfyBaseDriver。
"""
from config.unified_config import DriverImplementation, TaskTypeId

from .compshare_comfy_base_driver import CompshareComfyBaseDriver
from .minimax_h3_i2v_xiangongyun_v1_driver import MinimaxH3I2vXiangongyunV1Driver
from .xiangongyun_comfy_base_driver import XiangongyunComfyBaseDriver


class MinimaxH3I2vCompshareV1Driver(
    CompshareComfyBaseDriver, MinimaxH3I2vXiangongyunV1Driver
):
    """MiniMax H3 标准图生视频（优云智算自托管 ComfyUI，FL2VA 首尾帧工作流）"""

    def __init__(self):
        XiangongyunComfyBaseDriver.__init__(
            self,
            driver_name=DriverImplementation.MINIMAX_H3_I2V_COMPSHARE_V1,
            driver_type=TaskTypeId.MINIMAX_H3_IMAGE_TO_VIDEO,
        )
