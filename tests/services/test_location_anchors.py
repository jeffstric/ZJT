"""场景双锚点 anchor_json 链路单测（GLB 唯一权威改造 §30 Phase 1）。

守护点：
- normalize_anchor 口径：合法 {eye,target,fov}；eye/target 缺失或脏 → None；
  fov 缺失/非数/<=0 → 45.0（与 three_code.extract_anchor_cameras 一致）；
- parse_anchor_json fail-open：dict / JSON 字符串 / 空串 / 非法 JSON /
  非对象 / 半脏 → {'default': None, 'opposite': None} 不抛异常；
- resolve_location_anchors 优先级：anchor_json 有值即权威；空时仅**未绑定
  GLB** 的存量场景迁移期回退世界代码 setAnchor 行（绑定 GLB 不回退，
  2026-12-19 以世界元数据为准）；两侧都无 → 双 None（下游 fail-open 语义
  不变）；anchor_json 半脏时仅回退补缺失侧；
- Location 模型：anchor_json 字符串解码进 to_dict、脏字符串 → None、
  dict 原样；LocationModel.update 白名单含 anchor_json 且 dict 自动序列化。
"""
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import json

from services.storyboard_spatial.location_anchors import (
    has_any_anchor,
    normalize_anchor,
    parse_anchor_json,
    resolve_location_anchors,
)


def _anchor(eyex=0.0, eyey=1.6, eyez=3.0, tx=0.0, ty=1.4, tz=0.0, fov=45.0):
    return {
        "eye": {"x": eyex, "y": eyey, "z": eyez},
        "target": {"x": tx, "y": ty, "z": tz},
        "fov": fov,
    }


class _Row:
    """假 location 行对象（LocationModel.get_by_id 返回形态）。"""

    def __init__(self, **kwargs):
        for key, value in kwargs.items():
            setattr(self, key, value)


WORLD_CODE_WITH_ANCHORS = (
    "startScene('测试房间');\n"
    "makeStage('地板', 10, 8, 0, 0, 0.1);\n"
    "setAnchor('default', 0, 1.6, 3, 0, 1.4, 0, 45);\n"
    "setAnchor('opposite', 1.5, 1.6, -2.5, 0, 1.4, 0.5, 50);\n"
)


# ---------------------------------------------------------------------------
# normalize_anchor
# ---------------------------------------------------------------------------

def test_normalize_anchor_valid():
    out = normalize_anchor(_anchor())
    assert out == _anchor()
    # 坐标被强制 float
    mixed = _anchor(eyex="1.5", fov="50")
    out = normalize_anchor(mixed)
    assert out["eye"]["x"] == 1.5
    assert out["fov"] == 50.0


def test_normalize_anchor_invalid():
    assert normalize_anchor(None) is None
    assert normalize_anchor("setAnchor('default', ...)") is None
    assert normalize_anchor({}) is None
    # eye 缺 target
    assert normalize_anchor({"eye": {"x": 0, "y": 1, "z": 2}}) is None
    # target 脏
    assert normalize_anchor({"eye": {"x": 0, "y": 1, "z": 2},
                             "target": {"x": "a", "y": 0, "z": 0}}) is None
    # 点缺分量
    assert normalize_anchor({"eye": {"x": 0, "y": 1},
                             "target": {"x": 0, "y": 0, "z": 0}}) is None


def test_normalize_anchor_fov_defaults():
    base = {"eye": {"x": 0, "y": 1.6, "z": 3}, "target": {"x": 0, "y": 1.4, "z": 0}}
    assert normalize_anchor(dict(base))["fov"] == 45.0
    assert normalize_anchor({**base, "fov": None})["fov"] == 45.0
    assert normalize_anchor({**base, "fov": "abc"})["fov"] == 45.0
    assert normalize_anchor({**base, "fov": 0})["fov"] == 45.0
    assert normalize_anchor({**base, "fov": -30})["fov"] == 45.0


# ---------------------------------------------------------------------------
# parse_anchor_json fail-open
# ---------------------------------------------------------------------------

def test_parse_anchor_json_dict():
    anchors = parse_anchor_json({"default": _anchor(), "opposite": _anchor(eyez=-2.0)})
    assert anchors["default"] is not None
    assert anchors["opposite"] is not None


def test_parse_anchor_json_string():
    raw = json.dumps({"default": _anchor()})
    anchors = parse_anchor_json(raw)
    assert anchors["default"] is not None
    assert anchors["opposite"] is None


def test_parse_anchor_json_fail_open():
    empty = {"default": None, "opposite": None}
    assert parse_anchor_json(None) == empty
    assert parse_anchor_json("") == empty
    assert parse_anchor_json("   ") == empty
    assert parse_anchor_json("not json {") == empty
    assert parse_anchor_json("[1,2]") == empty
    assert parse_anchor_json(42) == empty
    # 半脏：default 脏、opposite 合法 → 只保留 opposite
    anchors = parse_anchor_json({"default": "xx", "opposite": _anchor()})
    assert anchors["default"] is None
    assert anchors["opposite"] is not None


def test_has_any_anchor():
    assert has_any_anchor(None) is False
    assert has_any_anchor({"default": _anchor()}) is True
    assert has_any_anchor({"default": "dirty"}) is False


# ---------------------------------------------------------------------------
# resolve_location_anchors：anchor_json 权威 + 世界代码迁移期回退
# ---------------------------------------------------------------------------

def test_resolve_prefers_anchor_json():
    row = _Row(
        anchor_json=json.dumps({"default": _anchor(eyez=9.9)}),
        three_scene_code=WORLD_CODE_WITH_ANCHORS,
    )
    anchors = resolve_location_anchors(row)
    assert anchors["default"]["eye"]["z"] == 9.9
    # 全有或全无：anchor_json 任一侧有值即整体权威，不混入旧世界代码——
    # 编辑器只摆了 default 时 opposite 保持 None（下游 fail-open），
    # 避免「新 default + 旧 opposite」坐标对不一致。
    assert anchors["opposite"] is None


def test_resolve_falls_back_to_world_code():
    row = _Row(anchor_json=None, three_scene_code=WORLD_CODE_WITH_ANCHORS)
    anchors = resolve_location_anchors(row)
    assert anchors["default"]["eye"] == {"x": 0.0, "y": 1.6, "z": 3.0}
    assert anchors["opposite"]["fov"] == 50.0


def test_resolve_glb_bound_never_falls_back_to_world_code():
    """以世界元数据为准（2026-12-19）：绑定 GLB 的场景 anchor_json 为空时
    不回退旧体块世界代码——体块世界与 GLB 是两套世界（真机 location 13
    公案一个在 +Z、一个在 -Z），回退会把朝向基准算反 180°。"""
    row = _Row(
        anchor_json=None,
        glb_url="/upload/scene/glb/room.glb",
        three_scene_code=WORLD_CODE_WITH_ANCHORS,
    )
    assert resolve_location_anchors(row) == {"default": None, "opposite": None}
    # anchor_json 有值仍权威（GLB 坐标），与是否绑定 GLB 无关
    authoritative = _Row(
        anchor_json=json.dumps({"default": _anchor(eyez=-4.0)}),
        glb_url="/upload/scene/glb/room.glb",
        three_scene_code=WORLD_CODE_WITH_ANCHORS,
    )
    assert resolve_location_anchors(authoritative)["default"]["eye"]["z"] == -4.0
    # 脏 glb_url（非 .glb）不算绑定：维持迁移期回退
    dirty = _Row(anchor_json=None, glb_url="/upload/scene/glb/room.obj",
                 three_scene_code=WORLD_CODE_WITH_ANCHORS)
    assert resolve_location_anchors(dirty)["default"] is not None


def test_resolve_accepts_dict_location():
    """dict 形态（LocationModel.to_dict 结果）与行对象同口径。"""
    glb = {"anchor_json": None,
           "glb_url": "http://localhost:13018/upload/scene/glb/a.glb",
           "three_scene_code": WORLD_CODE_WITH_ANCHORS}
    assert resolve_location_anchors(glb) == {"default": None, "opposite": None}
    legacy = {"anchor_json": None, "three_scene_code": WORLD_CODE_WITH_ANCHORS}
    assert resolve_location_anchors(legacy)["default"]["eye"]["z"] == 3.0


def test_resolve_missing_attrs_fail_open():
    # 迁移前旧行对象可能两个属性都缺（getattr 兜底）
    anchors = resolve_location_anchors(_Row())
    assert anchors == {"default": None, "opposite": None}


def test_resolve_empty_everywhere():
    row = _Row(anchor_json="", three_scene_code="")
    assert resolve_location_anchors(row) == {"default": None, "opposite": None}


# ---------------------------------------------------------------------------
# Location 模型：to_dict 解码 + update 白名单
# ---------------------------------------------------------------------------

def _make_location(**kwargs):
    from model.location import Location
    return Location(**kwargs)


def test_location_to_dict_decodes_anchor_json():
    loc = _make_location(id=1, anchor_json=json.dumps({"default": _anchor()}))
    out = loc.to_dict()
    assert isinstance(out["anchor_json"], dict)
    assert out["anchor_json"]["default"]["eye"]["z"] == 3.0


def test_location_to_dict_dirty_anchor_json_none():
    loc = _make_location(id=1, anchor_json="{broken")
    assert loc.to_dict()["anchor_json"] is None


def test_location_to_dict_anchor_json_dict_passthrough():
    loc = _make_location(id=1, anchor_json={"default": _anchor()})
    assert loc.to_dict()["anchor_json"]["default"] is not None


def test_location_update_serializes_anchor_json_dict(monkeypatch):
    import model.location as location_module

    captured = {}

    def _fake_update(sql, params):
        captured["sql"] = sql
        captured["params"] = params
        return 1

    monkeypatch.setattr(location_module, "execute_update", _fake_update)
    affected = location_module.LocationModel.update(
        7, anchor_json={"default": _anchor()}, glb_url="/assets/scenes/a.glb")
    assert affected == 1
    assert "anchor_json = %s" in captured["sql"]
    anchor_param = captured["params"][0]
    assert isinstance(anchor_param, str)
    assert json.loads(anchor_param)["default"]["eye"]["z"] == 3.0
    # 字符串原样透传（调用方已序列化时不二次包裹）
    raw = json.dumps({"opposite": _anchor()})
    location_module.LocationModel.update(7, anchor_json=raw)
    assert captured["params"][0] == raw