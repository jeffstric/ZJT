import asyncio
import json
from types import SimpleNamespace

from api import script_writer


def _request():
    return SimpleNamespace(headers={})


def _patch_auth(monkeypatch):
    monkeypatch.setattr(script_writer, 'get_auth_user_id', lambda request: 1)
    monkeypatch.setattr(script_writer, 'check_claimed_user_id', lambda claimed, auth: None)

    async def fake_owner(world_id, auth_user_id):
        return None

    monkeypatch.setattr(script_writer, '_ensure_world_owner', fake_owner)


def test_submit_full_world_uses_transactional_restore(monkeypatch):
    _patch_auth(monkeypatch)
    monkeypatch.setattr(script_writer, 'has_full_world_snapshot', lambda *args: True)
    calls = []

    def fake_restore(base_dir, user_id, world_id):
        calls.append((user_id, world_id))
        return {'total': 12, 'assets': 3, 'tables': {'storyboard': 1}}

    monkeypatch.setattr(script_writer, 'restore_full_world', fake_restore)
    response = asyncio.run(script_writer.submit_to_database.__wrapped__(
        _request(), script_writer.SubmitDatabaseRequest(user_id='1', world_id='3'),
    ))
    payload = json.loads(response.body)
    assert response.status_code == 200
    assert payload['success'] is True
    assert payload['total'] == 12
    assert payload['details']['assets'] == 3
    assert calls == [('1', '3')]


def test_submit_full_world_rejects_non_blank_target(monkeypatch):
    _patch_auth(monkeypatch)
    monkeypatch.setattr(script_writer, 'has_full_world_snapshot', lambda *args: True)

    def fake_restore(base_dir, user_id, world_id):
        raise ValueError('全量世界包只能提交到没有业务数据的空白世界')

    monkeypatch.setattr(script_writer, 'restore_full_world', fake_restore)
    response = asyncio.run(script_writer.submit_to_database.__wrapped__(
        _request(), script_writer.SubmitDatabaseRequest(user_id='1', world_id='3'),
    ))
    payload = json.loads(response.body)
    assert response.status_code == 409
    assert payload['success'] is False
    assert '空白世界' in payload['error']
