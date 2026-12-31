import asyncio
import io
import json
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException, UploadFile
from starlette.datastructures import Headers

import server
from utils.media_upload import UploadValidationError


def _upload(filename='clip.mp4', content_type='video/mp4'):
    return UploadFile(
        io.BytesIO(b'\x00\x00\x00\x20ftypisom' + b'\x00' * 64),
        filename=filename,
        headers=Headers({'content-type': content_type}),
    )


def _json(response):
    return json.loads(response.body.decode('utf-8'))


def _patch_common(monkeypatch, tmp_path):
    monkeypatch.setattr(server, 'get_auth_user_id', lambda request: 1)
    monkeypatch.setattr(server, 'get_upload_subdir', lambda *args: str(tmp_path))
    monkeypatch.setattr(server, '_get_request_host', lambda request: 'localhost:13005')

    def fake_config(*keys, default=None):
        values = {
            ('upload', 'image_to_video', 'subdir'): 'image_to_video',
            ('upload', 'max_image_size_mb'): 10,
            ('upload', 'max_video_size_mb'): 50,
            ('upload', 'max_audio_size_mb'): 20,
            ('upload', 'max_video_duration_seconds'): 30,
        }
        return values.get(tuple(keys), default)

    monkeypatch.setattr(server, 'get_dynamic_config_value', fake_config)


@pytest.mark.parametrize(
    'filename,content_type,media_type,expected_limit',
    [
        ('image.png', 'image/png', 'image', 10 * 1024 * 1024),
        ('clip.mp4', 'video/mp4', 'video', 50 * 1024 * 1024),
        # 统一口径后音频同样受生效上限约束（默认 20MB，与安全硬上限 50MB 取小）
        ('voice.mp3', 'audio/mpeg', 'audio', 20 * 1024 * 1024),
    ],
)
def test_upload_uses_media_specific_size_limits(
    monkeypatch, tmp_path, filename, content_type, media_type, expected_limit
):
    _patch_common(monkeypatch, tmp_path)
    captured = {}

    def fake_save(upload_file, file_path, ext, max_size_bytes=None):
        captured['ext'] = ext
        captured['max_size_bytes'] = max_size_bytes
        raise UploadValidationError('文件大小超过限制')

    monkeypatch.setattr(server, 'save_upload_chunked', fake_save)
    response = asyncio.run(server.upload_image_to_video_media.__wrapped__(
        MagicMock(), _upload(filename, content_type), media_type, 1
    ))

    assert response.status_code == 400
    assert captured['max_size_bytes'] == expected_limit
    assert not list(tmp_path.iterdir())


def test_upload_rejects_media_over_thirty_seconds_and_cleans_file(monkeypatch, tmp_path):
    _patch_common(monkeypatch, tmp_path)
    saved_paths = []

    def fake_save(upload_file, file_path, ext, max_size_bytes=None):
        with open(file_path, 'wb') as output:
            output.write(b'video')
        saved_paths.append(file_path)
        return 5

    monkeypatch.setattr(server, 'save_upload_chunked', fake_save)
    monkeypatch.setattr(server, '_get_media_duration_seconds', lambda path: 30.01)
    response = asyncio.run(server.upload_image_to_video_media.__wrapped__(
        MagicMock(), _upload(), 'video', 1
    ))

    assert response.status_code == 400
    assert '超过限制 30秒' in _json(response)['message']
    assert saved_paths and not list(tmp_path.iterdir())


def test_upload_allows_exact_thirty_seconds(monkeypatch, tmp_path):
    _patch_common(monkeypatch, tmp_path)

    def fake_save(upload_file, file_path, ext, max_size_bytes=None):
        with open(file_path, 'wb') as output:
            output.write(b'video')
        return 5

    monkeypatch.setattr(server, 'save_upload_chunked', fake_save)
    monkeypatch.setattr(server, '_get_media_duration_seconds', lambda path: 30.0)
    monkeypatch.setattr(server, '_generate_thumbnail', lambda *args: None)
    monkeypatch.setattr(server, 'build_upload_url', lambda *args, **kwargs: '/upload/clip.mp4')
    response = asyncio.run(server.upload_image_to_video_media.__wrapped__(
        MagicMock(), _upload(), 'video', 1
    ))

    assert response.status_code == 200
    assert _json(response)['code'] == 0


def test_upload_cleans_file_when_duration_probe_fails(monkeypatch, tmp_path):
    _patch_common(monkeypatch, tmp_path)

    def fake_save(upload_file, file_path, ext, max_size_bytes=None):
        with open(file_path, 'wb') as output:
            output.write(b'video')
        return 5

    def fail_probe(path):
        raise HTTPException(status_code=400, detail='无法读取媒体时长')

    monkeypatch.setattr(server, 'save_upload_chunked', fake_save)
    monkeypatch.setattr(server, '_get_media_duration_seconds', fail_probe)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(server.upload_image_to_video_media.__wrapped__(
            MagicMock(), _upload(), 'video', 1
        ))
    assert exc_info.value.status_code == 400
    assert not list(tmp_path.iterdir())
