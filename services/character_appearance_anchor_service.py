# -*- coding: utf-8 -*-
"""角色生图外观锚点：VL 读角色参考图提取判别式外观特征，供分镜生图提示词拼装。

背景（2026-12-08 A/B 实测，3 分镜 × 4 臂 × 4 次）：
  批量路径提示词刻意不写角色外貌，全靠参考图区分；两个体型相近、同穿深蓝保安
  制服的角色（赵志高/王小胖）区分点只有帽子、袖长、眼镜，生图模型容易把两人
  画成同一套外观。实测「原样」身份正确率 8/12，加锚点后 12/12，且站位、视角、
  场景结构、人偶残留、人数/宫格五项零变化。

三层结构，只有第一层调模型：
  ① 提取（本模块）：每个角色一次，读参考图 → 判别式特征串，写 character.appearance_anchor
  ② 拼装（本模块 build_anchor_block）：每次生图按本镜参考图顺序（图N）机械拼装
  ③ 负向约束：CHARACTER_ANCHOR_TAIL 固定句式，不依赖模型

失效判断用 source_url（提取时所用的参考图 URL 的 upload 路径段），不用时间戳：
参考图一换 URL 就变，锚点即视为过期、不参与拼装，并触发一次异步重算。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from config.constant import (
    CHARACTER_ANCHOR_DB_TIMEOUT,
    CHARACTER_ANCHOR_FETCH_TIMEOUT,
    CHARACTER_ANCHOR_HEADER,
    CHARACTER_ANCHOR_LLM_TIMEOUT,
    CHARACTER_ANCHOR_MAX_CHARS,
    CHARACTER_ANCHOR_MIN_CHARACTERS,
    CHARACTER_ANCHOR_SYSTEM_PROMPT,
    CHARACTER_ANCHOR_TAIL,
    CHARACTER_ANCHOR_TOTAL_TIMEOUT,
    CHARACTER_ANCHOR_USER_TEXT,
    IMAGE_DESCRIBE_PREFERRED_MODEL,
    IMAGE_DESCRIBE_PREFERRED_VENDOR,
)
from model.character import CharacterModel
from services.vl_gateway import call_vl, image_url_to_base64, pick_vl_model

logger = logging.getLogger(__name__)

# asyncio.create_task 的返回值若无强引用可能被 GC，导致任务中途消失（与
# api/storyboard.py 的在途任务强引用集同款做法）。
_REFRESH_TASKS: set = set()
# 在途角色去重：同一角色并发触发只跑一次。
_REFRESHING: set = set()
# 同步上下文（worker 线程）用的模块级长寿线程池：submit(asyncio.run, coro) 后
# 不取 result（fire-and-forget），禁止用 with 上下文管理器（红线 R6）。
_REFRESH_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="char-anchor")


def normalize_reference_url(url: Any) -> str:
    """参考图 URL → 可比较的 upload 路径段。

    参考图在库里可能是 `/upload/x.png`，在提示词图例里可能被 _public_upload_url
    补上 host 成 `http://host/upload/x.png`，两边比较前统一取 `upload/` 之后的部分。
    """
    text = str(url or "").strip().replace("\\", "/")
    if not text:
        return ""
    marker = "upload/"
    idx = text.find(marker)
    return text[idx:] if idx >= 0 else text


def resolve_primary_reference_url(character: Any) -> str:
    """取角色用于提取锚点的主参考图：reference_image 优先，否则取 reference_images 首张。"""
    data = character if isinstance(character, dict) else getattr(character, "__dict__", {})
    single = str((data or {}).get("reference_image") or "").strip()
    if single:
        return single
    refs = (data or {}).get("reference_images")
    if isinstance(refs, str):
        try:
            refs = json.loads(refs)
        except Exception:
            refs = None
    if isinstance(refs, list):
        for ref in refs:
            if isinstance(ref, str) and ref.strip():
                return ref.strip()
            if isinstance(ref, dict):
                candidate = str(ref.get("url") or ref.get("image_url") or ref.get("path") or "").strip()
                if candidate:
                    return candidate
    return ""


def _clean_features(raw: str) -> str:
    """清洗 VL 返回：去首尾空白/引号/换行，压成一行。"""
    text = str(raw or "").strip()
    for token in ("```", "“", "”", '"', "'", "特征：", "特征:", "外观特征："):
        text = text.replace(token, "")
    text = " ".join(part.strip() for part in text.splitlines() if part.strip())
    text = text.strip().strip("。.；;，,、 ")
    return text


async def extract_anchor_features(
    image_url: str,
    *,
    user_id: Optional[int] = None,
    auth_token: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """参考图 → 判别式外观特征串。返回 (features, error)。"""
    if not image_url or not str(image_url).strip():
        return None, "缺少参考图 url"

    try:
        picked = await asyncio.wait_for(
            pick_vl_model(IMAGE_DESCRIBE_PREFERRED_VENDOR, IMAGE_DESCRIBE_PREFERRED_MODEL),
            timeout=CHARACTER_ANCHOR_FETCH_TIMEOUT,
        )
    except asyncio.TimeoutError:
        return None, "视觉模型列表查询超时"
    if not picked:
        return None, "未配置可用的视觉模型"

    try:
        ok, data_url, err = await asyncio.wait_for(
            image_url_to_base64(
                str(image_url).strip(),
                compress_timeout=CHARACTER_ANCHOR_FETCH_TIMEOUT,
                allow_remote=True,
                remote_timeout=CHARACTER_ANCHOR_FETCH_TIMEOUT,
                user_id=user_id,
            ),
            timeout=CHARACTER_ANCHOR_FETCH_TIMEOUT + 5,
        )
    except asyncio.TimeoutError:
        return None, "参考图获取超时"
    if not ok or not data_url:
        return None, f"参考图处理失败: {err or '未知错误'}"

    try:
        ok, content, err = await asyncio.wait_for(
            call_vl(
                CHARACTER_ANCHOR_SYSTEM_PROMPT,
                CHARACTER_ANCHOR_USER_TEXT,
                data_url,
                model=picked.get("name") or IMAGE_DESCRIBE_PREFERRED_MODEL,
                llm_timeout=CHARACTER_ANCHOR_LLM_TIMEOUT,
                vendor_id=picked.get("vendor_id"),
                model_id=picked.get("model_id"),
                auth_token=auth_token,
                temperature=0.2,
                max_tokens=200,
            ),
            timeout=CHARACTER_ANCHOR_LLM_TIMEOUT + 10,
        )
    except asyncio.TimeoutError:
        return None, "视觉模型调用超时"
    if not ok:
        return None, err or "视觉模型调用失败"

    features = _clean_features(content)
    if not features:
        return None, "视觉模型返回空特征"
    if len(features) > CHARACTER_ANCHOR_MAX_CHARS:
        return None, f"提取结果过长（{len(features)} 字 > {CHARACTER_ANCHOR_MAX_CHARS}），疑似未按格式返回"
    return features, None


async def refresh_character_anchor(
    character_id: int,
    *,
    force: bool = False,
    auth_token: Optional[str] = None,
    reason: str = "",
) -> Dict[str, Any]:
    """按当前主参考图重算角色锚点并入库。幂等：锚点与参考图匹配时直接跳过。"""
    cid = int(character_id)
    try:
        character = await asyncio.wait_for(
            asyncio.to_thread(CharacterModel.get_by_id, cid),
            timeout=CHARACTER_ANCHOR_DB_TIMEOUT,
        )
    except Exception as exc:
        logger.warning("[char-anchor] 读取角色失败 id=%s: %s", cid, exc)
        return {"success": False, "character_id": cid, "error": str(exc)}
    if not character:
        return {"success": False, "character_id": cid, "error": "角色不存在"}

    image_url = resolve_primary_reference_url(character)
    if not image_url:
        # 参考图被清空：锚点失去依据，清掉避免误用
        await asyncio.wait_for(
            asyncio.to_thread(CharacterModel.update_appearance_anchor, cid, None),
            timeout=CHARACTER_ANCHOR_DB_TIMEOUT,
        )
        logger.info("[char-anchor] 角色 %s 无参考图，已清空锚点", cid)
        return {"success": True, "character_id": cid, "cleared": True}

    existing = getattr(character, "appearance_anchor", None)
    if isinstance(existing, str):
        try:
            existing = json.loads(existing)
        except Exception:
            existing = None
    if (
        not force
        and isinstance(existing, dict)
        and str(existing.get("features") or "").strip()
        and normalize_reference_url(existing.get("source_url")) == normalize_reference_url(image_url)
    ):
        return {"success": True, "character_id": cid, "skipped": True, "features": existing["features"]}

    try:
        # 不传 user_id：resolve_upload_path 带 user_id 时只放行 upload/workflow/<uid>/，
        # 而角色参考图在 upload/character/pic/（世界级资产，不按用户目录隔离）。
        # 调用方（角色写接口 / 回填脚本）已校验过世界与角色的访问权限。
        features, err = await asyncio.wait_for(
            extract_anchor_features(image_url, auth_token=auth_token),
            timeout=CHARACTER_ANCHOR_TOTAL_TIMEOUT,
        )
    except asyncio.TimeoutError:
        features, err = None, "提取总超时"

    if not features:
        logger.warning("[char-anchor] 角色 %s 锚点提取失败（%s）reason=%s", cid, err, reason)
        return {"success": False, "character_id": cid, "error": err}

    payload = {
        "features": features,
        "source_url": image_url,
        "model": IMAGE_DESCRIBE_PREFERRED_MODEL,
        "extracted_at": datetime.now().isoformat(timespec="seconds"),
    }
    await asyncio.wait_for(
        asyncio.to_thread(CharacterModel.update_appearance_anchor, cid, payload),
        timeout=CHARACTER_ANCHOR_DB_TIMEOUT,
    )
    logger.info("[char-anchor] 角色 %s 锚点已更新: %s（reason=%s）", cid, features, reason)
    return {"success": True, "character_id": cid, "features": features}


def schedule_anchor_refresh(character_id: Any, *, reason: str = "", force: bool = False) -> None:
    """触发一次异步锚点重算，绝不阻塞调用方（web 接口红线）。

    - 有运行中的事件循环（API 协程内）：asyncio.create_task + 强引用集；
    - 同步上下文（worker 线程）：模块级长寿线程池 submit(asyncio.run, coro)，
      不取 future.result()，因此不涉及超时红线。
    """
    try:
        cid = int(character_id)
    except (TypeError, ValueError):
        return
    if cid <= 0 or cid in _REFRESHING:
        return
    _REFRESHING.add(cid)

    async def _runner() -> None:
        try:
            await asyncio.wait_for(
                refresh_character_anchor(cid, force=force, reason=reason),
                timeout=CHARACTER_ANCHOR_TOTAL_TIMEOUT + CHARACTER_ANCHOR_DB_TIMEOUT,
            )
        except Exception:
            logger.exception("[char-anchor] 角色 %s 锚点重算异常", cid)
        finally:
            _REFRESHING.discard(cid)

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is not None:
        task = loop.create_task(_runner())
        _REFRESH_TASKS.add(task)
        task.add_done_callback(_REFRESH_TASKS.discard)
        return
    _REFRESH_EXECUTOR.submit(asyncio.run, _runner())


# 名字里不允许出现括号/书名号等，避免把「【构图指令】」这类段头吃进名字
_NAME_CHARS = r"[^、；。\s【】（）()「」《》]{1,24}"
_OFFSCREEN_PATTERNS = (
    re.compile(r"(" + _NAME_CHARS + r")位于画面外"),
    re.compile(r"(" + _NAME_CHARS + r")位于相机后方"),
)


def extract_offscreen_names(prompt_text: Any) -> set:
    """从构图指令里解析「位于画面外 / 位于相机后方」的实体名。

    画面外的角色不该进锚点：锚点逐个点名「图N某某——外观特征」，模型可能因此
    多画一个不该出现的人（分镜1/分镜3 的李卫国就是这种情形）。
    """
    text = str(prompt_text or "")
    names: set = set()
    for pattern in _OFFSCREEN_PATTERNS:
        for match in pattern.finditer(text):
            name = str(match.group(1) or "").strip()
            if name:
                names.add(name)
    return names


def build_anchor_block(
    reference_items: Sequence[Dict[str, Any]],
    world_id: Any,
    *,
    exclude_names: Optional[Sequence[str]] = None,
) -> str:
    """按本镜参考图顺序拼装角色外观锚点段；不满足注入条件时返回空串。

    图号必须与 append_reference_legend 的编号一致——即 reference_items 的
    1-based 位置，因此调用方必须传「最终用于图例的那份清单」。
    """
    if world_id in (None, ""):
        return ""
    items = list(reference_items or [])
    if not items:
        return ""
    try:
        anchors = CharacterModel.list_appearance_anchors_by_world(int(world_id))
    except Exception as exc:
        logger.warning("[char-anchor] 读取世界锚点失败 world_id=%s: %s", world_id, exc)
        return ""
    if not anchors:
        return ""

    excluded = {str(n).strip() for n in (exclude_names or []) if str(n).strip()}
    parts: List[str] = []
    seen_names: set = set()
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            continue
        if str(item.get("type") or "") != "角色":
            continue
        name = str(item.get("name") or "").strip()
        url = str(item.get("url") or "").strip()
        if not name or not url or name in seen_names:
            continue  # 同一角色多张参考图只取首张，避免重复与图号歧义
        if name in excluded:
            continue  # 画面外角色不进锚点，避免模型多画一个人
        anchor = anchors.get(name)
        if not anchor:
            continue
        if normalize_reference_url(anchor.get("source_url")) != normalize_reference_url(url):
            # 锚点是从另一张参考图提取的：宁可不加，也不能指错图
            logger.info(
                "[char-anchor] 角色 %s 锚点与本镜参考图不一致，跳过（anchor=%s shot=%s）",
                name, anchor.get("source_url"), url,
            )
            continue
        seen_names.add(name)
        parts.append(f"图{index}{name}——{str(anchor.get('features') or '').strip()}")

    if len(parts) < CHARACTER_ANCHOR_MIN_CHARACTERS:
        return ""
    return f"{CHARACTER_ANCHOR_HEADER}{'；'.join(parts)}。{CHARACTER_ANCHOR_TAIL}"
