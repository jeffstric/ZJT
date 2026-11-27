"""对面图机位隔离 VL 自检（plate_isolation_check）纯函数与守卫路径测试。

同步检查链（run_plate_isolation_check_sync）依赖 DB/模型行；这里覆盖：
- parse_visible_entities：VL 回复容错解析 + 点名清单归一（pytest 覆盖）；
- 幂等/守卫短路：非隔离镜、已有 verdict、attempt 超限、非 first_frame 资产
  不触发判定与重试；
- FAIL → 带图重试 attempt=2；二次 FAIL → 降级 attempt=3（monkeypatch 模型行，
  不触真库、不调真 VL；自动重提开关默认关闭，链路用例显式打开）；
- 默认开关关闭：FAIL 只回写 verdict、不重提（2026-11-24 用户要求）。
"""
import json
from types import SimpleNamespace

from config.scene_plate_isolation_constants import ScenePlateIsolationConstants
from services.storyboard_spatial.plate_isolation_check import (
    PLATE_ISOLATION_EXTRA_KEY,
    parse_visible_entities,
    run_plate_isolation_check_sync,
)

ENTITIES = ["洗手台", "方镜", "挂衣钩"]


def _iso_extra(**overrides):
    iso = {"entities": list(ENTITIES), "attempt": 1, "plate_suppressed": False}
    iso.update(overrides)
    return iso


def _tool(extra_iso=None, status=2, result_url="http://x/shot.png", tool_id=900, tool_type=26):
    extra_config = (
        json.dumps({PLATE_ISOLATION_EXTRA_KEY: extra_iso}, ensure_ascii=False)
        if extra_iso is not None else None
    )
    return SimpleNamespace(
        id=tool_id, status=status, result_url=result_url,
        extra_config=extra_config, type=tool_type, message="",
    )


def _patch_models(monkeypatch, *, scene=None, asset=None, tool=None, resubmit_called=None):
    import services.storyboard_spatial.plate_isolation_check as mod

    monkeypatch.setattr(mod.StoryboardSceneModel, "get_by_id", staticmethod(lambda _id: scene))
    monkeypatch.setattr(mod.StoryboardSceneAssetModel, "get_by_id", staticmethod(lambda _id: asset))
    monkeypatch.setattr(mod.AIToolsModel, "get_by_id", staticmethod(lambda _id: tool))

    def _fake_resubmit(scene_arg, entities, *, attempt, suppress, task_type=None):
        resubmit_called.append((attempt, suppress, task_type))

    monkeypatch.setattr(mod, "_resubmit_for_retry", _fake_resubmit)


def _enable_auto_resubmit(monkeypatch):
    # 自动重提默认关闭（AUTO_RESUBMIT_ON_FAIL=False）：重试-降级链用例显式打开
    monkeypatch.setattr(ScenePlateIsolationConstants, "AUTO_RESUBMIT_ON_FAIL", True)


# ==================== parse_visible_entities ====================

def test_parse_visible_entities_plain_json():
    assert parse_visible_entities('{"visible": ["洗手台"]}', ENTITIES) == ["洗手台"]
    assert parse_visible_entities('{"visible": []}', ENTITIES) == []


def test_parse_visible_entities_tolerates_fences_and_noise():
    text = '```json\n{"visible": ["方镜", "挂衣钩"]}\n```'
    assert parse_visible_entities(text, ENTITIES) == ["方镜", "挂衣钩"]
    noisy = '判定如下：{"visible": ["洗手台"]} 以上。'
    assert parse_visible_entities(noisy, ENTITIES) == ["洗手台"]


def test_parse_visible_entities_normalizes_partial_mentions():
    # VL 复述部分词/组合词时归一回落到点名清单内
    assert parse_visible_entities('{"visible": ["画面里有洗手台与方镜"]}', ENTITIES) == ["洗手台", "方镜"]


def test_parse_visible_entities_unparsable_returns_none():
    # 无法解析（None）与"无入画"（[]）语义分开：前者记 error 不触发重试
    assert parse_visible_entities("", ENTITIES) is None
    assert parse_visible_entities("看不出什么", ENTITIES) is None
    assert parse_visible_entities('{"visible": "全部"}', ENTITIES) is None


def test_parse_visible_entities_keeps_known_names_only():
    # 名单外噪声（幻觉实体）不进判定结果
    assert parse_visible_entities('{"visible": ["马桶", "洗手台"]}', ENTITIES) == ["洗手台"]


# ==================== run_plate_isolation_check_sync 守卫短路 ====================

def test_check_skips_when_not_stamped(monkeypatch):
    # 非隔离镜（extra_config 无盖章）直接返回，不触发 VL
    _patch_models(
        monkeypatch,
        scene=SimpleNamespace(id=1, storyboard_id=1),
        asset=SimpleNamespace(id=2, asset_type="first_frame", ai_tool_id=900),
        tool=_tool(extra_iso=None),
    )
    assert run_plate_isolation_check_sync(1, 2) is None


def test_check_skips_when_verdict_exists(monkeypatch):
    # 幂等短路：已判定（轮询/批次双触发只跑一次）
    iso = _iso_extra(verdict="pass", visible=[], checked_at="2026-11-22")
    _patch_models(
        monkeypatch,
        scene=SimpleNamespace(id=1, storyboard_id=1),
        asset=SimpleNamespace(id=2, asset_type="first_frame", ai_tool_id=900),
        tool=_tool(extra_iso=iso),
    )
    assert run_plate_isolation_check_sync(1, 2) is None


def test_check_skips_downgraded_attempt(monkeypatch):
    # 降级镜（attempt=3 > MAX_ISOLATION_RETRY+1）不再自检：宁缺毋错接受
    iso = _iso_extra(attempt=3, plate_suppressed=True)
    _patch_models(
        monkeypatch,
        scene=SimpleNamespace(id=1, storyboard_id=1),
        asset=SimpleNamespace(id=2, asset_type="first_frame", ai_tool_id=900),
        tool=_tool(extra_iso=iso),
    )
    assert run_plate_isolation_check_sync(1, 2) is None


def test_check_skips_non_first_frame_asset(monkeypatch):
    _patch_models(
        monkeypatch,
        scene=SimpleNamespace(id=1, storyboard_id=1),
        asset=SimpleNamespace(id=2, asset_type="video", ai_tool_id=900),
        tool=_tool(extra_iso=_iso_extra()),
    )
    assert run_plate_isolation_check_sync(1, 2) is None


def test_check_skips_missing_result_url(monkeypatch):
    _patch_models(
        monkeypatch,
        scene=SimpleNamespace(id=1, storyboard_id=1),
        asset=SimpleNamespace(id=2, asset_type="first_frame", ai_tool_id=900),
        tool=_tool(extra_iso=_iso_extra(), result_url=""),
    )
    assert run_plate_isolation_check_sync(1, 2) is None


def _patch_judge(monkeypatch, visible):
    import services.storyboard_spatial.plate_isolation_check as mod

    async def _fake_judge(image_url, entities, **kwargs):
        return list(visible)

    monkeypatch.setattr(mod, "_judge_visible_entities", _fake_judge)


def test_check_fail_pass_retries_once(monkeypatch):
    # FAIL(attempt=1) → 带图重试 attempt=2（suppress=False，仍传写实图）
    import services.storyboard_spatial.plate_isolation_check as mod

    resubmit_called = []
    stamped = []
    scene = SimpleNamespace(id=1, storyboard_id=1)
    asset = SimpleNamespace(id=2, asset_type="first_frame", ai_tool_id=900)
    tool = _tool(extra_iso=_iso_extra(), tool_type=26)
    _enable_auto_resubmit(monkeypatch)
    _patch_models(monkeypatch, scene=scene, asset=asset, tool=tool, resubmit_called=resubmit_called)
    monkeypatch.setattr(
        mod, "_stamp_verdict",
        lambda tool_id, iso_arg, patch: stamped.append(dict(patch)),
    )
    _patch_judge(monkeypatch, visible=["洗手台"])

    summary = run_plate_isolation_check_sync(1, 2)
    assert summary == {"scene_id": 1, "asset_id": 2, "verdict": "fail", "visible": ["洗手台"]}
    assert resubmit_called == [(2, False, 26)]
    assert stamped and stamped[0]["verdict"] == "fail" and stamped[0]["visible"] == ["洗手台"]


def test_check_second_fail_downgrades_without_plate(monkeypatch):
    # FAIL(attempt=2) → 降级 attempt=3 suppress=True（不传写实场景图）
    import services.storyboard_spatial.plate_isolation_check as mod

    resubmit_called = []
    scene = SimpleNamespace(id=1, storyboard_id=1)
    asset = SimpleNamespace(id=2, asset_type="first_frame", ai_tool_id=900)
    tool = _tool(extra_iso=_iso_extra(attempt=2))
    _enable_auto_resubmit(monkeypatch)
    _patch_models(monkeypatch, scene=scene, asset=asset, tool=tool, resubmit_called=resubmit_called)
    monkeypatch.setattr(mod, "_stamp_verdict", lambda *a, **k: None)
    _patch_judge(monkeypatch, visible=["方镜"])

    summary = run_plate_isolation_check_sync(1, 2)
    assert summary["verdict"] == "fail"
    assert resubmit_called == [(3, True, 26)]


def test_check_fail_keeps_image_when_auto_resubmit_off(monkeypatch):
    # 默认开关关闭：FAIL 只回写 verdict、绝不替用户重新生成（2026-11-24 用户要求）
    import services.storyboard_spatial.plate_isolation_check as mod

    assert ScenePlateIsolationConstants.AUTO_RESUBMIT_ON_FAIL is False
    resubmit_called = []
    stamped = []
    _patch_models(
        monkeypatch,
        scene=SimpleNamespace(id=1, storyboard_id=1),
        asset=SimpleNamespace(id=2, asset_type="first_frame", ai_tool_id=900),
        tool=_tool(extra_iso=_iso_extra()),
        resubmit_called=resubmit_called,
    )
    monkeypatch.setattr(
        mod, "_stamp_verdict",
        lambda tool_id, iso_arg, patch: stamped.append(dict(patch)),
    )
    _patch_judge(monkeypatch, visible=["洗手台"])

    summary = run_plate_isolation_check_sync(1, 2)
    assert summary == {"scene_id": 1, "asset_id": 2, "verdict": "fail", "visible": ["洗手台"]}
    assert resubmit_called == []
    assert stamped and stamped[0]["verdict"] == "fail" and stamped[0]["visible"] == ["洗手台"]


def test_check_pass_verdict_no_retry(monkeypatch):
    import services.storyboard_spatial.plate_isolation_check as mod

    resubmit_called = []
    scene = SimpleNamespace(id=1, storyboard_id=1)
    asset = SimpleNamespace(id=2, asset_type="first_frame", ai_tool_id=900)
    tool = _tool(extra_iso=_iso_extra())
    _patch_models(monkeypatch, scene=scene, asset=asset, tool=tool, resubmit_called=resubmit_called)
    monkeypatch.setattr(mod, "_stamp_verdict", lambda *a, **k: None)
    _patch_judge(monkeypatch, visible=[])

    summary = run_plate_isolation_check_sync(1, 2)
    assert summary == {"scene_id": 1, "asset_id": 2, "verdict": "pass", "visible": []}
    assert resubmit_called == []


def test_check_vl_failure_records_error(monkeypatch):
    # VL 失败 fail-open：记 verdict=error，不触发重试（坏图保留不烧算力）
    import services.storyboard_spatial.plate_isolation_check as mod

    resubmit_called = []
    stamped = []
    scene = SimpleNamespace(id=1, storyboard_id=1)
    asset = SimpleNamespace(id=2, asset_type="first_frame", ai_tool_id=900)
    tool = _tool(extra_iso=_iso_extra())
    _patch_models(monkeypatch, scene=scene, asset=asset, tool=tool, resubmit_called=resubmit_called)
    monkeypatch.setattr(
        mod, "_stamp_verdict",
        lambda tool_id, iso_arg, patch: stamped.append(dict(patch)),
    )

    async def _boom(*_a, **_k):
        raise RuntimeError("vl down")

    monkeypatch.setattr(mod, "_judge_visible_entities", _boom)
    assert run_plate_isolation_check_sync(1, 2) is None
    assert resubmit_called == []
    assert stamped and stamped[0]["verdict"] == "error"


# ==================== _stamp_verdict 包裹键保全（2026-11-22 真机事故回归） ====================

def test_stamp_verdict_preserves_wrapper_and_siblings(monkeypatch):
    """真机事故：判定回写曾把 {**iso, **patch} 整体写进 extra_config，
    丢掉 plate_isolation 包裹键（下次检查读到 None 按非隔离镜跳过）且
    覆盖掉 generation_snapshot 等兄弟键。修复后必须读-改-写全量。"""
    import services.storyboard_spatial.plate_isolation_check as mod

    extra = {
        "generation_snapshot": {"surface": "storyboard_ui", "mode": "image_edit"},
        mod.PLATE_ISOLATION_EXTRA_KEY: {"entities": ["洗手台"], "attempt": 1},
    }
    captured = {}

    class _Tool:
        extra_config = json.dumps(extra, ensure_ascii=False)

    monkeypatch.setattr(mod.AIToolsModel, "get_by_id", staticmethod(lambda _id: _Tool()))

    def _fake_update(record_id, **fields):
        captured["extra"] = json.loads(fields["extra_config"])
        return 1

    monkeypatch.setattr(mod.AIToolsModel, "update_only_fields", staticmethod(_fake_update))
    mod._stamp_verdict(900, extra[mod.PLATE_ISOLATION_EXTRA_KEY], {"verdict": "pass", "visible": []})

    saved = captured["extra"]
    # 包裹键保留：下次检查仍能读到盖章
    assert mod.PLATE_ISOLATION_EXTRA_KEY in saved
    stamp = saved[mod.PLATE_ISOLATION_EXTRA_KEY]
    assert stamp["verdict"] == "pass" and stamp["attempt"] == 1
    # 兄弟键不被覆盖
    assert saved["generation_snapshot"]["surface"] == "storyboard_ui"
