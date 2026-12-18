"""场景双锚点解析（location.anchor_json，GLB 唯一权威改造 §30）。

3D 空间彻底替换为「网页版编辑器 + GLB 唯一权威」后，0° 场景照 / 180° 桶图
所需的双锚点（setAnchor('default'|'opposite', ...)）不再从
location.three_scene_code 世界代码解析，而是由编辑器摆锚点后直接落库到
location.anchor_json。

数据结构（与 three_code.extract_anchor_cameras 输出同构，下游只换读取源）::

    {
        "default":  {"eye": {"x":..,"y":..,"z":..},
                     "target": {"x":..,"y":..,"z":..},
                     "fov": 45.0} | None,
        "opposite": 同构 | None,
    }

fail-open 口径与 extract_anchor_cameras 一致：任一侧缺失/脏数据只让该侧为
None，另一侧与调用方不受影响。
"""
import json
import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

ANCHOR_NAMES = ("default", "opposite")


def _parse_point(value: Any) -> Optional[Dict[str, float]]:
    """解析 {x,y,z} 点；缺项/非数 → None。"""
    if not isinstance(value, dict):
        return None
    try:
        point = {
            "x": float(value["x"]),
            "y": float(value["y"]),
            "z": float(value["z"]),
        }
    except (KeyError, TypeError, ValueError):
        return None
    return point


def _parse_fov(value: Any) -> float:
    try:
        fov = float(value)
    except (TypeError, ValueError):
        return 45.0
    return fov if fov > 0 else 45.0


def normalize_anchor(value: Any) -> Optional[Dict[str, Any]]:
    """单锚点归一：合法 → {eye,target,fov}；eye/target 缺失或脏 → None。"""
    if not isinstance(value, dict):
        return None
    eye = _parse_point(value.get("eye"))
    target = _parse_point(value.get("target"))
    if eye is None or target is None:
        return None
    return {
        "eye": eye,
        "target": target,
        "fov": _parse_fov(value.get("fov")),
    }


def parse_anchor_json(raw: Any) -> Dict[str, Optional[Dict[str, Any]]]:
    """解析 anchor_json（dict 或 JSON 字符串）→ 双锚点结构。

    fail-open：非法 JSON / 非对象 / 脏字段 → {'default': None, 'opposite': None}。
    """
    anchors: Dict[str, Optional[Dict[str, Any]]] = {
        "default": None,
        "opposite": None,
    }
    data = raw
    if isinstance(data, str):
        text = data.strip()
        if not text:
            return anchors
        try:
            data = json.loads(text)
        except (TypeError, ValueError, json.JSONDecodeError):
            logger.warning("location.anchor_json 非法 JSON，按无锚点处理")
            return anchors
    if not isinstance(data, dict):
        return anchors
    for name in ANCHOR_NAMES:
        anchors[name] = normalize_anchor(data.get(name))
    return anchors


def has_any_anchor(raw: Any) -> bool:
    """anchor_json（或任意来源）是否至少有一侧可用锚点。"""
    anchors = parse_anchor_json(raw)
    return anchors["default"] is not None or anchors["opposite"] is not None


def resolve_location_anchors(location: Any) -> Dict[str, Optional[Dict[str, Any]]]:
    """场景双锚点统一读取入口。

    优先级：location.anchor_json（编辑器摆点，唯一权威）→ 迁移期回退
    location.three_scene_code 世界代码末尾的 setAnchor 行（存量场景在编辑器
    重新摆点落库 anchor_json 后移除该回退，见 §30 迁移计划）。
    """
    anchors = parse_anchor_json(getattr(location, "anchor_json", None))
    if anchors["default"] is not None or anchors["opposite"] is not None:
        return anchors
    # 迁移期回退：世界代码 setAnchor（编辑器锚点全量落库后删除）。
    try:
        from services.storyboard_spatial.three_code import extract_anchor_cameras
        fallback = extract_anchor_cameras(getattr(location, "three_scene_code", None))
    except Exception:
        logger.exception("world-code 锚点回退解析失败，按无锚点处理")
        return anchors
    for name in ANCHOR_NAMES:
        if anchors[name] is None:
            anchors[name] = normalize_anchor(fallback.get(name))
    return anchors