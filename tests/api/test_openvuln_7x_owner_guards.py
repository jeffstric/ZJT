"""安全审计 7.x 分修复：跨租户越权端点属主断言与鉴权测试。

统一样板（同 tests/api/test_openvuln_cvss8_owner_guards.py）：
monkeypatch token 解析 + 模型静态方法，把路由函数挂到独立 FastAPI app，
TestClient 验证伪造身份/匿名/跨租户请求一律 401/403/404，不再触达数据层。
"""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import server
from api import script_writer
from model.user_tokens import UserTokensModel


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


# ==================== S2-A1-H1：X-User-Id 一致性门控必须读 scope path ====================

class _FakeUrl:
    def __init__(self, path):
        self.path = path
        self.port = 9003


class _FakeRequest:
    """模拟 Host 毒化：scope['path'] 是路由真实路径，url.path 被恶意 Host 污染。"""

    def __init__(self, scope_path, url_path, headers=None, cookies=None):
        self.scope = {'path': scope_path}
        self.headers = headers or {}
        self.cookies = cookies or {}
        self._url = _FakeUrl(url_path)

    @property
    def url(self):
        return self._url


def test_consistency_gate_uses_scope_path_not_poisoned_url():
    """Host 毒化（url.path=/x/api/... 但真实路径 /api/...）时不得跳过校验。

    修复前：门控读 request.url.path（被恶意 Host 头污染为非 /api/ 前缀），
    携带 X-User-Id 的匿名请求静默绕过一致性校验；修复后读 scope['path']
    （与路由一致），无 token 一律 401。
    """
    from utils.resource_access import enforce_x_user_id_consistency
    import asyncio

    poisoned = _FakeRequest(
        scope_path='/api/scripts',
        url_path='/x/api/scripts',
        headers={'x-user-id': '7'},
    )
    result = asyncio.run(
        enforce_x_user_id_consistency(poisoned)
    )
    assert result is not None and result.status_code == 401


def test_consistency_gate_passes_without_header():
    """不携带 X-User-Id 头的请求保持放行（端点自行鉴权，语义不变）。"""
    from utils.resource_access import enforce_x_user_id_consistency
    import asyncio

    req = _FakeRequest(scope_path='/api/scripts', url_path='/api/scripts')
    result = asyncio.run(
        enforce_x_user_id_consistency(req)
    )
    assert result is None


def test_consistency_gate_non_api_path_untouched():
    """非 /api/ 路径仍放行（401/403 双语义不变，仅路径来源修正）。"""
    from utils.resource_access import enforce_x_user_id_consistency
    import asyncio

    req = _FakeRequest(
        scope_path='/index.html',
        url_path='/index.html',
        headers={'x-user-id': '7'},
    )
    result = asyncio.run(
        enforce_x_user_id_consistency(req)
    )
    assert result is None


# ==================== S2-A1-H3：asset-list GET 家族身份以 token 为准 ====================

def _asset_list_client(monkeypatch):
    _token(monkeypatch, token_user_id=7)
    monkeypatch.setattr(
        'server._ensure_world_access',
        lambda world_id, user_id, action: None,
    )
    monkeypatch.setattr(
        'server.ScriptModel.list_by_world',
        staticmethod(lambda world_id, **kwargs: {'data': [], 'total': 0}),
    )
    monkeypatch.setattr(
        'server.CharacterModel.list_by_world',
        staticmethod(lambda world_id, **kwargs: {'data': [], 'total': 0}),
    )
    app = FastAPI()
    app.get('/api/scripts')(server.get_scripts)
    app.get('/api/characters')(server.get_characters)
    return TestClient(app, raise_server_exceptions=False)


def test_get_scripts_forged_x_user_id_401(monkeypatch):
    """伪造 X-User-Id（与 token 属主不一致）→ 401，不再返回他人剧本列表"""
    client = _asset_list_client(monkeypatch)
    resp = client.get('/api/scripts?world_id=42', headers=_auth(user_id=9))
    assert resp.status_code == 401


def test_get_scripts_no_token_401(monkeypatch):
    client = _asset_list_client(monkeypatch)
    resp = client.get('/api/scripts?world_id=42', headers={'X-User-Id': '9'})
    assert resp.status_code == 401


def test_get_scripts_own_identity_200(monkeypatch):
    """好人对照：本人身份正常读取 200"""
    client = _asset_list_client(monkeypatch)
    resp = client.get('/api/scripts?world_id=42', headers=_auth(user_id=7))
    assert resp.status_code == 200


def test_get_characters_forged_x_user_id_401(monkeypatch):
    client = _asset_list_client(monkeypatch)
    resp = client.get('/api/characters?world_id=42', headers=_auth(user_id=9))
    assert resp.status_code == 401


def test_get_characters_own_identity_200(monkeypatch):
    client = _asset_list_client(monkeypatch)
    resp = client.get('/api/characters?world_id=42', headers=_auth(user_id=7))
    assert resp.status_code == 200


def test_get_characters_foreign_world_404(monkeypatch):
    """无 gate 的列表端点补世界属主校验：他人世界 → 404"""
    _token(monkeypatch, token_user_id=7)

    def _deny(world_id, user_id, action):
        raise HTTPException(status_code=404, detail='世界不存在')

    monkeypatch.setattr('server._ensure_world_access', _deny)
    app = FastAPI()
    app.get('/api/characters')(server.get_characters)
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get('/api/characters?world_id=42', headers=_auth(user_id=7))
    assert resp.status_code == 404


# ==================== A9-H3：character/search 鉴权 + 属主校验 ====================

def _search_client(monkeypatch, world_denied=False):
    _token(monkeypatch, token_user_id=7)
    if world_denied:
        def _deny(world_id, user_id, action):
            raise HTTPException(status_code=404, detail='世界不存在')
        monkeypatch.setattr('server._ensure_world_access', _deny)
    else:
        monkeypatch.setattr(
            'server._ensure_world_access', lambda world_id, user_id, action: None)
    monkeypatch.setattr(
        'server.CharacterModel.list_by_world',
        staticmethod(
            lambda world_id, page, page_size, keyword: {
                'data': [{'name': keyword, 'sora_character': 'card_1', 'user_id': 7}]
            }
        ),
    )
    app = FastAPI()
    app.get('/api/character/search')(server.search_character)
    return TestClient(app, raise_server_exceptions=False)


def test_character_search_anonymous_401(monkeypatch):
    """匿名（无 token）→ 401，不再匿名读任意世界角色卡"""
    client = _search_client(monkeypatch)
    resp = client.get('/api/character/search?user_id=1&world_id=7&name=%E5%B0%8F%E7%BE%8E')
    assert resp.status_code == 401


def test_character_search_foreign_world_404(monkeypatch):
    client = _search_client(monkeypatch, world_denied=True)
    resp = client.get(
        '/api/character/search?user_id=1&world_id=7&name=x',
        headers=_auth(),
    )
    assert resp.status_code == 404


def test_character_search_own_world_200(monkeypatch):
    """好人对照：登录用户查自己世界的角色 200（前端 headerless fetch 依赖 cookie
    翻译中间件，此处直接带 Bearer 等价验证）"""
    client = _search_client(monkeypatch)
    resp = client.get(
        '/api/character/search?user_id=1&world_id=7&name=%E5%B0%8F%E7%BE%8E',
        headers=_auth(),
    )
    assert resp.status_code == 200
    assert resp.json()['sora_character'] == 'card_1'


# ==================== A9-H2：资产 create 家族世界属主校验 ====================

def _create_character_client(monkeypatch, world_denied=False):
    _token(monkeypatch, token_user_id=7)
    if world_denied:
        def _deny(world_id, user_id, action):
            raise HTTPException(status_code=404, detail='世界不存在')
        monkeypatch.setattr('server._ensure_world_access', _deny)
    else:
        monkeypatch.setattr(
            'server._ensure_world_access', lambda world_id, user_id, action: None)

    class _Char:
        id = 1
        world_id = 42
        name = 'n'

        def to_dict(self):
            return {'id': 1}

    monkeypatch.setattr(
        'server.CharacterModel.create',
        staticmethod(lambda **kwargs: 1),
    )
    monkeypatch.setattr(
        'server.CharacterModel.get_by_id',
        staticmethod(lambda character_id: _Char()),
    )
    app = FastAPI()
    app.post('/api/characters')(server.create_character)
    return TestClient(app, raise_server_exceptions=False)


def test_create_character_foreign_world_404(monkeypatch):
    """跨租户向他人世界注入角色 → 404（世界不存在/无权）"""
    client = _create_character_client(monkeypatch, world_denied=True)
    resp = client.post(
        '/api/characters',
        headers=_auth(user_id=7),
        data={'world_id': '42', 'name': '注入角色'},
    )
    assert resp.status_code == 404


def test_create_character_own_world_200(monkeypatch):
    """好人对照：本人世界正常创建 200"""
    client = _create_character_client(monkeypatch)
    resp = client.post(
        '/api/characters',
        headers=_auth(user_id=7),
        data={'world_id': '42', 'name': '正常角色'},
    )
    assert resp.status_code == 200
    assert resp.json()['code'] == 0


# ==================== A6-H3：runninghub-status 属主断言 ====================

class _TaskRecord:
    def __init__(self, user_id):
        self.id = 1
        self.user_id = user_id
        self.status = 1


def _rh_client(monkeypatch, record_user_id=2):
    _token(monkeypatch, token_user_id=7)
    monkeypatch.setattr(
        'server.AIToolsModel.get_by_project_id',
        staticmethod(lambda project_id: _TaskRecord(record_user_id)),
    )

    def _boom(*args, **kwargs):
        raise AssertionError('vendor client must not be reached for foreign task')

    monkeypatch.setattr('server.RunningHubClient', _boom)
    app = FastAPI()
    app.get('/api/runninghub-status/{project_id}')(server.runninghub_status)
    return TestClient(app, raise_server_exceptions=False)


def test_runninghub_status_foreign_project_404(monkeypatch):
    """他人供应商任务号 → 404，且绝不触发 vendor 查询/状态机写入"""
    client = _rh_client(monkeypatch, record_user_id=2)
    resp = client.get('/api/runninghub-status/1900000000000000000', headers=_auth())
    assert resp.status_code == 404


def test_runninghub_status_own_project_passes_gate(monkeypatch):
    """好人对照：本人任务通过属主断言（此后才进入 vendor 分支）"""
    _token(monkeypatch, token_user_id=7)
    monkeypatch.setattr(
        'server.AIToolsModel.get_by_project_id',
        staticmethod(lambda project_id: _TaskRecord(7)),
    )

    class _Client:
        def __init__(self):
            pass

        def check_status(self, project_id):
            raise HTTPException(status_code=502, detail='vendor unreachable')

    monkeypatch.setattr('server.RunningHubClient', _Client)
    app = FastAPI()
    app.get('/api/runninghub-status/{project_id}')(server.runninghub_status)
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get('/api/runninghub-status/1900000000000000001', headers=_auth())
    # 通过属主断言后进入 vendor 分支（此处 mock vendor 不可达 → 502），
    # 证明门控放行的是本人任务
    assert resp.status_code == 502


# ==================== A4-H3：免计量 LLM 管道 ====================

def test_reduce_violation_anonymous_401(monkeypatch):
    """匿名调用免费 LLM 改写 → 401（须登录）"""
    from server import reduce_violation
    app = FastAPI()
    app.post('/api/reduce-violation')(reduce_violation)
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.post('/api/reduce-violation', json={'prompt': 'hello'})
    assert resp.status_code == 401


def test_parse_script_forged_vendor_400(monkeypatch):
    """伪造无计费配置的 vendor_id → 400（token_log 计价为 0 的白嫖通道封死）"""
    from server import parse_script
    _token(monkeypatch, token_user_id=7)

    async def _power_ok(**kwargs):
        return True, '', {'computing_power': 100}

    monkeypatch.setattr('server.async_make_perseids_request', _power_ok)
    from model.model import ModelModel
    from model.vendor_model import VendorModelModel
    monkeypatch.setattr(
        ModelModel, "get_by_name",
        lambda name: SimpleNamespace(id=45, model_name=name, enabled=1),
    )
    monkeypatch.setattr(
        VendorModelModel,
        'get_by_vendor_model_for_billing',
        staticmethod(lambda vendor_id, model_id, raw, time_period='normal': None),
    )
    app = FastAPI()
    app.post('/api/parse-script')(parse_script)
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.post(
        '/api/parse-script',
        headers=_auth(user_id=7),
        json={'script_content': '一二三四五六七八九十甲乙丙丁戊己庚辛壬癸子丑寅卯',
              'vendor_id': 999},
    )
    assert resp.status_code == 400
    assert '计费配置' in resp.json()['message']


def test_rewrite_with_llm_billing_ids_resolved_server_side(monkeypatch):
    """计费 ID 必须服务端从实际模型解析，不信任请求体回传值"""
    import asyncio
    import server as server_mod
    from config.constant import LLMModel

    class _Row:
        id = 11

    class _Choice:
        class message:
            content = 'rewritten'

    class _Response:
        choices = [_Choice()]

    captured = {}

    class _Client:
        def call_api(self, **kwargs):
            captured.update(kwargs)
            return _Response()

    monkeypatch.setattr(
        'llm.llm_client_factory.get_llm_client',
        lambda model, vendor_id=None: _Client(),
    )
    monkeypatch.setattr(
        'llm.llm_client_factory.is_llm_client_configured', lambda client: True)
    from model.model import ModelModel
    from model.vendor_model import VendorModelModel
    monkeypatch.setattr(
        ModelModel, 'get_by_name', staticmethod(lambda name: _Row()))
    monkeypatch.setattr(
        VendorModelModel, 'get_vendor_id_by_model_id',
        staticmethod(lambda model_id: 4),
    )

    class _Req:
        model = 'deepseek-v4-flash'
        vendor_id = 999   # 伪造
        model_id = 888    # 伪造

    result = asyncio.run(
        server_mod._rewrite_with_llm([{'role': 'user', 'content': 'x'}], _Req(), 'tok')
    )
    assert result == 'rewritten'
    # 计费 ID 以服务端解析为准（model 行 id=11 / vendor 4），伪造值被替换
    assert captured['model_id'] == 11
    assert captured['vendor_id'] == 4


# ==================== A1-H6：模型偏好端点鉴权 + 属主断言 ====================

def _pref_client(monkeypatch, session_owner=7):
    _token(monkeypatch, token_user_id=7)
    monkeypatch.setattr(
        script_writer, '_get_text_to_image_models_from_config',
        lambda: {5: {'name': 'm5', 'computing_power': 1}},
    )
    monkeypatch.setattr(
        script_writer, 'set_text_to_image_model_id',
        lambda user_id, world_id, task_id: True,
    )
    monkeypatch.setattr(
        script_writer, '_sync_image_model_to_media_pref_world_default',
        lambda user_id, world_id, task_id: None,
    )

    class _Session:
        user_id = session_owner
        world_id = '1'

    monkeypatch.setattr(
        'model.chat_sessions.ChatSessionsModel.get_by_session_id',
        staticmethod(lambda session_id: _Session() if session_id == 's-1' else None),
    )
    monkeypatch.setattr(
        'model.chat_sessions.ChatSessionsModel.update_model',
        staticmethod(lambda **kwargs: 1),
    )
    app = FastAPI()
    app.post('/api/text-to-image-model')(script_writer.set_text_to_image_model)
    return TestClient(app, raise_server_exceptions=False)


def test_set_image_model_anonymous_401(monkeypatch):
    client = _pref_client(monkeypatch)
    resp = client.post('/api/text-to-image-model', json={
        'user_id': '7', 'world_id': '1', 'task_id': 5})
    assert resp.status_code == 401


def test_set_image_model_forged_user_403(monkeypatch):
    """body 伪造他人 user_id → 403，不再匿名改他人模型偏好"""
    client = _pref_client(monkeypatch)
    resp = client.post('/api/text-to-image-model', headers=_auth(), json={
        'user_id': '8', 'world_id': '1', 'task_id': 5})
    assert resp.status_code == 403


def test_set_image_model_foreign_session_404(monkeypatch):
    """scope=session 且会话属于他人 → 404"""
    client = _pref_client(monkeypatch, session_owner=2)
    resp = client.post('/api/text-to-image-model', headers=_auth(), json={
        'user_id': '7', 'world_id': '1', 'task_id': 5,
        'scope': 'session', 'session_id': 's-1'})
    assert resp.status_code == 404


def test_set_image_model_own_ok(monkeypatch):
    """好人对照：本人 + 本人会话正常设置 200"""
    client = _pref_client(monkeypatch, session_owner=7)
    resp = client.post('/api/text-to-image-model', headers=_auth(), json={
        'user_id': '7', 'world_id': '1', 'task_id': 5,
        'scope': 'session', 'session_id': 's-1'})
    assert resp.status_code == 200
    assert resp.json()['success'] is True


def test_put_world_default_llm_forged_user_403(monkeypatch):
    _token(monkeypatch, token_user_id=7)
    app = FastAPI()
    app.put('/api/world-defaults/llm')(script_writer.put_world_default_llm)
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.put('/api/world-defaults/llm', headers=_auth(), json={
        'user_id': '8', 'world_id': '1', 'model': 'broken-model'})
    assert resp.status_code == 403


def test_put_world_default_llm_own_ok(monkeypatch):
    _token(monkeypatch, token_user_id=7)
    monkeypatch.setattr(
        script_writer, 'set_default_llm_model',
        lambda user_id, world_id, payload: {'model': payload['model']},
    )
    app = FastAPI()
    app.put('/api/world-defaults/llm')(script_writer.put_world_default_llm)
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.put('/api/world-defaults/llm', headers=_auth(), json={
        'user_id': '7', 'world_id': '1', 'model': 'deepseek-v4-flash'})
    assert resp.status_code == 200
    assert resp.json()['success'] is True


def test_set_video_model_forged_user_403(monkeypatch):
    _token(monkeypatch, token_user_id=7)

    class _Cfg:
        id = 3
        name = 'v3'
        category = 'text_to_video'
        categories = None

    from config.unified_config import UnifiedConfigRegistry
    monkeypatch.setattr(
        UnifiedConfigRegistry, 'get_by_id', staticmethod(lambda task_id: _Cfg()))
    app = FastAPI()
    app.post('/api/video-model')(script_writer.set_video_model)
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.post('/api/video-model', headers=_auth(), json={
        'user_id': '8', 'world_id': '1', 'task_id': 3})
    assert resp.status_code == 403


# ==================== A1-H2：staging 写家族属主校验 ====================

def _staging_client(monkeypatch, tmp_path, world_owner=7, isolated=True):
    _token(monkeypatch, token_user_id=7)
    from config.constant import Edition
    monkeypatch.setattr(Edition, 'is_space_isolated', staticmethod(lambda: isolated))

    class _World:
        user_id = world_owner

    from model.world import WorldModel
    monkeypatch.setattr(
        WorldModel, 'get_by_id', staticmethod(lambda world_id: _World()))
    # staging 树指向临时目录，避免污染真实文件树
    monkeypatch.setattr(
        script_writer.file_manager, '_get_user_world_path',
        lambda user_id, world_id: tmp_path / str(user_id) / str(world_id),
    )
    app = FastAPI()
    app.post('/api/world-files/{filename}')(script_writer.save_world_file)
    app.post('/api/characters-files/{character_name}')(script_writer.save_character)
    return TestClient(app, raise_server_exceptions=False)


def test_save_world_file_forged_user_403(monkeypatch, tmp_path):
    """staging 写请求伪造他人 user_id → 403"""
    client = _staging_client(monkeypatch, tmp_path)
    resp = client.post(
        '/api/world-files/world_1.json?user_id=8&world_id=1',
        headers=_auth(),
        json={'content': '{"name": "w"}'},
    )
    assert resp.status_code == 403


def test_save_world_file_foreign_world_404(monkeypatch, tmp_path):
    """隔离空间下向他人 world_id 写 staging → 404（防枚举）"""
    client = _staging_client(monkeypatch, tmp_path, world_owner=2, isolated=True)
    resp = client.post(
        '/api/world-files/world_1.json?user_id=7&world_id=1',
        headers=_auth(),
        json={'content': '{"name": "w"}'},
    )
    assert resp.status_code == 404


def test_save_world_file_own_ok(monkeypatch, tmp_path):
    """好人对照：本人 + 本人世界正常保存 200 且落盘"""
    client = _staging_client(monkeypatch, tmp_path, world_owner=7, isolated=True)
    resp = client.post(
        '/api/world-files/world_1.json?user_id=7&world_id=1',
        headers=_auth(),
        json={'content': '{"name": "w"}'},
    )
    assert resp.status_code == 200
    assert resp.json()['success'] is True
    saved = tmp_path / '7' / '1' / 'worlds' / 'world_1.json'
    assert saved.exists()


def test_save_character_forged_user_403(monkeypatch, tmp_path):
    client = _staging_client(monkeypatch, tmp_path, isolated=False)
    resp = client.post(
        '/api/characters-files/主角',
        headers=_auth(),
        json={'user_id': '8', 'world_id': '1', 'content': '{"name": "主角"}'},
    )
    assert resp.status_code == 403


def test_save_character_own_ok(monkeypatch, tmp_path):
    """好人对照：共享空间本人正常保存（与既有协作语义一致）"""
    client = _staging_client(monkeypatch, tmp_path, isolated=False)
    resp = client.post(
        '/api/characters-files/主角',
        headers=_auth(),
        json={'user_id': '7', 'world_id': '1', 'content': '{"name": "主角"}'},
    )
    assert resp.status_code == 200
    assert resp.json()['success'] is True


# ==================== marketing-publications/my 身份以 token 为准 ====================

def test_marketing_my_forged_header_401(monkeypatch):
    from api.marketing_publications import list_my_marketing_publications
    _token(monkeypatch, token_user_id=7)
    from model.marketing_publications import MarketingPublicationModel
    monkeypatch.setattr(
        MarketingPublicationModel, 'list_by_owner',
        staticmethod(lambda owner_user_id, page, page_size: {'data': []}),
    )
    app = FastAPI()
    app.get('/api/marketing-publications/my')(list_my_marketing_publications)
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get(
        '/api/marketing-publications/my?page=1&page_size=20',
        headers={'X-User-Id': '9', 'Authorization': 'Bearer valid-token'},
    )
    assert resp.status_code == 401


def test_marketing_my_own_ok(monkeypatch):
    from api.marketing_publications import list_my_marketing_publications
    _token(monkeypatch, token_user_id=7)
    from model.marketing_publications import MarketingPublicationModel
    monkeypatch.setattr(
        MarketingPublicationModel, 'list_by_owner',
        staticmethod(lambda owner_user_id, page, page_size: {'data': []}),
    )
    app = FastAPI()
    app.get('/api/marketing-publications/my')(list_my_marketing_publications)
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get(
        '/api/marketing-publications/my?page=1&page_size=20',
        headers={'X-User-Id': '7', 'Authorization': 'Bearer valid-token'},
    )
    assert resp.status_code == 200


def test_parse_script_uses_registered_default_model_for_billing(monkeypatch):
    from model.model import ModelModel
    from model.vendor_model import VendorModelModel

    _token(monkeypatch, token_user_id=7)
    registered = SimpleNamespace(id=45, model_name="deepseek-v4-flash", enabled=1)
    monkeypatch.setattr(ModelModel, "get_by_name", lambda name: registered)
    monkeypatch.setattr(VendorModelModel, "get_vendor_id_by_model_id", lambda model_id: 8)
    monkeypatch.setattr(
        VendorModelModel, "get_by_vendor_model_for_billing",
        lambda vendor_id, model_id, raw: (vendor_id, model_id) == (8, 45),
    )
    queued = {}

    async def power_ok(**kwargs):
        return True, '', {'computing_power': 100}

    async def create_task(**kwargs):
        queued.update(kwargs["request_config"])
        return 12, True

    monkeypatch.setattr(server, "async_make_perseids_request", power_ok)
    monkeypatch.setattr(server, "create_split_task", create_task)
    app = FastAPI()
    app.post('/api/parse-script')(server.parse_script)
    response = TestClient(app).post(
        '/api/parse-script',
        headers=_auth(user_id=7),
        json={"script_content": "一段待拆分的剧本。"},
    )
    assert response.status_code == 202
    assert (queued["model"], queued["vendor_id"], queued["model_id"]) == (
        registered.model_name, 8, 45,
    )



def test_community_can_enable_world_isolation(monkeypatch):
    from config.constant import Action, Edition
    from model.world import WorldModel
    from utils.resource_access import ensure_world_access

    monkeypatch.setattr(Edition, "is_community", staticmethod(lambda: True))
    monkeypatch.setattr(
        WorldModel, "get_by_id", lambda world_id: SimpleNamespace(user_id=7),
    )
    monkeypatch.setattr("config.config_util.get_config_value", lambda *key, default: default)
    assert ensure_world_access(1, 8, Action.VIEW).user_id == 7
    monkeypatch.setattr("config.config_util.get_config_value", lambda *key, default: False)
    assert ensure_world_access(1, 7, Action.VIEW).user_id == 7
    with pytest.raises(HTTPException) as exc:
        ensure_world_access(1, 8, Action.VIEW)
    assert exc.value.status_code == 403
