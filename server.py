from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Query, Request, Header
from fastapi.responses import JSONResponse, StreamingResponse, FileResponse, RedirectResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
import uvicorn
import httpx
from anyio import open_file
import asyncio
import uuid
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
import math
import os
import time
import logging
import traceback
import shutil
import subprocess
import sys
import tempfile
import hashlib
import re
import socket
import ssl
import ipaddress
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import List, Optional, Any, Dict
from urllib.parse import quote, unquote, urlparse
from pydantic import BaseModel

logger = logging.getLogger(__name__)
from api.clients.runninghub_client import RunningHubClient, TaskStatus, run_ai_app_task
from config.config_util import resolve_bin_path
from config.version import get_app_version
from perseids_server.client import make_perseids_request, get_device_uuid, async_make_perseids_request, async_call_external_auth_server
from model import AIToolsModel, VideoWorkflowModel,TasksModel, AIAudioModel, PaymentOrdersModel, ComposeJobModel
from model.video_workflow import compute_content_hash, content_hashes_for_cas
from model.ai_tools_log import AIToolsLogModel
from model.users import UsersModel
from model.user_tokens import UserTokensModel
from model.world import WorldModel
from model.character import CharacterModel
from services.character_appearance_anchor_service import schedule_anchor_refresh
from model.model import ModelModel
from model.vendor_model import VendorModelModel
from model.location import LocationModel
from model.script import ScriptModel
from model.props import PropsModel
from model.storyboard import StoryboardModel
from model.computing_power import ComputingPowerModel
import uuid
from PIL import Image
from llm.llm_client_factory import normalize_model_selection_refs, resolve_composite_model_ref
from task.scheduler import init_scheduler
from model.migration import run_migrations, get_alembic_config
from config.unified_config import (
    UnifiedConfigRegistry,
    get_implementation_id,
    get_implementation_name,
    validate_video_enhance_params,
)
from config.constant import (
    TaskTypeRegistry,
    TaskCategory,
    TaskTypeId,
    AUTH_COOKIE_MAX_AGE_SECONDS,
    TASK_TYPE_GENERATE_VIDEO, 
    TASK_TYPE_GENERATE_AUDIO, 
    TASK_TYPE_COMPOSE_JOB,
    ComposeJobStatus,
    ComposeJobConstants,
    RECHARGE_PACKAGES,
    Commission,
    VIDEO_MODEL_DURATION_OPTIONS,
    AI_TOOL_STATUS_PENDING,
    AI_TOOL_STATUS_PROCESSING,
    AI_TOOL_STATUS_COMPLETED,
    AI_TOOL_STATUS_FAILED,
    AI_TOOL_STATUS_WAITING_PARAM_PREPARE,
    AI_TOOL_STATUS_SYNC_QUEUED,
    AI_TOOL_STATUS_DOWNLOADING,
    AI_TOOL_STATUS_CANCELLED,
    AI_TOOL_CANCELLABLE_STATUSES,
    AI_TOOL_ACTIVE_STATUSES,
    IMAGE_EDIT_MAX_REFERENCE_IMAGES,
    TASK_STATUS_CANCELLED,
    TASK_STATUS_FAILED,
    TASK_STATUS_QUEUED,
    AI_AUDIO_STATUS_PENDING,
    AI_AUDIO_STATUS_COMPLETED,
    AI_AUDIO_STATUS_FAILED,
    TASK_STATUS_QUEUED,
    GRID_SIZE_2X2,
    GRID_SIZE_3X3,
    GRID_VALID_SIZES,
    GRID_DEFAULT_SIZE_BY_TYPE,
    GRID_LOCK_TIMEOUT_SECONDS,
    GRID_IMAGE_DOWNLOAD_TIMEOUT,
    FilePathConstants,
    UploadPathConstants,
    ProxyFetchSafetyConstants,
    JIANYING_RATIO_RESOLUTION,
    JIANYING_DEFAULT_RATIO,
    IMAGE_MODE_EXTRA_CONFIG_KEY,
    VIDEO_RESOLUTION_EXTRA_CONFIG_KEY,
    ASSET_LIST_MAX_PAGE_SIZE,
    ASSET_LIST_DB_QUERY_TIMEOUT,
    ASSET_MUTATION_DB_TIMEOUT,
    ASSET_STAGING_IO_TIMEOUT,
    EDITOR_CHAT_READ_IO_TIMEOUT,
    EDITOR_CHAT_WRITE_IO_TIMEOUT,
    AIGC_MARK_TIMEOUT_SECONDS,
    BrandingConstants,
    MediaUploadSafetyConstants,
    UPLOAD_MAX_VIDEO_DURATION_SECONDS_DEFAULT,
    SMART_INSERT_SHOT_TIMEOUT,
    SMART_INSERT_SHOT_DEFAULT_MODEL,
    ScriptSplitConstants,
    ScriptSplitQcConstants,
    StoryboardAgentCommandConstants,
    DS_ENV_FIT_DEFAULT_GROUND,
    DS_ENV_FIT_DEFAULT_HORIZON,
    DS_ENV_FIT_DEFAULT_SCALE,
    FaceMaskPromptConstants,
    VIDEO_ENHANCE_MIN_DURATION_SECONDS,
    VIDEO_ENHANCE_MAX_DURATION_SECONDS,
    VIDEO_ENHANCE_PROBE_TIMEOUT_SECONDS,
    VIDEO_CHAR_REPLACE_MIN_DURATION_SECONDS,
    VIDEO_CHAR_REPLACE_MAX_DURATION_SECONDS,
    VIDEO_CHAR_REPLACE_DEFAULT_SUBJECT,
    VIDEO_CHAR_REPLACE_MAX_REF_IMAGES,
    WORKFLOW_DIRECT_UPLOAD_CONFIRM_TIMEOUT,
    WORKFLOW_DIRECT_DOWNLOAD_HTTP_TIMEOUT,
    QINIU_DIRECT_UPLOAD_TOKEN_EXPIRES,
    WechatOpenidRelayConstants,
)
from api.auth_identity import normalize_authorization_token, resolve_authorization_user_id
from perseids_server.utils.auth_identity import (
    get_auth_user_id,
    ensure_owner,
    check_claimed_user_id,
)
from utils.wechat_pay_util import WechatPayUtil
from utils.project_path import (
    get_upload_dir, get_upload_subdir, get_upload_temp_dir,
    generate_upload_filename, build_upload_url, resolve_upload_url_to_local_path,
    is_configured_site_url,
)
from config.constant import Edition, Action, StoryType
from config.media_file_policy import MediaFilePolicy
from model.media_file_mapping import MediaFileEntity
from script_writer_core.image_grid_splitter import ImageGridSplitter
from script_writer_core.digital_human_tts_tools import H3_LOCKED_PROMPT_MAX_CHARS
from utils.image_grid_merger import ImageGridMerger
from utils.media_mapping_util import (
    dedupe_site_upload_image_urls,
    normalize_site_upload_image_url,
    register_direct_uploaded_mapping,
    register_uploaded_file_mapping,
    upload_local_path,
)
from utils.sentry_util import SentryUtil
from utils.log_sanitizer import mask_email, mask_identifier, mask_phone
from utils import file_lock
from utils.computing_power import (
    build_context_from_task_record,
    build_image_task_billing_context,
    get_implementation_for_user,
    resolve_video_edit_billing_duration,
    BILLING_DURATION_SOURCE_REFERENCE_VIDEO,
)
from utils.video_resolution import validate_video_resolution
from utils.aigc_marking import ensure_marked
from utils.content_moderation_error import is_content_moderation_user_message
from utils.resource_access import (
    get_user_id_from_header,
    http_exception_message,
    check_resource_permission,
    ensure_resource_access,
    ensure_world_access,
    ensure_world_owner_or_admin,
    is_admin_user,
    resolve_authenticated_user_id,
    enforce_x_user_id_consistency,
    decide_auth_cookie_renewal,
    get_auth_cookie_name,
)
from utils.media_upload import (
    UploadValidationError,
    check_media_magic,
    max_upload_size_for_ext,
    normalize_uploaded_image_file,
    resolve_media_extension,
    resolve_upload_limit_bytes,
    resolve_upload_limit_bytes_for_ext,
    resolve_upload_limit_mb,
    save_upload_chunked,
)
from services.asset_library import (
    attach_usage,
    delete_staging_asset,
    owner_user_id_matches,
    ASSET_TYPE_CHARACTERS,
    ASSET_TYPE_LOCATIONS,
    ASSET_TYPE_PROPS,
    ASSET_TYPE_SCRIPTS,
)
from services.media_generation_preference_service import (
    MediaGenerationPreferenceError,
    MediaGenerationPreferenceService,
)
from services.director_stage_env_fit import fit_environment_from_image
from services.timeline_video_service import (
    render_timeline_video,
    create_timeline_export_job,
    get_timeline_export_job,
    update_timeline_export_job,
    cleanup_job_tmp_dir,
    has_active_job_for_user,
)
from services.storyboard_export_service import upload_local_file_to_cdn
from services.storyboard_camera_chat import parse_camera_instruction
from services.storyboard_spatial.three_code import (
    cleared_world_fields,
    normalize_three_scene_code,
    unify_code_newlines,
)
from config.constant import (
    GLB_ANCHOR_GENERATE_API_TIMEOUT,
    LOCATION_WORLD_ADJUST_MAX_CODE_CHARS,
    LOCATION_WORLD_ADJUST_TOTAL_TIMEOUT,
    LOCATION_WORLD_GEN_TOTAL_TIMEOUT,
)
# 场景 3D 世界生成（商业实现）已迁 enterprise 包，经门面 Provider 委托；
# 错误类是跨边界公共契约，留守主仓。
from services.storyboard_spatial.exceptions import LocationWorldGenerateError
from services.storyboard_spatial.location_world_adjust_chat import (
    parse_world_adjust_instruction,
)
from services.storyboard_spatial import (
    build_model_hint,
    generate_location_world,
    is_auto_generate_world_inflight,
    persist_generated_world,
    schedule_auto_generate_photo_top_view,
    schedule_auto_generate_scene_wide,
    schedule_auto_generate_world,
)
from services.video_frame_extract_service import (
    FrameExtractError,
    extract_first_frame,
    extract_frame_at,
    extract_keyframe_candidates,
    extract_last_frame,
    probe_stream_duration,
)
from services.video_script_extract_service import (
    create_extract_task,
    get_extract_task,
)
from config.constant import (
    VideoScriptExtractConstants,
    MediaGenerationType, MediaGenerationMode, PERSEIDS_ERR_INVALID_AUTH_TOKEN,
    DIGITAL_HUMAN_SEGMENT_MAX_TOTAL_SECONDS,
    DIGITAL_HUMAN_H3_MAX_DURATION_SECONDS,
    SEEDANCE_HUMAN_ASSET_MODE_FACE_MASK,
    TimelineVideoExportConstants,
    CHARACTER_VOICE_MAX_DURATION,
)
from perseids_server.utils.permission import require_permission
from api.admin import router as admin_router
from api.admin_comfyui_instance_pool import router as admin_comfyui_instance_pool_router
from api.system import router as system_router
from api.user import apply_nickname_change

# 向后兼容别名（已有代码可直接使用 _前缀 名称）
_get_user_id_from_header = get_user_id_from_header
_check_resource_permission = check_resource_permission
_ensure_resource_access = ensure_resource_access
_ensure_world_access = ensure_world_access


# _get_user_id_from_header / _check_resource_permission /
# _ensure_resource_access / _ensure_world_access
# 已迁移至 utils/resource_access.py，上方通过别名保持向后兼容


def _asset_not_owner_response(message: str) -> JSONResponse:
    return JSONResponse(
        status_code=403,
        content={'code': -1, 'message': message, 'data': None}
    )


def _http_exception_response(exc: HTTPException) -> JSONResponse:
    """权限等 HTTPException 收成 {code, message, detail}，与本接口成功体同形。

    直接 raise 时 FastAPI 只回 detail，剧本页只读 message 就会显示「未知错误」。
    """
    message = http_exception_message(exc.detail)
    return JSONResponse(
        status_code=exc.status_code,
        content={
            'code': -1,
            'success': False,
            'message': message,
            'detail': message,
            'data': None,
        },
    )


async def _maybe_delete_staging_asset(
    also_delete_staging: bool,
    asset_type: str,
    key: Optional[str],
    user_id: int,
    world_id: Any,
) -> bool:
    if not also_delete_staging or not key:
        return False
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(
                delete_staging_asset,
                asset_type,
                str(key),
                str(user_id),
                str(world_id),
            ),
            timeout=ASSET_STAGING_IO_TIMEOUT,
        )
    except Exception as e:
        logger.warning(f"Staging delete skipped for {asset_type} key={key}: {e}")
        return False


def _write_and_validate_image(content: bytes, save_path: str):
    """写入图片文件并用 PIL 验证完整性（同步函数，需在线程池中调用）"""
    import tempfile
    tmp_fd, tmp_path = tempfile.mkstemp(dir=os.path.dirname(save_path), suffix='.tmp')
    try:
        with os.fdopen(tmp_fd, 'wb') as f:
            f.write(content)
        from PIL import Image
        with Image.open(tmp_path) as img:
            img.load()
        os.replace(tmp_path, save_path)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


def _sync_write_file(file_path: str, content: bytes):
    """同步写入文件（需在线程池中调用）"""
    with open(file_path, 'wb') as f:
        f.write(content)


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


def _generation_snapshot_extra_config(
    raw_snapshot: Optional[str],
    *,
    task_id: int,
    media_type: str,
    mode: str,
    extra_config: Optional[str] = None,
    image_mode: Optional[str] = None,
    has_reference_audio_video: bool = False,
) -> str:
    """校验快照与最终 task_id，并合并到 ai_tools.extra_config。"""
    base: dict = {}
    if extra_config:
        try:
            parsed_extra = json.loads(extra_config)
            if isinstance(parsed_extra, dict):
                base.update(parsed_extra)
            else:
                raise HTTPException(status_code=400, detail="extra_config 必须是 JSON 对象")
        except (TypeError, json.JSONDecodeError):
            raise HTTPException(status_code=400, detail="extra_config 必须是 JSON 对象")

    snapshot = None
    if raw_snapshot:
        try:
            snapshot = json.loads(raw_snapshot) if isinstance(raw_snapshot, str) else raw_snapshot
        except (TypeError, json.JSONDecodeError):
            raise HTTPException(status_code=400, detail="generation_snapshot 必须是 JSON 对象")
        if not isinstance(snapshot, dict):
            raise HTTPException(status_code=400, detail="generation_snapshot 必须是 JSON 对象")
    try:
        # 直接生成 API 要求请求显式传入 task_id：允许内部/专用 hidden 模型
        # （如 qwen-multi-angle 多角度编辑）。hidden 仅约束「用户偏好/默认模型」
        # 选择器，不禁止带明确 task_id 的新任务。disabled 模型仍拒绝。
        # 已持久化 snapshot 的重试路径同样走这里，expected_model_key 继续防漂移。
        config = MediaGenerationPreferenceService.validate_model(
            task_id,
            media_type,
            mode,
            image_mode=image_mode,
            has_reference_audio_video=has_reference_audio_video,
            allow_hidden=True,
            expected_model_key=(snapshot or {}).get('model_key'),
        )
    except MediaGenerationPreferenceError as exc:
        raise HTTPException(status_code=400, detail=exc.to_dict())

    snapshot_mismatch = False
    if snapshot:
        try:
            snapshot_mismatch = int(snapshot.get('task_id', -1)) != int(task_id)
        except (TypeError, ValueError):
            snapshot_mismatch = True
        snapshot_mismatch = snapshot_mismatch or (
            snapshot.get('media_type') not in (None, media_type)
            or snapshot.get('mode') not in (None, mode)
        )
    if snapshot_mismatch:
        raise HTTPException(
            status_code=409,
            detail={
                'code': 'SNAPSHOT_MISMATCH',
                'message': '任务快照与最终生成参数不一致',
            },
        )
    if snapshot is None:
        snapshot = {
            'schema_version': 1,
            'surface': 'direct_api',
            'media_type': media_type,
            'mode': mode,
            'model_source': 'request',
            'task_id': int(task_id),
            'model_key': config.key,
            'model_name': config.name,
        }
    base['generation_snapshot'] = snapshot
    return json.dumps(base, ensure_ascii=False)


async def _validate_image_size(file: UploadFile, max_size_bytes: int = None) -> tuple[bool, str]:
    """
    验证上传图片文件大小与格式

    角色/场景/道具等资产参考图的 12 处落盘点均以本函数为唯一校验入口，
    在此统一收口：大小上限 + 扩展名白名单 + 魔数校验。

    Args:
        file: 上传的文件对象
        max_size_bytes: 最大文件大小（字节），默认使用全局配置

    Returns:
        (是否有效, 错误消息)
    """
    if not file or not file.filename:
        return True, ""

    if max_size_bytes is None:
        # 统一口径：动态配置 upload.max_image_size_mb 与安全硬上限取小，
        # 与 /api/system/server-config 下发给前端的生效值同源
        max_size_bytes = await asyncio.to_thread(
            resolve_upload_limit_bytes, 'image', get_dynamic_config_value
        )

    # 读取文件内容获取大小
    content = await file.read()
    file_size = len(content)

    # 重置文件指针以便后续读取
    await file.seek(0)

    if file_size > max_size_bytes:
        max_size_mb = max_size_bytes / (1024 * 1024)
        return False, f"图片文件大小不能超过{max_size_mb:.0f}MB"

    # 扩展名白名单 + 魔数校验（docs/security/upload_security.md：/upload/ 由
    # StaticFiles 直接对外提供，.html/.svg 落盘即同域存储型 XSS）。
    # tif/tiff 放行后仍由各调用点走落盘后 PNG 归一化。
    try:
        ext = resolve_media_extension(file.filename)
    except UploadValidationError as e:
        return False, str(e)
    if not check_media_magic(ext, content[:MediaUploadSafetyConstants.MAGIC_SCAN_BYTES]):
        return False, f"文件内容与 {ext} 格式不符（魔数校验失败），请勿伪造文件扩展名"
    return True, ""


APP_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = get_upload_dir()
# 全局开关：是否启用认证和算力校验。设为 False 可跳过认证和扣费（开发/测试用）。
CHECK_AUTH_TOKEN = True

# 前端静态资源版本号 - 直接使用 pyproject.toml 中的版本号（如 1.9.2）
# 上线时更新 pyproject.toml 中的 version 即可使浏览器缓存失效
STATIC_VERSION = get_app_version()

# 缓存已处理的 HTML 内容，避免每次请求都重新处理
_PROCESSED_HTML_CACHE = {}

# 静态文件内容指纹缓存：path -> (mtime, md5 前 8 位)
# 用于 ?v= 缓存参数按文件内容自动失效（2026-11-12）：版本号（如 2.6.0）整个
# 版本周期不变，部署新前端代码后浏览器仍命中旧缓存（前端修复"看不到"的事故
# 反复发生）。指纹随文件 mtime 变化重算——文件变 → URL 变 → 浏览器自动拉新。
_static_fingerprint_cache = {}


def _static_file_fingerprint(url_path: str) -> str:
    """静态文件内容指纹（md5 前 8 位），mtime 未变时走缓存"""
    path = os.path.join(static_dir, url_path.lstrip('/').replace('/', os.sep))
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return 'nofile'
    cached = _static_fingerprint_cache.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        with open(path, 'rb') as f:
            digest = hashlib.md5(f.read()).hexdigest()[:8]
    except OSError:
        return 'nofile'
    _static_fingerprint_cache[path] = (mtime, digest)
    # 文件被更新（热部署场景）：清空 HTML 处理缓存，让页面里的指纹 URL 同步刷新
    # （否则 _PROCESSED_HTML_CACHE 里的旧 URL 会让指纹机制在"只覆盖文件不重启"时失效）
    _PROCESSED_HTML_CACHE.clear()
    return digest


def _get_processed_html(file_path: str) -> bytes:
    """
    获取处理后的 HTML 内容，带版本号的 js/css 引用。
    当启用 cache_bust 时，结果会被缓存以提高性能。
    当禁用 cache_bust（开发模式）时，不缓存以便实时看到文件修改。
    """
    # 禁用 cache_bust 时，不使用缓存，以便在开发中实时看到文件变更
    if CACHE_BUST_ENABLED and file_path in _PROCESSED_HTML_CACHE:
        return _PROCESSED_HTML_CACHE[file_path]

    with open(file_path, 'r', encoding='utf-8') as f:
        content = f.read()

    # 始终将 HTML 中显式书写的 __VERSION__ 占位符替换为真实版本号（来自 pyproject.toml）
    # 无论是否开启 cache_bust 都必须解析，否则在开发模式（cache_bust 关闭）下
    # 会原样输出 "?v=__VERSION__" 这样的占位字符串
    if "__VERSION__" in content:
        content = content.replace("__VERSION__", STATIC_VERSION)

    # 缓存指纹升级：js/css 的 ?v= 参数在版本号后追加文件内容指纹（md5 前 8 位），
    # 部署新前端代码后 URL 自动变化，浏览器拉新文件（不再依赖手动改版本号/强刷）
    content = re.sub(
        r'(/(?:js|i18n|css)/[^\s"\']+?\.(?:js|css))\?v=' + re.escape(STATIC_VERSION),
        lambda m: f"{m.group(1)}?v={STATIC_VERSION}.{_static_file_fingerprint(m.group(1))}",
        content,
    )

    # ===== 品牌定制 SSR 注入（通过 services.branding 门面，与 __VERSION__ 同机制，进缓存）=====
    # 安全说明：品牌配置读取走 Provider 门面。社区版 Provider 永远返回默认值（智剧通），
    # **不读取任何 branding.* 配置**——即使有人直接写 system_config 表也无法生效，
    # 因为社区版的读取链路根本不存在。商业版通过 enterprise 启动时注入的 Provider
    # 才会读取 branding.* 配置覆盖默认值。
    from services.branding import get_branding_config
    branding_cfg = get_branding_config()
    site_name = branding_cfg.get('site_name', BrandingConstants.DEFAULT_SITE_NAME)
    logo_url = branding_cfg.get('logo_url', BrandingConstants.DEFAULT_LOGO_URL)
    favicon_url = branding_cfg.get('favicon_url', BrandingConstants.DEFAULT_FAVICON_URL)
    terms_url_zh = branding_cfg.get('terms_url_zh', BrandingConstants.DEFAULT_TERMS_URL_ZH)
    terms_url_en = branding_cfg.get('terms_url_en', BrandingConstants.DEFAULT_TERMS_URL_EN)

    # 占位符替换（HTML 模板里用 __BRANDING_*__ 标记的位置）
    content = content.replace("__BRANDING_SITE_NAME__", site_name)
    content = content.replace("__BRANDING_LOGO_URL__", logo_url)
    content = content.replace("__BRANDING_FAVICON_URL__", favicon_url)

    # 注入全局 JS 变量，供前端运行时读取（仿 window.__STATIC_VERSION 的注入方式）
    # 仅在 </head> 首次出现前注入，避免重复；用 json.dumps 保证字符串安全转义
    branding_inject = (
        "<script>"
        f"window.__BRANDING_SITE_NAME__={json.dumps(site_name)};"
        f"window.__BRANDING_TERMS__={json.dumps({'zh': terms_url_zh, 'en': terms_url_en})};"
        "</script>"
    )
    if "</head>" in content:
        content = content.replace("</head>", branding_inject + "</head>", 1)

    # 注入版本号到 JS 变量，用于 i18n JSON 等动态 fetch 的缓存失效
    if CACHE_BUST_ENABLED:
        content = content.replace(
            "window.__STATIC_VERSION = window.__STATIC_VERSION || '';",
            f"window.__STATIC_VERSION = window.__STATIC_VERSION || '{STATIC_VERSION}';"
        )

    # 仅在启用 cache_bust 时才缓存处理结果
    if CACHE_BUST_ENABLED:
        _PROCESSED_HTML_CACHE[file_path] = content.encode('utf-8')

    return content.encode('utf-8')


MP_VERIFY_FILENAME = "MP_verify_lXQewBFqjUipl3B8.txt"
MP_VERIFY_ROUTE = "/MP_verify_lXQewBFqjUipl3B8.txt"


# Load server configuration
from config.config_util import get_config_value, get_dynamic_config_value, get_config

# cache_bust 配置：控制是否给静态资源加版本号，关闭时对静态资源禁用浏览器缓存
CACHE_BUST_ENABLED = get_config_value("frontend", "cache_bust", "enabled", default=True)

# Choose appropriate host based on HTTPS configuration
https_enabled = get_config_value("server", "https", "enabled", default=False)
if https_enabled:
    SERVER_HOST = get_config_value("server", "https_host", default="")
if not https_enabled or not SERVER_HOST:
    SERVER_HOST = get_config_value("server", "host", default="0.0.0.0")
API_KEY = get_dynamic_config_value("runninghub", "api_key", default="")

SCRIPT_WRITER_URL = get_config_value("script_writer", "url", default="")

# 上传大小上限统一由 utils/media_upload.py 计算（resolve_upload_limit_mb：
# 动态配置与 MediaUploadSafetyConstants 安全硬上限取小），本模块不再保留静态上限常量

def _get_wechat_pay_util():
    """动态获取微信支付工具实例"""
    return WechatPayUtil(
        app_id=get_dynamic_config_value("pay", "wxpay", "appId", default=""),
        mch_id=get_dynamic_config_value("pay", "wxpay", "mchId", default=""),
        api_key=get_dynamic_config_value("pay", "wxpay", "api_key", default=""),
        APIv3_key=get_dynamic_config_value("pay", "wxpay", "APIv3_key", default="")
    )

# 兼容旧代码，初始化时创建一个实例
wechat_pay_util = _get_wechat_pay_util()

# 注册 MIME 类型：部分系统/容器的 Python mimetypes 数据库不认识 .webp 等现代格式，
# 导致 StaticFiles 提供静态文件时 Content-Type 回退为 text/plain，
# 进而被图生视频等场景的图片资源校验（要求 Content-Type: image/*）误判为非图片。
# 必须在 StaticFiles 挂载前注册（下方 app.mount("/upload", ...) 依赖此处的类型映射）。
import mimetypes
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("image/avif", ".avif")

app = FastAPI(title="ZJT Server")

@app.on_event("startup")
async def startup_event():
    """应用启动时执行的任务"""
    async def start_edition_auth_service():
        try:
            from services.edition_auth_service import edition_auth_service
            await edition_auth_service.start()
        except Exception as e:
            logger.warning(f"Failed to start edition auth service (non-critical): {e}")

    asyncio.create_task(start_edition_auth_service())

    # 启动通知拉取服务
    async def start_notification_service():
        try:
            from services.notification_service import NotificationService
            await NotificationService.initialize()
        except Exception as e:
            logger.warning(f"Failed to start notification service (non-critical): {e}")

    asyncio.create_task(start_notification_service())

    # 资产库文件完整性检查（只读）：DB 记录在磁盘缺失文件时告警，
    # 便于及时发现外部误删（应用内删除路径均有日志，缺失基本来自外部）
    async def check_asset_library_files():
        try:
            from services import asset_library_service as _al_svc
            result = await asyncio.to_thread(_al_svc.verify_asset_files)
            if result.get("missing"):
                ids = result["missing"][:20]
                more = "…" if len(result["missing"]) > len(ids) else ""
                logger.warning(
                    f"资产库完整性检查：{len(result['missing'])}/{result['total']} 个资产文件磁盘缺失"
                    f"（id: {ids}{more}），对应图片将无法显示"
                )
        except Exception as e:
            logger.warning(f"资产库文件完整性检查失败（non-critical）: {e}")

    asyncio.create_task(check_asset_library_files())

    # 释放服务重启后残留的剧本提取 running 任务：重启会打断进程内的提取
    # 后台任务，但 DB 记录仍在并占住单飞锁，用户提交新视频会被拒（409
    # 「已有剧本提取任务进行中」），需等满 TTL（30 分钟）才自然释放。
    # 只释放能确认执行进程已不存在的记录（无有效租约，或进程探测已不存在），
    # 避免误杀 gunicorn 其他 worker 正在跑的任务。
    async def release_orphan_script_extract_tasks():
        try:
            from services.video_script_extract_service import release_orphan_tasks_on_startup
            await release_orphan_tasks_on_startup()
        except Exception as e:
            logger.warning(f"清理残留剧本提取任务失败（non-critical）: {e}")

    asyncio.create_task(release_orphan_script_extract_tasks())

# 导入并注册 script_writer API 路由
from api.script_writer import get_default_llm_model, router as script_writer_router
app.include_router(script_writer_router)

# 导入并注册故事板 API 路由
from api.storyboard import router as storyboard_router
from api.storyboard import mount_shot_conformity_router, reguard_storyboards_for_location_world
app.include_router(storyboard_router)

# 故事板 ↔ 工作流画布互转（见 docs/storyboard/storyboard_workflow_conversion.md）
from api.storyboard_conversion import router as storyboard_conversion_router
app.include_router(storyboard_conversion_router)

# 剧本分段拆分任务 API（见 docs/script/script_parser_incremental_split_design.md §13）
from api.script_split import (
    router as script_split_router,
    create_split_task,
    ScriptSplitPreconditionError,
)
app.include_router(script_split_router)

# AIGC 显式标识管理（深度合成合规，见 docs/backend/aigc_marking.md）
from api.aigc import router as aigc_router
app.include_router(aigc_router)

# 导入并注册测试路由（临时测试，完成后移除）
from api.agent_auth import router as agent_auth_router
app.include_router(agent_auth_router)

# test_ask_user 调试路由已下线（安全审计 BUG-R2-S1-A9-H4：匿名即可驱动真实 LLM
# 任务并冒名受害者会话流）。
# 如需恢复诊断能力，必须补 @require_permission + 身份/会话属主断言 + 计量走 Authorization 头。

# 注册管理员 API 路由
app.include_router(admin_router)

# 注册管理员 API 路由：自托管 ComfyUI 实例池（从 api/admin.py 拆出，URL 前缀相同）
app.include_router(admin_comfyui_instance_pool_router)

# 注册系统状态 API 路由
app.include_router(system_router)

# 导入并注册媒体验证 API 路由
from api.media import router as media_router, _get_media_duration_seconds
app.include_router(media_router)

# 火山引擎（豆包语音）TTS 快速合成 + 音色库（见 docs/audio/volcengine_tts.md）
from api.tts import router as tts_router
app.include_router(tts_router)

from api.marketing_publications import router as marketing_publications_router
app.include_router(marketing_publications_router)

# 导入并注册通知系统 API 路由
from api.notifications import router as notifications_router
app.include_router(notifications_router)

# 导入并注册本站公告 API 路由（用户侧 + 管理侧）
from api.announcements import router as announcements_router, admin_router as announcements_admin_router
app.include_router(announcements_router)
app.include_router(announcements_admin_router)

# 导入并注册月度订阅 API 路由（微信委托代扣·周期扣费，见 docs/backend/wechat_monthly_subscription.md）
from api.subscription import router as subscription_router
app.include_router(subscription_router)

# 资产库 API 路由（生成产物收藏/共享/@引用，见 docs/backend/asset_library.md）
from api.asset_library import router as asset_library_router
app.include_router(asset_library_router)

# 用户模块（接口模块）为主仓能力（develop_f1214 起，无商业门禁）：必须先于
# enterprise 挂载，迁移期内 enterprise 包自带的旧版同名路由后注册，被 FastAPI
# 同路径先注册优先自然阴影（见 services/user_module_bootstrap.py）。
try:
    from services.user_module_bootstrap import bootstrap_user_modules
    bootstrap_user_modules(app)
except Exception:
    logging.getLogger(__name__).exception("主仓用户模块挂载失败（接口模块将不可用）")

# 尝试加载 enterprise 模块，未加载时注册主仓库的用户路由（演示模式）
try:
    from utils.enterprise_loader import enterprise_loader
    if enterprise_loader.discover():
        enterprise_loader.load(app)
    else:
        from api.user import router as user_router
        app.include_router(user_router)
except Exception as e:
    import logging as _logging
    _logging.warning(f"Enterprise/user router error (non-critical): {e}")
    try:
        from api.user import router as user_router
        app.include_router(user_router)
    except Exception:
        pass

# [shot-conformity] 独立模块挂点：成图审查路由必须在商业 Provider 注册之后、直接
# 挂到 app（本文件上方已 include_router(storyboard_router)，那是逐条复制，事后
# 追加到 router 上的路由进不了 app 的路由表）。
# 独立 try：挂载失败只丢审查路由，不把 enterprise 加载拖进上面的社区分支。
try:
    mount_shot_conformity_router(app)
except Exception:
    logging.getLogger(__name__).exception("[shot-conformity] 审查路由挂载失败")

# 迁移期 shim：enterprise 旧版 _register_user_modules 的启动钩子与绑定重载循环会调用
# enterprise 侧绑定加载，其"先全量清空注册表 + 许可证未激活不重载"会抹掉主仓刚注册的
# 实现方。禁用该函数后绑定只由主仓侧加载（enterprise 新版移除用户模块后为纯 no-op）。
try:
    from services.user_module_bootstrap import neutralize_enterprise_user_module_binding_load

    neutralize_enterprise_user_module_binding_load()
except Exception:
    logging.getLogger(__name__).exception("enterprise 旧版用户模块绑定加载中和失败")

# enterprise.register() 会用同名工具覆盖主仓用户模块生成工具（迁移期并存）；
# 再注册主仓版保证智能体工具链恒走主仓（无许可证门禁）。依赖上方
# register_dynamic_tools 的同名 last-wins 替换语义，否则幂等重复注册会抛错。
try:
    from tools.user_module_agent_tools import register_user_module_agent_tools
    from script_writer_core.agents.tool_executor import register_enterprise_tool

    register_user_module_agent_tools(register_enterprise_tool)
except Exception:
    logging.getLogger(__name__).exception("主仓用户模块生成工具再注册失败")

# Setup logging
logging.basicConfig(level=logging.INFO)

# Initialize Sentry for error monitoring and alerting
SentryUtil.init_from_env()

# Register all video drivers
from task.visual_drivers import register_all_drivers
from task.visual_drivers.driver_factory import VideoDriverFactory
register_all_drivers()
logger.info("Video drivers registered successfully")

# 用户模块实现方绑定加载由主仓 user_module_bootstrap 注入；enterprise 旧版绑定加载
# 已被迁移期 shim 中和（见上方 neutralize_enterprise_user_module_binding_load）。

# CORS（docs/security/xss_stored_chain_fix_plan.md 阶段 4b）：
# allow_origins=["*"] 与 allow_credentials=True 组合无效且危险（任意站点可携凭据跨源）。
# 收紧策略：server.cors_allow_origins 配置了白名单 → 精确 origins + 凭据；
# 未配置 → 默认放开无凭据跨源（本地开发/纯 API 客户端不受影响），凭据类请求只允许同源。
def _build_cors_middleware():
    try:
        from config.config_util import get_config
        origins = get_config().get("server", {}).get("cors_allow_origins") or []
    except Exception:
        origins = []
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(origins),
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    else:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_credentials=False,
            allow_methods=["*"],
            allow_headers=["*"],
        )

_build_cors_middleware()


# ===== 认证 cookie 双通道（docs/security/xss_stored_chain_fix_plan.md 阶段 3c）=====
# 浏览器会话凭据走 HttpOnly cookie（XSS 不可读），程序客户端走 Authorization 头。
# 翻译中间件把 cookie 换成 Authorization 头，下游 27 处 token 校验点零改动。

def extract_bearer_token(authorization: Optional[str]) -> Optional[str]:
    """从 Authorization 头提取 Bearer token（兼容不带前缀的裸 token）。

    注意 "Bearer "（空 token）须返回 None：前端在 localStorage 无 token 时会发送
    'Bearer ' 空值头（admin.js/旧流程），此情形应走 cookie 翻译而非当作有效头。
    """
    if not authorization:
        return None
    value = authorization.strip()
    if re.match(r"^bearer\b\s*$", value, re.IGNORECASE):
        return None
    if value.lower().startswith("bearer "):
        value = value[7:].strip()
    return value or None


def _request_is_https(request: Request) -> bool:
    """按请求 scheme（含反代头）判断是否 HTTPS，决定 cookie Secure 属性"""
    if request.url.scheme == "https":
        return True
    forwarded_proto = request.headers.get("x-forwarded-proto", "")
    return forwarded_proto.split(",")[0].strip().lower() == "https"


def set_auth_cookie(response: Response, token: str, request: Request) -> None:
    """登录成功后下发 HttpOnly 认证 cookie（名带访问端口后缀，多端口环境隔离）"""
    response.set_cookie(
        key=get_auth_cookie_name(request),
        value=token,
        max_age=AUTH_COOKIE_MAX_AGE_SECONDS,
        httponly=True,
        secure=_request_is_https(request),
        samesite="strict",
        path="/",
    )


@app.middleware("http")
async def auth_cookie_translation_middleware(request: Request, call_next):
    """HttpOnly cookie → Authorization 头翻译。

    对 /api/ 下请求：未携带（或携带空的）Authorization 头但存在认证 cookie 时，
    把 token 注入请求头再放行。浏览器自动带 cookie、各接口继续从标准 Authorization
    头取 token；SameSite=Strict 保证 cookie 不会被跨站请求携带（CSRF 防线）。

    滑动续期：响应阶段按 decide_auth_cookie_renewal 判定顺延 cookie 有效期。
    DB token 侧由 UserTokensModel.get_user_id_by_token 统一续期；cookie 必须
    同步跟随续期，否则持续活跃用户的 cookie 仍会在固定 max_age 后消失，
    "活跃免登录"不生效（此前只续"无 Authorization 头"的请求，页面日常心跳/SSE
    全带 Bearer → DB token 持续续期而 cookie 不续，cookie 先于 DB token 死亡，
    无显式凭证的轮询请求 401 → 401 自愈误清仍有效的 localStorage token，
    活跃用户被"假过期"踢到登录页）。
    """
    # 门控路径用 scope["path"]（与路由一致），不能用 request.url.path：
    # starlette < 1.0.1 用原始 Host 头重建 URL（CVE-2026-48710），恶意 Host
    # 会让本中间件看到被污染的路径而跳过 cookie 翻译
    path = request.scope.get("path", "")
    cookie_token = request.cookies.get(get_auth_cookie_name(request))
    bearer_token = None
    if path == "/api" or path.startswith("/api/"):
        bearer_token = extract_bearer_token(request.headers.get("authorization"))
        if not bearer_token and cookie_token:
            headers = [
                (k, v) for k, v in request.scope.get("headers", [])
                if k != b"authorization"
            ]
            headers.append((b"authorization", f"Bearer {cookie_token}".encode("latin-1")))
            request.scope["headers"] = headers
    response = await call_next(request)
    # 登录/登出/注册端点自己管理 cookie（login 种新值、logout 删除），
    # 不能用请求带来的旧值覆盖它们的 Set-Cookie——否则登录成功后浏览器
    # 拿回的仍是被顶号的旧 token，永远无法重新登录
    renew_token = decide_auth_cookie_renewal(path, bearer_token, cookie_token)
    if renew_token:
        set_auth_cookie(response, renew_token, request)
    return response


@app.middleware("http")
async def x_user_id_consistency_middleware(request: Request, call_next):
    """X-User-Id 自报身份与 token 属主一致性强制校验。

    修复"伪主人"漏洞：历史上一批接口（/api/worlds*、storyboard 等）只读
    X-User-Id 头认定身份，不校验 Authorization token 属主，任何人改一个
    header 即可冒充他人删改资源。凡携带 X-User-Id 的 /api/ 请求在此统一
    要求有效 token 且属主一致（细节见 utils/resource_access.py
    enforce_x_user_id_consistency 与 docs/backend/auth_unification.md）。
    """
    error_response = await enforce_x_user_id_consistency(request)
    if error_response is not None:
        return error_response
    return await call_next(request)


# 安全响应头中间件（docs/security/xss_stored_chain_fix_plan.md 阶段 4a 第一步）：
# 只加与现有前端兼容的指令，不改 script-src（全站内联 script/事件改造完成后再收紧，
# 先以 Content-Security-Policy-Report-Only 过渡）。
#   - object-src 'none'       禁 <object>/<embed> 插件型载荷
#   - base-uri 'none'         禁 <base href> 劫持页面相对 URL
#   - frame-ancestors 'self'  防被第三方页面嵌套（computing_power_logs 同源 iframe 不受影响）
#   - form-action 'self'      禁表单被提交到外部域
_CSP_FIRST_STEP = (
    "object-src 'none'; base-uri 'none'; frame-ancestors 'self'; form-action 'self'"
)

@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("Content-Security-Policy", _CSP_FIRST_STEP)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


# CDN 重定向中间件：当 /upload/ 下的媒体文件有 CDN 映射时，自动 302 到新鲜 CDN 签名 URL
_MEDIA_EXTENSIONS = frozenset({'.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.mp4', '.webm', '.mov', '.avi', '.mkv', '.mp3', '.wav', '.ogg', '.m4a', '.aac', '.flac'})

@app.middleware("http")
async def api_no_store_middleware(request: Request, call_next):
    """认证 API 的 GET 响应禁浏览器缓存（Cache-Control: no-store）。

    背景：分镜/拆分类 GET 接口此前不带任何缓存头，浏览器按启发式缓存
    旧响应——重新拆分后刷新页面仍拿到旧分镜列表（用户可见症状：3D 预览
    弹窗里多个分镜显示同一条旧空间数据）。登录态数据实时性优先，且带
    token 的响应被共享缓存存储有泄露风险，统一 no-store。
    静态资源 /upload/ 不经过本分支（媒体文件可缓存）。
    """
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.middleware("http")
async def cdn_redirect_middleware(request: Request, call_next):
    # 门控路径用 scope["path"]（与路由一致），防恶意 Host 头污染
    # request.url.path 绕过 CDN 重定向判断（starlette < 1.0.1，CVE-2026-48710）
    path = request.scope.get("path", "")
    if not path.startswith("/upload/"):
        return await call_next(request)

    ext = os.path.splitext(path)[1].lower()
    if ext in _MEDIA_EXTENSIONS:
        try:
            from config.config_util import get_config
            if get_config().get("server", {}).get("auto_upload_to_cdn", False):
                # local_path 在数据库中不带前导 /，如 "upload/temp/xxx.mp4"
                local_path = path.lstrip("/")
                from model.media_file_mapping import MediaFileMappingModel
                from utils.cdn_util import CDNUtil
                mapping = MediaFileMappingModel.get_by_local_path_hash(
                    MediaFileMappingModel._compute_local_path_hash(local_path)
                )
                if mapping:
                    cdn_url = CDNUtil.get_cdn_url(mapping.id)
                    if cdn_url:
                        return RedirectResponse(url=cdn_url, status_code=302)
        except Exception as e:
            logger.warning(f"CDN 重定向查找失败: {e}")

    # 静态回源兜底：禁止浏览器对 /upload/ 内容做 MIME 嗅探（纵深防御；
    # 主防线在上传端的扩展名白名单 + 魔数校验，见 utils/media_upload.py）
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


# API 路径前缀守卫中间件：对拼错前缀的"疑似 API 请求"返回友好 JSON 提示，
# 而非让它落到 SPA catch-all（GET 静默返回 HTML(200)、POST 返回 405 无提示）。
#
# 背景：连接包的 api_version="storyboard-agent-api/v1" 只是版本标签，
# 不是 URL 前缀；真实接口都在 /api/ 下。Agent 误把 api_version 当前缀
# 拼成 /storyboard-agent-api/v1/... 时，请求会落到 SPA catch-all：
#   - GET  -> 返回 index.html(200)，调用方以为成功却拿到 HTML，静默失败；
#   - POST -> Starlette 因只注册了 GET catch-all 而返回 405，无任何路由提示。
# 本中间件对这类请求返回明确的 JSON 指引，避免对接时踩坑。
_API_PATH_MARKERS = ("storyboard-agent-api", "/v1/", "script-split", "agent-auth")


@app.middleware("http")
async def api_path_prefix_guard_middleware(request: Request, call_next):
    # 门控路径用 scope["path"]（与路由一致），防恶意 Host 头污染
    # request.url.path 使真实 /api/ 请求被误判为非 API 路径
    # （starlette < 1.0.1，CVE-2026-48710）
    path = request.scope.get("path", "")
    # /api/ 下的请求正常放行，交由对应 handler 处理（含合法的 404）
    if path == "/api" or path.startswith("/api/"):
        return await call_next(request)
    method = request.method.upper()
    # 疑似 API 请求判定：
    #   1) POST/PUT/PATCH/DELETE 打到非 /api/ 路径 —— 前端 SPA 不会这样发，
    #      必然是拼错前缀的 API 调用；
    #   2) 或路径含明显的 API 标识（版本前缀 / 已知 API 名），即便 GET 也提示。
    looks_like_api = method in ("POST", "PUT", "PATCH", "DELETE") or any(
        marker in path for marker in _API_PATH_MARKERS
    )
    if looks_like_api:
        return JSONResponse(
            status_code=404,
            content={
                "success": False,
                "error_code": "api_path_prefix",
                "error": (
                    "未知的 API 路径：所有接口前缀均为 /api/。"
                    "连接包里的 api_version 是版本标签，不是 URL 前缀。"
                    "GET /api/storyboard/agent/schema 可查看可用命令"
                ),
            },
        )
    return await call_next(request)


@app.get("/api/config/upload")
@require_permission("config:view_upload")
async def get_upload_config(request: Request):
    """
    获取上传文件配置
    """
    # 统一口径：下发生效值（动态配置与安全硬上限取小），
    # 前端画布入口据此预检，与后端实际校验同源
    image_mb = await asyncio.to_thread(
        resolve_upload_limit_mb, 'image', get_dynamic_config_value
    )
    video_mb = await asyncio.to_thread(
        resolve_upload_limit_mb, 'video', get_dynamic_config_value
    )
    audio_mb = await asyncio.to_thread(
        resolve_upload_limit_mb, 'audio', get_dynamic_config_value
    )
    duration_seconds = await asyncio.to_thread(
        get_dynamic_config_value, 'upload', 'max_video_duration_seconds',
        default=UPLOAD_MAX_VIDEO_DURATION_SECONDS_DEFAULT,
    )
    return JSONResponse({
        "code": 0,
        "message": "success",
        "data": {
            "max_image_size_mb": image_mb,
            "max_video_size_mb": video_mb,
            "max_audio_size_mb": audio_mb,
            "max_video_duration_seconds": duration_seconds,
        }
    })


@app.get("/api/config/debug-password")
@require_permission("config:view_debug_password")
async def get_debug_password(request: Request):
    """
    获取前端 Debug 模式密码
    """
    debug_password = get_dynamic_config_value('frontend', 'debug_password', default='debug123')
    return JSONResponse({
        "success": True,
        "password": debug_password
    })


@app.get("/api/config/value")
@require_permission("config:view")
async def get_config_by_key(
    request: Request,
    key: str = Query(..., description="配置键，如 workflow.poll_status_interval")
):
    """
    通用配置获取接口
    根据 config/default_configs.py 中定义的 key 获取配置值
    """
    from config.default_configs import get_default_config_by_key
    
    # 检查是否是已定义的配置项
    config_def = get_default_config_by_key(key)
    if not config_def:
        return JSONResponse(
            status_code=400,
            content={"code": -1, "message": f"未定义的配置项: {key}"}
        )
    
    # 敏感配置不允许通过此接口获取
    if config_def.get('is_sensitive'):
        return JSONResponse(
            status_code=403,
            content={"code": -1, "message": "敏感配置不允许通过此接口获取"}
        )
    
    # 从数据库读取动态配置（优先数据库，降级到 YAML）
    from config.config_util import get_dynamic_config_value
    keys = key.split('.')
    value = get_dynamic_config_value(*keys, default=None)
    
    return JSONResponse({
        "code": 0,
        "message": "success",
        "data": {
            "key": key,
            "value": value,
            "value_type": config_def.get('value_type', 'string'),
            "description": config_def.get('description')
        }
    })


def _wants_download_json(response_format: Optional[str]) -> bool:
    """format=json：CDN 重签名后返回 JSON，供前端用 Authorization 头取地址。"""
    return (response_format or "").strip().lower() == "json"


def _extract_filename_from_url(url: str) -> Optional[str]:
    """从 URL 路径中提取文件名，若无法提取则返回 None（由调用方决定降级逻辑）"""
    url_path = urlparse(url).path
    name = url_path.rstrip('/').rsplit('/', 1)[-1] if '/' in url_path else url_path

    if name and '.' in name:
        return name

    return None


def _resolve_local_upload_path(url: str, prefix: str) -> Optional[Path]:
    """
    安全解析 /upload/... 形式的本地路径，防止路径穿越（未认证任意文件读取）。

    项目 upload 目录是指向数据盘的符号链接，字符串拼接 + exists() 会按物理
    路径解析 ../，沿符号链接跳出项目目录，因此必须双重防护：
    1. 相对部分拒绝 `..` 目录段（含 Windows 反斜杠变体）与盘符/斜杠开头的绝对形式；
    2. 以 resolve 后的真实上传根为基准做前缀约束（normcase 兼容 Windows 大小写）。

    Args:
        url: 请求中的本地路径，如 /upload/cache/2026-08-10/xxx.mp4
        prefix: 允许的目录前缀，如 /upload/cache/ 或 /upload/

    Returns:
        resolve 后的绝对路径；前缀不符或疑似穿越时返回 None（调用方按原降级逻辑处理）
    """
    if not url.startswith(prefix):
        return None
    rel = url[len(prefix):]
    # 空路径、盘符/斜杠开头的绝对形式一律拒绝
    if not rel or re.match(r'^([a-zA-Z]:)?[\\/]', rel):
        return None
    # 拒绝任何 .. 目录段（分隔符兼容 / 与 \）
    if re.search(r'(^|[\\/])\.\.($|[\\/])', rel):
        return None
    project_dir = os.path.dirname(os.path.abspath(__file__))
    base_dir = (Path(project_dir) / prefix.lstrip('/')).resolve()
    file_path = (base_dir / rel).resolve()
    if not os.path.normcase(str(file_path)).startswith(os.path.normcase(str(base_dir)) + os.sep):
        return None
    return file_path


def _reject_unfetchable_ip(ip) -> None:
    """拒绝环回/私网/链路本地/保留/组播目标（含 IPv4-mapped IPv6 归一化）。"""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
            or ip.is_multicast or ip.is_unspecified
            # CGNAT 共享地址段（100.64.0.0/10）：部分 Python 版本 is_private 不含此段，
            # 但阿里云元数据 100.100.100.200 落在此段，必须显式拒绝
            or ip in ipaddress.ip_network('100.64.0.0/10')):
        raise HTTPException(status_code=400, detail="不允许代理内网/环回/保留地址")


async def _assert_proxy_fetch_target(url: str) -> None:
    """SSRF 收口：代理抓取前校验目标 scheme 与解析出的全部 IP。

    防止 /api/download 与 /api/proxy-image 被当作内网/云元数据开放代理；
    每一跳重定向都会重新经过本校验（见 _safe_proxy_fetch）。
    """
    try:
        parsed = urlparse(url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="目标 URL 不合法") from exc
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
        raise HTTPException(status_code=400, detail="仅支持 http/https 链接")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        raise HTTPException(status_code=400, detail="URL 端口非法")
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            parsed.hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise HTTPException(status_code=400, detail=f"目标主机无法解析: {e}")
    for info in infos:
        _reject_unfetchable_ip(ipaddress.ip_address(info[4][0]))


async def _safe_proxy_fetch(url: str, *, timeout: float) -> httpx.Response:
    """带 SSRF 校验的代理抓取：逐跳重定向重新校验目标，并限制响应体大小。

    返回普通 httpx.Response（.headers/.content 语义与原 client.get 一致）。
    注意：getaddrinfo 校验与 httpx 实际建连之间存在 TOCTOU（DNS rebinding），
    彻底加固需固定解析出的 IP 建连（HTTPS 场景需自定义 transport/SNI）。
    """
    current = url
    for _ in range(ProxyFetchSafetyConstants.MAX_REDIRECTS):
        await _assert_proxy_fetch_target(current)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            async with client.stream("GET", current) as resp:
                if resp.is_redirect and "location" in resp.headers:
                    current = str(httpx.URL(current).join(resp.headers["location"]))
                    continue
                content_length = resp.headers.get("content-length") or ""
                if content_length.isdigit() and int(content_length) > ProxyFetchSafetyConstants.MAX_BYTES:
                    raise HTTPException(status_code=413, detail="文件过大")
                chunks = []
                received = 0
                async for chunk in resp.aiter_bytes():
                    received += len(chunk)
                    if received > ProxyFetchSafetyConstants.MAX_BYTES:
                        raise HTTPException(status_code=413, detail="文件过大")
                    chunks.append(chunk)
                # aiter_bytes() 返回的是已解压字节；content-encoding 原样带回会让
                # httpx 在访问 .content 时二次解压（gzip 公网响应必报
                # DecodingError），content-length 也已失真，两者必须剔除。
                final_headers = dict(resp.headers)
                final_headers.pop("content-encoding", None)
                final_headers.pop("content-length", None)
                final = httpx.Response(
                    resp.status_code,
                    headers=final_headers,
                    content=b"".join(chunks),
                    request=resp.request,
                )
                final.raise_for_status()
                return final
    raise HTTPException(status_code=508, detail="重定向次数过多")


def _site_hostnames(request: Request) -> set:
    """本站主机名：配置里的 server.host，加上本次请求的 Host 头（协议无关）。"""
    site_hostnames = set()
    configured_base = str((get_config().get("server", {}) or {}).get("host", "") or "")
    if configured_base:
        normalized = configured_base if "//" in configured_base else f"http://{configured_base}"
        configured_hostname = urlparse(normalized).hostname
        if configured_hostname:
            site_hostnames.add(configured_hostname.lower())
    request_hostname = (request.headers.get("host") or "").split(":")[0].strip().lower()
    if request_hostname:
        site_hostnames.add(request_hostname)
    return site_hostnames


def _is_loopback_or_unspecified_host(hostname: Optional[str]) -> bool:
    """localhost / 127.0.0.1 / ::1 / 0.0.0.0。这类地址不能再交给代理抓取。"""
    host = (hostname or "").strip().lower()
    if not host:
        return False
    if host in {"localhost", "0.0.0.0", "::1"}:
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(ip.is_loopback or ip.is_unspecified)


def _lookup_same_site_upload(request: Request, url: str):
    """把本站 /upload/ 地址解析成本地文件。

    Returns:
        (path, force_local)
        path: resolve 后的绝对路径；不是本站 /upload/，或疑似穿越时为 None
        force_local: 相对路径或环回/未指定主机。文件不存在时必须 404，
            不能再落入代理（代理会以「不允许代理内网/环回/保留地址」400 拒绝）
    """
    raw = (url or "").strip()
    if not raw:
        return None, False
    try:
        parsed = urlparse(raw)
    except ValueError:
        return None, False

    force_local = False
    if parsed.scheme in ("http", "https"):
        hostname = (parsed.hostname or "").lower()
        if not hostname:
            return None, False
        same_site = hostname in _site_hostnames(request) or _is_loopback_or_unspecified_host(hostname)
        if not same_site:
            return None, False
        force_local = _is_loopback_or_unspecified_host(hostname)
        path = unquote(parsed.path or "")
    elif parsed.scheme == "" and raw.startswith("/upload/"):
        force_local = True
        path = unquote(parsed.path or raw.split("?", 1)[0].split("#", 1)[0])
    else:
        return None, False

    # 非 /upload/ 的环回地址仍交给代理，由 SSRF 收口拒绝，保持原错误语义。
    if not path.startswith("/upload/"):
        return None, False
    return _resolve_local_upload_path(path, "/upload/"), force_local


def _is_under_upload_cache(file_path: Path) -> bool:
    project_dir = os.path.dirname(os.path.abspath(__file__))
    cache_root = (Path(project_dir) / "upload" / "cache").resolve()
    try:
        file_path.resolve().relative_to(cache_root)
    except ValueError:
        return False
    return True


async def _respond_local_upload_file(file_path: Path, filename: Optional[str]) -> FileResponse:
    """本地 /upload/ 文件以附件返回。仅 /upload/cache/ 做 AIGC 标识兜底。"""
    if _is_under_upload_cache(file_path):
        # AIGC 标识出口兜底（《标识办法》第4条：下载时确保文件含有标识）。
        # 主链路已在落盘时标记，此处仅补漏标文件；幂等（已标识毫秒级返回），
        # 失败不阻断下载。ProduceID 从缓存文件名 {task_id}_{ts}_{hash} 首段解析。
        _pid = file_path.name.split("_")[0]
        try:
            int(_pid)
        except ValueError:
            _pid = file_path.stem
        try:
            await asyncio.wait_for(
                asyncio.to_thread(ensure_marked, str(file_path), _pid),
                timeout=AIGC_MARK_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            logger.warning(f"[download] AIGC 标识兜底超时(不阻断下载): {file_path}")
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[download] AIGC 标识兜底异常(不阻断下载): {file_path}: {e}")

    if not filename:
        filename = file_path.name

    ext = file_path.suffix.lower()
    if ext in [".mp4", ".avi", ".mov", ".mkv", ".webm", ".flv"]:
        content_type = "video/mp4"
    elif ext in [".png", ".jpg", ".jpeg", ".gif", ".webp"]:
        content_type = f"image/{ext[1:]}"
    elif ext == ".zip":
        content_type = "application/zip"
    elif ext == ".mp3":
        content_type = "audio/mpeg"
    elif ext == ".wav":
        content_type = "audio/wav"
    else:
        content_type = "application/octet-stream"

    # Content-Disposition 由 FileResponse 按 RFC 5987 自行编码；
    # 切勿再手写裸 filename 头，中文文件名会 latin-1 500。
    return FileResponse(
        path=str(file_path),
        media_type=content_type,
        filename=filename,
        headers={
            "Cache-Control": "public, max-age=31536000, immutable"
        },
    )


async def _rewrite_site_upload_url_to_cdn(request: Request, url: str) -> str:
    """
    把"本站域名的 /upload/... 媒体 URL"改写为 CDN 域名 URL，交给后续
    CDN 重签名分支（302 / format=json），媒体字节流量直走 CDN、不过本服务。

    cdn_redirect_middleware 对已注册映射的 /upload/ 媒体本就 302 到七牛
    （<audio>/<img> 播放即走此通道，协议 http/https 无关）。/api/download
    若不识别本站 /upload/ URL，会落入代理下载分支：服务器从 CDN 拉回整个
    文件再吐给浏览器，白占 frp 隧道带宽，且 httpx 默认不跟随 302 直接报错
    （火山 TTS 音频下载 302 即此因）。

    判定与 cdn_redirect_middleware 同款：path 以 /upload/ 开头、host 属于
    本站（server.host 或请求 Host 头，协议无关）、media_file_mapping 存在
    且已上传（cloud_path 非空）。无映射时原样返回：磁盘上的本站文件由后续
    本地分支 FileResponse，公网本站地址仍可降级代理。
    """
    try:
        parsed = urlparse(url)
    except ValueError:
        return url
    if not parsed.netloc or not parsed.path.startswith("/upload/"):
        return url

    if (parsed.hostname or "").lower() not in _site_hostnames(request):
        return url

    cdn_domain = str(get_dynamic_config_value(
        "file_storage", "qiniu_long_term", "cdn_domain", default="") or "")
    if not cdn_domain:
        return url

    local_path = parsed.path.lstrip("/")
    try:
        from model.media_file_mapping import MediaFileMappingModel

        def _lookup_mapping():
            return MediaFileMappingModel.get_by_local_path_hash(
                MediaFileMappingModel._compute_local_path_hash(local_path)
            )

        mapping = await asyncio.to_thread(_lookup_mapping)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[download] 本站 /upload/ CDN 映射查询失败，保持原 URL: {e}")
        return url
    if not mapping or not mapping.cloud_path:
        # 未注册映射或 CDN 上传未完成：不改写。本机文件走本地 FileResponse，
        # 公网本站地址再降级代理。环回地址禁止代理。
        return url

    return f"https://{cdn_domain}/{str(mapping.cloud_path).lstrip('/')}"


def _content_disposition_attachment(filename: str) -> str:
    """构建 RFC 5987 Content-Disposition：非 ASCII 文件名走 filename* 百分号编码，
    并给出 ASCII 兜底 filename（HTTP 响应头必须 latin-1 可编码，直接塞中文会在
    uvicorn 编码响应头时 500——事故：画布下载「生成结果.gif」报
    'latin-1' codec can't encode characters）。
    """
    raw = str(filename or "download")
    fallback = re.sub(r'[^\x20-\x7e]', "_", raw).replace('"', "'") or "download"
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(raw)}"


@app.get("/api/download")
@require_permission("file:download")
async def download_image(
    request: Request,
    url: str = Query(..., description="Media URL to download"),
    filename: str = Query(None, description="Custom filename"),
    response_format: Optional[str] = Query(
        None,
        alias="format",
        description="json 时 CDN 重签名返回 redirect_url，不 302",
    ),
):
    """
    媒体文件下载接口，支持三种模式：
    1. 本站 /upload/（相对路径，或 localhost 等环回绝对地址；含 /upload/cache/、
       时间轴素材包 /upload/draft/、成品视频 /upload/timeline_video_export/）
       且磁盘上有文件 → FileResponse 直接返回。环回地址文件缺失时 404，
       不再代理（代理会拒绝内网/环回）
    2. CDN 域名匹配（含本站域名 /upload/ 媒体，先改写为 CDN 域名）→ 302 重定向
       （不占服务器带宽）；format=json 时改为返回签名 URL
    3. 其他外部 URL → 代理下载 StreamingResponse（format=json 同样降级走代理，
       前端对非 JSON 响应按 blob 处理，避免外链下载从"能下"变"必败"）
    """
    try:
        # 本站域名的 /upload/ 媒体 URL → 改写为 CDN 域名（走下方 CDN 签名重定向，
        # 媒体流量不过本服务；火山 TTS 等本地落盘类产物由此不再走代理）
        url = await _rewrite_site_upload_url_to_cdn(request, url)

        # 本站 /upload/ 且文件在磁盘上：直接返回。无 CDN 映射的本地导出
        # （素材包 zip、成品 mp4）以前被拼成 http://localhost/... 后落入代理，
        # SSRF 收口返回 400「不允许代理内网/环回/保留地址」。
        file_path, force_local = _lookup_same_site_upload(request, url)
        if file_path is not None and file_path.is_file():
            return await _respond_local_upload_file(file_path, filename)
        if force_local:
            if file_path is not None:
                detail = "本地缓存文件不存在" if _is_under_upload_cache(file_path) else "本地文件不存在"
                raise HTTPException(status_code=404, detail=detail)
            raise HTTPException(status_code=400, detail="本地路径非法")

        # ========== 模式2: CDN 域名匹配 → 重新签名并 302 重定向 ==========
        from utils.cdn_util import CDNUtil
        is_cdn = CDNUtil.is_cdn_url(url)
        logger.info(f"[download] CDN检测: url={url[:100]}, is_cdn={is_cdn}, filename={filename}")
        if is_cdn:
            if not filename:
                filename = _extract_filename_from_url(url)
            if filename:
                signed_url = CDNUtil.get_signed_download_url(url, attname=filename)
                if signed_url:
                    if _wants_download_json(response_format):
                        return JSONResponse({
                            "success": True,
                            "redirect_url": signed_url,
                        })
                    logger.info(f"[download] CDN 签名重定向: filename={filename}, signed_url={signed_url[:150]}")
                    return RedirectResponse(url=signed_url, status_code=302)
                else:
                    logger.warning(f"[download] CDN 签名URL生成失败，降级到代理下载: url={url[:100]}")
            else:
                logger.warning(f"[download] CDN URL但无法提取文件名，降级到代理下载: url={url[:100]}")

        # ========== 模式3: 其他远程 URL → 代理下载 ==========
        # format=json 只服务 CDN 重签名；非 CDN 外链无法签名时同样落到代理流式
        # 下载（200 + 文件流），前端 downloadWithAuth 对非 JSON 响应走 blob 兜底。
        # SSRF 收口：模式3 抓取走 _safe_proxy_fetch（目标校验 + 逐跳重定向校验 + 大小上限）。
        response = await _safe_proxy_fetch(url, timeout=300.0)

        # Determine filename
        if not filename:
            # Extract filename from URL or generate one
            if "filename=" in url:
                filename = url.split("filename=")[-1].split("&")[0]
            else:
                # Try to get extension from URL
                url_path = url.split('?')[0]
                ext = url_path.split('.')[-1] if '.' in url_path else 'bin'
                filename = f"generated_file_{int(time.time())}.{ext}"

        # Don't add extension if filename already has a valid one
        valid_extensions = ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.mp4', '.avi', '.mov', '.mkv', '.webm', '.flv')
        if not filename.lower().endswith(valid_extensions):
            # Try to detect from content-type
            content_type = response.headers.get('content-type', '')
            if 'video' in content_type:
                filename += '.mp4'
            elif 'image' in content_type:
                filename += '.png'

        # Get content type
        content_type = response.headers.get('content-type', 'application/octet-stream')

        # Return content as streaming response
        content_stream = BytesIO(response.content)

        return StreamingResponse(
            content_stream,
            media_type=content_type,
            headers={
                "Content-Disposition": _content_disposition_attachment(filename),
                "Content-Type": content_type,
                "Cache-Control": "public, max-age=31536000, immutable"
            }
        )
    except httpx.HTTPStatusError as e:
        raise HTTPException(status_code=e.response.status_code, detail=f"Download failed: {str(e)}")
    except HTTPException:
        # _safe_proxy_fetch 的 SSRF 校验/大小上限抛 400/413/508，必须原样透传，
        # 不得被兜底 except Exception 转成 500（会污染 Sentry 且掩盖语义）。
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Download failed: {str(e)}")


@app.get("/api/proxy-image")
@require_permission("file:proxy_image")
async def proxy_image(request: Request, url: str = Query(..., description="Image URL to proxy")):
    """
    图片代理接口，支持三种模式：
    1. 本地路径 /upload/cache/ → FileResponse 直接返回
    2. CDN 域名匹配 → 重新签名后 302 重定向（不占带宽）
    3. 其他外部 URL → 代理请求 StreamingResponse
    """
    try:
        # ========== 模式1: 本地缓存文件（安全解析，防路径穿越） ==========
        file_path = _resolve_local_upload_path(url, '/upload/cache/')
        if file_path is not None:
            if file_path.is_file():
                ext = file_path.suffix.lower()
                content_type = f'image/{ext[1:]}' if ext in ['.png', '.jpg', '.jpeg', '.gif', '.webp'] else 'application/octet-stream'
                return FileResponse(
                    path=str(file_path),
                    media_type=content_type,
                    headers={"Cache-Control": "public, max-age=31536000, immutable"}
                )
            else:
                raise HTTPException(status_code=404, detail="本地缓存文件不存在")

        # ========== 模式2: CDN 域名匹配 → 重新签名后 302 重定向 ==========
        from utils.cdn_util import CDNUtil
        if CDNUtil.is_cdn_url(url):
            signed_url = CDNUtil.get_signed_download_url(url, attname=None)
            if signed_url:
                logger.info(f"[proxy-image] CDN 签名重定向: signed_url={signed_url[:150]}")
                return RedirectResponse(url=signed_url, status_code=302)
            else:
                logger.warning(f"[proxy-image] CDN 签名URL生成失败，降级到代理: url={url[:100]}")

        # ========== 模式3: 其他远程 URL → 代理请求 ==========
        # SSRF 收口：同 /api/download，目标校验 + 逐跳重定向校验 + 大小上限。
        response = await _safe_proxy_fetch(url, timeout=30.0)

        content_type = response.headers.get('content-type', 'image/png')
        content_stream = BytesIO(response.content)

        return StreamingResponse(
            content_stream,
            media_type=content_type,
            headers={
                "Content-Type": content_type,
                "Cache-Control": "public, max-age=3600"
            }
        )
    except httpx.HTTPStatusError as e:
        raise HTTPException(status_code=e.response.status_code, detail=f"Image proxy failed: {str(e)}")
    except HTTPException:
        # 同 /api/download：SSRF 校验 400/413/508 原样透传，不被兜底转 500。
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Image proxy failed: {str(e)}")


@app.get("/api/thumbnail")
@require_permission("file:thumbnail")
async def get_thumbnail(
    request: Request,
    url: str = Query(..., description="原始图片URL"),
    size: int = Query(200, ge=10, le=1000, description="缩略图尺寸（最大宽/高，单位px）")
):
    """
    获取图片缩略图（需登录：按 url 参数读取 /upload 素材并回缩略图，
    未鉴权时构成对 /upload 素材的匿名读取面，issue 2835。
    浏览器 <img> 场景由 auth_cookie_translation_middleware 自动带凭据，
    无需在前端 URL 里拼 token）
    - 本地图片：直接读取并缩放
    - 结果缓存到 upload/cache/thumbnail/
    - 使用原子写入避免多进程冲突
    """
    import hashlib

    if not url:
        raise HTTPException(status_code=400, detail="URL is required")

    # 计算缓存路径
    url_hash = hashlib.md5(url.encode()).hexdigest()[:12]
    thumb_filename = f"{size}_{url_hash}.jpg"
    thumb_dir = os.path.join(os.path.dirname(__file__), "upload", "cache", "thumbnail")
    os.makedirs(thumb_dir, exist_ok=True)
    thumb_path = os.path.join(thumb_dir, thumb_filename)

    # 检查缓存
    if os.path.exists(thumb_path):
        return FileResponse(
            thumb_path,
            media_type="image/jpeg",
            headers={"Cache-Control": "public, max-age=31536000, immutable"}
        )

    # 解析源文件路径（安全解析，防路径穿越）
    source_path = None

    # 归一化为 /upload/... 形式：支持带/不带前导斜杠，以及同源完整 URL
    local_url = url
    parsed = urlparse(url)
    if parsed.scheme in ('http', 'https') and parsed.path.startswith('/upload/'):
        # 处理完整URL（同源）
        local_url = parsed.path
    elif local_url.startswith('upload/'):
        local_url = '/' + local_url

    safe_path = _resolve_local_upload_path(local_url, '/upload/')
    if safe_path is not None and safe_path.is_file():
        source_path = str(safe_path)

    if not source_path:
        raise HTTPException(status_code=404, detail="Source image not found")

    # 生成缩略图（原子写入）
    try:
        await asyncio.to_thread(_generate_thumbnail_safe, source_path, str(thumb_path), size)
    except Exception as e:
        logger.error(f"Failed to generate thumbnail: {e}")
        raise HTTPException(status_code=500, detail="Failed to generate thumbnail")

    # 返回缩略图
    if os.path.exists(thumb_path):
        return FileResponse(
            thumb_path,
            media_type="image/jpeg",
            headers={"Cache-Control": "public, max-age=31536000, immutable"}
        )
    else:
        raise HTTPException(status_code=500, detail="Thumbnail generation failed")


def _generate_thumbnail_safe(source_path: str, thumb_path: str, size: int):
    """
    安全的缩略图生成（无锁，原子写入）
    - 先写临时文件，再原子重命名
    - 进程崩溃不会阻塞后续请求
    """
    from PIL import Image

    thumb_dir = os.path.dirname(thumb_path)
    os.makedirs(thumb_dir, exist_ok=True)

    # 检查是否已存在
    if os.path.exists(thumb_path):
        return

    # 写入临时文件（唯一名称，避免多进程冲突）
    tmp_path = f"{thumb_path}.tmp.{os.getpid()}.{int(time.time())}"
    try:
        img = Image.open(source_path)
        if img.mode in ('RGBA', 'P'):
            img = img.convert('RGB')
        img.thumbnail((size, size), Image.LANCZOS)
        img.save(tmp_path, 'JPEG', quality=85)

        # 原子重命名（如果目标已存在，说明其他进程已生成成功）
        os.rename(tmp_path, thumb_path)
    except FileExistsError:
        # 其他进程已生成成功，删除自己的临时文件
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except:
                pass
    except Exception:
        # 生成失败，清理临时文件
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except:
                pass
        raise
    finally:
        # 清理超过 5 分钟的残留临时文件
        try:
            current_time = time.time()
            for f in os.listdir(thumb_dir):
                if '.tmp.' in f and f.startswith(os.path.basename(thumb_path)):
                    fpath = os.path.join(thumb_dir, f)
                    if current_time - os.path.getmtime(fpath) > 300:
                        os.remove(fpath)
        except:
            pass


def _save_uploaded_image(upload_file: UploadFile) -> str:
    """
    Save uploaded image to upload/temp/date directory and return the file URL

    安全校验：扩展名白名单 + 魔数校验 + 分块大小上限（防伪造扩展名落盘
    可执行文档与超大文件打满磁盘），由 utils/media_upload.py 统一实现。

    TIFF 归一化：tif/tiff 落盘后立即转 PNG 并删除原文件（浏览器 <img>
    不解码 TIFF，/upload/ 目录不得残留 tif），对外 URL 恒为 png。
    """
    date_str = datetime.now().strftime("%Y%m%d")
    temp_dir = get_upload_temp_dir(date_str)

    file_extension = resolve_media_extension(upload_file.filename or "image.png")
    info = generate_upload_filename(UploadPathConstants.UPLOAD_PREFIX, file_extension)

    file_path = os.path.join(temp_dir, info.filename)
    save_upload_chunked(
        upload_file, file_path, file_extension,
        resolve_upload_limit_bytes_for_ext(file_extension, get_dynamic_config_value),
    )

    # 图片落盘归一化（统一入口）：tif/tiff 转 PNG、jfif 重命名为 jpg
    saved_name = info.filename
    file_path = normalize_uploaded_image_file(file_path)
    saved_name = os.path.basename(file_path)

    return build_upload_url(UploadPathConstants.TEMP_DIR, date_str, saved_name, host=SERVER_HOST)

def _save_uploaded_audio_file(upload_file: UploadFile, index: int) -> str:
    """
    保存数字人分段音频到 upload/temp/date 目录并返回 URL。

    复用 _save_uploaded_image 的安全链路（扩展名白名单 + 魔数校验 + 分块上限），
    仅在文件名前加段序号避免同批多段互相覆盖。
    """
    original_name = upload_file.filename or f"segment_{index}.wav"
    upload_file.filename = f"seg_{index}_{original_name}"
    return _save_uploaded_image(upload_file)

def _get_request_host(request: Request) -> str:
    """
    获取请求的基础主机地址，正确处理反向代理场景。
    当应用部署在 Nginx 等反向代理后面时，request.base_url 会是 http://，
    但实际客户端访问的是 https://，通过 X-Forwarded-Proto 头来修正协议。
    """
    base = str(request.base_url).rstrip("/")
    forwarded_proto = request.headers.get("x-forwarded-proto", "").strip()
    if forwarded_proto == "https" and base.startswith("http://"):
        base = "https://" + base[7:]
    return base


def _save_user_asset(
    upload_file: UploadFile,
    user_id: int,
    category: str = "workflow",
    base_host: Optional[str] = None
) -> str:
    """
    Save a user-specific asset (image/video) under a scoped directory.

    安全校验：扩展名白名单 + 魔数校验 + 分块大小上限，超限抛
    UploadValidationError（端点层映射 400），半成品文件自动清理。
    """
    asset_dir = get_upload_subdir(category, str(user_id))

    original_name = upload_file.filename or "asset"
    file_extension = resolve_media_extension(original_name)
    info = generate_upload_filename(category, file_extension)

    file_path = os.path.join(asset_dir, info.filename)
    save_upload_chunked(
        upload_file, file_path, file_extension,
        resolve_upload_limit_bytes_for_ext(file_extension, get_dynamic_config_value),
    )

    # 图片落盘归一化（统一入口）：tif/tiff 转 PNG、jfif 重命名为 jpg 后再注册
    # CDN mapping / 构建对外 URL，/upload/ 目录不得残留 tif/jfif 文件
    saved_name = info.filename
    file_path = normalize_uploaded_image_file(file_path)
    saved_name = os.path.basename(file_path)

    # 素材落盘即注册 CDN mapping 并触发异步上传七牛：
    # 此前 workflow 素材从不建 mapping，所有 /upload/workflow/ 访问都从本机经
    # frp 隧道全量吐出（打满 ECS 出带宽）。注册后 cdn_redirect_middleware 会
    # 对后续访问 302 到七牛。本函数经 asyncio.to_thread 在工作线程执行，
    # 这里的同步 DB 调用不会阻塞事件循环。
    register_uploaded_file_mapping(
        user_id=user_id,
        local_path=upload_local_path(file_path),
        entity_type=MediaFileEntity.WORKFLOW,
        policy_code=MediaFilePolicy.NEVER_EXPIRE,
    )

    host = (base_host or SERVER_HOST).rstrip("/")
    return build_upload_url(category, str(user_id), saved_name, host=host)


def _normalize_origin(origin: Optional[str]) -> Optional[str]:
    if not origin:
        return None
    try:
        trimmed = origin.strip()
        if not trimmed:
            return None
        parsed = urlparse(trimmed)
        if not parsed.scheme or not parsed.netloc:
            parsed = urlparse(f"http://{trimmed.lstrip('/')}")
        if not parsed.scheme or not parsed.netloc:
            return None
        return f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
    except Exception:
        return None


async def _content_hash_of(workflow, workflow_data=None) -> Optional[str]:
    """
    在事件循环外计算工作流内容哈希（红线：web 接口禁止阻塞调用）。

    workflow_data 单工作流可达 9~18MB，json 解析 + 规范化序列化 + sha256 是
    数百毫秒级 CPU 操作，直接在事件循环执行会拖慢所有并发接口；poll 端点
    每个挂机页面每 60s 调用一次，必须移入工作线程。

    Args:
        workflow: 工作流行对象（None 时返回 None）
        workflow_data: 调用方已解析的 workflow_data dict（可选，避免二次解析）
    """
    if workflow is None:
        return None
    return await asyncio.to_thread(compute_content_hash, workflow, workflow_data)


def _get_local_upload_file(asset_url: Optional[str], origin: Optional[str]) -> Optional[str]:
    if not asset_url:
        return None
    normalized_origin = _normalize_origin(origin)
    try:
        # Support relative URLs like /upload/...
        if asset_url.startswith("/upload/"):
            local_path = resolve_upload_url_to_local_path(asset_url)
            return local_path if os.path.exists(local_path) else None

        parsed = urlparse(asset_url)
        if not parsed.scheme or not parsed.netloc:
            return None
        asset_origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
        if normalized_origin and asset_origin != normalized_origin:
            return None
        asset_path = parsed.path or ""
        if not asset_path.startswith("/upload/"):
            return None
        local_path = resolve_upload_url_to_local_path(asset_url)
        return local_path if os.path.exists(local_path) else None
    except Exception:
        return None

def _audio_extension(filename: Optional[str]) -> str:
    ext = resolve_media_extension(filename)
    if ext not in MediaUploadSafetyConstants.AUDIO_EXTS:
        raise UploadValidationError("参考音频仅支持 mp3/wav/m4a/aac/ogg/flac 格式")
    return ext


def _save_uploaded_audio(upload_file: UploadFile) -> str:
    """在工作线程中校验音频类型并分块落盘。"""
    ext = _audio_extension(upload_file.filename)
    audio_dir = FilePathConstants.get_tts_audio_dir(APP_DIR)
    path = os.path.join(audio_dir, f"ref_audio_{uuid.uuid4().hex}{ext}")
    save_upload_chunked(
        upload_file, path, ext,
        resolve_upload_limit_bytes_for_ext(ext, get_dynamic_config_value),
    )
    return path


def _local_voice_reference_path(audio_url: Optional[str]) -> Optional[str]:
    try:
        parsed = urlparse((audio_url or "").strip())
    except ValueError:
        return None
    if not parsed.path.startswith(("/voice_presets/", "/upload/")):
        return None
    if not parsed.scheme and not parsed.netloc:
        return parsed.path
    if is_configured_site_url(parsed, SERVER_HOST):
        return parsed.path
    return None


def _is_local_voice_reference_url(audio_url: Optional[str]) -> bool:
    return _local_voice_reference_path(audio_url) is not None


def _trim_audio_if_needed(audio_path: str, max_duration: float = CHARACTER_VOICE_MAX_DURATION) -> str:
    """
    Check audio duration and trim if it exceeds max_duration.
    
    Args:
        audio_path: Path to the audio file
        max_duration: Maximum duration in seconds (default: CHARACTER_VOICE_MAX_DURATION)
        
    Returns:
        Path to the audio file (original or trimmed)
        
    Raises:
        Exception: If audio processing fails
    """
    try:
        ffmpeg_path = resolve_bin_path(get_config_value("bin", "ffmpeg", default="ffmpeg"), APP_DIR)
        ffprobe_path = resolve_bin_path(get_config_value("bin", "ffprobe", default="ffprobe"), APP_DIR)
        
        # Check audio duration using ffprobe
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
            timeout=10
        )
        
        if duration_result.returncode != 0:
            logger.warning(f"Failed to get audio duration: {duration_result.stderr}")
            return audio_path
        
        duration = float(duration_result.stdout.strip())
        logger.info(f"Audio duration: {duration:.2f}s")
        
        # If duration is within limit, return original file
        if duration <= max_duration:
            return audio_path
        
        # Trim audio to max_duration
        logger.info(f"Trimming audio from {duration:.2f}s to {max_duration:.2f}s")
        
        # Generate output filename
        base_name = os.path.splitext(audio_path)[0]
        ext = os.path.splitext(audio_path)[1]
        trimmed_path = f"{base_name}_trimmed{ext}"
        
        # Use ffmpeg to trim audio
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
            timeout=30
        )
        
        if trim_result.returncode != 0:
            logger.error(f"ffmpeg trim error: {trim_result.stderr}")
            return audio_path
        
        # Remove original file and rename trimmed file
        os.remove(audio_path)
        os.rename(trimmed_path, audio_path)
        
        logger.info(f"Audio trimmed successfully to {max_duration}s")
        return audio_path
        
    except subprocess.TimeoutExpired:
        logger.error("Audio processing timeout")
        return audio_path
    except Exception as e:
        logger.error(f"Error trimming audio: {e}")
        return audio_path


def _copy_local_voice_reference(url_path: str) -> str:
    decoded = unquote(url_path)
    if '\\' in decoded or ":" in decoded or chr(0) in decoded:
        raise ValueError("参考音频路径不合法")
    if url_path.startswith("/voice_presets/"):
        root = (Path(APP_DIR) / "web" / "voice_presets").resolve()
        relative = decoded.removeprefix("/voice_presets/")
        source = (root / relative).resolve()
        source.relative_to(root)
    else:
        source = Path(resolve_upload_url_to_local_path(url_path))
    ext = _audio_extension(source.name)
    audio_dir = FilePathConstants.get_tts_audio_dir(APP_DIR)
    target = os.path.join(audio_dir, f"ref_dl_{uuid.uuid4().hex}{ext}")
    with source.open("rb") as audio_file:
        save_upload_chunked(SimpleNamespace(file=audio_file), target, ext)
    return target


async def _download_audio_url_to_tmp(audio_url: str) -> str:
    """把本站音频复制到临时目录，全程使用本地文件。"""
    url_path = await asyncio.to_thread(_local_voice_reference_path, audio_url)
    if url_path is None:
        raise HTTPException(status_code=400, detail="参考音频地址不是本站音频")
    try:
        return await asyncio.to_thread(_copy_local_voice_reference, url_path)
    except UploadValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="参考音频路径不合法或文件不可读") from exc


async def _prepare_voice_reference(audio_url: str) -> str:
    if await asyncio.to_thread(_is_local_voice_reference_url, audio_url):
        return await _download_audio_url_to_tmp(audio_url)
    try:
        parsed = urlparse(audio_url.strip())
        if (
            parsed.scheme in ("http", "https")
            and parsed.hostname
            and parsed.username is None
            and parsed.port != 0
            and not _is_loopback_or_unspecified_host(parsed.hostname)
        ):
            return audio_url.strip()
    except ValueError:
        pass
    raise HTTPException(status_code=400, detail="参考音频地址仅支持本站音频或 HTTP(S) URL")


async def _save_downloaded_media(
    response: httpx.Response, target: str, ext: str, max_bytes: int,
) -> None:
    """检查声明大小和媒体头，按实际字节数限制落盘。"""
    length = response.headers.get("content-length", "")
    if length.isdigit() and int(length) > max_bytes:
        raise HTTPException(status_code=413, detail="媒体文件超过大小上限")

    complete = False
    received = 0
    try:
        async with await open_file(target, "wb") as output:
            async for chunk in response.aiter_bytes(MediaUploadSafetyConstants.CHUNK_SIZE):
                if not received and not check_media_magic(ext, chunk):
                    raise HTTPException(status_code=400, detail="媒体内容与文件格式不符")
                received += len(chunk)
                if received > max_bytes:
                    raise HTTPException(status_code=413, detail="媒体文件超过大小上限")
                await output.write(chunk)
        if not received:
            raise HTTPException(status_code=400, detail="媒体文件为空")
        complete = True
    finally:
        if not complete:
            await asyncio.to_thread(Path(target).unlink, missing_ok=True)


def _downloaded_media_extension(url: str, content_type: str, media_kind: str) -> str:
    allowed = (MediaUploadSafetyConstants.VIDEO_EXTS if media_kind == "video"
               else MediaUploadSafetyConstants.AUDIO_EXTS)
    ext = os.path.splitext(urlparse(url).path)[1].lower()
    if ext in allowed:
        return ext
    mime = content_type.partition(";")[0].strip().lower()
    for candidate in allowed:
        if mime in MediaUploadSafetyConstants.DOWNLOAD_MEDIA_MIMES.get(candidate, ()):
            return candidate
    return allowed[0]


async def _download_and_extract_audio_from_video(video_url: str) -> str:
    """
    Download video from URL, validate size and duration, extract audio, and clean up.

    Args:
        video_url: URL of the video to download

    Returns:
        Path to extracted audio file

    Raises:
        HTTPException: If video is too large, too long, or processing fails
    """
    video_path = None
    audio_path = None
    complete = False
    limits = ProxyFetchSafetyConstants

    try:
        # SSRF 收口：本服务代抓的视频 URL 不得指向内网/环回/链路本地/保留地址
        # （与 _assert_proxy_fetch_target 同一防线，此处为下载前的前置校验）
        await _assert_proxy_fetch_target(video_url)
        temp_dir = await asyncio.to_thread(tempfile.mkdtemp, prefix="video_audio_extract_")
        video_path = os.path.join(temp_dir, "temp_video.mp4")
        async with httpx.AsyncClient(
            timeout=limits.REFERENCE_VIDEO_DOWNLOAD_TIMEOUT, follow_redirects=False, trust_env=False,
        ) as client:
            async with client.stream("GET", video_url) as response:
                response.raise_for_status()
                ext = _downloaded_media_extension(video_url, response.headers.get("content-type", ""), "video")
                await _save_downloaded_media(response, video_path, ext, limits.REFERENCE_VIDEO_MAX_BYTES)

        # Check video duration using ffprobe (async subprocess)
        try:
            ffprobe_path = resolve_bin_path(get_config_value("bin", "ffprobe", default="ffprobe"), APP_DIR)
            duration_cmd = [
                ffprobe_path, '-v', 'error', '-protocol_whitelist', 'file',
                '-show_entries', 'format=duration',
                '-of', 'default=noprint_wrappers=1:nokey=1',
                video_path
            ]
            proc = await asyncio.create_subprocess_exec(
                *duration_cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            try:
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=limits.REFERENCE_VIDEO_PROBE_TIMEOUT)
                if proc.returncode == 0:
                    duration = float(stdout.decode('utf-8', errors='ignore').strip())
                    logger.info(f"Video duration: {duration:.2f}s")
                    
                    if not math.isfinite(duration) or not 0 < duration <= limits.REFERENCE_VIDEO_MAX_SECONDS:
                        raise HTTPException(
                            status_code=400,
                            detail=f"参考视频时长须在 {limits.REFERENCE_VIDEO_MAX_SECONDS} 秒以内"
                        )
                else:
                    raise HTTPException(status_code=400, detail="无法读取参考视频时长")
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
        except (ValueError, asyncio.TimeoutError) as exc:
            raise HTTPException(status_code=400, detail="参考视频时长无效或检测超时") from exc

        # Extract audio using ffmpeg (async subprocess)
        audio_dir = await asyncio.to_thread(FilePathConstants.get_tts_audio_dir, APP_DIR)
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        unique_id = str(uuid.uuid4())[:8]
        audio_filename = f"extracted_audio_{timestamp}_{unique_id}.wav"
        audio_path = os.path.join(audio_dir, audio_filename)
        
        logger.info(f"Extracting audio to: {audio_path}")
        
        # Use ffmpeg to extract audio
        ffmpeg_path = resolve_bin_path(get_config_value("bin", "ffmpeg", default="ffmpeg"), APP_DIR)
        ffmpeg_cmd = [
            ffmpeg_path, '-protocol_whitelist', 'file', '-i', video_path,
            '-t', str(limits.REFERENCE_VIDEO_MAX_SECONDS),
            '-vn',  # No video
            '-acodec', 'pcm_s16le',  # PCM 16-bit
            '-ar', '44100',  # Sample rate 44.1kHz
            '-ac', '2',  # Stereo
            '-y',  # Overwrite output file
            audio_path
        ]
        
        proc = await asyncio.create_subprocess_exec(
            *ffmpeg_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=limits.REFERENCE_VIDEO_EXTRACT_TIMEOUT)
        except asyncio.TimeoutError:
            logger.error("ffmpeg timeout")
            raise HTTPException(
                status_code=500,
                detail="音频提取超时"
            )
        
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()

        if proc.returncode != 0:
            error_msg = stderr.decode('utf-8', errors='ignore')[:200] if stderr else "Unknown error"
            logger.error(f"ffmpeg error: {error_msg}")
            raise HTTPException(
                status_code=500,
                detail=f"音频提取失败: {error_msg}"
            )
        
        if not await asyncio.to_thread(os.path.isfile, audio_path):
            raise HTTPException(
                status_code=500,
                detail="音频提取失败: 输出文件不存在"
            )
        
        logger.info(f"Audio extracted successfully: {audio_path}")
        complete = True
        return audio_path
        
    except HTTPException as exc:
        if exc.status_code == 413:
            raise HTTPException(status_code=400, detail=exc.detail) from exc
        raise
    except httpx.HTTPError as e:
        logger.error(f"Failed to download video: {e}")
        raise HTTPException(
            status_code=400,
            detail=f"视频下载失败: {str(e)}"
        )
    except Exception as e:
        logger.error(f"Error processing video: {e}")
        logger.error(traceback.format_exc())
        raise HTTPException(
            status_code=500,
            detail=f"视频处理失败: {str(e)}"
        )
    finally:
        if video_path:
            await asyncio.to_thread(shutil.rmtree, os.path.dirname(video_path), ignore_errors=True)
        if audio_path and not complete:
            await asyncio.to_thread(Path(audio_path).unlink, missing_ok=True)


def _concatenate_images(upload_files: List[UploadFile]) -> str:
    """
    Concatenate multiple images horizontally and save to upload directory.
    All images will be resized to the same height while maintaining aspect ratio.
    Returns the URL of the concatenated image.
    """
    if not upload_files or len(upload_files) == 0:
        raise ValueError("No images provided")
    
    if len(upload_files) > 5:
        raise ValueError("Maximum 5 images allowed")
    
    # Ensure upload directory exists
    os.makedirs(get_upload_dir(), exist_ok=True)
    
    # Load all images
    images = []
    for upload_file in upload_files:
        content = upload_file.file.read()
        upload_file.file.seek(0)  # Reset file pointer for potential reuse
        img = Image.open(upload_file.file)
        # Convert to RGB if necessary (handles RGBA, grayscale, etc.)
        if img.mode != 'RGB':
            img = img.convert('RGB')
        images.append(img)
    
    # Calculate target height - use the average height or a reasonable fixed height
    # Using average height to balance between quality and consistency
    avg_height = sum(img.height for img in images) // len(images)
    target_height = avg_height
    
    # Alternatively, you can use a fixed height like 1024 or the minimum height
    # target_height = 1024  # Fixed height option
    # target_height = min(img.height for img in images)  # Minimum height option
    
    # Resize all images to the same height while maintaining aspect ratio
    resized_images = []
    for img in images:
        # Calculate new width to maintain aspect ratio
        aspect_ratio = img.width / img.height
        new_width = int(target_height * aspect_ratio)
        resized_img = img.resize((new_width, target_height), Image.LANCZOS)
        resized_images.append(resized_img)
    
    # Define spacing between images (in pixels)
    spacing = 10  # 10px white space between images
    
    # Calculate total width after resizing (including spacing)
    total_width = sum(img.width for img in resized_images) + spacing * (len(resized_images) - 1)
    
    # Create new image with combined width
    concatenated = Image.new('RGB', (total_width, target_height), (255, 255, 255))
    
    # Paste images horizontally with spacing
    x_offset = 0
    for i, img in enumerate(resized_images):
        concatenated.paste(img, (x_offset, 0))
        x_offset += img.width
        # Add spacing after each image except the last one
        if i < len(resized_images) - 1:
            x_offset += spacing
    
    # Generate unique filename
    # Generate unique filename
    info = generate_upload_filename(UploadPathConstants.CONCAT_PREFIX, ".jpg")
    filename = info.filename
    file_path = os.path.join(get_upload_dir(), filename)
    
    # Save concatenated image
    concatenated.save(file_path, 'JPEG', quality=95)
    
    # Return URL
    return f"{SERVER_HOST}/upload/{filename}"


@app.post("/api/image-edit")
@require_permission("image:edit")
async def image_edit(
    request: Request,
    image: List[UploadFile] = File(default=None),
    prompt: str = Form(...),
    task_id: int = Form(..., description="Task type ID from task-configs API"),
    ratio: str = Form("9:16", description="Aspect ratio: 9:16, 16:9, 1:1, 3:4, 4:3"),
    count: int = Form(1, ge=1, le=4, description="Generation count (1-4)"),
    user_id: int = Form(None, description="User ID"),
    auth_token: str = Form(None, description="Authentication token"),
    image_size: str = Form("1K", description="Image resolution: 1K, 2K, 4K"),
    ref_image_urls: str = Form(None, description="Reference image URLs, comma separated"),
    extra_config: str = Form(None, description="Extra config JSON for multi-angle parameters"),
    generation_snapshot: str = Form(None, description="Immutable media generation snapshot JSON"),
):
    """
    Submit image editing task to RunningHub nanobanana service
    Supports multiple images - will concatenate them horizontally if more than one
    
    Can accept images via:
    1. File upload (image parameter)
    2. URL list (ref_image_urls parameter, comma separated)
    """
    try:
        # cookie 会话（阶段 3c）下前端 form 传不到 token 本体，为空时从 Authorization
        # 头取（cookie 翻译中间件已注入），保证算力检查/扣费正常执行
        auth_token = auth_token or extract_bearer_token(request.headers.get("authorization")) or ''
        # 通过 task_id 获取任务配置
        task_config = UnifiedConfigRegistry.get_by_id(task_id)
        if not task_config:
            raise HTTPException(status_code=400, detail=f"无效的 task_id: {task_id}")
        # 验证任务分类是否正确
        if task_config.category != TaskCategory.IMAGE_EDIT and TaskCategory.IMAGE_EDIT not in task_config.categories:
            raise HTTPException(status_code=400, detail=f"task_id {task_id} 不是图片编辑任务")
        
        image_edit_type = task_id
        audited_extra_config = _generation_snapshot_extra_config(
            generation_snapshot,
            task_id=task_id,
            media_type=MediaGenerationType.IMAGE,
            mode=MediaGenerationMode.IMAGE_EDIT,
            extra_config=extra_config,
        )
        from task.visual_drivers.driver_factory import VideoDriverFactory
        actual_impl = VideoDriverFactory.get_implementation_for_user(task_id, user_id)
        # 构建算力修饰符上下文（分辨率/画质/输出格式/帧数，GIF 特例与多米
        # 不透传 quality 的取舍见 build_image_task_billing_context），退费重算同入口
        context = build_image_task_billing_context(
            audited_extra_config,
            image_size=image_size,
            implementation=actual_impl,
        )
        computing_power = task_config.get_computing_power(
            implementation=actual_impl,
            context=context,
        ) if task_config else 0
        if CHECK_AUTH_TOKEN and computing_power <= 0:
            raise HTTPException(
                status_code=400,
                detail="该模型尚未配置算力，请在后台「实现方管理」中设置大于 0 的算力",
            )
        if CHECK_AUTH_TOKEN:
            headers = {'Authorization': f'Bearer {auth_token}'}
            #发起请求，检查算力是否充足
            success, message, response_data = await async_make_perseids_request(
                endpoint='user/check_computing_power',
                method='GET',
                headers=headers
            )
            if not success:
                raise HTTPException(
                    status_code=400, 
                    detail=message
                )
            
            # Check if computing power is sufficient
            user_computing_power = response_data.get('computing_power', 0)
            total_computing_power = computing_power * count
            user_id_from_token = response_data.get('user_id')
            if user_computing_power < total_computing_power:
                raise HTTPException(
                    status_code=400, 
                    detail="您的算力不足，无法生成图片"
                )
            if user_id_from_token != user_id:
                raise HTTPException(
                    status_code=400, 
                    detail="用户ID不匹配"
                )

        # Handle multiple images - capped at IMAGE_EDIT_MAX_REFERENCE_IMAGES (for enhanced model)
        # Support both file upload and URL list
        image_urls = []
        
        # 1. Process uploaded files
        if image:
            images_to_process = (
                image[:IMAGE_EDIT_MAX_REFERENCE_IMAGES]
                if len(image) > IMAGE_EDIT_MAX_REFERENCE_IMAGES
                else image
            )
            for img in images_to_process:
                if img.filename:  # Check if it's a real file
                    image_urls.append(await asyncio.to_thread(_save_uploaded_image, img))
        
        # 2. Process URL list (if provided)
        if ref_image_urls:
            urls = [url.strip() for url in ref_image_urls.split(',') if url.strip()]
            image_urls.extend(urls)  # 名额在归一化、去重之后统一截断

        if not image_urls:
            raise HTTPException(status_code=400, detail="At least one image is required (via file upload or URL)")

        # 参考图统一归一化为本站 /upload/ 相对路径后落库（host 无关存储）。
        # 13572 事故：存量绝对 URL（历史 meta 回灌 / 上传接口返回值 / LLM 拼造域名）
        # 若原样写入 ai_tools.image_path，会随重新编辑/重新生成链路继续扩散；
        # 消费链按 /upload/ 前缀做域名无关本地映射，相对路径即完备形态。
        # 归一化失败的项（真正的外部图片链接）保持原样——该接口也服务非 LLM
        # 直调方，不在接口层拒绝。
        image_urls = [normalize_site_upload_image_url(u) or u for u in image_urls]
        # 先去重再截断：同一张图以「绝对 URL + 相对路径」重复出现时，归一化后才是同一个
        # 地址；若先截断，重复项会占掉名额、挤掉后面的不同参考图（2026-12-12 任务 88870）。
        image_urls = dedupe_site_upload_image_urls(image_urls)[:IMAGE_EDIT_MAX_REFERENCE_IMAGES]

        logger.info(f"[image_edit] 提示词: {prompt} 参考图片列表 ({len(image_urls)}张): {image_urls}")
        
        # Submit tasks according to generation count
        project_ids = []
        for _ in range(count):
            #用uuid生成交易id
            transaction_id = str(uuid.uuid4())

            if CHECK_AUTH_TOKEN:
                #发起请求，扣除算力
                success, message, response_data = await async_make_perseids_request(
                    endpoint='user/calculate_computing_power',
                    method='POST',
                    headers=headers,
                    data={
                        "computing_power": computing_power,
                        "behavior": "deduct",
                        "transaction_id": transaction_id
                    }
                )
                if not success:
                    raise HTTPException(
                        status_code=400, 
                        detail=message
                    )

            # Create database record for each project
            if user_id:
                try:
                    # Store multiple image URLs as comma-separated string
                    image_path_str = ','.join(image_urls) if isinstance(image_urls, list) else image_urls
                    impl_id = get_implementation_id(actual_impl) if actual_impl else 0
                    id = await asyncio.to_thread(
                        AIToolsModel.create,
                        prompt=prompt,
                        user_id=user_id,
                        type=image_edit_type,  # 1-图片编辑
                        image_path=image_path_str,
                        ratio=ratio,
                        transaction_id=transaction_id,
                        status=AI_TOOL_STATUS_PENDING,
                        image_size=image_size,
                        extra_config=audited_extra_config,
                        implementation=impl_id,
                    )
                    await asyncio.to_thread(
                        TasksModel.create,
                        task_type=TASK_TYPE_GENERATE_VIDEO,
                        task_id=id,
                        status=TASK_STATUS_QUEUED
                    )
                    # 创建 param_prepare 流水线步骤（如人脸遮盖）
                    try:
                        from task.pipeline_processor import PipelineProcessor
                        await asyncio.to_thread(
                            PipelineProcessor.attach_param_prepare_if_needed, id, image_edit_type
                        )
                    except Exception as e:
                        logger.warning(f"Failed to create param_prepare steps for ai_tool {id}: {e}")
                    project_ids.append(id)
                except Exception as db_error:
                    logger.error(f"Failed to create database record: {db_error}")
                    # Don't fail the request if database insert fails

        return JSONResponse({
            "project_ids": project_ids,
            "status": "submitted",
            "image_urls": image_urls
        })
    except HTTPException:
        raise    
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/text-to-image")
@require_permission("image:text_to_image")
async def text_to_image(
    request: Request,
    prompt: str = Form(...),
    task_id: int = Form(..., description="Task type ID from task-configs API"),
    aspect_ratio: str = Form("9:16", description="Aspect ratio: 1:1, 2:3, 3:2, 3:4, 4:3, 4:5, 5:4, 9:16, 16:9, 21:9"),
    image_size: str = Form(None, description="Image resolution: 1K, 2K, 4K"),
    count: int = Form(1, ge=1, le=4, description="Generation count (1-4)"),
    user_id: int = Form(None, description="User ID"),
    auth_token: str = Form(None, description="Authentication token"),
    generation_snapshot: str = Form(None, description="Immutable media generation snapshot JSON"),
    extra_config: str = Form(None, description="Extra config JSON（如 gpt-image-2.6 的 output_format/quality）"),
):
    """
    Submit text-to-image task
    """
    try:
        # cookie 会话（阶段 3c）下前端 form 传不到 token 本体，为空时从 Authorization
        # 头取（cookie 翻译中间件已注入），保证算力检查/扣费正常执行
        auth_token = auth_token or extract_bearer_token(request.headers.get("authorization")) or ''
        # 通过 task_id 获取任务配置
        task_config = UnifiedConfigRegistry.get_by_id(task_id)
        if not task_config:
            raise HTTPException(status_code=400, detail=f"无效的 task_id: {task_id}")
        # 验证任务分类是否正确
        if task_config.category != TaskCategory.TEXT_TO_IMAGE and TaskCategory.TEXT_TO_IMAGE not in task_config.categories:
            raise HTTPException(status_code=400, detail=f"task_id {task_id} 不是文生图任务")
        
        text_to_image_type = task_id
        audited_extra_config = _generation_snapshot_extra_config(
            generation_snapshot,
            task_id=task_id,
            media_type=MediaGenerationType.IMAGE,
            mode=MediaGenerationMode.TEXT_TO_IMAGE,
            extra_config=extra_config,
        )
        from task.visual_drivers.driver_factory import VideoDriverFactory
        actual_impl = VideoDriverFactory.get_implementation_for_user(task_id, user_id)
        # 构建算力修饰符上下文（分辨率/画质/输出格式/帧数，GIF 特例与多米
        # 不透传 quality 的取舍见 build_image_task_billing_context），退费重算同入口
        context = build_image_task_billing_context(
            audited_extra_config,
            image_size=image_size,
            implementation=actual_impl,
        )
        computing_power = task_config.get_computing_power(
            implementation=actual_impl,
            context=context,
        ) if task_config else 0
        if CHECK_AUTH_TOKEN and computing_power <= 0:
            raise HTTPException(
                status_code=400,
                detail="该模型尚未配置算力，请在后台「实现方管理」中设置大于 0 的算力",
            )

        if CHECK_AUTH_TOKEN:
            headers = {'Authorization': f'Bearer {auth_token}'}
            # Check computing power
            success, message, response_data = await async_make_perseids_request(
                endpoint='user/check_computing_power',
                method='GET',
                headers=headers
            )
            if not success:
                raise HTTPException(
                    status_code=400, 
                    detail=message
                )
            
            # Check if computing power is sufficient
            user_computing_power = response_data.get('computing_power', 0)
            total_computing_power = computing_power * count
            user_id_from_token = response_data.get('user_id')
            if user_computing_power < total_computing_power:
                raise HTTPException(
                    status_code=400, 
                    detail=f"您的算力不足，需要 {total_computing_power} 算力，当前仅有 {user_computing_power} 算力"
                )
            if user_id_from_token != user_id:
                raise HTTPException(
                    status_code=400, 
                    detail="用户ID不匹配"
                )

        # Submit tasks according to generation count
        project_ids = []
        for _ in range(count):
            # Generate transaction ID
            transaction_id = str(uuid.uuid4())

            if CHECK_AUTH_TOKEN:
                # Deduct computing power
                success, message, response_data = await async_make_perseids_request(
                    endpoint='user/calculate_computing_power',
                    method='POST',
                    headers=headers,
                    data={
                        "computing_power": computing_power,
                        "behavior": "deduct",
                        "transaction_id": transaction_id
                    }
                )
                if not success:
                    raise HTTPException(
                        status_code=400, 
                        detail=message
                    )

            # Create database record (status=AI_TOOL_STATUS_PENDING, will be processed by scheduler)
            if user_id:
                try:
                    impl_id = get_implementation_id(actual_impl) if actual_impl else 0
                    id = await asyncio.to_thread(
                        AIToolsModel.create,
                        prompt=prompt,
                        user_id=user_id,
                        type=text_to_image_type,
                        ratio=aspect_ratio,
                        transaction_id=transaction_id,
                        status=AI_TOOL_STATUS_PENDING,
                        image_size=image_size,
                        extra_config=audited_extra_config,
                        implementation=impl_id,
                    )
                    await asyncio.to_thread(
                        TasksModel.create,
                        task_type=TASK_TYPE_GENERATE_VIDEO,
                        task_id=id,
                        status=TASK_STATUS_QUEUED
                    )
                    # 创建 param_prepare 流水线步骤
                    try:
                        from task.pipeline_processor import PipelineProcessor
                        await asyncio.to_thread(
                            PipelineProcessor.attach_param_prepare_if_needed, id, text_to_image_type
                        )
                    except Exception as e:
                        logger.warning(f"Failed to create param_prepare steps for ai_tool {id}: {e}")
                    project_ids.append(id)
                except Exception as db_error:
                    logger.error(f"Failed to create database record: {db_error}")
                    raise HTTPException(status_code=500, detail=f"创建数据库记录失败: {str(db_error)}")

        return JSONResponse({
            "project_ids": project_ids,
            "status": "submitted"
        })
    except HTTPException:
        raise    
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

async def _refund_failed_runninghub_task(task_record, auth_token: str, project_id: str) -> None:
    """失败任务的幂等退费（/api/runninghub-status v1/v2 轮询分支共用）。

    幂等防重复退费：本端点可被任意次轮询（前端停止轮询不是服务端控制），
    原实现每次轮询生成新 uuid，绕过 perseids 交易号去重，可对同一失败任务
    重复退费（实测 N 次轮询 = N 倍退费）。对齐后台退费路径（task/visual_task.py）
    的既有模式：已退费检查 + 由扣费流水号派生的退费流水号（refund-{原扣费流水号}）。
    """
    from utils.computing_power import (
        build_refund_transaction_id,
        is_already_refunded,
    )
    if is_already_refunded(task_record):
        logger.info(
            f"Task {project_id} already refunded (idempotent transaction), "
            f"skip repeated refund on status poll"
        )
        return
    transaction_id = build_refund_transaction_id(task_record) or str(uuid.uuid4())
    headers = {'Authorization': f'Bearer {auth_token}'}
    # 发起请求，获取用户ID
    success, message, response_data = await async_make_perseids_request(
        endpoint='user/get_user_id_by_auth_token',
        method='POST',
        headers=headers
    )
    if not success:
        raise HTTPException(status_code=400, detail=message)
    user_id_from_token = response_data.get('user_id')
    if user_id_from_token != task_record.user_id:
        raise HTTPException(status_code=400, detail="用户ID不匹配")
    # 发起请求，增加算力
    type = task_record.type
    task_config = TaskTypeRegistry.get(type)
    # 使用任务记录中的时长和 context 来计算正确的算力（支持按时长计费的任务和修饰符）
    context = build_context_from_task_record(task_record)
    impl_id = getattr(task_record, 'implementation', None)
    impl_name = get_implementation_name(impl_id) if impl_id else None
    implementation = (
        impl_name
        if impl_name and impl_name != 'unknown'
        else get_implementation_for_user(type, task_record.user_id)
    )
    computing_power = task_config.get_computing_power(
        duration=task_record.duration,
        implementation=implementation,
        context=context
    ) if task_config else 0
    success, message, response_data = await async_make_perseids_request(
        endpoint='user/calculate_computing_power',
        method='POST',
        headers=headers,
        data={
            "computing_power": computing_power,
            "behavior": "increase",
            "transaction_id": transaction_id
        }
    )
    if success:
        logger.info(f"Successfully refunded {computing_power} computing power for failed task {project_id}, transaction_id: {transaction_id}")
    else:
        logger.error(f"Failed to refund computing power: {message}")


@app.get("/api/runninghub-status/{project_id}")
@require_permission("image:view_status")
async def runninghub_status(
    request: Request,
    project_id: str,
    auth_token: Optional[str] = Query(None, description="Auth token for computing power refund")
):
    """
    Check the status of a runninghub task
    If task fails, will refund computing power
    """
    try:
        auth_token = extract_bearer_token(request.headers.get("authorization")) or auth_token
        task_record = await asyncio.to_thread(AIToolsModel.get_by_project_id, project_id)
        caller_user_id = getattr(request.state, "user_id", None)
        if not task_record or not caller_user_id or task_record.user_id != caller_user_id:
            raise HTTPException(status_code=404, detail="未找到对应的图片记录")
        client = RunningHubClient()
        status = await asyncio.to_thread(client.check_status, project_id)
        
        if status == TaskStatus.SUCCESS:
            # Get results
            results = await asyncio.to_thread(client.get_outputs, project_id)
            
            # Update database record with result_url
            if results:
                try:
                    result_url = results[0].file_url
                    await asyncio.to_thread(
                        AIToolsModel.transition_with_cdn_sync,
                        task_record.id,
                        [AI_TOOL_STATUS_PROCESSING, AI_TOOL_STATUS_DOWNLOADING],
                        AI_TOOL_STATUS_COMPLETED,
                        result_url=result_url,
                    )
                except Exception as db_error:
                    logger.error(f"Failed to update database record: {db_error}")
            
            return JSONResponse({
                "status": status.value,
                "results": [
                    {
                        "file_url": result.file_url,
                        "file_type": result.file_type,
                        "task_cost_time": result.task_cost_time,
                        "node_id": result.node_id
                    }
                    for result in results
                ]
            })
        elif status == TaskStatus.FAILED:
            failed_affected = await asyncio.to_thread(
                AIToolsModel.transition_status,
                task_record.id,
                list(AI_TOOL_ACTIVE_STATUSES),
                AI_TOOL_STATUS_FAILED,
            )
            if (failed_affected or task_record.status == AI_TOOL_STATUS_FAILED) and CHECK_AUTH_TOKEN and auth_token:
                # 幂等防重复退费（与 v2 分支共用，模式说明见函数 docstring）
                await _refund_failed_runninghub_task(task_record, auth_token, project_id)
            return JSONResponse({
                "status": status.value,
                "results": []
            })
        else:
            # RUNNING or QUEUED status
            return JSONResponse({
                "status": status.value,
                "results": []
            })

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to check runninghub status: {str(e)}")


async def _get_compose_status_payload(project_id: str, user_id: Optional[int]) -> Dict[str, Any]:
    """compose_<id> 状态聚合（数字人分段拼接）。

    对前端保持与 ai_tools 任务完全一致的响应结构（status/results/reason），
    前端的 project_id 是不透明字符串，无需任何改动。
    user_id 为当前认证用户：记录存在时先做 VIEW 属主校验（独立/共享空间
    语义统一走 ensure_resource_access），越权抛 403，不读成片地址。
    """
    from utils.cdn_util import CDNUtil

    try:
        compose_id = int(project_id[len(ComposeJobConstants.PROJECT_ID_PREFIX):])
    except (TypeError, ValueError):
        return {
            "project_id": project_id,
            "status": "NOT_FOUND",
            "results": [],
            "reason": "任务记录不存在",
            "is_content_violation": False,
        }

    job = await asyncio.to_thread(ComposeJobModel.get_by_id, compose_id)
    if not job:
        return {
            "project_id": project_id,
            "status": "NOT_FOUND",
            "results": [],
            "reason": "任务记录不存在",
            "is_content_violation": False,
        }

    ensure_resource_access(job, user_id, Action.VIEW, "任务")

    task_cost_time = 0
    if job.create_at:
        task_cost_time = int((datetime.now() - job.create_at).total_seconds())

    if job.status == ComposeJobStatus.COMPLETED:
        media_url, cdn_status = await asyncio.to_thread(
            CDNUtil.get_media_url, job.media_mapping_id, job.result_url
        )
        file_url = media_url or job.result_url
        if not file_url:
            # 成片地址缺失（脏数据/人工改库）：不能报 SUCCESS 空结果，前端会白屏
            return {
                "project_id": project_id,
                "status": "FAILED",
                "results": [],
                "reason": job.message or "拼接完成但成片地址缺失，请联系技术支持",
                "is_content_violation": False,
            }
        results_payload = [{
            "file_url": file_url,
            "result_url": job.result_url,
            "cdn_status": cdn_status,
            "task_cost_time": task_cost_time,
        }]
        return {
            "project_id": project_id,
            "status": "SUCCESS",
            "results": results_payload,
            "reason": None,
            "is_content_violation": False,
        }

    if job.status == ComposeJobStatus.FAILED:
        reason = job.message or "分段拼接失败"
        return {
            "project_id": project_id,
            "status": "FAILED",
            "results": [],
            "reason": reason,
            # 与普通任务路径一致：审核失败原因透传后，前端按内容违规 UI 展示
            "is_content_violation": is_content_moderation_user_message(reason),
        }

    # PENDING / COMPOSING：段仍在生成或正在拼接
    return {
        "project_id": project_id,
        "status": "RUNNING",
        "results": [],
        "reason": None,
        "is_content_violation": False,
    }


def _build_task_meta_payload(task_record) -> dict:
    """从 ai_tools 记录提取生成参数元数据（营销智能体结果卡展示/重新编辑/重新生成用）。

    字段缺失一律返回 None 而不是抛错：get-status 是高频轮询接口，
    元数据属于附加信息，任何字段异常都不能影响状态轮询主流程。
    """
    meta = {
        "task_type": None,          # unified_config 任务类型 ID（重新生成时作为 task_id 直接复用）
        "model_name": None,         # 模型显示名（UnifiedConfigRegistry）
        "ratio": None,
        "duration": None,           # 视频时长（秒）
        "image_size": None,         # 图片分辨率档位（1K/2K/4K）
        "resolution": None,         # 视频分辨率（extra_config.resolution，如 720P/1080P）
        "max_edge": None,           # 数字人最长边像素（extra_config.max_edge，重新生成重提用）
        "image_mode": None,         # 图生视频模式（first_last_frame/multi_reference）
        "enable_face_mask": None,
        "output_format": None,      # 图片输出格式（extra_config.output_format，如 png/gif/svg）
        "quality": None,            # 图片质量档位（extra_config.quality）
        "prompt": None,
        "reference_images": [],     # 多参考模式参考图 URL 列表（reference_images JSON）
        "frame_images": [],         # 首尾帧/图片编辑参考图 URL 列表（image_path 逗号分隔）
        "reference_video": None,
        "reference_audio": None,
        "create_time": None,
        "completed_time": None,
    }
    try:
        if not task_record:
            return meta
        record_dict = task_record.to_dict()
        meta["task_type"] = record_dict.get("type")
        meta["model_name"] = record_dict.get("model_name")
        meta["ratio"] = record_dict.get("ratio")
        meta["duration"] = record_dict.get("duration")
        meta["image_size"] = record_dict.get("image_size")
        meta["prompt"] = record_dict.get("prompt")
        meta["create_time"] = record_dict.get("create_time")
        meta["completed_time"] = record_dict.get("completed_time")
        meta["reference_video"] = record_dict.get("video_path")
        meta["reference_audio"] = record_dict.get("audio_path")
        if record_dict.get("reference_images"):
            try:
                parsed_refs = json.loads(record_dict["reference_images"])
                if isinstance(parsed_refs, list):
                    meta["reference_images"] = [
                        item.get("url") if isinstance(item, dict) else item
                        for item in parsed_refs
                        if (isinstance(item, dict) and item.get("url")) or isinstance(item, str)
                    ]
            except (TypeError, ValueError, json.JSONDecodeError):
                pass
        # image_path：图片编辑的参考图 / 图生视频首尾帧（逗号分隔 URL，见
        # /api/image-edit 与 /api/ai-app-run-image 落库逻辑），与 reference_images 分开返回
        if record_dict.get("image_path"):
            meta["frame_images"] = [
                u.strip() for u in str(record_dict["image_path"]).split(',') if u.strip()
            ]
        from model.ai_tools import parse_extra_config_dict
        extra = parse_extra_config_dict(record_dict.get("extra_config"))
        meta["resolution"] = extra.get("resolution")
        meta["max_edge"] = extra.get("max_edge")
        meta["image_mode"] = extra.get("image_mode")
        meta["enable_face_mask"] = bool(extra.get("enable_face_mask")) if "enable_face_mask" in extra else None
        meta["output_format"] = extra.get("output_format")
        meta["quality"] = extra.get("quality")
    except Exception as e:
        logger.warning(f"构建任务元数据失败（不影响状态轮询）: {e}")
    return meta


# 注意：路径参数名为 ai_tool_id，但实际接收的值是 project_id（ComfyUI 返回的任务 ID）。
# 前端和后台调度器传入的都是 project_id，不是 ai_tools 表的主键 ID。
# 历史原因导致参数名与实际含义不一致，调用时请注意。
@app.get("/api/get-status/{ai_tool_id}")
@require_permission("video:view_status")
async def get_status(
    request: Request,
    ai_tool_id: str,
    auth_token: Optional[str] = Query(None, description="Auth token for computing power refund")
):
    """
    Check the status of one or more AI tasks.
    - For a single ai_tool_id: returns the original shape {status, results, reason?}
    - For multiple ai_tool_ids (comma-separated): returns {tasks: [{ai_tool_id, status, results, reason}]}
    If task fails, will refund computing power.
    """
    try:
        ai_tool_ids = [pid.strip() for pid in ai_tool_id.split(",") if pid.strip()]
        if not ai_tool_ids:
            raise HTTPException(status_code=400, detail="ai_tool_id is required")

        caller_user_id = getattr(request.state, "user_id", None)
        tasks_response = []

        for ai_tool_id in ai_tool_ids:
            # 数字人分段拼接编排单：project_id 带 compose_ 前缀，聚合 compose_jobs 状态
            if ai_tool_id.startswith(ComposeJobConstants.PROJECT_ID_PREFIX):
                tasks_response.append(await _get_compose_status_payload(ai_tool_id, caller_user_id))
                continue

            # Query database to get task type
            task_record = await asyncio.to_thread(AIToolsModel.get_by_id, ai_tool_id)

            if not task_record:
                tasks_response.append({
                    "project_id": ai_tool_id,
                    "status": "NOT_FOUND",
                    "results": [],
                    "reason": "任务记录不存在",
                    "meta": None,
                })
                continue

            # 属主校验：读取状态/结果/CDN 地址前拦截越权（独立/共享空间语义
            # 统一走 ensure_resource_access）；批量时任一越权抛 403 整体失败。
            ensure_resource_access(task_record, caller_user_id, Action.VIEW, "任务")
            
            task_cost_time = 0
            if task_record.create_time:
                # Calculate time difference in seconds
                from datetime import datetime
                current_time = datetime.now()
                time_diff = current_time - task_record.create_time
                task_cost_time = int(time_diff.total_seconds())
            
            status = task_record.status
            reason = task_record.message
            status_str = "RUNNING"
            results_payload = []
            reason_payload = None

            # Update database based on status
            if status == AI_TOOL_STATUS_COMPLETED:  # Success
                from utils.cdn_util import CDNUtil, CDNStatus

                media_url, cdn_status = await asyncio.to_thread(
                    CDNUtil.get_media_url,
                    task_record.media_mapping_id,
                    task_record.result_url
                )

                if cdn_status == CDNStatus.READY:
                    # CDN 已完成，返回成功
                    status_str = "SUCCESS"
                    if media_url:
                        results_payload = [{
                            "file_url": media_url,
                            "result_url": task_record.result_url,
                            "cdn_status": cdn_status,
                            "task_cost_time": task_cost_time
                        }]
                elif cdn_status == CDNStatus.PENDING:
                    fallback_url = media_url or task_record.result_url
                    if fallback_url:
                        results_payload = [{
                            "file_url": fallback_url,
                            "result_url": task_record.result_url,
                            "cdn_status": cdn_status,
                            "task_cost_time": task_cost_time
                        }]
                    # CDN 还在处理中，返回等待状态
                    status_str = "SUCCESS"
                    logger.info(f"任务 {ai_tool_id} CDN 未完成，等待中")
                else:
                    # CDN 未启用或获取失败，使用本地 URL
                    status_str = "SUCCESS"
                    if media_url:
                        results_payload = [{
                            "file_url": media_url,
                            "result_url": task_record.result_url,
                            "cdn_status": cdn_status,
                            "task_cost_time": task_cost_time
                        }]

            elif status == -1:  # Failed
                status_str = "FAILED"
                reason_payload = reason
            elif status in (
                AI_TOOL_STATUS_PENDING,
                AI_TOOL_STATUS_SYNC_QUEUED,
                AI_TOOL_STATUS_WAITING_PARAM_PREPARE,
            ):
                # 排队中（尚未调用上游提交接口）：前端据此展示「取消排队」入口。
                # 预处理步骤在途时取消只记标识，状态仍是 4，对外报 CANCELLING。
                from task.queued_cancel import cancel_requested_flag
                if cancel_requested_flag(task_record):
                    status_str = "CANCELLING"
                else:
                    status_str = "QUEUED"
            elif status == AI_TOOL_STATUS_CANCELLED:
                status_str = "CANCELLED"
                reason_payload = reason or "任务已取消"

            tasks_response.append({
                "project_id": ai_tool_id,
                "status": status_str,
                "results": results_payload,
                "reason": reason_payload,
                # 失败原因是否命中内容审核违规（前端 ContentViolation 识别用）
                "is_content_violation": is_content_moderation_user_message(reason_payload),
                # 生成参数元数据（前端结果卡展示模型/时长/比例/分辨率与重新编辑/重新生成用）
                "meta": _build_task_meta_payload(task_record),
            })

        # Multiple project_ids: return list
        return JSONResponse({
            "tasks": tasks_response
        })

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to check task status: {str(e)}")


@app.post("/api/ai-tool/{ai_tool_id}/cancel")
@require_permission("video:view_status")
async def cancel_queued_ai_tool_task(
    request: Request,
    ai_tool_id: int,
):
    """
    取消排队中的 AI 任务（video_workflow 排队任务取消入口）。

    仅允许取消「尚未调用上游提交接口」的排队状态（PENDING / SYNC_QUEUED /
    WAITING_PARAM_PREPARE）。与调度器提交侧的条件更新（CAS）在同一行上互斥：
    取消先落库 → 调度器抢占必失败（不再调用上游）；调度器先抢占 → 取消返回 409。
    绝不出现「已取消的任务又被调用上游接口」。

    取消成功后：ai_tools/tasks 双表置 CANCELLED、未执行的 pipeline 步骤连带取消、
    幂等退还算力。
    """
    from model.ai_tools_log import AIToolsLogEvent
    from model.ai_tool_pipeline_steps import PipelineStepModel
    from task.queued_cancel import cancel_requested_flag, should_defer_cancel

    user_id = getattr(request.state, 'user_id', None)

    def _cancelled_payload(message: str):
        return {
            "code": 0,
            "message": message,
            "data": {"ai_tool_id": ai_tool_id, "status": "CANCELLED"},
        }

    def _cancelling_payload():
        return {
            "code": 0,
            "message": "取消中，当前步骤结束后退还算力",
            "data": {"ai_tool_id": ai_tool_id, "status": "CANCELLING"},
        }

    try:
        task_record = await asyncio.to_thread(AIToolsModel.get_by_id, ai_tool_id)
        if not task_record:
            raise HTTPException(status_code=404, detail="任务不存在")

        if user_id is not None and task_record.user_id and task_record.user_id != user_id:
            raise HTTPException(status_code=403, detail="无权取消该任务")

        if task_record.status == AI_TOOL_STATUS_CANCELLED:
            return _cancelled_payload("任务已取消")

        # 预处理步骤已经在跑：只记取消标识，等该步骤结束后再改终态并退款。
        # 再次点击且标识已在、状态仍是 4 时同样返回 CANCELLING，不报 409。
        has_processing = False
        if task_record.status == AI_TOOL_STATUS_WAITING_PARAM_PREPARE:
            has_processing = await asyncio.to_thread(
                PipelineStepModel.has_processing_for_ai_tool, ai_tool_id
            )
        if should_defer_cancel(task_record, has_processing):
            if not cancel_requested_flag(task_record):
                flagged = await asyncio.to_thread(
                    AIToolsModel.request_cancel,
                    ai_tool_id,
                    AI_TOOL_STATUS_WAITING_PARAM_PREPARE,
                )
                if flagged == 0:
                    fresh = await asyncio.to_thread(AIToolsModel.get_by_id, ai_tool_id)
                    if fresh and fresh.status == AI_TOOL_STATUS_CANCELLED:
                        return _cancelled_payload("任务已取消")
                    if not fresh or not cancel_requested_flag(fresh):
                        task_record = fresh or task_record
                    else:
                        return _cancelling_payload()
                else:
                    await asyncio.to_thread(
                        AIToolsLogModel.log, ai_tool_id, AIToolsLogEvent.USER_CANCELLED,
                        user_id=task_record.user_id,
                        status_to=task_record.status,
                        message="用户请求取消，等待当前预处理步骤结束",
                    )
                    return _cancelling_payload()
            else:
                return _cancelling_payload()

        # 核心互斥：仅当仍处于可取消的排队状态时才置 CANCELLED（affected=0 → 已开始/已完成）
        affected = await asyncio.to_thread(
            AIToolsModel.transition_status,
            ai_tool_id,
            list(AI_TOOL_CANCELLABLE_STATUSES),
            AI_TOOL_STATUS_CANCELLED,
            message="任务已被用户取消",
            completed_time=datetime.now(),
        )
        if affected == 0:
            return JSONResponse(
                status_code=409,
                content={
                    "code": -1,
                    "message": "任务已开始生成或已结束，无法取消",
                    "data": {"ai_tool_id": ai_tool_id},
                },
            )

        # ai_tools 已权威迁移，tasks 同步置 CANCELLED（调度器查询 [0,1] 不再拾取；
        # 极端时序下 tasks 已被置 1，此处覆盖为 -2 后调度器本轮提交前 CAS 仍会失败）
        await asyncio.to_thread(
            TasksModel.update_by_task_id, ai_tool_id, status=TASK_STATUS_CANCELLED
        )

        # 未执行的预处理步骤连带取消（已在执行的步骤自然结束，结果由终态检查丢弃）
        try:
            await asyncio.to_thread(
                PipelineStepModel.cancel_pending_steps_by_ai_tool, ai_tool_id
            )
        except Exception as e:
            logger.warning(f"Cancel pipeline steps for ai_tool {ai_tool_id} failed: {e}")

        await asyncio.to_thread(
            AIToolsLogModel.log, ai_tool_id, AIToolsLogEvent.USER_CANCELLED,
            user_id=task_record.user_id,
            status_to=AI_TOOL_STATUS_CANCELLED,
            message="用户取消排队任务",
        )

        # 幂等退费（refund-{原扣费流水号}，重复调用自动跳过）；
        # 退款内含同步 HTTP，放线程池避免阻塞事件循环（AGENTS.md 第1条）。
        # 返回值语义：True=成功/幂等跳过/无扣费主体；False=退费尝试失败或金额
        # 无法解析 → 响应明示「退款处理中」，依赖上线对账名单人工补偿。
        from task.visual_task import _refund_computing_power
        from task.queued_cancel import apply_cancel_refund_result
        refund_done = False
        try:
            refund_done = await asyncio.to_thread(
                _refund_computing_power, task_record, "用户取消排队任务")
        except Exception as e:
            logger.error(f"Refund for cancelled ai_tool {ai_tool_id} failed: {e}")
            refund_done = False
        if not refund_done:
            await asyncio.to_thread(apply_cancel_refund_result, ai_tool_id, False)

        return {
            "code": 0,
            "message": "任务已取消" + ("" if refund_done else "（退款处理中，如未到账请联系客服）"),
            "data": {"ai_tool_id": ai_tool_id, "status": "CANCELLED"},
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to cancel ai_tool {ai_tool_id}: {e}")
        raise HTTPException(status_code=500, detail=f"取消任务失败: {str(e)}")


@app.post("/api/ai-app-run")
@require_permission("image:ai_app_run")
async def ai_app_run(
    request: Request,
    prompt: str = Form(..., description="Text prompt for the AI app"),
    # ⚠️ 命名陷阱：task_id 实际是任务类型配置 ID（如 TaskTypeId.SORA2_TEXT_TO_VIDEO），
    # 不是运行时的任务 ID。来自 unified_config 中的配置项主键。
    task_id: int = Form(TaskTypeId.SORA2_TEXT_TO_VIDEO, description="Task type ID, defaults to SORA2_TEXT_TO_VIDEO"),
    ratio: str = Form("9:16", description="Aspect ratio: 9:16, 16:9"),
    duration_seconds: int = Form(15, description="Duration in seconds"),
    count: int = Form(1, ge=1, le=4, description="Generation count (1-4)"),
    user_id: int = Form(None, description="User ID"),
    auth_token: str = Form(None, description="Authentication token"),
    resolution: Optional[str] = Form(None, description="视频分辨率，如 720P、1080P（可选）"),
    generation_snapshot: str = Form(None, description="Immutable media generation snapshot JSON"),
):
    """
    文生视频任务提交接口。
    """
    try:
        # cookie 会话（阶段 3c）下前端 form 传不到 token 本体，为空时从 Authorization
        # 头取（cookie 翻译中间件已注入），保证算力检查/扣费正常执行
        auth_token = auth_token or extract_bearer_token(request.headers.get("authorization")) or ''
        # 通过 task_id 获取任务配置
        task_config = UnifiedConfigRegistry.get_by_id(task_id)
        if not task_config:
            raise HTTPException(status_code=400, detail=f"无效的 task_id: {task_id}")
        # 验证任务分类是否正确（支持主分类和附加分类）
        supported_categories = [task_config.category] + task_config.categories
        if TaskCategory.TEXT_TO_VIDEO not in supported_categories:
            raise HTTPException(status_code=400, detail=f"task_id {task_id} 不是文生视频任务")
        
        text_to_video_type = task_id
        from task.visual_drivers.driver_factory import VideoDriverFactory
        actual_impl = VideoDriverFactory.get_implementation_for_user(task_id, user_id)
        resolution = validate_video_resolution(resolution, actual_impl)
        base_extra_config = {}
        if resolution:
            base_extra_config[VIDEO_RESOLUTION_EXTRA_CONFIG_KEY] = resolution
        audited_extra_config = _generation_snapshot_extra_config(
            generation_snapshot,
            task_id=task_id,
            media_type=MediaGenerationType.VIDEO,
            mode=MediaGenerationMode.TEXT_TO_VIDEO,
            extra_config=json.dumps(base_extra_config, ensure_ascii=False),
        )
        context = {}
        if resolution:
            context['resolution'] = resolution

        # 根据时长获取算力（优先任务配置，回退到实现方配置）
        computing_power = task_config.get_computing_power(
            duration=duration_seconds,
            implementation=actual_impl,
            context=context
        )
        if CHECK_AUTH_TOKEN:
            headers = {'Authorization': f'Bearer {auth_token}'}
            #发起请求，检查算力是否充足
            success, message, response_data = await async_make_perseids_request(
                endpoint='user/check_computing_power',
                method='GET',
                headers=headers
            )
            if not success:
                raise HTTPException(
                    status_code=400, 
                    detail=message
                )
            
            # Check if computing power is sufficient
            user_computing_power = response_data.get('computing_power', 0)
            total_computing_power = computing_power * count
            user_id_from_token = response_data.get('user_id')
            if user_computing_power < total_computing_power:
                raise HTTPException(
                    status_code=400, 
                    detail="您的算力不足，无法生成视频"
                )
            if user_id_from_token != user_id:
                raise HTTPException(
                    status_code=400, 
                    detail="用户ID不匹配"
                )
            
            
        project_ids = []

        # Submit tasks according to generation count
        for _ in range(count):
            # 用uuid生成交易id
            transaction_id = str(uuid.uuid4())
            if CHECK_AUTH_TOKEN:
                #发起请求，增加算力
                success, message, response_data = await async_make_perseids_request(
                    endpoint='user/calculate_computing_power',
                    method='POST',
                    headers=headers,
                    data={
                        "computing_power": computing_power,
                        "behavior": "deduct",
                        "transaction_id": transaction_id
                    }
                )
                if not success:
                    raise HTTPException(
                        status_code=400, 
                        detail=message
                    )

            # Create database record for each project
            if user_id:
                try:
                    impl_id = get_implementation_id(actual_impl) if actual_impl else 0

                    id = await asyncio.to_thread(
                        AIToolsModel.create,
                        prompt=prompt,
                        user_id=user_id,
                        type=text_to_video_type,
                        ratio=ratio,
                        transaction_id=transaction_id,
                        duration=duration_seconds,
                        status=AI_TOOL_STATUS_PENDING,
                        extra_config=audited_extra_config,
                        implementation=impl_id
                    )
                    await asyncio.to_thread(
                        TasksModel.create,
                        task_type=TASK_TYPE_GENERATE_VIDEO,
                        task_id=id,
                        status=TASK_STATUS_QUEUED
                    )
                    # 创建 param_prepare 流水线步骤
                    try:
                        from task.pipeline_processor import PipelineProcessor
                        await asyncio.to_thread(
                            PipelineProcessor.attach_param_prepare_if_needed, id, text_to_video_type
                        )
                    except Exception as e:
                        logger.warning(f"Failed to create param_prepare steps for ai_tool {id}: {e}")
                    project_ids.append(id)
                except Exception as db_error:
                    logger.error(f"Failed to create database record: {db_error}")
                    # Don't fail the request if database insert fails

        return JSONResponse({
            "success": True,
            "project_ids": project_ids,
            "status": "submitted"
        })
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to submit AI app task: {str(e)}")

@app.post("/api/ai-app-run-image")
@require_permission("image:ai_app_run")
async def ai_app_run_image(
    request: Request,
    prompt: str = Form(..., description="Text prompt for the AI app"),
    task_id: int = Form(..., description="Task type ID from task-configs API"),
    images: List[UploadFile] = File(None, description="Image files for the AI app (1-5 images)"),
    reference_images: List[UploadFile] = File(None, description="Reference image files (for first_last_with_ref mode, 0-3 images)"),
    image_urls: str = Form(None, description="Comma-separated image URLs (alternative to uploading files)"),
    ratio: str = Form("9:16", description="Aspect ratio: 9:16, 16:9, 3:4, 1:1, 4:3"),
    duration_seconds: int = Form(5, description="Duration in seconds"),
    count: int = Form(1, ge=1, le=4, description="Generation count (1-4)"),
    user_id: int = Form(None, description="User ID"),
    auth_token: str = Form(None, description="Authentication token"),
    image_mode: str = Form("first_last_frame", description="Image mode: first_last_frame, multi_reference, first_last_with_ref"),
    reference_image_urls: str = Form(None, description="Comma-separated reference image URLs (for multi_reference or first_last_with_ref mode)"),
    audio: UploadFile = File(None, description="Reference audio file (optional)"),
    video: UploadFile = File(None, description="Reference video file (optional)"),
    audio_urls: str = Form(None, description="Comma-separated reference audio URLs (alternative to uploading audio file)"),
    video_urls: str = Form(None, description="Comma-separated reference video URLs (alternative to uploading video file)"),
    media_references: Optional[str] = Form(None, description="JSON array of media references for @ mention resolution"),
    resolution: Optional[str] = Form(None, description="视频分辨率，如 720P、1080P（可选）"),
    enable_face_mask: bool = Form(False, description="是否启用人脸遮盖预处理（仅 Seedance 2.0 系列商业版生效，默认关闭）"),
    face_mask_reference_urls: Optional[str] = Form(None, description="允许人脸遮盖的参考图 URL 白名单（逗号分隔，仅角色参考图；未传则全部参考图遮盖）"),
    generation_snapshot: str = Form(None, description="Immutable media generation snapshot JSON"),
):
    """
    Submit image to video task.
    
    Supports three image modes:
    1. first_last_frame (default): First image is start frame, second (if any) is end frame
    2. multi_reference: All images act as reference images
    3. first_last_with_ref: First image is start frame, last is end frame, middle images are references
    
    Image input options:
    - Upload images via 'images' parameter
    - Provide comma-separated URLs via 'image_urls' parameter
    - For reference images, use 'reference_image_urls' parameter
    - For reference audio, use 'audio' parameter
    - For reference video, use 'video' parameter
    """
    try:
        # cookie 会话（阶段 3c）下前端 form 传不到 token 本体，为空时从 Authorization
        # 头取（cookie 翻译中间件已注入），保证算力检查/扣费正常执行
        auth_token = auth_token or extract_bearer_token(request.headers.get("authorization")) or ''
        # 旧路线兼容：类型 50（minimax_h3_kfr，首帧参考混合）已硬禁用，不再创建。
        # 旧页面仍提交 50 时翻译成类型 37（参考生）即可——首帧参考混合实现方是 37
        # 的排序首位默认实现方，正常解析结果与旧 force 等价（用户固定其他实现方时
        # 尊重固定），并打警告日志。
        from task.visual_drivers.driver_factory import VideoDriverFactory
        try:
            if int(task_id) == int(TaskTypeId.MINIMAX_H3_KEYFRAME_REF_TO_VIDEO):
                logger.warning(
                    "Legacy minimax_h3_kfr (type=50) submit by user %s: re-recording as type=37",
                    user_id,
                )
                task_id = int(TaskTypeId.MINIMAX_H3_REFERENCE_TO_VIDEO)
        except (TypeError, ValueError):
            pass
        # 通过 task_id 获取任务配置
        task_config = UnifiedConfigRegistry.get_by_id(task_id)
        if not task_config:
            raise HTTPException(status_code=400, detail=f"无效的 task_id: {task_id}")
        # 验证任务分类是否正确（支持图生视频和数字人）
        if task_config.category not in [TaskCategory.IMAGE_TO_VIDEO, TaskCategory.DIGITAL_HUMAN]:
            raise HTTPException(status_code=400, detail=f"task_id {task_id} 不是图生视频或数字人任务")

        # 分辨率按任务运行时实现方的支持列表校验（并集）：参考生视频任务
        # （如 minimax_h3_r2v）只支持 480P/720P，旧前端/旧工作流可能残留首帧模型
        # 的高档位（如 1080P/4K）提交进来，此前驱动静默回落 720P，成片分辨率与
        # 用户选择不一致。这里明确拒绝并提示合法档位。任务无任何实现方声明
        # 分辨率列表（如 wan22/sora2 等老模型）时不校验，保持原行为。
        if resolution:
            try:
                impls_info = task_config._get_implementations_info()
                if not impls_info and getattr(task_config, 'implementation', None):
                    # 与 to_frontend_dict 同口径：运行时实现方全被过滤时回落默认
                    # 实现方的静态能力声明，分辨率档位校验不失效
                    impl_cfg = UnifiedConfigRegistry.get_implementation(task_config.implementation)
                    impls_info = (
                        [{'supported_video_resolutions': impl_cfg.supported_video_resolutions}]
                        if impl_cfg is not None else []
                    )
                supported_res_values = set()
                for impl_info in impls_info:
                    for item in impl_info.get('supported_video_resolutions') or []:
                        v = str((item or {}).get('value') or '').strip().upper()
                        if v:
                            supported_res_values.add(v)
            except Exception as e:
                logger.warning(f"分辨率支持列表校验失败，放行不阻断: {e}")
                supported_res_values = set()
            if supported_res_values and str(resolution).strip().upper() not in supported_res_values:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"该模型不支持分辨率 {resolution}，仅支持："
                        + "/".join(sorted(supported_res_values))
                    ),
                )

        image_to_video_type = task_id

        # 验证 image_mode 参数
        valid_image_modes = ['first_last_frame', 'multi_reference', 'first_last_with_ref']
        if image_mode not in valid_image_modes:
            raise HTTPException(status_code=400, detail=f"无效的 image_mode: {image_mode}，合法值: {valid_image_modes}")

        # 记录输入的图片信息
        logger.info(f"AI app run image request - prompt: {prompt}, task_id: {task_id}, ratio: {ratio}, duration: {duration_seconds}, count: {count}, user_id: {user_id}, image_mode: {image_mode}, resolution: {resolution}")

        # 解析 @ 引用（如果有 media_references）
        media_refs_map = {}  # {displayName: fileUrl}
        if media_references:
            try:
                refs = json.loads(media_references)
                if isinstance(refs, list):
                    for r in refs:
                        if r.get('displayName') and r.get('fileUrl'):
                            media_refs_map[r['displayName']] = r['fileUrl']
                    logger.info(f"Media references: {list(media_refs_map.keys())}")
            except (json.JSONDecodeError, TypeError):
                pass
        
        if image_urls:
            url_list = [url.strip() for url in image_urls.split(',') if url.strip()]
            logger.info(f"Input mode: image_urls, URLs: {url_list}")
        elif images and len(images) > 0:
            image_info = []
            for img in images:
                image_info.append(f"filename: {img.filename}, content_type: {img.content_type}, size: {getattr(img, 'size', 'unknown')}")
            logger.info(f"Input mode: uploaded images, count: {len(images)}, details: {image_info}")
        else:
            logger.warning("No image input provided")
        
        
        # 根据 image_mode 处理图片
        image_path = None  # 首尾帧图片
        reference_images_json = None  # 参考图 JSON
        
        # 获取主图片列表（上传或URL）
        # 张数不在此硬编码拒绝（旧版写死 5 张，误杀 Seedance 2.5 等 max_multi_ref_images=30
        # 的模型）；按 image_mode 用 task_config.max_multi_ref_images 统一校验在下方分支进行
        main_image_list = []
        if image_urls:
            main_image_list = [url.strip() for url in image_urls.split(',') if url.strip()]
        elif images and len(images) > 0:
            for img in images:
                saved_url = await asyncio.to_thread(_save_uploaded_image, img)
                main_image_list.append(saved_url)

        # 获取参考图列表
        ref_image_list = []
        if reference_image_urls:
            ref_image_list = [url.strip() for url in reference_image_urls.split(',') if url.strip()]
        elif reference_images and len(reference_images) > 0:
            # 处理上传的参考图文件（张数校验同主图，见下方模式分支）
            for ref_img in reference_images:
                saved_url = await asyncio.to_thread(_save_uploaded_image, ref_img)
                ref_image_list.append(saved_url)

        # 提交前校验：声称是本站上传文件的图片 URL 必须真实存在。
        # LLM/前端可能传入幻觉路径（如 /upload/asset_library/xxx.png），缺失文件
        # 会拖到驱动层上传图床时才失败——任务白建、算力白扣，用户只看到"服务异常"。
        # 在扣费/建任务之前 400 拒绝，把可纠正的错误直接还给调用方。
        from utils.image_upload_utils import find_missing_local_image_urls
        missing_image_urls = await find_missing_local_image_urls(
            main_image_list + ref_image_list, get_config()
        )
        if missing_image_urls:
            raise HTTPException(
                status_code=400,
                detail=f"图片不存在或已被删除，请重新上传或选择有效图片: {', '.join(missing_image_urls)}"
            )

        # 纯音视频参考（无图片）：模型支持参考音视频时，自动改判为多参考模式放行
        # 后续 multi_reference 分支已对 supports_ref_audio_video=True 放行空参考图，
        # 驱动 MULTI_REFERENCE 分支会据此下发 reference_audio/reference_video。
        has_ref_media = bool(audio_urls or audio or video_urls or video)
        if (image_mode == 'first_last_frame' and not main_image_list
                and has_ref_media and task_config.supports_ref_audio_video):
            image_mode = 'multi_reference'

        # 根据模式处理图片
        if image_mode == 'first_last_frame':
            # 首尾帧模式：所有图片存入 image_path
            if not main_image_list:
                raise HTTPException(status_code=400, detail="首尾帧模式需要至少1张图片")
            if len(main_image_list) > 2:
                raise HTTPException(status_code=400, detail="首尾帧模式最多支持2张图片（首帧和尾帧）")
            image_path = ','.join(main_image_list)
            
        elif image_mode == 'multi_reference':
            # 多参考图模式：所有图片存入 reference_images
            all_refs = main_image_list + ref_image_list
            # 参考图总量按模型配置校验（Seedance 2.5 为 30 张，其余模型 3~10 张不等），
            # 上传与 URL 两个来源在此统一兜底
            if len(all_refs) > task_config.max_multi_ref_images:
                raise HTTPException(status_code=400, detail=f"多参考图模式最多允许 {task_config.max_multi_ref_images} 张图片")
            if not all_refs and not task_config.supports_ref_audio_video:
                raise HTTPException(status_code=400, detail="多参考图模式需要至少1张参考图")
            reference_images_json = json.dumps(all_refs) if all_refs else None

        elif image_mode == 'first_last_with_ref':
            # 首尾帧+参考图模式
            if len(main_image_list) < 2:
                raise HTTPException(status_code=400, detail="首尾帧+参考图模式需要至少2张图片（首帧和尾帧）")
            # 第一张和最后一张作为首尾帧
            first_frame = main_image_list[0]
            last_frame = main_image_list[-1]
            image_path = f"{first_frame},{last_frame}"
            # 中间的图片 + 额外参考图作为参考图
            middle_refs = main_image_list[1:-1] if len(main_image_list) > 2 else []
            all_refs = middle_refs + ref_image_list
            # 参考图总量同样按模型配置校验
            if len(all_refs) > task_config.max_multi_ref_images:
                raise HTTPException(status_code=400, detail=f"参考图最多允许 {task_config.max_multi_ref_images} 张图片")
            if all_refs:
                reference_images_json = json.dumps(all_refs)

        # 处理音频和视频文件/URL
        audio_path = None
        video_path = None
        if audio_urls:
            audio_path = audio_urls.strip()
            logger.info(f"Using reference audio URL: {audio_path}")
        elif audio:
            audio_path = await asyncio.to_thread(_save_uploaded_image, audio)
            logger.info(f"Saved reference audio: {audio_path}")
        if video_urls:
            video_path = video_urls.strip()
            logger.info(f"Using reference video URL: {video_path}")
        elif video:
            video_path = await asyncio.to_thread(_save_uploaded_image, video)
            logger.info(f"Saved reference video: {video_path}")

        # 实现方解析（偏好 → 排序 → 默认）。带参考视频时跳过没有视频槽的实现方
        # （首帧参考混合、AutoDL 参考生），改选能用上视频的实现方。
        # 解析失败（含固定了不支持该输入的供应商）在扣费和建任务之前返回中文原因。
        # 失败原因必须跟这次调用一起返回：to_thread 回来后再读类变量会被别的请求覆盖。
        compat_tool = SimpleNamespace(
            prompt=prompt,
            image_path=image_path,
            video_path=video_path,
            audio_path=audio_path,
            reference_images=reference_images_json,
            extra_config=None,
            duration=duration_seconds,
            ratio=ratio,
            user_id=user_id,
        )

        def _resolve_video_impl():
            return VideoDriverFactory.resolve_implementation_for_user(
                task_id, user_id, compatibility_tool=compat_tool,
            )

        actual_impl, create_error = await asyncio.to_thread(_resolve_video_impl)
        if not actual_impl:
            create_error = create_error or {}
            raise HTTPException(
                status_code=400,
                detail=str(create_error.get("message") or "没有可用的实现方"),
            )
        resolution = validate_video_resolution(resolution, actual_impl)

        # 时长档位校验：超出任务级基线档位的时长，仅实际将使用的实现方也支持时才放行
        # （如 H3 的 11-15s 仅 AutoDL 支持——实测可出片；RunningHub webapp 该段有显存
        # OOM 风险且算力表无档，不放行，避免提交后随机失败或算力计错档）
        duration_ok, duration_reject_reason = UnifiedConfigRegistry.is_duration_supported_for_implementation(
            task_config, duration_seconds, actual_impl,
        )
        if not duration_ok:
            raise HTTPException(status_code=400, detail=duration_reject_reason)

        # 数字人（DIGITAL_HUMAN）与图生视频/参考生视频是不同品类：
        # 其 audio 是「对口型说话音频」必选输入，不是 reference_to_video 的参考素材。
        # 若走 determine_mode，有 audio 会被判成 reference_to_video，进而被
        # validate_model 以「模型不支持 reference_to_video」拒绝（MODEL_MODE_UNSUPPORTED）。

        # 解析实际命中实现方的真人素材处理模式（中转站级三选一配置）：
        # face_mask=本地遮盖预处理；asset_library=真人库 asset:// 引用；
        # param_pass=human_review 参数直传（网关服务端审核）。face_mask 之外的
        # 模式勾选人脸处理时跳过本地遮盖预处理，由驱动侧按模式分派，不再注入
        # human_review 标记（重试切换实现方后按新实现方模式现场重算，无残留）。
        impl_human_asset_mode = VideoDriverFactory.resolve_human_asset_mode(actual_impl)
        impl_uses_local_face_mask = impl_human_asset_mode == SEEDANCE_HUMAN_ASSET_MODE_FACE_MASK

        base_extra_config = {IMAGE_MODE_EXTRA_CONFIG_KEY: image_mode}
        # 用户勾选意图随任务流转：驱动侧真人素材三模式（asset_library 上传真人库 /
        # param_pass 注 human_review）以 extra_config.enable_face_mask 为决策依据；
        # face_mask 本地遮盖仍由下方 need_pipeline_steps 判定，不依赖此键。
        # 三模式改造后此键漏写，直提交入口勾「处理人脸」对 asset_library/param_pass
        # 实现方失效（素材直传触发上游真人风控 400，事故任务 246）
        base_extra_config['enable_face_mask'] = bool(enable_face_mask)
        # 人脸遮盖白名单：参考生视频的参考图混合角色/场景/道具，人脸遮盖只对
        # 角色参考图有意义；前端（video_workflow 分镜组/分镜/图生视频节点）收集
        # 参考图时已知类型，把角色图 URL 传入。未传时保持旧行为（全部参考图遮盖）。
        if enable_face_mask and face_mask_reference_urls:
            whitelist_urls = [u.strip() for u in face_mask_reference_urls.split(',') if u.strip()]
            if whitelist_urls:
                base_extra_config[FaceMaskPromptConstants.REFERENCE_URLS_WHITELIST_EXTRA_CONFIG_KEY] = whitelist_urls
        if resolution:
            base_extra_config[VIDEO_RESOLUTION_EXTRA_CONFIG_KEY] = resolution
        # 视频编辑任务（Seedance 2.5 + 参考视频）：计费时长改按参考视频总时长吸附档位。
        # 输出时长由参考视频决定（驱动下发 duration=-1），用户输入时长不参与计费；
        # 探测失败回退用户输入。同步探测（URL 下载 + ffprobe），to_thread 包装
        # 避免阻塞事件循环（AGENTS.md 规则1）。
        billing_duration, billing_duration_source = await asyncio.to_thread(
            resolve_video_edit_billing_duration,
            image_to_video_type,
            video_path,
            duration_seconds,
        )
        if billing_duration_source == BILLING_DURATION_SOURCE_REFERENCE_VIDEO:
            # 审计字段随 extra_config 落库：追溯每笔计费时长的来源与用户原始输入
            base_extra_config['user_duration_seconds'] = duration_seconds
            base_extra_config['billing_duration_source'] = billing_duration_source
        if task_config.category == TaskCategory.DIGITAL_HUMAN:
            if not audio_path:
                raise HTTPException(status_code=400, detail="数字人任务需要提供说话音频（audio 或 audio_urls）")
            if not main_image_list:
                raise HTTPException(status_code=400, detail="数字人任务需要提供角色图片")
            snapshot = None
            if generation_snapshot:
                try:
                    snapshot = (
                        json.loads(generation_snapshot)
                        if isinstance(generation_snapshot, str)
                        else generation_snapshot
                    )
                except (TypeError, json.JSONDecodeError):
                    raise HTTPException(status_code=400, detail="generation_snapshot 必须是 JSON 对象")
                if not isinstance(snapshot, dict):
                    raise HTTPException(status_code=400, detail="generation_snapshot 必须是 JSON 对象")
            if snapshot is None:
                snapshot = {
                    "schema_version": 1,
                    "surface": "direct_api",
                    "media_type": MediaGenerationType.VIDEO,
                    "mode": TaskCategory.DIGITAL_HUMAN,
                    "model_source": "request",
                    "task_id": int(task_id),
                    "model_key": task_config.key,
                    "model_name": task_config.name,
                }
            base_extra_config["generation_snapshot"] = snapshot
            audited_extra_config = json.dumps(base_extra_config, ensure_ascii=False)
        else:
            generation_mode = MediaGenerationPreferenceService.determine_mode(
                MediaGenerationType.VIDEO,
                image_urls=main_image_list,
                reference_image_urls=ref_image_list,
                video_urls=video_path,
                audio_urls=audio_path,
                image_mode=image_mode,
            )
            audited_extra_config = _generation_snapshot_extra_config(
                generation_snapshot,
                task_id=task_id,
                media_type=MediaGenerationType.VIDEO,
                mode=generation_mode,
                image_mode=image_mode,
                has_reference_audio_video=bool(video_path or audio_path),
                extra_config=json.dumps(base_extra_config, ensure_ascii=False),
            )

        # 根据 image_mode 和图片数量构建 context，用于算力修饰符计算
        context = {}
        if image_mode == 'first_last_frame' and main_image_list and len(main_image_list) > 1:
            # 首尾帧模式且有2张图时，使用 first_last_with_tail
            context['image_mode'] = 'first_last_with_tail'
        elif image_mode:
            context['image_mode'] = image_mode
        if resolution:
            context['resolution'] = resolution

        # 根据时长和 context 获取算力（优先任务配置，回退到实现方配置）
        # 视频编辑任务 billing_duration 已按参考视频总时长吸附档位，其余任务等于用户输入
        computing_power = task_config.get_computing_power(
            duration=billing_duration,
            implementation=actual_impl,
            context=context
        )

        # 为了向后兼容，设置 image_url 用于日志和响应
        image_url = image_path or (main_image_list[0] if main_image_list else None)

        # 记录最终使用的图片URL
        logger.info(f"Final image URL for processing: {image_url}")
        
        if CHECK_AUTH_TOKEN:
            headers = {'Authorization': f'Bearer {auth_token}'}
            #发起请求，检查算力是否充足
            success, message, response_data = await async_make_perseids_request(
                endpoint='user/check_computing_power',
                method='GET',
                headers=headers
            )
            if not success:
                raise HTTPException(
                    status_code=400, 
                    detail=message
                )
            
            # Check if computing power is sufficient for all generations
            user_computing_power = response_data.get('computing_power', 0)
            total_computing_power = computing_power * count
            user_id_from_token = response_data.get('user_id')
            if user_computing_power < total_computing_power:
                raise HTTPException(
                    status_code=400, 
                    detail=f"您的算力不足，需要 {total_computing_power} 算力，当前仅有 {user_computing_power} 算力"
                )
            if user_id_from_token != user_id:
                raise HTTPException(
                    status_code=400, 
                    detail="用户ID不匹配"
                )
        
        project_ids = []
        
        # Loop to create multiple tasks
        for i in range(count):
            try:
                # Generate unique transaction ID for each task
                transaction_id = str(uuid.uuid4())
                
                # Deduct computing power for each task
                if CHECK_AUTH_TOKEN:
                    success, message, response_data = await async_make_perseids_request(
                        endpoint='user/calculate_computing_power',
                        method='POST',
                        headers=headers,
                        data={
                            "computing_power": computing_power,
                            "behavior": "deduct",
                            "transaction_id": transaction_id
                        }
                    )
                    if not success:
                        logger.error(f"Task {i+1} computing power deduction failed: {message}")
                        # Continue anyway, as task is already submitted
                
                # Create database record for each task
                if user_id:
                    try:
                        impl_id = get_implementation_id(actual_impl) if actual_impl else 0

                        # 判断是否需要创建人脸遮盖或 H3/可灵提示词优化 pipeline steps
                        # 适配模型清单为单一来源：config/unified_config.py::SEEDANCE_FACE_MASK_DRIVER_KEYS
                        from task.pipeline_processor import PipelineProcessor
                        is_seedance_face_mask = PipelineProcessor.is_seedance_face_mask_type(image_to_video_type)
                        runninghub_api_key = get_dynamic_config_value("runninghub", "api_key", default=None)
                        seedance_face_mask_enabled = get_dynamic_config_value("pipeline", "seedance_face_mask_enabled", default=True)
                        has_image_input = bool(image_path) or bool(reference_images_json)
                        has_any_param_prepare_input = seedance_face_mask_enabled and (
                            bool(video_path) or has_image_input
                        )
                        needs_prompt_optimize = PipelineProcessor.needs_prompt_optimize_atomic_param_prepare(image_to_video_type)
                        need_pipeline_steps = (
                            (
                                is_seedance_face_mask
                                and enable_face_mask
                                and impl_uses_local_face_mask
                                and not Edition.is_community()
                                and runninghub_api_key
                                and has_any_param_prepare_input
                            )
                            or needs_prompt_optimize
                        )
                        logger.info(
                            f"Pipeline steps condition check: image_to_video_type={image_to_video_type}, "
                            f"is_seedance_face_mask={is_seedance_face_mask}, "
                            f"needs_prompt_optimize={needs_prompt_optimize}, "
                            f"enable_face_mask={enable_face_mask}, is_community={Edition.is_community()}, "
                            f"impl_human_asset_mode={impl_human_asset_mode}, actual_impl={actual_impl}, "
                            f"has_api_key={bool(runninghub_api_key)}, has_video={bool(video_path)}, "
                            f"face_mask_enabled={bool(seedance_face_mask_enabled)}, "
                            f"has_image_input={has_image_input}, need_pipeline_steps={need_pipeline_steps}"
                        )

                        if need_pipeline_steps:
                            # 在同一事务中创建 ai_tools 和 face_mask pipeline steps
                            id = await asyncio.to_thread(
                                AIToolsModel.create_with_pipeline_steps,
                                prompt=prompt,
                                user_id=user_id,
                                type=image_to_video_type,
                                image_path=image_path,
                                ratio=ratio,
                                duration=billing_duration,
                                transaction_id=transaction_id,
                                status=AI_TOOL_STATUS_WAITING_PARAM_PREPARE,
                                extra_config=audited_extra_config,
                                reference_images=reference_images_json,
                                implementation=impl_id,
                                audio_path=audio_path,
                                video_path=video_path
                            )
                        else:
                            # 普通创建（无 pipeline steps）：直接 PENDING 立即入队，
                            # 不进 WAITING_PARAM_PREPARE，避免多余的状态翻转与 DB 写。
                            id = await asyncio.to_thread(
                                AIToolsModel.create,
                                prompt=prompt,
                                user_id=user_id,
                                type=image_to_video_type,
                                image_path=image_path,
                                ratio=ratio,
                                duration=billing_duration,
                                transaction_id=transaction_id,
                                status=AI_TOOL_STATUS_PENDING,
                                extra_config=audited_extra_config,
                                reference_images=reference_images_json,
                                implementation=impl_id,
                                audio_path=audio_path,
                                video_path=video_path
                            )
                        await asyncio.to_thread(
                            TasksModel.create,
                            task_type=TASK_TYPE_GENERATE_VIDEO,
                            task_id=id,
                            status=TASK_STATUS_QUEUED
                        )
                        project_ids.append(id)
                    except Exception as db_error:
                        logger.error(f"Failed to create database record for task {i+1}: {db_error}")
                        # Don't fail the request if database insert fails

            except Exception as task_error:
                logger.error(f"Task {i+1} failed: {task_error}")
                continue  # Continue with next task
        
        if not project_ids:
            raise HTTPException(status_code=500, detail="所有任务都提交失败")
        
        return JSONResponse({
            "success": True,
            "project_ids": project_ids,
            "status": "submitted",
            "image_url": image_url
        })
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to submit AI app task: {str(e)}")


@app.get('/api/user/role')
async def get_user_role(auth_token: str = Header(None, alias="Authorization")):
    """
    获取用户角色（顺带返回昵称，供前台顶栏展示）
    """
    try:
        if not auth_token:
            return {"code": -1, "message": "未提供认证信息"}

        if auth_token.startswith("Bearer "):
            auth_token = auth_token[7:]

        user_id = await asyncio.to_thread(UserTokensModel.get_user_id_by_token, auth_token)
        if not user_id:
            return {"code": -1, "message": "无效或已过期的认证信息"}

        user = await asyncio.to_thread(UsersModel.get_by_id, user_id)
        if not user:
            return {"code": -1, "message": "用户不存在"}

        # 分组管理员（users.is_group_admin 且有归属分组，role 仍是 user）：首页据此显示「管理后台」入口，
        # 进后台后再由 /api/admin/me 收窄为「用户管理」一个模块。只告知用户自己的身份，不带分组 id / 备注。
        is_group_admin = bool(
            getattr(user, 'is_group_admin', False) and getattr(user, 'group_id', None) is not None
        )

        return {
            "code": 0,
            "data": {
                "id": user.id,
                "role": user.role,
                "nickname": user.nickname,
                "display_name": user.nickname or f"用户{user.id}",
                "is_group_admin": is_group_admin,
            }
        }
    except Exception as e:
        logger.error(f'获取用户角色失败: {str(e)}')
        return {"code": -1, "message": "服务器错误"}


@app.put('/api/user/nickname')
async def update_user_nickname(
    nickname_request: dict,
    auth_token: str = Header(None, alias="Authorization"),
):
    """设置当前用户昵称；空串=清除并重新分配随机趣味默认昵称。

    与 /api/user/role 同样直接定义在 server.py：enterprise 模块 load 失败时
    api/user.py 的 router 不会挂载（见下方回退逻辑被 load 内部吞异常绕过），
    业务逻辑复用 api.user.apply_nickname_change 保证行为一致。
    """
    try:
        if not auth_token:
            raise HTTPException(status_code=401, detail="需要登录")
        if auth_token.startswith("Bearer "):
            auth_token = auth_token[7:]

        user_id = await asyncio.to_thread(UserTokensModel.get_user_id_by_token, auth_token)
        if not user_id:
            raise HTTPException(status_code=401, detail="无效或已过期的认证信息")

        nickname = ''
        if isinstance(nickname_request, dict):
            nickname = nickname_request.get('nickname') or ''
        data = await asyncio.to_thread(apply_nickname_change, user_id, nickname)
        return {"code": 0, "data": data}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f'更新用户昵称失败: {str(e)}')
        raise HTTPException(status_code=500, detail="服务器错误")


@app.get('/api/user/computing_power')
@require_permission("computing:view_balance")
async def get_computing_power(request: Request, auth_token: str = Header(None, alias="Authorization")):
    """
    查询用户算力
    """
    try:
        # 验证 auth_token
        if not auth_token:
            return JSONResponse(
                status_code=401,
                content={
                    'success': False,
                    'error_code': 'missing_auth_token',
                    'message': '未提供认证信息'
                }
            )
        
        # 移除 "Bearer " 前缀（如果存在）
        if auth_token.startswith("Bearer "):
            auth_token = auth_token[7:]
        
        # 调用 perseids_server 的查询算力接口
        headers = {'Authorization': f'Bearer {auth_token}'}
        success, message, response_data = await async_make_perseids_request(
            endpoint='user/check_computing_power',
            method='GET',
            headers=headers
        )
        
        if success:
            return JSONResponse(
                content={
                    'success': True,
                    'message': '查询成功',
                    'data': {
                        'computing_power': response_data.get('computing_power', 0)
                    }
                }
            )
        else:
            # 依据源头 error_code 精确判定 token 确证失效（不做 message 文案匹配，
            # 避免算力不足/限额等含 "token"/"认证" 字样的错误被误判为登录失效）
            is_invalid_token = isinstance(response_data, dict) and response_data.get('error_code') == PERSEIDS_ERR_INVALID_AUTH_TOKEN
            # 认证失败时，尝试使用 X-User-Id 兜底查询本地算力（故事板等内部页面可能携带过期 localStorage token）
            if is_invalid_token:
                x_user_id = request.headers.get('x-user-id') or request.headers.get('X-User-Id')
                if x_user_id:
                    try:
                        uid = int(x_user_id)
                        power = ComputingPowerModel.get_by_user_id(uid)
                        cp = power.computing_power if power else 0
                        return JSONResponse(
                            content={
                                'success': True,
                                'message': '查询成功（本地兜底）',
                                'data': {'computing_power': cp}
                            }
                        )
                    except Exception:
                        pass
            # 非认证错误或无兜底时返回对应状态码；401 响应带结构化 error_code 供前端精确识别
            status_code = 401 if is_invalid_token else 400
            content = {
                'success': False,
                'message': message or '查询算力失败'
            }
            if is_invalid_token:
                content['error_code'] = 'invalid_auth_token'
            return JSONResponse(
                status_code=status_code,
                content=content
            )
    
    except Exception as e:
        logger.error(f'查询算力失败: {str(e)}')
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={
                'success': False,
                'message': '服务器错误'
            }
        )


@app.post('/api/user/checkin')
@require_permission("computing:checkin")
async def daily_checkin(request: Request, auth_token: str = Header(None, alias="Authorization")):
    """执行每日签到，奖励算力"""
    try:
        if not auth_token:
            return JSONResponse(status_code=401, content={'success': False, 'message': '未提供认证信息'})

        if auth_token.startswith("Bearer "):
            auth_token = auth_token[7:]

        headers = {'Authorization': f'Bearer {auth_token}'}
        success, message, response_data = await async_make_perseids_request(
            endpoint='user/get_user_id_by_auth_token',
            method='POST',
            headers=headers
        )
        if not success:
            return JSONResponse(status_code=401, content={'success': False, 'message': message or '认证失败'})

        user_id = response_data.get('user_id')
        if not user_id:
            return JSONResponse(status_code=401, content={'success': False, 'message': '无效的用户信息'})

        from services.checkin_service import CheckinService
        result = await asyncio.to_thread(CheckinService.checkin, user_id)

        if result['success']:
            return JSONResponse(content=result)
        else:
            return JSONResponse(status_code=400, content=result)

    except Exception as e:
        logger.error(f'签到失败: {str(e)}')
        logger.error(traceback.format_exc())
        return JSONResponse(status_code=500, content={'success': False, 'message': '服务器错误'})


@app.get('/api/user/checkin/status')
@require_permission("computing:checkin")
async def get_checkin_status(request: Request, auth_token: str = Header(None, alias="Authorization")):
    """获取用户今日签到状态"""
    try:
        if not auth_token:
            return JSONResponse(status_code=401, content={'success': False, 'message': '未提供认证信息'})

        if auth_token.startswith("Bearer "):
            auth_token = auth_token[7:]

        headers = {'Authorization': f'Bearer {auth_token}'}
        success, message, response_data = await async_make_perseids_request(
            endpoint='user/get_user_id_by_auth_token',
            method='POST',
            headers=headers
        )
        if not success:
            return JSONResponse(status_code=401, content={'success': False, 'message': message or '认证失败'})

        user_id = response_data.get('user_id')
        if not user_id:
            return JSONResponse(status_code=401, content={'success': False, 'message': '无效的用户信息'})

        from services.checkin_service import CheckinService
        result = await asyncio.to_thread(CheckinService.get_checkin_status, user_id)

        return JSONResponse(content=result)

    except Exception as e:
        logger.error(f'获取签到状态失败: {str(e)}')
        logger.error(traceback.format_exc())
        return JSONResponse(status_code=500, content={'success': False, 'message': '服务器错误'})


@app.get('/api/user/computing_power_logs')
@require_permission("computing:view_logs")
async def get_computing_power_logs(
    request: Request,
    auth_token: str = Header(None, alias="Authorization"),
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量"),
    behavior: str = Query(None, description="行为类型筛选")
):
    """
    分页查询算力日志
    """
    try:
        if not auth_token:
            return JSONResponse(
                status_code=401,
                content={
                    'success': False,
                    'message': '未提供认证信息'
                }
            )
        
        if auth_token.startswith("Bearer "):
            auth_token = auth_token[7:]
        
        headers = {'Authorization': f'Bearer {auth_token}'}
        
        offset = (page - 1) * page_size
        payload = {
            'limit': page_size,
            'offset': offset
        }
        
        if behavior:
            payload['behavior'] = behavior
        success, message, response_data = make_perseids_request(
            endpoint='user/computing_power_logs',
            method='POST',
            headers=headers,
            data=payload
        )
        
        if success:
            # 处理返回数据
            if 'logs' in response_data and isinstance(response_data['logs'], list):
                # 收集所有 transaction_id 用于批量查询
                transaction_ids = []
                for log in response_data['logs']:
                    transaction_id = log.get('transaction_id')
                    if transaction_id:
                        transaction_ids.append(transaction_id)
                
                # 批量查询 ai_tools 记录
                tools_map = {}
                if transaction_ids:
                    from model.ai_tools import AIToolsModel
                    try:
                        tools_map = AIToolsModel.get_by_transaction_ids(transaction_ids)
                    except Exception as e:
                        logger.error(f'批量查询 ai_tools 失败: {e}')
                
                processed_logs = []
                for log in response_data['logs']:
                    from datetime import datetime
                    import re

                    transaction_id = log.get('transaction_id')

                    # 获取基础字段（transaction_id 供前端显示流水摘要 / 识别 refund- 失败返还）
                    processed_log = {
                        'id': log.get('id'),
                        'behavior': log.get('behavior'),
                        'note': log.get('note'),
                        'computing_power': log.get('computing_power'),
                        'from': log.get('from'),
                        'to': log.get('to'),
                        'created_at': log.get('created_at'),
                        'transaction_id': transaction_id
                    }
                    
                    # 如果 message 有值，将其放到 note
                    message = log.get('message')
                    if message:
                        processed_log['note'] = message
                    
                    # 根据 transaction_id 查询任务类型
                    if transaction_id and transaction_id in tools_map:
                        tool = tools_map[transaction_id]
                        if tool.type:
                            task_config = TaskTypeRegistry.get(tool.type)
                            if task_config:
                                task_type_name = task_config.name
                                if processed_log['note']:
                                    processed_log['note'] = f"{task_type_name} - {processed_log['note']}"
                                else:
                                    processed_log['note'] = task_type_name
                    
                    # 格式化时间为年月日时分秒
                    if processed_log['created_at']:
                        try:
                            dt = datetime.fromisoformat(processed_log['created_at'].replace('Z', '+00:00'))
                            processed_log['created_at'] = dt.strftime('%Y-%m-%d %H:%M:%S')
                        except Exception as e:
                            logger.warning(f'时间格式化失败: {e}')
                    
                    # 清理note中的邀请人ID信息
                    if processed_log['note']:
                        # 移除 "，被邀请人ID: 数字" 或 ",被邀请人ID: 数字" 模式
                        processed_log['note'] = re.sub(r'[，,]\s*被邀请人ID:\s*\d+', '', processed_log['note'])
                        # 如果整个note就是 "被邀请人ID: 数字"，则清空
                        if re.match(r'^\s*被邀请人ID:\s*\d+\s*$', processed_log['note']):
                            processed_log['note'] = None
                    
                    processed_logs.append(processed_log)

                def _attach_refunds():
                    from utils.computing_power import (
                        collect_refund_txn_ids_for_deduct_logs,
                        attach_refund_to_deduct_logs,
                    )
                    from model.computing_power_log import ComputingPowerLogModel
                    user_id = UserTokensModel.get_user_id_by_token(auth_token)
                    if not user_id:
                        return processed_logs
                    refund_ids = collect_refund_txn_ids_for_deduct_logs(processed_logs)
                    refund_map = ComputingPowerLogModel.get_increase_logs_by_transaction_ids(
                        user_id, refund_ids
                    )
                    return attach_refund_to_deduct_logs(processed_logs, refund_map)

                try:
                    processed_logs = await asyncio.to_thread(_attach_refunds)
                except Exception as e:
                    logger.warning(f'配对失败退回流水失败: {e}')
                
                response_data['logs'] = processed_logs
            
            return JSONResponse(
                content={
                    'success': True,
                    'message': '查询成功',
                    'data': response_data
                }
            )
        else:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'message': message or '查询算力日志失败'
                }
            )
    except Exception as e:
        logger.error(f'查询算力日志失败: {str(e)}')
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={
                'success': False,
                'message': '服务器错误'
            }
        )


@app.get('/api/user/invitation_info')
@require_permission("user:view_invite_stats")
async def get_invitation_info(request: Request, auth_token: str = Header(None, alias="Authorization")):
    """
    查询用户邀请人所获得的算力以及邀请人数量
    """
    try:
        if not auth_token:
            return JSONResponse(
                status_code=401,
                content={
                    'success': False,
                    'message': '未提供认证信息'
                }
            )
        
        if auth_token.startswith("Bearer "):
            auth_token = auth_token[7:]
        
        headers = {'Authorization': f'Bearer {auth_token}'}
        logger.info(f"查询用户邀请信息")
        success, message, response_data = make_perseids_request(
            endpoint='user/invitation_reward_stats',
            method='GET',
            headers=headers
        )
        
        if success:
            return JSONResponse(
                content={
                    'success': True,
                    'message': '查询成功',
                    'data': response_data
                }
            )
        else:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'message': message or '查询邀请信息失败'
                }
            )
    except Exception as e:
        logger.error(f'查询邀请信息失败: {str(e)}')
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={
                'success': False,
                'message': '服务器错误'
            }
        )


# 用户实现方偏好 API 已迁移到 api/user.py


@app.get('/api/tasks/{task_key}/implementations')
async def get_task_implementations(
    task_key: str,
    auth_token: str = Header(None, alias="Authorization")
):
    """
    获取任务可选的实现方列表及其算力

    Returns:
        {
            "task_key": "gemini-2.5-flash-image-preview",
            "implementations": [
                {"name": "gemini_duomi_v1", "display_name": "多米", "computing_power": 2, "description": "..."},
                {"name": "gemini_image_preview_common_v1", "display_name": "通用接口", "computing_power": 3, "description": "..."}
            ],
            "default": "gemini_duomi_v1",
            "user_selected": "gemini_image_preview_common_v1"
        }
    """
    try:
        from config.unified_config import UnifiedConfigRegistry, DriverKey

        task_config = UnifiedConfigRegistry.get_by_key(task_key)
        if not task_config:
            return JSONResponse(
                status_code=404,
                content={'success': False, 'message': f'任务不存在: {task_key}'}
            )

        # 获取实现方列表（使用 _get_implementations_info 方法，支持动态 API 聚合器）
        implementations = task_config._get_implementations_info()

        # 获取用户偏好
        user_selected = None
        if auth_token:
            if auth_token.startswith("Bearer "):
                auth_token = auth_token[7:]
            user_id = UserTokensModel.get_user_id_by_token(auth_token)
            if user_id:
                user_selected = UsersModel.get_implementation_preference(user_id, task_key)

        return JSONResponse(
            content={
                'success': True,
                'data': {
                    'task_key': task_key,
                    'implementations': implementations,
                    'default': task_config.implementation,
                    'user_selected': user_selected
                }
            }
        )
    except Exception as e:
        logger.error(f'获取任务实现方失败: {str(e)}')
        return JSONResponse(
            status_code=500,
            content={'success': False, 'message': '服务器错误'}
        )


class SendVerifyCodeRequest(BaseModel):
    phone: Optional[str] = None
    email: Optional[str] = None
    type: str
    agent: Optional[str] = 'default'
    captcha_verify_param: Optional[str] = None  # 阿里云 CAPTCHA 验证参数

@app.post('/api/auth/send_verify_code')
async def send_verify_code(request: SendVerifyCodeRequest):
    """
    发送验证码（支持手机号和邮箱）
    """
    try:
        phone = request.phone
        email = request.email
        verify_type = request.type
        agent = request.agent

        # 至少需要提供一个标识
        if not phone and not email:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'message': '手机号或邮箱不能为空'
                }
            )

        # 邮箱验证码发送
        if email and not phone:
            # 检查邮箱功能是否启用
            from config.config_util import get_dynamic_config_value
            if not get_dynamic_config_value('email', 'enabled', default=False):
                return JSONResponse(
                    status_code=400,
                    content={
                        'success': False,
                        'message': '邮箱注册功能未启用，请使用手机号注册'
                    }
                )

            # 验证邮箱格式
            import re
            if not re.match(r'^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$', email):
                return JSONResponse(
                    status_code=400,
                    content={
                        'success': False,
                        'message': '无效的邮箱格式'
                    }
                )

            # 验证码类型检查
            valid_types = ['register', 'login', 'reset_password', 'get_serial', 'update_serial']
            if verify_type not in valid_types:
                return JSONResponse(
                    status_code=400,
                    content={
                        'success': False,
                        'message': '无效的验证码类型'
                    }
                )

            # CAPTCHA 人机验证（仅邮箱发送时需要）
            from perseids_server.services.captcha_service import CaptchaService
            if CaptchaService.is_enabled():
                captcha_param = request.captcha_verify_param
                if not captcha_param:
                    return JSONResponse(
                        status_code=400,
                        content={
                            'success': False,
                            'message': '请先完成人机验证'
                        }
                    )
                captcha_result = CaptchaService.verify_captcha(captcha_param)
                if not captcha_result.get('success'):
                    return JSONResponse(
                        status_code=400,
                        content={
                            'success': False,
                            'message': captcha_result.get('message', '人机验证失败，请重试')
                        }
                    )

            # 调用邮箱验证码发送
            success, message, response_data = await async_make_perseids_request(
                endpoint='send_email_verify_code',
                data={
                    'email': email,
                    'type': verify_type,
                    'agent': agent
                }
            )

            if success:
                return JSONResponse(
                    content={
                        'success': True,
                        'message': '验证码已发送至您的邮箱'
                    }
                )
            else:
                return JSONResponse(
                    status_code=400,
                    content={
                        'success': False,
                        'message': message or '验证码发送失败'
                    }
                )

        # 手机验证码发送（原有逻辑）
        if not phone or not verify_type:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'message': '手机号和验证码类型不能为空'
                }
            )

        # 验证手机号格式
        if not phone.isdigit() or len(phone) != 11:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'message': '无效的手机号格式'
                }
            )

        # 验证码类型检查
        valid_types = ['register', 'login', 'reset_password', 'get_serial', 'update_serial']
        if verify_type not in valid_types:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'message': '无效的验证码类型'
                }
            )

        # 调用 Go 服务器发送验证码
        success, message, response_data = await async_make_perseids_request(
            endpoint='send_verify_code',
            data={
                'phone': phone,
                'type': verify_type,
                'agent': agent
            }
        )

        if success:
            return JSONResponse(
                content={
                    'success': True,
                    'message': '验证码发送成功'
                }
            )
        else:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'message': message or '验证码发送失败'
                }
            )

    except Exception as e:
        logger.error(f"发送验证码时发生错误: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={
                'success': False,
                'message': '服务器内部错误'
            }
        )

class RegisterRequest(BaseModel):
    phone: Optional[str] = None
    email: Optional[str] = None
    code: str
    password: str
    agent: Optional[str] = 'default'
    invite_code: Optional[str] = None

@app.post('/api/auth/register')
async def register(request: RegisterRequest):
    """
    用户注册接口（支持手机号和邮箱）
    """
    try:
        phone = request.phone
        email = request.email
        password = request.password
        verify_code = request.code
        
        logger.info(
            "收到注册请求 - 手机号: %s, 邮箱: %s",
            mask_phone(phone),
            mask_email(email),
        )

        # 验证至少提供一个标识
        if not phone and not email:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'message': '手机号或邮箱不能为空'
                }
            )

        # 验证密码长度
        if len(password) < 6:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'message': '密码长度不能少于6位'
                }
            )

        # 本地部署（server.is_local=true）注册页不展示邀请码输入框，
        # 忽略 URL/浏览器本地存储带入的邀请码，避免本地库查无此码时报「无效邀请码」阻断注册
        invite_code = request.invite_code
        if invite_code:
            from config.config_util import get_config_value
            if get_config_value('server', 'is_local', default=False):
                invite_code = None

        # 邮箱注册
        if email and not phone:
            # 检查邮箱功能是否启用
            from config.config_util import get_dynamic_config_value
            if not get_dynamic_config_value('email', 'enabled', default=False):
                return JSONResponse(
                    status_code=400,
                    content={
                        'success': False,
                        'message': '邮箱注册功能未启用，请使用手机号注册'
                    }
                )

            import re
            if not re.match(r'^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$', email):
                return JSONResponse(
                    status_code=400,
                    content={
                        'success': False,
                        'message': '无效的邮箱格式'
                    }
                )

            success, message, auth_data = await async_call_external_auth_server(
                phone=None,
                password=password,
                auth_type='register',
                extra_data={'code': verify_code, 'invite_code': invite_code},
                email=email
            )

            if success:
                logger.info(
                    "邮箱用户注册成功 - 邮箱: %s",
                    mask_email(email),
                )
                return JSONResponse(
                    content={
                        'success': True,
                        'message': '注册成功',
                        'data': auth_data
                    }
                )
            else:
                return JSONResponse(
                    status_code=400,
                    content={
                        'success': False,
                        'message': message or '注册失败'
                    }
                )

        # 手机号注册（原有逻辑）
        # 验证手机号格式
        if not phone.isdigit() or len(phone) != 11:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'message': '无效的手机号格式'
                }
            )

        # 调用认证服务器注册
        success, message, auth_data = await async_call_external_auth_server(
            phone=phone,
            password=password,
            auth_type='register',
            extra_data={'code': verify_code, 'invite_code': invite_code}
        )
        
        if success:
            logger.info("用户注册成功 - 手机号: %s", mask_phone(phone))
            return JSONResponse(
                content={
                    'success': True,
                    'message': '注册成功',
                    'data': auth_data
                }
            )
        else:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'message': message or '注册失败'
                }
            )
            
    except Exception as e:
        logger.error(f"处理注册请求时发生异常: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={
                'success': False,
                'message': '系统异常，请稍后重试'
            }
        )

class LoginRequest(BaseModel):
    phone: Optional[str] = None
    email: Optional[str] = None
    password: str
    agent: Optional[str] = 'default'
    terms_agreed: Optional[int] = 0

@app.post('/api/auth/login')
async def login(request: Request, login_request: LoginRequest):
    """
    用户登录接口（支持手机号和邮箱）

    注意：request 是 Starlette Request（下发 HttpOnly cookie 需要），
    请求体是 login_request，勿混用。
    """
    try:
        phone = login_request.phone
        email = login_request.email
        password = login_request.password
        terms_agreed = login_request.terms_agreed
        
        identifier = email if email else phone
        logger.info("收到登录请求 - 标识: %s", mask_identifier(identifier))

        # 验证必填字段
        if not identifier or not password:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'message': '手机号/邮箱和密码不能为空'
                }
            )

        # 如果使用邮箱登录，检查邮箱功能是否启用
        if email and not phone:
            from config.config_util import get_dynamic_config_value
            if not get_dynamic_config_value('email', 'enabled', default=False):
                return JSONResponse(
                    status_code=400,
                    content={
                        'success': False,
                        'message': '邮箱登录功能未启用，请使用手机号登录'
                    }
                )

        device_uuid = await asyncio.to_thread(get_device_uuid)
        if device_uuid is None:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'message': '无法获取设备UUID'
                }
            )
        # 调用认证服务器登录
        extra_data={'terms_agreed': terms_agreed}
        success, message, auth_data = await async_call_external_auth_server(
            phone=phone, password=password, device_uuid=device_uuid,
            auth_type='login', extra_data=extra_data, email=email
        )
        
        if success:
            logger.info(
                "用户登录成功 - 标识: %s",
                mask_identifier(identifier),
            )
            response = JSONResponse(
                content={
                    'success': True,
                    'message': '登录成功',
                    'data': auth_data
                }
            )
            # 浏览器会话凭据进 HttpOnly cookie（XSS 不可读）；响应体里的 token
            # 保留供程序客户端与兼容期前端双写 localStorage（同一 token）
            auth_data_token = (auth_data or {}).get('token')
            if auth_data_token:
                set_auth_cookie(response, auth_data_token, request)
            return response
        else:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'message': message or '登录失败'
                }
            )

    except Exception as e:
        logger.error(f"处理登录请求时发生异常: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={
                'success': False,
                'message': '系统异常，请稍后重试'
            }
        )

class LogoutRequest(BaseModel):
    auth_token: str

@app.post('/api/auth/logout')
@require_permission("user:logout")
async def logout(request: Request, logout_request: LogoutRequest):
    """
    用户登出接口
    """
    try:
        auth_token = logout_request.auth_token

        if not auth_token:
            # HttpOnly cookie 会话：body 无 token，从中间件翻译出的 Authorization 头取
            auth_token = extract_bearer_token(request.headers.get("Authorization")) or ''

        if not auth_token:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'message': '认证信息不存在'
                }
            )

        # 调用 perseids_server 的登出接口
        success, message, response_data = await async_make_perseids_request(
            endpoint='auth/logout',
            method='POST',
            headers={'Authorization': f"Bearer {auth_token}"}
        )

        if success:
            response = JSONResponse(
                content={
                    'success': True,
                    'message': '登出成功'
                }
            )
            # 同步清除 HttpOnly 认证 cookie（名带端口后缀，与 set_auth_cookie 一致）
            response.delete_cookie(key=get_auth_cookie_name(request), path="/")
            return response
        else:
            response = JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'message': message or '登出失败'
                }
            )
            # 即使后端登出失败也清掉本地 cookie，避免僵尸会话
            response.delete_cookie(key=get_auth_cookie_name(request), path="/")
            return response

    except Exception as e:
        logger.error(f"登出失败: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={
                'success': False,
                'message': '登出失败'
            }
        )

class ResetPasswordRequest(BaseModel):
    phone: Optional[str] = None
    email: Optional[str] = None
    code: str
    new_password: str

@app.post('/api/auth/reset_password')
async def reset_password(reset_request: ResetPasswordRequest):
    """
    重置密码（支持手机号和邮箱）
    """
    try:
        phone = reset_request.phone
        email = reset_request.email
        code = reset_request.code
        new_password = reset_request.new_password

        if not (phone or email) or not code or not new_password:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'message': '缺少必要参数'
                }
            )

        # 如果使用邮箱重置，检查邮箱功能是否启用
        if email and not phone:
            from config.config_util import get_dynamic_config_value
            if not get_dynamic_config_value('email', 'enabled', default=False):
                return JSONResponse(
                    status_code=400,
                    content={
                        'success': False,
                        'message': '邮箱重置功能未启用，请使用手机号重置'
                    }
                )

        # 调用外部认证服务器重置密码
        success, message, response_data = await async_call_external_auth_server(
            phone=phone,
            password=new_password,
            auth_type='reset_password',
            extra_data={
                'code': code,
                'new_password': new_password
            },
            email=email
        )

        if success:
            return JSONResponse(
                content={
                    'success': True,
                    'message': '密码重置成功',
                    'data': response_data
                }
            )
        else:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'message': message
                }
            )

    except Exception as e:
        logger.error(f'重置密码失败: {str(e)}')
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={
                'success': False,
                'message': '服务器错误'
            }
        )


@app.get('/api/ai-tools/history')
@require_permission("ai_tools:view_history")
async def get_ai_tools_history(
    request: Request,
    page: int = Query(1, ge=1, description="Page number"),
    page_size: int = Query(20, ge=1, le=100, description="Page size"),
    type: Optional[int] = Query(None, description="Tool type filter (1-图片编辑, 2-AI视频生成, 3-图片生成视频)"),
    types: Optional[str] = Query(None, description="Multiple tool types filter, comma-separated (e.g. '3,10,11,12')"),
    has_image_path: Optional[bool] = Query(None, description="Filter by image_path presence: true=图片编辑, false=文生图"),
    has_result_url: Optional[bool] = Query(None, description="Filter by result_url presence: true=has result asset"),
):
    """
    获取当前登录用户的 AI 工具历史记录
    任务状态由后台 scheduler (visual_task.py / runninghub_async_task.py) 定时更新
    user_id 一律从 Authorization token 解析，不再信任客户端自报
    """
    try:
        # 登录身份即查询主体（require_permission 装饰器已校验 token）
        user_id = get_auth_user_id(request)

        # Parse types parameter if provided
        type_list_param = None
        if types:
            try:
                type_list_param = [int(t.strip()) for t in types.split(',') if t.strip()]
            except ValueError:
                return JSONResponse(
                    status_code=400,
                    content={
                        'success': False,
                        'message': 'Invalid types parameter format'
                    }
                )
        
        # 动态生成 type_mapping，基于 unified_config.py 中的分类定义
        from config.unified_config import UnifiedConfigRegistry, TaskCategory
        
        type_mapping = {
            1: UnifiedConfigRegistry.get_ids_by_category(TaskCategory.IMAGE_EDIT),  # 图片编辑
            2: UnifiedConfigRegistry.get_ids_by_category(TaskCategory.TEXT_TO_VIDEO),  # AI视频生成
            3: UnifiedConfigRegistry.get_ids_by_category(TaskCategory.IMAGE_TO_VIDEO),  # 图片生成视频
            4: UnifiedConfigRegistry.get_ids_by_category(TaskCategory.VISUAL_ENHANCE),  # 视觉增强
            13: UnifiedConfigRegistry.get_ids_by_category(TaskCategory.DIGITAL_HUMAN)  # 数字人
        }
        
        # 如果数字人分类为空，则使用图生视频类型（向后兼容）
        if not type_mapping[13]:
            type_mapping[13] = type_mapping[3]

        if type_list_param:
            # Use types parameter (comma-separated list)
            result = AIToolsModel.list_by_user(
                user_id=user_id,
                page=page,
                page_size=page_size,
                order_by='create_time',
                order_direction='DESC',
                type_list=type_list_param,
                has_image_path=has_image_path,
                has_result_url=has_result_url
            )
        elif type in type_mapping:
            result = AIToolsModel.list_by_user(
                user_id=user_id,
                page=page,
                page_size=page_size,
                order_by='create_time',
                order_direction='DESC',
                type_list=type_mapping[type],
                has_image_path=has_image_path,
                has_result_url=has_result_url
            )
        else:
            result = AIToolsModel.list_by_user(
                user_id=user_id,
                page=page,
                page_size=page_size,
                order_by='create_time',
                order_direction='DESC',
                type=type,
                has_image_path=has_image_path,
                has_result_url=has_result_url
            )
        
        return JSONResponse(
            content={
                'success': True,
                'message': '查询成功',
                'data': result
            }
        )
    
    except Exception as e:
        logger.error(f'查询历史记录失败: {str(e)}')
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={
                'success': False,
                'message': '服务器错误'
            }
        )


@app.get('/api/computing-power-config')
@require_permission("computing:manage_config")
async def get_computing_power_config(request: Request):
    """
    获取算力配置
    返回各个任务类型的算力消耗配置、视频模型时长选项和驱动可用状态
    """
    try:
        # 获取 driver 可用状态
        driver_status = VideoDriverFactory.get_driver_availability()

        return JSONResponse(
            content={
                'success': True,
                'message': '获取成功',
                'data': {
                    'task_computing_power': TaskTypeRegistry.get_computing_power_map(),
                    'task_power_modifiers': UnifiedConfigRegistry.get_power_modifiers_map(),  # 新增
                    'video_model_duration_options': VIDEO_MODEL_DURATION_OPTIONS,
                    'driver_status': driver_status
                }
            }
        )
    except Exception as e:
        logger.error(f'获取算力配置失败: {str(e)}')
        return JSONResponse(
            status_code=500,
            content={
                'success': False,
                'message': '服务器错误'
            }
        )


@app.get('/api/ai-tools/detail/{record_id}')
@require_permission("ai_tools:view_history")
async def get_ai_tool_detail(
    request: Request,
    record_id: int,
):
    """
    获取单个 AI 工具记录的详情（仅本人记录，非本人一律 404 防枚举）
    """
    try:
        # 查询数据库记录
        record = AIToolsModel.get_by_id(record_id)

        if not record:
            raise HTTPException(status_code=404, detail="记录不存在")

        # 属主断言：当前登录用户必须为记录所有者（user_id 一律从 token 解析，
        # 不再接受可缺省的 X-User-Id 头，防止缺省时跳过检查）
        owner_error = ensure_owner(record.user_id, get_auth_user_id(request))
        if owner_error:
            raise HTTPException(status_code=404, detail="记录不存在")

        return JSONResponse({
            'success': True,
            'data': record.to_dict()
        })

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f'获取记录详情失败: {str(e)}')
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={
                'success': False,
                'message': '服务器错误'
            }
        )


@app.get('/api/ai-tools/{ai_tool_id}/timeline')
@require_permission("ai_tools:view_history")
async def get_ai_tool_timeline(
    request: Request,
    ai_tool_id: int,
):
    """
    获取某个 AI 工具任务的事件时间线（用于排查任务耗时/卡点/轮询节奏）

    访问控制：管理员可查看任意任务；非管理员仅能查看本人任务。
    用户身份一律从 Authorization token 解析（require_permission 已校验），
    不再接受 query 弱信任回退。
    """
    try:
        record = AIToolsModel.get_by_id(ai_tool_id)

        if not record:
            raise HTTPException(status_code=404, detail="记录不存在")

        viewer_id = get_auth_user_id(request)

        # 管理员判定
        is_admin = False
        try:
            from model.users import UsersModel
            viewer = await asyncio.to_thread(UsersModel.get_by_id, viewer_id)
            is_admin = bool(viewer and getattr(viewer, 'role', None) == 'admin')
        except Exception as e:
            logger.warning(f'timeline admin resolve failed: {e}')

        # 归属校验：管理员放行；否则必须为本人（非本人一律 404 防枚举）
        if not is_admin:
            owner_error = ensure_owner(record.user_id, viewer_id)
            if owner_error:
                raise HTTPException(status_code=404, detail="记录不存在")

        logs = AIToolsLogModel.list_by_ai_tool(ai_tool_id)
        return JSONResponse({
            'success': True,
            'data': {
                'ai_tool_id': ai_tool_id,
                'project_id': record.project_id,
                'status': record.status,
                'timeline': [log.to_dict() for log in logs]
            }
        })

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f'获取任务时间线失败: {str(e)}')
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={'success': False, 'message': '服务器错误'}
        )


@app.post("/api/image-upscale")
@require_permission("image:upscale")
async def image_upscale(
    request: Request,
    project_id: str = Form(..., description="Project ID of the image to upscale"),
    user_id: int = Form(None, description="User ID"),
    auth_token: str = Form(None, description="Authentication token")
):
    """
    Image upscale endpoint - Upscale an image to higher resolution
    
    Args:
        project_id: The project ID of the existing image record
    
    Returns:
        JSON response with upscale task information
    """
    try:
        logger.info(f"Image upscale request received for project_id: {project_id}")
        
        # Check authentication and computing power
        if CHECK_AUTH_TOKEN and auth_token is None:
            raise HTTPException(
                status_code=400, 
                detail="Authentication token is required"
            )
        
        # Generate transaction ID
        transaction_id = str(uuid.uuid4())
        task_config = TaskTypeRegistry.get(TaskTypeId.IMAGE_ENHANCE)
        computing_power = task_config.get_computing_power()
        if CHECK_AUTH_TOKEN:
            headers = {'Authorization': f'Bearer {auth_token}'}
            # Check if computing power is sufficient
            success, message, response_data = await async_make_perseids_request(
                endpoint='user/check_computing_power',
                method='GET',
                headers=headers
            )
            if not success:
                raise HTTPException(
                    status_code=400, 
                    detail=message
                )
            
            user_computing_power = response_data.get('computing_power', 0)
            user_id_from_token = response_data.get('user_id')
            if user_computing_power < computing_power:
                raise HTTPException(
                    status_code=400, 
                    detail="您的算力不足，无法进行高清放大"
                )
            if user_id_from_token != user_id:
                raise HTTPException(
                    status_code=400, 
                    detail="用户ID不匹配"
                )
                  
        # 1. Get the original image record from database using project_id
        original_record = AIToolsModel.get_by_id(project_id)
        
        if not original_record:
            raise HTTPException(status_code=404, detail="未找到对应的图片记录")
        
        if not original_record.result_url:
            raise HTTPException(status_code=400, detail="原始图片未生成完成，无法进行高清放大")
        result_url = original_record.result_url
        
        logger.info(f"Found original record: type={original_record.type}, result_url={result_url}")
        node_info_list=[
            {
                "nodeId": "8",
                "fieldName": "image",
                "fieldValue": result_url,
                "description": "用户图片"
            }
        ]
        result = await asyncio.to_thread(run_ai_app_task, "1987213919284563970", API_KEY, node_info_list, None)
        if result.get("code") != 0:
            error_msg = result.get("msg", "Unknown error")
            raise RuntimeError(f"Task submission failed: {error_msg}")
        
        task_id = result.get("data", {}).get("taskId")
        if not task_id:
            raise RuntimeError("创建任务失败")
        
        logger.info(f"Upscale task created with task_id: {task_id}")
        if CHECK_AUTH_TOKEN:
            # Deduct computing power
            success, message, response_data = await async_make_perseids_request(
                endpoint='user/calculate_computing_power',
                method='POST',
                headers=headers,
                data={
                    "computing_power": computing_power,
                    "behavior": "deduct",
                    "transaction_id": transaction_id
                }
            )
            if not success:
                raise HTTPException(
                    status_code=400, 
                    detail=message
                )

        # Create new database record for upscale task (type=4)
        from config.unified_config import get_implementation_id
        new_record_id = AIToolsModel.create(
            prompt=f"高清放大: {original_record.prompt or '原始图片'}",
            user_id=user_id or original_record.user_id,
            type=4,  # 4-图片高清放大
            image_path=result_url,  # Store original image URL
            project_id=task_id,  # Use the new task_id as project_id
            ratio=original_record.ratio,
            transaction_id=transaction_id,  # Store transaction ID
            status=AI_TOOL_STATUS_PROCESSING,
            implementation=get_implementation_id('local_enhance')
        )
        
        logger.info(f"Created upscale record with ID: {new_record_id}, project_id: {task_id}")
        
        return JSONResponse({
            "success": True,
            "message": "图片高清放大任务已创建",
            "data": {
                "project_id": task_id,
                "record_id": new_record_id,
                "status": "processing"
            }
        })
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Image upscale failed: {str(e)}")
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"图片高清放大失败: {str(e)}")
        
async def _probe_video_duration_seconds(source: str) -> Optional[float]:
    """ffprobe 探测视频时长（本地路径或远程 URL），失败/超时返回 None。

    视频高清修复按秒数定算力档位：本地文件直接探测，远程 URL 由 ffprobe
    拉流探测；超时受 VIDEO_ENHANCE_PROBE_TIMEOUT_SECONDS 约束，子进程异步
    执行不阻塞事件循环。
    """
    ffprobe_path = resolve_bin_path(
        get_config_value("bin", "ffprobe", default="ffprobe"), APP_DIR
    )
    cmd = [
        ffprobe_path, '-v', 'error',
        '-show_entries', 'format=duration',
        '-of', 'default=noprint_wrappers=1:nokey=1',
        source,
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, _stderr = await asyncio.wait_for(
                proc.communicate(), timeout=VIDEO_ENHANCE_PROBE_TIMEOUT_SECONDS
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.communicate()
            logger.warning(f"ffprobe timeout when probing video duration: {source}")
            return None
        if proc.returncode != 0:
            logger.warning(f"ffprobe failed to probe video duration: {source}")
            return None
        return float(stdout.decode('utf-8', errors='ignore').strip())
    except (OSError, ValueError) as exc:
        logger.warning(f"Error probing video duration for {source}: {exc}")
        return None


def _snap_duration_to_enhance_tier(duration_seconds: float) -> int:
    """把探测到的视频时长吸附到高清修复算力档位（向上取整，下限 4 秒）。"""
    return max(
        VIDEO_ENHANCE_MIN_DURATION_SECONDS,
        int(math.ceil(float(duration_seconds))),
    )


@app.post("/api/video-enhance")
@require_permission("video:enhance")
async def video_enhance(
    request: Request,
    video: UploadFile = File(None, description="需要修复的视频文件"),
    video_url: str = Form(None, description="视频URL（如果提供则不需要上传文件）"),
    duration_seconds: Optional[int] = Form(None, description="视频时长（秒），ffprobe 探测失败时的回退档位，4-15"),
    user_id: int = Form(None, description="User ID"),
    auth_token: str = Form(None, description="Authentication token"),
    enhance_type: int = Form(5, description="（已废弃，仅兼容旧调用）任务来源：5-直接上传，6-从其他任务生成"),
    params: Optional[str] = Form(None, description='用户可选参数（JSON 字符串，如 {"max_resolution":"1080"}），合法 key 与取值见 task-configs 的 params_schema'),
):
    """
    提交视频高清修复任务。只落库并入队，RunningHub 上传与 OpenAPI v2 提交由
    调度进程的 video_enhance_runninghub_v1 驱动完成（模式同视频去水印）。
    算力按 ffprobe 探测的视频秒数吸附 4-15 档计费（MiniMax H3 梯度的 2 倍），
    提交前预扣，任务失败由后台幂等退费；前端轮询 /api/get-status/{project_id}。
    """
    try:
        state_user_id = getattr(request.state, "user_id", None)
        if user_id is not None and state_user_id is not None and int(user_id) != int(state_user_id):
            raise HTTPException(status_code=400, detail="用户ID不匹配")
        effective_user_id = state_user_id or user_id
        if not effective_user_id:
            raise HTTPException(status_code=400, detail="用户ID不能为空")

        task_config = TaskTypeRegistry.get(TaskTypeId.VIDEO_ENHANCE)
        if not task_config:
            raise HTTPException(status_code=500, detail="视频高清修复任务未配置")

        # ===== 1. 解析视频来源（不触达 RunningHub），确定 ffprobe 探测源 =====
        if video is not None and (video.filename or ""):
            try:
                saved_video = await asyncio.to_thread(_save_uploaded_image, video)
            except UploadValidationError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            # _save_uploaded_image 返回本站完整 URL（内部生成，可安全转本地路径）
            try:
                probe_source = resolve_upload_url_to_local_path(saved_video)
            except ValueError:
                probe_source = saved_video
        elif video_url and str(video_url).strip():
            saved_video = str(video_url).strip()
            # 本站 /upload/ 缓存路径安全解析（防路径穿越）；远程 URL 由 ffprobe 拉流探测
            local_file_path = _resolve_local_upload_path(saved_video, '/upload/')
            probe_source = str(local_file_path) if local_file_path is not None else saved_video
        else:
            raise HTTPException(status_code=400, detail="必须提供视频文件或视频URL")

        # ===== 2. ffprobe 探测时长 -> 算力档位（探测失败回退调用方传入时长）=====
        probed_duration = await _probe_video_duration_seconds(probe_source)
        if probed_duration is not None and probed_duration > 0:
            duration_tier = _snap_duration_to_enhance_tier(probed_duration)
            logger.info(f"Probed video duration: {probed_duration:.2f}s -> tier {duration_tier}s")
        elif duration_seconds:
            duration_tier = _snap_duration_to_enhance_tier(duration_seconds)
            logger.warning(f"ffprobe 探测失败，回退调用方时长档位: {duration_tier}s")
        else:
            raise HTTPException(
                status_code=400,
                detail="无法识别视频时长，请重试或改用视频文件上传",
            )

        if duration_tier > VIDEO_ENHANCE_MAX_DURATION_SECONDS:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"视频时长超过 {VIDEO_ENHANCE_MAX_DURATION_SECONDS} 秒上限"
                    f"（按 {duration_tier} 秒计），暂不支持高清修复"
                ),
            )

        actual_impl = await asyncio.to_thread(
            VideoDriverFactory.get_implementation_for_user,
            TaskTypeId.VIDEO_ENHANCE,
            effective_user_id,
        ) or task_config.implementation
        computing_power = await asyncio.to_thread(
            task_config.get_computing_power,
            duration_tier,
            actual_impl,
        )
        if not computing_power or computing_power <= 0:
            raise HTTPException(status_code=400, detail="当前时长未配置算力")

        # ===== 3. 算力检查 + 预扣费（失败由后台调度器幂等退费）=====
        auth_token = (
            auth_token
            or extract_bearer_token(request.headers.get("authorization"))
            or (request.query_params.get("auth_token") or "")
        )
        transaction_id = str(uuid.uuid4())
        headers = {"Authorization": f"Bearer {auth_token}"}
        if CHECK_AUTH_TOKEN:
            success, message, response_data = await async_make_perseids_request(
                endpoint="user/check_computing_power",
                method="GET",
                headers=headers,
            )
            if not success:
                raise HTTPException(status_code=400, detail=message)
            user_computing_power = response_data.get("computing_power", 0)
            user_id_from_token = response_data.get("user_id")
            if user_computing_power < computing_power:
                raise HTTPException(
                    status_code=400,
                    detail=f"您的算力不足，高清修复 {duration_tier} 秒需 {computing_power} 算力，当前仅有 {user_computing_power} 算力",
                )
            if user_id_from_token is not None and int(user_id_from_token) != int(effective_user_id):
                raise HTTPException(status_code=400, detail="用户ID不匹配")
            success, message, _response_data = await async_make_perseids_request(
                endpoint="user/calculate_computing_power",
                method="POST",
                headers=headers,
                data={
                    "computing_power": computing_power,
                    "behavior": "deduct",
                    "transaction_id": transaction_id,
                },
            )
            if not success:
                logger.error(f"Video enhance computing power deduction failed: {message}")

        # ===== 4. 落库并入队（上传与 v2 提交由驱动在调度进程完成）=====
        # type 统一 TaskTypeId.VIDEO_ENHANCE；旧 enhance_type 5/6 仅保留为来源标记
        extra_config = {"source": "history" if int(enhance_type) == 6 else "direct"}
        # 用户可选参数：按 schema 校验（未知 key / 白名单外取值直接 400，不静默丢弃）；
        # 不传则不落 params，驱动侧缺省回落 schema default（库数据保持干净）
        if params is not None and str(params).strip():
            try:
                raw_params = json.loads(params)
            except json.JSONDecodeError as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"params 必须是 JSON 字符串，如 {{\"max_resolution\":\"1080\"}}: {exc}",
                ) from exc
            try:
                extra_config["params"] = validate_video_enhance_params(raw_params)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"params 校验失败: {exc}") from exc
        impl_id = get_implementation_id(actual_impl) if actual_impl else 0
        ai_tool_id = await asyncio.to_thread(
            AIToolsModel.create,
            prompt="视频高清修复",
            user_id=effective_user_id,
            type=TaskTypeId.VIDEO_ENHANCE,
            video_path=saved_video,
            image_path=saved_video,  # 兼容历史列表按 image_path 渲染
            transaction_id=transaction_id,
            duration=duration_tier,
            status=AI_TOOL_STATUS_PENDING,
            implementation=impl_id,
            extra_config=json.dumps(extra_config, ensure_ascii=False),
        )
        await asyncio.to_thread(
            TasksModel.create,
            task_type=TASK_TYPE_GENERATE_VIDEO,
            task_id=ai_tool_id,
            status=TASK_STATUS_QUEUED,
        )
        return JSONResponse({
            "success": True,
            "project_id": ai_tool_id,
            "status": "submitted",
            "duration": duration_tier,
            "computing_power": computing_power,
        })

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Video enhancement failed: {str(e)}")
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"视频高清修复失败: {str(e)}")


async def _probe_video_dimensions(source: str) -> Optional[tuple]:
    """ffprobe 探测视频宽高（本地路径或远程 URL），失败/超时返回 None。

    人物替换成片方向跟随参考视频：宽高决定 768p竖 / 768p横（仅此两档）。
    """
    ffprobe_path = resolve_bin_path(
        get_config_value("bin", "ffprobe", default="ffprobe"), APP_DIR
    )
    cmd = [
        ffprobe_path, '-v', 'error',
        '-select_streams', 'v:0',
        '-show_entries', 'stream=width,height',
        '-of', 'csv=s=x:p=0',
        source,
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, _stderr = await asyncio.wait_for(
                proc.communicate(), timeout=VIDEO_ENHANCE_PROBE_TIMEOUT_SECONDS
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.communicate()
            logger.warning(f"ffprobe timeout when probing video dimensions: {source}")
            return None
        if proc.returncode != 0:
            logger.warning(f"ffprobe failed to probe video dimensions: {source}")
            return None
        parts = stdout.decode('utf-8', errors='ignore').strip().split('x')
        if len(parts) != 2:
            return None
        return int(parts[0]), int(parts[1])
    except (OSError, ValueError) as exc:
        logger.warning(f"Error probing video dimensions for {source}: {exc}")
        return None


@app.post("/api/video-character-replace")
@require_permission("video:character_replace")
async def video_character_replace(
    request: Request,
    video: UploadFile = File(None, description="参考视频文件（动作/运镜/原声来源，必填，或 video_url 二选一）"),
    video_url: str = Form(None, description="参考视频URL（与 video 二选一）"),
    images: List[UploadFile] = File(None, description="角色参考图 1-9 张（图 N 替换视频里第 N 个角色，从左到右对应）"),
    image_urls: str = Form(None, description='角色参考图 URL 列表（JSON 数组字符串，与 images 可混用）'),
    duration_seconds: Optional[int] = Form(None, description="输出时长（秒）5-25；缺省取 min(参考视频时长向上取整, 25)"),
    prompt: str = Form("", description="替换说明（选填，2048 字符内）：指定谁换谁/保留什么/替换后走向"),
    subject: str = Form("", description="检测主体类型（选填，必须英文，默认 person，一次只填一种）"),
    user_id: int = Form(None, description="User ID"),
    auth_token: str = Form(None, description="Authentication token"),
):
    """
    提交视频人物替换任务（AutoDL.Art H3 工作流 minimax_h3_zm_titim）。

    只落库并入队，视频/图片转公网 URL 与工作流提交由调度进程的
    minimax_h3_character_replace_autodl_v1 驱动完成。计费按输出时长档位
    （5-25，0.11 元/秒贴本），提交前预扣，任务失败由后台幂等退费；
    前端轮询 /api/get-status/{project_id}。
    """
    try:
        state_user_id = getattr(request.state, "user_id", None)
        if user_id is not None and state_user_id is not None and int(user_id) != int(state_user_id):
            raise HTTPException(status_code=400, detail="用户ID不匹配")
        effective_user_id = state_user_id or user_id
        if not effective_user_id:
            raise HTTPException(status_code=400, detail="用户ID不能为空")

        task_config = TaskTypeRegistry.get(TaskTypeId.VIDEO_CHARACTER_REPLACE)
        if not task_config:
            raise HTTPException(status_code=500, detail="视频人物替换任务未配置")

        # ===== 1. 解析参考视频来源（必填）=====
        if video is not None and (video.filename or ""):
            try:
                saved_video = await asyncio.to_thread(_save_uploaded_image, video)
            except UploadValidationError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            try:
                probe_source = resolve_upload_url_to_local_path(saved_video)
            except ValueError:
                probe_source = saved_video
        elif video_url and str(video_url).strip():
            saved_video = str(video_url).strip()
            local_file_path = _resolve_local_upload_path(saved_video, '/upload/')
            probe_source = str(local_file_path) if local_file_path is not None else saved_video
        else:
            raise HTTPException(status_code=400, detail="必须提供参考视频文件或视频URL")

        # ===== 2. 解析角色参考图（1-9 张，上传文件与本站/外网 URL 可混用）=====
        ref_images: List[str] = []
        if images:
            for img in images[:VIDEO_CHAR_REPLACE_MAX_REF_IMAGES]:
                if not (img.filename or ""):
                    continue
                try:
                    ref_images.append(await asyncio.to_thread(_save_uploaded_image, img))
                except UploadValidationError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
        if image_urls and str(image_urls).strip():
            try:
                url_list = json.loads(image_urls)
            except json.JSONDecodeError as exc:
                raise HTTPException(status_code=400, detail=f"image_urls 必须是 JSON 数组字符串: {exc}") from exc
            if not isinstance(url_list, list):
                raise HTTPException(status_code=400, detail="image_urls 必须是 JSON 数组")
            ref_images.extend(str(u).strip() for u in url_list if str(u).strip())
        # 去重保序（同一张图既上传又传 URL 的边界）
        seen = set()
        ref_images = [u for u in ref_images if not (u in seen or seen.add(u))]
        if not ref_images:
            raise HTTPException(status_code=400, detail="至少需要 1 张角色参考图")
        if len(ref_images) > VIDEO_CHAR_REPLACE_MAX_REF_IMAGES:
            raise HTTPException(
                status_code=400,
                detail=f"角色参考图最多 {VIDEO_CHAR_REPLACE_MAX_REF_IMAGES} 张（图 1~9 从左到右对应视频中的角色）",
            )

        # ===== 3. ffprobe 探测视频时长/方向：输出时长档位 + 768p竖/横 =====
        probed_duration = await _probe_video_duration_seconds(probe_source)
        if duration_seconds and int(duration_seconds) > 0:
            # 用户显式指定输出时长（语义=想要成片多久），探测值仅作缺省
            duration_tier = int(duration_seconds)
        elif probed_duration is not None and probed_duration > 0:
            duration_tier = int(math.ceil(probed_duration))
        else:
            raise HTTPException(
                status_code=400,
                detail="无法识别参考视频时长，请显式传入输出时长 duration_seconds（5-25）",
            )
        duration_tier = max(
            VIDEO_CHAR_REPLACE_MIN_DURATION_SECONDS,
            min(VIDEO_CHAR_REPLACE_MAX_DURATION_SECONDS, duration_tier),
        )
        if probed_duration is not None and 0 < probed_duration < duration_tier:
            logger.info(
                f"参考视频 {probed_duration:.2f}s 短于输出时长 {duration_tier}s，"
                f"超出段将由模型自由发挥（上游工作流口径）"
            )

        dimensions = await _probe_video_dimensions(probe_source)
        if dimensions:
            width, height = dimensions
            orientation = '768p横' if width > height else '768p竖'
        else:
            orientation = '768p竖'
            logger.warning(f"ffprobe 探测视频方向失败，回落 768p竖: {probe_source}")

        actual_impl = await asyncio.to_thread(
            VideoDriverFactory.get_implementation_for_user,
            TaskTypeId.VIDEO_CHARACTER_REPLACE,
            effective_user_id,
        ) or task_config.implementation
        computing_power = await asyncio.to_thread(
            task_config.get_computing_power,
            duration_tier,
            actual_impl,
        )
        if not computing_power or computing_power <= 0:
            raise HTTPException(status_code=400, detail="当前时长未配置算力")

        # ===== 4. 算力检查 + 预扣费（失败由后台调度器幂等退费）=====
        auth_token = (
            auth_token
            or extract_bearer_token(request.headers.get("authorization"))
            or (request.query_params.get("auth_token") or "")
        )
        transaction_id = str(uuid.uuid4())
        headers = {"Authorization": f"Bearer {auth_token}"}
        if CHECK_AUTH_TOKEN:
            success, message, response_data = await async_make_perseids_request(
                endpoint="user/check_computing_power",
                method="GET",
                headers=headers,
            )
            if not success:
                raise HTTPException(status_code=400, detail=message)
            user_computing_power = response_data.get("computing_power", 0)
            user_id_from_token = response_data.get("user_id")
            if user_computing_power < computing_power:
                raise HTTPException(
                    status_code=400,
                    detail=f"您的算力不足，人物替换 {duration_tier} 秒需 {computing_power} 算力，当前仅有 {user_computing_power} 算力",
                )
            if user_id_from_token is not None and int(user_id_from_token) != int(effective_user_id):
                raise HTTPException(status_code=400, detail="用户ID不匹配")
            success, message, _response_data = await async_make_perseids_request(
                endpoint="user/calculate_computing_power",
                method="POST",
                headers=headers,
                data={
                    "computing_power": computing_power,
                    "behavior": "deduct",
                    "transaction_id": transaction_id,
                },
            )
            if not success:
                # 扣费失败必须阻断落库入队，否则用户免费出片（账实不符）。
                # 口径同 image_edit / upscale 端点的 deduct 阻断派：
                # check_computing_power 前置校验已挡住余额不足主场景，
                # 此处失败多为 check 与 deduct 间的并发消耗或 perseids 瞬时故障；
                # transaction_id 幂等保证用户重新提交不会重复扣费。
                logger.error(f"Character replace computing power deduction failed: {message}")
                raise HTTPException(
                    status_code=502,
                    detail=f"算力扣费失败，请稍后重试: {message}",
                )

        # ===== 5. 落库并入队（素材转公网 URL 与工作流提交由驱动在调度进程完成）=====
        prompt_text = (prompt or "").strip()[:2048]
        subject_text = (subject or "").strip()
        extra_config = {
            "source": "direct",
            "char_replace_resolution": orientation,
        }
        if subject_text and subject_text != VIDEO_CHAR_REPLACE_DEFAULT_SUBJECT:
            extra_config["params"] = {"subject": subject_text}
        impl_id = get_implementation_id(actual_impl) if actual_impl else 0
        ai_tool_id = await asyncio.to_thread(
            AIToolsModel.create,
            prompt=prompt_text or "视频人物替换",
            user_id=effective_user_id,
            type=TaskTypeId.VIDEO_CHARACTER_REPLACE,
            video_path=saved_video,
            image_path=ref_images[0],  # 兼容历史列表按 image_path 渲染
            reference_images=json.dumps(ref_images, ensure_ascii=False),
            transaction_id=transaction_id,
            duration=duration_tier,
            status=AI_TOOL_STATUS_PENDING,
            implementation=impl_id,
            extra_config=json.dumps(extra_config, ensure_ascii=False),
        )
        await asyncio.to_thread(
            TasksModel.create,
            task_type=TASK_TYPE_GENERATE_VIDEO,
            task_id=ai_tool_id,
            status=TASK_STATUS_QUEUED,
        )
        return JSONResponse({
            "success": True,
            "project_id": ai_tool_id,
            "status": "submitted",
            "duration": duration_tier,
            "resolution": orientation,
            "computing_power": computing_power,
        })

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Video character replace failed: {str(e)}")
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"视频人物替换失败: {str(e)}")


@app.post("/api/video-watermark-remove")
@require_permission("video:watermark_remove")
async def video_watermark_remove(
    request: Request,
    video: UploadFile = File(None, description="需要去水印的视频文件"),
    video_url: str = Form(None, description="视频地址（与文件二选一，同时提供时使用文件）"),
    duration_seconds: int = Form(5, description="视频时长（秒），仅支持 4-10，与 MiniMax H3 720P 算力表一致"),
    fps: int = Form(24, description="帧率，1-120，默认 24"),
    prompt: str = Form("", description="可选提示词，留空使用默认去水印提示词"),
    user_id: int = Form(None, description="User ID，传入时必须与登录用户一致"),
    auth_token: str = Form(None, description="Authentication token"),
):
    """
    提交视频去水印任务。只落库并入队，RunningHub 上传与提交由驱动在调度进程完成。
    """
    from task.visual_drivers.video_watermark_runninghub_v1_driver import (
        DEFAULT_PROMPT,
        MAX_FPS,
        MAX_PROMPT_CHARS,
        MIN_FPS,
    )

    try:
        state_user_id = getattr(request.state, "user_id", None)
        if user_id is not None and state_user_id is not None and int(user_id) != int(state_user_id):
            raise HTTPException(status_code=400, detail="用户ID不匹配")
        effective_user_id = state_user_id or user_id
        if not effective_user_id:
            raise HTTPException(status_code=400, detail="用户ID不能为空")

        task_config = TaskTypeRegistry.get(TaskTypeId.VIDEO_WATERMARK_REMOVE)
        if not task_config:
            raise HTTPException(status_code=500, detail="视频去水印任务未配置")
        if duration_seconds not in (task_config.supported_durations or []):
            raise HTTPException(
                status_code=400,
                detail=f"视频时长仅支持 {list(task_config.supported_durations or [])} 秒",
            )
        if fps < MIN_FPS or fps > MAX_FPS:
            raise HTTPException(status_code=400, detail=f"帧率仅支持 {MIN_FPS}-{MAX_FPS}")

        prompt_text = (prompt or "").strip()
        if len(prompt_text) > MAX_PROMPT_CHARS:
            raise HTTPException(status_code=400, detail=f"提示词不能超过 {MAX_PROMPT_CHARS} 个字符")
        if not prompt_text:
            prompt_text = DEFAULT_PROMPT

        if video is not None and (video.filename or ""):
            try:
                saved_video = await asyncio.to_thread(_save_uploaded_image, video)
            except UploadValidationError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        elif video_url and str(video_url).strip():
            saved_video = str(video_url).strip()
        else:
            raise HTTPException(status_code=400, detail="请上传视频文件或提供视频地址")

        actual_impl = await asyncio.to_thread(
            VideoDriverFactory.get_implementation_for_user,
            TaskTypeId.VIDEO_WATERMARK_REMOVE,
            effective_user_id,
        ) or task_config.implementation
        computing_power = await asyncio.to_thread(
            task_config.get_computing_power,
            duration_seconds,
            actual_impl,
        )
        if not computing_power or computing_power <= 0:
            raise HTTPException(status_code=400, detail="当前时长未配置算力")

        auth_token = (
            auth_token
            or extract_bearer_token(request.headers.get("authorization"))
            or (request.query_params.get("auth_token") or "")
        )
        transaction_id = str(uuid.uuid4())
        headers = {"Authorization": f"Bearer {auth_token}"}
        if CHECK_AUTH_TOKEN:
            success, message, response_data = await async_make_perseids_request(
                endpoint="user/check_computing_power",
                method="GET",
                headers=headers,
            )
            if not success:
                raise HTTPException(status_code=400, detail=message)
            user_computing_power = response_data.get("computing_power", 0)
            user_id_from_token = response_data.get("user_id")
            if user_computing_power < computing_power:
                raise HTTPException(
                    status_code=400,
                    detail=f"您的算力不足，需要 {computing_power} 算力，当前仅有 {user_computing_power} 算力",
                )
            if user_id_from_token is not None and int(user_id_from_token) != int(effective_user_id):
                raise HTTPException(status_code=400, detail="用户ID不匹配")
            success, message, _response_data = await async_make_perseids_request(
                endpoint="user/calculate_computing_power",
                method="POST",
                headers=headers,
                data={
                    "computing_power": computing_power,
                    "behavior": "deduct",
                    "transaction_id": transaction_id,
                },
            )
            if not success:
                logger.error(f"Video watermark computing power deduction failed: {message}")

        extra_config = json.dumps({"fps": fps}, ensure_ascii=False)
        impl_id = get_implementation_id(actual_impl) if actual_impl else 0
        ai_tool_id = await asyncio.to_thread(
            AIToolsModel.create,
            prompt=prompt_text,
            user_id=effective_user_id,
            type=TaskTypeId.VIDEO_WATERMARK_REMOVE,
            video_path=saved_video,
            duration=duration_seconds,
            transaction_id=transaction_id,
            status=AI_TOOL_STATUS_PENDING,
            extra_config=extra_config,
            implementation=impl_id,
        )
        await asyncio.to_thread(
            TasksModel.create,
            task_type=TASK_TYPE_GENERATE_VIDEO,
            task_id=ai_tool_id,
            status=TASK_STATUS_QUEUED,
        )
        return JSONResponse({
            "success": True,
            "project_id": ai_tool_id,
            "status": "submitted",
            "computing_power": computing_power,
            "duration": duration_seconds,
        })
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Video watermark remove failed: {exc}")
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"视频去水印提交失败: {exc}")


@app.post("/api/digital-human")
@require_permission("digital_human:create")
async def digital_human_generate(
    request: Request,
    image: UploadFile = File(None, description="Input image for digital human"),
    text: str = Form(..., description="Text content for digital human to speak (max 1000 characters)"),
    audio: UploadFile = File(None, description="Reference audio file"),
    image_url: str = Form(None, description="Image URL for digital human (alternative to file upload)"),
    audio_url: str = Form(None, description="Audio URL for digital human (alternative to file upload)"),
    aspect_ratio: str = Form("9:16", description="Video aspect ratio: 9:16, 16:9, 1:1, 3:2, 4:3, 2:3, 3:4"),
    task_id: int = Form(TaskTypeId.DIGITAL_HUMAN, description="Digital human task type ID (13=wan2.2, 35=MiniMax H3)"),
    user_id: int = Form(None, description="User ID"),
    auth_token: str = Form(None, description="Authentication token")
):
    """
    Generate digital human video from image, text and audio
    Supports both file upload and URL parameters
    """
    try:
        # Validate text length
        if len(text) > 1000:
            raise HTTPException(
                status_code=400,
                detail="文本内容不能超过1000个字"
            )

        # 数字人任务类型白名单：13=wan2.2（旧默认，兼容存量前端）、35=MiniMax H3。
        # LTX2.3（32）走 /api/digital-human-v2（文件上传 + audio_path 字段），不在此列。
        allowed_task_ids = {TaskTypeId.DIGITAL_HUMAN, TaskTypeId.DIGITAL_HUMAN_MINIMAX_H3}
        if task_id not in allowed_task_ids:
            raise HTTPException(
                status_code=400,
                detail=f"不支持的数字人任务类型: {task_id}"
            )

        # Handle image (file upload or URL)
        if image is not None:
            image_url = await asyncio.to_thread(_save_uploaded_image, image)
        elif not image_url:
            raise HTTPException(
                status_code=400,
                detail="请提供图片文件或图片URL"
            )

        # Handle audio (file upload or URL)
        if audio is not None:
            audio_url = await asyncio.to_thread(_save_uploaded_image, audio)  # Reuse the same function for audio
        elif not audio_url:
            raise HTTPException(
                status_code=400,
                detail="请提供音频文件或音频URL"
            )

        # Task type for digital human
        task_type = task_id
        task_config = TaskTypeRegistry.get(task_type)
        computing_power = task_config.get_computing_power()
        
        if CHECK_AUTH_TOKEN:
            headers = {'Authorization': f'Bearer {auth_token}'}
            # Check computing power
            success, message, response_data = await async_make_perseids_request(
                endpoint='user/check_computing_power',
                method='GET',
                headers=headers
            )
            if not success:
                raise HTTPException(
                    status_code=400,
                    detail=message
                )
            
            user_computing_power = response_data.get('computing_power', 0)
            user_id_from_token = response_data.get('user_id')
            if user_computing_power < computing_power:
                raise HTTPException(
                    status_code=400,
                    detail=f"您的算力不足，需要 {computing_power} 算力，当前仅有 {user_computing_power} 算力"
                )
            if user_id_from_token != user_id:
                raise HTTPException(
                    status_code=400,
                    detail="用户ID不匹配"
                )
        
        # Generate unique transaction ID
        transaction_id = str(uuid.uuid4())
        
        # Deduct computing power
        if CHECK_AUTH_TOKEN:
            success, message, response_data = await async_make_perseids_request(
                endpoint='user/calculate_computing_power',
                method='POST',
                headers=headers,
                data={
                    "computing_power": computing_power,
                    "behavior": "deduct",
                    "transaction_id": transaction_id
                }
            )
            if not success:
                logger.error(f"Computing power deduction failed: {message}")
        
        # Create database record
        if user_id:
            try:
                id = AIToolsModel.create(
                    prompt=text,
                    user_id=user_id,
                    type=task_type,
                    image_path=image_url,
                    ratio=aspect_ratio,
                    message=audio_url,  # Store audio URL in message field
                    transaction_id=transaction_id,
                    status=AI_TOOL_STATUS_PENDING
                )
                TasksModel.create(
                    task_type=TASK_TYPE_GENERATE_VIDEO,
                    task_id=id,
                    status=TASK_STATUS_QUEUED
                )
                # 创建 param_prepare 流水线步骤
                try:
                    from task.pipeline_processor import PipelineProcessor
                    PipelineProcessor.attach_param_prepare_if_needed(id, task_type)
                except Exception as e:
                    logger.warning(f"Failed to create param_prepare steps for ai_tool {id}: {e}")

                return JSONResponse({
                    "success": True,
                    "project_id": id,
                    "status": "submitted",
                    "image_url": image_url,
                    "audio_url": audio_url
                })
            except Exception as db_error:
                logger.error(f"Failed to create database record: {db_error}")
                raise HTTPException(status_code=500, detail=f"数据库错误: {str(db_error)}")
        else:
            raise HTTPException(status_code=400, detail="用户ID不能为空")
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Digital human generation failed: {str(e)}")
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"数字人生成失败: {str(e)}")


@app.post("/api/digital-human-v2")
@require_permission("digital_human:create")
async def digital_human_v2_generate(
    request: Request,
    image: UploadFile = File(..., description="Input image for digital human"),
    text: str = Form(..., description="Text content for digital human to speak (max 1000 characters)"),
    audio: UploadFile = File(..., description="Reference audio file"),
    duration: int = Form(None, description="Billable duration in seconds for audio-driven billing (LTX2.3); omit to keep legacy flat-rate behavior"),
    user_id: int = Form(None, description="User ID"),
    auth_token: str = Form(None, description="Authentication token")
):
    """
    Generate digital human video v2 (LTX2.3+Voice)
    """
    try:
        # Validate text length
        if len(text) > 1000:
            raise HTTPException(
                status_code=400,
                detail="文本内容不能超过1000个字"
            )

        if duration is not None and duration < 1:
            raise HTTPException(
                status_code=400,
                detail="时长参数无效（须为正整数秒）"
            )

        # Save uploaded image
        image_url = await asyncio.to_thread(_save_uploaded_image, image)

        # Save uploaded audio
        audio_url = await asyncio.to_thread(_save_uploaded_image, audio)

        # Task type for digital human v2
        task_type = TaskTypeId.DIGITAL_HUMAN_LTX2_3_VOICE
        task_config = TaskTypeRegistry.get(task_type)
        # 传 duration 时按音频时长档位计费（数据库 implementation_power 优先，兜底实现方默认值）；
        # 缺省保持旧固定费率行为，向后兼容未携带 duration 的调用方
        if task_config and duration:
            computing_power = task_config.get_computing_power(duration=duration)
        else:
            computing_power = task_config.get_computing_power() if task_config else 0

        if CHECK_AUTH_TOKEN:
            headers = {'Authorization': f'Bearer {auth_token}'}
            # Check computing power
            success, message, response_data = await async_make_perseids_request(
                endpoint='user/check_computing_power',
                method='GET',
                headers=headers
            )
            if not success:
                raise HTTPException(
                    status_code=400,
                    detail=message
                )

            user_computing_power = response_data.get('computing_power', 0)
            user_id_from_token = response_data.get('user_id')
            if user_computing_power < computing_power:
                raise HTTPException(
                    status_code=400,
                    detail=f"您的算力不足，需要 {computing_power} 算力，当前仅有 {user_computing_power} 算力"
                )
            if user_id_from_token != user_id:
                raise HTTPException(
                    status_code=400,
                    detail="用户ID不匹配"
                )

        # Generate unique transaction ID
        transaction_id = str(uuid.uuid4())

        # Deduct computing power
        if CHECK_AUTH_TOKEN:
            success, message, response_data = await async_make_perseids_request(
                endpoint='user/calculate_computing_power',
                method='POST',
                headers=headers,
                data={
                    "computing_power": computing_power,
                    "behavior": "deduct",
                    "transaction_id": transaction_id
                }
            )
            if not success:
                logger.error(f"Computing power deduction failed: {message}")

        # Create database record
        if user_id:
            try:
                id = AIToolsModel.create(
                    prompt=text,
                    user_id=user_id,
                    type=task_type,
                    image_path=image_url,
                    audio_path=audio_url,  # v2 uses audio_path field
                    duration=duration,  # billable seconds (None keeps legacy NULL)
                    transaction_id=transaction_id,
                    status=AI_TOOL_STATUS_PENDING
                )
                TasksModel.create(
                    task_type=TASK_TYPE_GENERATE_VIDEO,
                    task_id=id,
                    status=TASK_STATUS_QUEUED
                )
                # 创建 param_prepare 流水线步骤
                try:
                    from task.pipeline_processor import PipelineProcessor
                    PipelineProcessor.attach_param_prepare_if_needed(id, task_type)
                except Exception as e:
                    logger.warning(f"Failed to create param_prepare steps for ai_tool {id}: {e}")

                return JSONResponse({
                    "success": True,
                    "project_id": id,
                    "status": "submitted",
                    "image_url": image_url,
                    "audio_url": audio_url
                })
            except Exception as db_error:
                logger.error(f"Failed to create database record: {db_error}")
                raise HTTPException(status_code=500, detail=f"数据库错误: {str(db_error)}")
        else:
            raise HTTPException(status_code=400, detail="用户ID不能为空")

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Digital human v2 generation failed: {str(e)}")
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"数字人v2生成失败: {str(e)}")


async def _refund_segment_deduction(auth_token: str, transaction_id: str, power: int, reason: str) -> None:
    """分段提交回滚：按原扣费流水号派生幂等退费流水（refund-{原}）退回算力。

    仅在「扣费成功但段记录未建全」的提交期失败路径使用；段进入正常生命周期后
    的退费由调度器（超重试/过期）与 compose 补段流程各自负责，不在此处重复。
    """
    if not CHECK_AUTH_TOKEN or not power:
        return
    try:
        success, message, _ = await async_make_perseids_request(
            endpoint='user/calculate_computing_power',
            method='POST',
            headers={'Authorization': f'Bearer {auth_token}'},
            data={
                "computing_power": power,
                "behavior": "increase",
                "transaction_id": f"refund-{transaction_id}"
            }
        )
        if success:
            logger.info(f"[分段提交回滚] 已退回 {power} 算力（{reason}），原流水 {transaction_id}")
        else:
            logger.error(f"[分段提交回滚] 退费失败（{reason}）流水 {transaction_id}: {message}")
    except Exception as e:
        logger.error(f"[分段提交回滚] 退费异常（{reason}）流水 {transaction_id}: {e}")


async def _submit_segmented_digital_human(
    *,
    user_id: int,
    auth_token: Optional[str],
    text: str,
    image_url: str,
    audio_url: str,
    segment_paths: list,
    segment_durations: list,
    segment_powers: list,
    duration: int,
    max_edge: int,
    start_second: int,
) -> JSONResponse:
    """分段数字人提交（口播 >15s）：逐段建标准任务 + 建 compose_job 编排单。

    ⚠️ 设计要点（见 docs/digital_human_compose_job_plan.md）：
    - 每段是一条**标准** ai_tools(type=35) + tasks(generate_video)，独立计费/退费，
      走既有驱动非分段路径；段之间互不阻塞，不再独占 generate_video 调度槽。
    - compose_job 是纯编排器：只持有有序段 id + 参数快照，不碰钱。
    - 返回 project_id=compose_<id>；前端把 project_id 当不透明字符串，
      轮询 get-status 时由 resolver 分发到 compose_jobs 聚合状态。
    """
    task_type = TaskTypeId.DIGITAL_HUMAN_MINIMAX_H3
    created: list = []            # [{'id': int, 'transaction_id': str, 'power': int}]
    deducted: list = []           # [(transaction_id, power)] 已扣费（回滚需原额退回）
    compose_id: Optional[int] = None

    def _mark_segment_failed(reason: str) -> None:
        """把已创建的段（ai_tools + tasks）置失败，防止调度器继续驱动。"""
        for item in created:
            seg_id = item['id']
            try:
                # tasks 表混存 generate_video(task_id=ai_tools.id) 与
                # compose_job(task_id=compose_jobs.id) 两类行，id 可撞号；
                # 必须按 (task_type, task_id) 定位后走主键更新
                row = TasksModel.get_by_type_and_task_id(
                    TASK_TYPE_GENERATE_VIDEO, seg_id)
                if row:
                    TasksModel.update(row.id, status=TASK_STATUS_FAILED)
            except Exception as e:
                logger.warning(f"[分段提交回滚] 段 {seg_id} tasks 置失败异常: {e}")
            try:
                AIToolsModel.transition_status(
                    seg_id,
                    list(AI_TOOL_ACTIVE_STATUSES),
                    AI_TOOL_STATUS_FAILED,
                    message=reason,
                    completed_time=datetime.now()
                )
            except Exception as e:
                logger.warning(f"[分段提交回滚] 段 {seg_id} ai_tools 置失败异常: {e}")

    try:
        for idx, (seg_path, seg_duration, seg_power) in enumerate(
            zip(segment_paths, segment_durations, segment_powers), start=1
        ):
            seg_transaction_id = str(uuid.uuid4())

            # 1) 逐段扣费（每段独立 transaction_id，退费按段幂等）
            if CHECK_AUTH_TOKEN and seg_power:
                success, message, _ = await async_make_perseids_request(
                    endpoint='user/calculate_computing_power',
                    method='POST',
                    headers={'Authorization': f'Bearer {auth_token}'},
                    data={
                        "computing_power": seg_power,
                        "behavior": "deduct",
                        "transaction_id": seg_transaction_id
                    }
                )
                if not success:
                    logger.error(f"[分段提交] 第 {idx} 段扣费失败: {message}")
                    raise HTTPException(
                        status_code=400,
                        detail=f"第 {idx} 段算力扣减失败: {message}"
                    )
                deducted.append((seg_transaction_id, seg_power))

            # 2) 建段记录（extra_config 不含 dh_segments → 驱动走标准单段路径）
            seg_extra = json.dumps({
                "max_edge": max_edge,
                "start_second": start_second,
                "seg_index": idx,
                "dh_segment": True,
                "compose_id": 0,
            }, ensure_ascii=False)
            seg_id = AIToolsModel.create(
                prompt=text,
                user_id=user_id,
                type=task_type,
                image_path=image_url,
                audio_path=seg_path,
                duration=seg_duration,
                extra_config=seg_extra,
                transaction_id=seg_transaction_id,
                status=AI_TOOL_STATUS_PENDING
            )
            created.append({
                'id': seg_id,
                'transaction_id': seg_transaction_id,
                'power': seg_power,
                'seg_index': idx,
            })

            # 3) 建调度行（与其他视频任务同队列，受槽位/退避统一管理）
            TasksModel.create(
                task_type=TASK_TYPE_GENERATE_VIDEO,
                task_id=seg_id,
                status=TASK_STATUS_QUEUED
            )
            try:
                from task.pipeline_processor import PipelineProcessor
                PipelineProcessor.attach_param_prepare_if_needed(seg_id, task_type)
            except Exception as e:
                logger.warning(f"Failed to create param_prepare steps for segment {seg_id}: {e}")

        if not created:
            raise HTTPException(status_code=400, detail="分段音频为空，无法提交")

        # 4) 建编排单（段 id 顺序即拼接顺序）
        compose_params = {
            "prompt": text,
            "max_edge": max_edge,
            "start_second": start_second,
            "duration": duration,
            "image_url": image_url,
            "audio_url": audio_url,
            "segment_durations": list(segment_durations),
            "segment_paths": list(segment_paths),
        }
        compose_id = ComposeJobModel.create(
            user_id=user_id,
            segment_ai_tool_ids=[item['id'] for item in created],
            params=compose_params
        )

        # 5) 回写各段 compose_id（仅作排查线索；权威来源是 compose_jobs.segment_ai_tool_ids）
        for item in created:
            try:
                AIToolsModel.update_only_fields(
                    item['id'],
                    extra_config=json.dumps({
                        "max_edge": max_edge,
                        "start_second": start_second,
                        "seg_index": item['seg_index'],
                        "dh_segment": True,
                        "compose_id": compose_id,
                    }, ensure_ascii=False)
                )
            except Exception as e:
                logger.warning(f"[分段提交] 段 {item['id']} 回写 compose_id 失败: {e}")

        # 6) 编排任务入队（task_type='compose_job'，由 compose 专用主循环消费）
        TasksModel.create(
            task_type=TASK_TYPE_COMPOSE_JOB,
            task_id=compose_id,
            status=TASK_STATUS_QUEUED
        )

        logger.info(
            f"[分段提交] compose_id={compose_id} user={user_id} 段数={len(created)} "
            f"总时长={duration}s 总算力={sum(segment_powers)}"
        )
        return JSONResponse({
            "success": True,
            "project_id": f"{ComposeJobConstants.PROJECT_ID_PREFIX}{compose_id}",
            "status": "submitted",
            "image_url": image_url,
            "audio_url": audio_url,
            "segment_count": len(created),
        })

    except HTTPException:
        _mark_segment_failed("分段提交失败，任务已取消")
        for txn, power in deducted:
            await _refund_segment_deduction(auth_token, txn, power, "分段提交失败")
        if compose_id:
            try:
                ComposeJobModel.update(compose_id, status=-1, message="分段提交失败，任务已取消")
            except Exception as e:
                logger.warning(f"[分段提交回滚] compose {compose_id} 置失败异常: {e}")
        raise
    except Exception as e:
        logger.error(f"[分段提交] 提交失败: {e}")
        logger.error(traceback.format_exc())
        _mark_segment_failed("分段提交失败，任务已取消")
        for txn, power in deducted:
            await _refund_segment_deduction(auth_token, txn, power, "分段提交失败")
        if compose_id:
            try:
                ComposeJobModel.update(compose_id, status=-1, message="分段提交失败，任务已取消")
            except Exception as up_err:
                logger.warning(f"[分段提交回滚] compose {compose_id} 置失败异常: {up_err}")
        raise HTTPException(status_code=500, detail=f"分段数字人提交失败: {str(e)}")


async def _resolve_digital_human_media_param(file_obj: Optional[UploadFile],
                                             url_value: Optional[str], *, kind: str) -> str:
    """数字人素材二选一：上传文件优先，其次本站 /upload/ URL（结果卡「重新生成」按原参数重提）。

    URL 归一化为 /upload/... 相对路径（host 无关标准形态），并校验本地文件存在——
    驱动按 URL 映射本地文件读取，提前拦截失效素材比在驱动期失败更友好。
    """
    label = "角色图片" if kind == "image" else "驱动音频"
    if file_obj is not None and getattr(file_obj, "filename", None):
        return await asyncio.to_thread(_save_uploaded_image, file_obj)
    candidate = (url_value or "").strip()
    if not candidate:
        raise HTTPException(status_code=400, detail=f"请提供{label}（上传文件或本站 /upload/ URL）")
    normalized = normalize_site_upload_image_url(candidate)
    if not normalized:
        raise HTTPException(status_code=400, detail=f"{label} URL 仅支持本站 /upload/ 资源")
    try:
        local_path = resolve_upload_url_to_local_path(normalized)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{label} URL 非法: {candidate}")
    if not os.path.isfile(local_path):
        raise HTTPException(status_code=400, detail=f"{label}文件不存在或已过期，请重新上传后再生成")
    return normalized


@app.post("/api/digital-human-minimax-h3")
@require_permission("digital_human:create")
async def digital_human_minimax_h3_generate(
    request: Request,
    image: UploadFile = File(None, description="Input image for digital human"),
    text: str = Form(..., description=f"Prompt text for digital human motion (max {H3_LOCKED_PROMPT_MAX_CHARS} characters)"),
    audio: UploadFile = File(None, description="Speaking audio file"),
    image_url: Optional[str] = Form(None, description="本站 /upload/ 图片 URL（替代 image 文件上传，供结果卡重新生成按原参数重提）"),
    audio_url: Optional[str] = Form(None, description="本站 /upload/ 音频 URL（替代 audio 文件上传，供结果卡重新生成按原参数重提）"),
    duration: int = Form(10, description="Total video duration in seconds (4-15 single; 16-30 segmented)"),
    max_edge: int = Form(1280, description="Video max edge length: 720, 1280, 1920"),
    start_second: int = Form(0, description="Second when digital human starts speaking"),
    segment_audio: List[UploadFile] = File(None, description="Segment audio files for >15s split pipeline (each 4-15s)"),
    segment_durations: str = Form(None, description="JSON list of per-segment integer durations, e.g. [15,15]"),
    user_id: int = Form(None, description="User ID"),
    auth_token: str = Form(None, description="Authentication token")
):
    """
    Generate MiniMax H3 digital human video (image + audio + prompt)

    duration <= 15: single-segment generation.
    >15 with segment_audio: compose 模式——每段建一条标准 ai_tools + tasks
    （独立计费/退费，走普通视频任务队列并发执行），另建 compose_jobs 编排单
    负责聚合段状态、补缺口段与 ffmpeg 拼接；返回 project_id=compose_<id>。
    """
    try:
        # H3 的 text 是锁镜头动作提示词（integrated_multimodal_description），
        # 不是口播文案；上限须与客户端 confirm 截断上限 H3_LOCKED_PROMPT_MAX_CHARS
        # 保持一致，否则 VL 生成的长提示词（1300+ 字符）会被此处误拒
        if len(text) > H3_LOCKED_PROMPT_MAX_CHARS:
            raise HTTPException(
                status_code=400,
                detail=f"文本内容不能超过{H3_LOCKED_PROMPT_MAX_CHARS}个字"
            )

        segment_files = list(segment_audio) if segment_audio else []
        parsed_segment_durations: list = []
        if segment_files:
            try:
                parsed_segment_durations = json.loads(segment_durations) if segment_durations else []
            except (ValueError, TypeError):
                raise HTTPException(status_code=400, detail="segment_durations 须为 JSON 整数数组")
            if not isinstance(parsed_segment_durations, list) or \
                    len(parsed_segment_durations) != len(segment_files):
                raise HTTPException(
                    status_code=400,
                    detail="segment_durations 数量须与 segment_audio 文件数一致"
                )
            for sd in parsed_segment_durations:
                if not isinstance(sd, int) or sd < 4 or sd > 15:
                    raise HTTPException(
                        status_code=400,
                        detail=f"分段时长须为 4-15 的整数，收到: {sd}"
                    )
            if sum(parsed_segment_durations) != duration:
                raise HTTPException(
                    status_code=400,
                    detail=f"分段时长之和 {sum(parsed_segment_durations)} 须等于总时长 {duration}"
                )
        elif duration > DIGITAL_HUMAN_H3_MAX_DURATION_SECONDS:
            raise HTTPException(
                status_code=400,
                detail=f"超过 {DIGITAL_HUMAN_H3_MAX_DURATION_SECONDS} 秒的视频须提供 segment_audio 分段音频文件（分段拼接模式）"
            )

        # 单段 4-{DIGITAL_HUMAN_H3_MAX_DURATION_SECONDS}；分段模式总时长 8-600（≥2 段各 4s，
        # 600 为异常兜底上限，实际受口播文案长度自然约束）
        if segment_files:
            if not (8 <= duration <= DIGITAL_HUMAN_SEGMENT_MAX_TOTAL_SECONDS):
                raise HTTPException(
                    status_code=400,
                    detail=f"分段拼接模式总时长须为 8-{DIGITAL_HUMAN_SEGMENT_MAX_TOTAL_SECONDS} 秒，收到 {duration}"
                )
        elif duration not in set(range(4, DIGITAL_HUMAN_H3_MAX_DURATION_SECONDS + 1)):
            raise HTTPException(
                status_code=400,
                detail=f"视频时长仅支持 4-{DIGITAL_HUMAN_H3_MAX_DURATION_SECONDS} 秒（{DIGITAL_HUMAN_H3_MAX_DURATION_SECONDS}-{DIGITAL_HUMAN_SEGMENT_MAX_TOTAL_SECONDS} 秒走分段拼接模式）"
            )

        allowed_max_edges = {720, 1280, 1920}
        if max_edge not in allowed_max_edges:
            raise HTTPException(
                status_code=400,
                detail=f"最长边仅支持 {sorted(allowed_max_edges)}"
            )

        if start_second < 0:
            raise HTTPException(
                status_code=400,
                detail="开始说话秒数不能为负数"
            )

        # 素材二选一：文件上传（对话内首次生成）或本站 /upload/ URL（结果卡重新生成重提）
        image_url = await _resolve_digital_human_media_param(image, image_url, kind="image")
        audio_url = await _resolve_digital_human_media_param(audio, audio_url, kind="audio")

        # 分段音频落盘（wav/mp3 白名单由 media_upload 校验；每段作为独立 ai_tools.audio_path）
        segment_paths: list = []
        for idx, seg in enumerate(segment_files, start=1):
            seg_url = await asyncio.to_thread(_save_uploaded_audio_file, seg, idx)
            segment_paths.append(seg_url)

        task_type = TaskTypeId.DIGITAL_HUMAN_MINIMAX_H3
        task_config = TaskTypeRegistry.get(task_type)
        segment_power_list: list = []
        if segment_files:
            # 分段计费 = 各段档位之和；逐段独立扣费/退费（每段一条 ai_tools 记录）
            segment_power_list = [
                task_config.get_computing_power(duration=sd) if task_config else 0
                for sd in parsed_segment_durations
            ]
            computing_power = sum(segment_power_list)
        else:
            computing_power = task_config.get_computing_power(duration=duration) if task_config else 0

        if CHECK_AUTH_TOKEN:
            headers = {'Authorization': f'Bearer {auth_token}'}
            success, message, response_data = await async_make_perseids_request(
                endpoint='user/check_computing_power',
                method='GET',
                headers=headers
            )
            if not success:
                raise HTTPException(
                    status_code=400,
                    detail=message
                )

            user_computing_power = response_data.get('computing_power', 0)
            user_id_from_token = response_data.get('user_id')
            if user_computing_power < computing_power:
                raise HTTPException(
                    status_code=400,
                    detail=f"您的算力不足，需要 {computing_power} 算力，当前仅有 {user_computing_power} 算力"
                )
            if user_id_from_token != user_id:
                raise HTTPException(
                    status_code=400,
                    detail="用户ID不匹配"
                )

        if not user_id:
            raise HTTPException(status_code=400, detail="用户ID不能为空")

        if segment_files:
            # ===== 分段拼接模式：逐段建标准任务 + compose_job 编排（不占调度槽）=====
            return await _submit_segmented_digital_human(
                user_id=user_id,
                auth_token=auth_token,
                text=text,
                image_url=image_url,
                audio_url=audio_url,
                segment_paths=segment_paths,
                segment_durations=parsed_segment_durations,
                segment_powers=segment_power_list,
                duration=duration,
                max_edge=max_edge,
                start_second=start_second,
            )

        # ===== 单段模式（≤15s）：行为与改造前完全一致 =====
        transaction_id = str(uuid.uuid4())

        if CHECK_AUTH_TOKEN:
            success, message, response_data = await async_make_perseids_request(
                endpoint='user/calculate_computing_power',
                method='POST',
                headers=headers,
                data={
                    "computing_power": computing_power,
                    "behavior": "deduct",
                    "transaction_id": transaction_id
                }
            )
            if not success:
                logger.error(f"Computing power deduction failed: {message}")

        try:
            extra_data = {
                "max_edge": max_edge,
                "start_second": start_second,
            }
            extra_config = json.dumps(extra_data, ensure_ascii=False)

            id = AIToolsModel.create(
                prompt=text,
                user_id=user_id,
                type=task_type,
                image_path=image_url,
                audio_path=audio_url,
                duration=duration,
                extra_config=extra_config,
                transaction_id=transaction_id,
                status=AI_TOOL_STATUS_PENDING
            )
            TasksModel.create(
                task_type=TASK_TYPE_GENERATE_VIDEO,
                task_id=id,
                status=TASK_STATUS_QUEUED
            )
            try:
                from task.pipeline_processor import PipelineProcessor
                PipelineProcessor.attach_param_prepare_if_needed(id, task_type)
            except Exception as e:
                logger.warning(f"Failed to create param_prepare steps for ai_tool {id}: {e}")

            return JSONResponse({
                "success": True,
                "project_id": id,
                "status": "submitted",
                "image_url": image_url,
                "audio_url": audio_url
            })
        except Exception as db_error:
            logger.error(f"Failed to create database record: {db_error}")
            raise HTTPException(status_code=500, detail=f"数据库错误: {str(db_error)}")

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Digital human MiniMax H3 generation failed: {str(e)}")
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"MiniMax H3 数字人生成失败: {str(e)}")


@app.post("/api/audio-generate")
@require_permission("audio:generate")
async def audio_generate(
    request: Request,
    text: str = Form(..., description="Text to generate audio from"),
    ref_audio: Optional[UploadFile] = File(None, description="Reference audio file for voice cloning"),
    emo_ref_audio: Optional[UploadFile] = File(None, description="Emotion reference audio file"),
    ref_audio_url: Optional[str] = Form(None, description="Reference audio URL (alternative to file upload)"),
    emo_ref_audio_url: Optional[str] = Form(None, description="Emotion reference audio URL (alternative to file upload)"),
    emo_ref_video_url: Optional[str] = Form(None, description="Emotion reference video URL (will extract audio)"),
    emo_text: Optional[str] = Form(None, description="Emotion description text"),
    emo_weight: Optional[float] = Form(None, description="Emotion weight (0.0-1.6)"),
    emo_vec: Optional[str] = Form(None, description="Emotion vector control"),
    emo_control_method: Optional[int] = Form(0, description="Emotion control method: 0-same as voice ref, 1-use emotion ref, 2-use emotion vector, 3-use emotion text"),
    user_id: int = Form(None, description="User ID"),
    auth_token: str = Form(None, description="Authentication token")
):
    """
    Submit audio generation task
    Supports voice cloning with reference audio and emotion control
    """
    try:      
        user_id = await resolve_authenticated_user_id(
            request.headers.get("authorization") or auth_token, user_id,
        )
        ref_path = None
        if ref_audio:
            ref_path = await asyncio.to_thread(_save_uploaded_audio, ref_audio)  # Reuse upload function for audio
        elif ref_audio_url:
            ref_path = await _prepare_voice_reference(ref_audio_url)

        # Handle emotion reference audio upload
        emo_ref_path = None
        if emo_ref_audio:
            emo_ref_path = await asyncio.to_thread(_save_uploaded_audio, emo_ref_audio)
        elif emo_ref_video_url:
            # Download video and extract audio
            emo_ref_path = await _download_and_extract_audio_from_video(emo_ref_video_url)
        elif emo_ref_audio_url:
            emo_ref_path = await _prepare_voice_reference(emo_ref_audio_url)
        
        logger.info(f"Audio generation - ref_path: {ref_path}, emo_ref_path: {emo_ref_path}")
        
        # Generate transaction ID
        transaction_id = str(uuid.uuid4())
        
        # Create database record for audio generation task
        audio_id = None
        if user_id:
            try:
                audio_id = await asyncio.to_thread(
                    AIAudioModel.create,
                    text=text,
                    user_id=user_id,
                    ref_path=ref_path,
                    emo_ref_path=emo_ref_path,
                    transaction_id=transaction_id,
                    emo_text=emo_text,
                    emo_weight=emo_weight,
                    emo_vec=emo_vec,
                    emo_control_method=emo_control_method,
                    status=AI_AUDIO_STATUS_PENDING
                )
                await asyncio.to_thread(
                    TasksModel.create,
                    task_type=TASK_TYPE_GENERATE_AUDIO,
                    task_id=audio_id,
                    status=TASK_STATUS_QUEUED
                )
            except Exception as db_error:
                logger.error(f"Failed to create audio database record: {db_error}")
                raise HTTPException(status_code=500, detail=f"创建音频记录失败: {str(db_error)}")
        
        return JSONResponse({
            "audio_id": audio_id,
            "status": "submitted",
            "message": "Successfully submitted audio generation task"
        })
    except UploadValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Audio generation failed: {str(e)}")
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"音频生成失败: {str(e)}")


@app.get("/api/audio-status/{audio_id}")
@require_permission("audio:view_status")
async def audio_status(request: Request, audio_id: int):
    """
    查询音频生成任务状态。
    
    根据 ai_audio 表记录判断：
    - status == AI_AUDIO_STATUS_COMPLETED 且 result_url 有值：SUCCESS
    - status == AI_AUDIO_STATUS_FAILED：FAILED
    - 其他：RUNNING
    """
    try:
        record = AIAudioModel.get_by_id(audio_id)
        if not record:
            raise HTTPException(status_code=404, detail=f"未找到音频任务 {audio_id}")
        
        if record.status == AI_AUDIO_STATUS_COMPLETED and record.result_url:
            # 直接返回 result_url 给前端
            return JSONResponse({
                "audio_id": record.id,
                "status": "SUCCESS",
                "result_url": record.result_url
            })
        elif record.status == AI_AUDIO_STATUS_FAILED:
            return JSONResponse({
                "audio_id": record.id,
                "status": "FAILED",
                "reason": record.message or "音频生成失败"
            })
        else:
            return JSONResponse({
                "audio_id": record.id,
                "status": "RUNNING",
                "message": record.message or "音频生成中，请稍候"
            })
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Audio status check failed: {str(e)}")
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"查询音频状态失败: {str(e)}")


class RechargePackage(BaseModel):
    """算力充值套餐"""
    package_id: int
    computing_power: int
    price: float
    description: Optional[str] = None


class WechatPayRequest(BaseModel):
    """微信支付请求"""
    package_id: int
    user_id: int
    auth_token: str
    is_wechat_browser: bool = False
    openid: Optional[str] = None
    payment_ip: Optional[str] = None


@app.get("/api/wechat/get-openid")
async def get_wechat_openid(code: str):
    """
    通过微信授权code获取用户openid

    可选经由固定出口 IP 的中转节点（squid 正向代理，仅放行
    CONNECT api.weixin.qq.com:443）发起请求，以满足公众号「API IP 白名单」要求。
    开关 pay.wxpay.openid_relay.enabled 关闭或未配置时，行为与改动前完全一致
    （直连、超时 30s、不传 proxy）。运维手册见 docs/backend/wechat_openid_relay.md。

    Args:
        code: 微信授权返回的code

    Returns:
        包含openid的响应
    """
    relay_enabled = False
    fallback_direct = False
    served_via_relay = False
    try:
        # 从动态配置读取微信配置
        app_id = get_dynamic_config_value("pay", "wxpay", "appId", default="")
        app_secret = get_dynamic_config_value("pay", "wxpay", "appSecret", default="")

        if not app_id or not app_secret:
            raise HTTPException(
                status_code=WechatOpenidRelayConstants.HTTP_CONFIG_INCOMPLETE,
                detail=WechatOpenidRelayConstants.MSG_CONFIG_INCOMPLETE,
            )

        # —— 中转开关：关闭/未配置 = 完全走现有直连路径（零行为变化）——
        relay_enabled = WechatOpenidRelayConstants.parse_bool(
            get_dynamic_config_value(
                "pay", "wxpay", "openid_relay",
                WechatOpenidRelayConstants.KEY_ENABLED,
                default=WechatOpenidRelayConstants.ENABLED_DEFAULT,
            ),
            default=WechatOpenidRelayConstants.ENABLED_DEFAULT,
        )
        served_via_relay = relay_enabled

        # 直连超时固定 30s（与改动前一致）；仅中转开启时才读 timeout_seconds
        client_kwargs = {"timeout": WechatOpenidRelayConstants.DIRECT_TIMEOUT_SECONDS}
        if relay_enabled:
            proxy_url = str(get_dynamic_config_value(
                "pay", "wxpay", "openid_relay",
                WechatOpenidRelayConstants.KEY_PROXY_URL,
                default=WechatOpenidRelayConstants.PROXY_URL_DEFAULT,
            ) or "").strip()
            if not proxy_url:
                # 显式开启但配置不完整：拒绝服务，绝不静默直连
                logger.error("openid 中转已开启但 proxy_url 未配置：拒绝服务（不静默直连）")
                raise HTTPException(
                    status_code=WechatOpenidRelayConstants.HTTP_RELAY_NOT_CONFIGURED,
                    detail=WechatOpenidRelayConstants.MSG_RELAY_NOT_CONFIGURED,
                )

            ca_bundle = str(get_dynamic_config_value(
                "pay", "wxpay", "openid_relay",
                WechatOpenidRelayConstants.KEY_CA_BUNDLE,
                default=WechatOpenidRelayConstants.CA_BUNDLE_DEFAULT,
            ) or "").strip()
            fallback_direct = WechatOpenidRelayConstants.parse_bool(
                get_dynamic_config_value(
                    "pay", "wxpay", "openid_relay",
                    WechatOpenidRelayConstants.KEY_FALLBACK_DIRECT,
                    default=WechatOpenidRelayConstants.FALLBACK_DIRECT_DEFAULT,
                ),
                default=WechatOpenidRelayConstants.FALLBACK_DIRECT_DEFAULT,
            )
            try:
                relay_timeout = float(get_dynamic_config_value(
                    "pay", "wxpay", "openid_relay",
                    WechatOpenidRelayConstants.KEY_TIMEOUT_SECONDS,
                    default=WechatOpenidRelayConstants.TIMEOUT_SECONDS_DEFAULT,
                ))
            except (TypeError, ValueError):
                relay_timeout = float(WechatOpenidRelayConstants.TIMEOUT_SECONDS_DEFAULT)
            if relay_timeout <= 0:
                relay_timeout = float(WechatOpenidRelayConstants.TIMEOUT_SECONDS_DEFAULT)
            client_kwargs["timeout"] = relay_timeout

            if proxy_url.startswith(WechatOpenidRelayConstants.HTTPS_PROXY_SCHEME):
                # ssl_context 只用于校验中转自签证书；隧道内主站↔微信的 TLS 仍由
                # httpx 默认 verify=True 端到端校验（绝不可设 verify=False）
                ssl_context = ssl.create_default_context(cafile=ca_bundle or None)
                client_kwargs["proxy"] = httpx.Proxy(proxy_url, ssl_context=ssl_context)
            else:
                client_kwargs["proxy"] = proxy_url

        # 调用微信接口获取openid (使用异步 httpx)
        url = WechatOpenidRelayConstants.WECHAT_OPENID_URL
        params = {
            "appid": app_id,
            "secret": app_secret,
            "code": code,
            "grant_type": WechatOpenidRelayConstants.GRANT_TYPE
        }

        async def _request_openid(request_kwargs):
            """发起一次 openid 换取请求，返回 (response, result)；不缓存 client（支持热切换）。"""
            async with httpx.AsyncClient(**request_kwargs) as client:
                response = await client.get(url, params=params)
                return response, response.json()

        started_at = time.monotonic()
        relay_failure = None  # 中转层失败原因；None 表示请求已抵达微信
        try:
            response, result = await _request_openid(client_kwargs)
            if relay_enabled and response.status_code != 200:
                # 代理层拦截（如 squid 407 认证失败），微信接口并未被调用
                relay_failure = f"HTTP {response.status_code}"
        except (httpx.TransportError, httpx.InvalidURL) as exc:
            if not relay_enabled:
                raise  # 直连路径：保持改动前的 500 行为
            relay_failure = type(exc).__name__
        except ValueError as exc:
            if not relay_enabled:
                raise  # 直连路径：保持改动前的 500 行为
            relay_failure = f"响应非 JSON（{type(exc).__name__}）"

        if relay_failure is not None:
            logger.error(
                f"openid 中转节点不可用（{relay_failure}，耗时 "
                f"{time.monotonic() - started_at:.2f}s）"
            )
            if not fallback_direct:
                # 默认不回落：中转故障与「IP 不在白名单」必须可区分
                raise HTTPException(
                    status_code=WechatOpenidRelayConstants.HTTP_RELAY_UNAVAILABLE,
                    detail=WechatOpenidRelayConstants.MSG_RELAY_UNAVAILABLE,
                )
            logger.warning("openid 中转失败且 fallback_direct=true：回落直连重试一次")
            served_via_relay = False
            response, result = await _request_openid(
                {"timeout": WechatOpenidRelayConstants.DIRECT_TIMEOUT_SECONDS}
            )

        if "openid" in result:
            logger.info(
                f"openid 换取成功（relay={served_via_relay}，耗时 "
                f"{time.monotonic() - started_at:.2f}s）"
            )
            return JSONResponse({
                "success": True,
                "openid": result["openid"],
                "access_token": result.get("access_token"),
                "expires_in": result.get("expires_in")
            })
        else:
            error_msg = result.get("errmsg", "获取openid失败")
            if result.get("errcode") == WechatOpenidRelayConstants.ERRCODE_IP_NOT_IN_WHITELIST:
                logger.error(
                    f"{WechatOpenidRelayConstants.MSG_WHITELIST_HINT}"
                    f"（relay={served_via_relay}）"
                )
            else:
                logger.error(f"Failed to get openid: {result}")
            return JSONResponse({
                "success": False,
                "message": error_msg
            }, status_code=WechatOpenidRelayConstants.HTTP_WECHAT_BUSINESS_ERROR)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Get openid failed: {str(e)}")
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"获取openid失败: {str(e)}")


async def _has_completed_first_recharge(auth_token: str) -> bool:
    """
    调用认证服务接口，判断用户是否已经完成首充
    
    Args:
        auth_token: 用户认证 token
    
    Returns:
        True 表示已经首充，False 表示仍是首充用户
    """
    success, message, response_data = await async_make_perseids_request(
        endpoint='user/check_first_recharge',
        method='GET',
        headers={'Authorization': f'Bearer {auth_token}'}
    )

    if not success:
        logger.error(f"Token verification failed: {message}")
        raise HTTPException(status_code=401, detail="Invalid token")

    logger.info(f"Token verification successful: {response_data}")
    first_recharge = response_data.get('first_recharge')
    if first_recharge is None:
        raise HTTPException(status_code=401, detail="Invalid user information")

    return first_recharge == 1


async def _update_first_recharge_status(auth_token: str) -> None:
    """
    调用认证服务接口，更新用户首充状态
    
    Args:
        auth_token: 用户认证 token
    """
    success, message, response_data = await async_make_perseids_request(
        endpoint='user/update_first_recharge',
        method='POST',
        headers={'Authorization': f'Bearer {auth_token}'}
    )

    if not success:
        logger.error(f"Failed to update first recharge status: {message}")
        raise HTTPException(status_code=400, detail="更新首充状态失败")

    logger.info(f"First recharge status updated successfully: {response_data}")


@app.get("/api/recharge/packages")
@require_permission("computing:view_packages")
async def get_recharge_packages(
    request: Request,
    authorization: Optional[str] = Header(None, alias="Authorization"),
    auth_token: Optional[str] = Query(None, description="legacy：query 传 token 已废弃，仅兼容旧客户端"),
):
    """
    获取算力充值套餐列表

    Args:
        authorization: Authorization: Bearer <token>（推荐）
        auth_token: query 传 token（legacy 兼容，优先级低于 header）

    Returns:
        List of recharge packages with computing power and pricing.
        0.1 元首充福利包已下线，不在 RECHARGE_PACKAGES 中，所有用户都看不到。
    """
    try:
        # token 优先取 Authorization 头；query 传参已废弃（防 URL 泄漏），仅为旧客户端兜底
        resolved_token = extract_bearer_token(authorization) or auth_token
        if not resolved_token:
            raise HTTPException(status_code=401, detail="未提供认证信息")

        # 用 dict(pkg) 浅拷贝每个套餐，避免污染模块级常量 RECHARGE_PACKAGES
        packages = [dict(pkg) for pkg in RECHARGE_PACKAGES]

        # 计算扣邀请佣金后的实际到账算力（针对当前用户；社区版/无邀请人/首充=>全额）
        grants = {}
        try:
            g_ok, g_msg, g_data = await async_make_perseids_request(
                endpoint='commission/recharge_grants',
                method='POST',
                headers={'Authorization': f'Bearer {resolved_token}'}
            )
            if g_ok and g_data:
                grants = g_data.get('grants', {})
        except Exception as e:
            logger.warning(f"Failed to get commission recharge grants: {e}")
        for pkg in packages:
            pid = pkg.get("package_id")
            pkg["granted_computing_power"] = grants.get(pid, pkg["computing_power"])

        return JSONResponse({
            "success": True,
            "packages": packages
        })
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get recharge packages: {str(e)}")
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"获取充值套餐失败: {str(e)}")


@app.post("/api/recharge/wechat-pay")
@require_permission("order:create")
async def create_wechat_payment(request: Request, payment_request: WechatPayRequest):
    """
    创建微信支付订单
    
    Args:
        payment_request: 包含套餐ID、用户ID、认证token和浏览器类型的请求
    
    Returns:
        微信支付二维码URL/JSAPI支付参数和订单信息
    
    TODO: 实现具体的微信支付逻辑
    - 调用微信支付API创建订单
    - 根据is_wechat_browser参数选择支付方式：
      * True: 使用JSAPI支付（微信内浏览器）
      * False: 使用H5支付或Native支付（外部浏览器）
    - 保存订单记录到数据库
    - 实现支付回调处理
    - 支付成功后增加用户算力
    """
    try:
        # 解析本次请求的有效 token：body 优先；cookie 会话（阶段 3c）下前端拿不到
        # token 本体、body 为空，改用 Authorization 头（cookie 翻译中间件已注入）
        auth_token = normalize_authorization_token(payment_request.auth_token)
        if not auth_token:
            auth_token = normalize_authorization_token(request.headers.get("authorization"))
        if not auth_token:
            raise HTTPException(
                status_code=400,
                detail="Authentication token is required"
            )

        # 验证用户登录状态：通过查询算力判断token是否有效
        try:
            success, message, response_data = await async_make_perseids_request(
                endpoint='user/check_computing_power',
                method='GET',
                headers={'Authorization': f'Bearer {auth_token}'}
            )
            
            if not success:
                logger.warning(f"User {payment_request.user_id} authentication failed or expired")
                raise HTTPException(
                    status_code=401,
                    detail="登录已过期，请重新登录"
                )
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Failed to verify user authentication: {str(e)}")
            raise HTTPException(
                status_code=401,
                detail="登录过期，请重新登录"
            )
        
        # 0.1 元首充福利已下线：旧客户端仍可能提交 package_id=5，单独拒绝
        if payment_request.package_id == Commission.FIRST_RECHARGE_PACKAGE_ID:
            raise HTTPException(status_code=400, detail="该套餐已下线")

        # 验证套餐ID
        package_info = None
        for package in RECHARGE_PACKAGES:
            if package["package_id"] == payment_request.package_id:
                package_info = package
                break
        
        if not package_info:
            raise HTTPException(
                status_code=400,
                detail="Invalid package ID"
            )
        
        # 生产安全闸：商户私钥缺失时禁止发起支付/展示二维码
        # （缺失时签名降级为 mock_signature 微信必拒；验签旁路也仅限密钥齐备时可防伪造回调）
        if not wechat_pay_util.has_signing_key():
            logger.error("Wechat merchant private key (secret/wechat/apiclient_key.pem) missing; refuse to create payment order")
            raise HTTPException(status_code=503, detail="微信支付商户密钥未配置，无法发起支付，请联系管理员")

        # 生成订单ID
        order_id = wechat_pay_util.generate_order_id()
        
        # 计算支付金额（单位：分）
        total_fee = int(package_info["price"] * 100)
        body = f"算力充值-{package_info['computing_power']}算力"
        
        # TODO: 配置回调URL
        notify_url = f"{SERVER_HOST}/api/recharge/wechat-callback"
        
        # 根据浏览器类型选择支付方式
        payment_result = {}
        payment_type = ""
        
        if payment_request.is_wechat_browser:
            # 微信内浏览器使用JSAPI支付
            payment_type = "JSAPI"
            
            # 获取用户的openid
            if not payment_request.openid:
                raise HTTPException(
                    status_code=400,
                    detail="微信支付需要用户openid，请先进行微信授权"
                )
            
            payment_result = await asyncio.to_thread(
                wechat_pay_util.create_jsapi_payment,
                order_id=order_id,
                total_fee=total_fee,
                body=body,
                openid=payment_request.openid,
                notify_url=notify_url,
                payer_client_ip=payment_request.payment_ip or "127.0.0.1"
            )
        else:
            # 外部浏览器使用Native扫码支付
            payment_type = "NATIVE"
            
            payment_result = await asyncio.to_thread(
                wechat_pay_util.create_native_payment,
                order_id=order_id,
                total_fee=total_fee,
                body=body,
                notify_url=notify_url,
                payer_client_ip=payment_request.payment_ip or "127.0.0.1"
            )
        
        # 保存订单记录到数据库
        try:
            record_id = PaymentOrdersModel.create(
                order_id=order_id,
                user_id=payment_request.user_id,
                package_id=payment_request.package_id,
                computing_power=package_info["computing_power"],
                price=package_info["price"],
                payment_type=payment_type,
                status=0,  # 0-待支付
                payment_ip=payment_request.payment_ip
            )
            logger.info(f"Saved payment order {record_id} to database")
        except Exception as e:
            logger.error(f"Failed to save payment order to database: {e}")
            # 继续执行，不影响支付流程
        
        logger.info(f"Created {payment_type} payment order {record_id} for user {payment_request.user_id}, package {payment_request.package_id}")
              
        # 返回支付信息
        response_data = {
            "success": True,
            "order_id": record_id,
            "package_id": payment_request.package_id,
            "computing_power": package_info["computing_power"],
            "price": package_info["price"],
            "payment_type": payment_type
        }
        
        # 根据支付类型返回不同的数据
        if payment_type == "JSAPI":
            # JSAPI支付返回支付参数，前端调用微信JSAPI
            response_data["jsapi_params"] = payment_result
            response_data["message"] = "订单创建成功，请在微信中完成支付"
        else:
            # Native支付返回二维码链接
            response_data["code_url"] = payment_result.get("code_url")
            response_data["message"] = "订单创建成功，请使用微信扫码完成支付"
        
        return JSONResponse(response_data)
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create wechat payment: {str(e)}")
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"创建支付订单失败: {str(e)}")


@app.post("/api/recharge/wechat-callback")
async def wechat_payment_callback(request: Request):
    """
    微信支付回调接口（V3 API）
    
    接收微信支付成功后的异步通知
    
    回调数据格式：
    {
        "id": "事件ID",
        "create_time": "创建时间",
        "resource_type": "encrypt-resource",
        "event_type": "TRANSACTION.SUCCESS",
        "summary": "支付成功",
        "resource": {
            "original_type": "transaction",
            "algorithm": "AEAD_AES_256_GCM",
            "ciphertext": "加密数据",
            "associated_data": "附加数据",
            "nonce": "随机串"
        }
    }
    """
    try:
        # 获取回调数据
        body = await request.body()
        callback_data = json.loads(body.decode('utf-8'))
        
        logger.info(f"Received wechat payment callback: {callback_data.get('id')}")
        logger.info(f"Event type: {callback_data.get('event_type')}")
        logger.info(f"callback_data: {callback_data}")
        # TODO: 验证回调签名
        # 从请求头获取签名信息
        timestamp = request.headers.get("Wechatpay-Timestamp")
        nonce = request.headers.get("Wechatpay-Nonce")
        signature = request.headers.get("Wechatpay-Signature")
        serial = request.headers.get("Wechatpay-Serial")
        
        logger.info(f"Timestamp: {timestamp}")
        logger.info(f"Nonce: {nonce}")
        logger.info(f"Signature: {signature}")
        logger.info(f"Serial: {serial}")
        
        if not wechat_pay_util.verify_callback_signature(timestamp, nonce, body, signature,serial):
            logger.error("Invalid callback signature")
            return JSONResponse({"code": "FAIL", "message": "签名验证失败"}, status_code=400)
        
        # 检查事件类型
        event_type = callback_data.get("event_type")
        if event_type != "TRANSACTION.SUCCESS":
            logger.warning(f"Unsupported event type: {event_type}")
            return JSONResponse({"code": "SUCCESS", "message": "OK"})
        
        # 解密资源数据
        resource = callback_data.get("resource", {})
        ciphertext = resource.get("ciphertext")
        associated_data = resource.get("associated_data")
        resource_nonce = resource.get("nonce")
        
        if not ciphertext or not associated_data or not resource_nonce:
            logger.error("Missing encryption parameters in callback")
            return JSONResponse({"code": "FAIL", "message": "缺少加密参数"}, status_code=400)
        
        # 使用APIv3密钥解密
        try:
            decrypted_data = wechat_pay_util.decrypt_callback_resource(
                nonce=resource_nonce,
                ciphertext=ciphertext,
                associated_data=associated_data
            )
        except Exception as e:
            logger.error(f"Failed to decrypt callback data: {str(e)}")
            return JSONResponse({"code": "FAIL", "message": "解密失败"}, status_code=400)
        
        # 解析交易数据
        transaction_data = json.loads(decrypted_data)
        order_id = transaction_data.get("out_trade_no")
        transaction_id = transaction_data.get("transaction_id")
        trade_state = transaction_data.get("trade_state")
        
        logger.info(f"Decrypted transaction: order_id={order_id}, transaction_id={transaction_id}, state={trade_state}")
        
        # 如果支付成功，处理订单
        if trade_state == "SUCCESS":
            # 查询订单
            order = PaymentOrdersModel.get_by_order_id(order_id)
            
            if not order:
                logger.error(f"Order not found: {order_id}")
                return JSONResponse({"code": "FAIL", "message": "订单不存在"}, status_code=400)
            
            # 检查订单状态，避免重复处理
            if order.status == 1:
                logger.info(f"Order already paid: {order_id}")
                return JSONResponse({"code": "SUCCESS", "message": "OK"})
            
            user_id = order.user_id
            # TODO: 增加用户算力
            logger.info(f"Processing payment for user {user_id}")
            success, message, response_data = await async_make_perseids_request(
                endpoint='get_auth_token_by_user_id',
                method='POST',
                data={
                    "user_id": user_id
                }
            )

            if not success:
                logger.error(f"Failed to get auth token for user {user_id}: {message}")
                # 200/204 会被微信视为通知成功并停止全部重试；未入账必须应答
                # 4xx/5xx，让微信按 15s..6h 的重试计划继续投递（如等用户重新
                # 登录后再取到 token 自动补账）。裸 return False 会被 FastAPI
                # 序列化为 200 body `false`，曾把已付款订单变成永不入账的吞单。
                return JSONResponse(
                    {"code": "FAIL", "message": "暂时无法处理订单，等待重试"},
                    status_code=500,
                )
                
            auth_token = response_data['token']
            computing_power = order.computing_power
            
            # 检查是否为首充福利
            if order.package_id == Commission.FIRST_RECHARGE_PACKAGE_ID:
                has_completed_first_recharge = await _has_completed_first_recharge(auth_token)
                if has_completed_first_recharge:
                    computing_power = 4
                    logger.warning(f"User {order.user_id} attempted to purchase first-charge package again, downgrade computing power to {computing_power}")
                    try:
                        PaymentOrdersModel.update_computing_power(order_id, computing_power)
                    except Exception as e:
                        logger.error(f"Failed to update computing power for repeated first-charge order {order_id}: {e}")
                else:
                    # 更新用户首充状态
                    await _update_first_recharge_status(auth_token=auth_token)

            # 邀请抽佣结算（商业版；返回被邀请人到账算力，已按佣金比例打折）。
            # 首充/社区版/无邀请人/未开启抽佣等情况下 service 内部返回全额 computing_power；
            # 若抽佣调用异常，降级为全额算力发放（宁可漏抽佣，不少发用户算力）。
            settle_ok, settle_msg, settle_data = await async_make_perseids_request(
                endpoint='commission/settle',
                method='POST',
                data={
                    "user_id": user_id,
                    "order_id": order_id,
                    "transaction_id": transaction_id,
                    "package_id": order.package_id,
                    "price": order.price,
                    "computing_power": computing_power
                }
            )
            granted_computing_power = computing_power
            if settle_ok and settle_data and 'granted_computing_power' in settle_data:
                granted_computing_power = settle_data['granted_computing_power']
            else:
                logger.warning(f"Commission settle fallback to full power for order {order_id}: {settle_msg}")

            headers = {'Authorization': f'Bearer {auth_token}'}
                        
            # 发起请求，增加算力
            success, message, response_data = await async_make_perseids_request(
                endpoint='user/calculate_computing_power',
                method='POST',
                headers=headers,
                data={
                    "computing_power": granted_computing_power,
                    "behavior": "increase",
                    "transaction_id": transaction_id
                }
            )

            # 校验入账结果：除幂等重放（"该交易已处理"=算力已发放过）外，
            # 任何入账失败都必须应答 5xx 让微信重试，禁止静默应答 SUCCESS
            #（否则已收款订单永远停留在 status=0 且不再有投递，只能手工修库）。
            if not success and message != '该交易已处理':
                logger.error(f"Crediting failed for order {order_id}: {message}")
                return JSONResponse(
                    {"code": "FAIL", "message": "算力入账失败，等待重试"},
                    status_code=500,
                )

            # 入账成功（或幂等重放）后才标记订单已支付：避免 status=1 早退分支
            # 把"已收款未入账"的订单变成吞掉微信重试修复机制的墓碑
            #（订单账本与算力账本是两个存储，无法跨库事务，只能以入账为准收尾）。
            PaymentOrdersModel.update_paid(order_id, transaction_id)

            logger.info(f"Payment processed successfully: order_id={order_id}, user_id={order.user_id}, computing_power={computing_power}")
        
        # 返回成功响应（V3 API使用JSON格式）
        return JSONResponse({"code": "SUCCESS", "message": "OK"})
        
    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse callback data: {str(e)}")
        return JSONResponse({"code": "FAIL", "message": "数据格式错误"}, status_code=400)
    except Exception as e:
        logger.error(f"Wechat payment callback failed: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse({"code": "FAIL", "message": str(e)}, status_code=500)


# Serve upload directory for static file access
upload_dir = os.path.join(APP_DIR, UploadPathConstants.UPLOAD_ROOT)
if not os.path.exists(upload_dir):
    os.makedirs(upload_dir, exist_ok=True)
app.mount("/upload", StaticFiles(directory=upload_dir), name="uploads")

class VideoWorkflowCreateRequest(BaseModel):
    name: str
    description: Optional[str] = None
    cover_image: Optional[str] = None
    status: Optional[int] = 1
    workflow_data: Optional[dict] = None
    style: Optional[str] = None
    style_reference_image: Optional[str] = None
    default_world_id: Optional[int] = None
    workflow_ratio: Optional[str] = None

class VideoWorkflowUpdateRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    cover_image: Optional[str] = None
    status: Optional[int] = None
    workflow_data: Optional[dict] = None
    style: Optional[str] = None
    style_reference_image: Optional[str] = None
    default_world_id: Optional[int] = None
    workflow_ratio: Optional[str] = None


class VideoWorkflowEnvironmentFitRequest(BaseModel):
    image_url: str
    horizon_y: float = DS_ENV_FIT_DEFAULT_HORIZON
    scene_scale: float = DS_ENV_FIT_DEFAULT_SCALE
    ground_y: float = DS_ENV_FIT_DEFAULT_GROUND
    model: Optional[str] = None
    vendor_id: Optional[int] = None
    model_id: Optional[int] = None


@app.post('/api/video-workflow/fit-environment')
@require_permission("video_workflow:update")
async def fit_video_workflow_environment(
    request: Request,
    body: VideoWorkflowEnvironmentFitRequest,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
    header_user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """用 VL 模型估计导演台环境参数，仅允许读取登录用户的工作流预览图。"""
    resolved_user_id, auth_error = await resolve_authorization_user_id(auth_token)
    if auth_error:
        return auth_error
    if header_user_id is not None and header_user_id != resolved_user_id:
        return JSONResponse(
            status_code=403,
            content={"success": False, "error": "X-User-Id 与登录用户不一致"},
        )

    return await fit_environment_from_image(
        image_url=body.image_url,
        user_id=resolved_user_id,
        auth_token=normalize_authorization_token(auth_token),
        model=body.model,
        vendor_id=body.vendor_id,
        model_id=body.model_id,
        horizon_y=body.horizon_y,
        scene_scale=body.scene_scale,
        ground_y=body.ground_y,
    )


class VideoWorkflowCameraChatRequest(BaseModel):
    """导演台对话改机位请求：当前机位 + 场景人偶清单 + 自然语言指令。"""

    class Config:
        # eye/target 为数组或 {x,y,z} 对象均可，交给 parse_camera_instruction 兼容解析
        extra = "allow"

    message: str = ''
    current_camera: Optional[Dict[str, Any]] = None
    entities: Optional[List[Dict[str, Any]]] = None
    model: str = ''
    vendor_id: Optional[int] = None
    model_id: Optional[int] = None


@app.post('/api/video-workflow/camera-chat')
@require_permission("video_workflow:update")
async def camera_chat_for_video_workflow(
    request: Request,
    body: VideoWorkflowCameraChatRequest,
    auth_token: Optional[str] = Header(None, alias="Authorization"),
    header_user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """导演台对话改机位：单轮 LLM 参数提取（不落库，前端应用后随工作流自动保存）。

    与故事板 /scene/{id}/camera-chat 共用 services/storyboard_camera_chat.py，
    本路由面向画布导演台（无分镜归属，鉴权走登录用户）。
    """
    resolved_user_id, auth_error = await resolve_authorization_user_id(auth_token)
    if auth_error:
        return auth_error
    if header_user_id is not None and header_user_id != resolved_user_id:
        return JSONResponse(
            status_code=403,
            content={"success": False, "error": "X-User-Id 与登录用户不一致"},
        )

    message = str(body.message or '').strip()
    if not message:
        return JSONResponse(status_code=400, content={'success': False, 'error': '指令不能为空'})
    camera = body.current_camera or {}
    eye, target = camera.get('eye'), camera.get('target')
    if not isinstance(eye, (list, dict)) or not isinstance(target, (list, dict)):
        return JSONResponse(status_code=400, content={'success': False, 'error': '缺少当前机位数据'})
    if not str(body.model or '').strip():
        return JSONResponse(status_code=400, content={'success': False, 'error': '请先选择对话模型'})

    # 归一化 model_id / vendor_id（统一规则见 normalize_model_selection_refs）
    from llm.llm_client_factory import normalize_model_selection_refs
    numeric_model_id, vendor_id = await asyncio.to_thread(
        normalize_model_selection_refs,
        body.model_id,
        body.vendor_id,
    )

    return await parse_camera_instruction(
        message,
        {'eye': eye, 'target': target, 'fov': camera.get('fov', 50)},
        entities=body.entities or [],
        model=str(body.model).strip(),
        vendor_id=vendor_id,
        model_id=numeric_model_id,
        auth_token=normalize_authorization_token(auth_token),
    )


async def _workflow_view_forbidden(workflow, user_id: int) -> bool:
    """独立空间下，非创建者且非管理员不可查看。共享空间保持原样。"""
    if not Edition.is_space_isolated():
        return False
    if getattr(workflow, 'user_id', None) == user_id:
        return False
    return not await asyncio.to_thread(is_admin_user, user_id)


def _attach_workflow_owner_nicknames(rows, names: dict) -> None:
    for item in rows or []:
        try:
            owner_id = int(item.get('user_id'))
        except (TypeError, ValueError):
            item['owner_nickname'] = ''
            continue
        item['owner_nickname'] = names.get(owner_id) or f"用户{owner_id}"


@app.get('/api/video-workflow/list')
@require_permission("video_workflow:list")
async def get_video_workflow_list(
    request: Request,
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(10, ge=1, le=100, description="每页数量"),
    status: Optional[int] = Query(None, description="状态筛选: 0-禁用, 1-启用, 2-草稿"),
    keyword: Optional[str] = Query(None, description="搜索关键词"),
    order_by: str = Query("create_time", description="排序字段"),
    order_direction: str = Query("DESC", description="排序方向: ASC, DESC"),
    scope: Optional[str] = Query(None, description="不传沿用原列表；mine 只看自己；all/user 仅管理员"),
    owner: Optional[str] = Query(None, description="scope=user 时的昵称、手机号或邮箱"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id")
):
    """
    获取视频工作流列表（分页）。

    不传 scope：沿用原列表。独立空间只含当前用户，共享空间含可见的全部工作流。
    scope=mine 只看自己。scope=all 查看全部，scope=user 按昵称或账号查看，后两者仅管理员。
    """
    try:
        user_id = _get_user_id_from_header(user_id)
        requested = (scope or '').strip().lower()
        if requested not in ('mine', 'all', 'user'):
            requested = ''
        if requested in ('all', 'user'):
            admin = await asyncio.to_thread(is_admin_user, user_id)
            if not admin:
                requested = ''

        owner_ids = None
        include_all = False
        notice = ''
        if requested == 'user':
            query = (owner or '').strip()
            if not query:
                notice = '请输入昵称或账号'
            else:
                owner_ids = await asyncio.to_thread(
                    UsersModel.find_ids_by_nickname_or_account, query
                )
                if not owner_ids:
                    notice = '未找到该用户'
                    owner_ids = []
        elif requested == 'all':
            include_all = True
        elif requested == 'mine':
            owner_ids = [user_id]

        if notice and owner_ids is None:
            return JSONResponse({
                "code": 0,
                "message": notice,
                "data": {
                    "total": 0,
                    "page": page,
                    "page_size": page_size,
                    "data": [],
                    "scope": "user",
                },
            })

        result = await asyncio.to_thread(
            VideoWorkflowModel.list_by_user,
            user_id,
            page,
            page_size,
            order_by,
            order_direction,
            status,
            keyword,
            include_all,
            owner_ids,
        )
        names = await asyncio.to_thread(
            UsersModel.get_display_names,
            [item.get('user_id') for item in (result.get('data') or [])],
        )
        _attach_workflow_owner_nicknames(result.get('data') or [], names)
        result['scope'] = requested or 'mine'
        return JSONResponse({
            "code": 0,
            "message": notice or "success",
            "data": result
        })
    except Exception as e:
        logger.error(f"Failed to get video workflow list: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={"code": -1, "message": f"获取画布列表失败: {str(e)}"}
        )


@app.get('/api/video-workflow/{workflow_id}')
@require_permission("video_workflow:view")
async def get_video_workflow(
    request: Request,
    workflow_id: int,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id")
):
    """
    获取单个视频工作流详情
    """
    try:
        user_id = _get_user_id_from_header(user_id)
        workflow = await asyncio.to_thread(VideoWorkflowModel.get_by_id, workflow_id)
        if not workflow:
            return JSONResponse(
                status_code=404,
                content={"code": -1, "message": "画布不存在"}
            )

        # 独立空间：创建者或管理员可查看。共享空间所有人可访问。
        if await _workflow_view_forbidden(workflow, user_id):
            return JSONResponse(
                status_code=403,
                content={"code": -1, "message": "无权限访问该画布"}
            )
        
        data = workflow.to_dict()
        # 服务端权威内容哈希：前端上传去重门与 PUT CAS（X-Base-Hash）的依据。
        # to_dict 已解析 workflow_data，复用避免大 JSON 二次解析；哈希计算移出事件循环。
        data['content_hash'] = await _content_hash_of(workflow, data['workflow_data'])
        return JSONResponse({
            "code": 0,
            "message": "success",
            "data": data
        })
    except Exception as e:
        logger.error(f"Failed to get video workflow {workflow_id}: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={"code": -1, "message": f"获取画布详情失败: {str(e)}"}
        )


@app.get('/api/video-workflow/{workflow_id}/poll-status')
@require_permission("video_workflow:poll_status")
async def poll_workflow_node_status(
    request: Request,
    workflow_id: int,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id")
):
    """
    轮询工作流中节点的生成状态
    查询有 project_id 但 url 为空的节点，并返回其完成状态
    """
    try:
        user_id = _get_user_id_from_header(user_id)
        
        # 获取工作流数据
        workflow = await asyncio.to_thread(VideoWorkflowModel.get_by_id, workflow_id)
        if not workflow:
            return JSONResponse(
                status_code=404,
                content={"code": -1, "message": "画布不存在"}
            )
        
        # 独立空间：创建者或管理员可查看。共享空间所有人可访问。
        if await _workflow_view_forbidden(workflow, user_id):
            return JSONResponse(
                status_code=403,
                content={"code": -1, "message": "无权限访问该画布"}
            )
        
        # 解析 workflow_data
        workflow_data = workflow.workflow_data
        if isinstance(workflow_data, str):
            try:
                workflow_data = json.loads(workflow_data)
            except:
                workflow_data = {}
        
        if not workflow_data or 'nodes' not in workflow_data:
            # 空/损坏数据分支不传预解析值：poll 解析失败时置 {}，而哈希口径
            # 需与 GET/PUT 一致（损坏 JSON → None），让 compute 自行从原始值解析
            return JSONResponse({
                "code": 0,
                "message": "success",
                "data": {"updated_nodes": [], "content_hash": await _content_hash_of(workflow)}
            })
        
        # 查找有 project_id 但结果为空的节点
        nodes = workflow_data.get('nodes', [])
        updated_nodes = []
        
        for node in nodes:
            node_data = node.get('data', {})
            node_type = node.get('type', '')
            project_id = node_data.get('project_id')
            url = node_data.get('url', '')

            # 宫格拆分节点（isSplit=true）由前端通过 grid-split 接口单独处理，
            # 不在此处返回，避免将原始宫格图 URL 设入节点
            is_grid_node = node_data.get('isSplit') == True and node_data.get('gridIndex')
            if project_id and not url and not is_grid_node:
                # 查询 ai_tools 表获取状态
                try:
                    ai_tool = AIToolsModel.get_by_id(project_id)
                    if ai_tool:
                        # 状态为完成且有结果URL
                        if ai_tool.status == AI_TOOL_STATUS_COMPLETED and ai_tool.result_url:
                            from utils.cdn_util import CDNUtil, CDNStatus

                            file_url, cdn_status = CDNUtil.get_media_url(
                                ai_tool.media_mapping_id,
                                ai_tool.result_url
                            )

                            if cdn_status == CDNStatus.READY:
                                node_status = AI_TOOL_STATUS_COMPLETED
                            elif cdn_status == CDNStatus.PENDING:
                                # CDN 还在处理中，返回 RUNNING 等待
                                node_status = AI_TOOL_STATUS_PROCESSING
                            else:
                                # CDN 未启用或获取失败，使用本地 URL
                                node_status = AI_TOOL_STATUS_COMPLETED

                            updated_nodes.append({
                                'node_id': node.get('id'),
                                'node_type': node_type,
                                'project_id': project_id,
                                'url': file_url,
                                'status': node_status,
                                'message': None
                            })
                        # 状态为失败
                        elif ai_tool.status == AI_TOOL_STATUS_FAILED:
                            updated_nodes.append({
                                'node_id': node.get('id'),
                                'node_type': node_type,
                                'project_id': project_id,
                                'url': None,
                                'status': ai_tool.status,
                                'message': ai_tool.message or '生成失败'
                            })
                except Exception as e:
                    logger.error(f"Failed to query ai_tool for project_id {project_id}: {e}")
                    continue
        
        # 查询当前世界的 characters、props、locations 列表
        world_id = getattr(workflow, 'default_world_id', None)
        characters = []
        props_list = []
        locations = []
        
        if world_id:
            try:
                char_result = CharacterModel.list_by_world(world_id=world_id, page=1, page_size=200)
                characters = char_result.get('data', [])
            except Exception as e:
                logger.error(f"Failed to query characters for world {world_id}: {e}")

            # 自愈：对数据库中缺少 reference_images 的角色，从 JSON 文件补齐并回写数据库
            try:
                from script_writer_core.mcp_tool import get_file_manager
                file_manager = get_file_manager()
                for char_data in characters:
                    ref_imgs = char_data.get('reference_images')
                    db_count = len(ref_imgs) if isinstance(ref_imgs, list) else 0
                    if db_count <= 1:
                        json_data = file_manager.get_character_json(
                            char_data['name'], str(user_id), str(world_id)
                        )
                        if json_data and json_data.get('reference_images'):
                            file_ref_images = json_data['reference_images']
                            if isinstance(file_ref_images, list) and len(file_ref_images) > db_count:
                                char_data['reference_images'] = file_ref_images
                                # 回写数据库，后续轮询不再需要读文件
                                try:
                                    CharacterModel.update(char_data['id'], reference_images=file_ref_images)
                                    logger.info(f"自愈同步角色 {char_data['name']} 的 reference_images 到数据库 ({db_count}->{len(file_ref_images)})")
                                except Exception as db_err:
                                    logger.warning(f"回写角色 {char_data['name']} reference_images 到数据库失败: {db_err}")
            except Exception as sync_err:
                logger.warning(f"同步角色 reference_images 失败(非阻塞): {sync_err}")
            
            try:
                props_result = PropsModel.list_by_world(world_id=world_id, page=1, page_size=200)
                props_list = props_result.get('data', [])
            except Exception as e:
                logger.error(f"Failed to query props for world {world_id}: {e}")
            
            try:
                loc_result = LocationModel.list_by_world(world_id=world_id, page=1, page_size=200)
                locations = loc_result.get('data', [])
            except Exception as e:
                logger.error(f"Failed to query locations for world {world_id}: {e}")
        
        return JSONResponse({
            "code": 0,
            "message": "success",
            "data": {
                "updated_nodes": updated_nodes,
                "total": len(updated_nodes),
                "characters": characters,
                "props": props_list,
                "locations": locations,
                # 服务端权威内容哈希：前端去重门据此感知服务端内容是否
                # 被其他会话/迟到请求改变（此时放弃跳过、重传收敛）。
                # 复用上面已解析的 workflow_data，哈希计算移出事件循环
                "content_hash": await _content_hash_of(workflow, workflow_data)
            }
        })
        
    except Exception as e:
        logger.error(f"Failed to poll workflow node status for workflow {workflow_id}: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={"code": -1, "message": f"轮询节点状态失败: {str(e)}"}
        )


@app.post('/api/video-workflow/upload')
@require_permission("video_workflow:upload")
async def upload_workflow_asset(
    request: Request,
    file: UploadFile = File(..., description="要上传的图片、视频或音频文件"),
    user_id: Optional[int] = Header(None, alias="X-User-Id")
):
    """
    上传工作流素材（图片、视频或音频）
    返回可访问的永久URL

    安全校验：身份以登录态为准（X-User-Id 客户端可伪造，仅用于一致性比对）、
    扩展名白名单 + 魔数校验 + 大小上限（防伪造 Content-Type 落盘 .html/.svg
    形成同域存储型 XSS，详见 utils/media_upload.py）。
    """
    try:
        # 登录身份即资源归属（require_permission 已完成 token 校验并注入）：
        # 落盘目录按 uid 隔离且文件永久保留（NEVER_EXPIRE + CDN 上传），
        # 不能拿客户端自报的 X-User-Id 作为目录依据
        auth_user_id = get_auth_user_id(request)
        if auth_user_id is None:
            return JSONResponse(
                status_code=401,
                content={"code": -1, "message": "未获取到登录身份，请重新登录"}
            )
        mismatch = check_claimed_user_id(user_id, auth_user_id)
        if mismatch is not None:
            return mismatch

        # 验证文件类型（Content-Type 仅作初筛，真实防线在保存时的
        # 扩展名白名单 + 魔数校验，二者客户端均可伪造）
        content_type = file.content_type or ""
        if not (content_type.startswith("image/") or content_type.startswith("video/") or content_type.startswith("audio/")):
            return JSONResponse(
                status_code=400,
                content={"code": -1, "message": "仅支持图片、视频或音频文件"}
            )

        # 保存文件并获取URL（用户隔离目录）
        request_host = _get_request_host(request)
        file_url = await asyncio.to_thread(_save_user_asset, file, auth_user_id, "workflow", request_host)

        return JSONResponse({
            "code": 0,
            "message": "上传成功",
            "data": {"url": file_url}
        })
    except UploadValidationError as e:
        return JSONResponse(
            status_code=400,
            content={"code": -1, "message": str(e)}
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to upload workflow asset: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={"code": -1, "message": f"上传失败: {str(e)}"}
        )


# ===== 工作流素材前端直传（视频/图片/音频；CDN 未启用时前端自动降级 multipart）=====
# 流程：upload-token（经 BaseFileStorage.get_browser_upload_info 颁发直传凭证，
# 七牛/OSS/S3 等品牌协议封装在各自存储实现内）→ 浏览器 XHR 直传存储（不占服务器带宽）→
# upload-confirm 服务端从存储回源下载到本地（大小+魔数校验）→ 本地落盘成功才入库。
# 本地文件为主副本、CDN 为加速层；mapping 建立时 cloud_path 已置位，
# 首个播放请求直接 302 命中 CDN，消除 multipart 链路"本地 206→302"的服务中切换竞态。

# confirm 回源下载专用长寿线程池（模块级，禁用 with 上下文——红线第 10 条）：
# 线程不可取消，慢速滴流下载会让线程存活超过 wait_for 时限；用独立小池隔离，
# 避免占满默认执行器（asyncio.to_thread 共享池）拖累 multipart 落盘等其他 to_thread 调用。
_confirm_download_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="cdn-confirm-dl")

# 回源下载的同步实现（工作线程中执行；线程不可取消，靠 httpx 自身超时收敛：
# WORKFLOW_DIRECT_DOWNLOAD_HTTP_TIMEOUT 是"单次读空闲超时"而非总时长，
# 慢速但持续的下载可存活超过 wait_for 时限，wait_for 只决定接口多早放弃并降级）。
# 临时文件在 finally 中清理（超时红线第 10 条：被 wait_for 包装的 coroutine 必须自清理）。
def _download_cdn_asset_to_local(download_url: str, final_path: str, ext: str,
                                 expected_size: int, max_bytes: int,
                                 headers=None) -> int:
    # tmp 名带 uuid：同 key 并发 confirm（前端超时重试）不会互写同一临时文件
    tmp_path = f"{final_path}.{uuid.uuid4().hex[:8]}.download_tmp"
    total = 0
    try:
        timeout = WORKFLOW_DIRECT_DOWNLOAD_HTTP_TIMEOUT
        request_headers = headers or {}
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            with client.stream("GET", download_url, headers=request_headers) as resp:
                resp.raise_for_status()
                magic_checked = False
                with open(tmp_path, "wb") as f:
                    for chunk in resp.iter_bytes(MediaUploadSafetyConstants.CHUNK_SIZE):
                        if not chunk:
                            continue
                        if not magic_checked:
                            if not check_media_magic(ext, chunk[:MediaUploadSafetyConstants.MAGIC_SCAN_BYTES]):
                                raise UploadValidationError(
                                    f"文件内容与 {ext} 格式不符（魔数校验失败）"
                                )
                            magic_checked = True
                        total += len(chunk)
                        if total > max_bytes:
                            raise UploadValidationError(
                                f"文件大小超过限制（{max_bytes // (1024 * 1024)}MB）"
                            )
                        if expected_size and total > expected_size:
                            raise UploadValidationError("回源内容与七牛元数据大小不符")
                        f.write(chunk)
        if total == 0:
            raise UploadValidationError("回源下载内容为空")
        if expected_size and total != expected_size:
            raise UploadValidationError(
                f"回源内容大小不一致（期望 {expected_size} 字节，实际 {total} 字节）"
            )
        os.replace(tmp_path, final_path)  # 原子落盘：校验全通过才可见
        return total
    finally:
        # 成功路径 tmp 已被 rename 不存在；失败路径清理半成品
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            logger.warning(f"清理直传回源半成品失败: {tmp_path}")


@app.post('/api/video-workflow/upload-token')
@require_permission("video_workflow:upload")
async def upload_workflow_asset_direct_token(
    request: Request,
    filename: str = Form(..., description="原始文件名（用于扩展名白名单与大小上限校验）"),
    size: Optional[int] = Form(None, description="文件大小（字节），用于预校验"),
    user_id: Optional[int] = Header(None, alias="X-User-Id")
):
    """
    颁发工作流素材前端直传七牛的上传凭证

    仅 server.auto_upload_to_cdn=true 时可用；未启用 CDN 返回
    data.direct_upload=false，前端降级走既有 multipart 上传（/api/video-workflow/upload），
    行为与直传功能上线前完全一致。TIFF 素材同样返回 direct_upload=false：
    TIFF 落盘前必须转 PNG，而直传路径服务端不碰原始字节，转码只能发生在
    回源下载之后，key 已固定为 .tif 会与本地 .png 脱节，故统一走 multipart。

    前端直传成功后必须调用 /api/video-workflow/upload-confirm。
    """
    auth_user_id = get_auth_user_id(request)
    if auth_user_id is None:
        return JSONResponse(
            status_code=401,
            content={"code": -1, "message": "未获取到登录身份，请重新登录"}
        )
    mismatch = check_claimed_user_id(user_id, auth_user_id)
    if mismatch is not None:
        return mismatch

    if not get_config().get("server", {}).get("auto_upload_to_cdn", False):
        return JSONResponse({
            "code": 0,
            "message": "CDN 未启用，走服务器上传",
            "data": {"direct_upload": False, "reason": "cdn_disabled"}
        })

    try:
        ext = resolve_media_extension(filename)
    except UploadValidationError as e:
        return JSONResponse(status_code=400, content={"code": -1, "message": str(e)})

    max_bytes = await asyncio.to_thread(
        resolve_upload_limit_bytes_for_ext, ext, get_dynamic_config_value
    )
    if size is not None and size <= 0:
        return JSONResponse(
            status_code=400,
            content={"code": -1, "message": "文件大小非法"}
        )
    if size is not None and size > max_bytes:
        return JSONResponse(
            status_code=400,
            content={"code": -1, "message": f"文件大小超过限制（{max_bytes // (1024 * 1024)}MB）"}
        )

    if ext in (MediaUploadSafetyConstants.TIFF_EXTS + MediaUploadSafetyConstants.JFIF_EXTS):
        return JSONResponse({
            "code": 0,
            "message": "TIFF/JFIF 需服务端归一化，走服务器上传",
            "data": {"direct_upload": False, "reason": "tiff_unsupported"}
        })

    try:
        from utils.file_storage import get_file_storage
        storage = get_file_storage(section="qiniu_long_term")
    except ValueError as e:
        logger.error(f"直传凭证颁发失败（CDN 存储配置不完整）: {e}")
        return JSONResponse(
            status_code=500,
            content={"code": -1, "message": "CDN 存储配置不完整，请联系管理员"}
        )

    info = generate_upload_filename(prefix="workflow", extension=ext)
    key = f"{UploadPathConstants.UPLOAD_ROOT}/workflow/{auth_user_id}/{info.filename}"
    # 面向 BaseFileStorage 接口颁发直传信息：七牛 form 协议 / OSS PostObject /
    # S3 presigned PUT 等品牌细节全部封装在各存储实现内，端点不感知。
    # 后端不支持浏览器直传（无该方法——鸭子类型存储 / 方法返回 None）时降级 multipart
    #（hasattr 防御同 world-upload-token 端点先例）。
    get_upload_info = getattr(storage, "get_browser_upload_info", None)
    if get_upload_info is None:
        return JSONResponse({
            "code": 0,
            "message": "当前存储后端不支持前端直传，走服务器上传",
            "data": {"direct_upload": False, "reason": "backend_unsupported"}
        })
    upload_info = await get_upload_info(
        key=key,
        max_bytes=max_bytes,
        expires=QINIU_DIRECT_UPLOAD_TOKEN_EXPIRES,
    )
    if not upload_info:
        return JSONResponse({
            "code": 0,
            "message": "当前存储后端不支持前端直传，走服务器上传",
            "data": {"direct_upload": False, "reason": "backend_unsupported"}
        })
    return JSONResponse({
        "code": 0,
        "message": "success",
        "data": upload_info
    })


@app.post('/api/video-workflow/upload-confirm')
@require_permission("video_workflow:upload")
async def confirm_workflow_asset_direct_upload(
    request: Request,
    key: str = Form(..., description="直传成功后的七牛 key（upload/workflow/{uid}/xxx.ext）"),
    user_id: Optional[int] = Header(None, alias="X-User-Id")
):
    """
    确认工作流素材直传完成：回源下载到本地（主副本）+ 校验通过后才入库

    1. 校验 key 归属当前登录用户且扩展名在白名单内；
    2. 向七牛 stat 核实文件真实存在与大小一致（防伪造登记）；
    3. 从七牛签名 URL 流式下载到本地素材目录（临时文件 + 原子落盘，
       大小上限与魔数校验与 multipart 链路同款防线）；
    4. 本地文件落盘成功才插入 media_file_mapping（cloud_path 直接置位）；
    5. 返回与 multipart 链路同款的本站永久 URL（/upload/ 路径，永不过期，
       访问时由 cdn_redirect_middleware 现签 302 到七牛）。

    幂等：mapping 已存在时直接返回 URL。任何失败前端降级走 multipart 重传。
    """
    auth_user_id = get_auth_user_id(request)
    if auth_user_id is None:
        return JSONResponse(
            status_code=401,
            content={"code": -1, "message": "未获取到登录身份，请重新登录"}
        )
    mismatch = check_claimed_user_id(user_id, auth_user_id)
    if mismatch is not None:
        return mismatch

    if not get_config().get("server", {}).get("auto_upload_to_cdn", False):
        return JSONResponse(
            status_code=400,
            content={"code": -1, "message": "CDN 未启用，直传确认不可用，请走服务器上传"}
        )

    # key 必须落在当前登录用户自己的素材目录，且不含路径穿越/嵌套段
    expected_prefix = f"{UploadPathConstants.UPLOAD_ROOT}/workflow/{auth_user_id}/"
    filename = os.path.basename(key.replace("\\", "/"))
    if (not key.startswith(expected_prefix)
            or key != expected_prefix + filename
            or filename in ("", ".", "..")):
        return JSONResponse(
            status_code=400,
            content={"code": -1, "message": "非法的文件 key"}
        )

    try:
        ext = resolve_media_extension(filename)
    except UploadValidationError as e:
        return JSONResponse(status_code=400, content={"code": -1, "message": str(e)})
    if ext in (MediaUploadSafetyConstants.TIFF_EXTS + MediaUploadSafetyConstants.JFIF_EXTS):
        return JSONResponse(
            status_code=400,
            content={"code": -1, "message": "TIFF/JFIF 素材不支持直传，请走服务器上传"}
        )

    max_bytes = await asyncio.to_thread(
        resolve_upload_limit_bytes_for_ext, ext, get_dynamic_config_value
    )

    try:
        from utils.file_storage import get_file_storage
        storage = get_file_storage(section="qiniu_long_term")
    except ValueError as e:
        logger.error(f"直传确认失败（CDN 存储配置不完整）: {e}")
        return JSONResponse(
            status_code=500,
            content={"code": -1, "message": "CDN 存储配置不完整，请联系管理员"}
        )

    # 幂等：重复 confirm（如前端重试）直接返回既有 URL
    from model.media_file_mapping import MediaFileMappingModel
    existing = await asyncio.to_thread(MediaFileMappingModel.get_by_local_path, key)
    if existing:
        file_url = build_upload_url("workflow", str(auth_user_id), filename, host=_get_request_host(request))
        return JSONResponse({
            "code": 0,
            "message": "上传成功",
            "data": {"url": file_url}
        })

    # 七牛侧核实文件真实存在（防伪造 confirm）
    meta = await storage.stat(key)
    if not meta:
        return JSONResponse(
            status_code=400,
            content={"code": -1, "message": "七牛侧未找到该文件，请重新上传"}
        )
    try:
        expected_size = int(meta.get("fsize") or 0)
    except (TypeError, ValueError):
        expected_size = 0
    if expected_size > max_bytes:
        return JSONResponse(
            status_code=400,
            content={"code": -1, "message": f"文件大小超过限制（{max_bytes // (1024 * 1024)}MB）"}
        )

    # 回源下载到本地素材目录（主副本）；本地落盘成功才入库。
    # 用 confirm 专用线程池（隔离默认执行器），wait_for 只约束接口侧放弃时限；
    # 线程本身不可取消，靠 httpx 单次读空闲超时自然收敛（见 _download_cdn_asset_to_local 注释）。
    asset_dir = get_upload_subdir("workflow", str(auth_user_id))
    final_path = os.path.join(asset_dir, filename)
    # 七牛 confirm 走源站管理下载，不走 CDN 域名。其他后端没有该方法时仍用下载 URL。
    # 源站域名解析失败必须落在下面的 try 里返回 502，禁止静默退回 CDN。
    origin_builder = getattr(storage, "get_origin_download_request", None)
    started = time.monotonic()
    try:
        download_headers = None
        if callable(origin_builder):
            origin = await asyncio.to_thread(origin_builder, key)
            if not isinstance(origin, dict) or not origin.get("url"):
                raise RuntimeError("七牛源站下载地址无效")
            download_url = origin["url"]
            download_headers = origin.get("headers") or None
        else:
            download_url = storage.get_download_url(
                key, expires=WORKFLOW_DIRECT_UPLOAD_CONFIRM_TIMEOUT)
        total = await asyncio.wait_for(
            asyncio.get_running_loop().run_in_executor(
                _confirm_download_executor,
                _download_cdn_asset_to_local,
                download_url, final_path, ext, expected_size, max_bytes, download_headers
            ),
            timeout=WORKFLOW_DIRECT_UPLOAD_CONFIRM_TIMEOUT,
        )
    except asyncio.TimeoutError:
        logger.warning(f"直传回源下载超时: key={key}, timeout={WORKFLOW_DIRECT_UPLOAD_CONFIRM_TIMEOUT}s")
        return JSONResponse(
            status_code=504,
            content={"code": -1, "message": "回源下载超时，请重试或走服务器上传"}
        )
    except UploadValidationError as e:
        return JSONResponse(status_code=400, content={"code": -1, "message": str(e)})
    except Exception as e:
        logger.error(f"直传回源下载失败: key={key}, error={e}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=502,
            content={"code": -1, "message": "回源下载失败，请重试或走服务器上传"}
        )
    elapsed = time.monotonic() - started

    # 同步 DB 调用放入工作线程，不阻塞事件循环（与 multipart 链路同款约束）
    await asyncio.to_thread(
        register_direct_uploaded_mapping,
        user_id=auth_user_id,
        local_path=key,
        entity_type=MediaFileEntity.WORKFLOW,
        policy_code=MediaFilePolicy.NEVER_EXPIRE,
        file_size=total,
    )
    logger.info(
        f"直传素材回源落盘完成: key={key}, size={total}, elapsed={elapsed:.2f}s"
    )

    file_url = build_upload_url("workflow", str(auth_user_id), filename, host=_get_request_host(request))
    return JSONResponse({
        "code": 0,
        "message": "上传成功",
        "data": {"url": file_url}
    })


class DescribeImageRequest(BaseModel):
    """VL 识图生成描述（360 全景节点连入无提示词图片时自动调用）"""
    image_url: str
    model: Optional[str] = None
    model_id: Optional[int] = None
    vendor_id: Optional[int] = None
    # 业务提示词用途：panorama（360 全景场景描述，默认）/ image_prompt（文生图提示词反推）
    purpose: Optional[str] = "panorama"


@app.post('/api/video-workflow/describe-image')
@require_permission("world:view_files")
async def describe_workflow_image(
    request: Request,
    body: DescribeImageRequest,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id")
):
    """
    任意图片 → VL 模型生成描述提示词

    360 全景节点连入图片节点且图片无提示词时，前端自动调用本接口识图，
    生成的描述填入全景节点提示词（不覆盖用户已输入内容）。
    purpose=image_prompt 时反推文生图提示词（提示词反推节点使用）。
    走 LLM token 计费（call_api 内部上报）。
    """
    from services.image_describe import describe_image

    try:
        token = (auth_token or '').strip()
        if token.lower().startswith('bearer '):
            token = token[7:].strip()
        if not body.image_url or not body.image_url.strip():
            return JSONResponse({'success': False, 'error': '缺少图片 url'}, status_code=400)

        result = await describe_image(
            image_url=body.image_url.strip(),
            user_id=user_id,
            auth_token=token or None,
            model=body.model,
            model_id=body.model_id,
            vendor_id=body.vendor_id,
            purpose=body.purpose,
        )
        if not result.get('success'):
            status_code = 504 if '超时' in str(result.get('error') or '') else 400
            return JSONResponse({
                'success': False,
                'error': result.get('error') or '识图生成描述失败',
            }, status_code=status_code)
        return JSONResponse({
            'success': True,
            'description': result.get('description'),
            'model': result.get('model'),
            'vendor_id': result.get('vendor_id'),
        })
    except Exception as e:
        logger.error(f"VL 图片描述失败: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse({'success': False, 'error': f'识图生成描述失败: {str(e)}'}, status_code=500)


@app.post('/api/video-workflow/extract-frame')
@require_permission("video_workflow:upload")
async def extract_video_frame(
    request: Request,
    file: Optional[UploadFile] = File(None, description="视频文件"),
    video_url: Optional[str] = Form(None, description="视频URL（与file二选一）"),
    frame_type: str = Form("first", description="帧类型: first=首帧, last=尾帧, custom=自定义时间点, keyframes=关键帧候选"),
    time_sec: Optional[float] = Form(None, description="自定义时间点（秒），frame_type=custom 时必填"),
    start_time: Optional[float] = Form(None, description="关键帧起始时间（秒），frame_type=keyframes 时生效，只提取该时刻之后的关键帧"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id")
):
    """
    从视频中提取帧图片

    接收视频文件或视频URL，使用FFmpeg提取指定帧，返回图片URL。
    frame_type: first=首帧, last=尾帧, custom=自定义时间点（需 time_sec）,
                keyframes=关键帧候选（场景切换检测+均匀采样，返回多帧供前端选择）
    """
    try:
        user_id = _get_user_id_from_header(user_id)

        # 验证帧类型
        if frame_type not in ("first", "last", "custom", "keyframes"):
            return JSONResponse(
                status_code=400,
                content={"code": -1, "message": "帧类型必须是 first / last / custom / keyframes"}
            )

        # custom 必须带有效时间点
        if frame_type == "custom" and (time_sec is None or time_sec < 0):
            return JSONResponse(
                status_code=400,
                content={"code": -1, "message": "自定义时间点(frame_type=custom)必须提供非负的 time_sec"}
            )

        # 关键帧起始时间校验
        if start_time is not None and start_time < 0:
            return JSONResponse(
                status_code=400,
                content={"code": -1, "message": "start_time 必须为非负数"}
            )

        # 验证输入：file 或 video_url 必须有一个
        if not file and not video_url:
            return JSONResponse(
                status_code=400,
                content={"code": -1, "message": "必须提供视频文件或视频URL"}
            )

        request_host = _get_request_host(request)
        temp_dir = get_upload_temp_dir()

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        unique_id = str(uuid.uuid4())[:8]
        video_path = None
        video_filename = None
        need_cleanup = False  # 是否需要清理临时视频文件

        # 获取视频文件
        if video_url:
            # 从URL获取视频路径（本地服务器上的文件）
            # URL格式: http://host/upload/temp/20250101/video_xxx.mp4 或 /upload/xxx
            if video_url.startswith("/upload/") or "/upload/" in video_url:
                # 转换为本地文件路径
                video_path = resolve_upload_url_to_local_path(video_url)
                video_filename = os.path.basename(video_path)

                if not os.path.exists(video_path):
                    return JSONResponse(
                        status_code=400,
                        content={"code": -1, "message": "视频文件不存在"}
                    )
            else:
                # 外部URL，需要下载
                return JSONResponse(
                    status_code=400,
                    content={"code": -1, "message": "不支持外部视频URL，请上传视频文件"}
                )
        else:
            # 从上传的文件获取
            content_type = file.content_type or ""
            if not content_type.startswith("video/"):
                return JSONResponse(
                    status_code=400,
                    content={"code": -1, "message": "仅支持视频文件"}
                )

            ext = os.path.splitext(file.filename or "video.mp4")[1] or ".mp4"
            video_filename = f"video_{timestamp}_{unique_id}{ext}"
            video_path = os.path.join(temp_dir, video_filename)

            # 保存视频文件
            content = await file.read()
            with open(video_path, "wb") as f:
                f.write(content)
            need_cleanup = True  # 上传的文件需要清理

        try:
            if frame_type == "keyframes":
                # 关键帧候选：一次返回一批（场景切换+均匀采样），由前端渲染网格供用户选择；
                # start_time 翻页续批：只提取该时刻之后的候选，响应带 last_time_sec 供前端推进起点
                kf_start = float(start_time) if start_time is not None else 0.0
                name_prefix = f"keyframe_{timestamp}_{unique_id}"
                frames = await extract_keyframe_candidates(video_path, temp_dir, name_prefix, start_time=kf_start)
                date_dir = datetime.now().strftime('%Y%m%d')
                logger.info(f"成功提取关键帧候选: {video_filename} -> {len(frames)} 帧 (start={kf_start:.2f}s)")
                return JSONResponse({
                    "code": 0,
                    "message": "提取成功",
                    "data": {
                        "frames": [
                            {
                                "url": f"{request_host}/upload/temp/{date_dir}/{os.path.basename(fr['path'])}",
                                "time_sec": fr["time_sec"]
                            }
                            for fr in frames
                        ],
                        "frame_type": "keyframes",
                        "start_time": kf_start,
                        # 末帧时间：前端将其写回起始时间，实现"不断点击、不断向后提取"
                        "last_time_sec": frames[-1]["time_sec"] if frames else kf_start
                    }
                })

            # 单帧提取（first / last / custom）
            if frame_type == "first":
                image_filename = f"first_frame_{timestamp}_{unique_id}.jpg"
                image_path = os.path.join(temp_dir, image_filename)
                await extract_first_frame(video_path, image_path)
            elif frame_type == "last":
                image_filename = f"last_frame_{timestamp}_{unique_id}.jpg"
                image_path = os.path.join(temp_dir, image_filename)
                await extract_last_frame(video_path, image_path)
            else:  # custom
                # 时间点越界校验（视频流时长；probe 失败时跳过校验，由提取链兜底报错）
                duration = await probe_stream_duration(video_path)
                if duration is not None and time_sec >= duration:
                    return JSONResponse(
                        status_code=400,
                        content={"code": -1, "message": f"时间点 {time_sec:.2f}s 超出视频时长 {duration:.2f}s"}
                    )
                image_filename = f"frame_{time_sec:.2f}s_{timestamp}_{unique_id}.jpg"
                image_path = os.path.join(temp_dir, image_filename)
                await extract_frame_at(video_path, image_path, time_sec)

            image_url = f"{request_host}/upload/temp/{datetime.now().strftime('%Y%m%d')}/{image_filename}"
            logger.info(f"成功提取帧({frame_type}): {video_filename} -> {image_filename}")

            data = {
                "url": image_url,
                "filename": image_filename,
                "frame_type": frame_type
            }
            if frame_type == "custom" and time_sec is not None:
                data["time_sec"] = time_sec

            return JSONResponse({
                "code": 0,
                "message": "提取成功",
                "data": data
            })
        finally:
            # 上传的临时视频文件用完即删（/upload/ URL 引用的服务端文件不删）
            if need_cleanup and video_path and os.path.exists(video_path):
                try:
                    os.remove(video_path)
                except OSError:
                    logger.warning(f"临时视频文件清理失败: {video_path}")

    except FrameExtractError as e:
        logger.error(f"FFmpeg提取帧失败: {str(e)}")
        return JSONResponse(
            status_code=500,
            content={"code": -1, "message": str(e)}
        )
    except Exception as e:
        logger.error(f"Failed to extract frame: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={"code": -1, "message": f"提取帧失败: {str(e)}"}
        )


class ExtractScriptRequest(BaseModel):
    video_url: str
    max_frames: int = VideoScriptExtractConstants.DEFAULT_MAX_FRAMES
    frame_height: int = VideoScriptExtractConstants.DEFAULT_FRAME_HEIGHT
    # 提取模型：空则由后端按 VL 偏好挑选（与 describe-image 同语义）
    model: Optional[str] = None
    model_id: Optional[int] = None
    vendor_id: Optional[int] = None


@app.post('/api/video-workflow/extract-script')
@require_permission("video_workflow:upload")
async def extract_script_create(
    request: Request,
    body: ExtractScriptRequest,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id")
):
    """
    创建"视频提取剧本"异步任务（剧本提取节点）。

    链路：关键帧多批收集 + 音轨提取 → SenseVoice 分段 ASR →
    关键帧图片 + 带时间戳转写稿 → 多模态 VL 模型生成文字剧本。
    立即返回 task_id，前端轮询 GET /api/video-workflow/extract-script/status/{task_id}。
    只接受本站 /upload/ 路径（前端先经 /api/video-workflow/upload 上传拿永久 URL）。

    max_frames（4~200，默认 24）与 frame_height（720/480/360，默认 720）为节点
    参数，用户可按视频内容与目标模型自行调整。
    """
    try:
        auth_user_id = get_auth_user_id(request)
        if auth_user_id is None:
            return JSONResponse(
                status_code=401,
                content={"code": -1, "message": "未获取到登录身份，请重新登录"},
            )
        mismatch = check_claimed_user_id(user_id, auth_user_id)
        if mismatch is not None:
            return mismatch
        user_id_val = auth_user_id
        video_url = (body.video_url or "").strip()
        if not video_url:
            return JSONResponse(status_code=400, content={"code": -1, "message": "缺少视频 url"})

        if body.max_frames < VideoScriptExtractConstants.MIN_FRAMES_LIMIT or \
                body.max_frames > VideoScriptExtractConstants.MAX_FRAMES_LIMIT:
            return JSONResponse(
                status_code=400,
                content={"code": -1, "message": "max_frames 需在 "
                         f"{VideoScriptExtractConstants.MIN_FRAMES_LIMIT}~{VideoScriptExtractConstants.MAX_FRAMES_LIMIT} 之间"}
            )
        if body.frame_height not in VideoScriptExtractConstants.FRAME_HEIGHT_ALLOWED:
            return JSONResponse(
                status_code=400,
                content={"code": -1, "message": "frame_height 仅支持 720 / 480 / 360"}
            )

        if "/upload/" not in video_url:
            return JSONResponse(
                status_code=400,
                content={"code": -1, "message": "不支持外部视频URL，请先上传视频文件"}
            )
        video_path = resolve_upload_url_to_local_path(video_url)
        if not video_path or not os.path.exists(video_path):
            return JSONResponse(
                status_code=400,
                content={"code": -1, "message": "视频文件不存在，请重新上传"}
            )

        token = normalize_authorization_token(auth_token)
        if not token:
            token = normalize_authorization_token(request.query_params.get('auth_token'))

        task_id, err = await create_extract_task(
            video_path=video_path,
            user_id=user_id_val,
            auth_token=token or None,
            max_frames=body.max_frames,
            frame_height=body.frame_height,
            model=body.model,
            model_id=body.model_id,
            vendor_id=body.vendor_id,
        )
        if err or not task_id:
            return JSONResponse(status_code=409, content={"code": -1, "message": err or "任务创建失败"})
        return JSONResponse({"code": 0, "message": "任务已创建", "data": {"task_id": task_id}})
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"创建剧本提取任务失败: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse(status_code=500, content={"code": -1, "message": f"任务创建失败: {str(e)}"})


@app.get('/api/video-workflow/extract-script/status/{task_id}')
@require_permission("video_workflow:upload")
async def extract_script_status(
    request: Request,
    task_id: str,
    user_id: Optional[int] = Header(None, alias="X-User-Id")
):
    """查询剧本提取任务状态（前端轮询，3s 间隔）。任务过期/服务重启后返回 404。"""
    try:
        auth_user_id = get_auth_user_id(request)
        if auth_user_id is None:
            return JSONResponse(
                status_code=401,
                content={"code": -1, "message": "未获取到登录身份，请重新登录"},
            )
        mismatch = check_claimed_user_id(user_id, auth_user_id)
        if mismatch is not None:
            return mismatch
        user_id_val = auth_user_id
        task = await get_extract_task(task_id)
        if task is None or (user_id_val is not None and task.get("user_id") not in (None, user_id_val)):
            return JSONResponse(
                status_code=404,
                content={"code": -1, "message": "任务不存在或已过期，请重新提取"}
            )
        return JSONResponse({
            "code": 0,
            "data": {
                "task_id": task["task_id"],
                "status": task["status"],
                "stage": task["stage"],
                "progress": task.get("progress") or {},
                "error": task.get("error"),
                "result": task.get("result"),
            }
        })
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"查询剧本提取任务失败: {str(e)}")
        return JSONResponse(status_code=500, content={"code": -1, "message": f"查询失败: {str(e)}"})


def _generate_thumbnail(file_path: str, media_type: str, thumb_dir: str, thumb_filename: str) -> Optional[str]:
    """
    生成媒体文件缩略图。
    - 图片: PIL 缩放到最大 200x200，保存为 JPEG
    - 视频: ffmpeg 抽取第一帧，然后 PIL 缩放
    - 音频: 不生成，返回 None
    """
    os.makedirs(thumb_dir, exist_ok=True)
    thumb_path = os.path.join(thumb_dir, thumb_filename)

    if media_type == "audio":
        return None

    if media_type == "image":
        try:
            with Image.open(file_path) as img:
                img.thumbnail((200, 200), Image.LANCZOS)
                if img.mode in ("RGBA", "P"):
                    img = img.convert("RGB")
                img.save(thumb_path, "JPEG", quality=75)
            return thumb_path
        except Exception as e:
            logger.error(f"生成图片缩略图失败: {e}")
            return None

    if media_type == "video":
        try:
            ffmpeg_path = resolve_bin_path(get_config_value("bin", "ffmpeg", default="ffmpeg"), APP_DIR)
            ffmpeg_timeout = get_config_value("bin", "ffmpeg_timeout", default=30)

            # 先抽取第一帧到临时文件
            temp_frame = thumb_path + ".tmp_frame.jpg"
            ffmpeg_cmd = [
                ffmpeg_path, "-i", file_path,
                "-vframes", "1", "-q:v", "2", "-y", temp_frame
            ]
            process = subprocess.run(
                ffmpeg_cmd, capture_output=True, text=True, timeout=ffmpeg_timeout
            )
            if process.returncode != 0 or not os.path.exists(temp_frame):
                logger.error(f"ffmpeg 抽帧失败: {process.stderr}")
                return None

            # 缩放为缩略图
            with Image.open(temp_frame) as img:
                img.thumbnail((200, 200), Image.LANCZOS)
                if img.mode in ("RGBA", "P"):
                    img = img.convert("RGB")
                img.save(thumb_path, "JPEG", quality=75)

            # 清理临时帧
            try:
                os.remove(temp_frame)
            except Exception:
                pass
            return thumb_path
        except Exception as e:
            logger.error(f"生成视频缩略图失败: {e}")
            return None

    return None


@app.post('/api/image-to-video/upload-media')
@require_permission("image_to_video:upload_media")
async def upload_image_to_video_media(
    request: Request,
    file: UploadFile = File(..., description="要上传的媒体文件（图片、视频或音频）"),
    media_type: str = Form(..., description="媒体类型: image, video, audio"),
    user_id: Optional[int] = Header(None, alias="X-User-Id")
):
    """
    图生视频页面上传媒体文件，自动生成缩略图。
    返回文件URL和缩略图URL。

    落盘目录以登录身份（require_permission 注入）为准，X-User-Id 仅用于
    一致性比对；文件类型经扩展名白名单 + 魔数校验 + 分块大小上限。
    """
    try:
        # 登录身份即资源归属（X-User-Id 客户端可伪造，不能作为目录依据）
        auth_user_id = get_auth_user_id(request)
        if auth_user_id is None:
            return JSONResponse(
                status_code=401,
                content={"code": -1, "message": "未获取到登录身份，请重新登录"}
            )
        mismatch = check_claimed_user_id(user_id, auth_user_id)
        if mismatch is not None:
            return mismatch

        # 验证 media_type
        if media_type not in ("image", "video", "audio"):
            return JSONResponse(status_code=400, content={"code": -1, "message": "media_type 必须是 image, video 或 audio"})

        # 验证文件类型
        content_type = file.content_type or ""
        type_prefix_map = {"image": "image/", "video": "video/", "audio": "audio/"}
        if not content_type.startswith(type_prefix_map[media_type]):
            return JSONResponse(status_code=400, content={"code": -1, "message": f"文件类型与 media_type({media_type}) 不匹配"})

        # 获取配置的上传子目录
        upload_subdir = get_dynamic_config_value("upload", "image_to_video", "subdir", default="image_to_video")

        # 保存原始文件
        request_host = _get_request_host(request)
        date_str = datetime.now().strftime("%Y%m%d")
        asset_dir = get_upload_subdir(upload_subdir, str(auth_user_id), date_str)

        original_ext = resolve_media_extension(file.filename or "file")
        # 统一口径：动态配置与安全硬上限取小（音频同样受限），
        # 与 /api/system/server-config 下发给前端的生效值同源
        max_size_bytes = await asyncio.to_thread(
            resolve_upload_limit_bytes_for_ext, original_ext, get_dynamic_config_value
        )

        info = generate_upload_filename(UploadPathConstants.MEDIA_PREFIX, original_ext)
        file_path = os.path.join(asset_dir, info.filename)

        # 安全校验（魔数）+ 分块限流保存（工作线程中执行，避免阻塞事件循环）
        await asyncio.to_thread(
            save_upload_chunked, file, file_path, original_ext, max_size_bytes
        )

        # 图片落盘归一化（统一入口）：tif/tiff 转 PNG、jfif 重命名为 jpg，缩略图与 URL 均基于归一化后文件
        file_path = await asyncio.to_thread(normalize_uploaded_image_file, file_path)

        if media_type in ("video", "audio"):
            max_duration_seconds = get_dynamic_config_value(
                'upload',
                'max_video_duration_seconds',
                default=UPLOAD_MAX_VIDEO_DURATION_SECONDS_DEFAULT,
            )
            try:
                duration_seconds = await asyncio.to_thread(
                    _get_media_duration_seconds, file_path
                )
            except Exception:
                try:
                    os.remove(file_path)
                except OSError as cleanup_error:
                    logger.warning(f"清理时长解析失败的上传文件失败: {cleanup_error}")
                raise
            if duration_seconds > max_duration_seconds:
                try:
                    os.remove(file_path)
                except OSError as cleanup_error:
                    logger.warning(f"清理超时长上传文件失败: {cleanup_error}")
                media_label = "视频" if media_type == "video" else "音频"
                return JSONResponse(
                    status_code=400,
                    content={
                        "code": -1,
                        "message": (
                            f"{media_label}时长 {duration_seconds:.2f}秒，"
                            f"超过限制 {max_duration_seconds}秒"
                        ),
                    },
                )

        saved_name = os.path.basename(file_path)

        # 生成缩略图
        thumb_filename = f"thumb_{info.timestamp}_{info.unique_id}.jpg"
        thumb_path = await asyncio.to_thread(
            _generate_thumbnail, file_path, media_type, asset_dir, thumb_filename
        )

        # 构建返回 URL
        file_url = build_upload_url(upload_subdir, str(auth_user_id), date_str, saved_name, host=request_host)
        thumbnail_url = None
        if thumb_path and os.path.exists(thumb_path):
            thumbnail_url = build_upload_url(upload_subdir, str(auth_user_id), date_str, thumb_filename, host=request_host)

        return JSONResponse({
            "code": 0,
            "message": "上传成功",
            "data": {
                "file_url": file_url,
                "thumbnail_url": thumbnail_url
            }
        })
    except UploadValidationError as e:
        return JSONResponse(status_code=400, content={"code": -1, "message": str(e)})
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to upload image-to-video media: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse(status_code=500, content={"code": -1, "message": f"上传失败: {str(e)}"})


@app.get('/api/ai-tools/{ai_tools_id}/grid-split')
@require_permission("image:grid_split")
async def get_grid_split_image(
    request: Request,
    ai_tools_id: int,
    grid_index: int = Query(..., ge=1, le=9, description="宫格位置，1-4或1-9"),
    user_id: int = Query(...),
    auth_token: Optional[str] = Query(None),
    grid_size: Optional[int] = Query(None, description="宫格大小，4或9。未传时根据type推断")
):
    """
    获取宫格图片的指定位置拆分图
    
    1. 验证ai_tools_id属于该用户
    2. 验证ai_tools.type in [1, 7]（图片编辑类型）
    3. 验证ai_tools.status == 2（已完成）
    4. 根据type判断是4宫格还是9宫格
    5. 调用ImageGridSplitter拆分图片
    6. 返回拆分后的图片URL
    """
    try:
        user_id = _get_user_id_from_header(user_id)
        
        # 1. 获取ai_tools记录
        ai_tool = AIToolsModel.get_by_id(ai_tools_id)
        if not ai_tool:
            return JSONResponse(
                status_code=404,
                content={"code": -1, "message": "AI工具记录不存在"}
            )
        
        # 2. 验证用户权限
        if ai_tool.user_id != user_id:
            return JSONResponse(
                status_code=403,
                content={"code": -1, "message": "无权访问该AI工具记录"}
            )
        
        # 3. 验证类型（图片编辑类型）
        task_config = TaskTypeRegistry.get(ai_tool.type)
        if not task_config or task_config.category != TaskCategory.IMAGE_EDIT:
            return JSONResponse(
                status_code=400,
                content={"code": -1, "message": "该AI工具不是图片编辑类型"}
            )
        
        # 4. 验证状态
        if ai_tool.status == AI_TOOL_STATUS_FAILED:
            return JSONResponse(
                status_code=400,
                content={"code": -1, "message": "AI工具任务已失败"}
            )
        if ai_tool.status != AI_TOOL_STATUS_COMPLETED:
            # 任务尚未完成（pending/running），返回 code:1 让前端稍后重试（不计入失败次数）
            return JSONResponse({
                "code": 1,
                "message": f"AI工具任务进行中(status={ai_tool.status})，请稍后重试"
            })
        
        # 5. 确定宫格大小
        # 优先使用前端传入的grid_size（因为type=7可能是4宫格或9宫格）
        # 未传时降级为按type推断：type=1→4宫格，type=7→9宫格
        if grid_size not in GRID_VALID_SIZES:
            grid_size = GRID_DEFAULT_SIZE_BY_TYPE.get(ai_tool.type, GRID_SIZE_2X2)
        
        if grid_index < 1 or grid_index > grid_size:
            return JSONResponse(
                status_code=400,
                content={"code": -1, "message": f"宫格位置超出范围，有效范围: 1-{grid_size}"}
            )
        
        # 6. 获取原图路径
        if not ai_tool.result_url:
            return JSONResponse(
                status_code=400,
                content={"code": -1, "message": "AI工具未生成结果图片"}
            )
        
        # 准备目录
        cache_dir = get_upload_subdir("workflow", str(user_id), "grid_cache", str(ai_tools_id))
        output_dir = get_upload_subdir("workflow", str(user_id), "grid_split", str(ai_tools_id))
        os.makedirs(cache_dir, exist_ok=True)
        os.makedirs(output_dir, exist_ok=True)
        
        split_image_name = f"{grid_index}.png"
        split_image_path = os.path.join(output_dir, split_image_name)
        split_image_url = f"/upload/workflow/{user_id}/grid_split/{ai_tools_id}/{split_image_name}"
        
        # 6. 检查拆分缓存 — 如果已拆分过，直接返回
        if os.path.exists(split_image_path):
            return JSONResponse({
                "code": 0,
                "message": "获取成功",
                "data": {
                    "image_url": split_image_url,
                    "grid_index": grid_index,
                    "grid_size": grid_size
                }
            })
        
        # 7. 尝试获取文件锁（跨 worker 进程安全）
        lock_path = os.path.join(cache_dir, ".lock")
        acquired = file_lock.try_acquire(lock_path, timeout_seconds=GRID_LOCK_TIMEOUT_SECONDS)
        
        if not acquired:
            # 其他 worker 正在处理，返回处理中
            logger.info(f"Grid split lock held by another worker: {ai_tools_id}")
            return JSONResponse({
                "code": 1,
                "message": "拆分处理中，请稍后重试"
            })
        
        try:
            # 8. 二次检查缓存（获锁后可能已被其他进程完成）
            if os.path.exists(split_image_path):
                return JSONResponse({
                    "code": 0,
                    "message": "获取成功",
                    "data": {
                        "image_url": split_image_url,
                        "grid_index": grid_index,
                        "grid_size": grid_size
                    }
                })
            
            result_url = ai_tool.result_url
            grid_image_path = None
            
            # 9. 下载或定位原图
            if result_url.startswith('http://') or result_url.startswith('https://'):
                cached_image_path = os.path.join(cache_dir, "original.png")
                
                if not os.path.exists(cached_image_path):
                    logger.info(f"Downloading grid image from: {result_url}")
                    try:
                        import httpx
                        async with httpx.AsyncClient(timeout=GRID_IMAGE_DOWNLOAD_TIMEOUT) as client:
                            response = await client.get(result_url)
                            if response.status_code == 200:
                                # 写文件 + PIL 验证全部在线程池中执行，不阻塞事件循环
                                await asyncio.to_thread(
                                    _write_and_validate_image,
                                    response.content,
                                    cached_image_path
                                )
                                logger.info(f"Grid image downloaded to: {cached_image_path}")
                            else:
                                logger.error(f"Failed to download grid image, status: {response.status_code}")
                                return JSONResponse(
                                    status_code=500,
                                    content={"code": -1, "message": f"下载原图失败，状态码: {response.status_code}"}
                                )
                    except Exception as e:
                        logger.error(f"Failed to download grid image: {str(e)}")
                        return JSONResponse(
                            status_code=500,
                            content={"code": -1, "message": f"下载原图失败: {str(e)}"}
                        )
                
                grid_image_path = cached_image_path
            else:
                result_path = result_url.lstrip('/')
                grid_image_path = os.path.join(os.getcwd(), result_path)
            
            if not os.path.exists(grid_image_path):
                logger.error(f"Grid image not found: {grid_image_path}")
                return JSONResponse(
                    status_code=404,
                    content={"code": -1, "message": "原图文件不存在"}
                )
            
            # 10. 拆分全部格子（一次性拆分所有，后续请求直接命中缓存）
            logger.info(f"Splitting grid image {ai_tools_id} (grid_size={grid_size})")
            splitter = ImageGridSplitter()
            
            try:
                # 通用 N×N 切分（grid_size ∈ VALID_SIZES 已在前面校验）
                output_paths = await asyncio.to_thread(
                    splitter.split_grid,
                    grid_image_path=grid_image_path,
                    output_dir=output_dir,
                    grid_size=grid_size,
                    output_names=[str(i) for i in range(1, grid_size + 1)],
                    output_format="png"
                )
                logger.info(f"Grid split completed: {len(output_paths)} images (grid_size={grid_size})")
            except Exception as e:
                logger.error(f"Failed to split grid image: {str(e)}")
                logger.error(traceback.format_exc())
                return JSONResponse(
                    status_code=500,
                    content={"code": -1, "message": f"图片拆分失败: {str(e)}"}
                )
            
            # 11. 返回拆分后的图片URL
            return JSONResponse({
                "code": 0,
                "message": "获取成功",
                "data": {
                    "image_url": split_image_url,
                    "grid_index": grid_index,
                    "grid_size": grid_size
                }
            })
        finally:
            # 12. 释放锁
            file_lock.release(lock_path)
        
    except Exception as e:
        logger.error(f"Failed to get grid split image: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={"code": -1, "message": f"获取拆分图片失败: {str(e)}"}
        )


class MergeGridRequest(BaseModel):
    image_urls: List[str]
    black_indices: List[int] = []
    grid_size: int


@app.post('/api/images/merge-grid')
@require_permission("image:merge_grid")
async def merge_grid_images(
    http_request: Request,
    request: MergeGridRequest,
    x_user_id: Optional[int] = Header(None, alias="X-User-Id"),
    authorization: Optional[str] = Header(None)
):
    """
    将多张图片合并为 n×n 宫格图片。

    - grid_size 必须是 4、9、16、25 中的一个
    - image_urls 长度必须等于 grid_size
    - black_indices 中的位置将保持全黑
    - 所有非黑色位置的图片尺寸必须相同
    """
    try:

        merger = ImageGridMerger(upload_dir=get_upload_dir(), server_host=SERVER_HOST)
        result = await merger.merge_images(
            image_urls=request.image_urls,
            grid_size=request.grid_size,
            black_indices=request.black_indices,
        )

        return JSONResponse({
            "code": 0,
            "message": "success",
            "data": result
        })

    except ValueError as e:
        logger.warning(f"merge-grid 参数错误: {e}")
        return JSONResponse(
            status_code=400,
            content={"code": -1, "message": str(e)}
        )
    except Exception as e:
        logger.error(f"merge-grid 失败: {e}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={"code": -1, "message": f"合并图片失败: {str(e)}"}
        )


def _match_location_to_db(location_id: str, locations: list, user_id: int) -> tuple[Optional[int], Optional[str], Optional[str]]:
    """
    匹配场景到数据库
    
    Args:
        location_id: 场景ID (如 "loc_001")
        locations: 大模型返回的locations数组
        user_id: 当前用户ID
    
    Returns:
        (db_location_id, db_location_pic, location_name) 元组，未匹配则返回 (None, None, None)
    """
    # 构建location字典以便快速查找
    location_map = {loc['id']: loc for loc in locations}
    
    # 查找当前location
    current_loc = location_map.get(location_id)
    if not current_loc:
        return (None, None, None)
    
    # 递归向上查找匹配的location_db_id
    def find_matching_db_location(loc):
        if not loc:
            return (None, None, None)
        
        # 检查当前location的location_db_id
        db_id = loc.get('location_db_id')
        if db_id is not None:
            # 验证该location是否属于当前用户
            try:
                db_location = LocationModel.get_by_id(db_id)
                if db_location and db_location.user_id == user_id:
                    # 匹配成功
                    return (db_id, db_location.reference_image, db_location.name)
            except Exception as e:
                logger.warning(f"Failed to get location {db_id}: {e}")
        
        # 如果当前location未匹配，且不是根节点，则查找父节点
        level = loc.get('level', 0)
        if level != 0:
            parent_id = loc.get('parent_id')
            if parent_id:
                parent_loc = location_map.get(parent_id)
                return find_matching_db_location(parent_loc)
        
        # 已到根节点仍未匹配
        return (None, None, None)
    
    return find_matching_db_location(current_loc)


def _match_character_to_db(character_id: str, characters: list) -> tuple[Optional[int], Optional[str], Optional[str]]:
    """
    匹配角色到数据库

    Args:
        character_id: 角色ID (如 "char_001")
        characters: 大模型返回的characters数组

    Returns:
        (db_character_id, reference_image, character_name) 元组，未匹配则返回 (None, None, None)
    """
    # 构建character字典以便快速查找
    char_map = {c['id']: c for c in characters}

    # 查找当前character
    current_char = char_map.get(character_id)
    if not current_char:
        return (None, None, None)

    # 检查character_db_id
    db_id = current_char.get('character_db_id')
    if db_id is not None:
        # 验证该角色是否存在于数据库中
        try:
            from model.character import CharacterModel
            db_character = CharacterModel.get_by_id(db_id)
            if db_character:
                return (db_id, db_character.reference_image, db_character.name)
        except Exception as e:
            logger.warning(f"Failed to get character {db_id}: {e}")

    return (None, None, None)


def _resolve_parse_script_model(model, vendor_id, model_id) -> tuple[str, int, int]:
    """将拆分模型解析成同一组模型名、供应商 ID 和计费模型 ID。"""
    if isinstance(model, dict):
        model = model.get("model") or model.get("name")
    if model is not None and not isinstance(model, str):
        raise ValueError("所选模型名称无效")

    name = (model or "").strip()
    explicit_vendor_id = None
    if vendor_id not in (None, ""):
        if not re.fullmatch(r"[1-9][0-9]*", str(vendor_id)):
            raise ValueError("所选模型供应商 ID 无效")
        explicit_vendor_id = int(vendor_id)

    if model_id not in (None, ""):
        if re.fullmatch(r"[1-9][0-9]*", str(model_id)):
            registered_id = int(model_id)
        elif isinstance(model_id, str) and ":" in model_id:
            composite_vendor_id, registered_id = resolve_composite_model_ref(model_id)
            if explicit_vendor_id and explicit_vendor_id != composite_vendor_id:
                raise ValueError("所选模型与供应商不匹配")
            explicit_vendor_id = composite_vendor_id
        else:
            registered_id = None
        row = ModelModel.get_by_id(registered_id) if registered_id else None
        if row and name and name != row.model_name:
            raise ValueError("所选模型名称与模型 ID 不匹配")
    else:
        row = ModelModel.get_by_name(name or StoryboardAgentCommandConstants.DEFAULT_SCRIPT_SPLIT_MODEL)

    if not row or not row.enabled:
        raise ValueError("所选模型不存在、已停用或缺少计费配置")
    resolved_vendor_id = explicit_vendor_id or VendorModelModel.get_vendor_id_by_model_id(row.id)
    if not resolved_vendor_id or not VendorModelModel.get_by_vendor_model_for_billing(
        resolved_vendor_id, row.id, 0,
    ):
        raise ValueError("所选模型缺少计费配置")
    return row.model_name, resolved_vendor_id, row.id


@app.post('/api/parse-script')
async def parse_script(
    request: Request,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id")
):
    """
    解析剧本为分镜组
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        auth_token = normalize_authorization_token(auth_token)
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="请求体必须为 JSON 对象")
        script_content = body.get('script_content', '')
        max_group_duration = body.get('max_group_duration', 15)
        world_id = body.get('world_id')
        force_medium_shot = body.get('force_medium_shot', False)
        no_bg_music = body.get('no_bg_music', False)
        split_multi_dialogue = body.get('split_multi_dialogue', False)
        language = body.get('language', '')  # 兼容旧版单一语言参数
        dialogue_language = body.get('dialogue_language', '') or language
        prompt_language = body.get('prompt_language', '') or language
        enable_thinking = _json_bool(body.get('enable_thinking'), False)
        thinking_effort = body.get('thinking_effort', 'medium')
        # 与故事板 generate-from-script 对齐：分镜拆分模式 + 拆分质检
        sequence_mode = str(body.get('sequence_mode') or 'balanced').strip().lower()
        if sequence_mode not in {'speed', 'balanced', 'quality'}:
            return JSONResponse(
                status_code=400,
                content={"code": -1, "message": f"不支持的分镜拆分模式: {sequence_mode}", "data": None},
            )
        if sequence_mode == 'quality' and Edition.is_community():
            return JSONResponse(
                status_code=403,
                content={"code": -1, "message": "效果模式仅商业版支持", "data": None},
            )
        enable_qc = _json_bool(body.get('enable_script_split_qc'), False)
        try:
            qc_max_rounds = int(
                body.get('script_split_qc_max_rounds') or ScriptSplitQcConstants.DEFAULT_MAX_ROUNDS
            )
        except (TypeError, ValueError):
            qc_max_rounds = ScriptSplitQcConstants.DEFAULT_MAX_ROUNDS
        qc_max_rounds = max(
            ScriptSplitQcConstants.MIN_MAX_ROUNDS,
            min(ScriptSplitQcConstants.MAX_MAX_ROUNDS, qc_max_rounds),
        )
        if not enable_qc:
            qc_max_rounds = 1

        if not script_content:
            return JSONResponse(
                status_code=400,
                content={"code": -1, "message": "剧本内容不能为空"}
            )

        try:
            model, real_vendor_id, numeric_model_id = await asyncio.to_thread(
                _resolve_parse_script_model, body.get("model"), body.get("vendor_id"), body.get("model_id")
            )
        except ValueError as exc:
            return JSONResponse(
                status_code=400,
                content={"code": -1, "message": str(exc), "data": None},
            )

        # 检查算力是否充足
        if auth_token:
            headers = {'Authorization': f'Bearer {auth_token}'}
            success, message, response_data = await async_make_perseids_request(
                endpoint='user/check_computing_power',
                method='GET',
                headers=headers
            )
            if not success:
                return JSONResponse(
                    status_code=400,
                    content={
                        'code': -1,
                        'message': f'算力检查失败: {message}',
                        'data': None
                    }
                )
                    
            # Check if computing power is sufficient
            user_computing_power = response_data.get('computing_power', 0)
            if user_computing_power < 1:
                return JSONResponse(
                    status_code=400,
                    content={
                        'code': -1,
                        'message': '算力不足，请充值',
                        'data': None
                    }
                )
        
        # 改为异步任务：创建持久化拆分任务后立即返回 202，前端轮询状态。
        # 见 docs/script/script_parser_incremental_split_design.md §10 §13.1。
        # db_location/db_character 后处理在 worker 的 merge 阶段完成
        #（_enrich_shot_location_fields 回填 shot 级场景字段，见设计文档 §9）。
        request_config = {
            "max_group_duration": max_group_duration,
            # 总分镜时长控制：倍率×剧本基准时长=分镜总时长目标；0=不限制
            #（见 docs/script/script_split_total_duration_control.md）
            "total_duration_multiplier": body.get('total_duration_multiplier', 0),
            "world_id": world_id,
            "model": model,
            "temperature": 0.5,
            "force_medium_shot": force_medium_shot,
            "no_bg_music": no_bg_music,
            "split_multi_dialogue": split_multi_dialogue,
            "language": language,
            "dialogue_language": dialogue_language,
            "prompt_language": prompt_language,
            "vendor_id": real_vendor_id,
            "model_id": numeric_model_id,
            "enable_thinking": enable_thinking,
            "thinking_effort": thinking_effort,
            "sequence_mode": sequence_mode,
            "enable_qc": enable_qc,
            "qc_max_rounds": qc_max_rounds,
            # 角色形象变化：拆分时输出形象变化标记（video_workflow 来源不做
            # 发布期变体生成，标记保留在结果中供前端节点消费）
            "enable_character_variant": _json_bool(
                body.get('enable_character_variant'),
                ScriptSplitConstants.ENABLE_CHARACTER_VARIANT_DEFAULT,
            ),
            # 「生成 3D 导演台」：效果模式下为每镜生成 three_scene_code（画布导演台
            # 节点的数据源）。2026-12-19 修复：这份手写字段清单此前漏了它——前端
            # 勾选后被静默丢弃，按服务端默认关闭处理，画布拆分从不产出 3D 空间
            # （分镜帧既没有「创建导演台」按钮，也不会自动跟随创建）。
            "enable_director_stage": _json_bool(
                body.get('enable_director_stage'),
                ScriptSplitConstants.ENABLE_DIRECTOR_STAGE_DEFAULT,
            ),
        }
        # 画布画幅：3D 空间代码的景别取景守卫与竖屏同框提示按它换算（故事板链路
        # generate-from-script 同样注入，缺省时引擎按竖屏保守口径）。前端仅在开启
        # 3D 导演台时携带；缺省不写该键，未开 3D 的请求幂等键保持不变。
        workflow_ratio = str(body.get('workflow_ratio') or '').strip()
        if workflow_ratio:
            request_config["workflow_ratio"] = workflow_ratio
        task_id, is_new = await create_split_task(
            user_id=user_id,
            source_type=ScriptSplitConstants.SOURCE_TYPE_VIDEO_WORKFLOW,
            source_id=None,
            source_node_key=None,
            script_content=script_content,
            request_config=request_config,
            auth_token=auth_token,
        )
        return JSONResponse(
            status_code=202,
            content={
                "code": 0,
                "message": "剧本拆分任务已创建" if is_new else "已有进行中的拆分任务",
                "data": {
                    "task_id": task_id,
                    "status": "queued",
                    "status_url": f"/api/script-split/tasks/{task_id}",
                },
            },
        )

    except ScriptSplitPreconditionError as e:
        return JSONResponse(
            status_code=400,
            content={"code": -1, "message": e.message, "error_code": e.code}
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to parse script: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={"code": -1, "message": f"剧本解析失败: {str(e)}"}
        )


class ReduceViolationRequest(BaseModel):
    prompt: str
    # 可选：上游/任务失败原因摘要，帮助模型针对性弱化敏感表述（方案 D）
    failure_reason: Optional[str] = None
    source: Optional[str] = None  # prompt | reference_image | output | copyright | general
    # 可选：跟随剧本拆分模型改写（前端从分镜节点向上追溯到剧本节点传入）
    model: Optional[str] = None        # 模型名，如 gemini-3-flash-preview
    vendor_id: Optional[int] = None    # 供应商 ID（工厂优先按它路由）
    model_id: Optional[int] = None     # 模型 ID（计费用）


async def _rewrite_with_llm(messages, request, auth_token):
    """内容安全提示词改写：优先用前端传入的拆分模型，缺失或供应商未配置则用默认模型兜底。

    通过统一 LLM 工厂调用，自动路由到对应供应商并从数据库热配置 + YAML 兜底读取凭据，
    避免遗留的 llm/qwen.py 静态配置（启动时读取、不查数据库）导致的凭据缺失问题。
    """
    import asyncio
    from config.constant import LLMModel
    from llm.llm_client_factory import get_llm_client, is_llm_client_configured

    model = request.model or LLMModel.REDUCE_VIOLATION_DEFAULT
    # get_llm_client 内含同步查库（vendor_id 路由 / 动态配置），放线程池避免阻塞事件循环
    client = await asyncio.to_thread(get_llm_client, model, request.vendor_id)

    # 用于计费的 vendor_id / model_id 必须服务端从实际调用的模型解析；
    # 直接信任请求体回传值，调用方不传或传无计费配置的组合会让 token_log
    # 缺失/计价为 0，LLM 调用永不扣费。
    from model.model import ModelModel
    from model.vendor_model import VendorModelModel
    bill_vendor_id = request.vendor_id
    bill_model_id = request.model_id
    actual_model_row = await asyncio.to_thread(ModelModel.get_by_name, str(model).strip())
    if actual_model_row:
        bill_model_id = actual_model_row.id
        bill_vendor_id = await asyncio.to_thread(
            VendorModelModel.get_vendor_id_by_model_id, actual_model_row.id
        ) or bill_vendor_id

    # 所选拆分模型的供应商未配置 api_key 时，切兜底模型重试一次
    if not is_llm_client_configured(client):
        model = LLMModel.REDUCE_VIOLATION_DEFAULT
        client = await asyncio.to_thread(get_llm_client, model)
        # 已切到默认模型：计费 ID 不再跟随原拆分模型，避免计费/用量记错账
        bill_vendor_id = None
        bill_model_id = None
        # 兜底模型同样可能未配置（社区版/新装环境），二次校验后给出明确错误而非底层 500
        if not is_llm_client_configured(client):
            raise Exception(
                "内容安全改写所需的模型均未配置（所选模型与默认兜底模型 REDUCE_VIOLATION_DEFAULT 均缺少 api_key），"
                "请在管理后台配置对应供应商的 API Key。"
            )

    # call_api 是同步方法，用 asyncio.to_thread 包成异步，避免阻塞事件循环
    response = await asyncio.to_thread(
        client.call_api,
        model=model,
        messages=messages,
        temperature=0.7,
        max_tokens=2000,
        auth_token=auth_token,
        vendor_id=bill_vendor_id,
        model_id=bill_model_id,
    )
    content = response.choices[0].message.content if response.choices else ''
    return (content or '').strip()


@app.post('/api/reduce-violation')
@require_permission("script:reduce_violation")
async def reduce_violation(
    request: Request,
    payload: ReduceViolationRequest,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id")
):
    """
    降低提示词违规风险（用户主动调用，非任务失败自动路径）。

    兼容仅传 prompt；可选 failure_reason / source 用于结合内容审核失败上下文改写。
    model / vendor_id / model_id 可选，用于跟随剧本拆分模型改写。
    设计见 docs/image/content_moderation_error_design.md 方案 D。

    鉴权：本接口产生真实 LLM 成本，匿名调用等于免费消耗运营方供应商
    API Key（此前无任何鉴权与计量），必须登录后调用。
    """
    try:
        prompt_text = (payload.prompt or "").strip()
        if not prompt_text:
            return JSONResponse(
                status_code=400,
                content={"code": -1, "message": "提示词不能为空"}
            )

        context_parts = []
        if payload.failure_reason:
            context_parts.append(f"上游/任务失败原因：{payload.failure_reason.strip()}")
        if payload.source:
            context_parts.append(f"判定来源：{payload.source.strip()}")
        context_block = ("\n".join(context_parts) + "\n\n") if context_parts else ""

        user_prompt = f"""你是内容安全提示词改写助手。下列提示词在调用生图/生视频模型时可能触发内容审核
（safety / content policy / moderation / 敏感内容等，不限单一供应商）。

请改写提示词：弱化或替换可能引发暴力、色情、仇恨、违法、版权商标争议等风险的表述，
保留创作意图、场景与镜头信息，语言自然可用。

{context_block}原提示词：
{prompt_text}

请直接输出修改后的提示词，不要添加任何解释、标题或引号包裹。"""

        messages = [
            {"role": "user", "content": user_prompt}
        ]

        rewritten_prompt = await _rewrite_with_llm(messages, payload, auth_token)

        return JSONResponse({
            "code": 0,
            "message": "改写成功",
            "data": {"prompt": rewritten_prompt.strip()}
        })

    except Exception as e:
        logger.error(f"Failed to reduce violation: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={"code": -1, "message": f"改写失败: {str(e)}"}
        )


@app.post('/api/video-workflow/create')
@require_permission("video_workflow:create")
async def create_video_workflow(
    request: Request,
    workflow_request: VideoWorkflowCreateRequest,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id")
):
    """
    创建视频工作流
    """
    try:
        user_id = _get_user_id_from_header(user_id)
        
        workflow_id = VideoWorkflowModel.create(
            name=workflow_request.name,
            user_id=user_id,
            description=workflow_request.description,
            cover_image=workflow_request.cover_image,
            status=workflow_request.status,
            workflow_data=workflow_request.workflow_data,
            style=workflow_request.style,
            style_reference_image=workflow_request.style_reference_image,
            default_world_id=workflow_request.default_world_id,
            workflow_ratio=workflow_request.workflow_ratio
        )
        
        return JSONResponse({
            "code": 0,
            "message": "创建成功",
            "data": {"id": workflow_id}
        })
    except Exception as e:
        logger.error(f"Failed to create video workflow: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={"code": -1, "message": f"创建画布失败: {str(e)}"}
        )


_CLIENT_WRITE_ID_RE = re.compile(r'^[0-9A-Za-z-]{8,64}$')


def _normalize_client_write_id(raw):
    """本页 PUT 的 X-Write-Id。合法才落库；缺省或非法视为未带，成功写入时把列清掉。"""
    if raw is None:
        return None
    text_id = str(raw).strip()
    if _CLIENT_WRITE_ID_RE.match(text_id):
        return text_id
    return None


def _cas_conflict_payload(current_hash, last_write_id):
    return {
        "code": 409,
        "message": "画布内容已被其他会话修改，本次保存被拒绝",
        "data": {
            "content_hash": current_hash,
            "last_write_id": last_write_id,
        },
    }


@app.put('/api/video-workflow/{workflow_id}')
@require_permission("video_workflow:update")
async def update_video_workflow(
    request: Request,
    workflow_id: int,
    update_request: VideoWorkflowUpdateRequest,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id")
):
    """
    更新视频工作流
    """
    try:
        user_id = _get_user_id_from_header(user_id)
        # 检查工作流是否存在
        workflow = VideoWorkflowModel.get_by_id(workflow_id)
        if not workflow:
            return JSONResponse(
                status_code=404,
                content={"code": -1, "message": "画布不存在"}
            )

        # 独立空间模式才检查权限，共享空间所有人可修改
        if Edition.is_space_isolated() and getattr(workflow, 'user_id', None) != user_id:
            return JSONResponse(
                status_code=403,
                content={"code": -1, "message": "无权限修改该画布"}
            )
        
        # 构建更新字段
        update_fields = {}
        if update_request.name is not None:
            update_fields['name'] = update_request.name
        if update_request.description is not None:
            update_fields['description'] = update_request.description
        if update_request.cover_image is not None:
            update_fields['cover_image'] = update_request.cover_image
        if update_request.status is not None:
            update_fields['status'] = update_request.status
        if update_request.workflow_data is not None:
            update_fields['workflow_data'] = update_request.workflow_data
        if update_request.style is not None:
            update_fields['style'] = update_request.style
        if update_request.style_reference_image is not None:
            update_fields['style_reference_image'] = update_request.style_reference_image
        if update_request.default_world_id is not None:
            update_fields['default_world_id'] = update_request.default_world_id
        if update_request.workflow_ratio is not None:
            update_fields['workflow_ratio'] = update_request.workflow_ratio
        
        # 安全防线：防止空节点覆盖有效数据
        if 'workflow_data' in update_fields:
            new_wd = update_fields['workflow_data']
            new_nodes = new_wd.get('nodes', []) if isinstance(new_wd, dict) else None
            if new_nodes is not None and len(new_nodes) == 0:
                existing_wd = workflow.workflow_data
                if isinstance(existing_wd, str):
                    try:
                        existing_wd = json.loads(existing_wd)
                    except Exception:
                        existing_wd = None
                if existing_wd and isinstance(existing_wd, dict):
                    existing_nodes = existing_wd.get('nodes', [])
                    if existing_nodes and len(existing_nodes) > 0:
                        logger.warning(
                            f"[安全防线] 拒绝空节点覆盖工作流 {workflow_id}，"
                            f"现有节点数: {len(existing_nodes)}"
                        )
                        del update_fields['workflow_data']

        # 写 id 不参与内容哈希。每次真正落库都带上：合法头记下本页 id，
        # 缺省或非法则写成 NULL，避免旧 id 把后来的别人写入认成自己。
        client_write_id = _normalize_client_write_id(request.headers.get('x-write-id'))
        if update_fields:
            update_fields['last_write_id'] = client_write_id

        if update_fields:
            # CAS（乐观并发控制）：客户端在 X-Base-Hash 头携带本次编辑所基于的
            # 服务端内容哈希。不一致说明内容已被其他会话/迟到请求改写，
            # 拒绝写入（避免静默覆盖丢失），并返回当前哈希供前端收敛。
            # 头部缺省 = 不做 CAS（兼容旧前端、恢复重放等强制写路径）。
            #
            # 原子性：读哈希（线程池，含 await 点）与 UPDATE 之间仍可能并发写入，
            # 因此 UPDATE 追加 content_version 条件（WHERE content_version = 读到的
            # 版本号，迁移 no_130）：版本不匹配 affected=0，同样按 409 拒绝——
            # check-then-act 收敛为单条原子 CAS，多 worker 部署不再互相覆盖。
            base_hash = request.headers.get('x-base-hash')
            expected_version = None
            if base_hash:
                # 在同一工作线程内重读 + 哈希：既把 9~18MB 大 JSON 的解析/序列化
                # 移出事件循环（红线），也让校验基于当下最新行而非请求开始时
                # 加载的旧快照。顺带算「叠上本次字段后的哈希」：基线过期但
                # 内容没变（本页旁路自写 / 只改 viewport / 同内容重放）不当 409。
                def _cas_current_hash():
                    fresh = VideoWorkflowModel.get_by_id(workflow_id)
                    if not fresh:
                        return None, None, None, None
                    current, incoming = content_hashes_for_cas(fresh, update_fields)
                    return (
                        current,
                        getattr(fresh, 'content_version', 0),
                        incoming,
                        getattr(fresh, 'last_write_id', None),
                    )
                current_hash, expected_version, incoming_hash, winner_write_id = await asyncio.to_thread(
                    _cas_current_hash
                )
                if current_hash is not None and current_hash != base_hash:
                    if incoming_hash == current_hash:
                        logger.info(
                            f"[CAS] 工作流 {workflow_id} 基线过期但内容未变，"
                            f"视为成功 base={base_hash[:12]}... current={current_hash[:12]}..."
                        )
                        return JSONResponse({
                            "code": 0,
                            "message": "更新成功",
                            "data": {
                                "content_hash": current_hash,
                                "last_write_id": winner_write_id,
                            }
                        })
                    logger.warning(
                        f"[CAS] 拒绝更新工作流 {workflow_id}："
                        f"base_hash={base_hash[:12]}... != current={current_hash[:12]}..."
                    )
                    return JSONResponse(
                        status_code=409,
                        content=_cas_conflict_payload(current_hash, winner_write_id),
                    )
            affected = await asyncio.to_thread(
                VideoWorkflowModel.update,
                workflow_id,
                expected_content_version=expected_version,
                **update_fields
            )
            if expected_version is not None and affected == 0:
                # 哈希比对通过但版本竞争失败：读哈希与 UPDATE 之间有并发写入抢先。
                # 若抢先写入后库存内容已与本次 PUT 合成结果相同，同样视为成功。
                def _conflict_hash():
                    fresh = VideoWorkflowModel.get_by_id(workflow_id)
                    if not fresh:
                        return None, None, None
                    current, incoming = content_hashes_for_cas(fresh, update_fields)
                    return current, incoming, getattr(fresh, 'last_write_id', None)
                current_hash, incoming_hash, winner_write_id = await asyncio.to_thread(_conflict_hash)
                if current_hash is not None and incoming_hash == current_hash:
                    logger.info(
                        f"[CAS] 工作流 {workflow_id} 版本竞争但内容未变，视为成功"
                        f"（expected_version={expected_version}）"
                    )
                    return JSONResponse({
                        "code": 0,
                        "message": "更新成功",
                        "data": {
                            "content_hash": current_hash,
                            "last_write_id": winner_write_id,
                        }
                    })
                logger.warning(
                    f"[CAS] 工作流 {workflow_id} 版本竞争失败"
                    f"（expected_version={expected_version}），拒绝写入"
                )
                return JSONResponse(
                    status_code=409,
                    content=_cas_conflict_payload(current_hash, winner_write_id),
                )

        # 返回写入后的最新内容哈希（未写字段时哈希即当前值），
        # 前端据此滚动上传去重门基线与下一次 CAS 的 base_hash。
        # 回读 + 哈希整体放入工作线程：大 JSON 序列化不占事件循环
        def _post_update_hash():
            latest = VideoWorkflowModel.get_by_id(workflow_id)
            if not latest:
                return None, None
            return compute_content_hash(latest), getattr(latest, 'last_write_id', None)
        stored_hash, stored_write_id = await asyncio.to_thread(_post_update_hash)
        return JSONResponse({
            "code": 0,
            "message": "更新成功",
            "data": {
                "content_hash": stored_hash,
                "last_write_id": stored_write_id,
            }
        })
    except Exception as e:
        logger.error(f"Failed to update video workflow {workflow_id}: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={"code": -1, "message": f"更新画布失败: {str(e)}"}
        )


@app.delete('/api/video-workflow/{workflow_id}')
@require_permission("video_workflow:delete")
async def delete_video_workflow(
    request: Request,
    workflow_id: int,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: Optional[int] = Header(None, alias="X-User-Id")
):
    """
    删除视频工作流
    """
    try:
        user_id = _get_user_id_from_header(user_id)
        # 检查工作流是否存在
        workflow = VideoWorkflowModel.get_by_id(workflow_id)
        if not workflow:
            return JSONResponse(
                status_code=404,
                content={"code": -1, "message": "画布不存在"}
            )

        if getattr(workflow, 'user_id', None) != user_id:
            return JSONResponse(
                status_code=403,
                content={"code": -1, "message": "无权限删除该画布"}
            )
        
        VideoWorkflowModel.delete(workflow_id)
        
        return JSONResponse({
            "code": 0,
            "message": "删除成功"
        })
    except Exception as e:
        logger.error(f"Failed to delete video workflow {workflow_id}: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={"code": -1, "message": f"删除画布失败: {str(e)}"}
        )


@app.post('/api/video-workflow/smart-insert-shot')
@require_permission("video_workflow:update")
async def smart_insert_shot(
    request: Request,
    user_id: Optional[int] = Header(None, alias="X-User-Id"),
):
    """
    智能插入分镜：根据前后分镜内容，调用 LLM 自动生成新分镜的各个属性
    供工作流 (video-workflow) 使用
    """
    try:
        user_id = _get_user_id_from_header(user_id)
        data = await request.json()

        prev_shot = data.get('prev_shot')
        next_shot = data.get('next_shot')
        script_data = data.get('script_data', {})
        script_content = data.get('script_content', '')  # 原始剧本内容
        # 优先从请求体获取 world_id，其次从 script_data 获取
        world_id = data.get('world_id') or script_data.get('world_id', '')

        # 调用公共服务
        from services.smart_insert_service import smart_insert_shot as _smart_insert_shot
        shot_data = await _smart_insert_shot(
            user_id=user_id,
            world_id=world_id,
            prev_shot=prev_shot,
            next_shot=next_shot,
            script_data=script_data,
            script_content=script_content
        )

        return JSONResponse({'success': True, 'shot': shot_data})

    except asyncio.TimeoutError:
        return JSONResponse(
            status_code=504,
            content={'success': False, 'error': '智能插入超时，请稍后重试'}
        )
    except Exception as e:
        logger.error(f"智能插入分镜失败: {str(e)}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={'success': False, 'error': f'智能插入失败: {str(e)}'}
        )


# Serve upload directory for static file access
upload_dir = os.path.join(APP_DIR, UploadPathConstants.UPLOAD_ROOT)
if not os.path.exists(upload_dir):
    os.makedirs(upload_dir, exist_ok=True)
app.mount("/upload", StaticFiles(directory=upload_dir), name="uploads")

# Serve files directory for static assets (logo, etc.)
files_dir = os.path.join(APP_DIR, "files")
if not os.path.exists(files_dir):
    os.makedirs(files_dir, exist_ok=True)


class GuardedFilesStatic(StaticFiles):
    """files/ 不只是静态资源树：还承载运行期用户数据。

    files/script_writer/<user_id>/<world_id>/** 是各用户的剧本创作数据（世界设定、
    分集剧本、角色卡、agent 会话历史），files/tmp/** 是运行期临时产物（TTS 参考
    音频、图片缓存、剪映导出）。二者一律不得匿名可读：前端仅引用 /files 根下的
    品牌资源（logo.svg、二维码、条款 txt、fonts/、audio/），不引用这两个子树。
    （安全审计 BUG-R2-S1-A2-H2，拦截清单见 FilePathConstants.FILES_STATIC_BLOCKED_FIRST_SEGMENTS）
    """

    async def get_response(self, path: str, scope):
        from starlette.exceptions import HTTPException
        # 规整后按首段目录拦截（normpath 兼容 ./、../ 与 Windows 分隔符）
        rel = os.path.normpath(path).replace("\\", "/").lstrip("/")
        first = rel.split("/", 1)[0]
        if first in FilePathConstants.FILES_STATIC_BLOCKED_FIRST_SEGMENTS:
            raise HTTPException(status_code=404)
        return await super().get_response(path, scope)


app.mount("/files", GuardedFilesStatic(directory=files_dir), name="files")

# Serve frontend static files
static_dir = os.path.join(APP_DIR, "web")
if not os.path.exists(static_dir):
    os.makedirs(static_dir, exist_ok=True)

@app.get('/api/edition')
async def get_edition():
    """
    获取版本信息
    """
    try:
        space_isolated = await asyncio.to_thread(Edition.is_space_isolated)
        # 3D 空间商业能力位：与商业 Provider 可用性同源（旧商业包缺新
        # Provider、注册失败或授权失效时为 false，前端据此锁定商业操作）。
        from services.storyboard_spatial.provider import is_available as spatial_available

        storyboard_spatial_generation = await asyncio.to_thread(spatial_available)
        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': 'success',
                'data': {
                    'mode': Edition.get_mode(),
                    'mode_label': Edition.get_label(),
                    # 共享空间模式：社区版恒为 true；商业版由 edition.shared_space 动态配置决定
                    'shared_space': not space_isolated,
                    'storyboard_spatial_generation': storyboard_spatial_generation
                }
            }
        )
    except Exception as e:
        logger.error(f"Failed to get edition info: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.get("/api/is_zjt")
async def is_zjt():
    """
    检查是否为智剧通版本

    返回格式：
    {
        "code": 0,
        "data": {
            "is_zjt": true,
            "message": "本系统由智剧通提供服务"
        }
    }
    """
    return JSONResponse(
        status_code=200,
        content={
            'code': 0,
            'data': {
                'is_zjt': True,
                'message': '本系统由智剧通提供服务'
            }
        }
    )


@app.get('/api/worlds')
async def get_worlds(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(100, ge=1, le=100, description="每页数量"),
    visibility: str = Query(
        'active',
        description="列表范围：active=未删除(默认) | deleted=已伪删除 | all=全部",
    ),
    scope: str = Query(
        'user',
        description="数据范围：user=当前用户(默认) | all=全部用户（仅共享空间模式下管理员生效，独立空间模式或非管理员自动回退 user）",
    ),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    获取世界列表。

    身份以 Authorization token 解析为准；X-User-Id 头仅作一致性参考，不一致 401。
    默认仅返回未伪删除世界（visibility=active），全站世界选择器自动生效。
    传入 visibility=deleted 可查看已隐藏世界（剧本策划侧栏「已删除」视图）。
    管理员传 scope=all 可查看全部用户的世界（剧本策划侧栏管理员删除入口）；
    独立空间模式（企业版未开启共享空间）下 scope=all 强制回退 user 范围，保证用户数据隔离。
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        vis = (visibility or 'active').lower()
        if vis not in ('active', 'deleted', 'all'):
            vis = 'active'
        space_isolated = await asyncio.to_thread(Edition.is_space_isolated)
        include_all_users = (
            (scope or 'user').lower() == 'all'
            and not space_isolated
            and await asyncio.to_thread(is_admin_user, user_id)
        )
        result = await asyncio.to_thread(
            WorldModel.list_by_user,
            user_id=user_id,
            page=page,
            page_size=page_size,
            visibility=vis,
            include_all_users=include_all_users,
        )
        if include_all_users:
            worlds = result.get('data') or []
            names = await asyncio.to_thread(
                UsersModel.get_display_names,
                [item.get('user_id') for item in worlds],
            )
            for item in worlds:
                raw_owner_id = item.get('user_id')
                try:
                    owner_id = int(raw_owner_id)
                except (TypeError, ValueError):
                    item['owner_nickname'] = ''
                    continue
                item['owner_nickname'] = names.get(owner_id) or f"用户{owner_id}"
        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': 'success',
                'data': result
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get worlds: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.get('/api/worlds/{world_id}')
async def get_world_by_id(
    world_id: int,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """获取单个世界详情。协作者可查看（世界 VIEW）。身份以 token 解析为准。"""
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        world = await asyncio.wait_for(
            asyncio.to_thread(_ensure_world_access, world_id, user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        return JSONResponse(
            status_code=200,
            content={'code': 0, 'message': 'success', 'data': world.to_dict()}
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get world {world_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={'code': -1, 'message': str(e), 'data': None}
        )


class CreateWorldRequest(BaseModel):
    name: str
    description: Optional[str] = None
    story_type: Optional[str] = None


class UpdateWorldRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    story_type: Optional[str] = None
    story_outline: Optional[str] = None
    visual_style: Optional[str] = None
    era_environment: Optional[str] = None
    color_language: Optional[str] = None


class ScriptUpdateRequest(BaseModel):
    title: Optional[str] = None
    episode_number: Optional[int] = None
    content: Optional[str] = None


class CharacterJsonUpdateRequest(BaseModel):
    name: Optional[str] = None
    age: Optional[str] = None
    identity: Optional[str] = None
    appearance: Optional[str] = None
    personality: Optional[str] = None
    behavior: Optional[str] = None
    other_info: Optional[str] = None
    reference_image: Optional[str] = None
    reference_images: Optional[List[Dict[str, Any]]] = None
    default_voice: Optional[str] = None


class LocationJsonUpdateRequest(BaseModel):
    name: Optional[str] = None
    parent_id: Optional[int] = None
    parent_name: Optional[str] = None
    description: Optional[str] = None
    reference_image: Optional[str] = None
    reference_images: Optional[List[Dict[str, Any]]] = None


class PropsJsonUpdateRequest(BaseModel):
    name: Optional[str] = None
    content: Optional[str] = None
    other_info: Optional[str] = None
    reference_image: Optional[str] = None


@app.post('/api/worlds')
async def create_world(
    request: CreateWorldRequest,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    创建世界。身份以 token 解析为准；X-User-Id 头仅作一致性参考，不一致 401。
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        
        if not request.name or not request.name.strip():
            return JSONResponse(
                status_code=400,
                content={
                    'code': -1,
                    'message': '世界名称不能为空',
                    'data': None
                }
            )
        
        cleaned_name = request.name.strip()
        
        existing_world = WorldModel.get_by_name(
            user_id=user_id,
            name=cleaned_name
        )
        if existing_world:
            return JSONResponse(
                status_code=400,
                content={
                    'code': -1,
                    'message': '该世界已经存在，请选择其他名称',
                    'data': None
                }
            )
        
        world_id = WorldModel.create(
            name=request.name.strip(),
            user_id=user_id,
            description=request.description,
            story_type=StoryType.normalize(request.story_type)
        )
        
        world = WorldModel.get_by_id(world_id)
        
        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': '创建成功',
                'data': world.to_dict() if world else None
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create world: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.put('/api/worlds/{world_id}')
async def update_world(
    world_id: int,
    request: UpdateWorldRequest,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    编辑世界信息。身份以 token 解析为准；X-User-Id 头仅作一致性参考，不一致 401。
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        world = _ensure_world_access(world_id, user_id, Action.EDIT)

        update_fields = {}

        if request.name is not None:
            cleaned_name = request.name.strip()
            if not cleaned_name:
                return JSONResponse(
                    status_code=400,
                    content={
                        'code': -1,
                        'message': '世界名称不能为空',
                        'data': None
                    }
                )
            existing_world = WorldModel.get_by_name(user_id=user_id, name=cleaned_name)
            if existing_world and getattr(existing_world, "id", None) != world_id:
                return JSONResponse(
                    status_code=400,
                    content={
                        'code': -1,
                        'message': '该世界名称已被使用',
                        'data': None
                    }
                )
            update_fields['name'] = cleaned_name

        if request.description is not None:
            update_fields['description'] = request.description.strip() if request.description else None

        if request.story_type is not None:
            update_fields['story_type'] = StoryType.normalize(request.story_type)

        if request.story_outline is not None:
            update_fields['story_outline'] = request.story_outline.strip() if request.story_outline else None
        if request.visual_style is not None:
            update_fields['visual_style'] = request.visual_style.strip() if request.visual_style else None
        if request.era_environment is not None:
            update_fields['era_environment'] = request.era_environment.strip() if request.era_environment else None
        if request.color_language is not None:
            update_fields['color_language'] = request.color_language.strip() if request.color_language else None

        if not update_fields:
            return JSONResponse(
                status_code=400,
                content={
                    'code': -1,
                    'message': '没有可更新的字段',
                    'data': None
                }
            )

        WorldModel.update(world_id, **update_fields)
        updated_world = WorldModel.get_by_id(world_id)

        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': '更新成功',
                'data': updated_world.to_dict() if updated_world else world.to_dict()
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update world {world_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.post('/api/worlds/{world_id}/hide')
async def hide_world(
    world_id: int,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    伪删除（隐藏）世界：仅标记 is_deleted=1，不删库、不删资产。
    不校验角色/场景是否为空。创建者或管理员可操作。
    已隐藏时幂等成功。身份以 token 解析为准；X-User-Id 头仅作一致性参考，不一致 401。
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        world = await asyncio.to_thread(ensure_world_owner_or_admin, world_id, user_id)

        await asyncio.to_thread(WorldModel.soft_delete, world_id)
        updated = await asyncio.to_thread(WorldModel.get_by_id, world_id)

        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': '已从列表隐藏',
                'data': updated.to_dict() if updated else (world.to_dict() if world else None)
            }
        )
    except HTTPException as exc:
        return _http_exception_response(exc)
    except Exception as e:
        logger.error(f"Failed to hide world {world_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.post('/api/worlds/{world_id}/restore')
async def restore_world(
    world_id: int,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    恢复伪删除世界：is_deleted=0，重新出现在正常列表。
    创建者或管理员可操作。若同用户下已有同名未删除世界，返回 400。
    身份以 token 解析为准；X-User-Id 头仅作一致性参考，不一致 401。
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        world = await asyncio.to_thread(ensure_world_owner_or_admin, world_id, user_id)

        # 仅对仍标记为删除的世界做重名校验
        if getattr(world, 'is_deleted', 0):
            existing = await asyncio.to_thread(
                WorldModel.get_by_name, world.user_id, world.name, False
            )
            if existing and getattr(existing, 'id', None) != world_id:
                return JSONResponse(
                    status_code=400,
                    content={
                        'code': -1,
                        'message': '存在同名世界，请先修改名称后再恢复',
                        'data': None
                    }
                )

        await asyncio.to_thread(WorldModel.restore, world_id)
        updated = await asyncio.to_thread(WorldModel.get_by_id, world_id)

        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': '已恢复显示',
                'data': updated.to_dict() if updated else (world.to_dict() if world else None)
            }
        )
    except HTTPException as exc:
        return _http_exception_response(exc)
    except Exception as e:
        logger.error(f"Failed to restore world {world_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.delete('/api/worlds/{world_id}')
async def delete_world(
    world_id: int,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    硬删除世界（物理删除记录）。
    伪删除请使用 POST /api/worlds/{world_id}/hide。
    创建者本人可删；管理员（role=admin）可删除自己或其他用户创建的世界。
    世界下仍有角色、场景或道具时拒绝。
    身份以 token 解析为准；X-User-Id 头仅作一致性参考，不一致 401。
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        await asyncio.to_thread(ensure_world_owner_or_admin, world_id, user_id)

        character_count = await asyncio.to_thread(CharacterModel.count_by_world, world_id)
        if character_count > 0:
            return JSONResponse(
                status_code=400,
                content={
                    'code': -1,
                    'message': '该世界下仍存在角色，请先删除所有角色后再尝试删除世界',
                    'data': None
                }
            )

        location_count = await asyncio.to_thread(LocationModel.count_by_world, world_id)
        if location_count > 0:
            return JSONResponse(
                status_code=400,
                content={
                    'code': -1,
                    'message': '该世界下仍存在场景，请先删除所有场景后再尝试删除世界',
                    'data': None
                }
            )

        props_count = await asyncio.to_thread(PropsModel.count_by_world, world_id)
        if props_count > 0:
            return JSONResponse(
                status_code=400,
                content={
                    'code': -1,
                    'message': '该世界下仍存在道具，请先删除所有道具后再尝试删除世界',
                    'data': None
                }
            )

        await asyncio.to_thread(WorldModel.delete, world_id)

        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': '删除成功',
                'data': None
            }
        )
    except HTTPException as exc:
        return _http_exception_response(exc)
    except Exception as e:
        logger.error(f"Failed to delete world {world_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.get('/api/scripts')
async def get_scripts(
    world_id: int = Query(..., description="世界ID"),
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=ASSET_LIST_MAX_PAGE_SIZE, description="每页数量"),
    order_by: str = Query('create_time', description="排序字段"),
    order_direction: str = Query('DESC', description="排序方向"),
    keyword: Optional[str] = Query(None, description="标题关键词"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    根据世界ID获取剧本列表
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        await asyncio.wait_for(
            asyncio.to_thread(_ensure_world_access, world_id, user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        
        result = await asyncio.wait_for(
            asyncio.to_thread(
                ScriptModel.list_by_world,
                world_id=world_id,
                page=page,
                page_size=page_size,
                order_by=order_by,
                order_direction=order_direction,
                keyword=keyword,
            ),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        
        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': 'success',
                'data': result
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get scripts for world {world_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.get('/api/scripts/{script_id}')
async def get_script_by_id(
    script_id: int,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """获取单个剧本。协作者可查看。"""
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        script = await asyncio.wait_for(
            asyncio.to_thread(ScriptModel.get_by_id, script_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not script:
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '剧本不存在', 'data': None}
            )
        await asyncio.wait_for(
            asyncio.to_thread(_ensure_world_access, int(script.world_id), user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        payload = await asyncio.wait_for(
            asyncio.to_thread(attach_usage, ASSET_TYPE_SCRIPTS, script.to_dict(), str(user_id)),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        return JSONResponse(
            status_code=200,
            content={'code': 0, 'message': 'success', 'data': payload}
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get script {script_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={'code': -1, 'message': str(e), 'data': None}
        )


@app.put('/api/scripts/{script_id}')
async def update_script(
    script_id: int,
    request: ScriptUpdateRequest,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """更新剧本。仅创建者可改。"""
    try:
        user_id = _get_user_id_from_header(user_id)
        script = await asyncio.wait_for(
            asyncio.to_thread(ScriptModel.get_by_id, script_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not script:
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '剧本不存在', 'data': None}
            )
        await asyncio.wait_for(
            asyncio.to_thread(_ensure_world_access, int(script.world_id), user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not owner_user_id_matches(script.user_id, user_id):
            return _asset_not_owner_response('无权限修改此剧本')
        update_fields = {}
        if request.title is not None:
            update_fields['title'] = request.title.strip()
        if request.episode_number is not None:
            update_fields['episode_number'] = request.episode_number
        if request.content is not None:
            update_fields['content'] = request.content
        if not update_fields:
            return JSONResponse(
                status_code=400,
                content={'code': -1, 'message': '没有可更新的字段', 'data': None}
            )
        await asyncio.wait_for(
            asyncio.to_thread(ScriptModel.update, script_id, **update_fields),
            timeout=ASSET_MUTATION_DB_TIMEOUT,
        )
        updated = await asyncio.wait_for(
            asyncio.to_thread(ScriptModel.get_by_id, script_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        return JSONResponse(
            status_code=200,
            content={'code': 0, 'message': '更新成功', 'data': updated.to_dict() if updated else None}
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update script {script_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={'code': -1, 'message': str(e), 'data': None}
        )


@app.delete('/api/scripts/{script_id}')
async def delete_script(
    script_id: int,
    also_delete_staging: bool = Query(False, description="同时删除当前用户暂存区同名/同集剧本"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """删除剧本。仅创建者可删。关联分镜的 script_id 置空，不删分镜。"""
    try:
        user_id = _get_user_id_from_header(user_id)
        script = await asyncio.wait_for(
            asyncio.to_thread(ScriptModel.get_by_id, script_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not script:
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '剧本不存在', 'data': None}
            )
        await asyncio.wait_for(
            asyncio.to_thread(_ensure_world_access, int(script.world_id), user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not owner_user_id_matches(script.user_id, user_id):
            return _asset_not_owner_response('无权限删除此剧本')
        staging_key = str(script.episode_number) if script.episode_number is not None else (script.title or '')
        world_id = script.world_id
        await asyncio.wait_for(
            asyncio.to_thread(StoryboardModel.clear_script_id, script_id),
            timeout=ASSET_MUTATION_DB_TIMEOUT,
        )
        await asyncio.wait_for(
            asyncio.to_thread(ScriptModel.delete, script_id),
            timeout=ASSET_MUTATION_DB_TIMEOUT,
        )
        staging_deleted = await _maybe_delete_staging_asset(
            also_delete_staging, ASSET_TYPE_SCRIPTS, staging_key, user_id, world_id
        )
        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': '删除成功',
                'data': {'staging_deleted': staging_deleted}
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete script {script_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={'code': -1, 'message': str(e), 'data': None}
        )


@app.get('/api/characters')
async def get_characters(
    world_id: int = Query(..., description="世界ID"),
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(100, ge=1, le=ASSET_LIST_MAX_PAGE_SIZE, description="每页数量"),
    keyword: Optional[str] = Query(None, description="搜索关键词"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    获取角色列表
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        # 世界属主/协作者校验：列表此前无任何 gate，任何整数 world_id 均可读
        await asyncio.wait_for(
            asyncio.to_thread(_ensure_world_access, world_id, user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        result = await asyncio.wait_for(
            asyncio.to_thread(
                CharacterModel.list_by_world,
                world_id=world_id,
                page=page,
                page_size=page_size,
                keyword=keyword
            ),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT
        )
        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': 'success',
                'data': result
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get characters: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.get('/api/characters/{character_id}')
async def get_character_by_id(
    character_id: int,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """获取单个角色。协作者可查看。"""
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        character = await asyncio.wait_for(
            asyncio.to_thread(CharacterModel.get_by_id, character_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not character:
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '角色不存在', 'data': None}
            )
        await asyncio.wait_for(
            asyncio.to_thread(_ensure_world_access, int(character.world_id), user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        payload = await asyncio.wait_for(
            asyncio.to_thread(attach_usage, ASSET_TYPE_CHARACTERS, character.to_dict(), str(user_id)),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        return JSONResponse(
            status_code=200,
            content={'code': 0, 'message': 'success', 'data': payload}
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get character {character_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={'code': -1, 'message': str(e), 'data': None}
        )


@app.put('/api/characters/{character_id}')
async def update_character_json(
    character_id: int,
    request: CharacterJsonUpdateRequest,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """JSON 更新角色（资产库用）。仅创建者可改。"""
    try:
        user_id = _get_user_id_from_header(user_id)
        character = await asyncio.wait_for(
            asyncio.to_thread(CharacterModel.get_by_id, character_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not character:
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '角色不存在', 'data': None}
            )
        await asyncio.wait_for(
            asyncio.to_thread(_ensure_world_access, int(character.world_id), user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not owner_user_id_matches(character.user_id, user_id):
            return _asset_not_owner_response('无权限修改此角色')
        update_fields = request.model_dump(exclude_unset=True)
        if 'name' in update_fields and update_fields['name'] is not None:
            update_fields['name'] = update_fields['name'].strip()
            if not update_fields['name']:
                return JSONResponse(
                    status_code=400,
                    content={'code': -1, 'message': '角色名称不能为空', 'data': None}
                )
        if not update_fields:
            return JSONResponse(
                status_code=400,
                content={'code': -1, 'message': '没有可更新的字段', 'data': None}
            )
        await asyncio.wait_for(
            asyncio.to_thread(CharacterModel.update, character_id, **update_fields),
            timeout=ASSET_MUTATION_DB_TIMEOUT,
        )
        updated = await asyncio.wait_for(
            asyncio.to_thread(CharacterModel.get_by_id, character_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        # 参考图变了 → 外观锚点过期，异步重算（不阻塞本接口）
        if {'reference_image', 'reference_images'} & set(update_fields):
            schedule_anchor_refresh(character_id, reason='character_update')
        return JSONResponse(
            status_code=200,
            content={'code': 0, 'message': '更新成功', 'data': updated.to_dict() if updated else None}
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update character {character_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={'code': -1, 'message': str(e), 'data': None}
        )


@app.get('/api/character/search')
@require_permission("character:view")
async def search_character(
    request: Request,
    world_id: int = Query(..., description="世界ID"),
    name: str = Query(..., description="角色名称")
):
    """
    根据角色名称和世界ID搜索角色，返回角色的sora_character字段

    鉴权 + 世界属主/协作者校验（与 GET /api/characters/{character_id} 同规则）：
    未登录由 require_permission 拦 401；非本世界（或无协作者查看权限）一律 404
    （防枚举）。原 user_id Query 参数是死参数（从未被读取），已删除；前端
    多传的 ?user_id=... 会被 FastAPI 忽略，不破坏现有调用。
    """
    try:
        await asyncio.wait_for(
            asyncio.to_thread(
                _ensure_world_access, world_id, request.state.user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        result = await asyncio.to_thread(
            CharacterModel.list_by_world,
            world_id=world_id,
            page=1,
            page_size=1,
            keyword=name
        )
        
        if result and result.get('data') and len(result['data']) > 0:
            character = result['data'][0]
            if character.get('name') == name:
                return JSONResponse(
                    status_code=200,
                    content={
                        'code': 0,
                        'message': 'success',
                        'data': character,
                        'sora_character': character.get('sora_character')
                    }
                )
        
        return JSONResponse(
            status_code=404,
            content={
                'code': -1,
                'message': 'Character not found',
                'data': None
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to search character: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


def _reference_image_labels(raw: Optional[str]) -> list[str]:
    if raw in (None, ""):
        return []
    try:
        labels = json.loads(raw)
    except ValueError:
        labels = None
    if not isinstance(labels, list) or not all(isinstance(label, str) for label in labels):
        raise HTTPException(status_code=400, detail="参考图标签必须为 JSON 字符串数组")
    return labels


def _save_character_voice(file: UploadFile) -> str:
    ext = _audio_extension(file.filename)
    directory = os.path.join(upload_dir, "character", "voice")
    os.makedirs(directory, exist_ok=True)
    filename = f"character_voice_{uuid.uuid4().hex}{ext}"
    path = os.path.join(directory, filename)
    save_upload_chunked(
        file, path, ext,
        resolve_upload_limit_bytes_for_ext(ext, get_dynamic_config_value),
    )
    _trim_audio_if_needed(path)
    return f"{SERVER_HOST}/upload/character/voice/{filename}"


def _save_asset_reference_image(file: UploadFile, asset: str, *subdirs: str) -> str:
    ext = resolve_media_extension(file.filename)
    directory = os.path.join(upload_dir, asset, *subdirs)
    os.makedirs(directory, exist_ok=True)
    filename = f"{asset}_{uuid.uuid4().hex}{ext}"
    path = os.path.join(directory, filename)
    save_upload_chunked(
        file, path, ext,
        resolve_upload_limit_bytes_for_ext(ext, get_dynamic_config_value),
    )
    path = normalize_uploaded_image_file(path)
    relative = "/".join((asset, *subdirs, os.path.basename(path)))
    return f"{SERVER_HOST}/upload/{relative}"


@app.post('/api/characters')
async def create_character(
    world_id: int = Form(..., description="世界ID"),
    name: str = Form(..., description="角色名称"),
    age: Optional[str] = Form(None, description="年龄"),
    identity: Optional[str] = Form(None, description="身份/职业"),
    personality: Optional[str] = Form(None, description="性格"),
    behavior: Optional[str] = Form(None, description="行为习惯"),
    other_info: Optional[str] = Form(None, description="其他信息"),
    reference_image: Optional[UploadFile] = File(None, description="参考图"),
    reference_images_labels: Optional[str] = Form(None, description="多参考图标签，JSON数组，如['默认服装','晚礼服']"),
    reference_images_files: Optional[Any] = File(None, description="多参考图文件列表"),
    default_voice: Optional[UploadFile] = File(None, description="参考音频"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    创建角色
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)

        # 世界归属校验：与分镜/剧本侧 create 家族一致（docs/storyboard/
        # storyboard_design.md §3.1.2.C）。独立空间模式仅世界属主可写入；
        # 共享空间维持 VIEW 放行的协作者语义。防止跨租户向他人世界注入
        # 无法被受害者删除的资产记录（创建者专属改删规则）。
        await asyncio.wait_for(
            asyncio.to_thread(_ensure_world_access, world_id, user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )

        if not name or not name.strip():
            return JSONResponse(
                status_code=400,
                content={
                    'code': -1,
                    'message': '角色名称不能为空',
                    'data': None
                }
            )

        labels = _reference_image_labels(reference_images_labels)

        # 验证图片文件大小
        is_valid, error_msg = await _validate_image_size(reference_image)
        if not is_valid:
            return JSONResponse(
                status_code=400,
                content={
                    'code': -1,
                    'message': error_msg,
                    'data': None
                }
            )

        # 处理图片上传
        image_path = None
        if reference_image and reference_image.filename:
            image_path = await asyncio.to_thread(
                _save_asset_reference_image, reference_image, "character", "pic",
            )

        # 处理多参考图上传
        reference_images_list = []
        if reference_images_files:
            # 确保 reference_images_files 是列表
            files_list = reference_images_files if isinstance(reference_images_files, list) else [reference_images_files] if reference_images_files else []

            for idx, img_file in enumerate(files_list):
                if not img_file or not img_file.filename:
                    continue
                is_valid, error_msg = await _validate_image_size(img_file)
                if not is_valid:
                    continue
                url = await asyncio.to_thread(
                    _save_asset_reference_image, img_file, "character", "pic",
                )
                reference_images_list.append({
                    'id': str(uuid.uuid4()),
                    'label': labels[idx] if idx < len(labels) else f'服装{idx+1}',
                    'url': url
                })

        # 如果主图没有上传但有参考图，用第一张参考图作为主图
        if not image_path and reference_images_list:
            image_path = reference_images_list[0]['url']

        # 处理音频上传
        voice_path = None
        if default_voice and default_voice.filename:
            voice_path = await asyncio.to_thread(_save_character_voice, default_voice)

        character_id = await asyncio.to_thread(
            CharacterModel.create,
            world_id=world_id,
            name=name.strip(),
            user_id=user_id,
            age=age.strip() if age else None,
            identity=identity.strip() if identity else None,
            personality=personality.strip() if personality else None,
            behavior=behavior.strip() if behavior else None,
            other_info=other_info.strip() if other_info else None,
            reference_image=image_path,
            reference_images=reference_images_list if reference_images_list else None,
            default_voice=voice_path
        )

        character = await asyncio.to_thread(CharacterModel.get_by_id, character_id)

        # 新角色带参考图 → 异步提取外观锚点（不阻塞本接口）
        if image_path or reference_images_list:
            schedule_anchor_refresh(character_id, reason='character_create')

        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': '创建成功',
                'data': character.to_dict() if character else None
            }
        )
    except UploadValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create character: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.post('/api/characters/update')
async def update_character(
    character_id: int = Form(..., description="角色ID"),
    name: str = Form(..., description="角色名称"),
    age: Optional[str] = Form(None, description="年龄"),
    identity: Optional[str] = Form(None, description="身份/职业"),
    personality: Optional[str] = Form(None, description="性格"),
    behavior: Optional[str] = Form(None, description="行为习惯"),
    other_info: Optional[str] = Form(None, description="其他信息"),
    voice_desc: Optional[str] = Form(None, description="音色描述（声学指纹，仅 MiniMax H3 提示词使用）"),
    sora_character: Optional[str] = Form(None, description="Sora角色卡ID"),
    reference_image: Optional[UploadFile] = File(None, description="参考图"),
    reference_images_labels: Optional[str] = Form(None, description="多参考图标签，JSON数组"),
    reference_images_files: Optional[Any] = File(None, description="多参考图文件列表"),
    reference_images_existing_urls: Optional[str] = Form(None, description="多参考图现有URL列表，JSON数组，用于删除已移除的图片"),
    default_voice: Optional[UploadFile] = File(None, description="参考音频"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    更新角色
    """
    try:
        user_id = _get_user_id_from_header(user_id)

        # 属主校验：与 update_character_json / DELETE / reference-images 家族一致，仅创建者可改
        existing = await asyncio.to_thread(CharacterModel.get_by_id, character_id)
        if not existing:
            return JSONResponse(status_code=404, content={'code': -1, 'message': '角色不存在', 'data': None})
        if not owner_user_id_matches(existing.user_id, user_id):
            return _asset_not_owner_response('无权限修改此角色')

        if not name or not name.strip():
            return JSONResponse(
                status_code=400,
                content={
                    'code': -1,
                    'message': '角色名称不能为空',
                    'data': None
                }
            )
        
        labels = _reference_image_labels(reference_images_labels)

        # 验证图片文件大小
        is_valid, error_msg = await _validate_image_size(reference_image)
        if not is_valid:
            return JSONResponse(
                status_code=400,
                content={
                    'code': -1,
                    'message': error_msg,
                    'data': None
                }
            )
        
        # 处理图片上传
        image_path = None
        if reference_image and reference_image.filename:
            image_path = await asyncio.to_thread(
                _save_asset_reference_image, reference_image, "character", "pic",
            )
        
        # 处理音频上传
        voice_path = None
        if default_voice and default_voice.filename:
            voice_path = await asyncio.to_thread(_save_character_voice, default_voice)

        
        # 构建更新字段
        update_fields = {
            'name': name.strip(),
            'age': age.strip() if age else None,
            'identity': identity.strip() if identity else None,
            'personality': personality.strip() if personality else None,
            'behavior': behavior.strip() if behavior else None,
            'other_info': other_info.strip() if other_info else None,
            'sora_character': sora_character.strip() if sora_character else None,
        }
        # 未提交该字段时保留库里的指纹；显式空字符串仍清空。
        if voice_desc is not None:
            update_fields['voice_desc'] = voice_desc.strip() or None

        if image_path:
            update_fields['reference_image'] = image_path
        if voice_path:
            update_fields['default_voice'] = voice_path

        # 处理多参考图上传
        if reference_images_files:
            # 确保 reference_images_files 是列表
            files_list = reference_images_files if isinstance(reference_images_files, list) else [reference_images_files] if reference_images_files else []
            reference_images_list = []
            for idx, img_file in enumerate(files_list):
                if not img_file or not img_file.filename:
                    continue
                is_valid, error_msg = await _validate_image_size(img_file)
                if not is_valid:
                    continue
                url = await asyncio.to_thread(
                    _save_asset_reference_image, img_file, "character", "pic",
                )
                reference_images_list.append({
                    'id': str(uuid.uuid4()),
                    'label': labels[idx] if idx < len(labels) else f'服装{idx+1}',
                    'url': url
                })

            # 获取已有参考图
            existing = await asyncio.to_thread(CharacterModel.get_by_id, character_id)
            existing_images = []
            if existing and existing.reference_images:
                if isinstance(existing.reference_images, str):
                    try:
                        existing_images = json.loads(existing.reference_images)
                    except:
                        existing_images = []
                elif isinstance(existing.reference_images, list):
                    existing_images = existing.reference_images

            # 处理参考图列表更新（支持删除）
            if reference_images_existing_urls is not None:
                # 用户提供了要保留的图片URL列表，过滤已有图片
                try:
                    keep_urls = json.loads(reference_images_existing_urls) if reference_images_existing_urls else []
                except:
                    keep_urls = []
                if isinstance(keep_urls, list):
                    existing_images = [img for img in existing_images if img.get('url') in keep_urls]

            if reference_images_list:
                # 合并新上传的图片
                update_fields['reference_images'] = existing_images + reference_images_list
                # 如果主图没有上传且之前也没有主图，用第一张参考图
                if not image_path and not (existing and existing.reference_image):
                    update_fields['reference_image'] = reference_images_list[0]['url']
            elif reference_images_existing_urls is not None:
                # 没有新文件上传，但用户修改了保留的图片列表
                update_fields['reference_images'] = existing_images

        await asyncio.to_thread(CharacterModel.update, character_id, **update_fields)

        character = await asyncio.to_thread(CharacterModel.get_by_id, character_id)

        # 参考图变了 → 外观锚点过期，异步重算（不阻塞本接口）
        if {'reference_image', 'reference_images'} & set(update_fields):
            schedule_anchor_refresh(character_id, reason='character_form_update')

        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': '更新成功',
                'data': character.to_dict() if character else None
            }
        )
    except UploadValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update character: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.delete('/api/characters/{character_id}')
async def delete_character(
    character_id: int,
    also_delete_staging: bool = Query(False, description="同时删除当前用户暂存区同名角色"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    删除角色
    """
    try:
        user_id = _get_user_id_from_header(user_id)

        # 获取角色信息
        character = await asyncio.wait_for(
            asyncio.to_thread(CharacterModel.get_by_id, character_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not character:
            return JSONResponse(
                status_code=404,
                content={
                    'code': -1,
                    'message': '角色不存在',
                    'data': None
                }
            )

        # 验证权限：仅创建者可删
        if not owner_user_id_matches(character.user_id, user_id):
            return _asset_not_owner_response('无权限删除此角色')

        staging_name = character.name
        world_id = character.world_id
        await asyncio.wait_for(
            asyncio.to_thread(CharacterModel.delete, character_id),
            timeout=ASSET_MUTATION_DB_TIMEOUT,
        )
        staging_deleted = await _maybe_delete_staging_asset(
            also_delete_staging, ASSET_TYPE_CHARACTERS, staging_name, user_id, world_id
        )

        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': '删除成功',
                'data': {'staging_deleted': staging_deleted}
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete character: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.get('/api/locations')
async def get_locations(
    world_id: int = Query(..., description="世界ID"),
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(100, ge=1, le=ASSET_LIST_MAX_PAGE_SIZE, description="每页数量"),
    keyword: Optional[str] = Query(None, description="搜索关键词"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    获取场景列表
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        # 世界属主/协作者校验：列表此前无任何 gate，任何整数 world_id 均可读
        await asyncio.wait_for(
            asyncio.to_thread(_ensure_world_access, world_id, user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        result = await asyncio.wait_for(
            asyncio.to_thread(
                LocationModel.list_by_world,
                world_id=world_id,
                page=page,
                page_size=page_size,
                keyword=keyword
            ),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT
        )
        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': 'success',
                'data': result
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get locations: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.get('/api/location/{location_id}')
async def get_location_by_id(
    location_id: int,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    根据ID获取场景信息
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        location = LocationModel.get_by_id(location_id)
        
        if not location:
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '场景不存在'}
            )
        
        # 验证权限
        if location.user_id != user_id:
            return JSONResponse(
                status_code=403,
                content={'code': -1, 'message': '无权访问此场景'}
            )
        
        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': 'success',
                'data': location.to_dict()
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get location {location_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={'code': -1, 'message': f'获取场景失败: {str(e)}'}
        )


@app.get('/api/locations/tree')
async def get_locations_tree(
    world_id: int = Query(..., description="世界ID"),
    limit: Optional[int] = Query(None, ge=1, description="最大返回数量，优先保留顶层场景"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    获取场景树形结构
    返回嵌套的场景树，支持 limit 参数控制返回数量
    当指定 limit 时，优先保留顶层场景（parent_id 为 null），然后是一级子场景，以此类推
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        # 世界属主/协作者校验：列表此前无任何 gate，任何整数 world_id 均可读
        await asyncio.wait_for(
            asyncio.to_thread(_ensure_world_access, world_id, user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        tree = await asyncio.to_thread(LocationModel.get_tree_by_world, world_id=world_id, limit=limit)
        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': 'success',
                'data': tree
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get location tree: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.get('/api/locations/{location_id}')
async def get_location_detail(
    location_id: int,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """获取单个场景。协作者可查看（世界 VIEW）。"""
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        location = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not location:
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '场景不存在', 'data': None}
            )
        await asyncio.wait_for(
            asyncio.to_thread(_ensure_world_access, int(location.world_id), user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        payload = await asyncio.wait_for(
            asyncio.to_thread(attach_usage, ASSET_TYPE_LOCATIONS, location.to_dict(), str(user_id)),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        return JSONResponse(
            status_code=200,
            content={'code': 0, 'message': 'success', 'data': payload}
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get location {location_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={'code': -1, 'message': str(e), 'data': None}
        )


def _glb_anchor_generation_state(location) -> str:
    """GLB 场景锚点生成状态（只读、不排程；以世界元数据为准，§30.7.27）。

    锚点只在创建者**保存场景**时生成（2026-12-19 用户定稿「摆完再首次保存」：
    保存时机由用户掌握；打开面板不触发生成，免得回来接着建模时锁到半成品
    布局）。读取接口只回报状态供 3D 面板轮询：ready=已有锚点；pending=后台
    正在生成（刚保存过）；skipped=没有锚点且不在生成（未绑定 GLB / 保存时
    布局为空或生成失败 / 非本进程在跑）。
    """
    from services.storyboard_spatial.env_glbs import env_glb_of
    from services.storyboard_spatial.glb_anchor_service import (
        is_glb_anchor_generation_inflight,
    )
    from services.storyboard_spatial.location_anchors import has_any_anchor

    if not env_glb_of(location):
        return 'skipped'
    if has_any_anchor(getattr(location, 'anchor_json', None)):
        return 'ready'
    if is_glb_anchor_generation_inflight(int(location.id)):
        return 'pending'
    return 'skipped'


def _schedule_glb_anchor_generation_after_save(location, user_id, auth_token) -> str:
    """场景保存后仍无锚点：创建者触发后台补锚点（§30.7.27），返回轮询状态。

    保存是「摆完了」的信号，也是唯一的自动触发点（显式生成接口与对面图
    ensure 前置除外）。保存可能改了布局 / 元数据，先清失败退避再排程，退避
    细节在任务里判，排程方零 DB、零阻塞。非创建者不触发（只读场景，正常
    到不了保存这一步）。返回：ready=已有锚点；pending=已排程或正在生成；
    skipped=不满足条件（未绑定 GLB / 非创建者 / 无事件循环）。
    """
    from services.storyboard_spatial.env_glbs import env_glb_of
    from services.storyboard_spatial.glb_anchor_service import (
        reset_glb_anchor_backoff,
        schedule_location_glb_anchors,
    )
    from services.storyboard_spatial.location_anchors import has_any_anchor

    if not env_glb_of(location):
        return 'skipped'
    if has_any_anchor(getattr(location, 'anchor_json', None)):
        return 'ready'
    if not owner_user_id_matches(location.user_id, user_id):
        return 'skipped'
    reset_glb_anchor_backoff(int(location.id))
    scheduled = schedule_location_glb_anchors(
        int(location.id), user_id=user_id, auth_token=extract_bearer_token(auth_token))
    return 'pending' if scheduled else 'skipped'


@app.get('/api/locations/{location_id}/spatial')
async def get_location_spatial(
    location_id: int,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """场景 3D 空间读取（location_3d_space_design.md §4.1 / §30）。

    GLB 唯一权威：glb_url（场景 GLB 环境）+ anchors（anchor_json 唯一权威，
    以世界元数据为准）为场景 3D 权威源。three_scene_code / three_scene_code_initial
    保留返回仅为迁移期兼容，编辑器与下游渲染不再消费（无世界时为空串，不报错）。
    响应带 anchor_generation（ready / pending / skipped）供 3D 面板轮询锚点生成
    结果（§30.7.27）；读取本身不触发生成——锚点只在创建者保存场景时生成。
    """
    try:
        user_id = _get_user_id_from_header(user_id)
        location = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not location:
            return JSONResponse(
                status_code=404,
                content={'success': False, 'code': -1, 'message': '场景不存在', 'data': None}
            )
        await asyncio.wait_for(
            asyncio.to_thread(_ensure_world_access, int(location.world_id), user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )

        def _build_payload():
            from services.storyboard_spatial.env_glbs import normalize_env_glb_url
            from services.storyboard_spatial.location_anchors import resolve_location_anchors
            from services.storyboard_spatial.three_code import (
                audit_anchor_constraints,
                audit_entrance,
                normalize_three_scene_code,
            )
            world_code = normalize_three_scene_code(location.three_scene_code)
            children = LocationModel.get_children(location_id)
            diagnostics = audit_anchor_constraints(world_code) + audit_entrance(world_code)
            return {
                'success': True,
                'location': {
                    'id': location.id,
                    'name': location.name,
                    'parent_id': location.parent_id,
                    'world_id': location.world_id,
                },
                # GLB 唯一权威（§30）：glb_url + anchor_json 为场景 3D 权威源；
                # three_scene_code* 保留返回仅为迁移期兼容，编辑器侧不再消费。
                'glb_url': normalize_env_glb_url(getattr(location, 'glb_url', None)),
                'anchor_json': location.to_dict().get('anchor_json'),
                'anchors': resolve_location_anchors(location),
                'three_scene_code': world_code,
                'three_scene_code_initial': normalize_three_scene_code(
                    location.three_scene_code_initial),
                'reference_image': location.reference_image,
                'reference_images': location.to_dict().get('reference_images') or [],
                'reference_yaw': location.reference_yaw,
                'children': [
                    {
                        'id': child.id,
                        'name': child.name,
                        'reference_image': child.reference_image,
                    }
                    for child in children
                ],
                'diagnostics': diagnostics,
            }

        payload = await asyncio.wait_for(
            asyncio.to_thread(_build_payload),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        # 响应只回报锚点生成状态（§30.7.27）：读取不触发生成，锚点只在保存场景时生成
        payload['anchor_generation'] = _glb_anchor_generation_state(location)
        return JSONResponse(status_code=200, content=payload)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get location spatial {location_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={'success': False, 'code': -1, 'message': str(e), 'data': None}
        )


@app.delete('/api/locations/{location_id}/spatial')
async def delete_location_spatial(
    location_id: int,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """删除场景 3D 空间（GLB 唯一权威改造 §30）。

    清空 glb_url / anchor_json 与退役中的体块世界三件套
    （cleared_world_fields），场景回到「从未绑定 3D 空间」的状态：网页版
    编辑器可重新保存 GLB + 锚点再绑定，手动生成 /spatial/generate 恢复可用。
    参考图与 reference_yaw 不动。仅创建者可删；幂等（本就无空间也返回成功，
    cleared=false）。
    """
    try:
        user_id = _get_user_id_from_header(user_id)
        location = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not location:
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '场景不存在', 'data': None}
            )

        # 验证权限：仅创建者可删（与 DELETE /api/locations/{id} 同口径）
        if not owner_user_id_matches(location.user_id, user_id):
            return _asset_not_owner_response('无权限删除此场景的 3D 空间')

        # 「有 3D 空间」判定以 GLB 权威为准（§30），兼容退役中的体块世界列
        from services.storyboard_spatial.env_glbs import env_glb_from_row
        had_world = bool(env_glb_from_row(location)) or bool(
            normalize_three_scene_code(location.three_scene_code))
        await asyncio.wait_for(
            asyncio.to_thread(
                LocationModel.update, location_id, **cleared_world_fields()),
            timeout=ASSET_MUTATION_DB_TIMEOUT,
        )
        updated_location = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': '场景 3D 空间已删除',
                'data': updated_location.to_dict() if updated_location else None,
                # 与世界编辑保存同形：前端据此失效预览/世界重放/鸟瞰缓存
                'world_updated': True,
                'cleared': had_world,
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete location spatial {location_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={'code': -1, 'message': str(e), 'data': None}
        )


def _save_scene_glb(file: UploadFile) -> str:
    """场景 GLB 落盘（GLB 唯一权威改造 §30）：upload/scene/glb/ 下随机名。

    走 media_upload 安全链路（扩展名白名单 + 'glTF' 魔数 + 50MB 上限），
    另强制 .glb 后缀——白名单同时放行图片/音视频，场景资产只认 GLB。
    """
    ext = resolve_media_extension(file.filename)
    if ext != '.glb':
        raise UploadValidationError("3D 场景资产仅支持 .glb 格式（网页版编辑器导出）")
    directory = os.path.join(upload_dir, "scene", "glb")
    os.makedirs(directory, exist_ok=True)
    filename = f"scene_glb_{uuid.uuid4().hex}{ext}"
    path = os.path.join(directory, filename)
    save_upload_chunked(
        file, path, ext,
        resolve_upload_limit_bytes_for_ext(ext, get_dynamic_config_value),
    )
    return f"{SERVER_HOST}/upload/scene/glb/{filename}"


@app.post('/api/locations/{location_id}/scene-asset')
async def save_location_scene_asset(
    location_id: int,
    glb_file: Optional[UploadFile] = File(None, description="编辑器导出的场景 GLB"),
    anchor_json: Optional[str] = Form(None, description="编辑器摆点双锚点 JSON {default,opposite}"),
    spatial_json: Optional[str] = Form(None, description="编辑器世界坐标空间元数据 JSON {room,objects}"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """保存场景 3D 资产（GLB 唯一权威改造 §30）：编辑器保存的唯一落库路径。

    glb_file（可选）：二进制 GLB 上传，落盘 upload/scene/glb/ 并写
    location.glb_url；anchor_json（可选）：编辑器摆的双锚点机位，校验后写
    location.anchor_json（{default,opposite} 同构 extract_anchor_cameras 输出）；
    spatial_json（可选）：编辑器世界坐标空间元数据（serializeSceneToSpec 口径
    {room,objects}），校验为对象后写 location.spatial_json，故事板/画布 3D
    拆分镜 prompt 注入据此摆站位（Image #81）。glb/anchor 至少给一个。
    仅创建者可写（与 DELETE /spatial 同口径）。three_scene_code
    世界代码不在此路径读写（保留列，全链路停读写）。
    保存后仍无锚点时后台按世界元数据补锚点（摆完再首次保存，§30.7.27），
    响应 data.anchor_generation 供前端轮询。
    """
    try:
        from services.storyboard_spatial.location_anchors import (
            ANCHOR_NAMES,
            normalize_anchor,
        )

        user_id = _get_user_id_from_header(user_id)
        location = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not location:
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '场景不存在', 'data': None}
            )
        if not owner_user_id_matches(location.user_id, user_id):
            return _asset_not_owner_response('无权限保存此场景的 3D 资产')

        if glb_file is None and not (anchor_json or '').strip():
            return JSONResponse(
                status_code=400,
                content={'code': -1, 'message': '请提供 GLB 文件或锚点数据', 'data': None}
            )

        update_kwargs = {}

        if glb_file is not None:
            try:
                glb_url = await asyncio.wait_for(
                    asyncio.to_thread(_save_scene_glb, glb_file),
                    timeout=ASSET_MUTATION_DB_TIMEOUT,
                )
            except UploadValidationError as e:
                return JSONResponse(
                    status_code=400,
                    content={'code': -1, 'message': str(e), 'data': None}
                )
            update_kwargs['glb_url'] = glb_url

        if (anchor_json or '').strip():
            try:
                anchors_data = json.loads(anchor_json)
            except (TypeError, ValueError, json.JSONDecodeError):
                return JSONResponse(
                    status_code=400,
                    content={'code': -1, 'message': 'anchor_json 不是合法 JSON', 'data': None}
                )
            if not isinstance(anchors_data, dict):
                return JSONResponse(
                    status_code=400,
                    content={'code': -1, 'message': 'anchor_json 必须为对象 {default,opposite}', 'data': None}
                )
            # 归一化落库：合法侧存 {eye,target,fov}，脏/缺侧存 null
            normalized = {
                name: normalize_anchor(anchors_data.get(name))
                for name in ANCHOR_NAMES
            }
            unknown = set(anchors_data) - set(ANCHOR_NAMES)
            if unknown:
                logger.warning(
                    f"scene-asset 保存忽略未知锚点键 {sorted(unknown)} (location {location_id})")
            update_kwargs['anchor_json'] = json.dumps(normalized, ensure_ascii=False)

        if (spatial_json or '').strip():
            try:
                spatial_data = json.loads(spatial_json)
            except (TypeError, ValueError, json.JSONDecodeError):
                return JSONResponse(
                    status_code=400,
                    content={'code': -1, 'message': 'spatial_json 不是合法 JSON', 'data': None}
                )
            if not isinstance(spatial_data, dict):
                return JSONResponse(
                    status_code=400,
                    content={'code': -1, 'message': 'spatial_json 必须为对象 {room,objects}', 'data': None}
                )
            update_kwargs['spatial_json'] = json.dumps(spatial_data, ensure_ascii=False)

        await asyncio.wait_for(
            asyncio.to_thread(LocationModel.update, location_id, **update_kwargs),
            timeout=ASSET_MUTATION_DB_TIMEOUT,
        )
        updated_location = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        updated_dict = updated_location.to_dict() if updated_location else {}
        from services.storyboard_spatial.env_glbs import normalize_env_glb_url
        from services.storyboard_spatial.location_anchors import resolve_location_anchors
        # 保存后仍无锚点（编辑器自 §30.7.22 起不上送锚点）：创建者保存即后台按
        # 世界元数据补锚点（摆完再首次保存，§30.7.27），前端据 anchor_generation 轮询
        anchor_generation = (
            _schedule_glb_anchor_generation_after_save(updated_location, user_id, auth_token)
            if updated_location else 'skipped'
        )
        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': '场景 3D 资产已保存',
                'data': {
                    'glb_url': normalize_env_glb_url(updated_dict.get('glb_url')),
                    'anchor_json': updated_dict.get('anchor_json'),
                    'spatial_json': updated_dict.get('spatial_json'),
                    'anchors': resolve_location_anchors(updated_location) if updated_location else None,
                    'anchor_generation': anchor_generation,
                },
                # 与世界编辑保存同形：前端据此失效预览/鸟瞰缓存
                'world_updated': True,
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to save location scene asset {location_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={'code': -1, 'message': str(e), 'data': None}
        )


@app.post('/api/locations/{location_id}/anchors/generate')
async def generate_location_anchors(
    location_id: int,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """为绑定 GLB 却没有锚点的场景生成双锚点并锁定（以世界元数据为准，§30.7.27）。

    视觉模型看场景照片 + spatial_json 世界元数据布局清单推导照片机位
    （default），几何推导对面机位（opposite），写 location.anchor_json 并把
    朝向基准 reference_yaw 对齐到新 default 锚点。生成一次即锁定：已有锚点
    返回 ready、不重算不覆盖。同步等待，整体超时
    GLB_ANCHOR_GENERATE_API_TIMEOUT。data.status：ready / generated /
    skipped（附 reason）/ failed（附 reason）。仅创建者可操作（与
    DELETE /spatial 同口径）。
    """
    from services.storyboard_spatial.glb_anchor_service import ensure_location_glb_anchors

    try:
        user_id = _get_user_id_from_header(user_id)
        location = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not location:
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '场景不存在', 'data': None}
            )
        if not owner_user_id_matches(location.user_id, user_id):
            return _asset_not_owner_response('无权限为此场景生成锚点')
        try:
            result = await asyncio.wait_for(
                ensure_location_glb_anchors(
                    location_id,
                    user_id=user_id,
                    # 剥掉 Bearer 前缀：VL 客户端会自行拼 Bearer 上报用量
                    auth_token=extract_bearer_token(auth_token),
                ),
                timeout=GLB_ANCHOR_GENERATE_API_TIMEOUT,
            )
        except asyncio.TimeoutError:
            return JSONResponse(
                status_code=504,
                content={'code': -1, 'error_code': 'generate_timeout',
                         'message': '生成锚点超时，请稍后重试', 'data': None}
            )
        status = str(result.get('status') or 'failed')
        message = {
            'ready': '场景已有锚点（生成后锁定，不重算）',
            'generated': '场景锚点已生成并锁定',
            'skipped': '场景暂不满足生成条件',
            'failed': '锚点推导失败，请稍后重试',
        }.get(status, '锚点生成结束')
        return JSONResponse(
            status_code=200,
            content={'code': 0, 'message': message, 'data': result}
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to generate location anchors {location_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={'code': -1, 'message': str(e), 'data': None}
        )


@app.post('/api/locations/{location_id}/scene-spec')
async def generate_location_scene_spec(
    location_id: int,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """场景默认图 → 场景规格 JSON（GLB 唯一权威改造 §30 Phase 4）。

    视觉模型看场景默认图输出结构化「场景规格」（room/objects/colors），
    编辑器按规格拼装 3D 场景，用户微调后走 scene-asset 落库。本接口只
    生成不落库（规格不落列）。仅创建者可调用（与 scene-asset 同口径）。
    同步等待，整体超时 LOCATION_WORLD_GEN_TOTAL_TIMEOUT。
    """
    try:
        from services.storyboard_spatial.scene_spec_generate import (
            generate_scene_spec_with_total_timeout,
        )
        from services.storyboard_spatial.exceptions import LocationWorldGenerateError

        user_id = _get_user_id_from_header(user_id)
        location = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not location:
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '场景不存在', 'data': None}
            )
        if not owner_user_id_matches(location.user_id, user_id):
            return _asset_not_owner_response('无权限生成此场景的 3D 场景规格')

        try:
            result = await generate_scene_spec_with_total_timeout(
                location, auth_token=auth_token)
        except LocationWorldGenerateError as e:
            logger.warning(
                f"scene-spec generate failed for location {location_id}: "
                f"[{e.code}] {e}")
            return JSONResponse(
                status_code=e.status_code,
                content={'code': -1, 'message': str(e), 'data': None, 'error_code': e.code}
            )

        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': '场景规格已生成',
                'data': {'spec': result['spec'], 'model': result['model']},
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to generate location scene spec {location_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={'code': -1, 'message': str(e), 'data': None}
        )


# ==================== 网页编辑器「对话改建模」队列（editor.html 对话坞） ====================
# 协议移植自 blender_building_projects 的 chat_requests 队列 + chat_worker：
#   POST /api/locations/{id}/editor-chat           提交请求 {text, images[], spec, new_scene} → {id}
#   GET  /api/locations/{id}/editor-chat/{rid}     轮询状态 {status, reply, spec, shot_ts, ...}
#   POST /api/locations/{id}/editor-chat/{rid}/shot 视口截图回传 {data(dataURL)}
# 规划走站内 VLM 链路（services/storyboard_spatial/editor_chat.py），产物是
# buildSceneFromSpec 同形的场景规格；落库仍走 scene-asset（GLB 唯一权威 §30）。

@app.post('/api/locations/{location_id}/editor-chat')
async def create_location_editor_chat(
    location_id: int,
    request: Request,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id"),
):
    """对话改建模：文字 + 附图 + 当前场景规格 → 入队，后台 VLM 出场景规格。

    仅创建者可提交（与 scene-spec 同口径）。spec 为编辑器序列化的当前场景
    （modify 模式）；new_scene=true 或无 spec 时走新建模式。只入队不同步等待，
    前端轮询 GET 取结果。
    """
    try:
        from services.storyboard_spatial import editor_chat as ec

        user_id = _get_user_id_from_header(user_id)
        location = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not location:
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '场景不存在', 'data': None}
            )
        if not owner_user_id_matches(location.user_id, user_id):
            return _asset_not_owner_response('无权限对此场景使用对话改建模')

        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(
                status_code=400,
                content={'code': -1, 'message': '请求体必须是 JSON', 'data': None}
            )
        if not isinstance(payload, dict):
            return JSONResponse(
                status_code=400,
                content={'code': -1, 'message': '请求体必须是 JSON 对象', 'data': None}
            )
        text = str(payload.get('text') or '').strip()
        images = payload.get('images')
        spec = payload.get('spec')
        new_scene = bool(payload.get('new_scene'))
        if not text and not images:
            return JSONResponse(
                status_code=400,
                content={'code': -1, 'message': '请输入修改内容或附一张图', 'data': None}
            )
        if len(text) > ec.MAX_TEXT_CHARS:
            return JSONResponse(
                status_code=400,
                content={'code': -1,
                         'message': f'文字太长（上限 {ec.MAX_TEXT_CHARS} 字）', 'data': None}
            )
        if images is None:
            images = []
        if not isinstance(images, list) or len(images) > ec.MAX_IMAGES:
            return JSONResponse(
                status_code=400,
                content={'code': -1,
                         'message': f'附图最多 {ec.MAX_IMAGES} 张', 'data': None}
            )
        for i, item in enumerate(images):
            data = str((item or {}).get('data') or '') if isinstance(item, dict) else ''
            if not data.startswith('data:image/'):
                return JSONResponse(
                    status_code=400,
                    content={'code': -1,
                             'message': f'第 {i + 1} 张附图不是图片 data URL', 'data': None}
                )
            if len(data) > ec.MAX_IMAGE_DATAURL_CHARS:
                return JSONResponse(
                    status_code=400,
                    content={'code': -1,
                             'message': f'第 {i + 1} 张附图太大（上限约 8MB）', 'data': None}
                )
        if spec is not None and not isinstance(spec, dict):
            spec = None

        try:
            # 磁盘队列 IO（扫 stale 请求 + base64 解码落盘附件）放线程，
            # 不阻塞事件循环（AGENTS.md 规则 1）
            msg = await asyncio.wait_for(
                asyncio.to_thread(
                    ec.create_request,
                    ec.EDITOR_CHAT_ROOT,
                    location_id=location_id, text=text, images=images,
                    spec=spec, new_scene=new_scene,
                ),
                timeout=EDITOR_CHAT_WRITE_IO_TIMEOUT,
            )
        except ValueError as e:
            return JSONResponse(
                status_code=400,
                content={'code': -1, 'message': str(e), 'data': None}
            )
        except asyncio.TimeoutError:
            return JSONResponse(
                status_code=504,
                content={'code': -1, 'error_code': 'editor_chat_io_timeout',
                         'message': '对话请求落盘超时，请稍后重试', 'data': None}
            )

        asyncio.create_task(ec.process_request(
            ec.EDITOR_CHAT_ROOT, msg['id'], location, auth_token=auth_token))
        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': '对话改建模请求已提交',
                'data': {'id': msg['id'], 'status': 'pending', 'mode': msg['mode']},
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create editor chat request {location_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={'code': -1, 'message': str(e), 'data': None}
        )


@app.get('/api/locations/{location_id}/editor-chat/{rid}')
async def get_location_editor_chat(
    location_id: int,
    rid: str,
    user_id: int = Header(None, alias="X-User-Id"),
):
    """轮询对话改建模请求状态：{status, reply, spec, shot_ts, images[], ...}。

    仅创建者可查；rid 必须是 32 位 hex（防路径穿越），且请求归属本场景。
    """
    try:
        from services.storyboard_spatial import editor_chat as ec

        user_id = _get_user_id_from_header(user_id)
        if not ec.RID_RE.match(rid or ''):
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '请求不存在', 'data': None}
            )
        location = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not location:
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '场景不存在', 'data': None}
            )
        if not owner_user_id_matches(location.user_id, user_id):
            return _asset_not_owner_response('无权限查看此场景的对话改建模请求')

        # 读盘放线程（轮询接口，不阻塞事件循环，AGENTS.md 规则 1）
        msg = await asyncio.wait_for(
            asyncio.to_thread(ec.read_request, ec.EDITOR_CHAT_ROOT, rid),
            timeout=EDITOR_CHAT_READ_IO_TIMEOUT,
        )
        if not msg or msg.get('location_id') != location_id:
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '请求不存在', 'data': None}
            )
        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': 'ok',
                'data': {
                    'id': rid,
                    'status': msg.get('status') or 'pending',
                    'reply': msg.get('reply') or '',
                    'text': msg.get('text') or '',
                    'mode': msg.get('mode') or '',
                    'spec': msg.get('spec'),
                    'shot_ts': msg.get('shot_ts') or '',
                    'created_ts': msg.get('created_ts') or '',
                    'images': [f'/upload/editor_chat/{rid}/{fn}'
                               for fn in (msg.get('images') or [])],
                },
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get editor chat request {rid}: {e}")
        return JSONResponse(
            status_code=500,
            content={'code': -1, 'message': str(e), 'data': None}
        )


@app.post('/api/locations/{location_id}/editor-chat/{rid}/shot')
async def post_location_editor_chat_shot(
    location_id: int,
    rid: str,
    request: Request,
    user_id: int = Header(None, alias="X-User-Id"),
):
    """编辑器视口截图回传：{data: dataURL(png)} → 落盘 shot.png 并记 shot_ts。"""
    try:
        from services.storyboard_spatial import editor_chat as ec

        user_id = _get_user_id_from_header(user_id)
        if not ec.RID_RE.match(rid or ''):
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '请求不存在', 'data': None}
            )
        location = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not location:
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '场景不存在', 'data': None}
            )
        if not owner_user_id_matches(location.user_id, user_id):
            return _asset_not_owner_response('无权限对此场景回传对话改建模截图')

        # 读盘放线程（AGENTS.md 规则 1）
        msg = await asyncio.wait_for(
            asyncio.to_thread(ec.read_message, ec.EDITOR_CHAT_ROOT, rid),
            timeout=EDITOR_CHAT_READ_IO_TIMEOUT,
        )
        if not msg or msg.get('location_id') != location_id:
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '请求不存在', 'data': None}
            )

        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(
                status_code=400,
                content={'code': -1, 'message': '请求体必须是 JSON', 'data': None}
            )
        data = str((payload or {}).get('data') or '') if isinstance(payload, dict) else ''
        # 截图 base64 解码 + 落盘放线程（AGENTS.md 规则 1）
        saved = await asyncio.wait_for(
            asyncio.to_thread(ec.save_shot, ec.EDITOR_CHAT_ROOT, rid, data),
            timeout=EDITOR_CHAT_WRITE_IO_TIMEOUT,
        )
        if not saved:
            return JSONResponse(
                status_code=400,
                content={'code': -1,
                         'message': '截图缺失/非法（需要 data:image/png;base64 且请求存在）',
                         'data': None}
            )
        return JSONResponse(
            status_code=200,
            content={'code': 0, 'message': '截图已保存', 'data': None}
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to save editor chat shot {rid}: {e}")
        return JSONResponse(
            status_code=500,
            content={'code': -1, 'message': str(e), 'data': None}
        )


@app.post('/api/locations/{location_id}/spatial/generate')
async def generate_location_spatial(
    location_id: int,
    request: Request,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """根据场景默认图生成 3D 空间（location_3d_space_design.md §4.6）。

    视觉模型看默认图 + 场景描述生成布景世界；生成逻辑复用效果模式拆分的
    同一套（代码要求 / 附图说明 / 回复提取 / 分解与锚点），落库与拆分上提
    同形态（世界 + 初始副本 + 门位登记），后续拆分按「非空则复用」直接使用。
    请求体（JSON，均可选）：overwrite（已有世界时必须显式 true）、model /
    model_id / vendor_id（未指定时用世界默认对话模型，不支持视觉则回退首选
    VL 模型）。仅创建者可操作。同步等待，整体超时
    LOCATION_WORLD_GEN_TOTAL_TIMEOUT。
    """
    # 3D 空间生成是显式商业请求：未注册 Provider 时统一 403（计划任务 5）。
    from services.storyboard_spatial.provider import get_spatial_provider
    if get_spatial_provider() is None:
        from services.storyboard_spatial.exceptions import StoryboardEnterpriseFeatureRequired as _spatial_exc
        _exc = _spatial_exc()
        return JSONResponse(
            status_code=403,
            content={'success': False, 'error': _exc.message, 'code': _exc.error_code},
        )

    try:
        user_id = _get_user_id_from_header(user_id)
        location = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not location:
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '场景不存在', 'data': None}
            )

        # 验证权限：仅创建者可操作（与 DELETE /spatial 同口径）
        if not owner_user_id_matches(location.user_id, user_id):
            return _asset_not_owner_response('无权限为此场景生成 3D 空间')

        # GLB 唯一权威（§30）：绑定 GLB 3D 环境的场景由网页版编辑器维护，
        # 体块世界生成通道不再使用（先删 3D 空间解绑后才可手动生成）
        from services.storyboard_spatial.env_glbs import env_glb_from_row
        if env_glb_from_row(location):
            return JSONResponse(
                status_code=409,
                content={
                    'code': -1,
                    'error_code': 'env_glb_bound',
                    'message': '场景已绑定 GLB 3D 环境，请在网页版编辑器中维护；'
                               '如需改回体块世界，请先删除场景 3D 空间',
                    'data': None,
                }
            )

        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        # 已有世界：显式动作才覆盖（用户手编过的世界不被一键静默替换）
        if normalize_three_scene_code(location.three_scene_code) and body.get('overwrite') is not True:
            return JSONResponse(
                status_code=409,
                content={
                    'code': -1,
                    'error_code': 'world_exists',
                    'message': '场景已有 3D 空间；覆盖重新生成请在确认后传 overwrite=true',
                    'data': None,
                }
            )
        # 后台自动生成进行中：手动点生成会与任务双跑，提示稍后刷新查看
        if is_auto_generate_world_inflight(location_id):
            return JSONResponse(
                status_code=409,
                content={
                    'code': -1,
                    'error_code': 'world_generating',
                    'message': '3D 空间正在自动生成中，请稍后刷新查看',
                    'data': None,
                }
            )

        def _resolve_model_hint():
            # 请求指定了模型就不查世界默认；世界默认对话模型的回退逻辑内部
            # 会 asyncio.run，只能在 worker 线程里跑
            world_default = None
            if not str(body.get('model') or '').strip():
                world_default = get_default_llm_model(str(user_id), str(location.world_id))
            return build_model_hint(body, world_default)

        model_hint = await asyncio.wait_for(
            asyncio.to_thread(_resolve_model_hint),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )

        try:
            generated = await asyncio.wait_for(
                generate_location_world(
                    location,
                    # 剥掉 Bearer 前缀：LLM 客户端会自行拼 Bearer 调内部用量/熔断端点
                    auth_token=extract_bearer_token(auth_token),
                    model_hint=model_hint,
                ),
                timeout=LOCATION_WORLD_GEN_TOTAL_TIMEOUT,
            )
        except asyncio.TimeoutError:
            return JSONResponse(
                status_code=504,
                content={'code': -1, 'error_code': 'generate_timeout',
                         'message': '生成 3D 空间超时，请稍后重试', 'data': None}
            )
        except LocationWorldGenerateError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={'code': -1, 'error_code': exc.code, 'message': str(exc), 'data': None}
            )

        updated_location = await asyncio.wait_for(
            asyncio.to_thread(
                persist_generated_world, location_id, generated['world_code'], previous=location),
            timeout=ASSET_MUTATION_DB_TIMEOUT,
        )
        # 世界漂移重守卫（覆盖重新生成会把已发布分镜站位重新变成穿模）：
        # 对引用本场景的全部故事板重跑站位碰撞守卫链并落库修复；失败不阻断。
        stage_reguard = None
        try:
            stage_reguard = await asyncio.to_thread(
                reguard_storyboards_for_location_world, location_id)
        except Exception:
            logger.exception(
                "[world-reguard] location=%s 世界重建后重守卫失败", location_id)
        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': '场景 3D 空间已根据默认图生成',
                'data': updated_location,
                # 与世界编辑保存/删除同形：前端据此失效预览/世界重放/鸟瞰缓存
                'world_updated': True,
                'world_warnings': generated['diagnostics'],
                'stage_reguard': stage_reguard,
                'generated': {
                    'model': generated['model'],
                    'attempts': generated['attempts'],
                    'camera_source': generated['camera_source'],
                    'stage_count': generated['stage_count'],
                },
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to generate location spatial {location_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={'code': -1, 'message': str(e), 'data': None}
        )


@app.post('/api/locations/{location_id}/spatial/adjust')
async def adjust_location_spatial_chat(
    location_id: int,
    request: Request,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """对话调整场景布景（移动 / 删除 / 新增 makeStage、makeProp）。

    请求体 JSON：``message``（必填）、``world_code``（可选，编辑器当前未保存
    代码；缺省用库里的世界）、``history``（最近对话，用于「再往左一点」这类
    指代）、``model`` / ``model_id`` / ``vendor_id``（可选，缺省用世界默认
    对话模型）。LLM 只返回经白名单与数值校验的操作列表，**不落库、不改世界
    代码**；前端把操作应用到代码框并重放预览，用户点「保存世界」才经
    PUT /api/locations/{id} 保存。

    仅创建者可操作；未注册 3D 空间 Provider（社区版）时与生成接口同口径 403。
    """
    from services.storyboard_spatial.provider import get_spatial_provider
    if get_spatial_provider() is None:
        from services.storyboard_spatial.exceptions import StoryboardEnterpriseFeatureRequired as _spatial_exc
        _exc = _spatial_exc()
        return JSONResponse(
            status_code=403,
            content={'success': False, 'error': _exc.message, 'code': _exc.error_code},
        )

    try:
        user_id = _get_user_id_from_header(user_id)
        location = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not location:
            return JSONResponse(
                status_code=404,
                content={'success': False, 'code': -1, 'message': '场景不存在', 'data': None}
            )
        if not owner_user_id_matches(location.user_id, user_id):
            return _asset_not_owner_response('无权限调整此场景的 3D 空间')

        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}

        message = str(body.get('message') or '').strip()
        if not message:
            return JSONResponse(
                status_code=400,
                content={'success': False, 'error': '调整指令不能为空'},
            )

        submitted_code = body.get('world_code')
        if isinstance(submitted_code, str) and submitted_code.strip():
            if len(submitted_code) > LOCATION_WORLD_ADJUST_MAX_CODE_CHARS:
                return JSONResponse(
                    status_code=413,
                    content={'success': False, 'error': '当前世界代码过大，无法对话调整'},
                )
            world_code = submitted_code
        else:
            world_code = location.three_scene_code or ''
        if not normalize_three_scene_code(world_code):
            return JSONResponse(
                status_code=400,
                content={'success': False, 'error': '当前还没有 3D 空间，请先生成或手写布景后再调整'},
            )

        def _resolve_model():
            requested_model = str(body.get('model') or '').strip()
            if requested_model:
                model_id = body.get('model_id')
                vendor_id = body.get('vendor_id')
                if model_id not in (None, ''):
                    numeric_id, numeric_vendor = normalize_model_selection_refs(model_id, vendor_id)
                    return requested_model, numeric_vendor, numeric_id
                return requested_model, vendor_id, model_id
            # get_default_llm_model 的回退分支内部会 asyncio.run，必须放线程池
            default = get_default_llm_model(str(user_id), str(location.world_id)) or {}
            default_model = str(default.get('model') or default.get('name') or '').strip()
            default_model_id = default.get('model_id')
            default_vendor_id = default.get('vendor_id')
            if default_model_id not in (None, ''):
                numeric_id, resolved_vendor = normalize_model_selection_refs(
                    default_model_id, default_vendor_id)
                return default_model, resolved_vendor, numeric_id
            return default_model, default_vendor_id, None

        try:
            model, vendor_id, model_id = await asyncio.wait_for(
                asyncio.to_thread(_resolve_model),
                timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
            )
        except Exception:
            logger.exception("解析场景布景对话模型失败 location=%s", location_id)
            return JSONResponse(
                status_code=400,
                content={'success': False, 'error': '对话模型配置无效，请检查世界默认模型'},
            )
        if not model:
            return JSONResponse(
                status_code=400,
                content={'success': False, 'error': '未配置对话模型，请先在世界设置中选择默认对话模型'},
            )

        try:
            result = await asyncio.wait_for(
                parse_world_adjust_instruction(
                    message,
                    world_code,
                    history=body.get('history'),
                    model=model,
                    vendor_id=vendor_id,
                    model_id=model_id,
                    auth_token=extract_bearer_token(auth_token),
                ),
                timeout=LOCATION_WORLD_ADJUST_TOTAL_TIMEOUT,
            )
        except asyncio.TimeoutError:
            return JSONResponse(
                status_code=504,
                content={'success': False, 'error': '对话调整超时，请重试或改为手动编辑'},
            )

        return JSONResponse(
            status_code=200 if result.get('success') else 502,
            content=result,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to adjust location spatial {location_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={'success': False, 'code': -1, 'message': str(e), 'data': None}
        )


@app.patch('/api/locations/{location_id}')
async def patch_location_json(
    location_id: int,
    request: LocationJsonUpdateRequest,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """JSON 更新场景（资产库用）。仅创建者可改。"""
    try:
        user_id = _get_user_id_from_header(user_id)
        location = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not location:
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '场景不存在', 'data': None}
            )
        await asyncio.wait_for(
            asyncio.to_thread(_ensure_world_access, int(location.world_id), user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not owner_user_id_matches(location.user_id, user_id):
            return _asset_not_owner_response('无权限修改此场景')
        update_fields = request.model_dump(exclude_unset=True)
        parent_name = update_fields.pop('parent_name', None)
        if parent_name:
            parent = await asyncio.wait_for(
                asyncio.to_thread(LocationModel.get_by_name, int(location.world_id), str(parent_name).strip()),
                timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
            )
            if parent and int(parent.id) != int(location_id):
                update_fields['parent_id'] = int(parent.id)
            elif 'parent_id' not in update_fields:
                update_fields['parent_id'] = None
        elif 'parent_name' in request.model_dump(exclude_unset=True) and not parent_name:
            update_fields['parent_id'] = None
        if 'name' in update_fields and update_fields['name'] is not None:
            update_fields['name'] = update_fields['name'].strip()
            if not update_fields['name']:
                return JSONResponse(
                    status_code=400,
                    content={'code': -1, 'message': '场景名称不能为空', 'data': None}
                )
        if not update_fields:
            return JSONResponse(
                status_code=400,
                content={'code': -1, 'message': '没有可更新的字段', 'data': None}
            )
        await asyncio.wait_for(
            asyncio.to_thread(LocationModel.update, location_id, **update_fields),
            timeout=ASSET_MUTATION_DB_TIMEOUT,
        )
        updated = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        # 「生成完场景」同步出 3D 空间：配图字段落库且世界为空时后台自动生成
        # （fire-and-forget，不阻塞保存；失败可手动重试，见 §4.6 自动挂接）。
        # 自动生成是商业能力：门面 _delegate 未注册 Provider（社区版/旧商业包）
        # 时同步抛 enterprise_only，会打挂本保存接口——先判能力再挂接
        # （2026-12-09 审查，与 api/script_writer.py 场景入库同款 gate）。
        if {'reference_image', 'reference_images'} & set(update_fields):
            from services.storyboard_spatial.provider import get_spatial_provider as _spatial_provider
            if _spatial_provider() is not None:
                schedule_auto_generate_world(
                    location_id,
                    auth_token=auth_token,
                    resolve_world_default=get_default_llm_model,
                )
            # 场景顶视图预生成（2026-12-07）：默认照片换了，旧顶视图即失效，
            # 这里 fire-and-forget 重做一张；生图前兜底由 ensure 端点与注入侧自愈覆盖。
            # 顶视图入口是读/触发型门面（无 Provider 时返回 disabled），无需 gate。
            schedule_auto_generate_photo_top_view(location_id, auth_token=auth_token)
            # 场景宽幅环境图预生成（与顶视图并列）：同为读/触发型门面，无 Provider 安全跳过。
            schedule_auto_generate_scene_wide(location_id, auth_token=auth_token)
        return JSONResponse(
            status_code=200,
            content={'code': 0, 'message': '更新成功', 'data': updated.to_dict() if updated else None}
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to patch location {location_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={'code': -1, 'message': str(e), 'data': None}
        )


@app.post('/api/locations')
async def create_location(
    world_id: int = Form(..., description="世界ID"),
    name: str = Form(..., description="场景名称"),
    parent_id: Optional[int] = Form(None, description="父场景ID，为空表示顶层场景"),
    description: Optional[str] = Form(None, description="场景描述"),
    reference_image: Optional[UploadFile] = File(None, description="参考图"),
    reference_images_labels: Optional[str] = Form(None, description="多参考图标签，JSON数组"),
    reference_images_angles: Optional[str] = Form(None, description="多参考图角度，JSON数组，如['front','back','left','right','custom']"),
    reference_images_files: Optional[Any] = File(None, description="多参考图文件列表"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    创建场景
    支持嵌套场景：通过 parent_id 指定父场景，为 null 表示顶层场景
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)

        # 世界归属校验：与角色/道具 create 家族一致，防跨租户注入场景记录
        await asyncio.wait_for(
            asyncio.to_thread(_ensure_world_access, world_id, user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )

        if not name or not name.strip():
            return JSONResponse(
                status_code=400,
                content={
                    'code': -1,
                    'message': '场景名称不能为空',
                    'data': None
                }
            )

        labels = _reference_image_labels(reference_images_labels)

        # 验证图片文件大小
        is_valid, error_msg = await _validate_image_size(reference_image)
        if not is_valid:
            return JSONResponse(
                status_code=400,
                content={
                    'code': -1,
                    'message': error_msg,
                    'data': None
                }
            )

        # 处理图片上传
        image_path = None
        if reference_image and reference_image.filename:
            image_path = await asyncio.to_thread(
                _save_asset_reference_image, reference_image, "location", "pic",
            )

        # 处理多角度参考图上传
        reference_images_list = []
        if reference_images_files:
            angles = []
            if reference_images_angles:
                try:
                    angles = json.loads(reference_images_angles)
                except:
                    angles = []
            if not isinstance(angles, list):
                angles = []
            # 确保 reference_images_files 是列表
            files_list = reference_images_files if isinstance(reference_images_files, list) else [reference_images_files] if reference_images_files else []

            for idx, img_file in enumerate(files_list):
                if not img_file or not img_file.filename:
                    continue
                is_valid, error_msg = await _validate_image_size(img_file)
                if not is_valid:
                    continue
                url = await asyncio.to_thread(
                    _save_asset_reference_image, img_file, "location", "pic",
                )
                angle = angles[idx] if idx < len(angles) else 'front'
                reference_images_list.append({
                    'id': str(uuid.uuid4()),
                    'label': labels[idx] if idx < len(labels) else angle,
                    'angle': angle,
                    'url': url
                })

        # 如果主图没有上传但有参考图，用第一张参考图作为主图
        if not image_path and reference_images_list:
            image_path = reference_images_list[0]['url']

        location_id = await asyncio.to_thread(
            LocationModel.create,
            world_id=world_id,
            name=name.strip(),
            user_id=user_id,
            parent_id=parent_id,
            description=description.strip() if description else None,
            reference_image=image_path,
            reference_images=reference_images_list if reference_images_list else None
        )

        location = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )

        # 「生成完场景」同步出 3D 空间：创建即带默认图且世界为空时后台自动生成
        # （fire-and-forget，不阻塞创建；失败可手动重试，见 §4.6 自动挂接）。
        # 自动生成是商业能力：门面 _delegate 未注册 Provider（社区版/旧商业包）
        # 时同步抛 enterprise_only，会打挂本创建接口——先判能力再挂接
        # （2026-12-09 审查，与 api/script_writer.py 场景入库同款 gate）。
        if image_path:
            from services.storyboard_spatial.provider import get_spatial_provider as _spatial_provider
            if _spatial_provider() is not None:
                schedule_auto_generate_world(
                    location_id,
                    auth_token=auth_token,
                    resolve_world_default=get_default_llm_model,
                )
            # 场景顶视图预生成（2026-12-07）：创建即带默认图时同步补一张顶视图。
            # 顶视图入口是读/触发型门面（无 Provider 时返回 disabled），无需 gate。
            schedule_auto_generate_photo_top_view(location_id, auth_token=auth_token)
            # 场景宽幅环境图预生成（与顶视图并列）：同为读/触发型门面，无 Provider 安全跳过。
            schedule_auto_generate_scene_wide(location_id, auth_token=auth_token)

        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': '创建成功',
                'data': location.to_dict() if location else None
            }
        )
    except UploadValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create location: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.put('/api/locations/{location_id}')

async def update_location(
    location_id: int,
    name: Optional[str] = Form(None, description="场景名称"),
    parent_id: Optional[int] = Form(None, description="父场景ID"),
    description: Optional[str] = Form(None, description="场景描述"),
    three_scene_code: Optional[str] = Form(None, description="3D 布景世界代码（场景 3D 编辑器保存）"),
    reference_image: Optional[UploadFile] = File(None, description="参考图"),
    reference_images_labels: Optional[str] = Form(None, description="多参考图标签，JSON数组"),
    reference_images_angles: Optional[str] = Form(None, description="多参考图角度，JSON数组"),
    reference_images_files: Optional[Any] = File(None, description="多参考图文件列表"),
    reference_images_existing_urls: Optional[str] = Form(None, description="多参考图现有URL列表，JSON数组，用于删除已移除的图片"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    更新场景信息（名称/父场景/描述/参考图）。

    three_scene_code 世界代码保存通道已退役（GLB 唯一权威改造 §30）：
    3D 空间一律走 POST /api/locations/{id}/scene-asset（GLB + 双锚点），
    删除 3D 空间走 DELETE /api/locations/{id}/spatial。本端点收到非空
    three_scene_code 直接 400 拒绝（防止旧客户端写出第二权威）；
    传空/缺省 = 忽略（不再触发「清空 = 删除 3D 空间」旧语义）。
    """
    try:
        user_id = _get_user_id_from_header(user_id)

        # 检查场景是否存在
        location = LocationModel.get_by_id(location_id)
        if not location:
            return JSONResponse(
                status_code=404,
                content={
                    'code': -1,
                    'message': '场景不存在',
                    'data': None
                }
            )

        # 属主校验：与 patch_location_json / DELETE / reference-images 家族一致，仅创建者可改
        if not owner_user_id_matches(location.user_id, user_id):
            return _asset_not_owner_response('无权限修改此场景')

        # 准备更新数据
        update_data = {}

        if name is not None and name.strip():
            update_data['name'] = name.strip()

        if parent_id is not None:
            update_data['parent_id'] = parent_id

        if description is not None:
            update_data['description'] = description.strip() if description else None

        # 3D 世界代码保存通道已退役（GLB 唯一权威改造 §30）：编辑器保存一律
        # 走 POST /api/locations/{id}/scene-asset（GLB + 双锚点）。旧客户端
        # 仍传非空世界代码时显式拒绝，防止写出第二权威；传空/纯空白 = 忽略
        # （旧「清空 = 删除 3D 空间」语义迁移到 DELETE /api/locations/{id}/spatial）。
        if three_scene_code is not None and unify_code_newlines(three_scene_code):
            return JSONResponse(
                status_code=400,
                content={
                    'code': -1,
                    'error_code': 'world_code_channel_retired',
                    'message': '3D 世界代码保存通道已退役：场景 3D 空间请通过 '
                               'POST /api/locations/{id}/scene-asset 保存'
                               '（GLB + 双锚点，网页编辑器保存按钮已自动走该通道）；'
                               '删除 3D 空间请用 DELETE /api/locations/{id}/spatial',
                    'data': None,
                }
            )
        
        # 验证图片文件大小
        is_valid, error_msg = await _validate_image_size(reference_image)
        if not is_valid:
            return JSONResponse(
                status_code=400,
                content={
                    'code': -1,
                    'message': error_msg,
                    'data': None
                }
            )
        
        # 处理图片上传
        if reference_image and reference_image.filename:
            file_ext = os.path.splitext(reference_image.filename)[1]
            filename = f"location_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}{file_ext}"

            loc_upload_dir = os.path.join(upload_dir, "location", "pic")
            os.makedirs(loc_upload_dir, exist_ok=True)

            file_path = os.path.join(loc_upload_dir, filename)
            with open(file_path, "wb") as f:
                content = await reference_image.read()
                f.write(content)

            # 图片落盘归一化（统一入口）：tif/tiff 转 PNG、jfif 重命名为 jpg（浏览器/CDN 均不认非常见扩展名）
            file_path = await asyncio.to_thread(normalize_uploaded_image_file, file_path)
            filename = os.path.basename(file_path)
            update_data['reference_image'] = f"{SERVER_HOST}/upload/location/pic/{filename}"

        # 处理多角度参考图上传
        if reference_images_files:
            labels = []
            angles = []
            if reference_images_labels:
                try:
                    labels = json.loads(reference_images_labels)
                except:
                    labels = []
            if reference_images_angles:
                try:
                    angles = json.loads(reference_images_angles)
                except:
                    angles = []
            if not isinstance(labels, list):
                labels = []
            if not isinstance(angles, list):
                angles = []
            # 确保 reference_images_files 是列表
            files_list = reference_images_files if isinstance(reference_images_files, list) else [reference_images_files] if reference_images_files else []
            reference_images_list = []
            for idx, img_file in enumerate(files_list):
                if not img_file or not img_file.filename:
                    continue
                is_valid, error_msg = await _validate_image_size(img_file)
                if not is_valid:
                    continue
                file_ext = os.path.splitext(img_file.filename)[1]
                filename = f"location_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}{file_ext}"
                loc_upload_dir = os.path.join(upload_dir, "location", "pic")
                os.makedirs(loc_upload_dir, exist_ok=True)
                file_path = os.path.join(loc_upload_dir, filename)
                with open(file_path, "wb") as f:
                    content = await img_file.read()
                    f.write(content)
                # 图片落盘归一化（统一入口）：tif/tiff 转 PNG、jfif 重命名为 jpg（浏览器/CDN 均不认非常见扩展名）
                file_path = await asyncio.to_thread(normalize_uploaded_image_file, file_path)
                filename = os.path.basename(file_path)
                url = f"{SERVER_HOST}/upload/location/pic/{filename}"
                angle = angles[idx] if idx < len(angles) else 'front'
                reference_images_list.append({
                    'id': str(uuid.uuid4()),
                    'label': labels[idx] if idx < len(labels) else angle,
                    'angle': angle,
                    'url': url
                })

            # 获取已有参考图
            existing = LocationModel.get_by_id(location_id)
            existing_images = []
            if existing and existing.reference_images:
                if isinstance(existing.reference_images, str):
                    try:
                        existing_images = json.loads(existing.reference_images)
                    except:
                        existing_images = []
                elif isinstance(existing.reference_images, list):
                    existing_images = existing.reference_images

            # 处理参考图列表更新（支持删除）
            if reference_images_existing_urls is not None:
                # 用户提供了要保留的图片URL列表，过滤已有图片
                try:
                    keep_urls = json.loads(reference_images_existing_urls) if reference_images_existing_urls else []
                except:
                    keep_urls = []
                if isinstance(keep_urls, list):
                    existing_images = [img for img in existing_images if img.get('url') in keep_urls]

            if reference_images_list:
                # 合并新上传的图片
                update_data['reference_images'] = existing_images + reference_images_list
                # 如果主图没有上传且之前也没有主图，用第一张参考图
                if not (reference_image and reference_image.filename) and not (existing and existing.reference_image):
                    update_data['reference_image'] = reference_images_list[0]['url']
            elif reference_images_existing_urls is not None:
                # 没有新文件上传，但用户修改了保留的图片列表
                update_data['reference_images'] = existing_images

        # 更新场景
        if update_data:
            LocationModel.update(location_id, **update_data)
        
        # 获取更新后的场景
        updated_location = LocationModel.get_by_id(location_id)

        response = {
            'code': 0,
            'message': '更新成功',
            'data': updated_location.to_dict() if updated_location else None
        }
        # 世界保存重守卫已随 PUT 世界通道退役（§30）：GLB 场景没有体块世界，
        # 遮挡/站位由前端 GLB 通道承载；体块世界的生成/重建通道
        # （/spatial/generate）自带重守卫。
        return JSONResponse(
            status_code=200,
            content=response
        )
    except Exception as e:
        logger.error(f"Failed to update location: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.delete('/api/locations/{location_id}')
async def delete_location(
    location_id: int,
    also_delete_staging: bool = Query(False, description="同时删除当前用户暂存区同名场景"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    删除场景。子场景 parent_id 由外键 SET NULL 升为顶级。
    """
    try:
        user_id = _get_user_id_from_header(user_id)

        # 获取场景信息
        location = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not location:
            return JSONResponse(
                status_code=404,
                content={
                    'code': -1,
                    'message': '场景不存在',
                    'data': None
                }
            )

        # 验证权限：仅创建者可删
        if not owner_user_id_matches(location.user_id, user_id):
            return _asset_not_owner_response('无权限删除此场景')

        staging_name = location.name
        world_id = location.world_id
        await asyncio.wait_for(
            asyncio.to_thread(LocationModel.delete, location_id),
            timeout=ASSET_MUTATION_DB_TIMEOUT,
        )
        staging_deleted = await _maybe_delete_staging_asset(
            also_delete_staging, ASSET_TYPE_LOCATIONS, staging_name, user_id, world_id
        )

        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': '删除成功',
                'data': {'staging_deleted': staging_deleted}
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete location: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


# ========== 角色参考图管理接口 ==========

@app.post('/api/characters/{character_id}/reference-images')
async def add_character_reference_images(
    character_id: int,
    reference_images_labels: str = Form(..., description="参考图标签，JSON数组，如['晚礼服','运动装']"),
    reference_images_files: List[UploadFile] = File(..., description="参考图文件列表"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    为角色添加多张参考图
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        character = CharacterModel.get_by_id(character_id)
        if not character:
            return JSONResponse(status_code=404, content={'code': -1, 'message': '角色不存在', 'data': None})
        # 属主校验：参考图是资产核心数据，仅创建者可增删（防止登录用户篡改他人角色）
        if character.user_id != user_id:
            return JSONResponse(status_code=403, content={'code': -1, 'message': '无权操作该角色的参考图', 'data': None})

        labels = []
        try:
            labels = json.loads(reference_images_labels)
        except:
            labels = []
        if not isinstance(labels, list):
            labels = []

        reference_images_list = []
        for idx in range(len(reference_images_files)):
            img_file = reference_images_files[idx]
            if not img_file or not img_file.filename:
                continue
            is_valid, error_msg = await _validate_image_size(img_file)
            if not is_valid:
                continue
            file_ext = os.path.splitext(img_file.filename)[1]
            filename = f"character_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}{file_ext}"
            char_upload_dir = os.path.join(upload_dir, "character", "pic")
            os.makedirs(char_upload_dir, exist_ok=True)
            file_path = os.path.join(char_upload_dir, filename)
            with open(file_path, "wb") as f:
                content = await img_file.read()
                f.write(content)
            # 图片落盘归一化（统一入口）：tif/tiff 转 PNG、jfif 重命名为 jpg（浏览器/CDN 均不认非常见扩展名）
            file_path = await asyncio.to_thread(normalize_uploaded_image_file, file_path)
            filename = os.path.basename(file_path)
            url = f"{SERVER_HOST}/upload/character/pic/{filename}"
            reference_images_list.append({
                'id': str(uuid.uuid4()),
                'label': labels[idx] if idx < len(labels) else f'服装{idx+1}',
                'url': url
            })

        if not reference_images_list:
            return JSONResponse(status_code=400, content={'code': -1, 'message': '没有有效的图片', 'data': None})

        # 合并到已有参考图
        existing_images = []
        if character.reference_images:
            if isinstance(character.reference_images, str):
                try:
                    existing_images = json.loads(character.reference_images)
                except:
                    existing_images = []
            elif isinstance(character.reference_images, list):
                existing_images = character.reference_images

        merged_images = existing_images + reference_images_list
        CharacterModel.update(character_id, reference_images=merged_images)
        schedule_anchor_refresh(character_id, reason='reference_images_add')

        updated_character = CharacterModel.get_by_id(character_id)
        return JSONResponse(status_code=200, content={
            'code': 0,
            'message': '添加成功',
            'data': updated_character.to_dict() if updated_character else None
        })
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to add character reference images: {e}")
        return JSONResponse(status_code=500, content={'code': -1, 'message': str(e), 'data': None})


@app.delete('/api/characters/{character_id}/reference-images/{image_id}')
async def delete_character_reference_image(
    character_id: int,
    image_id: str,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    删除角色的指定参考图
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        character = CharacterModel.get_by_id(character_id)
        if not character:
            return JSONResponse(status_code=404, content={'code': -1, 'message': '角色不存在', 'data': None})
        # 属主校验：仅创建者可删参考图（防止登录用户篡改他人角色）
        if character.user_id != user_id:
            return JSONResponse(status_code=403, content={'code': -1, 'message': '无权操作该角色的参考图', 'data': None})

        existing_images = []
        if character.reference_images:
            if isinstance(character.reference_images, str):
                try:
                    existing_images = json.loads(character.reference_images)
                except:
                    existing_images = []
            elif isinstance(character.reference_images, list):
                existing_images = character.reference_images

        # 按 image_id 查找要删除的图片
        delete_idx = -1
        deleted_url = None
        for i, img in enumerate(existing_images):
            if img.get('id') == image_id:
                delete_idx = i
                deleted_url = img.get('url')
                break

        if delete_idx == -1:
            return JSONResponse(status_code=404, content={'code': -1, 'message': '图片不存在', 'data': None})

        existing_images.pop(delete_idx)

        update_fields = {'reference_images': existing_images if existing_images else None}

        # 如果删除的是原主图（deleted_url == reference_image），更新主图
        if deleted_url and character.reference_image and deleted_url == character.reference_image:
            if existing_images:
                update_fields['reference_image'] = existing_images[0]['url']
            else:
                update_fields['reference_image'] = None

        CharacterModel.update(character_id, **update_fields)
        schedule_anchor_refresh(character_id, reason='reference_images_delete')

        updated_character = CharacterModel.get_by_id(character_id)
        return JSONResponse(status_code=200, content={
            'code': 0,
            'message': '删除成功',
            'data': updated_character.to_dict() if updated_character else None
        })
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete character reference image: {e}")
        return JSONResponse(status_code=500, content={'code': -1, 'message': str(e), 'data': None})


# ========== 场景参考图管理接口 ==========

@app.post('/api/locations/{location_id}/reference-images')
async def add_location_reference_images(
    location_id: int,
    reference_images_labels: str = Form(..., description="参考图标签，JSON数组，如['正面','背面']"),
    reference_images_angles: str = Form('[]', description="参考图角度，JSON数组，如['front','back','left','right','custom']"),
    reference_images_files: List[UploadFile] = File(..., description="参考图文件列表"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    为场景添加多张参考图
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        location = LocationModel.get_by_id(location_id)
        if not location:
            return JSONResponse(status_code=404, content={'code': -1, 'message': '场景不存在', 'data': None})
        # 属主校验：参考图是资产核心数据，仅创建者可增删（防止登录用户篡改他人场景）
        if location.user_id != user_id:
            return JSONResponse(status_code=403, content={'code': -1, 'message': '无权操作该场景的参考图', 'data': None})

        labels = []
        angles = []
        try:
            labels = json.loads(reference_images_labels)
        except:
            labels = []
        try:
            angles = json.loads(reference_images_angles)
        except:
            angles = []
        if not isinstance(labels, list):
            labels = []
        if not isinstance(angles, list):
            angles = []

        reference_images_list = []
        for idx in range(len(reference_images_files)):
            img_file = reference_images_files[idx]
            if not img_file or not img_file.filename:
                continue
            is_valid, error_msg = await _validate_image_size(img_file)
            if not is_valid:
                continue
            file_ext = os.path.splitext(img_file.filename)[1]
            filename = f"location_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}{file_ext}"
            loc_upload_dir = os.path.join(upload_dir, "location", "pic")
            os.makedirs(loc_upload_dir, exist_ok=True)
            file_path = os.path.join(loc_upload_dir, filename)
            with open(file_path, "wb") as f:
                content = await img_file.read()
                f.write(content)
            # 图片落盘归一化（统一入口）：tif/tiff 转 PNG、jfif 重命名为 jpg（浏览器/CDN 均不认非常见扩展名）
            file_path = await asyncio.to_thread(normalize_uploaded_image_file, file_path)
            filename = os.path.basename(file_path)
            url = f"{SERVER_HOST}/upload/location/pic/{filename}"
            angle = angles[idx] if idx < len(angles) else 'front'
            reference_images_list.append({
                'id': str(uuid.uuid4()),
                'label': labels[idx] if idx < len(labels) else angle,
                'angle': angle,
                'url': url
            })

        if not reference_images_list:
            return JSONResponse(status_code=400, content={'code': -1, 'message': '没有有效的图片', 'data': None})

        # 合并到已有参考图
        existing_images = []
        if location.reference_images:
            if isinstance(location.reference_images, str):
                try:
                    existing_images = json.loads(location.reference_images)
                except:
                    existing_images = []
            elif isinstance(location.reference_images, list):
                existing_images = location.reference_images

        merged_images = existing_images + reference_images_list
        LocationModel.update(location_id, reference_images=merged_images)

        updated_location = LocationModel.get_by_id(location_id)
        return JSONResponse(status_code=200, content={
            'code': 0,
            'message': '添加成功',
            'data': updated_location.to_dict() if updated_location else None
        })
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to add location reference images: {e}")
        return JSONResponse(status_code=500, content={'code': -1, 'message': str(e), 'data': None})


@app.delete('/api/locations/{location_id}/reference-images/{image_id}')
async def delete_location_reference_image(
    location_id: int,
    image_id: str,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    删除场景的指定参考图
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        location = LocationModel.get_by_id(location_id)
        if not location:
            return JSONResponse(status_code=404, content={'code': -1, 'message': '场景不存在', 'data': None})
        # 属主校验：仅创建者可删参考图（防止登录用户篡改他人场景）
        if location.user_id != user_id:
            return JSONResponse(status_code=403, content={'code': -1, 'message': '无权操作该场景的参考图', 'data': None})

        existing_images = []
        if location.reference_images:
            if isinstance(location.reference_images, str):
                try:
                    existing_images = json.loads(location.reference_images)
                except:
                    existing_images = []
            elif isinstance(location.reference_images, list):
                existing_images = location.reference_images

        # 按 image_id 查找要删除的图片
        delete_idx = -1
        deleted_url = None
        for i, img in enumerate(existing_images):
            if img.get('id') == image_id:
                delete_idx = i
                deleted_url = img.get('url')
                break

        if delete_idx == -1:
            return JSONResponse(status_code=404, content={'code': -1, 'message': '图片不存在', 'data': None})

        existing_images.pop(delete_idx)

        update_fields = {'reference_images': existing_images if existing_images else None}

        # 如果删除的是原主图（deleted_url == reference_image），更新主图
        if deleted_url and location.reference_image and deleted_url == location.reference_image:
            if existing_images:
                update_fields['reference_image'] = existing_images[0]['url']
            else:
                update_fields['reference_image'] = None

        LocationModel.update(location_id, **update_fields)

        updated_location = LocationModel.get_by_id(location_id)
        return JSONResponse(status_code=200, content={
            'code': 0,
            'message': '删除成功',
            'data': updated_location.to_dict() if updated_location else None
        })
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete location reference image: {e}")
        return JSONResponse(status_code=500, content={'code': -1, 'message': str(e), 'data': None})


# ========== 道具相关接口 ==========

@app.get('/api/props')
async def get_props(
    world_id: int = Query(..., description="世界ID"),
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(100, ge=1, le=ASSET_LIST_MAX_PAGE_SIZE, description="每页数量"),
    keyword: Optional[str] = Query(None, description="搜索关键词"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    获取道具列表
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        # 世界属主/协作者校验：列表此前无任何 gate，任何整数 world_id 均可读
        await asyncio.wait_for(
            asyncio.to_thread(_ensure_world_access, world_id, user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        logger.info(f"Getting props list - world_id: {world_id}, page: {page}, page_size: {page_size}, keyword: {keyword}")
        
        result = await asyncio.wait_for(
            asyncio.to_thread(
                PropsModel.list_by_world,
                world_id=world_id,
                page=page,
                page_size=page_size,
                keyword=keyword
            ),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT
        )
        
        logger.info(f"Props query result - total: {result.get('total', 0)}, data count: {len(result.get('data', []))}")
        
        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': 'success',
                'data': result
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get props: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.get('/api/props/{props_id}')
async def get_props_by_id(
    props_id: int,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    获取单个道具详情
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)
        logger.info(f"Getting props detail - props_id: {props_id}")
        
        props = await asyncio.wait_for(
            asyncio.to_thread(PropsModel.get_by_id, props_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        
        if not props:
            return JSONResponse(
                status_code=404,
                content={
                    'code': -1,
                    'message': '道具不存在',
                    'data': None
                }
            )
        await asyncio.wait_for(
            asyncio.to_thread(_ensure_world_access, int(props.world_id), user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        payload = await asyncio.wait_for(
            asyncio.to_thread(attach_usage, ASSET_TYPE_PROPS, props.to_dict(), str(user_id)),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        
        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': 'success',
                'data': payload
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get props detail: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.patch('/api/props/{props_id}')
async def patch_props_json(
    props_id: int,
    request: PropsJsonUpdateRequest,
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """JSON 更新道具（资产库用）。仅创建者可改。"""
    try:
        user_id = _get_user_id_from_header(user_id)
        props = await asyncio.wait_for(
            asyncio.to_thread(PropsModel.get_by_id, props_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not props:
            return JSONResponse(
                status_code=404,
                content={'code': -1, 'message': '道具不存在', 'data': None}
            )
        await asyncio.wait_for(
            asyncio.to_thread(_ensure_world_access, int(props.world_id), user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not owner_user_id_matches(props.user_id, user_id):
            return _asset_not_owner_response('无权限修改此道具')
        dumped = request.model_dump(exclude_unset=True)
        if 'name' in dumped and dumped['name'] is not None:
            dumped['name'] = dumped['name'].strip()
            if not dumped['name']:
                return JSONResponse(
                    status_code=400,
                    content={'code': -1, 'message': '道具名称不能为空', 'data': None}
                )
        if not dumped:
            return JSONResponse(
                status_code=400,
                content={'code': -1, 'message': '没有可更新的字段', 'data': None}
            )
        await asyncio.wait_for(
            asyncio.to_thread(PropsModel.update, props_id, **dumped),
            timeout=ASSET_MUTATION_DB_TIMEOUT,
        )
        updated = await asyncio.wait_for(
            asyncio.to_thread(PropsModel.get_by_id, props_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        return JSONResponse(
            status_code=200,
            content={'code': 0, 'message': '更新成功', 'data': updated.to_dict() if updated else None}
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to patch props {props_id}: {e}")
        return JSONResponse(
            status_code=500,
            content={'code': -1, 'message': str(e), 'data': None}
        )


@app.post('/api/props')
async def create_props(
    world_id: int = Form(..., description="世界ID"),
    name: str = Form(..., description="道具名称"),
    content: Optional[str] = Form(None, description="道具描述"),
    other_info: Optional[str] = Form(None, description="其他信息"),
    reference_image: Optional[UploadFile] = File(None, description="参考图"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    创建道具
    """
    try:
        user_id = await resolve_authenticated_user_id(auth_token, user_id)

        # 世界归属校验：与角色/场景 create 家族一致，防跨租户注入道具记录
        await asyncio.wait_for(
            asyncio.to_thread(_ensure_world_access, world_id, user_id, Action.VIEW),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )

        if not name or not name.strip():
            return JSONResponse(
                status_code=400,
                content={
                    'code': -1,
                    'message': '道具名称不能为空',
                    'data': None
                }
            )
        
        # 验证图片文件大小
        is_valid, error_msg = await _validate_image_size(reference_image)
        if not is_valid:
            return JSONResponse(
                status_code=400,
                content={
                    'code': -1,
                    'message': error_msg,
                    'data': None
                }
            )
        
        # 处理图片上传
        image_path = None
        if reference_image and reference_image.filename:
            image_path = await asyncio.to_thread(
                _save_asset_reference_image, reference_image, "props",
            )

        props_id = await asyncio.to_thread(
            PropsModel.create,
            world_id=world_id,
            name=name.strip(),
            user_id=user_id,
            content=content.strip() if content else None,
            other_info=other_info.strip() if other_info else None,
            reference_image=image_path
        )

        props = await asyncio.to_thread(PropsModel.get_by_id, props_id)

        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': '创建成功',
                'data': props.to_dict() if props else None
            }
        )
    except UploadValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create props: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.put('/api/props/{props_id}')
async def update_props(
    props_id: int,
    name: Optional[str] = Form(None, description="道具名称"),
    content: Optional[str] = Form(None, description="道具描述"),
    other_info: Optional[str] = Form(None, description="其他信息"),
    reference_image: Optional[UploadFile] = File(None, description="参考图"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    更新道具
    """
    try:
        user_id = _get_user_id_from_header(user_id)
        
        # 获取道具信息
        props = PropsModel.get_by_id(props_id)
        if not props:
            return JSONResponse(
                status_code=404,
                content={
                    'code': -1,
                    'message': '道具不存在',
                    'data': None
                }
            )
        
        # 验证权限
        if props.user_id != user_id:
            return JSONResponse(
                status_code=403,
                content={
                    'code': -1,
                    'message': '无权限修改此道具',
                    'data': None
                }
            )
        
        # 验证图片文件大小
        is_valid, error_msg = await _validate_image_size(reference_image)
        if not is_valid:
            return JSONResponse(
                status_code=400,
                content={
                    'code': -1,
                    'message': error_msg,
                    'data': None
                }
            )
        
        # 处理图片上传
        image_path = props.reference_image
        if reference_image and reference_image.filename:
            file_ext = os.path.splitext(reference_image.filename)[1]
            filename = f"props_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}{file_ext}"
            
            props_upload_dir = os.path.join(upload_dir, "props")
            os.makedirs(props_upload_dir, exist_ok=True)
            
            file_path = os.path.join(props_upload_dir, filename)
            with open(file_path, "wb") as f:
                content_data = await reference_image.read()
                f.write(content_data)
            
            # 图片落盘归一化（统一入口）：tif/tiff 转 PNG、jfif 重命名为 jpg（浏览器/CDN 均不认非常见扩展名）
            file_path = await asyncio.to_thread(normalize_uploaded_image_file, file_path)
            filename = os.path.basename(file_path)
            image_path = f"{SERVER_HOST}/upload/props/{filename}"
        
        # 更新道具
        PropsModel.update(
            props_id=props_id,
            name=name.strip() if name else props.name,
            content=content.strip() if content else props.content,
            other_info=other_info.strip() if other_info else props.other_info,
            reference_image=image_path
        )
        
        # 获取更新后的道具
        updated_props = PropsModel.get_by_id(props_id)
        
        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': '更新成功',
                'data': updated_props.to_dict() if updated_props else None
            }
        )
    except Exception as e:
        logger.error(f"Failed to update props: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


@app.delete('/api/props/{props_id}')
async def delete_props(
    props_id: int,
    also_delete_staging: bool = Query(False, description="同时删除当前用户暂存区同名道具"),
    auth_token: str = Header(None, alias="Authorization"),
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    删除道具
    """
    try:
        user_id = _get_user_id_from_header(user_id)
        
        # 获取道具信息
        props = await asyncio.wait_for(
            asyncio.to_thread(PropsModel.get_by_id, props_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if not props:
            return JSONResponse(
                status_code=404,
                content={
                    'code': -1,
                    'message': '道具不存在',
                    'data': None
                }
            )
        
        # 验证权限：仅创建者可删
        if not owner_user_id_matches(props.user_id, user_id):
            return _asset_not_owner_response('无权限删除此道具')
        
        staging_name = props.name
        world_id = props.world_id
        await asyncio.wait_for(
            asyncio.to_thread(PropsModel.delete, props_id),
            timeout=ASSET_MUTATION_DB_TIMEOUT,
        )
        staging_deleted = await _maybe_delete_staging_asset(
            also_delete_staging, ASSET_TYPE_PROPS, staging_name, user_id, world_id
        )
        
        return JSONResponse(
            status_code=200,
            content={
                'code': 0,
                'message': '删除成功',
                'data': {'staging_deleted': staging_deleted}
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete props: {e}")
        return JSONResponse(
            status_code=500,
            content={
                'code': -1,
                'message': str(e),
                'data': None
            }
        )


class _TimelineMediaExportError(Exception):
    """时间轴素材下载失败：携带 HTTP 状态码与用户可读错误信息。"""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.error = message


def _check_timeline_fetch_target_sync(media_url: str) -> None:
    """时间轴素材下载的 SSRF 防线（同步实现，须在工作线程执行）。

    clip.url 直接进入服务端 httpx 抓取并打包进调用者可下载的导出 zip，
    必须拒绝环回/链路本地/私网/保留/CGNAT 目标，否则任何登录用户都能
    借导出让服务器抓取内网/云元数据并带出响应字节。
    """
    try:
        parsed = urlparse(media_url)
        port = parsed.port
    except ValueError as exc:
        raise _TimelineMediaExportError(400, "素材地址格式无效") from exc
    if parsed.scheme not in ('http', 'https') or parsed.username is not None:
        raise _TimelineMediaExportError(400, f'素材地址协议不受支持: {media_url[:80]}')
    host = parsed.hostname
    if not host:
        raise _TimelineMediaExportError(400, f'素材地址缺少主机名: {media_url[:80]}')
    try:
        addr_infos = socket.getaddrinfo(host, port)
    except OSError:
        raise _TimelineMediaExportError(400, f'素材地址无法解析: {media_url[:80]}')
    for info in addr_infos:
        try:
            _reject_unfetchable_ip(ipaddress.ip_address(info[4][0]))
        except HTTPException as e:
            raise _TimelineMediaExportError(
                400,
                f'素材 {media_url[:80]} 指向内网/保留地址，服务器不能代为下载（{e.detail}）')


async def _assert_timeline_fetch_target_allowed(media_url: str) -> None:
    """异步包装：getaddrinfo/DNS 查询属阻塞调用，必须移出事件循环执行。"""
    await asyncio.to_thread(_check_timeline_fetch_target_sync, media_url)


def _copy_timeline_media(source: str, target: str, ext: str) -> None:
    with open(source, "rb") as media_file:
        save_upload_chunked(SimpleNamespace(file=media_file), target, ext)


async def _download_timeline_media_clips(clips, media_kind, temp_download_dir, request_origin):
    """
    下载时间轴素材（视频/音频）到 temp_download_dir，供草稿导出与素材包导出共用。

    media_kind: 'video' | 'audio'（决定文件名前缀、扩展名推断与错误文案）。
    本站 /upload/ 文件直接复用本地路径，相同素材（同 URL / 同本地文件）只下载一次。
    失败时抛 _TimelineMediaExportError，由调用方转成对应状态的 JSONResponse。
    """
    is_video = media_kind == 'video'
    kind_label = '视频' if is_video else '音频'
    prefix = 'video' if is_video else 'audio'
    cache_hint = '生成视频缓存' if is_video else '生成结果缓存'
    from utils.cdn_util import CDNUtil

    downloaded_files = []
    asset_cache = {}

    for idx, clip in enumerate(clips):
        media_url = clip.get('url')
        media_name = clip.get('name', f'{prefix}_{idx}')

        if not media_url:
            logger.warning(f"跳过没有URL的片段: {media_name}")
            continue

        try:
            asset_key = None
            local_asset_path = await asyncio.to_thread(_get_local_upload_file, media_url, request_origin)
            if local_asset_path:
                asset_key = f"local::{os.path.abspath(local_asset_path)}"
            elif media_url:
                asset_key = f"url::{media_url}"

            if asset_key and asset_key in asset_cache:
                file_path = asset_cache[asset_key]
                safe_name = os.path.basename(file_path)
                logger.info(f"复用已下载素材: {media_name} -> {safe_name}")
            else:
                if local_asset_path:
                    file_ext = _downloaded_media_extension(local_asset_path, "", media_kind)
                    safe_name = f"{prefix}_{idx:03d}_{uuid.uuid4().hex[:8]}{file_ext}"
                    file_path = os.path.join(temp_download_dir, safe_name)
                    await asyncio.to_thread(_copy_timeline_media, local_asset_path, file_path, file_ext)
                    logger.info(f"已复用本地上传{kind_label}文件: {local_asset_path} -> {file_path}")
                else:
                    logger.info(f"正在下载{kind_label} {idx + 1}/{len(clips)}: {media_name}")

                    # 无协议头的地址无法交给 httpx 下载，给出可行动的报错（与草稿导出同理：
                    # /upload/ 本地缺失即源文件已随云端副本一起被到期清理，无法恢复）
                    if not media_url.lower().startswith(('http://', 'https://')):
                        if media_url.startswith('/upload/'):
                            hint = (f'该素材的源文件已被服务器到期清理'
                                    f'（{cache_hint}只保留有限天数），'
                                    f'请重新生成或重新上传后再导出')
                        else:
                            hint = ('该地址是页面上传前的本地临时地址（blob:）或已失效，'
                                    '请刷新页面后重新上传该素材，再重新导出')
                        raise _TimelineMediaExportError(
                            400,
                            f'素材 {media_name} 无法导出（{media_url[:80]}）：{hint}')

                    # SSRF 防线：服务器不得代抓环回/链路本地/私网/保留地址
                    # （导出 zip 会被调用者原样取回，等同全响应回显）
                    await _assert_timeline_fetch_target_allowed(media_url)

                    # 刷新 CDN URL 签名（防止 token 过期导致 403）
                    download_url = await asyncio.to_thread(
                        CDNUtil.refresh_cdn_signed_url, media_url)

                    # CDN 重签名可能改写 URL（仅同 host 换签名参数），逐次复核
                    if download_url and download_url != media_url:
                        await _assert_timeline_fetch_target_allowed(download_url)

                    async with httpx.AsyncClient(
                        timeout=ProxyFetchSafetyConstants.TIMELINE_DOWNLOAD_TIMEOUT,
                        follow_redirects=False,
                        trust_env=False,
                    ) as http_client:
                        async with http_client.stream("GET", download_url) as response:
                            response.raise_for_status()
                            file_ext = _downloaded_media_extension(
                                download_url, response.headers.get("content-type", ""), media_kind,
                            )
                            safe_name = f"{prefix}_{idx:03d}_{uuid.uuid4().hex[:8]}{file_ext}"
                            file_path = os.path.join(temp_download_dir, safe_name)
                            await _save_downloaded_media(
                                response, file_path, file_ext, max_upload_size_for_ext(file_ext),
                            )

                    logger.info(f"{kind_label}下载完成: {safe_name}")

                if asset_key:
                    asset_cache[asset_key] = file_path

            downloaded_files.append({
                'file_path': file_path,
                'clip': clip,
                'filename': safe_name
            })

        except _TimelineMediaExportError:
            raise
        except HTTPException as exc:
            raise _TimelineMediaExportError(exc.status_code, str(exc.detail)) from exc
        except (httpx.HTTPError, UploadValidationError) as exc:
            raise _TimelineMediaExportError(400, f"素材 {media_name} 下载失败或格式无效") from exc
        except Exception as e:
            logger.error(f"处理{kind_label}失败 {media_name}: {e}")
            raise _TimelineMediaExportError(
                500, f'处理{kind_label}失败: {media_name} - {str(e)}')

    return downloaded_files


class ExportTimelineDraftRequest(BaseModel):
    draft_path: str
    video_clips: List[dict] = []
    audio_clips: List[dict] = []
    pillars: List[dict] = []
    workflow_name: Optional[str] = "未命名画布"
    request_origin: Optional[str] = None
    ratio: Optional[str] = None  # 画布比例，如 9:16 / 16:9
    # 兼容旧版本
    timeline_clips: Optional[List[dict]] = None


def _export_timeline_absolute_mode(library, payload, downloaded_video_files,
                                   downloaded_audio_files, video_track, audio_track):
    """时间轴 v2 多轨"所见即所得"导出：片段携带 timeline_start（时间轴绝对位置，秒）
    时按绝对布局生成剪映草稿——前端摆在哪里、留多少间隙，草稿就一样。
    同源多段（分割产物，url 相同）各自取自身 payload 里的 startTime/endTime，
    只从下载条目借 file_path/尺寸/时长，避免旧柱子分支按 url 首条匹配的串段问题。
    未携带 timeline_start 的音频兜底位置 0。"""
    from jianying.utils import seconds_to_microseconds

    def _match_file(clip_data, files):
        for item in files:
            if item['clip'].get('url') == clip_data.get('url'):
                return item
        return None

    def _used_duration_sec(clip_data, item):
        start_time = clip_data.get('startTime', 0)
        end_time = clip_data.get('endTime', clip_data.get('duration', 0))
        # 未手动裁剪时用 ffprobe 真实时长，避免超出部分被切除（与柱子分支口径一致）
        real_duration_us = item.get('real_duration_us', 0)
        if start_time == 0 and end_time >= clip_data.get('duration', 0) and real_duration_us > 0:
            return real_duration_us / 1_000_000
        return end_time - start_time

    placed_video = 0
    for clip_data in sorted(payload.video_clips, key=lambda c: c.get('timeline_start', 0)):
        item = _match_file(clip_data, downloaded_video_files)
        if not item:
            continue
        used_sec = _used_duration_sec(clip_data, item)
        library.add_video_to_track(
            track_id=video_track,
            file_path=item['file_path'],
            start_time=seconds_to_microseconds(float(clip_data.get('timeline_start', 0))),
            duration=seconds_to_microseconds(used_sec),
            source_start=seconds_to_microseconds(clip_data.get('startTime', 0)),
            width=item.get('real_width') or None,
            height=item.get('real_height') or None,
            material_duration=item.get('real_duration_us') or None,
        )
        placed_video += 1
        logger.info(f"  绝对模式添加视频: {clip_data.get('name')} @ {clip_data.get('timeline_start', 0):.2f}s")

    placed_audio = 0
    for clip_data in sorted(payload.audio_clips, key=lambda c: c.get('timeline_start', 0)):
        item = _match_file(clip_data, downloaded_audio_files)
        if not item:
            continue
        used_sec = _used_duration_sec(clip_data, item)
        library.add_audio_to_track(
            track_id=audio_track,
            file_path=item['file_path'],
            start_time=seconds_to_microseconds(float(clip_data.get('timeline_start', 0))),
            duration=seconds_to_microseconds(used_sec),
            source_start=seconds_to_microseconds(clip_data.get('startTime', 0)),
            material_duration=item.get('real_duration_us') or None,
        )
        placed_audio += 1

    logger.info(f"绝对位置模式完成: 视频 {placed_video} 段, 音频 {placed_audio} 段")


@app.post('/api/export_timeline_draft')
async def export_timeline_draft(
    payload: ExportTimelineDraftRequest,
    http_request: Request,
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    导出时间轴到剪影草稿
    """
    try:
        user_id = _get_user_id_from_header(user_id)
        
        # 兼容旧版本：如果使用旧的timeline_clips字段，转换为新格式
        if payload.timeline_clips is not None:
            payload.video_clips = payload.timeline_clips
            payload.audio_clips = []
            payload.pillars = []
        
        if not payload.video_clips and not payload.audio_clips:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'error': '时间轴为空，无法导出'
                }
            )
        
        # 导入jianying库
        import sys
        jianying_path = os.path.join(APP_DIR, 'jianying', 'src')
        if jianying_path not in sys.path:
            sys.path.insert(0, jianying_path)
        
        from core import JianyingMultiTrackLibrary
        from draft_generator import DraftGenerator
        from jianying.utils import seconds_to_microseconds
        
        # 生成唯一的草稿名称（使用工作流名称作为前缀）
        # 清理工作流名称，移除不适合文件名的字符
        safe_workflow_name = "".join(c for c in payload.workflow_name if c.isalnum() or c in (' ', '-', '_')).strip()
        safe_workflow_name = safe_workflow_name.replace(' ', '_') or 'workflow'
        draft_name = f"{safe_workflow_name}_{uuid.uuid4().hex[:8]}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        
        # 创建临时目录（使用 files/tmp/jianying_export 目录，按日期分组）
        date_folder = datetime.now().strftime('%Y-%m-%d')
        base_temp_dir = FilePathConstants.get_jianying_export_dir(APP_DIR, draft_name)
        temp_download_dir = os.path.join(base_temp_dir, 'downloads')
        local_draft_parent = os.path.join(base_temp_dir, 'draft_output')
        os.makedirs(temp_download_dir, exist_ok=True)
        os.makedirs(local_draft_parent, exist_ok=True)
        
        logger.info(f"开始导出草稿: {draft_name}")
        logger.info(f"临时基础目录: {base_temp_dir}")
        logger.info(f"临时下载目录: {temp_download_dir}")
        logger.info(f"草稿路径前缀: {payload.draft_path}")

        request_origin = payload.request_origin or http_request.headers.get("Origin") or http_request.headers.get("Referer")

        # 下载所有视频和音频（草稿导出与素材包导出共用 _download_timeline_media_clips）
        downloaded_video_files = await _download_timeline_media_clips(
            payload.video_clips, 'video', temp_download_dir, request_origin)
        downloaded_audio_files = await _download_timeline_media_clips(
            payload.audio_clips, 'audio', temp_download_dir, request_origin)

        if not downloaded_video_files and not downloaded_audio_files:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'error': '没有成功下载任何媒体文件'
                }
            )
        
        # 创建剪影草稿
        logger.info("开始生成剪影草稿...")
        
        # 根据前端选择的比例设置画布尺寸
        ratio = payload.ratio or JIANYING_DEFAULT_RATIO
        canvas_width, canvas_height = JIANYING_RATIO_RESOLUTION.get(
            ratio, JIANYING_RATIO_RESOLUTION[JIANYING_DEFAULT_RATIO])
        library = JianyingMultiTrackLibrary(
            draft_name=draft_name,
            output_dir=local_draft_parent,
            material_path_prefix=payload.draft_path,
            width=canvas_width,
            height=canvas_height,
            ratio=ratio
        )
        logger.info(f"画布比例: {ratio} -> {canvas_width}x{canvas_height}")
        
        # 创建视频轨道和音频轨道
        video_track = library.create_video_track("主轨道")
        audio_track = library.create_audio_track("音频轨道")

        # 预取每个已下载文件的真实时长/尺寸（ffprobe 在线程池执行，不阻塞事件循环）
        probe_cache = {}
        probe_sem = asyncio.Semaphore(8)

        async def _probe_media(item):
            fp = item['file_path']
            if fp not in probe_cache:
                async with probe_sem:
                    info = await asyncio.to_thread(library.media_utils.probe_safe, fp)
                probe_cache[fp] = info
            info = probe_cache[fp]
            item['real_duration_us'] = info.get('duration_us', 0)
            item['real_width'] = info.get('width', 0)
            item['real_height'] = info.get('height', 0)
            return item

        if downloaded_video_files or downloaded_audio_files:
            await asyncio.gather(*[_probe_media(it) for it in downloaded_video_files + downloaded_audio_files])
            logger.info(f"已完成 {len(probe_cache)} 个文件的媒体信息探测")
        
        # v2 多轨所见即所得模式：全部视频片段携带 timeline_start（时间轴绝对位置秒）时启用。
        # 旧数据（无 timeline_start）完全走原有柱子/经典逻辑，零影响。
        use_absolute_mode = bool(payload.video_clips) and all(
            isinstance(vc.get('timeline_start'), (int, float)) for vc in payload.video_clips)

        if use_absolute_mode:
            logger.info("使用绝对位置模式处理时间轴（所见即所得）")
            _export_timeline_absolute_mode(library, payload, downloaded_video_files,
                                           downloaded_audio_files, video_track, audio_track)

        # 如果有柱子数据，使用柱子系统处理（支持不连续的视频）
        elif payload.pillars:
            logger.info(f"使用柱子系统处理时间轴，共 {len(payload.pillars)} 个柱子")
            
            # 按柱子顺序处理
            sorted_pillars = sorted(payload.pillars, key=lambda p: (
                    0 if p.get('scriptId') is None else 1,
                    p.get('scriptId') or 0,
                    p.get('shotNumber') or 0
                ))
            current_time = 0
            
            for pillar in sorted_pillars:
                pillar_id = pillar.get('id')
                default_duration = pillar.get('defaultDuration', 15)
                video_clip_ids = pillar.get('videoClipIds', [])
                audio_clip_ids = pillar.get('audioClipIds', [])
                
                logger.info(f"处理柱子 {pillar_id}: 默认时长={default_duration}秒, 视频片段={len(video_clip_ids)}个, 音频片段={len(audio_clip_ids)}个")
                
                # 计算该柱子的实际时长
                pillar_duration = default_duration
                
                # 处理该柱子内的视频片段
                pillar_video_duration = 0
                has_video = False
                
                for clip_data in payload.video_clips:
                    if clip_data.get('pillarId') == pillar_id:
                        # 查找对应的下载文件
                        downloaded_item = None
                        for item in downloaded_video_files:
                            if item['clip'].get('url') == clip_data.get('url'):
                                downloaded_item = item
                                break
                        
                        if downloaded_item:
                            has_video = True
                            clip = downloaded_item['clip']
                            file_path = downloaded_item['file_path']

                            # 计算剪切后的时长
                            start_time = clip.get('startTime', 0)
                            end_time = clip.get('endTime', clip.get('duration', 0))
                            clip_duration_sec = end_time - start_time
                            source_start = seconds_to_microseconds(start_time)

                            # 未手动裁剪时用 ffprobe 真实时长，避免超出部分被切除
                            real_duration_us = downloaded_item.get('real_duration_us', 0)
                            if start_time == 0 and end_time >= clip.get('duration', 0) and real_duration_us > 0:
                                clip_duration_sec = real_duration_us / 1_000_000

                            clip_duration = seconds_to_microseconds(clip_duration_sec)

                            # 添加到轨道（传真实尺寸用于等比铺满，material_duration 为文件完整时长）
                            library.add_video_to_track(
                                track_id=video_track,
                                file_path=file_path,
                                start_time=seconds_to_microseconds(current_time + pillar_video_duration),
                                duration=clip_duration,
                                source_start=source_start,
                                width=downloaded_item.get('real_width') or None,
                                height=downloaded_item.get('real_height') or None,
                                material_duration=real_duration_us or None
                            )

                            pillar_video_duration += clip_duration_sec
                            logger.info(f"  添加视频片段: {clip.get('name')}, 时长={clip_duration_sec:.2f}秒")
                
                # 如果该柱子没有视频，创建占位符
                if not has_video:
                    # 使用任意一个已下载的视频作为占位符素材（不可见、静音）
                    if downloaded_video_files:
                        placeholder_file = downloaded_video_files[0]['file_path']
                        placeholder_duration = default_duration
                        
                        library.add_video_to_track(
                            track_id=video_track,
                            file_path=placeholder_file,
                            start_time=seconds_to_microseconds(current_time),
                            duration=seconds_to_microseconds(placeholder_duration),
                            source_start=0,
                            is_placeholder=True
                        )
                        
                        pillar_video_duration = placeholder_duration
                        logger.info(f"  添加占位符片段: 时长={placeholder_duration:.2f}秒（柱子无视频）")
                
                # 处理该柱子内的音频片段
                pillar_audio_duration = 0
                for clip_data in payload.audio_clips:
                    if clip_data.get('pillarId') == pillar_id:
                        # 查找对应的下载文件
                        downloaded_item = None
                        for item in downloaded_audio_files:
                            if item['clip'].get('url') == clip_data.get('url'):
                                downloaded_item = item
                                break
                        
                        if downloaded_item:
                            clip = downloaded_item['clip']
                            file_path = downloaded_item['file_path']
                            
                            # 计算剪切后的时长
                            start_time = clip.get('startTime', 0)
                            end_time = clip.get('endTime', clip.get('duration', 0))
                            clip_duration_sec = end_time - start_time
                            source_start = seconds_to_microseconds(start_time)

                            # 未手动裁剪时用 ffprobe 真实时长，避免超出部分被切除
                            real_duration_us = downloaded_item.get('real_duration_us', 0)
                            if start_time == 0 and end_time >= clip.get('duration', 0) and real_duration_us > 0:
                                clip_duration_sec = real_duration_us / 1_000_000

                            clip_duration = seconds_to_microseconds(clip_duration_sec)

                            # 添加到轨道（material_duration 为文件完整时长）
                            library.add_audio_to_track(
                                track_id=audio_track,
                                file_path=file_path,
                                start_time=seconds_to_microseconds(current_time + pillar_audio_duration),
                                duration=clip_duration,
                                source_start=source_start,
                                material_duration=real_duration_us or None
                            )

                            pillar_audio_duration += clip_duration_sec
                            logger.info(f"  添加音频片段: {clip.get('name')}, 时长={clip_duration_sec:.2f}秒")
                
                # 使用最大时长作为柱子的实际时长
                pillar_duration = max(default_duration, pillar_video_duration, pillar_audio_duration)
                current_time += pillar_duration
                logger.info(f"柱子 {pillar_id} 实际时长: {pillar_duration:.2f}秒")
        
        else:
            # 经典模式：按顺序添加视频和音频（兼容旧版本）
            logger.info("使用经典模式处理时间轴")
            current_time = 0
            
            # 添加视频片段
            for item in downloaded_video_files:
                clip = item['clip']
                file_path = item['file_path']
                
                # 计算剪切后的时长
                start_time = clip.get('startTime', 0)
                end_time = clip.get('endTime', clip.get('duration', 0))
                source_start = seconds_to_microseconds(start_time)

                # 未手动裁剪时用 ffprobe 真实时长，避免超出部分被切除
                real_duration_us = item.get('real_duration_us', 0)
                if start_time == 0 and end_time >= clip.get('duration', 0) and real_duration_us > 0:
                    used_duration_sec = real_duration_us / 1_000_000
                else:
                    used_duration_sec = end_time - start_time

                clip_duration = seconds_to_microseconds(used_duration_sec)

                # 添加到轨道（传真实尺寸用于等比铺满，material_duration 为文件完整时长）
                library.add_video_to_track(
                    track_id=video_track,
                    file_path=file_path,
                    start_time=seconds_to_microseconds(current_time),
                    duration=clip_duration,
                    source_start=source_start,
                    width=item.get('real_width') or None,
                    height=item.get('real_height') or None,
                    material_duration=real_duration_us or None
                )

                current_time += used_duration_sec
            
            # 添加音频片段
            audio_time = 0
            for item in downloaded_audio_files:
                clip = item['clip']
                file_path = item['file_path']
                
                # 计算剪切后的时长
                start_time = clip.get('startTime', 0)
                end_time = clip.get('endTime', clip.get('duration', 0))
                source_start = seconds_to_microseconds(start_time)

                # 未手动裁剪时用 ffprobe 真实时长，避免超出部分被切除
                real_duration_us = item.get('real_duration_us', 0)
                if start_time == 0 and end_time >= clip.get('duration', 0) and real_duration_us > 0:
                    used_duration_sec = real_duration_us / 1_000_000
                else:
                    used_duration_sec = end_time - start_time

                clip_duration = seconds_to_microseconds(used_duration_sec)

                # 添加到轨道（material_duration 为文件完整时长）
                library.add_audio_to_track(
                    track_id=audio_track,
                    file_path=file_path,
                    start_time=seconds_to_microseconds(audio_time),
                    duration=clip_duration,
                    source_start=source_start,
                    material_duration=real_duration_us or None
                )

                audio_time += used_duration_sec
        
        # 生成草稿
        generator = DraftGenerator(library)
        draft_path = generator.generate_draft(
            copy_media_files=True,
            media_source_dir=temp_download_dir
        )
        
        logger.info(f"草稿生成成功: {draft_path}")
        
        # 创建导入指南HTML文件（从模板读取）
        template_path = os.path.join(APP_DIR, 'templates', 'jianying_import_guide.html')
        with open(template_path, 'r', encoding='utf-8') as f:
            html_guide_content = f.read()
        
        # 将HTML文件写入草稿的父目录（与草稿文件夹同级）
        html_guide_path = os.path.join(os.path.dirname(draft_path), "如何导入到剪影.html")
        with open(html_guide_path, 'w', encoding='utf-8') as f:
            f.write(html_guide_content)
        logger.info(f"已创建导入指南: {html_guide_path}")
        
        # 创建草稿压缩包
        logger.info("开始创建草稿压缩包...")
        # 使用日期分组目录
        draft_upload_dir = get_upload_subdir(UploadPathConstants.DRAFT_DIR, date_folder)
        
        zip_filename = f"{draft_name}.zip"
        zip_path = os.path.join(draft_upload_dir, zip_filename)
        
        import zipfile
        
        # 手动创建压缩包，包含HTML指南和草稿文件夹
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
            # 添加HTML指南到压缩包根目录
            zipf.write(html_guide_path, "如何导入到剪影.html")
            
            # 添加草稿文件夹及其所有内容
            for root, dirs, files in os.walk(draft_path):
                for file in files:
                    file_path = os.path.join(root, file)
                    arcname = os.path.join(os.path.basename(draft_path), os.path.relpath(file_path, draft_path))
                    zipf.write(file_path, arcname)
        
        logger.info(f"压缩包已创建: {zip_path}")
        
        # 根据 is_local 配置决定下载方式
        is_local = get_dynamic_config_value("server", "is_local", default=True)

        if is_local:
            # 本地环境：直接返回本地下载链接
            download_url = f"{SERVER_HOST}/upload/draft/{date_folder}/{zip_filename}"
            logger.info(f"本地环境，下载地址: {download_url}")
        else:
            # 非本地环境：上传到七牛云后返回 CDN 链接
            logger.info("非本地环境，准备上传到七牛云...")
            from utils.file_storage import get_file_storage
            from config.config_util import get_config
            
            storage = get_file_storage(get_config())
            storage_key = storage.generate_key_with_datetime(zip_filename)
            upload_result = await storage.upload_file(storage_key, zip_path, content_type='application/zip')
            
            if not upload_result.success:
                logger.error(f"上传到七牛云失败: {upload_result.error}")
                return JSONResponse(
                    status_code=500,
                    content={
                        'success': False,
                        'error': f'上传草稿到云存储失败: {upload_result.error}'
                    }
                )
            
            download_url = storage.get_download_url(upload_result.key)
            logger.info(f"已上传到七牛云，CDN下载地址: {download_url}")
            
            # 非本地环境上传成功后，删除本地 zip 文件以节省空间
            try:
                os.remove(zip_path)
                logger.info(f"已删除本地 zip 文件: {zip_path}")
            except Exception as e:
                logger.warning(f"删除本地 zip 文件失败: {e}")
        
        # 清理临时文件
        try:
            shutil.rmtree(temp_download_dir)
            logger.info("临时下载文件已清理")
        except Exception as e:
            logger.warning(f"清理临时文件失败: {e}")
        
        # 清理生成的草稿目录（因为已经打包）
        try:
            shutil.rmtree(draft_path)
            logger.info("草稿临时目录已清理")
        except Exception as e:
            logger.warning(f"清理草稿目录失败: {e}")
        
        return JSONResponse(
            status_code=200,
            content={
                'success': True,
                'draft_name': draft_name,
                'draft_path': draft_path,
                'video_count': len(downloaded_video_files),
                'audio_count': len(downloaded_audio_files),
                'download_url': download_url,
                'zip_filename': zip_filename
            }
        )
        
    except _TimelineMediaExportError as e:
        # 素材下载失败（URL 失效/清理等），按原始状态码返回可行动的提示
        logger.warning(f"导出草稿失败(素材下载): {e.error}")
        return JSONResponse(
            status_code=e.status_code,
            content={
                'success': False,
                'error': e.error
            }
        )
    except Exception as e:
        logger.error(f"导出草稿失败: {e}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={
                'success': False,
                'error': str(e)
            }
        )


class ExportTimelineAssetsRequest(BaseModel):
    video_clips: List[dict] = []
    audio_clips: List[dict] = []
    workflow_name: Optional[str] = "未命名画布"
    request_origin: Optional[str] = None


def _sanitize_timeline_asset_name(raw_name, fallback, used_names):
    """清洗片段名为跨平台（Windows/Linux/macOS）安全的 zip 内文件名，冲突时加序号。"""
    cleaned = "".join(
        c for c in str(raw_name or '').strip()
        if c not in '<>:"/\\|?*' and ord(c) >= 32
    ).rstrip('. ')
    cleaned = cleaned[:80] or fallback
    candidate = cleaned
    seq = 2
    while candidate in used_names:
        candidate = f"{cleaned}_{seq}"
        seq += 1
    used_names.add(candidate)
    return candidate


@app.post('/api/export_timeline_assets')
async def export_timeline_assets(
    payload: ExportTimelineAssetsRequest,
    http_request: Request,
    user_id: int = Header(None, alias="X-User-Id")
):
    """
    导出时间轴素材包 zip（视频/ 音频/ 原素材 + manifest.json），上传 CDN 后返回
    download_url。交付方式对齐故事板「导出素材包」（export-all-scenes）：不含剪影
    草稿结构，只交付原始素材文件，供用户在任意剪辑软件中使用。
    """
    base_temp_dir = None
    try:
        user_id = _get_user_id_from_header(user_id)

        if not payload.video_clips and not payload.audio_clips:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'error': '时间轴为空，无法导出'
                }
            )

        safe_workflow_name = "".join(
            c for c in (payload.workflow_name or '未命名画布')
            if c.isalnum() or c in (' ', '-', '_')
        ).strip()
        safe_workflow_name = safe_workflow_name.replace(' ', '_') or 'workflow'
        stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        package_name = f"{safe_workflow_name}_素材_{stamp}"
        zip_filename = f"{package_name}.zip"

        # 复用剪影导出的临时目录（files/tmp/jianying_export/日期/，按日期分组便于排查）
        base_temp_dir = FilePathConstants.get_jianying_export_dir(APP_DIR, package_name)
        temp_download_dir = os.path.join(base_temp_dir, 'downloads')
        os.makedirs(temp_download_dir, exist_ok=True)

        logger.info(f"开始导出时间轴素材包: {package_name}")
        logger.info(f"临时下载目录: {temp_download_dir}")

        request_origin = payload.request_origin or http_request.headers.get("Origin") or http_request.headers.get("Referer")

        downloaded_video_files = await _download_timeline_media_clips(
            payload.video_clips, 'video', temp_download_dir, request_origin)
        downloaded_audio_files = await _download_timeline_media_clips(
            payload.audio_clips, 'audio', temp_download_dir, request_origin)

        if not downloaded_video_files and not downloaded_audio_files:
            return JSONResponse(
                status_code=400,
                content={
                    'success': False,
                    'error': '没有成功下载任何媒体文件'
                }
            )

        def _manifest_entry(item, order, zip_name):
            clip = item['clip']
            return {
                'file': zip_name,
                'order': order,
                'name': clip.get('name'),
                'url': clip.get('url'),
                'duration': clip.get('duration'),
                'startTime': clip.get('startTime', 0),
                'endTime': clip.get('endTime', clip.get('duration', 0)),
                'pillarId': clip.get('pillarId'),
            }

        def _build_zip():
            import zipfile
            used_names = set()

            def _zip_names(items, prefix):
                names = []
                for i, item in enumerate(items, 1):
                    ext = os.path.splitext(item['filename'])[1] or ''
                    fallback = f"{prefix}_{i:02d}"
                    base = _sanitize_timeline_asset_name(
                        item['clip'].get('name'), fallback, used_names)
                    names.append(f"{i:02d}_{base}{ext}")
                return names

            video_zip_names = _zip_names(downloaded_video_files, 'video')
            audio_zip_names = _zip_names(downloaded_audio_files, 'audio')

            manifest = {
                'workflow_name': payload.workflow_name,
                'exported_at': datetime.now().isoformat(),
                'video_count': len(downloaded_video_files),
                'audio_count': len(downloaded_audio_files),
                'videos': [
                    _manifest_entry(item, i, f"视频/{name}")
                    for i, (item, name) in enumerate(zip(downloaded_video_files, video_zip_names), 1)
                ],
                'audios': [
                    _manifest_entry(item, i, f"音频/{name}")
                    for i, (item, name) in enumerate(zip(downloaded_audio_files, audio_zip_names), 1)
                ],
            }

            manifest_path = os.path.join(base_temp_dir, 'manifest.json')
            with open(manifest_path, 'w', encoding='utf-8') as f:
                json.dump(manifest, f, ensure_ascii=False, indent=2)

            zip_path = os.path.join(base_temp_dir, zip_filename)
            with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
                zf.write(manifest_path, 'manifest.json')
                for item, name in zip(downloaded_video_files, video_zip_names):
                    zf.write(item['file_path'], f"视频/{name}")
                for item, name in zip(downloaded_audio_files, audio_zip_names):
                    zf.write(item['file_path'], f"音频/{name}")
            return zip_path

        zip_path = await asyncio.to_thread(_build_zip)
        logger.info(f"素材包已创建: {zip_path}")

        # 根据 is_local 配置决定下载方式（与草稿导出一致）
        is_local = get_dynamic_config_value("server", "is_local", default=True)
        if is_local:
            # 本地环境：放到 /upload 静态目录直接下载；返回相对路径，
            # 避免配置 host=0.0.0.0 时浏览器拿到不可访问的绝对地址
            date_folder = datetime.now().strftime('%Y-%m-%d')
            upload_dir = get_upload_subdir(UploadPathConstants.DRAFT_DIR, date_folder)
            final_zip_path = os.path.join(upload_dir, zip_filename)
            await asyncio.to_thread(shutil.copy2, zip_path, final_zip_path)
            download_url = f"/upload/draft/{date_folder}/{zip_filename}"
            logger.info(f"本地环境，下载地址: {download_url}")
        else:
            # 非本地环境：上传到七牛云后返回 CDN 链接
            logger.info("非本地环境，准备上传到七牛云...")
            from utils.file_storage import get_file_storage
            from config.config_util import get_config

            storage = get_file_storage(get_config())
            storage_key = storage.generate_key_with_datetime(zip_filename)
            upload_result = await storage.upload_file(storage_key, zip_path, content_type='application/zip')

            if not upload_result.success:
                logger.error(f"上传到七牛云失败: {upload_result.error}")
                return JSONResponse(
                    status_code=500,
                    content={
                        'success': False,
                        'error': f'上传素材包到云存储失败: {upload_result.error}'
                    }
                )

            download_url = storage.get_download_url(upload_result.key)
            logger.info(f"已上传到七牛云，CDN下载地址: {download_url}")

        return JSONResponse(
            status_code=200,
            content={
                'success': True,
                'download_url': download_url,
                'filename': zip_filename,
                'video_count': len(downloaded_video_files),
                'audio_count': len(downloaded_audio_files),
            }
        )

    except _TimelineMediaExportError as e:
        logger.warning(f"导出素材包失败(素材下载): {e.error}")
        return JSONResponse(
            status_code=e.status_code,
            content={
                'success': False,
                'error': e.error
            }
        )
    except Exception as e:
        logger.error(f"导出素材包失败: {e}")
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={
                'success': False,
                'error': str(e) or '导出素材包失败'
            }
        )
    finally:
        if base_temp_dir:
            try:
                await asyncio.to_thread(shutil.rmtree, base_temp_dir, True)
            except Exception as e:
                logger.warning(f"清理素材包临时目录失败: {e}")


class ExportTimelineVideoRequest(BaseModel):
    """时间轴导出成品视频请求（片段结构与 export_timeline_draft 一致）。"""
    video_clips: List[dict] = []
    audio_clips: List[dict] = []
    ratio: Optional[str] = None  # 画布比例，如 9:16 / 16:9
    workflow_name: Optional[str] = "未命名画布"
    request_origin: Optional[str] = None


def _timeline_video_total_duration(video_clips: List[dict], audio_clips: List[dict] = None) -> float:
    """按 timeline_start + 裁剪时长计算成片总时长（后端权威，不信任前端传值）。

    音频片段也计入：音频超出视频尾时成片以黑场+声音延续到音频尾（与剪映
    导出行为一致，兑现时间轴"所见即所得"），此前仅按视频计算会把音频尾部
    静默截断。
    """
    total = 0.0
    for clip in list(video_clips or []) + list(audio_clips or []):
        ts = float(clip.get('timeline_start') or 0)
        ss = max(0.0, float(clip.get('startTime') or 0))
        se = float(clip.get('endTime') or clip.get('duration') or 0)
        total = max(total, ts + max(0.0, se - ss))
    return round(total + 0.05, 3)


@app.post('/api/export_timeline_video')
async def export_timeline_video(
    payload: ExportTimelineVideoRequest,
    http_request: Request,
    user_id: int = Header(None, alias="X-User-Id")
):
    """时间轴导出成品视频：建异步 job 立即返回 job_id，前端轮询 GET 同路径 /job/{id}。

    渲染为 ffmpeg 重编码（几十秒~分钟级），采用与故事板 export-full-video 相同的
    HTTP 内后台 asyncio 任务 + job 轮询模式；渲染本体在线程池（asyncio.to_thread +
    wait_for 超时）执行，不阻塞事件循环。
    """
    try:
        user_id = _get_user_id_from_header(user_id)
        if not payload.video_clips:
            return JSONResponse(status_code=400, content={'success': False, 'error': '时间轴为空，无法导出视频'})
        if len(payload.video_clips) + len(payload.audio_clips) > TimelineVideoExportConstants.MAX_CLIPS:
            return JSONResponse(
                status_code=400,
                content={'success': False, 'error': f'片段总数超过上限({TimelineVideoExportConstants.MAX_CLIPS})'}
            )
        if has_active_job_for_user(user_id):
            return JSONResponse(
                status_code=429,
                content={'success': False, 'error': '已有导出任务进行中，请等待完成后再导出'}
            )
        total_duration = _timeline_video_total_duration(payload.video_clips, payload.audio_clips)
        if total_duration <= 0.05:
            return JSONResponse(status_code=400, content={'success': False, 'error': '片段时长无效，无法导出'})

        ratio = payload.ratio or JIANYING_DEFAULT_RATIO
        width, height = JIANYING_RATIO_RESOLUTION.get(ratio, JIANYING_RATIO_RESOLUTION[JIANYING_DEFAULT_RATIO])

        job = create_timeline_export_job(user_id, payload.workflow_name or '')
        job_id = job['job_id']
        request_origin = payload.request_origin or http_request.headers.get("Origin") or http_request.headers.get("Referer")

        async def _run():
            try:
                update_timeline_export_job(job_id, status='downloading', progress=5)
                date_folder = datetime.now().strftime('%Y-%m-%d')
                out_dir = os.path.join(get_upload_dir(), TimelineVideoExportConstants.WORK_SUBDIR, date_folder)
                dl_dir = os.path.join(get_upload_dir(), TimelineVideoExportConstants.WORK_SUBDIR, 'tmp', job_id, 'downloads')
                os.makedirs(out_dir, exist_ok=True)
                os.makedirs(dl_dir, exist_ok=True)

                downloaded_video = await _download_timeline_media_clips(payload.video_clips, 'video', dl_dir, request_origin)
                downloaded_audio = await _download_timeline_media_clips(payload.audio_clips, 'audio', dl_dir, request_origin)

                update_timeline_export_job(job_id, status='rendering', progress=30)
                local_path = await asyncio.wait_for(
                    asyncio.to_thread(
                        render_timeline_video,
                        downloaded_video, downloaded_audio, out_dir,
                        width, height,
                    ),
                    timeout=TimelineVideoExportConstants.FFMPEG_TIMEOUT_SECONDS,
                )

                update_timeline_export_job(job_id, status='uploading', progress=85)
                filename = os.path.basename(local_path)
                is_local = get_dynamic_config_value("server", "is_local", default=True)
                if is_local:
                    download_url = f"{SERVER_HOST}/upload/{TimelineVideoExportConstants.WORK_SUBDIR}/{date_folder}/{filename}"
                    logger.info(f"时间轴视频导出(本地): {download_url}")
                else:
                    download_url, filename = await upload_local_file_to_cdn(local_path, 'video/mp4')
                    try:
                        os.remove(local_path)
                    except OSError:
                        pass
                    logger.info(f"时间轴视频导出(已上CDN): {download_url}")

                update_timeline_export_job(
                    job_id, status='completed', progress=100,
                    download_url=download_url, filename=filename,
                )
            except _TimelineMediaExportError as e:
                logger.warning(f"时间轴视频导出失败(素材下载): {e.error}")
                update_timeline_export_job(job_id, status='failed', error=e.error, progress=100)
            except Exception as e:
                logger.error(f"时间轴视频导出失败 job={job_id}: {e}")
                logger.error(traceback.format_exc())
                update_timeline_export_job(job_id, status='failed', error=str(e) or '导出失败', progress=100)
            finally:
                cleanup_job_tmp_dir(job_id)

        asyncio.create_task(_run())
        return JSONResponse(status_code=200, content={'success': True, 'job_id': job_id, 'total_duration': total_duration})

    except Exception as e:
        logger.error(f"时间轴视频导出任务创建失败: {e}")
        return JSONResponse(status_code=500, content={'success': False, 'error': str(e) or '创建导出任务失败'})


@app.get('/api/export_timeline_video/job/{job_id}')
async def get_export_timeline_video_job(job_id: str):
    """轮询时间轴视频导出任务状态。"""
    job = get_timeline_export_job(job_id)
    if not job:
        return JSONResponse(status_code=404, content={'success': False, 'error': '导出任务不存在或已过期'})
    return JSONResponse(status_code=200, content={'success': True, 'job': {
        'job_id': job.get('job_id'),
        'status': job.get('status'),
        'progress': job.get('progress'),
        'download_url': job.get('download_url'),
        'filename': job.get('filename'),
        'error': job.get('error'),
    }})


@app.get("/video-workflow-list")
async def serve_video_workflow_list():
    file_path = os.path.join(static_dir, "video_workflow_list.html")
    if os.path.isfile(file_path):
        content = _get_processed_html(file_path)
        return Response(content=content, media_type="text/html")
    raise HTTPException(status_code=404, detail="Video workflow list page not found")

@app.get("/video-workflow")
async def serve_video_workflow():
    file_path = os.path.join(static_dir, "video_workflow.html")
    if os.path.isfile(file_path):
        content = _get_processed_html(file_path)
        return Response(content=content, media_type="text/html")
    raise HTTPException(status_code=404, detail="Video workflow page not found")

@app.get("/image-style-guide")
async def serve_image_style_guide():
    file_path = os.path.join(static_dir, "image_style_guide.html")
    if os.path.isfile(file_path):
        content = _get_processed_html(file_path)
        return Response(content=content, media_type="text/html")
    raise HTTPException(status_code=404, detail="Image style guide page not found")

@app.get("/script-writer")
async def serve_script_writer():
    file_path = os.path.join(static_dir, "script_writer.html")
    if os.path.isfile(file_path):
        content = _get_processed_html(file_path)
        return Response(content=content, media_type="text/html")
    raise HTTPException(status_code=404, detail="Script writer page not found")

@app.get("/marketing-agent")
async def serve_marketing_agent():
    file_path = os.path.join(static_dir, "marketing_agent.html")
    if os.path.isfile(file_path):
        content = _get_processed_html(file_path)
        return Response(content=content, media_type="text/html")
    raise HTTPException(status_code=404, detail="Marketing agent page not found")


@app.get("/marketing-inspiration")
async def serve_marketing_inspiration():
    file_path = os.path.join(static_dir, "marketing_inspiration.html")
    if os.path.isfile(file_path):
        content = _get_processed_html(file_path)
        return Response(content=content, media_type="text/html")
    raise HTTPException(status_code=404, detail="Marketing inspiration page not found")

@app.get("/storyboard")
async def serve_storyboard():
    file_path = os.path.join(static_dir, "storyboard.html")
    if os.path.isfile(file_path):
        content = _get_processed_html(file_path)
        return Response(content=content, media_type="text/html")
    raise HTTPException(status_code=404, detail="Storyboard page not found")

@app.get("/storyboard-list")
async def serve_storyboard_list():
    file_path = os.path.join(static_dir, "storyboard_list.html")
    if os.path.isfile(file_path):
        content = _get_processed_html(file_path)
        return Response(content=content, media_type="text/html")
    raise HTTPException(status_code=404, detail="Storyboard list page not found")

@app.get(f"{MP_VERIFY_ROUTE}")
async def get_mp_verify_file():
    """
    Serve the WeChat MP verification file at a dedicated root endpoint.
    """
    file_path = os.path.join(APP_DIR, MP_VERIFY_FILENAME)
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="Verification file not found")
    return FileResponse(file_path, media_type="text/plain")


@app.get("/robots.txt")
async def get_robots_txt():
    """
    Serve robots.txt for search engine crawlers.
    Allows all crawlers to access all parts of the site.
    """
    content = """User-agent: *
Allow: /

Sitemap: /sitemap.xml
"""
    return StreamingResponse(
        BytesIO(content.encode('utf-8')),
        media_type="text/plain",
        headers={"Content-Type": "text/plain; charset=utf-8"}
    )


@app.get("/sitemap.xml")
async def get_sitemap_xml():
    """
    Serve sitemap.xml for search engine crawlers.
    Lists all main pages of the application.
    """
    base_url = SERVER_HOST.rstrip('/')
    base_url = base_url + '/'  # 确保末尾有一个斜杠
    today = datetime.now().strftime("%Y-%m-%d")
    
    urls = [
        ("", "1.0"),
        ("video-workflow-list", "0.9"),
        ("video-workflow", "0.9"),
        ("image-style-guide", "0.8"),
    ]
    
    xml_content = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
"""
    
    for path, priority in urls:
        full_url = f"{base_url}{path}" if path else base_url.rstrip('/')
        xml_content += f"""    <url>
        <loc>{full_url}</loc>
        <lastmod>{today}</lastmod>
        <changefreq>weekly</changefreq>
        <priority>{priority}</priority>
    </url>
"""
    
    xml_content += "</urlset>"
    
    return StreamingResponse(
        BytesIO(xml_content.encode('utf-8')),
        media_type="application/xml",
        headers={"Content-Type": "application/xml; charset=utf-8"}
    )

# Serve frontend static files
static_dir = os.path.join(APP_DIR, "web")
if not os.path.exists(static_dir):
    os.makedirs(static_dir, exist_ok=True)

# Catch-all route for SPA - returns index.html for all unmatched routes
# This supports Vue Router history mode
@app.get("/{full_path:path}")
async def serve_spa(full_path: str, request: Request):
    """
    Serve index.html for all routes to support Vue Router history mode.
    This allows refreshing on routes like /nanobanana-edit, /ai-video-gen, etc.

    First tries to serve a static file if it exists, otherwise returns index.html.
    """
    # Skip API routes - let them be handled by their specific handlers
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API endpoint not found")

    # Try to serve static file first
    file_path = os.path.join(static_dir, full_path)
    if os.path.isfile(file_path):
        response = FileResponse(file_path)
        _, ext = os.path.splitext(full_path)
        # cache_bust 关闭时，对静态资源禁用浏览器缓存，确保改动立即生效
        if not CACHE_BUST_ENABLED:
            if ext in ('.js', '.css', '.html', '.json'):
                response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
                response.headers["Pragma"] = "no-cache"
                response.headers["Expires"] = "0"
        elif ext in ('.js', '.css', '.json', '.html'):
            # ES 模块相对导入（import './x.js'）不经过 HTML 指纹替换，URL 永远不变，
            # 浏览器启发式缓存会在部署新代码后提供旧模块，与新入口混搭导致模块图
            # 实例化失败（页面永久停在"正在打开故事板…"，无任何报错、无 API 请求）。
            # .html 同理必须纳入：3D 空间面板的 iframe 地址（/editor.html?location_id=…）
            # 由宿主 JS 动态拼接、无指纹参数，且 Ctrl+F5 只强化顶层文档资源树、
            # 不覆盖动态 iframe 导航——FileResponse 默认的 etag+last-modified（无
            # Cache-Control）会让启发式缓存拿旧 editor.html 数小时不重验（2026-12-17
            # 「锚点拖拽功能没实现」事故根因：旧代码有锚点渲染、无拖拽绑定）。
            # 带指纹 ?v=<version>.<hash> 的引用内容变即 URL 变，保持启发式缓存；
            # 裸 URL 强制协商缓存（未变更时回 304，代价 ~1ms）。
            if 'v=' not in (request.url.query or ''):
                response.headers["Cache-Control"] = "no-cache"
                # FileResponse 只生成 ETag 不做条件求值，这里按其算法补 304 协商
                try:
                    stat = os.stat(file_path)
                    etag_base = str(stat.st_mtime) + "-" + str(stat.st_size)
                    etag = '"%s"' % hashlib.md5(
                        etag_base.encode(), usedforsecurity=False
                    ).hexdigest()
                    inm = request.headers.get('if-none-match')
                    if inm and etag in [t.strip() for t in inm.split(',')]:
                        return Response(status_code=304, headers=dict(response.headers))
                except OSError:
                    pass
        return response

    # 检查是否有对应的 .html 文件（支持 /admin -> admin.html）
    html_path = os.path.join(static_dir, f"{full_path}.html")
    if os.path.isfile(html_path):
        content = _get_processed_html(html_path)
        return Response(content=content, media_type="text/html")

    # Otherwise return index.html for SPA routing
    index_path = os.path.join(static_dir, "index.html")
    if os.path.exists(index_path):
        content = _get_processed_html(index_path)
        return Response(content=content, media_type="text/html")

    raise HTTPException(status_code=404, detail="Frontend not found")


if __name__ == "__main__":
    # Check if HTTPS is enabled
    https_enabled = get_config_value("server", "https", "enabled", default=False)
    if https_enabled:
        # For HTTPS, prefer https_port, fallback to port, then default
        port = get_config_value("server", "https_port") or get_config_value("server", "port", default=8000)
    else:
        # For HTTP, use port or default
        port = get_config_value("server", "port", default=8000)

    # Run database migrations on startup if enabled (只在主进程执行一次，避免 uvicorn 重新导入时再次执行)
    alembic_config = get_alembic_config()
    if alembic_config.get('auto_migrate', False):
        try:
            run_migrations()
        except Exception as e:
            logger.error(f"Database migration failed on startup: {e}")
            logger.error("Cannot start server with failed migrations. Exiting...")
            sys.exit(1)

    if https_enabled:
        # HTTPS configuration
        ssl_keyfile = os.path.join(APP_DIR, get_config_value("server", "https", "keyfile", default=""))
        ssl_certfile = os.path.join(APP_DIR, get_config_value("server", "https", "certfile", default=""))
        
        # Verify certificate files exist
        if not os.path.exists(ssl_keyfile):
            raise FileNotFoundError(f"SSL key file not found: {ssl_keyfile}")
        if not os.path.exists(ssl_certfile):
            raise FileNotFoundError(f"SSL certificate file not found: {ssl_certfile}")
        
        logger.info(f"Starting HTTPS server on port {port}")
        logger.info(f"Using SSL cert: {ssl_certfile}")
        logger.info(f"Using SSL key: {ssl_keyfile}")

        init_scheduler(app)

        uvicorn.run(
            "server:app",
            host="0.0.0.0",
            port=port,
            reload=False,
            ssl_keyfile=ssl_keyfile,
            ssl_certfile=ssl_certfile
        )
    else:
        # HTTP configuration
        logger.info(f"Starting HTTP server on port {port}")
        init_scheduler(app)

        uvicorn.run("server:app", host="0.0.0.0", port=port, reload=False)
