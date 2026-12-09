"""剧本智能体（session_type=1）不参与视频生成逻辑。

回归背景：剧本页上传视频做「视频改写剧本」时，POST /api/session/{id}/task
返回 400「模型 Vidu-Q2 不支持参考视频或参考音频」——剧本链路复用了营销链路的
视频模型快照校验，而上传的视频只是给 LLM 读的输入素材（走 video_urls），
却被判成「本次要用参考视频生成」。

剧本智能体不生成视频（pm_agent.allowed_expert_types=["script"]，script 类专家
无任何视频工具），因此 video 槽位快照无消费者，不应校验、也不应注入视频偏好。
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

from config.constant import MediaGenerationMode, MediaGenerationType
from config.unified_config import ImageMode, TaskCategory


def _config(task_id, *, name=None, category=TaskCategory.IMAGE_TO_VIDEO,
            categories=None, supported_image_modes=None,
            supports_ref_audio_video=False, key=None):
    return SimpleNamespace(
        id=task_id,
        key=key or f"model-{task_id}",
        short_key=key or f"model-{task_id}",
        name=name or f"Model {task_id}",
        category=category,
        categories=categories if categories is not None else [TaskCategory.TEXT_TO_IMAGE],
        enabled=True,
        hidden=False,
        supported_image_modes=(
            supported_image_modes if supported_image_modes is not None else []
        ),
        supports_ref_audio_video=supports_ref_audio_video,
        sort_order=task_id,
    )


def _image_config(task_id, name, key=None):
    # 同时支持 text_to_image 与 image_edit 两个槽位
    return _config(
        task_id,
        name=name,
        category=TaskCategory.TEXT_TO_IMAGE,
        categories=[TaskCategory.TEXT_TO_IMAGE, TaskCategory.IMAGE_EDIT],
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME],
        key=key,
    )


# 与 mock config 的 key 对齐的偏好槽位（build_snapshot 会校验 model_key 一致性）
_IMAGE_PROFILES = {
    "image.text_to_image": {"task_id": 33, "model_key": "model-33", "model_name": "Img"},
    "image.image_edit": {"task_id": 33, "model_key": "model-33", "model_name": "Img"},
}
_VIDEO_PROFILES = {
    "video.text_to_video": {"task_id": 19, "model_key": "model-19", "model_name": "Video"},
    "video.image_to_video": {"task_id": 19, "model_key": "model-19", "model_name": "Video"},
    "video.reference_to_video": {"task_id": 19, "model_key": "model-19", "model_name": "Video"},
}
# Vidu-Q2 语义的真实模型 key
_VIDU_Q2_PROFILES = {
    "video.text_to_video": {"task_id": 19, "model_key": "vidu_q2_image_to_video",
                            "model_name": "Vidu-Q2"},
    "video.image_to_video": {"task_id": 19, "model_key": "vidu_q2_image_to_video",
                             "model_name": "Vidu-Q2"},
    "video.reference_to_video": {"task_id": 19, "model_key": "vidu_q2_image_to_video",
                                 "model_name": "Vidu-Q2"},
}


def _request(*, video_urls=None, audio_urls=None, video_preferences=None):
    req = MagicMock()
    req.image_preferences = None
    req.video_preferences = video_preferences
    req.image_urls = None
    req.video_urls = video_urls
    req.audio_urls = audio_urls
    return req


def _patch_preferences(monkeypatch, sw, profiles):
    """patch 偏好读取：只返回给定槽位，避免真实 DB 与 default_model 副作用。"""

    def _fake(user_id, world_id, include_video=True):
        if include_video:
            return dict(profiles)
        return {
            key: value
            for key, value in profiles.items()
            if key.startswith(f"{MediaGenerationType.IMAGE}.")
        }

    monkeypatch.setattr(sw, "_marketing_media_preferences_sync", _fake)


def test_script_session_skips_video_slots_even_with_video_urls(monkeypatch):
    """剧本链路上传视频（video_urls 非空）不再触发参考视频模型校验。"""
    from api import script_writer as sw

    monkeypatch.setattr(
        "services.media_generation_preference_service.UnifiedConfigRegistry.get_by_id",
        lambda task_id: _image_config(int(task_id), "Img"),
    )
    _patch_preferences(
        monkeypatch, sw,
        {**_IMAGE_PROFILES, **_VIDU_Q2_PROFILES},
    )

    ctx = sw._build_marketing_task_execution_context_sync(
        "1", "101", _request(video_urls=["/upload/marketing/video/s1/a.mp4"]), session_type=1
    )
    snaps = ctx["generation_snapshots"]

    # 只有 image 槽位；video 槽位不存在，也就没有触发 validate_model
    assert set(snaps) == {"image.text_to_image", "image.image_edit"}
    assert not any(key.startswith("video.") for key in snaps)


def test_marketing_session_keeps_video_slots(monkeypatch):
    """营销链路仍建 3 个 video 槽位（回归保护）。"""
    from api import script_writer as sw

    def _fake_config(task_id):
        task_id = int(task_id)
        if task_id == 33:
            return _image_config(task_id, "Img")
        return _config(
            task_id, name="Video",
            category=TaskCategory.IMAGE_TO_VIDEO,
            categories=[TaskCategory.IMAGE_TO_VIDEO, TaskCategory.TEXT_TO_VIDEO],
            supported_image_modes=[ImageMode.MULTI_REFERENCE, ImageMode.FIRST_LAST_FRAME],
            supports_ref_audio_video=True,
        )

    monkeypatch.setattr(
        "services.media_generation_preference_service.UnifiedConfigRegistry.get_by_id",
        _fake_config,
    )
    _patch_preferences(monkeypatch, sw, {**_IMAGE_PROFILES, **_VIDEO_PROFILES})

    ctx = sw._build_marketing_task_execution_context_sync(
        "1", "101", _request(video_urls=["/upload/marketing/video/s1/a.mp4"]), session_type=2
    )
    snaps = ctx["generation_snapshots"]

    for slot in ("video.text_to_video", "video.image_to_video", "video.reference_to_video"):
        assert slot in snaps
    assert snaps["video.reference_to_video"]["mode"] == MediaGenerationMode.REFERENCE_TO_VIDEO


def test_marketing_session_still_rejects_model_without_reference_support(monkeypatch):
    """营销链路的能力校验不被削弱：不支持参考视频的模型仍应 400。"""
    from api import script_writer as sw
    from services.media_generation_preference_service import (
        MediaGenerationPreferenceError,
    )

    def _fake_config(task_id):
        task_id = int(task_id)
        if task_id == 33:
            return _image_config(task_id, "Img")
        # Vidu-Q2 语义：仅 multi_reference 图，不支持参考视频/参考音频
        return _config(
            task_id,
            name="Vidu-Q2",
            category=TaskCategory.IMAGE_TO_VIDEO,
            categories=[TaskCategory.IMAGE_TO_VIDEO, TaskCategory.TEXT_TO_VIDEO],
            supported_image_modes=[ImageMode.MULTI_REFERENCE],
            supports_ref_audio_video=False,
            key="vidu_q2_image_to_video",
        )

    monkeypatch.setattr(
        "services.media_generation_preference_service.UnifiedConfigRegistry.get_by_id",
        _fake_config,
    )
    _patch_preferences(monkeypatch, sw, {**_IMAGE_PROFILES, **_VIDU_Q2_PROFILES})

    try:
        sw._build_marketing_task_execution_context_sync(
            "1", "101", _request(video_urls=["/upload/marketing/video/s1/a.mp4"]),
            session_type=2,
        )
    except MediaGenerationPreferenceError as exc:
        # 营销链路的能力校验不被削弱：Vidu-Q2 类模型（仅 multi_reference 图、
        # 不支持参考视频/参考音频）仍被拒
        assert exc.code == "MODEL_INPUT_UNSUPPORTED"
        assert "Vidu-Q2" in exc.message
    else:
        raise AssertionError("营销链路应拒绝不支持参考视频的模型")


def test_script_session_does_not_inject_video_preferences(monkeypatch):
    """剧本链路的 user_message 不含视频偏好与视频模型时长能力，且不回写视频偏好。"""
    from api import script_writer as sw

    captured = {}

    def _fake_create_task(**kwargs):
        captured.update(kwargs)
        return "task-1"

    async def _fake_verify_auth_token(*args, **kwargs):
        return True, None

    async def _fake_check_computing_power(*args, **kwargs):
        return True, 10, ""

    monkeypatch.setattr(sw.task_manager, "create_task", _fake_create_task)
    monkeypatch.setattr(sw.task_manager, "get_task",
                        lambda task_id: SimpleNamespace(task_id=task_id))
    monkeypatch.setattr(sw, "verify_auth_token", _fake_verify_auth_token)
    monkeypatch.setattr(sw, "check_computing_power", _fake_check_computing_power)
    monkeypatch.setattr(sw, "get_video_duration_capabilities_line", lambda user_id: "Vidu-Q2(最长8s)")
    monkeypatch.setattr(sw, "get_video_preferences", lambda user_id, world_id: {
        "task_id": 19, "ratio": "9:16", "model_name": "Vidu-Q2",
    })

    written = {}
    monkeypatch.setattr(sw, "set_video_preferences",
                        lambda user_id, world_id, prefs: written.setdefault("video", prefs))
    monkeypatch.setattr(sw, "set_image_to_video_model_id",
                        lambda user_id, world_id, task_id: written.setdefault("i2v", task_id))
    monkeypatch.setattr(sw, "set_text_to_video_model_id",
                        lambda user_id, world_id, task_id: written.setdefault("t2v", task_id))

    # 记录被注入 user_message 的内容
    monkeypatch.setattr(sw, "build_agent_user_message_with_media",
                        lambda user_message, **kwargs: user_message)
    def _fake_append_message(*args, **kwargs):
        return None

    monkeypatch.setattr(
        "script_writer_core.conversation_recorder.ConversationRecorder.append_message",
        _fake_append_message,
    )

    session = SimpleNamespace(
        user_id=1,
        world_id=1,
        auth_token="",
        session_type=1,
        model_id=11,
        vendor_id=4,
        pm_agent=None,
        text_to_image_model_id=None,
    )
    monkeypatch.setattr(sw.session_storage, "load_session",
                        lambda **kwargs: session)
    monkeypatch.setattr(sw, "ensure_owner", lambda user_id, auth_user_id: None)
    monkeypatch.setattr(sw, "get_auth_user_id", lambda request: 1)
    monkeypatch.setattr(sw, "resolve_request_auth_token", lambda *a, **k: "")
    monkeypatch.setattr(sw, "_marketing_media_preferences_sync",
                        lambda user_id, world_id, include_video=True: {
                            "image.text_to_image": dict(_IMAGE_PROFILES["image.text_to_image"]),
                            "image.image_edit": dict(_IMAGE_PROFILES["image.image_edit"]),
                        })
    monkeypatch.setattr(
        "services.media_generation_preference_service.UnifiedConfigRegistry.get_by_id",
        lambda task_id: _image_config(int(task_id), "Img"),
    )

    request = SimpleNamespace(headers={}, query_params={})
    task_request = SimpleNamespace(
        message="请把视频改写成剧本",
        auth_token="",
        model="deepseek-v4-flash",
        model_id=11,
        vendor_id=4,
        enable_thinking=False,
        thinking_effort="medium",
        intervention_level=None,
        image_urls=None,
        video_urls=["/upload/marketing/video/s1/a.mp4"],
        audio_urls=None,
        thumbnail_urls=None,
        image_preferences=None,
        video_preferences=None,
        language="zh-CN",
        output_language=None,
    )

    response = asyncio.run(
        sw.create_agent_task.__wrapped__(request, "sess-1", task_request)
    )

    assert getattr(response, "status_code", 200) == 200, getattr(response, "body", b"")
    user_message = captured.get("user_message", "")
    assert "[用户视频偏好]" not in user_message
    assert "[视频模型时长能力]" not in user_message
    # 视频偏好不应被剧本链路回写（否则污染同 world 的营销链路）
    assert written == {}
