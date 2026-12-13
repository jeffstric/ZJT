"""3D-vs-意图审核（spatial_intent_audit）单测：派生事实行、反馈文案、fail-open。

审核本体是「材料组装（确定性）+ 一次 LLM 语义判断」：LLM 失败/输出不可解析
必须 fail-open 放行（代码有效性已由守卫链兜底），这里锁住该契约。
"""
import asyncio

import pytest

from services.storyboard_spatial import spatial_intent_audit as audit_module
from services.storyboard_spatial.spatial_intent_audit import (
    audit_spatial_intent,
    build_intent_fact_lines,
    unmet_claims_feedback,
)


ACTOR_FRONT_CODE = "makeActor('李卫国', 0, 0);\nsetCamera(0, 1.6, 3, 0, 1.2, 0, 45);"
WORLD_CODE = (
    "makeStage('地面', 12.0, 12.0, 0, 0, {h: 0.05});\n"
    "makeStage('后墙', 8.0, 0.2, 0, -3.0, {h: 3.0});\n"
    "makeStage('配电柜', 1.0, 1.0, 0, 5.5, {h: 2.0});\n"
)
ASPECT_WIDE = 16 / 9


# ----------------------------- 派生事实行 -----------------------------

def test_fact_lines_contain_facing_bucket():
    lines = build_intent_fact_lines(ACTOR_FRONT_CODE)
    assert any("李卫国" in line and "环位档位" in line and "正位" in line for line in lines)


def test_fact_lines_contain_block_lists_with_world_and_aspect():
    lines = build_intent_fact_lines(ACTOR_FRONT_CODE, world_code=WORLD_CODE, aspect=ASPECT_WIDE)
    joined = "\n".join(lines)
    assert "画面内可见布景大件" in joined and "后墙" in joined
    assert "位于机位身后" in joined and "配电柜" in joined


def test_fact_lines_without_camera_are_empty():
    assert build_intent_fact_lines("") == []
    assert build_intent_fact_lines("makeActor('李卫国', 0, 0);") == []


def test_fact_lines_fail_open_on_garbage_code():
    assert build_intent_fact_lines("totally not js {{{") == []


# ----------------------------- 反馈文案 -----------------------------

def test_unmet_claims_feedback_lists_only_failed_claims():
    feedback = unmet_claims_feedback({
        "claims": [
            {"claim": "机位在楼梯上", "ok": False, "reason": "机位在平地"},
            {"claim": "李卫国背对机位", "ok": True, "reason": "与代码一致"},
            {"claim": "大门在画面右侧", "ok": False, "reason": ""},
        ],
    })
    assert feedback == [
        "空间断言「机位在楼梯上」未实现：机位在平地",
        "空间断言「大门在画面右侧」未实现",
    ]


def test_unmet_claims_feedback_empty_result():
    assert unmet_claims_feedback({}) == []
    assert unmet_claims_feedback({"claims": [{"claim": "x", "ok": True}]}) == []


# ----------------------------- 审核 fail-open -----------------------------

def _run_audit(monkeypatch, content_or_exc):
    if isinstance(content_or_exc, Exception):
        def _fake(**kwargs):
            raise content_or_exc
    else:
        def _fake(**kwargs):
            return content_or_exc
    monkeypatch.setattr(audit_module, "_call_audit_llm", _fake)
    return asyncio.run(audit_spatial_intent(
        spatial_prompt="机位在门口；李卫国背对机位",
        code=ACTOR_FRONT_CODE,
        world_code=WORLD_CODE,
        aspect=ASPECT_WIDE,
        model="fake-model",
    ))


def test_audit_llm_failure_fails_open(monkeypatch):
    result = _run_audit(monkeypatch, RuntimeError("boom"))
    assert result["ok"] is True
    assert result["claims"] == []
    assert "boom" in str(result.get("error"))


def test_audit_unparsable_output_fails_open(monkeypatch):
    result = _run_audit(monkeypatch, "这不是 JSON")
    assert result["ok"] is True
    assert "error" in result


def test_audit_claims_not_a_list_fails_open(monkeypatch):
    result = _run_audit(monkeypatch, '{"claims": "oops"}')
    assert result["ok"] is True


def test_audit_all_claims_ok(monkeypatch):
    content = (
        "```json\n"
        '{"claims": [{"claim": "机位在门口", "ok": true, "reason": "一致"},'
        ' {"claim": "李卫国背对机位", "ok": true, "reason": "一致"}]}'
        "\n```"
    )
    result = _run_audit(monkeypatch, content)
    assert result["ok"] is True
    assert len(result["claims"]) == 2
    assert result["claims"][0]["claim"] == "机位在门口"


def test_audit_any_failed_claim_marks_not_ok(monkeypatch):
    content = (
        '{"claims": [{"claim": "a", "ok": true, "reason": ""},'
        ' {"claim": "b", "ok": false, "reason": "矛盾"}]}'
    )
    result = _run_audit(monkeypatch, content)
    assert result["ok"] is False
    assert result["claims"][1]["ok"] is False


def test_audit_skips_non_dict_claim_entries(monkeypatch):
    content = '{"claims": [null, {"claim": "a", "ok": true, "reason": ""}]}'
    result = _run_audit(monkeypatch, content)
    assert result["ok"] is True
    assert len(result["claims"]) == 1


def test_audit_user_prompt_carries_all_materials(monkeypatch):
    """材料三件套（意图声明/代码/世界代码+派生事实）都必须进 user prompt。"""
    captured = {}

    def _fake(**kwargs):
        captured.update(kwargs)
        return '{"claims": []}'

    monkeypatch.setattr(audit_module, "_call_audit_llm", _fake)
    asyncio.run(audit_spatial_intent(
        spatial_prompt="机位在门口",
        code=ACTOR_FRONT_CODE,
        world_code=WORLD_CODE,
        aspect=ASPECT_WIDE,
        model="fake-model",
    ))
    messages = captured["messages"]
    assert messages[0]["role"] == "system"
    user_text = messages[1]["content"]
    if isinstance(user_text, list):  # snapshot_image 分支才是多模态数组
        user_text = user_text[0]["text"]
    assert "【空间意图声明（spatial_prompt，审核基准）】" in user_text
    assert "机位在门口" in user_text
    assert "makeActor" in user_text
    assert "后墙" in user_text  # 世界代码与派生事实任一命中即算带入
