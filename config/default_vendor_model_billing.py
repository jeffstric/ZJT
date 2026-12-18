"""
大模型分段计费「代码默认档位」目录。

用途：
- 管理后台「还原默认档位」时，按 (vendor_name, model_name) 覆盖写回 vendor_model
- 与迁移脚本中的初始/调价意图对齐；后续改官方价时请同步维护本文件

单位约定：
- 成本单价使用 元/百万 token（input/out/cache_yuan_per_m）
- 也可直接写 input/out/cache_token_threshold（每 N token 扣 1 算力）；与单价二选一，优先阈值
- commission_rate：抽成 0~1，默认 0
- raw_token_threshold：分段上界；None 表示无上限兜底档
- time_period：计费时段 normal(默认)/peak/off_peak；同一(vendor,model,分段)可配多时段档
  扣费时按 token_log.created_at 判断峰谷，命中对应时段档，无则回退 normal
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

# 每条：vendor_name + model_name + tiers[]
# tiers 字段：
#   raw_token_threshold: Optional[int]
#   input_yuan_per_m / out_yuan_per_m / cache_yuan_per_m  或
#   input_token_threshold / out_token_threshold / cache_read_threshold
#   commission_rate: float = 0
#   time_period: str = 'normal'  # normal / peak / off_peak
DEFAULT_VENDOR_MODEL_BILLING: List[Dict[str, Any]] = [
    # ---------- DeepSeek 官方（峰谷计费，2026-08-17 生效）----------
    # 高峰时段(北京时间 9-12,14-18)价格为空闲时段的 2 倍
    # input=缓存未命中输入价, cache=缓存命中输入价, out=输出价
    {
        "vendor_name": "deepseek",
        "model_name": "deepseek-v4-flash",
        "note": "DeepSeek 官方峰谷计费：高峰 3/9/0.10，空闲 1.5/4.5/0.05 元/百万",
        "tiers": [
            {
                "raw_token_threshold": None,
                "time_period": "peak",
                "input_yuan_per_m": 3.0,
                "out_yuan_per_m": 9.0,
                "cache_yuan_per_m": 0.10,
                "commission_rate": 0.0,
            },
            {
                "raw_token_threshold": None,
                "time_period": "off_peak",
                "input_yuan_per_m": 1.5,
                "out_yuan_per_m": 4.5,
                "cache_yuan_per_m": 0.05,
                "commission_rate": 0.0,
            },
        ],
    },
    {
        "vendor_name": "deepseek",
        "model_name": "deepseek-v4-pro",
        "note": "DeepSeek 官方峰谷计费：高峰 9/27/0.30，空闲 4.5/13.5/0.15 元/百万",
        "tiers": [
            {
                "raw_token_threshold": None,
                "time_period": "peak",
                "input_yuan_per_m": 9.0,
                "out_yuan_per_m": 27.0,
                "cache_yuan_per_m": 0.30,
                "commission_rate": 0.0,
            },
            {
                "raw_token_threshold": None,
                "time_period": "off_peak",
                "input_yuan_per_m": 4.5,
                "out_yuan_per_m": 13.5,
                "cache_yuan_per_m": 0.15,
                "commission_rate": 0.0,
            },
        ],
    },
    {
        "vendor_name": "deepseek",
        "model_name": "deepseek-v4-flash-vision-exp",
        "note": "DeepSeek 官方峰谷计费（与 flash 同价）：高峰 3/9/0.10，空闲 1.5/4.5/0.05 元/百万",
        "tiers": [
            {
                "raw_token_threshold": None,
                "time_period": "peak",
                "input_yuan_per_m": 3.0,
                "out_yuan_per_m": 9.0,
                "cache_yuan_per_m": 0.10,
                "commission_rate": 0.0,
            },
            {
                "raw_token_threshold": None,
                "time_period": "off_peak",
                "input_yuan_per_m": 1.5,
                "out_yuan_per_m": 4.5,
                "cache_yuan_per_m": 0.05,
                "commission_rate": 0.0,
            },
        ],
    },
    # ---------- zjt_api 挂载 DeepSeek（与官方同步调价）----------
    {
        "vendor_name": "zjt_api",
        "model_name": "deepseek-v4-flash",
        "note": "zjt_api / deepseek-v4-flash",
        "tiers": [
            {
                "raw_token_threshold": None,
                "input_yuan_per_m": 1.0,
                "out_yuan_per_m": 2.0,
                "cache_yuan_per_m": 0.02,
                "commission_rate": 0.0,
            },
        ],
    },
    {
        "vendor_name": "zjt_api",
        "model_name": "deepseek-v4-pro",
        "note": "zjt_api / deepseek-v4-pro（降价后）",
        "tiers": [
            {
                "raw_token_threshold": None,
                "input_yuan_per_m": 3.0,
                "out_yuan_per_m": 6.0,
                "cache_yuan_per_m": 0.025,
                "commission_rate": 0.0,
            },
        ],
    },
    # ---------- 火山引擎 DeepSeek ----------
    {
        "vendor_name": "volcengine",
        "model_name": "deepseek-v4-flash",
        "note": "火山方舟：0.001/0.002/0.0002 元/千 → 1/2/0.2 元/百万",
        "tiers": [
            {
                "raw_token_threshold": None,
                "input_yuan_per_m": 1.0,
                "out_yuan_per_m": 2.0,
                "cache_yuan_per_m": 0.2,
                "commission_rate": 0.0,
            },
        ],
    },
    {
        "vendor_name": "volcengine",
        "model_name": "deepseek-v4-pro",
        "note": "火山方舟：0.012/0.024/0.001 元/千 → 12/24/1 元/百万",
        "tiers": [
            {
                "raw_token_threshold": None,
                "input_yuan_per_m": 12.0,
                "out_yuan_per_m": 24.0,
                "cache_yuan_per_m": 1.0,
                "commission_rate": 0.0,
            },
        ],
    },
    # ---------- 中国移动 DeepSeek（MoMA 官方刊例价，峰谷两档，2026-12-17 生效）----------
    # 高峰时段(北京时间工作日 9-12,14-18)价格为空闲时段的 2 倍，与 no_188 迁移初始档一致
    {
        "vendor_name": "china_mobile",
        "model_name": "deepseek-v4-flash",
        "note": "中国移动 DeepSeek-V4.1-Flash-1017（企业版）峰谷计费：高峰 2/8/0.04，空闲 1/4/0.02 元/百万",
        "tiers": [
            {
                "raw_token_threshold": None,
                "time_period": "peak",
                "input_yuan_per_m": 2.0,
                "out_yuan_per_m": 8.0,
                "cache_yuan_per_m": 0.04,
                "commission_rate": 0.0,
            },
            {
                "raw_token_threshold": None,
                "time_period": "off_peak",
                "input_yuan_per_m": 1.0,
                "out_yuan_per_m": 4.0,
                "cache_yuan_per_m": 0.02,
                "commission_rate": 0.0,
            },
        ],
    },
    # ---------- 火山引擎 GLM ----------
    {
        "vendor_name": "volcengine",
        "model_name": "glm-5.3-flash",
        "note": "火山方舟 GLM-5.3-Flash：输入/输出/缓存命中 0.8/2.8/0.23 元/百万",
        "tiers": [
            {
                "raw_token_threshold": None,
                "input_yuan_per_m": 0.8,
                "out_yuan_per_m": 2.8,
                "cache_yuan_per_m": 0.23,
                "commission_rate": 0.0,
            },
        ],
    },
    # ---------- 智谱 BigModel 国内站 GLM ----------
    {
        "vendor_name": "glmcn",
        "model_name": "glm-5.3",
        "note": "智谱 BigModel 官方 GLM-5.3：输入/输出/缓存命中 8/28/2.3 元/百万",
        "tiers": [
            {
                "raw_token_threshold": None,
                "input_yuan_per_m": 8.0,
                "out_yuan_per_m": 28.0,
                "cache_yuan_per_m": 2.3,
                "commission_rate": 0.0,
            },
        ],
    },
    {
        "vendor_name": "glmcn",
        "model_name": "glm-5.3-flash",
        "note": "智谱 BigModel 官方 GLM-5.3-Flash（与火山方舟同价）：输入/输出/缓存命中 0.8/2.8/0.23 元/百万",
        "tiers": [
            {
                "raw_token_threshold": None,
                "input_yuan_per_m": 0.8,
                "out_yuan_per_m": 2.8,
                "cache_yuan_per_m": 0.23,
                "commission_rate": 0.0,
            },
        ],
    },
    # ---------- 阿里云 Qwen 分段 ----------
    {
        "vendor_name": "aliyun",
        "model_name": "qwen3.5-plus",
        "note": "qwen3.5-plus 三段计费",
        "tiers": [
            {
                "raw_token_threshold": 128000,
                "input_token_threshold": 50000,
                "out_token_threshold": 8334,
                "cache_read_threshold": 500000,
                "commission_rate": 0.0,
            },
            {
                "raw_token_threshold": 256000,
                "input_token_threshold": 20000,
                "out_token_threshold": 3334,
                "cache_read_threshold": 200000,
                "commission_rate": 0.0,
            },
            {
                "raw_token_threshold": None,
                "input_token_threshold": 10000,
                "out_token_threshold": 1667,
                "cache_read_threshold": 100000,
                "commission_rate": 0.0,
            },
        ],
    },
    {
        "vendor_name": "aliyun",
        "model_name": "qwen3.6-plus",
        "note": "qwen3.6-plus 两段计费",
        "tiers": [
            {
                "raw_token_threshold": 256000,
                "input_token_threshold": 20000,
                "out_token_threshold": 3334,
                "cache_read_threshold": 200000,
                "commission_rate": 0.0,
            },
            {
                "raw_token_threshold": None,
                "input_token_threshold": 5000,
                "out_token_threshold": 834,
                "cache_read_threshold": 50000,
                "commission_rate": 0.0,
            },
        ],
    },
    # ---------- Ollama 本地模型（与 20260417_ollama_data 阈值对齐）----------
    {
        "vendor_name": "ollama",
        "model_name": "qwen3.8:27b",
        "note": "Ollama 本地 Qwen3.8-27B，阈值对齐既有 ollama 模型",
        "tiers": [
            {
                "raw_token_threshold": None,
                "input_token_threshold": 200000,
                "out_token_threshold": 10000,
                "cache_read_threshold": 100000,
                "commission_rate": 0.0,
            },
        ],
    },
    # ---------- vLLM 本地推理 qwen3.8:27b：已停用，刻意不登记 ----------
    # 2026-12-15（no_179）：vllm 供应商已切换到 Qwen4，qwen3.8:27b 的 vLLM 实例已下线、
    # 选中必 404，vendor_model 关联已删除。此处若保留默认档位，后台
    # 「还原默认档位」会删除后重建关联，把已下架的模型重新挂回 /api/models。
    # ollama × qwen3.8:27b 仍在上方登记，不受影响；需要恢复 vllm 侧请回滚 no_179。
    # ---------- vLLM 本地推理 Qwen4（阈值与既有本地模型对齐）----------
    {
        "vendor_name": "vllm",
        "model_name": "qwen4-35b-a3b",
        "note": "vLLM Qwen4-35B-A3B（NVFP4），阈值对齐既有本地模型",
        "tiers": [
            {
                "raw_token_threshold": None,
                "input_token_threshold": 200000,
                "out_token_threshold": 10000,
                "cache_read_threshold": 100000,
                "commission_rate": 0.0,
            },
        ],
    },
    # ---------- 小米 MiMo（Token Plan 套餐，按官方按量价折算，V2.5 2026-09-05 / V2.6 2026-09-22）----------
    {
        "vendor_name": "mimo",
        "model_name": "mimo-v2.5",
        "note": "小米 MiMo 官方按量价：输入(未命中)1/输出2/缓存命中0.02 元/百万",
        "tiers": [
            {
                "raw_token_threshold": None,
                "input_yuan_per_m": 1.0,
                "out_yuan_per_m": 2.0,
                "cache_yuan_per_m": 0.02,
                "commission_rate": 0.0,
            },
        ],
    },
    {
        "vendor_name": "mimo",
        "model_name": "mimo-v2.5-pro",
        "note": "小米 MiMo 官方按量价：输入(未命中)3/输出6/缓存命中0.025 元/百万",
        "tiers": [
            {
                "raw_token_threshold": None,
                "input_yuan_per_m": 3.0,
                "out_yuan_per_m": 6.0,
                "cache_yuan_per_m": 0.025,
                "commission_rate": 0.0,
            },
        ],
    },
    {
        "vendor_name": "mimo",
        "model_name": "mimo-v2.6-flash",
        "note": "小米 MiMo V2.6 Flash 官方按量价对齐 mimo-v2.5：输入(未命中)1/输出2/缓存命中0.02 元/百万",
        "tiers": [
            {
                "raw_token_threshold": None,
                "input_yuan_per_m": 1.0,
                "out_yuan_per_m": 2.0,
                "cache_yuan_per_m": 0.02,
                "commission_rate": 0.0,
            },
        ],
    },
    {
        "vendor_name": "mimo",
        "model_name": "mimo-v2.6-pro",
        "note": "小米 MiMo V2.6 Pro 官方按量价对齐 mimo-v2.5-pro：输入(未命中)3/输出6/缓存命中0.025 元/百万",
        "tiers": [
            {
                "raw_token_threshold": None,
                "input_yuan_per_m": 3.0,
                "out_yuan_per_m": 6.0,
                "cache_yuan_per_m": 0.025,
                "commission_rate": 0.0,
            },
        ],
    },
]


def _index() -> Dict[Tuple[str, str], Dict[str, Any]]:
    idx: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for item in DEFAULT_VENDOR_MODEL_BILLING:
        key = (str(item["vendor_name"]), str(item["model_name"]))
        idx[key] = item
    return idx


_INDEX = None


def _get_index() -> Dict[Tuple[str, str], Dict[str, Any]]:
    global _INDEX
    if _INDEX is None:
        _INDEX = _index()
    return _INDEX


def list_defaults_for_model(model_name: str) -> List[Dict[str, Any]]:
    """返回某模型在所有供应商下的默认档位定义（深拷贝结构）。"""
    name = (model_name or "").strip()
    return [
        {
            "vendor_name": item["vendor_name"],
            "model_name": item["model_name"],
            "note": item.get("note") or "",
            "tiers": [dict(t) for t in (item.get("tiers") or [])],
        }
        for item in DEFAULT_VENDOR_MODEL_BILLING
        if item.get("model_name") == name
    ]


def get_default_for_vendor_model(vendor_name: str, model_name: str) -> Optional[Dict[str, Any]]:
    item = _get_index().get((vendor_name, model_name))
    if not item:
        return None
    return {
        "vendor_name": item["vendor_name"],
        "model_name": item["model_name"],
        "note": item.get("note") or "",
        "tiers": [dict(t) for t in (item.get("tiers") or [])],
    }


def list_default_vendor_names_for_model(model_name: str) -> List[str]:
    return [d["vendor_name"] for d in list_defaults_for_model(model_name)]


def has_defaults_for_model(model_name: str) -> bool:
    return bool(list_defaults_for_model(model_name))
