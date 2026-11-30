"""
MiniMax H3 参考生视频 AutoDL Pro 自托管 v1

与仙宫云同一张原生 ref2v 工作流图、同一套素材解析/图构建（继承
MinimaxH3ReferenceXiangongyunV1Driver），仅实例池归属不同：AutoDL Pro 池
（autodl_pro_instance_manager：开发者 Token 凭据、固定实例按需开关机、
空闲自动关机停费，镜像内 /root/autodl_start.sh 幂等拉起 ComfyUI(6006)）。

提交/轮询/转存机制与 queue/history 双查判死见 XiangongyunComfyBaseDriver
（自托管 ComfyUI 通用基类，仙宫云/优云智算/AutoDL Pro 共用）。
"""
from config.unified_config import DriverImplementation, TaskTypeId

from .autodl_pro_comfy_base_driver import AutodlProComfyBaseDriver
from .minimax_h3_xiangongyun_v1_driver import MinimaxH3ReferenceXiangongyunV1Driver
from .xiangongyun_comfy_base_driver import XiangongyunComfyBaseDriver


class MinimaxH3ReferenceAutodlProV1Driver(
    AutodlProComfyBaseDriver, MinimaxH3ReferenceXiangongyunV1Driver
):
    """MiniMax H3 参考生视频（AutoDL Pro 自托管 ComfyUI，原生 ref2v 工作流）"""

    def __init__(self):
        # 显式调通用基类 __init__：仙宫云子类 __init__ 写死了仙宫云 driver_name，不能复用
        XiangongyunComfyBaseDriver.__init__(
            self,
            driver_name=DriverImplementation.MINIMAX_H3_REFERENCE_AUTODL_PRO_V1,
            driver_type=TaskTypeId.MINIMAX_H3_REFERENCE_TO_VIDEO,
        )
