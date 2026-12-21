import asyncio
import json
import os
import tempfile
from types import SimpleNamespace

from api import script_writer


def test_export_world_forwards_history_profile(monkeypatch):
    monkeypatch.setattr(script_writer, 'get_auth_user_id', lambda request: 1)
    monkeypatch.setattr(script_writer, 'ensure_world_access', lambda *args: None)
    calls = []
    fd, zip_path = tempfile.mkstemp(suffix='.zip')
    os.close(fd)

    def fake_export(user_id, world_id, include_history=False):
        calls.append(include_history)
        return zip_path

    monkeypatch.setattr(script_writer.file_manager, 'export_world_full', fake_export)
    upload_result = SimpleNamespace(success=True, key='world.zip', error=None)
    storage = SimpleNamespace(
        generate_key_with_datetime=lambda filename: 'world.zip',
        get_download_url=lambda key, attname: f'https://example.test/{key}',
    )

    async def fake_upload(*args, **kwargs):
        return upload_result

    storage.upload_file = fake_upload
    monkeypatch.setattr(script_writer, 'get_file_storage', lambda config: storage)
    monkeypatch.setattr(script_writer, 'get_config', lambda: {})

    response = asyncio.run(script_writer.export_world.__wrapped__(
        SimpleNamespace(headers={}), '1', '2', True,
    ))
    payload = json.loads(response.body)
    assert payload['success'] is True
    assert calls == [True]
    assert not os.path.exists(zip_path)
