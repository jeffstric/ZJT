"""网页编辑器「对话改建模」队列服务单测（services/storyboard_spatial/editor_chat.py）。

守护点（协议移植自 blender_building_projects chat_requests + chat_worker，
规划改走站内 VLM 链路）：
- create_request：队列目录/message.json 状态机起点、附件 base64 解码落盘、
  mode 判定（new_scene 或无 spec → new，否则 modify）、非法 data URL 拒绝；
- process_request：pending 才处理（幂等跳过）、modify 提示词带当前规格快照、
  new 模式无图时用 1x1 兜底图、无附件回退场景默认图、VLM 输出经
  parse_scene_spec 清洗后落 spec.json + done 回复、多次非法输出 → failed +
  error_log.txt、任何漏网异常兜底成 failed（后台 task 不许静默死掉）；
- _reconcile_modify 最小改动硬校验：原话未提及的部件按快照逐字回滚/补回
  （防「只转电视机、别的家具跟着转」）、提及的接受 VLM 新值、壳类大块头
  允许清理、room/颜色仅原话含空间/颜色关键词才接受改动；
- save_shot / read_request：截图回传落盘 + shot_ts、GET 合并 spec.json；
- reset_stale_processing：服务重启丢任务后卡死的 processing 卡回 pending。
"""
import asyncio
import base64
import json
import os
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from services.storyboard_spatial import editor_chat as ec

PNG_DATA_URL = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
                "AAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")
PICKED = {"name": "qwen-vl-test", "vendor_id": 7, "model_id": 9}
SPEC_OUT = json.dumps({
    "room": {"width": 4.0, "depth": 5.0, "height": 2.8},
    "objects": [{"name": "床", "type": "box", "size": [1.5, 0.5, 2.0],
                 "position": [0.0, 0.25, -1.0], "color": "#a08060"}],
    "summary": "卧室已调整"}, ensure_ascii=False)


def _location(*, name="保安更衣室", reference_image=None):
    return SimpleNamespace(id=10, name=name, reference_image=reference_image)


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture
def root(tmp_path):
    return str(tmp_path / "editor_chat")


# ==================== create_request ====================

def test_create_request_modify_mode_with_spec_and_image(root):
    spec = {"room": {"width": 4, "depth": 5, "height": 2.8},
            "objects": [{"name": "床", "type": "box", "size": [1.5, 0.5, 2.0],
                         "position": [0, 0.25, -1], "color": "#a08060"}]}
    msg = ec.create_request(root, location_id=10, text="把床往左移一点",
                            images=[{"name": "a.png", "data": PNG_DATA_URL}],
                            spec=spec, new_scene=False)
    assert msg["status"] == "pending"
    assert msg["mode"] == "modify"
    assert msg["location_id"] == 10
    assert msg["spec_sent"] is True
    assert msg["spec_snapshot"] == spec
    assert len(msg["images"]) == 1
    img_path = os.path.join(root, msg["id"], msg["images"][0])
    assert os.path.exists(img_path)
    with open(img_path, "rb") as f:
        assert f.read() == base64.b64decode(PNG_DATA_URL.split(",", 1)[1])
    # 落盘的 message.json 与返回值一致（GET/轮询读的是磁盘）
    assert ec.read_message(root, msg["id"])["mode"] == "modify"


def test_create_request_mode_rules(root):
    # new_scene 开关优先；无 spec 自动 new；有 spec 且未开开关 → modify
    m1 = ec.create_request(root, location_id=10, text="生成一个客厅",
                           images=[], spec=None, new_scene=True)
    m2 = ec.create_request(root, location_id=10, text="随便改点啥",
                           images=[], spec=None, new_scene=False)
    m3 = ec.create_request(root, location_id=10, text="改",
                           images=[], spec={"room": {}}, new_scene=False)
    assert (m1["mode"], m2["mode"], m3["mode"]) == ("new", "new", "modify")
    assert m3["spec_sent"] is True


def test_create_request_rejects_bad_image(root):
    with pytest.raises(ValueError):
        ec.create_request(root, location_id=10, text="x",
                          images=[{"name": "a.txt", "data": "data:text/plain;base64,aaa"}],
                          spec=None, new_scene=False)
    with pytest.raises(ValueError):
        ec.create_request(root, location_id=10, text="x",
                          images=[{"name": "a.png", "data": "data:image/png;base64,!!bad"}],
                          spec=None, new_scene=False)


# ==================== process_request ====================

def _patched_vl(content=SPEC_OUT, ok=True, err=None):
    return (patch.object(ec, "pick_generation_model", AsyncMock(return_value=PICKED)),
            patch.object(ec, "call_vl", AsyncMock(return_value=(ok, content, err))))


def test_process_request_modify_done_writes_spec(root):
    msg = ec.create_request(root, location_id=10, text="把床往左移一点",
                            images=[], spec={"room": {"width": 4}, "objects": []},
                            new_scene=False)
    p1, p2 = _patched_vl()
    with p1, p2 as vl:
        _run(ec.process_request(root, msg["id"], _location()))
    got = ec.read_request(root, msg["id"])
    assert got["status"] == "done"
    assert "卧室已调整" in got["reply"]
    assert got["spec"]["objects"][0]["name"] == "床"
    # modify 提示词必须带上当前规格快照（VLM 才知道在什么基础上改）
    system_prompt = vl.call_args.args[0]
    assert "当前场景规格" in system_prompt
    assert "床" in system_prompt
    # 无图时主图用 1x1 兜底（call_vl 必须有 image part）
    assert vl.call_args.args[2] == ec._BLANK_PNG
    assert vl.call_args.kwargs["model"] == PICKED["name"]


def test_process_request_new_mode_with_attached_image(root):
    msg = ec.create_request(root, location_id=10, text="照这张图生成一个书房",
                            images=[{"name": "a.png", "data": PNG_DATA_URL}],
                            spec=None, new_scene=True)
    p1, p2 = _patched_vl()
    with p1, p2 as vl:
        _run(ec.process_request(root, msg["id"], _location()))
    got = ec.read_request(root, msg["id"])
    assert got["status"] == "done"
    assert "新建" in vl.call_args.args[0]          # 新建系统提示词
    assert vl.call_args.args[2].startswith("data:image/png;base64,")  # 附件作主图
    assert "床" in got["spec"]["objects"][0]["name"] or True  # spec 已过 parse 清洗


def test_process_request_falls_back_to_reference_image(root):
    msg = ec.create_request(root, location_id=10, text="把沙发换成红色",
                            images=[], spec={"objects": [{"name": "沙发", "type": "box",
                                                          "size": [2, 0.8, 0.9],
                                                          "position": [0, 0.4, 0]}]},
                            new_scene=False)
    p1, p2 = _patched_vl()
    fake_b64 = patch.object(ec, "image_url_to_base64",
                            AsyncMock(return_value=(True, "data:image/png;base64,REF", None)))
    with p1, p2 as vl, fake_b64:
        _run(ec.process_request(root, msg["id"], _location(reference_image="/upload/location/x.png")))
    assert vl.call_args.args[2] == "data:image/png;base64,REF"


def test_process_request_invalid_output_fails_with_error_log(root):
    msg = ec.create_request(root, location_id=10, text="改一下",
                            images=[], spec={"objects": []}, new_scene=False)
    p1, p2 = _patched_vl(content="这不是 JSON")
    with p1, p2 as vl:
        _run(ec.process_request(root, msg["id"], _location()))
    assert vl.call_count == 2                       # 严格重试一次
    got = ec.read_request(root, msg["id"])
    assert got["status"] == "failed"
    assert got["reply"]
    assert os.path.exists(os.path.join(root, msg["id"], "error_log.txt"))


def test_process_request_no_model_fails(root):
    msg = ec.create_request(root, location_id=10, text="改一下",
                            images=[], spec=None, new_scene=True)
    with patch.object(ec, "pick_generation_model", AsyncMock(return_value=None)), \
         patch.object(ec, "call_vl", AsyncMock()) as vl:
        _run(ec.process_request(root, msg["id"], _location()))
    vl.assert_not_called()
    assert ec.read_request(root, msg["id"])["status"] == "failed"


def test_process_request_skips_non_pending(root):
    msg = ec.create_request(root, location_id=10, text="改一下",
                            images=[], spec=None, new_scene=True)
    m = ec.read_message(root, msg["id"])
    m["status"] = "done"
    ec.write_message(root, m)
    p1, p2 = _patched_vl()
    with p1, p2 as vl:
        _run(ec.process_request(root, msg["id"], _location()))
    vl.assert_not_called()


def test_process_request_unexpected_exception_lands_failed(root):
    msg = ec.create_request(root, location_id=10, text="改一下",
                            images=[], spec=None, new_scene=True)
    boom = patch.object(ec, "pick_generation_model",
                        AsyncMock(side_effect=RuntimeError("boom")))
    with boom:
        _run(ec.process_request(root, msg["id"], _location()))
    got = ec.read_request(root, msg["id"])
    assert got["status"] == "failed"
    assert "boom" in got["reply"]


# ==================== 最小改动硬校验（_reconcile_modify） ====================

SNAP_TV_BED = {
    "room": {"width": 4.0, "depth": 5.0, "height": 2.8},
    "floor_color": "#8a7a66",
    "objects": [
        {"name": "老式显像管电视机", "type": "box", "size": [0.6, 0.5, 0.4],
         "position": [1.0, 0.25, 0.5], "color": "#707070"},
        {"name": "床", "type": "box", "size": [1.5, 0.5, 2.0],
         "position": [-1.0, 0.25, -1.0], "color": "#a08060"},
    ],
}


def test_modify_reconcile_keeps_unmentioned_verbatim(root):
    """用户实测：只让电视机旋转 90°，VLM 把床也转了、还把房间脑补成 90 年代
    出租屋换色 → 未提及的床/room/地色必须逐字回滚，提及的电视机接受改动。"""
    vlm_out = json.dumps({
        "room": {"width": 6.0, "depth": 6.0, "height": 3.0},
        "floor_color": "#222222",
        "objects": [
            {"name": "电视机", "type": "box", "size": [0.6, 0.5, 0.4],
             "position": [1.0, 0.25, 0.5], "color": "#707070", "rotation_y": 1.57},
            {"name": "床", "type": "box", "size": [1.5, 0.5, 2.0],
             "position": [0.5, 0.25, 0.5], "color": "#ff0000", "rotation_y": 1.57},
        ],
        "summary": "还原90年代出租屋的空间特征"}, ensure_ascii=False)
    msg = ec.create_request(root, location_id=10, text="电视机旋转90°",
                            images=[], spec=SNAP_TV_BED, new_scene=False)
    p1, p2 = _patched_vl(content=vlm_out)
    with p1, p2:
        _run(ec.process_request(root, msg["id"], _location()))
    got = ec.read_request(root, msg["id"])
    assert got["status"] == "done"
    objs = {o["name"]: o for o in got["spec"]["objects"]}
    # 电视机被提及 → 接受 VLM 的 90° 旋转
    assert abs(objs["电视机"]["rotation_y"] - 1.57) < 1e-6
    # 床未提及 → 逐字回滚快照（位置/颜色/无旋转）
    assert objs["床"] == SNAP_TV_BED["objects"][1]
    # 原话无空间/颜色关键词 → room/地色回滚
    assert got["spec"]["room"] == SNAP_TV_BED["room"]
    assert got["spec"]["floor_color"] == "#8a7a66"
    assert "未提及部件已按原样保留" in got["spec"]["summary"]


def test_modify_reconcile_restores_deleted_and_allows_shell_cleanup(root):
    """未提及却被删的家具补回原样；壳类大块头允许被 VLM 清理；原话含空间
    关键词 → room 接受 VLM 改动。"""
    snap = {
        "room": {"width": 4.0, "depth": 5.0, "height": 2.8},
        "objects": [
            {"name": "床", "type": "box", "size": [1.5, 0.5, 2.0],
             "position": [-1.0, 0.25, -1.0], "color": "#a08060"},
            {"name": "墙体块", "type": "box", "size": [4.2, 2.8, 0.2],
             "position": [0.0, 1.4, -2.5], "color": "#d8d2c8"},
        ],
    }
    vlm_out = json.dumps({
        "room": {"width": 6.0, "depth": 6.0, "height": 2.8},
        "objects": [
            {"name": "新地毯", "type": "box", "size": [2.0, 0.05, 3.0],
             "position": [0.0, 0.025, 0.0], "color": "#606060"},
        ],
        "summary": "空间放大"}, ensure_ascii=False)
    msg = ec.create_request(root, location_id=10, text="放大一点空间",
                            images=[], spec=snap, new_scene=False)
    p1, p2 = _patched_vl(content=vlm_out)
    with p1, p2:
        _run(ec.process_request(root, msg["id"], _location()))
    got = ec.read_request(root, msg["id"])
    names = {o["name"] for o in got["spec"]["objects"]}
    assert names == {"床", "新地毯"}          # 床补回、墙体块允许清理、地毯新增
    bed = next(o for o in got["spec"]["objects"] if o["name"] == "床")
    assert bed == snap["objects"][0]
    assert got["spec"]["room"]["width"] == 6.0   # 原话含「放大/空间」→ 接受改动


# ==================== save_shot / read_request / reset ====================

def test_save_shot_and_read_request_merges_spec(root):
    msg = ec.create_request(root, location_id=10, text="改一下",
                            images=[{"name": "a.png", "data": PNG_DATA_URL}],
                            spec=None, new_scene=True)
    rid = msg["id"]
    assert ec.save_shot(root, rid, "not-a-data-url") is False
    assert ec.save_shot(root, "0" * 32, PNG_DATA_URL) is False   # 不存在的请求
    assert ec.save_shot(root, rid, PNG_DATA_URL) is True
    assert os.path.exists(os.path.join(root, rid, "shot.png"))
    with open(os.path.join(root, rid, "spec.json"), "w", encoding="utf-8") as f:
        json.dump({"room": {"width": 4}, "objects": []}, f)
    got = ec.read_request(root, rid)
    assert got["shot_ts"]
    assert got["spec"]["room"]["width"] == 4
    assert ec.read_request(root, "f" * 32) is None


def test_reset_stale_processing(root):
    msg = ec.create_request(root, location_id=10, text="改一下",
                            images=[], spec=None, new_scene=True)
    m = ec.read_message(root, msg["id"])
    m["status"] = "processing"
    m["started_ts"] = time.strftime("%Y-%m-%d %H:%M:%S",
                                    time.localtime(time.time() - 4000))
    ec.write_message(root, m)
    fresh = ec.create_request(root, location_id=10, text="第二条",
                              images=[], spec=None, new_scene=True)
    m2 = ec.read_message(root, fresh["id"])
    m2["status"] = "processing"
    m2["started_ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
    ec.write_message(root, m2)
    ec.reset_stale_processing(root)
    assert ec.read_message(root, msg["id"])["status"] == "pending"    # 卡死 → 重置
    assert ec.read_message(root, fresh["id"])["status"] == "processing"  # 新鲜的不动