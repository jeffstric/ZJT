"""
MiniMax H3 首帧参考混合生视频 优云智算（Compshare）自托管 v1

与仙宫云同一套 kfref 工作流与素材逻辑（继承
MinimaxH3KeyframeRefXiangongyunV1Driver），仅实例池归属不同：优云智算池
（compshare_instance_manager）。

提交/轮询/转存机制与 queue/history 双查判死见 XiangongyunComfyBaseDriver。
"""
from config.unified_config import DriverImplementation, TaskTypeId

from .compshare_comfy_base_driver import CompshareComfyBaseDriver
from .minimax_h3_keyframe_ref_xiangongyun_v1_driver import MinimaxH3KeyframeRefXiangongyunV1Driver
from .xiangongyun_comfy_base_driver import XiangongyunComfyBaseDriver


class MinimaxH3KeyframeRefCompshareV1Driver(
    CompshareComfyBaseDriver, MinimaxH3KeyframeRefXiangongyunV1Driver
):
    """MiniMax H3 首帧参考混合生视频（优云智算自托管 ComfyUI，原生 kfref 工作流）"""

    def __init__(self):
        XiangongyunComfyBaseDriver.__init__(
            self,
            driver_name=DriverImplementation.MINIMAX_H3_KEYFRAME_REF_COMPSHARE_V1,
            driver_type=TaskTypeId.MINIMAX_H3_REFERENCE_TO_VIDEO,
        )
