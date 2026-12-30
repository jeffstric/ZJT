"""script split worker 后台服务引导回归测试。

守护两点（2026-12-25 日志误报「商业许可证未激活：用户模块实现方绑定保持卸载」）：
1. 用户模块绑定加载由主仓 bootstrap_user_modules_background 负责，社区/商业版都执行；
2. 商业版调 enterprise.bootstrap_background_process 前先打中和 shim，
   使 enterprise 旧版绑定加载（先清空共享注册表再查许可证）不再执行。
"""

import sys
import types

import services.user_module_bootstrap as um_bootstrap
from scripts.running import run_script_split_worker as worker


def _make_fake_enterprise(calls, legacy_load_count):
    fake = types.ModuleType("enterprise")

    def _legacy_load():
        legacy_load_count.append(1)
        calls.append("enterprise_legacy_load_bindings")

    fake._register_user_modules = lambda app: None
    fake._load_user_module_bindings_safely = _legacy_load

    def _bootstrap_background_process(**kwargs):
        calls.append(("enterprise_bootstrap_background_process", kwargs))
        # 模拟真实 enterprise.bootstrap_background_process 内部调用绑定加载
        fake._load_user_module_bindings_safely()

    fake.bootstrap_background_process = _bootstrap_background_process
    return fake


def test_community_bootstrap_loads_main_user_modules_without_enterprise(monkeypatch):
    calls = []
    monkeypatch.setattr(worker.Edition, "is_community", staticmethod(lambda: True))
    monkeypatch.setattr(
        um_bootstrap,
        "bootstrap_user_modules_background",
        lambda: calls.append("main_user_modules_bootstrap"),
    )
    fake_ent = _make_fake_enterprise(calls, [])
    monkeypatch.setitem(sys.modules, "enterprise", fake_ent)

    worker._bootstrap_worker_services()

    assert calls == ["main_user_modules_bootstrap"]


def test_enterprise_bootstrap_neutralizes_legacy_bindings_after_main_load(monkeypatch):
    calls = []
    legacy_load_count = []
    monkeypatch.setattr(worker.Edition, "is_community", staticmethod(lambda: False))
    monkeypatch.setattr(
        um_bootstrap,
        "bootstrap_user_modules_background",
        lambda: calls.append("main_user_modules_bootstrap"),
    )
    fake_ent = _make_fake_enterprise(calls, legacy_load_count)
    monkeypatch.setitem(sys.modules, "enterprise", fake_ent)

    real_neutralize = um_bootstrap.neutralize_enterprise_user_module_binding_load

    def _spy_neutralize():
        assert "main_user_modules_bootstrap" in calls, "主仓绑定应先于商业引导加载"
        calls.append("neutralize_shim")
        return real_neutralize()

    monkeypatch.setattr(
        um_bootstrap,
        "neutralize_enterprise_user_module_binding_load",
        _spy_neutralize,
    )

    worker._bootstrap_worker_services()

    assert calls[:2] == ["main_user_modules_bootstrap", "neutralize_shim"]
    assert calls[2][0] == "enterprise_bootstrap_background_process"
    assert legacy_load_count == [], "中和后 enterprise 旧版绑定加载不应被执行"
    assert "enterprise_legacy_load_bindings" not in calls


def test_enterprise_bootstrap_failure_does_not_raise(monkeypatch):
    monkeypatch.setattr(worker.Edition, "is_community", staticmethod(lambda: False))
    monkeypatch.setattr(um_bootstrap, "bootstrap_user_modules_background", lambda: None)
    monkeypatch.setattr(
        um_bootstrap, "neutralize_enterprise_user_module_binding_load", lambda: False
    )
    fake_ent = types.ModuleType("enterprise")
    fake_ent._register_user_modules = lambda app: None

    def _boom(**kwargs):
        raise RuntimeError("lease server unreachable")

    fake_ent.bootstrap_background_process = _boom
    monkeypatch.setitem(sys.modules, "enterprise", fake_ent)

    worker._bootstrap_worker_services()
