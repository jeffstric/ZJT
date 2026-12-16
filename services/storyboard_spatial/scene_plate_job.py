"""提交同一场景的空镜底图，并在出图后写回分镜。

2 到 4 镜走 2×2 宫格，只剩 1 镜走单张图生图。
生图走 submit_grid_image_task / edit_image，计费与其它生图一致。
结果写入 prompt_json.scene_background_plate。
"""
import json
import logging
import os
import time
import uuid
from typing import Any, Dict, List, Optional, Sequence

import httpx

from config.config_util import get_config
from config.constant import (
    AI_TOOL_STATUS_COMPLETED,
    GRID_IMAGE_DOWNLOAD_TIMEOUT,
    GridConfig,
)
from model.ai_tools import AIToolsModel
from model.grid_image_tasks import GridImageTasksModel
from model.location import LocationModel
from model.storyboard import StoryboardModel
from model.storyboard_scene import StoryboardSceneModel
from model.user_tokens import UserTokensModel
from script_writer_core.constant import ItemType
from script_writer_core.image_grid_splitter import ImageGridSplitter
from script_writer_core.mcp_tool import edit_image, submit_grid_image_task
from services.vl_gateway import resolve_upload_path
from utils.image_grid_validator import validate_grid_image
from utils.project_path import get_upload_dir

from .scene_plate_prompt import (
    PLATE_GRID_APPLICATION_RULE,
    PLATE_PADDED_GRID_RULE,
    PLATE_PLACEHOLDER_CELL,
    PLATE_REFERENCE_ROLE,
    PLATE_SINGLE_REFERENCE_ROLE,
    build_plate_cell_prompts,
    describe_plate_cell,
    scene_plate_url,
    upload_relative_url,
)
from services.storyboard_spatial.scene_plate_store import write_scene_background_plates
from .scene_plate_views import build_quality_plate_prompt

logger = logging.getLogger(__name__)

_RUNNING_STATUSES = {0, 1, 3, 4, 5, 6}


def _prompt_dict(scene: Any) -> Dict[str, Any]:
    if isinstance(scene, dict):
        raw = scene.get("prompt_json")
        if raw is None and "three_scene_code" in scene:
            raw = scene
    else:
        raw = getattr(scene, "prompt_json", None)
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _location_id(prompt: Dict[str, Any]) -> Optional[int]:
    source = prompt.get("source") if isinstance(prompt.get("source"), dict) else {}
    loc = prompt.get("location") if isinstance(prompt.get("location"), dict) else {}
    raw = (
        loc.get("id")
        or loc.get("db_id")
        or loc.get("location_db_id")
        or source.get("location_db_id")
        or source.get("location_id")
    )
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _result_url(tool: Any) -> str:
    raw = getattr(tool, "result_url", None)
    if isinstance(raw, dict):
        return str(raw.get("file_url") or raw.get("url") or "").strip()
    if isinstance(raw, list) and raw:
        first = raw[0]
        if isinstance(first, dict):
            return str(first.get("file_url") or first.get("url") or "").strip()
        return str(first or "").strip()
    text = str(raw or "").strip()
    if text.startswith("["):
        try:
            parsed = json.loads(text)
        except (TypeError, ValueError):
            return text
        return _result_url(type("Box", (), {"result_url": parsed})())
    return text


def load_scene_plate_request(scene_ids: Sequence[int]) -> Dict[str, Any]:
    """读取这几镜的 3D 代码和同一张场景照片。镜序按 sort_order。"""
    scenes = []
    for scene_id in scene_ids:
        scene = StoryboardSceneModel.get_by_id(int(scene_id))
        if scene is None:
            raise ValueError(f"分镜 {scene_id} 不存在")
        scenes.append(scene)
    scenes.sort(key=lambda item: (float(item.sort_order or 0), int(item.id)))
    storyboard_ids = {int(scene.storyboard_id) for scene in scenes}
    if len(storyboard_ids) != 1:
        raise ValueError("这些分镜不在同一个故事板上")
    storyboard = StoryboardModel.get_by_id(int(scenes[0].storyboard_id))
    if storyboard is None:
        raise ValueError("故事板不存在")

    prompts_json = [_prompt_dict(scene) for scene in scenes]
    location_ids = [_location_id(prompt) for prompt in prompts_json]
    if any(item is None for item in location_ids):
        raise ValueError("有分镜没有场景 id")
    if len(set(location_ids)) != 1:
        raise ValueError(f"这些分镜不是同一个场景: {location_ids}")
    location = LocationModel.get_by_id(int(location_ids[0]))
    photo = str(getattr(location, "reference_image", "") or "").strip()
    if not photo:
        raise ValueError(f"场景 {location_ids[0]} 没有参考图")

    codes = [str(prompt.get("three_scene_code") or "") for prompt in prompts_json]
    cell_prompts = build_plate_cell_prompts(codes)
    token = UserTokensModel.get_token_by_user_id(int(storyboard.user_id))
    if not token:
        raise ValueError("这个用户没有未过期的登录令牌，无法提交生图")
    return {
        "scenes": scenes,
        "storyboard": storyboard,
        "location_id": int(location_ids[0]),
        "photo": photo,
        "cell_prompts": cell_prompts,
        "auth_token": token,
        "aspect_ratio": str(getattr(storyboard, "workflow_ratio", "") or "").strip() or "16:9",
    }


def ordered_scene_codes(storyboard_id: int) -> List[Dict[str, Any]]:
    """故事板上按镜序排列的 three_scene_code，给后续镜重放墙和门。"""
    rows = StoryboardSceneModel.list_by_storyboard(int(storyboard_id)) or []
    ordered = []
    for row in rows:
        prompt = _prompt_dict(row)
        scene_id = int(row.get("id") or 0)
        if not scene_id:
            continue
        try:
            sort_order = float(row.get("sort_order") or 0)
        except (TypeError, ValueError):
            sort_order = 0.0
        ordered.append({
            "id": scene_id,
            "sort_order": sort_order,
            "code": str(prompt.get("three_scene_code") or ""),
        })
    ordered.sort(key=lambda item: (item["sort_order"], item["id"]))
    return ordered


def chain_plate_prompts(ordered: Sequence[Dict[str, Any]], scene_ids: Sequence[int], *, in_grid: bool) -> List[str]:
    """按故事板镜序重放，再只给这一组格子写文案。"""
    position = {int(item["id"]): index for index, item in enumerate(ordered)}
    code_by_id = {int(item["id"]): str(item.get("code") or "") for item in ordered}
    prompts = []
    for cell_index, scene_id in enumerate(scene_ids):
        pos = position.get(int(scene_id), 0)
        prior = [str(item.get("code") or "") for item in ordered[:pos]]
        text = describe_plate_cell(
            code_by_id.get(int(scene_id), ""),
            prior,
            cell_index=cell_index,
            in_grid=in_grid,
        )
        if not text:
            raise ValueError(f"分镜 {scene_id} 没有可用的 setCamera")
        prompts.append(text)
    return prompts


def _public_photo_url(photo: str) -> str:
    text = str(photo or "").strip()
    if text.lower().startswith(("http://", "https://")):
        return text
    host = str((get_config().get("server") or {}).get("host") or "").rstrip("/")
    if not host:
        raise ValueError("没有服务器地址，无法提交空镜底图")
    if not text.startswith("/"):
        text = "/" + text
    return host + text


def submit_scene_plate_grid(
    scene_ids: Sequence[int],
    *,
    cell_prompts: Optional[Sequence[str]] = None,
    task_type: Optional[int] = None,
    auth_token: Optional[str] = None,
) -> Dict[str, Any]:
    """提交一张 2×2 空镜宫格。2 或 3 镜时末尾补纯黑空位。场景照片只进一次，不附 3D 截图。"""
    scene_id_list = [int(scene_id) for scene_id in scene_ids]
    if not 2 <= len(scene_id_list) <= GridConfig.SIZE_2X2:
        raise ValueError("空镜宫格需要 2 到 4 镜")
    request = load_scene_plate_request(scene_id_list)
    scenes = request["scenes"]
    storyboard = request["storyboard"]
    if cell_prompts is None:
        ordered = ordered_scene_codes(int(storyboard.id))
        prompts = chain_plate_prompts(ordered, [int(scene.id) for scene in scenes], in_grid=True)
    else:
        prompts = [str(item) for item in cell_prompts]
        if len(prompts) != len(scenes):
            raise ValueError("空镜宫格文案数量要和实镜数量一致")
    item_names = [str(scene.title or f"分镜{index + 1}") for index, scene in enumerate(scenes)]
    target_ids: List[Optional[int]] = [int(scene.id) for scene in scenes]
    grid_cells: List[Dict[str, Any]] = [
        {"grid_index": index, "scene_id": int(scene.id), "placeholder": False}
        for index, scene in enumerate(scenes)
    ]
    while len(prompts) < GridConfig.SIZE_2X2:
        grid_cells.append({
            "grid_index": len(grid_cells),
            "scene_id": None,
            "placeholder": True,
        })
        item_names.append("placeholder")
        target_ids.append(None)
        prompts.append(PLATE_PLACEHOLDER_CELL)
    application_rule = PLATE_GRID_APPLICATION_RULE
    if len(scenes) < GridConfig.SIZE_2X2:
        application_rule = application_rule + PLATE_PADDED_GRID_RULE
    token = str(auth_token or request["auth_token"] or "")
    result = submit_grid_image_task(
        user_id=str(storyboard.user_id),
        world_id=str(storyboard.world_id),
        auth_token=token,
        item_names=item_names,
        prompts=prompts,
        item_type=ItemType.STORYBOARD_SCENE_PLATE_GRID,
        grid_size=GridConfig.SIZE_2X2,
        mode="image_edit",
        reference_images=[{
            "url": request["photo"],
            "role_description": PLATE_REFERENCE_ROLE,
        }],
        target_entity_ids=target_ids,
        aspect_ratio=request["aspect_ratio"],
        image_size=GridConfig.GRID_SIZE_IMAGE_SIZE_MAP[GridConfig.SIZE_2X2],
        grid_cells=grid_cells,
        global_visual_guidance={"application_rule": application_rule},
        task_type=task_type,
    )
    result["scene_ids"] = [int(scene.id) for scene in scenes]
    result["aspect_ratio"] = request["aspect_ratio"]
    result["photo"] = request["photo"]
    result["kind"] = "grid"
    return result


def submit_single_scene_plate(
    scene_id: int,
    *,
    task_type: Optional[int] = None,
    auth_token: Optional[str] = None,
) -> Dict[str, Any]:
    """只剩 1 镜时单独出一张空镜。仍然只用场景照片，不附 3D 截图。"""
    request = load_scene_plate_request([int(scene_id)])
    scene = request["scenes"][0]
    storyboard = request["storyboard"]
    ordered = ordered_scene_codes(int(storyboard.id))
    prompt = chain_plate_prompts(ordered, [int(scene.id)], in_grid=False)[0]
    token = str(auth_token or request["auth_token"] or "")
    result = edit_image(
        user_id=str(storyboard.user_id),
        world_id=str(storyboard.world_id),
        auth_token=token,
        prompt=PLATE_SINGLE_REFERENCE_ROLE + "\n" + prompt,
        image_url=_public_photo_url(request["photo"]),
        aspect_ratio=request["aspect_ratio"],
        count=1,
        image_size=GridConfig.GRID_SIZE_IMAGE_SIZE_MAP[GridConfig.SIZE_2X2],
        task_type=task_type,
    )
    result["scene_ids"] = [int(scene.id)]
    result["kind"] = "single"
    return result


def _plates_for_task(scene_ids: Sequence[int], grid_task_id: Optional[int]) -> List[Dict[str, Any]]:
    found = []
    for scene_id in scene_ids:
        scene = StoryboardSceneModel.get_by_id(int(scene_id))
        prompt = _prompt_dict(scene) if scene is not None else {}
        plate = prompt.get("scene_background_plate")
        if not isinstance(plate, dict) or not scene_plate_url(prompt):
            return []
        if grid_task_id is not None and plate.get("grid_task_id") != grid_task_id:
            return []
        found.append({
            "scene_id": int(scene_id),
            "url": scene_plate_url(prompt),
            "grid_index": plate.get("grid_index"),
        })
    return found


def _local_grid_file(result_url: str, grid_task_id: Optional[int]) -> str:
    if grid_task_id is not None:
        task = GridImageTasksModel.get_by_id(int(grid_task_id)) if hasattr(GridImageTasksModel, "get_by_id") else None
        local_path = str(getattr(task, "local_file_path", "") or "").strip()
        if local_path and os.path.isfile(local_path):
            return local_path
    resolved, _error = resolve_upload_path(result_url, user_id=None)
    if resolved and os.path.isfile(resolved):
        return resolved
    output_dir = os.path.join(get_upload_dir(), "storyboard", "scene_plate")
    os.makedirs(output_dir, exist_ok=True)
    destination = os.path.join(output_dir, f"grid_{uuid.uuid4().hex}.png")
    timeout = float(GRID_IMAGE_DOWNLOAD_TIMEOUT)
    with httpx.Client(timeout=timeout, verify=False, trust_env=False) as client:
        response = client.get(result_url)
        response.raise_for_status()
        with open(destination, "wb") as handle:
            handle.write(response.content)
    return destination


def store_plates_from_grid(
    scene_ids: Sequence[int],
    result_url: str,
    *,
    grid_task_id: Optional[int] = None,
) -> Dict[str, Any]:
    """校验并切开 2×2。不满 4 镜仍切 4 格，只写回前面的实镜。调度器已经写过则直接返回。"""
    existing = _plates_for_task(scene_ids, grid_task_id)
    if existing:
        return {"stored": True, "plates": existing, "source": "already_written"}
    local_path = _local_grid_file(result_url, grid_task_id)
    validation = validate_grid_image(local_path, GridConfig.SIZE_2X2)
    if not validation.is_valid:
        return {
            "stored": False,
            "reason": validation.reason,
            "grid_file": local_path,
            "result_url": result_url,
        }
    output_dir = os.path.join(get_upload_dir(), "storyboard", "scene_plate")
    os.makedirs(output_dir, exist_ok=True)
    # 占位格补在末尾。切图名字必须等于宫格格数，写回只取前面的实镜。
    names = [uuid.uuid4().hex for _ in range(GridConfig.SIZE_2X2)]
    paths = ImageGridSplitter().split_grid(
        grid_image_path=local_path,
        output_dir=output_dir,
        grid_size=GridConfig.SIZE_2X2,
        output_names=names,
        output_format="png",
        validate=False,
        trim_border=False,
    )
    entries = []
    for index, scene_id in enumerate(scene_ids):
        filename = os.path.basename(paths[index])
        entries.append({
            "scene_id": int(scene_id),
            "grid_index": index,
            "url": f"/upload/storyboard/scene_plate/{filename}",
        })
    written = write_scene_background_plates(entries, grid_task_id=grid_task_id)
    return {"stored": True, "plates": written, "grid_file": local_path, "source": "split"}


def submit_quality_view_plate(
    scene_id: int,
    *,
    reference_url: str,
    from_master: bool,
    location_name: str = "",
    task_type: Optional[int] = None,
    auth_token: Optional[str] = None,
    image_size: Optional[str] = None,
) -> Dict[str, Any]:
    """效果模式按一个视线方向出一张空镜。参考图只有一张，不附 3D 人偶截图。"""
    request = load_scene_plate_request([int(scene_id)])
    scene = request["scenes"][0]
    code = str(_prompt_dict(scene).get("three_scene_code") or "")
    prompt = build_quality_plate_prompt(
        code,
        from_master=bool(from_master),
        location_name=location_name,
    )
    token = str(auth_token or request["auth_token"] or "")
    size = str(image_size or "").strip() or GridConfig.GRID_SIZE_IMAGE_SIZE_MAP[GridConfig.SIZE_2X2]
    result = edit_image(
        user_id=str(request["storyboard"].user_id),
        world_id=str(request["storyboard"].world_id),
        auth_token=token,
        prompt=prompt,
        image_url=_public_photo_url(reference_url or request["photo"]),
        aspect_ratio=request["aspect_ratio"],
        count=1,
        image_size=size,
        task_type=task_type,
    )
    result["scene_ids"] = [int(scene.id)]
    result["kind"] = "view"
    result["from_master"] = bool(from_master)
    return result


def reuse_scene_plate(source_scene_id: int, target_scene_ids: Sequence[int]) -> Dict[str, Any]:
    """把同一视线方向已经有的空镜地址抄到其它镜。不重新生图。"""
    source = StoryboardSceneModel.get_by_id(int(source_scene_id))
    url = scene_plate_url(_prompt_dict(source) if source is not None else {})
    if not url:
        return {"stored": False, "reason": "没有可复用的空镜", "plates": []}
    entries = [
        {
            "scene_id": int(scene_id),
            "url": url,
            "grid_index": None,
            "source_scene_id": int(source_scene_id),
            "plate_kind": "reused",
        }
        for scene_id in target_scene_ids
    ]
    written = write_scene_background_plates(entries)
    return {"stored": bool(written), "plates": written, "source": "reused"}


def store_single_scene_plate(
    scene_id: int,
    result_url: str,
    *,
    plate_kind: Optional[str] = None,
) -> Dict[str, Any]:
    """单张空镜写回该镜。已经有底图则不覆盖。"""
    scene = StoryboardSceneModel.get_by_id(int(scene_id))
    prompt = _prompt_dict(scene) if scene is not None else {}
    existing = scene_plate_url(prompt)
    if existing:
        return {"stored": True, "plates": [{"scene_id": int(scene_id), "url": existing}], "source": "already_written"}
    relative = upload_relative_url(result_url)
    local_path, _error = resolve_upload_path(relative or result_url, user_id=None)
    if not (local_path and os.path.isfile(local_path)):
        if not str(result_url or "").lower().startswith(("http://", "https://")):
            return {"stored": False, "reason": "空镜结果不在本机", "result_url": result_url}
        output_dir = os.path.join(get_upload_dir(), "storyboard", "scene_plate")
        os.makedirs(output_dir, exist_ok=True)
        filename = f"{uuid.uuid4().hex}.png"
        local_path = os.path.join(output_dir, filename)
        timeout = float(GRID_IMAGE_DOWNLOAD_TIMEOUT)
        with httpx.Client(timeout=timeout, verify=False, trust_env=False) as client:
            response = client.get(result_url)
            response.raise_for_status()
            with open(local_path, "wb") as handle:
                handle.write(response.content)
        relative = f"/upload/storyboard/scene_plate/{filename}"
    else:
        relative = upload_relative_url(local_path) or relative
    if not relative.startswith("/upload/"):
        return {"stored": False, "reason": "空镜结果地址无法保存", "result_url": result_url}
    entry = {"scene_id": int(scene_id), "grid_index": 0, "url": relative}
    if plate_kind:
        entry["plate_kind"] = plate_kind
    written = write_scene_background_plates([entry])
    return {"stored": True, "plates": written, "source": "single"}


def wait_and_store_scene_plates(
    project_id: int,
    scene_ids: Sequence[int],
    *,
    grid_task_id: Optional[int] = None,
    timeout_seconds: float = 900,
    poll_seconds: float = 10,
) -> Dict[str, Any]:
    """等生图结束。成功后把四格写成空镜底图。"""
    deadline = time.monotonic() + float(timeout_seconds)
    while time.monotonic() < deadline:
        existing = _plates_for_task(scene_ids, grid_task_id)
        if existing:
            return {"success": True, "plates": existing, "source": "already_written"}
        tool = AIToolsModel.get_by_id(int(project_id))
        if tool is None:
            return {"success": False, "error": f"找不到生图任务 {project_id}"}
        status = int(tool.status if tool.status is not None else 0)
        if status == AI_TOOL_STATUS_COMPLETED:
            result_url = _result_url(tool)
            if not result_url:
                return {"success": False, "error": "生图完成但没有结果地址", "project_id": project_id}
            stored = store_plates_from_grid(scene_ids, result_url, grid_task_id=grid_task_id)
            stored["success"] = bool(stored.get("stored"))
            stored["project_id"] = project_id
            stored["result_url"] = result_url
            return stored
        if status < 0:
            return {
                "success": False,
                "error": str(getattr(tool, "message", "") or "").strip() or f"生图失败 status={status}",
                "project_id": project_id,
                "status": status,
            }
        if status not in _RUNNING_STATUSES:
            logger.info("空镜宫格状态未终态 project_id=%s status=%s", project_id, status)
        time.sleep(poll_seconds)
    return {"success": False, "error": "等待生图超时", "project_id": project_id}
