"""
Storyboard API - 故事板后端接口

路由前缀: /api/storyboard
所有 DB 操作均为同步 pymysql，在异步路由中必须用 asyncio.to_thread() 包装。
"""
import asyncio
import json
import logging
import math
import os
import re
import traceback
import uuid
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Request, Header, File, Form, UploadFile
from fastapi import Query as QueryParam
from fastapi.responses import JSONResponse, StreamingResponse
from perseids_server.utils.permission import require_permission
from perseids_server.client import async_make_perseids_request

from api.auth_identity import (
    normalize_authorization_token as _auth_header_token,
    resolve_authorization_user_id as _resolve_auth_user_id,
)
from perseids_server.utils.auth_identity import (
    get_auth_user_id,
    ensure_owner,
)

from config.constant import (
    Edition, Action,
    TASK_TYPE_GENERATE_VIDEO, TASK_TYPE_GENERATE_AUDIO,
    TASK_STATUS_QUEUED, AI_TOOL_STATUS_PENDING, AI_AUDIO_STATUS_PENDING,
    AI_TOOL_STATUS_WAITING_PARAM_PREPARE,
    H3_KFREF_IMAGE_PROMPT_NOTE_MAX_CHARS,
    StoryboardAutoGenerateConstants,
    StoryboardAudioGenerateConstants,
    StoryboardDigitalHumanConstants,
    StoryboardAgentCommandConstants,
    normalize_dialogue_tts_speed,
    SceneDifficulty,
    MediaConstants,
    MediaGenerationMode,
    MediaGenerationSurface,
    MediaGenerationType,
    IMAGE_MODE_EXTRA_CONFIG_KEY,
    FaceMaskPromptConstants,
    SpatialPromptConstants,
)
from config.config_util import get_config, get_dynamic_config_value
from config.unified_config import (
    DriverImplementation,
    SceneVideoType,
    UnifiedConfigRegistry,
    TaskTypeId,
    TaskCategory,
    ImageMode,
    SEEDANCE_FACE_MASK_DRIVER_KEYS,
)
from utils.project_path import (
    get_upload_subdir,
    generate_upload_filename,
    build_upload_url,
    resolve_upload_url_to_local_path,
)
from utils.video_compressor import get_video_info
from utils.computing_power import get_computing_power_for_task
from utils.content_moderation_error import is_content_moderation_user_message
from model.storyboard import (
    StoryboardModel, StoryboardSceneModel,
    StoryboardDialogueModel, StoryboardDialogueAudioModel,
    StoryboardSceneAssetModel,
    compute_sort_between, is_precision_exhausted,
)
from model.ai_tools import AIToolsModel
from model.ai_audio import AIAudioModel
from model.tasks import TasksModel
from model.character import CharacterModel
from model.location import LocationModel
from model.world import WorldModel
from model.script import ScriptModel
from model.user_tokens import UserTokensModel
from model.user_preferences import UserPreferencesModel
from model.video_voice_replace import VideoVoiceReplaceJobModel
from services.voice_replace.enqueue import enqueue_scene_job
from services.image_describe import describe_image
from services.storyboard_reference_prompt_service import (
    append_storyboard_visual_suffix,
    append_voice_casting_note,
    append_voice_reference_note,
    build_voice_casting_note,
    collect_character_voice_references,
    extract_speaking_character_ids,
    normalize_character_mention_tokens,
)
from utils.resource_access import (
    get_user_id_from_header,
    ensure_resource_access,
    ensure_owner_or_admin_view,
    ensure_world_access,
    is_admin_user,
)
from model.users import UsersModel
from services.storyboard_agent_cli_service import StoryboardCliError
from services.storyboard_frame_mention import (
    prompt_has_frame_mention,
    read_explicit_frame_url,
)
from task.pipeline_drivers.h3_prompt_optimize_util import has_quoted_dialogue
from services.storyboard_agent_command_service import StoryboardAgentCommandService
from services.storyboard_batch_operation_service import (
    StoryboardBatchOperationError,
    batch_delete_storyboard_scenes,
)
from services.storyboard_asset_service import (
    StoryboardAssetDeleteError,
    StoryboardAssetSelectError,
    delete_storyboard_scene_asset,
    resolve_scene_generation_bindings,
    select_storyboard_scene_asset,
)
from services.storyboard_voiceover_bootstrap_service import (
    StoryboardVoiceoverBootstrapService,
)
from services.storyboard_reference_prompt_service import build_reference_legend, reference_urls
from services.storyboard_spatial import (
    aspect_from_ratio,
    build_spatial_prompt_context,
    build_three_scene,
    build_three_code_preview,
    compose_chain,
    extract_last_set_camera,
    normalize_three_scene_code,
    repair_code_sequence,
)
from services.storyboard_spatial.three_code import (
    SCENE_START_MARKER,
    append_anchor_lines,
    audit_anchor_constraints,
    audit_entrance,
    audit_three_scene_code,
    audit_world_code,
    extract_anchor_cameras,
    extract_entrances,
    extract_last_set_camera,
    find_fixture_prop_id_conflicts,
    find_world_narrative_calls,
    namespace_fixture_prop_ids,
    parse_stage_blocks,
    refresh_load_env_urls,
    rewrite_fixture_prop_references,
    split_world_and_camera,
    world_bounds,
)
from services.storyboard_spatial.actor_palette import (
    compute_storyboard_actor_palette,
    make_location_world_code_resolver,
)
from services.storyboard_spatial.env_glbs import env_glb_from_row, location_world_code
from services.storyboard_spatial.three_framing import parse_three_code
# 相邻镜越轴判定（社区公共测量层，读侧只诊断不改机位）。
from services.storyboard_spatial.three_axis import detect_axis_crossings
# 取景/锚定修复已迁 enterprise 包，经门面 Provider 委托。
from services.storyboard_spatial import repair_framing_sequence, repair_slot_anchor_sequence
# 3D 底图隔离校验与成图一致性审查（商业实现）已迁 enterprise 包，
# 经门面 Provider 委托。审查路由不在导入期挂载（此时商业 Provider 尚未注册），
# 见文件末尾 mount_shot_conformity_router（server.py 在 enterprise 加载后挂到 app）。
from services.storyboard_spatial import (
    build_shot_conformity_router,
    get_spatial_provider,
    is_available as is_spatial_available,
    run_plate_isolation_check_sync,
    spawn_shot_conformity_review,
)
from services.storyboard_spatial.exceptions import StoryboardEnterpriseFeatureRequired


def _spatial_capability_gate():
    """3D 空间商业路由的统一能力门（显式商业请求 fail-closed）。

    未注册商业 Provider（社区版/旧商业包/注册中途失败）时返回与
    spatial-previews 相同形态的 403 enterprise_only 响应；已注册则放行，
    授权状态由商业实现内每次调用再校验。
    """
    from services.storyboard_spatial.provider import get_spatial_provider

    if get_spatial_provider() is None:
        exc = StoryboardEnterpriseFeatureRequired()
        return JSONResponse(
            status_code=403,
            content={'success': False, 'error': exc.message, 'code': exc.error_code},
        )
    return None


from config.three_world_binding_constants import ThreeWorldBindingConstants
from config.three_scene_constants import ThreeSceneFixtureIdConstants as _FIXTURE_ID
from services.storyboard_camera_chat import parse_camera_instruction
from services.media_generation_preference_service import (
    MediaGenerationErrorCode,
    MediaGenerationPreferenceError,
    MediaGenerationPreferenceService,
)
from task.audio_task import recalc_scene_duration_if_all_completed

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/storyboard", tags=["storyboard"])

# update_scene 允许前端直接修改的字段（选中指针由 asset/select 接口管理，不在此处）
ALLOWED_SCENE_UPDATE_FIELDS = {
    'title', 'duration', 'prompt_json', 'video_prompt', 'video_type', 'video_config_json',
    'audio_embedded', 'difficulty', 'act_name',
}
ALLOWED_DIALOGUE_UPDATE_FIELDS = {
    'character_id', 'text', 'speed', 'volume', 'emo_vec',
}
VALID_ASSET_TYPES = ('first_frame', 'last_frame', 'video')


def _runtime_default_profile_sync(media_type: str, mode: str) -> Dict[str, Any]:
    """无持久化偏好时的运行时默认槽位（不落库）。

    与 default_model 同口径（目录性价比档优先，回退 sort_order 第一），
    仅用于冻结本次任务快照，不写 user_preferences。
    """
    config = MediaGenerationPreferenceService.default_model(media_type, mode)
    if config is None:
        raise MediaGenerationPreferenceError(
            MediaGenerationErrorCode.MODEL_REQUIRED,
            f"没有可用于 {mode} 的媒体模型",
        )
    return {
        'schema_version': 1,
        'task_id': int(config.id),
        'model_key': config.key,
        'model_name': config.name,
    }


def _storyboard_media_preferences_sync(storyboard) -> Dict[str, Optional[Dict[str, Any]]]:
    config_json = storyboard.to_dict().get('config_json') or {}
    if not isinstance(config_json, dict):
        config_json = {}
    result: Dict[str, Optional[Dict[str, Any]]] = {}
    config_updates: Dict[str, int] = {}
    for media_type, modes in (
        (MediaGenerationType.IMAGE, MediaGenerationMode.IMAGE_MODES),
        (MediaGenerationType.VIDEO, MediaGenerationMode.VIDEO_MODES),
    ):
        for mode in modes:
            field = MediaGenerationPreferenceService.storyboard_config_field(media_type, mode)
            raw_task_id = config_json.get(field)
            is_new_field = raw_task_id not in (None, "")
            if not is_new_field:
                legacy_field = (
                    'selectedImageTaskId'
                    if media_type == MediaGenerationType.IMAGE
                    else 'selectedVideoTaskId'
                )
                raw_task_id = config_json.get(legacy_field)

            # 读取不落库（initialize=False）：偏好表只存用户显式选择。
            # 事故：默认 initialize=True 会在首次 GET 时把 default_model 解析结果
            # 固化进 user_preferences（旧口径 sort_order 第一 = LTX2.3），从此
            # 隐身模式/新浏览器都命中该记录，前端性价比档兜底（59009cf3）被短路。
            try:
                pref_profile = MediaGenerationPreferenceService.get_profile(
                    storyboard.user_id,
                    storyboard.world_id,
                    MediaGenerationSurface.STORYBOARD_UI,
                    media_type,
                    mode,
                    initialize=False,
                )
            except MediaGenerationPreferenceError:
                # 有记录但模型已下线/失效：按无记录处理，不在此处重建落库
                pref_profile = None
            profile = dict(pref_profile) if isinstance(pref_profile, dict) else None
            if raw_task_id not in (None, ""):
                try:
                    task_config = MediaGenerationPreferenceService.validate_model(
                        raw_task_id,
                        media_type,
                        mode,
                        image_mode=(
                            'multi_reference'
                            if mode == MediaGenerationMode.REFERENCE_TO_VIDEO
                            else None
                        ),
                    )
                    if profile is None:
                        profile = {}
                    profile.update({
                        'schema_version': 1,
                        'task_id': int(task_config.id),
                        'model_key': task_config.key,
                        'model_name': task_config.name,
                    })
                    # 非 Seedance 2.0 系列强制关闭人脸遮盖，避免脏字段回显
                    if (
                        media_type == MediaGenerationType.VIDEO
                        and mode == MediaGenerationMode.IMAGE_TO_VIDEO
                        and getattr(task_config, 'key', None) not in SEEDANCE_FACE_MASK_DRIVER_KEYS
                    ):
                        profile['enable_face_mask'] = False
                except MediaGenerationPreferenceError:
                    # config_json 中的 task_id 失效时回退 pref
                    pass
            # config_json 级 enableFaceMask 兜底（偏好槽未写过时）
            if (
                media_type == MediaGenerationType.VIDEO
                and mode == MediaGenerationMode.IMAGE_TO_VIDEO
                and isinstance(profile, dict)
                and 'enable_face_mask' not in profile
                and isinstance(config_json.get('enableFaceMask'), bool)
            ):
                profile['enable_face_mask'] = bool(config_json.get('enableFaceMask'))
            result[MediaGenerationPreferenceService.slot_key(media_type, mode)] = profile
            # 无偏好且 config_json 也无值的槽位保持 None：不 patch、不落库，
            # 由前端 localStorage/目录性价比档兜底，提交路径按运行时默认解析
            if isinstance(profile, dict) and profile.get('task_id') is not None:
                config_updates[field] = int(profile['task_id'])
    if config_updates:
        StoryboardModel.patch_config_json(int(storyboard.id), config_updates)
    return result


def _storyboard_generation_snapshots_sync(storyboard) -> Dict[str, Dict[str, Any]]:
    """在 Agent 提交时一次性冻结 Storyboard 的全部五个媒体槽位。"""
    profiles = _storyboard_media_preferences_sync(storyboard)
    storyboard_ratio = (
        normalize_storyboard_workflow_ratio(getattr(storyboard, 'workflow_ratio', None))
        or str(getattr(storyboard, 'workflow_ratio', None) or '').strip()
        or '16:9'
    )
    snapshots: Dict[str, Dict[str, Any]] = {}
    for slot, profile in profiles.items():
        media_type, mode = slot.split('.', 1)
        if not isinstance(profile, dict) or profile.get('task_id') in (None, ''):
            # 无持久化偏好：按运行时默认（目录性价比档）冻结本次任务，不落库
            profile = _runtime_default_profile_sync(media_type, mode)
        snapshot = MediaGenerationPreferenceService.build_snapshot(
            profile,
            MediaGenerationSurface.STORYBOARD_UI,
            media_type,
            mode,
            model_source='storyboard_config',
        )
        # 图片槽锁定故事板画幅，供 edit_image / generate_text_to_image 系统注入
        if media_type == MediaGenerationType.IMAGE:
            snapshot['ratio'] = storyboard_ratio
        elif media_type == MediaGenerationType.VIDEO and not snapshot.get('ratio'):
            snapshot['ratio'] = storyboard_ratio
        snapshots[slot] = snapshot
    return snapshots


def _resolve_storyboard_generation_snapshot_sync(
    storyboard,
    *,
    user_id: int,
    media_type: str,
    mode: str,
    explicit_task_id: Optional[int],
    profile_values: Optional[Dict[str, Any]] = None,
    has_reference_audio_video: bool = False,
) -> Dict[str, Any]:
    source = 'storyboard_config'
    if explicit_task_id not in (None, ''):
        source = 'request'
        profile = dict(profile_values or {})
        profile['task_id'] = int(explicit_task_id)
        profile = MediaGenerationPreferenceService.save_profile(
            user_id,
            storyboard.world_id,
            MediaGenerationSurface.STORYBOARD_UI,
            media_type,
            mode,
            profile,
        )
        field = MediaGenerationPreferenceService.storyboard_config_field(media_type, mode)
        StoryboardModel.patch_config_json(int(storyboard.id), {field: profile['task_id']})
    else:
        profiles = _storyboard_media_preferences_sync(storyboard)
        slot_profile = profiles[MediaGenerationPreferenceService.slot_key(media_type, mode)]
        if not isinstance(slot_profile, dict) or slot_profile.get('task_id') in (None, ''):
            # 无持久化偏好：按运行时默认（目录性价比档）解析，不落库
            slot_profile = _runtime_default_profile_sync(media_type, mode)
        profile = dict(slot_profile)
        # 合并本轮 profile_values（如 workflow_ratio），不覆盖已解析的 task_id
        for key, value in dict(profile_values or {}).items():
            if value in (None, ''):
                continue
            if key == 'task_id' and profile.get('task_id') not in (None, ''):
                continue
            profile[key] = value
    return MediaGenerationPreferenceService.build_snapshot(
        profile,
        MediaGenerationSurface.STORYBOARD_UI,
        media_type,
        mode,
        model_source=source,
        has_reference_audio_video=has_reference_audio_video,
    )


class StoryboardAssetUploadTooLarge(ValueError):
    """分镜资产上传超过配置的文件大小限制。"""


def _store_storyboard_asset_file(
    source_file,
    asset_type: str,
    extension: str,
    max_bytes: int,
) -> Dict[str, Any]:
    """在线程中限额分块复制上传文件，返回落盘信息。"""
    subdir_parts = ("storyboard", asset_type)
    abs_dir = get_upload_subdir(*subdir_parts, ensure=True)
    name_info = generate_upload_filename(prefix=f"sb_{asset_type}", extension=extension)
    abs_path = os.path.join(abs_dir, name_info.filename)
    total_bytes = 0

    try:
        source_file.seek(0)
        with open(abs_path, "wb") as target_file:
            while True:
                chunk = source_file.read(MediaConstants.STORYBOARD_ASSET_UPLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise StoryboardAssetUploadTooLarge()
                target_file.write(chunk)
    except Exception:
        try:
            if os.path.exists(abs_path):
                os.remove(abs_path)
        except OSError:
            logger.warning("清理未完成的分镜上传文件失败: %s", abs_path, exc_info=True)
        raise

    return {
        "abs_path": abs_path,
        "subdir_parts": subdir_parts,
        "filename": name_info.filename,
        "size_bytes": total_bytes,
    }


def _remove_file_if_exists(path: str) -> None:
    try:
        if path and os.path.exists(path):
            os.remove(path)
    except OSError:
        logger.warning("清理分镜上传文件失败: %s", path, exc_info=True)


def _remove_deleted_storyboard_asset_file(result_url: str, asset_type: str) -> bool:
    """仅删除当前服务 storyboard 目录内的普通文件，拒绝外部 URL 与越界路径。"""
    text = str(result_url or "").strip()
    if not text:
        return False
    parsed = urlparse(text)
    if parsed.scheme and parsed.hostname not in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}:
        return False
    path = parsed.path or text.split("?", 1)[0]
    if not path.startswith(f"/upload/storyboard/{asset_type}/"):
        return False

    abs_path = os.path.realpath(resolve_upload_url_to_local_path(path))
    allowed_dir = os.path.realpath(get_upload_subdir("storyboard", asset_type, ensure=False))
    try:
        if os.path.commonpath([abs_path, allowed_dir]) != allowed_dir:
            return False
    except ValueError:
        return False
    if not os.path.isfile(abs_path):
        return False
    os.remove(abs_path)
    return True


# ==================== Helpers ====================

async def _read_json_object_body(request: Request):
    raw_body = await request.body()
    if not raw_body or not raw_body.strip():
        return {}, None
    try:
        data = json.loads(raw_body)
    except json.JSONDecodeError as e:
        # 带上具体解析位置（行/列/字节偏移），便于定位 JSON 转义/格式错误
        return None, JSONResponse(
            status_code=400,
            content={
                'success': False,
                'error_code': 'invalid_body',
                'error': f"JSON body 解析失败（第 {e.lineno} 行第 {e.colno} 列）：{e.msg}",
                'detail': {'msg': e.msg, 'lineno': e.lineno, 'colno': e.colno, 'pos': e.pos},
            },
        )
    except Exception as e:
        # 兜底：编码错误等非标准 JSON 解析异常
        return None, JSONResponse(
            status_code=400,
            content={
                'success': False,
                'error_code': 'invalid_body',
                'error': f"JSON body 解析失败：{type(e).__name__}: {e}",
            },
        )
    if not isinstance(data, dict):
        return None, JSONResponse(
            status_code=400,
            content={'success': False, 'error_code': 'invalid_body', 'error': 'JSON body must be a JSON object (array/scalar not allowed)'},
        )
    return data, None


async def _sync_script_split_model_preference(
    user_id: int,
    world_id: int,
    config_json: Any,
):
    """把故事板拆分模型选择同步为当前用户在该世界的默认偏好。"""
    if not isinstance(config_json, dict):
        return None, None
    selection = config_json.get("selectedScriptSplitLlmModel")
    if isinstance(selection, str):
        selection = selection.strip()
    if not selection:
        return None, None
    try:
        await asyncio.to_thread(
            UserPreferencesModel.upsert,
            str(user_id),
            str(world_id),
            StoryboardAgentCommandConstants.SCRIPT_SPLIT_MODEL_PREFERENCE_TYPE,
            selection,
        )
        return True, None
    except Exception as exc:
        logger.error(
            "同步用户 %s 世界 %s 的拆分模型偏好失败: %s",
            user_id,
            world_id,
            exc,
        )
        return False, "故事板已保存，但世界级拆分模型偏好同步失败"


def _json_bool(value, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "y", "on"}:
            return True
        if normalized in {"0", "false", "no", "n", "off", ""}:
            return False
    return default

def resolve_storyboard_script_id(
    script_id: Optional[int],
    world_id: int,
    episode_number: int,
) -> Optional[int]:
    """Return explicit script_id, or fall back to the script for world/episode."""
    if script_id:
        return script_id

    script = ScriptModel.get_by_episode(world_id, episode_number)
    return script.id if script else None


def resolve_storyboard_create_title(
    title: Optional[str],
    script_id: Optional[int],
    episode_number: int,
) -> str:
    """
    新建故事板时的标题：
    1) body 显式非空 title
    2) 关联剧本 script.title
    3) 兜底「第{N}集故事板」（与前端 buildStoryboardTitle 一致）
    """
    explicit = str(title or '').strip()
    if explicit:
        return explicit[:255]

    if script_id:
        try:
            script = ScriptModel.get_by_id(int(script_id))
            script_title = str(getattr(script, 'title', None) or '').strip() if script else ''
            if script_title:
                return script_title[:255]
        except Exception as e:
            logger.warning(f"resolve_storyboard_create_title script_id={script_id}: {e}")

    ep = episode_number if isinstance(episode_number, int) else 1
    try:
        ep = int(episode_number) if episode_number is not None else 1
    except (TypeError, ValueError):
        ep = 1
    if ep < 1:
        ep = 1
    return f'第{ep}集故事板'


# 创建/继承允许的画幅比例（兼容 header 历史选项）
STORYBOARD_WORKFLOW_RATIOS = frozenset({'16:9', '9:16', '3:4', '1:1', '4:3'})
DEFAULT_STORYBOARD_WORKFLOW_RATIO = '16:9'


def normalize_storyboard_workflow_ratio(value: Any) -> Optional[str]:
    """校验并规范化 workflow_ratio；非法或空返回 None。"""
    ratio = str(value or '').strip()
    if not ratio:
        return None
    if ratio not in STORYBOARD_WORKFLOW_RATIOS:
        return None
    return ratio


def _coerce_enable_face_mask(value: Any) -> bool:
    """Normalize enable_face_mask from request body / config JSON."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes', 'on')
    return False


def _storyboard_needs_face_mask_pipeline(
    *,
    task_type: int,
    enable_face_mask: bool,
    has_image_input: bool = True,
    user_id: Optional[int] = None,
) -> bool:
    """Whether storyboard direct generate-video should create face_mask param_prepare steps.

    Aligns with server.py image-to-video gate (Seedance 2.0 + enterprise + RunningHub).
    """
    if not enable_face_mask or not has_image_input or Edition.is_community():
        return False
    try:
        from task.pipeline_processor import PipelineProcessor
        if not PipelineProcessor.is_seedance_face_mask_type(int(task_type)):
            return False
    except Exception as e:
        logger.warning(f"Failed to check seedance face mask type for task {task_type}: {e}")
        return False

    # 实现方真人素材模式非本地遮盖（真人库/参数直传）时，跳过 RunningHub 遮盖预处理
    try:
        from task.visual_drivers import VideoDriverFactory
        from config.constant import SEEDANCE_HUMAN_ASSET_MODE_FACE_MASK
        actual_impl = VideoDriverFactory.get_implementation_for_user(
            int(task_type), user_id
        ) if user_id is not None else None
        if VideoDriverFactory.resolve_human_asset_mode(actual_impl) != SEEDANCE_HUMAN_ASSET_MODE_FACE_MASK:
            return False
    except Exception as e:
        logger.warning(
            f"Failed to resolve impl human asset mode for storyboard face mask gate: {e}"
        )

    runninghub_api_key = get_dynamic_config_value("runninghub", "api_key", default=None)
    seedance_face_mask_enabled = get_dynamic_config_value(
        "pipeline", "seedance_face_mask_enabled", default=True
    )
    return bool(runninghub_api_key) and bool(seedance_face_mask_enabled)


async def _build_storyboard_agent_video_preferences(
    *,
    user_id: int,
    world_id: int,
    storyboard,
    image_mode: str,
    duration_seconds: int,
    video_resolution: Optional[str],
    video_task_id: Optional[int] = None,
    enable_face_mask: bool = False,
    count: Optional[int] = None,
) -> Dict[str, Any]:
    """Build an immutable task snapshot without mutating shared user preferences.

    对齐 marketing_agent：每次 Agent 请求把当前界面选中的视频模型
    （task_id / model_name）打进任务级快照，工具层强制使用该 task_type，
    从而：
    1) 避免 Agent 经 list_video_models 自选模型覆盖齿轮选择；
    2) 用户中途改模型后，下一次发送使用新模型；进行中任务仍用发送时快照。

    enable_face_mask 必须由 Storyboard 界面显式传入，禁止读取 Marketing 共享偏好。
    """
    ratio = (
        normalize_storyboard_workflow_ratio(getattr(storyboard, 'workflow_ratio', None))
        or DEFAULT_STORYBOARD_WORKFLOW_RATIO
    )
    # Storyboard 参数只来自当前 Storyboard 界面和任务快照，禁止读取 Marketing
    # 的历史共享偏好，否则两个入口会在比例、分辨率等字段上发生串扰。
    effective_face_mask = bool(enable_face_mask) and not Edition.is_community()
    preferences = {
        'ratio': ratio,
        'image_mode': image_mode,
        'duration': int(duration_seconds),
        'enable_face_mask': effective_face_mask,
    }
    if video_resolution:
        preferences['resolution'] = str(video_resolution)
    try:
        parsed_count = int(count)
    except (TypeError, ValueError):
        parsed_count = 0
    if 1 <= parsed_count <= 4:
        preferences['count'] = parsed_count

    resolved_task_id = None
    if video_task_id is not None and str(video_task_id).strip() != '':
        try:
            resolved_task_id = int(video_task_id)
        except (TypeError, ValueError):
            resolved_task_id = None
    if resolved_task_id is not None:
        preferences['task_id'] = resolved_task_id
        try:
            cfg = UnifiedConfigRegistry.get_by_id(resolved_task_id)
            if cfg and getattr(cfg, 'name', None):
                preferences['model_name'] = cfg.name
            # 非 Seedance 2.0 系列强制关闭，避免脏偏好进入快照
            if cfg and getattr(cfg, 'key', None) not in SEEDANCE_FACE_MASK_DRIVER_KEYS:
                preferences['enable_face_mask'] = False
        except Exception as e:
            logger.warning(
                f"Failed to resolve storyboard video model name for task_id={resolved_task_id}: {e}"
            )
    return preferences


def resolve_storyboard_create_ratio(user_id: int, world_id: int, data: dict) -> str:
    """
    新建故事板时解析 workflow_ratio：
    1) body 显式合法值
    2) 同世界已有故事板：优先第 1 集，否则最小集号
    3) 兜底 16:9（API/Agent 无 UI；Web 首建应先弹窗再显式传入）
    """
    explicit = normalize_storyboard_workflow_ratio(data.get('workflow_ratio') if data else None)
    if explicit:
        return explicit

    inherited = StoryboardModel.resolve_inherited_workflow_ratio(user_id, world_id)
    if inherited:
        ratio = normalize_storyboard_workflow_ratio(inherited.get('workflow_ratio'))
        if ratio:
            return ratio
        # 有故事板但 ratio 全空：仍用默认
        return DEFAULT_STORYBOARD_WORKFLOW_RATIO

    return DEFAULT_STORYBOARD_WORKFLOW_RATIO


def build_storyboard_defaults(world, data: dict, *, workflow_ratio: Optional[str] = None) -> dict:
    """Build inherited storyboard defaults without assuming optional world fields."""
    style = getattr(world, 'visual_style', None) if world else None
    ratio = normalize_storyboard_workflow_ratio(workflow_ratio)
    if not ratio:
        ratio = normalize_storyboard_workflow_ratio(data.get('workflow_ratio') if data else None)
    if not ratio:
        ratio = DEFAULT_STORYBOARD_WORKFLOW_RATIO
    return {
        'style': data.get('style', style) if data else style,
        'workflow_ratio': ratio,
        'style_reference_image': getattr(world, 'style_reference_image', None) if world else None,
        # 构图倾向 2026-12-08 起下线，不再随故事板继承
    }


def _compact_join(parts: List[Optional[str]], sep: str = "\n") -> str:
    return sep.join(str(part).strip() for part in parts if str(part or '').strip())


_DIALOGUE_QUOTE_RE = re.compile(r'[「『“"]([^」』”"]{1,200})[」』”"]')


def _dialogue_cjk_key(text: Any) -> str:
    """台词匹配键：只留 CJK/字母/数字并小写，与前端 normalizeDialogueTextForMatch 一致。"""
    return re.sub(
        r"[^0-9A-Za-z\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+",
        "",
        str(text or ""),
    ).lower()


def _utterance_already_verbatim(speech: str, rest_text: str) -> bool:
    """整句台词是否已出现在引号里，或单独占一整行。

    动作里夹着同样几个字不算已经写过。短于 4 个匹配字符的台词不参与去重。
    """
    key = _dialogue_cjk_key(speech)
    if not key or len(key) < 4:
        return False
    rest = str(rest_text or "")
    for match in _DIALOGUE_QUOTE_RE.finditer(rest):
        if _dialogue_cjk_key(match.group(1)) == key:
            return True
    for line in rest.splitlines():
        if _dialogue_cjk_key(line) == key:
            return True
    return False


def _format_dialogues_for_video_prompt(
    dialogues: Any,
    *,
    character_name_map: Optional[Dict[str, str]] = None,
    existing_prompt: str = "",
) -> str:
    """将缺失的完整台词幂等追加为「对话：」块，供 video_prompt 使用。

    - 引号里已经有整句，或该句单独占正文一整行时，不重复追加；
    - 动作里只是夹着同样几个字，仍然追加；
    - 全部已包含则返回空字符串；
    - 角色名优先用 dialogue.character_name，其次 character_name_map。
    """
    if isinstance(dialogues, dict):
        dialogues = [dialogues]
    if not isinstance(dialogues, list) or not dialogues:
        return ""

    name_map = character_name_map or {}
    lines: List[str] = []

    for item in dialogues:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        if _utterance_already_verbatim(text, existing_prompt):
            continue

        raw_name = str(item.get("character_name") or "").strip()
        raw_name = raw_name.strip("【】").strip()
        if not raw_name:
            cid = str(item.get("character_id") or "").strip()
            raw_name = (name_map.get(cid) or "").strip("【】").strip()
        if not raw_name:
            speaker = "旁白"
        else:
            speaker = f"【【{raw_name}】】"
        lines.append(f'{speaker}：「{text}」')

    if not lines:
        return ""
    return "对话：\n" + "\n".join(lines)


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    """将 LLM / 前端传来的值安全转为 float（保留小数，配合 DECIMAL(10,3)）。"""
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _build_character_db_map(parsed_data: dict) -> Dict[str, Optional[int]]:
    character_map: Dict[str, Optional[int]] = {}
    for character in parsed_data.get('characters') or []:
        character_id = character.get('id')
        if character_id:
            character_map[str(character_id)] = character.get('character_db_id')
    return character_map


def _build_character_name_map(parsed_data: dict) -> Dict[str, str]:
    return {
        str(character.get('id')): character.get('name') or ''
        for character in (parsed_data.get('characters') or [])
        if character.get('id')
    }


def _build_location_map(parsed_data: dict) -> Dict[str, dict]:
    return {
        str(location.get('id')): location
        for location in (parsed_data.get('locations') or [])
        if location.get('id')
    }


def _build_prop_map(parsed_data: dict) -> Dict[str, dict]:
    return {
        str(prop.get('id')): prop
        for prop in (parsed_data.get('props') or [])
        if prop.get('id')
    }


def _shot_db_location_id(shot: dict, location_map: Dict[str, dict]) -> Optional[int]:
    """shot 的落库场景 id（location bootstrap 资产化后回填 db_location_id）。"""
    raw = shot.get('db_location_id')
    if raw is None:
        location = location_map.get(str(shot.get('location_id'))) or {}
        raw = location.get('location_db_id')
    try:
        return int(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def _world_binding_diagnostics(code: str, world_code: str) -> List[Dict[str, Any]]:
    """P1-E 世界一致性几何校验（scene_3d_world_binding_design.md §2.5）。

    world 非空（重拆/复用）场景的每镜追加，warning 起步、fail-open、
    只诊断不改坐标（与全案口径一致）：
    - location_actor_out_of_bounds：makeActor/moveActor 的 x/z 超出
      world_bounds 内缩 ACTOR_BOUNDS_INSET（站到墙外/屋外）；
    - location_camera_outside_world：最后 setCamera 的 eye 超出地面
      bounds 外扩 CAMERA_OUTSIDE_MARGIN（穿墙机位——真机分镜5 的 eye
      z=3.76 在墙 z=3.0 外 0.76m 即此形态）。
    """
    bounds = world_bounds(world_code)
    if not bounds:
        return []
    diagnostics: List[Dict[str, Any]] = []
    parsed = parse_three_code(code)
    inset = ThreeWorldBindingConstants.ACTOR_BOUNDS_INSET
    min_x, max_x = bounds["min_x"] + inset, bounds["max_x"] - inset
    min_z, max_z = bounds["min_z"] + inset, bounds["max_z"] - inset
    out_actors = [
        f"{name}({x:g},{z:g})"
        for name, (x, z) in (parsed.get("actors") or {}).items()
        if x < min_x or x > max_x or z < min_z or z > max_z
    ]
    if out_actors:
        diagnostics.append({
            "code": "location_actor_out_of_bounds",
            "severity": "warning",
            "message": "站位超出场景世界地面范围（内缩 "
                       f"{ThreeWorldBindingConstants.ACTOR_BOUNDS_INSET:g}m）："
                       + "、".join(out_actors)
                       + "；重拆场景的站位应落在世界内",
        })
    camera = parsed.get("camera")
    if camera:
        ex, ez = float(camera["eye"][0]), float(camera["eye"][2])
        margin = ThreeWorldBindingConstants.CAMERA_OUTSIDE_MARGIN
        if (ex < bounds["min_x"] - margin or ex > bounds["max_x"] + margin
                or ez < bounds["min_z"] - margin or ez > bounds["max_z"] + margin):
            diagnostics.append({
                "code": "location_camera_outside_world",
                "severity": "warning",
                "message": f"机位 eye({ex:g},{ez:g}) 在场景世界地面范围外"
                           f"（外扩 {margin:g}m），疑似穿墙机位；建议到 3D 编辑器调整",
            })
    return diagnostics


def decompose_parsed_three_codes(parsed_data: dict) -> List[Dict[str, Any]]:
    """拆分落库前的「场景世界分解」（location_3d_space_design.md §8.1 步骤 2~6）。

    在守卫/物化审计/空间回看/描述校对**全部完成之后**调用（publish 阶段），
    就地改写 parsed_data 里的 shots：
    1. 按分镜顺序识别每个 location 的段首镜（代码带 startScene ∪
       location.id 变更——与预览/转换读侧同一口径）；
    2. 段首镜布景构建部分（split_world_and_camera：startScene + makeStage/
       不带 hold 的 makeProp，剥离 setCamera/makeActor/moveActor/moveProp/
       带 hold 的 makeProp）→ 仅当 location.three_scene_code 为空时上提
       （LocationModel.update，同时追加系统双锚点 + 存初始副本）；
       非空 → 复用共享世界（绝不静默覆盖，用户手编过的世界永不自动改），
       出 location_world_reused 诊断；
    3. 每镜 prompt 侧 three_scene_code = 段内增量 + 本镜 setCamera
       （布景与 startScene 移除），three_scene_code_initial 同步；
    4. 新建 world 跑 audit_entrance（封闭无门出 entrance_missing warning，
       不阻断）与 audit_anchor_constraints。
    无 db_location_id 的镜不分解（保留完整链，走预览 legacy 回退态）。
    必须在 to_thread 线程中执行（同步 DB 调用）。返回落库诊断摘要。
    """
    location_map = _build_location_map(parsed_data)
    world_cache: Dict[int, Optional[str]] = {}  # location_id -> 现值（None 未查）
    location_rows: Dict[int, Any] = {}  # location_id -> Location 行（VL 锚点推导用）
    summary: List[Dict[str, Any]] = []
    prev_location_key: Optional[int] = None
    # 布景件 id 归一（2026-12-08）的剧本道具登记表：id → 显示名
    script_prop_names: Dict[str, str] = {}
    for prop in parsed_data.get('props') or []:
        if isinstance(prop, dict):
            prop_id = str(prop.get('id') or '').strip()
            if prop_id:
                script_prop_names[prop_id] = str(prop.get('name') or '')
    script_prop_ids = set(script_prop_names)
    segment_ref_rewrites: Dict[str, str] = {}  # 本段旧布景件 id → 新 id（非剧本道具才改写）

    def _load_world(location_db_id: int) -> str:
        """惰性读取 location 行与可用世界代码（同一 id 只查一次库）。

        GLB 唯一权威（§30）：绑定 glb_url 的场景一律按无世界处理
        （location_world_code），上提/复用/一致性校验全部不消费旧世界码。
        P1-E 每镜一致性校验与非段首镜也需要世界现值，统一走此入口；
        段首镜复用缓存（photo VL 锚点推导的 row 从 location_rows 取）。
        """
        if location_db_id not in world_cache:
            try:
                row = LocationModel.get_by_id(location_db_id)
            except Exception:
                logger.exception(
                    "decompose: load location %s failed", location_db_id)
                row = None
            location_rows[location_db_id] = row
            world_cache[location_db_id] = location_world_code(row)
        return world_cache[location_db_id]

    def _env_glb_bound(location_db_id: int) -> bool:
        """本镜场景是否绑定 GLB 环境（row 经 _load_world 预热后判定）。"""
        return bool(env_glb_from_row(location_rows.get(location_db_id)))

    for group in parsed_data.get('shot_groups') or []:
        if not isinstance(group, dict):
            continue
        for shot in group.get('shots') or []:
            if not isinstance(shot, dict):
                continue
            code = normalize_three_scene_code(shot.get('three_scene_code'))
            if not code:
                continue
            location_db_id = _shot_db_location_id(shot, location_map)
            has_start = SCENE_START_MARKER in code
            is_segment_start = bool(
                has_start
                or prev_location_key is None
                or (location_db_id is not None and location_db_id != prev_location_key)
            )
            if location_db_id is not None:
                prev_location_key = location_db_id
            shot_diagnostics: List[Dict[str, Any]] = []
            # P1-E 世界一致性几何校验（scene_3d_world_binding_design.md
            # §2.5）：world 非空场景的**每镜**追加（含段内增量镜），
            # warning 起步、fail-open、只诊断不改坐标。
            if location_db_id is not None:
                shot_diagnostics.extend(
                    _world_binding_diagnostics(code, _load_world(location_db_id)))
            if not is_segment_start:
                # 段内增量镜：布景应已不在（LLM 契约），对旧布景件 id 的引用
                # 改写为本段归一后的新 id（剧本道具 id 不在改写表，指向不变）
                if segment_ref_rewrites:
                    rewritten = rewrite_fixture_prop_references(code, segment_ref_rewrites)
                    if rewritten != code:
                        code = rewritten
                        shot['three_scene_code'] = code
                shot['three_scene_code_initial'] = code
                if shot_diagnostics:
                    shot['location_diagnostics'] = shot_diagnostics
                continue
            if location_db_id is None:
                # 场景未资产化：无法上提，保留完整链走预览 legacy 回退态
                segment_ref_rewrites = {}
                shot['three_scene_code_initial'] = code
                continue
            if not has_start:
                # location 变化但代码无 startScene（LLM 异常形态）：无布景可上提
                segment_ref_rewrites = {}
                shot['three_scene_code_initial'] = code
                shot_diagnostics.append({
                    "code": "location_segment_start_missing_scene_build",
                    "severity": "warning",
                    "message": "本镜是场景切换后的第一镜，但代码没有 startScene "
                               "与布景构建——无法为该场景上提布景世界",
                })
                shot['location_diagnostics'] = shot_diagnostics
                continue
            # 布景件 id 归一（2026-12-08，location_3d_space_design.md §2.3）：
            # 非手持 makeProp 的 prop_数字 id 且不属于本次剧本道具（id 撞用且
            # 显示名对不上）→ 改写 fixture_序号，id 缺失补写；剧本道具本体
            # 不动。同段后续镜对旧 id 的引用随 segment_ref_rewrites 改写。
            segment_ref_rewrites = {}
            normalized_code, fixture_renames = namespace_fixture_prop_ids(
                code, script_prop_ids, script_prop_names)
            if fixture_renames:
                code = normalized_code
                renamed_out = [
                    r for r in fixture_renames if r["old_id"] not in script_prop_ids
                ]
                ambiguous = [
                    r for r in fixture_renames if r["old_id"] in script_prop_ids
                ]
                if renamed_out:
                    detail = "、".join(
                        f"{r['old_id'] or '（无 id）'}→{r['new_id']}（{r['name']}）"
                        for r in renamed_out[:_FIXTURE_ID.MAX_LISTED_IDS]
                    )
                    shot_diagnostics.append({
                        "code": _FIXTURE_ID.DIAG_NORMALIZED,
                        "severity": "info",
                        "message": f"布景件 id 已归一为 fixture_序号：{detail}",
                    })
                    segment_ref_rewrites = {
                        r["old_id"]: r["new_id"] for r in renamed_out
                    }
                for record in ambiguous:
                    shot_diagnostics.append({
                        "code": _FIXTURE_ID.DIAG_AMBIGUOUS_REFERENCE,
                        "severity": "warning",
                        "message": (
                            f"布景件「{record['name']}」与剧本道具撞用同一 id "
                            f"（{record['old_id']}）：世界里的布景件已归一为 "
                            f"{record['new_id']}，但后续分镜引用 {record['old_id']} "
                            "时无法区分指谁，按剧本道具（契约含义）处理；"
                            "建议重拆或在 3D 编辑器核对该布景件"
                        ),
                    })
            world, segment = split_world_and_camera(code)
            if not world:
                # startScene 后无布景（异常形态）：保留原样
                # （P0-A 新契约下「只有 startScene 行」的段首镜也走此路径，
                # 无布景可剥天然 fail-open——这正是设计 §2.1 要求兼容的
                # 「无布景可剥」路径）
                shot['three_scene_code_initial'] = code
                continue
            if _env_glb_bound(location_db_id):
                # GLB 唯一权威（§30）：绑定 GLB 环境的场景不上提、不剥离布景——
                # 房间由段首代码里的 loadEnv 承载，本段保持完整代码链走
                # legacy 全链重放（spatial_3d_preview_design.md §29.2）。先于
                # 叙事态泄漏校验：GLB 场景根本不上提，不该再出上提失败的 error。
                shot['three_scene_code_initial'] = code
                if shot_diagnostics:
                    shot['location_diagnostics'] = shot_diagnostics
                continue
            leaked_calls = find_world_narrative_calls(world)
            if leaked_calls:
                # 布景里混着角色 / 手持道具 / 机位（语句没被切开，整段被当成
                # 一条布景语句）：拒绝上提、也不剥离，本镜保留完整代码链走
                # legacy 回退——带角色的世界一旦落库，会被后续拆分当成权威
                # 布景注入提示词（2026-12-15 dev2 客厅真机）。本镜布景件 id
                # 若已归一，段内后续镜的引用改写表照常沿用。
                shot['three_scene_code_initial'] = code
                shot_diagnostics.append({
                    "code": "location_world_has_narrative_calls",
                    "severity": "error",
                    "message": "本镜布景里混有叙事态 / 机位调用（"
                               f"{'、'.join(leaked_calls)}），无法安全上提为场景布景世界——"
                               "本段保持完整代码链；请检查该镜 three_scene_code "
                               "（每条调用单独一行）后重新拆分",
                })
                shot['location_diagnostics'] = shot_diagnostics
                continue
            existing_world = _load_world(location_db_id)
            if existing_world:
                # 决策点 #5：非空则复用——剥离本镜布景、共享既有世界，
                # 绝不静默覆盖（用户手编过的世界永不自动改）。
                if re.search(r"(?<![A-Za-z0-9_$])makeStage\s*\(", world):
                    # P1-E：world 已存在而本镜仍写 makeStage（LLM 违约重摆
                    # 布景；剥离照旧）——error 诊断。P0-A 世界注入后此形态
                    # 应消失，出现即说明注入链路失效，必须显式暴露。
                    shot_diagnostics.append({
                        "code": "location_stage_conflict",
                        "severity": "error",
                        "message": "场景已有权威 3D 布景世界，本段段首镜仍写了 "
                                   "makeStage（LLM 违约重摆布景）——已按既有规则剥离；"
                                   "重拆场景应以世界为唯一布景真源",
                    })
                shot_diagnostics.append({
                    "code": "location_world_reused",
                    "severity": "info",
                    "message": "场景已有共享 3D 布景世界，本段布景已剥离并复用；"
                               "若布景差异明显请到场景 3D 编辑器对齐",
                })
                # 复用既有世界（决策点 #5：永不自动改用户世界）：布景件 id 与
                # 本次剧本道具撞号 → error 诊断，提示重生成或手改撞号 id。
                conflicting_ids = find_fixture_prop_id_conflicts(
                    existing_world, script_prop_ids)
                if conflicting_ids:
                    shot_diagnostics.append({
                        "code": _FIXTURE_ID.DIAG_CONFLICT,
                        "severity": "error",
                        "message": (
                            "场景既有 3D 布景世界的布景件与本次剧本道具撞号"
                            f"（{'、'.join(conflicting_ids[:_FIXTURE_ID.MAX_LISTED_IDS])}）："
                            "moveProp 按契约指向剧本道具、3D 里却渲染在布景件坐标上。"
                            "请重新生成该场景的 3D 空间，或在场景 3D 编辑器里"
                            "把这些布景件 id 改为 fixture_序号"
                        ),
                    })
                try:
                    old_bounds = world_bounds(existing_world)
                    new_bounds = world_bounds(world)
                    if old_bounds and new_bounds:
                        old_span = (old_bounds["max_x"] - old_bounds["min_x"]) * (old_bounds["max_z"] - old_bounds["min_z"])
                        new_span = (new_bounds["max_x"] - new_bounds["min_x"]) * (new_bounds["max_z"] - new_bounds["min_z"])
                        if max(old_span, new_span) > 1e-6 and abs(old_span - new_span) / max(old_span, new_span) > 0.3:
                            shot_diagnostics.append({
                                "code": "location_world_reused_drift",
                                "severity": "warning",
                                "message": "本段布景包围盒与共享世界差异较大（面积偏差超 30%），"
                                           "建议到场景 3D 编辑器对齐布景",
                            })
                except (KeyError, TypeError, ValueError):
                    pass
                world_cache[location_db_id] = existing_world
            else:
                # 空则上提：世界追加系统双锚点。default 锚点 2026-11-20 起
                # 优先用多模态模型看场景照片推导（照片机位语义，旧口径取
                # 首镜叙事机位与照片视角无关，真机故事板15 反向 180° 教训）；
                # VL 失败/照片缺失 fail-open 回退段首镜机位，绝不阻断拆分。
                default_camera = extract_last_set_camera(code)
                camera_source = "segment_first_shot"
                try:
                    from services.storyboard_spatial import solve_photo_camera_sync
                    row = location_rows.get(location_db_id)
                    # 取图不带 user_id：场景照片在共享目录 /upload/location/pic，
                    # resolve_upload_path 带 user_id 只放行 upload/workflow/<uid>/，
                    # 相对路径照片会报「非法的图片路径」而静默回退首镜机位
                    # （2026-12-19；与 GLB 锚点通道同款事故）
                    photo_camera = solve_photo_camera_sync(
                        getattr(row, 'reference_image', None),
                        world,
                        user_id=None,
                    )
                except Exception:
                    logger.exception(
                        "decompose: photo camera solve failed location %s", location_db_id)
                    photo_camera = None
                if photo_camera:
                    default_camera = photo_camera
                    camera_source = "photo_vl"
                new_world = append_anchor_lines(world, default_camera)
                try:
                    affected = LocationModel.update(
                        location_db_id,
                        three_scene_code=new_world,
                        three_scene_code_initial=new_world,
                        # 门位登记（2026-11-21 门位纠偏）：拆分时认可的入口
                        # 结构化固化，对面图生成直接读取确定门位置
                        entrances=json.dumps(
                            extract_entrances(new_world), ensure_ascii=False),
                    )
                except Exception:
                    logger.exception(
                        "decompose: upload world to location %s failed", location_db_id)
                    affected = 0
                if affected:
                    world_cache[location_db_id] = new_world
                    shot_diagnostics.append({
                        "code": "location_world_created",
                        "severity": "info",
                        "message": "场景 3D 布景世界已从本镜上提（含系统双锚点机位），"
                                   "同场景所有分镜从此共享",
                    })
                    if camera_source == "photo_vl":
                        shot_diagnostics.append({
                            "code": "location_anchor_from_photo",
                            "severity": "info",
                            "message": "0°（场景照片）锚点已由多模态模型按场景照片推导",
                        })
                    else:
                        shot_diagnostics.append({
                            "code": "location_anchor_fallback_first_shot",
                            "severity": "info",
                            "message": "照片机位推导不可用（无照片或模型失败），"
                                       "0° 锚点回退本段首镜机位",
                        })
                    for diag in audit_entrance(new_world):
                        shot_diagnostics.append(diag)
                    for diag in audit_anchor_constraints(new_world):
                        shot_diagnostics.append(diag)
                    summary.append({
                        "location_db_id": location_db_id,
                        "action": "created",
                    })
                else:
                    # 上提失败（location 行不存在等）：保留完整链走 legacy 回退
                    shot['three_scene_code_initial'] = code
                    shot_diagnostics.append({
                        "code": "location_world_upload_failed",
                        "severity": "warning",
                        "message": "场景布景世界上提失败（场景行可能不存在），本段保持完整代码链",
                    })
                    shot['location_diagnostics'] = shot_diagnostics
                    continue
            # 段首镜瘦身：布景与 startScene 移除，只留段内增量 + 本镜 setCamera
            if segment.strip():
                shot['three_scene_code'] = segment
                shot['three_scene_code_initial'] = segment
            if shot_diagnostics:
                shot['location_diagnostics'] = shot_diagnostics
    return summary


def _dialogue_character_id(dialogue: dict, character_db_map: Dict[str, Optional[int]]) -> Optional[int]:
    raw_character_id = dialogue.get('character_id')
    if raw_character_id is None:
        return None
    db_character_id = character_db_map.get(str(raw_character_id))
    if db_character_id is None:
        return None
    return _safe_int(db_character_id, None)


# reorganize_shot_groups 按时长拆组时，会把 group_name 改成 "xxx - 片段N"。
# 提取 act_name（幕名）时需剥掉这个后缀，避免 act_name 被污染。
_ACT_NAME_FRAGMENT_SUFFIX_RE = re.compile(r"\s*-\s*片段\d+$")


def _extract_act_name(raw_group_name: str) -> Optional[str]:
    """从 group_name 提取幕名，去掉时长拆组产生的 ' - 片段N' 后缀。"""
    if not raw_group_name:
        return None
    cleaned = _ACT_NAME_FRAGMENT_SUFFIX_RE.sub('', str(raw_group_name)).strip()
    return cleaned or None


def _build_reference_selections(
    shot: dict,
    character_db_map: Dict[str, Optional[int]],
    character_variants: Optional[Dict[str, Dict[str, str]]],
) -> Optional[dict]:
    """把 shot 的有效角色形象变化解析为 reference_selections（仅取已生成的变体）。

    键为 str(character_db_id)，与前端 characterReferenceSelectionKey 及
    select_reference_variant_for_asset 的 _selection_key 优先级一致。
    """
    if not character_variants:
        return None
    selections: Dict[str, dict] = {}
    for change in shot.get('_effective_appearance_changes') or []:
        if not isinstance(change, dict):
            continue
        db_id = character_db_map.get(str(change.get('character_id')))
        if db_id is None:
            continue
        label = str(change.get('label') or '').strip()
        url = (character_variants.get(str(db_id)) or {}).get(label)
        if url:
            selections[str(db_id)] = {'url': url, 'label': label}
    if not selections:
        return None
    return {'schema_version': 1, 'characters': selections}


def _build_pending_reference_selections(
    shot: dict,
    character_db_map: Dict[str, Optional[int]],
    pending_character_variants: Optional[Dict[str, set]],
) -> Optional[dict]:
    """把 shot 的有效形象变化中「尚未终态」的变体解析为 pending_reference_selections。

    结构与 reference_selections 对齐（label 待回填，无 URL）。命中已就绪变体
    （写入 reference_selections）的条目不会出现在 pending 映射中，两块互补。
    生图不读该字段：待回填镜头自动用主参考图；grid_image_task item_type=7
    终态后按 (db_id, label) 回填并清除。
    """
    if not pending_character_variants:
        return None
    pending: Dict[str, dict] = {}
    for change in shot.get('_effective_appearance_changes') or []:
        if not isinstance(change, dict):
            continue
        db_id = character_db_map.get(str(change.get('character_id')))
        if db_id is None:
            continue
        label = str(change.get('label') or '').strip()
        if label in (pending_character_variants.get(str(db_id)) or set()):
            pending[str(db_id)] = {'label': label}
    if not pending:
        return None
    return {'schema_version': 1, 'characters': pending}


def build_storyboard_scenes_from_parsed_script(
    parsed_data: dict,
    style: str = '',
    character_variants: Optional[Dict[str, Dict[str, str]]] = None,
    video_gen_mode: Optional[str] = None,
    max_shot_duration: Optional[float] = None,
    pending_character_variants: Optional[Dict[str, set]] = None,
    decompose_locations: bool = False,
) -> List[dict]:
    """
    Convert llm.script_parser output into StoryboardModel.create_scenes payload.

    One parsed shot becomes one storyboard_scene; dialogue entries under the shot
    become storyboard_dialogue rows.

    character_variants: 角色形象变化变体映射 ``{str(character_db_id): {label: url}}``
    （见 services/script_split_character_variant_service.py）。shot 携带
    ``_effective_appearance_changes`` 且对应变体已生成时，写入
    ``prompt_json.reference_selections``，使分镜生图直接使用新形象。
    pending_character_variants: 仍未终态的变体映射 ``{str(character_db_id): {label, ...}}``，
    命中时写入 ``prompt_json.pending_reference_selections`` 待回填标记（发布不
    等待变体图，宫格任务完成后回填或清除）。
    decompose_locations: 拆分落库分解开关（location_3d_space_design.md §8.1，
    拆分 publish 专用）——True 时先做「场景世界分解」：布景上提 location
    （空则上提、非空则复用）、分镜只留段内增量 + setCamera。必须在
    to_thread 线程中调用（分解含同步 DB 读写）。默认 False：其他调用路径
    （工作流→故事板往返等）保持完整代码链，走预览 legacy 回退态。
    """
    if decompose_locations:
        decompose_parsed_three_codes(parsed_data)
    character_db_map = _build_character_db_map(parsed_data)
    character_name_map = _build_character_name_map(parsed_data)
    mention_names = [name for name in character_name_map.values() if name]
    location_map = _build_location_map(parsed_data)
    prop_map = _build_prop_map(parsed_data)
    spatial_world = parsed_data.get('spatial_world') if isinstance(parsed_data.get('spatial_world'), dict) else None
    scenes: List[dict] = []

    from services.dialogue_emotion import is_enabled as dialogue_emotion_enabled
    from services.dialogue_emotion import normalize_emo_vec
    emotion_on = dialogue_emotion_enabled()

    mode = str(video_gen_mode or '').strip().lower()
    if mode == 'multi_reference':
        from llm.shot_pack import pack_parsed_for_reference_video
        cap = max_shot_duration
        if cap in (None, ''):
            cap = 15
        parsed_data = pack_parsed_for_reference_video(parsed_data, cap)

    for group in parsed_data.get('shot_groups') or []:
        group_name = group.get('group_name') or ''
        group_type = group.get('group_type') or ''
        # 幕名：优先用 group.act_title（LLM 显式输出的幕名），其次从 group_name 剥掉 " - 片段N" 后缀
        raw_act = group.get('act_title') or group.get('act')
        act_name = (str(raw_act).strip() or None) if raw_act else _extract_act_name(group_name)
        for shot in group.get('shots') or []:
            scene_index = len(scenes) + 1
            location = location_map.get(str(shot.get('location_id'))) or {}
            location_name = shot.get('location_name') or location.get('name') or ''
            location_db_id = shot.get('db_location_id', location.get('location_db_id'))
            camera_angle = shot.get('camera_angle') or ''
            shot_type = shot.get('shot_type') or ''

            # 提取当前分镜的道具
            props_present = shot.get('props_present') or []
            shot_props = []
            for pid in props_present:
                p = prop_map.get(str(pid)) or {}
                shot_props.append({
                    'id': p.get('id') or pid,
                    'name': p.get('name') or '',
                    'db_id': p.get('db_id') or p.get('props_db_id'),
                })
            perspective = _compact_join([camera_angle, shot_type], ' / ')
            scene_desc = _compact_join([
                shot.get('opening_frame_description'),
                shot.get('scene_detail'),
            ])
            character_names = []
            for raw_character_id in shot.get('characters_present') or []:
                name = character_name_map.get(str(raw_character_id))
                if name:
                    character_names.append(name)
            character_desc = '、'.join(dict.fromkeys(character_names))

            # 空间提示词模式（storyboard_spatial_prompt_plan.md P3）：
            # - 非 3D 镜：叙事 + spatial_prompt 原文（D1，无 3D 可冲突）；
            # - 3D 镜：叙事 + 派生空间段——此时 three_scene_code 尚未生成
            #   （异步任务写回时由 spatial_3d_task_service 把【机位朝向与背景】
            #   派生段补进 video_prompt 列），发布期不读 spatial_prompt。
            video_prompt = _compact_join([
                shot.get('description'),
                shot.get('scene_detail'),
                shot.get('action'),
                f"镜头运动：{shot.get('camera_movement')}" if shot.get('camera_movement') else None,
                f"叙事目的：{shot.get('narrative_purpose')}" if shot.get('narrative_purpose') else None,
                (
                    str(shot.get('spatial_prompt') or '').strip()
                    if SpatialPromptConstants.SPATIAL_PROMPT_ENABLED
                    and not str(shot.get('three_scene_code') or '').strip()
                    else None
                ),
            ])
            # 幂等拼入完整对白：LLM 已写入 description/action 时不重复；漏写时兜底补「对话：」块
            dialogue_block = _format_dialogues_for_video_prompt(
                shot.get('dialogue') or shot.get('dialogues'),
                character_name_map=character_name_map,
                existing_prompt=video_prompt,
            )
            if dialogue_block:
                video_prompt = _compact_join([video_prompt, dialogue_block])
            # 方位校对等改写会把【【角色】】收成单层【角色】。落库前按角色全名收回，
            # 否则分镜页无法把这些名字当成可引用角色。
            if mention_names:
                scene_desc = normalize_character_mention_tokens(scene_desc, mention_names)
                video_prompt = normalize_character_mention_tokens(video_prompt, mention_names)

            dialogues = []
            for dialogue in shot.get('dialogue') or []:
                text = str(dialogue.get('text') or '').strip()
                if not text:
                    continue
                emo_vec = normalize_emo_vec(dialogue.get('emo_vec')) if emotion_on else None
                if emotion_on:
                    logger.info(
                        "[dialogue-emotion][build-scenes] shot=%s character_id=%s "
                        "raw_emo=%r normalized_emo_vec=%r text_preview=%r",
                        shot.get('shot_id') or shot.get('shot_number'),
                        dialogue.get('character_id'),
                        dialogue.get('emo_vec'),
                        emo_vec,
                        (text[:40] + "...") if len(text) > 40 else text,
                    )
                dialogues.append({
                    'character_id': _dialogue_character_id(dialogue, character_db_map),
                    'text': text,
                    'speed': 1.0,
                    'volume': 100,
                    'emo_vec': emo_vec,
                })

            from services.storyboard_scene_type import resolve_scene_video_type
            resolved_video_type, presentation_meta = resolve_scene_video_type(shot, dialogues)

            prompt_payload = {
                'perspective': perspective,
                'style': style or parsed_data.get('style') or '',
                'scene_desc': scene_desc,
                'character_desc': character_desc,
                'location': {
                    'id': location_db_id,
                    'name': location_name,
                },
                'props': shot_props,
                'source': {
                    'group_id': group.get('group_id'),
                    'group_name': group_name,
                    'group_type': group_type,
                    'shot_id': shot.get('shot_id'),
                    'shot_number': shot.get('shot_number'),
                    'location_id': shot.get('location_id'),
                    'location_name': location_name,
                    'location_db_id': location_db_id,
                    'narrative_purpose': shot.get('narrative_purpose'),
                    'difficulty_reason': shot.get('difficulty_reason'),
                },
            }
            if spatial_world:
                prompt_payload['spatial_world'] = spatial_world
            if isinstance(shot.get('spatial_layout'), dict):
                prompt_payload['spatial_layout'] = shot.get('spatial_layout')
            # 空间提示词（storyboard_spatial_prompt_plan.md P1）：拆分 LLM 的
            # 唯一空间意图字段。3D 异步开启时本镜不写 three_scene_code（后台
            # 任务生成后经 patch_prompt_json 补写），spatial_prompt 随之冻结。
            spatial_prompt = str(shot.get('spatial_prompt') or '').strip()
            if spatial_prompt:
                prompt_payload['spatial_prompt'] = spatial_prompt
            # P1-D 诊断可见性（scene_3d_world_binding_design.md §2.4）：
            # 分解/世界一致性诊断（location_world_created / location_world_
            # reused(_drift) / location_stage_conflict / location_actor_out_
            # of_bounds / location_camera_outside_world 等）此前只挂内存
            # shot 字典，prompt_json 落库不含该字段、日志不打——「由用户在
            # 场景编辑器裁决」一环从未发生（scene 792 实测无此键）。现在
            # 落库（预览诊断面板 :3943 已有读侧，落库即自动可达）+ 逐条日志。
            location_diagnostics = shot.get('location_diagnostics')
            if location_diagnostics:
                prompt_payload['location_diagnostics'] = location_diagnostics
                for diag in location_diagnostics:
                    logger.info(
                        "[location-diag] scene=%s shot=%s %s/%s: %s",
                        scene_index,
                        shot.get('shot_id') or shot.get('shot_number'),
                        diag.get('severity'),
                        diag.get('code'),
                        diag.get('message'),
                    )
            # three.js 空间代码（效果模式 LLM 直出）：规范化围栏后透传，
            # 3D 空间预览按序重放执行（见 docs/storyboard/spatial_3d_preview_design.md）
            three_scene_code = normalize_three_scene_code(shot.get('three_scene_code'))
            if three_scene_code:
                prompt_payload['three_scene_code'] = three_scene_code
                # 生成时的布局副本。之后用户在 3D 空间里改机位只写
                # three_scene_code，这份不覆盖，供「返回初始」。
                prompt_payload['three_scene_code_initial'] = three_scene_code
            # 角色形象变化：已生成的变体直接作为分镜生图参考选择；
            # 未终态的记 pending_reference_selections，由宫格任务终态回填
            reference_selections = _build_reference_selections(
                shot, character_db_map, character_variants)
            if reference_selections:
                prompt_payload['reference_selections'] = reference_selections
            pending_selections = _build_pending_reference_selections(
                shot, character_db_map, pending_character_variants)
            if pending_selections:
                prompt_payload['pending_reference_selections'] = pending_selections

            scenes.append({
                'title': f"分镜{scene_index}",
                'duration': max(1, _safe_float(shot.get('duration'), 5.0)),
                'difficulty': SceneDifficulty.normalize(shot.get('difficulty')),
                'act_name': act_name,
                'prompt': prompt_payload,
                'video_prompt': video_prompt,
                'video_type': resolved_video_type,
                # 音源口径：新分镜默认视频原声，配音落地后保持、不自动切 TTS；
                # 数字人分镜同此（口型音轨内嵌，声音同出）。
                # 见 docs/storyboard/storyboard_timeline_playback.md
                'audio_embedded': True,
                # 发布幂等：用稳定 shot_id 做去重 key（见设计文档 §15）
                'source_shot_key': shot.get('shot_id') or f'scene_{scene_index}',
                'video_config': {
                    'shot_type': shot_type,
                    'camera_angle': camera_angle,
                    'camera_movement': shot.get('camera_movement') or '',
                    **presentation_meta,
                },
                'dialogues': dialogues,
            })

    return scenes


def _folder_owner_id(item: dict):
    raw = item.get('user_id')
    if raw is None:
        raw = item.get('owner_user_id')
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _storyboard_folder_key(item: dict, separate_owners: bool = False) -> str:
    episode_number = item.get('episode_number') or 1
    base = f"{item.get('world_id')}:{episode_number}"
    if not separate_owners:
        return base
    owner_id = _folder_owner_id(item)
    return f"{base}:{owner_id or 0}"


def _to_iso(value):
    return value.isoformat() if hasattr(value, 'isoformat') else value


def build_storyboard_folders(
    scripts: list,
    storyboards: list,
    world_names: dict,
    separate_owners: bool = False,
) -> list:
    folders = {}

    for script in scripts:
        episode_number = script.get('episode_number') or 1
        owner_user_id = _folder_owner_id(script)
        item = {
            'folder_key': _storyboard_folder_key(script, separate_owners),
            'world_id': script.get('world_id'),
            'world_name': world_names.get(script.get('world_id'), ''),
            'episode_number': episode_number,
            'script_id': script.get('id'),
            'script_title': script.get('title') or f"Episode {episode_number}",
            'storyboard_id': None,
            'storyboard_title': None,
            'scene_count': 0,
            'status': 'not_created',
            'owner_user_id': owner_user_id,
            'update_at': _to_iso(script.get('update_time') or script.get('create_time')),
        }
        folders[item['folder_key']] = item

    # 跨属主剧本索引：scope=all / scope=user 按创建者拆分时，故事板属主常与剧本属主
    # 不同（如剧本由 17 创建、故事板由 23 创建）。此时故事板卡片不能因为合并不了
    # 就被标成「剧本缺失」(orphan)——只要同一世界同一集存在任意属主的剧本即可。
    scripts_by_episode = {}
    for script in scripts:
        episode_key = (script.get('world_id'), script.get('episode_number') or 1)
        if episode_key not in scripts_by_episode:
            scripts_by_episode[episode_key] = script

    for storyboard in storyboards:
        key = _storyboard_folder_key(storyboard, separate_owners)
        episode_number = storyboard.get('episode_number') or 1
        owner_user_id = _folder_owner_id(storyboard)
        if key not in folders:
            title = storyboard.get('title') or f"Episode {episode_number}"
            script_match = scripts_by_episode.get((storyboard.get('world_id'), episode_number))
            if script_match is not None:
                script_id = script_match.get('id')
                script_title = script_match.get('title') or title
                status = 'created'
            else:
                script_id = storyboard.get('script_id')
                script_title = title
                status = 'orphan'
            folders[key] = {
                'folder_key': key,
                'world_id': storyboard.get('world_id'),
                'world_name': world_names.get(storyboard.get('world_id'), ''),
                'episode_number': episode_number,
                'script_id': script_id,
                'script_title': script_title,
                'storyboard_id': storyboard.get('id'),
                'storyboard_title': title,
                'scene_count': int(storyboard.get('scene_count') or 0),
                'status': status,
                'owner_user_id': owner_user_id,
                'update_at': _to_iso(storyboard.get('update_at') or storyboard.get('create_at')),
            }
            continue

        folder = folders[key]
        folder['storyboard_id'] = storyboard.get('id')
        folder['storyboard_title'] = storyboard.get('title')
        folder['scene_count'] = int(storyboard.get('scene_count') or 0)
        folder['status'] = 'created'
        folder['update_at'] = _to_iso(storyboard.get('update_at') or folder.get('update_at'))
        if owner_user_id is not None:
            folder['owner_user_id'] = owner_user_id
        if not folder.get('script_id') and storyboard.get('script_id'):
            folder['script_id'] = storyboard.get('script_id')

    return sorted(
        folders.values(),
        key=lambda item: (
            item.get('world_name') or '',
            item.get('world_id') or 0,
            item.get('episode_number') or 0,
        ),
    )


def _folder_script_key(script: dict) -> str:
    episode_number = script.get('episode_number') or 1
    return f"{script.get('world_id')}:{episode_number}"


def dedupe_folder_scripts(scripts: list, separate_owners: bool = False) -> list:
    """同一文件夹键只保留 id 最小的入库剧本。

    默认键是 world_id + 集数。separate_owners 时再按创建者拆开。
    """
    chosen = {}
    for script in scripts:
        key = _storyboard_folder_key(script, separate_owners) if separate_owners else _folder_script_key(script)
        current = chosen.get(key)
        script_id = int(script.get('id') or 0)
        if current is None or script_id < int(current.get('id') or 0):
            chosen[key] = script
    return list(chosen.values())


def apply_folder_owner_nicknames(folders: list, names: dict) -> list:
    """给文件夹补上创建者昵称。无昵称时回退「用户{id}」。"""
    for folder in folders or []:
        raw = folder.get('owner_user_id')
        try:
            owner_id = int(raw)
        except (TypeError, ValueError):
            folder['owner_nickname'] = ''
            continue
        folder['owner_nickname'] = names.get(owner_id) or f"用户{owner_id}"
    return folders


def _world_names_for_ids(user_id: int, world_ids: list, known: dict) -> dict:
    missing = []
    for raw in world_ids:
        try:
            world_id = int(raw)
        except (TypeError, ValueError):
            continue
        if world_id not in known and world_id not in missing:
            missing.append(world_id)
    if not missing:
        return known
    rows = WorldModel.list_names_for_storyboard_folders(user_id, include_all_users=True)
    by_id = {row.get('id'): row.get('name') or '' for row in rows}
    for world_id in missing:
        known[world_id] = by_id.get(world_id, '')
    return known


def collect_storyboard_folder_data(
    user_id: int,
    world_id: Optional[int],
    include_all_users: bool = False,
    owner_user_ids: Optional[list] = None,
) -> list:
    """按已入库剧本聚合文件夹。默认不按 script.user_id 过滤，也不读暂存文件。

    include_all_users：管理员查看全部用户。同一世界同一集按创建者拆开。
    owner_user_ids：管理员查看指定用户。空列表返回空。
    """
    separate_owners = bool(include_all_users or owner_user_ids is not None)
    if owner_user_ids is not None:
        scripts = dedupe_folder_scripts(
            ScriptModel.list_for_owner_folders(owner_user_ids, world_id),
            separate_owners=True,
        )
        storyboards = StoryboardModel.list_folders_by_user(
            user_id,
            world_id,
            owner_user_ids=owner_user_ids,
        )
        if world_id is not None:
            world = WorldModel.get_by_id(world_id)
            world_names = {world_id: world.name if world else ''}
        else:
            world_names = {}
        involved = [item.get('world_id') for item in scripts]
        involved.extend(item.get('world_id') for item in storyboards)
        world_names = _world_names_for_ids(user_id, involved, world_names)
        return build_storyboard_folders(scripts, storyboards, world_names, separate_owners=True)

    if world_id is not None:
        world = WorldModel.get_by_id(world_id)
        world_names = {world_id: world.name if world else ''}
        world_ids = [world_id]
    else:
        # 含伪删除世界，避免已有故事板丢失世界名
        worlds = WorldModel.list_names_for_storyboard_folders(
            user_id,
            include_all_users=include_all_users,
        )
        world_names = {row.get('id'): row.get('name') or '' for row in worlds}
        world_ids = list(world_names.keys())
    scripts = dedupe_folder_scripts(
        ScriptModel.list_for_folders(world_ids),
        separate_owners=separate_owners,
    )
    storyboards = StoryboardModel.list_folders_by_user(
        user_id=user_id,
        world_id=world_id,
        include_all_users=include_all_users,
    )
    return build_storyboard_folders(
        scripts,
        storyboards,
        world_names,
        separate_owners=separate_owners,
    )


async def _ensure_scene_access(scene_id: int, user_id: int, action: str):
    """校验分镜所属故事板的访问权限"""
    scene = await asyncio.to_thread(StoryboardSceneModel.get_by_id, scene_id)
    if not scene:
        return None, JSONResponse(status_code=404, content={'error': '分镜不存在'})
    sb = await asyncio.to_thread(StoryboardModel.get_by_id, scene.storyboard_id)
    if not sb:
        return None, JSONResponse(status_code=404, content={'error': '所属故事板不存在'})
    ensure_resource_access(sb, user_id, action, "故事板")
    return scene, None


async def _ensure_dialogue_access(dialogue_id: int, user_id: int, action: str):
    """校验对话所属分镜→故事板的访问权限"""
    dialogue = await asyncio.to_thread(StoryboardDialogueModel.get_by_id, dialogue_id)
    if not dialogue:
        return None, None, JSONResponse(status_code=404, content={'error': '对话不存在'})
    scene, err = await _ensure_scene_access(dialogue.scene_id, user_id, action)
    if err:
        return None, None, err
    return dialogue, scene, None


class StoryboardVoiceoverSubmissionError(ValueError):
    """Expected voiceover submission validation error."""

    def __init__(self, reason: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.status_code = status_code


def _voiceover_skip(dialogue_id: int, scene_id: Optional[int], reason: str, message: str) -> dict:
    return {
        'dialogue_id': dialogue_id,
        'scene_id': scene_id,
        'reason': reason,
        'message': message,
    }


def submit_storyboard_dialogue_voiceover(
    dialogue_id: int,
    user_id: int,
    config: Optional[dict] = None,
    *,
    strict: bool = True,
) -> dict:
    """Submit one storyboard dialogue voiceover task without waiting for TTS completion."""
    config = config or {}
    constants = StoryboardAudioGenerateConstants
    dialogue = StoryboardDialogueModel.get_by_id(dialogue_id)
    if not dialogue:
        raise StoryboardVoiceoverSubmissionError(
            constants.SKIP_REASON_SUBMIT_FAILED,
            '对话不存在',
            status_code=404,
        )

    scene_id = getattr(dialogue, 'scene_id', None)
    text = str(config.get('text') or getattr(dialogue, 'text', '') or '').strip()
    if not text:
        message = '台词为空，无法生成配音'
        if strict:
            raise StoryboardVoiceoverSubmissionError(constants.SKIP_REASON_EMPTY_TEXT, message)
        return {'success': False, 'skipped': True, **_voiceover_skip(dialogue_id, scene_id, constants.SKIP_REASON_EMPTY_TEXT, message)}

    if config.get('skip_existing') and getattr(dialogue, 'selected_audio_id', None):
        message = '对话已存在选中配音'
        return {'success': False, 'skipped': True, **_voiceover_skip(dialogue_id, scene_id, constants.SKIP_REASON_ALREADY_HAS_SELECTED_AUDIO, message)}

    ref_path = config.get('ref_path')
    character_id = getattr(dialogue, 'character_id', None)
    if not ref_path and character_id:
        character = CharacterModel.get_by_id(character_id)
        ref_path = getattr(character, 'default_voice', None) if character else None

    if not ref_path:
        reason = constants.SKIP_REASON_MISSING_REFERENCE_AUDIO
        message = '角色缺少参考音频'
        if not character_id:
            reason = constants.SKIP_REASON_NARRATION_WITHOUT_VOICE
            message = '旁白缺少默认音色'
        if strict:
            raise StoryboardVoiceoverSubmissionError(reason, message)
        return {'success': False, 'skipped': True, **_voiceover_skip(dialogue_id, scene_id, reason, message)}

    # 四步写库（ai_audio/tasks/dialogue_audio/selected_audio_id）复用原子提交服务，
    # 保证事务内原子一致，不留孤儿记录。事务封闭在 service 内，conn 不外泄。
    # 见 services/storyboard_voiceover_bootstrap_service.py §事务边界与防腐化设计。
    from services.storyboard_voiceover_bootstrap_service import (
        StoryboardVoiceoverBootstrapService,
    )
    # 情感参数仅经企业版门面解析（社区/个人版忽略 body 中的 emo_*，防绕过）
    from services.dialogue_emotion import resolve_tts_emotion_kwargs
    emo_kwargs = resolve_tts_emotion_kwargs(dialogue=dialogue, config=config)
    transaction_id = str(uuid.uuid4())
    extra_audio_kwargs = {'transaction_id': transaction_id}
    extra_audio_kwargs.update(emo_kwargs)
    # 语速取自对话（前端滑杆 0.5~2.0，>1 更快），随任务落 ai_audio.speed 供 TTS 换算 duration_factor
    extra_audio_kwargs['speed'] = normalize_dialogue_tts_speed(getattr(dialogue, 'speed', None))
    # 手动点「生成配音」默认强制重跑（改情感/改台词后可覆盖选中配音）；
    # 自动补缺路径传 skip_existing=True，不会走到 force。
    force_regenerate = bool(config.get('force_regenerate', not config.get('skip_existing')))
    result = StoryboardVoiceoverBootstrapService()._submit_dialogue_voiceover_atomically(
        dialogue_id,
        user_id,
        ref_path=ref_path,
        text=text,
        scene_id=scene_id,
        extra_audio_kwargs=extra_audio_kwargs,
        force_regenerate=force_regenerate,
    )
    if result.get('decision') != 'submitted':
        # 已选中有效配音（reused）或失败：保持与原返回结构兼容
        if strict and result.get('decision') == 'failed':
            raise StoryboardVoiceoverSubmissionError(
                result.get('reason') or constants.SKIP_REASON_SUBMIT_FAILED,
                result.get('message') or 'submit failed',
            )
        return {
            'success': False,
            'skipped': True,
            **_voiceover_skip(
                dialogue_id, scene_id,
                result.get('reason') or constants.SKIP_REASON_ALREADY_HAS_SELECTED_AUDIO,
                result.get('message') or '对话已存在选中配音',
            ),
        }

    return {
        'success': True,
        'dialogue_id': dialogue_id,
        'scene_id': scene_id,
        'audio_id': result.get('audio_id'),
        'dialogue_audio_id': result.get('dialogue_audio_id'),
        'status': 'submitted',
    }


async def _auto_submit_storyboard_dialogue_voiceovers(scenes: list, user_id: int) -> dict:
    """Queue dialogue voiceover tasks after script split without blocking for generation.

    ⚠️ 已废弃：自动配音逻辑已迁移到 StoryboardVoiceoverBootstrapService.ensure_for_split_task，
    由 script_split_engine.step_publish 在 publishing 阶段调用（按 script_split_task_id 对账，
    支持崩溃恢复与原子提交）。本函数仅保留向后兼容，不应再被新代码调用。
    """
    constants = StoryboardAudioGenerateConstants
    result = {
        'enabled': bool(constants.ENABLE_AUTO_AFTER_SCRIPT_SPLIT),
        'submitted_count': 0,
        'skipped_count': 0,
        'submitted': [],
        'skipped': [],
    }
    if not result['enabled']:
        return result

    submitted_count = 0
    for scene in scenes or []:
        scene_id = scene.get('id') if isinstance(scene, dict) else None
        for dialogue in (scene.get('dialogues') or []):
            dialogue_id = dialogue.get('id')
            if not dialogue_id:
                continue
            if submitted_count >= constants.MAX_AUTO_SUBMIT_PER_SPLIT:
                result['skipped'].append(_voiceover_skip(
                    int(dialogue_id),
                    scene_id,
                    constants.SKIP_REASON_LIMIT_REACHED,
                    '达到自动提交数量上限',
                ))
                continue
            try:
                item = await asyncio.to_thread(
                    submit_storyboard_dialogue_voiceover,
                    int(dialogue_id),
                    user_id,
                    {'skip_existing': True},
                    strict=False,
                )
            except Exception as exc:
                logger.warning(
                    "Failed to auto-submit storyboard dialogue voiceover dialogue_id=%s: %s",
                    dialogue_id,
                    exc,
                    exc_info=True,
                )
                item = {
                    'success': False,
                    'skipped': True,
                    **_voiceover_skip(
                        int(dialogue_id),
                        scene_id,
                        constants.SKIP_REASON_SUBMIT_FAILED,
                        str(exc),
                    ),
                }
            if item.get('success'):
                result['submitted'].append(item)
                submitted_count += 1
            else:
                result['skipped'].append({
                    'dialogue_id': item.get('dialogue_id', dialogue_id),
                    'scene_id': item.get('scene_id', scene_id),
                    'reason': item.get('reason') or constants.SKIP_REASON_SUBMIT_FAILED,
                    'message': item.get('message') or '',
                })

    result['submitted_count'] = len(result['submitted'])
    result['skipped_count'] = len(result['skipped'])
    return result


async def _resolve_sort_value(get_by_id_fn, entity_id: Optional[int]) -> Optional[float]:
    """取某记录的 sort_order；entity_id 为 None 返回 None（表示边界）"""
    if entity_id is None:
        return None
    entity = await asyncio.to_thread(get_by_id_fn, entity_id)
    return float(entity.sort_order) if entity else None


async def _compute_insert_sort(
    rebalance_fn,
    owner_id: int,
    get_by_id_fn,
    prev_id: Optional[int],
    next_id: Optional[int],
) -> float:
    """
    浮点二分：计算在 prev_id 与 next_id 之间插入的 sort_order。
    精度耗尽时自动 rebalance(owner_id) 后重查 prev/next 重算。
    """
    prev_sort = await _resolve_sort_value(get_by_id_fn, prev_id)
    next_sort = await _resolve_sort_value(get_by_id_fn, next_id)
    mid = compute_sort_between(prev_sort, next_sort)
    if is_precision_exhausted(mid, prev_sort, next_sort):
        await asyncio.to_thread(rebalance_fn, owner_id)
        prev_sort = await _resolve_sort_value(get_by_id_fn, prev_id)
        next_sort = await _resolve_sort_value(get_by_id_fn, next_id)
        mid = compute_sort_between(prev_sort, next_sort)
    return mid


def _public_cancel_requested(value) -> int:
    """只把真正的整数 1 暴露给前端。MagicMock 之类的真值不能当成已请求取消。"""
    return 1 if type(value) is int and value == 1 else 0


async def _asset_task_info(scene, asset_type: str) -> Optional[dict]:
    """从 scene 的选中指针取 asset → ai_tools 的状态/结果"""
    ptr_map = {
        'first_frame': scene.selected_first_frame_id,
        'last_frame': scene.selected_last_frame_id,
        'video': scene.selected_video_id,
    }
    asset_id = ptr_map.get(asset_type)
    if not asset_id:
        return None
    asset = await asyncio.to_thread(StoryboardSceneAssetModel.get_by_id, asset_id)
    if not asset:
        return None
    info = {
        'asset_id': asset.id,
        'asset_type': asset.asset_type,
        'result_url': asset.result_url,
        'status': None,
        'error': None,
        'cancel_requested': 0,
        # 关联任务 ID：前端候选卡「查看生成状态时间轴」（GET /api/ai-tools/{id}/timeline）
        'ai_tool_id': asset.ai_tool_id,
    }
    if asset.ai_tool_id:
        tool = await asyncio.to_thread(AIToolsModel.get_by_id, asset.ai_tool_id)
        if tool:
            info['status'] = tool.status
            info['error'] = tool.message
            info['cancel_requested'] = _public_cancel_requested(getattr(tool, 'cancel_requested', 0))
            # 失败原因是否命中内容审核违规（前端 ContentViolation 识别用）
            info['is_content_violation'] = is_content_moderation_user_message(tool.message)
            # 仅在 asset 自身没有 result_url 时，才用 ai_tool.result_url 兜底。
            # 宫格拆分场景下，多个 asset 共享同一个 ai_tool，而 ai_tool.result_url
            # 存的是整张宫格图（如 upload/storyboard/temp/xxx.png），asset.result_url
            # 才是拆分后的单格图（upload/storyboard/first_frame/xxx.png）。
            # 无条件覆盖会导致前端轮询时把单格图回退成宫格图。
            if tool.result_url and not info.get('result_url'):
                info['result_url'] = tool.result_url
    return info


def _generating_row_task_info(row: Optional[dict], asset_type: str) -> Optional[dict]:
    """生成中资产的轮询信息（延迟选中：选中指针在成功前不指向生成中任务）。

    row 来自 resolve_scene_generation_bindings（已 LEFT JOIN ai_tools 状态与结果）。
    """
    if not row:
        return None
    return {
        'asset_id': row.get('id'),
        'asset_type': asset_type,
        'result_url': str(row.get('asset_result_url') or row.get('tool_result_url') or '').strip(),
        'status': row.get('status'),
        'error': None,
        'cancel_requested': _public_cancel_requested(row.get('cancel_requested')),
        # 关联任务 ID：前端生成中占位卡「查看生成状态时间轴」
        'ai_tool_id': row.get('ai_tool_id'),
    }


def _enrich_scene_asset_result_urls(assets: list) -> list:
    """为候选资产补全 ai_tools 中的任务结果 URL/状态。需在 asyncio.to_thread 中调用。"""
    enriched = []
    for asset in assets or []:
        item = asset.to_dict() if hasattr(asset, 'to_dict') else dict(asset)
        ai_tool_id = item.get('ai_tool_id')
        if not ai_tool_id:
            item['result_url'] = _normalize_storyboard_upload_browser_url(item.get('result_url'))
            enriched.append(item)
            continue

        try:
            tool = AIToolsModel.get_by_id(int(ai_tool_id))
        except Exception as exc:
            logger.warning(f"Failed to enrich storyboard scene asset {item.get('id')} from ai_tools {ai_tool_id}: {exc}")
            enriched.append(item)
            continue

        if not tool:
            enriched.append(item)
            continue

        tool_info = tool.to_dict() if hasattr(tool, 'to_dict') else {}
        # 仅补全真正的任务产出 URL。image_path / video_path 是输入参考图/视频路径
        # （图生图时多为逗号拼接的多张参考图），不能当作候选缩略图 result_url，
        # 否则生成中的资产会渲染出无法显示的破图。
        result_url = (
            tool_info.get('result_url')
            or getattr(tool, 'result_url', None)
        )
        if result_url and not item.get('result_url'):
            item['result_url'] = result_url

        for key in ('status', 'message', 'project_id'):
            value = tool_info.get(key, getattr(tool, key, None))
            if value is not None and item.get(key) in (None, ''):
                item[key] = value
        item['cancel_requested'] = _public_cancel_requested(
            tool_info.get('cancel_requested', getattr(tool, 'cancel_requested', 0))
        )

        enriched.append(item)
    return enriched


def _normalize_storyboard_upload_browser_url(url: Any) -> Any:
    """把历史手工上传的本机绝对地址转换为浏览器可访问的同源地址。"""
    text = str(url or '').strip()
    if not text:
        return url
    parsed = urlparse(text)
    if (
        parsed.hostname in {'localhost', '127.0.0.1', '0.0.0.0', '::1'}
        and parsed.path.startswith('/upload/storyboard/')
    ):
        suffix = f'?{parsed.query}' if parsed.query else ''
        return f'{parsed.path}{suffix}'
    return text


async def _attach_dialogues(scenes: list) -> list:
    """为每个分镜附加其对话列表（供前端直接渲染）"""
    for sc in scenes:
        sc['dialogues'] = await asyncio.to_thread(
            StoryboardDialogueModel.list_by_scene, sc['id']
        )
    return scenes


def _enrich_scene_location_props(scenes: list) -> list:
    """后端返回补全：从 prompt_json 提取 location/props 到顶层，方便前端显示当前分镜的场景/道具（带头像）"""
    for sc in scenes:
        pj = sc.get('prompt_json') or {}
        if isinstance(pj, str):
            try:
                pj = json.loads(pj)
            except Exception:
                pj = {}
        if not sc.get('location'):
            loc = pj.get('location') or (pj.get('source') and {
                'id': pj['source'].get('location_db_id'),
                'name': pj['source'].get('location_name'),
            } or None)
            if loc:
                sc['location'] = loc
        if not sc.get('props'):
            pr = pj.get('props')
            if pr:
                sc['props'] = pr
    return scenes


def _scene_prompt_dict(scene) -> Dict[str, Any]:
    prompt = scene.prompt_json
    if isinstance(prompt, str):
        try:
            prompt = json.loads(prompt)
        except Exception:
            prompt = {}
    return prompt if isinstance(prompt, dict) else {}


def _storyboard_value(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(key, default)
    return getattr(value, key, default)


def _normalize_storyboard_agent_reference_url(url: Any) -> str:
    """Return one HTTP(S) image URL suitable for Agent image inputs."""
    text = str(url or "").strip().replace("\\", "/")
    if not text or "," in text:
        return ""
    if text.startswith(("http://", "https://")):
        return text
    relative = text.lstrip("/")
    if not relative.startswith("upload/"):
        return ""
    try:
        host = str((get_config().get("server", {}) or {}).get("host") or "").strip()
    except Exception:
        host = ""
    return f"{host.rstrip('/')}/{relative}" if host else ""


def scene_prompt_json_dict(scene: Any) -> Dict[str, Any]:
    """分镜 prompt_json → dict（dict 行 / ORM 行 / JSON 字符串统一）。"""
    if scene is None:
        return {}
    raw = scene.get("prompt_json") if isinstance(scene, dict) else getattr(scene, "prompt_json", None)
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def _build_storyboard_spatial_constraints(prompt_json: Any) -> Dict[str, Any]:
    """Extract the current shot's actionable spatial constraints for the Agent LLM."""
    if isinstance(prompt_json, str):
        try:
            prompt_json = json.loads(prompt_json)
        except Exception:
            prompt_json = {}
    if not isinstance(prompt_json, dict):
        return {}
    spatial = prompt_json.get("spatial_layout")
    if not isinstance(spatial, dict):
        # 空间提示词模式：无 spatial_layout 的镜（旧数据/精简 schema）仍可把
        # spatial_prompt 作为 Agent 空间约束输出。
        if SpatialPromptConstants.SPATIAL_PROMPT_ENABLED:
            spatial_prompt = str(prompt_json.get("spatial_prompt") or "").strip()
            if spatial_prompt:
                return {"spatial_prompt": spatial_prompt}
        return {}

    refs = spatial.get("space_unit_refs")
    refs = refs if isinstance(refs, list) else []
    ref_keys = {str(ref) for ref in refs if ref not in (None, "")}
    spatial_world = prompt_json.get("spatial_world")
    world_units = spatial_world.get("space_units") if isinstance(spatial_world, dict) else []
    active_units = []
    for unit in world_units if isinstance(world_units, list) else []:
        if not isinstance(unit, dict):
            continue
        unit_id = unit.get("space_unit_id") or unit.get("id")
        if not ref_keys or str(unit_id) in ref_keys:
            active_units.append(unit)

    spatial_context = build_spatial_prompt_context(
        spatial,
        spatial_world if isinstance(spatial_world, dict) else None,
    )
    camera_anchor = spatial.get("camera_anchor") if isinstance(spatial.get("camera_anchor"), dict) else {}
    raw_camera_pose = spatial.get("camera_pose")
    if not isinstance(raw_camera_pose, dict):
        raw_camera_pose = camera_anchor.get("camera_pose") if isinstance(camera_anchor.get("camera_pose"), dict) else {}

    continuity = spatial.get("continuity") if isinstance(spatial.get("continuity"), dict) else {}
    # 空间提示词模式：camera_anchor 自由文本（description/camera_position 等）
    # 已删（附录 A）——compact_anchor 只保留 screen_axis_mapping（非 3D 宫格
    # 二维核对口径），机位/背景语义改带 spatial_prompt。
    if SpatialPromptConstants.SPATIAL_PROMPT_ENABLED:
        anchor_keys = ("screen_axis_mapping",)
    else:
        anchor_keys = (
            "description", "camera_position", "shooting_direction", "relative_to_character",
            "view_direction", "screen_axis_mapping", "screen_composition",
        )
    compact_anchor = {
        key: camera_anchor.get(key)
        for key in anchor_keys
        if camera_anchor.get(key) not in (None, "")
    }
    compact = {
        "schema_version": spatial.get("schema_version") or 1,
        "space_unit_refs": refs,
        "space_units": active_units,
        "camera_pose": spatial_context.get("camera_pose") or raw_camera_pose,
        "camera_anchor": compact_anchor,
        "visible_entities": spatial_context.get("visible_entities") or [],
        "continuity_only_entities": spatial_context.get("hidden_entities") or [],
        "continuity": continuity,
    }
    # 机位/背景语义（空间提示词模式）：compact_anchor 已去掉自由文本字段
    spatial_prompt = str(prompt_json.get("spatial_prompt") or "").strip()
    if spatial_prompt:
        compact["spatial_prompt"] = spatial_prompt
    return compact


def _scene_character_positions(scene: Any) -> Dict[int, Dict[str, str]]:
    """提取当前镜头可见角色的画面位置映射（供视频模式标注说话角色位置）。

    仅从 prompt_json.spatial_layout 解析 visible_entities，构建
    {character_db_id(int): {name, screen_position, slot}} 映射。
    关联键为 entity["db_id"]（=character_db_id），与 storyboard_dialogue.character_id 对应。
    解析失败或缺数据时返回空 dict，调用方按"静默降级"处理（只显示角色名）。
    不渲染原空间约束大 JSON 段，仅做轻量位置提取。
    """
    prompt_json = _scene_prompt_dict(scene)
    spatial = prompt_json.get("spatial_layout")
    if not isinstance(spatial, dict):
        return {}
    spatial_world = prompt_json.get("spatial_world")
    try:
        spatial_context = build_spatial_prompt_context(
            spatial,
            spatial_world if isinstance(spatial_world, dict) else None,
        )
    except Exception:
        return {}
    position_map: Dict[int, Dict[str, str]] = {}
    for entity in (spatial_context.get("visible_entities") or []):
        if not isinstance(entity, dict):
            continue
        # 仅关注角色实体（occupant_type 缺省视为角色）
        if str(entity.get("occupant_type") or "character").lower() not in ("character", ""):
            continue
        raw_db_id = entity.get("db_id") or entity.get("character_db_id")
        try:
            db_id = int(raw_db_id) if raw_db_id not in (None, "") else None
        except (TypeError, ValueError):
            db_id = None
        if db_id is None:
            continue
        # 屏幕位置优先用投影后的精确位置，回退原始位置
        screen_position = (
            entity.get("derived_screen_position")
            or entity.get("screen_position")
            or ""
        )
        position_map[db_id] = {
            "name": str(entity.get("name") or "").strip(),
            "screen_position": str(screen_position or "").strip(),
            "slot": str(entity.get("slot") or "").strip(),
        }
    return position_map


def _format_scene_dialogues(
    dialogues: Optional[List[Dict[str, Any]]],
    characters: Optional[List[Dict[str, Any]]],
    position_map: Optional[Dict[int, Dict[str, str]]] = None,
) -> str:
    """格式化分镜对话段落（供视频模式提示词）。

    逐条列出台词，标注说话角色名与画面位置；位置命中 position_map 才标注，
    未命中/缺数据静默省略（静默降级）。旁白（character_id NULL）单独处理。
    无对话返回占位文本。
    """
    characters = characters or []
    position_map = position_map or {}
    # 角色 id -> name 映射
    char_name_map: Dict[int, str] = {}
    for ch in characters:
        if not isinstance(ch, dict):
            continue
        ch_id = ch.get("id")
        try:
            ch_id_int = int(ch_id) if ch_id not in (None, "") else None
        except (TypeError, ValueError):
            ch_id_int = None
        if ch_id_int is not None and ch.get("name"):
            char_name_map[ch_id_int] = str(ch["name"]).strip()

    dialogues = dialogues or []
    if not dialogues:
        return "（无对话）"

    lines: List[str] = []
    for idx, d in enumerate(dialogues, start=1):
        if not isinstance(d, dict):
            continue
        text = (d.get("text") or "").strip()
        raw_char_id = d.get("character_id")
        try:
            char_id = int(raw_char_id) if raw_char_id not in (None, "") else None
        except (TypeError, ValueError):
            char_id = None
        if char_id is None:
            speaker = "旁白"
        else:
            speaker = char_name_map.get(char_id) or f"角色{char_id}"
            pos = position_map.get(char_id)
            if pos and pos.get("screen_position"):
                speaker = f"{speaker} · {pos['screen_position']}"
        lines.append(f"{idx}. [{speaker}] {text}")
    if not lines:
        return "（无对话）"
    return "\n".join(lines)


def _storyboard_neighbor_summary(scene: Any, direction: str) -> Dict[str, Any]:
    prompt = _storyboard_value(scene, "prompt_json", {}) or {}
    if isinstance(prompt, str):
        try:
            prompt = json.loads(prompt)
        except Exception:
            prompt = {}
    prompt = prompt if isinstance(prompt, dict) else {}
    prompt_parts = [
        prompt.get("scene_desc"),
        prompt.get("character_desc"),
    ]
    return {
        "scene_id": _storyboard_value(scene, "id"),
        "direction": direction,
        "title": _storyboard_value(scene, "title", "") or "",
        "first_frame_url": _normalize_storyboard_agent_reference_url(
            _storyboard_value(scene, "first_frame_url", "")
        ),
        "prompt_summary": "\n".join(str(part).strip() for part in prompt_parts if str(part or "").strip()),
        "spatial_constraints": _build_storyboard_spatial_constraints(prompt),
    }


def _load_storyboard_agent_neighbors(scene: Any) -> Dict[str, Optional[Dict[str, Any]]]:
    """Load only the immediate previous/next storyboard scenes in stable display order."""
    storyboard_id = _storyboard_value(scene, "storyboard_id")
    scene_id = _storyboard_value(scene, "id")
    if not storyboard_id or not scene_id:
        return {"previous": None, "next": None}
    scenes = StoryboardSceneModel.list_by_storyboard(int(storyboard_id)) or []
    scenes = sorted(
        scenes,
        key=lambda item: (
            float(_storyboard_value(item, "sort_order", 0) or 0),
            int(_storyboard_value(item, "id", 0) or 0),
        ),
    )
    index = next(
        (idx for idx, item in enumerate(scenes) if int(_storyboard_value(item, "id", 0) or 0) == int(scene_id)),
        None,
    )
    if index is None:
        return {"previous": None, "next": None}
    previous = scenes[index - 1] if index > 0 else None
    next_scene = scenes[index + 1] if index + 1 < len(scenes) else None
    return {
        "previous": _storyboard_neighbor_summary(previous, "previous") if previous else None,
        "next": _storyboard_neighbor_summary(next_scene, "next") if next_scene else None,
    }


def _append_storyboard_agent_frame_reference(
    items: List[Dict[str, Any]],
    url: Any,
    *,
    source_type: str,
    title: str = "",
) -> bool:
    """Append one current/neighbor frame to the ordered reference manifest."""
    normalized_url = _normalize_storyboard_agent_reference_url(url)
    if not normalized_url:
        return False
    existing_urls = {
        _normalize_storyboard_agent_reference_url(item.get("url"))
        for item in items
        if isinstance(item, dict)
    }
    if normalized_url in existing_urls:
        return False

    metadata = {
        "current_frame": ("当前分镜已有首帧", "当前分镜已有首帧，仅作为待修改画面"),
        "previous_frame": ("前一分镜首帧", "前一分镜首帧，仅用于上游连续性"),
        "next_frame": ("后一分镜首帧", "后一分镜首帧，仅用于下游连续性"),
    }
    item_type, label = metadata.get(source_type, ("分镜首帧", "分镜首帧连续性参考"))
    items.append({
        "url": normalized_url,
        "type": item_type,
        "name": str(title or "").strip(),
        "label": label,
        "source_type": source_type,
    })
    return True


def _append_storyboard_agent_neighbor_references(
    items: List[Dict[str, Any]],
    neighbors: Optional[Dict[str, Any]],
) -> None:
    neighbors = neighbors if isinstance(neighbors, dict) else {}
    for direction, source_type in (("previous", "previous_frame"), ("next", "next_frame")):
        neighbor = neighbors.get(direction)
        if not isinstance(neighbor, dict):
            continue
        _append_storyboard_agent_frame_reference(
            items,
            neighbor.get("first_frame_url"),
            source_type=source_type,
            title=str(neighbor.get("title") or ""),
        )


def _build_storyboard_agent_image_references(
    *,
    base_reference_images: Optional[List[str]],
    base_reference_items: Optional[List[Dict[str, Any]]],
    current_first_frame_url: Any,
    current_title: str,
    neighbors: Optional[Dict[str, Any]],
    user_reference_urls: Optional[List[str]],
) -> tuple[List[str], List[Dict[str, Any]]]:
    """Build one aligned image-reference manifest without mutating service output."""
    items: List[Dict[str, Any]] = []
    for source_item in base_reference_items or []:
        if not isinstance(source_item, dict):
            continue
        normalized_url = _normalize_storyboard_agent_reference_url(source_item.get("url"))
        if not normalized_url or normalized_url in reference_urls(items):
            continue
        item = dict(source_item)
        item["url"] = normalized_url
        items.append(item)

    for url in base_reference_images or []:
        normalized_url = _normalize_storyboard_agent_reference_url(url)
        if not normalized_url or normalized_url in reference_urls(items):
            continue
        items.append({
            "url": normalized_url,
            "type": "参考图",
            "name": "",
            "label": "当前分镜资产参考图",
        })

    _append_storyboard_agent_frame_reference(
        items,
        current_first_frame_url,
        source_type="current_frame",
        title=current_title,
    )
    _append_storyboard_agent_neighbor_references(items, neighbors)

    user_index = 0
    for url in user_reference_urls or []:
        normalized_url = _normalize_storyboard_agent_reference_url(url)
        if not normalized_url or normalized_url in reference_urls(items):
            continue
        user_index += 1
        items.append({
            "url": normalized_url,
            "label": f"用户上传参考图{user_index}",
            "type": "参考图",
            "name": "",
            "source_type": "user_reference",
        })
    return reference_urls(items), items


def _normalize_auth_token(token: Optional[str]) -> str:
    token = (token or '').strip()
    if token.lower().startswith('bearer '):
        token = token[7:].strip()
    return token


def _storyboard_scene_chat_session_id(scene_id: int) -> str:
    return f"storyboard-scene-{scene_id}"


def _record_storyboard_agent_message(
    scene_id: int,
    role: str,
    content: Any,
    task_id: Optional[str] = None,
    message_type: str = "text",
    visibility: str = "both",
    source: str = "storyboard_agent",
) -> Optional[Dict[str, Any]]:
    from model.chat_messages import ChatMessagesModel

    message_id = str(uuid.uuid4())
    entity = ChatMessagesModel.create(
        message_id=message_id,
        session_id=_storyboard_scene_chat_session_id(scene_id),
        role=role,
        message_type=message_type,
        content=json.dumps(content if content is not None else "", ensure_ascii=False),
        idempotency_key=f"storyboard_scene:{scene_id}:{task_id or message_id}:{role}:{source}",
        source=source,
        agent_scope="storyboard_scene",
        context_state="active",
        task_id=task_id,
        agent_id="storyboard_image_agent",
        visibility=visibility,
    )
    return entity.to_frontend_dict() if entity else None


def _list_storyboard_agent_messages(scene_id: int, for_context: bool = False) -> List[Dict[str, Any]]:
    from model.chat_messages import ChatMessagesModel

    entities = ChatMessagesModel.list_for_session(
        _storyboard_scene_chat_session_id(scene_id),
        agent_scope="storyboard_scene",
        visibility=["both", "llm"] if for_context else ["both", "user", "llm"],
        exclude_context_state=["deleted"],
        exclude_message_types=["tool_definitions"],
        limit=100,
    )
    messages = []
    for entity in entities:
        data = entity.to_frontend_dict()
        content = data.get("content")
        if isinstance(content, dict):
            content = content.get("content") or content.get("message") or json.dumps(content, ensure_ascii=False)
        if for_context:
            if entity.role not in ("user", "assistant"):
                continue
            messages.append({"role": entity.role, "content": str(content or "")})
        else:
            data["content"] = content or ""
            messages.append(data)
    return messages


def _build_storyboard_agent_message(
    user_message: str,
    scene,
    storyboard,
    first_frame_url: Optional[str] = None,
    reference_images: Optional[List[str]] = None,
    reference_image_items: Optional[List[Dict[str, Any]]] = None,
    generation_target: str = "image",
    image_mode: Optional[str] = None,
    video_input_urls: Optional[List[str]] = None,
    video_duration_seconds: Optional[int] = None,
    video_resolution: Optional[str] = None,
    clip_to_audio_duration: Optional[bool] = None,
    video_model_name: Optional[str] = None,
    video_task_id: Optional[int] = None,
    spatial_constraints: Optional[Dict[str, Any]] = None,
    neighbor_contexts: Optional[Dict[str, Any]] = None,
    dialogues: Optional[List[Dict[str, Any]]] = None,
    characters: Optional[List[Dict[str, Any]]] = None,
    frame_mention_legend: str = "",
    video_slot_items: Optional[List[Dict[str, Any]]] = None,
) -> str:
    is_video = generation_target == "video"
    prompt = _scene_prompt_dict(scene)
    first_frame_line = first_frame_url or "无"
    reference_images = reference_images or []
    reference_image_items = reference_image_items or []
    # 以下段落仅 image 模式渲染，video 模式精简掉，故 video 模式无需序列化
    spatial_constraints = spatial_constraints or _build_storyboard_spatial_constraints(prompt)
    neighbor_contexts = neighbor_contexts if isinstance(neighbor_contexts, dict) else {}
    prompt_json = "" if is_video else json.dumps(prompt, ensure_ascii=False, indent=2)
    spatial_constraints_json = "" if is_video else json.dumps(spatial_constraints, ensure_ascii=False, indent=2)
    neighbor_contexts_json = "" if is_video else json.dumps(neighbor_contexts, ensure_ascii=False, indent=2)
    video_input_urls = [str(u).strip() for u in (video_input_urls or []) if str(u).strip()]
    image_mode = (image_mode or 'first_last_frame').strip().lower()
    if image_mode not in ('first_last_frame', 'multi_reference', 'first_last_with_ref'):
        image_mode = 'first_last_frame'
    reference_legend = build_reference_legend(reference_image_items)
    if reference_image_items:
        reference_lines = [
            f"- 图{idx}：{item.get('label') or (str(item.get('type') or '参考图') + ('：' + str(item.get('name')) if item.get('name') else '')) or item.get('url')}，URL：{item.get('url')}"
            for idx, item in enumerate(reference_image_items, start=1)
        ]
    else:
        reference_lines = [f"- 图{idx}：{url}" for idx, url in enumerate(reference_images, start=1)]
    reference_block = "\n".join(reference_lines) if reference_lines else "无"
    if generation_target == "video":
        is_digital_human = str(getattr(scene, 'video_type', '') or '') == SceneVideoType.DIGITAL_HUMAN
        duration_line = str(int(video_duration_seconds)) if video_duration_seconds else str(scene.duration or 5)
        resolution_line = video_resolution or '模型默认'
        clip_line = '开启（导出时裁到配音时长）' if clip_to_audio_duration else '关闭（导出使用完整视频）'
        if is_digital_human:
            target_intro = "请基于当前分镜视频提示词与用户要求，生成该分镜的 MiniMax H3 数字人对口型视频。"
            video_input_block = "系统会从当前分镜解析角色图和已完成的配音，无需也不得由模型传入 URL。"
            tool_instruction = (
                "本次目标是生成数字人对口型视频（MiniMax H3），必须调用 generate_digital_human。"
                "不得调用 image_to_video、generate_text_to_video 或任何图片生成工具。"
                "系统会从当前分镜解析角色图和已完成的配音，严禁捏造或传入图片、音频 URL。"
            )
        elif video_input_urls:
            target_intro = "请基于当前分镜画面提示词、视频提示词与用户要求，生成该分镜视频。"
            if image_mode == 'multi_reference':
                mode_desc = "全能参考模式（multi_reference）：【图生视频输入图】中的全部 URL 均为参考图，按顺序用英文逗号拼接为 image_urls，image_mode 必须传 multi_reference。"
                if video_slot_items:
                    slot_labels = []
                    for idx, url in enumerate(video_input_urls, start=1):
                        item = video_slot_items[idx - 1] if idx - 1 < len(video_slot_items) else {}
                        role = str((item or {}).get("type") or "参考")
                        name = str((item or {}).get("name") or "").strip()
                        label = f"{role}：{name}" if name else role
                        slot_labels.append(f"- 图{idx}（{label}）：{url}")
                else:
                    slot_labels = [f"- 图{idx}（参考）：{url}" for idx, url in enumerate(video_input_urls, start=1)]
            else:
                mode_desc = (
                    "首尾帧模式（first_last_frame）：【图生视频输入图】第1张为首帧，第2张（若有）为尾帧；"
                    "按顺序用英文逗号拼接为 image_urls，image_mode 必须传 first_last_frame。"
                )
                slot_labels = []
                for idx, url in enumerate(video_input_urls, start=1):
                    role = "首帧" if idx == 1 else ("尾帧" if idx == 2 else f"图{idx}")
                    slot_labels.append(f"- 图{idx}（{role}）：{url}")
            video_input_block = "\n".join(slot_labels)
            tool_instruction = (
                f"本次目标是生成视频。{mode_desc}"
                "必须调用 image_to_video，image_urls 只能使用【视频输入说明】中的 URL，严禁捏造 URL 或混入任何其它来源的图。"
                "不要调用图片生成工具。"
            )
        else:
            target_intro = "请基于当前分镜画面提示词、视频提示词与用户要求，生成该分镜视频。"
            video_input_block = "无"
            tool_instruction = (
                "本次目标是生成视频。当前没有任何图生视频输入图，必须调用 generate_text_to_video。"
                "不要调用 image_to_video 或图片生成工具。"
            )
        model_display = (video_model_name or '').strip() or (
            f"task_id={video_task_id}" if video_task_id is not None else "系统默认"
        )
        video_mode_block = f"""
【视频图片模式】
{image_mode}

【视频生成参数】
- 视频模型（已由系统按用户当前齿轮选择注入，禁止自行更换或调用 list_video_models 改选）：{model_display}
- duration_seconds（必须原样传给本次允许的视频工具）：{duration_line}
- resolution：{resolution_line}
- 裁剪至配音时长（仅导出使用，生成时不必处理）：{clip_line}

【视频输入说明】
{video_input_block}
"""
        # 视频模式新增：分镜对话/台词段落，并标注说话角色画面位置
        position_map = _scene_character_positions(scene)
        dialogues_block = _format_scene_dialogues(dialogues, characters, position_map)
        video_mode_block += f"\n【分镜对话/台词】\n{dialogues_block}\n"
        dialogues_has_text = bool(dialogues) and dialogues_block != "（无对话）"
        if dialogues_has_text:
            # 台词交付协议紧邻【分镜对话/台词】段落，强化 LLM 注意力
            video_mode_block += (
                "\n【台词交付协议（最高优先级，违反即失败）】\n"
                "1. 视频工具 prompt 中必须设置独立的「台词区」，与运动/画面描述物理分离，不得把台词嵌进任何描述句。\n"
                "2. 台词区格式固定为：Dialogue: \"<逐字复制原文>\"（多条用 ; 分隔，按【分镜对话/台词】顺序）。\n"
                "3. 台词文本必须从【分镜对话/台词】逐字复制：严禁翻译（禁止英文释义/括注/音译）；严禁截断、删减、合并、拆分或改写（含标点）；严禁补写原文没有的台词。\n"
                "4. 运动描述只描述画面与镜头运动，不得在其中重复、转述或翻译任何台词。\n"
                "5. 说话角色的画面位置严格遵循【分镜对话/台词】中的标注，不得臆造。\n"
            )
        tool_instruction = (
            tool_instruction
            + f" 调用视频工具时 duration_seconds 必须为 {duration_line}，严禁擅自改时长。"
            + (f" 若工具支持 resolution 参数，传入 {resolution_line}。" if video_resolution else "")
            + " 视频模型已由系统注入，禁止调用 list_video_models 改选，禁止自行传入 task_type。"
            + (
                " 调用视频工具时，prompt 必须严格按上方【台词交付协议】处理【分镜对话/台词】中的全部台词，不得翻译、改写、截断、增删或嵌进描述句。"
                if dialogues_has_text
                else ""
            )
        )
        if frame_mention_legend:
            tool_instruction += (
                " 参考图顺序已按 @首帧图 / @尾帧图 排好。"
                "image_urls 必须按【视频输入说明】的顺序原样拼接，image_mode 仍是 multi_reference。"
                "prompt 末尾必须原样包含这段说明，不得改写其中的「图N是首帧」或「图N是尾帧」："
                + frame_mention_legend
            )
    else:
        video_mode_block = ""
        target_intro = "请基于当前分镜画面提示词，与用户对话并生成/编辑该分镜首帧。"
        tool_instruction = (
            "当前分镜有参考图，必须调用 edit_image，并把【参考图清单】中的 URL 按顺序用英文逗号拼接为 image_url；"
            "不要询问用户选择文生图还是图生图。"
            if reference_images
            else "当前分镜没有可用参考图，调用 generate_text_to_image。"
        )
    current_scene_block = f"""【当前分镜】
- 标题：{scene.title or ''}
- 时长：{scene.duration or 5} 秒
- 全局画风：{getattr(storyboard, 'style', '') or ''}
- 画幅比例：{getattr(storyboard, 'workflow_ratio', '') or ''}
- 已有首帧 URL：{first_frame_line}"""

    if is_video:
        # 视频模式：精简提示词，仅保留用户要求、当前分镜、视频参数与对话台词。
        # 删除参考图清单/说明、空间硬约束、相邻分镜、prompt_json（画面提示词）等冗余段落。
        # 视频模式额外去掉「标题」子项（视频模型不需要标题）。
        video_scene_block = f"""【当前分镜】
- 时长：{scene.duration or 5} 秒
- 全局画风：{getattr(storyboard, 'style', '') or ''}
- 画幅比例：{getattr(storyboard, 'workflow_ratio', '') or ''}
- 已有首帧 URL：{first_frame_line}"""
        return f"""{target_intro}

【用户要求】
{user_message}

{video_scene_block}
{video_mode_block}
请严格围绕当前分镜创作，保留角色、场景、道具一致性，并结合全局画风、画幅比例与 3D 空间构图指令。{tool_instruction} 提交成功后返回包含 project_ids 的工作总结。"""

    # image 模式：保持原有全部段落与行为不变
    return f"""{target_intro}

【用户要求】
{user_message}

{current_scene_block}
{video_mode_block}
【参考图清单】
{reference_block}

【参考图说明】
{reference_legend or '无'}

【当前分镜空间硬约束】
```json
{spatial_constraints_json}
```

空间约束执行规则：物理锚点、容器槽位和三维位置优先于画面左右描述；机位或景别变化不代表角色发生了位移。只有 visible、partial 实体可以写成当前画面可见内容；offscreen、occluded 实体只能用于连续性推理，禁止写成当前画面可见主体。

【相邻分镜连续性上下文】
```json
{neighbor_contexts_json}
```

相邻分镜仅用于校验人物、服装、场景、道具状态和空间连续性。前一分镜提供上游状态，后一分镜只提供下游校验，禁止提前复制后一分镜才发生的动作或状态。相邻分镜不能覆盖当前镜头的动作、机位、物理位置和可见实体。

【当前分镜 prompt_json】
```json
{prompt_json}
```

请严格围绕当前分镜创作，保留角色、场景、道具一致性，并结合全局画风、画幅比例与 3D 空间构图指令。{tool_instruction} 如果调用 edit_image，edit_image.prompt 末尾必须原样追加【参考图说明】内容，例如“参考图说明：图1是角色：布冯。图2是场景：布冯的房间。”普通视频分镜如果调用 image_to_video，也要在视频提示词末尾追加同样的参考图说明。不要加入未出现在当前画面提示词或视频提示词中的角色/道具参考图。提交成功后返回包含 project_ids 的工作总结。"""


class StoryboardImageAgentRunner:
    """Adapter so TaskManager can run storyboard-image ExpertAgent as a task."""

    agent_id = "storyboard_image_agent"

    def __init__(
        self,
        scene_id: int,
        scene_context: str,
        conversation_history: Optional[List[Dict[str, Any]]] = None,
        generation_target: str = "image",
        video_type: str = SceneVideoType.VIDEO,
        video_preferences: Optional[Dict[str, Any]] = None,
        style: str = "",
        generation_snapshots: Optional[Dict[str, Dict[str, Any]]] = None,
    ):
        self.scene_id = scene_id
        self.scene_context = scene_context
        self.conversation_history = conversation_history or []
        self.generation_target = generation_target if generation_target == "video" else "image"
        self.video_type = str(video_type or SceneVideoType.VIDEO)
        self.video_preferences = dict(video_preferences or {})
        self.style = style or ""
        self.generation_snapshots = dict(generation_snapshots or {})

    @staticmethod
    def _resolve_storyboard_agent_model(default_model: str, model_id: Optional[int]) -> str:
        if not model_id:
            return default_model
        try:
            # 宽容归一：历史会话可能存 "vendor:模型名" 复合串，裸 int() 会
            # ValueError 直接走默认模型；还原失败也优雅回退
            from llm.llm_client_factory import coerce_model_id_or_none
            numeric_model_id = coerce_model_id_or_none(model_id)
            if not numeric_model_id:
                return default_model
            from model.model import ModelModel
            task_model = ModelModel.get_by_id(numeric_model_id)
            if task_model and task_model.model_name:
                return task_model.model_name
        except Exception as e:
            logger.warning(f"Failed to resolve storyboard agent model name for model_id={model_id}: {e}")
        return default_model

    def execute(self, task, session_data: Dict[str, Any]) -> Dict[str, Any]:
        from api.script_writer import file_manager, tool_executor, agents_config, task_manager
        from script_writer_core.agents.expert_agent import ExpertAgent
        from services.storyboard_agent_image_tool import StoryboardAgentImageToolExecutor
        from services.storyboard_agent_video_tool import (
            StoryboardAgentVideoToolExecutor,
            resolve_storyboard_agent_allowed_tools,
        )

        config = dict(agents_config.get("expert_agents", {}).get("storyboard-image") or {})
        allowed_tools = config.get("allowed_tools") or [
            "generate_text_to_image",
            "edit_image",
            "get_text_to_image_model_info",
            "get_user_computing_power",
            "list_video_models",
            "ask_user",
        ]
        allowed_tools = resolve_storyboard_agent_allowed_tools(
            allowed_tools,
            generation_target=self.generation_target,
            video_type=self.video_type,
        )
        persisted_context = getattr(task, 'execution_context_json', None) or {}
        persisted_snapshots = persisted_context.get('generation_snapshots') or {}
        generation_snapshots = dict(persisted_snapshots or self.generation_snapshots)
        active_slot = persisted_context.get('active_generation_slot')
        active_snapshot = generation_snapshots.get(active_slot) if active_slot else None
        if not active_snapshot:
            expected_type = 'video.' if self.generation_target == 'video' else 'image.'
            active_snapshot = next(
                (value for key, value in generation_snapshots.items() if key.startswith(expected_type)),
                None,
            )
        agent_tool_executor = tool_executor
        if self.generation_target == "image":
            snapshot_ratio = (active_snapshot or {}).get('ratio') if active_snapshot else None
            # task.image_urls / execution_context.reference_image_items 在 ai-chat 创建时填入；
            # 工具层强制注入，避免 LLM 调用 edit_image 时漏传多角色参考 URL，并保持图例与 URL 对齐。
            exec_ctx = getattr(task, 'execution_context_json', None) or {}
            if isinstance(exec_ctx, str):
                try:
                    exec_ctx = json.loads(exec_ctx)
                except Exception:
                    exec_ctx = {}
            if not isinstance(exec_ctx, dict):
                exec_ctx = {}
            forced_reference_items = [
                dict(item)
                for item in (exec_ctx.get('reference_image_items') or [])
                if isinstance(item, dict) and str(item.get('url') or '').strip()
            ]
            forced_reference_urls = [
                str(url).strip()
                for url in (getattr(task, 'image_urls', None) or [])
                if str(url or '').strip()
            ]
            if not forced_reference_urls and forced_reference_items:
                forced_reference_urls = [
                    str(item.get('url')).strip()
                    for item in forced_reference_items
                    if str(item.get('url') or '').strip()
                ]
            agent_tool_executor = StoryboardAgentImageToolExecutor(
                tool_executor,
                style=self.style,
                generation_snapshot=active_snapshot,
                workflow_ratio=str(snapshot_ratio or '').strip(),
                forced_reference_urls=forced_reference_urls,
                forced_reference_items=forced_reference_items,
                composition_directive=str(exec_ctx.get('composition_directive') or ''),
            )
        else:
            effective_video_preferences = dict(self.video_preferences)
            if active_snapshot:
                effective_video_preferences.update(active_snapshot)
            agent_tool_executor = StoryboardAgentVideoToolExecutor(
                tool_executor,
                scene_id=self.scene_id,
                video_preferences=effective_video_preferences,
            )
        # 无斜杠形式：DeepSeek 客户端不剥离 'deepseek/' 前缀（_resolve_model_name 为纯字典映射），
        # 工厂按 MODEL_PREFIX_VENDOR_MAP['deepseek'] 前缀路由到 DEEPSEEK 供应商
        model = self._resolve_storyboard_agent_model(
            config.get("model") or "deepseek-v4-flash",
            task.model_id,
        )
        # 视频模式使用独立的 storyboard-video skill（剔除图片专属的 edit_image/空间约束/邻镜等冗余规则），
        # 图片模式继续使用 storyboard-image skill。
        skill_name = "storyboard-video" if self.generation_target == "video" else "storyboard-image"
        expert = ExpertAgent(
            skill_names=[skill_name],
            model=model,
            allowed_tools=allowed_tools,
            context_from_pm=self.scene_context,
            file_manager=file_manager,
            user_id=str(task.user_id),
            world_id=str(task.world_id),
            auth_token=task.auth_token,
            tool_executor=agent_tool_executor,
            vendor_id=task.vendor_id,
            model_id=task.model_id,
            enable_thinking=task.enable_thinking,
            thinking_effort=task.thinking_effort,
            task_manager=task_manager,
            task_id=task.task_id,
            max_iterations=int(config.get("max_iterations") or 20),
            language=task.language or "zh-CN",
        )

        result = expert.execute_task({
            "session_id": task.task_id,
            "pm_session_id": task.session_id,
            "pm_task_id": task.task_id,
            "description": task.user_message,
            "pm_context": self.scene_context,
            "conversation_history": self.conversation_history,
            "image_urls": task.image_urls or [],
            "video_urls": task.video_urls or [],
            "audio_urls": task.audio_urls or [],
        })

        project_ids = result.get("project_ids") or []
        if project_ids:
            is_video = self.generation_target == "video"
            already_bound = (
                agent_tool_executor.are_projects_already_bound(project_ids)
                if hasattr(agent_tool_executor, 'are_projects_already_bound')
                else False
            )
            task_manager.push_message(task.task_id, "video_task_submitted" if is_video else "image_task_submitted", {
                "scene_id": self.scene_id,
                "project_ids": project_ids,
                "asset_type": "video" if is_video else "first_frame",
                "already_bound": already_bound,
                # 生成工具累计消耗的算力（expert 聚合），前端写入左下角算力提示行
                "computing_power": result.get("computing_power") or 0,
                "message": f"已提交 {len(project_ids)} 个分镜{'视频' if is_video else '图片'}生成任务",
            })

        content = result.get("result") or result.get("error") or "分镜图片智能体任务已结束"
        task_manager.push_message(task.task_id, "message", {
            "role": "assistant",
            "content": content,
        })
        try:
            _record_storyboard_agent_message(
                self.scene_id,
                "assistant",
                content,
                task_id=task.task_id,
                source="storyboard_agent_result",
            )
        except Exception as e:
            logger.warning(f"Failed to record storyboard agent assistant message: {e}")
        return result


async def _deduct_computing_power(request: Request, computing_power: int, transaction_id: str):
    """
    预扣算力。无 Authorization header（开源/测试）视为跳过（返回成功）。
    返回 (success, message)。
    """
    token = request.headers.get('Authorization')
    if not token or not computing_power:
        return True, None
    if not token.startswith('Bearer '):
        token = f'Bearer {token}'
    try:
        success, message, _ = await async_make_perseids_request(
            endpoint='user/calculate_computing_power',
            method='POST',
            headers={'Authorization': token},
            data={
                'computing_power': computing_power,
                'behavior': 'deduct',
                'transaction_id': transaction_id,
            },
        )
        return bool(success), message
    except Exception as e:
        logger.error(f"deduct computing power failed: {e}")
        return False, str(e)


async def _resolve_digital_human_audio(scene_id: int, character_id: Optional[int]):
    """
    为数字人取配音音频：优先指定角色，否则取该分镜第一个有选中配音的对话。
    返回 (character_id, audio_path)。audio_path 来自对话选中配音（dialogue_audio.audio_url，
    即用 character.default_voice 作参考生成的 TTS 结果）。
    """
    dialogues = await asyncio.to_thread(StoryboardDialogueModel.list_by_scene, scene_id)
    target = None
    if character_id:
        target = next((d for d in dialogues if d.get('character_id') == character_id and d.get('audio_url')), None)
    if not target:
        target = next((d for d in dialogues if d.get('audio_url')), None)
    if not target:
        return character_id, None
    return target.get('character_id'), target.get('audio_url')


# ==================== 故事板 CRUD ====================

@router.get('/create-defaults')
@require_permission("storyboard:create")
async def get_storyboard_create_defaults(
    request: Request,
    world_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """
    新建故事板前探测默认画幅比例。

    - needs_ratio_confirm=true：世界内尚无故事板，Web 应弹窗确认 16:9/9:16
    - needs_ratio_confirm=false：可继承已有集（优先第 1 集）的 workflow_ratio
    """
    user_id = get_user_id_from_header(user_id)
    if not world_id:
        return JSONResponse(status_code=400, content={'error': 'world_id is required'})

    ensure_world_access(world_id, user_id, Action.VIEW)

    inherited = await asyncio.to_thread(
        StoryboardModel.resolve_inherited_workflow_ratio,
        user_id,
        world_id,
    )
    if not inherited:
        return JSONResponse({
            'success': True,
            'needs_ratio_confirm': True,
            'workflow_ratio': None,
            'source_episode_number': None,
            'storyboard_count': 0,
        })

    ratio = normalize_storyboard_workflow_ratio(inherited.get('workflow_ratio'))
    # 有故事板但 ratio 全空：仍视为可继续创建（后端 create 会兜底 16:9），无需再弹窗
    return JSONResponse({
        'success': True,
        'needs_ratio_confirm': False,
        'workflow_ratio': ratio or DEFAULT_STORYBOARD_WORKFLOW_RATIO,
        'source_episode_number': inherited.get('source_episode_number'),
        'storyboard_count': int(inherited.get('storyboard_count') or 0),
    })


@router.post('/create')
@require_permission("storyboard:create")
async def create_storyboard(
    request: Request,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """
    幂等创建故事板（get-or-create）。

    Body:
        world_id: int          必填
        episode_number: int    默认 1
        script_id: int         可选，关联剧本
        workflow_id: int       可选，关联工作流
        title: str             可选；为空时继承关联剧本 script.title，再兜底「第N集故事板」
        workflow_ratio: str    可选；Web 首建应传 16:9/9:16；未传时继承同世界已有集（优先第1集）
    """
    user_id = get_user_id_from_header(user_id)
    data = await request.json()

    world_id = data.get('world_id')
    if not world_id:
        return JSONResponse(status_code=400, content={'error': 'world_id is required'})

    episode_number = data.get('episode_number', 1)
    script_id = await asyncio.to_thread(
        resolve_storyboard_script_id,
        data.get('script_id'),
        world_id,
        episode_number,
    )

    # 校验世界存在且有权访问
    ensure_world_access(world_id, user_id, Action.VIEW)

    # Get-or-Create: 按 user_id + world_id + episode_number 查询
    existing = await asyncio.to_thread(
        StoryboardModel.get_by_user_world_episode,
        user_id, world_id, episode_number
    )
    if existing:
        scenes = await asyncio.to_thread(
            StoryboardSceneModel.list_by_storyboard, existing.id
        )
        await _attach_dialogues(scenes)
        return JSONResponse({
            'success': True,
            'storyboard': existing.to_dict(),
            'scenes': scenes,
            'created': False,
        })

    # 画幅比例：显式传入 > 同世界继承（优先第1集）> 16:9
    workflow_ratio = await asyncio.to_thread(
        resolve_storyboard_create_ratio,
        user_id,
        world_id,
        data,
    )

    # 画风继承：从 World 获取
    world = await asyncio.to_thread(WorldModel.get_by_id, world_id)
    defaults = build_storyboard_defaults(world, data, workflow_ratio=workflow_ratio)

    # 标题：显式 title > 剧本 title > 第N集故事板（写入 storyboard.title）
    title = await asyncio.to_thread(
        resolve_storyboard_create_title,
        data.get('title'),
        script_id,
        episode_number,
    )

    # 不存在 → 事务创建（同步函数，asyncio.to_thread 会把同步函数放进线程执行）
    def _create():
        return StoryboardModel.create_with_scenes(
            user_id=user_id,
            world_id=world_id,
            episode_number=episode_number,
            scenes=[],
            workflow_id=data.get('workflow_id'),
            script_id=script_id,
            title=title,
            style=defaults['style'],
            style_reference_image=defaults['style_reference_image'],
            workflow_ratio=defaults['workflow_ratio'],
            version=data.get('version', 1),
        )

    try:
        sb_id = await asyncio.to_thread(_create)
    except Exception as e:
        # 唯一键冲突 → 并发创建，返回已有
        if 'Duplicate' in str(e) or '1062' in str(e):
            existing = await asyncio.to_thread(
                StoryboardModel.get_by_user_world_episode,
                user_id, world_id, episode_number
            )
            if existing:
                scenes = await asyncio.to_thread(
                    StoryboardSceneModel.list_by_storyboard, existing.id
                )
                return JSONResponse({
                    'success': True,
                    'storyboard': existing.to_dict(),
                    'scenes': scenes,
                    'created': False,
                })
        logger.error(f"Failed to create storyboard: {e}")
        return JSONResponse(status_code=500, content={'error': f'创建失败: {str(e)}'})

    sb = await asyncio.to_thread(StoryboardModel.get_by_id, sb_id)
    scenes = await asyncio.to_thread(StoryboardSceneModel.list_by_storyboard, sb_id)
    await _attach_dialogues(scenes)
    return JSONResponse({
        'success': True,
        'storyboard': sb.to_dict(),
        'scenes': scenes,
        'created': True,
    })


@router.get('/list')
@require_permission("storyboard:list")
async def list_storyboards(
    request: Request,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
    page: int = 1,
    page_size: int = 20,
    keyword: Optional[str] = None,
    order_by: str = 'update_at',
    order_direction: str = 'DESC',
):
    """获取用户故事板列表（空间隔离：商业版按 user_id 过滤）"""
    user_id = get_user_id_from_header(user_id)
    result = await asyncio.to_thread(
        StoryboardModel.list_by_user,
        user_id, page, page_size, order_by, order_direction, keyword,
    )
    return JSONResponse({'success': True, **result})


@router.get('/folders')
@require_permission("storyboard:list")
async def list_storyboard_folders(
    request: Request,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
    world_id: Optional[int] = None,
    scope: Optional[str] = None,
    owner: Optional[str] = None,
):
    """故事板文件夹。

    不传 scope：沿用原列表。独立空间的故事板只含当前用户，剧本仍按世界聚合。
    scope=mine 只看自己的剧本和故事板（共享空间也同样只看自己）。
    scope=all 查看全部，仅管理员。
    scope=user 查看指定用户，owner 为昵称或账号（手机号/邮箱），仅管理员。
    """
    user_id = get_user_id_from_header(user_id)
    requested = (scope or '').strip().lower()
    if requested not in ('mine', 'all', 'user'):
        requested = ''
    if requested in ('all', 'user'):
        admin = await asyncio.to_thread(is_admin_user, user_id)
        if not admin:
            requested = ''

    owner_ids = None
    include_all = False
    if requested == 'user':
        query = (owner or '').strip()
        if not query:
            return JSONResponse({
                'success': True,
                'total': 0,
                'folders': [],
                'scope': 'user',
                'message': '请输入昵称或账号',
            })
        owner_ids = await asyncio.to_thread(UsersModel.find_ids_by_nickname_or_account, query)
        if not owner_ids:
            return JSONResponse({
                'success': True,
                'total': 0,
                'folders': [],
                'scope': 'user',
                'message': '未找到该用户',
            })
    elif requested == 'all':
        include_all = True
    elif requested == 'mine':
        owner_ids = [user_id]
    elif world_id is not None:
        await asyncio.to_thread(ensure_world_access, world_id, user_id, Action.VIEW)

    folders = await asyncio.to_thread(
        collect_storyboard_folder_data,
        user_id,
        world_id,
        include_all,
        owner_ids,
    )
    names = await asyncio.to_thread(
        UsersModel.get_display_names,
        [item.get('owner_user_id') for item in folders],
    )
    apply_folder_owner_nicknames(folders, names)
    return JSONResponse({
        'success': True,
        'total': len(folders),
        'folders': folders,
        'scope': requested or 'mine',
    })


def _computing_power_range(cp):
    """按时长计费的 dict 算力返回 [min, max]；固定计费（int）或空返回 None。

    供前端模型 option 内联展示「8-18算力」范围使用，避免把 dict 计费模型的最小档位值
    （如 Wan2.2 的 8）误显示为固定值。
    """
    if isinstance(cp, dict) and cp:
        try:
            vals = sorted(int(v) for v in cp.values())
            return [vals[0], vals[-1]]
        except (TypeError, ValueError):
            return None
    return None


def _resolve_effective_power_config(task_config, impl_info=None):
    """返回最终生效的原始算力配置（任务层优先，空则实现方层 default_computing_power）。

    UnifiedTaskConfig.get_computing_power() 不传 duration 时对 dict 计费只返回首项，
    且当 task.computing_power=0 时需要从实现方层取值。这里统一解析出原始 int/dict，
    供 _list 计算 computing_power / mode / range 三个展示字段使用。

    Returns:
        int / dict / None：最终生效的算力配置；无配置返回 None。
    """
    cp = task_config.computing_power
    if cp:
        return cp
    if impl_info and impl_info.get('computing_power'):
        return impl_info.get('computing_power')
    impl_name = getattr(task_config, 'implementation', None)
    if not impl_name:
        return None
    impl = UnifiedConfigRegistry.get_implementation(impl_name) if hasattr(UnifiedConfigRegistry, 'get_implementation') else None
    if impl is None:
        impl = UnifiedConfigRegistry.get_all_implementations().get(impl_name) if hasattr(UnifiedConfigRegistry, 'get_all_implementations') else None
    return getattr(impl, 'default_computing_power', None) if impl else None


def _video_resolution_options_from_task(task_config, impl_info=None) -> tuple:
    """从任务实现方配置提取视频分辨率选项。返回 (options, default_value)。"""
    try:
        impls = (
            [impl_info] if impl_info
            else (task_config._get_implementations_info() if hasattr(task_config, '_get_implementations_info') else [])
        )
    except Exception:
        impls = []
    if not impls:
        # 回退：直接读默认实现方
        impl_name = getattr(task_config, 'implementation', None)
        if impl_name:
            impl_cfg = UnifiedConfigRegistry.get_implementation(impl_name) if hasattr(UnifiedConfigRegistry, 'get_implementation') else None
            if impl_cfg is None:
                impl_cfg = UnifiedConfigRegistry.get_all_implementations().get(impl_name) if hasattr(UnifiedConfigRegistry, 'get_all_implementations') else None
            if impl_cfg:
                raw = list(getattr(impl_cfg, 'supported_video_resolutions', None) or [])
                default = getattr(impl_cfg, 'default_video_resolution', '') or ''
                opts = [
                    {'value': str(x.get('value') or x.get('label') or ''), 'label': str(x.get('label') or x.get('value') or '')}
                    for x in raw if isinstance(x, dict) and (x.get('value') or x.get('label'))
                ]
                opts = [o for o in opts if o['value']]
                if not default and opts:
                    default = opts[0]['value']
                return opts, default or None
        return [], None

    first = impls[0] if isinstance(impls, list) and impls else {}
    raw = list(first.get('supported_video_resolutions') or [])
    default = first.get('default_video_resolution') or ''
    opts = []
    for x in raw:
        if not isinstance(x, dict):
            continue
        val = str(x.get('value') or x.get('label') or '').strip()
        if not val:
            continue
        opts.append({'value': val, 'label': str(x.get('label') or val)})
    if not default and opts:
        default = opts[0]['value']
    return opts, (default or None)


def _resolve_storyboard_video_duration_seconds(
    scene_duration,
    supported_durations,
    duration_mode,
    explicit_duration=None,
) -> int:
    """
    解析视频生成时长（整数秒）。
    duration_mode='auto'：选 >= scene_duration 的最小支持时长；若无则取最大支持时长。
    手动模式：使用 explicit_duration / duration_mode 数字，并校正到支持列表。
    """
    options = sorted({
        int(d) for d in (supported_durations or [])
        if d is not None and str(d).strip() != '' and int(float(d)) > 0
    })
    if not options:
        # 无模型时长表时，ceil 分镜时长兜底
        try:
            target = float(scene_duration or 5)
        except (TypeError, ValueError):
            target = 5.0
        return max(1, int(math.ceil(target)))

    mode = duration_mode
    if mode is None or mode == '':
        mode = 'auto'
    if isinstance(mode, (int, float)) and not isinstance(mode, bool):
        mode = int(mode)

    if mode == 'auto' or str(mode).lower() == 'auto':
        try:
            target = float(scene_duration or 0)
        except (TypeError, ValueError):
            target = 0.0
        if target <= 0:
            return options[0]
        ge = [d for d in options if d >= target]
        return min(ge) if ge else max(options)

    # 手动秒数
    try:
        wanted = int(explicit_duration if explicit_duration is not None else mode)
    except (TypeError, ValueError):
        wanted = options[0]
    if wanted in options:
        return wanted
    # 校正：优先 >= wanted 的最小项，否则最大项
    ge = [d for d in options if d >= wanted]
    return min(ge) if ge else max(options)


async def _get_effective_video_duration_options(task_config, user_id) -> list:
    """读取当前用户实际生效实现方的时长档位（DB/配置读取放线程池）。"""
    if not task_config:
        return []
    preferred_name = None
    try:
        numeric_user_id = int(user_id) if user_id is not None else None
    except (TypeError, ValueError):
        numeric_user_id = None
    if numeric_user_id is not None:
        try:
            preferred_name = await asyncio.to_thread(
                UsersModel.get_implementation_preference,
                numeric_user_id,
                task_config.key,
            )
        except Exception:
            logger.warning(
                "storyboard: 读取实现方偏好失败，时长回退首个可用实现方 task=%s",
                getattr(task_config, 'key', None),
                exc_info=True,
            )
    try:
        implementations = await asyncio.to_thread(task_config._get_implementations_info)
    except Exception:
        logger.warning(
            "storyboard: 读取实现方时长配置失败，回退任务基线 task=%s",
            getattr(task_config, 'key', None),
            exc_info=True,
        )
        implementations = []
    effective = UnifiedConfigRegistry.select_effective_implementation_info(
        implementations, preferred_name,
    )
    durations = (effective or {}).get('supported_durations') or []
    return list(durations or getattr(task_config, 'supported_durations', None) or [])


def _merge_scene_video_config_json(existing, snapshot: dict) -> dict:
    base = existing if isinstance(existing, dict) else {}
    if isinstance(existing, str):
        try:
            base = json.loads(existing) or {}
        except Exception:
            base = {}
    if not isinstance(base, dict):
        base = {}
    merged = dict(base)
    merged.update(snapshot or {})
    return merged


@router.get('/models')
@require_permission("storyboard:view")
async def get_storyboard_models(
    request: Request,
):
    """
    返回图片/视频/数字人模型列表（按 TaskCategory 分类）。
    旧字段（image_models/video_models）保留向前兼容。
    新增 text_to_image_models / image_edit_models / text_to_video_models / image_to_video_models
    供未来 UI 按文生/图生动态显示使用（第一版前端保守仅使用已支持分类）。
    生成接口接收 task_type（= 此处的 task_id）覆盖默认模型。
    """
    # 手动从 header 获取，避免 FastAPI Header 解析失败导致 422
    # 模型列表本身是配置数据，不严格依赖 user_id
    # 模型列表不依赖具体用户（配置数据），但仍尝试提取以满足可能的权限中间件
    raw_user_id = request.headers.get("x-user-id") or request.headers.get("X-User-Id")
    if raw_user_id:
        try:
            get_user_id_from_header(raw_user_id)  # 只做校验，不赋值
        except Exception:
            pass

    model_user_id = None
    try:
        model_user_id = get_auth_user_id(request)
    except Exception:
        model_user_id = None
    if model_user_id is None and raw_user_id:
        try:
            model_user_id = get_user_id_from_header(raw_user_id)
        except Exception:
            model_user_id = None
    user_preferences = {}
    if model_user_id is not None:
        try:
            user_preferences = await asyncio.to_thread(
                UsersModel.get_all_preferences, int(model_user_id),
            )
        except Exception:
            logger.warning("storyboard models: 读取用户实现方偏好失败，按默认实现方下发", exc_info=True)

    from task.visual_drivers import VideoDriverFactory
    driver_status: Dict[str, Any] = {}
    try:
        driver_status = await asyncio.to_thread(VideoDriverFactory.get_driver_availability) or {}
    except Exception:
        logger.exception("storyboard models: 读取驱动可用性失败，列表不过滤")

    def _list(category):
        configs = UnifiedConfigRegistry.get_by_category(category)
        # 与管理端/工作流一致：按 sort_order 升序，保证默认取「列表第一项」时语义稳定
        configs = sorted(
            configs,
            key=lambda c: (
                float(getattr(c, 'sort_order', 999999) or 999999),
                int(getattr(c, 'id', 0) or 0),
            ),
        )
        items = []
        for c in configs:
            if not c.enabled or c.hidden:
                continue
            if not VideoDriverFactory.is_task_available(c.id, driver_status):
                continue
            # 视频模型的时长/分辨率/算力都跟随当前用户的生效实现方；
            # 不能直接使用任务基线，否则 AutoDL 的 11-15s 等扩展档会丢失。
            impl_info = None
            if category in (
                TaskCategory.IMAGE_TO_VIDEO,
                TaskCategory.TEXT_TO_VIDEO,
                TaskCategory.DIGITAL_HUMAN,
            ):
                try:
                    implementations = c._get_implementations_info()
                except Exception:
                    implementations = []
                impl_info = UnifiedConfigRegistry.select_effective_implementation_info(
                    implementations, user_preferences.get(c.key),
                )
            # 算力展示元信息（前端 option 内联用）：统一解析最终生效配置，
            # 覆盖「算力定义在实现方层」的模型（如 LTX2.3/可灵/Seedance 1.5 Pro）
            eff_cp = _resolve_effective_power_config(c, impl_info)
            supported_durations = list(
                (impl_info or {}).get('supported_durations')
                or c.supported_durations
                or []
            )
            item = {
                'task_id': c.id,
                'key': c.key,
                'short_key': getattr(c, 'short_key', None) or '',
                'name': c.name,
                'computing_power': (list(eff_cp.values())[0] if isinstance(eff_cp, dict) and eff_cp else (eff_cp or 0)),
                'computing_power_mode': 'by_duration' if isinstance(eff_cp, dict) else 'fixed',
                'computing_power_range': _computing_power_range(eff_cp),
                # 按时长的完整档位表（{时长秒: 算力}，fixed 时为 None）：
                # 前端提交前预估消耗用，取值口径与 get_computing_power(duration=...) 一致
                'computing_power_map': (eff_cp if isinstance(eff_cp, dict) else None),
                'supported_durations': supported_durations,
                'default_duration': c.default_duration,
                'effective_implementation': (impl_info or {}).get('name'),
                'supported_ratios': c.supported_ratios or [],
            }
            # 图生视频 / 文生视频 / 数字人：分辨率能力（数字人映射为 max_edge）
            if category in (
                TaskCategory.IMAGE_TO_VIDEO,
                TaskCategory.TEXT_TO_VIDEO,
                TaskCategory.DIGITAL_HUMAN,
            ):
                res_opts, default_res = _video_resolution_options_from_task(c, impl_info)
                item['supported_video_resolutions'] = res_opts
                item['default_video_resolution'] = default_res
            if category == TaskCategory.IMAGE_TO_VIDEO:
                modes = list(getattr(c, 'supported_image_modes', None) or ['first_last_frame'])
                item['supported_image_modes'] = [str(m) for m in modes]
                item['supports_last_frame'] = bool(getattr(c, 'supports_last_frame', True))
                item['max_multi_ref_images'] = int(getattr(c, 'max_multi_ref_images', None) or 5)
                item['supports_ref_audio_video'] = bool(
                    getattr(c, 'supports_ref_audio_video', False)
                )
                # Seedance 2.0 系列：前端据此显隐「是否处理人脸」
                item['needs_face_mask'] = bool(
                    getattr(c, 'key', None) in SEEDANCE_FACE_MASK_DRIVER_KEYS
                )
            items.append(item)
        return items

    from config.model_catalog import (
        ModelScene,
        annotate_task_models,
        build_tracks_payload,
        scene_catalog_map,
    )

    text_to_image = annotate_task_models(
        await asyncio.to_thread(_list, TaskCategory.TEXT_TO_IMAGE), ModelScene.IMAGE_TEXT_TO_IMAGE,
    )
    image_edit = annotate_task_models(
        await asyncio.to_thread(_list, TaskCategory.IMAGE_EDIT), ModelScene.IMAGE_IMAGE_EDIT,
    )
    text_to_video = annotate_task_models(
        await asyncio.to_thread(_list, TaskCategory.TEXT_TO_VIDEO), ModelScene.VIDEO_TEXT_TO_VIDEO,
    )
    image_to_video = annotate_task_models(
        await asyncio.to_thread(_list, TaskCategory.IMAGE_TO_VIDEO), ModelScene.VIDEO_IMAGE_TO_VIDEO,
    )
    digital_human = annotate_task_models(
        await asyncio.to_thread(_list, TaskCategory.DIGITAL_HUMAN), ModelScene.VIDEO_DIGITAL_HUMAN,
    )

    return JSONResponse({
        'success': True,
        # 旧字段保留向前兼容（当前 storyboard 前端主要使用）
        'image_models': text_to_image,
        'video_models': image_to_video,
        'digital_human_models': digital_human,
        # 新增分类字段（为未来 UI 动态文生/图生支持做准备，第一版前端暂不使用切换）
        'text_to_image_models': text_to_image,
        'image_edit_models': image_edit,
        'text_to_video_models': text_to_video,
        'image_to_video_models': image_to_video,
        'catalog': {
            ModelScene.IMAGE_TEXT_TO_IMAGE: build_tracks_payload(
                ModelScene.IMAGE_TEXT_TO_IMAGE, text_to_image, kind="task"
            ),
            ModelScene.IMAGE_IMAGE_EDIT: build_tracks_payload(
                ModelScene.IMAGE_IMAGE_EDIT, image_edit, kind="task"
            ),
            ModelScene.VIDEO_TEXT_TO_VIDEO: build_tracks_payload(
                ModelScene.VIDEO_TEXT_TO_VIDEO, text_to_video, kind="task"
            ),
            ModelScene.VIDEO_IMAGE_TO_VIDEO: build_tracks_payload(
                ModelScene.VIDEO_IMAGE_TO_VIDEO, image_to_video, kind="task"
            ),
            ModelScene.VIDEO_REFERENCE_TO_VIDEO: build_tracks_payload(
                ModelScene.VIDEO_REFERENCE_TO_VIDEO, image_to_video, kind="task"
            ),
            ModelScene.VIDEO_DIGITAL_HUMAN: build_tracks_payload(
                ModelScene.VIDEO_DIGITAL_HUMAN, digital_human, kind="task"
            ),
            'scenes': scene_catalog_map(),
        },
    })


@router.get('/media-preferences')
@require_permission("storyboard:view")
async def get_storyboard_media_preferences(
    request: Request,
    storyboard_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    user_id = get_user_id_from_header(user_id)
    storyboard = await asyncio.to_thread(StoryboardModel.get_by_id, int(storyboard_id))
    if not storyboard:
        return JSONResponse(status_code=404, content={'error': '故事板不存在'})
    ensure_resource_access(storyboard, user_id, Action.VIEW, "故事板")
    try:
        profiles = await asyncio.to_thread(_storyboard_media_preferences_sync, storyboard)
        return JSONResponse({'success': True, 'profiles': profiles})
    except MediaGenerationPreferenceError as exc:
        return JSONResponse(status_code=400, content={'success': False, 'error': exc.to_dict()})


@router.put('/media-preferences')
@require_permission("storyboard:update")
async def update_storyboard_media_preference(
    request: Request,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    user_id = get_user_id_from_header(user_id)
    data = await request.json()
    storyboard_id = data.get('storyboard_id')
    if storyboard_id in (None, ""):
        return JSONResponse(status_code=400, content={'success': False, 'error': 'storyboard_id 不能为空'})
    storyboard = await asyncio.to_thread(StoryboardModel.get_by_id, int(storyboard_id))
    if not storyboard:
        return JSONResponse(status_code=404, content={'success': False, 'error': '故事板不存在'})
    ensure_resource_access(storyboard, user_id, Action.EDIT, "故事板")
    media_type = data.get('media_type')
    mode = data.get('mode')
    profile = data.get('profile')

    def _save():
        saved = MediaGenerationPreferenceService.save_profile(
            user_id,
            storyboard.world_id,
            MediaGenerationSurface.STORYBOARD_UI,
            media_type,
            mode,
            profile,
        )
        field = MediaGenerationPreferenceService.storyboard_config_field(media_type, mode)
        StoryboardModel.patch_config_json(int(storyboard.id), {field: saved['task_id']})
        return saved

    try:
        saved = await asyncio.to_thread(_save)
        return JSONResponse({'success': True, 'profile': saved})
    except (MediaGenerationPreferenceError, ValueError) as exc:
        error = exc.to_dict() if isinstance(exc, MediaGenerationPreferenceError) else str(exc)
        return JSONResponse(status_code=400, content={'success': False, 'error': error})


def _cli_media_preferences_sync(user_id: int, world_id: int) -> Dict[str, Dict[str, Any]]:
    """读取 storyboard_cli 五槽位偏好（不读写 UI/项目配置）。"""
    profiles: Dict[str, Dict[str, Any]] = {}
    for media_type, modes in (
        (MediaGenerationType.IMAGE, MediaGenerationMode.IMAGE_MODES),
        (MediaGenerationType.VIDEO, MediaGenerationMode.VIDEO_MODES),
    ):
        for mode in modes:
            profile = MediaGenerationPreferenceService.get_profile(
                user_id,
                world_id,
                MediaGenerationSurface.STORYBOARD_CLI,
                media_type,
                mode,
            )
            profiles[MediaGenerationPreferenceService.slot_key(media_type, mode)] = profile
    return profiles


@router.get('/cli/media-preferences')
@require_permission("storyboard:view")
async def get_cli_media_preferences(
    request: Request,
    world_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """Web 配置 Storyboard CLI 独立媒体模型偏好（surface 固定为 storyboard_cli）。"""
    resolved_user_id = get_user_id_from_header(user_id)
    await asyncio.to_thread(ensure_world_access, int(world_id), resolved_user_id, Action.VIEW)
    try:
        profiles = await asyncio.to_thread(
            _cli_media_preferences_sync, int(resolved_user_id), int(world_id)
        )
        return JSONResponse({
            'success': True,
            'surface': MediaGenerationSurface.STORYBOARD_CLI,
            'world_id': int(world_id),
            'profiles': profiles,
        })
    except MediaGenerationPreferenceError as exc:
        return JSONResponse(status_code=400, content={'success': False, 'error': exc.to_dict()})
    except ValueError as exc:
        return JSONResponse(status_code=400, content={'success': False, 'error': str(exc)})


@router.put('/cli/media-preferences')
@require_permission("storyboard:update")
async def update_cli_media_preference(
    request: Request,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """更新单个 storyboard_cli 槽位；一次 PUT 只写一个 mode。"""
    resolved_user_id = get_user_id_from_header(user_id)
    data = await request.json()
    world_id = data.get('world_id')
    if world_id in (None, ""):
        return JSONResponse(status_code=400, content={'success': False, 'error': 'world_id 不能为空'})
    await asyncio.to_thread(ensure_world_access, int(world_id), resolved_user_id, Action.EDIT)
    media_type = data.get('media_type')
    mode = data.get('mode')
    profile = data.get('profile')
    if not isinstance(profile, dict):
        profile = {'task_id': data.get('task_id')} if data.get('task_id') not in (None, "") else {}

    def _save():
        return MediaGenerationPreferenceService.save_profile(
            resolved_user_id,
            int(world_id),
            MediaGenerationSurface.STORYBOARD_CLI,
            media_type,
            mode,
            profile,
        )

    try:
        saved = await asyncio.to_thread(_save)
        return JSONResponse({
            'success': True,
            'surface': MediaGenerationSurface.STORYBOARD_CLI,
            'world_id': int(world_id),
            'slot': MediaGenerationPreferenceService.slot_key(media_type, mode),
            'profile': saved,
        })
    except (MediaGenerationPreferenceError, ValueError) as exc:
        error = exc.to_dict() if isinstance(exc, MediaGenerationPreferenceError) else str(exc)
        return JSONResponse(status_code=400, content={'success': False, 'error': error})


@router.get('/agent/schema')
async def get_storyboard_agent_schema(
    auth_token: Optional[str] = Header(None, alias="Authorization"),
):
    user_id, err = await _resolve_auth_user_id(auth_token)
    if err:
        return err
    result = await asyncio.to_thread(StoryboardAgentCommandService().schema)
    result['user_id'] = user_id
    return JSONResponse(result)

@router.post('/agent/commands/{command}')
async def execute_storyboard_agent_command(
    request: Request,
    command: str,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
):
    user_id, err = await _resolve_auth_user_id(auth_token)
    if err:
        return err

    data, body_err = await _read_json_object_body(request)
    if body_err:
        return body_err

    params = dict(data)
    params['user_id'] = user_id
    params['auth_token'] = _auth_header_token(auth_token)

    try:
        result = await asyncio.to_thread(
            StoryboardAgentCommandService().execute,
            command,
            params,
        )
    except StoryboardCliError as exc:
        return JSONResponse(status_code=400, content=exc.to_dict())

    return JSONResponse(result)


@router.post('/{storyboard_id:int}/auto-generate-missing-images')
async def auto_generate_missing_storyboard_images(
    request: Request,
    storyboard_id: int,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
):
    user_id, err = await _resolve_auth_user_id(auth_token)
    if err:
        return err

    data, body_err = await _read_json_object_body(request)
    if body_err:
        return body_err

    params = dict(data)
    params['storyboard_id'] = storyboard_id
    params['user_id'] = user_id
    params['auth_token'] = _auth_header_token(auth_token)

    try:
        result = await asyncio.to_thread(
            StoryboardAgentCommandService().execute,
            'auto-generate-missing-images',
            params,
        )
    except StoryboardCliError as exc:
        status_code = {
            "enterprise_only": 403,
            "active_batch_exists": 409,
            "quality_parent_reference_missing": 409,
            "location_reference_generation_failed": 409,
            "waiting_location_references": 202,
            "selection_stale": 409,
        }.get(exc.error_code, 400)
        return JSONResponse(status_code=status_code, content=exc.to_dict())

    return JSONResponse(result)


@router.post('/{storyboard_id:int}/auto-generate-missing-videos')
async def auto_generate_missing_storyboard_videos(
    request: Request,
    storyboard_id: int,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
):
    """批量生成缺失分镜视频（需已有首帧；复用 image-batches 编排与轮询）。"""
    user_id, err = await _resolve_auth_user_id(auth_token)
    if err:
        return err

    data, body_err = await _read_json_object_body(request)
    if body_err:
        return body_err

    params = dict(data)
    params['storyboard_id'] = storyboard_id
    params['user_id'] = user_id
    params['auth_token'] = _auth_header_token(auth_token)

    try:
        result = await asyncio.to_thread(
            StoryboardAgentCommandService().execute,
            'auto-generate-missing-videos',
            params,
        )
    except StoryboardCliError as exc:
        status_code = {
            "enterprise_only": 403,
            "active_batch_exists": 409,
            "selection_stale": 409,
        }.get(exc.error_code, 400)
        return JSONResponse(status_code=status_code, content=exc.to_dict())

    return JSONResponse(result)


@router.post('/{storyboard_id:int}/estimate-missing-videos-power')
async def estimate_missing_storyboard_videos_power(
    request: Request,
    storyboard_id: int,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
):
    """试算批量生成缺失分镜视频的预计算力扣减（只算价，不建批次、不扣费）。"""
    user_id, err = await _resolve_auth_user_id(auth_token)
    if err:
        return err

    data, body_err = await _read_json_object_body(request)
    if body_err:
        return body_err

    params = dict(data)
    params['storyboard_id'] = storyboard_id
    params['user_id'] = user_id

    try:
        result = await asyncio.to_thread(
            StoryboardAgentCommandService().execute,
            'estimate-missing-videos-power',
            params,
        )
    except StoryboardCliError as exc:
        status_code = {
            "enterprise_only": 403,
        }.get(exc.error_code, 400)
        return JSONResponse(status_code=status_code, content=exc.to_dict())

    return JSONResponse(result)


@router.post('/{storyboard_id:int}/batch-generate-missing-voiceovers')
@require_permission("storyboard:generate")
async def batch_generate_missing_storyboard_voiceovers(
    request: Request,
    storyboard_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """Queue missing dialogue voiceovers for selected overview scenes."""
    user_id = get_user_id_from_header(user_id)
    storyboard = await asyncio.to_thread(StoryboardModel.get_by_id, storyboard_id)
    if not storyboard:
        return JSONResponse(status_code=404, content={'success': False, 'error': '故事板不存在'})
    ensure_resource_access(storyboard, user_id, Action.EDIT, "故事板")

    data, body_err = await _read_json_object_body(request)
    if body_err:
        return body_err
    scene_ids = data.get('scene_ids')
    if not isinstance(scene_ids, list):
        return JSONResponse(
            status_code=400,
            content={'success': False, 'error_code': 'invalid_scene_ids', 'error': 'scene_ids must be an array'},
        )
    try:
        result = await asyncio.to_thread(
            StoryboardVoiceoverBootstrapService().ensure_for_scenes,
            storyboard_id,
            scene_ids,
            user_id,
        )
    except ValueError as exc:
        message = str(exc)
        error_code = 'selection_stale' if 'do not belong' in message else 'invalid_scene_ids'
        return JSONResponse(
            status_code=409 if error_code == 'selection_stale' else 400,
            content={'success': False, 'error_code': error_code, 'error': message},
        )
    return JSONResponse(result)


@router.get('/{storyboard_id:int}/task-status')
async def get_storyboard_task_status(
    storyboard_id: int,
    asset_type: Optional[str] = StoryboardAutoGenerateConstants.DEFAULT_ASSET_TYPE,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
):
    user_id, err = await _resolve_auth_user_id(auth_token)
    if err:
        return err

    try:
        result = await asyncio.to_thread(
            StoryboardAgentCommandService().execute,
            'storyboard-task-status',
            {
                'storyboard_id': storyboard_id,
                'user_id': user_id,
                'asset_type': asset_type,
            },
        )
    except StoryboardCliError as exc:
        return JSONResponse(status_code=400, content=exc.to_dict())

    return JSONResponse(result)


@router.get('/image-batches/{batch_id:int}/status')
async def get_storyboard_image_batch_status(
    batch_id: int,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
):
    user_id, err = await _resolve_auth_user_id(auth_token)
    if err:
        return err

    try:
        result = await asyncio.to_thread(
            StoryboardAgentCommandService().execute,
            'storyboard-image-batch-status',
            {
                'batch_id': batch_id,
                'user_id': user_id,
            },
        )
    except StoryboardCliError as exc:
        return JSONResponse(status_code=400, content=exc.to_dict())

    return JSONResponse(result)


@router.post('/image-batches/{batch_id:int}/retry')
async def retry_storyboard_image_batch(
    batch_id: int,
    request: Request,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
):
    """用当前登录会话重试批次中的失败 item，并唤醒等待会话的批次。"""
    user_id, err = await _resolve_auth_user_id(auth_token)
    if err:
        return err

    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}

    try:
        result = await asyncio.to_thread(
            StoryboardAgentCommandService().execute,
            'storyboard-image-batch-retry',
            {
                'batch_id': batch_id,
                'user_id': user_id,
                'item_ids': body.get('item_ids') or [],
            },
        )
    except StoryboardCliError as exc:
        return JSONResponse(status_code=400, content=exc.to_dict())

    return JSONResponse(result)


@router.get('/{storyboard_id:int}')
@require_permission("storyboard:view")
async def get_storyboard(
    request: Request,
    storyboard_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """获取故事板详情及所有分镜"""
    user_id = get_user_id_from_header(user_id)
    sb = await asyncio.to_thread(StoryboardModel.get_by_id, storyboard_id)
    if not sb:
        return JSONResponse(status_code=404, content={'error': '故事板不存在'})

    await asyncio.to_thread(ensure_owner_or_admin_view, sb, user_id, "故事板")

    scenes = await asyncio.to_thread(StoryboardSceneModel.list_by_storyboard, storyboard_id)
    await _attach_dialogues(scenes)
    _enrich_scene_location_props(scenes)

    return JSONResponse({
        'success': True,
        'storyboard': sb.to_dict(),
        'scenes': scenes,
    })


def _scene_location_id(scene: Dict) -> Optional[int]:
    """分镜 prompt_json.location.id（scene_location_asset 资产化后写入）。"""
    prompt = scene.get('prompt_json') if isinstance(scene.get('prompt_json'), dict) else {}
    location = prompt.get('location') if isinstance(prompt.get('location'), dict) else {}
    try:
        raw = location.get('id')
        return int(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


# 段路径模式（location_3d_space_design.md §4.3 回退三态）
SEGMENT_MODE_LEGACY = 'legacy'              # 段首带 startScene：整段逐镜全链重放
SEGMENT_MODE_COMPOSED = 'composed'          # 新拆分产物：world ⊕ 段内增量链
SEGMENT_MODE_MISSING_WORLD = 'missing_world'  # 新形态但 location 无世界/无 location 行


def _build_location_segment_map(scenes: List[Dict]) -> Dict[str, Dict]:
    """按故事板顺序扫描分镜，判定每镜的 location 段归属与合成路径。

    段起点口径（location_3d_space_design.md §2.3）：
    - 代码显式 startScene（旧数据口径，任意镜出现即新段）；
    - 新拆分产物（startScene 已剥离）：本镜 prompt_json.location.id ≠
      前一镜（api/storyboard.py 智能插入处 prev/next location 对照同口径）；
    - 无 location 行且无 startScene 的镜跟随前段（不因 location 缺失切段）。

    段路径由段起点形态决定：段首带 startScene → legacy（整段保持现状逐镜
    重放）；段首不带 → composed（读 location.three_scene_code 合成）或
    missing_world（场景无世界，空世界告警）。world 同 location 只读一次。
    """
    segment_map: Dict[str, Dict] = {}
    # location_id → (体块世界代码, 现成 GLB 环境地址)；GLB 非空时世界不参与
    # 合成（GLB 优先，避免 GLB 房间与体块房间双重渲染）。
    world_cache: Dict[int, tuple] = {}
    prev_location_id: Optional[int] = None
    current_segment: Optional[Dict] = None
    for scene in scenes or []:
        prompt = scene.get('prompt_json') if isinstance(scene.get('prompt_json'), dict) else {}
        code = normalize_three_scene_code(prompt.get('three_scene_code'))
        scene_key = str(scene.get('id'))
        if not code:
            # 无代码镜（存量 JSON 镜）是链边界：切断段上下文
            current_segment = None
            prev_location_id = None
            continue
        location_id = _scene_location_id(scene)
        has_start = SCENE_START_MARKER in code
        is_segment_start = bool(
            has_start
            or current_segment is None
            or (location_id is not None and location_id != prev_location_id)
        )
        if is_segment_start:
            env_glb = ''
            world_code = ''
            if location_id is not None:
                if location_id not in world_cache:
                    try:
                        location_row = LocationModel.get_by_id(location_id)
                    except Exception:
                        logger.exception(
                            "spatial previews: load location %s failed", location_id)
                        location_row = None
                    world_cache[location_id] = (
                        normalize_three_scene_code(getattr(location_row, 'three_scene_code', None))
                        or '',
                        env_glb_from_row(location_row),
                    )
                cached_world, env_glb = world_cache[location_id] or ('', '')
                if not has_start:
                    # 现成 3D 环境（GLB）优先：绑定 GLB 的场景不叠加体块世界
                    # （房间由序列首镜代码里的 loadEnv 承载，spatial_3d_preview_design.md §29）。
                    world_code = '' if env_glb else cached_world
            if has_start:
                mode = SEGMENT_MODE_LEGACY
            elif location_id is None:
                mode = SEGMENT_MODE_MISSING_WORLD
            else:
                mode = SEGMENT_MODE_COMPOSED if world_code else SEGMENT_MODE_MISSING_WORLD
            current_segment = {
                'location_id': location_id,
                'is_segment_start': True,
                'mode': mode,
                'world_code': world_code,
                'env_glb': env_glb,
            }
            segment_map[scene_key] = {
                **current_segment,
                'segment_start_scene_id': scene.get('id'),
            }
        else:
            segment_map[scene_key] = {
                **(current_segment or {}),
                'is_segment_start': False,
                'segment_start_scene_id': None,
            }
        if location_id is not None:
            prev_location_id = location_id
    return segment_map


def _build_spatial_scene_preview(scene: Dict, segment_info: Optional[Dict] = None) -> Optional[Dict]:
    """单个分镜的 3D 空间预览载荷；无空间数据的分镜返回 None。

    优先返回 three.js 场景代码（three_scene_code）。载荷形态由段路径决定
    （location_3d_space_design.md §4.3）：
    - legacy（段首带 startScene 的存量完整序列）：code=本镜完整代码，
      is_sequence_start 判段，前端逐镜全链重放（零回归）；
    - composed / missing_world（新拆分产物）：world_code=location 布景世界、
      code=本镜段内增量 + setCamera、camera=本镜机位参数、
      is_segment_start 标段首；missing_world 追加 location_world_missing
      告警（空世界提示，不阻断）。
    存量分镜只有结构化 spatial_layout 时回退旧 JSON 转换（企业版空间引擎）。
    """
    prompt = scene.get('prompt_json') if isinstance(scene.get('prompt_json'), dict) else {}
    info = segment_info or {}
    mode = info.get('mode') or SEGMENT_MODE_LEGACY
    code = normalize_three_scene_code(prompt.get('three_scene_code'))
    # GLB 唯一权威（§30）：代码里烤死的 loadEnv URL 可能早于编辑器保存
    # （location.glb_url 每次保存换随机名）——响应侧对齐到当前绑定，
    # 否则链式重放仍按旧房间渲染（2026-12-18 故事板8 分镜2 椅子不更新）。
    env_glb = str(info.get('env_glb') or '')
    glb_refreshed = False
    if code and env_glb:
        refreshed = refresh_load_env_urls(code, env_glb)
        if refreshed != code:
            code = refreshed
            glb_refreshed = True
    if code:
        if mode == SEGMENT_MODE_LEGACY:
            three_code = build_three_code_preview(code)
            diagnostics = three_code.get('diagnostics') or []
            if glb_refreshed:
                diagnostics.append({
                    "code": "env_glb_loadenv_refreshed",
                    "severity": "info",
                    "message": "预览已把代码里 loadEnv 的旧 GLB URL 对齐到场景当前绑定"
                               "（数据库代码未改动）",
                })
            # audit 空列表时上面 `or []` 是新列表，append 必须写回载荷
            three_code['diagnostics'] = diagnostics
        else:
            diagnostics = audit_three_scene_code(code)
            if glb_refreshed:
                diagnostics.append({
                    "code": "env_glb_loadenv_refreshed",
                    "severity": "info",
                    "message": "预览已把代码里 loadEnv 的旧 GLB URL 对齐到场景当前绑定"
                               "（数据库代码未改动）",
                })
            preview_code = code
            if mode == SEGMENT_MODE_MISSING_WORLD:
                if env_glb:
                    if 'loadEnv(' not in code:
                        if bool(info.get('is_segment_start')):
                            # 响应侧注入（DB 不动，2026-12-17 故事板3 分镜3
                            # 「人物跑到场景外」修复）：GLB 绑定场景的存量段首
                            # 代码缺 loadEnv 时按真实房间补上——不注入则预览按
                            # 空世界渲染，本镜增量坐标（走廊等）落在房间外。
                            preview_code = f"loadEnv('{env_glb}'); {code}"
                            glb_note = "预览已在段首自动补 loadEnv 按真实房间渲染（数据库代码未改动）"
                        else:
                            glb_note = "本镜不是段首，预览沿用本段段首镜的 loadEnv 按真实房间渲染"
                        diagnostics.append({
                            "code": "location_env_glb_without_loadenv",
                            "severity": "warning",
                            "message": "本镜所属场景已绑定现成 3D 环境（GLB），但存量代码没有 "
                                       f"loadEnv（早于 GLB 绑定）：{glb_note}；"
                                       "点击「重新生成 3D 场景」可把 loadEnv 固化进本镜代码",
                        })
                else:
                    diagnostics.append({
                        "code": "location_world_missing",
                        "severity": "warning",
                        "message": "本镜所属场景没有 3D 布景世界（场景未资产化或未上提），"
                                   "预览按空世界渲染；重新拆分本故事板可自动上提场景世界",
                    })
            for diag in prompt.get('location_diagnostics') or []:
                if isinstance(diag, dict):
                    diagnostics.append(dict(diag))
            three_code = {
                'kind': 'three_code',
                # world_code 空串 = 空世界段（missing_world / GLB 场景）——前端按
                # compose 语义（world ⊕ 段内增量链）重放，与空串世界等价；
                # GLB 场景的房间由序列首镜代码里的 loadEnv 承载（段首缺
                # loadEnv 时上方已按响应侧注入补齐）。
                'world_code': str(info.get('world_code') or ''),
                'code': preview_code,
                'camera': extract_last_set_camera(preview_code),
                'is_segment_start': bool(info.get('is_segment_start')),
                'location_id': info.get('location_id'),
                'env_glb': env_glb,
                'diagnostics': diagnostics,
            }
        error_count = sum(1 for d in diagnostics if d.get('severity') == 'error')
        warning_count = sum(1 for d in diagnostics if d.get('severity') != 'error')
        return {
            'scene_id': scene.get('id'),
            'title': scene.get('title') or '',
            'sort_order': scene.get('sort_order'),
            'perspective': (prompt.get('perspective') or ''),
            # 在场角色名（顿号分隔，拆分时按 characters_present 生成）：
            # 景别取景守卫据此判定必须完整入画的角色
            'character_desc': str(prompt.get('character_desc') or ''),
            'scene_desc': str(prompt.get('scene_desc') or ''),
            'three_scene': three_code,
            'diagnostic_summary': {'errors': error_count, 'warnings': warning_count},
        }
    spatial_layout = prompt.get('spatial_layout')
    if not isinstance(spatial_layout, dict) or not spatial_layout:
        return None
    spatial_world = prompt.get('spatial_world') if isinstance(prompt.get('spatial_world'), dict) else None
    three_scene = build_three_scene(spatial_layout, spatial_world)
    error_count = sum(1 for d in three_scene.get('diagnostics') or [] if d.get('severity') == 'error')
    warning_count = sum(1 for d in three_scene.get('diagnostics') or [] if d.get('severity') != 'error')
    return {
        'scene_id': scene.get('id'),
        'title': scene.get('title') or '',
        'sort_order': scene.get('sort_order'),
        'perspective': (prompt.get('perspective') or ''),
        'three_scene': three_scene,
        'diagnostic_summary': {'errors': error_count, 'warnings': warning_count},
    }


def _split_preview_segments(code_previews: List[Dict]) -> List[List[Dict]]:
    """把 code previews 按段切片：is_segment_start 开新段（legacy 的
    is_sequence_start 同义判段——旧数据段首镜两个标记同值）。"""
    segments: List[List[Dict]] = []
    for preview in code_previews:
        three_scene = preview.get('three_scene') or {}
        is_start = bool(
            three_scene.get('is_segment_start')
            or three_scene.get('is_sequence_start')
        )
        if is_start or not segments:
            segments.append([preview])
        else:
            segments[-1].append(preview)
    return segments


def _repair_preview_framing_chain(previews: List[Dict], ratio: str) -> None:
    """预览读取侧：站位碰撞就地修响应；景别取景只诊断、不改机位。

    落库 three_scene_code 的 setCamera 是机位唯一真源。站位碰撞仍改写
    响应里的站位（不动库，不改 setCamera）。景别守卫照算，但结果只追加
    framing_repaired 等诊断，不把修复后的 setCamera 写进响应——前端 3D
    与截图都按落库机位渲染，诊断面板提示坏机位，由用户在 3D 编辑器里改。

    链输入走合成重放（location_3d_space_design.md §8.2）：按段切片，
    composed 段以 world_code 作 seed（world 只贡献布景/链头状态，不参与
    修复）；legacy 段保持现状（段首 startScene 自行重置链状态）。
    """
    code_previews = [
        preview for preview in previews or []
        if isinstance(preview, dict)
        and isinstance(preview.get('three_scene'), dict)
        and preview['three_scene'].get('kind') == 'three_code'
        and str(preview['three_scene'].get('code') or '').strip()
    ]
    if not code_previews:
        return
    aspect = aspect_from_ratio(ratio)
    # 商业修复链（站位碰撞改写/景别取景诊断）经门面 _delegate 委托：未注册
    # 商业 Provider（社区版/旧商业包）或许可证失效（is_available=False）时
    # 门面同步抛异常。本函数定位是「读侧尽力增强」——不可用就跳过商业修复
    # 段，公共判定层（下方越轴诊断，three_axis 社区可用）照常执行，不能让
    # 商业缺席把社区诊断一起带走（2026-12-09 审查 M2）。
    repair_enabled = is_spatial_available()
    for segment in _split_preview_segments(code_previews):
        head = (segment[0].get('three_scene') or {})
        # composed 段：world 作为链头 seed；legacy/missing_world 段链头自足
        seed_codes = compose_chain(head.get('world_code'), []) if head.get('world_code') else []
        # C-5 体块数据流（actor_stage_collision_handoff.md）：段头 world_code
        # 即该镜 location 的布景世界（预览分段 = startScene ∪ location 变更，
        # 一段一世界），解析成体块供碰撞守卫判定「站立角色嵌家具」。
        # world_code 拿不到（legacy 段）就传空（fail-open）。stage_diagnose
        # _only=True：预览只诊断不改坐标——守卫写回挂点唯一（拆分落库前/
        # 发布终检），落库代码才是生图构图指令与 3D 所见的唯一真源。
        segment_blocks = parse_stage_blocks(head.get('world_code')) if head.get('world_code') else []
        items = [
            {
                'code': preview['three_scene'].get('code'),
                'shot_type': preview.get('perspective'),
                'in_frame_names': [
                    name.strip() for name in str(preview.get('character_desc') or '').split('、')
                    if name.strip()
                ],
                'shot_ref': str(preview.get('scene_id') or ''),
                'scene_text': str(preview.get('scene_desc') or ''),
            }
            for preview in segment
        ]
        if repair_enabled:
            results = repair_code_sequence(
                items,
                aspect=aspect,
                seed_codes=seed_codes,
                stage_blocks=segment_blocks,
                stage_diagnose_only=True,
            )
            for preview, result in zip(segment, results):
                three_scene = preview['three_scene']
                if result['changed']:
                    three_scene['code'] = result['code']
                diagnostics = three_scene.setdefault('diagnostics', [])
                diagnostics.extend(result['diagnostics'])
                error_count = sum(1 for d in diagnostics if d.get('severity') == 'error')
                preview['diagnostic_summary'] = {
                    'errors': error_count,
                    'warnings': len(diagnostics) - error_count,
                }
        # 景别取景守卫只诊断：碰撞修完站位后按景别 band 计算机位是否异常，
        # 诊断写入响应（framing_repaired 等），不改写 three_scene.code。
        # 落库前的修复在 script_split_engine；这里再改机会让预览机位和落库
        # 机位、生图指令分裂。in_frame_names 缺失时从 scene_desc【【角色名】】兜底。
        framing_items = []
        for preview in segment:
            scene_desc_text = str(preview.get('scene_desc') or '')
            bracket_names = []
            for m in re.finditer(r'【【(.+?)】】', scene_desc_text):
                name = m.group(1).strip()
                if name and name not in bracket_names:
                    bracket_names.append(name)
            in_frame_names = [
                name.strip() for name in str(preview.get('character_desc') or '').split('、')
                if name.strip()
            ] or bracket_names
            framing_items.append({
                'code': preview['three_scene'].get('code'),
                'shot_type': preview.get('perspective'),
                'in_frame_names': in_frame_names,
                'shot_ref': str(preview.get('scene_id') or ''),
                # 后退限位输入（与拆分落库前的守卫同源）：墙/高柜体块，
                # 拿不到（legacy 段）传空 = 不限制
                'stage_blocks': segment_blocks,
            })
        framing_results = None
        if repair_enabled:
            framing_results = repair_framing_sequence(framing_items, aspect=aspect, seed_codes=seed_codes)
        if framing_results is not None:
            for preview, result in zip(segment, framing_results):
                three_scene = preview['three_scene']
                diagnostics = three_scene.setdefault('diagnostics', [])
                diagnostics.extend(result['diagnostics'])
                error_count = sum(1 for d in diagnostics if d.get('severity') == 'error')
                preview['diagnostic_summary'] = {
                    'errors': error_count,
                    'warnings': len(diagnostics) - error_count,
                }
        # 相邻镜越轴诊断（three_axis 公共判定层，2026-12-08 world311 第1集
        # 分镜4→5）：与景别守卫同口径——读侧只诊断、不改机位（落库 setCamera
        # 是机位唯一真源，拆分发布终检才是写回挂点）。修复后的存量分镜不再报，
        # 未修复的报 axis_crossing 供用户在 3D 编辑器里调整。
        axis_items = [
            {
                'code': preview['three_scene'].get('code'),
                'in_frame_names': framing_items[index].get('in_frame_names') or [],
                'shot_ref': str(preview.get('scene_id') or ''),
            }
            for index, preview in enumerate(segment)
        ]
        axis_results = detect_axis_crossings(
            axis_items,
            aspect=aspect,
            seed_codes=seed_codes,
        )
        for preview, result in zip(segment, axis_results):
            diagnostics = preview['three_scene'].setdefault('diagnostics', [])
            diagnostics.extend(result['diagnostics'])
            error_count = sum(1 for d in diagnostics if d.get('severity') == 'error')
            preview['diagnostic_summary'] = {
                'errors': error_count,
                'warnings': len(diagnostics) - error_count,
            }


def compute_storyboard_stage_collision_repairs(storyboard_id: int) -> Dict[str, Dict]:
    """按当前 location 世界对整板分镜跑站位碰撞守卫链（不落库）。

    返回 {scene_id: {'original': 原代码, 'code': 修复后代码, 'messages': [...]}}；
    只含发生改写的镜。世界保存/重建后的自动重守卫与存量收敛脚本
    （scripts/repair_storyboard_stage_collision.py）共用本计算，口径与
    预览渲染一致（同一套段切片/世界合成/体块链累积）。
    """
    scenes = StoryboardSceneModel.list_by_storyboard(storyboard_id)
    if not scenes:
        return {}
    segment_map = _build_location_segment_map(scenes)
    previews: List[Dict] = []
    for scene in scenes:
        preview = _build_spatial_scene_preview(scene, segment_map.get(str(scene.get('id'))))
        if preview is not None:
            previews.append(preview)
    repairs: Dict[str, Dict] = {}
    for segment in _split_preview_segments(previews):
        head = segment[0].get('three_scene') or {}
        world_code = str(head.get('world_code') or '')
        seed_codes = compose_chain(world_code, []) if world_code else []
        # 体块链：composed 段从 world 布景起累积，段内代码 makeStage 增量并入；
        # legacy 段（startScene 在段首代码里）由链上代码自行累积/重置。
        chain_blocks: List[Dict] = parse_stage_blocks(world_code) if world_code else []
        items: List[Dict] = []
        for preview in segment:
            three_scene = preview['three_scene']
            code = str(three_scene.get('code') or '')
            if 'startScene(' in code:
                chain_blocks = []
            chain_blocks = chain_blocks + parse_stage_blocks(code)
            items.append({
                'code': code,
                'shot_ref': str(preview.get('scene_id') or ''),
                'stage_blocks': list(chain_blocks),
            })
        results = repair_code_sequence(
            items, seed_codes=seed_codes, stage_diagnose_only=False)
        for preview, result in zip(segment, results):
            scene_id = str(preview.get('scene_id') or '')
            original = str((preview.get('three_scene') or {}).get('code') or '')
            if not result.get('changed') or result.get('code') == original:
                continue
            repairs[scene_id] = {
                'original': original,
                'code': result['code'],
                'messages': [
                    str(d.get('message') or '')
                    for d in result.get('diagnostics') or []
                    if d.get('severity') != 'error'
                ],
            }
    return repairs


def compute_storyboard_slot_anchor_repairs(
    storyboard_id: int,
    base_codes: Optional[Dict[str, str]] = None,
) -> Dict[str, Dict]:
    """按当前 location 世界对整板分镜跑站位-槽位锚定守卫（不落库）。

    返回 {scene_id: {'original': 原代码, 'code': 修复后代码, 'messages': [...]}}；
    只含发生改写的镜。与 compute_storyboard_stage_collision_repairs 同段切片/
    世界合成口径；世界保存/重建后的自动重守卫与存量收敛脚本
    （scripts/repair_storyboard_slot_anchor.py）共用本计算。
    base_codes：{scene_id: 代码} 基准输入覆盖（世界保存重守卫时传碰撞守卫
    的修复结果，保证「先碰撞后锚定」与拆分守卫链同序；默认用落库代码）。
    """
    scenes = StoryboardSceneModel.list_by_storyboard(storyboard_id)
    if not scenes:
        return {}
    prompt_by_id = {
        str(s.get('id')): (s.get('prompt_json') if isinstance(s.get('prompt_json'), dict) else {})
        for s in scenes
    }
    segment_map = _build_location_segment_map(scenes)
    previews: List[Dict] = []
    for scene in scenes:
        preview = _build_spatial_scene_preview(scene, segment_map.get(str(scene.get('id'))))
        if preview is not None:
            previews.append(preview)
    base_codes = base_codes or {}
    repairs: Dict[str, Dict] = {}
    for segment in _split_preview_segments(previews):
        head = segment[0].get('three_scene') or {}
        world_code = str(head.get('world_code') or '')
        if not world_code:
            continue
        first_prompt = prompt_by_id.get(str(segment[0].get('scene_id') or '')) or {}
        items: List[Dict] = []
        for preview in segment:
            three_scene = preview['three_scene']
            scene_id = str(preview.get('scene_id') or '')
            prompt = prompt_by_id.get(scene_id) or {}
            items.append({
                'code': base_codes.get(scene_id) or str(three_scene.get('code') or ''),
                'shot_ref': scene_id,
                'spatial_layout': prompt.get('spatial_layout'),
            })
        results = repair_slot_anchor_sequence(
            items, world_code=world_code, seed_codes=[world_code],
            spatial_world=first_prompt.get('spatial_world'),
        )
        for preview, item, result in zip(segment, items, results):
            scene_id = str(preview.get('scene_id') or '')
            original = str(item.get('code') or '')
            if not result.get('changed') or result.get('code') == original:
                continue
            repairs[scene_id] = {
                'original': original,
                'code': result['code'],
                'messages': [
                    str(d.get('message') or '')
                    for d in result.get('diagnostics') or []
                    if d.get('severity') != 'error'
                ],
            }
    return repairs


def reguard_storyboards_for_location_world(location_id: int) -> Dict[str, int]:
    """场景 3D 世界保存/重建后的自动重守卫：世界漂移（体块挪动/增删）会把
    已修复的分镜站位重新变成穿模（2026-12-01 故事板8 分镜15/16 朱红防盗门
    再现案），也会把槽位锚定重新写飞（门挪了，贴猫眼的站位不再贴猫眼）——
    这里对引用该 location 的全部故事板重跑碰撞 + 槽位锚定两条守卫链并落库
    修复（同镜两条都命中时先碰撞后锚定，与拆分守卫链顺序一致）。

    同步 DB/几何计算（纯内存几何 + 少量写库），调用方须在 asyncio.to_thread
    中执行。返回统计 {'storyboards', 'scenes', 'written'}；单故事板失败只记
    日志不拖垮其余（fail-open，保存接口不受守卫影响）。

    守卫链（碰撞/槽位锚定）是商业实现（门面 _delegate）：社区版/许可证
    失效时直接返回零统计——调用方虽已 try/except 兜底，但逐故事板抛
    enterprise_only 会刷异常日志（2026-12-09 审查：读/触发型挂接统一
    先判能力）。
    """
    if not is_spatial_available():
        logger.info("[world-reguard] 3D 商业能力不可用，跳过世界重守卫")
        return {'storyboards': 0, 'scenes': 0, 'written': 0}
    stats = {'storyboards': 0, 'scenes': 0, 'written': 0}
    storyboard_ids = StoryboardSceneModel.list_storyboard_ids_by_location(location_id)
    for storyboard_id in storyboard_ids:
        try:
            repairs = compute_storyboard_stage_collision_repairs(storyboard_id)
        except Exception:
            logger.exception(
                "[world-reguard] storyboard=%s location=%s 重守卫计算失败",
                storyboard_id, location_id)
            continue
        try:
            # 先碰撞后锚定：锚定输入用碰撞守卫的修复代码（与拆分守卫链同序）
            anchor_repairs = compute_storyboard_slot_anchor_repairs(
                storyboard_id,
                base_codes={sid: r['code'] for sid, r in repairs.items()},
            )
        except Exception:
            logger.exception(
                "[world-reguard] storyboard=%s location=%s 槽位锚定重守卫计算失败",
                storyboard_id, location_id)
            anchor_repairs = {}
        merged: Dict[str, Dict] = dict(repairs)
        merged.update(anchor_repairs)
        stats['storyboards'] += 1
        if not merged:
            continue
        scenes = StoryboardSceneModel.list_by_storyboard(storyboard_id)
        scene_by_id = {str(s.get('id')): s for s in scenes}
        for scene_id, repair in merged.items():
            scene = scene_by_id.get(scene_id)
            if scene is None:
                continue
            prompt = scene.get('prompt_json')
            prompt = dict(prompt) if isinstance(prompt, dict) else {}
            # 幂等：碰撞/锚定两条守卫可能对同一站位互相覆盖，但最终代码与
            # 落库值一致时不重复写库（也避免 update_time/审计噪音）。
            if str(prompt.get('three_scene_code') or '') == str(repair.get('code') or ''):
                continue
            prompt['three_scene_code'] = repair['code']
            try:
                StoryboardSceneModel.update(int(scene_id), prompt_json=prompt)
            except Exception:
                logger.exception(
                    "[world-reguard] scene=%s 写库失败", scene_id)
                continue
            stats['written'] += 1
            logger.info(
                "[world-reguard] scene=%s（storyboard=%s location=%s）世界保存后"
                "站位重守卫：%s", scene_id, storyboard_id, location_id,
                "；".join(repair['messages']) or '已改写站位')
        stats['scenes'] += len(merged)
    return stats


@router.get('/{storyboard_id:int}/spatial-previews')
@require_permission("storyboard:view")
async def get_storyboard_spatial_previews(
    request: Request,
    storyboard_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """按分镜顺序返回每个分镜的 3D 空间预览载荷与一致性诊断。

    数据源优先为分镜 prompt_json 里的 three_scene_code。新拆分产物
    （startScene 已剥离）按「location 布景世界 ⊕ 段内增量链 ⊕ 本镜机位」
    合成（world_code + code + camera 载荷，见 location_3d_space_design.md
    §4.3）；存量完整序列（段首带 startScene）保持逐镜重放原样；
    存量分镜回退结构化 spatial_layout 的确定性场景 JSON。诊断（如缺相机、
    场景无世界）为信息性信号展示，质检侧按 error 阻断。
    """
    user_id = get_user_id_from_header(user_id)
    sb = await asyncio.to_thread(StoryboardModel.get_by_id, storyboard_id)
    if not sb:
        return JSONResponse(status_code=404, content={'error': '故事板不存在'})

    ensure_resource_access(sb, user_id, Action.VIEW, "故事板")

    try:
        scenes = await asyncio.to_thread(StoryboardSceneModel.list_by_storyboard, storyboard_id)
    except Exception:
        logger.exception("storyboard %s spatial previews: list scenes failed", storyboard_id)
        return JSONResponse(status_code=500, content={'error': '读取分镜失败'})

    def _build_previews() -> List[Dict]:
        segment_map = _build_location_segment_map(scenes)
        built = []
        for scene in scenes:
            try:
                preview = _build_spatial_scene_preview(
                    scene, segment_map.get(str(scene.get('id'))))
            except StoryboardEnterpriseFeatureRequired as exc:
                raise exc
            if preview is not None:
                built.append(preview)
        return built

    try:
        previews = await asyncio.to_thread(_build_previews)
    except StoryboardEnterpriseFeatureRequired as exc:
        return JSONResponse(
            status_code=403,
            content={'error': exc.message, 'code': exc.error_code},
        )

    # 站位碰撞修响应；景别取景只挂诊断，不改 setCamera。见 docs §11.6
    try:
        await asyncio.to_thread(
            _repair_preview_framing_chain, previews, str(sb.workflow_ratio or ''),
        )
    except Exception:
        logger.exception("storyboard %s spatial previews: framing repair failed", storyboard_id)

    # 描述方位校对改在拆分链路完成（llm/desc_side_reconciler.py，LLM 语义级、
    # 无词表）：spatial-previews 不再重复报 desc_side_conflict。

    # 后端唯一人偶配色表：与后端生图/审查提示词基于同一份 DB scenes 计算，
    # 前端不再自行分配颜色，只按这里的 actor_colors 染色。同步 DB + 纯计算放线程池。
    try:
        palette_info = await asyncio.to_thread(
            lambda: compute_storyboard_actor_palette(
                scenes, make_location_world_code_resolver(),
            )
        )
    except Exception:
        logger.exception("storyboard %s spatial previews: compute actor palette failed", storyboard_id)
        palette_info = {'colors': {}, 'hash': '', 'warnings': []}

    return JSONResponse({
        'success': True,
        'previews': previews,
        'actor_colors': palette_info['colors'],
        'actor_colors_hash': palette_info['hash'],
        'actor_color_warnings': palette_info['warnings'],
    })


@router.get('/{storyboard_id:int}/spatial-3d-status')
@require_permission("storyboard:view")
async def get_storyboard_spatial_3d_status(
    request: Request,
    storyboard_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """故事板级异步 3D 生成状态（storyboard_spatial_prompt_plan.md P2）。

    返回 {enabled, task: {id/status/phase/total/done/failed/...} | None,
    shots: {scene_id: pending/running/ready/failed}}。前端据此渲染分镜列表
    「3D 徽标」与故事板级「3D 生成中 n/m」；生图入口在 3D 未就绪时禁用。
    """
    user_id = get_user_id_from_header(user_id)
    sb = await asyncio.to_thread(StoryboardModel.get_by_id, storyboard_id)
    if not sb:
        return JSONResponse(status_code=404, content={'error': '故事板不存在'})
    ensure_resource_access(sb, user_id, Action.VIEW, "故事板")

    from services.spatial_3d_task_service import spatial_3d_status

    status = await asyncio.to_thread(spatial_3d_status, storyboard_id)
    return JSONResponse({'success': True, **status})


@router.put('/{storyboard_id:int}')
@require_permission("storyboard:update")
async def update_storyboard(
    request: Request,
    storyboard_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """更新故事板信息（title/style/style_reference_image/workflow_ratio/config_json 等）"""
    user_id = get_user_id_from_header(user_id)
    sb = await asyncio.to_thread(StoryboardModel.get_by_id, storyboard_id)
    if not sb:
        return JSONResponse(status_code=404, content={'error': '故事板不存在'})

    ensure_resource_access(sb, user_id, Action.EDIT, "故事板")

    data = await request.json()
    affected = await asyncio.to_thread(StoryboardModel.update, storyboard_id, **data)
    preference_saved, preference_warning = await _sync_script_split_model_preference(
        int(user_id or sb.user_id),
        int(sb.world_id),
        data.get("config_json") if isinstance(data, dict) else None,
    )
    response = {'success': True, 'affected': affected}
    if preference_saved is not None:
        response['preference_saved'] = preference_saved
    if preference_warning:
        response['warning'] = preference_warning
    return JSONResponse(response)


@router.post('/{storyboard_id:int}/generate-from-script')
@require_permission("storyboard:update")
async def generate_storyboard_from_script(
    request: Request,
    storyboard_id: int,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """Parse linked script and create storyboard scenes/dialogues in one backend flow."""
    user_id = get_user_id_from_header(user_id)
    sb = await asyncio.to_thread(StoryboardModel.get_by_id, storyboard_id)
    if not sb:
        return JSONResponse(status_code=404, content={'error': '故事板不存在'})

    ensure_resource_access(sb, user_id, Action.EDIT, "故事板")

    # 硬门禁：无有效画幅比例时禁止拆分，避免整集分镜构图错误
    if not str(getattr(sb, 'workflow_ratio', None) or '').strip():
        return JSONResponse(status_code=400, content={'error': '请先设定视频比例'})

    existing_scenes = await asyncio.to_thread(StoryboardSceneModel.list_by_storyboard, storyboard_id)
    if existing_scenes:
        return JSONResponse(status_code=409, content={'error': '故事板已存在分镜，不能重复生成'})

    script_id = sb.script_id or await asyncio.to_thread(
        resolve_storyboard_script_id,
        None,
        sb.world_id,
        sb.episode_number,
    )
    if not script_id:
        return JSONResponse(status_code=400, content={'error': '未找到可用于生成分镜的剧本'})

    script = await asyncio.to_thread(ScriptModel.get_by_id, script_id)
    if not script or not str(script.content or '').strip():
        return JSONResponse(status_code=400, content={'error': '剧本内容为空，无法生成分镜'})

    data = await request.json()
    normalized_auth_token = _auth_header_token(auth_token)

    sequence_mode = str(data.get('sequence_mode') or 'speed').strip().lower()
    if sequence_mode not in {'speed', 'balanced', 'quality'}:
        return JSONResponse(
            status_code=400,
            content={'error': 'invalid_sequence_mode', 'message': f'不支持的分镜图生成模式: {sequence_mode}'},
        )
    if sequence_mode == 'quality' and Edition.is_community():
        return JSONResponse(
            status_code=403,
            content={'error': 'enterprise_only', 'message': '效果模式仅商业版支持'},
        )
    # 「生成 3D 导演台」：效果模式下为每镜生成 three_scene_code（three.js
    # 空间代码，故事板 3D 预览 / 工作流导演台的数据源）。默认关闭，仅显式
    # 开启才生成；速度/均衡模式不产出 three_scene_code，该开关对其无影响。
    enable_director_stage = _json_bool(data.get('enable_director_stage'), False)

    # 归一化 model_id / vendor_id（统一规则见 normalize_model_selection_refs）：
    # 数字串直接转 int；"vendor:模型名" 复合串还原为数值库 ID，与 /api/parse-script
    # 同规则，避免裸 int() ValueError 导致发布拆分 500。
    from llm.llm_client_factory import normalize_model_selection_refs
    numeric_model_id, real_vendor_id = await asyncio.to_thread(
        normalize_model_selection_refs,
        data.get('model_id'),
        data.get('vendor_id'),
    )
    if data.get('model_id') and not numeric_model_id:
        logger.warning(f"无法解析模型标识: {data.get('model_id')}，发布拆分任务将回退默认模型")

    from config.constant import ScriptSplitQcConstants
    from llm.script_split_qc_agent import run_script_split_qc

    enable_qc = _json_bool(data.get('enable_script_split_qc'), False)
    try:
        max_rounds = int(data.get('script_split_qc_max_rounds') or ScriptSplitQcConstants.DEFAULT_MAX_ROUNDS)
    except (TypeError, ValueError):
        max_rounds = ScriptSplitQcConstants.DEFAULT_MAX_ROUNDS
    max_rounds = max(
        ScriptSplitQcConstants.MIN_MAX_ROUNDS,
        min(ScriptSplitQcConstants.MAX_MAX_ROUNDS, max_rounds),
    )
    if not enable_qc:
        max_rounds = 1

    max_group_duration = data.get('max_group_duration', 15)
    video_gen_mode = str(data.get('video_gen_mode') or data.get('image_mode') or '').strip().lower()
    if video_gen_mode not in ('first_last_frame', 'multi_reference'):
        video_gen_mode = 'first_last_frame'
    try:
        max_shot_duration = int(data.get('max_shot_duration') or max_group_duration or 15)
    except (TypeError, ValueError):
        max_shot_duration = int(max_group_duration or 15)
    max_shot_duration = max(1, min(60, max_shot_duration))
    if video_gen_mode == 'multi_reference':
        max_group_duration = max_shot_duration
    dialogue_language = data.get('dialogue_language') or data.get('language') or ''
    prompt_language = data.get('prompt_language') or data.get('language') or ''
    enable_thinking = _json_bool(data.get('enable_thinking'), False)
    thinking_effort = data.get('thinking_effort', 'medium')

    # 改为异步任务：创建持久化拆分任务后立即返回 202，前端轮询真实进度。
    # 见 docs/script/script_parser_incremental_split_design.md §13.2 §15。
    # 原 QC 循环、parse_script_to_shots、资产化、create_scenes、配音/宫格提交
    # 全部由 worker 推进，发布阶段在 task/script_split_task.py 的 publishing 步骤完成。
    from api.script_split import create_split_task, ScriptSplitPreconditionError
    from config.constant import ScriptSplitConstants
    request_config = {
        'max_group_duration': max_group_duration,
        'video_gen_mode': video_gen_mode,
        'max_shot_duration': max_shot_duration,
        # 总分镜时长控制：倍率×剧本基准时长=分镜总时长目标；0=不限制
        #（见 docs/script/script_split_total_duration_control.md）
        'total_duration_multiplier': data.get('total_duration_multiplier', 0),
        'world_id': sb.world_id,
        'model': data.get('model') or 'deepseek-v4-flash',
        'temperature': 0.5,
        'force_medium_shot': _json_bool(data.get('force_medium_shot'), True),
        'no_bg_music': _json_bool(data.get('no_bg_music'), True),
        'split_multi_dialogue': _json_bool(data.get('split_multi_dialogue'), False),
        'language': data.get('language') or '',
        'dialogue_language': dialogue_language,
        'prompt_language': prompt_language,
        'vendor_id': real_vendor_id,
        'model_id': numeric_model_id or 1,
        'enable_thinking': enable_thinking,
        'thinking_effort': thinking_effort,
        # 故事板发布专用配置
        'source': 'storyboard',
        'storyboard_id': storyboard_id,
        # 画幅比例：景别取景守卫（three_scene_code 机位修复）按它换算水平
        # 视场（上方已有画幅硬门禁，必有值）；进 active_key 语义正确——
        # 改画幅即视为新的生成意图
        'workflow_ratio': str(sb.workflow_ratio or '').strip(),
        'enable_qc': enable_qc,
        'qc_max_rounds': max_rounds,
        'sequence_mode': sequence_mode,
        # 角色形象变化：检测并自动生成角色变体参考图（默认开启）
        'enable_character_variant': _json_bool(
            data.get('enable_character_variant'),
            ScriptSplitConstants.ENABLE_CHARACTER_VARIANT_DEFAULT,
        ),
        # 3D 导演台（three.js 空间代码）生成开关（默认关闭）
        'enable_director_stage': enable_director_stage,
    }
    try:
        await asyncio.to_thread(
            StoryboardModel.patch_config_json,
            int(storyboard_id),
            {
                'videoImageMode': video_gen_mode,
                'maxGroupDuration': max_shot_duration,
                # 记录本次生成的 3D 导演台开关值：前端据此隐藏/展示分镜上的
                # 「3D」空间预览入口（旧故事板无该字段时保持展示，向后兼容）。
                'directorStageGenerated': enable_director_stage,
            },
        )
    except Exception as e:
        logger.warning("persist split video_gen_mode failed storyboard=%s: %s", storyboard_id, e)
    try:
        task_id, is_new = await create_split_task(
            user_id=user_id,
            source_type=ScriptSplitConstants.SOURCE_TYPE_STORYBOARD,
            source_id=storyboard_id,
            source_node_key=None,
            script_content=script.content,
            request_config=request_config,
            auth_token=normalized_auth_token,
        )
    except ScriptSplitPreconditionError as e:
        return JSONResponse(
            status_code=400,
            content={'error': e.message, 'code': e.code},
        )
    except Exception as e:
        logger.error(f"create storyboard split task failed: {e}", exc_info=True)
        return JSONResponse(
            status_code=500,
            content={'error': f'创建拆分任务失败: {str(e)}'},
        )
    return JSONResponse(
        status_code=202,
        content={
            'success': True,
            'message': '分镜生成任务已创建' if is_new else '已有进行中的生成任务',
            'data': {
                'task_id': task_id,
                'status': 'queued',
                'status_url': f'/api/script-split/tasks/{task_id}',
            },
        },
    )

    # 以下为原同步流程残留，已迁移到 worker（task/script_split_task.py publishing 阶段）。
    # 发布逻辑（资产化 → create_scenes → 配音/宫格）在 Step 9 于 publishing 步骤实现。

@router.delete('/{storyboard_id:int}')
@require_permission("storyboard:delete")
async def delete_storyboard(
    request: Request,
    storyboard_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """删除故事板及所有分镜（CASCADE）"""
    user_id = get_user_id_from_header(user_id)
    sb = await asyncio.to_thread(StoryboardModel.get_by_id, storyboard_id)
    if not sb:
        return JSONResponse(status_code=404, content={'error': '故事板不存在'})

    ensure_resource_access(sb, user_id, Action.DELETE, "故事板")

    affected = await asyncio.to_thread(StoryboardModel.delete, storyboard_id)
    return JSONResponse({'success': True, 'affected': affected})


# ==================== 分镜 CRUD ====================

@router.post('/{storyboard_id:int}/scene')
@require_permission("storyboard:update")
async def add_scene(
    request: Request,
    storyboard_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """新增分镜（默认追加到末尾；可传 prev_id/next_id 指定插入位置）"""
    user_id = get_user_id_from_header(user_id)
    sb = await asyncio.to_thread(StoryboardModel.get_by_id, storyboard_id)
    if not sb:
        return JSONResponse(status_code=404, content={'error': '故事板不存在'})

    ensure_resource_access(sb, user_id, Action.EDIT, "故事板")

    data = await request.json()

    # 计算插入位置（浮点二分）；未传 prev/next 则追加末尾
    prev_id = data.get('prev_id')
    next_id = data.get('next_id')
    if prev_id is not None or next_id is not None:
        sort_order = await _compute_insert_sort(
            StoryboardSceneModel.rebalance, storyboard_id,
            StoryboardSceneModel.get_by_id, prev_id, next_id,
        )
    else:
        existing_scenes = await asyncio.to_thread(
            StoryboardSceneModel.list_by_storyboard, storyboard_id
        )
        max_sort = max([s['sort_order'] for s in existing_scenes], default=-1.0)
        sort_order = max_sort + 1.0

    scene_id = await asyncio.to_thread(
        StoryboardSceneModel.create,
        storyboard_id=storyboard_id,
        sort_order=sort_order,
        title=data.get('title', ''),
        duration=data.get('duration', 5),
        prompt_json=data.get('prompt_json'),
        video_prompt=data.get('video_prompt'),
        video_type=data.get('video_type', SceneVideoType.VIDEO),
        video_config_json=data.get('video_config_json'),
        audio_embedded=data.get('audio_embedded'),
        difficulty=data.get('difficulty'),
        act_name=data.get('act_name'),
        last_modified_user_id=user_id,
    )
    scene = await asyncio.to_thread(StoryboardSceneModel.get_by_id, scene_id)
    return JSONResponse({'success': True, 'scene': scene.to_dict()})


@router.post('/{storyboard_id:int}/smart-insert-scene')
@require_permission("storyboard:update")
async def smart_insert_scene(
    request: Request,
    storyboard_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """
    智能插入分镜：根据前后分镜内容，调用 LLM 自动生成新分镜的各个属性
    供故事板 (storyboard) 使用
    """
    try:
        user_id = get_user_id_from_header(user_id)
        sb = await asyncio.to_thread(StoryboardModel.get_by_id, storyboard_id)
        if not sb:
            return JSONResponse(status_code=404, content={'error': '故事板不存在'})

        ensure_resource_access(sb, user_id, Action.EDIT, "故事板")

        data = await request.json()
        prev_scene_id = data.get('prev_scene_id')
        next_scene_id = data.get('next_scene_id')
        world_id = data.get('world_id') or sb.world_id or ''

        # 获取前后分镜数据
        prev_scene = None
        next_scene = None
        if prev_scene_id:
            prev_scene_obj = await asyncio.to_thread(StoryboardSceneModel.get_by_id, prev_scene_id)
            if prev_scene_obj:
                prev_scene = _scene_to_shot_format(prev_scene_obj)
        if next_scene_id:
            next_scene_obj = await asyncio.to_thread(StoryboardSceneModel.get_by_id, next_scene_id)
            if next_scene_obj:
                next_scene = _scene_to_shot_format(next_scene_obj)

        # 获取剧本内容（如果有 script_id）
        script_content = ''
        script_data = {}
        if sb.script_id:
            try:
                from model.script import ScriptModel
                script_obj = await asyncio.to_thread(ScriptModel.get_by_id, sb.script_id)
                if script_obj:
                    script_content = script_obj.content or ''
                    script_data = {
                        'title': script_obj.title,
                        'genre': script_obj.genre if hasattr(script_obj, 'genre') else '',
                        'synopsis': script_obj.synopsis if hasattr(script_obj, 'synopsis') else '',
                    }
            except Exception as e:
                logger.warning(f"获取剧本内容失败: {e}")

        # 调用公共服务
        from services.smart_insert_service import smart_insert_shot as _smart_insert_shot
        shot_data = await _smart_insert_shot(
            user_id=user_id,
            world_id=str(world_id),
            prev_shot=prev_scene,
            next_shot=next_scene,
            script_data=script_data,
            script_content=script_content
        )

        # 直接创建完整字段的分镜（与 build_storyboard_scenes_from_parsed_script 对齐），
        # 幕/场景/角色等信息从前后相邻分镜继承
        scene = await _create_smart_insert_scene(
            storyboard_id, user_id, shot_data,
            prev_scene_obj, next_scene_obj,
            prev_scene_id, next_scene_id,
        )
        return JSONResponse({'success': True, 'scene': scene.to_dict()})

    except asyncio.TimeoutError:
        return JSONResponse(
            status_code=504,
            content={'success': False, 'error': '智能插入超时，请稍后重试'}
        )
    except Exception as e:
        logger.error(f"故事板智能插入分镜失败: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={'success': False, 'error': f'智能插入失败: {str(e)}'}
        )


async def _create_smart_insert_scene(
    storyboard_id: int,
    user_id: int,
    shot_data: Dict,
    prev_scene_obj,
    next_scene_obj,
    prev_scene_id,
    next_scene_id,
):
    """根据 LLM 生成的 shot_data 创建完整字段的分镜行

    字段对齐 build_storyboard_scenes_from_parsed_script：
    - 幕（group/act_name）必然继承自前后相邻分镜之一（优先 prev，缺失回落 next）
    - perspective = camera_angle / shot_type（对应卡片上的"平视 / 中景"）
    - 场景/道具/画风从相邻分镜继承，避免新分镜卡片显示"未选场景"
    """
    def _prompt_of(scene_obj) -> Dict:
        if not scene_obj:
            return {}
        prompt = scene_obj.prompt_json
        return prompt if isinstance(prompt, dict) else {}

    prev_prompt = _prompt_of(prev_scene_obj)
    next_prompt = _prompt_of(next_scene_obj)

    # ---- 幕/分镜组：优先继承 prev，缺失回落 next（幕必然是相邻分镜之一） ----
    def _source_of(prompt: Dict) -> Dict:
        source = prompt.get('source')
        return source if isinstance(source, dict) else {}

    prev_source = _source_of(prev_prompt)
    next_source = _source_of(next_prompt)
    inherit_group_id = prev_source.get('group_id') or next_source.get('group_id') or ''
    inherit_group_name = prev_source.get('group_name') or next_source.get('group_name') or ''
    inherit_group_type = prev_source.get('group_type') or next_source.get('group_type') or ''
    inherit_act_name = (
        (getattr(prev_scene_obj, 'act_name', None) if prev_scene_obj else None)
        or (getattr(next_scene_obj, 'act_name', None) if next_scene_obj else None)
        or ''
    )

    # ---- 场景/道具/画风：从相邻分镜继承（新分镜通常延续前一场景） ----
    prev_location = prev_prompt.get('location') if isinstance(prev_prompt.get('location'), dict) else {}
    inherit_location = prev_location or (
        next_prompt.get('location') if isinstance(next_prompt.get('location'), dict) else {}
    ) or {}
    inherit_props = prev_prompt.get('props') or next_prompt.get('props') or []
    inherit_style = prev_prompt.get('style') or next_prompt.get('style') or ''

    # ---- LLM 生成字段组装（与剧本解析生成分镜一致） ----
    camera_angle = str(shot_data.get('camera_angle') or '').strip()
    shot_type = str(shot_data.get('shot_type') or '').strip()
    camera_movement = str(shot_data.get('camera_movement') or '').strip()
    perspective = _compact_join([camera_angle, shot_type], ' / ')
    scene_desc = _compact_join([
        shot_data.get('opening_frame_description'),
        shot_data.get('scene_detail'),
    ])
    # characters_present 可能带【【】】包裹，卡片展示用纯名字
    character_names = []
    for name in shot_data.get('characters_present') or []:
        cleaned = str(name).replace('【', '').replace('】', '').strip()
        if cleaned and cleaned not in character_names:
            character_names.append(cleaned)
    character_desc = '、'.join(character_names)

    video_prompt = _compact_join([
        shot_data.get('description'),
        shot_data.get('scene_detail'),
        shot_data.get('action'),
        f"镜头运动：{camera_movement}" if camera_movement else None,
    ])

    prompt_payload = {
        'perspective': perspective,
        'style': inherit_style,
        'scene_desc': scene_desc,
        'character_desc': character_desc,
        'location': inherit_location,
        'props': inherit_props,
        'mood': shot_data.get('mood') or '',
        'time_of_day': shot_data.get('time_of_day') or '',
        'weather': shot_data.get('weather') or '',
        'source': {
            'group_id': inherit_group_id,
            'group_name': inherit_group_name,
            'group_type': inherit_group_type,
            'shot_id': shot_data.get('shot_id') or '',
            'smart_insert': True,
        },
    }

    # ---- 插入位置（浮点二分）与标题编号 ----
    existing_scenes = await asyncio.to_thread(
        StoryboardSceneModel.list_by_storyboard, storyboard_id
    )
    title = f"分镜{len(existing_scenes) + 1}"
    if prev_scene_id is not None or next_scene_id is not None:
        sort_order = await _compute_insert_sort(
            StoryboardSceneModel.rebalance, storyboard_id,
            StoryboardSceneModel.get_by_id, prev_scene_id, next_scene_id,
        )
    else:
        max_sort = max([s['sort_order'] for s in existing_scenes], default=-1.0)
        sort_order = max_sort + 1.0

    scene_id = await asyncio.to_thread(
        StoryboardSceneModel.create,
        storyboard_id=storyboard_id,
        sort_order=sort_order,
        title=title,
        duration=max(1, _safe_float(shot_data.get('duration'), 5.0)),
        prompt_json=prompt_payload,
        video_prompt=video_prompt,
        video_type=SceneVideoType.VIDEO,
        video_config_json={
            'shot_type': shot_type,
            'camera_angle': camera_angle,
            'camera_movement': camera_movement,
        },
        difficulty=SceneDifficulty.normalize(shot_data.get('difficulty')),
        act_name=inherit_act_name or None,
        last_modified_user_id=user_id,
    )
    return await asyncio.to_thread(StoryboardSceneModel.get_by_id, scene_id)


def _scene_to_shot_format(scene) -> Dict:
    """将故事板 scene 数据转换为智能插入服务所需的格式"""
    prompt = scene.prompt_json if isinstance(scene.prompt_json, dict) else {}
    video_config = scene.video_config_json if isinstance(scene.video_config_json, dict) else {}
    source = prompt.get('source') if isinstance(prompt.get('source'), dict) else {}
    location = prompt.get('location') if isinstance(prompt.get('location'), dict) else {}
    # characters_present：优先 source 中的角色名，其次从 character_desc 拆分
    characters_present = source.get('characters_present') or []
    if not characters_present and prompt.get('character_desc'):
        characters_present = [n.strip() for n in str(prompt.get('character_desc')).split('、') if n.strip()]
    return {
        'shot_id': str(scene.id),
        'description': prompt.get('scene_desc', '') or scene.title or '',
        'opening_frame_description': prompt.get('scene_desc', ''),
        'action': prompt.get('character_desc', ''),
        'camera_angle': video_config.get('camera_angle', ''),
        'shot_type': video_config.get('shot_type', '') or prompt.get('shot_type', ''),
        'camera_movement': video_config.get('camera_movement', '') or prompt.get('camera_movement', ''),
        'mood': prompt.get('mood', ''),
        'characters_present': characters_present,
        'location_name': location.get('name', ''),
        'dialogue': [],
        'duration': float(scene.duration) if scene.duration else 5,
        'scene_detail': prompt.get('scene_desc', ''),
        'time_of_day': prompt.get('time_of_day', ''),
        'weather': prompt.get('weather', ''),
    }


@router.put('/scene/{scene_id}')
@require_permission("storyboard:update")
async def update_scene(
    request: Request,
    scene_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """更新分镜内容字段（选中指针由 asset/select 接口管理，不在此处）"""
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err

    data = await request.json()
    update_data = {k: v for k, v in data.items() if k in ALLOWED_SCENE_UPDATE_FIELDS}
    update_data['last_modified_user_id'] = user_id
    affected = await asyncio.to_thread(
        StoryboardSceneModel.update, scene_id, **update_data
    )
    return JSONResponse({'success': True, 'affected': affected})


@router.put('/scene/{scene_id}/video-type')
@require_permission("storyboard:update")
async def switch_scene_video_type(
    request: Request,
    scene_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """切换普通视频/对口型模式，并保留已有视频候选。"""
    from services.storyboard_video_type_service import (
        StoryboardVideoTypeConflict,
        StoryboardVideoTypeNotFound,
        StoryboardVideoTypeValidationError,
        switch_storyboard_scene_video_type,
    )

    user_id = get_user_id_from_header(user_id)
    _scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err

    try:
        data = await request.json()
    except Exception:
        data = {}

    target_type = str(data.get('video_type') or '')
    expected_type = str(data.get('expected_video_type') or '')
    try:
        result = await asyncio.to_thread(
            switch_storyboard_scene_video_type,
            scene_id,
            target_type,
            expected_type,
            user_id,
        )
    except StoryboardVideoTypeValidationError as exc:
        return JSONResponse(status_code=400, content={'error': str(exc)})
    except StoryboardVideoTypeConflict as exc:
        return JSONResponse(status_code=409, content={'error': str(exc)})
    except StoryboardVideoTypeNotFound as exc:
        return JSONResponse(status_code=404, content={'error': str(exc)})

    return JSONResponse({'success': True, **result})


@router.delete('/scene/{scene_id}')
@require_permission("storyboard:update")
async def delete_scene(
    request: Request,
    scene_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """删除分镜（CASCADE 删除其对话与资产）"""
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err

    affected = await asyncio.to_thread(StoryboardSceneModel.delete, scene_id)
    return JSONResponse({'success': True, 'affected': affected})


@router.post('/{storyboard_id:int}/scenes/batch-delete')
@require_permission("storyboard:update")
async def batch_delete_scenes(
    request: Request,
    storyboard_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """Atomically delete selected overview scenes."""
    user_id = get_user_id_from_header(user_id)
    storyboard = await asyncio.to_thread(StoryboardModel.get_by_id, storyboard_id)
    if not storyboard:
        return JSONResponse(status_code=404, content={'success': False, 'error': '故事板不存在'})
    ensure_resource_access(storyboard, user_id, Action.EDIT, "故事板")

    data, body_err = await _read_json_object_body(request)
    if body_err:
        return body_err
    try:
        result = await asyncio.to_thread(
            batch_delete_storyboard_scenes,
            storyboard_id,
            data.get('scene_ids'),
        )
    except StoryboardBatchOperationError as exc:
        return JSONResponse(
            status_code=409 if exc.error_code == 'selection_stale' else 400,
            content={
                'success': False,
                'error_code': exc.error_code,
                'error': exc.message,
                'payload': exc.payload,
            },
        )
    return JSONResponse(result)


@router.put('/{storyboard_id:int}/scene/reorder')
@require_permission("storyboard:update")
async def reorder_scenes(
    request: Request,
    storyboard_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """
    移动单个分镜到指定位置（浮点二分）。

    Body: {scene_id, prev_id, next_id}
        prev_id/next_id 为相邻分镜 id；均传 None 表示置顶；只传 prev_id 表示置底。
    """
    user_id = get_user_id_from_header(user_id)
    sb = await asyncio.to_thread(StoryboardModel.get_by_id, storyboard_id)
    if not sb:
        return JSONResponse(status_code=404, content={'error': '故事板不存在'})

    ensure_resource_access(sb, user_id, Action.EDIT, "故事板")

    data = await request.json()
    scene_id = data.get('scene_id')
    if not scene_id:
        return JSONResponse(status_code=400, content={'error': 'scene_id is required'})

    target = await asyncio.to_thread(StoryboardSceneModel.get_by_id, scene_id)
    if not target or target.storyboard_id != storyboard_id:
        return JSONResponse(status_code=400, content={'error': '分镜不属于该故事板'})

    new_sort = await _compute_insert_sort(
        StoryboardSceneModel.rebalance, storyboard_id,
        StoryboardSceneModel.get_by_id,
        data.get('prev_id'), data.get('next_id'),
    )
    await asyncio.to_thread(StoryboardSceneModel.update, scene_id, sort_order=new_sort)
    return JSONResponse({'success': True, 'sort_order': new_sort})


@router.post('/scene/{scene_id}/duplicate')
@require_permission("storyboard:update")
async def duplicate_scene(
    request: Request,
    scene_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """复制分镜（含对话，不含生成资产）"""
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err

    new_id = await asyncio.to_thread(StoryboardSceneModel.duplicate, scene_id)
    if not new_id:
        return JSONResponse(status_code=500, content={'error': '复制失败'})

    new_scene = await asyncio.to_thread(StoryboardSceneModel.get_by_id, new_id)
    return JSONResponse({'success': True, 'scene': new_scene.to_dict()})


# ==================== 分镜内容操作 ====================

@router.put('/scene/{scene_id}/prompt')
@require_permission("storyboard:update")
async def update_scene_prompt(
    request: Request,
    scene_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """更新分镜画面提示词（按 key 原子 JSON_SET patch，storyboard_spatial_prompt_plan.md P4）。

    不再整列写回——整列覆盖会吞掉读取后并发的 3D patch / 底图 / 用户编辑
    （lost update）。调用方载荷仍是合并后的全量 prompt（JSON_SET 逐键写，
    语义等价），但与其他写者并发时互不覆盖。
    冻结校验：three_scene_code 非空（3D 已生成）时 payload 改 spatial_prompt
    → 409 spatial_prompt_frozen（空间由 3D 决定，请到 3D 编辑器调整）。
    """
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err

    data = await request.json()
    prompt_json = data.get('prompt_json')
    if not isinstance(prompt_json, dict) or not prompt_json:
        return JSONResponse(status_code=400, content={'error': 'prompt_json is required'})

    if SpatialPromptConstants.SPATIAL_PROMPT_ENABLED and 'spatial_prompt' in prompt_json:
        current = await asyncio.to_thread(StoryboardSceneModel.get_by_id, scene_id)
        current_prompt = scene_prompt_json_dict(current)
        if str(current_prompt.get('three_scene_code') or '').strip():
            new_value = str(prompt_json.get('spatial_prompt') or '').strip()
            old_value = str(current_prompt.get('spatial_prompt') or '').strip()
            if new_value != old_value:
                return JSONResponse(
                    status_code=409,
                    content={
                        'success': False,
                        'error': '空间由 3D 决定，请到 3D 编辑器调整',
                        'code': 'spatial_prompt_frozen',
                    },
                )

    affected = await asyncio.to_thread(
        StoryboardSceneModel.patch_prompt_json_keys, scene_id,
        prompt_json, last_modified_user_id=user_id,
    )
    return JSONResponse({'success': True, 'affected': affected})


@router.post('/scene/{scene_id}/camera-chat')
@require_permission("storyboard:update")
async def scene_camera_chat(
    request: Request,
    scene_id: int,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """对话改机位：单轮 LLM 参数提取（不落库，前端应用后写回 three_scene_code）。

    输入当前机位（3D 预览重放得到的 cameraInfo）+ 空间对象坐标 + 自然语言指令，
    返回新机位 {eye, target, fov}。three.js 代码是机位唯一真源，保存仍走
    PUT /scene/{scene_id}/prompt，由前端统一 rewrite setCamera 后提交。
    """
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err
    # 3D 空间商业能力门：未注册 Provider 时统一 403（fail-closed，计划任务 5）。
    _gate = _spatial_capability_gate()
    if _gate is not None:
        return _gate


    try:
        data = await request.json()
    except Exception:
        data = {}

    message = str(data.get('message') or '').strip()
    if not message:
        return JSONResponse(status_code=400, content={'success': False, 'error': '指令不能为空'})

    current_camera = data.get('current_camera') or {}
    if not isinstance(current_camera.get('eye'), dict) or not isinstance(current_camera.get('target'), dict):
        return JSONResponse(status_code=400, content={'success': False, 'error': '缺少当前机位数据'})

    entities = data.get('entities')
    if not isinstance(entities, list):
        entities = []

    model = str(data.get('model') or '').strip()
    model_id = data.get('model_id')
    if not model or model_id in (None, ''):
        return JSONResponse(status_code=400, content={'success': False, 'error': '请先选择对话模型'})
    from llm.llm_client_factory import normalize_model_selection_refs
    numeric_model_id, vendor_id = await asyncio.to_thread(
        normalize_model_selection_refs,
        model_id,
        data.get('vendor_id'),
    )

    result = await parse_camera_instruction(
        message,
        current_camera,
        entities=entities,
        model=model,
        vendor_id=vendor_id,
        model_id=numeric_model_id,
        # 剥掉 Bearer 前缀（与 server.py camera-chat、generate-from-script 同口径）：
        # LLM 客户端会自行拼 Bearer 调内部用量/熔断端点，透传原始头会导致双重前缀。
        auth_token=_auth_header_token(auth_token),
    )
    status = 200 if result.get('success') else 502
    return JSONResponse(result, status_code=status)


@router.post('/scene/{scene_id}/three-scene-chat')
@require_permission("storyboard:update")
async def scene_three_scene_chat(
    request: Request,
    scene_id: int,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """对话调整站位/机位：单轮 LLM 提取实体移动补丁 + 可选新机位（不落库）。

    camera-chat 的扩展版：输入当前机位 + 空间对象清单（角色站位/朝向、道具
    落点）+ 自然语言指令（如「让张三站到李四左边」「把黄铜猫眼道具挪到门
    边」），返回结构化补丁 {moves:[{name,kind,x,z,facing?,y?}], camera?,
    reason}。坐标服务端 clamp、实体白名单（只许动清单内实体）。前端应用后
    写回 three_scene_code（moveActor/moveProp/setCamera）。
    """
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err
    # 3D 空间商业能力门：未注册 Provider 时统一 403（fail-closed，计划任务 5）。
    _gate = _spatial_capability_gate()
    if _gate is not None:
        return _gate


    try:
        data = await request.json()
    except Exception:
        data = {}

    message = str((data or {}).get('message') or '').strip()
    if not message:
        return JSONResponse(status_code=400, content={'success': False, 'error': '指令不能为空'})

    entities = (data or {}).get('entities')
    if not isinstance(entities, list):
        entities = []
    current_camera = (data or {}).get('current_camera')
    if not isinstance(current_camera, dict):
        current_camera = None

    model = str((data or {}).get('model') or '').strip()
    model_id = (data or {}).get('model_id')
    if not model or model_id in (None, ''):
        return JSONResponse(status_code=400, content={'success': False, 'error': '请先选择对话模型'})
    from llm.llm_client_factory import normalize_model_selection_refs
    numeric_model_id, vendor_id = await asyncio.to_thread(
        normalize_model_selection_refs,
        model_id,
        (data or {}).get('vendor_id'),
    )

    from services.storyboard_scene_adjust_chat import parse_scene_adjust_instruction
    result = await parse_scene_adjust_instruction(
        message,
        current_camera,
        entities=entities,
        model=model,
        vendor_id=vendor_id,
        model_id=numeric_model_id,
        auth_token=_auth_header_token(auth_token),
        # 3D 场景世界元数据朝向（北/东世界单位向量，前端从 GLB 墙名解析）：
        # 东西南北与 dir compass 以它为准；缺省回退默认轴向
        world_compass=(data or {}).get('world_compass'),
    )
    status = 200 if result.get('success') else 502
    return JSONResponse(result, status_code=status)


@router.post('/scene/{scene_id}/generate-image')
@require_permission("storyboard:generate")
async def generate_scene_image(
    request: Request,
    scene_id: int,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """
    生成分镜图片（首帧/尾帧）。

    数据链路：预扣算力 → 创建 ai_tools（文生图）+ TasksModel(GENERATE_VIDEO) 由 scheduler 处理
    → 插入 storyboard_scene_asset(first_frame/last_frame，延迟选中：不切换选中指针)
    → 前端轮询 task-status（生成中任务经 generating 字段返回；成功后自动切换选中）。
    任务完成后 scheduler 回填 ai_tools.result_url（task-status 优先返回 ai_tools.result_url）。

    Body:
        asset_type: 'first_frame' | 'last_frame'（默认 first_frame）
        prompt: 可选，默认从 scene.prompt_json 组合
        task_type: 可选，ai_tools.type（默认 GPT_IMAGE_2_EDIT）
        ratio / image_size: 可选
    """
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err

    try:
        data = await request.json()
    except Exception:
        data = {}

    asset_type = data.get('asset_type', 'first_frame')
    if asset_type not in VALID_ASSET_TYPES:
        return JSONResponse(status_code=400, content={'error': 'asset_type 必须为 first_frame/last_frame/video'})

    sb = await asyncio.to_thread(StoryboardModel.get_by_id, scene.storyboard_id)
    task_type = data.get('task_type')

    try:
        from services.storyboard_agent_cli_service import StoryboardAgentCliService, StoryboardCliError

        result = await asyncio.to_thread(
            StoryboardAgentCliService().generate_image,
            scene_id,
            user_id,
            auth_token=_normalize_auth_token(auth_token),
            mode=data.get('mode') or 'auto',
            asset_type=asset_type,
            prompt=data.get('prompt') or None,
            source_image=data.get('source_image') or None,
            ratio=data.get('ratio') or (sb.workflow_ratio if sb else None),
            image_size=data.get('image_size') or None,
            count=_safe_int(data.get('count'), 1) or 1,
            task_type=(int(task_type) if task_type not in (None, '') else None),
            preference_surface=MediaGenerationSurface.STORYBOARD_UI,
        )
    except (StoryboardCliError, TypeError, ValueError) as exc:
        if not isinstance(exc, StoryboardCliError):
            return JSONResponse(status_code=400, content={'success': False, 'error': 'task_type 必须为整数'})
        return JSONResponse(status_code=400, content=exc.to_dict())

    return JSONResponse(result)


async def _ensure_glb_anchors_for_plate(scene, user_id, auth_token) -> bool:
    """对面图 ensure 前置补锚点（以世界元数据为准，§30.7.27）：返回是否补上了锚点。

    只对「绑定 GLB 且没有任何一侧锚点」的场景调 VL 推导（其余一次 DB 读即
    返回）；生成后锁定并同步朝向基准。整体超时 GLB_ANCHOR_GENERATE_API_TIMEOUT。
    任何失败只告警、返回 False，对面图按 not_needed/no_reference_yaw 降级。
    """
    from config.constant import GLB_ANCHOR_GENERATE_API_TIMEOUT
    from services.storyboard_spatial.glb_anchor_service import ensure_location_glb_anchors
    from services.storyboard_spatial.scene_plate_job import _location_id, _prompt_dict

    location_id = _location_id(_prompt_dict(scene))
    if not location_id:
        return False
    try:
        result = await asyncio.wait_for(
            ensure_location_glb_anchors(
                location_id, user_id=user_id,
                auth_token=_normalize_auth_token(auth_token),
            ),
            timeout=GLB_ANCHOR_GENERATE_API_TIMEOUT,
        )
    except Exception as exc:
        logger.warning("[scene-plate] 前置补锚点失败 location=%s: %s", location_id, exc)
        return False
    if result.get('status') == 'generated':
        logger.info("[scene-plate] 前置补锚点成功 location=%s", location_id)
        return True
    return False


@router.post('/scene/{scene_id}/scene-plate/ensure')
@require_permission("storyboard:generate")
async def ensure_scene_plate(
    request: Request,
    scene_id: int,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """场景朝向分桶缓存 ensure（生图前置，见 docs/storyboard/scene_plate_angle_cache.md）。

    机位与场景基准同向（|Δyaw| < SCENE_PLATE_DELTA_MIN，现 90°）→ not_needed（沿用默认照片）；
    已有同画幅对面图 → ready 直接复用（每场景每画幅一张，绝不重建）；
    无桶图 → need_build：VLM 补材质描述（location.material_caption 空时生成一次并缓存），
    随后提交空场景图。前端可带 opposite_view_url（对面平视 3D 截图）与
    top_view_url（俯视鸟瞰）；默认场景照片只作材质参考。参考按实际可用项
    注入，缺图或非法 URL 单项降级，只有照片时走纯 t2i。
    返回 submitted+project_id（含 ref_mode），前端轮询 scene-plate/status 等出图落库。

    Body: { ratio?: '16:9', opposite_view_url?: '/upload/...',
    top_view_url?: '/upload/...' }（对面图画幅固定跟场景库口径 16:9，
    前端不再传故事板 workflow_ratio；桶仍按 ratio 分键）。
    """
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err
    # 3D 空间商业能力门：未注册 Provider 时统一 403（fail-closed，计划任务 5）。
    _gate = _spatial_capability_gate()
    if _gate is not None:
        return _gate


    try:
        data = await request.json()
    except Exception:
        data = {}
    ratio = str(data.get('ratio') or '').strip()
    # 参考图（前端 WebGL 渲染上传）。上传接口返回带 host 的绝对 URL，
    # 兼容 /upload/ 相对路径；其余形态（外链/相对非上传路径）一律弃用，
    # service 层再做一次本站路径校验与公网化（edit_image 仅收 http(s)）。
    def _filter_upload_url(raw: Any) -> str:
        text = str(raw or '').strip()
        if text and (
            text.startswith('/upload/')
            or text.startswith(('http://', 'https://'))
        ):
            return text
        return ''

    opposite_view_url = _filter_upload_url(data.get('opposite_view_url'))
    top_view_url = _filter_upload_url(data.get('top_view_url'))

    from services.storyboard_spatial import (
        ensure_scene_plate_phase1,
        ensure_scene_plate_submit,
        save_material_caption,
    )

    try:
        state = await asyncio.to_thread(ensure_scene_plate_phase1, scene_id, ratio)
    except Exception as exc:
        logger.warning("[scene-plate] ensure phase1 失败 scene=%s: %s", scene_id, exc)
        return JSONResponse({'status': 'not_needed', 'reason': 'error'})

    # 以世界元数据为准（§30.7.27）：绑定 GLB 却没有锚点的场景没有朝向基准——
    # 显式请求对面图时先补锚点，补上后重判一次；补不上按 not_needed 返回，不阻断生图。
    if state.get('status') == 'not_needed' and state.get('reason') == 'no_reference_yaw':
        if await _ensure_glb_anchors_for_plate(scene, user_id, auth_token):
            try:
                state = await asyncio.to_thread(ensure_scene_plate_phase1, scene_id, ratio)
            except Exception as exc:
                logger.warning("[scene-plate] ensure phase1 重判失败 scene=%s: %s", scene_id, exc)
                state = {'status': 'not_needed', 'reason': 'error'}

    if state.get('status') in ('not_needed', 'ready'):
        return JSONResponse(state)

    # need_build：材质描述缓存（location.material_caption 为空时 VLM 识图参考照片
    # 生成一次并写库；VL 失败静默跳过，提交阶段用场景代码颜色词简化兜底）
    location_id = int(state.get('location_id') or 0)
    if not state.get('material_caption') and state.get('reference_image'):
        try:
            described = await describe_image(
                str(state.get('reference_image')),
                # 取图不带 user_id：场景照片是共享目录 /upload/location/pic 下的
                # 可信资产（取自场景行），带 user_id 会被限定到该用户的 workflow
                # 目录而报「非法的图片路径」，材质描述静默生成失败（2026-12-19）
                user_id=None,
                purpose='location_material',
            )
            caption = str(described.get('description') or '').strip() if described.get('success') else ''
            if caption:
                await asyncio.to_thread(save_material_caption, location_id, caption)
                state['material_caption'] = caption
        except Exception as exc:
            logger.warning("[scene-plate] 材质描述生成失败 location=%s: %s", location_id, exc)

    try:
        result = await asyncio.to_thread(
            ensure_scene_plate_submit,
            state,
            auth_token=_normalize_auth_token(auth_token),
            opposite_view_url=opposite_view_url,
            top_view_url=top_view_url,
        )
    except Exception as exc:
        logger.warning("[scene-plate] 空场景图提交失败 scene=%s: %s", scene_id, exc)
        return JSONResponse({'status': 'failed', 'error': str(exc)})

    if result.get('status') == 'submitted':
        logger.info(
            "[scene-plate] 空场景图已提交 scene=%s location=%s ratio=%s "
            "project=%s ref_mode=%s",
            scene_id, location_id, result.get('ratio'),
            result.get('project_id'), result.get('ref_mode'),
        )
    return JSONResponse(result)


@router.get('/scene/{scene_id}/scene-plate/status')
@require_permission("storyboard:generate")
async def get_scene_plate_status(
    request: Request,
    scene_id: int,
    project_id: int = QueryParam(...),
    ratio: str = QueryParam(''),
    bucket: Optional[int] = QueryParam(None),
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """轮询空场景图终态；完成即按画幅写回 location.reference_images，标签为「对面」。
    bucket 查询参数已忽略。

    前端拿到 ready 的 url 后写 prompt_json.scene_plate 分镜级缓存；
    failed 时静默降级默认照片，不阻断生图。
    """
    user_id = get_user_id_from_header(user_id)
    _scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err


    # project_id 即 ai_tools.id：轮询终态会触发下载/手性检查/重提交并写回
    # location.reference_images，必须先校验生成任务属主（独立/共享空间语义
    # 统一走 ensure_resource_access），越权在此拦截，绝不进入 service。
    tool = await asyncio.to_thread(AIToolsModel.get_by_id, int(project_id))
    if tool is None:
        return JSONResponse(status_code=404, content={'success': False, 'error': '生成任务不存在'})
    ensure_resource_access(tool, user_id, Action.EDIT, '生成任务')

    from services.storyboard_spatial import scene_plate_status

    try:
        result = await asyncio.to_thread(
            scene_plate_status,
            scene_id,
            int(project_id),
            ratio=ratio,
            bucket=bucket,
        )
    except Exception as exc:
        logger.warning("[scene-plate] status 轮询失败 scene=%s project=%s: %s", scene_id, project_id, exc)
        return JSONResponse({'status': 'failed', 'error': str(exc)})
    return JSONResponse(result)


@router.patch('/location/{location_id}/scene-plate-meta')
@require_permission("location:update")
async def update_scene_plate_meta(
    request: Request,
    location_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """人工读写朝向基准 / 材质描述（reference_yaw / material_caption）。

    Body: { reference_yaw?: number|null, material_caption?: string|null }。
    reference_yaw 是全部桶位的锚点：改写会整体重排桶映射（既有桶图错位），
    调用方需确认场景照片更换后才允许修改。口径为罗盘方位角（0=北=-Z、
    90=东=+X，顺时针，与 compass.azimuth_deg 同口径）；绑定 GLB 的场景没有
    anchor_json 时该值不作为朝向基准（以世界元数据为准）。
    """
    user_id = get_user_id_from_header(user_id)
    # 3D 空间商业能力门：未注册 Provider 时统一 403（fail-closed，计划任务 5）。
    _gate = _spatial_capability_gate()
    if _gate is not None:
        return _gate

    try:
        data = await request.json()
    except Exception:
        data = {}
    if not isinstance(data, dict) or not data:
        return JSONResponse(status_code=400, content={'success': False, 'error': '请求体不能为空'})

    # 白名单挑键：请求体是不可信输入，直接 **data 展开给企业实现——未知键
    # 抛 TypeError 打 500，若实现签名含 force/overwrite 类参数即被调用方注入
    # （2026-12-09 审查修复）。文档声明的 Body 契约只有这两个键。
    payload = {key: data[key] for key in ('reference_yaw', 'material_caption') if key in data}
    if not payload:
        return JSONResponse(
            status_code=400,
            content={'success': False, 'error': '无可更新字段（仅支持 reference_yaw / material_caption）'},
        )

    from services.storyboard_spatial import update_scene_plate_meta as _update_meta

    location = await asyncio.to_thread(LocationModel.get_by_id, int(location_id))
    if location is None:
        return JSONResponse(status_code=404, content={'success': False, 'error': '场景不存在'})
    ensure_resource_access(location, user_id, Action.EDIT, "场景")

    result = await asyncio.to_thread(_update_meta, int(location_id), **payload)
    if not result.get('updated'):
        return JSONResponse(status_code=400, content={'success': False, 'error': result.get('error')})
    return JSONResponse({'success': True, **result})


@router.post('/location/{location_id}/photo-top-view/ensure')
@require_permission("location:update")
async def ensure_location_photo_top_view(
    request: Request,
    location_id: int,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """场景顶视图 ensure（由场景默认照片 AI 生成的俯视图，生图前兜底）。

    幂等三态：
    - ``ready``：已有可用顶视图（源照片未变），直接返回 url；
    - ``generating``：后台正在生成，前端可短轮询，超时放行（后端回退默认照片）；
    - ``missing``：没有 → fire-and-forget 触发一次后台生成并立即返回，**不阻塞**。

    预生成主路径在场景照片落库时已触发（schedule_auto_generate_photo_top_view），
    本端点只是「用户点生图时还没好」的兜底。社区版（无商业 Provider）返回
    ``disabled``，注入侧据此回退默认场景照片。
    """
    user_id = get_user_id_from_header(user_id)
    location = await asyncio.to_thread(LocationModel.get_by_id, int(location_id))
    if location is None:
        return JSONResponse(status_code=404, content={'success': False, 'error': '场景不存在'})
    ensure_resource_access(location, user_id, Action.EDIT, "场景")

    from services.storyboard_spatial import (
        is_photo_topview_inflight,
        photo_topview_state,
        schedule_auto_generate_photo_top_view,
    )

    state = await asyncio.to_thread(photo_topview_state, location)
    if state.get('status') == 'ready':
        return JSONResponse({'success': True, **state})
    if state.get('status') == 'disabled':
        return JSONResponse({'success': True, 'status': 'disabled'})
    if await asyncio.to_thread(is_photo_topview_inflight, int(location_id)):
        return JSONResponse({'success': True, 'status': 'generating'})
    schedule_auto_generate_photo_top_view(
        int(location_id), auth_token=_normalize_auth_token(auth_token)
    )
    return JSONResponse({'success': True, 'status': 'generating'})


@router.post('/location/{location_id}/scene-wide/ensure')
@require_permission("location:update")
async def ensure_location_scene_wide(
    request: Request,
    location_id: int,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
    trigger: bool = True,
):
    """场景宽幅环境参考图 ensure（21:9 球面展开全景风格；生图前兜底）。

    幂等四态：
    - ``ready``：已有可用宽幅图（源照片未变），直接返回 url；
    - ``generating``：后台正在生成（inflight），前端可短轮询，超时放行（本次不加宽幅图）；
    - ``disabled``：开关关闭或社区版（无商业 Provider）；
    - ``missing``：当前无可用图且后台未在生成。仅 ``trigger=true``（默认，首次触发）
      时 fire-and-forget 后台生成一次并立即返回 ``generating``；``trigger=false``
      （前端短轮询）只读返回 ``missing``，绝不重复下单。前端轮询据此提前放行，
      避免失败后空等满超时或每次轮询重复扣费。不阻塞 Web 请求。
    """
    user_id = get_user_id_from_header(user_id)
    location = await asyncio.to_thread(LocationModel.get_by_id, int(location_id))
    if location is None:
        return JSONResponse(status_code=404, content={'success': False, 'error': '场景不存在'})
    ensure_resource_access(location, user_id, Action.EDIT, "场景")

    from services.storyboard_spatial import (
        is_scene_wide_inflight,
        scene_wide_state,
        schedule_auto_generate_scene_wide,
    )

    state = await asyncio.to_thread(scene_wide_state, location)
    if state.get('status') == 'ready':
        return JSONResponse({'success': True, **state})
    if state.get('status') == 'disabled':
        return JSONResponse({'success': True, 'status': 'disabled'})
    if await asyncio.to_thread(is_scene_wide_inflight, int(location_id)):
        return JSONResponse({'success': True, 'status': 'generating'})
    if not trigger:
        # 轮询只读：后台未在跑（失败/预检跳过）时如实返回 missing，不重复触发生成
        return JSONResponse({'success': True, 'status': 'missing'})
    schedule_auto_generate_scene_wide(
        int(location_id), auth_token=_normalize_auth_token(auth_token)
    )
    return JSONResponse({'success': True, 'status': 'generating'})


@router.post('/scene/{scene_id}/supplement-three-scene')
@require_permission("storyboard:generate")
async def supplement_scene_three_scene(
    request: Request,
    scene_id: int,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """为单个既有分镜补建 3D 空间代码（three_scene_code）。

    补全分镜图前的 3D 覆盖检测：效果模式拆分（「生成3D空间」）漏写 3D 代码的
    分镜，在生成图片前按需补建（复用拆分同一套生成契约与守卫链），补建后该镜
    走 3D 单镜直出。分镜已有代码时幂等返回 reused=True；故事板未开启 3D
    （全板无代码）返回 409 three_not_enabled。

    Body（均可选）：{ model, model_id, vendor_id }——缺省按故事板
    config_json.selectedScriptSplitLlmModel → 服务端默认拆分模型解析。
    """
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err
    # 3D 空间商业能力门：未注册 Provider 时统一 403（fail-closed，计划任务 5）。
    _gate = _spatial_capability_gate()
    if _gate is not None:
        return _gate


    try:
        data = await request.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}

    from services.storyboard_spatial.exceptions import ShotThreeSceneGenerateError
    from services.storyboard_spatial import supplement_scene_three_scene as _supplement

    try:
        result = await _supplement(
            scene_id,
            auth_token=_normalize_auth_token(auth_token),
            user_id=user_id,
            model=data.get('model'),
            model_id=data.get('model_id'),
            vendor_id=data.get('vendor_id'),
        )
    except ShotThreeSceneGenerateError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={'success': False, 'error_code': exc.code, 'error': str(exc)},
        )
    except Exception as exc:
        logger.warning("[three-supplement] 补建失败 scene=%s: %s", scene_id, exc)
        return JSONResponse(
            status_code=500,
            content={'success': False, 'error_code': 'generate_failed', 'error': str(exc)},
        )
    return JSONResponse({'success': True, **result})


@router.post('/scene/{scene_id}/regenerate-three-scene')
@require_permission("storyboard:generate")
async def regenerate_scene_three_scene(
    request: Request,
    scene_id: int,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """重新生成本镜 3D 场景代码（three_scene_code，force 覆盖既有代码）。

    3D 预览弹窗「重新生成 3D 场景」按钮：本镜画面描述/布景世界/链式上下文
    不变，重跑补建同一套生成契约 + 守卫链（碰撞/取景/槽位锚定），覆盖落库
    并同步刷新 three_scene_code_initial（重新生成是换基准）。同镜幂等保护：
    与 supplement 共用服务，force=True 跳过 reused 短路。

    Body（均可选）：{ model, model_id, vendor_id }——缺省按故事板
    config_json.selectedScriptSplitLlmModel → 服务端默认拆分模型解析。
    """
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err
    # 3D 空间商业能力门：未注册 Provider 时统一 403（fail-closed，计划任务 5）。
    _gate = _spatial_capability_gate()
    if _gate is not None:
        return _gate


    try:
        data = await request.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}

    from services.storyboard_spatial.exceptions import ShotThreeSceneGenerateError
    from services.storyboard_spatial import supplement_scene_three_scene as _supplement

    try:
        result = await _supplement(
            scene_id,
            auth_token=_normalize_auth_token(auth_token),
            user_id=user_id,
            model=data.get('model'),
            model_id=data.get('model_id'),
            vendor_id=data.get('vendor_id'),
            force=True,
        )
    except ShotThreeSceneGenerateError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={'success': False, 'error_code': exc.code, 'error': str(exc)},
        )
    except Exception as exc:
        logger.warning("[three-supplement] 重新生成失败 scene=%s: %s", scene_id, exc)
        return JSONResponse(
            status_code=500,
            content={'success': False, 'error_code': 'generate_failed', 'error': str(exc)},
        )
    return JSONResponse({'success': True, **result})


@router.post('/scene/{scene_id}/generate-video')
@require_permission("storyboard:generate")
async def generate_scene_video(
    request: Request,
    scene_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """
    生成分镜视频（按 scene.video_type：图生视频 / 参考生视频 / 对口型 MiniMax H3）。

    - 首尾帧（image_mode=first_last_frame，默认）：需已选中首帧图片。
    - 全能参考（image_mode=multi_reference）：不强制首帧，自动收集角色/场景/道具
      参考图；无任何参考图时回退文生视频。
    - 对口型（digital_human）：**必须先有成片配音**；固定 MiniMax H3 数字人
      （image=选中首帧，audio=TTS 说话音频，prompt=动作描述，
      duration clamp 4–10s，resolution→max_edge）。

    Body:
        task_type: 可选；图生/参考生用；对口型固定 MiniMax H3（忽略其他）
        image_mode: first_last_frame | multi_reference | first_last_with_ref
        reference_image_urls: 可选，用户媒体槽额外上传的参考图
        prompt / duration / ratio / character_id / resolution / clip_to_audio_duration
    """
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err

    try:
        data = await request.json()
    except Exception:
        data = {}

    video_type = scene.video_type or SceneVideoType.VIDEO
    is_digital_human = (video_type == SceneVideoType.DIGITAL_HUMAN)

    if is_digital_human:
        from services.storyboard_digital_human_service import (
            StoryboardDigitalHumanError,
            compute_digital_human_power,
            orchestrate_digital_human_generation,
            submit_digital_human_plan,
        )

        character_id = data.get('character_id')
        if character_id is not None:
            try:
                character_id = int(character_id)
            except (TypeError, ValueError):
                character_id = None

        resolution = data.get('resolution')
        # 统一编排：解析对白 → 加载 TTS → 探测时长 → MiniMax 计划 → 准备音频。
        # 忽略调用方传入的 prompt/duration/ratio（以服务端规划为准）；resolution 用于 max_edge。
        try:
            plan, _segments, _scene, _sb = await asyncio.to_thread(
                orchestrate_digital_human_generation,
                scene_id,
                character_id=character_id,
                resolution=resolution,
            )
        except StoryboardDigitalHumanError as exc:
            return JSONResponse(status_code=exc.status_code, content=exc.to_dict())

        # 记录 video_config_json 快照
        config = UnifiedConfigRegistry.get_by_id(plan.task_type)
        clip_to_audio_duration = bool(data.get('clip_to_audio_duration', True))
        snapshot = {
            'task_id': plan.task_type,
            'model_key': getattr(config, 'key', None) if config else None,
            'digital_human_model': plan.model,
            'routing_reason': plan.routing_reason,
            'speech_duration': plan.speech_duration,
            'video_duration': int(plan.billable_duration),
            'duration_clamp_reason': plan.duration_clamp_reason,
            'ratio': plan.ratio,
            'resolution': plan.resolution,
            'max_edge': plan.max_edge,
            'clip_to_audio_duration': clip_to_audio_duration,
            'updated_at': __import__('datetime').datetime.utcnow().isoformat() + 'Z',
        }
        existing_vcfg = getattr(scene, 'video_config_json', None)
        merged_vcfg = _merge_scene_video_config_json(existing_vcfg, snapshot)
        try:
            await asyncio.to_thread(
                StoryboardSceneModel.update,
                scene_id,
                video_config_json=merged_vcfg,
                last_modified_user_id=user_id,
            )
        except Exception as e:
            logger.warning(f"Failed to persist video_config_json on generate-video scene {scene_id}: {e}")

        # 先规划后扣费：按 MiniMax 时长档位计算算力
        computing_power = compute_digital_human_power(plan)
        transaction_id = str(uuid.uuid4())
        ok, msg = await _deduct_computing_power(request, computing_power, transaction_id)
        if not ok:
            return JSONResponse(status_code=400, content={'error': msg or '算力不足或扣费失败'})

        try:
            result = await asyncio.to_thread(
                submit_digital_human_plan,
                plan,
                scene_id=scene_id,
                user_id=user_id,
                transaction_id=transaction_id,
                computing_power=computing_power,
                clip_to_audio_duration=clip_to_audio_duration,
                resolution=resolution,
            )
        except StoryboardDigitalHumanError as exc:
            return JSONResponse(status_code=exc.status_code, content=exc.to_dict())
        return JSONResponse(result)

    # 图生视频 / 参考生视频
    requested_task_type = data.get('task_type')
    # 类型 50（首帧参考混合）已硬禁用且不再创建：混合实现方挂在类型 37 参考生下，
    # 由兼容探测自动选择。旧客户端即使传了 50 也按未指定处理（走下拉/偏好解析）。
    try:
        if requested_task_type is not None and int(requested_task_type) == int(
            TaskTypeId.MINIMAX_H3_KEYFRAME_REF_TO_VIDEO
        ):
            requested_task_type = None
    except (TypeError, ValueError):
        pass
    audio_path = None
    image_mode = str(data.get('image_mode') or ImageMode.FIRST_LAST_FRAME).strip().lower()
    if image_mode not in (
        ImageMode.FIRST_LAST_FRAME,
        ImageMode.MULTI_REFERENCE,
        ImageMode.FIRST_LAST_WITH_REF,
    ):
        image_mode = ImageMode.FIRST_LAST_FRAME
    raw_extra_refs = data.get('reference_image_urls') or []
    if isinstance(raw_extra_refs, str):
        extra_ref_urls = [part.strip() for part in raw_extra_refs.split(',') if part.strip()]
    elif isinstance(raw_extra_refs, list):
        extra_ref_urls = [str(url).strip() for url in raw_extra_refs if str(url).strip()]
    else:
        extra_ref_urls = []

    # 首尾帧槽位字段由新前端显式提交；字段存在但为空表示用户主动移除该槽。
    has_frame_first, explicit_first = read_explicit_frame_url(data, 'frame_first_url')
    has_frame_last, explicit_last = read_explicit_frame_url(data, 'frame_last_url')

    from services.storyboard_agent_cli_service import StoryboardAgentCliService, StoryboardCliError
    cli = StoryboardAgentCliService()
    image_path = None
    reference_images_json = None
    collected_urls: List[str] = []
    legend_items: List[Dict[str, Any]] = []
    # multi_reference / first_last_with_ref 分支才会加载；音色注入按此判断角色上下文可用性
    scene_characters_ctx: Optional[Dict[str, Any]] = None

    if image_mode == ImageMode.FIRST_LAST_FRAME:
        # 优先级：显式槽位字段 > 旧客户端 ordered reference_image_urls > 分镜已选首帧。
        # 这样助手内刚上传、尚未写回 scene.selected_first_frame_id 的图片也能直接生成。
        if has_frame_first:
            image_path = explicit_first
        elif extra_ref_urls:
            image_path = extra_ref_urls[0]
        else:
            if not scene.selected_first_frame_id:
                return JSONResponse(status_code=400, content={'error': '请先生成并选中首帧图片'})
            ff = await asyncio.to_thread(StoryboardSceneAssetModel.get_by_id, scene.selected_first_frame_id)
            if not ff:
                return JSONResponse(status_code=400, content={'error': '首帧图片尚未生成完成'})
            # asset.result_url 是冗余字段，宫格拆分等场景下可能为 NULL；
            # 与 assets 接口一致，用 ai_tool.result_url 兜底（前端显示首帧也靠此兜底）。
            image_path = ff.result_url
            if not image_path and ff.ai_tool_id:
                ff_tool = await asyncio.to_thread(AIToolsModel.get_by_id, ff.ai_tool_id)
                if ff_tool and ff_tool.result_url:
                    image_path = ff_tool.result_url
        if not image_path:
            return JSONResponse(status_code=400, content={'error': '首帧图片尚未生成完成'})

        frame_urls = [image_path]
        if has_frame_last:
            last_frame_url = explicit_last
        elif len(extra_ref_urls) > 1:
            last_frame_url = extra_ref_urls[1]
        else:
            last_frame_url = ''
        if last_frame_url:
            frame_urls.append(last_frame_url)
        image_path = ','.join(frame_urls)
        collected_urls = frame_urls
    else:
        try:
            context = await asyncio.to_thread(cli.scene_context, scene_id, user_id)
            scene_characters_ctx = context
            collected_urls, legend_items = cli._collect_video_reference_bundle(
                context, image_mode, extra_urls=extra_ref_urls,
            )
        except StoryboardCliError as exc:
            return JSONResponse(status_code=400, content=exc.to_dict())
        if collected_urls:
            reference_images_json = json.dumps(collected_urls, ensure_ascii=False)

    prompt = data.get('prompt') or scene.video_prompt or ''
    sb = await asyncio.to_thread(StoryboardModel.get_by_id, scene.storyboard_id)
    ratio = data.get('ratio') or (sb.workflow_ratio if sb else None)

    # 时长兜底刷新：TTS 完成回写 scene.duration 是 best-effort 联动，存在「音频已生成
    # 但 duration 仍是剧本拆分阶段 LLM 估算的整数秒」的窗口。视频生成据此量化时长，
    # 若拿到估算整数（如 5s）而真实音频更长（如 7.4s），会导致视频短于音频。
    # 这里在量化前主动尝试用真实音频时长刷新：全部完成则覆盖，否则保持原值（best-effort）。
    try:
        refreshed = await recalc_scene_duration_if_all_completed(scene_id)
        if refreshed is not None:
            scene = await asyncio.to_thread(StoryboardSceneModel.get_by_id, scene_id)
    except Exception as e:
        logger.warning(f"generate_scene_video: scene={scene_id} 兜底刷新 duration 失败: {e}")

    will_apply_mentions = (
        image_mode == ImageMode.MULTI_REFERENCE and prompt_has_frame_mention(prompt)
    )
    # 缺图必须在扣费和建任务之前拒绝，不能落到文生视频。
    mention_task_id = requested_task_type
    generation_snapshot = None
    if will_apply_mentions and mention_task_id in (None, ''):
        try:
            generation_snapshot = await asyncio.to_thread(
                _resolve_storyboard_generation_snapshot_sync,
                sb,
                user_id=user_id,
                media_type=MediaGenerationType.VIDEO,
                mode=MediaGenerationMode.REFERENCE_TO_VIDEO,
                explicit_task_id=None,
                profile_values={
                    'ratio': ratio,
                    'image_mode': image_mode,
                    'enable_face_mask': _coerce_enable_face_mask(data.get('enable_face_mask')),
                },
            )
        except (MediaGenerationPreferenceError, TypeError, ValueError) as exc:
            error = exc.to_dict() if isinstance(exc, MediaGenerationPreferenceError) else 'task_type 必须为整数'
            return JSONResponse(status_code=400, content={'success': False, 'error': error})
        mention_task_id = generation_snapshot.get('task_id')

    if will_apply_mentions:
        def _apply_frame_mentions():
            frame_kwargs = {}
            if has_frame_first:
                frame_kwargs['frame_first_url'] = explicit_first
            if has_frame_last:
                frame_kwargs['frame_last_url'] = explicit_last
            return cli.apply_collected_frame_mentions(
                prompt=prompt,
                urls=collected_urls,
                items=legend_items,
                image_mode=image_mode,
                context=scene_characters_ctx or {},
                task_id=mention_task_id,
                **frame_kwargs,
            )

        try:
            prompt, collected_urls, legend_items = await asyncio.to_thread(_apply_frame_mentions)
        except StoryboardCliError as exc:
            return JSONResponse(status_code=400, content=exc.to_dict())
        reference_images_json = (
            json.dumps(collected_urls, ensure_ascii=False) if collected_urls else None
        )

    # 实现方由下方扣费前的统一解析（偏好 → 排序 → 默认）确定：类型 37 默认即
    # 首帧参考混合实现方（排序首位），点名与否只影响优化变体分派，不再
    # 需要提交期探测/裁图（混合 webapp 六槽全容量接收）。

    if image_mode in (ImageMode.MULTI_REFERENCE, ImageMode.FIRST_LAST_WITH_REF):
        if collected_urls and legend_items:
            prompt = cli._append_reference_prompt_suffix(prompt, legend_items)
        prompt = append_storyboard_visual_suffix(
            prompt,
            style=getattr(sb, 'style', None) if sb else None,
        )

    if collected_urls:
        media_mode = (
            MediaGenerationMode.IMAGE_TO_VIDEO
            if image_mode == ImageMode.FIRST_LAST_FRAME
            else MediaGenerationMode.REFERENCE_TO_VIDEO
        )
        snapshot_task_id = requested_task_type
        snapshot_image_mode = image_mode
    else:
        if will_apply_mentions:
            return JSONResponse(status_code=400, content={
                'success': False,
                'error_code': 'frame_mention_missing',
                'error': '视频提示词点名了首尾帧，但没有可用图片',
            })
        media_mode = MediaGenerationMode.TEXT_TO_VIDEO
        snapshot_task_id = None
        snapshot_image_mode = None
    if generation_snapshot is None:
        try:
            generation_snapshot = await asyncio.to_thread(
                _resolve_storyboard_generation_snapshot_sync,
                sb,
                user_id=user_id,
                media_type=MediaGenerationType.VIDEO,
                mode=media_mode,
                explicit_task_id=(
                    int(snapshot_task_id)
                    if snapshot_task_id not in (None, '')
                    else None
                ),
                profile_values={
                    'ratio': ratio,
                    'image_mode': snapshot_image_mode,
                    'enable_face_mask': _coerce_enable_face_mask(data.get('enable_face_mask')),
                },
            )
        except (MediaGenerationPreferenceError, TypeError, ValueError) as exc:
            error = exc.to_dict() if isinstance(exc, MediaGenerationPreferenceError) else 'task_type 必须为整数'
            return JSONResponse(status_code=400, content={'success': False, 'error': error})
    dropdown_task_id = int(generation_snapshot['task_id'])
    dropdown_config = UnifiedConfigRegistry.get_by_id(dropdown_task_id)
    task_type = dropdown_task_id
    config = dropdown_config
    supported_durations = await _get_effective_video_duration_options(config, user_id)

    # 角色音色注入（参考生 + 模型 supports_voice_input）：把角色 default_voice 克隆源
    # 音频并入参考音频通道（驱动自动上传 CDN / LoadAudio），提示词追加音色说明。
    # 不支持的模型（grok 等）collect 返回空，行为不变。在 generation_snapshot 解析后
    # 注入，不扰动 IMAGE_TO_VIDEO / REFERENCE_TO_VIDEO 模式判定；参考图全空回退
    # 文生视频（media_mode=TEXT_TO_VIDEO）时不注入。
    # H3 家族（KFRef 混合 + 参考生）无对白镜头（原文无引号台词）不注入：音色参考
    # 必须绑台词，没有台词时连上的语音会被上游拒绝（「无法识别的说话内容」）或被
    # 当成成片声音，「保持相同音色」说明也不进优化原文；两类驱动侧另有同一口径兜底。
    h3_no_dialogue_skip_voice = (
        task_type == int(TaskTypeId.MINIMAX_H3_REFERENCE_TO_VIDEO)
        and not has_quoted_dialogue(prompt)
    )
    # H3（参考生/首帧参考混合）有台词镜头按说话人过滤：只注入开口说话角色的音色。
    # 不说话角色的音色上传后在提示词里没有声明目标，H3 会把它错误配对给画面
    # 可见人物或混入成片人声（单人近景镜头串音色，线上分镜 2 事故）。
    speaking_voice_ids = None
    if task_type == int(TaskTypeId.MINIMAX_H3_REFERENCE_TO_VIDEO):
        _speaking = extract_speaking_character_ids((scene_characters_ctx or {}).get('dialogues'))
        if _speaking:
            speaking_voice_ids = _speaking
        # 对话记录为空时不过滤：无对白镜头已由 h3_no_dialogue_skip_voice 拦截
    if (
        scene_characters_ctx is not None
        and collected_urls
        and not h3_no_dialogue_skip_voice
    ):
        voice_items, _ = collect_character_voice_references(
            supports_voice_input=bool(getattr(config, 'supports_voice_input', False)),
            characters=scene_characters_ctx.get('characters'),
            image_mode=image_mode,
            existing_audio_urls=audio_path,
            speaking_character_ids=speaking_voice_ids,
        )
        if voice_items:
            audio_path = ','.join([item['url'] for item in voice_items])
            prompt = append_voice_reference_note(prompt, voice_items)

    # MiniMax H3 系列（KFRef/Ref2VA/I2VA/FL2VA）注入角色声学音色指纹
    # （character.voice_desc）：H3 的参考音频只是弱微调，音色一致性主要靠文字指纹
    # 由提示词优化渲染成说话角色的声音描述（见 docs/storyboard/storyboard_reference_to_video.md）。
    # 纯文本注入不占音频槽，仅 H3 任务生效，其他模型零变化。首帧链路
    # （first_last_frame 模式）不加载 scene_characters_ctx，为指纹按需补加载一次。
    # KFRef 无对白镜头与音色注入同口径跳过：音色说明会诱导模型给无对白镜头配音。
    from task.pipeline_processor import PipelineProcessor
    if PipelineProcessor.needs_h3_atomic_param_prepare(task_type):
        if scene_characters_ctx is None:
            try:
                scene_characters_ctx = await asyncio.to_thread(
                    cli.scene_context, scene_id, user_id
                )
            except StoryboardCliError:
                scene_characters_ctx = None
        if scene_characters_ctx is not None and not h3_no_dialogue_skip_voice:
            prompt = append_voice_casting_note(
                prompt,
                build_voice_casting_note(scene_characters_ctx.get('characters')),
            )

    duration_mode = data.get('duration_mode', data.get('duration', 'auto'))
    video_duration = _resolve_storyboard_video_duration_seconds(
        scene.duration,
        supported_durations,
        duration_mode=duration_mode,
        explicit_duration=data.get('duration'),
    )
    res_opts, default_res = _video_resolution_options_from_task(config) if config else ([], None)
    allowed_res = {str(o.get('value')) for o in res_opts if o.get('value')}
    raw_res = data.get('resolution')
    if raw_res and str(raw_res) in allowed_res:
        video_resolution = str(raw_res)
    elif default_res:
        video_resolution = str(default_res)
    else:
        video_resolution = None
    # 有效人脸遮盖：商业版 + Seedance 2.0 系列 + 用户勾选
    requested_face_mask = _coerce_enable_face_mask(data.get('enable_face_mask'))
    effective_face_mask = bool(
        requested_face_mask
        and not Edition.is_community()
        and getattr(config, 'key', None) in SEEDANCE_FACE_MASK_DRIVER_KEYS
    )
    generation_snapshot.update({
        'ratio': ratio,
        'duration_seconds': video_duration,
        'resolution': video_resolution,
        'image_mode': snapshot_image_mode,
        'enable_face_mask': effective_face_mask,
    })
    clip_to_audio_duration = bool(data.get('clip_to_audio_duration', True))
    try:
        audio_duration = float(scene.duration) if scene.duration is not None else None
    except (TypeError, ValueError):
        audio_duration = None
    snapshot = {
        'task_id': int(dropdown_task_id) if dropdown_task_id is not None else None,
        'model_key': getattr(dropdown_config, 'key', None) if dropdown_config else None,
        'duration_mode': 'auto' if str(duration_mode).lower() == 'auto' else duration_mode,
        'duration_seconds': video_duration,
        'resolution': video_resolution,
        'clip_to_audio_duration': clip_to_audio_duration,
        'audio_duration': audio_duration,
        'enable_face_mask': effective_face_mask,
        'updated_at': __import__('datetime').datetime.utcnow().isoformat() + 'Z',
    }
    existing_vcfg = getattr(scene, 'video_config_json', None)
    merged_vcfg = _merge_scene_video_config_json(existing_vcfg, snapshot)
    try:
        await asyncio.to_thread(
            StoryboardSceneModel.update,
            scene_id,
            video_config_json=merged_vcfg,
            last_modified_user_id=user_id,
        )
    except Exception as e:
        logger.warning(f"Failed to persist video_config_json on generate-video scene {scene_id}: {e}")

    # 解析实现方（真人素材模式由驱动侧按 human_asset_mode 分派，此处只取 impl_id，
    # 不再注入 human_review 标记——重试切换实现方后按新实现方模式现场重算）。
    # ⚠️ 必须在扣费之前解析：扣费按实际执行实现方的算力表查值——此前漏传
    # implementation 会回退任务默认实现方（RunningHub）的表，用户切到 AutoDL/晨羽
    # 时被按 RunningHub 价扣费（多扣，事故 ai_tools 13452：AutoDL 4s 应扣 5 实扣 12）
    impl_id = 0
    actual_impl_name = None
    resolve_error = None
    try:
        from task.visual_drivers import VideoDriverFactory
        from config.unified_config import get_implementation_id
        # 实现方统一按（偏好 → 排序 → 默认）解析。失败原因由同一次调用返回，
        # 不在返回后再读类变量（别的请求会把它覆盖）。扣费=执行（事故 13452）
        actual_impl_name, resolve_error = VideoDriverFactory.resolve_implementation_for_user(
            task_type, user_id,
        )
        if actual_impl_name:
            impl_id = get_implementation_id(actual_impl_name) or 0
    except Exception as e:
        logger.warning(f"Failed to resolve video implementation for face mask: {e}")

    # 解析失败快速终止（不扣费不建任务）：返回 None 意味着没有可用实现方或固定
    # 实现方不可用。此前静默继续会按任务默认实现方（RunningHub 参考生）的表扣费、
    # 建行 implementation=0，执行时重新解析可能与扣费实现方不一致（提交时瞬时
    # 故障、执行时恢复且偏好指向异价实现方时多扣/漏扣）；固定偏好不可用时也须与
    # /api/ai-app-run-image 端点同为固定语义（不静默换供应商），两入口行为一致。
    if not actual_impl_name:
        resolve_error = resolve_error or {}
        return JSONResponse(
            status_code=400,
            content={
                'success': False,
                'error': str(
                    resolve_error.get('message')
                    or '没有可用的视频实现方，请稍后重试或联系管理员'
                ),
            },
        )

    # 预扣口径与估价接口/结算一致：时长档位基价 × 分辨率/图模式修饰符（向上取整），
    # 按实际执行实现方查表（与下方 impl_id 同源，扣费=执行）
    power_context = {}
    if snapshot_image_mode:
        power_context['image_mode'] = snapshot_image_mode
    if video_resolution:
        power_context['resolution'] = video_resolution
    computing_power = config.get_computing_power(
        duration=video_duration,
        implementation=actual_impl_name or None,
        context=power_context,
    ) if config else 0
    transaction_id = str(uuid.uuid4())
    ok, msg = await _deduct_computing_power(request, computing_power, transaction_id)
    if not ok:
        return JSONResponse(status_code=400, content={'error': msg or '算力不足或扣费失败'})

    needs_prompt_optimize = False
    try:
        from task.pipeline_processor import PipelineProcessor
        needs_prompt_optimize = PipelineProcessor.needs_prompt_optimize_atomic_param_prepare(task_type)
    except Exception as e:
        logger.warning(f"Failed to check prompt optimize param prepare for task {task_type}: {e}")

    need_pipeline_steps = _storyboard_needs_face_mask_pipeline(
        task_type=task_type,
        enable_face_mask=effective_face_mask,
        has_image_input=bool(image_path or collected_urls),
        user_id=user_id,
    ) or needs_prompt_optimize

    # 透传用户在该故事板选的对话模型，供 H3/可灵提示词优化在默认模型未配置时回退。
    h3_chat_model = None
    h3_chat_vendor_id = None
    if needs_prompt_optimize and sb:
        try:
            from task.pipeline_drivers.h3_prompt_optimize_util import parse_storyboard_dialogue_model
            _parsed_chat = parse_storyboard_dialogue_model(getattr(sb, 'config_json', None))
            if _parsed_chat:
                h3_chat_model, h3_chat_vendor_id = _parsed_chat
        except Exception as e:
            logger.warning(f"Failed to parse storyboard dialogue model for h3 optimize: {e}")

    extra_payload = {
        'video_type': video_type,
        'source': 'storyboard',
        'clip_to_audio_duration': clip_to_audio_duration,
        'generation_snapshot': generation_snapshot,
        'enable_face_mask': effective_face_mask,
    }
    # 人脸遮盖白名单：参考图（角色/场景/道具/画风/上传图）中只有角色参考图
    # 参与本地人脸遮盖。legend_items 与 reference_images 同源（去重保序对齐），
    # 取 source_type=character 的 URL 子集；空列表表示当前分镜没有角色参考图，
    # 同样写入（明确声明全部参考图都无需遮盖）。
    if legend_items:
        extra_payload[FaceMaskPromptConstants.REFERENCE_URLS_WHITELIST_EXTRA_CONFIG_KEY] = [
            str(item.get('url') or '').strip()
            for item in legend_items
            if item.get('source_type') == 'character' and str(item.get('url') or '').strip()
        ]
    if snapshot_image_mode:
        extra_payload[IMAGE_MODE_EXTRA_CONFIG_KEY] = snapshot_image_mode
    if video_resolution:
        extra_payload['resolution'] = video_resolution
    # KFRef 优化步骤的说话人绑定原料：分镜画面构成（生成分镜图所用提示词，
    # 含人物站位/外观）。multi_reference 分支才会加载 scene_characters_ctx，
    # 与首帧参考混合实现方的 image_mode 前置一致；批量/画布链路不携带时优化自动降级。
    if (
        actual_impl_name == DriverImplementation.MINIMAX_H3_KEYFRAME_REF_RUNNINGHUB_V1
        and scene_characters_ctx is not None
    ):
        _image_prompt_note = str(scene_characters_ctx.get('image_prompt') or '').strip()
        if _image_prompt_note:
            extra_payload['image_prompt_note'] = _image_prompt_note[
                :H3_KFREF_IMAGE_PROMPT_NOTE_MAX_CHARS
            ]
    extra_config = json.dumps(extra_payload, ensure_ascii=False)

    create_kwargs = dict(
        prompt=prompt,
        user_id=user_id,
        type=task_type,
        image_path=image_path,
        audio_path=audio_path,
        duration=video_duration,
        ratio=ratio,
        transaction_id=transaction_id,
        extra_config=extra_config,
        implementation=impl_id,
        reference_images=reference_images_json,
    )
    if need_pipeline_steps:
        ai_tool_id = await asyncio.to_thread(
            AIToolsModel.create_with_pipeline_steps,
            status=AI_TOOL_STATUS_WAITING_PARAM_PREPARE,
            h3_chat_model=h3_chat_model,
            h3_chat_vendor_id=h3_chat_vendor_id,
            **create_kwargs,
        )
    else:
        # 普通任务：直接 PENDING 立即入队，不进 WAITING_PARAM_PREPARE。
        ai_tool_id = await asyncio.to_thread(
            AIToolsModel.create,
            status=AI_TOOL_STATUS_PENDING,
            **create_kwargs,
        )
    await asyncio.to_thread(
        TasksModel.create,
        task_type=TASK_TYPE_GENERATE_VIDEO, task_id=ai_tool_id, status=TASK_STATUS_QUEUED,
    )

    asset_id = await asyncio.to_thread(
        StoryboardSceneAssetModel.create,
        scene_id=scene_id, asset_type='video', ai_tool_id=ai_tool_id,
    )
    # 延迟选中：生成成功前不切换选中视频（否则生成期间导出/再生成会读到空资产，
    # 失败导致原视频落空）；选中在轮询 task-status 检测到成功后自动切换。
    await asyncio.to_thread(StoryboardSceneModel.update, scene_id, last_modified_user_id=user_id)

    return JSONResponse({
        'success': True,
        'ai_tool_id': ai_tool_id,
        'asset_id': asset_id,
        'video_type': video_type,
        'computing_power': computing_power,
        'status': 'submitted',
    })


@router.post('/scene/{scene_id}/estimate-video-power')
@require_permission("storyboard:view")
async def estimate_scene_video_power(
    request: Request,
    scene_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """单分镜视频生成预计算力（提交前左下角预估行）。

    口径与扣费一致：时长档位基价 × 修饰符（分辨率/图模式，DB 可热更新）向上取整，
    即 get_computing_power_for_task(context={resolution, image_mode})——前端不复刻
    倍率表，一律经本接口取值。纯只读，不写偏好不建任务。

    Body:
        task_type: 视频模型 task_id（普通视频必传）
        duration_mode: 'auto' | 数字时长档（默认 auto，与提交同参）
        resolution: '480P'/'720P'/...（缺省取模型默认，与 generate-video 同规则）
        image_mode: 首尾帧/多参考（缺省 first_last_frame）
    """
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.VIEW)
    if err:
        return err

    try:
        data = await request.json()
    except Exception:
        data = {}

    video_type = scene.video_type or SceneVideoType.VIDEO
    if video_type == SceneVideoType.DIGITAL_HUMAN:
        # 对口型：与 generate-video 相同的服务端规划（只读），按 plan 精确计价
        from services.storyboard_digital_human_service import (
            StoryboardDigitalHumanError,
            compute_digital_human_power,
            orchestrate_digital_human_generation,
        )
        try:
            plan, _segments, _scene, _sb = await asyncio.to_thread(
                orchestrate_digital_human_generation,
                scene_id,
                resolution=data.get('resolution'),
            )
        except StoryboardDigitalHumanError as exc:
            return JSONResponse(status_code=exc.status_code, content=exc.to_dict())
        power = compute_digital_human_power(plan)
        return JSONResponse({
            'success': True,
            'computing_power': int(math.ceil(float(power or 0))),
            'duration': int(plan.billable_duration) if plan.billable_duration else None,
            'resolution': plan.resolution,
            'task_type': plan.task_type,
            'digital_human': True,
        })

    try:
        task_type = int(data.get('task_type'))
    except (TypeError, ValueError):
        return JSONResponse(status_code=400, content={'success': False, 'error': 'task_type 必须为整数'})
    config = UnifiedConfigRegistry.get_by_id(task_type)
    if not config:
        return JSONResponse(status_code=400, content={'success': False, 'error': f'未知视频模型 task_type={task_type}'})

    supported_durations = await _get_effective_video_duration_options(config, user_id)
    duration = _resolve_storyboard_video_duration_seconds(
        scene.duration,
        supported_durations,
        duration_mode=data.get('duration_mode', 'auto'),
        explicit_duration=data.get('duration'),
    )
    # 分辨率与 generate-video 同规则：白名单校验，缺省取模型默认
    res_opts, default_res = _video_resolution_options_from_task(config)
    allowed_res = {str(o.get('value')) for o in res_opts if o.get('value')}
    raw_res = data.get('resolution')
    resolution = str(raw_res) if raw_res and str(raw_res) in allowed_res else (str(default_res) if default_res else None)

    image_mode = data.get('image_mode') or ImageMode.FIRST_LAST_FRAME
    context = {'image_mode': image_mode}
    if resolution:
        context['resolution'] = resolution
    # 口径说明：类型 37 默认实现方即首帧参考混合（排序首位），当前与参考生
    # RunningHub 同价（MINIMAX_H3_RUNNINGHUB_720P_COMPUTING_POWER），估价与扣费
    # 无分叉；若混合实现方独立调价，需按（偏好 → 排序 → 默认）同一解析口径估价。
    # get_computing_power_for_task 内部查 DB（实现方倍率热更新），to_thread 避免阻塞事件循环
    computing_power = await asyncio.to_thread(
        get_computing_power_for_task,
        task_type,
        duration=duration,
        user_id=user_id,
        context=context,
    )
    return JSONResponse({
        'success': True,
        'computing_power': int(computing_power or 0),
        'duration': duration,
        'resolution': resolution,
        'task_type': task_type,
        'digital_human': False,
    })


@router.post('/dialogue/{dialogue_id}/generate-voiceover')
@require_permission("storyboard:generate")
async def generate_dialogue_voiceover(
    request: Request,
    dialogue_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """
    生成对话配音（TTS，不消耗算力）。

    数据链路：取 dialogue.character_id → character.default_voice 作参考音频
    → 创建 ai_audio(PENDING) + TasksModel(GENERATE_AUDIO) 由 scheduler 处理
    → 插入 storyboard_dialogue_audio → 设为 dialogue.selected_audio_id → 前端轮询。

    Body:
        text: 可选，默认 dialogue.text
        ref_path: 可选，参考音频（默认角色 default_voice）
        emo_control_method / emo_weight / emo_vec / emo_text: 可选情感参数
    """
    user_id = get_user_id_from_header(user_id)
    dialogue, scene, err = await _ensure_dialogue_access(dialogue_id, user_id, Action.EDIT)
    if err:
        return err

    try:
        data = await request.json()
    except Exception:
        data = {}

    try:
        result = await asyncio.to_thread(
            submit_storyboard_dialogue_voiceover,
            dialogue_id,
            user_id,
            data,
            strict=True,
        )
    except StoryboardVoiceoverSubmissionError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={'success': False, 'error': exc.message, 'reason': exc.reason},
        )

    return JSONResponse(result)

    if not text:
        return JSONResponse(status_code=400, content={'error': '台词为空，无法生成配音'})

    # 参考音频：body 覆盖 > 角色 default_voice（旁白无角色则为 None，用系统默认音色）
    ref_path = data.get('ref_path')
    if not ref_path and dialogue.character_id:
        character = await asyncio.to_thread(CharacterModel.get_by_id, dialogue.character_id)
        ref_path = character.default_voice if character else None

    transaction_id = str(uuid.uuid4())
    audio_id = await asyncio.to_thread(
        AIAudioModel.create,
        text=text, user_id=user_id, ref_path=ref_path,
        transaction_id=transaction_id,
        emo_control_method=data.get('emo_control_method'),
        emo_weight=data.get('emo_weight'),
        emo_vec=data.get('emo_vec'),
        emo_text=data.get('emo_text'),
        status=AI_AUDIO_STATUS_PENDING,
    )
    await asyncio.to_thread(
        TasksModel.create,
        task_type=TASK_TYPE_GENERATE_AUDIO, task_id=audio_id, status=TASK_STATUS_QUEUED,
    )

    dialogue_audio_id = await asyncio.to_thread(
        StoryboardDialogueAudioModel.create,
        dialogue_id=dialogue_id, ai_audio_id=audio_id,
    )
    await asyncio.to_thread(StoryboardDialogueAudioModel.set_selected, dialogue_id, dialogue_audio_id)

    return JSONResponse({
        'success': True,
        'audio_id': audio_id,
        'dialogue_audio_id': dialogue_audio_id,
        'status': 'submitted',
    })


@router.post('/scene/{scene_id}/ai-chat')
@require_permission("storyboard:generate")
async def scene_ai_chat(
    request: Request,
    scene_id: int,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """AI 对话改图：启动 storyboard-image 智能体任务。"""
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err

    try:
        data = await request.json()
    except Exception:
        data = {}

    message = str(data.get('message') or '').strip()
    if not message:
        return JSONResponse(status_code=400, content={'success': False, 'error': '消息不能为空'})
    generation_target = str(data.get('generation_target') or 'image').strip().lower()
    generation_target = 'video' if generation_target == 'video' else 'image'

    model = str(data.get('model') or '').strip()
    model_id = data.get('model_id')
    if not model or model_id in (None, ''):
        return JSONResponse(status_code=400, content={'success': False, 'error': '请先选择对话模型'})

    # 归一化 model_id / vendor_id（统一规则见 normalize_model_selection_refs）：
    # 数字串直接转 int；"vendor:模型名" 复合串还原为数值库 ID，与 /api/parse-script
    # 同规则，避免复合串被 400 拒绝（其他拆分入口行为分叉）。
    from llm.llm_client_factory import normalize_model_selection_refs
    numeric_model_id, vendor_id = await asyncio.to_thread(
        normalize_model_selection_refs,
        model_id,
        data.get('vendor_id'),
    )
    if not numeric_model_id:
        return JSONResponse(status_code=400, content={'success': False, 'error': 'model_id 无效，请重新选择对话模型'})

    sb = await asyncio.to_thread(StoryboardModel.get_by_id, scene.storyboard_id)
    first_frame = await _asset_task_info(scene, 'first_frame')
    first_frame_url = (first_frame or {}).get('result_url')

    image_task_id = data.get('image_task_id')
    raw_video_task_id = data.get('video_task_id')
    video_task_id = None
    if raw_video_task_id is not None and str(raw_video_task_id).strip() != '':
        try:
            video_task_id = int(raw_video_task_id)
        except (TypeError, ValueError):
            logger.warning(f"Invalid storyboard video_task_id: {raw_video_task_id!r}")
            video_task_id = None
    if video_task_id == int(TaskTypeId.MINIMAX_H3_KEYFRAME_REF_TO_VIDEO):
        # 类型 50（首帧参考混合）已硬禁用：混合实现方挂在类型 37 参考生下由兼容
        # 探测自动选择，旧客户端传了也按未指定处理（走下拉/偏好解析）。
        video_task_id = None
    try:
        from services.storyboard_agent_cli_service import StoryboardAgentCliService
        scene_generation_context = await asyncio.to_thread(
            StoryboardAgentCliService().scene_context,
            scene_id,
            user_id,
        )
    except Exception as e:
        logger.warning(f"Failed to build storyboard scene generation context: {e}")
        scene_generation_context = {}

    # 角色/场景等资产参考（仅用于生图或视频提示说明，视频模式下不强制进 image_to_video.image_urls）
    reference_images = list(scene_generation_context.get("reference_images") or [])
    reference_image_items = [
        dict(item)
        for item in (scene_generation_context.get("reference_image_items") or [])
        if isinstance(item, dict)
    ]
    selected_first_frame = (
        (scene_generation_context.get("selected_assets") or {}).get("first_frame") or {}
    )
    first_frame_url_for_prompt = selected_first_frame.get("result_url") or first_frame_url
    spatial_constraints = _build_storyboard_spatial_constraints(_scene_prompt_dict(scene))
    neighbor_contexts: Dict[str, Any] = {}
    if generation_target == 'image':
        neighbor_contexts = await asyncio.to_thread(_load_storyboard_agent_neighbors, scene)

    raw_user_refs = data.get('reference_image_urls') or []
    if isinstance(raw_user_refs, str):
        raw_user_refs = [u.strip() for u in raw_user_refs.split(',') if u.strip()]
    # 前端视频槽位有序 URL（首帧/尾帧/用户参考）；仅接受 http(s)
    slot_urls = [
        str(u).strip() for u in raw_user_refs
        if str(u).strip().startswith(('http://', 'https://'))
    ]
    # 去重但保序
    seen_slot = set()
    ordered_slot_urls = []
    for url in slot_urls:
        if url in seen_slot:
            continue
        seen_slot.add(url)
        ordered_slot_urls.append(url)

    image_mode = str(data.get('image_mode') or 'first_last_frame').strip().lower()
    if image_mode not in ('first_last_frame', 'multi_reference', 'first_last_with_ref'):
        image_mode = 'first_last_frame'

    video_duration_seconds = None
    video_resolution = None
    clip_to_audio_duration = None
    video_preferences = None
    try:
        generation_snapshots = await asyncio.to_thread(
            _storyboard_generation_snapshots_sync, sb
        )
    except MediaGenerationPreferenceError as exc:
        return JSONResponse(status_code=400, content={'success': False, 'error': exc.to_dict()})
    active_generation_slot = None
    frame_mention_legend = ""
    video_slot_items = None
    if generation_target == 'video':
        # 时长兜底刷新：与 generate_scene_video 一致，避免拿到 LLM 估算整数时长
        # 导致视频短于真实配音。全部完成则覆盖，否则保持原值（best-effort）。
        try:
            refreshed = await recalc_scene_duration_if_all_completed(scene_id)
            if refreshed is not None:
                scene = await asyncio.to_thread(StoryboardSceneModel.get_by_id, scene_id)
        except Exception as e:
            logger.warning(f"scene_ai_chat: scene={scene_id} 兜底刷新 duration 失败: {e}")

        # 视频：首尾帧只用前端槽位；全能参考自动补角色/场景/道具/画风参考图。
        video_input_urls = list(ordered_slot_urls)
        collected_slot_items = []
        if image_mode in (ImageMode.MULTI_REFERENCE, ImageMode.FIRST_LAST_WITH_REF):
            try:
                from services.storyboard_agent_cli_service import StoryboardAgentCliService
                auto_urls, auto_items = StoryboardAgentCliService()._collect_video_reference_bundle(
                    scene_generation_context, image_mode, extra_urls=ordered_slot_urls,
                )
                video_input_urls = list(auto_urls)
                collected_slot_items = list(auto_items)
            except Exception as e:
                logger.warning(f"Failed to collect storyboard video reference urls: {e}")
        is_digital_human_scene = str(scene.video_type or '') == SceneVideoType.DIGITAL_HUMAN
        mention_source = message if prompt_has_frame_mention(message) else (getattr(scene, 'video_prompt', None) or '')
        if (
            not is_digital_human_scene
            and image_mode == ImageMode.MULTI_REFERENCE
            and prompt_has_frame_mention(mention_source)
        ):
            mention_task_id = video_task_id
            if mention_task_id in (None, ''):
                try:
                    preview_snapshot = await asyncio.to_thread(
                        _resolve_storyboard_generation_snapshot_sync,
                        sb,
                        user_id=user_id,
                        media_type=MediaGenerationType.VIDEO,
                        mode=MediaGenerationMode.REFERENCE_TO_VIDEO,
                        explicit_task_id=None,
                        profile_values={'image_mode': image_mode},
                    )
                except MediaGenerationPreferenceError as exc:
                    return JSONResponse(status_code=400, content={'success': False, 'error': exc.to_dict()})
                mention_task_id = preview_snapshot.get('task_id')
            has_frame_first, explicit_first = read_explicit_frame_url(data, 'frame_first_url')
            has_frame_last, explicit_last = read_explicit_frame_url(data, 'frame_last_url')

            def _apply_chat_mentions():
                from services.storyboard_agent_cli_service import StoryboardAgentCliService
                frame_kwargs = {}
                if has_frame_first:
                    frame_kwargs['frame_first_url'] = explicit_first
                if has_frame_last:
                    frame_kwargs['frame_last_url'] = explicit_last
                return StoryboardAgentCliService().apply_collected_frame_mentions(
                    prompt=mention_source,
                    urls=video_input_urls,
                    items=collected_slot_items,
                    image_mode=image_mode,
                    context=scene_generation_context or {},
                    task_id=mention_task_id,
                    **frame_kwargs,
                )

            try:
                _rewritten, video_input_urls, collected_slot_items = await asyncio.to_thread(
                    _apply_chat_mentions,
                )
            except StoryboardCliError as exc:
                return JSONResponse(status_code=400, content=exc.to_dict())
            video_slot_items = collected_slot_items
            frame_mention_legend = build_reference_legend([
                {"type": item.get("type") or "参考图", "name": item.get("name") or ""}
                for item in collected_slot_items
                if isinstance(item, dict)
            ])
        reference_images_for_msg = list(reference_images or ([first_frame_url_for_prompt] if first_frame_url_for_prompt else []))
        reference_image_items_for_msg = list(reference_image_items or [])
        task_image_urls = video_input_urls or None

        # 解析时长 / 分辨率 / 裁剪开关，并写入 scene.video_config_json 快照
        video_task_cfg = None
        if video_task_id:
            try:
                video_task_cfg = UnifiedConfigRegistry.get_by_id(int(video_task_id))
            except Exception:
                video_task_cfg = None
        supported_durations = await _get_effective_video_duration_options(video_task_cfg, user_id)
        duration_mode = data.get('duration_mode', data.get('duration', 'auto'))
        video_duration_seconds = _resolve_storyboard_video_duration_seconds(
            scene.duration,
            supported_durations,
            duration_mode=duration_mode,
            explicit_duration=data.get('duration'),
        )
        res_opts, default_res = _video_resolution_options_from_task(video_task_cfg) if video_task_cfg else ([], None)
        allowed_res = {str(o.get('value')) for o in res_opts if o.get('value')}
        raw_res = data.get('resolution')
        if raw_res and str(raw_res) in allowed_res:
            video_resolution = str(raw_res)
        elif default_res:
            video_resolution = str(default_res)
        else:
            video_resolution = None
        clip_to_audio_duration = bool(data.get('clip_to_audio_duration', True))

        try:
            audio_duration = float(scene.duration) if scene.duration is not None else None
        except (TypeError, ValueError):
            audio_duration = None
        snapshot = {
            'task_id': int(video_task_id) if video_task_id else None,
            'model_key': getattr(video_task_cfg, 'key', None) if video_task_cfg else None,
            'duration_mode': 'auto' if str(duration_mode).lower() == 'auto' else (
                int(duration_mode) if str(duration_mode).isdigit() else duration_mode
            ),
            'duration_seconds': video_duration_seconds,
            'resolution': video_resolution,
            'clip_to_audio_duration': clip_to_audio_duration,
            'audio_duration': audio_duration,
            'updated_at': __import__('datetime').datetime.utcnow().isoformat() + 'Z',
        }
        existing_vcfg = getattr(scene, 'video_config_json', None)
        if isinstance(existing_vcfg, str):
            try:
                existing_vcfg = json.loads(existing_vcfg)
            except Exception:
                existing_vcfg = {}
        merged_vcfg = _merge_scene_video_config_json(existing_vcfg, snapshot)
        try:
            await asyncio.to_thread(
                StoryboardSceneModel.update,
                scene_id,
                video_config_json=merged_vcfg,
                last_modified_user_id=user_id,
            )
        except Exception as e:
            logger.warning(f"Failed to persist scene video_config_json for scene {scene_id}: {e}")

        # 生成参数按任务快照传给工具执行器，不写 user_id + world_id 共享偏好，
        # 避免同一世界并发 Agent 互相覆盖比例或污染后续非故事板视频任务。
        if str(scene.video_type or '') != SceneVideoType.DIGITAL_HUMAN:
            video_preferences = await _build_storyboard_agent_video_preferences(
                user_id=user_id,
                world_id=sb.world_id if sb else scene.storyboard_id,
                storyboard=sb,
                image_mode=image_mode,
                duration_seconds=video_duration_seconds,
                video_resolution=video_resolution,
                video_task_id=video_task_id,
                enable_face_mask=_coerce_enable_face_mask(data.get('enable_face_mask')),
                count=data.get('count'),
            )

            video_mode = MediaGenerationPreferenceService.determine_mode(
                MediaGenerationType.VIDEO,
                image_urls=video_input_urls,
                image_mode=image_mode,
            )
            try:
                video_snapshot = await asyncio.to_thread(
                    _resolve_storyboard_generation_snapshot_sync,
                    sb,
                    user_id=user_id,
                    media_type=MediaGenerationType.VIDEO,
                    mode=video_mode,
                    explicit_task_id=video_task_id,
                    profile_values={
                        'ratio': video_preferences.get('ratio'),
                        'resolution': video_resolution,
                        'duration_seconds': video_duration_seconds,
                        'image_mode': image_mode,
                        'enable_face_mask': bool(video_preferences.get('enable_face_mask', False)),
                    },
                )
            except MediaGenerationPreferenceError as exc:
                return JSONResponse(status_code=400, content={'success': False, 'error': exc.to_dict()})
            slot_key = MediaGenerationPreferenceService.slot_key(
                MediaGenerationType.VIDEO, video_mode
            )
            generation_snapshots[slot_key] = video_snapshot
            active_generation_slot = slot_key
            video_preferences.update(video_snapshot)
    else:
        # 图片：资产参考之后依次追加当前首帧、前后首帧和用户补充图，并保持 URL/说明严格对齐。
        reference_images_for_msg, reference_image_items_for_msg = (
            _build_storyboard_agent_image_references(
                base_reference_images=reference_images,
                base_reference_items=reference_image_items,
                current_first_frame_url=first_frame_url_for_prompt,
                current_title=str(scene.title or ""),
                neighbors=neighbor_contexts,
                user_reference_urls=ordered_slot_urls,
            )
        )
        video_input_urls = None
        task_image_urls = reference_images_for_msg or None
        image_mode_name = MediaGenerationPreferenceService.determine_mode(
            MediaGenerationType.IMAGE,
            image_urls=task_image_urls,
        )
        # 对话改图必须锁定故事板画幅；工具 schema 写「无需传入」时 Agent 会省略 aspect_ratio，
        # 若 snapshot 无 ratio，mcp_tool 会落到默认 16:9。
        storyboard_ratio = (
            normalize_storyboard_workflow_ratio(getattr(sb, 'workflow_ratio', None))
            if sb else None
        ) or str(getattr(sb, 'workflow_ratio', None) or '').strip() or '16:9'
        try:
            image_snapshot = await asyncio.to_thread(
                _resolve_storyboard_generation_snapshot_sync,
                sb,
                user_id=user_id,
                media_type=MediaGenerationType.IMAGE,
                mode=image_mode_name,
                explicit_task_id=(int(image_task_id) if image_task_id not in (None, '') else None),
                profile_values={'ratio': storyboard_ratio},
            )
        except (MediaGenerationPreferenceError, TypeError, ValueError) as exc:
            error = exc.to_dict() if isinstance(exc, MediaGenerationPreferenceError) else str(exc)
            return JSONResponse(status_code=400, content={'success': False, 'error': error})
        image_snapshot['ratio'] = storyboard_ratio
        active_generation_slot = MediaGenerationPreferenceService.slot_key(
            MediaGenerationType.IMAGE, image_mode_name
        )
        generation_snapshots[active_generation_slot] = image_snapshot

    video_model_name_for_msg = None
    if generation_target == 'video' and video_preferences:
        video_model_name_for_msg = video_preferences.get('model_name')
    agent_message = _build_storyboard_agent_message(
        message,
        scene,
        sb,
        first_frame_url=first_frame_url_for_prompt,
        reference_images=reference_images_for_msg,
        reference_image_items=reference_image_items_for_msg,
        generation_target=generation_target,
        image_mode=image_mode if generation_target == 'video' else None,
        video_input_urls=video_input_urls if generation_target == 'video' else None,
        video_duration_seconds=video_duration_seconds if generation_target == 'video' else None,
        video_resolution=video_resolution if generation_target == 'video' else None,
        clip_to_audio_duration=clip_to_audio_duration if generation_target == 'video' else None,
        video_model_name=video_model_name_for_msg if generation_target == 'video' else None,
        video_task_id=video_task_id if generation_target == 'video' else None,
        spatial_constraints=spatial_constraints,
        neighbor_contexts=neighbor_contexts,
        dialogues=scene_generation_context.get("dialogues") or [],
        characters=scene_generation_context.get("characters") or [],
        frame_mention_legend=frame_mention_legend,
        video_slot_items=video_slot_items if frame_mention_legend else None,
    )
    conversation_history = await asyncio.to_thread(_list_storyboard_agent_messages, scene_id, True)
    await asyncio.to_thread(
        _record_storyboard_agent_message,
        scene_id,
        "user",
        message,
        None,
        "text",
        "both",
        "storyboard_agent_user",
    )
    session_id = _storyboard_scene_chat_session_id(scene_id)
    token = _normalize_auth_token(auth_token)

    enable_thinking = _json_bool(data.get('enable_thinking'), False)
    thinking_effort = data.get('thinking_effort') or 'medium'
    if thinking_effort not in ('low', 'medium', 'high'):
        thinking_effort = 'medium'

    from api.script_writer import task_manager
    execution_context_json = {
        'schema_version': 1,
        'surface': MediaGenerationSurface.STORYBOARD_UI,
        'storyboard_id': int(scene.storyboard_id),
        'scene_id': int(scene_id),
        'active_generation_slot': active_generation_slot,
        'generation_snapshots': generation_snapshots,
    }
    # 图片模式：把参考图条目写入执行上下文，供工具层强制注入 URL + 对齐图例。
    if generation_target == 'image' and reference_image_items_for_msg:
        execution_context_json['reference_image_items'] = [
            {
                'url': item.get('url'),
                'type': item.get('type'),
                'name': item.get('name'),
                'label': item.get('label'),
                'variant_label': item.get('variant_label'),
                'source_type': item.get('source_type'),
            }
            for item in reference_image_items_for_msg
            if isinstance(item, dict) and item.get('url')
        ]
    # 图片模式：3D 构图指令（机位投影）随执行上下文下发，工具层固定拼在 Agent
    # 写的 prompt 最前面——Agent 自己写的 prompt 不带机位投影，画面左右无从判断。
    if generation_target == 'image':
        composition_directive = str(
            scene_generation_context.get('composition_directive') or ''
        ).strip()
        if composition_directive:
            execution_context_json['composition_directive'] = composition_directive
    task_id = await asyncio.to_thread(
        task_manager.create_task,
        session_id=session_id,
        user_message=agent_message,
        user_id=str(user_id),
        world_id=str(sb.world_id if sb else scene.storyboard_id),
        auth_token=token,
        vendor_id=vendor_id,
        model_id=numeric_model_id,
        enable_thinking=enable_thinking,
        thinking_effort=thinking_effort,
        image_urls=task_image_urls,
        language=data.get('language') or 'zh-CN',
        execution_context_json=execution_context_json,
    )
    task = await asyncio.to_thread(task_manager.get_task, task_id)
    if not task:
        return JSONResponse(status_code=500, content={'success': False, 'error': '智能体任务创建失败'})

    runner = StoryboardImageAgentRunner(
        scene_id=scene_id,
        scene_context=agent_message,
        conversation_history=conversation_history,
        generation_target=generation_target,
        video_type=scene.video_type,
        video_preferences=video_preferences,
        style=getattr(sb, 'style', '') if sb else '',
        generation_snapshots=generation_snapshots,
    )
    task_manager.start_task(task, runner, {
        'user_id': str(user_id),
        'world_id': str(sb.world_id if sb else scene.storyboard_id),
        'session_id': session_id,
    })

    return JSONResponse({
        'success': True,
        'task_id': task_id,
        'session_id': session_id,
        'stream_url': f'/api/storyboard/agent-task/{task_id}/stream',
    })


@router.get('/scene/{scene_id}/ai-chat/history')
@require_permission("storyboard:view")
async def get_scene_ai_chat_history(
    request: Request,
    scene_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """Return persisted storyboard agent chat messages for the current scene."""
    user_id = get_user_id_from_header(user_id)
    _scene, err = await _ensure_scene_access(scene_id, user_id, Action.VIEW)
    if err:
        return err

    messages = await asyncio.to_thread(_list_storyboard_agent_messages, scene_id, False)
    return JSONResponse({'success': True, 'messages': messages})


def _format_sse_event(data: dict, event_id: Optional[int] = None) -> str:
    lines = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append(f"data: {json.dumps(data, ensure_ascii=False)}")
    return "\n".join(lines) + "\n\n"


@router.get('/agent-task/{task_id}/stream')
@require_permission("agent_task:stream")
async def stream_storyboard_agent_task(request: Request, task_id: str):
    """SSE stream for storyboard image agent task."""
    from model.agent_task_messages import AgentTaskMessagesModel
    from model.agent_tasks import AgentTasksModel

    # 属主断言：任务不存在或非本人任务一律 404（防枚举）
    task_entity = await asyncio.to_thread(AgentTasksModel.get_by_task_id, task_id)
    owner_error = ensure_owner(
        task_entity.user_id if task_entity else None, get_auth_user_id(request)
    )
    if owner_error:
        return owner_error

    async def event_generator():
        last_message_id = 0
        try:
            raw_last_id = request.headers.get("last-event-id") or request.query_params.get("last_id")
            if raw_last_id:
                last_message_id = int(raw_last_id)
        except (TypeError, ValueError):
            last_message_id = 0

        yield _format_sse_event({'type': 'connected', 'task_id': task_id})

        while True:
            messages = []
            try:
                messages = await asyncio.to_thread(
                    AgentTaskMessagesModel.get_messages_after,
                    task_id,
                    last_message_id,
                    50,
                )
            except Exception as e:
                logger.error(f"Failed to load storyboard agent messages: {e}")

            for msg in messages:
                item = msg.to_dict()
                last_message_id = max(last_message_id, int(item.get('id') or 0))
                yield _format_sse_event(item, event_id=item.get('id'))
                if item.get('type') in ('done', 'error'):
                    return

            if not messages:
                try:
                    db_task = await asyncio.to_thread(AgentTasksModel.get_by_task_id, task_id)
                    if db_task and db_task.status in ['completed', 'failed', 'cancelled']:
                        yield _format_sse_event({'type': 'done', 'status': db_task.status})
                        return
                except Exception as e:
                    logger.error(f"Failed to check storyboard agent task status: {e}")
                await asyncio.sleep(0.3)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post('/scene/{scene_id}/bind-agent-image-task')
@require_permission("storyboard:generate")
async def bind_agent_image_task(
    request: Request,
    scene_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """Bind agent-submitted ai_tools project_ids to current storyboard scene assets (延迟选中，不切换选中指针)."""
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err

    try:
        data = await request.json()
    except Exception:
        data = {}
    project_ids = data.get('project_ids') or []
    asset_type = data.get('asset_type') or 'first_frame'
    if asset_type not in VALID_ASSET_TYPES:
        return JSONResponse(status_code=400, content={'success': False, 'error': 'asset_type 必须为 first_frame/last_frame/video'})
    if not isinstance(project_ids, list):
        project_ids = [project_ids]

    asset_ids = []
    for project_id in project_ids:
        try:
            ai_tool_id = int(project_id)
        except (TypeError, ValueError):
            continue
        asset_id = await asyncio.to_thread(
            StoryboardSceneAssetModel.create,
            scene_id=scene_id,
            asset_type=asset_type,
            ai_tool_id=ai_tool_id,
        )
        asset_ids.append(asset_id)

    if not asset_ids:
        return JSONResponse(status_code=400, content={'success': False, 'error': '未提供有效 project_ids'})

    # 延迟选中：绑定只建资产、不切换选中指针——生成中的空资产不得成为选中项，
    # 否则生成期间导出/再生成视频会读到空资产（丢片段），失败还会导致原画面落空。
    # 选中在轮询 task-status 时检测到生成成功后自动切换（resolve_scene_generation_bindings）。
    await asyncio.to_thread(StoryboardSceneModel.update, scene_id, last_modified_user_id=user_id)

    return JSONResponse({
        'success': True,
        'asset_type': asset_type,
        'asset_ids': asset_ids,
        'selected_asset_id': None,
    })


# 机位隔离自检的在途任务强引用集（asyncio.create_task 返回值若无强引用可能
# 被事件循环 GC，fire-and-forget 任务必须持引用；完成即自动移除）。
_PLATE_ISOLATION_CHECK_TASKS: set = set()


def _spawn_plate_isolation_check(scene_id: int, asset_id: Any) -> None:
    """后台自检派发（fire-and-forget）：to_thread 包同步检查链，绝不抛错。"""
    try:
        scene_id_int = int(scene_id)
        asset_id_int = int(asset_id)
    except (TypeError, ValueError):
        return

    async def _run() -> None:
        try:
            await asyncio.to_thread(
                run_plate_isolation_check_sync, scene_id_int, asset_id_int,
            )
        except Exception as exc:  # fail-open：自检兜底绝不影响轮询
            logger.warning(
                "[plate-isolation] scene=%s asset=%s 自检任务异常: %s",
                scene_id_int, asset_id_int, exc,
            )

    task = asyncio.create_task(_run())
    _PLATE_ISOLATION_CHECK_TASKS.add(task)
    task.add_done_callback(_PLATE_ISOLATION_CHECK_TASKS.discard)


@router.get('/scene/{scene_id}/task-status')
@require_permission("storyboard:view")
async def get_scene_task_status(
    request: Request,
    scene_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """
    轮询分镜生成任务状态。
    图片/视频状态来自当前选中 asset 关联的 ai_tools；配音状态来自各对话选中配音关联的 ai_audio。
    """
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.VIEW)
    if err:
        return err

    first_frame = await _asset_task_info(scene, 'first_frame')
    last_frame = await _asset_task_info(scene, 'last_frame')
    video = await _asset_task_info(scene, 'video')

    # 延迟选中解析：提交生成不再立即切换选中指针；此处检测到「更新成功资产」时
    # 自动切换选中（最新成功者胜出），并返回各类型最新的生成中任务供前端维持进度展示。
    binding = await asyncio.to_thread(
        resolve_scene_generation_bindings,
        scene_id,
        {
            'first_frame': scene.selected_first_frame_id,
            'last_frame': scene.selected_last_frame_id,
            'video': scene.selected_video_id,
        },
    )
    generating = {}
    for bind_type, bind_info in binding.items():
        gen_row = bind_info.get('generating')
        generating[bind_type] = _generating_row_task_info(gen_row, bind_type) if gen_row else None
        if bind_info.get('switched'):
            # 选中已自动切换到最新成功资产，重算该类型的选中 info 供本轮响应直接生效
            if bind_type == 'first_frame':
                first_frame = await _asset_task_info(scene, 'first_frame')
            elif bind_type == 'last_frame':
                last_frame = await _asset_task_info(scene, 'last_frame')
            else:
                video = await _asset_task_info(scene, 'video')

    # 对面图机位隔离自检兜底（路线A第三层，plate_isolation_check）：延迟选中
    # 切换到新首帧后，后台判定点名实体（真机位身后/身旁不可见）是否入画；
    # FAIL 自动重试一次、仍 FAIL 降级不传写实图。to_thread + create_task
    # 不阻塞轮询；内部幂等（extra_config.verdict），失败 fail-open 不抛错。
    first_binding = binding.get('first_frame') or {}
    if first_binding.get('switched') and first_binding.get('selected_asset_id'):
        _spawn_plate_isolation_check(scene_id, first_binding['selected_asset_id'])
        # [shot-conformity] 独立模块挂点：新首帧就绪后后台审查成图是否符合 3D 空间
        # （daemon 线程派发不阻塞轮询）。审查是附加功能，fail-open：
        # 未注册商业 Provider（社区版/旧商业包——门面 _delegate 会同步抛
        # enterprise_only，见 services/storyboard_spatial/__init__.py）时静默
        # 跳过，不打扰轮询；已注册但派发异常（含许可证失效的
        # LicenseAccessDenied）也只告警，绝不能打挂本状态接口（2026-12-09
        # 审查 H2：社区版首帧完成那轮轮询曾因此 500）。
        if get_spatial_provider() is not None:
            try:
                spawn_shot_conformity_review(scene_id, first_binding['selected_asset_id'])
            except Exception as exc:  # fail-open：审查派发绝不影响轮询
                logger.warning(
                    "[shot-conformity] scene=%s 审查派发异常: %s", scene_id, exc)

    # 对话配音状态
    dialogues = await asyncio.to_thread(StoryboardDialogueModel.list_by_scene, scene_id)
    voice_items = []
    for d in dialogues:
        item = {
            'dialogue_id': d.get('id'),
            'selected_audio_id': d.get('selected_audio_id'),
            'audio_url': None,
            'status': None,
            'error': None,
        }
        selected = d.get('selected_audio_id')
        if selected:
            da = await asyncio.to_thread(StoryboardDialogueAudioModel.get_by_id, selected)
            if da:
                item['audio_url'] = da.audio_url
                if da.ai_audio_id:
                    aa = await asyncio.to_thread(AIAudioModel.get_by_id, da.ai_audio_id)
                    if aa:
                        item['status'] = aa.status
                        item['error'] = aa.message
                        if not item['audio_url'] and aa.result_url:
                            item['audio_url'] = aa.result_url
        voice_items.append(item)

    return JSONResponse({
        'success': True,
        'first_frame': first_frame,
        'last_frame': last_frame,
        'video': video,
        'generating': generating,
        'dialogues': voice_items,
        # 分镜当前时长（音频全部完成时由后端自动同步为选中配音求和，浮点秒）。
        # 前端轮询据此即时刷新时间线/MM:SS 标签与进度行总时长。
        'scene_duration': float(scene.duration) if scene and scene.duration is not None else None,
        # 音频来源偏好（首条配音落地时后端会锁定为 True，前端轮询据此同步播放口径）
        'audio_embedded': bool(scene.audio_embedded) if scene else None,
    })


@router.post('/scene/{scene_id}/voice-replace')
@require_permission("storyboard:update")
async def submit_scene_voice_replace(
    request: Request,
    scene_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """为当前分镜选中成片入队音色替换（UVR + 角色 default_voice）。"""
    user_id = get_user_id_from_header(user_id)
    _scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err
    try:
        data = await request.json()
    except Exception:
        data = {}
    force = bool(data.get("force")) if isinstance(data, dict) else False
    result = await asyncio.to_thread(enqueue_scene_job, user_id, scene_id, force)
    skipped = bool(result.get("skipped"))
    return JSONResponse({
        "success": (not skipped) and bool(result.get("queued") or result.get("reused")),
        "queued": result.get("queued"),
        "reused": result.get("reused"),
        "skip_reason": result.get("skip_reason"),
        "message": result.get("message"),
        "job": result.get("job"),
    })


@router.get('/scene/{scene_id}/voice-replace')
@require_permission("storyboard:view")
async def get_scene_voice_replace(
    request: Request,
    scene_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """当前分镜最新一条音色替换任务。"""
    user_id = get_user_id_from_header(user_id)
    _scene, err = await _ensure_scene_access(scene_id, user_id, Action.VIEW)
    if err:
        return err
    job = await asyncio.to_thread(VideoVoiceReplaceJobModel.get_latest_by_scene, scene_id)
    return JSONResponse({
        "success": True,
        "job": job.to_dict() if job else None,
    })


# ==================== 对话（Dialogue）CRUD ====================

@router.get('/scene/{scene_id}/dialogues')
@require_permission("storyboard:view")
async def list_dialogues(
    request: Request,
    scene_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """列出分镜下所有对话（按 sort_order）"""
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.VIEW)
    if err:
        return err

    dialogues = await asyncio.to_thread(StoryboardDialogueModel.list_by_scene, scene_id)
    return JSONResponse({'success': True, 'dialogues': dialogues})


@router.post('/scene/{scene_id}/dialogue')
@require_permission("storyboard:update")
async def add_dialogue(
    request: Request,
    scene_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """新增对话（默认追加末尾；可传 prev_id/next_id 指定位置）"""
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err

    data = await request.json()

    prev_id = data.get('prev_id')
    next_id = data.get('next_id')
    if prev_id is not None or next_id is not None:
        sort_order = await _compute_insert_sort(
            StoryboardDialogueModel.rebalance, scene_id,
            StoryboardDialogueModel.get_by_id, prev_id, next_id,
        )
    else:
        existing = await asyncio.to_thread(StoryboardDialogueModel.list_by_scene, scene_id)
        max_sort = max([d['sort_order'] for d in existing], default=-1.0)
        sort_order = max_sort + 1.0

    # 全版本允许写入 emo_vec（展示/手动编辑）；TTS 是否使用仍由企业门面决定
    emo_vec = None
    if data.get('emo_vec') is not None:
        try:
            from services.dialogue_emotion import normalize_emo_vec as _norm_emo
            emo_vec = _norm_emo(data.get('emo_vec'))
        except Exception:
            emo_vec = None

    dialogue_id = await asyncio.to_thread(
        StoryboardDialogueModel.create,
        scene_id=scene_id,
        sort_order=sort_order,
        character_id=data.get('character_id'),
        text=data.get('text'),
        speed=normalize_dialogue_tts_speed(data.get('speed')),
        volume=data.get('volume', 100),
        emo_vec=emo_vec,
        last_modified_user_id=user_id,
    )
    dialogue = await asyncio.to_thread(StoryboardDialogueModel.get_by_id, dialogue_id)
    return JSONResponse({'success': True, 'dialogue': dialogue.to_dict()})


@router.put('/dialogue/{dialogue_id}')
@require_permission("storyboard:update")
async def update_dialogue(
    request: Request,
    dialogue_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """更新对话（角色/台词/语速/音量/情感向量）"""
    user_id = get_user_id_from_header(user_id)
    dialogue, scene, err = await _ensure_dialogue_access(dialogue_id, user_id, Action.EDIT)
    if err:
        return err

    data = await request.json()
    update_data = {k: v for k, v in data.items() if k in ALLOWED_DIALOGUE_UPDATE_FIELDS}
    if 'speed' in update_data:
        update_data['speed'] = normalize_dialogue_tts_speed(update_data.get('speed'))
    if 'emo_vec' in update_data:
        # 全版本可编辑；空串/非法 → 清空为 NULL
        try:
            from services.dialogue_emotion import normalize_emo_vec as _norm_emo
            raw = update_data.get('emo_vec')
            if raw is None or raw == '' or (isinstance(raw, str) and not raw.strip()):
                update_data['emo_vec'] = None
            else:
                update_data['emo_vec'] = _norm_emo(raw)
        except Exception:
            update_data['emo_vec'] = None

    update_data['last_modified_user_id'] = user_id
    affected = await asyncio.to_thread(
        StoryboardDialogueModel.update, dialogue_id, **update_data
    )
    return JSONResponse({'success': True, 'affected': affected})


@router.delete('/dialogue/{dialogue_id}')
@require_permission("storyboard:update")
async def delete_dialogue(
    request: Request,
    dialogue_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """删除对话（CASCADE 删除其配音历史）"""
    user_id = get_user_id_from_header(user_id)
    dialogue, scene, err = await _ensure_dialogue_access(dialogue_id, user_id, Action.EDIT)
    if err:
        return err

    affected = await asyncio.to_thread(StoryboardDialogueModel.delete, dialogue_id)

    # 音源口径归位（R2）：audio_embedded=0 仅在「有配音且用户显式选 TTS」时成立；
    # 对话删完分镜已无落地配音时，音频来源归位视频原声（与前端「无配音禁选 TTS」一致）。
    if scene and not bool(getattr(scene, 'audio_embedded', False)):
        landed = await asyncio.to_thread(
            StoryboardDialogueAudioModel.count_landed_selected_by_scene, scene.id
        )
        if landed == 0:
            await asyncio.to_thread(StoryboardSceneModel.update, scene.id, audio_embedded=True)
    return JSONResponse({'success': True, 'affected': affected})


@router.put('/scene/{scene_id}/dialogue/reorder')
@require_permission("storyboard:update")
async def reorder_dialogues(
    request: Request,
    scene_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """
    移动单个对话到指定位置（浮点二分）。
    Body: {dialogue_id, prev_id, next_id}
    """
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err

    data = await request.json()
    dialogue_id = data.get('dialogue_id')
    if not dialogue_id:
        return JSONResponse(status_code=400, content={'error': 'dialogue_id is required'})

    target = await asyncio.to_thread(StoryboardDialogueModel.get_by_id, dialogue_id)
    if not target or target.scene_id != scene_id:
        return JSONResponse(status_code=400, content={'error': '对话不属于该分镜'})

    new_sort = await _compute_insert_sort(
        StoryboardDialogueModel.rebalance, scene_id,
        StoryboardDialogueModel.get_by_id,
        data.get('prev_id'), data.get('next_id'),
    )
    await asyncio.to_thread(StoryboardDialogueModel.update, dialogue_id, sort_order=new_sort)
    return JSONResponse({'success': True, 'sort_order': new_sort})


# ==================== 资产（Asset）/ 配音选中 ====================

@router.get('/scene/{scene_id}/assets')
@require_permission("storyboard:view")
async def list_scene_assets(
    request: Request,
    scene_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
    asset_type: Optional[str] = None,
):
    """列出分镜的图片/视频资产候选（可选 asset_type 过滤）"""
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.VIEW)
    if err:
        return err

    if asset_type is not None and asset_type not in VALID_ASSET_TYPES:
        return JSONResponse(status_code=400, content={'error': f'asset_type 必须为 {VALID_ASSET_TYPES}'})

    assets = await asyncio.to_thread(
        StoryboardSceneAssetModel.list_by_scene, scene_id, asset_type
    )
    assets = await asyncio.to_thread(_enrich_scene_asset_result_urls, assets)
    return JSONResponse({
        'success': True,
        'selected': {
            'first_frame': scene.selected_first_frame_id,
            'last_frame': scene.selected_last_frame_id,
            'video': scene.selected_video_id,
        },
        'assets': assets,
    })


@router.post('/scene/{scene_id}/asset/select')
@require_permission("storyboard:update")
async def select_scene_asset(
    request: Request,
    scene_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """设置分镜某类型的当前选中资产。Body: {asset_type, asset_id}"""
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err

    data = await request.json()
    asset_type = data.get('asset_type')
    asset_id = data.get('asset_id')
    if asset_type not in VALID_ASSET_TYPES:
        return JSONResponse(status_code=400, content={'error': f'asset_type 必须为 {VALID_ASSET_TYPES}'})
    if not asset_id:
        return JSONResponse(status_code=400, content={'error': 'asset_id is required'})
    try:
        asset_id = int(asset_id)
    except (TypeError, ValueError):
        return JSONResponse(status_code=400, content={'error': 'asset_id 必须为整数'})

    try:
        result = await asyncio.to_thread(
            select_storyboard_scene_asset,
            scene_id,
            asset_id,
            asset_type,
            user_id,
        )
    except StoryboardAssetSelectError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                'success': False,
                'error_code': exc.error_code,
                'error': exc.message,
            },
        )
    return JSONResponse(result)


@router.post('/scene/{scene_id}/asset/upload')
@require_permission("storyboard:update")
async def upload_scene_asset(
    request: Request,
    scene_id: int,
    file: UploadFile = File(...),
    asset_type: str = Form("first_frame"),
    set_selected: str = Form("true"),
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """
    上传本地图片或视频并登记为分镜资产。

    - 文件落盘到 upload/storyboard/{asset_type}/
    - 创建 storyboard_scene_asset（无 ai_tool_id，result_url 直写）
    - 默认设为当前选中（set_selected=true）
    """
    user_id = get_user_id_from_header(user_id)
    scene, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err

    asset_type = (asset_type or "first_frame").strip().lower()
    if asset_type not in VALID_ASSET_TYPES:
        return JSONResponse(
            status_code=400,
            content={'success': False, 'error': 'asset_type 必须为 first_frame/last_frame/video'},
        )

    content_type = (file.content_type or "").lower()
    is_video = asset_type == "video"
    filename = file.filename or ("storyboard.mp4" if is_video else "storyboard.png")
    ext = os.path.splitext(filename)[1].lower()

    if is_video:
        if ext not in MediaConstants.STORYBOARD_VIDEO_UPLOAD_EXTENSIONS:
            return JSONResponse(
                status_code=400,
                content={'success': False, 'error': '视频仅支持 MP4、WebM 格式'},
            )
        size_config_key = 'max_video_size_mb'
        max_size_default = MediaConstants.STORYBOARD_VIDEO_MAX_SIZE_MB_DEFAULT
    else:
        if ext not in MediaConstants.STORYBOARD_IMAGE_UPLOAD_EXTENSIONS:
            if not content_type.startswith("image/"):
                return JSONResponse(
                    status_code=400,
                    content={'success': False, 'error': '仅支持 JPG、PNG、GIF、WebP、JFIF 图片'},
                )
            # 兼容浏览器上传 image/* 但文件名没有有效扩展名的 Blob。
            ext = ".png"
        # jfif 内容即标准 JPEG，保存前归一化为 .jpg（/upload/ 目录不残留 .jfif 文件）
        if ext == ".jfif":
            ext = ".jpg"
        size_config_key = 'max_image_size_mb'
        max_size_default = MediaConstants.STORYBOARD_IMAGE_MAX_SIZE_MB_DEFAULT

    max_size_mb = await asyncio.to_thread(
        get_dynamic_config_value,
        'upload',
        size_config_key,
        default=max_size_default,
    )
    try:
        max_size_mb = float(max_size_mb)
    except (TypeError, ValueError):
        max_size_mb = max_size_default
    max_bytes = int(max_size_mb * 1024 * 1024)
    should_select = str(set_selected or "true").strip().lower() not in ("0", "false", "no")

    try:
        stored = await asyncio.to_thread(
            _store_storyboard_asset_file,
            file.file,
            asset_type,
            ext,
            max_bytes,
        )
    except StoryboardAssetUploadTooLarge:
        media_label = "视频" if is_video else "图片"
        return JSONResponse(
            status_code=400,
            content={'success': False, 'error': f'{media_label}大小不能超过 {max_size_mb:g}MB'},
        )
    except Exception as exc:
        logger.error("保存分镜上传文件失败 scene=%s: %s", scene_id, exc, exc_info=True)
        return JSONResponse(
            status_code=500,
            content={'success': False, 'error': f'上传失败: {exc}'},
        )

    abs_path = stored["abs_path"]
    if stored["size_bytes"] <= 0:
        await asyncio.to_thread(_remove_file_if_exists, abs_path)
        return JSONResponse(
            status_code=400,
            content={'success': False, 'error': '文件内容为空'},
        )

    video_info = None
    if is_video:
        video_info = await get_video_info(abs_path)
        if not video_info or not video_info.get("width") or not video_info.get("height"):
            await asyncio.to_thread(_remove_file_if_exists, abs_path)
            return JSONResponse(
                status_code=400,
                content={'success': False, 'error': '无法识别该视频，请上传有效的 MP4 或 WebM 文件'},
            )

        max_duration = await asyncio.to_thread(
            get_dynamic_config_value,
            'upload',
            'max_video_duration_seconds',
            default=MediaConstants.STORYBOARD_VIDEO_MAX_DURATION_SECONDS_DEFAULT,
        )
        try:
            max_duration = float(max_duration)
        except (TypeError, ValueError):
            max_duration = MediaConstants.STORYBOARD_VIDEO_MAX_DURATION_SECONDS_DEFAULT
        duration = float(video_info.get("duration") or 0)
        if max_duration > 0 and duration > max_duration:
            await asyncio.to_thread(_remove_file_if_exists, abs_path)
            return JSONResponse(
                status_code=400,
                content={'success': False, 'error': f'视频时长不能超过 {max_duration:g} 秒'},
            )

    try:
        # 手工上传文件由当前 Web 服务提供，必须使用同源相对 URL。
        # 若拼接配置中的 server.host（常为 localhost），通过域名或反向代理访问时
        # 浏览器会请求用户本机，导致数据库已有视频但候选区加载失败。
        result_url = build_upload_url(
            *stored["subdir_parts"],
            stored["filename"],
        )

        def _create_asset() -> int:
            asset_id = StoryboardSceneAssetModel.create(
                scene_id=scene_id,
                asset_type=asset_type,
                ai_tool_id=None,
                result_url=result_url,
            )
            if should_select:
                StoryboardSceneAssetModel.set_selected(scene_id, asset_type, asset_id)
            StoryboardSceneModel.update(scene_id, last_modified_user_id=user_id)
            return asset_id

        asset_id = await asyncio.to_thread(_create_asset)
    except Exception as exc:
        await asyncio.to_thread(_remove_file_if_exists, abs_path)
        logger.error("登记分镜上传资产失败 scene=%s: %s", scene_id, exc, exc_info=True)
        return JSONResponse(
            status_code=500,
            content={'success': False, 'error': f'上传失败: {exc}'},
        )

    payload: Dict[str, Any] = {
        "asset_id": asset_id,
        "result_url": result_url,
        "asset_type": asset_type,
        "selected": should_select,
        "size_bytes": stored["size_bytes"],
    }
    if video_info:
        payload["video"] = {
            "width": video_info.get("width"),
            "height": video_info.get("height"),
            "duration": video_info.get("duration"),
        }
    return JSONResponse({'success': True, **payload})


@router.delete('/scene/{scene_id}/asset/{asset_id}')
@require_permission("storyboard:update")
async def delete_scene_asset(
    request: Request,
    scene_id: int,
    asset_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """删除分镜图片/视频候选，并原子维护该类型的选中指针。"""
    user_id = get_user_id_from_header(user_id)
    _, err = await _ensure_scene_access(scene_id, user_id, Action.EDIT)
    if err:
        return err

    try:
        result = await asyncio.to_thread(
            delete_storyboard_scene_asset,
            scene_id,
            asset_id,
            user_id,
        )
    except StoryboardAssetDeleteError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                'success': False,
                'error_code': exc.error_code,
                'error': exc.message,
            },
        )
    except Exception as exc:
        logger.error(
            "删除分镜候选失败 scene=%s asset=%s: %s",
            scene_id,
            asset_id,
            exc,
            exc_info=True,
        )
        return JSONResponse(
            status_code=500,
            content={'success': False, 'error': '删除候选失败，请稍后重试'},
        )

    file_removed = False
    if result.get("should_remove_local_file"):
        try:
            file_removed = await asyncio.to_thread(
                _remove_deleted_storyboard_asset_file,
                result.get("result_url") or "",
                result.get("asset_type") or "",
            )
        except Exception:
            # 数据库删除已提交，文件清理只能 best-effort，不能把成功操作伪装成失败。
            logger.warning(
                "清理已删除分镜候选文件失败 scene=%s asset=%s",
                scene_id,
                asset_id,
                exc_info=True,
            )

    result.pop("result_url", None)
    result.pop("should_remove_local_file", None)
    result["file_removed"] = file_removed
    return JSONResponse(result)


@router.post('/dialogue/{dialogue_id}/audio/select')
@require_permission("storyboard:update")
async def select_dialogue_audio(
    request: Request,
    dialogue_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """设置对话当前选中的配音。Body: {dialogue_audio_id}"""
    user_id = get_user_id_from_header(user_id)
    dialogue, scene, err = await _ensure_dialogue_access(dialogue_id, user_id, Action.EDIT)
    if err:
        return err

    data = await request.json()
    dialogue_audio_id = data.get('dialogue_audio_id')
    if not dialogue_audio_id:
        return JSONResponse(status_code=400, content={'error': 'dialogue_audio_id is required'})

    da = await asyncio.to_thread(StoryboardDialogueAudioModel.get_by_id, dialogue_audio_id)
    if not da or da.dialogue_id != dialogue_id:
        return JSONResponse(status_code=400, content={'error': '配音记录不属于该对话'})

    await asyncio.to_thread(
        StoryboardDialogueAudioModel.set_selected, dialogue_id, dialogue_audio_id
    )

    # 切换选中配音后，联动重算分镜时长（覆盖"用户手动选另一条已完成配音"的场景）。
    # best-effort，失败仅记日志，不阻塞选中操作本身。
    try:
        await recalc_scene_duration_if_all_completed(scene.id)
    except Exception as e:
        logger.warning(f"[select_dialogue_audio] scene={scene.id} 联动重算分镜时长失败: {e}")

    return JSONResponse({'success': True, 'selected_audio_id': dialogue_audio_id})


# ==================== 导出操作 ====================

@router.get('/export-job/{job_id}')
@require_permission("storyboard:export")
async def get_export_job(
    request: Request,
    job_id: str,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """查询导出任务状态（完整视频异步 job）。"""
    user_id = get_user_id_from_header(user_id)
    from services.storyboard_export_service import get_job

    job = await asyncio.to_thread(get_job, job_id)
    if not job:
        return JSONResponse(status_code=404, content={'error': '导出任务不存在'})
    if int(job.get('user_id') or 0) != int(user_id):
        return JSONResponse(status_code=403, content={'error': '无权查看该导出任务'})
    # 不回传内部本地路径
    public = {k: v for k, v in job.items() if not str(k).startswith('_')}
    return JSONResponse({'success': True, **public})


@router.post('/{storyboard_id:int}/export-full-video')
@require_permission("storyboard:export")
async def export_full_video(
    request: Request,
    storyboard_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """
    导出完整视频：后台合成后上传 CDN，立即返回 job_id。
    前端轮询 GET /api/storyboard/export-job/{job_id} 获取 download_url。

    Body 可选:
        include_subtitles: bool  默认 true，硬烧对白字幕
        clip_to_audio_duration: bool  可选；Web 导出传当前设置，统一覆盖各分镜历史快照
        subtitle_mode: str       "smart"（默认，按语音时间轴逐句显示）| "block"（整条对白分页）
        subtitle_side_margin: float  字幕左右边距比例 0~0.18（前端字幕设置透传，缺省用默认值）
    """
    user_id = get_user_id_from_header(user_id)
    sb = await asyncio.to_thread(StoryboardModel.get_by_id, storyboard_id)
    if not sb:
        return JSONResponse(status_code=404, content={'error': '故事板不存在'})

    ensure_resource_access(sb, user_id, Action.VIEW, "故事板")

    include_subtitles = True
    subtitle_mode = None
    subtitle_side_margin = None
    clip_to_audio_duration = None
    try:
        body = await request.json()
        if isinstance(body, dict):
            if 'include_subtitles' in body:
                include_subtitles = bool(body.get('include_subtitles'))
            if 'clip_to_audio_duration' in body:
                clip_to_audio_duration = bool(body.get('clip_to_audio_duration'))
            if 'subtitle_mode' in body:
                subtitle_mode = str(body.get('subtitle_mode') or '').strip().lower() or None
            if body.get('subtitle_side_margin') is not None:
                subtitle_side_margin = float(body.get('subtitle_side_margin'))
    except (TypeError, ValueError):
        pass
    except Exception:
        pass

    from services.storyboard_export_service import (
        create_job,
        update_job,
        make_work_dir,
        cleanup_dir,
        collect_export_plan,
        materialize_package_files,
        build_merged_video,
        upload_local_file_to_cdn,
    )
    import os

    job = await asyncio.to_thread(create_job, storyboard_id, "full_video", user_id)
    job_id = job["job_id"]

    async def _run():
        work = None
        local_path = None
        try:
            await asyncio.to_thread(update_job, job_id, status="running", progress=5)

            def _compose():
                nonlocal work, local_path
                work = make_work_dir(storyboard_id)
                plan = collect_export_plan(storyboard_id)
                if not plan.scenes:
                    raise RuntimeError("故事板没有分镜，无法导出")
                update_job(job_id, progress=15)
                materialize_package_files(plan, os.path.join(work, "package"))
                update_job(job_id, progress=45)
                subtitle_options = {
                    "mode": subtitle_mode,
                    "side_margin_ratio": subtitle_side_margin,
                }
                local_path = build_merged_video(
                    plan, work, burn_subtitles=include_subtitles,
                    subtitle_options=subtitle_options,
                    clip_to_audio_duration_override=clip_to_audio_duration,
                )
                update_job(job_id, progress=80, filename=os.path.basename(local_path))
                return local_path

            local_path = await asyncio.to_thread(_compose)
            update_job(job_id, status="uploading", progress=85)
            download_url, filename = await upload_local_file_to_cdn(
                local_path, content_type="video/mp4"
            )
            await asyncio.to_thread(
                update_job,
                job_id,
                status="completed",
                progress=100,
                download_url=download_url,
                filename=filename,
                error=None,
            )
        except Exception as e:
            logger.exception(f"export-full-video job={job_id} failed: {e}")
            await asyncio.to_thread(
                update_job, job_id, status="failed", progress=100, error=str(e)
            )
        finally:
            if work:
                await asyncio.to_thread(cleanup_dir, work)

    # 后台跑，不阻塞请求
    asyncio.create_task(_run())

    return JSONResponse({
        'success': True,
        'job_id': job_id,
        'status': 'pending',
        'message': '完整视频导出任务已提交，请轮询导出进度',
    })


@router.post('/{storyboard_id:int}/export-all-scenes')
@require_permission("storyboard:export")
async def export_all_scenes(
    request: Request,
    storyboard_id: int,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """
    导出素材包 zip（分镜N 视频/图 + 分镜N_M.wav），上传 CDN 后返回 download_url。
    流程对齐剧本世界导出 export-world。
    """
    user_id = get_user_id_from_header(user_id)
    sb = await asyncio.to_thread(StoryboardModel.get_by_id, storyboard_id)
    if not sb:
        return JSONResponse(status_code=404, content={'error': '故事板不存在'})

    ensure_resource_access(sb, user_id, Action.VIEW, "故事板")

    from services.storyboard_export_service import (
        make_work_dir,
        cleanup_dir,
        collect_export_plan,
        build_package_zip,
        upload_local_file_to_cdn,
    )
    import os

    work = None
    zip_path = None
    try:
        def _pack():
            nonlocal work, zip_path
            work = make_work_dir(storyboard_id)
            plan = collect_export_plan(storyboard_id)
            if not plan.scenes:
                raise RuntimeError("故事板没有分镜，无法导出")
            zip_path = build_package_zip(plan, work)
            return zip_path

        zip_path = await asyncio.to_thread(_pack)
        download_url, filename = await upload_local_file_to_cdn(
            zip_path, content_type="application/zip"
        )
        return JSONResponse({
            'success': True,
            'download_url': download_url,
            'filename': filename,
        })
    except FileNotFoundError as e:
        return JSONResponse(status_code=404, content={'success': False, 'error': str(e)})
    except Exception as e:
        logger.exception(f"export-all-scenes storyboard={storyboard_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={'success': False, 'error': str(e) or '导出素材包失败'},
        )
    finally:
        if work:
            await asyncio.to_thread(cleanup_dir, work)


# [shot-conformity] 独立模块（services/shot_conformity）挂点：挂载模块自带路由
# （/api/storyboard/shot-conformity/*）。分镜访问校验在此注入，模块本身不 import
# 本文件。迁移/摘除模块时删除本段与上方 import、get_scene_task_status 内的派发一行、
# server.py 里的调用。


def mount_shot_conformity_router(app) -> bool:
    """[shot-conformity] 把成图审查路由挂到 app（按 app 幂等），返回是否已挂载。

    两个不能违背的时序约束：

    1. 必须在商业 Provider 注册之后调用，不能放在模块顶层：本文件在 server.py
       中先于 enterprise_loader.load(app) 导入，导入期 Provider 必为空，路由会
       被当成社区版永久跳过，而注册之后没有补挂载的调用点（2026-12-06 事故：
       商业版 POST /shot-conformity/scenes/{id}/review 405、GET 404，
       /api/edition 能力位却为 true）。
    2. 必须直接挂到 app，不能挂到本模块的 router：server.py 在 enterprise 加载
       之前已经 app.include_router(router)，而 include_router 是逐条复制而非
       引用——之后再往 router 上追加的路由不会出现在 app 的路由表里。

    社区版（未注册 Provider）保持不挂载，由 /api/edition 能力位
    storyboard_spatial_generation 同步前端。
    """
    if getattr(app.state, "shot_conformity_mounted", False):
        return True
    try:
        review_router = build_shot_conformity_router(ensure_scene_access=_ensure_scene_access)
    except StoryboardEnterpriseFeatureRequired:
        logger.info("[shot-conformity] 商业 Provider 未注册，审查路由跳过挂载")
        return False
    app.include_router(review_router, prefix=router.prefix)
    app.state.shot_conformity_mounted = True
    return True
