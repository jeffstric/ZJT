"""同一场景的空镜底图宫格文案。

从已保存的 three_scene_code 量出墙、门、窗和固定陈设在画面的哪一侧，
以及走廊长边是顺着视线还是横过画面。不写角色，不写手里的道具，
不写「右前 / 右后」这类方位词。场景照片只在宫格外锁材质，不决定机位。
"""
import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from services.storyboard_spatial.three_code import NUM_RE, normalize_three_scene_code
from .three_collision import _find_call_span, _split_top_level_args
from .three_composition import _vertical_name, screen_side
from services.storyboard_spatial.three_framing import parse_three_code
from .three_framing_repair import _camera_basis

_STAGE_RE = re.compile(
    r"(?<![A-Za-z0-9_$])makeStage\(\s*['\"]([^'\"]+)['\"]\s*,",
)
_PROP_RE = re.compile(
    r"(?<![A-Za-z0-9_$])(makeProp|moveProp)\(\s*['\"]([^'\"]+)['\"]\s*,",
)
_OPT_NUM_RE = re.compile(
    r"(?P<key>h|y)\s*:\s*(?P<num>[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)"
)
_OPT_ID_RE = re.compile(r"id\s*:\s*['\"]([^'\"]+)['\"]")
_HOLD_RE = re.compile(r"hold\s*:")

_CELL_PLACES = ("左上", "右上", "左下", "右下")
_BEHIND_DEPTH = 0.4

_PLATE_MATERIAL_LOCK = (
    "这条走廊的材质参考。只锁定石墙纹理、地面石材、湿度和灯光颜色。"
    "不要照抄这张图的机位，不要照抄走廊朝哪一头，也不要照抄门在画面的哪一侧。"
)

PLATE_REFERENCE_ROLE = (
    _PLATE_MATERIAL_LOCK
    + "四格是四个不同机位的空镜，视觉连续只指石材和灯光"
)

PLATE_SINGLE_REFERENCE_ROLE = (
    _PLATE_MATERIAL_LOCK
    + "这一张是另一个机位的空镜，不要画成参考图的同一视角。"
)

PLATE_GRID_APPLICATION_RULE = (
    "一张 2×2 宫格，四格是同一条走廊的四个空镜。"
    "参考图只锁定石材和灯光。每一格的墙在画面哪一侧、走廊朝哪边延伸，"
    "只按该格自己的文字，不要四格画成同一张照片。"
    "格内不要人，不要人台，不要文字，不要编号。"
)

PLATE_PLACEHOLDER_CELL = (
    "这一格是纯黑空位。不要画走廊，不要画墙，不要画门窗，不要画人物。"
    "不要把这一格的黑色画进其他格。"
)

PLATE_PADDED_GRID_RULE = (
    "空出来的格子只涂纯黑，不要画成走廊，也不要影响有内容的格子的机位。"
)


def scene_plate_url(prompt_json: Any) -> str:
    """读取已存的空镜底图地址。没有则返回空串。"""
    if not isinstance(prompt_json, dict):
        return ""
    raw = prompt_json.get("scene_background_plate")
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, dict):
        return str(raw.get("url") or "").strip()
    return ""


def drop_location_reference_items(items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """去掉场景库照片。角色图和道具图保留。"""
    kept = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "场景" or item.get("source_type") == "location":
            continue
        kept.append(item)
    return kept


def upload_relative_url(path_or_url: Any) -> str:
    """把本站图片收成 /upload/... ，便于换主机后仍能打开。"""
    text = str(path_or_url or "").strip().replace("\\", "/")
    marker = "/upload/"
    index = text.find(marker)
    if index >= 0:
        return text[index:]
    if text.startswith("upload/"):
        return "/" + text
    return text


def describe_plate_cell(
    code: Any,
    prior_codes: Optional[Sequence[Any]] = None,
    *,
    cell_index: int = 0,
    in_grid: bool = True,
) -> Optional[str]:
    """本镜空镜文案。没有 setCamera 时返回 None。"""
    camera = parse_three_code(code or "")["camera"]
    if not camera:
        return None
    chain = [item for item in (prior_codes or [])]
    chain.append(code or "")
    stages, props = replay_plate_state(chain)
    eye = tuple(float(value) for value in camera["eye"])
    target = tuple(float(value) for value in camera["target"])
    basis = _camera_basis(eye, target)
    if basis is None:
        return None

    place = _CELL_PLACES[cell_index] if 0 <= cell_index < len(_CELL_PLACES) else f"第{cell_index + 1}格"
    shot_dist = math.dist(eye, target)
    if in_grid:
        opening = f"这是 2×2 宫格的{place}格，同一条走廊的空镜底图。"
    else:
        opening = "这一张是这条走廊的空镜底图。"
    lines = [
        opening,
        "不要人物，不要蓝色人台，不要手，不要脸。手里拿着的东西不要画。",
        f"机位距焦点约 {shot_dist:.1f} 米、{_vertical_name(eye[1])}。",
        _corridor_line(stages, eye, target),
    ]
    ground, others = _split_ground(stages)
    if ground is not None:
        lines.append(f"「{ground['name']}」铺在画面下方。")
    visible = []
    hidden = []
    for stage in others:
        placement = _stage_placement(stage, basis, eye)
        if placement["behind"]:
            hidden.append(f"「{stage['name']}」在机位背后，这一格不要画它。")
        else:
            visible.append(placement)
    visible.sort(key=lambda item: item["depth"])
    nearest_wall = _nearest_wall_name(visible)
    for placement in visible:
        lines.append(_visible_stage_line(placement, nearest_wall))
    lines.extend(hidden)
    for prop in props:
        if prop.get("held"):
            continue
        point = (float(prop["x"]), float(prop.get("y") or 0.3), float(prop["z"]))
        depth = _depth(basis, eye, point)
        side = screen_side(basis, eye, (point[0], point[2]))
        if depth <= _BEHIND_DEPTH or not side:
            lines.append(f"「{prop['name']}」在机位背后，不要画。")
            continue
        lines.append(f"「{prop['name']}」在{side}，留在地面或墙边，不要拿在手里。")
    lines.append(
        "墙面石材、地面和灯光颜色跟参考图。"
        "不要照抄参考图的机位，也不要照抄参考图里走廊朝哪一头。"
    )
    return "\n".join(lines)


def build_plate_cell_prompts(codes: Sequence[Any]) -> List[str]:
    """按镜序生成空镜文案。某一镜没有机位时抛出 ValueError。"""
    prompts = []
    for index, code in enumerate(codes or []):
        text = describe_plate_cell(code, codes[:index], cell_index=index)
        if not text:
            raise ValueError(f"第 {index + 1} 格没有可用的 setCamera")
        prompts.append(text)
    return prompts


def replay_plate_state(codes: Sequence[Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """重放体块和固定陈设。startScene 清空。手里的道具标记为 held。"""
    stages: Dict[str, Dict[str, Any]] = {}
    props: List[Dict[str, Any]] = []
    for code in codes or []:
        text = normalize_three_scene_code(code)
        if not text:
            continue
        if "startScene(" in text:
            stages.clear()
            props.clear()
        for stage in _parse_stages(text):
            stages[stage["name"]] = stage
        for prop in _parse_props(text):
            _upsert_prop(props, prop)
    return list(stages.values()), props


def _parse_stages(text: str) -> List[Dict[str, Any]]:
    stages = []
    for match in _STAGE_RE.finditer(text):
        span = _find_call_span(text, match.end())
        if span is None:
            continue
        args = _split_top_level_args(text[span[0]:span[1]])
        numbers = []
        options = ""
        for arg in args:
            if "{" in arg:
                options = arg
                break
            found = NUM_RE.fullmatch(arg.strip())
            if not found:
                break
            numbers.append(float(found.group(0)))
        if len(numbers) < 4:
            continue
        opts = _option_numbers(options)
        stages.append({
            "name": (match.group(1) or "").strip(),
            "width": numbers[0],
            "depth": numbers[1],
            "x": numbers[2],
            "z": numbers[3],
            "height": opts.get("h", 1.0),
            "y": opts.get("y", 0.0),
        })
    return stages


def _parse_props(text: str) -> List[Dict[str, Any]]:
    props = []
    for match in _PROP_RE.finditer(text):
        span = _find_call_span(text, match.end())
        if span is None:
            continue
        args = _split_top_level_args(text[span[0]:span[1]])
        numbers = []
        options = ""
        for arg in args:
            if "{" in arg:
                options = arg
                break
            found = NUM_RE.fullmatch(arg.strip())
            if not found:
                break
            numbers.append(float(found.group(0)))
        if len(numbers) < 2:
            continue
        opts = _option_numbers(options)
        ident = _OPT_ID_RE.search(options)
        props.append({
            "name": (match.group(2) or "").strip(),
            "id": ident.group(1).strip() if ident else "",
            "x": numbers[0],
            "z": numbers[1],
            "y": opts.get("y"),
            "held": bool(_HOLD_RE.search(options)),
        })
    return props


def _upsert_prop(props: List[Dict[str, Any]], call: Dict[str, Any]) -> None:
    found = None
    for item in props:
        if call["id"] and item.get("id") == call["id"]:
            found = item
            break
        if item.get("name") == call["name"] or item.get("id") == call["name"]:
            found = item
            break
    if found is None:
        props.append({
            "name": call["name"],
            "id": call["id"],
            "x": call["x"],
            "z": call["z"],
            "y": 0.3 if call["y"] is None else call["y"],
            "held": call["held"],
        })
        return
    found["x"] = call["x"]
    found["z"] = call["z"]
    if call["y"] is not None:
        found["y"] = call["y"]
    found["held"] = call["held"]
    if call["id"]:
        found["id"] = call["id"]
    if call["name"] and call["name"] != call["id"]:
        found["name"] = call["name"]


def _option_numbers(options: str) -> Dict[str, float]:
    found = {}
    for match in _OPT_NUM_RE.finditer(options or ""):
        found[match.group("key")] = float(match.group("num"))
    return found


def _split_ground(
    stages: Sequence[Dict[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    ground = None
    best_area = 0.0
    for stage in stages:
        if float(stage["height"]) > 0.3:
            continue
        area = abs(float(stage["width"]) * float(stage["depth"]))
        if area > best_area:
            ground = stage
            best_area = area
    others = [stage for stage in stages if stage is not ground]
    return ground, others


def _corridor_line(
    stages: Sequence[Dict[str, Any]],
    eye: Tuple[float, float, float],
    target: Tuple[float, float, float],
) -> str:
    slab = None
    best_span = 0.0
    for stage in stages:
        span = max(abs(float(stage["width"])), abs(float(stage["depth"])))
        if span > best_span:
            slab = stage
            best_span = span
    if slab is None:
        return "按本格文字摆走廊，不要照抄参考图的朝向。"
    long_x = 1.0 if abs(float(slab["width"])) >= abs(float(slab["depth"])) else 0.0
    long_z = 0.0 if long_x else 1.0
    forward_x = target[0] - eye[0]
    forward_z = target[2] - eye[2]
    length = math.hypot(forward_x, forward_z)
    if length < 1e-6:
        return "按本格文字摆走廊，不要照抄参考图的朝向。"
    alignment = abs((forward_x / length) * long_x + (forward_z / length) * long_z)
    if alignment >= 0.7:
        return "走廊的长边顺着视线，向画面深处延伸。"
    if alignment <= 0.4:
        return "走廊的长边横过画面。"
    return "走廊的长边斜着穿过画面。"


def _stage_samples(stage: Dict[str, Any]) -> List[Tuple[float, float, float]]:
    """沿长边取点。近处那一段决定它在画面的哪一侧，不能只用最远的角。"""
    x = float(stage["x"])
    z = float(stage["z"])
    width = abs(float(stage["width"]))
    depth = abs(float(stage["depth"]))
    y = float(stage["y"]) + abs(float(stage["height"])) / 2.0
    count = 7
    points = []
    for index in range(count):
        offset = -0.5 + index / (count - 1)
        if depth >= width:
            points.append((x, y, z + offset * depth))
        else:
            points.append((x + offset * width, y, z))
    return points


def _depth(basis, eye, point) -> float:
    z_axis = basis[2]
    dx = point[0] - eye[0]
    dy = point[1] - eye[1]
    dz = point[2] - eye[2]
    return -(dx * z_axis[0] + dy * z_axis[1] + dz * z_axis[2])


def _lateral(basis, eye, point) -> float:
    x_axis = basis[0]
    return (point[0] - eye[0]) * x_axis[0] + (point[2] - eye[2]) * x_axis[2]


def _stage_placement(stage: Dict[str, Any], basis, eye) -> Dict[str, Any]:
    samples = _stage_samples(stage)
    front = [point for point in samples if _depth(basis, eye, point) > _BEHIND_DEPTH]
    if not front:
        return {"name": stage["name"], "behind": True, "depth": 0.0, "side": "", "spans": False, "wall": False}
    depths = [_depth(basis, eye, point) for point in front]
    nearest = min(range(len(front)), key=lambda index: depths[index])
    near_depth = depths[nearest]
    near_points = [
        point for point, depth in zip(front, depths) if depth <= near_depth + 4.0
    ]
    laterals = [_lateral(basis, eye, point) for point in near_points]
    spans = min(laterals) < -0.6 and max(laterals) > 0.6
    near = front[nearest]
    side = "" if spans else (screen_side(basis, eye, (near[0], near[2])) or "")
    thin = min(abs(float(stage["width"])), abs(float(stage["depth"]))) <= 1.0
    wall = thin and float(stage["height"]) >= 2.0
    return {
        "name": stage["name"],
        "behind": False,
        "depth": min(depths),
        "side": side,
        "spans": spans,
        "wall": wall,
    }


def _nearest_wall_name(visible: Sequence[Dict[str, Any]]) -> str:
    walls = [item for item in visible if item.get("wall") and not item.get("spans")]
    if not walls:
        return ""
    return min(walls, key=lambda item: item["depth"])["name"]


def _visible_stage_line(placement: Dict[str, Any], nearest_wall: str) -> str:
    name = placement["name"]
    if placement["spans"]:
        return f"「{name}」横在画面里，左右都占到。"
    side = placement["side"] or "画面里"
    if name == nearest_wall:
        return f"近处的「{name}」在{side}。"
    return f"「{name}」在{side}。"
