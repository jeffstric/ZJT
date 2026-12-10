from unittest.mock import patch

from services.storyboard_spatial import provider as spatial_provider
from utils.enterprise_loader import EnterpriseLoader


class _HealthyEnterpriseModule:
    @staticmethod
    def register(_app) -> None:
        return None


class _BrokenRegistrationModule:
    @staticmethod
    def register(_app) -> None:
        raise RuntimeError("injected registration failure")


def test_successful_enterprise_registration_enables_license_control() -> None:
    loader = EnterpriseLoader()

    with patch(
        "utils.enterprise_loader.importlib.import_module",
        return_value=_HealthyEnterpriseModule,
    ):
        loader.load(object())

    assert loader.get_runtime_status() == {
        "package_available": True,
        "registration_ready": True,
        "license_control_available": True,
        "registration_failed": False,
        "failure_reason": None,
        "enterprise_version": None,
    }


def test_registration_failure_keeps_package_visible_but_disables_actions() -> None:
    loader = EnterpriseLoader()

    with patch(
        "utils.enterprise_loader.importlib.import_module",
        return_value=_BrokenRegistrationModule,
    ):
        loader.load(object())

    status = loader.get_runtime_status()
    assert status["package_available"] is True
    assert status["registration_ready"] is False
    assert status["license_control_available"] is False
    assert status["registration_failed"] is True
    assert "注册未完成" in str(status["failure_reason"])


def test_import_failure_hides_license_entry_and_disables_actions() -> None:
    loader = EnterpriseLoader()

    with patch(
        "utils.enterprise_loader.importlib.import_module",
        side_effect=RuntimeError("simulated pyarmor/import failure"),
    ):
        loader.load(object())

    status = loader.get_runtime_status()
    assert status["package_available"] is False
    assert status["registration_ready"] is False
    assert status["license_control_available"] is False
    assert status["registration_failed"] is False
    # 包无法导入时不把内部错误或路径暴露给管理界面。
    assert status["failure_reason"] is None


# ---------------------------------------------------------------------------
# 3D 空间商业 Provider 的接入/回滚断言（任务 2）
# ---------------------------------------------------------------------------


class _RegisteringSpatialModule:
    """模拟真实 enterprise.register：注册商业 Provider 中途失败。"""

    @staticmethod
    def register(_app) -> None:
        # 先注入 Provider 再失败，模拟"商业目录存在但注册未完成"。
        from services.storyboard_spatial.provider import register_provider

        class _Provider:
            available = True

        register_provider(_Provider())
        raise RuntimeError("mid-way registration failure")


def _fake_config_get(*args, **kwargs):
    """只放行 edition.mode=enterprise，其余键回落调用方 default。"""
    if args[:2] == ("edition", "mode"):
        return "enterprise"
    return kwargs.get("default")


def test_discover_false_when_package_missing_keeps_spatial_provider_absent(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(
        "utils.enterprise_loader.get_config_value", _fake_config_get
    )
    # 项目根下无 enterprise/ 目录：用假项目根指向空 tmp_path。
    loader = EnterpriseLoader()
    monkeypatch.setattr(loader, "_get_project_root", lambda: str(tmp_path))

    assert loader.discover() is False
    assert loader.package_available is False
    # 商业包不存在：Provider 未注册，3D 商业请求将获得 enterprise_only 错误。
    assert spatial_provider.get_spatial_provider() is None
    assert spatial_provider.is_available() is False


def test_discover_false_when_version_incompatible(monkeypatch, tmp_path) -> None:
    enterprise_dir = tmp_path / "enterprise"
    enterprise_dir.mkdir()
    (enterprise_dir / "version.json").write_text(
        '{"version": "9.9.9"}', encoding="utf-8"
    )

    def fake_config(*args, **kwargs):
        if args[:2] == ("edition", "mode"):
            return "enterprise"
        if args[:2] == ("enterprise", "min_version"):
            return "0.0.1"
        if args[:2] == ("enterprise", "max_version"):
            return "0.0.2"
        return kwargs.get("default")

    monkeypatch.setattr(
        "utils.enterprise_loader.get_config_value", fake_config
    )
    loader = EnterpriseLoader()
    monkeypatch.setattr(loader, "_get_project_root", lambda: str(tmp_path))

    assert loader.discover() is False
    # 版本不兼容：商业包不被加载，Provider 保持未注册。
    assert spatial_provider.get_spatial_provider() is None


def test_registration_midway_failure_rolls_back_spatial_provider() -> None:
    # 预置一个已注册 Provider，验证失败回滚路径真的把它撤销。
    from services.storyboard_spatial.provider import register_provider

    class _Provider:
        available = True

    register_provider(_Provider())
    assert spatial_provider.get_spatial_provider() is not None

    loader = EnterpriseLoader()
    with patch(
        "utils.enterprise_loader.importlib.import_module",
        return_value=_RegisteringSpatialModule,
    ):
        loader.load(object())

    status = loader.get_runtime_status()
    assert status["registration_failed"] is True
    # 回滚后恢复社区行为：Provider 必须为 None（fail-closed）。
    assert spatial_provider.get_spatial_provider() is None
    assert spatial_provider.is_available() is False
