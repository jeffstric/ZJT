"""提示词提到的角色 vs 3D 链上人偶的一致性（确定性、纯字符串、无 IO）。

背景（2026-12-10 故事板 144 分镜 13-15 真机案）：3D 链按 location 切段、
段首清空（``location_segment_starts``）；场景切回后的第一镜模型只为"本镜
可见"的角色写了 ``makeActor``，后续镜又只写 ``setCamera``，于是仍在该场景里
的角色在链上根本不存在——3D 空间里没有人偶，而画面/视频提示词里点名了他。

既有守卫覆盖不到这一类：

- ``three_code_entity_not_in_segment``（engine）只报"代码里 ``moveActor``
  引用了本段没创建的角色"；
- ``verify_frame_coverage`` / ``mentioned_frame_conflicts``（企业包）只报
  "链上存在、却被机位判出画"。

本模块补上"提示词提到、链上没有"这一层，并提供把模型判定结果落回代码的
确定性验收：

1. ``detect_missing_actors``：按 location 段重放链（``makeActor`` 与
   ``moveActor`` 都算在链上，与预览端隐式创建一致），本镜提到的角色不在链上
   即候选。**提到不等于在场**——只是台词/旁白里被点名、人在别的场景，都可能
   不在场，所以这里只出候选，是否补由模型逐角色判定（见
   ``apply_actor_fill_response``）。
2. ``apply_actor_fill_response``：模型逐角色回答在场/不在场；在场才插入
   ``makeActor``，且必须过确定性校验（候选名单内、有限数值、世界地面范围内、
   与链上人偶间距）；不在场只留诊断。候选按（名字, 锚点镜）配对——候选是按
   「角色 × location 段」产出的，同一角色在多个场景段各有一条，只按名字索引会
   让后者覆盖前者；没拿到判定的候选逐条留诊断，不静默丢弃。
3. ``append_missing_actor_diagnostics``：发布期兜底告警（模型已判"不在场"的
   不再报）。

社区版与企业版通用：纯字符串与确定性几何，不含任何提示词资产。
"""

from typing import Any, Dict, List, Optional, Sequence, Tuple

import json
import math
import re

from copy import deepcopy

from .three_code import (
    location_segment_starts,
    normalize_entity_name,
    normalize_three_scene_code,
    strip_json_code_fence,
    world_bounds,
)
from .three_framing import parse_three_code

# 段级补写检查点标记（engine 写入/读取，跨 save_failure 保留，见
# model/script_split_segment.py::_preserve_stage_done_markers）。
ACTOR_FILL_DONE_CODE = "space_actor_fill_done"

# 诊断码（写进 shot['location_diagnostics']，前端 3D 预览诊断列表可见）。
DIAG_ACTOR_NOT_ON_CHAIN = "three_code_actor_not_on_chain"
DIAG_ACTOR_FILL_ADDED = "three_actor_fill_added"
DIAG_ACTOR_FILL_ABSENT = "three_actor_fill_absent"
DIAG_ACTOR_FILL_FAILED = "three_actor_fill_failed"

# 提示词语料：画面提示词 + 视频提示词（与 services/script_split_character_contract
# 的 _IMAGE_PROMPT_FIELDS / _VIDEO_PROMPT_FIELDS 同口径；scene_desc 是读侧
# 故事板字段，拆分阶段防御性兼容）。
IMAGE_PROMPT_KEYS = ("opening_frame_description", "scene_detail", "scene_desc")
VIDEO_PROMPT_KEYS = ("description", "action")

# 站位间距硬下限（拆分提示词契约：严禁两个站位重叠或小于 0.65 米）。
MIN_ACTOR_SPACING = 0.65

_BRACKET_NAME_RE = re.compile(r"【【(.+?)】】")
_SET_CAMERA_NAME_RE = re.compile(r"(?<![A-Za-z0-9_$])setCamera\s*\(")


# ---------------------------------------------------------------------------
# 候选检测
# ---------------------------------------------------------------------------


def _iter_shots(parsed: Any) -> List[Dict[str, Any]]:
    shots: List[Dict[str, Any]] = []
    for group in ((parsed or {}).get("shot_groups") or []):
        if not isinstance(group, dict):
            continue
        for shot in (group.get("shots") or []):
            if isinstance(shot, dict):
                shots.append(shot)
    return shots


def _shot_location_key(shot: Dict[str, Any]) -> Optional[str]:
    """分镜的 location 段键（与 engine ``_shot_location_key`` 同口径）。

    调用方（engine）通常自己传入 keys；这里只是缺省兜底，避免两份口径漂移时
    静默切错段。
    """
    for key in ("db_location_id", "location_id", "location_name"):
        raw = shot.get(key)
        if raw in (None, ""):
            continue
        return str(raw)
    return None


def _shot_ref(shot: Dict[str, Any], index: int) -> str:
    return str(shot.get("shot_id") or shot.get("shot_number") or index)


def _character_registry(parsed: Any) -> Tuple[Dict[str, str], Dict[str, str]]:
    """``(id→显示名, 归一化名→显示名)``；同名以先出现者为准。"""
    id_to_name: Dict[str, str] = {}
    key_to_name: Dict[str, str] = {}
    for char in ((parsed or {}).get("characters") or []):
        if not isinstance(char, dict):
            continue
        name = str(char.get("name") or "").strip()
        key = normalize_entity_name(name)
        if not name or not key:
            continue
        char_id = char.get("id")
        if char_id not in (None, ""):
            id_to_name.setdefault(str(char_id), name)
        key_to_name.setdefault(key, name)
    return id_to_name, key_to_name


def _mentioned_names(
    shot: Dict[str, Any],
    id_to_name: Dict[str, str],
    key_to_name: Dict[str, str],
) -> List[str]:
    """本镜提示词点名的角色显示名（去重保序）。

    来源三处：``characters_present``（id→注册表名）、画面提示词与视频提示词里
    的 ``【【名】】``。只认注册表里的角色名——``【【画外音】】`` 这类非角色标记
    不会成为候选；``dialogue[].character_name``（说话人，可能是画外音）刻意不
    计入。
    """
    names: List[str] = []
    seen: set = set()

    def _add(name: str) -> None:
        key = normalize_entity_name(name)
        if not key or key in seen or key not in key_to_name:
            return
        seen.add(key)
        names.append(key_to_name[key])

    for character_id in (shot.get("characters_present") or []):
        name = id_to_name.get(str(character_id))
        if name:
            _add(name)
    text = " ".join(
        str(shot.get(key) or "") for key in IMAGE_PROMPT_KEYS + VIDEO_PROMPT_KEYS
    )
    for match in _BRACKET_NAME_RE.finditer(text):
        _add(match.group(1).strip())
    return names


def _absent_decided_keys(shot: Dict[str, Any]) -> set:
    """本镜已记录"模型判定不在场"的角色归一化名集合。"""
    keys: set = set()
    diagnostics = shot.get("location_diagnostics")
    if not isinstance(diagnostics, list):
        return keys
    for entry in diagnostics:
        if not isinstance(entry, dict) or entry.get("code") != DIAG_ACTOR_FILL_ABSENT:
            continue
        key = normalize_entity_name(entry.get("name"))
        if key:
            keys.add(key)
    return keys


def _location_names(parsed: Any) -> Dict[str, str]:
    """``parsed['locations']`` → ``{id 或库 id 的字符串: 场景名}``。

    段生成期镜头常常只有 ``location_id``（``location_name`` 在合并阶段才回填），
    多世界段必须靠注册表把 id 换成场景名，否则匹配不到布景世界、站位边界校验
    会被静默跳过。
    """
    names: Dict[str, str] = {}
    for location in ((parsed or {}).get("locations") or []):
        if not isinstance(location, dict):
            continue
        name = str(location.get("name") or "").strip()
        if not name:
            continue
        for key in ("id", "location_db_id", "db_location_id"):
            raw = location.get(key)
            if raw not in (None, ""):
                names.setdefault(str(raw), name)
    return names


def _shot_location_name(shot: Dict[str, Any], location_names: Dict[str, str]) -> str:
    name = str(shot.get("location_name") or "").strip()
    if name:
        return name
    for key in ("db_location_id", "location_id"):
        raw = shot.get(key)
        if raw in (None, ""):
            continue
        name = location_names.get(str(raw), "")
        if name:
            return name
    return ""


def _world_code_for(
    shot: Dict[str, Any],
    world_codes: Any,
    location_names: Optional[Dict[str, str]] = None,
) -> Tuple[str, str]:
    """锚点镜所属场景的布景世界代码：按场景名匹配，单世界段兜底。

    返回 ``(场景名, 世界代码)``；拿不到返回 ``("", "")``（fail-open）。
    """
    entries = [
        entry for entry in (world_codes or [])
        if isinstance(entry, dict) and str(entry.get("world_code") or "").strip()
    ]
    if not entries:
        return "", ""
    by_name = {
        normalize_entity_name(entry.get("name")): str(entry.get("world_code") or "")
        for entry in entries
    }
    name = _shot_location_name(shot, location_names or {})
    name_key = normalize_entity_name(name)
    if name_key and by_name.get(name_key):
        return name, by_name[name_key]
    if len(entries) == 1:
        return str(entries[0].get("name") or ""), str(entries[0].get("world_code") or "")
    return "", ""


def detect_missing_actors(
    parsed: Any,
    location_keys: Optional[Sequence[Any]] = None,
    world_codes: Optional[Sequence[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """检测"提示词提到、但本场景段 3D 链上没有"的角色。

    每个（角色, location 段）最多产出一个候选，锚点镜 = 该段内最早被标记的
    那一镜；``mentioned_in`` 列出段内所有提到他的镜，供模型判断上下文。

    链状态口径与预览端一致：段起点清空；``makeActor`` 与 ``moveActor`` 都算
    在链上（预览对缺失角色隐式创建），因此"靠 ``moveActor`` 隐式创建"的镜不会
    被误报成缺失——那类问题由 ``three_code_entity_not_in_segment`` 诊断覆盖。

    location_keys：与全量镜序对齐的 location 段键（engine 传
    ``_shot_location_key``）；缺省时按 ``db_location_id → location_id →
    location_name`` 取。world_codes：``[{'name', 'world_code'}]``（engine 的
    ``location_worlds`` 形态），用于把场景布景交给模型与站位边界校验。

    返回 ``[{"name", "key", "anchor_index", "anchor_shot_ref", "location_key",
    "world_name", "world_code", "chain_actors", "mentioned_in"}]``；无候选返回
    空列表。纯函数，绝不抛错。
    """
    shots = _iter_shots(parsed)
    if not shots:
        return []
    codes = [normalize_three_scene_code(shot.get("three_scene_code")) for shot in shots]
    keys = list(location_keys) if location_keys is not None else [
        _shot_location_key(shot) for shot in shots
    ]
    if len(keys) < len(shots):
        keys = keys + [None] * (len(shots) - len(keys))
    starts = location_segment_starts(keys, codes)
    id_to_name, key_to_name = _character_registry(parsed)
    location_names = _location_names(parsed)

    candidates: List[Dict[str, Any]] = []
    by_key: Dict[str, Dict[str, Any]] = {}
    chain: Dict[str, Tuple[float, float]] = {}
    chain_display: Dict[str, str] = {}
    absent_decided: set = set()

    for index, shot in enumerate(shots):
        if index < len(starts) and starts[index]:
            chain = {}
            chain_display = {}
            absent_decided = set()
            by_key = {}
        code = codes[index]
        if not code:
            continue
        absent_decided |= _absent_decided_keys(shot)
        parsed_code = parse_three_code(code)
        if parsed_code.get("reset"):
            chain = {}
            chain_display = {}
        for raw_name, position in (parsed_code.get("actors") or {}).items():
            key = normalize_entity_name(raw_name)
            if not key:
                continue
            chain[key] = (float(position[0]), float(position[1]))
            chain_display[key] = str(raw_name)

        for name in _mentioned_names(shot, id_to_name, key_to_name):
            key = normalize_entity_name(name)
            if key in chain or key in absent_decided:
                continue
            existing = by_key.get(key)
            if existing is not None:
                existing["mentioned_in"].append(
                    {"index": index, "shot_ref": _shot_ref(shot, index)}
                )
                continue
            world_name, world_code = _world_code_for(shot, world_codes, location_names)
            candidate = {
                "name": name,
                "key": key,
                "anchor_index": index,
                "anchor_shot_ref": _shot_ref(shot, index),
                "location_key": keys[index],
                "world_name": world_name,
                "world_code": world_code,
                "chain_actors": {
                    chain_display[chain_key]: position
                    for chain_key, position in chain.items()
                },
                "mentioned_in": [{"index": index, "shot_ref": _shot_ref(shot, index)}],
            }
            by_key[key] = candidate
            candidates.append(candidate)
    return candidates


# ---------------------------------------------------------------------------
# 模型判定结果的确定性验收与落码
# ---------------------------------------------------------------------------


def parse_actor_fill_response(text: Any) -> Optional[List[Dict[str, Any]]]:
    """解析补写回复的 ``{"characters": [...]}``；失败返回 None。"""
    content = strip_json_code_fence(text)
    start = content.find("{")
    end = content.rfind("}")
    if start == -1 or end == -1 or end < start:
        return None
    try:
        payload = json.loads(content[start:end + 1])
    except (TypeError, ValueError):
        return None
    items = payload.get("characters") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return None
    return [item for item in items if isinstance(item, dict)]


def _fmt(value: float) -> str:
    text = f"{float(value):.3f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def insert_statement_before_camera(code: str, statement: str) -> str:
    """在最后一个 ``setCamera(`` 所在行之前插入整行语句；无 setCamera 时追加。

    与企业包 ``three_space_review._insert_before_camera`` 同行为（该函数是
    回看补丁的私有实现，本模块不依赖企业包）。
    """
    last = None
    for match in _SET_CAMERA_NAME_RE.finditer(code):
        last = match
    if last is None:
        suffix = "" if not code or code.endswith("\n") else "\n"
        return code + suffix + statement + "\n"
    line_start = code.rfind("\n", 0, last.start()) + 1
    indent = code[line_start:last.start()]
    if indent.strip():
        indent = ""
        line_start = last.start()
    return code[:line_start] + f"{indent}{statement}\n" + code[line_start:]


def _validate_position(
    x: float,
    z: float,
    world_code: str,
    chain_actors: Dict[str, Any],
) -> Optional[str]:
    """站位确定性校验；通过返回 None，否则返回拒绝原因。"""
    bounds = world_bounds(world_code) if world_code else None
    if bounds and not (
        bounds["min_x"] <= x <= bounds["max_x"]
        and bounds["min_z"] <= z <= bounds["max_z"]
    ):
        return "站位超出场景地面范围"
    for other_name, position in (chain_actors or {}).items():
        try:
            other_x, other_z = float(position[0]), float(position[1])
        except (TypeError, ValueError, IndexError):
            continue
        if math.hypot(x - other_x, z - other_z) < MIN_ACTOR_SPACING:
            return f"站位与「{other_name}」距离不足 {MIN_ACTOR_SPACING:g} 米"
    return None


def _append_diagnostic(shot: Dict[str, Any], entry: Dict[str, Any]) -> bool:
    """按 message 去重追加诊断；返回是否真的追加了。"""
    diagnostics = shot.get("location_diagnostics")
    if not isinstance(diagnostics, list):
        diagnostics = []
    seen = {
        str(item.get("message") or "")
        for item in diagnostics
        if isinstance(item, dict)
    }
    if str(entry.get("message") or "") in seen:
        return False
    diagnostics.append(entry)
    shot["location_diagnostics"] = diagnostics
    return True


def apply_actor_fill_response(
    parsed: Any,
    text: Any,
    candidates: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """把模型的逐角色判定落回 parsed 副本（确定性验收，只增不改）。

    返回 ``{"parsed", "added", "absent", "rejected", "unhandled", "parse_failed"}``：

    - 候选按（角色, 锚点镜）精确配对：回复带 ``anchor_shot_ref`` 时按
      （归一化角色名, 锚点镜）查表；不带时（老商业包）仅当该名字在候选里唯一
      才采纳，同名多条不猜。**候选按「角色 × location 段」产出，同一角色在多个
      场景段会各有一条，只按名字索引会让后者覆盖前者**（真机案：故事板 155
      分镜2 的两个角色被分镜4/分镜5 的同名候选顶掉，3D 空间一个人偶都没有）。
    - ``present=true``：名字必须在候选名单内，x/z 为有限数值、落在场景地面范围
      内、与链上人偶间距 ≥ ``MIN_ACTOR_SPACING``；通过则在锚点镜最后一个
      ``setCamera`` 前插入 ``makeActor(...)``，并记 ``three_actor_fill_added``。
      任一条不满足即拒收该角色，记 ``three_actor_fill_failed``。
    - ``present`` 非真：不改代码，记 ``three_actor_fill_absent``（带 ``name``，
      后续检测与发布期告警据此跳过该角色）。
    - 同一候选只采纳第一条判定（模型偶发重复输出）；本镜补进去的新人偶
      参与后续候选的间距校验。
    - 没拿到判定的候选（模型漏答、锚点镜写错、同名无法区分）逐条记
      ``three_actor_fill_failed`` 并列入 ``unhandled``——绝不静默丢弃。
    - 回复解析失败：``parse_failed=True``，parsed 原样返回。

    绝不抛错；``parsed`` 始终是副本，原对象不被修改。
    """
    result: Dict[str, Any] = {
        "parsed": parsed,
        "added": [],
        "absent": [],
        "rejected": [],
        "unhandled": [],
        "parse_failed": False,
    }
    items = parse_actor_fill_response(text)
    if items is None:
        result["parse_failed"] = True
        return result

    cloned = deepcopy(parsed)
    result["parsed"] = cloned
    shots = _iter_shots(cloned)
    # 候选槽位：身份用槽位下标（候选是 dict 不可哈希；同名同锚点镜的重复候选
    # 只认第一条，其余在收尾反查里记未处理）。
    slots: List[Dict[str, Any]] = [
        candidate for candidate in (candidates or [])
        if isinstance(candidate, dict) and candidate.get("key")
    ]
    by_id: Dict[Tuple[str, str], int] = {}
    by_name: Dict[str, List[int]] = {}
    for slot, candidate in enumerate(slots):
        name_key = str(candidate.get("key"))
        anchor_ref = str(candidate.get("anchor_shot_ref") or "")
        by_id.setdefault((name_key, anchor_ref), slot)
        by_name.setdefault(name_key, []).append(slot)
    # 同一候选只采纳第一条判定（模型偶发重复输出同一候选）；锚点镜链上人偶用
    # 工作副本——本镜补进去的新人偶要参与后续候选的间距校验。
    handled: set = set()
    unref_names: set = set()
    chain_by_anchor: Dict[Any, Dict[str, Any]] = {}
    for item in items:
        raw_name = str(item.get("name") or "").strip()
        key = normalize_entity_name(raw_name)
        if not key:
            continue
        anchor_ref = str(item.get("anchor_shot_ref") or "").strip()
        if anchor_ref:
            # 带锚点镜：精确配对；写错的锚点镜不退回按名字猜。
            slot = by_id.get((key, anchor_ref))
        else:
            # 老商业包不带锚点镜：名字在候选里唯一才采纳。
            unref_names.add(key)
            matches = by_name.get(key) or []
            slot = matches[0] if len(matches) == 1 else None
        if slot is None or slot in handled:
            continue
        candidate = slots[slot]
        display = str(candidate.get("name") or raw_name)
        anchor_index = candidate.get("anchor_index")
        if not isinstance(anchor_index, int) or not (0 <= anchor_index < len(shots)):
            continue
        handled.add(slot)
        shot = shots[anchor_index]
        reason = str(item.get("reason") or "").strip()
        chain_actors = chain_by_anchor.setdefault(
            anchor_index, dict(candidate.get("chain_actors") or {}),
        )

        if item.get("present") is not True:
            _append_diagnostic(shot, {
                "code": DIAG_ACTOR_FILL_ABSENT,
                "severity": "info",
                "name": display,
                "message": (
                    f"角色「{display}」在提示词中被提到，模型判定不在本场景 3D 空间内，"
                    f"未补人偶{('：' + reason) if reason else ''}"
                ),
            })
            result["absent"].append(display)
            continue

        reject = None
        x = _number(item.get("x"))
        z = _number(item.get("z"))
        facing = _number(item.get("facing"))
        pose = _number(item.get("pose"))
        if "'" in display or '"' in display or "\n" in display:
            reject = "角色名含引号或换行，无法写入代码"
        elif x is None or z is None:
            reject = "缺少可用的 x/z 坐标"
        else:
            reject = _validate_position(
                x, z, str(candidate.get("world_code") or ""), chain_actors,
            )
        if reject:
            _append_diagnostic(shot, {
                "code": DIAG_ACTOR_FILL_FAILED,
                "severity": "warning",
                "name": display,
                "message": f"角色「{display}」的补写站位未通过校验（{reject}），未补人偶",
            })
            result["rejected"].append((display, reject))
            continue

        statement = (
            f"makeActor('{display}', {_fmt(x)}, {_fmt(z)}, "
            f"{{facing: {_fmt(facing if facing is not None else 0)}, "
            f"pose: {_fmt(pose if pose is not None else 1)}}});"
        )
        code = str(shot.get("three_scene_code") or "")
        shot["three_scene_code"] = insert_statement_before_camera(code, statement)
        chain_actors[display] = (x, z)
        _append_diagnostic(shot, {
            "code": DIAG_ACTOR_FILL_ADDED,
            "severity": "info",
            "name": display,
            "message": (
                f"角色「{display}」在提示词中被提到但 3D 链上没有，"
                f"模型判定在场，已补入站位 ({_fmt(x)}, {_fmt(z)})"
            ),
        })
        result["added"].append(display)
    # 收尾反查：没拿到判定的候选逐条留诊断，绝不静默丢弃（否则段首镜缺人偶
    # 只会等到发布期才出一条 warning，补不回来）。
    for slot, candidate in enumerate(slots):
        if slot in handled:
            continue
        display = str(candidate.get("name") or "")
        name_key = str(candidate.get("key"))
        anchor_index = candidate.get("anchor_index")
        if len(by_name.get(name_key) or []) > 1 and name_key in unref_names:
            reason = "回复未带 anchor_shot_ref 且同名候选不止一条，无法区分"
        else:
            reason = "模型未给出该锚点镜的判定"
        if isinstance(anchor_index, int) and 0 <= anchor_index < len(shots):
            _append_diagnostic(shots[anchor_index], {
                "code": DIAG_ACTOR_FILL_FAILED,
                "severity": "warning",
                "name": display,
                "message": (
                    f"角色「{display}」在提示词中被提到但 3D 链上没有，"
                    f"未获得可配对的补写判定（{reason}），未补人偶"
                ),
            })
        result["unhandled"].append((display, reason))
    return result


def append_actor_fill_failed_diagnostics(
    parsed: Any,
    candidates: Sequence[Dict[str, Any]],
    reason: str,
) -> int:
    """补写调用失败（超时/异常/跳过）时给每个锚点镜记 warning；返回追加条数。"""
    shots = _iter_shots(parsed)
    touched = 0
    for candidate in (candidates or []):
        if not isinstance(candidate, dict):
            continue
        anchor_index = candidate.get("anchor_index")
        if not isinstance(anchor_index, int) or not (0 <= anchor_index < len(shots)):
            continue
        display = str(candidate.get("name") or "")
        if _append_diagnostic(shots[anchor_index], {
            "code": DIAG_ACTOR_FILL_FAILED,
            "severity": "warning",
            "name": display,
            "message": f"角色「{display}」在提示词中被提到但 3D 链上没有，定向补写未完成（{reason}）",
        }):
            touched += 1
    return touched


def append_missing_actor_diagnostics(
    parsed: Any,
    location_keys: Optional[Sequence[Any]] = None,
    world_codes: Optional[Sequence[Dict[str, Any]]] = None,
) -> int:
    """发布期兜底：仍缺失的角色逐镜记 ``three_code_actor_not_on_chain`` warning。

    模型已判"不在场"的角色由 ``detect_missing_actors`` 自动跳过（诊断里带
    ``name``），不会重复告警。返回追加诊断的镜头数。
    """
    shots = _iter_shots(parsed)
    touched = 0
    for candidate in detect_missing_actors(parsed, location_keys, world_codes):
        anchor_index = candidate.get("anchor_index")
        if not isinstance(anchor_index, int) or not (0 <= anchor_index < len(shots)):
            continue
        display = str(candidate.get("name") or "")
        if _append_diagnostic(shots[anchor_index], {
            "code": DIAG_ACTOR_NOT_ON_CHAIN,
            "severity": "warning",
            "name": display,
            "message": (
                f"本镜提示词提到角色「{display}」，但本场景段 3D 链上没有该角色"
                "（预览不显示人偶）——提示词与 3D 空间不一致；"
                "请在该段用 makeActor 创建，或确认其确实不在场"
            ),
        }):
            touched += 1
    return touched


# ---------------------------------------------------------------------------
# 段级检查点标记
# ---------------------------------------------------------------------------


def is_actor_fill_done(errors: Any) -> bool:
    if not isinstance(errors, list):
        return False
    return any(
        isinstance(error, dict) and (
            error.get("code") == ACTOR_FILL_DONE_CODE
            or error.get("_space_actor_fill_done")
        )
        for error in errors
    )


def mark_actor_fill_done(errors: Any) -> List[Dict[str, Any]]:
    """追加补写 done 标记（其余诊断原样保留，含回看 pending/done 标记）。

    补写无论成功、模型判不在场还是 fail-open，都落 done：结论已确定，重试不会
    改变结果，也避免重复付费。
    """
    kept = [error for error in (errors or []) if isinstance(error, dict)]
    kept.append({
        "code": ACTOR_FILL_DONE_CODE,
        "severity": "info",
        "message": "3D 角色定向补写已落库，继续空间回看与质检",
        "_space_actor_fill_done": 1,
        "_qc_round": 0,
        "_call_failure_count": 0,
        "_character_hard_round": 0,
    })
    return kept


__all__ = [
    "ACTOR_FILL_DONE_CODE",
    "DIAG_ACTOR_FILL_ABSENT",
    "DIAG_ACTOR_FILL_ADDED",
    "DIAG_ACTOR_FILL_FAILED",
    "DIAG_ACTOR_NOT_ON_CHAIN",
    "IMAGE_PROMPT_KEYS",
    "MIN_ACTOR_SPACING",
    "VIDEO_PROMPT_KEYS",
    "append_actor_fill_failed_diagnostics",
    "append_missing_actor_diagnostics",
    "apply_actor_fill_response",
    "detect_missing_actors",
    "insert_statement_before_camera",
    "is_actor_fill_done",
    "mark_actor_fill_done",
    "parse_actor_fill_response",
]
