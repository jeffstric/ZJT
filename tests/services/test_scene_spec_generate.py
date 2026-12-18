"""场景规格生成链路单测（GLB 唯一权威改造 §30 Phase 4）。

守护点：
- parse_scene_spec：``` 围栏剥离 / 首尾大括号截取；type 白名单（car 丢弃）、
  颜色 #rrggbb 校验（'red' 丢弃）、尺寸坐标夹取、objects 上限 40、
  空输出/非 JSON/无物体 → LocationWorldGenerateError（code/status_code）；
- generate_scene_spec：无默认图 → 400 no_reference_image；无可用视觉模型 →
  400 no_vl_model；VLM 输出非法时带反馈重试，成功即返回 spec；
  全程不落库（无任何 DB 写）。
"""
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import asyncio
import json

import pytest

from services.storyboard_spatial.exceptions import LocationWorldGenerateError
from services.storyboard_spatial import scene_spec_generate as ssg

VALID_SPEC = {
    "room": {"width": 4.2, "depth": 5.0, "height": 2.8},
    "floor_color": "#8a7a66",
    "wall_color": "#d8d2c8",
    "objects": [
        {"name": "床", "type": "box", "size": [1.5, 0.5, 2.0],
         "position": [0.0, 0.25, -1.0], "color": "#a08060"},
        {"name": "台灯", "type": "cylinder", "size": [0.3, 0.4, 0.3],
         "position": [1.5, 2.2, 1.5], "color": "#ffe8b0", "rotation_y": 0.5},
    ],
    "summary": "卧室",
}


class _Loc:
    def __init__(self, reference_image="upload/location/x.jpg", name="403室"):
        self.id = 1
        self.reference_image = reference_image
        self.name = name


# ---------- parse_scene_spec ----------

def test_parse_valid_spec_fenced():
    text = "```json\n" + json.dumps(VALID_SPEC, ensure_ascii=False) + "\n```"
    spec = ssg.parse_scene_spec(text)
    assert spec["room"] == {"width": 4.2, "depth": 5.0, "height": 2.8}
    assert spec["floor_color"] == "#8a7a66"
    assert len(spec["objects"]) == 2
    assert spec["objects"][0]["type"] == "box"
    assert spec["objects"][1]["rotation_y"] == pytest.approx(0.5)
    assert spec["summary"] == "卧室"


def test_parse_drops_bad_type_and_color():
    data = dict(VALID_SPEC)
    data["objects"] = [
        {"name": "车", "type": "car", "size": [1, 1, 1], "position": [0, 0.5, 0]},
        {"name": "灯", "type": "sphere", "size": [0.6, 0.6, 0.6],
         "position": [0, 2.2, 0], "color": "red"},
        "not-a-dict",
    ]
    spec = ssg.parse_scene_spec(json.dumps(data))
    # car 类型丢弃、字符串条目丢弃；sphere 保留但非法颜色不写入
    assert len(spec["objects"]) == 1
    obj = spec["objects"][0]
    assert obj["type"] == "sphere"
    assert "color" not in obj


def test_parse_clamps_room_and_size():
    data = {
        "room": {"width": 999, "depth": -3, "height": "abc"},
        "objects": [
            {"name": "零", "type": "box", "size": [0, 0, 0], "position": [0, 0, 0]},
            {"name": "大", "type": "box", "size": [120, 1, 1],
             "position": [999, 1.5, -999]},
        ],
    }
    spec = ssg.parse_scene_spec(json.dumps(data))
    room = spec["room"]
    assert room["width"] == 50.0 and room["depth"] == 1.0
    assert room["height"] == 2.8  # 非数 → 默认
    assert len(spec["objects"]) == 1  # 全零尺寸丢弃
    assert spec["objects"][0]["size"][0] == 40.0  # 尺寸夹取上限 ±40
    # 坐标先 ±40 再夹进房间（width=50 → x ±25；depth=1 → z ±0.5）
    assert spec["objects"][0]["position"][0] == 25.0
    assert spec["objects"][0]["position"][2] == -0.5


def test_parse_clamps_position_into_room():
    data = {
        "room": {"width": 4.0, "depth": 3.0, "height": 2.6},
        "objects": [
            {"name": "越界桌", "type": "box", "size": [1, 0.8, 1],
             "position": [9.5, -1.0, -8.0]},
        ],
    }
    spec = ssg.parse_scene_spec(json.dumps(data))
    pos = spec["objects"][0]["position"]
    assert pos[0] == 2.0    # x 夹到 +width/2
    assert pos[1] == 0.4    # y 负值抬到地面后落位（桌高 0.8 → 中心 0.4）
    assert pos[2] == -1.5   # z 夹到 -depth/2


def test_parse_objects_cap_80():
    """外景立面窗格排布物件多，上限从 40 提到 80（用户外景口径）。"""
    data = {
        "room": {"width": 4, "depth": 4, "height": 2.8},
        "objects": [
            {"name": f"o{i}", "type": "box", "size": [0.5, 0.5, 0.5],
             "position": [0, 0.25, 0]} for i in range(100)
        ],
    }
    spec = ssg.parse_scene_spec(json.dumps(data))
    assert len(spec["objects"]) == 80


def test_parse_outdoor_height_and_wall_mounts():
    """外景口径：楼高上限 30 不再压到 10；挂墙件（外机/雨棚）保持给定高度不落位。"""
    data = {
        "room": {"width": 22, "depth": 12, "height": 18},
        "objects": [
            {"name": "墙_立面", "type": "box", "size": [22, 17.4, 0.24],
             "position": [0, 8.7, -5.8]},
            {"name": "空调外机", "type": "box", "size": [0.75, 0.55, 0.28],
             "position": [3, 4.0, -5.6]},
            {"name": "单元门雨棚", "type": "box", "size": [2.6, 0.6, 1.0],
             "position": [0, 2.9, -5.5]},
        ],
    }
    spec = ssg.parse_scene_spec(json.dumps(data))
    assert spec["room"]["height"] == 18
    by_name = {o["name"]: o for o in spec["objects"]}
    assert by_name["空调外机"]["position"][1] == 4.0
    assert by_name["单元门雨棚"]["position"][1] == 2.9


def test_parse_drops_small_clutter():
    """用户口径：桌上杯瓶/遥控器这类小物件不建模（会干扰后续生成）。"""
    data = {
        "room": {"width": 4, "depth": 4, "height": 2.8},
        "objects": [
            {"name": "遥控器", "type": "box", "size": [0.16, 0.05, 0.05],
             "position": [0.3, 0.78, 0.2]},
            {"name": "玻璃杯", "type": "cylinder", "size": [0.08, 0.12, 0.08],
             "position": [0.1, 0.81, 0.4]},
            {"name": "折叠桌", "type": "box", "size": [1.2, 0.75, 0.6],
             "position": [0, 0.375, 0]},
        ],
    }
    spec = ssg.parse_scene_spec(json.dumps(data))
    assert [o["name"] for o in spec["objects"]] == ["折叠桌"]


def test_parse_floating_snaps_to_floor():
    """用户实测：VLM 偶发把物块放在半空，落位逻辑应snap回地面。"""
    data = {
        "room": {"width": 4, "depth": 4, "height": 2.8},
        "objects": [
            {"name": "粉盒", "type": "box", "size": [0.6, 0.4, 0.5],
             "position": [0.5, 1.6, 0.5]},
        ],
    }
    spec = ssg.parse_scene_spec(json.dumps(data))
    assert spec["objects"][0]["position"][1] == pytest.approx(0.2)


def test_parse_keeps_object_stacked_on_table():
    """叠放在桌面的大件（如电视）保持支撑面高度，不被误snap到地面。"""
    data = {
        "room": {"width": 4, "depth": 4, "height": 2.8},
        "objects": [
            {"name": "桌子", "type": "box", "size": [1.2, 0.75, 0.6],
             "position": [0, 0.375, 0]},
            {"name": "电视机", "type": "box", "size": [0.6, 0.5, 0.5],
             "position": [0, 1.0, 0]},
        ],
    }
    spec = ssg.parse_scene_spec(json.dumps(data))
    tv = next(o for o in spec["objects"] if o["name"] == "电视机")
    # 桌面 0.75 与电视底面 0.75 贴合 → 保持叠放：中心 y = 0.75 + 0.25
    assert tv["position"][1] == pytest.approx(1.0)


def test_parse_keeps_door_and_window():
    """门/窗是空间关键元素（用户实测：门没了）：薄板过滤不丢、落位不拍地。"""
    data = {
        "room": {"width": 4, "depth": 4, "height": 2.8},
        "objects": [
            {"name": "木门", "type": "box", "size": [0.9, 2.0, 0.03],
             "position": [-1.98, 1.0, 0.5]},
            {"name": "木窗", "type": "box", "size": [1.2, 1.2, 0.02],
             "position": [0.0, 1.5, -1.98]},
        ],
    }
    spec = ssg.parse_scene_spec(json.dumps(data))
    assert [o["name"] for o in spec["objects"]] == ["木门", "木窗"]
    door, win = spec["objects"]
    assert door["position"][1] == pytest.approx(1.0)   # 门落地 y=h/2
    assert win["position"][1] == pytest.approx(1.5)    # 窗保持墙上高度，不被拍回地面


def test_parse_drops_wall_paper_keeps_rug():
    """墙上纸张/海报（不落地薄板）不建模；贴地薄物（地毯）保留。"""
    data = {
        "room": {"width": 4, "depth": 4, "height": 2.8},
        "objects": [
            {"name": "墙上告示", "type": "box", "size": [0.4, 0.55, 0.02],
             "position": [0, 1.5, -1.9]},
            {"name": "地毯", "type": "box", "size": [1.8, 0.03, 1.2],
             "position": [0, 0.015, 0]},
        ],
    }
    spec = ssg.parse_scene_spec(json.dumps(data))
    assert [o["name"] for o in spec["objects"]] == ["地毯"]


@pytest.mark.parametrize("bad,code", [
    ("", "spec_empty"),
    ("完全不是 JSON", "spec_not_json"),
    (json.dumps({"room": {}, "objects": [], "summary": "x"}), "spec_no_objects"),
    (json.dumps({"room": {}, "objects": [{"type": "torus", "size": [1, 1, 1]}]}), "spec_no_objects"),
])
def test_parse_invalid_raises(bad, code):
    with pytest.raises(LocationWorldGenerateError) as ei:
        ssg.parse_scene_spec(bad)
    assert ei.value.code == code
    assert ei.value.status_code == 502


# ---------- generate_scene_spec（mock 外部链路） ----------

def _run(coro):
    return asyncio.run(coro)


def test_generate_requires_reference_image(monkeypatch):
    with pytest.raises(LocationWorldGenerateError) as ei:
        _run(ssg.generate_scene_spec(_Loc(reference_image="")))
    assert ei.value.code == "no_reference_image"
    assert ei.value.status_code == 400


def test_generate_requires_vl_model(monkeypatch):
    async def none_model(hint=None):
        return None
    monkeypatch.setattr(ssg, "pick_generation_model", none_model)
    with pytest.raises(LocationWorldGenerateError) as ei:
        _run(ssg.generate_scene_spec(_Loc()))
    assert ei.value.code == "no_vl_model"
    assert ei.value.status_code == 400


def _mock_ok(monkeypatch, outputs):
    """outputs: call_vl 依次返回的 content 列表（str 或 Exception 表失败）。"""
    picked = {"name": "vl-test", "vendor_id": "v", "model_id": "m"}

    async def pick(hint=None):
        return picked
    calls = {"n": 0}

    async def fake_call_vl(system, user, data_url, **kw):
        out = outputs[min(calls["n"], len(outputs) - 1)]
        calls["n"] += 1
        if isinstance(out, Exception):
            return False, None, str(out)
        return True, out, None

    async def fake_b64(url, **kw):
        assert kw.get("user_id") is None  # 场景图不传 user_id（口径守护）
        return True, "data:image/jpeg;base64,AAA", None

    monkeypatch.setattr(ssg, "pick_generation_model", pick)
    monkeypatch.setattr(ssg, "call_vl", fake_call_vl)
    monkeypatch.setattr(ssg, "image_url_to_base64", fake_b64)
    return calls


def test_generate_success_first_try(monkeypatch):
    calls = _mock_ok(monkeypatch, [json.dumps(VALID_SPEC, ensure_ascii=False)])
    result = _run(ssg.generate_scene_spec(_Loc()))
    assert result["spec"]["room"]["width"] == 4.2
    assert result["model"]["name"] == "vl-test"
    assert result["attempts"] == 1
    assert calls["n"] == 1


def test_generate_retries_on_invalid_output(monkeypatch):
    calls = _mock_ok(monkeypatch, ["不是 JSON", json.dumps(VALID_SPEC)])
    result = _run(ssg.generate_scene_spec(_Loc()))
    assert calls["n"] == 2
    assert result["attempts"] == 2


def test_generate_fails_after_max_attempts(monkeypatch):
    calls = _mock_ok(monkeypatch, ["垃圾输出"])
    with pytest.raises(LocationWorldGenerateError) as ei:
        _run(ssg.generate_scene_spec(_Loc(), max_attempts=2))
    assert ei.value.code == "spec_invalid"
    assert calls["n"] == 2


def test_generate_image_unavailable(monkeypatch):
    async def pick(hint=None):
        return {"name": "vl-test", "vendor_id": "v", "model_id": "m"}

    async def bad_b64(url, **kw):
        return False, None, "文件不存在"

    monkeypatch.setattr(ssg, "pick_generation_model", pick)
    monkeypatch.setattr(ssg, "image_url_to_base64", bad_b64)
    with pytest.raises(LocationWorldGenerateError) as ei:
        _run(ssg.generate_scene_spec(_Loc()))
    assert ei.value.code == "image_unavailable"
    assert ei.value.status_code == 400