# -*- coding: utf-8 -*-
"""罗盘方位换算模块冒烟测试（services/storyboard_spatial/compass.py）。

约定（2026-12-18 起以 3D 场景世界元数据为准）：北=-Z、东=+X、南=+Z、西=-X；
方位角 0~360（0=北、90=东）；facing（rotation.y）0=+Z=南、90=东、180=北。
详见 docs/storyboard/spatial_3d_preview_design.md 9.2.1.1。
"""
import math

from services.storyboard_spatial.compass import (
    COMPASS_PROMPT_NOTE,
    DEFAULT_EAST_XZ,
    DEFAULT_NORTH_XZ,
    azimuth_deg,
    compass_name,
    compass_unit,
    describe_camera,
    describe_point,
    facing_compass_name,
    normalize_world_compass,
    pitch_deg,
    screen_basis,
)


def test_azimuth_cardinal_directions():
    assert azimuth_deg((0, -1), (0, 0)) == 0.0      # 北 = -Z
    assert azimuth_deg((1, 0), (0, 0)) == 90.0      # 东 = +X
    assert azimuth_deg((0, 1), (0, 0)) == 180.0     # 南 = +Z
    assert azimuth_deg((-1, 0), (0, 0)) == 270.0    # 西 = -X


def test_azimuth_diagonal_and_wrap():
    assert math.isclose(azimuth_deg((1, -1), (0, 0)), 45.0)   # 东北
    assert math.isclose(azimuth_deg((-1, 1), (0, 0)), 225.0)  # 西南
    # 359° + 2° 环绕到 1°
    assert math.isclose(azimuth_deg((math.sin(math.radians(1)), -math.cos(math.radians(1))), (0, 0)), 1.0)


def test_compass_name_buckets():
    assert compass_name(0) == "北"
    assert compass_name(45) == "东北"
    assert compass_name(90) == "东"
    assert compass_name(22.6) == "东北"
    assert compass_name(357) == "北"
    assert compass_name(180) == "南"


def test_facing_compass_name():
    # facing（rotation.y）：0=脸朝 +Z=南、90=东、180=北、270=西
    assert facing_compass_name(0) == "南"
    assert facing_compass_name(90) == "东"
    assert facing_compass_name(180) == "北"
    assert facing_compass_name(270) == "西"
    assert facing_compass_name(-90) == "西"   # 负角环绕
    assert facing_compass_name(None) == ""
    assert facing_compass_name("abc") == ""


def test_pitch_deg_sign():
    assert pitch_deg(2.0, 1.0, 1.0) > 0      # 机位高于注视点 → 仰（正）
    assert pitch_deg(1.0, 2.0, 1.0) < 0      # 机位低于注视点 → 俯（负）
    assert pitch_deg(1.0, 1.0, 5.0) == 0.0   # 水平
    assert pitch_deg(2.0, 1.0, 0.0) == 0.0   # 垂直退化不炸


def test_describe_point_format():
    # 45° 正好落在档位上：省略度数只写方位词
    assert "东北方向" in describe_point((1, -1), (0, 0)) and "距离" in describe_point((1, -1), (0, 0))
    # 偏离档位（40°）：带上度数
    assert "东北40°方向" in describe_point((math.sin(math.radians(40)), -math.cos(math.radians(40))), (0, 0))


def test_describe_camera_array_and_dict():
    # eye 在 target 的 +Z 侧 = 南（北=-Z 口径）
    text = describe_camera({"eye": [0, 2, 4], "target": [0, 1, 0], "fov": 50})
    assert "南方向" in text and "仰" in text and "距离4.0m" in text and "eye高" in text
    # {x,y,z} 对象形态兼容
    text2 = describe_camera({"eye": {"x": 0, "y": 5, "z": 2}, "target": {"x": 0, "y": 1, "z": 0}})
    assert "南" in text2 and "eye高5.0m" in text2
    # 非法形态返回空串不炸
    assert describe_camera({"eye": None, "target": None}) == ""
    assert describe_camera({}) == ""


def test_compass_prompt_note_declares_convention():
    assert "北=-Z" in COMPASS_PROMPT_NOTE and "东=+X" in COMPASS_PROMPT_NOTE
    assert "facing" in COMPASS_PROMPT_NOTE


def test_default_axes_match_scene_metadata_convention():
    # 默认回退轴与场景元数据（编辑器/GLB 墙名）同口径
    assert DEFAULT_NORTH_XZ == (0.0, -1.0)
    assert DEFAULT_EAST_XZ == (1.0, 0.0)


def test_normalize_world_compass():
    meta = normalize_world_compass({"north": [0, -2], "east": [3, 0]})
    assert meta is not None
    (nx, nz), (ex, ez) = meta
    assert math.isclose(nx, 0.0) and math.isclose(nz, -1.0)
    assert math.isclose(ex, 1.0) and math.isclose(ez, 0.0)
    # 脏数据/缺项 → None（调用方回退默认轴）
    assert normalize_world_compass(None) is None
    assert normalize_world_compass({"north": [0, -1]}) is None
    assert normalize_world_compass({"north": [0, 0], "east": [1, 0]}) is None
    assert normalize_world_compass({"north": "x", "east": [1, 0]}) is None


def test_compass_unit():
    # 默认轴：北=-Z、东=+X、东南=+X+Z 对角
    north = compass_unit("北")
    east = compass_unit("东")
    assert north == (0.0, -1.0)
    assert east == (1.0, 0.0)
    se = compass_unit("东南")
    assert se is not None and math.isclose(se[0], math.sqrt(0.5)) and math.isclose(se[1], math.sqrt(0.5))
    # 场景元数据旋转口径：北=+X、东=+Z（元数据优先于默认）
    rot = compass_unit("北", north=(1.0, 0.0), east=(0.0, 1.0))
    assert rot == (1.0, 0.0)
    assert compass_unit("上北下南") is None


def test_screen_basis():
    # 相机在 +Z 看向 -Z：画面右 = +X、入屏 = -Z
    right, fwd = screen_basis([0, 1.5, 3], [0, 1, 0])
    assert math.isclose(right[0], 1.0) and math.isclose(right[1], 0.0)
    assert math.isclose(fwd[0], 0.0) and math.isclose(fwd[1], -1.0)
    # dict 形态兼容
    right2, fwd2 = screen_basis({"x": 0, "z": 3}, {"x": 0, "z": 0})
    assert right2 == right and fwd2 == fwd
    # 退化（eye=target）→ None
    assert screen_basis([1, 1, 1], [1, 1, 1]) is None
    assert screen_basis(None, None) is None