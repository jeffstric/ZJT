"""仙宫云一键开通参数（镜像/类型/机型/机房）的配置定义与四份 YAML 同步。"""
from pathlib import Path

import yaml

from config import constant
from config.default_configs import DEFAULT_CONFIGS

ROOT = Path(__file__).resolve().parents[2]
EXPECTED_KEYS = {
    "xiangongyun.provision.image",
    "xiangongyun.provision.image_type",
    "xiangongyun.provision.gpu_model",
    "xiangongyun.provision.data_center_id",
}
# YAML 里的种子值必须与常量默认值一致：存量部署靠启动时按 YAML 种入 system_config，
# 两边不一致会出现「换个环境，一键开通部署的镜像悄悄变了」。
EXPECTED_VALUES = {
    "image": constant.XGY_PROVISION_IMAGE,
    "image_type": constant.XGY_PROVISION_IMAGE_TYPE,
    "gpu_model": constant.XGY_PROVISION_GPU_MODEL,
    "data_center_id": str(constant.XGY_PROVISION_DATA_CENTER_ID),
}


def test_provision_keys_registered_as_editable_non_sensitive_strings():
    definitions = {item["key"]: item for item in DEFAULT_CONFIGS}
    assert EXPECTED_KEYS <= set(definitions)
    for key in EXPECTED_KEYS:
        assert definitions[key]["value_type"] == "string"
        assert definitions[key]["editable"] is True
        assert definitions[key]["is_sensitive"] is False


def test_provision_values_synchronized_to_all_yaml_bases():
    for filename in (
        "config.example.yml",
        "config_prod.base.yaml",
        "config_dev.base.yml",
        "config_unit.base.yml",
    ):
        with (ROOT / filename).open("r", encoding="utf-8") as config_file:
            provision = yaml.safe_load(config_file)["xiangongyun"]["provision"]
        assert provision == EXPECTED_VALUES, filename
