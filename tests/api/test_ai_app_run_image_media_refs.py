"""/api/ai-app-run-image 参考视频/音频 @ 引用兜底单测（2026-12-01）。

背景：营销智能体的 video_urls/audio_urls 由前端拼装；重新编辑、上传态丢失等
路径可能漏传，而 media_references 里的已上传 URL 此前只打日志不参与构参，
导致"用户挂了参考视频但提交时没带上"（退化图生视频甚至被上游 400）。
这里覆盖解析与兜底两个纯函数。
"""
import json

from server import _parse_media_references, _resolve_reference_media_inputs


def _refs(*items):
    return json.dumps(list(items), ensure_ascii=False)


# ============ _parse_media_references ============

def test_parse_none_and_invalid_inputs():
    assert _parse_media_references(None) == ({}, [], [])
    assert _parse_media_references('not-json') == ({}, [], [])
    assert _parse_media_references('{"a": 1}') == ({}, [], [])
    assert _parse_media_references('null') == ({}, [], [])


def test_parse_skips_non_dict_items_and_missing_url():
    refs = _refs(
        "bad-item",
        {"displayName": "视频1"},
        {"displayName": "视频2", "fileUrl": "http://cdn/v2.mp4", "type": "video"},
    )
    refs_map, videos, audios = _parse_media_references(refs)

    assert refs_map == {"视频2": "http://cdn/v2.mp4"}
    assert videos == ["http://cdn/v2.mp4"]
    assert audios == []


def test_parse_collects_video_and_audio_with_dedupe():
    refs = _refs(
        {"displayName": "视频1", "fileUrl": "http://cdn/v1.mp4", "type": "video"},
        {"displayName": "视频1-dup", "fileUrl": "http://cdn/v1.mp4", "type": "video"},
        {"displayName": "音频1", "fileUrl": "http://cdn/a1.mp3", "type": "audio"},
        {"displayName": "图片1", "fileUrl": "http://cdn/i1.png", "type": "image"},
    )
    refs_map, videos, audios = _parse_media_references(refs)

    assert len(refs_map) == 4
    assert videos == ["http://cdn/v1.mp4"]
    assert audios == ["http://cdn/a1.mp3"]


# ============ _resolve_reference_media_inputs ============

def test_fallback_used_when_no_explicit_media():
    video_urls, audio_urls, video_fb, audio_fb = _resolve_reference_media_inputs(
        None, None, None, None,
        ["http://cdn/v1.mp4", "http://cdn/v2.mp4"],
        ["http://cdn/a1.mp3"],
    )

    assert video_urls == "http://cdn/v1.mp4,http://cdn/v2.mp4"
    assert audio_urls == "http://cdn/a1.mp3"
    assert video_fb is True
    assert audio_fb is True


def test_explicit_urls_win_over_fallback():
    video_urls, audio_urls, video_fb, audio_fb = _resolve_reference_media_inputs(
        "http://cdn/explicit.mp4", "http://cdn/explicit.mp3", None, None,
        ["http://cdn/ref.mp4"], ["http://cdn/ref.mp3"],
    )

    assert video_urls == "http://cdn/explicit.mp4"
    assert audio_urls == "http://cdn/explicit.mp3"
    assert video_fb is False
    assert audio_fb is False


def test_uploaded_file_blocks_fallback():
    sentinel_video = object()
    sentinel_audio = object()

    video_urls, audio_urls, video_fb, audio_fb = _resolve_reference_media_inputs(
        None, None, sentinel_video, sentinel_audio,
        ["http://cdn/ref.mp4"], ["http://cdn/ref.mp3"],
    )

    assert video_urls is None
    assert audio_urls is None
    assert video_fb is False
    assert audio_fb is False


def test_no_fallback_when_nothing_to_fill():
    video_urls, audio_urls, video_fb, audio_fb = _resolve_reference_media_inputs(
        None, None, None, None, [], []
    )

    assert video_urls is None and audio_urls is None
    assert video_fb is False and audio_fb is False
