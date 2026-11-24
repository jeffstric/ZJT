"""仙宫云实例池配置定义与三 base 同步。"""
from pathlib import Path

import yaml

from config.default_configs import DEFAULT_CONFIGS

ROOT = Path(__file__).resolve().parents[2]
EXPECTED_KEYS = {"xiangongyun.pool.strategy"} | {
    f"xiangongyun.pool.{slot}.{field}"
    for slot in range(1, 8)
    for field in ("instance_uuid", "note")
}


def test_pool_keys_registered_as_editable_non_sensitive_strings():
    definitions = {item["key"]: item for item in DEFAULT_CONFIGS}
    assert EXPECTED_KEYS <= set(definitions)
    for key in EXPECTED_KEYS:
        assert definitions[key]["value_type"] == "string"
        assert definitions[key]["editable"] is True
        assert definitions[key]["is_sensitive"] is False


def test_pool_keys_synchronized_to_all_yaml_bases_with_string_slots():
    for filename in (
        "config.example.yml",
        "config_prod.base.yaml",
        "config_dev.base.yml",
        "config_unit.base.yml",
    ):
        with (ROOT / filename).open("r", encoding="utf-8") as config_file:
            pool = yaml.safe_load(config_file)["xiangongyun"]["pool"]
        assert pool["strategy"] == "least_busy"
        for slot in range(1, 8):
            assert str(slot) in pool
            assert slot not in pool
            assert pool[str(slot)]["instance_uuid"] == ""
            assert pool[str(slot)]["note"] == ""
