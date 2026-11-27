"""对面场景图手性 VL 自检（plate_chirality_check）纯函数与守卫路径测试。"""
import json
import threading
from types import SimpleNamespace

from config.constant import AI_TOOL_STATUS_COMPLETED
from services.storyboard_spatial.plate_chirality_check import (
    PLATE_CHIRALITY_EXTRA_KEY,
    extract_strong_side_entities,
    parse_side_judgement,
    run_plate_chirality_check_sync,
    stamp_plate_chirality_meta,
)


def test_extract_strong_side_entities_keeps_left_right_only():
    lines = [
        "更衣柜排（左侧）",
        "洗手台（右侧）",
        "白色门（正前方）",
        "机位背后柜子位于相机背后，一律不要出现在画面中",
        "长凳横在画面里，左右都占到",
        "门洞（左侧）：在「近墙左段」和「近墙右段」之间",
    ]
    entities = extract_strong_side_entities(lines)
    assert entities == [
        {"name": "更衣柜排", "expected_side": "left"},
        {"name": "洗手台", "expected_side": "right"},
    ]


def test_extract_merges_twins_and_skips_conflict_and_structure():
    lines = [
        "更衣柜二（左侧）",
        "更衣柜三～六（左侧）",
        "左侧墙（左侧）",
        "地面（右侧）",
        "prop_003（右侧）",
        "方镜（左侧）",
        "方镜二（右侧）",
    ]
    entities = extract_strong_side_entities(lines)
    names = {item["name"]: item["expected_side"] for item in entities}
    assert names["更衣柜"] == "left"
    assert "方镜" not in names
    assert "左侧墙" not in names
    assert "地面" not in names
    assert "prop_003" not in names


def test_parse_side_judgement_fenced_and_mismatch():
    entities = [
        {"name": "更衣柜", "expected_side": "left"},
        {"name": "洗手台", "expected_side": "right"},
    ]
    fenced = '```json\n{"entities": [{"name": "更衣柜", "side": "right"}, {"name": "洗手台", "side": "left"}]}\n```'
    judged = parse_side_judgement(fenced, entities)
    assert len(judged["mismatches"]) == 2
    noisy = '判定如下：{"entities": [{"name": "更衣柜", "side": "left"}]} 以上。'
    judged = parse_side_judgement(noisy, entities)
    assert judged["mismatches"] == []


def test_parse_side_judgement_center_absent_uncertain_fail_open():
    entities = [{"name": "更衣柜", "expected_side": "left"}]
    for side in ("center", "absent", "uncertain"):
        judged = parse_side_judgement(
            json.dumps({"entities": [{"name": "更衣柜", "side": side}]}),
            entities,
        )
        assert judged["mismatches"] == []
    assert parse_side_judgement("", entities) is None
    assert parse_side_judgement("看不出", entities) is None
    assert parse_side_judgement('{"entities": "坏"}', entities) is None


def _patch_chirality(monkeypatch, *, tool=None, judged=None, vl_error=None):
    import services.storyboard_spatial.plate_chirality_check as mod

    monkeypatch.setattr(mod.AIToolsModel, "get_by_id", staticmethod(lambda _id: tool))
    extras = {}

    def _update(record_id, **fields):
        extras[int(record_id)] = fields
        if tool is not None and "extra_config" in fields:
            tool.extra_config = fields["extra_config"]
        return 1

    monkeypatch.setattr(mod.AIToolsModel, "update_only_fields", staticmethod(_update))

    async def fake_judge(*args, **kwargs):
        if vl_error:
            raise RuntimeError(vl_error)
        return judged

    monkeypatch.setattr(mod, "_judge_side_entities", fake_judge)
    return extras


def _tool(extra=None, tool_id=9001):
    extra_config = json.dumps({PLATE_CHIRALITY_EXTRA_KEY: extra}, ensure_ascii=False) if extra is not None else None
    return SimpleNamespace(
        id=tool_id, status=AI_TOOL_STATUS_COMPLETED, result_url="/upload/x.png",
        extra_config=extra_config, message="",
    )


def test_run_pass_does_not_retry(monkeypatch):
    extra = {
        "side_entities": [{"name": "更衣柜", "expected_side": "left"}],
        "attempt": 1,
    }
    tool = _tool(extra)
    _patch_chirality(monkeypatch, tool=tool, judged={
        "entities": [{"name": "更衣柜", "expected_side": "left", "observed_side": "left"}],
        "mismatches": [],
    })
    result = run_plate_chirality_check_sync(9001, "/upload/x.png")
    assert result["verdict"] == "pass"
    assert result["mismatches"] == []
    stored = json.loads(tool.extra_config)
    assert stored[PLATE_CHIRALITY_EXTRA_KEY]["verdict"] == "pass"


def test_run_first_fail_and_second_fail(monkeypatch):
    extra = {
        "side_entities": [{"name": "更衣柜", "expected_side": "left"}],
        "attempt": 1,
        "generation_keep": True,
    }
    tool = _tool(extra)
    mismatch = {"name": "更衣柜", "expected_side": "left", "observed_side": "right"}
    _patch_chirality(monkeypatch, tool=tool, judged={"entities": [mismatch], "mismatches": [mismatch]})
    first = run_plate_chirality_check_sync(9001, "/upload/x.png")
    assert first["verdict"] == "fail"
    assert first["attempt"] == 1
    tool.extra_config = json.dumps({
        PLATE_CHIRALITY_EXTRA_KEY: {
            **extra,
            "attempt": 2,
            "verdict": None,
        },
        "generation_snapshot": {"keep": 1},
    }, ensure_ascii=False)
    second = run_plate_chirality_check_sync(9001, "/upload/x.png")
    assert second["verdict"] == "fail"
    assert second["attempt"] == 2
    stored = json.loads(tool.extra_config)
    assert stored["generation_snapshot"] == {"keep": 1}
    assert stored[PLATE_CHIRALITY_EXTRA_KEY]["verdict"] == "fail"


def test_run_existing_verdict_short_circuits(monkeypatch):
    extra = {
        "side_entities": [{"name": "更衣柜", "expected_side": "left"}],
        "attempt": 1,
        "verdict": "pass",
    }
    tool = _tool(extra)
    extras = _patch_chirality(monkeypatch, tool=tool, judged={"entities": [], "mismatches": []})
    result = run_plate_chirality_check_sync(9001, "/upload/x.png")
    assert result["already_checked"] is True
    assert result["verdict"] == "pass"
    assert extras == {}


def test_run_vl_error_fail_open(monkeypatch):
    extra = {
        "side_entities": [{"name": "更衣柜", "expected_side": "left"}],
        "attempt": 1,
    }
    tool = _tool(extra)
    _patch_chirality(monkeypatch, tool=tool, vl_error="timeout")
    result = run_plate_chirality_check_sync(9001, "/upload/x.png")
    assert result["verdict"] == "error"


def test_in_flight_lock_runs_once(monkeypatch):
    extra = {
        "side_entities": [{"name": "更衣柜", "expected_side": "left"}],
        "attempt": 1,
    }
    tool = _tool(extra)
    started = threading.Event()
    release = threading.Event()
    calls = []

    import services.storyboard_spatial.plate_chirality_check as mod
    monkeypatch.setattr(mod.AIToolsModel, "get_by_id", staticmethod(lambda _id: tool))
    monkeypatch.setattr(mod.AIToolsModel, "update_only_fields", staticmethod(lambda *a, **k: 1))

    async def slow_judge(*args, **kwargs):
        calls.append(1)
        started.set()
        release.wait(2)
        return {"entities": [], "mismatches": []}

    monkeypatch.setattr(mod, "_judge_side_entities", slow_judge)
    results = [None, None]

    def first():
        results[0] = run_plate_chirality_check_sync(9001, "/upload/x.png")

    def second():
        started.wait(2)
        results[1] = run_plate_chirality_check_sync(9001, "/upload/x.png")
        release.set()

    t1 = threading.Thread(target=first)
    t2 = threading.Thread(target=second)
    t1.start()
    t2.start()
    t1.join(3)
    t2.join(3)
    assert len(calls) == 1
    verdicts = {item["verdict"] for item in results if item}
    assert "pass" in verdicts
    assert "running" in verdicts


def test_stamp_preserves_sibling_keys(monkeypatch):
    tool = SimpleNamespace(
        id=7,
        extra_config=json.dumps({"generation_snapshot": {"a": 1}}, ensure_ascii=False),
    )
    import services.storyboard_spatial.plate_chirality_check as mod
    monkeypatch.setattr(mod.AIToolsModel, "get_by_id", staticmethod(lambda _id: tool))

    def _update(record_id, **fields):
        tool.extra_config = fields["extra_config"]
        return 1

    monkeypatch.setattr(mod.AIToolsModel, "update_only_fields", staticmethod(_update))
    stamp_plate_chirality_meta(7, {"attempt": 1, "side_entities": []})
    stored = json.loads(tool.extra_config)
    assert stored["generation_snapshot"] == {"a": 1}
    assert stored[PLATE_CHIRALITY_EXTRA_KEY]["attempt"] == 1
