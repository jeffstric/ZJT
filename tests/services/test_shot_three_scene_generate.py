"""既有分镜 three_scene_code 补建（shot_three_scene_generate）单测。

守护点：
- 3D 故事板判定（任一分镜带代码才补建；全板无代码不补建）；
- 段内链式上下文（同 location 段收集、跨 location 截断、startScene 段首停止）；
- 幂等（已有代码 reused=True，不调 LLM）；
- 生成-校验-守卫-落库主链路（prompt_json 写 three_scene_code + initial）；
- 无效输出带原因重试，达上限抛 ShotThreeSceneGenerateError；
- 模型解析优先级（显式入参 > config_json.selectedScriptSplitLlmModel > 默认）。
"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from services.storyboard_spatial import shot_three_scene_generate as stg


WORLD = "startScene('房间');\nmakeStage('地面', 4, 6, 0, 0, {h: 0.06});\nsetAnchor('default', 0, 1.6, -2.6, 0, 1.3, 2.5, 45);"
INC_CODE = "makeActor('甲', 0, 0, {facing: 180});\nsetCamera(0, 1.6, 3, 0, 1.4, 0, 50);"
FULL_CODE = "startScene('房间');\nmakeStage('地面', 4, 6, 0, 0, {h: 0.06});\nmakeActor('甲', 0, 0, {facing: 180});\nsetCamera(0, 1.6, 3, 0, 1.4, 0, 50);"


def _scene_dict(scene_id, sort_order, *, code="", location_id=5, location_name="房间"):
    prompt = {"location": {"id": location_id, "name": location_name}}
    if code:
        prompt["three_scene_code"] = code
    return {"id": scene_id, "sort_order": sort_order, "prompt_json": prompt}


def _scene_obj(scene_id, storyboard_id=10, *, code="", location_id=5):
    prompt = {"location": {"id": location_id, "name": "房间"}}
    if code:
        prompt["three_scene_code"] = code
    return SimpleNamespace(
        id=scene_id, storyboard_id=storyboard_id, sort_order=1,
        prompt_json=prompt,
    )


def _storyboard(config=None, ratio="16:9"):
    return SimpleNamespace(
        id=10, user_id=1, world_id=3,
        workflow_ratio=ratio,
        config_json=config or {},
    )


def _install_fakes(monkeypatch, *, scene_obj, ordered, storyboard=None, world=WORLD,
                   llm_replies=None, dialogues=None):
    """安装假 DB / LLM；llm_replies 为 _call_llm 依次返回的回复（list 消费）。"""
    updates, llm_calls = [], []
    state = {"replies": list(llm_replies or [])}

    monkeypatch.setattr(stg.StoryboardSceneModel, "get_by_id", lambda _id: scene_obj)
    monkeypatch.setattr(stg.StoryboardSceneModel, "list_by_storyboard", lambda _id: ordered)
    monkeypatch.setattr(
        stg.StoryboardSceneModel, "update",
        lambda record_id, **kwargs: updates.append({"id": record_id, **kwargs}) or 1,
    )
    monkeypatch.setattr(stg.StoryboardModel, "get_by_id", lambda _id: storyboard or _storyboard())
    monkeypatch.setattr(
        stg.LocationModel, "get_by_id",
        lambda _id: SimpleNamespace(id=_id, three_scene_code=world),
    )
    monkeypatch.setattr(stg.StoryboardDialogueModel, "list_by_scene", lambda _id: dialogues or [])
    monkeypatch.setattr(stg.CharacterModel, "get_by_id", lambda _id: SimpleNamespace(id=_id, name="甲"))

    def fake_call_llm(model_ctx, system_prompt, user_prompt, auth_token):
        llm_calls.append({
            "model_ctx": model_ctx,
            "system_prompt": system_prompt,
            "user_prompt": user_prompt,
            "auth_token": auth_token,
        })
        if state["replies"]:
            return state["replies"].pop(0)
        return json.dumps({"three_scene_code": INC_CODE})

    monkeypatch.setattr(stg, "_call_llm", fake_call_llm)
    return updates, llm_calls


# ----------------------------- 纯函数 -----------------------------

def test_storyboard_three_enabled():
    assert stg.storyboard_three_enabled([_scene_dict(1, 1, code=INC_CODE), _scene_dict(2, 2)]) is True
    assert stg.storyboard_three_enabled([_scene_dict(1, 1), _scene_dict(2, 2)]) is False
    assert stg.storyboard_three_enabled([]) is False


def test_scene_missing_three_code():
    assert stg.scene_missing_three_code(_scene_dict(1, 1)) is True
    assert stg.scene_missing_three_code(_scene_dict(1, 1, code=INC_CODE)) is False


def test_segment_chain_codes_same_location():
    ordered = [
        _scene_dict(1, 1, code="makeActor('甲', 0, 0, {});\nsetCamera(0, 1.6, 3, 0, 1.4, 0, 50);"),
        _scene_dict(2, 2, code=INC_CODE),
        _scene_dict(3, 3),
    ]
    seeds, previous = stg._segment_chain_codes(ordered, 2, WORLD)
    assert seeds[0] == WORLD
    assert len(seeds) == 3  # world + 两条段内链
    assert previous == INC_CODE


def test_segment_chain_codes_cross_location_breaks():
    ordered = [
        _scene_dict(1, 1, code=INC_CODE, location_id=5),
        _scene_dict(2, 2, code="makeActor('乙', 1, 1, {});\nsetCamera(0, 1.6, 3, 0, 1.4, 0, 50);", location_id=9),
        _scene_dict(3, 3, location_id=9),
    ]
    seeds, previous = stg._segment_chain_codes(ordered, 2, WORLD)
    # 跨 location（5 ≠ 9）截断：只带 location 9 的一段链
    assert len(seeds) == 2  # world + 一条
    assert "乙" in previous


def test_segment_chain_codes_start_scene_stops():
    ordered = [
        _scene_dict(1, 1, code=FULL_CODE),
        _scene_dict(2, 2),
    ]
    seeds, previous = stg._segment_chain_codes(ordered, 1, "")
    assert seeds == [FULL_CODE]
    assert previous == FULL_CODE


def test_resolve_model_context_priority():
    sb = _storyboard(config={"selectedScriptSplitLlmModel": {"model": "cfg-model", "model_id": 7, "vendor_id": 3}})
    # 显式入参优先
    assert stg._resolve_model_context(sb, model="explicit", model_id=1, vendor_id=2) == ("explicit", 1, 2)
    # config_json 次之
    assert stg._resolve_model_context(sb) == ("cfg-model", 7, 3)
    # 字符串形式 config
    sb_str = _storyboard(config={"selectedScriptSplitLlmModel": "str-model"})
    assert stg._resolve_model_context(sb_str)[0] == "str-model"
    # 默认兜底
    assert stg._resolve_model_context(_storyboard())[0] == stg.StoryboardAgentCommandConstants.DEFAULT_SCRIPT_SPLIT_MODEL


# ----------------------------- 主链路 -----------------------------

def test_reused_when_code_exists(monkeypatch):
    scene = _scene_obj(2, code=INC_CODE)
    updates, llm_calls = _install_fakes(monkeypatch, scene_obj=scene, ordered=[_scene_dict(2, 1, code=INC_CODE)])

    result = asyncio.run(stg.supplement_scene_three_scene(2, auth_token="t", user_id=1))

    assert result["reused"] is True
    assert result["three_scene_code"] == INC_CODE
    assert llm_calls == []
    assert updates == []


def test_force_regenerates_existing_code(monkeypatch):
    """force=True（「重新生成 3D 场景」按钮）跳过幂等短路，覆盖既有代码并
    同步刷新 three_scene_code_initial 基准。"""
    old_code = "moveActor('甲', 1, 1);\nsetCamera(1, 1.5, 1, 0, 1.4, 0, 45);"
    scene = _scene_obj(2, code=old_code)
    ordered = [
        _scene_dict(1, 1, code=INC_CODE),
        _scene_dict(2, 2, code=old_code),
    ]
    updates, llm_calls = _install_fakes(monkeypatch, scene_obj=scene, ordered=ordered)

    result = asyncio.run(stg.supplement_scene_three_scene(2, auth_token="t", user_id=1, force=True))

    assert result["reused"] is False
    assert result.get("regenerated") is True
    assert result["three_scene_code"] == INC_CODE  # 假 LLM 回复覆盖旧代码
    assert len(llm_calls) == 1
    assert len(updates) == 1
    written = updates[0]["prompt_json"]
    assert written["three_scene_code"] == INC_CODE
    assert written["three_scene_code_initial"] == INC_CODE


def test_force_false_keeps_idempotent(monkeypatch):
    """显式 force=False 与缺省一致：已有代码仍幂等返回，不调 LLM。"""
    scene = _scene_obj(2, code=INC_CODE)
    updates, llm_calls = _install_fakes(monkeypatch, scene_obj=scene, ordered=[_scene_dict(2, 1, code=INC_CODE)])

    result = asyncio.run(stg.supplement_scene_three_scene(2, auth_token="t", user_id=1, force=False))

    assert result["reused"] is True
    assert llm_calls == []
    assert updates == []


def test_not_enabled_storyboard_rejected(monkeypatch):
    scene = _scene_obj(2)
    _install_fakes(
        monkeypatch, scene_obj=scene,
        ordered=[_scene_dict(1, 1), _scene_dict(2, 2)],  # 全板无代码
    )

    with pytest.raises(stg.ShotThreeSceneGenerateError) as exc:
        asyncio.run(stg.supplement_scene_three_scene(2, auth_token="t", user_id=1))
    assert exc.value.code == "three_not_enabled"


def test_generates_guards_and_persists(monkeypatch):
    scene = _scene_obj(3)
    ordered = [
        _scene_dict(1, 1, code=INC_CODE),
        _scene_dict(2, 2, code=INC_CODE),
        _scene_dict(3, 3),
    ]
    updates, llm_calls = _install_fakes(monkeypatch, scene_obj=scene, ordered=ordered)

    result = asyncio.run(stg.supplement_scene_three_scene(3, auth_token="tok", user_id=1))

    assert result["reused"] is False
    assert result["three_scene_code"]
    assert len(llm_calls) == 1
    # 落库写 three_scene_code + three_scene_code_initial
    assert len(updates) == 1
    written = updates[0]["prompt_json"]
    assert written["three_scene_code"] == result["three_scene_code"]
    assert written["three_scene_code_initial"] == result["three_scene_code"]
    # 提示词带世界与上一镜代码上下文
    prompt = llm_calls[0]["user_prompt"]
    assert "布景世界" in prompt
    assert "上一镜" in prompt
    # 有世界时按增量形态校验（is_first_shot=False），不要求 startScene
    assert "setCamera" in result["three_scene_code"]


def test_retry_on_invalid_output(monkeypatch):
    scene = _scene_obj(2)
    ordered = [_scene_dict(1, 1, code=INC_CODE), _scene_dict(2, 2)]
    bad = json.dumps({"three_scene_code": "makeActor('甲', 0, 0, {});"})  # 缺 setCamera
    good = json.dumps({"three_scene_code": INC_CODE})
    updates, llm_calls = _install_fakes(
        monkeypatch, scene_obj=scene, ordered=ordered, llm_replies=[bad, good])

    result = asyncio.run(stg.supplement_scene_three_scene(2, auth_token="t", user_id=1))

    assert len(llm_calls) == 2  # 第一次无效重试
    assert "上一次" in llm_calls[1]["user_prompt"]  # 带错误原因反馈
    assert result["three_scene_code"] == INC_CODE


def test_raises_after_max_attempts(monkeypatch):
    scene = _scene_obj(2)
    ordered = [_scene_dict(1, 1, code=INC_CODE), _scene_dict(2, 2)]
    bad = json.dumps({"three_scene_code": "makeActor('甲', 0, 0, {});"})
    _install_fakes(monkeypatch, scene_obj=scene, ordered=ordered, llm_replies=[bad, bad, bad])

    with pytest.raises(stg.ShotThreeSceneGenerateError) as exc:
        asyncio.run(stg.supplement_scene_three_scene(2, auth_token="t", user_id=1))
    assert exc.value.code == "invalid_output"


def test_first_shot_requires_start_scene(monkeypatch):
    """无世界且无上一镜代码：按空间序列首镜校验（必须 startScene）。"""
    scene = _scene_obj(1, location_id=9)  # 目标镜属 location 9（无世界）
    ordered = [
        _scene_dict(1, 1, location_id=9),                    # 目标镜：无代码、无世界、无上一镜
        _scene_dict(2, 2, code=INC_CODE, location_id=5),     # 另一镜有代码 → 3D 故事板
    ]
    # 无世界无上一镜 → is_first_shot=True；缺 startScene 的回复应被重试
    no_start = json.dumps({"three_scene_code": INC_CODE})
    with_start = json.dumps({"three_scene_code": FULL_CODE})
    updates, llm_calls = _install_fakes(
        monkeypatch, scene_obj=scene, ordered=ordered,
        llm_replies=[no_start, with_start])
    # location 9 无世界，location 5 有世界
    monkeypatch.setattr(
        stg.LocationModel, "get_by_id",
        lambda _id: SimpleNamespace(id=_id, three_scene_code=WORLD if int(_id) == 5 else ""),
    )

    result = asyncio.run(stg.supplement_scene_three_scene(1, auth_token="t", user_id=1))

    assert len(llm_calls) == 2
    assert result["three_scene_code"] == FULL_CODE
    # 无世界无上一镜时提示词声明按首镜自建
    assert "空间序列首镜" in llm_calls[0]["user_prompt"]
