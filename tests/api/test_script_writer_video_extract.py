import asyncio
import json
import uuid
from types import SimpleNamespace

from api import script_writer as sw


def _json(response):
    return json.loads(response.body.decode('utf-8'))


def _request():
    return SimpleNamespace(
        headers={'authorization': 'Bearer test-token'},
        query_params={},
    )


def test_script_video_path_accepts_local_and_cdn_urls_for_same_session(monkeypatch, tmp_path):
    session_id = str(uuid.uuid4())
    monkeypatch.setattr(
        sw,
        'resolve_upload_url_to_local_path',
        lambda path: str(tmp_path / path.removeprefix('/upload/')),
    )
    filename = '20261201010101_abcd1234.mp4'
    expected = tmp_path / 'marketing' / 'video' / session_id / filename

    local = sw.resolve_script_video_path(
        session_id, f'http://localhost:13015/upload/marketing/video/{session_id}/{filename}'
    )
    cdn = sw.resolve_script_video_path(
        session_id, f'https://cdn.example.com/marketing/{session_id}/video/{filename}?token=abc'
    )

    assert local == str(expected)
    assert cdn == str(expected)


def test_script_video_path_rejects_cross_session_and_traversal(monkeypatch, tmp_path):
    session_id = str(uuid.uuid4())
    other_session_id = str(uuid.uuid4())
    monkeypatch.setattr(
        sw,
        'resolve_upload_url_to_local_path',
        lambda path: str(tmp_path / path.removeprefix('/upload/')),
    )

    assert sw.resolve_script_video_path(
        session_id, f'/upload/marketing/video/{other_session_id}/video.mp4'
    ) is None
    assert sw.resolve_script_video_path(
        session_id, f'/upload/marketing/video/{session_id}/..%2Fsecret.mp4'
    ) is None
    assert sw.resolve_script_video_path(session_id, 'https://example.com/video.mp4') is None


def test_create_video_extract_uses_owned_session_and_local_file(monkeypatch, tmp_path):
    session_id = str(uuid.uuid4())
    video_path = tmp_path / 'video.mp4'
    video_path.write_bytes(b'video')
    captured = {}

    from model.chat_sessions import ChatSessionsModel
    monkeypatch.setattr(
        ChatSessionsModel,
        'get_by_session_id',
        staticmethod(lambda sid: SimpleNamespace(user_id=1)),
    )
    monkeypatch.setattr(sw, 'get_auth_user_id', lambda request: 1)
    monkeypatch.setattr(sw, 'ensure_owner', lambda user_id, auth_user_id: None)
    monkeypatch.setattr(sw, 'resolve_script_video_path', lambda sid, url: str(video_path))

    async def fake_create(**kwargs):
        captured.update(kwargs)
        return 'extract-task-1', None

    monkeypatch.setattr(sw, 'create_extract_task', fake_create)
    body = sw.ScriptVideoExtractRequest(video_url='https://cdn.example.com/video.mp4')
    response = asyncio.run(
        sw.create_script_video_extract.__wrapped__(_request(), session_id, body)
    )

    assert response.status_code == 200
    assert _json(response) == {'success': True, 'task_id': 'extract-task-1'}
    assert captured['video_path'] == str(video_path)
    assert captured['user_id'] == 1
    assert captured['auth_token'] == 'test-token'
    assert captured['max_frames'] == sw.VideoScriptExtractConstants.DEFAULT_MAX_FRAMES


def test_fresh_world_video_extract_does_not_require_existing_scripts(monkeypatch, tmp_path):
    session_id = str(uuid.uuid4())
    video_path = tmp_path / 'fresh-video.mp4'
    video_path.write_bytes(b'video')

    from model.chat_sessions import ChatSessionsModel
    monkeypatch.setattr(
        ChatSessionsModel,
        'get_by_session_id',
        staticmethod(lambda sid: SimpleNamespace(user_id=1, world_id='fresh-world')),
    )
    monkeypatch.setattr(sw, 'get_auth_user_id', lambda request: 1)
    monkeypatch.setattr(sw, 'ensure_owner', lambda user_id, auth_user_id: None)
    monkeypatch.setattr(sw, 'resolve_script_video_path', lambda sid, url: str(video_path))

    def unexpected_script_lookup(*args, **kwargs):
        raise AssertionError('全新世界的视频改写不应依赖已有剧本')

    monkeypatch.setattr(sw.ScriptModel, 'list_by_world', staticmethod(unexpected_script_lookup))

    async def fake_create(**kwargs):
        return 'fresh-extract-task', None

    monkeypatch.setattr(sw, 'create_extract_task', fake_create)
    body = sw.ScriptVideoExtractRequest(video_url='/upload/marketing/video/fresh/video.mp4')
    response = asyncio.run(
        sw.create_script_video_extract.__wrapped__(_request(), session_id, body)
    )

    assert response.status_code == 200
    assert _json(response)['task_id'] == 'fresh-extract-task'


def test_create_video_extract_rejects_other_session_video(monkeypatch):
    session_id = str(uuid.uuid4())

    from model.chat_sessions import ChatSessionsModel
    monkeypatch.setattr(
        ChatSessionsModel,
        'get_by_session_id',
        staticmethod(lambda sid: SimpleNamespace(user_id=1)),
    )
    monkeypatch.setattr(sw, 'get_auth_user_id', lambda request: 1)
    monkeypatch.setattr(sw, 'ensure_owner', lambda user_id, auth_user_id: None)
    monkeypatch.setattr(sw, 'resolve_script_video_path', lambda sid, url: None)

    body = sw.ScriptVideoExtractRequest(video_url='/upload/marketing/video/other/video.mp4')
    response = asyncio.run(
        sw.create_script_video_extract.__wrapped__(_request(), session_id, body)
    )

    assert response.status_code == 400
    assert '不属于当前会话' in _json(response)['error']


def test_video_extract_status_enforces_task_owner(monkeypatch):
    monkeypatch.setattr(sw, 'get_auth_user_id', lambda request: 2)

    async def fake_get(task_id):
        return {
            'task_id': task_id,
            'user_id': 1,
            'status': 'running',
            'stage': 'frames',
            'progress': {},
            'error': None,
            'result': None,
        }

    monkeypatch.setattr(sw, 'get_extract_task', fake_get)
    response = asyncio.run(sw.get_script_video_extract_status.__wrapped__(_request(), 'task-1'))

    assert response.status_code == 404


class _FakeUpload:
    def __init__(self, filename='sample.mp4', content=b'video'):
        self.filename = filename
        self._content = content

    async def read(self):
        return self._content


def _patch_upload(monkeypatch, tmp_path, duration=120.0):
    monkeypatch.setattr(sw, '__file__', str(tmp_path / 'api' / 'script_writer.py'))
    monkeypatch.setattr(sw, 'get_config', lambda: {'server': {'host': 'http://localhost:13015'}})

    def fake_config(section, key, default=None):
        if (section, key) == ('server', 'is_local'):
            return True
        if (section, key) == ('upload', 'max_video_size_mb'):
            return 50
        return default

    monkeypatch.setattr(sw, 'get_dynamic_config_value', fake_config)

    async def fake_video_info(path):
        return {
            'duration': duration,
            'width': 100,
            'height': 100,
            'fps': 120.0,
        }

    monkeypatch.setattr(sw, 'get_video_info', fake_video_info)


def test_script_extract_upload_allows_long_high_fps_low_resolution_video(monkeypatch, tmp_path):
    _patch_upload(monkeypatch, tmp_path)
    session_id = str(uuid.uuid4())

    response = asyncio.run(sw.upload_agent_video.__wrapped__(
        _request(), _FakeUpload(), session_id, 'script_extract'
    ))
    payload = _json(response)

    assert response.status_code == 200
    assert payload['success'] is True
    assert '/upload/marketing/video/' in payload['url']
    assert list((tmp_path / 'upload' / 'marketing' / 'video' / session_id).glob('*.mp4'))


def test_reference_upload_keeps_generation_constraints(monkeypatch, tmp_path):
    _patch_upload(monkeypatch, tmp_path, duration=20.0)
    session_id = str(uuid.uuid4())

    response = asyncio.run(sw.upload_agent_video.__wrapped__(
        _request(), _FakeUpload(), session_id, 'reference'
    ))

    assert response.status_code == 400
    assert '低于最低要求' in _json(response)['error']


def test_reference_upload_allows_exact_thirty_seconds(monkeypatch, tmp_path):
    _patch_upload(monkeypatch, tmp_path, duration=30.0)

    async def valid_video_info(path):
        return {'duration': 30.0, 'width': 1000, 'height': 1000, 'fps': 30.0}

    monkeypatch.setattr(sw, 'get_video_info', valid_video_info)
    session_id = str(uuid.uuid4())
    response = asyncio.run(sw.upload_agent_video.__wrapped__(
        _request(), _FakeUpload(), session_id, 'reference'
    ))

    assert response.status_code == 200
    assert _json(response)['success'] is True


def test_reference_upload_rejects_video_over_thirty_seconds(monkeypatch, tmp_path):
    _patch_upload(monkeypatch, tmp_path, duration=30.01)
    session_id = str(uuid.uuid4())
    response = asyncio.run(sw.upload_agent_video.__wrapped__(
        _request(), _FakeUpload(), session_id, 'reference'
    ))

    assert response.status_code == 400
    assert '超过限制 30s' in _json(response)['error']
    assert not list((tmp_path / 'upload' / 'marketing' / 'video' / session_id).glob('*.mp4'))


def test_script_extract_upload_keeps_existing_duration_tolerance(monkeypatch, tmp_path):
    _patch_upload(monkeypatch, tmp_path, duration=901.0)
    session_id = str(uuid.uuid4())

    response = asyncio.run(sw.upload_agent_video.__wrapped__(
        _request(), _FakeUpload(), session_id, 'script_extract'
    ))

    assert response.status_code == 200
    assert _json(response)['success'] is True


def test_script_extract_upload_rejects_video_over_fifteen_minutes(monkeypatch, tmp_path):
    _patch_upload(monkeypatch, tmp_path, duration=902.0)
    session_id = str(uuid.uuid4())

    response = asyncio.run(sw.upload_agent_video.__wrapped__(
        _request(), _FakeUpload(), session_id, 'script_extract'
    ))

    assert response.status_code == 400
    assert '超过限制' in _json(response)['error']
