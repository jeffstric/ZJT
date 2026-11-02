"""分镜 three.js 场景代码「景别取景守卫」（社区/企业通用，纯函数无 IO）。

LLM 直出的 three_scene_code 常把机位写得过近（真实物化数据 0.9~2.4m），
竖屏画幅水平视场极窄，非特写镜头大量出现主体被切（头部/躯干出框）、特写
焦点对准胸口/腿部。本模块按「景别 → 必须完整入画的身体区间」对每镜
setCamera 做确定性校验与修复：焦点高度对准景别区间中心、机位沿视线水平
反方向后退至区间完整入画（fov 与水平拍摄角度保持 LLM 原意，只拉远不推近）。

取景几何按前端预览人偶的实际渲染身高取值：web/js/storyboard/
spatial_mannequin_glb.js 把 GLB 人台归一化为 1.75m，且 makeActor 无身高
参数（所有角色渲染同高），因此守卫按 1.75m 人偶取景与渲染自洽——预览画面
里"渲染出来的主体"完整即为主体完整；真实成片景别走 shot_type 文字提示词，
不消费 setCamera，不受本守卫影响。角色身高差异（如小孩按 h 缩小人偶）属
后续契约扩展（makeActor {h} 三端同步），届时区间按每偶实际 h 缩放。

修复距离不写死：由「区间高度/角色水平分布 + fov + 画幅」经视锥投影公式
反推最小距离。投影数学与 web/js/storyboard/spatial_camera_edit.js 的
cameraSeesActors / findLastSetCameraCall / rewriteSetCamera 互为镜像，
改动需两侧同步。
"""
import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .three_code import NUM_RE as _NUM_RE
from .three_code import normalize_entity_name, normalize_three_scene_code
from .three_collision import (
    DIAG_ACTORS_REPAIRED,
    parse_prop_positions,
    repair_collision_step,
)

# ---- 景别 → 必须完整入画的身体 y 区间（米，按 1.75m 预览人偶） ----
# GLB 人偶身高 1.75（头顶 y≈1.75）；区间顶统一 1.80 = 头顶 + 0.05 余量，
# 名牌（编辑辅助 Sprite）允许被画框裁掉，不计入主体。
MANNEQUIN_HEIGHT = 1.75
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

# ---- 修复几何参数 ----
FRAMING_ACTOR_HALF_WIDTH = 0.35   # 人偶含手臂半宽 + 余量（水平采样半宽）
FRAMING_MARGIN = 1.12             # 视锥安全边（各向再留 12% 余量）
FRAMING_MIN_DEPTH = 0.10          # 采样点至少在相机前该深度（近似 near 平面）
FRAMING_MIN_EYE_DIST = 0.6        # 拉远迭代的起始距离下限
FRAMING_MAX_EYE_DIST = 28.0       # 拉远上限（与机位 clamp 的 posAbsMax=30 匹配）
FRAMING_STEP_FACTOR = 1.07        # 每次迭代机位后退步长（×1.07）
FRAMING_MAX_ITERS = 80
# 生成链路拿不到画幅时的保守缺省：竖屏 9:16 水平视场最窄，按它修复任何
# 画幅都不会裁切（横屏 16:9 只会更宽裕）
DEFAULT_FRAMING_ASPECT = 9.0 / 16.0

_POINT = Tuple[float, float, float]

# ---- 代码解析（镜像前端沙箱 helper 契约，只认数值参数的规范形态） ----

_ACTOR_CALL_RE = re.compile(
    r"(?<![A-Za-z0-9_$])(?:makeActor|moveActor)\(\s*['\"]?([^'\",()]*?)['\"]?\s*,",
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
    """景别 → 必须完整入画的 y 区间；未知景别按全身兜底。"""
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


# ---- 视锥覆盖检查（投影数学镜像前端 cameraSeesActors） ----

def _camera_basis(eye: _POINT, target: _POINT):
    """three.js lookAt 相机基：z 轴指向相机后方（eye-target 归一化）。"""
    zx, zy, zz = eye[0] - target[0], eye[1] - target[1], eye[2] - target[2]
    length = math.sqrt(zx * zx + zy * zy + zz * zz)
    if length < 1e-9:
        return None
    zx, zy, zz = zx / length, zy / length, zz / length
    # x = cross(up, z)，up=(0,1,0) → (zz, 0, -zx)
    xax, xay, xaz = zz, 0.0, -zx
    xl = math.sqrt(xax * xax + xaz * xaz)
    if xl < 1e-9:
        return None  # 望向正天顶/正地心，退化
    xax, xaz = xax / xl, xaz / xl
    # y = cross(z, x)
    yax, yay, yaz = zy * xaz, zz * xax - zx * xaz, -zy * xax
    return (xax, xay, xaz), (yax, yay, yaz), (zx, zy, zz)


def band_sample_points(x: float, z: float, band: Tuple[float, float]) -> List[_POINT]:
    """一个必须入画角色的区间采样点：(x±半宽, y0/y1, z) 四角。"""
    hw = FRAMING_ACTOR_HALF_WIDTH
    y0, y1 = band
    return [
        (x - hw, y0, z), (x + hw, y0, z),
        (x - hw, y1, z), (x + hw, y1, z),
    ]


def _frustum_tans(fov: float, aspect: float) -> Tuple[float, float]:
    tan_v = math.tan(math.radians(max(float(fov), 1.0)) / 2.0) * FRAMING_MARGIN
    return tan_v, tan_v * max(float(aspect), 1e-3)


def _point_in_frustum(eye: _POINT, basis, point: _POINT, tan_v: float, tan_h: float) -> bool:
    dx, dy, dz = point[0] - eye[0], point[1] - eye[1], point[2] - eye[2]
    x_axis, y_axis, z_axis = basis
    vz = dx * z_axis[0] + dy * z_axis[1] + dz * z_axis[2]
    if vz > -FRAMING_MIN_DEPTH:
        return False
    vx = dx * x_axis[0] + dy * x_axis[1] + dz * x_axis[2]
    if abs(vx / -vz) > tan_h:
        return False
    vy = dx * y_axis[0] + dy * y_axis[1] + dz * y_axis[2]
    return abs(vy / -vz) <= tan_v


def camera_covers(camera: Dict[str, Any], points: Sequence[_POINT], aspect: float) -> bool:
    """全部采样点是否都落在机位视锥内（含安全边）。"""
    basis = _camera_basis(camera["eye"], camera["target"])
    if basis is None:
        return False
    tan_v, tan_h = _frustum_tans(camera["fov"], aspect)
    return all(_point_in_frustum(camera["eye"], basis, p, tan_v, tan_h) for p in points)


# ---- 机位修复 ----

def repair_camera_framing(
    camera: Dict[str, Any],
    actor_positions: Sequence[Tuple[float, float]],
    band: Tuple[float, float],
    aspect: float = DEFAULT_FRAMING_ASPECT,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """按景别区间修复机位；返回 (新机位|None, 修复详情)。

    新机位为 None 表示无需修复（已覆盖）。修复动作：
    1. 必须入画角色完全在视锥外时，焦点水平对准角色质心（否则保留原构图）；
    2. 焦点高度对准景别区间中心；
    3. 机位保持高度与水平角度沿视线反方向后退（只拉远不推近），直到区间
       完整入画；达到上限仍未覆盖时返回最远机位（严格优于原机位）。
    """
    info: Dict[str, Any] = {"changed": False, "aimed": False, "retarget_y": False, "capped": False}
    positions = [(float(x), float(z)) for x, z in actor_positions or []]
    if not positions:
        return None, info
    eye = tuple(float(v) for v in camera["eye"])
    target = tuple(float(v) for v in camera["target"])
    fov = float(camera["fov"])
    old_points = [p for pos in positions for p in band_sample_points(pos[0], pos[1], band)]
    if camera_covers({"eye": eye, "target": target, "fov": fov}, old_points, aspect):
        return None, info
    info["changed"] = True
    old_dist = math.dist(eye, target)

    # 1) 有角色整体在视锥外（区间采样点全出画）→ 焦点水平对准角色质心；
    #    仅局部出画不触发，保留 LLM 原构图交给后退步解决
    basis = _camera_basis(eye, target)
    tan_v, tan_h = _frustum_tans(fov, aspect)
    if basis and any(
        all(
            not _point_in_frustum(eye, basis, p, tan_v, tan_h)
            for p in band_sample_points(pos[0], pos[1], band)
        )
        for pos in positions
    ):
        centroid_x = sum(p[0] for p in positions) / len(positions)
        centroid_z = sum(p[1] for p in positions) / len(positions)
        target = (centroid_x, target[1], centroid_z)
        info["aimed"] = True
    # 2) 焦点高度对准景别区间中心
    band_center = (band[0] + band[1]) / 2.0
    if abs(target[1] - band_center) > 0.05:
        target = (target[0], band_center, target[2])
        info["retarget_y"] = True

    def _finish(cam: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
        info["old_dist"] = round(old_dist, 2)
        info["new_dist"] = round(math.dist(cam["eye"], cam["target"]), 2)
        return cam, info

    # 3) 沿视线水平反方向后退（保持机位高度与水平拍摄角度）
    probe = {"eye": eye, "target": target, "fov": fov}
    if camera_covers(probe, old_points, aspect):
        return _finish(probe)
    direction = (eye[0] - target[0], eye[2] - target[2])
    horizontal_len = math.hypot(direction[0], direction[1])
    if horizontal_len < 1e-3:
        # 正俯/正仰退化：沿用原视线三维方向
        vec = (eye[0] - target[0], eye[1] - target[1], eye[2] - target[2])
        length = math.sqrt(sum(v * v for v in vec)) or 1.0
        direction = (vec[0] / length, vec[2] / length)
        horizontal_len = math.hypot(direction[0], direction[1]) or 1.0
    hx, hz = direction[0] / horizontal_len, direction[1] / horizontal_len
    dist = max(horizontal_len, FRAMING_MIN_EYE_DIST)
    eye_y = max(eye[1], 0.05)
    while True:
        dist *= FRAMING_STEP_FACTOR
        if dist > FRAMING_MAX_EYE_DIST:
            info["capped"] = True
            break
        probe = {"eye": (target[0] + hx * dist, eye_y, target[2] + hz * dist),
                 "target": target, "fov": fov}
        if camera_covers(probe, old_points, aspect):
            return _finish(probe)
    return _finish(probe)


# ---- 名字匹配（characters_present / character_desc → makeActor 名） ----
# normalize_entity_name 已下沉 three_code（碰撞守卫共用），此处保持 re-export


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


# ---- 整段顺序修复（链状态与前端重放语义一致） ----

def repair_code_sequence(
    items: Sequence[Dict[str, Any]],
    aspect: float = DEFAULT_FRAMING_ASPECT,
    seed_codes: Sequence[Any] = (),
) -> List[Dict[str, Any]]:
    """按镜头顺序做站位碰撞守卫 + 景别取景守卫；返回与 items 等长的修复结果。

    items: [{'code': three_scene_code, 'shot_type': 景别/perspective,
             'in_frame_names': 必须入画角色名列表（缺省回退全部 actors）,
             'shot_ref': 诊断定位用}]
    seed_codes: 跨段链头（上游尾镜代码），只贡献链状态不参与修复。
    返回: [{'code': 修复后代码（未变则原样）, 'diagnostics': [...], 'changed': bool}]

    守卫顺序：先修站位碰撞（three_collision，改写/追加 makeActor|moveActor），
    再按修复后的站位校验机位取景——取景几何必须消费修复后的位置，否则会把
    已被推开的角色当成仍在原位而拉远机位。
    """
    state: Dict[str, Tuple[float, float]] = {}
    prop_state: Dict[str, Tuple[float, float]] = {}
    prop_warn_keys: set = set()
    for seed in seed_codes or ():
        seed_text = normalize_three_scene_code(seed)
        if not seed_text:
            continue
        parsed = parse_three_code(seed_text)
        if parsed["reset"]:
            state.clear()
            prop_state.clear()
        state.update(parsed["actors"])
        prop_state.update(parse_prop_positions(seed_text))

    results: List[Dict[str, Any]] = []
    for index, item in enumerate(items or []):
        code = normalize_three_scene_code((item or {}).get("code"))
        shot_ref = str((item or {}).get("shot_ref") or f"shot_{index + 1}")
        diagnostics: List[Dict[str, Any]] = []
        if not code:
            results.append({"code": code, "diagnostics": diagnostics, "changed": False})
            continue
        parsed = parse_three_code(code)
        if parsed["reset"]:
            state.clear()
            prop_state.clear()
        state.update(parsed["actors"])

        # 站位碰撞守卫：先修站位（修复位置写回链状态，后续镜继承修复结果）
        code, collision_diagnostics, actor_fixes = repair_collision_step(
            code, state, prop_state, shot_ref, prop_warn_keys,
        )
        state.update(actor_fixes)
        diagnostics.extend(collision_diagnostics)

        camera = parsed["camera"]
        if camera is not None and state:
            wanted = [normalize_entity_name(v) for v in (item or {}).get("in_frame_names") or []]
            wanted = [v for v in wanted if v]
            selected = match_actor_names(list(state.keys()), wanted)
            if not selected and wanted:
                diagnostics.append({
                    "code": "framing_in_frame_names_unmatched",
                    "severity": "warning",
                    "message": "景别取景守卫：入画角色与场景代码对不上，按全部在场角色保守取景",
                    "shot_ref": shot_ref,
                })
            if not selected:
                selected = list(state.keys())
            band = framing_band((item or {}).get("shot_type"))
            new_camera, info = repair_camera_framing(camera, [state[n] for n in selected], band, aspect)
            if new_camera is not None:
                keyword = extract_shot_type((item or {}).get("shot_type")) or "未知景别"
                notes = []
                if info.get("aimed"):
                    notes.append("焦点已对准角色")
                if info.get("retarget_y"):
                    notes.append("焦点高度已校正")
                if info.get("capped"):
                    notes.append("已达拉远上限，建议人工复核")
                suffix = f"（{'、'.join(notes)}）" if notes else ""
                message = (
                    f"「{keyword}」取景修复：机位 {info.get('old_dist')}m→{info.get('new_dist')}m"
                    f"{suffix}，保证主体按景别完整入画"
                )
                diagnostics.append({
                    "code": "framing_camera_repaired",
                    "severity": "warning",
                    "message": message,
                    "shot_ref": shot_ref,
                })
                code = rewrite_set_camera(code, new_camera)
        results.append({
            "code": code,
            "diagnostics": diagnostics,
            "changed": any(
                d["code"] in ("framing_camera_repaired", DIAG_ACTORS_REPAIRED)
                for d in diagnostics
            ),
        })
    return results


__all__ = [
    "DEFAULT_FRAMING_ASPECT",
    "FRAMING_ACTOR_HALF_WIDTH",
    "FRAMING_BAND_TOP",
    "FRAMING_MARGIN",
    "FRAMING_MAX_EYE_DIST",
    "MANNEQUIN_HEIGHT",
    "SHOT_TYPE_FRAMING_BANDS",
    "aspect_from_ratio",
    "band_sample_points",
    "camera_covers",
    "extract_shot_type",
    "framing_band",
    "match_actor_names",
    "normalize_entity_name",
    "parse_three_code",
    "repair_camera_framing",
    "repair_code_sequence",
    "rewrite_set_camera",
]
