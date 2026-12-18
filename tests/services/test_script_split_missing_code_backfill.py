"""① 发布后缺码兜底（双保险①）：拆分发布完成后轻量扫描全板，
对仍缺 three_scene_code 的分镜调 supplement_scene_three_scene 自动补建。

真机背景（2026-12-18 故事板11 分镜2）：段内 LLM 响应里该镜整个缺失
three_scene_code 键，链路只记诊断快照不补救 → 前端常驻缺码横幅、
3D 预览回退布局示意图。②（llm/script_parser.py _retry_missing_three_codes）
覆盖解析处最高频路径；本兜底覆盖发布后仍可能缺码的其余路径。

开关：SpatialPromptConstants.SPATIAL_MISSING_CODE_BACKFILL_ENABLED（默认开）。
"""
import asyncio
import logging

import pytest

from config.constant import ScriptSplitConstants, SpatialPromptConstants
from model.script_split_task import ScriptSplitTask
from services import script_split_engine


CODE = "makeActor('李卫国', 0, 0);\nsetCamera(0, 1.6, 3, 0, 1.2, 0, 45);"


def _scene(scene_id, sort_order, code=None):
    prompt_json = {}
    if code is not None:
        prompt_json["three_scene_code"] = code
    return {"id": scene_id, "sort_order": sort_order, "prompt_json": prompt_json}


def _task(**overrides):
    values = {
        "id": 91,
        "user_id": 7,
        "source_type": ScriptSplitConstants.SOURCE_TYPE_STORYBOARD,
        "source_id": 11,
        "auth_token": "secret-token",
    }
    values.update(overrides)
    return ScriptSplitTask(**values)


@pytest.fixture
def fake_board(monkeypatch):
    """假 list_by_storyboard + supplement（记录调用），返回控制字典。"""
    import model.storyboard_scene as scene_module
    import services.storyboard_spatial as spatial_pkg

    state = {"scenes": [], "supplemented": [], "fail_on": set()}

    monkeypatch.setattr(
        scene_module.StoryboardSceneModel,
        "list_by_storyboard",
        staticmethod(lambda storyboard_id: [dict(s) for s in state["scenes"]]),
    )

    async def _fake_supplement(scene_id, **kwargs):
        if int(scene_id) in state["fail_on"]:
            raise RuntimeError("boom")
        state["supplemented"].append(int(scene_id))
        return {"scene_id": int(scene_id), "reused": False}

    monkeypatch.setattr(spatial_pkg, "supplement_scene_three_scene", _fake_supplement)
    return state


def test_backfill_supplements_only_missing_shots(fake_board):
    fake_board["scenes"] = [
        _scene(160, 3),                   # 缺代码
        _scene(158, 1, code=CODE),        # 已有代码：不动
        _scene(159, 2),                   # 缺代码
    ]
    asyncio.run(script_split_engine._backfill_missing_three_codes(_task()))
    # 按 sort_order 顺序处理，只补缺代码镜
    assert fake_board["supplemented"] == [159, 160]


def test_backfill_skips_when_switch_off(monkeypatch, fake_board):
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_MISSING_CODE_BACKFILL_ENABLED", False)
    fake_board["scenes"] = [_scene(159, 1)]
    asyncio.run(script_split_engine._backfill_missing_three_codes(_task()))
    assert fake_board["supplemented"] == []


def test_backfill_skips_when_async_pipeline_enabled(monkeypatch, fake_board):
    """异步 3D 管线开启时 spatial_3d_task 全量负责，兜底不重复补建。"""
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_PROMPT_ENABLED", True)
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_3D_ASYNC_ENABLED", True)
    fake_board["scenes"] = [_scene(159, 1)]
    asyncio.run(script_split_engine._backfill_missing_three_codes(_task()))
    assert fake_board["supplemented"] == []


def test_backfill_skips_board_without_any_code(fake_board):
    """全板都无代码（旧 JSON 存量/关闭 3D 导演台拆分）不属于缺失，不补建。"""
    fake_board["scenes"] = [_scene(1, 1), _scene(2, 2)]
    asyncio.run(script_split_engine._backfill_missing_three_codes(_task()))
    assert fake_board["supplemented"] == []


def test_backfill_skips_non_storyboard_source(fake_board):
    fake_board["scenes"] = [_scene(159, 1)]
    asyncio.run(script_split_engine._backfill_missing_three_codes(
        _task(source_type=ScriptSplitConstants.SOURCE_TYPE_CLI, source_id=None),
    ))
    assert fake_board["supplemented"] == []


def test_backfill_single_failure_does_not_block_others(fake_board, caplog):
    fake_board["scenes"] = [_scene(158, 1, code=CODE), _scene(159, 2), _scene(160, 3)]
    fake_board["fail_on"] = {159}
    with caplog.at_level(logging.WARNING, logger="services.script_split_engine"):
        asyncio.run(script_split_engine._backfill_missing_three_codes(_task()))
    # 单镜失败只告警，其余分镜继续补
    assert fake_board["supplemented"] == [160]
    assert any("补建失败" in r.getMessage() for r in caplog.records)


def test_backfill_all_missing_still_completes(fake_board):
    """全板缺代码但属于 3D 故事板（至少一镜曾有代码被补上前的形态）照常逐镜补。"""
    fake_board["scenes"] = [_scene(1, 1, code=CODE), _scene(2, 2), _scene(3, 3)]
    asyncio.run(script_split_engine._backfill_missing_three_codes(_task()))
    assert fake_board["supplemented"] == [2, 3]


def test_spawn_backfill_is_fire_and_forget(fake_board):
    """发布完成路径只 spawn 不等待：任务后台跑完并自动从引用集合移除。"""
    fake_board["scenes"] = [_scene(158, 1, code=CODE), _scene(159, 2)]

    async def _main():
        script_split_engine._spawn_missing_three_code_backfill(_task())
        tasks = list(script_split_engine._BACKFILL_TASKS)
        assert len(tasks) == 1
        await asyncio.gather(*tasks)
        await asyncio.sleep(0)  # 让 done 回调执行
        assert not script_split_engine._BACKFILL_TASKS

    asyncio.run(_main())
    assert fake_board["supplemented"] == [159]