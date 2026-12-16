"""StoryboardSceneModel.patch_prompt_json 原子补丁测试。

守护 prompt_json lost update 修复：3D 空间代码补建落库从「读旧 dict 整列写回」
收敛为单条 SQL 的 JSON_SET 原子补丁（参照 StoryboardModel.patch_config_json），
读取后并发的底图/用户编辑等修改不再被覆盖。
"""
from unittest.mock import patch

import pytest

from model.storyboard_scene import StoryboardSceneModel


def _captured_sql(fake_execute):
    sql, params = fake_execute.call_args.args
    return sql, params


def test_patch_uses_json_set_with_coalesce_and_cast():
    with patch("model.storyboard_scene.execute_update", return_value=1) as fake:
        affected = StoryboardSceneModel.patch_prompt_json(
            7, {"three_scene_code": "setCamera(0, 1.6, 3, 0, 1.4, 0, 50);"})
    sql, params = _captured_sql(fake)
    assert affected == 1
    # NULL 兜底：prompt_json 为 NULL 时从空对象起步，不会整列写成 NULL
    assert "prompt_json = JSON_SET(COALESCE(prompt_json, JSON_OBJECT())" in sql
    assert "%s, CAST(%s AS JSON)" in sql
    assert sql.strip().endswith("WHERE id = %s")
    # 路径与 json.dumps 后的值成对出现，record_id 在最后
    assert params[0] == "$.three_scene_code"
    assert params[1] == '"setCamera(0, 1.6, 3, 0, 1.4, 0, 50);"'
    assert params[-1] == 7


def test_patch_both_allowed_keys_and_user_id_in_one_statement():
    with patch("model.storyboard_scene.execute_update", return_value=1) as fake:
        StoryboardSceneModel.patch_prompt_json(
            7,
            {"three_scene_code": "code", "three_scene_code_initial": "code"},
            last_modified_user_id=3,
        )
    sql, params = _captured_sql(fake)
    assert sql.count("CAST(%s AS JSON)") == 2
    assert "$.three_scene_code" in params
    assert "$.three_scene_code_initial" in params
    # last_modified_user_id 同语句更新（不另发第二条 SQL）
    assert "last_modified_user_id = %s" in sql
    assert params[-2] == 3
    assert params[-1] == 7
    fake.assert_called_once()


def test_patch_rejects_unknown_keys():
    with patch("model.storyboard_scene.execute_update") as fake:
        with pytest.raises(ValueError):
            StoryboardSceneModel.patch_prompt_json(7, {"scene_desc": "x"})
        with pytest.raises(ValueError):
            StoryboardSceneModel.patch_prompt_json(
                7, {"three_scene_code": "c", "location": {"id": 1}})
    fake.assert_not_called()


def test_patch_without_user_id_does_not_touch_column():
    with patch("model.storyboard_scene.execute_update", return_value=1) as fake:
        StoryboardSceneModel.patch_prompt_json(7, {"three_scene_code": "c"})
    sql, params = _captured_sql(fake)
    assert "last_modified_user_id" not in sql
    assert params == ("$.three_scene_code", '"c"', 7)


def test_zero_affected_rows_is_idempotent_not_error():
    # MySQL 同值更新 affected=0：可能只是幂等重写，不报错、原样返回 0
    with patch("model.storyboard_scene.execute_update", return_value=0) as fake:
        affected = StoryboardSceneModel.patch_prompt_json(7, {"three_scene_code": "c"})
    assert affected == 0
    fake.assert_called_once()


def test_empty_updates_short_circuits():
    with patch("model.storyboard_scene.execute_update") as fake:
        affected = StoryboardSceneModel.patch_prompt_json(7, {})
    assert affected == 0
    fake.assert_not_called()


# ---- patch_prompt_json_if_unchanged（异步 3D 写回保护，2026-12-11）----

def test_guarded_patch_where_and_param_order():
    with patch("model.storyboard_scene.execute_update", return_value=1) as fake:
        affected = StoryboardSceneModel.patch_prompt_json_if_unchanged(
            7,
            {"three_scene_code": "code", "location_diagnostics": [{"code": "x"}]},
            "2026-12-11 10:00:00",
            last_modified_user_id=3,
            video_prompt="【机位朝向与背景】段",
        )
    sql, params = _captured_sql(fake)
    assert affected == 1
    # 乐观并发校验：update_at 快照不匹配返回 0（scene_modified）
    assert sql.strip().endswith("WHERE id = %s AND update_at = %s")
    assert "$.three_scene_code" in params
    assert "$.location_diagnostics" in params
    assert sql.count("video_prompt = %s") == 1
    assert "【机位朝向与背景】段" in params
    # 顺序：路径/值对 → video_prompt → user_id → id → expected_update_at
    # （WHERE id = %s AND update_at = %s，参数必须与占位符同序；顺序写反会让
    #   id 绑时间戳、update_at 绑主键，WHERE 永不匹配 → 写回恒报 scene_modified）
    assert params[-4] == "【机位朝向与背景】段"
    assert params[-3] == 3
    assert params[-2] == 7
    assert params[-1] == "2026-12-11 10:00:00"
    fake.assert_called_once()


def test_guarded_patch_rejects_keys_outside_whitelist():
    with patch("model.storyboard_scene.execute_update") as fake:
        with pytest.raises(ValueError):
            StoryboardSceneModel.patch_prompt_json_if_unchanged(
                7, {"scene_desc": "x"}, "2026-12-11 10:00:00")
    fake.assert_not_called()


def test_guarded_patch_without_snapshot_degrades_to_plain_patch():
    with patch("model.storyboard_scene.execute_update", return_value=1) as fake:
        affected = StoryboardSceneModel.patch_prompt_json_if_unchanged(
            7, {"three_scene_code": "c"}, None)
    sql, params = _captured_sql(fake)
    assert affected == 1
    assert "update_at" not in sql
    assert params == ("$.three_scene_code", '"c"', 7)


def test_guarded_patch_without_snapshot_still_writes_video_prompt():
    with patch("model.storyboard_scene.execute_update", return_value=1) as fake:
        StoryboardSceneModel.patch_prompt_json_if_unchanged(
            7, {"three_scene_code": "c"}, "", video_prompt="vp")
    assert fake.call_count == 2
    first_sql = fake.call_args_list[0].args[0]
    second_sql, second_params = fake.call_args_list[1].args
    assert "video_prompt" not in first_sql
    assert second_sql == "UPDATE storyboard_scene SET video_prompt = %s WHERE id = %s"
    assert second_params == ("vp", 7)


# ---- patch_prompt_json_keys（PUT /scene/{id}/prompt 任意键，2026-12-11）----

def test_patch_json_keys_allows_any_valid_key():
    with patch("model.storyboard_scene.execute_update", return_value=1) as fake:
        affected = StoryboardSceneModel.patch_prompt_json_keys(
            7,
            {"opening_frame_description": "近景：……", "scene_detail": "细节"},
            last_modified_user_id=3,
        )
    sql, params = _captured_sql(fake)
    assert affected == 1
    assert "$.opening_frame_description" in params
    assert "$.scene_detail" in params
    assert params[-2] == 3 and params[-1] == 7


def test_patch_json_keys_rejects_invalid_key_names():
    with patch("model.storyboard_scene.execute_update") as fake:
        with pytest.raises(ValueError):
            StoryboardSceneModel.patch_prompt_json_keys(7, {"a-b": 1})
        with pytest.raises(ValueError):
            StoryboardSceneModel.patch_prompt_json_keys(7, {"1x": 1})
        with pytest.raises(ValueError):
            StoryboardSceneModel.patch_prompt_json_keys(7, {123: "x"})
        with pytest.raises(ValueError):
            StoryboardSceneModel.patch_prompt_json_keys(7, {"$gt": 1})
    fake.assert_not_called()


def test_patch_json_keys_empty_updates_short_circuits():
    with patch("model.storyboard_scene.execute_update") as fake:
        assert StoryboardSceneModel.patch_prompt_json_keys(7, {}) == 0
    fake.assert_not_called()
