"""场景顶视图（照片衍生）编排层：生成 / 轮询 / 落库 / 后台调度。

与「3D 渲染的本镜绿标鸟瞰」（``prompt_json.shot_top_view_image``）完全是两回事：

- 3D 鸟瞰：前端按 ``location.three_scene_code`` 重放渲染，**真实布局**，分镜级
  （每镜机位不同），必传。
- 场景顶视图（本模块）：由场景**默认照片**经 image_edit 生成，提示词就一句
  「我需要本图的顶视图」，**location 级一张**，替代默认照片作为生图的场景项参考。
  用途是提供材质/陈设外观又不像默认照片那样带偏成图构图与门状态。

数据契约：条目存 ``location.reference_images``，``source=scene_photo_top_view``，
带保鲜键 ``source_photo_url``（默认照片换了这张顶视图就作废重做）。
纯函数（record / find / merge）在 ``scene_plate_angle_cache``。

时序：
1. 预生成（主路径）：场景照片落库后 ``schedule_auto_generate_photo_top_view``
   fire-and-forget 触发一次，保存接口同步返回不等待（非阻塞红线）；
2. 生图前兜底：API ensure 端点 → 已有则 ready，没有则触发后台生成并立即返回；
3. 注入侧自愈：``generate_image`` 读不到可用顶视图时 fire-and-forget 触发一次，
   **本次直接回退默认场景照片**——批量补图 / CLI / scheduler 等不走前端 ensure
   链的入口因此也自动生效，且零阻塞。

所有 DB / 生图驱动调用都是同步的，调用方必须 ``asyncio.to_thread`` 包装
（接口非阻塞红线）；本模块内部的后台 worker 已自行 to_thread。
"""
import asyncio
import logging
import os
import shutil
import threading
import time
import uuid
from datetime import datetime
from typing import Any, Dict, Optional

import httpx

from config.constant import (
    AI_TOOL_STATUS_COMPLETED,
    ASSET_LIST_DB_QUERY_TIMEOUT,
    ASSET_MUTATION_DB_TIMEOUT,
    GRID_IMAGE_DOWNLOAD_TIMEOUT,
    StoryboardAutoGenerateConstants,
    StoryboardFeatureFlags,
)
from model.ai_tools import AIToolsModel
from model.location import LocationModel
from model.user_tokens import UserTokensModel
from perseids_server.utils.auth_identity import normalize_authorization_token
from script_writer_core.mcp_tool import edit_image
from services.vl_gateway import resolve_upload_path
from utils.media_mapping_util import normalize_site_upload_image_url
from utils.project_path import get_upload_dir

from .scene_plate_angle_cache import (
    find_scene_photo_topview,
    merge_scene_photo_topview,
    scene_photo_topview_record,
)

logger = logging.getLogger(__name__)

# 顶视图落盘目录（与对面图的 location/plate 分开，便于人工辨认与清理）
_TOPVIEW_SUBDIR = ("location", "topview")

# 后台预生成防重入 + 并发上限（批量提交入库可能带几十个场景）。
_AUTO_TOPVIEW_INFLIGHT: set = set()
_AUTO_TOPVIEW_SEMAPHORE = asyncio.Semaphore(
    StoryboardAutoGenerateConstants.PHOTO_TOPVIEW_AUTO_MAX_CONCURRENT
)


def _topview_enabled() -> bool:
    return bool(StoryboardFeatureFlags.SCENE_PHOTO_TOPVIEW_ENABLED)


def _normalize_photo(url: Any) -> str:
    """把默认照片地址归一为 /upload/ 相对路径（host 无关），用于保鲜比对。"""
    return normalize_site_upload_image_url(str(url or "")) or ""


def _field(location: Any, name: str, default: Any = None) -> Any:
    """取 location 的字段，**同时兼容 `Location` 对象与 dict**。

    ⚠️ 2026-12-07 真机 bug：注入侧 ``generate_image`` 传的 ``location`` 是
    ``_to_dict(LocationModel.get_by_id(...))`` 的结果——**dict**；而本模块最初按
    对象写 ``_field(location, "reference_image")``，对 dict 永远返回 None →
    ``photo`` 为空 → ``find_usable_photo_topview`` 直接 return None →
    **场景顶视图从来没有被注入过**（哪怕 DB 里早已落库；真机任务 15139 清单里
    只有 3D构图 + 鸟瞰 + 角色，没有场景顶视图）。
    """
    if isinstance(location, dict):
        return location.get(name, default)
    return getattr(location, name, default)


def find_usable_photo_topview(location: Any) -> Optional[Dict[str, Any]]:
    """读该场景当前可用的顶视图条目；没有 / 源照片已变（过期）返回 None。

    保鲜口径：条目的 ``source_photo_url`` 必须与当前 ``location.reference_image``
    一致，否则说明默认照片已换，旧顶视图作废（会把旧布局的材质带进新场景）。
    """
    if location is None or not _topview_enabled():
        return None
    photo = _normalize_photo(_field(location, "reference_image"))
    if not photo:
        return None
    return find_scene_photo_topview(_field(location, "reference_images"), photo)


def photo_topview_state(location: Any) -> Dict[str, Any]:
    """该场景顶视图当前状态（注入侧与 ensure 端点共用）。

    返回 ``{status: ready|missing|disabled, url?, source_photo_url?}``。
    """
    if not _topview_enabled():
        return {"status": "disabled"}
    if location is None:
        return {"status": "missing"}
    entry = find_usable_photo_topview(location)
    if entry:
        return {
            "status": "ready",
            "url": str(entry.get("url") or "").strip(),
            "source_photo_url": str(entry.get("source_photo_url") or "").strip(),
            "generated_at": str(entry.get("generated_at") or ""),
        }
    return {"status": "missing"}


def _submit_identity(location: Any, auth_token: str) -> tuple:
    """服务端提交用的 ``(user_id, token)``：**只使用请求者本人的有效令牌**。

    ⚠️ 2026-12-11 真机（故事板 155 / 世界 316）：故事板属于 user 2、场景属于
    user 111，旧实现固定用 ``location.user_id`` 提交却带请求者令牌，
    ``/api/image-edit`` 校验 ``user_id_from_token != user_id`` → 400「用户ID不匹配」。
    原则：谁触发谁用自己的身份与算力。

    **绝不回退 ``location.user_id``（场景主人）的 DB token**：场景主人未必是本次
    任务发起人，用主人 token 会越权扣场景主人的算力。请求令牌缺失/失效（含被顶号
    删除、查询异常）一律返回 ``("", "")``，由调用方跳过本次生成、不扣任何账户算力
    （顶视图回退默认照片、宽幅图本次不加，均 fail-open 不阻断主流程）。

    ``location`` 参数仅为签名兼容保留（不再读取其 user_id）；入参兼容裸 token 与
    带 ``Bearer `` 前缀的 Authorization 原值，返回的 token 为已剥前缀的裸 token
    （下游 ``edit_image`` 会自行拼 ``Bearer {token}``）。
    """
    token = normalize_authorization_token(auth_token)
    if not token:
        return "", ""
    try:
        requester_id = UserTokensModel.get_user_id_by_token(token)
    except Exception:
        logger.warning("校验请求者令牌异常（本次跳过生成，不回退场景主人令牌）", exc_info=True)
        requester_id = None
    if requester_id:
        return str(int(requester_id)), token
    return "", ""


def _topview_local_path(result_url: str) -> Optional[str]:
    """生成结果落盘：本机已有文件复制过去，远程 URL 下载到 /upload/location/topview/。"""
    relative = str(result_url or "").strip().replace("\\", "/")
    if not relative:
        return None
    output_dir = os.path.join(get_upload_dir(), *_TOPVIEW_SUBDIR)
    os.makedirs(output_dir, exist_ok=True)
    if relative.lower().startswith(("http://", "https://")):
        destination = os.path.join(output_dir, f"scene_photo_topview_{uuid.uuid4().hex}.png")
        timeout = float(GRID_IMAGE_DOWNLOAD_TIMEOUT)
        with httpx.Client(timeout=timeout, verify=False, trust_env=False) as client:
            response = client.get(relative)
            response.raise_for_status()
            with open(destination, "wb") as handle:
                handle.write(response.content)
        return destination
    resolved, _error = resolve_upload_path(relative, user_id=None)
    if resolved and os.path.isfile(resolved):
        if os.path.abspath(resolved).startswith(os.path.abspath(output_dir)):
            return resolved
        destination = os.path.join(output_dir, f"scene_photo_topview_{uuid.uuid4().hex}.png")
        shutil.copy2(resolved, destination)
        return destination
    return None


def _tool_result_url(tool: Any) -> str:
    raw = getattr(tool, "result_url", None)
    if isinstance(raw, dict):
        return str(raw.get("file_url") or raw.get("url") or "").strip()
    if isinstance(raw, list) and raw:
        first = raw[0]
        if isinstance(first, dict):
            return str(first.get("file_url") or first.get("url") or "").strip()
        return str(first or "").strip()
    return str(raw or "").strip()


def generate_photo_top_view_sync(location_id: int, auth_token: str = "") -> Dict[str, Any]:
    """同步生成一张场景顶视图并落库（调用方必须 to_thread 包装）。

    返回 ``{status: ready|failed|skipped, url?, error?}``。任何失败都只记日志并返回
    failed —— 调用方（注入侧）回退默认场景照片，绝不阻断生图。
    """
    if not _topview_enabled():
        return {"status": "skipped", "error": "disabled"}
    try:
        location = LocationModel.get_by_id(int(location_id))
    except Exception as exc:
        logger.warning("[photo-topview] location=%s 读取失败: %s", location_id, exc)
        return {"status": "failed", "error": str(exc)[:200]}
    if location is None:
        return {"status": "failed", "error": "场景不存在"}

    photo = _normalize_photo(_field(location, "reference_image"))
    if not photo:
        return {"status": "skipped", "error": "场景没有默认照片"}
    # 已有可用条目（含保鲜命中）直接短路，绝不重复生成/重复扣算力。
    existing = find_usable_photo_topview(location)
    if existing:
        return {"status": "ready", "url": str(existing.get("url") or "").strip(), "reused": True}

    # 源图必须在本机真实存在，否则 edit_image 会先扣算力、提交时才炸
    # （真机 2026-12-07 任务 15123：location 3 的 reference_image 是历史绝对 URL
    # http://ailive.perseids.cn:11442/upload/location/pic/location_20251230_*.png，
    # normalize_site_upload_image_url 只做 host 无关字符串归一、不验证文件，
    # 于是本机 upload/location/pic/ 下根本没有该文件 → 扣完算力才报「本地图片文件不存在」）。
    # 这里前置校验：不可用就 skipped，不发请求、不扣算力。
    resolved, _error = resolve_upload_path(photo, user_id=None)
    if not resolved or not os.path.isfile(resolved):
        logger.warning(
            "[photo-topview] location=%s 默认照片在本机不存在，跳过: %s",
            location_id, photo,
        )
        return {"status": "skipped", "error": "默认照片在本机不存在"}

    submit_user_id, token = _submit_identity(location, auth_token)
    if not token:
        logger.warning(
            "[photo-topview] location=%s 无有效请求者令牌，跳过本次生成（不回退场景主人令牌，不扣费）",
            location_id,
        )
        return {"status": "failed", "error": "没有可用的登录令牌"}

    try:
        result = edit_image(
            user_id=submit_user_id,
            world_id=str(_field(location, "world_id", "") or ""),
            auth_token=token,
            prompt=StoryboardAutoGenerateConstants.SCENE_PHOTO_TOPVIEW_PROMPT,
            image_url=photo,
            aspect_ratio=StoryboardAutoGenerateConstants.SCENE_PHOTO_TOPVIEW_RATIO,
            count=1,
            image_size="1K",
            # 锁画幅与张数：世界级偏好会把 16:9 覆盖掉或把 1 张放大成 4 张
            # （同 scene_plate_angle_service 的 lock 口径）。
            lock_ratio=True,
            lock_count=True,
            # 不传 item_type：绑定资产会因场景已有 reference_image 直接短路，
            # 且回写目标是 reference_image —— 会把默认照片覆盖掉，正是要避免的。
        )
    except Exception as exc:
        logger.warning("[photo-topview] location=%s 提交异常: %s", location_id, exc)
        return {"status": "failed", "error": str(exc)[:200]}

    project_ids = (result or {}).get("project_ids") or []
    if not result or not result.get("success") or not project_ids:
        return {
            "status": "failed",
            "error": str((result or {}).get("error") or "提交失败")[:200],
        }
    try:
        project_id = int(project_ids[0])
    except (TypeError, ValueError):
        return {"status": "failed", "error": "project_id 非法"}

    # 轮询 ai_tools 终态（硬超时，超时按失败处理，不无限等）。
    deadline = time.monotonic() + float(
        StoryboardAutoGenerateConstants.PHOTO_TOPVIEW_GENERATE_TIMEOUT_SECONDS
    )
    interval = float(StoryboardAutoGenerateConstants.PHOTO_TOPVIEW_POLL_INTERVAL_SECONDS_BACKEND)
    tool = None
    while time.monotonic() < deadline:
        try:
            tool = AIToolsModel.get_by_id(project_id)
        except Exception as exc:
            logger.warning("[photo-topview] location=%s 轮询异常: %s", location_id, exc)
            tool = None
        status = int(getattr(tool, "status", 0) or 0) if tool is not None else 0
        if status == AI_TOOL_STATUS_COMPLETED:
            break
        if status < 0:
            return {
                "status": "failed",
                "error": str(getattr(tool, "message", "") or "生成失败")[:200],
            }
        time.sleep(interval)
    else:
        return {"status": "failed", "error": "等待生成结果超时"}

    result_url = _tool_result_url(tool)
    if not result_url:
        return {"status": "failed", "error": "生成完成但没有结果地址"}
    try:
        local_path = _topview_local_path(result_url)
    except Exception as exc:
        logger.warning("[photo-topview] location=%s 结果落盘失败: %s", location_id, exc)
        return {"status": "failed", "error": str(exc)[:200]}
    if not local_path:
        return {"status": "failed", "error": "生成结果不在本机且下载失败"}

    relative_url = "/upload/" + "/".join(_TOPVIEW_SUBDIR) + "/" + os.path.basename(local_path)
    entry = scene_photo_topview_record(
        relative_url,
        photo,
        ratio=StoryboardAutoGenerateConstants.SCENE_PHOTO_TOPVIEW_RATIO,
        generated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    )
    # 落库前重读一次：生成期间默认照片可能已被换掉，此时旧照片衍生的顶视图作废。
    try:
        latest = LocationModel.get_by_id(int(location_id))
    except Exception:
        latest = None
    if latest is None:
        return {"status": "failed", "error": "场景已被删除"}
    latest_photo = _normalize_photo(_field(latest, "reference_image"))
    if latest_photo != photo:
        logger.info(
            "[photo-topview] location=%s 默认照片在生成期间已变更，放弃落库", location_id
        )
        return {"status": "failed", "error": "默认照片已变更"}
    merged = merge_scene_photo_topview(_field(latest, "reference_images"), entry)
    try:
        LocationModel.update(int(location_id), reference_images=merged)
    except Exception as exc:
        logger.warning("[photo-topview] location=%s 落库失败: %s", location_id, exc)
        return {"status": "failed", "error": str(exc)[:200]}
    logger.info("[photo-topview] location=%s 顶视图已落库: %s", location_id, relative_url)
    return {"status": "ready", "url": relative_url}


def is_photo_topview_inflight(location_id: Any) -> bool:
    """该场景是否正在后台生成顶视图（ensure 端点据此返回 generating）。"""
    try:
        return int(location_id) in _AUTO_TOPVIEW_INFLIGHT
    except (TypeError, ValueError):
        return False


def schedule_auto_generate_photo_top_view(
    location_id: Any,
    *,
    auth_token: str = "",
) -> Optional[asyncio.Task]:
    """后台触发一次场景顶视图生成，立即返回创建的任务（或 None）。

    fire-and-forget：调用方（场景保存 / 生图注入侧）在同步上下文调用即可，
    不等待生成结果——保存接口与生图提交都不因此变慢。worker 会重读场景行
    复核触发条件（默认照片非空 + 尚无可用顶视图），因此调用方无需预检。
    """
    if not _topview_enabled():
        return None
    try:
        location_id = int(location_id)
    except (TypeError, ValueError):
        return None
    if location_id <= 0 or location_id in _AUTO_TOPVIEW_INFLIGHT:
        return None
    _AUTO_TOPVIEW_INFLIGHT.add(location_id)
    try:
        task = asyncio.get_running_loop().create_task(
            _auto_generate_photo_top_view(location_id, auth_token=auth_token)
        )
    except RuntimeError:
        # 没有事件循环：调用方在 asyncio.to_thread 的 worker 线程里（生图注入侧
        # generate_image / CLI / scheduler 都是这种形态）。真机 2026-12-07 任务
        # 15012：这里只记日志跳过，导致批量补图路径永远拿不到场景顶视图。
        # 降级为起一个 daemon 线程跑同步生成——它不阻塞当前线程（生图提交立即
        # 返回），内部自带 PHOTO_TOPVIEW_GENERATE_TIMEOUT_SECONDS 硬超时。
        # ⚠️ 不用 ThreadPoolExecutor：AGENTS.md #10 禁止 with 上下文管理器形态
        # （退出时 shutdown(wait=True) 会让 .result(timeout=) 变假超时）。
        thread = threading.Thread(
            target=_run_photo_topview_in_thread,
            args=(location_id, auth_token),
            name=f"photo-topview-{location_id}",
            daemon=True,
        )
        thread.start()
        return None
    return task


def _run_photo_topview_in_thread(location_id: int, auth_token: str) -> None:
    """daemon 线程入口：无事件循环时跑同步生成，结束时清 inflight 标记。"""
    try:
        generate_photo_top_view_sync(location_id, auth_token)
    except Exception as exc:  # pragma: no cover - 兜底，绝不让线程静默死掉
        logger.warning("场景 %s 顶视图后台线程生成失败: %s", location_id, exc)
    finally:
        _AUTO_TOPVIEW_INFLIGHT.discard(location_id)


async def _auto_generate_photo_top_view(location_id: int, *, auth_token: str) -> None:
    try:
        location = await asyncio.wait_for(
            asyncio.to_thread(LocationModel.get_by_id, location_id),
            timeout=ASSET_LIST_DB_QUERY_TIMEOUT,
        )
        if location is None:
            return
        # 触发条件复核：默认照片已落库 + 尚无可用顶视图（含保鲜命中）。
        if not _normalize_photo(_field(location, "reference_image")):
            return
        if find_usable_photo_topview(location):
            return
        async with _AUTO_TOPVIEW_SEMAPHORE:
            await asyncio.wait_for(
                asyncio.to_thread(
                    generate_photo_top_view_sync, location_id, auth_token
                ),
                timeout=float(
                    StoryboardAutoGenerateConstants.PHOTO_TOPVIEW_GENERATE_TIMEOUT_SECONDS
                )
                + ASSET_MUTATION_DB_TIMEOUT,
            )
    except asyncio.TimeoutError:
        logger.warning("场景 %s 顶视图自动生成超时", location_id)
    except Exception as exc:
        logger.warning("场景 %s 顶视图自动生成失败: %s", location_id, exc)
    finally:
        _AUTO_TOPVIEW_INFLIGHT.discard(location_id)


__all__ = [
    "find_usable_photo_topview",
    "generate_photo_top_view_sync",
    "is_photo_topview_inflight",
    "photo_topview_state",
    "schedule_auto_generate_photo_top_view",
]
