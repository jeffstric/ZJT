"""
Audio generation task processing
"""
import asyncio
import logging
import time
from datetime import datetime, timedelta
import uuid
import json
from typing import Optional, Dict, Any
import httpx
from model import TasksModel, AIAudioModel
from model.storyboard import StoryboardModel, StoryboardSceneModel
from model.storyboard_dialogue_audio import StoryboardDialogueAudioModel
from model.storyboard_dialogue import StoryboardDialogueModel
from config.media_file_policy import MediaFilePolicy
from config.tts_constants import TtsAudioDownloadConstants
from model.media_file_mapping import MediaFileEntity
from config.constant import (
    TASK_TYPE_GENERATE_AUDIO,
    AI_AUDIO_STATUS_PENDING,
    AI_AUDIO_STATUS_PROCESSING,
    AI_AUDIO_STATUS_COMPLETED,
    AI_AUDIO_STATUS_FAILED,
    TASK_STATUS_QUEUED,
    TASK_STATUS_PROCESSING,
    TASK_STATUS_COMPLETED,
    TASK_STATUS_FAILED,
    normalize_dialogue_tts_speed
)
from task.async_drivers.runninghub_audio_driver import RunningHubAudioConfig
from utils.index_tts_util import generate_audio, validate_emotion_vector
from utils.audio_duration_util import probe_audio_duration
from utils.media_mapping_util import extract_local_path_from_url, register_uploaded_file_mapping
from utils.project_path import resolve_upload_url_to_local_path
from utils.aigc_marking import mark_file_for_task
from utils.aigc_explicit_marker import burn_explicit_label
from model.aigc_explicit_opt_out import AigcExplicitOptOutModel
import os
from config.config_util import get_dynamic_config_value

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def _get_max_retry_count():
    """动态获取最大重试次数"""
    return get_dynamic_config_value("task_queue", "max_retry_count", default=30)

def _get_task_expire_days():
    """动态获取任务过期天数"""
    return get_dynamic_config_value("task_queue", "task_expire_days", default=7)

def _is_expire_check_enabled():
    """动态获取是否启用过期检查"""
    return get_dynamic_config_value("task_queue", "enable_expire_check", default=True)

# Get upload directory path
UPLOAD_DIR = "/home/appuser/comfyui_upload/tts/result_audio/"


async def _download_tts_audio_to_local(
    task_id, audio_filename: str, result_url: str
) -> Optional[str]:
    """
    远端 TTS 落盘的音频下载回本机标准 upload 目录（「本地加标」前置步骤）。

    默认部署下 TTS 合成委托给远端 IndexTTS 服务，WAV 落在远端磁盘，
    本机没有文件，AIGC 标识/CDN 注册/时长探测全部依赖本地文件，故先补下载。
    下载源为公网 result_url（tts.upload_url + filename，实测可下载），
    落盘目标为 resolve_upload_url_to_local_path(result_url)。

    全容错：HTTP 错误/超时/落盘失败只打 WARNING 返回 None，由调用方降级
    （保持原路径，后续 mark/burn/register 的「文件不存在则跳过」逻辑兜底），
    不阻断配音交付。异步 httpx 流式下载 + 临时文件 os.replace 原子落盘，
    try/finally 清理临时文件（AGENTS.md 红线 1/9/10）。

    Returns:
        Optional[str]: 成功返回本地绝对路径；失败或路径非法返回 None。
    """
    try:
        local_path = resolve_upload_url_to_local_path(result_url)
    except (ValueError, TypeError) as e:
        logger.warning(
            "Task %s: TTS 音频 result_url 无法解析为本地路径（%s），跳过下载: %s",
            task_id, result_url, e,
        )
        return None
    if os.path.isfile(local_path):
        return local_path

    try:
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
    except OSError as e:
        logger.warning(
            "Task %s: TTS 音频落盘目录创建失败（%s），跳过下载: %s",
            task_id, os.path.dirname(local_path), e,
        )
        return None

    # 临时文件与目标同目录，保证 os.replace 原子性（同盘）
    tmp_path = f"{local_path}.ttsdl_{os.getpid()}.tmp"
    started_at = time.monotonic()
    try:
        timeout = httpx.Timeout(TtsAudioDownloadConstants.TIMEOUT_SECONDS)
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=True,
        ) as client:
            async with client.stream("GET", result_url) as response:
                response.raise_for_status()
                content_length = response.headers.get("content-length")
                if content_length and content_length.isdigit() and \
                        int(content_length) > TtsAudioDownloadConstants.MAX_BYTES:
                    raise ValueError(
                        f"响应体超过大小上限 {TtsAudioDownloadConstants.MAX_BYTES} 字节"
                    )
                total_bytes = 0
                with open(tmp_path, "wb") as f:
                    async for chunk in response.aiter_bytes(
                        TtsAudioDownloadConstants.CHUNK_SIZE
                    ):
                        total_bytes += len(chunk)
                        if total_bytes > TtsAudioDownloadConstants.MAX_BYTES:
                            raise ValueError(
                                f"响应体超过大小上限 {TtsAudioDownloadConstants.MAX_BYTES} 字节"
                            )
                        f.write(chunk)
        os.replace(tmp_path, local_path)
        elapsed_ms = int((time.monotonic() - started_at) * 1000)
        logger.info(
            "Task %s: TTS 音频下载回本地成功 %s（%d 字节，%dms）",
            task_id, local_path, total_bytes, elapsed_ms,
        )
        return local_path
    except Exception as e:  # noqa: BLE001
        logger.warning(
            "Task %s: TTS 音频下载失败（降级为远端直链交付，不阻断）: %s",
            task_id, e,
        )
        return None
    finally:
        # 临时文件兜底清理：成功时已被 os.replace 移走，失败时清掉残留
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass


async def _ensure_local_tts_audio(
    task_id, audio_filename: str, result_url: str, audio_file_path: str
) -> str:
    """
    确保 TTS 音频在本机可用：已有本地文件则原样返回；否则下载远端音频，
    成功后切换为本地路径（供 AIGC 标识/CDN 注册/时长探测使用），
    失败保持原值（降级，不阻断交付）。

    注意：下载发生在 AIGC 标识挂点之前、无条件执行——即使 AIGC_MARK_ENABLED
    关闭或用户 opt-out 跳过标识，CDN 注册与时长探测仍受益于本地文件。
    """
    if os.path.isfile(audio_file_path):
        return audio_file_path
    downloaded = await _download_tts_audio_to_local(task_id, audio_filename, result_url)
    return downloaded or audio_file_path


async def recalc_scene_duration_if_all_completed(scene_id: int) -> Optional[float]:
    """
    把 storyboard_scene.duration 同步为「已完成选中配音」的时长之和（best-effort），
    并联动重算故事板总时长。

    best-effort 语义（2026-08-13 修复）：
    只要分镜下有一条已 COMPLETED 的选中配音，就把 duration 同步为这些已完成配音
    的累计时长。缺配音 / 处理中 / 失败 / 时长缺失的对白被忽略（与前端 buildScenePlan
    和导出 _build_scene_audio 只播放/拼接已有配音的口径一致）。
    这样「部分对白缺配音」的分镜 duration 不再卡在 LLM 估算值（估算值常 < 已完成
    配音时长，导致播放器提前切镜、音频/视频被掐断）。
    一条已完成配音都没有时返回 None，保留 LLM 估算值兜底。

    Returns:
        Optional[float]: 有已完成配音时返回写入的新 duration；无 dialogue / 无已完成配音 / 异常返回 None。
        所有异常仅记日志，不向上抛出（best-effort 联动，不阻塞调用方）。
    """
    if not scene_id:
        return None
    try:
        total = await asyncio.to_thread(
            StoryboardDialogueAudioModel.sum_selected_durations_if_all_completed, scene_id
        )
    except Exception as e:
        logger.warning(f"[scene-duration] scene={scene_id} 完成度查询失败: {e}")
        return None
    if total is None:
        # 无 dialogue 或无任何已完成配音 → 保留 LLM 估算值
        return None

    # DECIMAL(10,3) 保留毫秒精度；下限 0.1s 避免全零时长导致 0 秒分镜（播放器
    # resolveSceneSpan 已有 0.1s 下限保护，此处与之对齐，不再人为抬到 1.0s）。
    new_duration = max(0.1, round(float(total), 3))
    try:
        await asyncio.to_thread(StoryboardSceneModel.update, scene_id, duration=new_duration)
    except Exception as e:
        logger.warning(f"[scene-duration] scene={scene_id} 更新 duration={new_duration} 失败: {e}")
        return None

    # 联动重算故事板总时长
    try:
        scene = await asyncio.to_thread(StoryboardSceneModel.get_by_id, scene_id)
        storyboard_id = getattr(scene, 'storyboard_id', None) if scene else None
        if storyboard_id:
            await asyncio.to_thread(StoryboardModel.recalc_total_duration, storyboard_id)
    except Exception as e:
        logger.warning(f"[scene-duration] scene={scene_id} 联动重算故事板总时长失败: {e}")

    logger.info(
        f"[scene-duration] scene={scene_id} duration={new_duration}s (已完成配音累计 {total:.3f}s)"
    )
    return new_duration


async def _finalize_scene_duration_if_completed(ai_audio_id: int, audio_url: str) -> None:
    """
    配音生成成功后的分镜时长联动：
    1. 用 ffprobe 探测本条音频时长，回写到 storyboard_dialogue_audio.duration。
    2. 反查该音频所属 scene_id，调用 recalc_scene_duration_if_all_completed 重算分镜时长。

    纯后端联动，任何步骤失败都只记日志，不影响音频本身的成功结果。
    """
    if not audio_url:
        return

    # Step 1: 探测时长并回写
    try:
        duration = await probe_audio_duration(audio_url)
    except Exception as e:
        logger.warning(f"[scene-duration] ai_audio={ai_audio_id} 探测时长异常: {e}")
        return
    if duration is None or duration <= 0:
        logger.warning(f"[scene-duration] ai_audio={ai_audio_id} 未能获取有效时长, url={audio_url}")
        return
    try:
        await asyncio.to_thread(
            StoryboardDialogueAudioModel.update_duration_by_ai_audio_id, ai_audio_id, duration
        )
    except Exception as e:
        logger.warning(f"[scene-duration] ai_audio={ai_audio_id} 回写 duration 失败: {e}")
        return

    # Step 2: 反查 scene_id
    try:
        dialogue_audio = await asyncio.to_thread(
            StoryboardDialogueAudioModel.get_by_ai_audio_id, ai_audio_id
        )
    except Exception as e:
        logger.warning(f"[scene-duration] ai_audio={ai_audio_id} 反查 dialogue_audio 失败: {e}")
        return
    if not dialogue_audio:
        return
    dialogue_id = getattr(dialogue_audio, 'dialogue_id', None)
    if not dialogue_id:
        return
    try:
        dialogue = await asyncio.to_thread(StoryboardDialogueModel.get_by_id, dialogue_id)
    except Exception as e:
        logger.warning(f"[scene-duration] dialogue={dialogue_id} 查询失败: {e}")
        return
    if not dialogue:
        return
    scene_id = getattr(dialogue, 'scene_id', None)
    if not scene_id:
        return

    # Step 3: 判定是否全部完成，若是则重算分镜时长并联动故事板总时长
    await recalc_scene_duration_if_all_completed(scene_id)




async def _lock_scene_video_audio_on_first_voiceover(ai_audio_id: int) -> None:
    """
    配音落地后，若该分镜此前没有任何配音资产（本条是首条配音），锁定 audio_embedded=1（视频原声）。

    新音源口径（docs/storyboard/storyboard_timeline_playback.md）：audio_embedded=0 仅在
    「有配音且用户显式选了 TTS」时成立。首条配音落地即分镜从「无配音（视频原声）」进入
    「有配音」，保持视频原声、不自动切 TTS；用「配音资产总数==1」区分首条与重新生成
    （重新生成时旧资产记录仍在、总数≥2，保留用户的显式 TTS 选择）。
    best-effort：任何步骤失败只记日志，不影响配音任务的成功结果。
    """
    try:
        dialogue_audio = await asyncio.to_thread(
            StoryboardDialogueAudioModel.get_by_ai_audio_id, ai_audio_id
        )
        dialogue_id = getattr(dialogue_audio, 'dialogue_id', None) if dialogue_audio else None
        if not dialogue_id:
            return
        dialogue = await asyncio.to_thread(StoryboardDialogueModel.get_by_id, dialogue_id)
        scene_id = getattr(dialogue, 'scene_id', None) if dialogue else None
        if not scene_id:
            return
        scene = await asyncio.to_thread(StoryboardSceneModel.get_by_id, scene_id)
        if not scene or bool(getattr(scene, 'audio_embedded', False)):
            return
        asset_count = await asyncio.to_thread(
            StoryboardDialogueAudioModel.count_assets_by_scene, scene_id
        )
        if asset_count == 1:
            await asyncio.to_thread(StoryboardSceneModel.update, scene_id, audio_embedded=True)
            logger.info(
                f"[audio-source] scene={scene_id} 首条配音落地，锁定视频原声 audio_embedded=1"
            )
    except Exception as e:
        logger.warning(f"[audio-source] ai_audio={ai_audio_id} 首条配音锁定视频原声失败: {e}")


async def _submit_new_task(ai_audio):
    """
    Submit a new audio generation task (status == AI_AUDIO_STATUS_PENDING)
    
    Args:
        ai_audio: AIAudio object
    
    Returns:
        bool: True if successful, False otherwise
    """
    task_id = ai_audio.id

    # ===== E2E Mock 短路（必须在 generate_audio 之前，直接写 mock result_url）=====
    # 注意：不能放在 utils/index_tts_util.generate_audio 内部——_submit_new_task 会用
    # 本地 audio_filename 拼接 result_url 覆盖返回值，导致写库 URL 指向不存在文件。
    from task.mock_interceptor import is_mock_enabled, mock_audio
    if is_mock_enabled():
        url = mock_audio("tts")
        if url:
            AIAudioModel.update(task_id, status=AI_AUDIO_STATUS_COMPLETED,
                                result_url=url, message="[MOCK] 音频生成成功")
            StoryboardDialogueAudioModel.update_audio_url_by_ai_audio_id(task_id, url)
            TasksModel.update_by_task_id(task_id, status=TASK_STATUS_COMPLETED)
            logger.info(f"[MOCK] audio tts short-circuit task={task_id} url={url}")
            # Mock 场景同样联动分镜时长（保证 E2E 测试覆盖）
            try:
                await _finalize_scene_duration_if_completed(task_id, url)
            except Exception as e:
                logger.warning(f"[MOCK] task={task_id}: 分镜时长联动失败: {e}")
            try:
                await _lock_scene_video_audio_on_first_voiceover(task_id)
            except Exception as e:
                logger.warning(f"[MOCK] task={task_id}: 音源锁定联动失败: {e}")
            return True
    # =====================================================================

    try:
        AIAudioModel.update(task_id, status=AI_AUDIO_STATUS_PROCESSING, message="任务处理中")
        TasksModel.update_by_task_id(task_id, status=TASK_STATUS_PROCESSING)
        # Prepare parameters for generate_audio
        text = ai_audio.text
        
        # Get reference audio path
        spk_audio_path = ai_audio.ref_path
        if not spk_audio_path:
            logger.error(f"Task {task_id}: No reference audio path provided")
            AIAudioModel.update(task_id, status=AI_AUDIO_STATUS_FAILED, message="缺少参考音频")
            TasksModel.update_by_task_id(task_id, status=TASK_STATUS_FAILED)
            return False
        
        
        # Get emotion control parameters
        emo_control_method = ai_audio.emo_control_method or 0
        emo_ref_path = None
        emo_weight = ai_audio.emo_weight if ai_audio.emo_weight is not None else 1.0
        emo_vec = None
        emo_text = ai_audio.emo_text
        # 语速（1.0 正常，>1 更快），由 generate_audio 内换算为 IndexTTS duration_factor
        speed = normalize_dialogue_tts_speed(getattr(ai_audio, 'speed', None))
        
        # Handle emotion reference audio path
        if emo_control_method == 1 and ai_audio.emo_ref_path:
            emo_ref_path = ai_audio.emo_ref_path
        
        # Handle emotion vector
        if emo_control_method == 2 and ai_audio.emo_vec:
            try:
                # Parse emotion vector from comma-separated string
                if isinstance(ai_audio.emo_vec, str):
                    emo_vec = [float(x.strip()) for x in ai_audio.emo_vec.split(',')]
                else:
                    emo_vec = ai_audio.emo_vec
                
                # Validate emotion vector
                is_valid, error_msg = validate_emotion_vector(emo_vec)
                if not is_valid:
                    logger.error(f"Task {task_id}: Invalid emotion vector - {error_msg}")
                    AIAudioModel.update(task_id, status=AI_AUDIO_STATUS_FAILED, message=error_msg)
                    TasksModel.update_by_task_id(task_id, status=TASK_STATUS_FAILED)
                    return False
            except Exception as e:
                logger.error(f"Task {task_id}: Failed to parse emotion vector - {str(e)}")
                AIAudioModel.update(task_id, status=AI_AUDIO_STATUS_FAILED, message=f"情感向量解析失败: {str(e)}")
                TasksModel.update_by_task_id(task_id, status=TASK_STATUS_FAILED)
                return False
        
        # Prepare target path for generated audio
        # os.makedirs(UPLOAD_DIR, exist_ok=True)
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        unique_id = str(uuid.uuid4())[:8]
        audio_filename = f"audio_{timestamp}_{unique_id}.wav"
        result_path = os.path.join(UPLOAD_DIR, audio_filename)
        
        logger.info(
            f"Task {task_id}: Calling generate_audio with text='{text[:50]}...', "
            f"emo_control_method={emo_control_method}, emo_vec={emo_vec!r}, "
            f"emo_weight={emo_weight}, result_path={result_path}"
        )
        logger.info(
            "[dialogue-emotion][audio-task] task_id=%s emo_control_method=%s emo_vec=%r "
            "emo_text=%r text_preview=%r",
            task_id,
            emo_control_method,
            emo_vec if emo_vec is not None else ai_audio.emo_vec,
            emo_text,
            (text[:40] + "...") if len(text) > 40 else text,
        )
        
        # Call generate_audio utility
        success, audio_path_or_error = await generate_audio(
            text=text,
            spk_audio_path=spk_audio_path,
            emo_control_method=emo_control_method,
            emo_ref_path=emo_ref_path,
            emo_weight=emo_weight,
            emo_vec=emo_vec,
            emo_text=emo_text,
            result_path=result_path,
            speed=speed
        )
        
        if not success:
            logger.error(f"Task {task_id}: Audio generation failed - {audio_path_or_error}")
            AIAudioModel.update(task_id, status=AI_AUDIO_STATUS_FAILED, message=audio_path_or_error)
            TasksModel.update_by_task_id(task_id, status=TASK_STATUS_FAILED)
            return False
        
        audio_file_path = audio_path_or_error or result_path

        logger.info(f"Task {task_id}: Audio saved to {audio_file_path}")

        # 落库播放 URL（提前构造，供下方「本地加标」下载与末尾落库共用）
        upload_url = get_dynamic_config_value("tts", "upload_url")
        result_url = f"{upload_url}{audio_filename}"

        # 本地加标（远端 TTS 落盘场景）：本机无音频文件时先下载回标准 upload
        # 目录，让下方 AIGC 两层标识、CDN 注册、分镜时长探测在 Windows/
        # 无共享卷环境也能真正执行。失败降级保持原路径，不阻断交付。
        audio_file_path = await _ensure_local_tts_audio(
            task_id, audio_filename, result_url, audio_file_path
        )

        # AIGC 标识（深度合成合规）：隐式元数据 + L1 显式开头节奏提示（第4条），
        # 与 volcengine_tts_service._write_file 同口径；须在下方 CDN 注册/上传前
        # 完成，保证云端对象与本地文件一致带标。用户 opt-out（第9条留痕）跳过显式。
        # 同步子进程/DB 调用放工作线程防阻塞事件循环；全容错不阻断交付。
        try:
            tts_uid = getattr(ai_audio, 'user_id', None)
            await asyncio.to_thread(mark_file_for_task, audio_file_path, audio_filename, 'audio')
            opted_out = await asyncio.to_thread(
                AigcExplicitOptOutModel.has_opt_out_user, tts_uid) if tts_uid else False
            if not opted_out:
                await asyncio.to_thread(
                    burn_explicit_label, audio_file_path, audio_filename, 'audio', tts_uid)
            else:
                logger.info(
                    f"Task {task_id}: AIGC 显式标识跳过（用户已申请全局关闭，第9条留痕）: "
                    f"{audio_filename} (user={tts_uid})")
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Task {task_id}: AIGC 标识写入异常(不阻断交付): {e}")

        # 配音结果注册 CDN mapping 并异步上传七牛：此前 /upload/tts/ 从不建
        # mapping，音频播放全部从本机经 frp 隧道全量吐出。注册后
        # cdn_redirect_middleware 会把后续访问 302 到七牛。同步 DB 调用放入
        # 工作线程避免阻塞事件循环；register 内部吞异常，注册失败不影响配音任务。
        tts_local_rel = extract_local_path_from_url(result_url)
        if tts_local_rel:
            # 部署前提：音频由远端 TTS 服务落盘，本服务需通过共享卷/符号链接
            # 让 <项目根>/upload/tts/result_audio/ 可读到同一批文件（见
            # docs/backend/upload_cdn_mapping.md）。本地不存在时跳过注册，
            # 避免产出 cloud_path 永远为 NULL 的死记录（播放仍走本地直出回退）。
            def _tts_file_exists(rel_path: str) -> bool:
                try:
                    return os.path.isfile(resolve_upload_url_to_local_path(rel_path))
                except Exception:
                    return False
            if await asyncio.to_thread(_tts_file_exists, tts_local_rel):
                await asyncio.to_thread(
                    register_uploaded_file_mapping,
                    None,
                    tts_local_rel,
                    MediaFileEntity.TTS,
                    MediaFilePolicy.NEVER_EXPIRE,
                    task_id,
                )
            else:
                logger.info(
                    "Task %s: TTS 音频本地不可读（%s），跳过 CDN 注册——请检查 TTS 落盘目录"
                    "与本服务 upload 目录的共享卷配置", task_id, tts_local_rel
                )

        # Update database with result
        AIAudioModel.update(task_id, status=AI_AUDIO_STATUS_COMPLETED, result_url=result_url, message="音频生成成功")
        StoryboardDialogueAudioModel.update_audio_url_by_ai_audio_id(task_id, result_url)
        TasksModel.update_by_task_id(task_id, status=TASK_STATUS_COMPLETED)

        # 联动分镜时长：探测本条音频时长，若该分镜所有配音已完成则重算分镜时长
        try:
            await _finalize_scene_duration_if_completed(task_id, result_url)
        except Exception as e:
            logger.warning(f"Task {task_id}: 分镜时长联动失败, 不影响音频结果: {e}")

        # 音源口径联动：首条配音落地时锁定视频原声（不自动切 TTS）
        try:
            await _lock_scene_video_audio_on_first_voiceover(task_id)
        except Exception as e:
            logger.warning(f"Task {task_id}: 音源锁定联动失败, 不影响音频结果: {e}")

        logger.info(f"Task {task_id}: Audio generation completed successfully")
        return True
        
    except Exception as e:
        logger.error(f"Task {task_id}: Failed to submit audio generation task - {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        return False


def calculate_next_retry_delay(try_count):
    """
    Calculate next retry delay time
    
    Args:
        try_count: Number of attempts made
    
    Returns:
        Delay in seconds, maximum 360 seconds
    """
    base_delay = 3
    max_delay = 360
    delay_seconds = base_delay * (2 ** (try_count - 1))
    return min(delay_seconds, max_delay)


def _check_task_expiration(task):
    """
    检查任务是否已过期
    
    Args:
        task: Task对象
    
    Returns:
        bool: True表示任务已过期
    """
    if not _is_expire_check_enabled():
        return False
    
    if not task.created_at:
        return False
    
    task_age = datetime.now() - task.created_at
    if task_age.days >= _get_task_expire_days():
        logger.warning(f"Task {task.task_id} expired (created {task_age.days} days ago)")
        return True
    
    return False


def _check_max_retry_exceeded(task):
    """
    检查任务是否超过最大重试次数
    
    Args:
        task: Task对象
    
    Returns:
        bool: True表示超过最大重试次数
    """
    if task.try_count and task.try_count >= _get_max_retry_count():
        logger.warning(f"Task {task.task_id} exceeded max retry count ({task.try_count}/{_get_max_retry_count()})")
        return True
    
    return False


async def process_generate_audio(task):
    """Process audio generation task logic"""
    try:
        logger.info(f"Processing audio generation task: {task.task_id}")
        ai_audio = AIAudioModel.get_by_id(task.task_id)
        logger.info(f"AI audio {task.task_id} is {ai_audio}")
        
        if not ai_audio:
            logger.error(f"Failed to get AI audio record by ID {task.task_id}")
            return False
        
        status = ai_audio.status
        
        if status == AI_AUDIO_STATUS_PENDING:
            return await _submit_new_task(ai_audio)
        else:
            logger.warning(f"Unexpected status {status} for task {task.task_id}")
            return False
        
    except Exception as e:
        logger.error(f"Failed to process video generation task: {str(e)}")
        return False


async def process_task_with_retry(task_type, process_func):
    """
    Generic task processing function with retry logic
    
    Args:
        task_type: Task type
        process_func: Specific task processing function
    
    Returns:
        Tuple of (has_task, process_result)
    """
    try:
        # Query tasks by type with status 0 (队列中) or 1 (处理中)
        tasks = TasksModel.list_by_type_and_status(task_type, status_list=[0])
        
        if not tasks:
            logger.info(f"No pending {task_type} tasks with status 0")
            return False, False
        
        logger.info(f"Found {len(tasks)} tasks to process for type: {task_type}")
        
        # Loop through all tasks
        processed_count = 0
        success_count = 0
        expired_count = 0
        
        for task in tasks:
            try:
                logger.info(f"Start processing task: {task.task_id}, status: {task.status}, try_count: {task.try_count}")
                
                # 检查任务是否过期
                if _check_task_expiration(task):
                    TasksModel.update_by_task_id(task.task_id, status=TASK_STATUS_FAILED)
                    AIAudioModel.update(task.task_id, status=AI_AUDIO_STATUS_FAILED, message="任务已过期")
                    expired_count += 1
                    logger.info(f"Task {task.task_id} marked as expired")
                    continue
                
                # 检查是否超过最大重试次数
                if _check_max_retry_exceeded(task):
                    TasksModel.update_by_task_id(task.task_id, status=TASK_STATUS_FAILED)
                    AIAudioModel.update(task.task_id, status=AI_AUDIO_STATUS_FAILED, message=f"超过最大重试次数({_get_max_retry_count()})")
                    expired_count += 1
                    logger.info(f"Task {task.task_id} marked as failed due to max retry exceeded")
                    continue
                
                # Update status to 1 (处理中) if it's 0 (队列中)
                if task.status == TASK_STATUS_QUEUED:
                    TasksModel.update_by_task_id(task.task_id, status=TASK_STATUS_PROCESSING)
                    logger.info(f"Updated task {task.task_id} status to TASK_STATUS_PROCESSING (处理中)")
                
                # Call the specific processing function
                success = await process_func(task)
                processed_count += 1
                
                if success:
                    logger.info(f"Task completed successfully: {task.task_id}")
                    success_count += 1
                else:
                    # Failed - increment retry count and update status to -1 (处理失败)
                    new_try_count = (task.try_count or 0) + 1
                    delay_seconds = calculate_next_retry_delay(new_try_count)
                    next_trigger = datetime.now() + timedelta(seconds=delay_seconds)
                    
                    TasksModel.update_by_task_id(
                        task.task_id,
                        try_count=new_try_count,
                        next_trigger=next_trigger
                    )
                    logger.info(f"Task failed: {task.task_id}, retry count: {new_try_count}, status: -1 (处理失败), next trigger: {next_trigger}")
                    
            except Exception as e:
                logger.error(f"Error processing task {task.task_id}: {str(e)}")
                import traceback
                logger.error(traceback.format_exc())
                new_try_count = (task.try_count or 0) + 1
                delay_seconds = calculate_next_retry_delay(new_try_count)
                next_trigger = datetime.now() + timedelta(seconds=delay_seconds)
                TasksModel.update_by_task_id(
                    task.task_id,
                    try_count=new_try_count,
                    next_trigger=next_trigger,
                )
                logger.info(
                    f"Task exception backoff: {task.task_id}, retry count: {new_try_count}, next trigger: {next_trigger}"
                )
                
        logger.info(f"Summary: processed={processed_count}, succeeded={success_count}, expired={expired_count}")
        return processed_count > 0, success_count > 0
            
    except Exception as e:
        logger.error(f"Task processing error: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        return False, False


async def generate_audio_task(app=None):
    """Audio generation task entry point"""
    await process_task_with_retry(TASK_TYPE_GENERATE_AUDIO, process_generate_audio)





def _parse_voice_analysis_json(result_text: str) -> Optional[dict]:
    """从 LLM 原文取出音色分析 JSON。容忍 ```json 围栏和前后说明文字。"""
    text = (result_text or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    candidates = [text]
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        candidates.append(text[start:end + 1])
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _voice_analysis_fallback(character_data: Dict[str, Any]) -> Dict[str, Any]:
    """LLM 失败时的通用指纹。analysis_failed 让「自动生成」接口返回失败，不把兜底文案当成功。"""
    return {
        "can_speak_human_language": True,
        "voice_type": "human",
        "voice_description": "一位成年人的自然声音，音色真实干净，语气平静亲和，吐字清晰，语速适中，录音干净清晰，像在耳边近距离说话",
        "voice_desc": "一位成年人的自然声音，音色干净清晰，语速适中，语气平静。",
        "sample_text": f"大家好，我是{character_data.get('name', '角色')}。",
        "analysis_failed": True,
    }


async def _analyze_character_voice_capability(
    character_data: Dict[str, Any],
    model: Optional[str] = None,
    vendor_id: Optional[int] = None,
    auth_token: Optional[str] = None,
    model_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    使用 LLM 智能分析角色发声能力和音色特征

    Args:
        character_data: 角色数据字典
        model: LLM 模型名称（可选，未提供时使用默认模型）
        vendor_id: 供应商 ID（可选）

    Returns:
        dict: {
            "can_speak_human_language": bool,
            "voice_type": str,
            "voice_description": str,
            "sample_text": str
        }
    """
    if not character_data:
        return {
            "can_speak_human_language": True,
            "voice_type": "human",
            "voice_description": "一位成年人的自然声音，音色真实干净，语气平静亲和，吐字清晰，语速适中，录音干净清晰，像在耳边近距离说话",
            "voice_desc": "一位成年人的自然声音，音色干净清晰，语速适中，语气平静。",
            "sample_text": "大家好，我是角色。"
        }

    # 如果没有提供 model，使用默认模型
    if not model:
        model = "qwen3.5-plus"

    field_mapping = {
        'name': '角色名',
        'age': '年龄',
        'identity': '身份',
        'appearance': '外貌',
        'personality': '性格',
        'behavior': '行为习惯',
        'other_info': '补充设定',
    }
    character_lines = []
    for key, label in field_mapping.items():
        value = character_data.get(key)
        if value and str(value).strip():
            character_lines.append(f"{label}：{str(value).strip()}")

    if not character_lines:
        return {
            "can_speak_human_language": True,
            "voice_type": "human",
            "voice_description": "一位成年人的自然声音，音色真实干净，语气平静亲和，吐字清晰，语速适中，录音干净清晰，像在耳边近距离说话",
            "voice_desc": "一位成年人的自然声音，音色干净清晰，语速适中，语气平静。",
            "sample_text": f"大家好，我是{character_data.get('name', '角色')}。"
        }

    system_prompt = (
        "你是一位专业的声音设计师。请分析以下角色信息，判断该角色能否说人话，以及应该使用什么样的声音。\n\n"
        "请严格按照以下JSON格式输出，不要输出任何其他内容：\n"
        "{\n"
        '  "can_speak_human_language": true/false,\n'
        '  "voice_type": "human" | "dog" | "cat" | "bird" | "other_animal" | "machine" | "nature",\n'
        '  "voice_description": "音色描述（用于TTS提示词，60~100字）",\n'
        '  "voice_desc": "角色声学音色指纹（用于视频生成提示词，30~60字）",\n'
        '  "sample_text": "示例文本（人话或动物叫声）"\n'
        "}\n\n"
        "判断规则：\n"
        "1. 如果角色明确说明\"会说话\"、\"能说人话\"→ can_speak_human_language=true\n"
        "2. 如果角色是普通动物且无特殊说明→ can_speak_human_language=false\n"
        "3. 如果角色是\"修炼成精\"、\"童话故事中的xxx\"→ can_speak_human_language=true\n\n"
        "重要要求：\n"
        "4. voice_description（能说人话的角色）必须是一段丰富的音色人设描述，长度60~100字。"
        "该描述会直接传给 VoxCPM2 声音设计模型，描述越具体，生成音色越稳定；"
        "一句笼统的短描述会导致每次生成结果随机漂移。必须依次覆盖以下要素：\n"
        "   - 人口属性：性别、年龄段（如\"六十岁左右的北方老先生\"）；"
        "若角色设定包含地域/方言线索则明确写出（如\"说话带东北口音\"\"带粤语口音的普通话\"），没有线索则不要编造\n"
        "   - 音色质感：音高与音色特征（如\"声音低沉浑厚、略带沙哑\"\"清亮稚嫩\"\"有磁性\"）\n"
        "   - 个性气质：性格带来的说话感觉（如\"透着长者的沉稳和蔼\"\"俏皮灵动、爱撒娇\"\"威严不容置疑\"）\n"
        "   - 说话风格：语速快慢、音量、说话方式（如\"语速偏慢，字字清晰像在讲往事\"\"语速轻快像闺蜜聊天\"）\n"
        "   - 录音质感：以\"录音干净清晰，像在耳边近距离说话\"收尾，保证生成音质稳定\n"
        "   - 音色必须与角色外观、年龄、身份一致（壮硕粗犷的角色配低沉厚重的声音，"
        "瘦弱年轻的角色配清亮轻快的声音），不能与形象矛盾\n"
        "   - 总体语气保持平静自然：参考音频用于后续声音克隆，不要描述激烈起伏的情绪\n"
        "   ✅ 合格示例：\"一位六十岁左右的北方老先生，说话带明显的东北口音，声音低沉浑厚、略带沙哑，"
        "透着长者的沉稳和蔼，语速偏慢，字字清晰像在讲往事，录音干净清晰，像在耳边近距离说话。\"\n"
        "   ❌ 禁止示例：\"30岁左右的成熟男性，声音沉稳有力\"（过短，缺少口音/质感/个性/语速/录音要素）\n"
        "   - 不能说人话的动物角色：voice_description 简要描述声音特点即可（如\"小型犬的清脆叫声\"）\n\n"
        "5. voice_desc（能说人话的角色）是注入视频生成提示词的角色音色指纹，与 voice_description 的区别：\n"
        "   - 只写【恒定的声学基色】：性别与年龄段、音高、音色质感、音量、语速，30~60字一句话\n"
        "   - 音色必须与角色外观、年龄、身份一致（声音是画面人物发出来的）\n"
        "   - 严禁写入以下内容（它们由每场戏的剧本和视频提示词现场决定，写进指纹会导致"
        "提示词冗长、注意力分散、跨镜头音色漂移）：\n"
        "     * 体型外貌与肢体动作（如\"微胖\"\"叉腰挺肚\"）\n"
        "     * 录音质感（如\"录音干净清晰\"——那是 TTS 专用要素）\n"
        "     * 按对象/情境切换的说话方式（如\"对下属嗓门拔高、对领导压低谄媚\"——情境语气"
        "由视频提示词按剧情现场叠加，指纹只管基色）\n"
        "     * 口头禅、称呼语、台词内容\n"
        "   - 情绪克制：只写语气习惯（如\"威严\"\"急躁\"），不写具体情绪状态（如\"愤怒地\"）\n"
        "   ✅ 合格示例：\"四十岁出头的北方中年男性，声音洪亮粗厚、略带沙哑，音量偏大，"
        "语速偏快，语气习惯性强硬命令。\"\n"
        "   - 不能说人话的动物角色：voice_desc 简要描述叫声特点即可\n\n"
        "6. sample_text 生成规则：\n"
        "   - 能说人话（人类/会说话的动物）→ 必须包含年龄和性别信息的自我介绍（20-40字）\n"
        "     * 格式参考：\"大家好，我是{角色名}，今年{年龄}岁，是一位{性别}，是{身份}。很高兴在这个故事里与你相遇。\"\n"
        "     * 如果角色信息中没有明确年龄，根据身份和外貌推断（如少年约15-18岁，青年约20-30岁）\n"
        "     * 如果角色信息中没有明确性别，根据身份和外貌推断\n"
        "   - 不能说人话（普通动物）→ 生成对应的声音（狗=汪汪汪，猫=喵喵喵，15-20字）"
    )

    user_prompt = "请根据以下角色信息，生成音色分析：\n\n" + "\n".join(character_lines) + "\n\n请直接输出JSON："

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    try:
        from llm.llm_client_factory import get_llm_client

        llm_client = get_llm_client(model, vendor_id=vendor_id)
        response = await asyncio.to_thread(
            llm_client.call_api,
            model=model,
            messages=messages,
            temperature=0.3,
            max_tokens=1500,
            auth_token=auth_token,
            vendor_id=vendor_id,
            model_id=model_id,
        )

        result_text = response.choices[0].message.content.strip() if response and response.choices else ""
        result_json = _parse_voice_analysis_json(result_text)
        if result_json:
            logger.info(f"LLM 生成角色音色分析成功: {result_json}")
            return result_json
        logger.warning(f"LLM 返回的不是有效JSON: {result_text}")

    except Exception as e:
        logger.warning(f"LLM 生成音色分析失败: {e}")

    return _voice_analysis_fallback(character_data)


async def analyze_character_voice(character_data: Dict[str, Any],
                                  model: Optional[str] = None,
                                  vendor_id: Optional[int] = None,
                                  auth_token: Optional[str] = None,
                                  model_id: Optional[int] = None) -> Dict[str, Any]:
    """公开封装：按角色人设做 LLM 音色分析。

    「生成参考音频」与「自动生成音色描述」共用同一次分析结果：
    voice_description 既是 TTS 风格提示词，也是角色声学音色指纹（character.voice_desc）。
    调用方持有多消费需求时应调用本函数一次自行派生，避免分别调
    build_character_audio_style_prompt / build_character_audio_text 造成重复 LLM 调用。
    """
    return await _analyze_character_voice_capability(
        character_data,
        model=model,
        vendor_id=vendor_id,
        auth_token=auth_token,
        model_id=model_id,
    )


async def build_character_audio_text(
    character_data: Dict[str, Any],
    custom_text: Optional[str],
    model: Optional[str] = None,
    vendor_id: Optional[int] = None
) -> str:
    """
    构建角色音频文本（使用 LLM 智能判断角色发声类型）

    Args:
        character_data: 角色数据字典
        custom_text: 自定义文本（可选）
        model: LLM 模型名称（可选）
        vendor_id: 供应商 ID（可选）

    Returns:
        str: 音频文本
    """
    if custom_text and custom_text.strip():
        return custom_text.strip()

    voice_analysis = await _analyze_character_voice_capability(character_data, model, vendor_id)
    return voice_analysis.get('sample_text', f"大家好，我是{character_data.get('name', '角色')}。")


async def build_character_audio_style_prompt(
    character_data: Dict[str, Any],
    custom_prompt: Optional[str],
    model: Optional[str] = None,
    vendor_id: Optional[int] = None
) -> str:
    """
    构建角色音色风格提示词（使用 LLM 智能判断角色发声类型）
    如果用户提供了自定义提示词，直接返回；
    否则调用 LLM 根据角色信息自动生成专业的音色描述。

    Args:
        character_data: 角色数据字典
        custom_prompt: 自定义提示词（可选）
        model: LLM 模型名称（可选）
        vendor_id: 供应商 ID（可选）

    Returns:
        str: 音色风格提示词
    """
    if custom_prompt and custom_prompt.strip():
        return custom_prompt.strip()

    if not character_data:
        return RunningHubAudioConfig.AUDIO_STYLE_DEFAULT_PROMPT

    voice_analysis = await _analyze_character_voice_capability(character_data, model, vendor_id)
    return voice_analysis.get('voice_description', RunningHubAudioConfig.AUDIO_STYLE_DEFAULT_PROMPT)
