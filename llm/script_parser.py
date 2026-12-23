"""
剧本解析模块

将文字剧本解析为结构化的分镜数据
"""

import asyncio
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, Optional, List, Tuple
from config.three_scene_constants import (
    ThreeCodeDiagConstants,
    ThreeSceneEntranceConstants,
)
from config.constant import (
    ScriptDurationRateConstants,
    ScriptParserConstants,
    ScriptSplitConstants,
    SpatialPromptConstants,
)
from llm.llm_client_factory import get_llm_client
from services.storyboard_spatial import repair_spatial_layout_continuity as _repair_spatial_layout_continuity_core
from services.storyboard_spatial import format_locked_prop_prompt, portrait_coframe_hint
from services.storyboard_spatial.scene_ref_images import (
    load_scene_ref_images,
    scene_ref_message_content,
)
from services.storyboard_spatial.glb_object_anchor import build_glb_anchor_clause
from services.storyboard_spatial.three_code import strip_json_code_fence
from utils import script_duration as _script_duration

logger = logging.getLogger(__name__)

# ============================================================
# 日志开关配置
# ============================================================
# 正式配置见 config.constant.ScriptParserConstants.DIAGNOSTIC_LOGGING_ENABLED
# 模块级别名保留供测试 monkeypatch；日常请改 constant.py 中的常量。
ENABLE_SCRIPT_PARSER_LOGGING = ScriptParserConstants.DIAGNOSTIC_LOGGING_ENABLED


def _save_log_file(log_dir, filename, content):
    """
    条件性保存日志文件的辅助函数
    仅在 ENABLE_SCRIPT_PARSER_LOGGING 为 True 时保存文件
    """
    if ENABLE_SCRIPT_PARSER_LOGGING and log_dir:
        with open(log_dir / filename, 'w', encoding='utf-8') as f:
            if isinstance(content, dict):
                json.dump(content, f, ensure_ascii=False, indent=2)
            else:
                f.write(content)


async def _save_log_file_async(log_dir, filename, content):
    """在线程中写解析日志，避免阻塞调用方事件循环。"""
    await asyncio.to_thread(_save_log_file, log_dir, filename, content)

# 剧本解析系统提示词：主源为 skill（script_writer_core/skills/script-parser/SKILL.md），
# 可通过 web「技能配置」用户级覆盖。下方 FALLBACK 仅在 skill 丢失时保底。
SCRIPT_PARSER_SKILL_NAME = ScriptParserConstants.SKILL_NAME

# skill 丢失时的极简底线（正常路径不应走到这里）
_SCRIPT_PARSER_SYSTEM_PROMPT_FALLBACK = (
    "你是一个专业的影视剧本分析师和分镜师，擅长将剧本拆解为人物、场景和分镜。"
    "请严格按用户提示中的 JSON 格式输出，只输出纯 JSON。"
)


def get_script_parser_system_prompt(user_id: Optional[int] = None) -> str:
    """加载剧本解析 system prompt：优先用户自定义 skill，回退文件系统默认，再回退内置 FALLBACK。

    Args:
        user_id: 用户 ID；传入后优先加载 skill_definitions 中的自定义 prompt
    """
    try:
        from script_writer_core.skill_loader import SkillLoader

        prompt = SkillLoader(user_id=user_id).get_skill_prompt(SCRIPT_PARSER_SKILL_NAME)
        if prompt and str(prompt).strip():
            return str(prompt).strip()
    except Exception as e:
        import logging as _logging

        _logging.getLogger(__name__).warning(
            "加载 script-parser skill 失败，使用内置 FALLBACK: %s", e
        )
    return _SCRIPT_PARSER_SYSTEM_PROMPT_FALLBACK


# 向后兼容：测试/旧代码若直接导入该名，得到的是文件系统默认（无 user 覆盖）。
# 用模块级惰性加载（PEP 562）：import 时不执行 skill 目录扫描（同步 IO），
# 避免在事件循环线程首次 import 本模块时阻塞循环。仅在实际访问该属性时才加载。
def __getattr__(name: str):
    if name == "SCRIPT_PARSER_SYSTEM_PROMPT":
        return get_script_parser_system_prompt(user_id=None)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

STORY_WRITER_SCENE_MARKER_RE = re.compile(
    r"(\[场景[^\]\n]*\]|场景编号\s*[:：]\s*[A-Z]\d+|^\s*#*\s*场景\s*[:：])",
    re.IGNORECASE | re.MULTILINE,
)
STORY_WRITER_ACT_MARKER_RE = re.compile(
    r"(\bact\s*\d+\b|第\s*[一二三四五六七八九十百千万\d]+\s*[幕场])",
    re.IGNORECASE,
)


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _shot_sort_key(shot: Dict[str, Any]) -> Tuple[int, Any]:
    raw_number = shot.get("shot_number", 0)
    try:
        return (0, int(raw_number))
    except (TypeError, ValueError):
        match = re.search(r"\d+", str(raw_number))
        if match:
            return (0, int(match.group(0)))
        return (1, str(raw_number))


def _group_duration(group: Dict[str, Any]) -> float:
    return sum(_safe_float(shot.get("duration", 0)) for shot in group.get("shots", []))


def _semantic_marker_text(group: Dict[str, Any]) -> str:
    marker_keys = (
        "group_name",
        "scene_title",
        "scene_name",
        "scene_number",
        "scene_id",
        "source_scene_id",
        "act_title",
        "act",
    )
    parts: List[str] = []
    for key in marker_keys:
        value = group.get(key)
        if value:
            parts.append(str(value))
    for shot in group.get("shots", []):
        for key in marker_keys:
            value = shot.get(key)
            if value:
                parts.append(str(value))
    return "\n".join(parts)


def _detect_grouping_basis(shot_groups: List[Dict[str, Any]]) -> str:
    marker_texts = [_semantic_marker_text(group) for group in shot_groups]
    if any(STORY_WRITER_SCENE_MARKER_RE.search(text) for text in marker_texts):
        return "story_writer_scene_markers"
    if any(STORY_WRITER_ACT_MARKER_RE.search(text) for text in marker_texts):
        return "story_writer_act_markers"
    return "original_llm_groups"


def _append_shot_group(
    new_shot_groups: List[Dict[str, Any]],
    group_counter: int,
    shots: List[Dict[str, Any]],
    source_group_name: Optional[str],
    part_index: int,
    total_parts: int,
) -> int:
    if not shots:
        return group_counter

    group_name = source_group_name or f"分镜组{group_counter}"
    if total_parts > 1:
        group_name = f"{group_name} - 片段{part_index}"

    new_shot_groups.append({
        "group_id": f"grp_{group_counter:03d}",
        "group_name": group_name,
        "shots": shots,
    })
    return group_counter + 1


def _split_semantic_group_by_duration(
    group: Dict[str, Any],
    max_group_duration: int,
    group_counter: int,
    new_shot_groups: List[Dict[str, Any]],
) -> int:
    shots = sorted(group.get("shots", []), key=_shot_sort_key)
    if not shots:
        return group_counter

    chunks: List[List[Dict[str, Any]]] = []
    current_chunk: List[Dict[str, Any]] = []
    current_duration = 0.0

    for shot in shots:
        shot_duration = _safe_float(shot.get("duration", 0))
        if current_chunk and (current_duration + shot_duration) > max_group_duration:
            chunks.append(current_chunk)
            current_chunk = [shot]
            current_duration = shot_duration
        else:
            current_chunk.append(shot)
            current_duration += shot_duration

    if current_chunk:
        chunks.append(current_chunk)

    source_group_name = group.get("group_name")
    total_parts = len(chunks)
    for index, chunk in enumerate(chunks, start=1):
        group_counter = _append_shot_group(
            new_shot_groups,
            group_counter,
            chunk,
            source_group_name,
            index,
            total_parts,
        )
    return group_counter


PROP_MARKER_RE = re.compile(r"〖〖([^〗]+)〗〗")
PROMPT_PROP_TEXT_KEYS = {
    "description",
    "opening_frame_description",
    "scene_detail",
    "action",
    "mood",
    "environment_sound",
    "background_music",
    "audio_notes",
    "narrative_purpose",
}


def _normalize_asset_name(value: Any) -> str:
    text = str(value or "")
    text = re.sub(r"【【([^】]+)】】", r"\1", text)
    text = re.sub(r"〖〖([^〗]+)〗〗", r"\1", text)
    return re.sub(r"[\s　_（）()【】〖〗《》<>，,。.:：;；、\-]+", "", text).lower()


def _safe_int(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _find_unique_prop_by_name(name: Any, db_props: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    normalized = _normalize_asset_name(name)
    if not normalized:
        return None

    for prop in db_props:
        if _normalize_asset_name(prop.get("name")) == normalized:
            return prop

    fuzzy_matches = [
        prop for prop in db_props
        if _normalize_asset_name(prop.get("name")).endswith(normalized)
        or normalized.endswith(_normalize_asset_name(prop.get("name")))
    ]
    return fuzzy_matches[0] if len(fuzzy_matches) == 1 else None


def _prop_name_appears_in_script(name: Any, script_content: str) -> bool:
    normalized_name = _normalize_asset_name(name)
    if not normalized_name:
        return False
    return normalized_name in _normalize_asset_name(script_content)


def _replace_prop_markers(text: str, valid_marker_props: List[Dict[str, Any]]) -> str:
    def replace(match: re.Match) -> str:
        raw_name = match.group(1).strip()
        matched = _find_unique_prop_by_name(raw_name, valid_marker_props)
        if matched:
            return f"〖〖{matched.get('name', raw_name)}〗〗"
        return raw_name

    return PROP_MARKER_RE.sub(replace, text)


def _flatten_db_locations(db_locations: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """递归展平 get_tree_by_world 返回的树形场景列表。

    必须保留 id/name/parent_id：后续 sanitize 对齐父级、名称兜底匹配都依赖完整字段。
    与 location_structure_guard.flatten_db_locations 一致，树节点缺 parent_id 时从父节点继承。
    """
    from services.location_structure_guard import flatten_db_locations

    return flatten_db_locations(db_locations or [])


def _find_unique_location_by_name(name: Any, db_locations_flat: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """按名称在数据库场景中精确匹配 → 唯一后缀模糊匹配（参照 _find_unique_prop_by_name）。"""
    normalized = _normalize_asset_name(name)
    if not normalized:
        return None
    for loc in db_locations_flat:
        if _normalize_asset_name(loc.get("name")) == normalized:
            return loc
    fuzzy_matches = [
        loc for loc in db_locations_flat
        if _normalize_asset_name(loc.get("name")).endswith(normalized)
        or normalized.endswith(_normalize_asset_name(loc.get("name")))
    ]
    return fuzzy_matches[0] if len(fuzzy_matches) == 1 else None


def _align_location_parent_to_database(
    location: Dict[str, Any],
    db_row: Dict[str, Any],
    db_id_to_internal: Dict[int, str],
) -> None:
    """已绑定 DB 的场景：parent_id 以数据库层级为准，忽略 LLM 乱写的父级。"""
    actual_parent_db_id = _safe_int(db_row.get("parent_id"))
    if actual_parent_db_id is None:
        location["parent_id"] = None
        if location.get("level") is not None:
            try:
                location["level"] = 0
            except Exception:
                pass
        return
    parent_internal = db_id_to_internal.get(actual_parent_db_id)
    if parent_internal:
        location["parent_id"] = parent_internal
    else:
        # 父场景未出现在本段 locations 中时，清空错误 parent，避免 location_parent_conflict。
        # 数据库侧父子关系仍以 location_db_id 对应行的 parent_id 为准。
        location["parent_id"] = None


def sanitize_parsed_location_references(
    parsed_data: Dict[str, Any],
    db_locations: Optional[List[Dict[str, Any]]] = None,
    script_content: str = "",
) -> Dict[str, Any]:
    """
    清理 LLM 幻觉出的场景引用。

    LLM 可能在 locations 里声明数据库根本不存在的 location_db_id（编造的假 ID），
    或把 location_db_id 留空当作"新场景"。这里以数据库已有场景为准：
      1. 用 location_db_id 对照数据库主键核实；不在则按名称兜底匹配；
         匹配上 → 复用 DB id（只认数据库场景），并按 DB 回写 parent_id。
      2. 仍未匹配、且 location_db_id 为 null 的新场景 / 子场景 → 保留，
         由后续 storyboard_location_bootstrap_service 负责入库与 id 回填。
         parent_id（内部 loc_xxx）、level、description、atmosphere、
         environment_sound、background_music 等字段完整携带，供九宫格 prompt 使用。
      3. 编造了假 location_db_id（非 null 但 DB 不存在）→ 丢弃，避免假场景穿透。
      4. shot.location_id 指向被丢弃 / 悬空的 location 时置为 null，
         避免假场景穿透到下游 storyboard_scene.prompt.location。
      5. 凡是绑定到 DB 场景（显式 location_db_id 或规范化精确同名）的行，
         父级一律按数据库记录对齐或清空，不信 LLM 乱写的 parent；
         同名异父不再触发 location_parent_conflict 阻断拆分，而是降级
         按数据库同名场景绑定，并在 metadata.location_parent_auto_aligned
         记录警告。后缀模糊匹配（如“阳台”撞上“酒店A阳台”）且父级不同
         视为不同物理场景，拒绝绑定、按第 2 条保留为新场景。
    """
    db_flat = _flatten_db_locations(db_locations or [])
    db_locations_by_id = {
        _safe_int(loc.get("id")): loc
        for loc in db_flat
        if _safe_int(loc.get("id")) is not None
    }

    from services.location_structure_guard import match_location_with_parent

    source_locations = [
        location for location in (parsed_data.get("locations") or [])
        if isinstance(location, dict)
    ]
    locations_by_key = {
        str(location.get("id")): location
        for location in source_locations
        if location.get("id") not in (None, "")
    }
    valid_locations: List[Dict[str, Any]] = []
    valid_location_ids = set()  # 合法 location 的内部 loc_xxx
    unpersisted_count = 0
    parent_auto_aligned: List[Dict[str, Any]] = []
    for location in source_locations:
        given_db_id = _safe_int(location.get("location_db_id"))
        db_match = db_locations_by_id.get(given_db_id)
        if db_match:
            # 显式有效 DB id：始终保留，后续按 DB 对齐 parent。
            pass
        else:
            match_result = match_location_with_parent(location, locations_by_key, db_flat)
            conflict = match_result.conflict
            if match_result.db_location and conflict and conflict.get("match_kind") == "fuzzy":
                # 后缀模糊匹配（如“阳台”撞上“酒店A阳台”）且父级不同：视为不同
                # 物理场景，拒绝绑定、保留为新场景，避免镜头引用错误资产。
                db_match = None
            else:
                # 显式 id / 精确同名异父也照常绑定数据库场景（降级信数据库，
                # 不信 LLM 写的父级），父级由第二遍 _align_location_parent_to_database
                # 按 DB 回写；冲突仅记入 metadata 警告，不再触发
                # location_parent_conflict 阻断拆分。
                db_match = match_result.db_location
                if db_match and conflict:
                    parent_auto_aligned.append({
                        "location_id": str(location.get("id") or ""),
                        "name": str(db_match.get("name") or location.get("name") or ""),
                        "location_db_id": _safe_int(db_match.get("id")),
                        "expected_parent_db_id": conflict.get("expected_parent_db_id"),
                        "actual_parent_db_id": conflict.get("actual_parent_db_id"),
                    })

        if db_match:
            # 已匹配 DB 场景：写回真实 DB id 与名称
            location["location_db_id"] = db_match.get("id")
            location["name"] = db_match.get("name") or location.get("name")
            valid_locations.append(location)
            valid_location_ids.add(str(location.get("id")))
            continue

        # 未匹配 DB：区分"新场景（location_db_id 为 null）"与"编造假 id"
        if _safe_int(location.get("location_db_id")) is None:
            # 新场景 / 子场景：保留，等待 bootstrap 入库与 id 回填
            location["location_db_id"] = None
            valid_locations.append(location)
            valid_location_ids.add(str(location.get("id")))
            unpersisted_count += 1
        # 否则：编造的非 null 假 id → 丢弃

    # 第二遍：凡已绑定 location_db_id 的场景，parent 以数据库为准
    db_id_to_internal: Dict[int, str] = {}
    for location in valid_locations:
        db_id = _safe_int(location.get("location_db_id"))
        internal_id = str(location.get("id") or "").strip()
        if db_id is not None and internal_id:
            db_id_to_internal[db_id] = internal_id
    for location in valid_locations:
        db_id = _safe_int(location.get("location_db_id"))
        if db_id is None:
            continue
        db_row = db_locations_by_id.get(db_id)
        if not db_row:
            continue
        _align_location_parent_to_database(location, db_row, db_id_to_internal)

    parsed_data["locations"] = valid_locations

    # 调试 / 日志辅助字段，不影响旧结构
    metadata = parsed_data.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
        parsed_data["metadata"] = metadata
    metadata["has_unpersisted_locations"] = unpersisted_count > 0
    metadata["unpersisted_location_count"] = unpersisted_count
    if parent_auto_aligned:
        metadata["location_parent_auto_aligned"] = parent_auto_aligned

    # shot.location_id 悬空或指向被丢弃的 location → 置 null
    for group in parsed_data.get("shot_groups") or []:
        if not isinstance(group, dict):
            continue
        for shot in group.get("shots") or []:
            if not isinstance(shot, dict):
                continue
            loc_id = str(shot.get("location_id") or "")
            if not loc_id or loc_id not in valid_location_ids:
                shot["location_id"] = None

    return parsed_data


# （2026-12-11 清理）原 ``_repair_shot_spatial_layout_from_previous`` 及其 6 个
# 私有 helper 已删除：无任何调用点（活实现是
# enterprise/services/storyboard_spatial/continuity.py 的
# repair_spatial_layout_continuity，经门面 _repair_spatial_layout_continuity_core
# 引用）；见 storyboard_spatial_prompt_plan.md 附录 B「死代码」条目。


def repair_spatial_layout_continuity(parsed_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    修复 LLM 在近景/特写中漏掉的空间连续性角色。

    解析提示词要求非焦点角色保留在 spatial_layout，但模型仍可能只输出当前焦点。
    这里按相邻分镜兜底：同一容器里的上一镜头角色若没有在当前镜头出现，就以
    offscreen_continuity 方式补回原 slot；不强行加入 characters_present。
    """
    return _repair_spatial_layout_continuity_core(parsed_data)


def _should_repair_spatial_layout(
    segment_context: Optional[Dict[str, Any]],
) -> bool:
    """v3 由 enterprise 状态机物化，禁止再执行旧空间修复。"""
    return int((segment_context or {}).get("spatial_state_version") or 0) != 1


def _spatial_prompt_asset(name: str):
    """商业拆分提示词资产（已迁 enterprise 包）经 Provider 白名单读取。

    调用点全部位于 _three_code_requested（含能力判定）为真的分支内，
    Provider 必然已注册且授权放行。老商业包可能缺少后加的资产（如
    THREE_SCENE_AXIS_REQUIREMENTS，AttributeError）、缺实现模块
    （ImportError）或许可证在能力判定后瞬间失效（LicenseAccessDenied）
    ——统一按「取不到就不注入」处理，不能让整个拆分因附加条款缺失崩掉
    （真机事故模式：老投递包缺模块导致接口 500）。"""
    from services.storyboard_spatial.provider import get_spatial_provider

    provider = get_spatial_provider()
    if provider is None:
        return ""
    try:
        return getattr(provider, name)
    except Exception:
        logger.warning("商业提示词资产不可用，跳过注入：%s", name, exc_info=True)
        return ""


def _three_code_requested(segment_context: Optional[Dict[str, Any]]) -> bool:
    """本次调用是否要求 LLM 每镜输出 three_scene_code。

    three.js 代码条款注入、场景参考图附加、缺代码诊断日志三处共用同一判定，
    保证日志口径与提示词实际注入条件不会漂移。

    3D 生成提示词（代码条款/同框约束/锁定道具清单等）属商业实现：当前进程
    未注册商业 Provider（社区版/旧商业包/注册失败）或许可证失效时恒为
    False——拆分照常完成但不输出 three_scene_code，也不触发修复链
    （is_available 与 /api/edition 能力位同源；2026-12-09 审查修复：
    此前只判注册不判授权，许可证过期会让段级提示词组装在商业资产读取处
    抛 LicenseAccessDenied 而非按承诺降级）。
    """
    ctx = segment_context if isinstance(segment_context, dict) else {}
    if not (ctx.get("quality_mode") and ctx.get("enable_three_scene_code", True)):
        return False
    from services.storyboard_spatial.provider import is_available

    return is_available()


def _spatial_prompt_mode() -> bool:
    """空间提示词新 schema 是否生效（storyboard_spatial_prompt_plan.md P1）。

    总开关 SpatialPromptConstants.SPATIAL_PROMPT_ENABLED + 商业资产可用
    （SPATIAL_PROMPT_REQUIREMENTS 属企业包 split_prompts；老商业包没有该
    资产时降级回旧链路，避免「示例要求 spatial_prompt 却没有条款解释」的
    半启用态）。开关关闭时所有调用点行为逐字节不变。
    """
    if not SpatialPromptConstants.SPATIAL_PROMPT_ENABLED:
        return False
    return bool(_spatial_prompt_asset("SPATIAL_PROMPT_REQUIREMENTS"))


def _spatial_3d_async_enabled() -> bool:
    """3D 是否改由异步任务生成（D2；依赖空间提示词模式开启）。

    开启时拆分不再要求/消费 three_scene_code——3D 代码条款、上一镜代码、
    布景世界、取景/orbit 守卫都不进拆分，由 spatial_3d_task 后台补齐。
    关闭时保留旧拆分路径（同步产 3D 代码），作为 P2 的独立回退位。
    """
    return (
        SpatialPromptConstants.SPATIAL_3D_ASYNC_ENABLED
        and SpatialPromptConstants.SPATIAL_PROMPT_ENABLED
    )


# camera_anchor 机位语义条款 → spatial_prompt 口径的锚点替换表（装配后应用；
# 仅 _spatial_prompt_mode() 时生效，开关关闭时模板逐字节不变）。锚点取自
# 提示词模板第 6 节的 4 条 camera_anchor 要求原文（f-string 装配后的形态）。
_CAMERA_ANCHOR_REQUIREMENT_REPLACEMENTS = (
    (
        "   - 必须与 `spatial_layout.camera_anchor` 保持一致：首帧描述要写清相机在真实空间中的位置、拍摄方向、相对主要角色的方位角度，以及主要角色在画面左右/前后/边界上的落点。禁止只写\"从车内拍摄\"、\"室内视角\"这类无法复原机位的笼统描述。（开启 3D 空间代码时，本条中「场景布局/构图信息/相机位置/画面落点」相关要求以 3D 空间代码条款第 12 条为准：布局与构图由机位代码承载，画面描述不写）",
        "   - **【机位语义只写进 spatial_prompt·硬性要求】**首帧描述与场景细节**禁止写相机位置、拍摄方向、相对主要角色的方位角度，以及角色在画面中的落点**；机位站在哪、朝哪拍、拍多远、机位高度一律写进本镜 `spatial_prompt` 字段（如「机位站在楼梯上方，朝大门方向俯视拍全景」），空间由它承载。禁止只写\"从车内拍摄\"、\"室内视角\"这类无法复原机位的笼统描述——这类机位语义同样只写进 spatial_prompt。",
    ),
    (
        "   - **【角色相对机位·硬性要求】**`spatial_layout.camera_anchor.relative_to_character` 存在时，必须写数值 `orbit_degrees`：0°=角色脸正前方，正值=角色右侧，负值=角色左侧，±45°=前侧 3/4，±90°=侧位，±135°=后侧 3/4，±180°=正背面；`distance_m`、`eye_height_m` 可省略，省略时服务端沿用 `setCamera` 的距离和高度。机位语义只由该结构化字段承载，不要再用自由文本 `position` / `distance` 表达左右前后。",
        "",
    ),
    (
        "   - **【无在场角色时省略该字段·硬性要求】**`characters_present` 为空（纯环境/道具镜头，画面里没有任何角色）的镜头，必须**整个省略** `spatial_layout.camera_anchor.relative_to_character` 这个键，**严禁**写成 `{}`、`null`、空字符串或只有 `character_id` 的空壳——这类镜头没有可锚定的角色，写了也无法参与机位求解。`camera_anchor` 的其余字段（`description` / `camera_position` / `shooting_direction` / `view_direction` 等）照常输出。",
        "   - **【纯环境/道具镜】**`characters_present` 为空（画面里没有任何角色）的镜头，`spatial_prompt` 仍必须写机位（站在哪/朝哪拍/拍多远）与背景事实，人物空间两小项略过。",
    ),
    (
        "   - 如果首帧描述使用\"透过车窗可见\"、\"隔着玻璃看到车内\"、\"窗外看向车内\"等外部观察措辞，`spatial_layout.camera_anchor.camera_position` 必须写成车外/窗外位置；禁止同时输出车内后排、车内中央扶手区等内部机位。",
        "   - 如果本镜使用\"透过车窗可见\"、\"隔着玻璃看到车内\"、\"窗外看向车内\"等外部观察措辞，`spatial_prompt` 的机位必须写成车外/窗外位置；禁止写成车内后排、车内中央扶手区等内部机位。",
    ),
)


def _apply_spatial_prompt_requirements_text(prompt_text: str) -> str:
    """提示词模板装配后把 camera_anchor 机位条款切换为 spatial_prompt 口径。"""
    for anchor, replacement in _CAMERA_ANCHOR_REQUIREMENT_REPLACEMENTS:
        if anchor in prompt_text:
            prompt_text = prompt_text.replace(anchor, replacement, 1)
        else:
            # 模板漂移只告警不阻断：条款正文仍在，仅口径切换缺一条
            logger.warning(
                "提示词模板锚点未命中，camera_anchor 条款未切换 spatial_prompt 口径: %r",
                anchor[:48],
            )
    return prompt_text


def _shot_three_code_coverage(parsed: Dict[str, Any]) -> List[Dict[str, Any]]:
    """逐镜 three_scene_code 覆盖（解析层口径：字段非空）。

    只用于诊断日志与触发现场快照；代码是否合规（setCamera、序列首镜
    startScene）由物化 audit_three_scene_codes_for_shots 权威判定。
    """
    rows: List[Dict[str, Any]] = []
    for group in (parsed or {}).get("shot_groups") or []:
        if not isinstance(group, dict):
            continue
        for shot in group.get("shots") or []:
            if not isinstance(shot, dict):
                continue
            code = shot.get("three_scene_code")
            rows.append({
                "shot_id": str(shot.get("shot_id") or ""),
                "code_chars": len(code.strip()) if isinstance(code, str) else 0,
            })
    return rows


def _build_three_code_diag_meta(
    parsed: Dict[str, Any],
    segment_context: Optional[Dict[str, Any]],
    *,
    system_prompt: str,
    user_prompt: str,
    three_code_block: str,
    json_format_example: str,
    response_content: str,
    reasoning_content: str,
    finish_reason: Optional[str],
    scene_image_count: int,
) -> Dict[str, Any]:
    """效果模式 3D 代码对账的形态摘要（一条日志即可判断提示词给了什么、LLM 交了什么）。"""
    ctx = segment_context if isinstance(segment_context, dict) else {}
    coverage = _shot_three_code_coverage(parsed)
    worlds = [
        {
            "name": str(item.get("name") or ""),
            "chars": len(str(item.get("world_code") or "")),
        }
        for item in (ctx.get("location_worlds") or [])
        if isinstance(item, dict)
    ]
    env_glbs = [
        {
            "name": str(item.get("name") or ""),
            "glb_url": str(item.get("glb_url") or ""),
        }
        for item in (ctx.get("env_glbs") or [])
        if isinstance(item, dict)
    ]
    # 3D 条款在 user prompt 里偏后（注册表/尾部摘要/剧本内容都排在它后面），
    # 记下条款起点到结尾的距离，用于判断条款是否被后置内容稀释。
    three_block_start = user_prompt.find(three_code_block[:40]) if three_code_block else -1
    # 各计数对类型做保护：摘要日志不因某个字段形态异常而整条丢失
    tail = ctx.get("previous_tail_summary")
    return {
        "task_id": ctx.get("task_id"),
        "segment_id": ctx.get("segment_id"),
        "segment_index": ctx.get("segment_index"),
        "spatial_state_version": ctx.get("spatial_state_version"),
        "prompt": {
            "system_chars": len(system_prompt),
            "system_mentions_three_code": "three_scene_code" in system_prompt,
            "user_chars": len(user_prompt),
            "three_code_block_chars": len(three_code_block),
            "chars_from_three_block_to_end": (
                len(user_prompt) - three_block_start if three_block_start >= 0 else None
            ),
            "json_example_mentions_three_code": "three_scene_code" in json_format_example,
            "previous_three_code_chars": len(str(ctx.get("previous_three_scene_code") or "")),
            "location_worlds": worlds,
            "env_glbs": env_glbs,
            "has_upstream_handoff": bool(ctx.get("upstream_spatial_handoff")),
            "tail_shot_count": len(tail) if isinstance(tail, (list, tuple)) else 0,
            "scene_image_count": scene_image_count,
        },
        "response": {
            "content_chars": len(response_content),
            "reasoning_chars": len(reasoning_content),
            "finish_reason": finish_reason,
        },
        "shots": coverage,
        "missing_shots": [row["shot_id"] for row in coverage if not row["code_chars"]],
    }


def _write_three_code_snapshot(directory: Path, prefix: str, files: Dict[str, str]) -> str:
    """缺代码现场快照落盘（同步，由 asyncio.to_thread 包裹）。返回快照目录。"""
    max_chars = ThreeCodeDiagConstants.SNAPSHOT_MAX_CHARS
    directory.mkdir(parents=True, exist_ok=True)
    for suffix, content in files.items():
        if len(content) > max_chars:
            content = content[:max_chars] + f"\n…[已截断，原长 {len(content)} 字符]"
        (directory / f"{prefix}_{suffix}").write_text(content, encoding="utf-8", newline="\n")
    return str(directory)


async def _log_three_code_diagnostics(
    parsed: Dict[str, Any],
    segment_context: Optional[Dict[str, Any]],
    *,
    system_prompt: str,
    user_prompt: str,
    three_code_block: str,
    json_format_example: str,
    response_content: str,
    reasoning_content: str,
    finish_reason: Optional[str],
    scene_image_count: int,
) -> None:
    """效果模式 3D 代码对账日志：每次调用记一条形态摘要，有镜缺代码时落现场快照。

    快照只在出错时写、不受 DIAGNOSTIC_LOGGING_ENABLED 门控；user_prompt 为纯
    文字（不含 base64 图）。fail-open：任何异常只告警，不影响解析结果。
    """
    if not _three_code_requested(segment_context):
        return
    try:
        meta = _build_three_code_diag_meta(
            parsed,
            segment_context,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            three_code_block=three_code_block,
            json_format_example=json_format_example,
            response_content=response_content,
            reasoning_content=reasoning_content,
            finish_reason=finish_reason,
            scene_image_count=scene_image_count,
        )
        logger.info("[split-three-diag] %s", json.dumps(meta, ensure_ascii=False))
        if not meta["missing_shots"]:
            return
        ctx = segment_context or {}
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        segment_label = (
            meta["segment_id"]
            or ("seg%s" % meta["segment_index"] if meta["segment_index"] is not None else "segment")
        )
        prefix = "task%s_%s_%s" % (ctx.get("task_id") or "-", segment_label, stamp)
        files = {
            "meta.json": json.dumps(meta, ensure_ascii=False, indent=2),
            "system_prompt.txt": system_prompt,
            "user_prompt.txt": user_prompt,
            "response.txt": response_content,
        }
        if reasoning_content:
            files["reasoning.txt"] = reasoning_content
        directory = (
            Path(ScriptParserConstants.DIAGNOSTIC_LOG_DIR)
            / ThreeCodeDiagConstants.SNAPSHOT_SUBDIR
        )
        snapshot_dir = await asyncio.to_thread(
            _write_three_code_snapshot, directory, prefix, files,
        )
        logger.warning(
            "[split-three-diag] LLM 响应缺少 three_scene_code：task=%s segment=%s 缺代码镜=%s（本段共 %d 镜）"
            " finish_reason=%s；现场快照已存 %s",
            meta["task_id"], meta["segment_id"], meta["missing_shots"], len(meta["shots"]),
            meta["response"]["finish_reason"], snapshot_dir,
        )
    except Exception as exc:
        logger.warning("[split-three-diag] 诊断日志失败（不影响解析）: %s", exc)


def _collect_missing_shot_details(parsed: Dict[str, Any]) -> List[Dict[str, Any]]:
    """缺 three_scene_code 分镜的画面信息（② 解析处定向重试的输入）。

    带 location_name：补写提示词里的 GLB 清单 / 空间元数据按场景名索引，只有内部
    location_id 时模型得自己猜是哪个场景（2026-12-20 画布工作流 14：补写出的
    15 镜全部靠猜）。合并阶段回填的 shot.location_name 优先，其次按 locations 表映射。
    """
    location_names = {
        str(loc.get("id")): str(loc.get("name") or "").strip()
        for loc in (parsed or {}).get("locations") or []
        if isinstance(loc, dict) and loc.get("id")
    }
    details: List[Dict[str, Any]] = []
    for group in (parsed or {}).get("shot_groups") or []:
        if not isinstance(group, dict):
            continue
        for shot in group.get("shots") or []:
            if not isinstance(shot, dict):
                continue
            code = shot.get("three_scene_code")
            if isinstance(code, str) and code.strip():
                continue
            details.append({
                "shot_id": str(shot.get("shot_id") or ""),
                "shot_number": shot.get("shot_number"),
                "location_id": shot.get("location_id"),
                "location_name": (
                    str(shot.get("location_name") or "").strip()
                    or location_names.get(str(shot.get("location_id") or ""))
                ),
                "characters_present": shot.get("characters_present"),
                "perspective": shot.get("perspective"),
                "camera_angle": shot.get("camera_angle"),
                "camera_movement": shot.get("camera_movement"),
                "shot_type": shot.get("shot_type"),
                "opening_frame_description": shot.get("opening_frame_description"),
                "scene_detail": shot.get("scene_detail"),
            })
    return details


async def _retry_missing_three_codes(
    parsed: Dict[str, Any],
    segment_context: Optional[Dict[str, Any]],
    *,
    three_code_block: str,
    llm_client: Any,
    model: str,
    temperature: float,
    auth_token: Optional[str],
    vendor_id: Optional[int],
    model_id: Optional[int],
    enable_thinking: bool,
    thinking_effort: str,
) -> List[str]:
    """② 解析处单镜定向重试：拆分响应漏写 three_scene_code 的分镜就地补写一次。

    真机 2026-12-18 故事板11 分镜2：段内 LLM 响应里该镜整个缺失 three_scene_code
    键（同段其余镜正常），链路只记诊断快照不补救 → 前端常驻「缺 3D 代码」横幅、
    3D 预览静默回退布局示意图。这里在解析收尾对缺代码镜追加一次定向生成调用
    （3D 条款 + 链式上下文 + 该镜画面信息都在提示词里），成功则写回 parsed_data，
    诊断快照自然不再触发；仍缺的走快照诊断与发布后自动补建兜底
    （script_split_engine._backfill_missing_three_codes，双保险①）。

    fail-open：任何异常只告警返回空列表，解析结果原样保留。
    返回成功补写的 shot_id 列表。
    """
    missing_details = _collect_missing_shot_details(parsed)
    missing_details = [d for d in missing_details if d["shot_id"]]
    if not missing_details:
        return []
    ctx = segment_context if isinstance(segment_context, dict) else {}
    previous_code = str(ctx.get("previous_three_scene_code") or "").strip()

    shot_lines: List[str] = []
    for d in missing_details:
        shot_lines.append(
            f"- shot_id={d['shot_id']} shot_number={d.get('shot_number')} "
            f"location_id={d.get('location_id')} location_name={d.get('location_name')} "
            f"characters_present={d.get('characters_present')} "
            f"perspective={d.get('perspective')} shot_type={d.get('shot_type')} "
            f"camera_angle={d.get('camera_angle')} camera_movement={d.get('camera_movement')}\n"
            f"  首帧画面: {d.get('opening_frame_description')}\n"
            f"  场景细节: {d.get('scene_detail')}"
        )
    user_prompt = (
        "你上一轮的拆分 JSON 中，以下分镜缺少 three_scene_code 字段。"
        "请只为这些分镜补写 three.js 3D 空间代码，不要输出任何其他字段。\n\n"
        "【three.js 空间代码硬性要求】\n"
        f"{three_code_block or ''}\n\n"
        "【上一镜 three_scene_code（链式续接；为空表示本段序列开始，"
        "段首镜代码需按条款含 startScene）】\n"
        f"{previous_code or '（无）'}\n\n"
        "【缺代码分镜】\n"
        + "\n".join(shot_lines) + "\n\n"
        "【输出格式】只输出一个 JSON 对象（不要 markdown 代码块标记、不要任何解释）：\n"
        '{"codes": [{"shot_id": "<shot_id>", "three_scene_code": "<three.js 代码>"}]}'
    )
    logger.warning(
        "[split-three-retry] 段内 %d 镜缺 three_scene_code（task=%s segment=%s），"
        "发起定向补写: %s",
        len(missing_details), ctx.get("task_id"), ctx.get("segment_id"),
        [d["shot_id"] for d in missing_details],
    )
    try:
        response = await asyncio.to_thread(
            llm_client.call_api,
            model=model,
            messages=[
                {"role": "system", "content": "你是 three.js 3D 空间代码生成助手，只输出合法 JSON。"},
                {"role": "user", "content": user_prompt},
            ],
            temperature=temperature,
            max_tokens=16384,
            auth_token=auth_token,
            vendor_id=vendor_id,
            model_id=model_id,
            enable_thinking=enable_thinking,
            thinking_effort=thinking_effort,
        )
        content = response.choices[0].message.content if response.choices else ""
        cleaned = strip_json_code_fence(content)
        try:
            data = json.loads(cleaned)
        except Exception:
            # 模型可能在 JSON 外裹了文字：取最外层 {…} 再试一次
            start, end = cleaned.find("{"), cleaned.rfind("}")
            if start < 0 or end <= start:
                raise ValueError(f"重试响应无 JSON: {content[:200]}")
            data = json.loads(cleaned[start:end + 1])
        codes = data.get("codes") if isinstance(data, dict) else None
        if not isinstance(codes, list):
            raise ValueError(f"重试响应缺 codes 列表: {content[:200]}")
        by_id: Dict[str, str] = {}
        for item in codes:
            if not isinstance(item, dict):
                continue
            sid = str(item.get("shot_id") or "").strip()
            code = item.get("three_scene_code")
            # 轻校验：每镜必含 setCamera（缺机位的代码发了也是坏镜），不合格的留给兜底①
            if sid and isinstance(code, str) and code.strip() and "setCamera" in code:
                by_id[sid] = code.strip()
        missing_ids = {d["shot_id"] for d in missing_details}
        filled: List[str] = []
        for group in (parsed or {}).get("shot_groups") or []:
            if not isinstance(group, dict):
                continue
            for shot in group.get("shots") or []:
                if not isinstance(shot, dict):
                    continue
                sid = str(shot.get("shot_id") or "").strip()
                if sid not in missing_ids or str(shot.get("three_scene_code") or "").strip():
                    continue
                code = by_id.get(sid)
                if code:
                    shot["three_scene_code"] = code
                    filled.append(sid)
        if filled:
            logger.info(
                "[split-three-retry] 定向补写成功 %d 镜: %s（task=%s segment=%s）",
                len(filled), filled, ctx.get("task_id"), ctx.get("segment_id"),
            )
        return filled
    except Exception as exc:
        logger.warning(
            "[split-three-retry] 定向补写失败（不影响解析，留给发布后兜底）: %s", exc
        )
        return []


def sanitize_parsed_prop_references(
    parsed_data: Dict[str, Any],
    db_props: Optional[List[Dict[str, Any]]] = None,
    script_content: str = "",
) -> Dict[str, Any]:
    """
    清理 LLM 幻觉出的道具引用。

    LLM 可能在画面提示词里标记未提供、也未出现在原始剧本中的道具。
    这里以数据库道具和原始剧本文本为准，避免无效道具进入 props、props_present
    或后续参考图匹配。
    """
    db_props = db_props or []
    db_props_by_id = {
        _safe_int(prop.get("id")): prop
        for prop in db_props
        if _safe_int(prop.get("id")) is not None
    }

    valid_props: List[Dict[str, Any]] = []
    valid_prop_ids = set()
    for prop in parsed_data.get("props") or []:
        if not isinstance(prop, dict):
            continue

        prop_name = prop.get("name")
        db_match = db_props_by_id.get(_safe_int(prop.get("props_db_id")))
        if not db_match:
            db_match = _find_unique_prop_by_name(prop_name, db_props)

        if db_match:
            prop["props_db_id"] = db_match.get("id")
            prop["name"] = db_match.get("name") or prop_name
            valid_props.append(prop)
            valid_prop_ids.add(str(prop.get("id")))
            continue

        if _prop_name_appears_in_script(prop_name, script_content):
            prop["props_db_id"] = None
            valid_props.append(prop)
            valid_prop_ids.add(str(prop.get("id")))

    parsed_data["props"] = valid_props

    valid_marker_props = []
    seen_marker_names = set()
    for prop in [*valid_props, *db_props]:
        normalized = _normalize_asset_name(prop.get("name") if isinstance(prop, dict) else "")
        if normalized and normalized not in seen_marker_names:
            seen_marker_names.add(normalized)
            valid_marker_props.append(prop)

    for group in parsed_data.get("shot_groups") or []:
        if not isinstance(group, dict):
            continue
        for shot in group.get("shots") or []:
            if not isinstance(shot, dict):
                continue
            if isinstance(shot.get("props_present"), list):
                shot["props_present"] = [
                    prop_id for prop_id in shot["props_present"]
                    if str(prop_id) in valid_prop_ids
                ]
            for key in PROMPT_PROP_TEXT_KEYS:
                if isinstance(shot.get(key), str):
                    shot[key] = _replace_prop_markers(shot[key], valid_marker_props)

    return parsed_data


# 台词原文中的【【角色名】】标记剥离：台词里被喊到/被谈及的名字不代表该角色
# 真的出现在分镜画面中，带标记会被参考图提取误判为"在场角色"。
_CHARACTER_TOKEN_IN_DIALOGUE_RE = re.compile(r"【【\s*([^【】\r\n]+?)\s*】】")


def sanitize_dialogue_text_tokens(parsed_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    剥离 dialogue[].text（台词原文）内的【【角色名】】标记。

    dialogue.text 是纯台词字段：说话人归属由 character_name/character_id 表达，
    台词文本内部出现的任何【【】】都应是纯文本名字（提示词已禁止模型添加，
    这里做确定性兜底），否则下游会把"被提到的名字"误判为画面在场角色并
    错误挂参考图。仅处理台词字段，不触碰画面/动作描写字段。
    """
    changed = 0
    for group in parsed_data.get("shot_groups") or []:
        if not isinstance(group, dict):
            continue
        for shot in group.get("shots") or []:
            if not isinstance(shot, dict):
                continue
            for key in ("dialogue", "dialogues"):
                dialogues = shot.get(key)
                if isinstance(dialogues, dict):
                    dialogues = [dialogues]
                if not isinstance(dialogues, list):
                    continue
                for item in dialogues:
                    if not isinstance(item, dict):
                        continue
                    text = item.get("text")
                    if isinstance(text, str) and "【【" in text:
                        item["text"] = _CHARACTER_TOKEN_IN_DIALOGUE_RE.sub(r"\1", text)
                        changed += 1
    if changed:
        logger.info(
            "dialogue text token sanitize: stripped 【【】】 markers from %d dialogue items",
            changed,
        )
    return parsed_data


# JSON格式示例模板
def reorganize_shot_groups(parsed_data: Dict[str, Any], max_group_duration: int, log_dir=None, timestamp=None) -> Dict[str, Any]:
    """
    重新组合分镜组，确保每个分镜组的总时长不超过max_group_duration秒
    
    策略：
    1. 优先保留story-writer预留的场景边界（如[场景 ...]、场景编号：A1）
    2. 如果没有场景标记，保留“第X幕/第X场”等幕/场边界
    3. 不为了填满max_group_duration跨场景、跨幕合并镜头
    4. 仅当单个语义分组超过max_group_duration时，在该分组内部按顺序拆分
    
    Args:
        parsed_data: 解析后的剧本数据
        max_group_duration: 每个分镜组的最大时长（秒）
        log_dir: 日志目录
        timestamp: 时间戳
    
    Returns:
        重新组合后的剧本数据
    """
    import logging
    logger = logging.getLogger(__name__)
    
    shot_groups = parsed_data.get("shot_groups", [])
    if not shot_groups:
        return parsed_data
    
    new_shot_groups = []
    group_counter = 1
    grouping_basis = _detect_grouping_basis(shot_groups)

    for group in shot_groups:
        group_counter = _split_semantic_group_by_duration(
            group,
            max_group_duration,
            group_counter,
            new_shot_groups,
        )
    
    # 统计重组信息
    original_group_count = len(shot_groups)
    new_group_count = len(new_shot_groups)
    
    # 检查是否有超过限制的分镜组
    over_limit_groups = []
    for group in new_shot_groups:
        group_duration = _group_duration(group)
        if group_duration > max_group_duration:
            over_limit_groups.append({
                "group_id": group.get("group_id"),
                "duration": group_duration,
                "shot_count": len(group.get("shots", []))
            })
    
    reorganize_info = f"""分镜组重组信息
{'='*80}

原始分镜组数量: {original_group_count}
重组后分镜组数量: {new_group_count}
最大时长限制: {max_group_duration}秒
分组依据: {grouping_basis}

重组后各分镜组时长:
"""
    
    for group in new_shot_groups:
        group_duration = _group_duration(group)
        shot_count = len(group.get("shots", []))
        status = "超限" if group_duration > max_group_duration else "正常"
        reorganize_info += f"  - {group.get('group_id')}: {group_duration:.1f}秒 ({shot_count}个镜头) [{status}]\n"
    
    if over_limit_groups:
        reorganize_info += f"\n警告: 仍有{len(over_limit_groups)}个分镜组超过时长限制:\n"
        for g in over_limit_groups:
            reorganize_info += f"  - {g['group_id']}: {g['duration']:.1f}秒 ({g['shot_count']}个镜头)\n"
        reorganize_info += "\n原因: 单个镜头时长超过限制，无法进一步拆分\n"
    else:
        reorganize_info += f"\n所有分镜组均符合{max_group_duration}秒时长限制\n"
    
    logger.info(f"分镜组重组完成: {original_group_count} -> {new_group_count}")
    
    # 保存重组信息到日志
    _save_log_file(log_dir, f"script_parser_{timestamp}_07_reorganize_info.txt", reorganize_info)
    
    # 更新parsed_data
    parsed_data["shot_groups"] = new_shot_groups

    return parsed_data


# ============================================================
# 总分镜时长控制（见 docs/script/script_split_total_duration_control.md）
# ============================================================

# CJK 字符（含假名）：按中文朗读速率估算；其余字符按拉丁速率估算。
# 速率常量与混合公式统一收敛到 utils/script_duration.py（三端共用单一实现），
# 此处保留薄包装与正则别名以兼容既有调用点。
_CJK_CHAR_RE = _script_duration._CJK_CHAR_RE


def _script_duration_rate_per_second(text: str) -> float:
    """按 CJK 字符占比混合朗读速率（字/秒）。

    与前端 web/js/storyboard/render.js、web/js/script_node.js 中的
    estimateScriptDurationSeconds 保持同一公式（修改时三处同步）。
    """
    return _script_duration.rate_per_second(text)


def estimate_script_duration_seconds(text: str) -> float:
    """估算剧本基准时长（秒）：非空白字符数 ÷ 语种混合朗读速率。

    该值即旧口径的「1倍」总时长，现仅作无台词时的最终回退。
    """
    chars = [ch for ch in (text or "") if not ch.isspace()]
    if not chars:
        return float(ScriptSplitConstants.SCRIPT_DURATION_MIN_SECONDS)
    rate = _script_duration_rate_per_second(text)
    return round(max(ScriptSplitConstants.SCRIPT_DURATION_MIN_SECONDS, len(chars) / rate), 1)


# ---- 台词锚定：启发式行过滤兜底（与前端两处 JS 同规则，三处同步）----
# 头部关键词 + 冒号的行视为元信息（时间/地点/人物/场景/幕/场/章节/备注/BGM/音效）
_DIALOGUE_HEADER_KEYWORD_RE = re.compile(
    r"^(?:时间|地点|人物|场景|幕|场|章节|备注|BGM|音效)\s*[:：]",
    re.IGNORECASE,
)
# 成对引号内的内容视为台词
_DIALOGUE_QUOTED_RE = re.compile(r"[“\"「『]([^”\"」』]*)[”\"」』]")
# 整行被括号包裹的视为舞台提示/动作说明，不计入台词
_DIALOGUE_PAREN_WRAPPED_RE = re.compile(r"^[（(].*[）)]$")
# 动作/舞台提示行首标记（△/▲/※/＊/*），常量收敛到 config/constant.py。
# 这类行是画面描写而非口播：无冒号无引号时整行不计入台词。
_DIALOGUE_STAGE_DIRECTION_MARKERS = ScriptDurationRateConstants.STAGE_DIRECTION_MARKERS


def extract_script_dialogue_text(text: str) -> str:
    """启发式从剧本文本中过滤出台词/旁白（兜底口径）。

    逐行规则：跳过空行；跳过以 [、【、# 开头或以「场景编号」开头的行；
    跳过整行被（）/() 包裹的行；跳过头部关键词 + 冒号的元信息行；
    「角色：台词」行只数第一个冒号后的正文；无冒号非括号行只数成对引号
    （“”、"…"、「」、『』）内的文字，该行无引号则整行计入。
    以动作标记（△/▲/※/＊/*）开头的行按画面描写处理：行内成对引号台词与
    首个冒号后的正文（内心独白等）照常计入，其余不计入（2026-12-19 故事板
    178 预算虚高事故，见 ScriptDurationRateConstants.STAGE_DIRECTION_MARKERS）。
    整篇零匹配时返回空串，由调用方决定回退口径。
    """
    parts: List[str] = []
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line[0] in "[【#" or line.startswith("场景编号"):
            continue
        if _DIALOGUE_PAREN_WRAPPED_RE.match(line):
            continue
        if _DIALOGUE_HEADER_KEYWORD_RE.match(line):
            continue
        is_stage_direction = line[0] in _DIALOGUE_STAGE_DIRECTION_MARKERS
        colon_positions = [
            pos for pos in (line.find(":"), line.find("：")) if pos >= 0
        ]
        if colon_positions:
            body = line[min(colon_positions) + 1:].strip()
            if body:
                parts.append(body)
            continue
        quoted = [q for q in _DIALOGUE_QUOTED_RE.findall(line) if q.strip()]
        if quoted:
            parts.extend(quoted)
        elif not is_stage_direction:
            parts.append(line)
    return "\n".join(parts)


def estimate_script_dialogue_seconds(text: str) -> float:
    """估算剧本台词（对白/旁白）朗读时长（秒），启发式行过滤兜底口径。

    整篇零匹配时回退 estimate_script_duration_seconds（整篇估算）。
    与前端 web/js/storyboard/render.js、web/js/script_node.js 中的
    estimateScriptDurationSeconds 保持同一套规则（修改时三处同步）。
    """
    dialogue_text = extract_script_dialogue_text(text)
    if not dialogue_text.strip():
        return estimate_script_duration_seconds(text)
    chars = [ch for ch in dialogue_text if not ch.isspace()]
    rate = _script_duration_rate_per_second(dialogue_text)
    return round(max(ScriptSplitConstants.SCRIPT_DURATION_MIN_SECONDS, len(chars) / rate), 1)


def compute_shot_dialogue_seconds(shot: Dict[str, Any]) -> float:
    """按结构化 dialogue 估算单镜头台词朗读时长（秒）。

    拼接 dialogue[*].text 的非空白字符 ÷ 混合速率；异常/无对白返回 0.0。
    """
    try:
        dialogue = shot.get("dialogue")
        if not isinstance(dialogue, list):
            return 0.0
        text = "".join(
            str(item.get("text") or "")
            for item in dialogue
            if isinstance(item, dict)
        )
        chars = [ch for ch in text if not ch.isspace()]
        if not chars:
            return 0.0
        return len(chars) / _script_duration_rate_per_second(text)
    except Exception:
        return 0.0


def apply_dialogue_matched_shot_durations(parsed_data: Dict[str, Any]) -> int:
    """把有对白镜头的时长锚定到台词朗读时长，返回锚定的镜头数。

    有台词镜头：duration = round(max(台词秒数, SCRIPT_DURATION_DIALOGUE_SHOT_MIN_SECONDS), 1)；
    无对白镜头保留 LLM 预估，不动。
    """
    floor = float(ScriptSplitConstants.SCRIPT_DURATION_DIALOGUE_SHOT_MIN_SECONDS)
    matched = 0
    for group in parsed_data.get("shot_groups") or []:
        if not isinstance(group, dict):
            continue
        for shot in group.get("shots") or []:
            if not isinstance(shot, dict):
                continue
            seconds = compute_shot_dialogue_seconds(shot)
            if seconds <= 0:
                continue
            shot["duration"] = round(max(seconds, floor), 1)
            matched += 1
    return matched


# ---- 剧本自述标注总时长（最高优先级口径，与前端两处 JS 同规则，三处同步）----
# 关键词 + 数字 + 单位：「时长：30秒」「总时长 90s」「预计1分钟」「片长： 2 min」；
# 数字前允许「约/大约/大概/近」、单位后允许「左右/上下」近似修饰：
# 「片长：约3分钟」「总时长45秒左右」（线上事故：约字挡住匹配致 declared 口径丢失）
_DECLARED_DURATION_KEYWORD_RE = re.compile(
    r"(?:预计时长|总时长|成片时长|片长|时长|预计)\s*[:：]?\s*"
    r"(?:约|大约|大概|近)?\s*"
    r"(\d+(?:\.\d+)?)\s*(分钟|分鐘|minutes?|mins?|秒鐘|秒钟|秒|s)(?:左右|上下)?",
    re.IGNORECASE,
)
# 括号包裹的纯时长标注：「（30秒）」「(1.5分钟)」「（约3分钟）」（括号内只有
# 可选近似修饰 + 数字 + 单位 + 可选左右/上下后缀）
_DECLARED_DURATION_PAREN_RE = re.compile(
    r"[（(]\s*(?:约|大约|大概|近)?\s*(\d+(?:\.\d+)?)\s*"
    r"(分钟|分鐘|minutes?|mins?|秒鐘|秒钟|秒|s)(?:左右|上下)?\s*[）)]",
    re.IGNORECASE,
)
_DECLARED_DURATION_MINUTE_UNITS = {"分钟", "分鐘", "minute", "minutes", "min", "mins"}


def extract_script_declared_duration_seconds(text: str) -> Optional[float]:
    """从剧本文本中提取自述的预计总时长（秒），无标注返回 None。

    识别「时长/预计时长/总时长/成片时长/片长/预计」关键词后接的
    N秒/N分钟/N s/N min，以及括号包裹的（N秒）/（N分钟）；数字前后的
    「约/大约/大概/近」「左右/上下」近似修饰不影响识别；分钟换算为秒；
    取文本中第一个有效匹配。结果须落在
    SCRIPT_DURATION_DECLARED_MIN/MAX_SECONDS 区间内，否则视为误识别。
    正文/台词里的时间描述（如「他等了30秒」）无关键词引导，不会命中。
    """
    if not text:
        return None
    best: Optional[Tuple[int, float]] = None
    for pattern in (_DECLARED_DURATION_KEYWORD_RE, _DECLARED_DURATION_PAREN_RE):
        for match in pattern.finditer(text):
            try:
                value = float(match.group(1))
            except (TypeError, ValueError):
                continue
            seconds = (
                value * 60
                if match.group(2).lower() in _DECLARED_DURATION_MINUTE_UNITS
                else value
            )
            if not (
                ScriptSplitConstants.SCRIPT_DURATION_DECLARED_MIN_SECONDS
                <= seconds
                <= ScriptSplitConstants.SCRIPT_DURATION_DECLARED_MAX_SECONDS
            ):
                continue
            if best is None or match.start() < best[0]:
                best = (match.start(), seconds)
            break  # 每个模式只取第一个有效匹配，再按文本位置取更早者
    return best[1] if best else None


def compute_total_duration_target_seconds(
    script_content: str,
    dialogue_seconds_total: float,
    multiplier: float,
    declared_duration_seconds: Optional[float] = None,
) -> Tuple[float, str]:
    """计算总时长归一化目标（秒）与口径来源。

    优先级：
    1. 剧本自述标注总时长（"declared"）→ 倍率 × 标注秒数
       （标注本身就是成片总时长，不再除以对白占比）；
    2. 拆分产出的结构化对白总时长 > 0 → 倍率 × 台词总时长 ÷ 对白占比（"shots"）；
    3. 启发式从剧本提取到台词 → 倍率 × 启发式台词时长 ÷ 对白占比（"heuristic"）；
    4. 仍无台词 → 倍率 × 剧本基准时长（旧口径，"full_text"）。
    """
    if declared_duration_seconds and declared_duration_seconds > 0:
        return round(multiplier * declared_duration_seconds, 1), "declared"
    share = float(ScriptSplitConstants.TOTAL_DURATION_DIALOGUE_SHARE)
    if dialogue_seconds_total > 0:
        return round(multiplier * dialogue_seconds_total / share, 1), "shots"
    dialogue_text = extract_script_dialogue_text(script_content)
    dialogue_chars = [ch for ch in dialogue_text if not ch.isspace()]
    if dialogue_chars:
        seconds = len(dialogue_chars) / _script_duration_rate_per_second(dialogue_text)
        return round(multiplier * seconds / share, 1), "heuristic"
    estimated = estimate_script_duration_seconds(script_content)
    return round(estimated * multiplier, 1), "full_text"


def compute_segment_content_seconds(
    script_content: str,
    segment_content: str,
    dialogue_chars: Optional[int] = None,
) -> float:
    """段内容量的 1 倍口径估算（秒）：段台词字数 ÷ 混合速率 ÷ 对白占比。

    dialogue_chars 为 None 时启发式从段文本过滤台词行；段无台词
    （dialogue_chars<=0 或启发式零匹配）回退为段字符数 ÷ 速率。
    不含倍率与段预算下限，供标注时长口径下按内容量占比分摊总预算。
    """
    rate = _script_duration_rate_per_second(script_content)
    if dialogue_chars is None:
        dialogue_text = extract_script_dialogue_text(segment_content)
        dialogue_chars = len([ch for ch in dialogue_text if not ch.isspace()])
    if dialogue_chars > 0:
        share = float(ScriptSplitConstants.TOTAL_DURATION_DIALOGUE_SHARE)
        return dialogue_chars / rate / share
    chars = len([ch for ch in (segment_content or "") if not ch.isspace()])
    if chars <= 0:
        return 0.0
    return chars / rate


def compute_segment_duration_budget_seconds(
    script_content: str,
    segment_content: str,
    multiplier: float,
    dialogue_chars: Optional[int] = None,
) -> float:
    """计算单段的目标分镜时长预算（秒）。

    台词锚定口径：每段预算 = 倍率 × 段内容量（compute_segment_content_seconds）。
    段台词字数由 engine 从阶段一规划的 dialogue_text 提炼传入：
    - dialogue_chars > 0 → 按台词锚定公式；
    - dialogue_chars 为 None（规划未输出该字段，如企业版自定义提示词）
      → 启发式从段文本过滤台词行后按台词锚定公式；
    - dialogue_chars <= 0（规划明确该段无台词）或启发式也匹配不到台词
      → 回退旧公式（倍率 × 段字符数 ÷ 速率）。
    段下限 TOTAL_DURATION_SEGMENT_BUDGET_MIN_SECONDS 不变。
    """
    if multiplier <= 0:
        return 0.0
    content_seconds = compute_segment_content_seconds(
        script_content, segment_content, dialogue_chars)
    if content_seconds <= 0:
        return 0.0
    budget = multiplier * content_seconds
    return round(max(ScriptSplitConstants.TOTAL_DURATION_SEGMENT_BUDGET_MIN_SECONDS, budget), 1)


def compute_segment_declared_budget_seconds(
    declared_seconds: float,
    multiplier: float,
    segment_content_seconds: float,
    total_content_seconds: float,
) -> float:
    """标注总时长口径的段预算：倍率 × 标注秒数 × 段内容量占比。

    各段预算之和 ≈ 倍率 × 标注秒数（段下限
    TOTAL_DURATION_SEGMENT_BUDGET_MIN_SECONDS 托底导致的轻微超出属预期）。
    段内容量为 0 时返回 0.0（与空段旧口径一致）。
    """
    if multiplier <= 0 or declared_seconds <= 0:
        return 0.0
    if segment_content_seconds <= 0 or total_content_seconds <= 0:
        return 0.0
    budget = multiplier * declared_seconds * segment_content_seconds / total_content_seconds
    return round(max(ScriptSplitConstants.TOTAL_DURATION_SEGMENT_BUDGET_MIN_SECONDS, budget), 1)


def _merge_shot_into(target: Dict[str, Any], absorbed: Dict[str, Any]) -> None:
    """把 absorbed 镜头并入 target 镜头（总分镜超限时的兜底合并）。

    - duration 取两者最大值（对白/动作在合并镜头内仍需完整呈现，
      取 max 而非求和以压缩总时长，被并镜头通常已被等比压缩过）
    - 视频侧文本（description/action/scene_detail）与 dialogue 追加合并，
      信息不丢失；首帧 opening_frame_description 保留 target 的起始帧
    - 机位/景别/叙事目的等单值字段保留 target 的
    """
    target["duration"] = max(
        _safe_float(target.get("duration", 0)),
        _safe_float(absorbed.get("duration", 0)),
    )
    for key in ("description", "action", "scene_detail"):
        a = str(target.get(key) or "").strip()
        b = str(absorbed.get(key) or "").strip()
        if b and b != a:
            target[key] = f"{a}；{b}" if a else b
    for key in ("dialogue", "characters_present", "props_present", "focus_character_ids"):
        a_list = target.get(key)
        b_list = absorbed.get(key)
        if isinstance(b_list, list) and b_list:
            if not isinstance(a_list, list):
                target[key] = list(b_list)
            else:
                seen = {json.dumps(x, ensure_ascii=False, sort_keys=True) for x in a_list}
                target[key] = a_list + [x for x in b_list
                                        if json.dumps(x, ensure_ascii=False, sort_keys=True) not in seen]


def enforce_total_duration_limit(
    parsed_data: Dict[str, Any],
    target_seconds: float,
    max_shot_seconds: Optional[float] = None,
) -> Dict[str, Any]:
    """把全部分镜总时长双向归一到 target_seconds×(1±容差) 内（确定性兜底）。

    在 reorganize_shot_groups 之前、renumber_global 之前调用：
    1. 总时长在容差区间内 → 不干预
    2. 超上限 → 按比例压缩每镜头时长（单镜头下限 = max(TOTAL_DURATION_SHOT_MIN_SECONDS,
       该镜头台词朗读秒数)，台词必须念完）；压缩后仍超限（镜头过多触发下限）→
       逐个把全局最短镜头并入同组相邻镜头（合并后 duration 取 max），直到达标或
       无可合并镜头；因台词下限压不到目标时接受超出，报告
       dialogue_floor_exceeded_seconds
    3. 低于下限（LLM 拆得比目标短，如 2 倍节奏）→ 按比例放大每镜头时长；
       放大后单镜头超过 max_shot_seconds（engine 传放大上限常量
       TOTAL_DURATION_SHOT_EXPAND_MAX_SECONDS=10s：增加总时长靠增加镜头数
       而非拉长单镜头）时截断，保证后续 reorganize_shot_groups 能按组上限
       重新拆组；镜头数不足、全顶上限仍低于下限时接受差额并写入
       shortfall_seconds（镜头数量只能靠 LLM 拆出，prompt 预算块会给出
       建议镜头数区间引导）

    归一化必须先于 reorganize_shot_groups：放大后组内总时长会超组上限，
    由 reorganize 拆组恢复；压缩只减时长不会破坏组上限。
    返回报告 dict（含 direction/total_before/total_after/merged_shots 等）
    写入 parsed_data["metadata"]["total_duration_control"]。
    """
    report: Dict[str, Any] = {
        "target_seconds": round(float(target_seconds), 1),
        "applied": False,
        "direction": "none",
        "scaled": False,
        "merged_shots": 0,
        "shot_max_capped": 0,
    }
    groups = parsed_data.get("shot_groups") or []
    shots = [s for g in groups for s in (g.get("shots") or [])]
    total_before = sum(_safe_float(s.get("duration", 0)) for s in shots)
    report["total_before"] = round(total_before, 1)
    if target_seconds <= 0 or not shots:
        report["total_after"] = round(total_before, 1)
        return report
    tolerance = ScriptSplitConstants.TOTAL_DURATION_TOLERANCE
    cap = float(target_seconds) * (1 + tolerance)
    floor = float(target_seconds) * (1 - tolerance)
    if floor <= total_before <= cap:
        report["total_after"] = round(total_before, 1)
        return report

    report["applied"] = True
    min_shot = float(ScriptSplitConstants.TOTAL_DURATION_SHOT_MIN_SECONDS)
    shot_cap = float(max_shot_seconds) if max_shot_seconds and max_shot_seconds > 0 else None

    if total_before > cap:
        report["direction"] = "compress"
        # 等比压缩（单镜头下限保护；有对白的镜头不得低于其台词朗读时长，
        # 否则台词念不完）
        scale = float(target_seconds) / total_before
        for s in shots:
            shot_floor = max(min_shot, compute_shot_dialogue_seconds(s))
            s["duration"] = round(max(shot_floor, _safe_float(s.get("duration", 0)) * scale), 1)
        report["scaled"] = True
        total = sum(_safe_float(s.get("duration", 0)) for s in shots)
        if total <= cap:
            report["total_after"] = round(total, 1)
            parsed_data["total_duration"] = int(round(total))
            return report

        # 第二步：仍超限说明镜头数量过多（大量镜头触到下限）。
        # 逐个把全局最短镜头并入同组相邻镜头，duration 取 max，
        # 每次迭代减少 min(d) 的总时长并减少一个镜头。
        for _ in range(ScriptSplitConstants.TOTAL_DURATION_MERGE_MAX_ITERATIONS):
            shortest = None
            for g in groups:
                g_shots = g.get("shots") or []
                for idx, s in enumerate(g_shots):
                    if len(g_shots) < 2:
                        continue
                    d = _safe_float(s.get("duration", 0))
                    if shortest is None or d < shortest[0]:
                        shortest = (d, g, g_shots, idx)
            if shortest is None:
                break
            _, g, g_shots, idx = shortest
            if idx > 0:
                target_shot, absorbed = g_shots[idx - 1], g_shots[idx]
            else:
                target_shot, absorbed = g_shots[idx], g_shots[idx + 1]
            _merge_shot_into(target_shot, absorbed)
            g_shots.remove(absorbed)
            report["merged_shots"] += 1
            total -= shortest[0]
            if total <= cap:
                break

        # 清理空组并重算总时长
        parsed_data["shot_groups"] = [g for g in groups if g.get("shots")]
        shots = [s for g in parsed_data["shot_groups"] for s in (g.get("shots") or [])]
        total = sum(_safe_float(s.get("duration", 0)) for s in shots)
        dialogue_floor_sum = sum(
            max(min_shot, compute_shot_dialogue_seconds(s)) for s in shots
        )
        if total > cap:
            # 台词朗读下限导致压不到目标：接受超出并上报差额（台词必须念完）
            if dialogue_floor_sum > cap:
                report["dialogue_floor_exceeded_seconds"] = round(total - cap, 1)
        elif dialogue_floor_sum > total:
            # 合并把卡片总时长压进容差，但 duration 取 max、台词按 JSON 去重追加：
            # 只有「台词下限仍大于当前 total」才是假达标（配音会把成片顶回去）。
            # 台词略超 target 但已被 total 覆盖、且 total 在容差内 → 真达标，不报。
            # 上报「下限 − 当前 total」，禁止负数（线上事故：floor_sum=346.3s）。
            report["dialogue_floor_exceeded_seconds"] = round(
                max(0.0, dialogue_floor_sum - total), 1)

        report["total_after"] = round(total, 1)
        parsed_data["total_duration"] = int(round(total))
        return report

    # 放大方向：等比放大到目标，单镜头上限截断（超上限会让随后的
    # reorganize_shot_groups 无法拆组恢复组内时长约束）。截断产生缺口时，
    # 迭代把缺口按比例再分配给未顶格的镜头（水床补齐），直到总时长进入
    # 容差下限、或全部镜头顶格（镜头数不足，无法凭空增加镜头）。
    report["direction"] = "expand"
    report["scaled"] = True
    if shot_cap is not None:
        # 预截断：LLM 输出本身超上限的镜头先压到上限
        for s in shots:
            d = _safe_float(s.get("duration", 0))
            if d > shot_cap:
                s["duration"] = round(shot_cap, 1)
    for _ in range(ScriptSplitConstants.TOTAL_DURATION_EXPAND_MAX_ITERATIONS):
        total = sum(_safe_float(s.get("duration", 0)) for s in shots)
        if total >= floor:
            break
        scale_i = float(target_seconds) / total
        changed = False
        for s in shots:
            d = _safe_float(s.get("duration", 0))
            if shot_cap is not None and d >= shot_cap - 0.05:
                continue
            new_d = d * scale_i
            if shot_cap is not None and new_d >= shot_cap:
                new_d = shot_cap
            s["duration"] = round(new_d, 1)
            changed = True
        if not changed:
            break
    if shot_cap is not None:
        report["shot_max_capped"] = sum(
            1 for s in shots if _safe_float(s.get("duration", 0)) >= shot_cap - 0.05)
    total = sum(_safe_float(s.get("duration", 0)) for s in shots)
    report["total_after"] = round(total, 1)
    report["shortfall_seconds"] = round(max(0.0, floor - total), 1)
    parsed_data["total_duration"] = int(round(total))
    return report


JSON_FORMAT_EXAMPLE = """{
  "script_title": "剧本标题",
  "total_duration": 总时长（秒）,
  "characters": [
    {
      "id": "char_001",
      "name": "人物名称",
      "character_db_id": 123,
      "role": "主角/配角/群演",
      "description": "外貌和特征描述",
      "gender": "男/女",
      "age_range": "年龄范围"
    }
  ],
  "locations": [
    {
      "id": "loc_001",
      "name": "场景名称",
      "parent_id": null,
      "location_db_id": 123,
      "type": "室内/室外",
      "description": "场景详细描述（必须非常详细，包括环境布局、物品摆设、光线、色调等；**只写无人环境**——严禁写任何人物、角色活动或人形身影，场景参考图必须是无人的纯环境空镜，人物与剧情活动属于角色和分镜字段）",
      "atmosphere": "氛围（只写光线、色调与情绪，不写任何人物）",
      "environment_sound": "环境音描述（如'街道车辆声、雨滴声'）",
      "background_music": "背景音乐描述（如'轻快的爵士乐'）",
      "level": 0
    },
    {
      "id": "loc_002",
      "name": "子场景名称",
      "parent_id": "loc_001",
      "location_db_id": null,
      "type": "室内/室外",
      "description": "子场景详细描述（只写无人环境，严禁写任何人物或角色活动）",
      "atmosphere": "氛围（只写光线、色调与情绪，不写任何人物）",
      "environment_sound": "环境音描述",
      "background_music": "背景音乐描述",
      "level": 1
    }
  ],
  "props": [
    {
      "id": "prop_001",
      "name": "道具名称",
      "props_db_id": 456,
      "description": "道具详细描述（包括外观、材质、用途等）",
      "category": "道具类别（如'武器'、'工具'、'饰品'等）"
    },
    {
      "id": "prop_002",
      "name": "新道具名称",
      "props_db_id": null,
      "description": "新道具详细描述",
      "category": "道具类别"
    }
  ],
  "spatial_world": {
    "space_units": [
      {
        "space_unit_id": "space_prop_001_cabin",
        "name": "泡泡蒸汽车驾驶室",
        "owner_type": "prop",
        "owner_id": "prop_001",
        "location_ids": ["loc_001", "loc_002"],
        "coordinate_frame": {
          "frame_id": "frame_prop_001_cabin",
          "origin": "驾驶室中心",
          "axes": {
            "x_positive": "车辆自身右侧",
            "y_positive": "车辆自身前方",
            "z_positive": "上方"
          },
          "scale": "normalized_unit_box",
          "locked": true
        },
        "anchors": [
          {
            "anchor_id": "front_driver_seat",
            "label": "驾驶座",
            "position_3d": {"x": 0.55, "y": 0.45, "z": 0.25}
          },
          {
            "anchor_id": "front_passenger_seat",
            "label": "副驾驶座",
            "position_3d": {"x": -0.55, "y": 0.45, "z": 0.25}
          }
        ]
      },
      {
        "space_unit_id": "space_loc_002_syrup_trap",
        "name": "糖浆陷阱区域",
        "owner_type": "location",
        "owner_id": "loc_002",
        "location_ids": ["loc_002"],
        "coordinate_frame": {
          "frame_id": "frame_loc_002_syrup_trap",
          "origin": "糖浆陷阱区域中心",
          "axes": {
            "x_positive": "道路右侧",
            "y_positive": "道路前方",
            "z_positive": "上方"
          },
          "scale": "normalized_scene_box",
          "locked": true
        },
        "anchors": [
          {
            "anchor_id": "syrup_pool_center",
            "label": "糖浆池中心",
            "position_3d": {"x": 0, "y": 0, "z": 0}
          }
        ]
      }
    ]
  },
  "shot_groups": [
    {
      "group_id": "grp_001",
      "group_name": "开场镜头",
      "group_type": "蒙太奇组/递进组/因果组/对比组",
      "shots": [
        {
          "shot_id": "s001",
          "shot_number": 1,
          "duration": 5.0,
          "location_id": "loc_001",
          "time_of_day": "具体时间段（如'下午3点左右'、'傍晚日落时分'）",
          "weather": "天气（室外必填，室内填null）",
          "camera_angle": "平视/俯拍/仰拍/微俯拍/荷兰角",
          "shot_type": "远景/中景/近景/特写",
          "camera_movement": "固定/推进/拉远/跟随/摇移/升降",
          "presentation": "video（固定填 video：拆分不再自动产出对口型；对口型仅支持用户在分镜详情手动切换）",
          "presentation_reason": "呈现类型判定原因",
          "description": "本镜核心事件一两句（谁+做了什么；台词首选载体：若有对白在此逐字写出，如【【角色】】说：\\"台词原文\\"，台词引号内角色名保持纯文本、不加【【】】；涉及道具时用〖〖道具名〗〗格式。严禁与 action/scene_detail 重复同一动作节拍）",
          "opening_frame_description": "镜头起始画面的详细描述（用于AI生成首帧图像,必须详细到能让AI准确还原画面,包括：画面中所有在场角色（用【【角色名】】格式）的位置、姿态、表情或动作（固有外貌如发型/体型/标志服装不要写，交给角色库）；场景布局、物品摆放、光线方向和强度；构图信息如三分法、景深、视角等。涉及道具时用〖〖道具名〗〗格式；首帧可不写台词。只描述同一个定格瞬间的单幅画面，严禁先后多个画面或多个并列场景，否则会生成宫格图）",
          "scene_detail": "环境与画面变化（只写场景环境、氛围、光线与镜头过程中的画面变化；严禁复述 description/action 已有的角色动作与台词；涉及道具时用〖〖道具名〗〗格式）",
          "characters_present": ["char_001"],
          "focus_character_ids": ["char_001"],
          "character_appearance_changes": [
            {
              "character_id": "char_001",
              "label": "晚礼服",
              "description": "换上深蓝色露肩晚礼服，头发盘起，佩戴珍珠耳环",
              "revert": false
            }
          ],
          "props_present": ["prop_001"],
          "dialogue": [
            {
              "character_id": "char_001",
              "character_name": "【【人物名称】】",
              "text": "对话内容（完整原文，须与 description/action 中引用的台词一致；台词文本内出现的角色名保持纯文本，不要加【【】】）"
            }
          ],
          "action": "角色动作节拍（按发生顺序写每个在场角色的动作、反应与位置变化，是动作最细一层；台词若未写在 description 则在此逐字写出，全文同一句台词只写这一处；台词引号内角色名保持纯文本；涉及道具时用〖〖道具名〗〗格式）",
          "mood": "情绪氛围",
          "environment_sound": "环境音（场景中的自然声音，如脚步声、车辆声等）",
          "background_music": "背景音乐（配乐，如钢琴曲、爵士乐等）",
          "narrative_purpose": "建立/推进/揭示/强调/过渡/情绪/反射：具体说明该镜头通过什么可见动作、构图、声音或转场完成叙事功能",
          "difficulty": "易/中/难",
          "difficulty_reason": "难度判定依据（一句话，综合人物数量/动作/时长/道具/镜头运动）",
          "spatial_layout": {
            "schema_version": 2,
            "space_unit_refs": ["space_prop_001_cabin"],
            "camera_pose": {
              "space_unit_id": "space_prop_001_cabin",
              "eye": {"x": 0.0, "y": -0.8, "z": 0.6},
              "target": {"x": 0.3, "y": 0.45, "z": 0.35},
              "up": {"x": 0, "y": 0, "z": 1},
              "fov": "medium"
            },
            "camera_anchor": {
              "description": "从车外左侧车窗外向车内拍摄，机位位于【【奶酪_Cheese】】的左前方约30度，隔着车窗玻璃观察车内",
              "camera_position": "车外左侧车窗外",
              "shooting_direction": "穿过左侧车窗向车内驾驶台方向拍摄",
              "relative_to_character": {
                "character_id": "char_001",
                "name": "奶酪_Cheese",
                "orbit_degrees": -30,
                "distance_m": 2.5,
                "eye_height_m": 1.4
              },
              "view_direction": "left_to_right",
              "screen_axis_mapping": {
                "container_left": "screen_left",
                "container_right": "screen_right",
                "container_front": "screen_depth_front",
                "container_rear": "screen_depth_back"
              },
              "screen_composition": "【【奶酪_Cheese】】位于画面左侧并贴近左侧车窗玻璃，【【奶昔_Milkshake】】位于画面右侧驾驶座，二者之间可见驾驶台和拉杆"
            },
            "location_path": [
              {
                "location_id": "loc_001",
                "location_db_id": 123,
                "name": "真实场景名称",
                "role": "current_scene"
              }
            ],
            "containers": [
              {
                "container_type": "prop",
                "prop_id": "prop_001",
                "props_db_id": 456,
                "name": "真实道具名称",
                "area": "容器内区域，如驾驶室",
                "position_in_location": "该容器在当前场景中的位置",
                "slots": [
                  {
                    "space_unit_id": "space_prop_001_cabin",
                    "anchor_id": "front_passenger_seat",
                    "slot_id": "front_left_seat",
                    "slot": "驾驶室左侧座位",
                    "position_3d": {"x": -0.55, "y": 0.45, "z": 0.25},
                    "physical_position": {
                      "row": "front",
                      "side": "vehicle_left",
                      "basis": "container_forward_direction"
                    },
                    "position_basis": "physical_slot",
                    "screen_position": "画面左侧",
                    "occupant_type": "character",
                    "character_id": "char_001",
                    "character_db_id": 789,
                    "name": "角色名",
                    "pose": "当前镜头姿态或动作",
                    "visibility": "visible/partial/offscreen/occluded",
                    "framing_role": "primary_subject/secondary_continuity/background/offscreen_continuity"
                  }
                ]
              }
            ],
            "loose_positions": [],
            "continuity": {
              "unchanged_slots": [],
              "changed_positions": [
                {
                  "character_id": "char_002",
                  "from_container_id": "prop_001",
                  "from_slot": "副驾驶座",
                  "to_container_id": null,
                  "to_slot": null,
                  "change_type": "moved_slot/entered_container/left_container/exited_scene/entered_scene",
                  "reason": "真实空间变化原因；如果只是近景裁切导致看不见，不要写 changed_positions"
                }
              ],
              "notes": "说明与前一分镜的位置延续或变化"
            }
          },
          "audio_notes": "音频备注"
        },
        {
          "shot_id": "s002",
          "shot_number": 2,
          "duration": 4.0,
          "location_id": "loc_001",
          "time_of_day": "具体时间段",
          "weather": "天气",
          "camera_angle": "平视",
          "shot_type": "中景",
          "camera_movement": "推进",
          "description": "第二个镜头描述",
          "opening_frame_description": "第二个镜头起始画面详细描述",
          "scene_detail": "第二个镜头场景详细描述",
          "characters_present": ["char_001"],
          "dialogue": [],
          "action": "动作描述",
          "mood": "情绪氛围",
          "environment_sound": "环境音",
          "background_music": "背景音乐",
          "narrative_purpose": "推进：通过角色递出关键道具的可见动作，让观众获得下一步信息",
          "difficulty": "中",
          "difficulty_reason": "两人互动递接关键道具，含简单镜头运动",
          "audio_notes": "音频备注"
        }
      ]
    }
  ],
  "metadata": {
    "created_at": "创建时间",
    "default_shot_duration": 15,
    "total_shots": 分镜总数,
    "total_characters": 人物总数,
    "total_locations": 场景总数,
    "genre": "类型",
    "style": "风格"
  }
}"""

# 效果模式且开 3D 时，往 JSON 输出示例的两个示例镜头里各补一行 three_scene_code。
# 示例是模型判断「必须输出哪些字段」的主要依据——system prompt 与示例此前都不含
# 该字段，「每镜必须输出」只在 three.js 代码条款里说过一次（2026-11-24 故事板 18
# 分镜 6/7/8：某段整段漏写后被强制采用）。示例代码不带 makeStage：无世界时摆布景
# 由代码条款第 1 条要求，有权威世界时禁止重摆，这一行在两种情形下都成立。
# 机位必须在角色脸前（环位 |角| ≤ 67.5°，2026-11-28）：旧示例机位都在角色背后
# （ring_degrees 实算 -145.8°/173.7°），示例被逐字模仿，「声明正前方落地背位」
# 的全库反转率约五成（真机板24 分镜2/3/5/7，调查数据 temp/_invest_facing/）。
async def parse_script_to_shots(
    script_content: str,
    max_group_duration: int = 15,
    world_id: Optional[int] = None,
    model: Optional[str] = None,
    temperature: float = 0.7,
    force_medium_shot: bool = False,
    no_bg_music: bool = False,
    split_multi_dialogue: bool = False,
    language: Optional[str] = None,
    dialogue_language: Optional[str] = None,
    prompt_language: Optional[str] = None,
    auth_token: Optional[str] = None,
    vendor_id: Optional[int] = None,
    model_id: Optional[int] = None,
    enable_thinking: bool = False,
    thinking_effort: str = "medium",
    previous_parsed_result: Optional[Dict[str, Any]] = None,
    qc_feedback: Optional[Any] = None,
    # 分段拆分支持（见 docs/script/script_parser_incremental_split_design.md §7.2）
    # 不传时行为与原调用完全一致；传入后约束模型只为当前分段生成分镜。
    segment_context: Optional[Dict[str, Any]] = None,
    # 拆分任务创建时由服务端生成的角色库不可变快照；传入后禁止在段内重新读库。
    character_contract: Optional[Dict[str, Any]] = None,
    # strict_json=True 时禁用末尾补括号修复，解析失败直接交给调用方重试。
    # 默认 False 保留兼容能力，但补全成功后不再提前 return，会继续走完整后处理。
    strict_json: bool = False,
    # 用于加载用户自定义 script-parser skill（system prompt）；None 则用文件系统默认
    user_id: Optional[int] = None,
    # 开启后要求模型输出 shot.character_appearance_changes（角色形象持续变化标记），
    # 供发布阶段自动生成角色变体参考图（见 docs/storyboard/script_split_character_variant.md）
    enable_character_appearance_changes: bool = False,
    # 本段分镜总时长预算（秒）：总分镜时长控制开启时由 engine 按段字符占比
    # 下发（见 docs/script/script_split_total_duration_control.md）；None 不限制
    duration_budget: Optional[float] = None,
    # 故事板拆分：first_last_frame | multi_reference。参考生时尽量把单镜拉满上限。
    video_gen_mode: Optional[str] = None,
    max_shot_duration: Optional[float] = None,
) -> Dict[str, Any]:
    """
    将剧本内容解析为结构化的人物、场景和分镜数据
    
    Args:
        script_content: 剧本文本内容
        max_group_duration: 每个镜头组的最大时长（秒），默认15秒
        world_id: 世界ID，用于获取数据库中的场景列表进行关联匹配
        model: 使用的LLM模型，默认使用配置文件中的模型
        temperature: 温度参数，控制创意性，默认0.7
        force_medium_shot: 是否强制对话内容使用中景(半身像)，默认False
        no_bg_music: 是否不生成背景音乐，默认False
        split_multi_dialogue: 是否将多人对话镜头拆分为单人对话镜头，默认False
        language: 解析结果输出语言（如'中文'、'English'、'Deutsch'等），为空则默认中文（兼容旧版，新版优先使用dialogue_language和prompt_language）
        dialogue_language: 对话文本输出语言（dialogue.text等），为空则回退到language
        prompt_language: 描述性文本输出语言（description、action等），为空则回退到language
        auth_token: 认证token
        vendor_id: 商家ID
        model_id: 模型ID
        previous_parsed_result: 质检失败后的上一轮完整拆分 JSON（可选）
        qc_feedback: 质检报告（QcReport / dict / 文本），注入重拆要求（可选）
        user_id: 用户 ID，用于加载自定义 script-parser skill 作为 system prompt（可选）
        duration_budget: 本段分镜总时长预算（秒），None 表示不限制（可选）
    
    Returns:
        包含characters、locations、shots的结构化数据字典
    
    Raises:
        Exception: 当API调用失败或JSON解析失败时
    """
    try:
        # 创建日志目录（仅在启用日志时）
        from pathlib import Path
        from datetime import datetime
        import logging
        
        logger = logging.getLogger(__name__)
        
        if ENABLE_SCRIPT_PARSER_LOGGING:
            log_dir = Path(ScriptParserConstants.DIAGNOSTIC_LOG_DIR)
            await asyncio.to_thread(log_dir.mkdir, parents=True, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        else:
            log_dir = None
            timestamp = None

        # 获取数据库中的场景列表（如果提供了world_id）
        db_locations_text = ""
        db_locations = []
        if world_id is not None:
            try:
                from model.location import LocationModel
                logger.info(f"Attempting to load locations for world_id: {world_id}")
                db_locations = await asyncio.to_thread(
                    LocationModel.get_tree_by_world,
                    world_id,
                    20,
                )
                logger.info(f"Loaded {len(db_locations) if db_locations else 0} top-level locations from database")

                if db_locations:
                    # 将场景列表格式化为文本
                    def format_location_tree(locations, indent=0):
                        result = []
                        for loc in locations:
                            prefix = "  " * indent
                            result.append(f"{prefix}- ID: {loc['id']}, 名称: {loc['name']}, 描述: {loc.get('description', '无')}")
                            if loc.get('children'):
                                result.extend(format_location_tree(loc['children'], indent + 1))
                        return result
                    
                    location_lines = format_location_tree(db_locations)
                    db_locations_text = f"""

**【硬性前提·禁止假设世界资产为空】**
- 严禁在思考中假设或声称"世界资产为空""没有预置世界资产""这是独立剧本无预置资产"。世界已有场景严格以下方【数据库已有场景列表】为准。
- 剧本中出现的每个地点，必须先在下方列表中按"名称+描述语义相似"查找匹配项并复用其 location_db_id。
- 列表里没有的新地点：优先挂到列表中语义相关的已有顶层作为子场景（parent_id 指向已有顶层的内部 loc_xxx）；只有确实找不到合适父场景时，才作为 parent_id=null 的新顶层场景登记。

**【数据库已有场景列表】**
以下是数据库中已存在的场景（最多20个），如果剧本中的场景与数据库中的场景相同或相似，请在返回的location对象中设置location_db_id字段为对应的数据库场景ID：

{chr(10).join(location_lines)}

**【重要警告】关于location_db_id与parent_id：**
- 如果剧本中的场景与上述数据库场景匹配，请设置location_db_id为数据库场景的ID（必须是上面列表中实际存在的ID）
- **已设置真实 location_db_id 时：以数据库该行为唯一真源**——name 用库中名称；parent_id 必须与库中父子一致（树形缩进表示父子；顶层场景 parent_id=null）
- **禁止**在已绑定 location_db_id 后，凭剧情把顶层场景改写成某大厅/走廊的子场景，或改挂到错误父场景
- **禁止因时间不同复制场景**：同一物理地点（如前台、大堂）在剧本中出现「深夜/白天/次日」等不同时间，仍必须复用库中已有场景或本输出中已登记的同一 location；**不要**创建「前台（深夜版）」这类时间变体子场景，**也不要给场景名加下划线/连接符/括号等时段后缀**（`现代客厅_夜晚`、`大堂-深夜` 都违规，必须去掉后缀归并为 `现代客厅`/`大堂`）。时间只写在分镜字段（time_of_day、画面描述、氛围）里
- 如果剧本中的场景是新场景，不在数据库中，则location_db_id必须设置为null；优先把 parent_id 指向本输出中已有的合法父场景（已有顶层）内部 id，确实找不到合适父场景时才留空（parent_id=null）作为新顶层登记
- 匹配时要考虑场景名称和描述的相似性，不需要完全一致（**匹配地点本身，忽略时间后缀**）
- **严禁编造或随意填写不存在的location_db_id！如果不确定是否匹配，必须设置为null**
- **只能使用上面列表中显示的ID，不能使用其他任何数字**
"""
                    logger.info(f"Generated db_locations_text with {len(location_lines)} location entries")
                else:
                    logger.warning(f"No locations found for world_id: {world_id}")
            except Exception as e:
                logger.error(f"Failed to load database locations: {e}", exc_info=True)
        
        # 获取数据库中的道具列表（如果提供了world_id）
        db_props_text = ""
        db_props = []
        if world_id is not None:
            try:
                from model.props import PropsModel
                logger.info(f"Attempting to load props for world_id: {world_id}")
                props_result = await asyncio.to_thread(
                    PropsModel.list_by_world,
                    world_id,
                    1,
                    50,
                )
                db_props = props_result.get('data', []) if props_result else []
                logger.info(f"Loaded {len(db_props)} props from database")

                if db_props:
                    # 将道具列表格式化为文本
                    props_lines = []
                    for prop in db_props:
                        props_lines.append(f"- ID: {prop['id']}, 名称: {prop['name']}, 描述: {prop.get('content', '无')}")
                    
                    db_props_text = f"""

**【数据库已有道具列表】**
以下是数据库中已存在的道具（最多50个），如果剧本中的道具与数据库中的道具相同或相似，请在返回的props对象中设置props_db_id字段为对应的数据库道具ID：

{chr(10).join(props_lines)}

**【重要警告】关于props_db_id字段：**
- 如果剧本中的道具与上述数据库道具匹配，请设置props_db_id为数据库道具的ID（必须是上面列表中实际存在的ID）
- 如果剧本中的道具是新道具，不在数据库中，则props_db_id必须设置为null
- 匹配时要考虑道具名称和描述的相似性，不需要完全一致
- **严禁编造或随意填写不存在的props_db_id！如果不确定是否匹配，必须设置为null**
- **只能使用上面列表中显示的ID，不能使用其他任何数字**
- **严禁在画面描述中添加数据库列表和原始剧本文本都没有出现的道具；这类道具不能放入props数组、props_present，也不能用〖〖〗〗标记**
"""
                    logger.info(f"Generated db_props_text with {len(props_lines)} props entries")
                else:
                    logger.warning(f"No props found for world_id: {world_id}")
            except Exception as e:
                logger.error(f"Failed to load database props: {e}", exc_info=True)

        # 获取数据库中的角色列表（如果提供了world_id）
        db_characters_text = ""
        if world_id is not None or character_contract is not None:
            try:
                from services.script_split_character_contract import (
                    build_character_contract_snapshot,
                    contract_to_parser_characters,
                )
                effective_contract = character_contract
                if effective_contract is None:
                    effective_contract = await asyncio.to_thread(
                        build_character_contract_snapshot,
                        world_id,
                    )
                db_characters = contract_to_parser_characters(effective_contract)
                logger.info(
                    "Loaded %d characters from immutable character contract for world_id=%s",
                    len(db_characters),
                    world_id,
                )

                if db_characters:
                    # 将角色列表格式化为文本
                    char_lines = []
                    for char in db_characters:
                        # 拼接角色的多个维度信息（身份/外貌/性格），让 LLM 对每个角色有更全面的认识，
                        # 减少因信息片面而漏写次要角色的情况
                        _parts = []
                        for _key, _label in (('identity', '身份'), ('appearance', '外貌'), ('personality', '性格')):
                            _val = char.get(_key)
                            if _val:
                                _parts.append(f"{_label}: {_val}")
                        char_desc = "；".join(_parts) if _parts else "无"
                        char_lines.append(f"- ID: {char['id']}, 名称: {char['name']}, 描述: {char_desc}")

                    db_characters_text = f"""

**【数据库已有角色列表】**
以下是数据库中已存在的完整角色快照，如果剧本中的角色与数据库中的角色相同或相似，请在返回的character对象中设置character_db_id字段为对应的数据库角色ID：

{chr(10).join(char_lines)}

**【重要警告】关于character_db_id字段：**
- 如果剧本中的角色与上述数据库角色匹配，请设置character_db_id为数据库角色的ID（必须是上面列表中实际存在的ID）
- 匹配数据库角色后，character.name 必须逐字使用列表中的完整名称；禁止省略下划线后的外文名、使用简称、翻译或自行改名
- 图片/视频提示词引用该角色时，必须逐字写成 `【【完整名称】】`；例如列表名称为 `奶昔_Milkshake`，只能写 `【【奶昔_Milkshake】】`，禁止写 `【【奶昔】】`
- 如果剧本中的角色是新角色，不在数据库中，则character_db_id必须设置为null
- 匹配时要考虑角色名称和描述的相似性，不需要完全一致
- **严禁编造或随意填写不存在的character_db_id！如果不确定是否匹配，必须设置为null**
- **只能使用上面列表中显示的ID，不能使用其他任何数字**
"""
                    logger.info(f"Generated db_characters_text with {len(char_lines)} character entries")
                else:
                    logger.warning(f"No characters found for world_id: {world_id}")
            except Exception as e:
                logger.error(f"Failed to load database characters: {e}", exc_info=True)

        # 角色形象变化检测指令（开启后发布阶段自动生成角色变体参考图）
        character_variant_text = ""
        if enable_character_appearance_changes:
            character_variant_text = f"""

**【角色形象变化检测（shot.character_appearance_changes 字段）】**
当剧本中某角色的形象发生**持续性可见变化**（换装、变身、盔甲/礼服等造型切换、化妆造型、受伤/淋湿等持续多个镜头的外观改变）时，系统会在发布分镜前为该角色自动生成新造型参考图。你需要在变化开始的镜头输出 character_appearance_changes 数组：
- 每个条目格式：{{"character_id": "char_xxx", "label": "不超过8字的简短标签", "description": "新造型的具体描述（服装/发型/配饰/身体外观变化，不含表情和动作）", "revert": false}}
- **只在变化开始的镜头输出一次**：同一造型的后续镜头不要重复输出该条目（系统会自动延续到后续镜头）
- **角色恢复原形象时**：在恢复开始的镜头输出 {{"character_id": "...", "label": "默认", "revert": true}}，后续镜头同样不要重复
- label 必须是简短稳定短语；同一种变化在全文中必须用完全相同的 label（如"晚礼服"、"战斗形态"），禁止写完整句子，禁止同一变化换用不同 label
- 只报告数据库已有角色（character_db_id 非空）；角色的临时动作（跑动、转身、挥手）、单镜头遮挡（打伞）不算形象变化，禁止输出
- 该镜头没有任何角色形象变化时，shot 中省略该字段或输出空数组 []
"""

        # 构建特殊要求文本
        special_requirements = ""
        logger.info(f"Script parser parameters - force_medium_shot: {force_medium_shot}, no_bg_music: {no_bg_music}, split_multi_dialogue: {split_multi_dialogue}, language: {language}, dialogue_language: {dialogue_language}, prompt_language: {prompt_language}")
        
        if force_medium_shot:
            special_requirements += """
**【对话镜头特殊要求】**
- **所有包含对话(dialogue)的镜头，shot_type禁止使用"全景"或"远景"**
- 对话镜头应该使用"近景"或"中景"，由你根据场景需要自动选择最合适的景别
- 近景：适合表现人物细腻的面部表情和情绪变化
- 中景：适合表现人物的肢体语言和半身动作，能够清楚看到人物的面部表情和上半身
- 这是为了避免sora在全景对话场景中效果不佳的问题
- **【关键】对话镜头的opening_frame_description必须在开头明确标注"近景："或"中景："，例如："中景：【【张三】】站在..."，不要使用"全景："或"远景："开头**

"""
        
        if no_bg_music:
            special_requirements += """
**【背景音乐特殊要求】**
- **所有shot节点的background_music字段必须设置为null或空字符串**
- 不要生成任何背景音乐描述
- 这是为了方便后期调音处理

"""
        
        if split_multi_dialogue:
            special_requirements += """
**【多人对话镜头拆分要求 - 极其重要】**
- **当一个镜头中有多个角色对话时（dialogue数组包含2个或以上角色），必须将该镜头拆分为多个单人对话镜头**

- **【核心规则 - 必须严格遵守】：**
  * **每个拆分后的镜头只能包含一个角色的对话**
  * **【焦点规则】每个镜头只能聚焦一个说话角色：`focus_character_ids` 只放该说话角色，`framing_role=primary_subject` 只给该角色**
  * **【空间连续性例外】非说话角色如果上一镜头已经在同一载具、房间、座位或空间关系中，且本镜头没有在 `spatial_layout.continuity.changed_positions` 声明真实空间变化，不能从 `spatial_layout` 中删除；应以 `secondary_continuity`、`background` 或 `offscreen_continuity` 保留**
  * **【正确做法】画面描述聚焦说话角色，但允许用弱化方式交代非说话角色：例如“画面边缘/背景中/模糊轮廓/肩部局部/镜头外仍在副驾驶位”。严禁把非说话角色写成发言主体或抢占画面主体**
  * **【禁止行为】严禁把非说话角色写成发言主体、动作主体或第二主角；但不要为了单人近景而让仍在场的角色凭空消失**
  * 按照对话顺序依次拆分，保持对话的连贯性
  * 每个拆分镜头的shot_type应该使用"近景"或"中景"，展现说话角色的面部表情
  * 每个拆分镜头的duration根据该角色台词长度合理分配（通常3-6秒）
  * characters_present数组默认包含说话角色；如果非说话角色在首帧中仍然可见或局部可见（visibility 为 visible/partial），也必须保留在 characters_present。若非说话角色完全因裁切到镜头外，则不放入 characters_present，但必须在 spatial_layout 中保留其 slot，并标记 visibility=offscreen、framing_role=offscreen_continuity。
  
- **【关键】遵守180度轴线原则，避免画面越轴：**
  * 假设两个角色A和B对话，建立一条虚拟的轴线连接两人
  * 摄像机必须始终保持在轴线的同一侧拍摄
  * 正确示例：角色A在画面左侧面向右，角色B在画面右侧面向左（正反打）
  * 错误示例：角色A和B都面向同一方向，或者位置关系突然颠倒
  * 在opening_frame_description中明确描述说话角色在画面中的位置和朝向；如非说话角色可见，只能作为空间连续性背景/边缘/局部信息简短描述
  
- **【拆分示例 - 正确做法】：**
  * 原镜头：中景，A和B在咖啡厅对话
    - dialogue: [{"character_id": "A", "text": "你好吗？"}, {"character_id": "B", "text": "我很好，谢谢"}]
    - opening_frame_description: "中景：【【A】】和【【B】】坐在咖啡厅..." ❌ 错误！
    
  * 拆分后（正确）：
    - 镜头1：中景，A说话
      - dialogue: [{"character_id": "A", "text": "你好吗？"}]
      - focus_character_ids: ["char_001"]  // 只有A是说话焦点
      - characters_present: ["char_001"]  // 如果B被构图裁切到镜头外，则只放可见的A
      - description: "【【A】】视线看向镜头外的对座，微笑着说：\\"你好吗？\\""  // 聚焦A，且视频提示词含完整台词
      - opening_frame_description: "中景：【【A】】坐在咖啡厅的座位上，身体微微前倾，双手放在桌上，面带微笑，眼神看向画面右侧（镜头外），嘴唇微动正在说话；对座的B仍在原座位但被当前构图裁切到镜头外"  ✓ 正确！A是焦点，B以镜头外空间连续性保留
      - spatial_layout: A的slot标记primary_subject；B的原slot继续保留，visibility=offscreen，framing_role=offscreen_continuity
      - scene_detail: "【【A】】在咖啡厅中说话，表情友好，仍朝向对座回应"  ✓ 正确！只让A成为动作主体
      - action: "【【A】】微笑着询问镜头外的对方：\\"你好吗？\\""  ✓ 正确！动作+完整台词
      
    - 镜头2：中景，B回应
      - dialogue: [{"character_id": "B", "text": "我很好，谢谢"}]
      - focus_character_ids: ["char_002"]  // 只有B是说话焦点
      - characters_present: ["char_002"]
      - description: "【【B】】视线看向镜头外的对座，点头回应：\\"我很好，谢谢\\""
      - opening_frame_description: "中景：【【B】】坐在咖啡厅的另一侧座位，身体放松靠在椅背上，双手交叉放在胸前，面带笑容，眼神看向画面左侧（镜头外），点头回应；对座的A仍在原座位但被当前构图裁切到镜头外"  ✓ 正确！B是焦点，A以镜头外空间连续性保留
      - spatial_layout: B的slot标记primary_subject；A的原slot继续保留，visibility=offscreen，framing_role=offscreen_continuity
      - scene_detail: "【【B】】在咖啡厅中回应，表情轻松愉快"
      - action: "【【B】】点头微笑着回答：\\"我很好，谢谢\\""

- **【错误示例 - 严禁这样做】：**
  * ❌ 错误1：opening_frame_description: "中景：【【A】】和【【B】】坐在咖啡厅，【【A】】正在说话..."
    - 问题：把A和B都写成同等画面主体，削弱了单人焦点
  * ❌ 错误2：scene_detail: "【【A】】对【【B】】说话，【【B】】在认真倾听"
    - 问题：把非说话角色B写成动作主体；应改为“A看向镜头外的对座说话”，B只在 spatial_layout 中保留空间位置
  * ❌ 错误3：description: "【【A】】和【【B】】在对话"
    - 问题：没有明确当前说话焦点
  * ❌ 错误4：focus_character_ids: ["char_001", "char_002"]
    - 问题：单人对话镜头包含了两个焦点/说话主体
  
- **【正确示例 - 应该这样做】：**
  * ✓ 正确1：opening_frame_description: "中景：【【A】】坐在咖啡厅，身体前倾，面带微笑看向镜头外右侧，正在说话"
    - 只描述A，通过"看向镜头外"暗示对方存在
  * ✓ 正确2：scene_detail: "【【B】】在咖啡厅中回应，表情轻松"
    - 只描述B的状态
  * ✓ 正确3：description: "【【A】】说：\\"你好吗？\\""
    - 只提一个说话焦点，且含完整台词（禁止只写"说话/回应"而无原文）
  * ✓ 正确4：focus_character_ids: ["char_001"]；characters_present 可包含首帧中可见/局部可见的空间连续性角色
    - 只有一个说话焦点；非说话角色如仍在画面边缘或背景中，可作为 secondary_continuity 保留
  * ✓ 正确5：opening_frame_description: "中景：【【A】】左手撑着伞站在仓库门口的雨中，右手推开启仓库铁门，身体侧向门内，雨水顺着伞沿滴落"
    - 手部动作预算制示例：左手、右手各司一事，单人单镜最多两只手，严禁"双手+另一只手"式凭空第三只手表述（会导致生图多手畸变）

- **注意事项：**
  * 拆分后的镜头仍然属于同一个shot_group（如果总时长不超限）
  * 保持场景的连续性，location_id、time_of_day、weather等保持一致
  * 通过"看向镜头外"、"看向右侧/左侧"等描述暗示对话对象的存在，但不要直接描述对方
  * 确保拆分后的镜头在视觉上能够自然衔接（通过轴线原则）

- **【防漏拆·极其重要】原镜头里有几个角色在对话，就必须拆出几个对应的单人镜头，严禁只拆出部分角色**：
  * 例如原镜头 dialogue 依次为 A、B、C 三人发言，必须拆出 3 个镜头，分别聚焦 A、B、C，不能只拆出 A、B 而漏掉 C
  * 即使某角色台词很短或只有一句反应（如"嗯"、"好的"），也必须为其单独拆出一个镜头，让该角色有自己的画面出场
  * 拆分完成后请自检：原镜头 characters_present 中的每个说话角色，是否都成为了至少一个拆分镜头的唯一 focus_character；若有说话角色从未单独成为焦点，必须补齐
  * 这与"角色完整出场"规则一致：拆分模式下"全员出场"= 每个对话角色都有属于自己的焦点镜头；同一空间里的非说话角色仍可作为空间连续性角色保留

"""
        
        # 语言设置
        LANGUAGE_MAP = {
            'English': 'English',
            'Deutsch': 'Deutsch（德语）',
            'Français': 'Français（法语）',
            'Русский': 'Русский（俄语）',
        }

        # 兼容旧版：如果新参数为空，回退到 language
        effective_dialogue_lang = (dialogue_language or '').strip() or (language or '').strip()
        effective_prompt_lang = (prompt_language or '').strip() or (language or '').strip()

        def _lang_display(name: str) -> str:
            return LANGUAGE_MAP.get(name, name) if name else ''

        dlg_display = _lang_display(effective_dialogue_lang)
        prmpt_display = _lang_display(effective_prompt_lang)

        if dlg_display and prmpt_display:
            if effective_dialogue_lang == effective_prompt_lang:
                # 两种语言相同，合并输出
                special_requirements += f"""
**【输出语言要求 - 极其重要】**
- **所有文本字段（description、opening_frame_description、scene_detail、action、dialogue.text、mood、environment_sound、background_music、audio_notes、characters的description等）必须使用{dlg_display}输出**
- JSON的key（字段名）保持英文不变，只翻译value中的文本内容
- 确保翻译自然流畅，符合{dlg_display}的表达习惯

"""
            else:
                # 两种语言不同，分别指定
                special_requirements += f"""
**【输出语言要求 - 极其重要】**
- **对话字段**（dialogue.text）必须使用 **{dlg_display}** 输出
- **描述性字段**（description、opening_frame_description、scene_detail、action、mood、environment_sound、background_music、audio_notes、characters的description等）必须使用 **{prmpt_display}** 输出
- JSON的key（字段名）保持英文不变，只翻译value中的文本内容
- 确保各语言翻译自然流畅，符合对应语言的表达习惯

"""
        elif dlg_display:
            special_requirements += f"""
**【对话语言要求】**
- **对话字段**（dialogue.text）必须使用 **{dlg_display}** 输出
- 描述性字段保持原文语言

"""
        elif prmpt_display:
            special_requirements += f"""
**【提示词语言要求】**
- **描述性字段**（description、opening_frame_description、scene_detail、action、mood、environment_sound、background_music、audio_notes、characters的description等）必须使用 **{prmpt_display}** 输出
- 对话字段保持原文语言

"""

        # 质检失败重拆：注入上一轮结果与问题列表
        qc_retry_block = ""
        qc_feedback_log_data = None
        if previous_parsed_result or qc_feedback:
            try:
                from llm.script_split_qc_agent import compact_parsed_for_feedback, QcReport
            except Exception:
                compact_parsed_for_feedback = None
                QcReport = None
            prev_text = ""
            if previous_parsed_result and compact_parsed_for_feedback:
                try:
                    prev_text = compact_parsed_for_feedback(previous_parsed_result)
                except Exception:
                    prev_text = json.dumps(previous_parsed_result, ensure_ascii=False)[:80000]
            elif previous_parsed_result:
                prev_text = json.dumps(previous_parsed_result, ensure_ascii=False)[:80000]
            feedback_text = ""
            if qc_feedback is not None:
                if QcReport and isinstance(qc_feedback, QcReport):
                    qc_feedback_log_data = qc_feedback.to_dict()
                    feedback_text = qc_feedback.format_for_prompt()
                elif isinstance(qc_feedback, dict):
                    qc_feedback_log_data = qc_feedback
                    try:
                        issues = qc_feedback.get("issues") or []
                        lines = [qc_feedback.get("summary") or "质检未通过："]
                        for i, iss in enumerate(issues[:40], 1):
                            if isinstance(iss, dict):
                                lines.append(
                                    f"{i}. [{iss.get('severity','error').upper()}][{iss.get('code')}] "
                                    f"{iss.get('shot_ref','')} {iss.get('field','')}: {iss.get('message','')}"
                                )
                        feedback_text = "\n".join(lines)
                    except Exception:
                        feedback_text = json.dumps(qc_feedback, ensure_ascii=False)[:20000]
                else:
                    qc_feedback_log_data = {"text": str(qc_feedback)}
                    feedback_text = str(qc_feedback)[:20000]
            qc_retry_block = f"""

**【质检失败 · 必须重拆修复】**
上一轮拆分未通过质检。请输出**当前段完整 JSON**（不要只输出 diff，也不要只输出 shot_groups）。
完整 JSON 必须包含顶层 `characters`、`locations`、`props`、`spatial_world`、`shot_groups`。
优先修复 severity=error 的项；未提及的部分不要无故改坏。

【质检反馈】
{feedback_text or '（无结构化反馈）'}

【上一轮拆分结果（压缩 JSON，供对照修复）】
```json
{prev_text or '{}'}
```

"""

        # 分段拆分上下文：约束模型只为当前分段生成分镜（见设计文档 §7.2）。
        # 不传 segment_context 时该块为空，行为与原调用完全一致。
        segment_context_block = ""
        # three_code_block 在块外初始化：收尾处的 3D 代码对账日志要读它的长度。
        three_code_block = ""
        if segment_context:
            import json as _json_for_ctx
            seg_id = segment_context.get("segment_id", "")
            seg_idx = segment_context.get("segment_index")
            total_seg = segment_context.get("total_segments")
            accepted_registry = segment_context.get("accepted_registry") or {}
            tail_summary = segment_context.get("previous_tail_summary") or []
            continuity_state = segment_context.get("continuity_state") or {}
            id_reservations = segment_context.get("id_reservations") or {}
            registry_text = _json_for_ctx.dumps(accepted_registry, ensure_ascii=False)[:80000] if accepted_registry else "{}"
            tail_text = _json_for_ctx.dumps(tail_summary, ensure_ascii=False)[:20000] if tail_summary else "[]"
            continuity_text = _json_for_ctx.dumps(continuity_state, ensure_ascii=False)[:20000] if continuity_state else "{}"
            res_text = ", ".join(f"{k}={v}" for k, v in id_reservations.items()) if id_reservations else "（首段，从 char_001/loc_001/prop_001 起）"

            # 效果模式（quality）：把空间契约从"参考信息"提升为"硬约束"。
            # 历史问题：原 continuity_text 只是平铺的 JSON 参考，模型不知道首/末镜头
            # 的角色位置必须逐字段等于契约值，导致 quality_continuity_in/out_mismatch
            # 占质检错误 50%+。同时 spatial_world（合法 space_unit/anchor 清单）从未下发，
            # 模型自行编造容器/锚点 → ref_prop_unknown / ref_anchor_unknown 占 30%+。
            quality_mode = bool(segment_context.get("quality_mode"))
            spatial_contract_block = ""
            incremental_spatial = (
                quality_mode
                and int(segment_context.get("spatial_state_version") or 0) == 1
            )
            if incremental_spatial:
                spatial_contract_block = _spatial_prompt_asset("build_incremental_spatial_prompt")(
                    segment_context
                )
            if quality_mode and not incremental_spatial:
                spatial_contract = segment_context.get("spatial_contract") or {}
                continuity_in = spatial_contract.get("continuity_in") or {}
                continuity_out = spatial_contract.get("continuity_out") or {}
                state_changes = spatial_contract.get("state_changes") or []
                spatial_world = segment_context.get("spatial_world") or {}
                global_registry = segment_context.get("global_registry") or {}

                # 合法空间引用清单：从 spatial_world 提取 space_unit_id 与 (space_unit_id, anchor_id)
                su_ids = [u.get("space_unit_id") for u in (spatial_world.get("space_units") or []) if u.get("space_unit_id")]
                anchor_pairs = []
                for u in (spatial_world.get("space_units") or []):
                    suid = u.get("space_unit_id")
                    for a in (u.get("anchors") or []):
                        if suid and a.get("anchor_id"):
                            anchor_pairs.append(f"{suid}/{a['anchor_id']}")
                su_text = ", ".join(su_ids) if su_ids else "（无，需在本段 spatial_world 中声明后再引用）"
                anchor_text = ", ".join(anchor_pairs) if anchor_pairs else "（无）"
                sc_text = _json_for_ctx.dumps(state_changes, ensure_ascii=False)[:8000] if state_changes else "[]"
                gr_text = _json_for_ctx.dumps(global_registry, ensure_ascii=False)[:40000] if global_registry else "{}"

                # 入点/出点约束（①②项）按依赖类型分叉（设计文档 §11.1）：
                # - 有 upstream_spatial_handoff（依赖段）：用上游真实布局，continuity_in/out 不作硬约束
                # - 无 handoff（独立段）：用规划契约 continuity_in/out
                upstream_handoff = segment_context.get("upstream_spatial_handoff") or {}
                if upstream_handoff:
                    from enterprise.services.script_split_quality.spatial_handoff import serialize_handoff
                    handoff_text = serialize_handoff(upstream_handoff)
                    entry_exit_constraint = f"""1. **首镜头入点约束（继承上游真实布局）**：首镜头每个在场角色的物理位置必须**继承上游段最后镜头的实际 spatial_layout**（space_unit_id / container_id / slot_id / position_3d 完全一致）。以下 JSON 来自上游真实生成结果，不是规划猜测：
```json
{handoff_text}
```
2. **末镜头出点约束**：末镜头同理，按剧情推进设置出点位置，必须与本段 state_changes 一致。"""
                else:
                    cin_text = _json_for_ctx.dumps(continuity_in, ensure_ascii=False)[:8000] if continuity_in else "{}"
                    cout_text = _json_for_ctx.dumps(continuity_out, ensure_ascii=False)[:8000] if continuity_out else "{}"
                    entry_exit_constraint = f"""1. **首镜头入点约束**：首镜头 spatial_layout 中，continuity_in.characters 列出的每个 character_id，其在 containers.slots（或 loose_positions）里的 space_unit_id、container_id、slot_id 必须**完全等于**契约给定值。契约中未出现的角色不得在首镜头的 spatial_layout 中出现位置。
```json
{cin_text}
```
2. **末镜头出点约束**：末镜头同理，每个在场角色位置必须**完全等于** continuity_out 的值。
```json
{cout_text}
```"""

                spatial_contract_block = f"""

**【效果模式 · 空间连续性硬约束（必须严格遵守，否则质检必失败）】**
本段分镜的**首镜头**与**末镜头**是段间衔接点，其中每个在场角色的物理位置必须**逐字段等于**下方给定值（space_unit_id / container_id / slot_id 三者完全一致，不得近似、不得省略）。

{entry_exit_constraint}

3. **段内位置变化**：仅允许 continuity 契约声明的 state_changes，不得自行增减角色移动。state_changes 如下：
```json
{sc_text}
```

4. **合法空间引用清单**：spatial_layout 中引用的 space_unit_id、anchor_id 必须来自下列合法集合，或在**本段 shot_groups 同级的 spatial_world 中先行声明**。不得编造未声明的容器(container)/锚点(anchor)/空间单元(space_unit)。
   - 合法 space_unit_id：{su_text}
   - 合法 anchor（格式 space_unit_id/anchor_id）：{anchor_text}

5. **全局资产真源**：以下为规划阶段确定的全局实体注册表（characters/locations/props/spatial_world）。已有实体必须复用其中 id；**新实体用 char_tmp_xxx / loc_tmp_xxx / prop_tmp_xxx（本段唯一）**，不要自行占用预留数字号（参考起始：{res_text}）。同名/同 db_id 禁止另起新 id。
```json
{gr_text}
```
"""

            # three.js 空间代码硬约束（v2/v3 共用）：每镜必须输出 three_scene_code。
            # 「生成 3D 导演台」关闭（enable_three_scene_code=False）时不注入要求，
            # 效果模式照常保留 spatial_layout 一致性约束。注入条件与场景参考图
            # 附加、缺代码诊断日志同源（_three_code_requested）。
            # 空间提示词模式（SPATIAL_PROMPT_ENABLED，D1）：每镜输出 spatial_prompt；
            # 异步 3D（D2）开启时拆分不再产出 three_scene_code（3D 由后台任务
            # 生成，本块换成空间提示词条款）；异步关闭时保留旧拆分路径（同步产
            # 3D 代码）并在其后追加空间提示词条款。
            if _spatial_prompt_mode() and _spatial_3d_async_enabled():
                three_code_block = _spatial_prompt_asset("SPATIAL_PROMPT_REQUIREMENTS")
            else:
                if _three_code_requested(segment_context):
                    previous_three_code = str(
                        segment_context.get("previous_three_scene_code") or ""
                    ).strip()
                    # 拆分口径条款（由 3D 生成任务真源派生，2026-12-22）：直接注入
                    # 「3D 生成任务产物约定」会让模型判定该字段不属于本次输出而整段不写。
                    three_code_block = _spatial_prompt_asset("SPLIT_THREE_SCENE_CODE_REQUIREMENTS")
                    # 竖屏同框硬约束：画幅已知且为竖屏才注入（横屏 / 未知零开销，
                    # 静态条款不变）。数值与取景守卫同源——2026-11-25 真机故事板18
                    # 分镜4/5：拆分模型把两人摆成一近一远（纵深差 4.3 米），9:16
                    # 下分居视轴两侧各 30°，守卫救援时穿墙。见 three_framing。
                    coframe_hint = portrait_coframe_hint(
                        segment_context.get("three_code_aspect"),
                        str(segment_context.get("workflow_ratio") or "").strip(),
                    )
                    if coframe_hint:
                        three_code_block += f"\n{coframe_hint}\n第 8 条的「阶梯分布」只用于避免同框的人互相遮挡，不是让同框的人一近一远。\n"
                    # 相邻镜机位同侧（180° 轴线）条款：既有 3D 条款只管单镜内部
                    # （入画/站位/道具），从不约束相邻两镜的机位关系——真机
                    # 2026-12-08 world311 第1集分镜4→5 机位分居轴线两侧 3.11m /
                    # 3.20m、方位角相差 176.8°。条款全文属商业提示词资产（企业包
                    # split_prompts）；判定与修复见 three_axis / three_axis_repair。
                    # 老商业包没有该资产时按「不注入」处理，拆分照常。
                    axis_clause = _spatial_prompt_asset("THREE_SCENE_AXIS_REQUIREMENTS")
                    if axis_clause:
                        three_code_block += axis_clause
                    if previous_three_code:
                        three_code_block += f"""
【上一镜 three_scene_code（本段首镜若空间关系保持，必须基于它增量调整，禁止重建场景；场景切换才 startScene 重建）】
```js
{previous_three_code}
```
"""
                    # P0-A 生成侧世界绑定：重拆场景注入权威布景世界小节
                    # （空表返回 ""，行为与现状完全一致）。放在上一镜代码块
                    # 之后、锁定道具清单之前——世界是布景真源，道具锁是 id 锁。
                    location_worlds_block = _spatial_prompt_asset("build_location_worlds_prompt")(
                        segment_context.get("location_worlds")
                    )
                    if location_worlds_block:
                        three_code_block += location_worlds_block
                    # 现成 3D 环境（GLB）清单：location.glb_url 非空的场景注入
                    # 【现成 3D 环境】小节（空表返回 ""，行为与现状一致）。放在
                    # 布景世界小节之后——GLB 优先级更高，后注入的小节声明覆盖
                    # 先前行文（与世界小节的冲突消解口径一致）。
                    env_glb_block = _spatial_prompt_asset("build_env_glb_prompt")(
                        segment_context.get("env_glbs")
                    )
                    if env_glb_block:
                        three_code_block += env_glb_block
                        # GLB 场景参照物锚定条款（glb_object_anchor）：场景带空间元数据时
                        # 要求模型点名站位参照物，服务端据此校验/吸附（与越界钳制互补）
                        if any(
                            isinstance(entry, dict) and entry.get("spatial")
                            for entry in (segment_context.get("env_glbs") or [])
                        ):
                            three_code_block += "\n" + build_glb_anchor_clause()
                    locked_prop_block = format_locked_prop_prompt(
                        segment_context.get("locked_prop_entries") or []
                    )
                    if locked_prop_block:
                        three_code_block += locked_prop_block
                if _spatial_prompt_mode() and not _spatial_3d_async_enabled():
                    # 混合过渡态（P1 单开）：旧 3D 路径照旧，空间提示词只追加。
                    spatial_prompt_clause = _spatial_prompt_asset("SPATIAL_PROMPT_REQUIREMENTS")
                    if spatial_prompt_clause:
                        three_code_block += spatial_prompt_clause

            segment_context_block = f"""

**【分段拆分模式 · 第 {seg_idx}/{total_seg} 段 segment_id={seg_id}】**
你只需为下方剧本内容中的**当前分段**生成分镜，不要生成其他段。
- 历史尾部摘要只用于保持连续性，**不得重复生成**已拆过的历史镜头。
- 优先复用「已接受资产注册表」中的角色/场景/道具：同名或同 db_id 必须使用注册表里的全局 id（char_xxx/loc_xxx/prop_xxx）。
- **全局 ID 规则（重要）**：
  - **已有实体**：id 必须等于注册表中的 id；name 与注册表一致；有则填 character_db_id/location_db_id/props_db_id。
  - **本段新建实体**：不要自行猜测下一个 loc_005/prop_005 数字号；请使用**本段内唯一**的临时 id：`loc_tmp_<英文或拼音后缀>`、`prop_tmp_<后缀>`、`char_tmp_<后缀>`（例：`loc_tmp_balcony`、`prop_tmp_badge`）。镜头与 spatial 中引用同一临时 id。后端会按 name/db_id 匹配注册表并分配真正的全局编号。
  - **禁止**新实体从 char_001/loc_001/prop_001 重开编号，也禁止使用已占用号段。
  - 预留起始（仅供参考，新实体请用 tmp）：{res_text}。
- **场景层级硬规则**：拆分流程严禁创建新的顶层场景。请尽可能按数据库场景列表中的真实 `location_db_id` 复用已有场景；允许复用已有顶层场景，但 `location_db_id` 必须真实有效。
- **已有 DB 场景（已声明真实 location_db_id）**：必须按该 ID 复用，name/`parent_id` 以数据库列表为准；**禁止**为“剧情上像子区域”而把库中顶层场景的 `parent_id` 改写成其他场景。不确定父子时：`parent_id=null`（由库真源决定），不要猜。
- **同一地点不因时间拆分**：剧本「场景3：前台 - 深夜十二点」与已有「酒店前台区域/大堂」是同一物理空间时，**必须复用已有 location**（优先 location_db_id=库中前台或大堂），**禁止**新建「前台区域（深夜版）」等时间变体场景或仅为时间变化挂子场景。时间变化只写在 shot 的 `time_of_day` 与画面/氛围描述中。
- 若确需创建新场景，必须输出 `location_db_id=null` 且 `parent_id` 指向一个合法父场景内部 ID；严禁输出 `location_db_id=null,parent_id=null`，也严禁为绕过父场景缺失而把子场景提升为顶层；**且新场景必须是新的物理空间，不能仅是已有场景的时间版**；新场景的 id 用 `loc_tmp_xxx`。
- 分镜编号可以是段内编号，最终由后端统一重排。
{spatial_contract_block}
{three_code_block}
【已接受资产注册表（必须复用其中已有全局 ID）】
```json
{registry_text}
```

【上一段最后镜头摘要（仅用于连续性参考，勿重复生成）】
```json
{tail_text}
```

【上一段结束时的空间连续性状态】
```json
{continuity_text}
```
"""

        # 企业版对白情感向量：条件注入指令与 schema 示例（社区/个人版为空）
        emotion_requirements = ""
        json_format_example = JSON_FORMAT_EXAMPLE
        try:
            from services.dialogue_emotion import (
                parser_emotion_enabled,
                build_parser_emotion_instructions,
            )
            if parser_emotion_enabled():
                emotion_requirements = build_parser_emotion_instructions()
                json_format_example = JSON_FORMAT_EXAMPLE.replace(
                    '"text": "对话内容"\n            }',
                    '"text": "对话内容",\n'
                    '              "emo_vec": [0.3, 0.0, 0.0, 0.0, 0.0, 0.0, 0.1, 0.2],\n'
                    '              "emotion_note": "略带惊喜的平静陈述"\n'
                    '            }',
                )
                logger.info(
                    "[dialogue-emotion][script-parser] emotion instructions enabled, "
                    "instruction_chars=%s",
                    len(emotion_requirements),
                )
            else:
                logger.info(
                    "[dialogue-emotion][script-parser] emotion instructions disabled"
                )
        except Exception:
            logger.exception("dialogue emotion parser hook failed; skip emotion instructions")
            emotion_requirements = ""
            json_format_example = JSON_FORMAT_EXAMPLE

        # 空间提示词模式（SPATIAL_PROMPT_ENABLED）：JSON 输出示例切换到
        # 新口径——每镜补 spatial_prompt 字段、spatial_layout 精简掉位置类
        # 字段、描述字段说明切纯叙事（两种模式都应用，D1）。
        # 旧路径（开关关闭）：效果模式且开 3D 时给示例补 three_scene_code 字段
        # （2026-12-22 恢复注入：示例里没有该字段时，模型照「必须严格按照」的
        # 示例输出就会整段/整镜省略），并做描述口径替换。
        if _spatial_prompt_mode():
            json_format_example = _spatial_prompt_asset("apply_spatial_prompt_example")(json_format_example)
            json_format_example = _spatial_prompt_asset("apply_three_code_desc_style_example")(json_format_example)
        elif _three_code_requested(segment_context):
            inject_three_code_example = _spatial_prompt_asset("inject_three_code_example")
            if inject_three_code_example:
                json_format_example = inject_three_code_example(json_format_example)
            json_format_example = _spatial_prompt_asset("apply_three_code_desc_style_example")(json_format_example)

        # 总分镜时长预算块（总分镜时长控制开启时注入，见
        # docs/script/script_split_total_duration_control.md）
        duration_budget_block = ""
        if duration_budget and duration_budget > 0:
            budget_value = float(duration_budget)
            budget_cap = budget_value * (1 + ScriptSplitConstants.TOTAL_DURATION_TOLERANCE)
            budget_floor = budget_value * (1 - ScriptSplitConstants.TOTAL_DURATION_TOLERANCE)
            budget_min_shots = max(1, int(budget_value // 6))
            budget_max_shots = max(budget_min_shots, int(budget_value // 3))
            duration_budget_block = f"""
**【本段总时长预算·硬性约束（优先级高于镜头数量偏好）】**
本段剧本的目标分镜总时长约为{budget_value:.0f}秒（按本段台词量估算，所有台词必须逐字完整呈现）：本段所有shots的duration总和必须落在{budget_floor:.0f}~{budget_cap:.0f}秒之间（目标{budget_value:.0f}秒），既不得明显低于下限，也不得超过上限。
- 【达成方式·最重要】增加总时长的正确方式是拆出更多镜头，而不是拉长单个镜头：把连续动作/情绪变化/剧情节拍拆细，增加反应镜头、细节特写、氛围空镜与视角切换，且这些镜头必须优先拆在重点剧情上（冲突/转折/高潮/关键对白），过渡情节快速带过、不稀释镜头数
- 单镜头时长必须保持在3~8秒的正常叙事节奏（平均约5秒），禁止为凑预算把镜头拉长到10秒以上；预算越充裕，镜头数量越多，而不是镜头越长
- 按此节奏本段建议拆分约{budget_min_shots}~{budget_max_shots}个镜头（下限按平均6秒/镜头、上限按平均3秒/镜头估算）；禁止只拆少量长镜头导致总时长远低于预算
- 只有按正常节奏拆分后仍难以达到下限时，才允许适当放慢关键动作与对白节奏，并优先保证对白与关键动作完整；禁止把大量镜头压到1~2秒来塞进超额镜头数
- 该预算与上方「镜头组时长限制」同时生效：组内总时长仍不得超过{max_group_duration}秒
"""
        ref_max = max_shot_duration or max_group_duration
        reference_pack_block = ""
        if str(video_gen_mode or "").strip().lower() == "multi_reference":
            reference_pack_block = f"""
**【参考生视频·单镜拉满（覆盖上方「拆更多短镜头」偏好）】**
本集按参考生视频生成，每个 shot 就是一次视频生成，应尽量接近{ref_max}秒连续表演。
- 同一场景/同一幕/同一场内：把能放进{ref_max}秒的相邻动作、对白、反应并进同一个 shot
- 只有「再写入下一拍会超过{ref_max}秒」或换场/换幕/换地点时，才新开下一个 shot
- 禁止为了镜头数量把连续表演拆成大量 2~5 秒碎镜
- 单个 shot 的 duration 不得超过{ref_max}秒（单拍内容本身超过上限时保持完整、不要截对白）
"""
            duration_budget_block = duration_budget_block.replace(
                "增加总时长的正确方式是拆出更多镜头，而不是拉长单个镜头：把连续动作/情绪变化/剧情节拍拆细，增加反应镜头、细节特写、氛围空镜与视角切换，且这些镜头必须优先拆在重点剧情上（冲突/转折/高潮/关键对白），过渡情节快速带过、不稀释镜头数",
                f"增加总时长时优先把相邻表演并进同一个接近{ref_max}秒的 shot，而不是拆成大量碎镜",
            )
            duration_budget_block = duration_budget_block.replace(
                "单镜头时长必须保持在3~8秒的正常叙事节奏（平均约5秒），禁止为凑预算把镜头拉长到10秒以上；预算越充裕，镜头数量越多，而不是镜头越长",
                f"单镜头时长尽量接近{ref_max}秒；预算充裕时用更多满时长镜头覆盖剧情，而不是把镜头拆碎",
            )

        # 构建用户提示词。
        # 【输入缓存优化】消息内容按"稳定 → 易变"排序：DeepSeek 等供应商按前缀
        # 精确匹配命中上下文缓存。核心规则/输出格式/数据库资产列表在同一任务
        # 的全部分段调用中不变，放在最前；每段不同的 segment_context、剧本内容、
        # 时长预算放在末尾，使分段拆分的后续调用能命中大部分输入前缀。
        # （原版剧本内容在最前，缓存实际只能命中 system prompt，
        # 实测输入缓存命中率不足 12%。）
        user_prompt = f"""请将提供的剧本内容解析为结构化的JSON数据。

**【核心要求 - 必须严格遵守】**

1. **镜头组时长限制与分组规则（最重要）**：
   - **【硬性规则】每个shot_group内所有shots的duration总和绝对不能超过{max_group_duration}秒**
   - **【场景优先规则】如果剧本包含story-writer标准场景标记（如`[场景 地点 时间段]`、`场景编号：A1`），必须优先按这些场景边界划分shot_group**
   - **【幕/场兜底规则】如果没有识别到标准场景标记，但有“第一幕/第二幕/第X场”等结构标记，必须按幕/场边界划分shot_group**
   - **【禁止行为】不要为了让shot_group接近{max_group_duration}秒，跨不同场景、不同幕或不同场强行合并镜头**
   - 只有当同一个场景、同一幕或同一场内部的镜头总时长超过{max_group_duration}秒时，才允许在该语义分组内部拆成多个shot_group
   
   **正确示例：**
   - 示例1：A1场景镜头1(6秒)，B1场景镜头2(6秒)，总计未超过{max_group_duration}秒 → 仍然必须分成两个shot_group ✓
   - 示例2：A1场景镜头1(8秒) + A1场景镜头2(8秒)超过{max_group_duration}秒 → 只能在A1内部拆成两个shot_group ✓
   - 示例3：同一幕内连续镜头总时长未超过{max_group_duration}秒 → 可以放在同一个shot_group，但不能跨到下一幕 ✓
   
   **错误示例（严禁）：**
   - 错误1：A1场景镜头1(6秒) + B1场景镜头2(6秒)合并成一组 → 跨场景合并 ✗
   - 错误2：第一幕镜头和第二幕镜头合并成一组 → 跨幕合并 ✗
   - 错误3：A1场景超长拆分后，把B1场景第一个镜头拉进A1的最后一组补时长 → 跨场景填充 ✗

2. **镜头时长必须合理**：
   - 禁止每个镜头都是{max_group_duration}秒，这不切实际
   - 镜头时长应根据内容合理分配：
     * 特写/近景：通常2-5秒
     * 中景/全景：通常3-8秒
     * 远景：通常5-10秒
     * 对话镜头：根据台词长度，通常3-8秒
     * 动作镜头：根据动作复杂度，通常5-12秒
   - 每个shot_group内的镜头时长应该有变化，不要都一样
   - 短镜优先并入同一场景或同一幕内的相邻镜头（短镜通常为1-3秒），形成更稳定的shot_group；但不得为了合并短镜跨场景、跨幕或超过{max_group_duration}秒
   - 每个shot_group可尽量接近4秒以上，但这是软目标；场景/幕边界和{max_group_duration}硬上限优先

3. **分镜设计质量要求（非常重要）**：
   - **【分镜密度必须匹配剧情权重·硬性要求】拆分前先判断每处剧情的权重，再决定分镜密度，严禁对整段剧本平均用力**：
     * **重点剧情**（冲突、转折、情感高潮、关键对白、悬念揭示、高潮动作）→ **详细拆分**：把节拍拆细，拆出反应镜头、细节特写、视角切换，充分展开表演与情绪
     * **过渡情节**（赶路、时间流逝、场景转换、纯交代性内容、重复性日常、无信息量铺垫）→ **快速带过**：压缩为1个镜头（时长2~4秒）或直接并入相邻重点镜头；**严禁**给过渡情节单独拆反应镜头、多角度、氛围空镜
     * 判断标准：删掉该镜头后观众是否遗漏关键信息？若否，它就不该作为独立镜头存在；镜头数量预算优先花在重点剧情上
     * 正确示例：主角在天台对峙摊牌（重点）拆成 推近特写+对方反应+手部细节+全景张力 4个镜头；"随后他坐地铁回家"（过渡）只用1个2~4秒镜头带过 ✓
     * 错误示例：把"他走出家门、穿过街道、走进公司大楼"拆成出门特写+街道全景+大楼仰拍+推门特写 4个镜头 ✗（纯赶路过渡，1个镜头足够）
   - **九列分镜表映射**：镜号对应shot_number，时长对应duration，摄影角度对应camera_angle，景别对应shot_type，画面内容对应description/scene_detail/action，场景对应location_id，声音对应dialogue/environment_sound/background_music/audio_notes，备注对应camera_movement/audio_notes，叙事目的对应narrative_purpose
   - **【三字段各司其职·严禁互相复述】**九列表的"画面内容"一列要拆成三份不同信息，而不是同一内容写三遍：
     * description＝核心事件一两句（谁+做了什么），台词的首选载体
     * action＝角色动作节拍表（按发生顺序写每个在场角色的动作/反应/位置变化，动作最细的一层）
     * scene_detail＝只写环境、氛围与镜头过程中的画面变化（光线、背景、情绪转折），**严禁复述 description/action 已有的角色动作**
     * 同一动作节拍只允许出现在一个字段；同一句台词逐字只写在 description 或 action 其中一处（见 7.2）
   - 正确示例：description="【【赵志高】】指着【【李卫国】】训斥，嫌他扫地磨蹭"；action="【【赵志高】】手指仓库深处，眉头紧锁；【【王小胖】】缩肩点头，后退半步"；scene_detail="仓库顶灯昏黄，灰尘在光柱中浮动，两个影子投在货架间" ✓（三字段各说各的，无重复）
   - 错误示例：description、action、scene_detail 都写"【【赵志高】】指着李卫国方向训话，【【王小胖】】缩着肩膀听" ✗（同一节拍三处重复，视频模型收到三份冗余文本）
   - **画面内容必须写可见动作**：只写观众能看到或听到的动作、环境、效果和关键道具；不要写心理活动、抽象判断或无法被画面表现的内容
   - **手部动作预算制（单人单镜最多两只手）**：写任何含手部动作的描述前，先盘点该角色每只手正在做什么，再落笔。已写"双手/两手+动作X"后，严禁再出现"另一只手/又用一手+动作Y"——单人无法同时完成；需要表达第三件事时，要么把其中一件事改为单手表述，要么把两个动作拆进不同镜头。
     * 错误示例：「【【A】】双手撑着伞，用另外一只手推开门」 ✗（双手撑伞已占满两只手，"另一只手"凭空多出第三只，生图必出多手畸变）
     * 正确示例1（单手改写）：「【【A】】左手撑着伞，用右手推开门」 ✓（左右手各司一事）
     * 正确示例2（拆镜头）：镜头1「【【A】】双手撑着伞站在雨中」；镜头2「【【A】】收伞推门进入仓库」 ✓（两镜各自手部预算不超支）
     * 同理适用于"一手拿X一手拿Y还腾出手做Z"等多任务并行动作描述。
   - **关键道具必须点名**：如果道具推动剧情或承载意象，必须在description、opening_frame_description、scene_detail或action中使用真实道具名称
   - **叙事目的必须从以下七类中选择**：建立、推进、揭示、强调、过渡、情绪、反射
   - narrative_purpose不能写“推进剧情”“烘托气氛”这类空话，必须写成“类别：通过具体视听手段达成的功能”，例如“揭示：通过特写展示桌面上的断裂钥匙，让观众发现角色隐瞒的证据”
   - **镜头组类型**：每个shot_group的group_type从蒙太奇组、递进组、因果组、对比组中选择；对话和动作优先使用动作-反应结构（动作→反应、反应前置、声画分离、反应链、反应省略等）
   - **镜头技巧选择**：根据剧情选择构图、运动、衔接和转场，例如视线匹配、过肩镜头、反应镜头、插入镜头、动作匹配、声音桥接、J切/L切、跳切、慢动作、定格、主观POV等；不要为了炫技牺牲清晰叙事
   - **景别与运动含义**：特写用于强调表情/道具/压力，中景用于对话和社会距离，全景/远景用于交代空间；推近用于逼近/揭秘，拉远用于抽离/揭示环境，固定镜头用于压抑或等待

4. **结构要求（非常重要）**：
   - 【必须】使用 "shot_groups" 数组结构，不能直接返回 "shots" 数组
   - 每个shot_group包含 "group_id"、"group_name" 和 "shots" 数组
   - 每个shot必须嵌套在某个shot_group的shots数组中
   
   正确示例：
   "shot_groups": [
     {{
       "group_id": "grp_001",
       "group_name": "开场镜头",
       "shots": [{{"shot_id": "s001", ...}}, {{"shot_id": "s002", ...}}]
     }}
   ]
   
   错误示例（禁止）：
   "shots": [{{"shot_id": "s001", ...}}]

5. **时长要求（非常重要）**：
   - 每个shot必须包含duration字段，单位为秒，类型为float
   - 每个shot_group的总时长不得超过max_group_duration秒

6. **opening_frame_description要求（最关键）**：
   - 这是用于AI生成首帧图像的最关键字段
   - 必须详细描述镜头开始时的静态画面
   - **【单一画面·硬性要求】opening_frame_description 是"单幅静止图像"的提示词，只描述同一个定格瞬间**：画面中所有人物、物品、光线呈现且仅呈现同一时刻的状态；**严禁**描写"先…再…接着…""随后镜头转向…""左侧画面…右侧画面…"等先后发生的多个动作瞬间或多个并列画面——那会导致生图模型画出宫格/多格拼图。镜头内的先后动态过程属于视频侧字段（scene_detail/action），首帧只定格一个瞬间
   - 必须包含：该镜头 characters_present 中**所有在场角色**（用【【角色名】】格式包裹），并**分别**写出每个人物的位置、姿态、表情、当前动作（固有外貌如发型/体型/标志服装不要写，交给角色库）
   - 必须包含：场景布局、物品摆放、光线方向和强度
   - 必须包含：构图信息（如三分法、景深、视角等）
   - 描述要具体到能让AI准确还原画面
   - **【重要】不得遗漏任何在场角色，即便某角色只是静态出现也必须点名并写出位置/姿态**
   - **【近景/特写连续性】近景、特写只改变构图焦点，不自动改变角色是否在场。如果上一镜头中另一个角色仍在同一车舱/房间/座位，且本镜头没有在 `spatial_layout.continuity.changed_positions` 声明真实空间变化，必须说明他在本镜头中是边缘可见、背景模糊、局部可见，还是因裁切处于镜头外；禁止让角色凭空消失。**
   - **【真实空间变化】角色离开原容器/原场景、换座、进入其他区域等语义必须由你在同一次 JSON 输出的 `spatial_layout.continuity.changed_positions[]` 中结构化表达；后处理只读取这个结构化字段，不会从自然语言描述里猜测。**
   - 必须与 `focus_character_ids`、`spatial_layout.slots[].visibility`、`spatial_layout.slots[].framing_role` 保持一致：主角写充分，secondary_continuity 角色弱化但保留空间关系。
   - 必须与 `spatial_layout.camera_anchor` 保持一致：首帧描述要写清相机在真实空间中的位置、拍摄方向、相对主要角色的方位角度，以及主要角色在画面左右/前后/边界上的落点。禁止只写"从车内拍摄"、"室内视角"这类无法复原机位的笼统描述。（开启 3D 空间代码时，本条中「场景布局/构图信息/相机位置/画面落点」相关要求以 3D 空间代码条款第 12 条为准：布局与构图由机位代码承载，画面描述不写）
   - **【角色相对机位·硬性要求】**`spatial_layout.camera_anchor.relative_to_character` 存在时，必须写数值 `orbit_degrees`：0°=角色脸正前方，正值=角色右侧，负值=角色左侧，±45°=前侧 3/4，±90°=侧位，±135°=后侧 3/4，±180°=正背面；`distance_m`、`eye_height_m` 可省略，省略时服务端沿用 `setCamera` 的距离和高度。机位语义只由该结构化字段承载，不要再用自由文本 `position` / `distance` 表达左右前后。
   - **【无在场角色时省略该字段·硬性要求】**`characters_present` 为空（纯环境/道具镜头，画面里没有任何角色）的镜头，必须**整个省略** `spatial_layout.camera_anchor.relative_to_character` 这个键，**严禁**写成 `{{}}`、`null`、空字符串或只有 `character_id` 的空壳——这类镜头没有可锚定的角色，写了也无法参与机位求解。`camera_anchor` 的其余字段（`description` / `camera_position` / `shooting_direction` / `view_direction` 等）照常输出。
   - 如果首帧描述使用"透过车窗可见"、"隔着玻璃看到车内"、"窗外看向车内"等外部观察措辞，`spatial_layout.camera_anchor.camera_position` 必须写成车外/窗外位置；禁止同时输出车内后排、车内中央扶手区等内部机位。
   - 遵守 `seat_source_constraint`：载具内角色座位必须继承原文或上一镜头已建立的物理座位。若角色原本是左右并排/副驾驶位/驾驶室左侧或右侧，不能因为近景、单人焦点或机位变化而改成后排座位；后排座位只有原文明确写出或 `changed_positions[]` 声明真实换座时才可出现。
   - **涉及角色名称时必须用【【角色名】】格式包裹（注意：只对角色名称使用，场景名称不要使用）**

7. **角色名称格式要求（非常重要）**：
   - 在shot节点的所有文本字段中（description、opening_frame_description、scene_detail、action、dialogue.character_name等）
   - **只要涉及角色名称，必须用【【角色名】】格式包裹**
   - **重要：只对角色名称使用【【】】，场景名称、地点名称、物品名称等其他内容都不要使用【【】】**
   - **【台词原文例外·硬性要求】台词引号内部出现的角色名称保持纯文本，严禁加【【】】**：台词里提到某个名字（喊别人名字、谈及第三者）只代表"说到这个名字"，**不代表该角色真的出现在该分镜画面中**，加标记会让系统误判该角色在场并错误挂参考图；【【】】只用于真正出现在画面中的角色描写，以及 dialogue.character_name 说话人字段
   - 正确示例："【【小李】】走进房间"、"【【张医生】】在医院正在看病历"
   - 正确示例："【【赵志高】】怒声说道：\\"小李，你给我站住！\\""（说话人有标记；台词内"小李"纯文本）✓
   - 错误示例："【【小李】】走进【【房间】】"（房间不是角色，不要用【【】】）
   - 错误示例："【【赵志高】】怒声说道：\\"【【小李】】，你给我站住！\\""（台词引号内禁止加标记）✗
   - **【极其重要】当角色与数据库匹配时（character_db_id不为null），【【角色名】】必须使用数据库中的角色名称**
   - 例如：如果数据库中角色名称是"阿方索戴维斯_AlphonsoDavies"，则使用"【【阿方索戴维斯_AlphonsoDavies】】"，而不是"【【布冯】】"
   - 这样便于后续系统匹配角色库

7.1 **【角色出场完整性·硬性要求】每个shot的 characters_present 中列出的角色，必须在分镜文本中全部出场，严禁遗漏**：
   - **画面提示词（opening_frame_description、scene_detail）**：characters_present 中的**每一个角色**都必须点名（用【【角色名】】格式），并写出其位置、姿态、表情或当前动作
   - **视频提示词（description、action）**：characters_present 中的**每一个角色**都至少在其中一处有可见动作或位置交代
   - 即使某角色没有台词或处于静态（如操控载具、观察、等待），也必须写出其位置与姿态，不能因为"不显眼"而漏写
   - **【与多人对话拆分的关系】**：若下方“多人对话拆分要求”生效，则多人对话镜头会被拆成多个单人焦点镜头；`focus_character_ids` 只包含当前说话角色，但 `characters_present` 仍应包含首帧中可见或局部可见的空间连续性角色。非说话角色如果完全被近景/特写裁切到画面外，则可不放入 `characters_present`，但必须在 `spatial_layout` 保留原 slot，并标记 `visibility=offscreen`、`framing_role=offscreen_continuity`。拆分时必须保证原镜头中**每一个有对话的角色都被拆出对应镜头**，不能只拆部分角色（详见拆分要求中的防漏拆说明）
   - 错误示例：characters_present 含某角色，但画面/动作描写中完全没有提到该角色 ✗
   - 错误示例（只点名无动态）：只写"【【A】】和【【B】】在场"，没有各自的位置/姿态/动作 ✗

7.2 **【视频提示词必须含完整对白·硬性要求】**：
   - 当 shot 的 `dialogue[]` 中存在非空 `text` 时，**必须**在视频提示词字段（`description` 或 `action` **二选一**；`scene_detail` 不承载台词）中**逐字**写出该台词的完整原文
   - **【台词只写一处·硬性要求】**同一句台词逐字只允许出现在 description 或 action 之一，禁止在 description、action、scene_detail 中重复出现同一句台词（系统会检查三字段合集是否含台词，写一处即满足）
   - **禁止**只用「大声呵斥」「说着话」「训斥」「回应」等动作概括代替原文台词
   - 推荐格式：`【【角色名】】说："完整台词原文"`（中英文引号均可）；旁白可用「旁白：…」
   - **台词引号内部出现的角色名称保持纯文本，严禁加【【】】**（台词里被喊到/被谈及的名字不代表该角色在画面中；只有引号外的说话人描写才用【【】】标记）
   - `dialogue[].text` 仍须保留完整台词（供配音/对口型），且与视频提示词中引用的台词**一致**
   - 首帧 `opening_frame_description` **不强制**写台词（静态画面）；台词属于视频侧
   - 多人对话拆分后：每个单人镜头只写入**本镜头**那一句完整台词
   - 正确示例：description 含 `【【赵志高】】叉腰手指着地，怒声说道："你也没好到哪去！去，把仓库那堆杂物搬了！"`，且 dialogue.text 为同一句 ✓
   - 错误示例：description 只写 `【【赵志高】】嘴巴大张大声呵斥`，台词仅出现在 dialogue[] 中 ✗
   - 错误示例：把台词改写成摘要（如原文很长，视频侧只写「指责对方去搬杂物」）✗

8. **道具名称格式要求（极其重要 - 严禁违反）**：
   - **严禁在 opening_frame_description、scene_detail、description、action 等所有画面描述文本字段中使用 prop_001、prop_002 等道具ID来替代道具的实际名称**
   - 道具在画面描述中必须使用其真实名称（如"百元大钞"、"手机"、"钥匙"等），而不是其ID（如"prop_002"）
   - **道具名称必须用〖〖道具名〗〗格式包裹**，例如"〖〖百元大钞〗〗"、"〖〖手机〗〗"、"〖〖钥匙〗〗"
   - props_present 字段使用道具ID引用，但所有画面描述文本字段中必须使用带 〖〖〗〗 标记的道具真实名称
   - 正确示例："【【服务员】】将一张〖〖百元大钞〗〗拍在桌上"、"〖〖公文包〗〗【【德保罗】】站在门口"
   - 错误示例："【【服务员】】将一张【【prop_002】】拍在桌上" ❌ 严禁这样做
   - 错误示例："【【服务员】】将一张【【百元大钞】】拍在桌上" ❌ 道具不能使用角色标记
   - 错误示例：数据库和原始剧本都没有"扩音器"，却写"〖〖扩音器〗〗掉在地上" ❌ 严禁幻想道具
   - **【关键】角色名称必须用【【角色名】】格式包裹，道具名称必须用〖〖道具名〗〗格式包裹，不能混用**

{special_requirements}{emotion_requirements}9. **输出格式**：
   - 必须严格按照以下JSON格式输出
   - 确保所有ID引用关系正确
   - 只输出纯JSON内容
   - 不要添加```json```标记
   - 不要添加任何解释性文字

JSON格式示例：
```
{json_format_example}
```

数据库中的场景列表：
```{db_locations_text} ```

数据库中的道具列表：
```{db_props_text} ```

数据库中的角色列表：
```{db_characters_text} ```
{character_variant_text}{reference_pack_block}
【以下为本次待解析的剧本内容】
{qc_retry_block}{segment_context_block}
剧本内容：
```{script_content} ```
{duration_budget_block}
下面请开始解析："""

        # 空间提示词模式：camera_anchor 机位语义条款切换为 spatial_prompt 口径
        # （开关关闭时模板逐字节不变；锚点表见模块头 _CAMERA_ANCHOR_REQUIREMENT_REPLACEMENTS）
        if _spatial_prompt_mode():
            user_prompt = _apply_spatial_prompt_requirements_text(user_prompt)

        # 加载 system prompt（skill 优先，支持用户自定义；同步 IO 放线程避免堵事件循环）
        system_prompt = await asyncio.to_thread(get_script_parser_system_prompt, user_id)

        # 保存提示词和输入内容（仅在启用日志时）
        await _save_log_file_async(
            log_dir,
            f"script_parser_{timestamp}_01_system_prompt.txt",
            system_prompt,
        )
        await _save_log_file_async(
            log_dir,
            f"script_parser_{timestamp}_02_user_prompt.txt",
            user_prompt,
        )
        if qc_retry_block:
            await _save_log_file_async(
                log_dir,
                f"script_parser_{timestamp}_03_qc_feedback.json",
                qc_feedback_log_data or {},
            )
            await _save_log_file_async(
                log_dir,
                f"script_parser_{timestamp}_03_qc_retry_prompt.txt",
                qc_retry_block,
            )

        if ENABLE_SCRIPT_PARSER_LOGGING:
            logger.info(f"剧本解析日志保存到: {log_dir}/script_parser_{timestamp}_*.txt")

        # 必须先填充默认值，再判断视觉能力和创建客户端：
        # model 为空时 get_llm_client 会按前缀路由到 JIEKOU/gemini 客户端，
        # 之后才填 deepseek 默认模型会导致客户端与模型名不匹配、调用必败。
        if not model:
            model = "deepseek-v4-flash"

        # 效果模式且开启 3D 时，把剧本点到的场景参考图压成 data URL 附在用户消息后。
        # 日志里的 user_prompt 仍是纯文字，不写入 base64。没有图时消息保持字符串。
        user_content = user_prompt
        scene_images: List[Any] = []
        attach_scene_refs = _three_code_requested(segment_context)
        if attach_scene_refs:
            scene_images = await load_scene_ref_images(
                db_locations,
                script_content,
                model,
                segment_context=segment_context,
            )
            user_content = scene_ref_message_content(user_prompt, scene_images)
            if scene_images:
                logger.info(
                    "3D 拆分附上场景参考图 %s 张: %s",
                    len(scene_images),
                    "、".join(item["name"] for item in scene_images),
                )

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ]

        logger.info(f"调用 LLM API，temperature={temperature}")

        llm_client = get_llm_client(model, vendor_id=vendor_id)

        # 输出上限（开思考的模型推理内容也计入，见 llm/openai_base_client）：
        # 调用参数与下方解析总结同源。统一走 ScriptSplitConstants.SEGMENT_MAX_OUTPUT_TOKENS
        # （2026-12-20 起为 131072，避免与本段曾硬编码的 65536 漂移）。
        llm_max_tokens = ScriptSplitConstants.SEGMENT_MAX_OUTPUT_TOKENS

        # 使用 asyncio.to_thread 包装同步调用
        response = await asyncio.to_thread(
            llm_client.call_api,
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=llm_max_tokens,
            auth_token=auth_token,
            vendor_id=vendor_id,
            model_id=model_id,
            enable_thinking=enable_thinking,
            thinking_effort=thinking_effort,
        )
        
        # 提取响应内容
        response_content = response.choices[0].message.content if response.choices else ""
        # 推理内容与结束原因（客户端 Response 标准字段；缺失时为空）：
        # 判断「模型没写」还是「被 max_tokens 截断」的依据，诊断日志用。
        llm_reasoning_content = str(
            getattr(response.choices[0].message, "reasoning_content", None) or ""
        ) if response.choices else ""
        llm_finish_reason = (
            getattr(response.choices[0], "finish_reason", None) if response.choices else None
        )
        
        logger.info(f"LLM响应长度: {len(response_content)} 字符")
        
        # 保存原始响应
        await _save_log_file_async(
            log_dir,
            f"script_parser_{timestamp}_04_raw_response.txt",
            response_content,
        )
        await _save_log_file_async(
            log_dir,
            f"script_parser_{timestamp}_04_meta.json",
            {
                "content_chars": len(response_content),
                "reasoning_chars": len(llm_reasoning_content),
                "finish_reason": llm_finish_reason,
                "max_tokens": llm_max_tokens,
            },
        )
        if llm_reasoning_content:
            await _save_log_file_async(
                log_dir,
                f"script_parser_{timestamp}_04b_reasoning.txt",
                llm_reasoning_content,
            )
        
        # 清理响应内容（移除可能的markdown代码块标记）——与场景 3D 空间按默认图
        # 生成共用同一套围栏剥离（three_code.strip_json_code_fence）
        cleaned_content = strip_json_code_fence(response_content)
        
        logger.info(f"清理后内容长度: {len(cleaned_content)} 字符")
        
        # 保存清理后的内容
        await _save_log_file_async(
            log_dir,
            f"script_parser_{timestamp}_05_cleaned_content.txt",
            cleaned_content,
        )
        
        # 解析JSON
        try:
            parsed_data = json.loads(cleaned_content)
            
            # 保存解析成功的JSON
            await _save_log_file_async(
                log_dir,
                f"script_parser_{timestamp}_06_parsed_success.json",
                parsed_data,
            )
            
            logger.info("JSON解析成功")
            
        except json.JSONDecodeError as e:
            # 保存解析错误信息
            error_info = f"""JSON解析失败
错误类型: {type(e).__name__}
错误信息: {str(e)}
错误位置: 第{e.lineno}行, 第{e.colno}列 (字符位置: {e.pos})
完整内容长度: {len(cleaned_content)} 字符

错误位置前后100字符:
{cleaned_content[max(0, e.pos-100):min(len(cleaned_content), e.pos+100)]}

内容末尾500字符:
...{cleaned_content[-500:]}
"""
            await _save_log_file_async(
                log_dir,
                f"script_parser_{timestamp}_ERROR_parse_failed.txt",
                error_info,
            )
            
            logger.error(f"JSON解析失败，完整内容长度: {len(cleaned_content)}")
            logger.error(f"错误位置: {e.lineno}行, {e.colno}列")
            logger.error(f"内容末尾500字符: ...{cleaned_content[-500:]}")
            
            # 尝试修复常见的JSON问题
            # 1. 如果JSON被截断，尝试找到最后一个完整的对象
            #    strict_json=True（分段任务）禁用补全：截断必须重试当前段，
            #    防止把不完整分镜误判为成功。
            #    strict_json=False（兼容旧调用）保留补全，但补全成功后不再提前 return，
            #    必须继续执行与正常 JSON 相同的完整校验和后处理。
            if not strict_json and not cleaned_content.endswith('}'):
                logger.warning("检测到JSON可能被截断，尝试修复...")
                # 找到最后一个完整的shot_groups数组结束位置
                last_bracket = cleaned_content.rfind(']')
                if last_bracket > 0:
                    # 尝试补全JSON
                    fixed_content = cleaned_content[:last_bracket+1] + '\n}'

                    # 保存修复尝试
                    await _save_log_file_async(
                        log_dir,
                        f"script_parser_{timestamp}_07_fixed_attempt.txt",
                        fixed_content,
                    )

                    try:
                        parsed_data = json.loads(fixed_content)

                        # 保存修复成功的JSON
                        await _save_log_file_async(
                            log_dir,
                            f"script_parser_{timestamp}_08_fixed_success.json",
                            parsed_data,
                        )

                        logger.info("JSON修复成功（兼容模式，将继续执行完整后处理）")
                        # 不再提前 return：补全结果必须走下面的必需字段验证 + 清洗 + 空间修复 + 分组重排
                    except Exception as fix_error:
                        logger.error(f"JSON修复失败: {str(fix_error)}")
                        raise Exception(f"JSON解析失败: {str(e)}\n响应长度: {len(cleaned_content)} 字符\n错误位置: 第{e.lineno}行, 第{e.colno}列\n建议: 剧本内容可能过长，请尝试缩短剧本或分段处理\n详细日志已保存到: {log_dir}/script_parser_{timestamp}_*.txt")
            else:
                raise Exception(f"JSON解析失败: {str(e)}\n响应长度: {len(cleaned_content)} 字符\n错误位置: 第{e.lineno}行, 第{e.colno}列\n建议: 剧本内容可能过长，请尝试缩短剧本或分段处理\n详细日志已保存到: {log_dir}/script_parser_{timestamp}_*.txt")
        
        # 验证必需字段
        required_keys = ["characters", "locations", "shot_groups"]
        missing_keys = [key for key in required_keys if key not in parsed_data]
        if missing_keys:
            raise Exception(f"返回的JSON缺少必需字段: {', '.join(missing_keys)}")
        
        parsed_data = sanitize_parsed_prop_references(parsed_data, db_props, script_content)
        await _save_log_file_async(
            log_dir,
            f"script_parser_{timestamp}_06_prop_sanitized.json",
            parsed_data,
        )

        # 清理 LLM 幻觉出的场景引用：核实 location_db_id 对照数据库主键 + 名称兜底，
        # 失效 location 被丢弃，shot.location_id 悬空则置 null
        parsed_data = sanitize_parsed_location_references(parsed_data, db_locations, script_content)
        await _save_log_file_async(
            log_dir,
            f"script_parser_{timestamp}_07_location_sanitized.json",
            parsed_data,
        )

        # 剥离台词原文里的【【角色名】】标记：台词内被提到的名字不代表该角色
        # 在分镜画面中，带标记会被参考图提取误判为在场角色（提示词已禁止，
        # 此处做确定性兜底）
        parsed_data = sanitize_dialogue_text_tokens(parsed_data)
        await _save_log_file_async(
            log_dir,
            f"script_parser_{timestamp}_07b_dialogue_text_sanitized.json",
            parsed_data,
        )

        if _should_repair_spatial_layout(segment_context):
            parsed_data = repair_spatial_layout_continuity(parsed_data)
            await _save_log_file_async(
                log_dir,
                f"script_parser_{timestamp}_08_spatial_continuity_repaired.json",
                parsed_data,
            )
        else:
            await _save_log_file_async(
                log_dir,
                f"script_parser_{timestamp}_08_spatial_intent_raw.json",
                parsed_data,
            )

        # 重新组合分镜组，确保每组不超过max_group_duration秒
        parsed_data = await asyncio.to_thread(
            reorganize_shot_groups,
            parsed_data,
            max_group_duration,
            log_dir,
            timestamp,
        )
        
        # 计算总分镜数
        total_shots = sum(len(group.get("shots", [])) for group in parsed_data.get("shot_groups", []))
        
        # 添加默认metadata（如果不存在）
        if "metadata" not in parsed_data:
            from datetime import datetime
            parsed_data["metadata"] = {
                "created_at": datetime.now().isoformat(),
                "max_group_duration": max_group_duration,
                "total_shots": total_shots,
                "total_shot_groups": len(parsed_data.get("shot_groups", [])),
                "total_characters": len(parsed_data.get("characters", [])),
                "total_locations": len(parsed_data.get("locations", []))
            }
        
        # 保存解析总结
        summary = f"""剧本解析总结
{'='*80}

解析时间: {timestamp}
状态: 成功

输入统计:
  - 剧本内容长度: {len(script_content)} 字符
  - 系统提示词长度: {len(system_prompt)} 字符
  - 用户提示词长度: {len(user_prompt)} 字符

LLM响应:
  - 原始响应长度: {len(response_content)} 字符
  - 清理后内容长度: {len(cleaned_content)} 字符
  - 模型: {model or '默认'}
  - 温度: {temperature}
  - Max Tokens: {llm_max_tokens}
  - 结束原因: {llm_finish_reason or '未知'}
  - 推理内容长度: {len(llm_reasoning_content)} 字符

解析结果:
  - 剧本标题: {parsed_data.get('script_title', 'N/A')}
  - 总时长: {parsed_data.get('total_duration', 0)} 秒
  - 画风: {parsed_data.get('style', 'N/A')}
  - 人物数量: {len(parsed_data.get('characters', []))}
  - 场景数量: {len(parsed_data.get('locations', []))}
  - 分镜组数量: {len(parsed_data.get('shot_groups', []))}
  - 分镜总数: {total_shots}

日志文件:
  - script_parser_{timestamp}_01_system_prompt.txt
  - script_parser_{timestamp}_02_user_prompt.txt
  - script_parser_{timestamp}_04_raw_response.txt
  - script_parser_{timestamp}_04_meta.json
  - script_parser_{timestamp}_04b_reasoning.txt
  - script_parser_{timestamp}_05_cleaned_content.txt
  - script_parser_{timestamp}_06_parsed_success.json

所有日志文件已保存到: {log_dir.absolute() if log_dir else 'N/A'}
"""
        await _save_log_file_async(
            log_dir,
            f"script_parser_{timestamp}_00_SUMMARY.txt",
            summary,
        )

        # ② 解析处单镜定向重试：段内 LLM 响应漏写 three_scene_code 的分镜，
        # 在诊断/快照之前就地补写一次（fail-open）。异步 3D 管线开启时代码由
        # spatial_3d_task 后台补齐，这里不重复发请求；仍补不上的走快照诊断与
        # 发布后自动补建（script_split_engine._backfill_missing_three_codes，①）。
        if _three_code_requested(segment_context) and not _spatial_3d_async_enabled():
            await _retry_missing_three_codes(
                parsed_data,
                segment_context,
                three_code_block=three_code_block,
                llm_client=llm_client,
                model=model,
                temperature=temperature,
                auth_token=auth_token,
                vendor_id=vendor_id,
                model_id=model_id,
                enable_thinking=enable_thinking,
                thinking_effort=thinking_effort,
            )

        # 效果模式 3D 代码对账：逐镜核对 three_scene_code，有缺失时落现场快照
        # （见 docs/storyboard/storyboard_script_split_qc.md「three_scene_code 缺失诊断」）。
        await _log_three_code_diagnostics(
            parsed_data,
            segment_context,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            three_code_block=three_code_block,
            json_format_example=json_format_example,
            response_content=response_content,
            reasoning_content=llm_reasoning_content,
            finish_reason=llm_finish_reason,
            scene_image_count=len(scene_images),
        )

        if ENABLE_SCRIPT_PARSER_LOGGING:
            logger.info(f"解析成功，详细日志已保存到: {log_dir}/script_parser_{timestamp}_*.txt")
        else:
            logger.info("解析成功")
        
        return parsed_data
        
    except Exception as e:
        raise Exception(f"剧本解析失败: {str(e)}")


def validate_parsed_script(data: Dict[str, Any]) -> tuple[bool, str]:
    """
    验证解析后的剧本数据结构是否正确（shot_groups 协议）。

    历史上该校验器检查扁平的顶层 shots 数组，与 parse_script_to_shots 实际产出的
    shot_groups[].shots[] 结构不一致，导致长期无人调用。现修正为当前协议，
    拆出可复用的段级/全局校验逻辑，供分段拆分和原调用复用。

    Args:
        data: 解析后的剧本数据

    Returns:
        (是否有效, 错误信息)
    """
    try:
        # 检查必需字段
        required_keys = ["characters", "locations", "shot_groups"]
        for key in required_keys:
            if key not in data:
                return False, f"缺少必需字段: {key}"

        # 验证characters
        if not isinstance(data["characters"], list):
            return False, "characters必须是数组"

        character_ids = set()
        for idx, char in enumerate(data["characters"]):
            if not isinstance(char, dict):
                return False, f"characters[{idx}]不是对象"
            if "id" not in char:
                return False, f"characters[{idx}]缺少id字段"
            if "name" not in char:
                return False, f"characters[{idx}]缺少name字段"
            character_ids.add(char["id"])

        # 验证locations
        if not isinstance(data["locations"], list):
            return False, "locations必须是数组"

        location_ids = set()
        for idx, loc in enumerate(data["locations"]):
            if not isinstance(loc, dict):
                return False, f"locations[{idx}]不是对象"
            if "id" not in loc:
                return False, f"locations[{idx}]缺少id字段"
            if "name" not in loc:
                return False, f"locations[{idx}]缺少name字段"
            location_ids.add(loc["id"])

        # 验证shot_groups
        if not isinstance(data["shot_groups"], list):
            return False, "shot_groups必须是数组"

        for g_idx, group in enumerate(data["shot_groups"]):
            if not isinstance(group, dict):
                return False, f"shot_groups[{g_idx}]不是对象"
            shots = group.get("shots")
            if not isinstance(shots, list):
                return False, f"shot_groups[{g_idx}]缺少shots数组"

            for s_idx, shot in enumerate(shots):
                if not isinstance(shot, dict):
                    return False, f"shot_groups[{g_idx}].shots[{s_idx}]不是对象"
                if "shot_id" not in shot:
                    return False, f"shot_groups[{g_idx}].shots[{s_idx}]缺少shot_id字段"
                if "duration" not in shot:
                    return False, f"shot_groups[{g_idx}].shots[{s_idx}]缺少duration字段"

                # 验证location_id引用
                if "location_id" in shot and shot["location_id"] is not None \
                        and shot["location_id"] not in location_ids:
                    return False, f"shot_groups[{g_idx}].shots[{s_idx}]的location_id '{shot['location_id']}'不存在"

                # 验证characters_present引用
                if "characters_present" in shot:
                    for char_id in shot["characters_present"]:
                        if char_id not in character_ids:
                            return False, f"shot_groups[{g_idx}].shots[{s_idx}]的characters_present包含不存在的character_id '{char_id}'"

        return True, ""

    except Exception as e:
        return False, f"验证过程出错: {str(e)}"


# 便捷函数：直接从剧本文件解析
async def parse_script_file(
    script_file_path: str,
    max_group_duration: int = 15,
    model: Optional[str] = None
) -> Dict[str, Any]:
    """
    从剧本文件解析为结构化数据
    
    Args:
        script_file_path: 剧本文件路径
        max_group_duration: 每个镜头组的最大时长（秒）
        model: 使用的LLM模型
    
    Returns:
        解析后的结构化数据
    """
    with open(script_file_path, 'r', encoding='utf-8') as f:
        script_content = f.read()
    
    return await parse_script_to_shots(
        script_content=script_content,
        max_group_duration=max_group_duration,
        model=model,
        temperature=0.2
    )
