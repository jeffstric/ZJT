"""场景 3D 空间删除（DELETE /api/locations/{id}/spatial）与 PUT 世界保存
通道退役的单元测试（GLB 唯一权威改造 §30）。

守护点：
- 删除 = glb_url / anchor_json + 退役中的体块世界三件套
  （three_scene_code / three_scene_code_initial / entrances）整体回到 NULL；
  GLB 绑定是「有 3D 空间」判定的现行权威；
- 不碰 reference_yaw / reference_images（场景照片资产）；
- 仅创建者可删；场景不存在 404；幂等（本就无空间 cleared=false）；
- PUT /api/locations/{id} 的 three_scene_code 通道已退役：非空 400 拒绝
  （防止旧客户端写出第二权威），传空/纯空白 = 忽略（不再清空世界列）。
"""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

import server
from server import delete_location_spatial, update_location
from services.storyboard_spatial.three_code import cleared_world_fields

WORLD = "startScene('保安更衣室');\nmakeStage('地面', 4, 6, 0, 0, {h: 0.06});"
GLB_URL = "http://testserver/upload/scene/glb/scene_glb_test.glb"
CLEAR_CALL = {
    "glb_url": None,
    "anchor_json": None,
    "three_scene_code": None,
    "three_scene_code_initial": None,
    "entrances": None,
}


def _location(*, user_id=1, code=WORLD, initial=WORLD,
              glb_url=None, anchor_json=None):
    """模拟 location 行；to_dict 与 model/location.py 同口径（entrances 字符串转 list）。"""
    def to_dict():
        return {
            "id": 10,
            "world_id": 3,
            "name": "保安更衣室",
            "user_id": user_id,
            "glb_url": glb_url,
            "anchor_json": anchor_json,
            "three_scene_code": code,
            "three_scene_code_initial": initial,
            "entrances": None,
            "reference_yaw": 4.48,
        }
    return SimpleNamespace(
        id=10, world_id=3, name="保安更衣室", user_id=user_id,
        glb_url=glb_url, anchor_json=anchor_json,
        three_scene_code=code, three_scene_code_initial=initial,
        entrances=None, reference_yaw=4.48, to_dict=to_dict,
    )


def _delete(row, *, request_user_id=1):
    """直接调用接口协程：get_by_id 两次（删除前读行 / 删除后回读）都返回同一行。"""
    with patch.object(server.LocationModel, "get_by_id", return_value=row), \
         patch.object(server.LocationModel, "update", return_value=1) as update_mock:
        resp = asyncio.run(
            delete_location_spatial(10, auth_token=None, user_id=request_user_id))
    return resp, update_mock


def test_cleared_world_fields_covers_glb_and_world_trinity():
    fields = cleared_world_fields()
    assert fields == CLEAR_CALL
    # 场景照片资产不在删除范围内
    assert "reference_yaw" not in fields
    assert "reference_images" not in fields
    assert "reference_image" not in fields


def test_delete_clears_glb_and_world_trinity_for_owner():
    resp, update_mock = _delete(_location())
    assert resp.status_code == 200
    body = json.loads(resp.body)
    assert body["code"] == 0
    assert body["world_updated"] is True
    assert body["cleared"] is True
    assert update_mock.call_args.kwargs == CLEAR_CALL


def test_delete_clears_glb_bound_scene_without_world_code():
    """GLB 是唯一权威：纯 GLB 场景（无体块世界码）也判定「有 3D 空间」并解绑。"""
    resp, update_mock = _delete(
        _location(code=None, initial=None, glb_url=GLB_URL))
    assert resp.status_code == 200
    body = json.loads(resp.body)
    assert body["cleared"] is True
    assert update_mock.call_args.kwargs == CLEAR_CALL


def test_delete_is_idempotent_when_no_spatial():
    resp, update_mock = _delete(_location(code=None, initial=None))
    assert resp.status_code == 200
    body = json.loads(resp.body)
    assert body["cleared"] is False
    assert update_mock.call_args.kwargs == CLEAR_CALL


def test_delete_rejects_non_owner_without_writing():
    resp, update_mock = _delete(_location(user_id=2), request_user_id=1)
    assert resp.status_code == 403
    update_mock.assert_not_called()


def test_delete_missing_location_404():
    resp, update_mock = _delete(None)
    assert resp.status_code == 404
    update_mock.assert_not_called()


def test_delete_without_user_id_header_is_400():
    with patch.object(server.LocationModel, "get_by_id", return_value=_location()), \
         patch.object(server.LocationModel, "update", return_value=1) as update_mock, \
         pytest.raises(HTTPException) as exc_info:
        asyncio.run(delete_location_spatial(10, auth_token=None, user_id=None))
    assert exc_info.value.status_code == 400
    update_mock.assert_not_called()


def _put(three_scene_code, row):
    with patch.object(server.LocationModel, "get_by_id", return_value=row), \
         patch.object(server.LocationModel, "update", return_value=1) as update_mock:
        resp = asyncio.run(update_location(
            10,
            name=None, parent_id=None, description=None,
            three_scene_code=three_scene_code,
            reference_image=None,
            reference_images_labels=None, reference_images_angles=None,
            reference_images_files=None, reference_images_existing_urls=None,
            auth_token=None, user_id=1,
        ))
    return resp, update_mock


def test_put_non_empty_world_code_rejected_400():
    """世界代码保存通道退役（§30）：旧客户端传世界代码显式拒绝，不落库。"""
    resp, update_mock = _put(WORLD, _location(code=None, initial=None))
    assert resp.status_code == 400
    body = json.loads(resp.body)
    assert body["error_code"] == "world_code_channel_retired"
    assert "scene-asset" in body["message"]
    update_mock.assert_not_called()


def test_put_crlf_world_code_also_rejected():
    """浏览器 FormData 的 CRLF 变体不能绕过退役拒绝。"""
    resp, update_mock = _put(WORLD.replace("\n", "\r\n"), _location())
    assert resp.status_code == 400
    assert json.loads(resp.body)["error_code"] == "world_code_channel_retired"
    update_mock.assert_not_called()


def test_put_empty_world_code_is_ignored_not_cleared():
    """旧「传空 = 删除 3D 空间」语义已迁移到 DELETE /spatial：PUT 传空只忽略。"""
    resp, update_mock = _put("   \n ", _location())
    assert resp.status_code == 200
    body = json.loads(resp.body)
    # 无字段可更新 → 不写库；也不再有 world_updated / world_warnings
    assert "world_updated" not in body
    assert "world_warnings" not in body
    update_mock.assert_not_called()


def test_put_none_world_code_still_updates_other_fields():
    """不带 three_scene_code（None）时名称/描述更新不受退役逻辑影响。"""
    with patch.object(server.LocationModel, "get_by_id", return_value=_location()), \
         patch.object(server.LocationModel, "update", return_value=1) as update_mock:
        resp = asyncio.run(update_location(
            10,
            name="新名字", parent_id=None, description=None,
            three_scene_code=None,
            reference_image=None,
            reference_images_labels=None, reference_images_angles=None,
            reference_images_files=None, reference_images_existing_urls=None,
            auth_token=None, user_id=1,
        ))
    assert resp.status_code == 200
    assert update_mock.call_args.kwargs == {"name": "新名字"}


def test_unify_code_newlines_keeps_lf_and_strips_fence():
    from services.storyboard_spatial.three_code import unify_code_newlines

    assert unify_code_newlines("```js\na;\r\nb;\r```") == "a;\nb;"
    assert unify_code_newlines(None) == ""
    assert unify_code_newlines("a;\nb;") == "a;\nb;"