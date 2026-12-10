"""门面 _delegate 裸抛 vs 调用方假设 fail-open 的回归测试（2026-12-09 审查）。

背景：3D 商业实现迁 enterprise 包后，主仓门面 ``_delegate()`` 在未注册
Provider 时同步抛 ``StoryboardEnterpriseFeatureRequired``（许可证失效时
``LicenseAccessDenied``），而多处「尽力增强」型调用点按 fail-open 语义
直接调用——异常穿透打挂宿主接口/对账循环，或把社区版公共判定层（越轴
诊断）一起带走。本文件固化各修复点的降级行为。
"""
import pytest

import services.storyboard_spatial.provider as spatial_provider_module


@pytest.fixture
def no_provider(monkeypatch):
    """社区版：门面未注册商业 Provider。"""
    monkeypatch.setattr(spatial_provider_module, "_provider", None)


class _LicensedOutProvider:
    """商业部署但许可证失效：Provider 已注册、available=False。"""

    available = False


@pytest.fixture
def licensed_out_provider(monkeypatch):
    monkeypatch.setattr(spatial_provider_module, "_provider", _LicensedOutProvider())


class _LicensedProvider:
    """许可证正常：available=True（真实实现中是动态属性）。"""

    available = True


def _code_preview(scene_id=1, code=None):
    return {
        'scene_id': scene_id,
        'perspective': 'medium',
        'character_desc': '张三、李四',
        'scene_desc': '【【张三】】与【【李四】】对峙',
        'three_scene': {
            'kind': 'three_code',
            'code': code or "makeActor('张三', -1, 0, {facing: 90});\nsetCamera(0, 1.6, -4, 0, 1.3, 0, 45);",
            'diagnostics': [],
        },
        'diagnostic_summary': {'errors': 0, 'warnings': 0},
    }


# ---------------------------------------------------------------------------
# M2：预览读侧修复链——商业修复跳过，公共越轴诊断照常
# ---------------------------------------------------------------------------

class TestPreviewFramingChainDegrade:

    def _run(self, monkeypatch):
        import api.storyboard as sb_api
        calls = {'repair': 0, 'framing': 0, 'axis': 0}

        def _fake_repair(items, **kwargs):
            calls['repair'] += 1
            return [{'changed': False, 'code': item['code'], 'diagnostics': []}
                    for item in items]

        def _fake_framing(items, **kwargs):
            calls['framing'] += 1
            return [{'diagnostics': []} for _ in items]

        def _fake_axis(items, **kwargs):
            calls['axis'] += 1
            return [{'diagnostics': []} for _ in items]

        monkeypatch.setattr(sb_api, 'repair_code_sequence', _fake_repair)
        monkeypatch.setattr(sb_api, 'repair_framing_sequence', _fake_framing)
        monkeypatch.setattr(sb_api, 'detect_axis_crossings', _fake_axis)

        previews = [_code_preview(1), _code_preview(2)]
        sb_api._repair_preview_framing_chain(previews, '16:9')
        return calls

    def test_community_skips_commercial_repair_but_runs_axis(self, no_provider, monkeypatch):
        """社区版：商业修复不调用（裸抛会打断链），越轴诊断照常执行。"""
        calls = self._run(monkeypatch)
        assert calls['repair'] == 0
        assert calls['framing'] == 0
        assert calls['axis'] >= 1

    def test_licensed_out_degrades_the_same_way(self, licensed_out_provider, monkeypatch):
        """许可证失效：与社区版同款降级（is_available 与能力位同源）。"""
        calls = self._run(monkeypatch)
        assert calls['repair'] == 0
        assert calls['framing'] == 0
        assert calls['axis'] >= 1

    def test_licensed_runs_full_chain(self, monkeypatch):
        """许可证正常：修复链与越轴诊断都执行（回归保护）。"""
        monkeypatch.setattr(spatial_provider_module, "_provider", _LicensedProvider())
        calls = self._run(monkeypatch)
        assert calls['repair'] >= 1
        assert calls['framing'] >= 1
        assert calls['axis'] >= 1


# ---------------------------------------------------------------------------
# M4：故事板→画布转换的景别守卫——能力不可用按未修复代码原样转换
# ---------------------------------------------------------------------------

class TestConversionFramingDegrade:

    def _scenes(self):
        return [{
            'id': 1,
            'prompt_json': {'three_scene_code': 'setCamera(0, 1.6, -4, 0, 1.3, 0, 45);'},
        }]

    def test_community_converts_without_repair(self, no_provider):
        from api.storyboard_conversion import _repair_scene_three_framing
        scenes = self._scenes()
        assert _repair_scene_three_framing(scenes, '16:9') == 0
        # 代码原样保留（按未修复代码转换）
        assert 'setCamera' in scenes[0]['prompt_json']['three_scene_code']

    def test_licensed_out_same_degrade(self, licensed_out_provider):
        from api.storyboard_conversion import _repair_scene_three_framing
        assert _repair_scene_three_framing(self._scenes(), '16:9') == 0


# ---------------------------------------------------------------------------
# 世界重守卫：能力不可用返回零统计，不逐故事板抛 enterprise_only
# ---------------------------------------------------------------------------

class TestReguardDegrade:

    def test_community_returns_zero_stats_without_db(self, no_provider, monkeypatch):
        import api.storyboard as sb_api

        def _unexpected(*args, **kwargs):
            raise AssertionError("能力不可用不应触达 DB 查询")

        monkeypatch.setattr(
            sb_api.StoryboardSceneModel,
            'list_storyboard_ids_by_location', _unexpected)
        assert sb_api.reguard_storyboards_for_location_world(1) == {
            'storyboards': 0, 'scenes': 0, 'written': 0}

    def test_licensed_out_same_degrade(self, licensed_out_provider, monkeypatch):
        import api.storyboard as sb_api
        monkeypatch.setattr(
            sb_api.StoryboardSceneModel,
            'list_storyboard_ids_by_location',
            lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应触达 DB")))
        assert sb_api.reguard_storyboards_for_location_world(1) == {
            'storyboards': 0, 'scenes': 0, 'written': 0}


# ---------------------------------------------------------------------------
# M1：批次对账完成挂点——审查派发 fail-open，不打断对账
# ---------------------------------------------------------------------------

class TestBatchCompleteHookDegrade:

    def _service(self, monkeypatch):
        from services import storyboard_agent_cli_service as cli_mod

        svc = object.__new__(cli_mod.StoryboardAgentCliService)
        svc._select_completed_regeneration_asset = lambda item: None
        svc._spawn_plate_isolation_check_thread = lambda *a, **k: None
        updates = []
        monkeypatch.setattr(
            cli_mod.StoryboardImageBatchItemModel, 'update',
            staticmethod(lambda *a, **k: updates.append((a, k)) or 1))
        return svc, updates

    def _item(self):
        return {
            'id': 11,
            'scene_id': 7,
            'asset_id': 8,
            'status': 'running',
            'result_url': '/upload/x.png',
        }

    def test_community_completes_without_dispatch(self, no_provider, monkeypatch):
        from services import storyboard_agent_cli_service as cli_mod
        import services.storyboard_spatial as spatial_facade

        svc, updates = self._service(monkeypatch)
        spawns = []
        monkeypatch.setattr(
            spatial_facade, 'spawn_shot_conformity_review',
            lambda *a, **k: spawns.append(a))

        svc._complete_image_batch_item(self._item(), result_url='/upload/x.png')

        assert updates and updates[0][1].get('status') is not None
        assert spawns == []  # 社区版静默跳过

    def test_licensed_impl_error_does_not_break_completion(self, monkeypatch):
        """Provider 已注册但派发异常：只告警，item 完成/对账不受影响。"""
        from services import storyboard_agent_cli_service as cli_mod
        import services.storyboard_spatial as spatial_facade

        monkeypatch.setattr(spatial_provider_module, "_provider", _LicensedProvider())
        svc, updates = self._service(monkeypatch)

        def _boom(*a, **k):
            raise RuntimeError("LicenseAccessDenied(stub)")

        monkeypatch.setattr(spatial_facade, 'spawn_shot_conformity_review', _boom)

        svc._complete_image_batch_item(self._item(), result_url='/upload/x.png')
        assert updates  # 完成回写已生效，异常未穿透


# ---------------------------------------------------------------------------
# 拆分链许可证感知降级：_three_code_requested / _spatial_enabled / 资产读取
# ---------------------------------------------------------------------------

class TestSplitChainLicenseDegrade:

    def test_three_code_requested_false_when_licensed_out(self, licensed_out_provider):
        from llm.script_parser import _three_code_requested
        assert _three_code_requested(
            {'quality_mode': True, 'enable_three_scene_code': True}) is False

    def test_spatial_enabled_false_when_licensed_out(self, licensed_out_provider):
        from services.script_split_engine import _spatial_enabled
        assert _spatial_enabled() is False

    def test_spatial_enabled_true_when_licensed(self, monkeypatch):
        monkeypatch.setattr(spatial_provider_module, "_provider", _LicensedProvider())
        from services.script_split_engine import _spatial_enabled
        assert _spatial_enabled() is True

    def test_spatial_prompt_asset_swallows_impl_error(self, monkeypatch):
        """资产读取的任何失败（缺模块/许可失效/实现异常）都「取不到就不注入」。"""

        class _BoomProvider:
            available = True

            def __getattr__(self, name):
                raise RuntimeError("impl exploded")

        monkeypatch.setattr(spatial_provider_module, "_provider", _BoomProvider())
        from llm.script_parser import _spatial_prompt_asset
        assert _spatial_prompt_asset("THREE_SCENE_CODE_REQUIREMENTS") == ""

    def test_spatial_prompt_asset_none_when_no_provider(self, no_provider):
        from llm.script_parser import _spatial_prompt_asset
        assert _spatial_prompt_asset("THREE_SCENE_CODE_REQUIREMENTS") == ""
