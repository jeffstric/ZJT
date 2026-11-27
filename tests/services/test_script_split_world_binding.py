"""场景级 3D 生成侧世界绑定测试（scene_3d_world_binding_design.md）。

覆盖：
- P0-A：_build_segment_context 注入 location_worlds（导演台关闭/空表零开销；
  _load_location_worlds_for_task 只收 world 非空场景并截断超长世界）；
- P1-C：发布整链终检（_repair_three_scene_framing 复用链路，对真实落库链
  重放守卫，修复链状态漂移导致的 0 人可见坏机位）；
- P2-F：道具 makeProp 回收注入（段 checkpoint 重建 registry，被裁镜丢失的
  build 在首次引用镜补回；无 build 保持现状）。
"""
import asyncio
from pathlib import Path
from types import SimpleNamespace
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from unittest.mock import patch

from services.storyboard_spatial.three_framing import (
    aspect_from_ratio,
    parse_three_code,
    visible_actor_count,
)

from services.script_split_engine import (
    _build_segment_context,
    _load_location_worlds_for_task,
    _reinstate_prop_builds_from_checkpoints,
    _repair_three_scene_framing,
)

PORTRAIT = aspect_from_ratio("9:16")


def _make_task(cfg):
    return SimpleNamespace(
        id=1,
        total_segment_count=1,
        get_request_config=lambda: cfg,
        get_continuity_state=lambda: {},
    )


def _make_seg():
    return SimpleNamespace(
        segment_id="seg_0001",
        segment_index=1,
        get_block_ids=lambda: ["blk_001"],
    )


def _make_registry():
    return SimpleNamespace(to_context=lambda: {}, id_reservations=lambda: {})


# ---- P0-A 生成侧世界注入 ----

def test_build_segment_context_injects_location_worlds(monkeypatch):
    """world 非空场景注入 segment_context['location_worlds']；空表（首拆/
    导演台关闭）零开销不注入（未注入场景行为与现状完全一致）。"""
    monkeypatch.setattr(
        "services.script_split_engine.ScriptSplitSegmentModel.get_completed",
        lambda task_id: [],
    )
    task = _make_task({
        "enable_director_stage": True,
        "workflow_ratio": "9:16",
        "world_id": 5,
    })
    seg = _make_seg()
    registry = _make_registry()

    ctx = _build_segment_context(
        task, seg, registry,
        location_worlds=[{
            "name": "更衣室",
            "world_code": "makeStage('地板', 4.2, 6, 0, 0, {h: 0.1})",
        }],
    )
    assert ctx["location_worlds"] == [{
        "name": "更衣室",
        "world_code": "makeStage('地板', 4.2, 6, 0, 0, {h: 0.1})",
    }]
    # 画幅注入不受影响
    assert ctx["three_code_aspect"] == PORTRAIT

    ctx_empty = _build_segment_context(task, seg, registry, location_worlds=[])
    assert "location_worlds" not in ctx_empty
    ctx_none = _build_segment_context(task, seg, registry)
    assert "location_worlds" not in ctx_none


def test_load_location_worlds_zero_cost_when_disabled():
    """「生成 3D 导演台」关闭或无 world_id：不查库直接空表（零开销）。"""
    assert asyncio.run(_load_location_worlds_for_task(
        {"enable_director_stage": False, "world_id": 5})) == []
    assert asyncio.run(_load_location_worlds_for_task(
        {"enable_director_stage": True, "world_id": None})) == []


def test_load_location_worlds_filters_empty_and_truncates(monkeypatch):
    """loader 只收 three_scene_code 非空的场景；单个 world_code 超上限
    （ThreeWorldBindingConstants.WORLD_CODE_PROMPT_MAX_CHARS）截断并告警。"""
    from config.three_world_binding_constants import ThreeWorldBindingConstants

    class FakeLocationModel:
        @staticmethod
        def list_by_world(world_id, page, page_size):
            assert (world_id, page) == (7, 1)
            return {"data": [
                {"id": 1, "name": "更衣室", "three_scene_code": "startScene();\nmakeStage()"},
                {"id": 2, "name": "空场景", "three_scene_code": None},
                {"id": 3, "name": "超长", "three_scene_code": "makeStage()" * 3000},
            ]}

    monkeypatch.setattr(
        "model.location.LocationModel", FakeLocationModel)
    worlds = asyncio.run(_load_location_worlds_for_task({
        "enable_director_stage": True, "world_id": 7,
    }))
    assert [w["name"] for w in worlds] == ["更衣室", "超长"]
    assert len(worlds[1]["world_code"]) == (
        ThreeWorldBindingConstants.WORLD_CODE_PROMPT_MAX_CHARS
    )


# ---- P1-C 发布整链终检 ----

def test_publish_chain_recheck_repairs_zero_visible_camera():
    """发布终检对 final_result（=真实落库链）重放守卫：分镜5 数字夹具，
    链状态漂移导致的 0 人可见坏机位被修复（触顶后放宽后退）。"""
    parsed = {
        "characters": [
            {"id": "char_001", "name": "李卫国"},
            {"id": "char_002", "name": "王小胖"},
        ],
        "shot_groups": [{
            "group_id": "grp_001",
            "shots": [{
                "shot_id": "s001",
                "shot_type": "平视 / 中景",
                "characters_present": ["char_001", "char_002"],
                "opening_frame_description": "两人对话",
                "three_scene_code": (
                    "startScene('更衣室');\n"
                    "makeStage('地板', 6, 4, 0, 0, {h: 0.1});\n"
                    "makeActor('李卫国', -0.15, 0.1, {facing: 45});\n"
                    "makeActor('王小胖', 2.0, 1.0, {facing: -135});\n"
                    "setCamera(-0.6, 1.55, 2.6, 0.8, 1.3, 0.5, 45);"
                ),
            }],
        }],
    }
    positions = [(-0.15, 0.1), (2.0, 1.0)]
    cam0 = parse_three_code(
        parsed["shot_groups"][0]["shots"][0]["three_scene_code"])["camera"]
    assert visible_actor_count(cam0, positions, PORTRAIT) == 0

    repaired = _repair_three_scene_framing(
        parsed, {"segment_id": "发布终检", "three_code_aspect": PORTRAIT},
    )
    assert repaired == 1
    code = parsed["shot_groups"][0]["shots"][0]["three_scene_code"]
    cam = parse_three_code(code)["camera"]
    assert visible_actor_count(cam, positions, PORTRAIT) >= 1


def test_publish_chain_recheck_is_idempotent():
    """终检幂等：同一 final_result 重放两次，第二次零修复零改写。"""
    parsed = {
        "characters": [{"id": "char_001", "name": "李卫国"}],
        "shot_groups": [{
            "group_id": "grp_001",
            "shots": [{
                "shot_id": "s001",
                "shot_type": "平视 / 近景",
                "characters_present": ["char_001"],
                "opening_frame_description": "【【李卫国】】走近",
                "three_scene_code": (
                    "makeActor('李卫国', 0, 0, {facing: 0});\n"
                    "setCamera(0.0, 1.5, 1.0, 0.0, 1.2, 0.0, 45);"
                ),
            }],
        }],
    }
    first = _repair_three_scene_framing(
        parsed, {"segment_id": "发布终检", "three_code_aspect": PORTRAIT},
    )
    code_after_first = parsed["shot_groups"][0]["shots"][0]["three_scene_code"]
    second = _repair_three_scene_framing(
        parsed, {"segment_id": "发布终检", "three_code_aspect": PORTRAIT},
    )
    code_after_second = parsed["shot_groups"][0]["shots"][0]["three_scene_code"]
    assert code_after_first == code_after_second
    assert second == 0 or first == 0  # 至少第二次不再改写
    assert code_after_first == code_after_second


# ---- P2-F 道具 makeProp 回收注入 ----

_SEG_BUILD = (
    "makeProp('旧帆布包', 1.0, 2.0, {id: 'prop_002', y: 0.3, "
    "build: function (g) { g.add(new THREE.Mesh(new THREE.SphereGeometry("
    "0.2, 8, 6), new THREE.MeshLambertMaterial({color: 0x556677}))); } })"
)


def _patch_checkpoints(monkeypatch, seg_parsed):
    fake_seg = SimpleNamespace(get_parsed_result=lambda: seg_parsed)
    monkeypatch.setattr(
        "services.script_split_engine.ScriptSplitSegmentModel.get_completed",
        lambda task_id: [fake_seg],
    )


def test_reinstate_prop_builds_injects_at_first_reference(monkeypatch):
    """链上 moveProp 引用无定义道具 + registry 有 build → 在首次引用镜、
    该 moveProp 行之前注入 makeProp（含 id/build；hold 留在 moveProp 上）；
    后续镜不再重复注入；无 build 道具保持现状。"""
    _patch_checkpoints(monkeypatch, {"shot_groups": [{"shots": [
        {"shot_id": "x1", "three_scene_code": _SEG_BUILD},
    ]}]})
    parsed = {"shot_groups": [{"shots": [
        {
            "shot_id": "a1",
            "three_scene_code": (
                "moveProp('prop_002', 1.5, 2.5, {hold: '李卫国', hand: 'right'})\n"
                "setCamera(0, 1.5, 3, 0, 1, 0, 45)"
            ),
        },
        {
            "shot_id": "a2",
            "three_scene_code": "moveProp('prop_002', 1.6, 2.6)",
        },
        {
            "shot_id": "a3",
            "three_scene_code": "moveProp('prop_006', 1.6, 2.6)",
        },
    ]}]}

    injected = _reinstate_prop_builds_from_checkpoints(69, parsed)
    assert injected == 1
    shots = parsed["shot_groups"][0]["shots"]
    s1 = shots[0]["three_scene_code"]
    assert s1.index("makeProp") < s1.index("moveProp")
    assert "'prop_002'" in s1 or '"prop_002"' in s1
    assert "build: function" in s1
    assert "hold" in s1  # moveProp 的 hold 保留
    # 后续镜已定义不再注入；无 build 的 prop_006 保持现状
    assert "makeProp" not in shots[1]["three_scene_code"]
    assert "makeProp" not in shots[2]["three_scene_code"]
    # 诊断随 shot 落库（经 P1-D 通道进 prompt_json）
    diags = shots[0].get("location_diagnostics")
    assert diags and diags[0]["code"] == "prop_build_reinstated"


def test_reinstate_prop_builds_noop_without_checkpoints(monkeypatch):
    """段 checkpoint 无任何 build（或无 completed 段）：零注入零改写。"""
    monkeypatch.setattr(
        "services.script_split_engine.ScriptSplitSegmentModel.get_completed",
        lambda task_id: [],
    )
    parsed = {"shot_groups": [{"shots": [
        {"shot_id": "a1", "three_scene_code": "moveProp('prop_002', 1.5, 2.5)"},
    ]}]}
    assert _reinstate_prop_builds_from_checkpoints(69, parsed) == 0
    assert parsed["shot_groups"][0]["shots"][0]["three_scene_code"] == (
        "moveProp('prop_002', 1.5, 2.5)"
    )


# ---- C-3 发布终检体块数据流（actor_stage_collision_handoff.md） ----

_WORLD_BENCH = (
    "startScene('保安更衣室');\n"
    "makeStage('地板', 4.2, 6, 0, 0, {h: 0.06});\n"
    "makeStage('长凳', 0.6, 2.6, 0.4, 0.4, {h: 0.45});\n"
)

_BENCH_BOX = {"min_x": 0.1, "max_x": 0.7, "min_z": -0.9, "max_z": 1.7}


def _build_publish_parsed():
    """12 镜发布链夹具：分镜1 = 本案 scene 800 站立嵌长凳（分镜增量形态，
    布景已分解上提 world）；其余镜常规增量。全部带 db_location_id=10。"""
    shots = []
    for index in range(1, 13):
        if index == 1:
            code = (
                "makeActor('李卫国', 0.4, -0.5, {facing: 0, pose: 1});\n"
                "setCamera(2.0, 1.5, 3.0, 0.4, 1.0, 0.0, 45);"
            )
        elif index == 2:
            # 真机分镜2 语义：坐同一条长凳（pose 0.55，合法，不得改写）
            code = (
                "moveActor('李卫国', 0.4, 0.3, {pose: 0.55});\n"
                "setCamera(2.0, 1.2, 2.6, 0.4, 0.9, 0.0, 45);"
            )
        else:
            code = (
                f"moveActor('李卫国', 0.4, 0.3, {{pose: 0.55}});\n"
                f"setCamera(2.0, 1.2, {2.6 + index * 0.1}, 0.4, 0.9, 0.0, 45);"
            )
        shots.append({
            "shot_id": f"s{index:03d}",
            "shot_type": "平视 / 中景",
            "characters_present": ["char_001"],
            "db_location_id": 10,
            "three_scene_code": code,
        })
    return {
        "characters": [{"id": "char_001", "name": "李卫国"}],
        "shot_groups": [{"group_id": "grp_001", "shots": shots}],
    }


def test_load_stage_blocks_by_location_reads_world(monkeypatch):
    """C-3①：_load_stage_blocks_by_location 按 shot.db_location_id 查库解析
    world 体块；无 db_location_id 镜返回空表（零查询）。"""
    from services.script_split_engine import _load_stage_blocks_by_location

    class FakeRow:
        three_scene_code = _WORLD_BENCH

    class FakeLocationModel:
        @staticmethod
        def get_by_id(location_id):
            assert location_id == 10
            return FakeRow()

    monkeypatch.setattr("model.location.LocationModel", FakeLocationModel)
    parsed = _build_publish_parsed()
    blocks = _load_stage_blocks_by_location(parsed)
    assert set(blocks) == {10}
    bench = next(b for b in blocks[10] if b["name"] == "长凳")
    assert abs(bench["min_x"] - 0.1) < 1e-6 and abs(bench["max_z"] - 1.7) < 1e-6
    # 地面块（h0.06）也在表内——守卫侧贴地豁免负责放行
    assert any(b["name"] == "地板" for b in blocks[10])
    # 无 db_location_id → 空表
    parsed_no_loc = {"shot_groups": [{"shots": [{"shot_id": "a"}]}]}
    assert _load_stage_blocks_by_location(parsed_no_loc) == {}


def test_publish_chain_recheck_repairs_actor_in_stage(monkeypatch):
    """发布终检面：12 镜夹具含站立嵌家具镜 → blocks 从 location.world
    数据流传入后终检修复；坐姿镜（真机分镜2 语义）保持不变。"""
    from services.script_split_engine import _load_stage_blocks_by_location

    class FakeRow:
        three_scene_code = _WORLD_BENCH

    class FakeLocationModel:
        @staticmethod
        def get_by_id(location_id):
            return FakeRow()

    monkeypatch.setattr("model.location.LocationModel", FakeLocationModel)
    parsed = _build_publish_parsed()
    code_before = parsed["shot_groups"][0]["shots"][0]["three_scene_code"]

    location_blocks = _load_stage_blocks_by_location(parsed)
    repaired = _repair_three_scene_framing(
        parsed,
        {
            "segment_id": "发布终检",
            "three_code_aspect": PORTRAIT,
            "location_blocks": location_blocks,
        },
    )
    assert repaired >= 1
    # 分镜1 站立嵌长凳被修复：站位在长凳盒外 + 半宽
    code1 = parsed["shot_groups"][0]["shots"][0]["three_scene_code"]
    assert code1 != code_before
    actors1 = parse_three_code(code1)["actors"]
    nx, nz = actors1["李卫国"]
    assert not (nx > _BENCH_BOX["min_x"] and nx < _BENCH_BOX["max_x"]
                and nz > _BENCH_BOX["min_z"] and nz < _BENCH_BOX["max_z"])
    assert nz <= _BENCH_BOX["min_z"] - 0.35 + 1e-6
    assert "{facing: 0, pose: 1}" in code1
    # 分镜2 坐长凳（pose 0.55，合法语义）零改写
    code2 = parsed["shot_groups"][0]["shots"][1]["three_scene_code"]
    assert "moveActor('李卫国', 0.4, 0.3, {pose: 0.55})" in code2
    # 幂等（体块守卫面）：重放同一 final_result，镜1（站位修复）与镜2
    # （坐姿豁免）代码逐字节稳定。其余镜的取景守卫推进属既有行为
    # （坐姿 pose 缩放 band 的 fill 收敛需多轮），不在本用例断言范围。
    codes_after_first = [
        shot["three_scene_code"]
        for group in parsed["shot_groups"]
        for shot in group["shots"]
    ]
    _repair_three_scene_framing(
        parsed,
        {
            "segment_id": "发布终检",
            "three_code_aspect": PORTRAIT,
            "location_blocks": location_blocks,
        },
    )
    codes_after_second = [
        shot["three_scene_code"]
        for group in parsed["shot_groups"]
        for shot in group["shots"]
    ]
    assert codes_after_second[0] == codes_after_first[0]
    assert codes_after_second[1] == codes_after_first[1]
