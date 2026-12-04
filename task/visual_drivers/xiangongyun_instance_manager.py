"""仙宫云自托管 ComfyUI 平台适配器。

通用成员选择、原子预留、熔断、任务绑定与独立空闲看门狗位于
``comfyui_instance_pool.BaseComfyUIInstanceManager``；本文件只保留仙宫云
平台 API、URL 公式、一键开通/销毁及旧单实例公开入口。
"""
import logging
import time
from typing import Any, Optional

import requests

from config.constant import (
    XGY_BOOT_TIMEOUT_SECONDS,
    XGY_COMFYUI_PORT,
    XGY_COMFYUI_READY_TIMEOUT_SECONDS,
    XGY_IDLE_CHECK_INTERVAL_SECONDS,
    XGY_IDLE_SHUTDOWN_MINUTES_DEFAULT,
    XGY_INSTANCE_STATUS_CACHE_SECONDS,
    XGY_PROVISION_DATA_CENTER_ID,
    XGY_PROVISION_DEPLOY_TIMEOUT_SECONDS,
    XGY_PROVISION_GPU_COUNT,
    XGY_PROVISION_GPU_MODEL,
    XGY_PROVISION_IMAGE,
    XGY_PROVISION_IMAGE_TYPE,
    XGY_PROVISION_NAME_PREFIX,
    XGY_STATUS_POLL_INTERVAL_SECONDS,
)
from config.config_util import get_dynamic_config_value
from utils.sentry_util import AlertLevel, SentryUtil

from .comfyui_instance_pool import BaseComfyUIInstanceManager, InstanceMember

logger = logging.getLogger(__name__)

XGY_API_BASE_DEFAULT = "https://api.xiangongyun.com"
_STATUS_RUNNING = "running"


def _send_alert(alert_type: str, message: str, context: Optional[dict] = None) -> None:
    SentryUtil.send_alert(alert_type=alert_type, message=message, level=AlertLevel.ERROR, context=context)


class XiangongyunApiError(RuntimeError):
    """仙宫云平台 API 业务失败（success=false，携带平台 code/msg）。"""

    def __init__(self, message: str, code: Optional[int] = None, msg: str = "", body: str = ""):
        super().__init__(message)
        self.code = code
        self.msg = msg
        self.body = body


def _parse_platform_error(exc: requests.HTTPError) -> Optional[XiangongyunApiError]:
    response = getattr(exc, "response", None)
    if response is None:
        return None
    try:
        payload = response.json()
    except ValueError:
        return None
    if not isinstance(payload, dict) or payload.get("success") is not False:
        return None
    code = payload.get("code")
    msg = str(payload.get("msg") or "")
    try:
        body = response.text or ""
    except Exception:
        body = ""
    return XiangongyunApiError(
        f"仙宫云 API 业务错误: code={code}, msg={msg}",
        code=code if isinstance(code, int) else None,
        msg=msg,
        body=body,
    )


class XiangongyunInstanceManager(BaseComfyUIInstanceManager):
    """仙宫云平台 adapter；旧单实例方法由通用池成员 0 兼容实现。"""

    config_prefix = "xiangongyun"
    provider_name = "xiangongyun"
    api_base_default = XGY_API_BASE_DEFAULT
    boot_timeout_seconds = XGY_BOOT_TIMEOUT_SECONDS
    comfyui_ready_timeout_seconds = XGY_COMFYUI_READY_TIMEOUT_SECONDS
    status_cache_seconds = XGY_INSTANCE_STATUS_CACHE_SECONDS
    idle_check_interval_seconds = XGY_IDLE_CHECK_INTERVAL_SECONDS
    idle_shutdown_minutes_default = XGY_IDLE_SHUTDOWN_MINUTES_DEFAULT
    status_poll_interval_seconds = XGY_STATUS_POLL_INTERVAL_SECONDS
    watchdog_thread_name = "xgy-idle-watchdog"

    # ==================== 旧公开入口 ====================

    def comfyui_base_url(self, instance_uuid: str = "") -> str:
        uuid = str(instance_uuid or "").strip()
        if not uuid:
            members = self.pool_members()
            uuid = members[0].instance_id if members else ""
        if not uuid:
            raise RuntimeError("仙宫云实例 UUID 未配置（xiangongyun.instance_uuid / pool.N）")
        return f"https://{uuid}-{XGY_COMFYUI_PORT}.container.x-gpu.com"

    def ensure_running(self, instance_uuid: str = "") -> str:
        return self.ensure_instance_running(instance_uuid)

    # ==================== 仙宫云生命周期 hook ====================

    def _is_permanent_failure(self, exc: Exception) -> bool:
        """仙宫云「实例在平台侧已不存在」判定。

        实例被销毁后查询接口会返回 404 或 success=false 的业务错误；这类故障
        重试永远不会成功，任务必须尽快落终态失败（并退款）。
        """
        if isinstance(exc, XiangongyunApiError):
            msg = str(getattr(exc, "msg", "") or "")
            if any(token in msg for token in ("不存在", "not found", "NotFound", "已删除", "已销毁")):
                return True
            return False
        response = getattr(exc, "response", None)
        status_code = getattr(response, "status_code", None)
        return status_code == 404

    def _query_instance_status(self, member: InstanceMember, cfg: dict) -> Optional[str]:
        data = self._api_get(
            cfg["base_url"], cfg["api_key"], f"/open/instance/{member.instance_id}"
        )
        return str(data.get("status") or "").lower() or None

    def _request_boot(self, member: InstanceMember, cfg: dict) -> None:
        try:
            self._api_post(
                cfg["base_url"], cfg["api_key"], "/open/instance/boot", {"id": member.instance_id}
            )
        except (requests.HTTPError, XiangongyunApiError) as exc:
            # 已开机/运行中时平台可能拒绝重复 boot，作为幂等成功继续轮询。
            body = getattr(exc, "body", "") or getattr(getattr(exc, "response", None), "text", "") or ""
            if "running" not in body.lower():
                raise RuntimeError(f"仙宫云开机请求失败: {exc}; {body[:200]}") from exc

    def _request_shutdown(self, member: InstanceMember, cfg: dict) -> None:
        self._api_post(
            cfg["base_url"], cfg["api_key"],
            "/open/instance/shutdown_release_gpu", {"id": member.instance_id},
        )

    def _resolve_comfyui_base(self, member: InstanceMember, cfg: dict) -> str:
        return self.comfyui_base_url(member.instance_id)

    def _on_shutdown_error(self, member: InstanceMember, exc: Exception) -> None:
        _send_alert(
            "XIANGONGYUN_IDLE_SHUTDOWN_FAILED",
            f"仙宫云实例空闲自动关机失败（下一轮重试）: uuid={member.instance_id}, {exc}",
        )

    # ==================== 平台 API ====================

    @staticmethod
    def _api_get(base_url: str, api_key: str, path: str, timeout: float = 15.0) -> dict:
        resp = requests.get(
            f"{base_url}{path}", headers={"Authorization": api_key}, timeout=timeout,
        )
        try:
            resp.raise_for_status()
        except requests.HTTPError as exc:
            platform_error = _parse_platform_error(exc)
            if platform_error is not None:
                raise platform_error from exc
            raise
        payload = resp.json()
        if not isinstance(payload, dict) or not payload.get("success"):
            error = payload if isinstance(payload, dict) else {}
            code = error.get("code")
            raise XiangongyunApiError(
                f"仙宫云 API 响应异常: {str(payload)[:200]}",
                code=code if isinstance(code, int) else None,
                msg=str(error.get("msg") or ""),
            )
        return payload.get("data") or {}

    @staticmethod
    def _api_post(base_url: str, api_key: str, path: str, body: dict, timeout: float = 30.0) -> dict:
        resp = requests.post(
            f"{base_url}{path}",
            headers={"Authorization": api_key, "Content-Type": "application/json"},
            json=body,
            timeout=timeout,
        )
        try:
            resp.raise_for_status()
        except requests.HTTPError as exc:
            platform_error = _parse_platform_error(exc)
            if platform_error is not None:
                raise platform_error from exc
            raise
        payload = resp.json()
        if not isinstance(payload, dict) or not payload.get("success"):
            error = payload if isinstance(payload, dict) else {}
            code = error.get("code")
            raise XiangongyunApiError(
                f"仙宫云 API 调用失败: {path} {str(payload)[:200]}",
                code=code if isinstance(code, int) else None,
                msg=str(error.get("msg") or ""),
            )
        return payload.get("data") or {}

    # ==================== 一键开通（deploy 配置的镜像） ====================

    _PROVISION_IMAGE_TYPES = frozenset({"public", "community", "private"})

    def _provision_setting(self, field: str, default: Any) -> Any:
        """一键开通参数读动态配置 ``xiangongyun.provision.<field>``，空值/非法值回落默认值。

        调用方在 ``asyncio.to_thread`` 里执行（同步读库，不阻塞事件循环）。
        """
        value = get_dynamic_config_value("xiangongyun", "provision", field, default=default)
        if value is None or (isinstance(value, str) and not value.strip()):
            return default
        if isinstance(default, int) and not isinstance(default, bool):
            try:
                return int(str(value).strip())
            except (TypeError, ValueError):
                logger.warning(
                    "仙宫云一键开通配置 xiangongyun.provision.%s=%r 不是整数，回落 %r", field, value, default
                )
                return default
        if isinstance(default, str):
            return str(value).strip()  # 后台录入常带首尾空格，原样发给平台会被拒
        return value

    def deploy_instance(self, api_key: str, base_url: str, name: str = "") -> str:
        """用用户自己的 Token deploy；实例与费用均归该 Token 所属账号。

        机型 / 机房 / 镜像取动态配置 ``xiangongyun.provision.*``（后台「系统配置」可改，热更新），
        未配置时回落 config/constant.py 的 ``XGY_PROVISION_*`` 默认值。
        """
        image_type = str(self._provision_setting("image_type", XGY_PROVISION_IMAGE_TYPE)).strip().lower()
        if image_type not in self._PROVISION_IMAGE_TYPES:
            logger.warning(
                "仙宫云一键开通镜像类型 %r 非法（应为 public/community/private），回落 %r",
                image_type, XGY_PROVISION_IMAGE_TYPE,
            )
            image_type = XGY_PROVISION_IMAGE_TYPE
        body = {
            "gpu_model": self._provision_setting("gpu_model", XGY_PROVISION_GPU_MODEL),
            "gpu_count": XGY_PROVISION_GPU_COUNT,
            "data_center_id": self._provision_setting("data_center_id", XGY_PROVISION_DATA_CENTER_ID),
            "image": self._provision_setting("image", XGY_PROVISION_IMAGE),
            "image_type": image_type,
            "name": name or f"{XGY_PROVISION_NAME_PREFIX}-{time.strftime('%Y%m%d')}",
        }
        data = self._api_post(
            base_url, api_key, "/open/instance/deploy", body,
            timeout=XGY_PROVISION_DEPLOY_TIMEOUT_SECONDS,
        )
        instance_uuid = self._extract_instance_id(data)
        if not instance_uuid:
            raise RuntimeError(
                f"仙宫云 deploy 响应未包含实例 ID（响应形态需人工核对平台文档）: {str(data)[:200]}"
            )
        return instance_uuid

    @staticmethod
    def _extract_instance_id(data: Any) -> Optional[str]:
        if isinstance(data, str) and data.strip():
            return data.strip()
        if isinstance(data, dict):
            for key in ("id", "instance_id", "instanceId", "uuid"):
                value = data.get(key)
                if isinstance(value, (str, int)) and str(value).strip():
                    return str(value).strip()
            for key in ("instance", "data"):
                nested = data.get(key)
                if isinstance(nested, dict):
                    found = XiangongyunInstanceManager._extract_instance_id(nested)
                    if found:
                        return found
        return None

    def probe_provision_status(self, api_key: str, base_url: str, instance_uuid: str) -> dict:
        """单步探测平台状态与 ComfyUI 就绪，供 Web 端点 to_thread 调用。"""
        try:
            data = self._api_get(base_url, api_key, f"/open/instance/{instance_uuid}")
            status = str(data.get("status") or "").lower()
        except (requests.RequestException, RuntimeError) as exc:
            logger.warning(f"仙宫云开通探测查询实例状态失败（下一轮重试）: uuid={instance_uuid}, {exc}")
            return {"status": "", "comfy_ready": False}
        comfy_ready = False
        if status == _STATUS_RUNNING:
            comfy_ready = self._probe_comfyui_ready(self.comfyui_base_url(instance_uuid))
        return {"status": status, "comfy_ready": comfy_ready}

    @staticmethod
    def _probe_comfyui_ready(comfyui_base: str) -> bool:
        try:
            resp = requests.get(f"{comfyui_base}/system_stats", timeout=8)
            return resp.status_code == 200
        except requests.RequestException:
            return False

    def register_provisioned_instance(self, instance_uuid: str) -> None:
        super().register_provisioned_instance(instance_uuid)
        logger.info(f"仙宫云实例已登记入池: uuid={instance_uuid}")

    def destroy_instance(self, api_key: str, base_url: str, instance_uuid: str) -> dict:
        """平台销毁实例（数据不可恢复）；摘池由 admin 在成功后处理。"""
        return self._api_post(
            base_url, api_key, "/open/instance/shutdown_destroy", {"id": instance_uuid}
        )


# 模块级单例：驱动与看门狗共享（scheduler 进程内唯一）
xiangongyun_instance_manager = XiangongyunInstanceManager()
