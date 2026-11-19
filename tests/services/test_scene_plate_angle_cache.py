"""场景朝向分桶缓存（scene_plate_angle_cache / service）单元测试。

覆盖：
- 角度换算：normalize180 边界（±180/360/负角）、angle_bucket_for 桶边界
  （±30/±90/±150/±180、跨 360、非零基准）；
- 桶图条目：record 结构、find_bucket_plate 命中/未命中、merge_bucket_plate
  同桶覆盖（桶内永远一张图，防漂移核心）、find_reusable_plate 每场景一张
  （优先桶3/180°，任意桶回退，画幅过滤）；
- 方位清单：相机系方位词（左/右/正前/背后）、地面跳过、手持道具跳过、
  近→远排序；长墙跨机位背后边缘仍可见不误标背后；
- prompt 组装（含鸟瞰参考图例）与简化材质段兜底；
- resolve_scene_plate_override：有效命中 / 跨桶复用 / |Δ|<90 拒绝 / 无基准 /
  桶图被清 / ratio 不匹配 / 无代码 全部按新语义判定；
- 服务编排：首次 ensure 提交（带鸟瞰走 image_edit、无鸟瞰纯 t2i、edit 失败
  回落 t2i），出图落库后第二次 ensure 直接复用——生成调用次数为 0；
- CLI 参考项收集：|Δ|≥90 时场景项替换为桶图 + 图例注明；
  |Δ|<90 时保持默认照片（零回归）。
"""
import json
from types import SimpleNamespace

import pytest

from config.constant import AI_TOOL_STATUS_COMPLETED, StoryboardAutoGenerateConstants
from services.storyboard_spatial.scene_plate_angle_cache import (
    SCENE_PLATE_SOURCE,
    SCENE_PLATE_TOPVIEW_LEGEND,
    angle_bucket_for,
    build_orientation_lines,
    build_scene_plate_prompt,
    camera_yaw_deg,
    find_bucket_plate,
    find_reusable_plate,
    material_caption_fallback,
    merge_bucket_plate,
    normalize180,
    resolve_scene_plate_override,
    scene_plate_record,
)
from services.storyboard_spatial.scene_plate_angle_service import (
    ensure_scene_plate_phase1,
    ensure_scene_plate_submit,
    scene_plate_status,
)


# ==================== 角度换算 ====================

def test_normalize180_boundaries():
    assert normalize180(0) == 0
    assert normalize180(180) == 180
    assert normalize180(-180) == 180  # ±180 归到 180
    assert normalize180(360) == 0
    assert normalize180(-360) == 0
    assert normalize180(370) == 10
    assert normalize180(-370) == -10
    assert normalize180(-90) == -90
    assert normalize180(190) == -170


def test_angle_bucket_zero_centered_on_reference():
    # 0 号桶以基准为中心：|delta| < 30 落桶 0
    for yaw in (0, 29, -29, 5, -5):
        delta, bucket = angle_bucket_for(yaw, 0)
        assert bucket == 0, yaw
        assert delta == yaw


def test_angle_bucket_boundaries_and_directions():
    # 桶 k 覆盖 delta ∈ [60k-30, 60k+30)（mod 360）
    assert angle_bucket_for(30, 0)[1] == 1
    assert angle_bucket_for(60, 0)[1] == 1
    assert angle_bucket_for(90, 0)[1] == 2
    assert angle_bucket_for(120, 0)[1] == 2
    assert angle_bucket_for(150, 0)[1] == 3
    assert angle_bucket_for(180, 0)[1] == 3
    assert angle_bucket_for(-180, 0)[1] == 3
    assert angle_bucket_for(-179, 0)[1] == 3
    assert angle_bucket_for(-120, 0)[1] == 4
    assert angle_bucket_for(-90, 0)[1] == 5
    assert angle_bucket_for(-60, 0)[1] == 5
    assert angle_bucket_for(-31, 0)[1] == 5
    # 跨 360 与非零基准
    assert angle_bucket_for(370, 0) == angle_bucket_for(10, 0)
    delta, bucket = angle_bucket_for(200, 20)
    assert (delta, bucket) == (180.0, 3)
    delta, bucket = angle_bucket_for(-10, 20)
    assert (delta, bucket) == (-30.0, 0)


def test_camera_yaw_deg_dict_and_tuple():
    # 视线 -Z（three.js 默认相机方向）
    assert camera_yaw_deg((0, 0, 10), (0, 0, 0)) == 180.0
    assert camera_yaw_deg({'x': 0, 'y': 0, 'z': 10}, {'x': 0, 'y': 0, 'z': 0}) == 180.0
    # 视线 +X
    assert camera_yaw_deg((0, 0, 0), (10, 0, 0)) == 90.0
    # 退化（重合）None
    assert camera_yaw_deg((1, 2, 3), (1, 2, 3)) is None


# ==================== 桶图条目 ====================

def test_scene_plate_record_structure():
    entry = scene_plate_record('/upload/location/plate/a.png', 2, '9:16', generated_at='2026-11-19 00:10:00')
    assert entry['url'] == '/upload/location/plate/a.png'
    assert entry['label'] == '朝向桶2(120°)'
    assert entry['angle_bucket'] == 2
    assert entry['bucket_center_delta'] == 120
    assert entry['ratio'] == '9:16'
    assert entry['source'] == SCENE_PLATE_SOURCE
    assert entry['material_caption_version'] == 1


def test_find_bucket_plate_requires_exact_bucket_and_ratio():
    entries = [
        {'url': '/a.png', 'source': SCENE_PLATE_SOURCE, 'angle_bucket': 1, 'ratio': '9:16'},
        {'url': '/b.png', 'source': SCENE_PLATE_SOURCE, 'angle_bucket': 2, 'ratio': '9:16'},
        {'url': '/c.png', 'source': SCENE_PLATE_SOURCE, 'angle_bucket': 2, 'ratio': '16:9'},
        {'url': '/d.png', 'source': 'other', 'angle_bucket': 2, 'ratio': '9:16'},
    ]
    assert find_bucket_plate(entries, 2, '9:16')['url'] == '/b.png'
    assert find_bucket_plate(entries, 3, '9:16') is None
    assert find_bucket_plate(entries, 2, '4:3') is None
    # JSON text 容错
    assert find_bucket_plate(json.dumps(entries, ensure_ascii=False), 1, '9:16')['url'] == '/a.png'
    assert find_bucket_plate(None, 1, '9:16') is None


def test_merge_bucket_plate_accepts_json_string_from_db():
    # 真机事故回归（2026-11-19）：LocationModel.get_by_id 返回原始 JSON text，
    # merge 把字符串当空数组 → 每次写回都整组覆盖，桶 2 条目被桶 1 丢掉。
    bucket1 = scene_plate_record('/b1.png', 1, '9:16')
    bucket2 = scene_plate_record('/b2.png', 2, '9:16')
    raw = json.dumps([bucket1], ensure_ascii=False)
    merged = merge_bucket_plate(raw, bucket2)
    urls = sorted(item['url'] for item in merged)
    assert urls == ['/b1.png', '/b2.png']
    # 非法 JSON 字符串兜底为空数组（不抛错）
    assert merge_bucket_plate('not-json', bucket1) == [bucket1]


def test_merge_bucket_plate_same_bucket_replaced_never_duplicated():
    old = scene_plate_record('/old.png', 2, '9:16')
    new = scene_plate_record('/new.png', 2, '9:16')
    other = scene_plate_record('/other.png', 3, '9:16')
    unrelated = {'url': '/photo.png', 'label': '多角度'}
    merged = merge_bucket_plate([unrelated, old, other], new)
    urls = [item['url'] for item in merged]
    # 同桶同画幅覆盖（桶内永远一张图），其他桶与非桶图保留
    assert urls == ['/photo.png', '/other.png', '/new.png']


def test_find_reusable_plate_prefers_bucket3_then_any():
    # 每场景一张（2026-11-19）：优先桶3（180° 对面视角），否则取第一条桶图
    b1 = scene_plate_record('/b1.png', 1, '9:16')
    b3 = scene_plate_record('/b3.png', 3, '9:16')
    b5 = scene_plate_record('/b5.png', 5, '9:16')
    # 有桶3 → 优先
    assert find_reusable_plate([b1, b3, b5], '9:16')['url'] == '/b3.png'
    # 无桶3 → 取第一条（不挑桶，绝不因此新建）
    assert find_reusable_plate([b1, b5], '9:16')['url'] == '/b1.png'
    # 单桶图命中
    assert find_reusable_plate([b5], '9:16')['url'] == '/b5.png'
    # 画幅过滤
    assert find_reusable_plate([scene_plate_record('/h.png', 3, '16:9')], '9:16') is None
    # 非桶图条目 / 空 / JSON 字符串容错
    assert find_reusable_plate([{'url': '/photo.png', 'label': '多角度'}], '9:16') is None
    assert find_reusable_plate([], '9:16') is None
    assert find_reusable_plate(None, '9:16') is None
    assert find_reusable_plate(json.dumps([b3], ensure_ascii=False), '9:16')['url'] == '/b3.png'


# ==================== 方位清单 ====================

# 机位在 (0,1.6,10) 望向原点（视线 -Z）。three.js lookAt 基：
# z=(eye-target) 归一指向机位后方，x=cross(up,z)=(1,0,0)=相机右侧。
SCENE_CODE = (
    "startScene('更衣室');\n"
    "makeStage('地面', 10, 10, 0, 0, {h: 0.1, color: 0xbfbfbf});\n"
    "makeStage('白色门', 1.2, 0.2, 0, -5, {h: 2.4, color: 0xffffff});\n"
    "makeStage('左侧墙', 0.2, 10, -5, 0, {h: 3, color: 0xeeeeee});\n"
    "makeStage('右侧立柱', 0.3, 0.3, 3, 8, {h: 3, color: 0xd9d9d9});\n"
    "makeStage('机位背后柜子', 2, 0.6, 0, 13, {h: 2, color: 0xd2b48c});\n"
    "makeProp('立柱洗手池', -2, -3, {});\n"
    "makeProp('手中杯子', 1, -1, {hold: '角色', build: function (g) {}});\n"
    "setCamera(0, 1.6, 10, 0, 1.6, 0, 50);"
)
CAMERA = {'eye': {'x': 0, 'y': 1.6, 'z': 10}, 'target': {'x': 0, 'y': 1.6, 'z': 0}, 'fov': 50}


def test_orientation_lines_directions_and_skips():
    lines = build_orientation_lines([SCENE_CODE], CAMERA)
    text = '\n'.join(lines)
    # 地面跳过；手持道具跳过
    assert '地面' not in text
    assert '手中杯子' not in text
    # 相机右侧 = 世界 +X（真源 _camera_basis，annot14 的 negate 缺陷勿复刻）
    assert '右侧立柱（右侧）' in text
    assert '左侧墙（左侧）' in text
    # 正前（|r|/f < 0.5）
    assert '白色门（正前方）' in text
    # 机位背后的体块单独成行勿画
    assert '机位背后柜子位于相机背后，一律不要出现在画面中' in text
    # 可见物按近→远排序（右侧立柱 z=-2 近于门 z=-5）
    assert lines.index('右侧立柱（右侧）') < lines.index('白色门（正前方）')


def test_orientation_lines_long_wall_straddling_camera_not_marked_behind():
    # 长墙横跨机位两侧：中心点在机位背后，但边缘延伸到前方——采样判定可见
    code = (
        "makeStage('横墙', 12, 0.2, 0, 0, {h: 3});\n"
        "setCamera(0, 1.6, 1, 0, 1.6, -1, 50);"
    )
    camera = {'eye': {'x': 0, 'y': 1.6, 'z': 1}, 'target': {'x': 0, 'y': 1.6, 'z': -1}, 'fov': 50}
    lines = build_orientation_lines([code], camera)
    assert any('横墙' in line and '背后' not in line for line in lines), lines


def test_orientation_lines_spanning_stage_gets_span_wording():
    # 正前方横跨画面的宽墙：单侧方位词（左/右）是误导，改横跨措辞
    code = (
        "makeStage('后墙', 8, 0.2, 0, -5, {h: 2.8});\n"
        "setCamera(0, 1.6, 2, 0, 1.6, 0, 50);"
    )
    camera = {'eye': {'x': 0, 'y': 1.6, 'z': 2}, 'target': {'x': 0, 'y': 1.6, 'z': 0}, 'fov': 50}
    lines = build_orientation_lines([code], camera)
    assert lines == ['后墙横在画面里，左右都占到'], lines


def test_orientation_lines_skips_near_camera_entity():
    # 贴机位带（最近前向 < 0.6m）：方位词无意义，不进清单（真机分镜8 洗手台教训）
    code = (
        "makeStage('贴脸柜', 0.5, 0.5, 2.4, 9.5, {h: 2});\n"
        "makeProp('贴脸包', 0.1, 9.6, {});\n"
        "makeStage('白色门', 1.2, 0.2, 0, -5, {h: 2.4});\n"
        "setCamera(0, 1.6, 10, 0, 1.6, 0, 50);"
    )
    camera = {'eye': {'x': 0, 'y': 1.6, 'z': 10}, 'target': {'x': 0, 'y': 1.6, 'z': 0}, 'fov': 50}
    lines = build_orientation_lines([code], camera)
    text = '\n'.join(lines)
    assert '贴脸柜' not in text
    assert '贴脸包' not in text
    assert '白色门（正前方）' in text


def test_orientation_lines_skips_internal_id_names():
    # 内部 ID 形态名（prop_003）：写进 t2i prompt 会被当成要画的文字
    code = (
        "makeProp('prop_003', -1, -3, {});\n"
        "makeStage('白色门', 1.2, 0.2, 0, -5, {h: 2.4});\n"
        "setCamera(0, 1.6, 10, 0, 1.6, 0, 50);"
    )
    camera = {'eye': {'x': 0, 'y': 1.6, 'z': 10}, 'target': {'x': 0, 'y': 1.6, 'z': 0}, 'fov': 50}
    lines = build_orientation_lines([code], camera)
    text = '\n'.join(lines)
    assert 'prop_003' not in text
    assert '白色门（正前方）' in text


def test_orientation_lines_no_camera_basis_returns_empty():
    # 机位与目标重合（退化）→ 空清单，调用方降级默认照片
    assert build_orientation_lines([SCENE_CODE], {
        'eye': {'x': 0, 'y': 1.6, 'z': 10}, 'target': {'x': 0, 'y': 1.6, 'z': 10}, 'fov': 50,
    }) == []


# ==================== prompt 组装 / 材质兜底 ====================

def test_build_scene_plate_prompt_template():
    prompt = build_scene_plate_prompt(
        '更衣室',
        ['白色门（正前方）', '储物柜位于相机背后，一律不要出现在画面中'],
        '浅灰色瓷砖地面，白色吊顶。',
        '9:16',
    )
    assert prompt.startswith('写实摄影风格，更衣室内景空场景，画面中没有任何人物。')
    assert '机位视角与画面构图按以下清单严格组织：' in prompt
    assert '白色门（正前方）' in prompt
    assert '储物柜位于相机背后，一律不要出现在画面中' in prompt
    assert '浅灰色瓷砖地面，白色吊顶。' in prompt
    assert '竖构图，画幅比例 9:16。' in prompt
    # 横画幅措辞跟随
    horizontal = build_scene_plate_prompt('客厅', [], '', '16:9')
    assert '横构图，画幅比例 16:9。' in horizontal


def test_build_scene_plate_prompt_top_view_legend():
    # 带 3D 俯视鸟瞰参考（image_edit）时头部加图例：鸟瞰只定布局，成图仍为平视照片
    with_view = build_scene_plate_prompt('更衣室', ['门（正前方）'], '材质段。', '9:16', top_view=True)
    assert SCENE_PLATE_TOPVIEW_LEGEND in with_view
    assert '平视机位' in with_view
    assert '不要画成俯视图' in with_view
    # 纯 t2i（默认）不含图例——模板与旧版一致
    without_view = build_scene_plate_prompt('更衣室', ['门（正前方）'], '材质段。', '9:16')
    assert SCENE_PLATE_TOPVIEW_LEGEND not in without_view


def test_material_caption_fallback_stable_wording():
    caption = material_caption_fallback('更衣室', [SCENE_CODE])
    assert caption.startswith('更衣室内景：')
    assert '材质与光照风格保持写实日常' in caption
    # 同输入措辞稳定（桶间材质不漂移的兜底要求）
    assert caption == material_caption_fallback('更衣室', [SCENE_CODE])


# ==================== 生图注入侧覆盖判定 ====================

PLATE_URL = '/upload/location/plate/plate_b3.png'
BUCKET_ENTRY = scene_plate_record(PLATE_URL, 3, '9:16')
CODE_BODY = (
    "startScene('更衣室');\n"
    "makeStage('地面', 10, 10, 0, 0, {h: 0.1});\n"
    "makeStage('白色门', 1.2, 0.2, 0, -5, {h: 2.4});\n"
    "makeStage('左侧墙', 0.2, 10, -5, 0, {h: 3});\n"
    "makeProp('立柱洗手池', -2, -3, {});\n"
)
CODE_FACE_180 = CODE_BODY + 'setCamera(0, 1.6, 10, 0, 1.6, 0, 50);'  # delta=180 → 桶 3
CODE_BASELINE = CODE_BODY + 'setCamera(0, 1.6, -10, 0, 1.6, 0, 50);'  # 首镜基准机位（yaw=0）


def _prompt_with_plate(bucket=3, ratio='9:16', code=CODE_FACE_180, url=PLATE_URL):
    return {
        'three_scene_code': code,
        'scene_plate': {'url': url, 'bucket': bucket, 'ratio': ratio, 'generated_at': '2026-11-19'},
    }


def test_resolve_scene_plate_override_valid_hit():
    location = {'reference_yaw': 0, 'reference_images': [BUCKET_ENTRY], 'name': '更衣室'}
    resolved = resolve_scene_plate_override(_prompt_with_plate(), location)
    assert resolved == {
        'url': PLATE_URL,
        'bucket': 3,
        'ratio': '9:16',
        'note': resolved['note'],
    }
    # 每场景一张后桶图可能来自其他桶的触发镜视角，图例不再写「本镜机位方向」
    assert '同场景的空场景参考图' in resolved['note']
    assert '3D空间构图' in resolved['note']


def test_resolve_scene_plate_override_reuses_across_buckets():
    # 每场景一张（2026-11-19）：机位从 180° 改到 120°（桶 2，|Δ|≥90）仍复用桶3 图，
    # 不再要求分镜缓存桶号与重算桶号一致；url 以 location 条目为真源。
    location = {
        'reference_yaw': 0,
        'reference_images': [scene_plate_record(PLATE_URL, 3, '9:16')],
    }
    # yaw≈120°：dx=sin120*10≈8.66, dz=cos120*10=-5
    prompt = _prompt_with_plate(
        bucket=3,
        code='setCamera(-8.66, 1.6, 5, 0, 1.6, 0, 50);',
    )
    resolved = resolve_scene_plate_override(prompt, location)
    assert resolved is not None
    assert resolved['url'] == PLATE_URL
    assert resolved['bucket'] == 3


def test_resolve_scene_plate_override_rejects_small_delta():
    # |Δ|<90°（同向偏角）→ 走默认照片，不注入桶图
    location = {'reference_yaw': 0, 'reference_images': [BUCKET_ENTRY]}
    # yaw≈60°：dx=sin60*10≈8.66, dz=cos60*10=5
    prompt = _prompt_with_plate(code='setCamera(-8.66, 1.6, -5, 0, 1.6, 0, 50);')
    assert resolve_scene_plate_override(prompt, location) is None


def test_resolve_scene_plate_override_rejects_missing_baseline():
    assert resolve_scene_plate_override(_prompt_with_plate(), {'reference_images': [BUCKET_ENTRY]}) is None


def test_resolve_scene_plate_override_rejects_cleared_bucket():
    location = {'reference_yaw': 0, 'reference_images': []}
    assert resolve_scene_plate_override(_prompt_with_plate(), location) is None


def test_resolve_scene_plate_override_rejects_ratio_mismatch():
    location = {'reference_yaw': 0, 'reference_images': [scene_plate_record('/x.png', 3, '16:9')]}
    assert resolve_scene_plate_override(_prompt_with_plate(), location) is None


def test_resolve_scene_plate_override_rejects_no_code_or_no_plate():
    location = {'reference_yaw': 0, 'reference_images': [BUCKET_ENTRY]}
    assert resolve_scene_plate_override({'three_scene_code': ''}, location) is None
    assert resolve_scene_plate_override(_prompt_with_plate(), None) is None
    assert resolve_scene_plate_override(None, location) is None


# ==================== 服务编排：复用优先（验收标准 2） ====================

def _scene_row(scene_id, sort_order, code, location_id=15):
    return {
        'id': scene_id,
        'sort_order': sort_order,
        'title': f'分镜{scene_id}',
        'prompt_json': json.dumps({
            'three_scene_code': code,
            'location': {'id': location_id, 'name': '更衣室'},
        }, ensure_ascii=False),
    }


class _FakeLocation:
    def __init__(self, reference_yaw=None, reference_images=None, material_caption=None):
        self.id = 15
        self.name = '更衣室'
        self.reference_image = '/upload/location/pic/room.png'
        self.reference_yaw = reference_yaw
        self.reference_images = reference_images
        self.material_caption = material_caption


@pytest.fixture()
def angle_env(monkeypatch):
    import services.storyboard_spatial.scene_plate_angle_service as service

    state = {'location': _FakeLocation(), 'updates': [], 't2i_calls': 0}
    tools = {}

    def _get_scene(scene_id):
        return SimpleNamespace(
            id=2, storyboard_id=4, sort_order=2.0,
            prompt_json=json.dumps({
                'three_scene_code': CODE_FACE_180,
                'location': {'id': 15, 'name': '更衣室'},
            }, ensure_ascii=False),
        )

    def _list_rows(storyboard_id):
        # 分镜1（基准机位 yaw=0，同场景）+ 分镜2（本镜，机位差 180°）
        return [_scene_row(1, 1.0, CODE_BASELINE), _scene_row(2, 2.0, CODE_FACE_180)]

    def _get_location(location_id):
        return state['location']

    def _update(record_id, **kwargs):
        state['updates'].append(dict(kwargs))
        for key, value in kwargs.items():
            setattr(state['location'], key, value)
        return 1

    def _get_storyboard(storyboard_id):
        return SimpleNamespace(id=4, user_id=1, world_id=2)

    def _get_token(user_id):
        return 'tok-123'

    def _get_tool(project_id):
        return tools.get(int(project_id))

    def _t2i(**kwargs):
        state['t2i_calls'] += 1
        return {'success': True, 'project_ids': [9001]}

    monkeypatch.setattr(service.StoryboardSceneModel, 'get_by_id', staticmethod(_get_scene))
    monkeypatch.setattr(service.StoryboardSceneModel, 'list_by_storyboard', staticmethod(_list_rows))
    monkeypatch.setattr(service.LocationModel, 'get_by_id', staticmethod(_get_location))
    monkeypatch.setattr(service.LocationModel, 'update', staticmethod(_update))
    monkeypatch.setattr(service.StoryboardModel, 'get_by_id', staticmethod(_get_storyboard))
    monkeypatch.setattr(service.UserTokensModel, 'get_token_by_user_id', staticmethod(_get_token))
    monkeypatch.setattr(service.AIToolsModel, 'get_by_id', staticmethod(_get_tool))
    monkeypatch.setattr(service, 'generate_text_to_image', _t2i)

    def _fake_plate_path(result_url):
        state['plate_copy_calls'] = state.get('plate_copy_calls', 0) + 1
        return '/tmp/fake_scene_plate.png'

    monkeypatch.setattr(service, '_plate_local_path', _fake_plate_path)
    monkeypatch.setattr(
        service, 'get_config',
        lambda: {'server': {'host': 'http://127.0.0.1:13003'}},
    )
    state['tools'] = tools
    return state


def test_first_ensure_submits_t2i_then_reuse_never_resubmits(angle_env):
    # 第一次：基准初始化（首镜机位 yaw=180 写入 reference_yaw）→ 缺桶 → 提交 t2i
    state = angle_env
    first = ensure_scene_plate_phase1(1, '9:16')
    assert first['status'] == 'need_build'
    assert first['bucket'] == 3
    assert '白色门' in '\n'.join(first['orientation_lines'])
    # reference_yaw 已按首镜机位（yaw=0）落库作为朝向基准
    assert state['location'].reference_yaw == 0.0

    submitted = service_submit(angle_env, first)
    assert submitted['status'] == 'submitted'
    assert submitted['project_id'] == 9001
    assert state['t2i_calls'] == 1
    # t2i prompt 是纯文生图：方位清单 + 材质段，绝无照片路径
    assert '写实摄影风格' in submitted['prompt']

    # 出图完成 → 落库写回 location.reference_images
    state['tools'][9001] = SimpleNamespace(
        status=AI_TOOL_STATUS_COMPLETED, result_url='/upload/tmp/out.png', message='',
    )
    stored = scene_plate_status(1, 9001, ratio='9:16', bucket=3)
    assert stored['status'] == 'ready'
    assert stored['url'].endswith('.png')
    assert stored['url'].startswith('http://127.0.0.1:13003/upload/location/plate/')
    entry = find_bucket_plate(state['location'].reference_images, 3, '9:16')
    assert entry and entry['source'] == SCENE_PLATE_SOURCE

    # 第二次同桶请求：直接复用，t2i 调用次数仍为 1（0 次新增）——防漂移核心
    second = ensure_scene_plate_phase1(1, '9:16')
    assert second['status'] == 'ready'
    assert second['reused'] is True
    assert second['url'] == stored['relative_url']
    assert state['t2i_calls'] == 1


def test_phase1_not_needed_when_same_direction(angle_env):
    import services.storyboard_spatial.scene_plate_angle_service as service
    state = angle_env
    # 基准先写好（180），机位与基准同向（delta=0）→ 不进本机制
    state['location'].reference_yaw = 180.0
    result = ensure_scene_plate_phase1(1, '9:16')
    assert result['status'] == 'not_needed'
    assert result['delta'] == 0.0
    assert state['t2i_calls'] == 0


def test_baseline_anchors_to_same_location_first_shot(monkeypatch):
    # 真机教训（2026-11-19）：故事板首镜属于另一个场景（大厦大堂），
    # 更衣室的朝向基准必须锚到**同 location** 的首镜，而不是全板首镜。
    import services.storyboard_spatial.scene_plate_angle_service as service

    OTHER_LOC_CODE = 'setCamera(0, 1.6, 3.6, 0.5, 1.15, -0.3, 45);'  # 大堂首镜（yaw≈172）
    rows = [
        _scene_row(900, 0.0, OTHER_LOC_CODE, location_id=4),      # 别的场景的镜
        _scene_row(901, 1.0, CODE_BASELINE, location_id=15),      # 本场景首镜（yaw=0）
        _scene_row(902, 2.0, CODE_FACE_180, location_id=15),      # 本场景大偏角镜
    ]
    scene = SimpleNamespace(
        id=902, storyboard_id=4, sort_order=2.0,
        prompt_json=json.dumps({
            'three_scene_code': CODE_FACE_180,
            'location': {'id': 15, 'name': '更衣室'},
        }, ensure_ascii=False),
    )
    location = _FakeLocation()
    written = {}
    monkeypatch.setattr(service.StoryboardSceneModel, 'get_by_id', staticmethod(lambda sid: scene))
    monkeypatch.setattr(
        service.StoryboardSceneModel, 'list_by_storyboard', staticmethod(lambda sb: rows))
    monkeypatch.setattr(service.LocationModel, 'get_by_id', staticmethod(lambda lid: location))
    monkeypatch.setattr(
        service.LocationModel, 'update',
        staticmethod(lambda rid, **kw: written.update(kw) or 1),
    )
    result = ensure_scene_plate_phase1(902, '9:16')
    # 基准 = 本场景首镜 yaw=0（大堂首镜 yaw≈172 不参与）
    assert written.get('reference_yaw') == 0.0
    assert result['status'] == 'need_build'
    assert result['bucket'] == 3


def test_status_idempotent_after_bucket_stored(angle_env):
    # 真机事故回归（2026-11-19）：完成态重复 poll 每次都重拷文件并覆盖桶条目
    # （同一任务两次 poll 返回两个不同 uuid 文件名）。短路后文件拷贝只发生一次。
    import services.storyboard_spatial.scene_plate_angle_service as service
    state = angle_env
    first = ensure_scene_plate_phase1(1, '9:16')
    service_submit(angle_env, first)
    state['tools'][9001] = SimpleNamespace(
        status=AI_TOOL_STATUS_COMPLETED, result_url='/upload/tmp/out.png', message='',
    )
    stored = scene_plate_status(1, 9001, ratio='9:16', bucket=3)
    assert stored['status'] == 'ready'
    assert state.get('plate_copy_calls', 0) == 1

    # 第二次 poll：直接返回既有桶图，不再拷贝文件
    again = scene_plate_status(1, 9001, ratio='9:16', bucket=3)
    assert again['status'] == 'ready'
    assert again['reused'] is True
    assert again['relative_url'] == stored['relative_url']
    assert state.get('plate_copy_calls', 0) == 1  # 拷贝次数不增长


def test_phase1_missing_orientation_lines_degrades(angle_env):
    # 场景代码只有机位没有任何体块/道具 → 方位清单为空 → 降级默认照片
    import services.storyboard_spatial.scene_plate_angle_service as service
    state = angle_env
    state['location'].reference_yaw = 180.0
    bare_code = 'setCamera(0, 1.6, -10, 0, 1.6, 0, 50);'
    service.StoryboardSceneModel.get_by_id = staticmethod(lambda scene_id: SimpleNamespace(
        id=1, storyboard_id=4, sort_order=1.0,
        prompt_json=json.dumps({
            'three_scene_code': bare_code,
            'location': {'id': 15, 'name': '更衣室'},
        }, ensure_ascii=False),
    ))
    service.StoryboardSceneModel.list_by_storyboard = staticmethod(
        lambda storyboard_id: [_scene_row(1, 1.0, bare_code)]
    )
    result = ensure_scene_plate_phase1(1, '9:16')
    assert result['status'] == 'not_needed'
    assert result['reason'] == 'no_orientation'
    assert state['t2i_calls'] == 0


def test_phase1_not_needed_when_delta_under_90(angle_env):
    # DELTA_MIN 90°（2026-11-19 起）：|Δ|=60° 同向偏角 → 默认照片，不建桶图
    import services.storyboard_spatial.scene_plate_angle_service as service
    state = angle_env
    state['location'].reference_yaw = 0.0
    code60 = 'setCamera(-8.66, 1.6, -5, 0, 1.6, 0, 50);'  # yaw≈60°，delta≈60
    service.StoryboardSceneModel.get_by_id = staticmethod(lambda scene_id: SimpleNamespace(
        id=1, storyboard_id=4, sort_order=1.0,
        prompt_json=json.dumps({
            'three_scene_code': code60,
            'location': {'id': 15, 'name': '更衣室'},
        }, ensure_ascii=False),
    ))
    result = ensure_scene_plate_phase1(1, '9:16')
    assert result['status'] == 'not_needed'
    assert result['delta'] == pytest.approx(60.0, abs=0.1)
    assert state['t2i_calls'] == 0


def test_phase1_reuses_any_bucket_never_resubmits(angle_env):
    # 每场景一张：已有任意桶图（此例桶1，非本镜桶3、也非优先桶3）直接复用，
    # 不再要求精确桶匹配——桶图无共同视觉锚，多张必然互相矛盾
    state = angle_env
    state['location'].reference_yaw = 0.0
    state['location'].reference_images = [scene_plate_record('/b1.png', 1, '9:16')]
    result = ensure_scene_plate_phase1(1, '9:16')  # 本镜 delta=180 → 桶3
    assert result['status'] == 'ready'
    assert result['reused'] is True
    assert result['url'] == '/b1.png'
    assert state['t2i_calls'] == 0


def service_submit(angle_env, state_dict):
    return ensure_scene_plate_submit(state_dict, auth_token='req-tok')


def test_submit_top_view_uses_edit_image(angle_env, monkeypatch):
    # 带 3D 俯视鸟瞰参考：走 edit_image（鸟瞰示意图锚定空间结构），纯 t2i 不调用。
    # 相对 /upload/ 路径必须公网化——edit_image 的 SSRF 校验只收 http(s) 绝对 URL。
    import services.storyboard_spatial.scene_plate_angle_service as service
    state = angle_env
    phase = ensure_scene_plate_phase1(1, '9:16')
    assert phase['status'] == 'need_build'

    edit_calls = []

    def _edit(**kwargs):
        edit_calls.append(kwargs)
        return {'success': True, 'project_ids': [9100]}

    monkeypatch.setattr(service, 'edit_image', _edit)
    result = ensure_scene_plate_submit(
        phase, auth_token='req-tok', top_view_url='/upload/location/topview/t1.png',
    )
    assert result['status'] == 'submitted'
    assert result['ref_mode'] == 'top_view'
    assert len(edit_calls) == 1
    kwargs = edit_calls[0]
    assert kwargs['image_url'] == 'http://127.0.0.1:13003/upload/location/topview/t1.png'
    assert kwargs['lock_ratio'] is True
    assert kwargs['lock_count'] is True
    # prompt 带鸟瞰图例（俯视只定布局，成图平视照片）
    assert SCENE_PLATE_TOPVIEW_LEGEND in kwargs['prompt']
    assert state['t2i_calls'] == 0


def test_submit_top_view_absolute_url_passthrough(angle_env, monkeypatch):
    # 前端上传接口返回带 host 的绝对 URL：原样透传给 edit_image
    import services.storyboard_spatial.scene_plate_angle_service as service
    state = angle_env
    phase = ensure_scene_plate_phase1(1, '9:16')

    edit_calls = []

    def _edit(**kwargs):
        edit_calls.append(kwargs)
        return {'success': True, 'project_ids': [9101]}

    monkeypatch.setattr(service, 'edit_image', _edit)
    result = ensure_scene_plate_submit(
        phase, auth_token='req-tok',
        top_view_url='http://127.0.0.1:13003/upload/storyboard/pic/tv.png',
    )
    assert result['ref_mode'] == 'top_view'
    assert edit_calls[0]['image_url'] == 'http://127.0.0.1:13003/upload/storyboard/pic/tv.png'


def test_submit_top_view_rejects_non_upload_path(angle_env, monkeypatch):
    # 非本站上传路径（SSRF 面）：弃用鸟瞰 → 降级纯 t2i，绝不把外链喂给 image_edit
    import services.storyboard_spatial.scene_plate_angle_service as service
    state = angle_env
    phase = ensure_scene_plate_phase1(1, '9:16')

    edit_calls = []

    def _edit(**kwargs):
        edit_calls.append(kwargs)
        return {'success': True, 'project_ids': [9102]}

    monkeypatch.setattr(service, 'edit_image', _edit)
    result = ensure_scene_plate_submit(
        phase, auth_token='req-tok', top_view_url='http://evil.example.com/t.png',
    )
    assert result['ref_mode'] == 't2i'
    assert edit_calls == []
    assert state['t2i_calls'] == 1


def test_submit_top_view_failure_falls_back_to_t2i(angle_env, monkeypatch):
    # edit_image 抛错（如 image_edit 槽位未配模型）→ 降级纯 t2i，不阻断
    import services.storyboard_spatial.scene_plate_angle_service as service
    state = angle_env
    phase = ensure_scene_plate_phase1(1, '9:16')

    def _edit_fail(**kwargs):
        raise RuntimeError('image_edit model not configured')

    monkeypatch.setattr(service, 'edit_image', _edit_fail)
    result = ensure_scene_plate_submit(
        phase, auth_token='req-tok', top_view_url='/upload/location/topview/t1.png',
    )
    assert result['status'] == 'submitted'
    assert result['ref_mode'] == 't2i'
    assert state['t2i_calls'] == 1
    # 降级 prompt 无鸟瞰图例
    assert SCENE_PLATE_TOPVIEW_LEGEND not in result['prompt']


def test_submit_without_top_view_is_plain_t2i(angle_env):
    # 无鸟瞰（前端渲染失败/旧前端）→ 维持纯 t2i 现状
    state = angle_env
    phase = ensure_scene_plate_phase1(1, '9:16')
    result = ensure_scene_plate_submit(phase, auth_token='req-tok')
    assert result['status'] == 'submitted'
    assert result['ref_mode'] == 't2i'
    assert state['t2i_calls'] == 1


# ==================== CLI 参考项收集（场景项替换 + 图例） ====================

def _collect_with(prompt_json, location):
    from services.storyboard_agent_cli_service import StoryboardAgentCliService
    service = StoryboardAgentCliService()
    return service._collect_reference_image_items(
        prompt_json, '', characters=[], location=location, props=[], world_id=None
    )


def test_collect_swaps_location_item_with_bucket_plate():
    prompt_json = _prompt_with_plate()
    location = {
        'id': 15, 'name': '更衣室', 'reference_image': '/upload/location/pic/room.png',
        'reference_yaw': 0, 'reference_images': [BUCKET_ENTRY],
    }
    items = _collect_with(prompt_json, location)
    loc_items = [item for item in items if item.get('source_type') == 'location']
    assert len(loc_items) == 1
    # location 项替换为场景唯一桶图，不再是公共照片
    assert loc_items[0]['url'].endswith('plate_b3.png')
    assert '同场景的空场景参考图' in loc_items[0]['variant_label']
    # 参考序列仍只有一个场景项（无重复）
    urls = [item['url'] for item in items]
    assert urls.count(loc_items[0]['url']) == 1


def test_collect_keeps_default_photo_when_small_delta():
    # 机位偏角不足（|Δ|<90°）→ 保持默认照片原行为（零回归）
    prompt_json = _prompt_with_plate(code='setCamera(-8.66, 1.6, -5, 0, 1.6, 0, 50);')
    location = {
        'id': 15, 'name': '更衣室', 'reference_image': '/upload/location/pic/room.png',
        'reference_yaw': 0, 'reference_images': [BUCKET_ENTRY],
    }
    items = _collect_with(prompt_json, location)
    loc_items = [item for item in items if item.get('source_type') == 'location']
    assert loc_items and loc_items[0]['url'].endswith('room.png')


def test_collect_swaps_bucket_plate_across_buckets():
    # 机位跨桶（120°，|Δ|≥90）→ 仍替换为场景唯一桶图（复用优先，不精确匹配桶号）
    prompt_json = _prompt_with_plate(code='setCamera(-8.66, 1.6, 5, 0, 1.6, 0, 50);')
    location = {
        'id': 15, 'name': '更衣室', 'reference_image': '/upload/location/pic/room.png',
        'reference_yaw': 0, 'reference_images': [BUCKET_ENTRY],
    }
    items = _collect_with(prompt_json, location)
    loc_items = [item for item in items if item.get('source_type') == 'location']
    assert loc_items and loc_items[0]['url'].endswith('plate_b3.png')


def test_collect_appends_plate_when_location_has_no_photo():
    # 场景库无照片（未发过场景项）但桶图已建 → 补一张场景项
    prompt_json = _prompt_with_plate()
    location = {'id': 15, 'name': '更衣室', 'reference_yaw': 0, 'reference_images': [BUCKET_ENTRY]}
    items = _collect_with(prompt_json, location)
    loc_items = [item for item in items if item.get('source_type') == 'location']
    assert len(loc_items) == 1
    assert loc_items[0]['url'].endswith('plate_b3.png')


def test_collect_ignores_plate_without_baseline():
    # location 未启用过本机制（无 reference_yaw）→ 默认照片原行为
    prompt_json = _prompt_with_plate()
    location = {
        'id': 15, 'name': '更衣室', 'reference_image': '/upload/location/pic/room.png',
        'reference_images': [BUCKET_ENTRY],
    }
    items = _collect_with(prompt_json, location)
    loc_items = [item for item in items if item.get('source_type') == 'location']
    assert loc_items and loc_items[0]['url'].endswith('room.png')


def test_bucket_constant_contract():
    # 桶宽/阈值契约：6 桶；DELTA_MIN=90（2026-11-19 起，原 30° 半桶宽语义已废——
    # 同向偏角直接走默认照片，桶图越少越不易互相矛盾）
    assert StoryboardAutoGenerateConstants.SCENE_PLATE_BUCKET_DEG == 60
    assert StoryboardAutoGenerateConstants.SCENE_PLATE_DELTA_MIN == 90
    assert 360 % StoryboardAutoGenerateConstants.SCENE_PLATE_BUCKET_DEG == 0
    # 复用优先桶 = 180° 对面视角
    from services.storyboard_spatial.scene_plate_angle_cache import SCENE_PLATE_PREFERRED_BUCKET
    assert SCENE_PLATE_PREFERRED_BUCKET == 180 // StoryboardAutoGenerateConstants.SCENE_PLATE_BUCKET_DEG
