"""image_to_video 智能适配（image_mode=auto）归一化回归（2026-11-28）。

营销智能体模式默认 image_mode=auto（智能适配），由 LLM 按用户意图判定；工具层
在校验前经 MediaGenerationPreferenceService.resolve_image_mode_for_materials 归一化：
- auto/空值按素材形态落定（有参考音视频或图>2 张 → multi_reference，否则 first_last_frame）；
- 显式 first_last_frame 与素材硬约束冲突（带参考音视频或图>2 张）纠正为 multi_reference。

提交到 /api/ai-app-run-image 的 image_mode 必须是归一化后的具体值（接口层
valid_image_modes 不含 auto，透传会 422）。
"""
import os

import pytest

os.environ.setdefault("comfyui_env", "unit")


class _FakeResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {"project_ids": ["p-1"]}


@pytest.fixture
def auto_flow(monkeypatch):
    """mock image_to_video 的全部外部依赖，捕获提交到 /api/ai-app-run-image 的请求体。"""
    from enterprise.tools import video_tools
    from config import config_util
    import enterprise.services.license.runtime as license_runtime
    import script_writer_core.mcp_tool as mcp_tool
    from services.media_generation_preference_service import MediaGenerationPreferenceService

    captured = {"posts": []}

    monkeypatch.setattr(
        config_util, "get_config",
        lambda: {"server": {"comfyui_base_url_inner": "http://127.0.0.1:9003"}},
    )
    monkeypatch.setattr(license_runtime, "require_commercial_license", lambda *a, **k: None)
    monkeypatch.setattr(video_tools, "_validate_real_media_urls", lambda *a, **k: None)
    monkeypatch.setattr(mcp_tool, "_get_video_preferences", lambda uid, wid: {})
    monkeypatch.setattr(
        "task.visual_drivers.driver_factory.VideoDriverFactory.get_implementation_for_user",
        lambda tid, uid: "fake_impl",
    )

    def fake_post(url, data=None, headers=None, timeout=None, verify=None):
        captured["posts"].append({"url": url, "data": dict(data or {})})
        return _FakeResponse()

    monkeypatch.setattr(video_tools.httpx, "post", fake_post)
    return captured


def _submit(image_mode, image_urls="/upload/a.png", video_urls=None, audio_urls=None):
    from enterprise.tools.video_tools import image_to_video

    return image_to_video(
        "55", "1", "tok",
        prompt="one girl dancing",
        image_urls=image_urls,
        image_mode=image_mode,
        video_urls=video_urls,
        audio_urls=audio_urls,
        duration_seconds=5,
        force_task_type=34,
        force_duration=True,
    )


def test_auto_with_single_image_submits_first_last_frame(auto_flow):
    """auto + 1 张图 → 落定 first_last_frame 提交（透传会让接口层 422）。"""
    result = _submit("auto")
    assert result.get("success") is True, result
    assert auto_flow["posts"][0]["data"]["image_mode"] == "first_last_frame"


def test_auto_with_three_images_submits_multi_reference(auto_flow):
    """auto + 3 张图 → 落定 multi_reference 提交。"""
    result = _submit("auto", image_urls="/upload/a.png,/upload/b.png,/upload/c.png")
    assert result.get("success") is True, result
    assert auto_flow["posts"][0]["data"]["image_mode"] == "multi_reference"


def test_auto_with_reference_video_submits_multi_reference(auto_flow):
    """auto + 参考视频（视频克隆语义，无图片）→ 落定 multi_reference 提交。"""
    result = _submit("auto", image_urls="", video_urls="/upload/ref.mp4")
    assert result.get("success") is True, result
    assert auto_flow["posts"][0]["data"]["image_mode"] == "multi_reference"


def test_explicit_first_last_frame_with_reference_video_is_corrected(auto_flow):
    """显式 first_last_frame + 参考视频（硬约束冲突）→ 纠正为 multi_reference，不报错。"""
    result = _submit("first_last_frame", image_urls="/upload/a.png", video_urls="/upload/ref.mp4")
    assert result.get("success") is True, result
    assert auto_flow["posts"][0]["data"]["image_mode"] == "multi_reference"


def test_explicit_first_last_frame_with_two_images_unchanged(auto_flow):
    """显式 first_last_frame + 2 张图（合法）→ 原样提交。"""
    result = _submit("first_last_frame", image_urls="/upload/a.png,/upload/b.png")
    assert result.get("success") is True, result
    assert auto_flow["posts"][0]["data"]["image_mode"] == "first_last_frame"


def test_explicit_multi_reference_unchanged(auto_flow):
    """显式 multi_reference 原样透传。"""
    result = _submit("multi_reference", image_urls="/upload/a.png,/upload/b.png")
    assert result.get("success") is True, result
    assert auto_flow["posts"][0]["data"]["image_mode"] == "multi_reference"
