# -*- coding: utf-8 -*-
"""GLB 场景布局读取：把场景 GLB 解析成「一件物体一个盒」的物体清单（纯标准库）。

GLB 唯一权威（spatial_3d_preview_design.md §30）：绑定 glb_url 的场景，房间和
陈设都在 GLB 里，旧体块世界代码（makeStage）不再可用——【机位朝向与背景】段
对这类场景算不出任何入画事实。本模块给「本镜入画清单」
（services/storyboard_spatial/frame_list.py）提供与 3D 机位截图同源的物体盒。
不用 location.spatial_json：它和 GLB 是两次保存的结果，2026-12-19 核对 14 个
场景里有 5 个对不上（有的物件只在一边），而截图是按 GLB 渲的。

- parse_glb_boxes(data)：GLB 二进制 → 物体盒。字段与 three_code.parse_stage_blocks
  同形（name / min_x / max_x / min_z / max_z / y / h / w / d），另附 kind（分类）
  与 label（成文名）。3D 编辑器导出的 GLB 是「一个无名根节点 → 每件物体一个
  具名节点 → 若干 mesh_N 子网格」：包围盒按 mesh 的 POSITION accessor min/max
  × 累乘节点变换求出，再并到所属的具名节点上。
- classify_box：关键词 + 尺寸 → shell / fixture / door / pillar / window / sign /
  rail / major / minor。
- display_label：去掉序号与 _copy 后缀；名字里的「左侧/右侧」是编辑器里按场景
  照片视角起的相对方位，直接写进提示词会和画面左右打架（「左侧厨台在画面
  右侧」），按 GLB 世界坐标换成罗盘方位。
- load_glb_boxes / load_location_glb_boxes：按 glb_url 读文件并缓存；未绑定、
  文件缺失、解析失败一律返回 None（fail-open，调用方保持老行为）。

坐标：GLB 世界坐标，Y 向上，单位米；罗盘口径 0=北=-Z、90=东=+X（compass.py）。
"""
from __future__ import annotations

import json
import logging
import math
import re
import struct
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse

from config.constant import SpatialPromptConstants
from services.storyboard_spatial.env_glbs import env_glb_from_row, normalize_env_glb_url
from utils.project_path import get_project_path, get_upload_dir

logger = logging.getLogger(__name__)

GLB_MAGIC = 0x46546C67          # 'glTF'
CHUNK_JSON = 0x4E4F534A         # 'JSON'

KIND_SHELL = "shell"            # 地板、墙、顶、台阶：任何机位都踩在它上面或被它围着，不进清单
KIND_DOOR = "door"
KIND_PILLAR = "pillar"
KIND_WINDOW = "window"
KIND_SIGN = "sign"
KIND_RAIL = "rail"
KIND_MAJOR = "major"            # 大件家具
KIND_MINOR = "minor"
KIND_FIXTURE = "fixture"        # 吊挂在天花板上的灯具、风扇：平视机位拍不到，不进清单

# 编辑器导出器给子网格起的默认名（mesh_5、mesh_5_1…）和空节点：不算「一件物体」
_GENERIC_NAME_RE = re.compile(
    r"^(?:mesh|object|group|node|scene|auxscene|root|empty|model)?[_\s]*\d*(?:_\d+)*$", re.I,
)
# 名字末尾的序号 / 复制件后缀：门_左侧4、塑料矮凳_1、窗_5_8、前侧烧焦木柱_copy
_SUFFIX_RE = re.compile(r"[_\s]*(?:copy[_\s]*)?\d+[_\s]*$|[_\s]*copy[_\s]*$", re.I)
# 相对方位词：左 = 面向场景照片时的左手边（编辑器按照片建模，照片深处 = 北）。
# 第二条管「通风窗_左」这种只带一个字的。
_SIDE_WORD_RE = re.compile(r"(左侧|右侧|左边|右边|左方|右方|左墙|右墙)")
_SIDE_BARE_RE = re.compile(r"[_\s](左|右)$")
_DEFAULT_SIDE = {"左": "西", "右": "东"}

# 分类关键词。先判具体物件再判围护结构：「墙面置物架」「左墙木格窗」「墙角旧铁桶」
# 都带「墙」字，但不是墙。
_FIXTURE_RE = re.compile(r"吊灯|吊扇|吸顶灯|灯槽")
_DOOR_RE = re.compile(r"门")
_PILLAR_RE = re.compile(r"柱")
_WINDOW_RE = re.compile(r"窗")
_SIGN_RE = re.compile(r"牌|匾")
_RAIL_RE = re.compile(r"栏杆|栅栏|围栏|护栏|篱")
# 围护结构：地板、墙、顶、台基、台阶、梁。「茅草棚顶」「店铺入口台阶」「主位台基」
# 这类词不在名字开头，所以除了「墙」都不锚定；「墙」必须锚定在开头或结尾。
_SHELL_WALL_RE = re.compile(r"^墙(?!面|角)|墙$")
_SHELL_FLAT_RE = re.compile(
    r"台基|台阶|踏步|踏跺|月台|台明|楼梯|积水层|地基|棚顶|屋顶|天花板|吊顶|房顶|顶棚|天台"
    r"|地板|地面|地砖|地台"
)
_SHELL_OTHER_RE = re.compile(r"梁")
_SHELL_RE = re.compile("|".join(part.pattern for part in (_SHELL_WALL_RE, _SHELL_FLAT_RE, _SHELL_OTHER_RE)))
_FLOOR_RE = re.compile(r"地板|地面|地砖|地台")
ROLE_WALL, ROLE_FLOOR, ROLE_NONE = "wall", "floor", "none"


# ============================ 解析 ============================
def _node_matrix(node: Dict[str, Any]) -> List[List[float]]:
    """节点局部变换 → 4×4 矩阵（行主序）。matrix 是 glTF 的列主序 16 元素；缺省按 TRS 合成。"""
    matrix = node.get("matrix")
    if isinstance(matrix, list) and len(matrix) == 16:
        m = [float(v) for v in matrix]
        return [
            [m[0], m[4], m[8], m[12]],
            [m[1], m[5], m[9], m[13]],
            [m[2], m[6], m[10], m[14]],
            [m[3], m[7], m[11], m[15]],
        ]
    tx, ty, tz = (float(v) for v in (node.get("translation") or (0.0, 0.0, 0.0)))
    sx, sy, sz = (float(v) for v in (node.get("scale") or (1.0, 1.0, 1.0)))
    qx, qy, qz, qw = (float(v) for v in (node.get("rotation") or (0.0, 0.0, 0.0, 1.0)))
    rot = [
        [1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy - qz * qw), 2 * (qx * qz + qy * qw)],
        [2 * (qx * qy + qz * qw), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz - qx * qw)],
        [2 * (qx * qz - qy * qw), 2 * (qy * qz + qx * qw), 1 - 2 * (qx * qx + qy * qy)],
    ]
    return [
        [rot[0][0] * sx, rot[0][1] * sy, rot[0][2] * sz, tx],
        [rot[1][0] * sx, rot[1][1] * sy, rot[1][2] * sz, ty],
        [rot[2][0] * sx, rot[2][1] * sy, rot[2][2] * sz, tz],
        [0.0, 0.0, 0.0, 1.0],
    ]


def _mat_mul(a: List[List[float]], b: List[List[float]]) -> List[List[float]]:
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def _mat_apply(m: List[List[float]], point: Tuple[float, float, float]) -> Tuple[float, float, float]:
    x, y, z = point
    return (
        m[0][0] * x + m[0][1] * y + m[0][2] * z + m[0][3],
        m[1][0] * x + m[1][1] * y + m[1][2] * z + m[1][3],
        m[2][0] * x + m[2][1] * y + m[2][2] * z + m[2][3],
    )


def _node_name(node: Dict[str, Any]) -> str:
    extras = node.get("extras")
    extras_name = extras.get("name") if isinstance(extras, dict) else None
    return str(node.get("name") or extras_name or "").strip()


def _mesh_local_bounds(
    mesh: Dict[str, Any],
    accessors: List[Any],
) -> Optional[Tuple[List[float], List[float]]]:
    """一个 mesh 的本地包围盒：各 primitive 的 POSITION accessor min/max 取并集。缺 min/max 的 primitive 跳过。"""
    low, high = [math.inf] * 3, [-math.inf] * 3
    found = False
    for primitive in (mesh.get("primitives") or []):
        if not isinstance(primitive, dict):
            continue
        index = (primitive.get("attributes") or {}).get("POSITION")
        accessor = accessors[index] if isinstance(index, int) and 0 <= index < len(accessors) else None
        if not isinstance(accessor, dict):
            continue
        acc_min, acc_max = accessor.get("min"), accessor.get("max")
        if not (isinstance(acc_min, list) and isinstance(acc_max, list) and len(acc_min) >= 3 and len(acc_max) >= 3):
            continue
        try:
            for axis in range(3):
                low[axis] = min(low[axis], float(acc_min[axis]))
                high[axis] = max(high[axis], float(acc_max[axis]))
        except (TypeError, ValueError):
            continue
        found = True
    return (low, high) if found else None


def parse_glb_boxes(data: bytes) -> List[Dict[str, Any]]:
    """GLB 二进制 → 物体盒列表（世界坐标，Y 向上，米）。不是 GLB / 结构损坏抛 ValueError。"""
    if len(data) < 20:
        raise ValueError("GLB 文件过短")
    magic, _version, _length = struct.unpack_from("<III", data, 0)
    if magic != GLB_MAGIC:
        raise ValueError("不是 GLB 文件")
    offset, doc = 12, None
    while offset + 8 <= len(data):
        chunk_len, chunk_type = struct.unpack_from("<II", data, offset)
        offset += 8
        if chunk_type == CHUNK_JSON:
            doc = json.loads(data[offset:offset + chunk_len].decode("utf-8"))
            break
        offset += chunk_len
    if not isinstance(doc, dict):
        raise ValueError("GLB 缺少 JSON 块")

    # children / scene 用下标引用节点，所以不能过滤非 dict 的节点（会让下标错位），遍历时再跳过
    nodes_raw = doc.get("nodes") or []
    accessors = doc.get("accessors") or []
    meshes = doc.get("meshes") or []
    if not nodes_raw:
        return []

    roots: List[int] = []
    scenes = doc.get("scenes") or []
    if scenes:
        scene_index = doc.get("scene", 0)
        scene = scenes[scene_index] if isinstance(scene_index, int) and 0 <= scene_index < len(scenes) else scenes[0]
        roots = [i for i in ((scene or {}).get("nodes") or []) if isinstance(i, int) and 0 <= i < len(nodes_raw)]
    if not roots:
        child_set = set()
        for node in nodes_raw:
            if isinstance(node, dict):
                child_set.update(c for c in (node.get("children") or []) if isinstance(c, int))
        roots = [i for i in range(len(nodes_raw)) if i not in child_set]

    identity = [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]
    owners: Dict[int, Dict[str, Any]] = {}        # 具名节点下标 → {name, low, high}
    visited = set()
    stack: List[Tuple[int, List[List[float]], Optional[int]]] = [(index, identity, None) for index in roots]
    while stack:
        index, world, owner = stack.pop()
        if index in visited:
            continue
        visited.add(index)
        node = nodes_raw[index]
        if not isinstance(node, dict):
            continue
        try:
            world = _mat_mul(world, _node_matrix(node))
        except (TypeError, ValueError):
            continue
        name = _node_name(node)
        if name and not _GENERIC_NAME_RE.match(name):
            owner = index
            owners.setdefault(index, {"name": name, "low": None, "high": None})
        if owner is not None and "mesh" in node:
            mesh_index = node["mesh"]
            bounds = None
            if isinstance(mesh_index, int) and 0 <= mesh_index < len(meshes) and isinstance(meshes[mesh_index], dict):
                try:
                    bounds = _mesh_local_bounds(meshes[mesh_index], accessors)
                except (TypeError, ValueError, IndexError, KeyError):
                    bounds = None
            if bounds:
                low, high = bounds
                entry = owners[owner]
                for corner_x in (low[0], high[0]):
                    for corner_y in (low[1], high[1]):
                        for corner_z in (low[2], high[2]):
                            point = _mat_apply(world, (corner_x, corner_y, corner_z))
                            if entry["low"] is None:
                                entry["low"], entry["high"] = list(point), list(point)
                            else:
                                for axis in range(3):
                                    entry["low"][axis] = min(entry["low"][axis], point[axis])
                                    entry["high"][axis] = max(entry["high"][axis], point[axis])
        for child in (node.get("children") or []):
            if isinstance(child, int) and 0 <= child < len(nodes_raw):
                stack.append((child, world, owner))

    boxes: List[Dict[str, Any]] = []
    for index in sorted(owners):                   # 节点顺序 = 编辑器里的物件顺序
        entry = owners[index]
        low, high = entry["low"], entry["high"]
        if low is None or not all(math.isfinite(v) for v in low + high):
            continue
        min_x, max_x = min(low[0], high[0]), max(low[0], high[0])
        min_y, max_y = min(low[1], high[1]), max(low[1], high[1])
        min_z, max_z = min(low[2], high[2]), max(low[2], high[2])
        w, d, h = max_x - min_x, max_z - min_z, max_y - min_y
        if w <= 1e-6 and d <= 1e-6 and h <= 1e-6:
            continue
        boxes.append({
            "name": entry["name"], "label": entry["name"], "kind": "",
            "min_x": min_x, "max_x": max_x, "min_z": min_z, "max_z": max_z,
            "y": min_y, "h": h, "w": w, "d": d,
            "cx": (min_x + max_x) / 2.0, "cz": (min_z + max_z) / 2.0,
        })
    origin_x = _room_origin_x(boxes)
    for box in boxes:
        box["kind"] = classify_box(box["name"], box["w"], box["d"], box["h"])
        box["label"] = display_label(box["name"], box["cx"], origin_x)
    return boxes


def _room_origin_x(boxes: List[Dict[str, Any]]) -> float:
    """房间中轴的 X（判「东西」的基准）：优先取地板的对称轴，没有地板取全部物体的中线。"""
    floors = [
        box for box in boxes
        if _SHELL_RE.search(box["name"]) and _FLOOR_RE.search(box["name"])
    ]
    pool = floors or boxes
    if not pool:
        return 0.0
    return (min(box["min_x"] for box in pool) + max(box["max_x"] for box in pool)) / 2.0


# ============================ 分类与成文名 ============================
def classify_box(name: str, w: float, d: float, h: float) -> str:
    """物体分类：名字关键词优先，其余按包围盒水平最长边分大件 / 小件。"""
    text = str(name or "")
    if _FIXTURE_RE.search(text):
        return KIND_FIXTURE
    if _DOOR_RE.search(text):
        return KIND_DOOR
    if _PILLAR_RE.search(text):
        return KIND_PILLAR
    if _WINDOW_RE.search(text):
        return KIND_WINDOW
    if _SIGN_RE.search(text):
        return KIND_SIGN
    if _RAIL_RE.search(text):
        return KIND_RAIL
    if _SHELL_RE.search(text):
        return KIND_SHELL
    if max(float(w), float(d)) >= SpatialPromptConstants.SPATIAL_FRAME_LIST_MAJOR_MIN_M:
        return KIND_MAJOR
    return KIND_MINOR


def shell_role(name: str, w: float, d: float, h: float) -> str:
    """围护结构在俯视平面图里的角色（plan_figure.py 用）：

    wall = 墙（又薄又长，或者名字就是墙）；floor = 地板、台基一类的面；none = 梁、
    顶这类从上往下画不出意义的，平面图里不画。
    """
    text = str(name or "")
    thin_long = min(float(w), float(d)) <= 0.6 and max(float(w), float(d)) >= 1.2
    if _SHELL_WALL_RE.search(text) or thin_long:
        return ROLE_WALL
    if _SHELL_FLAT_RE.search(text):
        return ROLE_FLOOR
    return ROLE_NONE


def display_label(name: str, center_x: Optional[float] = None, origin_x: float = 0.0) -> str:
    """成文名：去序号 / _copy 后缀；「左侧/右侧」（含「通风窗_左」这种只带一个字的）
    按世界坐标换成「西侧/东侧」。

    物体中心离房间中轴足够远（SPATIAL_FRAME_LIST_SIDE_MIN_X_M）时按坐标判东西，
    否则按编辑器约定（左 = 西）。例：左侧肃静牌 → 西侧肃静牌；门_左侧4 → 西侧门。
    """
    text = str(name or "").strip()
    while True:
        stripped = _SUFFIX_RE.sub("", text)
        if stripped == text or not stripped:
            break
        text = stripped
    match = _SIDE_WORD_RE.search(text) or _SIDE_BARE_RE.search(text)
    if not match:
        return text
    word = match.group(1)
    compass = _DEFAULT_SIDE[word[0]]
    if center_x is not None and abs(float(center_x) - origin_x) >= SpatialPromptConstants.SPATIAL_FRAME_LIST_SIDE_MIN_X_M:
        compass = "东" if float(center_x) > origin_x else "西"
    head = text[:match.start()].strip("_ ")
    tail = text[match.end():].strip("_ ")
    return "{}{}{}{}".format(compass, "墙" if word.endswith("墙") else "侧", head, tail)


# ============================ 读取与缓存 ============================
# {本地路径: ((mtime_ns, size), 物体盒元组或 None)}；None = 该版本文件解析失败，不必反复重读
_glb_box_cache: Dict[str, Tuple[Tuple[int, int], Optional[Tuple[Dict[str, Any], ...]]]] = {}
_glb_box_cache_lock = threading.Lock()


def _split_glb_url_prefix(path: str) -> Optional[Tuple[bool, str]]:
    """站内路径前缀 → (是否 /assets/scenes 形态, 去掉前缀后的相对路径)；不认识的形态 None。"""
    for prefix in SpatialPromptConstants.GLB_UPLOAD_URL_PREFIXES:
        if path.startswith(prefix):
            return False, path[len(prefix):]
    for prefix in SpatialPromptConstants.GLB_ASSET_URL_PREFIXES:
        if path.startswith(prefix):
            return True, path[len(prefix):]
    return None


def _glb_local_path(glb_url: Any) -> Optional[Path]:
    """站内 glb_url → 本地路径。非法、越出对应根目录、后缀不对 → None。

    两类站内地址（防穿越规则与 vl_gateway.resolve_upload_path 同一套）：
    - /upload/…        → upload 根（3D 编辑器导出的随机名 GLB）；
    - /assets/scenes/… → 项目内 web/assets/scenes（随仓库分发的现成房间，
      前端 ENV_GLB_REGISTRY 与 MCP 绑定入口用的就是这个形态）。
    其余前缀一律 None：读不到物体盒只让本镜不带清单，不报错。
    """
    raw = str(glb_url or "").strip()
    parsed = urlparse(raw)
    path = unquote(parsed.path if parsed.scheme else raw)
    if "\\" in path:
        return None
    split = _split_glb_url_prefix(path)
    if split is None:
        return None
    is_asset, relative = split
    parts = [part for part in relative.split("/") if part]
    if not parts or any(part in (".", "..") for part in parts):
        return None
    try:
        root = Path(
            get_project_path(SpatialPromptConstants.GLB_ASSET_DIR) if is_asset else get_upload_dir()
        ).resolve()
        local = root.joinpath(*parts).resolve(strict=False)
        local.relative_to(root)
    except (OSError, RuntimeError, ValueError):
        return None
    if local.suffix.lower() != ".glb":
        return None
    return local


def load_glb_boxes(glb_url: Any) -> Optional[List[Dict[str, Any]]]:
    """按 glb_url 取物体盒（进程内缓存，文件变了自动失效）。

    取不到返回 None；任何异常都吞掉只告警——它在构图指令的 try 块里被调用，
    绝不能让「读不到 GLB」连带丢掉整条构图指令。
    """
    try:
        return _load_glb_boxes(glb_url)
    except Exception:
        logger.warning("glb-layout: 读取场景 GLB 失败，本镜不带入画清单", exc_info=True)
        return None


def _load_glb_boxes(glb_url: Any) -> Optional[List[Dict[str, Any]]]:
    local = _glb_local_path(glb_url)
    if local is None:
        return None
    key = str(local)
    try:
        stat = local.stat()
    except OSError:
        return None
    signature = (stat.st_mtime_ns, stat.st_size)
    with _glb_box_cache_lock:
        cached = _glb_box_cache.get(key)
    if cached is not None and cached[0] == signature:
        # 每次给逐件拷贝：调用方改了字段不能连带改坏缓存
        return [dict(box) for box in cached[1]] if cached[1] else None
    try:
        parsed = tuple(parse_glb_boxes(local.read_bytes()))
    except (OSError, ValueError, TypeError, KeyError, IndexError, struct.error):
        logger.warning("glb-layout: 场景 GLB 解析失败，本镜不带入画清单: %s", key, exc_info=True)
        parsed = None
    with _glb_box_cache_lock:
        while len(_glb_box_cache) >= max(1, int(SpatialPromptConstants.SPATIAL_FRAME_LIST_CACHE_MAX)):
            _glb_box_cache.pop(next(iter(_glb_box_cache)))
        _glb_box_cache[key] = (signature, parsed)
    return [dict(box) for box in parsed] if parsed else None


def location_glb_url(location: Any) -> str:
    """场景行对象或 dict 的归一 GLB 地址；未绑定 / 脏地址返回空串。

    本模块的调用方有的拿 LocationModel 行、有的拿 prompt 里的 dict，统一在这里
    兼容两种形态，不依赖其它会话扩展的 env_glbs 辅助函数。
    """
    if isinstance(location, dict):
        return normalize_env_glb_url(location.get("glb_url"))
    return env_glb_from_row(location)


def load_location_glb_boxes(location: Any) -> Optional[List[Dict[str, Any]]]:
    """场景（LocationModel 行对象或 dict）绑定了 GLB → 物体盒；未绑定 → None，调用方保持老行为。

    生图（StoryboardAgentCliService.scene_context）与一致性审查（shot_conformity.inputs）
    都传各自已解析好的场景行，这里不查库——本模块只依赖标准库与文件系统。
    """
    glb_url = location_glb_url(location)
    if not glb_url:
        return None
    return load_glb_boxes(glb_url)


__all__ = [
    "KIND_SHELL", "KIND_DOOR", "KIND_PILLAR", "KIND_WINDOW", "KIND_SIGN", "KIND_RAIL",
    "KIND_MAJOR", "KIND_MINOR", "KIND_FIXTURE",
    "ROLE_WALL", "ROLE_FLOOR", "ROLE_NONE",
    "parse_glb_boxes", "classify_box", "display_label", "shell_role",
    "load_glb_boxes", "location_glb_url", "load_location_glb_boxes",
]
