# -*- coding: utf-8 -*-
"""故事板 3D 预览「对话调整站位/机位」：单轮 LLM 参数提取服务。

用户在分镜 3D 空间预览弹窗底部输入自然语言指令（如「让张三站到李四的
左边」「把机位移到程婉正面稍高处」），本模块把当前机位 + 空间对象清单
（角色站位/朝向、道具落点、场景体块）+ 指令交给文本 LLM，解析出结构化
补丁 JSON：要移动的实体清单 moves（绝对坐标）+ 可选新机位 camera + 说明。

与 storyboard_camera_chat（只改机位）同源：LLM 负责把「左边/靠近/换到
门口」这类相对语义换算成绝对坐标（清单里给了全部参照物坐标，单轮提取
足够稳）；坐标 clamp、实体白名单（只许动清单内已有实体，不许发明新
实体/新道具）、移动数量上限在本模块确定性校验。落库不在此处：前端拿到
补丁后应用预览并写回 three_scene_code（角色 moveActor / 道具 moveProp /
setCamera，three.js 代码是空间唯一真源，见
docs/storyboard/spatial_3d_preview_design.md）。

全部阻塞调用经 asyncio.to_thread 包装（非阻塞红线）。
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
from typing import Any, Dict, List, Optional

from config.constant import (
    SB_CAMERA_CHAT_EYE_Y_MAX,
    SB_CAMERA_CHAT_EYE_Y_MIN,
    SB_CAMERA_CHAT_FOV_DEFAULT,
    SB_CAMERA_CHAT_FOV_MAX,
    SB_CAMERA_CHAT_FOV_MIN,
    SB_CAMERA_CHAT_TARGET_Y_MAX,
    SB_CAMERA_CHAT_TARGET_Y_MIN,
    SB_SCENE_ADJUST_LLM_TIMEOUT,
    SB_SCENE_ADJUST_MAX_ENTITIES,
    SB_SCENE_ADJUST_MAX_MESSAGE_CHARS,
    SB_SCENE_ADJUST_MAX_MOVES,
    SB_SCENE_ADJUST_MAX_TOKENS,
    SB_SCENE_ADJUST_POS_ABS_MAX,
    SB_SCENE_ADJUST_POSE_ALIASES,
    SB_SCENE_ADJUST_POSE_CROUCH,
    SB_SCENE_ADJUST_POSE_LABELS,
    SB_SCENE_ADJUST_POSE_SIT,
    SB_SCENE_ADJUST_POSE_STAND,
    SB_SCENE_ADJUST_POSE_VALUES,
    SB_SCENE_ADJUST_PROP_Y_MAX,
    SB_SCENE_ADJUST_PROP_Y_MIN,
    SB_SCENE_ADJUST_TEMPERATURE,
)
from services.storyboard_spatial.compass import (
    COMPASS_PROMPT_NOTE,
    DEFAULT_EAST_XZ,
    DEFAULT_NORTH_XZ,
    compass_unit,
    describe_camera,
    facing_compass_name,
    normalize_world_compass,
    screen_basis,
)
from llm.llm_client_factory import get_llm_client

logger = logging.getLogger(__name__)

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)
_FIRST_OBJ_RE = re.compile(r"\{.*\}", re.DOTALL)

SYSTEM_PROMPT = (
    "你是短剧分镜的 3D 空间编排师，负责按导演指令调整分镜里的角色站位、"
    "道具位置和机位。场景是 three.js Y-up 米制坐标系：地面 y=0，角色人偶"
    "身高 1.75（躯干 y≈1.0~1.2），x/z 为地面平面坐标；角色朝向 facing 为"
    "角度（0=脸朝 +Z，90=脸朝 +X，180=脸朝 -Z）。你会收到当前机位"
    "（eye 相机位置 / target 注视点 / fov）和空间对象清单（角色含站位与"
    "朝向，道具含落点高度 y，场景体块含中心坐标）。机位行附带方位快照"
    "（在注视点某方向、仰/俯角度、距离、eye 高度），朝向带罗盘方位词。\n"
    + COMPASS_PROMPT_NOTE + "\n"
    "把导演指令换算成绝对坐标补丁，只返回一个 JSON 对象，不要 Markdown 或"
    "其它文字。字段：\n"
    'moves: [{"name":"实体名","kind":"actor|prop","x":0.1,"z":0.2,'
    '"facing":90,"pose":1,"dir":{"compass":"北","dist":1.2}},'
    '{"name":"道具id或名","kind":"prop","x":0.1,"z":0.2,"y":0.8}]，'
    "要调整的实体列表（可空数组）；dir 是可选的方向移动字段：指令含方向词"
    "（东西南北/八罗盘/画面左右/远近）时填 dir 且 x/z 照抄清单当前坐标，"
    "服务端按场景朝向元数据或画面基准确定性换算绝对坐标，模型不要自己"
    "做向量三角换算：dir={\"compass\":\"北|东北|东|东南|南|西南|西|西北\",\"dist\":1.2}"
    "或 dir={\"screen\":\"left|right|fwd|back\",\"dist\":1.2}（dist 单位米，"
    "left/right=画面左右，fwd=入屏/远离相机，back=朝相机）；点对点相对关系"
    "（「站到李四左边」「靠近门口」）不填 dir，自行用清单坐标换算绝对坐标；"
    "actor 的 facing 只在指令明确改变朝向时"
    "给出（角度 0~360，缺省保持原朝向）；actor 的 pose 只在指令明确改变姿态时"
    "给出，它是身体高度比例、不是枚举编号，只能填这三个数：1=站立、0.62=蹲、"
    "0.55=坐，严禁输出 0、2、3 等其它整数（缺省保持原姿态）；"
    "只改朝向/姿态而不移动位置时，x/z 照抄清单里的当前坐标；"
    "prop 的 y 是道具中心高度，缺省保持原高度。\n"
    "camera: 新机位对象或 null（指令不动机位时给 null）："
    '{"eye":[x,y,z],"target":[x,y,z],"fov":40}。\n'
    'reason: 详细方位口径的中文说明：机位用「方位角+俯仰+距离+高度」话术'
    "（如「机位移到注视点东南40°方向、仰10°、距离4m、eye高2m」，罗盘词按"
    "上面约定），人物朝向写罗盘方位（如「张三改为面朝西南」），"
    "姿态变化写明站/蹲/坐（如「张三改为蹲下」）。\n"
    "规则：\n"
    "1. 只许移动清单里已有的实体（按 name 精确匹配），不许发明新实体；"
    "导演指令里的东西南北按罗盘约定换算；相对指令（「站到李四左边」"
    "「靠近门口」）用清单坐标换算："
    "相对指令（「站到李四左边」「靠近门口」）用清单坐标换算：画面左/右是"
    "相对当前机位的投影（面向被摄对象时，其左手侧为画面左），近/远沿机位"
    "视线方向。\n"
    "5. 给了「场景朝向元数据」行（北/东方向世界单位向量）时，东西南北与"
    "dir compass 一律以该元数据为准（3D 场景自身的朝向，可能与默认轴向"
    "相反），不得套用默认轴向约定；给了「画面基准」行（画面右/前单位向量）"
    "时画面左右/远近以它为准。\n"
    "2. 站位必须在地面可站处：不要写进墙里或与清单里其他角色站位重叠"
    "（角色间距 ≥0.8 米）；手持道具跟随角色移动时不需要单独给道具写 move。\n"
    "3. 站位/落点坐标分量绝对值不超过 30（米），道具 y 在 0~3 之间。\n"
    "4. 指令与站位无关（如只改机位）时 moves 给 []，camera 照常输出；"
    "完全无法理解时返回 {\"moves\":[],\"camera\":null,"
    '"reason":"无法理解的指令"}，不要编造坐标。'
)


def build_scene_adjust_messages(
    message: str,
    current_camera: Any,
    entities: Optional[List[Dict[str, Any]]] = None,
    world_compass: Any = None,
) -> List[Dict[str, str]]:
    """组装单轮消息：当前机位 + 对象清单 + 用户指令。

    world_compass：3D 场景世界元数据朝向 {north:[x,z], east:[x,z]}（前端从
    GLB 墙节点名解析）；机位附带服务端算好的画面基准（画面右/前单位向量），
    元数据附带北/东方向单位向量——两条基准行让 LLM 不必做向量三角换算。
    """
    lines: List[str] = []
    if isinstance(current_camera, dict) and current_camera.get('eye') and current_camera.get('target'):
        def _fmt(p: Any) -> str:
            if isinstance(p, dict):
                vals = [p.get('x', 0), p.get('y', 0), p.get('z', 0)]
            elif isinstance(p, (list, tuple)) and len(p) >= 3:
                vals = p[:3]
            else:
                vals = (0, 0, 0)
            nums = []
            for v in vals:
                try:
                    nums.append(float(v))
                except (TypeError, ValueError):
                    nums.append(0.0)
            return f"[{nums[0]:.2f}, {nums[1]:.2f}, {nums[2]:.2f}]"
        lines.append(
            f"当前机位：eye={_fmt(current_camera.get('eye'))} "
            f"target={_fmt(current_camera.get('target'))} "
            f"fov={current_camera.get('fov', SB_CAMERA_CHAT_FOV_DEFAULT)}"
        )
        # 方位快照：把机位换算成「东南40°方向、仰10°、距离4m」话术，
        # 导演与 LLM 用同一套罗盘语言（换算在本端确定性完成，LLM 不用开三角函数）
        camera_desc = describe_camera(current_camera)
        if camera_desc:
            lines[-1] += f"（{camera_desc}）"
        # 画面基准：服务端确定性算好画面右/前单位向量，LLM 直接引用
        basis = screen_basis(current_camera.get('eye'), current_camera.get('target'))
        if basis:
            (rx, rz), (fx, fz) = basis
            lines.append(
                f"画面基准（服务端按当前机位算好）：画面右单位向量=({rx:.2f}, {rz:.2f})、"
                f"画面前（入屏）单位向量=({fx:.2f}, {fz:.2f})；画面左=画面右取反、"
                f"朝相机=画面前取反。"
            )
    # 场景朝向元数据：3D 场景世界元数据的东南西北（可能与默认轴向相反），
    # 有则以它为准换算东西南北/dir compass
    meta = normalize_world_compass(world_compass)
    if meta:
        (nx, nz), (ex, ez) = meta
        lines.append(
            f"场景朝向元数据（3D 场景世界元数据，世界坐标单位向量）：北方向=({nx:.2f}, {nz:.2f})、"
            f"东方向=({ex:.2f}, {ez:.2f})；导演指令的东西南北与 dir compass 以该元数据为准。"
        )
    clean_entities = (entities or [])[:SB_SCENE_ADJUST_MAX_ENTITIES]
    if clean_entities:
        obj_lines = []
        for entity in clean_entities:
            kind = str(entity.get("kind") or "actor")
            facing = entity.get("facing")
            y = entity.get("y")
            extra = ""
            if kind == "actor" and isinstance(facing, (int, float)):
                extra += f" 朝向{facing}°({facing_compass_name(facing)})"
            if kind == "actor":
                pose = _parse_pose(entity.get("pose"))
                if pose is not None:
                    extra += f" 姿态{SB_SCENE_ADJUST_POSE_LABELS[pose]}"
            if kind == "prop" and isinstance(y, (int, float)):
                extra += f" y={y:.2f}"
            # x/z 强转：.get(key, 0) 只在缺 key 时兜底，key 存在但值为
            # null/字符串时 :.2f 格式化直接 TypeError 打挂整个对话接口
            # （facing/y 都有 isinstance 防护，唯独 x/z 漏——2026-12-09 修复）
            x = _finite(entity.get("x"))
            z = _finite(entity.get("z"))
            obj_lines.append(
                f"- {entity.get('name', '?')}（{kind}）"
                f"x={(0.0 if x is None else x):.2f}, z={(0.0 if z is None else z):.2f}{extra}"
            )
        lines.append("空间对象清单：\n" + "\n".join(obj_lines))
    instruction = str(message or "").strip()[:SB_SCENE_ADJUST_MAX_MESSAGE_CHARS]
    lines.append(f"导演指令：{instruction}")
    lines.append(
        '只返回：{"moves":[{"name":"实体名","kind":"actor","x":0,"z":0,'
        '"facing":90,"pose":1}],"camera":{"eye":[0,1.5,4],"target":[0,1,0],"fov":50},'
        '"reason":"..."}'
    )
    return [{"role": "user", "content": "\n\n".join(lines)}]


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _finite(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _parse_pose(value: Any) -> Optional[float]:
    """pose 归一到三档标准值（1=站、0.62=蹲、0.55=坐）；非法/缺省返回 None。

    兼容中文/英文别名（站/蹲/坐、stand/crouch/sit）与数值近似（0.6→0.62），
    偏差超过 0.15 的数值视为无法识别，不猜测。
    """
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    alias = SB_SCENE_ADJUST_POSE_ALIASES.get(text)
    if alias is not None:
        return alias
    number = _finite(value)
    if number is None:
        return None
    nearest = min(SB_SCENE_ADJUST_POSE_VALUES, key=lambda v: abs(v - number))
    return nearest if abs(nearest - number) <= 0.15 else None


# 用户原话里的姿态词 → 标准 pose。只认明确的姿态动作：
# 「站到李四左边」是位置移动，不算站姿指令，故不匹配裸「站」。
_POSE_WORD_RULES = (
    (re.compile(r"蹲"), SB_SCENE_ADJUST_POSE_CROUCH),
    (re.compile(r"坐"), SB_SCENE_ADJUST_POSE_SIT),
    (re.compile(r"站起来|站立|站直|起身"), SB_SCENE_ADJUST_POSE_STAND),
)
_CLAUSE_SPLIT_RE = re.compile(r"[，,。；;！!？?\n]|然后|接着")


def _infer_pose_from_instruction(name: str, instruction: str) -> Optional[float]:
    """从导演原话推断某角色的目标姿态（LLM 漏传/错传 pose 时的兜底）。

    优先看包含角色名的分句（支持「张三蹲下，李四坐下」各取各的）；名字没
    出现在任何分句时，仅当整句话只提到一种姿态才采用，避免张冠李戴。
    """
    text = str(instruction or "").strip()
    if not text:
        return None
    clauses = [c for c in _CLAUSE_SPLIT_RE.split(text) if c and c.strip()]
    named = [c for c in clauses if name and name in c]
    candidates = named or clauses
    found = set()
    for clause in candidates:
        for pattern, pose in _POSE_WORD_RULES:
            if pattern.search(clause):
                found.add(pose)
    return next(iter(found)) if len(found) == 1 else None


def _parse_camera(raw: Any) -> Optional[Dict[str, Any]]:
    """解析 camera 对象（复用 camera_chat 的 clamp 口径）；缺省/null 返回 None。"""
    if not isinstance(raw, dict):
        return None
    eye = raw.get("eye")
    target = raw.get("target")
    if isinstance(eye, dict):
        eye = [eye.get('x'), eye.get('y'), eye.get('z')]
    if isinstance(target, dict):
        target = [target.get('x'), target.get('y'), target.get('z')]
    if not (isinstance(eye, (list, tuple)) and len(eye) >= 3
            and isinstance(target, (list, tuple)) and len(target) >= 3):
        return None
    ex, ey_, ez = (_finite(v) for v in eye[:3])
    tx, ty, tz = (_finite(v) for v in target[:3])
    if None in (ex, ey_, ez, tx, ty, tz):
        return None
    fov = _finite(raw.get("fov"))
    if fov is None:
        fov = SB_CAMERA_CHAT_FOV_DEFAULT
    return {
        "eye": {
            "x": round(_clamp(ex, -SB_SCENE_ADJUST_POS_ABS_MAX, SB_SCENE_ADJUST_POS_ABS_MAX), 2),
            "y": round(_clamp(ey_, SB_CAMERA_CHAT_EYE_Y_MIN, SB_CAMERA_CHAT_EYE_Y_MAX), 2),
            "z": round(_clamp(ez, -SB_SCENE_ADJUST_POS_ABS_MAX, SB_SCENE_ADJUST_POS_ABS_MAX), 2),
        },
        "target": {
            "x": round(_clamp(tx, -SB_SCENE_ADJUST_POS_ABS_MAX, SB_SCENE_ADJUST_POS_ABS_MAX), 2),
            "y": round(_clamp(ty, SB_CAMERA_CHAT_TARGET_Y_MIN, SB_CAMERA_CHAT_TARGET_Y_MAX), 2),
            "z": round(_clamp(tz, -SB_SCENE_ADJUST_POS_ABS_MAX, SB_SCENE_ADJUST_POS_ABS_MAX), 2),
        },
        "fov": round(_clamp(fov, SB_CAMERA_CHAT_FOV_MIN, SB_CAMERA_CHAT_FOV_MAX), 1),
    }


def _move_dir_xz(
    raw_dir: Any,
    current_xz: Optional[tuple],
    meta: Optional[tuple],
    basis: Optional[tuple],
) -> Optional[tuple]:
    """dir 方向字段 → 绝对目标坐标（清单当前坐标 + 单位向量 × 距离）。

    compass 走场景朝向元数据（缺省回退默认轴向），screen 走画面基准；
    非法/缺失/距离不合法返回 None（调用方回退 LLM 自报 x/z）。
    """
    if not isinstance(raw_dir, dict) or current_xz is None:
        return None
    dist = _finite(raw_dir.get("dist"))
    if dist is None or dist <= 0.0 or dist > SB_SCENE_ADJUST_POS_ABS_MAX:
        return None
    unit = None
    word = str(raw_dir.get("compass") or "").strip()
    if word:
        north, east = meta or (DEFAULT_NORTH_XZ, DEFAULT_EAST_XZ)
        unit = compass_unit(word, north, east)
    if unit is None:
        screen = str(raw_dir.get("screen") or "").strip().lower()
        if screen and basis:
            (rx, rz), (fx, fz) = basis
            if screen in ("left", "left-hand"):
                unit = (-rx, -rz)
            elif screen in ("right", "right-hand"):
                unit = (rx, rz)
            elif screen in ("fwd", "forward", "into-screen", "away"):
                unit = (fx, fz)
            elif screen in ("back", "backward", "toward-camera", "toward"):
                unit = (-fx, -fz)
    if unit is None:
        return None
    return (current_xz[0] + unit[0] * dist, current_xz[1] + unit[1] * dist)


def _parse_moves(
    raw: Any,
    entities: Optional[List[Dict[str, Any]]],
    instruction: str = "",
    current_camera: Any = None,
    world_compass: Any = None,
) -> List[Dict[str, Any]]:
    """校验 moves：实体名必须在清单内（白名单，防 LLM 发明实体）、坐标 clamp。

    清单缺省时（调用方没给实体）只校验数值合法性。返回过滤后的 move 列表。
    道具白名单按显示名（「label (id)」复合形态）匹配；通过后由服务端把清单
    实体的注册键写进 move['id']（canonical id）——不信任 LLM 自报的 id，
    前端 three_scene_code_edit 按注册键匹配真实道具调用。
    """
    if not isinstance(raw, list):
        return []
    known: Dict[str, str] = {}
    entity_ids: Dict[str, str] = {}
    current_xz: Dict[str, tuple] = {}
    for entity in entities or []:
        if not isinstance(entity, dict):
            continue
        name = str(entity.get("name") or "").strip()
        kind = str(entity.get("kind") or "actor").strip().lower()
        if name and name not in known:
            known[name] = "prop" if kind == "prop" else "actor"
            entity_id = str(entity.get("id") or "").strip()
            if entity_id:
                entity_ids[name] = entity_id
            ex, ez = _finite(entity.get("x")), _finite(entity.get("z"))
            if ex is not None and ez is not None:
                current_xz[name] = (ex, ez)
    meta = normalize_world_compass(world_compass)
    basis = None
    if isinstance(current_camera, dict):
        basis = screen_basis(current_camera.get('eye'), current_camera.get('target'))
    moves: List[Dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict) or len(moves) >= SB_SCENE_ADJUST_MAX_MOVES:
            break
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        kind = str(item.get("kind") or "").strip().lower()
        if kind not in ("actor", "prop"):
            kind = known.get(name, "actor")
        if known and name not in known:
            logger.info("对话调整站位：忽略清单外实体 %s", name)
            continue
        if known and known.get(name) == "prop" and kind != "prop":
            kind = "prop"
        facing = _finite(item.get("facing"))
        pose = None
        if kind == "actor":
            raw_pose = item.get("pose")
            pose = _parse_pose(raw_pose)
            if pose is None:
                # LLM 可能漏传 pose，或把比例误写成枚举编号（真机返回过
                # pose:2 表示蹲下）：用导演原话的姿态词兜底，不让指令静默失效。
                pose = _infer_pose_from_instruction(name, instruction)
                if pose is not None and raw_pose is not None:
                    logger.info(
                        "对话调整姿态：无法识别的 pose=%r，按指令原话归一为 %s（%s）",
                        raw_pose, pose, name,
                    )
        # dir 方向字段：服务端确定性换算（清单当前坐标 + 单位向量 × 距离），
        # 覆盖 LLM 自报 x/z——方位指令的坐标换算以前者为准
        dir_xz = _move_dir_xz(item.get("dir"), current_xz.get(name), meta, basis)
        prop_y = _finite(item.get("y")) if kind == "prop" else None
        x = _finite(item.get("x"))
        z = _finite(item.get("z"))
        if dir_xz is not None:
            x, z = dir_xz
        # 只改朝向/姿态/道具高度时 LLM 常省略 x/z：用清单里的当前坐标兜底，
        # 否则整条 move 被丢弃，「张三坐下」这类指令静默无效。
        # 既没坐标也没任何调整字段的空 move 仍丢弃（旧契约）。
        has_adjustment = facing is not None or pose is not None or prop_y is not None
        if (x is None or z is None) and has_adjustment and name in current_xz:
            cur_x, cur_z = current_xz[name]
            x = cur_x if x is None else x
            z = cur_z if z is None else z
        if x is None or z is None:
            continue
        move: Dict[str, Any] = {
            "name": name,
            "kind": kind,
            "x": round(_clamp(x, -SB_SCENE_ADJUST_POS_ABS_MAX, SB_SCENE_ADJUST_POS_ABS_MAX), 2),
            "z": round(_clamp(z, -SB_SCENE_ADJUST_POS_ABS_MAX, SB_SCENE_ADJUST_POS_ABS_MAX), 2),
        }
        # canonical id 只取服务端清单实体的注册键，LLM 自报 id 一律忽略
        canonical_id = entity_ids.get(name)
        if canonical_id:
            move["id"] = canonical_id
        if facing is not None:
            move["facing"] = round(facing % 360, 1)
        if pose is not None:
            move["pose"] = pose
        if prop_y is not None:
            move["y"] = round(_clamp(prop_y, SB_SCENE_ADJUST_PROP_Y_MIN, SB_SCENE_ADJUST_PROP_Y_MAX), 2)
        moves.append(move)
    return moves


def parse_scene_adjust_json(
    content: str,
    entities: Optional[List[Dict[str, Any]]] = None,
    instruction: str = "",
    current_camera: Any = None,
    world_compass: Any = None,
) -> Optional[Dict[str, Any]]:
    """从 LLM 输出提取补丁 JSON；解析失败返回 None（调用方降级提示）。

    current_camera/world_compass 供 dir 方向字段的确定性换算（画面基准/
    场景朝向元数据）。
    """
    if not content:
        return None
    candidates = []
    m = _JSON_BLOCK_RE.search(content)
    if m:
        candidates.append(m.group(1))
    m = _FIRST_OBJ_RE.search(content)
    if m:
        candidates.append(m.group(0))
    candidates.append(content.strip())
    for cand in candidates:
        try:
            obj = json.loads(cand)
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue
        moves = _parse_moves(
            obj.get("moves"), entities, instruction=instruction,
            current_camera=current_camera, world_compass=world_compass,
        )
        camera = _parse_camera(obj.get("camera"))
        if not moves and camera is None:
            # 指令与空间无关或无法理解：reason 带回给前端展示
            return {
                "moves": [],
                "camera": None,
                "reason": str(obj.get("reason") or "").strip()[:120],
            }
        return {
            "moves": moves,
            "camera": camera,
            "reason": str(obj.get("reason") or "").strip()[:120],
        }
    return None


async def parse_scene_adjust_instruction(
    message: str,
    current_camera: Optional[Dict[str, Any]] = None,
    entities: Optional[List[Dict[str, Any]]] = None,
    model: Optional[str] = None,
    vendor_id: Optional[int] = None,
    model_id: Optional[int] = None,
    auth_token: Optional[str] = None,
    world_compass: Any = None,
) -> Dict[str, Any]:
    """返回 {success, moves[], camera?{eye,target,fov}, reason?, model?, error?}。

    world_compass：3D 场景世界元数据朝向（北/东世界单位向量），东西南北
    与 dir compass 以它为准。
    """
    use_model = str(model or "").strip()
    if not use_model:
        return {"success": False, "error": "缺少模型，请先在故事板选择对话模型"}
    messages = build_scene_adjust_messages(
        message, current_camera, entities, world_compass=world_compass,
    )

    try:
        client = await asyncio.wait_for(
            asyncio.to_thread(get_llm_client, use_model, vendor_id),
            timeout=SB_SCENE_ADJUST_LLM_TIMEOUT,
        )
    except asyncio.TimeoutError:
        return {"success": False, "error": "模型客户端初始化超时，请重试"}

    call_kwargs: Dict[str, Any] = dict(
        model=use_model,
        messages=messages,
        temperature=SB_SCENE_ADJUST_TEMPERATURE,
        max_tokens=SB_SCENE_ADJUST_MAX_TOKENS,
        auth_token=auth_token or None,
        vendor_id=vendor_id,
        model_id=model_id,
    )
    if "request_timeout" in inspect.signature(client.call_api).parameters:
        call_kwargs["request_timeout"] = SB_SCENE_ADJUST_LLM_TIMEOUT
    try:
        response = await asyncio.wait_for(
            asyncio.to_thread(client.call_api, **call_kwargs),
            timeout=SB_SCENE_ADJUST_LLM_TIMEOUT + 15,
        )
    except asyncio.TimeoutError:
        return {"success": False, "error": "模型响应超时，请重试或手动调整"}
    except Exception as exc:  # 上游 SDK 异常统一降级，不打断预览
        logger.warning("故事板站位对话 LLM 调用失败: %s", exc)
        return {"success": False, "error": "模型调用失败，请重试或手动调整"}

    content = ""
    if isinstance(response, str):
        content = response
    elif getattr(response, "choices", None):
        content = response.choices[0].message.content or ""
    parsed = parse_scene_adjust_json(
        content, entities, instruction=message,
        current_camera=current_camera, world_compass=world_compass,
    )
    if parsed is None:
        logger.warning("故事板站位对话 LLM 返回无法解析: %s", (content or "")[:300])
        return {"success": False, "error": "无法解析模型结果，请换个说法或手动调整"}
    parsed["success"] = True
    parsed["model"] = use_model
    return parsed
