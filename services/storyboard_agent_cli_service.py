import json
import hashlib
import logging
import math
import re
import threading
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from config.config_util import get_config, get_current_env, get_dynamic_config_value
from config.constant import (
    COMPOSITION_DOOR_STATE_MARKER,
    COMPOSITION_SPACE_STRUCTURE_MARKER,
    Action,
    Edition,
    StoryboardAgentCommandConstants,
    StoryboardAgentReadConstants,
    StoryboardAutoGenerateConstants,
    StoryboardFeatureFlags,
    SceneDifficulty,
    MediaGenerationMode,
    MediaGenerationSurface,
    MediaGenerationType,
    SPATIAL_REFERENCE_SOURCE_TYPE,
    SPATIAL_REFERENCE_USAGE_NOTE,
    SHOT_TOP_VIEW_USAGE_NOTE,
    SHOT_PLAN_USAGE_NOTE,
    SCENE_PHOTO_TOPVIEW_USAGE_NOTE,
    SCENE_WIDE_USAGE_NOTE,
    IMAGE_EDIT_MAX_REFERENCE_IMAGES,
    SpatialPromptConstants,
)
from config.unified_config import (
    SceneVideoType,
    TaskTypeId,
    UnifiedConfigRegistry,
)
from services.storyboard_frame_mention import (
    FrameMentionError,
    prepare_frame_mentions,
    prompt_has_frame_mention,
    url_key,
)
from model.ai_tools import AIToolsModel, parse_extra_config_dict
from model.character import CharacterModel
from model.location import LocationModel
from model.props import PropsModel
from model.script import ScriptModel
from model.storyboard import StoryboardModel
from model.user_preferences import UserPreferencesModel
from model.storyboard_dialogue import StoryboardDialogueModel
from model.storyboard_dialogue_audio import StoryboardDialogueAudioModel
from model.storyboard_image_batch import StoryboardImageBatchItemModel, StoryboardImageBatchJobModel
from model.storyboard_scene import StoryboardSceneModel, compute_sort_between, is_precision_exhausted
from model.storyboard_scene_asset import StoryboardSceneAssetModel
from model.user_tokens import UserTokensModel
from model.world import WorldModel
from model.grid_image_tasks import GridImageTasksModel, GridImageTaskStatus
# 构图指令生成已迁 enterprise 包，经门面 Provider 委托。
from services.storyboard_spatial import build_directive_for_scene, tan_h_from
from services.storyboard_spatial.actor_palette import (
    compute_storyboard_actor_palette,
    make_location_world_code_resolver,
)
from services.storyboard_spatial.env_glbs import location_world_code
from services.storyboard_spatial.glb_layout import load_location_glb_boxes
from services.storyboard_spatial.plan_figure import build_shot_plan_item, has_shot_plan_item
from services.storyboard_spatial.three_code import (
    SCENE_START_MARKER,
    compose_chain,
    normalize_entity_name,
)
from services.storyboard_spatial.three_framing import (
    aspect_from_ratio,
    parse_three_code,
)
# 3D 底图调度/图例（商业实现）已迁 enterprise 包，经门面 Provider 委托；
# 图例常量经 Provider 属性读取（_scene_plate_legend_note()）。
from services.storyboard_spatial import (
    character_image_continues_after_plate_failure,
    find_usable_photo_topview,
    find_usable_scene_wide,
    resolve_scene_plate_override,
    schedule_auto_generate_photo_top_view,
    schedule_auto_generate_scene_wide,
)
from services.storyboard_spatial.provider import get_spatial_provider


def _scene_plate_legend_note() -> str:
    provider = get_spatial_provider()
    if provider is None:
        return ""
    return str(getattr(provider, "SCENE_PLATE_LEGEND_NOTE") or "")

from services.storyboard_reference_prompt_service import (
    SCENE_WIDE_SOURCE_TYPE,
    append_chain_actor_supplement_block,
    append_reference_legend,
    append_limb_integrity_guard,
    append_single_frame_guard,
    append_storyboard_visual_suffix,
    append_voice_casting_note,
    append_voice_reference_note,
    build_chain_actor_reference_item,
    build_chain_actor_supplement_block,
    build_scene_photo_topview_item,
    build_scene_wide_item,
    build_shot_top_view_item,
    build_spatial_reference_item,
    build_storyboard_reference_items,
    build_voice_casting_note,
    chain_frame_actors_to_supplement,
    collect_character_voice_references,
    ensure_composition_directive,
    extract_speaking_character_ids,
    extract_storyboard_reference_names,
    has_3d_composition_reference,
    has_scene_photo_topview_item,
    has_scene_wide_item,
    has_shot_top_view_item,
    insert_chain_actor_reference_items,
    is_three_shot_ref_usable,
    load_known_character_names,
    normalize_character_mention_tokens,
    reference_urls,
    resolve_three_shot_actor_visibility,
)
from task.pipeline_drivers import PipelineDriverFactory
from task.pipeline_drivers.h3_prompt_optimize_util import (
    has_quoted_dialogue,
    prompt_marks_first_or_last_frame,
)
from services.storyboard_first_frame_grid_service import StoryboardFirstFrameGridService
from services.character_appearance_anchor_service import (
    build_anchor_block,
    extract_offscreen_names,
)
from services.storyboard_quality_sequence import (
    get_storyboard_quality_location_reference_coordinator,
)
from services.media_generation_preference_service import (
    MediaGenerationPreferenceError,
    MediaGenerationPreferenceService,
)
from services.storyboard_asset_service import (
    asset_result_url as _asset_row_result_url,
    resolve_scene_generation_bindings,
)
from fastapi import HTTPException
from services.background_session_service import (
    BackgroundSession,
    bind_job_session_token,
    job_session_token,
    resolve_background_session,
)
from utils.computing_power import get_computing_power_for_task
from utils.resource_access import ensure_resource_access


VALID_IMAGE_MODES = {"auto", "text_to_image", "image_edit"}
VALID_VIDEO_MODES = {"text_to_video", "image_to_video"}
# 图生视频的图片输入模式：first_last_frame（首尾帧）/ multi_reference（全能参考）。
# 对齐 marketing_agent 与驱动层 ImageMode，驱动支持的第三种 first_last_with_ref 仅手动对话用，批量不开放。
VALID_VIDEO_IMAGE_MODES = {"first_last_frame", "multi_reference", "first_last_with_ref"}
VALID_ASSET_TYPES = {"first_frame", "last_frame", "video"}
# generate_video 的首尾帧 URL：缺省表示用分镜已选资产，传入（含空字符串）表示调用方显式指定。
_FRAME_URL_UNSET = object()
IMAGE_ASSET_TYPES = {"first_frame", "last_frame"}

logger = logging.getLogger(__name__)
_IMAGE_BATCH_CREATE_LOCK = threading.Lock()


def _build_cli_generation_snapshots(
    user_id: int,
    world_id: int,
    *,
    media_type: str,
    modes: Sequence[str],
    explicit_task_id: Optional[int] = None,
    profile_values: Optional[Dict[str, Any]] = None,
    surface: str = MediaGenerationSurface.STORYBOARD_CLI,
) -> Dict[str, Dict[str, Any]]:
    snapshots: Dict[str, Dict[str, Any]] = {}
    for mode in modes:
        try:
            if explicit_task_id not in (None, ''):
                config = MediaGenerationPreferenceService.validate_model(
                    explicit_task_id,
                    media_type,
                    mode,
                    image_mode=(profile_values or {}).get('image_mode'),
                )
                profile = dict(profile_values or {})
                profile.update({
                    'schema_version': 1,
                    'task_id': int(config.id),
                    'model_key': config.key,
                    'model_name': config.name,
                })
                source = 'request'
            else:
                profile = MediaGenerationPreferenceService.get_profile(
                    user_id,
                    world_id,
                    surface,
                    media_type,
                    mode,
                )
                source = 'preference'
            snapshot = MediaGenerationPreferenceService.build_snapshot(
                profile,
                surface,
                media_type,
                mode,
                model_source=source,
            )
            snapshots[MediaGenerationPreferenceService.slot_key(media_type, mode)] = snapshot
        except MediaGenerationPreferenceError:
            if len(modes) == 1:
                raise
    if not snapshots:
        raise StoryboardCliError('MODEL_REQUIRED', '没有可用于本批次的媒体模型快照')
    return snapshots


def _batch_status_name(code: Any) -> str:
    """批量 item/job 状态码 → 可读名称，仅用于诊断日志。"""
    mapping = {
        0: "pending",
        1: "running",
        2: "completed",
        -1: "failed",
        3: "skipped",
    }
    try:
        return mapping.get(int(code), str(code))
    except (TypeError, ValueError):
        return str(code)


def _url_preview(url: Any) -> str:
    """日志里的 URL 只保留是否非空 + 尾段，避免刷屏。"""
    if not url:
        return "None"
    text = str(url)
    return text if len(text) <= 48 else f"{text[:32]}...({len(text)}chars)"


class StoryboardCliError(Exception):
    def __init__(
        self,
        error_code: str,
        message: str,
        *,
        payload: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.payload = payload or {}

    def to_dict(self) -> Dict[str, Any]:
        data = {
            "success": False,
            "error_code": self.error_code,
            "error": self.message,
            "environment": get_current_env(),
        }
        data.update(self.payload)
        return data


def _to_dict(value: Any) -> Dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return dict(value)
    if hasattr(value, "to_dict"):
        return value.to_dict()
    result: Dict[str, Any] = {}
    for key, val in vars(value).items():
        if key.startswith("_"):
            continue
        if hasattr(val, "isoformat"):
            result[key] = val.isoformat()
        else:
            result[key] = val
    return result


def _spatial_provider_available() -> bool:
    """当前进程是否注册 3D 空间商业 Provider（生图 3D 决策能力）。

    无商业包时：存量 three_scene_code 分镜走普通参考图路径——
    不构造 3D 构图指令、不做单镜直出分流、不触发底图/审查（计划任务 4/5）。
    """
    from services.storyboard_spatial.provider import get_spatial_provider

    return get_spatial_provider() is not None


def _scene_has_three_scene_code(scene: Any) -> bool:
    """镜头写了 three_scene_code 时，用场景库照片和本镜 3D 截图锁场景，不再挂前一镜。"""
    prompt = _parse_json(_get_field(scene, "prompt_json"), {})
    if not isinstance(prompt, dict):
        return False
    return bool(str(prompt.get("three_scene_code") or "").strip())


def _scene_prompt_location_id(scene: Any) -> Optional[int]:
    prompt = _parse_json(_get_field(scene, "prompt_json"), {}) or {}
    location = prompt.get("location") if isinstance(prompt.get("location"), dict) else {}
    try:
        raw = location.get("id")
        return int(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def _compose_location_chain_for_scene(
    scene: Any,
    prompt_json: Dict[str, Any],
    scene_sort: float,
    ordered_scenes: List[Any],
) -> List[str]:
    """本镜的「location 布景世界 ⊕ 段内增量链」合成链（生图构图投影）。

    链口径与 spatial-previews 一致（location_3d_space_design.md §2.3/§8.2）：
    从本镜向前回溯到段首——段首判定 = 代码显式 startScene（旧数据口径）或
    prompt_json.location.id 变更（新拆分产物口径）；world 读
    location.three_scene_code 作链头。旧数据（段首带 startScene）回溯到
    startScene 为止，replay 端 reset 语义自动归一，行为与旧全链等价。

    段边界不可跨越（2026-12-15 修复）：回溯时**先判 location 变更、再判
    startScene**。startScene 只在「同一个 location 段内」才代表本段段首；
    跨 location 的前镜即便带 startScene，也只是「别的段的段首」，不得并入
    本镜链——并入会让上一个场景的布景/演员/道具污染本镜构图指令（真机
    2026-12-15 故事板158 分镜3：门厅镜把客厅段首镜的整段代码当链头，构图
    指令多出两个客厅角色与折扇）。口径与读侧
    api/storyboard.py::_build_location_segment_map、
    three_code.location_segment_starts 对齐（段起点 = location 变更 ∪
    startScene）。
    """
    def _prompt_of(row: Any) -> Dict[str, Any]:
        return _parse_json(_get_field(row, "prompt_json"), {}) or {}

    def _code_of(row: Any) -> str:
        return str(_prompt_of(row).get("three_scene_code") or "").strip()

    location_id = prompt_json.get("location") if isinstance(prompt_json.get("location"), dict) else {}
    try:
        location_id = int((location_id or {}).get("id")) if (location_id or {}).get("id") is not None else None
    except (TypeError, ValueError):
        location_id = None

    # 从本镜向前收集段内 codes（从近到远）。
    # 判定顺序：location 变更（段边界）→ startScene（同段旧数据段首）。
    # 反过来会让「别的段的段首」被当成「本镜的段首」整段吞进链。
    seg_codes_desc: List[str] = []
    prev_location_id = location_id
    for prior in sorted(
        ordered_scenes, key=lambda s: float(_get_field(s, "sort_order") or 0), reverse=True
    ):
        if float(_get_field(prior, "sort_order") or 0) >= scene_sort:
            continue
        prior_code = _code_of(prior)
        if not prior_code:
            continue
        prior_location_id = _scene_prompt_location_id(prior)
        if (
            location_id is not None
            and prev_location_id is not None
            and prior_location_id is not None
            and prior_location_id != prev_location_id
        ):
            # 跨 location = 段边界：不并入、直接停，本镜按段首处理。
            break
        if SCENE_START_MARKER in prior_code:
            # 同 location 的旧数据段首：并入并停（段首自带完整世界）。
            seg_codes_desc.append(prior_code)
            break
        seg_codes_desc.append(prior_code)
        if prior_location_id is not None:
            prev_location_id = prior_location_id

    seg_codes = list(reversed(seg_codes_desc))
    world_code = ""
    # 段首镜（seg_codes 为空）同样需要 location world：新拆分产物的段首代码
    # 只有演员/机位，布景全在 location.three_scene_code。旧条件要求 seg_codes
    # 非空，导致每个 location 段的第一镜丢失门/家具/门窗状态（真机 2026-12-03
    # 分镜1：world 未入链，【门窗状态】根本没生成，场景照片里的开门继续带偏）。
    first_chain_code = (
        seg_codes[0] if seg_codes
        else str(prompt_json.get("three_scene_code") or "")
    )
    if location_id is not None and SCENE_START_MARKER not in first_chain_code:
        try:
            location_row = LocationModel.get_by_id(location_id)
        except Exception:
            logger.exception("location %s world load failed for scene chain", location_id)
            location_row = None
        # GLB 唯一权威（§30）：绑定 GLB 环境的场景按无世界处理
        world_code = location_world_code(location_row)
    return compose_chain(world_code, seg_codes)


def _parse_json(value: Any, default: Any = None) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return default
    return default


def _dedupe(values: Sequence[Any]) -> List[Any]:
    seen = set()
    out: List[Any] = []
    for value in values:
        if value in (None, ""):
            continue
        marker = str(value)
        if marker in seen:
            continue
        seen.add(marker)
        out.append(value)
    return out


def _get_field(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _extract_reference_urls(item: Any) -> List[str]:
    data = _to_dict(item)
    urls: List[str] = []
    single = data.get("reference_image")
    if single:
        urls.append(single)

    refs = _parse_json(data.get("reference_images"), [])
    if isinstance(refs, list):
        for ref in refs:
            if isinstance(ref, str):
                urls.append(ref)
            elif isinstance(ref, dict):
                urls.append(ref.get("url") or ref.get("image_url") or ref.get("path"))
    return _dedupe(urls)


def _align_legend_items(
    urls: Sequence[str],
    items: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """调用方自带 image_urls 时，按 URL 把图例贴回同一顺序。对不上的位置记为参考图。"""
    by_key: Dict[str, Dict[str, Any]] = {}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        key = url_key(item.get("url"))
        if key and key not in by_key:
            by_key[key] = item
    aligned: List[Dict[str, Any]] = []
    for url in urls:
        found = by_key.get(url_key(url))
        if found:
            packed = dict(found)
            packed["url"] = url
            aligned.append(packed)
        else:
            aligned.append({
                "type": "参考图",
                "source_type": "reference",
                "name": "",
                "label": "参考图",
                "url": url,
            })
    return aligned


def _peek_snapshot_task_id(generation_snapshots: Dict[str, Dict[str, Any]]) -> Optional[int]:
    """批次已经锁了模型时，点名首尾帧按那个模型的实现方兼容探测裁图。"""
    for key in ("video.reference_to_video", "video.image_to_video"):
        slot = generation_snapshots.get(key) or {}
        task_id = slot.get("task_id") if isinstance(slot, dict) else None
        if task_id not in (None, ""):
            try:
                return int(task_id)
            except (TypeError, ValueError):
                continue
    return None


def _public_upload_url(url: Any) -> str:
    if not url:
        return ""
    text = str(url).strip().replace("\\", "/")
    if not text:
        return ""
    if text.startswith(("http://", "https://")):
        return text

    relative = text.lstrip("/")
    if not relative.startswith("upload/"):
        return text

    try:
        host = (get_config().get("server", {}) or {}).get("host", "")
    except Exception:
        host = ""
    if not host:
        return f"/{relative}"
    return f"{host.rstrip('/')}/{relative}"


def _reference_label(source_type: str, name: Optional[str]) -> str:
    label_map = {
        "style": "全局画风参考图",
        "character": "角色",
        "location": "场景",
        "prop": "道具",
        "asset": "前一分镜",
    }
    prefix = label_map.get(source_type, "参考图")
    return f"{prefix}：{name}" if name else prefix


def _append_reference_item(
    items: List[Dict[str, Any]],
    seen: set,
    url: Any,
    *,
    source_type: str,
    name: Optional[str] = None,
    label: Optional[str] = None,
) -> None:
    if not url:
        return
    url_text = _public_upload_url(url)
    if not url_text or url_text in seen:
        return
    seen.add(url_text)
    items.append({
        "url": url_text,
        "source_type": source_type,
        "name": name or "",
        "label": label or _reference_label(source_type, name),
    })


def _project_ids(result: Dict[str, Any]) -> List[int]:
    values = result.get("project_ids")
    if values is None and result.get("project_id") is not None:
        values = [result.get("project_id")]
    if not isinstance(values, list):
        return []
    out = []
    for item in values:
        try:
            out.append(int(item))
        except (TypeError, ValueError):
            continue
    return out


def _asset_selected_field(asset_type: str) -> str:
    if asset_type == "first_frame":
        return "selected_first_frame_id"
    if asset_type == "last_frame":
        return "selected_last_frame_id"
    if asset_type == "video":
        return "selected_video_id"
    raise StoryboardCliError("invalid_asset_type", f"invalid asset_type: {asset_type}")


class AiToolSubmissionService:
    """Thin adapter over the same tool functions used by the agent/home flows."""

    def text_to_image(self, **kwargs) -> Dict[str, Any]:
        from script_writer_core.mcp_tool import generate_text_to_image

        return generate_text_to_image(**kwargs)

    def image_edit(self, **kwargs) -> Dict[str, Any]:
        from script_writer_core.mcp_tool import edit_image

        return edit_image(**kwargs)

    def text_to_video(self, **kwargs) -> Dict[str, Any]:
        from enterprise.tools.video_tools import generate_text_to_video

        return generate_text_to_video(**kwargs)

    def image_to_video(self, **kwargs) -> Dict[str, Any]:
        from enterprise.tools.video_tools import image_to_video

        return image_to_video(**kwargs)


class StoryboardAgentCliService:
    def __init__(self, submitter: Optional[AiToolSubmissionService] = None):
        self.submitter = submitter or AiToolSubmissionService()

    def get_media_preferences(
        self,
        user_id: int,
        world_id: int,
        *,
        media_type: Optional[str] = None,
        mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        user_id = self._require_user_id(user_id)
        self._ensure_world_for_user(world_id, user_id)
        slots = []
        for current_type, modes in (
            (MediaGenerationType.IMAGE, MediaGenerationMode.IMAGE_MODES),
            (MediaGenerationType.VIDEO, MediaGenerationMode.VIDEO_MODES),
        ):
            for current_mode in modes:
                if media_type and current_type != media_type:
                    continue
                if mode and current_mode != mode:
                    continue
                slots.append((current_type, current_mode))
        if not slots:
            raise StoryboardCliError('invalid_parameter', 'media_type/mode 组合无效')
        profiles = {}
        for current_type, current_mode in slots:
            profile = MediaGenerationPreferenceService.get_profile(
                user_id,
                world_id,
                MediaGenerationSurface.STORYBOARD_CLI,
                current_type,
                current_mode,
            )
            profiles[MediaGenerationPreferenceService.slot_key(current_type, current_mode)] = profile
        return {'success': True, 'profiles': profiles}

    def set_media_preference(
        self,
        user_id: int,
        world_id: int,
        *,
        media_type: str,
        mode: str,
        task_id: int,
    ) -> Dict[str, Any]:
        user_id = self._require_user_id(user_id)
        self._ensure_world_for_user(world_id, user_id)
        try:
            profile = MediaGenerationPreferenceService.save_profile(
                user_id,
                world_id,
                MediaGenerationSurface.STORYBOARD_CLI,
                media_type,
                mode,
                {'task_id': task_id},
            )
        except (MediaGenerationPreferenceError, ValueError) as exc:
            code = getattr(exc, 'code', 'invalid_parameter')
            raise StoryboardCliError(code, str(exc))
        return {
            'success': True,
            'slot': MediaGenerationPreferenceService.slot_key(media_type, mode),
            'profile': profile,
        }

    def list_worlds(
        self,
        user_id: int,
        *,
        page: int = 1,
        page_size: int = StoryboardAgentReadConstants.DEFAULT_PAGE_SIZE,
        keyword: Optional[str] = None,
        include_full_story_outline: bool = False,
    ) -> Dict[str, Any]:
        user_id = self._require_user_id(user_id)
        result = WorldModel.list_by_user(
            user_id=user_id,
            page=self._normalize_page(page),
            page_size=self._normalize_page_size(page_size),
            order_by="update_time",
            order_direction="DESC",
            keyword=keyword,
        )
        result = self._filter_page_by_user(result, user_id)
        result["data"] = [
            self._world_payload(item, include_full_story_outline=include_full_story_outline)
            for item in result.get("data", [])
        ]
        return {"success": True, **result}

    def list_world_scripts(
        self,
        world_id: int,
        user_id: int,
        *,
        page: int = 1,
        page_size: int = StoryboardAgentReadConstants.DEFAULT_PAGE_SIZE,
        include_content: bool = False,
        include_full_story_outline: bool = False,
    ) -> Dict[str, Any]:
        user_id = self._require_user_id(user_id)
        world = self._ensure_world_for_user(world_id, user_id)
        result = ScriptModel.list_by_user(
            user_id=user_id,
            page=self._normalize_page(page),
            page_size=self._normalize_page_size(page_size),
            order_by="episode_number",
            order_direction="ASC",
            world_id=int(world_id),
        )
        data = result.get("data") or []
        original_count = len(data)
        result["data"] = [
            self._script_payload(item, include_content=include_content)
            for item in data
            if self._record_belongs_to_user(item, user_id)
        ]
        if len(result["data"]) != original_count:
            result["total"] = len(result["data"])
        return {
            "success": True,
            "world": self._world_payload(world, include_full_story_outline=include_full_story_outline),
            **result,
        }

    def get_script(self, script_id: int, user_id: int) -> Dict[str, Any]:
        user_id = self._require_user_id(user_id)
        script = self._ensure_script_for_user(script_id, user_id)
        return {"success": True, "script": self._script_payload(_to_dict(script), include_content=True)}

    def list_world_characters(
        self,
        world_id: int,
        user_id: int,
        *,
        page: int = 1,
        page_size: int = StoryboardAgentReadConstants.DEFAULT_PAGE_SIZE,
        keyword: Optional[str] = None,
        include_full_story_outline: bool = False,
    ) -> Dict[str, Any]:
        user_id = self._require_user_id(user_id)
        world = self._ensure_world_for_user(world_id, user_id)
        result = CharacterModel.list_by_world(
            int(world_id),
            page=self._normalize_page(page),
            page_size=self._normalize_page_size(page_size),
            order_by="name",
            order_direction="ASC",
            keyword=keyword,
        )
        return {
            "success": True,
            "world": self._world_payload(world, include_full_story_outline=include_full_story_outline),
            **self._filter_page_by_user(result, user_id),
        }

    def list_world_locations(
        self,
        world_id: int,
        user_id: int,
        *,
        page: int = 1,
        page_size: int = StoryboardAgentReadConstants.DEFAULT_PAGE_SIZE,
        keyword: Optional[str] = None,
        include_full_story_outline: bool = False,
    ) -> Dict[str, Any]:
        user_id = self._require_user_id(user_id)
        world = self._ensure_world_for_user(world_id, user_id)
        result = LocationModel.list_by_world(
            int(world_id),
            page=self._normalize_page(page),
            page_size=self._normalize_page_size(page_size),
            order_by="name",
            order_direction="ASC",
            keyword=keyword,
        )
        return {
            "success": True,
            "world": self._world_payload(world, include_full_story_outline=include_full_story_outline),
            **self._filter_page_by_user(result, user_id),
        }

    def list_world_props(
        self,
        world_id: int,
        user_id: int,
        *,
        page: int = 1,
        page_size: int = StoryboardAgentReadConstants.DEFAULT_PAGE_SIZE,
        keyword: Optional[str] = None,
        include_full_story_outline: bool = False,
    ) -> Dict[str, Any]:
        user_id = self._require_user_id(user_id)
        world = self._ensure_world_for_user(world_id, user_id)
        result = PropsModel.list_by_world(
            int(world_id),
            page=self._normalize_page(page),
            page_size=self._normalize_page_size(page_size),
            keyword=keyword,
            order_by="name",
            order_direction="ASC",
        )
        return {
            "success": True,
            "world": self._world_payload(world, include_full_story_outline=include_full_story_outline),
            **self._filter_page_by_user(result, user_id),
        }

    def world_context(
        self,
        world_id: int,
        user_id: int,
        *,
        page_size: int = StoryboardAgentReadConstants.DEFAULT_WORLD_CONTEXT_PAGE_SIZE,
        include_script_content: bool = False,
        include_full_story_outline: bool = False,
    ) -> Dict[str, Any]:
        user_id = self._require_user_id(user_id)
        world = self._ensure_world_for_user(world_id, user_id)
        page_size = self._normalize_page_size(page_size)
        scripts = self.list_world_scripts(
            world_id=int(world_id),
            user_id=user_id,
            page=1,
            page_size=page_size,
            include_content=include_script_content,
            include_full_story_outline=include_full_story_outline,
        )
        characters = self.list_world_characters(
            int(world_id),
            user_id,
            page=1,
            page_size=page_size,
            include_full_story_outline=include_full_story_outline,
        )
        locations = self.list_world_locations(
            int(world_id),
            user_id,
            page=1,
            page_size=page_size,
            include_full_story_outline=include_full_story_outline,
        )
        props = self.list_world_props(
            int(world_id),
            user_id,
            page=1,
            page_size=page_size,
            include_full_story_outline=include_full_story_outline,
        )
        return {
            "success": True,
            "world": self._world_payload(world, include_full_story_outline=include_full_story_outline),
            "scripts": self._page_summary(scripts),
            "characters": self._page_summary(characters),
            "locations": self._page_summary(locations),
            "props": self._page_summary(props),
        }

    def create_storyboard_from_script(
        self,
        script_id: int,
        user_id: int,
        *,
        title: Optional[str] = None,
        workflow_id: Optional[int] = None,
        version: int = 1,
        model: Optional[Any] = None,
        model_id: Optional[int] = None,
        vendor_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        user_id = self._require_user_id(user_id)
        script = self._ensure_script_for_user(script_id, user_id)

        world_id = _get_field(script, "world_id")
        if not world_id:
            raise StoryboardCliError("script_missing_world", f"script has no world_id: {script_id}")

        episode_number = int(_get_field(script, "episode_number") or 1)
        explicit_model = any(value not in (None, "") for value in (model, model_id, vendor_id))
        preference_warning = None
        preference_saved = None
        existing = StoryboardModel.get_by_user_world_episode(int(user_id), int(world_id), episode_number)
        if existing:
            existing_script_id = _get_field(existing, "script_id")
            if existing_script_id and int(existing_script_id) != int(script_id):
                raise StoryboardCliError(
                    "storyboard_exists_with_other_script",
                    "storyboard already exists for this user/world/episode with another script",
                    payload={
                        "storyboard_id": _get_field(existing, "id"),
                        "existing_script_id": existing_script_id,
                        "script_id": int(script_id),
                    },
                )
            if not existing_script_id:
                StoryboardModel.update(int(_get_field(existing, "id")), script_id=int(script_id))
                existing = StoryboardModel.get_by_id(int(_get_field(existing, "id"))) or existing
            existing_config = self._storyboard_config(existing)
            existing_selection = self._normalize_script_split_model_selection(
                existing_config.get("selectedScriptSplitLlmModel")
            )
            selection = None
            if explicit_model:
                selection = self._normalize_script_split_model_selection(
                    model, model_id=model_id, vendor_id=vendor_id
                )
            elif existing_selection:
                selection = existing_selection
            else:
                selection, preference_warning = self._world_script_split_model_preference(
                    int(user_id), int(world_id)
                )

            if explicit_model or not existing_selection:
                existing_config["selectedScriptSplitLlmModel"] = selection
                StoryboardModel.update(
                    int(_get_field(existing, "id")), config_json=existing_config
                )
            if explicit_model:
                preference_saved, preference_warning = self._save_world_script_split_model_preference(
                    int(user_id), int(world_id), selection
                )

            result = {
                "success": True,
                "storyboard_id": int(_get_field(existing, "id")),
                "script_id": int(script_id),
                "created": False,
                "storyboard": _to_dict(existing),
            }
            if preference_saved is not None:
                result["preference_saved"] = preference_saved
            if preference_warning:
                result["warning"] = preference_warning
            return result

        selection, preference_warning = self._world_script_split_model_preference(
            int(user_id), int(world_id)
        )
        if explicit_model:
            selection = self._normalize_script_split_model_selection(
                model, model_id=model_id, vendor_id=vendor_id
            )

        # 画幅：从同世界已有集继承（优先第 1 集），再兜底 16:9。
        # ⚠️ style / style_reference_image / workflow_ratio
        # 均不从命令入参获取——前两者由 StoryboardModel.create 内部从世界表
        # 继承（world.visual_style），保证同世界画风一致。
        # 构图倾向（composition_preference）2026-12-08 起不再继承、不再进提示词。
        ratio_resolver = getattr(StoryboardModel, 'resolve_inherited_workflow_ratio', None)
        inherited = (
            ratio_resolver(int(user_id), int(world_id))
            if callable(ratio_resolver)
            else None
        ) or {}
        effective_ratio = (str(inherited.get("workflow_ratio") or "").strip() or None) or "16:9"

        storyboard_id = StoryboardModel.create(
            user_id=int(user_id),
            world_id=int(world_id),
            episode_number=episode_number,
            workflow_id=workflow_id,
            script_id=int(script_id),
            title=title if title is not None else (_get_field(script, "title") or ""),
            workflow_ratio=effective_ratio,
            version=version,
            config_json={"selectedScriptSplitLlmModel": selection},
        )
        if explicit_model:
            preference_saved, preference_warning = self._save_world_script_split_model_preference(
                int(user_id), int(world_id), selection
            )
        storyboard = StoryboardModel.get_by_id(int(storyboard_id))
        result = {
            "success": True,
            "storyboard_id": int(storyboard_id),
            "script_id": int(script_id),
            "created": True,
            "storyboard": _to_dict(storyboard) if storyboard else {"id": int(storyboard_id)},
        }
        if preference_saved is not None:
            result["preference_saved"] = preference_saved
        if preference_warning:
            result["warning"] = preference_warning
        return result

    def delete_storyboard(self, storyboard_id: int, user_id: int) -> Dict[str, Any]:
        """删除故事板及全部分镜（CASCADE，破坏性操作）。

        访问校验与 web 路由 DELETE /api/storyboard/{id} 同口径：
        get_by_id → 404 兜底 → ensure_resource_access(Action.DELETE，仅创建者) →
        StoryboardModel.delete。scene 表对 storyboard 有 FK ON DELETE CASCADE，
        分镜及其素材/审查结论随板删除；script_id 无 FK，无需 unlink（那是删剧本的路径）。
        ensure_resource_access 抛的是 fastapi HTTPException，这里转成
        StoryboardCliError("forbidden")，CLI/命令面拿统一错误信封。
        """
        storyboard = StoryboardModel.get_by_id(int(storyboard_id))
        if not storyboard:
            raise StoryboardCliError("not_found", f"storyboard not found: {storyboard_id}")
        try:
            ensure_resource_access(storyboard, int(user_id), Action.DELETE, "故事板")
        except HTTPException as exc:
            raise StoryboardCliError("forbidden", str(getattr(exc, "detail", "") or exc))
        affected = StoryboardModel.delete(int(storyboard_id))
        return {
            "success": True,
            "storyboard_id": int(storyboard_id),
            "affected": int(affected),
            "message": "故事板及全部分镜已删除（CASCADE）",
        }

    def _three_shot_ref_item(
        self,
        prompt_json: Dict[str, Any],
        actor_colors_hash: Optional[str] = None,
    ) -> Optional[Dict[str, str]]:
        """scene 有 3D 空间代码且已上传新鲜机位截图时，返回构图参考图 item。

        截图由前端按后端下发的 actor_colors 染色、以 setCamera 机位渲染后上传。
        统一走 is_three_shot_ref_usable 新鲜度门（capture_ver、代码 hash、配色表
        hash、机位）：任一过期即返回 None，后端绝不把旧截图与当前颜色身份行混搭。
        缺截图（纯 CLI 直调/前端未就绪/重拍失败）不阻塞生图，降级纯文字指令；
        纯 CLI 3D 参考图的生成留后续专项 issue。
        """
        if not is_three_shot_ref_usable(prompt_json, actor_colors_hash=actor_colors_hash):
            if str((prompt_json or {}).get("three_shot_ref_image") or "").strip():
                logger.info(
                    "[three-shot] 跳过过期或配色不一致的机位截图: %s",
                    (prompt_json or {}).get("scene_id") or "",
                )
            return None
        url = str(prompt_json.get("three_shot_ref_image") or "").strip()
        return {
            "type": "3D空间构图",
            "name": "本镜机位视角",
            "url": _public_upload_url(url),
            "source_type": "three_shot",
        }

    def _chain_actor_character(self, world_id: Any, library_name: Optional[str]) -> Optional[Dict[str, Any]]:
        """按角色库全名取角色（dict）；未命中或查询失败返回 None，不抛错。"""
        if not library_name or world_id in (None, ""):
            return None
        try:
            character = CharacterModel.get_by_name(int(world_id), library_name)
        except Exception as exc:
            logger.warning(
                "[three-shot] 链上在画角色查询失败 name=%r world_id=%s err=%s",
                library_name, world_id, exc,
            )
            return None
        return _to_dict(character) if character else None

    def _chain_actor_supplement_block(
        self,
        reference_items: List[Dict[str, Any]],
        context: Dict[str, Any],
        *,
        world_id: Any,
        prompt_json: Dict[str, Any],
        scene_id: Any,
    ) -> str:
        """给「构图指令判在画、画面描述没提到」的链上角色补外观依据，返回提示词补充段。

        名单来自 scene_context（three_chain_frame_actors），按距机位由近到远。
        角色库查得到的：有可送出的参考图且本镜本来就送参考图时，参考图插到既有
        角色项之后（图例与外观锚点随之带出）；没有参考图的带角色库外观文本；
        查不到的只列名字——「不得画成人偶」禁则对它们同样生效。本镜原本没有
        参考图时不补图：补充不得把文生图翻成图生图（换模型与计费口径）。

        任何失败都不阻断生图（fail-open），返回空串即完全不改变原有提示词。
        """
        if not StoryboardFeatureFlags.THREE_CHAIN_ACTOR_SUPPLEMENT_ENABLED:
            return ""
        actors = list(context.get("three_chain_frame_actors") or [])
        if not actors:
            return ""
        try:
            allow_images = any(item.get("url") for item in reference_items)
            # 链上角色名与角色库全名可能只差一个间隔符（「约瑟夫·斯坦杰逊」vs
            # 「约瑟夫.斯坦杰逊」），按归一化名对上；参考图项用角色库全名，
            # 外观锚点才查得到。
            library_names: Dict[str, str] = {}
            for library_name in load_known_character_names(
                world_id, getattr(CharacterModel, "list_names_by_world", None)
            ):
                library_names.setdefault(normalize_entity_name(library_name), library_name)
            entries: List[Dict[str, Any]] = []
            items: List[Dict[str, Any]] = []
            for actor in actors:
                name = str((actor or {}).get("name") or "").strip()
                if not name:
                    continue
                entry: Dict[str, Any] = {"name": name}
                library_name = library_names.get(normalize_entity_name(name))
                character = self._chain_actor_character(world_id, library_name)
                if character:
                    item = (
                        build_chain_actor_reference_item(prompt_json, character, library_name)
                        if allow_images else None
                    )
                    public_url = _public_upload_url((item or {}).get("url"))
                    if item and public_url:
                        item["url"] = public_url
                        items.append(item)
                        entry["has_reference"] = True
                    if not entry.get("has_reference"):
                        entry["appearance"] = str(character.get("appearance") or "")
                entries.append(entry)
            insert_chain_actor_reference_items(reference_items, items)
            return build_chain_actor_supplement_block(entries)
        except Exception as exc:
            logger.warning(
                "[three-shot] scene=%s 链上在画角色外观补充失败（不阻断生图）: %s",
                scene_id, exc,
            )
            return ""

    def _apply_scene_photo_topview(
        self,
        reference_items: List[Dict[str, Any]],
        location: Optional[Dict[str, Any]],
        *,
        insert_at: int,
        scene_id: Any = None,
        auth_token: str = "",
    ) -> Dict[str, Any]:
        """把场景项换成「场景顶视图」（由场景默认照片 AI 生成），就地改 reference_items。

        顶视图就绪 → 场景项（默认照片 / 对面图）整项换成顶视图项，插到 insert_at
        （紧跟 3D 构图截图与鸟瞰之后、角色之前）；
        未就绪 / 失败 / 社区版 → **回退默认场景照片**（保持现状不阻断），同时
        fire-and-forget 触发一次后台生成——这样批量补图 / CLI / scheduler 等不走
        前端 ensure 链的入口也能自愈，且本次生图零阻塞。

        顶视图的 source_type 与 location 分键，后续门状态剪枝（只摘 location）
        不会误删它。

        返回 ``{"status": ready|fallback|skipped|disabled, ...}``：调用方据此把
        「回退默认照片」回传前端做可见提示——真机 2026-12-11 故事板 155 整批静默
        回退，门状态剪枝再把默认照片摘掉，用户完全不知道这次生图没有场景参考。
        """
        if not StoryboardFeatureFlags.SCENE_PHOTO_TOPVIEW_ENABLED:
            return {"status": "disabled"}
        location_id = ""
        if isinstance(location, dict):
            location_id = str(
                location.get("id")
                or location.get("db_id")
                or location.get("location_db_id")
                or ""
            ).strip()
        entry = find_usable_photo_topview(location) if location is not None else None
        topview_item = build_scene_photo_topview_item(location, entry)
        topview_url = _public_upload_url((topview_item or {}).get("url"))
        if not topview_item or not topview_url:
            # 回退：保留默认场景照片，并后台补一张顶视图（下次生图即可用上）。
            if not location_id:
                return {"status": "skipped"}
            triggered = True
            try:
                schedule_auto_generate_photo_top_view(
                    location_id, auth_token=auth_token
                )
            except Exception as exc:
                triggered = False
                logger.warning(
                    "[photo-topview] scene=%s 触发后台生成失败（不阻断生图）: %s",
                    scene_id, exc,
                )
            logger.warning(
                "[photo-topview] scene=%s location=%s 场景顶视图未就绪，本次回退默认场景照片"
                "（可能被门状态剪枝摘掉），后台生成%s",
                scene_id, location_id, "已触发" if triggered else "触发失败",
            )
            return {"status": "fallback", "location_id": location_id}
        # 场景项（默认照片 / 对面图）整项摘掉，换成顶视图项。
        reference_items[:] = [
            item for item in reference_items
            if item.get("source_type") != "location"
        ]
        reference_items.insert(insert_at, {
            "type": topview_item["type"],
            "source_type": topview_item["source_type"],
            "name": topview_item.get("name") or "",
            "label": (
                f"{topview_item['type']}：{topview_item['name']}"
                if topview_item.get("name") else topview_item["type"]
            ),
            "url": topview_url,
        })
        logger.info(
            "[photo-topview] scene=%s 场景项已替换为场景顶视图: %s",
            scene_id, topview_url,
        )
        return {"status": "ready", "location_id": location_id, "url": topview_url}

    def _apply_scene_wide(
        self,
        reference_items: List[Dict[str, Any]],
        location: Optional[Dict[str, Any]],
        *,
        scene_id: Any = None,
        auth_token: str = "",
        enabled_by_plate: bool = True,
    ) -> Dict[str, Any]:
        """叠加场景宽幅环境参考图（21:9 球面展开全景风格），就地改 reference_items。

        与顶视图不同：宽幅图**不替换**默认照片或顶视图，而是追加在顶视图项之后、
        角色/道具之前（只补陈设、材质、色调，布局仍归机位截图与入画清单管）。
        未就绪时不等待、不加图，fire-and-forget 触发一次后台生成（下次生图生效）；
        ``enabled_by_plate=False``（写实图降级）或社区版 disabled 时原样不动。
        """
        if not StoryboardFeatureFlags.SCENE_WIDE_REFERENCE_ENABLED or not enabled_by_plate:
            return {"status": "disabled"}
        location_id = ""
        if isinstance(location, dict):
            location_id = str(
                location.get("id")
                or location.get("db_id")
                or location.get("location_db_id")
                or ""
            ).strip()
        entry = find_usable_scene_wide(location) if location is not None else None
        wide_item = build_scene_wide_item(location, entry)
        wide_url = _public_upload_url((wide_item or {}).get("url"))
        if not wide_item or not wide_url:
            if not location_id:
                return {"status": "skipped"}
            try:
                schedule_auto_generate_scene_wide(location_id, auth_token=auth_token)
            except Exception as exc:
                logger.warning(
                    "[scene-wide] scene=%s 触发后台生成失败（不阻断生图）: %s",
                    scene_id, exc,
                )
            logger.info(
                "[scene-wide] scene=%s location=%s 宽幅环境图未就绪，本次不加宽幅图（后台生成已触发）",
                scene_id, location_id,
            )
            return {"status": "fallback", "location_id": location_id}

        topview_idx = next(
            (
                idx for idx, item in enumerate(reference_items)
                if item.get("source_type") == "scene_photo_top_view"
            ),
            None,
        )
        if topview_idx is not None:
            insert_at = topview_idx + 1
        else:
            insert_at = next(
                (
                    idx for idx, item in enumerate(reference_items)
                    if item.get("source_type") in ("character", "prop")
                ),
                len(reference_items),
            )
        reference_items.insert(insert_at, {
            "type": wide_item["type"],
            "source_type": wide_item["source_type"],
            "name": wide_item.get("name") or "",
            "label": (
                f"{wide_item['type']}：{wide_item['name']}"
                if wide_item.get("name") else wide_item["type"]
            ),
            "url": wide_url,
        })
        logger.info(
            "[scene-wide] scene=%s 已注入场景宽幅环境图: %s",
            scene_id, wide_url,
        )
        return {"status": "ready", "location_id": location_id, "url": wide_url}

    def scene_context(self, scene_id: int, user_id: Optional[int] = None) -> Dict[str, Any]:
        scene, storyboard = self._load_scene_pair(scene_id)
        prompt_json = _parse_json(_get_field(scene, "prompt_json"), {}) or {}
        video_config = _parse_json(_get_field(scene, "video_config_json"), {}) or {}
        dialogues = StoryboardDialogueModel.list_by_scene(int(scene_id)) or []

        world_id = _get_field(storyboard, "world_id")
        video_prompt_raw = _get_field(scene, "video_prompt") or ""
        # 角色参考以提示词【【名】】为真源：每个标记独立查世界库（含用户后加的新引用）。
        # 对白角色仍合并进 characters 供上下文展示，但不单独扩展参考图。
        prompt_characters, missing_characters = self._resolve_prompt_characters_ex(
            prompt_json, world_id, scene=scene, video_prompt=video_prompt_raw
        )
        characters = self._merge_named_items(
            self._load_dialogue_characters(dialogues),
            prompt_characters,
        )
        location = self._resolve_location(prompt_json)
        props = self._resolve_props(prompt_json, world_id, scene=scene)
        selected_assets = self._selected_assets(scene)

        # 构图指令（3D 空间真源，2026-11-03）：three_scene_code 链重放出最终
        # 站位 + 本镜机位，翻译成文字构图指令——生图构图与 3D 空间一致性的
        # 根因修复（拆分 LLM 的 scene_desc 与 three_scene_code 构图表述互不
        # 同步，真实素材「文字双手微距 vs 3D 全身站位+怼腿机位 0.9m」）。
        composition_directive = None
        # 构图指令判在画、画面描述却没提到的链上角色：生图时给它们补外观依据
        # （generate_image._chain_actor_supplement_block）。这里只算名单不查库，
        # 视频链路不消费，零额外开销。
        chain_frame_actors: List[Dict[str, Any]] = []
        # 绑定 GLB 的场景的「3D 场景平面图」参考图项（plan_figure.py）；未绑定 / 画不出来为 None，
        # generate_image 那里回退到前端鸟瞰图。
        shot_plan_item: Optional[Dict[str, str]] = None
        # 后端唯一人偶颜色表（community 纯函数计算，不走 Provider）：下发给前端染色，
        # 同时供后端提示词写颜色身份行，颜色真源只有这一份。
        actor_colors_hash: Optional[str] = None
        actor_prompt_colors: Dict[str, str] = {}
        three_code = str(prompt_json.get("three_scene_code") or "").strip()
        # 3D 构图指令是商业能力：无 Provider 时存量 three_scene_code 镜
        # 走普通参考图路径（构图指令留空），普通生图行为不变。
        if three_code and _spatial_provider_available():
            try:
                storyboard_id_int = int(_get_field(storyboard, "id") or 0)
                scene_sort = float(_get_field(scene, "sort_order") or 0)
                ordered = StoryboardSceneModel.list_by_storyboard(storyboard_id_int) or []
                try:
                    palette_info = compute_storyboard_actor_palette(
                        ordered, make_location_world_code_resolver(),
                    )
                    actor_colors_hash = palette_info["hash"]
                    actor_prompt_colors = palette_info["prompt_colors"]
                except Exception:
                    actor_colors_hash = ""
                    actor_prompt_colors = {}
                    logger.warning(
                        "[three-shot] scene=%s 后端颜色表计算失败（本镜跳过机位截图与颜色行）",
                        scene_id, exc_info=True,
                    )
                chain_codes = _compose_location_chain_for_scene(
                    scene, prompt_json, scene_sort, ordered,
                )
                # 落库 setCamera 是机位唯一真源。取景守卫只在拆分落库前跑一次，
                # 这里不再重摆机位——否则 3D 截图按落库机位渲染，文字指令却按
                # 守卫后的机位投影，生图模型收到两个矛盾机位。
                # tan_h 只做投影归一化：本镜机位 fov + 画幅宽高比 → 水平视半角
                # tan。漏传会退化为保守绝对角度阈值（0.3≈17°），远机位下多人
                # 的横向偏差全部落入「画面中央」，左右排布信号整条丢失（真机
                # 案例 2026-11-16 分镜2：4.5m 机位三人全标中央，成图王小胖
                # 跑到画面右侧；传入后投影与 3D 截图逐人一致）。
                directive_aspect = aspect_from_ratio(
                    str(_get_field(storyboard, "workflow_ratio") or "")
                )
                directive_camera = parse_three_code(three_code or "")["camera"]
                directive_tan_h = (
                    tan_h_from(directive_camera.get("fov"), directive_aspect)
                    if directive_camera else None
                )
                # 会传 3D 机位截图（three_shot_ref_image）的镜追加「站位身份
                # 标识」行，把人偶颜色和画面方位绑在一起。颜色行必须以截图
                # 实际存在为前提——CLI 批量生成时前端未截图，参考图里没有
                # 彩色人偶，「附加参考图中的彩色人偶」会变成无锚点的误导信号
                # （真机 2026-11-16：auto-generate 全 21 镜带了无锚点颜色行）。
                # 颜色身份行必须与实际传入的 3D 截图一致：过期截图被
                # _three_shot_ref_item 跳过时，也不能再提「附加参考图中的人偶」。
                three_shot_usable = bool(self._three_shot_ref_item(
                    prompt_json, actor_colors_hash=actor_colors_hash,
                ))
                actor_color_names = actor_prompt_colors if three_shot_usable else None
                actor_visibility = resolve_three_shot_actor_visibility(
                    prompt_json, aspect=directive_aspect,
                )
                scene_text_for_doors = " ".join(
                    str(prompt_json.get(key) or "")
                    for key in ("opening_frame_description", "scene_detail", "scene_desc")
                )
                if SpatialPromptConstants.SPATIAL_PROMPT_ENABLED:
                    # 门/窗开闭改由 spatial_prompt 声明（P5 词表通道处置：叙事
                    # 不再写门窗状态）——开/关词检测把空间提示词并入。
                    scene_text_for_doors = " ".join(
                        [scene_text_for_doors, str(prompt_json.get("spatial_prompt") or "")]
                    )
                # 绑定 GLB 的场景带上 GLB 物体盒：【机位朝向与背景】段里追加「本镜入画
                # 清单」（不该有的大件、立柱与门洞）。复用上面已解析的场景行，不重复
                # 查库；未绑定 GLB 时为 None，指令不变。
                glb_boxes = load_location_glb_boxes(location)
                composition_directive, chain_actors, chain_camera = build_directive_for_scene(
                    three_code, chain_codes, tan_h=directive_tan_h,
                    include_color_identity=three_shot_usable,
                    actor_visibility=actor_visibility,
                    actor_color_names=actor_color_names,
                    scene_text=scene_text_for_doors,
                    aspect=directive_aspect,
                    glb_boxes=glb_boxes,
                )
                # 绑定 GLB 的场景：前端鸟瞰图是按布景世界渲染的，没有布景世界时几乎空白。
                # 生图改注入后端按同一份 GLB 物体盒画的「3D 场景平面图」，顶替鸟瞰图位。
                shot_plan_item = build_shot_plan_item(
                    location, three_code, chain_codes, directive_aspect, glb_boxes=glb_boxes,
                )
                if StoryboardFeatureFlags.THREE_CHAIN_ACTOR_SUPPLEMENT_ENABLED:
                    # 名单只是外观补充的输入：算不出来就不补，绝不能连带丢掉
                    # 已经算好的构图指令。
                    try:
                        chain_frame_actors = chain_frame_actors_to_supplement(
                            composition_directive, chain_actors, chain_camera,
                            prompt_json=prompt_json,
                            video_prompt=video_prompt_raw,
                        )
                    except Exception as exc:
                        logger.warning(
                            "[three-shot] scene=%s 链上在画角色名单计算失败（不补，不影响构图指令）: %s",
                            scene_id, exc,
                        )
            except (TypeError, ValueError, RuntimeError):
                # RuntimeError 兜住 enterprise_only/许可证未放行（fail-open）
                composition_directive = None
                chain_frame_actors = []

        image_prompt = self._compose_image_prompt(
            scene, storyboard, prompt_json, characters, location, props,
            composition_directive=composition_directive,
        )
        video_prompt = video_prompt_raw or image_prompt
        reference_image_items = self._collect_reference_image_items(
            prompt_json,
            video_prompt,
            characters,
            location,
            props,
            world_id=world_id,
        )
        reference_images = reference_urls(reference_image_items)

        # 提示词标记了【【角色】】但参考图未生效的名单（供前端可见提示，
        # 不再静默降级）：区分"未入库"与"在库但缺参考图"两种原因。
        tagged_character_names = _dedupe(
            list(extract_storyboard_reference_names(
                prompt_json,
                video_prompt,
                known_character_names=load_known_character_names(
                    world_id, getattr(CharacterModel, "list_names_by_world", None)
                ) or [str(item.get("name") or "") for item in characters if isinstance(item, dict)],
            ).get("characters") or [])
        )
        characters_with_reference = {
            str(item.get("name") or "").strip()
            for item in reference_image_items
            if item.get("source_type") == "character"
        }
        characters_without_reference = [
            name for name in tagged_character_names
            if name not in characters_with_reference and name not in set(missing_characters)
        ]

        return {
            "success": True,
            "scene": _to_dict(scene),
            "storyboard": _to_dict(storyboard),
            # 构图倾向 2026-12-08 起下线：不再进 storyboard 接口响应，但提示词层
            # 仍要它作为「回滚开关」的取值来源（老库数据仍在 DB 列里）。
            "composition_preference": _get_field(storyboard, "composition_preference"),
            "dialogues": dialogues,
            "characters": characters,
            "location": location,
            "props": props,
            "prompt_json": prompt_json,
            "video_config_json": video_config,
            "image_prompt": image_prompt,
            # 构图指令原文（未拼进 image_prompt 的调用方提示词由 generate_image
            # 用它补齐，见 ensure_composition_directive）：智能体聊天生图也按它
            # 在工具层注入，任何入口的最终提示词都带同一份机位投影。
            "composition_directive": composition_directive,
            # 「3D 场景平面图」参考图项（仅绑定 GLB 的场景有）：generate_image 用它顶替鸟瞰图位。
            "shot_plan_item": shot_plan_item,
            # 构图指令判在画、画面描述却没提到的链上角色
            # [{name, distance}]——只给图片链路补外观依据用，参考图清单不含它们。
            "three_chain_frame_actors": chain_frame_actors,
            "video_prompt": video_prompt,
            "selected_assets": selected_assets,
            "reference_images": reference_images,
            "reference_image_items": reference_image_items,
            "missing_characters": missing_characters,
            "characters_without_reference": characters_without_reference,
            # 3D 一致性审查预判（与 shot_conformity 模块字段同名）：
            # has_three_scene_code=False → 审查不受理（reason=not_eligible）；
            # code 有而截图无 → 批次生图后会自动审查，但降级为纯文字判断
            # （无机位截图，机位与站位把握有限，confidence 不会为 high）。
            "has_three_scene_code": bool(three_code),
            "has_three_ref": bool(str(prompt_json.get("three_shot_ref_image") or "").strip()),
            # 后端唯一颜色表的版本 hash 与提示词色名映射（审查 build_review_inputs 复用）
            "actor_colors_hash": actor_colors_hash,
            "actor_prompt_colors": actor_prompt_colors,
            "user_id": user_id,
        }

    def generate_image(
        self,
        scene_id: int,
        user_id: int,
        *,
        auth_token: str = "",
        mode: str = "auto",
        asset_type: str = "first_frame",
        prompt: Optional[str] = None,
        source_image: Optional[str] = None,
        ratio: Optional[str] = None,
        image_size: Optional[str] = None,
        count: int = 1,
        sequence_mode: Optional[str] = None,
        force_bypass: bool = False,
        select_result: bool = False,
        task_type: Optional[int] = None,
        generation_snapshots: Optional[Dict[str, Dict[str, Any]]] = None,
        preference_surface: str = MediaGenerationSurface.STORYBOARD_CLI,
        suppress_scene_plate: bool = False,
        plate_isolation_meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if mode not in VALID_IMAGE_MODES:
            raise StoryboardCliError("invalid_mode", f"invalid image mode: {mode}")
        if asset_type not in IMAGE_ASSET_TYPES:
            raise StoryboardCliError("invalid_asset_type", "image asset_type must be first_frame or last_frame")

        context = self.scene_context(scene_id, user_id=user_id)
        storyboard = context["storyboard"]
        world_id = str(storyboard.get("world_id") or "")
        # 构图指令（机位投影，画面左右的唯一真源）任何入口都不能被调用方提示词
        # 覆盖：调用方传了 prompt 时把构图指令拼在它前面，而不是整份丢弃
        # （真机 2026-12-10 故事板144分镜3：UI 直填生图丢了构图指令，成图左右
        # 与 3D 机位相反）。不传 prompt 时 image_prompt 已含构图指令，原样用。
        prompt_text = (
            ensure_composition_directive(prompt, context.get("composition_directive"))
            if prompt else context["image_prompt"]
        )
        ratio_value = ratio or storyboard.get("workflow_ratio") or "16:9"
        reference_items = list(context.get("reference_image_items") or [])
        prompt_json = context.get("prompt_json") or {}
        # 已有场景库照片就直接用，不再另生成去掉人的空镜。
        # 分镜上已存的 scene_background_plate 也不再顶替场景库照片。
        # 3D 机位截图只进图片链路，不进 scene_context（视频 multi_reference 不收这张人偶图）。
        # 有截图时插在参考图首位，场景库照片留在后面。图例为「图1是3D空间构图」。
        # 文字构图指令与这两张图一起用：不传 prompt 时已在 image_prompt 里，
        # 传了 prompt 时已由上面的 ensure_composition_directive 补在最前面。
        three_ref = self._three_shot_ref_item(
            prompt_json, actor_colors_hash=context.get("actor_colors_hash"),
        )
        if three_ref:
            reference_items = [
                item for item in reference_items
                if item.get("source_type") != SPATIAL_REFERENCE_SOURCE_TYPE
            ]
            reference_items.insert(0, three_ref)
        # 3D 俯视鸟瞰图（prompt_json.shot_top_view_image）：2026-12-07 起**全镜必传**
        # （不再只在 |Δ|≥90° 对面图镜注入）。独立于 plate_override，与 three_ref 同级。
        # 注入序 = [3D构图截图, 鸟瞰, 场景顶视图/场景照片, 角色, 道具]。
        # 「绿点=本镜机位」的语义由 SHOT_TOP_VIEW_USAGE_NOTE 常驻说明段传达。
        # 绑定 GLB 的场景（2026-12-19）：鸟瞰图位改放后端画的「3D 场景平面图」（scene_context
        # 已备好；前端鸟瞰图在这类场景里几乎空白），语义由 SHOT_PLAN_USAGE_NOTE 传达。
        # 未绑定 GLB 的场景、或平面图画不出来，照旧用鸟瞰图。
        plan_item = context.get("shot_plan_item") or None
        insert_at = 1 if three_ref else 0
        if StoryboardFeatureFlags.SHOT_TOP_VIEW_ALWAYS_INJECT:
            shot_top_item = plan_item or build_shot_top_view_item(prompt_json)
            shot_top_url = _public_upload_url((shot_top_item or {}).get("url"))
            if shot_top_item and shot_top_url:
                reference_items.insert(insert_at, {
                    "type": shot_top_item["type"],
                    "source_type": shot_top_item["source_type"],
                    "name": "",
                    "label": shot_top_item["type"],
                    "url": shot_top_url,
                })
                insert_at += 1
        # 对面图镜（|Δ|≥90°）机位隔离注入（路线A，2026-11-21 拍板，见
        # docs/storyboard/scene_plate_angle_cache.md 计划变更）。
        # 2026-12-07 起默认停用（SCENE_PLATE_INJECTION_ENABLED=False）：鸟瞰改为
        # 全镜必传、场景项改传「场景顶视图」，对面图不再是必需的机位补偿信号。
        # 代码与 DB 资产全部保留，置 True 即回滚到旧行为。
        isolation_prompt = ""
        plate_override = (
            None
            if (suppress_scene_plate or not StoryboardFeatureFlags.SCENE_PLATE_INJECTION_ENABLED)
            else resolve_scene_plate_override(prompt_json, context.get("location"))
        )
        if plate_override:
            plate_idx = next(
                (idx for idx, item in enumerate(reference_items) if item.get("source_type") == "location"),
                None,
            )
            if plate_idx is not None:
                plate_item = reference_items.pop(plate_idx)
                if not StoryboardFeatureFlags.SHOT_TOP_VIEW_ALWAYS_INJECT:
                    # 旧口径回滚：鸟瞰仍只在对面图镜注入，且排在对面图之前。
                    shot_top_item = plan_item or build_shot_top_view_item(prompt_json)
                    shot_top_url = _public_upload_url((shot_top_item or {}).get("url"))
                    if shot_top_item and shot_top_url:
                        reference_items.insert(insert_at, {
                            "type": shot_top_item["type"],
                            "source_type": shot_top_item["source_type"],
                            "name": "",
                            "label": shot_top_item["type"],
                            "url": shot_top_url,
                        })
                        insert_at += 1
                reference_items.insert(insert_at, plate_item)
                isolation_prompt = str(plate_override.get("isolation_prompt") or "")
        elif suppress_scene_plate:
            # 降级重生成的"写实图不传"含默认场景库照片（handoff §3 降级路线：
            # 仅保留本镜3D截图 + 角色/道具 + 场景材质文字），把场景项整项摘除。
            # 宽幅环境图也是平视写实照片，一并摘除。
            reference_items = [
                item for item in reference_items
                if item.get("source_type") not in ("location", SCENE_WIDE_SOURCE_TYPE)
            ]
        # 场景顶视图（由场景默认照片 AI 生成）替代默认照片作为场景项参考：
        # 顶视图就绪 → 场景项换成顶视图（默认照片不再传）；未就绪/失败 → 回退默认
        # 照片并 fire-and-forget 触发一次后台生成（本次不阻塞，批量/CLI 入口也自愈）。
        # 顶视图的 source_type 与 location 分键，不受下面的门状态剪枝影响。
        photo_topview_state = self._apply_scene_photo_topview(
            reference_items,
            context.get("location"),
            insert_at=insert_at,
            scene_id=scene_id,
            auth_token=auth_token,
        )
        # 场景宽幅环境图叠加在顶视图之后（只补陈设/材质/色调，不代表本镜视角）。
        # 未就绪时不加图、不阻塞，触发后台补建；suppress_scene_plate 时不注入。
        scene_wide_state = self._apply_scene_wide(
            reference_items,
            context.get("location"),
            scene_id=scene_id,
            auth_token=auth_token,
            enabled_by_plate=not suppress_scene_plate,
        )
        # 门状态冲突隔离：3D 几何已高置信判定门关闭，而场景默认照片可能是
        # 另一时刻的敞开状态。实测即使文字明确「保持关闭」，GPT Image 仍会
        # 照抄照片里的开门（2026-12-03 分镜1 两次复现）。有 3D 截图时直接
        # 不把 location 写实图交给模型，保留 3D 构图 + 角色/道具图与文字；
        # 对面图/场景 plate 同属 location 项，一并移除，避免换张图继续带偏。
        # 宽幅环境图同为平视照片，也一并摘除；场景顶视图（俯视布局图，无平视
        # 视角误导风险）豁免剪枝。
        scene_prompt_text = str(context.get("image_prompt") or "")
        structure_fact = COMPOSITION_SPACE_STRUCTURE_MARKER in scene_prompt_text
        door_fact = COMPOSITION_DOOR_STATE_MARKER in scene_prompt_text
        if three_ref and (structure_fact or door_fact) and not suppress_scene_plate:
            before_count = len(reference_items)
            reference_items = [
                item for item in reference_items
                if item.get("source_type") not in ("location", SCENE_WIDE_SOURCE_TYPE)
            ]
            if len(reference_items) != before_count:
                hard_rules = []
                if structure_fact:
                    hard_rules.append("不得新增 3D 中不存在的拐角、岔路、墙体转折或门洞")
                if door_fact:
                    hard_rules.append("门必须保持关闭、门板完整封住门洞")
                prompt_text = str(prompt_text or "").rstrip() + (
                    "\n【本镜硬约束】" + "；".join(hard_rules)
                    + "；不得根据任何参考照片改变空间结构或门的开闭状态。"
                )
                logger.info(
                    "[three-shot] scene=%s 检测到结构/门状态事实，已移除冲突的场景写实参考图（%d→%d 张）",
                    scene_id, before_count, len(reference_items),
                )
        # 链上在画角色外观补充（止血）：构图指令要求在画、描述却没提到的角色，
        # 有角色库参考图的带图，没有的带外观文本，并追加「不得画成人偶」禁则。
        # 只进图片链路：共享 scene_context 的参考图清单不变（视频不收）。
        chain_actor_block = self._chain_actor_supplement_block(
            reference_items, context,
            world_id=world_id, prompt_json=prompt_json, scene_id=scene_id,
        )
        # 参考图上限（IMAGE_EDIT_MAX_REFERENCE_IMAGES，下游按序截断）：超限时
        # 宽幅环境图作为第一个被丢弃的项，优先保住机位、顶视图、角色和道具图。
        max_ref_items = max(
            0, int(IMAGE_EDIT_MAX_REFERENCE_IMAGES) - (1 if source_image else 0)
        )
        if len(reference_items) > max_ref_items and has_scene_wide_item(reference_items):
            dropped_wide_count = len(reference_items)
            reference_items = [
                item for item in reference_items
                if item.get("source_type") != SCENE_WIDE_SOURCE_TYPE
            ]
            logger.info(
                "[scene-wide] scene=%s 参考图超限，优先摘除宽幅环境图（%d→%d 张）",
                scene_id, dropped_wide_count, len(reference_items),
            )
        reference_urls = [item["url"] for item in reference_items if item.get("url")]

        # 外部 location grid readiness check（Phase 6）：
        # 若当前 scene 引用的子场景 location.reference_image 缺失，按 sequence_mode 决定是否阻止：
        #   - quality（效果模式）：严格阻止，等待九宫格完成（缺图+无运行中任务也阻止，强制保证质量）
        #   - balanced/speed（均衡/速度模式）：仅在九宫格任务运行中时等待；缺图+无任务则放行走 t2i 兜底
        self._check_location_grid_readiness(context, sequence_mode=sequence_mode, force_bypass=force_bypass)

        if mode == "auto":
            mode = "image_edit" if reference_urls else "text_to_image"

        if not generation_snapshots:
            generation_snapshots = _build_cli_generation_snapshots(
                int(user_id),
                int(world_id),
                media_type=MediaGenerationType.IMAGE,
                modes=[mode],
                explicit_task_id=task_type,
                profile_values={'ratio': ratio_value},
                surface=preference_surface,
            )
        generation_snapshot = None
        if generation_snapshots:
            slot_key = MediaGenerationPreferenceService.slot_key(
                MediaGenerationType.IMAGE, mode
            )
            generation_snapshot = generation_snapshots.get(slot_key)
            if not generation_snapshot:
                raise StoryboardCliError(
                    'MODEL_MODE_UNSUPPORTED',
                    f'批次快照未锁定图片模式 {mode}',
                )

        from script_writer_core.mcp_tool import scoped_image_generation_snapshot
        with scoped_image_generation_snapshot(generation_snapshot):
            if mode == "text_to_image":
                prompt_text = append_chain_actor_supplement_block(prompt_text, chain_actor_block)
                prompt_text = append_limb_integrity_guard(append_single_frame_guard(
                    append_storyboard_visual_suffix(
                        prompt_text,
                        style=storyboard.get("style"),
                        composition_preference=context.get("composition_preference"),
                    )
                ))
                result = self.submitter.text_to_image(
                    user_id=str(user_id),
                    world_id=world_id,
                    auth_token=auth_token or "",
                    prompt=prompt_text,
                    aspect_ratio=ratio_value,
                    count=int(count or 1),
                    image_size=image_size,
                    task_type=(generation_snapshot or {}).get('task_id'),
                )
            else:
                image_urls = self._resolve_image_edit_urls(context, source_image, reference_urls)
                legend_items = self._with_source_image_legend(reference_items, context, source_image)
                # 角色外观锚点（防多人相似角色身份串味）：放在画面描述之后、参考图
                # 说明之前，图号与 legend_items 的 1-based 位置一致。锚点缺失/过期/
                # 单人镜头时返回空串，不影响原有提示词。
                anchor_block = build_anchor_block(
                    legend_items, world_id,
                    exclude_names=extract_offscreen_names(prompt_text),
                )
                if anchor_block:
                    prompt_text = f"{str(prompt_text or '').rstrip()}\n\n{anchor_block}"
                # 链上在画角色的外观补充紧随外观锚点、排在图例之前：同属「人物
                # 长什么样」，且紧挨着它引用的角色参考图图例。
                prompt_text = append_chain_actor_supplement_block(prompt_text, chain_actor_block)
                prompt_text = self._append_reference_prompt_suffix(
                    prompt_text,
                    legend_items,
                )
                if isolation_prompt:
                    # 机位隔离指令段放图例之后（图号引用与图例行对齐）、
                    # 视觉后缀之前——最高优先级声明，与任何上文矛盾时以本段为准。
                    prompt_text = f"{prompt_text}\n\n{isolation_prompt}"
                prompt_text = append_limb_integrity_guard(append_single_frame_guard(
                    append_storyboard_visual_suffix(
                        prompt_text,
                        style=storyboard.get("style"),
                        composition_preference=context.get("composition_preference"),
                    )
                ))
                result = self.submitter.image_edit(
                    user_id=str(user_id),
                    world_id=world_id,
                    auth_token=auth_token or "",
                    prompt=prompt_text,
                    image_url=",".join(image_urls),
                    aspect_ratio=ratio_value,
                    count=int(count or 1),
                    image_size=image_size,
                    task_type=(generation_snapshot or {}).get('task_id'),
                )

        submission = self._finalize_submission(
            scene_id=scene_id,
            user_id=user_id,
            asset_type=asset_type,
            mode=mode,
            result=result,
            reference_images=reference_urls if mode == "image_edit" else [],
            select_result=select_result,
        )
        # 对面图机位隔离镜：把自检元数据（点名清单/attempt/是否降级）盖进
        # ai_tools.extra_config.plate_isolation——VL 自检
        # （plate_isolation_check）轮询/批次完成时读同一键判定并回写 verdict，
        # 后端自有字段无前端写竞争，verdict 存在即幂等短路。
        # 首次提交自动盖章 attempt=1（meta 未传）；重试/降级路径经
        # plate_isolation_meta 覆盖 attempt 与 suppress 标记。
        if plate_override and asset_type == "first_frame" and submission.get("project_ids"):
            isolation_meta = dict(plate_isolation_meta) if plate_isolation_meta else {
                "attempt": 1, "plate_suppressed": False,
            }
            # 自检判定清单用 check_entities（真机校准：吊顶类/同款孪生豁免后的
            # "出现即照抄证据"子集）；空则整镜跳过自检（_stamp 内部兜底）
            check_entities = plate_override.get("check_entities")
            if check_entities is None:
                check_entities = plate_override.get("entities") or []
            self._stamp_plate_isolation_meta(
                submission["project_ids"],
                entities=list(check_entities),
                meta=isolation_meta,
            )
        # 参考图未生效名单回传前端做可见提示（未入库/缺参考图不再静默降级）
        if context.get("missing_characters"):
            submission["missing_characters"] = list(context["missing_characters"])
        if context.get("characters_without_reference"):
            submission["characters_without_reference"] = list(context["characters_without_reference"])
        # 场景顶视图未就绪（本次回退默认场景照片）同样回传，不再静默降级
        if photo_topview_state.get("status") == "fallback":
            submission["scene_photo_topview"] = photo_topview_state
        if scene_wide_state.get("status") == "fallback":
            submission["scene_photo_wide"] = scene_wide_state
        return submission

    def generate_video(
        self,
        scene_id: int,
        user_id: int,
        *,
        auth_token: str = "",
        mode: str = "image_to_video",
        prompt: Optional[str] = None,
        ratio: Optional[str] = None,
        duration_seconds: Optional[int] = None,
        count: int = 1,
        image_mode: str = "first_last_frame",
        image_urls: Optional[str] = None,
        extra_image_urls: Optional[Sequence[str]] = None,
        video_urls: Optional[str] = None,
        audio_urls: Optional[str] = None,
        task_type: Optional[int] = None,
        generation_snapshots: Optional[Dict[str, Dict[str, Any]]] = None,
        preference_surface: str = MediaGenerationSurface.STORYBOARD_CLI,
        resolution: Optional[str] = None,
        enable_face_mask: bool = False,
        frame_first_url: Any = _FRAME_URL_UNSET,
        frame_last_url: Any = _FRAME_URL_UNSET,
    ) -> Dict[str, Any]:
        if mode not in VALID_VIDEO_MODES:
            raise StoryboardCliError("invalid_mode", f"invalid video mode: {mode}")

        context = self.scene_context(scene_id, user_id=user_id)
        scene = context["scene"]
        storyboard = context["storyboard"]
        video_type = str(scene.get("video_type") or SceneVideoType.VIDEO)

        # 对口型：固定 MiniMax H3，统一编排 + 按 clamp 后时长扣费。
        # 忽略调用方传入的 prompt / duration / ratio（以服务端规划为准）。
        if video_type == SceneVideoType.DIGITAL_HUMAN:
            from services.storyboard_digital_human_service import (
                StoryboardDigitalHumanError,
                deduct_computing_power_sync,
                compute_digital_human_power,
                orchestrate_digital_human_generation,
                submit_digital_human_plan,
            )
            # CLI 必须携带可用 auth_token；缺少计费身份时拒绝提交，不再免费建单。
            normalized_token = str(auth_token or "").strip()
            if not normalized_token:
                raise StoryboardCliError(
                    "missing_auth_token",
                    "数字人生成需要 auth_token 以扣除算力，缺少计费身份时拒绝提交",
                )
            try:
                plan, _segments, _scene, _sb = orchestrate_digital_human_generation(
                    int(scene_id),
                )
            except StoryboardDigitalHumanError as exc:
                raise StoryboardCliError(exc.code, exc.message, payload=exc.payload) from exc

            computing_power = compute_digital_human_power(plan)
            transaction_id = str(uuid.uuid4())
            ok, msg = deduct_computing_power_sync(normalized_token, computing_power, transaction_id)
            if not ok:
                raise StoryboardCliError("deduct_failed", msg or "算力不足或扣费失败")

            try:
                dh_result = submit_digital_human_plan(
                    plan,
                    scene_id=int(scene_id),
                    user_id=int(user_id),
                    transaction_id=transaction_id,
                    computing_power=computing_power,
                )
            except StoryboardDigitalHumanError as exc:
                raise StoryboardCliError(exc.code, exc.message, payload=exc.payload) from exc
            return {
                "success": True,
                "scene_id": int(scene_id),
                "video_type": SceneVideoType.DIGITAL_HUMAN,
                "project_ids": [dh_result["ai_tool_id"]] if dh_result.get("ai_tool_id") else [],
                "asset_ids": [dh_result["asset_id"]] if dh_result.get("asset_id") else [],
                "selected_asset_id": dh_result.get("asset_id"),
                "task_type": dh_result.get("task_type"),
                "model_used": dh_result.get("model_used"),
                "routing_reason": dh_result.get("routing_reason"),
                "speech_duration": dh_result.get("speech_duration"),
                "status": dh_result.get("status") or "submitted",
                **{k: v for k, v in dh_result.items() if k not in ("success",)},
            }

        world_id = str(storyboard.get("world_id") or "")
        prompt_text = prompt or context["video_prompt"] or context["image_prompt"]
        ratio_value = ratio or storyboard.get("workflow_ratio") or "16:9"
        image_mode = self._normalize_video_image_mode(image_mode)
        # 时长兜底刷新：TTS 完成回写 scene.duration 是 best-effort，存在「音频已生成但
        # duration 仍是 LLM 估算整数秒」的窗口。CLI 批量路径在此同步刷新：有已完成配音
        # 则用真实音频求和覆盖 scene dict 的 duration，否则保持原值。best-effort，失败不阻断。
        # 下限 0.1s 与 recalc_scene_duration_if_all_completed / 播放器 resolveSceneSpan 对齐。
        try:
            refreshed = StoryboardDialogueAudioModel.sum_selected_durations_if_all_completed(int(scene_id))
            if refreshed is not None:
                scene["duration"] = max(0.1, round(float(refreshed), 3))
        except Exception as exc:
            logger.warning("generate_video: scene=%s 兜底刷新 duration 失败: %s", scene_id, exc)
        # scene.duration 现为 DECIMAL(10,3) 浮点（音频求和同步）。视频后端要求整数秒，
        # 用 ceil 向上取整，确保视频时长不短于音频（避免丢帧/音画不同步）；下限 1 秒。
        duration_value = max(1, math.ceil(float(duration_seconds or scene.get("duration") or 5)))

        if isinstance(extra_image_urls, str):
            extra_urls = [part.strip() for part in extra_image_urls.split(",") if part.strip()]
        else:
            extra_urls = [str(url).strip() for url in (extra_image_urls or []) if str(url or "").strip()]
        if image_urls:
            resolved_urls = [part.strip() for part in str(image_urls).split(",") if part.strip()]
            _, legend_items = self._collect_video_reference_bundle(context, image_mode)
            legend_items = _align_legend_items(resolved_urls, legend_items)
        else:
            resolved_urls, legend_items = self._collect_video_reference_bundle(
                context, image_mode, extra_urls=extra_urls,
            )

        mention_applied = False
        if image_mode == "multi_reference" and prompt_has_frame_mention(prompt_text):
            known_task_id = task_type
            if known_task_id in (None, "") and generation_snapshots:
                known_task_id = _peek_snapshot_task_id(generation_snapshots)
            try:
                prompt_text, resolved_urls, legend_items = self.apply_collected_frame_mentions(
                    prompt=prompt_text,
                    urls=resolved_urls,
                    items=legend_items,
                    image_mode=image_mode,
                    context=context,
                    task_id=known_task_id,
                    frame_first_url=frame_first_url,
                    frame_last_url=frame_last_url,
                )
                mention_applied = True
            except StoryboardCliError:
                raise

        # 全能参考无任何图时回退文生视频（对齐工作流分镜节点）；首尾帧仍要求至少一张图。
        # 点名了首尾帧但图不存在时，上面已经拒绝提交，不会落到文生视频。
        if mode == "image_to_video" and not resolved_urls:
            if image_mode in ("multi_reference", "first_last_with_ref"):
                mode = "text_to_video"
            else:
                raise StoryboardCliError(
                    "source_image_missing",
                    "image_to_video requires at least one image url",
                )

        if image_mode in ("multi_reference", "first_last_with_ref"):
            if mode == "image_to_video" and legend_items:
                prompt_text = self._append_reference_prompt_suffix(prompt_text, legend_items)
            prompt_text = append_storyboard_visual_suffix(
                prompt_text,
                style=_get_field(storyboard, "style"),
                composition_preference=context.get("composition_preference"),
            )

        actual_media_mode = MediaGenerationPreferenceService.determine_mode(
            MediaGenerationType.VIDEO,
            image_urls=",".join(resolved_urls) if mode != "text_to_video" else None,
            video_urls=video_urls,
            audio_urls=audio_urls,
            image_mode=image_mode if mode != "text_to_video" else None,
        )
        snapshot_task_type = None if mode == "text_to_video" else task_type
        profile_values = {
            "ratio": ratio_value,
            "duration_seconds": duration_value,
            "image_mode": image_mode if mode != "text_to_video" else None,
            "enable_face_mask": bool(enable_face_mask),
        }
        if resolution:
            profile_values["resolution"] = str(resolution)
        if not generation_snapshots:
            generation_snapshots = _build_cli_generation_snapshots(
                int(user_id),
                int(world_id),
                media_type=MediaGenerationType.VIDEO,
                modes=[actual_media_mode],
                explicit_task_id=snapshot_task_type,
                profile_values=profile_values,
                surface=preference_surface,
            )
        generation_snapshot = None
        if generation_snapshots:
            generation_snapshot = generation_snapshots.get(
                MediaGenerationPreferenceService.slot_key(
                    MediaGenerationType.VIDEO, actual_media_mode
                )
            )
            if not generation_snapshot:
                raise StoryboardCliError(
                    'MODEL_MODE_UNSUPPORTED',
                    f'批次快照未锁定视频模式 {actual_media_mode}',
                )
            task_type = int(generation_snapshot['task_id'])

        # 首帧参考混合实现方（类型 37 默认，排序首位）按实现方排序在最终建行入口
        # （/api/ai-app-run-image）解析写库，这里不再做探测/裁图：混合 webapp 六槽
        # 全容量接收，锁帧与否由优化分派按提示词点名决定（resolve_h3_prompt_variant）。

        # 角色音色注入（参考生 + 模型 supports_voice_input）：批量补视频与单发同权，
        # 角色音色克隆源音频并入参考音频、提示词追加音色说明。在 determine_mode 与
        # 快照解析之后注入，避免改变媒体模式/槽位判定；grok 等不支持模型不注入。
        # H3 参考生（含首帧参考混合实现方）无对白镜头（原文无引号台词）不注入，
        # 同单发生成路径口径：音色参考必须绑台词，无台词上传会被上游拒绝
        # （「无法识别的说话内容」）或被当成成片声音。
        # 有台词镜头按说话人过滤：只注入开口说话角色的音色，不说话角色的音色
        # 上传后无声明目标，会被 H3 错配给画面人物或混入成片人声（同单发口径）。
        if mode == "image_to_video" and not (
            task_type == int(TaskTypeId.MINIMAX_H3_REFERENCE_TO_VIDEO)
            and not has_quoted_dialogue(prompt_text)
        ):
            _config = UnifiedConfigRegistry.get_by_id(int(task_type))
            _speaking_voice_ids = None
            if int(task_type) == int(TaskTypeId.MINIMAX_H3_REFERENCE_TO_VIDEO):
                _speaking = extract_speaking_character_ids(context.get('dialogues'))
                if _speaking:
                    _speaking_voice_ids = _speaking
            _voice_items, _ = collect_character_voice_references(
                supports_voice_input=bool(getattr(_config, 'supports_voice_input', False)),
                characters=context.get('characters'),
                image_mode=image_mode,
                existing_audio_urls=audio_urls,
                speaking_character_ids=_speaking_voice_ids,
            )
            if _voice_items:
                merged = [url for url in str(audio_urls or '').split(',') if url.strip()]
                merged.extend(item['url'] for item in _voice_items)
                audio_urls = ','.join(merged)
                prompt_text = append_voice_reference_note(prompt_text, _voice_items)

        # MiniMax H3 系列（KFRef/Ref2VA/I2VA/FL2VA）注入角色声学音色指纹
        # （character.voice_desc），批量补视频与单发链路同口径：H3 参考音频只是
        # 弱微调，音色一致性靠文字指纹渲染进提示词。纯文本不占音频槽，
        # 非 H3 模型零变化；点名首尾帧（走 KFRef 变体）且无对白镜头时与音色
        # 注入同口径跳过（防诱导配音；KFRef 变体 iff 点名，见 resolve_h3_prompt_variant）。
        if PipelineDriverFactory.is_h3_prompt_optimize_type(int(task_type)) and not (
            prompt_marks_first_or_last_frame(prompt_text)
            and not has_quoted_dialogue(prompt_text)
        ):
            prompt_text = append_voice_casting_note(
                prompt_text,
                build_voice_casting_note(context.get('characters')),
            )

        from script_writer_core.mcp_tool import scoped_video_preferences
        with scoped_video_preferences(generation_snapshot):
            if mode == "text_to_video":
                result = self.submitter.text_to_video(
                    user_id=str(user_id),
                    world_id=world_id,
                    auth_token=auth_token or "",
                    prompt=prompt_text,
                    ratio=ratio_value,
                    duration_seconds=duration_value,
                    count=int(count or 1),
                    task_type=task_type,
                )
            else:
                result = self.submitter.image_to_video(
                    user_id=str(user_id),
                    world_id=world_id,
                    auth_token=auth_token or "",
                    prompt=prompt_text,
                    image_urls=",".join(str(url) for url in resolved_urls),
                    ratio=ratio_value,
                    duration_seconds=duration_value,
                    count=int(count or 1),
                    image_mode=image_mode,
                    video_urls=video_urls,
                    audio_urls=audio_urls,
                    task_type=task_type,
                )

        return self._finalize_submission(
            scene_id=scene_id,
            user_id=user_id,
            asset_type="video",
            mode=mode,
            result=result,
        )

    def bind_projects(
        self,
        scene_id: int,
        user_id: Optional[int],
        asset_type: str,
        project_ids: Sequence[int],
        select_result: bool = False,
    ) -> Dict[str, Any]:
        """绑定生成任务资产。

        延迟选中（默认 select_result=False）：提交生成只建 storyboard_scene_asset，
        不切换选中指针——生成中的空资产不得成为选中项，否则生成期间导出整片、
        再生成视频会读到空首帧/空视频（丢片段），失败还会导致原画面落空。
        选中在轮询期由 resolve_scene_generation_bindings 检测到生成成功后自动切换。
        """
        if asset_type not in VALID_ASSET_TYPES:
            raise StoryboardCliError("invalid_asset_type", f"invalid asset_type: {asset_type}")
        if not project_ids:
            raise StoryboardCliError("missing_project_ids", "project_ids is empty")

        asset_ids: List[int] = []
        for project_id in project_ids:
            asset_id = StoryboardSceneAssetModel.create(
                scene_id=int(scene_id),
                asset_type=asset_type,
                ai_tool_id=int(project_id),
            )
            asset_ids.append(int(asset_id))

        if select_result:
            StoryboardSceneAssetModel.set_selected(int(scene_id), asset_type, asset_ids[0])
        if user_id is not None:
            StoryboardSceneModel.update(int(scene_id), last_modified_user_id=int(user_id))

        return {
            "asset_ids": asset_ids,
            "selected_asset_id": asset_ids[0] if select_result else None,
            "asset_type": asset_type,
        }

    def task_status(
        self,
        scene_id: int,
        *,
        asset_type: Optional[str] = None,
    ) -> Dict[str, Any]:
        context = self.scene_context(scene_id)
        selected = dict(context["selected_assets"])
        scene_dict = context.get("scene") or {}
        # 延迟选中解析：提交生成不再立即选中；此处检测到生成成功后自动切换选中，
        # 并附带各类型最新的生成中任务（CLI 轮询方据此展示进度并等待完成）。
        binding = resolve_scene_generation_bindings(int(scene_id), {
            "first_frame": scene_dict.get("selected_first_frame_id"),
            "last_frame": scene_dict.get("selected_last_frame_id"),
            "video": scene_dict.get("selected_video_id"),
        })
        generating: Dict[str, Optional[Dict[str, Any]]] = {}
        for atype in ("first_frame", "last_frame", "video"):
            info = binding.get(atype) or {}
            gen_row = info.get("generating")
            generating[atype] = self._generating_asset_info(gen_row, atype) if gen_row else None
            if info.get("switched"):
                new_id = info.get("selected_asset_id")
                selected[atype] = self._asset_info(new_id) if new_id else None
        if asset_type:
            if asset_type not in VALID_ASSET_TYPES:
                raise StoryboardCliError("invalid_asset_type", f"invalid asset_type: {asset_type}")
            selected = {asset_type: selected.get(asset_type)}
            generating = {asset_type: generating.get(asset_type)}
        return {
            "success": True,
            "scene_id": int(scene_id),
            "selected_assets": selected,
            "generating": generating,
        }

    @staticmethod
    def _generating_asset_info(row: Optional[Dict[str, Any]], asset_type: str) -> Optional[Dict[str, Any]]:
        """生成中资产的轮询信息（延迟选中：选中指针在成功前不指向生成中任务）。"""
        if not row:
            return None
        return {
            "asset_id": row.get("id"),
            "asset_type": asset_type,
            "result_url": _asset_row_result_url(row),
            "status": row.get("status"),
            "error": None,
        }

    def list_scenes(
        self,
        storyboard_id: int,
        user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        storyboard = self._ensure_storyboard_for_user(storyboard_id, user_id)
        scenes = StoryboardSceneModel.list_by_storyboard(int(storyboard_id)) or []
        summaries = [self._scene_summary(scene, index=index) for index, scene in enumerate(scenes, start=1)]
        return {
            "success": True,
            "storyboard_id": int(storyboard_id),
            "user_id": user_id,
            "storyboard": _to_dict(storyboard),
            "scene_count": len(summaries),
            "scenes": summaries,
        }

    def insert_scene(
        self,
        storyboard_id: int,
        user_id: int,
        *,
        after_scene_id: Optional[int] = None,
        before_scene_id: Optional[int] = None,
        prev_id: Optional[int] = None,
        next_id: Optional[int] = None,
        title: str = "",
        duration: float = 5,
        prompt_json: Optional[Any] = None,
        video_prompt: Optional[str] = None,
        video_type: str = SceneVideoType.VIDEO,
        video_config_json: Optional[Any] = None,
        audio_embedded: Optional[bool] = None,
        difficulty: str = SceneDifficulty.MEDIUM,
        act_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        user_id = self._require_user_id(user_id)
        self._ensure_storyboard_for_user(storyboard_id, user_id)

        prev_scene_id = int(prev_id or after_scene_id or 0) or None
        next_scene_id = int(next_id or before_scene_id or 0) or None
        ordered_scenes = StoryboardSceneModel.list_by_storyboard(int(storyboard_id)) or []

        prev_scene_id, next_scene_id = self._resolve_insert_neighbors(
            storyboard_id=int(storyboard_id),
            scenes=ordered_scenes,
            prev_scene_id=prev_scene_id,
            next_scene_id=next_scene_id,
        )
        sort_order = self._compute_scene_insert_sort(int(storyboard_id), prev_scene_id, next_scene_id)
        prompt_payload = self._json_dict_param(prompt_json, "prompt_json")
        video_config_payload = self._json_dict_param(video_config_json, "video_config_json")

        scene_id = StoryboardSceneModel.create(
            storyboard_id=int(storyboard_id),
            sort_order=sort_order,
            title=title or "",
            duration=float(duration or 5),
            prompt_json=prompt_payload,
            video_prompt=video_prompt,
            video_type=video_type or SceneVideoType.VIDEO,
            video_config_json=video_config_payload,
            audio_embedded=audio_embedded,
            difficulty=difficulty,
            act_name=act_name,
            last_modified_user_id=int(user_id),
        )
        scene = StoryboardSceneModel.get_by_id(int(scene_id))
        return {
            "success": True,
            "storyboard_id": int(storyboard_id),
            "scene_id": int(scene_id),
            "insert": {
                "prev_id": prev_scene_id,
                "next_id": next_scene_id,
                "sort_order": sort_order,
            },
            "scene": _to_dict(scene) if scene else {"id": int(scene_id)},
        }

    def update_scene(
        self,
        scene_id: int,
        user_id: int,
        *,
        duration: Optional[float] = None,
        title: Optional[str] = None,
        prompt_json: Optional[Any] = None,
        video_prompt: Optional[str] = None,
        video_type: Optional[str] = None,
        video_config_json: Optional[Any] = None,
        audio_embedded: Optional[bool] = None,
        difficulty: Optional[str] = None,
        act_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Update editable fields of an existing scene.

        All keyword args default to None and are skipped when None, so callers can
        patch a single field (e.g. duration) without touching the others. Only
        duration / title / prompt_json / video_prompt / video_type /
        video_config_json / audio_embedded / difficulty / act_name are mutable here;
        selected asset pointers stay under bind-projects / asset select endpoints.
        When duration changes, the storyboard's total_duration is recomputed to stay
        consistent.
        """
        user_id = self._require_user_id(user_id)
        scene, storyboard = self._load_scene_pair(scene_id)
        storyboard_id = int(_get_field(storyboard, "id"))
        self._ensure_storyboard_for_user(storyboard_id, user_id)

        update_fields: Dict[str, Any] = {}
        if duration is not None:
            update_fields["duration"] = max(1.0, float(duration))
        if title is not None:
            update_fields["title"] = str(title or "")
        if prompt_json is not None:
            update_fields["prompt_json"] = self._json_dict_param(prompt_json, "prompt_json")
        if video_prompt is not None:
            update_fields["video_prompt"] = str(video_prompt or "")
        if video_type is not None:
            update_fields["video_type"] = video_type or SceneVideoType.VIDEO
        if video_config_json is not None:
            update_fields["video_config_json"] = self._json_dict_param(video_config_json, "video_config_json")
        if audio_embedded is not None:
            update_fields["audio_embedded"] = bool(audio_embedded)
        if difficulty is not None:
            update_fields["difficulty"] = SceneDifficulty.normalize(difficulty)
        if act_name is not None:
            update_fields["act_name"] = str(act_name).strip() or None

        if not update_fields:
            raise StoryboardCliError("missing_parameter", "no updatable fields provided")

        update_fields["last_modified_user_id"] = int(user_id)
        affected = StoryboardSceneModel.update(int(scene_id), **update_fields)

        total_duration = _get_field(storyboard, "total_duration")
        if "duration" in update_fields:
            total_duration = StoryboardModel.recalc_total_duration(storyboard_id)

        updated_scene = StoryboardSceneModel.get_by_id(int(scene_id))
        return {
            "success": True,
            "scene_id": int(scene_id),
            "storyboard_id": storyboard_id,
            "affected": affected,
            "scene": _to_dict(updated_scene) if updated_scene else {"id": int(scene_id)},
            "total_duration": total_duration,
        }

    def storyboard_task_status(
        self,
        storyboard_id: int,
        user_id: Optional[int] = None,
        *,
        asset_type: Optional[str] = StoryboardAutoGenerateConstants.DEFAULT_ASSET_TYPE,
    ) -> Dict[str, Any]:
        if asset_type and asset_type not in VALID_ASSET_TYPES:
            raise StoryboardCliError("invalid_asset_type", f"invalid asset_type: {asset_type}")

        storyboard = StoryboardModel.get_by_id(int(storyboard_id))
        if not storyboard:
            raise StoryboardCliError("not_found", f"storyboard not found: {storyboard_id}")

        scenes = StoryboardSceneModel.list_by_storyboard(int(storyboard_id)) or []
        items: List[Dict[str, Any]] = []
        for scene in scenes:
            scene_id = int(_get_field(scene, "id"))
            # 延迟选中解析：检测「更新成功资产」自动切换选中，并附带生成中任务信息，
            # 使组级轮询与单分镜 task-status 行为一致（提交生成不再立即选中）。
            binding = resolve_scene_generation_bindings(scene_id, {
                "first_frame": _get_field(scene, "selected_first_frame_id"),
                "last_frame": _get_field(scene, "selected_last_frame_id"),
                "video": _get_field(scene, "selected_video_id"),
            })
            if any(info.get("switched") for info in binding.values()):
                scene = StoryboardSceneModel.get_by_id(scene_id) or scene
            selected_assets = self._selected_assets(scene)
            generating = {
                atype: self._generating_asset_info((binding.get(atype) or {}).get("generating"), atype)
                for atype in ("first_frame", "last_frame", "video")
            }
            item = {
                "scene_id": scene_id,
                "title": _get_field(scene, "title") or "",
                "sort_order": _get_field(scene, "sort_order"),
                "selected_assets": selected_assets,
                "generating": generating,
            }
            if asset_type:
                item[asset_type] = selected_assets.get(asset_type)
            items.append(item)

        return {
            "success": True,
            "storyboard_id": int(storyboard_id),
            "user_id": user_id,
            "asset_type": asset_type,
            "scene_count": len(items),
            "scenes": items,
        }

    def auto_generate_missing_images(
        self,
        storyboard_id: int,
        user_id: int,
        *,
        auth_token: str = "",
        asset_type: str = StoryboardAutoGenerateConstants.DEFAULT_ASSET_TYPE,
        mode: str = "auto",
        prompt: Optional[str] = None,
        source_image: Optional[str] = None,
        ratio: Optional[str] = None,
        image_size: Optional[str] = None,
        count: int = 1,
        limit: Optional[int] = None,
        stop_on_error: bool = True,
        task_type: Optional[int] = None,
        sequence_mode: Optional[str] = None,
        scene_ids: Optional[Sequence[int]] = None,
        existing_policy: str = StoryboardAutoGenerateConstants.IMAGE_EXISTING_POLICY_SKIP,
    ) -> Dict[str, Any]:
        if not int(user_id or 0):
            raise StoryboardCliError("missing_user_id", "user_id is required")
        if not str(auth_token or "").strip():
            raise StoryboardCliError("missing_auth_token", "auth_token is required")
        if mode not in VALID_IMAGE_MODES:
            raise StoryboardCliError("invalid_mode", f"invalid image mode: {mode}")
        if asset_type not in IMAGE_ASSET_TYPES:
            raise StoryboardCliError("invalid_asset_type", "image asset_type must be first_frame or last_frame")
        sequence_mode = self._normalize_sequence_mode(sequence_mode)
        if (
            sequence_mode == StoryboardAutoGenerateConstants.SEQUENCE_MODE_QUALITY
            and Edition.is_community()
        ):
            raise StoryboardCliError(
                "enterprise_only",
                "效果模式仅商业版支持，请购买商业版后使用",
            )

        storyboard = StoryboardModel.get_by_id(int(storyboard_id))
        if not storyboard:
            raise StoryboardCliError("not_found", f"storyboard not found: {storyboard_id}")
        requested_scene_ids = self._normalize_requested_scene_ids(
            int(storyboard_id), scene_ids
        )
        existing_policy = str(existing_policy or "").strip().lower()
        if existing_policy not in StoryboardAutoGenerateConstants.VALID_IMAGE_EXISTING_POLICIES:
            raise StoryboardCliError(
                "invalid_existing_policy",
                f"invalid image existing_policy: {existing_policy}",
            )
        if (
            existing_policy == StoryboardAutoGenerateConstants.IMAGE_EXISTING_POLICY_REGENERATE
            and requested_scene_ids is None
        ):
            raise StoryboardCliError(
                "scene_ids_required",
                "scene_ids is required when existing_policy is regenerate",
            )

        task_type = self._resolve_image_task_type(storyboard, task_type)

        batch_limit = self._normalize_batch_limit(limit)
        effective_ratio = ratio or _get_field(storyboard, "workflow_ratio")
        requested_snapshot_modes = {
            'text_to_image': [MediaGenerationMode.TEXT_TO_IMAGE],
            'image_edit': [MediaGenerationMode.IMAGE_EDIT],
            'auto': [MediaGenerationMode.TEXT_TO_IMAGE, MediaGenerationMode.IMAGE_EDIT],
        }[mode]
        generation_snapshots = _build_cli_generation_snapshots(
            int(user_id),
            int(_get_field(storyboard, 'world_id')),
            media_type=MediaGenerationType.IMAGE,
            modes=requested_snapshot_modes,
            explicit_task_id=task_type,
            profile_values={'ratio': effective_ratio, 'resolution': image_size},
        )
        idempotency_payload = self._image_batch_idempotency_payload(
            storyboard_id=int(storyboard_id),
            user_id=int(user_id),
            asset_type=asset_type,
            sequence_mode=sequence_mode,
            mode=mode,
            task_type=task_type,
            ratio=effective_ratio,
            image_size=image_size,
            count=int(count or 1),
            limit=batch_limit,
            prompt=prompt,
            source_image=source_image,
            stop_on_error=bool(stop_on_error),
            scene_ids=requested_scene_ids,
            existing_policy=existing_policy,
        )
        idempotency_key = self._image_batch_idempotency_key(idempotency_payload)
        with _IMAGE_BATCH_CREATE_LOCK:
            existing_status = self._active_image_batch_status_for_request(
                storyboard_id=int(storyboard_id),
                asset_type=asset_type,
                idempotency_key=idempotency_key,
            )
            if existing_status:
                return existing_status

        planned_items = self._plan_image_batch_items(
            storyboard_id=int(storyboard_id),
            asset_type=asset_type,
            sequence_mode=sequence_mode,
            limit=batch_limit,
            scene_ids=requested_scene_ids,
            existing_policy=existing_policy,
        )
        is_quality_first_frame = (
            sequence_mode == StoryboardAutoGenerateConstants.SEQUENCE_MODE_QUALITY
            and asset_type == "first_frame"
        )
        if is_quality_first_frame:
            self._require_quality_location_references(
                storyboard_id=int(storyboard_id),
                world_id=int(_get_field(storyboard, "world_id")),
                user_id=int(user_id),
                auth_token=auth_token,
                scenes=StoryboardSceneModel.list_by_storyboard(int(storyboard_id)) or [],
                planned_items=planned_items,
                allow_submit=True,
            )

        with _IMAGE_BATCH_CREATE_LOCK:
            existing_status = self._active_image_batch_status_for_request(
                storyboard_id=int(storyboard_id),
                asset_type=asset_type,
                idempotency_key=idempotency_key,
            )
            if existing_status:
                return existing_status
            planned_items = self._plan_image_batch_items(
                storyboard_id=int(storyboard_id),
                asset_type=asset_type,
                sequence_mode=sequence_mode,
                limit=batch_limit,
                scene_ids=requested_scene_ids,
                existing_policy=existing_policy,
            )
            if is_quality_first_frame:
                # 真正建 batch 前在锁内只读复检；禁止在全局锁内提交外部宫格任务。
                self._require_quality_location_references(
                    storyboard_id=int(storyboard_id),
                    world_id=int(_get_field(storyboard, "world_id")),
                    user_id=int(user_id),
                    auth_token=auth_token,
                    scenes=StoryboardSceneModel.list_by_storyboard(int(storyboard_id)) or [],
                    planned_items=planned_items,
                    allow_submit=False,
                )
            job_id = StoryboardImageBatchJobModel.create(
                storyboard_id=int(storyboard_id),
                user_id=int(user_id),
                auth_token=auth_token,
                asset_type=asset_type,
                sequence_mode=sequence_mode,
                mode=mode,
                prompt=prompt,
                source_image=source_image,
                ratio=effective_ratio,
                image_size=image_size,
                count=int(count or 1),
                limit_count=batch_limit,
                stop_on_error=1 if stop_on_error else 0,
                status=StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_PENDING,
                extra_json={
                    "task_type": task_type,
                    "generation_snapshots": generation_snapshots,
                    "idempotency_key": idempotency_key,
                    "idempotency_payload": idempotency_payload,
                    "requested_scene_ids": requested_scene_ids,
                    "existing_policy": existing_policy,
                },
            )
        scene_to_item_id: Dict[int, int] = {}
        created_items: List[Dict[str, Any]] = []
        for item in planned_items:
            dependency_item_id = scene_to_item_id.get(item.get("dependency_scene_id"))
            item_id = StoryboardImageBatchItemModel.create(
                job_id=job_id,
                storyboard_id=int(storyboard_id),
                scene_id=item["scene_id"],
                asset_type=asset_type,
                group_key=item.get("group_key"),
                order_index=item.get("order_index") or 0,
                dependency_item_id=dependency_item_id,
                status=item.get("batch_status"),
                ai_tool_id=item.get("ai_tool_id"),
                asset_id=item.get("asset_id"),
                project_ids=item.get("project_ids") or [],
                result_url=item.get("result_url"),
                extra_json={
                    "title": item.get("title") or "",
                    "sort_order": item.get("sort_order"),
                    "plan_status": item.get("status"),
                    "dependency_scene_id": item.get("dependency_scene_id"),
                    "existing_policy": existing_policy,
                    "base_asset_id": item.get("base_asset_id"),
                    "generation_snapshots": generation_snapshots,
                },
            )
            scene_to_item_id[item["scene_id"]] = item_id
            created_items.append({**item, "id": item_id, "dependency_item_id": dependency_item_id})
            logger.info(
                "[batch-create] job=%s item=%s scene=%s status=%s dep_scene=%s dep_item=%s resolved=%s",
                job_id, item_id, item["scene_id"], item.get("status"),
                item.get("dependency_scene_id"), dependency_item_id,
                bool(dependency_item_id) if item.get("dependency_scene_id") else "N/A",
            )

        # 不在此处同步推进 batch：交由调度器 process_storyboard_image_batch_tasks
        # 统一处理，避免「同步流 + 调度器流」并发重复提交同一 pending item
        # （曾导致同一分镜生成两条提示词完全相同的 ai_tools 记录）。
        # 前端通过 pollImageBatchStatus(batch_id) 持续轮询进度即可。
        #
        # 但 submitted_count 必须在此时一次性写入「计划待生成数」，与状态查询同源，
        # 否则提交响应恒为 0、轮询返回中间值、完成返回终值，会出现 0→N→M 的跳变。
        self._persist_image_batch_planned_counts(job_id)
        status = self.storyboard_image_batch_status(job_id=job_id)

        return {
            "success": True,
            "storyboard_id": int(storyboard_id),
            "user_id": int(user_id),
            "asset_type": asset_type,
            "sequence_mode": sequence_mode,
            "existing_policy": existing_policy,
            "batch_id": job_id,
            "limit": batch_limit,
            "submitted_count": status.get("submitted_count", 0),
            "skipped_count": status.get("skipped_count", 0),
            "failed_count": status.get("failed_count", 0),
            "regenerated_count": status.get("regenerated_count", 0),
            "reused_count": status.get("reused_count", 0),
            "status": status.get("status"),
            "items": status.get("items", created_items),
        }

    def _require_quality_location_references(
        self,
        *,
        storyboard_id: int,
        world_id: int,
        user_id: int,
        auth_token: str,
        scenes: Sequence[Any],
        planned_items: Sequence[Dict[str, Any]],
        allow_submit: bool,
    ) -> None:
        result = get_storyboard_quality_location_reference_coordinator().preflight(
            storyboard_id=storyboard_id,
            world_id=world_id,
            user_id=user_id,
            auth_token=auth_token,
            scenes=scenes,
            planned_items=planned_items,
            allow_submit=allow_submit,
        )
        if result.get("status") == "ready":
            return
        error_code = str(
            result.get("error_code")
            or StoryboardAutoGenerateConstants.ERROR_WAITING_LOCATION_REFERENCES
        )
        raise StoryboardCliError(
            error_code,
            str(result.get("message") or "场景参考图尚未就绪"),
            payload={
                key: value
                for key, value in result.items()
                if key not in {"error_code", "message"}
            },
        )

    def auto_generate_missing_videos(
        self,
        storyboard_id: int,
        user_id: int,
        *,
        auth_token: str = "",
        limit: Optional[int] = None,
        stop_on_error: bool = False,
        task_type: Optional[int] = None,
        ratio: Optional[str] = None,
        sequence_mode: Optional[str] = None,
        image_mode: Optional[str] = None,
        scene_ids: Optional[Sequence[int]] = None,
        enable_face_mask: bool = False,
    ) -> Dict[str, Any]:
        """批量提交缺失分镜视频：复用 image batch 编排表，asset_type=video。

        仅处理「已有可用首帧、尚无完成视频」的分镜；无首帧的记为 skipped。
        sequence_mode 默认 speed（无串行依赖，可并行排队）。
        image_mode 默认 first_last_frame；支持 multi_reference（全能参考），后端自动用
        [选中首帧] + [角色/场景/道具参考图] + [全局画风参考图] 作为参考图集。
        enable_face_mask：Seedance 2.0 系列「是否处理人脸」，写入 generation snapshot。
        """
        if not int(user_id or 0):
            raise StoryboardCliError("missing_user_id", "user_id is required")
        if not str(auth_token or "").strip():
            raise StoryboardCliError("missing_auth_token", "auth_token is required")

        storyboard = StoryboardModel.get_by_id(int(storyboard_id))
        if not storyboard:
            raise StoryboardCliError("not_found", f"storyboard not found: {storyboard_id}")
        requested_scene_ids = self._normalize_requested_scene_ids(
            int(storyboard_id), scene_ids
        )

        asset_type = "video"
        sequence_mode = self._normalize_sequence_mode(
            sequence_mode or StoryboardAutoGenerateConstants.SEQUENCE_MODE_SPEED
        )
        image_mode = self._normalize_video_image_mode(image_mode)
        batch_limit = self._normalize_batch_limit(limit)
        effective_ratio = ratio or _get_field(storyboard, "workflow_ratio")
        # CLI 只使用显式 task_type 或 storyboard_cli 独立偏好，不读取项目/UI 配置。
        resolved_task_type = task_type
        media_mode = (
            MediaGenerationMode.REFERENCE_TO_VIDEO
            if image_mode in ('multi_reference', 'first_last_with_ref')
            else MediaGenerationMode.IMAGE_TO_VIDEO
        )
        generation_snapshots = _build_cli_generation_snapshots(
            int(user_id),
            int(_get_field(storyboard, 'world_id')),
            media_type=MediaGenerationType.VIDEO,
            modes=[media_mode],
            explicit_task_id=resolved_task_type,
            profile_values={
                'ratio': effective_ratio,
                'image_mode': image_mode,
                'enable_face_mask': bool(enable_face_mask),
            },
        )
        locked_snapshot = generation_snapshots[
            MediaGenerationPreferenceService.slot_key(MediaGenerationType.VIDEO, media_mode)
        ]
        resolved_task_type = int(locked_snapshot['task_id'])

        idempotency_payload = {
            "storyboard_id": int(storyboard_id),
            "user_id": int(user_id),
            "asset_type": asset_type,
            "sequence_mode": sequence_mode,
            "task_type": int(resolved_task_type) if resolved_task_type is not None else None,
            "ratio": str(effective_ratio or ""),
            "limit": batch_limit,
            "stop_on_error": bool(stop_on_error),
            "image_mode": image_mode,
            "enable_face_mask": bool(locked_snapshot.get('enable_face_mask', False)),
            "kind": "auto-video",
            "scene_ids": requested_scene_ids,
        }
        idempotency_key = self._image_batch_idempotency_key(idempotency_payload)
        with _IMAGE_BATCH_CREATE_LOCK:
            existing_status = self._active_image_batch_status_for_request(
                storyboard_id=int(storyboard_id),
                asset_type=asset_type,
                idempotency_key=idempotency_key,
            )
            if existing_status:
                return existing_status

            planned_items = self._plan_video_batch_items(
                storyboard_id=int(storyboard_id),
                limit=batch_limit,
                scene_ids=requested_scene_ids,
                image_mode=image_mode,
            )
            job_id = StoryboardImageBatchJobModel.create(
                storyboard_id=int(storyboard_id),
                user_id=int(user_id),
                auth_token=auth_token,
                asset_type=asset_type,
                sequence_mode=sequence_mode,
                mode="image_to_video",
                prompt=None,
                source_image=None,
                ratio=effective_ratio,
                image_size=None,
                count=1,
                limit_count=batch_limit,
                stop_on_error=1 if stop_on_error else 0,
                status=StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_PENDING,
                extra_json={
                    "task_type": resolved_task_type,
                    "generation_snapshots": generation_snapshots,
                    "image_mode": image_mode,
                    "idempotency_key": idempotency_key,
                    "idempotency_payload": idempotency_payload,
                    "kind": "auto-video",
                    "requested_scene_ids": requested_scene_ids,
                },
            )

        created_items: List[Dict[str, Any]] = []
        for item in planned_items:
            item_id = StoryboardImageBatchItemModel.create(
                job_id=job_id,
                storyboard_id=int(storyboard_id),
                scene_id=item["scene_id"],
                asset_type=asset_type,
                group_key=item.get("group_key"),
                order_index=item.get("order_index") or 0,
                dependency_item_id=None,
                status=item.get("batch_status"),
                ai_tool_id=item.get("ai_tool_id"),
                asset_id=item.get("asset_id"),
                project_ids=item.get("project_ids") or [],
                result_url=item.get("result_url"),
                extra_json={
                    "title": item.get("title") or "",
                    "sort_order": item.get("sort_order"),
                    "plan_status": item.get("status"),
                    "skip_reason": item.get("skip_reason") or "",
                    "generation_snapshots": generation_snapshots,
                },
            )
            created_items.append({**item, "id": item_id})

        # 同图片路径：submitted_count 一次性写入「计划待生成数」，与状态查询同源。
        self._persist_image_batch_planned_counts(job_id)
        status = self.storyboard_image_batch_status(job_id=job_id)
        return {
            "success": True,
            "storyboard_id": int(storyboard_id),
            "user_id": int(user_id),
            "asset_type": asset_type,
            "sequence_mode": sequence_mode,
            "batch_id": job_id,
            "limit": batch_limit,
            "submitted_count": status.get("submitted_count", 0),
            "skipped_count": status.get("skipped_count", 0),
            "failed_count": status.get("failed_count", 0),
            "status": status.get("status"),
            "items": status.get("items", created_items),
        }

    def estimate_missing_videos_power(
        self,
        storyboard_id: int,
        user_id: int,
        *,
        limit: Optional[int] = None,
        task_type: Optional[int] = None,
        ratio: Optional[str] = None,
        image_mode: Optional[str] = None,
        scene_ids: Optional[Sequence[int]] = None,
        enable_face_mask: bool = False,
    ) -> Dict[str, Any]:
        """试算批量生成缺失视频的预计算力扣减：只算价，不建批次、不扣费。

        估价口径与真实扣费同源：
        - 常规视频：`get_computing_power_for_task`（按时长档位查表 + image_mode 修饰符），
          时长取 `max(1, ceil(scene.duration))`，有选中尾帧时 image_mode 升级为
          `first_last_with_tail`（对齐 server.py 扣费时的 context 构造）。
        - 对口型（digital_human）：`compute_digital_human_power`（MiniMax H3 档位）。
        单个分镜估价失败不阻断整体，该项 power=None 并在 note 中说明。
        """
        if not int(user_id or 0):
            raise StoryboardCliError("missing_user_id", "user_id is required")

        storyboard = StoryboardModel.get_by_id(int(storyboard_id))
        if not storyboard:
            raise StoryboardCliError("not_found", f"storyboard not found: {storyboard_id}")
        requested_scene_ids = self._normalize_requested_scene_ids(
            int(storyboard_id), scene_ids
        )

        image_mode = self._normalize_video_image_mode(image_mode)
        batch_limit = self._normalize_batch_limit(limit)
        effective_ratio = ratio or _get_field(storyboard, "workflow_ratio")
        media_mode = (
            MediaGenerationMode.REFERENCE_TO_VIDEO
            if image_mode in ('multi_reference', 'first_last_with_ref')
            else MediaGenerationMode.IMAGE_TO_VIDEO
        )
        generation_snapshots = _build_cli_generation_snapshots(
            int(user_id),
            int(_get_field(storyboard, 'world_id')),
            media_type=MediaGenerationType.VIDEO,
            modes=[media_mode],
            explicit_task_id=task_type,
            profile_values={
                'ratio': effective_ratio,
                'image_mode': image_mode,
                'enable_face_mask': bool(enable_face_mask),
            },
        )
        locked_snapshot = generation_snapshots[
            MediaGenerationPreferenceService.slot_key(MediaGenerationType.VIDEO, media_mode)
        ]
        resolved_task_type = int(locked_snapshot['task_id'])

        planned_items = self._plan_video_batch_items(
            storyboard_id=int(storyboard_id),
            limit=batch_limit,
            scene_ids=requested_scene_ids,
            image_mode=image_mode,
        )
        pending_items = [item for item in planned_items if item.get("status") == "pending"]
        scenes_by_id = {
            int(_get_field(scene, "id")): scene
            for scene in (StoryboardSceneModel.list_by_storyboard(int(storyboard_id)) or [])
        }

        estimate_items: List[Dict[str, Any]] = []
        total_power = 0
        for item in pending_items:
            scene_id = int(item["scene_id"])
            video_type = str(item.get("video_type") or SceneVideoType.VIDEO)
            entry: Dict[str, Any] = {
                "scene_id": scene_id,
                "title": item.get("title") or "",
                "video_type": video_type,
                "duration": None,
                "power": None,
                "note": "",
            }
            if video_type == SceneVideoType.DIGITAL_HUMAN:
                # 与 generate_video 同样延迟导入，避免模块级循环依赖
                from services.storyboard_digital_human_service import (
                    StoryboardDigitalHumanError,
                    compute_digital_human_power,
                    orchestrate_digital_human_generation,
                )
                try:
                    plan, _segments, _scene, _sb = orchestrate_digital_human_generation(scene_id)
                    power = compute_digital_human_power(plan)
                    entry["power"] = int(math.ceil(float(power or 0)))
                    entry["duration"] = int(plan.billable_duration) if plan.billable_duration else None
                except StoryboardDigitalHumanError as exc:
                    entry["note"] = exc.message or "对口型估价失败"
                except Exception as exc:
                    entry["note"] = f"对口型估价失败: {exc}"
            else:
                scene = scenes_by_id.get(scene_id) or {}
                # 时长口径与 generate_video 一致：有已完成配音则用真实音频求和覆盖
                try:
                    refreshed = StoryboardDialogueAudioModel.sum_selected_durations_if_all_completed(scene_id)
                    if refreshed is not None:
                        scene["duration"] = max(0.1, round(float(refreshed), 3))
                except Exception as exc:
                    logger.warning("estimate_missing_videos_power: scene=%s 刷新 duration 失败: %s", scene_id, exc)
                duration_value = max(1, math.ceil(float(scene.get("duration") or 5)))
                entry["duration"] = duration_value
                context = {"image_mode": image_mode}
                if image_mode == "first_last_frame":
                    last_frame = self._selected_asset_for_scene(scene, "last_frame")
                    if last_frame and last_frame.get("result_url"):
                        context["image_mode"] = "first_last_with_tail"
                power = get_computing_power_for_task(
                    resolved_task_type,
                    duration=duration_value,
                    user_id=int(user_id),
                    context=context,
                )
                entry["power"] = int(power or 0)
            if entry["power"]:
                total_power += int(entry["power"])
            estimate_items.append(entry)

        return {
            "success": True,
            "storyboard_id": int(storyboard_id),
            "task_type": resolved_task_type,
            "image_mode": image_mode,
            "scene_count": len(estimate_items),
            "total_power": total_power,
            "items": estimate_items,
        }

    def _plan_video_batch_items(
        self,
        *,
        storyboard_id: int,
        limit: int,
        scene_ids: Optional[Sequence[int]] = None,
        image_mode: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """规划缺失视频的分镜。

        - video + first_last_frame：已有首帧且无完成视频 → pending
        - video + multi_reference：无完成视频即可 pending（不要求首帧）；无首帧也无角色/场景/道具参考图 → missing_references
        - digital_human：已有成片配音 + 形象/首帧且无完成视频 → pending；缺配音 skip
        """
        from config.constant import StoryboardDigitalHumanConstants
        from services.storyboard_digital_human_service import plan_digital_human_ready

        image_mode = self._normalize_video_image_mode(image_mode)
        allow_without_first = image_mode in ("multi_reference", "first_last_with_ref")
        scenes = StoryboardSceneModel.list_by_storyboard(int(storyboard_id)) or []
        requested = set(scene_ids) if scene_ids is not None else None
        items: List[Dict[str, Any]] = []
        missing_count = 0
        previous_group_key: Optional[str] = None

        for order_index, scene in enumerate(scenes, start=1):
            scene_id = int(_get_field(scene, "id"))
            group_key = self._scene_group_key(scene, previous_group_key, storyboard_id)
            previous_group_key = group_key
            if requested is not None and scene_id not in requested:
                continue
            selected_video = self._selected_asset_for_scene(scene, "video")
            first_frame = self._selected_asset_for_scene(scene, "first_frame")
            has_first = bool(first_frame and first_frame.get("result_url"))
            video_type = str(_get_field(scene, "video_type") or SceneVideoType.VIDEO)
            is_digital_human = video_type == SceneVideoType.DIGITAL_HUMAN
            status = "pending"
            batch_status = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING
            result_url = None
            asset_id = selected_video.get("id") if selected_video else None
            ai_tool_id = selected_video.get("ai_tool_id") if selected_video else None
            project_ids = [ai_tool_id] if ai_tool_id else []
            skip_reason = ""
            can_skip_first = allow_without_first and not is_digital_human

            if selected_video and selected_video.get("result_url"):
                status = "already_ready"
                batch_status = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_COMPLETED
                result_url = selected_video.get("result_url")
            elif selected_video and selected_video.get("status") in StoryboardAutoGenerateConstants.RUNNING_STATUSES:
                status = "already_running"
                batch_status = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING
            elif not has_first and not can_skip_first:
                status = "missing_first_frame"
                batch_status = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_SKIPPED
                skip_reason = "missing_first_frame"
            elif not has_first and can_skip_first and not self._scene_has_video_reference_inputs(scene_id):
                status = "missing_references"
                batch_status = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_SKIPPED
                skip_reason = "missing_references"
            elif is_digital_human:
                dh_status, dh_skip = plan_digital_human_ready(scene_id)
                if dh_status != "ready":
                    status = dh_status or "missing_audio"
                    batch_status = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_SKIPPED
                    skip_reason = dh_skip or StoryboardDigitalHumanConstants.SKIP_REASON_MISSING_AUDIO
                elif int(limit) > 0 and missing_count >= int(limit):
                    status = "limit_reached"
                    batch_status = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_SKIPPED
                    skip_reason = "limit_reached"
                else:
                    missing_count += 1
            elif int(limit) > 0 and missing_count >= int(limit):
                status = "limit_reached"
                batch_status = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_SKIPPED
                skip_reason = "limit_reached"
            else:
                missing_count += 1

            items.append({
                "scene_id": scene_id,
                "title": _get_field(scene, "title") or "",
                "sort_order": _get_field(scene, "sort_order"),
                "asset_type": "video",
                "video_type": video_type,
                "group_key": group_key,
                "order_index": order_index,
                "dependency_scene_id": None,
                "status": status,
                "batch_status": batch_status,
                "asset": selected_video,
                "asset_id": asset_id,
                "ai_tool_id": ai_tool_id,
                "project_ids": project_ids,
                "result_url": result_url,
                "skip_reason": skip_reason,
            })
        return items

    def _image_batch_idempotency_payload(
        self,
        *,
        storyboard_id: int,
        user_id: int,
        asset_type: str,
        sequence_mode: str,
        mode: str,
        task_type: Optional[int],
        ratio: Optional[str],
        image_size: Optional[str],
        count: int,
        limit: int,
        prompt: Optional[str],
        source_image: Optional[str],
        stop_on_error: bool,
        scene_ids: Optional[Sequence[int]] = None,
        existing_policy: str = StoryboardAutoGenerateConstants.IMAGE_EXISTING_POLICY_SKIP,
    ) -> Dict[str, Any]:
        return {
            "storyboard_id": int(storyboard_id),
            "user_id": int(user_id),
            "asset_type": asset_type,
            "sequence_mode": sequence_mode,
            "mode": mode,
            "task_type": int(task_type) if task_type is not None else None,
            "ratio": str(ratio or ""),
            "image_size": str(image_size or ""),
            "count": int(count or 1),
            "limit": int(limit),
            "prompt": str(prompt or ""),
            "source_image": str(source_image or ""),
            "stop_on_error": bool(stop_on_error),
            "scene_ids": list(scene_ids) if scene_ids is not None else None,
            "existing_policy": existing_policy,
        }

    def _image_batch_idempotency_key(self, payload: Dict[str, Any]) -> str:
        serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
        return f"storyboard:auto-image:{digest}"

    def _active_image_batch_status_for_request(
        self,
        *,
        storyboard_id: int,
        asset_type: str,
        idempotency_key: str,
    ) -> Optional[Dict[str, Any]]:
        active_jobs = StoryboardImageBatchJobModel.list_active_by_storyboard(
            int(storyboard_id),
            asset_type=asset_type,
            limit=20,
        )
        if not active_jobs:
            return None

        for job in active_jobs:
            extra = job.get("extra_json") if isinstance(job.get("extra_json"), dict) else {}
            if extra.get("idempotency_key") == idempotency_key:
                status = self.storyboard_image_batch_status(job_id=int(job.get("id")))
                status["idempotent_reuse"] = True
                return status

        active = active_jobs[0]
        active_status = self._batch_job_status_name(active.get("status"))
        active_queue_state, active_queue_ahead = self._batch_queue_state(
            active, status_name=active_status,
        )
        raise StoryboardCliError(
            "active_batch_exists",
            "当前故事板已有自动生成任务正在进行，请等待完成后再发起新的生成。",
            payload={
                "active_batch_id": active.get("id"),
                "active_storyboard_id": active.get("storyboard_id"),
                "active_asset_type": active.get("asset_type"),
                "active_sequence_mode": active.get("sequence_mode"),
                "active_status": active_status,
                # 前端据此区分「已有批次在排队 / 在生成 / 等待重新登录」并给出提示，
                # 不再对 409 静默处理。
                "active_queue_state": active_queue_state,
                "active_queue_ahead": active_queue_ahead,
            },
        )

    def _batch_queue_state(
        self,
        job: Dict[str, Any],
        *,
        status_name: Optional[str] = None,
        items: Optional[List[Dict[str, Any]]] = None,
    ) -> Tuple[str, Optional[int]]:
        """批次的排队态，以及排在其前面、会占用调度名额的批次数。

        终态沿用 status 名；活跃批次依次判「等待用户会话 → 仍未拿到调度名额 →
        已在生成」。批次创建即置 running，单看 status 分不清后两者，故以调度器首次
        处理时落下的 scheduled_at 为准；传入 items 时再用「已有 RUNNING/COMPLETED 项」
        兜底（覆盖 scheduled_at 上线前创建的存量批次）。排队位次只在未拿到调度
        名额时有意义，其余为 None。
        """
        constants = StoryboardAutoGenerateConstants
        status_name = status_name or self._batch_job_status_name(job.get("status"))
        if status_name not in ("pending", "running"):
            return status_name, None
        extra = job.get("extra_json") if isinstance(job.get("extra_json"), dict) else {}
        if extra.get("session_waiting"):
            return constants.QUEUE_STATE_WAITING_SESSION, None
        started = bool(extra.get("scheduled_at"))
        if not started and items:
            started = any(
                int(item.get("status") or 0) in (
                    constants.BATCH_ITEM_STATUS_RUNNING,
                    constants.BATCH_ITEM_STATUS_COMPLETED,
                )
                for item in items
            )
        if not started:
            return (
                constants.QUEUE_STATE_QUEUED,
                StoryboardImageBatchJobModel.count_active_before(int(job["id"])),
            )
        return constants.QUEUE_STATE_RUNNING, None

    def storyboard_image_batch_status(self, job_id: int, user_id: Optional[int] = None) -> Dict[str, Any]:
        job = StoryboardImageBatchJobModel.get_by_id(int(job_id))
        if not job:
            raise StoryboardCliError("not_found", f"storyboard image batch not found: {job_id}")
        if user_id and int(job.get("user_id") or 0) != int(user_id):
            raise StoryboardCliError("forbidden", "storyboard image batch does not belong to user")
        items = StoryboardImageBatchItemModel.list_by_job(int(job_id))
        counts = self._summarize_batch_items(items)
        total = counts["total"]
        completed = counts["completed"]
        progress = round(completed / total, 4) if total else 0
        status_name = self._batch_job_status_name(job.get("status"))
        # 排队态与位次：批次创建即 running，前端需要据此展示「排队中（前面还有 N 个）」
        # 而不是让用户误以为已在生成。
        queue_state, queue_ahead = self._batch_queue_state(job, status_name=status_name, items=items)
        return {
            "success": True,
            "batch_id": int(job_id),
            "storyboard_id": int(job.get("storyboard_id") or 0),
            "user_id": int(job.get("user_id") or 0),
            "asset_type": job.get("asset_type"),
            "sequence_mode": job.get("sequence_mode"),
            "existing_policy": (
                job.get("extra_json", {}).get("existing_policy")
                if isinstance(job.get("extra_json"), dict)
                else StoryboardAutoGenerateConstants.IMAGE_EXISTING_POLICY_SKIP
            ) or StoryboardAutoGenerateConstants.IMAGE_EXISTING_POLICY_SKIP,
            "status": status_name,
            "queue_state": queue_state,
            "queue_ahead": queue_ahead,
            "scheduled_at": (job.get("extra_json") or {}).get("scheduled_at")
            if isinstance(job.get("extra_json"), dict) else None,
            "submitted_count": int(job.get("submitted_count") or 0),
            "completed_count": int(job.get("completed_count") or 0),
            "failed_count": int(job.get("failed_count") or 0),
            "skipped_count": int(job.get("skipped_count") or 0),
            "message": job.get("message") or "",
            # 聚合字段：实时遍历 items 统计，供调用方直接读取进度。
            # submitted_count 仍保留为「计划待生成数」，progress/pending/running/completed/
            # failed/skipped/total 反映当前 tick 的实际状态。
            "progress": progress,
            "total": total,
            "pending": counts["pending"],
            "running": counts["running"],
            "completed": counts["completed"],
            "failed": counts["failed"],
            "skipped": counts["skipped"],
            "regenerated_count": sum(
                1
                for item in items
                if isinstance(item.get("extra_json"), dict)
                and item["extra_json"].get("plan_status") == "regenerate_pending"
            ),
            "reused_count": sum(
                1
                for item in items
                if isinstance(item.get("extra_json"), dict)
                and item["extra_json"].get("plan_status") == "already_ready"
            ),
            "items": [self._batch_item_summary(item) for item in items],
        }

    def retry_image_batch(
        self,
        job_id: int,
        user_id: Optional[int] = None,
        *,
        item_ids: Optional[Sequence[int]] = None,
    ) -> Dict[str, Any]:
        """手动重试失败 item，并清除 session_waiting 暂停标记。

        与自动会话恢复的区别：这是用户显式点击“重试”，只重置 FAILED item，
        不碰 RUNNING/COMPLETED。降级单图提交失败保留 degraded 标记，继续走单图；
        其他失败清除该标记，重新走正常宫格/单图主路径。
        """
        job = StoryboardImageBatchJobModel.get_by_id(int(job_id))
        if not job:
            raise StoryboardCliError("not_found", f"storyboard image batch not found: {job_id}")
        if user_id and int(job.get("user_id") or 0) != int(user_id):
            raise StoryboardCliError("forbidden", "storyboard image batch does not belong to user")

        # 用户能调用重试接口说明当前请求已通过鉴权；立即解除等待标记，让批次
        # 重新进入 list_active 调度名额。若会话随后再次失效，调度器会重新等待。
        self._patch_job_extra(
            job,
            {"session_waiting": None, "session_waiting_since": None},
        )
        StoryboardImageBatchJobModel.update(
            int(job_id),
            status=StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_RUNNING,
            message="",
        )

        selected_ids = set()
        for value in item_ids or []:
            try:
                selected_ids.add(int(value))
            except (TypeError, ValueError):
                continue

        items = StoryboardImageBatchItemModel.list_by_job(int(job_id))
        retried_count = 0
        for item in items:
            if int(item.get("status") or 0) != StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED:
                continue
            if selected_ids and int(item.get("id") or 0) not in selected_ids:
                continue

            extra = item.get("extra_json") if isinstance(item.get("extra_json"), dict) else {}
            error_code = str(item.get("error_code") or "")
            retry_extra = {
                **extra,
                "retry_count": int(extra.get("retry_count") or 0) + 1,
                "last_retry_at": datetime.now().isoformat(timespec="seconds"),
                "waiting": "",
            }
            if error_code != StoryboardAutoGenerateConstants.ERROR_GRID_FALLBACK_SUBMIT_FAILED:
                # 只有降级单图提交失败保留一次性降级路径；宫格/依赖/普通提交失败
                # 在手动重试时重新走主路径，避免永远只提交单图。
                retry_extra["degraded_from_grid_to_single"] = False

            StoryboardImageBatchItemModel.update(
                int(item["id"]),
                status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING,
                error_code=None,
                error_message=None,
                ai_tool_id=None,
                asset_id=None,
                project_ids=None,
                result_url=None,
                extra_json=retry_extra,
            )
            retried_count += 1

        self._update_image_batch_job_counts(int(job_id))
        logger.info(
            "[batch-retry] job=%s user=%s retried_items=%s",
            job_id, job.get("user_id"), retried_count,
        )
        result = self.storyboard_image_batch_status(int(job_id), user_id=user_id)
        result["retried_count"] = retried_count
        return result

    def _resolve_batch_job_limit(self) -> int:
        """每轮 tick 推进的活跃批次上限，支持管理后台热更新。

        读取链：system_config(storyboard.batch_scheduler_job_limit) → YAML →
        常量默认值（BATCH_SCHEDULER_JOB_LIMIT=10）。get_dynamic_config_value
        自带 30s TTL 进程内缓存，每 7s 调用一次开销可忽略。
        越界/非法值钳制到 [MIN, MAX] 并告警，保证调度器永不因配置错误停摆。
        """
        default_limit = int(StoryboardAutoGenerateConstants.BATCH_SCHEDULER_JOB_LIMIT)
        raw = get_dynamic_config_value(
            'storyboard',
            'batch_scheduler_job_limit',
            default=default_limit,
        )
        try:
            value = int(raw)
        except (TypeError, ValueError):
            logger.warning(
                "[batch-scheduler] storyboard.batch_scheduler_job_limit 非法值 %r，回退默认 %s",
                raw, default_limit,
            )
            return default_limit
        min_limit = int(StoryboardAutoGenerateConstants.BATCH_SCHEDULER_JOB_LIMIT_MIN)
        max_limit = int(StoryboardAutoGenerateConstants.BATCH_SCHEDULER_JOB_LIMIT_MAX)
        if value < min_limit or value > max_limit:
            logger.warning(
                "[batch-scheduler] storyboard.batch_scheduler_job_limit=%s 越界，钳制到 [%s, %s]",
                value, min_limit, max_limit,
            )
            return max(min_limit, min(value, max_limit))
        return value

    def process_image_batch_jobs(
        self,
        *,
        job_id: Optional[int] = None,
        limit_jobs: Optional[int] = None,
    ) -> Dict[str, Any]:
        if job_id:
            job = StoryboardImageBatchJobModel.get_by_id(int(job_id))
            jobs = [job] if job else []
        else:
            # 等待用户会话的批次不占调度名额：先单独取出做对账/恢复/超时检查，再取
            # 真正可推进的批次。两次查询之间批次状态可能翻转，按 id 去重。
            jobs = self._list_session_waiting_jobs(
                int(StoryboardAutoGenerateConstants.SESSION_WAITING_SCAN_LIMIT)
            )
            schedulable = StoryboardImageBatchJobModel.list_active(
                int(limit_jobs or self._resolve_batch_job_limit())
            )
            seen = {int(row["id"]) for row in jobs if row}
            jobs = [
                *jobs,
                *(
                    row for row in schedulable
                    if row and int(row["id"]) not in seen
                ),
            ]

        submitted_count = 0
        processed_count = 0
        # 单轮内同一用户的多个批次共用一次会话解析（每用户两条主键查询）。
        session_cache: Dict[int, BackgroundSession] = {}
        for job in jobs:
            if not job:
                continue
            processed_count += 1
            try:
                result = self._process_one_image_batch_job(job, session_cache)
            except Exception as exc:  # noqa: BLE001 - 单 job 异常不得阻塞同轮其他批次
                logger.error(
                    "[batch-scheduler] job=%s 调度异常，跳过本轮并保留状态等待下轮: %s",
                    job.get("id"), exc, exc_info=True,
                )
                continue
            submitted_count += int(result.get("submitted_count") or 0)
        return {
            "success": True,
            "processed_count": processed_count,
            "submitted_count": submitted_count,
        }

    def _list_session_waiting_jobs(self, limit: int) -> List[Dict[str, Any]]:
        """等待用户会话的活跃批次（不占 BATCH_SCHEDULER_JOB_LIMIT 名额）。"""
        return StoryboardImageBatchJobModel.list_session_waiting(int(limit))

    def _parse_batch_item_time(self, value: Any) -> Optional[datetime]:
        if not value:
            return None
        if isinstance(value, datetime):
            return value.replace(tzinfo=None) if value.tzinfo else value
        text = str(value).strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = f"{text[:-1]}+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        if parsed.tzinfo:
            return parsed.astimezone().replace(tzinfo=None)
        return parsed

    def _fail_image_batch_item(
        self,
        item: Dict[str, Any],
        *,
        error_code: str,
        error_message: str,
        extra_json: Optional[Dict[str, Any]] = None,
    ) -> None:
        update_kwargs: Dict[str, Any] = {
            "status": StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED,
            "error_code": error_code,
            "error_message": str(error_message or "generation failed")[:512],
        }
        if extra_json is not None:
            current_extra = item.get("extra_json") if isinstance(item.get("extra_json"), dict) else {}
            update_kwargs["extra_json"] = {**current_extra, **extra_json}
        StoryboardImageBatchItemModel.update(int(item["id"]), **update_kwargs)
        item.update(update_kwargs)

    def _select_completed_regeneration_asset(self, item: Dict[str, Any]) -> None:
        extra = item.get("extra_json") if isinstance(item.get("extra_json"), dict) else {}
        if extra.get("plan_status") != "regenerate_pending":
            return
        base_asset_id = extra.get("base_asset_id")
        generated_asset_id = item.get("asset_id")
        if base_asset_id in (None, "") or generated_asset_id in (None, ""):
            return
        scene = StoryboardSceneModel.get_by_id(int(item["scene_id"]))
        if not scene:
            return
        asset_type = item.get("asset_type") or StoryboardAutoGenerateConstants.DEFAULT_ASSET_TYPE
        current_asset_id = _get_field(scene, _asset_selected_field(asset_type))
        # 任务期间用户若切换到其它候选，完成回写不得覆盖用户选择。
        if str(current_asset_id) != str(base_asset_id):
            return
        StoryboardSceneAssetModel.set_selected(
            int(item["scene_id"]),
            asset_type,
            int(generated_asset_id),
        )

    def _complete_image_batch_item(self, item: Dict[str, Any], *, result_url: str) -> None:
        self._select_completed_regeneration_asset(item)
        StoryboardImageBatchItemModel.update(
            int(item["id"]),
            status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_COMPLETED,
            result_url=result_url,
        )
        item["status"] = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_COMPLETED
        item["result_url"] = result_url
        # 对面图机位隔离自检兜底（路线A第三层）：批次完成回写时同步派发。
        # daemon 线程跑同步检查链（内部 asyncio.run 包装 VL，自带超时），
        # 不阻塞对账节拍；无页面轮询的批次也覆盖。内部幂等
        # （extra_config.plate_isolation.verdict），失败 fail-open。
        if item.get("scene_id") and item.get("asset_id"):
            self._spawn_plate_isolation_check_thread(
                int(item["scene_id"]), int(item["asset_id"]),
            )
            # [shot-conformity] 独立模块挂点：批次首帧完成回写后后台审查成图是否
            # 符合 3D 空间。审查是附加功能，fail-open：门面 _delegate 在未注册
            # 商业 Provider（社区版/旧商业包——同步抛 enterprise_only）时静默
            # 跳过，许可证失效（LicenseAccessDenied）或实现异常也只告警——
            # 本函数跑在批次对账循环里，任何抛错都会中断当轮对账、拖慢同批
            # 其余 item 的推进（2026-12-09 审查 M1）。函数内 import 与上一行
            # 同理：模块复用本类的 scene_context，模块顶层 import 会循环导入。
            from services.storyboard_spatial import (
                get_spatial_provider,
                spawn_shot_conformity_review,
            )
            if get_spatial_provider() is not None:
                try:
                    spawn_shot_conformity_review(int(item["scene_id"]), int(item["asset_id"]))
                except Exception as exc:  # fail-open：审查派发绝不打断对账
                    logger.warning(
                        "[shot-conformity] scene=%s asset=%s 批次审查派发异常: %s",
                        item["scene_id"], item["asset_id"], exc,
                    )

    def _spawn_plate_isolation_check_thread(self, scene_id: int, asset_id: int) -> None:
        from services.storyboard_spatial import run_plate_isolation_check_sync

        def _run() -> None:
            try:
                run_plate_isolation_check_sync(int(scene_id), int(asset_id))
            except Exception as exc:
                logger.warning(
                    "[plate-isolation] scene=%s asset=%s 批次自检线程异常: %s",
                    scene_id, asset_id, exc,
                )

        try:
            threading.Thread(
                target=_run,
                name=f"plate-isolation-check-{asset_id}",
                daemon=True,
            ).start()
        except Exception as exc:
            logger.warning(
                "[plate-isolation] scene=%s asset=%s 自检线程派发失败（fail-open）: %s",
                scene_id, asset_id, exc,
            )

    def _reconcile_running_image_batch_items(self, job: Dict[str, Any], items: List[Dict[str, Any]]) -> None:
        job_id = int(job["id"])
        timeout_seconds = int(StoryboardAutoGenerateConstants.BATCH_RUNNING_ITEM_TIMEOUT_SECONDS)
        now = datetime.now()
        # 等待用户会话的时间不计入运行超时：那段时间任务并未真正在跑。
        session_waited_seconds = self._session_waited_seconds(job, now)
        grid_failed_statuses = {
            GridImageTaskStatus.FAILED,
            GridImageTaskStatus.TIMEOUT,
            GridImageTaskStatus.CANCELLED,
            GridImageTaskStatus.DOWNLOAD_FAILED,
        }
        for item in items:
            if int(item.get("status") or 0) != StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING:
                continue

            asset = self._asset_info(item.get("asset_id")) if item.get("asset_id") else None
            if asset and asset.get("result_url"):
                self._complete_image_batch_item(item, result_url=asset.get("result_url"))
                continue
            if asset and int(asset.get("status") or 0) == -1:
                self._fail_image_batch_item(
                    item,
                    error_code="generation_failed",
                    error_message=asset.get("message") or "generation failed",
                )
                continue

            extra = item.get("extra_json") if isinstance(item.get("extra_json"), dict) else {}
            grid_task_id = extra.get("grid_task_id")
            if extra.get("degraded_from_grid_to_single"):
                # 已降级为单图直出的 RUNNING item：extra 里可能残留旧 grid_task_id，
                # 不得再按宫格任务状态判死，交由上方通用 asset 对账与下方超时兜底收口。
                grid_task_id = None
            if grid_task_id:
                try:
                    grid_task = GridImageTasksModel.get_by_id(int(grid_task_id))
                except Exception as exc:
                    logger.warning(
                        "[batch-reconcile] job=%s item=#%s scene=%s grid_task_id=%s query failed: %s",
                        job_id, item.get("id"), item.get("scene_id"), grid_task_id, exc,
                    )
                    grid_task = None
                if grid_task:
                    grid_status = int(_get_field(grid_task, "status", 0) or 0)
                    if grid_status in grid_failed_statuses:
                        grid_error = _get_field(grid_task, "error_message", None) or "grid image task failed"
                        if self._prepare_grid_fallback_for_item(
                            job, item,
                            error_message=grid_error,
                            failure_source="grid_task",
                            grid_task_status=grid_status,
                        ):
                            continue
                        self._fail_image_batch_item(
                            item,
                            error_code=StoryboardAutoGenerateConstants.ERROR_GRID_FIRST_FRAME_FAILED,
                            error_message=grid_error,
                            extra_json={
                                "grid_task_status": grid_status,
                                "failure_source": "grid_task",
                            },
                        )
                        continue
                    if grid_status == GridImageTaskStatus.COMPLETED and int(_get_field(grid_task, "update_success", 0) or 0) != 1:
                        grid_error = _get_field(grid_task, "error_message", None) or "grid split/writeback failed"
                        if self._prepare_grid_fallback_for_item(
                            job, item,
                            error_message=grid_error,
                            failure_source="grid_task_writeback",
                            grid_task_status=grid_status,
                        ):
                            continue
                        self._fail_image_batch_item(
                            item,
                            error_code=StoryboardAutoGenerateConstants.ERROR_GRID_FIRST_FRAME_FAILED,
                            error_message=grid_error,
                            extra_json={
                                "grid_task_status": grid_status,
                                "failure_source": "grid_task_writeback",
                            },
                        )
                        continue

            last_update = self._parse_batch_item_time(item.get("update_at") or item.get("updated_at") or item.get("create_at"))
            if last_update and (
                (now - last_update).total_seconds() - session_waited_seconds
            ) > timeout_seconds:
                self._fail_image_batch_item(
                    item,
                    error_code=StoryboardAutoGenerateConstants.ERROR_BATCH_ITEM_RUNNING_TIMEOUT,
                    error_message=f"batch item stayed running for more than {timeout_seconds} seconds",
                    extra_json={"failure_source": "batch_running_timeout"},
                )

    def _resolve_batch_submit_auth_token(self, job: Dict[str, Any]) -> str:
        """批次调度提交用的有效 auth_token。

        登录会 delete_by_user_id 全量轮换 user_tokens（AuthService.login），job
        快照的 auth_token 可能在批次执行中途被删——此后每镜提交都被 ai_tools
        鉴权 401「登录已过期」终态失败（真机 2026-11-20 故事板15 分镜10/11）。
        批次归属以 job.user_id（创建请求鉴权解析，可信）为准：
        1) 快照 token 仍有效 → 原样使用（行为不变）；
        2) 失效 → 取该用户当前最新有效 token（等价用户重新登录后的身份，继续
           执行用户亲自发起的批次）；
        3) 用户无任何有效 token（如重置密码后未再登录）→ 返回快照 token，
           走原 401 失败路径，不越权。
        """
        snapshot_token = str(job.get("auth_token") or "")
        user_id = int(job.get("user_id") or 0)
        if snapshot_token and user_id:
            owner_id = None
            try:
                owner_id = UserTokensModel.get_user_id_by_token(snapshot_token)
            except Exception as exc:
                logger.warning(
                    "[batch-token] job=%s 快照 token 校验异常: %s", job.get("id"), exc,
                )
            if owner_id == user_id:
                return snapshot_token
            latest = UserTokensModel.get_latest_valid_token(user_id)
            if latest:
                if latest != snapshot_token:
                    logger.warning(
                        "[batch-token] job=%s user=%s 快照 token 已失效（登录轮换），改用该用户当前有效 token 提交",
                        job.get("id"), user_id,
                    )
                return latest
        return snapshot_token

    def _revive_login_expired_failed_items(self, job: Dict[str, Any], items: List[Dict[str, Any]]) -> bool:
        """把因「登录已过期」终态失败的 item 复活为 PENDING（每 item 仅一次）。

        存量数据兜底（2026-11-20 故事板15 分镜10/11）：修复前 token 轮换已把
        尾镜打成 FAILED(submit_failed)。用户重新登录后（当前存在有效 token），
        复活走正常依赖链重提。extra_json 一次性标记防复活循环——复活后若再次
        登录失败不再第三次尝试（依赖链级联失败 dependency_failed 不在匹配范围，
        保持终态，避免放大重提面）。
        """
        revived = False
        for item in items:
            if int(item.get("status") or 0) != StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED:
                continue
            message = str(item.get("error_message") or "")
            if StoryboardAutoGenerateConstants.LOGIN_EXPIRED_ERROR_KEYWORD not in message:
                continue
            extra = item.get("extra_json") if isinstance(item.get("extra_json"), dict) else {}
            if extra.get(StoryboardAutoGenerateConstants.LOGIN_TOKEN_RECOVERED_ONCE_FLAG):
                continue
            next_extra = {
                **extra,
                StoryboardAutoGenerateConstants.LOGIN_TOKEN_RECOVERED_ONCE_FLAG: True,
                "revived_from_error_code": str(item.get("error_code") or "")[:64],
            }
            StoryboardImageBatchItemModel.update(
                int(item["id"]),
                status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING,
                error_code=None,
                error_message=None,
                extra_json=next_extra,
            )
            item["status"] = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING
            item["error_code"] = None
            item["error_message"] = None
            item["extra_json"] = next_extra
            revived = True
            logger.warning(
                "[batch-revive] job=%s item=#%s scene=%s 因登录轮换失败的 item 复活为 PENDING（每 item 一次）",
                job.get("id"), item.get("id"), item.get("scene_id"),
            )
        return revived

    # ------------------------------------------------------------------
    # quality 首帧按镜分流：有 3D 空间的镜单镜直出。
    # 参考图用场景库照片和本镜 3D 截图，不再另出不含人物的场景图。
    # ------------------------------------------------------------------

    def _collect_three_scene_ids(self, job: Dict[str, Any]) -> set:
        """返回本批 storyboard 中 scene 带 three_scene_code（3D 空间）的 id 集合。

        有 3D 的镜不进首帧宫格，直接单镜出图。参考图保留场景库照片，并附
        prompt_json.three_shot_ref_image。
        """
        storyboard_id = job.get("storyboard_id")
        if not storyboard_id:
            return set()
        try:
            scenes = StoryboardSceneModel.list_by_storyboard(int(storyboard_id)) or []
        except (TypeError, ValueError):
            return set()
        three_ids: set = set()
        for scene in scenes:
            if not _scene_has_three_scene_code(scene):
                continue
            three_ids.add(int(scene.get("id") or 0))
        three_ids.discard(0)
        return three_ids

    # ------------------------------------------------------------------
    # quality 宫格首帧失败 → 逐场景单图直出降级
    # ------------------------------------------------------------------

    def _grid_single_fallback_enabled_for_job(self, job: Dict[str, Any]) -> bool:
        """降级仅对 quality 首帧批任务生效（宫格失败码只可能来自这条链）。"""
        if not StoryboardFeatureFlags.GRID_FIRST_FRAME_SINGLE_FALLBACK_ENABLED:
            return False
        if (job.get("asset_type") or StoryboardAutoGenerateConstants.DEFAULT_ASSET_TYPE) != "first_frame":
            return False
        return self._normalize_sequence_mode(job.get("sequence_mode")) == StoryboardAutoGenerateConstants.SEQUENCE_MODE_QUALITY

    def _prepare_grid_fallback_for_item(
        self,
        job: Dict[str, Any],
        item: Dict[str, Any],
        *,
        error_message: str,
        failure_source: str,
        grid_task_status: Optional[int] = None,
    ) -> bool:
        """把单个宫格失败 item 复活为待降级提交的 PENDING（写一次性降级标记）。

        返回 False 表示不满足降级条件（开关关闭 / 已降级过 / 批任务类型不符），
        调用方应回落到旧的直接失败语义。标记 degraded_from_grid_to_single 同时
        兼作"每 item 仅降级一次"的防循环闸：降级后的失败码不再等于宫格失败码。
        """
        extra = item.get("extra_json") if isinstance(item.get("extra_json"), dict) else {}
        if extra.get("degraded_from_grid_to_single"):
            return False
        if not self._grid_single_fallback_enabled_for_job(job):
            return False
        next_extra = {
            key: value
            for key, value in extra.items()
            if key not in {"waiting", "grid_task_id"}
        }
        next_extra.update({
            "degraded_from_grid_to_single": True,
            "grid_fallback_reason": str(error_message or "grid task failed")[:512],
            "grid_fallback_error_code": StoryboardAutoGenerateConstants.ERROR_GRID_FIRST_FRAME_FAILED,
            "grid_fallback_failure_source": failure_source,
        })
        if grid_task_status is not None:
            next_extra["grid_task_status"] = grid_task_status
        # JSON_MERGE_PATCH 中 null 值会删除成员：显式传 null 清掉陈旧 grid_task_id，
        # 防止降级提交后的 RUNNING item 再被宫格对账误杀。
        next_extra["grid_task_id"] = None
        StoryboardImageBatchItemModel.update(
            int(item["id"]),
            status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING,
            error_code=None,
            error_message=None,
            extra_json=next_extra,
        )
        item["status"] = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING
        item["error_code"] = None
        item["error_message"] = None
        item["extra_json"] = next_extra
        logger.warning(
            "[grid-fallback] job=%s item=#%s scene=%s 宫格失败(%s)，降级为单图直出: %s",
            job.get("id"), item.get("id"), item.get("scene_id"), failure_source,
            str(error_message or "")[:200],
        )
        return True

    def _prepare_grid_fallback_items(self, job: Dict[str, Any], items: List[Dict[str, Any]]) -> None:
        """扫描已被 grid worker / 拆图 driver 判死的 FAILED item，批量转入降级。"""
        if not self._grid_single_fallback_enabled_for_job(job):
            return
        for item in items:
            if int(item.get("status") or 0) != StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED:
                continue
            if item.get("error_code") != StoryboardAutoGenerateConstants.ERROR_GRID_FIRST_FRAME_FAILED:
                continue
            extra = item.get("extra_json") if isinstance(item.get("extra_json"), dict) else {}
            if extra.get("degraded_from_grid_to_single"):
                continue
            self._prepare_grid_fallback_for_item(
                job, item,
                error_message=item.get("error_message") or "grid first-frame generation failed",
                failure_source=str(extra.get("failure_source") or "grid_task"),
                grid_task_status=extra.get("grid_task_status"),
            )

    def _submit_grid_fallback_items(self, job: Dict[str, Any], items: List[Dict[str, Any]]) -> int:
        """对带降级标记的 PENDING item 提交单图直出（模型沿用批任务锁定快照）。

        提交成功 → item 置 RUNNING（后续由 asset 轮询对账自然完成）；
        提交失败 → item FAILED(grid_fallback_submit_failed)，不再二次降级。
        返回本轮提交数。
        """
        job_extra = job.get("extra_json") if isinstance(job.get("extra_json"), dict) else {}
        job_snapshots = job_extra.get("generation_snapshots") or {}
        submitted_count = 0
        for item in items:
            if int(item.get("status") or 0) != StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING:
                continue
            extra = item.get("extra_json") if isinstance(item.get("extra_json"), dict) else {}
            if not extra.get("degraded_from_grid_to_single"):
                continue
            item_snapshots = extra.get("generation_snapshots") if isinstance(extra.get("generation_snapshots"), dict) else {}
            snapshots = item_snapshots or job_snapshots
            source_image = extra.get("previous_group_reference_url") or None
            cell_context = extra.get("grid_prompt_cell_context") if isinstance(extra.get("grid_prompt_cell_context"), dict) else {}
            prompt = str(cell_context.get("prompt_text") or "").strip() or None
            submit_mode = "image_edit" if source_image else (job.get("mode") or "auto")
            if submit_mode == "image_edit" and snapshots:
                # 批任务以 text_to_image 创建时快照只锁了 image.text_to_image 一个 slot，
                # 强走 image_edit 必被 generate_image 拒收（MODEL_MODE_UNSUPPORTED）。
                # 此时放弃前一幕参考图退化为纯文生图，与批任务声明的 mode 语义一致，
                # 也比整链级联判死好（宫格主路径对此类批任务另有 task_type 兜底）。
                image_edit_slot = MediaGenerationPreferenceService.slot_key(
                    MediaGenerationType.IMAGE, MediaGenerationMode.IMAGE_EDIT
                )
                if image_edit_slot not in snapshots:
                    submit_mode = "text_to_image"
                    source_image = None
                    logger.warning(
                        "[grid-fallback] job=%s item=#%s scene=%s 快照未锁 image.image_edit，"
                        "降级提交退化为 text_to_image（放弃前一幕参考图）",
                        job.get("id"), item.get("id"), item.get("scene_id"),
                    )
            try:
                result = self.generate_image(
                    scene_id=int(item["scene_id"]),
                    user_id=int(job["user_id"]),
                    auth_token=job_session_token(job),
                    mode=submit_mode,
                    asset_type=job.get("asset_type") or StoryboardAutoGenerateConstants.DEFAULT_ASSET_TYPE,
                    prompt=prompt,
                    source_image=source_image,
                    ratio=job.get("ratio"),
                    image_size=job.get("image_size"),
                    count=int(job.get("count") or 1),
                    sequence_mode=job.get("sequence_mode"),
                    # 降级已是兜底路径：不再被 location 参考图 readiness 检查卡住
                    force_bypass=True,
                    # 模型锁定语义与宫格/单图主路径一致：优先 item 快照，回退 job 快照，
                    # 禁止回退实时偏好
                    generation_snapshots=snapshots,
                )
            except StoryboardCliError as exc:
                self._fail_image_batch_item(
                    item,
                    error_code=StoryboardAutoGenerateConstants.ERROR_GRID_FALLBACK_SUBMIT_FAILED,
                    error_message=f"grid fallback submit failed: {exc.message}",
                    extra_json={
                        "failure_source": "grid_fallback_submit",
                        "grid_fallback_payload": exc.payload,
                    },
                )
                if int(job.get("stop_on_error") or 0):
                    break
                continue
            except Exception as exc:
                logger.error(
                    "[grid-fallback] job=%s item=#%s scene=%s 单图直出提交异常: %s",
                    job.get("id"), item.get("id"), item.get("scene_id"), exc, exc_info=True,
                )
                self._fail_image_batch_item(
                    item,
                    error_code=StoryboardAutoGenerateConstants.ERROR_GRID_FALLBACK_SUBMIT_FAILED,
                    error_message=f"grid fallback submit error: {exc}",
                    extra_json={"failure_source": "grid_fallback_submit"},
                )
                if int(job.get("stop_on_error") or 0):
                    break
                continue
            project_ids = result.get("project_ids") or []
            asset_ids = result.get("asset_ids") or []
            selected_asset_id = result.get("selected_asset_id") or (asset_ids[0] if asset_ids else None)
            self._audit_image_batch_model_consistency(job, submit_mode, item, result)
            StoryboardImageBatchItemModel.update(
                int(item["id"]),
                status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING,
                ai_tool_id=project_ids[0] if project_ids else None,
                asset_id=selected_asset_id,
                project_ids=project_ids,
                reference_url=source_image,
                result_url=None,
                extra_json={
                    **extra,
                    "waiting": "",
                    "grid_fallback_submitted": True,
                    "grid_fallback_mode": submit_mode,
                },
            )
            item["status"] = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING
            item["project_ids"] = project_ids
            item["asset_id"] = selected_asset_id
            item["reference_url"] = source_image
            item["extra_json"] = {
                **extra,
                "waiting": "",
                "grid_fallback_submitted": True,
                "grid_fallback_mode": submit_mode,
            }
            submitted_count += 1
            logger.info(
                "[grid-fallback] job=%s item=#%s scene=%s 单图直出已提交(mode=%s, prompt=%s)",
                job.get("id"), item.get("id"), item.get("scene_id"), submit_mode,
                "refined" if prompt else "scene-default",
            )
        return submitted_count

    # ------------------------------------------------------------------
    # 批次与用户会话：提交凭证取当前会话；无会话时等待而非判死
    # ------------------------------------------------------------------

    def _resolve_batch_session(
        self,
        job: Dict[str, Any],
        session_cache: Optional[Dict[int, BackgroundSession]] = None,
    ) -> BackgroundSession:
        """解析批次归属用户的当前会话，单轮内按 user_id 去重。"""
        user_id = int(job.get("user_id") or 0)
        if session_cache is not None and user_id in session_cache:
            return session_cache[user_id]
        session = resolve_background_session(user_id)
        if session_cache is not None:
            session_cache[user_id] = session
        return session

    @staticmethod
    def _merged_job_extra(job: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
        """job.extra_json 应用 patch 后的结果（值为 None 表示删除键）；不修改 job。

        必须在写库之前调用：合并基线只能取写库前的镜像，写库后再读可能已被改写。
        """
        current = job.get("extra_json") if isinstance(job.get("extra_json"), dict) else {}
        merged = {**current}
        for key, value in patch.items():
            if value is None:
                merged.pop(key, None)
            else:
                merged[key] = value
        return merged

    def _patch_job_extra(self, job: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
        """局部更新 job.extra_json（None 表示删除键），并同步进程内镜像。

        库里的 extra_json 走 JSON_MERGE_PATCH 局部合并，但调用方不能依赖 job dict
        被原地改写——测试替身可能是整体替换——所以写库后以预先算好的合并结果覆盖镜像。
        """
        merged = self._merged_job_extra(job, patch)
        StoryboardImageBatchJobModel.update(int(job["id"]), extra_json=patch)
        job["extra_json"] = merged
        return merged

    def _session_waited_seconds(self, job: Dict[str, Any], now: datetime) -> float:
        """批次累计等待用户会话的秒数（含当前仍在等待的部分）。"""
        extra = job.get("extra_json") if isinstance(job.get("extra_json"), dict) else {}
        waited = float(extra.get("session_waited_seconds") or 0)
        since = self._parse_batch_item_time(extra.get("session_waiting_since"))
        if since is not None:
            waited += max(0.0, (now - since).total_seconds())
        return waited

    def _release_image_batch_session_wait(self, job: Dict[str, Any], items: List[Dict[str, Any]]) -> None:
        """会话恢复：清掉等待标记并把等待时长累计下来，供运行超时扣减。"""
        extra = job.get("extra_json") if isinstance(job.get("extra_json"), dict) else {}
        if not extra.get("session_waiting"):
            return
        waited = float(extra.get("session_waited_seconds") or 0)
        since = self._parse_batch_item_time(extra.get("session_waiting_since"))
        if since is not None:
            waited += max(0.0, (datetime.now() - since).total_seconds())
        self._patch_job_extra(
            job,
            {
                "session_waiting": None,
                "session_waiting_since": None,
                "session_waited_seconds": round(waited, 3),
            },
        )
        for item in items:
            item_extra = item.get("extra_json") if isinstance(item.get("extra_json"), dict) else {}
            if item_extra.get("waiting") != "user_session":
                continue
            # 其余等待原因（场景参考图、前置分镜）由后续流程按需重写
            next_extra = {**item_extra, "waiting": ""}
            StoryboardImageBatchItemModel.update(int(item["id"]), extra_json=next_extra)
            item["extra_json"] = next_extra
        logger.info(
            "[batch-session] job=%s user=%s 会话已恢复，批次继续（此前等待 %.0f 秒）",
            job.get("id"), job.get("user_id"), waited,
        )

    def _fail_image_batch_for_session(
        self,
        job: Dict[str, Any],
        items: List[Dict[str, Any]],
        *,
        error_code: str,
        error_message: str,
    ) -> Dict[str, Any]:
        """会话不可恢复：未收口的项全部按同一原因失败，并清掉等待标记让批次进入终态。"""
        constants = StoryboardAutoGenerateConstants
        for item in items:
            if int(item.get("status") or 0) not in (
                constants.BATCH_ITEM_STATUS_PENDING,
                constants.BATCH_ITEM_STATUS_RUNNING,
            ):
                continue
            self._fail_image_batch_item(
                item,
                error_code=error_code,
                error_message=error_message,
                extra_json={"waiting": "", "failure_source": "user_session"},
            )
        self._patch_job_extra(
            job,
            {
                "session_waiting": None,
                "session_waiting_since": None,
                "session_waited_seconds": None,
            },
        )
        self._update_image_batch_job_counts(int(job["id"]))
        return {"submitted_count": 0}

    def _hold_image_batch_for_session(
        self,
        job: Dict[str, Any],
        items: List[Dict[str, Any]],
        session: BackgroundSession,
    ) -> Dict[str, Any]:
        """归属用户当前无可用会话：批次原地等待，超过上限或账号不可用时才失败收口。"""
        constants = StoryboardAutoGenerateConstants
        job_id = int(job["id"])
        now = datetime.now()
        if session.state == constants.SESSION_STATE_FORBIDDEN:
            logger.warning(
                "[batch-session] job=%s user=%s 账号不存在或已禁用，批次取消",
                job_id, job.get("user_id"),
            )
            return self._fail_image_batch_for_session(
                job, items,
                error_code=constants.ERROR_USER_UNAVAILABLE,
                error_message="账号不存在或已被禁用，批量生成任务已取消",
            )

        job_extra = job.get("extra_json") if isinstance(job.get("extra_json"), dict) else {}
        since = self._parse_batch_item_time(job_extra.get("session_waiting_since"))
        if since is None:
            # 首次进入等待：落下等待起点，待提交项打标供界面展示「等待重新登录」。
            logger.warning(
                "[batch-session] job=%s user=%s 无有效会话（登出/被顶号/改密），"
                "批次原地等待，重新登录后自动继续",
                job_id, job.get("user_id"),
            )
            self._patch_job_extra(
                job,
                {"session_waiting": 1, "session_waiting_since": now.isoformat(timespec="seconds")},
            )
            for item in items:
                if int(item.get("status") or 0) != constants.BATCH_ITEM_STATUS_PENDING:
                    continue
                extra = item.get("extra_json") if isinstance(item.get("extra_json"), dict) else {}
                if extra.get("waiting") == "user_session":
                    continue
                next_extra = {**extra, "waiting": "user_session"}
                StoryboardImageBatchItemModel.update(int(item["id"]), extra_json=next_extra)
                item["extra_json"] = next_extra
        elif (now - since).total_seconds() > int(constants.SESSION_WAIT_TIMEOUT_SECONDS):
            hours = int(constants.SESSION_WAIT_TIMEOUT_SECONDS) // 3600
            logger.warning(
                "[batch-session] job=%s user=%s 等待会话超过 %s 小时，批次失败收口",
                job_id, job.get("user_id"), hours,
            )
            return self._fail_image_batch_for_session(
                job, items,
                error_code=constants.ERROR_SESSION_WAIT_TIMEOUT,
                error_message=f"登录状态失效超过 {hours} 小时，批量生成任务已取消",
            )

        self._update_image_batch_job_counts(job_id)
        return {"submitted_count": 0}

    def _process_one_image_batch_job(
        self,
        job: Dict[str, Any],
        session_cache: Optional[Dict[int, BackgroundSession]] = None,
    ) -> Dict[str, Any]:
        job_id = int(job["id"])
        job_extra = job.get("extra_json") if isinstance(job.get("extra_json"), dict) else {}
        generation_snapshots = job_extra.get('generation_snapshots') or {}
        update_kwargs: Dict[str, Any] = {
            "status": StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_RUNNING,
        }
        if not job_extra.get("scheduled_at"):
            # 首次拿到调度名额：落下 scheduled_at，状态接口据此区分「排队中」与「生成中」。
            update_kwargs["extra_json"] = {
                "scheduled_at": datetime.now().isoformat(timespec="seconds"),
            }
        # 合并结果在写库前算好：写库会改写 job 镜像，事后再合并会丢基线。
        merged_extra = (
            self._merged_job_extra(job, update_kwargs["extra_json"])
            if "extra_json" in update_kwargs else None
        )
        StoryboardImageBatchJobModel.update(job_id, **update_kwargs)
        if merged_extra is not None:
            job_extra = job["extra_json"] = merged_extra
        items = StoryboardImageBatchItemModel.list_by_job(job_id)
        # 已提交项的对账与归属用户的会话状态无关：等待期间照常收口。
        self._reconcile_running_image_batch_items(job, items)
        # 登录轮换兜底：先复活存量「登录已过期」终态失败 item（2026-11-20 真机），
        # 再解析归属用户的当前会话。
        if self._revive_login_expired_failed_items(job, items):
            items = StoryboardImageBatchItemModel.list_by_job(job_id)

        # 提交凭证取归属用户的「当前有效会话」，而不是建批次那一刻的 token 快照：
        # 单会话语义下用户重新登录即删旧 token，排队/运行中的批次会因快照失效被
        # 401 判死（2026-12-06 批次 2903）。无可用会话时批次原地等待，不判死。
        session = self._resolve_batch_session(job, session_cache)
        if session.state != StoryboardAutoGenerateConstants.SESSION_STATE_OK:
            return self._hold_image_batch_for_session(job, items, session)
        self._release_image_batch_session_wait(job, items)
        bind_job_session_token(job, session.auth_token)

        asset_type = (job.get("asset_type") or StoryboardAutoGenerateConstants.DEFAULT_ASSET_TYPE)
        if asset_type == "video":
            return self._process_one_video_batch_job(job, items)
        if (
            asset_type == "first_frame"
            and self._normalize_sequence_mode(job.get("sequence_mode")) == StoryboardAutoGenerateConstants.SEQUENCE_MODE_QUALITY
        ):
            if StoryboardFeatureFlags.QUALITY_GRID_FIRST_FRAME_ENABLED:
                # 宫格失败降级：FAILED(宫格码) → PENDING(标记) → 单图直出 RUNNING。
                # 必须在 quality 分支决策前完成状态翻转，否则 fail_downstream 会级联判死。
                if self._grid_single_fallback_enabled_for_job(job):
                    self._prepare_grid_fallback_items(job, items)
                    if self._submit_grid_fallback_items(job, items):
                        # 已有 item 提交单图，重拉最新状态供 quality 分支决策
                        items = StoryboardImageBatchItemModel.list_by_job(job_id)
                grid_service = StoryboardFirstFrameGridService(
                    counts_updater=self._update_image_batch_job_counts
                )
                # 按批分流（2026-11-19，推翻 2026-11-03 的按镜分流后半句）：
                # 本批故事板存在 three_scene_code（3D 空间）镜 → 整批单镜直出，
                # 宫格路径整体退出；整批无 3D → 保持首帧宫格（含降级链）。
                three_scene_ids = self._collect_three_scene_ids(job)
                if not three_scene_ids:
                    # 整批无 3D：保持首帧宫格（含降级链），到此为止不再走单镜循环。
                    return grid_service.process_job(job)
                if not StoryboardFeatureFlags.QUALITY_3D_SINGLE_DIRECT_ONLY:
                    # 回滚开关（2026-11-03 按镜分流旧行为）：宫格只管无 3D 的镜，
                    # 3D 镜落下方单镜循环。⚠️ 宫格提交已把无 3D 镜的 item 置
                    # RUNNING（DB），但下方循环用的是本 tick 开始时拉取的旧列表
                    # （内存里仍 PENDING）——依赖已完成的无 3D 镜会被再交一张单图：
                    # 同镜双路出图（真机 2026-11-19 故事板12 分镜13/14）。必须重拉
                    # 最新状态再进循环。
                    grid_service.process_job(job, skip_scene_ids=three_scene_ids)
                    items = StoryboardImageBatchItemModel.list_by_job(job_id)
                # 默认（QUALITY_3D_SINGLE_DIRECT_ONLY）：3D 批整批单镜直出，宫格
                # 路径整体退出。不调用 grid_service → 单写者（单镜循环）→ 双路
                # 竞态按构造消除。落到下方单镜循环，全部场景按既有依赖链与参考图
                # 规则提交：3D 镜带 3D 截图参考（three_shot_ref_image），无 3D 镜
                # 挂前一镜依赖、用前一镜成图作参考。
            # flag 关闭（E2 实验临时态）：整批单镜直出，直接走下方单镜循环。

        by_id = {int(item["id"]): item for item in items}
        submitted_count = 0

        # 诊断日志：本轮各 item 状态快照
        def _snapshot_part(it):
            dep = it.get("dependency_item_id")
            dep_str = f",dep=#{dep}" if dep else ""
            return f"#{it['id']}(s{it['scene_id']},{_batch_status_name(it.get('status'))}{dep_str})"
        snapshot = " ".join(_snapshot_part(it) for it in items)
        logger.info("[batch-tick] job=%s round items: %s", job_id, snapshot or "(empty)")

        for item in items:
            if int(item.get("status") or 0) != StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING:
                continue
            asset = self._asset_info(item.get("asset_id")) if item.get("asset_id") else None
            if asset and asset.get("result_url"):
                self._complete_image_batch_item(item, result_url=asset.get("result_url"))
            elif asset and asset.get("status") == -1:
                StoryboardImageBatchItemModel.update(
                    int(item["id"]),
                    status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED,
                    error_code="generation_failed",
                    error_message=asset.get("message") or "generation failed",
                )
                item["status"] = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED

        for item in items:
            if int(item.get("status") or 0) != StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING:
                continue
            item_extra = item.get("extra_json") if isinstance(item.get("extra_json"), dict) else {}
            dependency = by_id.get(int(item.get("dependency_item_id") or 0))
            reference_url = None
            reference_item_id = None
            if dependency:
                dep_status = int(dependency.get("status") or 0)
                if dep_status in (
                    StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING,
                    StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING,
                ):
                    logger.info(
                        "[batch-dep] item=#%s scene=%s dep=#%s dep_status=%s → skip (等待依赖完成)",
                        item["id"], item["scene_id"], dependency.get("id"), _batch_status_name(dep_status),
                    )
                    continue
                if dep_status == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED and int(job.get("stop_on_error") or 0):
                    if character_image_continues_after_plate_failure(dependency):
                        logger.info(
                            "[batch-dep] item=#%s scene=%s dep=#%s 前一镜空镜底图失败，继续生人物图，不引用前一镜首帧",
                            item["id"], item["scene_id"], dependency.get("id"),
                        )
                    else:
                        logger.info(
                            "[batch-dep] item=#%s scene=%s dep=#%s dep_status=failed → mark dependency_failed",
                            item["id"], item["scene_id"], dependency.get("id"),
                        )
                        StoryboardImageBatchItemModel.update(
                            int(item["id"]),
                            status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED,
                            error_code="dependency_failed",
                            error_message="previous frame generation failed",
                        )
                        item["status"] = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED
                        continue
                if (
                    dep_status == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED
                    and character_image_continues_after_plate_failure(dependency)
                ):
                    reference_url = None
                    reference_item_id = None
                else:
                    reference_url = dependency.get("result_url")
                reference_item_id = dependency.get("id") if reference_url else None
                # 关键诊断：依赖已完成，但 result_url 是否真的有值
                if reference_url:
                    logger.info(
                        "[batch-dep] item=#%s scene=%s dep=#%s dep_status=%s dep_result_url=%s → reference_url=%s (将作为前一分镜)",
                        item["id"], item["scene_id"], dependency.get("id"), _batch_status_name(dep_status),
                        _url_preview(dependency.get("result_url")), _url_preview(reference_url),
                    )
                elif not character_image_continues_after_plate_failure(dependency):
                    logger.warning(
                        "[batch-dep] item=#%s scene=%s dep=#%s dep_status=%s dep_result_url=None → reference_url=None (依赖完成但无结果URL！)",
                        item["id"], item["scene_id"], dependency.get("id"), _batch_status_name(dep_status),
                    )
            elif item.get("dependency_item_id"):
                logger.info(
                    "[batch-dep] item=#%s scene=%s dependency_item_id=%s 未在 by_id 中找到 → reference_url=None",
                    item["id"], item["scene_id"], item.get("dependency_item_id"),
                )

            try:
                submit_mode = "image_edit" if reference_url else (job.get("mode") or "auto")
                source_image = reference_url or job.get("source_image")
                result = self.generate_image(
                    scene_id=int(item["scene_id"]),
                    user_id=int(job["user_id"]),
                    auth_token=job_session_token(job),
                    mode=submit_mode,
                    asset_type=job.get("asset_type") or StoryboardAutoGenerateConstants.DEFAULT_ASSET_TYPE,
                    prompt=job.get("prompt"),
                    source_image=source_image,
                    ratio=job.get("ratio"),
                    image_size=job.get("image_size"),
                    count=int(job.get("count") or 1),
                    sequence_mode=job.get("sequence_mode"),
                    # 延迟选中：生成成功前不切换选中资产（task-status 轮询成功后自动切换）
                    generation_snapshots=generation_snapshots,
                )
            except StoryboardCliError as exc:
                # 外部 location grid readiness check：保持 PENDING，不改状态，仅写诊断 extra_json，
                # 等待九宫格回写后下一 tick 自动重试。详见 _check_location_grid_readiness。
                from config.constant import LocationReferenceStatus
                if exc.error_code == LocationReferenceStatus.WAITING_GRID:
                    is_quality_wait = bool(exc.payload.get("quality_mode"))
                    # 正常情况下 quality 首帧 batch 在创建前已完成全批预检，不会进入这里。
                    # 若创建后发生并发资产变更，严格失败，绝不降级成无参考图 t2i。
                    if is_quality_wait:
                        prev_extra = item.get("extra_json") if isinstance(item.get("extra_json"), dict) else {}
                        StoryboardImageBatchItemModel.update(
                            int(item["id"]),
                            status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED,
                            error_code=StoryboardAutoGenerateConstants.ERROR_QUALITY_PARENT_REFERENCE_MISSING,
                            error_message="效果模式场景参考图前置条件在批次创建后失效",
                            extra_json={
                                **prev_extra,
                                "location_db_id": exc.payload.get("location_db_id"),
                            },
                        )
                        item["status"] = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED
                        if int(job.get("stop_on_error") or 0):
                            break
                        continue
                    else:
                        # balanced/speed：缺参考图 + 有运行中九宫格任务（可能已卡死）。
                        # 累加等待计数；超过 BALANCED_LOCATION_REFERENCE_WAIT_MAX_TICKS 后
                        # 放弃等待，降级走 t2i 文生图（force_bypass 跳过 readiness 检查）。
                        prev_extra = item.get("extra_json") if isinstance(item.get("extra_json"), dict) else {}
                        prev_count = int(prev_extra.get("location_grid_wait_count") or 0)
                        wait_count = prev_count + 1
                        max_wait = int(StoryboardAutoGenerateConstants.BALANCED_LOCATION_REFERENCE_WAIT_MAX_TICKS)
                        wait_extra = {
                            **prev_extra,
                            "waiting": "location_grid_reference",
                            "location_db_id": exc.payload.get("location_db_id"),
                            "location_grid_wait_count": wait_count,
                            "location_grid_wait_max_ticks": max_wait,
                        }
                        if wait_count <= max_wait:
                            StoryboardImageBatchItemModel.update(int(item["id"]), extra_json=wait_extra)
                            logger.info(
                                "[batch-loc] item=#%s scene=%s → 保持 PENDING (等待 location 九宫格，%d/%d)",
                                item["id"], item["scene_id"], wait_count, max_wait,
                            )
                            continue
                        # 超时降级：放弃等待参考图，走 t2i 文生图
                        logger.warning(
                            "[batch-loc] item=#%s scene=%s → 降级 t2i (等待 %d/%d 超时，放弃 location 参考图)",
                            item["id"], item["scene_id"], wait_count, max_wait,
                        )
                        degraded_result = self.generate_image(
                            scene_id=int(item["scene_id"]),
                            user_id=int(job["user_id"]),
                            auth_token=job_session_token(job),
                            mode="text_to_image",
                            asset_type=job.get("asset_type") or StoryboardAutoGenerateConstants.DEFAULT_ASSET_TYPE,
                            prompt=job.get("prompt"),
                            ratio=job.get("ratio"),
                            image_size=job.get("image_size"),
                            count=int(job.get("count") or 1),
                            sequence_mode=job.get("sequence_mode"),
                            force_bypass=True,
                            # 延迟选中：生成成功前不切换选中资产
                        )
                        degraded_project_ids = degraded_result.get("project_ids") or []
                        degraded_asset_ids = degraded_result.get("asset_ids") or []
                        degraded_selected = degraded_result.get("selected_asset_id") or (degraded_asset_ids[0] if degraded_asset_ids else None)
                        degraded_extra = {
                            **wait_extra,
                            "waiting": "",
                            "degraded_from_location_reference": True,
                        }
                        StoryboardImageBatchItemModel.update(
                            int(item["id"]),
                            status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING,
                            ai_tool_id=degraded_project_ids[0] if degraded_project_ids else None,
                            asset_id=degraded_selected,
                            project_ids=degraded_project_ids,
                            reference_item_id=reference_item_id,
                            reference_url=None,
                            extra_json=degraded_extra,
                        )
                        item["status"] = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING
                        item["project_ids"] = degraded_project_ids
                        item["asset_id"] = degraded_selected
                        item["reference_item_id"] = reference_item_id
                        item["reference_url"] = None
                        submitted_count += 1
                        continue
                self._fail_image_batch_item(
                    item,
                    error_code=exc.error_code,
                    error_message=exc.message,
                    extra_json={"payload": exc.payload},
                )
                if int(job.get("stop_on_error") or 0):
                    break
                continue

            project_ids = result.get("project_ids") or []
            asset_ids = result.get("asset_ids") or []
            selected_asset_id = result.get("selected_asset_id") or (asset_ids[0] if asset_ids else None)
            self._audit_image_batch_model_consistency(
                job, submit_mode, item, result,
            )
            StoryboardImageBatchItemModel.update(
                int(item["id"]),
                status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING,
                ai_tool_id=project_ids[0] if project_ids else None,
                asset_id=selected_asset_id,
                project_ids=project_ids,
                reference_item_id=reference_item_id,
                reference_url=reference_url,
                extra_json={**item_extra, "submission": result},
            )
            item["status"] = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING
            item["project_ids"] = project_ids
            item["asset_id"] = selected_asset_id
            item["reference_item_id"] = reference_item_id
            item["reference_url"] = reference_url
            item["extra_json"] = {**item_extra, "submission": result}
            submitted_count += 1
            if reference_url:
                logger.info(
                    "[batch-submit] item=#%s scene=%s mode=%s source_image=%s → asset=%s (已用前一分镜作参考)",
                    item["id"], item["scene_id"], submit_mode, _url_preview(source_image), selected_asset_id,
                )
            else:
                logger.warning(
                    "[batch-submit] item=#%s scene=%s mode=%s source_image=None → asset=%s (⚠️未使用前一分镜)",
                    item["id"], item["scene_id"], submit_mode, selected_asset_id,
                )

        self._update_image_batch_job_counts(job_id)
        return {"submitted_count": submitted_count}

    def _audit_image_batch_model_consistency(
        self,
        job: Dict[str, Any],
        submit_mode: str,
        item: Dict[str, Any],
        result: Dict[str, Any],
    ) -> None:
        """运行时对账：批任务提交的生图模型必须等于创建时锁定的快照模型。

        防止未来新增链路绕过模型快照导致静默换模型（曾出现用户选 GPT Image 2
        实际按默认 nano-banana-Pro 生成的线上事故）。不一致只记 error 供
        日志/Sentry 告警，不改变已提交结果。
        """
        extra = job.get("extra_json") if isinstance(job.get("extra_json"), dict) else {}
        snapshots = extra.get("generation_snapshots") or {}
        # auto 模式无参考图走 t2i，与 generate_image 的模式归一一致
        slot_mode = "text_to_image" if submit_mode in ("auto", "text_to_image") else "image_edit"
        snapshot = snapshots.get(f"image.{slot_mode}") or {}
        expected = snapshot.get("task_id") if isinstance(snapshot, dict) else None
        submission = result.get("submission") if isinstance(result.get("submission"), dict) else {}
        actual = submission.get("model_task_id") or result.get("model_task_id")
        if expected in (None, "") or actual in (None, ""):
            return
        try:
            expected_int = int(expected)
            actual_int = int(actual)
        except (TypeError, ValueError):
            return
        if expected_int != actual_int:
            logger.error(
                "[batch-model-audit] 批任务提交模型与快照不一致: job=%s item=#%s scene=%s "
                "mode=%s expected_task_id=%s actual_task_id=%s project_ids=%s",
                job.get("id"), item.get("id"), item.get("scene_id"),
                submit_mode, expected_int, actual_int, result.get("project_ids"),
            )


    def _process_one_video_batch_job(
        self,
        job: Dict[str, Any],
        items: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """推进视频批量任务。generate_video 内部按 scene.video_type 分流图生视频 / MiniMax 对口型。"""
        job_id = int(job["id"])
        submitted_count = 0

        # 从 job.extra_json 读取图生视频图片输入模式（兼容旧批次默认 first_last_frame）。
        job_extra = job.get("extra_json") if isinstance(job.get("extra_json"), dict) else {}
        generation_snapshots = job_extra.get('generation_snapshots') or {}
        batch_image_mode = self._normalize_video_image_mode(job_extra.get("image_mode"))
        # 严格校验：所选 task_type 不支持 image_mode 时失败，禁止降级输入模式。
        task_type_raw = job_extra.get("task_type")
        if batch_image_mode != "first_last_frame" and task_type_raw is not None:
            try:
                cfg = UnifiedConfigRegistry.get_by_id(int(task_type_raw))
                supported = [str(m) for m in (getattr(cfg, "supported_image_modes", None) or [])]
                compatible = batch_image_mode in supported
                if batch_image_mode == "first_last_with_ref":
                    compatible = all(
                        required in supported
                        for required in ("first_last_frame", "multi_reference")
                    )
                if not compatible:
                    raise StoryboardCliError(
                        "MODEL_INPUT_UNSUPPORTED",
                        f"task_type={task_type_raw} 不支持 image_mode={batch_image_mode}",
                    )
            except StoryboardCliError:
                raise
            except Exception as exc:
                raise StoryboardCliError(
                    "MODEL_INPUT_UNSUPPORTED",
                    f"无法校验 task_type={task_type_raw}: {exc}",
                )

        for item in items:
            if int(item.get("status") or 0) != StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING:
                continue
            asset = self._asset_info(item.get("asset_id")) if item.get("asset_id") else None
            if asset and asset.get("result_url"):
                self._complete_image_batch_item(item, result_url=asset.get("result_url"))
            elif asset and int(asset.get("status") or 0) == -1:
                self._fail_image_batch_item(
                    item,
                    error_code="generation_failed",
                    error_message=asset.get("message") or "video generation failed",
                )

        for item in items:
            if int(item.get("status") or 0) != StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING:
                continue
            scene_id = int(item["scene_id"])
            try:
                result = self.generate_video(
                    scene_id=scene_id,
                    user_id=int(job["user_id"]),
                    auth_token=job_session_token(job),
                    mode="image_to_video",
                    prompt=job.get("prompt"),
                    ratio=job.get("ratio"),
                    image_mode=batch_image_mode,
                    task_type=task_type_raw,
                    generation_snapshots=generation_snapshots,
                )
            except StoryboardCliError as exc:
                StoryboardImageBatchItemModel.update(
                    int(item["id"]),
                    status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED,
                    error_code=exc.error_code,
                    error_message=exc.message,
                    extra_json={"payload": exc.payload},
                )
                item["status"] = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED
                if int(job.get("stop_on_error") or 0):
                    break
                continue
            except Exception as exc:
                StoryboardImageBatchItemModel.update(
                    int(item["id"]),
                    status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED,
                    error_code="submit_error",
                    error_message=str(exc)[:512],
                )
                item["status"] = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED
                if int(job.get("stop_on_error") or 0):
                    break
                continue

            project_ids = result.get("project_ids") or []
            if not project_ids and result.get("ai_tool_id"):
                project_ids = [result["ai_tool_id"]]
            asset_ids = result.get("asset_ids") or []
            if not asset_ids and result.get("asset_id"):
                asset_ids = [result["asset_id"]]
            selected_asset_id = (
                result.get("selected_asset_id")
                or result.get("asset_id")
                or (asset_ids[0] if asset_ids else None)
            )
            StoryboardImageBatchItemModel.update(
                int(item["id"]),
                status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING,
                ai_tool_id=project_ids[0] if project_ids else None,
                asset_id=selected_asset_id,
                project_ids=project_ids,
                extra_json={
                    **(item.get('extra_json') if isinstance(item.get('extra_json'), dict) else {}),
                    "submission": result,
                    "video_type": result.get("video_type") or item.get("video_type"),
                },
            )
            item["status"] = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING
            item["project_ids"] = project_ids
            item["asset_id"] = selected_asset_id
            submitted_count += 1
            logger.info(
                "[video-batch-submit] job=%s item=#%s scene=%s asset=%s",
                job_id, item["id"], item["scene_id"], selected_asset_id,
            )

        self._update_image_batch_job_counts(job_id)
        return {"submitted_count": submitted_count}

    def _summarize_batch_items(self, items: List[Dict[str, Any]]) -> Dict[str, int]:
        """按 item.status（数字码）统计各状态计数。

        与 `_update_image_batch_job_counts` / status 接口共用同一口径，
        避免状态码判据在三处漂移。
        """
        pending = sum(1 for item in items if int(item.get("status") or 0) == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING)
        running = sum(1 for item in items if int(item.get("status") or 0) == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING)
        completed = sum(1 for item in items if int(item.get("status") or 0) == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_COMPLETED)
        failed = sum(1 for item in items if int(item.get("status") or 0) == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED)
        skipped = sum(1 for item in items if int(item.get("status") or 0) == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_SKIPPED)
        return {
            "total": len(items),
            "pending": pending,
            "running": running,
            "completed": completed,
            "failed": failed,
            "skipped": skipped,
        }

    def _persist_image_batch_planned_counts(self, job_id: int) -> None:
        """在 batch item 全部落库后调用一次，写入本次计划的 submitted_count（计划待生成数）。

        submitted_count 语义统一为「本轮计划提交的总数」= pending(待生成) + running(已有任务在跑)，
        该值一旦在 plan 阶段写入就不再随调度 tick 变化；实际进度由 status 接口的
        pending/running/completed 等聚合字段反映。这避免提交响应返回 0、轮询返回中间值、
        完成返回终值这种 0→N→M 跳变。
        """
        items = StoryboardImageBatchItemModel.list_by_job(int(job_id))
        counts = self._summarize_batch_items(items)
        planned_submitted = counts["pending"] + counts["running"]
        if counts["pending"] or counts["running"]:
            status = StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_RUNNING
        elif counts["failed"] and counts["completed"]:
            status = StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_PARTIAL
        elif counts["failed"]:
            status = StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_FAILED
        else:
            status = StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_COMPLETED
        StoryboardImageBatchJobModel.update(
            int(job_id),
            status=status,
            submitted_count=planned_submitted,
            completed_count=counts["completed"],
            failed_count=counts["failed"],
            skipped_count=counts["skipped"],
        )

    def _update_image_batch_job_counts(self, job_id: int) -> None:
        items = StoryboardImageBatchItemModel.list_by_job(int(job_id))
        counts = self._summarize_batch_items(items)
        if counts["pending"] or counts["running"]:
            status = StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_RUNNING
        elif counts["failed"] and counts["completed"]:
            status = StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_PARTIAL
        elif counts["failed"]:
            status = StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_FAILED
        else:
            status = StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_COMPLETED
        # 注意：submitted_count 不在此处更新。它表示「本轮计划待生成数」，
        # 只在 plan 阶段（_persist_image_batch_planned_counts）一次性写入；
        # 调度 tick 只推进 status/completed_count/failed_count/skipped_count。
        StoryboardImageBatchJobModel.update(
            int(job_id),
            status=status,
            completed_count=counts["completed"],
            failed_count=counts["failed"],
            skipped_count=counts["skipped"],
        )

    def _plan_image_batch_items(
        self,
        *,
        storyboard_id: int,
        asset_type: str,
        sequence_mode: str,
        limit: int,
        scene_ids: Optional[Sequence[int]] = None,
        existing_policy: str = StoryboardAutoGenerateConstants.IMAGE_EXISTING_POLICY_SKIP,
    ) -> List[Dict[str, Any]]:
        sequence_mode = self._normalize_sequence_mode(sequence_mode)
        scenes = StoryboardSceneModel.list_by_storyboard(int(storyboard_id)) or []
        requested = set(scene_ids) if scene_ids is not None else None
        items: List[Dict[str, Any]] = []
        previous_group_key: Optional[str] = None
        previous_item: Optional[Dict[str, Any]] = None
        previous_by_group: Dict[str, Dict[str, Any]] = {}
        missing_count = 0

        for order_index, scene in enumerate(scenes, start=1):
            scene_id = int(_get_field(scene, "id"))
            group_key = self._scene_group_key(scene, previous_group_key, storyboard_id)
            previous_group_key = group_key
            if requested is not None and scene_id not in requested:
                continue
            selected_asset = self._selected_asset_for_scene(scene, asset_type)
            status = "pending"
            batch_status = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING
            result_url = None
            asset_id = selected_asset.get("id") if selected_asset else None
            ai_tool_id = selected_asset.get("ai_tool_id") if selected_asset else None
            project_ids = [ai_tool_id] if ai_tool_id else []
            base_asset_id = asset_id

            should_regenerate = bool(
                selected_asset
                and selected_asset.get("result_url")
                and existing_policy == StoryboardAutoGenerateConstants.IMAGE_EXISTING_POLICY_REGENERATE
            )
            if selected_asset and selected_asset.get("result_url") and not should_regenerate:
                status = "already_ready"
                batch_status = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_COMPLETED
                result_url = selected_asset.get("result_url")
            elif (
                not should_regenerate
                and selected_asset
                and selected_asset.get("status") in StoryboardAutoGenerateConstants.RUNNING_STATUSES
            ):
                status = "already_running"
                batch_status = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING
            elif int(limit) > 0 and missing_count >= int(limit):
                status = "limit_reached"
                batch_status = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_SKIPPED
            else:
                missing_count += 1
                if should_regenerate:
                    status = "regenerate_pending"
                    asset_id = None
                    ai_tool_id = None
                    project_ids = []

            dependency_scene_id = None
            # 有机位的镜头用场景库照片和本镜 3D 截图锁场景，不再等前一镜，也不附前一镜成图。
            # 无 3D 的镜头仍按模式串：均衡同组，效果整集。有机位镜头仍计入 previous，
            # 这样排在它后面的无 3D 镜头继续引用它。
            if not _scene_has_three_scene_code(scene):
                if sequence_mode == StoryboardAutoGenerateConstants.SEQUENCE_MODE_BALANCED:
                    dependency_scene_id = (previous_by_group.get(group_key) or {}).get("scene_id")
                elif sequence_mode == StoryboardAutoGenerateConstants.SEQUENCE_MODE_QUALITY:
                    dependency_scene_id = (previous_item or {}).get("scene_id")

            item = {
                "scene_id": scene_id,
                "title": _get_field(scene, "title") or "",
                "sort_order": _get_field(scene, "sort_order"),
                "asset_type": asset_type,
                "group_key": group_key,
                "order_index": order_index,
                "dependency_scene_id": dependency_scene_id,
                "status": status,
                "batch_status": batch_status,
                "asset": selected_asset,
                "asset_id": asset_id,
                "ai_tool_id": ai_tool_id,
                "project_ids": project_ids,
                "result_url": result_url,
                "base_asset_id": base_asset_id,
            }
            items.append(item)
            if batch_status != StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_SKIPPED:
                previous_item = item
                previous_by_group[group_key] = item

        # 诊断日志：输出规划出的依赖图，确认同组串联链是否正确建立
        plan_lines = []
        for idx, it in enumerate(items, start=1):
            plan_lines.append(
                f"  item#{idx} scene={it['scene_id']} group={it.get('group_key')} "
                f"status={it.get('status')} dep_scene={it.get('dependency_scene_id')} "
                f"result_url={'yes' if it.get('result_url') else 'None'}"
            )
        logger.info(
            "[batch-plan] storyboard=%s mode=%s items=%d:\n%s",
            storyboard_id, sequence_mode, len(items), "\n".join(plan_lines) or "  (empty)",
        )
        return items

    def _normalize_requested_scene_ids(
        self,
        storyboard_id: int,
        scene_ids: Optional[Sequence[int]],
    ) -> Optional[List[int]]:
        """Validate an optional selected-scene scope without changing legacy all-scene calls."""
        if scene_ids is None:
            return None
        if isinstance(scene_ids, (str, bytes)) or not isinstance(scene_ids, Sequence):
            raise StoryboardCliError("invalid_scene_ids", "scene_ids must be an array")

        normalized: List[int] = []
        seen = set()
        for raw_id in scene_ids:
            try:
                scene_id = int(raw_id)
            except (TypeError, ValueError):
                raise StoryboardCliError("invalid_scene_ids", "scene_ids must contain integers")
            if scene_id <= 0:
                raise StoryboardCliError("invalid_scene_ids", "scene_ids must contain positive integers")
            if scene_id not in seen:
                seen.add(scene_id)
                normalized.append(scene_id)

        if not normalized:
            raise StoryboardCliError("empty_scene_ids", "scene_ids must not be empty")
        if len(normalized) > StoryboardAutoGenerateConstants.MAX_SELECTED_SCENE_COUNT:
            raise StoryboardCliError(
                "too_many_scene_ids",
                f"scene_ids exceeds {StoryboardAutoGenerateConstants.MAX_SELECTED_SCENE_COUNT}",
            )

        storyboard_scene_ids = {
            int(_get_field(scene, "id"))
            for scene in (StoryboardSceneModel.list_by_storyboard(int(storyboard_id)) or [])
        }
        invalid_ids = sorted(set(normalized) - storyboard_scene_ids)
        if invalid_ids:
            raise StoryboardCliError(
                "selection_stale",
                "some selected scenes do not belong to this storyboard",
                payload={"invalid_scene_ids": invalid_ids},
            )
        return sorted(normalized)

    def _scene_group_key(self, scene: Any, previous_group_key: Optional[str], storyboard_id: int) -> str:
        prompt_json = _parse_json(_get_field(scene, "prompt_json"), {}) or {}
        source = prompt_json.get("source") if isinstance(prompt_json, dict) else {}
        if isinstance(source, dict):
            for key in ("group_id", "group_name", "group_type"):
                value = source.get(key)
                if str(value or "").strip():
                    return f"group:{value}"
        return previous_group_key or f"manual:{storyboard_id}:0"

    def _normalize_sequence_mode(self, sequence_mode: Optional[str]) -> str:
        value = str(sequence_mode or StoryboardAutoGenerateConstants.DEFAULT_SEQUENCE_MODE).strip().lower()
        if value not in StoryboardAutoGenerateConstants.VALID_SEQUENCE_MODES:
            raise StoryboardCliError("invalid_sequence_mode", f"invalid sequence_mode: {sequence_mode}")
        return value

    def _normalize_video_image_mode(self, image_mode: Optional[str]) -> str:
        """规范化图生视频图片输入模式，默认 first_last_frame。"""
        value = str(image_mode or "first_last_frame").strip().lower()
        if value not in VALID_VIDEO_IMAGE_MODES:
            return "first_last_frame"
        return value

    def _batch_job_status_name(self, status: Any) -> str:
        value = int(status or 0)
        return {
            StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_PENDING: "pending",
            StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_RUNNING: "running",
            StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_COMPLETED: "completed",
            StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_FAILED: "failed",
            StoryboardAutoGenerateConstants.BATCH_JOB_STATUS_PARTIAL: "partial",
        }.get(value, "unknown")

    def _batch_item_status_name(self, status: Any) -> str:
        value = int(status or 0)
        return {
            StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING: "pending",
            StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING: "running",
            StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_COMPLETED: "completed",
            StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED: "failed",
            StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_SKIPPED: "skipped",
        }.get(value, "unknown")

    def _batch_item_summary(self, item: Dict[str, Any]) -> Dict[str, Any]:
        extra = item.get("extra_json") or {}
        if not isinstance(extra, dict):
            extra = {}
        return {
            "id": item.get("id"),
            "scene_id": item.get("scene_id"),
            "title": extra.get("title") or "",
            "sort_order": extra.get("sort_order"),
            "asset_type": item.get("asset_type"),
            "group_key": item.get("group_key"),
            "order_index": item.get("order_index"),
            "dependency_item_id": item.get("dependency_item_id"),
            "dependency_scene_id": extra.get("dependency_scene_id"),
            "status": self._batch_item_status_name(item.get("status")),
            "plan_status": extra.get("plan_status"),
            "existing_policy": extra.get("existing_policy") or StoryboardAutoGenerateConstants.IMAGE_EXISTING_POLICY_SKIP,
            "base_asset_id": extra.get("base_asset_id"),
            "waiting": extra.get("waiting") or "",
            "project_ids": item.get("project_ids") or [],
            "asset_id": item.get("asset_id"),
            "reference_item_id": item.get("reference_item_id"),
            "reference_url": item.get("reference_url"),
            "result_url": item.get("result_url"),
            "error_code": item.get("error_code"),
            "error_message": item.get("error_message"),
            "degraded_from_grid_to_single": bool(extra.get("degraded_from_grid_to_single")),
        }

    def split_from_script(
        self,
        storyboard_id: int,
        user_id: int,
        *,
        auth_token: str = "",
        model: Optional[str] = None,
        model_id: Optional[int] = None,
        vendor_id: Optional[int] = None,
        max_group_duration: int = 15,
        video_gen_mode: str = "first_last_frame",
        max_shot_duration: Optional[int] = None,
        force_medium_shot: bool = False,
        no_bg_music: bool = False,
        split_multi_dialogue: bool = False,
        language: str = "",
        dialogue_language: str = "",
        prompt_language: str = "",
        sequence_mode: str = "speed",
        force_overwrite_subscene_grids: bool = False,
        enable_director_stage: bool = False,
    ) -> Dict[str, Any]:
        """从剧本拆分生成分镜场景。

        已改为异步路径：创建持久化拆分任务后立即返回 task_id，实际拆分（LLM 解析、
        资产化、create_scenes、子场景九宫格）由 task/script_split_task.py worker 推进，
        与 generate-from-script 路由收敛到同一 worker（step_publish 处理 storyboard source）。
        这样避免同步阻塞约 7 分钟拖垮 asyncio 默认 ThreadPoolExecutor。
        调用方用 GET /api/script-split/tasks/{task_id} 轮询进度。
        """
        # 兼容旧 CLI/API 参数名，但不再允许覆盖已有子场景参考图。
        del force_overwrite_subscene_grids
        sequence_mode = self._normalize_sequence_mode(sequence_mode)
        if sequence_mode == StoryboardAutoGenerateConstants.SEQUENCE_MODE_QUALITY and Edition.is_community():
            raise StoryboardCliError("enterprise_only", "效果模式仅商业版支持")
        storyboard = StoryboardModel.get_by_id(int(storyboard_id))
        if not storyboard:
            raise StoryboardCliError("not_found", f"storyboard not found: {storyboard_id}")

        # 解析 model 三元组：config 里可能是 dict（{model,model_id,vendor_id}）也可能是 str。
        # 旧实现直接 str(dict) 会把 dict repr 当模型名拼进 URL 触发 404。
        resolved_model, resolved_model_id, resolved_vendor_id = self._resolve_split_model_context(
            storyboard, model, model_id, vendor_id
        )

        existing_scenes = StoryboardSceneModel.list_by_storyboard(int(storyboard_id))
        if existing_scenes:
            raise StoryboardCliError("scenes_exist", "storyboard already has scenes")

        script_id = _get_field(storyboard, "script_id")
        if not script_id:
            script = ScriptModel.get_by_episode(_get_field(storyboard, "world_id"), _get_field(storyboard, "episode_number") or 1)
            script_id = _get_field(script, "id") if script else None
        if not script_id:
            raise StoryboardCliError("script_not_found", "no script available for storyboard")

        script = ScriptModel.get_by_id(int(script_id))
        content = _get_field(script, "content") if script else None
        if not str(content or "").strip():
            raise StoryboardCliError("script_empty", "script content is empty")

        # 若 DB 里 script_id 缺失，补写（快速校验，不阻塞）
        if script_id != _get_field(storyboard, "script_id"):
            StoryboardModel.update(int(storyboard_id), script_id=int(script_id))

        # 构造 request_config，对齐 generate-from-script 路由的字段集。
        # worker 的 _normalize_request_config 会兜底 model 为 dict 的情况，但这里已解包成三元组。
        from config.constant import ScriptSplitConstants
        mode = str(video_gen_mode or "first_last_frame").strip().lower()
        if mode not in ("first_last_frame", "multi_reference"):
            mode = "first_last_frame"
        shot_cap = max_shot_duration if max_shot_duration not in (None, "") else max_group_duration
        try:
            shot_cap = int(shot_cap)
        except (TypeError, ValueError):
            shot_cap = int(max_group_duration)
        shot_cap = max(1, min(60, shot_cap))
        if mode == "multi_reference":
            max_group_duration = shot_cap
        try:
            StoryboardModel.patch_config_json(int(storyboard_id), {
                "videoImageMode": mode,
                "maxGroupDuration": shot_cap,
            })
        except Exception:
            logger.warning("split_from_script persist video_gen_mode failed storyboard=%s", storyboard_id)
        request_config = {
            "max_group_duration": int(max_group_duration),
            "video_gen_mode": mode,
            "max_shot_duration": shot_cap,
            "world_id": _get_field(storyboard, "world_id"),
            "model": resolved_model,
            "temperature": 0.5,
            "force_medium_shot": bool(force_medium_shot),
            "no_bg_music": bool(no_bg_music),
            "split_multi_dialogue": bool(split_multi_dialogue),
            "language": language or "",
            "dialogue_language": dialogue_language or language or "",
            "prompt_language": prompt_language or language or "",
            "vendor_id": resolved_vendor_id,
            "model_id": int(resolved_model_id) if resolved_model_id else 1,
            "enable_thinking": False,
            "thinking_effort": "medium",
            # 故事板发布专用配置：worker step_publish 据此走 storyboard source 发布
            "source": "storyboard",
            "storyboard_id": int(storyboard_id),
            "enable_qc": False,
            "qc_max_rounds": 1,
            "sequence_mode": sequence_mode,
            # 「生成 3D 导演台」开关（three_scene_code 生成前提）：与
            # generate-from-script 路由对齐。缺省 False（worker 会兜底常量）；
            # agent/CLI 拆 3D 故事板必须显式传 true。
            "enable_director_stage": bool(enable_director_stage),
        }

        # service 已在路由层 asyncio.to_thread 的子线程中执行，无活动事件循环，
        # asyncio.run 安全（与 _parse_script_to_shots_sync 的既有模式一致）。
        import asyncio as _asyncio
        from api.script_split import ScriptSplitPreconditionError, create_split_task
        try:
            task_id, is_new = _asyncio.run(
                create_split_task(
                    user_id=int(user_id),
                    source_type=ScriptSplitConstants.SOURCE_TYPE_STORYBOARD,
                    source_id=int(storyboard_id),
                    source_node_key=None,
                    script_content=str(content),
                    request_config=request_config,
                    auth_token=auth_token or None,
                )
            )
        except ScriptSplitPreconditionError as exc:
            # 剧本内容信息不足等前置校验失败：转 CLI 错误码，路由层返回 400 详情，
            # 不让 Agent 链路吃裸 ValueError（与 web 入口 400 通路对齐）。
            raise StoryboardCliError(exc.code, exc.message)

        return {
            "success": True,
            "storyboard_id": int(storyboard_id),
            "script_id": int(script_id),
            "message": "分镜拆分任务已创建" if is_new else "已有进行中的拆分任务",
            "status": "queued",
            "task_id": task_id,
            "status_url": f"/api/script-split/tasks/{task_id}",
        }

    def _require_user_id(self, user_id: Any) -> int:
        try:
            value = int(user_id)
        except (TypeError, ValueError):
            value = 0
        if value <= 0:
            raise StoryboardCliError("missing_user_id", "user_id is required")
        return value

    def _normalize_page(self, page: Any) -> int:
        try:
            value = int(page)
        except (TypeError, ValueError):
            value = 1
        return max(1, value)

    def _normalize_page_size(self, page_size: Any) -> int:
        try:
            value = int(page_size)
        except (TypeError, ValueError):
            value = StoryboardAgentReadConstants.DEFAULT_PAGE_SIZE
        value = max(1, value)
        return min(value, StoryboardAgentReadConstants.MAX_PAGE_SIZE)

    def _record_belongs_to_user(self, record: Any, user_id: int) -> bool:
        record_user_id = _get_field(record, "user_id")
        if record_user_id in (None, ""):
            return True
        try:
            return int(record_user_id) == int(user_id)
        except (TypeError, ValueError):
            return False

    def _ensure_world_for_user(self, world_id: int, user_id: int) -> Any:
        try:
            world_id_value = int(world_id)
        except (TypeError, ValueError):
            raise StoryboardCliError("invalid_parameter", "world_id must be an integer")
        world = WorldModel.get_by_id(world_id_value)
        if not world:
            raise StoryboardCliError("not_found", f"world not found: {world_id}")
        if not self._record_belongs_to_user(world, user_id):
            raise StoryboardCliError("forbidden", "world does not belong to current user")
        return world

    def _ensure_storyboard_for_user(self, storyboard_id: int, user_id: Optional[int]) -> Any:
        try:
            storyboard_id_value = int(storyboard_id)
        except (TypeError, ValueError):
            raise StoryboardCliError("invalid_parameter", "storyboard_id must be an integer")
        storyboard = StoryboardModel.get_by_id(storyboard_id_value)
        if not storyboard:
            raise StoryboardCliError("not_found", f"storyboard not found: {storyboard_id}")
        if user_id is not None and not self._record_belongs_to_user(storyboard, int(user_id)):
            raise StoryboardCliError("forbidden", "storyboard does not belong to current user")
        return storyboard

    def _ensure_script_for_user(self, script_id: int, user_id: int) -> Any:
        try:
            script_id_value = int(script_id)
        except (TypeError, ValueError):
            raise StoryboardCliError("invalid_parameter", "script_id must be an integer")
        script = ScriptModel.get_by_id(script_id_value)
        if not script:
            raise StoryboardCliError("script_not_found", f"script not found: {script_id}")
        if not self._record_belongs_to_user(script, user_id):
            raise StoryboardCliError("forbidden", "script does not belong to current user")
        world_id = _get_field(script, "world_id")
        if not world_id:
            raise StoryboardCliError("script_missing_world", f"script has no world_id: {script_id}")
        self._ensure_world_for_user(world_id, user_id)
        return script

    def _storyboard_config(self, storyboard: Any) -> Dict[str, Any]:
        return _parse_json(_get_field(storyboard, "config_json"), {}) or {}

    @staticmethod
    def _coerce_split_model_id(model_id: Any) -> Optional[int]:
        """把存储/入参里的 model_id 宽容归一为数值 ID。

        历史存储可能把 "vendor:模型名" 复合串当 model_id 存下，裸 int() 会
        ValueError 使接口 500；无法还原时返回 None（走模型名 + 默认 vendor）。
        """
        from llm.llm_client_factory import coerce_model_id_or_none
        return coerce_model_id_or_none(model_id)

    def _normalize_script_split_model_selection(
        self,
        model: Optional[Any],
        *,
        model_id: Optional[int] = None,
        vendor_id: Optional[int] = None,
    ) -> Any:
        """规范化 selectedScriptSplitLlmModel 的字符串/对象两种存储形式。"""
        if isinstance(model, dict):
            model_name = str(model.get("model") or model.get("name") or "").strip()
            if model_id in (None, ""):
                model_id = model.get("model_id") or model.get("id")
            if vendor_id in (None, ""):
                vendor_id = model.get("vendor_id") or model.get("vendorId")
        else:
            model_name = str(model or "").strip()

        if not model_name:
            model_name = StoryboardAgentCommandConstants.DEFAULT_SCRIPT_SPLIT_MODEL
        if model_id in (None, "") and vendor_id in (None, ""):
            return model_name
        return {
            "model": model_name,
            "model_id": self._coerce_split_model_id(model_id),
            "vendor_id": int(vendor_id) if vendor_id not in (None, "") else None,
        }

    def _world_script_split_model_preference(
        self, user_id: int, world_id: int
    ) -> Tuple[Any, Optional[str]]:
        try:
            preference = UserPreferencesModel.get(
                str(user_id),
                str(world_id),
                StoryboardAgentCommandConstants.SCRIPT_SPLIT_MODEL_PREFERENCE_TYPE,
            )
            if preference:
                return self._normalize_script_split_model_selection(preference.get_value()), None
        except Exception as exc:
            logger.warning(
                "读取世界 %s 的剧本拆分模型偏好失败: %s", world_id, exc
            )
            return (
                StoryboardAgentCommandConstants.DEFAULT_SCRIPT_SPLIT_MODEL,
                "读取世界级拆分模型偏好失败，已使用服务端默认模型",
            )
        return StoryboardAgentCommandConstants.DEFAULT_SCRIPT_SPLIT_MODEL, None

    def _save_world_script_split_model_preference(
        self, user_id: int, world_id: int, selection: Any
    ) -> Tuple[bool, Optional[str]]:
        try:
            UserPreferencesModel.upsert(
                str(user_id),
                str(world_id),
                StoryboardAgentCommandConstants.SCRIPT_SPLIT_MODEL_PREFERENCE_TYPE,
                selection,
            )
            return True, None
        except Exception as exc:
            logger.error(
                "保存世界 %s 的剧本拆分模型偏好失败: %s", world_id, exc
            )
            return False, "故事板已保存，但世界级拆分模型偏好同步失败"

    def _resolve_split_model_context(
        self,
        storyboard: Any,
        model: Optional[Any] = None,
        model_id: Optional[int] = None,
        vendor_id: Optional[int] = None,
    ) -> tuple:
        """解析剧本拆分 LLM 模型三元组 (model, model_id, vendor_id)。

        selectedScriptSplitLlmModel 在前端可能存成 dict
        ({name/model/model_id/vendor_id}) 而非字符串。直接 str(dict) 会把整个
        dict 的 repr 当模型名，一路传到 gemini_client._build_url 拼进
        models/{model}:generateContent 触发 404。这里统一解包，逻辑与
        storyboard_first_frame_grid_service._llm_model_context 完全对齐。

        优先级：显式入参 > config_json > 默认模型。
        """
        # 显式入参优先
        explicit_model = ""
        if isinstance(model, dict):
            explicit_model = str(model.get("model") or model.get("name") or "").strip()
            if model_id in (None, ""):
                model_id = model.get("model_id") or model.get("id")
            if vendor_id in (None, ""):
                vendor_id = model.get("vendor_id") or model.get("vendorId")
        elif model not in (None, ""):
            explicit_model = str(model).strip()

        if explicit_model:
            resolved_model = explicit_model
        else:
            selected = self._storyboard_config(storyboard).get("selectedScriptSplitLlmModel")
            if isinstance(selected, dict):
                resolved_model = str(selected.get("model") or selected.get("name") or "").strip()
                if model_id in (None, ""):
                    model_id = selected.get("model_id") or selected.get("id")
                if vendor_id in (None, ""):
                    vendor_id = selected.get("vendor_id") or selected.get("vendorId")
            else:
                resolved_model = str(selected or "").strip()

        if not resolved_model:
            resolved_model = StoryboardAgentCommandConstants.DEFAULT_SCRIPT_SPLIT_MODEL
        return (
            resolved_model,
            self._coerce_split_model_id(model_id),
            int(vendor_id) if vendor_id not in (None, "") else None,
        )

    def _resolve_image_task_type(self, storyboard: Any, task_type: Optional[int]) -> Optional[int]:
        if task_type not in (None, ""):
            return int(task_type)
        # CLI 与 Storyboard Web 偏好严格隔离；未显式指定时由 CLI 五槽位偏好解析。
        return None

    def _filter_page_by_user(self, result: Dict[str, Any], user_id: int) -> Dict[str, Any]:
        out = dict(result or {})
        data = out.get("data") or []
        filtered = [item for item in data if self._record_belongs_to_user(item, user_id)]
        out["data"] = filtered
        if len(filtered) != len(data):
            out["total"] = len(filtered)
        return out

    def _script_payload(self, script: Any, *, include_content: bool) -> Dict[str, Any]:
        payload = _to_dict(script)
        content = payload.get("content") or ""
        payload["content_length"] = len(str(content))
        if not include_content:
            payload.pop("content", None)
        return payload

    def _world_payload(self, world: Any, *, include_full_story_outline: bool = False) -> Dict[str, Any]:
        payload = _to_dict(world)
        story_outline = str(payload.get("story_outline") or "")
        preview, truncated = self._story_outline_preview(story_outline)
        payload["story_outline_preview"] = preview
        payload["story_outline_truncated"] = truncated
        if not include_full_story_outline:
            payload["story_outline"] = preview
        return payload

    def _story_outline_preview(self, story_outline: str) -> Tuple[str, bool]:
        text = story_outline or ""
        keep = StoryboardAgentReadConstants.STORY_OUTLINE_PREVIEW_CHARS
        if len(text) <= keep * 2:
            return text, False
        return f"{text[:keep]}...{text[-keep:]}", True

    def _scene_summary(self, scene: Any, *, index: int) -> Dict[str, Any]:
        scene_id = int(_get_field(scene, "id"))
        prompt_json = _parse_json(_get_field(scene, "prompt_json"), {}) or {}
        scene_desc = prompt_json.get("scene_desc") if isinstance(prompt_json, dict) else None
        # 3D 空间/审查预判标记（与 shot_conformity 模块 has_three_ref 同名同口径）：
        # has_three_scene_code=False → 审查不受理；code 有而截图无 → 审查降级
        # （无机位截图，把握有限），agent 生图前即可预判。
        has_three_code = _scene_has_three_scene_code(scene)
        has_three_ref = bool(
            isinstance(prompt_json, dict)
            and str(prompt_json.get("three_shot_ref_image") or "").strip()
        )
        return {
            "scene_id": scene_id,
            "index": index,
            "title": _get_field(scene, "title") or "",
            "summary": scene_desc or _get_field(scene, "video_prompt") or "",
            "duration": _get_field(scene, "duration"),
            "sort_order": _get_field(scene, "sort_order"),
            "has_three_scene_code": has_three_code,
            "has_three_ref": has_three_ref,
            "asset_status": {
                "first_frame": self._scene_asset_summary(scene, "first_frame"),
                "last_frame": self._scene_asset_summary(scene, "last_frame"),
                "video": self._scene_asset_summary(scene, "video"),
            },
        }

    def _scene_asset_summary(self, scene: Any, asset_type: str) -> Dict[str, Any]:
        url_field = {
            "first_frame": "first_frame_url",
            "last_frame": "last_frame_url",
            "video": "video_url",
        }[asset_type]
        asset_id = _get_field(scene, _asset_selected_field(asset_type))
        return {
            "selected_asset_id": int(asset_id) if asset_id not in (None, "") else None,
            "result_url": _public_upload_url(_get_field(scene, url_field)),
        }

    def _resolve_insert_neighbors(
        self,
        *,
        storyboard_id: int,
        scenes: Sequence[Any],
        prev_scene_id: Optional[int],
        next_scene_id: Optional[int],
    ) -> Tuple[Optional[int], Optional[int]]:
        ordered_ids = [int(_get_field(scene, "id")) for scene in scenes if _get_field(scene, "id") not in (None, "")]
        id_set = set(ordered_ids)

        if prev_scene_id is not None and prev_scene_id not in id_set:
            self._ensure_scene_belongs_to_storyboard(prev_scene_id, storyboard_id)
        if next_scene_id is not None and next_scene_id not in id_set:
            self._ensure_scene_belongs_to_storyboard(next_scene_id, storyboard_id)

        if prev_scene_id is None and next_scene_id is None:
            if ordered_ids:
                return ordered_ids[-1], None
            return None, None

        if prev_scene_id is not None and next_scene_id is None and prev_scene_id in ordered_ids:
            index = ordered_ids.index(prev_scene_id)
            return prev_scene_id, ordered_ids[index + 1] if index + 1 < len(ordered_ids) else None

        if next_scene_id is not None and prev_scene_id is None and next_scene_id in ordered_ids:
            index = ordered_ids.index(next_scene_id)
            return ordered_ids[index - 1] if index > 0 else None, next_scene_id

        return prev_scene_id, next_scene_id

    def _ensure_scene_belongs_to_storyboard(self, scene_id: int, storyboard_id: int) -> Any:
        scene = StoryboardSceneModel.get_by_id(int(scene_id))
        if not scene:
            raise StoryboardCliError("not_found", f"scene not found: {scene_id}")
        if int(_get_field(scene, "storyboard_id") or 0) != int(storyboard_id):
            raise StoryboardCliError(
                "scene_storyboard_mismatch",
                f"scene {scene_id} does not belong to storyboard {storyboard_id}",
            )
        return scene

    def _compute_scene_insert_sort(
        self,
        storyboard_id: int,
        prev_scene_id: Optional[int],
        next_scene_id: Optional[int],
    ) -> float:
        prev_sort = self._scene_sort_value(prev_scene_id)
        next_sort = self._scene_sort_value(next_scene_id)
        mid = compute_sort_between(prev_sort, next_sort)
        if is_precision_exhausted(mid, prev_sort, next_sort):
            StoryboardSceneModel.rebalance(int(storyboard_id))
            prev_sort = self._scene_sort_value(prev_scene_id)
            next_sort = self._scene_sort_value(next_scene_id)
            mid = compute_sort_between(prev_sort, next_sort)
        return float(mid)

    def _scene_sort_value(self, scene_id: Optional[int]) -> Optional[float]:
        if scene_id is None:
            return None
        scene = StoryboardSceneModel.get_by_id(int(scene_id))
        if not scene:
            raise StoryboardCliError("not_found", f"scene not found: {scene_id}")
        sort_order = _get_field(scene, "sort_order")
        return float(sort_order) if sort_order is not None else None

    def _json_dict_param(self, value: Any, name: str) -> Optional[Dict[str, Any]]:
        if value in (None, ""):
            return None
        if isinstance(value, dict):
            return value
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except Exception:
                raise StoryboardCliError("invalid_parameter", f"{name} must be a JSON object")
            if isinstance(parsed, dict):
                return parsed
        raise StoryboardCliError("invalid_parameter", f"{name} must be a JSON object")

    def _page_summary(self, page: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "total": page.get("total", 0),
            "page": page.get("page", 1),
            "page_size": page.get("page_size", 0),
            "data": page.get("data") or [],
        }

    def _finalize_submission(
        self,
        *,
        scene_id: int,
        user_id: int,
        asset_type: str,
        mode: str,
        result: Dict[str, Any],
        reference_images: Optional[Sequence[str]] = None,
        select_result: bool = False,
    ) -> Dict[str, Any]:
        if not isinstance(result, dict):
            raise StoryboardCliError("submit_failed", "submitter returned invalid result")
        if result.get("success") is False:
            raise StoryboardCliError("submit_failed", str(result.get("error") or "submission failed"), payload=result)

        project_ids = _project_ids(result)
        if not project_ids:
            raise StoryboardCliError("missing_project_ids", "generation submitted without project_ids", payload=result)

        bind_result = self.bind_projects(
            scene_id,
            user_id,
            asset_type,
            project_ids,
            select_result=select_result,
        )
        return {
            "success": True,
            "scene_id": int(scene_id),
            "mode": mode,
            "project_ids": project_ids,
            "status": result.get("status") or "submitted",
            "model_used": result.get("model_used"),
            # 顶层对齐 generate-video 路径的 computing_power 字段，前端直读无需挖 submission
            "computing_power": result.get("computing_power_total") or result.get("computing_power_required"),
            "reference_images": list(reference_images or []),
            **bind_result,
            "submission": result,
        }

    def _stamp_plate_isolation_meta(
        self,
        project_ids: Sequence[int],
        *,
        entities: Sequence[str],
        meta: Dict[str, Any],
    ) -> None:
        """把机位隔离自检元数据盖进 ai_tools.extra_config.plate_isolation。

        只盖有点名清单的镜（entities 为空的镜没有可判定特征，自检无事可做）。
        盖章失败只打日志：自检兜底是增强路径，不得影响已提交的生成任务。
        """
        if not entities:
            return
        payload = {
            "entities": [str(name) for name in entities],
            "attempt": int(meta.get("attempt") or 1),
            "plate_suppressed": bool(meta.get("plate_suppressed")),
        }
        for tool_id in project_ids:
            try:
                tool = AIToolsModel.get_by_id(int(tool_id))
                if tool is None:
                    continue
                extra = parse_extra_config_dict(getattr(tool, "extra_config", None))
                extra["plate_isolation"] = payload
                AIToolsModel.update_only_fields(
                    int(tool_id),
                    extra_config=json.dumps(extra, ensure_ascii=False),
                )
            except Exception as exc:
                logger.warning(
                    "[plate-isolation] ai_tools=%s 盖章失败（自检兜底跳过）: %s",
                    tool_id, exc,
                )

    def _load_scene_pair(self, scene_id: int) -> Tuple[Any, Any]:
        scene = StoryboardSceneModel.get_by_id(int(scene_id))
        if not scene:
            raise StoryboardCliError("not_found", f"scene not found: {scene_id}")
        storyboard = StoryboardModel.get_by_id(_get_field(scene, "storyboard_id"))
        if not storyboard:
            raise StoryboardCliError("not_found", f"storyboard not found for scene: {scene_id}")
        return scene, storyboard

    def _load_dialogue_characters(self, dialogues: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
        ids = _dedupe([d.get("character_id") for d in dialogues if isinstance(d, dict)])
        characters: List[Dict[str, Any]] = []
        for character_id in ids:
            character = CharacterModel.get_by_id(int(character_id))
            if character:
                characters.append(_to_dict(character))
        return characters

    def _merge_named_items(
        self,
        *groups: Sequence[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        merged: List[Dict[str, Any]] = []
        seen = set()
        for group in groups:
            for item in group or []:
                marker = item.get("id") or item.get("name")
                if marker in (None, ""):
                    marker = json.dumps(item, ensure_ascii=False, sort_keys=True)
                marker = str(marker)
                if marker in seen:
                    continue
                seen.add(marker)
                merged.append(item)
        return merged

    def _prompt_text(self, prompt_json: Dict[str, Any]) -> str:
        parts: List[str] = []

        def visit(value: Any) -> None:
            if isinstance(value, dict):
                for sub_value in value.values():
                    visit(sub_value)
            elif isinstance(value, list):
                for sub_value in value:
                    visit(sub_value)
            elif value is not None:
                parts.append(str(value))

        visit(prompt_json)
        return "\n".join(parts)

    def _visual_prompt_text(self, prompt_json: Dict[str, Any], scene: Any = None) -> str:
        parts: List[str] = []
        excluded_keys = {
            "props",
            "props_present",
            "characters",
            "characters_present",
            "character_desc",
            "location",
            "source",
        }

        def visit(value: Any, key: str = "") -> None:
            if key in excluded_keys:
                return
            if isinstance(value, dict):
                for sub_key, sub_value in value.items():
                    visit(sub_value, str(sub_key))
            elif isinstance(value, list):
                for sub_value in value:
                    visit(sub_value)
            elif value is not None:
                parts.append(str(value))

        visit(prompt_json)
        video_prompt = _get_field(scene, "video_prompt") if scene is not None else None
        if video_prompt:
            parts.append(str(video_prompt))
        return "\n".join(parts)

    def _extract_character_names_from_prompt(
        self,
        prompt_json: Dict[str, Any],
        scene: Any = None,
        video_prompt: str = "",
        known_character_names: Optional[Sequence[str]] = None,
    ) -> List[str]:
        """Extract character tags for reference matching.

        Align with build_storyboard_reference_items / video_workflow shot frame:
        only `【【角色名】】` in image/video prompt fields count. Known library
        names written as single-layer `【名】` or extra-layer brackets are
        normalized first. Also keep legacy `[[name]]` markers from the same
        visual text for backward compatibility.
        """
        prompt_video = video_prompt or (_get_field(scene, "video_prompt") if scene is not None else "") or ""
        names = list(extract_storyboard_reference_names(
            prompt_json,
            prompt_video,
            known_character_names=known_character_names,
        ).get("characters") or [])
        # Legacy ASCII markers in the same prompt fields used by reference matching.
        text_parts = [
            (prompt_json or {}).get("scene_desc") or "",
            (prompt_json or {}).get("opening_frame_description") or "",
            (prompt_json or {}).get("image_prompt") or "",
            prompt_video or (prompt_json or {}).get("video_prompt") or "",
        ]
        text = "\n".join(str(part) for part in text_parts if part)
        for match in re.findall(r"\[\[([^\]]+)\]\]", text):
            name = match.strip()
            if name:
                names.append(name)
        return _dedupe(names)

    def _resolve_prompt_characters(
        self,
        prompt_json: Dict[str, Any],
        world_id: Any,
        scene: Any = None,
        video_prompt: str = "",
    ) -> List[Dict[str, Any]]:
        """Resolve each prompt-tagged character name from the world library.

        Does not depend on script-split presence lists: a user-added
        `【【新角色】】` is looked up the same way as original tags (mirrors
        video_workflow collectShotFrameRefImages per-tag lookup).
        """
        characters, _missing = self._resolve_prompt_characters_ex(
            prompt_json, world_id, scene=scene, video_prompt=video_prompt
        )
        return characters

    def _resolve_prompt_characters_ex(
        self,
        prompt_json: Dict[str, Any],
        world_id: Any,
        scene: Any = None,
        video_prompt: str = "",
    ) -> tuple:
        """同 _resolve_prompt_characters，但额外返回未在角色库中命中的标记名单。

        Returns:
            (characters, missing_names)：missing_names 为提示词携带【【】】标记
            但世界角色库查不到的角色名（此前仅静默跳过，现回传前端提示）。
        """
        if not world_id:
            return [], []
        characters: List[Dict[str, Any]] = []
        missing_names: List[str] = []
        known_names = load_known_character_names(
            world_id, getattr(CharacterModel, "list_names_by_world", None)
        )
        for name in self._extract_character_names_from_prompt(
            prompt_json,
            scene=scene,
            video_prompt=video_prompt,
            known_character_names=known_names,
        ):
            try:
                character = CharacterModel.get_by_name(int(world_id), name)
            except Exception as exc:
                logger.warning(
                    "[storyboard-ref] character lookup failed name=%r world_id=%s err=%s",
                    name,
                    world_id,
                    exc,
                )
                character = None
            if character:
                characters.append(_to_dict(character))
            else:
                logger.warning(
                    "[storyboard-ref] tagged character not found in world library: "
                    "name=%r world_id=%s",
                    name,
                    world_id,
                )
                missing_names.append(name)
        return characters, missing_names

    def _extract_prop_names_from_prompt_text(self, prompt_text: str) -> List[str]:
        names: List[str] = []
        for match in re.findall(r"〖〖([^〗]+)〗〗", prompt_text or ""):
            name = match.strip()
            if name:
                names.append(name)
        return _dedupe(names)

    def _resolve_location(self, prompt_json: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        location_data = prompt_json.get("location")
        location_id = None
        if isinstance(location_data, dict):
            location_id = location_data.get("db_id") or location_data.get("id") or location_data.get("location_db_id")
        source = prompt_json.get("source") if isinstance(prompt_json.get("source"), dict) else {}
        location_id = location_id or source.get("location_db_id")
        if location_id:
            location = LocationModel.get_by_id(int(location_id))
            if location:
                return _to_dict(location)
        return location_data if isinstance(location_data, dict) else None

    def _check_location_grid_readiness(self, context: Dict[str, Any], *, sequence_mode: Optional[str] = None, force_bypass: bool = False) -> None:
        """
        外部 location grid readiness check（Phase 6）。

        若当前 scene 引用的 location 缺少 reference_image，按 sequence_mode 决定是否阻止生图：
          - quality（效果模式，严格）：缺图就阻止（无论是否有运行中九宫格任务），强制等待九宫格完成。
            保证首帧质量，不降级走 t2i。批量调度器对 quality 阻止有重试上限保护（QUALITY_WAIT_MAX_TICKS）。
          - balanced/speed（均衡/速度模式，宽松）：仅在九宫格任务运行中时阻止等待；
            缺图+无运行中任务则放行，走 t2i 兜底（保证生图不卡住）。
            运行中任务但等待超过 BALANCED_LOCATION_REFERENCE_WAIT_MAX_TICKS 时，
            调用方传 force_bypass=True 跳过检查降级走 t2i（防止九宫格卡死导致永久等待）。

        判定矩阵：
          | reference_image | 运行中任务 | quality 模式     | balanced/speed 模式 |
          |-----------------|------------|------------------|---------------------|
          | 有              | (任意)     | READY 放行       | READY 放行          |
          | 缺              | 有         | WAITING_GRID 阻止| WAITING_GRID 阻止（≤BALANCED超时后force_bypass降级）|
          | 缺              | 无         | WAITING_GRID 阻止| 放行(t2i 兜底)      |

        quality 模式下"缺图+无任务"抛 WAITING_GRID 时 payload 带 quality_mode=True，
        供调度器做重试上限降级（避免九宫格彻底失败时死锁）。
        """
        from config.constant import LocationReferenceStatus, StoryboardAutoGenerateConstants
        from model.grid_image_tasks import GridImageTasksModel

        # 降级路径：balanced/speed 等待已超时，强制跳过检查走 t2i
        if force_bypass:
            return

        location = context.get("location")
        if not isinstance(location, dict):
            return
        # 已有参考图，无需等待
        if location.get("reference_image"):
            return
        # 解析 location DB id
        loc_db_id = location.get("id") or location.get("db_id") or location.get("location_db_id")
        try:
            loc_db_id_int = int(loc_db_id) if loc_db_id else None
        except (TypeError, ValueError):
            loc_db_id_int = None

        is_quality_mode = (sequence_mode or "").strip().lower() == StoryboardAutoGenerateConstants.SEQUENCE_MODE_QUALITY
        has_running = bool(loc_db_id_int) and GridImageTasksModel.has_running_grid_for_entity(loc_db_id_int)

        if has_running:
            # 缺图 + 有运行中任务 → 所有模式都阻止等待
            logger.info(
                "[location-readiness] location db_id=%s reference_image 缺失，"
                "九宫格任务运行中 → waiting_location_grid_reference", loc_db_id_int,
            )
            raise StoryboardCliError(
                LocationReferenceStatus.WAITING_GRID,
                f"location db_id={loc_db_id_int} 参考图生成中，等待九宫格完成",
                payload={"location_db_id": loc_db_id_int},
            )

        # 缺图 + 无运行中任务
        if is_quality_mode:
            # 效果模式：严格阻止，强制等待九宫格提交/完成（避免 t2i 降级导致质量下降）
            # payload 带 quality_mode=True，调度器据此做重试上限降级
            logger.info(
                "[location-readiness] location db_id=%s reference_image 缺失且无运行中任务，"
                "quality 模式 → 严格阻止生图（等待九宫格提交）", loc_db_id_int,
            )
            raise StoryboardCliError(
                LocationReferenceStatus.WAITING_GRID,
                f"location db_id={loc_db_id_int} 缺少参考图，效果模式要求等待九宫格生成",
                payload={"location_db_id": loc_db_id_int, "quality_mode": True},
            )
        # 均衡/速度模式：放行，走 t2i 兜底（保证生图不卡住），保持原静默降级行为

    def _resolve_props(
        self,
        prompt_json: Dict[str, Any],
        world_id: Any = None,
        scene: Any = None,
    ) -> List[Dict[str, Any]]:
        props_items = prompt_json.get("props")
        if not isinstance(props_items, list):
            props_items = []
        prompt_text = self._visual_prompt_text(prompt_json, scene=scene)
        marked_names = set(self._extract_prop_names_from_prompt_text(prompt_text))
        out: List[Dict[str, Any]] = []

        if world_id:
            for name in marked_names:
                try:
                    prop = PropsModel.get_by_name(int(world_id), name)
                except Exception:
                    prop = None
                if prop:
                    out.append(_to_dict(prop))

        for item in props_items:
            if not isinstance(item, dict):
                continue
            item_name = str(item.get("name") or "").strip()
            if item_name and item_name not in marked_names and item_name not in prompt_text:
                continue
            prop_id = item.get("db_id") or item.get("props_db_id") or item.get("id")
            prop = None
            if prop_id:
                try:
                    prop = PropsModel.get_by_id(int(prop_id))
                except Exception:
                    prop = None
            if not prop and world_id and item_name:
                try:
                    prop = PropsModel.get_by_name(int(world_id), item_name)
                except Exception:
                    prop = None
            out.append(_to_dict(prop) if prop else item)

        if world_id:
            try:
                world_props = PropsModel.list_by_world(int(world_id), page=1, page_size=1000).get("data", [])
            except Exception:
                world_props = []
            for prop in world_props:
                name = prop.get("name")
                if name and name in prompt_text:
                    out.append(prop)
        return self._merge_named_items(out)

    def _selected_assets(self, scene: Any) -> Dict[str, Optional[Dict[str, Any]]]:
        selected: Dict[str, Optional[Dict[str, Any]]] = {}
        for asset_type in ("first_frame", "last_frame", "video"):
            asset_id = _get_field(scene, _asset_selected_field(asset_type))
            selected[asset_type] = self._asset_info(asset_id) if asset_id else None
        return selected

    def _selected_asset_for_scene(self, scene: Any, asset_type: str) -> Optional[Dict[str, Any]]:
        asset_id = _get_field(scene, _asset_selected_field(asset_type))
        return self._asset_info(asset_id) if asset_id else None

    def _normalize_batch_limit(self, limit: Optional[int]) -> int:
        """归一化 batch limit。

        - limit 缺省/空 → UNLIMITED_BATCH_LIMIT (0)，表示规划全部缺失场景、不截断；
        - 显式传 0 → 同样视为无限制（与缺省一致，便于调用方显式表达）；
        - 显式传正整数 → clamp 到 [1, MAX_BATCH_LIMIT]。
        """
        unlimited = StoryboardAutoGenerateConstants.UNLIMITED_BATCH_LIMIT
        max_limit = StoryboardAutoGenerateConstants.MAX_BATCH_LIMIT
        if limit in (None, ""):
            return unlimited
        try:
            value = int(limit)
        except (TypeError, ValueError):
            return unlimited
        if value <= 0:
            return unlimited
        return max(1, min(value, max_limit))

    def _asset_info(self, asset_id: Any) -> Optional[Dict[str, Any]]:
        """读取 scene_asset；result_url 优先用 asset 自身，tool 仅作兜底。

        宫格拆分后多个 first_frame asset 共享同一 ai_tool：
        - asset.result_url = 单格 first_frame/...
        - ai_tools.result_url = 整张宫格 temp/...
        若无条件用 tool 覆盖，批量图生视频会误用宫格图作输入（故事板 #15 复现）。
        对齐 api/storyboard.py::_asset_task_info。
        """
        asset = StoryboardSceneAssetModel.get_by_id(int(asset_id))
        if not asset:
            return None
        info = _to_dict(asset)
        asset_result = (info.get("result_url") or "").strip()
        tool_id = info.get("ai_tool_id")
        if tool_id:
            tool = AIToolsModel.get_by_id(int(tool_id))
            tool_info = _to_dict(tool) if tool else None
            if tool_info:
                info["ai_tool"] = tool_info
                info["status"] = tool_info.get("status")
                info["message"] = tool_info.get("message")
                tool_result = (tool_info.get("result_url") or "").strip()
                # 仅当 asset 尚无 result_url 时用 tool 兜底；已有单格结果绝不覆盖
                if asset_result:
                    info["result_url"] = _public_upload_url(asset_result)
                elif tool_result:
                    info["result_url"] = _public_upload_url(tool_result)
                else:
                    info["result_url"] = None
        elif asset_result:
            info["result_url"] = _public_upload_url(asset_result)
        return info

    def _compose_image_prompt(
        self,
        scene: Any,
        storyboard: Any,
        prompt_json: Dict[str, Any],
        characters: Sequence[Dict[str, Any]],
        location: Optional[Dict[str, Any]],
        props: Sequence[Dict[str, Any]],
        composition_directive: Optional[str] = None,
    ) -> str:
        # 提示词只保留「画面本身需要呈现」的文本信息：
        #   画风(style) + 构图(composition_preference) + 画面描述(scene_desc)
        #   + 镜头景别(perspective) + 光照(lighting)
        # 构图倾向 2026-12-08 起不再进入提示词（append_storyboard_visual_suffix
        # 由总开关控制）；此处仍透传取值，供开关回滚时恢复旧行为。
        # 不再拼接 location/character/prop 的名字与设定描述：
        # 这些实体的视觉特征已通过「参考图 + 参考图说明（图N是角色/道具/场景：...）」
        # 由生图模型识别。把设定档案（尤其道具的「规格/功能/背景/剧情作用/象征意义」、
        # 场景的「类型/规模/剧情作用」、角色外貌）塞进文本会浪费 token 且干扰画面，
        # 也与「角色外貌交给角色库/参考图」的解析规则保持一致。
        del characters, props  # 保留签名以兼容调用方；角色/道具设定仍不拼接
        parts = [
            prompt_json.get("scene_desc"),
            prompt_json.get("perspective"),
            prompt_json.get("lighting"),
        ]
        # 空间提示词（storyboard_spatial_prompt_plan.md P3，D1）：**非 3D 镜**
        # 的空间层来自 spatial_prompt 原文（无 3D 可冲突）；**3D 镜不读**——
        # 空间层 100% 由构图指令（含【机位朝向与背景】派生段）承载，叙事里的
        # 空间句进不了空间层（事故根因链第 4 环的隔离）。
        if (
            SpatialPromptConstants.SPATIAL_PROMPT_ENABLED
            and not str(prompt_json.get("three_scene_code") or "").strip()
        ):
            spatial_prompt = str(prompt_json.get("spatial_prompt") or "").strip()
            if spatial_prompt:
                parts.append(spatial_prompt)
        # 有 3D 结构事实时会移除 location 写实图，材质改由这段文字承接；
        # 只取 material_caption（材质/色调），不引入场景名、剧情作用或空间设定。
        material_caption = (
            location.get("material_caption") if isinstance(location, dict)
            else getattr(location, "material_caption", None)
        )
        if str(material_caption or "").strip():
            parts.append(
                "环境材质（只参考材质与色调，不改变 3D 空间结构）："
                + str(material_caption).strip()
            )
        title = _get_field(scene, "title")
        if title:
            parts.insert(0, title)
        prompt_text = "\n".join(str(part).strip() for part in parts if str(part or "").strip())
        if composition_directive:
            # 构图指令放最前，只补充机位距离和画面左右。
            # 不指定画面主体：物体特写不必因此改成人物的脸和身体。
            prompt_text = composition_directive + "\n" + prompt_text
        return append_storyboard_visual_suffix(
            prompt_text,
            style=_get_field(storyboard, "style"),
            composition_preference=_get_field(storyboard, "composition_preference"),
        )

    def _collect_reference_images(
        self,
        storyboard: Any,
        characters: Sequence[Dict[str, Any]],
        location: Optional[Dict[str, Any]],
        props: Sequence[Dict[str, Any]],
        selected_assets: Dict[str, Optional[Dict[str, Any]]],
    ) -> List[str]:
        urls: List[str] = []
        urls.append(_get_field(storyboard, "style_reference_image"))
        for item in characters:
            urls.extend(_extract_reference_urls(item))
        if location:
            urls.extend(_extract_reference_urls(location))
        for prop in props:
            urls.extend(_extract_reference_urls(prop))
        for asset in selected_assets.values():
            if asset and asset.get("result_url"):
                urls.append(asset["result_url"])
        return _dedupe([_public_upload_url(url) for url in urls])

    def _collect_reference_image_items(
        self,
        prompt_json: Dict[str, Any],
        video_prompt: str,
        characters: Sequence[Dict[str, Any]],
        location: Optional[Dict[str, Any]],
        props: Sequence[Dict[str, Any]],
        world_id: Any = None,
    ) -> List[Dict[str, Any]]:
        """Build reference items from prompt tags; each tagged role is resolved independently.

        Mirrors video_workflow shot-frame collection: user-added `【【角色】】` that were
        not in the original split still resolve via world library lookup.
        """
        character_list = list(characters or [])
        known_names = load_known_character_names(
            world_id, getattr(CharacterModel, "list_names_by_world", None)
        )
        if not known_names:
            known_names = [
                str(item.get("name") or "").strip()
                for item in character_list
                if str(item.get("name") or "").strip()
            ]
        tagged_names = extract_storyboard_reference_names(
            prompt_json,
            video_prompt,
            known_character_names=known_names,
        ).get("characters") or []
        by_name = {
            str(item.get("name") or "").strip(): item
            for item in character_list
            if str(item.get("name") or "").strip()
        }
        if world_id not in (None, ""):
            for name in tagged_names:
                if name in by_name:
                    continue
                try:
                    character = CharacterModel.get_by_name(int(world_id), name)
                except Exception as exc:
                    logger.warning(
                        "[storyboard-ref] character lookup failed name=%r world_id=%s err=%s",
                        name,
                        world_id,
                        exc,
                    )
                    character = None
                if character:
                    data = _to_dict(character)
                    character_list.append(data)
                    by_name[name] = data
                else:
                    logger.warning(
                        "[storyboard-ref] tagged character not found in world library: "
                        "name=%r world_id=%s",
                        name,
                        world_id,
                    )

        raw_items = build_storyboard_reference_items(
            prompt_json=prompt_json,
            video_prompt=video_prompt,
            characters=character_list,
            props=list(props or []),
            location=location,
            known_character_names=known_names,
        )
        role_names_with_url = {
            str(item.get("name") or "").strip()
            for item in raw_items
            if item.get("type") == "角色" and item.get("url")
        }
        for name in tagged_names:
            if name not in role_names_with_url:
                logger.warning(
                    "[storyboard-ref] tagged character has no usable reference image: name=%r",
                    name,
                )

        items: List[Dict[str, Any]] = []
        seen = set()
        source_type_map = {
            "角色": "character",
            "道具": "prop",
            "场景": "location",
        }
        for item in raw_items:
            url = _public_upload_url(item.get("url"))
            if not url or url in seen:
                continue
            seen.add(url)
            item_type = item.get("type") or "参考图"
            name = item.get("name") or ""
            variant_label = item.get("variant_label") or ""
            display_label = f"{item_type}：{name}" if name else item_type
            if variant_label:
                display_label = f"{display_label}，{variant_label}"
            items.append({
                "type": item_type,
                "source_type": source_type_map.get(item_type, "reference"),
                "name": name,
                "variant_label": variant_label,
                "label": display_label,
                "url": url,
            })
        # 对面空场景图（scene_plate_angle_cache，docs/storyboard/scene_plate_angle_cache.md）：
        # |Δ|≥90° 的分镜，用该场景该画幅的一张对面图替换场景库照片。
        # 对面图存 location 级 reference_images，复用优先绝不另建；偏角不到 90°、
        # 对面图被清或无基准时返回 None，保持默认照片。
        # 2026-12-07 起默认停用（SCENE_PLATE_INJECTION_ENABLED=False）：场景项改由
        # generate_image 里的「场景顶视图」替换，对面图不再是必需的机位补偿信号。
        # 这里只影响 scene_context 的参考图清单（成图审查等旁路消费），置 True 即回滚。
        plate_override = (
            resolve_scene_plate_override(prompt_json, location)
            if StoryboardFeatureFlags.SCENE_PLATE_INJECTION_ENABLED
            else None
        )
        if plate_override:
            plate_url = _public_upload_url(plate_override.get("url"))
            if plate_url and plate_url not in seen:
                loc_item = next(
                    (item for item in items if item.get("source_type") == "location"),
                    None,
                )
                if loc_item is not None:
                    seen.discard(loc_item.get("url"))
                    seen.add(plate_url)
                    loc_item["url"] = plate_url
                    loc_item["variant_label"] = _scene_plate_legend_note()
                    loc_item["label"] = (
                        f"场景：{loc_item.get('name') or ''}，{_scene_plate_legend_note()}"
                        if loc_item.get("name") else _scene_plate_legend_note()
                    )
                else:
                    # 场景库无照片（未发过场景项）但桶图已建：补一张场景项
                    loc_name = str((location or {}).get("name") or "")
                    seen.add(plate_url)
                    items.append({
                        "type": "场景",
                        "source_type": "location",
                        "name": loc_name,
                        "variant_label": _scene_plate_legend_note(),
                        "label": f"场景：{loc_name}，{_scene_plate_legend_note()}" if loc_name else _scene_plate_legend_note(),
                        "url": plate_url,
                    })
        # 3D 空间参考图（three_scene_code 按机位渲染的快照）：排在角色/道具/场景
        # 参考之后，前一分镜（source_image）由 _with_source_image_legend 继续追加。
        spatial_item = build_spatial_reference_item(prompt_json)
        if spatial_item:
            url = _public_upload_url(spatial_item.get("url"))
            if url and url not in seen:
                seen.add(url)
                items.append({
                    "type": spatial_item["type"],
                    "source_type": spatial_item["source_type"],
                    "name": "",
                    "label": spatial_item["type"],
                    "url": url,
                })
        return items

    def _resolve_source_image(self, context: Dict[str, Any], source_image: Optional[str]) -> str:
        if source_image and source_image not in {"selected_first_frame", "selected_last_frame"}:
            return source_image
        selected_key = "last_frame" if source_image == "selected_last_frame" else "first_frame"
        asset = context["selected_assets"].get(selected_key)
        if asset and asset.get("result_url"):
            return asset["result_url"]
        raise StoryboardCliError("source_image_missing", f"{selected_key} image is not ready")

    def _resolve_image_edit_urls(
        self,
        context: Dict[str, Any],
        source_image: Optional[str],
        reference_urls: Sequence[str],
    ) -> List[str]:
        urls: List[str] = []
        urls.extend(reference_urls)
        if source_image:
            urls.append(self._resolve_source_image(context, source_image))
        resolved = _dedupe([_public_upload_url(url) for url in urls])
        if not resolved:
            raise StoryboardCliError("source_image_missing", "image_edit requires at least one reference image")
        return [str(url) for url in resolved]

    def _with_source_image_legend(
        self,
        reference_items: Sequence[Dict[str, Any]],
        context: Dict[str, Any],
        source_image: Optional[str],
    ) -> List[Dict[str, Any]]:
        """Append the previous-frame (source_image) as an asset legend item.

        Keeps the reference legend aligned with the image-edit URL queue: when
        the previous storyboard frame is appended after role/prop/location
        references, the legend gets a matching "图N是前一分镜。" entry so the
        image model knows what each URL represents.
        """
        if not source_image:
            return list(reference_items)
        try:
            resolved_source = self._resolve_source_image(context, source_image)
        except StoryboardCliError:
            return list(reference_items)
        public_source = _public_upload_url(resolved_source)
        if not public_source:
            return list(reference_items)
        existing_urls = {item.get("url") for item in reference_items}
        if public_source in existing_urls:
            return list(reference_items)
        legend_items = list(reference_items)
        legend_items.append({
            "type": "前一分镜",
            "source_type": "asset",
            "name": "",
            "label": "前一分镜",
            "url": public_source,
        })
        return legend_items

    def _append_reference_prompt_suffix(
        self,
        prompt: str,
        reference_items: Sequence[Dict[str, Any]],
    ) -> str:
        if not reference_items:
            return prompt
        normalized = []
        fallback_lines = []
        source_type_map = {
            "character": "角色",
            "prop": "道具",
            "location": "场景",
            "style": "全局画风参考图",
            "asset": "前一分镜",
        }
        for index, item in enumerate(reference_items, start=1):
            item_type = item.get("type") or source_type_map.get(item.get("source_type") or "")
            name = item.get("name") or ""
            if item_type:
                # item_type alone is enough (e.g. asset legend with empty name),
                # which build_reference_legend renders as "图N是{type}。".
                normalized.append({
                    "type": item_type,
                    "name": name,
                    "url": item.get("url") or "",
                    # 保留来源：append_reference_legend 据此追加 3D 参考优先级
                    # （three_shot 与 spatial_reference 是两种不同截图入口）。
                    "source_type": item.get("source_type"),
                })
            else:
                fallback_lines.append(f"图{index}是{item.get('label') or '参考图'}。")
        if normalized and not fallback_lines:
            # 门窗那句按需注入：只有构图指令含【门窗状态】才拼（本镜有门且判定为关闭）
            prompt = append_reference_legend(
                prompt, normalized,
                include_door_note=COMPOSITION_DOOR_STATE_MARKER in str(prompt or ""),
            )
        elif fallback_lines:
            suffix = "\n".join(fallback_lines)
            prompt = f"{prompt}\n\n参考图说明：\n{suffix}"
        # 空间参考图除图例外还需使用说明：人偶是站位示意不是外观，防止生图
        # 模型把素色人偶造型/灰蓝色调当成最终画面（外观以角色参考图为准）。
        if has_3d_composition_reference(list(reference_items)):
            prompt = f"{prompt}\n\n{SPATIAL_REFERENCE_USAGE_NOTE}"
        # 3D 俯视鸟瞰图（2026-12-07 起全镜必传）：绿点=本镜机位的语义原先靠
        # scene_plate 的「机位归属」隔离指令段传达，对面图停用后该段不再生成，
        # 故在此补一条常驻说明段。
        if has_shot_top_view_item(list(reference_items)):
            prompt = f"{prompt}\n\n{SHOT_TOP_VIEW_USAGE_NOTE}"
        # 「3D 场景平面图」（绑定 GLB 的场景顶替鸟瞰图位的那张）：蓝点 = 本镜机位、
        # 扇形 = 拍摄范围、上方 = 画面深处；只说明布局，不得照抄成俯视构图。
        if has_shot_plan_item(list(reference_items)):
            prompt = f"{prompt}\n\n{SHOT_PLAN_USAGE_NOTE}"
        # 场景顶视图（照片衍生）：声明它只提供材质/陈设外观，不得覆盖 3D 空间
        # 结构与本镜机位——防止模型照抄顶视图的俯视构图。
        if has_scene_photo_topview_item(list(reference_items)):
            prompt = f"{prompt}\n\n{SCENE_PHOTO_TOPVIEW_USAGE_NOTE}"
        if has_scene_wide_item(list(reference_items)):
            prompt = f"{prompt}\n\n{SCENE_WIDE_USAGE_NOTE}"
        return prompt

    def _scene_has_video_reference_inputs(self, scene_id: int) -> bool:
        """全能参考规划：无首帧时，是否仍有角色/场景/道具/画风参考图可提交。"""
        try:
            context = self.scene_context(int(scene_id))
            urls, _items = self._collect_video_reference_bundle(context, "multi_reference")
            return bool(urls)
        except StoryboardCliError:
            return False
        except Exception as exc:
            logger.warning(
                "_scene_has_video_reference_inputs: scene=%s 检查参考图失败: %s",
                scene_id,
                exc,
            )
            return False

    def _selected_frame_url(self, context: Dict[str, Any], asset_type: str) -> str:
        selected = context.get("selected_assets") or {}
        asset = selected.get(asset_type) or {}
        if not isinstance(asset, dict):
            return ""
        return _public_upload_url(asset.get("result_url"))

    def apply_collected_frame_mentions(
        self,
        *,
        prompt: str,
        urls: Sequence[str],
        items: Sequence[Dict[str, Any]],
        image_mode: str,
        context: Optional[Dict[str, Any]] = None,
        task_id: Optional[int] = None,
        frame_first_url: Any = _FRAME_URL_UNSET,
        frame_last_url: Any = _FRAME_URL_UNSET,
    ) -> Tuple[str, List[str], List[Dict[str, Any]]]:
        """全能参考下按 @首帧图 / @尾帧图 重排参考图（排图，不裁图）。

        返回 (prompt, urls, items)。参考图不再按实现方裁剪（混合 webapp 六槽
        全容量接收）。缺图时抛 StoryboardCliError，调用方不得建任务。
        frame_* 为 _FRAME_URL_UNSET 时用分镜已选首尾帧；传入空字符串表示
        界面上没有这张图。
        """
        context = context or {}
        if frame_first_url is _FRAME_URL_UNSET:
            first_url = self._selected_frame_url(context, "first_frame")
        else:
            first_url = _public_upload_url(frame_first_url)
        if frame_last_url is _FRAME_URL_UNSET:
            last_url = self._selected_frame_url(context, "last_frame")
        else:
            last_url = _public_upload_url(frame_last_url)

        try:
            rewritten, next_urls, next_items = prepare_frame_mentions(
                prompt,
                urls,
                items,
                image_mode=image_mode,
                first_url=first_url,
                last_url=last_url,
            )
        except FrameMentionError as exc:
            raise StoryboardCliError(exc.code, exc.message) from exc
        return rewritten, next_urls, next_items

    def _collect_video_reference_bundle(
        self,
        context: Dict[str, Any],
        image_mode: str,
        extra_urls: Optional[Sequence[str]] = None,
    ) -> Tuple[List[str], List[Dict[str, Any]]]:
        """收集图生视频 URL 与对齐的图例项。空列表表示当前模式没有可用图片。

        全能参考顺序（去重保序，供 V2 多镜收集复用）：
        选中首帧（可选）→ 角色/场景/道具 → 全局画风 → 用户额外上传。
        """
        image_mode = self._normalize_video_image_mode(image_mode)
        selected = context.get("selected_assets") or {}
        first_url = _public_upload_url((selected.get("first_frame") or {}).get("result_url"))
        last_url = _public_upload_url((selected.get("last_frame") or {}).get("result_url"))
        if first_url and self._is_storyboard_grid_composite_url(first_url):
            raise StoryboardCliError(
                "invalid_first_frame_for_video",
                "选中首帧指向宫格整图，请确认分镜已拆分并选中单格 first_frame 资产",
                payload={"first_frame_url": first_url},
            )

        urls: List[str] = []
        items: List[Dict[str, Any]] = []
        seen = set()

        def _add(url: Any, item: Optional[Dict[str, Any]] = None) -> None:
            public = _public_upload_url(url)
            if not public or public in seen:
                return
            seen.add(public)
            urls.append(public)
            if item:
                packed = dict(item)
                packed["url"] = public
                items.append(packed)

        if image_mode == "first_last_frame":
            _add(first_url)
            _add(last_url)
        elif image_mode == "first_last_with_ref":
            _add(first_url)
            _add(last_url)
            for ref_item in context.get("reference_image_items") or []:
                if isinstance(ref_item, dict):
                    _add(ref_item.get("url"), ref_item)
            for extra in extra_urls or []:
                _add(extra)
        elif image_mode == "multi_reference":
            if first_url:
                _add(first_url, {
                    "type": "分镜图",
                    "source_type": "asset",
                    "name": "",
                    "label": "分镜图",
                })
            for ref_item in context.get("reference_image_items") or []:
                if isinstance(ref_item, dict):
                    _add(ref_item.get("url"), ref_item)
            storyboard = context.get("storyboard")
            style_ref = _get_field(storyboard, "style_reference_image") if storyboard else None
            if style_ref:
                _add(style_ref, {
                    "type": "全局画风参考图",
                    "source_type": "style",
                    "name": "",
                    "label": "全局画风参考图",
                })
            for extra in extra_urls or []:
                _add(extra, {
                    "type": "参考图",
                    "source_type": "reference",
                    "name": "",
                    "label": "用户上传参考图",
                })
        else:
            raise StoryboardCliError("invalid_image_mode", f"invalid image_mode: {image_mode}")
        return urls, items

    def _resolve_video_image_urls(self, context: Dict[str, Any], image_mode: str) -> str:
        urls, _items = self._collect_video_reference_bundle(context, image_mode)
        if not urls:
            raise StoryboardCliError("source_image_missing", "image_to_video requires at least one image url")
        return ",".join(str(url) for url in urls)

    @staticmethod
    def _is_storyboard_grid_composite_url(url: Any) -> bool:
        value = str(url or "").lower()
        if not value:
            return False
        if "/storyboard/temp/" in value:
            return True
        if "/grid/" in value or "grid_result" in value or "grid-image" in value:
            return True
        return False

    def _build_storyboard_scenes_from_parsed_script(self, parsed_data: dict, style: str = "") -> List[dict]:
        character_db_map = self._build_character_db_map(parsed_data)
        character_name_map = self._build_character_name_map(parsed_data)
        mention_names = [name for name in character_name_map.values() if name]
        location_map = self._build_location_map(parsed_data)
        prop_map = self._build_prop_map(parsed_data)
        spatial_world = parsed_data.get("spatial_world") if isinstance(parsed_data.get("spatial_world"), dict) else None
        scenes: List[dict] = []

        for group in parsed_data.get("shot_groups") or []:
            group_name = group.get("group_name") or ""
            group_type = group.get("group_type") or ""
            # act_name：优先用 group.act_title（LLM 显式输出的幕名），其次从 group_name 剥掉 " - 片段N" 后缀
            raw_act = group.get("act_title") or group.get("act")
            if raw_act:
                act_name = str(raw_act).strip() or None
            elif group_name:
                _cleaned = re.sub(r"\s*-\s*片段\d+$", "", str(group_name)).strip()
                act_name = _cleaned or None
            else:
                act_name = None
            for shot in group.get("shots") or []:
                scene_index = len(scenes) + 1
                location = location_map.get(str(shot.get("location_id"))) or {}
                location_name = shot.get("location_name") or location.get("name") or ""
                location_db_id = shot.get("db_location_id", location.get("location_db_id"))
                camera_angle = shot.get("camera_angle") or ""
                shot_type = shot.get("shot_type") or ""

                shot_props = []
                for prop_id in shot.get("props_present") or []:
                    prop = prop_map.get(str(prop_id)) or {}
                    shot_props.append({
                        "id": prop.get("id") or prop_id,
                        "name": prop.get("name") or "",
                        "db_id": prop.get("db_id") or prop.get("props_db_id"),
                    })

                character_names = []
                for raw_character_id in shot.get("characters_present") or []:
                    name = character_name_map.get(str(raw_character_id))
                    if name:
                        character_names.append(name)

                dialogues = []
                for dialogue in shot.get("dialogue") or []:
                    text = str(dialogue.get("text") or "").strip()
                    if not text:
                        continue
                    dialogues.append({
                        "character_id": self._dialogue_character_id(dialogue, character_db_map),
                        "text": text,
                        "speed": 1.0,
                        "volume": 100,
                    })

                from services.storyboard_scene_type import resolve_scene_video_type
                resolved_video_type, presentation_meta = resolve_scene_video_type(shot, dialogues)

                scene_desc = self._compact_join([
                    shot.get("opening_frame_description"),
                    shot.get("scene_detail"),
                ])
                video_prompt = self._compact_join([
                    shot.get("description"),
                    shot.get("scene_detail"),
                    shot.get("action"),
                    f"镜头运动：{shot.get('camera_movement')}" if shot.get("camera_movement") else None,
                    f"叙事目的：{shot.get('narrative_purpose')}" if shot.get("narrative_purpose") else None,
                ])
                if mention_names:
                    scene_desc = normalize_character_mention_tokens(scene_desc, mention_names)
                    video_prompt = normalize_character_mention_tokens(video_prompt, mention_names)

                prompt_payload = {
                    "perspective": self._compact_join([camera_angle, shot_type], " / "),
                    "style": style or parsed_data.get("style") or "",
                    "scene_desc": scene_desc,
                    "character_desc": "、".join(dict.fromkeys(character_names)),
                    "location": {
                        "id": location_db_id,
                        "name": location_name,
                    },
                    "props": shot_props,
                    "source": {
                        "group_id": group.get("group_id"),
                        "group_name": group_name,
                        "group_type": group_type,
                        "shot_id": shot.get("shot_id"),
                        "shot_number": shot.get("shot_number"),
                        "location_id": shot.get("location_id"),
                        "location_name": location_name,
                        "location_db_id": location_db_id,
                        "narrative_purpose": shot.get("narrative_purpose"),
                        "difficulty_reason": shot.get("difficulty_reason"),
                    },
                }
                if spatial_world:
                    prompt_payload["spatial_world"] = spatial_world
                if isinstance(shot.get("spatial_layout"), dict):
                    prompt_payload["spatial_layout"] = shot.get("spatial_layout")

                scenes.append({
                    "title": f"分镜{scene_index}",
                    "duration": max(1.0, self._safe_float(shot.get("duration"), 5.0)),
                    "difficulty": SceneDifficulty.normalize(shot.get("difficulty")),
                    "act_name": act_name,
                    "prompt": prompt_payload,
                    "video_prompt": video_prompt,
                    "video_type": resolved_video_type,
                    # 音源口径：新分镜默认视频原声，配音落地后保持、不自动切 TTS
                    # （与 api/storyboard.py 拆分建分镜一致，见 docs/storyboard/storyboard_timeline_playback.md）
                    "audio_embedded": True,
                    "video_config": {
                        "shot_type": shot_type,
                        "camera_angle": camera_angle,
                        "camera_movement": shot.get("camera_movement") or "",
                        **presentation_meta,
                    },
                    "dialogues": dialogues,
                })

        return scenes

    def _compact_join(self, parts: Sequence[Optional[str]], sep: str = "\n") -> str:
        return sep.join(str(part).strip() for part in parts if str(part or "").strip())

    def _safe_int(self, value: Any, default: int = 0) -> int:
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default

    def _safe_float(self, value: Any, default: float = 0.0) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    def _build_character_db_map(self, parsed_data: dict) -> Dict[str, Optional[int]]:
        return {
            str(character.get("id")): character.get("character_db_id")
            for character in (parsed_data.get("characters") or [])
            if character.get("id")
        }

    def _build_character_name_map(self, parsed_data: dict) -> Dict[str, str]:
        return {
            str(character.get("id")): character.get("name") or ""
            for character in (parsed_data.get("characters") or [])
            if character.get("id")
        }

    def _build_location_map(self, parsed_data: dict) -> Dict[str, dict]:
        return {
            str(location.get("id")): location
            for location in (parsed_data.get("locations") or [])
            if location.get("id")
        }

    def _build_prop_map(self, parsed_data: dict) -> Dict[str, dict]:
        return {
            str(prop.get("id")): prop
            for prop in (parsed_data.get("props") or [])
            if prop.get("id")
        }

    def _dialogue_character_id(
        self,
        dialogue: dict,
        character_db_map: Dict[str, Optional[int]],
    ) -> Optional[int]:
        raw_character_id = dialogue.get("character_id")
        if raw_character_id is None:
            return None
        db_character_id = character_db_map.get(str(raw_character_id))
        if db_character_id is None:
            return None
        return self._safe_int(db_character_id, None)

    def export_check(
        self,
        storyboard_id: int,
        user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """导出前核查：检查所有分镜素材完整性，返回缺失清单。"""
        from services.storyboard_export_service import collect_export_plan

        self._ensure_storyboard_for_user(storyboard_id, user_id)

        plan = collect_export_plan(int(storyboard_id))
        details: List[Dict[str, Any]] = []
        ready_count = 0
        missing_count = 0

        for sc in plan.scenes:
            has_visual = sc.visual_type != "none"
            has_audio = len(sc.audios) > 0
            is_ready = has_visual and not sc.missing
            if is_ready:
                ready_count += 1
            else:
                missing_count += 1
            details.append({
                "index": sc.index,
                "scene_id": sc.scene_id,
                "title": sc.title,
                "visual_type": sc.visual_type,
                "audios": len(sc.audios),
                "missing": list(sc.missing),
                "ready": is_ready,
            })

        return {
            "success": True,
            "storyboard_id": int(storyboard_id),
            "title": plan.title,
            "episode_number": plan.episode_number,
            "total_scenes": len(plan.scenes),
            "ready_scenes": ready_count,
            "missing_scenes": missing_count,
            "details": details,
        }

    def export_full_video(
        self,
        storyboard_id: int,
        user_id: int,
        *,
        include_subtitles: bool = True,
    ) -> Dict[str, Any]:
        """导出整集视频：合成 MP4 + 上传 CDN，返回 download_url。"""
        import asyncio
        import os as _os
        from services.storyboard_export_service import (
            collect_export_plan,
            materialize_package_files,
            build_merged_video,
            upload_local_file_to_cdn,
            make_work_dir,
            cleanup_dir,
        )

        self._ensure_storyboard_for_user(storyboard_id, user_id)

        work = None
        try:
            work = make_work_dir(int(storyboard_id))
            plan = collect_export_plan(int(storyboard_id))
            if not plan.scenes:
                raise StoryboardCliError("no_scenes", "故事板没有分镜，无法导出")
            materialize_package_files(plan, _os.path.join(work, "package"))
            local_path = build_merged_video(
                plan, work, burn_subtitles=include_subtitles
            )
            download_url, filename = asyncio.run(
                upload_local_file_to_cdn(local_path, content_type="video/mp4")
            )
            return {
                "success": True,
                "download_url": download_url,
                "filename": filename,
            }
        finally:
            if work:
                cleanup_dir(work)

    def export_package(
        self,
        storyboard_id: int,
        user_id: int,
    ) -> Dict[str, Any]:
        """导出素材压缩包：打包 zip + 上传 CDN，返回 download_url。"""
        import asyncio
        from services.storyboard_export_service import (
            collect_export_plan,
            build_package_zip,
            upload_local_file_to_cdn,
            make_work_dir,
            cleanup_dir,
        )

        self._ensure_storyboard_for_user(storyboard_id, user_id)

        work = None
        try:
            work = make_work_dir(int(storyboard_id))
            plan = collect_export_plan(int(storyboard_id))
            if not plan.scenes:
                raise StoryboardCliError("no_scenes", "故事板没有分镜，无法导出")
            zip_path = build_package_zip(plan, work)
            download_url, filename = asyncio.run(
                upload_local_file_to_cdn(zip_path, content_type="application/zip")
            )
            return {
                "success": True,
                "download_url": download_url,
                "filename": filename,
            }
        finally:
            if work:
                cleanup_dir(work)

    def _parse_script_to_shots_sync(self, **kwargs) -> Dict[str, Any]:
        import asyncio
        from llm.script_parser import parse_script_to_shots

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(parse_script_to_shots(**kwargs))
        raise StoryboardCliError("event_loop_running", "split_from_script CLI cannot run inside an active event loop")
