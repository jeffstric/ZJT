"""ImplementationPowerModel.set_config 落库字段单元测试。

验证修复：只传 sort_order（管理页拖拽、手改排序值）且配置行不存在时，INSERT 不能把
enabled 写死成 1 —— 那会把代码级 enabled=False 的实现方在库里标成启用，管理页随之显示
「已启用」甚至「使用中」，而运行时仍是硬禁用。未传的字段应保持「不覆盖」（NULL）。
"""
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from model import implementation_power as power_module
from model.implementation_power import ImplementationPowerModel

# INSERT 参数顺序：(implementation_name, driver_key, site_number, enabled, sort_order, display_name, updated_by)
INSERT_ENABLED = 3
INSERT_SORT_ORDER = 4


def _patch_db(monkeypatch, existing=None):
    """屏蔽数据库：get_config 返回给定配置行，并记录 UPDATE / INSERT 的入参。"""
    calls = {"update": None, "insert": None}

    def fake_get_config(implementation_name, driver_key):
        return existing

    def fake_execute_update(sql, params=None):
        calls["update"] = (sql, tuple(params or ()))
        # MySQL 默认返回「实际变化的行数」；行不存在时为 0，set_config 据此转入 INSERT 分支
        return 0 if existing is None else 1

    def fake_execute_insert(sql, params=None):
        calls["insert"] = tuple(params or ())
        return 1

    monkeypatch.setattr(ImplementationPowerModel, "get_config", staticmethod(fake_get_config))
    monkeypatch.setattr(power_module, "execute_update", fake_execute_update)
    monkeypatch.setattr(power_module, "execute_insert", fake_execute_insert)
    return calls


def test_set_config_sort_only_inserts_null_enabled(monkeypatch):
    """只改排序值 + 行不存在：新建行的 enabled 必须是 NULL（None），不能写死 1。"""
    calls = _patch_db(monkeypatch, existing=None)

    assert ImplementationPowerModel.set_config("tmp_impl", "tmp_driver", sort_order=3, updated_by=1)

    params = calls["insert"]
    assert params[:2] == ("tmp_impl", "tmp_driver")
    assert params[INSERT_ENABLED] is None
    assert params[INSERT_SORT_ORDER] == 3


def test_set_config_sort_only_keeps_existing_enabled(monkeypatch):
    """只改排序值 + 行已存在：UPDATE 不带 enabled 列，也不应走到 INSERT。"""
    calls = _patch_db(monkeypatch, existing={"enabled": 0, "sort_order": 0, "display_name": None})

    assert ImplementationPowerModel.set_config("tmp_impl", "tmp_driver", sort_order=3, updated_by=1)

    sql, _params = calls["update"]
    assert "sort_order = %s" in sql
    assert "enabled = %s" not in sql
    assert calls["insert"] is None


def test_set_config_writes_enabled_when_passed(monkeypatch):
    """显式传 enabled：行不存在时按传入值写入。"""
    calls = _patch_db(monkeypatch, existing=None)

    ImplementationPowerModel.set_config("tmp_impl", "tmp_driver", enabled=False, sort_order=3, updated_by=1)

    assert calls["insert"][INSERT_ENABLED] is False
