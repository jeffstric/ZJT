"""场景 3D 空间删除（DELETE /api/locations/{id}/spatial）与「世界代码清空」
保存路径的单元测试（location_3d_space_design.md §4.5）。

守护点：
- 删除 = three_scene_code / three_scene_code_initial / entrances 三字段整体回到
  NULL（只清 three_scene_code 会让旧初始副本占住「仅首次写入」判定，
  「返回初始」恢复出已删除的旧世界；旧门位登记被对面图生成读到）；
- 不碰 reference_yaw / reference_images（场景照片资产）；
- 仅创建者可删；场景不存在 404；幂等（本就无世界 cleared=false）；
- PUT /api/locations/{id} 的 three_scene_code 传空走同一语义。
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
CLEAR_CALL = {
    "three_scene_code": None,
    "three_scene_code_initial": None,
    "entrances": None,
}


def _location(*, user_id=1, code=WORLD, initial=WORLD):
    """模拟 location 行；to_dict 与 model/location.py 同口径（entrances 字符串转 list）。"""
    def to_dict():
        entrances = None
        return {
            "id": 10,
            "world_id": 3,
            "name": "保安更衣室",
            "user_id": user_id,
            "three_scene_code": code,
            "three_scene_code_initial": initial,
            "entrances": entrances,
            "reference_yaw": 4.48,
        }
    return SimpleNamespace(
        id=10, world_id=3, name="保安更衣室", user_id=user_id,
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


def test_cleared_world_fields_only_touch_world_trinity():
    fields = cleared_world_fields()
    assert fields == CLEAR_CALL
    # 场景照片资产不在删除范围内
    assert "reference_yaw" not in fields
    assert "reference_images" not in fields
    assert "reference_image" not in fields


def test_delete_clears_world_trinity_for_owner():
    resp, update_mock = _delete(_location())
    assert resp.status_code == 200
    body = json.loads(resp.body)
    assert body["code"] == 0
    assert body["world_updated"] is True
    assert body["cleared"] is True
    assert update_mock.call_args.kwargs == CLEAR_CALL


def test_delete_is_idempotent_when_no_world():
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


def test_put_empty_world_code_clears_world_trinity():
    """编辑器清空世界代码后保存 = 删除 3D 空间（旧实现只清 three_scene_code）。"""
    resp, update_mock = _put("   \n ", _location())
    assert resp.status_code == 200
    body = json.loads(resp.body)
    assert body["world_updated"] is True
    assert update_mock.call_args.kwargs == CLEAR_CALL
    assert any(w["code"] == "location_world_missing" for w in body["world_warnings"])


def test_put_non_empty_world_code_keeps_initial_and_entrances_in_sync():
    row = _location(code=None, initial=None)
    resp, update_mock = _put(WORLD + "\nsetCamera(0, 1.6, -2.6, 0, 1.3, 2.5, 45);", row)
    assert resp.status_code == 200
    kwargs = update_mock.call_args.kwargs
    saved = kwargs["three_scene_code"]
    assert "startScene(" in saved and "setAnchor('default'" in saved
    assert kwargs["three_scene_code_initial"] == saved
    assert isinstance(kwargs["entrances"], str)  # 门位登记 JSON 数组
    assert json.loads(kwargs["entrances"]) == []  # 只有地面、无封闭房间 → 无门位候选


def test_put_stores_lf_newlines():
    """浏览器 FormData 把文本字段换行统一成 CRLF；落库必须归一成 LF，否则
    编辑器再次打开时 textarea（恒 LF）与库中代码逐字不等，一打开就误判
    「有未保存修改」、「返回初始」也认不出已是初始。"""
    crlf_code = WORLD.replace("\n", "\r\n") + "\r\nsetCamera(0, 1.6, -2.6, 0, 1.3, 2.5, 45);\r\n"
    resp, update_mock = _put(crlf_code, _location(code=None, initial=None))
    assert resp.status_code == 200
    kwargs = update_mock.call_args.kwargs
    for field in ("three_scene_code", "three_scene_code_initial"):
        assert "\r" not in kwargs[field]
    assert kwargs["three_scene_code"].startswith("startScene('保安更衣室');\nmakeStage(")
    # 3 条原始语句（startScene / makeStage / setCamera）+ 服务端追加的 2 条锚点 = 5 行 4 个换行
    assert kwargs["three_scene_code"].count("\n") == 4


def test_unify_code_newlines_keeps_lf_and_strips_fence():
    from services.storyboard_spatial.three_code import unify_code_newlines

    assert unify_code_newlines("```js\na;\r\nb;\r```") == "a;\nb;"
    assert unify_code_newlines(None) == ""
    assert unify_code_newlines("a;\nb;") == "a;\nb;"
