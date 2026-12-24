"""分镜 three.js 场景代码契约（LLM 直出 three.js 代码方案）。

空间表达载体是每个分镜的 ``three_scene_code`` 字符串（three.js 代码）：

- 空间序列首镜（首个分镜，或场景切换后的第一镜）必须以 ``startScene(...)``
  开头完整构建极简空间（场景体块 + 角色站位 + 机位）；
- 空间关系保持的后续镜必须基于上一镜已创建的对象做增量调整（人物运动等），
  禁止重建场景；
- 每镜必须调用 ``setCamera(...)`` 显式确定镜头位置。

本模块只做字符串级校验与分类（确定性、无 IO、无第三方依赖），社区版与企业版
通用；预览端（web/js/storyboard/spatial_3d_preview.js）按相同约定在沙箱内
顺序重放代码链。

场景级 3D 空间（docs/storyboard/location_3d_space_design.md）：

- ``location.three_scene_code`` = 布景世界（startScene + makeStage /
  不带 hold 的 makeProp + 系统 setAnchor 双锚点），不含演员站位与逐镜机位；
- ``shot.prompt_json.three_scene_code`` = 段内增量（makeActor/moveActor/
  moveProp/带 hold 的 makeProp）+ 本镜 setCamera；
- 分镜 3D 真源 = world ⊕ 段内增量链（段首..本镜）⊕ 本镜 setCamera
  （``compose_chain``）。不能简化成 world ⊕ 本镜代码——链式继承有真机
  反证（碰撞守卫修复分镜8 站位后，分镜9~14 自身代码不含站位、靠链继承）。
"""

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import hashlib
import json
import math
import re

from config.three_scene_constants import ThreeSceneEntranceConstants as _ENT
from config.three_scene_constants import ThreeSceneFixtureIdConstants as _FIXTURE
from services.storyboard_spatial.compass import azimuth_deg

# 数值参数正则（守卫解析共用；与前端沙箱的数值契约一致）
NUM_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")

# 名字归一化需要剥离的分隔符：character_desc / makeActor 名字可能差一个
# 间隔符（真实数据「哈利波特尔」vs「哈利·波特」），剥离后靠包含匹配兜底
_NAME_SEPARATOR_RE = re.compile(r"[·・•．.\s]+")


def normalize_entity_name(value: Any) -> str:
    return _NAME_SEPARATOR_RE.sub("", str(value or "").strip().strip("【】")).strip()
# 沙箱 API 标记（与前端 replaySequence 注入的 helper 一一对应，两端需同步修改）
SCENE_START_MARKER = "startScene("
CAMERA_MARKERS = (
    "setCamera(",
    "camera.position.set",
    "camera.position.copy",
)
# 序列首镜必须出现的构建类调用（startScene 之外至少一种）。
# loadEnv( 计入：绑定现成 GLB 环境的场景首镜 = startScene + loadEnv +
# makeActor + setCamera，房间由 GLB 承载、无 makeStage 布景行。
# 注意 WORLD_BUILD_MARKERS 不含 loadEnv——环境加载留在分镜链（legacy 全链
# 重放天然保留），不上提进 location 布景世界。
SCENE_BUILD_MARKERS = (
    "makeActor(",
    "makeProp(",
    "makeStage(",
    "addGround(",
    "loadEnv(",
)

# 场景级 3D 空间：布景世界/段内增量的调用分类（两端同口径，见模块 docstring）
# 布景构建调用（可上提到 location 世界）
WORLD_BUILD_MARKERS = (
    "makeStage(",
    "addGround(",
)
# 叙事态调用（演员与手持/移动，永远留在分镜段链）
NARRATIVE_CALL_MARKERS = (
    "makeActor(",
    "moveActor(",
    "moveProp(",
)
# makeProp 参数里的手持标记（带 hold 的 makeProp 是叙事态）
_PROP_HOLD_RE = re.compile(r"\bhold\s*[:=]\s*(['\"])([^'\"]*)\1")

# makeActor / moveActor 调用（只认「字符串名」的规范形态，与 LLM 契约一致；
# 与 three_framing.py 的同名解析同口径）
_ACTOR_CALL_RE = re.compile(
    r"(?<![A-Za-z0-9_$])(makeActor|moveActor)\s*\(\s*['\"]([^'\"]+)['\"]",
)

MAX_THREE_CODE_CHARS = 8000

# 双锚点机位（location 布景世界末尾的系统 setAnchor 行，§2.4）：
# setAnchor('default'|'opposite', ex,ey,ez, tx,ty,tz[, fov])，沙箱只记进
# ctx.anchors 不影响渲染相机。
ANCHOR_NAMES = ("default", "opposite")
_SET_ANCHOR_RE = re.compile(
    r"setAnchor\(\s*(['\"])(default|opposite)\1\s*,\s*"
    r"(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*,\s*"
    r"(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*,\s*"
    r"(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*,\s*"
    r"(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*,\s*"
    r"(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*,\s*"
    r"(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*"
    r"(?:,\s*(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*)?"
    r"\)"
)

# setCamera(eyeX, eyeY, eyeZ, targetX, targetY, targetZ[, fov]) 参数提取
# （与前端 spatial_camera_edit.findLastSetCameraCall 同口径，取最后一次调用）
_SET_CAMERA_RE = re.compile(
    r"setCamera\(\s*"
    r"(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*,\s*"
    r"(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*,\s*"
    r"(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*,\s*"
    r"(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*,\s*"
    r"(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*,\s*"
    r"(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*"
    r"(?:,\s*(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*)?"
    r"\)"
)


def extract_last_set_camera(code: Any) -> Optional[Dict[str, Dict[str, float]]]:
    """提取 three_scene_code 中最后一次 setCamera 调用的机位参数。

    返回 ``{"eye": {x,y,z}, "target": {x,y,z}, "fov": float}``；
    无 setCamera 调用或参数不可解析时返回 None（代码可能直接操作
    camera.position，此时机位以预览端重放兜底为准，无法字符串比对）。
    """
    matches = _SET_CAMERA_RE.findall(normalize_three_scene_code(code) or "")
    if not matches:
        return None
    ex, ey, ez, tx, ty, tz, fov = matches[-1]
    try:
        return {
            "eye": {"x": float(ex), "y": float(ey), "z": float(ez)},
            "target": {"x": float(tx), "y": float(ty), "z": float(tz)},
            "fov": float(fov) if fov else 50.0,
        }
    except (TypeError, ValueError):
        return None


def normalize_three_scene_code(raw: Any) -> str:
    """LLM 可能把代码包进 markdown 围栏或带语言标注，剥壳后返回纯代码。

    兼容多行围栏（```js\\ncode\\n```）与单行围栏（```js code ```）：
    后者无换行，必须显式去掉开头 ``` 及语言标注，否则围栏残留会污染
    落库数据并让前端沙箱执行报 SyntaxError。
    """
    if not isinstance(raw, str):
        return ""
    code = raw.strip()
    if code.startswith("```"):
        # 去开头围栏行：有换行直接截掉首行；无换行（单行围栏）按首个空格
        # 切掉「```lang」头（``` 后无空格即空块，直接清空）。
        first_newline = code.find("\n")
        if first_newline != -1:
            code = code[first_newline + 1:]
        else:
            header_end = code.find(" ", 3)
            code = code[header_end + 1:] if header_end != -1 else ""
        if code.rstrip().endswith("```"):
            code = code.rstrip()[: code.rstrip().rfind("```")]
    return code.strip()


def strip_json_code_fence(text: Any) -> str:
    """剥掉模型回复外层的 markdown 围栏（```json … ```）。

    拆分解析（llm/script_parser.parse_script_to_shots）与场景 3D 空间按默认图
    生成（location_world_generate）共用的同一套清洗：只认「整体被围栏包裹」
    的形态——开头 ```json 或 ```、结尾 ```；围栏内原样保留。
    """
    content = str(text or "").strip()
    if content.startswith("```json"):
        content = content[7:]
    if content.startswith("```"):
        content = content[3:]
    if content.endswith("```"):
        content = content[:-3]
    return content.strip()


def extract_three_scene_code_reply(reply: Any) -> str:
    """从「只要 three_scene_code」的模型回复里取代码（场景 3D 空间按默认图生成用）。

    与拆分解析同一套口径，不另写提取规则：回复是 JSON（可带 ```json 围栏）
    时取 three_scene_code 字段——单对象直接取，拆分形态取 shot_groups 首镜；
    不是 JSON 时按代码原文交给 normalize_three_scene_code 剥 ```js 围栏。
    取不到返回空串（调用方按无效输出重试）。
    """
    content = strip_json_code_fence(reply)
    try:
        data = json.loads(content)
    except (TypeError, ValueError):
        return normalize_three_scene_code(reply)
    code: Any = None
    if isinstance(data, dict):
        code = data.get("three_scene_code")
        if not isinstance(code, str):
            code = None
            groups = data.get("shot_groups")
            if isinstance(groups, list) and groups:
                shots = groups[0].get("shots") if isinstance(groups[0], dict) else None
                if isinstance(shots, list) and shots and isinstance(shots[0], dict):
                    code = shots[0].get("three_scene_code")
    return normalize_three_scene_code(code if isinstance(code, str) else "")


def is_sequence_start_code(code: str) -> bool:
    """序列首镜判定：代码显式调用 startScene(...) 即视为新空间序列起点。

    重放端以同一标记切段，保证判定 100% 可靠（不猜语义）。
    """
    return SCENE_START_MARKER in (code or "")


# GLB 环境加载调用（spatial_3d_preview_design.md §29）：GLB 绑定场景的房间
# 环境唯一由序列首镜的 loadEnv('<url>') 承载（世界代码已停读写，§30）。
LOAD_ENV_MARKER = "loadEnv("

_START_SCENE_CALL_RE = re.compile(r"startScene\s*\([^)]*\)\s*;")


def ensure_glb_load_env(code: Any, glb_url: Any, is_seq_start: bool = True) -> str:
    """GLB 场景序列首镜代码缺 loadEnv 时的确定性注入（不适用返回原代码）。

    背景（2026-12-17 画布导演台「再次打开没有场景建模」）：GLB 绑定场景的
    房间环境只能由 three_scene_code 序列首镜的 loadEnv 承载——拆分 LLM 漏写
    （段首写成纯增量）时，故事板预览/导演台重放都拿不到 GLB 环境，导演台
    environment=null、场景建模缺失。LLM 产出不可靠，读取侧逐处注入不可维护，
    故在代码离开生成侧的每个边界（补建/重新生成落库前、故事板→画布转换、
    增量同步包组装）统一做确定性补齐；与 api/storyboard._build_spatial_scene_preview
    的响应侧注入同口径。

    注入位置：startScene 语句之后（契约顺序 startScene → loadEnv）；无
    startScene 时代码首部。续镜（is_seq_start=False）环境由段首 loadEnv 承载
    重放继承，禁止注入（否则 GLB 房间内双重加载）。glb_url 空/代码空/已有
    loadEnv 一律原样返回（fail-open）。
    """
    text = normalize_three_scene_code(code)
    url = str(glb_url or "").strip()
    if not url or not text or not is_seq_start:
        return text
    if LOAD_ENV_MARKER in text:
        return text
    stmt = f"loadEnv('{url}');"
    match = _START_SCENE_CALL_RE.search(text)
    if match:
        return text[: match.end()] + "\n" + stmt + text[match.end():]
    return stmt + "\n" + text


# loadEnv 里的 http(s) URL 实参（注册表场景名等非 URL 实参不动）
_LOAD_ENV_URL_RE = re.compile(r"(loadEnv\(\s*)(['\"])(https?://[^'\"]*)\2")


def refresh_load_env_urls(code: Any, glb_url: Any) -> str:
    """把代码里 loadEnv 烤死的 http(s) URL 确定性对齐到当前绑定 glb_url。

    背景（2026-12-18 故事板8 分镜2 椅子位置不更新）：生成时把 GLB URL 烤进
    three_scene_code；编辑器保存后 location.glb_url 换新随机名，存量代码里的
    旧 URL 过期——链式重放回退段首取环境，仍按旧房间渲染。GLB 唯一权威（§30）：
    读取侧（预览响应组装）与生成落库侧统一把 loadEnv 的 URL 实参替换为当前
    绑定；非 URL 实参（注册表场景名）保持原样。glb_url 空/无 loadEnv 原样返回。
    """
    text = str(code or "")
    url = str(glb_url or "").strip()
    if not url or not text or LOAD_ENV_MARKER not in text:
        return text
    return _LOAD_ENV_URL_RE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{url}{m.group(2)}", text)


def _has_camera(code: str) -> bool:
    return any(marker in code for marker in CAMERA_MARKERS)


def _has_scene_build(code: str) -> bool:
    return any(marker in code for marker in SCENE_BUILD_MARKERS)


_MAKE_PROP_CALL_RE = re.compile(r"(?<![A-Za-z0-9_$])makeProp\s*\(")
_PROP_SHAPE_RE = re.compile(r"shape\s*:\s*(['\"])(.*?)\1")
_PROP_BUILD_RE = re.compile(r"(?<![A-Za-z0-9_$])build\s*(?::|\()")
_ALLOWED_PROP_SHAPES = frozenset({"sphere", "rod", "box"})


def _matching_paren(code: str, open_index: int) -> Optional[int]:
    """open_index 指向 '('，返回配对 ')' 的下标；配不上返回 None。"""
    depth = 0
    i = open_index
    while i < len(code):
        ch = code[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def _prop_shape_diagnostics(code: str) -> List[Dict[str, Any]]:
    """makeProp 没有 build、也没有旧的 shape 时给 warning。不阻断质检。"""
    diagnostics: List[Dict[str, Any]] = []
    for match in _MAKE_PROP_CALL_RE.finditer(code or ""):
        open_index = match.end() - 1
        close_index = _matching_paren(code, open_index)
        if close_index is None:
            continue
        args = code[open_index + 1:close_index]
        name_match = re.match(r"\s*(['\"])(.*?)\1", args)
        name = name_match.group(2) if name_match else "道具"
        if _PROP_BUILD_RE.search(args):
            continue
        shape_match = _PROP_SHAPE_RE.search(args)
        if not shape_match:
            diagnostics.append({
                "code": "three_code_prop_build_missing",
                "severity": "warning",
                "message": f"道具「{name}」未提供外形，按圆球显示。请在 makeProp 里用 build 函数写 three.js 网格",
            })
            continue
        shape = shape_match.group(2).strip().lower()
        if shape not in _ALLOWED_PROP_SHAPES:
            diagnostics.append({
                "code": "three_code_prop_shape_invalid",
                "severity": "warning",
                "message": f"道具「{name}」外形 {shape} 无法识别，按圆球显示。请用 build 函数写 three.js 网格",
            })
    return diagnostics


def audit_three_scene_code(
    code: str,
    *,
    is_first_shot: bool = False,
    previous_code: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """校验单镜 three.js 代码，返回诊断列表（error 表示质检必须重拆）。

    is_first_shot: 空间序列首镜（storyboard 第一镜或场景切换后的第一镜），
    必须完整构建场景并设置机位。
    previous_code: 上一镜代码（同序列内）；非首镜存在增量对象引用时更稳，
    这里只用于提示"上一镜为空时应自建序列"。
    """
    diagnostics: List[Dict[str, Any]] = []
    code = code or ""
    if not code:
        diagnostics.append({
            "code": "three_code_missing",
            "severity": "error",
            "message": "分镜缺少 three_scene_code（每镜必须输出 three.js 场景代码）",
        })
        return diagnostics
    if len(code) > MAX_THREE_CODE_CHARS:
        diagnostics.append({
            "code": "three_code_too_long",
            "severity": "warning",
            "message": f"three_scene_code 超过 {MAX_THREE_CODE_CHARS} 字符，将被截断提示",
        })
    if not _has_camera(code):
        diagnostics.append({
            "code": "three_code_camera_missing",
            "severity": "error",
            "message": "three_scene_code 必须调用 setCamera(...) 显式确定镜头位置",
        })
    starts_sequence = is_sequence_start_code(code)
    if is_first_shot and not starts_sequence:
        diagnostics.append({
            "code": "three_code_scene_build_missing",
            "severity": "error",
            "message": "空间序列首镜必须以 startScene(...) 开始并构建场景与角色站位",
        })
    if starts_sequence and not _has_scene_build(code):
        diagnostics.append({
            "code": "three_code_sequence_start_empty",
            "severity": "error",
            "message": "startScene 后必须用 makeActor/makeStage 等构建角色站位与场景",
        })
    if not is_first_shot and not starts_sequence and previous_code is not None and not previous_code.strip():
        diagnostics.append({
            "code": "three_code_no_upstream_scene",
            "severity": "warning",
            "message": "上一镜无 three_scene_code，本镜增量代码没有可继承的空间基座",
        })
    diagnostics.extend(_prop_shape_diagnostics(code))
    return diagnostics


def audit_three_scene_codes_for_shots(
    shots: List[Dict[str, Any]],
    *,
    first_shot_starts_sequence: bool = True,
    segment_starts: Optional[Sequence[bool]] = None,
) -> List[Dict[str, Any]]:
    """按镜头顺序校验整段 three.js 代码链（序列起点自动识别）。

    first_shot_starts_sequence：段首镜是否必须以 startScene 自建序列
    （独立段/上游无代码时为 True；继承段且上游带代码时为 False）。
    segment_starts：逐镜 location 段首判定（location_segment_starts 输出，
    与读侧 _build_location_segment_map 同口径）。给定后，段首镜即使有上游
    代码播种也按空间序列首镜审计——场景切换后的第一镜必须 startScene
    （GLB 场景再加 loadEnv）自建序列，纯增量没有房间基座（2026-12-17
    故事板3 分镜3：楼道段首镜写成纯增量，预览把走廊角色渲进配电房外）。
    """
    diagnostics: List[Dict[str, Any]] = []
    previous_code = ""
    pending_sequence_start = bool(first_shot_starts_sequence)
    starts = list(segment_starts or [])
    for index, shot in enumerate(shots or []):
        if not isinstance(shot, dict):
            continue
        code = normalize_three_scene_code(shot.get("three_scene_code"))
        shot_ref = str(shot.get("shot_id") or shot.get("id") or f"shot_{index + 1}")
        is_seq_start = pending_sequence_start or (
            index < len(starts) and bool(starts[index])
        )
        issues = audit_three_scene_code(
            code,
            is_first_shot=is_seq_start,
            previous_code=previous_code or None,
        )
        for issue in issues:
            item = dict(issue)
            item.setdefault("shot_ref", shot_ref)
            item.setdefault("field", "three_scene_code")
            diagnostics.append(item)
        if code:
            previous_code = code
        # 只要本镜有代码（无论 startScene 还是增量），链持续，下一镜走增量；
        # 本镜缺代码即断链，下一镜必须 startScene 自建序列。
        pending_sequence_start = not bool(code)
    return diagnostics


def build_three_code_preview(three_scene_code: Any) -> Optional[Dict[str, Any]]:
    """组装 /spatial-previews 的 three.js 代码载荷；无代码返回 None。"""
    code = normalize_three_scene_code(three_scene_code)
    if not code:
        return None
    diagnostics = audit_three_scene_code(code)
    return {
        "kind": "three_code",
        "code": code,
        "is_sequence_start": is_sequence_start_code(code),
        "diagnostics": diagnostics,
    }


# ==================== 场景级 3D 空间：序列分解 / 合成（§3） ====================

# 语句切割：LLM 契约是每行一个调用，但 makeProp 的 build 函数可能跨多行
# （括号配对覆盖），也可能整段代码写成一行（语句间只有 ;）。按「字符 → 语句」
# 扫描：语句在「括号深度归零处的 ;」或「括号深度归零处的换行」结束；字符串与
# 注释先掩码成等长空格，它们里面的 ; ( ) 与调用名不参与判断。
_CALL_NAME_RE = re.compile(r"([A-Za-z_$][A-Za-z0-9_$]*)\s*\(")
# 布景世界里不允许出现的叙事态 / 机位调用（find_world_narrative_calls 硬校验用）
_WORLD_NARRATIVE_CALL_RE = re.compile(
    r"(?<![A-Za-z0-9_$])(makeActor|moveActor|moveProp|setCamera)\s*\(")


def _skip_quoted(text: str, index: int) -> int:
    """index 指向引号（' " `），返回闭合引号之后的下标；未闭合返回 len(text)。"""
    quote = text[index]
    i = index + 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == quote:
            return i + 1
        i += 1
    return n


def _mask_non_code(text: str) -> str:
    """把字符串字面量与注释替换成等长空格（换行保留），下标与原文一致。

    语句切割、调用名识别、叙事态硬校验共用：字符串 / 注释里的 ; ( ) 与调用名
    不算数。不解析正则字面量——含引号或分号的正则会被当成普通代码（世界代码
    由沙箱白名单 API 生成，出现概率极低）。
    """
    if not text:
        return ""
    out = list(text)
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if ch in "'\"`":
            j = _skip_quoted(text, i)
        elif ch == "/" and nxt == "/":
            j = text.find("\n", i)
            j = n if j == -1 else j
        elif ch == "/" and nxt == "*":
            j = text.find("*/", i + 2)
            j = n if j == -1 else j + 2
        else:
            i += 1
            continue
        for k in range(i, j):
            if out[k] != "\n":
                out[k] = " "
        i = j
    return "".join(out)


def _split_statements(code: str) -> List[str]:
    """把 three.js 代码切成语句单元（每单元 = 一条完整调用语句，含注释尾巴）。

    逐字符扫描掩码后的文本：括号（() [] {}）深度归零处的 ; 或换行结束一条
    语句；字符串与注释内的符号不参与判断（_mask_non_code）。因此一行多语句
    （LLM 把整段代码写成一行）也能切开——旧实现按行切、整行只按首个调用
    分类，角色 / 手持道具 / 机位会被一起抬进布景世界（2026-12-15 dev2 真机：
    客厅世界出现两个角色）。

    按原文切片，保留原始文本（含缩进与换行），不重排、不丢字符（丢字符会让
    重放状态与旧链不等价）；括号配不上的残句整段返回（fail-open）。
    """
    text = code or ""
    if not text.strip():
        return []
    masked = _mask_non_code(text)
    statements: List[str] = []
    start = 0
    depth = 0
    for i, ch in enumerate(masked):
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(depth - 1, 0)
        elif depth:
            continue
        elif ch == ";":
            # 行尾只剩空白 / 注释时整行算一条（行尾注释跟调用走）
            line_end = masked.find("\n", i + 1)
            rest = masked[i + 1:] if line_end == -1 else masked[i + 1:line_end]
            if rest.strip():
                statements.append(text[start:i + 1])
                start = i + 1
        elif ch == "\n":
            if text[start:i].strip():
                statements.append(text[start:i])
            start = i + 1
    if text[start:].strip():
        statements.append(text[start:])
    return statements


def _statement_call_name(statement: str) -> Optional[str]:
    """语句的主调用名（首个出现的调用）。识别不了的返回 None。

    先掩码字符串与注释：备注里写的调用名（如「之后 moveActor(x)」）不能抢走
    语句真正的调用名。
    """
    match = _CALL_NAME_RE.search(_mask_non_code(statement or ""))
    return match.group(1) if match else None


def _prop_call_has_hold(statement: str) -> bool:
    """makeProp 语句是否带 hold（手持道具是叙事态，留分镜段链）。"""
    # 括号配对走掩码文本（道具名里的括号不算）；hold 值是字符串，在原文里找
    masked = _mask_non_code(statement or "")
    open_index = masked.find("(")
    if open_index == -1:
        return False
    close_index = _matching_paren(masked, open_index)
    args = statement[open_index + 1: close_index] if close_index is not None else statement
    match = _PROP_HOLD_RE.search(args)
    return bool(match and str(match.group(2) or "").strip())


def _classify_statement(statement: str) -> str:
    """单条语句分类：'world'（布景构建）/ 'segment'（叙事态与机位）。

    - startScene / makeStage / addGround / 不带 hold 的 makeProp → world；
    - makeActor / moveActor / moveProp / 带 hold 的 makeProp /
      setCamera / camera.* 直调 → segment。
    """
    name = _statement_call_name(statement)
    if name == "startScene":
        return "world"
    if name in ("makeStage", "addGround"):
        return "world"
    if name == "makeProp":
        return "segment" if _prop_call_has_hold(statement) else "world"
    return "segment"


def split_world_and_camera(code: Any) -> Tuple[str, str]:
    """把「序列首镜 = 完整世界 + 机位」的代码分解成 (world_code, segment_code)。

    world_code：startScene 起的布景构建调用（makeStage / 不带 hold 的
    makeProp / addGround），剥离 setCamera、剥离 makeActor/moveActor/
    moveProp/带 hold 的 makeProp（演员与手持/移动是叙事态，留段链）。
    segment_code：剩余全部（段内增量 + 本镜 setCamera）。
    空代码返回 ("", "")。语句顺序保持——分解只是把调用序列按归属切成
    两段，重放顺序不变，world ⊕ segment 与原代码重放等价（对拍锚）。
    """
    text = normalize_three_scene_code(code)
    if not text:
        return "", ""
    world_parts: List[str] = []
    segment_parts: List[str] = []
    for statement in _split_statements(text):
        if _classify_statement(statement) == "world":
            world_parts.append(statement)
        else:
            segment_parts.append(statement)
    return "\n".join(world_parts).strip(), "\n".join(segment_parts).strip()


def find_world_narrative_calls(world_code: Any) -> List[str]:
    """布景世界里残留的叙事态 / 机位调用名（按出现顺序去重，无则空列表）。

    布景世界只应含 startScene / makeStage / addGround / 不带 hold 的 makeProp。
    出现 makeActor / moveActor / moveProp / setCamera 或带 hold 的 makeProp，
    说明切分没把叙事态剥干净（语句被当成一条布景语句），这样的世界不能落库
    ——上提与按默认图生成两条写入口用它做硬校验。字符串与注释先掩码，道具名
    或备注里的同名字样不算。
    """
    text = normalize_three_scene_code(world_code)
    if not text:
        return []
    found: List[str] = []
    for match in _WORLD_NARRATIVE_CALL_RE.finditer(_mask_non_code(text)):
        name = match.group(1)
        if name not in found:
            found.append(name)
    for statement in _split_statements(text):
        if (_statement_call_name(statement) == "makeProp"
                and _prop_call_has_hold(statement)
                and "makeProp(hold)" not in found):
            found.append("makeProp(hold)")
    return found


def world_of_sequence(shot_codes: Sequence[Any]) -> str:
    """同一 location 的分镜代码序列 → 首镜（含 startScene 的那镜）的布景构建部分。

    其余镜只做增量不上提（世界只来自序列首镜）。无 startScene 首镜时
    返回空串（调用方按 location_world_missing 处理）。
    """
    for code in shot_codes or []:
        text = normalize_three_scene_code(code)
        if not text:
            continue
        if SCENE_START_MARKER not in text:
            continue
        world, _segment = split_world_and_camera(text)
        if world:
            return world
    return ""


def compose_chain(world_code: Any, segment_codes: Sequence[Any]) -> List[str]:
    """合成「location 布景世界 ⊕ 分镜段内增量链」的等价重放序列。

    返回按序的代码列表，与前端 replayToIndex 同语义：调用方把返回值逐条
    喂给现有链重放函数（parse_three_code / replay_actor_chain /
    replay_actor_facings / repair_*_sequence 的 seed_codes）即可。

    - world_code 非空 → [world, *segment_codes]（新拆分产物）；
    - world_code 为空 → [segment_codes...]（空世界段：location 未资产化
      或旧数据回退态）；
    - 对拍语义：world ⊕ 段链重放 == 旧全链重放——分解只按语句归属切分，
      不改变调用顺序；段链首镜若自带 startScene（旧完整序列），重放端
      按其 reset 语义清空状态，两条路径自动归一。
    """
    chain: List[str] = []
    world = normalize_three_scene_code(world_code)
    if world:
        chain.append(world)
    for code in segment_codes or []:
        text = normalize_three_scene_code(code)
        if text:
            chain.append(text)
    return chain


def segment_start_of_chain(codes: Sequence[Any], index: int) -> int:
    """落库形态的段起点回溯：从 index 向前找本 location 段的首镜下标。

    段边界 = 代码显式 startScene（旧数据口径，api/storyboard.py 既有
    SCENE_START_MARKER 判定）。新拆分产物（startScene 已剥离）的段边界
    按 prompt_json.location.id 变更判定，由调用方（读侧）传入同段 codes
    ——本函数只负责「同段 codes 里回溯 startScene」这一层兜底。
    """
    start = 0
    for i in range(min(index, len(codes) - 1), -1, -1):
        if SCENE_START_MARKER in normalize_three_scene_code(codes[i]):
            start = i
            break
    return start


def list_actor_calls(code: Any) -> List[Dict[str, str]]:
    """按出现顺序列出 makeActor / moveActor 调用：``[{'api', 'name'}]``。

    只认「字符串名」的规范形态（与 LLM 契约一致）；解析不了的调用整体忽略
    （fail-open，绝不抛错）。段内链完整性诊断用它区分「本段创建（makeActor）」
    与「跨段引用（moveActor）」。
    """
    entries: List[Dict[str, str]] = []
    text = normalize_three_scene_code(code)
    if not text:
        return entries
    for match in _ACTOR_CALL_RE.finditer(text):
        name = (match.group(2) or "").strip()
        if not name:
            continue
        entries.append({"api": match.group(1), "name": name})
    return entries


def location_segment_starts(
    location_ids: Sequence[Any],
    codes: Sequence[Any],
) -> List[bool]:
    """按镜序判定每镜是否为 location 段起点（与读侧同口径，唯一真源）。

    口径逐条对齐 ``api/storyboard.py::_build_location_segment_map``：

    - 代码显式 ``startScene(`` → 段首（旧数据/未分解形态，任意镜出现即新段）；
    - 序列第一镜，或前一镜没有代码（无代码镜是链边界，切断段上下文）→ 段首；
    - 本镜 location 键非空且 ≠ 前一镜的 → 段首；location 缺失**不切段**
      （跟随前段），prev 只在非空时推进。

    为什么需要它：场景级 3D 方案把 ``startScene`` 上提到 location 后，落库
    分镜代码里不再有链清空点，任何「整链重放」的写侧/诊断路径都必须按本函数
    切段，否则上一个场景的角色会留在链状态里被守卫写进下一个场景
    （2026-12-07 真机：world311 第2集分镜14 被插入 ``moveActor('苏雨晴')``）。

    location_ids 与 codes 按下标对齐；location_ids 短于 codes 时缺位按 None
    处理（不切段）。返回值与 codes 等长。
    """
    starts: List[bool] = []
    prev_location_id: Any = None
    prev_has_code = False
    ids = list(location_ids or [])
    for index, code in enumerate(codes or []):
        text = normalize_three_scene_code(code)
        location_id = ids[index] if index < len(ids) else None
        is_start = bool(
            SCENE_START_MARKER in text
            or not prev_has_code
            or (location_id is not None and location_id != prev_location_id)
        )
        starts.append(is_start)
        if location_id is not None:
            prev_location_id = location_id
        prev_has_code = bool(text)
    return starts


# ==================== 布景件 id 命名空间（§2.3/§8.1，2026-12-08） ====================
# 背景（world311 分镜7「笔记本应在画面外」案·根因 3）：拆分模型给布景件
# （吊灯/灯列等摆件）编 prop_数字 id，与剧本道具撞号——布景世界的吊灯与第一镜
# 的扫帚在沙箱里共用 prop_001，扫帚被 moveProp 挪到吊灯位置。契约只给剧本道具
# 的 prop_数字（split_prompts makeProp 条款），布景件 id 无处可用时模型自行
# 编号。方案：布景件统一 fixture_序号（ThreeSceneFixtureIdConstants），自动
# 写入口（拆分上提 / 自动生成世界）归一，人工保存只告警，复用世界检测冲突。

_ID_OPTION_RE = re.compile(r"(?<![A-Za-z0-9_$])id\s*:\s*(['\"])([^'\"]*)\1")
_SCRIPT_PROP_ID_FULL_RE = re.compile(rf"^(?:{_FIXTURE.SCRIPT_PROP_ID_RE})$")
_FIXTURE_SEQ_RE = re.compile(_FIXTURE.FIXTURE_ID_RE.replace("\\d", "(\\d+)"))


def _options_top_level_mask(options_text: str) -> str:
    """options 对象文本的「顶层可见」掩码（与原文等长保下标）。

    深度 1（对象自身一层）的字符保留原样；更深嵌套（build 函数体、嵌套
    对象/数组）与深层字符串整段置空格——字符串字面量按 _skip_string 整体
    跳过（值本身在顶层时保留）。供 id 键定位：只认顶层 `id:`，build 体内
    的 `something.id:` 不会误命中。
    """
    out = list(options_text)
    depth = 0
    i = 0
    n = len(options_text)
    while i < n:
        ch = options_text[i]
        if ch in ("'", '"'):
            end = _skip_string(options_text, i)
            if depth > 1:
                for k in range(i, min(end, n)):
                    out[k] = " "
            i = max(end, i + 1)
            continue
        if ch in "{[(":
            depth += 1
            if depth > 1:
                out[i] = " "
        elif ch in "}])":
            if depth > 1:
                out[i] = " "
            depth = max(depth - 1, 0)
        elif depth > 1:
            out[i] = " "
        i += 1
    return "".join(out)


def _call_display_name(args_text: str) -> str:
    """makeProp 首参显示名（首个字符串字面量；解析失败返回空串）。"""
    match = _STRING_ARG_RE.search(args_text or "")
    return match.group(0)[1:-1] if match else ""


def _iter_world_make_props(text: str) -> List[Tuple[str, str, str, int, int, int]]:
    """按出现序列出代码里的 makeProp 调用（含手持）。

    返回 [(display_name, id_value, options_text, call_start, close_idx,
    options_start)]；id/options 缺失时对应项为空串 / -1。解析失败的调用
    忽略（fail-open）。
    """
    calls: List[Tuple[str, str, str, int, int, int]] = []
    for match in _MAKE_PROP_CALL_RE.finditer(text or ""):
        open_index = match.end() - 1
        close_index = _matching_paren(text, open_index)
        if close_index is None:
            continue
        args_text = text[open_index + 1: close_index]
        display_name = _call_display_name(args_text)
        name_match = _STRING_ARG_RE.search(args_text)
        after_name = name_match.end() if name_match else 0
        brace_rel = _top_level_brace_index(args_text[after_name:])
        options_text = ""
        options_start = -1
        id_value = ""
        if brace_rel is not None:
            options_start = open_index + 1 + after_name + brace_rel
            options_text = text[options_start: close_index]
            if options_text.startswith("{"):
                masked = _options_top_level_mask(options_text)
                id_match = _ID_OPTION_RE.search(masked)
                if id_match:
                    id_value = options_text[id_match.start(2): id_match.end(2)].strip()
        calls.append((display_name, id_value, options_text, match.start(), close_index, options_start))
    return calls


def _alloc_fixture_id(text: str, used: set) -> str:
    """下一个布景件 id：已有 fixture_ 最大序号 + 1（含本次已分配，幂等）。"""
    numbers = [int(m) for m in _FIXTURE_SEQ_RE.findall(text or "")]
    numbers.extend(used)
    number = max(numbers, default=0) + 1
    allocated = f"{_FIXTURE.FIXTURE_ID_PREFIX}{number:03d}"
    used.add(number)
    return allocated


def _is_script_prop_make_prop(
    id_value: str,
    display_name: str,
    script_ids: set,
    names_by_id: Dict[str, str],
    names_provided: bool,
) -> bool:
    """该 makeProp 是否「属于本次剧本道具」（不动）。

    id ∈ 剧本道具 id 是必要条件；提供名字表时还要求显示名与该剧本道具
    同名（真机：吊灯冒用 prop_001，名字与扫帚不符 → 归一）。名字表缺该
    id 的登记时按同名放行（证据不足不乱改）。
    """
    if id_value not in script_ids:
        return False
    if not names_provided:
        return True
    owner_name = names_by_id.get(id_value)
    if not owner_name:
        return True
    return normalize_entity_name(display_name) == owner_name


def namespace_fixture_prop_ids(
    code: Any,
    script_prop_ids: Sequence[Any] = (),
    script_prop_names: Optional[Mapping[Any, Any]] = None,
) -> Tuple[str, List[Dict[str, str]]]:
    """布景件 id 归一（纯函数，幂等；拆分上提 / 自动生成世界的自动写入口）。

    对**非手持** makeProp（布景件；手持道具是叙事态永不动）：

    - id 缺失 → 补写 ``fixture_00N``；
    - id 形如 ``prop_数字`` 且不属于本次剧本道具 → 改写为 ``fixture_00N``；
    - id 形如 ``prop_数字`` 且属于本次剧本道具 → 不动（例如第一镜放在桌上、
      没写 hold 的剧本道具）。「属于」= id 已登记且显示名与该剧本道具同名；
      script_prop_names 未提供时退化为只看 id（自动生成世界不知道剧本道具）；
    - 其他 id（``p3d_N``、用户自定义）→ 不动。

    编号从代码里已有 ``fixture_`` 最大序号加一起，重复执行结果不变。
    返回 (新代码, 改写记录列表)，记录形如
    ``{"action": "renamed"|"added", "old_id", "new_id", "name"}``。
    同段后续引用的改写用 rewrite_fixture_prop_references（调用方负责过滤
    剧本道具 id——旧 id 同时是剧本道具 id 时保持指向剧本道具并告警）。
    """
    text = normalize_three_scene_code(code)
    if not text:
        return "", []
    script_ids = {str(v).strip() for v in (script_prop_ids or ()) if str(v or "").strip()}
    names_provided = script_prop_names is not None
    names_by_id: Dict[str, str] = {}
    if names_provided:
        for key, value in dict(script_prop_names).items():
            key_text = str(key or "").strip()
            if key_text:
                names_by_id[key_text] = normalize_entity_name(value)

    edits: List[Tuple[int, int, str]] = []   # (start, end, replacement) 逆向应用
    records: List[Dict[str, str]] = []
    used: set = set()
    for display_name, id_value, options_text, call_start, close_idx, options_start in _iter_world_make_props(text):
        if _prop_call_has_hold(text[call_start: close_idx + 1]):
            continue
        if id_value and not _SCRIPT_PROP_ID_FULL_RE.match(id_value):
            continue  # fixture_* / p3d_N / 用户自定义：不动
        if id_value and _is_script_prop_make_prop(
                id_value, display_name, script_ids, names_by_id, names_provided):
            continue  # 剧本道具本体（如第一镜放桌上没写 hold 的）：不动
        new_id = _alloc_fixture_id(text, used)
        if id_value:
            masked = _options_top_level_mask(options_text)
            id_match = _ID_OPTION_RE.search(masked)
            if not id_match:
                continue
            value_start = options_start + id_match.start(2)
            value_end = options_start + id_match.end(2)
            edits.append((value_start, value_end, new_id))
            records.append({
                "action": "renamed", "old_id": id_value,
                "new_id": new_id, "name": display_name,
            })
        else:
            inner = options_text[1:-1].strip() if options_text.startswith("{") else ""
            if options_start >= 0:
                insert_pos = options_start + 1
                insert_text = f"id: '{new_id}', " if inner else f"id: '{new_id}'"
            else:
                insert_pos = close_idx
                insert_text = f", {{id: '{new_id}'}}"
            edits.append((insert_pos, insert_pos, insert_text))
            records.append({
                "action": "added", "old_id": "",
                "new_id": new_id, "name": display_name,
            })
    if not edits:
        return text, []
    for start, end, replacement in sorted(edits, key=lambda item: item[0], reverse=True):
        text = text[:start] + replacement + text[end:]
    return text, records


def rewrite_fixture_prop_references(code: Any, id_map: Mapping[str, str]) -> str:
    """把段内后续镜对旧布景件 id 的引用改写为新 id（归一的配套步骤）。

    只认显式字符串字面量精确匹配：``moveProp('<旧id>'`` 与
    ``aim: '<旧id>'``；不按显示名猜。剧本道具 id 不应进入 id_map（调用方
    负责——旧 id 同时是剧本道具 id 时无法区分指谁，保持指向剧本道具并出
    warning）。幂等：新 id 不会命中旧 id 模式。
    """
    text = normalize_three_scene_code(code)
    if not text or not id_map:
        return text
    result = text
    for old_id, new_id in id_map.items():
        old_text = str(old_id or "").strip()
        new_text = str(new_id or "").strip()
        if not old_text or not new_text or old_text == new_text:
            continue
        pattern = re.compile(
            r"(moveProp\(\s*|aim\s*:\s*)(['\"])%s\2" % re.escape(old_text)
        )
        result = pattern.sub(
            lambda m: f"{m.group(1)}{m.group(2)}{new_text}{m.group(2)}", result)
    return result


def find_fixture_prop_id_conflicts(
    world_code: Any,
    script_prop_ids: Sequence[Any] = (),
) -> List[str]:
    """既有布景世界与本次剧本道具撞号的 makeProp id（按出现序去重）。

    复用既有世界（决策点 #5：永不自动改用户世界）时检测：世界布景件的
    ``prop_数字`` id 与本次剧本道具 id 有交集，moveProp 按契约指向剧本
    道具、3D 里却渲染在布景件坐标上。手持 makeProp 同样计入（世界代码里
    不该出现，撞号影响相同）。
    """
    text = normalize_three_scene_code(world_code)
    if not text:
        return []
    script_ids = {str(v).strip() for v in (script_prop_ids or ()) if str(v or "").strip()}
    if not script_ids:
        return []
    seen: set = set()
    conflicts: List[str] = []
    for _display, id_value, _options, _start, _close, _opt_start in _iter_world_make_props(text):
        if not id_value or id_value in seen:
            continue
        if _SCRIPT_PROP_ID_FULL_RE.match(id_value) and id_value in script_ids:
            seen.add(id_value)
            conflicts.append(id_value)
    return conflicts


def audit_world_code(world_code: Any) -> List[Dict[str, Any]]:
    """location 布景世界代码校验（场景 3D 编辑器保存时用，全 warning）。

    - 残留 makeActor/moveActor/moveProp → warning（叙事态应移入分镜）；
    - 无任何布景构建调用 → warning（空世界提示）；
    - 无 setCamera 不报错（世界的机位由系统 setAnchor 承载，§2.4）。
    """
    diagnostics: List[Dict[str, Any]] = []
    text = normalize_three_scene_code(world_code)
    if not text:
        diagnostics.append({
            "code": "location_world_missing",
            "severity": "warning",
            "message": "场景暂无 3D 布景世界，可重新拆分本故事板自动上提，或在此手动绘制",
        })
        return diagnostics
    if SCENE_START_MARKER not in text:
        diagnostics.append({
            "code": "location_world_no_start_scene",
            "severity": "warning",
            "message": "世界代码缺少 startScene(...)，预览会按空世界处理",
        })
    for marker in NARRATIVE_CALL_MARKERS:
        if marker.rstrip("(") in text:
            diagnostics.append({
                "code": "location_world_has_narrative_calls",
                "severity": "warning",
                "message": f"世界代码包含叙事态调用 {marker.rstrip('(')}——"
                           "演员站位/手持道具属分镜叙事态，请移入对应分镜的 three_scene_code",
            })
            break
    if not any(marker in text for marker in WORLD_BUILD_MARKERS) and "makeProp(" not in text:
        diagnostics.append({
            "code": "location_world_empty_stage",
            "severity": "warning",
            "message": "世界代码没有 makeStage/makeProp 布景，预览将只有一个空地面网格",
        })
    # 布景件 id 命名空间（2026-12-08）：世界代码的 makeProp 用了 prop_数字 id
    # → warning（人工保存只告警不改写；自动写入口由 namespace_fixture_prop_ids
    # 归一）。撞号会让 moveProp 按契约指向剧本道具、3D 里却渲染在布景件坐标上。
    offenders: List[str] = []
    for display_name, id_value, _options, _start, _close, _opt_start in _iter_world_make_props(text):
        if not id_value or not _SCRIPT_PROP_ID_FULL_RE.match(id_value):
            continue
        label = f"{id_value}（{display_name}）" if display_name else id_value
        if label not in offenders:
            offenders.append(label)
        if len(offenders) >= _FIXTURE.MAX_LISTED_IDS:
            break
    if offenders:
        diagnostics.append({
            "code": _FIXTURE.DIAG_IN_SCRIPT_NAMESPACE,
            "severity": "warning",
            "message": (
                f"世界代码的 makeProp 使用了剧本道具命名空间的 id（{'、'.join(offenders)}）——"
                "布景件（灯列、吊灯等不随剧情移动的摆件）请改用 fixture_序号，"
                "prop_数字 只对应 props 数组里的剧本道具，撞号会让 moveProp 指错件"
            ),
        })
    return diagnostics


def cleared_world_fields() -> Dict[str, Any]:
    """场景「无 3D 空间」的落库字段集（删除 3D 空间时写回）。

    GLB 唯一权威（§30）：glb_url / anchor_json 是 3D 空间的现行权威，
    删除即解绑（网页编辑器重新保存可再绑定）。

    three_scene_code / three_scene_code_initial / entrances 是退役中的
    体块世界三件套（保留列，全链路停读写）：删除时一并清回 NULL，避免
    旧初始副本占住「初始副本仅首次写入」判定、旧门位登记让对面图生成
    读到已删除世界的门。

    不含 reference_yaw / reference_images：朝向基准与参考图是场景照片资产，
    新空间绑定后 reference_yaw 按 default 锚点自愈（差值超 1° 即改写）。
    """
    return {
        "glb_url": None,
        "anchor_json": None,
        "three_scene_code": None,
        "three_scene_code_initial": None,
        "entrances": None,
    }


def unify_code_newlines(raw: Any) -> str:
    """归一化代码并把换行统一为 LF（场景 3D 编辑器保存落库前调用）。

    浏览器用 FormData（multipart/form-data）发文本字段时，规范要求把换行
    统一成 CRLF；拆分上提的世界则是 LF。同一份世界若以 CRLF 落库，而
    textarea 读出恒为 LF，「与库中代码逐字比较」的判定（未保存修改 /
    已是初始世界）永远不成立。只在世界保存的写路径调用——读路径的
    normalize_three_scene_code 不动（存量 CRLF 世界解析不受影响）。
    """
    text = normalize_three_scene_code(raw)
    return text.replace("\r\n", "\n").replace("\r", "\n")


# ==================== 双锚点机位（§2.4） ====================

def extract_anchor_cameras(world_code: Any) -> Dict[str, Optional[Dict[str, Any]]]:
    """提取布景世界末尾的双锚点机位 setAnchor('default'|'opposite', ...)。

    返回 {'default': {'eye','target','fov'}|None, 'opposite': 同}；缺失项
    返回 None（fail-open：存量 world 无锚点时桶图走现行为）。
    """
    text = normalize_three_scene_code(world_code)
    anchors: Dict[str, Optional[Dict[str, Any]]] = {
        "default": None,
        "opposite": None,
    }
    for match in _SET_ANCHOR_RE.finditer(text or ""):
        name = match.group(2)
        ex, ey, ez, tx, ty, tz, fov = match.groups()[2:]
        try:
            anchors[name] = {
                "eye": {"x": float(ex), "y": float(ey), "z": float(ez)},
                "target": {"x": float(tx), "y": float(ty), "z": float(tz)},
                "fov": float(fov) if fov else 45.0,
            }
        except (TypeError, ValueError):
            continue
    return anchors


def format_set_anchor_line(name: str, eye: Dict[str, float], target: Dict[str, float], fov: float = 45.0) -> str:
    """生成一条 setAnchor(...) 行（系统写入，LLM 契约不感知）。"""
    return (
        f"setAnchor('{name}', "
        f"{float(eye['x']):.3f}, {float(eye['y']):.3f}, {float(eye['z']):.3f}, "
        f"{float(target['x']):.3f}, {float(target['y']):.3f}, {float(target['z']):.3f}, "
        f"{float(fov):.1f});"
    )


_STRING_ARG_RE = re.compile(r"(['\"]).*?\1", re.S)


def _args_after_name(args_text: str) -> str:
    """剥掉调用参数里的首个字符串参数（名字），避免名字里的数字
    （'8号桌'、'prop_010'）污染数值解析。"""
    match = _STRING_ARG_RE.search(args_text or "")
    return args_text[match.end():] if match else (args_text or "")


def _skip_string(text: str, index: int) -> int:
    """index 指向引号开头，返回字符串结尾引号之后的下标（未闭合返回 len）。"""
    quote = text[index]
    j = index + 1
    while j < len(text):
        ch = text[j]
        if ch == "\\":
            j += 2
            continue
        if ch == quote:
            return j + 1
        j += 1
    return len(text)


def _top_level_brace_index(text: str) -> Optional[int]:
    """第一个顶层 '{' 的下标（字符串字面量与嵌套括号内不计）；无则 None。"""
    depth = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if ch in ("'", '"'):
            i = _skip_string(text, i)
            continue
        if ch == "{" and depth == 0:
            return i
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        i += 1
    return None


# makeStage options 里的数值键（h/y 按 key 读，参照 prop_build_registry
# _object_number 按 key 取值的既有做法）：键名前不得是标识符字符（防
# `shape_h:` 这类复合词误命中），值必须是数字字面量。
_STAGE_OPT_VALUE_RE = re.compile(
    r"(?<![A-Za-z0-9_$])(h|y)\s*:\s*"
    r"([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)"
)


def _stage_option_number(options_text: str, key: str) -> Optional[float]:
    """按 key 读 options 对象里的数值；键不存在或值非数字字面量返回 None。

    字符串字面量先清空（防键名字样出现在串值里被误读，如 {note: 'h: 9'}）。
    """
    cleaned = _STRING_ARG_RE.sub("''", options_text or "")
    for match in _STAGE_OPT_VALUE_RE.finditer(cleaned):
        if match.group(1) == key:
            try:
                return float(match.group(2))
            except (TypeError, ValueError):
                return None
    return None


def parse_stage_blocks(code: Any) -> List[Dict[str, Any]]:
    """解析布景代码中的全部 makeStage 体块（XZ 盒 + y 底 + h 高 + 名字）。

    返回 [{'name', 'min_x', 'max_x', 'min_z', 'max_z', 'h', 'y', 'w', 'd'}]；
    解析失败的调用忽略（fail-open）。宽/深/x/z 按位置参数读（契约形态
    ('名', 宽, 深, x, z, {h, y})），h/y 一律按 options key 读——LLM 可能
    换序（{y: 1.75, h: 0.9}），`color 0x9aa0a5` 的杂散数字会被按位置抓取
    误当 h/y（2026-11-21 站位碰撞守卫红线）；options 缺失时回退位置参数
    nums[4]/nums[5]（旧契约兼容）。段链与 world 代码同源可用。
    """
    boxes: List[Dict[str, Any]] = []
    text = normalize_three_scene_code(code)
    for match in re.finditer(r"(?<![A-Za-z0-9_$])makeStage\s*\(", text or ""):
        open_index = match.end() - 1
        close_index = _matching_paren(text, open_index)
        if close_index is None:
            continue
        call_args = text[open_index + 1: close_index]
        name_match = _STRING_ARG_RE.search(call_args)
        name = name_match.group(0)[1:-1] if name_match else ""
        args_text = _args_after_name(call_args)
        brace_index = _top_level_brace_index(args_text)
        if brace_index is None:
            positional_text, options_text = args_text, None
        else:
            positional_text = args_text[:brace_index]
            options_text = args_text[brace_index:]
        nums = NUM_RE.findall(positional_text)
        if len(nums) < 4:
            continue
        try:
            width, depth, x, z = (float(v) for v in nums[:4])
        except (TypeError, ValueError):
            continue
        if options_text is not None:
            height = _stage_option_number(options_text, "h")
            y_raw = _stage_option_number(options_text, "y")
            height = abs(height) if height is not None else 1.0
            y_value = abs(y_raw) if y_raw is not None else 0.0
        else:
            height = abs(float(nums[4])) if len(nums) > 4 else 1.0
            y_value = abs(float(nums[5])) if len(nums) > 5 else 0.0
        boxes.append({
            "name": name,
            "min_x": x - abs(width) / 2.0,
            "max_x": x + abs(width) / 2.0,
            "min_z": z - abs(depth) / 2.0,
            "max_z": z + abs(depth) / 2.0,
            "h": height,
            "y": y_value,
            "w": abs(width),
            "d": abs(depth),
        })
    return boxes


_PROP_OPT_ID_RE = re.compile(
    r"(?<![A-Za-z0-9_$])id\s*:\s*(['\"])([^'\"]+)\1"
)


def parse_prop_blocks(code: Any) -> List[Dict[str, Any]]:
    """解析布景世界中的全部 ``makeProp`` 物件（对话调整对象清单用）。

    返回 ``[{'name', 'id', 'key', 'x', 'z', 'y'}]``：
    - ``name``：首参显示名；
    - ``id``：options.id（没有则空串）；
    - ``key``：沙箱注册键（options.id || 首参），与前端 ``propKey`` 同口径；
    - ``x/z``：落点；``y``：外形高度（缺省 0.3，与沙箱 makeProp 默认一致）。

    只认规范的字符串首参与至少两个位置数值；解析失败的调用忽略（fail-open）。
    手持 ``makeProp`` 也会列出—— location 世界正常不含手持件，若历史数据里
    混有，对话清单仍可看到，但前端只改 location 世界代码中的原调用。
    """
    props: List[Dict[str, Any]] = []
    text = normalize_three_scene_code(code)
    for match in re.finditer(r"(?<![A-Za-z0-9_$])makeProp\s*\(", text or ""):
        open_index = match.end() - 1
        close_index = _matching_paren(text, open_index)
        if close_index is None:
            continue
        call_args = text[open_index + 1: close_index]
        name_match = _STRING_ARG_RE.search(call_args)
        name = name_match.group(0)[1:-1] if name_match else ""
        if not name:
            continue
        args_text = _args_after_name(call_args)
        brace_index = _top_level_brace_index(args_text)
        if brace_index is None:
            positional_text, options_text = args_text, ""
        else:
            positional_text = args_text[:brace_index]
            options_text = args_text[brace_index:]
        nums = NUM_RE.findall(positional_text)
        if len(nums) < 2:
            continue
        try:
            x, z = float(nums[0]), float(nums[1])
        except (TypeError, ValueError):
            continue
        id_match = _PROP_OPT_ID_RE.search(options_text)
        prop_id = id_match.group(2) if id_match else ""
        y_value = _stage_option_number(options_text, "y")
        props.append({
            "name": name,
            "id": prop_id,
            "key": prop_id or name,
            "x": x,
            "z": z,
            "y": 0.3 if y_value is None else y_value,
        })
    return props


def _stage_geometry_from_world(world_code: str) -> List[Dict[str, Any]]:
    """从布景代码提取体块几何（XZ 包围盒素材）：makeStage 参数
    ('名', 宽, 深, x, z, {h, y})。解析失败的调用忽略（fail-open）。
    h/y 按 options key 读（parse_stage_blocks；2026-11-21 修复按位置抓取
    在 {y, h} 换序与 color 十六进制下把 y 当 h 的解析坑）。"""
    return parse_stage_blocks(world_code)


def world_bounds(world_code: Any) -> Optional[Dict[str, float]]:
    """布景世界的 XZ 包围盒（含 makeStage 与 makeProp 落点），无体块返回 None。

    makeProp 只贡献中心点 ±0.25m（LLM 契约里道具是小件，边界主要由
    makeStage 体块决定）；包围盒供双锚点/入口审计用。
    """
    text = normalize_three_scene_code(world_code)
    if not text:
        return None
    boxes = _stage_geometry_from_world(text)
    prop_centers: List[Tuple[float, float]] = []
    for match in re.finditer(r"(?<![A-Za-z0-9_$])makeProp\s*\(", text):
        open_index = match.end() - 1
        close_index = _matching_paren(text, open_index)
        if close_index is None:
            continue
        args_text = _args_after_name(text[open_index + 1: close_index])
        nums = NUM_RE.findall(args_text)
        if len(nums) < 2:
            continue
        try:
            prop_centers.append((float(nums[0]), float(nums[1])))
        except (TypeError, ValueError):
            continue
    if not boxes and not prop_centers:
        return None
    min_x = min([b["min_x"] for b in boxes] + [x - 0.25 for x, _ in prop_centers])
    max_x = max([b["max_x"] for b in boxes] + [x + 0.25 for x, _ in prop_centers])
    min_z = min([b["min_z"] for b in boxes] + [z - 0.25 for _, z in prop_centers])
    max_z = max([b["max_z"] for b in boxes] + [z + 0.25 for _, z in prop_centers])
    return {"min_x": min_x, "max_x": max_x, "min_z": min_z, "max_z": max_z}


def _shrink_bounds(bounds: Dict[str, float], inset: float) -> Dict[str, float]:
    return {
        "min_x": bounds["min_x"] + inset,
        "max_x": bounds["max_x"] - inset,
        "min_z": bounds["min_z"] + inset,
        "max_z": bounds["max_z"] - inset,
    }


def _clamp_to_bounds(x: float, z: float, bounds: Dict[str, float]) -> Tuple[float, float]:
    return (
        min(max(x, bounds["min_x"]), bounds["max_x"]),
        min(max(z, bounds["min_z"]), bounds["max_z"]),
    )


# 站位钳制守卫（2026-12-17 故事板3 分镜3「人物跑到场景外」防复发）：
# makeActor/moveActor/makeProp/moveProp 是仅有的写 XZ 站位的 API；setCamera
# 机位归景别/越轴守卫管，不进钳制。margin = 包围盒内收量（贴墙不嵌墙，与
# 站位间距规则的 0.35m 半宽同精神，略保守）。
_POSITION_CLAMP_MARGIN = 0.3
_POSITION_CLAMP_APIS = ("makeActor", "moveActor", "makeProp", "moveProp")
_POSITION_CLAMP_RE = re.compile(
    r"(?<![A-Za-z0-9_$])(makeActor|moveActor|makeProp|moveProp)\s*\("
)


def _format_coord(value: float) -> str:
    """坐标格式化：最多 3 位小数、去尾零；-0 归一为 0。"""
    if abs(value) < 1e-9:
        return "0"
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return text or "0"


def _effective_clamp_bounds(bounds: Dict[str, float], margin: float) -> Dict[str, float]:
    """包围盒按 margin 内收；房间过小（内收后区间反转）退化为中线点。

    退化保证 clamp 区间恒 valid（min<=max），不把站位甩到反转区间端点。
    """
    min_x = float(bounds["min_x"]) + margin
    max_x = float(bounds["max_x"]) - margin
    min_z = float(bounds["min_z"]) + margin
    max_z = float(bounds["max_z"]) - margin
    if min_x > max_x:
        mid = (float(bounds["min_x"]) + float(bounds["max_x"])) / 2
        min_x = max_x = mid
    if min_z > max_z:
        mid = (float(bounds["min_z"]) + float(bounds["max_z"])) / 2
        min_z = max_z = mid
    return {"min_x": min_x, "max_x": max_x, "min_z": min_z, "max_z": max_z}


def clamp_three_scene_code_positions(
    code: Any,
    bounds: Optional[Dict[str, float]],
    *,
    margin: float = _POSITION_CLAMP_MARGIN,
) -> Tuple[str, List[Dict[str, Any]]]:
    """把 makeActor/moveActor/makeProp/moveProp 的 XZ 站位钳制进 bounds。

    bounds 为房间 XZ 包围盒 {min_x,max_x,min_z,max_z}（world_bounds 或
    spatial_json.room 口径，原点=地板中心）；None/空/脏数据原样返回
    （fail-open，零回归）。只改写名字参数后的前两个数值参数（x, z），
    options/facing/y/hold 等一律不动；解析失败的语句跳过（fail-open，
    不丢字符——丢字符会让重放状态与旧链不等价）。

    返回 (new_code, diagnostics)：每处被钳制的站位产生一条
    three_code_position_clamped 告警（severity=warning，不阻断落库）。
    确定性纯函数、幂等（钳制后再钳制无变化），零 LLM。
    """
    text = normalize_three_scene_code(code)
    if not text or not bounds:
        return text, []
    try:
        eff = _effective_clamp_bounds(bounds, margin)
    except (TypeError, ValueError, KeyError):
        return text, []
    replacements: List[Tuple[int, int, str]] = []
    diagnostics: List[Dict[str, Any]] = []
    for match in _POSITION_CLAMP_RE.finditer(text):
        api_name = match.group(1)
        open_index = match.end() - 1
        close_index = _matching_paren(text, open_index)
        if close_index is None:
            continue
        args_text = text[open_index + 1: close_index]
        name_match = _STRING_ARG_RE.search(args_text)
        if not name_match:
            continue
        rest = args_text[name_match.end():]
        rest_offset = open_index + 1 + name_match.end()
        nums = list(NUM_RE.finditer(rest))
        if len(nums) < 2:
            continue
        try:
            x = float(nums[0].group())
            z = float(nums[1].group())
        except (TypeError, ValueError):
            continue
        nx, nz = _clamp_to_bounds(x, z, eff)
        if abs(nx - x) < 1e-9 and abs(nz - z) < 1e-9:
            continue
        replacements.append((
            rest_offset + nums[0].start(), rest_offset + nums[0].end(),
            _format_coord(nx),
        ))
        replacements.append((
            rest_offset + nums[1].start(), rest_offset + nums[1].end(),
            _format_coord(nz),
        ))
        diagnostics.append({
            "code": "three_code_position_clamped",
            "severity": "warning",
            "message": f"{api_name}({name_match.group(0)}) 站位 ({x:.2f}, {z:.2f}) "
                       f"越出房间包围盒，已钳制到 ({nx:.2f}, {nz:.2f})",
        })
    if not replacements:
        return text, []
    # 从后往前替换，保持先前偏移有效（各调用语句的 span 互不重叠）
    replacements.sort(key=lambda item: item[0], reverse=True)
    new_text = text
    for start, end, value in replacements:
        new_text = new_text[:start] + value + new_text[end:]
    return new_text, diagnostics


def _yaw_deg(eye: Dict[str, float], target: Dict[str, float]) -> float:
    """机位朝向（度）：罗盘方位角 ∈ [0, 360)，与 compass.azimuth_deg /
    scene_plate_angle_cache.camera_yaw_deg 同口径（世界元数据约定：0=北=-Z、
    90=东=+X，顺时针）。"""
    dx = float(target["x"]) - float(eye["x"])
    dz = float(target["z"]) - float(eye["z"])
    return azimuth_deg((dx, dz), (0.0, 0.0))


# opposite 推进点与高体块（墙/楼体）之间保留的间隙：贴墙但不嵌墙
_OPPOSITE_WALL_MARGIN = 0.35
# 推进点可接受的最小推进距离（与 audit 的绝对下限 2m 同口径；原实现用
# max(2m, 对角线×40%)，外景大地面把包围盒撑到 14m+ 后该阈值变成 6m+，
# 推进点被判「太近」落入远角退化分支——真机：3号楼楼下 opposite 被甩到
# 院子对角、朝向偏 119°）
_OPPOSITE_MIN_PUSH = 2.0


def _first_tall_block_t(
    world_text: str, ex: float, ez: float, ux: float, uz: float,
) -> Optional[float]:
    """沿 (ex,ez)+t·(ux,uz) 射线找第一个高体块（h≥墙高阈值）的进入参数 t。

    只统计墙状高体块：外景立面场景里推进点会穿进楼体/围墙内部（真机：
    3号楼楼下 opposite 埋进 1.2m 厚楼墙），必须在墙前停下。家具等矮块
    （h<1.2）不拦。无命中返回 None。
    """
    best: Optional[float] = None
    for box in _stage_geometry_from_world(world_text):
        if box["h"] < _WALL_HEIGHT_MIN:
            continue
        # 射线与轴对齐矩形的进入/离开参数（slab 法）
        t_enter, t_exit = 0.0, math.inf
        ok = True
        for e, u, lo, hi in ((ex, ux, box["min_x"], box["max_x"]),
                             (ez, uz, box["min_z"], box["max_z"])):
            if abs(u) < 1e-9:
                if e < lo or e > hi:
                    ok = False
                    break
                continue
            t1, t2 = (lo - e) / u, (hi - e) / u
            if t1 > t2:
                t1, t2 = t2, t1
            t_enter, t_exit = max(t_enter, t1), min(t_exit, t2)
            if t_enter > t_exit:
                ok = False
                break
        if not ok or t_exit <= 1e-6:
            continue
        t_hit = max(t_enter, 0.0)
        if best is None or t_hit < best:
            best = t_hit
    return best


def derive_opposite_anchor(world_code: Any, default_anchor: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """按 §2.4 规则从布景包围盒 + default 锚点自动推导 180° 对面锚点。

    - 常规：沿 default 视线方向推进，止于内缩包围盒边缘**或途中第一面
      高体块墙前**（_OPPOSITE_WALL_MARGIN 间隙，外景楼体不会埋相机），
      朝向回看 default；eye 高度沿用 default；
    - 退化（推进点距 default < _OPPOSITE_MIN_PUSH，小房间/异形）：取离
      default 最远的包围盒角（内缩 0.5m），**回看 default**（保证与
      default 相对 180°，不再朝屋心——远角朝屋心实测偏出 ±30° 容差）。
    返回 {'eye','target','fov'}；无 default 或无包围盒时返回 None
    （fail-open，调用方跳过 opposite 追加）。
    """
    if default_anchor is None:
        default_anchor = extract_anchor_cameras(world_code).get("default")
    if not default_anchor:
        return None
    text = normalize_three_scene_code(world_code)
    bounds = world_bounds(text)
    if not bounds:
        return None
    try:
        eye = default_anchor["eye"]
        target = default_anchor["target"]
        dx = float(target["x"]) - float(eye["x"])
        dz = float(target["z"]) - float(eye["z"])
        norm = math.hypot(dx, dz)
    except (KeyError, TypeError, ValueError):
        return None
    inner = _shrink_bounds(bounds, 0.5)
    if norm > 1e-6:
        ux, uz = dx / norm, dz / norm
        # 视线方向与内缩包围盒求交：取各轴最紧的正向边界
        ts: List[float] = []
        if ux > 1e-9:
            ts.append((inner["max_x"] - eye["x"]) / ux)
        elif ux < -1e-9:
            ts.append((inner["min_x"] - eye["x"]) / ux)
        if uz > 1e-9:
            ts.append((inner["max_z"] - eye["z"]) / uz)
        elif uz < -1e-9:
            ts.append((inner["min_z"] - eye["z"]) / uz)
        positive = [t for t in ts if t > 0]
        if positive:
            t = min(positive)
            t_wall = _first_tall_block_t(text, float(eye["x"]), float(eye["z"]), ux, uz)
            if t_wall is not None:
                t = min(t, t_wall - _OPPOSITE_WALL_MARGIN)
            ox = eye["x"] + ux * t
            oz = eye["z"] + uz * t
            ox, oz = _clamp_to_bounds(ox, oz, inner)
            if t > 0 and math.hypot(ox - eye["x"], oz - eye["z"]) >= _OPPOSITE_MIN_PUSH:
                return {
                    "eye": {"x": ox, "y": float(eye.get("y") or 1.55), "z": oz},
                    "target": {"x": float(eye["x"]), "y": float(eye.get("y") or 1.55), "z": float(eye["z"])},
                    "fov": 45.0,
                }
    # 退化：离 default 最远的包围盒角（内缩），回看 default（保证 ±30° 容差内）
    corner_candidates = (
        (inner["min_x"], inner["min_z"]),
        (inner["min_x"], inner["max_z"]),
        (inner["max_x"], inner["min_z"]),
        (inner["max_x"], inner["max_z"]),
    )
    cx, cz = max(corner_candidates, key=lambda p: math.hypot(p[0] - eye["x"], p[1] - eye["z"]))
    return {
        "eye": {"x": cx, "y": float(eye.get("y") or 1.55), "z": cz},
        "target": {"x": float(eye["x"]), "y": float(eye.get("y") or 1.55), "z": float(eye["z"])},
        "fov": 45.0,
    }


def append_anchor_lines(world_code: str, default_anchor: Optional[Dict[str, Any]] = None) -> str:
    """给布景世界末尾追加系统双锚点（幂等：已有同名牌不重复追加）。

    default 取段首镜 setCamera（调用方传入或从 world 现有锚点提取）；
    opposite 由 derive_opposite_anchor 自动推导（LLM 契约不感知锚点）。
    """
    text = normalize_three_scene_code(world_code)
    if not text:
        return ""
    existing = extract_anchor_cameras(text)
    lines = [text]
    default = default_anchor or existing.get("default")
    if default and not existing.get("default"):
        lines.append(format_set_anchor_line("default", default["eye"], default["target"], default.get("fov") or 45.0))
    if not existing.get("opposite"):
        opposite = derive_opposite_anchor(text, default)
        if opposite:
            lines.append(format_set_anchor_line(
                "opposite", opposite["eye"], opposite["target"], opposite["fov"]))
    return "\n".join(lines)


def audit_anchor_constraints(world_code: Any) -> List[Dict[str, Any]]:
    """§2.4 双锚点摆放约束校验（violation 只出 warning，不阻断保存）。

    约束：包围盒内缩 ≥0.5m 且不嵌体块 / 边缘带（距某面墙 ≤ 短边×25%）/
    相互距离 ≥ max(2m, 对角线×40%) / 朝向相对（±30° 容差）。锚点缺失
    不在此报（extract 的 fail-open 语义由消费方处理）。
    """
    diagnostics: List[Dict[str, Any]] = []
    text = normalize_three_scene_code(world_code)
    if not text:
        return diagnostics
    anchors = extract_anchor_cameras(text)
    default = anchors.get("default")
    opposite = anchors.get("opposite")
    if not default or not opposite:
        return diagnostics
    bounds = world_bounds(text)
    if not bounds:
        return diagnostics
    ex, ez = float(default["eye"]["x"]), float(default["eye"]["z"])
    ox, oz = float(opposite["eye"]["x"]), float(opposite["eye"]["z"])
    inner = _shrink_bounds(bounds, 0.5)
    width = bounds["max_x"] - bounds["min_x"]
    depth = bounds["max_z"] - bounds["min_z"]
    short_side = max(min(width, depth), 0.1)
    diag = math.hypot(width, depth)
    # 封闭房间判定（与入口审计同口径）：外景/开放场景的包围盒被大地面
    # 撑大，「贴边拍摄」「对角线×40% 间距」这类室内规则会误报——真机：
    # 3号楼楼下 default 站院子中央拍楼体被报「距墙 4.10m 超边缘带」。
    wall_like_count = sum(1 for b in _stage_geometry_from_world(text)
                          if _is_wall_like(b, bounds))
    enclosed = wall_like_count >= _ROOM_WALL_MIN_COUNT

    def _eye_warn(which: str, x: float, z: float) -> None:
        if x < inner["min_x"] - 1e-6 or x > inner["max_x"] + 1e-6 or z < inner["min_z"] - 1e-6 or z > inner["max_z"] + 1e-6:
            diagnostics.append({
                "code": "anchor_not_inset",
                "severity": "warning",
                "message": f"{which} 锚点不在布景包围盒内缩 0.5m 的内部，建议拖到边缘带内",
            })
            return
        if not enclosed:
            return
        dist_walls = min(x - bounds["min_x"], bounds["max_x"] - x, z - bounds["min_z"], bounds["max_z"] - z)
        if dist_walls > short_side * 0.25 + 1e-6:
            diagnostics.append({
                "code": "anchor_not_edge_band",
                "severity": "warning",
                "message": f"{which} 锚点距最近的墙 {dist_walls:.2f}m 超过边缘带（短边×25%），"
                           "贴边拍摄才能让分镜机位落到场景图可见范围内",
            })

    _eye_warn("default（0° 蓝标）", ex, ez)
    _eye_warn("opposite（180° 红标）", ox, oz)
    for label, anchor in (("default", default), ("opposite", opposite)):
        eye_y = float(anchor["eye"].get("y") or 0)
        if not (1.4 <= eye_y <= 1.8):
            diagnostics.append({
                "code": "anchor_eye_height",
                "severity": "warning",
                "message": f"{label} 锚点眼高 {eye_y:.2f}m 建议落在站姿眼高 1.5~1.6m",
            })
    sep = math.hypot(ox - ex, oz - ez)
    # 封闭房间才按对角线比例要求「看到屋子两端」；外景大地面包围盒会让
    # 比例阈值虚高（对角线 16m → 6.6m），楼门口的正反打 2m+ 已有效。
    min_sep = max(2.0, diag * 0.4) if enclosed else 2.0
    if sep < min_sep - 1e-6:
        rule = "max(2m, 对角线×40%)" if enclosed else "2m（室外/开放场景）"
        diagnostics.append({
            "code": "anchors_too_close",
            "severity": "warning",
            "message": f"两锚点相距 {sep:.2f}m < {rule}={min_sep:.2f}m——"
                       "0° 与 180° 要看到屋子两端，两张参考图才有互补价值",
        })
    try:
        relative = (float(_yaw_deg(opposite["eye"], opposite["target"]))
                    - float(_yaw_deg(default["eye"], default["target"]))) % 360.0
        if relative > 180.0:
            relative -= 360.0
        dyaw = abs(abs(relative) - 180.0)
        if dyaw > 30.0:
            diagnostics.append({
                "code": "anchors_not_opposite",
                "severity": "warning",
                "message": f"opposite 朝向与 default 相对偏角 {dyaw:.0f}° 超过 ±30° 容差",
            })
    except (TypeError, ValueError):
        pass
    return diagnostics


# ==================== 入口完整性（§2.5，纯几何 fail-open） ====================
# 阈值单一真源在 config/three_scene_constants.py（拆分提示词/audit/对面图
# 门洞行三处共用，数值与语义说明见该文件——不在本模块重复定义）。
_WALL_HEIGHT_MIN = _ENT.WALL_HEIGHT_MIN
_WALL_THIN_MAX = _ENT.WALL_THIN_MAX
_WALL_LONG_MIN = _ENT.WALL_LONG_MIN
_ROOM_WALL_MIN_COUNT = _ENT.ROOM_WALL_MIN_COUNT
_ENTRANCE_GAP_MIN = _ENT.GAP_MIN
_DOOR_BLOCK_MAX = _ENT.GAP_MAX
_DOOR_NEIGHBOR_MIN = _ENT.DOOR_NEIGHBOR_MIN


def _is_wall_like(box: Dict[str, float], bounds: Dict[str, float]) -> bool:
    """墙状块：薄而长、高 ≥1.2m、贴包围盒某条边（边距 ≤ 薄边 2 倍）。"""
    if box["h"] < _WALL_HEIGHT_MIN:
        return False
    span_x = box["max_x"] - box["min_x"]
    span_z = box["max_z"] - box["min_z"]
    thin = min(span_x, span_z)
    long_ = max(span_x, span_z)
    # 浮点容差：1.5m 墙段的 span 实测会算出 1.4999999999999996，卡线
    # 排除会让 3 面墙的房间凑不满 _ROOM_WALL_MIN_COUNT 直接跳过审计
    if thin > _WALL_THIN_MAX or long_ + _ENT.FLOAT_EPS < _WALL_LONG_MIN:
        return False
    edge_tol = thin * 2.0 + _ENT.EDGE_TOL
    near_left = abs(box["min_x"] - bounds["min_x"]) <= edge_tol
    near_right = abs(box["max_x"] - bounds["max_x"]) <= edge_tol
    near_top = abs(box["min_z"] - bounds["min_z"]) <= edge_tol
    near_bottom = abs(box["max_z"] - bounds["max_z"]) <= edge_tol
    return bool(near_left or near_right or near_top or near_bottom)


def _merge_intervals(intervals: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    if not intervals:
        return []
    ordered = sorted(intervals)
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end + 1e-9:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return merged


def _gap_in_covered(covered: List[Tuple[float, float]], low: float, high: float) -> Optional[Tuple[float, float]]:
    """汇合覆盖后在 [low, high] 上找第一个 ≥0.9m 的地面缺口（含浮点容差）。

    优先「两段墙之间的缺口」（真门洞）；没有相邻缺口时才回退边端开放
    （三面墙房间的敞开侧也算入口候选，供编辑器标注动线——但它不是门洞，
    门洞行消费侧按宽度过滤）。边端开放若先扫，会把真门洞遮蔽掉。
    """
    for i in range(len(covered) - 1):
        gap_start, gap_end = covered[i][1], covered[i + 1][0]
        if gap_end - gap_start >= _ENTRANCE_GAP_MIN + _ENT.FLOAT_EPS:
            return (gap_start, gap_end)
    if covered:
        if covered[0][0] - low >= _ENTRANCE_GAP_MIN + _ENT.FLOAT_EPS:
            return (low, covered[0][0])
        if high - covered[-1][1] >= _ENTRANCE_GAP_MIN + _ENT.FLOAT_EPS:
            return (covered[-1][1], high)
    elif high - low >= _ENTRANCE_GAP_MIN + _ENT.FLOAT_EPS:
        return (low, high)
    return None


def audit_entrance(world_code: Any) -> List[Dict[str, Any]]:
    """封闭房间必须留门洞（角色不能凭空进屋）；纯几何、无 IO、全 warning。

    - 墙状块 <3 → 非房间类（室外/开放/车内/楼梯），跳过（空诊断）；
    - 汇合每条包围盒边的地面覆盖区间（抬高的块 y>0.2 如门楣不计）：
      ≥0.9m 缺口 → entrance_candidates（记录缺口区间供编辑器标注）；
      无缺口但存在「短门块」（沿边长度 ≤1.3m 且两侧接 ≥1.5m 长墙段）→
      视为门体，算有入口；
    - 全封闭且无门体 → entrance_missing（warning，不阻断拆分）。
    """
    diagnostics: List[Dict[str, Any]] = []
    text = normalize_three_scene_code(world_code)
    if not text:
        return diagnostics
    bounds = world_bounds(text)
    if not bounds:
        return diagnostics
    boxes = _stage_geometry_from_world(text)
    walls = [b for b in boxes if _is_wall_like(b, bounds)]
    if len(walls) < _ROOM_WALL_MIN_COUNT:
        return diagnostics

    edge_defs = (
        ("min_x", lambda b: (b["min_z"], b["max_z"]), lambda b: (b["min_x"], b["max_x"]), "x-"),
        ("max_x", lambda b: (b["min_z"], b["max_z"]), lambda b: (b["min_x"], b["max_x"]), "x+"),
        ("min_z", lambda b: (b["min_x"], b["max_x"]), lambda b: (b["min_z"], b["max_z"]), "z-"),
        ("max_z", lambda b: (b["min_x"], b["max_x"]), lambda b: (b["min_z"], b["max_z"]), "z+"),
    )
    candidates: List[Dict[str, Any]] = []
    sealed_edges = 0
    for edge_key, span_of, extent_of, edge_label in edge_defs:
        edge_line = bounds[edge_key]
        on_edge = [
            b for b in boxes
            if b["y"] <= 0.2  # 抬高的块（门楣等）不计地面覆盖
            and b["h"] >= _WALL_HEIGHT_MIN  # 地面/台面等矮块不是墙：真机更衣室
            # 地面端点距包围盒边恰好 EDGE_TOL，容差内计入曾把整个缺口吞掉
            # （缺口是否检出取决于浮点尾数），靠噪声工作不可接受
            and (
                abs(extent_of(b)[0] - edge_line) <= _ENT.EDGE_TOL
                or abs(extent_of(b)[1] - edge_line) <= _ENT.EDGE_TOL
            )
        ]
        covered = _merge_intervals([span_of(b) for b in on_edge])
        low, high = span_of({"min_x": bounds["min_x"], "max_x": bounds["max_x"],
                             "min_z": bounds["min_z"], "max_z": bounds["max_z"]})
        gap = _gap_in_covered(covered, low, high)
        if gap:
            candidates.append({
                "edge": edge_label,
                "from": round(gap[0], 3),
                "to": round(gap[1], 3),
            })
            continue
        # 短门块：无缺口时看本边原始分段——一个长度 ≤1.3m 的块，两侧邻块
        # （相接）长度 ≥1.5m → 视为门体（merge 后短段会被吞掉，必须用原始
        # 分段判定）。比较带浮点容差，同 _is_wall_like/_gap_in_covered。
        spans_raw = sorted(span_of(b) for b in on_edge)
        door_found = False
        for idx, (start, end) in enumerate(spans_raw):
            if end - start > _DOOR_BLOCK_MAX + _ENT.FLOAT_EPS:
                continue
            has_left = any(
                prev[1] - prev[0] + _ENT.FLOAT_EPS >= _DOOR_NEIGHBOR_MIN and abs(prev[1] - start) <= _ENT.EDGE_TOL
                for prev in spans_raw[:idx]
            )
            has_right = any(
                nxt[1] - nxt[0] + _ENT.FLOAT_EPS >= _DOOR_NEIGHBOR_MIN and abs(nxt[0] - end) <= _ENT.EDGE_TOL
                for nxt in spans_raw[idx + 1:]
            )
            if has_left and has_right:
                candidates.append({
                    "edge": edge_label,
                    "from": round(start, 3),
                    "to": round(end, 3),
                    "door_block": True,
                })
                door_found = True
                break
        if door_found:
            continue
        sealed_edges += 1
    if candidates:
        diagnostics.append({
            "code": "entrance_candidates",
            "severity": "info",
            "message": f"检测到 {len(candidates)} 个入口候选（地面缺口/门体），"
                       "供场景编辑器标注入场动线",
            "candidates": candidates,
        })
        return diagnostics
    if sealed_edges >= 4:
        diagnostics.append({
            "code": "entrance_missing",
            "severity": "warning",
            "message": f"封闭房间没有检测到入口——两段墙拼出 ≥{_ENT.GAP_MIN:g}m 的地面缺口"
                       "（或画门框体块），否则角色入场没有来处、机位截图看不出进门动线；"
                       "可在场景 3D 编辑器补画",
        })
    return diagnostics


def extract_entrances(world_code: Any) -> List[Dict[str, Any]]:
    """门位结构化登记（2026-11-21 门位纠偏）：把「3D 认可的门」一次性固化。

    拆分落库 / 场景编辑器保存时调用，audit_entrance 的入口候选转成可持久化
    的门位记录，写入 location.entrances；对面图生成（scene_plate_angle_cache）
    直接读这份登记确定门的位置——不再每次生成时重跑几何检测，拆分时认可
    的门与对面图画出的门永久同口径。code_hash 记录登记时的布景代码指纹，
    消费侧不匹配（场景被编辑过）自动回退实时检测，不会用过期门位。
    """
    text = normalize_three_scene_code(world_code)
    if not text:
        return []
    bounds = world_bounds(text)
    if not bounds:
        return []
    entries: List[Dict[str, Any]] = []
    for diag in audit_entrance(text):
        if diag.get("code") != "entrance_candidates":
            continue
        for cand in diag.get("candidates") or []:
            edge = str(cand.get("edge") or "")
            lo = float(cand.get("from") or 0.0)
            hi = float(cand.get("to") or 0.0)
            mid = (lo + hi) / 2
            if edge == "x-":
                cx, cz = bounds["min_x"], mid
            elif edge == "x+":
                cx, cz = bounds["max_x"], mid
            elif edge == "z-":
                cx, cz = mid, bounds["min_z"]
            elif edge == "z+":
                cx, cz = mid, bounds["max_z"]
            else:
                continue
            entries.append({
                "edge": edge,
                "from": round(lo, 3),
                "to": round(hi, 3),
                "center": {"x": round(cx, 3), "z": round(cz, 3)},
                "width": round(hi - lo, 3),
                "kind": "door_block" if cand.get("door_block") else "gap",
                "code_hash": hashlib.md5(text.encode("utf-8")).hexdigest()[:8],
            })
    return entries


__all__ = [
    "MAX_THREE_CODE_CHARS",
    "NUM_RE",
    "SCENE_START_MARKER",
    "ANCHOR_NAMES",
    "audit_anchor_constraints",
    "audit_entrance",
    "audit_three_scene_code",
    "audit_three_scene_codes_for_shots",
    "audit_world_code",
    "append_anchor_lines",
    "build_three_code_preview",
    "clamp_three_scene_code_positions",
    "compose_chain",
    "derive_opposite_anchor",
    "extract_anchor_cameras",
    "extract_entrances",
    "extract_last_set_camera",
    "find_fixture_prop_id_conflicts",
    "format_set_anchor_line",
    "is_sequence_start_code",
    "list_actor_calls",
    "location_segment_starts",
    "namespace_fixture_prop_ids",
    "normalize_entity_name",
    "normalize_three_scene_code",
    "parse_stage_blocks",
    "rewrite_fixture_prop_references",
    "segment_start_of_chain",
    "split_world_and_camera",
    "world_bounds",
    "world_of_sequence",
]
