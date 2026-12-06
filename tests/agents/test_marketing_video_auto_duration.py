"""营销智能体视频时长 auto 语义（2026-12-04 变更，2026-12-06 补齐企业版解析器）契约测试。

背景：Agent 模式视频时长选「自动」时，旧实现有三处把 auto 推向「最长档」：
1. api/script_writer.py 注入 PM 上下文的 [用户视频偏好] 文案为
   「视频时长: auto（模型自动/优先最长）」；
2. generate_text_to_video / image_to_video 工具 schema 把 duration_seconds 标为
   「已由系统注入，无需传入」，LLM 无法表达按提示词选档的意图；
3. 企业版解析器（enterprise/tools/video_tools.py::_resolve_video_duration_seconds）
   在偏好为 auto 时直接 return max(supported)，把 LLM 传入的时长无条件丢弃——
   生成视频时间过长、不随提示词灵活调整；算力预估却按 LLM 传入值计算，预估偏低。

新契约：
- PM 注入文案：auto 时引导 LLM 按提示词内容与叙事需要灵活选档（简单画面短档、
  多镜头叙事才长档、不默认最长），并显式传 duration_seconds；不再出现「优先最长」；
- 工具 schema：duration_seconds 声明「固定时长=系统注入无需传入；
  auto=LLM 按提示词选定并显式传入」；
- 社区版占位 skill（agents/skills/marketing-video/SKILL.md）与企业版专家 skill
  （enterprise/skills/marketing-video/SKILL.md，运行期覆盖前者）同步该语义；
- 企业版解析器：时长来源优先级为「界面固定时长偏好 > 调用方传入 > 模型默认时长」，
  最后吸附到模型支持档位；两个工具函数的 duration_seconds 默认值为 None，
  以区分「LLM 显式传 5 秒」与「未传」。工具层透传见 test_video_tools_resolution.py。
"""
import inspect
import os

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

AUTO_PREFS = {"duration": "auto"}


def _read_source(relative_path: str) -> str:
    with open(os.path.join(PROJECT_ROOT, relative_path), encoding="utf-8") as f:
        return f.read()


class _Model:
    """模拟 UnifiedConfigRegistry.get_by_id 返回的 task 配置（只带本测试用到的属性）。"""

    name = "TestVideoModel"

    def __init__(self, supported_durations=None, default_duration=None):
        if supported_durations is not None:
            self.supported_durations = supported_durations
        if default_duration is not None:
            self.default_duration = default_duration


def _resolve(duration_seconds, user_prefs, config, force=False):
    from enterprise.tools.video_tools import _resolve_video_duration_seconds

    return _resolve_video_duration_seconds(duration_seconds, user_prefs, config, force=force)


def test_pm_auto_duration_injection_guides_flexible_selection():
    source = _read_source(os.path.join("api", "script_writer.py"))
    assert "优先最长" not in source, "auto 注入文案不应再引导「优先最长」"
    assert "根据提示词内容与叙事需要灵活选定时长" in source
    assert "显式传入 duration_seconds" in source


def test_video_tool_schema_duration_auto_contract():
    from script_writer_core.mcp_tool import MCP_TOOLS

    tools = {t["name"]: t for t in MCP_TOOLS}
    for name in ("generate_text_to_video", "image_to_video"):
        desc = tools[name]["inputSchema"]["properties"]["duration_seconds"]["description"]
        assert "【已由系统注入，无需传入】" not in desc, (
            f"{name}.duration_seconds 不应再无条件标为系统注入，auto 时需要 LLM 传值"
        )
        assert "auto" in desc
        assert "显式传入" in desc
        assert "不要默认最长" in desc


def test_marketing_video_skill_documents_auto_duration():
    skill = _read_source(os.path.join("agents", "skills", "marketing-video", "SKILL.md"))
    assert "auto（自动）" in skill
    assert "不要默认最长" in skill or "勿默认最长" in skill


def test_enterprise_marketing_video_skill_documents_flexible_auto_duration():
    """企业版专家 skill 运行期覆盖社区版占位，是实际生效的 system prompt。"""
    skill = _read_source(os.path.join("enterprise", "skills", "marketing-video", "SKILL.md"))

    assert "按模型支持的最长时长生成" not in skill, "auto 时不应再引导按最长时长生成"
    assert "必须由你根据提示词内容与叙事需要灵活选定并显式传入" in skill
    assert "不要默认最长" in skill


def test_enterprise_video_sop_no_longer_equates_auto_with_longest_duration():
    sop = _read_source(os.path.join("enterprise", "sops", "sop-video-generation.md"))

    assert "auto 或当前模型最长时长" not in sop
    assert "改为auto/最长时长" not in sop


def test_auto_pref_keeps_llm_chosen_duration():
    # 档位内原样采用：旧实现在偏好为 auto 时恒取最长档 15
    assert _resolve(5, AUTO_PREFS, _Model([5, 10, 15])) == 5
    assert _resolve(10, AUTO_PREFS, _Model([5, 10, 15])) == 10


@pytest.mark.parametrize(
    ("passed", "expected"),
    [
        (8, 10),  # 档位外：吸附到最近档位
        ("5", 5),  # LLM 传了字符串数字
        (5.0, 5),
    ],
)
def test_auto_pref_snaps_llm_chosen_duration_to_supported(passed, expected):
    assert _resolve(passed, AUTO_PREFS, _Model([5, 10, 15])) == expected


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        (_Model([6, 10, 15], default_duration=10), 10),  # 模型默认时长
        (_Model([5, 10, 15]), 5),  # 模型无默认时长：最小支持档
        (_Model(), 5),  # 两者皆无：兜底常量 VIDEO_FALLBACK_DURATION_SECONDS
        (_Model([5, 10, 15], default_duration=8), 10),  # 默认时长不在档位内：吸附
    ],
)
def test_auto_pref_falls_back_when_llm_omits_duration(model, expected):
    assert _resolve(None, AUTO_PREFS, model) == expected


@pytest.mark.parametrize(
    "passed", [None, "abc", 0, -3, True, [5], {"seconds": 5}, float("nan"), float("inf")]
)
def test_auto_pref_treats_invalid_duration_as_omitted(passed):
    assert _resolve(passed, AUTO_PREFS, _Model([5, 10, 15], default_duration=10)) == 10


def test_auto_pref_keeps_passed_duration_when_model_has_no_durations():
    assert _resolve(7, AUTO_PREFS, _Model()) == 7
    assert _resolve(None, AUTO_PREFS, _Model(default_duration=8)) == 8
    assert _resolve(None, AUTO_PREFS, None) == 5


def test_fixed_pref_still_overrides_llm_duration():
    assert _resolve(15, {"duration": "5"}, _Model([5, 10, 15])) == 5
    assert _resolve(15, {"duration": 10}, _Model([5, 10, 15])) == 10


def test_missing_pref_keeps_llm_duration():
    assert _resolve(12, {}, _Model(list(range(5, 16)))) == 12


def test_missing_pref_falls_back_when_llm_omits_duration():
    assert _resolve(None, {}, _Model([6, 10, 15], default_duration=10)) == 10


def test_force_duration_skips_pref_override():
    # 图文转视频包装工具：时长由调用方锁定，用户偏好（含 auto）不参与
    assert _resolve(12, {"duration": "5"}, _Model(list(range(5, 16))), force=True) == 12
    assert _resolve(12, AUTO_PREFS, _Model(list(range(5, 16))), force=True) == 12


def test_video_tool_duration_defaults_to_none():
    """默认值必须是 None：解析器据此区分「LLM 显式传 5 秒」与「未传」。"""
    from enterprise.tools import video_tools

    for tool in (video_tools.generate_text_to_video, video_tools.image_to_video):
        parameter = inspect.signature(tool).parameters["duration_seconds"]
        assert parameter.default is None, tool.__name__
