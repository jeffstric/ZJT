"""CharacterModel.create_or_update 资产字段「没给值不覆盖」单元测试（零 DB）。

覆盖：
- ON DUPLICATE 分支 SQL 文本含 4 个资产字段的 IF( 防御，且不再包含
  emotion_voices = VALUES(...) / sora_character = VALUES(...)（草稿不持有，发布永不触碰）；
- reference_images=[] 序列化成 '[]'（清空要显式，折叠成 None 会变成"不覆盖"）、
  None 保持 None；
- 近重复角色复用分支同口径：资产字段为空时不传这些键。

「传 None = 清空」的契约在 LocationModel.update / CharacterModel.update 上，
与本函数无关（本函数 None = 草稿没给值）；依赖该契约的调用点测试见
tests/reference_images/。
"""
import inspect

from model import character as character_module
from model.character import Character, CharacterModel

_SQL = inspect.getsource(CharacterModel.create_or_update)


# ==================== ON DUPLICATE 分支 SQL 文本 ====================

def test_sql_guards_all_four_asset_fields():
    assert (
        "reference_image  = IF(NULLIF(VALUES(reference_image), '') IS NULL, "
        "reference_image, VALUES(reference_image))" in _SQL
    )
    assert (
        "reference_images = IF(VALUES(reference_images) IS NULL, "
        "reference_images, VALUES(reference_images))" in _SQL
    )
    assert (
        "default_voice    = IF(NULLIF(VALUES(default_voice), '') IS NULL, "
        "default_voice, VALUES(default_voice))" in _SQL
    )
    assert (
        "voice_desc       = IF(VALUES(voice_desc) IS NULL, "
        "voice_desc, VALUES(voice_desc))" in _SQL
    )


def test_sql_no_longer_updates_emotion_voices_and_sora_character():
    assert "emotion_voices = VALUES(emotion_voices)" not in _SQL
    assert "sora_character = VALUES(sora_character)" not in _SQL
    # INSERT 列表保持不变（初值仍写入）
    assert "emotion_voices, sora_character" in _SQL


def test_sql_keeps_last_insert_id_guard():
    assert "id = LAST_INSERT_ID(id)" in _SQL


# ==================== reference_images 序列化 ====================

def _capture_insert(monkeypatch):
    captured = {}
    monkeypatch.setattr(character_module, "execute_query",
                        lambda sql, params=None, fetch_one=False, fetch_all=False: [])
    monkeypatch.setattr(
        CharacterModel, "get_by_name", staticmethod(lambda world_id, name: None),
    )
    monkeypatch.setattr(
        character_module, "execute_insert",
        lambda sql, params: captured.update({"sql": sql, "params": params}) or 1001,
    )
    return captured


def test_empty_list_serialized_as_explicit_empty_array(monkeypatch):
    """[] 必须序列化成 '[]'：清空要显式，折叠成 None 会变成"不覆盖"。"""
    captured = _capture_insert(monkeypatch)

    CharacterModel.create_or_update(
        world_id=316, name="张三", user_id=2, reference_images=[])

    # params 顺序：world_id, name, age, identity, appearance, personality, behavior,
    # other_info, reference_image, reference_images_str, default_voice, voice_desc, ...
    assert captured["params"][9] == "[]"


def test_none_reference_images_stays_none(monkeypatch):
    captured = _capture_insert(monkeypatch)

    CharacterModel.create_or_update(world_id=316, name="张三", user_id=2)

    assert captured["params"][9] is None


def test_list_serialized_as_json(monkeypatch):
    captured = _capture_insert(monkeypatch)

    CharacterModel.create_or_update(
        world_id=316, name="张三", user_id=2,
        reference_images=[{"url": "a.png", "label": "便服"}])

    assert captured["params"][9] == '[{"url": "a.png", "label": "便服"}]'


# ==================== 近重复角色复用分支 ====================

def _near_duplicate_row(**overrides):
    row = {
        "id": 9326, "world_id": 316, "name": "伊诺克.德雷伯",
        "name_key": "伊诺克德雷伯", "age": None, "identity": None,
        "appearance": None, "personality": None, "behavior": None,
        "other_info": None, "reference_image": None, "reference_images": None,
        "appearance_anchor": None, "default_voice": None, "voice_desc": None,
        "emotion_voices": None, "sora_character": None, "source": "manual",
        "user_id": 2, "create_time": None, "update_time": None,
    }
    row.update(overrides)
    return Character(**row)


def _stub_near_duplicate(monkeypatch, existing):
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
    return updates, inserts


def test_near_duplicate_empty_asset_fields_not_passed(monkeypatch):
    """近重复分支：草稿没给值的资产字段不进 update（不动库值）。"""
    existing = _near_duplicate_row()
    updates, inserts = _stub_near_duplicate(monkeypatch, existing)

    CharacterModel.create_or_update(
        world_id=316, name="伊诺克·德雷伯", user_id=2, appearance="新外观")

    assert inserts == []
    assert updates["id"] == 9326
    assert updates["appearance"] == "新外观"
    for key in ("reference_image", "reference_images", "default_voice",
                "emotion_voices", "sora_character"):
        assert key not in updates, key


def test_near_duplicate_explicit_empty_list_clears(monkeypatch):
    """近重复分支：显式 [] 清空；None 不动。"""
    existing = _near_duplicate_row(reference_images='[{"url": "old.png"}]')
    updates, _ = _stub_near_duplicate(monkeypatch, existing)

    CharacterModel.create_or_update(
        world_id=316, name="伊诺克·德雷伯", user_id=2, reference_images=[])

    assert updates["reference_images"] == []


def test_near_duplicate_sora_character_never_passed(monkeypatch):
    """sora_character / emotion_voices：草稿不持有，任何情况下都不进 update。"""
    existing = _near_duplicate_row()
    updates, _ = _stub_near_duplicate(monkeypatch, existing)

    CharacterModel.create_or_update(
        world_id=316, name="伊诺克·德雷伯", user_id=2,
        appearance="新", voice_desc="低沉嗓音")

    assert "sora_character" not in updates
    assert "emotion_voices" not in updates
    assert updates["voice_desc"] == "低沉嗓音"
