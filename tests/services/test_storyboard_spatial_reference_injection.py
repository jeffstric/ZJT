"""3D 空间参考图注入生图链路测试（普通模式 + 效果模式九宫格）。

覆盖：
- storyboard_agent_cli_service：_collect_reference_image_items 把新鲜快照追加为
  最后一个参考项；_append_reference_prompt_suffix 在含空间参考时追加使用说明
  （素色人偶仅示意站位，外观以角色参考图为准）。
- storyboard_first_frame_grid_service：_scene_reference_items 追加空间参考项、
  _build_cell_prompt 写入「图N是3D空间参考」图例与使用说明。

保鲜契约（快照机位 vs three_scene_code 最后 setCamera）在
test_storyboard_reference_prompt_service.py 单独覆盖。
"""
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.constant import (
    SPATIAL_REFERENCE_LEGEND_TYPE,
    SPATIAL_REFERENCE_SOURCE_TYPE,
    SPATIAL_REFERENCE_USAGE_NOTE,
)
from services.storyboard_agent_cli_service import StoryboardAgentCliService
from services.storyboard_first_frame_grid_service import StoryboardFirstFrameGridService

CODE_CAMERA = "setCamera(-1.8, 1.2, 0.5, 0, 0.9, 0, 55);"


def _spatial_snapshot_prompt(camera=None, code=CODE_CAMERA, url="https://cdn.test/spatial.jpg"):
    from services.storyboard_spatial import extract_last_set_camera

    prompt = {"three_scene_code": code}
    resolved = camera
    if resolved is None and code:
        resolved = extract_last_set_camera(code)
    if resolved is not None:
        prompt["spatial_reference_image"] = {"url": url, "camera": resolved}
    return prompt


def _spatial_item(url="https://cdn.test/spatial.jpg"):
    return {
        "type": SPATIAL_REFERENCE_LEGEND_TYPE,
        "source_type": SPATIAL_REFERENCE_SOURCE_TYPE,
        "name": "",
        "label": SPATIAL_REFERENCE_LEGEND_TYPE,
        "url": url,
    }


# ==================== 普通模式（storyboard_agent_cli_service） ====================

def test_collect_reference_image_items_appends_fresh_spatial_snapshot():
    service = StoryboardAgentCliService()
    prompt_json = {
        "scene_desc": "两人在车旁对峙",
        "location": {"id": 33, "name": "巷口"},
    }
    prompt_json.update(_spatial_snapshot_prompt())

    items = service._collect_reference_image_items(
        prompt_json, "", characters=[], location=None, props=[], world_id=None
    )

    assert items, "至少应包含空间参考项"
    spatial = [item for item in items if item["source_type"] == SPATIAL_REFERENCE_SOURCE_TYPE]
    assert len(spatial) == 1
    assert spatial[0]["url"] == "https://cdn.test/spatial.jpg"
    # 空间参考排在角色/道具/场景之后（末位），供前一分镜图例继续追加
    assert items[-1] is spatial[0]


def test_collect_reference_image_items_skips_stale_spatial_snapshot():
    service = StoryboardAgentCliService()
    prompt_json = _spatial_snapshot_prompt(
        # 快照机位与代码机位明显不一致（用户改机位未重渲）
        camera={"eye": {"x": 9.0, "y": 1.2, "z": 0.5},
                "target": {"x": 0.0, "y": 0.9, "z": 0.0}, "fov": 55},
    )

    items = service._collect_reference_image_items(
        prompt_json, "", characters=[], location=None, props=[], world_id=None
    )
    assert all(item["source_type"] != SPATIAL_REFERENCE_SOURCE_TYPE for item in items)


def test_append_reference_prompt_suffix_adds_spatial_usage_note():
    service = StoryboardAgentCliService()
    items = [
        {"type": "角色", "source_type": "character", "name": "奶酪", "url": "https://cdn.test/c.png"},
        _spatial_item(),
    ]

    prompt = service._append_reference_prompt_suffix("画面描述", items)

    # 图例含空间参考编号说明，且尾随使用说明（防止模型把素色人偶当最终画面）
    assert "图1是角色：奶酪" in prompt
    assert f"图2是{SPATIAL_REFERENCE_LEGEND_TYPE}" in prompt
    assert SPATIAL_REFERENCE_USAGE_NOTE in prompt
    assert prompt.index(SPATIAL_REFERENCE_USAGE_NOTE) > prompt.index("参考图说明")


def test_append_reference_prompt_suffix_without_spatial_has_no_usage_note():
    service = StoryboardAgentCliService()
    items = [
        {"type": "角色", "source_type": "character", "name": "奶酪", "url": "https://cdn.test/c.png"},
    ]

    prompt = service._append_reference_prompt_suffix("画面描述", items)
    assert "参考图说明" in prompt
    assert SPATIAL_REFERENCE_USAGE_NOTE not in prompt


# ==================== 效果模式九宫格（storyboard_first_frame_grid_service） ====================

def test_grid_scene_reference_items_appends_spatial_ref():
    service = StoryboardFirstFrameGridService()
    prompt_json = {
        "scene_desc": "巷口对峙",
        "location": {"id": None, "name": "巷口"},
    }
    prompt_json.update(_spatial_snapshot_prompt(url="https://cdn.test/snap301.jpg"))

    refs = service._scene_reference_items(prompt_json, world_id=None)

    spatial_refs = [ref for ref in refs if ref["source_type"] == SPATIAL_REFERENCE_SOURCE_TYPE]
    assert len(spatial_refs) == 1
    assert spatial_refs[0]["url"] == "https://cdn.test/snap301.jpg"
    assert SPATIAL_REFERENCE_LEGEND_TYPE in spatial_refs[0]["role_description"]


def test_grid_scene_reference_items_skips_stale_spatial_ref():
    service = StoryboardFirstFrameGridService()
    prompt_json = _spatial_snapshot_prompt(
        camera={"eye": {"x": -1.8, "y": 5.0, "z": 0.5},
                "target": {"x": 0.0, "y": 0.9, "z": 0.0}, "fov": 55},
    )
    refs = service._scene_reference_items(prompt_json, world_id=None)
    assert all(ref["source_type"] != SPATIAL_REFERENCE_SOURCE_TYPE for ref in refs)


def test_grid_cell_prompt_includes_spatial_legend_and_usage_note():
    service = StoryboardFirstFrameGridService()
    scene = {
        "id": 301,
        "title": "分镜1",
        "prompt_json": {
            "scene_desc": "巷口对峙",
            "location": {"id": None, "name": "巷口"},
            **_spatial_snapshot_prompt(url="https://cdn.test/snap301.jpg"),
        },
    }

    manifest, per_scene_indices = service._build_reference_manifest([scene], world_id=None)
    cell_prompt = service._build_cell_prompt(scene, per_scene_indices[301], manifest)

    spatial_indexes = [
        ref["index"] for ref in manifest
        if ref["source_type"] == SPATIAL_REFERENCE_SOURCE_TYPE
    ]
    assert spatial_indexes, "manifest 应包含空间参考项"
    spatial_index = spatial_indexes[0]
    assert spatial_index in per_scene_indices[301]
    assert f"图{spatial_index}是" in cell_prompt
    assert SPATIAL_REFERENCE_LEGEND_TYPE in cell_prompt
    assert SPATIAL_REFERENCE_USAGE_NOTE in cell_prompt


def test_grid_cell_prompt_without_spatial_has_no_usage_note():
    service = StoryboardFirstFrameGridService()
    scene = {
        "id": 302,
        "title": "分镜2",
        "prompt_json": {
            "scene_desc": "巷口对峙",
            "location": {"id": None, "name": "巷口"},
        },
    }
    manifest, per_scene_indices = service._build_reference_manifest([scene], world_id=None)
    cell_prompt = service._build_cell_prompt(scene, per_scene_indices[302], manifest)
    assert SPATIAL_REFERENCE_USAGE_NOTE not in cell_prompt
