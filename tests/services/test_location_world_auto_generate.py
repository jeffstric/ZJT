"""场景保存后自动生成 3D 空间（schedule_auto_generate_world）单测。

守护点：触发条件复核（默认图非空 + 世界为空才生成；GLB 唯一权威 §30：
绑定 GLB 环境的场景直接跳过）；进程内 inflight 防并发双跑；批量生成走
全局信号量限流；落库前二次复核（生成期间世界已出现/改绑 GLB 则放弃）；
失败仅记日志且清理 inflight；Bearer 前缀剥离。
"""
import asyncio
from types import SimpleNamespace

import pytest

from services.storyboard_spatial import location_world_generate as lwg


def _row(*, location_id=10, code=None, image="/upload/location/pic/a.png", glb_url=None):
    return SimpleNamespace(
        id=location_id, user_id=1, world_id=3, name="403室",
        reference_image=image, three_scene_code=code, glb_url=glb_url,
    )


GENERATED = {
    "world_code": "startScene('403室');\nmakeStage('地面', 4.2, 6, 0, 0, {h: 0.06});\nsetAnchor('default', 0, 1.6, -2.6, 0, 1.3, 2.5, 45);",
    "diagnostics": [],
    "model": {"name": "vl-model"},
    "attempts": 1,
    "camera_source": "photo_vl",
    "stage_count": 4,
}


def _install_fakes(monkeypatch, rows, *, generated=None, generate_exc=None):
    """安装假 DB / 生成 / 落库；rows 为 get_by_id 依次返回的行（ list 消费）。"""
    gen_calls, persist_calls = [], []
    state = {"rows": list(rows)}

    def fake_get_by_id(_id):
        if state["rows"]:
            return state["rows"].pop(0)
        return rows[-1] if rows else None

    async def fake_generate(location, *, auth_token=None, model_hint=None):
        gen_calls.append({
            "location_id": location.id,
            "auth_token": auth_token,
            "model_hint": model_hint,
        })
        if generate_exc is not None:
            raise generate_exc
        return generated or dict(GENERATED)

    def fake_persist(location_id, new_world, *, previous):
        persist_calls.append({"location_id": location_id, "world": new_world, "previous": previous})
        return {"id": location_id}

    monkeypatch.setattr(lwg.LocationModel, "get_by_id", fake_get_by_id)
    monkeypatch.setattr(lwg, "generate_location_world", fake_generate)
    monkeypatch.setattr(lwg, "persist_generated_world", fake_persist)
    return gen_calls, persist_calls


def _schedule_and_await(location_id=10, *, auth_token="Bearer raw-token", resolver=None):
    async def _run():
        task = lwg.schedule_auto_generate_world(
            location_id, auth_token=auth_token, resolve_world_default=resolver or (lambda uid, wid: None),
        )
        if task is not None:
            await task
        return task
    return asyncio.run(_run())


def test_generates_and_persists_when_conditions_hold(monkeypatch):
    row = _row()
    gen_calls, persist_calls = _install_fakes(monkeypatch, [row, row])

    task = _schedule_and_await()

    assert task is not None
    assert len(gen_calls) == 1
    assert gen_calls[0]["auth_token"] == "raw-token"  # Bearer 已剥离
    assert len(persist_calls) == 1
    assert persist_calls[0]["world"] == GENERATED["world_code"]
    assert persist_calls[0]["previous"] is row
    # worker 结束后 inflight 清理：可再次调度
    again = _schedule_and_await()
    assert again is not None


def test_skips_when_world_exists(monkeypatch):
    gen_calls, persist_calls = _install_fakes(monkeypatch, [_row(code="startScene('x');")])
    assert _schedule_and_await() is not None
    assert gen_calls == []
    assert persist_calls == []


def test_skips_when_glb_bound(monkeypatch):
    """GLB 唯一权威（§30）：绑定 GLB 环境的场景已有 3D 权威源（网页版
    编辑器维护），不再自动生成体块世界。"""
    gen_calls, persist_calls = _install_fakes(
        monkeypatch, [_row(glb_url="/assets/scenes/hall.glb")])
    assert _schedule_and_await() is not None
    assert gen_calls == []
    assert persist_calls == []


def test_abandons_persist_when_glb_bound_mid_generation(monkeypatch):
    """落库前二次复核：生成期间场景改绑 GLB（编辑器重新保存），放弃落库。"""
    gen_calls, persist_calls = _install_fakes(
        monkeypatch, [_row(), _row(glb_url="/assets/scenes/hall.glb")])
    _schedule_and_await()
    assert len(gen_calls) == 1   # 生成已开跑（触发复核时尚未绑定）
    assert persist_calls == []   # 但落库被二次复核拦下


def test_skips_when_no_reference_image(monkeypatch):
    gen_calls, persist_calls = _install_fakes(monkeypatch, [_row(image="  ")])
    assert _schedule_and_await() is not None
    assert gen_calls == []
    assert persist_calls == []


def test_returns_none_while_inflight(monkeypatch):
    row = _row()
    gen_calls, persist_calls = _install_fakes(monkeypatch, [row, row])

    async def _run():
        first = lwg.schedule_auto_generate_world(
            10, auth_token=None, resolve_world_default=lambda uid, wid: None)
        second = lwg.schedule_auto_generate_world(
            10, auth_token=None, resolve_world_default=lambda uid, wid: None)
        assert second is None
        await first
        return first

    assert asyncio.run(_run()) is not None
    assert len(gen_calls) == 1
    assert len(persist_calls) == 1


def test_abandons_persist_when_world_appears_mid_generation(monkeypatch):
    world = "startScene('403室');"
    gen_calls, persist_calls = _install_fakes(monkeypatch, [_row(), _row(code=world)])

    assert _schedule_and_await() is not None
    assert len(gen_calls) == 1  # 生成已发生
    assert persist_calls == []  # 但落库被放弃（手动/并发先到）


def test_failure_clears_inflight(monkeypatch):
    row = _row()
    gen_calls, _ = _install_fakes(
        monkeypatch, [row, row, row, row], generate_exc=RuntimeError("vl down"))
    assert _schedule_and_await() is not None
    # 失败后 inflight 已清理，可再次调度（同样会失败但不外抛）
    assert _schedule_and_await() is not None
    assert len(gen_calls) == 2


def test_world_default_flows_into_model_hint(monkeypatch):
    row = _row()
    gen_calls, _ = _install_fakes(monkeypatch, [row, row])
    seen = {}

    def fake_build_model_hint(payload, world_default):
        seen["payload"] = payload
        seen["world_default"] = world_default
        return {"model": "world-default-vl"}

    monkeypatch.setattr(lwg, "build_model_hint", fake_build_model_hint)
    resolver_calls = []

    def resolver(uid, wid):
        resolver_calls.append((uid, wid))
        return {"model": "世界默认", "model_id": 5, "vendor_id": 4}

    assert _schedule_and_await(resolver=resolver) is not None
    assert resolver_calls == [("1", "3")]
    assert seen["payload"] == {}
    assert seen["world_default"] == {"model": "世界默认", "model_id": 5, "vendor_id": 4}
    assert gen_calls[0]["model_hint"] == {"model": "world-default-vl"}


@pytest.mark.parametrize("raw,expected", [
    ("Bearer abc.def", "abc.def"),
    ("bearer abc", "abc"),
    ("abc", "abc"),
    ("", None),
    (None, None),
])
def test_strip_bearer_prefix(raw, expected):
    assert lwg._strip_bearer_prefix(raw) == expected
