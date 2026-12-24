# -*- coding: utf-8 -*-
"""GLB 场景「3D 场景平面图」（services/storyboard_spatial/plan_figure.py）单测。

几何取余杭县衙大堂（场景库 13）的真实物体盒与分镜 12 的机位。重点钉住两件事：
「图的上方 = 画面深处、左右与成图一致」——这两条一旦画反，平面图就会和构图指令、
入画清单打架；以及产物按内容寻址（机位、人物、画法版本一变就是另一张图）。
"""
import os
import re

import pytest
from PIL import Image

from config.constant import SpatialPromptConstants, StoryboardFeatureFlags
from services.storyboard_spatial import plan_figure
from services.storyboard_spatial.plan_figure import (
    PLAN_SUBDIR,
    SHOT_PLAN_LEGEND_TYPE,
    SHOT_PLAN_SOURCE_TYPE,
    build_shot_plan_item,
    ensure_plan_figure_url,
    has_shot_plan_item,
    render_plan_figure,
)

ASPECT = 16 / 9
WALL = (45, 45, 45)


def _box(name, kind, min_x, max_x, min_z, max_z, label=None, h=1.0):
    return {"name": name, "label": label or name, "kind": kind, "h": h,
            "min_x": min_x, "max_x": max_x, "min_z": min_z, "max_z": max_z}


HALL = [
    _box("地板", "shell", -4.0, 4.0, -6.0, 6.0, h=0.05),
    _box("墙_北", "shell", -4.0, 4.0, -6.0, -6.0, h=4.5),
    _box("墙_南", "shell", -4.0, 4.0, 6.0, 6.0, h=4.5),
    _box("墙_西", "shell", -4.0, -4.0, -6.0, 6.0, h=4.5),
    _box("墙_东", "shell", 4.0, 4.0, -6.0, 6.0, h=4.5),
    _box("知县公案桌", "major", -1.30, 1.30, -3.55, -2.85, h=0.85),
    _box("知县官帽椅", "major", -0.32, 0.32, -4.20, -3.60, h=1.09),
    _box("主位台基", "shell", -2.00, 2.00, -4.30, -2.10, h=0.25),
    _box("西侧前木柱", "pillar", -2.70, -2.25, -0.22, 0.22, h=3.8),
    _box("东侧中木柱", "pillar", 1.92, 2.32, -2.70, -2.30, h=3.8),
    _box("西侧肃静牌", "sign", -2.35, -2.25, -1.62, -1.38, h=1.6),
    _box("后方侧门", "door", 2.05, 2.95, -5.94, -5.79, h=2.0),
    _box("顶部吊灯", "fixture", 0.7, 1.3, -0.1, 0.5, h=0.3),
]
SHOT12 = {"eye": [2.0, 1.4, -2.9], "target": [1.05, 1.5, -1.6], "fov": 45.0}

# 朝北拍的简单房间：一红一绿两块小物分别在机位左前方、右前方
CAM_NORTH = {"eye": [0.0, 1.5, 0.0], "target": [0.0, 1.5, -1.0], "fov": 45.0}
CAM_EAST = {"eye": [0.0, 1.5, 0.0], "target": [1.0, 1.5, 0.0], "fov": 45.0}
ROOM = (
    HALL[:5]
    + [_box("北侧立牌", "sign", -2.1, -2.0, -3.1, -2.9), _box("前门", "door", 2.0, 2.1, -3.1, -2.9)]
)


def _image(data):
    assert data
    image = Image.open(__import__("io").BytesIO(data))
    image.load()
    assert image.format == "PNG"
    return image.convert("RGB")


def _is_red(pixel):
    """立牌：纯色 (176,60,60)，落在扇形里被半透明蓝色压过之后偏 (150,66,71)。"""
    r, g, b = pixel
    return r >= 140 and g <= 85 and b <= 90


def _is_green(pixel):
    """门：纯色 (86,150,96)，压过扇形后偏 (72,139,87)。"""
    r, g, b = pixel
    return g >= 120 and r <= 110 and 70 <= b <= 125 and g - r >= 35


def _is_blue(pixel):
    """机位圆点 / 朝向箭头 / 扇形描边 (31,111,235)；扇形内部是浅蓝，不算。"""
    r, g, b = pixel
    return b >= 200 and r <= 70


def _centroid(image, predicate):
    """某类像素的质心与范围；只在图形区里找（上方的标题带、下方的图例带里也有同样的颜色）。"""
    xs, ys = [], []
    for y in range(plan_figure._TITLE_PX, image.height - plan_figure._LEGEND_PX):
        for x in range(image.width):
            if predicate(image.getpixel((x, y))):
                xs.append(x)
                ys.append(y)
    assert xs, "图里找不到 %s" % (predicate.__name__,)
    return sum(xs) / len(xs), sum(ys) / len(ys), min(xs), max(xs), min(ys), max(ys)


# ==================== 出图 ====================
def test_render_returns_decodable_png_of_configured_width():
    data = render_plan_figure(SHOT12, HALL, {}, ASPECT)
    image = _image(data)
    assert image.width == SpatialPromptConstants.SPATIAL_PLAN_WIDTH_PX
    assert SpatialPromptConstants.SPATIAL_PLAN_MIN_HEIGHT_PX <= image.height <= (
        SpatialPromptConstants.SPATIAL_PLAN_MAX_HEIGHT_PX + 120
    )                                                      # 上下还有标题带与图例带
    assert len(data) < 900_000                              # 参考图，不该是几兆的大图


def test_camera_up_and_frame_left_right_match_for_north_facing_camera():
    image = _image(render_plan_figure(CAM_NORTH, ROOM, {}, ASPECT))
    camera = _centroid(image, _is_blue)
    camera_y = camera[5] - 9                               # 机位圆点在最下面（扇形与箭头都朝上）
    red, green = _centroid(image, _is_red), _centroid(image, _is_green)
    assert red[0] < image.width / 2 < green[0]              # 西侧的立牌在图左，东侧的门在图右
    assert red[1] < camera_y and green[1] < camera_y        # 机位前方的东西画在机位上方（上方 = 画面深处）


def test_plan_rotates_with_camera_so_left_right_still_matches_frame():
    """机位转向东：东北边的东西在画面左侧、东南边的在画面右侧，都画在机位上方。"""
    left = _box("东北立牌", "sign", 2.9, 3.1, -3.1, -2.9)
    right = _box("东南门", "door", 2.9, 3.1, 2.9, 3.1)
    image = _image(render_plan_figure(CAM_EAST, HALL[:5] + [left, right], {}, ASPECT))
    camera_y = _centroid(image, _is_blue)[5] - 9
    red, green = _centroid(image, _is_red), _centroid(image, _is_green)
    assert red[0] < image.width / 2 < green[0]
    assert red[1] < camera_y and green[1] < camera_y


def test_object_behind_camera_is_drawn_below_camera_dot():
    behind = _box("机位身后的门", "door", -0.45, 0.45, 2.85, 3.0)
    image = _image(render_plan_figure(CAM_NORTH, HALL[:5] + [behind], {}, ASPECT))
    assert _centroid(image, _is_green)[1] > _centroid(image, _is_blue)[5] - 9


def test_walls_are_drawn_as_thin_lines_not_filled_room():
    """墙是零厚度的面，平面图又转了角度：用屏幕外接矩形画会把整个房间涂成墙色。"""
    image = _image(render_plan_figure(SHOT12, HALL, {}, ASPECT))
    wall_pixels = sum(
        1 for y in range(plan_figure._TITLE_PX, image.height - plan_figure._LEGEND_PX)
        for x in range(image.width) if image.getpixel((x, y)) == WALL
    )
    assert 0 < wall_pixels < image.width * image.height * 0.25


def test_fixture_and_none_role_shell_are_not_drawn():
    data = render_plan_figure(SHOT12, HALL + [_box("斜顶承重木梁", "shell", 0.2, 1.4, -2.2, 1.2, h=0.2)], {}, ASPECT)
    assert data and _image(data).size[0] == SpatialPromptConstants.SPATIAL_PLAN_WIDTH_PX


def test_invalid_camera_returns_none():
    assert render_plan_figure({}, HALL, {}, ASPECT) is None
    assert render_plan_figure({"eye": [0, 1, 0], "target": [0, 1, 0], "fov": 45}, HALL, {}, ASPECT) is None
    assert render_plan_figure({"eye": [0, 1, 0], "target": [0, 1, -1], "fov": 0}, HALL, {}, ASPECT) is None
    assert render_plan_figure(SHOT12, HALL, {}, None) is None


def test_bad_boxes_and_actors_are_skipped():
    boxes = [None, "x", {"name": "坏数据", "kind": "major"}, _box("nan桌", "major", float("nan"), 1, 0, 1)] + HALL
    actors = {"郑虎": (1.0, -1.0), "坏站位": ("a", 1), "坏长度": (1.0,)}
    image = _image(render_plan_figure(SHOT12, boxes, actors, ASPECT))
    assert image.size[0] == SpatialPromptConstants.SPATIAL_PLAN_WIDTH_PX


def test_font_missing_still_renders_without_text(monkeypatch):
    monkeypatch.setattr(plan_figure, "_font", lambda _size: None)
    image = _image(render_plan_figure(SHOT12, HALL, {"郑虎": (1.0, -1.0)}, ASPECT))
    assert _centroid(image, _is_blue)                          # 图照出，只是没有文字


# ==================== 名字不叠字 ====================
# 分镜 12 / 14 的真实几何：大堂 GLB 的 26 个物体盒 + 机位 + 三人站位。分镜 14 里宋怀远
# 站在机位与公案桌之间，名字紧邻的四个位置都被占——2026-12-19 这张图上「宋怀远」
# 叠在了「知县公案桌」上。
SHOT14 = {"eye": [1.59, 1.4, -1.61], "target": [0.05, 1.5, -0.6], "fov": 45.0}
ACTORS12 = {"郑虎": (0.0, -3.8), "钱家管事": (0.0, -1.15), "宋怀远": (1.05, -1.6)}
ACTORS14 = {"郑虎": (0.0, -2.1), "钱家管事": (0.0, -0.5), "宋怀远": (1.05, -1.6)}
HALL_REAL = [
    _box("地板", "shell", -4.0, 4.0, -6.0, 6.0, h=0.05),
    _box("墙_北", "shell", -4.0, 4.0, -6.0, -6.0, h=4.5),
    _box("墙_南", "shell", -4.0, 4.0, 6.0, 6.0, h=4.5),
    _box("墙_西", "shell", -4.0, -4.0, -6.0, 6.0, h=4.5),
    _box("墙_东", "shell", 4.0, 4.0, -6.0, 6.0, h=4.5),
    _box("知县公案桌", "major", -1.3, 1.3, -3.55, -2.85, h=0.85),
    _box("知县官帽椅", "major", -0.325, 0.325, -4.2, -3.6, h=1.089),
    _box("主位台基", "shell", -2.0, 2.0, -4.3, -2.1, h=0.25),
    _box("左侧前木柱", "pillar", -2.696, -2.246, -0.225, 0.225, "西侧前木柱", h=3.8),
    _box("左侧中木柱", "pillar", -2.576, -2.176, -2.7, -2.3, "西侧中木柱", h=3.8),
    _box("左侧后木柱", "pillar", -2.39, -2.01, -4.69, -4.31, "西侧后木柱", h=3.8),
    _box("右侧前木柱", "pillar", 1.844, 2.294, -0.225, 0.225, "东侧前木柱", h=3.8),
    _box("右侧中木柱", "pillar", 1.919, 2.319, -2.7, -2.3, "东侧中木柱", h=3.8),
    _box("右侧后木柱", "pillar", 2.01, 2.39, -4.69, -4.31, "东侧后木柱", h=3.8),
    _box("左侧肃静牌", "sign", -2.35, -2.25, -1.625, -1.375, "西侧肃静牌", h=1.6),
    _box("左侧回避牌", "sign", -2.394, -2.294, -2.036, -1.786, "西侧回避牌", h=1.6),
    _box("右侧肃静牌", "sign", 1.898, 1.998, -1.963, -1.713, "东侧肃静牌", h=1.6),
    _box("右侧回避牌", "sign", 1.859, 1.959, -1.625, -1.375, "东侧回避牌", h=1.6),
    _box("左侧仪仗木栅栏", "rail", -2.546, -2.396, -2.369, -0.569, "西侧仪仗木栅栏", h=1.1),
    _box("右侧仪仗木栅栏", "rail", 2.134, 2.284, -2.223, -0.423, "东侧仪仗木栅栏", h=1.1),
    _box("左侧储物边柜", "major", -4.125, -2.875, -5.05, -4.51, "西侧储物边柜", h=1.845),
    _box("左侧边几", "minor", -3.05, -2.55, -4.9, -4.5, "西侧边几", h=0.8),
    _box("后方侧门", "door", 2.05, 2.95, -5.94, -5.79, h=2.0),
    _box("左侧高窗", "window", -4.035, -3.965, -2.8, -1.2, "西侧高窗", h=0.6),
    _box("右侧高窗", "window", 3.965, 4.035, -2.8, -1.2, "东侧高窗", h=0.6),
    _box("明镜高悬牌匾", "sign", -1.2, 1.2, -4.85, -4.75, h=0.8),
]


def _record_text(monkeypatch):
    """记下每一处写出的文字和它占的框（换算成 1 倍像素），用来查叠字。"""
    written = []
    real = plan_figure._put_text

    def spy(draw, xy, text, font, **kwargs):
        box = real(draw, xy, text, font, **kwargs)
        written.append((text, tuple(value / plan_figure._SS for value in box)))
        return box

    monkeypatch.setattr(plan_figure, "_put_text", spy)
    return written


def _cluster_boxes(image, predicate):
    """图形区里符合颜色的像素分成连通块，按像素数从多到少返回各自的外接框（1 倍像素）。

    图例带里也有同样的颜色，不在里面找；取连通块而不是整体外接框，是因为别的色块
    抗锯齿后偶尔会凑出一两个同色像素。
    """
    pixels = set()
    for y in range(plan_figure._TITLE_PX, image.height - plan_figure._LEGEND_PX):
        for x in range(image.width):
            if predicate(image.getpixel((x, y))):
                pixels.add((x, y))
    clusters = []
    while pixels:
        queue, cluster = [pixels.pop()], []
        while queue:
            point = queue.pop()
            cluster.append(point)
            for neighbor in ((point[0] + 1, point[1]), (point[0] - 1, point[1]), (point[0], point[1] + 1), (point[0], point[1] - 1)):
                if neighbor in pixels:
                    pixels.remove(neighbor)
                    queue.append(neighbor)
        clusters.append(cluster)
    clusters = [cluster for cluster in clusters if len(cluster) >= 20]
    assert clusters, "图里找不到 %s 的色块" % (predicate.__name__,)
    return sorted(
        ((min(p[0] for p in cluster), min(p[1] for p in cluster), max(p[0] for p in cluster), max(p[1] for p in cluster), len(cluster))
         for cluster in clusters),
        key=lambda item: item[4], reverse=True,
    )


def _is_color(color):
    def predicate(pixel):
        return all(abs(pixel[index] - color[index]) <= 6 for index in range(3))
    predicate.__name__ = "color_%d_%d_%d" % color
    return predicate


@pytest.mark.parametrize("camera, actors", [(SHOT12, ACTORS12), (SHOT14, ACTORS14)])
def test_names_never_overprint_each_other_or_the_dots(monkeypatch, camera, actors):
    written = _record_text(monkeypatch)
    image = _image(render_plan_figure(camera, HALL_REAL, actors, ASPECT))
    texts = [text for text, _box in written]
    assert "机位" in texts and set(actors) <= set(texts)       # 圆点的名字一个都不能丢
    assert "知县公案桌" in texts                                # 名字让位不能把家具名让没了
    for index, (text_a, box_a) in enumerate(written):
        for text_b, box_b in written[index + 1:]:
            assert not plan_figure._overlap(box_a, box_b), "「%s」与「%s」叠字" % (text_a, text_b)
    desk = _cluster_boxes(image, _is_color(plan_figure._KIND_STYLE["major"][0]))[0][:4]   # 最大的家具色块 = 公案桌
    for color in plan_figure._ACTOR_COLORS[:len(actors)]:
        dot = _cluster_boxes(image, _is_color(color))[0][:4]
        for text, box in written:
            assert not plan_figure._overlap(box, dot), "「%s」压住了人物圆点" % text
            if text in actors:
                assert not plan_figure._overlap(box, desk), "「%s」压在了公案桌上" % text


def test_ring_spot_finds_the_nearest_free_place_and_its_anchor():
    center, dot = (200.0, 200.0), (192.0, 192.0, 208.0, 208.0)
    right_taken = (220.0, 0.0, 400.0, 400.0)                  # 右边整片都被占
    spot, anchor = plan_figure._ring_spot(center, 80, 30, [right_taken, dot], (0.0, 0.0, 1000.0, 1000.0))
    assert spot[2] <= 220.0 - 2 * plan_figure._SS and spot[3] <= 1000.0
    assert not plan_figure._overlap(spot, dot)                # 不盖住圆点自己
    assert anchor == (min(max(center[0], spot[0]), spot[2]), min(max(center[1], spot[1]), spot[3]))
    assert abs(anchor[0] - center[0]) + abs(anchor[1] - center[1]) < 80    # 由近及远：找到的是最近的一块


def test_ring_spot_gives_up_when_nothing_is_free():
    whole = (0.0, 0.0, 1000.0, 1000.0)
    assert plan_figure._ring_spot((200.0, 200.0), 80, 30, [whole], whole) is None
    assert plan_figure._ring_spot((200.0, 200.0), 2000, 30, [], whole) is None    # 字比可用范围还宽


# ==================== 落盘（内容寻址）====================
@pytest.fixture
def upload_dir(tmp_path, monkeypatch):
    root = tmp_path / "upload"
    monkeypatch.setattr(plan_figure, "get_upload_dir", lambda: str(root))
    return root


def test_ensure_writes_once_and_reuses_the_same_file(upload_dir, monkeypatch):
    spy = []
    real = plan_figure.render_plan_figure
    monkeypatch.setattr(plan_figure, "render_plan_figure", lambda *a, **k: spy.append(1) or real(*a, **k))

    url = ensure_plan_figure_url(SHOT12, HALL, {}, ASPECT)
    assert re.fullmatch(r"/upload/%s/plan_[0-9a-f]{20}\.png" % PLAN_SUBDIR, url)
    local = upload_dir / PLAN_SUBDIR / os.path.basename(url)
    assert _image(local.read_bytes()).size[0] == SpatialPromptConstants.SPATIAL_PLAN_WIDTH_PX
    assert len(spy) == 1

    assert ensure_plan_figure_url(SHOT12, HALL, {}, ASPECT) == url
    assert len(spy) == 1                                      # 内容相同：直接复用，不再画
    local.write_bytes(b"reused")
    assert ensure_plan_figure_url(SHOT12, HALL, {}, ASPECT) == url and local.read_bytes() == b"reused"

    assert ensure_plan_figure_url(SHOT12, HALL, {"郑虎": (1.0, -1.0)}, ASPECT) != url   # 人物站位变了
    assert ensure_plan_figure_url(SHOT12, HALL, {"郑虎": (2.0, -1.0)}, ASPECT) != url
    assert len(spy) == 3
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_PLAN_VERSION", SpatialPromptConstants.SPATIAL_PLAN_VERSION + 1)
    assert ensure_plan_figure_url(SHOT12, HALL, {}, ASPECT) != url                    # 画法版本变了
    assert ensure_plan_figure_url(SHOT12, HALL, {}, 9 / 16) != url                    # 画幅变了
    assert len(list((upload_dir / PLAN_SUBDIR).iterdir())) == 5
    assert not [name for name in os.listdir(upload_dir / PLAN_SUBDIR) if name.endswith(".tmp")]


def test_ensure_fails_open(monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("Pillow 坏了")

    monkeypatch.setattr(plan_figure, "render_plan_figure", boom)
    assert ensure_plan_figure_url(SHOT12, HALL, {}, ASPECT) is None
    assert ensure_plan_figure_url({}, HALL, {}, ASPECT) is None


# ==================== 分镜入口 ====================
BOUND = {"id": 13, "name": "余杭县衙大堂", "glb_url": "/upload/scene/glb/scene_glb_x.glb"}
UNBOUND = {"id": 7, "name": "未绑定场景", "glb_url": ""}
SHOT12_CODE = "setCamera(2, 1.4, -2.9, 1.05, 1.5, -1.6, 45);"


def test_build_item_for_glb_scene(upload_dir):
    item = build_shot_plan_item(BOUND, SHOT12_CODE, [], ASPECT, glb_boxes=HALL)
    assert item == {
        "type": SHOT_PLAN_LEGEND_TYPE, "source_type": SHOT_PLAN_SOURCE_TYPE,
        "name": "", "label": SHOT_PLAN_LEGEND_TYPE, "url": item["url"],
    }
    assert item["url"].startswith("/upload/three_plan/plan_")
    assert has_shot_plan_item([item]) and not has_shot_plan_item([{"source_type": "shot_top_view"}])
    assert not has_shot_plan_item([]) and not has_shot_plan_item(None)


def test_build_item_loads_boxes_from_location_when_not_given(upload_dir, monkeypatch):
    monkeypatch.setattr(plan_figure, "load_location_glb_boxes", lambda location: HALL if location is BOUND else None)
    assert build_shot_plan_item(BOUND, SHOT12_CODE, [], ASPECT)
    assert build_shot_plan_item(BOUND, SHOT12_CODE, [], ASPECT, glb_boxes=[]) is None    # GLB 里没有可用物体


def test_build_item_returns_none_when_not_applicable(upload_dir, monkeypatch):
    assert build_shot_plan_item(UNBOUND, SHOT12_CODE, [], ASPECT, glb_boxes=HALL) is None   # 未绑定 GLB
    assert build_shot_plan_item(None, SHOT12_CODE, [], ASPECT, glb_boxes=HALL) is None
    assert build_shot_plan_item({"glb_url": "abc"}, SHOT12_CODE, [], ASPECT, glb_boxes=HALL) is None
    assert build_shot_plan_item(BOUND, "", [], ASPECT, glb_boxes=HALL) is None              # 没有 3D 代码
    assert build_shot_plan_item(BOUND, "makeActor('郑虎', 0, 0);", [], ASPECT, glb_boxes=HALL) is None   # 没有机位
    monkeypatch.setattr(StoryboardFeatureFlags, "SHOT_PLAN_FOR_GLB_ENABLED", False)
    assert build_shot_plan_item(BOUND, SHOT12_CODE, [], ASPECT, glb_boxes=HALL) is None    # 开关关闭：回滚
    monkeypatch.setattr(StoryboardFeatureFlags, "SHOT_PLAN_FOR_GLB_ENABLED", True)
    monkeypatch.setattr(plan_figure, "ensure_plan_figure_url", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    assert build_shot_plan_item(BOUND, SHOT12_CODE, [], ASPECT, glb_boxes=HALL) is None    # 画不出来：fail-open


def test_actors_on_chain_change_the_figure(upload_dir):
    with_actor = "makeActor('郑虎', 1.2, -1.2, {facing: 0, pose: 1});\n" + SHOT12_CODE
    chain = ["startScene('余杭县衙大堂');\nmakeActor('宋怀远', 0.4, -0.9, {facing: 0, pose: 1});"]
    plain = build_shot_plan_item(BOUND, SHOT12_CODE, [], ASPECT, glb_boxes=HALL)["url"]
    assert build_shot_plan_item(BOUND, with_actor, [], ASPECT, glb_boxes=HALL)["url"] != plain
    assert build_shot_plan_item(BOUND, SHOT12_CODE, chain, ASPECT, glb_boxes=HALL)["url"] != plain
