"""链上在画角色外观补充（3D 人偶照抄止血）测试。

真机 2026-12-10 故事板144 分镜19：男仆在分镜10 被建在门口后再没移动，分镜19
机位离他 0.4m；构图指令要求「男仆位于画面左侧…可见身体局部必须保留」，但角色
参考图只按提示词【【名】】收（本镜只有夏朋捷太太），男仆又是拆分自动登记的群演
（角色库无参考图），生图模型把 3D 截图里的绿色人偶去色照抄成白色机器人。

覆盖：纯函数（名单筛选 / 参考图项 / 插入位与去重 / 提示词段 / 幂等回灌 /
外链拒收）与挂点（scene_context 出名单、generate_image 补图补文本、不翻生图
模式、开关回滚、失败不阻断生图、名单失败不丢构图指令）。
"""
from pathlib import Path
import importlib.util
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest

from config.constant import (
    THREE_CHAIN_ACTOR_SUPPLEMENT_MARKER,
    THREE_CHAIN_ACTOR_SUPPLEMENT_MAX,
    THREE_CHAIN_ACTOR_SUPPLEMENT_TAIL,
    SpatialPromptConstants,
    StoryboardFeatureFlags,
)
from services.storyboard_reference_prompt_service import (
    append_chain_actor_supplement_block,
    build_chain_actor_reference_item,
    build_chain_actor_supplement_block,
    chain_frame_actors_to_supplement,
    hash_three_scene_code,
    insert_chain_actor_reference_items,
)
from services.storyboard_agent_cli_service import StoryboardAgentCliService
from utils.media_mapping_util import normalize_site_upload_image_url

# 挂点用例要走真实构图指令（商业实现）：CI/社区检出没有商业包时整段跳过，
# 纯函数用例不受影响照常执行。
_HAS_ENTERPRISE_SPATIAL = (
    importlib.util.find_spec("enterprise") is not None
    and importlib.util.find_spec("services.storyboard_spatial") is not None
)
needs_enterprise = pytest.mark.skipif(
    not _HAS_ENTERPRISE_SPATIAL,
    reason="构图指令依赖商业包（enterprise），社区检出跳过",
)


@pytest.fixture(autouse=True)
def _register_enterprise_spatial_provider(monkeypatch):
    """挂点用例经主仓编排层触发商业链路：注册真实 Provider 并放行许可证 gate。"""
    if not _HAS_ENTERPRISE_SPATIAL:
        return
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


# ---- 真机数据（故事板144 门厅段，分镜9-19 落库代码）----

_HALL = {"id": 6916, "name": "夏朋捷府邸门厅"}
_SHOT19_CODE = "setCamera(0.76, 1.45, -1.43, 0.63, 1.5, -0.54, 38);"
_PRIOR_CODES = [
    # 分镜9：段首，太太在门厅侧
    "makeActor('夏朋捷太太', 0.6, -0.6, {facing: 180});\n"
    "setCamera(1, 1.5, -1.46, 0.6, 1.12, -0.6, 42);",
    # 分镜10：阿瑟进门，男仆提行李箱跟进——此后男仆再没被移动
    "makeActor('阿瑟·夏朋捷', 0.36, -1.34, {facing: 0});\n"
    "makeActor('男仆', 1.04, -1.16, {facing: 0});\n"
    "moveActor('夏朋捷太太', 0.8, -0.6, {facing: 180});\n"
    "setCamera(-0.3, 1.25, 0.74, 0.6, 1.2, -1, 45);",
    "moveActor('阿瑟·夏朋捷', -0.04, -1.27);\n"
    "setCamera(-1.81, 1.5, 1.25, 0.2, 1.3, -0.6, 45);",
    "setCamera(0.39, 1.55, -0.34, -0.04, 1.5, -1.27, 38);",
    "setCamera(0.16, 1.5, -0.9, 0.04, 1.45, 1.05, 78);",
    "setCamera(-0.54, 1.5, 1.13, -0.23, 1.5, 0.05, 38);",
    "setCamera(0.8, 1.55, -0.3, 0.2, 1.35, 0.7, 45);",
    "setCamera(2.05, 1.5, 0.5, -0.4, 1.3, 0.2, 50);",
    # 分镜17：斯坦杰逊上楼（moveActor 隐式建在链上）
    "moveActor('约瑟夫·斯坦杰逊', -0.95, 2.2, {facing: 0});\n"
    "setCamera(2.1, 1.5, 0.2, -0.4, 1.3, 0.6, 58);",
    # 分镜18：母亲迎阿瑟
    "moveActor('夏朋捷太太', 0.61, -0.6, {facing: 200});\n"
    "setCamera(1.4, 1.5, -0.3, 0.55, 1.2, -1.1, 48);",
]
_SHOT19_DESC = (
    "近景：【【夏朋捷太太】】脸微转向一侧、目光落在儿子的军服上，嘴角含笑，"
    "眼里闪着骄傲与心疼。\n暖黄灯光落在她的侧脸上，背景门厅暗部虚化。"
)
_SHOT19_VISIBILITY = {
    "actors": {
        "男仆": True,
        "夏朋捷太太": True,
        "阿瑟·夏朋捷": False,
        "约瑟夫·斯坦杰逊": True,
    },
    "aspect": 16 / 9,
    "camera": {
        "eye": {"x": 0.76, "y": 1.45, "z": -1.43},
        "fov": 38,
        "target": {"x": 0.63, "y": 1.5, "z": -0.54},
    },
}

# 角色库（男仆是拆分自动登记的群演：只有一句外观，没有参考图）
_LIBRARY = {
    "夏朋捷太太": {
        "name": "夏朋捷太太",
        "reference_image": "/upload/character/pic/mrs.png",
        "appearance": "身材微胖，穿维多利亚寡妇的黑色长裙。",
    },
    "男仆": {
        "name": "男仆",
        "reference_image": None,
        "appearance": "随阿瑟归家、手提沉重行李箱的府邸男仆。",
    },
    "约瑟夫.斯坦杰逊": {
        "name": "约瑟夫.斯坦杰逊",
        "reference_image": "/upload/character/pic/stangerson.png",
        "appearance": "中等身材偏瘦，浅色短发，上唇蓄着八字胡。",
    },
}


def _upload_path(url):
    return normalize_site_upload_image_url(url)


# ---- 纯函数：名单筛选 ----


def test_supplement_only_unmentioned_in_frame_actors_sorted_by_distance():
    directive = (
        "【构图指令（以 3D 空间的机位和站位为准）】机位距焦点约 0.9 米；"
        "夏朋捷太太位于画面中央、距机位约 0.8 米；阿瑟·夏朋捷位于画面外、镜头拍不到；"
        "男仆位于画面左侧、距机位约 0.4 米；约瑟夫·斯坦杰逊位于画面中偏右、距机位约 4.0 米。"
    )
    camera = {"eye": (0.76, 1.45, -1.43), "target": (0.63, 1.5, -0.54), "fov": 38}
    chain_actors = {
        "阿瑟·夏朋捷": (-0.04, -1.27),
        "夏朋捷太太": (0.61, -0.6),
        "男仆": (1.04, -1.16),
        "约瑟夫·斯坦杰逊": (-0.95, 2.2),
    }
    actors = chain_frame_actors_to_supplement(
        directive, chain_actors, camera,
        prompt_json={"scene_desc": _SHOT19_DESC},
    )
    # 出画的不算在画；描述点名的（夏朋捷太太）不补；其余按距机位由近到远
    assert [actor["name"] for actor in actors] == ["男仆", "约瑟夫·斯坦杰逊"]
    assert actors[0]["distance"] == pytest.approx(0.39, abs=0.01)
    assert actors[1]["distance"] == pytest.approx(4.01, abs=0.01)


def test_supplement_treats_separator_variants_as_mentioned():
    """链上名「约瑟夫·斯坦杰逊」与提示词里的角色库名「约瑟夫.斯坦杰逊」是同一个人。"""
    directive = "【构图指令】约瑟夫·斯坦杰逊位于画面中偏右；男仆位于画面左侧。"
    actors = chain_frame_actors_to_supplement(
        directive, {"男仆": (1.04, -1.16), "约瑟夫·斯坦杰逊": (-0.95, 2.2)},
        None,
        video_prompt="【【约瑟夫.斯坦杰逊】】转过身去。",
    )
    assert [actor["name"] for actor in actors] == ["男仆"]
    # 机位缺失时测不出距离，角色照样进名单（排最后）
    assert actors[0]["distance"] is None


def test_supplement_reads_offscreen_mark_with_full_name():
    """出画按「完整角色名 + 标注」在指令原文里找：名字里的「.」和空格不会截断。

    正则反解名字时「小 约翰.华生」只会剩下「华生」，出画角色会被误判成在画。
    """
    directive = (
        "【构图指令】小 约翰.华生位于画面外、镜头拍不到；"
        "男仆位于画面左侧；RACHEL位于相机后方、不在画面内。"
    )
    chain_actors = {"小 约翰.华生": (1.0, 1.0), "男仆": (1.04, -1.16), "RACHEL": (2.0, 2.0)}
    assert [actor["name"] for actor in chain_frame_actors_to_supplement(directive, chain_actors, None)] == ["男仆"]
    # 只是别的角色名字的后缀（华生 / 约翰）不算出画
    directive_in_frame = "【构图指令】约翰.华生位于画面外、镜头拍不到；华生位于画面中央。"
    chain_in_frame = {"约翰.华生": (1.0, 1.0), "华生": (1.04, -1.16)}
    assert [actor["name"] for actor in chain_frame_actors_to_supplement(directive_in_frame, chain_in_frame, None)] == ["华生"]


def test_supplement_is_capped_by_nearest_actors():
    directive = "【构图指令】有人位于画面中央。"
    chain_actors = {f"路人{index}": (float(index), 0.0) for index in range(8)}
    camera = {"eye": (0.0, 1.5, -5.0), "target": (0.0, 1.5, 0.0), "fov": 45}
    actors = chain_frame_actors_to_supplement(directive, chain_actors, camera)
    assert len(actors) == THREE_CHAIN_ACTOR_SUPPLEMENT_MAX
    assert [actor["name"] for actor in actors] == ["路人0", "路人1", "路人2", "路人3"]


def test_supplement_returns_empty_without_directive_or_actors():
    assert chain_frame_actors_to_supplement("", {"男仆": (1, 1)}, None) == []
    assert chain_frame_actors_to_supplement("【构图指令】x", {}, None) == []
    assert chain_frame_actors_to_supplement(None, None, None) == []


# ---- 纯函数：参考图项与插入位 ----


def test_reference_item_accepts_site_upload_images_only():
    assert build_chain_actor_reference_item({}, _LIBRARY["约瑟夫.斯坦杰逊"], "约瑟夫.斯坦杰逊") == {
        "type": "角色",
        "source_type": "character",
        "name": "约瑟夫.斯坦杰逊",
        "variant_label": "",
        "label": "角色：约瑟夫.斯坦杰逊",
        "url": "/upload/character/pic/stangerson.png",
    }
    external = {"name": "外链角色", "reference_image": "https://cdn.example.com/x.png"}
    # 生图提交口会整单拒绝非本站图片：外链不带，避免补充让原本能出的图失败
    assert build_chain_actor_reference_item({}, external, "外链角色") is None
    assert build_chain_actor_reference_item({}, _LIBRARY["男仆"], "男仆") is None
    assert build_chain_actor_reference_item({}, None, "男仆") is None


def test_reference_item_honors_scene_level_variant_selection():
    character = {
        "name": "约瑟夫.斯坦杰逊",
        "reference_image": "/upload/character/pic/default.png",
        "reference_images": [{"url": "/upload/character/pic/back.png", "label": "背面"}],
    }
    prompt_json = {"reference_selections": {"characters": {"name:约瑟夫.斯坦杰逊": {
        "url": "/upload/character/pic/back.png", "label": "背面",
    }}}}
    item = build_chain_actor_reference_item(prompt_json, character, "约瑟夫.斯坦杰逊")
    assert item["url"] == "/upload/character/pic/back.png"
    assert item["label"] == "角色：约瑟夫.斯坦杰逊，背面"


def test_insert_after_existing_characters_before_props_and_locations():
    items = [
        {"type": "3D空间构图", "source_type": "three_shot", "name": "", "url": "http://h/upload/a.png"},
        {"type": "场景顶视图", "source_type": "scene_photo_top_view", "name": "门厅", "url": "http://h/upload/b.png"},
        {"type": "角色", "source_type": "character", "name": "夏朋捷太太", "url": "http://h/upload/c.png"},
        {"type": "道具", "source_type": "prop", "name": "军帽", "url": "http://h/upload/d.png"},
    ]
    insert_chain_actor_reference_items(items, [
        {"type": "角色", "source_type": "character", "name": "约瑟夫.斯坦杰逊", "url": "http://h/upload/e.png"},
    ])
    assert [item["name"] for item in items] == ["", "门厅", "夏朋捷太太", "约瑟夫.斯坦杰逊", "军帽"]


def test_insert_before_first_prop_when_no_character_item():
    items = [
        {"type": "3D空间构图", "source_type": "three_shot", "name": "", "url": "http://h/upload/a.png"},
        {"type": "道具", "source_type": "prop", "name": "军帽", "url": "http://h/upload/d.png"},
        {"type": "场景", "source_type": "location", "name": "门厅", "url": "http://h/upload/b.png"},
    ]
    insert_chain_actor_reference_items(items, [
        {"type": "角色", "source_type": "character", "name": "男仆", "url": "http://h/upload/e.png"},
    ])
    assert [item["name"] for item in items] == ["", "男仆", "军帽", "门厅"]


def test_insert_skips_duplicates_to_keep_legend_aligned_with_images():
    """图例编号必须与送出的图片队列一一对应：重复 URL 会被去重丢图而留下错位图例。"""
    items = [
        {"type": "3D空间构图", "source_type": "three_shot", "name": "", "url": "http://h/upload/a.png"},
        {"type": "角色", "source_type": "character", "name": "夏朋捷太太", "url": "http://h/upload/c.png"},
    ]
    insert_chain_actor_reference_items(items, [
        {"type": "角色", "source_type": "character", "name": "替身", "url": "http://h/upload/c.png"},
        {"type": "角色", "source_type": "character", "name": "夏朋捷太太", "url": "http://h/upload/other.png"},
        {"type": "角色", "source_type": "character", "name": "男仆", "url": ""},
        {"type": "角色", "source_type": "character", "name": "约瑟夫.斯坦杰逊", "url": "http://h/upload/e.png"},
    ])
    assert [(item["name"], item["url"]) for item in items] == [
        ("", "http://h/upload/a.png"),
        ("夏朋捷太太", "http://h/upload/c.png"),
        ("约瑟夫.斯坦杰逊", "http://h/upload/e.png"),
    ]


def test_insert_without_items_leaves_list_untouched():
    items = [{"type": "角色", "source_type": "character", "name": "夏朋捷太太", "url": "u"}]
    insert_chain_actor_reference_items(items, [])
    insert_chain_actor_reference_items(items, None)
    assert items == [{"type": "角色", "source_type": "character", "name": "夏朋捷太太", "url": "u"}]


# ---- 纯函数：提示词段与幂等回灌 ----


def test_block_lists_appearance_reference_and_name_only_entries():
    block = build_chain_actor_supplement_block([
        {"name": "男仆", "appearance": "随阿瑟归家、手提沉重行李箱的府邸男仆。"},
        {"name": "约瑟夫·斯坦杰逊", "appearance": "", "has_reference": True},
        {"name": "路人甲"},
        {"name": "", "appearance": "无名条目应被忽略"},
        "不是字典",
    ])
    lines = block.split("\n")
    assert lines[0].startswith(THREE_CHAIN_ACTOR_SUPPLEMENT_MARKER)
    assert lines[1:] == [
        "男仆：随阿瑟归家、手提沉重行李箱的府邸男仆。",
        "约瑟夫·斯坦杰逊：外观以角色参考图为准。",
        "路人甲。",
        THREE_CHAIN_ACTOR_SUPPLEMENT_TAIL,
    ]


def test_block_flattens_and_truncates_long_appearance():
    appearance = "第一行\n\n第二行  有   多余空格。" + "很长" * 80
    block = build_chain_actor_supplement_block([{"name": "男仆", "appearance": appearance}])
    entry = block.split("\n")[1]
    # 换行与多余空格压成一行；句中的句号保留，只截断过长的正文
    assert entry.startswith("男仆：第一行 第二行 有 多余空格。很长很长")
    assert "\n" not in entry
    assert entry.endswith("…。")
    # 只截断正文，不动段头与禁则
    assert block.split("\n")[-1] == THREE_CHAIN_ACTOR_SUPPLEMENT_TAIL


def test_block_strips_trailing_period_of_appearance():
    block = build_chain_actor_supplement_block([{"name": "男仆", "appearance": "府邸男仆。"}])
    assert block.split("\n")[1] == "男仆：府邸男仆。"


def test_block_is_empty_without_entries():
    assert build_chain_actor_supplement_block([]) == ""
    assert build_chain_actor_supplement_block(None) == ""
    assert build_chain_actor_supplement_block([{"name": ""}]) == ""


def test_append_block_and_replace_stale_copy_on_replay():
    old = f"{THREE_CHAIN_ACTOR_SUPPLEMENT_MARKER}旧内容。\n男仆。\n旧禁则。"
    prompt = f"分镜19\n\n{old}\n\n参考图说明：图1是3D空间构图。"
    block = f"{THREE_CHAIN_ACTOR_SUPPLEMENT_MARKER}新内容。\n男仆：外观文本。\n新禁则。"
    appended = append_chain_actor_supplement_block(prompt, block)
    # 回灌的提示词里带着上一次的旧段：整段剔除后只留最新一份
    assert appended.count(THREE_CHAIN_ACTOR_SUPPLEMENT_MARKER) == 1
    assert "旧内容" not in appended and "旧禁则" not in appended
    assert appended == f"分镜19\n\n参考图说明：图1是3D空间构图。\n\n{block}"


def test_append_empty_block_keeps_prompt_untouched():
    prompt = "分镜19\n\n参考图说明：图1是3D空间构图。  "
    assert append_chain_actor_supplement_block(prompt, "") == prompt
    assert append_chain_actor_supplement_block("", "补充段") == "补充段"


# ---- 挂点：scene_context 出名单 ----


def _shot19_prompt_json():
    return {
        "scene_desc": _SHOT19_DESC,
        "perspective": "平视 / 近景",
        "location": dict(_HALL),
        "three_scene_code": _SHOT19_CODE,
        "three_shot_ref_image": "upload/storyboard/pic/three_19.png",
        "three_shot_ref_capture_ver": SpatialPromptConstants.THREE_SHOT_CAPTURE_VER,
        "three_shot_ref_code_hash": hash_three_scene_code(_SHOT19_CODE),
        "three_shot_ref_actor_color_hash": "map-h1",
        "three_shot_actor_visibility": dict(_SHOT19_VISIBILITY),
    }


def _patch_scene_context_deps(monkeypatch, svc, scene, prior_scenes, storyboard):
    monkeypatch.setattr(svc, "_load_scene_pair", lambda sid, user_id=None: (scene, storyboard))
    monkeypatch.setattr(svc, "_resolve_prompt_characters_ex", lambda pj, wid, scene=None, video_prompt="": ([], []))
    monkeypatch.setattr(svc, "_merge_named_items", lambda a, b: [])
    monkeypatch.setattr(svc, "_resolve_location", lambda pj: {})
    monkeypatch.setattr(svc, "_resolve_props", lambda pj, wid, scene=None: [])
    monkeypatch.setattr(svc, "_selected_assets", lambda s: {})
    from model.storyboard_scene import StoryboardSceneModel
    from model.character import CharacterModel
    from model.location import LocationModel

    ordered = prior_scenes + [scene]
    monkeypatch.setattr(StoryboardSceneModel, "list_by_storyboard", staticmethod(lambda sid: ordered))
    monkeypatch.setattr(CharacterModel, "list_names_by_world", staticmethod(lambda wid: list(_LIBRARY)))
    monkeypatch.setattr(
        StoryboardAgentCliService, "_collect_reference_image_items",
        lambda self, pj, vp, chars, loc, props, world_id=None: [
            {"type": "角色", "source_type": "character", "name": "夏朋捷太太", "url": "http://h/upload/character/pic/mrs.png"},
        ],
    )
    monkeypatch.setattr(LocationModel, "get_by_id", staticmethod(lambda lid: None))
    monkeypatch.setattr(
        "services.storyboard_agent_cli_service.StoryboardDialogueModel",
        type("FakeDM", (), {"list_by_scene": staticmethod(lambda sid: [])}),
        raising=False,
    )
    return svc


def _shot19_scenes():
    prior_scenes = [
        {
            "id": 900 + index,
            "sort_order": float(index),
            "prompt_json": {"three_scene_code": code, "location": dict(_HALL)},
        }
        for index, code in enumerate(_PRIOR_CODES)
    ]
    scene = {
        "id": 3248,
        "sort_order": float(len(_PRIOR_CODES)),
        "title": "分镜19",
        "prompt_json": _shot19_prompt_json(),
        "video_prompt": "",
        "video_config_json": {},
    }
    storyboard = {"id": 144, "world_id": 312, "style": "", "workflow_ratio": "16:9"}
    return scene, prior_scenes, storyboard


@needs_enterprise
def test_scene_context_lists_unmentioned_frame_chain_actors(monkeypatch):
    """真机分镜19：男仆（0.4m）与斯坦杰逊在画且描述没提到；太太被提到、阿瑟出画。"""
    scene, prior_scenes, storyboard = _shot19_scenes()
    svc = _patch_scene_context_deps(
        monkeypatch, StoryboardAgentCliService.__new__(StoryboardAgentCliService),
        scene, prior_scenes, storyboard,
    )

    ctx = svc.scene_context(3248)

    directive = ctx["composition_directive"]
    assert "男仆位于画面左侧、距机位约 0.4 米" in directive
    assert "约瑟夫·斯坦杰逊位于画面中偏右、距机位约 4.0 米" in directive
    assert "阿瑟·夏朋捷位于画面外" in directive
    actors = ctx["three_chain_frame_actors"]
    assert [actor["name"] for actor in actors] == ["男仆", "约瑟夫·斯坦杰逊"]
    assert actors[0]["distance"] == pytest.approx(0.39, abs=0.01)
    # 共享上下文的参考图清单不变：补图只发生在图片链路（generate_image）
    assert [item["name"] for item in ctx["reference_image_items"]] == ["夏朋捷太太"]


@needs_enterprise
def test_scene_context_skips_frame_actors_the_description_mentions(monkeypatch):
    """描述点名的在画角色不补（与此前行为一致），只补没被点到的那一个。

    机位换成真机分镜18 的：太太、阿瑟在画，斯坦杰逊在机位身后。
    """
    scene, prior_scenes, storyboard = _shot19_scenes()
    scene["prompt_json"]["scene_desc"] = (
        "中景：【【夏朋捷太太】】双手搭在【【阿瑟.夏朋捷】】的手臂上。"
    )
    scene["prompt_json"]["three_scene_code"] = (
        "setCamera(1.4, 1.5, -0.3, 0.55, 1.2, -1.1, 48);"
    )
    scene["prompt_json"].pop("three_shot_actor_visibility")
    svc = _patch_scene_context_deps(
        monkeypatch, StoryboardAgentCliService.__new__(StoryboardAgentCliService),
        scene, prior_scenes, storyboard,
    )

    ctx = svc.scene_context(3248)

    # 阿瑟在链上叫「阿瑟·夏朋捷」、描述里写的是角色库名「阿瑟.夏朋捷」：同一个人
    assert [actor["name"] for actor in ctx["three_chain_frame_actors"]] == ["男仆"]


@needs_enterprise
def test_scene_context_flag_off_disables_supplement_list(monkeypatch):
    monkeypatch.setattr(StoryboardFeatureFlags, "THREE_CHAIN_ACTOR_SUPPLEMENT_ENABLED", False)
    scene, prior_scenes, storyboard = _shot19_scenes()
    svc = _patch_scene_context_deps(
        monkeypatch, StoryboardAgentCliService.__new__(StoryboardAgentCliService),
        scene, prior_scenes, storyboard,
    )

    ctx = svc.scene_context(3248)

    assert ctx["three_chain_frame_actors"] == []
    assert "男仆位于画面左侧" in ctx["composition_directive"]


@needs_enterprise
def test_scene_context_keeps_directive_when_supplement_list_fails(monkeypatch):
    """名单只是补充的输入：算不出来就不补，绝不能连带丢掉构图指令。"""
    import services.storyboard_agent_cli_service as cli_mod

    def _boom(*args, **kwargs):
        raise ValueError("名单计算炸了")

    monkeypatch.setattr(cli_mod, "chain_frame_actors_to_supplement", _boom)
    scene, prior_scenes, storyboard = _shot19_scenes()
    svc = _patch_scene_context_deps(
        monkeypatch, StoryboardAgentCliService.__new__(StoryboardAgentCliService),
        scene, prior_scenes, storyboard,
    )

    ctx = svc.scene_context(3248)

    assert "男仆位于画面左侧" in (ctx["composition_directive"] or "")
    assert ctx["three_chain_frame_actors"] == []


# ---- 挂点：generate_image 补图补文本 ----


class _FakeSubmitter:
    def __init__(self):
        self.calls = {}

    def image_edit(self, **kwargs):
        self.calls["image_edit"] = kwargs
        return {"project_ids": [900], "asset_ids": [901], "selected_asset_id": None}

    def text_to_image(self, **kwargs):
        self.calls["text_to_image"] = kwargs
        return {"project_ids": [900], "asset_ids": [901], "selected_asset_id": None}


def _patch_generate(monkeypatch, context, library=None):
    import services.storyboard_agent_cli_service as cli_mod
    from model.character import CharacterModel

    library = _LIBRARY if library is None else library
    submitter = _FakeSubmitter()
    svc = StoryboardAgentCliService.__new__(StoryboardAgentCliService)
    svc.submitter = submitter
    monkeypatch.setattr(svc, "_finalize_submission", lambda **kw: {"success": True})
    monkeypatch.setattr(
        StoryboardAgentCliService, "scene_context",
        lambda self, scene_id, user_id=None: dict(context),
    )
    monkeypatch.setattr(
        StoryboardAgentCliService, "_check_location_grid_readiness",
        lambda self, ctx, sequence_mode=None, force_bypass=False: None,
    )
    monkeypatch.setattr(cli_mod, "_build_cli_generation_snapshots", lambda *a, **k: {})
    monkeypatch.setattr(CharacterModel, "list_names_by_world", staticmethod(lambda wid: list(library)))
    monkeypatch.setattr(CharacterModel, "get_by_name", staticmethod(lambda wid, name: library.get(name)))
    monkeypatch.setattr(
        CharacterModel, "list_appearance_anchors_by_world", staticmethod(lambda wid: {}),
    )
    return svc, submitter


_DIRECTIVE = (
    "【构图指令（以 3D 空间的机位和站位为准）】机位距焦点约 0.9 米；"
    "夏朋捷太太位于画面中央、距机位约 0.8 米；阿瑟·夏朋捷位于画面外、镜头拍不到；"
    "男仆位于画面左侧、距机位约 0.4 米，该角色在画面中的可见身体局部必须保留，"
    "不得省略（即使只露出部分身体或手臂）；约瑟夫·斯坦杰逊位于画面中偏右、距机位约 4.0 米。"
)


def _shot19_context(reference_items=None, with_three_shot=True):
    prompt_json = {
        "scene_desc": _SHOT19_DESC,
        "perspective": "平视 / 近景",
        "three_scene_code": _SHOT19_CODE,
    }
    if with_three_shot:
        prompt_json["three_shot_ref_image"] = "upload/storyboard/pic/three_19.png"
        prompt_json["three_shot_ref_capture_ver"] = SpatialPromptConstants.THREE_SHOT_CAPTURE_VER
        prompt_json["three_shot_ref_code_hash"] = hash_three_scene_code(_SHOT19_CODE)
        prompt_json["three_shot_ref_actor_color_hash"] = "map-h1"
    return {
        "storyboard": {"id": 144, "world_id": 312, "workflow_ratio": "16:9", "style": ""},
        "image_prompt": f"{_DIRECTIVE}\n分镜19\n{_SHOT19_DESC}\n平视 / 近景",
        "composition_directive": _DIRECTIVE,
        "prompt_json": prompt_json,
        "location": None,
        "reference_image_items": (
            [{"type": "角色", "source_type": "character", "name": "夏朋捷太太", "url": "http://h/upload/character/pic/mrs.png"}]
            if reference_items is None else reference_items
        ),
        "three_chain_frame_actors": [
            {"name": "男仆", "distance": 0.39},
            {"name": "约瑟夫·斯坦杰逊", "distance": 4.01},
        ],
    }


def test_generate_image_supplements_reference_and_appearance(monkeypatch):
    """分镜19：有参考图的斯坦杰逊带图，没有参考图的男仆带角色库外观文本。"""
    svc, submitter = _patch_generate(monkeypatch, _shot19_context())

    svc.generate_image(3248, 55, auth_token="t", mode="auto", asset_type="first_frame")

    assert "text_to_image" not in submitter.calls
    sent = submitter.calls["image_edit"]
    assert [_upload_path(url) for url in sent["image_url"].split(",")] == [
        "/upload/storyboard/pic/three_19.png",
        "/upload/character/pic/mrs.png",
        "/upload/character/pic/stangerson.png",
    ]
    prompt = sent["prompt"]
    # 图例编号与送出的图片队列一一对应
    assert "图1是3D空间构图：本镜机位视角" in prompt
    assert "图2是角色：夏朋捷太太" in prompt
    assert "图3是角色：约瑟夫.斯坦杰逊" in prompt
    # 补充段：名字 + 外观依据 + 禁则，排在图例之前
    assert f"{THREE_CHAIN_ACTOR_SUPPLEMENT_MARKER}" in prompt
    assert "男仆：随阿瑟归家、手提沉重行李箱的府邸男仆。" in prompt
    assert "约瑟夫·斯坦杰逊：外观以角色参考图为准。" in prompt
    assert THREE_CHAIN_ACTOR_SUPPLEMENT_TAIL in prompt
    assert prompt.index(THREE_CHAIN_ACTOR_SUPPLEMENT_MARKER) < prompt.index("参考图说明：")
    # 调用方的画面描述与构图指令原样保留
    assert prompt.startswith(_DIRECTIVE)


def test_generate_image_lets_supplemented_reference_join_anchor_block(monkeypatch):
    """补进来的角色参考图参加外观锚点拼装：多人不再只靠截图里的人偶区分。"""
    from model.character import CharacterModel
    from services.character_appearance_anchor_service import normalize_reference_url

    svc, submitter = _patch_generate(monkeypatch, _shot19_context())
    anchors = {
        "夏朋捷太太": {"features": "银灰盘发、黑珠项链", "source_url": "/upload/character/pic/mrs.png"},
        "约瑟夫.斯坦杰逊": {"features": "浅金偏分油头、八字胡", "source_url": "/upload/character/pic/stangerson.png"},
    }
    monkeypatch.setattr(
        CharacterModel, "list_appearance_anchors_by_world", staticmethod(lambda wid: anchors),
    )

    svc.generate_image(3248, 55, auth_token="t", mode="auto", asset_type="first_frame")

    prompt = submitter.calls["image_edit"]["prompt"]
    assert "图2夏朋捷太太——银灰盘发、黑珠项链" in prompt
    assert "图3约瑟夫.斯坦杰逊——浅金偏分油头、八字胡" in prompt
    # 锚点段在前、补充段紧随其后、图例最后
    assert prompt.index("角色外观（以角色参考图为准）") < prompt.index(THREE_CHAIN_ACTOR_SUPPLEMENT_MARKER)
    assert normalize_reference_url(anchors["约瑟夫.斯坦杰逊"]["source_url"]) == normalize_reference_url(
        [_upload_path(url) for url in submitter.calls["image_edit"]["image_url"].split(",")][2]
    )


def test_generate_image_does_not_flip_text_to_image_into_image_edit(monkeypatch):
    """本镜原本没有参考图（CLI 批量、前端未截图）：只补外观文本，不把文生图翻成图生图。"""
    svc, submitter = _patch_generate(monkeypatch, _shot19_context(reference_items=[], with_three_shot=False))

    svc.generate_image(3248, 55, auth_token="t", mode="auto", asset_type="first_frame")

    assert "image_edit" not in submitter.calls
    prompt = submitter.calls["text_to_image"]["prompt"]
    assert "男仆：随阿瑟归家、手提沉重行李箱的府邸男仆。" in prompt
    # 有参考图但送不了：退到角色库外观文本
    assert "约瑟夫·斯坦杰逊：中等身材偏瘦，浅色短发，上唇蓄着八字胡。" in prompt
    assert THREE_CHAIN_ACTOR_SUPPLEMENT_TAIL in prompt


def test_generate_image_falls_back_to_appearance_when_reference_is_external(monkeypatch):
    library = dict(_LIBRARY)
    library["约瑟夫.斯坦杰逊"] = dict(
        _LIBRARY["约瑟夫.斯坦杰逊"], reference_image="https://cdn.example.com/stangerson.png",
    )
    svc, submitter = _patch_generate(monkeypatch, _shot19_context(), library=library)

    svc.generate_image(3248, 55, auth_token="t", mode="auto", asset_type="first_frame")

    urls = [_upload_path(url) for url in submitter.calls["image_edit"]["image_url"].split(",")]
    assert urls == ["/upload/storyboard/pic/three_19.png", "/upload/character/pic/mrs.png"]
    assert "约瑟夫·斯坦杰逊：中等身材偏瘦，浅色短发，上唇蓄着八字胡。" in submitter.calls["image_edit"]["prompt"]


def test_generate_image_lists_name_only_when_character_is_not_in_library(monkeypatch):
    svc, submitter = _patch_generate(monkeypatch, _shot19_context(), library={})

    svc.generate_image(3248, 55, auth_token="t", mode="auto", asset_type="first_frame")

    prompt = submitter.calls["image_edit"]["prompt"]
    assert "\n男仆。\n约瑟夫·斯坦杰逊。\n" in prompt
    assert THREE_CHAIN_ACTOR_SUPPLEMENT_TAIL in prompt
    urls = [_upload_path(url) for url in submitter.calls["image_edit"]["image_url"].split(",")]
    assert urls == ["/upload/storyboard/pic/three_19.png", "/upload/character/pic/mrs.png"]


def test_generate_image_flag_off_keeps_previous_behavior(monkeypatch):
    monkeypatch.setattr(StoryboardFeatureFlags, "THREE_CHAIN_ACTOR_SUPPLEMENT_ENABLED", False)
    svc, submitter = _patch_generate(monkeypatch, _shot19_context())

    svc.generate_image(3248, 55, auth_token="t", mode="auto", asset_type="first_frame")

    urls = [_upload_path(url) for url in submitter.calls["image_edit"]["image_url"].split(",")]
    assert urls == ["/upload/storyboard/pic/three_19.png", "/upload/character/pic/mrs.png"]
    assert THREE_CHAIN_ACTOR_SUPPLEMENT_MARKER not in submitter.calls["image_edit"]["prompt"]


def test_generate_image_without_frame_actor_list_is_untouched(monkeypatch):
    """旧上下文（无名单键）：提示词与参考图都不变。"""
    context = _shot19_context()
    context.pop("three_chain_frame_actors")
    svc, submitter = _patch_generate(monkeypatch, context)

    svc.generate_image(3248, 55, auth_token="t", mode="auto", asset_type="first_frame")

    assert THREE_CHAIN_ACTOR_SUPPLEMENT_MARKER not in submitter.calls["image_edit"]["prompt"]
    assert len(submitter.calls["image_edit"]["image_url"].split(",")) == 2


def test_generate_image_supplement_failure_does_not_block_generation(monkeypatch):
    """角色库查询失败：参考图不补，提示词只列名字 + 禁则，生图照常提交。"""
    from model.character import CharacterModel

    def _boom(world_id, name):
        raise RuntimeError("数据库连接失败")

    svc, submitter = _patch_generate(monkeypatch, _shot19_context())
    monkeypatch.setattr(CharacterModel, "get_by_name", staticmethod(_boom))
    monkeypatch.setattr(CharacterModel, "list_names_by_world", staticmethod(lambda wid: list(_LIBRARY)))

    svc.generate_image(3248, 55, auth_token="t", mode="auto", asset_type="first_frame")

    prompt = submitter.calls["image_edit"]["prompt"]
    assert "\n男仆。\n约瑟夫·斯坦杰逊。\n" in prompt
    assert len(submitter.calls["image_edit"]["image_url"].split(",")) == 2


def test_generate_image_total_supplement_failure_is_fail_open(monkeypatch):
    import services.storyboard_agent_cli_service as cli_mod

    def _boom(items, new_items):
        raise RuntimeError("补充流程炸了")

    svc, submitter = _patch_generate(monkeypatch, _shot19_context())
    monkeypatch.setattr(cli_mod, "insert_chain_actor_reference_items", _boom)

    svc.generate_image(3248, 55, auth_token="t", mode="auto", asset_type="first_frame")

    assert len(submitter.calls["image_edit"]["image_url"].split(",")) == 2
    assert THREE_CHAIN_ACTOR_SUPPLEMENT_MARKER not in submitter.calls["image_edit"]["prompt"]


def test_generate_image_replaces_stale_supplement_block_in_caller_prompt(monkeypatch):
    """调用方回灌的提示词带着上一次的旧补充段：只留最新一份。"""
    svc, submitter = _patch_generate(monkeypatch, _shot19_context())
    caller_prompt = (
        f"平视 / 近景，近景：太太打量军服。\n\n"
        f"{THREE_CHAIN_ACTOR_SUPPLEMENT_MARKER}旧段头。\n爱丽丝：旧角色。\n旧禁则。\n\n"
        f"参考图说明：图1是旧图例。"
    )

    svc.generate_image(
        3248, 55, auth_token="t", mode="auto", asset_type="first_frame", prompt=caller_prompt,
    )

    prompt = submitter.calls["image_edit"]["prompt"]
    assert prompt.count(THREE_CHAIN_ACTOR_SUPPLEMENT_MARKER) == 1
    assert "旧段头" not in prompt and "爱丽丝：旧角色" not in prompt and "旧禁则" not in prompt
    assert prompt.startswith(_DIRECTIVE)
    assert "男仆：随阿瑟归家、手提沉重行李箱的府邸男仆。" in prompt
