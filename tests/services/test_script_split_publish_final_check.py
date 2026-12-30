# -*- coding: utf-8 -*-
"""发布终检对「非故事板来源（画布直拆）」的接线测试。

背景（2026-12-20 画布工作流 14 分镜 2）：越界钳制等发布终检挂在 step_publish 的
故事板分支里，画布直拆（source=video_workflow）在函数开头就被标记完成，守卫
从不执行——GLB 房间进深 4.5m，拆分模型把角色摆到 z=2.6，导演台人偶站在墙外。

覆盖：
1. 画布来源：越界站位被钳进房间并随 final_result_json 落库，落库先于
   update_status(completed)（最终结果接口只在 completed 后可取）；
2. 无可修复、无诊断时不落库（重入不产生多余写）；
3. 只有诊断追加时也落库（画布没有 build_storyboard_scenes 帮它持久化诊断）；
4. 守卫自身异常 fail-open：不落库、照常 completed；
5. 世界分解（有 DB 副作用的故事板专用步骤）不被调用；
6. 故事板路径口径不变：守卫顺序、返回计数、有修复才落库且落库在物化之前；
7. 参照物锚定守卫（glb_object_anchor，2026-12-20 同一事故的「站错侧」）：画布来源
   点名了参照物却站反的角色被吸附并落库；取景守卫看到的是吸附后的站位；点名
   对不上只落诊断不动坐标；诊断重入不堆叠；只收绑定 GLB 的场景。
"""
import asyncio
import json
import logging
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.constant import ScriptSplitConstants
from services import script_split_engine as engine
from services.storyboard_spatial.glb_object_anchor import anchor_objects_from_spatial_meta

# 场景 8「莲记云吞面店」GLB 元数据：房间 5.02×4.5m（原点=地板中心）
ROOM_BOUNDS = {"min_x": -2.51, "max_x": 2.51, "min_z": -2.25, "max_z": 2.25}
# 事故代码缩样：卷帘门一侧的角色被摆到 z=2.6（房间 z 最大 2.25）
OUT_OF_ROOM_CODE = (
    "startScene('莲记云吞面店');\n"
    "loadEnv('http://localhost:13018/upload/scene/glb/scene_glb_x.glb');\n"
    "makeActor('李健明', 0.0, 2.6, {facing: 180, pose: 1});\n"
    "setCamera(0, 1.5, -0.4, 0, 1.12, 3.2, 45);"
)
IN_ROOM_CODE = (
    "makeActor('李健明', 0.5, 0.5, {facing: 180, pose: 1});\n"
    "setCamera(0, 1.5, -0.4, 0, 1.12, 0.5, 45);"
)
# GLB 场景空间元数据缩样：卷帘门在房间北侧 z=-2.17
ANCHOR_META = json.dumps({
    "room": {"width": 5.02, "depth": 4.5, "height": 3.2},
    "objects": [{"name": "顶部卷帘门", "position": [0.0, 1.25, -2.17], "size": [3.0, 2.5, 0.16]}],
})
ANCHOR_OBJECTS = anchor_objects_from_spatial_meta(ANCHOR_META)
# 模型点名了卷帘门、却按「门在南墙」把人摆到 z=2.6（真机画布工作流 14 的形态）
ANCHOR_CODE = OUT_OF_ROOM_CODE.replace(
    "{facing: 180, pose: 1}", "{facing: 180, pose: 1, near: '顶部卷帘门'}",
)
# 点名了清单里没有的物体
UNRESOLVED_CODE = IN_ROOM_CODE.replace(
    "{facing: 180, pose: 1}", "{facing: 180, pose: 1, near: '铁卷闸'}",
)
DIAGNOSTIC_APPENDERS = (
    "_append_desc_stage_conflict_diagnostics",
    "_append_desc_facing_back_diagnostics",
    "_append_segment_chain_integrity_diagnostics",
    "_append_actor_not_on_chain_diagnostics",
)


class _FakeTask:
    """内存 task 对象，模拟 step_publish 用到的 ScriptSplitTask 接口。"""

    def __init__(self, final_result, **cfg):
        self.id = 25
        self.user_id = 1
        self.auth_token = "tok"
        self.status = "publishing"
        self.script_content = "场景 莲记云吞面店 夜"
        self._final = final_result
        self._cfg = cfg

    def get_request_config(self):
        return self._cfg

    def get_final_result(self):
        return self._final

    def get_accepted_registry(self):
        return {}

    def get_segment_plan(self):
        return None


def _final_result(code):
    return {
        "characters": [{"id": "char_001", "name": "李健明"}],
        "locations": [{
            "id": "loc_001", "name": "莲记云吞面店", "location_db_id": 8, "parent_id": None,
        }],
        "shot_groups": [{"group_id": "grp_001", "shots": [{
            "shot_id": "s001",
            "shot_number": 1,
            "db_location_id": 8,
            "location_id": "loc_001",
            "location_name": "莲记云吞面店",
            "three_scene_code": code,
        }]}],
    }


def _shot(final_result):
    return final_result["shot_groups"][0]["shots"][0]


def _canvas_task(code):
    return _FakeTask(
        _final_result(code),
        source="video_workflow", world_id=2,
        enable_director_stage=True, workflow_ratio="16:9",
    )


@pytest.fixture
def calls(monkeypatch):
    """模型层调用记账；重守卫与诊断默认零修复，只留真实的越界钳制。"""
    events = []

    def record_save(task_id, **fields):
        events.append(("save", task_id, fields))

    def record_status(task_id, status, **kwargs):
        events.append(("status", task_id, status))

    monkeypatch.setattr(engine.ScriptSplitTaskModel, "save_field", staticmethod(record_save))
    monkeypatch.setattr(engine.ScriptSplitTaskModel, "update_status", staticmethod(record_status))
    monkeypatch.setattr(engine, "_load_stage_blocks_by_location", lambda parsed: {})
    monkeypatch.setattr(engine, "_load_location_worlds_by_id", lambda parsed: [])
    monkeypatch.setattr(engine, "_load_room_bounds_by_location", lambda parsed: {8: ROOM_BOUNDS})
    monkeypatch.setattr(engine, "_load_glb_anchor_objects_by_location", lambda parsed: {})
    monkeypatch.setattr(engine, "_repair_three_scene_framing", lambda parsed, context: 0)
    monkeypatch.setattr(engine, "_repair_axis_crossing", lambda task, parsed, context: 0)
    monkeypatch.setattr(engine, "_reinstate_prop_builds_from_checkpoints", lambda task_id, parsed: 0)
    for name in DIAGNOSTIC_APPENDERS:
        monkeypatch.setattr(engine, name, lambda *args: 0)
    return events


# ---------------------------------------------------------------------------
# 画布直拆（非故事板来源）
# ---------------------------------------------------------------------------

def test_canvas_split_clamps_out_of_room_actor_and_persists_before_completed(calls):
    task = _canvas_task(OUT_OF_ROOM_CODE)

    asyncio.run(engine.step_publish(task))

    shot = _shot(task.get_final_result())
    assert "makeActor('李健明', 0, 1.95, {facing: 180, pose: 1});" in shot["three_scene_code"]
    assert [d["code"] for d in shot["location_diagnostics"]] == ["three_code_position_clamped"]
    # 先落库、后标记完成：前端轮询到 completed 时取到的就是终检后的代码
    assert [kind for kind, _, _ in calls] == ["save", "status"]
    assert calls[-1][2] == ScriptSplitConstants.STATUS_COMPLETED
    saved = calls[0][2]["final_result_json"]["shot_groups"][0]["shots"][0]
    assert saved["three_scene_code"] == shot["three_scene_code"]
    assert saved["location_diagnostics"] == shot["location_diagnostics"]


def test_canvas_split_without_violation_persists_nothing(calls):
    task = _canvas_task(IN_ROOM_CODE)

    asyncio.run(engine.step_publish(task))

    assert [kind for kind, _, _ in calls] == ["status"]
    assert calls[-1][2] == ScriptSplitConstants.STATUS_COMPLETED
    assert _shot(task.get_final_result())["three_scene_code"] == IN_ROOM_CODE


def test_canvas_split_persists_diagnostics_only_change(calls, monkeypatch):
    def append_facing_back(task, parsed, context):
        _shot(parsed).setdefault("location_diagnostics", []).append(
            {"code": "desc_facing_back_conflict", "severity": "warning", "message": "机位在角色背后"}
        )
        return 1

    monkeypatch.setattr(engine, "_append_desc_facing_back_diagnostics", append_facing_back)
    task = _canvas_task(IN_ROOM_CODE)

    asyncio.run(engine.step_publish(task))

    assert [kind for kind, _, _ in calls] == ["save", "status"]
    saved_codes = [
        d["code"]
        for d in calls[0][2]["final_result_json"]["shot_groups"][0]["shots"][0]["location_diagnostics"]
    ]
    assert saved_codes == ["desc_facing_back_conflict"]


def test_canvas_split_guard_failure_is_fail_open(calls, monkeypatch):
    def boom(parsed, context):
        raise RuntimeError("boom")

    monkeypatch.setattr(engine, "_repair_three_scene_framing", boom)
    task = _canvas_task(OUT_OF_ROOM_CODE)

    asyncio.run(engine.step_publish(task))

    # 终检异常不阻断完成，也不落库半成品：最终结果原样保留
    assert [kind for kind, _, _ in calls] == ["status"]
    assert calls[-1][2] == ScriptSplitConstants.STATUS_COMPLETED
    assert _shot(task.get_final_result())["three_scene_code"] == OUT_OF_ROOM_CODE


def test_canvas_split_without_final_result_skips_checks(calls, monkeypatch):
    guard = AsyncMock()
    monkeypatch.setattr(engine, "_run_publish_guard_repairs", guard)
    task = _FakeTask(None, source="video_workflow")

    asyncio.run(engine.step_publish(task))

    guard.assert_not_awaited()
    assert [kind for kind, _, _ in calls] == ["status"]


def test_canvas_split_never_runs_world_decomposition(calls, monkeypatch):
    """世界分解有 DB 副作用（写 location.three_scene_code），是故事板物化专用。"""
    from api import storyboard as storyboard_api

    def forbidden(*args, **kwargs):
        pytest.fail("画布直拆不得执行世界分解 decompose_parsed_three_codes")

    monkeypatch.setattr(storyboard_api, "decompose_parsed_three_codes", forbidden)

    asyncio.run(engine.step_publish(_canvas_task(OUT_OF_ROOM_CODE)))

    assert [kind for kind, _, _ in calls] == ["save", "status"]


# ---------------------------------------------------------------------------
# 画布直拆：参照物锚定守卫
# ---------------------------------------------------------------------------

def test_canvas_split_snaps_actor_to_declared_object_and_persists(calls, monkeypatch):
    """点名了卷帘门却站到房间另一头：吸附到卷帘门旁（朝向同步镜像），而不是
    只被越界钳制拉到南墙边 z=1.95。"""
    monkeypatch.setattr(
        engine, "_load_glb_anchor_objects_by_location", lambda parsed: {8: ANCHOR_OBJECTS})
    task = _canvas_task(ANCHOR_CODE)

    asyncio.run(engine.step_publish(task))

    shot = _shot(task.get_final_result())
    assert (
        "makeActor('李健明', 0, -1.59, {facing: 0, pose: 1, near: '顶部卷帘门'});"
        in shot["three_scene_code"]
    )
    assert [d["code"] for d in shot["location_diagnostics"]] == [
        "three_code_anchor_snapped", "three_code_anchor_facing_mirrored",
    ]
    assert [kind for kind, _, _ in calls] == ["save", "status"]
    assert calls[-1][2] == ScriptSplitConstants.STATUS_COMPLETED
    saved = calls[0][2]["final_result_json"]["shot_groups"][0]["shots"][0]
    assert saved["three_scene_code"] == shot["three_scene_code"]
    assert saved["location_diagnostics"] == shot["location_diagnostics"]


def test_anchor_snap_happens_before_framing_guard(calls, monkeypatch):
    seen = {}

    def framing(parsed, context):
        seen["code"] = _shot(parsed)["three_scene_code"]
        return 0

    monkeypatch.setattr(engine, "_repair_three_scene_framing", framing)
    monkeypatch.setattr(
        engine, "_load_glb_anchor_objects_by_location", lambda parsed: {8: ANCHOR_OBJECTS})

    asyncio.run(engine.step_publish(_canvas_task(ANCHOR_CODE)))

    # 取景守卫拿到的是吸附后的站位：机位对准的是人最终站的位置
    assert "makeActor('李健明', 0, -1.59, {facing: 0," in seen["code"]


def test_canvas_split_persists_anchor_warning_without_moving_actor(calls, monkeypatch):
    monkeypatch.setattr(
        engine, "_load_glb_anchor_objects_by_location", lambda parsed: {8: ANCHOR_OBJECTS})
    task = _canvas_task(UNRESOLVED_CODE)

    asyncio.run(engine.step_publish(task))

    shot = _shot(task.get_final_result())
    assert shot["three_scene_code"] == UNRESOLVED_CODE
    assert [d["code"] for d in shot["location_diagnostics"]] == ["three_code_anchor_object_unresolved"]
    assert "铁卷闸" in shot["location_diagnostics"][0]["message"]
    assert [kind for kind, _, _ in calls] == ["save", "status"]


def test_anchor_diagnostics_do_not_stack_on_rerun():
    parsed = _final_result(UNRESOLVED_CODE)

    first = engine._snap_three_scene_anchors(25, parsed, {8: ANCHOR_OBJECTS}, {8: ROOM_BOUNDS})
    second = engine._snap_three_scene_anchors(25, parsed, {8: ANCHOR_OBJECTS}, {8: ROOM_BOUNDS})

    assert (first, second) == (1, 0)
    assert [d["code"] for d in _shot(parsed)["location_diagnostics"]] == [
        "three_code_anchor_object_unresolved",
    ]
    # 场景没有元数据物体：零处理
    assert engine._snap_three_scene_anchors(25, parsed, {}, {8: ROOM_BOUNDS}) == 0


def test_anchor_guard_logs_model_compliance(caplog):
    """模型不点名 near 时坐标一律不动——守卫有没有生效只能从遵守率日志看。"""
    code = (
        "makeActor('李健明', 0.5, -1.4, {facing: 0, pose: 1, near: '顶部卷帘门'});\n"
        "makeActor('何秀莲', 0.8, 0.2, {facing: 0});\n"
        "setCamera(0, 1.5, -0.4, 0, 1.12, 0.5, 45);"
    )
    with caplog.at_level(logging.INFO, logger="services.script_split_engine"):
        engine._snap_three_scene_anchors(25, _final_result(code), {8: ANCHOR_OBJECTS}, {8: ROOM_BOUNDS})

    assert "GLB 场景镜 1、角色调用 2、点名 near 1、有诊断 0 镜" in caplog.text


def test_anchor_objects_loader_only_collects_glb_bound_locations(monkeypatch):
    """只收绑定 GLB 的场景（体块世界的固定件锚定走 three_slot_anchor）；
    无元数据物体 / 脏数据 / 查询失败的场景不入表，守卫对该镜跳过。"""
    from model import location as location_model

    glb = "http://localhost:13018/upload/scene/glb/{}.glb"
    rows = {
        8: SimpleNamespace(id=8, glb_url=glb.format("a"), spatial_json=ANCHOR_META),
        9: SimpleNamespace(id=9, glb_url="", spatial_json=ANCHOR_META),
        10: SimpleNamespace(id=10, glb_url=glb.format("b"), spatial_json=None),
        12: SimpleNamespace(id=12, glb_url=glb.format("d"), spatial_json="{bad"),
    }

    def get_by_id(location_id):
        if location_id == 11:
            raise RuntimeError("db down")
        return rows[location_id]

    monkeypatch.setattr(location_model.LocationModel, "get_by_id", staticmethod(get_by_id))
    parsed = _final_result(IN_ROOM_CODE)
    for location_id in (9, 10, "11", 12):
        parsed["shot_groups"][0]["shots"].append({
            "shot_id": "s%s" % location_id, "shot_number": location_id,
            "db_location_id": location_id, "three_scene_code": IN_ROOM_CODE,
        })

    assert engine._load_glb_anchor_objects_by_location(parsed) == {8: ANCHOR_OBJECTS}
    assert engine._load_glb_anchor_objects_by_location({}) == {}


# ---------------------------------------------------------------------------
# 共用的守卫修复段：顺序与计数
# ---------------------------------------------------------------------------

def test_guard_repairs_keep_publish_order_and_normalize_counts(monkeypatch):
    order = []

    def record(name, result):
        def run(*args, **kwargs):
            order.append(name)
            return result
        return run

    blocks = {8: [{"name": "圆形木餐桌"}]}
    worlds = [{"name": "莲记云吞面店", "world_code": "makeStage(...)"}]
    monkeypatch.setattr(engine, "_load_stage_blocks_by_location", record("blocks", blocks))
    monkeypatch.setattr(engine, "_load_location_worlds_by_id", record("worlds", worlds))
    monkeypatch.setattr(engine, "_repair_three_scene_framing", record("framing", 1))
    monkeypatch.setattr(engine, "_load_room_bounds_by_location", record("room_bounds", {8: ROOM_BOUNDS}))
    monkeypatch.setattr(
        engine, "_load_glb_anchor_objects_by_location", record("anchor_objects", {8: []}))
    monkeypatch.setattr(engine, "_snap_three_scene_anchors", record("anchors", 4))
    monkeypatch.setattr(engine, "_clamp_three_scene_bounds", record("clamp", 2))
    monkeypatch.setattr(engine, "_repair_axis_crossing", record("axis", 3))
    # _spatial_enabled() 关闭时该函数裸 return None：必须按 0 计，不能让日志格式化炸
    monkeypatch.setattr(engine, "_reinstate_prop_builds_from_checkpoints", record("props", None))
    task = _canvas_task(IN_ROOM_CODE)

    repairs, got_blocks, got_worlds = asyncio.run(
        engine._run_publish_guard_repairs(task, task.get_final_result(), "16:9", task.get_request_config())
    )

    # 参照物锚定先于取景守卫（人先挪到位、机位再对准）；越界钳制复用同一份房间包围盒
    assert order == [
        "blocks", "worlds", "room_bounds", "anchor_objects", "anchors",
        "framing", "clamp", "axis", "props",
    ]
    assert repairs == {"framing": 1, "bounds": 2, "axis": 3, "anchors": 4, "props": 0}
    assert (got_blocks, got_worlds) == (blocks, worlds)


def test_guard_repairs_skip_prop_reinstatement_when_director_stage_disabled(monkeypatch):
    reinstated = []

    monkeypatch.setattr(engine, "_load_stage_blocks_by_location", lambda parsed: {})
    monkeypatch.setattr(engine, "_load_location_worlds_by_id", lambda parsed: [])
    monkeypatch.setattr(engine, "_repair_three_scene_framing", lambda parsed, context: 0)
    monkeypatch.setattr(engine, "_load_room_bounds_by_location", lambda parsed: {})
    monkeypatch.setattr(engine, "_load_glb_anchor_objects_by_location", lambda parsed: {})
    monkeypatch.setattr(engine, "_clamp_three_scene_bounds", lambda parsed, bounds: 0)
    monkeypatch.setattr(engine, "_repair_axis_crossing", lambda task, parsed, context: 0)
    monkeypatch.setattr(
        engine, "_reinstate_prop_builds_from_checkpoints",
        lambda task_id, parsed: reinstated.append(task_id) or 1,
    )
    task = _FakeTask(_final_result(IN_ROOM_CODE), source="video_workflow")

    repairs, _, _ = asyncio.run(
        engine._run_publish_guard_repairs(task, task.get_final_result(), "", task.get_request_config())
    )

    assert reinstated == [] and repairs["props"] == 0


# ---------------------------------------------------------------------------
# 故事板路径口径不变
# ---------------------------------------------------------------------------

@pytest.fixture
def storyboard_publish(monkeypatch):
    """故事板发布全链桩（对齐 tests/storyboard/test_script_split_engine.py 的做法），
    只留发布终检与物化顺序可观测。返回 (order, calls)。"""
    from model.storyboard import StoryboardModel, StoryboardSceneModel
    from services import storyboard_location_bootstrap_service as bootstrap_module

    order, calls = [], []

    def record_save(task_id, **fields):
        order.append("save")
        calls.append(fields)

    monkeypatch.setattr(engine.ScriptSplitTaskModel, "save_field", staticmethod(record_save))
    monkeypatch.setattr(engine.ScriptSplitTaskModel, "update_status", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(StoryboardModel, "count_scenes_by_split_task", staticmethod(lambda task_id: 0))
    monkeypatch.setattr(StoryboardSceneModel, "list_by_storyboard", staticmethod(lambda storyboard_id: []))
    monkeypatch.setattr(
        StoryboardModel, "get_by_id",
        staticmethod(lambda storyboard_id: SimpleNamespace(style="电影感", workflow_ratio="16:9")),
    )
    monkeypatch.setattr(StoryboardModel, "create_scenes", staticmethod(lambda *args, **kwargs: 1))

    from api import storyboard as storyboard_api

    def build_scenes(parsed, style, **kwargs):
        order.append("scenes")
        return [{"title": "分镜1", "source_shot_key": "s001"}]

    monkeypatch.setattr(storyboard_api, "build_storyboard_scenes_from_parsed_script", build_scenes)
    monkeypatch.setattr(storyboard_api, "decompose_parsed_three_codes", lambda parsed: order.append("decompose"))

    class FakeBootstrapService:
        def bootstrap(self, parsed_data, world_id, user_id):
            return {"id_map": {"loc_001": 8}, "created_location_count": 0,
                    "reused_location_count": 1, "warnings": []}

    monkeypatch.setattr(bootstrap_module, "StoryboardLocationBootstrapService", FakeBootstrapService)

    async def existing_locations(_config):
        return [{"id": 8, "name": "莲记云吞面店", "parent_id": None}]

    monkeypatch.setattr(engine, "_load_current_db_locations", existing_locations)
    monkeypatch.setattr(engine, "_reconcile_voiceover_and_finalize", AsyncMock(return_value=None))

    async def inline(fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(engine.asyncio, "to_thread", inline)
    return order, calls


def _patch_final_check_recorders(monkeypatch, order, repairs, diagnosed):
    async def guards(task, final_result, workflow_ratio, cfg):
        order.append("guards:%s" % workflow_ratio)
        return repairs, {8: []}, [{"name": "w"}]

    async def diagnostics(task, final_result, workflow_ratio, blocks, worlds):
        order.append("diagnostics")
        return diagnosed

    monkeypatch.setattr(engine, "_run_publish_guard_repairs", guards)
    monkeypatch.setattr(engine, "_append_publish_final_diagnostics", diagnostics)


def _storyboard_task():
    return _FakeTask(
        _final_result(IN_ROOM_CODE),
        source="storyboard", storyboard_id=5, world_id=7, enable_director_stage=True,
    )


def test_storyboard_publish_runs_final_check_then_saves_then_materializes(storyboard_publish, monkeypatch):
    order, calls = storyboard_publish
    _patch_final_check_recorders(
        monkeypatch, order,
        {"framing": 1, "anchors": 0, "bounds": 0, "axis": 0, "props": 0}, diagnosed=0,
    )

    asyncio.run(engine.step_publish(_storyboard_task()))

    assert order == [
        "decompose", "guards:16:9", "save", "diagnostics", "scenes",
    ]
    assert "final_result_json" in calls[0]


def test_storyboard_publish_saves_nothing_when_final_check_finds_nothing(storyboard_publish, monkeypatch):
    order, calls = storyboard_publish
    _patch_final_check_recorders(
        monkeypatch, order,
        {"framing": 0, "anchors": 0, "bounds": 0, "axis": 0, "props": 0}, diagnosed=0,
    )

    asyncio.run(engine.step_publish(_storyboard_task()))

    assert order == ["decompose", "guards:16:9", "diagnostics", "scenes"]
    assert calls == []
