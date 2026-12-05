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

机位后退限位（2026-11-25，真机故事板18 分镜4/5）：主路径拉远与「0 人可见」
救援共用 retreat_limit_dist——沿视线水平反方向后退时，射线遇到挡视线的
布景体块（墙/高柜）即停在其内侧，不把机位推出房间；限位只阻止继续后退，
原机位本来就越过的（模型写在了墙外）不因此往前挪。

入画口径唯一（同次）：主路径的「部分覆盖保留」与救援的停止条件都读
covered_actor_count（景别 band 完整入画的角色数，≥1 = 构图成立）。此前
救援按「躯干单点可见」停在画缘细条，主路径按「band 完整入画」判太远再
推近，同一镜每跑一次翻转一次（9 米 ↔ 4.5 米）。
"""
import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from config.three_scene_constants import (
    ThreeSceneEntranceConstants,
    ThreeSceneFramingConstants,
)
from .three_code import NUM_RE as _NUM_RE
from .three_code import normalize_entity_name, normalize_three_scene_code
from .three_collision import (
    DIAG_ACTORS_REPAIRED,
    DIAG_ACTOR_IN_STAGE,
    apply_actor_facing_events,
    apply_actor_pose_events,
    apply_prop_hold_events,
    insert_move_actor_before_camera,
    parse_actor_poses,
    parse_prop_positions,
    repair_collision_step,
    rewrite_actor_call,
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
FRAMING_PUSH_GUARD_MARGIN = 1.0   # 过远推进的保护口径：推进后主体必须仍在不放宽的真实画框内
FRAMING_MIN_DEPTH = 0.10          # 采样点至少在相机前该深度（近似 near 平面）
FRAMING_MIN_EYE_DIST = 0.6        # 拉远迭代的起始距离下限
FRAMING_OTS_NEAR_DIST = 0.8       # 越肩前景判定：角色距机位小于此值不参与取景检查
# 越肩豁免的下限（2026-11-28 板23 分镜3）：豁免的前提是「贴机位角色只占画面
# 边缘的前景肩膀」；角色贴到镜头上（< 此值，真机 0.21m，人偶占满 3D 截图）
# 时前提不成立，跳过守卫等于把「镜头怼进身体」原样落库——先推离再走豁免。
FRAMING_OTS_EMBEDDED_DIST = 0.35
# 嵌入修复的目标距离：严格留在 OTS 带内（< NEAR），下一轮守卫按前景肩膀
# 幂等跳过，不再翻转。
FRAMING_OTS_PUSH_DIST = 0.75
# 推离后若仍在视轴中央（|x_norm| 低于此值会整体挡住画面），再横向挪到画缘
# 成前景肩膀（±1 = 画面左右边缘，与 screen_side 归一化口径一致）。
FRAMING_OTS_EDGE_XNORM = 0.75
FRAMING_MAX_EYE_DIST = 28.0       # 拉远上限（与机位 clamp 的 posAbsMax=30 匹配）
FRAMING_STEP_FACTOR = 1.07        # 每次迭代机位后退步长（×1.07）
FRAMING_MAX_ITERS = 80
STAGE_REPAIR_MAX_PASSES = 3       # 站位碰撞守卫序列级不动点迭代上限（单趟
                                  # 「人-人→体块二查」顺序修复后残余碰撞重放
                                  # 收敛用；一般第 2 趟即达不动点）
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


def _frustum_tans(
    fov: float,
    aspect: float,
    margin: float = FRAMING_MARGIN,
) -> Tuple[float, float]:
    tan_v = math.tan(math.radians(max(float(fov), 1.0)) / 2.0) * margin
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


def camera_covers(
    camera: Dict[str, Any],
    points: Sequence[_POINT],
    aspect: float,
    margin: float = FRAMING_MARGIN,
) -> bool:
    """全部采样点是否都落在机位视锥内（含安全边）。margin=1.0 即不放宽的真实画框。"""
    basis = _camera_basis(camera["eye"], camera["target"])
    if basis is None:
        return False
    tan_v, tan_h = _frustum_tans(camera["fov"], aspect, margin)
    return all(_point_in_frustum(camera["eye"], basis, p, tan_v, tan_h) for p in points)


def covered_actor_count(
    camera: Dict[str, Any],
    actor_positions: Sequence[Tuple[float, float]],
    band: Tuple[float, float],
    aspect: float,
) -> int:
    """景别 band 完整入画（含安全边）的必须入画角色数——「构图成立」的唯一口径。

    主路径的「部分覆盖保留」（≥1 即保留原机位）与救援的停止条件都读这一个
    数。2026-11-25 之前救援按 visible_actor_count（躯干单点、真实画框）停在
    画缘细条，主路径却按 band 完整入画判「太远」再推近，同一镜每跑一次翻转
    一次（真机故事板18 分镜5：9 米 ↔ 4.5 米）。
    """
    count = 0
    for pos in actor_positions or []:
        if camera_covers(
            camera,
            band_sample_points(float(pos[0]), float(pos[1]), band),
            aspect,
        ):
            count += 1
    return count


# ---- 机位后退限位（挡视线的布景体块） ----

def _blocks_sight(block: Dict[str, Any], low: float, high: float) -> bool:
    """体块竖直区间 [y, y+h] 是否与视线高度带 [low, high] 相交。

    墙、高柜、隔断相交（挡视线）；地面、长凳、台面在视线下方，门楣、吊顶在
    上方，都不相交。
    """
    try:
        base = float(block.get("y") or 0.0)
        top = base + abs(float(block.get("h") or 0.0))
    except (TypeError, ValueError):
        return False
    return base < high and top > low


def retreat_limit_dist(
    target_xz: Tuple[float, float],
    horizontal_dir: Tuple[float, float],
    eye_y: float,
    target_y: float,
    stage_blocks: Sequence[Dict[str, Any]],
) -> Optional[float]:
    """机位沿视线水平反方向后退、视线被布景体块挡住前的最大水平后退量。

    eye(D) = target + horizontal_dir·D（D 自焦点量起，horizontal_dir 为
    焦点→机位的水平单位方向）。对每个挡视线体块求射线自焦点沿
    horizontal_dir 进入其 XZ 盒的入射距离 t0——eye 越过 t0 后「机位→焦点」
    线段必穿过它（穿墙 / 进柜 / 退到柜后）。取最小 t0 内缩
    RETREAT_WALL_CLEARANCE。焦点自身在体块内（限位 D 无济于事）、无体块或
    射线不进任何体块时返回 None（不限制，fail-open）。
    """
    tx, tz = float(target_xz[0]), float(target_xz[1])
    hx, hz = float(horizontal_dir[0]), float(horizontal_dir[1])
    low, high = (eye_y, target_y) if eye_y <= target_y else (target_y, eye_y)
    eps = ThreeSceneEntranceConstants.FLOAT_EPS
    clearance = ThreeSceneFramingConstants.RETREAT_WALL_CLEARANCE
    limit: Optional[float] = None
    for block in stage_blocks or ():
        if not isinstance(block, dict) or not _blocks_sight(block, low, high):
            continue
        try:
            min_x, max_x = float(block["min_x"]), float(block["max_x"])
            min_z, max_z = float(block["min_z"]), float(block["max_z"])
        except (KeyError, TypeError, ValueError):
            continue
        t_enter, t_exit = -math.inf, math.inf
        hit = True
        for origin, direction, lo, hi in (
            (tx, hx, min_x, max_x),
            (tz, hz, min_z, max_z),
        ):
            if abs(direction) < 1e-9:
                if origin < lo or origin > hi:
                    hit = False
                    break
                continue
            t1 = (lo - origin) / direction
            t2 = (hi - origin) / direction
            t_enter = max(t_enter, min(t1, t2))
            t_exit = min(t_exit, max(t1, t2))
        # 不相交，或焦点自己就在体块内（t_enter≤0<t_exit）：限位无意义
        if not hit or t_enter <= eps or t_enter > t_exit:
            continue
        candidate = t_enter - clearance
        if limit is None or candidate < limit:
            limit = candidate
    return limit


def _retreat_limit_for(
    target: _POINT,
    horizontal_dir: Tuple[float, float],
    eye_y: float,
    start_dist: float,
    stage_blocks: Sequence[Dict[str, Any]],
) -> Optional[float]:
    """后退限位（自焦点量起的水平距离）；不超过起始距离——原机位本来就在
    体块另一侧（模型把机位写在了墙外）时，限位只许停、不许把它往前挪。"""
    wall = retreat_limit_dist(
        (target[0], target[2]), horizontal_dir, eye_y, float(target[1]),
        stage_blocks,
    )
    if wall is None:
        return None
    return max(wall, start_dist)


# 机位已经在墙/门另一侧时，绕焦点搜索合法观察方向的候选旋转角（度）。
_CAMERA_WALL_SEARCH_ANGLES = (
    0.0, 20.0, -20.0, 40.0, -40.0, 60.0, -60.0,
    90.0, -90.0, 120.0, -120.0, 150.0, -150.0, 180.0,
)
_CAMERA_WALL_MIN_DIST = 0.75


def ensure_camera_clear_of_stage(
    camera: Dict[str, Any],
    stage_blocks: Sequence[Dict[str, Any]],
) -> Tuple[Dict[str, Any], str]:
    """把已经位于墙/门另一侧的机位拉回可视线一侧（通用，纯函数）。

    ``retreat_limit_dist`` 只限制继续后退，不会纠正「模型/orbit 把 eye 写到
    墙外」的既成事实。这里从 target→eye 射线求第一个挡视线高体块：若 eye 已
    越过它，先尝试绕 target 旋转观察方向（±20°/40°/…，保持原距离），选第一
    个能在墙前留下 ≥0.75m 距离的方向；都不行才沿原方向钳到墙前。

    返回 ``(camera, note)``：未调整时 note 为空。target/fov/eye_y 保持不变。
    """
    if not isinstance(camera, dict) or not stage_blocks:
        return camera, ""

    def _xyz(value: Any) -> Tuple[float, float, float]:
        if isinstance(value, dict):
            return float(value["x"]), float(value["y"]), float(value["z"])
        return float(value[0]), float(value[1]), float(value[2])

    try:
        raw_eye = camera["eye"]
        eye = _xyz(raw_eye)
        target = _xyz(camera["target"])
    except (KeyError, IndexError, TypeError, ValueError):
        return camera, ""
    dx, dz = eye[0] - target[0], eye[2] - target[2]
    distance = math.hypot(dx, dz)
    if distance <= 1e-6:
        return camera, ""
    hx, hz = dx / distance, dz / distance

    def _wall_limit(ux: float, uz: float) -> Optional[float]:
        return retreat_limit_dist(
            (target[0], target[2]), (ux, uz),
            eye[1], target[1], stage_blocks,
        )

    wall = _wall_limit(hx, hz)
    if wall is None or distance <= wall + 1e-6:
        return camera, ""

    # 优先「仍能保持 ≥80% 原距离」的方向（避免中景被墙逼成特写），同档取
    # 偏转最小者；若都做不到，再在所有可行方向里取距离最大的。
    preferred_min = max(_CAMERA_WALL_MIN_DIST, distance * 0.8)
    best: Optional[Tuple[Tuple[bool, float, float], float, float, float, float]] = None
    for angle in _CAMERA_WALL_SEARCH_ANGLES:
        radians = math.radians(angle)
        cos_a, sin_a = math.cos(radians), math.sin(radians)
        ux = hx * cos_a - hz * sin_a
        uz = hx * sin_a + hz * cos_a
        direction_wall = _wall_limit(ux, uz)
        candidate_dist = distance if direction_wall is None else min(distance, direction_wall)
        if candidate_dist < _CAMERA_WALL_MIN_DIST:
            continue
        score = (candidate_dist >= preferred_min, -abs(angle), candidate_dist)
        if best is None or score > best[0]:
            best = (score, angle, ux, uz, candidate_dist)
    if best is not None:
        _score, angle, ux, uz, candidate_dist = best
        new_eye = (
            target[0] + ux * candidate_dist,
            eye[1],
            target[2] + uz * candidate_dist,
        )
        shifted = dict(camera)
        shifted["eye"] = (
            {"x": new_eye[0], "y": new_eye[1], "z": new_eye[2]}
            if isinstance(raw_eye, dict) else new_eye
        )
        note = (
            "原机位位于墙/门另一侧（视线穿过高体块），"
            + (f"已绕焦点旋转 {angle:+.0f}°" if angle else "已拉回体块前")
            + f"并调整到距焦点 {candidate_dist:.2f} 米的可视线位置"
        )
        return shifted, note

    # 所有绕行方向都没有足够空间：沿原方向钳到墙前（可能较近），至少不再穿墙。
    candidate_dist = max(min(distance, wall), 0.35)
    new_eye = (target[0] + hx * candidate_dist, eye[1], target[2] + hz * candidate_dist)
    shifted = dict(camera)
    shifted["eye"] = (
        {"x": new_eye[0], "y": new_eye[1], "z": new_eye[2]}
        if isinstance(raw_eye, dict) else new_eye
    )
    return shifted, (
        "原机位位于墙/门另一侧，且周围没有足够绕行空间；"
        f"已沿原视线钳到距焦点 {candidate_dist:.2f} 米处，请在 3D 编辑器核对构图"
    )


# 躯干代表点高度（米）：与前端 web/js/storyboard/spatial_camera_edit.js
# cameraSeesActors 的空景诊断口径一致（dx=x-ex, dy=1.1-ey, dz=z-ez）。
VISIBILITY_TORSO_Y = 1.1


def visible_actor_count(
    camera: Dict[str, Any],
    actor_positions: Sequence[Tuple[float, float]],
    aspect: float = DEFAULT_FRAMING_ASPECT,
) -> int:
    """机位视锥内可见的躯干点数（「整镜 0 人可见」不变量口径）。

    每角色取躯干代表点 (x, 1.1, z) 单点、无余量——tan = tan(fov/2)、
    tan_h = tan × aspect（与前端 cameraSeesActors 同公式，两侧同步义务
    同 _frustum_tans 既有镜像惯例）；近深复用 FRAMING_MIN_DEPTH（比前端
    的 vz>=-1e-6 略保守，方向正确：宁可多判不可见多救援）。
    注意与「完整入画」（band 四角 + FRAMING_MARGIN 余量）是两个口径：
    本函数只服务「至少一人躯干可见」不变量与诊断，不改动 band 修复
    几何（scene_3d_world_binding_design.md §2.2）。
    """
    basis = _camera_basis(camera["eye"], camera["target"])
    if basis is None:
        return 0
    tan_v = math.tan(math.radians(max(float(camera["fov"]), 1.0)) / 2.0)
    tan_h = tan_v * max(float(aspect), 1e-3)
    count = 0
    for pos in actor_positions or []:
        point = (float(pos[0]), VISIBILITY_TORSO_Y, float(pos[1]))
        if _point_in_frustum(camera["eye"], basis, point, tan_v, tan_h):
            count += 1
    return count


# ---- 机位修复 ----

def repair_camera_framing(
    camera: Dict[str, Any],
    actor_positions: Sequence[Tuple[float, float]],
    band: Tuple[float, float],
    aspect: float = DEFAULT_FRAMING_ASPECT,
    shot_type: Any = None,
    visibility_rescue: Optional[Dict[str, Any]] = None,
    stage_blocks: Sequence[Dict[str, Any]] = (),
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """按景别区间修复机位；返回 (新机位|None, 修复详情)。主路径见
    _repair_framing_main_path；本函数负责两处「整镜空景」分流：

    - 入口：visibility_rescue 非空（{'aspect': 画幅, 'names': 角色名表}）且
      当前机位是空景 → 直接走 _rescue_camera_framing（P0-B，
      scene_3d_world_binding_design.md §2.2）。
    - 出口：主路径产物反而是空景（重瞄 + 触顶/到墙后全员出画）→ 对产物
      再走一次救援，不落库空景。救援与下一轮守卫看到这台机位时做的完全
      相同，同一输入每轮结果一致（幂等）。

    「空景」= 躯干可见数（visible_actor_count）为 0 **且** 完整入画角色数
    （covered_actor_count）为 0。只看躯干点会误伤紧特写：只拍到头肩时
    躯干点 (y=1.1) 本来就在画框下方，band 却完整入画——这不是空景，不动。

    visibility_rescue 为 None / 空表时不分流，行为与 P0-B 之前一致——
    部分覆盖保留、过远推进、景别上限触顶即停等既有拍板语义全部不动。
    stage_blocks：本镜布景体块（parse_stage_blocks 产物），只用于后退限位
    （retreat_limit_dist）；拿不到传空 = 不限制（fail-open）。
    """
    positions = [(float(x), float(z)) for x, z in actor_positions or []]
    if not positions:
        return None, {
            "changed": False, "aimed": False, "retarget_y": False, "capped": False,
        }
    rescue = visibility_rescue or {}

    def _frame_empty(cam: Dict[str, Any]) -> bool:
        return (
            visible_actor_count(cam, positions, rescue_aspect) == 0
            and covered_actor_count(cam, positions, band, rescue_aspect) == 0
        )

    if rescue:
        rescue_aspect = float(rescue.get("aspect") or aspect)
        rescue_ctx = {
            "names": [str(name) for name in (rescue.get("names") or [])],
            "stage_blocks": stage_blocks,
        }
        if _frame_empty(camera):
            # 函数内复探是防御性冗余（调用方已探过；OTS 救援时本名单是
            # 剔除贴肩者后的幸存者，可见数只会更小）。
            return _rescue_camera_framing(
                camera, positions, band, rescue_aspect,
                shot_type=shot_type, **rescue_ctx,
            )
    else:
        rescue_aspect = aspect
    new_cam, info = _repair_framing_main_path(
        camera, positions, band, aspect, shot_type, stage_blocks=stage_blocks,
    )
    if rescue and new_cam is not None and _frame_empty(new_cam):
        return _rescue_camera_framing(
            new_cam, positions, band, rescue_aspect,
            shot_type=shot_type, **rescue_ctx,
        )
    return new_cam, info


def _repair_framing_main_path(
    camera: Dict[str, Any],
    positions: List[Tuple[float, float]],
    band: Tuple[float, float],
    aspect: float,
    shot_type: Any = None,
    stage_blocks: Sequence[Dict[str, Any]] = (),
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """景别取景主路径（调用方 repair_camera_framing）。修复动作：

    1. 必须入画角色完全在视锥外时，焦点水平对准角色质心（否则保留原构图）；
    2. 焦点高度对准景别区间中心；
    3. 机位保持高度与水平角度沿视线反方向后退（只拉远不推近），直到区间
       完整入画；达到景别上限 / 后退限位（墙）仍未覆盖时返回最远机位
       （严格优于原机位）。
    4. 过远推进（双边守卫的另一半）：band 完整入画但人物在画面中的高度
       占比低于该景别的最低要求（如「中景」被 6.5 米机位拍成全景）时，
       沿视线推近到占比达标。只对明确分镜（特写/近景/中景）生效——全景/
       远景本就要求人小，不推进；shot_type 未提供或未知时不检查。推进受
       完整入画保护：推近后只要有人出画就停在上一个仍全员入画的位置
       （一步都推不动则视为无需修复）——否则推出来的机位下一轮又被判
       「0 人可见」救援回去，每轮翻转。
    """
    info: Dict[str, Any] = {"changed": False, "aimed": False, "retarget_y": False, "capped": False}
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
                # 迭代到占比达标或达到最近距离下限。每一步都必须仍全员完整
                # 入画——用不放宽的真实画框判（FRAMING_PUSH_GUARD_MARGIN），
                # 比入画判定的 1.12 放宽视锥多留一圈回滞带：落库 setCamera
                # 只留两位小数，卡线的机位下一轮读回来会漂到画外。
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
                accepted = 0
                for _ in range(FRAMING_MAX_ITERS):
                    step = max(new_dist * FRAMING_PUSH_STEP_FACTOR, FRAMING_MIN_EYE_DIST)
                    step_probe = {"eye": (target[0] - hx * step, eye_y, target[2] - hz * step),
                                  "target": target, "fov": fov}
                    if not camera_covers(
                        step_probe, old_points, aspect, margin=FRAMING_PUSH_GUARD_MARGIN,
                    ):
                        break
                    if step <= FRAMING_MIN_EYE_DIST:
                        info["capped"] = True
                    new_dist = step
                    probe = step_probe
                    accepted += 1
                    cover_h = 2.0 * new_dist * tan_v_raw
                    if band_h / cover_h >= min_fill:
                        break
                if not accepted:
                    # 一步都推不动（再近就有人出画）：机位偏远但构图完整，保留原机位
                    info["changed"] = False
                    info.pop("pushed", None)
                    info["push_blocked"] = True
                    return None, info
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
    if covered_actor_count({"eye": eye, "target": target, "fov": fov}, positions, band, aspect) >= 1:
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
    # 后退限位：视线被墙/高柜挡住处即停（原机位已越过限位时 = 起始距离，不再后退）
    wall_limit = _retreat_limit_for(target, (hx, hz), eye_y, dist, stage_blocks)
    while True:
        dist *= FRAMING_STEP_FACTOR
        if max_dist is not None and dist > max_dist:
            dist = max_dist
            info["capped"] = True
            info["capped_by_shot_type"] = True
            probe = {"eye": (target[0] + hx * dist, eye_y, target[2] + hz * dist),
                     "target": target, "fov": fov}
            break
        if wall_limit is not None and dist > wall_limit:
            # 已到墙内侧：仍未全员入画则接受部分出画，不把机位推出房间
            dist = wall_limit
            info["capped"] = True
            info["wall_limited"] = True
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


def _rescue_camera_framing(
    camera: Dict[str, Any],
    positions: Sequence[Tuple[float, float]],
    band: Tuple[float, float],
    aspect: float,
    shot_type: Any = None,
    names: Sequence[str] = (),
    stage_blocks: Sequence[Dict[str, Any]] = (),
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """「整镜 0 人可见」救援：以「至少一人完整入画」为停止条件沿视线后退。

    与 repair_camera_framing 主路径的差别（P0-B，scene_3d_world_binding_
    design.md §2.2；仅由 repair_camera_framing 在整镜空景时分流进入）：
    - 不做「部分覆盖保留」（0 人可见时机位已无可看主体，保留语义失效）与
      「过远推进」（推近只会更看不到）；
    - 后退停止条件 = covered_actor_count ≥ 1（至少一名必须入画角色 band
      完整入画）——与主路径「部分覆盖保留」同一口径，救援产物下一轮守卫
      才会原样接受。此前按「躯干单点可见」停在画缘细条，下一轮被判太远
      推近，每轮翻转（2026-11-25 真机故事板18 分镜5）；
    - 景别上限 SHOT_TYPE_MAX_DIST 触顶后**不停止**——继续放宽后退直到
      有人完整入画或全局上限 FRAMING_MAX_EYE_DIST（不变量「至少一人可见」
      优先于景别距离语义；真实成片景别走 shot_type 文字提示词、不消费
      setCamera，放宽后退不破坏成片）；
    - 后退不越过挡视线的布景体块（retreat_limit_dist，墙/高柜）。到墙或
      退满仍无人完整入画 → 焦点改为对准离原焦点最近的一名角色（只拍他，
      其余角色在画外）重探一轮；仍不成立 → info['rescue_failed']=True
      （error 诊断）。
    names：与 positions 对齐的角色名表（诊断文案用）；stage_blocks：本镜
    布景体块（拿不到 = 不限位，fail-open）。
    """
    info: Dict[str, Any] = {
        "changed": True, "rescue": True, "aimed": False, "retarget_y": False, "capped": False,
    }
    eye = tuple(float(v) for v in camera["eye"])
    target = tuple(float(v) for v in camera["target"])
    fov = float(camera["fov"])
    old_dist = math.dist(eye, target)
    positions = [(float(x), float(z)) for x, z in positions or []]
    if not positions:
        info["changed"] = False
        return None, info
    max_dist = SHOT_TYPE_MAX_DIST.get(
        extract_shot_type(shot_type) if shot_type is not None else None
    )
    eye_y = max(eye[1], 0.05)

    def _finish(cam: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
        info["old_dist"] = round(old_dist, 2)
        info["new_dist"] = round(math.dist(cam["eye"], cam["target"]), 2)
        return cam, info

    def _holds(cam: Dict[str, Any]) -> bool:
        return covered_actor_count(cam, positions, band, aspect) >= 1

    def _aim_direction(focus: _POINT) -> Tuple[float, float, float]:
        """焦点→机位的水平单位方向 (hx, hz) 与水平距离（正俯/正仰退化沿用
        原视线三维方向）。"""
        direction = (eye[0] - focus[0], eye[2] - focus[2])
        horizontal_len = math.hypot(direction[0], direction[1])
        if horizontal_len < 1e-3:
            vec = (eye[0] - focus[0], eye[1] - focus[1], eye[2] - focus[2])
            length = math.sqrt(sum(v * v for v in vec)) or 1.0
            direction = (vec[0] / length, vec[2] / length)
            horizontal_len = math.hypot(direction[0], direction[1]) or 1.0
        return direction[0] / horizontal_len, direction[1] / horizontal_len, horizontal_len

    def _pullback(focus: _POINT, hx: float, hz: float, start_dist: float) -> bool:
        """沿 (hx, hz) 后退到至少一人完整入画；景别上限触顶后继续放宽，
        但不越过挡视线的体块。

        触顶（probe_dist 越过 SHOT_TYPE_MAX_DIST）后才成立 →
        info['rescue_relaxed']=True（触顶语义：上限 X 米后画面内无角色，
        放宽后退保证主体可见）；中途（未触顶）成立 → False（走普通修复
        诊断）。到墙 / 退满仍不成立 → False（info['capped']=True）。
        """
        nonlocal probe
        touched_cap = False
        dist = start_dist
        wall_limit = _retreat_limit_for(focus, (hx, hz), eye_y, dist, stage_blocks)
        for _ in range(FRAMING_MAX_ITERS):
            dist *= FRAMING_STEP_FACTOR
            probe_dist = dist
            if max_dist is not None and dist > max_dist:
                # 触顶只做标记不钳制——救援语义：景别上限触顶后**继续**
                # 放宽后退（钳回触顶点会永远停在原地，0 人可见永不解除）。
                touched_cap = True
            at_wall = wall_limit is not None and probe_dist > wall_limit
            if at_wall:
                probe_dist = wall_limit
                info["wall_limited"] = True
            if probe_dist > FRAMING_MAX_EYE_DIST:
                probe_dist = FRAMING_MAX_EYE_DIST
            probe = {"eye": (focus[0] + hx * probe_dist, eye_y, focus[2] + hz * probe_dist),
                     "target": focus, "fov": fov}
            if _holds(probe):
                info["rescue_relaxed"] = touched_cap
                return True
            if at_wall or probe_dist >= FRAMING_MAX_EYE_DIST:
                info["capped"] = True
                return False
        info["capped"] = True
        return False

    # 1) 必须入画角色整体在视锥外 → 焦点水平对准质心（与主路径 aimed 同几何）；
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
    # 2) 焦点高度对准景别区间中心（与主路径一致）
    band_center = (band[0] + band[1]) / 2.0
    if abs(target[1] - band_center) > 0.05:
        target = (target[0], band_center, target[2])
        info["retarget_y"] = True

    probe = {"eye": eye, "target": target, "fov": fov}
    if _holds(probe):
        # aimed/焦点对齐已让主体完整入画：无需后退（未触顶，非 relaxed）
        info["rescue_aimed_only"] = True
        return _finish(probe)

    # 3) 沿视线水平反方向后退（保持机位高度与水平拍摄角度）
    hx, hz, horizontal_len = _aim_direction(target)
    if not _pullback(target, hx, hz, max(horizontal_len, FRAMING_MIN_EYE_DIST)):
        # 到墙 / 退满仍无人完整入画：焦点改为离**原焦点**最近的一名角色
        # （只拍他，其余在画外）重探一轮。按原焦点而不是重瞄后的质心选人：
        # 原焦点是模型认定的「这一镜真正要拍的东西」，离它最近的角色就是
        # 这一镜的主体。
        origin_focus = (float(camera["target"][0]), float(camera["target"][2]))
        nearest_index = min(
            range(len(positions)),
            key=lambda i: math.hypot(
                positions[i][0] - origin_focus[0], positions[i][1] - origin_focus[1],
            ),
        )
        nearest = positions[nearest_index]
        target = (nearest[0], target[1], nearest[1])
        info["rescue_retarget"] = True
        if nearest_index < len(names):
            info["rescue_focus_name"] = names[nearest_index]
        probe = {"eye": eye, "target": target, "fov": fov}
        if _holds(probe):
            info["rescue_retargeted"] = True
            return _finish(probe)
        # target 变了视线就变了：重算后退方向再探一轮
        hx, hz, horizontal_len = _aim_direction(target)
        if _pullback(target, hx, hz, max(horizontal_len, FRAMING_MIN_EYE_DIST)):
            info["rescue_retargeted"] = True
        else:
            info["rescue_failed"] = True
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

def _repair_code_sequence_once(
    items: Sequence[Dict[str, Any]],
    seed_codes: Sequence[Any] = (),
    stage_blocks: Sequence[Dict[str, Any]] = (),
    stage_diagnose_only: bool = False,
) -> List[Dict[str, Any]]:
    """单趟顺序守卫（repair_code_sequence 的一次迭代）；语义见外层 docstring。"""
    state: Dict[str, Tuple[float, float]] = {}
    prop_state: Dict[str, Tuple[float, float]] = {}
    prop_warn_keys: set = set()
    pose_state: Dict[str, float] = {}   # 链姿态（体块碰撞站立判定用）
    facing_state: Dict[str, float] = {}  # 链朝向（持握前伸判定用）
    hold_state: Dict[str, Tuple[str, str]] = {}  # 链持握（持握前伸判定用）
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
        apply_actor_pose_events(pose_state, seed_text)
        apply_actor_facing_events(facing_state, seed_text)
        apply_prop_hold_events(hold_state, seed_text)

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
        apply_actor_pose_events(pose_state, code)
        apply_actor_facing_events(facing_state, code)
        apply_prop_hold_events(hold_state, code)

        # 逐镜体块：item['stage_blocks'] 优先（跨场景段每镜对应 location），
        # 缺省用序列级 stage_blocks。
        item_blocks = (item or {}).get("stage_blocks")
        blocks = item_blocks if item_blocks is not None else stage_blocks

        # 站位碰撞守卫：先修站位（修复位置写回链状态，后续镜继承修复结果）。
        # 不根据景别词或背位词改写 setCamera，机位以模型写出的为准。
        code, collision_diagnostics, actor_fixes = repair_collision_step(
            code, state, prop_state, shot_ref, prop_warn_keys,
            stage_blocks=blocks or (),
            pose_state=pose_state,
            stage_diagnose_only=stage_diagnose_only,
            facing_state=facing_state,
            hold_state=hold_state,
        )
        state.update(actor_fixes)
        diagnostics.extend(collision_diagnostics)
        results.append({
            "code": code,
            "diagnostics": diagnostics,
            "changed": any(
                d["code"] == DIAG_ACTORS_REPAIRED
                or (not stage_diagnose_only and d["code"] == DIAG_ACTOR_IN_STAGE)
                for d in diagnostics
            ),
        })
    return results


def repair_code_sequence(
    items: Sequence[Dict[str, Any]],
    aspect: float = DEFAULT_FRAMING_ASPECT,
    seed_codes: Sequence[Any] = (),
    stage_blocks: Sequence[Dict[str, Any]] = (),
    stage_diagnose_only: bool = False,
) -> List[Dict[str, Any]]:
    """按镜头顺序做站位碰撞守卫；返回与 items 等长的修复结果。

    items: [{'code': three_scene_code, 'shot_ref': 诊断定位用}]。
    调用方仍可能传入 shot_type、in_frame_names、scene_text，本函数不读取它们，
    也不据此改写 setCamera。
    seed_codes: 跨段链头（上游尾镜代码），只贡献链状态不参与修复。
    stage_blocks: 本序列共用的 makeStage 体块（parse_stage_blocks 产物，
        2026-11-21 体块碰撞守卫输入：站立角色嵌家具自动挪出）；逐镜体块
        不同的跨场景段用 item['stage_blocks'] 覆盖（优先于本参数）。缺省
        空 → 体块守卫整体跳过，行为与既有版本逐字节一致（fail-open）。
    stage_diagnose_only: True 时体块守卫只出诊断不改坐标（预览口径）。
    返回: [{'code': 修复后代码（未变则原样）, 'diagnostics': [...], 'changed': bool}]

    不动点迭代（2026-12-01 故事板8 单趟不收敛案）：单趟内「人-人推开 →
    体块二查」之后不再重查人-人，且本镜改写会改变下游镜的继承链状态——
    单趟输出再重放一遍仍可能有残余碰撞（程婉被端墙二次挪走后与韩露间距
    再度越线）。写回模式（非 diagnose_only）按趟重放至无改动（不动点）或
    STAGE_REPAIR_MAX_PASSES 上限；诊断跨趟累积（按 code+message+shot_ref
    去重），changed 为任一趟改动的并集。diagnose_only 单趟即返回（不改
    代码，重放无意义）。

    changed 口径（2026-12-04 道具-only 修复丢失案）：内层 result.changed
    （collision_actors_repaired / collision_actor_in_stage 诊断驱动）与
    「代码与输入不同」任一为真即置位——道具重合偏移
    （collision_prop_relocated）等只改代码不出站位诊断的修复，旧口径
    changed=False 但 code 已变，消费端（拆分落库 script_split_engine /
    预览 api.storyboard / 转换 api.storyboard_conversion）按 changed
    决定采纳与否，修复代码被静默丢弃。
    """
    # 签名保留 aspect：拆分和预览仍传入画幅。本函数不再按画幅或景别改机位。
    del aspect
    max_passes = 1 if stage_diagnose_only else STAGE_REPAIR_MAX_PASSES
    current_items = list(items or [])
    aggregated: List[List[Dict[str, Any]]] = [[] for _ in current_items]
    seen_messages: List[set] = [set() for _ in current_items]
    changed_any = [False] * len(current_items)
    results: List[Dict[str, Any]] = []
    for _ in range(max_passes):
        results = _repair_code_sequence_once(
            current_items,
            seed_codes=seed_codes,
            stage_blocks=stage_blocks,
            stage_diagnose_only=stage_diagnose_only,
        )
        round_changed = False
        next_items: List[Dict[str, Any]] = []
        for index, (item, result) in enumerate(zip(current_items, results)):
            for diag in result.get("diagnostics") or []:
                key = (str(diag.get("code") or ""),
                       str(diag.get("message") or ""),
                       str(diag.get("shot_ref") or ""))
                if key in seen_messages[index]:
                    continue
                seen_messages[index].add(key)
                aggregated[index].append(diag)
            if result.get("changed"):
                changed_any[index] = True
            new_code = result.get("code")
            if new_code != (item or {}).get("code"):
                # 代码被改写即视为已修复（含道具重合偏移等不出站位诊断的
                # 修复）——否则消费端按 changed=False 丢弃新代码
                round_changed = True
                changed_any[index] = True
                item = {**(item or {}), "code": new_code}
            next_items.append(item)
        current_items = next_items
        if not round_changed or stage_diagnose_only:
            break
    return [
        {
            "code": (item or {}).get("code"),
            "diagnostics": aggregated[index],
            "changed": changed_any[index],
        }
        for index, item in enumerate(current_items)
    ]


DIAG_FRAMING_REPAIRED = "framing_repaired"
DIAG_EMBEDDED_ACTOR_PUSHED = "framing_embedded_actor_pushed"


def _push_embedded_actors_off_lens(
    code: str,
    camera: Dict[str, Any],
    names: Sequence[str],
    state: Dict[str, Tuple[float, float]],
    aspect: float,
) -> Tuple[str, List[str]]:
    """镜头嵌入人物修复：把距机位 < FRAMING_OTS_EMBEDDED_DIST 的角色推离镜头。

    沿「机位→角色」水平方向推到 FRAMING_OTS_PUSH_DIST（严格留在 OTS 带内，
    下一轮守卫按前景肩膀幂等跳过）；推后若仍在视轴中央（|x_norm| <
    FRAMING_OTS_EDGE_XNORM，会整体挡住画面），再沿相机 x 轴横向挪到画缘，
    成前景肩膀构图。横向侧别取角色既有横向偏移的符号，恰在视轴上时取画面
    右侧（确定性，不用随机）。方向退化（角色与机位同点）时该角色原样保留
    （fail-open）。返回 (新代码, 诊断消息列表)；写回用增量 moveActor
    （insert_move_actor_before_camera，与碰撞守卫同形态），不改朝向与姿态。
    """
    messages: List[str] = []
    try:
        eye = tuple(float(v) for v in camera["eye"])
        target = tuple(float(v) for v in camera["target"])
        fov = float(camera["fov"])
    except (TypeError, ValueError):
        return code, messages
    basis = _camera_basis(eye, target)
    if basis is None:
        return code, messages
    x_axis, _y_axis, z_axis = basis
    tan_h = math.tan(math.radians(max(fov, 1.0)) / 2.0) * max(float(aspect), 1e-3)
    pushed: List[str] = []
    for name in names:
        pos = state.get(name)
        if pos is None:
            continue
        dx, dz = pos[0] - eye[0], pos[1] - eye[2]
        dist = math.hypot(dx, dz)
        if dist < 1e-6:
            continue  # 与机位同点方向退化，不推（fail-open）
        ux, uz = dx / dist, dz / dist
        nx = eye[0] + ux * FRAMING_OTS_PUSH_DIST
        nz = eye[2] + uz * FRAMING_OTS_PUSH_DIST
        # 画缘检查（投影口径与 screen_side 同：x_norm = tan(横向偏角)/tan_h）
        lateral = (nx - eye[0]) * x_axis[0] + (nz - eye[2]) * x_axis[2]
        forward = -((nx - eye[0]) * z_axis[0] + (nz - eye[2]) * z_axis[2])
        if forward > 0.3:
            x_norm = (lateral / forward) / tan_h
            if abs(x_norm) < FRAMING_OTS_EDGE_XNORM:
                sign = 1.0 if lateral >= 0 else -1.0
                want = sign * FRAMING_OTS_EDGE_XNORM * forward * tan_h
                nx += x_axis[0] * (want - lateral)
                nz += x_axis[2] * (want - lateral)
        new_code = insert_move_actor_before_camera(code, name, nx, nz)
        if new_code == code:
            continue
        code = new_code
        pushed.append(name)
    if pushed:
        messages.append(
            f"镜头嵌入人物：{'、'.join(pushed)} 距机位不足 {FRAMING_OTS_EMBEDDED_DIST} 米"
            f"（贴在镜头前、遮挡画面），已推离到 {FRAMING_OTS_PUSH_DIST} 米前景位，"
            f"请到 3D 编辑器核对构图"
        )
    return code, messages


def _scene_requires_stand(scene_text: Any) -> bool:
    """本镜文字是否明确要求站姿（含「站/起身」且没有「坐/蹲」冲突词）。

    只处理无歧义文本；「坐下又站起」这类同时含坐/蹲的描述保持 fail-open，
    避免把刻意的坐姿镜头误改成站姿。
    """
    text = str(scene_text or "")
    if not text:
        return False
    if "坐" in text or "蹲" in text:
        return False
    return "站" in text or "起身" in text


def repair_framing_sequence(
    items: Sequence[Dict[str, Any]],
    aspect: float = DEFAULT_FRAMING_ASPECT,
    seed_codes: Sequence[Any] = (),
) -> List[Dict[str, Any]]:
    """按镜头顺序做景别取景守卫（链重放 + 逐镜 repair_camera_framing）。

    与 repair_code_sequence（站位碰撞）并列：碰撞先修站位，本函数在其结果
    之后跑，只按景别 band 修机位（焦点高度对准 band 中心、必要时后退）。
    items: [{'code': **碰撞修复后**的 three_scene_code, 'shot_type': 景别,
             'in_frame_names': 必须入画角色名, 'shot_ref': 定位用,
             'stage_blocks': 本镜布景体块（可选，parse_stage_blocks 产物，
             只用于后退限位；缺省不限制）}]；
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
        original_code = code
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
        # 姿态连续性：moveActor 不写 pose 会继承前镜。前镜坐着、本镜描述已明确
        # 站起时，LLM 常漏写 pose:1——守卫会把坐姿 band 误当成正确区间（真机
        # 2026-12-03 故事板3 分镜4/5：pose 0.55 继承到站立书写镜，target 0.62
        # 被判合理，3D 截图只剩裁切半身）。先按无歧义的「站/起身」文本纠正。
        if _scene_requires_stand((item or {}).get("scene_text")):
            pose_fixed: List[str] = []
            for actor_name in matched:
                if actor_name not in state or pose_state.get(actor_name, 1.0) >= 0.9:
                    continue
                ax, az = state[actor_name]
                new_code = rewrite_actor_call(code, actor_name, ax, az, pose=1.0)
                if new_code == code:
                    # 本镜没有该角色调用（站位继承自前镜）：补一条带 pose 的增量
                    new_code = insert_move_actor_before_camera(
                        code, actor_name, ax, az, pose=1.0)
                if new_code != code:
                    code = new_code
                    pose_fixed.append(actor_name)
            if pose_fixed:
                parsed = parse_three_code(code)
                state.update(parsed["actors"])
                pose_state.update(parse_actor_poses(code))
                chain[-1] = code
                camera = parsed.get("camera") or camera
                diagnostics.append({
                    "code": "stance_pose_reset_to_stand",
                    "severity": "info",
                    "message": (
                        f"本镜描述明确为站姿，但 {'、'.join(pose_fixed)} 继承了前镜"
                        "坐/蹲姿态；已补 pose:1 并按站姿校验景别"
                    ),
                    "shot_ref": shot_ref,
                })
        # 镜头嵌入人物（OTS 豁免的下限，2026-11-28 板23 分镜3）：豁免的前提是
        # 「贴机位角色只占画面边缘的前景肩膀」；角色贴到镜头上时前提不成立
        # （真机 0.21m，人偶占满 3D 截图，构图指令还把人标成「画面外」）。
        # 先把嵌入角色推离到前景位，再走既有的 OTS / band 判定。
        if camera:
            embedded = [
                name for name in matched
                if name in state
                and math.hypot(
                    state[name][0] - float(camera["eye"][0]),
                    state[name][1] - float(camera["eye"][2]),
                ) < FRAMING_OTS_EMBEDDED_DIST
            ]
            if embedded:
                code, push_messages = _push_embedded_actors_off_lens(
                    code, camera, embedded, state, aspect,
                )
                for message in push_messages:
                    diagnostics.append({
                        "code": DIAG_EMBEDDED_ACTOR_PUSHED,
                        "severity": "warning",
                        "message": message,
                        "shot_ref": shot_ref,
                    })
                if code != original_code:
                    parsed = parse_three_code(code)
                    state.update(parsed["actors"])
                    chain[-1] = code
                    camera = parsed.get("camera") or camera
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
        # —— P0-B「整镜空景」前置探测（scene_3d_world_binding_design.md
        # §2.2）——口径：躯干点 y=1.1、无余量（visible_actor_count，与前端
        # cameraSeesActors 同公式）。≥1 → 一切维持现状（OTS 贴肩豁免、部分
        # 覆盖保留等 2026-11-17 拍板语义全部不动）；==0 → 贴肩者剔除出
        # band 名单（前景肩膀语义保留，不纳入 band），剩余（或全员）交给
        # repair_camera_framing 判定：既无躯干可见也无人完整入画才算空景、
        # 才进救援后退——宁破坏贴肩构图不出空景；band 已完整入画（紧特写
        # 只拍到头肩）则原样保留。
        positions = [state[name] for name in matched if name in state]
        rescue_enabled = bool(positions) and visible_actor_count(
            camera, positions, aspect,
        ) == 0
        if rescue_enabled:
            survivors = [
                name for name in matched
                if name not in ots_excluded and name in state
            ]
            band_names = survivors or matched
        else:
            band_names = matched
        if ots_excluded and not rescue_enabled:
            diagnostics.append({
                "code": "framing_ots_skipped",
                "severity": "info",
                "message": (
                    f"越肩镜头：{('、'.join(ots_excluded))} 距机位不足 "
                    f"{FRAMING_OTS_NEAR_DIST} 米（前景肩膀），保留原机位不做取景修复"
                ),
                "shot_ref": shot_ref,
            })
            # 本轮若已推离嵌入角色（代码被改写），即使机位保留也要把新代码写回
            results.append({"code": code, "diagnostics": diagnostics,
                            "changed": code != original_code})
            continue
        band_list = [(name, state[name]) for name in band_names if name in state]
        positions = [pos for _, pos in band_list]
        if not positions:
            results.append({"code": code, "diagnostics": diagnostics,
                            "changed": code != original_code})
            continue
        band = framing_band((item or {}).get("shot_type"))
        # pose 感知 band：蹲/坐人偶的实际身高按 pose 比例缩小，站姿尺子
        # 会把蹲姿焦点 1.5（胸高）误判为「已入画」（真机案例分镜7：近景
        # 笑脸特写，焦点 1.5 对蹲姿头 1.08 过高，PiP 人物偏小偏下）。
        # 多角色取最小 pose——最低的必须入画角色决定区间下缘，保守正确。
        # 只缩放守卫的检查区间数字，人偶渲染（GLB 骨骼真蹲）不动。
        matched_poses = [pose_state.get(name, 1.0) for name, _ in band_list]
        pose_scale = min(matched_poses) if matched_poses else 1.0
        pose_scale = min(max(pose_scale, 0.4), 1.0)
        band = (band[0] * pose_scale, band[1] * pose_scale)
        # 救援上下文恒传：入口分流仍只看「整镜 0 人可见」（rescue_enabled），
        # 另外兜住主路径产出空景的情形（见 repair_camera_framing 出口分流）。
        new_cam, info = repair_camera_framing(
            camera, positions, band, aspect, shot_type=(item or {}).get("shot_type"),
            visibility_rescue={"aspect": aspect, "names": [name for name, _ in band_list]},
            stage_blocks=(item or {}).get("stage_blocks") or (),
        )
        if new_cam is None:
            results.append({"code": code, "diagnostics": diagnostics,
                            "changed": code != original_code})
            continue
        # 无 orbit 的镜头同样可能由 LLM/对话把 eye 写到墙后；取景 band 修复
        # 只限制后退，不主动拉回，这里统一补一道穿墙纠正。
        new_cam, camera_wall_note = ensure_camera_clear_of_stage(
            new_cam, (item or {}).get("stage_blocks") or ())
        if camera_wall_note:
            diagnostics.append({
                "code": "camera_wall_clamped",
                "severity": "warning",
                "message": camera_wall_note,
                "shot_ref": shot_ref,
            })
        new_code = rewrite_set_camera(code, new_cam)
        shot_label = (item or {}).get("shot_type") or ""
        wall_note = "（已到墙体）" if info.get("wall_limited") else ""
        if info.get("rescue_failed"):
            # 救援到墙 / 退满（FRAMING_MAX_EYE_DIST）仍无人完整入画：error
            # 诊断 + 落库最远机位（严格优于原机位），修不动由预览诊断面板兜底提示
            diagnostics.append({
                "code": "framing_no_actor_in_frame",
                "severity": "error",
                "message": (
                    f"0 人可见救援失败：沿视线后退至 {info.get('new_dist')} 米"
                    f"{'、被场景墙体挡住' if info.get('wall_limited') else '上限'}"
                    f"仍无必须入画角色完整入画（站位离机位过近或全部在相机后方等极端形态），"
                    f"已保留最远机位，请到 3D 编辑器手动调整"
                ),
                "shot_ref": shot_ref,
                "new_dist": info.get("new_dist"),
            })
        elif info.get("rescue_aimed_only"):
            # 只重瞄就成立：机位没动，别报成「后退至 X 米」
            diagnostics.append({
                "code": "framing_visibility_rescued",
                "severity": "warning",
                "message": (
                    f"整镜 0 人可见救援：焦点对准"
                    f"{'角色质心' if info.get('aimed') else '景别区间中心'}后"
                    f"「{'、'.join(name for name, _ in band_list)}」至少一人完整入画，机位未后退"
                ),
                "shot_ref": shot_ref,
                "old_dist": info.get("old_dist"),
                "new_dist": info.get("new_dist"),
            })
        elif info.get("rescue_retargeted"):
            # 同框在场景范围内无解：只拍离原焦点最近的一名角色，其余在画外
            focus_name = str(info.get("rescue_focus_name") or "")
            others = [name for name, _ in band_list if name != focus_name]
            diagnostics.append({
                "code": "framing_rescue_retargeted",
                "severity": "warning",
                "message": (
                    f"整镜 0 人可见救援：{'、'.join(name for name, _ in band_list)} "
                    f"在场景范围内无法同框{wall_note}，机位改为只拍「{focus_name}」"
                    + (f"，{'、'.join(others)} 在画面外，请核对画面描述" if others else "")
                ),
                "shot_ref": shot_ref,
                "old_dist": info.get("old_dist"),
                "new_dist": info.get("new_dist"),
            })
        elif info.get("rescue_relaxed"):
            cap_dist = SHOT_TYPE_MAX_DIST.get(extract_shot_type(shot_label))
            diagnostics.append({
                "code": "framing_visibility_relaxed",
                "severity": "warning",
                "message": (
                    f"「{shot_label}」上限 {cap_dist} 米触顶后"
                    f"画面内无角色，放宽后退至 {info.get('new_dist')} 米{wall_note}保证主体可见"
                ),
                "shot_ref": shot_ref,
                "old_dist": info.get("old_dist"),
                "new_dist": info.get("new_dist"),
            })
        else:
            pushed = bool(info.get("pushed"))
            action_word = "推进" if pushed else "后退"
            if pushed and info.get("capped"):
                limit_note = "（达到距离下限）"
            elif not pushed and info.get("wall_limited"):
                limit_note = "（已退至墙体）"
            elif not pushed and info.get("capped"):
                limit_note = "（后退达到上限）"
            else:
                limit_note = ""
            diagnostics.append({
                "code": DIAG_FRAMING_REPAIRED,
                "severity": "warning",
                "message": (
                    f"机位距焦点 {info.get('old_dist')} 米不符合「{shot_label}」景别，"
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


# ---- 竖屏同框提示（拆分提示词与空间回看摘要共用，数值真源 = 本模块几何常量） ----

def portrait_coframe_facts(aspect: Any) -> str:
    """竖屏同框的量化事实；横屏（宽高比 ≥1）或画幅未知返回空串（不占提示词）。

    数值与守卫同源：视场角取 ThreeSceneFramingConstants.PROMPT_FOV_DEG
    （拆分提示词第 7 条景别-距离表的 FOV 45），画面宽度 =
    2·tan(fov/2)·宽高比·距离，一人占位宽 = 2·FRAMING_ACTOR_HALF_WIDTH
    （与 band 采样半宽一致），中景上限取 SHOT_TYPE_MAX_DIST。
    """
    try:
        ratio = float(aspect or 0)
    except (TypeError, ValueError):
        return ""
    if not 0 < ratio < 1.0:
        return ""
    fov = ThreeSceneFramingConstants.PROMPT_FOV_DEG
    tan_v = math.tan(math.radians(fov) / 2.0)
    tan_h = tan_v * ratio
    width_per_m = 2.0 * tan_h
    body = FRAMING_ACTOR_HALF_WIDTH * 2.0
    medium_max = SHOT_TYPE_MAX_DIST.get("中景") or 0.0
    medium_width = width_per_m * medium_max
    min_sep = ThreeSceneFramingConstants.COFRAME_MIN_SEPARATION
    two_shot_min_dist = (min_sep + body) / width_per_m
    return (
        f"FOV {fov:g} 时水平视野只有约 {math.degrees(math.atan(tan_h)) * 2:.0f}°，"
        f"画面宽度 ≈ {width_per_m:.2f} × 机位距离"
        f"（中景 {medium_max:g} 米处约 {medium_width:.1f} 米宽）；"
        f"两人并肩同框机位要到约 {two_shot_min_dist:.1f} 米以外才装得下，"
        f"所以竖屏中景双人同框时机位取中景距离区间的远端、"
        f"两人间距约 {min_sep:g}～{medium_width - body:.1f} 米"
    )


def portrait_coframe_hint(
    aspect: Any,
    ratio_text: str = "",
    staging_only: bool = False,
) -> str:
    """竖屏同框硬约束文案（拆分提示词 / 空间回看摘要共用）。

    staging_only=False（拆分提示词，可以拆镜）：保留一近一远的纵深站位时，
    只让近处一人完整入画（过肩镜）或拆成两个单人镜。
    staging_only=True（空间回看，只能改坐标）：同不了框就只让画面描述里的
    主体一人入画。两种都在结尾声明「不要靠拉远机位凑同框」——与守卫的
    景别上限、后退限位一致。
    """
    facts = portrait_coframe_facts(aspect)
    if not facts:
        return ""
    label = f"本故事板画幅 {ratio_text}（竖屏）" if ratio_text else "本故事板是竖屏画幅"
    depth_max = ThreeSceneFramingConstants.COFRAME_DEPTH_DIFF_MAX
    medium_max = SHOT_TYPE_MAX_DIST.get("中景") or 0.0
    head = (
        f"【{label} · 多人同框硬约束】{facts}。"
        f"同一镜要同框的两人必须相对机位横向并排——各自到机位的距离差不超过 "
        f"{depth_max:g} 米。一人在近处（门口、镜头前）、另一人在纵深深处"
        f"（房间另一头）时，竖屏里拍不到一起。"
    )
    if staging_only:
        tail = (
            "要同框就把出画的人挪到另一人相对机位的侧边（两人到机位的距离接近），"
            "不是把他往镜头跟前挪；同不了框就只让画面描述里的主体一人入画。"
            f"不要靠拉远机位凑同框：中景机位不超过 {medium_max:g} 米，"
            "机位不得放到场景布景范围（墙）之外。"
        )
    else:
        tail = (
            "要同框就把其中一人挪到另一人相对机位的侧边；要保留一近一远的纵深站位，"
            "就只让近处一人完整入画（过肩镜）或拆成两个单人镜。"
            f"不要靠拉远机位凑同框：中景机位不超过 {medium_max:g} 米，"
            "系统守卫也不会把机位放到墙体之外。"
        )
    return head + tail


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
    "covered_actor_count",
    "extract_shot_type",
    "framing_band",
    "match_actor_names",
    "normalize_entity_name",
    "parse_three_code",
    "portrait_coframe_facts",
    "portrait_coframe_hint",
    "repair_camera_framing",
    "repair_code_sequence",
    "retreat_limit_dist",
    "rewrite_set_camera",
    "visible_actor_count",
    "VISIBILITY_TORSO_Y",
]
