"""入库 Phase A 场景段「按所有权合并」单元测试（零 DB）。

覆盖（对照设计文档 §4.1 边界表 8 行）：
- build_location_publish_fields 纯函数：系统条目保留、键缺失不动（返回值无
  reference_images 键）、合并幂等不写、reference_image 有值才覆盖、description 恒写；
- 1 例接口冒烟：验证 submit_to_database 的 Phase A 已存在场景分支确实走
  build_location_publish_fields（打桩 file_manager / LocationModel，捕获 update kwargs）。

背景（2026-12-14 故事板 25 事故）：submit-to-database 原来把文件仓 JSON 整字段
覆盖进 DB，运行时生成的系统条目（场景顶视图 / 对面图）每次提交被清空。
"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from api import script_writer
from config.constant import StoryboardAutoGenerateConstants
from services.reference_images_merge import merge_published_entries


TOPVIEW_SOURCE = StoryboardAutoGenerateConstants.SCENE_PHOTO_TOPVIEW_SOURCE
PLATE_SOURCE = "scene_plate_t2i"


def _topview(url="http://x/top.png"):
    return {"url": url, "label": "顶视图", "source": TOPVIEW_SOURCE}


def _plate(url="http://x/plate.png"):
    return {"url": url, "label": "对面", "source": PLATE_SOURCE}


def _draft(url):
    return {"url": url, "label": "手传"}


def _existing(reference_images) -> SimpleNamespace:
    """模拟 DB 行：reference_images 是 text 列，get_by_name 返回原始 JSON 串。"""
    if isinstance(reference_images, list):
        reference_images = json.dumps(reference_images, ensure_ascii=False)
    return SimpleNamespace(id=10, reference_images=reference_images)


def _loc_data(**overrides) -> dict:
    data = {"name": "保安更衣室", "description": "更衣间隔间与长凳"}
    data.update(overrides)
    return data


# ==================== 纯函数：边界表 8 行 ====================

def test_draft_empty_keeps_db_topview():
    """事故场景：文件仓 [] 清不掉 DB 的系统条目。

    合并结果恰好等于 DB 现状 → 幂等规则「无变化不写」，返回值无该键；
    DB 里的顶视图原样保留（等效于写回 [T]）。
    """
    fields = script_writer.build_location_publish_fields(_existing([_topview()]), _loc_data(reference_images=[]))
    assert "reference_images" not in fields


def test_missing_key_writes_nothing():
    """文件仓没有 reference_images 键 → 返回值无该键，DB 原样不动。"""
    fields = script_writer.build_location_publish_fields(
        _existing([_plate(), _topview()]), _loc_data())
    assert "reference_images" not in fields


def test_missing_key_keeps_db_only_draft_entries():
    """DB 独有的草稿条目不会被无键文件抹掉（键缺失不动 DB）。"""
    fields = script_writer.build_location_publish_fields(
        _existing([_draft("a"), _topview()]), _loc_data())
    assert "reference_images" not in fields


def test_scene_wide_entry_survives_publish_and_draft_replace():
    """宽幅环境图是 DB 所有的系统条目：提交入库不能被草稿冲掉。"""
    wide = {
        "url": "http://x/wide.jpg", "label": "宽幅环境图",
        "source": StoryboardAutoGenerateConstants.SCENE_WIDE_SOURCE,
    }
    fields = script_writer.build_location_publish_fields(
        _existing([_topview(), wide]), _loc_data(reference_images=[_draft("a")])
    )
    assert fields["reference_images"] == [_draft("a"), _topview(), wide]
    # 草稿为空且 DB 已有宽幅图 → 幂等不写（不含 reference_images 键即 DB 原样保留）
    assert "reference_images" not in script_writer.build_location_publish_fields(
        _existing([wide]), _loc_data(reference_images=[])
    )


def test_draft_entries_flow_through_system_appended_last():
    fields = script_writer.build_location_publish_fields(
        _existing([_topview()]), _loc_data(reference_images=[_draft("a"), _draft("b")]))
    assert fields["reference_images"] == [_draft("a"), _draft("b"), _topview()]


def test_stale_system_copy_in_file_ignored():
    """文件仓里的系统条目旧副本一律忽略，以 DB 为准。"""
    fields = script_writer.build_location_publish_fields(
        _existing([_topview("http://x/new.png")]),
        _loc_data(reference_images=[_topview("http://x/old.png"), _draft("a")]))
    assert fields["reference_images"] == [_draft("a"), _topview("http://x/new.png")]


def test_empty_db_draft_entry_published():
    fields = script_writer.build_location_publish_fields(
        _existing([]), _loc_data(reference_images=[_draft("a")]))
    assert fields["reference_images"] == [_draft("a")]


def test_draft_deletion_propagates():
    """暂存区删掉手传图 → 删除照常传播（系统条目保留）。"""
    fields = script_writer.build_location_publish_fields(
        _existing([_draft("a"), _topview()]), _loc_data(reference_images=[]))
    assert fields["reference_images"] == [_topview()]


def test_multiple_system_entries_keep_db_order():
    """DB 全是系统条目 + 文件仓 [] → 合并结果等于现状，不写（DB 保留 [T, P]）。"""
    fields = script_writer.build_location_publish_fields(
        _existing([_topview(), _plate()]), _loc_data(reference_images=[]))
    assert "reference_images" not in fields


# ==================== 纯函数：字段级规则 ====================

def test_description_always_present():
    fields = script_writer.build_location_publish_fields(_existing([]), _loc_data())
    assert fields["description"] == "更衣间隔间与长凳"


def test_reference_image_only_when_truthy():
    absent = script_writer.build_location_publish_fields(_existing([]), _loc_data())
    assert "reference_image" not in absent
    empty = script_writer.build_location_publish_fields(
        _existing([]), _loc_data(reference_image=""))
    assert "reference_image" not in empty
    present = script_writer.build_location_publish_fields(
        _existing([]), _loc_data(reference_image="http://x/default.png"))
    assert present["reference_image"] == "http://x/default.png"


def test_idempotent_merge_writes_nothing():
    """合并结果与 DB 现状相同 → 无 reference_images 键（不产生无效 UPDATE）。"""
    db = [_draft("a"), _topview()]
    fields = script_writer.build_location_publish_fields(
        _existing(db), _loc_data(reference_images=[_draft("a")]))
    assert "reference_images" not in fields


def test_db_raw_json_string_supported():
    """DB 行的 reference_images 是原始 JSON 串（text 列不经过 to_dict）。"""
    fields = script_writer.build_location_publish_fields(
        _existing([_draft("a"), _topview()]), _loc_data(reference_images=[]))
    assert fields["reference_images"] == [_topview()]
    # 与直接走 merge_published_entries 的产物一致
    assert fields["reference_images"] == merge_published_entries(
        json.dumps([_draft("a"), _topview()], ensure_ascii=False), [])


def test_db_row_missing_attribute_treated_as_empty():
    fields = script_writer.build_location_publish_fields(
        SimpleNamespace(id=1), _loc_data(reference_images=[_draft("a")]))
    assert fields["reference_images"] == [_draft("a")]


# ==================== 接口冒烟：Phase A 走新逻辑 ====================

def test_submit_to_database_phase_a_uses_ownership_merge(monkeypatch):
    calls = []

    def fake_update(record_id, **kwargs):
        calls.append((record_id, kwargs))
        return 1

    existing_row = _existing([_draft("a"), _topview()])  # DB：手传 A + 系统顶视图
    loc_json = _loc_data(reference_images=[])  # 不带 reference_image → 不进 3D 排程分支

    monkeypatch.setattr(script_writer, "get_auth_user_id", lambda request: 1)
    monkeypatch.setattr(script_writer, "check_claimed_user_id", lambda claimed, auth: None)

    async def fake_owner(world_id, auth_user_id):
        return None

    monkeypatch.setattr(script_writer, "_ensure_world_owner", fake_owner)

    fm = script_writer.file_manager
    monkeypatch.setattr(fm, "get_world_json", lambda user_id, world_id: None)
    monkeypatch.setattr(fm, "list_characters", lambda user_id, world_id: [])
    monkeypatch.setattr(fm, "list_scripts", lambda user_id, world_id: [])
    monkeypatch.setattr(fm, "list_props", lambda user_id, world_id: [])
    monkeypatch.setattr(fm, "list_locations", lambda user_id, world_id: [
        {"name": "保安更衣室", "json_data": loc_json},
    ])

    from model.location import LocationModel
    monkeypatch.setattr(LocationModel, "get_by_name",
                        staticmethod(lambda world_id, name: existing_row))
    monkeypatch.setattr(LocationModel, "update", staticmethod(fake_update))

    request = SimpleNamespace(headers={})
    response = asyncio.run(script_writer.submit_to_database.__wrapped__(
        request, script_writer.SubmitDatabaseRequest(user_id="1", world_id="3")))

    payload = json.loads(response.body)
    assert payload["success"] is True, payload
    # update 被调两次：第 1 次 = Phase A 合并字段；第 2 次 = Phase B「明确顶层」parent_id=None
    assert len(calls) == 2
    phase_a_id, phase_a_kwargs = calls[0]
    assert phase_a_id == 10
    # update 收到的字段与纯函数规划完全一致：草稿删除传播、系统条目保留、无 reference_image
    assert phase_a_kwargs == script_writer.build_location_publish_fields(existing_row, loc_json)
    assert phase_a_kwargs["reference_images"] == [_topview()]
    assert "reference_image" not in phase_a_kwargs
    assert calls[1] == (10, {"parent_id": None})


def test_build_location_spatial_publish_fields_non_empty_only():
    fields = script_writer.build_location_spatial_publish_fields({
        'three_scene_code': '  buildWorld();  ',
        'three_scene_code_initial': '',
        'glb_url': '/upload/scene/glb/a.glb?token=1',
        'anchor_json': {'default': {'fov': 50}},
        'spatial_json': {'room': {'width': 4}},
        'entrances': [],
    })
    assert fields['three_scene_code'] == '  buildWorld();  '
    assert 'three_scene_code_initial' not in fields
    assert fields['glb_url'] == '/upload/scene/glb/a.glb?token=1'
    assert json.loads(fields['anchor_json']) == {'default': {'fov': 50}}
    assert json.loads(fields['spatial_json']) == {'room': {'width': 4}}
    assert fields['entrances'] == '[]'

    merged = script_writer.build_location_publish_fields(_existing([]), {'description': 'd', 'three_scene_code': 'abc()'})
    assert merged['three_scene_code'] == 'abc()'
    empty = script_writer.build_location_spatial_publish_fields({'three_scene_code': ' ', 'glb_url': 'bad'})
    assert empty == {}


def test_submit_to_database_create_applies_spatial_fields(monkeypatch):
    created_calls = []
    updates = []

    monkeypatch.setattr(script_writer, "get_auth_user_id", lambda request: 1)
    monkeypatch.setattr(script_writer, "check_claimed_user_id", lambda claimed, auth: None)

    async def fake_owner(world_id, auth_user_id):
        return None

    monkeypatch.setattr(script_writer, "_ensure_world_owner", fake_owner)

    fm = script_writer.file_manager
    monkeypatch.setattr(fm, "get_world_json", lambda user_id, world_id: None)
    monkeypatch.setattr(fm, "list_characters", lambda user_id, world_id: [])
    monkeypatch.setattr(fm, "list_scripts", lambda user_id, world_id: [])
    monkeypatch.setattr(fm, "list_props", lambda user_id, world_id: [])
    loc_json = _loc_data(three_scene_code='world3D()', entrances=[{'edge': 'x-'}])
    monkeypatch.setattr(fm, "list_locations", lambda user_id, world_id: [
        {"name": "保安更衣室", "json_data": loc_json},
    ])

    from model.location import LocationModel
    monkeypatch.setattr(LocationModel, "get_by_name", staticmethod(lambda world_id, name: None))

    def fake_create(**kwargs):
        created_calls.append(kwargs)
        return 55

    monkeypatch.setattr(LocationModel, "create", staticmethod(fake_create))
    monkeypatch.setattr(LocationModel, "update", staticmethod(lambda record_id, **kw: updates.append((record_id, kw)) or 1))

    request = SimpleNamespace(headers={})
    response = asyncio.run(script_writer.submit_to_database.__wrapped__(
        request, script_writer.SubmitDatabaseRequest(user_id="1", world_id="3")))

    payload = json.loads(response.body)
    assert payload["success"] is True, payload
    assert created_calls[0]['glb_url'] is None
    spatial_updates = [kw for rid, kw in updates if rid == 55 and 'three_scene_code' in kw]
    assert len(spatial_updates) == 1
    assert spatial_updates[0]['three_scene_code'] == 'world3D()'
    assert json.loads(spatial_updates[0]['entrances']) == [{'edge': 'x-'}]
