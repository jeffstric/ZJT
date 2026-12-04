"""
优云智算（Compshare）自托管 ComfyUI 驱动 provider 归属层

继承 SelfHostedComfyBaseDriver（自托管 ComfyUI 通用机制基类：实例池提交/
queue+history 双查判死/成片转存，见 self_hosted_comfy_base_driver.py），
仅覆盖 provider 归属类属性，机制零差异：Compshare 守护重启会清内存态队列/
历史，判死语义与仙宫云完全一致。

四个实现方（ref2v/i2v/kfref/dh）以多重继承组合本层与对应仙宫云子类
（素材解析/图构建全复用，模板与镜像内工作流同一份）：

    class MinimaxH3ReferenceCompshareV1Driver(
        CompshareComfyBaseDriver, MinimaxH3ReferenceXiangongyunV1Driver
    )

MRO 保证本层排在仙宫云子类之前：provider 属性/实例管理器取本层，
素材钩子落到仙宫云子类。判死观测表独立一份（_MISSING_OBSERVATIONS 等），
与仙宫云完全解耦，便于排查与单测隔离。
"""
from typing import Dict

from config.config_util import get_dynamic_config_value

from .compshare_instance_manager import compshare_instance_manager
from .self_hosted_comfy_base_driver import SelfHostedComfyBaseDriver


class CompshareComfyBaseDriver(SelfHostedComfyBaseDriver):
    """优云智算 provider 归属：覆盖通用基类的全部 provider 类属性。"""

    _PROVIDER = "compshare"
    _CONFIG_PREFIX = "compshare"
    _PROVIDER_LABEL = "优云智算"
    _ALERT_PREFIX = "COMPSHARE"
    _UPLOAD_NAME_PREFIX = "cs"          # 实例内上传文件名前缀（仙宫云为 xgy）
    _comfyui_client_id = "zjt-compshare-driver"

    # 判死观测与提交锚点独立于仙宫云（prompt_id 虽近乎全局唯一，两池解耦更稳妥）
    _MISSING_OBSERVATIONS: Dict[str, int] = {}
    _UNREACHABLE_OBSERVATIONS: Dict[str, int] = {}
    _SUBMIT_ANCHORS: Dict[str, float] = {}
    # _OBSERVATIONS_LOCK 继承共享即可：Lock 实例跨子类串行无害

    @classmethod
    def _get_instance_manager(cls):
        """经模块符号读取，保持单测 patch compshare_instance_manager 路径可用。"""
        return compshare_instance_manager

    def _provider_credentials(self) -> Dict[str, str]:
        """优云智算凭据为 AccessKey ID + Secret（compshare.public_key/private_key）。

        基类默认校验 compshare.api_key，优云智算无此配置键，实现方管理页
        实例化校验会失败、实现方被静默隐藏（api/admin.py 列表过滤）。
        """
        prefix = self._CONFIG_PREFIX
        return {
            f"{self._PROVIDER_LABEL} AccessKey ID": get_dynamic_config_value(prefix, "public_key", default=""),
            f"{self._PROVIDER_LABEL} AccessKey Secret": get_dynamic_config_value(prefix, "private_key", default=""),
        }
