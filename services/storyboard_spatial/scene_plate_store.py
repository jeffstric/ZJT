"""把切好的空镜底图写回分镜 prompt_json。

只写 scene_background_plate。不改 three_scene_code，不改已选首帧，
也不改场景库 reference_image。
"""
import json
from typing import Any, Dict, List, Optional, Sequence

from model.storyboard_scene import StoryboardSceneModel

def upload_relative_url(path_or_url) -> str:
    """把本站图片收成 /upload/... ，便于换主机后仍能打开。"""
    text = str(path_or_url or "").strip().replace("\\", "/")
    marker = "/upload/"
    index = text.find(marker)
    if index >= 0:
        return text[index:]
    if text.startswith("upload/"):
        return "/" + text
    return text



def _prompt_dict(scene: Any) -> Dict[str, Any]:
    raw = getattr(scene, "prompt_json", None)
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        return dict(parsed) if isinstance(parsed, dict) else {}
    return {}


def write_scene_background_plates(
    entries: Sequence[Dict[str, Any]],
    *,
    grid_task_id: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """按分镜写入底图地址。同一宫格任务已经写过的格子不再覆盖。"""
    written: List[Dict[str, Any]] = []
    for entry in entries or []:
        scene_id = entry.get("scene_id")
        url = upload_relative_url(entry.get("url"))
        if scene_id in (None, "") or not url:
            continue
        scene = StoryboardSceneModel.get_by_id(int(scene_id))
        if scene is None:
            continue
        prompt = _prompt_dict(scene)
        current = prompt.get("scene_background_plate")
        if (
            isinstance(current, dict)
            and grid_task_id is not None
            and current.get("grid_task_id") == grid_task_id
            and current.get("url")
        ):
            written.append({
                "scene_id": int(scene_id),
                "url": current.get("url"),
                "grid_index": current.get("grid_index"),
            })
            continue
        plate = {
            "url": url,
            "grid_index": entry.get("grid_index"),
            "grid_task_id": grid_task_id,
        }
        if entry.get("plate_kind"):
            plate["kind"] = str(entry.get("plate_kind"))
        if entry.get("source_scene_id") not in (None, ""):
            try:
                plate["source_scene_id"] = int(entry.get("source_scene_id"))
            except (TypeError, ValueError):
                pass
        prompt["scene_background_plate"] = plate
        StoryboardSceneModel.update(int(scene_id), prompt_json=prompt)
        written.append({"scene_id": int(scene_id), "url": url, "grid_index": entry.get("grid_index")})
    return written


def clear_scene_background_plate(scene_id: int) -> bool:
    """去掉这一镜已存的空镜底图。没有底图时不写库。"""
    scene = StoryboardSceneModel.get_by_id(int(scene_id))
    if scene is None:
        return False
    prompt = _prompt_dict(scene)
    if "scene_background_plate" not in prompt:
        return False
    prompt.pop("scene_background_plate", None)
    StoryboardSceneModel.update(int(scene_id), prompt_json=prompt)
    return True
