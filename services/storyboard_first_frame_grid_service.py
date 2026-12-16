"""Quality-mode storyboard first-frame grid orchestration."""
from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from config.constant import (
    GridConfig,
    SPATIAL_REFERENCE_LEGEND_TYPE,
    SPATIAL_REFERENCE_SOURCE_TYPE,
    SPATIAL_REFERENCE_USAGE_NOTE,
    SpatialPromptConstants,
    StoryboardAgentCommandConstants,
    StoryboardAutoGenerateConstants,
    StoryboardTimeouts,
)
from model.character import CharacterModel
from model.location import LocationModel
from model.props import PropsModel
from model.storyboard import StoryboardModel
from model.storyboard_image_batch import StoryboardImageBatchItemModel
from model.storyboard_scene import StoryboardSceneModel
from script_writer_core.constant import ItemType
from script_writer_core.mcp_tool import submit_grid_image_task
from services.background_session_service import job_session_token
from services.storyboard_reference_prompt_service import (
    build_spatial_reference_item,
    extract_storyboard_reference_names,
    load_known_character_names,
    select_reference_variant_for_asset,
)
from services.storyboard_quality_sequence import (
    get_storyboard_quality_prompt_policy,
    get_storyboard_quality_sequence_strategy,
)
from services.storyboard_spatial import build_spatial_prompt_context

logger = logging.getLogger(__name__)
_LLM_REFINE_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="first-frame-grid-llm")


def _to_dict(value: Any) -> Dict[str, Any]:
    if not value:
        return {}
    if isinstance(value, dict):
        return dict(value)
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if hasattr(value, "__dict__"):
        return {
            key: val
            for key, val in vars(value).items()
            if not key.startswith("_")
        }
    return {}


def _as_prompt_json(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def _reference_url(asset: Dict[str, Any]) -> str:
    if not asset:
        return ""
    for key in ("selected_reference_image", "reference_image", "image_url", "avatar", "pic", "url"):
        if asset.get(key):
            return str(asset[key])
    refs = asset.get("reference_images")
    if isinstance(refs, str):
        try:
            refs = json.loads(refs)
        except Exception:
            refs = []
    if isinstance(refs, list):
        for item in refs:
            if isinstance(item, str) and item:
                return item
            if isinstance(item, dict):
                for key in ("url", "file_url", "image_url", "reference_image"):
                    if item.get(key):
                        return str(item[key])
    return ""


def _first_non_empty(*values: Any) -> str:
    for value in values:
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _safe_int(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _slot_visibility(slot: Dict[str, Any]) -> str:
    return str(slot.get("visibility") or "visible").strip().lower()


def _is_visible_spatial_item(item: Dict[str, Any]) -> bool:
    return _slot_visibility(item) in {"", "visible", "partial"}


def _locked_image_edit_task_id(job: Dict[str, Any]) -> Optional[int]:
    """从批任务创建时锁定的模型快照解析宫格 i2i 应使用的 task_id。

    优先读 extra_json.generation_snapshots['image.image_edit']（与提交模式一致），
    回退 extra_json.task_type。返回 None 表示批任务未锁定模型（旧数据），
    此时由 submit_grid_image_task 走偏好/默认解析（会打 warning 现形）。
    必须使用创建批任务时锁定的快照，禁止实时读用户偏好：
    quality 模式跨幕串行执行时间长，中途偏好变化会导致前后分镜模型/画风不一致。
    """
    extra = job.get("extra_json")
    if isinstance(extra, str):
        extra = _as_prompt_json(extra)
    if not isinstance(extra, dict):
        return None
    snapshots = extra.get("generation_snapshots")
    if isinstance(snapshots, str):
        snapshots = _as_prompt_json(snapshots)
    snapshot = snapshots.get("image.image_edit") if isinstance(snapshots, dict) else None
    task_id = snapshot.get("task_id") if isinstance(snapshot, dict) else None
    if task_id in (None, ""):
        task_id = extra.get("task_type")
    if task_id in (None, ""):
        return None
    try:
        return int(task_id)
    except (TypeError, ValueError):
        return None


class StoryboardFirstFrameGridService:
    """Submit ready quality-mode first-frame batch items as 2x2/3x3 grid tasks."""

    def __init__(
        self,
        counts_updater: Optional[Callable[[int], None]] = None,
        *,
        enable_llm_refine: bool = True,
    ) -> None:
        self._counts_updater = counts_updater
        self._enable_llm_refine = enable_llm_refine

    def process_job(
        self,
        job: Dict[str, Any],
        *,
        skip_scene_ids: Optional[set] = None,
    ) -> Dict[str, Any]:
        """提交 quality 首帧宫格；skip_scene_ids 内的 scene 交给单镜直出链路。

        skip_scene_ids：本批中 scene 带 three_scene_code（3D 空间）的集合——
        这些镜由调用方走单镜直出（+3D 截图参考图），不参与宫格拼图
        （E2 实验 2026-11-03：宫格多格拼图对构图服从度随格子序号衰减）。
        skip 只缩小本方法的提交范围；幕级串行状态机仍把它们计入幕状态
        （单镜提交后 RUNNING/COMPLETED，strategy 一视同仁等待/推进）。
        仅回滚开关 QUALITY_3D_SINGLE_DIRECT_ONLY=False 的旧分流仍传本参数；
        默认路径下本方法只服务整批无 3D 的纯宫格批。
        """
        job_id = int(job["id"])
        storyboard_id = int(job["storyboard_id"])
        storyboard = StoryboardModel.get_by_id(storyboard_id)
        storyboard_data = _to_dict(storyboard)
        scenes = StoryboardSceneModel.list_by_storyboard(storyboard_id) or []
        # items 保持全量：幕级串行状态机（decide）必须看到 3D 镜的状态，
        # 否则 3D 镜单镜直出 RUNNING 时下一幕提前推进、previous_reference 断链。
        items = StoryboardImageBatchItemModel.list_by_job(job_id)
        skip = {int(sid) for sid in (skip_scene_ids or set())}
        scenes_by_id = {int(scene.get("id") or 0): scene for scene in scenes if scene.get("id")}
        self._fail_orphan_pending_items(job_id, items, scenes_by_id)
        submitted_count = 0
        decision = get_storyboard_quality_sequence_strategy().decide(scenes, items)
        if decision.action == "wait":
            if (
                decision.waiting_items
                and decision.previous_reference
                and not decision.previous_reference.get("url")
            ):
                self._handle_missing_previous_reference(
                    job,
                    decision.waiting_items,
                    decision.previous_reference,
                )
        elif decision.action == "fail_downstream":
            for item in decision.failure_items:
                extra = item.get("extra_json") if isinstance(item.get("extra_json"), dict) else {}
                StoryboardImageBatchItemModel.update(
                    int(item["id"]),
                    status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED,
                    error_code=StoryboardAutoGenerateConstants.ERROR_PREVIOUS_GROUP_FAILED,
                    error_message="previous storyboard act generation failed",
                    extra_json={
                        **extra,
                        "waiting": "",
                        "failure_source": decision.reason,
                        "failed_group_key": decision.group_key,
                    },
                )
                item["status"] = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED
        elif decision.action == "run" and decision.group_items:
            # skip 只缩小提交范围：3D 镜交单镜链路，不进本方法的宫格 chunk
            group_items = [
                item for item in decision.group_items
                if int(item.get("scene_id") or 0) not in skip
            ]
            previous_reference = decision.previous_reference
            if previous_reference and not previous_reference.get("url"):
                if self._handle_missing_previous_reference(job, group_items, previous_reference):
                    group_items = []
            if group_items:
                ready_items = self._ready_items(group_items, scenes_by_id)
                chunks = self._chunk_ready_items(ready_items)
                # 效果模式严格串行：幕内超过 9 格时也先等待当前 chunk 回写。
                if chunks and self._submit_chunk(
                    job,
                    storyboard_data,
                    scenes_by_id,
                    chunks[0],
                    previous_reference=previous_reference,
                ):
                    submitted_count = 1
            if (
                decision.waiting_items
                and decision.next_reference
                and not decision.next_reference.get("url")
            ):
                self._handle_missing_previous_reference(
                    job,
                    decision.waiting_items,
                    decision.next_reference,
                )

        if self._counts_updater:
            self._counts_updater(job_id)
            updated_counts = True
        else:
            updated_counts = False
        return {"submitted_count": submitted_count, "updated_counts": updated_counts}

    def _fail_orphan_pending_items(
        self,
        job_id: int,
        items: Sequence[Dict[str, Any]],
        scenes_by_id: Dict[int, Dict[str, Any]],
    ) -> None:
        """Settle pending items whose scenes were removed by a later script split."""
        for item in items:
            if int(item.get("status") or 0) != StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING:
                continue
            scene_id = int(item.get("scene_id") or 0)
            if scene_id in scenes_by_id:
                continue
            extra = item.get("extra_json") if isinstance(item.get("extra_json"), dict) else {}
            StoryboardImageBatchItemModel.update(
                int(item["id"]),
                status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED,
                error_code="scene_deleted",
                error_message="scene was removed before the storyboard first-frame grid could run",
                extra_json={
                    **extra,
                    "failure_source": "scene_deleted",
                    "deleted_scene_id": scene_id,
                },
            )
            item["status"] = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED
            logger.warning(
                "[quality-grid] job=%s item=%s scene=%s no longer exists; mark failed",
                job_id,
                item.get("id"),
                scene_id,
            )

    def _grid_group_key(self, scene: Dict[str, Any], item: Dict[str, Any]) -> str:
        prompt = _as_prompt_json(scene.get("prompt_json"))
        source = prompt.get("source") if isinstance(prompt.get("source"), dict) else {}
        return _first_non_empty(
            item.get("group_key"),
            source.get("group_id"),
            source.get("group_name"),
            scene.get("act_name"),
            f"storyboard:{scene.get('storyboard_id')}",
        )

    def _scene_order_key(self, scene: Dict[str, Any]) -> Tuple[float, int]:
        try:
            order = float(scene.get("sort_order"))
        except (TypeError, ValueError):
            order = float("inf")
        return order, int(scene.get("id") or 0)

    def _build_previous_group_references(
        self,
        scenes: Sequence[Dict[str, Any]],
        items_by_scene_id: Dict[int, Dict[str, Any]],
    ) -> Dict[str, Dict[str, Any]]:
        references: Dict[str, Dict[str, Any]] = {}
        previous_scene: Optional[Dict[str, Any]] = None
        previous_group_key: Optional[str] = None

        for scene in sorted(scenes, key=self._scene_order_key):
            scene_id = int(scene.get("id") or 0)
            item = items_by_scene_id.get(scene_id, {})
            group_key = self._grid_group_key(scene, item)
            if previous_scene and previous_group_key and group_key != previous_group_key and group_key not in references:
                previous_scene_id = int(previous_scene.get("id") or 0)
                previous_item = items_by_scene_id.get(previous_scene_id, {})
                references[group_key] = self._previous_scene_reference(previous_scene, previous_item)
            previous_scene = scene
            previous_group_key = group_key
        return references

    def _previous_scene_reference(self, scene: Dict[str, Any], item: Dict[str, Any]) -> Dict[str, Any]:
        url = _first_non_empty(
            item.get("result_url"),
            scene.get("first_frame_url"),
        )
        extra = item.get("extra_json") if isinstance(item.get("extra_json"), dict) else {}
        return {
            "source_type": "previous_frame",
            "name": str(scene.get("title") or f"scene_{scene.get('id')}"),
            "url": url,
            "role_description": f"previous storyboard frame: {scene.get('title') or scene.get('id')}",
            "scene_id": int(scene.get("id") or 0),
            "item_id": item.get("id"),
            "item_status": item.get("status"),
            # 仅真正已提交/运行中的任务算 active；无 ai_tool 的 PENDING 视为卡住
            "ai_tool_id": item.get("ai_tool_id"),
            "grid_prompt_group_context": extra.get("grid_prompt_group_context"),
        }

    def _handle_missing_previous_reference(
        self,
        job: Dict[str, Any],
        group_items: Sequence[Dict[str, Any]],
        previous_reference: Dict[str, Any],
    ) -> bool:
        """缺上一幕首帧时始终阻止提交；终态异常达到上限后明确失败。"""
        del job
        previous_status = previous_reference.get("item_status")
        max_wait_ticks = int(StoryboardAutoGenerateConstants.QUALITY_PREVIOUS_REFERENCE_WAIT_MAX_TICKS)
        for item in group_items:
            extra = item.get("extra_json") if isinstance(item.get("extra_json"), dict) else {}
            wait_count = int(extra.get("previous_group_reference_wait_count") or 0) + 1
            wait_extra = {
                **extra,
                "waiting": "previous_group_first_frame",
                "previous_scene_id": previous_reference.get("scene_id"),
                "previous_item_id": previous_reference.get("item_id"),
                "previous_group_reference_wait_count": wait_count,
                "previous_group_reference_wait_max_ticks": max_wait_ticks,
            }
            if previous_status in (
                StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED,
                StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_SKIPPED,
            ):
                failure_extra = {**wait_extra, "waiting": "", "failure_source": "previous_group_failed"}
                StoryboardImageBatchItemModel.update(
                    int(item["id"]),
                    status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED,
                    error_code=StoryboardAutoGenerateConstants.ERROR_PREVIOUS_GROUP_FAILED,
                    error_message="previous group last frame generation failed",
                    extra_json=failure_extra,
                )
                item["status"] = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED
                item["error_code"] = StoryboardAutoGenerateConstants.ERROR_PREVIOUS_GROUP_FAILED
                item["extra_json"] = failure_extra
            elif (
                previous_status == StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_COMPLETED
                and wait_count > max_wait_ticks
            ):
                failure_extra = {
                    **wait_extra,
                    "waiting": "",
                    "failure_source": "previous_group_reference_timeout",
                }
                StoryboardImageBatchItemModel.update(
                    int(item["id"]),
                    status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED,
                    error_code=StoryboardAutoGenerateConstants.ERROR_PREVIOUS_GROUP_REFERENCE_TIMEOUT,
                    error_message="previous group completed without a usable split first-frame URL",
                    extra_json=failure_extra,
                )
                item["status"] = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED
                item["error_code"] = StoryboardAutoGenerateConstants.ERROR_PREVIOUS_GROUP_REFERENCE_TIMEOUT
                item["extra_json"] = failure_extra
            else:
                StoryboardImageBatchItemModel.update(
                    int(item["id"]),
                    extra_json=wait_extra,
                )
                item["extra_json"] = wait_extra
        return True

    def _ready_items(
        self,
        items: Sequence[Dict[str, Any]],
        scenes_by_id: Dict[int, Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Filter pending items ready for grid submit.

        When location lacks reference_image:
        - running location grid -> keep waiting
        - no running task -> count location_grid_wait_count; after QUALITY_WAIT_MAX_TICKS fail
          explicitly. Effect mode never degrades to reference-free generation.
        """
        from model.grid_image_tasks import GridImageTasksModel

        ready: List[Dict[str, Any]] = []
        max_wait_ticks = int(StoryboardAutoGenerateConstants.QUALITY_WAIT_MAX_TICKS)
        for item in sorted(items, key=lambda it: (it.get("order_index") or 0, it.get("id") or 0)):
            scene = scenes_by_id[int(item["scene_id"])]
            location = self._resolve_location(_as_prompt_json(scene.get("prompt_json")))
            if not _reference_url(location):
                extra = item.get("extra_json") if isinstance(item.get("extra_json"), dict) else {}
                loc_db_id = location.get("id") or location.get("db_id") or location.get("location_db_id")
                try:
                    loc_db_id_int = int(loc_db_id) if loc_db_id is not None else None
                except (TypeError, ValueError):
                    loc_db_id_int = None

                has_running = bool(loc_db_id_int) and GridImageTasksModel.has_running_grid_for_entity(
                    loc_db_id_int, item_type=5
                )
                # 已在 waiting 但无计数（旧代码卡住的 item）：视为已达上限，
                # 下一 tick 明确失败，禁止效果模式无参考图降级。
                prev_count = int(extra.get("location_grid_wait_count") or 0)
                if prev_count == 0 and extra.get("waiting") == "location_grid_reference":
                    prev_count = max_wait_ticks
                wait_count = prev_count + 1
                wait_extra = {
                    **extra,
                    "waiting": "location_grid_reference",
                    "location_db_id": loc_db_id,
                    "location_grid_wait_count": wait_count,
                    "location_grid_wait_max_ticks": max_wait_ticks,
                    "location_grid_running": bool(has_running),
                }

                if has_running:
                    StoryboardImageBatchItemModel.update(int(item["id"]), extra_json=wait_extra)
                    item["extra_json"] = wait_extra
                    continue

                if wait_count > max_wait_ticks:
                    failure_extra = {
                        **wait_extra,
                        "waiting": "",
                        "failure_source": "location_reference_generation_failed",
                    }
                    StoryboardImageBatchItemModel.update(
                        int(item["id"]),
                        status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED,
                        error_code=StoryboardAutoGenerateConstants.ERROR_LOCATION_REFERENCE_GENERATION_FAILED,
                        error_message="quality mode location reference image was not generated",
                        extra_json=failure_extra,
                    )
                    item["status"] = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED
                    item["error_code"] = StoryboardAutoGenerateConstants.ERROR_LOCATION_REFERENCE_GENERATION_FAILED
                    item["extra_json"] = failure_extra
                    continue

                StoryboardImageBatchItemModel.update(int(item["id"]), extra_json=wait_extra)
                item["extra_json"] = wait_extra
                continue
            ready.append(item)
        return ready

    def _chunk_ready_items(self, ready_items: Sequence[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
        if not ready_items:
            return []
        if len(ready_items) <= GridConfig.SIZE_2X2:
            return [list(ready_items)]
        chunks: List[List[Dict[str, Any]]] = []
        for start in range(0, len(ready_items), GridConfig.SIZE_3X3):
            chunks.append(list(ready_items[start:start + GridConfig.SIZE_3X3]))
        return chunks

    def _submit_chunk(
        self,
        job: Dict[str, Any],
        storyboard: Dict[str, Any],
        scenes_by_id: Dict[int, Dict[str, Any]],
        chunk: Sequence[Dict[str, Any]],
        *,
        previous_reference: Optional[Dict[str, Any]] = None,
    ) -> bool:
        grid_size = GridConfig.SIZE_2X2 if len(chunk) <= GridConfig.SIZE_2X2 else GridConfig.SIZE_3X3
        real_scenes = [scenes_by_id[int(item["scene_id"])] for item in chunk]
        manifest, per_scene_indices = self._build_reference_manifest(
            real_scenes,
            world_id=_safe_int(storyboard.get("world_id")),
            previous_reference=previous_reference,
        )
        item_names = [str(scene.get("title") or f"scene_{scene.get('id')}") for scene in real_scenes]
        prompts = [
            self._build_cell_prompt(scene, per_scene_indices.get(int(scene["id"]), []), manifest)
            for scene in real_scenes
        ]
        prompt_policy = get_storyboard_quality_prompt_policy()
        global_visual_guidance = prompt_policy.global_visual_guidance(storyboard)
        prompts = prompt_policy.before_rewrite(prompts, storyboard)
        prompts = self._refine_prompts_with_llm(
            storyboard=storyboard,
            scenes=real_scenes,
            prompts=prompts,
            manifest=manifest,
            per_scene_indices=per_scene_indices,
            auth_token=job_session_token(job),
            previous_grid_prompt_context=(previous_reference or {}).get("grid_prompt_group_context"),
            rewriter_instruction=prompt_policy.rewriter_instruction(),
            spatial_reviewer_instruction=prompt_policy.spatial_reviewer_instruction(),
            global_visual_guidance=global_visual_guidance,
        )
        prompts = prompt_policy.after_rewrite(prompts, storyboard)
        group_key = self._grid_group_key(scenes_by_id[int(chunk[0]["scene_id"])], chunk[0])
        prompt_group_context = self._build_prompt_group_context(
            result_grid_task_id=None,
            group_key=group_key,
            scenes=real_scenes,
            prompts=prompts,
            per_scene_indices=per_scene_indices,
            global_visual_guidance=global_visual_guidance,
        )
        target_entity_ids: List[Optional[int]] = [int(scene["id"]) for scene in real_scenes]
        grid_cells: List[Dict[str, Any]] = [
            {
                "grid_index": index,
                "scene_id": int(item["scene_id"]),
                "batch_item_id": int(item["id"]),
                "placeholder": False,
            }
            for index, item in enumerate(chunk)
        ]
        while len(item_names) < grid_size:
            item_names.append("placeholder")
            prompts.append("")
            target_entity_ids.append(None)
            grid_cells.append(
                {
                    "grid_index": len(grid_cells),
                    "scene_id": None,
                    "batch_item_id": None,
                    "placeholder": True,
                }
            )

        ratio = _first_non_empty(job.get("ratio"), storyboard.get("workflow_ratio"), "16:9")
        locked_task_id = _locked_image_edit_task_id(job)
        result = submit_grid_image_task(
            user_id=str(job.get("user_id") or ""),
            world_id=str(storyboard.get("world_id") or ""),
            auth_token=job_session_token(job),
            item_names=item_names,
            prompts=prompts,
            item_type=ItemType.STORYBOARD_FIRST_FRAME_GRID,
            grid_size=grid_size,
            mode="image_edit",
            reference_images=[
                {"url": ref["url"], "role_description": ref["role_description"]}
                for ref in manifest
            ],
            target_entity_ids=target_entity_ids,
            aspect_ratio=ratio,
            image_size=GridConfig.GRID_SIZE_IMAGE_SIZE_MAP.get(grid_size),
            grid_cells=grid_cells,
            global_visual_guidance=global_visual_guidance,
            task_type=locked_task_id,
        )
        if not result.get("success"):
            for item in chunk:
                StoryboardImageBatchItemModel.update(
                    int(item["id"]),
                    status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED,
                    error_code=StoryboardAutoGenerateConstants.ERROR_GRID_FIRST_FRAME_FAILED,
                    error_message=str(result.get("error") or "grid first-frame submission failed")[:512],
                )
            return False

        self._audit_grid_model_consistency(
            job_id=int(job["id"]),
            locked_task_id=locked_task_id,
            chunk=chunk,
            result=result,
        )

        grid_task_id = result.get("grid_task_id")
        prompt_group_context["grid_task_id"] = grid_task_id
        project_ids = result.get("project_ids") or []
        for index, item in enumerate(chunk):
            scene_id = int(item["scene_id"])
            extra = item.get("extra_json") if isinstance(item.get("extra_json"), dict) else {}
            next_extra = {
                key: value
                for key, value in extra.items()
                if key not in {
                    "waiting",
                    "previous_scene_id",
                    "previous_item_id",
                    "previous_group_reference_wait_count",
                    "previous_group_reference_wait_max_ticks",
                }
            }
            StoryboardImageBatchItemModel.update(
                int(item["id"]),
                status=StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_RUNNING,
                ai_tool_id=project_ids[0] if project_ids else None,
                project_ids=project_ids,
                extra_json={
                    **next_extra,
                    "grid_task_id": grid_task_id,
                    "project_id": project_ids[0] if project_ids else None,
                    "grid_index": index,
                    "grid_size": grid_size,
                    "grid_group_key": self._grid_group_key(scenes_by_id[scene_id], item),
                    "reference_indices": per_scene_indices.get(scene_id, []),
                    "grid_task_key": result.get("task_key"),
                    "previous_group_scene_id": (previous_reference or {}).get("scene_id"),
                    "previous_group_reference_url": (previous_reference or {}).get("url"),
                    "grid_prompt_cell_context": prompt_group_context["cells"][index],
                    "grid_prompt_group_context": prompt_group_context,
                },
            )
        return True

    def _audit_grid_model_consistency(
        self,
        *,
        job_id: int,
        locked_task_id: Optional[int],
        chunk: Sequence[Dict[str, Any]],
        result: Dict[str, Any],
    ) -> None:
        """运行时对账：宫格实际提交的模型必须等于批任务创建时锁定的模型。

        不一致说明某条链路绕过了模型快照（曾经导致用户选 GPT Image 2
        实际用 nano-banana-Pro 的线上事故），只记录 error 不改写结果，
        供日志/Sentry 立即暴露而非等用户投诉。
        """
        actual = result.get("model_task_id")
        if locked_task_id is None or actual in (None, ""):
            return
        try:
            actual_int = int(actual)
        except (TypeError, ValueError):
            return
        if actual_int != int(locked_task_id):
            logger.error(
                "[quality-grid] 宫格提交模型与批任务快照不一致: job=%s expected_task_id=%s "
                "actual_task_id=%s scene_ids=%s project_ids=%s",
                job_id,
                locked_task_id,
                actual_int,
                [int(item["scene_id"]) for item in chunk],
                result.get("project_ids"),
            )

    def _resolve_location(self, prompt_json: Dict[str, Any]) -> Dict[str, Any]:
        location_data = prompt_json.get("location") if isinstance(prompt_json.get("location"), dict) else {}
        location_id = (
            location_data.get("db_id")
            or location_data.get("id")
            or location_data.get("location_db_id")
        )
        source = prompt_json.get("source") if isinstance(prompt_json.get("source"), dict) else {}
        location_id = location_id or source.get("location_db_id")
        if location_id:
            location = LocationModel.get_by_id(int(location_id))
            if location:
                data = _to_dict(location)
                data.setdefault("id", int(location_id))
                return data
        return dict(location_data)

    def _build_reference_manifest(
        self,
        scenes: Sequence[Dict[str, Any]],
        *,
        world_id: Optional[int] = None,
        previous_reference: Optional[Dict[str, Any]] = None,
    ) -> Tuple[List[Dict[str, Any]], Dict[int, List[int]]]:
        manifest: List[Dict[str, Any]] = []
        index_by_key: Dict[Tuple[str, str, str], int] = {}
        per_scene_indices: Dict[int, List[int]] = {}

        for scene in scenes:
            scene_id = int(scene["id"])
            prompt = _as_prompt_json(scene.get("prompt_json"))
            refs = self._scene_reference_items(prompt, world_id=world_id)
            indices = []
            for ref in refs:
                key = (ref["source_type"], ref["name"], ref["url"])
                if key not in index_by_key:
                    index_by_key[key] = len(manifest) + 1
                    manifest.append({**ref, "index": index_by_key[key]})
                indices.append(index_by_key[key])
            per_scene_indices[scene_id] = indices
        if previous_reference and previous_reference.get("url"):
            ref = {
                "source_type": "previous_frame",
                "name": str(previous_reference.get("name") or "previous frame"),
                "url": str(previous_reference["url"]),
                "role_description": str(previous_reference.get("role_description") or "previous storyboard frame"),
            }
            key = (ref["source_type"], ref["name"], ref["url"])
            if key not in index_by_key:
                index_by_key[key] = len(manifest) + 1
                manifest.append({**ref, "index": index_by_key[key]})
            previous_index = index_by_key[key]
            for scene_id in per_scene_indices:
                if previous_index not in per_scene_indices[scene_id]:
                    per_scene_indices[scene_id].append(previous_index)
        return manifest, per_scene_indices

    def _scene_reference_items(
        self,
        prompt_json: Dict[str, Any],
        *,
        world_id: Optional[int] = None,
    ) -> List[Dict[str, str]]:
        refs: List[Dict[str, str]] = []
        spatial = prompt_json.get("spatial_layout") if isinstance(prompt_json.get("spatial_layout"), dict) else {}
        _, hidden_entities = self._spatial_entities(spatial)
        hidden_character_names = {
            str(entity.get("name") or "").strip()
            for entity in hidden_entities
            if str(entity.get("occupant_type") or "character").strip().lower() == "character"
        }

        for character_id, fallback_name in self._character_refs_from_spatial(spatial):
            character = _to_dict(CharacterModel.get_by_id(int(character_id))) if character_id else {}
            selected = select_reference_variant_for_asset(prompt_json, character, "character") if character else {"url": ""}
            url = selected.get("url") or _reference_url(character)
            if url:
                variant_label = selected.get("label") if selected.get("label") != "默认" else ""
                refs.append({
                    "source_type": "character",
                    "name": character.get("name") or fallback_name,
                    "url": url,
                    "role_description": f"角色：{character.get('name') or fallback_name}{('，' + variant_label) if variant_label else ''}",
                })

        referenced_names = extract_storyboard_reference_names(
            prompt_json,
            known_character_names=load_known_character_names(
                world_id, getattr(CharacterModel, "list_names_by_world", None)
            ),
        )
        referenced_character_names = {
            str(ref.get("name") or "").strip()
            for ref in refs
            if ref.get("source_type") == "character"
        }
        for name in referenced_names["characters"]:
            if name in referenced_character_names or name in hidden_character_names or world_id is None:
                continue
            character = _to_dict(CharacterModel.get_by_name(int(world_id), name))
            selected = select_reference_variant_for_asset(prompt_json, character, "character") if character else {"url": ""}
            url = selected.get("url") or _reference_url(character)
            if url:
                variant_label = selected.get("label") if selected.get("label") != "默认" else ""
                refs.append({
                    "source_type": "character",
                    "name": character.get("name") or name,
                    "url": url,
                    "role_description": f"角色：{character.get('name') or name}{('，' + variant_label) if variant_label else ''}",
                })
                referenced_character_names.add(name)

        for prop in prompt_json.get("props") or []:
            if not isinstance(prop, dict):
                continue
            prop_id = prop.get("db_id") or prop.get("props_db_id") or prop.get("id")
            prop_db_id = _safe_int(prop_id)
            prop_data = _to_dict(PropsModel.get_by_id(prop_db_id)) if prop_db_id is not None else prop
            url = _reference_url(prop_data)
            name = prop_data.get("name") or prop.get("name") or ""
            if url:
                refs.append({
                    "source_type": "prop",
                    "name": name,
                    "url": url,
                    "role_description": f"道具：{name}",
                })

        referenced_prop_names = {
            str(ref.get("name") or "").strip()
            for ref in refs
            if ref.get("source_type") == "prop"
        }
        for name in referenced_names["props"]:
            if name in referenced_prop_names or world_id is None:
                continue
            prop_data = _to_dict(PropsModel.get_by_name(int(world_id), name))
            url = _reference_url(prop_data)
            if url:
                refs.append({
                    "source_type": "prop",
                    "name": prop_data.get("name") or name,
                    "url": url,
                    "role_description": f"道具：{prop_data.get('name') or name}",
                })
                referenced_prop_names.add(name)

        location = self._resolve_location(prompt_json)
        selected_location = select_reference_variant_for_asset(prompt_json, location, "location") if location else {"url": ""}
        location_url = selected_location.get("url") or _reference_url(location)
        if location_url:
            variant_label = selected_location.get("label") if selected_location.get("label") != "默认" else ""
            refs.append({
                "source_type": "location",
                "name": location.get("name") or "",
                "url": location_url,
                "role_description": f"场景：{location.get('name') or ''}{('，' + variant_label) if variant_label else ''}",
            })

        # 3D 空间参考图（three_scene_code 按机位渲染的快照）：每镜快照 URL 不同，
        # 按 url 去重后每镜各占 manifest 一项；过期（机位已改未重渲）自动跳过。
        spatial_item = build_spatial_reference_item(prompt_json)
        if spatial_item and spatial_item.get("url"):
            refs.append({
                "source_type": SPATIAL_REFERENCE_SOURCE_TYPE,
                "name": "",
                "url": str(spatial_item["url"]),
                "role_description": f"{SPATIAL_REFERENCE_LEGEND_TYPE}：本镜头机位、站位与构图示意",
            })

        deduped: List[Dict[str, str]] = []
        seen = set()
        for ref in refs:
            key = (ref.get("source_type"), ref.get("name"), ref.get("url"))
            if ref.get("url") and key not in seen:
                seen.add(key)
                deduped.append(ref)
        return deduped

    def _character_refs_from_spatial(self, spatial_layout: Dict[str, Any]) -> Iterable[Tuple[Optional[int], str]]:
        for container in spatial_layout.get("containers") or []:
            if not isinstance(container, dict):
                continue
            for slot in container.get("slots") or []:
                if not isinstance(slot, dict):
                    continue
                if self._is_character_spatial_item(slot) and _is_visible_spatial_item(slot):
                    yield slot.get("character_db_id") or slot.get("db_id"), str(slot.get("name") or "")
        for position in spatial_layout.get("loose_positions") or []:
            if not isinstance(position, dict):
                continue
            if self._is_character_spatial_item(position) and _is_visible_spatial_item(position):
                yield position.get("character_db_id") or position.get("db_id"), str(position.get("name") or "")

    @staticmethod
    def _is_character_spatial_item(item: Dict[str, Any]) -> bool:
        occupant_type = str(item.get("occupant_type") or "").strip().lower()
        if occupant_type:
            return occupant_type == "character"
        return bool(
            item.get("character_id")
            or item.get("occupant_character_id")
            or item.get("character_db_id")
        )

    def _spatial_entities(
        self,
        spatial_layout: Dict[str, Any],
        spatial_world: Optional[Dict[str, Any]] = None,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        context = build_spatial_prompt_context(spatial_layout, spatial_world)
        return context["visible_entities"], context["hidden_entities"]

    def _build_cell_prompt(
        self,
        scene: Dict[str, Any],
        reference_indices: Sequence[int],
        manifest: Sequence[Dict[str, Any]],
    ) -> str:
        prompt = _as_prompt_json(scene.get("prompt_json"))
        spatial = prompt.get("spatial_layout") if isinstance(prompt.get("spatial_layout"), dict) else {}
        spatial_world = prompt.get("spatial_world") if isinstance(prompt.get("spatial_world"), dict) else None
        visible_entities, hidden_entities = self._spatial_entities(spatial, spatial_world)
        base_text = self._clean_hidden_entities_from_prompt(
            str(prompt.get("scene_desc") or scene.get("title") or "").strip(),
            hidden_entities,
        )
        camera_anchor_text = self._camera_anchor_prompt(
            spatial,
            str(prompt.get("spatial_prompt") or "").strip(),
        )
        visible_text = self._visible_spatial_prompt(visible_entities, hidden_entities)
        reference_text = "、".join(
            f"图{idx}" for idx in reference_indices
        )
        reference_details = "；".join(
            f"图{ref['index']}是{ref['role_description']}"
            for ref in manifest
            if ref.get("index") in set(reference_indices)
        )
        spatial_note = ""
        if any(
            ref.get("source_type") == SPATIAL_REFERENCE_SOURCE_TYPE
            for ref in manifest
            if ref.get("index") in set(reference_indices)
        ):
            spatial_note = SPATIAL_REFERENCE_USAGE_NOTE
        parts = [
            base_text,
            camera_anchor_text,
            visible_text,
            f"本格只使用这些参考图编号：{reference_text}。" if reference_text else "",
            reference_details,
            spatial_note,
        ]
        return "\n".join(part for part in parts if part)

    def _camera_anchor_prompt(
        self,
        spatial_layout: Dict[str, Any],
        spatial_prompt: str = "",
    ) -> str:
        """机位锚文本（宫格改写必须保持的机位/空间语义来源）。

        空间提示词模式（storyboard_spatial_prompt_plan.md P3）：camera_anchor
        自由文本不再由 LLM 生产，机位/背景语义改读 spatial_prompt 原文；
        存量布局（无 spatial_prompt）回退旧字段。
        """
        if SpatialPromptConstants.SPATIAL_PROMPT_ENABLED and spatial_prompt.strip():
            return "机位与空间必须保持与分镜一致：" + spatial_prompt.strip() + "。"

        anchor = spatial_layout.get("camera_anchor") if isinstance(spatial_layout.get("camera_anchor"), dict) else {}
        if not anchor:
            return ""

        parts = []
        for key in ("description", "camera_position", "shooting_direction", "screen_composition"):
            value = str(anchor.get(key) or "").strip()
            if value and value not in parts:
                parts.append(value)

        relative = anchor.get("relative_to_character")
        if isinstance(relative, dict):
            rel_parts = [
                str(relative.get("name") or "").strip(),
                str(relative.get("position") or "").strip(),
                str(relative.get("distance") or "").strip(),
            ]
            rel_text = "，".join(part for part in rel_parts if part)
            if rel_text:
                parts.append(f"相机相对角色位置：{rel_text}")

        if not parts:
            return ""
        return "机位必须保持与分镜一致：" + "；".join(parts) + "。"

    def _visible_spatial_prompt(
        self,
        visible_entities: Sequence[Dict[str, Any]],
        hidden_entities: Sequence[Dict[str, Any]],
    ) -> str:
        lines: List[str] = []
        for entity in visible_entities:
            parts = []
            if entity.get("screen_position"):
                parts.append(str(entity["screen_position"]))
            if entity.get("slot"):
                parts.append(str(entity["slot"]))
            parts.append(str(entity.get("name") or ""))
            if entity.get("pose"):
                parts.append(str(entity["pose"]))
            line = "，".join(part for part in parts if part)
            if line:
                lines.append(line + "。")

        hidden_slots = []
        for entity in hidden_entities:
            slot = _first_non_empty(entity.get("slot"), entity.get("screen_position"))
            if slot and slot not in hidden_slots:
                hidden_slots.append(slot)
        for slot in hidden_slots:
            lines.append(f"构图中{slot}不入画。")

        return "\n".join(lines)

    def _clean_hidden_entities_from_prompt(
        self,
        prompt_text: str,
        hidden_entities: Sequence[Dict[str, Any]],
    ) -> str:
        text = str(prompt_text or "")
        for entity in hidden_entities:
            name = str(entity.get("name") or "").strip()
            if name:
                text = text.replace(name, "")
        return text.replace("，，", "，").replace("，。", "。").strip()

    def _build_prompt_cell_context(
        self,
        scene: Dict[str, Any],
        grid_index: int,
        final_prompt_text: str,
        reference_indices: Sequence[int],
    ) -> Dict[str, Any]:
        prompt = _as_prompt_json(scene.get("prompt_json"))
        spatial = prompt.get("spatial_layout") if isinstance(prompt.get("spatial_layout"), dict) else {}
        spatial_world = prompt.get("spatial_world") if isinstance(prompt.get("spatial_world"), dict) else None
        visible_entities, hidden_entities = self._spatial_entities(spatial, spatial_world)
        return {
            "scene_id": int(scene.get("id") or 0),
            "grid_index": int(grid_index),
            "final_prompt_text": str(final_prompt_text or ""),
            "visible_entities": [entity.get("name") for entity in visible_entities if entity.get("name")],
            "hidden_continuity_entities": [entity.get("name") for entity in hidden_entities if entity.get("name")],
            "spatial_summary": self._spatial_summary(visible_entities, hidden_entities),
            "reference_indices": list(reference_indices),
        }

    def _build_prompt_group_context(
        self,
        *,
        result_grid_task_id: Any,
        group_key: str,
        scenes: Sequence[Dict[str, Any]],
        prompts: Sequence[str],
        per_scene_indices: Dict[int, List[int]],
        global_visual_guidance: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        cells = [
            self._build_prompt_cell_context(
                scene,
                index,
                prompts[index] if index < len(prompts) else "",
                per_scene_indices.get(int(scene["id"]), []),
            )
            for index, scene in enumerate(scenes)
        ]
        return {
            "grid_task_id": result_grid_task_id,
            "group_key": group_key,
            "global_visual_guidance": dict(global_visual_guidance or {}),
            "cells": cells,
        }

    def _spatial_summary(
        self,
        visible_entities: Sequence[Dict[str, Any]],
        hidden_entities: Sequence[Dict[str, Any]],
    ) -> str:
        parts: List[str] = []
        for entity in visible_entities:
            name = entity.get("name")
            slot = _first_non_empty(entity.get("slot"), entity.get("screen_position"))
            if name and slot:
                parts.append(f"{name}在{slot}")
            elif name:
                parts.append(str(name))
        for entity in hidden_entities:
            slot = _first_non_empty(entity.get("slot"), entity.get("screen_position"))
            if slot:
                parts.append(f"{slot}不入画")
        return "；".join(parts)

    def _refine_prompts_with_llm(
        self,
        *,
        storyboard: Dict[str, Any],
        scenes: Sequence[Dict[str, Any]],
        prompts: List[str],
        manifest: Sequence[Dict[str, Any]],
        per_scene_indices: Dict[int, List[int]],
        auth_token: str,
        previous_grid_prompt_context: Optional[Dict[str, Any]] = None,
        rewriter_instruction: str = "",
        spatial_reviewer_instruction: str = "",
        global_visual_guidance: Optional[Dict[str, str]] = None,
    ) -> List[str]:
        if not self._enable_llm_refine:
            return prompts
        try:
            future = _LLM_REFINE_EXECUTOR.submit(
                self._call_llm_refiner,
                storyboard,
                scenes,
                prompts,
                manifest,
                per_scene_indices,
                auth_token,
                previous_grid_prompt_context,
                rewriter_instruction,
                spatial_reviewer_instruction,
                global_visual_guidance,
            )
            return future.result(timeout=StoryboardTimeouts.FIRST_FRAME_GRID_LLM_PROMPT_TIMEOUT_SECONDS)
        except TimeoutError:
            logger.warning("首帧宫格 LLM prompt 改写超时，使用确定性 prompt")
            return prompts
        except Exception as exc:
            logger.warning("首帧宫格 LLM prompt 改写失败，使用确定性 prompt: %s", exc)
            return prompts

    def _call_llm_refiner(
        self,
        storyboard: Dict[str, Any],
        scenes: Sequence[Dict[str, Any]],
        prompts: List[str],
        manifest: Sequence[Dict[str, Any]],
        per_scene_indices: Dict[int, List[int]],
        auth_token: str,
        previous_grid_prompt_context: Optional[Dict[str, Any]] = None,
        rewriter_instruction: str = "",
        spatial_reviewer_instruction: str = "",
        global_visual_guidance: Optional[Dict[str, str]] = None,
    ) -> List[str]:
        from llm.llm_client_factory import get_llm_client

        model, model_id, vendor_id = self._llm_model_context(storyboard)
        cells = []
        for index, scene in enumerate(scenes):
            scene_id = int(scene["id"])
            prompt = _as_prompt_json(scene.get("prompt_json"))
            spatial_layout = prompt.get("spatial_layout") if isinstance(prompt.get("spatial_layout"), dict) else {}
            spatial_world = prompt.get("spatial_world") if isinstance(prompt.get("spatial_world"), dict) else None
            visible_entities, hidden_entities = self._spatial_entities(spatial_layout, spatial_world)
            cells.append({
                "scene_id": scene_id,
                "grid_index": index,
                "prompt_text": prompts[index],
                "reference_indices": per_scene_indices.get(scene_id, []),
                "spatial_world": spatial_world or {},
                "spatial_layout": spatial_layout,
                "visible_entities": visible_entities,
                "hidden_continuity_entities": hidden_entities,
                "original_screen_description": str(prompt.get("scene_desc") or "").strip(),
            })
        system_prompt = (
            "你是分镜首帧宫格提示词编辑器。只输出 JSON，不要 Markdown。"
            "输入中的 reference_indices 是服务层权威编号，不得改动；"
            "spatial_layout、visible_entities、hidden_continuity_entities 只用于理解空间连续性；"
            "最终 prompt_text 只描述画面中应当可见的内容，不能输出 visibility、framing_role、spatial_layout、容器/区域、空间布局硬约束等字段化文本；"
            "hidden_continuity_entities 代表仍在空间里但本格不可见或被遮挡的对象，不要把它们写成可见主体；必要时只用自然语言写构图不入画。"
            "slot_integrity_rule: preserve every physical seat/slot from spatial_layout exactly. Do not change front passenger/side-by-side/front-row seats into rear seats. Rear-seat wording is allowed only if spatial_layout already says rear seat or changed_positions declares a real seat move."
            + (
                "camera_anchor_integrity_rule: preserve the camera position/direction and background semantics declared in spatial_prompt; do not invent a different viewpoint while refining prompt_text."
                if SpatialPromptConstants.SPATIAL_PROMPT_ENABLED
                else "camera_anchor_integrity_rule: preserve camera_anchor camera_position, shooting_direction, and screen_composition; do not invent a different viewpoint while refining prompt_text."
            )
            + "previous_grid_prompt_context 仅作前一幕风格、环境、角色状态参考；当前 spatial_layout 始终优先，不要照抄上一幕 prompt。"
            + str(rewriter_instruction or "")
        )
        user_payload = {
            "reference_manifest": list(manifest),
            "previous_grid_prompt_context": previous_grid_prompt_context or {},
            "global_visual_guidance": dict(global_visual_guidance or {}),
            "shots": cells,
            "output_schema": {
                "shots": [
                    {
                        "scene_id": "int",
                        "grid_index": "int",
                        "prompt_text": "string",
                        "reference_indices": ["int"],
                    }
                ]
            },
        }
        client = get_llm_client(model, vendor_id=vendor_id)
        response = client.call_api(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
            ],
            temperature=0.2,
            max_tokens=4096,
            auth_token=auth_token,
            vendor_id=vendor_id,
            model_id=model_id,
            enable_thinking=False,
            agent_scope="storyboard_first_frame_grid",
        )
        content = response.choices[0].message.content if getattr(response, "choices", None) else ""
        cleaned_prompts = self._prompts_from_llm_content(content, scenes)
        review_shots = self._build_spatial_review_shots(cells, cleaned_prompts)
        if not review_shots:
            return cleaned_prompts

        review_payload = {
            "shots": review_shots,
            "output_schema": {
                "passed": "bool",
                "issues": [{
                    "scene_id": "int",
                    "code": "screen_side_conflict",
                    "message": "string",
                }],
            },
        }
        review_response = client.call_api(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "你是分镜首帧二维空间核对器，只输出 JSON，不要 Markdown。"
                        + str(spatial_reviewer_instruction or "")
                    ),
                },
                {"role": "user", "content": json.dumps(review_payload, ensure_ascii=False)},
            ],
            temperature=0.0,
            max_tokens=2048,
            auth_token=auth_token,
            vendor_id=vendor_id,
            model_id=model_id,
            enable_thinking=False,
            agent_scope="storyboard_first_frame_grid_spatial_review",
        )
        review_content = (
            review_response.choices[0].message.content
            if getattr(review_response, "choices", None)
            else ""
        )
        review = self._parse_spatial_review(review_content, review_shots)
        if review["passed"]:
            return cleaned_prompts

        repair_payload = dict(user_payload)
        repair_payload["previous_qs_output"] = {
            "shots": [
                {
                    "scene_id": int(scene["id"]),
                    "grid_index": index,
                    "prompt_text": cleaned_prompts[index],
                    "reference_indices": per_scene_indices.get(int(scene["id"]), []),
                }
                for index, scene in enumerate(scenes)
            ]
        }
        repair_payload["spatial_review_feedback"] = review
        repair_response = client.call_api(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        system_prompt
                        + "上一版 QS 输出未通过二维空间核对。只修复 spatial_review_feedback "
                        "列出的明确左右冲突，并重新输出全部 shots。固定 point_id、position_2d、"
                        "physical_position 与 screen_axis_mapping 的组合优先；"
                        + (
                            "若原始 prompt_text 与 spatial_prompt 的左右表述冲突，"
                            "应在最终 prompt_text 中纠正该错误描述。"
                            if SpatialPromptConstants.SPATIAL_PROMPT_ENABLED
                            else "若原始 screen_position 或 screen_composition 与其冲突，"
                            "应在最终 prompt_text 中纠正该错误描述。"
                        )
                        + "不得改动 reference_indices。"
                    ),
                },
                {"role": "user", "content": json.dumps(repair_payload, ensure_ascii=False)},
            ],
            temperature=0.1,
            max_tokens=4096,
            auth_token=auth_token,
            vendor_id=vendor_id,
            model_id=model_id,
            enable_thinking=False,
            agent_scope="storyboard_first_frame_grid_spatial_repair",
        )
        repair_content = (
            repair_response.choices[0].message.content
            if getattr(repair_response, "choices", None)
            else ""
        )
        return self._prompts_from_llm_content(repair_content, scenes)

    def _prompts_from_llm_content(
        self,
        content: str,
        scenes: Sequence[Dict[str, Any]],
    ) -> List[str]:
        parsed = self._parse_llm_json(content)
        returned = parsed.get("shots") if isinstance(parsed, dict) else None
        if not isinstance(returned, list):
            raise ValueError("LLM output missing shots array")
        prompt_by_key = {}
        expected_keys = {(int(scene["id"]), idx) for idx, scene in enumerate(scenes)}
        for item in returned:
            if not isinstance(item, dict):
                continue
            raw_scene_id = item.get("scene_id")
            raw_grid_index = item.get("grid_index")
            key = (
                int(raw_scene_id) if raw_scene_id is not None else 0,
                int(raw_grid_index) if raw_grid_index is not None else -1,
            )
            if key not in expected_keys:
                continue
            text = str(item.get("prompt_text") or "").strip()
            if text:
                prompt_by_key[key] = text
        if set(prompt_by_key.keys()) != expected_keys:
            raise ValueError("LLM output shots do not match input scenes")
        cleaned_prompts: List[str] = []
        for idx, scene in enumerate(scenes):
            prompt = _as_prompt_json(scene.get("prompt_json"))
            spatial = prompt.get("spatial_layout") if isinstance(prompt.get("spatial_layout"), dict) else {}
            spatial_world = prompt.get("spatial_world") if isinstance(prompt.get("spatial_world"), dict) else None
            _, hidden_entities = self._spatial_entities(spatial, spatial_world)
            cleaned_prompts.append(
                self._clean_hidden_entities_from_prompt(
                    prompt_by_key[(int(scene["id"]), idx)],
                    hidden_entities,
                )
            )
        return cleaned_prompts

    def _build_spatial_review_shots(
        self,
        cells: Sequence[Dict[str, Any]],
        candidate_prompts: Sequence[str],
    ) -> List[Dict[str, Any]]:
        review_shots: List[Dict[str, Any]] = []
        for index, cell in enumerate(cells):
            layout = cell.get("spatial_layout") or {}
            anchor = layout.get("camera_anchor") or {}
            mapping = anchor.get("screen_axis_mapping") or {}
            if not isinstance(mapping, dict):
                continue
            has_left = mapping.get("container_left") or mapping.get("vehicle_left")
            has_right = mapping.get("container_right") or mapping.get("vehicle_right")
            if not has_left or not has_right:
                continue
            mapped_sides = f"{has_left} {has_right}".lower()
            if not (
                ("left" in mapped_sides or "左" in mapped_sides)
                and ("right" in mapped_sides or "右" in mapped_sides)
            ):
                continue

            entities: List[Dict[str, Any]] = []
            positions = []
            for container in layout.get("containers") or []:
                if isinstance(container, dict):
                    positions.extend(container.get("slots") or [])
            positions.extend(layout.get("loose_positions") or [])
            for position in positions:
                if not isinstance(position, dict) or not position.get("point_id"):
                    continue
                if not position.get("character_id"):
                    continue
                if str(position.get("visibility") or "visible").lower() in {
                    "offscreen", "occluded", "hidden",
                }:
                    continue
                physical = position.get("physical_position") or {}
                physical_side = physical.get("side") if isinstance(physical, dict) else None
                raw_screen_position = str(position.get("screen_position") or "").strip()
                if not physical_side or not raw_screen_position:
                    continue
                physical_side_text = str(physical_side).lower()
                if not any(
                    marker in physical_side_text
                    for marker in ("left", "right", "左", "右")
                ):
                    continue
                entities.append({
                    "character_id": position.get("character_id"),
                    "name": position.get("name") or position.get("character_name"),
                    "fixed_point_id": position.get("point_id"),
                    "position_2d": position.get("position_2d") or {},
                    "physical_side": physical_side,
                    "raw_screen_position": raw_screen_position,
                })
            if not entities:
                continue
            review_shots.append({
                "scene_id": int(cell.get("scene_id") or 0),
                "grid_index": int(cell.get("grid_index") or 0),
                "screen_axis_mapping": dict(mapping),
                "camera_screen_composition": str(anchor.get("screen_composition") or ""),
                "original_screen_description": cell.get("original_screen_description") or "",
                "fixed_entities": entities,
                "candidate_prompt_text": (
                    candidate_prompts[index] if index < len(candidate_prompts) else ""
                ),
            })
        return review_shots

    def _parse_spatial_review(
        self,
        content: str,
        review_shots: Sequence[Dict[str, Any]],
    ) -> Dict[str, Any]:
        parsed = self._parse_llm_json(content)
        issues = parsed.get("issues")
        if not isinstance(issues, list):
            raise ValueError("spatial review output missing issues array")
        expected_scene_ids = {int(shot.get("scene_id") or 0) for shot in review_shots}
        normalized = []
        for issue in issues:
            if not isinstance(issue, dict):
                continue
            scene_id = int(issue.get("scene_id") or 0)
            message = str(issue.get("message") or "").strip()
            code = str(issue.get("code") or "").strip()
            if (
                scene_id not in expected_scene_ids
                or code != "screen_side_conflict"
                or not message
            ):
                continue
            normalized.append({
                "scene_id": scene_id,
                "code": code,
                "message": message,
            })
        declared_passed = parsed.get("passed")
        if not isinstance(declared_passed, bool):
            raise ValueError("spatial review output missing boolean passed")
        return {
            "passed": not normalized,
            "issues": normalized,
        }

    def _llm_model_context(self, storyboard: Dict[str, Any]) -> Tuple[str, Optional[int], Optional[int]]:
        config = storyboard.get("config_json") or {}
        if isinstance(config, str):
            try:
                config = json.loads(config)
            except Exception:
                config = {}
        selected = config.get("selectedScriptSplitLlmModel") if isinstance(config, dict) else None
        if isinstance(selected, dict):
            model = str(selected.get("model") or selected.get("name") or "").strip()
            model_id = selected.get("model_id") or selected.get("id")
            vendor_id = selected.get("vendor_id") or selected.get("vendorId")
        else:
            model = str(selected or "").strip()
            model_id = None
            vendor_id = None
        # model_id 宽容归一：历史存储可能存 "vendor:模型名" 复合串，裸 int()
        # 会 ValueError；无法还原返回 None（走模型名 + 默认 vendor）
        from llm.llm_client_factory import coerce_model_id_or_none
        return (
            model or StoryboardAgentCommandConstants.DEFAULT_SCRIPT_SPLIT_MODEL,
            coerce_model_id_or_none(model_id),
            coerce_model_id_or_none(vendor_id),
        )

    def _parse_llm_json(self, content: str) -> Dict[str, Any]:
        text = str(content or "").strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.startswith("json"):
                text = text[4:].strip()
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end >= start:
            text = text[start:end + 1]
        parsed = json.loads(text)
        if not isinstance(parsed, dict):
            raise ValueError("LLM output is not a JSON object")
        return parsed
