"""新会话同步（sync_database_to_files）角色段回写变体图单元测试（零 DB）。

背景（2026-12-14 reference_images 入库覆盖修复）：/api/sync-files 的角色段重建
JSON 原来不带 reference_images——文件仓变体图副本被销毁，之后任意一次提交就把
DB 变体图清成 NULL（设计文档 §0 结论 4：比场景顶视图事故更重的同族通道）。
修复后角色段照场景段先例把 DB 的变体图带回文件仓。

打桩方式：create_character_json 在 sync_database_to_files 函数体内 import
（from script_writer_core.mcp_tool import ...），打桩模块属性即可生效。
"""
import pytest

from api import script_writer
from model import character as character_module
from model import location as location_module
from model import props as props_module
from model import script as script_module
from model import world as world_module
import script_writer_core.mcp_tool as mcp_tool


def _char(**overrides):
    char = {
        'name': '李卫国',
        'age': '45',
        'identity': '保安队长',
        'appearance': '高大',
        'personality': '沉稳',
        'behavior': '巡逻',
        'other_info': '',
        'reference_image': 'http://x/main.png',
        'reference_images': None,
        'default_voice': 'voice-1',
        'voice_desc': '低沉',
        'user_id': 1,
    }
    char.update(overrides)
    return char


@pytest.fixture()
def stubbed_sync(monkeypatch, tmp_path):
    """打桩全部 Model 与文件路径，捕获 create_character_json 入参。"""
    captured = {}

    def fake_create_character_json(**kwargs):
        captured['kwargs'] = kwargs
        return {'success': True}

    monkeypatch.setattr(mcp_tool, 'create_character_json', fake_create_character_json)
    monkeypatch.setattr(world_module.WorldModel, 'get_by_id',
                        staticmethod(lambda world_id: None))
    monkeypatch.setattr(character_module.CharacterModel, 'list_by_world',
                        staticmethod(lambda world_id, page, page_size: {'data': list(captured['chars'])}))
    monkeypatch.setattr(script_module.ScriptModel, 'list_by_world',
                        staticmethod(lambda world_id, page, page_size: {'data': []}))
    monkeypatch.setattr(location_module.LocationModel, 'list_by_world',
                        staticmethod(lambda world_id, page, page_size: {'data': []}))
    monkeypatch.setattr(props_module.PropsModel, 'list_by_world',
                        staticmethod(lambda world_id, page, page_size: {'data': []}))
    monkeypatch.setattr(script_writer.file_manager, '_get_user_world_path',
                        lambda user_id, world_id: tmp_path)
    monkeypatch.setattr(script_writer.file_manager, 'get_character',
                        lambda name, user_id, world_id: None)
    return captured


def test_sync_writes_variants_back_to_file(stubbed_sync):
    """DB 变体图非空 → create_character_json 入参带 reference_images。"""
    variants = [{'url': f'http://x/v{i}.png', 'label': f'服装{i}'} for i in range(3)]
    stubbed_sync['chars'] = [_char(reference_images=variants)]

    result = script_writer.sync_database_to_files('1', '3', 'tok', force_overwrite=False)

    assert result['success'] is True
    assert stubbed_sync['kwargs']['reference_images'] == variants


def test_sync_without_variants_omits_key(stubbed_sync):
    """DB 变体图为 None → 入参不带 reference_images 键。"""
    stubbed_sync['chars'] = [_char(reference_images=None)]

    script_writer.sync_database_to_files('1', '3', 'tok', force_overwrite=False)

    assert 'reference_images' not in stubbed_sync['kwargs']


def test_sync_with_empty_list_omits_key(stubbed_sync):
    """DB 变体图为 []（falsy）→ 入参同样不带键（与场景段 is not None 口径不同，属既定决策）。"""
    stubbed_sync['chars'] = [_char(reference_images=[])]

    script_writer.sync_database_to_files('1', '3', 'tok', force_overwrite=False)

    assert 'reference_images' not in stubbed_sync['kwargs']
