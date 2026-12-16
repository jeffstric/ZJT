"""既有分镜 three_scene_code 补建（shot_three_scene_generate）。

背景：效果模式拆分（「生成3D空间」）为每镜产出 three_scene_code（3D 空间代码：
人物站位/走位 + 机位）；个别分镜因拆分漏写而缺失（故事板「缺 3D 代码」徽标
口径 isMissingThreeSceneCode）。补全分镜图前检测各分镜 3D 场景覆盖：缺失镜
先补建 3D 场景，再生成图片；全部已覆盖则直接生成，不再做 3D 构图参考图重拍
与场景朝向参考图预热（与拆分「生成3D空间」重复的冗余前置）。

生成契约复用效果模式拆分同一套，不另立规则：
- 代码要求：THREE_SCENE_CODE_REQUIREMENTS（llm/script_parser.py，单一真源）；
- 回复提取：extract_three_scene_code_reply / normalize_three_scene_code
  （three_code.py，拆分解析共用）；
- 校验：audit_three_scene_code（序列首镜/机位/场景构建硬校验）；
- 取景/碰撞守卫：repair_code_sequence（three_framing.py，与拆分/转换同链）；
- 链式上下文：场景权威布景世界（location.three_scene_code）+ 上一镜代码，
  与拆分「上一镜 three_scene_code」注入同口径。

模型解析优先级与 StoryboardAgentCliService._resolve_split_model_context 一致：
显式入参 > 故事板 config_json.selectedScriptSplitLlmModel > 服务端默认拆分模型。
"""
from services.storyboard_spatial.exceptions import ShotThreeSceneGenerateError
import asyncio
import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from config.constant import StoryboardAgentCommandConstants
from config.three_scene_constants import ShotThreeSceneGenerateConstants as _GEN
from llm.llm_client_factory import coerce_model_id_or_none, get_llm_client
from .split_prompts import THREE_SCENE_CODE_REQUIREMENTS
from model.character import CharacterModel
from model.location import LocationModel
from model.storyboard import StoryboardModel
from model.storyboard_dialogue import StoryboardDialogueModel
from model.storyboard_scene import StoryboardSceneModel

from services.storyboard_spatial.three_code import (
    audit_three_scene_code,
    extract_three_scene_code_reply,
    is_sequence_start_code,
    normalize_three_scene_code,
    parse_stage_blocks,
    unify_code_newlines,
)
from services.storyboard_spatial.three_framing import (
    aspect_from_ratio,
)
from .three_framing_repair import (
    portrait_coframe_hint,
    repair_code_sequence,
    repair_framing_sequence,
)
from .three_slot_anchor import repair_slot_anchor_sequence


logger = logging.getLogger(__name__)


def _prompt_dict(scene: Any) -> Dict[str, Any]:
    raw = scene.get("prompt_json") if isinstance(scene, dict) else getattr(scene, "prompt_json", None)
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return dict(parsed) if isinstance(parsed, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


def _code_of(scene: Any) -> str:
    return str(_prompt_dict(scene).get("three_scene_code") or "").strip()


def _location_id_of(scene: Any) -> Optional[int]:
    location = _prompt_dict(scene).get("location")
    if not isinstance(location, dict):
        return None
    try:
        value = location.get("id")
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _sort_key(scene: Any) -> Tuple[float, int]:
    try:
        sort_order = float(scene.get("sort_order") or 0) if isinstance(scene, dict) else float(getattr(scene, "sort_order", 0) or 0)
    except (TypeError, ValueError):
        sort_order = 0.0
    try:
        scene_id = int(scene.get("id") or 0) if isinstance(scene, dict) else int(getattr(scene, "id", 0) or 0)
    except (TypeError, ValueError):
        scene_id = 0
    return (sort_order, scene_id)


def storyboard_three_enabled(scenes: List[Any]) -> bool:
    """故事板是否 3D 故事板（任一分镜带 three_scene_code，即拆分时开了「生成3D空间」）。

    与前端 isMissingThreeSceneCode 的「另有分镜带代码」口径同源：全板都无代码
    的故事板（旧 JSON 方案存量 / 关闭 3D 导演台拆分）不属于缺失，不补建。
    """
    return any(_code_of(scene) for scene in scenes or [])


def scene_missing_three_code(scene: Any) -> bool:
    """分镜是否缺 three_scene_code（在 3D 故事板前提下由调用方判定补建）。"""
    return not _code_of(scene)


def _location_world_code(location_id: Optional[int]) -> str:
    if not location_id:
        return ""
    try:
        row = LocationModel.get_by_id(int(location_id))
    except Exception:
        return ""
    return normalize_three_scene_code(getattr(row, "three_scene_code", None) or "")


def _segment_chain_codes(ordered_scenes: List[Any], index: int, world_code: str) -> Tuple[List[str], str]:
    """本镜所在 location 段的链式代码（段首→前一镜），供守卫 seed 与 LLM 上下文。

    与前端重放「world ⊕ 段内增量链」同口径：从本镜往前收集同 location 段的
    代码（跨 location 即段首停止；遇显式 startScene 旧口径段首并入后停止）。
    返回 (seed_codes, previous_code)：seed_codes = [world] + 段内链（世界在前）；
    previous_code = 段内最近一条代码（无则空串）。
    """
    target_location_id = _location_id_of(ordered_scenes[index])
    chain: List[str] = []
    for j in range(index - 1, -1, -1):
        scene = ordered_scenes[j]
        code = _code_of(scene)
        if not code:
            # 缺代码的镜（同样待补）不参与链，继续往前找可继承的代码
            continue
        loc_id = _location_id_of(scene)
        if target_location_id and loc_id and loc_id != target_location_id:
            break
        chain.append(code)
        if is_sequence_start_code(code):
            break
    chain.reverse()
    seeds: List[str] = []
    if world_code:
        seeds.append(world_code)
    seeds.extend(chain)
    return seeds, (chain[-1] if chain else "")


# 公开别名（异步 3D 任务 worker 复用同一链口径构建派生事实上下文）
segment_chain_codes = _segment_chain_codes


_BRACKET_NAME_RE = re.compile(r"【【([^】]+)】】")


def _scene_text(prompt: Dict[str, Any]) -> str:
    return " ".join(
        str(prompt.get(key) or "")
        for key in ("opening_frame_description", "scene_detail", "scene_desc")
    )


def _in_frame_names_from_prompt(prompt: Dict[str, Any]) -> List[str]:
    """必须入画角色：character_desc（顿号分隔）+ 描述里的【【名】】标记。"""
    names: List[str] = []
    for part in re.split(r"[、,，/]", str(prompt.get("character_desc") or "")):
        name = part.strip()
        if name and name not in names:
            names.append(name)
    for match in _BRACKET_NAME_RE.finditer(_scene_text(prompt)):
        name = match.group(1).strip()
        if name and name not in names:
            names.append(name)
    return names


def _dialogue_lines(scene_id: int) -> List[str]:
    """本镜对白（角色名：台词），帮助 LLM 理解谁在说话/站位；失败静默为空。"""
    try:
        rows = StoryboardDialogueModel.list_by_scene(int(scene_id)) or []
    except Exception:
        return []
    lines: List[str] = []
    name_cache: Dict[Any, str] = {}
    for row in rows[: _GEN.DIALOGUE_MAX_LINES]:
        if not isinstance(row, dict):
            continue
        text = str(row.get("text") or "").strip()
        if not text:
            continue
        character_id = row.get("character_id")
        name = ""
        if character_id not in name_cache:
            try:
                character = CharacterModel.get_by_id(int(character_id)) if character_id else None
                name_cache[character_id] = str(getattr(character, "name", "") or "").strip() if character else ""
            except Exception:
                name_cache[character_id] = ""
        name = name_cache.get(character_id) or "角色"
        lines.append(f"{name}：{text}")
    return lines


# ----------------------------- 提示词组装 -----------------------------

def _storyboard_config(storyboard: Any) -> Dict[str, Any]:
    raw = storyboard.get("config_json") if isinstance(storyboard, dict) else getattr(storyboard, "config_json", None)
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return dict(parsed) if isinstance(parsed, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


def _resolve_model_context(
    storyboard: Any,
    model: Optional[Any] = None,
    model_id: Optional[int] = None,
    vendor_id: Optional[int] = None,
) -> Tuple[str, Optional[int], Optional[int]]:
    """解析补建 LLM 模型三元组 (model, model_id, vendor_id)。

    优先级：显式入参 > 故事板 config_json.selectedScriptSplitLlmModel > 服务端
    默认拆分模型。selectedScriptSplitLlmModel 可能存成 dict 或字符串，统一解包。
    """
    explicit_model = ""
    if isinstance(model, dict):
        explicit_model = str(model.get("model") or model.get("name") or "").strip()
        if model_id in (None, ""):
            model_id = model.get("model_id") or model.get("id")
        if vendor_id in (None, ""):
            vendor_id = model.get("vendor_id") or model.get("vendorId")
    elif model not in (None, ""):
        explicit_model = str(model).strip()

    if not explicit_model:
        selected = _storyboard_config(storyboard).get("selectedScriptSplitLlmModel")
        if isinstance(selected, dict):
            explicit_model = str(selected.get("model") or selected.get("name") or "").strip()
            if model_id in (None, ""):
                model_id = selected.get("model_id") or selected.get("id")
            if vendor_id in (None, ""):
                vendor_id = selected.get("vendor_id") or selected.get("vendorId")
        else:
            explicit_model = str(selected or "").strip()

    if not explicit_model:
        explicit_model = StoryboardAgentCommandConstants.DEFAULT_SCRIPT_SPLIT_MODEL
    return (
        explicit_model,
        coerce_model_id_or_none(model_id),
        int(vendor_id) if vendor_id not in (None, "") else None,
    )


def _build_system_prompt() -> str:
    return (
        "你是影视分镜的 3D 空间编排师。现在不做剧本拆分，只为一个已有分镜补写它的 "
        "three_scene_code（3D 空间代码：人物站位/走位 + 机位）。这个分镜在效果模式"
        "拆分时漏写了 3D 代码；请根据它已有的画面信息、所属场景的布景世界与上一镜"
        "代码，补出与整段空间链一致的代码。\n"
        + THREE_SCENE_CODE_REQUIREMENTS
        + "\n输出契约：只输出一个 JSON 对象 {\"three_scene_code\": \"<代码字符串，换行用 \\n 转义>\"}。"
        "不要 markdown 代码块，不要任何解释文字。"
    )


def _build_user_prompt(
    *,
    location_name: str,
    world_code: str,
    previous_code: str,
    perspective: str,
    camera_text: str,
    scene_desc: str,
    character_desc: str,
    dialogue_lines: List[str],
    ratio: str,
    aspect: Optional[float],
    spatial_prompt: str = "",
    props_line: str = "",
    prompt_suffix: str = "",
) -> str:
    parts: List[str] = [f"【分镜所属场景】{location_name or '未命名场景'}"]
    if world_code:
        parts.append(
            "【场景权威 3D 布景世界】本镜在此世界基础上只写增量调整"
            "（moveActor/moveProp/新入场 makeActor/新道具 makeProp）与 setCamera；"
            "禁止 startScene、禁止重摆布景（墙/门/窗/固定陈设以世界为准）：\n```js\n"
            + world_code + "\n```"
        )
    if previous_code:
        parts.append(
            "【上一镜 three_scene_code】本镜若与它同场景连续，必须基于它增量调整，"
            "禁止重建场景；剧情硬切换场景才 startScene 重建：\n```js\n"
            + previous_code + "\n```"
        )
    if not world_code and not previous_code:
        parts.append(
            "本镜所属场景暂无布景世界、上一镜也无代码可继承：按「空间序列首镜」自建——"
            "startScene('场景名') + makeStage 布景 + makeActor 站位 + setCamera。"
        )
    info = ["【本镜画面信息】"]
    if spatial_prompt:
        # 空间提示词模式（storyboard_spatial_prompt_plan.md P2）：spatial_prompt
        # 是机位/人物空间/背景的唯一意图来源；叙事字段不进生成 prompt——避免
        # 叙事里的空间词再次污染 3D（事故根因链第 1 环）。
        info.append(f"空间意图声明（机位/人物空间/背景以此为准）：{spatial_prompt}")
    elif scene_desc:
        info.append(f"画面描述：{scene_desc}")
    if perspective:
        info.append(f"景别：{perspective}")
    if camera_text:
        info.append(f"镜头倾向：{camera_text}")
    if character_desc:
        info.append(f"在场角色：{character_desc}")
    if props_line:
        info.append(f"在场道具：{props_line}")
    if dialogue_lines:
        info.append("对白：\n" + "\n".join(dialogue_lines))
    if ratio:
        info.append(f"画幅：{ratio}")
    parts.append("\n".join(info))
    coframe = portrait_coframe_hint(aspect, ratio) if aspect else ""
    if coframe:
        parts.append(coframe)
    if prompt_suffix:
        parts.append(prompt_suffix)
    parts.append("请输出本镜的 three_scene_code JSON。")
    return "\n\n".join(parts)


# ----------------------------- LLM 调用与校验 -----------------------------

def _call_llm(model_ctx: Tuple[str, Optional[int], Optional[int]], system_prompt: str, user_prompt: str, auth_token: Optional[str]) -> str:
    """同步调用 LLM（由 asyncio.to_thread 包住，避免阻塞事件循环）。"""
    model, model_id, vendor_id = model_ctx
    client = get_llm_client(model, vendor_id=vendor_id)
    response = client.call_api(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=_GEN.TEMPERATURE,
        max_tokens=_GEN.MAX_OUTPUT_TOKENS,
        auth_token=auth_token,
        vendor_id=vendor_id,
        model_id=model_id,
        request_timeout=_GEN.LLM_TIMEOUT_SECONDS,
    )
    choices = getattr(response, "choices", None) or []
    if not choices:
        return ""
    return getattr(choices[0].message, "content", "") or ""


def _validate_code(code: str, *, is_first_shot: bool, previous_code: str) -> List[str]:
    """audit error 级问题转重试反馈文案；无 error 返回空表。"""
    errors: List[str] = []
    for issue in audit_three_scene_code(code, is_first_shot=is_first_shot, previous_code=previous_code or None):
        if str(issue.get("severity") or "") == "error":
            errors.append(str(issue.get("message") or issue.get("code") or "代码校验失败"))
    return errors


async def _generate_code(
    *,
    model_ctx: Tuple[str, Optional[int], Optional[int]],
    system_prompt: str,
    user_prompt: str,
    is_first_shot: bool,
    previous_code: str,
    auth_token: Optional[str],
    scene_id: int,
) -> str:
    """带重试的生成：输出无效（空/audit error）时带原因重试，达上限抛错。"""
    feedback: Optional[List[str]] = None
    attempts = 0
    while attempts < _GEN.MAX_ATTEMPTS:
        attempts += 1
        prompt = user_prompt
        if feedback:
            prompt += "\n\n上一次的输出不能用，原因：\n" + "；".join(feedback) + "\n请严格按输出契约重新输出。"
        try:
            content = await asyncio.wait_for(
                asyncio.to_thread(_call_llm, model_ctx, system_prompt, prompt, auth_token),
                timeout=_GEN.LLM_TIMEOUT_SECONDS + 15,
            )
        except Exception as exc:
            feedback = [f"模型调用失败：{exc}"]
            logger.warning("[three-supplement] scene=%s 第 %s 次调用失败: %s", scene_id, attempts, exc)
            continue
        code = unify_code_newlines(extract_three_scene_code_reply(content))
        if not code:
            feedback = ["输出为空或不是有效 JSON（需要 {\"three_scene_code\": \"...\"}）"]
            logger.warning("[three-supplement] scene=%s 第 %s 次输出为空", scene_id, attempts)
            continue
        errors = _validate_code(code, is_first_shot=is_first_shot, previous_code=previous_code)
        if errors:
            feedback = errors
            logger.warning("[three-supplement] scene=%s 第 %s 次输出无效: %s", scene_id, attempts, "；".join(errors))
            continue
        return code
    raise ShotThreeSceneGenerateError(
        "模型输出不构成有效的 3D 空间代码：" + "；".join(feedback or []),
        code="invalid_output",
        status_code=502,
    )


# ----------------------------- 主入口 -----------------------------

async def supplement_scene_three_scene(
    scene_id: int,
    *,
    auth_token: Optional[str] = None,
    user_id: Optional[int] = None,
    model: Optional[Any] = None,
    model_id: Optional[int] = None,
    vendor_id: Optional[int] = None,
    force: bool = False,
    write_back: bool = True,
    spatial_prompt: str = "",
    prompt_suffix: str = "",
) -> Dict[str, Any]:
    """为单个既有分镜补建/重新生成 three_scene_code（同步 DB 在 to_thread 中执行）。

    返回 {'scene_id', 'three_scene_code', 'prompt_json', 'reused', 'diagnostics'}；
    分镜已有代码时幂等返回 reused=True（force=True 时跳过幂等直接重新生成，
    供「重新生成 3D 场景」按钮用——新代码同时刷新 three_scene_code_initial
    「返回初始」副本：重新生成是换基准，不是改动）。失败抛
    ShotThreeSceneGenerateError。

    异步 3D 任务（services/spatial_3d_task_service.py）复用本函数：
    - write_back=False：只生成不落库（写回由 worker 做存在性/update_at 校验
      后的守卫 patch，避免整列覆盖与打到已变分镜）；
    - spatial_prompt：空间提示词模式的唯一空间意图输入（不再读 scene_desc
      等叙事字段，防叙事空间词污染 3D）；
    - prompt_suffix：3D-vs-意图审核不一致条目的重生成反馈（追加在 user
      prompt 尾部）。
    """
    scene = await asyncio.to_thread(StoryboardSceneModel.get_by_id, int(scene_id))
    if scene is None:
        raise ShotThreeSceneGenerateError("分镜不存在", code="no_scene", status_code=404)
    prompt = _prompt_dict(scene)
    existing = str(prompt.get("three_scene_code") or "").strip()
    if existing and not force:
        return {
            "scene_id": int(scene_id),
            "three_scene_code": existing,
            "prompt_json": prompt,
            "reused": True,
            "diagnostics": [],
        }

    storyboard_id = int(getattr(scene, "storyboard_id", 0) or (scene.get("storyboard_id") if isinstance(scene, dict) else 0) or 0)
    storyboard = await asyncio.to_thread(StoryboardModel.get_by_id, storyboard_id) if storyboard_id else None
    if storyboard is None:
        raise ShotThreeSceneGenerateError("故事板不存在", code="no_storyboard", status_code=404)

    ordered = await asyncio.to_thread(StoryboardSceneModel.list_by_storyboard, storyboard_id)
    ordered = sorted(ordered or [], key=_sort_key)
    if not storyboard_three_enabled(ordered):
        raise ShotThreeSceneGenerateError(
            "本故事板未开启 3D 空间（拆分时的「生成3D空间」），无需补建",
            code="three_not_enabled",
            status_code=409,
        )
    index = next((i for i, row in enumerate(ordered) if int(row.get("id") or 0) == int(scene_id)), -1)
    if index < 0:
        raise ShotThreeSceneGenerateError("分镜不在故事板中", code="no_scene", status_code=404)

    location_id = _location_id_of(ordered[index])
    world_code = await asyncio.to_thread(_location_world_code, location_id)
    seed_codes, previous_code = _segment_chain_codes(ordered, index, world_code)
    is_first_shot = not world_code and not previous_code

    location_name = ""
    location = _prompt_dict(ordered[index]).get("location")
    if isinstance(location, dict):
        location_name = str(location.get("name") or "").strip()

    ratio = str(getattr(storyboard, "workflow_ratio", "") or "").strip()
    aspect = None
    if ratio:
        try:
            aspect = aspect_from_ratio(ratio)
        except Exception:
            aspect = None

    model_ctx = _resolve_model_context(storyboard, model=model, model_id=model_id, vendor_id=vendor_id)
    system_prompt = _build_system_prompt()
    # 在场道具（props 真源是 prompt_json.props / props_present）：帮助 LLM 把
    # 手持/桌面道具写进代码（id 与名称对应）。spatial_prompt 模式下角色表用
    # character_desc（纯名字），叙事字段（scene_desc）不进 prompt。
    props_line = "、".join(
        str(item.get("name") or "").strip()
        for item in (prompt.get("props") or [])
        if isinstance(item, dict) and str(item.get("name") or "").strip()
    )[: _GEN.DESC_MAX_CHARS]
    user_prompt = _build_user_prompt(
        location_name=location_name,
        world_code=world_code,
        previous_code=previous_code,
        perspective=str(prompt.get("perspective") or "").strip(),
        camera_text=" ".join(
            part for part in [
                str(prompt.get("camera_angle") or "").strip(),
                str(prompt.get("camera_movement") or "").strip(),
            ] if part
        ),
        scene_desc=str(prompt.get("scene_desc") or "")[: _GEN.DESC_MAX_CHARS],
        character_desc=str(prompt.get("character_desc") or "")[: _GEN.DESC_MAX_CHARS],
        dialogue_lines=await asyncio.to_thread(_dialogue_lines, int(scene_id)),
        ratio=ratio,
        aspect=aspect,
        # 空间提示词模式：入参未带时回退分镜自身的 spatial_prompt（「重新生成
        # 3D 场景」按钮即走此路径）；两者皆空才退回叙事字段（旧数据兼容）。
        spatial_prompt=(
            str(spatial_prompt or "").strip()
            or str(prompt.get("spatial_prompt") or "").strip()
        )[: _GEN.DESC_MAX_CHARS],
        props_line=props_line,
        prompt_suffix=str(prompt_suffix or "").strip(),
    )

    code = await _generate_code(
        model_ctx=model_ctx,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        is_first_shot=is_first_shot,
        previous_code=previous_code,
        auth_token=auth_token,
        scene_id=int(scene_id),
    )

    # 取景/碰撞守卫（与拆分/转换同链）：seed = 世界 + 段内链，fail-open。
    diagnostics: List[Dict[str, Any]] = []
    try:
        stage_blocks = parse_stage_blocks(world_code) if world_code else ()
        repaired = repair_code_sequence(
            [{"code": code, "shot_ref": str(scene_id)}],
            seed_codes=seed_codes,
            stage_blocks=stage_blocks,
        )
        if repaired:
            code = repaired[0].get("code") or code
            diagnostics = list(repaired[0].get("diagnostics") or [])
    except Exception as exc:
        logger.warning("[three-supplement] scene=%s 守卫链异常（保留原代码）: %s", scene_id, exc)

    # 景别 + 站坐连续性守卫（与拆分同链）：补建/重新生成此前只跑碰撞，
    # setCamera 的 target 高度无人校正；前镜坐姿被继承、本镜描述明确站立
    # 时还会把错误的低焦点当成合理构图（2026-12-03 故事板3 分镜4/5）。
    try:
        framed = repair_framing_sequence(
            [{
                "code": code,
                "shot_type": str(prompt.get("perspective") or ""),
                "in_frame_names": _in_frame_names_from_prompt(prompt),
                "scene_text": _scene_text(prompt),
                "shot_ref": str(scene_id),
            }],
            aspect=aspect if aspect else 16 / 9,
            seed_codes=seed_codes,
        )
        if framed:
            code = framed[0].get("code") or code
            diagnostics.extend(list(framed[0].get("diagnostics") or []))
    except Exception as exc:
        logger.warning("[three-supplement] scene=%s 景别守卫异常（保留碰撞修复结果）: %s",
                       scene_id, exc)

    # 站位-槽位锚定（与拆分守卫链同口径）：补建代码同样可能把指派到装置
    # 槽位的角色写飞、抓起布景固定件（真机 2026-12-01 故事板8 分镜15/16）。
    try:
        anchored = repair_slot_anchor_sequence(
            [{
                "code": code,
                "spatial_layout": prompt.get("spatial_layout"),
                "shot_ref": str(scene_id),
            }],
            world_code=world_code,
            seed_codes=seed_codes,
            spatial_world=prompt.get("spatial_world"),
        )
        if anchored and anchored[0].get("changed"):
            code = anchored[0].get("code") or code
            diagnostics.extend(list(anchored[0].get("diagnostics") or []))
            logger.info(
                "[three-supplement] scene=%s 站位-槽位锚定守卫改写代码",
                scene_id,
            )
    except Exception as exc:
        logger.warning("[three-supplement] scene=%s 槽位锚定守卫异常（保留原代码）: %s", scene_id, exc)

    # 落库只原子 patch 两个 3D 键：整列写回旧 prompt dict 会覆盖读取后并发的
    # 底图/用户编辑等修改（lost update）。patch 后重读最新 scene 用于返回值/日志，
    # 不再基于重读结果回写。write_back=False（异步 3D 任务）只返回生成结果，
    # 落库由 worker 做存在性/update_at 校验后的守卫 patch。
    if write_back:
        await asyncio.to_thread(
            StoryboardSceneModel.patch_prompt_json,
            int(scene_id),
            {"three_scene_code": code, "three_scene_code_initial": code},
            last_modified_user_id=user_id,
        )
        latest_scene = await asyncio.to_thread(StoryboardSceneModel.get_by_id, int(scene_id))
        latest_prompt = (
            _prompt_dict(latest_scene) if latest_scene is not None
            else {**prompt, "three_scene_code": code, "three_scene_code_initial": code}
        )
    else:
        latest_prompt = {**prompt, "three_scene_code": code, "three_scene_code_initial": code}
    logger.info(
        "[three-supplement] scene=%s %s 3D 代码成功（%d 字符，world=%s prev=%s）",
        scene_id, "重新生成" if force and existing else "补建",
        len(code), bool(world_code), bool(previous_code),
    )
    return {
        "scene_id": int(scene_id),
        "three_scene_code": code,
        "prompt_json": latest_prompt,
        "reused": False,
        "regenerated": bool(force and existing),
        "diagnostics": diagnostics,
    }
