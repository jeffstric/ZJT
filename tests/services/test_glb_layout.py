# -*- coding: utf-8 -*-
"""GLB 场景布局读取（services/storyboard_spatial/glb_layout.py）单测。

用内存里拼出的最小 GLB（JSON 块 + 空 BIN 块）覆盖 3D 编辑器导出器的结构：
无名根节点 → 具名物体节点 → mesh_N 子网格；节点变换覆盖 matrix 与 TRS 两种写法。
物体名与尺寸取自真机场景（余杭县衙大堂、苕溪边废弃茶寮、老街巷口等）。
"""
import json
import re
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from config.constant import SpatialPromptConstants
from services.storyboard_spatial import glb_layout
from services.storyboard_spatial.glb_layout import (
    KIND_DOOR,
    KIND_FIXTURE,
    KIND_MAJOR,
    KIND_MINOR,
    KIND_PILLAR,
    KIND_RAIL,
    KIND_SHELL,
    KIND_SIGN,
    KIND_WINDOW,
    classify_box,
    display_label,
    load_glb_boxes,
    load_location_glb_boxes,
    parse_glb_boxes,
)

GLB_MAGIC = 0x46546C67          # 'glTF'
CHUNK_JSON = 0x4E4F534A         # 'JSON'
CHUNK_BIN = 0x004E4942          # 'BIN'

HALL_NAMES = ["地板", "左侧前木柱", "门_左侧2", "右侧储物边柜"]


def _chunk(kind, payload):
    return struct.pack("<II", len(payload), kind) + payload + b" " * (-len(payload) % 4)


def _glb(doc):
    body = _chunk(CHUNK_JSON, json.dumps(doc, ensure_ascii=False).encode("utf-8"))
    body += _chunk(CHUNK_BIN, b"\x00\x00\x00\x00")
    return struct.pack("<III", GLB_MAGIC, 2, 12 + len(body)) + body


def _doc():
    """一个房间四件物体：matrix 写法的地板、带 mesh_N 子网格的柱子、TRS 写法转了 90° 的门、一个柜子。"""
    return {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [
            {"children": [1, 2, 4, 5]},                                              # 0 无名根
            {"name": "地板", "matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, -0.025, 0, 1], "mesh": 0},
            {"name": "左侧前木柱", "translation": [-2.4, 1.9, 0.0], "mesh": 1, "children": [3]},
            {"name": "mesh_3", "mesh": 2},                                          # 3 柱子的子网格
            {"name": "门_左侧2", "translation": [1.0, 1.0, 3.0],                    # 4 绕 Y 轴转 90°
             "rotation": [0.0, 0.7071068, 0.0, 0.7071068], "mesh": 3},
            {"name": "右侧储物边柜", "translation": [-3.5, 0.92, -4.78], "mesh": 4},
        ],
        "meshes": [{"primitives": [{"attributes": {"POSITION": i}}]} for i in range(5)],
        "accessors": [
            {"type": "VEC3", "min": [-4.0, 0.0, -6.0], "max": [4.0, 0.05, 6.0]},
            {"type": "VEC3", "min": [-0.225, -1.9, -0.225], "max": [0.225, 1.9, 0.225]},
            {"type": "VEC3", "min": [-0.1, -2.0, -0.1], "max": [0.1, -1.9, 0.1]},
            {"type": "VEC3", "min": [-0.5, -1.0, -0.05], "max": [0.5, 1.0, 0.05]},
            {"type": "VEC3", "min": [-0.625, -0.92, -0.27], "max": [0.625, 0.92, 0.27]},
        ],
    }


# ==================== 解析 ====================
def test_parse_merges_child_mesh_and_applies_node_transforms():
    boxes = parse_glb_boxes(_glb(_doc()))
    assert [box["name"] for box in boxes] == HALL_NAMES        # 节点顺序 = 编辑器里的物件顺序
    floor, pillar, door, cabinet = boxes
    for box in boxes:
        assert set(box) >= {
            "name", "label", "kind", "min_x", "max_x", "min_z", "max_z", "y", "h", "w", "d", "cx", "cz",
        }
    # matrix 是列主序 16 元素：平移在第 12~14 位
    assert (floor["kind"], floor["label"], floor["y"], floor["h"]) == (KIND_SHELL, "地板", -0.025, 0.05)
    assert (floor["min_x"], floor["max_x"], floor["min_z"], floor["max_z"]) == (-4.0, 4.0, -6.0, 6.0)
    assert (floor["w"], floor["d"]) == (8.0, 12.0)
    # mesh_N 子网格在柱脚往下多出 0.1：并进所属的具名节点，自己不算一件物体
    assert (pillar["kind"], pillar["label"]) == (KIND_PILLAR, "西侧前木柱")
    assert (pillar["min_x"], pillar["max_x"]) == pytest.approx((-2.625, -2.175))
    assert (pillar["min_z"], pillar["max_z"]) == pytest.approx((-0.225, 0.225))
    assert (pillar["y"], pillar["h"]) == pytest.approx((-0.1, 3.9))
    assert (pillar["cx"], pillar["cz"]) == pytest.approx((-2.4, 0.0))
    # TRS 写法 + 绕 Y 轴 90°：1.0 宽的门变成沿 Z 方向
    assert (door["kind"], door["label"]) == (KIND_DOOR, "东侧门")
    assert (door["min_x"], door["max_x"]) == pytest.approx((0.95, 1.05))
    assert (door["min_z"], door["max_z"]) == pytest.approx((2.5, 3.5))
    assert (door["y"], door["h"]) == pytest.approx((0.0, 2.0))
    # 名字写的是「右侧」、坐标在西半边（以地板中轴为基准）：按坐标叫西侧
    assert (cabinet["kind"], cabinet["label"]) == (KIND_MAJOR, "西侧储物边柜")
    assert (cabinet["min_x"], cabinet["max_x"]) == pytest.approx((-4.125, -2.875))
    assert (cabinet["w"], cabinet["d"], cabinet["h"]) == pytest.approx((1.25, 0.54, 1.84))


def test_parse_without_scene_uses_parentless_nodes():
    doc = {
        "nodes": [{"name": "旧木方桌", "translation": [0.02, 0.375, -0.24], "mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "accessors": [{"type": "VEC3", "min": [-0.45, -0.375, -0.8], "max": [0.45, 0.375, 0.8]}],
    }
    boxes = parse_glb_boxes(_glb(doc))
    assert len(boxes) == 1
    assert (boxes[0]["label"], boxes[0]["kind"]) == ("旧木方桌", KIND_MAJOR)
    assert (boxes[0]["y"], boxes[0]["h"]) == pytest.approx((0.0, 0.75))


def test_parse_skips_nodes_without_usable_mesh():
    doc = _doc()
    doc["nodes"].append({"name": "空节点"})                                   # 没有 mesh
    doc["nodes"].append({"name": "坏网格", "mesh": 99})                        # mesh 下标越界
    doc["nodes"][0]["children"] += [6, 7]
    assert [box["name"] for box in parse_glb_boxes(_glb(doc))] == HALL_NAMES


def test_parse_without_nodes_returns_empty():
    assert parse_glb_boxes(_glb({"asset": {"version": "2.0"}})) == []


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"glTF",
        b"<html>not a glb</html>",
        struct.pack("<III", GLB_MAGIC, 2, 20) + struct.pack("<II", 4, CHUNK_BIN) + b"\x00\x00\x00\x00",
        struct.pack("<III", GLB_MAGIC, 2, 24) + struct.pack("<II", 8, CHUNK_JSON) + b"{oops}  ",
    ],
    ids=["空", "过短", "魔数不对", "缺JSON块", "JSON损坏"],
)
def test_parse_rejects_invalid_glb(data):
    with pytest.raises(ValueError):
        parse_glb_boxes(data)


# ==================== 分类 ====================
@pytest.mark.parametrize(
    "name,w,d,h,kind",
    [
        ("门_入户", 0.9, 0.15, 2.0, KIND_DOOR),
        ("顶部卷帘门", 3.5, 0.15, 0.7, KIND_DOOR),
        ("右侧前木柱", 0.45, 0.45, 3.8, KIND_PILLAR),
        ("左墙木格窗", 1.2, 0.07, 1.2, KIND_WINDOW),
        ("肃静牌", 0.1, 0.25, 1.6, KIND_SIGN),
        ("明镜高悬牌匾", 2.4, 0.1, 0.8, KIND_SIGN),
        ("仪仗木栅栏", 0.15, 1.8, 1.1, KIND_RAIL),
        ("墙_北", 8.4, 0.2, 3.2, KIND_SHELL),
        ("左侧竹编墙", 0.1, 4.0, 2.6, KIND_SHELL),
        ("地板_室外", 24.0, 6.0, 0.1, KIND_SHELL),
        ("主位台基", 4.0, 2.2, 0.25, KIND_SHELL),
        ("店铺入口台阶", 2.0, 1.0, 0.15, KIND_SHELL),
        ("茅草棚顶", 5.5, 3.0, 0.3, KIND_SHELL),
        ("斜顶承重木梁", 1.23, 3.4, 0.2, KIND_SHELL),
        ("顶部吊灯", 0.6, 0.6, 0.3, KIND_FIXTURE),
        ("吊扇", 0.8, 0.8, 0.2, KIND_FIXTURE),
        ("知县公案桌", 2.6, 0.7, 0.85, KIND_MAJOR),
        ("铁架单人床", 1.0, 2.0, 0.6, KIND_MAJOR),
        ("桌下储物铁箱", 0.6, 0.4, 0.35, KIND_MAJOR),
        ("墙面置物架", 0.3, 1.2, 0.6, KIND_MAJOR),      # 带「墙」字但不是墙
        ("墙角旧铁桶", 0.4, 0.4, 0.5, KIND_MINOR),
        ("西侧边几", 0.5, 0.4, 0.8, KIND_MINOR),
        ("木椅", 0.48, 0.42, 0.87, KIND_MINOR),
    ],
)
def test_classify_box(name, w, d, h, kind):
    assert classify_box(name, w, d, h) == kind


def test_classify_box_major_threshold_follows_constant(monkeypatch):
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_FRAME_LIST_MAJOR_MIN_M", 1.0)
    assert classify_box("知县公案桌", 0.9, 0.7, 0.85) == KIND_MINOR
    assert classify_box("知县公案桌", 1.2, 0.7, 0.85) == KIND_MAJOR


# ==================== 成文名 ====================
@pytest.mark.parametrize(
    "name,center_x,expected",
    [
        ("左侧肃静牌", None, "西侧肃静牌"),
        ("右侧肃静牌", None, "东侧肃静牌"),
        ("门_左侧4", None, "西侧门"),
        ("窗_5_8", None, "窗"),
        ("塑料矮凳_1", None, "塑料矮凳"),
        ("前侧烧焦木柱_copy", None, "前侧烧焦木柱"),
        ("木椅", None, "木椅"),
        ("左墙木格窗", -2.0, "西墙木格窗"),
        ("通风窗_左1", 1.94, "东侧通风窗"),
        ("左侧抽屉边柜", 1.3, "东侧抽屉边柜"),       # 名字写「左侧」、坐标在东半边：按坐标
        ("右侧牌", 0.1, "东侧牌"),                   # 贴着房间中轴：按编辑器约定（左 = 西）
    ],
)
def test_display_label(name, center_x, expected):
    assert display_label(name, center_x) == expected


def test_display_label_side_uses_room_axis_origin():
    assert display_label("左侧民居木门", center_x=-5.4, origin_x=3.0) == "西侧民居木门"
    assert display_label("左侧民居木门", center_x=1.4, origin_x=1.2) == "西侧民居木门"    # 离中轴不足 0.3 米
    assert display_label("左侧民居木门", center_x=2.0, origin_x=1.2) == "东侧民居木门"


# ==================== 读取与缓存 ====================
@pytest.fixture
def upload_dir(tmp_path, monkeypatch):
    root = tmp_path / "upload"
    (root / "scene" / "glb").mkdir(parents=True)
    monkeypatch.setattr(glb_layout, "get_upload_dir", lambda: str(root))
    glb_layout._glb_box_cache.clear()
    yield root
    glb_layout._glb_box_cache.clear()


def test_load_reads_file_and_refreshes_when_file_changes(upload_dir):
    local = upload_dir / "scene" / "glb" / "a.glb"
    local.write_bytes(_glb(_doc()))
    boxes = load_glb_boxes("/upload/scene/glb/a.glb")
    assert [box["name"] for box in boxes] == HALL_NAMES

    again = load_glb_boxes("/upload/scene/glb/a.glb")
    assert again == boxes and again is not boxes        # 缓存命中，但每次给副本
    again[0]["name"] = "改坏了"
    assert load_glb_boxes("/upload/scene/glb/a.glb")[0]["name"] == "地板"

    # 文件重新保存（只剩地板）：按 mtime + size 判定失效后重读
    doc = _doc()
    doc["nodes"] = doc["nodes"][:2]
    doc["scenes"] = [{"nodes": [1]}]
    local.write_bytes(_glb(doc))
    assert [box["name"] for box in load_glb_boxes("/upload/scene/glb/a.glb")] == ["地板"]


def test_load_accepts_absolute_url_with_same_path(upload_dir):
    (upload_dir / "scene" / "glb" / "a.glb").write_bytes(_glb(_doc()))
    assert load_glb_boxes("http://127.0.0.1:1/upload/scene/glb/a.glb?v=2") is not None   # 不发请求，只取路径


@pytest.mark.parametrize(
    "url",
    [
        None, "", "   ",
        "/upload/scene/glb/missing.glb",
        "/upload/scene/glb/a.png",
        "/upload/../secret.glb",
        "/upload/scene/glb/..\\secret.glb",
        "upload\\scene\\glb\\a.glb",
        "/assets/scene/glb/a.glb",
        "scene/glb/a.glb",
    ],
    ids=["None", "空串", "空白", "文件不存在", "后缀不对", "目录穿越", "反斜杠穿越", "反斜杠路径", "不在upload下", "相对路径"],
)
def test_load_fail_open(upload_dir, url):
    assert load_glb_boxes(url) is None


@pytest.fixture
def asset_dir(tmp_path, monkeypatch):
    """/assets/scenes/ 形态：项目根下的 web/assets/scenes（随仓库分发的现成房间）。"""
    root = tmp_path / "web" / "assets" / "scenes"
    root.mkdir(parents=True)
    monkeypatch.setattr(glb_layout, "get_project_path", lambda relative="": str(tmp_path / relative))
    glb_layout._glb_box_cache.clear()
    yield root
    glb_layout._glb_box_cache.clear()


def test_load_reads_asset_scenes_url(asset_dir):
    """/assets/scenes/… 是项目里 GLB 绑定的标准形态（前端注册表与 MCP 入口都用它）。"""
    (asset_dir / "a.glb").write_bytes(_glb(_doc()))
    assert [box["name"] for box in load_glb_boxes("/assets/scenes/a.glb")] == HALL_NAMES
    assert load_glb_boxes("assets/scenes/a.glb") is not None                        # 无前导斜杠同口径
    assert load_glb_boxes("http://127.0.0.1:1/assets/scenes/a.glb?v=2") is not None  # 只取路径，不发请求


@pytest.mark.parametrize(
    "url",
    [
        "/assets/scenes/missing.glb",
        "/assets/scenes/a.png",
        "/assets/scenes/../secret.glb",
        "/assets/scenes/..\\secret.glb",
        "/assets/scene/glb/a.glb",
        "/assets/puppet/manny_mannequin.glb",
        "/assets/scenes",
    ],
    ids=["文件不存在", "后缀不对", "目录穿越", "反斜杠穿越", "目录名不是 scenes", "不在 scenes 下", "只有目录"],
)
def test_asset_scenes_fail_open(asset_dir, url):
    assert load_glb_boxes(url) is None


def test_load_invalid_content_is_cached_as_missing(upload_dir):
    local = upload_dir / "scene" / "glb" / "bad.glb"
    local.write_bytes(b"not a glb at all")
    assert load_glb_boxes("/upload/scene/glb/bad.glb") is None
    assert load_glb_boxes("/upload/scene/glb/bad.glb") is None
    assert len(glb_layout._glb_box_cache) == 1
    assert next(iter(glb_layout._glb_box_cache.values()))[1] is None


def test_load_never_raises(upload_dir, monkeypatch):
    def boom(_url):
        raise RuntimeError("disk error")

    monkeypatch.setattr(glb_layout, "_load_glb_boxes", boom)
    assert load_glb_boxes("/upload/scene/glb/a.glb") is None


def test_cache_is_bounded(upload_dir, monkeypatch):
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_FRAME_LIST_CACHE_MAX", 2)
    doc = _doc()
    for name in ("a", "b", "c"):
        (upload_dir / "scene" / "glb" / f"{name}.glb").write_bytes(_glb(doc))
        assert load_glb_boxes(f"/upload/scene/glb/{name}.glb")
    assert len(glb_layout._glb_box_cache) == 2


# ==================== 场景入口 ====================
def test_location_entry_point(upload_dir, monkeypatch):
    (upload_dir / "scene" / "glb" / "a.glb").write_bytes(_glb(_doc()))
    row = SimpleNamespace(id=13, name="余杭县衙大堂", glb_url="/upload/scene/glb/a.glb")

    assert load_location_glb_boxes({"glb_url": ""}) is None            # 未绑定
    assert load_location_glb_boxes({"glb_url": "abc"}) is None         # 脏 glb_url：只丢绑定
    assert load_location_glb_boxes({}) is None
    assert load_location_glb_boxes(SimpleNamespace(id=7, name="未绑定场景")) is None
    assert load_location_glb_boxes("/upload/scene/glb/a.glb") is None  # 不是场景行：fail-open

    boxes = load_location_glb_boxes(row)                               # LocationModel 行对象
    assert [box["label"] for box in boxes] == ["地板", "西侧前木柱", "东侧门", "西侧储物边柜"]
    assert load_location_glb_boxes({"glb_url": "/upload/scene/glb/a.glb"})   # to_dict 结果


def test_module_does_not_depend_on_model_layer():
    """纯几何模块（three_composition）导入本模块：不该被迫加载模型层与数据库配置。"""
    source = Path(glb_layout.__file__).read_text(encoding="utf-8")
    assert not re.search(r"^\s*(?:from|import)\s+model\b", source, re.M)
