"""生成状态轮询 IDOR 修复：scene-plate/status 与 get-status 属主校验测试。

背景：
- GET /api/storyboard/scene/{scene_id}/scene-plate/status 此前只校验 scene EDIT，
  把 project_id（ai_tools.id）直接交给 scene_plate_status，未校验 tool.user_id；
  越权轮询会触发下载、手性检查、重提交并写回 location.reference_images。
- GET /api/get-status/{ai_tool_id} 普通 ai_tools 分支与 compose_ 分支此前
  不校验属主，任何人可轮询他人任务状态与结果地址。

统一样板（同 tests/api/test_openvuln_7x_owner_guards.py）：
monkeypatch token 解析 + 模型静态方法，把路由函数挂到独立 FastAPI app，
TestClient 验证未认证/越权一律 401/403/404，且不再触达 service/CDN/下载。
独立/共享空间语义复用 ensure_resource_access（Edition.is_space_isolated）。
"""
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

import server
from api import storyboard
from config.constant import (
    AI_TOOL_STATUS_COMPLETED,
    AI_TOOL_STATUS_PROCESSING,
    ComposeJobStatus,
    Edition,
)
from model.ai_tools import AIToolsModel
from model.compose_jobs import ComposeJobModel
from model.user_tokens import UserTokensModel
from enterprise.services.storyboard_spatial import scene_plate_angle_service
from utils.cdn_util import CDNStatus, CDNUtil


import pytest


@pytest.fixture(autouse=True)
def _register_enterprise_spatial_provider(monkeypatch):
    """3D 商业实现已迁 enterprise 包：注册真实 Provider 并放行许可证 gate。"""
    import enterprise.services.license.runtime as license_runtime_module

    monkeypatch.setattr(license_runtime_module, "require_commercial_license", lambda: None)
    monkeypatch.setattr(license_runtime_module, "is_commercial_license_allowed", lambda: True)
    from enterprise.services.storyboard_spatial.provider import (
        EnterpriseStoryboardSpatialProvider,
    )
    from services.storyboard_spatial import provider as spatial_provider_module

    monkeypatch.setattr(
        spatial_provider_module, "_provider", EnterpriseStoryboardSpatialProvider()
    )


def _auth(user_id=None):
    headers = {'Authorization': 'Bearer valid-token'}
    if user_id is not None:
        headers['X-User-Id'] = str(user_id)
    return headers


def _token(monkeypatch, token_user_id=7):
    monkeypatch.setattr(
        UserTokensModel,
        'get_user_id_by_token',
        staticmethod(lambda token: token_user_id if token == 'valid-token' else None),
    )


def _space(monkeypatch, isolated=True):
    monkeypatch.setattr(Edition, 'is_space_isolated', staticmethod(lambda: isolated))


# ==================== scene-plate/status：生成任务属主校验 ====================

def _scene_plate_client(monkeypatch, tool_user_id=7, tool_exists=True, isolated=True):
    _token(monkeypatch, token_user_id=7)
    _space(monkeypatch, isolated)
    scene = SimpleNamespace(id=11, storyboard_id=22)
    sb = SimpleNamespace(id=22, user_id=7)
    monkeypatch.setattr(
        storyboard.StoryboardSceneModel, 'get_by_id', staticmethod(lambda scene_id: scene))
    monkeypatch.setattr(
        storyboard.StoryboardModel, 'get_by_id', staticmethod(lambda sb_id: sb))
    tool = SimpleNamespace(id=33, user_id=tool_user_id) if tool_exists else None
    monkeypatch.setattr(
        AIToolsModel, 'get_by_id', staticmethod(lambda record_id: tool))

    calls = {'service': 0}

    def _service(scene_id, project_id, **kwargs):
        calls['service'] += 1
        return {'status': 'pending'}

    # 端点在函数体内 import service，patch 模块属性即可拦截；
    # service 被拦截即代表下载/手性检查/重提交/写 LocationModel 均未发生
    monkeypatch.setattr(scene_plate_angle_service, 'scene_plate_status', _service)

    app = FastAPI()
    app.get('/api/storyboard/scene/{scene_id}/scene-plate/status')(
        storyboard.get_scene_plate_status)
    return TestClient(app, raise_server_exceptions=False), calls


def test_scene_plate_status_anonymous_401(monkeypatch):
    """未认证 → 401，不触达生成任务查询与 service"""
    client, calls = _scene_plate_client(monkeypatch)
    resp = client.get('/api/storyboard/scene/11/scene-plate/status?project_id=33')
    assert resp.status_code == 401
    assert calls['service'] == 0


def test_scene_plate_status_own_tool_200(monkeypatch):
    """好人对照：本人任务正常轮询 200"""
    client, calls = _scene_plate_client(monkeypatch, tool_user_id=7)
    resp = client.get(
        '/api/storyboard/scene/11/scene-plate/status?project_id=33',
        headers=_auth(user_id=7),
    )
    assert resp.status_code == 200
    assert resp.json()['status'] == 'pending'
    assert calls['service'] == 1


def test_scene_plate_status_foreign_tool_403(monkeypatch):
    """独立空间他人任务 → 403，service（下载/手性/重提交/写库）未执行"""
    client, calls = _scene_plate_client(monkeypatch, tool_user_id=2, isolated=True)
    resp = client.get(
        '/api/storyboard/scene/11/scene-plate/status?project_id=33',
        headers=_auth(user_id=7),
    )
    assert resp.status_code == 403
    assert calls['service'] == 0


def test_scene_plate_status_tool_not_found_404(monkeypatch):
    """生成任务不存在 → 404，service 未执行"""
    client, calls = _scene_plate_client(monkeypatch, tool_exists=False)
    resp = client.get(
        '/api/storyboard/scene/11/scene-plate/status?project_id=33',
        headers=_auth(user_id=7),
    )
    assert resp.status_code == 404
    assert calls['service'] == 0


def test_scene_plate_status_shared_space_foreign_tool_200(monkeypatch):
    """共享空间沿用既有协作语义：他人任务 VIEW/EDIT 放行 200"""
    client, calls = _scene_plate_client(monkeypatch, tool_user_id=2, isolated=False)
    resp = client.get(
        '/api/storyboard/scene/11/scene-plate/status?project_id=33',
        headers=_auth(user_id=7),
    )
    assert resp.status_code == 200
    assert calls['service'] == 1


# ==================== get-status：普通 ai_tools 分支属主校验 ====================

class _TaskRecord:
    def __init__(self, user_id, status=AI_TOOL_STATUS_COMPLETED):
        self.id = 1
        self.user_id = user_id
        self.status = status
        self.message = None
        self.create_time = None
        self.media_mapping_id = None
        self.result_url = '/upload/result.png'

    def to_dict(self):
        return {}


def _get_status_client(monkeypatch, records=None, isolated=True):
    """records: {project_id(str): _TaskRecord}；返回 (client, cdn_calls)"""
    _token(monkeypatch, token_user_id=7)
    _space(monkeypatch, isolated)
    records = records or {}
    monkeypatch.setattr(
        AIToolsModel, 'get_by_id',
        staticmethod(lambda record_id: records.get(str(record_id))),
    )
    cdn_calls = {'count': 0}

    def _cdn(media_mapping_id, result_url):
        cdn_calls['count'] += 1
        return '/cdn/ok.png', CDNStatus.READY

    monkeypatch.setattr(CDNUtil, 'get_media_url', staticmethod(_cdn))
    app = FastAPI()
    app.get('/api/get-status/{ai_tool_id}')(server.get_status)
    return TestClient(app, raise_server_exceptions=False), cdn_calls


def test_get_status_anonymous_401(monkeypatch):
    client, _ = _get_status_client(monkeypatch, records={'100': _TaskRecord(7)})
    resp = client.get('/api/get-status/100')
    assert resp.status_code == 401


def test_get_status_own_task_200(monkeypatch):
    """好人对照：本人已完成任务 200，返回 CDN 结果地址"""
    client, cdn_calls = _get_status_client(monkeypatch, records={'100': _TaskRecord(7)})
    resp = client.get('/api/get-status/100', headers=_auth(user_id=7))
    assert resp.status_code == 200
    task = resp.json()['tasks'][0]
    assert task['status'] == 'SUCCESS'
    assert task['results'][0]['file_url'] == '/cdn/ok.png'
    assert cdn_calls['count'] == 1


def test_get_status_foreign_task_403(monkeypatch):
    """独立空间他人任务 → 403，CDN/结果地址读取未执行"""
    client, cdn_calls = _get_status_client(
        monkeypatch, records={'100': _TaskRecord(2)}, isolated=True)
    resp = client.get('/api/get-status/100', headers=_auth(user_id=7))
    assert resp.status_code == 403
    assert cdn_calls['count'] == 0


def test_get_status_shared_space_foreign_task_200(monkeypatch):
    """共享空间沿用既有协作语义：他人任务 VIEW 放行 200"""
    client, _ = _get_status_client(
        monkeypatch, records={'100': _TaskRecord(2)}, isolated=False)
    resp = client.get('/api/get-status/100', headers=_auth(user_id=7))
    assert resp.status_code == 200
    assert resp.json()['tasks'][0]['status'] == 'SUCCESS'


def test_get_status_batch_any_foreign_403(monkeypatch):
    """批量逗号分隔：任一任务越权整体 403"""
    client, _ = _get_status_client(monkeypatch, records={
        '100': _TaskRecord(7, status=AI_TOOL_STATUS_PROCESSING),
        '200': _TaskRecord(2, status=AI_TOOL_STATUS_PROCESSING),
    })
    resp = client.get('/api/get-status/100,200', headers=_auth(user_id=7))
    assert resp.status_code == 403


def test_get_status_not_found_contract_kept(monkeypatch):
    """不存在任务保持原 NOT_FOUND 契约（200 + NOT_FOUND，不抛 404）"""
    client, _ = _get_status_client(monkeypatch, records={})
    resp = client.get('/api/get-status/999', headers=_auth(user_id=7))
    assert resp.status_code == 200
    task = resp.json()['tasks'][0]
    assert task['project_id'] == '999'
    assert task['status'] == 'NOT_FOUND'


# ==================== get-status：compose_ 分支属主校验 ====================

class _ComposeJob:
    def __init__(self, user_id, status=ComposeJobStatus.COMPLETED):
        self.id = 5
        self.user_id = user_id
        self.status = status
        self.message = None
        self.create_at = None
        self.media_mapping_id = None
        self.result_url = '/upload/compose.mp4'


def _compose_client(monkeypatch, job=None, isolated=True):
    _token(monkeypatch, token_user_id=7)
    _space(monkeypatch, isolated)
    monkeypatch.setattr(
        ComposeJobModel, 'get_by_id', staticmethod(lambda compose_id: job))
    cdn_calls = {'count': 0}

    def _cdn(media_mapping_id, result_url):
        cdn_calls['count'] += 1
        return '/cdn/compose.mp4', CDNStatus.READY

    monkeypatch.setattr(CDNUtil, 'get_media_url', staticmethod(_cdn))
    app = FastAPI()
    app.get('/api/get-status/{ai_tool_id}')(server.get_status)
    return TestClient(app, raise_server_exceptions=False), cdn_calls


def test_compose_status_own_200(monkeypatch):
    """好人对照：本人拼接单 200，返回成片地址"""
    client, cdn_calls = _compose_client(monkeypatch, job=_ComposeJob(7))
    resp = client.get('/api/get-status/compose_5', headers=_auth(user_id=7))
    assert resp.status_code == 200
    task = resp.json()['tasks'][0]
    assert task['status'] == 'SUCCESS'
    assert task['results'][0]['file_url'] == '/cdn/compose.mp4'
    assert cdn_calls['count'] == 1


def test_compose_status_foreign_403(monkeypatch):
    """独立空间他人拼接单 → 403，成片地址/CDN 读取未执行"""
    client, cdn_calls = _compose_client(monkeypatch, job=_ComposeJob(2), isolated=True)
    resp = client.get('/api/get-status/compose_5', headers=_auth(user_id=7))
    assert resp.status_code == 403
    assert cdn_calls['count'] == 0


def test_compose_status_shared_space_foreign_200(monkeypatch):
    """共享空间沿用既有协作语义：他人拼接单 VIEW 放行 200"""
    client, _ = _compose_client(monkeypatch, job=_ComposeJob(2), isolated=False)
    resp = client.get('/api/get-status/compose_5', headers=_auth(user_id=7))
    assert resp.status_code == 200
    assert resp.json()['tasks'][0]['status'] == 'SUCCESS'


def test_compose_status_not_found_contract_kept(monkeypatch):
    """拼接单不存在保持原 NOT_FOUND 契约（200 + NOT_FOUND）"""
    client, _ = _compose_client(monkeypatch, job=None)
    resp = client.get('/api/get-status/compose_5', headers=_auth(user_id=7))
    assert resp.status_code == 200
    task = resp.json()['tasks'][0]
    assert task['project_id'] == 'compose_5'
    assert task['status'] == 'NOT_FOUND'
