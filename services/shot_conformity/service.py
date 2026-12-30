# -*- coding: utf-8 -*-
"""审查编排：守卫 → 取材料 → 判定 → 落库；以及只读查询与后台派发。

执行约定（与机位隔离自检 plate_isolation_check 同模型）：
- review_shot_conformity 是同步链，只能在 worker 线程运行（内部 asyncio.run
  包装异步判定；事件循环线程直接调用会 RuntimeError）；
- spawn_shot_conformity_review 是给现有代码调用的唯一后台入口：入队即返回，
  由模块内固定工作线程逐个消费（批次完成时多镜同时触发只会排队，不会每镜
  开线程抢并发名额），绝不阻塞调用方、绝不抛错；
- 任何失败 fail-open：只记日志与 error 态结论，不影响生图、轮询、批次；
  唯独「并发名额等不到」（busy）不落 error——恢复领取前的旧结论即可，
  避免批次尾部的镜被永久钉上「审查失败」。

结论落 ai_tools.extra_config.shot_conformity（store.py），verdict 取值：
pending（审查中）| pass | flawed（有瑕疵）| fail | error。幂等：同一张图已有
未过期 pending 或指纹未变的最终结论时直接返回，不重复调模型（轮询侧 + 批次侧
双触发只跑一次）。
"""
import asyncio
import logging
import queue
import threading
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from .constants import ShotConformityConstants as _C
from model.ai_tools import AIToolsModel, parse_extra_config_dict
from model.storyboard import StoryboardModel
from model.storyboard_scene import StoryboardSceneModel
from model.storyboard_scene_asset import StoryboardSceneAssetModel
from .inputs import (
    build_review_inputs,
    chain_codes_for_scene,
    current_fingerprint,
    field_of,
    has_three_code,
    scene_fingerprints,
    scene_prompt_json,
)
from .judge import judge_review
from .store import (
    EXTRA_KEY,
    load_selected_first_frame_rows,
    read_report,
    write_report,
)

logger = logging.getLogger(__name__)

_FINAL_VERDICTS = ("pass", "flawed", "fail")

# 同一分镜图的并发审查互斥（条带锁，定长不增长）：轮询侧 + 批次侧双触发只跑一次。
_CLAIM_LOCKS = [threading.Lock() for _ in range(_C.CLAIM_LOCK_STRIPES)]
# 同时进行的审查数上限：逐镜一次多图 VL 调用，限流防打爆供应商。
# 后台派发侧（_REVIEW_QUEUE）的工作线程数与它一致，名额竞争只剩手动审查。
_SLOTS = threading.Semaphore(_C.MAX_CONCURRENT_REVIEWS)
# 后台派发队列：批次完成时多镜同时触发，入队排队、固定工作线程逐个消费
# （2026-11-27 事故修复：原先每镜开一条线程抢信号量，20 秒等不到名额就把
# 批次尾部的镜永久落库成 busy error，分镜卡钉上「审查失败」再也翻不了身）。
_REVIEW_QUEUE: "queue.Queue" = queue.Queue()
_WORKERS_STARTED = threading.Event()


def is_enabled() -> bool:
    """模块总开关。后期接商业版门控时只改这一处（或直接改 ENABLED）。"""
    return bool(_C.ENABLED)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _skipped(reason: str) -> Dict[str, Any]:
    return {"status": "skipped", "reason": reason}


def _result_url(asset: Any, tool: Any) -> str:
    """成图 URL：asset 自身优先，空时用关联 ai_tools.result_url 兜底（与界面展示同口径）。"""
    url = str(field_of(asset, "result_url") or "").strip()
    if url:
        return url
    raw = field_of(tool, "result_url")
    if isinstance(raw, dict):
        return str(raw.get("file_url") or raw.get("url") or "").strip()
    if isinstance(raw, list) and raw:
        first = raw[0]
        if isinstance(first, dict):
            return str(first.get("file_url") or first.get("url") or "").strip()
        return str(first or "").strip()
    return str(raw or "").strip()


def _resolve_target(scene: Any, asset_id: Any = None) -> Tuple[Optional[Any], Optional[Any]]:
    """定位要审查的首帧资产（默认当前选中首帧）及其生成任务；不可用返回 (None, None)。"""
    scene_id = int(field_of(scene, "id"))
    try:
        target_id = int(asset_id) if asset_id else int(field_of(scene, "selected_first_frame_id") or 0)
    except (TypeError, ValueError):
        return None, None
    if not target_id:
        return None, None
    asset = StoryboardSceneAssetModel.get_by_id(target_id)
    if asset is None:
        return None, None
    if int(field_of(asset, "scene_id") or 0) != scene_id:
        return None, None
    if str(field_of(asset, "asset_type") or "") != "first_frame":
        return None, None
    tool_id = field_of(asset, "ai_tool_id")
    tool = AIToolsModel.get_by_id(int(tool_id)) if tool_id else None
    return asset, tool


def _pending_alive(stored: Dict[str, Any]) -> bool:
    """「审查中」戳是否仍在有效期内（进程被杀会留下永久 pending，靠 TTL 兜底）。"""
    try:
        started = datetime.strptime(str(stored.get("started_at") or ""), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    elapsed = (datetime.now() - started).total_seconds()
    return 0 <= elapsed <= _C.PENDING_TTL_SECONDS


def _is_stale(stored: Dict[str, Any], fingerprint: str) -> bool:
    """审查之后 3D 空间被改过（指纹不一致）→ 已存结论过期。"""
    if str(stored.get("verdict") or "") not in _FINAL_VERDICTS or not fingerprint:
        return False
    return str(stored.get("space_fingerprint") or "") != fingerprint


def _public(stored: Dict[str, Any], *, stale: bool = False) -> Dict[str, Any]:
    """对外结论（接口与前端用）：只暴露展示所需字段，不带回写用的内部信息。"""
    inputs_raw = stored.get("inputs")
    inputs = inputs_raw if isinstance(inputs_raw, dict) else {}
    try:
        actor_ref_count = int(inputs.get("actor_ref_count") or 0)
    except (TypeError, ValueError):
        actor_ref_count = 0
    verdict = str(stored.get("verdict") or "")
    out: Dict[str, Any] = {
        "verdict": verdict,
        "stale": bool(stale),
        "trigger": str(stored.get("trigger") or ""),
        "checked_at": str(stored.get("checked_at") or ""),
        "model": str(stored.get("model") or ""),
        "inputs": {
            "has_three_ref": bool(inputs.get("has_three_ref")),
            "actor_ref_count": actor_ref_count,
            "has_top_view": bool(inputs.get("has_top_view")),
            "has_wide_scene": bool(inputs.get("has_wide_scene")),
        },
    }
    if verdict in _FINAL_VERDICTS:
        issues = [item for item in (stored.get("issues") or []) if isinstance(item, dict)]
        observations = stored.get("observations")
        out["summary"] = str(stored.get("summary") or "")
        out["confidence"] = str(stored.get("confidence") or "")
        out["observations"] = dict(observations) if isinstance(observations, dict) else {}
        out["issues"] = issues
        out["major_count"] = sum(1 for item in issues if item.get("severity") == "major")
    elif verdict == "error":
        out["error"] = str(stored.get("error") or "")
    elif verdict == "pending":
        out["started_at"] = str(stored.get("started_at") or "")
    return out


def _report_for_read(stored: Dict[str, Any], fingerprint: str) -> Optional[Dict[str, Any]]:
    """只读路径的统一出口：无结论/审查中断返回 None，其余返回对外结论。"""
    verdict = str(stored.get("verdict") or "")
    if not verdict:
        return None
    if verdict == "pending" and not _pending_alive(stored):
        return None
    return _public(stored, stale=_is_stale(stored, fingerprint))


def review_shot_conformity(
    scene_id: int,
    asset_id: Any = None,
    *,
    trigger: str = "auto",
    force: bool = False,
) -> Dict[str, Any]:
    """对一张分镜首帧图执行审查并落库。

    返回对外结论（含 verdict）；前置条件不满足返回 ``{"status": "skipped", "reason": ...}``。
    asset_id 缺省取当前选中首帧。force=True 跳过幂等短路重新审查（手动复审）。
    上传的图没有生成任务（无 ai_tool）时照常审查但无处落库，结论带 persisted=False。
    """
    trigger = trigger if trigger in ("auto", "manual") else "auto"
    if not is_enabled():
        return _skipped("disabled")
    try:
        scene = StoryboardSceneModel.get_by_id(int(scene_id))
    except Exception as exc:
        logger.warning("[shot-conformity] scene=%s 读取失败（fail-open）: %s", scene_id, exc)
        return _skipped("scene_load_failed")
    if scene is None:
        return _skipped("scene_not_found")
    prompt_json = scene_prompt_json(scene)
    if not has_three_code(prompt_json):
        return _skipped("no_three_code")
    try:
        asset, tool = _resolve_target(scene, asset_id)
    except Exception as exc:
        logger.warning("[shot-conformity] scene=%s 首帧资产读取失败（fail-open）: %s", scene_id, exc)
        return _skipped("image_not_ready")
    if asset is None:
        return _skipped("image_not_ready")
    shot_url = _result_url(asset, tool)
    if not shot_url:
        return _skipped("image_not_ready")

    try:
        storyboard_id = int(field_of(scene, "storyboard_id"))
        storyboard = StoryboardModel.get_by_id(storyboard_id)
        rows = StoryboardSceneModel.list_by_storyboard(storyboard_id)
        chain = chain_codes_for_scene(scene, prompt_json, rows)
        inputs = build_review_inputs(
            scene, prompt_json, storyboard, shot_url=shot_url, chain_codes=chain,
            generation_ref_urls=_tool_ref_urls(tool),
        )
    except Exception as exc:
        logger.warning("[shot-conformity] scene=%s 审查材料组装失败（fail-open）: %s", scene_id, exc)
        return _skipped("inputs_failed")
    if inputs is None:
        return _skipped("no_three_code")

    scene_pk = int(field_of(scene, "id"))
    asset_pk = int(field_of(asset, "id"))
    tool_id = int(field_of(tool, "id")) if tool is not None else None

    # 认领：同一张图已有进行中/仍有效的结论就直接返回，否则盖「审查中」戳。
    # previous 快照领取前的旧结论：busy 放弃时按它恢复（error 是终态，不能拿
    # busy 这种「没审成」把旧结论顶掉）。
    previous: Dict[str, Any] = {}
    with _CLAIM_LOCKS[hash((scene_pk, asset_pk)) % len(_CLAIM_LOCKS)]:
        if tool is not None:
            existing = read_report(tool)
            if tool_id is not None and not force:
                if existing.get("verdict") == "pending" and _pending_alive(existing):
                    return _public(existing)
                if (
                    existing.get("verdict") in _FINAL_VERDICTS
                    and not _is_stale(existing, inputs.fingerprint)
                ):
                    return _public(existing)
            previous = dict(existing)
        if tool_id is not None:
            write_report(tool_id, {
                "verdict": "pending",
                "trigger": trigger,
                "started_at": _now(),
                "space_fingerprint": inputs.fingerprint,
            })

    if not _SLOTS.acquire(timeout=_C.CLAIM_WAIT_TIMEOUT):
        # 并发名额长时间被占：不落 error（等不到名额≠审查失败），恢复领取前的
        # 旧结论，等下次触发或手动复审。后台派发走队列后这条只剩手动审查撞上
        # 两个后台审查同时在跑的极端情况才会走到。
        if tool_id is not None and previous:
            write_report(tool_id, previous)
        elif tool_id is not None:
            # 首次审查（没有旧结论可恢复）：清掉刚才盖的 pending 戳，
            # 否则徽标会空转「审查中」直到 TTL 过期。
            write_report(tool_id, {})
        # 提前返回：不能顺流到函数尾部——那里会把刚恢复的旧结论又被
        # skipped 垃圾条目覆盖掉（首轮测试抓出）。
        return {"status": "skipped", "reason": "busy"}
    try:
        result = asyncio.run(asyncio.wait_for(judge_review(inputs), timeout=_C.TOTAL_TIMEOUT))
    except Exception as exc:
        logger.warning(
            "[shot-conformity] scene=%s asset=%s 审查失败（fail-open，不影响成图）: %s: %s",
            scene_id, asset_pk, type(exc).__name__, exc,
        )
        result = {"verdict": "error", "error": str(exc)[:300] or type(exc).__name__}
    finally:
        _SLOTS.release()

    report = {
        **result,
        "trigger": trigger,
        "checked_at": _now(),
        "space_fingerprint": inputs.fingerprint,
    }
    persisted = write_report(tool_id, report) if tool_id is not None else False
    out = _public(report)
    out["persisted"] = persisted
    logger.info(
        "[shot-conformity] scene=%s asset=%s 审查完成 verdict=%s issues=%s trigger=%s",
        scene_id, asset_pk, out.get("verdict"), len(out.get("issues") or []), trigger,
    )
    return out


def get_shot_conformity(scene_id: int, asset_id: Any = None) -> Dict[str, Any]:
    """只读：某镜（默认当前选中首帧）的审查结论，不调模型。"""
    out: Dict[str, Any] = {
        "scene_id": int(scene_id), "asset_id": None, "eligible": False, "reason": None, "report": None,
    }
    try:
        scene = StoryboardSceneModel.get_by_id(int(scene_id))
    except Exception as exc:
        logger.warning("[shot-conformity] scene=%s 读取失败: %s", scene_id, exc)
        out["reason"] = "scene_load_failed"
        return out
    if scene is None:
        out["reason"] = "scene_not_found"
        return out
    prompt_json = scene_prompt_json(scene)
    if not has_three_code(prompt_json):
        out["reason"] = "no_three_code"
        return out
    asset, tool = _resolve_target(scene, asset_id)
    if asset is None or not _result_url(asset, tool):
        out["reason"] = "image_not_ready"
        return out
    out["eligible"] = True
    out["asset_id"] = int(field_of(asset, "id"))
    if tool is None:
        out["reason"] = "not_persisted"
        return out
    try:
        fingerprint = current_fingerprint(scene)
    except Exception as exc:
        logger.warning("[shot-conformity] scene=%s 3D 指纹计算失败: %s", scene_id, exc)
        fingerprint = ""
    stored = read_report(tool)
    report = _report_for_read(stored, fingerprint)
    if report is None and str(stored.get("verdict") or "") == "pending":
        out["reason"] = "review_interrupted"
    out["report"] = report
    return out


def list_storyboard_conformity(storyboard_id: int) -> Dict[str, Dict[str, Any]]:
    """只读：全故事板每镜「当前选中首帧」的结论摘要，{scene_id(字符串): 条目}。

    无 3D 空间代码的镜不进结果（界面据此不出徽标）。指纹只算 3D 空间本身，
    不取生图参考图清单，整板一次只多两条查询。
    """
    scenes = StoryboardSceneModel.list_by_storyboard(int(storyboard_id))
    fingerprints = scene_fingerprints(scenes)
    rows = load_selected_first_frame_rows(int(storyboard_id))
    items: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        scene_pk = int(row["scene_id"])
        if scene_pk not in fingerprints:
            continue
        stored_extra = parse_extra_config_dict(row.get("extra_config"))
        stored_raw = stored_extra.get(EXTRA_KEY)
        stored = dict(stored_raw) if isinstance(stored_raw, dict) else {}
        asset_id = row.get("asset_id")
        items[str(scene_pk)] = {
            "scene_id": scene_pk,
            "asset_id": int(asset_id) if asset_id else None,
            "report": _report_for_read(stored, fingerprints.get(scene_pk, "")),
        }
    return items


def _tool_ref_urls(tool: Any) -> list:
    """ai_tools.image_path → 当次生成实际发出的参考图 URL 列表（保序、去空白）。"""
    if tool is None:
        return []
    return [
        url.strip() for url in str(field_of(tool, "image_path") or "").split(",") if url.strip()
    ]


def _generation_info(tool: Any) -> Dict[str, Any]:
    """ai_tools 行 → 生成输入摘要（弹窗下方展示用）。

    prompt / ref_images 是生成时刻落库的最终完整提示词与实际传入的参考图 URL
    （含图例、构图指令等系统注入段）；上传图没有生成任务，source=uploaded。
    """
    if tool is None:
        return {
            "source": "uploaded", "task_label": "", "mode": "", "ratio": "",
            "image_size": "", "created_at": "", "prompt": "", "ref_images": [],
        }
    extra = parse_extra_config_dict(getattr(tool, "extra_config", None))
    snapshot = extra.get("generation_snapshot")
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    task_label = str(snapshot.get("model_name") or "").strip()
    if not task_label:
        task_label = str(field_of(tool, "type") or "")
    return {
        "source": "generated",
        "task_label": task_label,
        "mode": str(snapshot.get("mode") or "").strip(),
        "ratio": str(field_of(tool, "ratio") or snapshot.get("ratio") or "").strip(),
        "image_size": str(field_of(tool, "image_size") or "").strip(),
        "created_at": str(field_of(tool, "create_time") or "").strip(),
        "prompt": str(field_of(tool, "prompt") or ""),
        "ref_images": _tool_ref_urls(tool),
    }


def get_generation_inputs(scene_id: int, asset_id: Any = None) -> Dict[str, Any]:
    """只读：徽标弹窗的数据源——成图 vs 3D 空间两侧对比 + 生成输入，不调模型。

    对比两侧与审查同源（build_review_inputs 同一函数产出）：3D 侧就是生图/
    审查实际注入的那批参考图（其中宽幅环境图严格取自当次 ai_tools.image_path）；
    生成输入读 ai_tools 行（生成时刻的最终提示词与实际传入的参考图）。审查结论
    由前端合并既有只读接口，这里不重复拼。
    """
    out: Dict[str, Any] = {
        "scene_id": int(scene_id), "asset_id": None,
        "eligible": False, "reason": None,
        "shot_url": "", "three_ref_url": "", "top_view_url": "", "top_view_kind": "",
        "wide_scene_url": "",
        "scene_url": "", "scene_label": "",
        "actor_refs": [], "perspective": "", "character_desc": "", "scene_desc": "",
        "composition_directive": "", "generation": None,
    }
    try:
        scene = StoryboardSceneModel.get_by_id(int(scene_id))
    except Exception as exc:
        logger.warning("[shot-conformity] scene=%s 读取失败: %s", scene_id, exc)
        out["reason"] = "scene_load_failed"
        return out
    if scene is None:
        out["reason"] = "scene_not_found"
        return out
    prompt_json = scene_prompt_json(scene)
    if not has_three_code(prompt_json):
        out["reason"] = "no_three_code"
        return out
    asset, tool = _resolve_target(scene, asset_id)
    shot_url = _result_url(asset, tool) if asset is not None else ""
    if not shot_url:
        out["reason"] = "image_not_ready"
        return out
    out["eligible"] = True
    out["asset_id"] = int(field_of(asset, "id"))
    out["shot_url"] = shot_url
    out["generation"] = _generation_info(tool)
    try:
        storyboard_id = int(field_of(scene, "storyboard_id") or 0)
        storyboard = StoryboardModel.get_by_id(storyboard_id)
        rows = StoryboardSceneModel.list_by_storyboard(storyboard_id)
        chain = chain_codes_for_scene(scene, prompt_json, rows)
        inputs = build_review_inputs(
            scene, prompt_json, storyboard, shot_url=shot_url, chain_codes=chain,
            generation_ref_urls=_tool_ref_urls(tool),
        )
    except Exception as exc:
        logger.warning("[shot-conformity] scene=%s 对比材料组装失败: %s", scene_id, exc)
        inputs = None
    if inputs is not None:
        out.update({
            "three_ref_url": inputs.three_ref_url,
            "top_view_url": inputs.top_view_url,
            "top_view_kind": inputs.top_view_kind,
            "wide_scene_url": inputs.wide_scene_url,
            "scene_url": inputs.scene_url,
            "scene_label": inputs.scene_label,
            "actor_refs": inputs.actor_refs,
            "perspective": inputs.perspective,
            "character_desc": inputs.character_desc,
            "scene_desc": inputs.scene_desc,
            "composition_directive": inputs.composition_directive,
        })
    return out


def _review_worker() -> None:
    """固定工作线程：逐个消费队列里的自动审查，异常只记日志（fail-open）。"""
    while True:
        scene_pk, asset_pk = _REVIEW_QUEUE.get()
        try:
            review_shot_conformity(scene_pk, asset_pk, trigger="auto")
        except Exception as exc:
            logger.warning(
                "[shot-conformity] scene=%s asset=%s 后台审查线程异常（fail-open）: %s",
                scene_pk, asset_pk, exc,
            )


def _ensure_workers() -> bool:
    """惰性启动固定数量的工作线程（首次派发时才起，import 无副作用）。

    部分启动失败（起了 1 个第 2 个没起来）不置位标志，下次派发补起——队列
    天然防重，多一个消费者无害；全部失败 fail-open 返回 False（本条不审查）。
    """
    if _WORKERS_STARTED.is_set():
        return True
    try:
        for index in range(_C.MAX_CONCURRENT_REVIEWS):
            threading.Thread(
                target=_review_worker,
                name=f"shot-conformity-worker-{index}",
                daemon=True,
            ).start()
    except Exception as exc:
        logger.warning("[shot-conformity] 审查工作线程启动失败（fail-open）: %s", exc)
        return False
    _WORKERS_STARTED.set()
    return True


def spawn_shot_conformity_review(scene_id: Any, asset_id: Any) -> bool:
    """后台审查派发（fire-and-forget）：现有代码在「首帧图就绪」处调用这一行即可。

    入队即返回，固定工作线程逐个消费（批次完成时多镜同时触发只会排队，
    不再每镜开线程），绝不阻塞调用方、绝不抛错。模块关闭或未开自动审查时
    直接返回 False。
    """
    if not is_enabled() or not _C.AUTO_REVIEW_ON_COMPLETE:
        return False
    try:
        scene_pk = int(scene_id)
        asset_pk = int(asset_id)
    except (TypeError, ValueError):
        return False
    if not _ensure_workers():
        return False
    _REVIEW_QUEUE.put((scene_pk, asset_pk))
    return True
