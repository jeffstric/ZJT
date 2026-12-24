# -*- coding: utf-8 -*-
"""GLB 场景「本镜入画清单」（services/storyboard_spatial/frame_list.py）规则单测，
以及它接进构图指令【机位朝向与背景】段的接法。

机位与物体盒取余杭县衙大堂的真实数据：分镜 4 / 12 / 14 三镜的清单在
2026-12-19 做过八轮生图对照（40 张），这里把当时有效的那几段文字钉住——
规则一改，这三条先变。
"""
from collections import defaultdict

import pytest

from config.constant import SpatialPromptConstants
from services.storyboard_spatial import frame_list
from services.storyboard_spatial.frame_list import (
    FRAME_LIST_LEAD,
    build_frame_list,
    glb_frame_list_text,
)
from services.storyboard_spatial.glb_layout import (
    KIND_DOOR,
    KIND_MAJOR,
    KIND_MINOR,
    KIND_PILLAR,
    KIND_RAIL,
    KIND_SHELL,
    KIND_SIGN,
    KIND_WINDOW,
)
from services.storyboard_spatial.three_composition import (
    background_segment_text,
    build_directive_for_scene,
)

ASPECT = 16 / 9
TAIL = "以上都不入画，不要画。"


@pytest.fixture(autouse=True)
def _register_enterprise_spatial_provider(monkeypatch):
    """camera_yaw_deg 等几何函数经商业 Provider 门面委托：与 test_background_facts_derived 同款。"""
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


def _box(name, kind, min_x, max_x, min_z, max_z, label=None):
    return {"name": name, "label": label or name, "kind": kind,
            "min_x": min_x, "max_x": max_x, "min_z": min_z, "max_z": max_z}


# 余杭县衙大堂（场景库 13）GLB 物体盒，坐标为真机数据
HALL = [
    _box("知县公案桌", KIND_MAJOR, -1.30, 1.30, -3.55, -2.85),
    _box("知县官帽椅", KIND_MAJOR, -0.32, 0.32, -4.20, -3.60),
    _box("主位台基", KIND_SHELL, -2.00, 2.00, -4.30, -2.10),
    _box("西侧前木柱", KIND_PILLAR, -2.70, -2.25, -0.22, 0.22),
    _box("西侧中木柱", KIND_PILLAR, -2.58, -2.18, -2.70, -2.30),
    _box("西侧后木柱", KIND_PILLAR, -2.39, -2.01, -4.69, -4.31),
    _box("东侧前木柱", KIND_PILLAR, 1.84, 2.29, -0.22, 0.22),
    _box("东侧中木柱", KIND_PILLAR, 1.92, 2.32, -2.70, -2.30),
    _box("东侧后木柱", KIND_PILLAR, 2.01, 2.39, -4.69, -4.31),
    _box("西侧肃静牌", KIND_SIGN, -2.35, -2.25, -1.62, -1.38),
    _box("西侧回避牌", KIND_SIGN, -2.39, -2.29, -2.04, -1.79),
    _box("东侧肃静牌", KIND_SIGN, 1.90, 2.00, -1.96, -1.71),
    _box("东侧回避牌", KIND_SIGN, 1.86, 1.96, -1.62, -1.38),
    _box("西侧仪仗木栅栏", KIND_RAIL, -2.55, -2.40, -2.37, -0.57),
    _box("东侧仪仗木栅栏", KIND_RAIL, 2.13, 2.28, -2.22, -0.42),
    _box("西侧储物边柜", KIND_MAJOR, -4.12, -2.88, -5.05, -4.51),
    _box("西侧边几", KIND_MINOR, -3.05, -2.55, -4.90, -4.50),
    _box("后方侧门", KIND_DOOR, 2.05, 2.95, -5.94, -5.79),
    _box("西侧高窗", KIND_WINDOW, -4.04, -3.96, -2.80, -1.20),
    _box("东侧高窗", KIND_WINDOW, 3.96, 4.04, -2.80, -1.20),
    _box("明镜高悬牌匾", KIND_SIGN, -1.20, 1.20, -4.85, -4.75),
]

SHOT4 = {"eye": [1.89, 1.4, -2.79], "target": [0.0, 0.51, -1.15], "fov": 40.0}
SHOT12 = {"eye": [2.0, 1.4, -2.9], "target": [1.05, 1.5, -1.6], "fov": 45.0}
SHOT14 = {"eye": [1.59, 1.4, -1.61], "target": [0.05, 1.5, -0.6], "fov": 45.0}

SHOT4_TEXT = FRAME_LIST_LEAD + (
    "画面里应有——西侧前木柱在画面中部偏右。"
    "画面里不该有——知县公案桌、知县官帽椅、明镜高悬牌匾在镜头右手边，画面右侧外；"
    "东侧回避牌、东侧肃静牌在镜头左手边，画面左侧外；西侧储物边柜在画面右侧外；"
    "后方侧门在镜头身后。" + TAIL
)
SHOT12_TEXT = FRAME_LIST_LEAD + (
    "画面里应有——东侧中木柱紧贴镜头左侧，占据画面左缘；西侧前木柱在画面中部偏右。"
    "画面里不该有——西侧回避牌在画面右侧外；"
    "知县公案桌、知县官帽椅、明镜高悬牌匾在镜头右手边，画面右侧外；"
    "后方侧门在镜头身后。" + TAIL
)
SHOT14_TEXT = FRAME_LIST_LEAD + (
    "画面里应有——西侧前木柱在画面中部偏右。"
    "画面里不该有——知县公案桌、知县官帽椅、明镜高悬牌匾在镜头右手边，画面右侧外；"
    "西侧储物边柜在画面右侧外；东侧肃静牌、东侧回避牌、后方侧门在镜头身后。" + TAIL
)

# 机位在原点朝北（-Z）看，fov 45、16:9 → 水平视半角约 36.4°；画面右侧 = +X
CAM_N = {"eye": [0.0, 1.5, 0.0], "target": [0.0, 1.5, -1.0], "fov": 45.0}


def _listed(result):
    """{名字: {list 类型}}。"""
    out = defaultdict(set)
    for item in result["items"]:
        out[item["name"]].add(item["list"])
    return out


# ==================== 三镜实验机位：当时有效的清单钉住 ====================
def test_shot4_list_matches_validated_prompt():
    result = build_frame_list(SHOT4, HALL, ASPECT)
    assert result["text"] == SHOT4_TEXT
    listed = _listed(result)
    assert listed["西侧前木柱"] == {"in"}
    assert "主位台基" not in listed                 # 围护结构 + 机位踩在它上面
    assert "西侧边几" not in listed                 # 小件不进清单
    assert "西侧肃静牌" not in listed               # 出界超过 30°、也不在机位近旁：少提


def test_shot12_list_matches_validated_prompt():
    result = build_frame_list(SHOT12, HALL, ASPECT)
    assert result["text"] == SHOT12_TEXT
    hidden = [item for item in result["items"] if item["list"] == "hidden"]
    assert [(item["name"], item["hidden_by"]) for item in hidden] == [("东侧前木柱", "东侧中木柱")]


def test_shot14_list_matches_validated_prompt():
    result = build_frame_list(SHOT14, HALL, ASPECT)
    assert result["text"] == SHOT14_TEXT
    assert _listed(result)["西侧前木柱"] == {"in"}


def test_door_behind_camera_is_still_named():
    """机位身后的门照旧点名——别改成不点名。

    2026-12-19 试过不点名（分镜 14 各 5 张）：门并不会少（两种写法都是 5/5 有门），
    点名时 5/5 补在画面左缘（大堂正门一侧），不点名时 4/5 挪到了画面中间。
    """
    boxes = [
        _box("身后侧门", KIND_DOOR, -0.45, 0.45, 2.85, 3.0),          # 机位身后的门：点名
        _box("入户门", KIND_DOOR, -0.9, 0.9, -3.0, -2.85),            # 入画：进「应有」
        _box("右侧外房门", KIND_DOOR, 2.0, 2.15, -2.4, -1.4),         # 画面右侧外、不在身后：进「不该有」
    ]
    result = build_frame_list(CAM_N, boxes, ASPECT)
    assert _listed(result)["身后侧门"] == {"out"} and "身后侧门在镜头身后" in result["text"]
    assert _listed(result)["入户门"] == {"in"} and "入户门在画面中部" in result["text"]
    assert _listed(result)["右侧外房门"] == {"out"} and "右侧外房门在画面右侧外" in result["text"]


# ==================== 规则 ====================
def test_in_list_takes_pillars_and_doors_and_skips_close_objects():
    boxes = [
        _box("木桌", KIND_MAJOR, -0.6, 0.6, -1.6, -0.4),            # 入画但不是立柱 / 门：不写
        _box("入户门", KIND_DOOR, -0.9, 0.9, -3.0, -2.85),          # 入画，居中
        _box("近处房门", KIND_DOOR, -0.3, 0.3, -0.45, -0.30),       # 离机位不足 0.5 米：不写
        _box("阳台推拉门", KIND_DOOR, -3.2, -1.6, -2.94, -2.79),    # 压着画面左缘
    ]
    result = build_frame_list(CAM_N, boxes, ASPECT)
    assert result["text"] == FRAME_LIST_LEAD + "画面里应有——阳台推拉门贴着画面左缘；入户门在画面中部。"
    assert _listed(result) == {"入户门": {"in"}, "阳台推拉门": {"in"}}


def test_near_pillar_phrase_and_pillar_occlusion():
    boxes = [
        _box("近处木柱", KIND_PILLAR, -0.25, 0.15, -0.55, -0.15),   # 柱心离机位 0.35 米，挡住画面左半边
        _box("远处木柱", KIND_PILLAR, 1.8, 2.2, -2.7, -2.3),        # 压着画面右缘
        _box("被挡木柱", KIND_PILLAR, 0.10, 0.50, -3.0, -2.6),      # 整个落在近处木柱的轮廓里
        _box("被挡木门", KIND_DOOR, 0.05, 0.45, -3.3, -3.15),
    ]
    result = build_frame_list(CAM_N, boxes, ASPECT)
    assert result["text"] == FRAME_LIST_LEAD + (
        "画面里应有——近处木柱紧贴镜头左侧，占据画面左缘；远处木柱贴着画面右缘。"
    )
    listed = _listed(result)
    assert listed["近处木柱"] == {"in"} and listed["远处木柱"] == {"in"}
    assert listed["被挡木柱"] == {"hidden"} and listed["被挡木门"] == {"hidden"}


def test_out_list_only_lists_major_sign_door_near_the_frame_or_camera():
    boxes = [
        _box("右侧外木柜", KIND_MAJOR, 3.264, 3.664, -2.2, -1.8),   # 出界约 24°
        _box("身后货架", KIND_MAJOR, -1.0, 1.0, 2.5, 3.0),          # 机位身后
        _box("侧后方木箱", KIND_MAJOR, 4.63, 5.03, -1.49, -1.09),   # 出界约 36°、离机位超过 1 米：不提
        _box("远处立牌", KIND_SIGN, -5.74, -5.54, -2.15, -1.95),    # 同上
        _box("近处小凳", KIND_MINOR, 0.4, 0.8, -1.0, -0.6),         # 小件
    ]
    result = build_frame_list(CAM_N, boxes, ASPECT)
    assert result["text"] == FRAME_LIST_LEAD + (
        "画面里不该有——右侧外木柜在画面右侧外；身后货架在镜头身后。" + TAIL
    )
    assert set(_listed(result)) == {"右侧外木柜", "身后货架"}


def test_out_phrase_adds_hand_side_for_objects_near_the_camera():
    boxes = [
        _box("左手边木床", KIND_MAJOR, -2.0, -1.0, -1.0, -0.4),     # 离机位 0.4 米
        _box("右手边立柜", KIND_MAJOR, 2.5, 3.5, -3.2, -2.8),       # 离机位 2.8 米
    ]
    result = build_frame_list(CAM_N, boxes, ASPECT)
    assert result["text"] == FRAME_LIST_LEAD + (
        "画面里不该有——右手边立柜在画面右侧外；左手边木床在镜头左手边，画面左侧外。" + TAIL
    )


def test_object_containing_camera_is_skipped():
    boxes = [_box("贴身大柜", KIND_MAJOR, -1.0, 1.0, -1.0, 1.0), _box("身后货架", KIND_MAJOR, -1.0, 1.0, 2.5, 3.0)]
    result = build_frame_list(CAM_N, boxes, ASPECT)
    assert "贴身大柜" not in result["text"] and "贴身大柜" not in _listed(result)
    assert result["text"] == FRAME_LIST_LEAD + "画面里不该有——身后货架在镜头身后。" + TAIL


def test_same_name_is_mentioned_once():
    """安和里楼道：四扇门都叫「西侧门」、三扇都叫「东侧门」，一扇入画时同名的不进「不该有」。"""
    boxes = []
    for low, high in ((7.05, 7.95), (5.05, 5.95), (3.05, 3.95), (1.05, 1.95)):
        boxes.append(_box("门_左侧", KIND_DOOR, -1.94, -1.79, low, high, label="西侧门"))
    for low, high in ((6.05, 6.95), (4.05, 4.95), (2.05, 2.95)):
        boxes.append(_box("门_右侧", KIND_DOOR, 1.79, 1.94, low, high, label="东侧门"))
    camera = {"eye": [1.62, 1.5, 4.6], "target": [1.0, 1.12, 6.45], "fov": 45.0}
    result = build_frame_list(camera, boxes, ASPECT)
    assert result["text"] == FRAME_LIST_LEAD + "画面里应有——东侧门在画面左侧；西侧门贴着画面右缘。"
    assert _listed(result)["东侧门"] == {"in", "dropped"}
    assert _listed(result)["西侧门"] == {"in", "dropped"}


def test_same_name_keeps_only_first_in_out_list():
    """守年面馆：两层「墙面置物架」同名，一层在画面右侧外、一层在机位身后——只留出界少的那件。"""
    boxes = [
        _box("墙面置物架", KIND_MAJOR, 3.0, 3.3, 1.8, 3.0),         # 机位身后
        _box("墙面置物架", KIND_MAJOR, 3.0, 3.3, -3.0, -2.0),       # 画面右侧外
        _box("备餐木柜", KIND_MAJOR, 2.6, 3.3, -3.0, -2.6),
    ]
    result = build_frame_list(CAM_N, boxes, ASPECT)
    assert result["text"] == FRAME_LIST_LEAD + "画面里不该有——备餐木柜、墙面置物架在画面右侧外。" + TAIL
    shelves = [item for item in result["items"] if item["name"] == "墙面置物架"]
    assert sorted(item["list"] for item in shelves) == ["dropped", "out"]


def test_max_items_cap(monkeypatch):
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_FRAME_LIST_MAX_ITEMS", 1)
    result = build_frame_list(SHOT4, HALL, ASPECT)
    assert result["text"] == FRAME_LIST_LEAD + (
        "画面里应有——西侧前木柱在画面中部偏右。"
        "画面里不该有——知县公案桌在镜头右手边，画面右侧外。" + TAIL              # 各最多一件
    )


def test_in_kinds_constant_controls_what_counts_as_expected(monkeypatch):
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_FRAME_LIST_IN_KINDS", ("major",))
    result = build_frame_list(SHOT4, HALL, ASPECT)
    assert "画面里应有" not in result["text"]            # 分镜4 入画的大件一件都没有


def test_disabled_switch_returns_empty(monkeypatch):
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_FRAME_LIST_ENABLED", False)
    assert glb_frame_list_text(SHOT12, HALL, ASPECT) == ""


def test_empty_or_invalid_inputs_return_empty():
    assert glb_frame_list_text(SHOT12, None, ASPECT) == ""
    assert glb_frame_list_text(SHOT12, [], ASPECT) == ""
    assert glb_frame_list_text(None, HALL, ASPECT) == ""
    assert glb_frame_list_text({}, HALL, ASPECT) == ""
    assert glb_frame_list_text({"eye": [0, 1, 0], "target": [0, 1, -1], "fov": 0}, HALL, ASPECT) == ""
    assert glb_frame_list_text(SHOT12, HALL, None) == ""
    assert glb_frame_list_text(SHOT12, HALL, 0) == ""
    # 坏物体盒逐个跳过，不连带丢掉整段
    assert glb_frame_list_text(SHOT12, [{"name": "坏数据", "kind": KIND_MAJOR}], ASPECT) == ""
    assert glb_frame_list_text(SHOT12, "不是列表", ASPECT) == ""
    mixed = [{"name": "坏数据", "kind": KIND_MAJOR}] + HALL
    assert build_frame_list(SHOT12, mixed, ASPECT)["text"] == SHOT12_TEXT


def test_exception_returns_empty(monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("规则炸了")

    monkeypatch.setattr(frame_list, "build_frame_list", boom)
    assert glb_frame_list_text(SHOT12, HALL, ASPECT) == ""


# ==================== 接进构图指令 ====================
SHOT12_CODE = "setCamera(2, 1.4, -2.9, 1.05, 1.5, -1.6, 45);"
SHOT12_WITH_ACTOR = (
    "startScene('余杭县衙大堂');\n"
    "makeActor('宋怀远', 1.6, 0.1, {facing: 0, pose: 1});\n" + SHOT12_CODE
)


def test_background_segment_appends_frame_list_before_closing_sentence():
    facts = {"in_frame_blocks": [], "actor_backdrops": [{"name": "郑虎", "backdrop": "布景缺口"}], "behind_camera": []}
    old = "【机位朝向与背景】郑虎身后的背景是布景缺口。画面描述与本段冲突时以本段为准。"
    assert background_segment_text(facts) == old
    assert background_segment_text(facts, frame_list="   ") == old        # 空白清单 = 老行为
    text = background_segment_text(facts, frame_list=FRAME_LIST_LEAD + "画面里应有——木柱在画面中部。")
    assert text == (
        "【机位朝向与背景】郑虎身后的背景是布景缺口；"
        + FRAME_LIST_LEAD + "画面里应有——木柱在画面中部。画面描述与本段冲突时以本段为准。"
    )


def test_directive_is_byte_identical_without_boxes(monkeypatch):
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_DERIVED_FACTS_ENABLED", True)
    for code in (SHOT12_WITH_ACTOR, SHOT12_CODE):
        plain, _, _ = build_directive_for_scene(code, [], aspect=ASPECT)
        assert build_directive_for_scene(code, [], aspect=ASPECT, glb_boxes=None)[0] == plain
        assert build_directive_for_scene(code, [], aspect=ASPECT, glb_boxes=[])[0] == plain
        assert build_directive_for_scene(code, [], aspect=ASPECT, glb_boxes=[HALL[2]])[0] == plain  # 只有围护结构：没有可列的
    plain, _, _ = build_directive_for_scene(SHOT12_WITH_ACTOR, [], aspect=ASPECT)
    assert plain and "本镜入画清单" not in plain


def test_directive_carries_frame_list_for_glb_scene(monkeypatch):
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_DERIVED_FACTS_ENABLED", True)
    directive, _, _ = build_directive_for_scene(SHOT12_WITH_ACTOR, [], aspect=ASPECT, glb_boxes=HALL)
    assert directive.count("【机位朝向与背景】") == 1 and SHOT12_TEXT in directive
    assert "宋怀远身后的背景是布景缺口；" + SHOT12_TEXT + "画面描述与本段冲突时以本段为准。" in directive


def test_empty_shot_still_gets_frame_list_alone(monkeypatch):
    """空镜（没有角色也没有道具）原本不出构图指令：GLB 场景的入画清单单独成段，未绑定 GLB 仍然不出。"""
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_DERIVED_FACTS_ENABLED", True)
    assert build_directive_for_scene(SHOT12_CODE, [], aspect=ASPECT)[0] is None
    directive, _, _ = build_directive_for_scene(SHOT12_CODE, [], aspect=ASPECT, glb_boxes=HALL)
    assert directive == "【机位朝向与背景】" + SHOT12_TEXT + "画面描述与本段冲突时以本段为准。"


def test_empty_shot_without_frame_list_still_gets_no_directive(monkeypatch):
    """体块世界（非 GLB）空镜：有派生事实也不出构图指令。

    入画清单为空时不该把【机位朝向与背景】段单独成段——未绑定 GLB 的场景
    空镜原本不出指令，不能因为有入画大件 / 机位身后清单就改行为。
    """
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_DERIVED_FACTS_ENABLED", True)
    code = (
        "makeStage('后墙', 6, 0.2, 0, -2, {h: 2.8});\n"
        "makeStage('长桌', 2.0, 1.0, 0, -1.2, {h: 1.0});\n"
        "setCamera(0, 1.6, 3, 0, 1.2, 0, 45);"
    )
    assert build_directive_for_scene(code, [], aspect=ASPECT)[0] is None


def test_directive_without_frame_list_when_derived_facts_disabled(monkeypatch):
    """派生事实总开关关着时清单也不下发（清单是【机位朝向与背景】段的一部分）。"""
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_DERIVED_FACTS_ENABLED", False)
    directive, _, _ = build_directive_for_scene(SHOT12_WITH_ACTOR, [], aspect=ASPECT, glb_boxes=HALL)
    assert directive and "本镜入画清单" not in directive
