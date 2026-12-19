"""GLB 场景双锚点生成（glb_anchor_service）单测（以世界元数据为准，2026-12-19）。

守护点：
- 纯函数：布局清单按罗盘俯视坐标（北=-Z 在上、东=+X 在右）、旋转后占地、
  离地高度、贴墙 / 三分区方位注记；等价体块代码（地面 + 家具轴对齐体块）；
  遮挡码只保留竖直范围覆盖眼高的高物体；站位落进挡视线物体的判定；
- derive_glb_anchors：opposite 沿 default 视线推进到内缩房间边缘回看 default，
  顶面低于眼高的矮柜不拦（修表铺真机回归）；站位在挡视线物体内 → None；
- solve / generate：VL 原文经容错解析 + 几何钳制；缺照片 / 缺元数据 / 返回
  非法 / 站位不可用一律 None（fail-open）；
- ensure：只在「绑定 GLB 且无任一侧锚点」时生成；生成一次即锁定（已有锚点
  ready 不覆盖、落库前重读并发只锁一次）；空布局不生成；失败退避；单飞；
  生成后同步朝向基准；
- schedule：无事件循环 / 退避期 / 非法 id 不排程；排程时同步占单飞位。
"""
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import asyncio
import functools
import json
import time
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from services.storyboard_spatial import glb_anchor_service as svc
from services.storyboard_spatial.three_code import parse_stage_blocks, world_bounds

GLB_URL = "http://testserver/upload/scene/glb/room.glb"
PHOTO = "/upload/location/pic/photo.png"

# 大堂同构：公案桌在北、牌匾高悬北墙上方、木柱东北角、高窗架在西墙
META = {
    "room": {"width": 8.0, "depth": 12.0, "height": 4.0},
    "objects": [
        {"name": "公案桌", "type": "box", "size": [2.6, 0.8, 0.7],
         "position": [0, 0.4, -3.2], "color": "#000000"},
        {"name": "牌匾", "type": "box", "size": [2.4, 0.8, 0.1],
         "position": [0, 3.7, -4.8], "color": "#000000"},
        {"name": "木柱", "type": "box", "size": [0.4, 3.8, 0.4],
         "position": [2.2, 1.9, -4.5], "color": "#000000"},
        {"name": "高窗", "type": "box", "size": [1.6, 0.6, 0.07],
         "position": [-4.0, 2.6, -2.0], "color": "#000000", "rotation_y": 1.5708},
    ],
}

# 照片机位：站在南侧朝北看公案桌
CAMERA = {
    "eye": {"x": 0.0, "y": 1.6, "z": 2.5},
    "target": {"x": 0.0, "y": 1.2, "z": -3.2},
}


def _with_object(item):
    """META 追加一件家具（其余不变）。"""
    return {"room": dict(META["room"]), "objects": META["objects"] + [item]}


def _row(**overrides):
    base = dict(
        id=13, user_id=1, glb_url=GLB_URL, anchor_json=None,
        reference_image=PHOTO, spatial_json=META, reference_yaw=180.0,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _block(code, name):
    return next(box for box in parse_stage_blocks(code) if box["name"] == name)


@pytest.fixture(autouse=True)
def _reset_state():
    svc._INFLIGHT.clear()
    svc._FAILED_AT.clear()
    yield
    svc._INFLIGHT.clear()
    svc._FAILED_AT.clear()


# ---------------------------------------------------------------------------
# 布局清单 / 等价体块代码 / 遮挡码
# ---------------------------------------------------------------------------

def test_layout_brief_empty_without_room():
    assert svc.build_glb_layout_brief(None) == ""
    assert svc.build_glb_layout_brief({"objects": META["objects"]}) == ""
    assert svc.build_glb_layout_brief("not json") == ""


def test_layout_brief_uses_compass_top_view_coordinates():
    brief = svc.build_glb_layout_brief(json.dumps(META, ensure_ascii=False))
    # 罗盘俯视（北=-Z 在上、东=+X 在右），四面墙坐标写明
    assert "北=-Z 在俯视图上方" in brief
    assert "南=+Z 在下方" in brief
    assert "东=+X 在右方" in brief
    assert "东西宽 8.0 米，南北深 12.0 米" in brief
    assert "z=-6.0 是北墙，z=6.0 是南墙" in brief
    assert "x=-4.0 是西墙，x=4.0 是东墙" in brief
    # 物体行：位置、占地、高度、离地、方位注记
    assert "- 公案桌 (0.0,-3.2) 2.6×0.7 高 0.8（房间北部）" in brief
    assert "- 牌匾 (0.0,-4.8) 2.4×0.1 高 0.8，离地 3.3 米（房间北部）" in brief
    assert "- 木柱 (2.2,-4.5) 0.4×0.4 高 3.8（房间北东部）" in brief
    # 旋转 90° 的高窗：占地按旋转后的轴对齐范围（东西向 0.1、南北向 1.6）
    assert "- 高窗 (-4.0,-2.0) 0.1×1.6 高 0.6，离地 2.3 米（贴西墙）" in brief


def test_layout_brief_compass_notes_cover_walls_and_center():
    room = META["room"]
    assert svc._compass_note(0.0, -5.8, room) == "贴北墙"
    assert svc._compass_note(3.9, 0.0, room) == "贴东墙"
    assert svc._compass_note(-3.9, 5.8, room) == "贴南、西墙"
    assert svc._compass_note(-2.0, 4.0, room) == "房间南西部"
    assert svc._compass_note(2.0, -4.0, room) == "房间北东部"
    assert svc._compass_note(0.5, 0.5, room) == "房间正中"


def test_world_code_mirrors_room_and_furniture():
    code = svc.spatial_meta_to_world_code(META)
    bounds = world_bounds(code)
    assert bounds["min_x"] == pytest.approx(-4.0, abs=0.1)
    assert bounds["max_x"] == pytest.approx(4.0, abs=0.1)
    assert bounds["min_z"] == pytest.approx(-6.0, abs=0.1)
    assert bounds["max_z"] == pytest.approx(6.0, abs=0.1)
    blocks = parse_stage_blocks(code)
    assert [box["name"] for box in blocks] == ["地面", "公案桌", "牌匾", "木柱", "高窗"]
    desk = _block(code, "公案桌")
    assert (desk["w"], desk["d"], desk["h"], desk["y"]) == (
        pytest.approx(2.6), pytest.approx(0.7), pytest.approx(0.8), pytest.approx(0.0))
    plaque = _block(code, "牌匾")
    assert plaque["y"] == pytest.approx(3.3)  # y 是体块底面离地高度
    window = _block(code, "高窗")
    assert window["w"] == pytest.approx(0.07, abs=0.01)
    assert window["d"] == pytest.approx(1.6, abs=0.01)


def test_world_code_sanitizes_names_and_accepts_no_room():
    meta = _with_object({"name": "屏,风'(\n)", "size": [1, 1, 1], "position": [0, 0.5, 0]})
    code = svc.spatial_meta_to_world_code(meta)
    assert "屏风" in code
    assert [box["name"] for box in parse_stage_blocks(code)].count("屏风") == 1
    assert svc.spatial_meta_to_world_code({"objects": []}) == ""


def test_occluder_code_keeps_only_eye_height_blockers():
    code = svc.occluder_world_code(META, 1.6)
    # 木柱：0→3.8 米，覆盖眼高 1.6 → 保留原高
    assert _block(code, "木柱")["h"] == pytest.approx(3.8)
    # 公案桌顶 0.8 米、高窗高 0.6、牌匾悬在 3.3 米以上：都不挡眼高 → 压成矮块
    for name in ("公案桌", "高窗", "牌匾"):
        assert _block(code, name)["h"] == pytest.approx(0.05)
    # 占地不变（包围盒仍由地面 + 家具决定）
    assert _block(code, "公案桌")["w"] == pytest.approx(2.6)
    assert svc.occluder_world_code(META, 1.6) != svc.spatial_meta_to_world_code(META)


def test_eye_inside_occluder():
    inside_pillar = {"eye": {"x": 2.2, "y": 1.6, "z": -4.5}}
    assert svc.eye_inside_occluder(inside_pillar, META) is True
    # 眼高 1.6 高于公案桌顶 0.8：站位在桌子上方不算落进物体
    above_desk = {"eye": {"x": 0.0, "y": 1.6, "z": -3.2}}
    assert svc.eye_inside_occluder(above_desk, META) is False
    # 矮家具（高 < 墙高阈值）不算：与对面推导的「墙」判定同口径
    in_low_desk = {"eye": {"x": 0.0, "y": 0.4, "z": -3.2}}
    assert svc.eye_inside_occluder(in_low_desk, META) is False
    # 牌匾悬在 3.3 米以上：眼高 1.6 落在它的平面投影内也不算
    under_plaque = {"eye": {"x": 0.0, "y": 1.6, "z": -4.8}}
    assert svc.eye_inside_occluder(under_plaque, META) is False
    # 坏输入 fail-open
    assert svc.eye_inside_occluder(None, META) is False
    assert svc.eye_inside_occluder({"eye": {"x": "a"}}, META) is False


# ---------------------------------------------------------------------------
# derive_glb_anchors
# ---------------------------------------------------------------------------

def test_derive_anchors_opposite_pushes_to_room_edge_and_looks_back():
    anchors = svc.derive_glb_anchors(CAMERA, META)
    assert anchors["default"] == {**CAMERA, "fov": 45.0}
    opposite = anchors["opposite"]
    # 沿视线（朝北）推进到内缩 0.5 米的北墙边，回看 default 的 eye
    assert opposite["eye"]["x"] == pytest.approx(0.0)
    assert opposite["eye"]["z"] == pytest.approx(-5.5, abs=0.1)
    assert opposite["eye"]["y"] == pytest.approx(1.6)
    assert opposite["target"] == {"x": 0.0, "y": 1.6, "z": 2.5}
    assert opposite["fov"] == 45.0


def test_derive_anchors_low_cabinet_does_not_block_opposite():
    """修表铺真机回归：1.3 米展示柜顶低于眼高，不得把 180° 机位逼到远角。"""
    meta = _with_object({"name": "展示柜", "size": [1.8, 1.3, 0.6],
                         "position": [0, 0.65, 0.5]})
    opposite = svc.derive_glb_anchors(CAMERA, meta)["opposite"]
    assert opposite["eye"]["x"] == pytest.approx(0.0)
    assert opposite["eye"]["z"] == pytest.approx(-5.5, abs=0.1)


def test_derive_anchors_stops_before_eye_height_screen():
    meta = _with_object({"name": "屏风", "size": [2.0, 2.0, 0.2],
                         "position": [0, 1.0, -1.0]})
    opposite = svc.derive_glb_anchors(CAMERA, meta)["opposite"]
    # 屏风近面 z=-0.9，推进点停在它前方 _OPPOSITE_WALL_MARGIN 处
    from services.storyboard_spatial.three_code import _OPPOSITE_WALL_MARGIN
    assert opposite["eye"]["z"] == pytest.approx(-0.9 + _OPPOSITE_WALL_MARGIN, abs=0.02)


def test_derive_anchors_rejects_unusable_default():
    inside_pillar = {"eye": {"x": 2.2, "y": 1.6, "z": -4.5}, "target": {"x": 0, "y": 1.2, "z": 0}}
    assert svc.derive_glb_anchors(inside_pillar, META) is None
    assert svc.derive_glb_anchors(None, META) is None
    assert svc.derive_glb_anchors({"eye": CAMERA["eye"]}, META) is None
    assert svc.derive_glb_anchors(CAMERA, {"objects": []}) is None


# ---------------------------------------------------------------------------
# solve / generate（VL 链打桩）
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("photo,meta", [
    ("", META), (None, META), (PHOTO, None), (PHOTO, {"objects": []}),
])
def test_solve_returns_none_without_photo_or_metadata(photo, meta):
    with patch.object(svc, "solve_camera_with_prompts", new=AsyncMock(return_value="{}")) as vl:
        assert asyncio.run(svc.solve_glb_photo_camera(photo, meta)) is None
        vl.assert_not_called()


def test_solve_uses_compass_prompts_and_clamps_to_room():
    raw = '```json\n{"eye": {"x": 0, "y": 9, "z": 30}, "target": {"x": 0, "y": 1.2, "z": -3.2}}\n```'
    with patch.object(svc, "solve_camera_with_prompts", new=AsyncMock(return_value=raw)) as vl:
        camera = asyncio.run(svc.solve_glb_photo_camera(PHOTO, META, auth_token="tok"))
    kwargs = vl.call_args.kwargs
    # 只带提示词与令牌：取图不带 user_id（见 test_relative_scene_photo_fetch_ignores_user）
    assert set(kwargs) == {"system_prompt", "user_text", "auth_token"}
    assert kwargs["system_prompt"] == svc._GLB_SYSTEM_PROMPT
    assert "罗盘俯视坐标" in kwargs["system_prompt"]
    assert "- 公案桌 (0.0,-3.2)" in kwargs["user_text"]
    assert kwargs["auth_token"] == "tok"
    # 站位钳进内缩房间（南墙内 0.5 米）、眼高钳到 2.2 上限；target 不变
    assert camera == {
        "eye": {"x": 0.0, "y": 2.2, "z": pytest.approx(5.5, abs=0.1)},
        "target": {"x": 0.0, "y": 1.2, "z": -3.2},
    }


@pytest.mark.parametrize("raw", [None, "不知道", '{"eye": {"x": 1}}', "null"])
def test_solve_returns_none_on_unusable_vl_output(raw):
    with patch.object(svc, "solve_camera_with_prompts", new=AsyncMock(return_value=raw)):
        assert asyncio.run(svc.solve_glb_photo_camera(PHOTO, META)) is None


def test_solve_rejects_eye_inside_occluder():
    raw = json.dumps({"eye": {"x": 2.2, "y": 1.6, "z": -4.5},
                      "target": {"x": 0, "y": 1.2, "z": 2.5}})
    with patch.object(svc, "solve_camera_with_prompts", new=AsyncMock(return_value=raw)) as vl:
        assert asyncio.run(svc.solve_glb_photo_camera(PHOTO, META)) is None
    assert vl.call_count == 1


def test_generate_skips_vl_without_photo():
    with patch.object(svc, "solve_camera_with_prompts", new=AsyncMock()) as vl:
        assert asyncio.run(svc.generate_glb_anchors(_row(reference_image=None))) is None
        vl.assert_not_called()


def test_generate_returns_locked_anchor_shape():
    raw = json.dumps(CAMERA)
    with patch.object(svc, "solve_camera_with_prompts", new=AsyncMock(return_value=raw)):
        anchors = asyncio.run(svc.generate_glb_anchors(_row()))
    assert set(anchors) == {"default", "opposite"}
    assert anchors["default"]["fov"] == 45.0
    assert anchors["opposite"]["target"] == {"x": 0.0, "y": 1.6, "z": 2.5}


def test_relative_scene_photo_fetch_ignores_user(tmp_path, monkeypatch):
    """真机回归（2026-12-19 茶寮）：场景照片在共享目录 /upload/location/pic。

    VL 链的取图函数一旦带 user_id，就把可读范围限定到该用户的 workflow 目录，
    相对路径照片会被判「非法的图片路径」（只有绝对 URL 的场景靠远程下载兜底
    碰巧通过，大堂）。本例走**真实**链路 solve_camera_with_prompts →
    _solve_photo_camera → image_url_to_base64 → resolve_upload_path，只把上传根
    指到临时目录、把图片压缩 / 选模型 / VL 调用打成桩。
    """
    from services import vl_gateway
    from services.storyboard_spatial import photo_camera_solver as solver

    photo_dir = tmp_path / "location" / "pic"
    photo_dir.mkdir(parents=True)
    (photo_dir / "a.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 16)
    monkeypatch.setattr(vl_gateway, "get_upload_dir", lambda: str(tmp_path))

    def fake_compress(_local_path, _max_mb, _max_px):
        # 同步函数：真实实现经 asyncio.to_thread 调用
        return True, "data:image/png;base64,AAAA", None

    async def fake_pick(*_args, **_kwargs):
        return {"name": "vl", "vendor_id": 1, "model_id": 2}

    async def fake_vl(_system_prompt, _user_text, _image_data_url, **_kwargs):
        return True, json.dumps(CAMERA), None

    monkeypatch.setattr(vl_gateway, "compress_local_image_to_base64", fake_compress)
    monkeypatch.setattr(solver, "pick_vl_model", fake_pick)
    monkeypatch.setattr(solver, "call_vl", fake_vl)

    # 陷阱本身：带 user_id 取共享目录下的照片会被拒，不带则可读
    photo = "/upload/location/pic/a.png"
    fetch = functools.partial(
        vl_gateway.image_url_to_base64, compress_timeout=5, allow_remote=True)
    assert asyncio.run(fetch(photo, user_id=1))[2] == "非法的图片路径"
    assert asyncio.run(fetch(photo, user_id=None))[0] is True

    # 与线上一致的调用形态：保存接口带 user_id 触发，链路里取图不得把它透传下去
    model = MagicMock()
    model.get_by_id.return_value = _row(reference_image=photo)
    with patch.object(svc, "LocationModel", model), \
         patch.object(svc, "sync_reference_yaw_to_default_anchor"):
        result = asyncio.run(
            svc.ensure_location_glb_anchors(13, user_id=1, auth_token="tok"))
    assert result["status"] == "generated"
    assert result["anchors"]["default"]["eye"] == CAMERA["eye"]
    assert model.update.call_args.kwargs["anchor_json"]["default"]["fov"] == 45.0


# ---------------------------------------------------------------------------
# ensure_location_glb_anchors
# ---------------------------------------------------------------------------

def _ensure(location_id=13, **kwargs):
    return asyncio.run(svc.ensure_location_glb_anchors(location_id, **kwargs))


_UNSET = object()


@contextmanager
def _patched(*, rows, anchors=_UNSET, error=None):
    """打桩 LocationModel / VL 推导 / 朝向基准同步；rows 依次供每次读行。

    rows 用完后重复返回最后一行（不抛 StopIteration：工作线程里抛它会让
    future 永不完成，测试直接挂死）；anchors 缺省给一份合法双锚点，传 None
    模拟 VL 失败。
    """
    if anchors is _UNSET:
        anchors = svc.derive_glb_anchors(CAMERA, META)
    pending = list(rows)

    def next_row(_record_id):
        # 用完最后一行后原样重复，绝不抛 StopIteration（见 docstring）
        return pending.pop(0) if len(pending) > 1 else pending[0]

    model = MagicMock()
    model.get_by_id.side_effect = next_row
    generate = AsyncMock(return_value=anchors)
    if error is not None:
        generate.side_effect = error
    with patch.object(svc, "LocationModel", model), \
         patch.object(svc, "generate_glb_anchors", generate), \
         patch.object(svc, "sync_reference_yaw_to_default_anchor") as sync:
        yield model, generate, sync


def test_ensure_generated_writes_once_and_syncs_reference_yaw():
    row = _row()
    with _patched(rows=[row, row, row]) as (model, generate, sync):
        result = _ensure(user_id=1, auth_token="tok")
    assert result["status"] == "generated"
    assert result["anchors"]["default"]["eye"] == CAMERA["eye"]
    # anchor_json 以 dict 交给 update（模型白名单自动序列化）
    assert model.update.call_count == 1
    assert model.update.call_args.args == (13,)
    payload = model.update.call_args.kwargs["anchor_json"]
    assert set(payload) == {"default", "opposite"}
    assert payload["default"]["fov"] == 45.0
    # 朝向基准同步用的是落库后重读的行
    sync.assert_called_once_with(row)
    # 推导用的是读到的场景行；计费归因只带令牌，取图不带 user_id
    assert generate.call_args.args == (row,)
    assert generate.call_args.kwargs == {"auth_token": "tok"}
    assert not svc._INFLIGHT and not svc._FAILED_AT


@pytest.mark.parametrize("overrides,reason", [
    ({"glb_url": None}, "not_glb_bound"),
    ({"glb_url": "not-a-glb"}, "not_glb_bound"),
    ({"reference_image": None}, "missing_photo"),
    ({"reference_image": "  "}, "missing_photo"),
    ({"spatial_json": None}, "missing_world_metadata"),
    ({"spatial_json": {"objects": META["objects"]}}, "missing_world_metadata"),
    ({"spatial_json": {"room": META["room"], "objects": []}}, "empty_layout"),
])
def test_ensure_skips_without_preconditions(overrides, reason):
    with _patched(rows=[_row(**overrides)]) as (model, generate, sync):
        result = _ensure()
    assert result == {"status": "skipped", "reason": reason, "anchors": None}
    generate.assert_not_called()
    model.update.assert_not_called()
    sync.assert_not_called()


def test_ensure_skips_missing_location():
    with _patched(rows=[None]) as (model, generate, sync):
        assert _ensure(999) == {"status": "skipped", "reason": "location_not_found", "anchors": None}
    generate.assert_not_called()


def test_ensure_never_overwrites_existing_anchors():
    existing = {"default": {"eye": {"x": 1, "y": 1.6, "z": 1},
                            "target": {"x": 0, "y": 1.2, "z": 0}, "fov": 45.0}}
    row = _row(anchor_json=json.dumps(existing))
    with _patched(rows=[row]) as (model, generate, sync):
        result = _ensure()
    assert result["status"] == "ready"
    assert result["anchors"]["default"] == existing["default"]
    assert result["anchors"]["opposite"] is None
    generate.assert_not_called()
    model.update.assert_not_called()
    sync.assert_not_called()


def test_ensure_recheck_before_write_only_first_writer_locks():
    """并发触发：VL 推导期间别的进程 / 请求已写入锚点 → 不再覆盖，按 ready 返回。"""
    first = _row()
    won = _row(anchor_json=json.dumps(svc.derive_glb_anchors(CAMERA, META)))
    with _patched(rows=[first, won]) as (model, generate, sync):
        result = _ensure()
    assert result["status"] == "ready"
    assert result["anchors"] == svc.derive_glb_anchors(CAMERA, META)
    model.update.assert_not_called()
    sync.assert_not_called()


def test_ensure_failed_then_backs_off():
    row = _row()
    with _patched(rows=[row, row], anchors=None) as (model, generate, sync):
        first = _ensure()
        assert first == {"status": "failed", "reason": "vl_unavailable", "anchors": None}
        assert 13 in svc._FAILED_AT
        # 退避期内再触发：不打 VL、不写库
        second = _ensure()
        assert second == {"status": "skipped", "reason": "retry_backoff", "anchors": None}
    assert generate.call_count == 1
    model.update.assert_not_called()
    sync.assert_not_called()
    assert not svc._INFLIGHT


def test_ensure_backoff_expiry_allows_retry():
    svc._FAILED_AT[13] = time.monotonic() - svc.GLB_ANCHOR_ENSURE_RETRY_SECONDS - 1
    row = _row()
    with _patched(rows=[row, row, row]) as (model, generate, sync):
        assert _ensure()["status"] == "generated"
    assert generate.call_count == 1


def test_ensure_swallows_unexpected_error_and_releases_slot():
    with _patched(rows=[_row()], error=RuntimeError("db down")) as (model, generate, sync):
        result = _ensure()
    assert result["status"] == "failed"
    assert result["reason"] == "error"
    assert "db down" in result["error"]
    assert 13 in svc._FAILED_AT
    assert not svc._INFLIGHT
    sync.assert_not_called()


def test_ensure_inflight_skips_and_keeps_slot():
    svc._INFLIGHT.add(13)
    try:
        with _patched(rows=[_row()]) as (model, generate, sync):
            assert _ensure() == {"status": "skipped", "reason": "inflight", "anchors": None}
        generate.assert_not_called()
        # 单飞位属于正在跑的那个调用，后来者不得释放
        assert 13 in svc._INFLIGHT
    finally:
        svc._INFLIGHT.discard(13)


def test_ensure_claimed_call_ignores_inflight_and_leaves_slot():
    """排程方已占单飞位（_claimed）：任务本体不受 inflight 判定拦截。"""
    svc._INFLIGHT.add(13)
    row = _row()
    with _patched(rows=[row, row, row]):
        try:
            assert _ensure(_claimed=True)["status"] == "generated"
            # 释放交给排程方的包装 finally
            assert 13 in svc._INFLIGHT
        finally:
            svc._INFLIGHT.discard(13)


# ---------------------------------------------------------------------------
# schedule_location_glb_anchors
# ---------------------------------------------------------------------------

def test_schedule_outside_event_loop_returns_false():
    assert svc.schedule_location_glb_anchors(13) is False


def test_schedule_rejects_invalid_id_and_backoff():
    async def main():
        assert svc.schedule_location_glb_anchors("abc") is False
        assert svc.schedule_location_glb_anchors(0) is False
        svc._FAILED_AT[13] = time.monotonic()
        assert svc.schedule_location_glb_anchors(13) is False
    asyncio.run(main())
    assert not svc._BACKGROUND_TASKS


def test_schedule_claims_slot_runs_once_and_reports_inflight():
    row = _row()
    seen = {}
    generate = AsyncMock(return_value=svc.derive_glb_anchors(CAMERA, META))

    def fake_sync(latest):
        seen["sync"] = latest

    async def main():
        model = MagicMock()
        model.get_by_id.return_value = row
        with patch.object(svc, "LocationModel", model), \
             patch.object(svc, "generate_glb_anchors", generate), \
             patch.object(svc, "sync_reference_yaw_to_default_anchor", fake_sync):
            assert svc.schedule_location_glb_anchors(13, user_id=1, auth_token="tok") is True
            # 同步占位：紧接的第二次排程并入在跑的任务，不再新建
            assert svc.schedule_location_glb_anchors(13) is True
            assert 13 in svc._INFLIGHT
            await asyncio.gather(*list(svc._BACKGROUND_TASKS))
            await asyncio.sleep(0)
        assert not svc._INFLIGHT
        assert not svc._BACKGROUND_TASKS
    asyncio.run(main())
    assert generate.call_count == 1
    assert seen["sync"] is row


def test_schedule_task_failure_is_swallowed_and_backs_off():
    async def main():
        model = MagicMock()
        model.get_by_id.side_effect = RuntimeError("db down")
        with patch.object(svc, "LocationModel", model):
            assert svc.schedule_location_glb_anchors(13) is True
            await asyncio.gather(*list(svc._BACKGROUND_TASKS))
            await asyncio.sleep(0)
        assert 13 in svc._FAILED_AT
        assert not svc._INFLIGHT
    asyncio.run(main())


def test_reset_backoff_clears_failure_and_ignores_bad_id():
    svc._FAILED_AT[13] = time.monotonic()
    svc.reset_glb_anchor_backoff("abc")
    assert 13 in svc._FAILED_AT
    svc.reset_glb_anchor_backoff("13")
    assert not svc._FAILED_AT


def test_save_clears_backoff_and_retries_immediately():
    """摆完再首次保存：保存是唯一自动触发点——刚失败过（退避期内）保存一次也要立刻重试。"""
    svc._FAILED_AT[13] = time.monotonic()
    generate = AsyncMock(return_value=svc.derive_glb_anchors(CAMERA, META))

    async def main():
        model = MagicMock()
        model.get_by_id.return_value = _row()
        with patch.object(svc, "LocationModel", model), \
             patch.object(svc, "generate_glb_anchors", generate), \
             patch.object(svc, "sync_reference_yaw_to_default_anchor"):
            # 退避期内不排程
            assert svc.schedule_location_glb_anchors(13) is False
            # 场景保存：先清退避，再排程
            svc.reset_glb_anchor_backoff(13)
            assert svc.schedule_location_glb_anchors(13, user_id=1, auth_token="tok") is True
            await asyncio.gather(*list(svc._BACKGROUND_TASKS))
            await asyncio.sleep(0)
        assert not svc._INFLIGHT
    asyncio.run(main())
    assert generate.call_count == 1


def test_inflight_probe_reads_single_flight_table():
    """读取接口据此回报 pending：只读单飞表，不排程。"""
    assert svc.is_glb_anchor_generation_inflight(13) is False
    svc._INFLIGHT.add(13)
    assert svc.is_glb_anchor_generation_inflight("13") is True
    assert svc.is_glb_anchor_generation_inflight("abc") is False
