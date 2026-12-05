"""分镜 three.js 场景代码的解析/格式归一/基础相机测量（社区/企业通用公共层）。

本模块只做纯字符串与纯几何的读取和归一：代码链解析（parse_three_code）、
setCamera 改写（rewrite_set_camera）、朝向回写（update_actor_facings）、
环位测量（ring_degrees）、景别 band 查表（framing_band）与画幅归一
（aspect_from_ratio）。预览、审计、普通生图与商业修复共用同一实现。

取景/站位的修复策略（拉远推进、后退限位、越肩推离等）已拆至
three_framing_repair（商业实现，随企业包交付）；本模块不 import 任何修复
逻辑，社区打包不含修复层也能独立工作。

投影数学与 web/js/storyboard/spatial_camera_edit.js 的
cameraSeesActors / findLastSetCameraCall / rewriteSetCamera 互为镜像，
改动需两侧同步。
"""
import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .three_code import NUM_RE as _NUM_RE
from .three_code import normalize_entity_name, normalize_three_scene_code

# ---- 景别 → 必须完整入画的身体 y 区间（米，按 1.75m 预览人偶） ----
# GLB 人偶身高 1.75（头顶 y≈1.75）；区间顶统一 1.80 = 头顶 + 0.05 余量，
# 名牌（编辑辅助 Sprite）允许被画框裁掉，不计入主体。
FRAMING_BAND_TOP = 1.80
SHOT_TYPE_FRAMING_BANDS: Dict[str, Tuple[float, float]] = {
    "远景": (0.0, FRAMING_BAND_TOP),
    "全景": (0.0, FRAMING_BAND_TOP),
    "中景": (0.45, FRAMING_BAND_TOP),   # 膝盖以上，头部完整
    "近景": (1.20, FRAMING_BAND_TOP),   # 胸部以上，头部完整
    "特写": (1.35, FRAMING_BAND_TOP),   # 头部完整，身体可出画
}
DEFAULT_FRAMING_BAND = (0.0, FRAMING_BAND_TOP)  # 未知景别按全身兜底（宁远勿裁）
# perspective 形如「微俯拍 / 中景」，按优先级提取（避免"大远景"误匹配等）
SHOT_TYPE_KEYWORDS = ("特写", "近景", "中景", "全景", "远景")

# 生成链路拿不到画幅时的保守缺省：竖屏 9:16 水平视场最窄，按它修复任何
# 画幅都不会裁切（横屏 16:9 只会更宽裕）
DEFAULT_FRAMING_ASPECT = 9.0 / 16.0

# 水平环位数学仍可供调用方测量，repair_code_sequence 不再据此改写机位。
RING_BACK_DEG = 115.0
RING_FRONT_DEG = 45.0
RING_MIN_HORIZ = 1.2

_POINT = Tuple[float, float, float]


_ACTOR_CALL_RE = re.compile(
    r"(?<![A-Za-z0-9_$])(?:makeActor|moveActor)\(\s*['\"]?([^'\",()]*?)['\"]?\s*,",
)
_ACTOR_FACING_RE = re.compile(
    r"(?<![A-Za-z0-9_$])(makeActor|moveActor)\(\s*['\"]([^'\"]+)['\"]",
)
_NUM_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_SET_CAMERA_NAME_RE = re.compile(r"(?<![A-Za-z0-9_$])setCamera\s*\(")


def aspect_from_ratio(ratio: Any, fallback: float = DEFAULT_FRAMING_ASPECT) -> float:
    """画幅字符串 → 宽高比数值（'9:16' → 0.5625）。镜像前端 aspectFromRatio。"""
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*[:/]\s*(\d+(?:\.\d+)?)\s*$", str(ratio or ""))
    if not m:
        return fallback
    width, height = float(m.group(1)), float(m.group(2))
    if width <= 0 or height <= 0:
        return fallback
    return width / height


def extract_shot_type(perspective: Any) -> Optional[str]:
    """从 perspective / shot_type 文本提取景别（'微俯拍 / 中景' → '中景'）。"""
    text = str(perspective or "")
    for keyword in SHOT_TYPE_KEYWORDS:
        if keyword in text:
            return keyword
    return None


def framing_band(shot_type: Any) -> Tuple[float, float]:
    """景别 → 必须完整入画的 y 区间；未知景别按全身兜底。只测量，不改机位。"""
    keyword = shot_type if shot_type in SHOT_TYPE_FRAMING_BANDS else extract_shot_type(shot_type)
    return SHOT_TYPE_FRAMING_BANDS.get(keyword, DEFAULT_FRAMING_BAND)


def parse_three_code(code: Any) -> Dict[str, Any]:
    """解析单镜代码链增量：{'reset', 'actors': {name:(x,z)}, 'camera'|None}。

    只认「字符串名 + 数值参数」的规范形态（与 LLM 契约一致）；解析不了的
    调用整体忽略（fail-open，绝不抛错）。camera 为最后一个 setCamera：
    {'eye':(x,y,z), 'target':(x,y,z), 'fov':float}，args 少于 6 个数值视为无效。
    """
    text = normalize_three_scene_code(code)
    actors: Dict[str, Tuple[float, float]] = {}
    for match in _ACTOR_CALL_RE.finditer(text):
        name = (match.group(1) or "").strip()
        if not name:
            continue
        nums = _NUM_RE.findall(text[match.end(): text.find(")", match.end())])
        if len(nums) < 2:
            continue
        actors[name] = (float(nums[0]), float(nums[1]))
    return {
        "reset": "startScene(" in text,
        "actors": actors,
        "camera": _parse_last_set_camera(text),
    }


def _find_last_set_camera(code: str) -> Optional[Tuple[int, int, int]]:
    """定位最后一个 setCamera(...)：返回 (call_start, args_start, close_idx)。

    镜像 web/js/storyboard/spatial_camera_edit.js findLastSetCameraCall。
    """
    last = None
    for match in _SET_CAMERA_NAME_RE.finditer(code):
        depth = 1
        i = match.end()
        while i < len(code) and depth > 0:
            ch = code[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            i += 1
        if depth != 0:
            continue
        last = (match.start(), match.end(), i - 1)
    return last


def _parse_last_set_camera(code: str) -> Optional[Dict[str, Any]]:
    found = _find_last_set_camera(code)
    if not found:
        return None
    _, args_start, close_idx = found
    numbers: List[float] = []
    for part in code[args_start:close_idx].split(","):
        m = _NUM_RE.fullmatch(part.strip())
        if not m:
            return None  # 参数含非数值表达式，放弃修复（fail-open）
        numbers.append(float(m.group(0)))
    if len(numbers) < 6:
        return None
    return {
        "eye": (numbers[0], numbers[1], numbers[2]),
        "target": (numbers[3], numbers[4], numbers[5]),
        "fov": numbers[6] if len(numbers) >= 7 else 50.0,
    }


def rewrite_set_camera(code: Any, camera: Dict[str, Any]) -> str:
    """把修复后的机位写回代码最后一个 setCamera 参数行（其余代码保持原样）。

    镜像 web/js/storyboard/spatial_camera_edit.js rewriteSetCamera；无
    setCamera 时代码原样返回（守卫只修不造）。
    """
    src = str(code or "")
    found = _find_last_set_camera(src)
    if not found:
        return src
    _, args_start, close_idx = found

    def fmt(value: float) -> str:
        return f"{round(float(value), 2):g}"

    eye, target = camera["eye"], camera["target"]
    args_text = ", ".join([
        fmt(eye[0]), fmt(eye[1]), fmt(eye[2]),
        fmt(target[0]), fmt(target[1]), fmt(target[2]),
        str(int(round(float(camera["fov"])))),
    ])
    return src[:args_start] + args_text + src[close_idx:]


def update_actor_facings(code: str, facings: Dict[str, float]) -> None:
    """把本镜 makeActor/moveActor 的 facing 写进链状态。

    写了 facing 就覆盖。makeActor 没写 facing 时按预览默认 0°（脸朝 +Z）。
    moveActor 没写 facing 时保留上一镜的朝向。
    """
    for match in _ACTOR_FACING_RE.finditer(code or ""):
        kind, name = match.group(1), (match.group(2) or "").strip()
        if not name:
            continue
        close_at = code.find(")", match.end())
        segment = code[match.end(): close_at if close_at >= 0 else match.end()]
        found = re.search(r"facing\s*:\s*([-+]?\d+(?:\.\d+)?)", segment)
        if found:
            facings[name] = float(found.group(1)) % 360.0
        elif kind == "makeActor":
            facings[name] = 0.0


def ring_degrees(
    eye: Sequence[float],
    actor_xz: Tuple[float, float],
    facing_deg: float,
) -> Optional[float]:
    """机位相对角色脸的水平环位角，单位度。0 为正前方，±180 为背后。

    正值在角色右侧。水平偏移近 0（顶视）时返回 None。
    """
    rad = math.radians(float(facing_deg))
    forward_x, forward_z = math.sin(rad), math.cos(rad)
    right_x, right_z = -math.cos(rad), math.sin(rad)
    dx = float(eye[0]) - float(actor_xz[0])
    dz = float(eye[2]) - float(actor_xz[1])
    front = dx * forward_x + dz * forward_z
    right = dx * right_x + dz * right_z
    if math.hypot(front, right) < 1e-3:
        return None
    return math.degrees(math.atan2(right, front))


def swing_back_camera_to_front(
    camera: Dict[str, Any],
    actor_xz: Tuple[float, float],
    facing_deg: float,
) -> Optional[Dict[str, Any]]:
    """后侧/背位机位转到面前 45° 前侧。已在脸上这一侧时返回 None。

    保留原机位高度、水平距离和 fov。target 的高度不变，水平对准这个角色。
    原来在角色左侧就转到左前 45°，右侧就转到右前 45°。
    """
    angle = ring_degrees(camera["eye"], actor_xz, facing_deg)
    if angle is not None and abs(angle) <= RING_BACK_DEG:
        return None
    side = 1.0 if angle is None or angle >= 0 else -1.0
    horiz = math.hypot(
        float(camera["eye"][0]) - actor_xz[0],
        float(camera["eye"][2]) - actor_xz[1],
    )
    if angle is None or horiz < RING_MIN_HORIZ:
        horiz = max(horiz, RING_MIN_HORIZ)
    turn = math.radians(RING_FRONT_DEG * side)
    rad = math.radians(float(facing_deg))
    forward_x, forward_z = math.sin(rad), math.cos(rad)
    right_x, right_z = -math.cos(rad), math.sin(rad)
    offset_x = math.cos(turn) * forward_x + math.sin(turn) * right_x
    offset_z = math.cos(turn) * forward_z + math.sin(turn) * right_z
    eye = camera["eye"]
    target = camera["target"]
    return {
        "eye": (
            actor_xz[0] + offset_x * horiz,
            float(eye[1]),
            actor_xz[1] + offset_z * horiz,
        ),
        "target": (actor_xz[0], float(target[1]), actor_xz[1]),
        "fov": camera["fov"],
    }


def match_actor_names(actor_names: Sequence[str], wanted: Sequence[str]) -> List[str]:
    """从 makeActor 名单里挑出必须入画的角色；完全匹配不上返回空表。

    先精确（归一化后）再互相包含（应对「哈利」vs「哈利·波特」类简称）。
    """
    normalized = {name: normalize_entity_name(name) for name in actor_names}
    matched: List[str] = []
    for raw in wanted or []:
        key = normalize_entity_name(raw)
        if not key:
            continue
        hit = None
        for name, norm in normalized.items():
            if norm == key:
                hit = name
                break
        if hit is None:
            for name, norm in normalized.items():
                if norm and (norm in key or key in norm):
                    hit = name
                    break
        if hit is not None and hit not in matched:
            matched.append(hit)
    return matched



# ---- 修复策略层（迁移期再导出，保持既有 import 路径兼容） ----
# 修复策略已拆至 three_framing_repair；迁移完成后本模块仅保留解析层，
# 商业调用方经 Provider 门面获取修复入口。过渡期把修复层全部公开与
# 私有符号桥接进本模块命名空间，避免逐名维护。
from . import three_framing_repair as _framing_repair_mod  # noqa: E402

for _name, _val in vars(_framing_repair_mod).items():
    if _name.startswith("__"):
        continue
    globals().setdefault(_name, _val)

repair_code_sequence = _framing_repair_mod.repair_code_sequence
repair_framing_sequence = _framing_repair_mod.repair_framing_sequence


__all__ = [
    "DEFAULT_FRAMING_ASPECT",
    "FRAMING_BAND_TOP",
    "RING_BACK_DEG",
    "RING_FRONT_DEG",
    "RING_MIN_HORIZ",
    "SHOT_TYPE_FRAMING_BANDS",
    "SHOT_TYPE_KEYWORDS",
    "aspect_from_ratio",
    "extract_shot_type",
    "framing_band",
    "match_actor_names",
    "normalize_entity_name",
    "parse_three_code",
    "rewrite_set_camera",
    "ring_degrees",
    "swing_back_camera_to_front",
    "update_actor_facings",
    # 修复策略层（迁移期再导出）
    "camera_covers",
    "covered_actor_count",
    "ensure_camera_clear_of_stage",
    "portrait_coframe_facts",
    "portrait_coframe_hint",
    "repair_camera_framing",
    "repair_code_sequence",
    "repair_framing_sequence",
    "retreat_limit_dist",
    "visible_actor_count",
    "VISIBILITY_TORSO_Y",
    "MANNEQUIN_HEIGHT",
    "FRAMING_ACTOR_HALF_WIDTH",
    "FRAMING_MARGIN",
    "FRAMING_MAX_EYE_DIST",
    "SHOT_TYPE_MAX_DIST",
    "STAGE_REPAIR_MAX_PASSES",
    "band_sample_points",
    "_camera_basis",
    "_focus_actor_name",
    "DIAG_FRAMING_REPAIRED",
    "DIAG_EMBEDDED_ACTOR_PUSHED",
]
