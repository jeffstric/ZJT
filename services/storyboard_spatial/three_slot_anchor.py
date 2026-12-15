"""站位-槽位锚定守卫（three_slot_anchor）。

背景：效果模式拆分的 three_scene_code 由 LLM 直出坐标，没有任何确定性锚点
把坐标钉回 spatial_layout 的槽位指派。模型常把角色写到离其指派槽位一米
开外（真机 2026-12-01 故事板8 分镜15/16：程婉指派「309门体表面/猫眼外侧」
（剧本=手机压在猫眼上），代码却写在 (1.42, 1.02) 走廊侧墙边；同板分镜18
同槽位 (0.18, 0.92) 正确——同板自相矛盾，纯靠 LLM 自修不可复现）。同期
还有一类确定性可判的违背：抓起布景道具——分镜15/16 把世界里定义的门上
「黄铜猫眼」(prop_001) 写进程婉手里（hold），门上的猫眼被撕下来当手机用。

本模块只做确定性几何，且刻意收窄口径：

- 站位锚定只认「触碰类」强绑定（猫眼/门把/门铃——剧本要求角色碰到它，
  不存在「走位途中」的歧义）；家具邻接类（桌/床/柜）只做回看摘要事实、
  不做自动修正——真人坐位/走位途中与家具的距离本就有正当变化，硬锚会
  误伤（真机 305室内：程婉拉椅子去抵门，途中坐标离电脑桌一米是剧情）。
- 槽位文本（容器名/slot_id/世界槽位 label）→ 关键词规则 → 世界固定装置
  （fixture，makeStage 体块 + makeProp 落点）**唯一匹配**才成立；匹配 0
  个或多个（消歧后仍多义）一律不动（fail-open），宁可漏修不误挪。
- 修复以增量 moveActor（带 facing，指向 fixture）插在 setCamera 前，与
  碰撞守卫同形态；候选点必须落在地面类体块内、不得落入实心体块（墙外
  没有可站的空间）；无有效候选不修。
- 布景道具抓持撤销只处理 moveProp：世界 makeProp 定义的道具是布景固定件，
  被写上 hold（抓起门上的猫眼/门把）即还原到世界落点；手持物必须另起 id
  新建。makeProp（新定义）不碰——id 与世界固定件撞名是另一类问题，回看消化。

落库链挂点：拆分守卫链（_repair_three_scene_framing 内）、3D 空间回看
（build_space_digest 注入槽位指派事实 + 补丁后 verify）、补建
（shot_three_scene_generate）、发布终检与存量收敛脚本
（api/storyboard.compute_storyboard_slot_anchor_repairs）。
"""
from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from config.three_scene_constants import ThreeSlotAnchorConstants as _C

from services.storyboard_spatial.three_code import (
    _matching_paren,
    _STRING_ARG_RE,
    normalize_entity_name,
    normalize_three_scene_code,
    parse_stage_blocks,
)
from .three_collision import parse_actor_prop_calls, rewrite_actor_call

_FIXTURE_CALL_RE = re.compile(r"(?<![A-Za-z0-9_$])makeProp\s*\(")
_MOVE_PROP_CALL_RE = re.compile(r"(?<![A-Za-z0-9_$])moveProp\s*\(")
_SET_CAMERA_NAME_RE = re.compile(r"(?<![A-Za-z0-9_$])setCamera\s*\(")

# 触碰类槽位绑定规则：有序表，(槽位文本正则, fixture 名正则)。
# 槽位文本 = 容器名 + slot_id + spatial_world 槽位 label 拼接；fixture 名 =
# 世界 makeStage 体块名 / makeProp 显示名。触碰类 = 剧本要求角色身体碰到它
# （贴猫眼/按门把/按门铃），站位必须钉在装置前，无走位途中歧义。
# 刻意不收「门前区域/走廊/床/桌」等泛槽位与家具——那些不做自动修正。
_TOUCH_SLOT_RULES: Tuple[Tuple[str, str, str], ...] = (
    (r"猫眼|peephole", r"猫眼", "touch"),
    (r"门把|把手", r"门把|把手", "touch"),
    (r"门铃", r"门铃", "touch"),
)

# 回看摘要事实的扩展规则（含家具邻接类）：只输出文字事实交给回看模型，
# 不做确定性修正（见模块 docstring 收窄口径）。
_FACT_SLOT_RULES: Tuple[Tuple[str, str, str], ...] = _TOUCH_SLOT_RULES + (
    (r"门槛", r"门槛|门框", "touch"),
    (r"窗框|窗台|窗洞", r"窗", "touch"),
    (r"便签", r"便签", "adjacent"),
    (r"床", r"床|床垫", "adjacent"),
    (r"沙发", r"沙发", "adjacent"),
    (r"电脑桌|书桌|办公桌|桌面", r"桌", "adjacent"),
    (r"柜", r"柜", "adjacent"),
    (r"凳|长凳", r"凳|长凳", "adjacent"),
    (r"椅", r"椅|凳", "adjacent"),
    (r"楼梯", r"楼梯", "adjacent"),
)
_TOUCH_KIND = "touch"

# fixture 名消歧：匹配多个时先按「fixture 名 == 容器名 / 容器名含 fixture 名」
# 收窄；仍多义且名字带这些字样时优先丢（窗帘/灯带类挂饰，不是站位目标）。
_AMBIGUOUS_DISFAVORED = ("帘", "灯带", "暖光")


def _fmt(value: float) -> str:
    return f"{round(float(value), 2):g}"


# ----------------------------- 链重放（角色落点） -----------------------------

def _empty_chain_state() -> Dict[str, Any]:
    return {"actors": {}}


def _has_local_actor_call(code: Any, name: str) -> bool:
    """本镜代码里是否已有该角色的 makeActor/moveActor（决定改写还是新增）。"""
    wanted = normalize_entity_name(name)
    if not wanted:
        return False
    for event in parse_actor_prop_calls(code):
        if event.get("kind") != "actor":
            continue
        norm = normalize_entity_name(event.get("name"))
        if norm and (norm == wanted or norm in wanted or wanted in norm):
            return True
    return False


def _replay_positions(code: Any, state: Dict[str, Any]) -> None:
    """把一段代码的 makeActor/moveActor 落点重放进链状态（startScene 重置）。

    锚定判定只需要角色俯视落点（facing 由修正显式给出），故本地轻量重放，
    不依赖 three_space_review 的骨骼重放（也避免循环 import）。
    """
    text = normalize_three_scene_code(code)
    if not text:
        return
    if "startScene(" in text:
        state["actors"] = {}
    for event in parse_actor_prop_calls(text):
        if event["kind"] != "actor":
            continue
        state["actors"][event["name"]] = {"x": event["x"], "z": event["z"]}


# ----------------------------- 世界 fixture 解析 -----------------------------

def parse_world_fixtures(world_code: Any) -> Dict[str, Any]:
    """解析布景世界的固定装置与可站地面。

    返回 {'fixtures': [{name, min_x, max_x, min_z, max_z, is_prop}],
          'prop_points': {prop_id: (x, z, y)},   # 世界 makeProp 落点（布景固定件）
          'floors': [体块盒], 'solids': [体块盒]}；体块盒同 parse_stage_blocks。
    floors = h < SOLID_MIN_HEIGHT 的体块（地板/地垫/薄台阶），solids 为其补集。
    """
    text = normalize_three_scene_code(world_code)
    fixtures: List[Dict[str, Any]] = []
    solids: List[Dict[str, Any]] = []
    floors: List[Dict[str, Any]] = []
    for block in parse_stage_blocks(text) if text else []:
        entry = {
            "name": str(block.get("name") or ""),
            "min_x": float(block["min_x"]), "max_x": float(block["max_x"]),
            "min_z": float(block["min_z"]), "max_z": float(block["max_z"]),
            "is_prop": False,
        }
        fixtures.append(entry)
        (solids if float(block.get("h") or 0) >= _C.SOLID_MIN_HEIGHT else floors).append(entry)

    prop_points: Dict[str, Tuple[float, float, float]] = {}
    if text:
        for match in _FIXTURE_CALL_RE.finditer(text):
            open_index = match.end() - 1
            close_index = _matching_paren(text, open_index)
            if close_index is None:
                continue
            args_text = text[open_index + 1: close_index]
            name_match = _STRING_ARG_RE.search(args_text)
            name = name_match.group(0)[1:-1] if name_match else ""
            after = args_text[name_match.end():] if name_match else args_text
            nums = re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)", after)
            if len(nums) < 2:
                continue
            try:
                x, z = float(nums[0]), float(nums[1])
            except (TypeError, ValueError):
                continue
            y = 0.3
            y_match = re.search(r"\by\s*:\s*([-+]?(?:\d+\.?\d*|\.\d+))", after)
            if y_match:
                try:
                    y = float(y_match.group(1))
                except (TypeError, ValueError):
                    y = 0.3
            id_match = re.search(r"\bid\s*:\s*(['\"])(.*?)\1", after)
            prop_id = id_match.group(2) if id_match else name
            prop_points[prop_id] = (x, z, y)
            half = _C.PROP_FIXTURE_RADIUS
            fixtures.append({
                "name": name, "prop_id": prop_id,
                "min_x": x - half, "max_x": x + half,
                "min_z": z - half, "max_z": z + half,
                "is_prop": True,
            })
    return {"fixtures": fixtures, "prop_points": prop_points,
            "floors": floors, "solids": solids}


# ----------------------------- 槽位 → fixture 绑定 -----------------------------

def _world_slot_labels(spatial_world: Any) -> Dict[Tuple[str, str], str]:
    """spatial_world space_units→containers→slots 的 (container_id, slot_id) → label。"""
    labels: Dict[Tuple[str, str], str] = {}
    if not isinstance(spatial_world, dict):
        return labels
    for unit in spatial_world.get("space_units") or []:
        if not isinstance(unit, dict):
            continue
        for container in unit.get("containers") or []:
            if not isinstance(container, dict):
                continue
            container_id = str(container.get("container_id") or "").strip()
            for slot in container.get("slots") or []:
                if not isinstance(slot, dict):
                    continue
                slot_id = str(slot.get("slot_id") or "").strip()
                label = str(slot.get("label") or "").strip()
                if container_id and slot_id and label:
                    labels.setdefault((container_id, slot_id), label)
    return labels


def _disambiguate(matches: List[Dict[str, Any]], container_name: str) -> Optional[Dict[str, Any]]:
    """多匹配收窄：优先 fixture 名与容器名互含者；仍多义返回 None（不猜）。"""
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]
    if container_name:
        narrowed = [m for m in matches
                    if m["name"] and (m["name"] in container_name or container_name in m["name"])]
        if len(narrowed) == 1:
            return narrowed[0]
    favored = [m for m in matches
               if not any(tag in m["name"] for tag in _AMBIGUOUS_DISFAVORED)]
    if len(favored) == 1:
        return favored[0]
    return None


def resolve_slot_binding(
    slot: Dict[str, Any],
    container_name: str,
    world_labels: Dict[Tuple[str, str], str],
    fixtures: Sequence[Dict[str, Any]],
    rules: Sequence[Tuple[str, str, str]] = _TOUCH_SLOT_RULES,
) -> Optional[Dict[str, Any]]:
    """单槽位 → fixture 绑定（唯一匹配才成立，否则 None）。

    返回 {'fixture', 'kind': touch|adjacent, 'label'}；fixture 为 fixtures 中的
    盒条目（prop 为点盒）。rules 默认触碰类（修正口径）；传 _FACT_SLOT_RULES
    得回看摘要用的扩展绑定。
    """
    slot_id = str(slot.get("slot_id") or "").strip()
    container_id = str(slot.get("container_id") or "").strip()
    label = world_labels.get((container_id, slot_id), "")
    haystack = " ".join(part for part in (container_name, slot_id, label) if part)
    if not haystack.strip():
        return None
    for slot_pattern, name_pattern, kind in rules:
        if not re.search(slot_pattern, haystack, re.IGNORECASE):
            continue
        matches = [f for f in fixtures if re.search(name_pattern, f["name"])]
        fixture = _disambiguate(matches, container_name)
        if fixture is None:
            return None
        return {"fixture": fixture, "kind": kind, "label": label or slot_id}
    return None


def collect_slot_bindings(
    spatial_layout: Any,
    spatial_world: Any,
    fixtures: Sequence[Dict[str, Any]],
    *,
    fact_mode: bool = False,
) -> List[Dict[str, Any]]:
    """展开布局全部角色槽位并解析绑定。

    fact_mode=True 用扩展规则（含家具邻接类，供回看摘要）；默认触碰类修正
    口径。返回 [{'name', 'visibility', 'pose', 'container', 'slot_id',
    'binding': {...}|None}]；binding None = 泛槽位/多义（不锚定）。
    """
    labels = _world_slot_labels(spatial_world)
    rules = _FACT_SLOT_RULES if fact_mode else _TOUCH_SLOT_RULES
    result: List[Dict[str, Any]] = []
    if not isinstance(spatial_layout, dict):
        return result
    for container in spatial_layout.get("containers") or []:
        if not isinstance(container, dict):
            continue
        container_name = str(container.get("name") or "").strip()
        for slot in container.get("slots") or []:
            if not isinstance(slot, dict):
                continue
            entity_type = str(slot.get("entity_type") or slot.get("occupant_type") or "").strip()
            if entity_type and entity_type != "character":
                continue
            if not slot.get("character_id") and entity_type != "character":
                continue
            name = str(slot.get("name") or "").strip()
            if not name:
                continue
            result.append({
                "name": name,
                "visibility": str(slot.get("visibility") or "").strip(),
                "pose": str(slot.get("pose") or "").strip(),
                "container": container_name,
                "slot_id": str(slot.get("slot_id") or "").strip(),
                "binding": resolve_slot_binding(slot, container_name, labels, fixtures, rules),
            })
    return result


# ----------------------------- 期望站位候选 -----------------------------

def _point_in_box(x: float, z: float, box: Dict[str, Any], margin: float = 0.0) -> bool:
    return (box["min_x"] - margin <= x <= box["max_x"] + margin
            and box["min_z"] - margin <= z <= box["max_z"] + margin)


def expected_anchor_candidates(
    binding: Dict[str, Any],
    floors: Sequence[Dict[str, Any]],
    solids: Sequence[Dict[str, Any]],
) -> List[Tuple[float, float]]:
    """触碰类绑定的期望站位候选（俯面 XZ 点，确定性顺序：前/右/后/左）。

    fixture 盒四边外扩 TOUCH_REACH_METERS 的边中点；过滤落入实心体块
    （SOLID_MARGIN）或不在任何地面类体块内的点。无有效候选返回 []。
    """
    fixture = binding["fixture"]
    cx = (fixture["min_x"] + fixture["max_x"]) / 2.0
    cz = (fixture["min_z"] + fixture["max_z"]) / 2.0
    reach = _C.TOUCH_REACH_METERS
    candidates = [
        (cx, fixture["min_z"] - reach),
        (fixture["max_x"] + reach, cz),
        (cx, fixture["max_z"] + reach),
        (fixture["min_x"] - reach, cz),
    ]
    valid: List[Tuple[float, float]] = []
    for x, z in candidates:
        if any(_point_in_box(x, z, solid, _C.SOLID_MARGIN) for solid in solids):
            continue
        if floors and not any(_point_in_box(x, z, floor) for floor in floors):
            continue
        valid.append((x, z))
    return valid


def facing_towards(px: float, pz: float, fx: float, fz: float) -> float:
    """从 (px,pz) 朝向 (fx,fz) 的 facing 角度（0=+Z，90=+X）。"""
    return round(math.degrees(math.atan2(fx - px, fz - pz)), 2)


def _fixture_center(fixture: Dict[str, Any]) -> Tuple[float, float]:
    return ((fixture["min_x"] + fixture["max_x"]) / 2.0,
            (fixture["min_z"] + fixture["max_z"]) / 2.0)


# ----------------------------- 布景道具抓持修正 -----------------------------

def repair_fixture_holds(
    code: str,
    world_prop_points: Dict[str, Tuple[float, float, float]],
) -> Tuple[str, List[str]]:
    """撤销「抓起布景固定件」：moveProp 把世界 makeProp 定义的道具写上 hold
    （角色抓起门上的猫眼/门把当手持物）时，撤掉 hold/hand 并把坐标还原到世界
    落点。手持物必须另起 id 新建（THREE_SCENE_CODE_REQUIREMENTS 道具 id
    契约）。只处理 moveProp——makeProp 是新定义（哪怕 id 撞名），不碰。
    返回 (新代码, 诊断文案列表)；无改动原样返回。
    """
    if not world_prop_points or not code:
        return code, []
    text = normalize_three_scene_code(code)
    messages: List[str] = []
    out = text
    cursor_shift = 0
    for match in _MOVE_PROP_CALL_RE.finditer(text):
        open_index = match.end() - 1
        close_index = _matching_paren(text, open_index)
        if close_index is None:
            continue
        body = text[open_index + 1: close_index]
        name_match = re.match(r"\s*(['\"])([^'\"]*)\1\s*,", body)
        if not name_match:
            continue
        first_arg = name_match.group(2)
        after = body[name_match.end():]
        prop_id = first_arg
        if prop_id not in world_prop_points:
            continue
        if not re.search(r"\bhold\s*:", after):
            continue
        wx, wz, wy = world_prop_points[prop_id]
        new_call = f"'{first_arg}', {_fmt(wx)}, {_fmt(wz)}, {{y: {_fmt(wy)}}}"
        out = out[:open_index + 1 + cursor_shift] + new_call + out[close_index + cursor_shift:]
        shift = len(new_call) - (close_index - open_index - 1)
        cursor_shift += shift
        messages.append(
            f"道具 {prop_id} 是场景布景固定件，不能抓起（hold 已撤销并还原到"
            f"世界落点 ({_fmt(wx)}, {_fmt(wz)})）；手持物请新建道具 id"
        )
    if out != code:
        return out, messages
    return code, []


# ----------------------------- 代码改写（增量 moveActor） -----------------------------

def insert_move_actor_with_facing(code: Any, name: str, x: float, z: float, facing: float) -> str:
    """在最后一个 setCamera 前插入带 facing 的增量 moveActor（无 setCamera 原样返回）。"""
    src = str(code or "")
    last = None
    for match in _SET_CAMERA_NAME_RE.finditer(src):
        last = match
    if last is None:
        return src
    line_start = src.rfind("\n", 0, last.start()) + 1
    indent = src[line_start: last.start()]
    if indent.strip():
        indent = ""
        line_start = last.start()
    insert = f"{indent}moveActor('{name}', {_fmt(x)}, {_fmt(z)}, {{facing: {_fmt(facing)}}});\n"
    return src[:line_start] + insert + src[line_start:]


# ----------------------------- 序列修复主入口 -----------------------------

def repair_slot_anchor_sequence(
    items: Sequence[Dict[str, Any]],
    *,
    world_code: str = "",
    seed_codes: Optional[Sequence[str]] = None,
    spatial_world: Any = None,
) -> List[Dict[str, Any]]:
    """逐镜站位-槽位锚定修复；返回与 items 等长的 [{'code', 'changed', 'diagnostics'}]。

    items： [{'code': 本镜 three_scene_code, 'spatial_layout': 布局,
             'shot_ref': 标签}]
    world_code：本段场景权威布景世界（fixture 唯一真源；空 → 全部跳过，
    fail-open）。seed_codes：链头（世界 + 段内前镜），与前端重放同口径。

    每镜顺序：布景道具抓持撤销（moveProp）→ 可见触碰类槽位锚定（容差外挪
    到最近有效候选、脸朝向装置）。链状态跨镜保持；修writes 以增量 moveActor
    插在 setCamera 前。
    """
    results: List[Dict[str, Any]] = []
    empty = [{"code": str(item.get("code") or ""), "changed": False, "diagnostics": []}
             for item in items]
    if not world_code:
        return empty
    try:
        parsed_world = parse_world_fixtures(world_code)
    except Exception:
        return empty
    fixtures = parsed_world["fixtures"]
    floors = parsed_world["floors"]
    solids = parsed_world["solids"]

    state = _empty_chain_state()
    for seed in seed_codes or []:
        if seed:
            _replay_positions(seed, state)

    for item, result in zip(items, empty):
        code = str(item.get("code") or "")
        diagnostics: List[Dict[str, Any]] = []
        updated = code
        if updated:
            try:
                _replay_positions(updated, state)
            except Exception:
                pass
        # 1) 布景道具抓持撤销（只改本镜代码，不回放——还原点即世界落点）
        try:
            updated, hold_messages = repair_fixture_holds(updated, parsed_world["prop_points"])
        except Exception:
            updated, hold_messages = code, []
        for message in hold_messages:
            diagnostics.append({"shot_ref": item.get("shot_ref"), "severity": "info", "message": message})

        # 2) 可见触碰类槽位锚定
        layout = item.get("spatial_layout")
        if isinstance(layout, dict) and updated:
            bindings = collect_slot_bindings(layout, spatial_world, fixtures)
            for entry in bindings:
                binding = entry.get("binding")
                if binding is None or binding.get("kind") != _TOUCH_KIND:
                    continue
                if entry.get("visibility") not in ("visible", "partial"):
                    continue
                actor = (state.get("actors") or {}).get(entry["name"])
                if actor is None:
                    normalized = normalize_entity_name(entry["name"])
                    actor = (state.get("actors") or {}).get(normalized) if normalized else None
                if actor is None:
                    diagnostics.append({
                        "shot_ref": item.get("shot_ref"), "severity": "warning",
                        "message": f"角色 {entry['name']} 指派槽位 {entry['container']}/"
                                   f"{entry['slot_id']}，但链上没有其站位语句（不入画渲染）",
                    })
                    continue
                candidates = expected_anchor_candidates(binding, floors, solids)
                if not candidates:
                    continue
                cur = (float(actor["x"]), float(actor["z"]))
                nearest = min(candidates, key=lambda c: math.hypot(c[0] - cur[0], c[1] - cur[1]))
                if math.hypot(nearest[0] - cur[0], nearest[1] - cur[1]) <= _C.REPAIR_TOLERANCE_METERS:
                    continue
                facing = facing_towards(nearest[0], nearest[1], *_fixture_center(binding["fixture"]))
                # 本镜已有站位语句时改写最后一条（重放终态即该条），不要新增
                # 重复 moveActor。此前碰撞守卫先把最后一条锚定位置挪走，锚定
                # 守卫再插入一条新行——两个守卫每轮互相覆盖、代码无限增长
                # （故事板8 分镜220/221 实测累积 10+ 条重复行）。只有角色
                # 来自前镜、本镜无调用时才插入增量 moveActor。
                if _has_local_actor_call(updated, entry["name"]):
                    updated = rewrite_actor_call(
                        updated, entry["name"], nearest[0], nearest[1], facing=facing)
                else:
                    updated = insert_move_actor_with_facing(
                        updated, entry["name"], nearest[0], nearest[1], facing)
                actor["x"], actor["z"], actor["facing"] = nearest[0], nearest[1], facing
                diagnostics.append({
                    "shot_ref": item.get("shot_ref"), "severity": "info",
                    "message": f"角色 {entry['name']} 指派 {entry['container']}/"
                               f"{entry['slot_id']}（{binding['label']}），实测 "
                               f"({_fmt(cur[0])}, {_fmt(cur[1])}) 偏离期望站位 "
                               f"({_fmt(nearest[0])}, {_fmt(nearest[1])})，已锚定",
                })

        if updated and updated != code:
            try:
                _replay_positions(updated, state)
            except Exception:
                pass
            result["code"] = updated
            result["changed"] = True
        result["diagnostics"] = diagnostics
        results.append(result)
    return results


# ----------------------------- 回看摘要/复验事实 -----------------------------

def slot_anchor_fact_lines(
    spatial_layout: Any,
    spatial_world: Any,
    world_code: str,
) -> List[str]:
    """回看摘要注入用：每镜可见槽位指派事实行（含 fixture 实测坐标与期望）。

    触碰类给「贴着」距离（TOUCH_REACH），邻接类给「约一步」距离；只列绑定
    成功的可见槽位，泛槽位/多义不输出（不增加噪音）。
    """
    if not world_code:
        return []
    try:
        parsed_world = parse_world_fixtures(world_code)
    except Exception:
        return []
    bindings = collect_slot_bindings(
        spatial_layout, spatial_world, parsed_world["fixtures"], fact_mode=True)
    lines: List[str] = []
    for entry in bindings:
        binding = entry.get("binding")
        if binding is None or entry.get("visibility") not in ("visible", "partial"):
            continue
        fixture = binding["fixture"]
        cx, cz = _fixture_center(fixture)
        if binding["kind"] == _TOUCH_KIND:
            reach_text = f"距其表面约 {_fmt(_C.TOUCH_REACH_METERS)} 米、身体贴上去"
        else:
            reach_text = f"距其约一步（{_fmt(_C.ADJACENT_REACH_METERS)} 米）"
        lines.append(
            f"槽位指派：{entry['name']} = {entry['container']}/{binding['label']}"
            f"（应在 {fixture['name']}({_fmt(cx)}, {_fmt(cz)}) 前{reach_text}、"
            f"脸朝向它）"
        )
    return lines


def verify_slot_anchor_conflicts(
    shots_state: Sequence[Tuple[Any, Dict[str, Any]]],
    *,
    world_code: str = "",
    spatial_world: Any = None,
) -> List[Dict[str, Any]]:
    """补丁后确定性复验：可见触碰类槽位锚定是否仍偏离（只报不修）。

    shots_state：[(shot_dict, 链重放后的 actors 状态)]；返回
    [{'shot_ref', 'name', 'slot', 'distance'}] 偏离清单（distance None =
    链上无该角色站位语句）。
    """
    conflicts: List[Dict[str, Any]] = []
    if not world_code:
        return conflicts
    try:
        parsed_world = parse_world_fixtures(world_code)
    except Exception:
        return conflicts
    for shot, actors in shots_state:
        layout = shot.get("spatial_layout") if isinstance(shot, dict) else None
        if not isinstance(layout, dict):
            continue
        bindings = collect_slot_bindings(layout, spatial_world, parsed_world["fixtures"])
        for entry in bindings:
            binding = entry.get("binding")
            if binding is None or entry.get("visibility") not in ("visible", "partial"):
                continue
            actor = (actors or {}).get(entry["name"])
            if actor is None:
                conflicts.append({
                    "shot_ref": str(shot.get("shot_id") or shot.get("shot_number") or ""),
                    "name": entry["name"], "slot": f"{entry['container']}/{entry['slot_id']}",
                    "distance": None,
                })
                continue
            candidates = expected_anchor_candidates(
                binding, parsed_world["floors"], parsed_world["solids"])
            if not candidates:
                continue
            cur = (float(actor["x"]), float(actor["z"]))
            nearest = min(candidates, key=lambda c: math.hypot(c[0] - cur[0], c[1] - cur[1]))
            distance = math.hypot(nearest[0] - cur[0], nearest[1] - cur[1])
            if distance > _C.REPAIR_TOLERANCE_METERS:
                conflicts.append({
                    "shot_ref": str(shot.get("shot_id") or shot.get("shot_number") or ""),
                    "name": entry["name"], "slot": f"{entry['container']}/{entry['slot_id']}",
                    "distance": round(distance, 2),
                })
    return conflicts
