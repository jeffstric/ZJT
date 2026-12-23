"""场景宽幅环境参考图：由默认照片生成 21:9 球面展开（equirectangular）全景，供同场景分镜复用。

与顶视图并列存 ``location.reference_images``，``source=scene_photo_wide``，以
``source_photo_url`` 保鲜源照片、以 ``style_version`` 标识画法版本（画法换代时旧条目自动失效重做）。
提示词采用与画布全景节点同款的 equirectangular 技术后缀并硬性禁止任何人物；生成图只补
陈设、材质与色调（镜头透视以机位与清单为准，使用说明里明确告知模型不要照抄球面投影弯曲）。

时序与顶视图一致：场景照片落库后 fire-and-forget 预生成；ensure 端点可触发后台
生成；生图注入侧未就绪时本次不加宽幅图并触发后台补建，绝不等待。所有 DB、下载、
压缩和生图驱动调用都在后台 worker 的同步函数里，异步层只负责 ``to_thread``。
"""
import asyncio
import logging
import os
import shutil
import sys
import threading
import time
import uuid
from datetime import datetime
from typing import Any, Dict, Optional, Set

import httpx
from PIL import Image

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

from config.constant import (
    AI_TOOL_STATUS_COMPLETED,
    ASSET_LIST_DB_QUERY_TIMEOUT,
    ASSET_MUTATION_DB_TIMEOUT,
    GRID_IMAGE_DOWNLOAD_TIMEOUT,
    SCENE_WIDE_USAGE_NOTE,
    StoryboardAutoGenerateConstants,
    StoryboardFeatureFlags,
)
from config.unified_config import UnifiedConfigRegistry
from model.ai_tools import AIToolsModel
from model.location import LocationModel
from script_writer_core.mcp_tool import edit_image
from services.vl_gateway import resolve_upload_path
from utils.image_compressor import compress_image_to_limit
from utils.project_path import get_project_path, get_upload_dir

from .scene_plate_angle_cache import (
    find_scene_photo_wide,
    merge_scene_photo_wide,
    scene_photo_wide_record,
)
from .scene_photo_topview_service import (
    _field,
    _normalize_photo,
    _submit_identity,
    _tool_result_url,
)

logger = logging.getLogger(__name__)

_WIDE_SUBDIR = StoryboardAutoGenerateConstants.SCENE_WIDE_UPLOAD_SUBDIR
_AUTO_WIDE_INFLIGHT: Set[int] = set()
# 仅保护本进程内存 set 的微秒级增删（纯内存无 IO/无 await），跨进程防重不依赖它。
_INFLIGHT_SET_LOCK = threading.Lock()
_AUTO_WIDE_SEMAPHORE = asyncio.Semaphore(
    StoryboardAutoGenerateConstants.SCENE_WIDE_AUTO_MAX_CONCURRENT
)

# 跨进程防重锁目录：data/runtime/scene_wide_locks（已在 .gitignore 忽略，不在根目录/upload 下）。
# 锁文件永不删除、文件名按 location_id 固定；锁在文件远端字节处由 OS 内核维护，
# 持有者进程崩溃/被杀时内核自动释放锁，绝不残留死锁文件。
_WIDE_LOCK_DIR = get_project_path(os.path.join("data", "runtime", "scene_wide_locks"))
_WIDE_LOCK_BYTE_OFFSET = 1048576


def _wide_enabled() -> bool:
    return bool(StoryboardFeatureFlags.SCENE_WIDE_REFERENCE_ENABLED)


def _resolve_wide_task_type_id() -> int:
    """取支持 21:9 的指定模型 task_id；模型缺失/禁用/不支持 21:9 时抛 ValueError（提交前拦截）。"""
    task_id = int(StoryboardAutoGenerateConstants.SCENE_WIDE_TASK_TYPE_ID)
    cfg = UnifiedConfigRegistry.get_by_id(task_id)
    ratio = StoryboardAutoGenerateConstants.SCENE_WIDE_RATIO
    if cfg is None or not getattr(cfg, "enabled", True):
        raise ValueError(f"宽幅环境图指定模型 {task_id} 不存在或未启用")
    ratios = getattr(cfg, "supported_ratios", None) or []
    if ratio not in ratios:
        raise ValueError(f"宽幅环境图模型 {task_id} 不支持 {ratio}")
    return task_id


def _assert_wide_pixel_ratio(image_path: str) -> None:
    """按真实像素校验结果宽高比为宽幅比例；不符抛 RuntimeError 由上层放弃落库并清理文件。"""
    try:
        with Image.open(image_path) as im:
            w, h = int(im.size[0]), int(im.size[1])
    except Exception as exc:
        raise RuntimeError(f"无法读取宽幅图尺寸: {exc}") from exc
    ratio = StoryboardAutoGenerateConstants.SCENE_WIDE_RATIO
    w_part, h_part = ratio.split(":")
    expected = float(w_part) / float(h_part)
    actual = (w / h) if w > 0 and h > 0 else 0.0
    tolerance = float(StoryboardAutoGenerateConstants.SCENE_WIDE_RATIO_TOLERANCE)
    if w <= h or abs(actual - expected) / expected > tolerance:
        raise RuntimeError(f"宽幅图实际尺寸 {w}x{h} 不符合比例 {ratio}，已放弃落库")


def find_usable_scene_wide(location: Any) -> Optional[Dict[str, Any]]:
    """读取当前场景可用的宽幅环境图；无默认照片或源照片已变返回 None。"""
    if location is None or not _wide_enabled():
        return None
    photo = _normalize_photo(_field(location, "reference_image"))
    if not photo:
        return None
    return find_scene_photo_wide(_field(location, "reference_images"), photo)


def scene_wide_state(location: Any) -> Dict[str, Any]:
    """ensure 端点与注入侧共用的状态：ready / missing / disabled。"""
    if not _wide_enabled():
        return {"status": "disabled"}
    if location is None:
        return {"status": "missing"}
    entry = find_usable_scene_wide(location)
    if entry:
        return {
            "status": "ready",
            "url": str(entry.get("url") or "").strip(),
            "source_photo_url": str(entry.get("source_photo_url") or "").strip(),
            "generated_at": str(entry.get("generated_at") or ""),
            # 前端非 ES 模块入口（如画布分镜生图）直接取后端同一份使用说明，避免文案漂移
            "usage_note": SCENE_WIDE_USAGE_NOTE,
        }
    return {"status": "missing"}


def _stage_wide_result(result_url: str) -> Optional[str]:
    """把生成结果复制/下载到本服务拥有的 staging 文件；失败不遗留半文件。"""
    relative = str(result_url or "").strip().replace("\\", "/")
    if not relative:
        return None
    output_dir = os.path.join(get_upload_dir(), *_WIDE_SUBDIR)
    os.makedirs(output_dir, exist_ok=True)
    destination = os.path.join(output_dir, f"scene_photo_wide_{uuid.uuid4().hex}.png")
    try:
        if relative.lower().startswith(("http://", "https://")):
            with httpx.Client(
                timeout=float(GRID_IMAGE_DOWNLOAD_TIMEOUT), verify=False, trust_env=False
            ) as client:
                response = client.get(relative)
                response.raise_for_status()
            with open(destination, "wb") as handle:
                handle.write(response.content)
            return destination
        resolved, _error = resolve_upload_path(relative, user_id=None)
        if not resolved or not os.path.isfile(resolved):
            return None
        shutil.copy2(resolved, destination)
        return destination
    except Exception:
        try:
            if os.path.exists(destination):
                os.unlink(destination)
        except OSError:
            logger.warning("清理宽幅图 staging 失败: %s", destination, exc_info=True)
        raise


def _compress_wide_result(staged_path: str) -> str:
    """按体积保质压缩，保留像素；返回本次实际使用的路径（可能是 .jpg）。"""
    output_dir = os.path.dirname(staged_path)
    compressed_target = os.path.join(
        output_dir, f"scene_photo_wide_{uuid.uuid4().hex}.jpg"
    )
    ok, result_path, error = compress_image_to_limit(
        staged_path,
        max_size_mb=float(StoryboardAutoGenerateConstants.SCENE_WIDE_MAX_SIZE_MB),
        output_path=compressed_target,
        quality_start=95,
        quality_min=int(StoryboardAutoGenerateConstants.SCENE_WIDE_JPEG_QUALITY_MIN),
    )
    if not ok or not result_path or not os.path.isfile(result_path):
        raise RuntimeError(str(error or "宽幅图压缩失败"))
    if os.path.abspath(result_path) != os.path.abspath(staged_path):
        try:
            os.unlink(staged_path)
        except FileNotFoundError:
            pass
    return result_path


def _remove_owned(paths: Set[str]) -> None:
    """只清理本服务这次新建、且尚未正式落库的文件。"""
    for path in paths:
        try:
            if path and os.path.exists(path):
                os.unlink(path)
        except OSError:
            logger.warning("清理未落库宽幅图失败: %s", path, exc_info=True)


def generate_scene_wide_sync(location_id: int, auth_token: str = "") -> Dict[str, Any]:
    """同步生成一张场景宽幅图并落库；调用方必须 to_thread 包装。

    返回 ready / skipped / failed；任何失败均不阻断分镜生图。轮询有内层硬超时，
    外层 wait_for 超时后同步线程也能自行退出。
    """
    if not _wide_enabled():
        return {"status": "skipped", "error": "disabled"}
    try:
        location = LocationModel.get_by_id(int(location_id))
    except Exception as exc:
        logger.warning("[scene-wide] location=%s 读取失败: %s", location_id, exc)
        return {"status": "failed", "error": str(exc)[:200]}
    if location is None:
        return {"status": "failed", "error": "场景不存在"}

    photo = _normalize_photo(_field(location, "reference_image"))
    if not photo:
        return {"status": "skipped", "error": "场景没有默认照片"}
    existing = find_usable_scene_wide(location)
    if existing:
        return {"status": "ready", "url": str(existing.get("url") or "").strip(), "reused": True}

    # 场景照片属于共享目录，必须 user_id=None；且先确认本机有文件再提交，避免先扣算力。
    resolved, _error = resolve_upload_path(photo, user_id=None)
    if not resolved or not os.path.isfile(resolved):
        logger.warning("[scene-wide] location=%s 默认照片在本机不存在，跳过: %s", location_id, photo)
        return {"status": "skipped", "error": "默认照片在本机不存在"}

    # 先校验指定模型支持 21:9 再提交：不支持时直接跳过，不扣算力、绝不回退给其它比例模型。
    try:
        wide_task_type = _resolve_wide_task_type_id()
    except Exception as exc:
        logger.warning("[scene-wide] location=%s 模型比例校验未通过（跳过提交）: %s", location_id, exc)
        return {"status": "skipped", "error": str(exc)[:200]}

    submit_user_id, token = _submit_identity(location, auth_token)
    if not token:
        logger.warning(
            "[scene-wide] location=%s 无有效请求者令牌，跳过本次生成（不回退场景主人令牌，不扣费）",
            location_id,
        )
        return {"status": "failed", "error": "没有可用的登录令牌"}

    try:
        result = edit_image(
            user_id=submit_user_id,
            world_id=str(_field(location, "world_id", "") or ""),
            auth_token=token,
            prompt=StoryboardAutoGenerateConstants.SCENE_WIDE_PROMPT,
            image_url=photo,
            aspect_ratio=StoryboardAutoGenerateConstants.SCENE_WIDE_RATIO,
            count=1,
            image_size=StoryboardAutoGenerateConstants.SCENE_WIDE_IMAGE_SIZE,
            task_type=wide_task_type,
            lock_ratio=True,
            lock_count=True,
            # 不传 item_type：绝不能把结果回写覆盖 location.reference_image。
        )
    except Exception as exc:
        logger.warning("[scene-wide] location=%s 提交异常: %s", location_id, exc)
        return {"status": "failed", "error": str(exc)[:200]}

    project_ids = (result or {}).get("project_ids") or []
    if not result or not result.get("success") or not project_ids:
        return {"status": "failed", "error": str((result or {}).get("error") or "提交失败")[:200]}
    try:
        project_id = int(project_ids[0])
    except (TypeError, ValueError):
        return {"status": "failed", "error": "project_id 非法"}

    deadline = time.monotonic() + float(
        StoryboardAutoGenerateConstants.SCENE_WIDE_GENERATE_TIMEOUT_SECONDS
    )
    interval = float(StoryboardAutoGenerateConstants.SCENE_WIDE_POLL_INTERVAL_SECONDS_BACKEND)
    tool = None
    while time.monotonic() < deadline:
        try:
            tool = AIToolsModel.get_by_id(project_id)
        except Exception as exc:
            logger.warning("[scene-wide] location=%s 轮询异常: %s", location_id, exc)
            tool = None
        status = int(getattr(tool, "status", 0) or 0) if tool is not None else 0
        if status == AI_TOOL_STATUS_COMPLETED:
            break
        if status < 0:
            return {"status": "failed", "error": str(getattr(tool, "message", "") or "生成失败")[:200]}
        time.sleep(interval)
    else:
        return {"status": "failed", "error": "等待生成结果超时"}

    result_url = _tool_result_url(tool)
    if not result_url:
        return {"status": "failed", "error": "生成完成但没有结果地址"}

    owned: Set[str] = set()
    persisted = False
    final_path: Optional[str] = None
    relative_url = ""
    try:
        staged = _stage_wide_result(result_url)
        if not staged:
            return {"status": "failed", "error": "生成结果不在本机且下载失败"}
        owned.add(staged)
        final_path = _compress_wide_result(staged)
        owned.add(final_path)
        _assert_wide_pixel_ratio(final_path)
        relative_url = StoryboardAutoGenerateConstants.SCENE_WIDE_URL_PREFIX + os.path.basename(final_path)
        entry = scene_photo_wide_record(
            relative_url,
            photo,
            ratio=StoryboardAutoGenerateConstants.SCENE_WIDE_RATIO,
            generated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )

        # 生成期间默认照片可能已换：旧照片衍生的宽幅图不得写到新照片上。
        latest = LocationModel.get_by_id(int(location_id))
        if latest is None:
            return {"status": "failed", "error": "场景已被删除"}
        latest_photo = _normalize_photo(_field(latest, "reference_image"))
        if latest_photo != photo:
            logger.info("[scene-wide] location=%s 默认照片在生成期间已变更，放弃落库", location_id)
            return {"status": "failed", "error": "默认照片已变更"}
        merged = merge_scene_photo_wide(_field(latest, "reference_images"), entry)
        LocationModel.update(int(location_id), reference_images=merged)
        persisted = True
        logger.info("[scene-wide] location=%s 宽幅环境图已落库: %s", location_id, relative_url)
        return {"status": "ready", "url": relative_url}
    except Exception as exc:
        logger.warning("[scene-wide] location=%s 结果处理/落库失败: %s", location_id, exc)
        return {"status": "failed", "error": str(exc)[:200]}
    finally:
        if not persisted:
            _remove_owned(owned)
        elif owned and final_path:
            # 成功时只保留实际落库的那张，可能存在的另一份 staging 立即清掉。
            final_name = os.path.basename(final_path)
            _remove_owned({p for p in owned if os.path.basename(p) != final_name})


def _wide_lock_path(location_id: int) -> str:
    return os.path.join(_WIDE_LOCK_DIR, f"loc_{int(location_id)}.lock")


def _try_file_lock(path: str) -> Optional[int]:
    """跨进程非阻塞文件锁：拿到返回整数 fd，锁已被其他进程/worker 持有返回 None。

    锁冲突只在 ``fcntl.flock(LOCK_NB)`` / ``msvcrt.locking(LK_NBLCK)`` 抛出 OSError 时返回 None
    （绝不阻塞排队）；``os.open`` 失败（如权限/磁盘异常）向上抛由调用方兜底处理。
    文件句柄 fd 由调用方持有到任务结束，永不删除锁文件。
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        if sys.platform == "win32":
            # 锁在远端字节（1MB 处），与 scheduler.py 已验证写法一致；解锁必须 seek 回同偏移
            os.lseek(fd, _WIDE_LOCK_BYTE_OFFSET, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        try:
            os.close(fd)
        except OSError:
            pass
        return None
    return fd


def _release_file_lock(fd: Optional[int]) -> None:
    """释放文件锁：显式解锁后 close fd（进程死亡时内核也会自动释放），不删除锁文件。"""
    if fd is None:
        return
    try:
        if sys.platform == "win32":
            os.lseek(fd, _WIDE_LOCK_BYTE_OFFSET, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        logger.warning("释放宽幅图文件锁异常 fd=%s", fd, exc_info=True)
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _run_scene_wide_locked(location_id: int, auth_token: str) -> Dict[str, Any]:
    """跨进程防重包装：在真正干活的线程内持 per-location 文件锁执行生成。

    锁由干活线程 finally 释放（外层协程 wait_for 取消也不会提前放锁）；同一场景已被
    其他进程/worker 持锁时立即返回 skipped，不调用 generate_scene_wide_sync、不扣算力。
    """
    fd: Optional[int] = None
    try:
        fd = _try_file_lock(_wide_lock_path(location_id))
        if fd is None:
            logger.info(
                "[scene-wide] location=%s 已有进程在生成（跨进程文件锁占用），本次跳过",
                location_id,
            )
            return {"status": "skipped", "error": "inflight_other_process"}
        return generate_scene_wide_sync(location_id, auth_token)
    except Exception as exc:
        logger.warning("[scene-wide] location=%s 加锁/后台生成异常: %s", location_id, exc)
        return {"status": "failed", "error": str(exc)[:200]}
    finally:
        _release_file_lock(fd)


def _discard_wide_inflight(location_id: int) -> None:
    with _INFLIGHT_SET_LOCK:
        _AUTO_WIDE_INFLIGHT.discard(location_id)


def is_scene_wide_inflight(location_id: Any) -> bool:
    """该场景是否有**任意进程/worker**正在生成（以跨进程文件锁占用为真源，进程死自动准确）。

    非阻塞试抢该 location 文件锁：抢不到说明有进程持锁生成中 → True；抢到立即释放 → False。
    探测失败 fail-open 返回 False（不卡 ensure/前端轮询）。调用方需在 ``to_thread`` 中调用。
    """
    try:
        lid = int(location_id)
        if lid <= 0:
            return False
    except (TypeError, ValueError):
        return False
    fd: Optional[int] = None
    try:
        fd = _try_file_lock(_wide_lock_path(lid))
        if fd is None:
            return True
        return False
    except Exception:
        logger.warning("[scene-wide] location=%s 探测跨进程生成状态异常（按未在跑处理）", lid, exc_info=True)
        return False
    finally:
        _release_file_lock(fd)


def schedule_auto_generate_scene_wide(location_id: Any, *, auth_token: str = "") -> Optional[asyncio.Task]:
    """后台触发一次宽幅图生成并立即返回；本进程预过滤防重入，跨进程防重由 worker 文件锁保证。"""
    if not _wide_enabled():
        return None
    try:
        location_id = int(location_id)
    except (TypeError, ValueError):
        return None
    if location_id <= 0:
        return None
    with _INFLIGHT_SET_LOCK:
        if location_id in _AUTO_WIDE_INFLIGHT:
            return None
        _AUTO_WIDE_INFLIGHT.add(location_id)
    try:
        try:
            return asyncio.get_running_loop().create_task(
                _auto_generate_scene_wide(location_id, auth_token=auth_token)
            )
        except RuntimeError:
            pass  # 无 running loop 或 loop 已关闭：降级守护线程执行
        thread = threading.Thread(
            target=_run_scene_wide_in_thread,
            args=(location_id, auth_token),
            name=f"scene-wide-{location_id}",
            daemon=True,
        )
        thread.start()
        return None
    except Exception:
        # 启动失败立即回滚本进程内存占位，避免永久残留 inflight
        _discard_wide_inflight(location_id)
        logger.warning("[scene-wide] location=%s 启动后台生成任务失败，已回滚 inflight", location_id, exc_info=True)
        return None


def _run_scene_wide_in_thread(location_id: int, auth_token: str) -> None:
    try:
        _run_scene_wide_locked(location_id, auth_token)
    except Exception as exc:
        logger.warning("场景 %s 宽幅图后台线程生成失败: %s", location_id, exc)
    finally:
        _discard_wide_inflight(location_id)


async def _auto_generate_scene_wide(location_id: int, *, auth_token: str) -> None:
    try:
        location = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if location is None:
            return
        if not _normalize_photo(_field(location, "reference_image")):
            return
        if find_usable_scene_wide(location):
            return
        async with _AUTO_WIDE_SEMAPHORE:
            await asyncio.wait_for(
                asyncio.to_thread(_run_scene_wide_locked, location_id, auth_token),
                timeout=float(StoryboardAutoGenerateConstants.SCENE_WIDE_GENERATE_TIMEOUT_SECONDS)
                + ASSET_MUTATION_DB_TIMEOUT,
            )
    except asyncio.TimeoutError:
        logger.warning("场景 %s 宽幅图自动生成超时", location_id)
    except Exception as exc:
        logger.warning("场景 %s 宽幅图自动生成失败: %s", location_id, exc)
    finally:
        _discard_wide_inflight(location_id)


__all__ = [
    "find_usable_scene_wide",
    "scene_wide_state",
    "generate_scene_wide_sync",
    "is_scene_wide_inflight",
    "schedule_auto_generate_scene_wide",
]
