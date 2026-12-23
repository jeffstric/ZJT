"""分镜 three.js 场景代码「构图指令生成」（3D 空间 → 生图 prompt 文字桥）。

拆分 LLM 同一次输出的 scene_desc（画面文字）与 three_scene_code（3D 空间）
构图表达互不同步。生图 prompt 若只消费 scene_desc，3D 空间会被无视。本模块把
three_scene_code 解析成可测量的构图文字：到焦点多少米、机位高低、人和道具
落在画面左还是右。不写「右前 / 右后」这类方位词（旧词表把 +Z 叫成正右，
会把脸前方的机位说成右后方）。不按距离命名景别，不按距离把道具说成在手里
或在身旁，也不指定画面主体。画面里的左右以这些测量为准，不按画面描述里的
三分线改到另一侧。

纯函数无 IO；链重放复用 three_collision.parse_actor_positions（与前端沙箱
同语义：startScene 清空、同名覆盖）。
"""
import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from config.constant import COMPOSITION_DIRECTIVE_PREFIX, SpatialPromptConstants
from config.three_scene_constants import ThreeSceneStageRelationConstants
from services.storyboard_spatial.three_code import (
    extract_anchor_cameras,
    normalize_entity_name,
    normalize_three_scene_code,
    parse_stage_blocks,
)
from .three_collision import (
    PropChainState,
    parse_actor_positions,
    replay_actor_facings,
)
from services.storyboard_spatial.three_framing import (
    RING_BACK_DEG,
    parse_three_code,
    ring_degrees,
)
# GLB 场景的「本镜入画清单」（GLB 唯一权威 §30：绑定 GLB 的场景没有旧体块世界，
# 派生事实为空，布局靠这一段约束）。只依赖纯几何 + GLB 解析，不回依赖本模块。
from services.storyboard_spatial.frame_list import glb_frame_list_text
# 经主仓门面取 camera_yaw_deg（商业实现在本包 scene_plate_angle_cache）：
# 直接 from .scene_plate_angle_cache import 会形成
# three_composition ↔ scene_plate_prompt 循环导入（后者顶层取
# three_composition._vertical_name / screen_side），门面委托是惰性的，无环。
from services.storyboard_spatial import camera_yaw_deg
from .three_framing_repair import (
    _camera_basis,
)


def _vertical_name(eye_y: float) -> str:
    if eye_y < 0.9:
        return "低位"
    if eye_y < 1.9:
        return "视线高度"
    if eye_y < 3.0:
        return "略高处"
    return "高处"


# 俯仰档阈值（度）：|eye→target 仰俯角| < 5° 视为平视，5~20° 微仰/微俯，
# > 20° 仰拍/俯拍。真机 2026-11-18 分镜4：eye 1.2m、target 1.55m ≈ 7.7°
# 仰角，旧分档（0.9~1.9m 一律「视线高度」）把低机位仰拍报成平视，与描述
# 「微仰机位强化压迫感」矛盾，模型选平视、成图丢掉微仰。
_PITCH_LEVEL_DEG = 5.0
_PITCH_TILT_DEG = 20.0


def _vertical_label(
    eye: Tuple[float, float, float],
    target: Tuple[float, float, float],
) -> str:
    """机位垂直描述 = 绝对高度（米）+ 俯仰档（eye→target 仰俯角）。

    只写测量结果（与距离同风格），不再用「视线高度」这类会吞掉低机位
    仰拍的粗分档命名。scene_plate_prompt 仍用旧 _vertical_name（底板
    prompt 不关心俯仰），两处刻意不同步。
    """
    eye_y = float(eye[1])
    try:
        horizontal = math.hypot(
            float(eye[0]) - float(target[0]), float(eye[2]) - float(target[2])
        )
        pitch = (
            math.degrees(math.atan2(float(target[1]) - eye_y, horizontal))
            if horizontal > 1e-6 else 0.0
        )
    except (TypeError, ValueError, IndexError):
        pitch = 0.0
    if pitch >= _PITCH_TILT_DEG:
        tilt = "、仰拍"
    elif pitch >= _PITCH_LEVEL_DEG:
        tilt = "、微仰"
    elif pitch <= -_PITCH_TILT_DEG:
        tilt = "、俯拍"
    elif pitch <= -_PITCH_LEVEL_DEG:
        tilt = "、微俯"
    else:
        tilt = ""
    return f"机位高 {eye_y:.1f} 米{tilt}"


def replay_actor_chain(codes: List[str]) -> Dict[str, Tuple[float, float]]:
    """按镜序重放 three_scene_code 链，返回最终角色站位表（startScene 清空）。"""
    actors: Dict[str, Tuple[float, float]] = {}
    for code in codes or []:
        text = normalize_three_scene_code(code)
        if not text:
            continue
        if "startScene(" in text:
            actors.clear()
        actors.update(parse_actor_positions(text))
    return actors


def replay_prop_chain(codes: List[str]) -> Dict[str, Tuple[float, float]]:
    """按镜序重放道具位置表（startScene 清空、同键覆盖），返回 {显示名: (x, z)}。

    2026-12-08 与沙箱注册键对齐：键 = options.id 非空取 id 否则首参
    （PropChainState）——``makeProp('笔记本电脑', …, {id: 'prop_002'})`` 与
    后续 ``moveProp('prop_002', …)`` 归并为同一条，不再把道具拆成「显示名
    停在旧位置 + 裸 id 停在新位置」两条。对外输出用显示名；两件显示名相同
    的道具输出「显示名（注册键）」。
    """
    chain = PropChainState()
    for code in codes or []:
        chain.apply(code)
    return chain.positions_by_name()


def replay_stage_blocks(codes: List[str]) -> List[Dict[str, Any]]:
    """按镜序合并 three_scene_code 链并解析全部 makeStage 体块。

    同名块后者覆盖（与 makeActor/moveActor 的同名覆盖语义一致——LLM 在
    后镜改写同名家具时以最终形态为准）。world 布景与段链同源可用
    （parse_stage_blocks 对合并文本直接解析；makeStage 无 startScene
    清空语义，布景只增不改）。
    """
    merged = "\n".join(
        t for t in (normalize_three_scene_code(c) for c in codes or []) if t
    )
    if not merged:
        return []
    blocks: Dict[str, Dict[str, Any]] = {}
    for box in parse_stage_blocks(merged):
        name = str(box.get("name") or "").strip()
        if name:
            blocks[name] = box
    return list(blocks.values())


# 出画判定返回值（区分于画面内五档）：相机后方与横向超视野。
# 真机案例（2026-11-14 第2集镜388）：哈利 (0,-4) 在机位正后方，screen_side
# 旧版横向五档报「画面中央」，构图指令据此写「哈利位于画面中央」，而描述写
# 「画面右侧，哈利仍站在门口」——校对只看到 center vs right 的轻微偏移放行，
# 实际哈利整个出画。offscreen 档让投影事实如实反映「不在画面内」。
SIDE_OFFSCREEN_BACK = "相机后方"
SIDE_OFFSCREEN_SIDE = "画面外"

# 相机后方判定余量（米）：实体在机位背后沿视线反方向超过此距离即出画。
# 贴着机位 0.25m 内的实体视为画面边缘而非后方（物理余量，非语言词表）。
OFFSCREEN_BACK_DEPTH = 0.25

# 贴机位带（前方 0~0.3m）里视轴附近实体的档位：近侧边缘仍在视锥内 = 至少
# 一部分身体挡在镜头正前方、占满画面——不再是「画面外」（旧版一律判画面外，
# 真机 2026-11-28 板23 分镜3：王小胖贴在镜头前 0.21m，构图指令却写「画面外、
# 镜头拍不到」，与 3D 截图（人偶占满画面）相反，生图按文字画出无遮挡全景）。
SIDE_NEAR_LENS = "镜头正前方（贴脸遮挡画面）"


# 归一化画面坐标的分级阈值（x_norm = tan(横向偏角) / tan_h，±1 = 画面左右
# 边缘）：|x| ≤ 0.3 视觉居中，0.3-0.65 中偏，> 0.65 画面侧边。替代旧版的
# 世界米数阈值（±0.35m 不考虑深度透视，远处的 0.5m 偏移与近处的 0.5m 在
# 画面上差数倍——真机案例分镜2：王 0.56m@5m 视觉中偏右被旧阈值判「右侧」）。
_SIDE_NORM_CENTER = 0.30
_SIDE_NORM_OFFCENTER = 0.65


# 水平镜头角度五档（摄影机位惯例，按角色面向镜头的程度分档，每档宽 45°，
# 档界取相邻档中点 ±22.5°）。真机 2026-11-18 分镜10：构图指令只有位置与
# 距离、描述不写镜头相对朝向，「背对镜头」只由机位截图像素承载，被正面
# 角色参考图的人脸偏置压过 → 成图画正脸、与 3D 背影相反。朝向与左右/
# 距离同为可确定性测量的几何事实，由构图指令一并输出，不再单通道依赖截图。
_FACING_BUCKET_LIMITS = (22.5, 67.5, 112.5, 157.5)


def facing_camera_label(
    facing_deg: Any,
    actor_pos: Tuple[float, float],
    eye: Tuple[float, float, float],
) -> Optional[str]:
    """角色朝向相对镜头的水平机位档位：正位/前侧 3/4 位/侧位/后侧 3/4 位/背位。

    facing_deg 为 three.js rotation.y 角度（角色前向 = (sinθ, cosθ) 的
    xz 分量，与前端沙箱一致）；档位角 = 角色前向与「角色→机位」向量的夹角。
    侧位与前/后侧 3/4 位附露脸侧：sign = fz*tx - fx*tz > 0 为镜头在角色
    左侧、见左脸（角色局部 +X 是左侧，facing=0 时左侧即世界 +X，与
    three_space_review 的骨骼实测口径一致）。角色与机位重合返回 None。
    """
    try:
        yaw = math.radians(float(facing_deg))
        to_cam_x = float(eye[0]) - float(actor_pos[0])
        to_cam_z = float(eye[2]) - float(actor_pos[1])
    except (TypeError, ValueError):
        return None
    norm = math.hypot(to_cam_x, to_cam_z)
    if norm < 1e-6:
        return None
    fwd_x, fwd_z = math.sin(yaw), math.cos(yaw)
    tx, tz = to_cam_x / norm, to_cam_z / norm
    cos_angle = max(-1.0, min(1.0, fwd_x * tx + fwd_z * tz))
    angle = math.degrees(math.acos(cos_angle))
    side = "左" if (fwd_z * tx - fwd_x * tz) > 0 else "右"
    if angle < _FACING_BUCKET_LIMITS[0]:
        return "正位（面向镜头）"
    if angle < _FACING_BUCKET_LIMITS[1]:
        return f"前侧 3/4 位（露{side}脸）"
    if angle < _FACING_BUCKET_LIMITS[2]:
        return f"侧位（露{side}脸）"
    if angle < _FACING_BUCKET_LIMITS[3]:
        return f"后侧 3/4 位（露{side}脸）"
    return "背位（背对镜头）"


def screen_side(basis, eye: Tuple[float, float, float],
                pos: Tuple[float, float],
                tan_h: Optional[float] = None) -> Optional[str]:
    """实体（x,z）在相机画面中的方位：左/中偏左/中央/中偏右/右，以及
    出画两档（相机后方 / 画面外）。

    分级用**归一化画面坐标** x_norm = tan(横向偏角) / tan_h ∈ [-1, 1]
    （±1 = 画面左右边缘）——tan_h 由调用方按机位实际 fov 与画幅传入
    （tan_h_from，与取景守卫的 _frustum_tans 同公式）。归一化消除深度
    透视差：远处 1m 横向偏移与近处 1m 在画面上占同等比例（都除以自身
    forward），分级与 PiP 视觉一致，不随实体远近漂移。

    tan_h 未传时 x_norm = tan(横向偏角)（无 FOV 归一化），阈值按绝对
    角度近似（0.3 ≈ 17°）——保守可用，建议调用方尽量传 tan_h。
    """
    x_axis, _y_axis, z_axis = basis
    dx, dz = pos[0] - eye[0], pos[1] - eye[2]
    depth = dx * z_axis[0] + dz * z_axis[2]  # >0 = 实体在机位背后
    if depth > OFFSCREEN_BACK_DEPTH:
        return SIDE_OFFSCREEN_BACK
    forward = -depth  # 前向距离
    lateral = dx * x_axis[0] + dz * x_axis[2]
    if forward <= 0.3:
        # 贴机位带（实体与相机几乎同位：后方 0~0.25m 余量 + 前方 0~0.3m）：
        # 归一化坐标无意义——forward→0 除零/放大爆炸，负值符号反转。
        # 只认实体中心是否压到视轴：不再借固定人宽/道具宽猜出画；有实测
        # 网格可见性时由 build_composition_directive 的 actor_visibility 覆盖。
        near_threshold = forward * tan_h if tan_h is not None else 0.0
        if abs(lateral) <= near_threshold:
            return SIDE_NEAR_LENS
        return SIDE_OFFSCREEN_SIDE
    # 横向出画只判实体中心：FRAMING_ACTOR_HALF_WIDTH 是取景守卫的全身
    # 安全余量，不是当前姿态 GLB 人偶的真实轮廓，不能当作画面可见性事实。
    if tan_h is not None and abs(lateral) > forward * tan_h:
        return SIDE_OFFSCREEN_SIDE
    x_norm = (lateral / forward) / tan_h if tan_h else (lateral / forward)
    if x_norm > _SIDE_NORM_OFFCENTER:
        return "画面右侧"
    if x_norm > _SIDE_NORM_CENTER:
        return "画面中偏右"
    if x_norm < -_SIDE_NORM_OFFCENTER:
        return "画面左侧"
    if x_norm < -_SIDE_NORM_CENTER:
        return "画面中偏左"
    return "画面中央"


def _actor_side_with_visibility(
    basis,
    eye: Tuple[float, float, float],
    pos: Tuple[float, float],
    tan_h: Optional[float],
    visible: Optional[bool],
) -> Optional[str]:
    """角色方位：有截图实测可见性时优先，中心投影只作无实测兜底。

    visible=True 但中心点出画，说明真实网格有一部分进入画缘：按横向投影
    符号给左/右侧，不写「画面外」。visible=False 强制按画面外处理（中心
    在机位正后方时仍保留「相机后方」语义）。
    """
    side = screen_side(basis, eye, pos, tan_h=tan_h)
    if visible is None:
        return side
    if not visible:
        return side if side == SIDE_OFFSCREEN_BACK else SIDE_OFFSCREEN_SIDE
    if side in (SIDE_OFFSCREEN_BACK, SIDE_OFFSCREEN_SIDE):
        x_axis, _y_axis, _z_axis = basis
        lateral = (pos[0] - eye[0]) * x_axis[0] + (pos[1] - eye[2]) * x_axis[2]
        return "画面左侧" if lateral < 0 else "画面右侧"
    return side


def _stage_height_label(h: Any) -> str:
    """块顶高度 → 档词（约到站立者的哪里）。取 ThreeSceneStageRelationConstants
    HEIGHT_LABELS 上界闭区间首档命中。"""
    try:
        height = abs(float(h))
    except (TypeError, ValueError):
        return "膝盖"
    for bound, label in ThreeSceneStageRelationConstants.HEIGHT_LABELS:
        if height <= bound:
            return label
    return "胸口"


def _segment_hits_box_before_actor(
    eye: Tuple[float, float, float],
    actor_pos: Tuple[float, float],
    block: Dict[str, Any],
    *,
    basis: Tuple[Tuple[float, float, float], ...],
    tan_h: Optional[float],
    tan_v: float,
) -> Optional[float]:
    """机位→角色身体的三维射线是否在到达角色前可见地穿过体块。

    返回块足印到机位的最近距离（供关系行写「最近处距机位约X米」）。
    旧版只看 xz 足印，会把「视线从矮凳上方越过」及「相交部分在画面外」
    误报成前景遮挡。现在对脚底/小腿/躯干/头顶分别做 xyz slab 相交，且至少
    一个交点落在当前视锥内才触发；808 的矮凳遮腿正例保留，827 的画外矮凳
    不再被强行要求入画。角色中心在足印内仍交给碰撞守卫，不在这里出句。
    解析缺字段或相机参数非法时 fail-open 返回 None。
    """
    try:
        ex, ey, ez = (float(eye[0]), float(eye[1]), float(eye[2]))
        ax, az = float(actor_pos[0]), float(actor_pos[1])
        min_x, max_x = float(block["min_x"]), float(block["max_x"])
        min_y = float(block.get("y") or 0.0)
        max_y = min_y + abs(float(block["h"]))
        min_z, max_z = float(block["min_z"]), float(block["max_z"])
    except (KeyError, TypeError, ValueError, IndexError):
        return None
    eps = ThreeSceneStageRelationConstants.T_EPS
    if (min_x - eps) <= ax <= (max_x + eps) and (min_z - eps) <= az <= (max_z + eps):
        return None

    def _slab(o: float, d: float, lo: float, hi: float) -> Optional[Tuple[float, float]]:
        if abs(d) < 1e-9:
            return (float("-inf"), float("inf")) if lo <= o <= hi else None
        t0, t1 = (lo - o) / d, (hi - o) / d
        return (min(t0, t1), max(t0, t1))

    mannequin_height = ThreeSceneStageRelationConstants.MANNEQUIN_HEIGHT
    for ratio in ThreeSceneStageRelationConstants.ACTOR_HEIGHT_SAMPLE_RATIOS:
        dx, dy, dz = ax - ex, mannequin_height * ratio - ey, az - ez
        sx = _slab(ex, dx, min_x, max_x)
        sy = _slab(ey, dy, min_y, max_y)
        sz = _slab(ez, dz, min_z, max_z)
        if sx is None or sy is None or sz is None:
            continue
        t_enter = max(sx[0], sy[0], sz[0], 0.0)
        t_exit = min(sx[1], sy[1], sz[1], 1.0)
        if t_enter >= t_exit - eps or t_enter > 1.0 - eps:
            continue
        # 透视投影在一条射线上连续；检查相交区间的两端与中点，避免把
        # 完全低于/高于画面的相交当成可见遮挡。
        for t in (t_enter, (t_enter + t_exit) / 2.0, t_exit):
            rel = (dx * t, dy * t, dz * t)
            depth = -sum(rel[index] * basis[2][index] for index in range(3))
            if depth <= eps:
                continue
            lateral = sum(rel[index] * basis[0][index] for index in range(3))
            vertical = sum(rel[index] * basis[1][index] for index in range(3))
            if tan_h is not None and abs(lateral) > depth * tan_h:
                continue
            if abs(vertical) > depth * tan_v:
                continue
            near_x = min(max(ex, min_x), max_x)
            near_z = min(max(ez, min_z), max_z)
            return math.hypot(ex - near_x, ez - near_z)
    return None


def _stage_relation_lines(
    camera: Dict[str, Any],
    actors: Dict[str, Tuple[float, float]],
    stage_blocks: Optional[List[Dict[str, Any]]],
    *,
    basis: Tuple[Tuple[float, float, float], ...],
    tan_h: Optional[float],
) -> List[str]:
    """为「与画面内角色构成可见三维前景遮挡」的体块生成关系行。

    每个 (块 × 被遮挡角色) 一句；单镜限 MAX_BLOCKS_PER_SCENE 个块（按近缘
    距机位从近到远）。道具归属不在此列（手持道具无后端解析，误列会与
    scene_desc 矛盾）。
    """
    if not stage_blocks:
        return []
    try:
        eye = tuple(float(v) for v in camera["eye"])
        fov = float(camera.get("fov") or 50.0)
        tan_v = math.tan(math.radians(fov) / 2.0)
    except (KeyError, TypeError, ValueError):
        return []
    if tan_v <= 0:
        return []
    occlusions: List[Tuple[float, str, str, float]] = []  # (近距, 块名, 角色, 块高)
    for block in stage_blocks:
        name = str(block.get("name") or "").strip()
        if not name:
            continue
        for actor_name, pos in actors.items():
            near = _segment_hits_box_before_actor(
                eye, pos, block, basis=basis, tan_h=tan_h, tan_v=tan_v,
            )
            if near is not None:
                occlusions.append((near, name, actor_name, block.get("h")))
    if not occlusions:
        return []
    occlusions.sort(key=lambda item: item[0])
    limit = ThreeSceneStageRelationConstants.MAX_BLOCKS_PER_SCENE
    kept_names = []
    for near, name, _, _ in occlusions:
        if name not in kept_names:
            kept_names.append(name)
        if len(kept_names) >= limit:
            break
    lines = []
    for near, name, actor_name, height in occlusions:
        if name not in kept_names:
            continue
        label = _stage_height_label(height)
        lines.append(
            f"{name}（高约{abs(float(height)):.2f}米、约到站立者的{label}）"
            f"位于{actor_name}与镜头之间，最近处距机位约{near:.1f}米——"
            f"{name}最多遮挡{actor_name}的{label}以下，"
            f"{actor_name}的上半身与双腿完整可见、双腿和鞋不被{name}挡住，"
            f"躯干不得与{name}相接、也不得从{name}后面长出来。"
        )
    return lines


def build_composition_directive(
    camera: Dict[str, Any],
    actors: Dict[str, Tuple[float, float]],
    props_map: Optional[Dict[str, Tuple[float, float]]] = None,
    tan_h: Optional[float] = None,
    color_names: Optional[Dict[str, str]] = None,
    actor_facings: Optional[Dict[str, float]] = None,
    stage_blocks: Optional[List[Dict[str, Any]]] = None,
    actor_visibility: Optional[Dict[str, bool]] = None,
    scene_text: str = "",
    background_segment: str = "",
) -> Optional[str]:
    """由本镜机位 + 在场角色站位生成构图指令文字；无有效机位/实体返回 None。

    输出只写测量结果：到焦点的米数、高低，以及人和道具在画面中的左右
    与距机位距离。不写前/后/左/右方位词，也不指定画面主体。纯环境镜（无
    角色、只有道具与体块）同样输出——道具与建筑体块的画面布局对空镜构图
    同样是有效信号（真机案例：礼堂远景镜无 makeActor，修复前整条构图指令
    被丢弃）。
    tan_h：水平视半角 tan 值，供 screen_side 的横向出画判定（screen_side
    不持有 FOV/画幅，由调用方按机位实际参数算出传入，见
    three_framing._frustum_tans 同公式）；未传时只做相机后方判定。
    color_names：{角色名: 带“色”字中文色名（如“蓝色”）}——来自后端唯一颜色表
    （services/storyboard_spatial/actor_palette.py 的 prompt_colors）；前端截图
    也按同一张颜色表染色。提供时指令追加「站位身份标识」行，供生图
    模型按颜色锚定位置（单因子实验 3/3：颜色行 + 机位截图使多人左右排列
    服从度从 0/3 → 3/3）。只在「会传机位截图」的镜（无底图）由调用方启用。
    actor_facings：{角色名: 朝向角度}——链重放得到的 rotation.y 朝向
    （replay_actor_facings）。提供时每个画面内角色追加水平机位档位
    （正位/前侧 3/4 位/侧位/后侧 3/4 位/背位，见 facing_camera_label），
    与左右/距离同为确定性几何事实。真机 2026-11-18 分镜10：缺这档信号，
    「背对镜头」只由截图像素承载，被正面角色参考图的人脸偏置压过，成图
    把背影画成正脸。
    stage_blocks：makeStage 体块表（replay_stage_blocks）。提供时对「机位→
    角色身体采样高度的三维射线在到达角色前穿过家具体积，且交点位于当前
    视锥内」的体块追加【人物与家具关系】段（块高→档词齐膝等 + 只遮挡到
    该高度 + 躯干不得相接的禁则）。纯 xz 足印相交不再足以触发，避免把
    高于/低于视线或画外的家具强制补入成图（2026-11-24 scene827 反例）。此前
    makeStage 家具零文字锚定，生图模型在「侧视横贯近景前景家具+人物贴
    后方」构成下把 0.45m 凳面画到人物髋部、吞掉双腿（真机 2026-11-23
    分镜2/scene808 嵌凳；A/B 实验尾部加关系行 2/2 翻正、对照 2/2 复现）。
    道具归属不在此段（手持道具无后端解析，误列会与 scene_desc 矛盾），
    由 scene_desc 既有描述承载。缺省 None=旧行为（无关系段）。
    actor_visibility：前端按 three_shot_ref_image 同机位同画幅对真实
    人偶网格做的视锥检测结果（{角色名: bool}）。提供时优先于中心点
    投影：实际出画角色不进身份行，实际画缘部分入画角色不会被误报出画。

    3D 空间是唯一标准（用户拍板 2026-11-15）：机位看得见谁、谁在哪，
    全部如实投影，**不按画面描述过滤实体**——排除声明式过滤会让预览与
    成图不一致、用户调 3D 无反馈。描述与 3D 的不一致由
    llm/desc_side_reconciler.py 的 LLM 校对把**描述对齐到 3D** 解决。
    """
    if not camera:
        return None
    if not actors and not props_map:
        return None
    eye = tuple(float(v) for v in camera["eye"])
    target = tuple(float(v) for v in camera["target"])
    basis = _camera_basis(eye, target)
    if basis is None:
        return None

    def actor_side(name: str, pos: Tuple[float, float]) -> Optional[str]:
        measured = (
            actor_visibility.get(name)
            if isinstance(actor_visibility, dict)
            else None
        )
        return _actor_side_with_visibility(basis, eye, pos, tan_h, measured)

    parts = []

    # 到焦点的距离只写米数。不把米数换成特写、近景、中景，也不换成右前/右后。
    shot_dist = math.dist(eye, target)
    parts.append(f"机位距焦点约 {shot_dist:.1f} 米、{_vertical_label(eye, target)}")

    # 全部实体如实投影（相机 x 轴投影 + 纵深距离）：
    #   出画（相机后方/横向超视野）→ 如实标注「不在画面内」（负向事实）；
    #   画面内 → 位置 + 距机位距离。纵深信号：只有左右时，生图模型会按
    #   描述的「景深处/背景中」自由放大纵深（真机案例分镜3：3D 里王小胖
    #   只比李卫国近 0.5 米，描述写「景深处的李卫国」，成图把他画到背景
    #   虚化——左右对了、前后错了）。距离数字让远近可测量。
    placements = []
    for name, pos in actors.items():
        side = actor_side(name, pos)
        if side == SIDE_OFFSCREEN_BACK:
            placements.append(f"{name}位于相机后方、不在画面内")
        elif side == SIDE_OFFSCREEN_SIDE:
            placements.append(f"{name}位于画面外、镜头拍不到")
        elif side:
            dist = math.hypot(pos[0] - eye[0], pos[1] - eye[2])
            placement = f"{name}位于{side}、距机位约 {dist:.1f} 米"
            # 实测可见但中心在画外/边缘的角色，往往只剩手臂或侧身入画；
            # 模型最容易把它当无关人物删掉（真机分镜8：程婉只剩右臂在
            # 画面右缘，成图直接遗漏）。明确「局部也必须保留」。
            if (
                isinstance(actor_visibility, dict)
                and actor_visibility.get(name) is True
                and side != "画面中央"
            ):
                placement += "，该角色在画面中的可见身体局部必须保留，不得省略（即使只露出部分身体或手臂）"
            # 水平机位档位（正位/前侧 3/4 位/侧位/后侧 3/4 位/背位）：
            # 朝向与左右/距离同为确定性几何，出画角色不标注（不画）。
            facing_label = (
                facing_camera_label(actor_facings[name], pos, eye)
                if actor_facings and name in actor_facings else None
            )
            if facing_label:
                placement += f"、{facing_label}"
            placements.append(placement)
    if props_map:
        for prop_name, prop_pos in props_map.items():
            side = screen_side(basis, eye, prop_pos, tan_h=tan_h)
            if side == SIDE_OFFSCREEN_BACK:
                placements.append(f"{prop_name}位于相机后方、不在画面内")
            elif side == SIDE_OFFSCREEN_SIDE:
                placements.append(f"{prop_name}位于画面外、镜头拍不到")
            elif side:
                dist = math.hypot(prop_pos[0] - eye[0], prop_pos[1] - eye[2])
                placements.append(f"{prop_name}位于{side}、距机位约 {dist:.1f} 米")
    if placements:
        parts.append("、".join(placements))

    directive = "；".join(parts)

    # 人物-家具关系行（嵌凳修复，2026-11-23）：角色与家具都必须在画面内，
    # 且机位到角色身体的三维射线确实可见地穿过家具体积（2026-11-24 收紧）。
    visible_actors = {
        name: pos
        for name, pos in actors.items()
        if actor_side(name, pos) not in (SIDE_OFFSCREEN_BACK, SIDE_OFFSCREEN_SIDE)
    }
    relation_lines = _stage_relation_lines(
        camera, visible_actors, stage_blocks, basis=basis, tan_h=tan_h,
    )
    relation_segment = ""
    if relation_lines:
        relation_segment = f"【人物与家具关系】{''.join(relation_lines)}"

    door_segment = ""
    # 暂时停用：不可见门也会生成门状态描述，诱导生图模型将门搬入画面。
    # if not _scene_requests_open_door(scene_text):
    #     door_lines = _closed_door_state_lines(stage_blocks)
    #     if door_lines:
    #         door_segment = "【门窗状态】" + "；".join(door_lines) + "。"

    structure_lines = _space_structure_lines(stage_blocks)
    structure_segment = (
        "【空间结构】" + "；".join(structure_lines) + "。"
        if structure_lines else ""
    )

    # 机位朝向与背景段（storyboard_spatial_prompt_plan.md P3）：3D 镜生图
    # prompt 的空间层 100% 来自派生事实；LLM 叙事（scene_desc）不再承担
    # 背景语义——描述与本段冲突时以本段为准。开关关闭/无事实时缺省
    # （旧指令逐字节不变）。段文本由 build_directive_for_scene 组装。
    background_text = (
        str(background_segment or "").strip()
        if SpatialPromptConstants.SPATIAL_DERIVED_FACTS_ENABLED
        else ""
    )

    tail = (
        "画面左右与人物距机位的远近都以这些数字为准——距离相近就是同一排，"
        "不要因画面描述里的「景深处、背景中」等词把人物画得更远或虚化；"
        "位于相机后方、画面外的实体不要画。"
        "每个人物都必须脚踏实地：脚底接触地面（站在家具上时脚底落在该家具"
        "顶面），双腿自然支撑身体，身体重心落在双脚之间——不得悬浮、漂浮、"
        "离地，不得半截陷入地面或家具，人物之间的前后遮挡要符合实际站位。"
        "人物的左右手以其自身朝向为准，不得左右镜像：面向镜头时人物右手在"
        "画面左侧、左手在画面右侧；持物、指向的手必须与画面描述一致。"
        "拍摄视角以本镜机位为准：保持机位高度、俯仰与朝向不变，不得抬高/"
        "降低视点、不得绕行到另一侧，也不得切换成场景参考图的视角站位。"
    )
    if actor_facings:
        # 朝向档位词汇表：生图模型不熟悉「前侧 3/4 位」这类机位术语的
        # 具体指向，一句锚定防止它把档位当装饰性文字忽略（与颜色行同思路）。
        tail += (
            "正位/前侧 3/4 位/侧位/后侧 3/4 位/背位是人物相对镜头的水平朝向"
            "档位（正对镜头到背对镜头共五级，露左脸/露右脸指可见的脸侧），"
            "以这些标注与参考图人偶的正反面为准，不要画反。"
        )

    # 站位身份标识（color_names 由调用方在「会传 three_shot_ref_image」的
    # 镜上启用）：把机位截图里人偶的颜色与画面方位绑定，供生图模型按颜色
    # 锚定多人左右排列（单因子实验：颜色行 + 机位截图使服从度 0/3 → 3/3）。
    # 出画角色不在人偶截图画面内，不进身份行。
    if color_names:
        identity = []
        for name, pos in actors.items():
            side = actor_side(name, pos)
            if side in (SIDE_OFFSCREEN_BACK, SIDE_OFFSCREEN_SIDE) or side is None:
                continue
            color = color_names.get(name)
            if color:
                identity.append(f"{color}人偶={name}（{side}）")
        if identity:
            tail += (
                f"【站位身份标识】附加参考图中的彩色人偶仅用于表示站位与身份："
                f"{'、'.join(identity)}。请严格按人偶的左右排布安排人物站位；"
                f"成图中人物穿剧本服装，人偶颜色不保留在成图里。"
            )
    return (
        f"{COMPOSITION_DIRECTIVE_PREFIX}（以 3D 空间的机位和站位为准）】"
        f"{directive}。"
        f"{relation_segment}"
        f"{structure_segment}"
        f"{background_text}"
        f"{door_segment}"
        f"{tail}"
    )


_DOOR_LEAF_EXCLUDE = (
    "门框", "门楣", "门铃", "门牌", "配电箱", "观察窗", "猫眼",
    "把手", "门吸", "地垫", "远端",
)
_OPEN_DOOR_WORDS = ("打开门", "推开门", "把门打开", "拉开门", "门开着", "门敞开", "敞开的门", "半开")
_CLOSED_DOOR_WORDS = ("关门", "关闭", "反锁", "锁门", "合上")


def _scene_requests_open_door(scene_text: str) -> bool:
    """本镜文字是否明确要求门打开。同时出现关闭/反锁词时以关闭为准。"""
    text = str(scene_text or "")
    if any(word in text for word in _CLOSED_DOOR_WORDS):
        return False
    return any(word in text for word in _OPEN_DOOR_WORDS)


def _closed_door_state_lines(stage_blocks: Sequence[Dict[str, Any]]) -> List[str]:
    """从布景几何识别「门板与门框共面」的关闭门，返回确定性状态提示。

    只报高置信关闭：门板高 ≥1.8m、宽 0.6~1.8m、薄板且宽轴沿 X（与门墙
    同向），中心 z 与最近的门框/门楣相距 ≤0.35m。门轴旋转到侧墙方向
    （depth 明显大于 width）或明显离开门框时不报，避免把开门误判成关闭。
    """
    blocks = [b for b in (stage_blocks or ()) if isinstance(b, dict)]
    frame_zs: List[float] = []
    for block in blocks:
        name = str(block.get("name") or "")
        if "门框" not in name and "门楣" not in name:
            continue
        try:
            frame_zs.append((float(block["min_z"]) + float(block["max_z"])) / 2.0)
        except (KeyError, TypeError, ValueError):
            continue
    if not frame_zs:
        return []
    lines: List[str] = []
    for block in blocks:
        name = str(block.get("name") or "")
        if "门" not in name or any(token in name for token in _DOOR_LEAF_EXCLUDE):
            continue
        try:
            height = abs(float(block.get("h") or 0))
            width = abs(float(block["max_x"]) - float(block["min_x"]))
            depth = abs(float(block["max_z"]) - float(block["min_z"]))
            center_z = (float(block["min_z"]) + float(block["max_z"])) / 2.0
        except (KeyError, TypeError, ValueError):
            continue
        if height < 1.8 or min(width, depth) > 0.35:
            continue
        if not (0.6 <= max(width, depth) <= 1.8):
            continue
        # 宽轴沿 Z：门板已转到与门墙垂直，视为开启/另一种门态，不强制关闭。
        if width < depth:
            continue
        nearest_frame_z = min(frame_zs, key=lambda value: abs(value - center_z))
        if abs(center_z - nearest_frame_z) > 0.35:
            continue
        lines.append(
            f"{name}处于关闭状态：门板与门框几乎共面、完整封住门洞。"
            "成图中该门保持关闭，门板连续完整，门缝可透出一线光；"
            "场景参考照片只用于材质与色调，门的开闭状态以本指令为准"
        )
    return lines


def _space_structure_lines(stage_blocks: Sequence[Dict[str, Any]]) -> List[str]:
    """有明确墙体时，声明「不得新增 3D 未定义的结构」（对所有布局成立）。

    不声称场景是「直走廊」还是「L 形房间」，只禁止模型凭空添加代码里没有
    的拐角、岔路、斜向通道和门洞——真机 2026-12-03 故事板3 loc11：直走廊
    段每镜都被生成图补上一个拐角，且共用同一场景照片导致后续镜反复出现。
    """
    wall_count = 0
    for block in stage_blocks or ():
        if not isinstance(block, dict):
            continue
        name = str(block.get("name") or "")
        if "墙" not in name:
            continue
        try:
            height = abs(float(block.get("h") or 0))
            width = abs(float(block["max_x"]) - float(block["min_x"]))
            depth = abs(float(block["max_z"]) - float(block["min_z"]))
        except (KeyError, TypeError, ValueError):
            continue
        if height >= 2.0 and min(width, depth) <= 0.35:
            wall_count += 1
    if wall_count < 2:
        return []
    return [
        "墙体、门洞与通道以 3D 布景为准：不得新增 3D 中不存在的拐角、墙体转折、"
        "岔路、斜向通道或额外门洞；场景照片仅用于材质与色调，照片里若有 3D "
        "未建模的转角或通道，不得照抄进成图"
    ]


def tan_h_from(fov: Any, aspect: Any) -> Optional[float]:
    """机位 fov（垂直视场角）+ 画幅宽高比 → 水平视半角 tan 值。

    与 three_framing._frustum_tans 同公式（不带守卫的安全余量——出画判定
    如实测量）。fov/aspect 缺失或非法时返回 None（调用方退化为只做相机
    后方判定）。
    """
    try:
        fov_v = float(fov)
        a = float(aspect)
    except (TypeError, ValueError):
        return None
    if fov_v <= 0 or a <= 0:
        return None
    return math.tan(math.radians(fov_v) / 2.0) * a


def build_directive_for_scene(
    scene_three_scene_code: Any,
    chain_codes: List[str],
    tan_h: Optional[float] = None,
    include_color_identity: bool = False,
    actor_visibility: Optional[Dict[str, bool]] = None,
    scene_text: str = "",
    aspect: Optional[float] = None,
    anchors: Optional[Dict[str, Any]] = None,
    glb_boxes: Optional[List[Dict[str, Any]]] = None,
    actor_color_names: Optional[Dict[str, str]] = None,
) -> Tuple[Optional[str], Dict[str, Tuple[float, float]], Dict[str, Any]]:
    """便捷入口：链重放 + 本镜机位 → (构图指令, 最终角色表, 本镜机位)。

    chain_codes: 空间序列内从序列首镜到**本镜之前**的代码列表（含 seed 链头）；
    scene_three_scene_code: 本镜代码（提供本镜 setCamera 与增量 actors）。
    tan_h：水平视半角 tan 值（tan(fov_v/2) * 宽高比），横向出画判定用；
    未传时只做相机后方判定。
    include_color_identity：会作为参考图传 3D 机位截图（three_shot_ref_image，
    即无底图的镜）时置 True——指令追加「站位身份标识」行，使用后端唯一颜色表
    的人偶颜色绑定画面方位（前端截图也按同一张颜色表染色）。
    actor_color_names：后端颜色表映射出的 {角色名: 带“色”字中文色名}（如“蓝色”）。
    仅由调用方在截图通过统一新鲜度门时启用；未提供映射时安全省略该行。
    actor_visibility：three_shot_ref_image 同次渲染测得的真实人偶视锥可见性；
    缺省时退回中心点投影。
    aspect：画幅宽高比——派生空间事实（【机位朝向与背景】段）需要它做视锥
    投影与机位偏转角；缺省时背景段只含与画幅无关的事实（fail-open）。
    anchors：场景已解析双锚点（location.anchor_json 优先，
    resolve_location_anchors 口径），作【机位朝向与背景】段机位偏转角的
    基准；传入即只认它（无 default = 无基准、不注偏转角），未传（None）
    才回退链代码 setAnchor（迁移期口径，GLB 唯一权威 §30）。
    glb_boxes：场景 GLB 的物体盒（glb_layout.load_location_glb_boxes），
    只有绑定 GLB 的场景才有；传了就在【机位朝向与背景】段里追加「本镜入画
    清单」（frame_list.py）。未绑定 GLB 的场景不传，指令逐字节不变。
    """
    codes = [c for c in (chain_codes or []) if normalize_three_scene_code(c)]
    codes.append(scene_three_scene_code or "")
    actors = replay_actor_chain(codes)
    props_map = replay_prop_chain(codes)
    facings = replay_actor_facings(codes)
    stage_blocks = replay_stage_blocks(codes)
    camera = parse_three_code(scene_three_scene_code or "")["camera"]
    color_names = actor_color_names if include_color_identity else None
    frame_list_text = glb_frame_list_text(camera, glb_boxes, aspect) if camera else ""
    background_segment = ""
    if camera and SpatialPromptConstants.SPATIAL_DERIVED_FACTS_ENABLED:
        background_segment = background_segment_text(
            build_background_facts(camera, actors, stage_blocks, aspect),
            camera=camera,
            chain_codes=codes,
            anchors=anchors,
            frame_list=frame_list_text,
        )
    directive = (
        build_composition_directive(
            camera, actors, props_map, tan_h=tan_h,
            color_names=color_names, actor_facings=facings,
            stage_blocks=stage_blocks,
            actor_visibility=actor_visibility,
            scene_text=scene_text,
            background_segment=background_segment,
        )
        if camera else None
    )
    if directive is None and background_segment and frame_list_text:
        # 空镜（没有角色也没有道具）原本不出构图指令。GLB 场景的入画清单管的是
        # 背景布局，与有没有人物无关，单独成段下发；清单为空（未绑定 GLB、物体盒
        # 读不到、SPATIAL_FRAME_LIST_ENABLED 关着）时仍不出，行为不变。
        directive = background_segment
    return directive, actors, camera or {}


# 「描述-3D 一致性」确定性检测器：构图指令里「X位于画面外/相机后方」的
# 标注与画面描述【【名】】提及的交集。生图模型同时收到「画他」（描述给了
# 动作表情）与「不要画」（指令标注出画）两组矛盾信号时会自行仲裁，成图与
# 3D 空间不一致（真机 2026-11-18 第1集分镜1：拆分 LLM 想要三人同框，竖屏
# 机位只框住王小胖，描述无方位词、全员提及，方位校对预筛整镜跳过，成图
# 强行画出李/赵）。校对器预筛选路与 3D 回看复验共用本函数。
_OFFSCREEN_MARK_RE = re.compile(
    r"([\u4e00-\u9fa5·A-Za-z0-9_]+?)位于(?:画面外|相机后方)"
)


def directive_offscreen_names(directive: Any) -> List[str]:
    """构图指令里被标注「位于画面外/相机后方」的实体名（确定性解析）。"""
    names: List[str] = []
    for match in _OFFSCREEN_MARK_RE.finditer(str(directive or "")):
        name = match.group(1).strip()
        if name and name not in names:
            names.append(name)
    return names


def mentioned_frame_conflicts(desc: Any, directive: Any) -> List[str]:
    """画面描述以【【】】提及、却被投影判完全出画的角色名列表。

    返回空列表 = 描述声称在场的角色全部在机位画面内。名称经
    normalize_entity_name 规范化后比较（与校对器同口径）。
    """
    offscreen = {
        normalize_entity_name(name) for name in directive_offscreen_names(directive)
    }
    if not offscreen:
        return []
    conflicts: List[str] = []
    for raw in re.findall(r"【【([^】]+)】】", str(desc or "")):
        name = str(raw or "").strip()
        if name and normalize_entity_name(name) in offscreen and name not in conflicts:
            conflicts.append(name)
    return conflicts


# ============ 正反面矛盾（描述要脸 vs 机位在角色背后，2026-11-28） ============
#
# 动机（真机故事板24 分镜2/3/5/7，调查数据 temp/_invest_facing/）：拆分 LLM
# 在 camera_anchor 声明「机位在角色正前方」，three_scene_code 却把机位写到
# 角色背后（facing 与 setCamera 环位不自洽；全库统计声明「正前方」落地背位
# 约五成）——描述照写「面部特写/眼神/笑容」，成图跟描述画出正脸，与 3D 空间
# 相反，3D 一致性审查 fail。回看/校对此前都看不到「机位在谁背后」这一层。
# 本检测器与 mentioned_frame_conflicts 同族（确定性几何，无语义词表；面部
# 字素是宽召回预筛立场——诊断只告警不阻断，多报安全漏报危险）。只检测
# 「描述要脸 + 3D 背对」单方向：反向（描述要背影、3D 露脸）由 3D 回看摘要
# 的朝向档位行（_coverage_lines）交给回看模型按叙事判断动机位还是转身。

_DESC_FACE_GLYPH_RE = re.compile(
    r"脸|面部|眼|笑|眸|眉|神情|表情|目光|眼神|回头|正脸|侧脸"
)


def desc_facing_back_conflicts(
    desc: Any,
    camera: Dict[str, Any],
    actors: Dict[str, Tuple[float, float]],
    actor_facings: Dict[str, float],
    tan_h: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """描述以【【】】点名且写了脸/表情词的在画角色中，机位在其背后（环位
    |角| > RING_BACK_DEG，后侧 3/4 深区与背位，画面只能拍到后脑）的冲突。

    返回 [{"name", "ring_degrees"}]，按 |环位角| 从大到小。出画角色不报
    （提及但出画归 mentioned_frame_conflicts）；角色与机位重合（环位 None）
    或未登记朝向时跳过。名称经 normalize_entity_name 规范化比较（与校对器
    同口径）。tan_h 供 screen_side 的横向出画过滤，未传时只过滤相机后方。
    """
    text = str(desc or "")
    if not text or not camera or not actors:
        return []
    if not _DESC_FACE_GLYPH_RE.search(text):
        return []
    mentioned = {
        normalize_entity_name(raw) for raw in re.findall(r"【【([^】]+)】】", text)
    }
    if not mentioned:
        return []
    try:
        eye = tuple(float(v) for v in camera["eye"])
        target = tuple(float(v) for v in camera["target"])
    except (KeyError, TypeError, ValueError):
        return []
    basis = _camera_basis(eye, target)
    if basis is None:
        return []
    conflicts: List[Dict[str, Any]] = []
    for name, pos in actors.items():
        if normalize_entity_name(name) not in mentioned:
            continue
        facing = actor_facings.get(name)
        if facing is None:
            continue
        side = screen_side(basis, eye, pos, tan_h=tan_h)
        if side in (SIDE_OFFSCREEN_BACK, SIDE_OFFSCREEN_SIDE) or side is None:
            continue
        ring = ring_degrees(eye, pos, facing)
        if ring is None or abs(ring) <= RING_BACK_DEG:
            continue
        conflicts.append({"name": name, "ring_degrees": round(ring, 1)})
    conflicts.sort(key=lambda item: abs(item["ring_degrees"]), reverse=True)
    return conflicts


# ============ 布景可见性（desc-布景一致性检测，2026-11-28） ============
#
# 动机（真机故事板19分镜1/scene 914）：拆分 LLM 的 scene_desc 写「房间中央
# 横着长凳」「远端墙上开高窗」，但竖屏 9:16 机位水平全视场仅约 26°——储物柜
# 列、长凳全在画面外，高窗/洗手台在机位身后；成图跟着描述画，3D 一致性审查
# fail。既有三道防线都不覆盖布景层：构图指令只投影角色/手持道具；隔离点名
# （compute_isolation_entities）是 180° 半平面口径；校对器预筛只认左右字素/
# 角色缺席/角色出画。本组纯函数按真实视锥（fov×画幅）逐件投影 makeStage
# 体块，供校对器布景事实/预筛与引擎 desc_stage_conflict 诊断共用。

# 可见性分档
STAGE_VIS_IN_FRAME = "in_frame"    # 入画（可见采样占比 ≥ 0.5）
STAGE_VIS_EDGE = "edge"            # 仅边缘露出一角（0 < 占比 < 0.5）
STAGE_VIS_OFF = "off_frame"        # 不在画面内（机位身后 / 视野外）

# 入画档阈值：可见采样点占比 ≥ 该值算完整入画。0.5 而非更低——只露一条边
# 的擦边块（真机 scene 914 储物柜A 占比 6%、长凳 0.6%）必须落 edge 档，
# 描述把它们写成画面主体才是要抓的矛盾。
_STAGE_VIS_IN_FRAC_MIN = 0.5

# 采样密度：长边方向 8 等分（角点 8 个 + 长边补采样）。体块是长方体，
# 表面采样足以区分「整体入画 / 擦边 / 画外」。
_STAGE_VIS_SAMPLES_PER_EDGE = 8

# 地面/地板不参与：任何机位都踩在它上面，可见性没有布局信息量（与
# compute_isolation_entities 的地面跳过同口径）。
_STAGE_VIS_GROUND_RE = re.compile(r"地面|地板")


def _stage_vis_sample_points(block: Dict[str, Any]) -> List[Tuple[float, float, float]]:
    """体块表面采样点：8 角点 + 四条侧棱线方向的长边等分（纯函数）。"""
    xs = (float(block["min_x"]), float(block["max_x"]))
    zs = (float(block["min_z"]), float(block["max_z"]))
    y0 = float(block.get("y") or 0.0)
    y1 = y0 + abs(float(block.get("h") or 1.0))
    ys = (y0, y1)
    points: List[Tuple[float, float, float]] = []
    for x in xs:
        for z in zs:
            for y in ys:
                points.append((x, y, z))
    n = _STAGE_VIS_SAMPLES_PER_EDGE
    for z in zs:
        for y in ys:
            for k in range(1, n):
                points.append((xs[0] + (xs[1] - xs[0]) * k / n, y, z))
    for x in xs:
        for y in ys:
            for k in range(1, n):
                points.append((x, y, zs[0] + (zs[1] - zs[0]) * k / n))
    return points


def _ndc_zone_word(nx: float, ny: float) -> str:
    """可见区域 NDC 中心 → 画面位置词（左下角/右侧/中央偏下…，纯函数）。"""
    if nx < -1 / 3:
        hx = "左"
    elif nx > 1 / 3:
        hx = "右"
    else:
        hx = ""
    if ny < -1 / 3:
        hy = "下"
    elif ny > 1 / 3:
        hy = "上"
    else:
        hy = ""
    if hx and hy:
        return f"画面{hx}{hy}角"
    if hx:
        return f"画面{hx}侧"
    if hy:
        return f"画面{hy}部"
    return "画面中央"


def stage_block_visibility(
    camera: Dict[str, Any],
    stage_blocks: List[Dict[str, Any]],
    aspect: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """逐件体块投影本镜机位 + 画幅，输出可见性表（确定性，纯函数）。

    camera：parse_three_code(code)["camera"]（eye/target/fov）。
    aspect：画幅宽高比（9:16 → 0.5625）；缺失或非法时返回空表（fail-open
    ——缺画幅无法区分「视野外」与「画内」，宁可不报也不误报，与引擎
    _reconcile_desc_sides 的 aspect=None 安全退化同一立场）。
    返回项 {name, visibility, reason, zone, dist, frac}，按距机位水平距离
    由近到远排序；地面/地板块跳过。
    - in_frame：可见采样占比 ≥ 0.5，zone=可见区域 NDC 中心的画面位置词；
    - edge：0 < 占比 < 0.5（只在画面边缘露出一角/一条）；
    - off_frame：占比 0，reason=机位身后（任何向前拍都不可能拍到）或
      视野外（在机位前方但超出本画幅视锥）。
    """
    if not camera or not stage_blocks:
        return []
    tan_h = tan_h_from(camera.get("fov"), aspect) if aspect is not None else None
    if tan_h is None:
        return []
    try:
        fov_v = float(camera.get("fov") or 0)
    except (TypeError, ValueError):
        return []
    if fov_v <= 0:
        return []
    tan_v = math.tan(math.radians(fov_v) / 2.0)
    try:
        eye = tuple(float(v) for v in camera["eye"])
        target = tuple(float(v) for v in camera["target"])
    except (KeyError, TypeError, ValueError):
        return []
    basis = _camera_basis(eye, target)
    if basis is None:
        return []
    x_axis, y_axis, z_axis = basis

    def _project(point: Tuple[float, float, float]):
        dx, dy, dz = (point[i] - eye[i] for i in range(3))
        depth = -(dx * z_axis[0] + dy * z_axis[1] + dz * z_axis[2])
        if depth <= 1e-6:
            return None
        nx = (dx * x_axis[0] + dy * x_axis[1] + dz * x_axis[2]) / depth / tan_h
        ny = (dx * y_axis[0] + dy * y_axis[1] + dz * y_axis[2]) / depth / tan_v
        return nx, ny

    out: List[Dict[str, Any]] = []
    for block in stage_blocks:
        name = str(block.get("name") or "").strip()
        if not name or _STAGE_VIS_GROUND_RE.search(name):
            continue
        samples = _stage_vis_sample_points(block)
        if not samples:
            continue
        behind = 0
        visible = []
        for point in samples:
            projected = _project(point)
            if projected is None:
                behind += 1
            elif abs(projected[0]) <= 1 and abs(projected[1]) <= 1:
                visible.append(projected)
        total = len(samples)
        center_x = (float(block["min_x"]) + float(block["max_x"])) / 2.0
        center_z = (float(block["min_z"]) + float(block["max_z"])) / 2.0
        dist = math.hypot(center_x - eye[0], center_z - eye[2])
        frac = len(visible) / total
        if frac <= 0:
            out.append({
                "name": name,
                "visibility": STAGE_VIS_OFF,
                "reason": "机位身后" if behind == total else "视野外",
                "zone": "",
                "dist": dist,
                "frac": 0.0,
            })
            continue
        nx_values = [v[0] for v in visible]
        ny_values = [v[1] for v in visible]
        zone = _ndc_zone_word(
            sum(nx_values) / len(nx_values), sum(ny_values) / len(ny_values)
        )
        out.append({
            "name": name,
            "visibility": STAGE_VIS_IN_FRAME if frac >= _STAGE_VIS_IN_FRAC_MIN else STAGE_VIS_EDGE,
            "reason": "",
            "zone": zone,
            "dist": dist,
            "frac": frac,
        })
    out.sort(key=lambda item: item["dist"])
    return out


def _stage_vis_phrase(item: Dict[str, Any]) -> str:
    """单个可见性条目 → 短语（in_frame: 入画，位于画面右侧；off: 不在画面内（机位身后））。"""
    if item["visibility"] == STAGE_VIS_IN_FRAME:
        return f"入画，位于{item['zone']}"
    if item["visibility"] == STAGE_VIS_EDGE:
        return f"仅在{item['zone'] or '画面边缘'}露出一角"
    return f"不在画面内（{item['reason']}）"


def _stage_base_group_name(name: str) -> str:
    """成员名 → 分组基名（储物柜A/储物柜2 → 储物柜；同角度缓存 _base_name 口径
    并放宽到拉丁尾号——世界代码用储物柜A~D 命名，中文数字口径分不了组）。"""
    return re.sub(r"[0-9０-９a-zA-Z一二三四五六七八九十]+$", "", str(name or "").strip()) or str(name or "").strip()


def stage_visibility_fact_lines(
    vis_list: List[Dict[str, Any]],
    max_lines: int = 10,
) -> List[str]:
    """可见性表 → 「布景可见性事实」行（校对器 payload 用，按基名分组）。

    同基名成员（储物柜A~D）合并且逐成员短语；行数截断 max_lines（按距机位
    由近到远，stage_block_visibility 已排序）。
    """
    if not vis_list:
        return []
    groups: List[Tuple[str, List[Dict[str, Any]]]] = []
    index_by_base: Dict[str, int] = {}
    for item in vis_list:
        base = _stage_base_group_name(item["name"])
        if base in index_by_base:
            groups[index_by_base[base]][1].append(item)
        else:
            index_by_base[base] = len(groups)
            groups.append((base, [item]))
    lines: List[str] = []
    for base, items in groups:
        if len(items) == 1:
            lines.append(f"{base}：{_stage_vis_phrase(items[0])}")
            continue
        detail = "、".join(f"{item['name']}{_stage_vis_phrase(item)}" for item in items)
        lines.append(f"{base}：{detail}")
    return lines[:max_lines]


# ============ 派生空间事实（机位朝向与背景，storyboard_spatial_prompt_plan.md P3） ============
#
# 事故根因链第 4 环（故事板144分镜4）：构图指令只含人物事实，没有任何机位
# 朝向 / 背景事实，scene_desc 原样进 prompt——描述写「楼梯在后方」而成图
# 背景是楼梯，3D 一致性审查（判两个机位描述）也漏报。本组纯函数把 3D 空间
# 派生成「背景层」事实，注入构图指令【机位朝向与背景】段；3D 镜的生图 /
# 视频 prompt 空间层 100% 来自本段，LLM 叙事文字不再承担空间语义。

_ACTOR_CHEST_HEIGHT_M = 1.2   # 「角色身后背景物」射线取胸口高度
_BACKDROP_EPS = 1e-3


def _visible_bbox_center_zone(visible_ndc: List[Tuple[float, float]]) -> str:
    """可见样本的**包围盒中心** → 画面位置词。

    不用可见采样均值：2.2 米高的大门按采样均值会被算成「画面右下角」
    （下半部分采样点更密），包围盒中心才是可见部分的实际位置。
    """
    if not visible_ndc:
        return ""
    xs = [v[0] for v in visible_ndc]
    ys = [v[1] for v in visible_ndc]
    return _ndc_zone_word((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0)


def _ray_hits_block_beyond(
    eye: Tuple[float, float, float],
    aim: Tuple[float, float, float],
    block: Dict[str, Any],
    t_min: float,
) -> Optional[float]:
    """eye→aim 三维射线在参数 t > t_min 处命中体块的入点 t（未命中 None）。

    t 以「eye→aim」为 1 归一；t_min 传角色所在 t 即「打到角色身后的块」。
    slab 相交与 _segment_hits_box_before_actor 同公式。
    """
    try:
        ex, ey, ez = (float(eye[0]), float(eye[1]), float(eye[2]))
        ax, ay, az = (float(aim[0]), float(aim[1]), float(aim[2]))
        min_x, max_x = float(block["min_x"]), float(block["max_x"])
        min_y = float(block.get("y") or 0.0)
        max_y = min_y + abs(float(block.get("h") or 1.0))
        min_z, max_z = float(block["min_z"]), float(block["max_z"])
    except (KeyError, TypeError, ValueError):
        return None
    dx, dy, dz = ax - ex, ay - ey, az - ez

    def _slab(o: float, d: float, lo: float, hi: float) -> Optional[Tuple[float, float]]:
        if abs(d) < 1e-9:
            return (float("-inf"), float("inf")) if lo <= o <= hi else None
        t0, t1 = (lo - o) / d, (hi - o) / d
        return (min(t0, t1), max(t0, t1))

    sx = _slab(ex, dx, min_x, max_x)
    sy = _slab(ey, dy, min_y, max_y)
    sz = _slab(ez, dz, min_z, max_z)
    if sx is None or sy is None or sz is None:
        return None
    t_enter = max(sx[0], sy[0], sz[0])
    t_exit = min(sx[1], sy[1], sz[1])
    if t_exit < t_enter or t_exit < _BACKDROP_EPS:
        return None
    t_hit = max(t_enter, _BACKDROP_EPS)
    if t_hit <= t_min + _BACKDROP_EPS:
        return None
    return t_hit


def build_background_facts(
    camera: Dict[str, Any],
    actors: Dict[str, Tuple[float, float]],
    stage_blocks: Optional[List[Dict[str, Any]]] = None,
    aspect: Optional[float] = None,
    max_items: Optional[int] = None,
) -> Dict[str, Any]:
    """派生空间事实（纯函数，storyboard_spatial_prompt_plan.md P3）。

    返回：
    - in_frame_blocks: [{name, zone}]——入画大件 + 画面位置词（**可见包围盒
      中心**口径，与 stage_block_visibility 的采样均值不同源）；
    - actor_backdrops: [{name, backdrop}]——每个在画角色「身后的背景物」：
      从 eye 穿过角色胸口（三维射线）打到角色之后的第一个体块名；打空报
      「布景缺口」（布景世界在该方向没有背景体块，生图会自由发挥背景）；
    - behind_camera: [name]——机位身后体块清单（任何向前拍都不可能入画）。

    条数受 SPATIAL_DERIVED_FACTS_MAX_ITEMS 限制（防 prompt 膨胀）；解析失败
    各项为空表（fail-open，不影响构图指令主体）。
    """
    facts: Dict[str, Any] = {
        "in_frame_blocks": [],
        "actor_backdrops": [],
        "behind_camera": [],
    }
    if not camera:
        return facts
    limit = int(max_items or SpatialPromptConstants.SPATIAL_DERIVED_FACTS_MAX_ITEMS)
    blocks = [b for b in (stage_blocks or []) if isinstance(b, dict)]
    # 机位身后 / 入画清单：stage_block_visibility（需要画幅，缺则退化）
    vis_list = stage_block_visibility(camera, blocks, aspect) if blocks else []
    for item in vis_list:
        if item.get("reason") == "机位身后":
            facts["behind_camera"].append(str(item.get("name") or ""))
        elif item.get("visibility") == STAGE_VIS_IN_FRAME:
            facts["in_frame_blocks"].append({
                "name": str(item.get("name") or ""),
                "zone": str(item.get("zone") or ""),
            })
    facts["behind_camera"] = facts["behind_camera"][:limit]
    facts["in_frame_blocks"] = facts["in_frame_blocks"][:limit]
    # 角色「身后背景物」：eye→胸口射线，打到角色之后（t > t_actor）的最近体块
    try:
        eye = tuple(float(v) for v in camera["eye"])
    except (KeyError, TypeError, ValueError):
        return facts
    for name, pos in list(actors.items())[:limit]:
        try:
            aim = (float(pos[0]), _ACTOR_CHEST_HEIGHT_M, float(pos[1]))
        except (TypeError, ValueError):
            continue
        t_actor = 1.0  # 归一化：aim 即角色胸口
        best: Optional[Tuple[float, str]] = None
        for block in blocks:
            block_name = str(block.get("name") or "").strip()
            if not block_name:
                continue
            t_hit = _ray_hits_block_beyond(eye, aim, block, t_min=t_actor)
            if t_hit is not None and (best is None or t_hit < best[0]):
                best = (t_hit, block_name)
        facts["actor_backdrops"].append({
            "name": name,
            "backdrop": best[1] if best else "布景缺口",
        })
    return facts


def background_segment_text(
    facts: Optional[Dict[str, Any]],
    camera: Optional[Dict[str, Any]] = None,
    chain_codes: Optional[List[str]] = None,
    anchors: Optional[Dict[str, Any]] = None,
    frame_list: str = "",
) -> str:
    """派生事实 + 机位偏转角 →【机位朝向与背景】段（无可用事实返回空串）。

    偏转角：本镜机位罗盘方位角对 location 基准锚点方位角的差；≥120° 注
    「反打」、≥45° 注「侧打」，其余不注（正打不占 prompt 字数）。

    基准锚点优先级（GLB 唯一权威 §30，以世界元数据为准）：调用方经
    ``anchors`` 传入已按权威源解析的双锚点（resolve_location_anchors 口径）
    时**只认它**——dict 里没有 default 就是无基准、不注偏转角（GLB 绑定
    场景无 anchor_json 即此情形，不再拿旧体块世界的 setAnchor 当基准）；
    调用方未解析（None）才回退 chain_codes 末尾的 setAnchor 行。

    frame_list：GLB 场景的「本镜入画清单」正文（frame_list.glb_frame_list_text），
    接在派生事实之后、收尾句之前；空串时本段逐字节不变。
    """
    if not isinstance(facts, dict):
        return ""
    parts: List[str] = []
    yaw_note = ""
    if camera:
        try:
            default_anchor = None
            if isinstance(anchors, dict):
                default_anchor = anchors.get("default")
            else:
                extracted = extract_anchor_cameras(
                    normalize_three_scene_code("\n".join(chain_codes or []))
                )
                default_anchor = (
                    extracted.get("default") if isinstance(extracted, dict) else None
                )
            if default_anchor and default_anchor.get("eye") and default_anchor.get("target"):
                shot_yaw = camera_yaw_deg(camera.get("eye"), camera.get("target"))
                base_yaw = camera_yaw_deg(default_anchor["eye"], default_anchor["target"])
                if shot_yaw is not None and base_yaw is not None:
                    offset = abs((shot_yaw - base_yaw + 180.0) % 360.0 - 180.0)
                    if offset >= 120.0:
                        yaw_note = f"本镜机位相对场景默认视角偏转约 {offset:.0f}°（反打）"
                    elif offset >= 45.0:
                        yaw_note = f"本镜机位相对场景默认视角偏转约 {offset:.0f}°（侧打）"
        except Exception:
            yaw_note = ""
    if yaw_note:
        parts.append(yaw_note)
    in_frame = [
        f"{item['name']}在{item['zone'] or '画面内'}"
        for item in (facts.get("in_frame_blocks") or [])
        if item.get("name")
    ]
    if in_frame:
        parts.append("画面背景与入画大件为：" + "、".join(in_frame))
    backdrops = [
        f"{item['name']}身后的背景是{item['backdrop']}"
        for item in (facts.get("actor_backdrops") or [])
        if item.get("name")
    ]
    if backdrops:
        parts.append("；".join(backdrops))
    behind = [n for n in (facts.get("behind_camera") or []) if n]
    if behind:
        parts.append("、".join(behind) + "在机位身后，不得入画")
    frame_text = str(frame_list or "").strip()
    if frame_text:
        parts.append(frame_text)
    if not parts:
        return ""
    # 入画清单自带句号：接在它后面不再加「；」，收尾句号也不重复（不带清单时与逐项 join 等价）
    body = ""
    for part in parts:
        if body and not body.endswith("。"):
            body += "；"
        body += part
    return (
        "【机位朝向与背景】" + body + ("" if body.endswith("。") else "。")
        + "画面描述与本段冲突时以本段为准。"
    )


# 描述子句切分（与 build_plate_isolation_prompt._contradiction_clause 同口径）
_STAGE_CONFLICT_CLAUSE_SPLIT_RE = r"[。；！？\n，,]"


def desc_stage_conflicts(
    desc: Any,
    vis_list: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """描述点名、但本镜机位看不到/只露一角的布景冲突（确定性，无词表）。

    点名判定 = 基名或任一成员全名以子串形式出现在描述里（储物柜A~D 与
    「储物柜」互认）。冲突判定 = 该基名组**没有任何成员完整入画**且最佳
    可见性为 edge/off_frame——有成员入画即放行（横屏全景里「沿墙排开储物
    柜」是事实，不能误伤）。已知局限：描述叫法与世界块名不同源（「高窗」vs
    「窗框」「方镜」vs「镜子」）时子串不命中，漏检由生图侧构图指令兜底。
    返回 [{label, kind, clause, fact}]：kind∈{off,edge}；clause=描述首个
    命中子句（供诊断/覆盖句引用原文）；fact=该组事实行。
    """
    text = str(desc or "").strip()
    if not text or not vis_list:
        return []
    groups: List[Tuple[str, List[Dict[str, Any]]]] = []
    index_by_base: Dict[str, int] = {}
    for item in vis_list:
        base = _stage_base_group_name(item["name"])
        if base in index_by_base:
            groups[index_by_base[base]][1].append(item)
        else:
            index_by_base[base] = len(groups)
            groups.append((base, [item]))
    conflicts: List[Dict[str, Any]] = []
    clauses = [
        clause.strip()
        for clause in re.split(_STAGE_CONFLICT_CLAUSE_SPLIT_RE, text)
        if clause.strip()
    ]
    for base, items in groups:
        names = [base] + [str(item["name"]) for item in items]
        mentioned_clause = next(
            (clause for clause in clauses if any(name in clause for name in names)),
            None,
        )
        if not mentioned_clause:
            continue
        best = min(items, key=lambda item: (
            0 if item["visibility"] == STAGE_VIS_IN_FRAME
            else 1 if item["visibility"] == STAGE_VIS_EDGE else 2,
            item["dist"],
        ))
        if best["visibility"] == STAGE_VIS_IN_FRAME:
            continue
        member_line = (
            f"{best['name']}{_stage_vis_phrase(best)}"
            if len(items) == 1
            else "、".join(f"{item['name']}{_stage_vis_phrase(item)}" for item in items)
        )
        conflicts.append({
            "label": base,
            "kind": "edge" if best["visibility"] == STAGE_VIS_EDGE else "off",
            "clause": mentioned_clause,
            "fact": f"{member_line}",
        })
    return conflicts


__all__ = [
    "background_segment_text",
    "build_background_facts",
    "build_composition_directive",
    "build_directive_for_scene",
    "desc_stage_conflicts",
    "directive_offscreen_names",
    "facing_camera_label",
    "mentioned_frame_conflicts",
    "replay_actor_chain",
    "replay_prop_chain",
    "replay_stage_blocks",
    "stage_block_visibility",
    "stage_visibility_fact_lines",
    "tan_h_from",
]
