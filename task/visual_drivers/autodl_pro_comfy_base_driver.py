"""
AutoDL Pro（api.autodl.com 容器实例 Pro）自托管 ComfyUI 驱动 provider 归属层

继承 SelfHostedComfyBaseDriver（自托管 ComfyUI 通用机制基类：实例池提交/
queue+history 双查判死/成片转存，见 self_hosted_comfy_base_driver.py），
仅覆盖 provider 归属类属性，机制零差异：
AutoDL Pro 实例由 power_on 的 start_command 幂等拉起 ComfyUI(6006)，
判死语义与仙宫云完全一致（实例 running 但服务 5xx/**404** = 进程死亡；实例关机/
释放 = 在途任务必丢，连续 2 轮确认后判 FAILED）。

实现方（ref2v）以多重继承组合本层与仙宫云 ref2v 子类（素材解析/图构建全复用，
模板与镜像内工作流同一份）：

    class MinimaxH3ReferenceAutodlProV1Driver(
        AutodlProComfyBaseDriver, MinimaxH3ReferenceXiangongyunV1Driver
    )

MRO 保证本层排在仙宫云子类之前：provider 属性/实例管理器取本层，
素材钩子落到仙宫云子类。判死观测表独立一份（_MISSING_OBSERVATIONS 等），
与仙宫云/优云智算完全解耦，便于排查与单测隔离。

凭据形态与仙宫云相同（单个开发者 Token，autodl_pro.api_key），
基类 _provider_credentials 默认实现即可，无需覆盖。
"""
from typing import Dict

from .autodl_pro_instance_manager import autodl_pro_instance_manager
from .self_hosted_comfy_base_driver import SelfHostedComfyBaseDriver


class AutodlProComfyBaseDriver(SelfHostedComfyBaseDriver):
    """AutoDL Pro provider 归属：覆盖通用基类的全部 provider 类属性。"""

    _PROVIDER = "autodl_pro"
    _CONFIG_PREFIX = "autodl_pro"
    _PROVIDER_LABEL = "AutoDL Pro"
    _ALERT_PREFIX = "AUTODL_PRO"
    _UPLOAD_NAME_PREFIX = "adl"         # 实例内上传文件名前缀（仙宫云为 xgy）
    _comfyui_client_id = "zjt-autodl-pro-driver"

    # 判死观测与提交锚点独立于仙宫云/优云智算（prompt_id 虽近乎全局唯一，各池解耦更稳妥）
    _MISSING_OBSERVATIONS: Dict[str, int] = {}
    _UNREACHABLE_OBSERVATIONS: Dict[str, int] = {}
    _SUBMIT_ANCHORS: Dict[str, float] = {}
    # _OBSERVATIONS_LOCK 继承共享即可：Lock 实例跨子类串行无害

    @classmethod
    def _get_instance_manager(cls):
        """经模块符号读取，保持单测 patch autodl_pro_instance_manager 路径可用。"""
        return autodl_pro_instance_manager
