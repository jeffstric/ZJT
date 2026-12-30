"""Storyboard spatial facade.

Community edition exposes legacy-compatible helpers only. The commercial
edition registers the full spatial engine implementation through
``services.storyboard_spatial.provider`` (the concrete
``EnterpriseStoryboardSpatialProvider`` now lives in-repo at
``services.storyboard_spatial.commercial_provider`` and is injected at
enterprise bootstrap — Web / scheduler / split worker / sync task subprocess).

公共契约分三层：

1. 空间上下文四函数按 Provider 分发（无 Provider 走社区 legacy 行为）。
2. three.js 代码契约（parse/normalize/compose/audit）与存量 spatial_layout
   → 预览场景转换为纯字符串/确定性几何，社区实现是唯一真源，不进分发。
3. 商业修复/构图/回看/校对函数（模块末尾 ``_delegate_*`` 群）一律经
   ``require_spatial_provider()`` 调用商业实现，社区版抛
   ``StoryboardEnterpriseFeatureRequired``；调用方须先以
   ``get_spatial_provider()`` 判断能力再触发相应工作流。
"""

from .exceptions import StoryboardEnterpriseFeatureRequired
from .provider import (
    get_spatial_provider,
    is_available,
    register_provider,
    require_spatial_provider,
    reset_provider,
)

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


def _impl():
    provider = get_spatial_provider()
    if provider is not None:
        return provider

    from . import community

    return community


def build_spatial_prompt_context(spatial_layout, spatial_world=None):
    return _impl().build_spatial_prompt_context(spatial_layout, spatial_world)


def build_spatial_world_index(parsed_or_prompt):
    return _impl().build_spatial_world_index(parsed_or_prompt)


def derive_screen_projection(entity, camera_pose, world_index):
    return _impl().derive_screen_projection(entity, camera_pose, world_index)


def repair_spatial_layout_continuity(parsed_data):
    return _impl().repair_spatial_layout_continuity(parsed_data)


# three.js 代码契约（LLM 直出 three.js 空间方案）为纯字符串处理，
# 社区版/企业版行为一致，不进 edition 分发。
from .three_code import (  # noqa: E402
    audit_three_scene_code,
    audit_three_scene_codes_for_shots,
    build_three_code_preview,
    compose_chain,
    ensure_glb_load_env,
    refresh_load_env_urls,
    extract_anchor_cameras,
    extract_last_set_camera,
    is_sequence_start_code,
    normalize_three_scene_code,
)

# 存量 spatial_layout → three_scene 场景 JSON 转换为纯确定性几何计算，
# 社区版/企业版行为一致，不进 edition 分发（社区实现为唯一真源；2026-11-30
# 修复：此前经 facade 分发到企业包，老投递包缺 three_scene 模块导致
# spatial-previews 接口 AttributeError 500）。
from .three_scene import (  # noqa: E402
    audit_spatial_layout,
    build_three_scene,
)

# 取景解析/格式归一公共层（社区版/企业版通用，不进 edition 分发）。
# 修复策略属商业实现（three_framing_repair，同包内），经下方委托函数提供。
from .three_framing import (  # noqa: E402
    DEFAULT_FRAMING_ASPECT,
    aspect_from_ratio,
    extract_shot_type,
    framing_band,
    match_actor_names,
    parse_three_code,
    rewrite_set_camera,
    ring_degrees,
    update_actor_facings,
)

# 提示词提到的角色 vs 3D 链上人偶（确定性检测/验收/检查点标记，社区版与企业版
# 通用，不进 edition 分发；系统提示词与摘要属商业资产，经下方委托提供）。
from .three_actor_presence import (  # noqa: E402
    ACTOR_FILL_DONE_CODE,
    DIAG_ACTOR_FILL_ABSENT,
    DIAG_ACTOR_FILL_ADDED,
    DIAG_ACTOR_FILL_FAILED,
    DIAG_ACTOR_NOT_ON_CHAIN,
    append_actor_fill_failed_diagnostics,
    append_missing_actor_diagnostics,
    apply_actor_fill_response,
    detect_missing_actors,
    is_actor_fill_done,
    mark_actor_fill_done,
)

# 相邻镜越轴（180° 轴线）**公共测量/判定层**（不进 edition 分发）：
# 轴线选取、相机相对轴线的侧、豁免条件、诊断事实。修复策略属商业实现
# （three_axis_repair，同包内），社区经 repair_axis_sequence 委托调用。
from .three_axis import (  # noqa: E402
    actor_in_frame,
    axis_crossing_message,
    azimuth_deg,
    azimuth_gap_deg,
    detect_axis_crossing,
    detect_axis_crossings,
    in_frame_names_for_state,
    replay_chain_state,
    resolve_axis,
)


def repair_axis_sequence(*args: Any, **kwargs: Any):
    """相邻镜越轴的**商业修复策略**（three_axis_repair）。

    与其他商业委托不同，这里**不抛 enterprise_only**：社区无商业包、老商业包
    未提供该入口、或商业许可证不可用时一律返回 None，调用方据此退化为
    「只落 axis_crossing 诊断、不改机位」。越轴判定与诊断在社区公共层
    （detect_axis_crossings），读侧预览与拆分终检都靠它出诊断。
    """
    provider = get_spatial_provider()
    if provider is None:
        return None
    try:
        impl = getattr(provider, "repair_axis_sequence", None)
    except Exception:
        logger.warning("越轴修复策略入口不可用（回退为只诊断）", exc_info=True)
        return None
    if impl is None:
        return None
    try:
        return impl(*args, **kwargs)
    except Exception:
        logger.warning("越轴修复策略调用失败（回退为只诊断）", exc_info=True)
        return None


# ---------------------------------------------------------------------------
# 商业入口委托（修复/构图/回看/校对的商业实现，见本包内 three_framing_repair /
# three_collision / three_composition / three_space_review 等模块）。
# 每个委托与商业侧协议方法同名；社区版（未注册 Provider）调用即抛
# enterprise_only，调用方在编排层用 get_spatial_provider() 预判能力。
# ---------------------------------------------------------------------------


def _delegate(name):
    def _call(*args, **kwargs):
        provider = require_spatial_provider()
        return getattr(provider, name)(*args, **kwargs)

    _call.__name__ = name
    _call.__qualname__ = name
    return _call


# --- 取景/站位修复（three_framing_repair / three_collision / three_slot_anchor） ---
repair_code_sequence = _delegate("repair_code_sequence")
repair_framing_sequence = _delegate("repair_framing_sequence")
repair_camera_framing = _delegate("repair_camera_framing")
ensure_camera_clear_of_stage = _delegate("ensure_camera_clear_of_stage")
visible_actor_count = _delegate("visible_actor_count")
covered_actor_count = _delegate("covered_actor_count")
retreat_limit_dist = _delegate("retreat_limit_dist")
portrait_coframe_facts = _delegate("portrait_coframe_facts")
portrait_coframe_hint = _delegate("portrait_coframe_hint")
repair_slot_anchor_sequence = _delegate("repair_slot_anchor_sequence")
verify_slot_anchor_conflicts = _delegate("verify_slot_anchor_conflicts")
# 槽位锚定复验用的链状态 helper（商业实现内部私有符号的公开协议名）。
empty_slot_anchor_chain_state = _delegate("empty_slot_anchor_chain_state")
replay_slot_anchor_positions = _delegate("replay_slot_anchor_positions")

# --- 轨道/相机结构（three_orbit） ---
apply_orbit_sequence = _delegate("apply_orbit_sequence")
get_camera_orbit_anchor = _delegate("get_camera_orbit_anchor")
validate_camera_orbit_structure = _delegate("validate_camera_orbit_structure")
parse_orbit_degrees = _delegate("parse_orbit_degrees")
camera_from_orbit = _delegate("camera_from_orbit")

# --- 构图指令与舞台事实（three_composition） ---
build_directive_for_scene = _delegate("build_directive_for_scene")
build_composition_directive = _delegate("build_composition_directive")
desc_stage_conflicts = _delegate("desc_stage_conflicts")
desc_facing_back_conflicts = _delegate("desc_facing_back_conflicts")
replay_actor_chain = _delegate("replay_actor_chain")
replay_actor_facings = _delegate("replay_actor_facings")
replay_prop_chain = _delegate("replay_prop_chain")
stage_block_visibility = _delegate("stage_block_visibility")
stage_visibility_fact_lines = _delegate("stage_visibility_fact_lines")
directive_offscreen_names = _delegate("directive_offscreen_names")
mentioned_frame_conflicts = _delegate("mentioned_frame_conflicts")
tan_h_from = _delegate("tan_h_from")
screen_side = _delegate("screen_side")

# --- 拆分回看（three_space_review） ---
# 回看流程常量（PENDING 标记/系统提示词）属商业提示词资产，经 Provider
# 属性读取：space_review_constant("SPACE_REVIEW_PENDING_CODE")。
def space_review_constant(name):
    return getattr(require_spatial_provider(), name)


# --- 角色定向补写（three_actor_fill；提示词资产，检测/验收在社区层） ---
# 老商业包没有该入口时 getattr 抛 AttributeError（不是 enterprise_only），
# 调用方须先判能力（get_spatial_provider() + getattr(..., None)）再触发。
build_actor_fill_digest = _delegate("build_actor_fill_digest")


def actor_fill_constant(name):
    return getattr(require_spatial_provider(), name)


# --- 回看编排函数（three_space_review） ---
apply_review_response = _delegate("apply_review_response")
build_space_digest = _delegate("build_space_digest")
is_space_review_done = _delegate("is_space_review_done")
is_space_review_pending = _delegate("is_space_review_pending")
mark_space_review_done = _delegate("mark_space_review_done")
should_schedule_space_review = _delegate("should_schedule_space_review")
iter_code_shots = _delegate("iter_code_shots")
verify_frame_coverage = _delegate("verify_frame_coverage")

# --- 道具注册表（prop_build_registry） ---
format_locked_prop_prompt = _delegate("format_locked_prop_prompt")


class _LazyCommercialClass:
    """商业类的惰性代理：构造与类方法（如 PropBuildRegistry.from_context_list）
    都转发到 Provider 提供的真实类型，调用时统一过能力门。"""

    def __init__(self, name):
        self._name = name

    def _target(self):
        return getattr(require_spatial_provider(), self._name)

    def __call__(self, *args, **kwargs):
        return self._target()(*args, **kwargs)

    def __getattr__(self, item):
        return getattr(self._target(), item)


PropBuildRegistry = _LazyCommercialClass("PropBuildRegistry")
list_prop_calls = _delegate("list_prop_calls")

# --- 空间生成链（任务 3 迁移：location_world_generate 等） ---
generate_location_world = _delegate("generate_location_world")
persist_generated_world = _delegate("persist_generated_world")
schedule_auto_generate_world = _delegate("schedule_auto_generate_world")
is_auto_generate_world_inflight = _delegate("is_auto_generate_world_inflight")
build_model_hint = _delegate("build_model_hint")
supplement_scene_three_scene = _delegate("supplement_scene_three_scene")
solve_photo_camera_sync = _delegate("solve_photo_camera_sync")

# --- 3D 底图（任务 4 迁移：scene_plate 族 / plate 校验） ---
run_plate_isolation_check_sync = _delegate("run_plate_isolation_check_sync")
ensure_scene_plate_phase1 = _delegate("ensure_scene_plate_phase1")
ensure_scene_plate_submit = _delegate("ensure_scene_plate_submit")
save_material_caption = _delegate("save_material_caption")
scene_plate_status = _delegate("scene_plate_status")
update_scene_plate_meta = _delegate("update_scene_plate_meta")
camera_yaw_deg = _delegate("camera_yaw_deg")
character_image_continues_after_plate_failure = _delegate("character_image_continues_after_plate_failure")
resolve_scene_plate_override = _delegate("resolve_scene_plate_override")


# --- 场景顶视图（由场景默认照片 AI 生成，替代默认照片作场景项参考） ---
#
# 与 scene_plate 的 _delegate 不同：这几个是**读/触发型**入口，生图注入侧在
# 社区版（无 Provider）也要能安全调用——无 Provider 时一律返回「不可用」，
# 注入侧据此回退默认场景照片，绝不抛 enterprise_only 中断生图。
def photo_topview_state(location: Any) -> Dict[str, Any]:
    """该场景顶视图状态 ``{status: ready|missing|disabled, url?}``。"""
    provider = get_spatial_provider()
    if provider is None:
        return {"status": "disabled"}
    try:
        return provider.photo_topview_state(location)
    except Exception:
        logger.warning("读取场景顶视图状态失败（回退默认场景照片）", exc_info=True)
        return {"status": "disabled"}


def find_usable_photo_topview(location: Any) -> Optional[Dict[str, Any]]:
    """该场景当前可用的顶视图条目（含源照片保鲜比对）；不可用返回 None。"""
    provider = get_spatial_provider()
    if provider is None:
        return None
    try:
        return provider.find_usable_photo_topview(location)
    except Exception:
        logger.warning("读取场景顶视图条目失败（回退默认场景照片）", exc_info=True)
        return None


def schedule_auto_generate_photo_top_view(location_id: Any, *, auth_token: str = ""):
    """后台触发一次顶视图生成（fire-and-forget）；不可用返回 None。"""
    provider = get_spatial_provider()
    if provider is None:
        return None
    try:
        return provider.schedule_auto_generate_photo_top_view(
            location_id, auth_token=auth_token
        )
    except Exception:
        logger.warning("触发场景顶视图后台生成失败（不阻断生图）", exc_info=True)
        return None


def is_photo_topview_inflight(location_id: Any) -> bool:
    """该场景是否正在后台生成顶视图；不可用恒为 False。"""
    provider = get_spatial_provider()
    if provider is None:
        return False
    try:
        return bool(provider.is_photo_topview_inflight(location_id))
    except Exception:
        return False


def generate_photo_top_view_sync(location_id: Any, auth_token: str = "") -> Dict[str, Any]:
    """同步生成一张顶视图并落库（调用方必须 to_thread）；不可用返回 disabled。"""
    provider = get_spatial_provider()
    if provider is None:
        return {"status": "disabled"}
    try:
        return provider.generate_photo_top_view_sync(location_id, auth_token)
    except Exception:
        logger.warning("生成场景顶视图失败（回退默认场景照片）", exc_info=True)
        return {"status": "failed", "error": "provider_error"}


# --- 场景宽幅环境图（默认照片向左右扩写 21:9，非真 360°） ---
# 与顶视图同为读/触发型入口：无 Provider / 许可证未放行时 fail-open 回 disabled，
# 注入侧据此不加宽幅图，绝不抛 enterprise_only 阻断生图。
def scene_wide_state(location: Any) -> Dict[str, Any]:
    """该场景宽幅环境图状态 ``{status: ready|missing|disabled, url?}``。"""
    provider = get_spatial_provider()
    if provider is None:
        return {"status": "disabled"}
    try:
        return provider.scene_wide_state(location)
    except Exception:
        logger.warning("读取场景宽幅环境图状态失败（本次不加宽幅图）", exc_info=True)
        return {"status": "disabled"}


def find_usable_scene_wide(location: Any) -> Optional[Dict[str, Any]]:
    """该场景当前可用的宽幅环境图条目（含源照片保鲜比对）；不可用返回 None。"""
    provider = get_spatial_provider()
    if provider is None:
        return None
    try:
        return provider.find_usable_scene_wide(location)
    except Exception:
        logger.warning("读取场景宽幅环境图条目失败（本次不加宽幅图）", exc_info=True)
        return None


def schedule_auto_generate_scene_wide(location_id: Any, *, auth_token: str = ""):
    """后台触发一次宽幅环境图生成（fire-and-forget）；不可用返回 None。"""
    provider = get_spatial_provider()
    if provider is None:
        return None
    try:
        return provider.schedule_auto_generate_scene_wide(
            location_id, auth_token=auth_token
        )
    except Exception:
        logger.warning("触发场景宽幅环境图后台生成失败（不阻断生图）", exc_info=True)
        return None


def is_scene_wide_inflight(location_id: Any) -> bool:
    """该场景是否正在后台生成宽幅环境图；不可用恒为 False。"""
    provider = get_spatial_provider()
    if provider is None:
        return False
    try:
        return bool(provider.is_scene_wide_inflight(location_id))
    except Exception:
        return False


def generate_scene_wide_sync(location_id: Any, auth_token: str = "") -> Dict[str, Any]:
    """同步生成一张宽幅环境图并落库（调用方必须 to_thread）；不可用返回 disabled。"""
    provider = get_spatial_provider()
    if provider is None:
        return {"status": "disabled"}
    try:
        return provider.generate_scene_wide_sync(location_id, auth_token)
    except Exception:
        logger.warning("生成场景宽幅环境图失败", exc_info=True)
        return {"status": "failed", "error": "provider_error"}

# --- 成图一致性审查（任务 4 迁移：shot_conformity 包） ---
build_shot_conformity_router = _delegate("build_shot_conformity_router")
spawn_shot_conformity_review = _delegate("spawn_shot_conformity_review")


# --- 描述方位校对（desc_side_reconciler，随迁移入商业包） ---
reconcile_desc_sides = _delegate("reconcile_desc_sides")


__all__ = [
    "StoryboardEnterpriseFeatureRequired",
    "get_spatial_provider",
    "is_available",
    "register_provider",
    "require_spatial_provider",
    "reset_provider",
    "photo_topview_state",
    "find_usable_photo_topview",
    "schedule_auto_generate_photo_top_view",
    "is_photo_topview_inflight",
    "generate_photo_top_view_sync",
    "scene_wide_state",
    "find_usable_scene_wide",
    "schedule_auto_generate_scene_wide",
    "is_scene_wide_inflight",
    "generate_scene_wide_sync",
    "build_spatial_prompt_context",
    "build_spatial_world_index",
    "derive_screen_projection",
    "repair_spatial_layout_continuity",
    "build_three_scene",
    "audit_spatial_layout",
    "audit_three_scene_code",
    "audit_three_scene_codes_for_shots",
    "build_three_code_preview",
    "compose_chain",
    "ensure_glb_load_env",
    "refresh_load_env_urls",
    "extract_anchor_cameras",
    "extract_last_set_camera",
    "is_sequence_start_code",
    "normalize_three_scene_code",
    "DEFAULT_FRAMING_ASPECT",
    "aspect_from_ratio",
    "extract_shot_type",
    "framing_band",
    "match_actor_names",
    "parse_three_code",
    "rewrite_set_camera",
    "ring_degrees",
    "update_actor_facings",
    # 相邻镜越轴：公共测量/判定层 + 商业修复委托
    "actor_in_frame",
    "axis_crossing_message",
    "azimuth_deg",
    "azimuth_gap_deg",
    "detect_axis_crossing",
    "detect_axis_crossings",
    "in_frame_names_for_state",
    "replay_chain_state",
    "resolve_axis",
    "repair_axis_sequence",
    # 商业委托入口
    "repair_code_sequence",
    "repair_framing_sequence",
    "repair_camera_framing",
    "ensure_camera_clear_of_stage",
    "visible_actor_count",
    "covered_actor_count",
    "retreat_limit_dist",
    "portrait_coframe_facts",
    "portrait_coframe_hint",
    "repair_slot_anchor_sequence",
    "verify_slot_anchor_conflicts",
    "empty_slot_anchor_chain_state",
    "replay_slot_anchor_positions",
    "apply_orbit_sequence",
    "get_camera_orbit_anchor",
    "validate_camera_orbit_structure",
    "parse_orbit_degrees",
    "camera_from_orbit",
    "build_directive_for_scene",
    "build_composition_directive",
    "desc_stage_conflicts",
    "desc_facing_back_conflicts",
    "replay_actor_chain",
    "replay_actor_facings",
    "replay_prop_chain",
    "stage_block_visibility",
    "stage_visibility_fact_lines",
    "directive_offscreen_names",
    "mentioned_frame_conflicts",
    "tan_h_from",
    "screen_side",
    "apply_review_response",
    "build_space_digest",
    "is_space_review_done",
    "is_space_review_pending",
    "mark_space_review_done",
    "should_schedule_space_review",
    "iter_code_shots",
    "verify_frame_coverage",
    "format_locked_prop_prompt",
    "PropBuildRegistry",
    "list_prop_calls",
    "reconcile_desc_sides",
    # 角色定向补写（检测/验收/标记为社区层；摘要与系统提示词经商业委托）
    "ACTOR_FILL_DONE_CODE",
    "DIAG_ACTOR_FILL_ABSENT",
    "DIAG_ACTOR_FILL_ADDED",
    "DIAG_ACTOR_FILL_FAILED",
    "DIAG_ACTOR_NOT_ON_CHAIN",
    "append_actor_fill_failed_diagnostics",
    "append_missing_actor_diagnostics",
    "apply_actor_fill_response",
    "detect_missing_actors",
    "is_actor_fill_done",
    "mark_actor_fill_done",
    "build_actor_fill_digest",
]
