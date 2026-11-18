"""分镜 three.js 场景代码的取景测量与站位修复（社区/企业通用，纯函数无 IO）。

repair_code_sequence 只修站位碰撞。它不读取景别词（特写 / 近景 / 中景 /
全景 / 远景），也不读取背位说法，更不按蹲、坐改机位高度。机位以模型写出的
setCamera 为准。

repair_framing_sequence 按景别 band 计算并返回修正后的 setCamera。
唯一把返回代码写回 three_scene_code 的挂点是拆分落库前
（script_split_engine）。预览只消费 diagnostics，不采用返回的 code。
生图构图指令和描述校对不调用本函数，直接读落库 setCamera。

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
    parse_actor_poses,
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
FRAMING_OTS_NEAR_DIST = 0.8       # 越肩前景判定：角色距机位小于此值不参与取景检查
FRAMING_MAX_EYE_DIST = 28.0       # 拉远上限（与机位 clamp 的 posAbsMax=30 匹配）
FRAMING_STEP_FACTOR = 1.07        # 每次迭代机位后退步长（×1.07）
FRAMING_MAX_ITERS = 80
FRAMING_PUSH_STEP_FACTOR = 0.93   # 过远推进的步长（×0.93 逐次拉近）
# 景别 → 人物入画高度占画面高的最低比例（band 高 / 画面高覆盖）。
# 双边守卫的另一半：过近（主体被切）后退、过远（景别不符）推进。
# 只有明确分镜（特写/近景/中景）设下限——全景/远景本就要求人小，不推进；
# 未知景别按全身兜底也不推进（宁远勿裁，与既有决策一致）。
# 数值依据（FOV45 竖屏）：中景人占画面高 ≥35% → 距离 ≤4.7 米（6.5 米时
# 占比仅 25%，即真机案例分镜5 的「远景观感」）。
SHOT_TYPE_MIN_FILL: Dict[str, float] = {
    "特写": 0.55,
    "近景": 0.45,
    "中景": 0.35,
}
FRAMING_MIN_FILL_DEFAULT = 0.0    # 未知景别不推进
# 景别 → 机位距焦点距离上限（米）。拉远分支（band 不完整入画 → 后退到全员
# 入画）的硬钳制，数值与 script_parser 提示词第 7 条的景别-距离自洽参考表
# 一致（特写 0.6~1.2 / 近景 1.2~2.2 / 中景 2.2~4.0 / 全景 4~7）。
# 动机（真机案例 2026-11-16）：9:16 竖屏水平视场窄（tan_h = tan(fov/2)×
# 0.5625），多人 band（1.8~2.7m 横向）在近景距离必然横向溢出，拉远只管
# 「全员入画」会把近景一路拉成全景（463：1.73m→4.82m、465：1.51m→5.02m，
# 指令距离与景别词自相矛盾）。景别上限优先于全员入画：触顶仍未完整入画
# 则接受部分出画——出画角色由构图指令如实标注「画面外」（与 3D 唯一标准
# 自洽，近景本就只该拍主体）。
SHOT_TYPE_MAX_DIST: Dict[str, Optional[float]] = {
    "特写": 1.2,
    "近景": 2.2,
    "中景": 4.0,
    "全景": 7.0,
    "远景": None,    # 远景本就要求人小，不设上限
}
# 生成链路拿不到画幅时的保守缺省：竖屏 9:16 水平视场最窄，按它修复任何
# 画幅都不会裁切（横屏 16:9 只会更宽裕）
DEFAULT_FRAMING_ASPECT = 9.0 / 16.0

# 水平环位数学仍可供调用方测量，repair_code_sequence 不再据此改写机位。
RING_BACK_DEG = 115.0
RING_FRONT_DEG = 45.0
RING_MIN_HORIZ = 1.2

_POINT = Tuple[float, float, float]

# ---- 代码解析（镜像前端沙箱 helper 契约，只认数值参数的规范形态） ----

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


def _focus_actor_name(
    camera: Dict[str, Any],
    names: Sequence[str],
    positions: Dict[str, Tuple[float, float]],
) -> Optional[str]:
    """焦点水平位置最近的入画角色。"""
    focus = (float(camera["target"][0]), float(camera["target"][2]))
    chosen = None
    best = None
    for name in names:
        pos = positions.get(name)
        if pos is None:
            continue
        dist = math.hypot(pos[0] - focus[0], pos[1] - focus[1])
        if best is None or dist < best:
            chosen, best = name, dist
    return chosen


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
    shot_type: Any = None,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """按景别区间修复机位；返回 (新机位|None, 修复详情)。

    新机位为 None 表示无需修复（已覆盖）。修复动作：
    1. 必须入画角色完全在视锥外时，焦点水平对准角色质心（否则保留原构图）；
    2. 焦点高度对准景别区间中心；
    3. 机位保持高度与水平角度沿视线反方向后退（只拉远不推近），直到区间
       完整入画；达到上限仍未覆盖时返回最远机位（严格优于原机位）。
    4. 过远推进（双边守卫的另一半）：band 完整入画但人物在画面中的高度
       占比低于该景别的最低要求（如「中景」被 6.5 米机位拍成全景）时，
       沿视线推近到占比达标。只对明确分镜（特写/近景/中景）生效——全景/
       远景本就要求人小，不推进；shot_type 未提供或未知时不检查。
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
        # 过远推进：band 完整入画，但人物高度占画面比例低于景别特征
        # （band 高 / 画面高覆盖）→ 沿视线推近到占比达标。
        min_fill = SHOT_TYPE_MIN_FILL.get(
            extract_shot_type(shot_type) if shot_type is not None else None,
            FRAMING_MIN_FILL_DEFAULT,
        )
        if min_fill > 0:
            tan_v_raw = math.tan(math.radians(fov) / 2.0)
            band_h = max(band[1] - band[0], 1e-3)
            dist_now = math.dist(eye, target)
            fill_now = band_h / (2.0 * dist_now * tan_v_raw)
            if fill_now < min_fill:
                info["changed"] = True
                info["pushed"] = True
                info["old_dist"] = round(dist_now, 2)
                info["old_fill"] = round(fill_now, 3)
                # 焦点高度对准景别区间中心（与后退路径的第 2 步对称）
                band_center = (band[0] + band[1]) / 2.0
                if abs(target[1] - band_center) > 0.05:
                    target = (target[0], band_center, target[2])
                    info["retarget_y"] = True
                # 推进：沿视线水平向目标靠近（保持机位高度与水平角度），
                # 迭代到占比达标或达到最近距离下限。
                direction = (target[0] - eye[0], target[2] - eye[2])
                horizontal_len = math.hypot(direction[0], direction[1])
                if horizontal_len < 1e-3:
                    vec = (target[0] - eye[0], target[1] - eye[1], target[2] - eye[2])
                    length = math.sqrt(sum(v * v for v in vec)) or 1.0
                    direction = (vec[0] / length, vec[2] / length)
                    horizontal_len = math.hypot(direction[0], direction[1]) or 1.0
                hx, hz = direction[0] / horizontal_len, direction[1] / horizontal_len
                new_dist = max(horizontal_len, FRAMING_MIN_EYE_DIST)
                eye_y = max(eye[1], 0.05)
                probe = {"eye": eye, "target": target, "fov": fov}
                for _ in range(FRAMING_MAX_ITERS):
                    new_dist *= FRAMING_PUSH_STEP_FACTOR
                    if new_dist < FRAMING_MIN_EYE_DIST:
                        new_dist = FRAMING_MIN_EYE_DIST
                        info["capped"] = True
                    probe = {"eye": (target[0] - hx * new_dist, eye_y, target[2] - hz * new_dist),
                             "target": target, "fov": fov}
                    cover_h = 2.0 * new_dist * tan_v_raw
                    if band_h / cover_h >= min_fill:
                        break
                info["new_dist"] = round(new_dist, 2)
                info["new_fill"] = round(band_h / (2.0 * new_dist * tan_v_raw), 3)
                return probe, info
        return None, info
    info["changed"] = True
    old_dist = math.dist(eye, target)

    # 部分覆盖保留（3D 唯一标准的构图语义）：至少一个必须入画角色完整
    # 入画 = 机位已有可看的主体，构图成立——此时其他角色的出画是构图
    # 的一部分（前景遮挡/画缘取景/画外交代），不该为它们重摆机位。
    # 出画者由构图指令如实标注「不在画面内」，描述侧由校对器对齐。
    # 真机案例（2026-11-17 分镜5）：王小胖左缘前景遮挡赵志高的构图成立，
    # desc 提及的李卫国在画面左外触发 aimed 重摆，指令偏离 3D PiP 所见，
    # 成图角色错乱并幻觉出无关人物。
    basis = _camera_basis(eye, target)
    tan_v, tan_h = _frustum_tans(fov, aspect)
    if basis and any(
        camera_covers(
            {"eye": eye, "target": target, "fov": fov},
            band_sample_points(pos[0], pos[1], band),
            aspect,
        )
        for pos in positions
    ):
        info["kept_partial_coverage"] = True
        return None, info

    # 1) 有角色整体在视锥外（区间采样点全出画）→ 焦点水平对准角色质心；
    #    仅局部出画不触发，保留 LLM 原构图交给后退步解决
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
    # 景别距离上限（方案A，用户拍板 2026-11-16）：明确景别时后退不得超过
    # 该景别的最远距离——竖屏窄视场下多人 band 的横向溢出若靠无限后退
    # 解决，近景会被拉成全景（指令距离与景别词矛盾）。触顶仍未全员入画
    # 则接受部分出画（构图指令如实标注），不继续破坏景别语义。
    max_dist = SHOT_TYPE_MAX_DIST.get(
        extract_shot_type(shot_type) if shot_type is not None else None
    )
    while True:
        dist *= FRAMING_STEP_FACTOR
        if max_dist is not None and dist > max_dist:
            dist = max_dist
            info["capped"] = True
            info["capped_by_shot_type"] = True
            probe = {"eye": (target[0] + hx * dist, eye_y, target[2] + hz * dist),
                     "target": target, "fov": fov}
            break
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
    """按镜头顺序做站位碰撞守卫；返回与 items 等长的修复结果。

    items: [{'code': three_scene_code, 'shot_ref': 诊断定位用}]。
    调用方仍可能传入 shot_type、in_frame_names、scene_text，本函数不读取它们，
    也不据此改写 setCamera。
    seed_codes: 跨段链头（上游尾镜代码），只贡献链状态不参与修复。
    返回: [{'code': 修复后代码（未变则原样）, 'diagnostics': [...], 'changed': bool}]
    """
    # 签名保留 aspect：拆分和预览仍传入画幅。本函数不再按画幅或景别改机位。
    del aspect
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

        # 站位碰撞守卫：先修站位（修复位置写回链状态，后续镜继承修复结果）。
        # 不根据景别词或背位词改写 setCamera，机位以模型写出的为准。
        code, collision_diagnostics, actor_fixes = repair_collision_step(
            code, state, prop_state, shot_ref, prop_warn_keys,
        )
        state.update(actor_fixes)
        diagnostics.extend(collision_diagnostics)
        results.append({
            "code": code,
            "diagnostics": diagnostics,
            "changed": any(
                d["code"] == DIAG_ACTORS_REPAIRED
                for d in diagnostics
            ),
        })
    return results


DIAG_FRAMING_REPAIRED = "framing_repaired"


def repair_framing_sequence(
    items: Sequence[Dict[str, Any]],
    aspect: float = DEFAULT_FRAMING_ASPECT,
    seed_codes: Sequence[Any] = (),
) -> List[Dict[str, Any]]:
    """按镜头顺序做景别取景守卫（链重放 + 逐镜 repair_camera_framing）。

    与 repair_code_sequence（站位碰撞）并列：碰撞先修站位，本函数在其结果
    之后跑，只按景别 band 修机位（焦点高度对准 band 中心、必要时后退）。
    items: [{'code': **碰撞修复后**的 three_scene_code, 'shot_type': 景别,
             'in_frame_names': 必须入画角色名, 'shot_ref': 定位用}]；
    in_frame_names 缺失（characters_present 缺失且描述无【【名】】）的镜
    fail-open 跳过。c858f8e0 重构曾意外丢失本守卫的全部挂点（commit
    message 声称保留「预览取景修正」），2026-11-14 第2集真机 10 轮审查
    发现「怼后脑」机位（焦点 1.66/FOV30 连续两镜）无人修复，恢复挂点。
    2026-11-17：落库后的预览、生图、校对不再把本函数的 code 写回去；
    拆分落库前仍调用，预览只挂 diagnostics。
    """
    state: Dict[str, Tuple[float, float]] = {}
    pose_state: Dict[str, float] = {}
    chain: List[str] = []
    for seed in seed_codes or ():
        seed_text = normalize_three_scene_code(seed)
        if not seed_text:
            continue
        parsed = parse_three_code(seed_text)
        if parsed["reset"]:
            state.clear()
            pose_state.clear()
        state.update(parsed["actors"])
        pose_state.update(parse_actor_poses(seed_text))
        chain.append(seed_text)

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
            pose_state.clear()
        state.update(parsed["actors"])
        pose_state.update(parse_actor_poses(code))
        chain.append(code)

        camera = parsed.get("camera")
        in_frame_names = (item or {}).get("in_frame_names") or []
        if not camera or not in_frame_names:
            results.append({"code": code, "diagnostics": diagnostics, "changed": False})
            continue
        matched = match_actor_names(list(state.keys()), in_frame_names)
        # 越肩镜头（OTS）整体跳过守卫：距机位过近的角色是「前景肩膀」——
        # 拆分 LLM 摆越肩镜头时故意让该角色贴近机位、占画面边缘甚至部分
        # 出画。守卫的「全员完整入画」与 OTS 语义天然冲突：无论是把贴肩者
        # 纳入 band（拉远到前景消失）还是剔除后其他角色的出画触发 aimed
        # 重摆（真机 2026-11-17 分镜4：机位贴王小胖 0.55m，两种路径都把
        # 跨肩构图变成普通中景），都会破坏构图意图。OTS 机位是明确构图，
        # 整镜 fail-open 保留原机位；描述与机位的矛盾（远景角色出画）由
        # 描述校对器在描述侧对齐，构图指令仍如实投影。
        eye_xz = (float(camera["eye"][0]), float(camera["eye"][2]))
        ots_excluded = [
            name for name in matched
            if name in state
            and math.hypot(
                state[name][0] - eye_xz[0], state[name][1] - eye_xz[1]
            ) < FRAMING_OTS_NEAR_DIST
        ]
        if ots_excluded:
            diagnostics.append({
                "code": "framing_ots_skipped",
                "severity": "info",
                "message": (
                    f"越肩镜头：{('、'.join(ots_excluded))} 距机位不足 "
                    f"{FRAMING_OTS_NEAR_DIST} 米（前景肩膀），保留原机位不做取景修复"
                ),
                "shot_ref": shot_ref,
            })
            results.append({"code": code, "diagnostics": diagnostics, "changed": False})
            continue
        positions = [state[name] for name in matched if name in state]
        if not positions:
            results.append({"code": code, "diagnostics": diagnostics, "changed": False})
            continue
        band = framing_band((item or {}).get("shot_type"))
        # pose 感知 band：蹲/坐人偶的实际身高按 pose 比例缩小，站姿尺子
        # 会把蹲姿焦点 1.5（胸高）误判为「已入画」（真机案例分镜7：近景
        # 笑脸特写，焦点 1.5 对蹲姿头 1.08 过高，PiP 人物偏小偏下）。
        # 多角色取最小 pose——最低的必须入画角色决定区间下缘，保守正确。
        # 只缩放守卫的检查区间数字，人偶渲染（GLB 骨骼真蹲）不动。
        matched_poses = [pose_state.get(name, 1.0) for name in matched]
        pose_scale = min(matched_poses) if matched_poses else 1.0
        pose_scale = min(max(pose_scale, 0.4), 1.0)
        band = (band[0] * pose_scale, band[1] * pose_scale)
        new_cam, info = repair_camera_framing(
            camera, positions, band, aspect, shot_type=(item or {}).get("shot_type"),
        )
        if new_cam is None:
            results.append({"code": code, "diagnostics": diagnostics, "changed": False})
            continue
        new_code = rewrite_set_camera(code, new_cam)
        pushed = bool(info.get("pushed"))
        action_word = "推进" if pushed else "后退"
        limit_note = (
            "（达到距离下限）" if (pushed and info.get("capped"))
            else ("（后退达到上限）" if (not pushed and info.get("capped")) else "")
        )
        diagnostics.append({
            "code": DIAG_FRAMING_REPAIRED,
            "severity": "warning",
            "message": (
                f"机位距焦点 {info.get('old_dist')} 米不符合「{(item or {}).get('shot_type') or ''}」景别，"
                f"焦点高度对准区间中心并{action_word}至 {info.get('new_dist')} 米{limit_note}"
            ),
            "shot_ref": shot_ref,
            "old_dist": info.get("old_dist"),
            "new_dist": info.get("new_dist"),
        })
        results.append({
            "code": new_code,
            "diagnostics": diagnostics,
            "changed": True,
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
