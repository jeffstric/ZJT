"""
仙宫云自托管 ComfyUI 驱动 provider 归属层

继承 SelfHostedComfyBaseDriver（自托管 ComfyUI 通用机制基类：实例池提交/
queue+history 双查判死/成片转存，见 self_hosted_comfy_base_driver.py），
仅覆盖 provider 归属类属性与实例管理器，机制零差异。

四个实现方（ref2v/i2v/kfref/dh）直接继承本层：

    class MinimaxH3KeyframeRefXiangongyunV1Driver(XiangongyunComfyBaseDriver)

优云智算/AutoDL Pro 的实现方以多重继承组合各自 provider 层与对应仙宫云子类
（素材解析/图构建全复用，模板与镜像内工作流同一份）。判死观测表独立一份
（_MISSING_OBSERVATIONS 等），与其他 provider 完全解耦，便于排查与单测隔离。

单测 patch 口径：机制协作者（requests/httpx/_send_alert 等）patch
self_hosted_comfy_base_driver 模块；本 provider 的实例管理器 patch 本模块的
xiangongyun_instance_manager 符号（_get_instance_manager 经模块符号读取）。
"""
from typing import Dict

from .self_hosted_comfy_base_driver import SelfHostedComfyBaseDriver
from .xiangongyun_instance_manager import xiangongyun_instance_manager


class XiangongyunComfyBaseDriver(SelfHostedComfyBaseDriver):
    """仙宫云 provider 归属：覆盖通用基类的全部 provider 类属性。"""

    _PROVIDER = "xiangongyun"          # 持久化绑定/恢复校验的 provider 名
    _CONFIG_PREFIX = "xiangongyun"     # 动态配置前缀
    _PROVIDER_LABEL = "仙宫云"          # 日志/错误文案中的平台名
    _ALERT_PREFIX = "XIANGONGYUN"      # Sentry 告警类型前缀
    _UPLOAD_NAME_PREFIX = "xgy"        # 实例内上传文件名前缀（仅日志/排查用）
    _comfyui_client_id = "zjt-xiangongyun-driver"

    # 判死观测与提交锚点独立于其他 provider（prompt_id 虽近乎全局唯一，各池解耦更稳妥）
    _MISSING_OBSERVATIONS: Dict[str, int] = {}
    _UNREACHABLE_OBSERVATIONS: Dict[str, int] = {}
    _SUBMIT_ANCHORS: Dict[str, float] = {}
    # _OBSERVATIONS_LOCK 继承共享即可：Lock 实例跨子类串行无害

    @classmethod
    def _get_instance_manager(cls):
        """经模块符号读取，保持单测 patch xiangongyun_instance_manager 路径可用。"""
        return xiangongyun_instance_manager

    # 凭据形态为单个 API Token（xiangongyun.api_key），
    # 通用基类 _provider_credentials 默认实现即可，无需覆盖。
