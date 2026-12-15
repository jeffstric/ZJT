"""人物生图前，先为同一场景补空镜底图。

效果模式按视线方向共用一张：夹角不超过 SCENE_PLATE_SAME_VIEW_DEGREES 的镜头
只生一次。同一地点的第一张从场景库母图去掉人和衣服，其它角度等这张写回后
只改机位。不附 3D 人偶截图，不写回场景库。

速度模式和均衡模式仍按地点每 4 镜一张 2×2。底图写回之前，这一镜保持待生成。
上游还在处理或下载时继续等，满 8 分钟仍无终态，或宫格已失败，就改逐镜单张。
单张再失败只失败这一镜。不退回场景库照片加 3D 截图。
"""
import logging
from typing import Any, Dict, List, Optional, Sequence, Set

from config.constant import (
    AI_TOOL_STATUS_COMPLETED,
    StoryboardAutoGenerateConstants,
)
from model.ai_tools import AIToolsModel
from model.grid_image_tasks import GridImageTasksModel
from model.location import LocationModel
from model.storyboard_image_batch import StoryboardImageBatchItemModel
from model.storyboard_scene import StoryboardSceneModel
from services.storyboard_first_frame_grid_service import _locked_image_edit_task_id

from .scene_plate_job import (
    _location_id,
    _prompt_dict,
    _result_url,
    reuse_scene_plate,
    store_plates_from_grid,
    store_single_scene_plate,
    submit_quality_view_plate,
    submit_scene_plate_grid,
    submit_single_scene_plate,
)
from .scene_plate_prompt import scene_plate_url
from services.storyboard_spatial.scene_plate_store import clear_scene_background_plate
from .scene_plate_views import cluster_scenes_by_view

logger = logging.getLogger(__name__)

_PLATE_GROUP_SIZE = 4


def group_plate_scenes(scenes: Sequence[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    """同一 location_id 按镜序每 4 镜一组。调用方已去掉不需要底图的镜头。"""
    buckets: Dict[int, List[Dict[str, Any]]] = {}
    order: List[int] = []
    for scene in scenes:
        location_id = scene.get("location_id")
        if location_id is None:
            continue
        key = int(location_id)
        if key not in buckets:
            order.append(key)
            buckets[key] = []
        buckets[key].append(scene)
    groups: List[List[Dict[str, Any]]] = []
    for key in order:
        bucket = buckets[key]
        for start in range(0, len(bucket), _PLATE_GROUP_SIZE):
            groups.append(bucket[start:start + _PLATE_GROUP_SIZE])
    return groups


def plate_followup(
    *,
    has_plate: bool,
    project_id: Optional[int],
    tool_status: Optional[int],
    wait_count: int,
    max_ticks: int,
) -> str:
    """底图这一跳该提交、继续等、落盘，还是失败。"""
    if has_plate:
        return "ready"
    if not project_id:
        return "submit"
    if tool_status is None or int(tool_status) < 0:
        return "fail"
    if int(tool_status) == int(AI_TOOL_STATUS_COMPLETED):
        return "store"
    if int(wait_count) >= int(max_ticks):
        return "fail"
    return "wait"


def character_image_continues_after_plate_failure(dependency: Optional[Dict[str, Any]]) -> bool:
    """前一镜只是空镜底图失败时，后面的人物图继续，并且不引用前一镜首帧。"""
    if not isinstance(dependency, dict):
        return False
    return str(dependency.get("error_code") or "") == StoryboardAutoGenerateConstants.ERROR_SCENE_PLATE_FAILED


def _scene_rows(storyboard_id: int) -> List[Dict[str, Any]]:
    rows = StoryboardSceneModel.list_by_storyboard(int(storyboard_id)) or []
    scenes = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        prompt = _prompt_dict(row)
        try:
            scene_id = int(row.get("id") or 0)
            sort_order = float(row.get("sort_order") or 0)
        except (TypeError, ValueError):
            continue
        if not scene_id:
            continue
        code = str(prompt.get("three_scene_code") or "")
        plate = prompt.get("scene_background_plate")
        plate_kind = ""
        if isinstance(plate, dict):
            plate_kind = str(plate.get("kind") or "")
        scenes.append({
            "id": scene_id,
            "sort_order": sort_order,
            "title": str(row.get("title") or ""),
            "location_id": _location_id(prompt),
            "code": code,
            "has_camera": "setCamera" in code,
            "has_plate": bool(scene_plate_url(prompt)),
            "plate_url": scene_plate_url(prompt),
            "plate_kind": plate_kind,
        })
    scenes.sort(key=lambda item: (item["sort_order"], item["id"]))
    return scenes


def _grid_marker(items: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    for item in items:
        marker = _extra(item).get("scene_plate")
        if isinstance(marker, dict) and marker.get("kind") == "grid":
            return marker
    return {}


def _pending_items(items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    pending = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING
    return [item for item in items if int(item.get("status") or 0) == pending]


def _extra(item: Dict[str, Any]) -> Dict[str, Any]:
    extra = item.get("extra_json")
    return dict(extra) if isinstance(extra, dict) else {}


def _write_extra(item: Dict[str, Any], extra: Dict[str, Any]) -> None:
    StoryboardImageBatchItemModel.update(int(item["id"]), extra_json=extra)
    item["extra_json"] = extra


def _fail_items(items: Sequence[Dict[str, Any]], message: str) -> Set[int]:
    failed = StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_FAILED
    blocked: Set[int] = set()
    for item in items:
        extra = _extra(item)
        extra["waiting"] = ""
        extra["scene_plate_error"] = str(message or "空镜底图生成失败")[:512]
        StoryboardImageBatchItemModel.update(
            int(item["id"]),
            status=failed,
            error_code=StoryboardAutoGenerateConstants.ERROR_SCENE_PLATE_FAILED,
            error_message=str(message or "空镜底图生成失败")[:512],
            extra_json=extra,
        )
        item["status"] = failed
        item["error_code"] = StoryboardAutoGenerateConstants.ERROR_SCENE_PLATE_FAILED
        item["error_message"] = str(message or "")[:512]
        item["extra_json"] = extra
        blocked.add(int(item.get("scene_id") or 0))
    blocked.discard(0)
    return blocked


def _mark_waiting(items: Sequence[Dict[str, Any]], plate: Dict[str, Any], wait_count: int) -> Set[int]:
    blocked: Set[int] = set()
    for item in items:
        extra = _extra(item)
        extra["waiting"] = "scene_plate"
        extra["scene_plate"] = plate
        extra["scene_plate_wait_count"] = int(wait_count)
        _write_extra(item, extra)
        blocked.add(int(item.get("scene_id") or 0))
    blocked.discard(0)
    return blocked


def _clear_waiting(items: Sequence[Dict[str, Any]]) -> None:
    for item in items:
        extra = _extra(item)
        if extra.get("waiting") != "scene_plate":
            continue
        extra["waiting"] = ""
        _write_extra(item, extra)


def _tool_status(project_id: Optional[int]) -> Optional[int]:
    if not project_id:
        return None
    tool = AIToolsModel.get_by_id(int(project_id))
    if tool is None or tool.status is None:
        return None
    try:
        return int(tool.status)
    except (TypeError, ValueError):
        return None


def _grid_failed(grid_task_id: Optional[int]) -> bool:
    if not grid_task_id:
        return False
    task = GridImageTasksModel.get_by_id(int(grid_task_id))
    if task is None or task.status is None:
        return False
    try:
        return int(task.status) < 0
    except (TypeError, ValueError):
        return False


def _project_id(result: Dict[str, Any]) -> Optional[int]:
    project_ids = result.get("project_ids") or []
    if not project_ids:
        return None
    try:
        return int(project_ids[0])
    except (TypeError, ValueError):
        return None


def _single_marker(items: Sequence[Dict[str, Any]]) -> tuple:
    """同一镜的多条待生成记录共用一次单张提交。"""
    for item in items:
        extra = _extra(item)
        marker = extra.get("scene_plate") if isinstance(extra.get("scene_plate"), dict) else {}
        if marker.get("kind") not in (None, "", "single"):
            continue
        project_id = marker.get("project_id")
        try:
            project_id = int(project_id) if project_id else None
        except (TypeError, ValueError):
            project_id = None
        if project_id:
            return project_id, int(extra.get("scene_plate_wait_count") or 0)
    return None, 0


def _advance_one(
    job: Dict[str, Any],
    scene_items: Sequence[Dict[str, Any]],
    *,
    has_plate: bool,
    task_type: Optional[int],
    max_ticks: int,
) -> Set[int]:
    scene_id = int(scene_items[0]["scene_id"])
    project_id, wait_count = _single_marker(scene_items)
    action = plate_followup(
        has_plate=has_plate,
        project_id=project_id,
        tool_status=_tool_status(project_id),
        wait_count=wait_count,
        max_ticks=max_ticks,
    )
    if action == "ready":
        _clear_waiting(scene_items)
        return set()
    if action == "submit":
        result = submit_single_scene_plate(
            scene_id,
            task_type=task_type,
            auth_token=str(job.get("auth_token") or ""),
        )
        project_id = _project_id(result)
        if not result.get("success") or not project_id:
            return _fail_items(scene_items, str(result.get("error") or "空镜底图提交失败"))
        return _mark_waiting(scene_items, {
            "kind": "single",
            "project_id": project_id,
            "scene_id": scene_id,
        }, 0)
    if action == "store":
        tool = AIToolsModel.get_by_id(int(project_id))
        stored = store_single_scene_plate(scene_id, _result_url(tool))
        if not stored.get("stored"):
            return _fail_items(scene_items, str(stored.get("reason") or "空镜底图没有写入"))
        _clear_waiting(scene_items)
        return set()
    if action == "fail":
        return _fail_items(scene_items, "空镜底图生成失败")
    return _mark_waiting(scene_items, {
        "kind": "single",
        "project_id": project_id,
        "scene_id": scene_id,
    }, wait_count + 1)


def _degrade_grid_to_singles(
    job: Dict[str, Any],
    group_items: Sequence[Dict[str, Any]],
    *,
    task_type: Optional[int],
    max_ticks: int,
    reason: str,
    plate_ready_ids: Set[int],
) -> Set[int]:
    """宫格已经失败。逐镜改交单张，某一镜提交失败只失败这一镜。"""
    by_scene: Dict[int, List[Dict[str, Any]]] = {}
    for item in group_items:
        by_scene.setdefault(int(item.get("scene_id") or 0), []).append(item)
    logger.info(
        "空镜宫格改为逐镜单张 scenes=%s reason=%s",
        sorted(scene_id for scene_id in by_scene if scene_id),
        reason,
    )
    blocked: Set[int] = set()
    for scene_id, scene_items in by_scene.items():
        if not scene_id or not scene_items:
            continue
        for item in scene_items:
            extra = _extra(item)
            extra["plate_grid_degraded"] = True
            extra["plate_grid_degraded_reason"] = str(reason or "空镜底图宫格失败")[:512]
            marker = extra.get("scene_plate")
            if isinstance(marker, dict) and marker.get("kind") == "grid":
                extra.pop("scene_plate", None)
                extra["scene_plate_wait_count"] = 0
            _write_extra(item, extra)
        try:
            blocked |= _advance_one(
                job,
                scene_items,
                has_plate=scene_id in plate_ready_ids,
                task_type=task_type,
                max_ticks=max_ticks,
            )
        except Exception as exc:
            logger.exception("空镜单张提交失败 scene=%s", scene_id)
            blocked |= _fail_items(scene_items, f"空镜底图提交失败: {exc}")
    return blocked


def _advance_grid(
    job: Dict[str, Any],
    group_items: Sequence[Dict[str, Any]],
    scene_ids: Sequence[int],
    *,
    plates_ready: bool,
    plate_ready_ids: Set[int],
    task_type: Optional[int],
    max_ticks: int,
) -> Set[int]:
    marker_item = next((
        item for item in group_items
        if isinstance(_extra(item).get("scene_plate"), dict)
        and _extra(item)["scene_plate"].get("kind") == "grid"
    ), None)
    marker = _extra(marker_item).get("scene_plate") if marker_item is not None else {}
    if not isinstance(marker, dict):
        marker = {}
    project_id = marker.get("project_id")
    grid_task_id = marker.get("grid_task_id")
    try:
        project_id = int(project_id) if project_id else None
    except (TypeError, ValueError):
        project_id = None
    try:
        grid_task_id = int(grid_task_id) if grid_task_id else None
    except (TypeError, ValueError):
        grid_task_id = None
    wait_count = int(_extra(marker_item).get("scene_plate_wait_count") or 0) if marker_item else 0
    if _grid_failed(grid_task_id):
        return _degrade_grid_to_singles(
            job,
            group_items,
            task_type=task_type,
            max_ticks=max_ticks,
            reason="空镜底图宫格失败",
            plate_ready_ids=plate_ready_ids,
        )
    action = plate_followup(
        has_plate=plates_ready,
        project_id=project_id,
        tool_status=_tool_status(project_id),
        wait_count=wait_count,
        max_ticks=max_ticks,
    )
    plate = {
        "kind": "grid",
        "project_id": project_id,
        "grid_task_id": grid_task_id,
        "scene_ids": [int(scene_id) for scene_id in scene_ids],
    }
    if action == "ready":
        _clear_waiting(group_items)
        return set()
    if action == "submit":
        try:
            result = submit_scene_plate_grid(
                scene_ids,
                task_type=task_type,
                auth_token=str(job.get("auth_token") or ""),
            )
        except Exception as exc:
            logger.exception("空镜底图宫格提交失败 scenes=%s", list(scene_ids))
            return _degrade_grid_to_singles(
                job,
                group_items,
                task_type=task_type,
                max_ticks=max_ticks,
                reason=str(exc),
                plate_ready_ids=plate_ready_ids,
            )
        project_id = _project_id(result)
        grid_task_id = result.get("grid_task_id")
        try:
            grid_task_id = int(grid_task_id) if grid_task_id else None
        except (TypeError, ValueError):
            grid_task_id = None
        if not result.get("success") or not project_id:
            return _degrade_grid_to_singles(
                job,
                group_items,
                task_type=task_type,
                max_ticks=max_ticks,
                reason=str(result.get("error") or "空镜底图宫格提交失败"),
                plate_ready_ids=plate_ready_ids,
            )
        returned_ids = result.get("scene_ids") or scene_ids
        try:
            plate["scene_ids"] = [int(scene_id) for scene_id in returned_ids]
        except (TypeError, ValueError):
            plate["scene_ids"] = [int(scene_id) for scene_id in scene_ids]
        plate["project_id"] = project_id
        plate["grid_task_id"] = grid_task_id
        return _mark_waiting(group_items, plate, 0)
    if action == "store":
        tool = AIToolsModel.get_by_id(int(project_id))
        try:
            stored = store_plates_from_grid(
                scene_ids,
                _result_url(tool),
                grid_task_id=grid_task_id,
            )
        except Exception as exc:
            logger.exception("空镜底图宫格切开失败 scenes=%s", list(scene_ids))
            return _degrade_grid_to_singles(
                job,
                group_items,
                task_type=task_type,
                max_ticks=max_ticks,
                reason=str(exc),
                plate_ready_ids=plate_ready_ids,
            )
        if not stored.get("stored"):
            return _degrade_grid_to_singles(
                job,
                group_items,
                task_type=task_type,
                max_ticks=max_ticks,
                reason=str(stored.get("reason") or "空镜底图宫格没有切开"),
                plate_ready_ids=plate_ready_ids,
            )
        _clear_waiting(group_items)
        return set()
    if action == "fail":
        return _degrade_grid_to_singles(
            job,
            group_items,
            task_type=task_type,
            max_ticks=max_ticks,
            reason="空镜底图宫格生成失败",
            plate_ready_ids=plate_ready_ids,
        )
    plate["project_id"] = project_id
    plate["grid_task_id"] = grid_task_id
    return _mark_waiting(group_items, plate, wait_count + 1)


def _is_quality_job(job: Dict[str, Any]) -> bool:
    mode = str(job.get("sequence_mode") or "").strip().lower()
    return mode == StoryboardAutoGenerateConstants.SEQUENCE_MODE_QUALITY


def _is_regenerate_job(job: Dict[str, Any]) -> bool:
    extra = job.get("extra_json") if isinstance(job.get("extra_json"), dict) else {}
    policy = str(extra.get("existing_policy") or "").strip().lower()
    return policy == StoryboardAutoGenerateConstants.IMAGE_EXISTING_POLICY_REGENERATE


def _legacy_plate_in_flight(pending: Sequence[Dict[str, Any]]) -> bool:
    """这一批已经按宫格或旧单张提交过时，继续走原路径，避免再交一张。"""
    for item in pending:
        extra = _extra(item)
        if extra.get("plate_grid_degraded"):
            return True
        marker = extra.get("scene_plate")
        if isinstance(marker, dict) and marker.get("kind") in ("grid", "single"):
            return True
    return False


def _clear_regenerated_plates(
    pending: Sequence[Dict[str, Any]],
    camera_scene_ids: Set[int],
) -> None:
    """效果模式重新生成时，有机位的镜头清一次旧底图。同一批次不重复清。"""
    for item in pending:
        extra = _extra(item)
        if extra.get("scene_plate_regen_cleared"):
            continue
        try:
            scene_id = int(item.get("scene_id") or 0)
        except (TypeError, ValueError):
            scene_id = 0
        if scene_id in camera_scene_ids:
            clear_scene_background_plate(scene_id)
        extra["scene_plate_regen_cleared"] = True
        _write_extra(item, extra)


def _view_marker(items: Sequence[Dict[str, Any]]) -> tuple:
    for item in items:
        extra = _extra(item)
        marker = extra.get("scene_plate") if isinstance(extra.get("scene_plate"), dict) else {}
        if marker.get("kind") != "view":
            continue
        project_id = marker.get("project_id")
        try:
            project_id = int(project_id) if project_id else None
        except (TypeError, ValueError):
            project_id = None
        if project_id:
            return project_id, int(extra.get("scene_plate_wait_count") or 0)
    return None, 0


def _advance_quality_view(
    job: Dict[str, Any],
    scene_items: Sequence[Dict[str, Any]],
    *,
    reference_url: str,
    from_master: bool,
    location_name: str,
    task_type: Optional[int],
    max_ticks: int,
    image_size: str,
) -> Set[int]:
    """一个视线簇只提交代表镜。返回仍要等待的 scene id。"""
    scene_id = int(scene_items[0]["scene_id"])
    project_id, wait_count = _view_marker(scene_items)
    action = plate_followup(
        has_plate=False,
        project_id=project_id,
        tool_status=_tool_status(project_id),
        wait_count=wait_count,
        max_ticks=max_ticks,
    )
    if action == "submit":
        result = submit_quality_view_plate(
            scene_id,
            reference_url=reference_url,
            from_master=from_master,
            location_name=location_name,
            task_type=task_type,
            auth_token=str(job.get("auth_token") or ""),
            image_size=image_size,
        )
        project_id = _project_id(result)
        if not result.get("success") or not project_id:
            return _fail_items(scene_items, str(result.get("error") or "空镜底图提交失败"))
        return _mark_waiting(scene_items, {
            "kind": "view",
            "project_id": project_id,
            "scene_id": scene_id,
            "from_master": bool(from_master),
        }, 0)
    if action == "store":
        tool = AIToolsModel.get_by_id(int(project_id))
        stored = store_single_scene_plate(
            scene_id,
            _result_url(tool),
            plate_kind="view",
        )
        if not stored.get("stored"):
            return _fail_items(scene_items, str(stored.get("reason") or "空镜底图没有写入"))
        _clear_waiting(scene_items)
        return set()
    if action == "fail":
        return _fail_items(scene_items, "空镜底图生成失败")
    return _mark_waiting(scene_items, {
        "kind": "view",
        "project_id": project_id,
        "scene_id": scene_id,
        "from_master": bool(from_master),
    }, wait_count + 1)


def _location_photo(location_id: int) -> tuple:
    location = LocationModel.get_by_id(int(location_id))
    photo = str(getattr(location, "reference_image", "") or "").strip()
    name = str(getattr(location, "name", "") or "").strip()
    return photo, name


def _view_identity(scenes: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """这一地点里已经按新方案写好的空镜。旧宫格底图不算。"""
    for scene in scenes:
        if scene.get("plate_kind") in ("view", "reused") and scene.get("plate_url"):
            return scene
    return None


def _advance_quality_location(
    job: Dict[str, Any],
    location_scenes: Sequence[Dict[str, Any]],
    *,
    pending_ids: Set[int],
    items_by_scene: Dict[int, List[Dict[str, Any]]],
    task_type: Optional[int],
    max_ticks: int,
    image_size: str,
) -> Set[int]:
    clusters = cluster_scenes_by_view(location_scenes)
    blocked: Set[int] = set()
    needy_groups = []
    for cluster in clusters:
        needy = [
            scene for scene in cluster
            if int(scene["id"]) in pending_ids and not scene.get("has_plate")
        ]
        if not needy:
            continue
        donor = next((scene for scene in cluster if scene.get("has_plate") and scene.get("plate_url")), None)
        if donor is not None:
            targets = [int(scene["id"]) for scene in needy]
            reused = reuse_scene_plate(int(donor["id"]), targets)
            if not reused.get("stored"):
                blocked |= _fail_items(
                    [item for scene in needy for item in items_by_scene.get(int(scene["id"]), [])],
                    str(reused.get("reason") or "空镜底图没有复用"),
                )
            continue
        needy_groups.append(needy)
    if not needy_groups:
        return blocked
    identity = _view_identity(location_scenes)
    photo = ""
    location_name = ""
    location_id = location_scenes[0].get("location_id")
    if location_id is not None:
        photo, location_name = _location_photo(int(location_id))
    if identity is not None and identity.get("plate_url"):
        reference_url = str(identity.get("plate_url") or "")
        from_master = False
    else:
        reference_url = photo
        from_master = True
    if not reference_url:
        return blocked
    for index, needy in enumerate(needy_groups):
        scene_ids = [int(scene["id"]) for scene in needy]
        if index > 0:
            blocked.update(scene_ids)
            continue
        canonical = needy[0]
        for scene in needy:
            if _view_marker(items_by_scene.get(int(scene["id"]), []))[0]:
                canonical = scene
                break
        others = [int(scene["id"]) for scene in needy if int(scene["id"]) != int(canonical["id"])]
        scene_items = items_by_scene.get(int(canonical["id"]), [])
        if not scene_items:
            blocked.update(others)
            continue
        try:
            waiting = _advance_quality_view(
                job,
                scene_items,
                reference_url=reference_url,
                from_master=from_master,
                location_name=location_name,
                task_type=task_type,
                max_ticks=max_ticks,
                image_size=image_size,
            )
        except Exception as exc:
            logger.exception("效果模式空镜提交失败 scene=%s", canonical["id"])
            waiting = _fail_items(scene_items, f"空镜底图提交失败: {exc}")
        blocked |= waiting
        blocked.update(others)
        if not waiting and others:
            reused = reuse_scene_plate(int(canonical["id"]), others)
            if not reused.get("stored"):
                blocked |= _fail_items(
                    [item for scene_id in others for item in items_by_scene.get(scene_id, [])],
                    str(reused.get("reason") or "空镜底图没有复用"),
                )
            else:
                blocked.difference_update(others)
    return blocked


def _advance_quality_scene_plates(
    job: Dict[str, Any],
    pending: Sequence[Dict[str, Any]],
) -> Set[int]:
    storyboard_id = int(job.get("storyboard_id") or 0)
    scenes = _scene_rows(storyboard_id)
    if _is_regenerate_job(job):
        camera_ids = {int(scene["id"]) for scene in scenes if scene.get("has_camera")}
        _clear_regenerated_plates(pending, camera_ids)
        scenes = _scene_rows(storyboard_id)
    by_id = {int(scene["id"]): scene for scene in scenes}
    pending_ids: Set[int] = set()
    location_ids: List[int] = []
    for item in pending:
        scene = by_id.get(int(item.get("scene_id") or 0))
        if scene is None or not scene.get("has_camera") or scene.get("has_plate"):
            continue
        location_id = scene.get("location_id")
        if location_id is None:
            continue
        photo, _name = _location_photo(int(location_id))
        if not photo and not _view_identity([
            row for row in scenes if row.get("location_id") == location_id
        ]):
            continue
        pending_ids.add(int(scene["id"]))
        if int(location_id) not in location_ids:
            location_ids.append(int(location_id))
    if not pending_ids:
        return set()
    items_by_scene: Dict[int, List[Dict[str, Any]]] = {}
    for item in pending:
        items_by_scene.setdefault(int(item.get("scene_id") or 0), []).append(item)
    task_type = _locked_image_edit_task_id(job)
    max_ticks = int(StoryboardAutoGenerateConstants.SCENE_PLATE_WAIT_MAX_TICKS)
    image_size = str(job.get("image_size") or "").strip()
    blocked: Set[int] = set()
    for location_id in location_ids:
        location_scenes = [
            scene for scene in scenes
            if scene.get("location_id") == location_id and scene.get("has_camera")
        ]
        blocked |= _advance_quality_location(
            job,
            location_scenes,
            pending_ids=pending_ids,
            items_by_scene=items_by_scene,
            task_type=task_type,
            max_ticks=max_ticks,
            image_size=image_size,
        )
    if blocked:
        logger.info(
            "人物生图等待效果模式空镜底图 storyboard=%s scenes=%s",
            storyboard_id, sorted(blocked),
        )
    return blocked


def advance_scene_plates(job: Dict[str, Any], items: Sequence[Dict[str, Any]]) -> Set[int]:
    """返回这一跳还不能生人物图的 scene id。"""
    pending = _pending_items(items)
    storyboard_id = job.get("storyboard_id")
    if not pending or not storyboard_id:
        return set()
    if _is_quality_job(job) and not _legacy_plate_in_flight(pending):
        return _advance_quality_scene_plates(job, pending)
    try:
        scenes = _scene_rows(int(storyboard_id))
    except (TypeError, ValueError):
        return set()
    by_id = {int(scene["id"]): scene for scene in scenes}
    photos: Dict[int, str] = {}
    targets = []
    for item in pending:
        scene = by_id.get(int(item.get("scene_id") or 0))
        if scene is None or scene["has_plate"] or not scene["has_camera"]:
            continue
        location_id = scene.get("location_id")
        if location_id is None:
            continue
        if location_id not in photos:
            location = LocationModel.get_by_id(int(location_id))
            photos[location_id] = str(getattr(location, "reference_image", "") or "").strip()
        if not photos[location_id]:
            continue
        targets.append(scene)
    seen_ids: Set[int] = set()
    ordered_targets = []
    for scene in targets:
        scene_id = int(scene["id"])
        if scene_id in seen_ids:
            continue
        seen_ids.add(scene_id)
        ordered_targets.append(scene)
    ordered_targets.sort(key=lambda scene: (scene["sort_order"], scene["id"]))
    if not ordered_targets:
        return set()
    task_type = _locked_image_edit_task_id(job)
    max_ticks = int(StoryboardAutoGenerateConstants.SCENE_PLATE_WAIT_MAX_TICKS)
    items_by_scene: Dict[int, List[Dict[str, Any]]] = {}
    for item in pending:
        items_by_scene.setdefault(int(item.get("scene_id") or 0), []).append(item)
    blocked: Set[int] = set()
    for group in group_plate_scenes(ordered_targets):
        scene_ids = [int(scene["id"]) for scene in group]
        group_items = [item for scene_id in scene_ids for item in items_by_scene.get(scene_id, [])]
        if not group_items:
            continue
        marker = _grid_marker(group_items)
        marked_ids: List[int] = []
        if marker.get("scene_ids"):
            try:
                marked_ids = [int(scene_id) for scene_id in marker["scene_ids"]]
            except (TypeError, ValueError):
                marked_ids = []
        # 2 到 4 镜走宫格。已经提交过的宫格继续等，即使这一跳只剩 1 条待生成。
        # 宫格已经降级过的镜头不再回宫格。
        degraded = any(bool(_extra(item).get("plate_grid_degraded")) for item in group_items)
        use_grid = (not degraded) and (len(group) >= 2 or len(marked_ids) >= 2)
        if len(marked_ids) >= 2 and not degraded:
            scene_ids = marked_ids
        plate_ready_ids = {int(scene["id"]) for scene in group if scene["has_plate"]}
        try:
            if use_grid:
                blocked |= _advance_grid(
                    job,
                    group_items,
                    scene_ids,
                    plates_ready=all(scene["has_plate"] for scene in group),
                    plate_ready_ids=plate_ready_ids,
                    task_type=task_type,
                    max_ticks=max_ticks,
                )
            else:
                for scene in group:
                    scene_items = items_by_scene.get(int(scene["id"]), [])
                    if not scene_items:
                        continue
                    blocked |= _advance_one(
                        job,
                        scene_items,
                        has_plate=bool(scene["has_plate"]),
                        task_type=task_type,
                        max_ticks=max_ticks,
                    )
        except Exception as exc:
            logger.exception("空镜底图分组失败 scenes=%s", scene_ids)
            blocked |= _fail_items(group_items, f"空镜底图提交失败: {exc}")
    if blocked:
        logger.info(
            "人物生图等待空镜底图 storyboard=%s scenes=%s",
            storyboard_id, sorted(blocked),
        )
    return blocked
