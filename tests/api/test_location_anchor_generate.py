"""GLB 场景锚点生成的接口层单测（以世界元数据为准，§30.7.27）。

守护点：
- POST /api/locations/{id}/anchors/generate：仅创建者；场景不存在 404；同步
  等待并把服务层 status 原样放回 data；整体超时 504；意外异常 500；传给
  服务层的是剥掉 Bearer 的令牌；
- POST /api/locations/{id}/scene-asset：保存后仍无锚点 → 创建者触发后台补
  锚点（摆完再首次保存：保存是唯一的自动触发点），先清退避再排程，响应带
  data.anchor_generation（ready / pending / skipped）；已有锚点不排程；
- GET /api/locations/{id}/spatial：只回报 anchor_generation、**不排程**（读取
  不触发生成）：已有锚点 ready、后台正在生成 pending、其余 skipped；
- POST /scene/{id}/scene-plate/ensure：phase1 判 no_reference_yaw 时先补锚点，
  补上后重判一次；补不上按原状态返回，不抛不阻断生图。
"""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import server
from server import (
    generate_location_anchors,
    get_location_spatial,
    save_location_scene_asset,
)
import api.storyboard as storyboard_api
import services.storyboard_spatial as spatial_pkg
from services.storyboard_spatial import glb_anchor_service as svc

GLB_URL = "http://testserver/upload/scene/glb/room.glb"
ANCHORS = {
    "default": {"eye": {"x": 0, "y": 1.6, "z": 2.5},
                "target": {"x": 0, "y": 1.2, "z": -3.2}, "fov": 45.0},
    "opposite": None,
}


def _location(*, user_id=1, glb_url=GLB_URL, anchor_json=None):
    """模拟 location 行（to_dict 与 model/location.py 同口径）。"""
    def to_dict():
        return {
            "id": 10, "world_id": 3, "name": "余杭县衙大堂", "user_id": user_id,
            "glb_url": glb_url, "anchor_json": anchor_json,
            "three_scene_code": None, "three_scene_code_initial": None,
            "entrances": None, "reference_yaw": 180.0,
            "reference_images": [], "spatial_json": None,
        }
    return SimpleNamespace(
        id=10, world_id=3, name="余杭县衙大堂", user_id=user_id, parent_id=None,
        glb_url=glb_url, anchor_json=anchor_json,
        three_scene_code=None, three_scene_code_initial=None, entrances=None,
        reference_yaw=180.0, reference_image="/upload/location/pic/a.png",
        spatial_json=None, to_dict=to_dict,
    )


def _body(resp):
    return json.loads(resp.body)


# ---------------------------------------------------------------------------
# POST /api/locations/{id}/anchors/generate
# ---------------------------------------------------------------------------

def _generate(row, *, result=None, error=None, request_user_id=1):
    ensure = AsyncMock(return_value=result)
    if error is not None:
        ensure.side_effect = error
    with patch.object(server.LocationModel, "get_by_id", return_value=row), \
         patch.object(svc, "ensure_location_glb_anchors", ensure):
        resp = asyncio.run(generate_location_anchors(
            10, auth_token="Bearer tok", user_id=request_user_id))
    return resp, ensure


def test_generate_404_when_location_missing():
    resp, ensure = _generate(None)
    assert resp.status_code == 404
    ensure.assert_not_called()


def test_generate_rejects_non_owner_without_calling_service():
    resp, ensure = _generate(_location(user_id=2), request_user_id=1)
    assert resp.status_code == 403
    ensure.assert_not_called()


@pytest.mark.parametrize("status", ["ready", "generated", "skipped", "failed"])
def test_generate_returns_service_status_with_stripped_token(status):
    result = {"status": status, "anchors": ANCHORS if status != "failed" else None}
    if status in ("skipped", "failed"):
        result["reason"] = "vl_unavailable"
    resp, ensure = _generate(_location(), result=result)
    assert resp.status_code == 200
    body = _body(resp)
    assert body["code"] == 0
    assert body["data"] == result
    assert body["message"]
    # 令牌剥掉 Bearer 前缀再交给服务层；用户取自 X-User-Id 头
    assert ensure.call_args.args == (10,)
    assert ensure.call_args.kwargs == {"user_id": 1, "auth_token": "tok"}


def test_generate_timeout_is_504():
    async def slow(*_args, **_kwargs):
        await asyncio.sleep(1)

    with patch.object(server.LocationModel, "get_by_id", return_value=_location()), \
         patch.object(svc, "ensure_location_glb_anchors", slow), \
         patch.object(server, "GLB_ANCHOR_GENERATE_API_TIMEOUT", 0.05):
        resp = asyncio.run(generate_location_anchors(10, auth_token=None, user_id=1))
    assert resp.status_code == 504
    assert _body(resp)["error_code"] == "generate_timeout"


def test_generate_unexpected_error_is_500():
    resp, _ensure = _generate(_location(), error=RuntimeError("db down"))
    assert resp.status_code == 500
    assert "db down" in _body(resp)["message"]


# ---------------------------------------------------------------------------
# GET /api/locations/{id}/spatial
# ---------------------------------------------------------------------------

def _spatial(row, *, request_user_id=1, inflight=False):
    with patch.object(server.LocationModel, "get_by_id", return_value=row), \
         patch.object(server.LocationModel, "get_children", return_value=[]), \
         patch.object(server, "_ensure_world_access"), \
         patch.object(svc, "reset_glb_anchor_backoff") as reset, \
         patch.object(svc, "schedule_location_glb_anchors") as schedule, \
         patch.object(svc, "is_glb_anchor_generation_inflight", return_value=inflight):
        resp = asyncio.run(get_location_spatial(
            10, auth_token="Bearer tok", user_id=request_user_id))
    return _body(resp), schedule, reset


@pytest.mark.parametrize("request_user_id", [1, 2])
def test_spatial_never_schedules_generation(request_user_id):
    """摆完再首次保存：读取不触发生成（创建者、非创建者都不排程），只回报状态。"""
    body, schedule, reset = _spatial(_location(), request_user_id=request_user_id)
    assert body["success"] is True
    assert body["anchor_generation"] == "skipped"
    assert body["anchors"] == {"default": None, "opposite": None}
    schedule.assert_not_called()
    reset.assert_not_called()


def test_spatial_reports_pending_while_generation_inflight():
    body, schedule, _reset = _spatial(_location(), inflight=True)
    assert body["anchor_generation"] == "pending"
    schedule.assert_not_called()


def test_spatial_ready_when_anchors_exist():
    body, schedule, _reset = _spatial(_location(anchor_json=json.dumps(ANCHORS)), inflight=True)
    assert body["anchor_generation"] == "ready"
    assert body["anchors"]["default"] == ANCHORS["default"]
    schedule.assert_not_called()


def test_spatial_skipped_when_not_glb_bound():
    body, schedule, _reset = _spatial(_location(glb_url=None), inflight=True)
    assert body["anchor_generation"] == "skipped"
    schedule.assert_not_called()


# ---------------------------------------------------------------------------
# POST /api/locations/{id}/scene-asset
# ---------------------------------------------------------------------------

def _save(row, *, anchor_json, request_user_id=1, reread=None):
    """reread：保存后回读到的行（缺省仍是保存前的那一行，模拟「仍无锚点」）。"""
    pending = [row] if reread is None else [row, reread]

    def next_row(_record_id):
        # 用完最后一行后原样重复：工作线程里抛 StopIteration 会让 future 永不完成
        return pending.pop(0) if len(pending) > 1 else pending[0]

    with patch.object(server.LocationModel, "get_by_id", side_effect=next_row), \
         patch.object(server.LocationModel, "update", return_value=1), \
         patch.object(svc, "reset_glb_anchor_backoff") as reset, \
         patch.object(svc, "schedule_location_glb_anchors", return_value=True) as schedule:
        resp = asyncio.run(save_location_scene_asset(
            10, glb_file=None, anchor_json=anchor_json, spatial_json=None,
            auth_token="Bearer tok", user_id=request_user_id))
    return _body(resp), schedule, reset


def test_scene_asset_save_schedules_when_still_no_anchors():
    """编辑器保存不上送锚点（§30.7.22）：保存后仍无锚点 → 创建者触发后台补。"""
    body, schedule, reset = _save(_location(), anchor_json='{"default": null, "opposite": null}')
    assert body["code"] == 0
    assert body["data"]["anchor_generation"] == "pending"
    assert body["data"]["anchors"] == {"default": None, "opposite": None}
    # 保存可能改了布局：先清退避再排程（顺序：清在前）
    reset.assert_called_once_with(10)
    assert schedule.call_args.kwargs == {"user_id": 1, "auth_token": "tok"}


def test_scene_asset_save_reports_ready_when_anchor_saved():
    saved = {"default": ANCHORS["default"], "opposite": None}
    body, schedule, reset = _save(
        _location(), anchor_json=json.dumps(saved),
        reread=_location(anchor_json=json.dumps(saved)))
    assert body["data"]["anchor_generation"] == "ready"
    assert body["data"]["anchors"]["default"]["eye"] == ANCHORS["default"]["eye"]
    schedule.assert_not_called()
    reset.assert_not_called()


# ---------------------------------------------------------------------------
# POST /scene/{id}/scene-plate/ensure：no_reference_yaw 前置补锚点
# ---------------------------------------------------------------------------

class _Request:
    def __init__(self):
        self._body = {}

    async def json(self):
        return self._body


def _scene(location_id=10):
    return SimpleNamespace(
        id=55, storyboard_id=5,
        prompt_json=json.dumps({"location": {"id": location_id}}) if location_id else "{}")


def _plate(scene, phase_results, *, ensure_result=None, error=None):
    phase = MagicMock(side_effect=list(phase_results))
    ensure = AsyncMock(return_value=ensure_result)
    if error is not None:
        ensure.side_effect = error
    access = AsyncMock(return_value=(scene, None))
    # 直调未装饰的协程：require_permission 的真实鉴权不在本测试范围
    endpoint = storyboard_api.ensure_scene_plate.__wrapped__
    with patch.object(storyboard_api, "_ensure_scene_access", access), \
         patch.object(storyboard_api, "_spatial_capability_gate", return_value=None), \
         patch.object(spatial_pkg, "ensure_scene_plate_phase1", phase), \
         patch.object(spatial_pkg, "ensure_scene_plate_submit", MagicMock()), \
         patch.object(svc, "ensure_location_glb_anchors", ensure):
        resp = asyncio.run(endpoint(_Request(), 55, auth_token="Bearer tok", user_id=1))
    return _body(resp), phase, ensure


NO_BASELINE = {"status": "not_needed", "reason": "no_reference_yaw"}


def test_plate_ensure_backfills_anchors_then_rechecks():
    body, phase, ensure = _plate(
        _scene(), [NO_BASELINE, {"status": "ready", "url": "/upload/plate.png"}],
        ensure_result={"status": "generated", "anchors": ANCHORS})
    assert body == {"status": "ready", "url": "/upload/plate.png"}
    assert phase.call_count == 2
    assert ensure.call_args.args == (10,)
    assert ensure.call_args.kwargs == {"user_id": 1, "auth_token": "tok"}


def test_plate_material_caption_fetches_scene_photo_without_user():
    """材质描述识图取的是共享目录下的场景照片（取自场景行）：不带 user_id。

    带 user_id 会被限定到该用户的 workflow 目录而报「非法的图片路径」，材质
    描述静默生成失败（2026-12-19 真机：只有照片是绝对地址的大堂有描述）。
    """
    phase = MagicMock(return_value={
        "status": "need_build", "location_id": 10,
        "reference_image": "/upload/location/pic/a.png",
    })
    describe = AsyncMock(return_value={"success": True, "description": "青砖、木柱"})
    saved = MagicMock()
    submitted = MagicMock(return_value={"status": "submitted"})
    endpoint = storyboard_api.ensure_scene_plate.__wrapped__
    with patch.object(storyboard_api, "_ensure_scene_access",
                      AsyncMock(return_value=(_scene(), None))), \
         patch.object(storyboard_api, "_spatial_capability_gate", return_value=None), \
         patch.object(spatial_pkg, "ensure_scene_plate_phase1", phase), \
         patch.object(spatial_pkg, "save_material_caption", saved), \
         patch.object(spatial_pkg, "ensure_scene_plate_submit", submitted), \
         patch.object(storyboard_api, "describe_image", describe):
        resp = asyncio.run(endpoint(_Request(), 55, auth_token="Bearer tok", user_id=1))
    assert _body(resp) == {"status": "submitted"}
    assert describe.call_args.args == ("/upload/location/pic/a.png",)
    assert describe.call_args.kwargs == {"user_id": None, "purpose": "location_material"}
    saved.assert_called_once_with(10, "青砖、木柱")
    # 提交阶段拿到刚生成的材质描述
    assert submitted.call_args.args[0]["material_caption"] == "青砖、木柱"


@pytest.mark.parametrize("ensure_result,error", [
    ({"status": "failed", "reason": "vl_unavailable", "anchors": None}, None),
    ({"status": "skipped", "reason": "retry_backoff", "anchors": None}, None),
    (None, RuntimeError("vl down")),
    (None, asyncio.TimeoutError()),
])
def test_plate_ensure_keeps_not_needed_when_backfill_fails(ensure_result, error):
    body, phase, ensure = _plate(_scene(), [NO_BASELINE], ensure_result=ensure_result, error=error)
    assert body == NO_BASELINE
    assert phase.call_count == 1
    assert ensure.call_count == 1


def test_plate_ensure_skips_backfill_for_other_not_needed_reasons():
    state = {"status": "not_needed", "reason": "no_camera"}
    body, phase, ensure = _plate(_scene(), [state])
    assert body == state
    ensure.assert_not_called()


@pytest.mark.parametrize("scene", [_scene(None), _scene(0), SimpleNamespace(id=55, prompt_json=None)])
def test_plate_backfill_helper_needs_a_location(scene):
    async def run():
        return await storyboard_api._ensure_glb_anchors_for_plate(scene, 1, "Bearer tok")

    ensure = AsyncMock(return_value={"status": "generated"})
    with patch.object(svc, "ensure_location_glb_anchors", ensure):
        assert asyncio.run(run()) is False
    ensure.assert_not_called()


def test_plate_backfill_helper_reports_only_generated():
    async def run(result):
        return await storyboard_api._ensure_glb_anchors_for_plate(_scene(), 1, "tok")

    for result, expected in (({"status": "generated"}, True), ({"status": "ready"}, False)):
        with patch.object(svc, "ensure_location_glb_anchors", AsyncMock(return_value=result)):
            assert asyncio.run(run(result)) is expected
