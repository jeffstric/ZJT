# -*- coding: utf-8 -*-
"""场景 3D 空间「根据默认图生成」（location_3d_space_design.md §4.6）。

剧本工作台场景编辑处一键按场景默认图生成布景世界，不依赖剧本拆分上提：

    默认图 + 场景名称/描述 ──VL──▶ 世界代码 ──校验──▶ 布景世界
                                                    │
              照片机位 default 锚点（VL 推导，失败回退代码里的 setCamera）
                                                    │
                        append_anchor_lines（双锚点）+ 入口/锚点审计

生成逻辑**复用效果模式拆分（storyboard.html「生成3D空间」）的同一套**，
不另立契约——两处产出的世界形态一致，后续拆分按「非空则复用」直接使用：

| 环节 | 复用的拆分逻辑 |
| --- | --- |
| 提示词 | **2026-12-11 起自包含**（`location_world_generate_prompts.py` 的四步工作法 + layout 输出）；此前带入 `THREE_SCENE_CODE_REQUIREMENTS`，那份 1 万字条款约 64% 讲分镜的角色/道具/站位/景别/画面描述，布景世界用不上且互相矛盾 |
| 附图说明 | 不带（`scene_ref_image_caption` 里的「照片左物体 x 为正」平面映射是楼梯离墙事故的根源之一） |
| 回复提取 | `extract_three_scene_code_reply`（three_code.py，与拆分解析共用围栏剥离；只取 `three_scene_code`，`layout` 字段忽略） |
| 分解 / 锚点 | `split_world_and_camera` / `solve_photo_camera` / `append_anchor_lines` |

本模块只多一层薄包装：任务形态（不拆分、只生成布景世界）、模型挑选、
无效输出重试、落库。模型挑选：请求指定的模型 > 世界默认对话模型 > 首选
VL（IMAGE_DESCRIBE_PREFERRED_*），只在支持视觉的模型里选。带用户
auth_token 与 model_id 调用，由 LLM 客户端上报用量（算力计费，与拆分同口径）。

提示词资产在本包 `location_world_generate_prompts.py`（商业实现，随企业包
分发，2026-12-08 自主仓 `config/location_world_generate_constants.py` 迁入）；
生成参数（温度 / token 上限 / 重试次数 / 尺寸上限）在社区主仓
`config/location_world_generate_constants.py`；超时常量 LOCATION_WORLD_GEN_*
在 `config/constant.py`。
"""
from services.storyboard_spatial.exceptions import LocationWorldGenerateError
import asyncio
import json
import logging
import math
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from config.constant import (
    ASSET_LIST_DB_QUERY_TIMEOUT,
    ASSET_MUTATION_DB_TIMEOUT,
    IMAGE_DESCRIBE_PREFERRED_MODEL,
    IMAGE_DESCRIBE_PREFERRED_VENDOR,
    LOCATION_WORLD_GEN_AUTO_MAX_CONCURRENT,
    LOCATION_WORLD_GEN_IMAGE_TIMEOUT,
    LOCATION_WORLD_GEN_LLM_TIMEOUT,
    LOCATION_WORLD_GEN_TOTAL_TIMEOUT,
    VL_GATEWAY_DB_TIMEOUT,
)
from config.location_world_generate_constants import (
    LocationWorldGenerateConstants as _GEN,
)
from llm.llm_client_factory import normalize_model_selection_refs
from .location_world_generate_prompts import (
    EMPTY_DESCRIPTION_TEXT,
    GENERATE_RETRY_PROMPT_TMPL,
    GENERATE_SYSTEM_PROMPT,
    GENERATE_USER_PROMPT_TMPL,
    PREVIOUS_WORLD_SECTION_TMPL,
)
from model.location import LocationModel
from .env_glbs import env_glb_from_row
from .photo_camera_solver import solve_photo_camera
from .scene_plate_angle_cache import camera_yaw_deg
from .three_collision import _find_call_span, _split_top_level_args
from services.storyboard_spatial.three_code import (
    SCENE_START_MARKER,
    append_anchor_lines,
    audit_anchor_constraints,
    audit_entrance,
    audit_world_code,
    extract_anchor_cameras,
    extract_entrances,
    extract_last_set_camera,
    extract_three_scene_code_reply,
    find_world_narrative_calls,
    namespace_fixture_prop_ids,
    normalize_three_scene_code,
    parse_stage_blocks,
    split_world_and_camera,
    unify_code_newlines,
    world_bounds,
)
from services.vl_gateway import call_vl, image_url_to_base64, pick_vl_model

logger = logging.getLogger(__name__)


_SCENE_LABEL_RE = re.compile(r"^(\s*startScene\s*\(\s*)(['\"])(.*?)\2", re.DOTALL)


def set_world_scene_label(world_code: str, scene_name: str) -> str:
    """把世界首行 startScene('…') 的场景名统一成本场景的名字（纯函数）。

    生成时模型常按描述另起一个名字（「保安更衣室」写成「凌云大厦保安更衣室」），
    与拆分上提的世界（场景名）不一致。名字用 json.dumps 转义成 JS 字符串字面量。
    """
    name = str(scene_name or "").strip()
    text = str(world_code or "")
    if not name or not text:
        return text
    return _SCENE_LABEL_RE.sub(
        lambda match: match.group(1) + json.dumps(name, ensure_ascii=False), text, count=1
    )


# ==================== 纯函数（pytest 覆盖） ====================

def build_world_from_generated_code(reply: Any) -> Dict[str, Any]:
    """模型回复 → 布景世界（纯函数）。

    回复提取走拆分同一套（extract_three_scene_code_reply）；世界切分走拆分
    落库同一把函数（split_world_and_camera）。返回
    {'ok', 'world_code', 'camera', 'errors', 'stage_count', 'fixture_renames'}：
    - world_code：startScene + makeStage / 不带 hold 的 makeProp，setCamera 与
      演员/手持剥离；
    - camera：回复里最后一条 setCamera（照片机位兜底），没有为 None；
    - errors：不构成有效世界的原因（空输出 / 无 startScene / 体块不足 /
      尺寸数量级异常），ok=False 时非空。
    """
    code = unify_code_newlines(extract_three_scene_code_reply(reply))
    result: Dict[str, Any] = {"ok": False, "world_code": "", "camera": None, "errors": [], "stage_count": 0}
    if not code:
        result["errors"] = ["输出为空（需要 JSON 对象，three_scene_code 字段放代码）"]
        return result
    errors: List[str] = []
    if SCENE_START_MARKER not in code:
        errors.append("第一行必须是 startScene('场景名')")
    world, _segment = split_world_and_camera(code)
    # 硬校验：布景世界不能带角色 / 手持道具 / 机位（语句没被切开时切分会漏，
    # 这样的世界一旦落库会被后续拆分当成权威布景）。带角色 → 视为无效输出，
    # 由调用方带错误原因重试。
    leaked_calls = find_world_narrative_calls(world)
    if leaked_calls:
        errors.append(
            f"布景世界里混有叙事态 / 机位调用（{'、'.join(leaked_calls)}）："
            "世界只能含静态布景（startScene / makeStage / 不带 hold 的 makeProp），"
            "每条调用单独写一行"
        )
    # 布景件 id 归一（2026-12-08，location_3d_space_design.md §2.3）：自动生成
    # 世界不知道剧本道具，只按 prop_数字 形态判定——非手持 makeProp 的
    # prop_数字 id 一律改写 fixture_序号、缺失补写，落库前完成（与拆分上提
    # 同一把归一函数；自动生成世界的摆件不该占用剧本道具命名空间）。
    world, fixture_renames = namespace_fixture_prop_ids(world)
    blocks = parse_stage_blocks(world)
    if len(blocks) < _GEN.MIN_STAGE_BLOCKS:
        errors.append(
            f"makeStage 体块不足（至少 {_GEN.MIN_STAGE_BLOCKS} 块：地面之外还要有墙体或陈设；"
            "参数必须全是数字字面量）"
        )
    oversize = [
        block["name"] for block in blocks
        if max(abs(block["w"]), abs(block["d"]), abs(block["h"])) > _GEN.MAX_BLOCK_SIZE_METERS
    ]
    if oversize:
        errors.append(f"体块尺寸超出真实范围（单位应为米）：{'、'.join(oversize[:5])}")
    bounds = world_bounds(world)
    if bounds and max(
        bounds["max_x"] - bounds["min_x"], bounds["max_z"] - bounds["min_z"]
    ) > _GEN.MAX_SPAN_METERS:
        errors.append(f"房间跨度超出真实范围（单位应为米，上限 {_GEN.MAX_SPAN_METERS:g} 米）")
    result.update({
        "ok": not errors,
        "world_code": world,
        "camera": extract_last_set_camera(code),
        "errors": errors,
        "stage_count": len(blocks),
        "fixture_renames": fixture_renames,
    })
    return result


# 门体识别排除词：门框/门楣/门铃/配电箱门等不是门扇本体。
_MAIN_DOOR_EXCLUDE = (
    "门框", "门楣", "门铃", "门灯", "观察窗", "猫眼", "配电箱", "远端",
    "地垫", "把手", "门吸", "门牌",
)
_WORLD_XZ_CALL_RE = re.compile(
    r"(?<![A-Za-z0-9_$])(makeStage|makeProp)\s*\(\s*(['\"])(.*?)\2\s*,",
)


def _main_door_center(world_code: Any) -> Optional[Dict[str, Any]]:
    """识别世界里的主门扇，返回中心/尺寸；找不到返回 None（纯函数）。

    只认高 ≥1.8m、薄板（厚度 ≤0.35m）、宽度 0.6~1.8m 且名称不含门框/门楣/
    配电箱等排除词的体块；多个候选时取立面面积最大者。用于重新生成时的
    坐标对齐——门是门前场景最稳定的主体。
    """
    blocks = parse_stage_blocks(world_code) or []
    candidates = []
    for block in blocks:
        name = str(block.get("name") or "")
        # 门墙/门端墙是墙体，不是门扇本体（墙段面积更大，会抢走基准）。
        if "门" not in name or "墙" in name:
            continue
        if any(token in name for token in _MAIN_DOOR_EXCLUDE):
            continue
        height = abs(float(block.get("h") or 0))
        width = abs(float(block.get("w") or 0))
        depth = abs(float(block.get("d") or 0))
        if height < 1.8 or min(width, depth) > 0.35:
            continue
        span = max(width, depth)
        if not (0.6 <= span <= 1.8):
            continue
        candidates.append((span * height, {
            "name": name,
            "x": (float(block["min_x"]) + float(block["max_x"])) / 2.0,
            "z": (float(block["min_z"]) + float(block["max_z"])) / 2.0,
            "w": width,
            "d": depth,
        }))
    if not candidates:
        return None
    return max(candidates, key=lambda item: item[0])[1]


def _fmt_coord(value: float) -> str:
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return text if text not in ("", "-0") else "0"


def _shift_world_xz(world_code: Any, dx: float, dz: float) -> str:
    """把所有 makeStage/makeProp 的 x,z 坐标整体平移 dx/dz（纯函数）。

    makeStage 参数为 (name,w,d,x,z,...)，x/z 在第 3/4 个参数；makeProp 为
    (name,x,z,...)，在第 1/2 个。无法按数字解析的调用跳过（fail-open）。
    """
    src = str(world_code or "")
    replacements = []
    for match in _WORLD_XZ_CALL_RE.finditer(src):
        kind = match.group(1)
        span = _find_call_span(src, match.end())
        if span is None:
            continue
        args_start, close_idx = span
        parts = _split_top_level_args(src[args_start:close_idx])
        x_idx, z_idx = (2, 3) if kind == "makeStage" else (0, 1)
        if len(parts) <= z_idx:
            continue
        try:
            new_x = float(parts[x_idx].strip()) + dx
            new_z = float(parts[z_idx].strip()) + dz
        except (TypeError, ValueError):
            continue
        stripped = [part.strip() for part in parts]
        stripped[x_idx] = _fmt_coord(new_x)
        stripped[z_idx] = _fmt_coord(new_z)
        replacements.append((args_start, close_idx, " " + ", ".join(stripped)))
    for args_start, close_idx, text in reversed(replacements):
        src = src[:args_start] + text + src[close_idx:]
    return src


def _shift_camera_xz(camera: Optional[Dict[str, Any]], dx: float, dz: float) -> Optional[Dict[str, Any]]:
    """随世界一起平移 default 相机的 eye/target x/z（深拷贝，不改入参）。"""
    if not isinstance(camera, dict):
        return camera
    shifted = json.loads(json.dumps(camera))
    for key in ("eye", "target"):
        vec = shifted.get(key)
        if not isinstance(vec, dict):
            continue
        try:
            vec["x"] = round(float(vec.get("x") or 0) + dx, 3)
            vec["z"] = round(float(vec.get("z") or 0) + dz, 3)
        except (TypeError, ValueError):
            continue
    return shifted


def align_world_to_previous(new_world: Any, previous_world: Any) -> Dict[str, Any]:
    """重新生成时把新世界的主门中心平移到旧世界主门位置（纯函数）。

    重新生成最常见的破坏是坐标系整体漂移（门墙 z=6.4→1.5），而既有分镜的
    演员/机位仍是旧绝对坐标。门体可识别时整体平移新世界，使两者重合；
    找不到门/位移异常大时不强改，由调用方给 warning。返回
    {'world_code','applied','dx','dz','warning'}。
    """
    result: Dict[str, Any] = {
        "world_code": str(new_world or ""), "applied": False,
        "dx": 0.0, "dz": 0.0, "warning": "",
    }
    old_door = _main_door_center(previous_world)
    new_door = _main_door_center(new_world)
    if not old_door or not new_door:
        return result
    dx = old_door["x"] - new_door["x"]
    dz = old_door["z"] - new_door["z"]
    shift = math.hypot(dx, dz)
    if shift < 0.3:
        return result
    if shift > float(_GEN.DOOR_ALIGN_MAX_SHIFT_METERS):
        result["warning"] = (
            f"新旧主门位置相差 {shift:.1f} 米，超过安全平移上限 "
            f"{_GEN.DOOR_ALIGN_MAX_SHIFT_METERS:g} 米，未自动对齐；"
            "请核对是否识别错门或单位异常"
        )
        return result
    result["world_code"] = _shift_world_xz(new_world, dx, dz)
    result.update({"applied": True, "dx": dx, "dz": dz})
    if (old_door["w"] >= old_door["d"]) != (new_door["w"] >= new_door["d"]):
        result["warning"] = (
            "新旧主门的朝向轴不一致（可能从端墙变到了侧墙）；"
            "已按门中心平移，但墙面朝向仍需在 3D 编辑器核对"
        )
    return result


def _fill(template: str, **values: str) -> str:
    """按名替换 {占位符}。模板里有字面的 JSON 示例（{"three_scene_code": ...}），
    不能用 str.format（花括号会被当成占位符）。"""
    for key, value in values.items():
        template = template.replace("{" + key + "}", value)
    return template


def build_generation_prompts(
    scene_name: str,
    description: str,
    feedback_errors: Optional[List[str]] = None,
    previous_world_code: str = "",
) -> Tuple[str, str]:
    """组装 (system, user) 提示词。

    system = 四步工作法 + layout 输出格式 + 正例（2026-12-11 起自包含，不再由
    user 消息带入拆分首镜条款 THREE_SCENE_CODE_REQUIREMENTS——那份 1 万字条款
    约 64% 讲分镜的角色/道具/站位/景别/画面描述，布景世界用不上且互相矛盾）。
    user = 场景名称 + 描述 + 旧世界坐标锁定（重新生成时）+ 一句任务指令；
    重试时把上一次的问题追加到末尾。
    """
    desc = str(description or "").strip()
    if len(desc) > _GEN.DESCRIPTION_MAX_CHARS:
        desc = desc[:_GEN.DESCRIPTION_MAX_CHARS]
    previous_section = ""
    previous = str(previous_world_code or "").strip()
    if previous:
        previous = previous[: _GEN.PREVIOUS_WORLD_MAX_CHARS]
        previous_section = _fill(PREVIOUS_WORLD_SECTION_TMPL, code=previous)
    user_prompt = _fill(
        GENERATE_USER_PROMPT_TMPL,
        name=str(scene_name or "").strip() or "未命名场景",
        description=desc or EMPTY_DESCRIPTION_TEXT,
        previous_world_section=previous_section,
    )
    if feedback_errors:
        user_prompt += _fill(
            GENERATE_RETRY_PROMPT_TMPL,
            errors="\n".join(f"- {item}" for item in feedback_errors),
        )
    return GENERATE_SYSTEM_PROMPT, user_prompt


def build_image_caption(scene_name: str) -> str:
    """默认图的附图说明：v5 提示词不带附图说明（那份文案里的「照片左物体 x 为正」
    平面映射正是楼梯离墙事故的根源之一），返回空串让 call_vl 跳过。"""
    return ""


def build_model_hint(payload: Any, world_default: Any) -> Optional[Dict[str, Any]]:
    """生成用模型提示：请求体里的模型选择 > 世界默认对话模型；没有则 None
    （调用方回退首选 VL）。model_id / vendor_id 走统一归一化（复合串还原）。

    同步查库函数（normalize_model_selection_refs），async 调用方须用
    asyncio.to_thread 包裹。
    """
    payload = payload if isinstance(payload, dict) else {}
    source = payload if str(payload.get("model") or "").strip() else (
        world_default if isinstance(world_default, dict) else None
    )
    if not source:
        return None
    name = str(source.get("model") or "").strip()
    if not name:
        return None
    _model_id, vendor_id = normalize_model_selection_refs(source.get("model_id"), source.get("vendor_id"))
    return {"model": name, "vendor_id": _specific_vendor_or_none(vendor_id)}


# normalize_model_selection_refs 的 default_vendor_id 默认值 = 「未指定」哨兵：
# 解析不出模型归属时原样返回 1，而不是真实 vendor。
_UNSPECIFIED_VENDOR_ID = 1


def _specific_vendor_or_none(vendor_id: Any) -> Optional[int]:
    """把归一化结果里的「未指定」哨兵换成 None。

    pick_vl_model 带 vendor_id 时只在同 vendor 下按模型名匹配——把哨兵 1 当
    真实 vendor 传进去，一个归属没解析出来的模型会被限定在 vendor 1 下匹配
    落空，悄悄退到别的模型。解析不出归属时不传 vendor，只按模型名匹配。
    """
    if vendor_id in (None, ""):
        return None
    try:
        numeric = int(vendor_id)
    except (TypeError, ValueError):
        return None
    return None if numeric == _UNSPECIFIED_VENDOR_ID else numeric


def world_diagnostics(
    new_world: str,
    *,
    model_name: str,
    attempts: int,
    stage_count: int,
    camera_source: str,
    coordinate_alignment: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """生成结果的诊断清单：生成摘要 + 锚点来源 + 坐标对齐 + 世界/锚点/入口审计。"""
    diagnostics: List[Dict[str, Any]] = [{
        "code": "location_world_generated",
        "severity": "info",
        "message": f"3D 空间已根据默认图生成（模型 {model_name}，{stage_count} 个体块，第 {attempts} 次输出）",
    }]
    if camera_source == "photo_vl":
        diagnostics.append({
            "code": "location_anchor_from_photo",
            "severity": "info",
            "message": "0°（默认照片）锚点已由多模态模型按默认照片推导",
        })
    elif camera_source == "generated_set_camera":
        diagnostics.append({
            "code": "location_anchor_fallback_generated_camera",
            "severity": "info",
            "message": "照片机位推导不可用，0° 锚点取生成代码里的机位",
        })
    alignment = coordinate_alignment or {}
    if alignment.get("applied"):
        diagnostics.append({
            "code": "location_world_coordinate_aligned",
            "severity": "info",
            "message": (
                "已按旧世界主门基准对齐坐标"
                f"（X {float(alignment.get('dx') or 0):+.2f}m / "
                f"Z {float(alignment.get('dz') or 0):+.2f}m），"
                "既有分镜站位与机位保持同一坐标系"
            ),
        })
    if alignment.get("warning"):
        diagnostics.append({
            "code": "location_world_coordinate_alignment_warning",
            "severity": "warning",
            "message": str(alignment["warning"]),
        })
    diagnostics.extend(audit_world_code(new_world))
    if new_world:
        diagnostics.extend(audit_anchor_constraints(new_world))
        diagnostics.extend(audit_entrance(new_world))
        if not extract_anchor_cameras(new_world).get("default"):
            diagnostics.append({
                "code": "anchor_default_missing",
                "severity": "warning",
                "message": "世界没有 default 锚点（生成代码未写机位），场景库照片将无法与空间建立朝向基准",
            })
    return diagnostics


# ==================== 调度（LLM / 落库） ====================

async def pick_generation_model(model_hint: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """挑生成用的视觉模型：指定模型精确匹配 > 偏好 VL > 名称序。没有返回 None。"""
    hint = model_hint if isinstance(model_hint, dict) else {}
    name = str(hint.get("model") or "").strip()
    vendor_id = hint.get("vendor_id")
    return await asyncio.wait_for(
        pick_vl_model(
            IMAGE_DESCRIBE_PREFERRED_VENDOR,
            IMAGE_DESCRIBE_PREFERRED_MODEL,
            model=name or None,
            vendor_id=vendor_id if vendor_id not in (None, "") else None,
        ),
        timeout=VL_GATEWAY_DB_TIMEOUT + 5,
    )


async def generate_location_world(
    location: Any,
    *,
    auth_token: Optional[str] = None,
    model_hint: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """场景默认图 → 布景世界（含系统双锚点）。只生成不落库。

    返回 {'world_code', 'diagnostics', 'model', 'attempts', 'camera_source',
    'stage_count'}。失败抛 LocationWorldGenerateError（message 可展示）。
    模型输出不构成有效世界时带上错误原因重试，达上限仍无效才失败。
    """
    photo = str(getattr(location, "reference_image", None) or "").strip()
    if not photo:
        raise LocationWorldGenerateError(
            "场景没有默认图：请先上传默认图并保存，再来生成 3D 空间",
            code="no_reference_image", status_code=400,
        )
    scene_name = str(getattr(location, "name", None) or "").strip()
    description = str(getattr(location, "description", None) or "").strip()

    picked = await pick_generation_model(model_hint)
    if not picked:
        raise LocationWorldGenerateError(
            "未配置可用的视觉模型（生成 3D 空间需要能看图的模型）",
            code="no_vl_model", status_code=400,
        )
    model_info = {
        "name": picked.get("name"),
        "vendor_id": picked.get("vendor_id"),
        "model_id": picked.get("model_id"),
    }

    # 默认图 → data URL：场景图在 upload/location 下，不传 user_id
    # （传了会被限定到该用户的 workflow 目录而解析失败）
    ok, data_url, err = await asyncio.wait_for(
        image_url_to_base64(
            photo,
            compress_timeout=LOCATION_WORLD_GEN_IMAGE_TIMEOUT,
            allow_remote=True,
            remote_timeout=LOCATION_WORLD_GEN_IMAGE_TIMEOUT,
            user_id=None,
        ),
        timeout=LOCATION_WORLD_GEN_IMAGE_TIMEOUT + 5,
    )
    if not ok or not data_url:
        raise LocationWorldGenerateError(
            f"默认图读取失败：{err or '未知错误'}", code="image_unavailable", status_code=400,
        )

    # 重新生成（已有世界）时，旧布景是既有分镜的绝对坐标基准：注入提示词
    # 要求模型锁定坐标系，并在生成后用主门中心做确定性平移兜底。
    previous_world = normalize_three_scene_code(
        getattr(location, "three_scene_code", None))
    previous_layout = ""
    if previous_world:
        try:
            previous_layout = split_world_and_camera(previous_world)[0]
        except Exception:
            previous_layout = previous_world

    caption = build_image_caption(scene_name)
    built: Optional[Dict[str, Any]] = None
    feedback: Optional[List[str]] = None
    attempts = 0
    while built is None and attempts < _GEN.MAX_ATTEMPTS:
        attempts += 1
        system_prompt, user_prompt = build_generation_prompts(
            scene_name, description, feedback,
            previous_world_code=previous_layout,
        )
        ok, content, err = await asyncio.wait_for(
            call_vl(
                system_prompt,
                user_prompt,
                data_url,
                model=str(picked.get("name") or ""),
                llm_timeout=LOCATION_WORLD_GEN_LLM_TIMEOUT,
                vendor_id=picked.get("vendor_id"),
                model_id=picked.get("model_id"),
                auth_token=auth_token,
                temperature=_GEN.TEMPERATURE,
                max_tokens=_GEN.MAX_OUTPUT_TOKENS,
                image_caption=caption,
            ),
            timeout=LOCATION_WORLD_GEN_LLM_TIMEOUT + 15,
        )
        if not ok:
            feedback = [str(err or "视觉模型调用失败")]
            logger.warning("[world-generate] location=%s 第 %s 次调用失败: %s",
                           getattr(location, "id", None), attempts, feedback[0])
            continue
        candidate = build_world_from_generated_code(content)
        if not candidate["ok"]:
            feedback = candidate["errors"]
            logger.warning("[world-generate] location=%s 第 %s 次输出无效: %s",
                           getattr(location, "id", None), attempts, "；".join(feedback))
            continue

        # 有效候选即采用。不要再用 VL 的「布局审查」驱动重试：真机证明它
        # 会把照片里正对镜头的端墙门误判成「应在 ±X 侧墙」，反过来否决正确
        # 第一稿、把布局越改越乱（2026-12-03 305门前）。范围/物件约束已写进
        # 生成提示词，几何数量级由 build_world_from_generated_code 兜底。
        built = candidate

    if built is None:
        raise LocationWorldGenerateError(
            "模型输出不构成有效的 3D 空间：" + "；".join(feedback or []),
            code="invalid_output", status_code=502,
        )

    # 以下与拆分落库「空则上提」分支同一组函数、同一顺序
    world_code = set_world_scene_label(built["world_code"], scene_name)
    # 坐标连续性兜底：重新生成时把主门中心平移回旧世界位置，防止门墙整体
    # 漂移导致既有分镜演员落到墙外。必须在照片机位推导之前做，让 VL 看到的
    # 布局清单与最终坐标系一致。
    alignment = align_world_to_previous(world_code, previous_world)
    if alignment.get("applied"):
        world_code = alignment["world_code"]
        logger.info(
            "[world-generate] location=%s 已按旧主门对齐坐标 dx=%.2f dz=%.2f",
            getattr(location, "id", None), alignment["dx"], alignment["dz"],
        )

    # default 锚点：VL 看照片推导优先，失败回退代码里的 setCamera（回退
    # 机位与世界一起做同样的平移）。
    default_camera = await solve_photo_camera(
        photo, world_code, user_id=None, auth_token=auth_token)
    camera_source = "photo_vl"
    if not default_camera:
        fallback_camera = built.get("camera")
        if alignment.get("applied") and fallback_camera:
            fallback_camera = _shift_camera_xz(
                fallback_camera, float(alignment["dx"]), float(alignment["dz"]))
        default_camera = fallback_camera
        camera_source = "generated_set_camera" if default_camera else "none"
    new_world = append_anchor_lines(world_code, default_camera)
    return {
        "world_code": new_world,
        "diagnostics": world_diagnostics(
            new_world, model_name=str(model_info["name"] or ""), attempts=attempts,
            stage_count=int(built["stage_count"]), camera_source=camera_source,
            coordinate_alignment=alignment,
        ),
        "model": model_info,
        "attempts": attempts,
        "camera_source": camera_source,
        "stage_count": int(built["stage_count"]),
        "coordinate_alignment": alignment,
    }


def persist_generated_world(location_id: int, new_world: str, *, previous: Any) -> Optional[Dict[str, Any]]:
    """把生成的世界落库并返回最新 location 行（同步 DB 调用，须在 to_thread 中执行）。

    与拆分上提写同一组字段：世界 / 初始副本（生成结果即新基线）/ 门位登记；
    reference_yaw 仅空时由 default 锚点写入（已有值不自动改——桶图以它为
    0 号桶中心）。
    """
    fields: Dict[str, Any] = {
        "three_scene_code": new_world,
        "three_scene_code_initial": new_world,
        "entrances": json.dumps(extract_entrances(new_world), ensure_ascii=False),
    }
    if previous is not None and getattr(previous, "reference_yaw", None) is None:
        default_anchor = extract_anchor_cameras(new_world).get("default")
        if default_anchor:
            yaw = camera_yaw_deg(default_anchor["eye"], default_anchor["target"])
            if yaw is not None:
                fields["reference_yaw"] = float(yaw)
    LocationModel.update(location_id, **fields)
    updated = LocationModel.get_by_id(location_id)
    return updated.to_dict() if updated else None


# ---------- 场景保存后自动生成 3D 空间（「生成完场景」同步出世界） ----------
#
# 触发口径：场景默认图（reference_image）已落库且世界（three_scene_code）仍为空。
# 挂接点覆盖全部「场景生成完」路径：
#   - POST /api/locations（创建场景带图）
#   - PATCH /api/locations/{id}（资产库/剧本保存场景含配图字段）
#   - POST /api/script-writer/submit-to-database（剧本文件提交入库的 Phase A upsert）
# fire-and-forget：保存接口同步返回不等待（非阻塞红线）；生成失败仅记日志，
# 场景编辑器仍可手动生成/覆盖（§4.6 手动端点与自动互斥防双跑）。
_AUTO_GENERATE_WORLD_INFLIGHT = set()
# 批量提交入库可能带几十个场景，全局并发上限避免 VL 生成并发打满供应商
#（配置 LOCATION_WORLD_GEN_AUTO_MAX_CONCURRENT）。惰性绑定运行中的事件循环，
# 单事件循环的服务端进程内使用。
_AUTO_GENERATE_WORLD_SEMAPHORE = asyncio.Semaphore(LOCATION_WORLD_GEN_AUTO_MAX_CONCURRENT)


def _strip_bearer_prefix(token: Optional[str]) -> Optional[str]:
    """剥掉 Bearer 前缀：LLM 客户端会自行拼 Bearer 调内部用量/熔断端点。"""
    text = str(token or "").strip()
    if text.lower().startswith("bearer "):
        return text[7:].strip()
    return text or None


def is_auto_generate_world_inflight(location_id: Any) -> bool:
    """该场景是否正在后台自动生成 3D 空间（手动端点据此防并发双跑）。"""
    try:
        return int(location_id) in _AUTO_GENERATE_WORLD_INFLIGHT
    except (TypeError, ValueError):
        return False


def schedule_auto_generate_world(
    location_id: Any,
    *,
    auth_token: Optional[str],
    resolve_world_default: Callable[[str, str], Optional[Dict[str, Any]]],
) -> Optional[asyncio.Task]:
    """满足条件则后台触发一次场景 3D 空间自动生成，立即返回创建的任务（或 None）。

    调用方在场景行写库成功后同步调用；worker 会重新拉行复核触发条件
    （默认图非空 + 世界为空），因此调用方无需自行预检。`resolve_world_default`
    为「世界默认对话模型」解析函数（内部可能 asyncio.run，只在 worker
    线程里执行）；各调用方传各自的实现，避免 services → api 反向依赖。
    """
    try:
        location_id = int(location_id)
    except (TypeError, ValueError):
        return None
    if location_id <= 0 or location_id in _AUTO_GENERATE_WORLD_INFLIGHT:
        return None
    _AUTO_GENERATE_WORLD_INFLIGHT.add(location_id)
    try:
        task = asyncio.get_running_loop().create_task(
            _auto_generate_world(
                location_id,
                auth_token=auth_token,
                resolve_world_default=resolve_world_default,
            )
        )
    except RuntimeError:
        _AUTO_GENERATE_WORLD_INFLIGHT.discard(location_id)
        logger.warning("场景 %s 自动生成 3D 空间：当前线程没有事件循环，跳过", location_id)
        return None
    return task


async def _auto_generate_world(
    location_id: int,
    *,
    auth_token: Optional[str],
    resolve_world_default: Callable[[str, str], Optional[Dict[str, Any]]],
) -> None:
    try:
        location = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        # 触发条件复核：默认图已落库 + 世界仍为空（已有世界绝不静默替换，
        # 含手动/并发先写的情况——与手动端点 overwrite 语义一致）
        if location is None:
            return
        if not str(getattr(location, "reference_image", None) or "").strip():
            return
        # GLB 唯一权威（§30）：绑定 GLB 环境的场景已有 3D 权威源（网页版
        # 编辑器维护），不再自动生成体块世界
        if env_glb_from_row(location):
            return
        if normalize_three_scene_code(getattr(location, "three_scene_code", None)):
            return

        async with _AUTO_GENERATE_WORLD_SEMAPHORE:
            world_default = await asyncio.wait_for(
                asyncio.to_thread(
                    resolve_world_default,
                    str(getattr(location, "user_id", "") or ""),
                    str(getattr(location, "world_id", "") or ""),
                ),
                timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
            )
            model_hint = build_model_hint({}, world_default)

            generated = await asyncio.wait_for(
                generate_location_world(
                    location,
                    auth_token=_strip_bearer_prefix(auth_token),
                    model_hint=model_hint,
                ),
                timeout=LOCATION_WORLD_GEN_TOTAL_TIMEOUT,
            )

            # 落库前再复核：生成期间世界已出现（手动/并发先到）则放弃落库
            latest = await asyncio.wait_for(
                asyncio.to_thread(LocationModel.get_by_id, location_id),
                timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
            )
            if latest is not None and (
                env_glb_from_row(latest)
                or normalize_three_scene_code(getattr(latest, "three_scene_code", None))
            ):
                logger.info(
                    "场景 %s 世界已在生成期间落库（手动/并发先到/改绑 GLB），"
                    "自动放弃自动生成的落库",
                    location_id,
                )
                return
            await asyncio.wait_for(
                asyncio.to_thread(
                    persist_generated_world,
                    location_id,
                    generated["world_code"],
                    previous=latest,
                ),
                timeout=ASSET_MUTATION_DB_TIMEOUT,
            )
        # 世界漂移重守卫（2026-12-01 故事板8 穿模再现案，spatial_3d_preview_design
        # .md §12.8）：自动生成把世界从「空」变为「非空」——此前按无世界盲排的
        # 已发布分镜站位可能与新体块穿模，落库后对引用本场景的故事板重跑站位
        # 碰撞守卫链（fail-open，不影响生成结果）。函数内 import：api.storyboard
        # 依赖本包，模块顶部导入会成环（与 api/storyboard.py 内既有先例同因）。
        try:
            from api.storyboard import reguard_storyboards_for_location_world
            reguard_stats = await asyncio.to_thread(
                reguard_storyboards_for_location_world, location_id)
            if reguard_stats.get("written"):
                logger.info(
                    "场景 %s 世界自动生成后站位重守卫：%s", location_id, reguard_stats)
        except Exception:
            logger.exception("场景 %s 世界自动生成后站位重守卫失败", location_id)
        logger.info(
            "场景 %s 默认图落库后自动生成 3D 空间完成（%s 个体块，第 %s 次输出）",
            location_id, generated.get("stage_count"), generated.get("attempts"),
        )
    except Exception:
        logger.exception(
            "场景 %s 保存后自动生成 3D 空间失败（不阻塞保存；可在场景编辑器手动生成）",
            location_id,
        )
    finally:
        _AUTO_GENERATE_WORLD_INFLIGHT.discard(location_id)
