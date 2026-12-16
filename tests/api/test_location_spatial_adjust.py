# -*- coding: utf-8 -*-
"""POST /api/locations/{id}/spatial/adjust 接口测试。

守护点：商业能力门、仅创建者、空指令/空世界 400、模型默认解析、
透传去掉 Bearer 的 token 与编辑器未保存代码、LLM 失败映射 502。
本接口不落库（保存仍走 PUT /api/locations/{id}）。
"""
import asyncio
import json
from types import SimpleNamespace

import pytest

import server

WORLD = (
    "startScene('x');\n"
    "makeStage('地面', 4, 4, 0, 0, {h: 0.06});\n"
    "makeProp('纸箱', 1, 1, {id: 'fixture_box', y: 0.2});\n"
    "setAnchor('default', 0, 1.6, -3, 0, 1.2, 0, 45);"
)


class _Request:
    def __init__(self, body):
        self._body = body

    async def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


def _row(user_id=1, code=WORLD):
    return SimpleNamespace(id=10, user_id=user_id, world_id=3, name='测试场景',
                           three_scene_code=code)


@pytest.fixture(autouse=True)
def _enable_spatial_provider(monkeypatch):
    import services.storyboard_spatial.provider as provider_module
    monkeypatch.setattr(provider_module, 'get_spatial_provider', lambda: object())


def _call(monkeypatch, *, body=None, row=None, user_id=1, auth='Bearer raw-token',
          result=None):
    row = row or _row()
    monkeypatch.setattr(server.LocationModel, 'get_by_id', lambda _id: row)
    monkeypatch.setattr(server, 'get_default_llm_model',
                        lambda uid, wid: {'model': 'default-chat', 'model_id': 5, 'vendor_id': 4})
    monkeypatch.setattr(server, 'normalize_model_selection_refs',
                        lambda model_id, vendor_id: (int(model_id), int(vendor_id)))
    captured = {}

    async def fake_parse(message, world_code, history=None, model=None,
                         vendor_id=None, model_id=None, auth_token=None):
        captured.update({
            'message': message,
            'world_code': world_code,
            'history': history,
            'model': model,
            'vendor_id': vendor_id,
            'model_id': model_id,
            'auth_token': auth_token,
        })
        if isinstance(result, Exception):
            raise result
        return result or {
            'success': True,
            'operations': [{'action': 'delete', 'kind': 'prop', 'target': 'fixture_box'}],
            'reason': '已删除纸箱',
            'ignored': 0,
            'model': model,
        }

    monkeypatch.setattr(server, 'parse_world_adjust_instruction', fake_parse)
    response = asyncio.run(server.adjust_location_spatial_chat(
        10, request=_Request(body if body is not None else {'message': '删掉纸箱'}),
        auth_token=auth, user_id=user_id,
    ))
    return response, captured


def test_success_uses_default_model_and_does_not_persist(monkeypatch):
    response, captured = _call(monkeypatch, body={
        'message': '删掉纸箱',
        'world_code': WORLD.replace('1, 1', '1.5, 1'),
        'history': [{'role': 'user', 'content': '往左一点'}],
    })
    assert response.status_code == 200
    payload = json.loads(response.body)
    assert payload['success'] is True
    assert payload['operations'][0]['target'] == 'fixture_box'
    assert captured['model'] == 'default-chat'
    assert captured['vendor_id'] == 4 and captured['model_id'] == 5
    assert captured['auth_token'] == 'raw-token'
    # 以编辑器当前未保存代码为准（而不是库里的旧代码）
    assert '1.5, 1' in captured['world_code']
    assert captured['history'][0]['content'] == '往左一点'


def test_request_model_skips_world_default(monkeypatch):
    looked_up = []
    monkeypatch.setattr(server, 'get_default_llm_model',
                        lambda *_args: looked_up.append(1) or {'model': 'default'})
    response, captured = _call(monkeypatch, body={
        'message': '移动纸箱', 'model': 'chosen-model', 'vendor_id': 9,
    })
    assert response.status_code == 200
    assert captured['model'] == 'chosen-model'
    assert captured['vendor_id'] == 9
    assert looked_up == []


def test_empty_message_returns_400(monkeypatch):
    response, _ = _call(monkeypatch, body={'message': '   '})
    assert response.status_code == 400


def test_empty_world_returns_400(monkeypatch):
    response, _ = _call(monkeypatch, row=_row(code=''), body={'message': '加个桌子'})
    assert response.status_code == 400


def test_non_owner_forbidden(monkeypatch):
    response, _ = _call(monkeypatch, row=_row(user_id=2), user_id=1)
    assert response.status_code == 403


def test_provider_missing_returns_403(monkeypatch):
    import services.storyboard_spatial.provider as provider_module
    monkeypatch.setattr(provider_module, 'get_spatial_provider', lambda: None)
    response = asyncio.run(server.adjust_location_spatial_chat(
        10, request=_Request({'message': '删掉纸箱'}), auth_token='Bearer raw', user_id=1))
    assert response.status_code == 403


def test_llm_failure_maps_to_502(monkeypatch):
    response, _ = _call(monkeypatch, result={
        'success': False, 'error': '模型响应超时，请重试',
    })
    assert response.status_code == 502
    payload = json.loads(response.body)
    assert payload['success'] is False
    assert '超时' in payload['error']
