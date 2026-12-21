"""分镜导出时长：clip_to_audio_duration、完整视频保留与字幕口径。"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from services.storyboard_export_service import (
    SceneExportItem,
    apply_clip_to_audio_override,
    build_merged_video,
    resolve_scene_clip_to_audio,
    resolve_scene_export_span,
)
from services.storyboard_subtitle import build_subtitle_cues


def _scene(duration=3.0, *, clip_to_audio=True, visual_type="video"):
    return SceneExportItem(
        index=1,
        scene_id=101,
        title="分镜1",
        duration=duration,
        visual_type=visual_type,
        visual_url="https://example.com/v.mp4",
        visual_file="分镜1.mp4" if visual_type == "video" else "分镜1.png",
        clip_to_audio_duration=clip_to_audio,
    )


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        (None, True),
        ({}, True),
        ({"clip_to_audio_duration": True}, True),
        ({"clip_to_audio_duration": False}, False),
        ({"clip_to_audio_duration": "false"}, False),
        ({"clip_to_audio_duration": "0"}, False),
        ({"clip_to_audio_duration": "true"}, True),
        ('{"clip_to_audio_duration": false}', False),
        ("not-json", True),
    ],
)
def test_resolve_scene_clip_to_audio(config, expected):
    assert resolve_scene_clip_to_audio({"video_config_json": config}) is expected


def test_clip_to_audio_true_keeps_configured_span_without_video_audio():
    scene = _scene(3.0, clip_to_audio=True)
    with patch("services.storyboard_export_service._probe_duration") as probe:
        span, source_duration = resolve_scene_export_span(scene, "/tmp/package")
    assert span == 3.0
    assert source_duration is None
    probe.assert_not_called()


def test_clip_to_audio_true_preserves_full_video_with_video_audio():
    scene = _scene(3.0, clip_to_audio=True)
    with patch("services.storyboard_export_service._probe_duration", return_value=7.5):
        span, source_duration = resolve_scene_export_span(scene, "/tmp/package", keep_audio=True)
    assert span == pytest.approx(7.5)
    assert source_duration == pytest.approx(7.5)


def test_video_audio_span_still_covers_longer_configured_duration():
    scene = _scene(5.0, clip_to_audio=True)
    with patch("services.storyboard_export_service._probe_duration", return_value=4.2):
        span, source_duration = resolve_scene_export_span(scene, "/tmp/package", keep_audio=True)
    assert span == pytest.approx(5.0)
    assert source_duration == pytest.approx(4.2)


def test_video_audio_probe_failure_aborts_instead_of_truncating():
    scene = _scene(3.0, clip_to_audio=True)
    with patch("services.storyboard_export_service._probe_duration", return_value=None):
        with pytest.raises(RuntimeError, match="避免视频原声被截断"):
            resolve_scene_export_span(scene, "/tmp/package", keep_audio=True)


def test_build_merged_video_uses_video_audio_for_span(tmp_path):
    scene = _scene(2.589, clip_to_audio=True)
    scene.audio_embedded = True
    plan = SimpleNamespace(scenes=[scene], workflow_ratio="16:9")
    package_dir = tmp_path / "package"
    package_dir.mkdir()
    (package_dir / scene.visual_file).write_bytes(b"video")
    captured = {}

    def stop_after_visual_span(*args, **kwargs):
        captured["span"] = args[3]
        captured.update(kwargs)
        raise RuntimeError("stop after span check")

    with (
        patch("services.storyboard_export_service._has_audio_stream", return_value=True),
        patch("services.storyboard_export_service._probe_duration", return_value=4.458333),
        patch("services.storyboard_export_service._build_scene_visual", side_effect=stop_after_visual_span),
    ):
        with pytest.raises(RuntimeError, match="stop after span check"):
            build_merged_video(
                plan,
                str(tmp_path),
                burn_subtitles=False,
                clip_to_audio_duration_override=True,
            )

    assert captured["span"] == pytest.approx(4.458333)
    assert captured["source_duration"] == pytest.approx(4.458333)
    assert captured["keep_audio"] is True


def test_clip_to_audio_false_preserves_full_video():
    scene = _scene(3.0, clip_to_audio=False)
    with patch("services.storyboard_export_service._probe_duration", return_value=7.5):
        span, source_duration = resolve_scene_export_span(scene, "/tmp/package")
    assert span == pytest.approx(7.5)
    assert source_duration == pytest.approx(7.5)


def test_clip_to_audio_false_still_covers_longer_tts_span():
    scene = _scene(5.0, clip_to_audio=False)
    with patch("services.storyboard_export_service._probe_duration", return_value=4.2):
        span, source_duration = resolve_scene_export_span(scene, "/tmp/package")
    assert span == pytest.approx(5.0)
    assert source_duration == pytest.approx(4.2)


def test_clip_to_audio_false_does_not_extend_image_scene():
    scene = _scene(3.0, clip_to_audio=False, visual_type="image")
    with patch("services.storyboard_export_service._probe_duration") as probe:
        span, source_duration = resolve_scene_export_span(scene, "/tmp/package")
    assert span == 3.0
    assert source_duration is None
    probe.assert_not_called()


def test_scene_shorter_than_two_seconds_is_padded_to_two():
    scene = _scene(0.5, clip_to_audio=True)
    span, _ = resolve_scene_export_span(scene, "/tmp/package")
    assert span == 2.0


def test_export_override_applies_to_existing_snapshots_only_when_provided():
    scene = _scene(3.0, clip_to_audio=True)
    plan = SimpleNamespace(scenes=[scene])

    apply_clip_to_audio_override(plan, None)
    assert scene.clip_to_audio_duration is True

    apply_clip_to_audio_override(plan, False)
    assert scene.clip_to_audio_duration is False

    apply_clip_to_audio_override(plan, True)
    assert scene.clip_to_audio_duration is True


def test_subtitle_global_axis_uses_same_two_second_minimum_as_video():
    first = SimpleNamespace(duration=0.5, audios=[])
    second = SimpleNamespace(
        duration=3.0,
        audios=[SimpleNamespace(dialogue_id=201, text="第二镜对白", duration=2.0)],
    )
    plan = SimpleNamespace(scenes=[first, second])

    cues = build_subtitle_cues(
        plan,
        width=1080,
        height=1920,
        subtitle_mode="block",
    )

    assert cues
    assert cues[0].start == pytest.approx(2.0, abs=1e-6)
