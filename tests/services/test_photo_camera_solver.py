"""场景照片机位推导（photo_camera_solver）单元测试。

覆盖：
- build_layout_brief 纯函数：地面行/墙段标注/高窗离地/靠墙方位注记/
  道具清单/手持道具跳过/空世界返回空串；
- parse_camera_json 纯函数：纯 JSON / markdown 包裹 / 前后噪声 / 缺字段 /
  NaN / 非 dict 全部容错；
- sanitize_photo_camera 纯函数：界内保留、eye 钳进边缘带内缩包围盒、
  高度钳制、视线过近拒绝、无包围盒拒绝；
- solve_photo_camera_sync：VL 成功返回钳制后机位（user 文本含布局清单）、
  VL 返回垃圾 JSON / VL 抛错 / 无照片 / 无体块世界 全部 fail-open 返回
  None（调用方回退段首镜机位）。
"""
import math
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest

from services.storyboard_spatial.photo_camera_solver import (
    build_layout_brief,
    parse_camera_json,
    sanitize_photo_camera,
    solve_photo_camera_sync,
)

# 保安更衣室形态：地面 6×7、后墙+高窗、前墙两段（中间门洞）、柜排靠左墙
WORLD = (
    "startScene('更衣室');\n"
    "makeStage('地面', 6, 7, 0, 0, {h: 0.05});\n"
    "makeStage('后墙', 6, 0.1, 0, 3.4, {h: 3});\n"
    "makeStage('小窗', 1.4, 0.1, 0, 3.3, {h: 0.7, y: 2.1});\n"
    "makeStage('前墙左', 2.2, 0.1, -1.8, -3.4, {h: 3});\n"
    "makeStage('前墙右', 2.2, 0.1, 1.8, -3.4, {h: 3});\n"
    "makeStage('更衣柜排', 0.7, 4.6, -2.5, 0.4, {h: 2.2});\n"
    "makeStage('长凳', 0.6, 2.4, 2.0, 0, {h: 0.45, y: 0.225});\n"
    "makeProp('护手霜', 2.4, 2.4, {id: 'prop_009', y: 0.95});\n"
    "makeProp('手电筒', 1.0, -1.0, {id: 'prop_010', hold: true});\n"
)

CAMERA_JSON = '{"eye": {"x": 0, "y": 1.6, "z": -2.5}, "target": {"x": 0, "y": 1.2, "z": 2.8}}'


# ==================== build_layout_brief ====================

def test_brief_contains_ground_walls_window_and_props():
    brief = build_layout_brief(WORLD)
    # 地面单列（_split_ground 挑走，不进固定物清单）
    assert '地面范围' in brief and 'x∈[-3.0, 3.0]' in brief
    # 墙段标注（薄而高）
    assert '后墙' in brief and '（墙段）' in brief
    assert '前墙左' in brief and '前墙右' in brief
    # 高窗带离地标注
    assert '小窗' in brief and '离地2.1' in brief
    # 靠墙方位注记（同时标俯视与默认照片方向）
    assert '更衣柜排' in brief and '靠X-侧墙（俯视左，默认照片右）' in brief
    assert '洗手台' not in brief
    # 非手持道具进清单，手持道具跳过
    assert '护手霜' in brief
    assert '手电筒' not in brief
    # 坐标系同时标注俯视与默认照片
    assert '+X=图右(东)' in brief and '照片左=+X' in brief
    assert '靠左墙' not in brief and '靠右墙' not in brief


def test_brief_empty_for_empty_world():
    assert build_layout_brief('') == ''
    assert build_layout_brief(None) == ''
    assert build_layout_brief("startScene('空');") == ''


# ==================== parse_camera_json ====================

def test_parse_camera_json_plain_and_fenced_and_noisy():
    plain = parse_camera_json(CAMERA_JSON)
    assert plain['eye']['x'] == 0 and plain['target']['z'] == 2.8
    fenced = parse_camera_json(f"```json\n{CAMERA_JSON}\n```")
    assert fenced == plain
    noisy = parse_camera_json(f"好的，机位如下：{CAMERA_JSON} 以上。")
    assert noisy == plain


def test_parse_camera_json_rejects_invalid():
    assert parse_camera_json('') is None
    assert parse_camera_json(None) is None
    assert parse_camera_json('完全不是 JSON') is None
    assert parse_camera_json('{"eye": {"x": 1}}') is None  # 缺 target
    assert parse_camera_json('{"eye": {"x": 1, "y": 2}, "target": {"x": 0, "y": 1, "z": 2}}') is None
    bad_nan = '{"eye": {"x": NaN, "y": 1.6, "z": -2.5}, "target": {"x": 0, "y": 1.2, "z": 2.8}}'
    assert parse_camera_json(bad_nan) is None
    assert parse_camera_json('[1, 2, 3]') is None


# ==================== sanitize_photo_camera ====================

def test_sanitize_keeps_valid_camera_and_clamps_heights():
    camera = parse_camera_json(CAMERA_JSON)
    result = sanitize_photo_camera(camera, WORLD)
    assert result['eye'] == {'x': 0.0, 'y': 1.6, 'z': -2.5}
    assert result['target']['z'] == 2.8
    # y 超界钳制
    high = sanitize_photo_camera(
        {"eye": {"x": 0, "y": 9, "z": -2.5}, "target": {"x": 0, "y": -3, "z": 2.8}},
        WORLD,
    )
    assert high['eye']['y'] == 2.2 and high['target']['y'] == 0.4


def test_sanitize_clamps_eye_into_inset_bounds():
    # VL 输出贴墙外（x=-3.2 超包围盒）→ 钳进内缩 0.5m 的边缘带。
    # 包围盒由地面决定：x∈[-3.0,3.0]，z∈[-3.5,3.5]（墙块 ±3.45 在地面之内）
    camera = {"eye": {"x": -3.2, "y": 1.6, "z": -3.4}, "target": {"x": 0, "y": 1.2, "z": 2.8}}
    result = sanitize_photo_camera(camera, WORLD)
    assert result['eye']['x'] == -2.5   # min_x=-3.0 + 0.5
    assert result['eye']['z'] == -3.0   # min_z=-3.5 + 0.5


def test_sanitize_rejects_close_sight_and_missing_bounds():
    # 视线水平距离 < 1m：贴脸幻觉拒绝
    assert sanitize_photo_camera(
        {"eye": {"x": 0, "y": 1.6, "z": -2.5}, "target": {"x": 0.1, "y": 1.2, "z": -2.45}},
        WORLD,
    ) is None
    # 无包围盒（空世界）
    assert sanitize_photo_camera(parse_camera_json(CAMERA_JSON), '') is None
    assert sanitize_photo_camera(None, WORLD) is None


# ==================== solve_photo_camera_sync（VL 链，mock） ====================

@pytest.fixture()
def mock_vl(monkeypatch):
    import services.storyboard_spatial.photo_camera_solver as solver
    calls = {}

    async def fake_pick(vendor, model, **kwargs):
        return {"name": "vl-x", "vendor_id": 1, "model_id": 2}

    async def fake_b64(url, **kwargs):
        calls["photo"] = url
        return True, "data:image/png;base64,xxx", ""

    async def fake_call(system, user, data_url, **kwargs):
        calls["user"] = user
        calls["system"] = system
        calls["kwargs"] = kwargs
        return True, CAMERA_JSON, ""

    monkeypatch.setattr(solver, "pick_vl_model", fake_pick)
    monkeypatch.setattr(solver, "image_url_to_base64", fake_b64)
    monkeypatch.setattr(solver, "call_vl", fake_call)
    return calls


def test_solve_returns_sanitized_camera(mock_vl):
    camera = solve_photo_camera_sync('/upload/location/pic/room.png', WORLD, user_id=1)
    assert camera['eye'] == {'x': 0.0, 'y': 1.6, 'z': -2.5}
    assert camera['target']['z'] == 2.8
    # user 文本携带布局清单（VL 据此结合照片判断）
    assert '更衣柜排' in mock_vl['user'] and '地面范围' in mock_vl['user']
    assert '照片左=+X' in mock_vl['user']
    assert '默认照片左侧 = +X' in mock_vl['system']
    assert mock_vl['photo'].endswith('room.png')
    assert mock_vl['kwargs']['llm_timeout'] > 0


def test_solve_fail_open_on_garbage_json(monkeypatch):
    # VL 返回非 JSON 文本 → fail-open 返回 None（回退首镜机位）
    import services.storyboard_spatial.photo_camera_solver as solver

    async def bad_call(system, user, data_url, **kwargs):
        return True, '我觉得机位大概在门口附近吧', ""

    monkeypatch.setattr(solver, "pick_vl_model", _fake_pick)
    monkeypatch.setattr(solver, "image_url_to_base64", _fake_b64)
    monkeypatch.setattr(solver, "call_vl", bad_call)
    assert solve_photo_camera_sync('/upload/location/pic/room.png', WORLD) is None


def test_solve_fail_open_on_vl_error(monkeypatch):
    import services.storyboard_spatial.photo_camera_solver as solver

    async def fail_call(system, user, data_url, **kwargs):
        return False, '', '模型超时'

    monkeypatch.setattr(solver, "pick_vl_model", _fake_pick)
    monkeypatch.setattr(solver, "image_url_to_base64", _fake_b64)
    monkeypatch.setattr(solver, "call_vl", fail_call)
    assert solve_photo_camera_sync('/upload/location/pic/room.png', WORLD) is None


def test_solve_fail_open_when_photo_or_brief_missing(mock_vl):
    # 无照片 / 无体块世界：不调 VL 直接回退
    assert solve_photo_camera_sync('', WORLD, user_id=1) is None
    assert solve_photo_camera_sync('/upload/x.png', "startScene('空');") is None
    assert mock_vl.get('photo') is None


async def _fake_pick(vendor, model, **kwargs):
    return {"name": "vl-x", "vendor_id": 1, "model_id": 2}


async def _fake_b64(url, **kwargs):
    return True, "data:image/png;base64,xxx", ""
