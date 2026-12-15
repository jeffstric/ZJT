"""分镜 three.js 场景代码「站位碰撞守卫」（社区/企业通用，纯函数无 IO）。

LLM 直出的 three_scene_code 常把两个角色的站位写到几乎重合（真实素材
0.10m，人偶含手臂半宽 0.35m，两偶完全穿模且持续多镜）。本模块按链重放
语义对每镜做确定性校验与修复：人-人中心距低于阈值时沿连线推开（优先移动
本镜 makeActor/moveActor 触及的角色，链存量碰撞对半推），改写该角色在本镜
的调用参数；本镜无调用点（上游/seed 带入）时在最后一个 setCamera 前追加
一行增量 moveActor 修正。修复不写库，只体现在预览接口响应与拆分落库前的
确定性兜底（与景别取景守卫 three_framing 同构、同挂点、先于取景执行——
机位取景必须按修复后的站位校验）。

人-道具不做自动修复：手持/拿起是合法贴身语义（真实素材魔杖 0.16m 就是
"手捏魔杖"），与穿模在坐标上不可分。道具球心距最近角色站位 < 0.12m（球
几乎完全嵌入身体中轴）只出 warning 提示，链内同 (道具, 角色) 对只报一次，
交给用户/上游判断。

体块（makeStage）**站立角色参与碰撞**（2026-11-21 拍板更新，用户指令
「避免物体出现碰撞」，案例=故事板16 分镜1 李卫国站立进长凳，脚插进
0.45m 高凳体；2026-12-01 判定升级，案例=故事板3 分镜16 程婉 pose 0.8
手穿门板——站位中心在门板盒外 0.12m，躯干与前伸手穿进门模型）：

判定口径（XZ 盒 + 躯干嵌入线）：
- 站位中心点在体块 XZ 盒内（严格不等）→ 碰撞（既有口径不动）；
- 站位中心点在盒外、但到盒面的距离 < 躯干半径（0.20m，按 GLB 人偶
  髋/肩实测半宽）→ 碰撞——身体躯干已嵌入体块表面，预览肉眼可见穿模
  （真机分镜16：中心距门板 0.12m，GLB 前伸手 z+0.33~0.39，手臂整段
  穿门）。手指轻触（距离 ≥0.20m）不触发，贴靠合法不误伤。
- 推出目标 = 体块表面外 + 人偶半宽余量（0.35，含手臂/前伸手），
  与既有盒内推出的落点口径一致；迭代解连锁。

豁免口径（三层既有 + 坐姿豁免收窄）：
- y 区间预筛（顶灯/窗/门楣块底高于人偶头顶自动豁免）、贴地薄块豁免
  （地面是承载面不是碰撞物）不变；
- **坐姿豁免收窄**（2026-12-01）：pose<1 不再全豁免，只对「坐具级矮块」
  （块顶 ≤ STAGE_SEAT_TOP_MAX 0.8m：凳/椅/沙发/床/桌面）豁免——
  「坐在长凳上」与「嵌进去」在只有 XZ 盒的几何里不可分，坐具上豁免；
  门/墙/高柜等高块 pose<1 仍参与碰撞（真机分镜16 程婉 pose 0.8「半蹲
  半站伸手触门把」被旧全豁免放行，手臂穿门）。真机分镜2/3 坐同一条
  长凳（pose 0.55，块顶 0.45 ≤ 0.8）仍是合法语义，活体回归夹具不动。

持握前伸（2026-12-01 第三层，案例=故事板6 分镜12 陆鸣 facing -90 持握
距门 0.32m——躯干半径 0.20 不触发，但持握扬起的前伸手掌（GLB 实测掌距
站位 0.37~0.45m）穿进 307墨绿门 盒体）：持有道具的角色（hold 链与前端
assignHold/clearHold 同语义：moveProp 不带 hold = 放下），手臂 y 带
（站 [0.80,1.30] / 坐 [0.40,0.90]）与体块 y 区间相交、且手掌（GLB
raised hand 实测局部坐标按 facing 旋转）落入体块 XZ 盒 → 碰撞；推出 =
手掌沿「体块中心→手掌」射线出盒 + 净距 0.05，角色同步平移（手臂保持
前伸）。站姿伸手越过桌面（顶 0.75 不与站姿手臂带相交）不判、坐姿伸向
坐具由坐具豁免放行——合法持物构图不误伤。
人-人 0.65/0.70 推开语义、道具嵌身只提示、道具重合偏移
等既有拍板全部不动。

几何参数按前端预览实际渲染取值：web/js/storyboard/spatial_3d_preview.js
buildPreviewMannequin 人偶半宽约 0.35m（含手臂）。道具外形由 makeProp 的
build 画出，缺省是半径 0.16m 的球。嵌身判断仍用道具中心点距离，不按网格体积。
与 three_framing 共享代码解析契约，改动需两侧同步。
"""
import math
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from services.storyboard_spatial.three_code import NUM_RE as _NUM_RE
from services.storyboard_spatial.three_code import normalize_entity_name, normalize_three_scene_code
from .prop_build_registry import list_prop_calls

# ---- 碰撞几何参数（米，按预览人偶实际渲染尺寸） ----
ACTOR_HALF_WIDTH = 0.35            # 人偶含手臂半宽（与 FRAMING_ACTOR_HALF_WIDTH 一致）
COLLISION_ACTOR_MIN_DIST = 0.65    # 人-人最小中心距（0.35*2=0.70，留 5cm 紧贴余量）
COLLISION_ACTOR_TARGET_DIST = 0.70  # 推开目标中心距（肩并肩不穿模）
PROP_RADIUS = 0.16                 # 缺省圆球半径。嵌身判断用中心距，不看 rod/box 网格
PROP_EMBED_MAX_DIST = 0.12         # 道具球心距最近角色低于此视为嵌进身体中轴（仅提示）
# 道具与角色完全重合（<PROP_COINCIDE_MAX_DIST）判为摆位错误自动偏移：
# 真正握在手里的道具由预览按 hold 放到掌心，不靠这里改坐标。
# 没写 hold、却和角色站位完全重合的道具，会让机位怼拍时人/道具无法区分
# （真实素材 163：人灯同点 + 怼灯特写，生图主体全指向道具）。
# 这种重合推到身前，消除坐标歧义。已经分开的贴身道具不动。
PROP_COINCIDE_MAX_DIST = 0.15
PROP_COINCIDE_TARGET = 0.35        # 偏移到角色身前该距离
COLLISION_MAX_ITERS = 3            # 连锁碰撞迭代上限
# 完全重合（d≈0）时的确定性默认推开方向（不用随机，保证修复可复现）
_DEGENERATE_DIR = (1.0, 0.0)

# ---- 体块（makeStage）碰撞参数（2026-11-21 站立角色不穿家具） ----
STAGE_MANNEQUIN_HEIGHT = 1.75      # 预览人偶身高（与 three_framing.MANNEQUIN_HEIGHT 同值镜像，
                                   # 不能反向 import——three_framing 已 import 本模块）
STAGE_GROUND_MAX_H = 0.15          # 贴地薄块豁免线：h ≤ 此值且 y ≤ STAGE_GROUND_MAX_Y 视为
STAGE_GROUND_MAX_Y = 0.15          # 地面/地垫/地台（本案地面 h=0.06；常见地台 0.1~0.15）
STAGE_ESCAPE_MARGIN = ACTOR_HALF_WIDTH  # 推出体外缘的人偶半宽余量（0.35，同半宽口径）
# ---- 判定升级（2026-12-01 手穿门板案）：躯干嵌入触发线 + 坐具高度豁免线 ----
STAGE_TORSO_RADIUS = 0.20          # 躯干半径：站位中心到体块盒面的（外）距离小于此值即判
                                   # 碰撞（GLB 人偶髋/肩实测半宽 ~0.17-0.20；中心在盒内深度
                                   # 按负距离并入同一判据）。手指轻触（≥0.20m）不触发。
STAGE_SEAT_TOP_MAX = 0.80          # 坐具高度上限（米）：pose<1 仅豁免块顶 ≤ 此值的体块
                                   # （凳 0.45/椅 0.45/沙发 0.55/床 0.62/桌面 0.75~0.8）；
                                   # 门 2.05/墙 2.8/高柜等更高块 pose<1 仍参与碰撞。
# ---- 持握前伸（2026-12-01 陆鸣持握穿门案）：手掌包络 + 手臂 y 带 ----
STAGE_HOLD_REACH_CLEARANCE = 0.05  # 推出后手掌与体块盒面的净距（米）
# GLB 人偶持握扬起手实测局部坐标（mannequin_landmarks.json raised hand：
# x=左右 lateral / z=前伸 reach；站姿扬臂上臂 -62° 前臂 +35°，见
# spatial_mannequin_glb.swingHoldArm；由 web/tests/spatial_mannequin_landmarks.test.js
# 从现役 manny_mannequin.glb 实测生成，改 JSON 必须同步本表）。躯干半径 0.20
# 只覆盖身体——持握角色前伸手（掌距站位 0.37~0.45m）越盒面即穿模（真机故事板6
# 分镜12：陆鸣 facing -90 距门 0.32m，躯干不触发，右手掌 (-0.69,1.60) 穿进
# 307墨绿门 盒 x∈[-0.71,-0.65]）。
_HOLD_HAND_LOCAL = {
    ("stand", "left"): (0.189, 0.403),
    ("stand", "right"): (-0.196, 0.370),
    ("sit", "left"): (0.189, 0.451),
    ("sit", "right"): (-0.196, 0.399),
}
# 手臂 y 带（肩→掌）：与体块 y 区间相交才判。站姿掌 y≈1.13~1.19、坐姿 ≈0.64~0.70；
# 站姿伸手越过桌面（顶 0.75）不判、坐姿伸向坐具由坐具豁免放行（与躯干口径一致）。
_HOLD_ARM_BAND_STAND = (0.80, 1.30)
_HOLD_ARM_BAND_SIT = (0.40, 0.90)

# 诊断 code（前端诊断列表通用渲染，无需专门适配）
DIAG_ACTORS_REPAIRED = "collision_actors_repaired"
DIAG_PROP_EMBEDDED = "collision_prop_embedded"
DIAG_PROP_RELOCATED = "collision_prop_relocated"
DIAG_UNRESOLVED = "collision_unresolved"
DIAG_ACTOR_IN_STAGE = "collision_actor_in_stage"

_ACTOR_PROP_CALL_RE = re.compile(
    r"(?<![A-Za-z0-9_$])(makeActor|moveActor|makeProp|moveProp)\(\s*['\"]?([^'\",()]*?)['\"]?\s*,",
)
_SET_CAMERA_NAME_RE = re.compile(r"(?<![A-Za-z0-9_$])setCamera\s*\(")


def _fmt(value: float) -> str:
    return f"{round(float(value), 2):g}"


def _find_call_span(code: str, start: int) -> Optional[Tuple[int, int]]:
    """从参数区起点做括号深度匹配，返回 (args_start, close_idx)；失败 None。

    镜像 three_framing._find_last_set_camera 的深度计数法（调用名起点在
    start 之前，调用体内无嵌套字符串括号的 LLM 契约形态）。
    """
    depth = 1
    i = start
    while i < len(code) and depth > 0:
        ch = code[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        i += 1
    if depth != 0:
        return None
    return start, i - 1


def _split_top_level_args(text: str) -> List[str]:
    """按顶层逗号分割参数文本（{}, [], () 内的逗号不算）。"""
    parts: List[str] = []
    buf: List[str] = []
    depth = 0
    for ch in text:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return parts


def parse_actor_prop_calls(code: Any) -> List[Dict[str, Any]]:
    """按出现顺序解析本镜 makeActor/moveActor/makeProp/moveProp 调用。

    返回 [{'kind': 'actor'|'prop', 'name', 'x', 'z'}]；只认「字符串名 +
    数值参数」的规范形态，解析不了的调用整体忽略（fail-open，绝不抛错）。
    """
    text = normalize_three_scene_code(code)
    events: List[Dict[str, Any]] = []
    for match in _ACTOR_PROP_CALL_RE.finditer(text):
        kind = "actor" if "Actor" in match.group(1) else "prop"
        name = (match.group(2) or "").strip()
        if not name:
            continue
        span = _find_call_span(text, match.end())
        if span is None:
            continue
        _, close_idx = span
        nums = _NUM_RE.findall(text[match.end(): close_idx])
        if len(nums) < 2:
            continue
        events.append({
            "kind": kind,
            "name": name,
            "x": float(nums[0]),
            "z": float(nums[1]),
        })
    return events


def parse_actor_positions(code: Any) -> Dict[str, Tuple[float, float]]:
    """本镜代码的最终角色位置表 {name: (x, z)}（同名后写覆盖先写）。"""
    positions: Dict[str, Tuple[float, float]] = {}
    for event in parse_actor_prop_calls(code):
        if event["kind"] == "actor":
            positions[event["name"]] = (event["x"], event["z"])
    return positions


_POSE_OPT_RE = re.compile(r"pose\s*:\s*([0-9.]+)")


_FACING_OPT_RE = re.compile(r"facing\s*:\s*(-?[0-9.]+)")


def parse_actor_poses(code: Any) -> Dict[str, float]:
    """本镜代码**带 pose 选项**的角色姿态比例表 {name: pose}。

    只收录显式写了 pose 的调用（makeActor/moveActor 语义不同：
    makeActor 不写 pose = 新角色默认站姿 1.0；moveActor 不写 = 沿用
    之前的姿态）。链重放（replay_actor_poses）据此与前端沙箱的
    actorPoses 同语义。
    """
    poses: Dict[str, float] = {}
    text = normalize_three_scene_code(code)
    for match in _ACTOR_PROP_CALL_RE.finditer(text):
        if "Actor" not in match.group(1):
            continue
        name = (match.group(2) or "").strip()
        if not name:
            continue
        span = _find_call_span(text, match.end())
        if span is None:
            continue
        _, close_idx = span
        opt = _POSE_OPT_RE.search(text[match.end(): close_idx])
        if opt:
            try:
                poses[name] = float(opt.group(1))
            except ValueError:
                continue
    return poses


def apply_actor_pose_events(pose_state: Dict[str, float], code: Any) -> None:
    """把单镜代码的角色姿态事件按序并入链状态（replay_actor_poses 的增量版）。

    与前端沙箱 applyPose 语义一致：makeActor 不带 pose = 站姿 1.0；
    moveActor 不带 pose = 沿用之前姿态；startScene 清空。供
    repair_code_sequence 逐镜维护站立判定用的姿态链。
    """
    text = normalize_three_scene_code(code)
    if not text:
        return
    if "startScene(" in text:
        pose_state.clear()
    for match in _ACTOR_PROP_CALL_RE.finditer(text):
        if "Actor" not in match.group(1):
            continue
        name = (match.group(2) or "").strip()
        if not name:
            continue
        span = _find_call_span(text, match.end())
        if span is None:
            continue
        _, close_idx = span
        opt = _POSE_OPT_RE.search(text[match.end(): close_idx])
        if opt:
            try:
                pose_state[name] = float(opt.group(1))
            except ValueError:
                continue
        elif "makeActor" in match.group(1):
            pose_state[name] = 1.0
        # moveActor 不带 pose：沿用（键已存在则不动，不存在则不登记）


def replay_actor_poses(codes: Any) -> Dict[str, float]:
    """按镜序重放角色姿态比例链（startScene 清空、同名覆盖）。

    与前端沙箱 applyPose 语义一致：makeActor 不带 pose = 站姿 1.0；
    moveActor 不带 pose = 沿用之前姿态。返回 {name: pose}。
    """
    poses: Dict[str, float] = {}
    for code in codes or []:
        apply_actor_pose_events(poses, code)
    return poses


def parse_actor_facings(code: Any) -> Dict[str, float]:
    """本镜代码**带 facing 选项**的角色朝向角度表 {name: 度}。

    与 parse_actor_poses 同口径：只收录显式写了 facing 的调用
    （makeActor/moveActor 的 options 第三参）。
    """
    facings: Dict[str, float] = {}
    text = normalize_three_scene_code(code)
    for match in _ACTOR_PROP_CALL_RE.finditer(text):
        if "Actor" not in match.group(1):
            continue
        name = (match.group(2) or "").strip()
        if not name:
            continue
        span = _find_call_span(text, match.end())
        if span is None:
            continue
        _, close_idx = span
        opt = _FACING_OPT_RE.search(text[match.end(): close_idx])
        if opt:
            try:
                facings[name] = float(opt.group(1))
            except ValueError:
                continue
    return facings


def apply_actor_facing_events(facing_state: Dict[str, float], code: Any) -> None:
    """把单镜代码的角色朝向事件按序并入链状态（replay_actor_facings 的增量版）。

    与前端沙箱语义一致：makeActor 不带 facing = 0；moveActor 不带 facing =
    沿用之前朝向；startScene 清空。供 repair_code_sequence 逐镜维护持握前伸
    判定用的朝向链。
    """
    text = normalize_three_scene_code(code)
    if not text:
        return
    if "startScene(" in text:
        facing_state.clear()
    for match in _ACTOR_PROP_CALL_RE.finditer(text):
        if "Actor" not in match.group(1):
            continue
        name = (match.group(2) or "").strip()
        if not name:
            continue
        span = _find_call_span(text, match.end())
        if span is None:
            continue
        _, close_idx = span
        opt = _FACING_OPT_RE.search(text[match.end(): close_idx])
        if opt:
            try:
                facing_state[name] = float(opt.group(1))
            except ValueError:
                continue
        elif "makeActor" in match.group(1):
            facing_state[name] = 0.0
        # moveActor 不带 facing：沿用（键已存在则不动，不存在则不登记）


def replay_actor_facings(codes: Any) -> Dict[str, float]:
    """按镜序重放角色朝向链（startScene 清空、同名覆盖）。

    与前端沙箱 makeActor/moveActor 语义一致（spatial_3d_preview.js）：
    makeActor 不带 facing = 0；moveActor 不带 facing = 沿用之前朝向。
    返回 {name: 度数}，供构图指令输出人物相对镜头的水平机位档位。
    """
    facings: Dict[str, float] = {}
    for code in codes or []:
        apply_actor_facing_events(facings, code)
    return facings


def apply_prop_hold_events(hold_state: Dict[str, Tuple[str, str]], code: Any) -> None:
    """把单镜代码的道具持握事件按序并入链状态（与前端 assignHold/clearHold 同语义）。

    makeProp/moveProp 带 hold → 持握（值=(持有者, 手别)）；不带 = 放下/未持握
    （前端 clearHold）；startScene 清空。键为注册键（options.id 非空取 id，
    否则首参，与 PropChainState 同口径）。供 repair_code_sequence 逐镜维护
    持握前伸判定用的持握链。
    """
    text = normalize_three_scene_code(code)
    if not text:
        return
    if "startScene(" in text:
        hold_state.clear()
    for call in list_prop_calls(text):
        key = str(call.prop_id or "").strip() or call.name
        if call.hold_actor:
            hold_state[key] = (call.hold_actor, call.hand or "")
        else:
            hold_state.pop(key, None)


# 人偶色板（镜像前端 ACTOR_PALETTE 顺序：蓝、橙、绿、紫、黄），用于后端
# 推知每个角色的人偶颜色（与前端 actorColorIndex++ 分配一致）。
_ACTOR_PALETTE_LEN = 5
_ACTOR_COLOR_NAMES = {0: "蓝色", 1: "橙色", 2: "绿色", 3: "紫色", 4: "黄色"}


def replay_actor_colors(codes: Any) -> Dict[str, str]:
    """按镜序重放人偶颜色链，返回 {角色名: 中文颜色名}。

    复刻前端 spatial_3d_preview.js 的分配语义：startScene 重置色号；
    每次 makeActor（含对已存在名字的重建）消耗一个色号
    （ACTOR_PALETTE[actorColorIndex++ % len]）；moveActor 对已存在角色
    不变，但对**未创建**角色会隐式 makeActor（沙箱容错语义）——隐式创建
    同样消耗色号。LLM 偶发显式写 options.color 时前端用指定色而后端无法
    推知——该形态极罕见，此处按 palette 顺序近似（fail-open）。

    真机 2026-11-18 分镜4：王小胖在分镜3 才以 moveActor 首次登场
    （从未 makeActor），前端给他分配紫色，后端旧逻辑只数 makeActor，
    「站位身份标识」行漏掉他（只剩橙色人偶=赵志高），颜色锚定少一人。
    """
    colors: Dict[str, str] = {}
    idx = 0
    for code in codes or []:
        text = normalize_three_scene_code(code)
        if not text:
            continue
        if "startScene(" in text:
            colors.clear()
            idx = 0
        for match in _ACTOR_PROP_CALL_RE.finditer(text):
            api = match.group(1)
            if "Actor" not in api:
                continue
            name = (match.group(2) or "").strip()
            if not name:
                continue
            # makeActor 恒消耗（含同名重建）；moveActor 仅隐式创建消耗
            # （名字已存在 = 颜色跟随角色，不消耗）。
            if "makeActor" in api or name not in colors:
                colors[name] = _ACTOR_COLOR_NAMES[idx % _ACTOR_PALETTE_LEN]
                idx += 1
    return colors


def parse_prop_positions(code: Any) -> Dict[str, Tuple[float, float]]:
    """本镜代码的最终道具位置表 {显示名: (x, z)}。

    与前端沙箱同口径（makeProp 按 options.id 登记、moveProp 按注册键解析、
    同键整条覆盖）；两件显示名相同的道具输出「显示名（注册键）」。
    """
    state = PropChainState()
    state.apply(code)
    return state.positions_by_name()


@dataclass
class PropEntry:
    """道具链上的单件道具条目（注册键 → 显示名/位置/持握）。"""
    key: str                      # 注册键：options.id 非空取 id，否则首参（沙箱 propKey 同口径）
    name: str                     # 显示名（makeProp 首参；moveProp 隐式创建时 = 引用文本）
    x: float
    z: float
    y_src: Optional[str] = None   # options.y 的原始文本（None=未写；写回/插入 moveProp 用）
    holder: str = ""              # 持有人（hold）；空 = 未持握
    hand: str = ""                # 手别（hand）


class PropChainState:
    """道具链状态（与前端沙箱 props 注册表同口径）。

    根因修复（2026-12-08，分镜7「笔记本应在画面外」误判案）：旧后端重放器
    只取 makeProp/moveProp 首参当键，不读 options.id——分镜6
    ``makeProp('笔记本电脑', …, {id: 'prop_002'})`` 登记为「笔记本电脑」，
    分镜7 ``moveProp('prop_002', …)`` 另起一条裸 id 条目，道具被拆成两条、
    真实位置挂在裸 id 上，构图指令与成图审查据此把画面中央的笔记本判成
    画面外。本类与沙箱注册键规则（spatial_3d_preview.js propKey =
    ``options.id || 首参``）对齐：

    1. makeProp：按注册键登记；键已存在则整条覆盖（位置、显示名、持握均
       以本次为准，沙箱 ``ctx.props[key] = group`` 同语义）；
    2. moveProp：先按注册键（options.id 或首参）解析；键不命中再按首参
       唯一匹配某条目的显示名（兼容没有 id 的旧道具按显示名移动）；仍不
       命中隐式新建（键 = 注册键，沙箱同样容错并记 replayWarnings），
       隐式创建记录在 implicit_creates；
    3. moveProp 带 hold 设持有人与手别，不带则清空（放下）；y 仅在写了时
       更新；startScene 清空全部条目。

    解析统一走 prop_build_registry.list_prop_calls（正确跳过注释与字符串，
    x/z/y/id/hold/hand/aim 按 key 读）；对外输出（positions_by_name）用
    显示名，不出现裸 id；两件显示名相同的道具输出「显示名（注册键）」。
    """

    def __init__(self) -> None:
        self.entries: Dict[str, PropEntry] = {}   # 保持注册顺序
        self.implicit_creates: List[str] = []     # moveProp 引用了链上不存在的道具

    def clear(self) -> None:
        self.entries.clear()
        self.implicit_creates.clear()

    def resolve_key(self, ref: str) -> Optional[str]:
        """沙箱引用解析口径：ref 是已登记键 → 键；唯一匹配某条目显示名 → 该键；否则 None。"""
        wanted = str(ref or "").strip()
        if not wanted:
            return None
        if wanted in self.entries:
            return wanted
        matched = [key for key, entry in self.entries.items() if entry.name == wanted]
        return matched[0] if len(matched) == 1 else None

    def apply(self, code: Any) -> None:
        """把单镜（或布景世界）代码的道具事件按序并入链状态；startScene 清空。"""
        text = normalize_three_scene_code(code)
        if not text:
            return
        if "startScene(" in text:
            self.clear()
        for call in list_prop_calls(text):
            try:
                x, z = float(call.x_src), float(call.z_src)
            except (TypeError, ValueError):
                continue
            key = str(call.prop_id or "").strip() or call.name
            if call.kind == "make":
                self.entries[key] = PropEntry(
                    key=key, name=call.name, x=x, z=z,
                    y_src=call.y_src,
                    holder=call.hold_actor or "", hand=call.hand or "",
                )
                continue
            resolved = self.resolve_key(call.prop_id or "") or self.resolve_key(call.name)
            if resolved is None:
                # 隐式新建（沙箱 moveProp 容错同款）：键 = 注册键，显示名 = 首参
                self.implicit_creates.append(key)
                self.entries[key] = PropEntry(key=key, name=call.name, x=x, z=z)
                continue
            entry = self.entries[resolved]
            entry.x, entry.z = x, z
            if call.y_src:
                entry.y_src = call.y_src
            if call.hold_actor:
                entry.holder, entry.hand = call.hold_actor, (call.hand or "")
            else:
                entry.holder, entry.hand = "", ""

    def positions_by_key(self) -> Dict[str, Tuple[float, float]]:
        return {key: (entry.x, entry.z) for key, entry in self.entries.items()}

    def positions_by_name(self) -> Dict[str, Tuple[float, float]]:
        """显示名 → 位置；显示名重名时以「显示名（注册键）」区分（不出现裸 id 覆盖）。

        键即显示名的条目（无 id 旧道具/隐式新建）保持裸显示名——后缀只在
        「重名且键不同」时加，避免「手机（手机）」这类重复标注。
        """
        counts: Dict[str, int] = {}
        for entry in self.entries.values():
            counts[entry.name] = counts.get(entry.name, 0) + 1
        out: Dict[str, Tuple[float, float]] = {}
        for entry in self.entries.values():
            if counts[entry.name] > 1 and entry.name != entry.key:
                label = f"{entry.name}（{entry.key}）"
            else:
                label = entry.name
            out[label] = (entry.x, entry.z)
        return out

    def holds_by_key(self) -> Dict[str, Tuple[str, str]]:
        """仅手持条目 {注册键: (持有人, 手别)}（供持握前伸判定）。"""
        return {
            key: (entry.holder, entry.hand)
            for key, entry in self.entries.items()
            if entry.holder
        }

    @classmethod
    def from_positions(cls, positions: Optional[Dict[str, Tuple[float, float]]]) -> "PropChainState":
        """旧口径 dict（{名: (x, z)}）播种：名兼作注册键与显示名（兼容直接调用方）。"""
        state = cls()
        for name, pos in (positions or {}).items():
            try:
                x, z = float(pos[0]), float(pos[1])
            except (TypeError, ValueError, IndexError):
                continue
            key = str(name)
            state.entries[key] = PropEntry(key=key, name=key, x=x, z=z)
        return state


# ---- 代码改写 ----

def _find_last_actor_call(
    code: str, name: str,
) -> Optional[Tuple[str, int, int, int]]:
    """定位该角色（归一化名匹配）最后一次 makeActor/moveActor 调用。

    返回 (调用名, call_start, args_start, close_idx)；无则 None。

    两档匹配（2026-12-04 张伟/张伟杰案）：精确档（归一化后相等）优先，
    包含档（互相包含，镜像 three_framing.match_actor_names 兜底）只在
    精确档缺席时启用；档内仍取最后一次调用。旧实现单档混排取最后——
    链上同时有「张伟」与「张伟杰」时，修张伟会命中位置更靠后的张伟杰
    调用（归一化包含），把别人的站位改写掉。
    """
    wanted = normalize_entity_name(name)
    if not wanted:
        return None

    last_exact = None
    last_containment = None
    for match in _ACTOR_PROP_CALL_RE.finditer(code):
        if "Actor" not in match.group(1):
            continue
        norm = normalize_entity_name((match.group(2) or "").strip())
        if not norm:
            continue
        exact = norm == wanted
        if not exact and not (norm in wanted or wanted in norm):
            continue
        span = _find_call_span(code, match.end())
        if span is None:
            continue
        args_start, close_idx = span
        hit = (match.group(1), match.start(), args_start, close_idx)
        if exact:
            last_exact = hit
        else:
            last_containment = hit
    return last_exact if last_exact is not None else last_containment


def _with_number_option(options: str, key: str, value: float) -> str:
    """在 actor options 对象里写入/替换数值键（facing/pose），保留其他键。

    options 不是对象字面量时原样返回（只改 x,z，不臆造参数形态）。
    """
    text = str(options or "").strip()
    formatted = _fmt(value)
    if not text.startswith("{") or not text.endswith("}"):
        return text
    pattern = re.compile(rf"\b{re.escape(key)}\s*:\s*[-+]?(?:\d+\.?\d*|\.\d+)")
    if pattern.search(text):
        return pattern.sub(f"{key}: {formatted}", text, count=1)
    inner = text[1:-1].strip()
    if not inner:
        return "{" + f"{key}: {formatted}" + "}"
    return "{" + inner.rstrip().rstrip(",") + f", {key}: {formatted}" + "}"


def _with_facing_option(options: str, facing: float) -> str:
    return _with_number_option(options, "facing", facing)


def _with_pose_option(options: str, pose: float) -> str:
    return _with_number_option(options, "pose", pose)


def rewrite_actor_call(
    code: Any,
    name: str,
    x: float,
    z: float,
    *,
    facing: Optional[float] = None,
    pose: Optional[float] = None,
) -> str:
    """把修复后的站位写回该角色在本镜最后一次 makeActor/moveActor 调用。

    重放语义下最后一次调用生效，改写它即改写终态；无调用点时代码原样
    返回（守卫只修不造，插入走 insert_move_actor_before_camera）。
    facing/pose 非 None 时同步更新 options 对应键，其余 options 原样保留。
    """
    src = str(code or "")
    found = _find_last_actor_call(src, name)
    if found is None:
        return src
    _, _, args_start, close_idx = found
    # 正则已消费「调用名(名字,」——args 从 x 起：[x, z, options...]（options 保留原样）
    parts = _split_top_level_args(src[args_start:close_idx])
    if len(parts) < 2:
        return src
    # 统一规范化为 ", x, z, options"（单空格分隔，抹平 LLM 源码格式差异）
    stripped = [p.strip() for p in parts]
    stripped[0] = _fmt(x)
    stripped[1] = _fmt(z)
    if facing is not None or pose is not None:
        if len(stripped) < 3:
            stripped.append("{}")
        if facing is not None:
            stripped[2] = _with_facing_option(stripped[2], facing)
        if pose is not None:
            stripped[2] = _with_pose_option(stripped[2], pose)
    return src[:args_start] + " " + ", ".join(stripped) + src[close_idx:]


def _prop_call_args_span(code: str, call: Any) -> Optional[Tuple[int, int]]:
    """PropCall 在源码里「首参之后 → 闭括号」的参数区跨度（改写 x,z 用）。

    list_prop_calls 已解析出首参原始字面量（含引号），从它后面跳过一个
    顶层逗号即 x 参数起点；闭括号下标 = call.end - 1。
    """
    text = code[call.start:call.end]
    name_idx = text.find(call.name_literal)
    if name_idx < 0:
        return None
    index = name_idx + len(call.name_literal)
    while index < len(text) and text[index] in " \t\r\n":
        index += 1
    if index < len(text) and text[index] == ",":
        index += 1
    return call.start + index, call.end - 1


def _find_last_prop_call(
    code: str, key: str, display_name: str = "",
) -> Optional[Tuple[int, int, int]]:
    """定位该道具最后一次 makeProp/moveProp 调用。

    返回 (call_start, args_start, close_idx)；无则 None。按注册键匹配
    （options.id 非空取 id，否则首参，与沙箱 propKey 同口径）；键不命中时
    回退「无 id 调用的首参 == 显示名」精确匹配（与 PropChainState.moveProp
    的显示名解析容差同口径）。
    """
    wanted_key = str(key or "").strip()
    wanted_name = str(display_name or "").strip()
    if not wanted_key and not wanted_name:
        return None
    last = None
    for call in list_prop_calls(code):
        ref = str(call.prop_id or "").strip() or call.name
        matched = bool(wanted_key) and ref == wanted_key
        if not matched and not call.prop_id and wanted_name:
            matched = call.name == wanted_name
        if not matched:
            continue
        span = _prop_call_args_span(code, call)
        if span is None:
            continue
        args_start, close_idx = span
        last = (call.start, args_start, close_idx)
    return last


def insert_move_prop_before_camera(
    code: Any,
    name: str,
    x: float,
    z: float,
    *,
    y_src: Optional[str] = None,
    holder: str = "",
    hand: str = "",
) -> str:
    """在最后一个 setCamera 前插入一行增量 moveProp（道具链存量修正用）。

    y_src/holder/hand 非空时写入 options——继承道具（本镜无调用点）的原有
    高度与持握必须随位置修正一起带上，否则插入的 moveProp 会把手持道具
    变成放下、把架空的道具摔回默认高度。
    """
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
    options: List[str] = []
    if y_src:
        options.append(f"y: {y_src}")
    if holder:
        options.append(f"hold: '{holder}'")
    if hand:
        options.append(f"hand: '{hand}'")
    options_text = ", {" + ", ".join(options) + "}" if options else ""
    insert = f"{indent}moveProp('{name}', {_fmt(x)}, {_fmt(z)}{options_text});\n"
    return src[:line_start] + insert + src[line_start:]


def rewrite_prop_call(
    code: Any,
    name: str,
    x: float,
    z: float,
    *,
    display_name: str = "",
) -> str:
    """把修复后的位置写回该道具在本镜最后一次 makeProp/moveProp 调用。

    name 为注册键（options.id 非空取 id，否则首参）；display_name 提供时
    允许按显示名精确匹配旧式无 id 调用（链重放容差同口径）。其余参数
    （y/hold/hand/build）原样保留。
    """
    src = str(code or "")
    found = _find_last_prop_call(src, name, display_name)
    if found is None:
        return src
    _, args_start, close_idx = found
    # 首参之后的参数区：[x, z, options...]（options 原样保留）
    parts = [seg.strip() for seg in _split_top_level_args(src[args_start:close_idx])]
    if len(parts) < 2:
        return src
    parts[0] = _fmt(x)
    parts[1] = _fmt(z)
    return src[:args_start] + " " + ", ".join(parts) + src[close_idx:]


def insert_move_actor_before_camera(
    code: Any,
    name: str,
    x: float,
    z: float,
    *,
    facing: Optional[float] = None,
    pose: Optional[float] = None,
) -> str:
    """在最后一个 setCamera 前插入一行增量 moveActor 修正（链存量碰撞用）。

    facing/pose 非 None 时写入 options；无 setCamera 时返回原码（此时代码
    本身已有 camera_missing 质检错误，碰撞守卫不兜底格式崩坏的代码）。
    """
    src = str(code or "")
    last = None
    for match in _SET_CAMERA_NAME_RE.finditer(src):
        last = match
    if last is None:
        return src
    line_start = src.rfind("\n", 0, last.start()) + 1
    indent = src[line_start: last.start()]
    if indent.strip():
        # setCamera 与前一段代码同行（罕见单行形态），退化为行首插入
        indent = ""
        line_start = last.start()
    options = []
    if facing is not None:
        options.append(f"facing: {_fmt(facing)}")
    if pose is not None:
        options.append(f"pose: {_fmt(pose)}")
    options_text = ", {" + ", ".join(options) + "}" if options else ""
    insert = f"{indent}moveActor('{name}', {_fmt(x)}, {_fmt(z)}{options_text});\n"
    return src[:line_start] + insert + src[line_start:]


# ---- 碰撞检测与推开 ----

def _dist(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def compute_collision_pairs(
    positions: Dict[str, Tuple[float, float]],
    min_dist: float = COLLISION_ACTOR_MIN_DIST,
) -> List[Tuple[str, str, float]]:
    """返回中心距 < min_dist 的角色对 [(a, b, dist)]，按距离升序（最严重先修）。"""
    names = list(positions)
    pairs: List[Tuple[str, str, float]] = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            d = _dist(positions[names[i]], positions[names[j]])
            if d < min_dist:
                pairs.append((names[i], names[j], d))
    pairs.sort(key=lambda item: item[2])
    return pairs


def plan_push_apart(
    positions: Dict[str, Tuple[float, float]],
    touched: Set[str],
) -> Dict[str, Tuple[float, float]]:
    """计算推开修复：返回 {name: 新位置}（无需修复返回空表）。

    每对碰撞的 mover 选择：只有一方是本镜调用触及的 → 移动该方（贴上去的
    是本镜剧情动作，微调它的落点）；双方都触及（首镜双人写太近）或都不触及
    （seed 上游带入）→ 沿连线对半推开。迭代解连锁碰撞（推开后压到第三方），
    达到上限仍有碰撞时保留已推结果，由调用方出 unresolved 提示。
    """
    current = dict(positions)
    fixes: Dict[str, Tuple[float, float]] = {}
    for _ in range(COLLISION_MAX_ITERS):
        pairs = compute_collision_pairs(current)
        if not pairs:
            break
        for a, b, _dist_old in pairs:
            pa, pb = current[a], current[b]
            d = _dist(pa, pb)
            if d >= COLLISION_ACTOR_MIN_DIST:
                continue
            if d < 1e-6:
                # 完全重合：按确定性默认方向对半推
                dir_ab = _DEGENERATE_DIR
            else:
                dir_ab = ((pa[0] - pb[0]) / d, (pa[1] - pb[1]) / d)
            gap = COLLISION_ACTOR_TARGET_DIST - d
            a_touched, b_touched = a in touched, b in touched
            if a_touched and not b_touched:
                fixes[a] = (pa[0] + dir_ab[0] * (gap + 0.01), pa[1] + dir_ab[1] * (gap + 0.01))
            elif b_touched and not a_touched:
                fixes[b] = (pb[0] - dir_ab[0] * (gap + 0.01), pb[1] - dir_ab[1] * (gap + 0.01))
            else:
                half = gap / 2.0 + 0.005
                fixes[a] = (pa[0] + dir_ab[0] * half, pa[1] + dir_ab[1] * half)
                fixes[b] = (pb[0] - dir_ab[0] * half, pb[1] - dir_ab[1] * half)
            current = {**current, **fixes}
    return fixes


# ---- 体块（makeStage）碰撞：站立角色不穿家具（2026-11-21） ----

def _point_in_stage_block(x: float, z: float, block: Dict[str, Any]) -> bool:
    """站位中心点是否落在体块 XZ 盒内（严格不等：边缘接触=贴靠合法）。"""
    try:
        return (
            float(block["min_x"]) < x < float(block["max_x"])
            and float(block["min_z"]) < z < float(block["max_z"])
        )
    except (KeyError, TypeError, ValueError):
        return False


def _signed_dist_to_stage_block(x: float, z: float, block: Dict[str, Any]) -> Optional[float]:
    """站位中心到体块 XZ 盒的（有符号）距离：盒外为表面距离（≥0），
    盒内为嵌入深度（负，= -min(到各面距离)）。解析失败返回 None（fail-open）。

    统一盒内/盒外两个旧判据：盒内深度 > 0 或盒外距离 < STAGE_TORSO_RADIUS
    等价于 signed_dist < STAGE_TORSO_RADIUS。
    """
    try:
        min_x, max_x = float(block["min_x"]), float(block["max_x"])
        min_z, max_z = float(block["min_z"]), float(block["max_z"])
    except (KeyError, TypeError, ValueError):
        return None
    dx_out = max(min_x - x, 0.0, x - max_x)
    dz_out = max(min_z - z, 0.0, z - max_z)
    outside = math.hypot(dx_out, dz_out)
    if outside > 0.0:
        return outside
    inside = min(x - min_x, max_x - x, z - min_z, max_z - z)
    return -inside


def _stage_torso_hit(x: float, z: float, block: Dict[str, Any]) -> bool:
    """躯干级嵌入判定：中心在盒内，或中心在盒外但距盒面 < STAGE_TORSO_RADIUS
    （身体躯干/前伸手已穿进体块表面；手指轻触 ≥0.20m 不触发）。"""
    dist = _signed_dist_to_stage_block(x, z, block)
    if dist is None:
        return False
    return dist < STAGE_TORSO_RADIUS


def _stage_seat_exempt(block: Dict[str, Any]) -> bool:
    """坐具级矮块判定（pose<1 豁免的唯一形态）：块顶 ≤ STAGE_SEAT_TOP_MAX。

    「坐在长凳上」与「嵌进去」在只有 XZ 盒的几何里不可分，坐具（凳/椅/
    沙发/床/桌面高度以下）豁免；门/墙/高柜等高块不豁免——半蹲半站贴门
    伸手（真机分镜16 程婉 pose 0.8 手穿门板）必须参与碰撞。
    """
    try:
        top = abs(float(block.get("y") or 0.0)) + abs(float(block.get("h") or 0.0))
    except (TypeError, ValueError):
        return False
    return top <= STAGE_SEAT_TOP_MAX


def _stage_block_collidable(block: Dict[str, Any], mannequin_top: float) -> bool:
    """体块对站姿人偶是否参与碰撞判定（y 区间预筛 + 贴地薄块豁免）。

    1. 贴地薄块（h≤0.15 且 y≤0.15）：地面/地垫/地台是承载面不是碰撞物
       （本案地面 h=0.06、4.2×6 全屋，站立站位中心必然落在里面）；
    2. y 区间不相交（块底 y ≥ 人偶头顶）：顶灯(y 2.78)/窗(y 1.75 起)/
       门楣(y 2.5) 自动豁免，不需要名字黑名单；
    3. 完全在地面以下的块（异常形态）豁免。
    """
    try:
        y = abs(float(block.get("y") or 0.0))
        h = abs(float(block.get("h") or 0.0))
    except (TypeError, ValueError):
        return False
    if h <= STAGE_GROUND_MAX_H and y <= STAGE_GROUND_MAX_Y:
        return False
    if y >= mannequin_top:
        return False
    if y + h <= 0.0:
        return False
    return True


def _plan_stage_escape_target(
    pos: Tuple[float, float],
    block: Dict[str, Any],
    other_blocks: List[Dict[str, Any]],
    visited: Optional[Set[Tuple[float, float]]] = None,
) -> Tuple[float, float]:
    """计算推出目标（两种嵌入形态，落点口径一致=体块表面外 + 人偶半宽余量）：

    - 中心在盒内：沿「体块中心→站位点」方向推到射线出盒点 + 半宽余量；
    - 中心在盒外（躯干嵌入触发）：推到盒面上离站位最近的点、再沿
      「盒面最近点→站位点」方向加半宽余量——把人偶整个身体推出体块表面。
    落点验收与检测同口径（2026-12-01 桌墙夹缝震荡案修正）：主方向与候选
    边都要求**躯干级净空**（不嵌任何其他可碰撞体块、也不在任何体块
    STAGE_TORSO_RADIUS 贴面圈内）——旧口径只查「点不在盒内」，落点贴到
    相邻墙/桌 0.20m 圈内仍被接受，下一轮重查又触发推出，两个相邻体块间
    来回震荡直至迭代上限（真机故事板8 发布终检：程婉在旧木桌/远端墙左段
    间 (1,1.69)→(1,1.85)→(1,1.69) 弹回，遗留「未完全解开」）。受阻时改选
    位移最小的躯干净空边（XZ 盒四边轴向外推半宽余量，含沿墙横滑）；全受阻
    时排除 visited 已访问落点（防 A→B→A 死循环），再退化为主方向
    fail-open（连锁重查与 collision_unresolved 提示兜底）。房间 bounds
    不在本守卫输入内，「出房间」不可判，由 world_bounds 类诊断兜底。
    """
    cx = (float(block["min_x"]) + float(block["max_x"])) / 2.0
    cz = (float(block["min_z"]) + float(block["max_z"])) / 2.0
    px, pz = pos
    inside = _point_in_stage_block(px, pz, block)
    if not inside:
        # 盒外躯干嵌入：盒面最近点 + 外推半宽余量
        near_x = min(max(px, float(block["min_x"])), float(block["max_x"]))
        near_z = min(max(pz, float(block["min_z"])), float(block["max_z"]))
        ox, oz = px - near_x, pz - near_z
        if abs(ox) < 1e-9 and abs(oz) < 1e-9:
            ox, oz = _DEGENERATE_DIR
        onorm = math.hypot(ox, oz)
        primary = (
            near_x + ox / onorm * STAGE_ESCAPE_MARGIN,
            near_z + oz / onorm * STAGE_ESCAPE_MARGIN,
        )
    else:
        dx, dz = px - cx, pz - cz
        if abs(dx) < 1e-9 and abs(dz) < 1e-9:
            # 站位点恰在体块中心：按确定性默认方向推（不用随机，保证可复现）
            dx, dz = _DEGENERATE_DIR
        norm = math.hypot(dx, dz)
        ux, uz = dx / norm, dz / norm
        # 沿射线出盒距离：站位点在盒内，至少一轴有正穿越，取最先穿越的边
        ts: List[float] = []
        if ux > 1e-9:
            ts.append((float(block["max_x"]) - px) / ux)
        elif ux < -1e-9:
            ts.append((float(block["min_x"]) - px) / ux)
        if uz > 1e-9:
            ts.append((float(block["max_z"]) - pz) / uz)
        elif uz < -1e-9:
            ts.append((float(block["min_z"]) - pz) / uz)
        t_exit = min(ts) if ts else 0.0
        primary = (
            px + ux * (t_exit + STAGE_ESCAPE_MARGIN),
            pz + uz * (t_exit + STAGE_ESCAPE_MARGIN),
        )
    primary_revisited = (
        visited is not None
        and (round(primary[0], 6), round(primary[1], 6)) in visited
    )
    if not primary_revisited and not any(
            _stage_torso_hit(primary[0], primary[1], b) for b in other_blocks):
        return primary
    margin = STAGE_ESCAPE_MARGIN
    candidates = (
        (float(block["min_x"]) - margin, pz),
        (float(block["max_x"]) + margin, pz),
        (px, float(block["min_z"]) - margin),
        (px, float(block["max_z"]) + margin),
    )

    def _clear(c: Tuple[float, float]) -> bool:
        return not any(_stage_torso_hit(c[0], c[1], b) for b in other_blocks)

    def _dist2(c: Tuple[float, float]) -> float:
        return (c[0] - px) ** 2 + (c[1] - pz) ** 2

    unvisited = [
        c for c in candidates
        if visited is None or (round(c[0], 6), round(c[1], 6)) not in visited
    ]
    feasible = [c for c in unvisited if _clear(c)]
    if feasible:
        return min(feasible, key=_dist2)
    # 全受阻：排除已访问落点后选嵌入最浅（躯干命中数最少）的边，避免
    # A→B→A 震荡；visited 为空/全访问过则 fail-open 主方向
    if unvisited:
        return min(
            unvisited,
            key=lambda c: (sum(1 for b in other_blocks if _stage_torso_hit(c[0], c[1], b)),
                           _dist2(c)),
        )
    return primary


def _standing_pose_of(name: str, poses: Optional[Dict[str, float]]) -> float:
    """角色有效姿态比例：链状态缺失按站立 1.0（未写 pose 按站立渲染，
    与前端沙箱 makeActor 缺省同口径）。"""
    if not poses or name not in poses:
        return 1.0
    try:
        return float(poses[name])
    except (TypeError, ValueError):
        return 1.0


def find_stage_block_collisions(
    positions: Dict[str, Tuple[float, float]],
    poses: Optional[Dict[str, float]] = None,
    stage_blocks: Sequence[Dict[str, Any]] = (),
) -> List[Tuple[str, str]]:
    """返回角色躯干嵌体块的清单 [(角色名, 体块名)]（代码序，确定性）。

    判定口径（按序短路，全部 fail-open）：
    1. 坐具豁免：pose < 1（坐/蹲/半站）的角色只对「坐具级矮块」（块顶 ≤
       STAGE_SEAT_TOP_MAX，凳/椅/沙发/床/桌面）豁免——「坐在上面」与「嵌进
       去」在只有 XZ 盒的几何里不可分；门/墙/高柜等高块 pose<1 仍参与判定
       （2026-12-01 收窄：真机分镜16 pose 0.8 手穿门板被旧全豁免放行）；
    2. 未写 pose / pose ≥ 1 按站立（前端沙箱 makeActor 缺省同口径）；
    3. y 区间预筛 + 贴地薄块豁免（_stage_block_collidable）；
    4. 躯干嵌入判定（_stage_torso_hit）：站位中心点在体块 XZ 盒内，或
       中心在盒外但距盒面 < STAGE_TORSO_RADIUS（躯干/前伸手已穿进体块
       表面；手指轻触 ≥0.20m 不触发，贴靠合法）。
    """
    if not stage_blocks or not positions:
        return []
    hits: List[Tuple[str, str]] = []
    for name, (x, z) in positions.items():
        pose = _standing_pose_of(name, poses)
        top = STAGE_MANNEQUIN_HEIGHT * pose
        for block in stage_blocks:
            if not isinstance(block, dict):
                continue
            if not _stage_block_collidable(block, top):
                continue
            if pose < 1.0 and _stage_seat_exempt(block):
                continue
            if _stage_torso_hit(x, z, block):
                hits.append((name, str(block.get("name") or "")))
                break
    return hits


def plan_stage_block_escapes(
    positions: Dict[str, Tuple[float, float]],
    poses: Optional[Dict[str, float]] = None,
    stage_blocks: Sequence[Dict[str, Any]] = (),
) -> Tuple[Dict[str, Tuple[float, float]], Dict[str, str]]:
    """计算站立角色嵌体块的推出计划（连锁迭代 ≤ COLLISION_MAX_ITERS）。

    返回 (推出计划 {name: 新位置}, 各角色被推出的体块名 {name: 体块名})；
    无需修复返回 (空表, 空表)。每轮把每个嵌体块的站立角色沿逃离方向推出
    一个体块，推出后重查全部体块（连锁：推出后落进另一体块再推）。
    """
    if not stage_blocks or not positions:
        return {}, {}
    current = dict(positions)
    fixes: Dict[str, Tuple[float, float]] = {}
    escaped_lists: Dict[str, List[str]] = {}
    # 防震荡访问集（2026-12-01 桌墙夹缝案）：相邻体块贴面圈重叠时推出目标
    # 可能在两块间 A→B→A 往返；记录每个角色已停留过的落点，重访即停推该
    # 角色（遗留由 collision_unresolved 诊断兜底），保证迭代确定性收敛。
    visited: Dict[str, Set[Tuple[float, float]]] = {
        name: {(round(pos[0], 6), round(pos[1], 6))} for name, pos in positions.items()
    }
    for _ in range(COLLISION_MAX_ITERS):
        round_changed = False
        for name, pos in list(current.items()):
            pose = _standing_pose_of(name, poses)
            top = STAGE_MANNEQUIN_HEIGHT * pose
            collidable = [
                block for block in stage_blocks
                if isinstance(block, dict)
                and _stage_block_collidable(block, top)
                and not (pose < 1.0 and _stage_seat_exempt(block))
                and _stage_torso_hit(pos[0], pos[1], block)
            ]
            if not collidable:
                continue
            block = collidable[0]  # 代码序首个（确定性）；多块嵌套由重查迭代解
            others = [
                b for b in stage_blocks
                if b is not block and isinstance(b, dict) and _stage_block_collidable(b, top)
            ]
            target = _plan_stage_escape_target(pos, block, others, visited=visited.get(name))
            target_key = (round(target[0], 6), round(target[1], 6))
            if target_key in visited.setdefault(name, set()):
                continue  # 落点重访=震荡，停推该角色（unresolved 诊断兜底）
            fixes[name] = target
            block_name = str(block.get("name") or "")
            names = escaped_lists.setdefault(name, [])
            if block_name and block_name not in names:
                names.append(block_name)
            current[name] = target
            visited[name].add(target_key)
            round_changed = True
        if not round_changed:
            break
    escaped_block = {name: "、".join(names) for name, names in escaped_lists.items()}
    return fixes, escaped_block


# ---- 持握前伸穿体块（2026-12-01 陆鸣持握穿门案） ----

def _hold_palm_position(
    pos: Tuple[float, float],
    facing_deg: float,
    pose: float,
    hand: str,
) -> Tuple[float, float]:
    """持握扬起手掌的世界坐标：站位 + facing 旋转后的 GLB 实测手部局部偏移。"""
    x, z = pos
    rad = math.radians(float(facing_deg or 0.0))
    fx, fz = math.sin(rad), math.cos(rad)   # 前方（facing 0 = +Z）
    lx, lz = math.cos(rad), -math.sin(rad)  # 左方
    kind = "sit" if float(pose or 1.0) < 1.0 else "stand"
    lateral, reach = _HOLD_HAND_LOCAL[(kind, "left" if hand == "left" else "right")]
    return (x + fx * reach + lx * lateral, z + fz * reach + lz * lateral)


def find_hold_reach_collisions(
    positions: Dict[str, Tuple[float, float]],
    facings: Optional[Dict[str, float]],
    poses: Optional[Dict[str, float]],
    hold_state: Optional[Dict[str, Tuple[str, str]]],
    stage_blocks: Sequence[Dict[str, Any]],
) -> List[Tuple[str, str, Tuple[float, float], Dict[str, Any]]]:
    """持握前伸手掌穿体块清单 [(角色名, 体块名, 手掌坐标, 体块)]（代码序，确定性）。

    判定口径（按序短路，全部 fail-open）：
    1. 角色持有道具（hold_state 链：moveProp 不带 hold 已放下、startScene 清空）；
    2. 体块参与碰撞（_stage_block_collidable + pose<1 坐具豁免，与躯干口径一致），
       且 y 区间与手臂带相交（站姿 [0.80,1.30] / 坐姿 [0.40,0.90]——站姿伸手
       越过桌面不判、坐姿伸向坐具豁免放行）；
    3. 手掌（GLB 扬起手实测局部坐标按 facing 旋到世界）落入体块 XZ 盒（严格
       不等）——手掌在盒内则前臂必然已穿盒面（真机故事板6 分镜12：陆鸣 facing -90
       距门 0.32m，躯干 0.20 半径不触发，右手掌穿进 307墨绿门）。
    """
    hits: List[Tuple[str, str, Tuple[float, float], Dict[str, Any]]] = []
    if not stage_blocks or not positions or not hold_state:
        return hits
    holders: Dict[str, Set[str]] = {}
    for _prop, holder_hand in hold_state.items():
        holder, hand = holder_hand
        if holder:
            holders.setdefault(holder, set()).add("left" if hand == "left" else "right")
    for name, hands in holders.items():
        if name not in positions:
            continue
        pose = _standing_pose_of(name, poses)
        top = STAGE_MANNEQUIN_HEIGHT * pose
        band = _HOLD_ARM_BAND_SIT if pose < 1.0 else _HOLD_ARM_BAND_STAND
        facing = (facings or {}).get(name, 0.0)
        for block in stage_blocks:
            if not isinstance(block, dict):
                continue
            if not _stage_block_collidable(block, top):
                continue
            if pose < 1.0 and _stage_seat_exempt(block):
                continue
            try:
                by = abs(float(block.get("y") or 0.0))
                bh = abs(float(block.get("h") or 0.0))
            except (TypeError, ValueError):
                continue
            if by >= band[1] or by + bh <= band[0]:
                continue
            for hand in sorted(hands):
                palm = _hold_palm_position(positions[name], facing, pose, hand)
                if _point_in_stage_block(palm[0], palm[1], block):
                    hits.append((name, str(block.get("name") or ""), palm, block))
                    break  # 同一块双手只报一次
    return hits


def _plan_hold_reach_escape(
    pos: Tuple[float, float],
    palm: Tuple[float, float],
    block: Dict[str, Any],
    other_blocks: List[Dict[str, Any]],
) -> Tuple[float, float]:
    """持握前伸的推出目标：手掌沿「体块中心→手掌」射线出盒 + 净距，角色同步
    平移（站位-手掌偏移不变=手臂保持前伸，仅整体后撤）。

    落点验收（2026-12-01 走廊震荡案修正）：主方向与候选边的验收都看**手掌**
    ——手掌仍嵌其他体块（窄走廊门/墙/门框 z 向相邻，沿墙推会在块间震荡）或
    站位躯干嵌入其他体块时改选位移最小的可行边（XZ 盒四边轴向外推，含
    「垂直墙面整体后撤」的 X 边）；四边全受阻 fail-open 保留主方向（连锁
    重查与 collision_unresolved 提示兜底）。"""
    offset = (palm[0] - pos[0], palm[1] - pos[1])
    # 验收范围含被逃逸块自身：主方向/候选边按出盒 + 净距构造，理论上已离块，
    # 但窄走廊斜向出盒可能让躯干停在块面贴圈（< STAGE_TORSO_RADIUS）内，
    # 下一轮躯干层再推引发两块间震荡（2026-12-01 桌墙夹缝案同类）。
    check_blocks = [block, *other_blocks]

    def _landing_ok(actor_pos: Tuple[float, float]) -> bool:
        px2, pz2 = actor_pos[0] + offset[0], actor_pos[1] + offset[1]
        for b in check_blocks:
            if _point_in_stage_block(px2, pz2, b):
                return False
            if _stage_torso_hit(actor_pos[0], actor_pos[1], b):
                return False
        return True

    cx = (float(block["min_x"]) + float(block["max_x"])) / 2.0
    cz = (float(block["min_z"]) + float(block["max_z"])) / 2.0
    px, pz = palm
    dx, dz = px - cx, pz - cz
    if abs(dx) < 1e-9 and abs(dz) < 1e-9:
        dx, dz = _DEGENERATE_DIR
    norm = math.hypot(dx, dz)
    ux, uz = dx / norm, dz / norm
    ts: List[float] = []
    if ux > 1e-9:
        ts.append((float(block["max_x"]) - px) / ux)
    elif ux < -1e-9:
        ts.append((float(block["min_x"]) - px) / ux)
    if uz > 1e-9:
        ts.append((float(block["max_z"]) - pz) / uz)
    elif uz < -1e-9:
        ts.append((float(block["min_z"]) - pz) / uz)
    t_exit = min(ts) if ts else 0.0
    step = t_exit + STAGE_HOLD_REACH_CLEARANCE
    primary = (pos[0] + ux * step, pos[1] + uz * step)
    if _landing_ok(primary):
        return primary
    margin = STAGE_HOLD_REACH_CLEARANCE
    candidates = (
        (float(block["min_x"]) - margin - offset[0], pos[1]),
        (float(block["max_x"]) + margin - offset[0], pos[1]),
        (pos[0], float(block["min_z"]) - margin - offset[1]),
        (pos[0], float(block["max_z"]) + margin - offset[1]),
    )
    feasible = [c for c in candidates if _landing_ok(c)]
    if feasible:
        return min(feasible, key=lambda c: (c[0] - pos[0]) ** 2 + (c[1] - pos[1]) ** 2)
    return primary


# ---- 单镜修复入口（供 three_framing.repair_code_sequence 串接调用） ----

def _repair_stage_block_collision(
    text: str,
    actor_state: Dict[str, Tuple[float, float]],
    poses: Dict[str, float],
    stage_blocks: Sequence[Dict[str, Any]],
    touched: Set[str],
    shot_ref: str,
    diagnostics: List[Dict[str, Any]],
    diagnose_only: bool,
    facings: Optional[Dict[str, float]] = None,
    holds: Optional[Dict[str, Tuple[str, str]]] = None,
) -> Tuple[str, Dict[str, Tuple[float, float]]]:
    """站立角色嵌体块 + 持握前伸穿体块的推出修复（含写回与诊断）；返回 (text, fixes)。

    写回复用人-人修复既有机制：本镜有调用改写该调用（rewrite_actor_call，
    facing/pose 选项原样保留），上游带入在最后一个 setCamera 前插入增量
    moveActor（insert_move_actor_before_camera）。diagnose_only=True
    （预览口径）只出 collision_actor_in_stage 诊断，不改 text、不推进链
    状态——守卫写回挂点唯一（拆分落库前/发布终检；预览只诊断）。
    """
    if diagnose_only:
        for name, block_name in find_stage_block_collisions(
                actor_state, poses, stage_blocks):
            x, z = actor_state[name]
            diagnostics.append({
                "code": DIAG_ACTOR_IN_STAGE,
                "severity": "warning",
                "message": (
                    f"角色「{name}」与体块「{block_name}」穿模"
                    f"（站位 ({x:g}, {z:g})，身体嵌入体块表面），"
                    "重拆/发布时守卫会自动挪出；"
                    "可在 3D 编辑器手动调整站位"
                ),
                "shot_ref": shot_ref,
            })
        for name, block_name, _palm, _block in find_hold_reach_collisions(
                actor_state, facings, poses, holds, stage_blocks):
            x, z = actor_state[name]
            diagnostics.append({
                "code": DIAG_ACTOR_IN_STAGE,
                "severity": "warning",
                "message": (
                    f"角色「{name}」持握道具前伸，手掌穿进体块「{block_name}」"
                    f"（站位 ({x:g}, {z:g})），重拆/发布时守卫会自动挪出；"
                    "可在 3D 编辑器手动调整站位"
                ),
                "shot_ref": shot_ref,
            })
        return text, {}
    fixes, escaped_block = plan_stage_block_escapes(actor_state, poses, stage_blocks)
    origins: Dict[str, Tuple[float, float]] = {}
    for name, target in fixes.items():
        origins.setdefault(name, actor_state[name])
        actor_state[name] = target
    # 持握前伸：躯干推出后重算手掌，连锁迭代 ≤ COLLISION_MAX_ITERS
    hold_escaped: Dict[str, List[str]] = {}
    for _ in range(COLLISION_MAX_ITERS):
        hits = find_hold_reach_collisions(actor_state, facings, poses, holds, stage_blocks)
        if not hits:
            break
        name, block_name, palm, block = hits[0]  # 代码序首个（确定性）
        pose = _standing_pose_of(name, poses)
        top = STAGE_MANNEQUIN_HEIGHT * pose
        others = [
            b for b in stage_blocks
            if b is not block and isinstance(b, dict) and _stage_block_collidable(b, top)
        ]
        target = _plan_hold_reach_escape(actor_state[name], palm, block, others)
        origins.setdefault(name, actor_state[name])
        actor_state[name] = target
        fixes[name] = target
        if block_name:
            hold_escaped.setdefault(name, [])
            if block_name not in hold_escaped[name]:
                hold_escaped[name].append(block_name)
    if not fixes:
        return text, {}
    for name, (new_x, new_z) in fixes.items():
        if name in touched and _find_last_actor_call(text, name) is not None:
            text = rewrite_actor_call(text, name, new_x, new_z)
        else:
            text = insert_move_actor_before_camera(text, name, new_x, new_z)
    for name, (new_x, new_z) in fixes.items():
        ox, oz = origins[name]
        block_names = escaped_block.get(name) or "、".join(hold_escaped.get(name) or [])
        via_hold = name in hold_escaped and name not in escaped_block
        diagnostics.append({
            "code": DIAG_ACTOR_IN_STAGE,
            "severity": "warning",
            "message": (
                f"角色「{name}」{'持握道具前伸，手掌' if via_hold else ''}与体块"
                f"「{block_names}」穿模"
                f"（({ox:g}, {oz:g})→({new_x:g}, {new_z:g})），"
                "已自动挪出体块表面（含人偶半宽余量）"
            ),
            "shot_ref": shot_ref,
        })
    return text, fixes


def repair_collision_step(
    code: Any,
    actor_state: Dict[str, Tuple[float, float]],
    prop_state: Any,
    shot_ref: str,
    prop_warn_keys: Optional[Set[Tuple[str, str]]] = None,
    stage_blocks: Sequence[Dict[str, Any]] = (),
    pose_state: Optional[Dict[str, float]] = None,
    stage_diagnose_only: bool = False,
    facing_state: Optional[Dict[str, float]] = None,
    hold_state: Optional[Dict[str, Tuple[str, str]]] = None,
) -> Tuple[str, List[Dict[str, Any]], Dict[str, Tuple[float, float]]]:
    """单镜站位碰撞守卫；返回 (修复后代码, 诊断列表, 修复后位置表)。

    actor_state 为调用方维护的角色链状态（本镜事件重放后）；prop_state 是
    道具链状态——推荐传 PropChainState（与沙箱注册键口径一致，本镜代码
    事件由本函数 apply 进链）；旧口径 dict（{名: (x, z)}）仍兼容（内部
    播种为链，处理完回写 dict）。prop_warn_keys 链内道具提示去重集合
    （调用方持有，跨镜复用）。actor_fixes 必须由调用方写回 actor_state
    （供同镜取景校验与后续镜继承）。

    stage_blocks（2026-11-21 体块碰撞）：本镜所在 location 的 makeStage
    体块（parse_stage_blocks 产物）；缺省空 → 体块守卫整体跳过，行为与
    既有版本一致（fail-open）。pose_state 链姿态（站立判定；缺省按全部
    站立，本镜显式 pose 恒生效）。facing_state 链朝向；hold_state 链持握
    （旧 dict 口径；prop_state 为 PropChainState 时持握从链上取，本参数
    忽略）。stage_diagnose_only=True 只诊断不改坐标（预览口径）。
    """
    text = normalize_three_scene_code(code)
    diagnostics: List[Dict[str, Any]] = []
    chain = (
        prop_state
        if isinstance(prop_state, PropChainState)
        else PropChainState.from_positions(prop_state)
    )
    legacy_prop_state = None if isinstance(prop_state, PropChainState) else prop_state
    # startScene 的链状态清理由调用方（repair_code_sequence）统一负责；
    # chain.apply 对 startScene 同样清空（幂等），本镜 makeProp/moveProp
    # 事件按注册键并入链。
    chain.apply(text)
    events = parse_actor_prop_calls(text)
    touched = {e["name"] for e in events if e["kind"] == "actor"}

    # —— 站立角色 vs 体块：先推出家具（物理落位），人-人修复在其后跑
    # （既有机制不动）；人-人推出可能再次压进体块，末尾再重查一轮。
    # 有效姿态/朝向/持握 = 链状态 + 本镜显式选项（直接调用方无链时本镜仍生效）。
    stage_fixes: Dict[str, Tuple[float, float]] = {}
    stage_fixes_after: Dict[str, Tuple[float, float]] = {}
    poses_view: Dict[str, float] = {}
    facings_view: Dict[str, float] = {}
    holds_view: Dict[str, Tuple[str, str]] = {}
    if stage_blocks:
        poses_view = dict(pose_state or {})
        poses_view.update(parse_actor_poses(text))
        facings_view = dict(facing_state or {})
        facings_view.update(parse_actor_facings(text))
        if isinstance(prop_state, PropChainState):
            # 链上持握已含本镜事件（apply 在顶部完成）
            holds_view = dict(prop_state.holds_by_key())
        else:
            holds_view = dict(hold_state or {})
            apply_prop_hold_events(holds_view, text)
        text, stage_fixes = _repair_stage_block_collision(
            text, actor_state, poses_view, stage_blocks, touched,
            shot_ref, diagnostics, stage_diagnose_only,
            facings=facings_view, holds=holds_view,
        )

    before_state = dict(actor_state)
    fixes = plan_push_apart(actor_state, touched)
    for name, (new_x, new_z) in fixes.items():
        actor_state[name] = (new_x, new_z)
    if fixes:
        for name, (new_x, new_z) in fixes.items():
            if name in touched and _find_last_actor_call(text, name) is not None:
                text = rewrite_actor_call(text, name, new_x, new_z)
            else:
                text = insert_move_actor_before_camera(text, name, new_x, new_z)
        pair_texts = []
        for a, b, old_d in compute_collision_pairs(before_state):
            new_d = _dist(actor_state[a], actor_state[b])
            pair_texts.append(f"「{a}」与「{b}」间距 {old_d:.2f}m→{new_d:.2f}m")
        if pair_texts:
            diagnostics.append({
                "code": DIAG_ACTORS_REPAIRED,
                "severity": "warning",
                "message": "站位碰撞修复：" + "；".join(pair_texts) + "，保证人偶互不穿模",
                "shot_ref": shot_ref,
            })

    # 连锁未解尽的残余碰撞（迭代上限内没能全部分开）
    residual = compute_collision_pairs(actor_state)
    if residual:
        worst = residual[0]
        diagnostics.append({
            "code": DIAG_UNRESOLVED,
            "severity": "warning",
            "message": (
                f"站位碰撞未完全解开：「{worst[0]}」与「{worst[1]}」仍相距 "
                f"{worst[2]:.2f}m，建议人工在 3D 预览中调整站位"
            ),
            "shot_ref": shot_ref,
        })

    # —— 体块重查：人-人推开的方向可能把站立角色压回家具，再跑一轮
    # 体块修复（diagnose_only 时首轮已出诊断，这里跳过）。
    if stage_blocks and not stage_diagnose_only:
        text, stage_fixes_after = _repair_stage_block_collision(
            text, actor_state, poses_view, stage_blocks, touched,
            shot_ref, diagnostics, False,
            facings=facings_view, holds=holds_view,
        )
        for name, target in stage_fixes_after.items():
            stage_fixes[name] = target
        stuck = find_stage_block_collisions(actor_state, poses_view, stage_blocks)
        stuck_hold = find_hold_reach_collisions(
            actor_state, facings_view, poses_view, holds_view, stage_blocks)
        if stuck or stuck_hold:
            if stuck:
                stuck_name, stuck_block = stuck[0]
            else:
                stuck_name, stuck_block = stuck_hold[0][0], stuck_hold[0][1]
            diagnostics.append({
                "code": DIAG_UNRESOLVED,
                "severity": "warning",
                "message": (
                    f"站位碰撞未完全解开：「{stuck_name}」仍嵌在体块"
                    f"「{stuck_block}」内，建议人工在 3D 预览中调整站位"
                ),
                "shot_ref": shot_ref,
            })

    # 道具与角色完全重合（手持语义摆错位）→ 自动偏移道具到角色身前
    # （消除机位怼拍时人/道具不可分的坐标歧义；不重合的手持带不动）。
    # 链状态按注册键维护；本镜有调用改写该调用，继承道具（本镜无调用）
    # 在 setCamera 前插入增量 moveProp，并带上原有 y/hold/hand（否则插入
    # 会把手持道具变成放下）。
    for entry in list(chain.entries.values()):
        prop_pos = (entry.x, entry.z)
        near_name, near_d = None, None
        for name, pos in actor_state.items():
            d = _dist(prop_pos, pos)
            if near_d is None or d < near_d:
                near_name, near_d = name, d
        if near_name is None or near_d >= PROP_COINCIDE_MAX_DIST:
            continue
        new_x = actor_state[near_name][0] + 0.35
        new_z = actor_state[near_name][1] + 0.12
        entry.x, entry.z = new_x, new_z
        if _find_last_prop_call(text, entry.key, display_name=entry.name) is not None:
            text = rewrite_prop_call(
                text, entry.key, new_x, new_z, display_name=entry.name)
        else:
            text = insert_move_prop_before_camera(
                text, entry.key, new_x, new_z,
                y_src=entry.y_src, holder=entry.holder, hand=entry.hand,
            )
        diagnostics.append({
            "code": DIAG_PROP_RELOCATED,
            "severity": "warning",
            "message": (
                f"道具「{entry.name}」与角色「{near_name}」站位完全重合，"
                f"已移至其身前消除取景歧义"
            ),
            "shot_ref": shot_ref,
        })

    # 人-道具嵌身提示（不自动修：手持语义不可判，链内同对只报一次）
    warn_keys = prop_warn_keys if prop_warn_keys is not None else set()
    for entry in chain.entries.values():
        if not actor_state:
            break
        px, pz = entry.x, entry.z
        nearest = min(actor_state, key=lambda n: _dist((px, pz), actor_state[n]))
        d = _dist((px, pz), actor_state[nearest])
        if d >= PROP_EMBED_MAX_DIST:
            continue
        key = (entry.name, nearest)
        if key in warn_keys:
            continue
        warn_keys.add(key)
        diagnostics.append({
            "code": DIAG_PROP_EMBEDDED,
            "severity": "warning",
            "message": (
                f"道具「{entry.name}」与角色「{nearest}」站位重合（{d:.2f}m），"
                "若为手持/拿起语义可忽略"
            ),
            "shot_ref": shot_ref,
        })

    # 旧口径 dict 兼容：链终态回写（键 = 注册键，与旧「首参即键」在无 id
    # 时一致）
    if legacy_prop_state is not None:
        legacy_prop_state.update(chain.positions_by_key())

    # 体块修复合入返回值：链状态更新由调用方 state.update(actor_fixes) 完成
    # （actor_state 已就地更新，返回契约保持一致）。合并顺序=执行顺序：
    # 体块首轮 → 人-人推开 → 体块重查，同一角色以最后一次触碰为准——
    # 否则人-人推回家具里的旧值会把正确的最终位置覆写掉。
    if stage_fixes or stage_fixes_after:
        fixes = {**stage_fixes, **fixes, **stage_fixes_after}
    return text, diagnostics, dict(fixes)


__all__ = [
    "ACTOR_HALF_WIDTH",
    "COLLISION_ACTOR_MIN_DIST",
    "COLLISION_ACTOR_TARGET_DIST",
    "COLLISION_MAX_ITERS",
    "DIAG_ACTORS_REPAIRED",
    "DIAG_PROP_EMBEDDED",
    "DIAG_UNRESOLVED",
    "DIAG_ACTOR_IN_STAGE",
    "PROP_EMBED_MAX_DIST",
    "PROP_RADIUS",
    "STAGE_ESCAPE_MARGIN",
    "STAGE_GROUND_MAX_H",
    "STAGE_GROUND_MAX_Y",
    "STAGE_HOLD_REACH_CLEARANCE",
    "STAGE_MANNEQUIN_HEIGHT",
    "STAGE_SEAT_TOP_MAX",
    "STAGE_TORSO_RADIUS",
    "apply_actor_facing_events",
    "apply_actor_pose_events",
    "apply_prop_hold_events",
    "compute_collision_pairs",
    "find_hold_reach_collisions",
    "find_stage_block_collisions",
    "insert_move_actor_before_camera",
    "parse_actor_facings",
    "parse_actor_positions",
    "parse_actor_poses",
    "parse_actor_prop_calls",
    "parse_prop_positions",
    "plan_push_apart",
    "plan_stage_block_escapes",
    "PropChainState",
    "PropEntry",
    "replay_actor_poses",
    "repair_collision_step",
    "replay_actor_facings",
    "rewrite_actor_call",
    "rewrite_prop_call",
    "insert_move_prop_before_camera",
    "DIAG_PROP_RELOCATED",
]
