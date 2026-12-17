#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
配置检查工具模块

提供通用的配置检查功能，用于判断数据库中是否存在特定配置
"""

import logging
from typing import Dict, Any

logger = logging.getLogger(__name__)


def check_api_aggregator_config_exists(site_id: str) -> bool:
    """
    检查数据库中是否存在指定站点的API聚合器配置

    Args:
        site_id: 站点ID (如 site_1, site_2, ...)

    Returns:
        bool: 如果配置存在且完整返回True，否则返回False
    """
    try:
        from config.config_util import get_dynamic_config_value

        # 读取站点配置
        api_key = get_dynamic_config_value("api_aggregator", site_id, "api_key", default="")
        base_url = get_dynamic_config_value("api_aggregator", site_id, "base_url", default="")

        # site_0 base_url 为硬编码，只需检查 api_key
        if site_id == "site_0":
            return bool(api_key)

        # 检查配置是否完整
        return bool(api_key and base_url)

    except Exception as e:
        logger.warning(f"检查API聚合器配置 {site_id} 时出错: {e}")
        return False


def check_implementation_config_exists(implementation_name: str) -> bool:
    """
    检查指定实现方的配置是否存在

    优先读取 ImplementationConfig 中声明的 required_config_keys，
    统一检查所有依赖配置是否都有值。
    单个键支持 `|` 分隔的备选写法（如 autodl_wan3.api_key|autodl.api_key），
    任一备选键有值即视为该项满足（用于独立密钥 + 存量共享密钥兼容回落场景）。

    Args:
        implementation_name: 实现方名称

    Returns:
        bool: 如果配置存在且完整返回True，否则返回False
    """
    try:
        from config.config_util import get_dynamic_config_value
        from config.unified_config import UnifiedConfigRegistry

        # 获取实现方配置
        impl_config = UnifiedConfigRegistry.get_implementation(implementation_name)
        if not impl_config:
            return False

        # 检查声明的依赖配置键（每项为 AND；项内 `|` 分隔的备选键为 OR，任一有值即通过）
        for key in impl_config.required_config_keys:
            alternatives = [k.strip() for k in key.split('|') if k.strip()]
            if not any(
                get_dynamic_config_value(*alt.split('.'), default="")
                for alt in alternatives
            ):
                return False

        return True

    except Exception as e:
        logger.warning(f"检查实现方配置 {implementation_name} 时出错: {e}")
        return False


def get_available_api_aggregator_sites() -> Dict[str, Dict[str, Any]]:
    """
    获取所有可用的API聚合器站点信息

    Returns:
        Dict: 站点ID -> 站点信息映射
    """
    sites = {}
    for site_id in ['site_0', 'site_1', 'site_2', 'site_3', 'site_4', 'site_5']:
        if check_api_aggregator_config_exists(site_id):
            try:
                from config.config_util import get_dynamic_config_value
                site_name = get_dynamic_config_value("api_aggregator", site_id, "name", default=site_id)
                sites[site_id] = {
                    'site_id': site_id,
                    'site_name': site_name,
                    'implementation_name': f'gemini_image_preview_{site_id}_v1'
                }
            except Exception as e:
                logger.warning(f"获取站点 {site_id} 信息时出错: {e}")

    return sites
