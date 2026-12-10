"""QC 对 spatial_prompt 的规则校验（storyboard_spatial_prompt_plan.md P1）。

开关开：每镜必须非空 spatial_prompt（EMPTY_SPATIAL_PROMPT）；角色点名检查
以「首帧描述 + spatial_prompt」合并文本为准。开关关：两条规则全部退场
（旧链路逐字节不变）。
"""
import pytest

from config.constant import SpatialPromptConstants
from llm.script_split_qc_agent import run_rule_qc


def _parsed_with_shots(*shots, characters=None):
    return {
        "characters": characters or [],
        "locations": [],
        "props": [],
        "spatial_world": {"space_units": []},
        "shot_groups": [{
            "group_id": "grp_001",
            "shots": list(shots),
        }],
    }


def _shot(number, *, characters_present=None, opening="有效的首帧画面描述", spatial_prompt=""):
    shot = {
        "shot_number": number,
        "duration": 1,
        "characters_present": characters_present or [],
        "opening_frame_description": opening,
    }
    if spatial_prompt:
        shot["spatial_prompt"] = spatial_prompt
    return shot


def _error_codes(report):
    return {issue.code for issue in report.issues if issue.severity == "error"}


@pytest.fixture
def _spatial_on(monkeypatch):
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_PROMPT_ENABLED", True)


@pytest.fixture
def _spatial_off(monkeypatch):
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_PROMPT_ENABLED", False)


def test_empty_spatial_prompt_is_error_when_enabled(_spatial_on):
    report = run_rule_qc(_parsed_with_shots(_shot(1)))
    assert "EMPTY_SPATIAL_PROMPT" in _error_codes(report)
    assert report.passed is False


def test_present_spatial_prompt_passes(_spatial_on):
    report = run_rule_qc(_parsed_with_shots(
        _shot(1, spatial_prompt="机位在门口平视；李卫国背对机位站在桌旁"),
    ))
    assert "EMPTY_SPATIAL_PROMPT" not in _error_codes(report)


def test_blank_spatial_prompt_is_treated_as_empty(_spatial_on):
    report = run_rule_qc(_parsed_with_shots(_shot(1, spatial_prompt="   ")))
    assert "EMPTY_SPATIAL_PROMPT" in _error_codes(report)


def test_spatial_rules_absent_when_disabled(_spatial_off):
    report = run_rule_qc(_parsed_with_shots(_shot(1)))
    assert "EMPTY_SPATIAL_PROMPT" not in _error_codes(report)


def test_character_named_in_spatial_prompt_counts_as_present(_spatial_on):
    """点名检查合并 spatial_prompt：角色只在 spatial_prompt 被点名即放行。"""
    parsed = _parsed_with_shots(
        _shot(
            1,
            characters_present=["char_001"],
            opening="近景：办公桌一角，桌面摊开一份文件。",
            spatial_prompt="【【林诚】】站在桌旁，背对机位",
        ),
        characters=[{"id": "char_001", "name": "林诚"}],
    )
    report = run_rule_qc(parsed)
    assert "CHAR_NOT_IN_FRAME" not in _error_codes(report)


def test_character_absent_from_both_texts_is_flagged(_spatial_on):
    parsed = _parsed_with_shots(
        _shot(
            1,
            characters_present=["char_001"],
            opening="近景：办公桌一角，桌面摊开一份文件。",
            spatial_prompt="机位在门口平视，画面无人物",
        ),
        characters=[{"id": "char_001", "name": "林诚"}],
    )
    report = run_rule_qc(parsed)
    assert "CHAR_NOT_IN_FRAME" in _error_codes(report)
