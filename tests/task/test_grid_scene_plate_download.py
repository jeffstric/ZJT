"""空镜底图宫格 item_type=9 必须能落盘，不能被下载目录映射拒掉。"""
import os

from PIL import Image

from script_writer_core.constant import ItemType
from task import grid_image_task as git
from utils.project_path import get_project_root


def test_scene_plate_grid_downloads_into_storyboard_temp(monkeypatch):
    monkeypatch.setattr(
        git,
        "get_config",
        lambda: {"server": {"host": "http://localhost:13003"}},
    )
    root = get_project_root()
    src_rel = os.path.join("upload", "cache", "test_scene_plate_item_type_9.png")
    src_path = os.path.join(root, src_rel)
    os.makedirs(os.path.dirname(src_path), exist_ok=True)
    Image.new("RGB", (8, 8), (12, 34, 56)).save(src_path)
    copied = None
    try:
        local_url, local_path = git._download_and_store_image(
            "/" + src_rel.replace("\\", "/"),
            ItemType.STORYBOARD_SCENE_PLATE_GRID,
            "",
        )
        copied = local_path
        normalized = local_path.replace("\\", "/")
        assert normalized.endswith("upload/storyboard/temp/test_scene_plate_item_type_9.png")
        assert os.path.isfile(local_path)
        assert "upload/storyboard/temp/test_scene_plate_item_type_9.png" in local_url.replace("\\", "/")
    finally:
        for path in (src_path, copied):
            if path and os.path.isfile(path):
                os.remove(path)
