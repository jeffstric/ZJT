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
  与拆分「上一镜 three_scene_code」注入同口径；场景绑定现成 3D 环境
  （location.glb_url）时 GLB 优先——世界不进链，首镜写 startScene +
  loadEnv 替代 makeStage 布景（spatial_3d_preview_design.md §29）。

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

from services.storyboard_spatial.env_glbs import (
    env_glb_from_row,
    format_spatial_meta_prompt,
    room_bounds_from_spatial_meta,
)
from services.storyboard_spatial.glb_object_anchor import (
    anchor_objects_from_spatial_meta,
    build_glb_anchor_clause,
    snap_code_actor_anchors,
)
from services.storyboard_spatial.three_code import (
    audit_three_scene_code,
    clamp_three_scene_code_positions,
    ensure_glb_load_env,
    extract_three_scene_code_reply,
    is_sequence_start_code,
    normalize_three_scene_code,
    parse_stage_blocks,
    refresh_load_env_urls,
    unify_code_newlines,
    world_bounds,
)
from services.storyboard_spatial.three_framing import (
    aspect_from_ratio,
)
from .actor_name_reconcile import extract_actor_names, reconcile_actor_names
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


def _location_env_glb(location_id: Optional[int]) -> str:
    """本镜所属场景绑定的现成 3D 环境 GLB 地址（location.glb_url，归一后）。

    未绑定/非法/查询失败返回 ""（fail-open，行为与无 GLB 时代一致）。
    """
    if not location_id:
        return ""
    try:
        row = LocationModel.get_by_id(int(location_id))
    except Exception:
        return ""
    return env_glb_from_row(row)


def _location_spatial_meta(location_id: Optional[int]) -> str:
    """本镜所属场景的世界坐标空间元数据 prompt 文本（location.spatial_json，Image #81）。

    编辑器保存落库的房间/家具世界布局；未落库/脏/查询失败返回 ""
    （fail-open，与无元数据时代行为一致）。
    """
    if not location_id:
        return ""
    try:
        row = LocationModel.get_by_id(int(location_id))
    except Exception:
        return ""
    return format_spatial_meta_prompt(getattr(row, "spatial_json", None))


def _location_room_bounds(location_id: Optional[int]) -> Optional[Dict[str, float]]:
    """本镜所属场景的房间 XZ 包围盒（spatial_json.room，原点=地板中心）。

    越界钳制守卫用；无 room/未落库/查询失败返回 None（fail-open，钳制跳过）。
    """
    if not location_id:
        return None
    try:
        row = LocationModel.get_by_id(int(location_id))
    except Exception:
        return None
    return room_bounds_from_spatial_meta(getattr(row, "spatial_json", None))


def _location_anchor_objects(location_id: Optional[int]) -> List[Dict[str, Any]]:
    """本镜所属场景（须绑定 GLB）的空间元数据物体清单，参照物锚定守卫用。

    体块世界的固定件锚定走 repair_slot_anchor_sequence（世界代码为真源），这里
    只收 GLB 场景——固定件只存在于 spatial_json。未绑定 / 无物体 / 未落库 /
    查询失败返回 []（fail-open）。
    """
    if not location_id:
        return []
    try:
        row = LocationModel.get_by_id(int(location_id))
    except Exception:
        return []
    if not env_glb_from_row(row):
        return []
    return anchor_objects_from_spatial_meta(getattr(row, "spatial_json", None))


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


def _actor_roster_names(prompt: Dict[str, Any], storyboard: Any) -> List[str]:
    """人偶名对齐的名单：本镜在场角色（character_desc + 【【名】】）∪ 世界角色卡全名。

    角色卡全名单独并入：本镜 character_desc 可能只列部分角色（真机 2026-12-18
    故事板 8 分镜 4 只列 2 人、链上却继承 5 人），称呼映射要对着全名单才完整。
    """
    names: List[str] = list(_in_frame_names_from_prompt(prompt))
    world_id = getattr(storyboard, "world_id", None)
    if world_id is None and isinstance(storyboard, dict):
        world_id = storyboard.get("world_id")
    if world_id not in (None, ""):
        try:
            names.extend(CharacterModel.list_names_by_world(int(world_id)))
        except Exception:
            pass
    unique: List[str] = []
    for name in names:
        item = str(name or "").strip()
        if item and item not in unique:
            unique.append(item)
    return unique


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
    env_glb: str = "",
    spatial_meta: str = "",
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
    if env_glb:
        # 现成 3D 环境（GLB）小节：放在世界/上一镜之后——GLB 优先级最高，
        # 后声明的小节覆盖先前行文（与拆分侧 _build_env_glb_prompt 同口径）。
        # 调用方在 env_glb 非空时已把 world_code 置空，两节不会同时出现。
        if previous_code:
            parts.append(
                "【场景现成 3D 环境（GLB，优先级最高）】本场景已绑定现成 3D 房间环境"
                "（GLB 模型：墙/地板/门窗/固定家具已内置，Y-up、米制、原点在地板中心）："
                f"`{env_glb}`。本镜与上一镜同场景连续，不是序列首镜："
                "**不写 startScene、不写 loadEnv**，只写增量（moveActor/moveProp/"
                "新入场 makeActor/新道具 makeProp）与 setCamera——环境由系统在序列"
                "首镜加载后自动保留，禁止用 makeStage 重建房间。"
            )
        else:
            parts.append(
                "【场景现成 3D 环境（GLB，优先级最高）】本场景已绑定现成 3D 房间环境"
                "（GLB 模型：墙/地板/门窗/固定家具已内置，Y-up、米制、原点在地板中心）："
                f"`{env_glb}`。本镜是该场景空间序列的首镜：以 startScene('场景名') 开头，"
                "紧接着写 loadEnv('上面的URL')，再用 makeActor 给出全部在场角色站位、"
                "手持道具 makeProp（带 hold），最后 setCamera。"
                "**禁止写任何 makeStage、addGround、固定 makeProp（fixture_）布景行**"
                "——房间以 GLB 环境为准，再写体块会在 GLB 房间里双重渲染出体块房。"
                "角色站位与机位必须落在环境的真实房间范围内（原点=地板中心、地面 y=0），"
                "入场动线经过环境的真实门位。"
            )
    elif not world_code and not previous_code:
        parts.append(
            "本镜所属场景暂无布景世界、上一镜也无代码可继承：按「空间序列首镜」自建——"
            "startScene('场景名') + makeStage 布景 + makeActor 站位 + setCamera。"
        )
    if spatial_meta:
        # 世界坐标空间元数据（编辑器保存落库，Image #81）：房间/家具真实布局，
        # 站位/机位按它落点，不再按参考图常识猜（人物站位混乱根因）
        parts.append(
            "【场景世界坐标空间元数据（Y-up 米制、原点=地板中心）】本场景房间的"
            "真实世界布局（编辑器保存落库）：角色站位、入场动线与机位必须按它落点，"
            "避开家具占位、落在房间范围内：\n" + spatial_meta
        )
        # 参照物锚定条款（glb_object_anchor）：要求模型点名站位参照物，服务端校验/吸附
        parts.append(build_glb_anchor_clause())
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
    # 现成 3D 环境（GLB）优先：场景绑定 glb_url 时体块世界不进链——注入世界
    # 会诱导 LLM 在 GLB 房间里再摆体块布景；预览侧同样不叠加该场景世界
    # （api/storyboard._build_location_segment_map 同口径）。
    env_glb = await asyncio.to_thread(_location_env_glb, location_id)
    world_code = "" if env_glb else await asyncio.to_thread(_location_world_code, location_id)
    spatial_meta = await asyncio.to_thread(_location_spatial_meta, location_id)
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
        env_glb=env_glb,
        spatial_meta=spatial_meta,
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

    # 人偶名对齐角色卡全名（确定性、2026-12-18 故事板 8 真机案）：LLM 常按
    # 对白称呼写 makeActor 名字（辉哥/莲姐…），与角色卡/character_desc 全名
    # 对不上号；按包含/称谓剥核规则映射到名单全名，不唯一 fail-open 保留原名。
    # 放守卫链之前：守卫重放与诊断都用对齐后的名字。
    # 链上已建立的人偶名不改：人偶身份是整条重放链共用的，上游各镜已按称呼
    # makeActor 出来的人偶，只改本镜会让沙箱对改名后的 moveActor 隐式新建，
    # 同一个人变成两个（上游代码 = seed_codes：世界 + 段首→上一镜）。
    diagnostics: List[Dict[str, Any]] = []
    try:
        roster = await asyncio.to_thread(_actor_roster_names, prompt, storyboard)
        established_names = extract_actor_names("\n".join(seed_codes))
        code, name_map = reconcile_actor_names(
            code, roster, established_names=established_names)
        if name_map:
            diagnostics.append({
                "code": "actor_name_reconciled",
                "severity": "info",
                "message": "人偶名已对齐角色卡全名："
                + "、".join(f"{old}→{canon}" for old, canon in name_map.items()),
                "shot_ref": str(scene_id),
            })
    except Exception as exc:
        logger.warning("[three-supplement] scene=%s 人偶名对齐异常（保留原代码）: %s", scene_id, exc)
    # GLB 场景参照物锚定（与发布终检同口径，glb_object_anchor）：模型在角色调用
    # options 里点名站位参照物（near），站位离它过远则吸附到物体旁。先于全部
    # 守卫——人先挪到位，碰撞/取景/槽位锚定再在最终站位上收敛。
    try:
        anchor_objects = await asyncio.to_thread(_location_anchor_objects, location_id)
        if anchor_objects:
            anchor_stats: Dict[str, int] = {}
            code, anchor_diags = snap_code_actor_anchors(
                code, anchor_objects,
                room=await asyncio.to_thread(_location_room_bounds, location_id),
                stats=anchor_stats,
            )
            logger.info(
                "[three-supplement] scene=%s 参照物锚定：角色调用 %d、点名 near %d",
                scene_id, anchor_stats.get("calls", 0), anchor_stats.get("declared", 0),
            )
            if anchor_diags:
                diagnostics.extend(dict(diag, shot_ref=str(scene_id)) for diag in anchor_diags)
                logger.info(
                    "[three-supplement] scene=%s 参照物锚定守卫：%s",
                    scene_id, [diag["code"] for diag in anchor_diags],
                )
    except Exception as exc:
        logger.warning("[three-supplement] scene=%s 参照物锚定守卫异常（保留原代码）: %s", scene_id, exc)
    try:
        stage_blocks = parse_stage_blocks(world_code) if world_code else ()
        repaired = repair_code_sequence(
            [{"code": code, "shot_ref": str(scene_id)}],
            seed_codes=seed_codes,
            stage_blocks=stage_blocks,
        )
        if repaired:
            code = repaired[0].get("code") or code
            # 追加而非覆盖：前面人偶名对齐 / 参照物锚定已挂的诊断不能被冲掉
            diagnostics.extend(repaired[0].get("diagnostics") or [])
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

    # 越界钳制（确定性兜底，2026-12-17 故事板3 分镜3「人物跑到场景外」防复发）：
    # 守卫链收敛后把角色/道具 XZ 站位钳进房间包围盒——GLB 场景=spatial_json.room
    # 矩形（原点=地板中心），体块场景=world_bounds(world_code)；包围盒拿不到
    # fail-open。放最后：避家具/取景/槽位锚定改写在前，钳制只把越界站位拉回，
    # 不会再被后续守卫覆盖；诊断随守卫诊断返回调用方。
    try:
        clamp_bounds = await asyncio.to_thread(_location_room_bounds, location_id)
        if clamp_bounds is None and world_code:
            clamp_bounds = world_bounds(world_code)
        if clamp_bounds:
            code, clamp_diags = clamp_three_scene_code_positions(code, clamp_bounds)
            if clamp_diags:
                diagnostics.extend(clamp_diags)
                logger.info(
                    "[three-supplement] scene=%s 越界钳制守卫改写 %d 处站位",
                    scene_id, len(clamp_diags),
                )
    except Exception as exc:
        logger.warning("[three-supplement] scene=%s 越界钳制守卫异常（保留原代码）: %s", scene_id, exc)

    # GLB 环境 loadEnv 确定性注入（2026-12-17 画布导演台「再次打开没有场景
    # 建模」防复发）：GLB 场景序列首镜的提示词要求 startScene + loadEnv，LLM
    # 漏写 loadEnv 时故事板预览/导演台重放都拿不到房间环境（environment=null）
    # ——按绑定的 glb_url 确定性补齐（放守卫链最后：守卫改写不动 loadEnv 行）。
    # 续镜（is_first_shot=False）不注入：环境由段首 loadEnv 重放继承，重复
    # 注入会在 GLB 房间内双重加载。
    # 烤死 URL 对齐（2026-12-18 故事板8 分镜2 椅子不更新防复发）：LLM 可能把
    # 上一镜代码里的旧 loadEnv URL 抄进新代码；GLB 唯一权威（§30）——落库前
    # 确定性把 URL 实参对齐到场景当前绑定 glb_url。
    if env_glb and "loadEnv(" in code:
        refreshed = refresh_load_env_urls(code, env_glb)
        if refreshed != code:
            code = refreshed
            diagnostics.append({
                "code": "env_glb_loadenv_refreshed",
                "severity": "info",
                "message": "代码里 loadEnv 的旧 GLB URL 已对齐到场景当前绑定",
            })

    if env_glb and is_first_shot and "loadEnv(" not in code:
        injected = ensure_glb_load_env(code, env_glb, True)
        if "loadEnv(" in injected:
            code = injected
            diagnostics.append({
                "code": "env_glb_loadenv_injected",
                "severity": "warning",
                "message": "序列首镜代码缺 loadEnv，已按场景绑定 GLB 环境自动补齐",
            })
            logger.info("[three-supplement] scene=%s 首镜补注入 loadEnv（GLB 环境）", scene_id)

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
        "[three-supplement] scene=%s %s 3D 代码成功（%d 字符，world=%s prev=%s env_glb=%s）",
        scene_id, "重新生成" if force and existing else "补建",
        len(code), bool(world_code), bool(previous_code), bool(env_glb),
    )
    return {
        "scene_id": int(scene_id),
        "three_scene_code": code,
        "prompt_json": latest_prompt,
        "reused": False,
        "regenerated": bool(force and existing),
        "diagnostics": diagnostics,
    }
