"""
Wan3.0 AutoDL.Art 转发驱动实现

AutoDL 将阿里云百炼万相3.0 API 透明转发到固定端点（无需业务空间 ID）：
  提交: POST https://www.autodl.art/api/v1/ali/api/v1/services/aigc/video-generation/video-synthesis
  查询: GET  https://www.autodl.art/api/v1/ali/api/v1/tasks/{task_id}
协议与 DashScope 版完全一致（X-DashScope-Async 异步 + output.task_id 轮询），
鉴权头同为 `Bearer {token}`，差异只有 base_url 与密钥来源：
使用 AutoDL.Art 特惠广场通用密钥 autodl_cheap.api_key（非 AutoDL Pro），
与 H3 ComfyUI 工作流的 autodl.api_key 完全独立，不可混用。

本文件通过继承 Wan3Dashscope 驱动家族复用全部 payload 构建、媒体上传、
响应校验与状态映射，仅覆盖初始化的密钥来源与地址解析。

注意：AutoDL 官网未公开 wan3.0 转发的加价比例，算力暂按百炼标准版配置，
上线前请对照 AutoDL 账单核对，避免亏损。
"""
from typing import Dict

from config.config_util import get_dynamic_config_value
from config.constant import AUTODL_ALIYUN_WAN3_API_BASE

from .wan3_dashscope_v1_driver import (
    Wan3DashscopeV1Driver,
    Wan3DashscopeR2VV1Driver,
    Wan3DashscopeT2VV1Driver,
)


def _load_autodl_cheap_api_key() -> str:
    """读取 AutoDL.Art 特惠广场通用 Token（当前用于万相3.0）"""
    return get_dynamic_config_value("autodl_cheap", "api_key", default="")


class Wan3AutodlV1Driver(Wan3DashscopeV1Driver):
    """
    Wan3.0 图生视频驱动（AutoDL.Art 转发，标准版 wan3.0-video）
    支持首帧图片 + 可选尾帧图片
    """

    def __init__(self):
        super().__init__(driver_name="wan3_video_autodl_v1", driver_type=40)

    def _load_api_key(self) -> str:
        """读取特惠广场通用 Token（autodl_cheap.api_key）"""
        return _load_autodl_cheap_api_key()

    def _resolve_base_url(self) -> str:
        """AutoDL 固定转发端点，无需业务空间 ID / 地域解析"""
        return AUTODL_ALIYUN_WAN3_API_BASE

    def _required_config(self) -> Dict[str, str]:
        return {
            "Autodl特惠广场 Token": self._api_key,
        }


class Wan3AutodlR2VV1Driver(Wan3DashscopeR2VV1Driver):
    """
    Wan3.0 参考生视频驱动（AutoDL.Art 转发，标准版 wan3.0-video）
    支持参考图像/参考视频/参考音频 + 文本提示词生成视频
    """

    def __init__(self):
        # 父类 Wan3DashscopeR2VV1Driver.__init__ 不带参数，跳过直调基类
        Wan3DashscopeV1Driver.__init__(
            self, driver_name="wan3_video_autodl_r2v_v1", driver_type=41
        )

    def _load_api_key(self) -> str:
        return _load_autodl_cheap_api_key()

    def _resolve_base_url(self) -> str:
        return AUTODL_ALIYUN_WAN3_API_BASE

    def _required_config(self) -> Dict[str, str]:
        return {
            "Autodl特惠广场 Token": self._api_key,
        }


class Wan3AutodlT2VV1Driver(Wan3DashscopeT2VV1Driver):
    """
    Wan3.0 文生视频驱动（AutoDL.Art 转发，标准版 wan3.0-video）
    仅需要文本提示词生成视频
    """

    def __init__(self):
        # 父类 Wan3DashscopeT2VV1Driver.__init__ 不带参数，跳过直调基类
        Wan3DashscopeV1Driver.__init__(
            self, driver_name="wan3_video_autodl_t2v_v1", driver_type=39
        )

    def _load_api_key(self) -> str:
        return _load_autodl_cheap_api_key()

    def _resolve_base_url(self) -> str:
        return AUTODL_ALIYUN_WAN3_API_BASE

    def _required_config(self) -> Dict[str, str]:
        return {
            "Autodl特惠广场 Token": self._api_key,
        }


# ==================== Wan3.0 高速版（wan3.0-video-prime）====================
# 继承标准版 AutoDL 驱动，复用特惠广场通用密钥 autodl_cheap.api_key
# 与固定转发端点，仅覆盖模型名与 driver_name，与百炼 prime 的扩展方式一致。
# __init__ 直调基类 Wan3DashscopeV1Driver，保证 logger 名称与 driver_name 一致。


class Wan3VideoPrimeAutodlV1Driver(Wan3AutodlV1Driver):
    """
    Wan3.0 图生视频驱动（AutoDL.Art 转发，高速版 wan3.0-video-prime）
    支持首帧图片 + 可选尾帧图片
    """
    MODEL = "wan3.0-video-prime"

    def __init__(self):
        Wan3DashscopeV1Driver.__init__(
            self, driver_name="wan3_video_prime_autodl_v1", driver_type=40
        )


class Wan3VideoPrimeAutodlR2VV1Driver(Wan3AutodlR2VV1Driver):
    """
    Wan3.0 参考生视频驱动（AutoDL.Art 转发，高速版 wan3.0-video-prime）
    支持参考图像/参考视频/参考音频 + 文本提示词生成视频
    """
    MODEL = "wan3.0-video-prime"

    def __init__(self):
        Wan3DashscopeV1Driver.__init__(
            self, driver_name="wan3_video_prime_autodl_r2v_v1", driver_type=41
        )


class Wan3VideoPrimeAutodlT2VV1Driver(Wan3AutodlT2VV1Driver):
    """
    Wan3.0 文生视频驱动（AutoDL.Art 转发，高速版 wan3.0-video-prime）
    仅需要文本提示词生成视频
    """
    MODEL = "wan3.0-video-prime"

    def __init__(self):
        Wan3DashscopeV1Driver.__init__(
            self, driver_name="wan3_video_prime_autodl_t2v_v1", driver_type=39
        )
