"""空镜底图：测量文案、底图写回、生图时不再带场景原图和 3D 截图。"""
import json

from model.storyboard_scene import StoryboardScene
from script_writer_core.constant import ItemType
from services.storyboard_agent_cli_service import StoryboardAgentCliService
from services.storyboard_spatial.scene_plate_prompt import (
    PLATE_REFERENCE_ROLE,
    build_plate_cell_prompts,
    describe_plate_cell,
    drop_location_reference_items,
    scene_plate_url,
)
from services.storyboard_spatial.scene_plate_store import write_scene_background_plates

SHOT1 = """
startScene('霍格沃茨礼堂外长走廊');
makeStage('走廊地面', 8, 30, 0, 0, {h: 0.06, color: 0x5a5550});
makeStage('左侧石墙', 0.6, 30, -4, 0, {h: 8, color: 0x45474a});
makeStage('右侧石墙', 0.6, 30, 4, 0, {h: 8, color: 0x45474a});
makeStage('石阶', 2.4, 1.2, -2.6, 0, {h: 0.5, color: 0x6d6a63});
makeStage('礼堂橡木门', 3, 0.3, 0, -13, {h: 6, color: 0x2e2114});
makeStage('彩绘玻璃', 0.1, 2, -3.9, -4, {h: 4.5, y: 2.2, color: 0x7a5a2a});
makeStage('远处彩窗', 0.1, 2, 3.9, 6, {h: 4.5, y: 2.2, color: 0x6a4a2a});
makeActor('埃文', -1.2, 0, {facing: 90, pose: 0.62});
makeProp('南瓜灯', -1.0, 0.4, {id: 'prop_001', y: 0.3});
makeProp('魔杖', -1.2, 0.2, {id: 'prop_002', y: 0.9, hold: '埃文', hand: 'right'});
setCamera(1.8, 1.3, -7, -1.0, 0.9, 0.5, 42);
"""

SHOT2 = "setCamera(0, 1.5, 8, 0, 1.5, -13, 40);"

_FORBIDDEN = ("右前", "右后", "左前", "左后", "正右", "正左", "正前", "正后")


def test_plate_item_type_does_not_reuse_location_or_first_frame():
    assert ItemType.STORYBOARD_SCENE_PLATE_GRID == 9
    assert 9 in ItemType.GRID_MAP
    assert ItemType.GRID_MAP[9]["base_type"] is None


def test_first_cell_hides_door_and_actor_and_held_wand():
    text = describe_plate_cell(SHOT1, cell_index=0)
    assert text is not None
    assert "左上格" in text
    assert "不要人物" in text
    assert "不要蓝色人台" in text
    assert "礼堂橡木门" in text
    assert "机位背后" in text
    assert "顺着视线" in text
    assert "南瓜灯" in text
    assert "埃文" not in text
    assert "魔杖" not in text
    assert "0x" not in text
    for word in _FORBIDDEN:
        assert word not in text
    assert "不要照抄参考图的机位" in text


def test_second_cell_uses_its_own_camera_not_the_first():
    prompts = build_plate_cell_prompts([SHOT1, SHOT2])
    assert len(prompts) == 2
    assert "右上格" in prompts[1]
    assert "礼堂橡木门" in prompts[1]
    assert "机位背后" not in prompts[1]
    # 第一镜近处是右侧石墙在画面左边，左侧石墙在画面右边。第二镜对调。
    assert "近处的「右侧石墙」在画面左侧" in prompts[0]
    assert "「左侧石墙」在画面右侧" in prompts[0]
    assert "「左侧石墙」在画面左侧" in prompts[1]
    assert "「右侧石墙」在画面右侧" in prompts[1]


def test_missing_camera_is_rejected():
    try:
        build_plate_cell_prompts(["startScene('走廊');"])
    except ValueError as exc:
        assert "setCamera" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_drop_location_keeps_character():
    items = drop_location_reference_items([
        {"type": "角色", "name": "埃文", "url": "/upload/c.png"},
        {"type": "场景", "name": "走廊", "url": "/upload/location/pic/hall.png"},
        {"type": "道具", "name": "南瓜灯", "url": "/upload/p.png", "source_type": "prop"},
    ])
    assert [item["type"] for item in items] == ["角色", "道具"]
    assert scene_plate_url({"scene_background_plate": {"url": "/upload/a.png"}}) == "/upload/a.png"
    assert scene_plate_url({}) == ""


def test_reference_role_locks_material_only():
    assert "机位" in PLATE_REFERENCE_ROLE
    assert "石墙" in PLATE_REFERENCE_ROLE


def test_write_plate_keeps_three_scene_code(monkeypatch):
    saved = {}
    scene = StoryboardScene(
        id=322,
        prompt_json=json.dumps({
            "three_scene_code": "setCamera(1, 1, 1, 0, 1, 0, 40);",
            "scene_desc": "走廊",
        }, ensure_ascii=False),
    )

    monkeypatch.setattr(
        "services.storyboard_spatial.scene_plate_store.StoryboardSceneModel.get_by_id",
        staticmethod(lambda scene_id: scene if int(scene_id) == 322 else None),
    )

    def _update(record_id, **kwargs):
        saved["id"] = record_id
        saved["prompt"] = kwargs["prompt_json"]
        return 1

    monkeypatch.setattr(
        "services.storyboard_spatial.scene_plate_store.StoryboardSceneModel.update",
        staticmethod(_update),
    )
    written = write_scene_background_plates(
        [{"scene_id": 322, "url": "http://localhost:13003/upload/storyboard/scene_plate/a.png", "grid_index": 0}],
        grid_task_id=77,
    )
    assert written[0]["url"] == "/upload/storyboard/scene_plate/a.png"
    assert saved["id"] == 322
    assert saved["prompt"]["three_scene_code"].startswith("setCamera")
    assert saved["prompt"]["scene_desc"] == "走廊"
    assert saved["prompt"]["scene_background_plate"]["grid_task_id"] == 77


def test_generate_image_uses_plate_without_photo_or_three_still(monkeypatch):
    import services.storyboard_agent_cli_service as cli_mod

    svc = StoryboardAgentCliService.__new__(StoryboardAgentCliService)
    prompt_json = {
        "three_scene_code": "startScene('x');",
        "three_shot_ref_image": "upload/marketing/pic/storyboard/three_118.png",
        "scene_background_plate": {"url": "/upload/storyboard/scene_plate/cell.png"},
    }
    base_items = [
        {"type": "角色", "name": "埃文", "url": "http://x/evan.png"},
        {"type": "场景", "name": "走廊", "url": "http://x/hall.png"},
    ]
    captured = {}

    def fake_scene_context(self, scene_id, user_id=None):
        return {
            "storyboard": {"world_id": 5, "workflow_ratio": "16:9", "style": "", "composition_preference": ""},
            "image_prompt": "走廊里的人",
            "prompt_json": prompt_json,
            "reference_image_items": [dict(item) for item in base_items],
        }

    monkeypatch.setattr(cli_mod.StoryboardAgentCliService, "scene_context", fake_scene_context)
    monkeypatch.setattr(
        cli_mod.StoryboardAgentCliService, "_check_location_grid_readiness",
        lambda self, ctx, sequence_mode=None, force_bypass=False: None,
    )
    monkeypatch.setattr(cli_mod, "_build_cli_generation_snapshots", lambda *a, **k: {})

    class FakeSubmitter:
        def image_edit(self, **kwargs):
            captured["image_url"] = kwargs.get("image_url")
            captured["prompt"] = kwargs.get("prompt")
            return {"project_ids": [900], "asset_ids": [901], "selected_asset_id": None}

    svc.submitter = FakeSubmitter()
    monkeypatch.setattr(svc, "_finalize_submission", lambda **kw: {"success": True})
    svc.generate_image(322, 1, auth_token="t", mode="image_edit", asset_type="first_frame")
    urls = (captured["image_url"] or "").split(",")
    assert "scene_plate/cell.png" in urls[0]
    assert urls[1] == "http://x/evan.png"
    assert "hall.png" not in captured["image_url"]
    assert "three_118" not in captured["image_url"]
    assert "图1是场景底图" in (captured["prompt"] or "")
    assert "3D空间构图" not in (captured["prompt"] or "")
