"""
Script split engine - 两阶段编排、上下文构建、合并、局部重试。

见 docs/script/script_parser_incremental_split_design.md §7 §8 §9。
本模块是分段拆分的编排核心，被 task/script_split_task.py（Step 5 worker）调用。
每个方法对应 worker 的一个「单步」，步间释放租约，支持崩溃恢复。

设计要点：
- 阶段一规划只做一次（成功后持久化），MAX_TOKENS 时才局部再规划。
- 阶段二逐段调用 parse_script_to_shots（复用现有提示词/清洗/质检），
  传入 segment_context + strict_json=True + qc_feedback。
- 单段通过校验，或达到 QC 上限后强制接纳合法候选时 commit 检查点。
- 全段完成后合并、全局校验、renumber。
"""
import logging
import asyncio
import functools
import json
import re
from copy import deepcopy
from datetime import datetime
from typing import Dict, Any, List, Optional, Sequence, Tuple

from config.constant import (
    ScriptSplitConstants,
    ScriptSplitQcConstants,
    SpatialPromptConstants,
)
from config.three_scene_constants import ThreeCodeGateConstants
from config.three_world_binding_constants import ThreeWorldBindingConstants
from llm.llm_client_factory import get_llm_client
from llm.script_parser import (
    apply_dialogue_matched_shot_durations,
    compute_segment_content_seconds,
    compute_segment_declared_budget_seconds,
    compute_segment_duration_budget_seconds,
    compute_shot_dialogue_seconds,
    compute_total_duration_target_seconds,
    enforce_total_duration_limit,
    estimate_script_duration_seconds,
    extract_script_declared_duration_seconds,
)
from llm.script_split_qc_agent import create_qc_log_context, run_script_split_qc
from services.script_split_planner import (
    anchorize_script,
    validate_segment_plan,
    extract_script_title_from_excluded,
    plan_to_segments,
)
from services.script_split_registry import (
    AcceptedRegistry,
    rewrite_segment_entity_ids,
    validate_segment_entities,
    validate_segment_spatial_references,
    renumber_global,
)
from services.script_split_strategy import get_script_split_strategy
from services.storyboard_quality_sequence import (
    get_storyboard_quality_sequence_strategy,
)
# 3D 商业实现（取景/站位/轨道/构图/回看/道具注册/描述校对）已迁入
# enterprise 包，统一经门面 Provider 委托调用；主仓编排层用 _spatial_enabled()
# 判断能力，无商业包时 3D 附加流程整体跳过（标准拆分不受影响）。
from services.storyboard_spatial import (
    PropBuildRegistry,
    append_actor_fill_failed_diagnostics,
    append_missing_actor_diagnostics,
    apply_actor_fill_response,
    apply_orbit_sequence,
    apply_review_response,
    build_actor_fill_digest,
    build_space_digest,
    desc_facing_back_conflicts,
    desc_stage_conflicts,
    detect_axis_crossings,
    detect_missing_actors,
    empty_slot_anchor_chain_state,
    format_locked_prop_prompt,
    get_camera_orbit_anchor,
    is_actor_fill_done,
    is_space_review_done,
    is_space_review_pending,
    iter_code_shots,
    list_prop_calls,
    mark_actor_fill_done,
    mark_space_review_done,
    reconcile_desc_sides,
    repair_axis_sequence,
    replay_actor_chain,
    replay_actor_facings,
    repair_code_sequence,
    repair_framing_sequence,
    repair_slot_anchor_sequence,
    should_schedule_space_review,
    stage_block_visibility,
    tan_h_from,
    validate_camera_orbit_structure,
    verify_frame_coverage,
    verify_slot_anchor_conflicts,
)
from services.storyboard_spatial import (
    actor_fill_constant,
    replay_slot_anchor_positions,
    space_review_constant,
)
from services.storyboard_spatial.provider import get_spatial_provider
from services.storyboard_spatial.three_code_gate import three_code_gate
from services.storyboard_spatial.env_glbs import (
    collect_env_glbs_by_world,
    env_glb_from_row,
    normalize_env_glb_url,
    room_bounds_from_spatial_meta,
)
from services.storyboard_spatial.glb_object_anchor import (
    anchor_objects_from_spatial_meta,
    snap_code_actor_anchors,
)
from services.storyboard_spatial.three_code import (
    audit_three_scene_codes_for_shots,
    clamp_three_scene_code_positions,
    list_actor_calls,
    location_segment_starts,
    normalize_entity_name,
    normalize_three_scene_code,
    parse_stage_blocks,
    world_bounds,
)
from services.storyboard_spatial.three_framing import (
    DEFAULT_FRAMING_ASPECT,
    aspect_from_ratio,
    parse_three_code,
)
from services.script_split_character_contract import (
    CHARACTER_CONTRACT_CONFIG_KEY,
    first_character_contract_error_message,
    normalize_characters_by_db_id,
    validate_segment_character_contract,
)
from services.location_structure_guard import (
    bind_and_validate_planned_locations,
    flatten_db_locations,
    validate_full_location_structure,
    validate_segment_location_structure_extended,
    validate_segment_new_roots,
)
from model.script_split_task import ScriptSplitTaskModel, ScriptSplitTask
from utils.sentry_util import SentryUtil
from model.script_split_segment import (
    ScriptSplitSegmentModel,
    SEGMENT_STATUS_COMPLETED,
)

logger = logging.getLogger(__name__)


def _spatial_enabled() -> bool:
    """当前进程 3D 空间商业能力是否可用（Provider 已注册且许可证放行）。

    商业实现（取景/站位修复、空间回看、描述方位校对、道具注册表）
    迁入 enterprise 包后，本编排层的 3D 附加流程全部以此判能力：
    无商业包（社区版/旧商业包/注册失败）时整链跳过，标准拆分不受影响。
    许可证失效时同样跳过（is_available 与 /api/edition 能力位同源，
    2026-12-09 审查修复：此前只判注册不判授权，许可证过期会让拆分段
    在门面抛 LicenseAccessDenied 处晦涩失败，而非按注释承诺的
    「整链跳过、标准拆分照常」降级）。
    """
    from services.storyboard_spatial.provider import is_available

    return is_available()

class EngineError(Exception):
    """engine 单步执行的业务错误。"""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"[{code}] {message}")


class TaskPaused(EngineError):
    """单段达到重试上限或 plan_revision 上界，进入 paused。"""

    def __init__(self, code: str, message: str):
        super().__init__(code, message)


class CancelledByUser(EngineError):
    """协作式取消生效。"""

    def __init__(self):
        super().__init__("cancelled", "用户已取消任务")


class WaitingAuth(EngineError):
    """鉴权失效，进入 waiting_auth。"""

    def __init__(self, message: str = "鉴权失效，请刷新页面后继续"):
        super().__init__("waiting_auth", message)


def _ensure_metadata_dict(holder: Dict[str, Any]) -> Dict[str, Any]:
    """确保 holder['metadata'] 是 dict，返回该 dict。

    模型输出 metadata: null/[] 等非 dict 值时按"缺省"重置为 {}（与旧模型
    无该字段的行为一致）。setdefault 不会覆盖已存在的非 dict 值，直接对
    其赋值/取键会 TypeError/AttributeError，把本已成功的规划/发布拖成
    failed，故统一走本函数兜底。
    """
    metadata = holder.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
        holder["metadata"] = metadata
    return metadata


def _safe_duration_multiplier(cfg: Dict[str, Any]) -> float:
    """读取总分镜时长倍率；0 或非法值表示不限制。

    见 docs/script/script_split_total_duration_control.md。
    """
    try:
        value = float(cfg.get("total_duration_multiplier") or 0)
    except (TypeError, ValueError):
        return 0.0
    if value <= 0:
        return 0.0
    return max(
        ScriptSplitConstants.TOTAL_DURATION_MULTIPLIER_MIN,
        min(ScriptSplitConstants.TOTAL_DURATION_MULTIPLIER_MAX, value),
    )


def _segment_plan_dialogue_chars(
    plan: Dict[str, Any],
    seg: Any,
    script_content: str,
) -> Optional[int]:
    """从阶段一规划中取该段 dialogue_text 的非空白字符数。

    返回 None 表示规划未输出该字段（如企业版自定义提示词），调用方走
    启发式兜底；返回 0 表示规划明确该段无台词，调用方回退旧公式。
    段被 SEGMENT_MAX_SOURCE_CHARS 切成多个 part 时，按 part 原文非空白
    字符数占基段的比例分摊基段台词字数，避免各 part 重复计满整段台词。
    """
    segments = plan.get("segments")
    if not isinstance(segments, list):
        return None
    by_id = {
        str(item.get("segment_id")): item
        for item in segments
        if isinstance(item, dict) and item.get("segment_id")
    }
    segment_id = str(getattr(seg, "segment_id", "") or "")
    item = by_id.get(segment_id)
    is_part = False
    if item is None and "_part_" in segment_id:
        head, _, tail = segment_id.rpartition("_part_")
        if head and tail.isdigit():
            item = by_id.get(head)
            is_part = item is not None
    if item is None:
        return None
    dialogue_text = item.get("dialogue_text")
    if dialogue_text is None:
        return None
    dialogue_chars = len([ch for ch in str(dialogue_text) if not ch.isspace()])
    if not is_part or dialogue_chars <= 0:
        return dialogue_chars
    anchor_map = {b["block_id"]: b for b in anchorize_script(script_content or "")}
    base_content_chars = sum(
        len([ch for ch in str(anchor_map[bid].get("content") or "") if not ch.isspace()])
        for bid in (item.get("block_ids") or [])
        if bid in anchor_map
    )
    part_chars = len([
        ch for ch in str(getattr(seg, "source_content", "") or "") if not ch.isspace()
    ])
    if base_content_chars <= 0:
        return dialogue_chars
    return max(1, round(dialogue_chars * part_chars / base_content_chars))


def _plan_declared_duration_seconds(
    plan: Dict[str, Any],
    script_content: str,
) -> Optional[float]:
    """取剧本自述的标注总时长（秒）：优先阶段一规划提炼值，缺失时正则兜底。

    两侧都按 ScriptSplitConstants.SCRIPT_DURATION_DECLARED_MIN/MAX_SECONDS
    sanity 区间过滤；无效/缺失返回 None。
    """
    raw = plan.get("declared_duration_seconds")
    if raw is not None:
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = None
        if value is not None and (
            ScriptSplitConstants.SCRIPT_DURATION_DECLARED_MIN_SECONDS
            <= value
            <= ScriptSplitConstants.SCRIPT_DURATION_DECLARED_MAX_SECONDS
        ):
            return value
    return extract_script_declared_duration_seconds(script_content)


async def _load_current_db_locations(config: Dict[str, Any]) -> List[Dict[str, Any]]:
    """异步读取当前世界场景树，供独立结构硬门禁使用。"""
    world_id = config.get("world_id")
    if world_id in (None, ""):
        return []
    from model.location import LocationModel

    return await asyncio.to_thread(
        LocationModel.get_tree_by_world,
        int(world_id),
        None,
    ) or []


async def _load_location_worlds_for_task(config: Dict[str, Any]) -> List[Dict[str, Any]]:
    """读取当前世界下已有 3D 布景世界的场景（P0-A 生成侧世界绑定）。

    重拆（场景 world 已存在）时注入 segment_context['location_worlds']，
    让拆分 LLM 看得到 world 代码、以世界为唯一布景真源
    （scene_3d_world_binding_design.md §2.1——根因②的修复：此前 LLM 拆分
    全程看不到 location.three_scene_code，按场景照片重新发明房间，发布
    「非空则复用」丢弃新布景却保留坐标，导致世界坐标系脱钩）。
    首段同样注入：首段无 previous_three_scene_code，世界是它唯一的房间
    依据。DB 读取放 to_thread 线程（AGENTS.md 规则 1）；
    「生成 3D 导演台」关闭或无 world_id 时返回空表（零开销，不查库）。
    """
    if not _director_stage_enabled(config or {}):
        return []
    world_id = (config or {}).get("world_id")
    if world_id in (None, ""):
        return []
    from model.location import LocationModel

    max_chars = ThreeWorldBindingConstants.WORLD_CODE_PROMPT_MAX_CHARS

    def _query() -> List[Dict[str, Any]]:
        result = LocationModel.list_by_world(int(world_id), 1, 500)
        worlds: List[Dict[str, Any]] = []
        for row in (result or {}).get("data") or []:
            # 绑定现成 GLB 环境的场景不注入体块世界：GLB 优先（预览也不叠加
            # 世界），注入 world 会诱导 LLM 在 GLB 房间里再摆一遍体块布景。
            if normalize_env_glb_url(row.get("glb_url")):
                continue
            code = normalize_three_scene_code(row.get("three_scene_code")) or ""
            if not code:
                continue
            if len(code) > max_chars:
                logger.warning(
                    "location %s world_code %d 字符超过注入上限 %d，已截断",
                    row.get("id"), len(code), max_chars,
                )
                code = code[:max_chars]
            worlds.append({"name": row.get("name") or "", "world_code": code})
        return worlds

    return await asyncio.to_thread(_query)


async def _load_env_glbs_for_task(config: Dict[str, Any]) -> List[Dict[str, Any]]:
    """读取当前世界下绑定现成 3D 环境（GLB）的场景清单（spatial_3d_preview_design.md §29）。

    location.glb_url 非空且合法的场景注入 segment_context['env_glbs']
    （[{'name', 'glb_url'}]），拆分 LLM 据此对该场景首镜写
    startScene + loadEnv 替代 makeStage 房间布景。
    DB 读取放 to_thread 线程（AGENTS.md 规则 1）；「生成 3D 导演台」关闭、
    无 world_id 或无绑定场景时返回空表（零开销/零注入，行为与现状一致）。
    """
    if not _director_stage_enabled(config or {}):
        return []
    world_id = (config or {}).get("world_id")
    if world_id in (None, ""):
        return []
    try:
        world_id_int = int(world_id)
    except (TypeError, ValueError):
        return []
    return await asyncio.to_thread(collect_env_glbs_by_world, world_id_int)


def _load_stage_blocks_by_location(parsed: Dict[str, Any]) -> Dict[int, List[Dict[str, Any]]]:
    """发布终检体块数据流（actor_stage_collision_handoff.md C-3①）：
    分解已完成、每镜 db_location_id 已知，查各 location 的 three_scene_code
    并解析成 {location_id: [体块]} 纯数据，供碰撞守卫判定「站立角色嵌家具」。

    同步 DB 调用，调用方必须放 to_thread（AGENTS.md 规则 1）；
    无带 db_location_id 的镜返回空表（零查询开销）。
    """
    location_ids: set = set()
    for group in (parsed.get("shot_groups") or []):
        if not isinstance(group, dict):
            continue
        for shot in (group.get("shots") or []):
            if not isinstance(shot, dict):
                continue
            raw = shot.get("db_location_id")
            if raw in (None, ""):
                continue
            try:
                location_ids.add(int(raw))
            except (TypeError, ValueError):
                continue
    blocks_by_id: Dict[int, List[Dict[str, Any]]] = {}
    if not location_ids:
        return blocks_by_id
    from model.location import LocationModel

    for location_id in sorted(location_ids):
        try:
            row = LocationModel.get_by_id(location_id)
        except Exception:
            logger.exception("发布终检读取 location %s 体块失败", location_id)
            continue
        # 绑定现成 GLB 环境的场景：房间以 GLB 为准，体块世界的碰撞块不参与
        # 终检（避免按过期体块世界误判穿家具）。
        if env_glb_from_row(row):
            continue
        code = normalize_three_scene_code(getattr(row, "three_scene_code", None) or "")
        if not code:
            continue
        blocks_by_id[location_id] = parse_stage_blocks(code)
    return blocks_by_id


def _load_location_worlds_by_id(parsed: Dict[str, Any]) -> List[Dict[str, Any]]:
    """发布终检站位-槽位锚定数据流：查各 db_location_id 的布景世界代码原文，
    供 _repair_slot_anchor_pass 匹配 fixture（槽位锚定的世界唯一真源）。

    返回 [{'name': location 名, 'world_code': 代码}]；同步 DB 调用，调用方必须
    放 to_thread；无带 db_location_id 的镜返回空表（锚定 pass fail-open）。
    """
    location_ids: set = set()
    for group in (parsed.get("shot_groups") or []):
        if not isinstance(group, dict):
            continue
        for shot in (group.get("shots") or []):
            if not isinstance(shot, dict):
                continue
            raw = shot.get("db_location_id")
            if raw in (None, ""):
                continue
            try:
                location_ids.add(int(raw))
            except (TypeError, ValueError):
                continue
    worlds: List[Dict[str, Any]] = []
    if not location_ids:
        return worlds
    from model.location import LocationModel

    for location_id in sorted(location_ids):
        try:
            row = LocationModel.get_by_id(location_id)
        except Exception:
            logger.exception("发布终检读取 location %s 世界失败", location_id)
            continue
        # 绑定现成 GLB 环境的场景：GLB 优先，体块世界不作槽位锚定真源。
        if env_glb_from_row(row):
            continue
        code = normalize_three_scene_code(getattr(row, "three_scene_code", None) or "")
        if not code:
            continue
        worlds.append({
            "name": str(getattr(row, "name", "") or "").strip(),
            "world_code": code,
        })
    return worlds


def _load_room_bounds_by_location(parsed: Dict[str, Any]) -> Dict[int, Dict[str, float]]:
    """发布终检越界钳制数据流：查各 db_location_id 的房间 XZ 包围盒。

    GLB 绑定场景：spatial_json.room 矩形（编辑器保存的世界坐标，原点=地板
    中心，与 GLB 房间同口径）；体块世界场景：回退 world_bounds(three_scene_code)。
    两者皆无则不入表（钳制守卫对该镜 fail-open 跳过，零回归）。

    同步 DB 调用：调用方必须放 to_thread；无带 db_location_id 的镜返回空表。
    """
    location_ids: set = set()
    for group in (parsed.get("shot_groups") or []):
        if not isinstance(group, dict):
            continue
        for shot in (group.get("shots") or []):
            if not isinstance(shot, dict):
                continue
            raw = shot.get("db_location_id")
            if raw in (None, ""):
                continue
            try:
                location_ids.add(int(raw))
            except (TypeError, ValueError):
                continue
    bounds_by_id: Dict[int, Dict[str, float]] = {}
    if not location_ids:
        return bounds_by_id
    from model.location import LocationModel

    for location_id in sorted(location_ids):
        try:
            row = LocationModel.get_by_id(location_id)
        except Exception:
            logger.exception("发布终检读取 location %s 房间包围盒失败", location_id)
            continue
        bounds = room_bounds_from_spatial_meta(getattr(row, "spatial_json", None))
        if bounds is None:
            code = normalize_three_scene_code(getattr(row, "three_scene_code", None) or "")
            if code:
                bounds = world_bounds(code)
        if bounds:
            bounds_by_id[location_id] = bounds
    return bounds_by_id


def _clamp_three_scene_bounds(
    parsed: Dict[str, Any],
    bounds_by_location: Dict[int, Dict[str, float]],
) -> int:
    """发布终检越界钳制：把每镜角色/道具 XZ 站位钳进房间包围盒。

    LLM 站位可能越出房间（2026-12-17 故事板3 分镜3「人物跑到场景外」防复发）：
    确定性改写、零 LLM、幂等（clamp_three_scene_code_positions）。只动
    makeActor/moveActor/makeProp/moveProp 站位，不动机位（景别/越轴守卫管）。
    无 db_location_id / 无包围盒的镜 fail-open 跳过；诊断挂
    shot.location_diagnostics 随 build_storyboard_scenes 落库。返回改写镜数。
    """
    if not bounds_by_location:
        return 0
    repaired = 0
    for group in (parsed.get("shot_groups") or []):
        if not isinstance(group, dict):
            continue
        for shot in (group.get("shots") or []):
            if not isinstance(shot, dict):
                continue
            raw = shot.get("db_location_id")
            if raw in (None, ""):
                continue
            try:
                location_id = int(raw)
            except (TypeError, ValueError):
                continue
            bounds = bounds_by_location.get(location_id)
            if not bounds:
                continue
            code = normalize_three_scene_code(shot.get("three_scene_code"))
            if not code:
                continue
            new_code, diags = clamp_three_scene_code_positions(code, bounds)
            if not diags:
                continue
            shot["three_scene_code"] = new_code
            shot.setdefault("location_diagnostics", []).extend(
                dict(diag) for diag in diags
            )
            repaired += 1
    return repaired


def _collect_shot_location_ids(parsed: Dict[str, Any]) -> set:
    """最终结果里带 db_location_id 的镜所属场景 id 集合（发布终检数据流共用口径）。"""
    location_ids: set = set()
    for group in (parsed.get("shot_groups") or []):
        if not isinstance(group, dict):
            continue
        for shot in (group.get("shots") or []):
            if not isinstance(shot, dict):
                continue
            raw = shot.get("db_location_id")
            if raw in (None, ""):
                continue
            try:
                location_ids.add(int(raw))
            except (TypeError, ValueError):
                continue
    return location_ids


def _load_glb_anchor_objects_by_location(parsed: Dict[str, Any]) -> Dict[int, List[Dict[str, Any]]]:
    """发布终检参照物锚定数据流：查各 db_location_id 绑定 GLB 的场景的空间元数据物体清单。

    体块世界的固定件锚定走 three_slot_anchor（世界代码为真源），本表只收 GLB
    场景（glb_url 非空）——它们的固定件只存在于 spatial_json。无元数据物体 /
    查询失败的场景不入表（守卫对该镜 fail-open 跳过）。同步 DB 调用：调用方
    必须放 to_thread；无带 db_location_id 的镜返回空表。
    """
    from model.location import LocationModel

    objects_by_id: Dict[int, List[Dict[str, Any]]] = {}
    for location_id in sorted(_collect_shot_location_ids(parsed)):
        try:
            row = LocationModel.get_by_id(location_id)
        except Exception:
            logger.exception("发布终检读取 location %s 参照物清单失败", location_id)
            continue
        if not env_glb_from_row(row):
            continue
        objects = anchor_objects_from_spatial_meta(getattr(row, "spatial_json", None))
        if objects:
            objects_by_id[location_id] = objects
    return objects_by_id


def _snap_three_scene_anchors(
    task_id: Any,
    parsed: Dict[str, Any],
    objects_by_location: Dict[int, List[Dict[str, Any]]],
    bounds_by_location: Dict[int, Dict[str, float]],
) -> int:
    """发布终检参照物锚定：按角色调用里的 near 声明校验站位，过远则吸附（glb_object_anchor）。

    真机 2026-12-20 画布工作流 14：提示词带着 GLB 房间 5.02×4.5m、卷帘门在
    z=-2.17 的元数据，模型仍把「站在卷帘闸下」的角色摆到 z=2.6——越界钳制只能
    拉回房间内（z=1.95），修不了「点名了参照物却站反」。守卫不猜参照物，只认
    模型在 makeActor/moveActor options 里显式写的 near: '<物体名>'；确定性改写、
    零 LLM、幂等，只动站位（房间摆反时同步镜像朝向），不动机位（取景守卫随后
    对准）。无 db_location_id / 无元数据物体的镜 fail-open 跳过；诊断挂
    shot.location_diagnostics（按 message 去重，重入不堆叠）。返回有诊断的镜数
    （含「点名的物体对不上」告警）。末尾一行遵守率日志：模型不点名时坐标
    一律不动，守卫有没有生效只能从这里看。
    """
    if not objects_by_location:
        return 0
    touched = 0
    stats: Dict[str, int] = {"shots": 0}
    for group in (parsed.get("shot_groups") or []):
        if not isinstance(group, dict):
            continue
        for shot in (group.get("shots") or []):
            if not isinstance(shot, dict):
                continue
            raw = shot.get("db_location_id")
            if raw in (None, ""):
                continue
            try:
                location_id = int(raw)
            except (TypeError, ValueError):
                continue
            objects = objects_by_location.get(location_id)
            if not objects:
                continue
            code = normalize_three_scene_code(shot.get("three_scene_code"))
            if not code:
                continue
            stats["shots"] += 1
            new_code, diags = snap_code_actor_anchors(
                code, objects, room=bounds_by_location.get(location_id), stats=stats,
            )
            if not diags:
                continue
            if new_code != code:
                shot["three_scene_code"] = new_code
            diagnostics = shot.get("location_diagnostics")
            if not isinstance(diagnostics, list):
                diagnostics = []
            seen_messages = {
                str(entry.get("message") or "")
                for entry in diagnostics
                if isinstance(entry, dict)
            }
            appended = False
            for diag in diags:
                message = str(diag.get("message") or "")
                logger.info(
                    "task %s 镜 %s 参照物锚定守卫： %s", task_id, shot.get("shot_id"), message,
                )
                if message in seen_messages:
                    continue
                diagnostics.append(dict(diag))
                appended = True
            if appended:
                shot["location_diagnostics"] = diagnostics
                touched += 1
    logger.info(
        "task %s 参照物锚定：GLB 场景镜 %d、角色调用 %d、点名 near %d、有诊断 %d 镜"
        "（点名数明显少于调用数 = 模型没按约定写 near，守卫无从校正）",
        task_id, stats["shots"], stats.get("calls", 0), stats.get("declared", 0), touched,
    )
    return touched


async def _ensure_task_character_contract(
    task: ScriptSplitTask,
    config: Dict[str, Any],
) -> Dict[str, Any]:
    """返回任务级不可变角色快照，并为升级前活跃任务补齐一次。"""
    existing = config.get(CHARACTER_CONTRACT_CONFIG_KEY)
    if isinstance(existing, dict) and isinstance(existing.get("characters"), list):
        return existing
    # 新任务一定在 API 创建阶段持久化数据库快照。升级前活跃任务不能在 worker
    # 中重新读一个随时间变化的角色库，只能用已接受注册表固化兼容快照。
    registry_characters = (task.get_accepted_registry() or {}).get("characters") or []
    contract_characters = []
    for character in registry_characters:
        if not isinstance(character, dict):
            continue
        db_id = character.get("character_db_id")
        name = str(character.get("name") or "").strip()
        if db_id in (None, "") or not name:
            continue
        contract_characters.append({
            "character_db_id": db_id,
            "canonical_name": name,
        })
    contract = {
        "version": ScriptSplitConstants.CHARACTER_CONTRACT_VERSION,
        "world_id": config.get("world_id"),
        "characters": contract_characters,
        "legacy_fallback": True,
    }
    config[CHARACTER_CONTRACT_CONFIG_KEY] = contract
    # 兼容快照只存在当前内存任务中；新任务的数据库快照已由 API 创建阶段持久化。
    # 不在 worker 中写回基于历史结果推导的弱真值，避免把它误当成数据库权威快照。
    task.request_config = config
    return contract


async def _validate_segment_location_structure(
    parsed: Dict[str, Any],
    config: Dict[str, Any],
    plan: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """L1：段级扩展硬门禁（locations + space_unit/registry 引用）。"""
    return validate_segment_location_structure_extended(
        parsed,
        await _load_current_db_locations(config),
        plan=plan,
    )


def _planned_location_hard_errors(
    plan: Dict[str, Any],
    db_locations: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], bool]:
    """对已编译 plan 的 registry locations 做 L0 复检。

    validate_full_location_structure 会把可修复的父级冲突就地按数据库层级
    对齐在 bound 副本上；这里将修复后的 bound 回写 compiled_registry.locations，
    并返回 (errors, locations_changed)。locations_changed 为 True 时调用方必须
    持久化（见 _persist_realigned_plan_locations），否则 compiled_registry、
    segment_plan_json 与 accepted_registry_json 会继续携带旧层级下发段生成。
    """
    registry = plan.get("compiled_registry") or {}
    if not isinstance(registry, dict):
        return [], False
    locations = registry.get("locations") or []
    if not locations:
        return [], False
    bound, errors = bind_and_validate_planned_locations(
        locations,
        db_locations,
        spatial_world=registry.get("spatial_world")
        if isinstance(registry.get("spatial_world"), dict)
        else plan.get("spatial_world"),
    )
    changed = bound != locations
    if changed:
        registry["locations"] = bound
    return errors, changed


def _persist_realigned_plan_locations(task: ScriptSplitTask, plan: Dict[str, Any]) -> None:
    """L0 复检按数据库层级修复规划 locations 后，持久化 plan 并同步 accepted registry。

    accepted_registry 在生成期可能已接纳段级新实体，不能整体用 compiled_registry
    覆盖；仅按内部 id 用修复后的规划 locations 更新对应条目。
    """
    registry = plan.get("compiled_registry") or {}
    bound_locations = [
        item for item in (registry.get("locations") or [])
        if isinstance(item, dict)
    ]
    ScriptSplitTaskModel.save_field(task.id, segment_plan_json=plan)
    accepted = task.get_accepted_registry()
    if not isinstance(accepted, dict):
        return
    accepted_locations = accepted.get("locations")
    if not isinstance(accepted_locations, list) or not accepted_locations:
        return
    bound_by_id = {
        str(loc.get("id")): loc
        for loc in bound_locations
        if loc.get("id") not in (None, "")
    }
    updated = False
    for index, loc in enumerate(accepted_locations):
        if not isinstance(loc, dict):
            continue
        repaired = bound_by_id.get(str(loc.get("id") or ""))
        if repaired is not None and repaired != loc:
            accepted_locations[index] = deepcopy(repaired)
            updated = True
    if updated:
        ScriptSplitTaskModel.save_field(task.id, accepted_registry_json=accepted)


async def _revalidate_saved_full_location_graph(
    task_id: int,
    current_segment: Any,
    current_parsed: Dict[str, Any],
    config: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """恢复合并级硬错误时，用所有保存候选重建全量 location 图复检。"""
    segments = await asyncio.to_thread(ScriptSplitSegmentModel.get_all, task_id)
    locations: List[Dict[str, Any]] = []
    for segment in segments:
        parsed = (
            current_parsed
            if int(segment.segment_index) == int(current_segment.segment_index)
            else segment.get_parsed_result()
        ) or {}
        locations.extend(
            location for location in (parsed.get("locations") or [])
            if isinstance(location, dict)
        )
    return validate_full_location_structure(
        {"locations": locations},
        await _load_current_db_locations(config),
    )


def _first_hard_gate_error(errors: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    return next(
        (error for error in errors if isinstance(error, dict) and error.get("_hard_gate")),
        None,
    )


def _pause_for_hard_gate(errors: List[Dict[str, Any]]) -> None:
    first = _first_hard_gate_error(errors) or {}
    raise TaskPaused(
        str(first.get("code") or "location_structure_invalid"),
        str(first.get("message") or "场景父级结构不合法，请修正后继续"),
    )


def _pause_for_character_contract(errors: List[Dict[str, Any]]) -> None:
    raise TaskPaused(
        ScriptSplitConstants.ERROR_CHARACTER_PROMPT_CONTRACT_INVALID,
        first_character_contract_error_message(errors),
    )


# ---- 单步统一预算（2026-12-04，见设计文档 §17）----
# worker 单步开始即建立 loop.time() + WORKER_STEP_TIMEOUT_SECONDS 的绝对
# deadline（task/script_split_task.py），串行与 quality 并行子任务共享。
# 以下辅助把剩余时间分配给回看/描述校对/QC：回看取自身上限与剩余预算的
# 较小值，校对共享总预算，QC 只使用剩余时间，保证「回看补丁落库 → 校对 →
# 校验/QC → 写检查点」能在看门狗到点前完成，避免恢复后重复付费回看。


def _step_remaining_seconds(step_deadline: Optional[float]) -> Optional[float]:
    """单步绝对 deadline 的剩余秒数；无 deadline（旧调用方/测试）返回 None。"""
    if step_deadline is None:
        return None
    return step_deadline - asyncio.get_running_loop().time()


def _review_timeout_seconds(step_deadline: Optional[float]) -> float:
    """回看可用预算：自身上限与「剩余 − 校对总预算 − 落库/QC预留 − 安全余量」
    的较小值；<= 0 时调用方跳过付费回看（fail-open 保留第一稿并落 done）。"""
    timeout = float(ScriptSplitConstants.SPACE_REVIEW_TIMEOUT_SECONDS)
    remaining = _step_remaining_seconds(step_deadline)
    if remaining is None:
        return timeout
    reserve = (
        ScriptSplitConstants.DESC_RECONCILE_TOTAL_TIMEOUT_SECONDS
        + ScriptSplitConstants.SEGMENT_STORE_QC_RESERVE_SECONDS
        + ScriptSplitConstants.WORKER_STEP_BUDGET_MARGIN_SECONDS
    )
    return min(timeout, remaining - reserve)


def _actor_fill_timeout_seconds(step_deadline: Optional[float]) -> float:
    """角色定向补写可用预算：与回看同款收口（自身上限与「剩余 − 校对总预算 −
    落库/QC预留 − 安全余量」的较小值）；<= 0 时调用方跳过付费补写
    （fail-open 保留第一稿并落 done）。"""
    timeout = float(ScriptSplitConstants.ACTOR_FILL_TIMEOUT_SECONDS)
    remaining = _step_remaining_seconds(step_deadline)
    if remaining is None:
        return timeout
    reserve = (
        ScriptSplitConstants.DESC_RECONCILE_TOTAL_TIMEOUT_SECONDS
        + ScriptSplitConstants.SEGMENT_STORE_QC_RESERVE_SECONDS
        + ScriptSplitConstants.WORKER_STEP_BUDGET_MARGIN_SECONDS
    )
    return min(timeout, remaining - reserve)


def _desc_reconcile_budget_seconds(step_deadline: Optional[float]) -> float:
    """描述校对总预算：自身上限与「剩余 − 落库/QC预留 − 安全余量」的较小值。"""
    budget = float(ScriptSplitConstants.DESC_RECONCILE_TOTAL_TIMEOUT_SECONDS)
    remaining = _step_remaining_seconds(step_deadline)
    if remaining is None:
        return budget
    reserve = (
        ScriptSplitConstants.SEGMENT_STORE_QC_RESERVE_SECONDS
        + ScriptSplitConstants.WORKER_STEP_BUDGET_MARGIN_SECONDS
    )
    return min(budget, remaining - reserve)


def _qc_timeout_seconds(step_deadline: Optional[float]) -> float:
    """QC 只使用剩余时间（扣安全余量）；无 deadline 时维持旧看门狗等值行为。"""
    if step_deadline is None:
        return float(ScriptSplitConstants.WORKER_STEP_TIMEOUT_SECONDS)
    remaining = _step_remaining_seconds(step_deadline) or 0.0
    return max(1.0, remaining - ScriptSplitConstants.WORKER_STEP_BUDGET_MARGIN_SECONDS)


def _build_plan_validation_payload(
    task_id: int,
    plan_kind: str,
    attempt: int,
    plan: Optional[Dict[str, Any]],
    finish_reason: Optional[str],
    passed: bool,
    errors: List[Dict[str, Any]],
    log_context=None,
) -> Dict[str, Any]:
    """构造不包含认证信息的规划校验诊断摘要。"""
    plan_data = plan if isinstance(plan, dict) else {}
    segments = plan_data.get("segments")
    if not isinstance(segments, list):
        segments = []
    safe_errors = list(errors or [])
    parse_error = getattr(log_context, "parse_error", None)
    if parse_error:
        safe_errors.insert(0, {
            "code": "plan_json_parse_failed",
            "message": parse_error,
        })
    segment_summaries = []
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        segment_summaries.append({
            "segment_id": segment.get("segment_id"),
            "block_ids": segment.get("block_ids") or [],
        })
    return {
        "task_id": task_id,
        "plan_kind": plan_kind,
        "attempt": attempt,
        "passed": bool(passed),
        "finish_reason": finish_reason,
        "segment_count": len(segment_summaries),
        "errors": safe_errors,
        "segments": segment_summaries,
    }


def _build_plan_call_failure_payload(
    task_id: int,
    plan_kind: str,
    attempt: int,
    error_code: str,
    message: str,
) -> Dict[str, Any]:
    return {
        "task_id": task_id,
        "plan_kind": plan_kind,
        "attempt": attempt,
        "passed": False,
        "finish_reason": None,
        "segment_count": 0,
        "errors": [{"code": error_code, "message": message}],
        "segments": [],
    }


# ---- 单步：阶段一规划 ----

def _load_plan_checkpoint(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """从 request_config 读取规划重试检查点（无则返回空 dict）。"""
    checkpoint = cfg.get(ScriptSplitConstants.PLAN_CHECKPOINT_CONFIG_KEY)
    return checkpoint if isinstance(checkpoint, dict) else {}


def _save_plan_checkpoint(
    task: ScriptSplitTask,
    cfg: Dict[str, Any],
    checkpoint: Optional[Dict[str, Any]],
) -> None:
    """把规划重试检查点写回 request_config（None 表示清除）。

    request_config 整体覆盖保存；cfg 必须是 task.get_request_config() 的
    返回值，避免携带内存态兼容快照（如 legacy character contract）。
    """
    cfg = dict(cfg)
    if checkpoint is None:
        cfg.pop(ScriptSplitConstants.PLAN_CHECKPOINT_CONFIG_KEY, None)
    else:
        cfg[ScriptSplitConstants.PLAN_CHECKPOINT_CONFIG_KEY] = checkpoint
    task.request_config = cfg
    ScriptSplitTaskModel.save_field(task.id, request_config=cfg)


def _raise_plan_retry_exhausted(
    last_errors: List[Dict[str, Any]],
    attempt: int,
) -> None:
    """规划重试预算耗尽：以首个错误为因暂停（对齐段级 max_retries 语义）。"""
    first = (last_errors[0] if last_errors else {}) or {}
    detail = str(first.get("message") or f"规划失败，已重试 {attempt} 次")
    raise TaskPaused(
        str(first.get("code") or "plan_failed"),
        detail,
    )


async def step_plan(task: ScriptSplitTask) -> None:
    """执行阶段一语义分段规划（仅在无计划时执行一次）。

    成功后持久化分段计划到 task 和 segment 表。
    校验失败的重试跨 tick 持久化（request_config 检查点）：一个 tick 最多
    一次 LLM 调用，重试上界 PLAN_MAX_RETRIES；超过则 paused。
    """
    from llm.script_segment_planner import (
        create_plan_log_context,
        plan_segments,
        write_plan_validation_log,
    )

    cfg = task.get_request_config()
    script = task.script_content or ""
    strategy = get_script_split_strategy(cfg.get("sequence_mode", "speed"))

    # 已有计划：L0 复检（历史 plan 可能含非法新顶层）；不通过则清空并重规划
    existing_plan = task.get_segment_plan()
    if existing_plan:
        db_locations = await _load_current_db_locations(cfg)
        hard_errors, locations_realigned = _planned_location_hard_errors(
            existing_plan, db_locations,
        )
        if not hard_errors:
            if locations_realigned:
                # 父级冲突已按数据库自动对齐：回写持久化，避免旧层级继续下发
                _persist_realigned_plan_locations(task, existing_plan)
            logger.info("task %s 已有分段计划，跳过规划", task.id)
            return
        logger.warning(
            "task %s 已有计划未通过场景结构 L0 复检，将重规划: %s",
            task.id,
            [error.get("code") for error in hard_errors],
        )
        # save_field 会跳过 None；用空对象清空计划，迫使本步重新规划
        ScriptSplitTaskModel.save_field(
            task.id,
            segment_plan_json={},
            accepted_registry_json={},
            total_segment_count=0,
            completed_segment_count=0,
        )
        # 重新规划给满重试预算：清掉可能残留的上一轮规划检查点
        if _load_plan_checkpoint(cfg):
            _save_plan_checkpoint(task, cfg, None)

    anchors = anchorize_script(script)
    if not anchors:
        raise EngineError("empty_script", "剧本为空，无法分段")

    db_locations = await _load_current_db_locations(cfg)
    plan = None
    planning_prompt = strategy.build_planning_prompt(
        anchors,
        ScriptSplitConstants.SEGMENT_MAX_OUTPUT_TOKENS,
        db_locations=db_locations,
    )
    # 规划与段级生成遵守同一约束：一个 tick 最多一次 LLM 调用（设计文档 §8）。
    # 效果模式 + thinking 模型单次规划可达数分钟，若本 tick 内连续重试，
    # 多轮调用共享 WORKER_STEP_TIMEOUT_SECONDS 看门狗预算，第二次调用会
    # 被 540s 看门狗误杀为 step_watchdog_timeout 且丢失全部规划进度。
    checkpoint = _load_plan_checkpoint(cfg)
    attempt = int(checkpoint.get("attempt") or 0)
    last_errors: List[Dict[str, Any]] = [
        error for error in (checkpoint.get("last_errors") or [])
        if isinstance(error, dict)
    ]
    if attempt >= ScriptSplitConstants.PLAN_MAX_RETRIES:
        _raise_plan_retry_exhausted(last_errors, attempt)

    if _is_cancelled(task.id):
        raise CancelledByUser()

    feedback = None
    if last_errors:
        feedback = _format_plan_errors(last_errors)
    log_context = create_plan_log_context(task.id, "initial", attempt + 1)
    try:
        raw_plan, finish_reason = await plan_segments(
            anchors=anchors,
            model=cfg.get("model") or "deepseek-v4-flash",
            auth_token=task.auth_token,
            vendor_id=cfg.get("vendor_id"),
            model_id=cfg.get("model_id"),
            enable_thinking=cfg.get("enable_thinking", False),
            thinking_effort=cfg.get("thinking_effort", "medium"),
            timeout_seconds=ScriptSplitConstants.LLM_TIMEOUT_SECONDS,
            feedback=feedback,
            log_context=log_context,
            prompt_override=planning_prompt,
        )
    except asyncio.TimeoutError:
        await write_plan_validation_log(
            log_context,
            _build_plan_call_failure_payload(
                task.id,
                "initial",
                attempt + 1,
                "plan_timeout",
                "规划模型调用超时",
            ),
        )
        raise EngineError("plan_timeout", "规划模型调用超时")
    except Exception as e:
        msg = str(e)
        await write_plan_validation_log(
            log_context,
            _build_plan_call_failure_payload(
                task.id,
                "initial",
                attempt + 1,
                "plan_call_failed",
                "规划模型调用失败",
            ),
        )
        if _is_auth_error(msg):
            raise WaitingAuth()
        raise EngineError("plan_call_failed", msg)

    ok, errors = validate_segment_plan(raw_plan, anchors)
    compiled_plan = raw_plan
    if ok:
        try:
            compiled_plan = strategy.compile_plan(
                raw_plan,
                anchors,
                db_locations=db_locations,
            )
        except ValueError as exc:
            ok = False
            message = str(exc)
            code = "quality_plan_invalid"
            if "new_root_location_forbidden" in message:
                code = "new_root_location_forbidden"
            elif "location_parent" in message:
                code = "location_parent_invalid"
            elif "planned_space_unit_location_unbound" in message:
                code = "planned_space_unit_location_unbound"
            errors = [{
                "code": code,
                "message": message,
                "_hard_gate": code != "quality_plan_invalid",
            }]
    await write_plan_validation_log(
        log_context,
        _build_plan_validation_payload(
            task.id,
            "initial",
            attempt + 1,
            raw_plan,
            finish_reason,
            ok,
            errors,
            log_context,
        ),
    )
    if ok:
        plan = compiled_plan
    else:
        attempt += 1
        _save_plan_checkpoint(task, cfg, {
            "attempt": attempt,
            "last_errors": errors,
        })
        logger.warning("task %s 规划第 %d 次失败: %s", task.id, attempt, errors)
        if attempt >= ScriptSplitConstants.PLAN_MAX_RETRIES:
            _raise_plan_retry_exhausted(errors, attempt)
        # 检查点已持久化，正常结束本 tick；下个 tick 携带 feedback 重试
        return

    # 规划成功：清除重试检查点（若存在），再持久化计划
    if checkpoint:
        _save_plan_checkpoint(task, cfg, None)

    # 非正文排除区：记录被排除 block，并提取剧名供合并阶段回填 script_title
    raw_excluded = plan.get("excluded_block_ids")
    if not isinstance(raw_excluded, list):
        raw_excluded = []
    anchor_map = {b["block_id"]: b for b in anchors}
    excluded_blocks = [anchor_map[bid] for bid in raw_excluded if bid in anchor_map]
    if excluded_blocks:
        excluded_title = extract_script_title_from_excluded(excluded_blocks)
        plan_metadata = _ensure_metadata_dict(plan)
        if excluded_title:
            plan_metadata["script_title"] = excluded_title
        logger.info(
            "task %s 规划排除非正文 block %s，提取剧名: %s",
            task.id,
            [b.get("block_id") for b in excluded_blocks],
            excluded_title or "（无标题行）",
        )

    # 持久化计划
    segs = plan_to_segments(plan, anchors)
    ScriptSplitTaskModel.update_plan(task.id, plan, plan_revision=0,
                                     total_segment_count=len(segs))
    compiled_registry = plan.get("compiled_registry")
    if isinstance(compiled_registry, dict):
        ScriptSplitTaskModel.save_field(
            task.id,
            accepted_registry_json=compiled_registry,
        )
    # 一次性写入全部 segment 检查点；空计划会在模型层拒绝。
    ScriptSplitSegmentModel.replace_all(task.id, segs)
    ScriptSplitTaskModel.update_status(
        task.id, ScriptSplitConstants.STATUS_GENERATING,
        phase="segment_generation", progress=10,
    )


# ---- 单步：阶段二生成单个段 ----

async def step_generate_segment(
    task: ScriptSplitTask,
    _segment=None,
    _parallel_child: bool = False,
    _all_segments=None,
    step_deadline: Optional[float] = None,
) -> None:
    """生成下一个未完成段（断点续传从第一个未完成段继续）。

    调用失败受 SEGMENT_MAX_RETRIES 保护；质检最多修正 qc_max_rounds 轮，
    耗尽后采用最后一轮合法候选继续。
    step_deadline：worker 单步的绝对 deadline（loop.time() 基准），串行与
    quality 并行子任务共享；回看/描述校对/QC 按剩余预算收口（见 §17）。
    """
    from llm.script_parser import parse_script_to_shots
    cfg = task.get_request_config()
    strategy = get_script_split_strategy(cfg.get("sequence_mode", "speed"))
    plan = task.get_segment_plan() or {}
    character_contract = await _ensure_task_character_contract(task, cfg)
    if strategy.parallel_enabled and not _parallel_child:
        await _step_generate_parallel_batch(task, strategy, step_deadline=step_deadline)
        return

    seg = _segment or ScriptSplitSegmentModel.get_first_uncompleted(task.id)
    if seg is None:
        # 无未完成段时立即验证检查点并合并，避免进入空 merging 循环。
        await step_merge(task)
        return

    if _is_cancelled(task.id):
        raise CancelledByUser()

    # 纵深防御：任何内部计数器失灵导致段被无限重新领取时，这里兜底暂停，
    # 避免每 tick 重复付费 LLM 调用（2026-12-11 任务 345 事故）。
    _guard_segment_attempt_limit(task, seg)

    registry = _load_registry(task)
    ScriptSplitSegmentModel.mark_generating(task.id, seg.segment_index)
    ScriptSplitTaskModel.save_field(
        task.id, current_segment_index=seg.segment_index,
    )

    # 构建段上下文
    # P0-A 生成侧世界绑定：先在 to_thread 线程中读权威布景世界（重拆场景
    # 非 world_code 为空的 location；导演台关闭时返回空表零开销）。
    location_worlds = await _load_location_worlds_for_task(cfg)
    # 现成 3D 环境（GLB）清单：glb_url 绑定的场景注入 env_glbs，
    # 拆分 LLM 对这些场景首镜写 loadEnv 替代 makeStage 布景（无绑定时空表）。
    env_glbs = await _load_env_glbs_for_task(cfg)
    segment_context = _build_segment_context(
        task, seg, registry, location_worlds=location_worlds,
        env_glbs=env_glbs,
    )
    segment_context.update(strategy.build_segment_context(plan, seg.segment_id))
    if _parallel_child:
        # 依赖感知：优先用 build_runtime_segment_context（按依赖类型注入真实 handoff，
        # 见设计文档 §9.2/§20.2）。仅当策略未提供该方法（如非 quality）时回退到旧逻辑。
        if _all_segments is not None and hasattr(strategy, "build_runtime_segment_context"):
            # handoff 是 previous_three_scene_code 的唯一真源；依赖未满足时清空
            # 串行兜底值，避免无关段代码污染 three.js 代码链 prompt。
            # previous_location_key 与 seed 同源（串行段尾镜），随 seed 一并
            # 清空——runtime handoff 未提供时审计按「location 未知」fail-open。
            segment_context.pop("previous_three_scene_code", None)
            segment_context.pop("previous_location_key", None)
            segment_context.update(
                strategy.build_runtime_segment_context(plan, seg, _all_segments)
            )
        else:
            contract = segment_context.get("spatial_contract") or {}
            segment_context["previous_tail_summary"] = []
            segment_context["continuity_state"] = contract.get("continuity_in") or {}
    total = task.total_segment_count or 1

    last_errors: List[Dict[str, Any]] = []
    last_parsed_result: Optional[Dict[str, Any]] = None
    enable_qc = bool(cfg.get("enable_qc", False))
    try:
        qc_max_rounds = int(
            cfg.get("qc_max_rounds", ScriptSplitQcConstants.DEFAULT_MAX_ROUNDS)
        )
    except (TypeError, ValueError):
        qc_max_rounds = ScriptSplitQcConstants.DEFAULT_MAX_ROUNDS
    qc_max_rounds = max(
        ScriptSplitQcConstants.MIN_MAX_ROUNDS,
        min(ScriptSplitQcConstants.MAX_MAX_ROUNDS, qc_max_rounds),
    )
    # 一个 scheduler tick 最多调用一次 LLM。上一 tick 的完整候选和错误已经
    # 持久化在 segment 中，本 tick 只负责继续一次定向修复，避免多轮调用共享
    # 同一个 360s watchdog 预算。
    attempt_count = int(seg.attempt_count or 0)
    last_errors = seg.get_validation_errors()
    last_parsed_result = seg.get_parsed_result()
    call_failure_count = max(
        [int(e.get("_call_failure_count", 0) or 0) for e in last_errors] or [0]
    )
    qc_rounds = max(
        [int(e.get("_qc_round", 0) or 0) for e in last_errors] or [0]
    )
    character_hard_rounds = max(
        [int(e.get("_character_hard_round", 0) or 0) for e in last_errors] or [0]
    )
    # 角色定向补写子阶段（回看之前，每段最多一次）：提示词提到但本场景段 3D
    # 链上没有的角色，是否补由模型逐角色判定（提到≠在场）。有候选才占用本
    # tick 的那一次 LLM 调用，落 done 检查点后 return，下一 tick 才进回看——回看
    # 摘要因此能看到补进去的人偶并继续修坐标。失败/模型判不在场都 fail-open，
    # 结论已确定故同样落 done，不重试、不重复付费。
    if (
        _actor_fill_available()
        and isinstance(last_parsed_result, dict)
        and not is_actor_fill_done(last_errors)
        and (is_space_review_pending(last_errors) or is_space_review_done(last_errors))
        and three_code_gate(segment_context) == ThreeCodeGateConstants.REQUESTED
    ):
        actor_candidates = detect_missing_actors(
            last_parsed_result,
            [_shot_location_key(shot) for shot in _iter_parsed_shots(last_parsed_result)],
            (segment_context or {}).get("location_worlds"),
        )
        if actor_candidates:
            filled = await _run_three_actor_fill(
                task, seg, last_parsed_result, actor_candidates, segment_context, cfg,
                step_deadline=step_deadline,
            )
            if _is_cancelled(task.id):
                raise CancelledByUser()
            # 补进去的人偶要过既有守卫（碰撞/取景/orbit/槽位锚定），否则新站位
            # 不会被校验；与回看补丁后的重跑同口径。
            _repair_three_scene_framing(filled, segment_context)
            ScriptSplitSegmentModel.save_post_processing_checkpoint(
                task.id,
                seg.segment_index,
                mark_actor_fill_done(last_errors),
                parsed_result=filled,
            )
            logger.info(
                "task %s 段 %s 3D 角色补写检查点已落库（候选 %d 个），下一 tick 进入空间回看",
                getattr(task, "id", ""),
                getattr(seg, "segment_id", ""),
                len(actor_candidates),
            )
            return
    if _spatial_enabled() and is_space_review_done(last_errors) and isinstance(last_parsed_result, dict):
        # 回看补丁已落库（post-processing 检查点）：恢复时优先识别 done，
        # 直接从已补丁 parsed 继续描述校对/校验/QC，不再首稿 parse 或付费回看。
        #
        # qc_rounds 必须传持久化值（2026-12-11 修复）：本分支每个 tick 都会再次
        # 命中（save_failure 保留 space_review_done 标记），若传 0，
        # _store_parsed_segment 落库的 _qc_round 永远是 1，既到不了
        # qc_max_rounds（强制接纳）也到不了重试上限（_call_failure_count 恒 0），
        # 段保持 failed 被无限重新领取并每轮付费（任务 345 事故：8397 次尝试）。
        await _reconcile_desc_sides_logged(
            task, seg, last_parsed_result, segment_context, cfg,
            step_deadline=step_deadline,
        )
        await _store_parsed_segment(
            task=task,
            seg=seg,
            parsed=last_parsed_result,
            cfg=cfg,
            plan=plan,
            registry=registry,
            strategy=strategy,
            total=total,
            parallel_child=_parallel_child,
            segment_context=segment_context,
            enable_qc=enable_qc,
            qc_max_rounds=qc_max_rounds,
            qc_rounds=qc_rounds,
            call_failure_count=call_failure_count,
            character_contract=character_contract,
            character_hard_rounds=character_hard_rounds,
            generation_attempt=attempt_count + 1,
            step_deadline=step_deadline,
        )
        return
    if _spatial_enabled() and is_space_review_pending(last_errors) and isinstance(last_parsed_result, dict):
        parsed = await _run_three_space_review(
            task, seg, last_parsed_result, segment_context, cfg,
            step_deadline=step_deadline,
        )
        _repair_three_scene_framing(parsed, segment_context)
        # 回看返回并 framing 后、描述校对/QC 前，立即把已补丁 parsed + done
        # 标记落库（post-processing 检查点，不增加 attempt_count）：此后无论
        # 看门狗暂停还是进程崩溃，恢复都凭 done 直接续跑校对/校验/QC，
        # 不重复付费回看。回看 fail-open（保留第一稿）同样落 done——
        # 回看结果已确定，重试不会改变结论。
        ScriptSplitSegmentModel.save_post_processing_checkpoint(
            task.id,
            seg.segment_index,
            mark_space_review_done(last_errors),
            parsed_result=parsed,
        )
        # 回看的补丁落地后再对描述：先看 _reconcile_desc_sides_logged 挂点说明。
        await _reconcile_desc_sides_logged(
            task, seg, parsed, segment_context, cfg, step_deadline=step_deadline,
        )
        # qc_rounds 传持久化值而非 0，理由同上面的 done 分支：本 tick 落库的
        # _qc_round 必须是「已发生的 QC 轮次 + 1」，否则计数器原地踏步。
        await _store_parsed_segment(
            task=task,
            seg=seg,
            parsed=parsed,
            cfg=cfg,
            plan=plan,
            registry=registry,
            strategy=strategy,
            total=total,
            parallel_child=_parallel_child,
            segment_context=segment_context,
            enable_qc=enable_qc,
            qc_max_rounds=qc_max_rounds,
            qc_rounds=qc_rounds,
            call_failure_count=call_failure_count,
            character_contract=character_contract,
            character_hard_rounds=character_hard_rounds,
            generation_attempt=attempt_count + 1,
            step_deadline=step_deadline,
        )
        return
    # 兼容升级前没有内部计数元数据的失败检查点。显式存在值为 0 的元数据
    # 表示用户已经开启新重试周期，不能再由全生命周期 attempt_count 覆盖。
    has_retry_metadata = any(
        isinstance(error, dict)
        and (
            "_call_failure_count" in error
            or "_qc_round" in error
            or "_character_hard_round" in error
        )
        for error in last_errors
    )
    if last_errors and not has_retry_metadata:
        last_codes = {e.get("code") for e in last_errors}
        if last_codes & {"segment_timeout", "segment_call_failed"}:
            call_failure_count = attempt_count
        elif last_parsed_result is not None:
            qc_rounds = attempt_count
    checkpoint_hard_errors: List[Dict[str, Any]] = []
    checkpoint_character_errors: List[Dict[str, Any]] = []
    if last_parsed_result is not None:
        # 恢复检查点时必须使用最新数据库重新执行硬门禁。用户补齐顶层场景后，
        # 保存的完整候选可以直接恢复；旧的 _forced_accept 标记不能绕过该检查。
        checkpoint_hard_errors = await _validate_segment_location_structure(
            last_parsed_result,
            cfg,
            plan=plan,
        )
        previous_full_hard_errors = [
            error for error in last_errors
            if isinstance(error, dict)
            and error.get("_hard_gate")
            and error.get("_hard_gate_type") != "character_prompt"
            and error.get("code") != "new_root_location_forbidden"
        ]
        if previous_full_hard_errors:
            checkpoint_hard_errors = await _revalidate_saved_full_location_graph(
                task.id,
                seg,
                last_parsed_result,
                cfg,
            )
        checkpoint_character_errors = validate_segment_character_contract(
            last_parsed_result,
            character_contract,
            registry.to_context(),
        )
        checkpoint_hard_errors.extend(checkpoint_character_errors)
        if not checkpoint_hard_errors:
            last_errors = [
                error for error in last_errors
                if not (isinstance(error, dict) and error.get("_hard_gate"))
            ]
            if not last_errors:
                _complete_segment_result(
                    task=task,
                    seg=seg,
                    parsed=last_parsed_result,
                    strategy=strategy,
                    plan=plan,
                    registry=registry,
                    total=total,
                    parallel_child=_parallel_child,
                )
                return
    if (
        checkpoint_character_errors
        and character_hard_rounds
        >= ScriptSplitConstants.CHARACTER_PROMPT_VALIDATION_MAX_RETRIES
    ):
        _pause_for_character_contract(checkpoint_character_errors)
    if checkpoint_hard_errors and not checkpoint_character_errors and not enable_qc:
        _pause_for_hard_gate(checkpoint_hard_errors)
    if call_failure_count >= ScriptSplitConstants.SEGMENT_MAX_RETRIES:
        if checkpoint_character_errors:
            _pause_for_character_contract(checkpoint_character_errors)
        if checkpoint_hard_errors:
            _pause_for_hard_gate(checkpoint_hard_errors)
        if last_parsed_result is not None:
            _complete_retry_exhausted_candidate(
                task, seg, last_parsed_result, last_errors,
                strategy, plan, registry, total, _parallel_child,
            )
            return
        _handle_segment_exhausted(task, seg, registry)
    # 检查点里的代码链 error 同样享受保底修正轮：否则上一 tick 刚被
    # _store_parsed_segment 放行重拆的段，会在这里按 qc_max_rounds=1 直接强制
    # 采用，保底轮形同虚设。
    checkpoint_max_rounds = _effective_qc_max_rounds(
        qc_max_rounds, last_errors, segment_context,
    )
    if enable_qc and qc_rounds >= checkpoint_max_rounds and last_parsed_result is not None:
        if checkpoint_character_errors:
            _pause_for_character_contract(checkpoint_character_errors)
        if checkpoint_hard_errors:
            _pause_for_hard_gate(checkpoint_hard_errors)
        forced_errors = _mark_forced_accept_errors(last_errors)
        logger.warning(
            "task %s 段 %d 质检修正已达到上限 %d 轮，强制采用检查点中的最后候选；issues=%s",
            task.id,
            seg.segment_index,
            checkpoint_max_rounds,
            [error.get("code", "unknown") for error in forced_errors],
        )
        _complete_segment_result(
            task=task,
            seg=seg,
            parsed=last_parsed_result,
            strategy=strategy,
            plan=plan,
            registry=registry,
            total=total,
            parallel_child=_parallel_child,
            validation_errors=forced_errors,
        )
        return

    generation_attempt = attempt_count + 1
    qc_feedback = _build_qc_feedback(last_errors, seg) if last_errors else None

    # 总分镜时长控制：有剧本标注总时长时按各段内容量占比分摊
    # （各段预算之和 ≈ 倍率×标注秒数）；无标注时按段台词量下发预算
    # （台词锚定，各段预算之和 ≈ 倍率×台词总时长÷对白占比）
    duration_budget = None
    duration_multiplier = _safe_duration_multiplier(cfg)
    if duration_multiplier > 0:
        script_content = task.script_content or ""
        dialogue_chars = _segment_plan_dialogue_chars(plan, seg, script_content)
        declared_seconds = _plan_declared_duration_seconds(plan, script_content)
        if declared_seconds:
            all_segments = (
                _all_segments
                if _all_segments is not None
                else ScriptSplitSegmentModel.get_all(task.id)
            )
            total_content_seconds = 0.0
            for other in all_segments:
                other_chars = _segment_plan_dialogue_chars(plan, other, script_content)
                total_content_seconds += compute_segment_content_seconds(
                    script_content, other.source_content or "", other_chars)
            duration_budget = compute_segment_declared_budget_seconds(
                declared_seconds,
                duration_multiplier,
                compute_segment_content_seconds(
                    script_content, seg.source_content or "", dialogue_chars),
                total_content_seconds,
            )
        else:
            duration_budget = compute_segment_duration_budget_seconds(
                script_content,
                seg.source_content or "",
                duration_multiplier,
                dialogue_chars=dialogue_chars,
            )

    try:
        parsed = await asyncio.wait_for(
            parse_script_to_shots(
                script_content=seg.source_content,
                max_group_duration=cfg.get("max_group_duration", 15),
                video_gen_mode=cfg.get("video_gen_mode"),
                max_shot_duration=cfg.get("max_shot_duration") or cfg.get("max_group_duration"),
                world_id=cfg.get("world_id"),
                model=cfg.get("model"),
                temperature=cfg.get("temperature", 0.7),
                force_medium_shot=cfg.get("force_medium_shot", False),
                no_bg_music=cfg.get("no_bg_music", False),
                split_multi_dialogue=cfg.get("split_multi_dialogue", False),
                language=cfg.get("language"),
                dialogue_language=cfg.get("dialogue_language"),
                prompt_language=cfg.get("prompt_language"),
                auth_token=task.auth_token,
                vendor_id=cfg.get("vendor_id"),
                model_id=cfg.get("model_id"),
                enable_thinking=cfg.get("enable_thinking", False),
                thinking_effort=cfg.get("thinking_effort", "medium"),
                previous_parsed_result=last_parsed_result,
                qc_feedback=qc_feedback,
                segment_context=segment_context,
                character_contract=character_contract,
                strict_json=True,
                user_id=task.user_id,
                enable_character_appearance_changes=bool(
                    cfg.get(
                        "enable_character_variant",
                        ScriptSplitConstants.ENABLE_CHARACTER_VARIANT_DEFAULT,
                    )
                ),
                duration_budget=duration_budget,
            ),
            timeout=ScriptSplitConstants.LLM_CALL_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        call_failure_count += 1
        errors = [{"code": "segment_timeout", "severity": "error",
                   "message": f"段 {seg.segment_index} 第 {generation_attempt} 次生成超时",
                   "_call_failure_count": call_failure_count, "_qc_round": qc_rounds,
                   "_character_hard_round": character_hard_rounds}]
        ScriptSplitSegmentModel.save_failure(task.id, seg.segment_index, errors)
        logger.warning("task %s 段 %d 第 %d 次超时", task.id, seg.segment_index, generation_attempt)
        if call_failure_count >= ScriptSplitConstants.SEGMENT_MAX_RETRIES:
            if checkpoint_character_errors:
                _pause_for_character_contract(checkpoint_character_errors)
            if checkpoint_hard_errors:
                _pause_for_hard_gate(checkpoint_hard_errors)
            if last_parsed_result is not None:
                _complete_retry_exhausted_candidate(
                    task, seg, last_parsed_result, errors,
                    strategy, plan, registry, total, _parallel_child,
                )
                return
            _handle_segment_exhausted(task, seg, registry)
        return
    except Exception as e:
        msg = str(e)
        if _is_auth_error(msg):
            raise WaitingAuth()
        call_failure_count += 1
        errors = [{"code": "segment_call_failed", "severity": "error", "message": msg,
                   "_call_failure_count": call_failure_count, "_qc_round": qc_rounds,
                   "_character_hard_round": character_hard_rounds}]
        ScriptSplitSegmentModel.save_failure(task.id, seg.segment_index, errors)
        logger.warning("task %s 段 %d 第 %d 次调用失败: %s",
                       task.id, seg.segment_index, generation_attempt, msg)
        if call_failure_count >= ScriptSplitConstants.SEGMENT_MAX_RETRIES:
            if checkpoint_character_errors:
                _pause_for_character_contract(checkpoint_character_errors)
            if checkpoint_hard_errors:
                _pause_for_hard_gate(checkpoint_hard_errors)
            if last_parsed_result is not None:
                _complete_retry_exhausted_candidate(
                    task, seg, last_parsed_result, errors,
                    strategy, plan, registry, total, _parallel_child,
                )
                return
            _handle_segment_exhausted(task, seg, registry)
        return

    # 并发请求可能在模型返回前被用户取消；迟到结果不得写入检查点。
    if _is_cancelled(task.id):
        raise CancelledByUser()

    if hasattr(strategy, "materialize_segment_result"):
        materialized = strategy.materialize_segment_result(
            parsed,
            plan,
            seg.segment_id,
            segment_context,
        )
        parsed = materialized.parsed
        if hasattr(strategy, "write_materialization_logs"):
            await strategy.write_materialization_logs(
                task.id,
                seg.segment_id,
                parsed,
            )

    # 全局 ID 改写：name/db_id 复用 + loc_tmp_xxx 等临时 id 发号（先于一切实体校验）
    parsed = rewrite_segment_entity_ids(parsed, registry)

    # 道具外形按唯一 id 锁定：先于取景守卫，质检看到的是锁定后的代码。
    props_locked = _lock_prop_builds(parsed, segment_context)
    if props_locked:
        logger.info(
            "task %s 段 %s 道具外形锁定改写 %d 镜",
            task.id, seg.segment_id, props_locked,
        )

    # 景别取景守卫（效果模式 three_scene_code）：LLM 机位常过近导致竖屏主体
    # 被切，按景别确定性后移机位（纯函数，无 codes 时零开销跳过，
    # 见 services/storyboard_spatial/three_framing.py 与设计文档 §11）。
    framing_repaired = _repair_three_scene_framing(parsed, segment_context)
    if framing_repaired:
        logger.info(
            "task %s 段 %s 景别取景守卫修复 %d 镜机位",
            task.id, seg.segment_id, framing_repaired,
        )

    # three.js 代码链权威审计（2026-12-17 分镜 8-12「空舞台」事故防复发）：
    # 段首镜缺 startScene 且无上游代码可继承时，故事板 3D 预览是角色悬空/
    # 空舞台。审计不通过时不花描述校对/3D 回看的钱，直接落进
    # _store_parsed_segment 的既有 QC 重试通道（下一 tick 带 qc_feedback
    # 重拆本段；qc_max_rounds 耗尽强制接纳兜底，任务不挂死）。
    chain_errors = _audit_segment_three_code_chain(parsed, segment_context)
    if chain_errors:
        logger.warning(
            "task %s 段 %s three.js 代码链审计未通过，跳过回看/校对转 QC 重拆: %s",
            task.id, seg.segment_id,
            [error.get("code") for error in chain_errors],
        )

    # 描述方位校对（效果模式 three_scene_code，2026-11-14）：拆分 LLM 的
    # 画面描述方位词可能与机位投影左右相反（真机实锤：描述「画面左下前景」
    # vs 投影「画面右侧」，生图 2/2 服从描述），LLM 语义校对改写（一次段级
    # 调用，无词表，fail-open），见 llm/desc_side_reconciler.py 与设计文档 §15。
    # 挂点分两处：不进 3D 回看的段在落库前直接校对；进入回看的段须等回看
    # 补丁（带入入画实测，可能收紧站位/动机位，见 three_space_review）落地
    # 后再校对——先校对会被补丁作废（真机 2026-11-18 第1集分镜1：机位只框
    # 一人，校对与回看各改各的，落库描述与 3D 仍矛盾）。
    # 代码链审计未通过的段同样跳过：回看补丁修不好缺失的 startScene，
    # 先回看只会把段卡进 done 分支空转到强制接纳（该分支不再重拆）。
    review_pending = (
        _spatial_enabled()
        and should_schedule_space_review(parsed, segment_context)
        and not chain_errors
    )
    if not review_pending and not chain_errors:
        await _reconcile_desc_sides_logged(
            task, seg, parsed, segment_context, cfg, step_deadline=step_deadline,
        )

    if review_pending:
        ScriptSplitSegmentModel.save_failure(
            task.id,
            seg.segment_index,
            [{
                "code": space_review_constant("SPACE_REVIEW_PENDING_CODE"),
                "severity": "info",
                "message": "3D 空间已生成，下一轮对照实测坐标修订",
                "_space_review": 1,
                "_qc_round": 0,
                "_call_failure_count": 0,
                "_character_hard_round": 0,
            }],
            parsed_result=parsed,
        )
        logger.info("task %s 段 %s 3D 空间进入坐标回看", task.id, seg.segment_id)
        return

    await _store_parsed_segment(
        task=task,
        seg=seg,
        parsed=parsed,
        cfg=cfg,
        plan=plan,
        registry=registry,
        strategy=strategy,
        total=total,
        parallel_child=_parallel_child,
        segment_context=segment_context,
        enable_qc=enable_qc,
        qc_max_rounds=qc_max_rounds,
        qc_rounds=qc_rounds,
        call_failure_count=call_failure_count,
        character_contract=character_contract,
        character_hard_rounds=character_hard_rounds,
        generation_attempt=generation_attempt,
        step_deadline=step_deadline,
    )


def _audit_segment_three_code_chain(
    parsed: Dict[str, Any],
    segment_context: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """段级 three.js 代码链权威审计，只返回 error 级诊断。

    背景（2026-12-17 分镜 8-12「空舞台」事故）：拆分 LLM 把「一楼配电房」段
    首镜写成纯增量（moveActor/moveProp/setCamera，无 startScene/loadEnv/角色
    站位），decompose 层只挂 location_segment_start_missing_scene_build 警告
    后照常落库，故事板 3D 预览成了角色悬空、房间缺失。本审计复用与补建/
    预览链同源的 audit_three_scene_codes_for_shots（代码合规的唯一权威判定，
    见 llm/script_parser._shot_three_code_coverage 口径注释），error 级诊断
    走段级 QC 重试通道（下一 tick 带 qc_feedback 重拆本段）。

    仅当提示词真的要求每镜产出代码时才审计（three_code_gate 判为 REQUESTED：
    效果模式 + 导演台未关 + 商业 Provider 可用 + 必需资产齐备）；速度/均衡
    模式与社区版恒返回空、零开销。warning 级（道具外形未提供等）不作重拆条件。上游段留有代码
    （效果模式代码链播种 previous_three_scene_code）时段首镜允许增量，
    与补建链 is_first_shot = not previous_code 口径一致。
    """
    if three_code_gate(segment_context) != ThreeCodeGateConstants.REQUESTED:
        return []
    shots = list(_iter_parsed_shots(parsed or {}))
    if not shots:
        return []
    context = segment_context or {}
    seed = str(context.get("previous_three_scene_code") or "").strip()
    # location 感知段首审计（2026-12-17 故事板3 分镜3「人物跑到场景外」防复发）：
    # startScene 上提到 location 后，场景切换后的首镜被写成纯增量（moveActor/
    # setCamera，无 startScene/loadEnv）时 3D 预览没有房间基座——楼道段首镜的
    # 增量坐标把角色渲进上一场景（配电房）GLB 外。segment_starts 与读侧
    # location_segment_starts 同口径（location 变更 ∪ 断链 ∪ 显式 startScene），
    # 段内 location 变更的段首镜按空间序列首镜强制 startScene/loadEnv 自建。
    # 段首（index 0）与补建链 is_first_shot 口径对齐：上一段尾镜有代码（seed）
    # 时，仅「本段首镜与上一段尾镜跨段切换 location（双方 location 键均已知
    # 且不同）」才仍按序列首镜强制自建；同场景连续或 location 未知一律
    # fail-open 允许增量（与既有播种语义零回归）。
    codes = [str(shot.get("three_scene_code") or "") for shot in shots]
    location_keys = [_shot_location_key(shot) for shot in shots]
    starts = location_segment_starts(location_keys, codes)
    if seed and starts:
        cur_key = str(location_keys[0] or "").strip()
        prev_key = str(context.get("previous_location_key") or "").strip()
        starts[0] = bool(cur_key and prev_key and cur_key != prev_key)
    diagnostics = audit_three_scene_codes_for_shots(
        shots,
        first_shot_starts_sequence=not seed,
        segment_starts=starts,
    )
    # 打标记：编排层据此识别「3D 代码链 error」并套用保底修正轮（见
    # _effective_qc_max_rounds）。标记随 validation_errors 一起持久化，检查点
    # 恢复分支同样能识别。
    return [
        dict(item, **{ThreeCodeGateConstants.CHAIN_ERROR_TAG: True})
        for item in diagnostics
        if item.get("severity") == "error"
    ]


def _effective_qc_max_rounds(
    qc_max_rounds: int,
    errors: List[Dict[str, Any]],
    segment_context: Optional[Dict[str, Any]],
) -> int:
    """按 3D 代码链 error 抬升本段可用的质检轮数上界（2026-12-22）。

    判定为 REQUESTED 且错误里含代码链审计 error 时，返回
    max(qc_max_rounds, CORRECTION_FLOOR_ROUNDS)：enable_qc=false 会把
    qc_max_rounds 强制为 1，缺码/断链的段首次校验失败即被强制采用发布、零修正
    轮（2026-11-24 故事板 18 分镜 6/7/8 即走此路径）。保底 1 轮修正后仍不合规
    即强制采用，任务不会挂死。

    非代码链 error、判定非 REQUESTED（导演台关闭 / 商业资产缺失 / 许可证失效 /
    异步 3D 接管）时原样返回，零行为变化。
    """
    tag = ThreeCodeGateConstants.CHAIN_ERROR_TAG
    if not any(
        isinstance(error, dict) and error.get(tag)
        for error in (errors or [])
    ):
        return qc_max_rounds
    if three_code_gate(segment_context) != ThreeCodeGateConstants.REQUESTED:
        return qc_max_rounds
    return max(int(qc_max_rounds), ThreeCodeGateConstants.CORRECTION_FLOOR_ROUNDS)


async def _store_parsed_segment(
    task,
    seg,
    parsed,
    cfg,
    plan,
    registry,
    strategy,
    total,
    parallel_child,
    segment_context,
    enable_qc,
    qc_max_rounds,
    qc_rounds,
    call_failure_count,
    character_contract,
    character_hard_rounds,
    generation_attempt,
    step_deadline=None,
) -> None:
    """段结果校验、质检和落库。空间回看与直接生成共用。"""
    # 描述-布景冲突诊断（纯几何，2026-11-28）：校对器是 LLM、可能 fail-open；
    # 落库前确定性复核一遍，残留冲突挂 location_diagnostics 供前端可见。
    _append_desc_stage_conflict_diagnostics(task, parsed, segment_context)
    # 正反面矛盾诊断（纯几何，2026-11-28 板24 分镜2/3/5/7）：回看可能修也
    # 可能不修「机位在角色背后」，落库前确定性复核一遍，残留矛盾挂
    # location_diagnostics 供前端可见。
    _append_desc_facing_back_diagnostics(task, parsed, segment_context)
    hard_structure_errors = await _validate_segment_location_structure(
        parsed, cfg, plan=plan,
    )
    # 结构化角色环位硬校验（2026-11-29）：relative_to_character 存在时必须带
    # 数值 orbit_degrees，否则 orbit 求解器无法成为机位真源，走既有 QC/重试。
    if _spatial_enabled():
        hard_structure_errors.extend(validate_camera_orbit_structure(parsed))
    errors: List[Dict[str, Any]] = list(
        strategy.validate_segment_result(parsed, plan, seg.segment_id) or []
    )
    # 跨段空间校验（仅依赖段有 upstream_spatial_handoff，见设计文档 §12）
    upstream_handoff = segment_context.get("upstream_spatial_handoff")
    if upstream_handoff and hasattr(strategy, "validate_cross_segment"):
        errors.extend(
            strategy.validate_cross_segment(parsed, upstream_handoff, plan, seg.segment_id) or []
        )
    # three.js 代码链权威审计（与主流程回看门禁同一挂点，2026-12-17 分镜
    # 8-12「空舞台」事故防复发）：error 级诊断进下方既有 QC 重试通道——
    # 下一 tick 带 qc_feedback 重拆本段，qc_max_rounds 耗尽强制接纳兜底。
    # 空间回看 done/pending 恢复分支同样经过这里，断链候选不会被静默落库。
    errors.extend(_audit_segment_three_code_chain(parsed, segment_context))
    character_hard_errors = validate_segment_character_contract(
        parsed,
        character_contract,
        registry.to_context(),
    )
    if character_hard_errors:
        current_character_hard_round = character_hard_rounds + 1
        tagged_character_errors = [
            dict(
                error,
                _character_hard_round=current_character_hard_round,
                _qc_round=qc_rounds,
                _call_failure_count=call_failure_count,
            )
            for error in character_hard_errors
        ]
        tagged_location_errors = [
            dict(
                error,
                _hard_gate=True,
                _hard_gate_type="location_structure",
                _character_hard_round=current_character_hard_round,
                _qc_round=qc_rounds,
                _call_failure_count=call_failure_count,
            )
            for error in hard_structure_errors
        ]
        ScriptSplitSegmentModel.save_failure(
            task.id,
            seg.segment_index,
            tagged_character_errors + tagged_location_errors,
            parsed_result=parsed,
        )
        logger.warning(
            "task %s 段 %d 角色提示词硬校验第 %d/%d 轮失败: %s",
            task.id,
            seg.segment_index,
            current_character_hard_round,
            ScriptSplitConstants.CHARACTER_PROMPT_VALIDATION_MAX_RETRIES,
            [error.get("code") for error in tagged_character_errors],
        )
        if (
            current_character_hard_round
            >= ScriptSplitConstants.CHARACTER_PROMPT_VALIDATION_MAX_RETRIES
        ):
            _pause_for_character_contract(tagged_character_errors)
        return
    if enable_qc:
        current_qc_round = qc_rounds + 1
        qc_errors = await _run_enabled_segment_qc(
            parsed=parsed,
            registry=registry,
            segment=seg,
            config=cfg,
            task=task,
            qc_round=current_qc_round,
            step_deadline=step_deadline,
        )
        errors.extend(qc_errors)
    else:
        # 空间引用完整性默认跑（storyboard_spatial_prompt_plan.md 附录 B）：
        # 原来只在 enable_qc=True 时经 _run_enabled_segment_qc 间接执行，
        # 默认链路从未校验。位置类字段现在由物化器产出，这里校验的就是
        # 物化结果；纯函数零 LLM 开销，错误走既有重试/强制接纳通道。
        _spatial_ok, spatial_ref_errors = validate_segment_spatial_references(
            parsed, registry,
        )
        if spatial_ref_errors:
            errors.extend(
                dict(error, _qc_round=qc_rounds,
                     _call_failure_count=call_failure_count)
                for error in spatial_ref_errors
            )
    if hard_structure_errors:
        current_qc_round = qc_rounds + 1 if enable_qc else qc_rounds
        hard_structure_errors = [
            dict(
                error,
                _hard_gate=True,
                _hard_gate_type="location_structure",
                _qc_round=current_qc_round,
                _call_failure_count=call_failure_count,
            )
            for error in hard_structure_errors
        ]
        ordinary_errors = [
            dict(error, _qc_round=current_qc_round,
                 _call_failure_count=call_failure_count)
            for error in errors
        ]
        persisted_errors = hard_structure_errors + ordinary_errors
        ScriptSplitSegmentModel.save_failure(
            task.id,
            seg.segment_index,
            persisted_errors,
            parsed_result=parsed,
        )
        logger.warning(
            "task %s 段 %d 场景结构硬门禁失败: %s",
            task.id,
            seg.segment_index,
            [error.get("code") for error in hard_structure_errors],
        )
        if enable_qc and current_qc_round < qc_max_rounds:
            return
        _pause_for_hard_gate(hard_structure_errors)

    if errors:
        current_qc_round = qc_rounds + 1
        errors = [dict(error, _qc_round=current_qc_round,
                       _call_failure_count=call_failure_count) for error in errors]
        logger.warning("task %s 段 %d 第 %d 次校验失败: %s",
                       task.id, seg.segment_index, generation_attempt, errors)
        effective_max_rounds = _effective_qc_max_rounds(
            qc_max_rounds, errors, segment_context,
        )
        if current_qc_round >= effective_max_rounds:
            forced_errors = _mark_forced_accept_errors(errors)
            logger.warning(
                "task %s 段 %d 质检修正已达到上限 %d 轮，强制采用当前最后候选；issues=%s",
                task.id,
                seg.segment_index,
                effective_max_rounds,
                [error.get("code", "unknown") for error in forced_errors],
            )
            _complete_segment_result(
                task=task,
                seg=seg,
                parsed=parsed,
                strategy=strategy,
                plan=plan,
                registry=registry,
                total=total,
                parallel_child=parallel_child,
                validation_errors=forced_errors,
            )
            return
        if effective_max_rounds > qc_max_rounds:
            logger.warning(
                "task %s 段 %d 命中 3D 代码链 error，保底修正轮生效（%d → %d），"
                "下一 tick 带 qc_feedback 重拆本段",
                task.id,
                seg.segment_index,
                qc_max_rounds,
                effective_max_rounds,
            )
        ScriptSplitSegmentModel.save_failure(
            task.id,
            seg.segment_index,
            errors,
            parsed_result=parsed,
        )
        return

    _complete_segment_result(
        task=task,
        seg=seg,
        parsed=parsed,
        strategy=strategy,
        plan=plan,
        registry=registry,
        total=total,
        parallel_child=parallel_child,
    )


def _call_space_review_llm(cfg: Dict[str, Any], task, digest: str,
                           request_timeout: Optional[float] = None) -> str:
    """同步调用模型，只拿坐标补丁。由 asyncio.to_thread 包住，避免堵住事件循环。

    request_max_retries=0：禁掉 OpenAI SDK 的隐式重试——回看预算由调用方按
    单步剩余 deadline 收口，隐式重试叠加 request_timeout 会击穿预算（注意
    asyncio.wait_for 不能强杀 to_thread 线程，正常时间边界只能靠传输
    timeout + 禁隐式重试保证）。
    """
    model = (cfg or {}).get("model") or "deepseek-v4-flash"
    client = get_llm_client(model, vendor_id=(cfg or {}).get("vendor_id"))
    timeout = (
        request_timeout
        if request_timeout is not None
        else ScriptSplitConstants.SPACE_REVIEW_TIMEOUT_SECONDS
    )
    response = client.call_api(
        model=model,
        messages=[
            {"role": "system", "content": space_review_constant("SPACE_REVIEW_SYSTEM")},
            {"role": "user", "content": digest},
        ],
        temperature=0.2,
        max_tokens=ScriptSplitConstants.SPACE_REVIEW_MAX_OUTPUT_TOKENS,
        auth_token=getattr(task, "auth_token", None),
        vendor_id=(cfg or {}).get("vendor_id"),
        model_id=(cfg or {}).get("model_id"),
        enable_thinking=bool((cfg or {}).get("enable_thinking", False)),
        thinking_effort=(cfg or {}).get("thinking_effort") or "medium",
        request_timeout=timeout,
        request_max_retries=0,
    )
    choices = getattr(response, "choices", None) or []
    if not choices:
        return ""
    message = choices[0].message
    content = getattr(message, "content", "") or ""
    if not str(content).strip():
        # 推理模型的思维链计入 max_tokens：推理把额度耗尽时正文是空的，
        # 等于这一轮回看白跑（真机 2026-11-25 故事板18 seg_0002：推理
        # 11421 字符、正文 0 字符）。留一条告警，别让它静默成「无需修改」。
        reasoning_chars = len(getattr(message, "reasoning_content", "") or "")
        logger.warning(
            "task %s 3D 空间回看返回空补丁（推理 %d 字符，输出上限 %d tokens），保留第一稿",
            getattr(task, "id", ""),
            reasoning_chars,
            ScriptSplitConstants.SPACE_REVIEW_MAX_OUTPUT_TOKENS,
        )
    return content


async def _run_three_space_review(task, seg, parsed, segment_context, cfg,
                                  step_deadline: Optional[float] = None):
    """对照实测改一版坐标。失败时保留第一稿。

    补丁落地后做确定性入画复验（verify_frame_coverage）：描述写进画面却
    仍被机位判出画的镜不再回交模型（一个 tick 一次 LLM 的预算不变），
    交由描述方位校对兜底对齐（调用方在校对前重跑，见分段处理主流程）。

    回看超时取自身上限（SPACE_REVIEW_TIMEOUT_SECONDS）与单步剩余预算
    （扣除描述校对总预算、落库/QC 预留和安全余量）的较小值；剩余预算
    不足时跳过付费回看，fail-open 保留第一稿（调用方仍会落 done 检查点，
    恢复后不再重复付费回看）。
    """
    if not _spatial_enabled():
        return

    seed = None
    aspect = None
    ratio_text = ""
    scene_worlds = None
    if isinstance(segment_context, dict):
        seed = segment_context.get("previous_three_scene_code")
        # 与校对器同口径：缺失时必须传 None，不要兜底默认画幅——横向
        # 出画误判会误导回看模型收紧正确的站位。
        aspect = segment_context.get("three_code_aspect")
        ratio_text = str(segment_context.get("workflow_ratio") or "").strip()
        # 场景布景范围（P0-A 注入的 location_worlds）：回看模型改机位 /
        # 站位时知道墙在哪；取不到（首拆）时摘要不写这一条。
        scene_worlds = segment_context.get("location_worlds")
    digest = build_space_digest(
        parsed, seed, aspect=aspect, scene_worlds=scene_worlds, ratio_text=ratio_text,
    )
    if not digest.strip():
        return parsed
    timeout = _review_timeout_seconds(step_deadline)
    if timeout <= 0:
        logger.warning(
            "task %s 段 %s 单步剩余预算不足，跳过付费回看，保留第一稿",
            getattr(task, "id", ""),
            getattr(seg, "segment_id", ""),
        )
        return parsed
    try:
        # 注意：wait_for 不能强杀 to_thread 里的同步 HTTP 线程，正常时间
        # 边界靠 _call_space_review_llm 的传输 request_timeout +
        # request_max_retries=0（禁 SDK 隐式重试）保证；wait_for 只是
        # 让协程在预算到点时先返回 fail-open。
        text = await asyncio.wait_for(
            asyncio.to_thread(_call_space_review_llm, cfg, task, digest, timeout),
            timeout=timeout,
        )
        updated = apply_review_response(parsed, text, seed)
        remaining = verify_frame_coverage(updated, seed, aspect=aspect)
        if remaining:
            logger.warning(
                "task %s 段 %s 3D 回看后仍有 %d 镜描述-投影入画矛盾（%s），"
                "交由描述方位校对兜底对齐",
                getattr(task, "id", ""),
                getattr(seg, "segment_id", ""),
                len(remaining),
                "、".join(
                    f"{item['shot_ref']}:{'/'.join(item['conflicts'])}"
                    for item in remaining
                ),
            )
        remaining_anchors = _verify_slot_anchor_remaining(updated, segment_context)
        if remaining_anchors:
            anchor_desc = []
            for item in remaining_anchors:
                gap = "缺站位" if item.get("distance") is None else f"偏 {item['distance']}m"
                anchor_desc.append(f"{item['shot_ref']}:{item['name']}@{item['slot']} {gap}")
            logger.warning(
                "task %s 段 %s 3D 回看后仍有 %d 条槽位指派站位偏离（%s），"
                "交由落库后守卫链收敛",
                getattr(task, "id", ""),
                getattr(seg, "segment_id", ""),
                len(remaining_anchors),
                "、".join(anchor_desc),
            )
        return updated
    except Exception as exc:
        logger.warning(
            "task %s 段 %s 3D 空间回看失败，保留第一稿: %s",
            getattr(task, "id", ""),
            getattr(seg, "segment_id", ""),
            exc,
        )
        return parsed


def _call_actor_fill_llm(cfg: Dict[str, Any], task, digest: str,
                         request_timeout: Optional[float] = None) -> str:
    """同步调用模型，只拿逐角色在场判定。由 asyncio.to_thread 包住，避免堵住事件循环。

    与 _call_space_review_llm 同款：request_max_retries=0 禁 SDK 隐式重试
    （asyncio.wait_for 杀不掉 to_thread 线程，时间边界只能靠传输 timeout）。
    """
    model = (cfg or {}).get("model") or "deepseek-v4-flash"
    client = get_llm_client(model, vendor_id=(cfg or {}).get("vendor_id"))
    timeout = (
        request_timeout
        if request_timeout is not None
        else ScriptSplitConstants.ACTOR_FILL_TIMEOUT_SECONDS
    )
    response = client.call_api(
        model=model,
        messages=[
            {"role": "system", "content": actor_fill_constant("ACTOR_FILL_SYSTEM")},
            {"role": "user", "content": digest},
        ],
        temperature=0.2,
        max_tokens=ScriptSplitConstants.ACTOR_FILL_MAX_OUTPUT_TOKENS,
        auth_token=getattr(task, "auth_token", None),
        vendor_id=(cfg or {}).get("vendor_id"),
        model_id=(cfg or {}).get("model_id"),
        enable_thinking=bool((cfg or {}).get("enable_thinking", False)),
        thinking_effort=(cfg or {}).get("thinking_effort") or "medium",
        request_timeout=timeout,
        request_max_retries=0,
    )
    choices = getattr(response, "choices", None) or []
    if not choices:
        return ""
    message = choices[0].message
    content = getattr(message, "content", "") or ""
    if not str(content).strip():
        # 与回看同款告警：推理把 max_tokens 耗尽时正文为空，等于这一轮白跑。
        reasoning_chars = len(getattr(message, "reasoning_content", "") or "")
        logger.warning(
            "task %s 3D 角色补写返回空回复（推理 %d 字符，输出上限 %d tokens），保留第一稿",
            getattr(task, "id", ""),
            reasoning_chars,
            ScriptSplitConstants.ACTOR_FILL_MAX_OUTPUT_TOKENS,
        )
    return content


def _actor_fill_available() -> bool:
    """商业包是否提供角色定向补写入口。

    老商业包没有 build_actor_fill_digest（企业 Provider 的 __getattr__ 抛
    AttributeError，不是 enterprise_only），此时整段跳过补写、不落 done，
    流程与改动前逐字节一致。
    """
    if not _spatial_enabled():
        return False
    provider = get_spatial_provider()
    return provider is not None and getattr(provider, "build_actor_fill_digest", None) is not None


async def _run_three_actor_fill(task, seg, parsed, candidates, segment_context, cfg,
                                step_deadline: Optional[float] = None):
    """对"提示词提到但 3D 链上没有"的角色做一次定向补写。失败时保留第一稿。

    **是否补由模型逐角色判定**（提到≠在场：台词/旁白里点名、人在别的场景都
    不补）；落码走确定性验收（apply_actor_fill_response：按（名字, 锚点镜）配对，
    候选名单内、有限数值、世界地面范围内、与链上人偶间距；未配对的候选留诊断）。
    本函数只负责一次 LLM 调用与 fail-open；调用方负责重跑守卫并落 done 检查点。
    """
    if not _spatial_enabled():
        return parsed

    digest = build_actor_fill_digest(parsed, candidates)
    if not str(digest).strip():
        return parsed
    timeout = _actor_fill_timeout_seconds(step_deadline)
    if timeout <= 0:
        logger.warning(
            "task %s 段 %s 单步剩余预算不足，跳过角色定向补写，保留第一稿",
            getattr(task, "id", ""),
            getattr(seg, "segment_id", ""),
        )
        append_actor_fill_failed_diagnostics(parsed, candidates, "单步剩余预算不足")
        return parsed
    try:
        # 与回看同款：wait_for 只让协程按时返回 fail-open，真正时间边界靠
        # _call_actor_fill_llm 的传输 request_timeout + request_max_retries=0。
        text = await asyncio.wait_for(
            asyncio.to_thread(_call_actor_fill_llm, cfg, task, digest, timeout),
            timeout=timeout,
        )
        result = apply_actor_fill_response(parsed, text, candidates)
        if result.get("parse_failed"):
            logger.warning(
                "task %s 段 %s 3D 角色补写回复无法解析，保留第一稿",
                getattr(task, "id", ""),
                getattr(seg, "segment_id", ""),
            )
            append_actor_fill_failed_diagnostics(parsed, candidates, "模型回复无法解析")
            return parsed
        logger.info(
            "task %s 段 %s 3D 角色补写：候选 %d 个，补入 %d 个，判定不在场 %d 个，"
            "拒收 %d 个，未配对 %d 个",
            getattr(task, "id", ""),
            getattr(seg, "segment_id", ""),
            len(candidates),
            len(result.get("added") or []),
            len(result.get("absent") or []),
            len(result.get("rejected") or []),
            len(result.get("unhandled") or []),
        )
        return result["parsed"]
    except Exception as exc:
        logger.warning(
            "task %s 段 %s 3D 角色补写失败，保留第一稿: %s",
            getattr(task, "id", ""),
            getattr(seg, "segment_id", ""),
            exc,
        )
        append_actor_fill_failed_diagnostics(parsed, candidates, "补写调用失败")
        return parsed


def _verify_slot_anchor_remaining(
    parsed: Dict[str, Any],
    segment_context: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """回看补丁后确定性复验：可见触碰类槽位指派是否仍偏离（只报不修）。

    与 verify_frame_coverage 同位置同口径（肇事者自修之后的验收）；落库前
    守卫链（_repair_three_scene_framing 内的锚定 pass）会做最终收敛。
    """
    if not _spatial_enabled():
        return []

    worlds: List[Dict[str, Any]] = [
        w for w in (segment_context or {}).get("location_worlds") or []
        if isinstance(w, dict) and str(w.get("world_code") or "").strip()
    ]
    if not worlds:
        return []
    world_by_name = {str(w.get("name") or "").strip(): str(w.get("world_code") or "") for w in worlds}
    single_world = str(worlds[0].get("world_code") or "") if len(worlds) == 1 else ""
    spatial_world = (segment_context or {}).get("spatial_world")

    conflicts: List[Dict[str, Any]] = []
    # 按「解析出的世界代码」分组重放（连续同世界的镜共用一条链）
    groups: List[Tuple[str, List[Dict[str, Any]]]] = []
    for shot in iter_code_shots(parsed):
        world_code = ""
        if isinstance(shot, dict):
            world_code = world_by_name.get(str(shot.get("location_name") or "").strip(), "")
        if not world_code:
            world_code = single_world
        if groups and groups[-1][0] == world_code:
            groups[-1][1].append(shot)
        else:
            groups.append((world_code, [shot]))
    # 商业实现迁移后经门面 Provider 委托（链状态 helper 已公开协议名）。
    _empty_chain_state = empty_slot_anchor_chain_state
    _replay_positions = replay_slot_anchor_positions
    for world_code, shots in groups:
        if not world_code:
            continue
        state = _empty_chain_state()
        shots_state: List[Tuple[Any, Dict[str, Any]]] = []
        for shot in shots:
            _replay_positions(str(shot.get("three_scene_code") or ""), state)
            shots_state.append((shot, dict(state["actors"])))
        try:
            conflicts.extend(verify_slot_anchor_conflicts(
                shots_state, world_code=world_code, spatial_world=spatial_world,
            ))
        except Exception:
            logger.exception("段 %s 槽位锚定复验异常（fail-open）",
                             (segment_context or {}).get("segment_id"))
    return conflicts


def _mark_forced_accept_errors(
    errors: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """保留最后一轮 QC 问题，并标记该段是达到上限后强制接纳。"""
    character_hard_errors = [
        error for error in errors
        if isinstance(error, dict)
        and error.get("_hard_gate")
        and error.get("_hard_gate_type") == "character_prompt"
    ]
    if character_hard_errors:
        _pause_for_character_contract(character_hard_errors)
    hard_error = _first_hard_gate_error(errors)
    if hard_error:
        _pause_for_hard_gate(errors)
    return [dict(error, _forced_accept=True) for error in errors]


def _complete_retry_exhausted_candidate(
    task: ScriptSplitTask,
    seg,
    parsed: Dict[str, Any],
    errors: List[Dict[str, Any]],
    strategy,
    plan: Dict[str, Any],
    registry: AcceptedRegistry,
    total: int,
    parallel_child: bool,
) -> None:
    """修正调用耗尽时采用最近一次成功解析的完整候选。"""
    forced_errors = _mark_forced_accept_errors(errors)
    logger.warning(
        "task %s 段 %d 调用重试已耗尽，强制采用最近一次可解析候选；issues=%s",
        task.id,
        seg.segment_index,
        [error.get("code", "unknown") for error in forced_errors],
    )
    _complete_segment_result(
        task=task,
        seg=seg,
        parsed=parsed,
        strategy=strategy,
        plan=plan,
        registry=registry,
        total=total,
        parallel_child=parallel_child,
        validation_errors=forced_errors,
    )


def _complete_segment_result(
    task: ScriptSplitTask,
    seg,
    parsed: Dict[str, Any],
    strategy,
    plan: Dict[str, Any],
    registry: AcceptedRegistry,
    total: int,
    parallel_child: bool = False,
    validation_errors: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """统一提交正常通过或 QC 耗尽后强制接纳的段结果。"""
    continuity_out = _extract_continuity_out(parsed)
    if parallel_child:
        contract = strategy.build_segment_context(plan, seg.segment_id).get(
            "spatial_contract", {}
        )
        ScriptSplitSegmentModel.save_success(
            task.id,
            seg.segment_index,
            parsed,
            continuity_out,
            continuity_in=contract.get("continuity_in") or {},
            validation_errors=validation_errors,
        )
        return

    _commit_segment_entities(parsed, registry)
    ScriptSplitSegmentModel.save_success(
        task.id,
        seg.segment_index,
        parsed,
        continuity_out,
        continuity_in=task.get_continuity_state(),
        validation_errors=validation_errors,
    )
    ScriptSplitTaskModel.save_field(
        task.id,
        accepted_registry_json=registry.to_context(),
        continuity_state_json=continuity_out,
    )
    # 进度以段表 completed 实时计数为准，且相对历史 progress 只增不减。
    # 使用内存中的 task.progress，避免在单测/无 DB 环境下额外 get_by_id。
    prev_progress = int(getattr(task, "progress", None) or 0)
    ScriptSplitTaskModel.sync_generation_progress(
        task.id,
        total,
        previous_progress=prev_progress,
        current_segment_index=seg.segment_index,
    )


async def _step_generate_parallel_batch(task: ScriptSplitTask, strategy,
                                        step_deadline: Optional[float] = None) -> None:
    """并发生成效果模式的一批 ready 段，并在批次结束后统一结算检查点。

    依赖感知调度（见设计文档 §8）：用 get_all 读取全量段，按 spatial_dependency
    选出 ready 集合。入口分流（§8.2 第 3 步）避免空 ready 时误调 step_merge。
    step_deadline：单步绝对 deadline，本批全部并行子任务共享同一预算。
    """
    all_segments = ScriptSplitSegmentModel.get_all(task.id)
    total = int(task.total_segment_count or len(all_segments) or 1)
    if _is_cancelled(task.id):
        raise CancelledByUser()

    plan = task.get_segment_plan() or {}
    # 策略支持 classify/select（quality），否则回退到旧的 get_uncompleted 逻辑
    if hasattr(strategy, "classify_segments"):
        ready, waiting_info, blocked = strategy.classify_segments(plan, all_segments)
        ready = ready[:ScriptSplitConstants.QUALITY_SEGMENT_PARALLELISM]
        if not ready:
            completed_now = ScriptSplitSegmentModel.count_by_status(
                task.id, SEGMENT_STATUS_COMPLETED,
            )
            if completed_now >= total:
                # 全部完成 → 合并
                refreshed = ScriptSplitTaskModel.get_by_id(task.id) or task
                await step_merge(refreshed)
                return
            if blocked:
                # 仅当依赖目标缺失、或上游 completed 却无候选时 blocked。
                # 上游 failed（等待重试）由 classify 归为 waiting，failed 段本身会进 ready。
                raise EngineError(
                    "quality_dependency_blocked",
                    f"task {task.id} 有 {len(blocked)} 个段依赖终态异常/缺失的上游，无法推进",
                )
            # 有 waiting 段但 ready 为空：正常等待上游（含上游 failed 重试中），让出 tick
            logger.info(
                "task %s 无 ready 段（%d 个 waiting），让出 tick",
                task.id, len(waiting_info),
            )
            return
        segments = ready
    else:
        # 非 quality 策略回退：取前 N 个未完成段
        segments = ScriptSplitSegmentModel.get_uncompleted(
            task.id,
            ScriptSplitConstants.QUALITY_SEGMENT_PARALLELISM,
        )
        if not segments:
            refreshed = ScriptSplitTaskModel.get_by_id(task.id) or task
            await step_merge(refreshed)
            return
        all_segments = segments  # 回退路径下下游无需跨段 handoff

    ScriptSplitTaskModel.save_field(
        task.id,
        current_segment_index=min(seg.segment_index for seg in segments),
    )
    results = await asyncio.gather(
        *(
            step_generate_segment(
                task, _segment=seg, _parallel_child=True, _all_segments=all_segments,
                step_deadline=step_deadline,
            )
            for seg in segments
        ),
        return_exceptions=True,
    )

    completed = ScriptSplitSegmentModel.count_by_status(
        task.id,
        SEGMENT_STATUS_COMPLETED,
    )
    next_segment = ScriptSplitSegmentModel.get_first_uncompleted(task.id)
    # 进度按段表实时 completed/total，且只增不减（避免硬门禁回退后 UI 倒退）
    prev_progress = int(getattr(task, "progress", None) or 0)
    current_idx = next_segment.segment_index if next_segment else total
    ScriptSplitTaskModel.sync_generation_progress(
        task.id,
        total,
        previous_progress=prev_progress,
        current_segment_index=current_idx,
    )
    # completed 变量供后续 merge 判断使用（与段表一致）
    completed = ScriptSplitTaskModel.count_completed_segments(task.id)

    for error_type in (WaitingAuth, CancelledByUser, TaskPaused, EngineError):
        for result in results:
            if isinstance(result, error_type):
                raise result
    for result in results:
        if isinstance(result, BaseException):
            try:
                logger.error(
                    "script_split parallel gather exception: %s",
                    result,
                    exc_info=(type(result), result, result.__traceback__),
                )
                SentryUtil.capture_exception(result)
            except Exception:
                logger.exception("script_split failed to record gather exception")
            raise EngineError("parallel_segment_failed", str(result))

    if completed == total:
        refreshed = ScriptSplitTaskModel.get_by_id(task.id) or task
        await step_merge(refreshed)


def _handle_segment_exhausted(task: ScriptSplitTask, seg, registry) -> None:
    """单段重试耗尽后暂停；不再自动重建分段计划和检查点。"""
    raise TaskPaused(
        ScriptSplitConstants.ERROR_SEGMENT_MAX_RETRIES,
        f"段 {seg.segment_index} 达到重试上限 {ScriptSplitConstants.SEGMENT_MAX_RETRIES}",
    )


def _guard_segment_attempt_limit(task: ScriptSplitTask, seg) -> None:
    """单段全生命周期尝试次数触顶即暂停（纵深防御，2026-12-11）。

    attempt_count 由 save_failure 每次落库 +1，且 resume 不归零（见
    ScriptSplitSegmentModel.reset_retry_budget），是唯一单调递增、能观测
    「段被无限重新领取」的计数器。正常单周期上界约 14，触顶说明某个内部
    计数器（_qc_round / _call_failure_count / _character_hard_round）失灵，
    或该段确实反复失败——继续跑只会每 tick 重复付费 LLM 调用，必须交回人工。

    背景：任务 345 因「空间回看已完成」分支写死 qc_rounds=0，单段重试 8397 次、
    烧掉 2992 算力才被人工发现。本守卫保证同类事故最多再付
    SEGMENT_ATTEMPT_HARD_LIMIT 次调用的代价。
    """
    attempt_count = int(getattr(seg, "attempt_count", 0) or 0)
    limit = int(ScriptSplitConstants.SEGMENT_ATTEMPT_HARD_LIMIT)
    if attempt_count < limit:
        return
    logger.error(
        "task %s 段 %s 累计尝试 %d 次已达硬上界 %d，暂停以避免继续消耗算力",
        getattr(task, "id", ""),
        getattr(seg, "segment_index", ""),
        attempt_count,
        limit,
    )
    raise TaskPaused(
        ScriptSplitConstants.ERROR_SEGMENT_ATTEMPT_LIMIT,
        f"段 {seg.segment_index} 累计尝试 {attempt_count} 次已达硬上界 {limit}，"
        f"已暂停以避免继续消耗算力，请检查模型或剧本后继续",
    )


def _location_internal_key(location: Dict[str, Any]) -> str:
    return str(location.get("id") or location.get("location_id") or "")


def _map_location_errors_to_segments(
    completed_segments: List[Any],
    errors: List[Dict[str, Any]],
) -> Dict[int, List[Dict[str, Any]]]:
    """按 location 来源把全量图错误精确回写到历史完成段。"""
    owners: Dict[str, set[int]] = {}
    for segment in completed_segments:
        parsed = segment.get_parsed_result() or {}
        for location in parsed.get("locations") or []:
            if not isinstance(location, dict):
                continue
            key = _location_internal_key(location)
            if key:
                owners.setdefault(key, set()).add(int(segment.segment_index))

    mapped: Dict[int, List[Dict[str, Any]]] = {}
    fallback_index = min(
        (int(segment.segment_index) for segment in completed_segments),
        default=1,
    )
    for error in errors:
        involved = {
            str(error.get("location_id") or ""),
            str(error.get("parent_id") or ""),
        }
        involved.update(
            str(value) for value in (error.get("involved_location_ids") or [])
        )
        indexes: set[int] = set()
        for location_id in involved:
            indexes.update(owners.get(location_id) or set())
        if not indexes:
            indexes.add(fallback_index)
        for segment_index in indexes:
            mapped.setdefault(segment_index, []).append(dict(error, _hard_gate=True))
    return mapped


def _map_character_errors_to_segments(
    completed_segments: List[Any],
    errors: List[Dict[str, Any]],
) -> Dict[int, List[Dict[str, Any]]]:
    """按 shot._segment_id / character_id 把合并级角色错误回写到来源段。"""
    by_segment_id: Dict[str, int] = {}
    character_owners: Dict[str, set[int]] = {}
    fallback_index = min(
        (int(segment.segment_index) for segment in completed_segments),
        default=1,
    )
    for segment in completed_segments:
        segment_index = int(segment.segment_index)
        by_segment_id[str(segment.segment_id or "")] = segment_index
        parsed = segment.get_parsed_result() or {}
        for character in parsed.get("characters") or []:
            if not isinstance(character, dict):
                continue
            character_id = str(character.get("id") or character.get("character_id") or "")
            if character_id:
                character_owners.setdefault(character_id, set()).add(segment_index)

    mapped: Dict[int, List[Dict[str, Any]]] = {}
    for error in errors:
        indexes: set[int] = set()
        segment_id = str(error.get("segment_id") or "")
        if segment_id in by_segment_id:
            indexes.add(by_segment_id[segment_id])
        character_id = str(error.get("character_id") or "")
        indexes.update(character_owners.get(character_id) or set())
        if not indexes:
            indexes.add(fallback_index)
        for segment_index in indexes:
            mapped.setdefault(segment_index, []).append(dict(error, _hard_gate=True))
    return mapped


# ---- 单步：合并与全局校验 ----

def _safe_int_or_none(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _enrich_shot_location_fields(
    merged: Dict[str, Any],
    db_locations: Optional[List[Dict[str, Any]]],
) -> Dict[str, Any]:
    """回填 shot 级场景字段（db_location_id / location_name / db_location_pic）。

    视频工作流来源不经过 storyboard 发布 bootstrap，前端只能读取 shot 级字段
    匹配世界场景（见 nodes.js syncShotFramesToShots 的 shotLocationInfo 逻辑）。
    这里按 shot.location_id → locations[].location_db_id 映射，未命中时沿
    parent_id 向上递归（对齐旧 _match_location_to_db 行为）；名称/参考图直接
    取合并阶段已加载的 DB 场景树，避免逐 shot 查库。
    """
    if not isinstance(merged, dict):
        return merged
    locations = [
        location for location in (merged.get("locations") or [])
        if isinstance(location, dict)
    ]
    if not locations:
        return merged
    location_map = {
        str(location.get("id")): location
        for location in locations
        if location.get("id") not in (None, "")
    }
    db_by_id = {
        _safe_int_or_none(location.get("id")): location
        for location in flatten_db_locations(db_locations or [])
        if _safe_int_or_none(location.get("id")) is not None
    }

    def _resolve_db_id(internal_id: Any, depth: int = 0) -> Optional[int]:
        if depth > 10:
            return None
        location = location_map.get(str(internal_id or ""))
        if not location:
            return None
        db_id = _safe_int_or_none(location.get("location_db_id"))
        if db_id is not None:
            return db_id
        return _resolve_db_id(location.get("parent_id"), depth + 1)

    for group in merged.get("shot_groups") or []:
        if not isinstance(group, dict):
            continue
        for shot in group.get("shots") or []:
            if not isinstance(shot, dict) or not shot.get("location_id"):
                continue
            db_id = _resolve_db_id(shot.get("location_id"))
            if db_id is None:
                continue
            db_row = db_by_id.get(db_id) or {}
            fallback_name = str(
                (location_map.get(str(shot.get("location_id"))) or {}).get("name") or ""
            )
            shot["db_location_id"] = db_id
            shot["location_name"] = db_row.get("name") or fallback_name
            shot["db_location_pic"] = db_row.get("reference_image") or ""
    return merged


async def step_merge(task: ScriptSplitTask) -> None:
    """合并全部分段，执行全局规范化与质检。"""
    completed = ScriptSplitSegmentModel.get_completed(task.id)
    expected = int(task.total_segment_count or 0)
    if expected <= 0 or len(completed) != expected:
        raise EngineError(
            "invalid_segment_checkpoint_state",
            f"分段检查点不完整：expected={expected}, completed={len(completed)}",
        )

    merged = _merge_segments(completed)
    # 标题 block 在规划阶段被排除后，拆分模型看不到剧名；
    # script_title 为空时用排除区提取的剧名回填。
    if not merged.get("script_title"):
        plan_metadata = (task.get_segment_plan() or {}).get("metadata")
        plan_title = ""
        if isinstance(plan_metadata, dict):
            plan_title = str(plan_metadata.get("script_title") or "").strip()
        if plan_title:
            merged["script_title"] = plan_title
    # 全局资产清理 + 空间修复 + 分组重排（复用 script_parser 后处理）
    from llm.script_parser import (
        sanitize_parsed_prop_references,
        sanitize_parsed_location_references,
        repair_spatial_layout_continuity,
        reorganize_shot_groups,
    )
    cfg = task.get_request_config()
    character_contract = await _ensure_task_character_contract(task, cfg)
    strategy = get_script_split_strategy(cfg.get("sequence_mode", "speed"))
    db_locations = None
    db_props: List[Dict[str, Any]] = []
    world_id = cfg.get("world_id")
    if world_id not in (None, ""):
        from model.location import LocationModel
        from model.props import PropsModel

        # 合并阶段必须重新加载当前世界的完整场景树。分段解析结果中的
        # location_db_id 已经过单段校验；若这里不给 sanitizer 数据库视图，
        # 它会把所有非空 DB id 都误判成模型编造值并清空 shot.location_id。
        db_locations = await asyncio.to_thread(
            LocationModel.get_tree_by_world,
            int(world_id),
            None,
        )
        # 道具同理：必须给 sanitizer 数据库视图与剧本原文，
        # 否则所有道具都会被误判成幻觉并清空 props/props_present。
        props_result = await asyncio.to_thread(
            PropsModel.list_by_world,
            int(world_id),
            1,
            ScriptSplitConstants.MERGE_PROPS_PAGE_SIZE,
        )
        db_props = (props_result or {}).get("data") or []
    if strategy.parallel_enabled:
        try:
            merged = strategy.repair_merged_result(
                merged,
                task.get_segment_plan() or {},
            )
        except ValueError as exc:
            raise EngineError("quality_merge_invalid", str(exc)) from exc
        # 先恢复规划阶段的全局注册表，再清理引用，避免并发段只返回实体子集时误删合法 ID。
        merged = sanitize_parsed_prop_references(merged, db_props, task.script_content or "")
        merged = sanitize_parsed_location_references(merged, db_locations)
    else:
        merged = sanitize_parsed_prop_references(merged, db_props, task.script_content or "")
        merged = sanitize_parsed_location_references(merged, db_locations)
        merged = repair_spatial_layout_continuity(merged)

    # 「生成 3D 导演台」关闭：确定性剥离 three.js 空间代码（LLM 偶发产出兜底），
    # 保证故事板 / 视频工作流两侧均不出现 3D 导演台数据。
    if not _director_stage_frozen(task, cfg):
        stripped = _strip_three_scene_code(merged)
        if stripped:
            logger.info(
                "task %s 3D 导演台已关闭，合并阶段剥离 %d 个镜头的 three_scene_code",
                task.id, stripped,
            )

    # 合并前再检规划 registry（生成中途可能被用户删除世界场景）
    plan = task.get_segment_plan() or {}
    if plan.get("compiled_registry"):
        plan_errors, locations_realigned = _planned_location_hard_errors(
            plan, db_locations or [],
        )
        if locations_realigned:
            # 父级冲突已按数据库自动对齐：回写持久化 plan 与 accepted registry
            _persist_realigned_plan_locations(task, plan)
        if plan_errors:
            logger.error(
                "task %s 合并前规划 registry L0 复检失败（资产可能已变更）: %s",
                task.id,
                [error.get("code") for error in plan_errors],
            )
            _pause_for_hard_gate(plan_errors)

    hard_structure_errors = validate_full_location_structure(
        merged,
        db_locations or [],
    )
    if hard_structure_errors:
        if any(
            error.get("code") == "new_root_location_forbidden"
            for error in hard_structure_errors
            if isinstance(error, dict)
        ):
            logger.error(
                "task %s 合并阶段仍命中 new_root_location_forbidden，"
                "说明 L0/L1 可能漏检: %s",
                task.id,
                hard_structure_errors,
            )
        errors_by_segment = _map_location_errors_to_segments(
            completed,
            hard_structure_errors,
        )
        await asyncio.to_thread(
            ScriptSplitSegmentModel.reopen_completed_for_hard_errors,
            task.id,
            errors_by_segment,
        )
        _pause_for_hard_gate(hard_structure_errors)

    # 总分镜时长控制：先把有对白镜头的时长锚定到台词朗读时长（无对白镜头
    # 保留 LLM 预估），再把全部分镜总时长双向归一到目标的 ±15% 容差区间内
    # （LLM 拆得超长则压缩合并，拆得过短则等比放大——例如 2 倍节奏下 LLM
    # 往往只拆出 0.7 倍左右的短镜头）。
    # 目标口径优先级：剧本自述标注总时长（倍率×标注秒数，不除以对白占比）
    # → 结构化 dialogue（倍率×台词总时长÷对白占比）→ 启发式行过滤
    # → 旧口径（倍率×整篇剧本基准时长）。
    # 必须位于 reorganize_shot_groups 之前：放大后组内总时长会超组上限，
    # 由随后的 reorganize 拆组恢复；单镜头放大受 max_group_duration 截断，
    # 保证 reorganize 能拆。renumber_global 在最后重排编号。
    duration_multiplier = _safe_duration_multiplier(cfg)
    if duration_multiplier > 0:
        dialogue_matched_shots = apply_dialogue_matched_shot_durations(merged)
        merged_shots = [
            s
            for g in (merged.get("shot_groups") or [])
            for s in (g.get("shots") or [])
        ]
        dialogue_seconds_total = round(
            sum(compute_shot_dialogue_seconds(s) for s in merged_shots), 1)
        estimated_seconds = estimate_script_duration_seconds(task.script_content or "")
        declared_seconds = _plan_declared_duration_seconds(
            plan, task.script_content or "")
        target_seconds, target_source = compute_total_duration_target_seconds(
            task.script_content or "",
            dialogue_seconds_total,
            duration_multiplier,
            declared_duration_seconds=declared_seconds,
        )
        control_report = enforce_total_duration_limit(
            merged,
            target_seconds,
            # 放大靠更多镜头而非拉长单镜头：单镜头上限 10s（与 prompt 的
            # 3~8 秒正常节奏配套），而非 max_group_duration
            max_shot_seconds=ScriptSplitConstants.TOTAL_DURATION_SHOT_EXPAND_MAX_SECONDS,
        )
        control_report["multiplier"] = duration_multiplier
        control_report["estimated_script_seconds"] = estimated_seconds
        control_report["dialogue_matched_shots"] = dialogue_matched_shots
        control_report["dialogue_seconds_total"] = dialogue_seconds_total
        control_report["target_source"] = target_source
        if target_source == "declared" and declared_seconds:
            control_report["declared_duration_seconds"] = declared_seconds
        _ensure_metadata_dict(merged)["total_duration_control"] = control_report
        logger.info(
            "task %s 总分镜时长控制: 台词总时长 %.1fs（锚定镜头=%d，口径=%s）"
            "× %s倍 → 目标 %.1fs，实际 %.1fs → %.1fs（方向=%s，等比缩放=%s，"
            "兜底合并镜头=%d，单镜头截断=%d，差额=%.1fs）",
            task.id,
            dialogue_seconds_total,
            dialogue_matched_shots,
            target_source,
            duration_multiplier,
            target_seconds,
            control_report.get("total_before", 0),
            control_report.get("total_after", 0),
            control_report.get("direction"),
            control_report.get("scaled"),
            int(control_report.get("merged_shots", 0) or 0),
            int(control_report.get("shot_max_capped", 0) or 0),
            float(control_report.get("shortfall_seconds", 0) or 0),
        )

    merged = reorganize_shot_groups(
        merged, cfg.get("max_group_duration", 15))
    merged = renumber_global(merged)
    # 角色形象变化：清洗 LLM 变化点标记并向前传播持续状态（必须在
    # reorganize/renumber 之后按最终镜头顺序执行，见
    # docs/storyboard/script_split_character_variant.md）
    from services.script_split_character_variant_service import (
        sanitize_and_propagate_appearance_changes,
    )
    merged = sanitize_and_propagate_appearance_changes(merged)
    # 回填 shot 级场景字段（db_location_id/location_name/db_location_pic）。
    # 视频工作流来源不经过发布 bootstrap，前端只能依赖这些字段匹配世界场景。
    merged = _enrich_shot_location_fields(merged, db_locations)
    # 以 character_db_id 为真值归一化角色名：LLM 语义匹配常能正确回填
    # db_id，但 name/【【】】标记输出简称（「哈利」→「哈利波特」）或分隔符
    # 变体（「德拉科莉亚·马尔福」→「德拉科莉亚马尔福」），下游按名精确
    # 查库会 miss。故事板与视频工作流来源共用 merge；发布期 bootstrap
    # 另有同规则兜底（历史检查点恢复等绕过合并归一化的路径）。
    character_renamed = normalize_characters_by_db_id(merged, character_contract)
    if character_renamed:
        _ensure_metadata_dict(merged)["character_name_normalized"] = character_renamed
        logger.info(
            "task %s 按 character_db_id 归一化角色名: %s",
            task.id, character_renamed,
        )
    character_hard_errors = validate_segment_character_contract(
        merged,
        character_contract,
        task.get_accepted_registry(),
    )
    if character_hard_errors:
        errors_by_segment = _map_character_errors_to_segments(
            completed,
            character_hard_errors,
        )
        await asyncio.to_thread(
            ScriptSplitSegmentModel.reopen_completed_for_hard_errors,
            task.id,
            errors_by_segment,
        )
        _pause_for_character_contract(character_hard_errors)
    ScriptSplitTaskModel.save_field(task.id, final_result_json=merged)
    ScriptSplitTaskModel.update_status(
        task.id, ScriptSplitConstants.STATUS_PUBLISHING,
        phase="publishing", progress=95,
    )


# ---- 单步：故事板发布（仅 storyboard 来源）----

async def _run_publish_guard_repairs(
    task: ScriptSplitTask,
    final_result: Dict[str, Any],
    workflow_ratio: str,
    cfg: Dict[str, Any],
) -> Tuple[Dict[str, int], Dict[int, List[Dict[str, Any]]], List[Dict[str, Any]]]:
    """发布终检·守卫修复段：参照物锚定 → 整链取景复检 → 越界钳制 → 越轴守卫 → 道具定义回收注入。

    故事板发布（step_publish）与画布直拆（_finalize_non_storyboard_split）共用：
    守卫与任务来源无关，作用的都是「落库 / 前端将要重放的那条链」。只做同步
    DB 读取（to_thread）、零 DB 写入；修复就地写回 final_result，是否落库由
    调用方决定。返回（各项修复镜数，体块数据流，布景世界数据流），后两者
    供 _append_publish_final_diagnostics 复用，免得重复查库。世界分解
    decompose_parsed_three_codes 有 DB 副作用、属故事板物化专用，不在此处。
    """
    # C-3① 体块数据流（actor_stage_collision_handoff.md）：每镜 db_location_id 已知
    # （故事板来源此时世界分解已完成），查各 location 的布景世界并解析成体块纯数据
    # （{location_id: [体块]}），供发布终检的碰撞守卫判定「站立角色嵌家具」。
    # 同步 DB 调用放 to_thread（AGENTS.md 规则 1）；无带 db_location_id 的
    # 镜返回空表（零查询开销，守卫按缺省 fail-open 跳过体块判定）。
    location_stage_blocks = await asyncio.to_thread(
        _load_stage_blocks_by_location, final_result,
    )
    # 站位-槽位锚定数据流：各 location 布景世界代码原文（fixture 唯一真源），
    # 供发布终检的锚定 pass 按 shot['location_name'] 匹配（合并阶段已回填）。
    location_worlds = await asyncio.to_thread(
        _load_location_worlds_by_id, final_result,
    )

    # 参照物锚定守卫（glb_object_anchor，2026-12-20 画布工作流 14「点名了卷帘门
    # 却站到房间另一头」）：按角色调用里的 near 声明校验站位，过远则吸附到
    # 参照物旁。必须先于取景守卫——人先挪到位、机位再对准（越界钳制挪动小，
    # 仍在取景之后）。房间包围盒在这里读一次，越界钳制复用。
    room_bounds_by_id = await asyncio.to_thread(
        _load_room_bounds_by_location, final_result,
    )
    anchor_objects_by_id = await asyncio.to_thread(
        _load_glb_anchor_objects_by_location, final_result,
    )
    anchored = await asyncio.to_thread(
        _snap_three_scene_anchors, task.id, final_result, anchor_objects_by_id, room_bounds_by_id,
    )

    # P1-C 发布整链终检（scene_3d_world_binding_design.md §2.3）：发布
    # 合并/候选取舍会裁镜，被裁镜的 moveActor/makeProp 从链上消失，后镜
    # 继承的链状态与守卫当年验证的版本不同；QC 修正轮、回看补丁、裁镜与
    # 未来新增写路径全部在此闭环——对 final_result（= 真实落库链）按
    # 发布顺序整链重放 repair_code_sequence + repair_framing_sequence
    # （纯函数、幂等、零 LLM，to_thread 不阻塞事件循环）。修复写回
    # final_result（随后入库），诊断逐条 logger.info（复用函数内日志）。
    recheck_repaired = await asyncio.to_thread(
        _repair_three_scene_framing,
        final_result,
        {
            "segment_id": "发布终检",
            "three_code_aspect": aspect_from_ratio(workflow_ratio),
            "location_blocks": location_stage_blocks,
            "location_worlds": location_worlds,
        },
    )

    # 越界钳制守卫（2026-12-17 故事板3 分镜3「人物跑到场景外」防复发）：
    # 角色/道具 XZ 站位钳进各场景房间包围盒（GLB 场景=spatial_json.room
    # 矩形，体块场景=world_bounds），确定性改写、零 LLM、幂等。放取景守卫
    # 之后（取景只动机组成立场不动）、越轴守卫之前——越轴在最终站位上收敛。
    bounds_repaired = await asyncio.to_thread(
        _clamp_three_scene_bounds, final_result, room_bounds_by_id,
    )

    # 相邻镜越轴守卫（three_axis，2026-12-08 world311 第1集分镜4→5）：必须在
    # 碰撞/取景/orbit 守卫之后——它们都会移动机位，越轴只能在最终机位上收敛。
    # 纯几何、幂等、零 LLM；修复写回 final_result，诊断挂 shot.location_diagnostics。
    axis_repaired = await asyncio.to_thread(
        _repair_axis_crossing,
        task,
        final_result,
        {
            "segment_id": "发布终检",
            "three_code_aspect": aspect_from_ratio(workflow_ratio),
            "location_blocks": location_stage_blocks,
            "location_worlds": location_worlds,
        },
    )

    # P2-F 道具 makeProp 回收注入（§2.6）：从各段 checkpoint 重建
    # PropBuildRegistry，把随被裁镜丢失的 makeProp（含 build 外形）在链上
    # 首次引用镜补回；找不到 build 的道具保持现状（占位球 + 既有隐式创建
    # 诊断）。数据源核实结论见函数 docstring（真机任务 69：完整注入可行）。
    reinstated = 0
    # 判定同源（develop_f1399）：导演台开关以拆分时固化到 segment_plan_json 的值为准，
    # 老任务没有该键时 _director_stage_frozen 内部回退 _director_stage_enabled(cfg)。
    if _director_stage_frozen(task, cfg):
        # _spatial_enabled() 关闭时该函数裸 return None，按 0 计
        reinstated = int(await asyncio.to_thread(
            _reinstate_prop_builds_from_checkpoints, task.id, final_result,
        ) or 0)
    return (
        {
            "framing": int(recheck_repaired or 0),
            "bounds": int(bounds_repaired or 0),
            "axis": int(axis_repaired or 0),
            "anchors": anchored,
            "props": reinstated,
        },
        location_stage_blocks,
        location_worlds,
    )


async def _append_publish_final_diagnostics(
    task: ScriptSplitTask,
    final_result: Dict[str, Any],
    workflow_ratio: str,
    location_stage_blocks: Dict[int, List[Dict[str, Any]]],
    location_worlds: List[Dict[str, Any]],
) -> int:
    """发布终检·诊断附加段：守卫修完的机位才是最终机位，在其上做终检后口径的诊断。

    只往 shot['location_diagnostics'] 追加警告（各自按 code / message 去重，
    重入不堆叠），不改代码、不写 DB。返回追加诊断的镜头数。两种任务来源共用。
    """
    touched = 0
    # 描述-布景冲突诊断（发布终检后口径，2026-11-28 task 82 缺口）：终检
    # 修完的机位才是真实落库机位；校对器在回看时刻的机位上判定，终检再改
    # 机位后残留的描述-机位矛盾由本检测兜底可见。诊断写进 final_result 的
    # shot.location_diagnostics，随 build_storyboard_scenes 落库。
    touched += int(await asyncio.to_thread(
        _append_desc_stage_conflict_diagnostics,
        task,
        final_result,
        {
            "segment_id": "发布终检",
            "three_code_aspect": aspect_from_ratio(workflow_ratio),
            "location_blocks": location_stage_blocks,
        },
    ) or 0)
    # 正反面矛盾诊断（发布终检后口径，与 desc_stage_conflict 同缺口）：终检
    # 修完的机位才是真实落库机位；回看没修的「机位在角色背后」在此最终复核
    # 可见。整链无段间播种（重放跨段顺序推进，与 repair_framing_sequence
    # 的整链 items 同口径），诊断随 build_storyboard_scenes 落库。
    touched += int(await asyncio.to_thread(
        _append_desc_facing_back_diagnostics,
        task,
        final_result,
        {
            "segment_id": "发布终检",
            "three_code_aspect": aspect_from_ratio(workflow_ratio),
        },
    ) or 0)
    # 段内链完整性诊断（发布终检 + 道具注入之后的最终代码）：本镜增量引用了
    # 本场景段内没创建过的角色/道具 → warning（预览会隐式创建）。防「跨段泄漏」
    # 这类问题静默复发，同时暴露 LLM 自己写错的跨段 moveActor。
    touched += int(await asyncio.to_thread(
        _append_segment_chain_integrity_diagnostics,
        final_result,
        location_worlds,
    ) or 0)
    # 角色缺失兜底诊断（与段内链完整性同位置、同一份最终代码）：提示词提到但
    # 本场景段 3D 链上没有的角色（段级定向补写未覆盖 / fail-open / 模型判错）
    # 逐镜记 warning。模型已判"不在场"的角色带 name 标记，不再重复告警。
    touched += int(await asyncio.to_thread(
        _append_actor_not_on_chain_diagnostics,
        final_result,
        location_worlds,
    ) or 0)
    return touched


async def _finalize_non_storyboard_split(
    task: ScriptSplitTask,
    cfg: Dict[str, Any],
) -> None:
    """非故事板来源（画布直拆）的发布终检收尾：过一遍守卫与诊断，有改动才落库。

    画布来源不物化分镜（节点由前端自行生成），故事板专用且有 DB 副作用的步骤
    ——世界分解、角色/场景资产化、分镜落库、配音对账——都不在此列；但发布终检
    的越界钳制等守卫与任务来源无关，此前挂在那之后、对画布来源从不执行
    （2026-12-20 画布工作流 14：GLB 房间进深 4.5m，拆分模型把角色摆到 z=2.6，
    导演台人偶站在墙外；同一代码干跑钳制可修，只是没被调到）。

    先落库、再由调用方标记 completed：最终结果接口只在 completed 后可取，
    前端拿到的就是终检后的代码。重入幂等（守卫幂等、诊断去重）。
    fail-open：终检任何异常只告警，final_result 原样保留、拆分照常完成——
    终检是新增挂点，不能让守卫自身的毛病把既有画布拆分搞挂。
    """
    try:
        final_result = task.get_final_result()
        if not final_result:
            return
        workflow_ratio = str(cfg.get("workflow_ratio") or "").strip()
        (
            repairs,
            location_stage_blocks,
            location_worlds,
        ) = await _run_publish_guard_repairs(
            task, final_result, workflow_ratio, cfg,
        )
        diagnosed = await _append_publish_final_diagnostics(
            task, final_result, workflow_ratio,
            location_stage_blocks, location_worlds,
        )
        if not any(repairs.values()) and not diagnosed:
            return
        await asyncio.to_thread(
            ScriptSplitTaskModel.save_field,
            task.id, final_result_json=final_result,
        )
        logger.info(
            "task %s 发布终检（非故事板来源）：参照物锚定 %d 镜、整链取景修复 %d 镜、越界钳制 %d 镜、"
            "越轴守卫修复 %d 镜、道具定义回收注入 %d 镜、诊断追加 %d 镜",
            task.id, repairs["anchors"], repairs["framing"], repairs["bounds"],
            repairs["axis"], repairs["props"], diagnosed,
        )
    except Exception:
        logger.exception(
            "task %s 发布终检失败（放行：按未修复的最终结果完成）", task.id,
        )


async def step_publish(task: ScriptSplitTask) -> None:
    """故事板来源的发布：把 final_result 物化为 storyboard_scene（幂等）。

    见设计文档 §15。视频工作流来源不物化分镜（前端自行物化节点），只过
    发布终检（_finalize_non_storyboard_split）。
    """
    cfg = task.get_request_config()
    character_contract = await _ensure_task_character_contract(task, cfg)
    if cfg.get("source") != "storyboard":
        # 非故事板来源：先过发布终检再标记完成（越界钳制等守卫此前对画布直拆
        # 从不执行）；不物化分镜，节点由前端自行生成
        await _finalize_non_storyboard_split(task, cfg)
        ScriptSplitTaskModel.update_status(
            task.id, ScriptSplitConstants.STATUS_COMPLETED,
            phase="done", progress=100,
        )
        return

    storyboard_id = cfg.get("storyboard_id")
    if not storyboard_id:
        raise EngineError("no_storyboard_id", "故事板任务缺少 storyboard_id")

    final_result = task.get_final_result()
    if not final_result:
        raise EngineError("no_final_result", "无最终结果可发布")

    publish_character_errors = validate_segment_character_contract(
        final_result,
        character_contract,
        task.get_accepted_registry(),
    )
    if publish_character_errors:
        completed_segments = await asyncio.to_thread(
            ScriptSplitSegmentModel.get_completed,
            task.id,
        )
        errors_by_segment = _map_character_errors_to_segments(
            completed_segments,
            publish_character_errors,
        )
        await asyncio.to_thread(
            ScriptSplitSegmentModel.reopen_completed_for_hard_errors,
            task.id,
            errors_by_segment,
        )
        await asyncio.to_thread(
            ScriptSplitTaskModel.clear_final_result,
            task.id,
        )
        _pause_for_character_contract(publish_character_errors)

    # 幂等恢复：检查是否已全部落库
    from model.storyboard import StoryboardModel, StoryboardSceneModel
    expected_count = sum(
        len(g.get("shots", []) or [])
        for g in (final_result.get("shot_groups") or [])
    )
    existing_count = await asyncio.to_thread(
        StoryboardModel.count_scenes_by_split_task, task.id
    )
    if existing_count > 0:
        if existing_count != expected_count:
            # 存在但不完整或有冲突：按设计文档 §15 停止发布
            raise EngineError(
                "publish_conflict",
                f"故事板已有 {existing_count} 个分镜（预期 {expected_count}），"
                f"可能存在手工分镜或发布中断残留，停止发布避免重复",
            )
        # 已全部发布：不直接 completed，先走配音对账（关闭 §2.3 的恢复漏洞）
        await _reconcile_voiceover_and_finalize(task, final_result)
        return

    # 再次检查故事板是否已有非本任务的分镜
    existing_scenes = await asyncio.to_thread(
        StoryboardSceneModel.list_by_storyboard, storyboard_id
    )
    if existing_scenes:
        raise EngineError(
            "storyboard_has_scenes",
            "故事板已存在分镜，不能重复生成",
        )

    # 角色形象变化变体生成（幂等、分 tick 推进，见
    # docs/storyboard/script_split_character_variant.md）。发布不再等待变体图
    # 终态：这里只负责提交尚未提交的变体并保存 plan 检查点；仍未终态的变体
    # 落库时记入分镜 prompt_json.pending_reference_selections，由
    # grid_image_task item_type=7 终态回填（成功写 {url,label}，失败/超时清除
    # 后该镜头降级用主参考图）。
    variant_enabled = bool(cfg.get(
        "enable_character_variant",
        ScriptSplitConstants.ENABLE_CHARACTER_VARIANT_DEFAULT,
    ))
    if variant_enabled:
        from services.script_split_character_variant_service import (
            ensure_character_variants,
        )
        variant_summary = await asyncio.to_thread(
            ensure_character_variants, task, final_result,
        )
        if not variant_summary.get("all_settled"):
            # 只保存 plan 检查点（含已提交 task_key），不再 return：worker 崩溃
            # 重入时不重复提交，发布照常继续。
            ScriptSplitTaskModel.save_field(task.id, final_result_json=final_result)
            logger.info(
                "task %s 角色形象变体未全部终态，发布不等待（未就绪记为镜头待回填）: %s",
                task.id, variant_summary,
            )

    # 发布前最后一道独立结构硬门禁。必须位于 bootstrap/create_scenes 之前，
    # 防止历史检查点、恢复流程或并发修改绕过合并级校验并产生非法场景资产。
    publish_db_locations = await _load_current_db_locations(cfg)
    publish_hard_errors = validate_full_location_structure(
        final_result,
        publish_db_locations,
    )
    if publish_hard_errors:
        _pause_for_hard_gate(publish_hard_errors)

    # 0. 角色资产化（character bootstrap）：剧本新角色自动入库并回填
    #     character_db_id（短名归一化到库内完整名 + 提示词标记同步改写），
    #     避免 scene 提示词携带【【角色】】标记但库中无此角色（幽灵角色），
    #     导致分镜生图参考图静默丢失、点击角色框报"角色不存在"。
    #     单角色失败仅 warning；整体异常放行（角色按未入库处理，不阻塞发布）。
    world_id = cfg.get("world_id")
    if world_id:
        from services.storyboard_character_bootstrap_service import (
            StoryboardCharacterBootstrapService,
        )
        try:
            character_bootstrap_result = await asyncio.to_thread(
                StoryboardCharacterBootstrapService().bootstrap,
                final_result, int(world_id), int(task.user_id),
            )
            final_result.setdefault("metadata", {})["character_bootstrap"] = {
                "created": int(character_bootstrap_result.get("created_character_count") or 0),
                "reused": int(character_bootstrap_result.get("reused_character_count") or 0),
                "renamed": character_bootstrap_result.get("renamed") or {},
                "warnings": character_bootstrap_result.get("warnings") or [],
            }
        except Exception as exc:
            logger.warning(
                "task %s 角色资产化失败（放行，库外角色按未入库处理）: %s",
                task.id, exc, exc_info=True,
            )

    # 1. 场景资产化（location bootstrap）
    from services.storyboard_location_bootstrap_service import (
        LocationBootstrapStructureError,
        StoryboardLocationBootstrapService,
    )
    bootstrap_result = None
    if world_id:
        try:
            bootstrap_result = await asyncio.to_thread(
                StoryboardLocationBootstrapService().bootstrap,
                final_result, world_id, task.user_id,
            )
        except LocationBootstrapStructureError as exc:
            raise TaskPaused(exc.code, exc.message) from exc
        if str(cfg.get("sequence_mode") or "").strip().lower() == "quality":
            quality_strategy = get_storyboard_quality_sequence_strategy()
            await asyncio.to_thread(
                quality_strategy.prepare_location_references,
                final_result,
                bootstrap_result,
                int(world_id),
                int(task.user_id),
                str(task.auth_token or ""),
            )

    # 2. 构造 scenes_payload（携带角色形象变化变体选择，使分镜生图直接
    #     使用新形象：reference_selections → select_reference_variant_for_asset）。
    #     已生成的变体写 reference_selections；仍未终态的记 pending_reference_
    #     selections，由宫格任务终态回填（见文档 §5）。
    from api.storyboard import (
        build_storyboard_scenes_from_parsed_script,
        decompose_parsed_three_codes,
    )
    from services.script_split_character_variant_service import (
        SUMMARY_METADATA_KEY,
        build_character_variant_summary,
        collect_pending_variant_map,
        collect_ready_variant_map,
    )
    if variant_enabled:
        # 落库前最后一次推进：把场景资产化期间已完成的变体直接写进分镜，
        # 其余仍未终态的由 grid_image_task 回填，不再阻塞。
        second_summary = await asyncio.to_thread(
            ensure_character_variants, task, final_result,
        )
        if int(second_summary.get("total") or 0) > 0:
            _ensure_metadata_dict(final_result)[SUMMARY_METADATA_KEY] = (
                build_character_variant_summary(final_result)
            )
            ScriptSplitTaskModel.save_field(task.id, final_result_json=final_result)
            logger.info(
                "task %s 发布时角色形象变体状态: ready=%s pending=%s submitted=%s"
                " failed=%s skipped=%s",
                task.id,
                second_summary.get("ready"),
                second_summary.get("pending"),
                second_summary.get("submitted"),
                second_summary.get("failed"),
                second_summary.get("skipped"),
            )
    style = ""
    workflow_ratio = ""
    try:
        sb = await asyncio.to_thread(StoryboardModel.get_by_id, storyboard_id)
        if sb:
            style = sb.style or ""
            workflow_ratio = str(getattr(sb, "workflow_ratio", "") or "")
    except Exception:
        pass

    # 场景世界分解（location_3d_space_design.md §8.1）显式执行（原在
    # build_storyboard_scenes_from_parsed_script 内部）：P1-C 发布终检与
    # P2-F 道具回收注入必须作用于**分解后的真实落库链**（段首镜布景已
    # 上提/剥离，分镜只留段内增量 + setCamera）——在分解前的链上终检，
    # 验证的就不是落库产物；注入的 makeProp 定义写进段首镜布景区会被
    # 「非空则复用」分支剥离丢弃。分解含同步 DB 读写，落在 to_thread
    # 线程中，不阻塞事件循环。「生成 3D 导演台」关闭时无 three_scene_code
    # 产物，天然不分解。
    if _director_stage_frozen(task, cfg):
        await asyncio.to_thread(decompose_parsed_three_codes, final_result)

    # 发布终检（守卫修复 + 诊断附加）：两种任务来源共用，顺序与说明见
    # _run_publish_guard_repairs / _append_publish_final_diagnostics。
    (
        repairs,
        location_stage_blocks,
        location_worlds,
    ) = await _run_publish_guard_repairs(
        task, final_result, workflow_ratio, cfg,
    )
    if any(repairs.values()):
        # 修复/注入写回检查点：发布中断重入时幂等复放，结果一致
        await asyncio.to_thread(
            ScriptSplitTaskModel.save_field, task.id, final_result_json=final_result,
        )
        logger.info(
            "task %s 发布前整链终检修复 %d 镜、参照物锚定 %d 镜、越界钳制 %d 镜、越轴守卫修复 %d 镜、道具定义回收注入 %d 镜",
            task.id, repairs["framing"], repairs["anchors"], repairs["bounds"],
            repairs["axis"], repairs["props"],
        )
    await _append_publish_final_diagnostics(
        task, final_result, workflow_ratio,
        location_stage_blocks, location_worlds,
    )
    scenes_payload = await asyncio.to_thread(
        build_storyboard_scenes_from_parsed_script,
        final_result, style,
        character_variants=collect_ready_variant_map(final_result),
        pending_character_variants=collect_pending_variant_map(final_result),
        video_gen_mode=str(cfg.get("video_gen_mode") or ""),
        max_shot_duration=cfg.get("max_shot_duration") or cfg.get("max_group_duration"),
        # 场景世界分解已在上方显式执行（见注释），此处不再重复
        decompose_locations=False,
    )

    # 3. 幂等创建分镜（带 script_split_task_id + source_shot_key）
    await asyncio.to_thread(
        StoryboardModel.create_scenes,
        storyboard_id, task.user_id, scenes_payload, task.id,
    )
    logger.info("task %s 分镜落库完成，storyboard %s 创建 %d 个分镜",
                task.id, storyboard_id, len(scenes_payload))

    # 4. 配音对账并决定是否 completed（首次发布路径）
    await _reconcile_voiceover_and_finalize(task, final_result)


# ① 发布后缺码兜底（双保险，开关 SpatialPromptConstants.SPATIAL_MISSING_CODE_BACKFILL_ENABLED）：
# fire-and-forget 任务持引用防 GC，完成后回调移除。
_BACKFILL_TASKS: set = set()


def _spawn_missing_three_code_backfill(task: ScriptSplitTask) -> None:
    """异步拉起发布后缺码兜底：不阻塞发布完成路径，异常只告警。"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.warning("task %s 缺码兜底跳过：无事件循环", getattr(task, "id", None))
        return
    bg = loop.create_task(_backfill_missing_three_codes(task))
    _BACKFILL_TASKS.add(bg)
    bg.add_done_callback(_BACKFILL_TASKS.discard)


async def _backfill_missing_three_codes(task: ScriptSplitTask) -> None:
    """① 发布后缺码兜底：轻量扫描全板，对仍缺 three_scene_code 的分镜自动补建。

    与 ②（llm/script_parser.py 解析处单镜定向重试）构成双保险：② 只覆盖
    「段内 LLM 响应漏写整段缺键」这一最高频路径；这里覆盖发布后仍可能缺码的
    其余路径（② 重试失败/被跳过、段级部分发布、补建中途异常等）。
    2026-12-18 故事板11 分镜2 事故：拆分响应里该镜整个缺失 three_scene_code，
    链路只记诊断快照不补救 → 前端常驻缺码横幅、3D 预览回退布局示意图。

    幂等：supplement_scene_three_scene 对已有代码的分镜直接 reused=True。
    仅异步 3D 管线（SPATIAL_3D_ASYNC_ENABLED + SPATIAL_PROMPT_ENABLED）关闭时
    运行——开启时 spatial_3d_task 全量负责，不重复补建。
    全板 fail-open：任何异常只告警，不影响拆分 completed 状态。
    """
    try:
        if not SpatialPromptConstants.SPATIAL_MISSING_CODE_BACKFILL_ENABLED:
            return
        if (
            SpatialPromptConstants.SPATIAL_3D_ASYNC_ENABLED
            and SpatialPromptConstants.SPATIAL_PROMPT_ENABLED
        ):
            return
        if not task.source_id or str(task.source_type or "") != ScriptSplitConstants.SOURCE_TYPE_STORYBOARD:
            return
        storyboard_id = int(task.source_id)

        from model.storyboard_scene import StoryboardSceneModel
        from services.storyboard_spatial import supplement_scene_three_scene
        from services.storyboard_spatial.shot_three_scene_generate import (
            scene_missing_three_code,
            storyboard_three_enabled,
        )

        scenes = await asyncio.to_thread(StoryboardSceneModel.list_by_storyboard, storyboard_id)
        scenes = sorted(
            scenes or [],
            key=lambda item: (
                float((item.get("sort_order") if isinstance(item, dict) else getattr(item, "sort_order", 0)) or 0),
                int((item.get("id") if isinstance(item, dict) else getattr(item, "id", 0)) or 0),
            ),
        )
        # 全板都无代码的故事板（旧 JSON 方案存量 / 关闭 3D 导演台拆分）不属于缺失
        if not storyboard_three_enabled(scenes):
            return
        missing = [s for s in scenes if scene_missing_three_code(s)]
        if not missing:
            return
        logger.info(
            "task %s 发布后缺码兜底：storyboard=%s %d/%d 镜缺 three_scene_code，开始自动补建",
            task.id, storyboard_id, len(missing), len(scenes),
        )
        filled = 0
        for scene in missing:
            scene_id = int((scene.get("id") if isinstance(scene, dict) else getattr(scene, "id", 0)) or 0)
            if not scene_id:
                continue
            try:
                result = await supplement_scene_three_scene(
                    scene_id,
                    auth_token=task.auth_token,
                    user_id=int(task.user_id or 0),
                )
                filled += 1
                logger.info(
                    "task %s 缺码兜底补建成功：storyboard=%s 分镜=%s reused=%s",
                    task.id, storyboard_id, scene_id, (result or {}).get("reused"),
                )
            except Exception as exc:
                # 单镜失败只告警不阻断：其余分镜继续补，缺的留下次拆分/手动补建
                logger.warning(
                    "task %s 缺码兜底补建失败（跳过）：storyboard=%s 分镜=%s: %s",
                    task.id, storyboard_id, scene_id, exc,
                )
        logger.info(
            "task %s 缺码兜底完成：storyboard=%s 补建成功 %d/%d 镜",
            task.id, storyboard_id, filled, len(missing),
        )
    except Exception as exc:
        logger.warning(
            "task %s 缺码兜底异常（不影响拆分完成态）: %s",
            getattr(task, "id", None), exc, exc_info=True,
        )


async def _reconcile_voiceover_and_finalize(task: ScriptSplitTask, final_result: Dict[str, Any]) -> None:
    """对账本任务的对话配音，并据此决定拆分任务是否进入 completed。

    方案 §9。无论首次发布还是发布恢复（existing_count==expected_count）都执行：
    - remaining_count > 0：保持 publishing，下个 worker tick 继续对账（publishing
      在 claim_next_task 的 recoverable 列表内，lease 过期后会被重新领取）。
    - remaining_count == 0：写 metadata 摘要后 completed。
    - remaining 只含「仍可处理且未完成」的对白（有台词+角色、未入队/未 skip），
      无角色旁白等不可自动处理的不阻挡 completed。
    - 临时系统错误（对账抛异常）：抛 voiceover_bootstrap_failed，按现有任务重试机制处理。

    拆分任务只等待「音频任务已可靠入队」，不等待 TTS 实际生成完成（方案 §9.3）。
    """
    from config.constant import StoryboardAudioGenerateConstants
    from services.storyboard_voiceover_bootstrap_service import (
        StoryboardVoiceoverBootstrapService,
    )

    try:
        # ensure_for_split_task 的 limit 是仅关键字参数，用 partial 包成无参 callable
        # 交给 to_thread，避免位置参数个数不匹配。
        _reconcile = functools.partial(
            StoryboardVoiceoverBootstrapService().ensure_for_split_task,
            task.id, task.user_id,
            limit=StoryboardAudioGenerateConstants.AUTO_VOICEOVER_SUBMIT_BATCH_SIZE,
        )
        summary = await asyncio.to_thread(_reconcile)
    except Exception as exc:
        logger.warning(
            "task %s 配音对账异常: %s", task.id, exc, exc_info=True,
        )
        raise EngineError(
            "voiceover_bootstrap_failed",
            f"配音对账失败: {exc}",
        )

    if int(summary.get("remaining_count") or 0) > 0:
        # 还有未对账对白：保持 publishing，下个 tick 继续
        ScriptSplitTaskModel.update_status(
            task.id, ScriptSplitConstants.STATUS_PUBLISHING,
            phase="voiceover_bootstrap",
        )
        logger.info(
            "task %s 配音对账进行中，submitted=%s reused=%s skipped=%s failed=%s remaining=%s",
            task.id,
            summary.get("submitted_count"), summary.get("reused_count"),
            summary.get("skipped_count"), summary.get("failed_count"),
            summary.get("remaining_count"),
        )
        return

    # remaining == 0：写 metadata 摘要（方案 §12.1）后 completed
    # 不保存 token、声音绝对路径或完整台词。
    skip_reason_counts: Dict[str, int] = {}
    for item in (summary.get("skipped") or []):
        reason = item.get("reason") or "unknown"
        skip_reason_counts[reason] = skip_reason_counts.get(reason, 0) + 1
    _ensure_metadata_dict(final_result)["voiceover_bootstrap"] = {
        "enabled": bool(summary.get("enabled")),
        "eligible": int(summary.get("eligible_count") or 0),
        "submitted": int(summary.get("submitted_count") or 0),
        "reused": int(summary.get("reused_count") or 0),
        "skipped": int(summary.get("skipped_count") or 0),
        "failed": int(summary.get("failed_count") or 0),
        "skip_reasons": skip_reason_counts,
        "completed_at": datetime.now().isoformat(),
    }
    ScriptSplitTaskModel.save_field(task.id, final_result_json=final_result)
    ScriptSplitTaskModel.update_status(
        task.id, ScriptSplitConstants.STATUS_COMPLETED,
        phase="done", progress=100,
    )
    logger.info(
        "task %s 发布完成（含配音对账），submitted=%s reused=%s skipped=%s failed=%s",
        task.id,
        summary.get("submitted_count"), summary.get("reused_count"),
        summary.get("skipped_count"), summary.get("failed_count"),
    )
    # 异步 3D 空间生成（storyboard_spatial_prompt_plan.md P2，D2）：拆分发布完
    # 即返回，three_scene_code 由后台任务逐镜生成、审核、守卫 patch 写回。
    # 开关关闭 / 无商业授权 / 无待生成镜时 create_for_storyboard 内部直接跳过。
    if (
        SpatialPromptConstants.SPATIAL_3D_ASYNC_ENABLED
        and SpatialPromptConstants.SPATIAL_PROMPT_ENABLED
        and task.source_id
        and str(task.source_type or "") == ScriptSplitConstants.SOURCE_TYPE_STORYBOARD
    ):
        try:
            from services.spatial_3d_task_service import create_for_storyboard

            request_cfg = task.get_request_config()
            await asyncio.to_thread(
                create_for_storyboard,
                int(task.source_id),
                int(task.user_id or 0),
                script_split_task_id=int(task.id),
                auth_token=task.auth_token,
                request={
                    "model": request_cfg.get("model"),
                    "model_id": request_cfg.get("model_id"),
                    "vendor_id": request_cfg.get("vendor_id"),
                    "enable_thinking": bool(request_cfg.get("enable_thinking", False)),
                    "thinking_effort": request_cfg.get("thinking_effort", "medium"),
                },
            )
        except Exception as exc:
            # 3D 任务入队失败不回滚拆分完成态：用户可手动重试（状态接口可见）
            logger.error(
                "task %s 异步 3D 任务入队失败（storyboard=%s）: %s",
                task.id, task.source_id, exc,
            )

    # ① 发布后缺码兜底（双保险）：轻量扫描全板，对仍缺 three_scene_code 的
    # 分镜自动补建。fire-and-forget 不阻塞完成路径；异步 3D 管线开启或开关
    # 关闭时函数内部直接跳过。
    _spawn_missing_three_code_backfill(task)


def _merge_segments(segments) -> Dict[str, Any]:
    """按 segment_index 顺序拼接已完成段的 parsed_data。"""
    merged: Dict[str, Any] = {
        "script_title": "",
        "characters": [],
        "locations": [],
        "props": [],
        "spatial_world": {"space_units": []},
        "shot_groups": [],
        "metadata": {},
    }
    seen_char = set()
    seen_loc = set()
    seen_prop = set()
    seen_space = set()
    total_dur = 0.0
    for seg in segments:
        parsed = seg.get_parsed_result() or {}
        if parsed.get("script_title") and not merged["script_title"]:
            merged["script_title"] = parsed["script_title"]
        # 实体去重合并（按 id）
        for c in parsed.get("characters", []) or []:
            if isinstance(c, dict) and c.get("id") not in seen_char:
                merged["characters"].append(c)
                seen_char.add(c.get("id"))
        for l in parsed.get("locations", []) or []:
            if isinstance(l, dict) and l.get("id") not in seen_loc:
                merged["locations"].append(l)
                seen_loc.add(l.get("id"))
        for p in parsed.get("props", []) or []:
            if isinstance(p, dict) and p.get("id") not in seen_prop:
                merged["props"].append(p)
                seen_prop.add(p.get("id"))
        for su in (parsed.get("spatial_world", {}) or {}).get("space_units", []) or []:
            if isinstance(su, dict) and su.get("space_unit_id") not in seen_space:
                merged["spatial_world"]["space_units"].append(su)
                seen_space.add(su.get("space_unit_id"))
        for g in parsed.get("shot_groups", []) or []:
            for s in g.get("shots", []) or []:
                dur = s.get("duration")
                if isinstance(dur, (int, float)):
                    total_dur += dur
                s["_segment_id"] = seg.segment_id
                s["_source_block_ids"] = seg.get_block_ids()
            merged["shot_groups"].append(g)
    merged["total_duration"] = int(total_dur)
    return merged


# ---- 辅助函数 ----

def _load_registry(task: ScriptSplitTask) -> AcceptedRegistry:
    """从 task.accepted_registry_json 重建 registry。"""
    reg = AcceptedRegistry()
    data = task.get_accepted_registry() or {}
    for c in data.get("characters", []) or []:
        if isinstance(c, dict) and c.get("id"):
            reg.commit_entity("character", c["id"], c)
    for l in data.get("locations", []) or []:
        if isinstance(l, dict) and l.get("id"):
            reg.commit_entity("location", l["id"], l)
    for p in data.get("props", []) or []:
        if isinstance(p, dict) and p.get("id"):
            reg.commit_entity("prop", p["id"], p)
    reg.spatial_world = data.get("spatial_world") or {"space_units": []}
    return reg


def _director_stage_enabled(cfg: Dict[str, Any]) -> bool:
    """「生成 3D 导演台」开关：效果模式 three.js 空间代码（three_scene_code）。

    显式 False 时关闭（拆分不产出任何 3D 导演台数据）。缺省回退服务端常量
    （config/constant.py ScriptSplitConstants.ENABLE_DIRECTOR_STAGE_DEFAULT），
    覆盖任务恢复等未走 _normalize_request_config 的路径。
    注意：仅效果模式（quality）会生成 three_scene_code，速度/均衡模式天然无此产物。
    """
    value = (cfg or {}).get("enable_director_stage")
    if value is None:
        return bool(ScriptSplitConstants.ENABLE_DIRECTOR_STAGE_DEFAULT)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _director_stage_frozen(task: ScriptSplitTask, cfg: Dict[str, Any]) -> bool:
    """读取拆分开始时固化的「生成 3D 导演台」开关（无固化值时回退实时判定）。

    合并/发布阶段只读固化值，不再重判 cfg：cfg 若在拆分过程中被改（用户中途
    关导演台、任务恢复走了未归一化的路径），旧实现会把模型按「要」写出的代码
    整段 pop 掉（或反过来保留空字段），且诊断日志与落库结果对不上账。
    老任务没有该键时回退 _director_stage_enabled(cfg)。
    """
    plan = task.get_segment_plan() or {}
    frozen = plan.get(ScriptSplitConstants.PLAN_KEY_DIRECTOR_STAGE) if isinstance(plan, dict) else None
    if isinstance(frozen, bool):
        return frozen
    return _director_stage_enabled(cfg)


def _freeze_director_stage(task: ScriptSplitTask, cfg: Dict[str, Any]) -> bool:
    """拆分开始时固化一次开关并写进 plan；已有固化值时直接复用（幂等）。

    持久化失败只告警：退化成实时判定等于旧行为，不能因此让拆分失败。
    """
    plan = task.get_segment_plan()
    if not isinstance(plan, dict) or not plan:
        return _director_stage_enabled(cfg)
    frozen = plan.get(ScriptSplitConstants.PLAN_KEY_DIRECTOR_STAGE)
    if isinstance(frozen, bool):
        return frozen
    frozen = _director_stage_enabled(cfg)
    plan[ScriptSplitConstants.PLAN_KEY_DIRECTOR_STAGE] = frozen
    try:
        ScriptSplitTaskModel.save_field(task.id, segment_plan_json=plan)
    except Exception:
        logger.warning(
            "task %s 固化 3D 导演台开关失败，回退实时判定", task.id, exc_info=True,
        )
    return frozen


def _iter_parsed_shots(parsed: Dict[str, Any]):
    for group in (parsed.get("shot_groups") or []):
        if not isinstance(group, dict):
            continue
        for shot in (group.get("shots") or []):
            if isinstance(shot, dict):
                yield shot


def _lock_prop_builds(parsed: Dict[str, Any], segment_context: Dict[str, Any]) -> int:
    """把本段道具调用改写成已锁定的 id。判定同源（three_code_gate 三态）：
    非 REQUESTED（导演台关闭/非效果模式/许可证失效/资产缺失/异步 3D 接管）
    一律不改代码。没有上游道具时也会跑：本段第一次出现、又没写 id 的道具
    会补上 p3d_N。
    """
    if not _spatial_enabled():
        return 0

    if not isinstance(segment_context, dict):
        return 0
    if three_code_gate(segment_context) != ThreeCodeGateConstants.REQUESTED:
        return 0
    registry = PropBuildRegistry.from_context_list(segment_context.get("locked_prop_builds"))
    changed = 0
    for shot in _iter_parsed_shots(parsed):
        code = str(shot.get("three_scene_code") or "")
        if not code.strip():
            continue
        rewritten = registry.rewrite(code)
        if rewritten != normalize_three_scene_code(code):
            shot["three_scene_code"] = rewritten
            changed += 1
    return changed


_BRACKET_NAME_RE = re.compile(r"【【(.+?)】】")


def _reinstate_prop_builds_from_checkpoints(
    task_id: int,
    parsed_data: Dict[str, Any],
) -> int:
    """P2-F 道具 makeProp 回收注入（scene_3d_world_binding_design.md §2.6）。
    发布链上「moveProp('prop_xxx') 引用但无 makeProp 定义」的道具，前端
    隐式创建回退 0.16m 青绿占位球（spatial_3d_preview.js moveProp 回退）。
    根因：合并裁镜把被裁镜里的 makeProp（含 build 外形）一起裁掉，落库
    链只剩 moveProp。发布时从各段 checkpoint 的 accepted parsed_result
    （ScriptSplitSegmentModel.get_parsed_result）重建 PropBuildRegistry
    ——数据源已真机核实（拆分任务 69）：段 checkpoint 保留全部 12 镜
    （含未落库镜），prop_002 旧帆布包的 build 可完整回收；prop_006 保安
    制服连被裁镜也未写出定义，按设计保持现状（占位球 + 既有隐式创建
    诊断）。

    注入位置：该道具**首次被 moveProp 引用的镜**里、该 moveProp 行之前
    （x/z/y 沿用 moveProp 参数，build 用 registry 锁定的外形；显示名用
    registry 登记名）。找不到 build 的道具不注入。必须在 to_thread 线程
    中执行（同步 DB）。返回注入镜数。
    """
    if not _spatial_enabled():
        return

    segments = ScriptSplitSegmentModel.get_completed(task_id)
    registry = PropBuildRegistry()
    for seg in segments or []:
        seg_parsed = seg.get_parsed_result() or {}
        if not isinstance(seg_parsed, dict):
            continue
        for shot in _iter_parsed_shots(seg_parsed):
            code = str(shot.get("three_scene_code") or "")
            if code.strip():
                registry.remember_code(code)
    build_by_key: Dict[str, Optional[str]] = {}
    name_by_key: Dict[str, str] = {}
    for key, name, build in registry.to_context_list():
        build_by_key[key] = build
        name_by_key[key] = name
    if not any(build_by_key.values()):
        return 0

    injected_shots = 0
    defined: set = set()
    all_shots = list(_iter_parsed_shots(parsed_data))
    # 段起点按全量镜序判定（含无代码镜——无代码镜是链边界），与读侧同口径：
    # 道具定义不跨场景继承，否则本场景首次 moveProp 引用的道具会因「别处已
    # 定义」而被跳过注入，退回占位球。
    all_starts = location_segment_starts(
        [_shot_location_key(shot) for shot in all_shots],
        [str(shot.get("three_scene_code") or "") for shot in all_shots],
    )
    for index, shot in enumerate(all_shots):
        code = normalize_three_scene_code(shot.get("three_scene_code"))
        if not code:
            continue
        if index < len(all_starts) and all_starts[index]:
            defined = set()
        for call in list_prop_calls(code):
            if call.kind == "make":
                defined.add(call.prop_id or call.name)
        parts: List[str] = []
        cursor = 0
        changed = False
        shot_diagnostics = shot.get("location_diagnostics")
        if not isinstance(shot_diagnostics, list):
            shot_diagnostics = []
        for call in list_prop_calls(code):
            if call.kind != "move":
                continue
            key = call.prop_id or call.name
            if key not in build_by_key:
                # 显示名反查（唯一才认，与 PropBuildRegistry._known_key 同口径）
                matches = [k for k, n in name_by_key.items() if n == key]
                key = matches[0] if len(matches) == 1 else None
            if not key or key in defined:
                continue
            build = build_by_key.get(key)
            if not build:
                # 找不到 build：保持现状（占位球 + 既有隐式创建诊断）
                continue
            fields = [f"id: {json.dumps(key, ensure_ascii=False)}", f"build: {build}"]
            if call.y_src:
                fields.append(f"y: {call.y_src}")
            inject = (
                f"makeProp({json.dumps(name_by_key.get(key) or key, ensure_ascii=False)}, "
                f"{call.x_src}, {call.z_src}, {{{', '.join(fields)}}})"
            )
            parts.append(code[cursor:call.start])
            parts.append(inject + "\n")
            cursor = call.start
            defined.add(key)
            changed = True
            shot_diagnostics.append({
                "code": "prop_build_reinstated",
                "severity": "info",
                "message": f"道具「{name_by_key.get(key) or key}」的 makeProp 定义"
                           f"（含外形 build）随被裁镜丢失，已从段检查点回收并注入本镜",
            })
        if changed:
            parts.append(code[cursor:])
            shot["three_scene_code"] = "".join(parts)
            if shot_diagnostics:
                shot["location_diagnostics"] = shot_diagnostics
            injected_shots += 1
    return injected_shots


def _in_frame_names_for_shot(shot: Dict[str, Any], characters: Dict[str, str]) -> List[str]:
    """必须入画角色名：characters_present(id→name) 优先，缺失时从描述
    文本的【【角色名】】标记兜底提取。

    真机缺口（2026-11-14 第2集 task 33）：LLM 对部分镜（尤其单人特写）
    不输出 characters_present → 守卫无「必须入画角色」fail-open 跳过 →
    「怼后脑」机位（焦点 1.66/FOV30）未被修复，诊断报「机位视野内无角色」。
    【【名】】标记本就是该镜出场角色的集合（生图提示词同源），作兜底。
    """
    names = [
        characters[str(character_id)]
        for character_id in (shot.get("characters_present") or [])
        if characters.get(str(character_id))
    ]
    if names:
        return names
    scene_text = " ".join(
        str(shot.get(key) or "")
        for key in ("opening_frame_description", "scene_detail", "scene_desc")
    )
    extracted: List[str] = []
    for m in _BRACKET_NAME_RE.finditer(scene_text):
        name = m.group(1).strip()
        if name and name not in extracted:
            extracted.append(name)
    return extracted


def _stage_blocks_by_location_name(segment_context: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    """segment_context['location_worlds']（P0-A 注入）→ {归一化场景名: 体块}。

    重拆场景（world 已存在）的体块来源：世界 = 唯一布景真源，守卫按
    段首镜 location 名对应。world_code 解析失败/为空 → 该场景无体块
    （fail-open）。
    """
    blocks_by_name: Dict[str, List[Dict[str, Any]]] = {}
    for entry in segment_context.get("location_worlds") or []:
        if not isinstance(entry, dict):
            continue
        name = normalize_entity_name(str(entry.get("name") or ""))
        world_code = entry.get("world_code")
        if not name or not world_code:
            continue
        blocks_by_name.setdefault(name, []).extend(parse_stage_blocks(world_code))
    return blocks_by_name


def _shot_location_key(shot: Dict[str, Any]) -> Optional[str]:
    """分镜的 location 段键（段起点判定用）：db_location_id → location_id →
    location_name，都缺返回 None（不切段，跟随前段）。

    统一转字符串，避免同一 location 在不同镜上以 int/str 两种形态出现而被
    误判成场景切换。
    """
    if not isinstance(shot, dict):
        return None
    for key in ("db_location_id", "location_id", "location_name"):
        raw = shot.get(key)
        if raw in (None, ""):
            continue
        return str(raw)
    return None


def _attach_stage_blocks_to_items(
    parsed: Dict[str, Any],
    segment_context: Dict[str, Any],
    shots: List[Dict[str, Any]],
    items: List[Dict[str, Any]],
) -> None:
    """逐镜解析体块并写进 item['stage_blocks']（actor_stage_collision_handoff
    .md C-3②，全部 fail-open：拿不到就传空，守卫按现状跳过体块判定）。

    来源优先级：
    1. segment_context['location_blocks']（发布终检传入，{location_id: [体块]}
       纯数据，分解后真实落库链——db_location_id 命中即用它）；
    2. 链上代码自带的 makeStage（首拆场景段首镜自带布景；startScene 重开
       场景时重置链累积）；
    3. segment_context['location_worlds']（重拆场景，P0-A 已注入，按镜
       location 名对应）。

    体块链累积按 location 段重置（location_segment_starts，与读侧同口径）：
    分解后段首镜不再带 startScene，只认 startScene 会把上一个场景的 makeStage
    带进下一个场景的体块判定。
    """
    blocks_by_name = _stage_blocks_by_location_name(segment_context)
    publish_blocks = segment_context.get("location_blocks") or {}
    location_names = {
        str(location.get("id")): normalize_entity_name(str(location.get("name") or ""))
        for location in (parsed.get("locations") or [])
        if isinstance(location, dict) and location.get("id")
    }
    pairs = list(zip(shots, items))
    starts = location_segment_starts(
        [_shot_location_key(shot) for shot, _item in pairs],
        [str(item.get("code") or "") for _shot, item in pairs],
    )
    chain_blocks: List[Dict[str, Any]] = []
    for index, (shot, item) in enumerate(pairs):
        code_text = str(item.get("code") or "")
        if index < len(starts) and starts[index]:
            chain_blocks = []
        shot_blocks = parse_stage_blocks(code_text)
        if shot_blocks:
            chain_blocks = chain_blocks + shot_blocks
        blocks: List[Dict[str, Any]] = []
        db_id = shot.get("db_location_id")
        if db_id is not None:
            try:
                db_key = int(db_id)
            except (TypeError, ValueError):
                db_key = None
            if db_key is not None and db_key in publish_blocks:
                blocks = list(publish_blocks[db_key])
        if not blocks:
            blocks = list(chain_blocks)
            loc_name = location_names.get(str(shot.get("location_id") or ""))
            if loc_name and loc_name in blocks_by_name:
                blocks = blocks + blocks_by_name[loc_name]
        item["stage_blocks"] = blocks


def _repair_three_scene_framing(parsed: Dict[str, Any], segment_context: Dict[str, Any]) -> int:
    """段内 three_scene_code 守卫链，就地修复并返回修复镜头数。
    顺序：站位碰撞修复 → 景别取景修复 → 结构化 orbit 机位重算。orbit 放最后，
    保证最终 actor 站位/facing 与最终 setCamera 一致；target/fov 仍由取景守卫
    与模型代码承载。链状态跨镜保持（重放语义与前端一致）；段首镜继承上游时用
    previous_three_scene_code 播种链状态（拿不到时该镜 fail-open 跳过。
    预览读取侧不再改写机位，只把取景诊断挂到响应上）。必须入画角色取
    characters_present（id→name 经 parsed['characters'] 映射），缺失时
    从描述【【角色名】】标记兜底（见 _in_frame_names_for_shot）。

    **按 location 段切片**（location_segment_starts，与读侧/转换/存量修复
    同口径）：段首清空链状态，previous_three_scene_code 只播种第一段。分解后
    分镜代码不再带 startScene，整链重放会把上一个场景的角色带进下一个场景
    （见函数内注释的真机事故）。
    """
    if not _spatial_enabled():
        return 0

    characters = {
        str(char.get("id")): str(char.get("name") or "")
        for char in (parsed.get("characters") or [])
        if isinstance(char, dict) and char.get("id")
    }
    items: List[Dict[str, Any]] = []
    shots: List[Dict[str, Any]] = []
    starts: List[bool] = []
    all_shots: List[Dict[str, Any]] = []
    all_codes: List[str] = []
    for group in (parsed.get("shot_groups") or []):
        if not isinstance(group, dict):
            continue
        for shot in (group.get("shots") or []):
            if not isinstance(shot, dict):
                continue
            all_shots.append(shot)
            all_codes.append(str(shot.get("three_scene_code") or ""))
    # 段起点按**全量镜序**判定（含无代码镜——无代码镜是链边界），再随
    # 「有代码」过滤同步收窄，保证与读侧 _build_location_segment_map 同口径。
    all_starts = location_segment_starts(
        [_shot_location_key(shot) for shot in all_shots],
        all_codes,
    )
    for shot, code, is_start in zip(all_shots, all_codes, all_starts):
        if not code.strip():
            continue
        in_frame_names = _in_frame_names_for_shot(shot, characters)
        items.append({
            "code": code,
            "shot_type": shot.get("shot_type"),
            "in_frame_names": in_frame_names,
            "shot_ref": str(shot.get("shot_id") or shot.get("shot_number") or ""),
            "orbit_anchor": get_camera_orbit_anchor(shot.get("spatial_layout")),
            "scene_text": " ".join(
                str(shot.get(key) or "")
                for key in ("opening_frame_description", "scene_detail", "scene_desc")
            ),
        })
        shots.append(shot)
        starts.append(is_start)
    if not items:
        return 0
    aspect = segment_context.get("three_code_aspect") or DEFAULT_FRAMING_ASPECT
    seed_code = segment_context.get("previous_three_scene_code")
    seed_codes = [seed_code] if seed_code else ()
    # C-3② 体块数据流（站立角色嵌家具守卫输入）：发布终检用
    # location_blocks（分解后真实落库链），段生成用链上 makeStage +
    # location_worlds；拿不到传空（fail-open，行为与既有版本一致）。
    _attach_stage_blocks_to_items(parsed, segment_context, shots, items)
    # 按 location 段切片跑守卫（与读侧 _split_preview_segments、转换
    # _repair_scene_three_framing、compute_storyboard_*_repairs 同口径）：
    # 场景级 3D 方案把 startScene 上提到 location 后，落库分镜代码不再有链
    # 清空点，整链重放会把上一个场景的角色留在链状态里——体块/人-人守卫随后
    # 按**本镜 location 的世界**判定「嵌家具/穿模」，把泄漏角色挪出来并往本镜
    # 插入 moveActor（2026-12-07 真机 world311 第2集分镜14：分镜13 天台的
    # 苏雨晴被写进分镜14 凌云大厦门口）。段首清空链状态，seed 只作用于第一段。
    segment_indexes: List[List[int]] = []
    for index, is_start in enumerate(starts):
        if is_start or not segment_indexes:
            segment_indexes.append([index])
        else:
            segment_indexes[-1].append(index)

    results: List[Dict[str, Any]] = [{} for _ in items]
    framing_results: List[Dict[str, Any]] = [{} for _ in items]
    orbit_results: List[Dict[str, Any]] = [{} for _ in items]
    for order, indexes in enumerate(segment_indexes):
        segment_items = [items[i] for i in indexes]
        segment_seed = seed_codes if order == 0 else ()
        segment_results = repair_code_sequence(
            segment_items,
            aspect=aspect,
            seed_codes=segment_seed,
        )
        # 景别取景守卫：碰撞守卫修完站位后，按景别 band 修机位（焦点高度对准
        # 区间中心、必要时后退）。c858f8e0 重构曾意外丢失本守卫，2026-11-14
        # 第2集真机审查发现「怼后脑」机位无人修复，恢复挂点（见 three_framing
        # .repair_framing_sequence）。in_frame_names 缺失时由
        # _in_frame_names_for_shot 从描述【【角色名】】兜底。
        segment_framing = repair_framing_sequence(
            [
                {**item, "code": result["code"]}
                for item, result in zip(segment_items, segment_results)
            ],
            aspect=aspect,
            seed_codes=segment_seed,
        )
        # 结构化 orbit 机位重算（最后执行）：以 framing 后最终 actor 站位/facing
        # 为准，重写 setCamera 的 eye；target/fov 与缺省距离/高度沿用 framing 结果。
        segment_orbit = apply_orbit_sequence(
            [
                {**item, "code": result["code"]}
                for item, result in zip(segment_items, segment_framing)
            ],
            seed_codes=segment_seed,
        )
        for local, global_index in enumerate(indexes):
            results[global_index] = segment_results[local]
            framing_results[global_index] = segment_framing[local]
            orbit_results[global_index] = segment_orbit[local]
    # 站位-槽位锚定（three_slot_anchor，2026-12-01 故事板8 分镜15/16 真机案）：
    # LLM 直出坐标无确定性锚点，触碰类指派（贴猫眼/按门把）会写飞；抓布景
    # 固定件（把门上猫眼写进手里）同属确定性可判违背。放在 orbit 之后，看到
    # 最终站位；按 location 分组、连续同世界的镜共用一条链（与前端重放同口径）。
    slot_anchor_results = _repair_slot_anchor_pass(
        shots, orbit_results, segment_context,
    )
    repaired = 0
    for shot, collision_result, framing_result, orbit_result, anchor_result in zip(
        shots, results, framing_results, orbit_results, slot_anchor_results,
    ):
        if anchor_result["changed"]:
            shot["three_scene_code"] = anchor_result["code"]
            repaired += 1
        elif orbit_result["changed"]:
            shot["three_scene_code"] = orbit_result["code"]
            repaired += 1
        elif framing_result["changed"]:
            shot["three_scene_code"] = framing_result["code"]
            repaired += 1
        elif collision_result["changed"]:
            shot["three_scene_code"] = collision_result["code"]
            repaired += 1
        for diagnostic in (
            list(collision_result["diagnostics"])
            + list(framing_result["diagnostics"])
            + list(orbit_result["diagnostics"])
            + list(anchor_result["diagnostics"])
        ):
            logger.info(
                "task 段 %s 镜 %s： %s",
                segment_context.get("segment_id"),
                diagnostic.get("shot_ref"),
                diagnostic.get("message"),
            )
    return repaired


def _repair_axis_crossing(
    task,
    parsed: Dict[str, Any],
    segment_context: Dict[str, Any],
) -> int:
    """相邻镜越轴（180° 轴线）判定 + 机位修复，返回修复镜头数。

    背景（真机 2026-12-08 world311 第1集分镜4→5）：既有守卫全是单镜内部
    检查，从不比较相邻两镜机位关系——分镜4 机位在「赵志高-王小胖」轴线一侧
    3.11m、分镜5 在另一侧 3.20m（绕焦点方位角相差 176.8°），观众看到的角色
    左右关系整体翻转。

    分层：判定口径（轴线选取、侧符号、豁免条件、诊断事实）在社区公共层
    ``services/storyboard_spatial/three_axis.py``；**修复策略**（机位镜像 +
    30° 规则推开 + 三重校验）是商业实现，在企业包
    ``enterprise/services/storyboard_spatial/three_axis_repair.py``，本层经
    Provider 委托调用；商业修复不可用时退化为只诊断不改机位。

    挂点唯一：发布整链终检，且必须在 ``_repair_three_scene_framing`` 之后
    ——碰撞/取景/orbit 守卫都会移动机位，越轴只能在最终机位上收敛。诊断写进
    ``shot['location_diagnostics']``（axis_crossing / axis_repaired /
    axis_jump_cut_risk），随 build_storyboard_scenes 落库，前端 3D 预览诊断
    面板直接可见。按 location 段切片，段首清空链状态，与读侧同口径。
    """
    if not _spatial_enabled():
        return 0

    characters = {
        str(char.get("id")): str(char.get("name") or "")
        for char in (parsed.get("characters") or [])
        if isinstance(char, dict) and char.get("id")
    }
    all_shots: List[Dict[str, Any]] = []
    all_codes: List[str] = []
    for group in (parsed.get("shot_groups") or []):
        if not isinstance(group, dict):
            continue
        for shot in (group.get("shots") or []):
            if not isinstance(shot, dict):
                continue
            all_shots.append(shot)
            all_codes.append(str(shot.get("three_scene_code") or ""))
    if not any(code.strip() for code in all_codes):
        return 0
    all_starts = location_segment_starts(
        [_shot_location_key(shot) for shot in all_shots],
        all_codes,
    )

    items: List[Dict[str, Any]] = []
    shots: List[Dict[str, Any]] = []
    starts: List[bool] = []
    for shot, code, is_start in zip(all_shots, all_codes, all_starts):
        if not code.strip():
            continue
        items.append({
            "code": code,
            "in_frame_names": _in_frame_names_for_shot(shot, characters),
            "shot_ref": str(shot.get("shot_id") or shot.get("shot_number") or ""),
        })
        shots.append(shot)
        starts.append(is_start)
    if not items:
        return 0

    _attach_stage_blocks_to_items(parsed, segment_context, shots, items)
    bounds_by_name: Dict[str, Optional[Dict[str, float]]] = {}
    for entry in segment_context.get("location_worlds") or []:
        if not isinstance(entry, dict):
            continue
        name = normalize_entity_name(str(entry.get("name") or ""))
        world_code = entry.get("world_code")
        if name and world_code:
            bounds_by_name.setdefault(name, world_bounds(world_code))
    location_names = {
        str(location.get("id")): normalize_entity_name(str(location.get("name") or ""))
        for location in (parsed.get("locations") or [])
        if isinstance(location, dict) and location.get("id")
    }

    segment_indexes: List[List[int]] = []
    for index, is_start in enumerate(starts):
        if is_start or not segment_indexes:
            segment_indexes.append([index])
        else:
            segment_indexes[-1].append(index)

    aspect = segment_context.get("three_code_aspect") or DEFAULT_FRAMING_ASPECT
    seed_code = segment_context.get("previous_three_scene_code")
    repaired = 0
    for order, indexes in enumerate(segment_indexes):
        segment_items = [items[i] for i in indexes]
        segment_seed = [seed_code] if (order == 0 and seed_code) else ()
        stage_blocks: List[Dict[str, Any]] = []
        for index in indexes:
            stage_blocks.extend(items[index].get("stage_blocks") or [])
        bounds: Optional[Dict[str, float]] = None
        for index in indexes:
            name = location_names.get(str(shots[index].get("location_id") or ""))
            if name and bounds_by_name.get(name):
                bounds = bounds_by_name[name]
                break
        results = repair_axis_sequence(
            segment_items,
            aspect=aspect,
            seed_codes=segment_seed,
            stage_blocks=stage_blocks,
            bounds=bounds,
        )
        if results is None:
            # 商业修复策略不可用（无商业包 / 老商业包无该入口 / 许可证不放行）：
            # 退化为「只诊断不改机位」——判定口径在社区公共层，越轴事实照常
            # 落库，用户在 3D 编辑器里自行调整。
            results = detect_axis_crossings(
                segment_items,
                aspect=aspect,
                seed_codes=segment_seed,
            )
        for local, global_index in enumerate(indexes):
            shot = shots[global_index]
            result = results[local]
            if result["changed"]:
                shot["three_scene_code"] = result["code"]
                repaired += 1
            diagnostics = shot.get("location_diagnostics")
            if not isinstance(diagnostics, list):
                diagnostics = []
            seen_messages = {
                str(entry.get("message") or "")
                for entry in diagnostics
                if isinstance(entry, dict)
            }
            appended = False
            for diagnostic in result["diagnostics"]:
                message = str(diagnostic.get("message") or "")
                logger.info(
                    "task %s 段 %s 镜 %s 越轴守卫： %s",
                    task.id,
                    segment_context.get("segment_id"),
                    diagnostic.get("shot_ref"),
                    message,
                )
                if message in seen_messages:
                    continue
                diagnostics.append({
                    "code": diagnostic.get("code"),
                    "severity": diagnostic.get("severity"),
                    "message": message,
                })
                appended = True
            if appended:
                shot["location_diagnostics"] = diagnostics
    if repaired:
        logger.info(
            "task %s 段 %s 越轴守卫修复 %d 镜机位",
            task.id, segment_context.get("segment_id"), repaired,
        )
    return repaired


def _repair_slot_anchor_pass(
    shots: List[Dict[str, Any]],
    code_results: List[Dict[str, Any]],
    segment_context: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """站位-槽位锚定 pass：按 location 世界分组跑 repair_slot_anchor_sequence。
    shots 与 code_results 等长对齐；code_results[i]['code'] 是本镜经碰撞/
    取景/orbit 守卫后的代码（锚定以它为输入，其 changed 与上游守卫叠加由
    调用方处理）。世界匹配：shot['location_name']（合并后回填）对
    segment_context['location_worlds'] 的 name；段生成期未回填时退化为
    「location_worlds 只有一个世界则全段用它」；拿不到世界的镜跳过（fail-open）。
    """
    if not _spatial_enabled():
        return

    default_result = [{"code": str(r.get("code") or ""), "changed": False, "diagnostics": []}
                      for r in code_results]
    worlds: List[Dict[str, Any]] = [
        w for w in (segment_context or {}).get("location_worlds") or []
        if isinstance(w, dict) and str(w.get("world_code") or "").strip()
    ]
    if not worlds:
        return default_result
    world_by_name = {str(w.get("name") or "").strip(): str(w.get("world_code") or "") for w in worlds}
    single_world = str(worlds[0].get("world_code") or "") if len(worlds) == 1 else ""
    spatial_world = (segment_context or {}).get("spatial_world")

    # 按「解析出的世界代码」分组（连续同世界的镜组成一条链）
    groups: List[Tuple[str, List[int]]] = []
    for index, shot in enumerate(shots):
        world_code = ""
        if isinstance(shot, dict):
            name = str(shot.get("location_name") or "").strip()
            world_code = world_by_name.get(name, "")
        if not world_code:
            world_code = single_world
        if groups and groups[-1][0] == world_code:
            groups[-1][1].append(index)
        else:
            groups.append((world_code, [index]))

    out = [dict(r) for r in default_result]
    for world_code, indexes in groups:
        if not world_code:
            continue
        items = [{
            "code": str(code_results[i].get("code") or ""),
            "spatial_layout": shots[i].get("spatial_layout"),
            "shot_ref": str(code_results[i].get("shot_ref") or ""),
        } for i in indexes]
        try:
            results = repair_slot_anchor_sequence(
                items, world_code=world_code,
                seed_codes=[world_code], spatial_world=spatial_world,
            )
        except Exception:
            logger.exception(
                "段 %s 站位-槽位锚定守卫异常（保留上游守卫结果）",
                (segment_context or {}).get("segment_id"),
            )
            continue
        for i, result in zip(indexes, results):
            if result.get("changed"):
                out[i] = {"code": result["code"], "changed": True,
                          "diagnostics": list(result.get("diagnostics") or [])}
            else:
                out[i]["diagnostics"] = list(result.get("diagnostics") or [])
    return out


async def _reconcile_desc_sides(
    parsed: Dict[str, Any],
    segment_context: Dict[str, Any],
    cfg: Dict[str, Any],
    task: ScriptSplitTask,
    step_deadline: Optional[float] = None,
) -> int:
    """段级「描述方位校对」：LLM 语义判断描述 vs 机位投影矛盾并改写。
    拆分 LLM 的画面描述方位词可能与 three_scene_code 机位投影左右相反
    （真机实锤：描述「画面左下前景」vs 投影「画面右侧」，生图 2/2 服从
    描述方位词）。检测与改写不做词表枚举——方位表述的语义判断交给拆分
    同款模型（一次段级调用），投影事实由确定性链重放给出；调用/解析失败
    fail-open 保留原描述，不阻断拆分。见 llm/desc_side_reconciler.py。

    校对两次应用层尝试共享总预算：取 DESC_RECONCILE_TOTAL_TIMEOUT_SECONDS
    与「单步剩余 − 落库/QC 预留 − 安全余量」的较小值；预算耗尽直接跳过
    （fail-open），把剩余时间留给落库与 QC。
    """
    if not _spatial_enabled():
        return
    if (
        SpatialPromptConstants.SPATIAL_3D_ASYNC_ENABLED
        and SpatialPromptConstants.SPATIAL_PROMPT_ENABLED
    ):
        # 异步 3D（D2）：拆分段内没有 three_scene_code 可对齐，描述方位校对
        # 无投影事实可依据——3D 镜的叙事净化由异步 3D 任务侧承担（见
        # services/spatial_3d_task_service.py）；非 3D 镜本就没有投影事实。
        return

    # desc_side_reconciler 已迁 enterprise 包，经门面 Provider 委托。

    budget = _desc_reconcile_budget_seconds(step_deadline)
    if budget <= 0:
        logger.warning(
            "task %s 单步剩余预算不足，跳过描述方位校对（fail-open 保留原描述）",
            getattr(task, "id", ""),
        )
        return 0
    return await reconcile_desc_sides(
        parsed,
        seed_chain_code=segment_context.get("previous_three_scene_code"),
        # three_code_aspect 缺失时必须传 None，不要 or DEFAULT_FRAMING_ASPECT
        # 兜底：出画判定与取景守卫方向相反——竖屏 0.5625 的 tan_h 最小，
        # 横屏（16:9）剧本落到竖屏缺省会把画面内实体误判成「画面外」，
        # 校对模型据此前删正确的描述。None 时校对只做相机后方判定（安全退化）。
        aspect=segment_context.get("three_code_aspect"),
        stage_blocks_by_location=_stage_blocks_by_location_name(segment_context) or None,
        model=cfg.get("model"),
        vendor_id=cfg.get("vendor_id"),
        model_id=cfg.get("model_id"),
        auth_token=task.auth_token,
        enable_thinking=bool(cfg.get("enable_thinking", False)),
        thinking_effort=cfg.get("thinking_effort", "medium"),
        total_budget_seconds=budget,
    )


def _append_desc_stage_conflict_diagnostics(
    task,
    parsed: Dict[str, Any],
    segment_context: Dict[str, Any],
) -> int:
    """描述-布景冲突确定性检测（2026-11-28 故事板19分镜1，纯函数）。
    校对器（desc_side_reconciler）是 LLM 改写、fail-open 可能失败；本检测
    用纯几何复核：描述点名了本镜机位按真实视锥看不到/只露一角的布景大件时，
    往 shot['location_diagnostics'] 追加 desc_stage_conflict 警告——前端 3D
    预览诊断列表直接显示，不阻断拆分、不改写任何字段。冲突仍在（校对失败
    或 LLM 没改干净）才报；改写成功后冲突消失，重复落库不会堆叠（按 message
    去重）。

    挂点两处：①_store_parsed_segment 开头（回看/直落两条路径共用）；②发布
    整链终检之后（真机 task 82：回看改写机位后校对时刻无冲突，发布终检又
    修 1 镜机位——终检后的最终机位与描述的一致性此前无人再查）。体块数据
    流复用 _attach_stage_blocks_to_items（location_blocks 发布口径 / 链上
    makeStage / location_worlds 段内口径同源）；缺画幅 fail-open 跳过。
    返回追加诊断的镜头数。
    """
    if not _spatial_enabled():
        return

    if not segment_context.get("three_code_aspect"):
        return 0
    shots = [
        shot
        for shot in _iter_parsed_shots(parsed)
        if str(shot.get("three_scene_code") or "").strip()
    ]
    if not shots:
        return 0
    items = [{"code": str(shot.get("three_scene_code") or "")} for shot in shots]
    _attach_stage_blocks_to_items(parsed, segment_context, shots, items)
    aspect = segment_context["three_code_aspect"]
    touched = 0
    for shot, item in zip(shots, items):
        code = str(item.get("code") or "")
        desc = "\n".join(
            str(shot.get(key) or "")
            for key in ("opening_frame_description", "scene_detail", "scene_desc")
        ).strip()
        blocks = item.get("stage_blocks")
        if not code.strip() or not desc or not blocks:
            continue
        try:
            camera = parse_three_code(code)["camera"]
        except Exception:
            camera = None
        if not camera:
            continue
        vis_list = stage_block_visibility(camera, blocks, aspect)
        conflicts = desc_stage_conflicts(desc, vis_list)
        if not conflicts:
            continue
        diagnostics = shot.get("location_diagnostics")
        if not isinstance(diagnostics, list):
            diagnostics = []
        seen_messages = {
            str(entry.get("message") or "")
            for entry in diagnostics
            if isinstance(entry, dict)
        }
        appended = False
        for conflict in conflicts:
            message = (
                f"画面描述写「{conflict['clause']}」，但按本镜 3D 机位与画幅，"
                f"{conflict['fact']}"
            )
            if message in seen_messages:
                continue
            diagnostics.append({
                "code": "desc_stage_conflict",
                "severity": "warning",
                "message": message,
            })
            appended = True
        if appended:
            shot["location_diagnostics"] = diagnostics
            touched += 1
    if touched:
        logger.info(
            "task %s 段 %s 描述-布景冲突诊断 %d 镜（desc_stage_conflict）",
            task.id, segment_context.get("segment_id"), touched,
        )
    return touched


def _append_desc_facing_back_diagnostics(
    task,
    parsed: Dict[str, Any],
    segment_context: Dict[str, Any],
) -> int:
    """正反面矛盾确定性检测（2026-11-28 故事板24 分镜2/3/5/7，纯函数）。
    拆分 LLM 在 camera_anchor 声明「机位在角色正前方」，three_scene_code 却
    把机位写进角色背后（facing 与 setCamera 环位不自洽；全库统计声明「正前
    方」落地背位约五成，调查数据 temp/_invest_facing/）——描述照写脸/表情，
    成图跟描述画出正脸，与 3D 相反，审查 fail。3D 回看（LLM 补丁，fail-open
    可能不修）之后本检测在最终代码上复核：描述以【【】】点名且写了脸/表情词
    的在画角色，机位环位仍在其背后（|角| > RING_BACK_DEG）时往
    shot['location_diagnostics'] 追加 desc_facing_back_conflict 警告——前端
    3D 预览诊断列表直接显示，不阻断拆分、不改写任何字段；重复落库按
    message 去重。挂点与 _append_desc_stage_conflict_diagnostics 相同两处。
    链状态跨镜保持（与校对器同口径：段首镜继承上游时用
    previous_three_scene_code 播种）。返回追加诊断的镜头数。
    """
    if not _spatial_enabled():
        return

    if not segment_context.get("three_code_aspect"):
        return 0
    all_shots = list(_iter_parsed_shots(parsed))
    # 段起点按全量镜序判定（含无代码镜——无代码镜是链边界），与读侧同口径。
    all_starts = location_segment_starts(
        [_shot_location_key(shot) for shot in all_shots],
        [str(shot.get("three_scene_code") or "") for shot in all_shots],
    )
    if not any(str(shot.get("three_scene_code") or "").strip() for shot in all_shots):
        return 0
    aspect = segment_context["three_code_aspect"]
    seed = str(segment_context.get("previous_three_scene_code") or "").strip()
    chain = [seed] if seed else []
    touched = 0
    for index, shot in enumerate(all_shots):
        code = str(shot.get("three_scene_code") or "")
        desc = "\n".join(
            str(shot.get(key) or "")
            for key in ("opening_frame_description", "scene_detail", "scene_desc")
        ).strip()
        # 段边界不可跨越：换场景即断链（分解后段首镜不再带 startScene，只靠
        # startScene 清空会把上一个场景的角色带进本段，产生假「正反面矛盾」）。
        # 首段保留 previous_three_scene_code 播种，其后各段从空链起。
        if index > 0 and index < len(all_starts) and all_starts[index]:
            chain = []
        chain.append(code)
        if not code.strip() or not desc:
            continue
        try:
            camera = parse_three_code(code)["camera"]
        except Exception:
            camera = None
        if not camera:
            continue
        codes = [c for c in chain if normalize_three_scene_code(c)]
        actors = replay_actor_chain(codes)
        facings = replay_actor_facings(codes)
        tan_h = tan_h_from(camera.get("fov"), aspect)
        conflicts = desc_facing_back_conflicts(desc, camera, actors, facings, tan_h=tan_h)
        if not conflicts:
            continue
        diagnostics = shot.get("location_diagnostics")
        if not isinstance(diagnostics, list):
            diagnostics = []
        seen_messages = {
            str(entry.get("message") or "")
            for entry in diagnostics
            if isinstance(entry, dict)
        }
        appended = False
        for conflict in conflicts:
            message = (
                f"画面描述写「{conflict['name']}」的脸/表情，但本镜机位在其背后约"
                f"{abs(conflict['ring_degrees']):.0f}°（只能拍到后脑）——成图会跟描述"
                "画出正脸，与 3D 空间相反；机位应绕到该角色脸前，或按叙事让该角色转身"
            )
            if message in seen_messages:
                continue
            diagnostics.append({
                "code": "desc_facing_back_conflict",
                "severity": "warning",
                "message": message,
            })
            appended = True
        if appended:
            shot["location_diagnostics"] = diagnostics
            touched += 1
    if touched:
        logger.info(
            "task %s 段 %s 正反面矛盾诊断 %d 镜（desc_facing_back_conflict）",
            task.id, segment_context.get("segment_id"), touched,
        )
    return touched


def _append_actor_not_on_chain_diagnostics(
    parsed: Dict[str, Any],
    location_worlds: Optional[Sequence[Dict[str, Any]]] = None,
) -> int:
    """发布期兜底：本镜提示词提到、但本场景段 3D 链上没有的角色 → warning。

    段级定向补写（_run_three_actor_fill）已在回看前给过模型一次改正机会，
    这里对最终落库链做确定性复核：补写 fail-open、模型判错、或补写之后又被
    守卫/回看改丢的角色，在此可见。纯字符串、零 LLM、只出 warning 不改代码。
    """
    if not _spatial_enabled():
        return 0
    touched = append_missing_actor_diagnostics(
        parsed,
        [_shot_location_key(shot) for shot in _iter_parsed_shots(parsed)],
        location_worlds,
    )
    if touched:
        logger.info("角色缺失诊断 %d 镜（three_code_actor_not_on_chain）", touched)
    return touched


def _append_segment_chain_integrity_diagnostics(
    parsed: Dict[str, Any],
    location_worlds: Optional[Sequence[Dict[str, Any]]] = None,
) -> int:
    """段内链完整性确定性检测（纯字符串，只出 warning，不改代码）。

    段边界不可跨越（location_3d_space_design.md §2.3）：本镜 moveActor 引用的
    角色必须在本 location 段的链上被 makeActor 创建过；moveProp 同理（布景
    世界里的道具也算已创建，见下）。命中说明 LLM 写了跨段增量，或某个写路径
    跨段注入了增量——预览会隐式创建人偶/占位球，3D 空间与画面提示词不一致
    （2026-12-07 真机 world311 第2集分镜14：画面提示词只有李卫国，3D 空间
    多出苏雨晴）。

    道具侧先播种本段 location 布景世界里的 makeProp（不带 hold 的道具会被
    上提到世界，段内后续镜合法 moveProp）；拿不到世界的段跳过道具判定
    （fail-open，不误报）。角色侧不看世界——世界带 makeActor 属契约违约，
    audit_world_code 已有告警。

    诊断写进 shot['location_diagnostics']（前端 3D 预览诊断列表直接显示），
    按 message 去重，重复落库不堆叠。挂点：发布终检与道具注入之后（所有写
    路径落地后的最终代码）。返回追加诊断的镜头数。
    """
    if not _spatial_enabled():
        return 0
    all_shots = list(_iter_parsed_shots(parsed))
    if not all_shots:
        return 0
    starts = location_segment_starts(
        [_shot_location_key(shot) for shot in all_shots],
        [str(shot.get("three_scene_code") or "") for shot in all_shots],
    )
    world_by_name = {
        str(world.get("name") or "").strip(): str(world.get("world_code") or "")
        for world in (location_worlds or [])
        if isinstance(world, dict) and str(world.get("world_code") or "").strip()
    }
    single_world = (
        str((location_worlds or [{}])[0].get("world_code") or "")
        if len(world_by_name) == 1 else ""
    )
    actors: set = set()
    props: set = set()
    props_known = False
    touched = 0
    for index, shot in enumerate(all_shots):
        code = normalize_three_scene_code(shot.get("three_scene_code"))
        if index < len(starts) and starts[index]:
            actors = set()
            props = set()
            world_code = world_by_name.get(str(shot.get("location_name") or "").strip(), "")
            if not world_code:
                world_code = single_world
            props_known = bool(world_code)
            if props_known:
                for call in list_prop_calls(world_code):
                    if call.kind == "make":
                        props |= _prop_call_keys(call)
        if not code:
            continue
        issues: List[str] = []
        for call in list_actor_calls(code):
            name = normalize_entity_name(call["name"])
            if not name:
                continue
            if call["api"] == "makeActor":
                actors.add(name)
            elif name not in actors:
                issues.append(f"角色「{call['name']}」")
        if props_known:
            for call in list_prop_calls(code):
                keys = _prop_call_keys(call)
                if call.kind == "make":
                    props |= keys
                elif keys and not (keys & props):
                    issues.append(f"道具「{call.prop_id or call.name}」")
        if not issues:
            continue
        diagnostics = shot.get("location_diagnostics")
        if not isinstance(diagnostics, list):
            diagnostics = []
        seen_messages = {
            str(entry.get("message") or "")
            for entry in diagnostics
            if isinstance(entry, dict)
        }
        appended = False
        for issue in issues:
            message = (
                f"本镜{issue}在本场景段内没有创建过（段边界不可跨越）——"
                "预览会隐式创建它，3D 空间与画面提示词可能不一致；"
                "请在本段用 makeActor/makeProp 创建，或删除该增量行"
            )
            if message in seen_messages:
                continue
            seen_messages.add(message)
            diagnostics.append({
                "code": "three_code_entity_not_in_segment",
                "severity": "warning",
                "message": message,
            })
            appended = True
        if appended:
            shot["location_diagnostics"] = diagnostics
            touched += 1
    if touched:
        logger.info(
            "段内链完整性诊断 %d 镜（three_code_entity_not_in_segment）", touched,
        )
    return touched


def _prop_call_keys(call: Any) -> set:
    """道具调用的身份键集合（id 与显示名都算，归一化后比较）。"""
    keys = set()
    for raw in (getattr(call, "prop_id", None), getattr(call, "name", None)):
        normalized = normalize_entity_name(raw)
        if normalized:
            keys.add(normalized)
    return keys


async def _reconcile_desc_sides_logged(task, seg, parsed, segment_context, cfg,
                                       step_deadline: Optional[float] = None) -> None:
    """描述方位校对（fail-open 包裹 + 计数日志）。

    两处挂点共用：不进 3D 回看的段在落库前直接校对；进入回看的段等回看
    补丁落地后再校对（回看可能动机位/站位，先校对会被补丁作废）。
    """
    try:
        desc_fixed = await _reconcile_desc_sides(
            parsed, segment_context, cfg, task, step_deadline=step_deadline,
        )
        if desc_fixed:
            logger.info(
                "task %s 段 %s 描述方位校对改写 %d 镜",
                task.id, seg.segment_id, desc_fixed,
            )
    except Exception:
        logger.exception(
            "task %s 段 %s 描述方位校对异常，保留原描述",
            task.id, seg.segment_id,
        )


def _strip_three_scene_code(parsed: Dict[str, Any]) -> int:
    """剥离分镜中的 three.js 空间代码（three_scene_code / three_scene_seq_start）。

    「生成 3D 导演台」关闭时的兜底：即使 LLM 偶发产出相关字段也不落库，
    保证故事板 / 视频工作流两侧均不出现 3D 导演台数据。
    """
    stripped = 0
    for group in (parsed.get("shot_groups") or []):
        if not isinstance(group, dict):
            continue
        for shot in (group.get("shots") or []):
            if not isinstance(shot, dict):
                continue
            if shot.pop("three_scene_code", None) is not None:
                stripped += 1
            shot.pop("three_scene_seq_start", None)
    return stripped


def _build_segment_context(
    task: ScriptSplitTask,
    seg,
    registry: AcceptedRegistry,
    location_worlds: Optional[List[Dict[str, Any]]] = None,
    env_glbs: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """构建传给 parse_script_to_shots 的 segment_context。"""
    cfg = task.get_request_config() or {}
    # 「生成 3D 导演台」开关在本函数内只判一次并固化到 plan，后续阶段读固化值。
    director_stage = _freeze_director_stage(task, cfg)
    # 上一段尾部镜头摘要
    tail = []
    previous_three_code = ""
    previous_location_key = ""
    prev_segs = ScriptSplitSegmentModel.get_completed(task.id)
    if prev_segs:
        last = prev_segs[-1]
        last_parsed = last.get_parsed_result() or {}
        groups = last_parsed.get("shot_groups", []) or []
        shots = [s for g in groups for s in (g.get("shots", []) or [])]
        tail = shots[-ScriptSplitConstants.HISTORY_TAIL_SHOTS:] if shots else []
        # 上一镜 three.js 空间代码：本段首镜基于它增量调整（效果模式代码链）。
        # 「生成 3D 导演台」关闭时不注入，避免链上残留代码诱导 LLM 继续产出。
        if shots and director_stage:
            previous_three_code = str(shots[-1].get("three_scene_code") or "").strip()
            # 上一段尾镜的 location 段键（_shot_location_key 同口径）：段级
            # 代码链审计据此判定本段首镜是「与上一镜同场景连续」（继承链，
            # 允许增量）还是「场景切换首镜」（必须 startScene/loadEnv 自建），
            # 与读侧 location 变更切段同口径（2026-12-17 故事板3 分镜3 防复发）。
            previous_location_key = str(_shot_location_key(shots[-1]) or "")

    locked_props = None
    if prev_segs and director_stage:
        locked_props = PropBuildRegistry()
        for prev in prev_segs:
            prev_parsed = prev.get_parsed_result() or {}
            if not isinstance(prev_parsed, dict):
                continue
            for shot in _iter_parsed_shots(prev_parsed):
                code = str(shot.get("three_scene_code") or "").strip()
                if code:
                    locked_props.remember_code(code)

    context = {
        "task_id": task.id,
        "segment_id": seg.segment_id,
        "segment_index": seg.segment_index,
        "total_segments": task.total_segment_count,
        "accepted_registry": registry.to_context(),
        "previous_tail_summary": tail,
        "continuity_state": task.get_continuity_state(),
        "id_reservations": registry.id_reservations(),
        "source_block_ids": seg.get_block_ids(),
    }
    if previous_three_code:
        context["previous_three_scene_code"] = previous_three_code
    if previous_location_key:
        context["previous_location_key"] = previous_location_key
    if location_worlds:
        # P0-A 生成侧世界绑定（scene_3d_world_binding_design.md §2.1）：
        # 重拆场景（world 已存在）时注入权威布景世界，LLM 以世界为唯一
        # 布景真源、禁止重摆布景；空表（首拆/导演台关闭）时零开销不注入。
        context["location_worlds"] = location_worlds
    if env_glbs:
        # 现成 3D 环境（GLB）清单（spatial_3d_preview_design.md §29）：
        # glb_url 绑定的场景注入，LLM 对这些场景首镜写 loadEnv 替代
        # makeStage 布景；空表（无绑定/导演台关闭）时零开销不注入。
        context["env_glbs"] = env_glbs
    if locked_props is not None and locked_props.entries():
        context["locked_prop_builds"] = locked_props.to_context_list()
        context["locked_prop_entries"] = locked_props.entries()
    # 景别取景守卫的画幅（宽高比）：故事板发布链路注入 workflow_ratio
    # （generate-from-script），直连拆分拿不到时按竖屏保守缺省（最窄水平
    # 视场，按它修复任何画幅都不会裁切），见 three_framing.DEFAULT_FRAMING_ASPECT。
    workflow_ratio = str(cfg.get("workflow_ratio") or "").strip()
    if workflow_ratio:
        context["three_code_aspect"] = aspect_from_ratio(workflow_ratio)
        # 画幅原文给拆分提示词用（竖屏同框硬约束的文案标签，见
        # llm/script_parser._build_incremental_spatial_prompt 与
        # three_framing.portrait_coframe_hint）；守卫只读上面的宽高比。
        context["workflow_ratio"] = workflow_ratio
    if not director_stage:
        # 「生成 3D 导演台」关闭：段上下文显式置 False，效果模式据此跳过
        # three.js 空间代码的 prompt 要求与物化校验（见 llm/script_parser.py
        # 与企业版 spatial_materializer）；spatial_layout 一致性约束不受影响。
        context["enable_three_scene_code"] = False
    return context


async def _run_enabled_segment_qc(
    parsed: Dict[str, Any],
    registry: AcceptedRegistry,
    segment: Any,
    config: Dict[str, Any],
    task: ScriptSplitTask,
    qc_round: int = 1,
    step_deadline: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """运行开启状态下的两套段级质检并汇总错误，不做短路。

    QC 只使用单步剩余时间（扣安全余量），不再独享整个看门狗预算。
    """
    _local_ok, local_errors = _validate_segment(parsed, registry)
    errors = list(local_errors or [])
    qc_log_context = create_qc_log_context(
        task_id=task.id,
        segment_id=segment.segment_id,
        segment_index=segment.segment_index,
        qc_round=qc_round,
    )
    try:
        report = await asyncio.wait_for(
            run_script_split_qc(
                parsed_data=parsed,
                script_content=segment.source_content or "",
                dialogue_language=config.get("dialogue_language") or "",
                prompt_language=config.get("prompt_language") or "",
                max_group_duration=config.get("max_group_duration", 15),
                use_llm=False,
                model=config.get("model"),
                vendor_id=config.get("vendor_id"),
                model_id=config.get("model_id"),
                auth_token=task.auth_token,
                enable_thinking=config.get("enable_thinking", False),
                thinking_effort=config.get("thinking_effort", "medium"),
                known_characters=registry.to_context().get("characters", []),
                log_context=qc_log_context,
            ),
            timeout=_qc_timeout_seconds(step_deadline),
        )
        if not report.passed:
            for issue in report.issues:
                if hasattr(issue, "to_dict"):
                    errors.append(issue.to_dict())
                elif isinstance(issue, dict):
                    errors.append(dict(issue))
    except Exception as exc:
        errors.append({
            "code": "qc_agent_failed",
            "severity": "error",
            "message": str(exc) or "质检智能体执行失败",
        })
    return errors


def _validate_segment(parsed: Dict[str, Any], registry: AcceptedRegistry) -> Tuple[bool, List[Dict[str, Any]]]:
    """单段综合校验：实体 ID 策略 + 空间引用完整性。

    假定调用方已对 parsed 执行 rewrite_segment_entity_ids（engine 在校验前统一调用）。
    """
    ok1, errs1 = validate_segment_entities(parsed, registry)
    ok2, errs2 = validate_segment_spatial_references(parsed, registry)
    return (ok1 and ok2), (errs1 + errs2)


def _commit_segment_entities(parsed: Dict[str, Any], registry: AcceptedRegistry) -> None:
    """段通过后把新实体 commit 到 registry。"""
    for c in parsed.get("characters", []) or []:
        if isinstance(c, dict) and c.get("id") and c["id"] not in registry.characters:
            registry.commit_entity("character", c["id"], c)
    for l in parsed.get("locations", []) or []:
        if isinstance(l, dict) and l.get("id") and l["id"] not in registry.locations:
            registry.commit_entity("location", l["id"], l)
    for p in parsed.get("props", []) or []:
        if isinstance(p, dict) and p.get("id") and p["id"] not in registry.props:
            registry.commit_entity("prop", p["id"], p)
    registry.commit_spatial_world(parsed.get("spatial_world", {}) or {})


def _extract_continuity_out(parsed: Dict[str, Any]) -> Dict[str, Any]:
    """从段结果提取结束时的空间连续性状态。"""
    groups = parsed.get("shot_groups", []) or []
    shots = [s for g in groups for s in (g.get("shots", []) or [])]
    if not shots:
        return {}
    last = shots[-1]
    sl = last.get("spatial_layout", {}) or {}
    return {
        "last_shot_id": last.get("shot_id"),
        "last_location_id": last.get("location_id"),
        "last_characters_present": last.get("characters_present", []),
        "last_spatial_layout": sl,
    }


def _build_qc_feedback(errors: List[Dict[str, Any]], seg) -> Dict[str, Any]:
    """把段级错误列表构造成 qc_feedback（复用 script_parser 的 qc_retry_block 通道）。"""
    issues = []
    for e in errors:
        issues.append({
            "severity": e.get("severity", "error"),
            "code": e.get("code", "unknown"),
            "shot_ref": e.get("shot_ref", ""),
            "field": e.get("field") or e.get("path", ""),
            "message": e.get("message", str(e)),
        })
    return {
        "summary": f"段 {seg.segment_index}（segment_id={seg.segment_id}）"
                   f"校验未通过，请修复后重新输出**当前段完整**的 shot_groups JSON：",
        "issues": issues,
    }


def _format_plan_errors(errors: List[Dict[str, Any]]) -> str:
    lines = ["上一版分段计划校验失败，请修正："]
    for e in errors:
        lines.append(f"- [{e.get('code')}] {e.get('message')}")
    joined = " ".join(str(e.get("message") or e.get("code") or "") for e in errors)
    if (
        "planned_space_unit_location_unbound" in joined
        or ("space_unit" in joined and "关联" in joined)
    ):
        lines.append(
            "- [hint] 每个 space_unit 的 name/location_key 必须对应 entities.locations 已有项；"
            "不要写 locations 未登记的 suite 等中间层。"
        )
    return "\n".join(lines)


def _is_cancelled(task_id: int) -> bool:
    return ScriptSplitTaskModel.is_cancel_requested(task_id)


def _is_auth_error(msg: str) -> bool:
    """判断是否鉴权类错误。"""
    m = msg.lower()
    return any(k in m for k in ("401", "unauthorized", "invalid_api_key",
                                 "auth", "token", "鉴权", "permission_denied"))


__all__ = [
    "EngineError",
    "TaskPaused",
    "CancelledByUser",
    "WaitingAuth",
    "step_plan",
    "step_generate_segment",
    "step_merge",
    "step_publish",
]
