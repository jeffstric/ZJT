# -*- coding: utf-8 -*-
"""对面空场景图手性 VL 自检（只检查 scene plate，不并入首帧隔离链）。

剧本拆分后 180° 对面图可能左右不翻转（根因是上游「照片→世界」提示词镜像，
见 docs/storyboard/world_chirality_convention.md）。生图完成后用 VL 核对
方位清单里的强侧别实体：只有 expected=left/right 且 observed 为对侧才记
mismatch 并最多重试一次。缺席、居中、无法判断、回复非法均 fail-open。

元数据契约（ai_tools.extra_config.plate_chirality）：
提交时 stamp_plate_chirality_meta 盖章
``{side_entities, attempt, opposite_view_url, top_view_url}``；
本模块完成判定后回写同一键 ``{..., verdict, mismatches, checked_at}``。
verdict 存在即幂等短路；在途互斥用模块级 set + threading.Lock，
verdict 本身不能充当并发锁。

执行约定：run_plate_chirality_check_sync 只能在 worker 线程
（to_thread）运行——内部用 asyncio.run 包装异步 VL 链。任何失败 fail-open。
重提交由 scene_plate_angle_service.scene_plate_status 编排，避免误走
首帧 generate_image 重试链。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

from config.constant import (
    IMAGE_DESCRIBE_PREFERRED_MODEL,
    IMAGE_DESCRIBE_PREFERRED_VENDOR,
    PLATE_ISOLATION_FETCH_TIMEOUT,
    PLATE_ISOLATION_LLM_TIMEOUT,
    PLATE_ISOLATION_TOTAL_TIMEOUT,
)
from config.scene_plate_isolation_constants import ScenePlateChiralityConstants
from model.ai_tools import AIToolsModel, parse_extra_config_dict
from services.vl_gateway import call_vl, image_url_to_base64, pick_vl_model
from .scene_plate_angle_cache import (
    _STRUCTURAL_SURFACE_RE,
    _is_internal_id_name,
)

logger = logging.getLogger(__name__)

PLATE_CHIRALITY_EXTRA_KEY = "plate_chirality"

_SIDE_LINE_RE = re.compile(r"^(.+?)（(左侧|右侧)）$")
_BASE_NAME_RE = re.compile(
    r"[0-9０-９一二三四五六七八九十]+"
    r"(?:\s*[~\-～至到]\s*[0-9０-９一二三四五六七八九十]+)?$"
)
_SIDE_WORD = {"左侧": "left", "右侧": "right"}
_OBSERVED_SIDES = {"left", "right", "center", "absent", "uncertain"}

_IN_FLIGHT = set()
_IN_FLIGHT_LOCK = threading.Lock()

_SYSTEM_PROMPT = (
    "你是影视镜头画面审片员。给你一张空场景图和一份实体名单，请判断每个"
    "实体实际出现在画面的哪一侧。"
    "只输出 JSON（禁止 markdown 代码块与任何解释）："
    '{"entities": [{"name": "实体名", "side": "left|right|center|absent|uncertain"}]}。'
    "side 取值：left=画面左侧，right=画面右侧，center=居中或横跨左右，"
    "absent=画面中看不到，uncertain=无法判断。"
    "名单里没有的实体不要输出。"
)

_USER_TEXT_TMPL = (
    "实体名单：{names}\n"
    "请判断这张画面里这些实体实际在哪一侧，只输出 JSON。"
)


def _chirality_base_name(name: str) -> str:
    text = str(name or "").strip()
    stripped = _BASE_NAME_RE.sub("", text).strip()
    return stripped or text


def extract_strong_side_entities(orientation_lines: Any) -> List[Dict[str, str]]:
    """从方位清单提取严格左右实体，孪生按去尾号基名归并。

    只匹配「实体名（左侧/右侧）」；正前方/背后/横跨/中偏/出画不进清单。
    墙/顶/地等结构面和内部 id 跳过。同基名同时有左和右则整组跳过。
    """
    groups: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for raw in orientation_lines or []:
        text = str(raw or "").strip()
        matched = _SIDE_LINE_RE.match(text)
        if not matched:
            continue
        name = matched.group(1).strip()
        side = _SIDE_WORD.get(matched.group(2))
        if not name or not side:
            continue
        if _is_internal_id_name(name) or _STRUCTURAL_SURFACE_RE.search(name):
            continue
        base = _chirality_base_name(name)
        if not base:
            continue
        if base not in groups:
            groups[base] = {"sides": set(), "name": base}
            order.append(base)
        groups[base]["sides"].add(side)

    out: List[Dict[str, str]] = []
    for base in order:
        sides = groups[base]["sides"]
        if len(sides) != 1:
            continue
        out.append({"name": groups[base]["name"], "expected_side": next(iter(sides))})
        if len(out) >= ScenePlateChiralityConstants.MAX_SIDE_ENTITIES:
            break
    return out


def parse_side_judgement(content: Any, side_entities: List[Dict[str, str]]) -> Optional[Dict[str, Any]]:
    """容错解析 VL 回复。无法判定返回 None；合法时带 mismatches。"""
    known = [
        {
            "name": str(item.get("name") or "").strip(),
            "expected_side": str(item.get("expected_side") or "").strip(),
        }
        for item in (side_entities or [])
        if str(item.get("name") or "").strip()
        and str(item.get("expected_side") or "").strip() in ("left", "right")
    ]
    if not known:
        return {"entities": [], "mismatches": []}
    text = str(content or "").strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()
    braced = re.search(r"\{.*\}", text, re.DOTALL)
    if braced:
        text = braced.group(0)
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    raw_entities = data.get("entities")
    if not isinstance(raw_entities, list):
        return None

    observed: Dict[str, str] = {}
    for item in raw_entities:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        side = str(item.get("side") or "").strip().lower()
        if not name or side not in _OBSERVED_SIDES:
            continue
        for entity in known:
            if entity["name"] in name or name in entity["name"]:
                observed.setdefault(entity["name"], side)

    mismatches: List[Dict[str, str]] = []
    entities_out: List[Dict[str, str]] = []
    for entity in known:
        seen = observed.get(entity["name"], "uncertain")
        row = {
            "name": entity["name"],
            "expected_side": entity["expected_side"],
            "observed_side": seen,
        }
        entities_out.append(row)
        if (
            entity["expected_side"] in ("left", "right")
            and seen in ("left", "right")
            and seen != entity["expected_side"]
        ):
            mismatches.append(row)
    return {"entities": entities_out, "mismatches": mismatches}


def stamp_plate_chirality_meta(project_id: int, meta: Dict[str, Any]) -> None:
    """提交后给对面图自己的 ai_tools 写 plate_chirality，保留兄弟键。"""
    if not project_id:
        return
    try:
        tool = AIToolsModel.get_by_id(int(project_id))
        extra = parse_extra_config_dict(getattr(tool, "extra_config", None)) if tool else {}
        current = extra.get(PLATE_CHIRALITY_EXTRA_KEY)
        current = dict(current) if isinstance(current, dict) else {}
        current.update(meta or {})
        extra[PLATE_CHIRALITY_EXTRA_KEY] = current
        AIToolsModel.update_only_fields(
            int(project_id),
            extra_config=json.dumps(extra, ensure_ascii=False),
        )
    except Exception as exc:
        logger.warning("[plate-chirality] ai_tools=%s 元数据回写失败: %s", project_id, exc)


def _stamp_verdict(tool_id: int, iso: Dict[str, Any], patch: Dict[str, Any]) -> None:
    stamp_plate_chirality_meta(tool_id, {**iso, **patch})


async def _judge_side_entities(
    image_url: str,
    side_entities: List[Dict[str, str]],
) -> Optional[Dict[str, Any]]:
    picked = await asyncio.wait_for(
        pick_vl_model(IMAGE_DESCRIBE_PREFERRED_VENDOR, IMAGE_DESCRIBE_PREFERRED_MODEL),
        timeout=PLATE_ISOLATION_FETCH_TIMEOUT,
    )
    if not picked:
        raise RuntimeError("未配置可用的视觉模型")
    ok, data_url, err = await asyncio.wait_for(
        image_url_to_base64(
            str(image_url).strip(),
            compress_timeout=PLATE_ISOLATION_FETCH_TIMEOUT,
            allow_remote=True,
            remote_timeout=PLATE_ISOLATION_FETCH_TIMEOUT,
            user_id=None,
        ),
        timeout=PLATE_ISOLATION_FETCH_TIMEOUT + 5,
    )
    if not ok or not data_url:
        raise RuntimeError(f"成图读取失败: {err or '未知错误'}")
    names = "、".join(
        str(item.get("name") or "").strip()
        for item in side_entities
        if str(item.get("name") or "").strip()
    )
    ok, content, err = await asyncio.wait_for(
        call_vl(
            _SYSTEM_PROMPT,
            _USER_TEXT_TMPL.format(names=names),
            data_url,
            model=picked.get("name"),
            llm_timeout=PLATE_ISOLATION_LLM_TIMEOUT,
            vendor_id=picked.get("vendor_id"),
            model_id=picked.get("model_id"),
            auth_token=None,
            temperature=0.2,
            max_tokens=400,
        ),
        timeout=PLATE_ISOLATION_LLM_TIMEOUT,
    )
    if not ok:
        raise RuntimeError(str(err or "视觉模型调用失败"))
    return parse_side_judgement(content, side_entities)


def run_plate_chirality_check_sync(
    project_id: int,
    image_url: str,
) -> Optional[Dict[str, Any]]:
    """对已完成的对面图执行手性自检。在途互斥；任何失败 fail-open。

    返回：
    - None：非对面图任务 / 无强侧别实体（调用方按跳过继续落库）
    - {verdict:'running'}：同 project 已在检查，调用方应继续 pending
    - {verdict: pass|fail|error, mismatches, attempt, ...}
    """
    try:
        tool_id = int(project_id)
    except (TypeError, ValueError):
        return None
    with _IN_FLIGHT_LOCK:
        if tool_id in _IN_FLIGHT:
            return {"verdict": "running", "project_id": tool_id}
        _IN_FLIGHT.add(tool_id)
    try:
        tool = AIToolsModel.get_by_id(tool_id)
        if tool is None:
            return None
        extra = parse_extra_config_dict(getattr(tool, "extra_config", None))
        iso = extra.get(PLATE_CHIRALITY_EXTRA_KEY)
        if not isinstance(iso, dict):
            return None
        if iso.get("verdict"):
            return {
                "verdict": str(iso.get("verdict") or ""),
                "mismatches": list(iso.get("mismatches") or []),
                "attempt": int(iso.get("attempt") or 1),
                "side_entities": list(iso.get("side_entities") or []),
                "opposite_view_url": str(iso.get("opposite_view_url") or ""),
                "top_view_url": str(iso.get("top_view_url") or ""),
                "retry_project_id": iso.get("retry_project_id"),
                "already_checked": True,
            }
        side_entities = [
            item for item in (iso.get("side_entities") or [])
            if isinstance(item, dict) and str(item.get("name") or "").strip()
        ]
        if not side_entities:
            return None
        attempt = int(iso.get("attempt") or 1)
        url = str(image_url or "").strip()
        if not url:
            return None
        try:
            judged = asyncio.run(
                asyncio.wait_for(
                    _judge_side_entities(url, side_entities),
                    timeout=PLATE_ISOLATION_TOTAL_TIMEOUT,
                )
            )
        except Exception as exc:
            logger.warning(
                "[plate-chirality] ai_tools=%s VL 自检失败（fail-open）: %s",
                tool_id, exc,
            )
            patch = {
                "verdict": "error",
                "error": str(exc)[:300],
                "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            _stamp_verdict(tool_id, iso, patch)
            return {"verdict": "error", "attempt": attempt, "mismatches": [], **patch}

        if judged is None:
            logger.warning(
                "[plate-chirality] ai_tools=%s VL 回复无法解析（fail-open）",
                tool_id,
            )
            patch = {
                "verdict": "error",
                "error": "vl_response_unparsable",
                "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            _stamp_verdict(tool_id, iso, patch)
            return {"verdict": "error", "attempt": attempt, "mismatches": [], **patch}

        mismatches = list(judged.get("mismatches") or [])
        verdict = "fail" if mismatches else "pass"
        patch = {
            "verdict": verdict,
            "mismatches": mismatches,
            "observed": judged.get("entities") or [],
            "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        _stamp_verdict(tool_id, iso, patch)
        summary = {
            "verdict": verdict,
            "mismatches": mismatches,
            "attempt": attempt,
            "side_entities": side_entities,
            "opposite_view_url": str(iso.get("opposite_view_url") or ""),
            "top_view_url": str(iso.get("top_view_url") or ""),
            "retry_project_id": iso.get("retry_project_id"),
        }
        logger.info("[plate-chirality] 自检完成 ai_tools=%s %s", tool_id, {
            "verdict": verdict, "attempt": attempt, "mismatches": mismatches,
        })
        return summary
    finally:
        with _IN_FLIGHT_LOCK:
            _IN_FLIGHT.discard(tool_id)


__all__ = [
    "PLATE_CHIRALITY_EXTRA_KEY",
    "extract_strong_side_entities",
    "parse_side_judgement",
    "stamp_plate_chirality_meta",
    "run_plate_chirality_check_sync",
]
