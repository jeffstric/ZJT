"""
贵州数据宝（TopenRouter）HappyWan 视频驱动。
支持 happywan / happywan-prime 的文生视频、首尾帧和全模态参考生视频。
"""
from typing import Any, Dict

from config.config_util import get_dynamic_config_value
from config.constant import TOPENROUTER_API_BASE_URL, TOPENROUTER_SUBMIT_TIMEOUT_SECONDS
from config.unified_config import DriverImplementation, HappyWanTopenrouterConfig, TaskTypeId
from .happywan_dashscope_v1_driver import HappyWanDashscopeV1Driver


class HappyWanTopenrouterV1Driver(HappyWanDashscopeV1Driver):
    def __init__(
        self,
        driver_name: str = DriverImplementation.HAPPYWAN_TOPENROUTER_V1,
        driver_type: int = TaskTypeId.HAPPYWAN_IMAGE_TO_VIDEO,
    ):
        super().__init__(driver_name=driver_name, driver_type=driver_type)

    def _load_api_key(self) -> str:
        return get_dynamic_config_value("topenrouter", "api_key", default="")

    def _resolve_base_url(self) -> str:
        return get_dynamic_config_value(
            "topenrouter", "base_url", default=""
        ).rstrip("/") or TOPENROUTER_API_BASE_URL

    def _required_config(self) -> Dict[str, str]:
        return {"TopenRouter API Key": self._api_key}

    def _build_request_result(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "url": f"{self._base_url}{HappyWanTopenrouterConfig.CREATE_TASK_PATH}",
            "method": "POST",
            "json": payload,
            "headers": {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._api_key}",
            },
            "timeout": TOPENROUTER_SUBMIT_TIMEOUT_SECONDS,
        }

    def build_check_query(self, project_id: str) -> Dict[str, Any]:
        return {
            "url": f"{self._base_url}{HappyWanTopenrouterConfig.TASKS_PATH}/{project_id}",
            "method": "GET",
            "headers": {"Authorization": f"Bearer {self._api_key}"},
            "timeout": self._timeout,
        }


class HappyWanTopenrouterR2VV1Driver(HappyWanTopenrouterV1Driver):
    TASK_MODE = "r2v"

    def __init__(self):
        super().__init__(
            driver_name=DriverImplementation.HAPPYWAN_TOPENROUTER_R2V_V1,
            driver_type=TaskTypeId.HAPPYWAN_REFERENCE_TO_VIDEO,
        )


class HappyWanTopenrouterT2VV1Driver(HappyWanTopenrouterV1Driver):
    TASK_MODE = "t2v"

    def __init__(self):
        super().__init__(
            driver_name=DriverImplementation.HAPPYWAN_TOPENROUTER_T2V_V1,
            driver_type=TaskTypeId.HAPPYWAN_TEXT_TO_VIDEO,
        )


class HappyWanPrimeTopenrouterV1Driver(HappyWanTopenrouterV1Driver):
    MODEL = HappyWanTopenrouterConfig.MODEL_PRIME

    def __init__(self):
        super().__init__(
            driver_name=DriverImplementation.HAPPYWAN_PRIME_TOPENROUTER_V1,
            driver_type=TaskTypeId.HAPPYWAN_PRIME_IMAGE_TO_VIDEO,
        )


class HappyWanPrimeTopenrouterR2VV1Driver(HappyWanTopenrouterR2VV1Driver):
    MODEL = HappyWanTopenrouterConfig.MODEL_PRIME

    def __init__(self):
        HappyWanTopenrouterV1Driver.__init__(
            self,
            driver_name=DriverImplementation.HAPPYWAN_PRIME_TOPENROUTER_R2V_V1,
            driver_type=TaskTypeId.HAPPYWAN_PRIME_REFERENCE_TO_VIDEO,
        )


class HappyWanPrimeTopenrouterT2VV1Driver(HappyWanTopenrouterT2VV1Driver):
    MODEL = HappyWanTopenrouterConfig.MODEL_PRIME

    def __init__(self):
        HappyWanTopenrouterV1Driver.__init__(
            self,
            driver_name=DriverImplementation.HAPPYWAN_PRIME_TOPENROUTER_T2V_V1,
            driver_type=TaskTypeId.HAPPYWAN_PRIME_TEXT_TO_VIDEO,
        )
