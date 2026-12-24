"""智剧一键通配置定义：四份 YAML 同步、default_configs 注册、实现方注册与后台卡片口径。"""
import json
from pathlib import Path

import yaml

from config.default_configs import DEFAULT_CONFIGS
from config.unified_config import (
    ALL_IMPLEMENTATIONS,
    ALL_TASK_CONFIGS,
    DriverImplementation,
    TaskProvider,
    TaskTypeId,
)

ROOT = Path(__file__).resolve().parents[2]

YAML_FILES = (
    "config.example.yml",
    "config_prod.base.yaml",
    "config_dev.base.yml",
    "config_unit.base.yml",
)

YIJIANTONG_IMPLEMENTATIONS = (
    DriverImplementation.MINIMAX_H3_REFERENCE_YIJIANTONG_V1,
    DriverImplementation.MINIMAX_H3_I2V_YIJIANTONG_V1,
    DriverImplementation.MINIMAX_H3_KEYFRAME_REF_YIJIANTONG_V1,
    DriverImplementation.MINIMAX_H3_CHAR_REPLACE_YIJIANTONG_V1,
)


def test_yaml_bases_all_declare_yijiantong_section():
    """四份入库 YAML 必须同步声明 yijiantong.api_key + yijiantong.base_url"""
    for filename in YAML_FILES:
        with (ROOT / filename).open("r", encoding="utf-8") as config_file:
            section = yaml.safe_load(config_file)["yijiantong"]
        assert "api_key" in section, filename
        assert "base_url" in section, filename


def test_base_url_left_empty_in_runtime_bases():
    """base_url 刻意留空（供应商未定）：不设兜底域名，驱动提交阶段明确报错"""
    for filename in ("config.example.yml", "config_prod.base.yaml", "config_dev.base.yml"):
        with (ROOT / filename).open("r", encoding="utf-8") as config_file:
            section = yaml.safe_load(config_file)["yijiantong"]
        assert section["base_url"] == "", filename
        assert section["api_key"] == "", filename


def test_default_configs_registration():
    definitions = {item["key"]: item for item in DEFAULT_CONFIGS}

    api_key = definitions["yijiantong.api_key"]
    assert api_key["value_type"] == "string"
    assert api_key["editable"] is True
    assert api_key["is_sensitive"] is True
    assert api_key["quick_config"] is True

    base_url = definitions["yijiantong.base_url"]
    assert base_url["value_type"] == "string"
    assert base_url["editable"] is True
    assert base_url["is_sensitive"] is False
    # base_url 不进快速配置卡片：后台只让管理员填密钥
    assert base_url["quick_config"] is False


def test_realism_lora_strength_registered():
    """去油腻 LoRA 强度键：float、可编辑、不敏感；不进快速配置卡片（卡片仍只暴露密钥）。"""
    definitions = {item["key"]: item for item in DEFAULT_CONFIGS}

    lora = definitions["yijiantong.realism_lora_strength"]
    assert lora["value_type"] == "float"
    assert lora["editable"] is True
    assert lora["is_sensitive"] is False
    assert lora["quick_config"] is False


def test_realism_lora_strength_declared_in_yaml_bases():
    """四份入库 YAML 同步声明；运行环境默认常开 0.6（runbook 推荐的人物参考默认档），单测环境关闭。

    该键未随迁移种入 DB 行，取值靠这里的 YAML 兜底生效（config_{env}.base 与本地 config_{env}.yml 深合并）。
    """
    for filename in YAML_FILES:
        with (ROOT / filename).open("r", encoding="utf-8") as config_file:
            section = yaml.safe_load(config_file)["yijiantong"]
        assert "realism_lora_strength" in section, filename
        value = section["realism_lora_strength"]
        assert isinstance(value, (int, float)) and not isinstance(value, bool), filename
        assert value == (0 if filename == "config_unit.base.yml" else 0.6), filename


def test_implementation_configs_registered():
    configs = {item.name: item for item in ALL_IMPLEMENTATIONS}
    for name in YIJIANTONG_IMPLEMENTATIONS:
        config = configs[name]
        assert config.provider == TaskProvider.YIJIANTONG
        # 可见性门控只依赖密钥（base_url 留空时管理页仍能看到条目）
        assert config.required_config_keys == ["yijiantong.api_key"]
        if name == DriverImplementation.MINIMAX_H3_KEYFRAME_REF_YIJIANTONG_V1:
            assert config.enabled is False
            assert config.is_enabled("minimax_h3_reference_to_video") is False
        else:
            assert config.enabled is True


def test_implementations_mounted_on_tasks():
    tasks = {config.id: config for config in ALL_TASK_CONFIGS}
    assert DriverImplementation.MINIMAX_H3_I2V_YIJIANTONG_V1 in tasks[TaskTypeId.MINIMAX_H3_IMAGE_TO_VIDEO].implementations
    reference_impls = tasks[TaskTypeId.MINIMAX_H3_REFERENCE_TO_VIDEO].implementations
    assert DriverImplementation.MINIMAX_H3_REFERENCE_YIJIANTONG_V1 in reference_impls
    assert DriverImplementation.MINIMAX_H3_KEYFRAME_REF_YIJIANTONG_V1 in reference_impls
    assert (
        DriverImplementation.MINIMAX_H3_CHAR_REPLACE_YIJIANTONG_V1
        in tasks[TaskTypeId.VIDEO_CHARACTER_REPLACE].implementations
    )


def test_admin_quick_config_card_exposes_only_api_key():
    """后台「快速配置」卡片只暴露密钥（不暴露 url / 名称标签）"""
    source = (ROOT / "web" / "js" / "admin.js").read_text(encoding="utf-8")
    start = source.index("id: 'yijiantong'")
    card = source[start:source.index("testEndpoint: null", start)]
    # 注释行不算配置内容
    card_code = "\n".join(line for line in card.splitlines() if not line.strip().startswith("//"))
    assert "configKeyMap: { api_key: 'yijiantong.api_key' }" in card_code
    assert "base_url" not in card_code
    assert "yijiantong.base_url" not in card_code
    assert "name:" not in card_code.split("fields:")[1].split("]")[0]


def test_i18n_keys_present_in_both_locales():
    expected = {
        "provider_yijiantong_name",
        "provider_yijiantong_desc",
        "provider_yijiantong_impacts",
        "field_api_key_placeholder_yijiantong",
        "field_api_key_help_yijiantong",
    }
    for locale in ("zh-CN", "en"):
        path = ROOT / "web" / "i18n" / "locales" / locale / "admin.json"
        with path.open("r", encoding="utf-8") as locale_file:
            data = json.load(locale_file)
        assert expected <= set(data), locale
