"""拆分后的 3D 空间回看。

第一稿 three_scene_code 写完后，按预览人偶的实测骨骼重放，把坐标交回模型改一次。
模型只返回坐标补丁。调用失败或补丁为空时保留第一稿。

实测里包含「入画实测」行：按当前机位与画幅的确定性投影，标出完全出画的角色、
画面内每人的水平朝向档位和焦点处的横向可视宽度（只报数，不改机位）——拆分
模型常想多人同框却算不出竖屏视锥（真机 2026-11-18 第1集分镜1：描述三人中景，
9:16 机位只框住一人），也常把机位写进角色背后却在机位声明里写「正前方」（真机
2026-11-28 板24 分镜2/3/5/7：描述照写面部特写，成图画出正脸与 3D 相反），
把这些实测交给模型自己决定补丁（收紧站位/调机位/绕到脸前/让角色转身），是
「肇事者自修」的闭环；补丁落地后 verify_frame_coverage 做确定性复验，剩余
矛盾由描述校对兜底（描述对齐到 3D，见 llm/desc_side_reconciler.py）。

不替模型判断道具该放在膝盖还是脚上。
"""
from __future__ import annotations

import json
import logging
import math
import re
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .three_collision import (
    _ACTOR_PROP_CALL_RE,
    _SET_CAMERA_NAME_RE,
    _find_call_span,
    _split_top_level_args,
)
from services.storyboard_spatial.three_code import normalize_three_scene_code
from services.storyboard_spatial.three_code_gate import three_code_gate
from config.three_scene_constants import ThreeCodeGateConstants
from .three_composition import (
    SIDE_OFFSCREEN_BACK,
    SIDE_OFFSCREEN_SIDE,
    build_composition_directive,
    facing_camera_label,
    mentioned_frame_conflicts,
    screen_side,
    tan_h_from,
)
from services.storyboard_spatial.three_code import world_bounds
from services.storyboard_spatial.three_framing import (
    parse_three_code,
    rewrite_set_camera,
    ring_degrees,
)
from .three_framing_repair import (
    FRAMING_OTS_EMBEDDED_DIST,
    _camera_basis,
    portrait_coframe_hint,
)
from .three_orbit import (
    camera_from_orbit,
    get_camera_orbit_anchor,
    parse_orbit_degrees,
)

logger = logging.getLogger(__name__)

SPACE_REVIEW_PENDING_CODE = "space_review_pending"
# 回看补丁已落库的 post-processing 检查点标记（2026-12-04）：恢复时凭它直接
# 从已补丁 parsed 继续描述校对/校验/QC，不再首稿 parse 或重复付费回看。
SPACE_REVIEW_DONE_CODE = "space_review_done"
# 交到手里时，道具中心相对手骨：向下 0.05 米，沿角色前方 0.08 米。
# 与 spatial_3d_preview.js placeHeldProps 一致。
PALM_DROP = 0.05
PALM_FORWARD = 0.08

_LANDMARK_LABELS = (
    ("hip", "髋"),
    ("head", "头"),
    ("knee_left", "左膝"),
    ("knee_right", "右膝"),
    ("foot_left", "左脚"),
    ("foot_right", "右脚"),
    ("hand_left", "左手"),
    ("hand_right", "右手"),
    ("hand_left_raised", "左手抬起"),
    ("hand_right_raised", "右手抬起"),
)
_SHOT_TEXT_KEYS = (
    "title",
    "shot_type",
    "opening_frame_description",
    "scene_desc",
    "scene_detail",
    "action",
)
_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_$])(startScene|makeActor|moveActor|makeProp|moveProp)\s*\("
)
_FIELD_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*:")

_LANDMARKS = None


def _landmarks() -> Dict[str, Dict[str, Tuple[float, float, float]]]:
    global _LANDMARKS
    if _LANDMARKS is None:
        path = Path(__file__).with_name("mannequin_landmarks.json")
        raw = json.loads(path.read_text(encoding="utf-8"))
        loaded: Dict[str, Dict[str, Tuple[float, float, float]]] = {}
        for pose_name in ("stand", "crouch"):
            loaded[pose_name] = {
                key: (float(value[0]), float(value[1]), float(value[2]))
                for key, value in (raw.get(pose_name) or {}).items()
            }
        _LANDMARKS = loaded
    return _LANDMARKS


def _fmt(value: float) -> str:
    return f"{round(float(value), 2):g}"


def _unquote(text: str) -> str:
    raw = str(text or "").strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"":
        return raw[1:-1]
    return raw


def _number(text: str) -> Optional[float]:
    raw = str(text or "").strip()
    if not re.fullmatch(r"[-+]?\d+(?:\.\d+)?", raw):
        return None
    return float(raw)


def _hand_side(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in {"left", "l", "左", "左手"}:
        return "left"
    return "right"


def _pose_kind(pose: Any) -> str:
    """与预览 resolvePose 的弯膝区间一致。坐姿人偶不弯膝，用站姿骨骼。"""
    text = str(pose or "").strip()
    lowered = text.lower()
    if lowered in {"蹲", "蹲姿", "crouch"}:
        return "crouch"
    numeric = _number(text)
    if numeric is None:
        return "stand"
    scale_y = min(1.2, max(0.4, numeric))
    if 0.58 < scale_y <= 0.7:
        return "crouch"
    return "stand"


def _pose_note(pose: Any) -> str:
    text = str(pose or "").strip()
    lowered = text.lower()
    numeric = _number(text)
    scale_y = None if numeric is None else min(1.2, max(0.4, numeric))
    if lowered in {"坐", "坐姿", "sit"} or (scale_y is not None and scale_y <= 0.58):
        return "预览不另做坐姿，骨骼与站姿相同"
    if _pose_kind(pose) == "crouch":
        return "已弯膝，脚已贴地"
    return "未弯膝"


def _parse_options(src: str) -> Dict[str, str]:
    text = str(src or "").strip()
    if not text.startswith("{"):
        return {}
    fields: Dict[str, str] = {}
    i = 1
    length = len(text)
    while i < length:
        while i < length and text[i] in " \n\t\r":
            i += 1
        if i >= length or text[i] == "}":
            break
        match = _FIELD_RE.match(text, i)
        if not match:
            break
        key = match.group(1)
        i = match.end()
        start = i
        depth = 0
        while i < length:
            ch = text[i]
            if ch in "{([":
                depth += 1
            elif ch in "})]":
                if depth == 0:
                    break
                depth -= 1
            elif ch == "," and depth == 0:
                break
            i += 1
        fields[key] = text[start:i].strip()
        if i < length and text[i] == ",":
            i += 1
    return fields


def _upsert_number_field(options: str, key: str, value: float) -> str:
    text = str(options or "").strip()
    rendered = _fmt(value)
    if not text.startswith("{"):
        return "{" + f"{key}: {rendered}" + "}"
    i = 1
    length = len(text)
    while i < length:
        while i < length and text[i] in " \n\t\r":
            i += 1
        if i >= length or text[i] == "}":
            break
        match = _FIELD_RE.match(text, i)
        if not match:
            break
        if match.group(1) == key:
            value_start = match.end()
            depth = 0
            j = value_start
            while j < length:
                ch = text[j]
                if ch in "{([":
                    depth += 1
                elif ch in "})]":
                    if depth == 0:
                        break
                    depth -= 1
                elif ch == "," and depth == 0:
                    break
                j += 1
            return text[:value_start] + " " + rendered + text[j:]
        depth = 0
        i = match.end()
        while i < length:
            ch = text[i]
            if ch in "{([":
                depth += 1
            elif ch in "})]":
                if depth == 0:
                    break
                depth -= 1
            elif ch == "," and depth == 0:
                i += 1
                break
            i += 1
    insert_at = text.rfind("}")
    if insert_at < 0:
        return text
    prefix = text[:insert_at].rstrip()
    joiner = "" if prefix.endswith("{") else ", "
    return prefix + joiner + f"{key}: {rendered}" + text[insert_at:]


def _call_events(code: str) -> List[Dict[str, Any]]:
    text = normalize_three_scene_code(code)
    events: List[Dict[str, Any]] = []
    for match in _TOKEN_RE.finditer(text):
        kind = match.group(1)
        if kind == "startScene":
            events.append({"kind": "reset"})
            continue
        span = _find_call_span(text, match.end())
        if span is None:
            continue
        args_start, close_idx = span
        body = text[args_start:close_idx]
        name_match = re.match(r"\s*['\"]([^'\"]+)['\"]\s*,", body)
        if not name_match:
            continue
        name = name_match.group(1).strip()
        rest = body[name_match.end():]
        parts = [part.strip() for part in _split_top_level_args(rest)]
        if len(parts) < 2:
            continue
        x = _number(parts[0])
        z = _number(parts[1])
        if x is None or z is None:
            continue
        options = parts[2] if len(parts) >= 3 else ""
        fields = _parse_options(options)
        events.append({
            "kind": "actor" if "Actor" in kind else "prop",
            "api": kind,
            "name": name,
            "x": x,
            "z": z,
            "options": options,
            "fields": fields,
            "args_start": args_start,
            "close_idx": close_idx,
            "name_end": args_start + name_match.end(),
        })
    return events


def _prop_id(event: Dict[str, Any]) -> str:
    raw_id = _unquote(event["fields"].get("id") or "")
    if raw_id:
        return raw_id
    return str(event["name"])


def _empty_state() -> Dict[str, Any]:
    return {"actors": {}, "props": {}, "camera": None}


def _apply_event(state: Dict[str, Any], event: Dict[str, Any]) -> None:
    if event["kind"] == "reset":
        state["actors"] = {}
        state["props"] = {}
        state["camera"] = None
        return
    if event["kind"] == "actor":
        previous = state["actors"].get(event["name"]) or {}
        facing = previous.get("facing", 0.0)
        pose = previous.get("pose", "")
        if "facing" in event["fields"]:
            number = _number(event["fields"]["facing"])
            if number is not None:
                facing = number
        elif event["api"] == "makeActor":
            facing = 0.0
        if "pose" in event["fields"]:
            pose = _unquote(event["fields"]["pose"])
        elif event["api"] == "makeActor":
            pose = ""
        state["actors"][event["name"]] = {
            "name": event["name"],
            "x": event["x"],
            "z": event["z"],
            "facing": facing,
            "pose": pose,
        }
        return
    prop_id = _prop_id(event)
    previous = state["props"].get(prop_id) or {}
    y = previous.get("y", 0.3)
    if "y" in event["fields"]:
        number = _number(event["fields"]["y"])
        if number is not None:
            y = number
    elif event["api"] == "makeProp":
        y = 0.3
    hold = previous.get("hold") or ""
    hand = previous.get("hand") or ""
    aim = previous.get("aim") or ""
    if event["api"] == "moveProp" and "hold" not in event["fields"]:
        hold = ""
        hand = ""
    if "hold" in event["fields"]:
        hold = _unquote(event["fields"]["hold"])
        hand = _hand_side(event["fields"].get("hand"))
    if "aim" in event["fields"]:
        aim = _unquote(event["fields"]["aim"])
    display = previous.get("display") or event["name"]
    if event["api"] == "makeProp":
        display = event["name"]
    state["props"][prop_id] = {
        "id": prop_id,
        "display": display,
        "x": event["x"],
        "z": event["z"],
        "y": y,
        "hold": hold,
        "hand": hand,
        "aim": aim,
    }


def _replay(code: str, state: Dict[str, Any]) -> None:
    text = normalize_three_scene_code(code)
    for event in _call_events(text):
        _apply_event(state, event)
    camera = parse_three_code(text).get("camera")
    if camera:
        state["camera"] = camera


def _local_to_world(
    origin_x: float,
    origin_z: float,
    facing: float,
    local: Sequence[float],
) -> Tuple[float, float, float]:
    yaw = math.radians(float(facing))
    cosine = math.cos(yaw)
    sine = math.sin(yaw)
    lx, ly, lz = float(local[0]), float(local[1]), float(local[2])
    return (
        origin_x + lx * cosine + lz * sine,
        ly,
        origin_z - lx * sine + lz * cosine,
    )


def _actor_points(actor: Dict[str, Any]) -> Dict[str, Tuple[float, float, float]]:
    table = _landmarks()[_pose_kind(actor.get("pose"))]
    points = {}
    for key, _label in _LANDMARK_LABELS:
        local = table.get(key)
        if not local:
            continue
        points[key] = _local_to_world(actor["x"], actor["z"], actor.get("facing") or 0, local)
    return points


def _prop_center(prop: Dict[str, Any], actors: Dict[str, Any]) -> Tuple[float, float, float]:
    holder = str(prop.get("hold") or "").strip()
    actor = actors.get(holder) if holder else None
    if not actor:
        return (float(prop["x"]), float(prop["y"]), float(prop["z"]))
    points = _actor_points(actor)
    side = _hand_side(prop.get("hand"))
    bone = points.get(f"hand_{side}_raised") or points.get(f"hand_{side}")
    if not bone:
        return (float(prop["x"]), float(prop["y"]), float(prop["z"]))
    palm_local_y = -PALM_DROP
    palm_local_z = PALM_FORWARD
    yaw = math.radians(float(actor.get("facing") or 0))
    return (
        bone[0] + palm_local_z * math.sin(yaw),
        bone[1] + palm_local_y,
        bone[2] + palm_local_z * math.cos(yaw),
    )


def _dist(a: Sequence[float], b: Sequence[float]) -> float:
    return math.sqrt(sum((float(a[i]) - float(b[i])) ** 2 for i in range(3)))


def _fmt_point(point: Sequence[float]) -> str:
    return f"({_fmt(point[0])}, {_fmt(point[1])}, {_fmt(point[2])})"


def _shot_text(shot: Dict[str, Any]) -> str:
    lines = []
    for key in _SHOT_TEXT_KEYS:
        value = shot.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if not text:
            continue
        lines.append(f"{key}: {text[:500]}")
    return "\n".join(lines)


def _nearest_actor(
    prop: Dict[str, Any],
    actors: Dict[str, Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    best = None
    best_d = None
    for actor in actors.values():
        distance = math.hypot(prop["x"] - actor["x"], prop["z"] - actor["z"])
        if best_d is None or distance < best_d:
            best = actor
            best_d = distance
    return best


def iter_code_shots(parsed: Dict[str, Any]) -> Iterable[Dict[str, Any]]:
    for group in (parsed.get("shot_groups") or []):
        if not isinstance(group, dict):
            continue
        for shot in (group.get("shots") or []):
            if isinstance(shot, dict) and str(shot.get("three_scene_code") or "").strip():
                yield shot


def _camera_separation_lines(
    eye: Tuple[float, float, float],
    target: Tuple[float, float, float],
    earlier: Sequence[Tuple[str, Tuple[float, float, float], Tuple[float, float, float]]],
) -> List[str]:
    """写出本镜离上一镜、以及离更早某一镜的眼睛和焦点距离。只报数，不改机位。"""
    if not earlier:
        return []
    previous_label, previous_eye, previous_target = earlier[-1]
    previous_name = "上一镜" if previous_label == "上一镜" else f"上一镜（{previous_label}）"
    lines = [
        f"与{previous_name}机位：眼睛相距 {_fmt(_dist(eye, previous_eye))} 米，"
        f"焦点相距 {_fmt(_dist(target, previous_target))} 米"
    ]
    nearest_label, nearest_eye, nearest_target = min(
        earlier,
        key=lambda item: _dist(eye, item[1]) + _dist(target, item[2]),
    )
    if nearest_label == previous_label:
        return lines
    nearest_gap = _dist(eye, nearest_eye) + _dist(target, nearest_target)
    previous_gap = _dist(eye, previous_eye) + _dist(target, previous_target)
    if nearest_gap + 0.05 >= previous_gap:
        return lines
    lines.append(
        f"与更早的{nearest_label}：眼睛相距 {_fmt(_dist(eye, nearest_eye))} 米，"
        f"焦点相距 {_fmt(_dist(target, nearest_target))} 米"
    )
    return lines


def _coverage_lines(
    actors: Dict[str, Dict[str, Any]],
    camera: Dict[str, Any],
    tan_h: Optional[float],
) -> List[str]:
    """本镜机位的「入画实测」：每人画内方位/朝向档位/完全出画 + 焦点处横向可视宽度。

    只报数不判断（实测口径与构图指令 screen_side 同函数；朝向档位与构图
    指令 facing_camera_label 同函数）。tan_h 为 None（未传画幅）时只做相机
    后方判定，横向出画不报——与校对器退化语义一致。朝向档位（2026-11-28，
    真机板24 分镜2/3/5/7）：拆分 LLM 常把机位写进角色背后却在 camera_anchor
    声明「正前方」，描述照写脸/表情，成图与 3D 相反——实测行把这层事实亮给
    回看模型（它拿到的机位只有原始 eye/target 坐标，靠自己做空间推理发现
    「机位在谁背后」恰恰不靠谱），修法规则见 SPACE_REVIEW_SYSTEM。
    """
    if not actors or not camera:
        return []
    eye = tuple(float(v) for v in camera["eye"])
    target = tuple(float(v) for v in camera["target"])
    basis = _camera_basis(eye, target)
    if basis is None:
        return []
    parts = []
    for name, actor in actors.items():
        side = screen_side(
            basis, eye, (float(actor["x"]), float(actor["z"])), tan_h=tan_h,
        )
        if side in (SIDE_OFFSCREEN_BACK, SIDE_OFFSCREEN_SIDE):
            parts.append(f"{name} 完全出画（{side}）")
        elif side:
            facing_label = facing_camera_label(
                actor.get("facing"),
                (float(actor["x"]), float(actor["z"])),
                eye,
            )
            parts.append(f"{name} {side}" + (f"、{facing_label}" if facing_label else ""))
    if not parts:
        return []
    dist = math.dist(eye, target)
    line = f"入画实测：{'；'.join(parts)}。焦点距机位 {_fmt(dist)} 米"
    if tan_h:
        line += f"，该距离横向可视约 ±{_fmt(dist * tan_h)} 米"
    return [line]


def _coframe_lines(
    aspect: Optional[float],
    ratio_text: str,
    scene_worlds: Optional[Sequence[Dict[str, Any]]],
) -> List[str]:
    """摘要头部的两条约束（只报事实，判断仍交给模型）：

    - 竖屏同框：画幅已知且为竖屏时给出水平视野 / 画面宽度 / 并排间距
      （与取景守卫同源，three_framing.portrait_coframe_hint）。真机
      2026-11-25 故事板18：回看模型已算出「两人相距 4.7 米要同框得退到
      10 米」，但提示词没有数字可依，只能一路试机位。
    - 场景布景范围：机位 eye 与站位都不得出这个范围（墙外没有可站的
      空间）。取不到世界（首拆 / 导演台关闭）时不写。
    """
    lines: List[str] = []
    hint = portrait_coframe_hint(aspect, ratio_text, staging_only=True) if aspect else ""
    if hint:
        lines.append(hint)
    for entry in scene_worlds or []:
        if not isinstance(entry, dict):
            continue
        bounds = world_bounds(entry.get("world_code"))
        if not bounds:
            continue
        name = str(entry.get("name") or "").strip()
        lines.append(
            f"场景「{name}」布景范围 x∈[{_fmt(bounds['min_x'])}, {_fmt(bounds['max_x'])}]、"
            f"z∈[{_fmt(bounds['min_z'])}, {_fmt(bounds['max_z'])}]："
            "机位 eye 和角色站位都必须落在这个范围内（范围外是墙外或屋外，没有可站的空间）。"
        )
    return lines


def build_space_digest(
    parsed: Dict[str, Any],
    seed_code: Any = None,
    aspect: Optional[float] = None,
    seed_chain_codes: Optional[Sequence[str]] = None,
    scene_worlds: Optional[Sequence[Dict[str, Any]]] = None,
    ratio_text: str = "",
) -> str:
    """重放本段代码，写出实测坐标。没有可重放的镜头时返回空串。

    aspect：画幅宽高比（'9:16' → 0.5625），与各镜机位 fov 一起算水平视半角，
    供「入画实测」的横向出画判定；未传时入画实测只做相机后方判定。
    ratio_text：画幅原文（'9:16'），竖屏同框约束的标签；scene_worlds：
    segment_context['location_worlds']（[{'name', 'world_code'}]），有则在
    头部写出场景布景范围。两者都只加事实，未传时摘要与原来逐字节一致。
    seed_code：拆分段内播种（分解前完整链）；seed_chain_codes：合成重放
    链头列表（world_code + 段链，location_3d_space_design.md §8.2——读侧
    消费落库分解后数据时按段喂入，world 作链头）。
    """
    if not isinstance(parsed, dict):
        return ""
    shots = list(iter_code_shots(parsed))
    if not shots:
        return ""
    state = _empty_state()
    seeds = [str(s or "").strip() for s in (seed_chain_codes or [])]
    if not seeds:
        seed = str(seed_code or "").strip()
        seeds = [seed] if seed else []
    for seed in seeds:
        if seed:
            _replay(seed, state)
    blocks = [
        "下面是这一段 3D 空间按预览人偶重放后的实测，单位米。",
        "髋、膝、脚、手、头是这套人偶的实测位置。局部 +X 是角色左侧，+Z 是脸的前方。",
        "焦点高度跟这一镜真正在拍的实测点走，不要套用记过的眼高。",
        "每镜的「槽位指派」行是该镜 spatial_layout 的结构化指派（哪个人应贴着哪个"
        "装置）：指派行的角色实测站位必须与指派一致（距离、朝向），不一致就给"
        "这一镜写 actors 补丁；没列指派行的角色不要按指派强行挪动。",
        "请对照每镜画面描述自己决定要不要改。实测不判断对错。",
    ]
    blocks.extend(_coframe_lines(aspect, ratio_text, scene_worlds))
    # 槽位指派事实（three_slot_anchor，2026-12-01 故事板8 分镜15/16 真机案）：
    # 拆分 LLM 会把指派到具体装置槽位（贴猫眼/按门把）的角色写飞一米开外，
    # 把世界布景道具抓进手里；把指派事实（含装置实测坐标与期望距离）亮给
    # 回看模型自修。世界按 shot['location_name'] 匹配 scene_worlds；段生成期
    # 未回填 location_name 时退化为单世界段直接用；拿不到不输出（fail-open）。
    world_by_name = {}
    single_world_code = ""
    for entry in scene_worlds or []:
        if not isinstance(entry, dict):
            continue
        code = str(entry.get("world_code") or "").strip()
        if not code:
            continue
        name = str(entry.get("name") or "").strip()
        if name:
            world_by_name[name] = code
        if not single_world_code:
            single_world_code = code
    multi_world = len({id(v) for v in world_by_name.values()}) > 1
    from .three_slot_anchor import slot_anchor_fact_lines
    slot_facts_enabled = bool(single_world_code)
    earlier_cameras: List[Tuple[str, Tuple[float, float, float], Tuple[float, float, float]]] = []
    seed_camera = state.get("camera")
    if seed_camera:
        earlier_cameras.append((
            "上一镜",
            tuple(seed_camera["eye"]),
            tuple(seed_camera["target"]),
        ))
    for index, shot in enumerate(shots):
        code = str(shot.get("three_scene_code") or "")
        _replay(code, state)
        lines = [f"【镜头 {index}】"]
        text = _shot_text(shot)
        if text:
            lines.append(text)
        if slot_facts_enabled and isinstance(shot, dict):
            world_code = ""
            if multi_world:
                world_code = world_by_name.get(
                    str(shot.get("location_name") or "").strip(), "")
            else:
                world_code = single_world_code
            if world_code:
                try:
                    lines.extend(slot_anchor_fact_lines(
                        shot.get("spatial_layout"),
                        shot.get("spatial_world"),
                        world_code,
                    ))
                except Exception:
                    pass
        if not state["actors"] and not state["props"] and not state["camera"]:
            lines.append("本镜没有解析出站位、道具或机位。")
            blocks.append("\n".join(lines))
            continue
        for actor in state["actors"].values():
            lines.append(
                f"角色 {actor['name']} 站位 ({_fmt(actor['x'])}, {_fmt(actor['z'])}) "
                f"朝向 { _fmt(actor.get('facing') or 0) }° 姿态 {actor.get('pose') or '站姿'} "
                f"（{_pose_note(actor.get('pose'))}）"
            )
            points = _actor_points(actor)
            for key, label in _LANDMARK_LABELS:
                point = points.get(key)
                if point:
                    lines.append(f"  {label} {_fmt_point(point)}")
        for prop in state["props"].values():
            center = _prop_center(prop, state["actors"])
            if prop.get("hold"):
                lines.append(
                    f"道具 {prop['id']} {prop.get('display') or ''} 握在 {prop['hold']} 的"
                    f"{'左手' if _hand_side(prop.get('hand')) == 'left' else '右手'}，"
                    f"中心在掌心 {_fmt_point(center)}。坐标补丁不会移动手里的道具。"
                )
                continue
            line = (
                f"道具 {prop['id']} {prop.get('display') or ''} 中心 {_fmt_point(center)}"
            )
            actor = _nearest_actor(prop, state["actors"])
            if actor:
                points = _actor_points(actor)
                distances = []
                for key, label in _LANDMARK_LABELS:
                    if key.startswith("hand_"):
                        continue
                    point = points.get(key)
                    if point:
                        distances.append(f"{label} {_fmt(_dist(center, point))} 米")
                if distances:
                    line += f"，离 {actor['name']} " + "、".join(distances)
            lines.append(line)
        camera = state["camera"]
        if camera:
            lines.append(
                "机位 eye "
                + _fmt_point(camera["eye"])
                + " target "
                + _fmt_point(camera["target"])
                + f" fov {_fmt(camera.get('fov') or 50)}"
            )
            lines.extend(_camera_separation_lines(
                tuple(camera["eye"]),
                tuple(camera["target"]),
                earlier_cameras,
            ))
            orbit_anchor = get_camera_orbit_anchor(shot.get("spatial_layout"))
            if orbit_anchor:
                orbit_actor = state["actors"].get(orbit_anchor["name"])
                if orbit_actor:
                    ring = ring_degrees(
                        tuple(camera["eye"]),
                        (float(orbit_actor["x"]), float(orbit_actor["z"])),
                        float(orbit_actor.get("facing") or 0),
                    )
                    if ring is not None:
                        lines.append(
                            f"机位实测：相对 {orbit_anchor['name']} 环位 {_fmt(ring)}°"
                        )
                    intent = (
                        f"机位意图：相对 {orbit_anchor['name']} orbit "
                        f"{_fmt(orbit_anchor['orbit_degrees'])}°"
                    )
                    if "distance_m" in orbit_anchor:
                        intent += f"、距离 {_fmt(orbit_anchor['distance_m'])} 米"
                    if "eye_height_m" in orbit_anchor:
                        intent += f"、机位高 {_fmt(orbit_anchor['eye_height_m'])} 米"
                    lines.append(intent)
            tan_h = tan_h_from(camera.get("fov"), aspect) if aspect else None
            lines.extend(_coverage_lines(state["actors"], camera, tan_h))
            earlier_cameras.append((
                f"镜头 {index}",
                tuple(camera["eye"]),
                tuple(camera["target"]),
            ))
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


SPACE_REVIEW_SYSTEM = """你已经写过这一段镜头的 3D 空间。用户消息是重放后的实测坐标。
只输出一个 JSON 对象，不要解释，不要 markdown。
不需要改的镜头不要写进 shots。全部保持时输出 {"shots":[]}。
格式：
{"shots":[{"index":0,"props":[{"id":"prop_001","x":0.4,"z":0.2,"y":0.52}],"actors":[{"name":"角色","x":0,"z":0,"facing":90,"pose":0.62}],"camera":{"eye":[1,1,1],"target":[0.4,0.52,0],"fov":40}}]}
如果本镜带「机位意图：相对 某角色 orbit ...」，改水平环位时 camera 必须输出 orbit，例如 {"camera":{"orbit":{"orbit_degrees":-30,"distance_m":1.5,"eye_height_m":1.55},"target":[0.4,0.52,0],"fov":40}}；不要用 eye 表达这类机位。orbit 的 0° 是该角色脸正前方，正值在角色右侧，负值在左侧，±180° 是正背面。
只改坐标。不要输出 three.js，不要改外形。
手里的道具中心在掌心，不要给它写 props。
髋、膝、脚、手、头的数字就是这套人偶的位置，按实测摆，不要套用固定膝高，也不要套用记过的眼高。
这一镜的焦点高度跟它真正在拍的那个实测点走：拍脸或头部就靠近头，拍灯、膝上的道具或其他物体就靠近那件东西。改不改由你决定。
同一段里如果这一镜的画面和先前某一镜不是同一幅画面，而眼睛移动不到本镜拍摄距离的两成、焦点仍是同一个点，就给这一镜写 camera，换距离、高度，或站到主体另一侧。只改重合的那一镜。一镜里的「镜头固定」不是去抄另一镜。只有明确延续上一镜、没有新的视觉信息时，才保持原来的眼睛和焦点。
每镜的「入画实测」是按当前机位与画幅算出的确定性投影：哪些角色完全在画面外、焦点距离处横向可视多少米。如果这一镜的画面描述把一个完全出画的角色写进了画面（描述里给了他动作、表情、位置），给这一镜写 camera（换距离、高度或角度）或 actors（收紧站位）补丁，把该角色摆回画面内；竖屏画幅横向可视窄，多人同场优先收紧站位：把出画的人挪到另一人相对机位的侧边（两人到机位的距离接近、相对机位横向并排），不是把他往镜头跟前挪，也不要靠把机位一路退远来凑同框——那会破坏景别；机位 eye 不得写出场景布景范围（墙外没有可站的空间）。挪到镜头跟前的角色坐标、贴进角色身体的机位（距任意在场角色不足 0.35 米）会被系统拒收，其余补丁照常生效。用户消息给了画幅、画面宽度或场景范围时，以它给的数字为准。如果出画角色在描述里本来就没有戏份、只是画外交代，不要动。
「入画实测」还给画面内每个角色标了水平朝向档位（正位/前侧3/4位/侧位/后侧3/4位/背位，人物相对镜头的确定性投影）。这一镜的描述明显在拍某人的脸或表情（面部特写、眼神、笑容），而他的档位是「后侧3/4位/背位」——机位被写到了他的背后，画面只能拍到后脑：给这一镜写 camera 补丁，把机位绕到该角色的脸前（保持原有距离、高度与 fov，只改水平方位，不要拉远）。反过来，描述明确写他的背影/后脑（目送、望着背影）而档位是「正位/前侧」时，给他写 actors 补丁转身（facing 让他背对机位）。以描述的叙事为准：要脸就动机位，要背影就转身；描述没提正反面时不为朝向本身动补丁。
每镜开头的「槽位指派」行是该镜 spatial_layout 的结构化指派（例：某角色 = 309门体表面/猫眼外侧，应在 黄铜猫眼(0.18, 1.28) 前贴着、脸朝向它）：指派行的角色实测站位必须与指派一致——不在装置前、距离明显超出或背对装置的，给这一镜写 actors 补丁（x/z 移到装置前、facing 朝向它）；手里道具同理（指派/描述说他手里拿的是手机，就不该空着手，也不该把门上装置写进手里）。没列指派行的角色与站位不要按指派行硬套。"""


def parse_review_response(text: Any) -> List[Dict[str, Any]]:
    raw = str(text or "").strip()
    if not raw:
        return []
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?", "", raw).strip()
        if raw.endswith("```"):
            raw = raw[:-3].strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        return []
    try:
        payload = json.loads(raw[start:end + 1])
    except json.JSONDecodeError:
        return []
    shots = payload.get("shots") if isinstance(payload, dict) else None
    if not isinstance(shots, list):
        return []
    cleaned = []
    for item in shots:
        if isinstance(item, dict) and item.get("index") is not None:
            cleaned.append(item)
    return cleaned


def _option_updates(item: Dict[str, Any], keys: Sequence[str]) -> Dict[str, float]:
    updates = {}
    for key in keys:
        if key not in item:
            continue
        number = _number(str(item.get(key)))
        if number is not None:
            updates[key] = number
    return updates


def _rewrite_xz_and_options(
    code: str,
    predicate,
    x: Optional[float],
    z: Optional[float],
    updates: Dict[str, float],
) -> str:
    last = None
    for match in _ACTOR_PROP_CALL_RE.finditer(code):
        span = _find_call_span(code, match.end())
        if span is None:
            continue
        args_start, close_idx = span
        body = code[args_start:close_idx]
        name_match = re.match(r"\s*['\"]([^'\"]+)['\"]\s*,", body)
        if not name_match:
            continue
        name = name_match.group(1).strip()
        rest = body[name_match.end():]
        parts = [part.strip() for part in _split_top_level_args(rest)]
        fields = _parse_options(parts[2] if len(parts) >= 3 else "")
        if not predicate(match.group(1), name, fields):
            continue
        last = (args_start, close_idx, name_match.end(), parts)
    if last is None:
        return code
    args_start, close_idx, name_end, parts = last
    if len(parts) < 2:
        return code
    if x is not None:
        parts[0] = _fmt(x)
    if z is not None:
        parts[1] = _fmt(z)
    options = parts[2] if len(parts) >= 3 else ""
    for key, value in updates.items():
        options = _upsert_number_field(options, key, value)
    if options:
        if len(parts) >= 3:
            parts[2] = options
        else:
            parts.append(options)
    rebuilt = " " + ", ".join(parts)
    name_abs_end = args_start + name_end
    return code[:name_abs_end] + rebuilt + code[close_idx:]


def _insert_before_camera(code: str, statement: str) -> str:
    last = None
    for match in _SET_CAMERA_NAME_RE.finditer(code):
        last = match
    if last is None:
        suffix = "" if code.endswith("\n") or not code else "\n"
        return code + suffix + statement + "\n"
    line_start = code.rfind("\n", 0, last.start()) + 1
    indent = code[line_start:last.start()]
    if indent.strip():
        indent = ""
        line_start = last.start()
    return code[:line_start] + f"{indent}{statement}\n" + code[line_start:]


def _apply_prop(code: str, state_props: Dict[str, Any], item: Dict[str, Any]) -> str:
    prop_id = str(item.get("id") or "").strip()
    if not prop_id or prop_id not in state_props:
        return code
    current = state_props[prop_id]
    if current.get("hold"):
        return code
    x = _number(str(item["x"])) if "x" in item else None
    z = _number(str(item["z"])) if "z" in item else None
    y = _number(str(item["y"])) if "y" in item else None
    if x is None and z is None and y is None:
        return code
    next_x = current["x"] if x is None else x
    next_z = current["z"] if z is None else z
    next_y = current["y"] if y is None else y

    def predicate(api: str, name: str, fields: Dict[str, str]) -> bool:
        if "Prop" not in api:
            return False
        found = _unquote(fields.get("id") or "") or name
        return found == prop_id

    rewritten = _rewrite_xz_and_options(
        code,
        predicate,
        next_x,
        next_z,
        {"y": next_y} if y is not None else {},
    )
    if rewritten != code:
        return rewritten
    return _insert_before_camera(
        code,
        f"moveProp('{prop_id}', {_fmt(next_x)}, {_fmt(next_z)}, {{y: {_fmt(next_y)}}});",
    )


def _apply_actor(code: str, state_actors: Dict[str, Any], item: Dict[str, Any]) -> str:
    name = str(item.get("name") or "").strip()
    if not name or name not in state_actors:
        return code
    current = state_actors[name]
    x = _number(str(item["x"])) if "x" in item else None
    z = _number(str(item["z"])) if "z" in item else None
    updates = _option_updates(item, ("facing", "pose"))
    if x is None and z is None and not updates:
        return code
    next_x = current["x"] if x is None else x
    next_z = current["z"] if z is None else z

    def predicate(api: str, found_name: str, _fields: Dict[str, str]) -> bool:
        return "Actor" in api and found_name == name

    rewritten = _rewrite_xz_and_options(code, predicate, next_x, next_z, updates)
    if rewritten != code:
        return rewritten
    options = []
    for key in ("facing", "pose"):
        if key in updates:
            options.append(f"{key}: {_fmt(updates[key])}")
    option_text = ", {" + ", ".join(options) + "}" if options else ""
    return _insert_before_camera(
        code,
        f"moveActor('{name}', {_fmt(next_x)}, {_fmt(next_z)}{option_text});",
    )


def _apply_camera(code: str, item: Dict[str, Any]) -> str:
    camera = item.get("camera")
    if not isinstance(camera, dict):
        return code
    existing = parse_three_code(code).get("camera")
    eye = camera.get("eye")
    target = camera.get("target")
    if not (isinstance(eye, list) and len(eye) >= 3):
        # orbit 补丁常只给 target/fov：水平 eye 随后由 orbit 求解器重写，这里
        # 沿用当前机位作为载体；完全没有可复用机位时不造 setCamera。
        if not existing or (target is None and camera.get("fov") is None):
            return code
        eye = existing["eye"]
    if not (isinstance(target, list) and len(target) >= 3):
        if not existing:
            return code
        target = existing["target"]
    try:
        default_fov = existing["fov"] if existing else 50
        fov = float(camera.get("fov") if camera.get("fov") is not None else default_fov)
        payload = {
            "eye": (float(eye[0]), float(eye[1]), float(eye[2])),
            "target": (float(target[0]), float(target[1]), float(target[2])),
            "fov": fov,
        }
    except (TypeError, ValueError):
        return code
    return rewrite_set_camera(code, payload)


def _post_patch_actor_state(
    snapshot: Dict[str, Any],
    actor_entries: Sequence[Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    """构造 actor 补丁落地后的链状态（orbit 求解要用最终站位/facing）。"""
    actors = deepcopy(snapshot.get("actors") or {})
    for item in actor_entries:
        name = str(item.get("name") or "").strip()
        if not name or name not in actors:
            continue
        actor = actors[name]
        for key in ("x", "z", "facing"):
            if key not in item:
                continue
            number = _number(str(item.get(key)))
            if number is not None:
                actor[key] = number
    return actors


def _merge_orbit_patch(
    shot: Dict[str, Any],
    cam_patch: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """合并 shot 已有 orbit 意图与 camera.orbit 补丁（纯计算，不写回）。"""
    base = get_camera_orbit_anchor(shot.get("spatial_layout"))
    patch_orbit = cam_patch.get("orbit") if isinstance(cam_patch, dict) else None
    if not isinstance(patch_orbit, dict):
        return base
    name = str(patch_orbit.get("name") or (base or {}).get("name") or "").strip()
    orbit = parse_orbit_degrees(patch_orbit.get("orbit_degrees"))
    if not name or orbit is None:
        return base
    anchor: Dict[str, Any] = {"name": name, "orbit_degrees": orbit}
    for key in ("distance_m", "eye_height_m"):
        if key in patch_orbit and patch_orbit.get(key) is not None:
            number = _number(str(patch_orbit.get(key)))
            if number is not None:
                anchor[key] = number
        elif base and key in base:
            anchor[key] = base[key]
    return anchor


def _write_orbit_anchor(shot: Dict[str, Any], anchor: Dict[str, Any]) -> None:
    """orbit 补丁成功改写机位后，把新意图同步回 spatial_layout。"""
    spatial_layout = shot.setdefault("spatial_layout", {})
    if not isinstance(spatial_layout, dict):
        spatial_layout = {}
        shot["spatial_layout"] = spatial_layout
    camera_anchor = spatial_layout.setdefault("camera_anchor", {})
    if not isinstance(camera_anchor, dict):
        camera_anchor = {}
        spatial_layout["camera_anchor"] = camera_anchor
    relative = camera_anchor.setdefault("relative_to_character", {})
    if not isinstance(relative, dict):
        relative = {}
        camera_anchor["relative_to_character"] = relative
    relative["name"] = anchor["name"]
    relative["orbit_degrees"] = anchor["orbit_degrees"]
    for key in ("distance_m", "eye_height_m"):
        if key in anchor:
            relative[key] = anchor[key]


def _resolve_orbit_camera(
    code: str,
    anchor: Optional[Dict[str, Any]],
    actors: Dict[str, Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    if not isinstance(anchor, dict):
        return None
    camera = parse_three_code(code).get("camera")
    actor = actors.get(str(anchor.get("name") or "").strip())
    if not camera or not actor:
        return None
    return camera_from_orbit(
        camera,
        (float(actor["x"]), float(actor["z"])),
        float(actor.get("facing") or 0),
        anchor,
    )


def apply_review_response(
    parsed: Dict[str, Any],
    text: Any,
    seed_code: Any = None,
    seed_chain_codes: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """把坐标补丁写回副本。解析失败时返回原对象。

    seed_code：拆分段内播种（分解前完整链）；seed_chain_codes：合成重放
    链头列表（world_code + 段链，location_3d_space_design.md §8.2）。
    """
    patches = parse_review_response(text)
    if not patches or not isinstance(parsed, dict):
        return parsed
    cloned = deepcopy(parsed)
    shots = list(iter_code_shots(cloned))
    state = _empty_state()
    seeds = [str(s or "").strip() for s in (seed_chain_codes or [])]
    if not seeds:
        seed = str(seed_code or "").strip()
        seeds = [seed] if seed else []
    for seed in seeds:
        if seed:
            _replay(seed, state)
    by_index = {index: shot for index, shot in enumerate(shots)}
    shot_states: Dict[int, Dict[str, Any]] = {}
    for index, shot in enumerate(shots):
        code = str(shot.get("three_scene_code") or "")
        _replay(code, state)
        shot_states[index] = {
            "actors": deepcopy(state["actors"]),
            "props": deepcopy(state["props"]),
            "camera": deepcopy(state["camera"]),
        }
    changed = 0
    rejected: List[str] = []
    for patch in patches:
        try:
            index = int(patch.get("index"))
        except (TypeError, ValueError):
            continue
        shot = by_index.get(index)
        snapshot = shot_states.get(index)
        if shot is None or snapshot is None:
            continue
        code = str(shot.get("three_scene_code") or "")
        updated = code
        # 镜头嵌入人物校验（2026-11-28 板23 分镜3）：补丁不得把角色挪到镜头
        # 上、也不得把机位挪进角色身体——真机回看补丁把王小胖挪到镜头正前方
        # 0.21m（提示词明令「不是把他往镜头跟前挪」仍违反），人偶占满 3D 截图。
        # 违者只拒收该条坐标（fail-open），其余补丁照常落地。
        cam_patch = patch.get("camera")
        cam_patch = cam_patch if isinstance(cam_patch, dict) else None
        patch_eye = None
        if cam_patch is not None:
            eye = cam_patch.get("eye")
            if isinstance(eye, (list, tuple)) and len(eye) >= 3:
                try:
                    patch_eye = (float(eye[0]), float(eye[2]))
                except (TypeError, ValueError):
                    patch_eye = None
        if cam_patch is not None and patch_eye is not None:
            for name, actor in (snapshot["actors"] or {}).items():
                try:
                    dist = math.hypot(
                        float(actor["x"]) - patch_eye[0],
                        float(actor["z"]) - patch_eye[1],
                    )
                except (TypeError, ValueError, KeyError):
                    continue
                if dist < FRAMING_OTS_EMBEDDED_DIST:
                    rejected.append(
                        f"镜 {index} 机位补丁距 {name} 仅 {dist:.2f} 米（镜头嵌入人物）"
                    )
                    cam_patch = None
                    patch_eye = None
                    break
        effective_eye = patch_eye
        if effective_eye is None and snapshot.get("camera"):
            try:
                cam_eye = snapshot["camera"]["eye"]
                effective_eye = (float(cam_eye[0]), float(cam_eye[2]))
            except (TypeError, ValueError, KeyError, IndexError):
                effective_eye = None
        actor_entries: List[Dict[str, Any]] = []
        for actor in patch.get("actors") or []:
            if not isinstance(actor, dict):
                continue
            if effective_eye is not None and "x" in actor and "z" in actor:
                nx = nz = None
                try:
                    nx, nz = float(actor["x"]), float(actor["z"])
                except (TypeError, ValueError):
                    nx = nz = None
                if nx is not None and nz is not None:
                    dist = math.hypot(
                        nx - effective_eye[0], nz - effective_eye[1],
                    )
                    if dist < FRAMING_OTS_EMBEDDED_DIST:
                        rejected.append(
                            f"镜 {index} 角色 {actor.get('name')} 补丁位置"
                            f"距机位仅 {dist:.2f} 米（镜头嵌入人物）"
                        )
                        continue
            actor_entries.append(actor)
        for prop in patch.get("props") or []:
            if isinstance(prop, dict):
                updated = _apply_prop(updated, snapshot["props"], prop)
        for actor in actor_entries:
            updated = _apply_actor(updated, snapshot["actors"], actor)
        if cam_patch is None and isinstance(patch.get("camera"), dict):
            patch = {key: value for key, value in patch.items() if key != "camera"}
        updated = _apply_camera(updated, patch)
        # 结构化 orbit 是角色相对机位真源：先让 raw camera 补丁提供 target/fov，
        # 再按 actor 补丁后的最终站位/facing 重算 eye。patch 带 camera.orbit 且
        # 机位成功重写时，才把新意图同步回 spatial_layout。
        post_actors = _post_patch_actor_state(snapshot, actor_entries)
        orbit_anchor = _merge_orbit_patch(shot, cam_patch)
        next_camera = _resolve_orbit_camera(updated, orbit_anchor, post_actors)
        if next_camera is not None:
            updated = rewrite_set_camera(updated, next_camera)
            if isinstance(cam_patch, dict) and isinstance(cam_patch.get("orbit"), dict):
                _write_orbit_anchor(shot, orbit_anchor)
        if updated != code:
            shot["three_scene_code"] = updated
            changed += 1
    if rejected:
        logger.warning(
            "3D 空间回看补丁拒收 %d 条（镜头嵌入人物）：%s",
            len(rejected), "；".join(rejected),
        )
    if changed:
        logger.info("3D 空间回看改写 %d 镜", changed)
    return cloned


def verify_frame_coverage(
    parsed: Dict[str, Any],
    seed_code: Any = None,
    aspect: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """确定性复验：描述以【【】】写进画面的角色是否都被本镜机位框住。

    3D 回看补丁落地后调用（肇事者自修之后的验收）：返回仍有矛盾的镜
    [{"index", "shot_ref", "conflicts": [角色名]}]。剩余矛盾不在这里修——
    由描述方位校对兜底（描述对齐到 3D，见 llm/desc_side_reconciler.py）。
    两侧与校对器预筛共用同一个检测器 mentioned_frame_conflicts，落库
    不变量一致：描述声称在场的角色 ⊆ 3D 机位画面。aspect：画幅宽高比
    （'9:16' → 0.5625），与机位 fov 一起算横向出画判定；未传时只做
    相机后方判定（安全退化，与 build_space_digest 同口径）。
    """
    conflicts: List[Dict[str, Any]] = []
    state = _empty_state()
    seed = str(seed_code or "").strip()
    if seed:
        _replay(seed, state)
    for index, shot in enumerate(iter_code_shots(parsed)):
        code = str(shot.get("three_scene_code") or "")
        _replay(code, state)
        camera = state.get("camera")
        actors = state.get("actors") or {}
        if not camera or not actors:
            continue
        desc = "\n".join(
            str(shot.get(key) or "")
            for key in ("opening_frame_description", "scene_detail")
        ).strip()
        if not desc:
            continue
        actors_map = {
            name: (float(actor["x"]), float(actor["z"]))
            for name, actor in actors.items()
        }
        props_map = {
            prop_id: (float(prop["x"]), float(prop["z"]))
            for prop_id, prop in (state.get("props") or {}).items()
        }
        tan_h = tan_h_from(camera.get("fov"), aspect) if aspect else None
        directive = build_composition_directive(
            camera, actors_map, props_map, tan_h=tan_h,
        )
        names = mentioned_frame_conflicts(desc, directive)
        if names:
            conflicts.append({
                "index": index,
                "shot_ref": str(
                    shot.get("shot_id") or shot.get("shot_number") or index
                ),
                "conflicts": names,
            })
    return conflicts


def should_schedule_space_review(parsed: Dict[str, Any], segment_context: Dict[str, Any]) -> bool:
    if not isinstance(segment_context, dict):
        return False
    # 判定同源（three_code_gate 三态）：仅 REQUESTED 才排回看。此前只看
    # enable_three_scene_code，许可证失效/资产缺失/异步 3D 接管时仍会为一个
    # 必然不存在的字段排一次回看。
    if three_code_gate(segment_context) != ThreeCodeGateConstants.REQUESTED:
        return False
    return bool(build_space_digest(
        parsed,
        segment_context.get("previous_three_scene_code"),
    ).strip())


def is_space_review_pending(errors: Any) -> bool:
    if not isinstance(errors, list):
        return False
    return any(
        isinstance(error, dict) and (
            error.get("code") == SPACE_REVIEW_PENDING_CODE or error.get("_space_review")
        )
        for error in errors
    )


def is_space_review_done(errors: Any) -> bool:
    if not isinstance(errors, list):
        return False
    return any(
        isinstance(error, dict) and (
            error.get("code") == SPACE_REVIEW_DONE_CODE or error.get("_space_review_done")
        )
        for error in errors
    )


def mark_space_review_done(errors: Any) -> List[Dict[str, Any]]:
    """把 space_review_pending 标记改写为 space_review_done（其余诊断保留）。

    回看补丁（含 fail-open 保留的第一稿）落库后立即调用：恢复时凭 done 标记
    直接从已补丁 parsed 继续描述校对/校验/QC，不再首稿 parse 或重复付费回看。
    非 pending 的既有条目（如 segment_interrupted 的 _stale_recovery_count）
    原样保留，避免打断 stale 回收计数。
    """
    kept = [
        error for error in (errors or [])
        if isinstance(error, dict) and not (
            error.get("code") == SPACE_REVIEW_PENDING_CODE or error.get("_space_review")
        )
    ]
    kept.append({
        "code": SPACE_REVIEW_DONE_CODE,
        "severity": "info",
        "message": "3D 空间回看补丁已落库，继续描述校对与质检",
        "_space_review_done": 1,
        "_qc_round": 0,
        "_call_failure_count": 0,
        "_character_hard_round": 0,
    })
    return kept
