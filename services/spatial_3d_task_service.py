"""异步 3D 空间生成任务 worker（spatial_3d_task）。

storyboard_spatial_prompt_plan.md P2（D2）：拆分发布完即返回，three_scene_code
由本服务后台逐镜生成、审核、守卫 patch 写回。租约/看门狗沿用 script_split_task
的模式（task/script_split_task.py），预算常量在 SpatialPromptConstants。

调度口径：
- 每个 worker tick 领取一个任务、推进**一镜**（段内串行的最简形态：上一镜
  代码写回后才生成下一镜，链输入天然成立；整板按 sort_order 串行——段间
  并行留待成功率观察后再做，避免多 worker 同时写同一板）。
- 领取契约（同 script_split_task）：queued **与 running 中间态**都可领取，条件是
  租约未持有/已过期（lease_until IS NULL OR < NOW()）；候选在事务内 FOR UPDATE
  取，双 worker 不会同时持有同一任务。一 tick 推进一镜后 release_lease 只清租约、
  状态保持 running，下个 tick 才能续领同一任务把剩余镜跑完。
- 同板同时只允许一个活跃任务：active_key 唯一索引（终态置 NULL）。
- 商业授权门：领取后再判一次 spatial provider（3D 是商业能力，fail-closed）。
- 失败处理：单镜生成重试 SHOT_MAX_ATTEMPTS 次；3D-vs-意图审核不一致时带
  反馈重生成 ≤ SPATIAL_INTENT_AUDIT_MAX_RETRIES 次，仍不一致落
  location_diagnostics[spatial_intent_unmet] 并保留最后一版代码；单镜终态
  不阻塞其余镜。全部镜终态后任务 completed。
- 写回保护：patch_prompt_json_if_unchanged（存在性 + update_at 快照），
  快照在任务创建时按镜记录；用户中途删镜/改文本 → scene_modified，留空
  供手动「重新生成 3D」。

入口（task/scheduler.py 注册）：``process_spatial_3d_tasks``；
创建（engine 发布完成钩子）：``create_for_storyboard``。
"""
import asyncio
import logging
import time
from datetime import datetime
from functools import partial
from typing import Any, Dict, List, Optional, Tuple

from config.constant import SpatialPromptConstants
from model.location import LocationModel
from model.spatial_3d_task import Spatial3dTaskModel
from model.storyboard import StoryboardModel
from model.storyboard_scene import StoryboardSceneModel
from services.storyboard_spatial.env_glbs import location_world_code
from services.storyboard_spatial.three_code import (
    parse_stage_blocks,
)
from utils.sentry_util import SentryUtil

logger = logging.getLogger(__name__)


class LeaseLostError(RuntimeError):
    """当前步骤已不再持有 claim 租约，禁止继续写任务状态。"""


def spatial_3d_async_enabled() -> bool:
    """异步 3D 任务总开关（D2；依赖空间提示词模式开启）。"""
    return (
        SpatialPromptConstants.SPATIAL_3D_ASYNC_ENABLED
        and SpatialPromptConstants.SPATIAL_PROMPT_ENABLED
    )


def _scene_field(scene: Any, name: str, default: Any = None) -> Any:
    """读分镜行字段：list_by_storyboard 返回 to_dict() 后的 dict，get_by_id 返回实体。

    dict 上 getattr 恒取默认值——曾让全板分镜的 id 折叠成 0（任务 shots=1、
    逐镜生成恒报「分镜不存在」）。两种形态都要能读，口径同
    shot_three_scene_generate._sort_key。
    """
    if isinstance(scene, dict):
        return scene.get(name, default)
    return getattr(scene, name, default)


def _update_at_snapshot(value: Any) -> str:
    """写回保护快照：update_at 的 SQL 等值比较字面量。

    dict 行给的是 to_dict() 的 ISO 串（T 分隔）、实体给 datetime——统一成
    MySQL 的 'YYYY-MM-DD HH:MM:SS'，不依赖服务端对 T 分隔符的支持；解析不了
    的原样保留（空串 = 无快照，退化为无条件 patch）。
    """
    if isinstance(value, datetime):
        return str(value)
    text = str(value or "")
    try:
        return str(datetime.fromisoformat(text))
    except ValueError:
        return text


def _prompt_dict(scene: Any) -> Dict[str, Any]:
    import json as _json

    raw = _scene_field(scene, "prompt_json")
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = _json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


def _sort_key(scene: Any) -> Tuple[float, int]:
    try:
        sort_order = float(_scene_field(scene, "sort_order", 0) or 0)
    except (TypeError, ValueError):
        sort_order = 0.0
    try:
        scene_id = int(_scene_field(scene, "id", 0) or 0)
    except (TypeError, ValueError):
        scene_id = 0
    return (sort_order, scene_id)


def _location_id_of(prompt: Dict[str, Any]) -> Optional[int]:
    location = prompt.get("location")
    if not isinstance(location, dict):
        return None
    try:
        value = location.get("id")
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _aspect_of(storyboard: Any) -> Optional[float]:
    """故事板画幅比（workflow_ratio → aspect），失败返回 None（fail-open）。"""
    try:
        ratio = str(getattr(storyboard, "workflow_ratio", "") or "").strip()
        if not ratio:
            return None
        from services.storyboard_spatial.three_framing import aspect_from_ratio

        return aspect_from_ratio(ratio)
    except Exception:
        return None


def _scene_states(ordered_scenes: List[Any]) -> Dict[int, str]:
    """逐镜 3D 状态（状态接口/前端徽标口径）：
    ready=three_scene_code 非空；其余 pending（任务推进时变 running/failed）。"""
    states: Dict[int, str] = {}
    for scene in ordered_scenes or []:
        try:
            scene_id = int(_scene_field(scene, "id", 0) or 0)
        except (TypeError, ValueError):
            continue
        code = str(_prompt_dict(scene).get("three_scene_code") or "").strip()
        states[scene_id] = (
            SpatialPromptConstants.SHOT_STATE_READY if code
            else SpatialPromptConstants.SHOT_STATE_PENDING
        )
    return states


def create_for_storyboard(
    storyboard_id: int,
    user_id: int,
    *,
    script_split_task_id: Optional[int] = None,
    auth_token: Optional[str] = None,
    request: Optional[Dict[str, Any]] = None,
) -> Optional[Any]:
    """为故事板创建（或复用）异步 3D 生成任务；返回任务实体（可能为 None）。

    开关关闭 / 无商业授权 / 全板无待生成镜时不创建。同步 DB——调用方须在
    to_thread 线程中调用（engine 发布钩子已按此约定）。
    """
    if not spatial_3d_async_enabled():
        return None
    from services.storyboard_spatial.provider import is_available

    if not is_available():
        logger.info(
            "storyboard %s 空间商业能力不可用，跳过异步 3D 任务", storyboard_id,
        )
        return None
    ordered = StoryboardSceneModel.list_by_storyboard(int(storyboard_id)) or []
    ordered = sorted(ordered, key=_sort_key)
    states = _scene_states(ordered)
    total_shots = sum(
        1 for state in states.values()
        if state == SpatialPromptConstants.SHOT_STATE_PENDING
    )
    if total_shots <= 0:
        logger.info("storyboard %s 无待生成 3D 的分镜，跳过异步任务", storyboard_id)
        return None
    # 写回保护快照：create_at 时逐镜记录 update_at（用户中途改镜 → 拒写回）
    snapshots = {}
    for scene in ordered:
        try:
            scene_id = int(_scene_field(scene, "id", 0) or 0)
        except (TypeError, ValueError):
            continue
        if states.get(scene_id) == SpatialPromptConstants.SHOT_STATE_PENDING:
            snapshots[str(scene_id)] = _update_at_snapshot(
                _scene_field(scene, "update_at", ""),
            )
    task = Spatial3dTaskModel.create_task(
        storyboard_id=int(storyboard_id),
        user_id=int(user_id),
        script_split_task_id=script_split_task_id,
        total_shots=total_shots,
        request=dict(request or {}),
        config={SpatialPromptConstants.SCENE_SNAPSHOT_CONFIG_KEY: snapshots},
        auth_token=auth_token,
    )
    logger.info(
        "storyboard %s 异步 3D 任务已入队（id=%s, shots=%s）",
        storyboard_id, getattr(task, "id", None), total_shots,
    )
    return task


def spatial_3d_status(storyboard_id: int) -> Dict[str, Any]:
    """状态查询（GET /storyboard/{id}/spatial-3d-status 的数据源）。

    返回 {enabled, task: {id, status, phase, total, done, failed, progress},
    shots: {scene_id: pending/running/ready/failed}}。
    """
    ordered = StoryboardSceneModel.list_by_storyboard(int(storyboard_id)) or []
    ordered = sorted(ordered, key=_sort_key)
    shots = _scene_states(ordered)
    task = Spatial3dTaskModel.get_active_by_storyboard(int(storyboard_id))
    task_payload: Optional[Dict[str, Any]] = None
    if task is not None:
        progress = task.progress or {}
        for scene_id, state in (progress or {}).items():
            if isinstance(state, dict) and str(scene_id) in {
                str(k) for k in shots
            }:
                shots[int(scene_id)] = str(state.get("state") or shots[int(scene_id)])
        task_payload = {
            "id": task.id,
            "status": task.status,
            "phase": task.phase,
            "total_shots": int(task.total_shots or 0),
            "done_shots": int(task.done_shots or 0),
            "failed_shots": int(task.failed_shots or 0),
            "last_error_code": task.last_error_code,
            "last_error_message": task.last_error_message,
        }
    return {
        "enabled": spatial_3d_async_enabled(),
        "task": task_payload,
        "shots": shots,
    }


# ----------------------------- 单镜生成 -----------------------------

async def _generate_one_shot(
    *,
    scene_id: int,
    storyboard_id: int,
    auth_token: Optional[str],
    user_id: Optional[int],
    request: Dict[str, Any],
    aspect: Optional[float],
    deadline: float,
) -> Tuple[str, Optional[Dict[str, Any]]]:
    """生成一镜的 three_scene_code（含 3D-vs-意图审核与带反馈重生成）。

    返回 (code, audit_result)；生成失败抛 ShotThreeSceneGenerateError。
    deadline：本步绝对 deadline（loop.time() 基准），超时直接抛出。
    """
    from services.storyboard_spatial.exceptions import ShotThreeSceneGenerateError
    from services.storyboard_spatial import supplement_scene_three_scene as _supplement

    kwargs = dict(
        auth_token=auth_token,
        user_id=user_id,
        model=request.get("model"),
        model_id=request.get("model_id"),
        vendor_id=request.get("vendor_id"),
        write_back=False,
    )
    # 生成 + 审核链：审核不一致时带断言反馈重生成（≤ SPATIAL_INTENT_AUDIT_MAX_RETRIES）；
    # 重试耗尽保留最后一版代码（audit_result 不一致 → 写回时落
    # location_diagnostics[spatial_intent_unmet]）。
    feedback: List[str] = []
    audit_result: Optional[Dict[str, Any]] = None
    code = ""
    gen_rounds = SpatialPromptConstants.SPATIAL_INTENT_AUDIT_MAX_RETRIES + 1
    for round_index in range(gen_rounds):
        if asyncio.get_running_loop().time() > deadline:
            raise ShotThreeSceneGenerateError(
                "单镜生成预算耗尽", code="shot_budget_exhausted", status_code=504,
            )
        suffix = ""
        if feedback:
            suffix = (
                "上一版代码与空间意图声明存在以下不一致，重新生成时必须修正：\n- "
                + "\n- ".join(feedback)
            )
        result = await _supplement(int(scene_id), prompt_suffix=suffix, **kwargs)
        code = str(result.get("three_scene_code") or "").strip()
        if not code:
            raise ShotThreeSceneGenerateError(
                "生成结果为空", code="empty_code", status_code=502,
            )
        if not SpatialPromptConstants.SPATIAL_INTENT_AUDIT_ENABLED:
            return code, None
        audit_result = await _audit_shot(
            scene_id=scene_id, code=code, request=request,
            auth_token=auth_token, aspect=aspect,
        )
        if audit_result is None or audit_result.get("ok", True):
            return code, audit_result
        from services.storyboard_spatial import unmet_claims_feedback as _feedback
        feedback = _feedback(audit_result)
        logger.info(
            "scene %s 3D-vs-意图审核不一致（第 %d 轮），带反馈重生成: %s",
            scene_id, round_index + 1, "；".join(feedback)[:200],
        )
    return code, audit_result


async def _audit_shot(
    *,
    scene_id: int,
    code: str,
    request: Dict[str, Any],
    auth_token: Optional[str],
    aspect: Optional[float],
) -> Optional[Dict[str, Any]]:
    """3D-vs-意图审核（fail-open：审核不可用返回 None 放行）。"""
    from services.storyboard_spatial.provider import get_spatial_provider

    provider = get_spatial_provider()
    if provider is None or not hasattr(provider, "audit_spatial_intent"):
        return None
    scene = await asyncio.to_thread(StoryboardSceneModel.get_by_id, int(scene_id))
    if scene is None:
        return None
    prompt = _prompt_dict(scene)
    spatial_prompt = str(prompt.get("spatial_prompt") or "").strip()
    if not spatial_prompt:
        return None
    location_id = _location_id_of(prompt)
    world_code = ""
    if location_id:
        try:
            row = await asyncio.to_thread(LocationModel.get_by_id, int(location_id))
            # GLB 唯一权威（§30）：绑定 GLB 的场景按无世界处理
            world_code = location_world_code(row)
        except Exception:
            world_code = ""
    return await provider.audit_spatial_intent(
        spatial_prompt=spatial_prompt,
        code=code,
        world_code=world_code,
        aspect=aspect,
        model=str(request.get("model") or ""),
        model_id=request.get("model_id"),
        vendor_id=request.get("vendor_id"),
        auth_token=auth_token,
        enable_thinking=bool(request.get("enable_thinking", False)),
        thinking_effort=str(request.get("thinking_effort") or "medium"),
    )


def _recomputed_diagnostics(
    scene_id: int,
    prompt: Dict[str, Any],
    code: str,
    audit_result: Optional[Dict[str, Any]],
    aspect: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """写回时重算 location_diagnostics（拆分时算过的 desc 冲突按新代码刷新）。

    - desc_stage_conflict：纯几何复核（确定性），替换旧条目（新代码可能已
      消化旧冲突）；缺画幅/缺世界体块 fail-open 跳过；
    - spatial_intent_unmet：审核不一致且重试耗尽（新增，warning）。
    其余诊断（world/axis 等）原样保留。
    """
    from services.storyboard_spatial.provider import get_spatial_provider

    diagnostics = [
        dict(entry)
        for entry in (prompt.get("location_diagnostics") or [])
        if isinstance(entry, dict)
        and str(entry.get("code")) not in (
            "desc_stage_conflict",
            "desc_facing_back_conflict",
            SpatialPromptConstants.DIAG_INTENT_UNMET,
        )
    ]
    provider = get_spatial_provider()
    desc = str(prompt.get("scene_desc") or "").strip()
    try:
        from services.storyboard_spatial.three_framing import parse_three_code

        camera = (parse_three_code(code) or {}).get("camera")
        if provider is not None and camera and desc and aspect:
            location_id = _location_id_of(prompt)
            blocks = []
            if location_id:
                row = LocationModel.get_by_id(int(location_id))
                # GLB 唯一权威（§30）：绑定 GLB 的场景按无世界处理
                world_code = location_world_code(row)
                blocks = list(parse_stage_blocks(world_code) or [])
            if blocks:
                vis_list = provider.stage_block_visibility(camera, blocks, aspect) or []
                for conflict in provider.desc_stage_conflicts(desc, vis_list) or []:
                    diagnostics.append({
                        "code": "desc_stage_conflict",
                        "severity": "warning",
                        "message": (
                            f"画面描述写「{conflict['clause']}」，但按本镜 3D 机位与画幅，"
                            f"{conflict['fact']}"
                        ),
                    })
    except Exception as exc:
        logger.warning("scene %s 重算 desc 冲突诊断失败（跳过）: %s", scene_id, exc)
    if audit_result is not None and not audit_result.get("ok", True):
        for claim in audit_result.get("claims") or []:
            if claim.get("ok"):
                continue
            diagnostics.append({
                "code": SpatialPromptConstants.DIAG_INTENT_UNMET,
                "severity": "warning",
                "message": (
                    f"3D 与空间意图不一致：{claim.get('claim')}——"
                    f"{claim.get('reason')}"
                ),
            })
    return diagnostics


_VIDEO_SPATIAL_MARKER = "【机位朝向与背景】"


def _derived_video_segment(
    storyboard_id: int,
    scene_id: int,
    prompt: Dict[str, Any],
    code: str,
    aspect: Optional[float],
) -> str:
    """3D 镜视频 prompt 的派生空间段（【机位朝向与背景】，同步 DB/纯函数）。

    链口径与补建一致（shot_three_scene_generate.segment_chain_codes）：
    world ⊕ 段内已有代码。无 Provider/无事实时返回空串（fail-open）。
    """
    from services.storyboard_spatial.provider import get_spatial_provider
    from services.storyboard_spatial.three_composition import (
        replay_actor_chain,
        replay_stage_blocks,
    )
    from services.storyboard_spatial.three_framing import parse_three_code

    provider = get_spatial_provider()
    if provider is None:
        return ""
    try:
        camera = (parse_three_code(code) or {}).get("camera")
        if not camera:
            return ""
        location_id = _location_id_of(prompt)
        world_code = ""
        location_row = None
        if location_id:
            location_row = LocationModel.get_by_id(int(location_id))
            # GLB 唯一权威（§30）：绑定 GLB 的场景按无世界处理
            world_code = location_world_code(location_row)
        ordered = sorted(
            StoryboardSceneModel.list_by_storyboard(int(storyboard_id)) or [],
            key=_sort_key,
        )
        index = next(
            (
                i for i, scene in enumerate(ordered)
                if int(_scene_field(scene, "id", 0) or 0) == int(scene_id)
            ),
            -1,
        )
        if index < 0:
            return ""
        seed_codes, _previous_code = provider.segment_chain_codes(
            ordered, index, world_code,
        )
        chain = list(seed_codes) + [code]
        actors = replay_actor_chain(chain)
        blocks = replay_stage_blocks(chain)
        facts = provider.build_background_facts(camera, actors, blocks, aspect)
        # 基准锚点走 resolve_location_anchors（anchor_json 优先，GLB 唯一权威 §30）
        anchors = None
        if location_row is not None:
            try:
                from services.storyboard_spatial.location_anchors import (
                    resolve_location_anchors,
                )
                anchors = resolve_location_anchors(location_row)
            except Exception:
                anchors = None
        return provider.background_segment_text(
            facts, camera=camera, chain_codes=chain, anchors=anchors)
    except Exception as exc:
        logger.warning("scene %s 派生视频空间段失败（跳过）: %s", scene_id, exc)
        return ""


async def _write_back_shot(
    *,
    scene_id: int,
    storyboard_id: int,
    code: str,
    audit_result: Optional[Dict[str, Any]],
    snapshots: Dict[str, Any],
    user_id: Optional[int],
    aspect: Optional[float] = None,
) -> str:
    """守卫 patch 写回（存在性 + update_at 快照 + 诊断刷新，单条原子 SQL）。

    3D 镜同时把【机位朝向与背景】派生段补进 video_prompt 列（幂等：已有
    标记段不重复追加）。返回 "written" / "scene_modified"；分镜不存在抛
    LookupError。
    """
    scene = await asyncio.to_thread(StoryboardSceneModel.get_by_id, int(scene_id))
    if scene is None:
        raise LookupError(f"scene {scene_id} not found")
    prompt = _prompt_dict(scene)
    diagnostics = await asyncio.to_thread(
        _recomputed_diagnostics, int(scene_id), prompt, code, audit_result, aspect,
    )
    updates: Dict[str, Any] = {
        "three_scene_code": code,
        "three_scene_code_initial": code,
    }
    if diagnostics:
        updates["location_diagnostics"] = diagnostics
    # 视频 prompt 派生空间段（storyboard_spatial_prompt_plan.md P3）：3D 镜的
    # 视频空间层 100% 来自派生——发布期 video_prompt 只有叙事，这里补上。
    video_prompt_value = None
    existing_video_prompt = str(_scene_field(scene, "video_prompt", "") or "").strip()
    segment = await asyncio.to_thread(
        _derived_video_segment, int(storyboard_id), int(scene_id),
        prompt, code, aspect,
    )
    if segment and _VIDEO_SPATIAL_MARKER not in existing_video_prompt:
        video_prompt_value = (
            f"{existing_video_prompt}\n{segment}" if existing_video_prompt else segment
        )
    expected = snapshots.get(str(scene_id)) or ""
    affected = await asyncio.to_thread(
        StoryboardSceneModel.patch_prompt_json_if_unchanged,
        int(scene_id),
        updates,
        expected or None,
        last_modified_user_id=user_id,
        video_prompt=video_prompt_value,
    )
    if not affected:
        # 幂等重写（同值）与并发冲突都返回 0：重读区分
        latest = await asyncio.to_thread(StoryboardSceneModel.get_by_id, int(scene_id))
        latest_code = str(_prompt_dict(latest).get("three_scene_code") or "").strip()
        if latest_code == code:
            return "written"
        return "scene_modified"
    return "written"


# ----------------------------- worker 主循环 -----------------------------

def _load_task_scenes(task) -> Tuple[Optional[Any], List[Any]]:
    storyboard = StoryboardModel.get_by_id(int(task.storyboard_id))
    if storyboard is None:
        return None, []
    ordered = StoryboardSceneModel.list_by_storyboard(int(task.storyboard_id)) or []
    return storyboard, sorted(ordered, key=_sort_key)


async def _advance_one_shot(task) -> bool:
    """推进一镜；返回 True 表示任务已终态（无需再领取）。

    进度写在 task.progress（{scene_id: {state, attempts, error_code}}），
    每镜处理后落库一次——崩溃/重启后由下个 tick 按 progress 续跑。
    """
    storyboard, ordered = await asyncio.to_thread(_load_task_scenes, task)
    if storyboard is None:
        Spatial3dTaskModel.update_status(
            task.id, SpatialPromptConstants.STATUS_FAILED,
            phase=SpatialPromptConstants.PHASE_DONE,
            error_code="no_storyboard", error_message="故事板不存在",
        )
        return True
    request = dict(task.request or {})
    snapshots = dict(
        (task.config or {}).get(SpatialPromptConstants.SCENE_SNAPSHOT_CONFIG_KEY) or {}
    )
    progress = dict(task.progress or {})
    done = int(task.done_shots or 0)
    failed = int(task.failed_shots or 0)

    # 商业授权门（领取后再判一次；fail-closed）
    from services.storyboard_spatial.provider import is_available

    if not is_available():
        Spatial3dTaskModel.update_status(
            task.id, SpatialPromptConstants.STATUS_FAILED,
            phase=SpatialPromptConstants.PHASE_DONE,
            error_code=SpatialPromptConstants.ERROR_LICENSE_REQUIRED,
            error_message="3D 空间商业授权不可用，任务终止（已写回的镜保留）",
        )
        return True

    deadline = (
        asyncio.get_running_loop().time()
        + SpatialPromptConstants.SHOT_STEP_BUDGET_SECONDS
    )
    total = int(task.total_shots or 0)
    for scene in ordered:
        try:
            scene_id = int(_scene_field(scene, "id", 0) or 0)
        except (TypeError, ValueError):
            continue
        state_entry = progress.get(str(scene_id))
        if isinstance(state_entry, dict) and state_entry.get("state") in (
            SpatialPromptConstants.SHOT_STATE_READY,
            SpatialPromptConstants.SHOT_STATE_FAILED,
        ):
            continue
        prompt = _prompt_dict(scene)
        if str(prompt.get("three_scene_code") or "").strip():
            # 用户/补建已在任务推进期间填上代码：按 ready 收尾
            progress[str(scene_id)] = {"state": SpatialPromptConstants.SHOT_STATE_READY}
            done += 1
            continue
        spatial_prompt = str(prompt.get("spatial_prompt") or "").strip()
        if not spatial_prompt:
            # 无空间意图字段（旧数据/用户清空）：无生成依据，按失败收尾
            progress[str(scene_id)] = {
                "state": SpatialPromptConstants.SHOT_STATE_FAILED,
                "error_code": "no_spatial_prompt",
            }
            failed += 1
            continue

        progress[str(scene_id)] = {"state": SpatialPromptConstants.SHOT_STATE_RUNNING}
        await asyncio.to_thread(
            Spatial3dTaskModel.save_progress, task.id,
            progress=progress, phase=SpatialPromptConstants.PHASE_GENERATING,
        )
        try:
            code, audit_result = await _generate_one_shot(
                scene_id=scene_id,
                storyboard_id=task.storyboard_id,
                auth_token=task.auth_token,
                user_id=task.user_id,
                request=request,
                aspect=_aspect_of(storyboard),
                deadline=deadline,
            )
            outcome = await _write_back_shot(
                scene_id=scene_id, storyboard_id=task.storyboard_id,
                code=code, audit_result=audit_result,
                snapshots=snapshots, user_id=task.user_id,
                aspect=_aspect_of(storyboard),
            )
            if outcome == "written":
                progress[str(scene_id)] = {"state": SpatialPromptConstants.SHOT_STATE_READY}
                done += 1
                if SpatialPromptConstants.SPATIAL_PROMPT_ENABLED:
                    await _purify_scene_narrative(
                        scene_id=scene_id, task=task,
                        aspect=_aspect_of(storyboard),
                    )
            else:
                progress[str(scene_id)] = {
                    "state": SpatialPromptConstants.SHOT_STATE_FAILED,
                    "error_code": SpatialPromptConstants.ERROR_SCENE_MODIFIED,
                }
                failed += 1
        except LookupError:
            progress[str(scene_id)] = {
                "state": SpatialPromptConstants.SHOT_STATE_FAILED,
                "error_code": SpatialPromptConstants.ERROR_SCENE_GONE,
            }
            failed += 1
        except Exception as exc:
            progress[str(scene_id)] = {
                "state": SpatialPromptConstants.SHOT_STATE_FAILED,
                "error_code": SpatialPromptConstants.ERROR_GENERATION_FAILED,
                "error": str(exc)[:300],
            }
            failed += 1
            logger.warning(
                "spatial_3d task %s scene %s 生成失败: %s", task.id, scene_id, exc,
            )
        await asyncio.to_thread(
            Spatial3dTaskModel.save_progress, task.id,
            progress=progress, total_shots=total,
            done_shots=done, failed_shots=failed,
            phase=SpatialPromptConstants.PHASE_GENERATING,
        )
        # 一 tick 一镜：把剩余镜留给下个 tick（取消/进度查询及时生效）
        return False

    # 全部镜已终态
    phase = SpatialPromptConstants.PHASE_DONE
    if failed > 0 and done <= 0:
        Spatial3dTaskModel.update_status(
            task.id, SpatialPromptConstants.STATUS_FAILED,
            phase=phase,
            error_code=SpatialPromptConstants.ERROR_GENERATION_FAILED,
            error_message=f"全部 {failed} 镜生成失败，可逐镜「重新生成 3D」重试",
        )
    else:
        Spatial3dTaskModel.update_status(
            task.id, SpatialPromptConstants.STATUS_COMPLETED,
            phase=phase,
            error_code=(
                SpatialPromptConstants.ERROR_INTENT_UNMET if failed > 0 else None
            ),
            error_message=(
                f"{failed} 镜未达成空间意图（已保留最后一版代码并落诊断）"
                if failed > 0 else None
            ),
        )
    return True


async def _lease_heartbeat(
    task_id: int,
    worker_id: str,
    stop_event: asyncio.Event,
) -> None:
    """周期续租；续租失败即通知编排层取消当前步骤（模式同 script_split_task）。"""
    interval = float(SpatialPromptConstants.LEASE_RENEW_INTERVAL_SECONDS)
    db_timeout = float(SpatialPromptConstants.LEASE_RENEW_DB_TIMEOUT_SECONDS)
    if interval <= 0 or interval > SpatialPromptConstants.TASK_LEASE_SECONDS / 3:
        raise LeaseLostError("invalid lease renew interval")
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
            return
        except asyncio.TimeoutError:
            pass
        try:
            renewed = await asyncio.wait_for(
                asyncio.to_thread(Spatial3dTaskModel.renew_lease, task_id, worker_id),
                timeout=db_timeout,
            )
        except Exception as exc:
            raise LeaseLostError(f"task {task_id} lease renew failed: {exc}") from exc
        if not renewed:
            raise LeaseLostError(f"task {task_id} lease owner changed")


async def _run_with_lease_heartbeat(task, worker_id: str) -> None:
    """并行守护单镜步骤和租约；任一续租失败都会取消业务 coroutine。"""
    stop_event = asyncio.Event()
    heartbeat = asyncio.create_task(
        _lease_heartbeat(task.id, worker_id, stop_event),
        name=f"spatial-3d-lease-{task.id}",
    )
    step = asyncio.create_task(
        asyncio.wait_for(
            _advance_one_shot(task),
            timeout=SpatialPromptConstants.SHOT_STEP_BUDGET_SECONDS + 60,
        ),
        name=f"spatial-3d-step-{task.id}",
    )
    try:
        done, _ = await asyncio.wait(
            {heartbeat, step}, return_when=asyncio.FIRST_COMPLETED,
        )
        if heartbeat in done:
            heartbeat_error = heartbeat.exception()
            if heartbeat_error is not None:
                step.cancel()
                await asyncio.gather(step, return_exceptions=True)
                raise heartbeat_error
        await step
    finally:
        stop_event.set()
        if not heartbeat.done():
            heartbeat.cancel()
        await asyncio.gather(heartbeat, return_exceptions=True)


async def process_spatial_3d_tasks() -> None:
    """单次 tick：领取一个 3D 任务并推进一镜（调度入口）。"""
    if not spatial_3d_async_enabled():
        return
    task = await asyncio.to_thread(Spatial3dTaskModel.claim_next_task)
    if task is None:
        return
    worker_id = str(task.worker_id or "")
    try:
        if not worker_id:
            raise LeaseLostError(f"task {task.id} claim returned empty worker_id")
        await _run_with_lease_heartbeat(task, worker_id)
    except asyncio.TimeoutError:
        logger.error(
            "spatial_3d task %s 单步超过看门狗上限，释放租约（进度已落库，下个 tick 续跑）",
            task.id,
        )
        SentryUtil.capture_message(
            f"spatial_3d task {task.id} step watchdog timeout"
        )
    except LeaseLostError as exc:
        logger.error("spatial_3d task %s 停止执行：%s", task.id, exc)
    except Exception as exc:
        logger.exception("spatial_3d task %s 单步未知异常", task.id)
        SentryUtil.capture_exception(exc)
        try:
            await asyncio.to_thread(
                Spatial3dTaskModel.update_status,
                task.id, SpatialPromptConstants.STATUS_FAILED,
                error_code="unknown_error", error_message=str(exc)[:1000],
            )
        except Exception:
            logger.exception("spatial_3d task %s 状态写入失败", task.id)
    finally:
        if worker_id:
            try:
                await asyncio.wait_for(
                    asyncio.to_thread(Spatial3dTaskModel.release_lease, task.id, worker_id),
                    timeout=SpatialPromptConstants.LEASE_RENEW_DB_TIMEOUT_SECONDS,
                )
            except Exception:
                logger.exception("spatial_3d task %s owner-checked release failed", task.id)


async def _purify_scene_narrative(
    *,
    scene_id: int,
    task,
    aspect: Optional[float],
) -> None:
    """叙事净化（storyboard_spatial_prompt_plan.md P5）：3D 写回后把叙事字段
    里的空间句改写成非空间表述（语义判断、fail-open）。

    3D 镜的生图空间层 100% 来自派生（构图指令），叙事里的空间句是污染源；
    段级一次的口径在逐镜 worker 里退化为逐镜一次（换取崩溃续跑的简单性）。
    净化只改 opening_frame_description / scene_detail（scene_desc 由发布期
    拼接、下次生图时重算）。
    """
    from services.storyboard_spatial.provider import get_spatial_provider

    provider = get_spatial_provider()
    if provider is None or not hasattr(provider, "purify_shot_narrative"):
        return
    scene = await asyncio.to_thread(StoryboardSceneModel.get_by_id, int(scene_id))
    if scene is None:
        return
    prompt = _prompt_dict(scene)
    spatial_prompt = str(prompt.get("spatial_prompt") or "").strip()
    if not spatial_prompt:
        return
    request = dict(task.request or {})
    try:
        rewritten = await provider.purify_shot_narrative(
            opening_frame_description=str(prompt.get("opening_frame_description") or ""),
            scene_detail=str(prompt.get("scene_detail") or ""),
            spatial_prompt=spatial_prompt,
            character_desc=str(prompt.get("character_desc") or ""),
            model=str(request.get("model") or ""),
            model_id=request.get("model_id"),
            vendor_id=request.get("vendor_id"),
            auth_token=task.auth_token,
            enable_thinking=bool(request.get("enable_thinking", False)),
            thinking_effort=str(request.get("thinking_effort") or "medium"),
        )
    except Exception as exc:
        logger.warning("scene %s 叙事净化失败（fail-open 保留原文）: %s", scene_id, exc)
        return
    if not rewritten:
        return
    updates = {
        key: value for key, value in rewritten.items()
        if isinstance(value, str) and value.strip()
    }
    if not updates:
        return
    try:
        await asyncio.to_thread(
            StoryboardSceneModel.patch_prompt_json_keys,
            int(scene_id), updates, last_modified_user_id=int(task.user_id or 0) or None,
        )
        logger.info("scene %s 叙事净化完成（字段：%s）", scene_id, sorted(updates))
    except Exception as exc:
        logger.warning("scene %s 叙事净化落库失败（保留原文）: %s", scene_id, exc)


def make_scheduler_job():
    """构造可注册到 scheduler.add_job 的可调用对象（同 script_split_task）。"""
    from task.scheduler import _run_async_task
    return partial(_run_async_task, process_spatial_3d_tasks)


__all__ = [
    "create_for_storyboard",
    "process_spatial_3d_tasks",
    "make_scheduler_job",
    "spatial_3d_async_enabled",
    "spatial_3d_status",
]
