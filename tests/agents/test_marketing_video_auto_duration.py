"""营销智能体视频时长 auto 语义（2026-12-04 变更）契约测试。

背景：Agent 模式视频时长选「自动」时，旧实现存在两处把 auto 推向「最长档」的设计：
1. api/script_writer.py 注入 PM 上下文的 [用户视频偏好] 文案为
   「视频时长: auto（模型自动/优先最长）」；
2. generate_text_to_video / image_to_video 工具 schema 把 duration_seconds 标为
   「已由系统注入，无需传入」，LLM 无法表达按提示词选档的意图；
企业版解析器（enterprise/tools/video_tools.py::_resolve_video_duration_seconds）
随之把 auto 恒覆盖为模型最长档——生成视频时间过长、不随提示词灵活调整。

新契约（本仓部分）：
- PM 注入文案：auto 时引导 LLM 按提示词内容与叙事需要灵活选档（简单画面短档、
  多镜头叙事才长档、不默认最长），并显式传 duration_seconds；不再出现「优先最长」；
- 工具 schema：duration_seconds 声明「固定时长=系统注入无需传入；
  auto=LLM 按提示词选定并显式传入」；
- 社区版占位 skill（agents/skills/marketing-video/SKILL.md）同步该语义。

配套（企业版仓库，不在本仓）：_resolve_video_duration_seconds 需在 pref=auto 时
优先采用 LLM 传入的 duration_seconds（吸附到支持档位），未传时回退模型
default_duration 而非最长档；tests/agents/test_marketing_video_real_media_guard.py
的 test_auto_video_duration_resolves_to_model_maximum 固化了旧行为，需随企业版
改动一并更新。
"""
import os

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_source(relative_path: str) -> str:
    with open(os.path.join(PROJECT_ROOT, relative_path), encoding="utf-8") as f:
        return f.read()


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
