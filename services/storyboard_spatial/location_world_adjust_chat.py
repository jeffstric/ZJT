# -*- coding: utf-8 -*-
"""场景 3D 空间「对话调整布景」：单轮 LLM 结构化操作提取。

与分镜级 ``storyboard_scene_adjust_chat``（只移动角色/道具、改机位）不同，
本模块面向 location 级**布景世界**：

- ``makeStage``：盒状体块（墙、台阶、地面、家具块）；
- ``makeProp``：布景物件（可带 ``id`` 注册键与外形）。

支持三类操作：``move``（改 x/z/y）、``delete``（删除调用）、``add``（新增
参数化 makeStage 体块或基础外形 makeProp 道具）。LLM 只输出 JSON 操作，
服务端按当前世界代码解析
出的对象清单做 target 白名单与数值 clamp，前端再把操作精确应用到代码调用
（不整份重写世界代码，避免破坏 makeProp 的 build 外形函数与 setAnchor 双
锚点）。本模块**不落库**；用户在预览里确认后仍走 PUT /api/locations/{id}。

全部阻塞 LLM 调用经 ``asyncio.to_thread`` + ``asyncio.wait_for`` 包装，
符合项目异步非阻塞红线。
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import math
import re
from typing import Any, Dict, List, Optional, Tuple

from config.constant import (
    LOCATION_WORLD_ADJUST_LLM_TIMEOUT,
    LOCATION_WORLD_ADJUST_MAX_HISTORY_TURNS,
    LOCATION_WORLD_ADJUST_MAX_MESSAGE_CHARS,
    LOCATION_WORLD_ADJUST_MAX_OBJECTS,
    LOCATION_WORLD_ADJUST_MAX_OPERATIONS,
    LOCATION_WORLD_ADJUST_MAX_TOKENS,
    LOCATION_WORLD_ADJUST_NAME_MAX_CHARS,
    LOCATION_WORLD_ADJUST_POS_ABS_MAX,
    LOCATION_WORLD_ADJUST_STAGE_H_MAX,
    LOCATION_WORLD_ADJUST_STAGE_H_MIN,
    LOCATION_WORLD_ADJUST_STAGE_SIZE_MAX,
    LOCATION_WORLD_ADJUST_STAGE_SIZE_MIN,
    LOCATION_WORLD_ADJUST_TEMPERATURE,
    LOCATION_WORLD_ADJUST_Y_MAX,
    LOCATION_WORLD_ADJUST_Y_MIN,
)
from llm.llm_client_factory import get_llm_client
from services.storyboard_spatial.three_code import (
    extract_anchor_cameras,
    parse_prop_blocks,
    parse_stage_blocks,
)
from services.storyboard_spatial.three_framing_repair import _camera_basis

logger = logging.getLogger(__name__)

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)

# 「前 / 后」的默认约定：布景是给人看的画面，靠前 = 前景 = 靠近镜头，
# 靠后 = 背景 = 远离镜头。提示词引用这份词表；服务端若做方向核对也必须用它，
# 保证「告诉模型的」和「拿来核对的」是同一份定义。用户明确说了
# 「往深处 / 往里 / 远离镜头」或「靠近 / 朝镜头」时以明确说法为准。
TOWARD_CAMERA_WORDS = ("向前", "往前", "前移", "靠前")
AWAY_FROM_CAMERA_WORDS = ("向后", "往后", "后移", "靠后")

SYSTEM_PROMPT = (
    "你是 3D 场景布景编辑助手，按用户指令调整一个已有的 three.js 布景世界。"
    "坐标系为 Y-up 米制：地面 y=0，x/z 是水平面坐标。makeStage 是盒状体块，"
    "参数含中心 x/z、宽 width、深 depth、高 h、底部高度 y；makeProp 是布景"
    "物件，含落点 x/z、物件中心高度 y，基础外形 shape 只支持 box/sphere/rod。"
    "你会收到当前全部物件/体块清单（含唯一 target、名称、坐标与尺寸）、"
    "0° 照片机位的画面方向向量以及用户指令。\n"
    "只返回一个 JSON 对象，不要 Markdown、解释文字或代码块：\n"
    '{"operations":['
    '{"action":"move","kind":"stage|prop","target":"清单里的 target",'
    '"x":0,"z":0,"y":0},'
    '{"action":"delete","kind":"stage|prop","target":"清单里的 target"},'
    '{"action":"add","kind":"stage","name":"台阶","x":0,"z":2,'
    '"width":4,"depth":1.2,"h":0.18,"y":0},'
    '{"action":"add","kind":"prop","name":"纸箱","x":2,"z":1,'
    '"y":0.2,"shape":"box"}'
    '],"reason":"一句中文说明"}\n'
    "规则：\n"
    "1. move/delete 的 target 必须原样使用清单中的 target（优先唯一 id），"
    "不许发明清单外对象；move 输出**绝对坐标**，不是增量。\n"
    "2. 相对方位以给定的「画面右方向」「画面远离镜头方向」换算："
    "向右移动 = x/z 各加上 right 向量 × 距离；向画面深处/远处 = 加上 forward "
    "向量 × 距离；向镜头/近处则减去。其中"
    f"「{' / '.join(TOWARD_CAMERA_WORDS)}」一律指靠近镜头（减去 forward 向量），"
    f"「{' / '.join(AWAY_FROM_CAMERA_WORDS)}」一律指远离镜头（加上 forward 向量）；"
    "forward 只是画面深处向量的名字，不要把「向前」理解成沿 forward 方向。"
    "用户明确说了「往深处 / 往里 / 远离镜头」或「靠近 / 朝镜头」时，"
    "以用户明确说的为准。用户没说距离时按 0.5~1 米估算，"
    "并保持物体不穿墙、不与其他大家具明显重叠。\n"
    "3. 「删除所有/多个同类物件」时可为每个目标各给一条 delete，最多 "
    f"{LOCATION_WORLD_ADJUST_MAX_OPERATIONS} 条；只删用户明确点名的对象。\n"
    "4. add 用于用户要求新增的物件/体块：stage 适合墙、台阶、地面、柜体等"
    "方块结构；prop 适合小型道具。尺寸按用户描述换算成米，未指定时给合理"
    "默认值；新增坐标不能与现有大家具明显重叠。\n"
    "5. 不要输出 startScene/setAnchor/setCamera，不要修改或删除双锚点；"
    "与布景无关、无法理解或没有可执行改动时 operations 给空数组，"
    "并在 reason 里说明原因。\n"
    "6. 移动桌子时不要把旁边的椅子重复列入 operations：编辑器会自动让"
    "紧邻椅子随桌子成组平移；只有用户明确要求单独移动某把椅子时才输出"
    "该椅子的 move。"
)


def _finite(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _clean_text(value: Any, limit: int = LOCATION_WORLD_ADJUST_NAME_MAX_CHARS) -> str:
    """清理名称/注册键：去控制字符与引号反斜杠，避免生成非法 JS 字符串。"""
    text = str(value or "")
    text = re.sub(r"[\x00-\x1f\x7f'\"\\;`]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _reference_frame(world_code: str) -> Tuple[Tuple[float, float], Tuple[float, float]]:
    """返回 0° 锚点的 (right, forward) 水平单位向量。

    right=画面右，forward=画面深处。画面左右必须由机位 eye/target 的 lookAt
    相机基决定，与 world_chirality_convention.md 同源：直接取
    ``_camera_basis``（z_back = eye - target，x = up × z_back），水平面上即
    right = (-fz, fx)。注意 ``up × forward`` 算出来是画面**左**，不要手推
    叉积（曾因此把「向右移」执行成向左）。无有效锚点时按默认照片机位
    （-Z 朝 +Z 看）：forward=(0,1)，right=(-1,0)。
    """
    anchors = extract_anchor_cameras(world_code) or {}
    default = anchors.get("default") if isinstance(anchors, dict) else None
    try:
        eye = default["eye"]
        target = default["target"]
        basis = _camera_basis(
            (float(eye["x"]), float(eye["y"]), float(eye["z"])),
            (float(target["x"]), float(target["y"]), float(target["z"])),
        )
    except (KeyError, TypeError, ValueError):
        basis = None
    if basis is not None:
        x_axis, _y_axis, z_back = basis
        horizontal = math.hypot(z_back[0], z_back[2])
        if horizontal > 1e-4:
            # + 0.0 消掉 -0.0，提示词里不出「z=-0.00」
            return (
                (x_axis[0] + 0.0, x_axis[2] + 0.0),
                (-z_back[0] / horizontal + 0.0, -z_back[2] / horizontal + 0.0),
            )
    return (-1.0, 0.0), (0.0, 1.0)


def build_object_digest(world_code: str) -> Tuple[str, List[Dict[str, Any]]]:
    """解析世界代码，返回 (prompt 清单文本, 规范化对象列表)。

    对象项：``{kind, target, name, x, z, y, ...尺寸}``。target 对 prop 取
    注册键（options.id || 首参），对 stage 取首参名称。
    """
    objects: List[Dict[str, Any]] = []
    for block in parse_stage_blocks(world_code):
        x = (float(block["min_x"]) + float(block["max_x"])) / 2.0
        z = (float(block["min_z"]) + float(block["max_z"])) / 2.0
        name = str(block.get("name") or "").strip()
        if not name:
            continue
        objects.append({
            "kind": "stage",
            "target": name,
            "name": name,
            "x": x,
            "z": z,
            "y": float(block.get("y") or 0.0),
            "width": float(block.get("w") or 1.0),
            "depth": float(block.get("d") or 1.0),
            "h": float(block.get("h") or 1.0),
        })
    for prop in parse_prop_blocks(world_code):
        objects.append({
            "kind": "prop",
            "target": str(prop["key"]),
            "name": str(prop["name"]),
            "x": float(prop["x"]),
            "z": float(prop["z"]),
            "y": float(prop["y"]),
        })

    lines: List[str] = []
    for obj in objects[:LOCATION_WORLD_ADJUST_MAX_OBJECTS]:
        if obj["kind"] == "stage":
            lines.append(
                f'- [stage] target="{obj["target"]}" 名称="{obj["name"]}" '
                f'中心=({obj["x"]:.2f},{obj["z"]:.2f}) '
                f'宽={obj["width"]:.2f} 深={obj["depth"]:.2f} '
                f'高={obj["h"]:.2f} 底部y={obj["y"]:.2f}'
            )
        else:
            lines.append(
                f'- [prop] target="{obj["target"]}" 名称="{obj["name"]}" '
                f'位置=({obj["x"]:.2f},{obj["z"]:.2f}) y={obj["y"]:.2f}'
            )
    if len(objects) > LOCATION_WORLD_ADJUST_MAX_OBJECTS:
        lines.append(f"- ……另有 {len(objects) - LOCATION_WORLD_ADJUST_MAX_OBJECTS} 个对象未列出")
    return "\n".join(lines) or "（当前世界没有可识别的 makeStage/makeProp 对象）", objects


def build_adjust_user_content(message: str, world_code: str) -> str:
    """组装当前轮用户内容：方向参考 + 对象清单 + 指令。"""
    digest, _objects = build_object_digest(world_code)
    right, forward = _reference_frame(world_code)
    instruction = str(message or "").strip()[:LOCATION_WORLD_ADJUST_MAX_MESSAGE_CHARS]
    return (
        "当前布景对象清单（坐标单位：米，x/z 为水平面）：\n"
        f"{digest}\n\n"
        f"0° 照片机位画面方向：右向量 right=(x={right[0]:.2f}, z={right[1]:.2f})；"
        f"远离镜头的画面深处向量 forward=(x={forward[0]:.2f}, z={forward[1]:.2f})。\n\n"
        f"用户指令：{instruction}\n\n"
        "只返回约定 JSON。"
    )


def normalize_history(history: Any) -> List[Dict[str, str]]:
    """清洗前端对话历史：只保留 user/assistant 文本与最近 N 条。"""
    if not isinstance(history, list):
        return []
    cleaned: List[Dict[str, str]] = []
    for item in history[-LOCATION_WORLD_ADJUST_MAX_HISTORY_TURNS:]:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        if role not in ("user", "assistant"):
            continue
        content = str(item.get("content") or "").strip()
        if not content:
            continue
        cleaned.append({"role": role, "content": content[:LOCATION_WORLD_ADJUST_MAX_MESSAGE_CHARS]})
    return cleaned


def _known_index(objects: List[Dict[str, Any]]) -> Dict[Tuple[str, str], Dict[str, Any]]:
    index: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for obj in objects:
        kind = obj["kind"]
        for key in {str(obj["target"]), str(obj["name"])}:
            if key:
                index.setdefault((kind, key), obj)
    return index


def _resolve_target(
    raw: Dict[str, Any],
    objects: List[Dict[str, Any]],
    index: Dict[Tuple[str, str], Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    target = _clean_text(raw.get("target") or raw.get("id") or raw.get("name"))
    if not target:
        return None
    kind = str(raw.get("kind") or "").strip().lower()
    if kind in ("stage", "prop"):
        return index.get((kind, target))
    # 未给 kind：先按唯一 target 跨类型查找；同名 stage/prop 冲突时不猜
    matches = [obj for obj in objects if target in (str(obj["target"]), str(obj["name"]))]
    unique = {(obj["kind"], obj["target"]) for obj in matches}
    return matches[0] if len(unique) == 1 else None


def _normalize_move(
    raw: Dict[str, Any],
    obj: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    x = _finite(raw.get("x"))
    z = _finite(raw.get("z"))
    y = _finite(raw.get("y"))
    # 只给 y 也允许（抬高/降低物件）；x/z 缺省时保持当前值。
    if x is None and z is None and y is None:
        return None
    operation: Dict[str, Any] = {
        "action": "move",
        "kind": obj["kind"],
        "target": obj["target"],
        "name": obj["name"],
        "x": round(_clamp(x if x is not None else obj["x"], -LOCATION_WORLD_ADJUST_POS_ABS_MAX, LOCATION_WORLD_ADJUST_POS_ABS_MAX), 2),
        "z": round(_clamp(z if z is not None else obj["z"], -LOCATION_WORLD_ADJUST_POS_ABS_MAX, LOCATION_WORLD_ADJUST_POS_ABS_MAX), 2),
    }
    if y is not None:
        operation["y"] = round(_clamp(y, LOCATION_WORLD_ADJUST_Y_MIN, LOCATION_WORLD_ADJUST_Y_MAX), 2)
    return operation


def _normalize_add(raw: Dict[str, Any], existing_keys: set) -> Optional[Dict[str, Any]]:
    """校验新增操作：stage 参数化盒体或 prop 基础外形道具。"""
    kind = str(raw.get("kind") or "").strip().lower()
    if kind not in ("stage", "prop"):
        return None
    name = _clean_text(raw.get("name"))
    if not name:
        return None
    x = _finite(raw.get("x"))
    z = _finite(raw.get("z"))
    y = _finite(raw.get("y"))
    operation: Dict[str, Any] = {
        "action": "add",
        "kind": kind,
        "name": name,
        "x": round(_clamp(x if x is not None else 0.0, -LOCATION_WORLD_ADJUST_POS_ABS_MAX, LOCATION_WORLD_ADJUST_POS_ABS_MAX), 2),
        "z": round(_clamp(z if z is not None else 0.0, -LOCATION_WORLD_ADJUST_POS_ABS_MAX, LOCATION_WORLD_ADJUST_POS_ABS_MAX), 2),
        "y": round(_clamp(y if y is not None else (0.0 if kind == "stage" else 0.3),
                          LOCATION_WORLD_ADJUST_Y_MIN, LOCATION_WORLD_ADJUST_Y_MAX), 2),
    }
    if kind == "stage":
        width = _finite(raw.get("width"))
        depth = _finite(raw.get("depth"))
        height = _finite(raw.get("h") if raw.get("h") is not None else raw.get("height"))
        operation["width"] = round(_clamp(
            width if width is not None else 1.0,
            LOCATION_WORLD_ADJUST_STAGE_SIZE_MIN, LOCATION_WORLD_ADJUST_STAGE_SIZE_MAX), 2)
        operation["depth"] = round(_clamp(
            depth if depth is not None else 1.0,
            LOCATION_WORLD_ADJUST_STAGE_SIZE_MIN, LOCATION_WORLD_ADJUST_STAGE_SIZE_MAX), 2)
        operation["h"] = round(_clamp(
            height if height is not None else 1.0,
            LOCATION_WORLD_ADJUST_STAGE_H_MIN, LOCATION_WORLD_ADJUST_STAGE_H_MAX), 2)
        color = _finite(raw.get("color"))
        if color is not None:
            operation["color"] = int(_clamp(color, 0, 0xFFFFFF))
    else:
        shape = str(raw.get("shape") or "box").strip().lower()
        operation["shape"] = shape if shape in ("box", "sphere", "rod") else "box"
        direction = str(raw.get("dir") or "").strip().lower()
        if direction in ("x", "y", "z"):
            operation["dir"] = direction
        prop_id = _clean_text(raw.get("id"))
        if prop_id and prop_id not in existing_keys:
            operation["id"] = prop_id
    return operation


def normalize_operations(raw_ops: Any, world_code: str) -> Tuple[List[Dict[str, Any]], int]:
    """校验 LLM 操作，返回 (可执行操作, 被忽略数量)。"""
    if not isinstance(raw_ops, list):
        return [], 0
    _digest, objects = build_object_digest(world_code)
    index = _known_index(objects)
    existing_keys = {str(obj["target"]) for obj in objects}
    operations: List[Dict[str, Any]] = []
    ignored = 0
    for raw in raw_ops:
        if not isinstance(raw, dict):
            ignored += 1
            continue
        if len(operations) >= LOCATION_WORLD_ADJUST_MAX_OPERATIONS:
            ignored += 1
            continue
        action = str(raw.get("action") or "").strip().lower()
        if action in ("move", "delete"):
            obj = _resolve_target(raw, objects, index)
            if obj is None:
                ignored += 1
                continue
            if action == "delete":
                operations.append({
                    "action": "delete",
                    "kind": obj["kind"],
                    "target": obj["target"],
                    "name": obj["name"],
                })
            else:
                move = _normalize_move(raw, obj)
                if move is None:
                    ignored += 1
                    continue
                operations.append(move)
        elif action == "add":
            operation = _normalize_add(raw, existing_keys)
            if operation is None:
                ignored += 1
                continue
            if operation["kind"] == "prop" and operation.get("id"):
                existing_keys.add(operation["id"])
            operations.append(operation)
        else:
            ignored += 1
    return operations, ignored


def parse_adjust_json(content: str, world_code: str) -> Optional[Dict[str, Any]]:
    """提取并校验 LLM 返回；JSON 无法解析返回 None。"""
    if not content:
        return None
    candidates: List[str] = []
    fenced = _JSON_FENCE_RE.search(content)
    if fenced:
        candidates.append(fenced.group(1))
    start, end = content.find("{"), content.rfind("}")
    if start >= 0 and end > start:
        candidates.append(content[start:end + 1])
    candidates.append(content.strip())
    for candidate in candidates:
        try:
            obj = json.loads(candidate)
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue
        operations, ignored = normalize_operations(obj.get("operations"), world_code)
        reason = str(obj.get("reason") or "").strip()[:200]
        return {"operations": operations, "ignored": ignored, "reason": reason}
    return None


def build_messages(
    message: str,
    world_code: str,
    history: Optional[List[Dict[str, str]]] = None,
) -> List[Dict[str, str]]:
    messages: List[Dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.extend(normalize_history(history))
    messages.append({"role": "user", "content": build_adjust_user_content(message, world_code)})
    return messages


async def parse_world_adjust_instruction(
    message: str,
    world_code: str,
    history: Optional[List[Dict[str, str]]] = None,
    model: Optional[str] = None,
    vendor_id: Optional[int] = None,
    model_id: Optional[int] = None,
    auth_token: Optional[str] = None,
) -> Dict[str, Any]:
    """调用 LLM 并返回 ``{success, operations, reason, ignored, model}``。

    失败时 ``success=False`` + 可读 ``error``；不向调用方抛上游异常。
    """
    use_model = str(model or "").strip()
    if not use_model:
        return {"success": False, "error": "未配置对话模型，请先在世界设置中选择默认对话模型"}
    messages = build_messages(message, world_code, history)
    try:
        client = await asyncio.wait_for(
            asyncio.to_thread(get_llm_client, use_model, vendor_id),
            timeout=LOCATION_WORLD_ADJUST_LLM_TIMEOUT,
        )
    except asyncio.TimeoutError:
        return {"success": False, "error": "模型客户端初始化超时，请重试"}
    except Exception as exc:
        logger.warning("场景布景对话初始化模型失败: %s", exc)
        return {"success": False, "error": "模型不可用，请检查世界默认对话模型配置"}

    call_kwargs: Dict[str, Any] = dict(
        model=use_model,
        messages=messages,
        temperature=LOCATION_WORLD_ADJUST_TEMPERATURE,
        max_tokens=LOCATION_WORLD_ADJUST_MAX_TOKENS,
        auth_token=auth_token or None,
        vendor_id=vendor_id,
        model_id=model_id,
    )
    if "request_timeout" in inspect.signature(client.call_api).parameters:
        call_kwargs["request_timeout"] = LOCATION_WORLD_ADJUST_LLM_TIMEOUT
    try:
        response = await asyncio.wait_for(
            asyncio.to_thread(client.call_api, **call_kwargs),
            timeout=LOCATION_WORLD_ADJUST_LLM_TIMEOUT + 15,
        )
    except asyncio.TimeoutError:
        return {"success": False, "error": "模型响应超时，请重试或改为手动编辑世界代码"}
    except Exception as exc:
        logger.warning("场景布景对话 LLM 调用失败: %s", exc)
        return {"success": False, "error": "模型调用失败，请重试或改为手动编辑世界代码"}

    content = ""
    if isinstance(response, str):
        content = response
    elif getattr(response, "choices", None):
        content = response.choices[0].message.content or ""
    parsed = parse_adjust_json(content, world_code)
    if parsed is None:
        logger.warning("场景布景对话 LLM 返回无法解析: %s", (content or "")[:300])
        return {"success": False, "error": "无法解析模型结果，请换个说法或手动编辑世界代码"}
    parsed["success"] = True
    parsed["model"] = use_model
    return parsed
