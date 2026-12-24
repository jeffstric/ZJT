"""3D 空间商业 Provider 实现（2026-12-13 自 enterprise 包回迁主仓）。

在 Web / 独立 Scheduler / 拆分 worker / 同步任务子进程启动时（enterprise
bootstrap）注入主仓公共门面（``services.storyboard_spatial.provider``），
满足其 ``StoryboardSpatialProvider`` 协议。所有商业入口经 ``__getattr__``
白名单转调本包内商业模块，每次访问前按请求/任务执行时的授权状态
fail-closed 校验商业许可证（许可证运行时仍在企业包：
``enterprise.services.license.runtime``）；白名单之外的属性不暴露。
例外是 ``_ROUTE_BUILDERS`` 里的路由构建器：注册期挂载路由表时取用，不过
许可证门（构建只产出路由对象、不执行商业能力），逐请求授权由端点自带。

``available`` 为动态属性：许可证运行中失效能让 ``/api/edition`` 能力位与
前端状态同步翻转，无需重启进程。
"""

import importlib
import logging
from typing import Any

logger = logging.getLogger(__name__)

# 商业导出面：主仓协议方法名 -> (包内模块名, 导出符号名)。
# 只允许出现在这张表里的名字被转调，协议之外的属性一律拒绝。
_COMMERCIAL_EXPORTS = {
    # --- 取景/站位修复（three_framing_repair / three_collision / three_slot_anchor） ---
    "repair_code_sequence": ("three_framing_repair", "repair_code_sequence"),
    "repair_framing_sequence": ("three_framing_repair", "repair_framing_sequence"),
    "repair_camera_framing": ("three_framing_repair", "repair_camera_framing"),
    "ensure_camera_clear_of_stage": ("three_framing_repair", "ensure_camera_clear_of_stage"),
    "visible_actor_count": ("three_framing_repair", "visible_actor_count"),
    "covered_actor_count": ("three_framing_repair", "covered_actor_count"),
    "retreat_limit_dist": ("three_framing_repair", "retreat_limit_dist"),
    "portrait_coframe_facts": ("three_framing_repair", "portrait_coframe_facts"),
    "portrait_coframe_hint": ("three_framing_repair", "portrait_coframe_hint"),
    "repair_slot_anchor_sequence": ("three_slot_anchor", "repair_slot_anchor_sequence"),
    "verify_slot_anchor_conflicts": ("three_slot_anchor", "verify_slot_anchor_conflicts"),
    # 槽位锚定复验链状态 helper（模块内私有符号的公开协议名）
    "empty_slot_anchor_chain_state": ("three_slot_anchor", "_empty_chain_state"),
    "replay_slot_anchor_positions": ("three_slot_anchor", "_replay_positions"),
    # --- 轨道/相机结构（three_orbit） ---
    "apply_orbit_sequence": ("three_orbit", "apply_orbit_sequence"),
    "get_camera_orbit_anchor": ("three_orbit", "get_camera_orbit_anchor"),
    "validate_camera_orbit_structure": ("three_orbit", "validate_camera_orbit_structure"),
    "parse_orbit_degrees": ("three_orbit", "parse_orbit_degrees"),
    "camera_from_orbit": ("three_orbit", "camera_from_orbit"),
    # --- 构图指令与舞台事实（three_composition） ---
    "build_directive_for_scene": ("three_composition", "build_directive_for_scene"),
    "build_composition_directive": ("three_composition", "build_composition_directive"),
    "build_background_facts": ("three_composition", "build_background_facts"),
    "background_segment_text": ("three_composition", "background_segment_text"),
    "desc_stage_conflicts": ("three_composition", "desc_stage_conflicts"),
    "desc_facing_back_conflicts": ("three_composition", "desc_facing_back_conflicts"),
    "replay_actor_chain": ("three_composition", "replay_actor_chain"),
    "replay_actor_facings": ("three_composition", "replay_actor_facings"),
    "replay_prop_chain": ("three_composition", "replay_prop_chain"),
    "stage_block_visibility": ("three_composition", "stage_block_visibility"),
    "stage_visibility_fact_lines": ("three_composition", "stage_visibility_fact_lines"),
    "directive_offscreen_names": ("three_composition", "directive_offscreen_names"),
    "mentioned_frame_conflicts": ("three_composition", "mentioned_frame_conflicts"),
    "tan_h_from": ("three_composition", "tan_h_from"),
    "screen_side": ("three_composition", "screen_side"),
    # --- 拆分回看编排（three_space_review；常量同样由此表提供） ---
    "SPACE_REVIEW_PENDING_CODE": ("three_space_review", "SPACE_REVIEW_PENDING_CODE"),
    "SPACE_REVIEW_SYSTEM": ("three_space_review", "SPACE_REVIEW_SYSTEM"),
    "apply_review_response": ("three_space_review", "apply_review_response"),
    "build_space_digest": ("three_space_review", "build_space_digest"),
    "is_space_review_done": ("three_space_review", "is_space_review_done"),
    "is_space_review_pending": ("three_space_review", "is_space_review_pending"),
    "mark_space_review_done": ("three_space_review", "mark_space_review_done"),
    "should_schedule_space_review": ("three_space_review", "should_schedule_space_review"),
    "iter_code_shots": ("three_space_review", "iter_code_shots"),
    "verify_frame_coverage": ("three_space_review", "verify_frame_coverage"),
    # --- 角色定向补写（three_actor_fill；检测/验收/检查点标记在主仓
    #     three_actor_presence，这里只有系统提示词与摘要） ---
    "ACTOR_FILL_SYSTEM": ("three_actor_fill", "ACTOR_FILL_SYSTEM"),
    "build_actor_fill_digest": ("three_actor_fill", "build_actor_fill_digest"),
    # --- 道具注册表（prop_build_registry）与描述方位校对 ---
    "format_locked_prop_prompt": ("prop_build_registry", "format_locked_prop_prompt"),
    "PropBuildRegistry": ("prop_build_registry", "PropBuildRegistry"),
    "list_prop_calls": ("prop_build_registry", "list_prop_calls"),
    "reconcile_desc_sides": ("desc_side_reconciler", "reconcile_desc_sides"),
    "purify_shot_narrative": ("desc_side_reconciler", "purify_shot_narrative"),
    # --- 相邻镜越轴修复策略（three_axis_repair；公共判定层在主仓 three_axis） ---
    "repair_axis_sequence": ("three_axis_repair", "repair_axis_sequence"),
    # --- 效果模式拆分提示词资产（split_prompts，含常量） ---
    "THREE_SCENE_CODE_REQUIREMENTS": ("split_prompts", "THREE_SCENE_CODE_REQUIREMENTS"),
    "THREE_SCENE_AXIS_REQUIREMENTS": ("split_prompts", "THREE_SCENE_AXIS_REQUIREMENTS"),
    "SPATIAL_PROMPT_REQUIREMENTS": ("split_prompts", "SPATIAL_PROMPT_REQUIREMENTS"),
    "build_location_worlds_prompt": ("split_prompts", "_build_location_worlds_prompt"),
    "build_env_glb_prompt": ("split_prompts", "_build_env_glb_prompt"),
    "build_incremental_spatial_prompt": ("split_prompts", "_build_incremental_spatial_prompt"),
    "apply_spatial_prompt_example": ("split_prompts", "apply_spatial_prompt_example"),
    "apply_three_code_desc_style_example": ("split_prompts", "_apply_three_code_desc_style_example"),
    "SPLIT_THREE_SCENE_CODE_REQUIREMENTS": ("split_prompts", "SPLIT_THREE_SCENE_CODE_REQUIREMENTS"),
    "inject_three_code_example": ("split_prompts", "_inject_three_code_example"),
    # --- 空间生成链（location_world_generate / shot_three_scene_generate / photo_camera_solver） ---
    "generate_location_world": ("location_world_generate", "generate_location_world"),
    "persist_generated_world": ("location_world_generate", "persist_generated_world"),
    "schedule_auto_generate_world": ("location_world_generate", "schedule_auto_generate_world"),
    "is_auto_generate_world_inflight": ("location_world_generate", "is_auto_generate_world_inflight"),
    "build_model_hint": ("location_world_generate", "build_model_hint"),
    "supplement_scene_three_scene": ("shot_three_scene_generate", "supplement_scene_three_scene"),
    "segment_chain_codes": ("shot_three_scene_generate", "segment_chain_codes"),
    "solve_photo_camera_sync": ("photo_camera_solver", "solve_photo_camera_sync"),
    # --- 3D-vs-意图审核（spatial_intent_audit，storyboard_spatial_prompt_plan.md P2） ---
    "audit_spatial_intent": ("spatial_intent_audit", "audit_spatial_intent"),
    "build_intent_fact_lines": ("spatial_intent_audit", "build_intent_fact_lines"),
    "unmet_claims_feedback": ("spatial_intent_audit", "unmet_claims_feedback"),
    # --- 3D 底图（scene_plate 族 / plate 校验） ---
    "run_plate_isolation_check_sync": ("plate_isolation_check", "run_plate_isolation_check_sync"),
    "ensure_scene_plate_phase1": ("scene_plate_angle_service", "ensure_scene_plate_phase1"),
    "ensure_scene_plate_submit": ("scene_plate_angle_service", "ensure_scene_plate_submit"),
    "save_material_caption": ("scene_plate_angle_service", "save_material_caption"),
    "scene_plate_status": ("scene_plate_angle_service", "scene_plate_status"),
    "update_scene_plate_meta": ("scene_plate_angle_service", "update_scene_plate_meta"),
    "camera_yaw_deg": ("scene_plate_angle_service", "camera_yaw_deg"),
    "character_image_continues_after_plate_failure": ("scene_plate_batch", "character_image_continues_after_plate_failure"),
    "SCENE_PLATE_LEGEND_NOTE": ("scene_plate_angle_cache", "SCENE_PLATE_LEGEND_NOTE"),
    "resolve_scene_plate_override": ("scene_plate_angle_cache", "resolve_scene_plate_override"),
    # --- 场景顶视图（由场景默认照片 AI 生成，替代默认照片作场景项参考） ---
    "photo_topview_state": ("scene_photo_topview_service", "photo_topview_state"),
    "find_usable_photo_topview": ("scene_photo_topview_service", "find_usable_photo_topview"),
    "generate_photo_top_view_sync": ("scene_photo_topview_service", "generate_photo_top_view_sync"),
    "schedule_auto_generate_photo_top_view": ("scene_photo_topview_service", "schedule_auto_generate_photo_top_view"),
    "is_photo_topview_inflight": ("scene_photo_topview_service", "is_photo_topview_inflight"),
    # --- 场景宽幅环境图（默认照片向左右扩写 21:9，非真 360°） ---
    "scene_wide_state": ("scene_photo_wide_service", "scene_wide_state"),
    "find_usable_scene_wide": ("scene_photo_wide_service", "find_usable_scene_wide"),
    "generate_scene_wide_sync": ("scene_photo_wide_service", "generate_scene_wide_sync"),
    "schedule_auto_generate_scene_wide": ("scene_photo_wide_service", "schedule_auto_generate_scene_wide"),
    "is_scene_wide_inflight": ("scene_photo_wide_service", "is_scene_wide_inflight"),
    # --- 成图一致性审查（shot_conformity 包，跨包映射） ---
    "build_shot_conformity_router": ("shot_conformity.api", "build_shot_conformity_router"),
    "spawn_shot_conformity_review": ("shot_conformity.service", "spawn_shot_conformity_review"),
}

# 路由构建器：注册期（挂载路由表）取用，原值返回、不过许可证门。
# 构建若依赖调用当时的许可证状态，许可证未激活的进程要么启动失败、要么
# 这组路由永久缺失；授权改由端点逐请求校验（见 shot_conformity.api 的
# _commercial_license_required），许可证运行中失效同样 fail-closed。
_ROUTE_BUILDERS = frozenset({"build_shot_conformity_router"})


def _require_commercial_access() -> None:
    from enterprise.services.license.runtime import require_commercial_license

    require_commercial_license()


class EnterpriseStoryboardSpatialProvider:
    """主仓 ``StoryboardSpatialProvider`` 协议的商业实现。"""

    @property
    def available(self) -> bool:
        from enterprise.services.license.runtime import (
            is_commercial_license_allowed,
        )

        try:
            return bool(is_commercial_license_allowed())
        except Exception:
            logger.exception("评估商业许可证可用性失败")
            return False

    # --- 空间上下文（预览 / 普通生图共用） ---

    def build_spatial_prompt_context(
        self,
        spatial_layout: Any,
        spatial_world: Any = None,
    ) -> Any:
        _require_commercial_access()
        from .prompt_context import build_spatial_prompt_context as _impl

        return _impl(spatial_layout, spatial_world)

    def build_spatial_world_index(self, parsed_or_prompt: Any) -> Any:
        _require_commercial_access()
        from .world_builder import build_spatial_world_index as _impl

        return _impl(parsed_or_prompt)

    def derive_screen_projection(
        self, entity: Any, camera_pose: Any, world_index: Any
    ) -> Any:
        _require_commercial_access()
        from .projection import derive_screen_projection as _impl

        return _impl(entity, camera_pose, world_index)

    def repair_spatial_layout_continuity(self, parsed_data: Any) -> Any:
        _require_commercial_access()
        from .continuity import repair_spatial_layout_continuity as _impl

        return _impl(parsed_data)

    # --- 商业导出面（白名单转调，见模块头 _COMMERCIAL_EXPORTS） ---

    def __getattr__(self, name: str) -> Any:
        entry = _COMMERCIAL_EXPORTS.get(name)
        if entry is None or name.startswith("_"):
            raise AttributeError(
                f"EnterpriseStoryboardSpatialProvider 未暴露商业入口: {name!r}"
            )
        module_name, symbol = entry
        module = importlib.import_module(
            f"services.{module_name}"
            if "." in module_name
            else f"services.storyboard_spatial.{module_name}"
        )
        attr = getattr(module, symbol)
        if name in _ROUTE_BUILDERS:
            return attr
        if not callable(attr) or isinstance(attr, type):
            # 常量（图例文案/回看标记/提示词全文等）与类（PropBuildRegistry
            # 等带类方法/实例方法的类型）经门控读取后原值返回——类若包成
            # 闭包会丢失类方法（from_context_list）。
            _require_commercial_access()
            return attr

        def _call(*args: Any, **kwargs: Any) -> Any:
            _require_commercial_access()
            return attr(*args, **kwargs)

        _call.__name__ = symbol
        return _call

    # 后续任务 3（空间生成/拆分提示词）与任务 4（生图决策/成图审查）
    # 的商业实现随迁移逐批补入。


__all__ = ["EnterpriseStoryboardSpatialProvider"]
