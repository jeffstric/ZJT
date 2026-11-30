"""
MiniMax H3 参考生视频 优云智算（Compshare）自托管 v1

与仙宫云同一张原生 ref2v 工作流图、同一套素材解析/图构建（继承
MinimaxH3ReferenceXiangongyunV1Driver），仅实例池归属不同：优云智算池
（compshare_instance_manager：固定实例按需开关机，空闲自动关机停费，
ComfyUI 由实例内守护循环自愈拉起）。

提交/轮询/转存机制与 queue/history 双查判死见 XiangongyunComfyBaseDriver
（自托管 ComfyUI 通用基类，仙宫云/优云智算共用）。
"""
from config.unified_config import DriverImplementation, TaskTypeId

from .compshare_comfy_base_driver import CompshareComfyBaseDriver
from .minimax_h3_xiangongyun_v1_driver import MinimaxH3ReferenceXiangongyunV1Driver
from .xiangongyun_comfy_base_driver import XiangongyunComfyBaseDriver


class MinimaxH3ReferenceCompshareV1Driver(
    CompshareComfyBaseDriver, MinimaxH3ReferenceXiangongyunV1Driver
):
    """MiniMax H3 参考生视频（优云智算自托管 ComfyUI，原生 ref2v 工作流）"""

    def __init__(self):
        # 显式调通用基类 __init__：仙宫云子类 __init__ 写死了仙宫云 driver_name，不能复用
        XiangongyunComfyBaseDriver.__init__(
            self,
            driver_name=DriverImplementation.MINIMAX_H3_REFERENCE_COMPSHARE_V1,
            driver_type=TaskTypeId.MINIMAX_H3_REFERENCE_TO_VIDEO,
        )
