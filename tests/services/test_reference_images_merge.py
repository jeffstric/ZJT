"""reference_images 条目级合并原语单元测试（零 DB）。

覆盖：
- parse_reference_images：None / 合法 JSON 串 / 坏 JSON 串 / 非 dict 条目 / 非列表；
- is_system_entry：四种系统 source 为真；无 source、其它 source、非 dict 为假；
- merge_entries：只丢指定 source、保序、追加的是拷贝；
- merge_published_entries：入库发布边界表（设计文档 §4.1 的 8 行）；
- 常量一致性：SYSTEM_ENTRY_SOURCES 与四个来源常量集合一致，防止新增系统
  source 时漏进保护集；scene_plate_angle_cache 的模块级名字与常量类同值；
- 薄封装等价：merge_bucket_plate / merge_scene_photo_topview 丢自己的 source、
  保留其它条目、兼容 JSON 字符串输入（LocationModel.get_by_id 返回原始 text 列）。

「键缺失（None）不动 DB」由调用方守卫（build_location_publish_fields 只在文件仓
给出 list 时才调用合并）保证，不属于本模块职责——boundary 表的缺键行在这里
只验证合并函数自身的容错。
"""
import json

import pytest

from config.constant import StoryboardAutoGenerateConstants
from config.reference_images_constants import ReferenceImagesConstants
from services.reference_images_merge import (
    is_system_entry,
    merge_entries,
    merge_published_entries,
    parse_reference_images,
)
from services.storyboard_spatial.scene_plate_angle_cache import (
    SCENE_PLATE_SOURCE,
    SCENE_TOPVIEW_SOURCE,
    merge_bucket_plate,
    merge_scene_photo_topview,
)


def _sys_entry(source: str, url: str = "http://x/sys.png") -> dict:
    return {"url": url, "label": "系统", "source": source}


def _draft_entry(url: str) -> dict:
    return {"url": url, "label": "手传"}


TOPVIEW = StoryboardAutoGenerateConstants.SCENE_PHOTO_TOPVIEW_SOURCE


# ==================== parse_reference_images ====================

def test_parse_none_returns_empty():
    assert parse_reference_images(None) == []


def test_parse_valid_json_string():
    raw = '[{"url": "a"}, {"url": "b"}]'
    assert parse_reference_images(raw) == [{"url": "a"}, {"url": "b"}]


def test_parse_bad_json_string_returns_empty():
    assert parse_reference_images("{not json") == []


def test_parse_drops_non_dict_items():
    assert parse_reference_images(["ok", 1, "str", None, {"url": "a"}]) == [{"url": "a"}]


def test_parse_non_list_returns_empty():
    assert parse_reference_images({"url": "a"}) == []
    assert parse_reference_images(3) == []
    assert parse_reference_images(["[{\"url\": \"a\"}]"]) == []


# ==================== is_system_entry ====================

def test_is_system_entry_true_for_all_three_sources():
    for source in (
        ReferenceImagesConstants.SCENE_PLATE_SOURCE,
        ReferenceImagesConstants.SCENE_TOPVIEW_SOURCE,
        StoryboardAutoGenerateConstants.SCENE_PHOTO_TOPVIEW_SOURCE,
    ):
        assert is_system_entry(_sys_entry(source)) is True


def test_is_system_entry_false_cases():
    assert is_system_entry(_draft_entry("a")) is False          # 无 source
    assert is_system_entry({"url": "a", "source": "other"}) is False
    assert is_system_entry(None) is False
    assert is_system_entry("not a dict") is False


# ==================== merge_entries ====================

def test_merge_entries_drops_only_given_sources_and_keeps_order():
    plate = _sys_entry(SCENE_PLATE_SOURCE)
    topview = _sys_entry(TOPVIEW)
    a, b = _draft_entry("a"), _draft_entry("b")
    result = merge_entries([a, plate, b, topview], drop_sources={SCENE_PLATE_SOURCE})
    assert result == [a, b, topview]


def test_merge_entries_appends_copies():
    entry = _sys_entry(SCENE_PLATE_SOURCE)
    result = merge_entries([], drop_sources={SCENE_PLATE_SOURCE}, append=[entry])
    assert result == [entry]
    result[0]["url"] = "mutated"
    assert entry["url"] == "http://x/sys.png"  # 追加的是拷贝，原条目不受影响


def test_merge_entries_accepts_json_string_input():
    entry = _sys_entry(SCENE_PLATE_SOURCE)
    result = merge_entries('[{"url": "a"}]', drop_sources={SCENE_PLATE_SOURCE}, append=[entry])
    assert result == [{"url": "a"}, entry]


# ==================== merge_published_entries（入库发布边界表） ====================

def test_publish_db_topview_draft_empty_keeps_system():
    t = _sys_entry(TOPVIEW)
    assert merge_published_entries([t], []) == [t]


def test_publish_db_only_system_draft_missing_returns_system():
    # 调用方对缺键根本不调合并；这里验证合并函数自身容错（结果恰好等于 DB 原样）。
    p = _sys_entry(ReferenceImagesConstants.SCENE_PLATE_SOURCE)
    t = _sys_entry(TOPVIEW)
    assert merge_published_entries([p, t], None) == [p, t]


def test_publish_db_with_draft_entry_draft_missing_guard_is_caller_duty():
    # DB 独有的草稿条目 A 不会被无键文件抹掉——靠调用方「缺键不写」守卫，
    # 合并函数直接喂 None 只保留系统条目（见 tests/api 的 build_location_publish_fields 用例）。
    a = _draft_entry("a")
    t = _sys_entry(TOPVIEW)
    assert merge_published_entries([a, t], None) == [t]


def test_publish_draft_entries_flow_through_system_appended_last():
    t = _sys_entry(TOPVIEW)
    a, b = _draft_entry("a"), _draft_entry("b")
    assert merge_published_entries([t], [a, b]) == [a, b, t]


def test_publish_stale_system_copy_in_draft_ignored_db_wins():
    t_new = _sys_entry(TOPVIEW, url="http://x/new.png")
    t_old = _sys_entry(TOPVIEW, url="http://x/old.png")
    a = _draft_entry("a")
    assert merge_published_entries([t_new], [t_old, a]) == [a, t_new]


def test_publish_empty_db_draft_entry():
    a = _draft_entry("a")
    assert merge_published_entries([], [a]) == [a]


def test_publish_draft_deletion_propagates_system_kept():
    t = _sys_entry(TOPVIEW)
    a = _draft_entry("a")
    assert merge_published_entries([a, t], []) == [t]


def test_publish_multiple_system_entries_keep_db_order():
    p = _sys_entry(ReferenceImagesConstants.SCENE_PLATE_SOURCE)
    t = _sys_entry(TOPVIEW)
    assert merge_published_entries([t, p], []) == [t, p]


# ==================== 常量一致性 ====================

def test_system_entry_sources_match_source_constants():
    assert ReferenceImagesConstants.SYSTEM_ENTRY_SOURCES == frozenset({
        ReferenceImagesConstants.SCENE_PLATE_SOURCE,
        ReferenceImagesConstants.SCENE_TOPVIEW_SOURCE,
        StoryboardAutoGenerateConstants.SCENE_PHOTO_TOPVIEW_SOURCE,
        StoryboardAutoGenerateConstants.SCENE_WIDE_SOURCE,
    })


def test_scene_plate_cache_module_names_match_constants():
    assert SCENE_PLATE_SOURCE == ReferenceImagesConstants.SCENE_PLATE_SOURCE
    assert SCENE_TOPVIEW_SOURCE == ReferenceImagesConstants.SCENE_TOPVIEW_SOURCE


# ==================== 薄封装等价 ====================

def test_merge_bucket_plate_drops_own_source_keeps_others():
    old_plate = _sys_entry(SCENE_PLATE_SOURCE, url="http://x/old-plate.png")
    topview = _sys_entry(TOPVIEW)
    a = _draft_entry("a")
    new_plate = _sys_entry(SCENE_PLATE_SOURCE, url="http://x/new-plate.png")
    assert merge_bucket_plate([a, old_plate, topview], new_plate) == [a, topview, new_plate]


def test_merge_bucket_plate_accepts_json_string():
    old_plate = _sys_entry(SCENE_PLATE_SOURCE, url="http://x/old.png")
    new_plate = _sys_entry(SCENE_PLATE_SOURCE, url="http://x/new.png")
    raw = json_dumps([old_plate, _draft_entry("a")])
    assert merge_bucket_plate(raw, new_plate) == [_draft_entry("a"), new_plate]


def test_merge_scene_photo_topview_drops_own_source_keeps_plate():
    old_top = _sys_entry(TOPVIEW, url="http://x/old-top.png")
    plate = _sys_entry(SCENE_PLATE_SOURCE)
    a = _draft_entry("a")
    new_top = _sys_entry(TOPVIEW, url="http://x/new-top.png")
    assert merge_scene_photo_topview([a, old_top, plate], new_top) == [a, plate, new_top]


def test_merge_scene_photo_topview_accepts_json_string():
    old_top = _sys_entry(TOPVIEW, url="http://x/old.png")
    plate = _sys_entry(SCENE_PLATE_SOURCE)
    new_top = _sys_entry(TOPVIEW, url="http://x/new.png")
    raw = json_dumps([old_top, plate])
    assert merge_scene_photo_topview(raw, new_top) == [plate, new_top]


def json_dumps(items):
    return json.dumps(items, ensure_ascii=False)
