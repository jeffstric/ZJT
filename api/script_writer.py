"""
Script Writer API 集成模块
将 script_writer 的 Flask API 集成到 FastAPI 中
"""

import os
import re
import json
import time
import shutil
import logging
import threading
import uuid
import asyncio
from typing import Optional, Dict, Any, List
from datetime import datetime
from urllib.parse import unquote, urlsplit
from fastapi import APIRouter, Request, Query as QueryParam, Header, HTTPException, UploadFile, File, Form
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel
from perseids_server.utils.permission import require_permission
from config.config_util import get_dynamic_config_value, get_config
from utils.media_upload import resolve_upload_limit_mb
from config.unified_config import ImageMode, TaskCategory, UnifiedConfigRegistry
from config.constant import (
    Action,
    StoryType,
    MediaGenerationMode,
    MediaGenerationSurface,
    MediaGenerationType,
    DEFAULT_TEXT_TO_IMAGE_TASK_ID,
    PERSEIDS_ERR_INVALID_AUTH_TOKEN,
    ERROR_CODE_TOKEN_EXPIRED,
    ERROR_CODE_AUTH_SERVICE_UNAVAILABLE,
    IMAGE_STYLE_LLM_TIMEOUT,
    IMAGE_STYLE_PREFERRED_MODEL,
    IMAGE_STYLE_PREFERRED_VENDOR,
    USER_MODULE_DB_OPERATION_TIMEOUT_SECONDS,
    VL_MODEL_PREFERRED_DEFAULT,
    AGENT_UPLOAD_STORYBOARD_SESSION_ID,
    STORYBOARD_UPLOAD_PIC_RELATIVE_DIR,
    UploadPathConstants,
    WORLD_IMPORT_JOB_DIR_NAME,
    WORLD_IMPORT_JOB_READ_RETRIES,
    WORLD_IMPORT_JOB_READ_RETRY_INTERVAL,
    WORLD_IMPORT_JOB_TTL,
    WORLD_IMPORT_JOB_CLEANUP_INTERVAL,
    WORLD_IMPORT_KEY_PREFIX,
    MATERIAL_LANGUAGE_LOCALE_FALLBACK,
    MATERIAL_OUTPUT_LANGUAGE_MAX_LENGTH,
    OUTPUT_LANGUAGE_INSTRUCTION_TEMPLATE,
    SSE_STREAM_SEND_TIMEOUT_SECONDS,
    UPLOAD_MAX_VIDEO_DURATION_SECONDS_DEFAULT,
    VideoScriptExtractConstants,
)
from api.auth_identity import resolve_authorization_user_id
from model.user_tokens import UserTokensModel
from model.users import UsersModel
from perseids_server.utils.auth_identity import (
    get_auth_user_id,
    ensure_owner,
    check_claimed_user_id,
    normalize_authorization_token,
)
from config.model_catalog import ModelScene, annotate_llm_models, build_tracks_payload
from config.tts_constants import ReferenceAudioConstants
from utils.resource_access import get_user_id_from_header, ensure_world_access
from utils.reference_audio_util import get_reference_audio_implementation
from task.audio_task import analyze_character_voice
from services.reference_images_merge import merge_published_entries, parse_reference_images
from services.storyboard_spatial import (
    schedule_auto_generate_photo_top_view,
    schedule_auto_generate_scene_wide,
    schedule_auto_generate_world,
)
from services.storyboard_spatial.env_glbs import normalize_env_glb_url
from llm.llm_client_factory import get_available_models, get_llm_client

# ==================== 加载 API 配置 ====================
def _load_api_config():
    """从统一配置加载 API 配置到环境变量"""
    # 设置 Google Gemini API
    google_api_key = get_dynamic_config_value('llm', 'google', 'api_key', default=None)
    google_base_url = get_dynamic_config_value('llm', 'google', 'gemini_base_url', default=None)
    
    if google_api_key:
        os.environ.setdefault('GOOGLE_API_KEY', google_api_key)
        os.environ.setdefault('GEMINI_API_KEY', google_api_key)
    if google_base_url:
        os.environ.setdefault('GOOGLE_GEMINI_BASE_URL', google_base_url)
    
    logging.info("API config loaded from unified config")

# 启动时加载配置
_load_api_config()

# 导入数据模型
from model.world import WorldModel
from model.script import ScriptModel
from model.character import CharacterModel
from services.character_appearance_anchor_service import schedule_anchor_refresh
from model.location import LocationModel
from model.props import PropsModel
from model.vendor_model import VendorModelModel

# 导入服务
from perseids_server.client import async_make_perseids_request
from services.media_generation_preference_service import (
    MediaGenerationPreferenceError,
    MediaGenerationPreferenceService,
)
from services.vl_gateway import call_vl as _vl_call
from services.vl_gateway import image_url_to_base64 as _vl_image_url_to_base64
from services.video_script_extract_service import create_extract_task, get_extract_task
from utils.project_path import resolve_upload_url_to_local_path

# 导入智能体系统
from script_writer_core.agents import TaskManager, TaskStatus, ToolExecutor
from script_writer_core.chat_session import ChatSession
from script_writer_core.file_manager import EntityNameValidationError, FileManager
from script_writer_core.skill_loader import SkillLoader
from utils.file_storage import get_file_storage
from utils.conversation_history import append_message_if_not_duplicate
from utils.sse import format_sse_event, parse_last_event_id
from config.constant import MediaConstants
from utils.video_compressor import get_video_info, is_reference_video_pixel_count_valid
logger = logging.getLogger(__name__)

# 创建路由器
router = APIRouter(prefix="/api", tags=["script_writer"])

# 会话存储（数据库 + 可选内存缓存）
# 使用数据库存储支持多 worker 进程间会话共享
from script_writer_core.session_storage import SessionStorage
session_storage = SessionStorage(use_cache=True, cache_ttl=300)

# 用户偏好存储：数据库是唯一数据源，不使用永久进程内缓存。
from model.user_preferences import (
    UserPreferencesModel,
    PREF_TYPE_TEXT_TO_IMAGE_MODEL,
    PREF_TYPE_IMAGE_PREFERENCES,
    PREF_TYPE_VIDEO_PREFERENCES,
    PREF_TYPE_TEXT_TO_VIDEO_MODEL,
    PREF_TYPE_IMAGE_TO_VIDEO_MODEL,
    PREF_TYPE_DEFAULT_LLM_MODEL,
    PREF_TYPE_VL_MODEL,
)
# 生图模型设置范围：session=本对话草稿；world_default=世界默认（新会话种子）
IMAGE_MODEL_SCOPE_SESSION = "session"
IMAGE_MODEL_SCOPE_WORLD_DEFAULT = "world_default"


def _get_text_to_image_models_from_config():
    """从统一配置获取文生图模型列表"""
    from config.unified_config import UnifiedConfigRegistry, TaskCategory
    configs = UnifiedConfigRegistry.get_by_category(TaskCategory.TEXT_TO_IMAGE)
    return {
        c.id: {
            "name": c.name,
            "computing_power": c.get_computing_power(),
            "supports_grid_image": c.supports_grid_image,
            "short_key": getattr(c, "short_key", None) or c.key,
            "key": c.key,
        }
        for c in configs if c.enabled
    }


def get_text_to_image_model_id(user_id: str, world_id: str) -> int:
    """读取兼容偏好；数据库是唯一数据源，不使用进程内永久缓存。"""
    pref = UserPreferencesModel.get(user_id, world_id, PREF_TYPE_TEXT_TO_IMAGE_MODEL)
    if pref and pref.config_value is not None:
        result = pref.get_value()
        if isinstance(result, int):
            return result
    return DEFAULT_TEXT_TO_IMAGE_TASK_ID


def set_text_to_image_model_id(user_id: str, world_id: str, task_id: int):
    """设置用户在指定世界的生图模型 task_id（legacy 偏好）"""
    UserPreferencesModel.upsert(user_id, world_id, PREF_TYPE_TEXT_TO_IMAGE_MODEL, task_id)


def _sync_image_model_to_media_pref_world_default(user_id: str, world_id: str, task_id: int) -> None:
    """将生图模型写入 marketing_ui image 槽位（世界默认）。不兼容的模式跳过。"""
    for mode in (MediaGenerationMode.TEXT_TO_IMAGE, MediaGenerationMode.IMAGE_EDIT):
        try:
            existing = MediaGenerationPreferenceService.get_profile(
                user_id,
                world_id,
                MediaGenerationSurface.MARKETING_UI,
                MediaGenerationType.IMAGE,
                mode,
                initialize=False,
            ) or {}
            profile = {
                key: value
                for key, value in existing.items()
                if key in MediaGenerationPreferenceService.PROFILE_FIELDS and value is not None
            }
            profile['task_id'] = int(task_id)
            MediaGenerationPreferenceService.save_profile(
                user_id,
                world_id,
                MediaGenerationSurface.MARKETING_UI,
                MediaGenerationType.IMAGE,
                mode,
                profile,
            )
        except (MediaGenerationPreferenceError, ValueError, TypeError) as mode_err:
            logger.warning(
                '写入世界默认生图 media_pref 跳过: user_id=%s world_id=%s mode=%s task_id=%s err=%s',
                user_id, world_id, mode, task_id, mode_err,
            )


def get_default_llm_model(user_id: str, world_id: str) -> Optional[Dict[str, Any]]:
    """读取世界级默认对话模型。
    
    如果数据库没有配置，使用回退逻辑选择默认模型（与前端 pickPreferredCreationDefaultLlmKey 逻辑一致）：
    1. 首选供应商 + 首选模型
    2. 首选供应商 + 任意模型
    3. 列表第一项
    """
    pref = UserPreferencesModel.get(str(user_id), str(world_id), PREF_TYPE_DEFAULT_LLM_MODEL)
    if not pref or pref.config_value is None:
        # 数据库没有配置，使用回退逻辑
        return _get_fallback_default_llm_model()
    value = pref.get_value()
    if isinstance(value, dict) and value.get('model'):
        return value
    return None


def _get_fallback_default_llm_model() -> Optional[Dict[str, Any]]:
    """回退逻辑：当数据库没有配置时，选择默认模型。

    优先走场景目录的性价比档（llm.chat / deepseek-v4-flash），
    再回退 DEFAULT_LLM_MODEL_*，最后列表第一项。
    """
    try:
        from llm.llm_client_factory import get_available_models as _get_available_models
        from config.constant import DEFAULT_LLM_MODEL_PREFERRED_VENDORS, DEFAULT_LLM_MODEL_PREFERRED_MODEL
        from config.model_catalog import ModelScene, resolve_track_item
        import asyncio
        
        # 获取可用模型列表
        result = asyncio.run(_get_available_models())
        models = result.get('models', []) if isinstance(result, dict) else []
        
        if not models:
            return None

        hit, _track = resolve_track_item(ModelScene.LLM_CHAT, models, kind="llm")
        if hit:
            return {
                'model': hit.get('name'),
                'model_id': hit.get('id') if hit.get('id') is not None else hit.get('model_id'),
                'vendor_id': hit.get('vendor_id'),
                'name': hit.get('name'),
            }
        
        # 辅助函数
        def vendor_of(m):
            return (m.get('vendor_name') or '').lower()
        
        def model_of(m):
            return (m.get('name') or m.get('model') or '').lower()
        
        # 1. 首选供应商 + 首选模型
        for preferred_vendor in DEFAULT_LLM_MODEL_PREFERRED_VENDORS:
            found = next((m for m in models if vendor_of(m) == preferred_vendor and DEFAULT_LLM_MODEL_PREFERRED_MODEL in model_of(m)), None)
            if found:
                return {'model': found['name'], 'model_id': found.get('id'), 'vendor_id': found.get('vendor_id'), 'name': found['name']}
        
        # 2. 首选供应商 + 任意模型
        for preferred_vendor in DEFAULT_LLM_MODEL_PREFERRED_VENDORS:
            found = next((m for m in models if vendor_of(m) == preferred_vendor), None)
            if found:
                return {'model': found['name'], 'model_id': found.get('id'), 'vendor_id': found.get('vendor_id'), 'name': found['name']}
        
        # 3. 列表第一项
        first = models[0]
        return {'model': first['name'], 'model_id': first.get('id'), 'vendor_id': first.get('vendor_id'), 'name': first['name']}
        
    except Exception as e:
        logger.warning(f"回退选择默认 LLM 模型失败：{e}")
        return None


def set_default_llm_model(user_id: str, world_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """写入世界级默认对话模型。"""
    normalized = {
        'model': str(payload.get('model') or ''),
        'model_id': int(payload['model_id']) if payload.get('model_id') not in (None, '') else None,
        'vendor_id': int(payload['vendor_id']) if payload.get('vendor_id') not in (None, '') else None,
        'name': payload.get('name') or payload.get('model') or '',
    }
    if not normalized['model']:
        raise ValueError('model 不能为空')
    UserPreferencesModel.upsert(
        str(user_id), str(world_id), PREF_TYPE_DEFAULT_LLM_MODEL, normalized
    )
    return normalized


def get_image_preferences(user_id: str, world_id: str) -> Dict[str, str]:
    """获取用户在指定世界的图片偏好（比例、分辨率）"""
    pref = UserPreferencesModel.get(user_id, world_id, PREF_TYPE_IMAGE_PREFERENCES)
    if pref and pref.config_value is not None:
        result = pref.get_value()
        if isinstance(result, dict):
            return result
    return {}


def set_image_preferences(user_id: str, world_id: str, prefs: Dict[str, str]):
    """设置用户在指定世界的图片偏好"""
    UserPreferencesModel.upsert(user_id, world_id, PREF_TYPE_IMAGE_PREFERENCES, prefs)


def get_video_preferences(user_id: str, world_id: str) -> Dict[str, str]:
    """获取用户在指定世界的视频偏好（比例、时长）"""
    pref = UserPreferencesModel.get(user_id, world_id, PREF_TYPE_VIDEO_PREFERENCES)
    if pref and pref.config_value is not None:
        result = pref.get_value()
        if isinstance(result, dict):
            return result
    return {}


def set_video_preferences(user_id: str, world_id: str, prefs: Dict[str, str]):
    """设置用户在指定世界的视频偏好"""
    UserPreferencesModel.upsert(user_id, world_id, PREF_TYPE_VIDEO_PREFERENCES, prefs)


def build_video_duration_capabilities(user_id: str) -> str:
    """当前用户可用的视频模型及各自最长时长（[视频模型时长能力] 注入行内容）。

    智能体决定 clip 时长/分段数时的能力依据（拉长优先策略见
    enterprise/sops/sop-article-to-video.md §0/§2：单 clip 拉满所选模型最大时长，
    避免拆段导致前后语义割裂）。实现方可用性按用户查库（同步），
    调用方须放 asyncio.to_thread。返回空串表示无可用视频模型（不注入）。
    """
    from config.unified_config import UnifiedConfigRegistry, TaskCategory
    from task.visual_drivers.driver_factory import VideoDriverFactory

    entries: Dict[int, str] = {}
    for category in (TaskCategory.TEXT_TO_VIDEO, TaskCategory.IMAGE_TO_VIDEO):
        for cfg in UnifiedConfigRegistry.get_by_category(category):
            if not cfg.enabled or cfg.hidden or cfg.id in entries:
                continue
            durations = getattr(cfg, 'supported_durations', None) or []
            implementation = None
            try:
                implementation = VideoDriverFactory.get_implementation_for_user(cfg.id, str(user_id))
                if implementation is None:
                    continue
            except Exception:
                pass  # 可用性查询失败按可用纳入，与 marketing_video_tools._is_task_available 口径一致
            if implementation:
                durations = UnifiedConfigRegistry.get_duration_options_for_implementation(
                    cfg, implementation,
                ) or durations
            if not durations:
                continue
            variant = getattr(cfg, 'variant_label', '') or ''
            label = f"{cfg.name}({variant})" if variant else cfg.name
            entries[cfg.id] = f"{cfg.id}={label}(最长{max(int(d) for d in durations)}s)"
    if not entries:
        return ''
    return '、'.join(entries[tid] for tid in sorted(entries))


# 时长能力行缓存：任务创建高频调用，未命中时 22 个模型逐个查实现方可用性
# （每个模型内部各查一次 users 表偏好，同一用户行被重复查 N 遍）；模型可用性
# 与偏好变化低频，60s TTL 足够新鲜（实现方启停后最长 1 分钟内生效）。
_VIDEO_DURATION_CAPS_TTL_SECONDS = 60
_video_duration_caps_cache: Dict[str, tuple] = {}
_video_duration_caps_cache_lock = threading.Lock()


def get_video_duration_capabilities_line(user_id: str) -> str:
    """带 60s TTL 缓存的 [视频模型时长能力] 注入行（并发安全，构建在锁外）。"""
    now = time.monotonic()
    with _video_duration_caps_cache_lock:
        cached = _video_duration_caps_cache.get(user_id)
        if cached and cached[0] > now:
            return cached[1]
    line = build_video_duration_capabilities(user_id)
    with _video_duration_caps_cache_lock:
        _video_duration_caps_cache[user_id] = (now + _VIDEO_DURATION_CAPS_TTL_SECONDS, line)
    return line


def get_text_to_video_model_id(user_id: str, world_id: str) -> Optional[int]:
    """获取用户在指定世界的文生视频模型 task_id"""
    pref = UserPreferencesModel.get(user_id, world_id, PREF_TYPE_TEXT_TO_VIDEO_MODEL)
    if pref and pref.config_value is not None:
        result = pref.get_value()
        if isinstance(result, int):
            return result
    return None


def set_text_to_video_model_id(user_id: str, world_id: str, task_id: int):
    """设置用户在指定世界的文生视频模型 task_id"""
    UserPreferencesModel.upsert(user_id, world_id, PREF_TYPE_TEXT_TO_VIDEO_MODEL, task_id)


def get_image_to_video_model_id(user_id: str, world_id: str) -> Optional[int]:
    """获取用户在指定世界的图生视频模型 task_id"""
    pref = UserPreferencesModel.get(user_id, world_id, PREF_TYPE_IMAGE_TO_VIDEO_MODEL)
    if pref and pref.config_value is not None:
        result = pref.get_value()
        if isinstance(result, int):
            return result
    return None


def set_image_to_video_model_id(user_id: str, world_id: str, task_id: int):
    """设置用户在指定世界的图生视频模型 task_id"""
    UserPreferencesModel.upsert(user_id, world_id, PREF_TYPE_IMAGE_TO_VIDEO_MODEL, task_id)


def get_vl_model_preference(user_id: str, world_id: str) -> Optional[Dict[str, Any]]:
    """获取用户在指定世界的 VL 模型偏好：{model, model_id, vendor_id}

    画风识别（识别模型下拉）与资产检查专家（asset-readiness-checker）等看图场景共用；
    无偏好时返回 None，由调用方回落 config/constant.py VL_MODEL_PREFERRED_DEFAULT。
    """
    pref = UserPreferencesModel.get(user_id, world_id, PREF_TYPE_VL_MODEL)
    if pref and pref.config_value is not None:
        value = pref.get_value()
        if isinstance(value, dict) and value.get('model'):
            return value
    return None


def set_vl_model_preference(user_id: str, world_id: str, model: str,
                            model_id: Optional[int] = None, vendor_id: Optional[int] = None) -> bool:
    """保存用户在指定世界的 VL 模型偏好（画风识别处切换模型时调用）"""
    if not model:
        return False
    UserPreferencesModel.upsert(user_id, world_id, PREF_TYPE_VL_MODEL, {
        'model': str(model),
        'model_id': int(model_id) if model_id is not None else None,
        'vendor_id': int(vendor_id) if vendor_id is not None else None,
    })
    return True


def _session_expire_hours(session_type: int) -> int:
    """按会话类型返回过期时长（小时）"""
    from config.constant import SessionHistoryConstants
    return (SessionHistoryConstants.SESSION_EXPIRE_HOURS_MARKETING
            if session_type == 2 else SessionHistoryConstants.SESSION_EXPIRE_HOURS_SCRIPT)


def _extend_session_expiry(session_id: str, session_type: int):
    """用户产生新消息活动时顺延会话过期时间（同步函数，需用 asyncio.to_thread 调用）"""
    from datetime import timedelta
    from model.chat_sessions import ChatSessionsModel
    expires_at = datetime.now() + timedelta(hours=_session_expire_hours(session_type))
    ChatSessionsModel.update_metadata(session_id=session_id, expires_at=expires_at)


# 全局组件
task_manager = TaskManager()
# 指定项目根目录作为 base_dir，确保文件保存到正确位置
from utils.project_path import get_project_root
project_root = get_project_root()
file_manager = FileManager(base_dir=project_root)
tool_executor = ToolExecutor(file_manager=file_manager)

# 设置 mcp_tool 的全局 file_manager
from script_writer_core.mcp_tool import set_file_manager
from script_writer_core.mcp_tool import _sanitize_filename
set_file_manager(file_manager)

# 设置 mcp_tool 的生图模型获取函数
from script_writer_core.mcp_tool import set_text_to_image_model_getter, set_image_preferences_getter, set_video_preferences_getter, set_text_to_video_model_getter, set_image_to_video_model_getter
set_text_to_image_model_getter(get_text_to_image_model_id)
set_image_preferences_getter(get_image_preferences)
set_video_preferences_getter(get_video_preferences)
set_text_to_video_model_getter(get_text_to_video_model_id)
set_image_to_video_model_getter(get_image_to_video_model_id)

# 加载智能体配置
import json
agents_config_path = os.path.join(os.path.dirname(__file__), '..', 'script_writer_core', 'config', 'agents_config.json')
try:
    with open(agents_config_path, 'r', encoding='utf-8') as f:
        agents_config = json.load(f)
    logger.info(f"Agents config loaded from {agents_config_path}")
except Exception as e:
    logger.warning(f"Failed to load agents_config.json: {e}, using defaults")
    agents_config = {
        "pm_agent": {
            "model": "gemini/gemini-2.0-flash-exp",
            "allowed_tools": ["skill", "ask_user"],
            "skills": ["script-orchestrator"],
            "max_consecutive_failures": 3,
            "max_total_failures": 7
        },
        "expert_agents": {}
    }

# ==================== 辅助函数 ====================

async def verify_auth_token(user_id: str, auth_token: str) -> tuple[bool, Optional[dict]]:
    """
    验证 auth_token 是否属于指定用户（本地强校验）

    - token 缺失/为空 → 拒绝（不再放行）
    - token 无效/过期/被顶号（user_tokens 单会话，旧 token 被删即查不到）→ TOKEN_EXPIRED(401)
    - token 属主与 user_id 不符 → TOKEN_EXPIRED(401)

    Args:
        user_id: 声明的用户ID
        auth_token: 认证令牌

    Returns:
        tuple: (success: bool, error_response: dict or None)
    """
    token = str(auth_token or '').strip()
    if not token:
        logger.warning(f"Token验证失败 - user_id: {user_id}, 缺少认证令牌")
        return False, {
            'success': False,
            'error': '登录已过期，请重新登录',
            'error_code': ERROR_CODE_TOKEN_EXPIRED,
            'token_expired': True
        }

    try:
        token_user_id = await asyncio.to_thread(UserTokensModel.get_user_id_by_token, token)
    except Exception as e:
        logger.error(f"Token验证异常 - user_id: {user_id}, 错误: {str(e)}")
        return False, {
            'success': False,
            'error': '认证服务暂时不可用，请稍后重试',
            'error_code': ERROR_CODE_AUTH_SERVICE_UNAVAILABLE,
            'message': f'验证服务异常: {str(e)}'
        }

    if not token_user_id:
        logger.warning(f"Token确证失效 - user_id: {user_id}")
        return False, {
            'success': False,
            'error': '登录已过期，请重新登录',
            'error_code': ERROR_CODE_TOKEN_EXPIRED,
            'token_expired': True
        }

    if str(token_user_id) != str(user_id).strip():
        logger.warning(f"Token属主不匹配 - token user: {token_user_id}, claimed user: {user_id}")
        return False, {
            'success': False,
            'error': '登录已过期，请重新登录',
            'error_code': ERROR_CODE_TOKEN_EXPIRED,
            'token_expired': True
        }

    logger.info(f"Token验证成功 - user_id: {user_id}")
    return True, None


def resolve_request_auth_token(
    request: Request,
    body_token: str = "",
    session_token: str = "",
) -> str:
    """解析本次请求应使用的 auth_token。

    优先级：Authorization 头（含 cookie 翻译中间件注入）> body > 会话存档。
    登录改为 HttpOnly cookie 后，复用会话时 chat_sessions.auth_token 仍是
    上次登录的旧值；单会话顶号会删掉旧 token，若发消息仍用会话存档会误报
    「登录已过期」。历史接口只走 header，所以页面能打开、一发送就过期。
    """
    header_token = normalize_authorization_token(request.headers.get("authorization"))
    if not header_token or header_token.lower() == "bearer":
        header_token = ""
    return header_token or str(body_token or "").strip() or str(session_token or "").strip()


def _auth_error_status_code(error_response: dict) -> int:
    """按 error_code 分流：认证服务自身故障 → 502；token 确证失效 → 401。"""
    if isinstance(error_response, dict) and error_response.get('error_code') == ERROR_CODE_AUTH_SERVICE_UNAVAILABLE:
        return 502
    return 401

async def check_computing_power(auth_token: str) -> tuple[bool, int, Optional[str]]:
    """
    检查用户算力
    
    Args:
        auth_token: 认证令牌
        
    Returns:
        tuple: (success: bool, computing_power: int, error_message: str or None)
    """
    if not auth_token:
        return True, 999999, None  # 无token时跳过检查
    
    try:
        headers = {'Authorization': f'Bearer {auth_token}'}
        success, message, response_data = await async_make_perseids_request(
            endpoint='user/check_computing_power',
            method='GET',
            headers=headers
        )
        
        if not success:
            # 依据源头 error_code 判定 token 确证失效（不做 message 文案匹配，
            # 避免算力不足/限额等含 "token"/"认证" 字样的错误被误判为登录失效）
            if isinstance(response_data, dict) and response_data.get('error_code') == PERSEIDS_ERR_INVALID_AUTH_TOKEN:
                return False, 0, f'TOKEN_EXPIRED: {message}'
            return False, 0, f'算力检查失败: {message}'
        
        computing_power = response_data.get('computing_power', 0) if isinstance(response_data, dict) else 0
        return True, computing_power, None
        
    except Exception as e:
        logger.error(f"算力检查异常: {str(e)}")
        return False, 0, f'算力检查异常: {str(e)}'

def _get_extra_valid_models_sync() -> tuple[List[str], List[str]]:
    """同步查询 aliyun 与本地服务（Ollama/vLLM）的可用模型（在 asyncio.to_thread 线程池中调用，
    避免 async 接口内同步查库阻塞 Event Loop）。返回 (aliyun_models, local_models)。"""
    aliyun_models: List[str] = []
    local_models: List[str] = []

    # 阿里云 Qwen 模型（如果配置了 API Key）
    try:
        from config.config_util import get_dynamic_config_value
        from model.model import ModelModel
        from model.vendor_model import VendorModelModel
        from model.vendor import VendorDAO
        qwen_api_key = get_dynamic_config_value('llm', 'qwen', 'api_key', default='')
        if qwen_api_key:
            all_vendor_models = VendorModelModel.get_all()
            # 动态查询 aliyun vendor_id，避免硬编码
            aliyun_vendor = next((v for v in VendorDAO.get_all() if v.vendor_name == 'aliyun'), None)
            aliyun_vendor_id = aliyun_vendor.id if aliyun_vendor else 2
            qwen_model_ids = list(set([vm.model_id for vm in all_vendor_models if vm.vendor_id == aliyun_vendor_id]))
            for mid in qwen_model_ids:
                local_model = ModelModel.get_by_id(mid)
                if local_model and local_model.supports_tools:
                    aliyun_models.append(local_model.model_name)
    except Exception as e:
        logger.warning(f"获取阿里云 Qwen 模型列表失败: {e}")

    # 本地服务模型（Ollama / vLLM，如果启用）
    try:
        from config.config_util import get_dynamic_config_value
        from model.model import ModelModel
        from model.vendor_model import VendorModelModel
        from model.vendor import VendorDAO
        all_vendor_models = VendorModelModel.get_all()
        all_vendors = VendorDAO.get_all()
        for local_vendor_name in ('ollama', 'vllm'):
            if not get_dynamic_config_value('llm', local_vendor_name, 'enabled', default=False):
                continue
            # 动态查询 vendor_id，避免硬编码
            local_vendor = next((v for v in all_vendors if v.vendor_name == local_vendor_name), None)
            if not local_vendor:
                continue
            local_model_ids = [vm.model_id for vm in all_vendor_models if vm.vendor_id == local_vendor.id]
            for mid in local_model_ids:
                local_model = ModelModel.get_by_id(mid)
                if local_model and local_model.supports_tools:
                    # 本地服务模型使用 "vendor:模型名" 前缀（供 LLMClientFactory 路由）
                    local_models.append(f"{local_vendor_name}:{local_model.model_name}")
    except Exception as e:
        logger.warning(f"获取本地服务模型列表失败: {e}")

    return aliyun_models, local_models


async def validate_model(model: str, auth_token: str) -> tuple[bool, List[str], Optional[str]]:
    """
    验证模型是否有效

    Args:
        model: 模型名称
        auth_token: 认证令牌

    Returns:
        tuple: (is_valid: bool, valid_models: list, error_message: str or None)
    """
    if not auth_token:
        return True, [], None  # 无token时跳过验证
    
    try:
        headers = {'Authorization': f'Bearer {auth_token}'}
        success, message, response_data = await async_make_perseids_request(
            endpoint='user/models',
            method='GET',
            headers=headers
        )
        
        if not success:
            logger.warning(f"获取模型列表失败: {message}")
            return False, [], f'无法验证模型有效性: {message}'
        
        # 获取有效的模型列表
        valid_models = []
        remote_models = response_data.get('models', []) if isinstance(response_data, dict) else []
        for model_info in remote_models:
            valid_models.append(model_info.get('model_name'))

        # 添加 aliyun 与本地服务（Ollama/vLLM）模型：同步查库放线程池，避免阻塞 Event Loop
        aliyun_models, local_models = await asyncio.to_thread(_get_extra_valid_models_sync)
        valid_models.extend(aliyun_models)
        valid_models.extend(local_models)

        # 验证用户选择的模型是否在有效列表中
        if model not in valid_models:
            logger.warning(f"用户尝试设置无效模型: {model}, 有效模型列表: {valid_models}")
            return False, valid_models, f'模型 "{model}" 不存在或不可用'

        return True, valid_models, None
        
    except Exception as e:
        logger.error(f"模型验证异常: {str(e)}")
        return False, [], f'模型验证异常: {str(e)}'

# ==================== 数据库同步函数 ====================

def sync_database_to_files(user_id: str, world_id: str, auth_token: str, force_overwrite: bool) -> dict:
    """
    从数据库同步数据到文件系统（JSON格式）
    
    Args:
        user_id: 用户ID
        world_id: 世界ID
        auth_token: 认证令牌
        force_overwrite: 是否强制覆盖（必填）
            - True: 强制覆盖，返回被覆盖的文件列表
            - False: 不覆盖有差异的文件，返回差异文件列表
    
    Returns:
        dict: {
            'success': bool,
            'diff_files': list,  # 存在差异的文件名列表
            'overwritten_files': list,  # 被覆盖的文件名列表（仅force_overwrite=True时）
            'skipped_files': list,  # 跳过的文件名列表（仅force_overwrite=False时）
            'local_only_files': list  # 本地存在但数据库不存在的文件列表
        }
    """
    result = {
        'success': True,
        'diff_files': [],
        'overwritten_files': [],
        'skipped_files': [],
        'local_only_files': []
    }
    
    if not user_id or not world_id:
        raise ValueError(f"user_id 和 world_id 不能为空: user_id={user_id}, world_id={world_id}")
    
    def compare_json_content(new_content: str, existing_content: str, file_name: str = "") -> bool:
        """比较两个JSON内容是否一致（忽略格式差异和时间戳字段）"""
        try:
            new_data = json.loads(new_content) if isinstance(new_content, str) else new_content
            existing_data = json.loads(existing_content) if isinstance(existing_content, str) else existing_content
            
            ignore_fields = {
                'created_at', 'update_time', 'create_time', 'updated_at',
                'user_id', 'world_id', 'type'
            }
            
            new_data_filtered = {k: v for k, v in new_data.items() if k not in ignore_fields}
            existing_data_filtered = {k: v for k, v in existing_data.items() if k not in ignore_fields}
            
            return new_data_filtered == existing_data_filtered
        except Exception as e:
            logger.error(f"比较JSON内容失败 ({file_name}): {e}")
            return new_content == existing_content
    
    try:
        from model.world import WorldModel
        from model.character import CharacterModel
        from model.location import LocationModel
        from model.script import ScriptModel
        from model.props import PropsModel
        from script_writer_core.mcp_tool import create_character_json, create_location_json, create_prop_json
        from pathlib import Path
        from config.constant import Edition

        # 空间隔离标志：仅独立空间模式（企业版且未开启 shared_space）才按 user_id 过滤记录。
        # 社区版/共享空间下 world 是多人共享的，记录的 user_id 可能是任意协作者，
        # 此处过滤会导致「删除暂存」时把别人创建的角色/场景/道具/剧本静默跳过、无法同步。
        # 该约定与各 Model.list_by_user() 中 is_space_isolated() 的判断保持一致。
        filter_by_user = Edition.is_space_isolated()

        base_path = file_manager._get_user_world_path(user_id, world_id)

        if force_overwrite:
            deleted_files = []
            directories_to_clean = ['worlds', 'characters', 'scripts', 'locations', 'props']
            
            for dir_name in directories_to_clean:
                dir_path = base_path / dir_name
                if dir_path.exists() and dir_path.is_dir():
                    for file_path in dir_path.glob('*.json'):
                        if not file_path.name.startswith('temp_'):
                            try:
                                file_path.unlink()
                                deleted_files.append(f"{dir_name}/{file_path.name}")
                            except Exception as e:
                                logger.error(f"删除文件失败 {file_path}: {e}")
            
            if deleted_files:
                logger.info(f"强制覆盖模式：已删除 {len(deleted_files)} 个现有文件")

        # 0. 同步世界信息
        world = WorldModel.get_by_id(int(world_id))
        if world:
            world_data = {
                'id': world.id,
                'name': world.name,
                'story_outline': world.story_outline,
                'story_type': getattr(world, 'story_type', 'dialogue'),
                'visual_style': world.visual_style,
                'era_environment': world.era_environment,
                'color_language': world.color_language,
                'user_id': world.user_id
            }
            new_world_json = json.dumps(world_data, ensure_ascii=False, indent=2)
            world_file = base_path / "worlds" / f"world_{world_id}.json"
            file_name = f"world_{world_id}.json"
            
            if world_file.exists():
                existing_content = world_file.read_text(encoding='utf-8')
                if not compare_json_content(new_world_json, existing_content, file_name):
                    if force_overwrite:
                        file_manager.save_world(world_data, user_id, world_id)
                        result['diff_files'].append(file_name)
                        result['overwritten_files'].append(file_name)
                    else:
                        result['diff_files'].append(file_name)
                        result['skipped_files'].append(file_name)
            else:
                file_manager.save_world(world_data, user_id, world_id)

        # 1. 同步角色卡
        characters_result = CharacterModel.list_by_world(int(world_id), page=1, page_size=1000)
        characters = characters_result.get('data', []) if isinstance(characters_result, dict) else []
        for char in characters:
            if filter_by_user and char.get('user_id') != int(user_id):
                continue
                
            try:
                existing_char_data = file_manager.get_character(char.get('name'), user_id, world_id)
                preserve_empty_other_info = (
                    existing_char_data and 
                    isinstance(existing_char_data, dict) and 
                    existing_char_data.get('other_info') == ""
                )
            except:
                existing_char_data = None
                preserve_empty_other_info = False
            
            sync_other_info = "" if preserve_empty_other_info else char.get('other_info')
            
            char_file = base_path / "characters" / f"character_{char.get('name')}.json"
            file_name = f"character_{char.get('name')}.json"
            
            if char_file.exists():
                temp_filename = f"temp_character_{char.get('name')}.json"
                temp_result = create_character_json(
                    user_id=user_id,
                    world_id=world_id,
                    auth_token=auth_token,
                    name=char.get('name'),
                    age=char.get('age'),
                    identity=char.get('identity'),
                    appearance=char.get('appearance'),
                    personality=char.get('personality'),
                    behavior=char.get('behavior'),
                    other_info=sync_other_info,
                    reference_image=char.get('reference_image'),
                    default_voice=char.get('default_voice'),
                    voice_desc=char.get('voice_desc'),
                    _temp_filename=temp_filename,
                    _skip_image_validation=True,
                    **({'reference_images': char.get('reference_images')} if char.get('reference_images') else {}),
                )

                if temp_result.get('success'):
                    temp_file = base_path / "characters" / temp_filename
                    if temp_file.exists():
                        try:
                            new_content = temp_file.read_text(encoding='utf-8')
                            existing_content = char_file.read_text(encoding='utf-8')

                            if not compare_json_content(new_content, existing_content, file_name):
                                if force_overwrite:
                                    overwrite_result = create_character_json(
                                        user_id=user_id,
                                        world_id=world_id,
                                        auth_token=auth_token,
                                        name=char.get('name'),
                                        age=char.get('age'),
                                        identity=char.get('identity'),
                                        appearance=char.get('appearance'),
                                        personality=char.get('personality'),
                                        behavior=char.get('behavior'),
                                        other_info=sync_other_info,
                                        reference_image=char.get('reference_image'),
                                        default_voice=char.get('default_voice'),
                                        voice_desc=char.get('voice_desc'),
                                        _skip_image_validation=True,
                                        **({'reference_images': char.get('reference_images')} if char.get('reference_images') else {}),
                                    )
                                    if not overwrite_result.get('success'):
                                        logger.warning(f"同步覆盖角色失败 {char.get('name')}: {overwrite_result.get('error')}")
                                    result['diff_files'].append(file_name)
                                    result['overwritten_files'].append(file_name)
                                else:
                                    result['diff_files'].append(file_name)
                                    result['skipped_files'].append(file_name)
                        finally:
                            if temp_file.exists():
                                temp_file.unlink()
                else:
                    logger.warning(f"同步生成角色临时文件失败 {char.get('name')}: {temp_result.get('error')}")
            else:
                create_result = create_character_json(
                    user_id=user_id,
                    world_id=world_id,
                    auth_token=auth_token,
                    name=char.get('name'),
                    age=char.get('age'),
                    identity=char.get('identity'),
                    appearance=char.get('appearance'),
                    personality=char.get('personality'),
                    behavior=char.get('behavior'),
                    other_info=sync_other_info,
                    reference_image=char.get('reference_image'),
                    default_voice=char.get('default_voice'),
                    voice_desc=char.get('voice_desc'),
                    _skip_image_validation=True,
                    **({'reference_images': char.get('reference_images')} if char.get('reference_images') else {}),
                )
                if not create_result.get('success'):
                    logger.warning(f"同步角色失败 {char.get('name')}: {create_result.get('error')}")
        
        # 2. 同步剧本
        scripts_result = ScriptModel.list_by_world(int(world_id), page=1, page_size=1000)
        scripts = scripts_result.get('data', []) if isinstance(scripts_result, dict) else []
        for script in scripts:
            if (filter_by_user and script.get('user_id') != int(user_id)) or not script.get('content'):
                continue
                
            script_data = {
                'title': script.get('title'),
                'episode_number': script.get('episode_number'),
                'content': script.get('content'),
                'create_time': script.get('create_time'),
                'update_time': script.get('update_time')
            }
            new_script_json = json.dumps(script_data, ensure_ascii=False, indent=2)
            script_file = base_path / "scripts" / f"script_{script.get('title')}.json"
            file_name = f"script_{script.get('title')}.json"
            
            if script_file.exists():
                existing_content = script_file.read_text(encoding='utf-8')
                if not compare_json_content(new_script_json, existing_content, file_name):
                    if force_overwrite:
                        file_manager.save_script(script.get('title'), new_script_json, user_id, world_id)
                        result['diff_files'].append(file_name)
                        result['overwritten_files'].append(file_name)
                    else:
                        result['diff_files'].append(file_name)
                        result['skipped_files'].append(file_name)
            else:
                file_manager.save_script(script.get('title'), new_script_json, user_id, world_id)
        
        # 3. 同步场景（保留 DB 层级：parent_id + parent_name）
        locations_result = LocationModel.list_by_world(int(world_id), page=1, page_size=1000)
        locations = locations_result.get('data', []) if isinstance(locations_result, dict) else []
        # id → name，用于把 DB parent_id 还原为文件层 parent_name
        id_to_name = {}
        for loc in locations:
            if loc.get('id') is not None and loc.get('name'):
                id_to_name[int(loc['id'])] = loc['name']

        def _location_parent_fields(loc: dict) -> dict:
            pid = loc.get('parent_id')
            parent_name = None
            parent_id_val = None
            if pid is not None and pid != '':
                try:
                    parent_id_val = int(pid)
                    parent_name = id_to_name.get(parent_id_val)
                except (TypeError, ValueError):
                    parent_id_val = None
                    parent_name = None
            return {
                'parent_id': parent_id_val,
                'parent_name': parent_name,
            }

        for loc in locations:
            if filter_by_user and loc.get('user_id') != int(user_id):
                continue

            parent_fields = _location_parent_fields(loc)
            loc_file = base_path / "locations" / f"location_{loc.get('name')}.json"
            file_name = f"location_{loc.get('name')}.json"

            if loc_file.exists():
                temp_filename = f"temp_location_{loc.get('name')}.json"
                temp_result = create_location_json(
                    user_id=user_id,
                    world_id=world_id,
                    auth_token=auth_token,
                    name=loc.get('name'),
                    description=loc.get('description'),
                    reference_image=loc.get('reference_image'),
                    parent_id=parent_fields['parent_id'],
                    parent_name=parent_fields['parent_name'],
                    _temp_filename=temp_filename,
                    _skip_image_validation=True,
                    **({'reference_images': loc.get('reference_images')} if loc.get('reference_images') is not None else {}),
                )

                if temp_result.get('success'):
                    temp_file = base_path / "locations" / temp_filename
                    if temp_file.exists():
                        try:
                            new_content = temp_file.read_text(encoding='utf-8')
                            existing_content = loc_file.read_text(encoding='utf-8')

                            if not compare_json_content(new_content, existing_content, file_name):
                                if force_overwrite:
                                    overwrite_result = create_location_json(
                                        user_id=user_id,
                                        world_id=world_id,
                                        auth_token=auth_token,
                                        name=loc.get('name'),
                                        description=loc.get('description'),
                                        reference_image=loc.get('reference_image'),
                                        parent_id=parent_fields['parent_id'],
                                        parent_name=parent_fields['parent_name'],
                                        _skip_image_validation=True,
                                        **({'reference_images': loc.get('reference_images')} if loc.get('reference_images') is not None else {}),
                                    )
                                    if not overwrite_result.get('success'):
                                        logger.warning(f"同步覆盖场景失败 {loc.get('name')}: {overwrite_result.get('error')}")
                                    result['diff_files'].append(file_name)
                                    result['overwritten_files'].append(file_name)
                                else:
                                    result['diff_files'].append(file_name)
                                    result['skipped_files'].append(file_name)
                        finally:
                            if temp_file.exists():
                                temp_file.unlink()
                else:
                    logger.warning(f"同步生成场景临时文件失败 {loc.get('name')}: {temp_result.get('error')}")
            else:
                create_result = create_location_json(
                    user_id=user_id,
                    world_id=world_id,
                    auth_token=auth_token,
                    name=loc.get('name'),
                    description=loc.get('description'),
                    reference_image=loc.get('reference_image'),
                    parent_id=parent_fields['parent_id'],
                    parent_name=parent_fields['parent_name'],
                    _skip_image_validation=True,
                    **({'reference_images': loc.get('reference_images')} if loc.get('reference_images') is not None else {}),
                )
                if not create_result.get('success'):
                    logger.warning(f"同步场景失败 {loc.get('name')}: {create_result.get('error')}")
        
        # 4. 同步道具
        props_result = PropsModel.list_by_world(int(world_id), page=1, page_size=1000)
        props = props_result.get('data', []) if isinstance(props_result, dict) else []
        for prop in props:
            if filter_by_user and prop.get('user_id') != int(user_id):
                continue
                
            prop_file = base_path / "props" / f"prop_{prop.get('name')}.json"
            file_name = f"prop_{prop.get('name')}.json"
            
            if prop_file.exists():
                temp_filename = f"temp_prop_{prop.get('name')}.json"
                temp_result = create_prop_json(
                    user_id=user_id,
                    world_id=world_id,
                    auth_token=auth_token,
                    name=prop.get('name'),
                    prop_type=prop.get('type'),
                    description=prop.get('content'),
                    reference_image=prop.get('reference_image'),
                    _temp_filename=temp_filename,
                    _skip_image_validation=True
                )

                if temp_result.get('success'):
                    temp_file = base_path / "props" / temp_filename
                    if temp_file.exists():
                        try:
                            new_content = temp_file.read_text(encoding='utf-8')
                            existing_content = prop_file.read_text(encoding='utf-8')

                            if not compare_json_content(new_content, existing_content, file_name):
                                if force_overwrite:
                                    overwrite_result = create_prop_json(
                                        user_id=user_id,
                                        world_id=world_id,
                                        auth_token=auth_token,
                                        name=prop.get('name'),
                                        prop_type=prop.get('type'),
                                        description=prop.get('content'),
                                        reference_image=prop.get('reference_image'),
                                        _skip_image_validation=True
                                    )
                                    if not overwrite_result.get('success'):
                                        logger.warning(f"同步覆盖道具失败 {prop.get('name')}: {overwrite_result.get('error')}")
                                    result['diff_files'].append(file_name)
                                    result['overwritten_files'].append(file_name)
                                else:
                                    result['diff_files'].append(file_name)
                                    result['skipped_files'].append(file_name)
                        finally:
                            if temp_file.exists():
                                temp_file.unlink()
                else:
                    logger.warning(f"同步生成道具临时文件失败 {prop.get('name')}: {temp_result.get('error')}")
            else:
                create_result = create_prop_json(
                    user_id=user_id,
                    world_id=world_id,
                    auth_token=auth_token,
                    name=prop.get('name'),
                    prop_type=prop.get('type'),
                    description=prop.get('content'),
                    reference_image=prop.get('reference_image'),
                    _skip_image_validation=True
                )
                if not create_result.get('success'):
                    logger.warning(f"同步道具失败 {prop.get('name')}: {create_result.get('error')}")
        
        logger.info(f"数据库同步完成: user_id={user_id}, world_id={world_id}, force_overwrite={force_overwrite}")
        if result['diff_files']:
            if force_overwrite:
                logger.info(f"  已覆盖的差异文件: {result['overwritten_files']}")
            else:
                logger.info(f"  跳过的差异文件: {result['skipped_files']}")
        if result['local_only_files']:
            logger.info(f"  本地存在但数据库不存在的文件: {result['local_only_files']}")
            
    except Exception as e:
        logger.error(f"数据库同步失败: {e}")
        result['success'] = False
    
    return result

# ==================== 请求模型定义 ====================

class SessionCreateRequest(BaseModel):
    # user_id 可省略：省略时以登录身份为准（check_claimed_user_id 语义）。
    # 前端不再回传 URL user_id——链接里的 user_id 可能是他人的（2026-10-12 课堂事故）。
    user_id: Optional[str] = None
    world_id: str
    auth_token: str = ""
    model: Optional[str] = None
    model_id: Optional[int] = None
    session_type: int = 1

class TaskCreateRequest(BaseModel):
    message: str
    auth_token: str = ""
    model: Optional[str] = None
    model_id: Optional[int] = None
    vendor_id: int = 1
    enable_thinking: bool = False
    thinking_effort: str = "medium"
    intervention_level: Optional[str] = None
    image_urls: Optional[List[str]] = None
    video_urls: Optional[List[str]] = None
    audio_urls: Optional[List[str]] = None
    thumbnail_urls: Optional[List[str]] = None
    image_preferences: Optional[Dict[str, Any]] = None
    video_preferences: Optional[Dict[str, Any]] = None
    language: Optional[str] = None
    output_language: Optional[str] = None


class ScriptVideoExtractRequest(BaseModel):
    video_url: str
    max_frames: int = VideoScriptExtractConstants.DEFAULT_MAX_FRAMES
    frame_height: int = VideoScriptExtractConstants.DEFAULT_FRAME_HEIGHT
    model: Optional[str] = None
    model_id: Optional[int] = None
    vendor_id: Optional[int] = None


def resolve_material_output_language(
    output_language: Optional[str], ui_language: Optional[str],
) -> str:
    """解析素材输出语言：显式选择优先；「自动」档按 UI locale 回落。

    返回空串表示不注入指令（zh 系/未知界面语言维持现状默认中文语境）。
    与 task_language（agent 对话回复语言）语义分离，仅控制素材中的文字/口播语言。
    """
    lang = (output_language or '').strip()
    if lang:
        return lang[:MATERIAL_OUTPUT_LANGUAGE_MAX_LENGTH]
    return MATERIAL_LANGUAGE_LOCALE_FALLBACK.get((ui_language or '').strip(), '')


def append_output_language_instruction(user_message: str, material_language: str) -> str:
    """把 [输出语言要求] 指令块追加到任务 user_message（空语言原样返回）。"""
    if material_language:
        return user_message + OUTPUT_LANGUAGE_INSTRUCTION_TEMPLATE.format(
            language=material_language,
        )
    return user_message


def build_agent_user_message_with_media(
    user_message: str,
    image_urls: Optional[List[str]] = None,
    video_urls: Optional[List[str]] = None,
    audio_urls: Optional[List[str]] = None,
    thumbnail_urls: Optional[List[str]] = None,
) -> str:
    """构建 PM/前端历史共用的用户消息文本，保留上传接口返回的媒体 URL。

    上传接口已经根据配置决定返回本地 URL 还是 CDN URL；这里不重新判断 CDN，
    只负责把 URL 写入可恢复展示的媒体标签。
    """
    combined_parts = []
    if image_urls:
        for i, image_url in enumerate(image_urls):
            thumb = ""
            if thumbnail_urls and i < len(thumbnail_urls) and thumbnail_urls[i]:
                thumb = f" thumb: {thumbnail_urls[i]}"
            combined_parts.append(f"[图片{i + 1}]（URL: {image_url}{thumb}）")
    if video_urls:
        for i, video_url in enumerate(video_urls):
            combined_parts.append(f"[视频{i + 1}]（URL: {video_url}）")
    if audio_urls:
        for i, audio_url in enumerate(audio_urls):
            combined_parts.append(f"[音频{i + 1}]（URL: {audio_url}）")

    if combined_parts:
        return "\n".join(combined_parts) + "\n\n" + (user_message or "")
    return user_message or ""


def sync_agent_image_preferences(user_id: str, world_id: str, prefs: Dict[str, Any]) -> List[str]:
    """Persist image preferences sent with an Agent task and return text summary parts."""
    if not prefs:
        return []

    # 可持久化的偏好字段：key -> 中文标签
    STORABLE_PREFS = [
        ('ratio', '图片比例'),
        ('resolution', '分辨率'),
        ('count', '生成数量'),
    ]

    pref_parts: List[str] = []
    # 只在有需要持久化的字段时才读取/写入
    needs_persist = any(prefs.get(k) not in (None, '') for k, _ in STORABLE_PREFS)
    stored_prefs = dict(get_image_preferences(user_id, world_id) or {}) if needs_persist else {}
    original_prefs = dict(stored_prefs) if needs_persist else None

    for key, label in STORABLE_PREFS:
        value = prefs.get(key)
        if value is not None and value != '':
            stored_prefs[key] = str(value)
            pref_parts.append(f"{label}: {value}")

    model_name = prefs.get('model_name')
    if model_name:
        pref_parts.append(f"生图模型: {model_name}")

    if needs_persist and stored_prefs != original_prefs:
        set_image_preferences(user_id, world_id, stored_prefs)
        logger.info(f'[Agent任务] 已同步图片偏好: user_id={user_id}, world_id={world_id}, prefs={stored_prefs}')

    return pref_parts


class ModelChangeRequest(BaseModel):
    model: str
    model_id: Optional[int] = None
    vendor_id: Optional[int] = None
    auth_token: str = ""

class SyncFilesRequest(BaseModel):
    user_id: str
    world_id: str

class SubmitDatabaseRequest(BaseModel):
    user_id: str
    world_id: str

class CharacterSaveRequest(BaseModel):
    content: Dict[str, Any]

class CharacterReferenceAudioRequest(BaseModel):
    world_id: int
    character_id: Optional[int] = None
    character_name: Optional[str] = None
    character_data: Optional[Dict[str, Any]] = None
    style_prompt: Optional[str] = None
    text: Optional[str] = None
    # LLM 模型信息（从前端 model-selector 获取）
    model: Optional[str] = None
    model_id: Optional[int] = None
    vendor_id: Optional[int] = None

class CharacterVoiceDescRequest(BaseModel):
    world_id: int
    character_id: Optional[int] = None
    character_name: Optional[str] = None
    character_data: Optional[Dict[str, Any]] = None
    # LLM 模型信息（从前端 model-selector 获取）
    model: Optional[str] = None
    model_id: Optional[int] = None
    vendor_id: Optional[int] = None

def _request_auth_token(request: Request, header_token: Optional[str] = None) -> str:
    """与 require_permission 同一来源的裸 token，供 LLM 计费使用。"""
    token = normalize_authorization_token(header_token or request.headers.get("authorization"))
    if token:
        return token
    return normalize_authorization_token(request.query_params.get("auth_token"))


class CharacterPresetVoiceRequest(BaseModel):
    voice_id: int
    world_id: int

# 公共预置音色（reference_audio）的 style 标签 → 声学音色指纹（voice_desc）。
# 与 LLM 音色分析（task/audio_task.py 的六维模板）保持同一套要素与语序：
# 人口属性→音色质感→个性气质→说话风格→录音质感收尾；未被 style 覆盖的维度
# （音高质感/气质/语速）取该年龄段的中性默认值——确定性模板，无需 LLM 识别。
# 纯声学基色口径（30~60 字）：与 LLM 音色分析的 voice_desc 字段同构——
# 不含录音质感（TTS 专用要素）、不含体型外貌与情境化说话方式，
# 指纹会注入 MiniMax H3 视频提示词，冗长会稀释注意力、跨镜头漂移
PRESET_VOICE_DESC_BY_STYLE = {
    '青年男声': '二十岁左右的青年男性，声音清亮自然、富有朝气，音量适中，语速适中，语气亲和。',
    '青年女声': '二十岁左右的青年女性，声音清亮柔美、自然干净，音量适中，语速适中，语气亲和。',
    '中年男声': '四十岁左右的中年男性，声音沉稳醇厚、有磁性，音量适中，语速平稳，语气从容。',
    '中年女声': '四十岁左右的中年女性，声音温婉圆润、自然醇厚，音量适中，语速平稳，语气从容亲和。',
    '老年男声': '六七十岁的老年男性，声音低沉浑厚、略带沙哑，语速偏慢，吐字清晰，语气沉稳。',
    '老年女声': '六七十岁的老年女性，声音低沉温和、略显沙哑，语速偏慢，语气慈祥。',
    '儿童男声': '约十岁的男童，声音清亮稚嫩、活泼天真，语速轻快，语气可爱。',
    '儿童女声': '约十岁的女童，声音清亮稚嫩、甜美天真，语速轻快，语气可爱。',
    '未知男声': '一位成年男性，声音自然干净、平稳亲和，音量适中，语速适中。',
    '未知女声': '一位成年女性，声音自然柔和、平稳亲和，音量适中，语速适中。',
}

PRESET_VOICE_DESC_BY_GENDER = {
    'male': PRESET_VOICE_DESC_BY_STYLE['未知男声'],
    'female': PRESET_VOICE_DESC_BY_STYLE['未知女声'],
    'child': PRESET_VOICE_DESC_BY_STYLE['儿童女声'],
}

PRESET_VOICE_DESC_FALLBACK = '一位成年人的自然声音，音色干净清晰，语速适中，语气平静。'


def _build_preset_voice_desc(voice) -> str:
    """由预置音色的 style/gender 推导声学音色指纹（voice_desc），无需 LLM。

    style 命中模板表时按年龄段声部取值；否则按 gender 退化；再无则通用兜底。
    """
    style = str(getattr(voice, 'style', '') or '').strip()
    if style in PRESET_VOICE_DESC_BY_STYLE:
        return PRESET_VOICE_DESC_BY_STYLE[style]
    gender = str(getattr(voice, 'gender', '') or '').strip()
    return PRESET_VOICE_DESC_BY_GENDER.get(gender, PRESET_VOICE_DESC_FALLBACK)

class ScriptSaveRequest(BaseModel):
    content: Dict[str, Any]

class LocationSaveRequest(BaseModel):
    content: Dict[str, Any]

class PropSaveRequest(BaseModel):
    content: Dict[str, Any]

class WorldCreateRequest(BaseModel):
    name: str
    description: Optional[str] = ""

class SessionTitleUpdateRequest(BaseModel):
    title: str

class WorldUpdateRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None

class VerificationSubmitRequest(BaseModel):
    approved: bool
    user_input: Optional[str] = None
    image_urls: Optional[List[str]] = None
    video_urls: Optional[List[str]] = None
    audio_urls: Optional[List[str]] = None
    thumbnail_urls: Optional[List[str]] = None

class SessionHistoryUpdateRequest(BaseModel):
    messages: List[Dict[str, Any]]

class SessionMessageAppendRequest(BaseModel):
    role: str
    content: str

# ==================== 会话管理 API ====================

@router.post('/session/create')
@require_permission("script_session:create")
async def create_session(request: Request, session_request: SessionCreateRequest):
    """创建新会话"""
    try:
        # 身份一致性校验：body 中的 user_id 必须与登录身份一致（缺省时以登录身份为准）
        auth_user_id = get_auth_user_id(request)
        claimed_error = check_claimed_user_id(session_request.user_id, auth_user_id)
        if claimed_error:
            return claimed_error
        effective_user_id = str(auth_user_id)

        # 验证 auth_token（header 优先，body 兜底；须与 user_id 匹配）
        header_token = normalize_authorization_token(request.headers.get('authorization'))
        is_valid, error_response = await verify_auth_token(
            effective_user_id, header_token or session_request.auth_token
        )
        if not is_valid:
            return JSONResponse(error_response, status_code=_auth_error_status_code(error_response))

        # 从数据库同步数据到文件系统（不强制覆盖，有差异时跳过）
        sync_result = sync_database_to_files(effective_user_id, session_request.world_id, header_token or session_request.auth_token, force_overwrite=False)
        if sync_result['skipped_files']:
            logger.info(f"create_session: 以下文件存在差异，已跳过: {sync_result['skipped_files']}")
        
        # 生成会话ID
        session_id = str(uuid.uuid4())
        
        # 创建 ChatSession（包含 PMAgent）
        session = ChatSession(
            session_id=session_id,
            task_manager=task_manager,
            file_manager=file_manager,
            tool_executor=tool_executor,
            agents_config=agents_config,
            system_prompt=None,  # 使用 PMAgent 的默认构建逻辑
            user_id=effective_user_id,
            world_id=session_request.world_id,
            auth_token=header_token or session_request.auth_token,
            model=session_request.model,
            model_id=session_request.model_id,
            session_type=session_request.session_type
        )

        # 存储会话到数据库
        from config.constant import SessionHistoryConstants
        expire_hours = SessionHistoryConstants.SESSION_EXPIRE_HOURS_MARKETING if session_request.session_type == 2 else SessionHistoryConstants.SESSION_EXPIRE_HOURS_SCRIPT
        if not session_storage.save_session(session, expires_hours=expire_hours):
            logger.error(f'会话保存到数据库失败 - session_id: {session_id}')
            return JSONResponse({
                'success': False,
                'error': '会话保存失败'
            }, status_code=500)

        # 将 system prompt 和 tool_definitions 写入 chat_messages（仅创建时执行一次）
        try:
            from script_writer_core.conversation_recorder import ConversationRecorder
            recorder = ConversationRecorder()

            # 写入 system prompt
            await asyncio.to_thread(
                recorder.append_message,
                session_id=session_id,
                role="system",
                content=session.pm_agent.system_prompt,
                message_type="system_prompt",
                visibility="llm",
                context_state="active",
                source="system",
                agent_scope="pm",
            )

            # 写入工具定义
            tool_defs = session.pm_agent._get_tool_definitions()
            if tool_defs:
                await asyncio.to_thread(
                    recorder.append_message,
                    session_id=session_id,
                    role="system",
                    content={"tools": tool_defs},
                    provider_payload={"tools": tool_defs},
                    message_type="tool_definitions",
                    visibility="internal",
                    context_state="active",
                    source="system",
                    agent_scope="pm",
                )

            logger.info(f'System prompt and tool_definitions written to chat_messages for session {session_id}')
        except Exception as e:
            logger.error(f'写入 chat_messages 失败（非致命）: {e}')

        logger.info(f'会话创建成功 - session_id: {session_id}, user_id: {session_request.user_id}, world_id: {session_request.world_id}')
        
        return JSONResponse({
            'success': True,
            'message': '会话创建成功（多智能体模式）',
            'session_id': session_id,
            'user_id': session_request.user_id,
            'world_id': session_request.world_id,
            'skipped_files': sync_result.get('skipped_files', []),
            'local_only_files': sync_result.get('local_only_files', [])
        })
    except Exception as e:
        logger.error(f'创建会话失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

@router.get('/session/{session_id}/history')
@require_permission("script_session:view")
async def get_session_history(request: Request, session_id: str):
    """获取会话历史"""
    try:
        # 属主断言：会话不存在或非本人会话一律 404（防枚举）
        from model.chat_sessions import ChatSessionsModel
        owner_session = await asyncio.to_thread(ChatSessionsModel.get_by_session_id, session_id)
        if not owner_session:
            return JSONResponse({
                'success': False,
                'error': '会话不存在'
            }, status_code=404)
        owner_error = ensure_owner(owner_session.user_id, get_auth_user_id(request))
        if owner_error:
            return owner_error

        # 优先从 chat_messages 读取（新路径）
        try:
            from model.chat_messages import ChatMessagesModel
            messages = await asyncio.to_thread(
                ChatMessagesModel.list_for_session, session_id,
                visibility=['ui', 'both'],
                exclude_context_state=['deleted'],
                exclude_message_types=['context_summary'],  # 排除 context_summary，不混入聊天流
            )

            if messages:
                history = [msg.to_frontend_dict() for msg in messages]
                verification_history = [
                    item for item in history
                    if item.get('role') == 'verification'
                    and isinstance(item.get('content'), dict)
                    and item.get('content', {}).get('verification_id')
                ]
                if verification_history:
                    from model.agent_verifications import AgentVerificationsModel
                    for item in verification_history:
                        verification = await asyncio.to_thread(
                            AgentVerificationsModel.get_by_verification_id,
                            item['content']['verification_id'],
                        )
                        if verification:
                            item['verification_status'] = verification.status
                            item['content']['status'] = verification.status
                # 从 chat_sessions 获取时间戳
                from model.chat_sessions import ChatSessionsModel
                entity = await asyncio.to_thread(ChatSessionsModel.get_by_session_id, session_id)
                return JSONResponse({
                    'success': True,
                    'history': history,
                    'created_at': entity.created_at.isoformat() if entity and entity.created_at else None,
                    'updated_at': entity.updated_at.isoformat() if entity and entity.updated_at else None
                })
        except Exception as e:
            logger.warning(f'从 chat_messages 读取历史失败: {e}')

        # 新路径：chat_messages 无数据时返回空历史（不再回退旧 conversation_history）
        # 获取 session 时间戳用于响应
        from model.chat_sessions import ChatSessionsModel
        entity = await asyncio.to_thread(ChatSessionsModel.get_by_session_id, session_id)
        if not entity:
            return JSONResponse({
                'success': False,
                'error': '会话不存在'
            }, status_code=404)

        return JSONResponse({
            'success': True,
            'history': [],
            'created_at': entity.created_at.isoformat() if entity.created_at else None,
            'updated_at': entity.updated_at.isoformat() if entity.updated_at else None
        })
    except Exception as e:
        logger.error(f'获取会话历史失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

@router.post('/session/{session_id}/clear')
@require_permission("script_session:clear_history")
async def clear_session_history(request: Request, session_id: str):
    """清空会话历史"""
    try:
        # 从数据库加载会话（仅用于检查是否存在）
        from model.chat_sessions import ChatSessionsModel
        entity = await asyncio.to_thread(ChatSessionsModel.get_by_session_id, session_id)

        if not entity:
            return JSONResponse({
                'success': False,
                'error': '会话不存在'
            }, status_code=404)

        # 属主断言：非本人会话一律 404（防枚举）
        owner_error = ensure_owner(entity.user_id, get_auth_user_id(request))
        if owner_error:
            return owner_error

        # 清空旧 conversation_history（兼容过渡期）
        await asyncio.to_thread(ChatSessionsModel.clear_history, session_id)

        # 软删除 chat_messages 中所有消息
        from model.chat_messages import ChatMessagesModel
        all_msgs = await asyncio.to_thread(
            ChatMessagesModel.list_for_session, session_id,
            exclude_context_state=['deleted'],
        )
        deletable_ids = [
            m.id for m in all_msgs
            if m.message_type not in ('system_prompt', 'tool_definitions')
        ]
        if deletable_ids:
            await asyncio.to_thread(
                ChatMessagesModel.update_context_state,
                deletable_ids,
                'deleted',
            )

        session_storage.invalidate_cache(session_id)

        return JSONResponse({
            'success': True,
            'message': '会话历史已清空'
        })
    except Exception as e:
        logger.error(f'清空会话历史失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

@router.post('/session/{session_id}/compress')
@require_permission("script_session:compress_history")
async def compress_session_history(request: Request, session_id: str):
    """压缩会话历史（基于 chat_messages DB 压缩）"""
    try:
        from model.chat_sessions import ChatSessionsModel
        from model.chat_messages import ChatMessagesModel
        from model.agent_tasks import AgentTasksModel

        # 检查会话是否存在
        session_entity = await asyncio.to_thread(ChatSessionsModel.get_by_session_id, session_id)
        if not session_entity:
            return JSONResponse({
                'success': False,
                'error': '会话不存在'
            }, status_code=404)

        # 属主断言：非本人会话一律 404（防枚举）
        owner_error = ensure_owner(session_entity.user_id, get_auth_user_id(request))
        if owner_error:
            return owner_error

        # 获取最近的任务信息（用于模型配置）
        task_entity = await asyncio.to_thread(AgentTasksModel.get_latest_by_session, session_id)
        if not task_entity:
            return JSONResponse({
                'success': False,
                'error': '没有可用的任务信息，无法确定模型配置'
            }, status_code=400)

        # 加载 session 并设置 _session_id，确保 PM Agent 走 DB 压缩路径
        session = session_storage.load_session(
            session_id=session_id,
            task_manager=task_manager,
            file_manager=file_manager,
            tool_executor=tool_executor,
            agents_config=agents_config
        )
        if not session:
            return JSONResponse({
                'success': False,
                'error': '会话加载失败'
            }, status_code=404)

        # 从 task_entity 构建 AgentTask
        from script_writer_core.agents.task_manager import AgentTask
        task = AgentTask(
            task_id=task_entity.task_id,
            session_id=session_id,
            user_message=task_entity.user_message or '',
            user_id=session_entity.user_id,
            world_id=session_entity.world_id,
            auth_token=task_entity.auth_token or session_entity.auth_token or '',
            vendor_id=task_entity.vendor_id,
            model_id=task_entity.model_id or session_entity.model_id,
            enable_thinking=str(getattr(task_entity, 'enable_thinking', False)).lower() == 'true',
            thinking_effort=getattr(task_entity, 'thinking_effort', 'medium'),
            image_urls=getattr(task_entity, 'image_urls', None),
            video_urls=getattr(task_entity, 'video_urls', None),
            audio_urls=getattr(task_entity, 'audio_urls', None),
            language=getattr(task_entity, 'language', 'zh-CN'),
        )

        # 确保 PM Agent 设置了 _session_id（DB 压缩前置条件）
        if not session.pm_agent._session_id:
            session.pm_agent._session_id = session_id
        session.pm_agent._task_id = task.task_id
        session.pm_agent._vendor_id = task.vendor_id
        if not session.pm_agent._conversation_recorder:
            from script_writer_core.conversation_recorder import ConversationRecorder
            session.pm_agent._conversation_recorder = ConversationRecorder()

        # 执行压缩（使用 run_in_executor 避免阻塞事件循环）
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(None, session.compress_history, task)

        if result.get('success'):
            return JSONResponse({
                'success': True,
                'message': f"对话历史已压缩：{result.get('before_count')} → {result.get('after_count')} 条消息",
                'before_count': result.get('before_count'),
                'after_count': result.get('after_count'),
                'reduced': result.get('reduced'),
                'summary': result.get('summary', '')
            })
        else:
            return JSONResponse({
                'success': False,
                'error': result.get('error', '压缩失败')
            }, status_code=400)
    except Exception as e:
        logger.error(f'压缩会话历史失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

@router.put('/session/{session_id}/history')
@require_permission("script_session:update")
async def update_session_history(request: Request, session_id: str, history_request: SessionHistoryUpdateRequest):
    """更新会话历史消息（整体替换模式，用于前端手动编辑历史）"""
    try:
        from model.chat_sessions import ChatSessionsModel
        from model.chat_messages import ChatMessagesModel

        session_entity = await asyncio.to_thread(ChatSessionsModel.get_by_session_id, session_id)
        if not session_entity:
            return JSONResponse({
                'success': False,
                'error': '会话不存在'
            }, status_code=404)

        # 属主断言：非本人会话一律 404（防枚举）
        owner_error = ensure_owner(session_entity.user_id, get_auth_user_id(request))
        if owner_error:
            return owner_error

        # 过滤 system 消息
        filtered_messages = [msg for msg in history_request.messages if msg.get('role') != 'system']

        # 只软删 UI 可编辑的普通消息，保留基础设施消息（system_prompt、tool_definitions、context_summary）
        existing = await asyncio.to_thread(
            ChatMessagesModel.list_for_session, session_id,
            agent_scope='pm',
            exclude_context_state=['deleted'],
        )
        ui_editable_ids = [
            m.id for m in existing
            if m.message_type in ('normal', 'tool_call', 'tool_result',
                                  'verification_request', 'verification_answer')
        ]
        if ui_editable_ids:
            await asyncio.to_thread(
                ChatMessagesModel.update_context_state,
                ui_editable_ids,
                'deleted',
            )

        # 逐条写入新历史
        from script_writer_core.conversation_recorder import ConversationRecorder
        recorder = ConversationRecorder()
        for msg in filtered_messages:
            role = msg.get('role', 'user')
            content = msg.get('content', '')
            await asyncio.to_thread(
                recorder.append_message,
                session_id=session_id,
                role=role,
                content={"text": content} if isinstance(content, str) else content,
                message_type="normal",
                visibility="both",
                agent_scope="pm",
                source="frontend",
            )

        session_storage.invalidate_cache(session_id)

        return JSONResponse({
            'success': True,
            'message': '会话历史已更新'
        })
    except Exception as e:
        logger.error(f'更新会话历史失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

@router.post('/session/{session_id}/message')
@require_permission("script_session:update")
async def append_session_message(request: Request, session_id: str, message_request: SessionMessageAppendRequest):
    """追加消息到会话历史（写入 chat_messages 表）"""
    try:
        from model.chat_sessions import ChatSessionsModel
        from script_writer_core.conversation_recorder import ConversationRecorder

        session_entity = await asyncio.to_thread(ChatSessionsModel.get_by_session_id, session_id)
        if not session_entity:
            return JSONResponse({
                'success': False,
                'error': '会话不存在'
            }, status_code=404)

        # 属主断言：非本人会话一律 404（防枚举）
        owner_error = ensure_owner(session_entity.user_id, get_auth_user_id(request))
        if owner_error:
            return owner_error

        role = message_request.role
        content = message_request.content

        # 写入 chat_messages（幂等，重复消息自动跳过）
        recorder = ConversationRecorder()

        # 判断消息类型
        message_type = "normal"
        if role == "assistant" and content and content.startswith('__PENDING_TASK__'):
            # 与 pm_agent 路径（script_writer_core/agents/pm_agent.py）保持一致存为
            # pending_task，否则后端 replace_pending_task（只匹配 pending_task）
            # 永远命中 0 行，轮询完成时只能 append 兜底 + 事后清理，无法原位替换
            message_type = "pending_task"

        # 显式 idempotency_key：避免同一分钟内相同内容被吞掉
        import uuid as _uuid
        idem_key = f"frontend:{session_id}:{role}:{_uuid.uuid4().hex[:16]}"

        await asyncio.to_thread(
            recorder.append_message,
            session_id=session_id,
            role=role,
            content={"text": content} if isinstance(content, str) else content,
            message_type=message_type,
            visibility="both",
            agent_scope="pm",
            source="frontend",
            idempotency_key=idem_key,
        )

        # 清除缓存，确保下次加载时从数据库读取最新数据
        session_storage.invalidate_cache(session_id)

        # 追加消息即视为会话活动，顺延过期时间
        try:
            await asyncio.to_thread(
                _extend_session_expiry, session_id, getattr(session_entity, 'session_type', 1) or 1
            )
        except Exception as e:
            logger.error(f'顺延会话过期时间失败（非致命）: {e}')

        return JSONResponse({
            'success': True,
            'message': '消息已追加'
        })
    except Exception as e:
        logger.error(f'追加消息失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

@router.post('/session/{session_id}/clean-pending-tasks')
@require_permission("script_session:update")
async def clean_pending_tasks(request: Request, session_id: str):
    """清理对话历史中的 __PENDING_TASK__ 标记（精确清理，支持并发任务）

    请求体（可选）:
    - task_type: str, 如 'image_task_submitted' / 'video_task_submitted'
    - project_ids: list[int], 如 [757]
    不传参数时清理全部 pending 标记（向后兼容）。
    """
    try:
        body = {}
        try:
            body = await request.json()
        except Exception:
            pass  # 无 body 时兼容旧调用

        # 属主断言：非本人会话一律 404（防枚举），与 /session/{id}/history 同规则
        from model.chat_sessions import ChatSessionsModel
        owner_session = await asyncio.to_thread(ChatSessionsModel.get_by_session_id, session_id)
        if not owner_session:
            return JSONResponse({
                'success': False,
                'error': '会话不存在'
            }, status_code=404)
        owner_error = ensure_owner(owner_session.user_id, get_auth_user_id(request))
        if owner_error:
            return owner_error

        task_type = body.get('task_type')
        project_ids = body.get('project_ids')

        from model.chat_messages import ChatMessagesModel

        all_msgs = await asyncio.to_thread(
            ChatMessagesModel.list_for_session, session_id,
            agent_scope='pm',
            exclude_context_state=['deleted'],
        )

        pending_msg_ids = []
        for m in all_msgs:
            text = ''
            if isinstance(m.content, str):
                text = m.content
            elif isinstance(m.content, dict):
                text = m.content.get('text', '')

            if not text.startswith('__PENDING_TASK__'):
                continue

            # 精确匹配：只清理指定 task_type 和 project_ids 的 pending 消息
            if task_type and project_ids:
                match = re.match(r'^__PENDING_TASK__:([^:]+):(.+)$', text)
                if match:
                    msg_event_type = match.group(1)
                    try:
                        msg_project_ids = json.loads(match.group(2))
                    except (json.JSONDecodeError, TypeError):
                        msg_project_ids = []
                    if msg_event_type == task_type and set(map(str, msg_project_ids)) == set(map(str, project_ids)):
                        pending_msg_ids.append(m.id)
            else:
                # 兼容旧调用：不传参数时清理全部
                pending_msg_ids.append(m.id)

        if pending_msg_ids:
            await asyncio.to_thread(
                ChatMessagesModel.update_context_state,
                pending_msg_ids,
                'deleted',
            )
            session_storage.invalidate_cache(session_id)

        return JSONResponse({
            'success': True,
            'removed': len(pending_msg_ids)
        })
    except Exception as e:
        logger.error(f'清理 pending task 标记失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

@router.put('/session/{session_id}/message/{message_id}')
@require_permission("script_session:update")
async def update_message_content(request: Request, session_id: str, message_id: str):
    """更新指定消息的内容（用于 pending_task → 结果替换）"""
    try:
        body = await request.json()
        new_content = body.get('content')
        new_message_type = body.get('message_type')

        if not new_content:
            return JSONResponse({'success': False, 'error': 'content is required'}, status_code=400)

        # 属主断言：会话不存在或非本人会话一律 404（防枚举），与 replace-pending-task 同规则
        from model.chat_sessions import ChatSessionsModel
        session_entity = await asyncio.to_thread(ChatSessionsModel.get_by_session_id, session_id)
        if not session_entity:
            return JSONResponse({'success': False, 'error': 'message not found or session mismatch'}, status_code=404)
        owner_error = ensure_owner(session_entity.user_id, get_auth_user_id(request))
        if owner_error:
            return owner_error

        from model.chat_messages import ChatMessagesModel
        affected = await asyncio.to_thread(
            ChatMessagesModel.update_content,
            message_id,
            new_content,
            new_message_type,
            session_id
        )
        if affected == 0:
            return JSONResponse({'success': False, 'error': 'message not found or session mismatch'}, status_code=404)
        session_storage.invalidate_cache(session_id)
        return JSONResponse({'success': True})
    except Exception as e:
        logger.error(f'更新消息内容失败: {str(e)}')
        return JSONResponse({'success': False, 'error': str(e)}, status_code=500)

@router.post('/session/{session_id}/replace-pending-task')
@require_permission("script_session:update")
async def replace_pending_task(request: Request, session_id: str):
    """按 task_type + project_ids 查找并替换 pending_task 消息为结果内容

    请求体:
    - task_type: str, 如 'image_task_submitted' / 'video_task_submitted'
    - project_ids: list[int], 如 [757]
    - content: str, 替换后的结果内容

    返回:
    - replaced: int, 实际替换的行数（0 表示未找到匹配的 pending 行）
    - duplicate: bool, replaced=0 时为 True 表示会话历史里已有该批
      project 的结果卡片，调用方应跳过追加（防重复写入）
    """
    try:
        body = await request.json()
        task_type = body.get('task_type')
        project_ids = body.get('project_ids')
        new_content = body.get('content')

        if not task_type or not project_ids or not new_content:
            return JSONResponse({
                'success': False,
                'error': 'task_type, project_ids and content are required'
            }, status_code=400)

        # 属主断言：非本人会话一律 404（防枚举），与 /session/{id}/history 同规则
        from model.chat_sessions import ChatSessionsModel
        owner_session = await asyncio.to_thread(ChatSessionsModel.get_by_session_id, session_id)
        if not owner_session:
            return JSONResponse({
                'success': False,
                'error': '会话不存在'
            }, status_code=404)
        owner_error = ensure_owner(owner_session.user_id, get_auth_user_id(request))
        if owner_error:
            return owner_error

        from model.chat_messages import ChatMessagesModel
        affected = await asyncio.to_thread(
            ChatMessagesModel.replace_pending_task,
            session_id,
            task_type,
            project_ids,
            new_content
        )

        # 未找到 pending 行时做服务端判重：会话历史里已有该批 project 的结果
        # 卡片（如另一页签已写入、或 pending 行早已被替换），前端据此跳过追加，
        # 防止"视频已生成"消息被重复写入
        duplicate = False
        if affected == 0:
            duplicate = await asyncio.to_thread(
                ChatMessagesModel.has_generated_result,
                session_id,
                project_ids
            )
            if not duplicate:
                # 失败终态判重：pending 行已被替换为失败文案（不含结果卡片 HTML，
                # has_generated_result 识别不了），凭幂等键识别"终态已写入过"，
                # 防止刷新/切换会话后的恢复轮询重复追加"视频生成失败"
                duplicate = await asyncio.to_thread(
                    ChatMessagesModel.has_replaced_pending_task,
                    session_id,
                    task_type,
                    project_ids
                )

        if affected > 0:
            session_storage.invalidate_cache(session_id)

        return JSONResponse({
            'success': True,
            'replaced': affected,
            'duplicate': duplicate
        })
    except Exception as e:
        logger.error(f'替换 pending task 失败: {str(e)}')
        return JSONResponse({'success': False, 'error': str(e)}, status_code=500)

@router.get('/session/{session_id}/latest-task')
@require_permission("agent_task:view")
async def get_latest_task_for_session(request: Request, session_id: str):
    """获取会话的最新任务信息（用于前端恢复活跃任务流）"""
    try:
        from model.agent_tasks import AgentTasksModel

        task = await asyncio.to_thread(AgentTasksModel.get_latest_by_session, session_id)
        if not task:
            return JSONResponse({
                'success': False,
                'error': '没有任务'
            }, status_code=404)

        # 属主断言：非本人会话一律 404（防枚举）——与 /session/{id}/history、
        # /task/{task_id}/status 同规则；agent_tasks 行自带 user_id，直接比对
        owner_error = ensure_owner(task.user_id, get_auth_user_id(request))
        if owner_error:
            return owner_error

        from model.agent_task_messages import AgentTaskMessagesModel
        latest_message = await asyncio.to_thread(
            AgentTaskMessagesModel.get_latest_message, task.task_id
        )
        task_data = task.to_dict()
        task_data['last_event_id'] = latest_message.id if latest_message else 0

        return JSONResponse({
            'success': True,
            'task': task_data
        })
    except Exception as e:
        logger.error(f'获取最新任务失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

@router.post('/session/{session_id}/model')
@require_permission("script_session:change_model")
async def set_session_model(request: Request, session_id: str, model_request: ModelChangeRequest):
    """切换会话模型"""
    try:
        # 从数据库加载会话
        session = session_storage.load_session(
            session_id=session_id,
            task_manager=task_manager,
            file_manager=file_manager,
            tool_executor=tool_executor,
            agents_config=agents_config
        )

        if not session:
            return JSONResponse({
                'success': False,
                'error': '会话不存在'
            }, status_code=404)

        # 属主断言：非本人会话一律 404（防枚举），与 /session/{id}/task 同规则
        from model.chat_sessions import ChatSessionsModel
        session_entity = await asyncio.to_thread(ChatSessionsModel.get_by_session_id, session_id)
        if not session_entity:
            return JSONResponse({
                'success': False,
                'error': '会话不存在'
            }, status_code=404)
        owner_error = ensure_owner(session_entity.user_id, get_auth_user_id(request))
        if owner_error:
            return owner_error

        # 验证模型是否有效
        if model_request.auth_token:
            is_valid, valid_models, error_msg = await validate_model(model_request.model, model_request.auth_token)
            if not is_valid:
                return JSONResponse({
                    'success': False,
                    'error': error_msg,
                    'valid_models': valid_models
                }, status_code=400)

        # 更新模型 - 使用 ChatSession 的 set_model 方法
        model_id = None
        if model_request.model_id is not None:
            try:
                model_id = int(model_request.model_id)
            except (TypeError, ValueError):
                return JSONResponse({
                    'success': False,
                    'error': 'model_id 必须为数字'
                }, status_code=400)

        # vendor_id 随切换链路一起保存，避免 PM 循环用旧 vendor 路由新模型
        vendor_id = None
        if model_request.vendor_id is not None:
            try:
                vendor_id = int(model_request.vendor_id)
            except (TypeError, ValueError):
                return JSONResponse({
                    'success': False,
                    'error': 'vendor_id 必须为数字'
                }, status_code=400)

        # 校验 vendor_id 与 model_id 的 DB 关联一致性：不一致时以用户显式选择为准，
        # 仅告警（vendor_model 关联存在缺失/重复，不可靠）
        if vendor_id is not None and model_id is not None:
            try:
                db_vendor_id = VendorModelModel.get_vendor_id_by_model_id(model_id)
                if db_vendor_id and db_vendor_id != vendor_id:
                    logger.warning(
                        f'模型切换 vendor_id 与 DB 关联不一致 - session_id: {session_id}, '
                        f'model_id: {model_id}, 请求 vendor_id: {vendor_id}, DB vendor_id: {db_vendor_id}，以请求为准'
                    )
            except Exception as e:
                logger.warning(f'校验 vendor_id 与 model_id 关联失败 - model_id: {model_id}: {e}')

        session.set_model(model_request.model, model_id, vendor_id)

        # 持久化到数据库 - 同时更新过期时间以延长 session 有效期
        from datetime import datetime, timedelta
        from model.chat_sessions import ChatSessionsModel
        from config.constant import SessionHistoryConstants
        session_entity = ChatSessionsModel.get_by_session_id(session_id)
        expire_hours = SessionHistoryConstants.SESSION_EXPIRE_HOURS_MARKETING
        if session_entity and session_entity.session_type == 2:
            expire_hours = SessionHistoryConstants.SESSION_EXPIRE_HOURS_MARKETING
        else:
            expire_hours = SessionHistoryConstants.SESSION_EXPIRE_HOURS_SCRIPT
        expires_at = datetime.now() + timedelta(hours=expire_hours)
        ChatSessionsModel.update_model(
            session_id=session_id,
            model=model_request.model,
            model_id=model_id,
            vendor_id=vendor_id,
            expires_at=expires_at
        )

        logger.info(f'模型切换成功 - session_id: {session_id}, model: {model_request.model}')

        return JSONResponse({
            'success': True,
            'message': '模型切换成功',
            'model': model_request.model
        })
    except Exception as e:
        logger.error(f'切换模型失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)


# ==================== 生图模型配置 API ====================


def _marketing_media_preferences_sync(
    user_id: str,
    world_id: str,
    include_video: bool = True,
):
    """读取媒体生成偏好槽位。

    include_video=False 时只读 image 槽位：剧本智能体（session_type=1）不支持
    视频生成，video 槽位无消费者，读它会连带触发 default_model 的驱动可用性
    查询（同步 DB），并在无可用视频模型时抛 MODEL_REQUIRED 让任务创建 400。
    """
    profiles = {}
    slot_groups = [(MediaGenerationType.IMAGE, MediaGenerationMode.IMAGE_MODES)]
    if include_video:
        slot_groups.append((MediaGenerationType.VIDEO, MediaGenerationMode.VIDEO_MODES))
    for media_type, modes in slot_groups:
        for mode in modes:
            profile = MediaGenerationPreferenceService.get_profile(
                user_id,
                world_id,
                MediaGenerationSurface.MARKETING_UI,
                media_type,
                mode,
            )
            profiles[MediaGenerationPreferenceService.slot_key(media_type, mode)] = profile
    return profiles


def _resolve_explicit_image_task_id(image_preferences: Dict[str, Any], image_mode: str):
    """从 image_preferences 解析显式生图 task_id（请求级，优先于世界默认偏好）。"""
    explicit_image_task_id = image_preferences.get('task_id')
    if explicit_image_task_id not in (None, ''):
        try:
            return int(explicit_image_task_id)
        except (TypeError, ValueError):
            return None
    model_name = image_preferences.get('model_name')
    if not model_name:
        return None
    required_category = (
        TaskCategory.IMAGE_EDIT
        if image_mode == MediaGenerationMode.IMAGE_EDIT
        else TaskCategory.TEXT_TO_IMAGE
    )
    matched = next(
        (
            config for config in UnifiedConfigRegistry.get_all()
            if (
                config.matches_identifier(model_name)
                if callable(getattr(config, 'matches_identifier', None))
                else config.name == model_name or config.key == model_name
            )
            and required_category in {config.category, *(config.categories or [])}
        ),
        None,
    )
    return matched.id if matched else None


def _apply_image_task_id_to_execution_profiles(
    user_id: str,
    world_id: str,
    profiles: Dict[str, Any],
    request_slots: set,
    image_preferences: Dict[str, Any],
    explicit_image_task_id: int,
    *,
    persist_world_default: bool = True,
) -> None:
    """将显式生图模型写入本任务的 image 槽位快照来源。

    - 同时尝试 text_to_image / image_edit（模型不兼容则跳过该槽）
    - 默认仍写入 marketing_ui media_pref 作为「下次任务默认」；任务真相源是随后的 generation_snapshots
    """
    base_image_profile = dict(image_preferences)
    base_image_profile['task_id'] = int(explicit_image_task_id)
    for mode in (MediaGenerationMode.TEXT_TO_IMAGE, MediaGenerationMode.IMAGE_EDIT):
        image_slot = MediaGenerationPreferenceService.slot_key(MediaGenerationType.IMAGE, mode)
        existing = profiles.get(image_slot) or {}
        mode_profile = {
            key: value
            for key, value in {**existing, **base_image_profile}.items()
            if key in MediaGenerationPreferenceService.PROFILE_FIELDS or key == 'task_id'
        }
        mode_profile['task_id'] = int(explicit_image_task_id)
        try:
            if persist_world_default:
                saved = MediaGenerationPreferenceService.save_profile(
                    user_id,
                    world_id,
                    MediaGenerationSurface.MARKETING_UI,
                    MediaGenerationType.IMAGE,
                    mode,
                    mode_profile,
                )
            else:
                # 仅本任务内存覆盖：校验模型兼容性但不落库
                config = MediaGenerationPreferenceService.validate_model(
                    mode_profile.get('task_id'),
                    MediaGenerationType.IMAGE,
                    mode,
                    image_mode=mode_profile.get('image_mode'),
                )
                saved = dict(mode_profile)
                saved.update(
                    {
                        'schema_version': 1,
                        'task_id': int(config.id),
                        'model_key': config.key,
                        'model_name': config.name,
                    }
                )
            profiles[image_slot] = saved
            request_slots.add(image_slot)
        except (MediaGenerationPreferenceError, ValueError, TypeError) as mode_err:
            logger.warning(
                '任务创建时写入 image 槽位跳过: user_id=%s world_id=%s mode=%s task_id=%s err=%s',
                user_id, world_id, mode, explicit_image_task_id, mode_err,
            )


def _apply_video_task_id_to_execution_profiles(
    user_id: str,
    world_id: str,
    profiles: Dict[str, Any],
    request_slots: set,
    video_preferences: Dict[str, Any],
    explicit_video_task_id: int,
    *,
    persist_world_default: bool = True,
) -> None:
    """将界面选中的视频模型写入所有兼容的 video 槽位快照。

    避免只写入 text_to_video / image_to_video，参考生视频槽仍停留在
    MiniMax H3 参考生视频默认值，导致界面显示 Seedance 2.5、实际却跑 H3。
    """
    from config.unified_config import resolve_video_clone_task_config

    base_video_profile = dict(video_preferences)
    for mode in MediaGenerationMode.VIDEO_MODES:
        mode_task_id = int(explicit_video_task_id)
        if mode == MediaGenerationMode.REFERENCE_TO_VIDEO:
            resolved = resolve_video_clone_task_config(mode_task_id)
            if resolved is not None:
                mode_task_id = int(resolved.id)
        video_slot = MediaGenerationPreferenceService.slot_key(MediaGenerationType.VIDEO, mode)
        existing = profiles.get(video_slot) or {}
        mode_profile = {
            key: value
            for key, value in {**existing, **base_video_profile}.items()
            if key in MediaGenerationPreferenceService.PROFILE_FIELDS or key == 'task_id'
        }
        mode_profile['task_id'] = mode_task_id
        try:
            if persist_world_default:
                saved = MediaGenerationPreferenceService.save_profile(
                    user_id,
                    world_id,
                    MediaGenerationSurface.MARKETING_UI,
                    MediaGenerationType.VIDEO,
                    mode,
                    mode_profile,
                )
            else:
                config = MediaGenerationPreferenceService.validate_model(
                    mode_profile.get('task_id'),
                    MediaGenerationType.VIDEO,
                    mode,
                    image_mode=mode_profile.get('image_mode'),
                    has_reference_audio_video=(mode == MediaGenerationMode.REFERENCE_TO_VIDEO),
                )
                saved = dict(mode_profile)
                saved.update(
                    {
                        'schema_version': 1,
                        'task_id': int(config.id),
                        'model_key': config.key,
                        'model_name': config.name,
                    }
                )
            profiles[video_slot] = saved
            request_slots.add(video_slot)
        except (MediaGenerationPreferenceError, ValueError, TypeError) as mode_err:
            logger.warning(
                '任务创建时写入 video 槽位跳过: user_id=%s world_id=%s mode=%s task_id=%s err=%s',
                user_id, world_id, mode, mode_task_id, mode_err,
            )


def _build_marketing_task_execution_context_sync(
    user_id: str,
    world_id: str,
    task_request,
    session_type: int = 2,
) -> Dict[str, Any]:
    """构建任务级媒体生成快照。

    session_type != 2（剧本智能体）时只建 image 槽位：剧本链路不支持视频生成，
    video 槽位无任何消费者，而其校验会以「模型不支持参考视频或参考音频」
    （MODEL_INPUT_UNSUPPORTED）让任务创建 400——用户上传视频做剧本改写时
    task_request.video_urls 非空，参考视频槽位会被按「本次要用参考视频生成」
    校验，而该槽位持久化的模型（历史遗留默认）往往不支持参考视频。
    """
    include_video = session_type == 2
    profiles = _marketing_media_preferences_sync(
        user_id, world_id, include_video=include_video
    )
    request_slots = set()

    image_preferences = dict(task_request.image_preferences or {})
    image_mode = MediaGenerationPreferenceService.determine_mode(
        MediaGenerationType.IMAGE,
        image_urls=task_request.image_urls,
    )
    explicit_image_task_id = _resolve_explicit_image_task_id(image_preferences, image_mode)
    if explicit_image_task_id is not None:
        _apply_image_task_id_to_execution_profiles(
            user_id,
            world_id,
            profiles,
            request_slots,
            image_preferences,
            explicit_image_task_id,
            persist_world_default=True,
        )

    if include_video:
        video_preferences = dict(task_request.video_preferences or {})
        # 智能适配(auto)不是可落库的具体模式：快照槽位只存具体值，先摘除，
        # 避免 'auto' 经 save_profile/validate_model 持久化进槽位 profile。
        if video_preferences.get('image_mode') == ImageMode.AUTO:
            video_preferences.pop('image_mode', None)
        explicit_video_task_id = video_preferences.get('task_id')
        if explicit_video_task_id in (None, '') and video_preferences.get('model_name'):
            wanted = str(video_preferences.get('model_name') or '').strip()
            if wanted:
                matched = next(
                    (
                        config for config in UnifiedConfigRegistry.get_all()
                        if wanted in {
                            config.name,
                            config.key,
                            getattr(config, 'short_key', None),
                        }
                        and TaskCategory.IMAGE_TO_VIDEO in {config.category, *(config.categories or [])}
                    ),
                    None,
                )
                if matched:
                    explicit_video_task_id = matched.id
        if explicit_video_task_id not in (None, ''):
            _apply_video_task_id_to_execution_profiles(
                user_id,
                world_id,
                profiles,
                request_slots,
                video_preferences,
                int(explicit_video_task_id),
                persist_world_default=True,
            )

    snapshots = {}
    for slot, profile in profiles.items():
        media_type, mode = slot.split('.', 1)
        snapshots[slot] = MediaGenerationPreferenceService.build_snapshot(
            profile,
            MediaGenerationSurface.MARKETING_UI,
            media_type,
            mode,
            model_source='request' if slot in request_slots else 'preference',
            has_reference_audio_video=(
                mode == MediaGenerationMode.REFERENCE_TO_VIDEO
                and bool(task_request.video_urls or task_request.audio_urls)
            ),
        )
    return {
        'schema_version': 1,
        'surface': MediaGenerationSurface.MARKETING_UI,
        'generation_snapshots': snapshots,
    }


@router.get('/marketing/media-preferences')
@require_permission("world:view")
async def get_marketing_media_preferences(
    request: Request,
    user_id: str = QueryParam(...),
    world_id: str = QueryParam(...),
    header_user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    resolved_user_id = get_user_id_from_header(header_user_id)
    if str(resolved_user_id) != str(user_id):
        return JSONResponse(status_code=403, content={'success': False, 'error': 'user_id 与登录用户不一致'})
    await asyncio.to_thread(ensure_world_access, int(world_id), resolved_user_id, Action.VIEW)
    try:
        profiles = await asyncio.to_thread(
            _marketing_media_preferences_sync, str(resolved_user_id), str(world_id)
        )
        return JSONResponse({'success': True, 'profiles': profiles})
    except MediaGenerationPreferenceError as exc:
        return JSONResponse(status_code=400, content={'success': False, 'error': exc.to_dict()})


@router.put('/marketing/media-preferences')
@require_permission("world:update")
async def update_marketing_media_preference(
    request: Request,
    header_user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    data = await request.json()
    resolved_user_id = get_user_id_from_header(header_user_id)
    user_id = str(data.get('user_id') or '')
    world_id = str(data.get('world_id') or '')
    if not user_id or not world_id:
        return JSONResponse(
            status_code=400,
            content={'success': False, 'error': 'user_id 和 world_id 不能为空'},
        )
    if str(resolved_user_id) != user_id:
        return JSONResponse(status_code=403, content={'success': False, 'error': 'user_id 与登录用户不一致'})
    await asyncio.to_thread(ensure_world_access, int(world_id), resolved_user_id, Action.EDIT)
    try:
        profile = await asyncio.to_thread(
            MediaGenerationPreferenceService.save_profile,
            str(resolved_user_id),
            world_id,
            MediaGenerationSurface.MARKETING_UI,
            data.get('media_type'),
            data.get('mode'),
            data.get('profile'),
        )
        return JSONResponse({'success': True, 'profile': profile})
    except (MediaGenerationPreferenceError, ValueError) as exc:
        error = exc.to_dict() if isinstance(exc, MediaGenerationPreferenceError) else str(exc)
        return JSONResponse(status_code=400, content={'success': False, 'error': error})

@router.get('/text-to-image-models')
async def get_text_to_image_models(scene: Optional[str] = None):
    """获取可用的生图模型列表（从统一配置读取）"""
    try:
        from config.model_catalog import (
            ModelScene,
            annotate_task_models,
            build_tracks_payload,
        )
        models_config = _get_text_to_image_models_from_config()
        models = [
            {
                "task_id": task_id,
                "name": info["name"],
                "computing_power": info["computing_power"],
                "supports_grid_image": info.get("supports_grid_image", False),
                "short_key": info.get("short_key") or "",
                "key": info.get("key") or "",
            }
            for task_id, info in models_config.items()
        ]
        catalog_scene = scene or ModelScene.IMAGE_TEXT_TO_IMAGE
        models = annotate_task_models(models, catalog_scene)
        catalog = build_tracks_payload(catalog_scene, models, kind="task")
        default_task_id = DEFAULT_TEXT_TO_IMAGE_TASK_ID
        value_route = (catalog.get("tracks") or {}).get("value", {}).get("default_route") or {}
        if value_route.get("task_id") is not None:
            default_task_id = value_route["task_id"]
        return JSONResponse({
            "success": True,
            "models": models,
            "default_task_id": default_task_id,
            "catalog": catalog,
        })
    except Exception as e:
        logger.error(f'获取生图模型列表失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)


@router.post('/text-to-image-model')
@require_permission("script_session:update")
async def set_text_to_image_model(request: Request):
    """设置生图模型。

    scope:
      - session（默认）：本对话草稿 chat_sessions.text_to_image_model_id
      - world_default：世界默认（legacy + media_pref），供新会话种子；不改当前会话草稿

    鉴权 + 属主断言：user_id 必须与登录身份一致；scope=session 时会话归属
    也须一致（防跨用户改写他人会话生图草稿）。
    """
    try:
        data = await request.json()
        user_id = str(data.get('user_id', ''))
        world_id = str(data.get('world_id', ''))
        session_id = data.get('session_id')
        scope = str(data.get('scope') or IMAGE_MODEL_SCOPE_SESSION).strip().lower()
        if scope not in (IMAGE_MODEL_SCOPE_SESSION, IMAGE_MODEL_SCOPE_WORLD_DEFAULT):
            return JSONResponse({
                'success': False,
                'error': f'无效的 scope: {scope}，有效值为 session / world_default',
            }, status_code=400)
        # 支持 model_id 和 task_id 两种参数名
        task_id = data.get('task_id') or data.get('model_id')

        # 如果没有提供 user_id 和 world_id，尝试从 session 中获取
        if (not user_id or not world_id) and session_id:
            session = session_storage.load_session(
                session_id=session_id,
                task_manager=task_manager,
                file_manager=file_manager,
                tool_executor=tool_executor,
                agents_config=agents_config
            )
            if session and hasattr(session, 'user_id') and hasattr(session, 'world_id'):
                user_id = str(session.user_id)
                world_id = str(session.world_id)
                logger.info(f'从 session 获取 user_id 和 world_id - session_id: {session_id}, user_id: {user_id}, world_id: {world_id}')

        if not user_id or not world_id:
            return JSONResponse({
                'success': False,
                'error': 'user_id 和 world_id 不能为空'
            }, status_code=400)

        # 属主断言：user_id 必须与登录身份一致（防匿名/跨用户改他人偏好与会话草稿）
        claimed_error = check_claimed_user_id(user_id, get_auth_user_id(request))
        if claimed_error:
            return claimed_error
        # scope=session 时会话归属也须与登录身份一致（防跨用户写他人会话草稿）
        if session_id and scope == IMAGE_MODEL_SCOPE_SESSION:
            def _session_owner():
                from model.chat_sessions import ChatSessionsModel
                chat_session = ChatSessionsModel.get_by_session_id(str(session_id))
                return getattr(chat_session, 'user_id', None) if chat_session else None

            session_owner = await asyncio.to_thread(_session_owner)
            if session_owner is None or str(session_owner) != str(get_auth_user_id(request)):
                return JSONResponse({
                    'success': False,
                    'error': '会话不存在或不属于当前用户',
                }, status_code=404)

        if task_id is None:
            return JSONResponse({
                'success': False,
                'error': 'task_id 不能为空'
            }, status_code=400)

        try:
            task_id = int(task_id)
        except (TypeError, ValueError):
            return JSONResponse({
                'success': False,
                'error': 'task_id 必须为数字'
            }, status_code=400)

        # 从配置获取有效模型列表
        models_config = _get_text_to_image_models_from_config()
        if task_id not in models_config:
            return JSONResponse({
                'success': False,
                'error': f'无效的 task_id: {task_id}，有效值为: {list(models_config.keys())}'
            }, status_code=400)

        if scope == IMAGE_MODEL_SCOPE_WORLD_DEFAULT:
            await asyncio.to_thread(set_text_to_image_model_id, user_id, world_id, task_id)
            await asyncio.to_thread(
                _sync_image_model_to_media_pref_world_default, user_id, world_id, task_id
            )
        else:
            # 本对话：只更新会话草稿；兼容无 session_id 的旧调用则回退写 legacy
            if session_id:
                try:
                    from model.chat_sessions import ChatSessionsModel
                    await asyncio.to_thread(
                        ChatSessionsModel.update_model,
                        session_id=session_id,
                        model=None,
                        model_id=None,
                        text_to_image_model_id=task_id,
                    )
                    logger.info(
                        f'已更新会话生图草稿 - session_id: {session_id}, task_id: {task_id}'
                    )
                except Exception as db_error:
                    logger.error(f'更新会话生图草稿失败: {db_error}')
                    return JSONResponse({
                        'success': False,
                        'error': f'更新会话生图模型失败: {db_error}',
                    }, status_code=500)
            else:
                await asyncio.to_thread(set_text_to_image_model_id, user_id, world_id, task_id)

        # 同步保存比例和分辨率偏好（世界级输出偏好，与 scope 无关）
        ratio = data.get('ratio')
        resolution = data.get('resolution')
        if ratio or resolution:
            prefs = await asyncio.to_thread(get_image_preferences, user_id, world_id)
            if ratio:
                prefs['ratio'] = ratio
            if resolution:
                prefs['resolution'] = resolution
            await asyncio.to_thread(set_image_preferences, user_id, world_id, prefs)

        model_info = models_config[task_id]
        logger.info(
            f'生图模型设置成功 - scope={scope}, user_id={user_id}, world_id={world_id}, '
            f'task_id={task_id}, model={model_info["name"]}'
        )

        return JSONResponse({
            'success': True,
            'message': '生图模型设置成功',
            'task_id': task_id,
            'model_name': model_info["name"],
            'scope': scope,
        })
    except Exception as e:
        logger.error(f'设置生图模型失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)


@router.get('/text-to-image-model')
@require_permission("script_session:view")
async def get_current_text_to_image_model(
    request: Request,
    user_id: str = QueryParam(...),
    world_id: str = QueryParam(...),
    session_id: Optional[str] = QueryParam(None)
):
    """获取当前生效的生图模型配置。

    读取优先级：会话草稿（session_id 对应的 chat_sessions.text_to_image_model_id）
    > 世界默认 legacy 偏好（text_to_image_model / media_pref 回填源）。
    显式传入 session_id 可让前端回显与用户在本对话内的切换保持一致，避免刷新后被世界默认覆盖。

    鉴权 + 属主断言：user_id 必须与登录身份一致（防匿名/跨用户读他人模型配置）。
    """
    try:
        claimed_error = check_claimed_user_id(user_id, get_auth_user_id(request))
        if claimed_error:
            return claimed_error

        # 优先读取会话草稿：用户在本对话内切换的生图模型
        session_task_id = None
        if session_id:
            def _load_session_draft():
                from model.chat_sessions import ChatSessionsModel
                session = ChatSessionsModel.get_by_session_id(session_id)
                return getattr(session, 'text_to_image_model_id', None) if session else None

            session_task_id = await asyncio.to_thread(_load_session_draft)

        # 会话草稿有效则采用，否则回退世界默认
        if session_task_id is not None:
            task_id = session_task_id
        else:
            task_id = await asyncio.to_thread(get_text_to_image_model_id, user_id, world_id)

        models_config = _get_text_to_image_models_from_config()
        model_info = models_config.get(task_id, models_config.get(DEFAULT_TEXT_TO_IMAGE_TASK_ID, {}))

        return JSONResponse({
            'success': True,
            'task_id': task_id,
            'model_name': model_info.get("name", "unknown"),
            'computing_power': model_info.get("computing_power", 0),
            'scope': 'session' if session_task_id is not None else 'world_default',
        })
    except Exception as e:
        logger.error(f'获取生图模型配置失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)


@router.get('/world-defaults/llm')
@require_permission("script_session:view")
async def get_world_default_llm(
    request: Request,
    user_id: str = QueryParam(...),
    world_id: str = QueryParam(...),
):
    """获取世界级默认对话模型（user_id 须与登录身份一致，防跨用户读他人配置）。"""
    try:
        claimed_error = check_claimed_user_id(user_id, get_auth_user_id(request))
        if claimed_error:
            return claimed_error
        pref = await asyncio.to_thread(get_default_llm_model, user_id, world_id)
        return JSONResponse({
            'success': True,
            'default': pref,
        })
    except Exception as e:
        logger.error(f'获取默认对话模型失败: {str(e)}')
        return JSONResponse({'success': False, 'error': str(e)}, status_code=500)


@router.put('/world-defaults/llm')
@require_permission("script_session:update")
async def put_world_default_llm(request: Request):
    """设置世界级默认对话模型（新会话种子；不改当前会话）。

    鉴权 + 属主断言：user_id 必须与登录身份一致（防跨用户改他人默认 LLM，
    含植入不存在的模型名致智能插入持续 500）。
    """
    try:
        data = await request.json()
        user_id = str(data.get('user_id') or '')
        world_id = str(data.get('world_id') or '')
        if not user_id or not world_id:
            return JSONResponse(
                {'success': False, 'error': 'user_id 和 world_id 不能为空'},
                status_code=400,
            )
        claimed_error = check_claimed_user_id(user_id, get_auth_user_id(request))
        if claimed_error:
            return claimed_error
        model = data.get('model')
        if not model:
            return JSONResponse({'success': False, 'error': 'model 不能为空'}, status_code=400)
        try:
            saved = await asyncio.to_thread(
                set_default_llm_model,
                user_id,
                world_id,
                {
                    'model': model,
                    'model_id': data.get('model_id'),
                    'vendor_id': data.get('vendor_id'),
                    'name': data.get('name') or model,
                },
            )
        except (TypeError, ValueError) as exc:
            return JSONResponse({'success': False, 'error': str(exc)}, status_code=400)
        logger.info(
            f'默认对话模型已设置 user_id={user_id} world_id={world_id} model={saved.get("model")}'
        )
        return JSONResponse({'success': True, 'default': saved})
    except Exception as e:
        logger.error(f'设置默认对话模型失败: {str(e)}')
        return JSONResponse({'success': False, 'error': str(e)}, status_code=500)


@router.get('/video-model')
@require_permission("script_session:view")
async def get_video_models(
    request: Request,
    category: str = QueryParam("text_to_video"),
    user_id: Optional[str] = QueryParam(None),
    world_id: Optional[str] = QueryParam(None)
):
    """获取可用的视频模型列表"""
    try:
        from config.unified_config import UnifiedConfigRegistry, TaskCategory

        valid_categories = [TaskCategory.TEXT_TO_VIDEO, TaskCategory.IMAGE_TO_VIDEO]
        if category not in valid_categories:
            return JSONResponse({
                'success': False,
                'error': f'无效的 category: {category}，有效值为: {valid_categories}'
            }, status_code=400)

        configs = UnifiedConfigRegistry.get_by_category(category)
        models = []
        for c in configs:
            if c.enabled and not c.hidden:
                models.append({
                    'task_id': c.id,
                    'key': c.key,
                    'name': c.name,
                    'supported_durations': c.supported_durations or [],
                    'default_duration': c.default_duration,
                    'supported_ratios': c.supported_ratios or [],
                    'computing_power': c.get_computing_power() if c.computing_power else 0
                })

        # 获取当前用户的偏好（带 user_id 时须与登录身份一致，防跨用户读他人偏好）
        current_task_id = None
        if user_id and world_id:
            claimed_error = check_claimed_user_id(user_id, get_auth_user_id(request))
            if claimed_error:
                return claimed_error
            if category == TaskCategory.TEXT_TO_VIDEO:
                current_task_id = get_text_to_video_model_id(user_id, world_id)
            else:
                current_task_id = get_image_to_video_model_id(user_id, world_id)

        return JSONResponse({
            'success': True,
            'category': category,
            'models': models,
            'current_task_id': current_task_id
        })
    except Exception as e:
        logger.error(f'获取视频模型列表失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)


@router.post('/video-model')
@require_permission("script_session:update")
async def set_video_model(request: Request):
    """设置视频模型偏好（鉴权 + 属主断言：user_id 必须与登录身份一致）"""
    from config.unified_config import UnifiedConfigRegistry, TaskCategory
    try:
        data = await request.json()
        user_id = str(data.get('user_id', ''))
        world_id = str(data.get('world_id', ''))
        task_id = data.get('task_id')
        category = data.get('category', TaskCategory.TEXT_TO_VIDEO)

        if not user_id or not world_id:
            return JSONResponse({
                'success': False,
                'error': 'user_id 和 world_id 不能为空'
            }, status_code=400)

        # 属主断言：user_id 必须与登录身份一致（防跨用户改他人视频模型偏好）
        claimed_error = check_claimed_user_id(user_id, get_auth_user_id(request))
        if claimed_error:
            return claimed_error

        if task_id is None:
            return JSONResponse({
                'success': False,
                'error': 'task_id 不能为空'
            }, status_code=400)

        try:
            task_id = int(task_id)
        except (TypeError, ValueError):
            return JSONResponse({
                'success': False,
                'error': 'task_id 必须为数字'
            }, status_code=400)

        # 验证 task_id 是否属于指定类别
        config = UnifiedConfigRegistry.get_by_id(task_id)
        if not config:
            return JSONResponse({
                'success': False,
                'error': f'无效的 task_id: {task_id}'
            }, status_code=400)

        # 验证类别匹配
        valid_categories = [TaskCategory.TEXT_TO_VIDEO, TaskCategory.IMAGE_TO_VIDEO]
        if category not in valid_categories:
            return JSONResponse({
                'success': False,
                'error': f'无效的 category: {category}'
            }, status_code=400)

        # 检查模型的类别是否包含请求的类别
        model_categories = [config.category]
        if config.categories:
            model_categories.extend(config.categories)
        if category not in model_categories:
            return JSONResponse({
                'success': False,
                'error': f'模型 {config.name} 不属于类别 {category}'
            }, status_code=400)

        # 保存偏好：检查模型实际支持的所有 category，对每个匹配的都设置
        if TaskCategory.TEXT_TO_VIDEO in model_categories:
            set_text_to_video_model_id(user_id, world_id, task_id)
        if TaskCategory.IMAGE_TO_VIDEO in model_categories:
            set_image_to_video_model_id(user_id, world_id, task_id)

        # 同步更新 video_preferences 缓存（含 model_name、ratio、duration 等）
        video_prefs = data.get('video_preferences')
        if video_prefs and isinstance(video_prefs, dict):
            existing_prefs = get_video_preferences(user_id, world_id)
            existing_prefs.update(video_prefs)
            existing_prefs['task_id'] = task_id
            existing_prefs['model_name'] = config.name
            set_video_preferences(user_id, world_id, existing_prefs)

        return JSONResponse({
            'success': True,
            'task_id': task_id,
            'model_name': config.name,
            'category': category
        })
    except Exception as e:
        logger.error(f'设置视频模型偏好失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)


@router.get('/sessions')
@require_permission("script_session:view")
async def list_sessions(
    request: Request,
    user_id: Optional[str] = QueryParam(None),
    world_id: Optional[str] = QueryParam(None),
    session_type: Optional[int] = QueryParam(None)
):
    """列出会话（须登录；user_id 必须与登录身份一致，防止跨用户枚举他人会话）"""
    try:
        from model.chat_sessions import ChatSessionsModel

        if user_id:
            # 身份一致性校验：查询参数 user_id 与登录身份不一致时 403。
            # 背景（2026-10-12 课堂事故）：学生打开带他人 user_id 的链接，本接口曾把
            # 该他人的最新会话原样返回，前端复用后每次发消息都被属主断言 404，
            # 页面始终报「发送消息失败」且无法自愈。
            claimed_error = check_claimed_user_id(user_id, get_auth_user_id(request))
            if claimed_error:
                return claimed_error

            # 从数据库查询用户的会话
            entities = ChatSessionsModel.list_by_user(user_id, world_id, active_only=True, limit=100, session_type=session_type)
            def _extract_title(entity):
                """获取会话标题：优先用数据库 title，否则从对话历史提取"""
                if entity.title:
                    return entity.title
                for msg in entity.conversation_history:
                    if isinstance(msg, dict) and msg.get('role') == 'user':
                        content = msg.get('content', '')
                        if isinstance(content, str) and content.strip():
                            # 去除 HTML 标签和图片引用，取纯文本
                            clean = re.sub(r'<[^>]+>', '', content).strip()
                            clean = re.sub(r'\[图片\d+\]', '', clean).strip()
                            clean = re.sub(r'\s+', ' ', clean).strip()
                            if clean:
                                return clean[:20] + ('...' if len(clean) > 20 else '')
                return '新对话'

            session_list = [
                {
                    'session_id': e.session_id,
                    'user_id': e.user_id,
                    'world_id': e.world_id,
                    'title': _extract_title(e),
                    'created_at': e.created_at.isoformat() if e.created_at else None,
                    'updated_at': e.updated_at.isoformat() if e.updated_at else None,
                    'model': e.model,
                    'message_count': len(e.conversation_history)
                }
                for e in entities
            ]
        else:
            # 无 user_id 的调试路径会列出进程内全部缓存会话（含所有用户的数据），仅限管理员访问
            admin_user = await asyncio.to_thread(UsersModel.get_by_id, get_auth_user_id(request))
            if not admin_user or getattr(admin_user, 'role', None) != 'admin':
                return JSONResponse({
                    'success': False,
                    'error': '需要管理员权限'
                }, status_code=403)

            # 列出缓存中的会话（用于调试）
            session_list = []
            cached_ids = session_storage.get_cached_sessions()
            for sid in cached_ids:
                session = session_storage.load_session(
                    session_id=sid,
                    task_manager=task_manager,
                    file_manager=file_manager,
                    tool_executor=tool_executor,
                    agents_config=agents_config
                )
                if session:
                    # 从对话历史提取标题
                    title = '新对话'
                    for msg in session.get_history():
                        if isinstance(msg, dict) and msg.get('role') == 'user':
                            content = msg.get('content', '')
                            if isinstance(content, str) and content.strip():
                                clean = re.sub(r'<[^>]+>', '', content).strip()
                                # 去除 URL 和图片标签，只保留用户文字
                                clean = re.sub(r'https?://\S+', '', clean).strip()
                                clean = re.sub(r'\[图片\d+][（(]URL:[\s\S]*?[）)]\n?', '', clean).strip()
                                clean = re.sub(r'\s+', ' ', clean).strip()
                                if clean:
                                    title = clean[:20] + ('...' if len(clean) > 20 else '')
                                    break
                    session_list.append({
                        'session_id': sid,
                        'user_id': session.user_id,
                        'world_id': session.world_id,
                        'title': title,
                        'created_at': session.created_at.isoformat() if session.created_at else None,
                        'updated_at': session.updated_at.isoformat() if session.updated_at else None,
                        'message_count': len(session.get_history())
                    })

        return JSONResponse({
            'success': True,
            'sessions': session_list
        })
    except Exception as e:
        logger.error(f'获取会话列表失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

# ==================== 模型和算力 API ====================


@router.delete('/session/{session_id}')
@require_permission("script_session:delete")
async def delete_session(request: Request, session_id: str):
    """删除会话（软删除）"""
    try:
        from model.chat_sessions import ChatSessionsModel
        # 属主断言：会话不存在或非本人会话一律 404（防枚举），与 history/clear/compress/task 同规则
        entity = await asyncio.to_thread(ChatSessionsModel.get_by_session_id, session_id)
        if not entity:
            return JSONResponse({'success': False, 'error': '会话不存在'}, status_code=404)
        owner_error = ensure_owner(entity.user_id, get_auth_user_id(request))
        if owner_error:
            return owner_error
        affected = await asyncio.to_thread(
            ChatSessionsModel.soft_delete, session_id, entity.session_type
        )
        if affected > 0:
            return JSONResponse({'success': True})
        return JSONResponse({'success': False, 'error': '会话不存在'}, status_code=404)
    except Exception as e:
        logger.error(f'删除会话失败: {str(e)}')
        return JSONResponse({'success': False, 'error': str(e)}, status_code=500)


@router.put('/session/{session_id}/title')
@require_permission("script_session:update")
async def update_session_title(request: Request, session_id: str, body: SessionTitleUpdateRequest):
    """更新会话标题"""
    try:
        if not body.title.strip():
            return JSONResponse({'success': False, 'error': '标题不能为空'}, status_code=400)
        from model.chat_sessions import ChatSessionsModel
        # 属主断言：会话不存在或非本人会话一律 404（防枚举）
        entity = await asyncio.to_thread(ChatSessionsModel.get_by_session_id, session_id)
        if not entity:
            return JSONResponse({'success': False, 'error': '会话不存在'}, status_code=404)
        owner_error = ensure_owner(entity.user_id, get_auth_user_id(request))
        if owner_error:
            return owner_error
        affected = await asyncio.to_thread(
            ChatSessionsModel.update_title, session_id, body.title.strip()
        )
        if affected > 0:
            return JSONResponse({'success': True})
        return JSONResponse({'success': False, 'error': '会话不存在'}, status_code=404)
    except Exception as e:
        logger.error(f'更新会话标题失败: {str(e)}')
        return JSONResponse({'success': False, 'error': str(e)}, status_code=500)

@router.get('/vendors')
async def get_vendors():
    """获取所有供应商列表（含图标），供前端动态加载"""
    try:
        from model.vendor import VendorDAO
        from config.constant import VENDOR_ICONS
        vendors = VendorDAO.get_all()
        result = []
        for v in vendors:
            result.append({
                'id': v.id,
                'vendor_name': v.vendor_name,
                'note': v.note,
                'icon': VENDOR_ICONS.get(v.vendor_name, '📦')
            })
        return JSONResponse({'success': True, 'vendors': result})
    except Exception as e:
        logger.error(f'获取供应商列表失败: {str(e)}')
        return JSONResponse({'success': False, 'error': str(e)}, status_code=500)


@router.get('/models')
async def list_models_endpoint(scene: Optional[str] = None):
    """获取可用的 AI 模型列表，根据 vendor 表分组。

    scene 可选，传入后附加性价比/效果双档 catalog，并为每条模型标注 track。
    """
    try:
        result = await asyncio.wait_for(
            get_available_models(),
            timeout=USER_MODULE_DB_OPERATION_TIMEOUT_SECONDS,
        )
        models = result.get('models') or []
        catalog_scene = scene or ModelScene.LLM_CHAT
        models = annotate_llm_models(models, catalog_scene)
        catalog = build_tracks_payload(catalog_scene, models, kind="llm")
        return JSONResponse({
            'success': True,
            'models': models,
            'catalog': catalog,
        })
    except Exception as e:
        logger.error(f'获取模型列表失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

# ==================== 文件同步 API ====================

async def _ensure_world_owner(world_id, auth_user_id: Optional[int]) -> Optional[JSONResponse]:
    """隔离空间下校验 world 属主（与 sync_database_to_files 的 filter_by_user 语义一致）。

    共享空间（社区版）下 world 多人可见，跳过属主校验。
    """
    from config.constant import Edition
    if not Edition.is_space_isolated():
        return None
    try:
        from model.world import WorldModel
        world = await asyncio.to_thread(WorldModel.get_by_id, int(world_id))
    except (TypeError, ValueError):
        from perseids_server.utils.auth_identity import owner_mismatch_response
        return owner_mismatch_response()
    return ensure_owner(world.user_id if world else None, auth_user_id)

@router.post('/sync-files')
@require_permission("world:sync_files")
async def sync_files(request: Request, sync_request: SyncFilesRequest):
    """同步数据库到文件系统"""
    try:
        # user_id 一律以登录身份为准；body 携带值不一致时拒绝
        auth_user_id = get_auth_user_id(request)
        claimed_error = check_claimed_user_id(sync_request.user_id, auth_user_id)
        if claimed_error:
            return claimed_error
        owner_error = await _ensure_world_owner(sync_request.world_id, auth_user_id)
        if owner_error:
            return owner_error

        user_id = str(auth_user_id)
        world_id = sync_request.world_id
        auth_token = normalize_authorization_token(request.headers.get('authorization'))

        # 调用同步函数（强制覆盖）
        sync_result = sync_database_to_files(user_id, world_id, auth_token, force_overwrite=True)
        
        response_data = {
            'success': True,
            'message': '数据库内容已同步到文件系统'
        }
        
        # 如果有差异文件被覆盖，添加提示信息
        if sync_result['overwritten_files']:
            response_data['overwritten_files'] = sync_result['overwritten_files']
            response_data['message'] = f"数据库内容已同步到文件系统，以下文件存在差异并已被覆盖: {', '.join(sync_result['overwritten_files'])}"
        
        return JSONResponse(response_data)
    except Exception as e:
        logger.error(f'同步文件失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e),
            'message': f'同步失败: {str(e)}'
        }, status_code=500)

def build_location_spatial_publish_fields(loc_data: dict) -> Dict[str, Any]:
    """场景 3D 空间字段写回规划：草稿非空才写，缺键/空值不动 DB（清除走专用接口）。"""
    if not isinstance(loc_data, dict):
        return {}
    fields: Dict[str, Any] = {}
    for key in ('three_scene_code', 'three_scene_code_initial'):
        value = loc_data.get(key)
        if isinstance(value, str) and value.strip():
            fields[key] = value
    glb_url = normalize_env_glb_url(loc_data.get('glb_url'))
    if glb_url:
        fields['glb_url'] = glb_url
    for key in ('anchor_json', 'spatial_json', 'entrances'):
        value = loc_data.get(key)
        if isinstance(value, (dict, list)):
            fields[key] = json.dumps(value, ensure_ascii=False)
        elif isinstance(value, str) and value.strip():
            fields[key] = value
    return fields


def build_location_publish_fields(existing: Any, loc_data: dict) -> Dict[str, Any]:
    """入库 Phase A：已存在场景本次要写哪些字段（纯函数，便于单测）。

    字段所有权见 docs/backend/reference_images_ownership.md：
    - description：草稿所有，照常覆盖；
    - reference_image：草稿所有，但只在文件仓有值时覆盖。默认照片派生顶视图 / 对面图 /
      3D 世界，被清空代价高，空值 / 缺键不动 DB（清空走专用删除接口）；
    - reference_images：文件仓给出列表（含 []）才做条目级合并——系统条目（顶视图 /
      对面图）以 DB 为准，草稿条目以文件仓为准；键缺失不动；合并结果无变化不写。
    - glb_url：草稿所有（现成 3D 环境 GLB 绑定），只在文件仓有合法值时覆盖
      （normalize 失败/空值/缺键不动 DB；与 reference_image 同所有权语义，
      清除绑定走 DB/API 专用路径）。
    """
    fields: Dict[str, Any] = {'description': loc_data.get('description')}
    reference_image = loc_data.get('reference_image')
    if reference_image:
        fields['reference_image'] = reference_image
    fields.update(build_location_spatial_publish_fields(loc_data))
    reference_images = loc_data.get('reference_images')
    if isinstance(reference_images, list):
        current = getattr(existing, 'reference_images', None)
        merged = merge_published_entries(current, reference_images)
        if merged != parse_reference_images(current):
            fields['reference_images'] = merged
    return fields


@router.post('/submit-to-database')
@require_permission("world:submit_database")
async def submit_to_database(request: Request, submit_request: SubmitDatabaseRequest):
    """批量将所有文件提交到数据库"""
    try:
        # user_id 一律以登录身份为准；body 携带值不一致时拒绝
        auth_user_id = get_auth_user_id(request)
        claimed_error = check_claimed_user_id(submit_request.user_id, auth_user_id)
        if claimed_error:
            return claimed_error
        owner_error = await _ensure_world_owner(submit_request.world_id, auth_user_id)
        if owner_error:
            return owner_error

        user_id = int(auth_user_id)
        world_id = int(submit_request.world_id)

        from model.world import WorldModel
        from model.character import CharacterModel
        from model.location import LocationModel
        from model.script import ScriptModel
        from model.props import PropsModel
        
        results = {
            'worlds': {'success': 0, 'failed': 0, 'skipped': 0, 'errors': []},
            'characters': {'success': 0, 'failed': 0, 'skipped': 0, 'errors': []},
            'scripts': {'success': 0, 'failed': 0, 'skipped': 0, 'errors': []},
            'locations': {'success': 0, 'failed': 0, 'skipped': 0, 'errors': []},
            'props': {'success': 0, 'failed': 0, 'skipped': 0, 'errors': []},
            'total': 0
        }
        
        try:
            # 1. 提交世界文件
            try:
                world_data = file_manager.get_world_json(str(user_id), str(world_id))
                if world_data:
                    existing_world = WorldModel.get_by_id(world_id)
                    if existing_world and existing_world.user_id == user_id:
                        update_data = {}
                        if 'name' in world_data:
                            update_data['name'] = world_data['name']
                        if 'description' in world_data:
                            update_data['description'] = world_data['description']
                        if 'story_outline' in world_data:
                            update_data['story_outline'] = world_data['story_outline']
                        if 'story_type' in world_data:
                            update_data['story_type'] = world_data['story_type']
                        if 'visual_style' in world_data:
                            update_data['visual_style'] = world_data['visual_style']
                        if 'era_environment' in world_data:
                            update_data['era_environment'] = world_data['era_environment']
                        if 'color_language' in world_data:
                            update_data['color_language'] = world_data['color_language']
                        
                        if update_data:
                            WorldModel.update(world_id, **update_data)
                            results['worlds']['success'] += 1
                            results['total'] += 1
                        else:
                            results['worlds']['skipped'] += 1
                    else:
                        results['worlds']['failed'] += 1
                        results['worlds']['errors'].append('世界不存在或无权限访问')
                else:
                    results['worlds']['skipped'] += 1
            except Exception as e:
                logger.error(f"世界文件处理异常: {e}")
                results['worlds']['failed'] += 1
                results['worlds']['errors'].append(f"世界文件: {str(e)}")

            # 2. 提交角色卡
            characters = file_manager.list_characters(str(user_id), str(world_id))
            for char in characters:
                try:
                    # 直接使用 list_characters 返回的 json_data，避免用中文名查找拼音文件名导致找不到
                    char_data = char.get('json_data')
                    if char_data and isinstance(char_data, dict):
                        name = char_data.get('name', char['name'])
                        age = char_data.get('age')
                        identity = char_data.get('identity')
                        appearance = char_data.get('appearance')
                        personality = char_data.get('personality')
                        behavior = char_data.get('behavior')
                        other_info = char_data.get('other_info')
                        reference_image = char_data.get('reference_image')
                        reference_images = char_data.get('reference_images')
                        default_voice = char_data.get('default_voice')
                        voice_desc = char_data.get('voice_desc')

                        # 使用 create_or_update 避免并发竞态导致的重复创建
                        char_id = CharacterModel.create_or_update(
                            world_id=world_id,
                            name=name,
                            user_id=user_id,
                            age=age,
                            identity=identity,
                            appearance=appearance,
                            personality=personality,
                            behavior=behavior,
                            other_info=other_info,
                            reference_image=reference_image,
                            reference_images=reference_images,
                            default_voice=default_voice,
                            voice_desc=voice_desc
                        )
                        # 带参考图的角色入库后异步提取外观锚点（不阻塞拆分流程）
                        if reference_image or reference_images:
                            schedule_anchor_refresh(char_id, reason='script_split_upsert')
                        # 确保 CDN mapping（图片 + 音频）
                        try:
                            from utils.media_mapping_util import ensure_entity_image_mapping
                            from model.media_file_mapping import MediaFileEntity
                            if reference_image:
                                ensure_entity_image_mapping(
                                    user_id=user_id,
                                    image_url=reference_image,
                                    entity_type=MediaFileEntity.CHARACTER,
                                    entity_id=char_id,
                                    label="image"
                                )
                            if default_voice:
                                ensure_entity_image_mapping(
                                    user_id=user_id,
                                    image_url=default_voice,
                                    entity_type=MediaFileEntity.CHARACTER,
                                    entity_id=char_id,
                                    label="voice"
                                )
                        except Exception as e:
                            logger.warning(f"CDN mapping for character {name} failed: {e}")
                        results['characters']['success'] += 1
                        results['total'] += 1
                    else:
                        results['characters']['skipped'] += 1
                except Exception as e:
                    logger.error(f"角色处理异常 {char.get('name', 'UNKNOWN')}: {e}")
                    results['characters']['failed'] += 1
                    results['characters']['errors'].append(f"{char.get('name', 'UNKNOWN')}: {str(e)}")
            
            # 3. 提交剧本
            scripts = file_manager.list_scripts(str(user_id), str(world_id))
            for script in scripts:
                try:
                    script_data = file_manager.get_script(script['file_name'], str(user_id), str(world_id))
                    if script_data and isinstance(script_data, dict):
                        title = script_data.get('title', script['name'])
                        episode_number = script_data.get('episode_number')
                        content = script_data.get('content', '')
                        
                        if not content:
                            results['scripts']['skipped'] += 1
                            continue
                        
                        existing_script = None
                        if episode_number:
                            existing_script = ScriptModel.get_by_episode(world_id, episode_number)
                        
                        if existing_script:
                            ScriptModel.update(
                                existing_script.id,
                                content=content,
                                episode_number=episode_number,
                                title=title
                            )
                            results['scripts']['success'] += 1
                            results['total'] += 1
                        else:
                            ScriptModel.create(
                                world_id=world_id,
                                user_id=user_id,
                                title=title,
                                episode_number=episode_number,
                                content=content
                            )
                            results['scripts']['success'] += 1
                            results['total'] += 1
                    else:
                        results['scripts']['skipped'] += 1
                except Exception as e:
                    results['scripts']['failed'] += 1
                    results['scripts']['errors'].append(f"{script['name']}: {str(e)}")
            
            # 4. 提交场景（两阶段：先建行再按名称挂 parent_id，避免名称被 int 静默丢弃）
            def resolve_location_parent_name(loc_data: dict) -> Optional[str]:
                """文件层父引用：优先 parent_name，其次非纯数字 parent_id 当名称。"""
                if not isinstance(loc_data, dict):
                    return None
                pn = loc_data.get('parent_name')
                if pn is not None and str(pn).strip():
                    return str(pn).strip()
                raw = loc_data.get('parent_id')
                if raw is None or raw == '':
                    return None
                s = str(raw).strip()
                if not s:
                    return None
                # 纯数字视为 DB id，Phase B 单独处理
                if s.isdigit():
                    return None
                return s

            locations = file_manager.list_locations(str(user_id), str(world_id))
            name_to_db_id: Dict[str, int] = {}
            pending_parent_by_name: Dict[str, Optional[str]] = {}
            pending_parent_id_raw: Dict[str, Any] = {}

            # Phase A：upsert 全部场景；已存在不覆盖 parent_id，新建 parent=None
            spatial_auto_gen_ids: List[int] = []
            for loc in locations:
                try:
                    loc_data = loc.get('json_data')
                    if not loc_data or not isinstance(loc_data, dict):
                        results['locations']['skipped'] += 1
                        continue
                    name = loc_data.get('name', loc['name'])
                    description = loc_data.get('description')
                    reference_image = loc_data.get('reference_image')
                    reference_images = loc_data.get('reference_images')
                    glb_url = normalize_env_glb_url(loc_data.get('glb_url'))
                    pending_parent_by_name[name] = resolve_location_parent_name(loc_data)
                    pending_parent_id_raw[name] = loc_data.get('parent_id')

                    existing = LocationModel.get_by_name(world_id, name)
                    if existing:
                        # 按字段所有权写：系统条目保留、草稿条目以文件仓为准、键缺失不动
                        LocationModel.update(existing.id, **build_location_publish_fields(existing, loc_data))
                        loc_id = existing.id
                    else:
                        loc_id = LocationModel.create(
                            world_id=world_id,
                            name=name,
                            user_id=user_id,
                            parent_id=None,
                            reference_image=reference_image,
                            reference_images=reference_images,
                            description=description,
                            glb_url=glb_url or None,
                        )
                        create_spatial_fields = {
                            k: v for k, v in build_location_spatial_publish_fields(loc_data).items()
                            if k != 'glb_url'
                        }
                        if create_spatial_fields:
                            LocationModel.update(loc_id, **create_spatial_fields)
                    name_to_db_id[name] = int(loc_id)
                    # 「生成完场景」同步出 3D 空间：带默认图的场景登记待后台生成
                    # （worker 复核 默认图非空+世界为空 后才真正生成，见 §4.6）
                    if reference_image:
                        spatial_auto_gen_ids.append(int(loc_id))
                    try:
                        if reference_image:
                            from utils.media_mapping_util import ensure_entity_image_mapping
                            from model.media_file_mapping import MediaFileEntity
                            ensure_entity_image_mapping(
                                user_id=user_id,
                                image_url=reference_image,
                                entity_type=MediaFileEntity.LOCATION,
                                entity_id=loc_id,
                                label="image"
                            )
                    except Exception as e:
                        logger.warning(f"CDN mapping for location {name} failed: {e}")
                    results['locations']['success'] += 1
                    results['total'] += 1
                except Exception as e:
                    results['locations']['failed'] += 1
                    results['locations']['errors'].append(f"{loc.get('name', '?')}: {str(e)}")

            # Phase B：按 parent_name / 数字 parent_id 挂接父级（父必须是顶级）
            for child_name, parent_name in pending_parent_by_name.items():
                child_id = name_to_db_id.get(child_name)
                if not child_id:
                    continue
                parent_db_id = None
                raw_parent = pending_parent_id_raw.get(child_name)
                if parent_name:
                    parent_db_id = name_to_db_id.get(parent_name)
                    if not parent_db_id:
                        parent_row = LocationModel.get_by_name(world_id, parent_name)
                        if parent_row:
                            parent_db_id = int(parent_row.id)
                elif raw_parent is not None and str(raw_parent).strip().isdigit():
                    try:
                        cand = int(raw_parent)
                        parent_obj = LocationModel.get_by_id(cand)
                        if parent_obj and int(parent_obj.world_id) == world_id:
                            parent_db_id = cand
                    except (TypeError, ValueError):
                        parent_db_id = None

                if not parent_name and not parent_db_id:
                    # 明确顶层：清空父级
                    try:
                        LocationModel.update(child_id, parent_id=None)
                    except Exception as e:
                        logger.warning(f"Clear parent for location {child_name} failed: {e}")
                    continue

                if not parent_db_id:
                    results['locations']['errors'].append(
                        f"{child_name}: 找不到父场景「{parent_name or raw_parent}」，未写入 parent_id"
                    )
                    continue
                if parent_db_id == child_id:
                    results['locations']['errors'].append(f"{child_name}: 不能将自己设为父场景")
                    continue
                parent_obj = LocationModel.get_by_id(parent_db_id)
                if not parent_obj:
                    results['locations']['errors'].append(f"{child_name}: 父场景 id={parent_db_id} 不存在")
                    continue
                if parent_obj.parent_id is not None:
                    results['locations']['errors'].append(
                        f"{child_name}: 父场景「{parent_obj.name}」不是顶级场景，已跳过挂接"
                    )
                    continue
                try:
                    LocationModel.update(child_id, parent_id=parent_db_id)
                except Exception as e:
                    results['locations']['errors'].append(f"{child_name}: 挂接父级失败 {e}")
            
            # 5. 提交道具
            props = file_manager.list_props(str(user_id), str(world_id))
            for prop in props:
                try:
                    # 直接使用 list_props 返回的 json_data，避免用中文名查找拼音文件名导致找不到
                    prop_data = prop.get('json_data')
                    if prop_data and isinstance(prop_data, dict):
                        name = prop_data.get('name', prop['name'])
                        description = prop_data.get('description')
                        reference_image = prop_data.get('reference_image')
                        
                        # 使用 create_or_update 避免并发竞态导致的重复创建
                        prop_id = PropsModel.create_or_update(
                            world_id=world_id,
                            name=name,
                            user_id=user_id,
                            content=description,
                            reference_image=reference_image
                        )
                        # 确保 CDN mapping
                        try:
                            if reference_image:
                                from utils.media_mapping_util import ensure_entity_image_mapping
                                from model.media_file_mapping import MediaFileEntity
                                ensure_entity_image_mapping(
                                    user_id=user_id,
                                    image_url=reference_image,
                                    entity_type=MediaFileEntity.PROPS,
                                    entity_id=prop_id,
                                    label="image"
                                )
                        except Exception as e:
                            logger.warning(f"CDN mapping for prop {name} failed: {e}")
                        results['props']['success'] += 1
                        results['total'] += 1
                    else:
                        results['props']['skipped'] += 1
                except Exception as e:
                    results['props']['failed'] += 1
                    results['props']['errors'].append(f"{prop['name']}: {str(e)}")
            
            # 构建详细消息
            details = []
            skipped_details = []
            
            if results['characters']['success'] > 0:
                details.append(f"角色卡 {results['characters']['success']} 个")
            if results['scripts']['success'] > 0:
                details.append(f"剧本 {results['scripts']['success']} 个")
            if results['locations']['success'] > 0:
                details.append(f"场景 {results['locations']['success']} 个")
            if results['props']['success'] > 0:
                details.append(f"道具 {results['props']['success']} 个")
            
            total_skipped = (results['characters']['skipped'] + results['scripts']['skipped'] + 
                           results['locations']['skipped'] + results['props']['skipped'])
            
            if results['characters']['skipped'] > 0:
                skipped_details.append(f"角色卡 {results['characters']['skipped']} 个")
            if results['scripts']['skipped'] > 0:
                skipped_details.append(f"剧本 {results['scripts']['skipped']} 个")
            if results['locations']['skipped'] > 0:
                skipped_details.append(f"场景 {results['locations']['skipped']} 个")
            if results['props']['skipped'] > 0:
                skipped_details.append(f"道具 {results['props']['skipped']} 个")
            
            message_parts = []
            if details:
                message_parts.append(f"成功提交 {', '.join(details)}")
            if skipped_details:
                message_parts.append(f"跳过未改动 {', '.join(skipped_details)}")
            
            final_message = '；'.join(message_parts) if message_parts else "没有需要提交的内容"

            # 场景入库完成后，后台同步生成 3D 空间（不阻塞提交响应，失败仅记
            # 日志；场景编辑器仍可手动生成/覆盖）
            if spatial_auto_gen_ids:
                # 3D 世界自动生成是商业能力：无 Provider（社区版/旧商业包）
                # 时跳过排程（计划任务 5：商业自动操作按能力位触发）。
                from services.storyboard_spatial.provider import get_spatial_provider
                if get_spatial_provider() is not None:
                    auto_gen_token = request.headers.get("authorization")
                    for loc_id in spatial_auto_gen_ids:
                        schedule_auto_generate_world(
                            loc_id,
                            auth_token=auto_gen_token,
                            resolve_world_default=get_default_llm_model,
                        )
                        # 场景顶视图预生成（2026-12-07）：剧本入库带默认照片的场景
                        # 同步补一张顶视图，fire-and-forget 不阻塞提交响应。
                        schedule_auto_generate_photo_top_view(
                            loc_id, auth_token=auto_gen_token
                        )
                        # 场景宽幅环境图预生成：同为 fire-and-forget，失败不影响入库。
                        schedule_auto_generate_scene_wide(
                            loc_id, auth_token=auto_gen_token
                        )
                else:
                    logger.info("spatial auto-generate skipped: 商业 Provider 未注册 (%d 个场景)", len(spatial_auto_gen_ids))

            return JSONResponse({
                'success': True,
                'total': results['total'],
                'skipped': total_skipped,
                'details': results,
                'message': final_message
            })
            
        except Exception as e:
            raise e
            
    except Exception as e:
        logger.error(f'提交数据库失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e),
            'message': f'提交到数据库失败: {str(e)}'
        }, status_code=500)

# ==================== 剧本管理 API ====================
# 注意: 角色管理接口 /characters 已在 server.py 中实现，此处不再重复
# 注意: 剧本管理接口 /scripts 已在 server.py 中实现，此处不再重复
# 注意: 场景管理接口 /locations 已在 server.py 中实现，此处不再重复
# 注意: 道具管理接口 /props 已在 server.py 中实现，此处不再重复
# 注意: 世界管理接口 /worlds 已在 server.py 中实现，此处不再重复

@router.post('/script-writer/characters/reference-audio')
@require_permission("character:edit")
async def generate_character_reference_audio(
    request: Request,
    audio_request: CharacterReferenceAudioRequest,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id")
):
    """
    提交角色参考音频生成任务（异步非阻塞）

    提交后立即返回任务 ID，前端通过 GET /script-writer/characters/reference-audio-status/{task_id} 轮询结果
    """
    try:
        auth_user_id = get_auth_user_id(request)
        if auth_user_id is None:
            return JSONResponse({'success': False, 'error': '未获取到登录身份，请重新登录'}, status_code=401)
        claimed_error = check_claimed_user_id(user_id, auth_user_id)
        if claimed_error:
            return claimed_error
        character = None
        if audio_request.character_id:
            character = await asyncio.to_thread(CharacterModel.get_by_id, audio_request.character_id)
        elif audio_request.character_name:
            character = await asyncio.to_thread(CharacterModel.get_by_name, audio_request.world_id, audio_request.character_name)
        # 仅在 DB 行属主为当前登录用户且属于请求世界时采用该行；属主为他人时
        # （剧本拆分自动入库以任务发起人为属主，admin 代跑场景下不是世界主人）
        # 忽略该行、改用请求方提交的数据生成——与查无此行同路径，不泄露他人数据
        if character and (
            str(character.user_id) != str(auth_user_id)
            or (audio_request.world_id is not None and character.world_id != audio_request.world_id)
        ):
            character = None
        character_data = character.to_dict() if character else (audio_request.character_data or {})
        if not character_data:
            return JSONResponse({'success': False, 'error': '缺少角色数据'}, status_code=400)
        if audio_request.character_name and not character_data.get('name'):
            character_data['name'] = audio_request.character_name

        # 构建参数：音色分析只跑一次 LLM，voice_description 同时充当
        # TTS 风格提示词与角色声学音色指纹（随响应返回给前端落 voice_desc）
        voice_analysis = await analyze_character_voice(
            character_data,
            model=audio_request.model,
            vendor_id=audio_request.vendor_id,
            model_id=audio_request.model_id,
            auth_token=_request_auth_token(request, auth_token),
        )
        style_prompt = (audio_request.style_prompt or '').strip() or str(
            voice_analysis.get('voice_description') or ''
        ).strip() or ReferenceAudioConstants.DEFAULT_STYLE_PROMPT
        text = (audio_request.text or '').strip() or str(
            voice_analysis.get('sample_text') or ''
        ).strip() or f"大家好，我是{character_data.get('name', '角色')}。"
        # voice_desc 是给 H3 视频提示词的纯声学指纹（30~60字）；旧模型输出缺该字段时回退 voice_description
        voice_desc = str(voice_analysis.get('voice_desc') or voice_analysis.get('voice_description') or '').strip()

        # 写入异步任务表，由 scheduler 后台统一处理提交
        # 生成通道（RunningHub / 自托管 VoxCPM2）由 tts.reference_audio_provider 灰度开关决定
        from model import AsyncTasksModel

        task_id = AsyncTasksModel.create_and_schedule(
            implementation=get_reference_audio_implementation(),
            user_id=int(auth_user_id),
            params={'style_prompt': style_prompt, 'text': text}
        )

        return JSONResponse({
            'success': True,
            'task_id': task_id,
            'voice_desc': voice_desc,
            'message': '音频生成任务已提交，请通过 task_id 查询状态'
        })
    except Exception as e:
        logger.error(f'生成角色参考音频失败: {str(e)}', exc_info=True)
        return JSONResponse({'success': False, 'error': str(e)}, status_code=500)


@router.get('/script-writer/characters/reference-audio-status/{task_id}')
@require_permission("character:view")
async def get_reference_audio_status(request: Request, task_id: int):
    """查询角色参考音频生成任务状态"""
    try:
        from model import AsyncTasksModel, AsyncTaskStatus
        task = AsyncTasksModel.get_by_id(task_id)
        if not task:
            return JSONResponse({'success': False, 'error': '任务不存在'}, status_code=404)

        if task.status == AsyncTaskStatus.COMPLETED:
            return JSONResponse({
                'success': True,
                'status': 'SUCCESS',
                'task_id': task_id,
                'result_url': task.result_url,
                'character_id': task.get_params_dict().get('character_id')
            })
        elif task.status == AsyncTaskStatus.FAILED:
            return JSONResponse({
                'success': True,
                'status': 'FAILED',
                'task_id': task_id,
                'error': task.error_message or '音频生成失败'
            })
        elif task.status == AsyncTaskStatus.TIMEOUT:
            return JSONResponse({
                'success': True,
                'status': 'TIMEOUT',
                'task_id': task_id,
                'error': '任务超时'
            })
        else:
            return JSONResponse({
                'success': True,
                'status': 'RUNNING',
                'task_id': task_id
            })
    except Exception as e:
        logger.error(f'查询音频任务状态失败: {str(e)}')
        return JSONResponse({'success': False, 'error': str(e)}, status_code=500)

@router.post('/script-writer/characters/voice-desc')
@require_permission("character:edit")
async def generate_character_voice_desc(
    request: Request,
    voice_request: CharacterVoiceDescRequest,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id")
):
    """按角色人设自动生成声学音色描述（voice_desc，角色声学音色指纹）。

    与「生成参考音频」共用同一套 LLM 音色分析；此接口供角色编辑页的
    「自动生成」按钮单独重生成指纹（存量角色补生成、用户改完人设后刷新）。
    只返回文本，不落库——前端填进音色描述输入框，随角色卡保存链路持久化。
    """
    try:
        auth_user_id = get_auth_user_id(request)
        if auth_user_id is None:
            return JSONResponse({'success': False, 'error': '未获取到登录身份，请重新登录'}, status_code=401)
        claimed_error = check_claimed_user_id(user_id, auth_user_id)
        if claimed_error:
            return claimed_error
        character = None
        if voice_request.character_id:
            character = await asyncio.to_thread(CharacterModel.get_by_id, voice_request.character_id)
        elif voice_request.character_name:
            character = await asyncio.to_thread(
                CharacterModel.get_by_name, voice_request.world_id, voice_request.character_name
            )
        # 仅在 DB 行属主为当前登录用户且属于请求世界时采用该行；属主为他人时
        # （剧本拆分自动入库以任务发起人为属主，admin 代跑场景下不是世界主人）
        # 忽略该行、改用请求方提交的数据生成——与查无此行同路径，不泄露他人数据
        if character and (
            str(character.user_id) != str(auth_user_id)
            or (voice_request.world_id is not None and character.world_id != voice_request.world_id)
        ):
            character = None
        character_data = character.to_dict() if character else (voice_request.character_data or {})
        if not character_data:
            return JSONResponse({'success': False, 'error': '缺少角色数据'}, status_code=400)
        if voice_request.character_name and not character_data.get('name'):
            character_data['name'] = voice_request.character_name

        voice_analysis = await analyze_character_voice(
            character_data,
            model=voice_request.model,
            vendor_id=voice_request.vendor_id,
            model_id=voice_request.model_id,
            auth_token=_request_auth_token(request, auth_token),
        )
        if voice_analysis.get('analysis_failed'):
            return JSONResponse({'success': False, 'error': '音色描述生成失败，请重试'}, status_code=502)
        # voice_desc 是给 H3 视频提示词的纯声学指纹（30~60字）；旧模型输出缺该字段时回退 voice_description
        voice_desc = str(voice_analysis.get('voice_desc') or voice_analysis.get('voice_description') or '').strip()
        if not voice_desc:
            return JSONResponse({'success': False, 'error': '音色描述生成失败，请重试'}, status_code=502)
        return JSONResponse({
            'success': True,
            'voice_desc': voice_desc,
            'voice_type': str(voice_analysis.get('voice_type') or ''),
        })
    except Exception as e:
        logger.error(f'生成角色音色描述失败: {str(e)}', exc_info=True)
        return JSONResponse({'success': False, 'error': str(e)}, status_code=500)

@router.get('/world-files')
@require_permission("world:view_files")
async def get_world_files(
    request: Request,
    user_id: str = QueryParam(...),
    world_id: str = QueryParam(...),
    auth_token: Optional[str] = QueryParam(None)
):
    """获取世界文件列表"""
    try:
        world_dir = file_manager._get_user_world_path(user_id, world_id)
        world_file_path = os.path.join(world_dir, 'worlds', f'world_{world_id}.json')
        
        worlds = []
        if os.path.exists(world_file_path):
            worlds.append({
                'name': f'world_{world_id}.json',
                'path': world_file_path,
                'exists': True
            })
        
        return JSONResponse({
            'success': True,
            'worlds': worlds
        })
    except Exception as e:
        logger.error(f'获取世界文件列表失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

@router.get('/world-files/{filename}')
@require_permission("world:view_files")
async def get_world_file(
    request: Request,
    filename: str,
    user_id: str = QueryParam(...),
    world_id: str = QueryParam(...),
    auth_token: Optional[str] = QueryParam(None),
    raw_json: bool = QueryParam(False)
):
    """获取世界文件内容"""
    try:
        world_dir = file_manager._get_user_world_path(user_id, world_id)
        world_file_path = os.path.join(world_dir, 'worlds', f'world_{world_id}.json')
        
        if not os.path.exists(world_file_path):
            # 如果文件不存在，从数据库获取世界信息并创建文件
            world = WorldModel.get_by_id(int(world_id))
            if world and world.user_id == int(user_id):
                # 创建世界文件目录
                os.makedirs(os.path.dirname(world_file_path), exist_ok=True)
                
                # 创建世界文件
                world_data = world.to_dict() if hasattr(world, 'to_dict') else {
                    'id': world.id,
                    'name': world.name,
                    'description': world.description,
                    'user_id': world.user_id
                }
                with open(world_file_path, 'w', encoding='utf-8') as f:
                    json.dump(world_data, f, ensure_ascii=False, indent=2)
            else:
                return JSONResponse({
                    'success': False,
                    'error': '世界不存在或无权限访问'
                }, status_code=404)
        
        # 读取文件内容
        with open(world_file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        json_data = json.loads(content)
        json_data['story_type'] = StoryType.normalize(json_data.get('story_type'))
        content = json.dumps(json_data, ensure_ascii=False, indent=2)
        
        if raw_json:
            # 返回JSON数据用于编辑
            return JSONResponse({
                'success': True,
                'world': {
                    'content': content,
                    'json_data': json_data
                }
            })
        else:
            # 返回原始内容用于查看
            return JSONResponse({
                'success': True,
                'content': content
            })
    except Exception as e:
        logger.error(f'获取世界文件失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

@router.post('/world-files/{filename}')
@require_permission("world:save_files")
async def save_world_file(
    request: Request,
    filename: str,
    user_id: str = QueryParam(...),
    world_id: str = QueryParam(...),
    auth_token: Optional[str] = QueryParam(None)
):
    """保存世界文件"""
    try:
        # 属主断言：staging 树必须写本人目录（与 sync-files/submit-to-database 同规则）
        auth_user_id = get_auth_user_id(request)
        claimed_error = check_claimed_user_id(user_id, auth_user_id)
        if claimed_error:
            return claimed_error
        owner_error = await _ensure_world_owner(world_id, auth_user_id)
        if owner_error:
            return owner_error

        data = await request.json()
        content = data.get('content')
        
        if not content:
            return JSONResponse({
                'success': False,
                'error': '缺少必需参数: content'
            }, status_code=400)
        
        world_dir = file_manager._get_user_world_path(user_id, world_id)
        world_file_path = os.path.join(world_dir, 'worlds', f'world_{world_id}.json')
        
        # 验证JSON格式
        try:
            world_data = json.loads(content)
            world_data['story_type'] = StoryType.normalize(world_data.get('story_type'))
            content = json.dumps(world_data, ensure_ascii=False, indent=2)
        except json.JSONDecodeError as e:
            return JSONResponse({
                'success': False,
                'error': f'JSON格式错误: {str(e)}'
            }, status_code=400)
        
        # 创建目录
        os.makedirs(os.path.dirname(world_file_path), exist_ok=True)
        
        # 保存文件
        with open(world_file_path, 'w', encoding='utf-8') as f:
            f.write(content)
        
        return JSONResponse({
            'success': True,
            'message': '世界文件保存成功'
        })
    except EntityNameValidationError as e:
        return JSONResponse({'success': False, 'error': str(e)}, status_code=400)
    except Exception as e:
        logger.error(f'保存世界文件失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

# ==================== 画风识别 API ====================

@router.get('/style-models')
@require_permission("world:view_files")
async def list_style_models(
    request: Request,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
    header_user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """获取可用于画风识别的 vl 模型列表。

    复用 ``llm_client_factory.get_available_models``：它已过滤掉未配置密钥的 vendor，
    且仅返回 enabled + supports_tools 的模型；此处再按 ``supports_vl==True`` 过滤，
    天然满足「必须填了密钥的实施方」要求（与上方 LLM 模型选择器同源过滤）。

    排序：优先 ``volcengine / doubao-seed-2-0-lite``，再其余 volcengine，再其他供应商。
    """
    resolved_user_id, auth_error = await resolve_authorization_user_id(auth_token)
    if auth_error:
        return auth_error
    if header_user_id is not None and header_user_id != resolved_user_id:
        return JSONResponse(
            status_code=403,
            content={'success': False, 'error': 'X-User-Id 与登录用户不一致'},
        )

    pref_world_id = request.query_params.get('world_id') or ''
    if pref_world_id:
        try:
            world_id = int(pref_world_id)
            await asyncio.wait_for(
                asyncio.to_thread(ensure_world_access, world_id, resolved_user_id, Action.VIEW),
                timeout=USER_MODULE_DB_OPERATION_TIMEOUT_SECONDS,
            )
        except (TypeError, ValueError):
            return JSONResponse(
                status_code=400,
                content={'success': False, 'error': 'world_id 格式错误'},
            )
        except HTTPException as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={'success': False, 'error': exc.detail},
            )
        except asyncio.TimeoutError:
            return JSONResponse(
                status_code=503,
                content={'success': False, 'error': '世界权限校验超时'},
            )

    try:

        result = await asyncio.wait_for(
            get_available_models(),
            timeout=USER_MODULE_DB_OPERATION_TIMEOUT_SECONDS,
        )
        pref_vendor = (IMAGE_STYLE_PREFERRED_VENDOR or 'volcengine').lower()
        pref_model = (IMAGE_STYLE_PREFERRED_MODEL or 'doubao-seed-2-0-lite').lower()

        vl_models = []
        for m in result.get('models', []):
            if not m.get('supports_vl'):
                continue
            name = m.get('name') or ''
            vendor_name = m.get('vendor_name') or ''
            is_preferred = (
                vendor_name.lower() == pref_vendor
                and pref_model in name.lower()
            )
            vl_models.append({
                'model_id': m.get('model_id'),
                'vendor_id': m.get('vendor_id'),
                'name': name,
                'vendor_name': vendor_name,
                'recommended': is_preferred,
                'input_token_threshold': m.get('input_token_threshold'),
            })

        def _sort_key(item: dict):
            vendor = (item.get('vendor_name') or '').lower()
            name = (item.get('name') or '').lower()
            is_pref = 0 if item.get('recommended') else 1
            is_volc = 0 if vendor == pref_vendor else 1
            return (is_pref, is_volc, vendor, name)

        vl_models.sort(key=_sort_key)

        vl_models = annotate_llm_models(vl_models, ModelScene.LLM_STYLE_RECOGNIZE)
        catalog = build_tracks_payload(ModelScene.LLM_STYLE_RECOGNIZE, vl_models, kind="llm")

        # 用户已保存的 VL 模型偏好（画风识别处切换即保存；资产检查专家共用），
        # 前端选中优先级：saved_preference > VL_MODEL_PREFERRED_DEFAULT > 推荐⭐ > 第一个
        saved_preference = None
        if pref_world_id:
            try:
                saved_preference = await asyncio.wait_for(
                    asyncio.to_thread(
                        get_vl_model_preference,
                        str(resolved_user_id),
                        str(pref_world_id),
                    ),
                    timeout=USER_MODULE_DB_OPERATION_TIMEOUT_SECONDS,
                )
            except asyncio.TimeoutError:
                logger.warning('读取 VL 模型偏好超时（非致命）')
            except Exception as exc:
                logger.warning(f'读取 VL 模型偏好失败（非致命）: {exc}')

        return JSONResponse({
            'success': True,
            'models': vl_models,
            'llm_timeout': IMAGE_STYLE_LLM_TIMEOUT,
            'preferred_vendor': IMAGE_STYLE_PREFERRED_VENDOR,
            'preferred_model': IMAGE_STYLE_PREFERRED_MODEL,
            'vl_model_default': VL_MODEL_PREFERRED_DEFAULT,
            'saved_preference': saved_preference,
            'catalog': catalog,
        })
    except Exception as e:
        logger.error(f'获取画风识别模型列表失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)


@router.post('/style-models/preference')
@require_permission("world:save_files")
async def set_style_model_preference(
    request: Request,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
    header_user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """保存用户 VL 模型偏好（画风识别「识别模型」下拉切换时调用）。

    偏好与资产检查专家（asset-readiness-checker）等看图场景共用，
    body: {user_id, world_id, model, model_id?, vendor_id?}
    """
    resolved_user_id, auth_error = await resolve_authorization_user_id(auth_token)
    if auth_error:
        return auth_error
    if header_user_id is not None and header_user_id != resolved_user_id:
        return JSONResponse(
            status_code=403,
            content={'success': False, 'error': 'X-User-Id 与登录用户不一致'},
        )

    try:
        data = await request.json()
        claimed_user_id = str(data.get('user_id', '')).strip()
        if claimed_user_id and claimed_user_id != str(resolved_user_id):
            return JSONResponse(
                status_code=403,
                content={'success': False, 'error': 'user_id 与登录用户不一致'},
            )
        world_id_raw = data.get('world_id')
        model = data.get('model')
        if world_id_raw in (None, '') or not model:
            return JSONResponse({
                'success': False,
                'error': '缺少必填参数 world_id / model',
            }, status_code=400)
        try:
            world_id = int(world_id_raw)
        except (TypeError, ValueError):
            return JSONResponse(
                {'success': False, 'error': 'world_id 格式错误'},
                status_code=400,
            )

        await asyncio.wait_for(
            asyncio.to_thread(ensure_world_access, world_id, resolved_user_id, Action.EDIT),
            timeout=USER_MODULE_DB_OPERATION_TIMEOUT_SECONDS,
        )

        ok = await asyncio.wait_for(
            asyncio.to_thread(
                set_vl_model_preference,
                str(resolved_user_id),
                str(world_id),
                model,
                model_id=data.get('model_id'),
                vendor_id=data.get('vendor_id'),
            ),
            timeout=USER_MODULE_DB_OPERATION_TIMEOUT_SECONDS,
        )
        if not ok:
            return JSONResponse({'success': False, 'error': 'model 不能为空'}, status_code=400)
        logger.info(
            f'已保存 VL 模型偏好: user_id={resolved_user_id}, '
            f'world_id={world_id}, model={model}'
        )
        return JSONResponse({'success': True, 'model': model})
    except HTTPException as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={'success': False, 'error': exc.detail},
        )
    except asyncio.TimeoutError:
        return JSONResponse(
            status_code=503,
            content={'success': False, 'error': '保存模型偏好超时'},
        )
    except Exception as e:
        logger.error(f'保存 VL 模型偏好失败: {str(e)}')
        return JSONResponse({'success': False, 'error': str(e)}, status_code=500)


class RecognizeStyleRequest(BaseModel):
    user_id: str
    world_id: str
    auth_token: str = ""
    image_url: str            # /api/upload-image 返回的 url
    model: str                # 如 doubao-seed-2-0-pro
    model_id: Optional[int] = None
    vendor_id: Optional[int] = None


# 提取 LLM 返回中的 JSON 对象（容错：```json 代码块 / 首个 {...}）
_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)
_FIRST_OBJ_RE = re.compile(r"\{.*\}", re.DOTALL)


def _extract_style_json(content: str) -> Optional[dict]:
    """从 LLM 文本回复中容错提取 visual_style JSON。

    模型若仍回了 composition_preference，一律丢弃，识别链路只修画风。
    """
    if not content:
        return None
    candidates = []
    m = _JSON_BLOCK_RE.search(content)
    if m:
        candidates.append(m.group(1))
    m = _FIRST_OBJ_RE.search(content)
    if m:
        candidates.append(m.group(0))
    candidates.append(content.strip())

    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict) and 'visual_style' in obj:
                visual_style = str(obj.get('visual_style', '')).strip()
                if visual_style:
                    return {'visual_style': visual_style}
        except Exception:
            continue
    return None


@router.post('/recognize-style')
@require_permission("world:view_files")
async def recognize_style(request: Request, body: RecognizeStyleRequest):
    """调用 vl 模型识别图片画风，仅返回画面风格（供前端确认后再写入）。"""
    from config.constant import IMAGE_STYLE_LLM_TIMEOUT, IMAGE_STYLE_COMPRESS_TIMEOUT

    if not body.image_url:
        return JSONResponse({'success': False, 'error': '缺少图片 url'}, status_code=400)
    if not body.model:
        return JSONResponse({'success': False, 'error': '未选择识别模型'}, status_code=400)

    try:
        # 1) 图片获取：URL → 压缩 base64（仅允许本站 upload 目录，allow_remote=False；
        #     压缩/超时/路径校验由 services/vl_gateway.py 共享网关处理）
        ok, data_url, err = await _vl_image_url_to_base64(
            body.image_url.strip(),
            compress_timeout=IMAGE_STYLE_COMPRESS_TIMEOUT,
            allow_remote=False,
        )
        if not ok or not data_url:
            error_text = str(err or '图片处理失败')
            status_code = 504 if '超时' in error_text else (404 if '不存在' in error_text else 400)
            return JSONResponse({'success': False, 'error': error_text}, status_code=status_code)

        # 2) 构造多模态消息，调用 vl 模型（共享网关：request_timeout 兼容探测 + 超时保护）
        # visual_style 规范与 asset-readiness-checker 画风审核条款一致，
        # 字段语义对齐 plot-analyzer：只回答「是什么风格」，不产出构图/色彩。
        system_prompt = (
            "你是一位资深的动画/影视美术指导，负责为项目设定可直接用于生图/生视频的画风。"
            "visual_style 会作为 suffix 拼接到生图/生视频模型的 prompt 后面，"
            "只保留对模型有用的风格关键词。"
            "请只返回一个 JSON 对象，不要包含任何其它文字、解释或 Markdown。"
            "\n\n"
            "字段规则（极其重要）：\n"
            "1) 只输出 visual_style（画面风格），不要输出 composition_preference、"
            "color_language 或其它字段。\n"
            "2) visual_style 只回答「是什么风格？」——先判定画风大类，再写具体风格关键词。\n"
            "   画风大类二选一：\n"
            "   - 写实风格类：真实照片感、电影级写实、纪实摄影；关键词含写实/真实/照片/摄影/电影感。\n"
            "   - 动漫/漫画风格类：日系动漫、美式漫画、卡通；关键词含动漫/二次元/漫画/卡通。\n"
            "   两种大类有本质区别，不可混淆：写实绝不能含「动漫/漫画/二次元」；"
            "动漫绝不能含「写实/照片/摄影」。\n"
            "3) 必须精简：建议 8~20 字，最多不超过 50 字，只写风格关键词。"
            "正确示例：「现代都市写实风格」「电影级写实风格」「日系新海诚动漫风格」"
            "「美漫:漫威风」「迪士尼风格」「皮克斯风」。\n"
            "4) 禁止混入：色调/饱和度/光泽、镜头角度/构图/景别、剧情内容、角色身份、场景叙事、"
            "「生活化」「带货」「居家」等内容描述。\n"
            "5) 禁止误导生图的词：多宫格、分镜图、多格、grid、collage、montage、拼图、拼贴、"
            "四格、九格、四宫格、九宫格、分镜、故事板、对比图、时间线、序列帧、"
            "「生成多张」「每张」「各一张」。\n"
            "6) 禁止笼统：不要写「好看的」「合适的」等无法指导生图的词。\n"
            "7) 不要输出 color_language；色彩信息不要塞进 visual_style。"
        )
        user_text = (
            "请分析这张参考图的画风，仅返回如下 JSON（中文，精简）：\n"
            '{"visual_style":"画风大类+具体风格关键词，如：现代都市写实风格 / 日系新海诚动漫风格"}\n'
            "记住：只写 visual_style，不要写构图倾向、色彩、镜头、剧情内容。"
        )

        ok, content, err = await _vl_call(
            system_prompt,
            user_text,
            data_url,
            model=body.model,
            llm_timeout=IMAGE_STYLE_LLM_TIMEOUT,
            vendor_id=body.vendor_id,
            model_id=body.model_id,
            # cookie 会话（阶段 3c）下前端 body 传不到 token 本体，为空时从
            # Authorization 头取（cookie 翻译中间件已注入），保证用量计费上报不缺失
            auth_token=normalize_authorization_token(body.auth_token)
            or normalize_authorization_token(request.headers.get("authorization")),
            temperature=0.4,
            max_tokens=400,
        )
        if not ok:
            error_text = str(err or '模型识别失败')
            status_code = 504 if '超时' in error_text else 500
            return JSONResponse({'success': False, 'error': error_text}, status_code=status_code)

        parsed = _extract_style_json(content)
        if not parsed or not parsed.get('visual_style'):
            return JSONResponse({
                'success': False,
                'error': '无法从模型回复中解析画风结果，请重试或更换模型',
                'raw': content,
            }, status_code=422)

        return JSONResponse({
            'success': True,
            'visual_style': parsed['visual_style'],
            'model': body.model,
            'vendor_id': body.vendor_id,
        })
    except Exception as e:
        logger.error(f'画风识别失败: {str(e)}', exc_info=True)
        return JSONResponse({'success': False, 'error': str(e)}, status_code=500)


class ApplyWorldStyleRequest(BaseModel):
    user_id: str
    world_id: str
    auth_token: str = ""
    visual_style: str
    image_url: str
    model: str
    vendor_id: Optional[int] = None


@router.post('/world-style')
@require_permission("world:save_files")
async def apply_world_style(request: Request, body: ApplyWorldStyleRequest):
    """将（用户确认后的）画风识别结果写入 world.json，并在 style_history 追加一条记录。

    仅更新 visual_style。构图倾向 2026-12-08 起已下线，不再写入。
    """
    try:
        # 属主断言：staging 树必须写本人目录（与 sync-files/submit-to-database 同规则）
        auth_user_id = get_auth_user_id(request)
        claimed_error = check_claimed_user_id(body.user_id, auth_user_id)
        if claimed_error:
            return claimed_error
        owner_error = await _ensure_world_owner(body.world_id, auth_user_id)
        if owner_error:
            return owner_error

        visual_style = (body.visual_style or '').strip()
        if not visual_style:
            return JSONResponse({'success': False, 'error': '画面风格不能为空'}, status_code=400)

        world_data = file_manager.get_world_json(str(body.user_id), str(body.world_id)) or {}
        world_data['visual_style'] = visual_style

        history = world_data.setdefault('style_history', [])
        history.append({
            'time': datetime.now().isoformat(timespec='seconds'),
            'model': body.model,
            'vendor_id': body.vendor_id,
            'image_url': body.image_url,
            'visual_style': visual_style,
        })

        ok = file_manager.save_world(world_data, str(body.user_id), str(body.world_id))
        if not ok:
            return JSONResponse({'success': False, 'error': '世界文件保存失败'}, status_code=500)

        return JSONResponse({
            'success': True,
            'message': '世界画风已更新（画面风格），本次识别已记录到 style_history',
        })
    except Exception as e:
        logger.error(f'应用画风到 world.json 失败: {str(e)}', exc_info=True)
        return JSONResponse({'success': False, 'error': str(e)}, status_code=500)


# ==================== 智能体任务 API ====================

@router.post('/session/{session_id}/task')
@require_permission("agent_task:create")
async def create_agent_task(request: Request, session_id: str, task_request: TaskCreateRequest):
    """创建智能体任务"""
    try:
        # 从数据库加载会话
        session = session_storage.load_session(
            session_id=session_id,
            task_manager=task_manager,
            file_manager=file_manager,
            tool_executor=tool_executor,
            agents_config=agents_config
        )

        if not session:
            return JSONResponse({
                'success': False,
                'error': '会话不存在'
            }, status_code=404)

        # 属主断言：非本人会话一律 404（防枚举）
        owner_error = ensure_owner(session.user_id, get_auth_user_id(request))
        if owner_error:
            return owner_error

        user_id = session.user_id
        world_id = session.world_id
        auth_token = resolve_request_auth_token(
            request, task_request.auth_token, getattr(session, "auth_token", "") or ""
        )
        if auth_token and getattr(session, "auth_token", None) != auth_token:
            session.auth_token = auth_token

        # 验证 auth_token
        is_valid, error_response = await verify_auth_token(user_id, auth_token)
        if not is_valid:
            return JSONResponse(error_response, status_code=_auth_error_status_code(error_response))
        
        # 检查 model_id - 优先使用请求中的 model_id（前端最新选择），其次使用会话中的
        model_id = task_request.model_id if task_request.model_id is not None else (session.model_id if hasattr(session, 'model_id') else None)
        if not model_id:
            return JSONResponse({
                'success': False,
                'error': '缺少 model_id 参数'
            }, status_code=400)

        try:
            model_id = int(model_id)
        except (TypeError, ValueError):
            return JSONResponse({
                'success': False,
                'error': 'model_id 必须为数字'
            }, status_code=400)

        # 根据 model_id 查询真实的 vendor_id（而不是使用 task_request 中的默认值 1）
        vendor_id = task_request.vendor_id
        if vendor_id == 1:  # 如果是默认值，优先用会话中保存的 vendor_id，再从数据库反查兜底
            session_vendor_id = getattr(session, 'vendor_id', None)
            if session_vendor_id:
                vendor_id = session_vendor_id
            else:
                try:
                    real_vendor_id = VendorModelModel.get_vendor_id_by_model_id(model_id)
                    if real_vendor_id:
                        vendor_id = real_vendor_id
                except Exception as e:
                    logger.warning(f"Failed to get vendor_id for model {model_id}: {e}")
        
        # 强制同步模型到 pm_agent：确保切换模型后实际使用正确的 LLM client
        # 前端传来的 model 是最新的用户选择，优先使用
        request_model = task_request.model
        if request_model and hasattr(session, 'pm_agent') and session.pm_agent:
            if session.pm_agent.model != request_model:
                logger.info(f'模型同步: pm_agent.model 从 "{session.pm_agent.model}" 切换为 "{request_model}"')
                session.pm_agent.model = request_model
                session.model = request_model
                session.model_id = model_id
        
        # 检查算力是否充足
        if auth_token:
            success, computing_power, error_msg = await check_computing_power(auth_token)
            if not success:
                # 检测 token 过期
                if error_msg and 'TOKEN_EXPIRED' in error_msg:
                    return JSONResponse({
                        'success': False,
                        'error': error_msg.replace('TOKEN_EXPIRED: ', ''),
                        'error_code': 'TOKEN_EXPIRED',
                        'token_expired': True
                    }, status_code=401)
                return JSONResponse({
                    'success': False,
                    'error': '算力检查失败',
                    'message': error_msg
                }, status_code=400)
            
            if computing_power < 1:
                return JSONResponse({
                    'success': False,
                    'error': '算力不足',
                    'message': '您的算力不足，请充值'
                }, status_code=400)
        
        # 验证消息不能为空
        if not task_request.message:
            return JSONResponse({
                'success': False,
                'error': '消息不能为空'
            }, status_code=400)

        # 对话级生图模型：请求显式 task_id > 会话草稿 chat_sessions.text_to_image_model_id
        # > 世界默认 media_pref/legacy。保证 script_writer 改模型后「下一条消息」写入新 task 快照。
        image_prefs = dict(task_request.image_preferences or {})
        if image_prefs.get('task_id') in (None, ''):
            session_image_model_id = getattr(session, 'text_to_image_model_id', None)
            if session_image_model_id in (None, ''):
                try:
                    from model.chat_sessions import ChatSessionsModel
                    session_entity = await asyncio.to_thread(
                        ChatSessionsModel.get_by_session_id, session_id
                    )
                    if session_entity is not None:
                        session_image_model_id = getattr(
                            session_entity, 'text_to_image_model_id', None
                        )
                except Exception as session_err:
                    logger.warning(
                        f'读取会话生图模型草稿失败 session_id={session_id}: {session_err}'
                    )
            if session_image_model_id not in (None, ''):
                try:
                    image_prefs['task_id'] = int(session_image_model_id)
                    task_request.image_preferences = image_prefs
                    logger.info(
                        f'[Agent任务] 使用会话草稿生图模型: session_id={session_id}, '
                        f'task_id={image_prefs["task_id"]}'
                    )
                except (TypeError, ValueError):
                    pass

        try:
            execution_context_json = await asyncio.to_thread(
                _build_marketing_task_execution_context_sync,
                str(user_id),
                str(world_id),
                task_request,
                getattr(session, 'session_type', 1) or 1,
            )
        except MediaGenerationPreferenceError as exc:
            return JSONResponse(
                {'success': False, 'error': exc.to_dict()},
                status_code=400,
            )
        
        # 如果有图片偏好，追加到用户消息中供 PM 和专家参考
        user_message = task_request.message
        # 营销智能体（session_type=2）才有视频生成能力；剧本智能体（session_type=1）
        # 不注入视频偏好/视频模型时长能力，也不回写视频偏好。
        is_marketing_session = (getattr(session, 'session_type', 1) or 1) == 2
        if task_request.image_preferences:
            prefs = task_request.image_preferences

            # 同步生图模型配置（优先 task_id，其次 model_name）到 legacy 偏好
            synced_tid = None
            explicit_tid = prefs.get('task_id')
            if explicit_tid not in (None, ''):
                try:
                    synced_tid = int(explicit_tid)
                except (TypeError, ValueError):
                    synced_tid = None
            if synced_tid is None:
                model_name = prefs.get('model_name')
                if model_name:
                    models_config = _get_text_to_image_models_from_config()
                    for tid, info in models_config.items():
                        if info.get('name') == model_name:
                            synced_tid = tid
                            break
            if synced_tid is not None:
                await asyncio.to_thread(
                    set_text_to_image_model_id, user_id, world_id, synced_tid
                )
                logger.info(
                    f'[Agent任务] 已同步生图模型: user_id={user_id}, world_id={world_id}, '
                    f'model={prefs.get("model_name")}, task_id={synced_tid}'
                )

            pref_parts = await asyncio.to_thread(
                sync_agent_image_preferences, user_id, world_id, prefs
            )
            if pref_parts:
                user_message += f"\n\n[用户图片偏好] {', '.join(pref_parts)}"

        # 视频相关注入与偏好回写只服务营销智能体（session_type=2）。剧本智能体
        # （session_type=1）不生成视频：告知 LLM「可用视频模型及最长时长」与其
        # 能力集矛盾（剧本 PM 的专家白名单里没有任何视频工具），且视频偏好与
        # 营销链路共用同一 (user_id, world_id)，回写会污染营销侧的模型选择。
        if is_marketing_session:
            # 如果有视频偏好，保存到内存并追加到用户消息中；旧客户端未传时回退到历史偏好。
            effective_video_preferences = task_request.video_preferences or await asyncio.to_thread(
                get_video_preferences, user_id, world_id
            )
            if effective_video_preferences:
                v_prefs = dict(effective_video_preferences)

                # 如果前端传递了 task_id（视频模型选择），同步到模型偏好
                v_task_id = v_prefs.get('task_id')
                v_config = None
                if v_task_id:
                    try:
                        v_task_id = int(v_task_id)
                        from config.unified_config import UnifiedConfigRegistry, TaskCategory
                        v_config = UnifiedConfigRegistry.get_by_id(v_task_id)
                        if v_config and v_config.enabled:
                            v_model_categories = [v_config.category]
                            if v_config.categories:
                                v_model_categories.extend(v_config.categories)
                            if TaskCategory.IMAGE_TO_VIDEO in v_model_categories:
                                await asyncio.to_thread(
                                    set_image_to_video_model_id, user_id, world_id, v_task_id
                                )
                            if TaskCategory.TEXT_TO_VIDEO in v_model_categories:
                                await asyncio.to_thread(
                                    set_text_to_video_model_id, user_id, world_id, v_task_id
                                )
                    except (TypeError, ValueError):
                        pass

                # 保存到内存供 MCP 视频工具函数读取
                await asyncio.to_thread(set_video_preferences, user_id, world_id, v_prefs)
                v_pref_parts = []
                if v_prefs.get('ratio'):
                    v_pref_parts.append(f"视频比例: {v_prefs['ratio']}")
                if v_prefs.get('duration'):
                    if str(v_prefs.get('duration')).lower() == 'auto':
                        # auto 语义（2026-12-04 变更）：不再恒取最长档，由 LLM 按提示词
                        # 内容灵活选档并显式传给工具；不传时企业版解析器才回退模型默认/最长
                        v_pref_parts.append(
                            "视频时长: auto（用户未指定固定时长：请根据提示词内容与叙事需要灵活选定时长——"
                            "单镜头/简单画面选短档（如 5 秒），多镜头/完整叙事才选长档，不要默认选最长；"
                            "调用视频生成工具时必须把你选定的秒数显式传入 duration_seconds 参数）"
                        )
                    else:
                        v_pref_parts.append(f"视频时长: {v_prefs['duration']}秒")
                if v_prefs.get('image_mode'):
                    if v_prefs['image_mode'] == ImageMode.AUTO:
                        # 智能适配：未指定具体模式，改为给 LLM 的意图判定指令，
                        # 让大模型按用户意图与素材自行选择 image_mode。
                        v_pref_parts.append(
                            "图片模式: 智能适配（用户未指定，请根据用户意图与素材判断："
                            "控制起止画面选 first_last_frame，多素材融合参考选 multi_reference；"
                            "素材形态超出所选模式硬约束时系统会自动纠正）"
                        )
                    else:
                        v_pref_parts.append(f"图片模式: {v_prefs['image_mode']}")
                if v_prefs.get('resolution'):
                    v_pref_parts.append(f"视频分辨率: {v_prefs['resolution']}")
                if v_prefs.get('count'):
                    v_pref_parts.append(f"视频生成数量: {v_prefs['count']}（系统会自动按此数量提交，无需在工具参数中传 count）")
                # 添加视频模型名称（优先从前端传入，其次从 task_id 解析）
                v_model_display = v_prefs.get('model_name')
                if not v_model_display and v_config:
                    v_model_display = v_config.name
                if v_model_display:
                    v_pref_parts.append(f"视频模型: {v_model_display}")
                if v_config:
                    from config.unified_config import VIDEO_CLONE_DRIVER_KEYS
                    if v_config.key in VIDEO_CLONE_DRIVER_KEYS:
                        v_pref_parts.append("视频克隆: 当前模型支持")
                    else:
                        v_pref_parts.append("视频克隆: 当前模型不支持")
                # 人脸处理开关（让智能体感知用户希望处理人脸，仅作背景信息；
                # 「黑框还原」句不再由智能体写入提示词，改由 seedance 系 driver 在执行时
                # 按素材实际遮盖状态动态追加/移除，见 task/visual_drivers/face_mask_prompt.py）
                if v_prefs.get('enable_face_mask'):
                    v_pref_parts.append("人脸处理: 已开启")
                if v_pref_parts:
                    user_message += f"\n\n[用户视频偏好] {', '.join(v_pref_parts)}"

            # 视频模型时长能力（按当前用户可用实现方动态过滤，60s TTL 缓存）——智能体
            # 决定 clip 时长与分段数的能力依据：单 clip 优先拉满所选模型最大时长，
            # 避免拆段导致前后语义割裂（引导规则见 article-to-video SOP §0/§2）。
            # 实现方可用性查库为同步调用，放 to_thread（非阻塞红线）。
            video_duration_caps = await asyncio.to_thread(
                get_video_duration_capabilities_line, user_id
            )
            if video_duration_caps:
                user_message += f"\n\n[视频模型时长能力] 可用视频模型及最长时长: {video_duration_caps}"

        # 素材输出语言指令块（显式选择 > 「自动」档按 UI locale 回落）
        material_language = resolve_material_output_language(
            task_request.output_language, task_request.language,
        )
        user_message = append_output_language_instruction(user_message, material_language)
        if material_language:
            logger.info(f'[Agent任务] 已注入素材输出语言: {material_language}')

        # 创建任务（返回 task_id 字符串）
        task_language = task_request.language or 'zh-CN'
        # 介入程度校验：非法值/未传一律回落标准档，避免把脏值注入 PM 上下文
        from config.constant import (
            VALID_INTERVENTION_LEVELS, INTERVENTION_LEVEL_DEFAULT, INTERVENTION_LEVEL_INSTRUCTIONS,
        )
        task_intervention_level = task_request.intervention_level
        if task_intervention_level not in VALID_INTERVENTION_LEVELS:
            if task_intervention_level:
                logger.warning(f'非法 intervention_level 已忽略: {task_intervention_level!r}')
            task_intervention_level = INTERVENTION_LEVEL_DEFAULT
        # 介入程度指令随 user 消息注入（detailed/concise 档；balanced 不注入）。
        # 必须在 API 层拼接：PM 内存历史与 chat_messages 持久化共用
        # task:{task_id}:user:initial 幂等键，若由 PM 侧再拼会被幂等去重丢弃
        intervention_instruction = INTERVENTION_LEVEL_INSTRUCTIONS.get(task_intervention_level, '')
        if intervention_instruction:
            user_message = intervention_instruction + user_message
        logger.info(f'创建任务: language={task_language} (from request: {task_request.language}), '
                    f'intervention_level={task_intervention_level}')
        task_id = await asyncio.to_thread(
            task_manager.create_task,
            session_id=session_id,
            user_message=user_message,
            user_id=user_id,
            world_id=world_id,
            auth_token=auth_token,
            vendor_id=vendor_id,
            model_id=model_id,
            enable_thinking=task_request.enable_thinking,
            thinking_effort=task_request.thinking_effort,
            intervention_level=task_intervention_level,
            image_urls=task_request.image_urls,
            video_urls=task_request.video_urls,
            audio_urls=task_request.audio_urls,
            thumbnail_urls=task_request.thumbnail_urls,
            language=task_language,
            execution_context_json=execution_context_json,
        )
        
        # 获取任务对象
        task = await asyncio.to_thread(task_manager.get_task, task_id)

        logger.info(f'任务已创建: {task_id}, user_id: {user_id}, model_id: {model_id}')

        # 将用户消息写入 chat_messages（使用 task 创建后的最终 user_message）。
        # 这里必须保留图片/视频/音频 URL 标签，否则历史接口从 chat_messages 恢复时
        # marketing_agent.html 无法还原媒体预览。URL 已由上传接口按 is_local/CDN 配置生成。
        try:
            from script_writer_core.conversation_recorder import ConversationRecorder
            recorder = ConversationRecorder()
            persisted_user_message = build_agent_user_message_with_media(
                user_message=user_message,
                image_urls=task_request.image_urls,
                video_urls=task_request.video_urls,
                audio_urls=task_request.audio_urls,
                thumbnail_urls=task_request.thumbnail_urls,
            )
            await asyncio.to_thread(
                recorder.append_message,
                session_id=session_id,
                role="user",
                content={"text": persisted_user_message},
                provider_payload={"role": "user", "content": persisted_user_message},
                message_type="normal",
                task_id=task_id,
                idempotency_key=f"task:{task_id}:user:initial",
                visibility="both",
                source="frontend",
                agent_scope="pm",
            )
            logger.info(f'User message written to chat_messages for task {task_id}')
        except Exception as e:
            logger.error(f'写入用户消息到 chat_messages 失败（非致命）: {e}')

        # 用户发消息即视为会话活动，顺延过期时间（覆盖任务失败不顺延的缺口）
        try:
            await asyncio.to_thread(
                _extend_session_expiry, session_id, getattr(session, 'session_type', 1)
            )
        except Exception as e:
            logger.error(f'顺延会话过期时间失败（非致命）: {e}')

        # 准备会话数据
        session_data = {
            'user_id': session.user_id,
            'world_id': session.world_id,
            'session_id': session_id
        }
        
        # 定义任务完成回调函数
        def on_task_complete(result):
            """任务完成后的回调函数"""
            try:
                logger.info(f"[Task] Task completed callback triggered for session {session_id}")
                # 任务完成后保存会话状态到数据库
                from config.constant import SessionHistoryConstants
                expire_hours = SessionHistoryConstants.SESSION_EXPIRE_HOURS_MARKETING if getattr(session, 'session_type', 1) == 2 else SessionHistoryConstants.SESSION_EXPIRE_HOURS_SCRIPT
                session_storage.save_session(session, expires_hours=expire_hours)
                logger.info(f"[Task] Session {session_id} saved after task completion")
            except Exception as e:
                logger.error(f"[Task] Failed to save session after task completion: {e}")

        # 启动任务（使用 PMAgent，后台线程执行）
        logger.info(f"[Task] Starting task execution for session {session_id}")
        task_manager.start_task(task, session.pm_agent, session_data, on_complete=on_task_complete)
        
        return JSONResponse({
            'success': True,
            'task_id': task_id,
            'session_id': session_id
        })
        
    except Exception as e:
        logger.error(f'创建任务失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

async def _sse_stall_guard_iter(source, task_id: str):
    """SSE 事件转发看门狗：逐条转发 source 的事件。

    客户端链路静默假死时（TCP 不报错、零窗口背压）服务端生成器会永久冻结在
    yield 上，协程与连接双双泄漏且无任何日志。健康连接有秒级心跳，单条事件的
    生产/发送远小于 SSE_STREAM_SEND_TIMEOUT_SECONDS；超过该时长仍取不到下一条
    即判定连接已死，主动关闭生成器终止响应，把假死变成可观测的一次性告警。
    """
    iterator = source.__aiter__()
    while True:
        try:
            item = await asyncio.wait_for(
                iterator.__anext__(), timeout=SSE_STREAM_SEND_TIMEOUT_SECONDS
            )
        except StopAsyncIteration:
            return
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            logger.warning(
                f"[SSE-STREAM] 事件发送被背压卡住超过 {SSE_STREAM_SEND_TIMEOUT_SECONDS}s，"
                f"判定连接假死，关闭流并回收协程（task={task_id}）"
            )
            try:
                await iterator.aclose()
            finally:
                return
        yield item


@router.get('/task/{task_id}/stream')
@require_permission("agent_task:stream")
async def stream_task_messages(request: Request, task_id: str):
    """SSE流式获取任务消息（统一使用数据库轮询，支持跨进程）"""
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
        try:
            logger.info(f"[SSE-STREAM] Starting SSE stream for task {task_id}")
            heartbeat_counter = 0
            message_count = 0
            last_message_id = parse_last_event_id(
                request.headers.get("last-event-id") or request.query_params.get("last_id")
            )  # 用于追踪已读取的消息

            # 立即发送连接确认消息
            yield format_sse_event({'type': 'connected', 'task_id': task_id})

            while True:
                messages_to_send = []

                # 统一从数据库轮询消息（避免 worker 切换导致消息丢失）
                try:
                    db_messages = await asyncio.to_thread(
                        AgentTaskMessagesModel.get_messages_after,
                        task_id, last_message_id, 50
                    )
                    for db_msg in db_messages:
                        messages_to_send.append(db_msg.to_dict())
                        last_message_id = max(last_message_id, db_msg.id)
                except Exception as e:
                    logger.error(f"[SSE-STREAM] Failed to poll messages from database: {e}")

                # 发送消息
                for msg in messages_to_send:
                    message_count += 1
                    msg_type = msg.get('type', 'unknown')
                    logger.info(f"[SSE-STREAM] Got message #{message_count}, type: {msg_type}")
                    if msg.get('content'):
                        logger.info(f"[SSE-STREAM] Message content preview: {str(msg.get('content'))[:100]}...")

                    yield format_sse_event(msg, event_id=msg.get('id'))

                    # 如果是完成或错误消息，结束流
                    if msg_type in ['done', 'error']:
                        logger.info(f"[SSE-STREAM] Stream ending, type: {msg_type}")
                        return

                    heartbeat_counter = 0

                # 没有消息时的处理
                if not messages_to_send:
                    heartbeat_counter += 1

                    # 每9秒发送心跳
                    if heartbeat_counter >= 3:
                        yield format_sse_event({'type': 'heartbeat', 'timestamp': datetime.now().isoformat()})
                        heartbeat_counter = 0

                    # 检查任务状态（从数据库）
                    try:
                        db_task = await asyncio.to_thread(AgentTasksModel.get_by_task_id, task_id)
                        if db_task and db_task.status in ['completed', 'failed', 'cancelled']:
                            logger.info(f"[SSE-STREAM] Task status changed to {db_task.status}, ending stream")
                            yield format_sse_event({'type': 'done', 'status': db_task.status})
                            return
                    except Exception as e:
                        logger.error(f"[SSE-STREAM] Failed to check task status: {e}")

                # 短暂等待后继续轮询（避免频繁查询数据库）
                await asyncio.sleep(0.3)

            logger.info(f"[SSE-STREAM] Stream completed, sent {message_count} messages")

        except Exception as e:
            logger.error(f"[SSE-STREAM] Stream error: {e}", exc_info=True)
            yield f"data: {json.dumps({'type': 'error', 'error': str(e)}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        _sse_stall_guard_iter(event_generator(), task_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }
    )

@router.get('/task/{task_id}/status')
@require_permission("agent_task:view")
async def get_task_status(request: Request, task_id: str):
    """获取任务状态"""
    try:
        # 属主断言：任务不存在或非本人任务一律 404（防枚举）
        from model.agent_tasks import AgentTasksModel
        task_entity = await asyncio.to_thread(AgentTasksModel.get_by_task_id, task_id)
        owner_error = ensure_owner(
            task_entity.user_id if task_entity else None, get_auth_user_id(request)
        )
        if owner_error:
            return owner_error

        task = task_manager.get_task(task_id)

        if not task:
            return JSONResponse({
                'success': False,
                'error': '任务不存在'
            }, status_code=404)
        
        return JSONResponse({
            'success': True,
            'task': task.to_dict()
        })
        
    except Exception as e:
        logger.error(f'获取任务状态失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

@router.post('/verification/{verification_id}')
@require_permission("agent_task:verify")
async def submit_verification(request: Request, verification_id: str, verify_request: VerificationSubmitRequest):
    """提交人工验证结果"""
    try:
        # 检查算力是否充足
        auth_token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if auth_token:
            success, computing_power, error_msg = await check_computing_power(auth_token)
            if not success:
                # 检测 token 过期
                if error_msg and 'TOKEN_EXPIRED' in error_msg:
                    return JSONResponse({
                        'success': False,
                        'error': error_msg.replace('TOKEN_EXPIRED: ', ''),
                        'error_code': 'TOKEN_EXPIRED',
                        'token_expired': True
                    }, status_code=401)
                return JSONResponse({
                    'success': False,
                    'error': '算力检查失败',
                    'message': error_msg
                }, status_code=400)

            if computing_power < 1:
                return JSONResponse({
                    'success': False,
                    'error': '算力不足',
                    'error_code': 'INSUFFICIENT_POWER',
                    'message': '您的算力不足，请充值后再试'
                }, status_code=400)

        result = {
            "action": "confirm" if verify_request.approved else "cancel",
            "user_input": verify_request.user_input,
            "image_urls": verify_request.image_urls,
            "video_urls": verify_request.video_urls,
            "audio_urls": verify_request.audio_urls,
            "thumbnail_urls": verify_request.thumbnail_urls,
        }
        success = task_manager.submit_verification(
            verification_id=verification_id,
            result=result
        )

        if not success:
            # 查询实际状态，返回更有意义的错误信息
            db_verification = task_manager.get_verification(verification_id)
            if db_verification and db_verification.status == 'cancelled':
                return JSONResponse({
                    'success': False,
                    'error': '验证已超时',
                    'status': 'cancelled'
                }, status_code=410)
            else:
                return JSONResponse({
                    'success': False,
                    'error': '验证请求不存在或已处理',
                    'status': db_verification.status if db_verification else 'not_found'
                }, status_code=404)

        # 将 verification 回答中的媒体合并到当前任务，确保等待中的 PM/专家能看到真实 URL
        db_verification = task_manager.get_verification(verification_id)

        # 提交验证回答即视为会话活动，顺延过期时间
        try:
            if db_verification:
                from model.agent_tasks import AgentTasksModel
                from model.chat_sessions import ChatSessionsModel
                _task_entity = await asyncio.to_thread(
                    AgentTasksModel.get_by_task_id, db_verification.task_id
                )
                if _task_entity and _task_entity.session_id:
                    _session_entity = await asyncio.to_thread(
                        ChatSessionsModel.get_by_session_id, _task_entity.session_id
                    )
                    if _session_entity:
                        await asyncio.to_thread(
                            _extend_session_expiry,
                            _task_entity.session_id,
                            getattr(_session_entity, 'session_type', 1) or 1
                        )
        except Exception as e:
            logger.error(f'顺延会话过期时间失败（非致命）: {e}')

        if db_verification and (verify_request.image_urls or verify_request.video_urls or verify_request.audio_urls):
            try:
                from model.agent_tasks import AgentTasksModel
                task_entity = await asyncio.to_thread(
                    AgentTasksModel.get_by_task_id, db_verification.task_id
                )
                if task_entity:
                    def _merge_urls(existing, incoming):
                        merged = list(existing or [])
                        for url in incoming or []:
                            if isinstance(url, str) and url and url not in merged:
                                merged.append(url)
                        return merged or None

                    merged_image_urls = _merge_urls(task_entity.image_urls, verify_request.image_urls)
                    merged_video_urls = _merge_urls(task_entity.video_urls, verify_request.video_urls)
                    merged_audio_urls = _merge_urls(task_entity.audio_urls, verify_request.audio_urls)
                    await asyncio.to_thread(
                        AgentTasksModel.update_media_urls,
                        db_verification.task_id,
                        merged_image_urls,
                        merged_video_urls,
                        merged_audio_urls,
                    )
                    task_manager.merge_task_media(
                        db_verification.task_id,
                        image_urls=verify_request.image_urls,
                        video_urls=verify_request.video_urls,
                        audio_urls=verify_request.audio_urls,
                        thumbnail_urls=verify_request.thumbnail_urls,
                    )
            except Exception as e:
                logger.error(f"Failed to merge verification media into task: {e}")

        # 将 verification_answer 写入 chat_messages
        if verify_request.user_input:
            try:
                from script_writer_core.conversation_recorder import ConversationRecorder
                recorder = ConversationRecorder()
                # 从 verification 获取 session_id（通过 task_id 关联 agent_tasks 表）
                session_id_for_msg = None
                if db_verification:
                    from model.agent_tasks import AgentTasksModel
                    task_entity = await asyncio.to_thread(
                        AgentTasksModel.get_by_task_id, db_verification.task_id
                    )
                    if task_entity:
                        session_id_for_msg = task_entity.session_id
                if session_id_for_msg:
                    persisted_verification_answer = build_agent_user_message_with_media(
                        user_message=verify_request.user_input,
                        image_urls=verify_request.image_urls,
                        video_urls=verify_request.video_urls,
                        audio_urls=verify_request.audio_urls,
                        thumbnail_urls=verify_request.thumbnail_urls,
                    )
                    await asyncio.to_thread(
                        recorder.append_message,
                        session_id=session_id_for_msg,
                        role="user",
                        content={"text": persisted_verification_answer},
                        message_type="verification_answer",
                        verification_id=verification_id,
                        idempotency_key=f"verification:{verification_id}:answer:{recorder._content_hash({'text': persisted_verification_answer})}",
                        visibility="both",
                        source="verification",
                        agent_scope="pm",
                    )
            except Exception as e:
                logger.error(f"Failed to persist verification_answer: {e}")

        return JSONResponse({
            'success': True,
            'message': '验证提交成功'
        })
        
    except Exception as e:
        logger.error(f'提交验证失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

# ==================== 文件操作 API ====================

class FileContentRequest(BaseModel):
    user_id: str
    world_id: str
    content: str


def _validate_entity_content(content: str, label: str = "内容"):
    """
    校验实体文件内容：若内容看起来是 JSON（以 { 或 [ 开头）但解析失败，返回错误。
    非 JSON 内容（纯文本/markdown 等）放行，交由下层 FileManager 原样写入。
    与 FileManager._safe_write_entity_json 的策略保持一致。
    """
    if not content or not content.strip():
        return False, f'{label}不能为空'
    stripped = content.strip()
    if stripped[:1] in ('{', '['):
        try:
            json.loads(stripped)
        except (json.JSONDecodeError, ValueError) as e:
            return False, f'{label}JSON格式错误: {e}'
    return True, None


# 角色卡管理接口

@router.get('/characters-files')
@require_permission("character:list")
async def list_characters(
    request: Request,
    user_id: str = QueryParam(...),
    world_id: str = QueryParam(...)
):
    """列出所有角色卡"""
    try:
        characters = file_manager.list_characters(user_id, world_id)
        
        return JSONResponse({
            'success': True,
            'characters': characters,
            'total': len(characters)
        })
    except Exception as e:
        logger.error(f'列出角色卡失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

@router.get('/characters-files/{character_name}')
@require_permission("character:view")
async def get_character(
    request: Request,
    character_name: str,
    user_id: str = QueryParam(...),
    world_id: str = QueryParam(...),
    raw_json: bool = QueryParam(False)
):
    """获取指定角色卡"""
    try:
        if raw_json:
            json_data = file_manager.get_character_json(character_name, user_id, world_id)
            if json_data is None:
                return JSONResponse({
                    'success': False,
                    'error': f'角色卡不存在: {character_name}'
                }, status_code=404)
            
            return JSONResponse({
                'success': True,
                'character': {
                    'name': character_name,
                    'content': json.dumps(json_data, ensure_ascii=False, indent=2),
                    'json_data': json_data
                }
            })
        else:
            content = file_manager.get_character(character_name, user_id, world_id)
            
            if content is None:
                return JSONResponse({
                    'success': False,
                    'error': f'角色卡不存在: {character_name}'
                }, status_code=404)
            
            return JSONResponse({
                'success': True,
                'character': {
                    'name': character_name,
                    'content': content
                }
            })
    except Exception as e:
        logger.error(f'获取角色卡失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

@router.post('/characters-files/{character_name}')
@require_permission("character:create")
async def save_character(request: Request, character_name: str, file_request: FileContentRequest):
    """保存角色卡"""
    try:
        # 属主断言：staging 树必须写本人目录（与 sync-files/submit-to-database 同规则）
        auth_user_id = get_auth_user_id(request)
        claimed_error = check_claimed_user_id(file_request.user_id, auth_user_id)
        if claimed_error:
            return claimed_error
        owner_error = await _ensure_world_owner(file_request.world_id, auth_user_id)
        if owner_error:
            return owner_error
        content = file_request.content.strip()

        ok, err = _validate_entity_content(content, '角色卡内容')
        if not ok:
            return JSONResponse({'success': False, 'error': err}, status_code=400)
        
        success = file_manager.save_character(character_name, content, file_request.user_id, file_request.world_id)
        
        return JSONResponse({
            'success': success,
            'message': f'角色卡已保存: {character_name}' if success else '保存失败'
        })
    except EntityNameValidationError as e:
        return JSONResponse({'success': False, 'error': str(e)}, status_code=400)
    except Exception as e:
        logger.error(f'保存角色卡失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

# 剧本管理接口

@router.get('/scripts-files')
@require_permission("script:list")
async def list_scripts(
    request: Request,
    user_id: str = QueryParam(...),
    world_id: str = QueryParam(...)
):
    """列出所有剧本"""
    try:
        scripts = file_manager.list_scripts(user_id, world_id)
        scripts.sort(key=lambda x: (x['episode_number'] is None, x['episode_number'] if x['episode_number'] is not None else 0, x['name']))
        
        return JSONResponse({
            'success': True,
            'scripts': scripts,
            'total': len(scripts)
        })
    except Exception as e:
        logger.error(f'列出剧本失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

@router.get('/scripts-files/{script_name}')
@require_permission("script:view")
async def get_script(
    request: Request,
    script_name: str,
    user_id: str = QueryParam(...),
    world_id: str = QueryParam(...),
    raw_json: bool = QueryParam(False)
):
    """获取指定剧本"""
    try:
        script_data = file_manager.get_script(script_name, user_id, world_id)
        
        if script_data is None:
            return JSONResponse({
                'success': False,
                'error': f'剧本不存在: {script_name}'
            }, status_code=404)
        
        if raw_json:
            return JSONResponse({
                'success': True,
                'script': {
                    'name': script_data.get('title', script_name),
                    'content': json.dumps(script_data, ensure_ascii=False, indent=2),
                    'json_data': script_data
                }
            })
        else:
            return JSONResponse({
                'success': True,
                'script': {
                    'name': script_data.get('title', script_name),
                    'content': script_data.get('content', ''),
                    'episode_number': script_data.get('episode_number'),
                    'title': script_data.get('title', script_name),
                    'created_at': script_data.get('create_time', ''),
                    'updated_at': script_data.get('update_time', '')
                }
            })
    except Exception as e:
        logger.error(f'获取剧本失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

@router.post('/scripts-files/{script_name}')
@require_permission("script:create")
async def save_script(request: Request, script_name: str, file_request: FileContentRequest):
    """保存剧本"""
    try:
        # 属主断言：staging 树必须写本人目录（与 sync-files/submit-to-database 同规则）
        auth_user_id = get_auth_user_id(request)
        claimed_error = check_claimed_user_id(file_request.user_id, auth_user_id)
        if claimed_error:
            return claimed_error
        owner_error = await _ensure_world_owner(file_request.world_id, auth_user_id)
        if owner_error:
            return owner_error
        content = file_request.content.strip()

        ok, err = _validate_entity_content(content, '剧本内容')
        if not ok:
            return JSONResponse({'success': False, 'error': err}, status_code=400)
        
        success = file_manager.save_script(script_name, content, file_request.user_id, file_request.world_id)
        
        return JSONResponse({
            'success': success,
            'message': f'剧本已保存: {script_name}' if success else '保存失败'
        })
    except EntityNameValidationError as e:
        return JSONResponse({'success': False, 'error': str(e)}, status_code=400)
    except Exception as e:
        logger.error(f'保存剧本失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

# 场景管理接口

@router.get('/locations-files')
@require_permission("location:list")
async def list_locations(
    request: Request,
    user_id: str = QueryParam(...),
    world_id: str = QueryParam(...)
):
    """列出所有场景"""
    try:
        locations = file_manager.list_locations(user_id, world_id)
        
        return JSONResponse({
            'success': True,
            'locations': locations,
            'count': len(locations)
        })
    except Exception as e:
        logger.error(f'列出场景失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

@router.get('/locations-files/{location_name}')
@require_permission("location:view")
async def get_location(
    request: Request,
    location_name: str,
    user_id: str = QueryParam(...),
    world_id: str = QueryParam(...),
    raw_json: bool = QueryParam(False)
):
    """获取场景内容"""
    try:
        if raw_json:
            json_data = file_manager.get_location_json(location_name, user_id, world_id)
            if json_data is None:
                return JSONResponse({
                    'success': False,
                    'error': f'场景不存在: {location_name}'
                }, status_code=404)
            
            return JSONResponse({
                'success': True,
                'location': {
                    'name': location_name,
                    'content': json.dumps(json_data, ensure_ascii=False, indent=2),
                    'json_data': json_data
                }
            })
        else:
            content = file_manager.get_location(location_name, user_id, world_id)
            
            if content is None:
                return JSONResponse({
                    'success': False,
                    'error': f'场景不存在: {location_name}'
                }, status_code=404)
            
            return JSONResponse({
                'success': True,
                'name': location_name,
                'content': content
            })
    except Exception as e:
        logger.error(f'获取场景失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

@router.post('/locations-files/{location_name}')
@require_permission("location:create")
async def save_location(request: Request, location_name: str, file_request: FileContentRequest):
    """保存场景"""
    try:
        # 属主断言：staging 树必须写本人目录（与 sync-files/submit-to-database 同规则）
        auth_user_id = get_auth_user_id(request)
        claimed_error = check_claimed_user_id(file_request.user_id, auth_user_id)
        if claimed_error:
            return claimed_error
        owner_error = await _ensure_world_owner(file_request.world_id, auth_user_id)
        if owner_error:
            return owner_error
        content = file_request.content

        ok, err = _validate_entity_content(content, '场景内容')
        if not ok:
            return JSONResponse({'success': False, 'error': err}, status_code=400)
        
        success = file_manager.save_location(location_name, content, file_request.user_id, file_request.world_id)
        
        if not success:
            return JSONResponse({
                'success': False,
                'error': f'保存场景失败: {location_name}'
            }, status_code=500)
        
        return JSONResponse({
            'success': True,
            'message': f'场景已保存: {location_name}'
        })
    except EntityNameValidationError as e:
        return JSONResponse({'success': False, 'error': str(e)}, status_code=400)
    except Exception as e:
        logger.error(f'保存场景失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)



# ==================== 场景多角度生图任务接口 ====================

class LocationMultiAngleTaskRequest(BaseModel):
    user_id: str
    world_id: str
    location_name: str
    main_image: str
    description: Optional[str] = None
    angles: List[Dict[str, Any]]  # [{angle: 90, label: '右侧 (90°)', angleKey: 'right'}, ...]
    model: Optional[str] = None
    auth_token: Optional[str] = None


@router.post('/location-multi-angle-tasks')
@require_permission("location:create")
async def create_location_multi_angle_task(
    request: Request,
    task_request: LocationMultiAngleTaskRequest
):
    """
    创建场景多角度生图任务
    任务会在后台队列中处理，用户可以稍后查询任务状态
    """
    try:
        import uuid
        from model import LocationMultiAngleTasksModel

        # 任务快照会存 auth_token 供后台 worker 调用生图接口使用；cookie 会话
        # （阶段 3c）下前端 body 传不到 token 本体，为空时从 Authorization 头取
        # （cookie 翻译中间件已注入），避免快照为空导致任务执行期认证失败
        snapshot_auth_token = normalize_authorization_token(task_request.auth_token)
        if not snapshot_auth_token:
            snapshot_auth_token = normalize_authorization_token(
                request.headers.get("authorization")
            )

        # 检查是否存在正在执行中的任务
        running_task = LocationMultiAngleTasksModel.has_running_task(
            user_id=task_request.user_id,
            world_id=task_request.world_id,
            location_name=task_request.location_name
        )

        if running_task:
            return JSONResponse({
                'success': False,
                'error': '该场景存在正在执行中的多角度生成任务，请等待当前任务完成后再操作',
                'task_key': running_task.task_key,
                'task_status': running_task.status
            }, status_code=400)

        # 生成唯一任务键
        task_key = f"loc_multi_{uuid.uuid4().hex[:12]}"

        # 创建任务记录
        task_id = LocationMultiAngleTasksModel.create(
            task_key=task_key,
            location_name=task_request.location_name,
            user_id=task_request.user_id,
            world_id=task_request.world_id,
            main_image=task_request.main_image,
            description=task_request.description,
            angles=task_request.angles,
            model=task_request.model,
            auth_token=snapshot_auth_token
        )

        logger.info(f"创建场景多角度生图任务: {task_key}, location={task_request.location_name}, angles={len(task_request.angles)}")

        return JSONResponse({
            'success': True,
            'task_key': task_key,
            'task_id': task_id,
            'message': f'已创建多角度生图任务，{len(task_request.angles)} 个角度等待生成'
        })

    except Exception as e:
        logger.error(f'创建场景多角度生图任务失败: {str(e)}')
        import traceback
        logger.error(traceback.format_exc())
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)


@router.get('/location-multi-angle-tasks/{task_key}')
@require_permission("location:view")
async def get_location_multi_angle_task(
    request: Request,
    task_key: str,
    user_id: str = QueryParam(...),
    world_id: str = QueryParam(...)
):
    """
    获取场景多角度生图任务状态
    """
    try:
        from model import LocationMultiAngleTasksModel, LocationMultiAngleTaskStatus

        task = LocationMultiAngleTasksModel.get_by_task_key(task_key)

        if not task:
            return JSONResponse({
                'success': False,
                'error': '任务不存在'
            }, status_code=404)

        # 验证权限
        if task.user_id != user_id or task.world_id != world_id:
            return JSONResponse({
                'success': False,
                'error': '无权访问该任务'
            }, status_code=403)

        return JSONResponse({
            'success': True,
            'task': task.to_dict()
        })

    except Exception as e:
        logger.error(f'获取任务状态失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)


@router.get('/location-multi-angle-tasks')
@require_permission("location:list")
async def list_location_multi_angle_tasks(
    request: Request,
    user_id: str = QueryParam(...),
    world_id: str = QueryParam(...),
    limit: int = QueryParam(50)
):
    """
    获取用户的场景多角度生图任务列表
    """
    try:
        from model import LocationMultiAngleTasksModel

        tasks = LocationMultiAngleTasksModel.get_user_tasks(user_id, world_id, limit)

        return JSONResponse({
            'success': True,
            'tasks': [task.to_dict() for task in tasks],
            'count': len(tasks)
        })

    except Exception as e:
        logger.error(f'获取任务列表失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)


# 道具管理接口

@router.get('/props-files')
@require_permission("prop:list")
async def list_props(
    request: Request,
    user_id: str = QueryParam(...),
    world_id: str = QueryParam(...)
):
    """列出所有道具"""
    try:
        props = file_manager.list_props(user_id, world_id)
        
        return JSONResponse({
            'success': True,
            'props': props,
            'count': len(props)
        })
    except Exception as e:
        logger.error(f'列出道具失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

@router.get('/props-files/{prop_name}')
@require_permission("prop:view")
async def get_prop(
    request: Request,
    prop_name: str,
    user_id: str = QueryParam(...),
    world_id: str = QueryParam(...),
    raw_json: bool = QueryParam(False)
):
    """获取道具内容"""
    try:
        if raw_json:
            json_data = file_manager.get_prop_json(prop_name, user_id, world_id)
            if json_data is None:
                return JSONResponse({
                    'success': False,
                    'error': f'道具不存在: {prop_name}'
                }, status_code=404)
            
            return JSONResponse({
                'success': True,
                'prop': {
                    'name': prop_name,
                    'content': json.dumps(json_data, ensure_ascii=False, indent=2),
                    'json_data': json_data
                }
            })
        else:
            content = file_manager.get_prop(prop_name, user_id, world_id)
            
            if content is None:
                return JSONResponse({
                    'success': False,
                    'error': f'道具不存在: {prop_name}'
                }, status_code=404)
            
            return JSONResponse({
                'success': True,
                'name': prop_name,
                'content': content
            })
    except Exception as e:
        logger.error(f'获取道具失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)

@router.post('/props-files/{prop_name}')
@require_permission("prop:create")
async def save_prop(request: Request, prop_name: str, file_request: FileContentRequest):
    """保存道具"""
    try:
        # 属主断言：staging 树必须写本人目录（与 sync-files/submit-to-database 同规则）
        auth_user_id = get_auth_user_id(request)
        claimed_error = check_claimed_user_id(file_request.user_id, auth_user_id)
        if claimed_error:
            return claimed_error
        owner_error = await _ensure_world_owner(file_request.world_id, auth_user_id)
        if owner_error:
            return owner_error
        content = file_request.content

        ok, err = _validate_entity_content(content, '道具内容')
        if not ok:
            return JSONResponse({'success': False, 'error': err}, status_code=400)
        
        success = file_manager.save_prop(prop_name, content, file_request.user_id, file_request.world_id)
        
        if not success:
            return JSONResponse({
                'success': False,
                'error': f'保存道具失败: {prop_name}'
            }, status_code=500)
        
        return JSONResponse({
            'success': True,
            'message': f'道具已保存: {prop_name}'
        })
    except Exception as e:
        logger.error(f'保存道具失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': str(e)
        }, status_code=500)


# ==================== 资产完成状态检查 API ====================

class CheckAssetsRequest(BaseModel):
    """检查资产完成状态请求"""
    world_id: int


@router.post('/check-assets-complete')
@require_permission("world:view")
async def check_assets_complete(request: Request, check_request: CheckAssetsRequest):
    """
    检查世界资产完成状态
    
    根据世界ID检查：
    1. 是否存在剧本
    2. 角色、场景、道具是否有参考图缺失
    
    Returns:
        {
            'code': 0,
            'data': {
                'has_script': bool,
                'missing_assets': [
                    {'type': '角色', 'items': ['角色名1', '角色名2']},
                    {'type': '场景', 'items': ['场景名1']},
                    {'type': '道具', 'items': ['道具名1']}
                ],
                'character_count': int,
                'character_image_count': int,
                'location_count': int,
                'location_image_count': int
            }
        }
    """
    world_id = check_request.world_id
    
    try:
        result = {
            'has_script': False,
            'missing_assets': []
        }

        # 1. 检查是否存在剧本
        scripts_result = ScriptModel.list_by_world(world_id, page=1, page_size=1)
        result['has_script'] = scripts_result.get('total', 0) > 0

        # 2. 检查角色参考图（只需至少一个角色有图即可）
        characters_result = CharacterModel.list_by_world(world_id, page=1, page_size=1000)
        characters = characters_result.get('data', [])
        result['character_count'] = len(characters)
        result['character_image_count'] = sum(
            1 for c in characters
            if c.get('reference_image') or c.get('reference_images')
        )
        if result['character_image_count'] == 0 and characters:
            result['missing_assets'].append({
                'type': 'characters',
                'items': [c['name'] for c in characters]
            })

        # 3. 检查场景参考图（只需至少一个场景有图即可）
        locations_result = LocationModel.list_by_world(world_id, page=1, page_size=1000)
        locations = locations_result.get('data', [])
        result['location_count'] = len(locations)
        result['location_image_count'] = sum(
            1 for loc in locations
            if loc.get('reference_image') or loc.get('reference_images')
        )
        if result['location_image_count'] == 0 and locations:
            result['missing_assets'].append({
                'type': 'locations',
                'items': [loc['name'] for loc in locations]
            })

        # 4. 检查道具参考图
        props_result = PropsModel.list_by_world(world_id, page=1, page_size=1000)
        props = props_result.get('data', [])
        missing_props = [
            p['name'] for p in props
            if not p.get('reference_image')
        ]
        if missing_props:
            result['missing_assets'].append({
                'type': 'props',
                'items': missing_props
            })
        
        return JSONResponse({
            'code': 0,
            'data': result
        })
        
    except Exception as e:
        logger.error(f'检查资产完成状态失败: {str(e)}')
        return JSONResponse({
            'code': -1,
            'message': f'检查失败: {str(e)}'
        }, status_code=500)


# ==================== 图片上传 API ====================

@router.post('/upload-image')
@require_permission("script_writer:upload_image")
async def upload_reference_image(
    request: Request,
    file: UploadFile = File(...),
    user_id: str = Form(...),
    world_id: str = Form(...),
    item_type: int = Form(...),
    auth_token: str = Form(...)
):
    """
    上传角色、场景、道具的参考图片
    
    Args:
        file: 图片文件
        user_id: 用户ID
        world_id: 世界ID
        item_type: 项目类型 (1=character, 2=location, 3=props, 4=style 画风识别参考图)
        auth_token: 认证令牌
    
    Returns:
        图片访问URL
    """
    try:
        # 验证文件类型（jfif 内容即标准 JPEG，入口放行、保存前归一化为 .jpg）
        allowed_extensions = {'.jpg', '.jpeg', '.png', '.gif', '.webp', '.jfif'}
        file_extension = os.path.splitext(file.filename or '')[1].lower()
        if file_extension == '.jfif':
            file_extension = '.jpg'

        if file_extension not in allowed_extensions:
            return JSONResponse({
                'success': False,
                'error': f'不支持的文件类型。允许的类型: {", ".join(allowed_extensions)}'
            }, status_code=400)
        
        # 验证文件大小（统一口径：动态配置与安全硬上限取小）
        max_size_mb = await asyncio.to_thread(
            resolve_upload_limit_mb, 'image', get_dynamic_config_value
        )
        max_size_bytes = int(max_size_mb * 1024 * 1024)
        
        # 读取文件内容
        content = await file.read()
        if len(content) > max_size_bytes:
            return JSONResponse({
                'success': False,
                'error': f'图片大小不能超过 {max_size_mb:g}MB'
            }, status_code=400)
        
        # 根据 item_type 确定存储路径
        if item_type == 1:  # character
            upload_dir = 'upload/character/pic'
        elif item_type == 2:  # location
            upload_dir = 'upload/location/pic'
        elif item_type == 3:  # props
            upload_dir = 'upload/props/pic'
        elif item_type == 4:  # style 画风识别参考图
            upload_dir = 'upload/style/pic'
        else:
            return JSONResponse({
                'success': False,
                'error': f'无效的 item_type: {item_type}'
            }, status_code=400)
        
        # 获取应用根目录
        app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        full_upload_dir = os.path.join(app_dir, upload_dir)
        
        # 创建目录
        os.makedirs(full_upload_dir, exist_ok=True)
        
        # 生成唯一文件名
        unique_id = uuid.uuid4().hex[:16]
        filename = f"{unique_id}{file_extension}"
        file_path = os.path.join(full_upload_dir, filename)
        
        # 保存文件
        with open(file_path, 'wb') as f:
            f.write(content)

        # 获取服务器地址
        server_host = get_config()["server"]["host"]

        # 返回URL
        url = f"{server_host.rstrip('/')}/{upload_dir}/{filename}"

        logger.info(f'图片上传成功: {url}')

        return JSONResponse({
            'success': True,
            'url': url
        })

    except Exception as e:
        logger.error(f'图片上传失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': f'上传失败: {str(e)}'
        }, status_code=500)


def _validate_session_id(session_id: str) -> bool:
    """校验 Agent 会话 ID 格式（仅接受标准 UUID）。

    session_id 由服务端创建会话时生成（str(uuid.uuid4())），并被直接拼入
    存储路径 upload/marketing/{pic,video,audio}/{session_id}/。若不校验格式，
    `../../evil` 之类的值可穿越出 upload 树（Windows 上带盘符的值经
    os.path.join 会直接落绝对路径），构成任意目录写盘（issue 2869）。
    """
    if not isinstance(session_id, str) or not session_id:
        return False
    if len(session_id) != 36:
        return False
    try:
        uuid.UUID(session_id)
        return True
    except (ValueError, AttributeError, TypeError):
        return False


@router.post('/upload-agent-image')
@require_permission("script_writer:upload_image")
async def upload_agent_image(
    request: Request,
    file: UploadFile = File(...),
    session_id: str = Form(...)
):
    """
    上传 Agent 对话模式的图片（支持多图）

    图片保存到 upload/marketing/pic/{session_id}/ 目录，
    以 session_id 为子目录，方便定时清理脚本比照 chat_sessions 表删除孤立图片。

    Args:
        file: 图片文件
        session_id: 会话ID（用于组织存储路径）

    Returns:
        图片访问 URL
    """
    try:
        # session_id 直接拼入存储路径。两类合法值：
        # 1) 服务端生成的标准 UUID（防目录穿越 issue 2869）→ 落
        #    upload/marketing/pic/{session_id}/，由会话孤儿清理脚本管理；
        # 2) 故事板固定会话值 'storyboard'（前端 uploadReferenceImage 契约值，
        #    2026-07 起使用）→ 落 upload/storyboard/pic/，脱离 marketing 清理
        #    范围（该值不在 chat_sessions 表，落 marketing 目录会被清理脚本
        #    删除）。固定字面量不含路径分隔符，无穿越风险。
        if session_id == AGENT_UPLOAD_STORYBOARD_SESSION_ID:
            upload_dir = os.path.join(*STORYBOARD_UPLOAD_PIC_RELATIVE_DIR)
        elif _validate_session_id(session_id):
            upload_dir = os.path.join('upload', 'marketing', 'pic', session_id)
        else:
            return JSONResponse({
                'success': False,
                'error': '无效的会话ID'
            }, status_code=400)

        # 验证文件类型（jfif 内容即标准 JPEG，入口放行、保存前归一化为 .jpg）
        allowed_extensions = {'.jpg', '.jpeg', '.png', '.gif', '.webp', '.jfif'}
        file_extension = os.path.splitext(file.filename or '')[1].lower()
        if file_extension == '.jfif':
            file_extension = '.jpg'

        if file_extension not in allowed_extensions:
            return JSONResponse({
                'success': False,
                'error': f'不支持的文件类型。允许的类型: {", ".join(allowed_extensions)}'
            }, status_code=400)

        # 验证文件大小（统一口径：动态配置与安全硬上限取小）
        max_size_mb = await asyncio.to_thread(
            resolve_upload_limit_mb, 'image', get_dynamic_config_value
        )
        max_size_bytes = int(max_size_mb * 1024 * 1024)

        content = await file.read()
        if len(content) > max_size_bytes:
            return JSONResponse({
                'success': False,
                'error': f'图片大小不能超过 {max_size_mb:g}MB'
            }, status_code=400)

        # 存储路径已在上方按 session_id 类型确定（marketing 会话 / 故事板）
        app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        full_upload_dir = os.path.join(app_dir, upload_dir)

        os.makedirs(full_upload_dir, exist_ok=True)

        # 生成唯一文件名
        timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
        unique_id = uuid.uuid4().hex[:8]
        filename = f"{timestamp}_{unique_id}{file_extension}"
        file_path = os.path.join(full_upload_dir, filename)

        with open(file_path, 'wb') as f:
            f.write(content)

        # 获取服务器地址，构建访问 URL
        server_host = get_config()["server"]["host"]
        url = f"{server_host.rstrip('/')}/{upload_dir.replace(os.sep, '/')}/{filename}"

        # 生成缩略图
        thumbnail_url = None
        try:
            thumb_dir = os.path.join(full_upload_dir, 'thumb')
            os.makedirs(thumb_dir, exist_ok=True)
            thumb_filename = f"thumb_{filename.rsplit('.', 1)[0]}.jpg"
            thumb_path = os.path.join(thumb_dir, thumb_filename)

            from PIL import Image
            with Image.open(file_path) as img:
                img.thumbnail((200, 200), Image.LANCZOS)
                if img.mode in ("RGBA", "P"):
                    img = img.convert("RGB")
                img.save(thumb_path, "JPEG", quality=75)

            thumbnail_url = f"{server_host.rstrip('/')}/{upload_dir.replace(os.sep, '/')}/thumb/{thumb_filename}"
            logger.info(f'Agent 图片缩略图生成成功: {thumbnail_url}')
        except Exception as thumb_err:
            logger.warning(f'生成缩略图失败，使用原图: {thumb_err}')

        logger.info(f'Agent 图片上传成功: {url}')

        return JSONResponse({
            'success': True,
            'url': url,
            'thumbnail_url': thumbnail_url or url
        })

    except Exception as e:
        logger.error(f'Agent 图片上传失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': f'上传失败: {str(e)}'
        }, status_code=500)


def _safe_remove_file(file_path: str):
    """删除校验不通过而落盘的临时文件；删除失败（如 Windows 文件占用）只记日志不抛错，避免掩盖 400 响应。"""
    try:
        if os.path.exists(file_path):
            os.remove(file_path)
    except OSError as e:
        logger.warning(f'删除校验失败的视频文件出错: {file_path}, {e}')


def resolve_script_video_path(session_id: str, video_url: str) -> Optional[str]:
    """把本会话上传视频的本地/CDN URL 映射回服务端文件，拒绝跨会话路径。"""
    if not _validate_session_id(session_id) or not isinstance(video_url, str):
        return None
    try:
        url_path = unquote(urlsplit(video_url.strip()).path)
        parts = [part for part in url_path.split('/') if part]
        if parts[-4:-1] == ['marketing', session_id, 'video']:
            filename = parts[-1]
        elif parts[-5:-1] == ['upload', 'marketing', 'video', session_id]:
            filename = parts[-1]
        else:
            return None
        if filename != os.path.basename(filename) or filename in {'.', '..'}:
            return None
        if os.path.splitext(filename)[1].lower() not in {'.mp4', '.mov', '.webm', '.avi', '.mkv'}:
            return None
        relative_path = f"/upload/marketing/video/{session_id}/{filename}"
        resolved = os.path.realpath(resolve_upload_url_to_local_path(relative_path))
        allowed_dir = os.path.realpath(resolve_upload_url_to_local_path(
            f"/upload/marketing/video/{session_id}/"
        ))
        if os.path.commonpath([resolved, allowed_dir]) != allowed_dir:
            return None
        return resolved
    except (ValueError, TypeError, OSError):
        return None


@router.post('/upload-agent-video')
@require_permission("script_writer:upload_image")
async def upload_agent_video(
    request: Request,
    file: UploadFile = File(...),
    session_id: str = Form(...),
    purpose: str = Form('reference')
):
    """
    上传 Agent 对话模式的视频文件

    视频保存到 upload/marketing/video/{session_id}/ 目录。
    purpose=reference 用于视频生成参考素材，沿用时长/像素/帧率限制；
    purpose=script_extract 用于剧本智能体的视频理解与改写，时长按剧本提取上限校验。
    """
    try:
        # session_id 直接拼入存储路径，仅接受服务端生成的 UUID（防目录穿越）
        if not _validate_session_id(session_id):
            return JSONResponse({
                'success': False,
                'error': '无效的会话ID'
            }, status_code=400)

        if purpose not in {'reference', 'script_extract'}:
            return JSONResponse({
                'success': False,
                'error': '无效的视频用途'
            }, status_code=400)

        allowed_extensions = {'.mp4', '.mov', '.webm', '.avi', '.mkv'}
        file_extension = os.path.splitext(file.filename or '')[1].lower()

        if file_extension not in allowed_extensions:
            return JSONResponse({
                'success': False,
                'error': f'不支持的文件类型。允许的类型: {", ".join(allowed_extensions)}'
            }, status_code=400)

        # 统一口径：动态配置与安全硬上限取小
        max_size_mb = await asyncio.to_thread(
            resolve_upload_limit_mb, 'video', get_dynamic_config_value
        )
        max_size_bytes = int(max_size_mb * 1024 * 1024)

        content = await file.read()
        # 空文件硬拦截：前端 MediaRecorder 在个别浏览器（如 360极速浏览器）下
        # 可能产出 0 字节压缩结果，若放行落盘会成为"上传成功"的损坏视频，
        # 下游 ffmpeg EBML 解析失败 → 视频编辑任务缺参考视频被供应商 400
        if not content:
            return JSONResponse({
                'success': False,
                'error': '视频文件为空（前端压缩可能失败），请重新上传'
            }, status_code=400)
        if len(content) > max_size_bytes:
            return JSONResponse({
                'success': False,
                'error': f'视频大小不能超过 {max_size_mb:g}MB'
            }, status_code=400)

        upload_dir = os.path.join('upload', 'marketing', 'video', session_id)
        app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        full_upload_dir = os.path.join(app_dir, upload_dir)

        os.makedirs(full_upload_dir, exist_ok=True)

        timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
        unique_id = uuid.uuid4().hex[:8]
        filename = f"{timestamp}_{unique_id}{file_extension}"
        file_path = os.path.join(full_upload_dir, filename)

        with open(file_path, 'wb') as f:
            f.write(content)

        # ffprobe 验证分辨率和时长
        # 无法解析（返回 None）一律拒绝：曾因 None 跳过全部校验把 0 字节/损坏
        # 视频当成功放行，后续驱动层只能静默丢视频（edit 任务缺参考视频被 400）
        video_info = await get_video_info(file_path)
        if video_info is None:
            _safe_remove_file(file_path)
            logger.warning(f'Agent 视频无法解析(已删除): {file_path}, size={len(content)}B')
            return JSONResponse({
                'success': False,
                'error': '视频无法解析（文件可能已损坏），请重新上传'
            }, status_code=400)

        if purpose == 'script_extract':
            max_duration = VideoScriptExtractConstants.MAX_VIDEO_DURATION_SECONDS
        else:
            max_duration = get_dynamic_config_value('upload', 'max_video_duration_seconds', default=UPLOAD_MAX_VIDEO_DURATION_SECONDS_DEFAULT)

        effective_max_duration = max_duration if purpose == 'reference' else max_duration + 1
        if video_info['duration'] > effective_max_duration:
            _safe_remove_file(file_path)
            return JSONResponse({
                'success': False,
                'error': f'视频时长 {video_info["duration"]:.1f}s 超过限制 {max_duration}s'
            }, status_code=400)

        if purpose == 'reference' and not is_reference_video_pixel_count_valid(video_info):
            _safe_remove_file(file_path)
            width = video_info.get('width', 0)
            height = video_info.get('height', 0)
            pixel_count = width * height
            return JSONResponse({
                'success': False,
                'error': (
                    f'视频分辨率 {width}x{height} 总像素 {pixel_count} '
                    f'低于最低要求 {MediaConstants.VIDEO_REFERENCE_MIN_PIXEL_COUNT}'
                )
            }, status_code=400)

        # 帧率限制只适用于视频生成参考素材；剧本提取由 ffmpeg 自行解码，
        # 高帧率视频无需因为生成模型的参考视频约束而被拒绝。
        fps = video_info.get('fps', 0) or 0
        max_fps = MediaConstants.VIDEO_REFERENCE_MAX_FPS
        if purpose == 'reference' and fps > max_fps:
            _safe_remove_file(file_path)
            return JSONResponse({
                'success': False,
                'error': (
                    f'视频帧率 {fps:.1f}fps 超过限制 {max_fps}fps'
                    '（建议使用 30fps 以内的视频）'
                )
            }, status_code=400)

        # 根据 is_local 配置决定返回本地 URL 还是 CDN URL
        is_local = get_dynamic_config_value('server', 'is_local', default=False)

        if is_local:
            # 本地开发：返回本地服务器 URL
            server_host = get_config()["server"]["host"]
            url = f"{server_host.rstrip('/')}/{upload_dir.replace(os.sep, '/')}/{filename}"
        else:
            # 生产环境：上传到七牛云 CDN，返回 CDN URL
            # CDN key 包含 session_id，便于按会话清理
            try:
                storage = get_file_storage(get_config())
                storage_key = f"marketing/{session_id}/video/{filename}"
                upload_result = await storage.upload_file(storage_key, file_path)
                if upload_result.success:
                    # 签名 URL 有效期 30 天，与会话生命周期一致
                    cdn_url_expires = 30 * 24 * 3600  # 30天
                    url = storage.get_download_url(upload_result.key, expires=cdn_url_expires)
                else:
                    # CDN 上传失败，降级返回本地 URL
                    logger.warning(f'视频 CDN 上传失败({upload_result.error})，降级返回本地 URL')
                    server_host = get_config()["server"]["host"]
                    url = f"{server_host.rstrip('/')}/{upload_dir.replace(os.sep, '/')}/{filename}"
            except Exception as cdn_err:
                logger.error(f'视频 CDN 上传异常: {cdn_err}')
                server_host = get_config()["server"]["host"]
                url = f"{server_host.rstrip('/')}/{upload_dir.replace(os.sep, '/')}/{filename}"

        logger.info(f'Agent 视频上传成功: {url}')

        return JSONResponse({
            'success': True,
            'url': url
        })

    except Exception as e:
        logger.error(f'Agent 视频上传失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': f'上传失败: {str(e)}'
        }, status_code=500)


@router.post('/session/{session_id}/video-script-extract')
@require_permission("script_writer:upload_image")
async def create_script_video_extract(
    request: Request,
    session_id: str,
    body: ScriptVideoExtractRequest,
):
    """从本会话已上传的视频异步提取文字剧本，供后续改写工作流使用。"""
    try:
        from model.chat_sessions import ChatSessionsModel

        session = await asyncio.to_thread(ChatSessionsModel.get_by_session_id, session_id)
        if not session:
            return JSONResponse({'success': False, 'error': '会话不存在'}, status_code=404)
        owner_error = ensure_owner(session.user_id, get_auth_user_id(request))
        if owner_error:
            return owner_error

        if not VideoScriptExtractConstants.MIN_FRAMES_LIMIT <= body.max_frames <= VideoScriptExtractConstants.MAX_FRAMES_LIMIT:
            return JSONResponse({
                'success': False,
                'error': (
                    f'max_frames 需在 {VideoScriptExtractConstants.MIN_FRAMES_LIMIT}'
                    f'~{VideoScriptExtractConstants.MAX_FRAMES_LIMIT} 之间'
                ),
            }, status_code=400)
        if body.frame_height not in VideoScriptExtractConstants.FRAME_HEIGHT_ALLOWED:
            return JSONResponse({
                'success': False,
                'error': 'frame_height 仅支持 720 / 480 / 360',
            }, status_code=400)

        video_path = resolve_script_video_path(session_id, body.video_url)
        if not video_path or not await asyncio.to_thread(os.path.isfile, video_path):
            return JSONResponse({
                'success': False,
                'error': '视频文件不存在或不属于当前会话，请重新上传',
            }, status_code=400)

        task_id, error = await create_extract_task(
            video_path=video_path,
            user_id=get_auth_user_id(request),
            auth_token=_request_auth_token(request) or None,
            max_frames=body.max_frames,
            frame_height=body.frame_height,
            model=body.model,
            model_id=body.model_id,
            vendor_id=body.vendor_id,
        )
        if error or not task_id:
            return JSONResponse({
                'success': False,
                'error': error or '剧本提取任务创建失败',
            }, status_code=409)
        return JSONResponse({'success': True, 'task_id': task_id})
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f'创建剧本智能体视频提取任务失败: {exc}', exc_info=True)
        return JSONResponse({
            'success': False,
            'error': f'剧本提取任务创建失败: {exc}',
        }, status_code=500)


@router.get('/video-script-extract/status/{task_id}')
@require_permission("script_writer:upload_image")
async def get_script_video_extract_status(request: Request, task_id: str):
    """查询视频提取进度；任务仅对创建者可见。"""
    try:
        auth_user_id = get_auth_user_id(request)
        task = await get_extract_task(task_id)
        if task is None or task.get('user_id') != auth_user_id:
            return JSONResponse({
                'success': False,
                'error': '任务不存在或已过期，请重新提取',
            }, status_code=404)
        return JSONResponse({
            'success': True,
            'task': {
                'task_id': task['task_id'],
                'status': task['status'],
                'stage': task['stage'],
                'progress': task.get('progress') or {},
                'error': task.get('error'),
                'result': task.get('result'),
            },
        })
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f'查询剧本智能体视频提取任务失败: {exc}', exc_info=True)
        return JSONResponse({
            'success': False,
            'error': f'查询失败: {exc}',
        }, status_code=500)


@router.post('/upload-agent-audio')
@require_permission("script_writer:upload_image")
async def upload_agent_audio(
    request: Request,
    file: UploadFile = File(...),
    session_id: str = Form(...)
):
    """
    上传 Agent 对话模式的音频文件

    音频保存到 upload/marketing/audio/{session_id}/ 目录，
    以 session_id 为子目录，方便定时清理脚本比照 chat_sessions 表删除孤立文件。

    Args:
        file: 音频文件
        session_id: 会话ID（用于组织存储路径）

    Returns:
        音频访问 URL
    """
    try:
        # session_id 直接拼入存储路径，仅接受服务端生成的 UUID（防目录穿越）
        if not _validate_session_id(session_id):
            return JSONResponse({
                'success': False,
                'error': '无效的会话ID'
            }, status_code=400)

        allowed_extensions = {'.mp3', '.wav', '.aac', '.ogg', '.m4a', '.flac'}
        file_extension = os.path.splitext(file.filename or '')[1].lower()

        if file_extension not in allowed_extensions:
            return JSONResponse({
                'success': False,
                'error': f'不支持的文件类型。允许的类型: {", ".join(allowed_extensions)}'
            }, status_code=400)

        # 统一口径：动态配置与安全硬上限取小
        max_size_mb = await asyncio.to_thread(
            resolve_upload_limit_mb, 'audio', get_dynamic_config_value
        )
        max_size_bytes = int(max_size_mb * 1024 * 1024)

        content = await file.read()
        if len(content) > max_size_bytes:
            return JSONResponse({
                'success': False,
                'error': f'音频大小不能超过 {max_size_mb:g}MB'
            }, status_code=400)

        upload_dir = os.path.join('upload', 'marketing', 'audio', session_id)
        app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        full_upload_dir = os.path.join(app_dir, upload_dir)

        os.makedirs(full_upload_dir, exist_ok=True)

        timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
        unique_id = uuid.uuid4().hex[:8]
        filename = f"{timestamp}_{unique_id}{file_extension}"
        file_path = os.path.join(full_upload_dir, filename)

        with open(file_path, 'wb') as f:
            f.write(content)

        server_host = get_config()["server"]["host"]
        url = f"{server_host.rstrip('/')}/{upload_dir.replace(os.sep, '/')}/{filename}"

        logger.info(f'Agent 音频上传成功: {url}')

        return JSONResponse({
            'success': True,
            'url': url
        })

    except Exception as e:
        logger.error(f'Agent 音频上传失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': f'上传失败: {str(e)}'
        }, status_code=500)


@router.post('/upload-character-audio')
@require_permission("script_writer:upload_image")
async def upload_character_audio(
    request: Request,
    file: UploadFile = File(...),
    user_id: str = Form(...),
    world_id: str = Form(...),
    auth_token: str = Form(...)
):
    """
    上传角色参考音频文件

    音频保存到 upload/character/voice/ 目录，
    超过 20 秒自动裁剪。

    Args:
        file: 音频文件
        user_id: 用户ID
        world_id: 世界ID
        auth_token: 认证令牌

    Returns:
        音频访问 URL
    """
    import subprocess
    from config.config_util import get_config_value, resolve_bin_path
    from config.constant import CHARACTER_VOICE_MAX_DURATION, CHARACTER_VOICE_TRIM_TIMEOUT
    from utils.project_path import get_project_root

    try:
        allowed_extensions = {'.mp3', '.wav', '.aac', '.ogg', '.m4a', '.flac', '.wma'}
        file_extension = os.path.splitext(file.filename or '')[1].lower()

        if file_extension not in allowed_extensions:
            return JSONResponse({
                'success': False,
                'error': f'不支持的文件类型。允许的类型: {", ".join(sorted(allowed_extensions))}'
            }, status_code=400)

        # 统一口径：动态配置与安全硬上限取小
        max_size_mb = await asyncio.to_thread(
            resolve_upload_limit_mb, 'audio', get_dynamic_config_value
        )
        max_size_bytes = int(max_size_mb * 1024 * 1024)

        content = await file.read()
        if len(content) > max_size_bytes:
            return JSONResponse({
                'success': False,
                'error': f'音频大小不能超过 {max_size_mb:g}MB'
            }, status_code=400)

        upload_dir = os.path.join('upload', 'character', 'voice')
        app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        full_upload_dir = os.path.join(app_dir, upload_dir)

        os.makedirs(full_upload_dir, exist_ok=True)

        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        unique_id = uuid.uuid4().hex[:8]
        filename = f"character_voice_{timestamp}_{unique_id}{file_extension}"
        file_path = os.path.join(full_upload_dir, filename)

        with open(file_path, 'wb') as f:
            f.write(content)

        # 自动裁剪音频（超过 20 秒）
        await asyncio.to_thread(_trim_character_audio, file_path, CHARACTER_VOICE_MAX_DURATION, CHARACTER_VOICE_TRIM_TIMEOUT)

        server_host = get_config()["server"]["host"]
        url = f"{server_host.rstrip('/')}/{upload_dir.replace(os.sep, '/')}/{filename}"

        logger.info(f'角色参考音频上传成功: {url}')

        return JSONResponse({
            'success': True,
            'url': url
        })

    except Exception as e:
        logger.error(f'角色参考音频上传失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': f'上传失败: {str(e)}'
        }, status_code=500)


@router.post('/script-writer/characters/preset-voice')
@require_permission("script_writer:upload_image")
async def apply_character_preset_voice(
    request: Request,
    payload: CharacterPresetVoiceRequest
):
    """从公共音色库选择预置音色，复制为角色参考音频。

    公共音色库 = voice 表中 provider='reference_audio' 的 AI 合成预置音色
    （web/voice_presets/preset_*.mp3，与声音页「参考音频-从音色库选择」同源）。
    明确拒绝火山（豆包）音色（provider='volcengine'），规避音色授权法律风险。

    预置音频复制到 upload/character/voice/ 并按上传音频同等规则裁剪（≤20s），
    返回与 /upload-character-audio 相同的 URL 结构——角色 default_voice 的
    全部下游消费（H3 参考音频槽 / IndexTTS 配音克隆）零改动可用，且不受
    预置文件后续增删影响。

    响应同时携带 voice_desc：由预置音色的 style/gender 确定性推导的声学音色
    指纹（与 LLM 音色分析同构，无需大模型识别），前端自动回填音色描述框。
    """
    from model.voice import PROVIDER_REFERENCE_AUDIO, VoiceModel
    from config.constant import CHARACTER_VOICE_MAX_DURATION, CHARACTER_VOICE_TRIM_TIMEOUT

    try:
        voice = await asyncio.to_thread(VoiceModel.get_by_id, int(payload.voice_id))
        if not voice or not voice.is_active:
            return JSONResponse({
                'success': False,
                'error': '音色不存在或已下线'
            }, status_code=404)

        # 硬限制：仅公共预置音色（AI 合成）；火山豆包音色一律不接（法律风险）
        if voice.provider != PROVIDER_REFERENCE_AUDIO:
            return JSONResponse({
                'success': False,
                'error': '公共音色库仅支持预置音色，不支持第三方音色库音色'
            }, status_code=400)

        audio_url = str(voice.audio_url or '').strip()
        # 预置音色 audio_url 约定为站内相对路径 /voice_presets/preset_*.mp3；
        # 仅放行该前缀，并拒绝路径穿越片段（去掉前导 / 后任何空段/点段均非法）
        if not audio_url.startswith('/voice_presets/') or '\\' in audio_url:
            return JSONResponse({
                'success': False,
                'error': '预置音色音频路径不合法'
            }, status_code=400)
        url_parts = audio_url.lstrip('/').split('/')
        if any(part in ('', '.', '..') for part in url_parts):
            return JSONResponse({
                'success': False,
                'error': '预置音色音频路径不合法'
            }, status_code=400)

        app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        source_path = os.path.join(app_dir, 'web', *url_parts)
        if not os.path.isfile(source_path):
            return JSONResponse({
                'success': False,
                'error': '预置音色音频文件缺失'
            }, status_code=404)

        upload_dir = os.path.join('upload', 'character', 'voice')
        full_upload_dir = os.path.join(app_dir, upload_dir)
        os.makedirs(full_upload_dir, exist_ok=True)

        file_extension = os.path.splitext(source_path)[1].lower() or '.mp3'
        filename = f"character_voice_preset_{int(voice.id)}_{uuid.uuid4().hex[:8]}{file_extension}"
        file_path = os.path.join(full_upload_dir, filename)

        await asyncio.to_thread(shutil.copyfile, source_path, file_path)
        # 与上传音频同一套契约：超过 20 秒自动裁剪（部分预置样例达 20-44s）
        await asyncio.to_thread(_trim_character_audio, file_path, CHARACTER_VOICE_MAX_DURATION, CHARACTER_VOICE_TRIM_TIMEOUT)

        server_host = get_config()["server"]["host"]
        url = f"{server_host.rstrip('/')}/{upload_dir.replace(os.sep, '/')}/{filename}"

        logger.info(f'角色参考音频选用公共音色库预置: voice_id={voice.id} name={voice.name} -> {url}')

        # 指纹优先级：音色自己的 voice_desc（音频理解模型实听样本生成，能区分
        # 同分类下的不同听感）> style 模板表兜底（新音色尚未回填时）
        voice_desc = str(getattr(voice, 'voice_desc', '') or '').strip() or _build_preset_voice_desc(voice)

        return JSONResponse({
            'success': True,
            'url': url,
            'voice_name': voice.name,
            'voice_desc': voice_desc
        })

    except Exception as e:
        logger.error(f'选用公共音色库预置音色失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': f'选择音色失败: {str(e)}'
        }, status_code=500)


def _trim_character_audio(audio_path: str, max_duration: float, timeout: int) -> None:
    """
    检查音频时长，超过 max_duration 则用 ffmpeg 裁剪。
    同步函数，调用方应通过 asyncio.to_thread 包装。
    """
    import subprocess
    from config.config_util import get_config_value, resolve_bin_path
    from utils.project_path import get_project_root

    try:
        app_dir = get_project_root()
        ffmpeg_path = resolve_bin_path(get_config_value("bin", "ffmpeg", default="ffmpeg"), app_dir)
        ffprobe_path = resolve_bin_path(get_config_value("bin", "ffprobe", default="ffprobe"), app_dir)

        duration_cmd = [
            ffprobe_path, '-v', 'error',
            '-show_entries', 'format=duration',
            '-of', 'default=noprint_wrappers=1:nokey=1',
            audio_path
        ]
        duration_result = subprocess.run(
            duration_cmd,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='ignore',
            timeout=timeout
        )
        if duration_result.returncode != 0:
            logger.warning(f"Failed to get audio duration: {duration_result.stderr}")
            return

        duration = float(duration_result.stdout.strip())
        logger.info(f"Character voice audio duration: {duration:.2f}s")

        if duration <= max_duration:
            return

        logger.info(f"Trimming character voice audio from {duration:.2f}s to {max_duration:.2f}s")
        base_name = os.path.splitext(audio_path)[0]
        ext = os.path.splitext(audio_path)[1]
        trimmed_path = f"{base_name}_trimmed{ext}"

        trim_cmd = [
            ffmpeg_path, '-i', audio_path,
            '-t', str(max_duration),
            '-acodec', 'copy',
            '-y',
            trimmed_path
        ]
        trim_result = subprocess.run(
            trim_cmd,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='ignore',
            timeout=timeout
        )
        if trim_result.returncode != 0:
            logger.error(f"ffmpeg trim error: {trim_result.stderr}")
            return

        os.remove(audio_path)
        os.rename(trimmed_path, audio_path)
        logger.info(f"Character voice audio trimmed successfully: {audio_path}")

    except subprocess.TimeoutExpired:
        logger.warning(f"Audio trim/probe timeout({timeout}s): {audio_path}")
    except Exception as e:
        logger.warning(f"Audio trim failed (non-fatal): {audio_path} - {e}")


@router.delete('/staging-file')
@require_permission("script_writer:delete_staging_file")
async def delete_staging_file(
    request: Request,
    user_id: str = QueryParam(...),
    world_id: str = QueryParam(...),
    relative_path: str = QueryParam(...),
):
    """
    删除暂存区的角色、场景、道具、剧本文件。

    登录凭证只认 Authorization 头（由 require_permission 校验）。
    不要把 auth_token 放进 query：浏览器历史、Referer 和访问日志会泄漏。

    Args:
        user_id: 用户ID（须与登录身份一致）
        world_id: 世界ID
        relative_path: 文件相对路径（从 script_writer 目录开始，如：2/130/props/prop_xxx.json）

    Returns:
        删除结果
    """
    try:
        claimed_error = check_claimed_user_id(user_id, get_auth_user_id(request))
        if claimed_error:
            return claimed_error

        # 验证相对路径格式，防止路径遍历攻击
        if '..' in relative_path or relative_path.startswith('/'):
            logger.warning(f'检测到可疑路径: {relative_path}')
            return JSONResponse({
                'success': False,
                'error': '无效的文件路径'
            }, status_code=400)
        
        # 验证路径必须属于当前用户和世界
        expected_prefix = f"{user_id}/{world_id}/"
        if not relative_path.startswith(expected_prefix):
            logger.warning(f'路径不匹配用户世界: {relative_path}, 期望前缀: {expected_prefix}')
            return JSONResponse({
                'success': False,
                'error': '无效的文件路径：路径不属于当前用户和世界'
            }, status_code=403)
        
        # 验证文件类型（从路径中提取）
        path_parts = relative_path.split('/')
        if len(path_parts) < 4:
            return JSONResponse({
                'success': False,
                'error': '无效的文件路径格式'
            }, status_code=400)
        
        file_type = path_parts[2]  # user_id/world_id/file_type/filename
        allowed_types = ['characters', 'locations', 'props', 'scripts']
        if file_type not in allowed_types:
            return JSONResponse({
                'success': False,
                'error': f'不支持的文件类型。允许的类型: {", ".join(allowed_types)}'
            }, status_code=400)
        
        # 构建完整文件路径
        from config.constant import FilePathConstants
        file_manager = FileManager()
        base_dir = file_manager.base_dir / FilePathConstants._SCRIPT_WRITER_USER_DATA_SUBDIR
        file_path = base_dir / relative_path
        
        # 检查文件是否存在
        if not os.path.exists(file_path):
            return JSONResponse({
                'success': False,
                'error': '文件不存在'
            }, status_code=404)
        
        # 读取文件内容，验证所属用户
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                file_data = json.load(f)
            
            # 验证文件所属用户（路径前缀已校验 user_id/world_id，此处额外校验文件内容中的 user_id）
            file_user_id = str(file_data.get('user_id', ''))
            request_user_id = str(user_id)
            
            if file_user_id and file_user_id != request_user_id:
                logger.warning(f'用户 {request_user_id} 尝试删除用户 {file_user_id} 的文件: {file_path}')
                return JSONResponse({
                    'success': False,
                    'error': '无权限删除此文件：文件不属于当前用户'
                }, status_code=403)
            # file_user_id 为空时，信任路径前缀校验（兼容旧文件未写入 user_id 的情况）
        except json.JSONDecodeError:
            logger.error(f'文件格式错误，无法验证所属用户: {file_path}')
            return JSONResponse({
                'success': False,
                'error': '文件格式错误'
            }, status_code=400)
        except KeyError:
            logger.warning(f'文件缺少 user_id 字段: {file_path}')
            # 如果文件中没有 user_id 字段，为安全起见拒绝删除
            return JSONResponse({
                'success': False,
                'error': '文件缺少所属用户信息，无法验证权限'
            }, status_code=400)
        
        # 删除文件
        os.remove(file_path)
        
        logger.info(f'暂存区文件删除成功: {file_path}')
        
        return JSONResponse({
            'success': True,
            'message': '文件删除成功'
        })
        
    except Exception as e:
        logger.error(f'暂存区文件删除失败: {str(e)}')
        return JSONResponse({
            'success': False,
            'error': f'删除失败: {str(e)}'
        }, status_code=500)


# ==================== 配置检查 API ====================
@router.get("/config/check")
async def check_configs(
    keys: str = QueryParam(..., description="配置键列表，逗号分隔，如 'llm.qwen.api_key,runninghub.api_key'"),
    authorization: Optional[str] = Header(None)
):
    """
    检查配置是否已配置（value 非空）

    用于前端判断某些功能是否可用（如 qwen 模型需要配置 api_key 才能选择）
    """
    # 验证token
    token = authorization.replace('Bearer ', '') if authorization else None
    if not token:
        return JSONResponse({"success": False, "error": "未授权"}, status_code=401)

    key_list = [k.strip() for k in keys.split(',')]
    results = {}

    for key in key_list:
        parts = key.split('.')
        if len(parts) >= 2:
            section = parts[0]
            sub_keys = parts[1:]
            value = get_dynamic_config_value(section, *sub_keys, default="")
            results[key] = bool(value and value.strip())
        else:
            results[key] = False

    return {"success": True, "results": results}


# ==================== 技能管理 API ====================

class SkillUpdateRequest(BaseModel):
    prompt_content: str
    display_name: Optional[str] = None
    description: Optional[str] = None
    auth_token: Optional[str] = None


@router.get('/skills')
@require_permission("skill:view")
async def list_skills(
    request: Request,
    user_id: int = QueryParam(..., description="用户ID"),
    auth_token: str = QueryParam("", description="认证token")
):
    """获取所有 skill 列表（含用户是否自定义标记）"""
    # 身份一致性校验：user_id 必须与登录身份一致（防跨用户枚举/读取他人自定义技能）
    claimed_error = check_claimed_user_id(user_id, get_auth_user_id(request))
    if claimed_error:
        return claimed_error
    try:
        # 加载所有 skill 元数据（从文件系统）
        loader = SkillLoader()
        all_metadata = loader.get_all_skills_metadata()

        # 获取用户已自定义的 skill 名称
        from model.skill_definitions import SkillDefinitionsModel
        custom_names = SkillDefinitionsModel.get_custom_skill_names(user_id)

        skills = []
        for skill_name, metadata in sorted(all_metadata.items()):
            # 获取文件大小
            skill_file = loader.skills_dir / skill_name / 'SKILL.md'
            file_size = skill_file.stat().st_size if skill_file.exists() else 0

            skills.append({
                'skill_name': skill_name,
                'display_name': metadata.get('name') or skill_name,
                'description': metadata.get('description', ''),
                'file_size': file_size,
                'has_custom': skill_name in custom_names,
            })

        return {"success": True, "skills": skills}
    except Exception as e:
        logger.error(f"获取技能列表失败: {e}", exc_info=True)
        return JSONResponse({"success": False, "error": str(e)}, status_code=500)


@router.get('/skills/{skill_name}')
@require_permission("skill:view")
async def get_skill_detail(
    request: Request,
    skill_name: str,
    user_id: int = QueryParam(..., description="用户ID"),
    auth_token: str = QueryParam("", description="认证token")
):
    """获取单个 skill 详情（优先返回用户自定义，回退文件系统）"""
    # 身份一致性校验：user_id 必须与登录身份一致（防跨用户读取他人自定义提示词）
    claimed_error = check_claimed_user_id(user_id, get_auth_user_id(request))
    if claimed_error:
        return claimed_error
    try:
        loader = SkillLoader(user_id=user_id)
        skill_data = loader.get_skill_full_content(skill_name)
        if not skill_data:
            return JSONResponse({"success": False, "error": f"技能不存在: {skill_name}"}, status_code=404)

        # 检查是否为用户自定义
        from model.skill_definitions import SkillDefinitionsModel
        user_skill = SkillDefinitionsModel.get_user_skill(user_id, skill_name)

        return {
            "success": True,
            "skill": {
                "skill_name": skill_name,
                "display_name": skill_data.get('name') or skill_name,
                "description": skill_data.get('description', ''),
                "prompt_content": skill_data.get('prompt', ''),
                "has_custom": user_skill is not None,
            }
        }
    except Exception as e:
        logger.error(f"获取技能详情失败: {e}", exc_info=True)
        return JSONResponse({"success": False, "error": str(e)}, status_code=500)


@router.put('/skills/{skill_name}')
@require_permission("skill:edit")
async def update_skill(
    request: Request,
    skill_name: str,
    update_req: SkillUpdateRequest,
    user_id: int = QueryParam(..., description="用户ID"),
):
    """保存用户自定义 skill prompt"""
    # 身份一致性校验：user_id 必须与登录身份一致（防跨用户覆盖他人技能提示词）
    claimed_error = check_claimed_user_id(user_id, get_auth_user_id(request))
    if claimed_error:
        return claimed_error
    try:
        # 验证 skill 是否存在（文件系统中）
        loader = SkillLoader()
        if skill_name not in loader.list_skills():
            return JSONResponse({"success": False, "error": f"技能不存在: {skill_name}"}, status_code=404)

        from model.skill_definitions import SkillDefinitionsModel

        # 获取元数据作为默认值
        metadata = loader.get_skill_metadata(skill_name) or {}
        display_name = update_req.display_name or metadata.get('name') or skill_name
        description = update_req.description or metadata.get('description', '')

        # 保存到数据库
        SkillDefinitionsModel.upsert_user_skill(
            user_id=user_id,
            skill_name=skill_name,
            prompt_content=update_req.prompt_content,
            display_name=display_name,
            description=description,
        )

        # 清除内存缓存（如果有全局单例）
        try:
            from script_writer_core.mcp_tool import get_skill_loader
            get_skill_loader().invalidate_cache(skill_name)
        except Exception:
            pass

        return {"success": True, "message": "技能已保存"}
    except Exception as e:
        logger.error(f"保存技能失败: {e}", exc_info=True)
        return JSONResponse({"success": False, "error": str(e)}, status_code=500)


@router.delete('/skills/{skill_name}')
@require_permission("skill:edit")
async def delete_skill(
    request: Request,
    skill_name: str,
    user_id: int = QueryParam(..., description="用户ID"),
    auth_token: str = QueryParam("", description="认证token")
):
    """删除用户自定义 skill，回退到默认"""
    # 身份一致性校验：user_id 必须与登录身份一致（防跨用户删除他人自定义技能）
    claimed_error = check_claimed_user_id(user_id, get_auth_user_id(request))
    if claimed_error:
        return claimed_error
    try:
        from model.skill_definitions import SkillDefinitionsModel
        deleted = SkillDefinitionsModel.delete_user_skill(user_id, skill_name)

        if deleted:
            # 清除内存缓存
            try:
                from script_writer_core.mcp_tool import get_skill_loader
                get_skill_loader().invalidate_cache(skill_name)
            except Exception:
                pass
            return {"success": True, "message": "已恢复默认配置"}
        else:
            return {"success": True, "message": "当前已是默认配置"}
    except Exception as e:
        logger.error(f"删除技能自定义失败: {e}", exc_info=True)
        return JSONResponse({"success": False, "error": str(e)}, status_code=500)


# ==================== 世界导出/导入 ====================

@router.get('/export-world')
@require_permission("script:list")
async def export_world(
    request: Request,
    user_id: str = QueryParam(...),
    world_id: str = QueryParam(...),
):
    """导出世界 5 类基础数据（世界/角色/场景/道具/剧本）及场景 3D 空间、图片音频为 zip 包"""
    # 属主断言：user_id 必须与登录身份一致，且对该世界有 VIEW 权限（防跨用户越权导出）
    auth_uid = get_auth_user_id(request)
    if auth_uid is not None and str(auth_uid) != str(user_id):
        return JSONResponse(status_code=403, content={'success': False, 'error': 'user_id 与登录用户不一致'})
    try:
        world_id_int, user_id_int = int(world_id), int(user_id)
    except (TypeError, ValueError):
        return JSONResponse({'success': False, 'error': 'user_id/world_id 格式错误'}, status_code=400)
    try:
        await asyncio.to_thread(ensure_world_access, world_id_int, user_id_int, Action.VIEW)
    except HTTPException as e:
        return JSONResponse({'success': False, 'error': e.detail}, status_code=e.status_code)

    zip_path = None
    try:
        zip_path = await asyncio.to_thread(
            file_manager.export_world, user_id, world_id,
        )
        filename = os.path.basename(zip_path)
        storage = get_file_storage(get_config())
        storage_key = storage.generate_key_with_datetime(filename)
        upload_result = await storage.upload_file(storage_key, zip_path, content_type='application/zip')
        if not upload_result.success:
            return JSONResponse({'success': False, 'error': upload_result.error or '上传导出文件失败'}, status_code=500)
        download_url = storage.get_download_url(upload_result.key, attname=filename)
        return JSONResponse({
            'success': True,
            'download_url': download_url,
            'filename': filename
        })
    except FileNotFoundError as e:
        return JSONResponse({'success': False, 'error': str(e)}, status_code=404)
    except Exception as e:
        logger.error(f'导出世界失败: {str(e)}', exc_info=True)
        return JSONResponse({'success': False, 'error': str(e)}, status_code=500)
    finally:
        if zip_path and os.path.exists(zip_path):
            try:
                os.remove(zip_path)
            except Exception:
                logger.warning(f'清理导出临时文件失败: {zip_path}', exc_info=True)


@router.get('/export-world-doc')
@require_permission("script:list")
async def export_world_doc(
    request: Request,
    user_id: str = QueryParam(...),
    world_id: str = QueryParam(...)
):
    """导出世界完整数据（大纲/剧本/角色/场景/道具 + 图片）为 Word 文档，上传到图床后返回下载链接"""
    # 属主断言：user_id 必须与登录身份一致，且对该世界有 VIEW 权限（与其他世界端点一致，防跨用户越权导出）
    auth_uid = get_auth_user_id(request)
    if auth_uid is not None and str(auth_uid) != str(user_id):
        return JSONResponse(status_code=403, content={'success': False, 'error': 'user_id 与登录用户不一致'})
    try:
        world_id_int, user_id_int = int(world_id), int(user_id)
    except (TypeError, ValueError):
        return JSONResponse({'success': False, 'error': 'user_id/world_id 格式错误'}, status_code=400)
    try:
        await asyncio.to_thread(ensure_world_access, world_id_int, user_id_int, Action.VIEW)
    except HTTPException as e:
        return JSONResponse({'success': False, 'error': e.detail}, status_code=e.status_code)

    doc_path = None
    try:
        doc_path = await asyncio.to_thread(file_manager.export_world_docx, user_id, world_id)
        filename = os.path.basename(doc_path)
        storage = get_file_storage(get_config())
        storage_key = storage.generate_key_with_datetime(filename)
        upload_result = await storage.upload_file(
            storage_key, doc_path,
            content_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document'
        )
        if not upload_result.success:
            return JSONResponse({'success': False, 'error': upload_result.error or '上传导出文件失败'}, status_code=500)
        download_url = storage.get_download_url(upload_result.key, attname=filename)
        return JSONResponse({
            'success': True,
            'download_url': download_url,
            'filename': filename
        })
    except FileNotFoundError as e:
        return JSONResponse({'success': False, 'error': str(e)}, status_code=404)
    except Exception as e:
        logger.error(f'导出世界 Word 文档失败: {str(e)}', exc_info=True)
        return JSONResponse({'success': False, 'error': str(e)}, status_code=500)
    finally:
        if doc_path and os.path.exists(doc_path):
            try:
                os.remove(doc_path)
            except Exception:
                logger.warning(f'清理导出临时文件失败: {doc_path}', exc_info=True)


@router.post('/import-world')
@require_permission("script:create")
async def import_world(
    request: Request,
    user_id: str = Form(...),
    world_id: str = Form(...),
    file: UploadFile = File(...)
):
    """从 zip 包导入世界数据（小文件兜底链路，已修复事件循环阻塞）"""
    # 属主断言：user_id 必须与登录身份一致（与 export-world 同族修复，防跨用户越权导入）
    auth_uid = get_auth_user_id(request)
    if auth_uid is None or str(auth_uid) != str(user_id):
        return JSONResponse(status_code=403, content={'success': False, 'error': 'user_id 与登录用户不一致'})
    tmp_path = None
    try:
        import tempfile as _tempfile
        suffix = '.zip'
        # 流式分块写临时文件，避免一次性 await file.read() 把整个 zip 读进内存
        with _tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp_path = tmp.name
            while True:
                chunk = await file.read(1024 * 1024)  # 1 MB / chunk
                if not chunk:
                    break
                tmp.write(chunk)

        try:
            # 解包是 CPU+磁盘密集型同步函数，必须丢线程池，否则阻塞事件循环
            result = await asyncio.to_thread(file_manager.import_world, user_id, world_id, tmp_path)
            return JSONResponse({
                'success': True,
                'message': f'导入完成: 剧本{result["scripts"]}个, 角色{result["characters"]}个, '
                           f'场景{result["locations"]}个, 道具{result["props"]}个, 图片{result["images"]}张',
                'result': result
            })
        finally:
            try:
                await asyncio.to_thread(os.unlink, tmp_path)
            except Exception:
                pass

    except Exception as e:
        logger.error(f'导入世界失败: {str(e)}')
        return JSONResponse({'success': False, 'error': str(e)}, status_code=500)


# ==================== 大世界文件：前端直传七牛 + 后端限速下载导入 ====================
#
# 设计目标：上传非常大的世界 zip 时不再卡死整个服务。
#   1) 浏览器 ──> POST /api/world-upload-token        颁发绑定 key 的短期上传 token
#   2) 浏览器 ──> 七牛上传域名（前端直传，带进度）     后端完全不接触大文件
#   3) 浏览器 ──> POST /api/import-world-from-cloud   提交 key，立即返回 job_id
#   4) 后端    ：asyncio.create_task 后台限速下载 zip → to_thread 解包
#   5) 浏览器 ──> GET  /api/world-import-status       轮询 job 进度
#
# job 状态落在共享文件 <项目根>/temp/world_import_jobs/<job_id>.json，而不是进程内存字典：
# gunicorn 多 worker 下，前端轮询请求会被分到任意 worker，内存字典只有创建 job 的那个 worker 能查到，
# 其他 worker 一律 404，前端就会误报"导入失败"（实际后台已导入成功）。
# 每个 job 只有创建它的后台协程一个写者；写入走 tmp + os.replace 原子替换，读者不会读到半截 JSON。
# 进程重启后 job 文件仍在（进行中的 job 不会续跑，前端拿到的是最后一次落盘的进度）。

_world_import_cleanup_started = False
_WORLD_IMPORT_ACTIVE_STATUSES = ('pending', 'downloading', 'unpacking')


def _world_import_jobs_dir() -> str:
    """job 状态文件目录（项目根 temp/world_import_jobs），与限速下载的 zip 临时文件同层"""
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(project_root, UploadPathConstants.TEMP_DIR, WORLD_IMPORT_JOB_DIR_NAME)


def _world_import_job_path(job_id: str) -> Optional[str]:
    """job_id 来自前端 query 参数，只接受 uuid，避免拼路径读到目录外的任意文件"""
    try:
        normalized = str(uuid.UUID(str(job_id)))
    except (ValueError, AttributeError, TypeError):
        return None
    return os.path.join(_world_import_jobs_dir(), f'{normalized}.json')


def _read_world_import_job_sync(path: str) -> Optional[Dict[str, Any]]:
    """同步读 job 文件。撞上原子替换瞬间可能读到不完整 JSON 或（Windows）PermissionError，短暂重试"""
    for attempt in range(WORLD_IMPORT_JOB_READ_RETRIES):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            if attempt == WORLD_IMPORT_JOB_READ_RETRIES - 1:
                return None
            time.sleep(WORLD_IMPORT_JOB_READ_RETRY_INTERVAL)
    return None


def _write_world_import_job_sync(path: str, job: Dict[str, Any]) -> None:
    """同步原子写：先写 .tmp 再 os.replace（Windows 上同样原子覆盖已存在的目标）"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f'{path}.tmp'
    with open(tmp_path, 'w', encoding='utf-8') as f:
        json.dump(job, f, ensure_ascii=False)
    os.replace(tmp_path, path)


def _list_world_import_jobs_sync() -> List[Dict[str, Any]]:
    """扫描目录读取全部 job（文件数受 TTL 清理约束，量很小）"""
    jobs_dir = _world_import_jobs_dir()
    if not os.path.isdir(jobs_dir):
        return []
    jobs = []
    for name in os.listdir(jobs_dir):
        if not name.endswith('.json'):
            continue
        job = _read_world_import_job_sync(os.path.join(jobs_dir, name))
        if job is not None:
            jobs.append(job)
    return jobs


def _cleanup_expired_world_import_jobs_sync() -> int:
    """删除 mtime 超过 TTL 的 job 文件及写入中断残留的 .tmp，返回删除数"""
    jobs_dir = _world_import_jobs_dir()
    if not os.path.isdir(jobs_dir):
        return 0
    now = time.time()
    removed = 0
    for name in os.listdir(jobs_dir):
        if not (name.endswith('.json') or name.endswith('.json.tmp')):
            continue
        path = os.path.join(jobs_dir, name)
        try:
            if now - os.path.getmtime(path) > WORLD_IMPORT_JOB_TTL:
                os.remove(path)
                removed += 1
        except FileNotFoundError:
            # 其他 worker 的清理协程抢先删掉了
            continue
        except OSError:
            logger.warning(f'[world_import] 清理 job 文件失败: {path}', exc_info=True)
    return removed


async def _ensure_world_import_cleanup_task():
    """惰性启动 job 清理协程（本进程首次创建任务时起，周期淘汰 TTL 过期 job 文件）"""
    global _world_import_cleanup_started
    if _world_import_cleanup_started:
        return
    _world_import_cleanup_started = True
    asyncio.create_task(_world_import_jobs_cleanup_loop())


async def _world_import_jobs_cleanup_loop():
    """周期清理超过 WORLD_IMPORT_JOB_TTL 的 job 文件，防止目录无限增长"""
    while True:
        try:
            await asyncio.sleep(WORLD_IMPORT_JOB_CLEANUP_INTERVAL)
            removed = await asyncio.to_thread(_cleanup_expired_world_import_jobs_sync)
            if removed:
                logger.info(f'[world_import] 清理过期 job: {removed} 个')
        except asyncio.CancelledError:
            break
        except Exception:
            logger.exception('[world_import] cleanup loop error')


async def _get_world_import_job(job_id: str) -> Optional[Dict[str, Any]]:
    """读取 job 快照；job_id 非法或文件不存在返回 None"""
    path = _world_import_job_path(job_id)
    if path is None:
        return None
    return await asyncio.to_thread(_read_world_import_job_sync, path)


async def _create_world_import_job(job_id: str, job: Dict[str, Any]) -> None:
    """落盘新 job（job_id 由服务端 uuid4 生成）"""
    path = _world_import_job_path(job_id)
    if path is None:
        raise ValueError(f'invalid world import job_id: {job_id}')
    await asyncio.to_thread(_write_world_import_job_sync, path, job)


async def _set_world_import_job(job_id: str, **fields):
    """更新 job 字段。job 文件已被清理时静默跳过"""
    path = _world_import_job_path(job_id)
    if path is None:
        return

    def _update():
        job = _read_world_import_job_sync(path)
        if job is None:
            return
        job.update(fields)
        job['updated_at'] = time.time()
        _write_world_import_job_sync(path, job)

    await asyncio.to_thread(_update)


async def _count_active_world_import_jobs() -> int:
    """统计处于 pending/downloading/unpacking 的 job 数（跨 worker）。

    超过 TTL 未更新的 job 视为宿主进程已死的僵尸，不再占用并发名额。
    """
    jobs = await asyncio.to_thread(_list_world_import_jobs_sync)
    now = time.time()
    return sum(
        1 for j in jobs
        if j.get('status') in _WORLD_IMPORT_ACTIVE_STATUSES
        and now - j.get('updated_at', j.get('started_at', now)) <= WORLD_IMPORT_JOB_TTL
    )


async def _download_world_zip_with_rate_limit(
    download_url: str,
    job_id: str,
    total_size_hint: Optional[int] = None
) -> str:
    """
    流式下载世界 zip 到临时文件，并按 WORLD_IMPORT_DOWNLOAD_RATE_BPS 限速。

    - httpx.AsyncClient 流式下载，逐 chunk 写盘，避免内存峰值。
    - 每个 chunk 后 await asyncio.sleep() 控速，避免打满出口带宽。
    - 整体用 asyncio.wait_for(timeout) 保护，遵守超时红线。
    - try/finally 清理临时文件。
    """
    import tempfile as _tempfile
    from config.constant import (
        WORLD_IMPORT_DOWNLOAD_RATE_BPS,
        WORLD_IMPORT_DOWNLOAD_CHUNK_BYTES,
        WORLD_IMPORT_DOWNLOAD_TIMEOUT,
        WORLD_IMPORT_PROGRESS_STEP,
        UploadPathConstants,
    )
    import httpx

    # 确保 temp 目录存在
    tmp_root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), UploadPathConstants.TEMP_DIR)
    os.makedirs(tmp_root, exist_ok=True)

    tmp_path: Optional[str] = None

    async def _do_download():
        nonlocal tmp_path
        with _tempfile.NamedTemporaryFile(delete=False, suffix='.zip', dir=tmp_root) as tmp:
            tmp_path = tmp.name
            received = 0
            last_reported_step = 0
            rate_bps = WORLD_IMPORT_DOWNLOAD_RATE_BPS
            chunk_bytes = WORLD_IMPORT_DOWNLOAD_CHUNK_BYTES
            async with httpx.AsyncClient(timeout=httpx.Timeout(WORLD_IMPORT_DOWNLOAD_TIMEOUT, connect=30.0)) as client:
                async with client.stream('GET', download_url) as response:
                    response.raise_for_status()
                    if total_size_hint is None:
                        # 尝试从 Content-Length 推断
                        cl = response.headers.get('content-length')
                        if cl:
                            try:
                                total_size_hint_inner = int(cl)
                            except ValueError:
                                total_size_hint_inner = 0
                        else:
                            total_size_hint_inner = 0
                    else:
                        total_size_hint_inner = total_size_hint

                    async for chunk in response.aiter_bytes(chunk_size=chunk_bytes):
                        tmp.write(chunk)
                        received += len(chunk)
                        # 限速：按本 chunk 字节数计算应睡眠时间，平滑出口速率
                        if rate_bps and rate_bps > 0:
                            await asyncio.sleep(len(chunk) / rate_bps)
                        # 进度上报（按 5% 粒度，避免高频写字典）
                        if total_size_hint_inner > 0:
                            pct = int(received * 100 / total_size_hint_inner)
                            if pct >= last_reported_step + WORLD_IMPORT_PROGRESS_STEP:
                                last_reported_step = pct
                                await _set_world_import_job(
                                    job_id,
                                    status='downloading',
                                    stage='downloading',
                                    progress=min(pct, 99),
                                    received_bytes=received,
                                    total_bytes=total_size_hint_inner,
                                )
            # 下载完成
            await _set_world_import_job(
                job_id,
                stage='downloading',
                progress=99,
                received_bytes=received,
            )
            return tmp_path

    try:
        # 超时红线：所有流式操作必须受 wait_for 保护
        return await asyncio.wait_for(_do_download(), timeout=WORLD_IMPORT_DOWNLOAD_TIMEOUT)
    except Exception:
        # 失败时清理半成品临时文件
        if tmp_path:
            try:
                await asyncio.to_thread(os.unlink, tmp_path)
            except Exception:
                pass
        raise


async def _run_world_import_job(job_id: str, download_url: str, user_id: str, world_id: str):
    """后台协程：限速下载 zip → 线程池解包 → 更新 job 状态"""
    tmp_path: Optional[str] = None
    try:
        await _set_world_import_job(job_id, status='downloading', stage='downloading', progress=0)
        tmp_path = await _download_world_zip_with_rate_limit(download_url, job_id)

        await _set_world_import_job(job_id, status='unpacking', stage='unpacking', progress=99)
        # 解包是同步 CPU/磁盘密集型，丢线程池避免阻塞事件循环
        result = await asyncio.to_thread(file_manager.import_world, user_id, world_id, tmp_path)

        await _set_world_import_job(
            job_id,
            status='done',
            stage='done',
            progress=100,
            result=result,
            message=f'导入完成: 剧本{result["scripts"]}个, 角色{result["characters"]}个, '
                    f'场景{result["locations"]}个, 道具{result["props"]}个, 图片{result["images"]}张',
        )
    except asyncio.TimeoutError:
        logger.error(f'[world_import] job {job_id} 下载超时')
        await _set_world_import_job(job_id, status='failed', stage='failed', error='下载超时')
    except Exception as e:
        logger.error(f'[world_import] job {job_id} 失败: {e}', exc_info=True)
        await _set_world_import_job(job_id, status='failed', stage='failed', error=str(e))
    finally:
        if tmp_path:
            try:
                await asyncio.to_thread(os.unlink, tmp_path)
            except Exception:
                pass


@router.post('/world-upload-token')
@require_permission("script:create")
async def world_upload_token(
    request: Request,
    world_id: str = Form(...),
    filename: str = Form(...),
    size: Optional[int] = Form(None),
):
    """
    颁发前端直传七牛的上传 token。

    前端拿到 {upload_url, token, key} 后，用 XHR 直接 POST 到七牛上传域名，
    不再经后端转发大文件，彻底释放后端带宽与事件循环。
    """
    from config.constant import (
        QINIU_UPLOAD_REGION_URL,
        QINIU_DIRECT_UPLOAD_TOKEN_EXPIRES,
        WORLD_IMPORT_KEY_PREFIX,
    )
    try:
        storage = get_file_storage(get_config())
        if not hasattr(storage, 'get_upload_token'):
            return JSONResponse(
                {'success': False, 'error': '当前存储后端不支持前端直传'},
                status_code=500,
            )

        # 生成绑定 key：world_import/<datetime>/<unique>.zip
        base_key = storage.generate_key_with_datetime(filename)
        key = f"{WORLD_IMPORT_KEY_PREFIX}/{base_key}"
        token = storage.get_upload_token(
            key=key,
            expires=QINIU_DIRECT_UPLOAD_TOKEN_EXPIRES,
            policy={'fileType': 0},  # 0=标准存储
        )
        return JSONResponse({
            'success': True,
            'upload_url': QINIU_UPLOAD_REGION_URL,
            'token': token,
            'key': key,
            'expires': QINIU_DIRECT_UPLOAD_TOKEN_EXPIRES,
        })
    except Exception as e:
        logger.error(f'颁发世界上传 token 失败: {e}', exc_info=True)
        return JSONResponse({'success': False, 'error': str(e)}, status_code=500)


@router.post('/import-world-from-cloud')
@require_permission("script:create")
async def import_world_from_cloud(
    request: Request,
    user_id: str = Form(...),
    world_id: str = Form(...),
    key: str = Form(...),
):
    """
    基于七牛云 key 触发大世界导入（异步后台任务）。

    立即返回 job_id，前端轮询 /api/world-import-status 获取进度。
    """
    # 属主断言：user_id 必须与登录身份一致（防跨用户越权导入）
    auth_uid = get_auth_user_id(request)
    if auth_uid is None or str(auth_uid) != str(user_id):
        return JSONResponse(status_code=403, content={'success': False, 'error': 'user_id 与登录用户不一致'})
    # key 仅接受世界导入前缀，防止对共享 bucket 内任意对象签发下载 URL 并导入
    if not key.startswith(f"{WORLD_IMPORT_KEY_PREFIX}/"):
        return JSONResponse({'success': False, 'error': '非法的导入 key'}, status_code=400)
    from config.constant import WORLD_IMPORT_JOB_MAX_CONCURRENT
    try:
        # 并发上限保护
        active = await _count_active_world_import_jobs()
        if active >= WORLD_IMPORT_JOB_MAX_CONCURRENT:
            return JSONResponse(
                {'success': False, 'error': f'当前已有 {active} 个导入任务在进行，请稍后再试'},
                status_code=429,
            )

        storage = get_file_storage(get_config())
        # 生成临时私有下载 URL（短期过期，不泄露）
        download_url = storage.get_download_url(key)

        job_id = str(uuid.uuid4())
        now = time.time()
        await _create_world_import_job(job_id, {
            'status': 'pending',
            'stage': 'pending',
            'progress': 0,
            'message': '任务已创建',
            'result': None,
            'error': None,
            'started_at': now,
            'updated_at': now,
            'user_id': user_id,
            'world_id': world_id,
        })

        await _ensure_world_import_cleanup_task()
        # 后台执行，不阻塞响应
        asyncio.create_task(_run_world_import_job(job_id, download_url, user_id, world_id))

        return JSONResponse({'success': True, 'job_id': job_id})
    except Exception as e:
        logger.error(f'创建云端世界导入任务失败: {e}', exc_info=True)
        return JSONResponse({'success': False, 'error': str(e)}, status_code=500)


@router.get('/world-import-status')
@require_permission("script:create")
async def world_import_status(
    request: Request,
    job_id: str = QueryParam(...),
):
    """查询世界导入任务进度（前端轮询）。job 文件跨 worker 共享，任一 worker 都能应答"""
    job = await _get_world_import_job(job_id)
    if not job:
        return JSONResponse(
            {'success': False, 'error': '任务不存在或已过期，请重试'},
            status_code=404,
        )
    # 返回快照，不暴露内部字段
    return JSONResponse({
        'success': True,
        'job_id': job_id,
        'status': job.get('status'),
        'stage': job.get('stage'),
        'progress': job.get('progress', 0),
        'message': job.get('message'),
        'result': job.get('result'),
        'error': job.get('error'),
    })
