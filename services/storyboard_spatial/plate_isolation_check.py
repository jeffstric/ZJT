# -*- coding: utf-8 -*-
"""对面图机位隔离 VL 自检兜底（路线A第三层防线，2026-11-21 拍板实施）。

|Δ|≥90° 分镜注入固定 180° 对面图后，远档全景镜成图机位仍可能被对面图带偏
（隔离指令压不住的模型服从随机性长尾）。生图完成后程序化自检：VL 判定
「点名实体（真机位身后/身旁、真实视野不可见）是否入画」——点名清单由
resolve_scene_plate_override 按布景世界+本镜机位程序化算出，与隔离指令共用
同一真源。判定链路：

- 自动重提**默认关闭**（2026-11-24 用户要求：未经同意不得替用户重新生成；
  ScenePlateIsolationConstants.AUTO_RESUBMIT_ON_FAIL=False 时 FAIL 只回写
  verdict 与日志，是否重新生成由用户决定）。
- 开关打开时的链路：首次提交 attempt=1；VL 判 FAIL → 带图自动重试一次
  （attempt=2，同构成）；仍 FAIL → 降级 attempt=3 不传写实场景图重新生成
  （宁缺毋错，handoff §3 降级路线），降级镜不再自检（attempt 上限在
  config/scene_plate_isolation_constants.ScenePlateIsolationConstants）。
  ⚠️ 重新打开前先修两处缺陷：降级镜摘掉了隔离指令段与点名禁令；降级镜
  不盖章、不再自检（docs/storyboard/scene_plate_angle_cache.md §0.11.3）。

元数据契约（ai_tools.extra_config.plate_isolation，后端自有字段无前端写竞争）：
提交时 generate_image._stamp_plate_isolation_meta 盖章
``{entities, attempt, plate_suppressed}``；本模块完成判定后回写同一键
``{..., verdict: pass|fail|error, visible, checked_at}``——verdict 存在即幂等
短路，轮询/批次双触发路径不会重复检查或无限重试。

执行约定：run_plate_isolation_check_sync 只能在 worker 线程（to_thread /
调度器线程）运行——内部用 asyncio.run 包装异步 VL 链（执行模型同
photo_camera_solver.solve_photo_camera_sync；事件循环线程直接调用会
RuntimeError）。触发点：
- api/storyboard.get_scene_task_status 轮询到延迟选中切换（asyncio.to_thread
  + create_task，不阻塞轮询）；
- 批次对账完成回写（daemon 线程，覆盖无页面轮询的批次）。
任何失败 fail-open：只记日志，绝不影响轮询与批次主流程。
"""
import asyncio
import json
import logging
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from config.constant import (
    AI_TOOL_STATUS_COMPLETED,
    IMAGE_DESCRIBE_PREFERRED_MODEL,
    IMAGE_DESCRIBE_PREFERRED_VENDOR,
    PLATE_ISOLATION_FETCH_TIMEOUT,
    PLATE_ISOLATION_LLM_TIMEOUT,
    PLATE_ISOLATION_TOTAL_TIMEOUT,
)
from config.scene_plate_isolation_constants import ScenePlateIsolationConstants
from model.ai_tools import AIToolsModel, parse_extra_config_dict
from model.storyboard import StoryboardModel
from model.storyboard_scene import StoryboardSceneModel
from model.storyboard_scene_asset import StoryboardSceneAssetModel
from model.user_tokens import UserTokensModel
from services.vl_gateway import call_vl, image_url_to_base64, pick_vl_model

logger = logging.getLogger(__name__)

# ai_tools.extra_config 的自检元数据键
PLATE_ISOLATION_EXTRA_KEY = "plate_isolation"

_SYSTEM_PROMPT = (
    "你是影视镜头画面审片员。给你一张分镜成图和一份实体名单，这些实体位于"
    "拍摄机位的身后或紧贴机位（会被机身挡住/落在视野外），真实视野中不可能出现。"
    "请逐个判断画面里是否出现了这些实体——同名或同类型物件都算（如名单里的"
    "「洗手台」对应画面中的洗手台/面盆台，「方镜」对应墙上的方形镜子）。"
    "只输出 JSON（禁止 markdown 代码块与任何解释）："
    '{"visible": ["画面中出现的实体名", ...]}；'
    '画面中没有名单里的任何实体时输出 {"visible": []}。'
)

_USER_TEXT_TMPL = (
    "实体名单：{names}\n"
    "请判断这张画面里出现了名单中的哪些实体（不在名单里的东西不用管），"
    "只输出 JSON。"
)


def parse_visible_entities(content: Any, entities: List[str]) -> List[str]:
    """容错解析 VL 回复（纯函数，pytest 覆盖）：只保留点名清单内的名字。

    容忍 markdown 代码块包裹与前后噪声；JSON 缺失/非法/不是 dict 时返回
    空列表外的 None 以示「无法判定」——调用方把无法判定与「无入画」区分开
    （无法判定记 verdict=error，不触发重试）。
    """
    known = [str(name or "").strip() for name in entities if str(name or "").strip()]
    if not known:
        return []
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
    visible_raw = data.get("visible")
    if not isinstance(visible_raw, list):
        return None
    out: List[str] = []
    for item in visible_raw:
        name = str(item or "").strip()
        if not name:
            continue
        # VL 可能复述全名或组合词（「画面里有洗手台与方镜」）：按包含关系
        # 归一回落到点名清单内的全部命中名，防止清单外噪声混入判定。
        for known_name in known:
            if known_name in name or name in known_name:
                out.append(known_name)
    return list(dict.fromkeys(out))


async def _judge_visible_entities(
    image_url: str,
    entities: List[str],
    *,
    user_id: Optional[int],
    auth_token: Optional[str],
) -> List[str]:
    """异步 VL 链：挑模型 → 取图 → 判定入画名单。失败抛异常（调用方 fail-open）。"""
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
            user_id=user_id,
        ),
        timeout=PLATE_ISOLATION_FETCH_TIMEOUT + 5,
    )
    if not ok or not data_url:
        raise RuntimeError(f"成图读取失败: {err or '未知错误'}")
    ok, content, err = await asyncio.wait_for(
        call_vl(
            _SYSTEM_PROMPT,
            _USER_TEXT_TMPL.format(names="、".join(entities)),
            data_url,
            model=picked.get("name"),
            llm_timeout=PLATE_ISOLATION_LLM_TIMEOUT,
            vendor_id=picked.get("vendor_id"),
            model_id=picked.get("model_id"),
            auth_token=auth_token,
            temperature=0.2,
            max_tokens=200,
        ),
        timeout=PLATE_ISOLATION_LLM_TIMEOUT,
    )
    if not ok:
        raise RuntimeError(str(err or "视觉模型调用失败"))
    return parse_visible_entities(content, entities)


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


def _safe_task_type(tool: Any) -> Optional[int]:
    """原任务的生图模型 task_type（ai_tools.type）；非法回退 None（走用户偏好）。"""
    try:
        value = int(getattr(tool, "type", None))
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _stamp_verdict(tool_id: int, iso: Dict[str, Any], patch: Dict[str, Any]) -> None:
    """回写判定结果到 extra_config.plate_isolation（失败只打日志）。

    读-改-写**全量 extra_config**、只覆盖 plate_isolation 包裹键——2026-11-22
    真机事故修正：早期版本直接把 {**iso, **patch} 整体写回，丢掉了
    plate_isolation 包裹（下次检查读到 None 按非隔离镜跳过）且覆盖掉
    generation_snapshot 等兄弟键。
    """
    try:
        tool = AIToolsModel.get_by_id(int(tool_id))
        extra = parse_extra_config_dict(getattr(tool, "extra_config", None)) if tool else {}
        extra[PLATE_ISOLATION_EXTRA_KEY] = {**iso, **patch}
        AIToolsModel.update_only_fields(
            int(tool_id),
            extra_config=json.dumps(extra, ensure_ascii=False),
        )
    except Exception as exc:
        logger.warning("[plate-isolation] ai_tools=%s 判定回写失败: %s", tool_id, exc)


def _resubmit_for_retry(
    scene: Any,
    entities: List[str],
    *,
    attempt: int,
    suppress: bool,
    task_type: Optional[int] = None,
) -> None:
    """FAIL 后自动重试/降级（同构成重新生成；suppress=True 不传写实场景图）。

    仅在 ScenePlateIsolationConstants.AUTO_RESUBMIT_ON_FAIL=True 时被调用
    （默认关闭，2026-11-24 用户要求：未经同意不得替用户重新生成）。

    令牌回退故事板主人未过期令牌（与批次提交同口径，scene_plate._plate_token
    的语义）；task_type 锁定与原任务相同的生图模型（ai_tools.type），避免重试
    漂移到别的模型槽位。无可用令牌/提交失败只打日志（fail-open，坏图保留不阻塞）。
    """
    from services.storyboard_agent_cli_service import StoryboardAgentCliService

    storyboard = StoryboardModel.get_by_id(int(getattr(scene, "storyboard_id") or 0))
    if storyboard is None:
        logger.warning("[plate-isolation] scene=%s 重试失败：故事板不存在", getattr(scene, "id", "?"))
        return
    owner_id = int(storyboard.user_id)
    try:
        token = str(UserTokensModel.get_token_by_user_id(owner_id) or "").strip()
    except Exception:
        token = ""
    if not token:
        logger.warning("[plate-isolation] scene=%s 重试失败：无可用登录令牌（fail-open）", getattr(scene, "id", "?"))
        return
    service = StoryboardAgentCliService()
    service.generate_image(
        int(scene.id),
        owner_id,
        auth_token=token,
        asset_type="first_frame",
        task_type=task_type,
        suppress_scene_plate=suppress,
        plate_isolation_meta={
            "entities": list(entities),
            "attempt": int(attempt),
            "plate_suppressed": bool(suppress),
        },
    )
    logger.info(
        "[plate-isolation] scene=%s 隔离自检 FAIL → 已重试 attempt=%s suppress=%s",
        getattr(scene, "id", "?"), attempt, suppress,
    )


def run_plate_isolation_check_sync(
    scene_id: int,
    asset_id: int,
) -> Optional[Dict[str, Any]]:
    """对已完成的首帧资产执行机位隔离自检；FAIL 时按 attempt 自动重试/降级。

    任何一步不满足（非隔离镜 / 已有 verdict / attempt 超限 / 成图缺失 /
    VL 失败）都直接返回 None，只打日志。返回判定摘要（日志与测试用）。
    取图不带用户目录限定（user_id=None）：成图是 /upload/cache/ 下的站级
    生成资产，传轮询者 user_id 会被 resolve_upload_path 限进 workflow/<uid>
    而误报「非法的图片路径」（2026-11-22 真机实测）；路径安全由
    resolve_upload_path 的防穿越校验承担。
    """
    scene = StoryboardSceneModel.get_by_id(int(scene_id))
    if scene is None:
        return None
    asset = StoryboardSceneAssetModel.get_by_id(int(asset_id))
    if asset is None or str(getattr(asset, "asset_type") or "") != "first_frame":
        return None
    tool = AIToolsModel.get_by_id(int(asset.ai_tool_id)) if asset.ai_tool_id else None
    if tool is None:
        return None
    status = int(tool.status if tool.status is not None else 0)
    if status != AI_TOOL_STATUS_COMPLETED:
        return None
    extra = parse_extra_config_dict(getattr(tool, "extra_config", None))
    iso = extra.get(PLATE_ISOLATION_EXTRA_KEY)
    if not isinstance(iso, dict):
        return None  # 非隔离镜（未盖章）
    if iso.get("verdict"):
        return None  # 已判定（幂等短路：轮询/批次双触发只跑一次）
    entities = [str(name).strip() for name in (iso.get("entities") or []) if str(name).strip()]
    if not entities:
        return None
    attempt = int(iso.get("attempt") or 1)
    if attempt > ScenePlateIsolationConstants.MAX_ISOLATION_RETRY + 1:
        return None  # 降级镜（attempt=3）不再自检，宁缺毋错接受
    image_url = _tool_result_url(tool)
    if not image_url:
        return None

    tool_id = int(tool.id)
    try:
        content = asyncio.run(
            asyncio.wait_for(
                _judge_visible_entities(
                    image_url,
                    entities,
                    user_id=None,
                    auth_token=None,
                ),
                timeout=PLATE_ISOLATION_TOTAL_TIMEOUT,
            )
        )
    except Exception as exc:
        logger.warning(
            "[plate-isolation] scene=%s asset=%s VL 自检失败（fail-open 保留成图）: %s",
            scene_id, asset_id, exc,
        )
        _stamp_verdict(tool_id, iso, {
            "verdict": "error",
            "error": str(exc)[:300],
            "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })
        return None

    visible = content if content is not None else None
    if visible is None:
        # VL 回复无法解析：不触发重试（避免噪声判定烧算力），记 error 可查
        logger.warning(
            "[plate-isolation] scene=%s asset=%s VL 回复无法解析（fail-open）",
            scene_id, asset_id,
        )
        _stamp_verdict(tool_id, iso, {
            "verdict": "error",
            "error": "vl_response_unparsable",
            "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })
        return None

    verdict = "fail" if visible else "pass"
    _stamp_verdict(tool_id, iso, {
        "verdict": verdict,
        "visible": visible,
        "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })
    summary = {"scene_id": int(scene_id), "asset_id": int(asset_id), "verdict": verdict, "visible": visible}
    logger.info("[plate-isolation] 自检完成: %s", summary)
    if verdict == "pass":
        return summary
    if not ScenePlateIsolationConstants.AUTO_RESUBMIT_ON_FAIL:
        # 自动重提开关关闭（默认）：只留判定记录供排查，成图原样保留，
        # 是否重新生成由用户在页面上决定。
        logger.warning(
            "[plate-isolation] scene=%s asset=%s 隔离自检 FAIL（visible=%s）——"
            "自动重提开关已关闭（AUTO_RESUBMIT_ON_FAIL=False），保留成图不重试",
            scene_id, asset_id, visible,
        )
        return summary
    next_attempt = attempt + 1
    suppress = next_attempt > ScenePlateIsolationConstants.MAX_ISOLATION_RETRY + 1
    try:
        _resubmit_for_retry(
            scene,
            entities,
            attempt=next_attempt,
            suppress=suppress,
            task_type=_safe_task_type(tool),
        )
    except Exception as exc:
        logger.warning(
            "[plate-isolation] scene=%s 重试提交失败（fail-open 保留成图）: %s", scene_id, exc
        )
    return summary


__all__ = [
    "PLATE_ISOLATION_EXTRA_KEY",
    "parse_visible_entities",
    "run_plate_isolation_check_sync",
]
