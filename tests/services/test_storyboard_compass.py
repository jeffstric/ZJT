# -*- coding: utf-8 -*-
"""罗盘方位换算模块冒烟测试（services/storyboard_spatial/compass.py）。

约定：北=+Z、东=+X、南=-Z、西=-X；方位角 0~360（0=北、90=东），与
facing 同口径。详见 docs/storyboard/spatial_3d_preview_design.md 9.2.1.1。
"""
import math

from services.storyboard_spatial.compass import (
    COMPASS_PROMPT_NOTE,
    azimuth_deg,
    compass_name,
    describe_camera,
    describe_point,
    pitch_deg,
)


def test_azimuth_cardinal_directions():
    assert azimuth_deg((0, 1), (0, 0)) == 0.0      # 北 = +Z
    assert azimuth_deg((1, 0), (0, 0)) == 90.0     # 东 = +X
    assert azimuth_deg((0, -1), (0, 0)) == 180.0   # 南 = -Z
    assert azimuth_deg((-1, 0), (0, 0)) == 270.0   # 西 = -X


def test_azimuth_diagonal_and_wrap():
    assert math.isclose(azimuth_deg((1, 1), (0, 0)), 45.0)
    assert math.isclose(azimuth_deg((-1, -1), (0, 0)), 225.0)
    # 359° + 2° 环绕到 1°
    assert math.isclose(azimuth_deg((math.sin(math.radians(1)), math.cos(math.radians(1))), (0, 0)), 1.0)


def test_compass_name_buckets():
    assert compass_name(0) == "北"
    assert compass_name(45) == "东北"
    assert compass_name(90) == "东"
    assert compass_name(22.6) == "东北"
    assert compass_name(357) == "北"
    assert compass_name(180) == "南"


def test_pitch_deg_sign():
    assert pitch_deg(2.0, 1.0, 1.0) > 0      # 机位高于注视点 → 仰（正）
    assert pitch_deg(1.0, 2.0, 1.0) < 0      # 机位低于注视点 → 俯（负）
    assert pitch_deg(1.0, 1.0, 5.0) == 0.0   # 水平
    assert pitch_deg(2.0, 1.0, 0.0) == 0.0   # 垂直退化不炸


def test_describe_point_format():
    # 45° 正好落在档位上：省略度数只写方位词
    assert "东北方向" in describe_point((1, 1), (0, 0)) and "距离" in describe_point((1, 1), (0, 0))
    # 偏离档位（40°）：带上度数
    assert "东北40°方向" in describe_point((math.sin(math.radians(40)), math.cos(math.radians(40))), (0, 0))


def test_describe_camera_array_and_dict():
    text = describe_camera({"eye": [0, 2, 4], "target": [0, 1, 0], "fov": 50})
    assert "北方向" in text and "仰" in text and "距离4.0m" in text and "eye高" in text
    # {x,y,z} 对象形态兼容
    text2 = describe_camera({"eye": {"x": 0, "y": 5, "z": 2}, "target": {"x": 0, "y": 1, "z": 0}})
    assert "北" in text2 and "eye高5.0m" in text2
    # 非法形态返回空串不炸
    assert describe_camera({"eye": None, "target": None}) == ""
    assert describe_camera({}) == ""


def test_compass_prompt_note_declares_convention():
    assert "北=+Z" in COMPASS_PROMPT_NOTE and "东=+X" in COMPASS_PROMPT_NOTE
    assert "facing" in COMPASS_PROMPT_NOTE
