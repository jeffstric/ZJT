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
