"""角色名匹配键（name_key）查库行为单测。

覆盖三件事：
1. 按名查库走 ``name_key`` 完整匹配——SQL 里不出现 LIKE / 原名精确匹配，
   也就不会把「张三」匹配到「张三丰」（子段匹配由库里键不同来保证，这里锁 SQL 形态）；
2. 一键多行（只差标点的重复角色）按固定优先级取主行并留 warning；
3. ``create_or_update`` 遇到近重复角色复用既有行，不改名、不新建。

键本身的语义（分隔符折叠、空键退回原名）由生成列保证，模型侧与迁移侧表达式
必须同口径——见 ``test_key_expression_matches_migration``。
"""
import importlib.util
import logging
from pathlib import Path

import pytest

from model import character as character_module
from model.character import Character, CharacterModel

_MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "alembic" / "versions" / "no_178_20261211_add_character_name_key.py"
)


def _row(**overrides):
    row = {
        "id": 9326,
        "world_id": 316,
        "name": "伊诺克.德雷伯",
        "name_key": "伊诺克德雷伯",
        "age": None,
        "identity": None,
        "appearance": None,
        "personality": None,
        "behavior": None,
        "other_info": None,
        "reference_image": None,
        "reference_images": None,
        "appearance_anchor": None,
        "default_voice": None,
        "voice_desc": None,
        "emotion_voices": None,
        "sora_character": None,
        "source": "manual",
        "user_id": 2,
        "create_time": None,
        "update_time": None,
    }
    row.update(overrides)
    return row


def _capture_query(monkeypatch, rows):
    captured = {}

    def fake_execute_query(sql, params=None, fetch_one=False, fetch_all=False):
        captured["sql"] = sql
        captured["params"] = params
        captured["fetch_all"] = fetch_all
        return list(rows)

    monkeypatch.setattr(character_module, "execute_query", fake_execute_query)
    return captured


def test_get_by_name_uses_full_key_match(monkeypatch):
    """按名查库走 name_key 完整匹配，入参用同一表达式算键。"""
    captured = _capture_query(monkeypatch, [])

    assert CharacterModel.get_by_name(316, "伊诺克·德雷伯") is None

    sql = captured["sql"]
    assert "name_key =" in sql
    assert "LIKE" not in sql.upper()
    assert "name = %s" not in sql
    # 优先级：有参考图 > 手动创建 > id 小
    assert "reference_image IS NOT NULL" in sql
    assert "(source = %s) DESC" in sql
    assert sql.rstrip().endswith("id ASC")
    assert captured["fetch_all"] is True
    assert captured["params"] == (
        316, "伊诺克·德雷伯", "伊诺克·德雷伯", "伊诺克·德雷伯", "manual",
    )


def test_get_by_name_returns_none_without_match(monkeypatch):
    _capture_query(monkeypatch, [])

    assert CharacterModel.get_by_name(316, "张三") is None
    assert CharacterModel.list_by_name_key(316, "张三") == []


def test_get_by_name_picks_primary_and_warns_on_duplicates(monkeypatch, caplog):
    """一键多行时取库排好的第一条（主行）并记 warning，不静默挑一条。"""
    rows = [
        _row(id=9326, name="伊诺克.德雷伯", source="manual", reference_image="/upload/a.png"),
        _row(id=9372, name="伊诺克·德雷伯", source="script_split", reference_image=None),
    ]
    _capture_query(monkeypatch, rows)

    with caplog.at_level(logging.WARNING):
        character = CharacterModel.get_by_name(316, "伊诺克·德雷伯")

    assert character is not None
    assert character.id == 9326
    assert character.name == "伊诺克.德雷伯"
    assert "重复角色" in caplog.text
    assert "9372" in caplog.text


def test_list_by_name_key_keeps_all_matches_in_priority_order(monkeypatch):
    rows = [
        _row(id=9326, name="伊诺克.德雷伯", reference_image="/upload/a.png"),
        _row(id=9372, name="伊诺克·德雷伯"),
    ]
    _capture_query(monkeypatch, rows)

    matches = CharacterModel.list_by_name_key(316, "伊诺克·德雷伯")

    assert [c.id for c in matches] == [9326, 9372]
    assert matches[0].name_key == "伊诺克德雷伯"


def test_key_expression_matches_migration():
    """模型侧查库表达式与迁移里生成列表达式必须同口径（防止两套归一化漂移）。"""
    pytest.importorskip("alembic")
    spec = importlib.util.spec_from_file_location("_name_key_migration", _MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    pattern = "'[^\\\\p{L}\\\\p{N}]'"
    assert pattern in character_module._NAME_KEY_SQL
    assert pattern in module._NAME_KEY_EXPR
    assert module._NAME_KEY_EXPR.count("REGEXP_REPLACE") == 2
    assert character_module._NAME_KEY_SQL.count("REGEXP_REPLACE") == 2


def test_create_or_update_reuses_near_duplicate_without_renaming(monkeypatch):
    """近重复（键相同、name 不同）：复用既有行并更新资料，不改名、不插入。"""
    existing = Character(**_row(id=9326, name="伊诺克.德雷伯"))
    updates = {}
    inserts = []

    monkeypatch.setattr(
        CharacterModel, "get_by_name", staticmethod(lambda world_id, name: existing),
    )
    monkeypatch.setattr(
        CharacterModel, "update",
        staticmethod(lambda record_id, **kwargs: updates.update({"id": record_id, **kwargs}) or 1),
    )
    monkeypatch.setattr(
        character_module, "execute_insert", lambda sql, params: inserts.append(params) or 999,
    )

    record_id = CharacterModel.create_or_update(
        world_id=316,
        name="伊诺克·德雷伯",
        user_id=2,
        appearance="新外观",
        reference_image="/upload/new.png",
    )

    assert record_id == 9326
    assert inserts == []
    assert updates["id"] == 9326
    assert updates["appearance"] == "新外观"
    assert updates["reference_image"] == "/upload/new.png"
    assert "name" not in updates
    # voice_desc 传空不覆盖既有值（与 ON DUPLICATE 分支一致）
    assert "voice_desc" not in updates


def test_create_or_update_exact_name_still_uses_insert(monkeypatch):
    """完全同名：仍走 INSERT ... ON DUPLICATE KEY UPDATE（并发安全不变）。"""
    existing = Character(**_row(id=9326, name="伊诺克.德雷伯"))
    inserts = []

    monkeypatch.setattr(
        CharacterModel, "get_by_name", staticmethod(lambda world_id, name: existing),
    )
    monkeypatch.setattr(
        CharacterModel, "update", staticmethod(lambda record_id, **kwargs: 1),
    )
    monkeypatch.setattr(
        character_module, "execute_insert", lambda sql, params: inserts.append(params) or 9326,
    )

    record_id = CharacterModel.create_or_update(
        world_id=316, name="伊诺克.德雷伯", user_id=2,
    )

    assert record_id == 9326
    assert len(inserts) == 1


def test_create_or_update_inserts_when_no_match(monkeypatch):
    inserts = []

    monkeypatch.setattr(
        CharacterModel, "get_by_name", staticmethod(lambda world_id, name: None),
    )
    monkeypatch.setattr(
        character_module, "execute_insert", lambda sql, params: inserts.append(params) or 10001,
    )

    record_id = CharacterModel.create_or_update(world_id=316, name="新角色", user_id=2)

    assert record_id == 10001
    assert len(inserts) == 1
