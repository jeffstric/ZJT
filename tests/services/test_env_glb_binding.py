"""现成 3D 环境（GLB）绑定链路单测（location.glb_url，§12）。

守护点：
- normalize_env_glb_url URL 口径（站内 / 路径、http(s)、.glb 后缀、query 保留、
  协议相对拒绝）与 fail-open（脏数据 → ""）；
- env_glb_from_row / collect_env_glbs_by_world / pick_env_glb（旧行数据缺键、
  DB 异常整体 fail-open）；
- location_world_code GLB 唯一权威（§30）消费点统一入口：绑定 GLB → ""，
  未绑定 → 归一世界码，脏数据 fail-open；
- _build_env_glb_prompt 小节（空清单空串零回归；清单声明 GLB 优先于布景世界
  与首镜摆布景条款）；
- THREE_SCENE_CODE_REQUIREMENTS 静态 loadEnv 条款存在；
- audit_three_scene_code 接受 GLB 首镜（startScene+loadEnv 无 makeStage）；
  loadEnv 计入 SCENE_BUILD_MARKERS、不计入 WORLD_BUILD_MARKERS；
- 补全链路 _build_user_prompt 的 env_glb 两分支（首镜 / 同场景连续）；
- 发布 Phase A build_location_publish_fields 的 glb_url 所有权；
- 预览段图 GLB 优先（world_code 置空防双重渲染）与载荷 env_glb 字段、
  location_env_glb_without_loadenv 诊断；
- 拆分侧 _build_segment_context 的 env_glbs 透传；
- 世界坐标空间元数据（location.spatial_json，Image #81）：
  normalize_spatial_meta / format_spatial_meta_prompt 口径与 fail-open、
  collect_env_glbs_by_world 的 spatial 键携带、_build_env_glb_prompt 元数据
  小节+规则 6 注入（无元数据逐字节零回归）、_build_user_prompt /
  _location_spatial_meta 的补写侧注入与查询失败 fail-open。
"""
from pathlib import Path
import json
import math
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest

from services.storyboard_spatial.glb_object_anchor import build_glb_anchor_clause
from services.storyboard_spatial.env_glbs import (
    collect_env_glbs_by_world,
    env_glb_from_row,
    format_spatial_meta_prompt,
    location_world_code,
    normalize_env_glb_url,
    normalize_spatial_meta,
    pick_env_glb,
)
from services.storyboard_spatial.split_prompts import (
    THREE_SCENE_CODE_REQUIREMENTS,
    _build_env_glb_prompt,
)
from services.storyboard_spatial import three_code as tc
from services.storyboard_spatial.shot_three_scene_generate import (
    _build_user_prompt,
    _location_spatial_meta,
)


GLB_URL = "/assets/scenes/xiapengjie_hall.glb"

# 世界坐标空间元数据样例（编辑器 serializeSceneToSpec 口径，Image #81）
SPATIAL_META = {
    'room': {'width': 6.0, 'depth': 4.0, 'height': 2.8},
    'objects': [
        {'name': '床', 'position': [1.5, 0.3, -1.2], 'size': [1.5, 0.6, 2.0],
         'rotation_y': math.pi / 2},
        {'name': '书桌', 'position': [-2.0, 0.75, 1.0], 'size': [1.2, 0.75, 0.6]},
    ],
}


class _Row:
    """假 location 行对象（LocationModel.get_by_id 返回形态）。"""

    def __init__(self, **kwargs):
        for key, value in kwargs.items():
            setattr(self, key, value)


# ---------------------------------------------------------------------------
# normalize_env_glb_url：URL 口径
# ---------------------------------------------------------------------------

def test_normalize_valid_urls():
    assert normalize_env_glb_url(GLB_URL) == GLB_URL
    assert normalize_env_glb_url("  /assets/scenes/a-b.glb  ") == "/assets/scenes/a-b.glb"
    assert normalize_env_glb_url("http://cdn.example.com/e/r1.glb") == "http://cdn.example.com/e/r1.glb"
    # query/fragment 保留（前端 loader 原样 fetch），path 判定 .glb
    url = "https://oss.example.com/e/r1.glb?v=2#x"
    assert normalize_env_glb_url(url) == url
    # 大小写不敏感
    assert normalize_env_glb_url("/assets/scenes/R1.GLB") == "/assets/scenes/R1.GLB"


def test_normalize_rejects_invalid():
    assert normalize_env_glb_url(None) == ""
    assert normalize_env_glb_url(123) == ""
    assert normalize_env_glb_url("") == ""
    assert normalize_env_glb_url("   ") == ""
    # 协议相对（页面 http/https 混跑语义不明）
    assert normalize_env_glb_url("//cdn.example.com/r1.glb") == ""
    # 相对路径（不以 / 开头）
    assert normalize_env_glb_url("assets/scenes/r1.glb") == ""
    # 非 .glb 后缀
    assert normalize_env_glb_url("/assets/scenes/r1.gltf") == ""
    assert normalize_env_glb_url("/assets/scenes/r1.glb.bak") == ""
    assert normalize_env_glb_url("https://cdn.example.com/r1") == ""
    # query 里带 .glb 但 path 不是
    assert normalize_env_glb_url("/a/b?f=/x.glb") == ""


def test_env_glb_from_row_fail_open():
    assert env_glb_from_row(None) == ""
    # 旧行数据缺 glb_url 属性
    assert env_glb_from_row(_Row(three_scene_code="startScene('x');")) == ""
    assert env_glb_from_row(_Row(glb_url=None)) == ""
    assert env_glb_from_row(_Row(glb_url=" junk ")) == ""
    assert env_glb_from_row(_Row(glb_url=GLB_URL)) == GLB_URL


# ---------------------------------------------------------------------------
# location_world_code：GLB 唯一权威（§30）消费点统一入口
# ---------------------------------------------------------------------------

WORLD_CODE = "startScene('门厅');\nmakeStage('地板', 6, 4, 0, 0, {h: 0.1});"


def test_location_world_code_glb_bound_returns_empty():
    """绑定 GLB 的场景：房间由 loadEnv 承载，体块世界不再被下游消费。"""
    assert location_world_code(_Row(three_scene_code=WORLD_CODE, glb_url=GLB_URL)) == ""
    # 存量形态：GLB + 旧世界码并存，同样以 GLB 为准
    assert location_world_code(
        _Row(three_scene_code=WORLD_CODE, glb_url="/a/b.glb")) == ""


def test_location_world_code_plain_scene_normalized():
    row = _Row(three_scene_code="```js\n" + WORLD_CODE + "\r\n```", glb_url=None)
    assert location_world_code(row) == WORLD_CODE
    # 无世界 → ""
    assert location_world_code(_Row(three_scene_code=None, glb_url=None)) == ""
    assert location_world_code(_Row(three_scene_code="  ", glb_url=None)) == ""


def test_location_world_code_fail_open():
    assert location_world_code(None) == ""
    # 旧行数据缺 glb_url / three_scene_code 属性
    assert location_world_code(_Row()) == ""
    assert location_world_code(_Row(three_scene_code=None)) == ""
    # 脏 glb_url 只丢绑定，世界码仍可用；脏世界码归一为空
    assert location_world_code(_Row(three_scene_code=WORLD_CODE, glb_url=" junk ")) == WORLD_CODE
    assert location_world_code(_Row(three_scene_code=123, glb_url=None)) == ""


# ---------------------------------------------------------------------------
# collect_env_glbs_by_world / pick_env_glb
# ---------------------------------------------------------------------------

def test_collect_env_glbs_filters_and_orders(monkeypatch):
    rows = [
        {'name': '门厅', 'glb_url': GLB_URL},
        {'name': '卧室', 'glb_url': 'assets/bad.glb'},        # 非法 URL → 跳过
        {'name': '厨房', 'glb_url': None},                     # 未绑定 → 跳过
        {'name': '', 'glb_url': '/a/c.glb'},                   # 无名 → 跳过
        'not-a-dict',                                          # 脏行 → 跳过
        {'name': '书房', 'glb_url': 'https://cdn.example.com/s.glb'},
    ]
    monkeypatch.setattr(
        "services.storyboard_spatial.env_glbs.LocationModel.list_by_world",
        lambda world_id, page, size: {'data': rows},
    )
    entries = collect_env_glbs_by_world(7)
    assert entries == [
        {'name': '门厅', 'glb_url': GLB_URL},
        {'name': '书房', 'glb_url': 'https://cdn.example.com/s.glb'},
    ]


def test_collect_env_glbs_db_failure_fail_open(monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(
        "services.storyboard_spatial.env_glbs.LocationModel.list_by_world", _boom)
    assert collect_env_glbs_by_world(7) == []


def test_pick_env_glb():
    entries = [
        {'name': '门厅', 'glb_url': GLB_URL},
        {'name': '卧室', 'glb_url': 'bad'},
    ]
    assert pick_env_glb(entries, '门厅') == GLB_URL
    assert pick_env_glb(entries, '卧室') == ""      # 非法 URL → ""
    assert pick_env_glb(entries, '不存在') == ""
    assert pick_env_glb(entries, '') == ""
    assert pick_env_glb(None, '门厅') == ""
    assert pick_env_glb([], '门厅') == ""


# ---------------------------------------------------------------------------
# _build_env_glb_prompt：拆分 prompt 注入小节
# ---------------------------------------------------------------------------

def test_build_env_glb_prompt_empty_is_zero_regression():
    assert _build_env_glb_prompt(None) == ""
    assert _build_env_glb_prompt([]) == ""
    assert _build_env_glb_prompt([{'name': '门厅', 'glb_url': ''}]) == ""
    assert _build_env_glb_prompt(['junk']) == ""


def test_build_env_glb_prompt_lists_scene_and_priority():
    text = _build_env_glb_prompt([
        {'name': '门厅', 'glb_url': GLB_URL},
        {'name': '', 'glb_url': 'https://cdn.example.com/r.glb'},
    ])
    assert "【现成 3D 环境（GLB）清单" in text
    assert f"场景「门厅」：`{GLB_URL}`" in text
    assert "https://cdn.example.com/r.glb" in text
    assert "（未命名场景）" in text
    # 冲突消解声明：覆盖布景世界 + 首镜摆布景条款
    assert "覆盖布景世界与首镜摆布景条款" in text
    assert "场景权威 3D 布景世界" in text
    # 首镜语法与禁布景行
    assert "startScene('场景名')" in text
    assert "loadEnv(" in text
    assert "禁止写任何 `makeStage`" in text
    # 后续镜不写 startScene/loadEnv
    assert "不写 `startScene`、不写 `loadEnv`" in text


def test_requirements_static_loadenv_clause():
    assert "loadEnv(" in THREE_SCENE_CODE_REQUIREMENTS
    assert "现成 3D 环境（GLB）清单" in THREE_SCENE_CODE_REQUIREMENTS


# ---------------------------------------------------------------------------
# audit：GLB 首镜合法；marker 口径
# ---------------------------------------------------------------------------

def test_loadenv_markers():
    assert "loadEnv(" in tc.SCENE_BUILD_MARKERS
    assert "loadEnv(" not in tc.WORLD_BUILD_MARKERS


def test_audit_accepts_glb_first_shot():
    code = (
        "startScene('夏朋捷府邸门厅');\n"
        f"loadEnv('{GLB_URL}');\n"
        "makeActor('甲', 0, 0, {facing: 180});\n"
        "setCamera(0, 1.6, 3, 0, 1.4, 0, 50);"
    )
    diagnostics = tc.audit_three_scene_code(code)
    assert [d for d in diagnostics if d.get('severity') == 'error'] == []
    preview = tc.build_three_code_preview(code)
    assert preview['is_sequence_start'] is True


# ---------------------------------------------------------------------------
# 补全链路：_build_user_prompt env_glb 分支
# ---------------------------------------------------------------------------

def _user_prompt(**overrides):
    kwargs = dict(
        location_name="门厅",
        world_code="",
        previous_code="",
        perspective="中景",
        camera_text="",
        scene_desc="门厅内",
        character_desc="甲",
        dialogue_lines=[],
        ratio="16:9",
        aspect=None,
    )
    kwargs.update(overrides)
    return _build_user_prompt(**kwargs)


def test_user_prompt_env_glb_first_shot():
    text = _user_prompt(env_glb=GLB_URL)
    assert "【场景现成 3D 环境（GLB，优先级最高）】" in text
    assert GLB_URL in text
    assert "loadEnv('上面的URL')" in text
    assert "禁止写任何 makeStage" in text
    # GLB 分支替代了「无世界无上一镜自建布景」回退文案
    assert "自建" not in text


def test_user_prompt_env_glb_continuation():
    text = _user_prompt(previous_code=INC_PREV, env_glb=GLB_URL)
    assert "不是序列首镜" in text
    assert "不写 startScene、不写 loadEnv" in text
    assert "loadEnv('上面的URL')" not in text


INC_PREV = "startScene('门厅');\nloadEnv('/assets/scenes/x.glb');\nmakeActor('甲', 0, 0);\nsetCamera(0, 1.6, 3, 0, 1.4, 0, 50);"


def test_user_prompt_no_env_fallback_unchanged():
    # 无 GLB 无世界无上一镜：原自建布景回退文案不变（零回归）
    text = _user_prompt()
    assert "空间序列首镜" in text and "makeStage 布景" in text
    assert "GLB" not in text


# ---------------------------------------------------------------------------
# 发布 Phase A：glb_url 所有权
# ---------------------------------------------------------------------------

def test_publish_fields_glb_url_ownership():
    from api.script_writer import build_location_publish_fields

    existing = _Row(glb_url=None, reference_images=None)
    # 合法值 → 覆盖
    fields = build_location_publish_fields(existing, {'description': 'd', 'glb_url': GLB_URL})
    assert fields['glb_url'] == GLB_URL
    # 非法 / 空 / 缺键 → 不动 DB
    for bad in ('', '  ', 'junk', None):
        fields = build_location_publish_fields(existing, {'description': 'd', 'glb_url': bad})
        assert 'glb_url' not in fields
    fields = build_location_publish_fields(existing, {'description': 'd'})
    assert 'glb_url' not in fields


# ---------------------------------------------------------------------------
# 预览：段图 GLB 优先 + 载荷 env_glb / 诊断
# ---------------------------------------------------------------------------

def test_segment_map_and_preview_glb_priority(monkeypatch):
    from api.storyboard import (
        _build_location_segment_map,
        _build_spatial_scene_preview,
    )

    world_code = (
        "startScene('门厅');\n"
        "makeStage('地板', 6, 4, 0, 0, {h: 0.1});"
    )
    rows = {
        51: _Row(three_scene_code=world_code, glb_url=GLB_URL),      # GLB 绑定
        52: _Row(three_scene_code=world_code, glb_url=None),          # 普通世界
        53: _Row(three_scene_code=None, glb_url=GLB_URL),             # GLB 无世界（存量代码）
    }
    monkeypatch.setattr(
        "api.storyboard.LocationModel.get_by_id", lambda loc_id: rows.get(int(loc_id)))

    def _scene(scene_id, code, location_id):
        return {'id': scene_id, 'title': f'分镜{scene_id}', 'sort_order': float(scene_id),
                'prompt_json': {'three_scene_code': code,
                                'location': {'id': location_id, 'name': '门厅'}}}

    seg_code = "makeActor('甲', 0, 0);\nsetCamera(0, 1.6, 3, 0, 1.4, 0, 50);"
    scenes = [
        _scene(1, seg_code, 51),   # GLB 段首（无 startScene，新形态）
        _scene(2, seg_code, 52),   # 普通 composed
        _scene(3, seg_code, 53),   # GLB 但无世界（存量增量代码）
    ]
    seg_map = _build_location_segment_map(scenes)

    # GLB 场景：world_code 置空（防双重渲染），env_glb 透传
    assert seg_map['1']['mode'] == 'missing_world'
    assert seg_map['1']['world_code'] == ''
    assert seg_map['1']['env_glb'] == GLB_URL
    # 普通场景零回归
    assert seg_map['2']['mode'] == 'composed'
    assert seg_map['2']['world_code'] == world_code
    assert seg_map['2']['env_glb'] == ''

    p1 = _build_spatial_scene_preview(scenes[0], seg_map['1'])
    p2 = _build_spatial_scene_preview(scenes[1], seg_map['2'])
    p3 = _build_spatial_scene_preview(scenes[2], seg_map['3'])
    assert p1['three_scene']['env_glb'] == GLB_URL
    assert p2['three_scene']['env_glb'] == ''
    # GLB 存量代码：专属诊断（不是误导性的 location_world_missing）
    codes1 = [d['code'] for d in p1['three_scene']['diagnostics']]
    codes3 = [d['code'] for d in p3['three_scene']['diagnostics']]
    assert 'location_env_glb_without_loadenv' in codes1
    assert 'location_world_missing' not in codes1
    assert 'location_env_glb_without_loadenv' in codes3
    # 普通无 GLB 场景诊断口径不变
    codes2 = [d['code'] for d in p2['three_scene']['diagnostics']]
    assert 'location_world_missing' not in codes2
    assert p1['diagnostic_summary']['errors'] == 0
    assert p3['diagnostic_summary']['errors'] == 0


def test_segment_map_legacy_head_keeps_full_chain(monkeypatch):
    """GLB 序列首镜（startScene+loadEnv 存量形态）走 legacy：整链重放含 loadEnv。"""
    from api.storyboard import _build_location_segment_map, _build_spatial_scene_preview

    monkeypatch.setattr(
        "api.storyboard.LocationModel.get_by_id",
        lambda loc_id: _Row(three_scene_code=None, glb_url=GLB_URL),
    )
    head = (
        "startScene('门厅');\n"
        f"loadEnv('{GLB_URL}');\n"
        "makeActor('甲', 0, 0);\n"
        "setCamera(0, 1.6, 3, 0, 1.4, 0, 50);"
    )
    follow = "moveActor('甲', 1, 0);\nsetCamera(1.2, 1.6, 3.2, 1, 1.4, 0, 50);"
    scenes = [
        {'id': 1, 'title': '分镜1', 'sort_order': 1.0,
         'prompt_json': {'three_scene_code': head, 'location': {'id': 61, 'name': '门厅'}}},
        {'id': 2, 'title': '分镜2', 'sort_order': 2.0,
         'prompt_json': {'three_scene_code': follow, 'location': {'id': 61, 'name': '门厅'}}},
    ]
    seg_map = _build_location_segment_map(scenes)
    assert seg_map['1']['mode'] == 'legacy'
    assert seg_map['2']['mode'] == 'legacy'
    p1 = _build_spatial_scene_preview(scenes[0], seg_map['1'])
    assert p1['three_scene']['is_sequence_start'] is True
    assert f"loadEnv('{GLB_URL}')" in p1['three_scene']['code']


# ---------------------------------------------------------------------------
# 拆分侧：_build_segment_context env_glbs 透传
# ---------------------------------------------------------------------------

def test_segment_context_carries_env_glbs(monkeypatch):
    from types import SimpleNamespace

    import services.script_split_engine as script_split_engine
    from services.script_split_engine import _build_segment_context
    from model.script_split_task import ScriptSplitTask

    monkeypatch.setattr(
        script_split_engine.ScriptSplitSegmentModel,
        "get_completed",
        lambda task_id: [],
    )
    task = ScriptSplitTask(
        id=81, script_content="INT. ROOM - DAY", request_config={},
        auth_token="secret-token", plan_revision=0,
    )
    seg = SimpleNamespace(
        segment_id="seg_0001", segment_index=0,
        get_block_ids=lambda: ["block_0001"],
    )
    registry = SimpleNamespace(to_context=lambda: {}, id_reservations=lambda: {})
    env_glbs = [{'name': '门厅', 'glb_url': GLB_URL}]
    context = _build_segment_context(
        task, seg, registry, location_worlds=[], env_glbs=env_glbs,
    )
    assert context.get('env_glbs') == env_glbs
    # 不传时零回归
    context2 = _build_segment_context(task, seg, registry)
    assert 'env_glbs' not in context2


# ---------------------------------------------------------------------------
# 世界坐标空间元数据（location.spatial_json，Image #81）
# ---------------------------------------------------------------------------

def test_normalize_spatial_meta_dict_passthrough():
    meta = normalize_spatial_meta(SPATIAL_META)
    assert meta['room'] == {'width': 6.0, 'depth': 4.0, 'height': 2.8}
    assert meta['objects'][0]['name'] == '床'
    assert meta['objects'][0]['rotation_y'] == pytest.approx(math.pi / 2)
    # 近零旋转不落 rotation_y 键（format 端按有/无区分）
    assert 'rotation_y' not in meta['objects'][1]


def test_normalize_spatial_meta_json_string():
    meta = normalize_spatial_meta(json.dumps(SPATIAL_META, ensure_ascii=False))
    assert meta['room'] == {'width': 6.0, 'depth': 4.0, 'height': 2.8}
    assert [o['name'] for o in meta['objects']] == ['床', '书桌']


def test_normalize_spatial_meta_room_clamp_and_bad():
    # 过小尺寸钳到 0.5；字符串数值可转
    meta = normalize_spatial_meta({'room': {'width': 0.1, 'depth': '3', 'height': 2.8}})
    assert meta['room'] == {'width': 0.5, 'depth': 3.0, 'height': 2.8}
    # 维度脏 → room 整体丢弃；room/objects 全脏 → {}
    assert 'room' not in normalize_spatial_meta({'room': {'width': 'abc'}})
    assert normalize_spatial_meta({'room': 'bad', 'objects': 'bad'}) == {}


def test_normalize_spatial_meta_fail_open():
    assert normalize_spatial_meta(None) == {}
    assert normalize_spatial_meta('not json') == {}
    assert normalize_spatial_meta('["list"]') == {}   # JSON 合法但非对象
    assert normalize_spatial_meta(42) == {}
    assert normalize_spatial_meta({'objects': 'bad'}) == {}


def test_normalize_spatial_meta_skips_bad_objects_and_caps():
    meta = normalize_spatial_meta({
        'objects': [
            'not-a-dict',
            {'name': '缺位置', 'size': [1, 1, 1]},
            {'name': '位置脏', 'position': [1, 'x', 3], 'size': [1, 1, 1]},
            {'name': '', 'position': [0, 0, 0], 'size': [1, 1, 1]},
            {'name': '有效', 'position': [1, 2, 3], 'size': [0.5, 0.5, 0.5]},
        ],
    })
    assert [o['name'] for o in meta['objects']] == ['物件', '有效']
    # 40 件截断（与编辑器序列化上限同口径）
    many = normalize_spatial_meta({
        'objects': [
            {'name': f'件{i}', 'position': [i, 0, 0], 'size': [1, 1, 1]}
            for i in range(45)
        ],
    })
    assert len(many['objects']) == 40
    assert many['objects'][0]['name'] == '件0'


def test_format_spatial_meta_prompt():
    assert format_spatial_meta_prompt(None) == ""
    assert format_spatial_meta_prompt('') == ""
    assert format_spatial_meta_prompt('not json') == ""
    assert format_spatial_meta_prompt({'objects': []}) == ""
    text = format_spatial_meta_prompt(SPATIAL_META)
    assert "房间约 6.00m(宽)×4.00m(深)×2.80m(高)" in text
    assert "家具布局（名称 @ 世界中心 [x,y,z] 米，尺寸 宽×高×深 米，rot=绕Y轴旋转角）：" in text
    assert "- 床 @ (1.50,0.30,-1.20) 1.50×0.60×2.00，rot90°" in text
    assert "- 书桌 @ (-2.00,0.75,1.00) 1.20×0.75×0.60" in text
    # 无旋转的家具不带 rot 后缀
    assert "rot" not in text.split("- 书桌")[1]


def test_collect_env_glbs_carries_spatial(monkeypatch):
    rows = [
        {'name': '门厅', 'glb_url': GLB_URL,
         'spatial_json': json.dumps(SPATIAL_META, ensure_ascii=False)},
        {'name': '卧室', 'glb_url': GLB_URL, 'spatial_json': 'not json'},  # 脏 → 无键
        {'name': '书房', 'glb_url': GLB_URL},                               # 未落库 → 无键
    ]
    monkeypatch.setattr(
        "services.storyboard_spatial.env_glbs.LocationModel.list_by_world",
        lambda world_id, page, size: {'data': rows},
    )
    entries = collect_env_glbs_by_world(7)
    assert len(entries) == 3
    assert entries[0]['spatial']['room'] == {'width': 6.0, 'depth': 4.0, 'height': 2.8}
    assert entries[0]['spatial']['objects'][0]['name'] == '床'
    assert 'spatial' not in entries[1]
    assert 'spatial' not in entries[2]


def test_build_env_glb_prompt_spatial_section():
    text = _build_env_glb_prompt([
        {'name': '门厅', 'glb_url': GLB_URL, 'spatial': SPATIAL_META},
        {'name': '卧室', 'glb_url': GLB_URL},   # 无元数据场景：不带自己的块
    ])
    # 元数据块（只给有元数据的场景）
    assert "—— 场景「门厅」世界坐标空间元数据（Y-up 米制、原点=地板中心）：" in text
    assert "房间约 6.00m(宽)×4.00m(深)×2.80m(高)" in text
    assert "- 床 @ (1.50,0.30,-1.20)" in text
    assert "—— 场景「卧室」" not in text
    # 优先级声明与规则 6（第 3 条常识条款让位）
    assert "带元数据场景的房间尺寸、门位与家具方位/朝向以上述世界坐标元数据为准" in text
    assert "优先级：空间元数据 > 场景参考图与常识" in text
    assert "6. 给出世界坐标空间元数据的场景，房间尺寸与门位/家具方位以该元数据为准" in text
    # 原清单行与 GLB 优先条款不受影响
    assert f"场景「门厅」：`{GLB_URL}`" in text
    assert "覆盖布景世界与首镜摆布景条款" in text


def test_build_env_glb_prompt_no_spatial_zero_regression():
    text = _build_env_glb_prompt([{'name': '门厅', 'glb_url': GLB_URL}])
    assert "世界坐标空间元数据" not in text
    assert "优先级：空间元数据" not in text
    assert "以场景参考图和常识为准" in text   # 规则 3 常识条款原样


def test_user_prompt_spatial_meta_section():
    text = _user_prompt(env_glb=GLB_URL, spatial_meta=format_spatial_meta_prompt(SPATIAL_META))
    assert "【场景世界坐标空间元数据（Y-up 米制、原点=地板中心）】" in text
    assert "角色站位、入场动线与机位必须按它落点" in text
    assert "房间约 6.00m(宽)×4.00m(深)×2.80m(高)" in text
    # 元数据小节之后紧跟参照物锚定条款（角色调用用 near 点名站位参照物）
    assert build_glb_anchor_clause() in text
    assert text.index("【场景世界坐标空间元数据") < text.index(build_glb_anchor_clause())


def test_user_prompt_spatial_meta_empty_zero_regression():
    text = _user_prompt(env_glb=GLB_URL)
    assert "世界坐标空间元数据" not in text
    assert "场景参照物锚定" not in text


def test_location_spatial_meta(monkeypatch):
    import services.storyboard_spatial.shot_three_scene_generate as stsg

    monkeypatch.setattr(
        stsg.LocationModel, 'get_by_id',
        lambda loc_id: _Row(spatial_json=json.dumps(SPATIAL_META, ensure_ascii=False)))
    assert "房间约 6.00m(宽)" in _location_spatial_meta(3)
    # 旧行缺属性 / 脏 JSON / 查询失败 → ""（fail-open）
    monkeypatch.setattr(stsg.LocationModel, 'get_by_id', lambda loc_id: _Row())
    assert _location_spatial_meta(3) == ""
    monkeypatch.setattr(
        stsg.LocationModel, 'get_by_id', lambda loc_id: _Row(spatial_json='not json'))
    assert _location_spatial_meta(3) == ""

    def _boom(loc_id):
        raise RuntimeError("db down")

    monkeypatch.setattr(stsg.LocationModel, 'get_by_id', _boom)
    assert _location_spatial_meta(3) == ""