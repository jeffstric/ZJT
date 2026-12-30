"""场景宽幅环境图 ensure 端点单测：trigger=false 轮询只读不重复触发（零 DB、零生图）。"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from api import storyboard as storyboard_api
import services.storyboard_spatial as spatial_pkg


@pytest.fixture
def env(monkeypatch):
    box = {
        "state": {"status": "missing"},
        "inflight": False,
        "schedule_calls": [],
        "loc": SimpleNamespace(id=6951, user_id=111),
    }
    monkeypatch.setattr(storyboard_api, "get_user_id_from_header", lambda _uid: 111)
    monkeypatch.setattr(storyboard_api, "ensure_resource_access", lambda *a, **k: None)
    monkeypatch.setattr(storyboard_api.LocationModel, "get_by_id", staticmethod(lambda _lid: box["loc"]))
    # ensure 端点在函数体内 from services.storyboard_spatial import ...，需 patch 包属性
    monkeypatch.setattr(spatial_pkg, "scene_wide_state", lambda _loc: box["state"])
    monkeypatch.setattr(spatial_pkg, "is_scene_wide_inflight", lambda _lid: box["inflight"])
    monkeypatch.setattr(
        spatial_pkg, "schedule_auto_generate_scene_wide",
        lambda lid, auth_token="": box["schedule_calls"].append((lid, auth_token)),
    )
    return box


def _call(trigger_marker=True):
    fn = getattr(storyboard_api.ensure_location_scene_wide, "__wrapped__", storyboard_api.ensure_location_scene_wide)
    kwargs = dict(
        request=SimpleNamespace(), location_id=6951, auth_token="Bearer tok-test", user_id=111,
    )
    if trigger_marker is not None:
        kwargs["trigger"] = trigger_marker
    resp = asyncio.run(fn(**kwargs))
    return resp.status_code, json.loads(resp.body)


@pytest.mark.parametrize(
    "state,inflight",
    [({"status": "missing"}, False)],
)
def test_poll_trigger_false_missing_never_schedules(env, state, inflight):
    """核心回归：轮询（trigger=false）时后台未在跑，返回 missing 且绝不触发新生成。"""
    env["state"] = state
    env["inflight"] = inflight
    code, body = _call(trigger_marker=False)
    assert code == 200 and body["status"] == "missing"
    assert env["schedule_calls"] == []


def test_poll_trigger_false_inflight_returns_generating_without_schedule(env):
    env["inflight"] = True
    code, body = _call(trigger_marker=False)
    assert code == 200 and body["status"] == "generating"
    assert env["schedule_calls"] == []


def test_poll_trigger_false_ready_returns_url(env):
    env["state"] = {"status": "ready", "url": "/upload/location/wide/w1.jpg"}
    code, body = _call(trigger_marker=False)
    assert code == 200 and body["status"] == "ready"
    assert body["url"] == "/upload/location/wide/w1.jpg"
    assert env["schedule_calls"] == []


def test_first_ensure_default_trigger_schedules_once_and_strips_bearer(env):
    """默认 trigger=true 且空闲 missing：触发一次后台生成并返回 generating，token 已剥 Bearer。"""
    code, body = _call(trigger_marker=None)  # 不传 trigger 参数，走默认 True
    assert code == 200 and body["status"] == "generating"
    assert env["schedule_calls"] == [(6951, "tok-test")]


def test_first_ensure_inflight_does_not_reschedule(env):
    env["inflight"] = True
    code, body = _call(trigger_marker=True)
    assert code == 200 and body["status"] == "generating"
    assert env["schedule_calls"] == []
