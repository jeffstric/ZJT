"""效果模式首帧按镜分流 + 3D 截图参考图注入测试。

覆盖：_collect_three_scene_ids（有/无 3D/混合/prompt_json 字符串形态）、
process_job(skip_scene_ids=...) 提交范围排除、_three_shot_ref_item
（有代码+有截图 / 缺一返回 None / URL 公网化）、scene_context 注入首位。
背景：2026-11-03 E2 实验证实宫格拼图构图服从度衰减，带 3D 空间的镜
必须单镜直出并以 3D 截图为构图参考。
"""
from pathlib import Path
import importlib.util
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from services.storyboard_agent_cli_service import StoryboardAgentCliService


import pytest

from config.constant import SpatialPromptConstants
from services.storyboard_reference_prompt_service import hash_three_scene_code


# 3D 构图指令已迁 enterprise 包：CI/社区检出没有商业包时整文件干净跳过
# （CI 的 unittest runner 对 pytest 风格用例只做导入检查，模块级导入失败
# 会被记成 loader ERROR——2026-12-07 CI 事故）。
_HAS_ENTERPRISE_SPATIAL = (
    importlib.util.find_spec("enterprise") is not None
    and importlib.util.find_spec("services.storyboard_spatial") is not None
)
if _HAS_ENTERPRISE_SPATIAL:
    from services.storyboard_spatial.three_composition import build_directive_for_scene

pytestmark = pytest.mark.skipif(
    not _HAS_ENTERPRISE_SPATIAL,
    reason="效果模式首帧 3D 分流依赖商业包（enterprise），社区检出跳过",
)


@pytest.fixture(autouse=True)
def _register_enterprise_spatial_provider(monkeypatch):
    """3D 商业实现已迁 enterprise 包：本文件经主仓编排层触发商业链路，
    统一注册真实 Provider 并放行许可证 gate（本地无许可证）。"""
    import enterprise.services.license.runtime as license_runtime_module

    monkeypatch.setattr(license_runtime_module, "require_commercial_license", lambda: None)
    monkeypatch.setattr(license_runtime_module, "is_commercial_license_allowed", lambda: True)
    from services.storyboard_spatial.commercial_provider import (
        EnterpriseStoryboardSpatialProvider,
    )
    from services.storyboard_spatial import provider as spatial_provider_module

    monkeypatch.setattr(
        spatial_provider_module, "_provider", EnterpriseStoryboardSpatialProvider()
    )


def _service():
    return StoryboardAgentCliService.__new__(StoryboardAgentCliService)


# ---- _collect_three_scene_ids ----

def test_collect_three_scene_ids_mixed(monkeypatch, tmp_path):
    import json as _json
    from model.storyboard_scene import StoryboardSceneModel

    scenes = [
        {"id": 1, "prompt_json": _json.dumps({"three_scene_code": "startScene('a');"}, ensure_ascii=False)},
        {"id": 2, "prompt_json": _json.dumps({"scene_desc": "无 3D"}, ensure_ascii=False)},
        {"id": 3, "prompt_json": {"three_scene_code": "moveActor('x', 1, 2);"}},  # dict 形态
        {"id": 4, "prompt_json": ""},  # 空
    ]
    monkeypatch.setattr(
        StoryboardSceneModel, "list_by_storyboard",
        staticmethod(lambda sid: scenes),
    )
    svc = _service()
    assert svc._collect_three_scene_ids({"storyboard_id": 4}) == {1, 3}


def test_collect_three_scene_ids_empty_storyboard(monkeypatch):
    from model.storyboard_scene import StoryboardSceneModel

    monkeypatch.setattr(StoryboardSceneModel, "list_by_storyboard", staticmethod(lambda sid: []))
    svc = _service()
    assert svc._collect_three_scene_ids({"storyboard_id": 4}) == set()
    assert svc._collect_three_scene_ids({}) == set()


# ---- process_job skip 参数 ----

def test_process_job_skip_scene_ids_excludes_items(monkeypatch):
    """skip 集合内的 scene 的 item 不被宫格提交（run 分支 group_items 过滤），
    但孤儿清理仍看到全量（decide 幕状态机完整性由专门测试覆盖）。"""
    import services.storyboard_first_frame_grid_service as grid_mod

    captured = {}

    class FakeStrategy:
        def decide(self, scenes, items):
            captured["item_scene_ids"] = [int(i["scene_id"]) for i in items]
            decision = grid_mod.QualitySequenceDecision(action="done") if hasattr(
                grid_mod, "QualitySequenceDecision"
            ) else None
            # decide 返回对象在 community 门面下来自 enterprise；这里直接用简单类型替代
            class _D:
                action = "done"
                waiting_items = ()
                previous_reference = None
                next_reference = None
                group_items = ()
                failure_items = ()
                reason = ""
                group_key = ""
            return _D()

    monkeypatch.setattr(grid_mod, "get_storyboard_quality_sequence_strategy", lambda: FakeStrategy())
    monkeypatch.setattr(grid_mod.StoryboardModel, "get_by_id", staticmethod(lambda sid: {"id": sid, "world_id": 1}))
    scenes = [{"id": 10}, {"id": 11}, {"id": 12}]
    monkeypatch.setattr(grid_mod.StoryboardSceneModel, "list_by_storyboard", staticmethod(lambda sid: scenes))

    items = [
        {"id": 1, "scene_id": 10, "status": 1},
        {"id": 2, "scene_id": 11, "status": 1},
        {"id": 3, "scene_id": 12, "status": 1},
    ]
    monkeypatch.setattr(
        grid_mod.StoryboardImageBatchItemModel, "list_by_job",
        staticmethod(lambda job_id: [dict(i) for i in items]),
    )
    orphan_calls = []
    monkeypatch.setattr(
        grid_mod.StoryboardFirstFrameGridService, "_fail_orphan_pending_items",
        lambda self, job_id, its, sids: orphan_calls.extend(int(i["scene_id"]) for i in its),
    )
    monkeypatch.setattr(
        grid_mod.StoryboardFirstFrameGridService, "_counts_updater", None, raising=False,
    )

    svc = grid_mod.StoryboardFirstFrameGridService()
    result = svc.process_job({"id": 9, "storyboard_id": 4}, skip_scene_ids={11})
    # decide 仍看到全量（幕状态机完整）
    assert captured["item_scene_ids"] == [10, 11, 12]
    assert orphan_calls == [10, 11, 12]
    assert result == {"submitted_count": 0, "updated_counts": False}


# ---- _three_shot_ref_item ----

def _fresh_three_shot_prompt(code, url="upload/marketing/pic/storyboard/abc.png"):
    return {
        "three_scene_code": code,
        "three_shot_ref_image": url,
        "three_shot_ref_capture_ver": SpatialPromptConstants.THREE_SHOT_CAPTURE_VER,
        "three_shot_ref_code_hash": hash_three_scene_code(code),
        "three_shot_ref_actor_color_hash": "map-h1",
    }


def test_three_shot_ref_item_full():
    svc = _service()
    item = svc._three_shot_ref_item(_fresh_three_shot_prompt("startScene('走廊');"))
    assert item is not None
    assert item["source_type"] == "three_shot"
    assert item["type"] == "3D空间构图"
    # host 可用时为绝对 URL；config 不可用时回退 /upload 相对路径（下游再公网化）
    assert item["url"].startswith(("http", "/upload"))


def test_three_shot_ref_item_missing_pieces():
    svc = _service()
    assert svc._three_shot_ref_item({"three_scene_code": "startScene('a');"}) is None           # 无截图
    assert svc._three_shot_ref_item({"three_shot_ref_image": "upload/x.png"}) is None           # 无 3D 代码
    assert svc._three_shot_ref_item({}) is None
    assert svc._three_shot_ref_item(None) is None


def test_three_shot_ref_item_url_passthrough_http():
    svc = _service()
    item = svc._three_shot_ref_item(
        _fresh_three_shot_prompt("startScene('a');", "http://localhost:13003/upload/x.png"),
    )
    assert item["url"] == "http://localhost:13003/upload/x.png"


def test_three_shot_ref_item_rejects_stale_capture_ver_and_color_hash():
    svc = _service()
    base = _fresh_three_shot_prompt("startScene('a');")
    assert svc._three_shot_ref_item(base, actor_colors_hash="map-h1") is not None
    # 旧 capture_ver / 非整型版本 / 旧配色表 hash / 缺配色表 hash 一律拒用
    for patch in (
        {"three_shot_ref_capture_ver": base["three_shot_ref_capture_ver"] - 1},
        {"three_shot_ref_capture_ver": True},
        {"three_shot_ref_code_hash": "h-wrong"},
        {"three_shot_ref_actor_color_hash": "old-map-hash"},
        {"three_shot_ref_actor_color_hash": ""},
    ):
        assert svc._three_shot_ref_item({**base, **patch}, actor_colors_hash="map-h1") is None


# ---- scene_context 注入首位 ----

def test_scene_context_does_not_leak_three_ref_to_video(monkeypatch):
    """scene_context 是图片/视频共享上下文：3D 参考图只允许在图片链路
    （generate_image）注入——这里断言共享上下文不含 three_shot item，
    防止 3D 人偶截图混进视频 multi_reference 参考图（污染成片）。"""
    from services.storyboard_agent_cli_service import StoryboardAgentCliService as Svc

    scene = {
        "id": 118,
        "title": "分镜14",
        "prompt_json": {
            "scene_desc": "中景两人",
            "perspective": "平视 / 中景",
            "three_scene_code": "startScene('x'); setCamera(0,1,3,0,1,0,50);",
            "three_shot_ref_image": "upload/marketing/pic/storyboard/three_118.png",
        },
        "video_prompt": "",
        "video_config_json": {},
        "image_status": 2,
    }
    storyboard = {"id": 4, "world_id": 5, "style": ""}
    svc = _service()
    monkeypatch.setattr(Svc, "_load_scene_pair", lambda self, sid, user_id=None: (scene, storyboard))
    monkeypatch.setattr(Svc, "_resolve_prompt_characters_ex", lambda self, pj, wid, scene=None, video_prompt="": ([], []))
    monkeypatch.setattr(Svc, "_merge_named_items", staticmethod(lambda a, b: []))
    monkeypatch.setattr(Svc, "_resolve_location", lambda self, pj: {})
    monkeypatch.setattr(Svc, "_resolve_props", lambda self, pj, wid, scene=None: [])
    monkeypatch.setattr(Svc, "_selected_assets", lambda self, s: {})
    from model.storyboard_scene import StoryboardSceneModel
    monkeypatch.setattr(
        StoryboardSceneModel, "list_by_storyboard", staticmethod(lambda sid: []),
    )
    monkeypatch.setattr(
        Svc, "_collect_reference_image_items",
        lambda self, pj, vp, chars, loc, props, world_id=None: [
            {"type": "角色", "name": "哈利", "url": "http://x/harry.png"},
        ],
    )
    monkeypatch.setattr(
        "services.storyboard_agent_cli_service.StoryboardDialogueModel",
        type("FakeDM", (), {"list_by_scene": staticmethod(lambda sid: [])}),
        raising=False,
    )
    ctx = Svc().scene_context(118)
    items = ctx["reference_image_items"]
    assert all(i.get("source_type") != "three_shot" for i in items)
    assert items == [{"type": "角色", "name": "哈利", "url": "http://x/harry.png"}]


def test_scene_context_directive_uses_stored_camera(monkeypatch):
    """生图构图指令的机位距离 = 落库 setCamera，守卫会改写的机位也不重摆。

    generate_image 的 prompt 头部就是 scene_context 的 image_prompt。
    """
    import math
    from services.storyboard_agent_cli_service import StoryboardAgentCliService as Svc
    from services.storyboard_spatial.three_framing import parse_three_code
    from services.storyboard_spatial.three_framing_repair import repair_framing_sequence

    code = (
        "startScene('走廊');\n"
        "makeActor('德拉科莉亚·马尔福', 0, 0, {facing: 0, pose: 1});\n"
        "setCamera(0.55, 1.62, 0.95, 0, 1.66, 0, 30);"
    )
    scene = {
        "id": 390,
        "sort_order": 1,
        "title": "分镜14",
        "prompt_json": {
            "scene_desc": "近景，画面左侧【【德拉科莉亚·马尔福】】看向镜头。",
            "perspective": "近景",
            "three_scene_code": code,
        },
        "video_prompt": "",
        "video_config_json": {},
        "image_status": 2,
    }
    storyboard = {
        "id": 4,
        "world_id": 5,
        "style": "",
        "workflow_ratio": "9:16",
    }
    svc = _service()
    monkeypatch.setattr(Svc, "_load_scene_pair", lambda self, sid, user_id=None: (scene, storyboard))
    monkeypatch.setattr(Svc, "_resolve_prompt_characters_ex", lambda self, pj, wid, scene=None, video_prompt="": ([], []))
    monkeypatch.setattr(Svc, "_merge_named_items", staticmethod(lambda a, b: []))
    monkeypatch.setattr(Svc, "_resolve_location", lambda self, pj: {})
    monkeypatch.setattr(Svc, "_resolve_props", lambda self, pj, wid, scene=None: [])
    monkeypatch.setattr(Svc, "_selected_assets", lambda self, s: {})
    from model.storyboard_scene import StoryboardSceneModel
    monkeypatch.setattr(
        StoryboardSceneModel, "list_by_storyboard", staticmethod(lambda sid: []),
    )
    monkeypatch.setattr(
        Svc, "_collect_reference_image_items",
        lambda self, pj, vp, chars, loc, props, world_id=None: [],
    )
    monkeypatch.setattr(
        "services.storyboard_agent_cli_service.StoryboardDialogueModel",
        type("FakeDM", (), {"list_by_scene": staticmethod(lambda sid: [])}),
        raising=False,
    )

    framing = repair_framing_sequence(
        [{
            "code": code,
            "shot_type": "近景",
            "in_frame_names": ["德拉科莉亚·马尔福"],
            "shot_ref": "390",
        }],
        aspect=9.0 / 16.0,
    )
    assert framing[0]["changed"] is True

    def _dist_text(scene_code):
        cam = parse_three_code(scene_code)["camera"]
        dist = math.dist(tuple(cam["eye"]), tuple(cam["target"]))
        return f"机位距焦点约 {dist:.1f} 米"

    stored_text = _dist_text(code)
    repaired_text = _dist_text(framing[0]["code"])
    assert stored_text != repaired_text

    ctx = Svc().scene_context(390)
    assert stored_text in ctx["image_prompt"]
    assert repaired_text not in ctx["image_prompt"]
    # 构图指令原文随上下文返回：调用方传了 prompt 时由 generate_image 用它补齐
    assert (ctx["composition_directive"] or "").startswith("【构图指令")
    assert stored_text in ctx["composition_directive"]


def test_generate_image_puts_three_capture_first(monkeypatch):
    """3D 机位截图插到生图参考图首位，并写入图例。共享 scene_context 仍不含它。"""
    import services.storyboard_agent_cli_service as cli_mod

    svc = StoryboardAgentCliService.__new__(StoryboardAgentCliService)
    prompt_json = _fresh_three_shot_prompt(
        "startScene('x');", "upload/marketing/pic/storyboard/three_118.png",
    )
    base_items = [{"type": "角色", "name": "哈利", "url": "http://x/harry.png"}]
    captured = {}

    def fake_scene_context(self, scene_id, user_id=None):
        return {
            "storyboard": {"world_id": 5, "workflow_ratio": "9:16", "style": ""},
            "image_prompt": "中景两人",
            "prompt_json": prompt_json,
            "reference_image_items": [dict(i) for i in base_items],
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
    svc.generate_image(118, 1, auth_token="t", mode="image_edit", asset_type="first_frame")
    urls = (captured["image_url"] or "").split(",")
    assert "three_118.png" in urls[0], urls
    assert urls[1] == "http://x/harry.png"
    assert "图1是3D空间构图：本镜机位视角" in (captured["prompt"] or "")
    # 2026-12-08 精简：图1 说明里与构图指令/优先级重复的三句已删，
    # 这里改为断言它们确实不再出现（防止回退）。
    assert "成图的左右以这张图为准" not in (captured["prompt"] or "")
    assert "不改走廊朝向" not in (captured["prompt"] or "")


def test_generate_image_prepends_directive_to_caller_prompt(monkeypatch):
    """调用方传了 prompt（UI 直填 / Agent 命令 / 宫格回退）时构图指令仍必须在最前。

    真机 2026-12-10 故事板144分镜3：UI 直填生图用前端拼的提示词覆盖了后端现拼的
    image_prompt，构图指令整份丢失，成图左右与 3D 机位相反。
    """
    import services.storyboard_agent_cli_service as cli_mod

    svc = StoryboardAgentCliService.__new__(StoryboardAgentCliService)
    directive = (
        "【构图指令（以 3D 空间的机位和站位为准）】夏朋捷太太位于画面中偏右、"
        "爱莉丝·夏朋捷位于画面中偏左。"
    )
    captured = {}

    def fake_scene_context(self, scene_id, user_id=None):
        return {
            "storyboard": {"world_id": 5, "workflow_ratio": "16:9", "style": ""},
            "image_prompt": f"{directive}\n分镜3\n中景两人",
            "composition_directive": directive,
            "prompt_json": {},
            "reference_image_items": [],
        }

    monkeypatch.setattr(cli_mod.StoryboardAgentCliService, "scene_context", fake_scene_context)
    monkeypatch.setattr(
        cli_mod.StoryboardAgentCliService, "_check_location_grid_readiness",
        lambda self, ctx, sequence_mode=None, force_bypass=False: None,
    )
    monkeypatch.setattr(cli_mod, "_build_cli_generation_snapshots", lambda *a, **k: {})

    class FakeSubmitter:
        def text_to_image(self, **kwargs):
            captured["prompt"] = kwargs.get("prompt")
            return {"project_ids": [900], "asset_ids": [901], "selected_asset_id": None}

    svc.submitter = FakeSubmitter()
    monkeypatch.setattr(svc, "_finalize_submission", lambda **kw: {"success": True})

    caller_prompt = (
        "平视 / 中景，中景：【【夏朋捷太太】】坐扶手沙发左座；"
        "【【爱莉丝.夏朋捷】】坐右座。"
    )
    svc.generate_image(
        118, 1, auth_token="t", mode="text_to_image",
        asset_type="first_frame", prompt=caller_prompt,
    )

    submitted = captured["prompt"] or ""
    assert submitted.startswith(directive)
    assert caller_prompt in submitted
    assert submitted.count("【构图指令") == 1


def test_generate_image_without_caller_prompt_keeps_image_prompt(monkeypatch):
    """不传 prompt（批量补图 / Agent 命令缺省）时仍用含构图指令的 image_prompt。"""
    import services.storyboard_agent_cli_service as cli_mod

    svc = StoryboardAgentCliService.__new__(StoryboardAgentCliService)
    image_prompt = "【构图指令（以 3D 空间的机位和站位为准）】夏朋捷太太位于画面中偏右。\n分镜3\n中景两人"
    captured = {}

    def fake_scene_context(self, scene_id, user_id=None):
        return {
            "storyboard": {"world_id": 5, "workflow_ratio": "16:9", "style": ""},
            "image_prompt": image_prompt,
            "composition_directive": image_prompt.splitlines()[0],
            "prompt_json": {},
            "reference_image_items": [],
        }

    monkeypatch.setattr(cli_mod.StoryboardAgentCliService, "scene_context", fake_scene_context)
    monkeypatch.setattr(
        cli_mod.StoryboardAgentCliService, "_check_location_grid_readiness",
        lambda self, ctx, sequence_mode=None, force_bypass=False: None,
    )
    monkeypatch.setattr(cli_mod, "_build_cli_generation_snapshots", lambda *a, **k: {})

    class FakeSubmitter:
        def text_to_image(self, **kwargs):
            captured["prompt"] = kwargs.get("prompt")
            return {"project_ids": [900], "asset_ids": [901], "selected_asset_id": None}

    svc.submitter = FakeSubmitter()
    monkeypatch.setattr(svc, "_finalize_submission", lambda **kw: {"success": True})

    svc.generate_image(118, 1, auth_token="t", mode="text_to_image", asset_type="first_frame")

    submitted = captured["prompt"] or ""
    assert submitted.startswith("【构图指令")
    assert "中景两人" in submitted
    assert submitted.count("【构图指令") == 1


def test_build_composition_directive_real_chain():
    """文字构图指令按落库 setCamera 出距离（105 startScene + 106 setCamera）。

    「机位距焦点约 1.7 米」来自 setCamera(0.92, 0.75, 1.18, 0, 1.58, 0, 35)，
    不是取景守卫重摆后的距离。
    """
    chain = (
        "startScene('霍格沃茨礼堂外长走廊');" + "\n"
        "makeActor('哈利·波特', 0, 0, {facing: 160});" + "\n"
        "makeProp('南瓜灯', 0.1, 0.1);" + "\n"
        "makeProp('魔杖', 0.12, 0.1);" + "\n"
        "setCamera(1.4, 1.1, 1.8, 0, 0.6, 0, 45);"
    )
    scene = "setCamera(0.92, 0.75, 1.18, 0, 1.58, 0, 35);"
    directive, actors, camera = build_directive_for_scene(scene, [chain])
    assert directive is not None
    assert "构图指令" in directive
    assert "机位距焦点约 1.7 米" in directive
    assert "画面左右与人物距机位的远近都以这些数字为准" in directive
    assert "哈利·波特位于画面" in directive
    assert "南瓜灯位于画面" in directive
    assert "魔杖位于画面" in directive
    for word in (
        "大特写", "特写", "近景", "中景", "全景", "远景", "手中", "身旁",
        "构图中心", "脸与身体", "必须以人物",
        "右后", "左后", "右前", "左前", "正前", "正后", "正左", "正右",
    ):
        assert word not in directive
    assert actors == {"哈利·波特": (0.0, 0.0)}
    assert camera["fov"] == 35

def test_process_job_strategy_sees_skipped_items(monkeypatch):
    """skip 镜的 item 必须仍进入幕状态机 decide：3D 镜 RUNNING 时，
    下一幕必须 wait（等单镜完成提供 previous_reference），不得提前推进。"""
    import services.storyboard_first_frame_grid_service as grid_mod

    captured = {}

    class _D:
        action = "done"
        waiting_items = ()
        previous_reference = None
        next_reference = None
        group_items = ()
        failure_items = ()
        reason = ""
        group_key = ""

    class FakeStrategy:
        def decide(self, scenes, items):
            captured["decide_scene_ids"] = [int(i["scene_id"]) for i in items]
            return _D()

    monkeypatch.setattr(grid_mod, "get_storyboard_quality_sequence_strategy", lambda: FakeStrategy())
    monkeypatch.setattr(grid_mod.StoryboardModel, "get_by_id", staticmethod(lambda sid: {"id": sid, "world_id": 1}))
    scenes = [{"id": 10}, {"id": 11}]
    monkeypatch.setattr(grid_mod.StoryboardSceneModel, "list_by_storyboard", staticmethod(lambda sid: scenes))
    items = [
        {"id": 1, "scene_id": 10, "status": 1},   # 3D 镜 RUNNING
        {"id": 2, "scene_id": 11, "status": 1},   # 无 3D，宫格候选
    ]
    monkeypatch.setattr(
        grid_mod.StoryboardImageBatchItemModel, "list_by_job",
        staticmethod(lambda job_id: [dict(i) for i in items]),
    )
    monkeypatch.setattr(
        grid_mod.StoryboardFirstFrameGridService, "_fail_orphan_pending_items",
        lambda self, job_id, its, sids: None,
    )

    svc = grid_mod.StoryboardFirstFrameGridService()
    svc.process_job({"id": 9, "storyboard_id": 4}, skip_scene_ids={10})
    # decide 必须看到全部 items（含被 skip 的 scene 10）
    assert captured["decide_scene_ids"] == [10, 11]


def test_process_job_run_branch_filters_skipped_from_chunks(monkeypatch):
    """混合幕（3D+无3D 同组）：decide 返回的 group_items 含两者，
    宫格 chunk 只允许收无 3D 的（skip 过滤在提交范围）。"""
    import services.storyboard_first_frame_grid_service as grid_mod

    captured = {}

    class _D:
        action = "run"
        group_key = "grp_001"
        reason = ""
        failure_items = ()
        waiting_items = ()
        previous_reference = None
        next_reference = None
        group_items = (
            {"id": 1, "scene_id": 10, "status": 1},   # 3D 镜（应被跳过）
            {"id": 2, "scene_id": 11, "status": 1},   # 无 3D（宫格提交）
        )

    class FakeStrategy:
        def decide(self, scenes, items):
            captured["decide_scene_ids"] = [int(i["scene_id"]) for i in items]
            return _D()

    monkeypatch.setattr(grid_mod, "get_storyboard_quality_sequence_strategy", lambda: FakeStrategy())
    monkeypatch.setattr(grid_mod.StoryboardModel, "get_by_id", staticmethod(lambda sid: {"id": sid, "world_id": 1}))
    scenes = [{"id": 10}, {"id": 11}]
    monkeypatch.setattr(grid_mod.StoryboardSceneModel, "list_by_storyboard", staticmethod(lambda sid: scenes))
    monkeypatch.setattr(
        grid_mod.StoryboardImageBatchItemModel, "list_by_job",
        staticmethod(lambda job_id: [dict(i) for i in _D.group_items]),
    )
    monkeypatch.setattr(
        grid_mod.StoryboardFirstFrameGridService, "_fail_orphan_pending_items",
        lambda self, job_id, its, sids: None,
    )
    monkeypatch.setattr(
        grid_mod.StoryboardFirstFrameGridService, "_ready_items",
        lambda self, its, sids: list(its),
    )

    def fake_chunk(ready_items):
        captured["chunk_scene_ids"] = [int(i["scene_id"]) for i in ready_items]
        return []  # 空 chunk → 不真正提交

    monkeypatch.setattr(
        grid_mod.StoryboardFirstFrameGridService, "_chunk_ready_items",
        staticmethod(fake_chunk),
    )

    svc = grid_mod.StoryboardFirstFrameGridService()
    svc.process_job({"id": 9, "storyboard_id": 4}, skip_scene_ids={10})
    # decide 全量，chunk 只有无 3D 的
    assert captured["decide_scene_ids"] == [10, 11]
    assert captured["chunk_scene_ids"] == [11]


def _patch_batch_loop_common(monkeypatch, module, svc):
    """单镜循环需要的最小模型桩（quality 分流三用例共享）。"""
    monkeypatch.setattr(
        module.StoryboardAgentCliService, "_normalize_sequence_mode",
        lambda self, m: m or "quality",
    )
    monkeypatch.setattr(
        module.StoryboardAgentCliService, "_grid_single_fallback_enabled_for_job",
        lambda self, job: False,
    )
    monkeypatch.setattr(
        module.StoryboardAgentCliService, "_update_image_batch_job_counts",
        lambda self, job_id: None,
    )
    monkeypatch.setattr(
        module.StoryboardAgentCliService, "_reconcile_running_image_batch_items",
        lambda self, job, items: None,
    )
    monkeypatch.setattr(
        module.StoryboardAgentCliService, "_asset_info",
        lambda self, asset_id: None,
    )
    monkeypatch.setattr(
        module.StoryboardImageBatchJobModel, "update",
        staticmethod(lambda *a, **k: None), raising=False,
    )
    monkeypatch.setattr(
        module.StoryboardImageBatchItemModel, "update",
        staticmethod(lambda *a, **k: 1), raising=False,
    )
    submitted = []

    def fake_generate(scene_id, user_id, **kwargs):
        submitted.append({"scene_id": scene_id, **kwargs})
        return {"project_ids": [1], "asset_ids": [2], "selected_asset_id": None,
                "reference_images": []}

    svc.generate_image = fake_generate
    return submitted


def _make_batch_job(module):
    return {
        "id": 55,
        "storyboard_id": 4,
        "user_id": 1,
        "auth_token": "t",
        "asset_type": "first_frame",
        "sequence_mode": "quality",
        "mode": "auto",
        "extra_json": {},
    }


def test_batch_job_three_scene_batch_skips_grid_and_submits_single(monkeypatch):
    """核心用例（2026-11-19 按批分流）：quality 批存在 3D 镜 → 宫格一次都不调
    （双路竞态按构造消除），全部场景落单镜循环；无 3D 镜用前一镜成图作参考。"""
    import services.storyboard_agent_cli_service as cli_mod

    module = cli_mod
    grid_calls = []

    class FakeGridService:
        def __init__(self, counts_updater=None):
            self.counts_updater = counts_updater

        def process_job(self, job, skip_scene_ids=None):
            grid_calls.append(dict(job))
            return {"submitted_count": 0, "updated_counts": False}

    monkeypatch.setattr(module, "StoryboardFirstFrameGridService", FakeGridService)
    monkeypatch.setattr(module.StoryboardFeatureFlags, "QUALITY_GRID_FIRST_FRAME_ENABLED", True)
    monkeypatch.setattr(module.StoryboardFeatureFlags, "QUALITY_3D_SINGLE_DIRECT_ONLY", True)

    svc = module.StoryboardAgentCliService.__new__(module.StoryboardAgentCliService)
    monkeypatch.setattr(
        module.StoryboardAgentCliService, "_collect_three_scene_ids",
        lambda self, job: {301},
    )
    submitted = _patch_batch_loop_common(monkeypatch, module, svc)

    job = _make_batch_job(module)
    pending = module.StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING
    completed = module.StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_COMPLETED
    items = [
        {"id": 1, "scene_id": 301, "status": pending},  # 3D 镜 PENDING → 单镜直出
        # 前一镜已完成（result_url 提供参考图）
        {"id": 2, "scene_id": 302, "status": completed, "result_url": "http://x/prev.png"},
        {"id": 3, "scene_id": 303, "status": pending, "dependency_item_id": 2},  # 无 3D 镜
    ]
    monkeypatch.setattr(
        module.StoryboardImageBatchItemModel, "list_by_job",
        staticmethod(lambda job_id: [dict(i) for i in items]),
    )

    svc._process_one_image_batch_job(job)

    # 3D 批：宫格路径整体退出
    assert grid_calls == []
    assert [s["scene_id"] for s in submitted] == [301, 303]
    # 无 3D 镜挂前一镜依赖：前一镜成图作参考（image_edit）
    no_three_submit = submitted[1]
    assert no_three_submit["mode"] == "image_edit"
    assert no_three_submit["source_image"] == "http://x/prev.png"


def test_batch_job_without_three_scene_returns_grid(monkeypatch):
    """纯宫格批（整批无 3D）：仍 return grid_service.process_job（含降级链），
    不进下方单镜循环（除宫格外不再提交任何单图）。"""
    import services.storyboard_agent_cli_service as cli_mod

    module = cli_mod
    grid_calls = []

    class FakeGridService:
        def __init__(self, counts_updater=None):
            self.counts_updater = counts_updater

        def process_job(self, job, skip_scene_ids=None):
            grid_calls.append(dict(job))
            return {"submitted_count": 2, "updated_counts": True}

    monkeypatch.setattr(module, "StoryboardFirstFrameGridService", FakeGridService)
    monkeypatch.setattr(module.StoryboardFeatureFlags, "QUALITY_GRID_FIRST_FRAME_ENABLED", True)
    monkeypatch.setattr(module.StoryboardFeatureFlags, "QUALITY_3D_SINGLE_DIRECT_ONLY", True)

    svc = module.StoryboardAgentCliService.__new__(module.StoryboardAgentCliService)
    monkeypatch.setattr(
        module.StoryboardAgentCliService, "_collect_three_scene_ids",
        lambda self, job: set(),
    )
    submitted = _patch_batch_loop_common(monkeypatch, module, svc)

    job = _make_batch_job(module)
    pending = module.StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING
    items = [
        {"id": 1, "scene_id": 301, "status": pending},
        {"id": 2, "scene_id": 302, "status": pending},
    ]
    monkeypatch.setattr(
        module.StoryboardImageBatchItemModel, "list_by_job",
        staticmethod(lambda job_id: [dict(i) for i in items]),
    )

    result = svc._process_one_image_batch_job(job)

    assert len(grid_calls) == 1
    assert result["submitted_count"] == 2  # 透传宫格返回值，不走单镜循环
    assert submitted == []


def test_batch_job_rollback_flag_restores_legacy_split(monkeypatch):
    """回滚开关 QUALITY_3D_SINGLE_DIRECT_ONLY=False：恢复 2026-11-03 按镜分流
    旧行为——宫格收到 skip_scene_ids（只管无 3D 镜）且重拉 items 后
    falls through 到单镜循环提交 3D 镜。"""
    import services.storyboard_agent_cli_service as cli_mod

    module = cli_mod
    grid_calls = {}
    list_by_job_calls = []

    class FakeGridService:
        def __init__(self, counts_updater=None):
            self.counts_updater = counts_updater

        def process_job(self, job, skip_scene_ids=None):
            grid_calls["skip"] = set(skip_scene_ids or set())
            return {"submitted_count": 0, "updated_counts": False}

    monkeypatch.setattr(module, "StoryboardFirstFrameGridService", FakeGridService)
    monkeypatch.setattr(module.StoryboardFeatureFlags, "QUALITY_GRID_FIRST_FRAME_ENABLED", True)
    monkeypatch.setattr(module.StoryboardFeatureFlags, "QUALITY_3D_SINGLE_DIRECT_ONLY", False)

    svc = module.StoryboardAgentCliService.__new__(module.StoryboardAgentCliService)
    monkeypatch.setattr(
        module.StoryboardAgentCliService, "_collect_three_scene_ids",
        lambda self, job: {301, 302},
    )
    submitted = _patch_batch_loop_common(monkeypatch, module, svc)

    job = _make_batch_job(module)
    pending = module.StoryboardAutoGenerateConstants.BATCH_ITEM_STATUS_PENDING
    items = [
        {"id": 1, "scene_id": 301, "status": pending},  # 3D 镜 PENDING → 单镜
        {"id": 2, "scene_id": 302, "status": pending},  # 3D 镜 PENDING → 单镜
    ]

    def fake_list_by_job(job_id):
        list_by_job_calls.append(job_id)
        return [dict(i) for i in items]

    monkeypatch.setattr(
        module.StoryboardImageBatchItemModel, "list_by_job",
        staticmethod(fake_list_by_job),
    )

    # dependency 为空：单镜循环直接提交，不再等空镜底图。
    svc._process_one_image_batch_job(job)
    assert grid_calls["skip"] == {301, 302}
    # 宫格调用后重拉 items（旧行为的双路竞态窗口修补，回滚态仍需要）：
    # tick 开头 1 次 + 分流分支重拉 1 次
    assert len(list_by_job_calls) == 2
    # 3D 镜落到单镜循环被提交
    assert sorted(s["scene_id"] for s in submitted) == [301, 302]


def test_three_shot_ref_item_skips_stale_camera_screenshot():
    """截图后 setCamera 已变：旧截图不得继续作为生图构图真源。"""
    svc = _service()
    code = "startScene('a'); setCamera(0, 1, 3, 0, 1, 0, 50);"
    base = _fresh_three_shot_prompt(code, "upload/x.png")
    stale = dict(base, three_shot_actor_visibility={
        "camera": {
            "eye": {"x": 9, "y": 1, "z": 3},
            "target": {"x": 0, "y": 1, "z": 0}, "fov": 50,
        },
        "actors": {"程婉": True},
    })
    assert svc._three_shot_ref_item(stale) is None
    fresh = dict(base, three_shot_actor_visibility={
        "camera": {
            "eye": {"x": 0, "y": 1, "z": 3},
            "target": {"x": 0, "y": 1, "z": 0}, "fov": 50,
        },
        "actors": {"程婉": True},
    })
    assert svc._three_shot_ref_item(fresh) is not None


def test_location_chain_includes_world_for_first_shot_of_segment(monkeypatch):
    """段首镜没有前镜代码时也必须拼 location world，否则门/家具/门窗状态全丢。"""
    import services.storyboard_agent_cli_service as agent_mod

    world = "startScene('305室内');\nmakeStage('门板', 0.9, 0.06, 0.2, 3.05, {h: 2.05});"
    monkeypatch.setattr(
        agent_mod.LocationModel, "get_by_id",
        lambda location_id: type("Loc", (), {"three_scene_code": world})(),
    )
    prompt = {
        "three_scene_code": "makeActor('程婉', 1.5, 1.95, {pose: 0.55});\n"
                            "setCamera(-0.88, 1.4, 2.24, 1.5, 0.62, 1.95, 48);",
        "location": {"id": 6},
    }
    chain = agent_mod._compose_location_chain_for_scene(
        {"sort_order": 0}, prompt, 0.0, [],
    )
    assert chain and chain[0] == world
    assert any("门板" in code for code in chain)


def test_location_chain_stops_at_other_location_segment_head(monkeypatch):
    """跨 location 的前镜即使带 startScene 也不得并入本镜链（段边界不可跨越）。

    真机 2026-12-15 故事板158 分镜3：前镜分镜2 属于客厅且带
    startScene('客厅')，回溯先判 startScene 把它整段当段首吞进链，门厅镜的
    构图指令因此多出客厅的夏朋捷太太/爱莉丝与折扇。
    """
    import services.storyboard_agent_cli_service as agent_mod

    foyer_world = "startScene('门厅');\nmakeStage('楼梯', 1.5, 0.3, 0.6, 0.1, {h: 0.18});"
    monkeypatch.setattr(
        agent_mod.LocationModel, "get_by_id",
        lambda location_id: type("Loc", (), {"three_scene_code": foyer_world})(),
    )
    living_room_shot = {
        "sort_order": 1.0,
        "prompt_json": {
            "location": {"id": 2},
            "three_scene_code": (
                "startScene('客厅');\n"
                "makeStage('沙发', 1.7, 0.8, 0, 1.7, {h: 0.8});\n"
                "makeActor('夏朋捷太太', -0.55, 1.5, {facing: 180});\n"
                "makeActor('爱莉丝·夏朋捷', 0.55, 1.5, {facing: 180});"
            ),
        },
    }
    prompt = {
        "location": {"id": 6},
        "three_scene_code": (
            "makeActor('约瑟夫.斯坦杰逊', 0.51, -0.35, {facing: 0});\n"
            "setCamera(-1.9, 1.55, -1.7, 0.15, 1.25, 0.55, 45);"
        ),
    }
    chain = agent_mod._compose_location_chain_for_scene(
        {"sort_order": 2.0}, prompt, 2.0, [living_room_shot],
    )
    # 链头是本场景世界，客厅段的代码/演员/道具一律不得进链
    assert chain == [foyer_world]
    assert not any("夏朋捷太太" in code for code in chain)
    assert not any("沙发" in code for code in chain)


def test_location_chain_keeps_same_location_legacy_segment_head(monkeypatch):
    """同 location 的旧数据段首（带 startScene）仍并入链，且不再加载 location world。"""
    import services.storyboard_agent_cli_service as agent_mod

    def _unexpected_world_load(location_id):
        raise AssertionError("旧数据段首自带完整世界，不应再加载 location world")

    monkeypatch.setattr(agent_mod.LocationModel, "get_by_id", _unexpected_world_load)
    head_code = (
        "startScene('门厅');\n"
        "makeStage('楼梯', 1.5, 0.3, 0.6, 0.1, {h: 0.18});\n"
        "makeActor('阿瑟·夏朋捷', -0.3, -1.1, {facing: 20});"
    )
    head_shot = {
        "sort_order": 0.0,
        "prompt_json": {"location": {"id": 6}, "three_scene_code": head_code},
    }
    prompt = {
        "location": {"id": 6},
        "three_scene_code": "setCamera(0.5, 1.55, 0.9, -0.1, 1.15, -1.1, 45);",
    }
    chain = agent_mod._compose_location_chain_for_scene(
        {"sort_order": 1.0}, prompt, 1.0, [head_shot],
    )
    assert chain == [head_code]
