"""空镜底图文案和写回。分镜出图保留场景库照片和 3D 截图，不读已存空镜。"""
import json

from config.constant import SpatialPromptConstants
from model.storyboard_scene import StoryboardScene
from services.storyboard_reference_prompt_service import hash_three_scene_code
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

import pytest


@pytest.fixture(autouse=True)
def _register_enterprise_spatial_provider(monkeypatch):
    """商业链路用例统一注册真实 Provider 并放行许可证 gate（本地无许可证）。"""
    import enterprise.services.license.runtime as license_runtime_module

    monkeypatch.setattr(license_runtime_module, "require_commercial_license", lambda: None)
    from services.storyboard_spatial.commercial_provider import (
        EnterpriseStoryboardSpatialProvider,
    )
    from services.storyboard_spatial import provider as spatial_provider_module

    monkeypatch.setattr(
        spatial_provider_module, "_provider", EnterpriseStoryboardSpatialProvider()
    )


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


def test_generate_image_keeps_scene_photo_and_three_still(monkeypatch):
    import services.storyboard_agent_cli_service as cli_mod

    svc = StoryboardAgentCliService.__new__(StoryboardAgentCliService)
    prompt_json = {
        "three_scene_code": "startScene('x');",
        "three_shot_ref_image": "upload/marketing/pic/storyboard/three_118.png",
        "three_shot_ref_capture_ver": SpatialPromptConstants.THREE_SHOT_CAPTURE_VER,
        "three_shot_ref_code_hash": hash_three_scene_code("startScene('x');"),
        "three_shot_ref_actor_color_hash": "map-hash-test",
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
    assert "three_118" in urls[0]
    assert "hall.png" in captured["image_url"]
    assert "evan.png" in captured["image_url"]
    assert "scene_plate/cell.png" not in captured["image_url"]
    assert "图1是3D空间构图" in (captured["prompt"] or "")
    assert "场景底图" not in (captured["prompt"] or "")


# ==================== 对面图镜机位隔离注入（路线A，2026-11-21 拍板） ====================

import services.storyboard_agent_cli_service as cli_mod

ISO_WORLD = (
    "startScene('保安更衣室');\n"
    "makeStage('地面', 4.2, 6.0, 0, 0, {h: 0.1});\n"
    "makeStage('洗手台', 0.5, 0.9, 1.75, 1.6, {h: 0.9});\n"
    "makeStage('更衣柜', 0.7, 4.0, -1.75, -0.2, {h: 2.2});\n"
)
ISO_CODE = ISO_WORLD + "setCamera(1.87, 1.5, 1.5, 0, 1.2, -3, 50);"
PLATE_ENTRY = {
    "url": "/upload/location/plate/plate_iso.png",
    "label": "对面",
    "ratio": "9:16",
    "source": "scene_plate_t2i",
}
ISO_CAMERA_SNAPSHOT = {
    "eye": {"x": 1.87, "y": 1.5, "z": 1.5},
    "target": {"x": 0.0, "y": 1.2, "z": -3.0},
    "fov": 50.0,
}


def _iso_prompt_json():
    return {
        "three_scene_code": ISO_CODE,
        "scene_desc": "更衣室内长凳、排开的更衣柜与洗手台依次退入景深。",
        "three_shot_ref_image": "upload/marketing/pic/storyboard/three_805.png",
        "three_shot_ref_capture_ver": SpatialPromptConstants.THREE_SHOT_CAPTURE_VER,
        "three_shot_ref_code_hash": hash_three_scene_code(ISO_CODE),
        "three_shot_ref_actor_color_hash": "map-hash-test",
        "shot_top_view_image": {
            "url": "/upload/storyboard/topview/shot805.png",
            "camera": ISO_CAMERA_SNAPSHOT,
            "capture_ver": SpatialPromptConstants.TOPVIEW_VER,
            "generated_at": "2026-11-21T00:00:00Z",
        },
        "scene_plate": {"url": "/upload/location/plate/plate_iso.png", "ratio": "9:16"},
    }


def _iso_location():
    return {
        "id": 10,
        "name": "保安更衣室",
        "reference_yaw": 180,  # 罗盘方位角口径（朝 +Z）；本镜 ISO 机位方位角≈337°，偏角≈157°
        "reference_images": [PLATE_ENTRY],
        "three_scene_code": ISO_WORLD,
    }


def _run_iso_generate(monkeypatch, *, prompt_json, location, plate_enabled=False, **extra):
    """跑一次 generate_image 并抓取提交参数。

    plate_enabled 默认 False：2026-12-07 起对面图注入默认停用
    （SCENE_PLATE_INJECTION_ENABLED=False），置 True 即覆盖「回滚路径」。
    """
    from config.constant import StoryboardFeatureFlags
    monkeypatch.setattr(
        StoryboardFeatureFlags, "SCENE_PLATE_INJECTION_ENABLED", plate_enabled
    )
    svc = StoryboardAgentCliService.__new__(StoryboardAgentCliService)
    # 模拟真实 scene_context 产出（_collect_reference_image_items 已把场景项
    # 替换为对面图并挂图例——generate_image 只负责注入序重排）
    base_items = [
        {"type": "角色", "name": "李卫国", "url": "http://x/li.png"},
        {
            "type": "场景", "name": "保安更衣室",
            "url": "/upload/location/plate/plate_iso.png",
            "source_type": "location",
            "variant_label": "同场景对面视角空场景图",
        },
    ]

    def fake_scene_context(self, scene_id, user_id=None):
        return {
            "storyboard": {"world_id": 5, "workflow_ratio": "9:16", "style": "", "composition_preference": ""},
            "image_prompt": "更衣室门口",
            "prompt_json": prompt_json,
            "reference_image_items": [dict(item) for item in base_items],
            "location": location,
        }

    captured = {}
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
    monkeypatch.setattr(
        svc, "_finalize_submission", lambda **kw: {"success": True, "project_ids": [900]},
    )
    stamped = {}
    monkeypatch.setattr(
        cli_mod.StoryboardAgentCliService, "_stamp_plate_isolation_meta",
        lambda self, pids, entities, meta: stamped.update(
            {"pids": list(pids), "entities": list(entities), "meta": dict(meta)}
        ),
    )
    svc.generate_image(805, 1, auth_token="t", mode="image_edit", asset_type="first_frame", **extra)
    return captured, stamped


def test_generate_image_injects_topview_without_plate(monkeypatch):
    """2026-12-07 默认口径：鸟瞰全镜必传，对面图与机位隔离指令段停用。"""
    captured, stamped = _run_iso_generate(
        monkeypatch, prompt_json=_iso_prompt_json(), location=_iso_location(),
    )
    urls = (captured["image_url"] or "").split(",")
    # 注入序 = [3D构图截图, 鸟瞰, 角色, 场景]（场景顶视图未就绪 → 场景项留原位）
    assert "three_805" in urls[0]
    assert "shot805" in urls[1]
    assert "li.png" in urls[2]
    prompt = captured["prompt"] or ""
    assert "图1是3D空间构图" in prompt
    assert "图2是3D俯视鸟瞰" in prompt
    # 鸟瞰说明段常驻（绿点语义原先靠隔离指令段传达，对面图停用后改由它承担）
    assert "3D俯视鸟瞰图使用说明" in prompt
    assert "绿色圆点标出本镜机位所在位置" in prompt
    # 对面图停用：不出隔离指令段、不盖自检元数据
    assert "【机位归属" not in prompt
    assert stamped == {}


def test_generate_image_plate_injects_topview_and_isolation(monkeypatch):
    """回滚路径（SCENE_PLATE_INJECTION_ENABLED=True）：对面图 + 隔离指令段仍可用。"""
    captured, stamped = _run_iso_generate(
        monkeypatch, prompt_json=_iso_prompt_json(), location=_iso_location(),
        plate_enabled=True,
    )
    urls = (captured["image_url"] or "").split(",")
    # 注入序 = [3D构图截图, 鸟瞰, 对面图, 角色]（G2' 实验验证序，对面图提到角色之前）
    assert "three_805" in urls[0]
    assert "shot805" in urls[1]
    assert "plate_iso" in urls[2]
    assert "li.png" in urls[3]
    prompt = captured["prompt"] or ""
    # 图例与隔离指令图号联动：图1构图 / 图2鸟瞰 / 图3写实
    assert "图1是3D空间构图" in prompt
    assert "图2是3D俯视鸟瞰" in prompt
    assert "图3是场景" in prompt
    assert "【机位归属" in prompt
    assert "图2（俯视鸟瞰示意图）" in prompt
    assert "图3（写实空场景参考图）" in prompt
    assert "不得出现洗手台" in prompt
    # 2026-12-07：分镜级鸟瞰只画绿标，隔离指令不再提蓝/红标记
    assert "蓝色/红色标记" not in prompt
    # 提交时盖自检元数据（点名清单 + attempt）
    assert stamped["pids"] == [900]
    assert stamped["entities"][0] == "洗手台"
    assert stamped["meta"]["attempt"] == 1


def test_generate_image_skips_topview_when_snapshot_missing(monkeypatch):
    """鸟瞰必传的前提是快照存在：前端渲染失败/机位过期时 fail-open 跳过，不误导模型。"""
    prompt_json = _iso_prompt_json()
    prompt_json.pop("shot_top_view_image")
    captured, stamped = _run_iso_generate(
        monkeypatch, prompt_json=prompt_json, location=_iso_location(),
        plate_enabled=True,
    )
    urls = (captured["image_url"] or "").split(",")
    # 无鸟瞰 → [构图, 对面图, 角色]，隔离指令去鸟瞰图号引用
    assert "shot805" not in captured["image_url"]
    assert "plate_iso" in urls[1]
    assert "俯视鸟瞰示意图" not in (captured["prompt"] or "")
    assert "3D俯视鸟瞰图使用说明" not in (captured["prompt"] or "")
    assert "【机位归属" in (captured["prompt"] or "")


def test_generate_image_suppress_scene_plate_downgrade(monkeypatch):
    # VL 自检降级路径：suppress_scene_plate=True → 写实场景图整项不传
    # （含默认照片与对面图），也不注入隔离指令。
    # 2026-12-07 起鸟瞰独立于 scene_plate，降级路径**仍然注入鸟瞰**。
    captured, stamped = _run_iso_generate(
        monkeypatch, prompt_json=_iso_prompt_json(), location=_iso_location(),
        suppress_scene_plate=True,
    )
    urls = (captured["image_url"] or "").split(",")
    assert "plate_iso" not in captured["image_url"]
    assert "room.png" not in captured["image_url"]
    assert "shot805" in captured["image_url"]
    assert "li.png" in captured["image_url"]
    assert "【机位归属" not in (captured["prompt"] or "")
    assert stamped == {}
