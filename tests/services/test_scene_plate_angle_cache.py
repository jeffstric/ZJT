"""对面空场景图（scene_plate_angle_cache / service）单元测试。

覆盖：
- 角度换算：normalize180 边界（±180/360/负角）、yaw_delta、
  uses_opposite_plate（|Δ|≥90 为对面半圈，不到 90 用默认照片）；
- 对面图条目：record 标签「对面」、不含桶号字段、find_reusable_plate 按画幅、
  merge_bucket_plate 对面图只留最新一张（2026-11-21 画幅固定 16:9 后清掉其他画幅存量条目）；
- 方位清单：相机系方位词（左/右/正前/背后）、地面跳过、手持道具跳过、
  近→远排序；长墙跨机位背后边缘仍可见不误标背后；
- prompt 组装（含鸟瞰参考图例）与简化材质段兜底；
- resolve_scene_plate_override：有效命中 / 对面半圈内换机位仍复用 / |Δ|<90 拒绝 /
  无基准 / 对面图被清 / ratio 不匹配 / 无代码；
- 服务编排：首次 ensure 提交（带鸟瞰走 image_edit 双参考 [鸟瞰, 照片]、照片
  缺失/非本站 fail-open 只传鸟瞰、无鸟瞰纯 t2i、edit 失败回落 t2i），出图
  落库后第二次 ensure 直接复用——生成调用次数为 0；
- CLI 参考项收集：|Δ|≥90 时场景项替换为对面图 + 图例注明；
  |Δ|<90 时保持默认照片。
"""
import hashlib
import json
from types import SimpleNamespace

import pytest

from config.constant import (
    AI_TOOL_STATUS_COMPLETED,
    SpatialPromptConstants,
    StoryboardAutoGenerateConstants,
)
from services.storyboard_spatial.three_code import normalize_three_scene_code
from services.storyboard_spatial.compass import azimuth_deg
from services.storyboard_spatial.scene_plate_angle_cache import (
    SCENE_PLATE_SOURCE,
    SCENE_PLATE_OPPOSITE_VIEW_ROLE,
    SCENE_PLATE_TOPVIEW_LEGEND,
    build_orientation_lines,
    build_scene_plate_prompt,
    camera_yaw_deg,
    find_reusable_plate,
    material_caption_fallback,
    merge_bucket_plate,
    normalize180,
    resolve_scene_plate_override,
    uses_opposite_plate,
    yaw_delta,
    scene_plate_record,
)
from services.storyboard_spatial.scene_plate_angle_service import (
    ensure_scene_plate_phase1,
    ensure_scene_plate_submit,
    scene_plate_status,
)


# ==================== 角度换算 ====================

import pytest


@pytest.fixture(autouse=True)
def _register_enterprise_spatial_provider(monkeypatch):
    """商业链路用例统一注册真实 Provider 并放行许可证 gate（本地无许可证）。"""
    import enterprise.services.license.runtime as license_runtime_module

    monkeypatch.setattr(license_runtime_module, "require_commercial_license", lambda: None)
    from services.storyboard_spatial.commercial_provider import (
        EnterpriseStoryboardSpatialProvider,
    )
    from services.storyboard_spatial import provider as spatial_provider_module

    monkeypatch.setattr(
        spatial_provider_module, "_provider", EnterpriseStoryboardSpatialProvider()
    )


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


def test_yaw_delta_and_opposite_half():
    # 偏角折进 (-180, 180]。不到 90° 用默认照片，达到或超过 90° 用对面图。
    assert yaw_delta(112, 0) == 112
    assert yaw_delta(200, 20) == 180
    assert yaw_delta(-10, 20) == -30
    assert uses_opposite_plate(89.9) is False
    assert uses_opposite_plate(-89.9) is False
    assert uses_opposite_plate(90) is True
    assert uses_opposite_plate(-90) is True
    assert uses_opposite_plate(180) is True
    assert uses_opposite_plate(-180) is True
    assert uses_opposite_plate(0) is False


def test_camera_yaw_deg_dict_and_tuple():
    # 罗盘方位角口径（世界元数据约定，与 compass.azimuth_deg 同口径）：
    # 视线 -Z = 北 = 0°
    assert camera_yaw_deg((0, 0, 10), (0, 0, 0)) == 0.0
    assert camera_yaw_deg({'x': 0, 'y': 0, 'z': 10}, {'x': 0, 'y': 0, 'z': 0}) == 0.0
    # 视线 +X = 东 = 90°；视线 +Z = 南 = 180°；视线 -X = 西 = 270°
    assert camera_yaw_deg((0, 0, 0), (10, 0, 0)) == 90.0
    assert camera_yaw_deg((0, 0, 0), (0, 0, 10)) == 180.0
    assert camera_yaw_deg((0, 0, 0), (-10, 0, 0)) == 270.0
    # 与罗盘公共层同一套数（全链路单一口径）
    assert camera_yaw_deg((1, 1.4, -1.61), (0.05, 1.5, -0.6)) == pytest.approx(
        azimuth_deg((0.05, -0.6), (1, -1.61)))
    # 退化（重合）None
    assert camera_yaw_deg((1, 2, 3), (1, 2, 3)) is None


# ==================== 桶图条目 ====================

def test_scene_plate_record_structure():
    entry = scene_plate_record('/upload/location/plate/a.png', '9:16', generated_at='2026-11-19 00:10:00')
    assert entry['url'] == '/upload/location/plate/a.png'
    assert entry['label'] == StoryboardAutoGenerateConstants.SCENE_PLATE_OPPOSITE_LABEL
    assert 'angle_bucket' not in entry
    assert 'bucket_center_delta' not in entry
    assert entry['ratio'] == '9:16'
    assert entry['source'] == SCENE_PLATE_SOURCE
    assert entry['material_caption_version'] == 1


def test_find_reusable_plate_matches_ratio_only():
    entries = [
        {'url': '/a.png', 'source': SCENE_PLATE_SOURCE, 'ratio': '9:16'},
        {'url': '/c.png', 'source': SCENE_PLATE_SOURCE, 'ratio': '16:9'},
        {'url': '/d.png', 'source': 'other', 'ratio': '9:16'},
    ]
    assert find_reusable_plate(entries, '9:16')['url'] == '/a.png'
    assert find_reusable_plate(entries, '16:9')['url'] == '/c.png'
    assert find_reusable_plate(entries, '4:3') is None
    assert find_reusable_plate(json.dumps(entries, ensure_ascii=False), '16:9')['url'] == '/c.png'
    assert find_reusable_plate(None, '9:16') is None
    assert find_reusable_plate([{'url': '/photo.png', 'label': '多角度'}], '9:16') is None
    assert find_reusable_plate([], '9:16') is None


def test_merge_bucket_plate_accepts_json_string_from_db():
    # 真机事故回归（2026-11-19）：LocationModel.get_by_id 返回原始 JSON text，
    # merge 把字符串当空数组会把已有条目整组丢掉。
    manual = {'url': '/photo.png', 'label': '90°'}
    old = scene_plate_record('/b1.png', '9:16')
    new = scene_plate_record('/b2.png', '9:16')
    raw = json.dumps([manual, old], ensure_ascii=False)
    merged = merge_bucket_plate(raw, new)
    assert [item['url'] for item in merged] == ['/photo.png', '/b2.png']
    assert merge_bucket_plate('not-json', new) == [new]


def test_merge_bucket_plate_keeps_only_latest_plate_entry():
    """2026-11-21 起对面图画幅固定 16:9、每场景一张：写回时清掉全部旧
    scene_plate_t2i 条目（含其他画幅的存量竖图），手传图不受影响。"""
    old = scene_plate_record('/old.png', '9:16')
    new = scene_plate_record('/new.png', '16:9')
    other_ratio = scene_plate_record('/wide.png', '16:9')
    unrelated = {'url': '/photo.png', 'label': '多角度'}
    merged = merge_bucket_plate([unrelated, old, other_ratio], new)
    assert [item['url'] for item in merged] == ['/photo.png', '/new.png']


def test_find_reusable_plate_one_per_ratio():
    plate = scene_plate_record('/b1.png', '9:16')
    assert find_reusable_plate([plate], '9:16')['url'] == '/b1.png'
    assert find_reusable_plate([scene_plate_record('/h.png', '16:9')], '9:16') is None
    assert find_reusable_plate(json.dumps([plate], ensure_ascii=False), '9:16')['label'] == '对面'


def test_find_reusable_plate_none_after_user_deletes_plate_entries():
    """编辑场景删掉朝向图并保存后（2026-11-21 修复）：写回列表只剩普通角度图，
    find_reusable_plate 不再返回旧图，下一个偏角 ≥90° 的镜按现规则新建。"""
    plain90 = {'label': '右侧 (90°)', 'angle': 'right', 'url': '/upload/location/pic/manual_90.png'}
    plain180 = {'label': '背面', 'angle': 'back', 'url': '/upload/location/pic/manual_180.png'}
    assert find_reusable_plate([plain90, plain180], '9:16') is None
    assert find_reusable_plate(json.dumps([plain90, plain180], ensure_ascii=False), '9:16') is None
    # 对照：条目还在时（删除前的行为）仍被复用，删除语义不影响未删除场景
    plate = scene_plate_record('/upload/location/plate/scene_plate_x.png', '9:16')
    assert find_reusable_plate([plain90, plate, plain180], '9:16')['url'] == plate['url']
    # 存量桶条目（旧模型，带 bucket_center_delta）被删后同样不再返回
    legacy_bucket = {
        'url': '/upload/location/plate/scene_plate_0dbc5017884a4e599202a05e700df4ef.png',
        'label': '朝向桶2(120°)', 'angle_bucket': 2, 'bucket_center_delta': 120,
        'ratio': '9:16', 'source': SCENE_PLATE_SOURCE,
        'material_caption_version': 1, 'generated_at': '2026-11-20 10:00:00',
    }
    assert find_reusable_plate([plain90, legacy_bucket, plain180], '9:16')['url'] == legacy_bucket['url']
    assert find_reusable_plate([plain90, plain180], '9:16') is None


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


def test_orientation_lines_entrance_gap_line_names_flanking_walls():
    """对面图门位纠偏（2026-11-21）：方位清单只列体块名，模型不知道两段墙
    之间的缺口是门洞——真机更衣室对面图把门画到右侧墙中部（默认照片的门在
    右墙近端、3D 的门洞在正前方尽头中央，两个参照都对不上）。缺口显式行
    要求门扇画在缺口正中。"""
    code = (
        "makeStage('地面', 6, 8, 0, 0, {h: 0.05});\n"
        "makeStage('近墙左段', 1.5, 0.2, -1.3, -4, {h: 2.9});\n"
        "makeStage('近墙右段', 1.5, 0.2, 1.3, -4, {h: 2.9});\n"
        "makeStage('门楣', 1.1, 0.2, 0, -4, {h: 0.8, y: 2.5});\n"
        "makeStage('尽头墙', 6, 0.2, 0, 4, {h: 2.9});\n"
        "setCamera(0.6, 1.6, 2.6, 0.2, 1.6, -2.6, 45);"
    )
    camera = {'eye': {'x': 0.6, 'y': 1.6, 'z': 2.6}, 'target': {'x': 0.2, 'y': 1.6, 'z': -2.6}, 'fov': 45}
    lines = build_orientation_lines([code], camera)
    text = '\n'.join(lines)
    assert '门洞（正前方）' in text
    assert '「近墙左段」和「近墙右段」之间' in text
    assert '禁止把门画在画面左右两侧的墙上' in text


def test_orientation_lines_entrance_gap_keeps_name_when_corner_walls_overlap():
    """墙角重叠不吞名：长墙端点越过缺口边 0.1m 时，简单合并会把相邻墙段
    吞进长墙名下（真机更衣室曾把门洞行配成「左墙」和「近墙右段」）。"""
    code = (
        "makeStage('地面', 6, 8, 0, 0, {h: 0.05});\n"
        "makeStage('左墙', 0.2, 8.2, -2.9, 0, {h: 2.9});\n"
        "makeStage('近墙左段', 1.5, 0.2, -1.3, -4, {h: 2.9});\n"
        "makeStage('近墙右段', 1.5, 0.2, 1.3, -4, {h: 2.9});\n"
        "makeStage('尽头墙', 6, 0.2, 0, 4, {h: 2.9});\n"
        "setCamera(0.6, 1.6, 2.6, 0.2, 1.6, -2.6, 45);"
    )
    camera = {'eye': {'x': 0.6, 'y': 1.6, 'z': 2.6}, 'target': {'x': 0.2, 'y': 1.6, 'z': -2.6}, 'fov': 45}
    lines = build_orientation_lines([code], camera)
    gap_lines = [line for line in lines if line.startswith('门洞')]
    assert len(gap_lines) == 1, lines
    assert '「近墙左段」和「近墙右段」之间' in gap_lines[0]


def test_orientation_lines_no_entrance_line_when_gap_not_visible():
    # 缺口在机位背后或贴机位带（该机位看不到门）：不输出门洞行
    code = (
        "makeStage('地面', 6, 8, 0, 0, {h: 0.05});\n"
        "makeStage('近墙左段', 1.5, 0.2, -1.3, -4, {h: 2.9});\n"
        "makeStage('近墙右段', 1.5, 0.2, 1.3, -4, {h: 2.9});\n"
        "makeStage('尽头墙', 6, 0.2, 0, 4, {h: 2.9});\n"
    )
    # 机位站进缺口前方贴机位带（default 形态：门洞就在脚边，画面里没有门）
    behind_cam = {'eye': {'x': 0.2, 'y': 1.6, 'z': -3.7}, 'target': {'x': 0.6, 'y': 1.3, 'z': 2.5}, 'fov': 45}
    assert not any('门洞' in line for line in build_orientation_lines([code], behind_cam))
    # 机位在屋内朝深处看（缺口在机位背后）：同样不输出
    outside_cam = {'eye': {'x': 0, 'y': 1.6, 'z': -3}, 'target': {'x': 0, 'y': 1.6, 'z': 3}, 'fov': 45}
    assert not any('门洞' in line for line in build_orientation_lines([code], outside_cam))


def test_orientation_lines_entrance_gap_on_side_wall_gets_side_word():
    # 缺口开在侧墙上（如车库侧门）：方位词跟随缺口实际方位。
    # 注意机位朝 +Z 时画面右=世界 -X（与「右墙后段（左侧）」同口径），
    # 世界 +X 的缺口在画面左
    code = (
        "makeStage('地面', 8, 6, 0, 0, {h: 0.05});\n"
        "makeStage('右墙前段', 0.2, 1.5, 4, -1.5, {h: 2.9});\n"
        "makeStage('右墙后段', 0.2, 1.5, 4, 1.5, {h: 2.9});\n"
        "makeStage('近墙', 8, 0.2, 0, -3, {h: 2.9});\n"
        "makeStage('尽头墙', 8, 0.2, 0, 3, {h: 2.9});\n"
        "setCamera(0, 1.6, -2, 0, 1.6, 2, 45);"
    )
    camera = {'eye': {'x': 0, 'y': 1.6, 'z': -2}, 'target': {'x': 0, 'y': 1.6, 'z': 2}, 'fov': 45}
    lines = build_orientation_lines([code], camera)
    gap_lines = [line for line in lines if line.startswith('门洞')]
    assert len(gap_lines) == 1, lines
    assert '门洞（左侧）' in gap_lines[0]
    assert '「右墙前段」和「右墙后段」之间' in gap_lines[0]
    # 方位词与缺口所在侧墙段的可见物行一致（同一相机系真源）
    assert '右墙后段（左侧）' in lines


def test_default_opposite_chirality_fixture_cabinet_swaps_side():
    """非对称夹具：柜排在 +x、洗手台在 -x。default 从 -z 朝 +z 看时柜在画面左，
    opposite 从 +z 朝 -z 看时柜到画面右。禁止翻转 _camera_basis 来「修好」。"""
    import math
    from services.storyboard_spatial.three_framing_repair import _camera_basis

    code = (
        "startScene('更衣室');\n"
        "makeStage('地面', 6, 8, 0, 0, {h: 0.05});\n"
        "makeStage('更衣柜排', 0.7, 1.2, 1.75, 0, {h: 2.2});\n"
        "makeStage('洗手台', 0.7, 1.2, -1.75, 0, {h: 0.9});\n"
        "setCamera(0.2, 1.6, -2.6, 0.6, 1.3, 2.5, 45);"
    )
    default_cam = {
        'eye': {'x': 0.2, 'y': 1.6, 'z': -2.6},
        'target': {'x': 0.6, 'y': 1.3, 'z': 2.5},
        'fov': 45,
    }
    opposite_cam = {
        'eye': {'x': 0.608, 'y': 1.6, 'z': 2.6},
        'target': {'x': 0.2, 'y': 1.6, 'z': -2.6},
        'fov': 45,
    }
    cabinet = (1.75, 1.1, 0.0)

    def ndc_x(camera, point):
        eye = (camera['eye']['x'], camera['eye']['y'], camera['eye']['z'])
        target = (camera['target']['x'], camera['target']['y'], camera['target']['z'])
        basis = _camera_basis(eye, target)
        x_axis, _y_axis, z_axis = basis
        rel = (point[0] - eye[0], point[1] - eye[1], point[2] - eye[2])
        vx = rel[0] * x_axis[0] + rel[1] * x_axis[1] + rel[2] * x_axis[2]
        vz = rel[0] * z_axis[0] + rel[1] * z_axis[1] + rel[2] * z_axis[2]
        tan_h = math.tan(math.radians(camera['fov']) / 2.0) * (16.0 / 9.0)
        return vx / (-vz * tan_h)

    assert ndc_x(default_cam, cabinet) < 0
    assert ndc_x(opposite_cam, cabinet) > 0
    default_lines = build_orientation_lines([code], default_cam)
    opposite_lines = build_orientation_lines([code], opposite_cam)
    assert '更衣柜排（左侧）' in default_lines
    assert '洗手台（右侧）' in default_lines
    assert '更衣柜排（右侧）' in opposite_lines
    assert '洗手台（左侧）' in opposite_lines


def test_orientation_lines_entrance_gap_store_beats_live_audit():
    """登记优先：entrances 快照（code_hash 匹配）里的门即使实时 audit 检不到
    （如两段墙的半开放场景 walls<3 直接跳过审计）也输出门洞行；hash 不匹配
    （场景被编辑过）回退实时，绝不用过期门位。"""
    code = (
        "makeStage('地面', 6, 8, 0, 0, {h: 0.05});\n"
        "makeStage('近墙左段', 1.5, 0.2, -1.3, -4, {h: 2.9});\n"
        "makeStage('近墙右段', 1.5, 0.2, 1.3, -4, {h: 2.9});\n"
    )
    camera = {'eye': {'x': 0.6, 'y': 1.6, 'z': 2.6}, 'target': {'x': 0.2, 'y': 1.6, 'z': -2.6}, 'fov': 45}
    stored_ok = {
        'code_hash': hashlib.md5(normalize_three_scene_code(code).encode('utf-8')).hexdigest()[:8],
        'entries': [{'edge': 'z-', 'from': -0.55, 'to': 0.55}],
    }
    lines = build_orientation_lines([code], camera, stored_entrances=stored_ok)
    assert any('门洞（正前方）' in line for line in lines)
    # hash 不匹配（场景被编辑过）→ 回退实时：walls<3 跳过审计 → 无门洞行
    stale = {'code_hash': 'deadbeef', 'entries': stored_ok['entries']}
    lines_stale = build_orientation_lines([code], camera, stored_entrances=stale)
    assert not any('门洞' in line for line in lines_stale)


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
    with_view = build_scene_plate_prompt(
        '更衣室', ['门（正前方）'], '材质段。', '9:16', reference_kinds=['top_view'],
    )
    assert '图1是' in with_view
    assert SCENE_PLATE_TOPVIEW_LEGEND in with_view
    assert '平视机位' in with_view
    assert '不要画成俯视图' in with_view
    assert '红色' in SCENE_PLATE_TOPVIEW_LEGEND and '蓝色' in SCENE_PLATE_TOPVIEW_LEGEND
    without_view = build_scene_plate_prompt('更衣室', ['门（正前方）'], '材质段。', '9:16')
    assert '图1是' not in without_view
    assert SCENE_PLATE_TOPVIEW_LEGEND not in without_view


def test_build_scene_plate_prompt_three_reference_roles():
    triple = build_scene_plate_prompt(
        '更衣室', ['更衣柜排（左侧）'], '材质段。', '16:9',
        reference_kinds=['opposite_view', 'top_view', 'photo'],
    )
    assert '图1是' in triple and SCENE_PLATE_OPPOSITE_VIEW_ROLE in triple
    assert '图2是本场景的俯视布局示意图' in triple
    assert '不得覆盖图1的机位' in triple
    assert '图3是本场景的实景照片' in triple
    assert '严禁照抄它的机位' in triple
    assert '脏旧磨损' in triple
    assert triple.index('图1是') < triple.index('图2是') < triple.index('图3是')
    view_only = build_scene_plate_prompt(
        '更衣室', [], '', '9:16', reference_kinds=['top_view'],
    )
    assert '实景照片' not in view_only
    t2i = build_scene_plate_prompt('更衣室', ['门（正前方）'], '材质段。', '9:16')
    assert '图1' not in t2i
    assert '图2' not in t2i
    assert '图3' not in t2i


def test_material_caption_fallback_stable_wording():
    caption = material_caption_fallback('更衣室', [SCENE_CODE])
    assert caption.startswith('更衣室内景：')
    assert '材质与光照风格保持写实日常' in caption
    # 同输入措辞稳定（桶间材质不漂移的兜底要求）
    assert caption == material_caption_fallback('更衣室', [SCENE_CODE])


# ==================== 生图注入侧覆盖判定 ====================

PLATE_URL = '/upload/location/plate/plate_b3.png'
BUCKET_ENTRY = scene_plate_record(PLATE_URL, '9:16')
CODE_BODY = (
    "startScene('更衣室');\n"
    "makeStage('地面', 10, 10, 0, 0, {h: 0.1});\n"
    "makeStage('白色门', 1.2, 0.2, 0, -5, {h: 2.4});\n"
    "makeStage('左侧墙', 0.2, 10, -5, 0, {h: 3});\n"
    "makeProp('立柱洗手池', -2, -3, {});\n"
)
# 机位朝向角口径 = 罗盘方位角（compass.azimuth_deg，2026-12-19 起）：
# 朝 -Z（北）= 0°，朝 +Z（南）= 180°；下同。
CODE_FACE_180 = CODE_BODY + 'setCamera(0, 1.6, 10, 0, 1.6, 0, 50);'  # 朝 -Z（方位角 0°），与基准差 180° → 对面半圈
CODE_BASELINE = CODE_BODY + 'setCamera(0, 1.6, -10, 0, 1.6, 0, 50);'  # 首镜基准机位（朝 +Z，方位角 180°）


def _prompt_with_plate(bucket=3, ratio='9:16', code=CODE_FACE_180, url=PLATE_URL):
    return {
        'three_scene_code': code,
        'scene_plate': {'url': url, 'bucket': bucket, 'ratio': ratio, 'generated_at': '2026-11-19'},
    }


def test_resolve_scene_plate_override_valid_hit():
    location = {'reference_yaw': 180, 'reference_images': [BUCKET_ENTRY], 'name': '更衣室'}
    resolved = resolve_scene_plate_override(_prompt_with_plate(), location)
    assert resolved['url'] == PLATE_URL
    assert resolved['ratio'] == '9:16'
    # 路线A机位隔离（2026-11-21 拍板）：返回结构带点名清单 + 隔离指令
    assert isinstance(resolved['entities'], list)
    assert '【机位归属' in resolved['isolation_prompt']
    # 逐图归属图例（路线A升级）：仅材质 + 严禁照抄视角，机位以 3D 构图截图为准
    assert '同场景对面视角空场景图' in resolved['note']
    assert '严禁照抄它的视角与构图' in resolved['note']
    assert '3D构图截图' in resolved['note']
    # location 无 three_scene_code → fail-open：不点名，只声明机位归属
    assert resolved['entities'] == []
    assert '不得出现' not in resolved['isolation_prompt']


def test_resolve_scene_plate_override_reuses_across_buckets():
    # 每场景一张（2026-11-19）：机位方位角 60°（dx=8.66, dz=-5）对基准 180°
    # 偏 120°（|Δ|≥90）仍复用同一张对面图，不再要求分镜缓存桶号与重算桶号
    # 一致；url 以 location 条目为真源。
    location = {
        'reference_yaw': 180,
        'reference_images': [scene_plate_record(PLATE_URL, '9:16')],
    }
    prompt = _prompt_with_plate(
        bucket=3,
        code='setCamera(-8.66, 1.6, 5, 0, 1.6, 0, 50);',
    )
    resolved = resolve_scene_plate_override(prompt, location)
    assert resolved is not None
    assert resolved['url'] == PLATE_URL
    assert 'bucket' not in resolved


def test_resolve_scene_plate_override_rejects_small_delta():
    # |Δ|<90°（同向偏角）→ 走默认照片，不注入桶图
    location = {'reference_yaw': 180, 'reference_images': [BUCKET_ENTRY]}
    # 方位角≈120°（dx=8.66, dz=5）：对基准 180° 偏 60°
    prompt = _prompt_with_plate(code='setCamera(-8.66, 1.6, -5, 0, 1.6, 0, 50);')
    assert resolve_scene_plate_override(prompt, location) is None


def test_resolve_scene_plate_override_rejects_missing_baseline():
    assert resolve_scene_plate_override(_prompt_with_plate(), {'reference_images': [BUCKET_ENTRY]}) is None


def test_resolve_scene_plate_override_rejects_cleared_bucket():
    location = {'reference_yaw': 180, 'reference_images': []}
    assert resolve_scene_plate_override(_prompt_with_plate(), location) is None


def test_resolve_scene_plate_override_rejects_ratio_mismatch():
    location = {'reference_yaw': 180, 'reference_images': [scene_plate_record('/x.png', '16:9')]}
    assert resolve_scene_plate_override(_prompt_with_plate(), location) is None


def test_resolve_scene_plate_override_rejects_no_code_or_no_plate():
    location = {'reference_yaw': 180, 'reference_images': [BUCKET_ENTRY]}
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
        # 分镜1（基准机位朝 +Z 即方位角 180°，同场景）+ 分镜2（本镜，机位差 180°）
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
    def _update_only_fields(record_id, **fields):
        tool = tools.get(int(record_id))
        if tool is None:
            tool = SimpleNamespace(
                id=int(record_id), status=0, result_url='', extra_config=None, message='',
            )
            tools[int(record_id)] = tool
        for key, value in fields.items():
            setattr(tool, key, value)
        return 1

    monkeypatch.setattr(service.AIToolsModel, 'get_by_id', staticmethod(_get_tool))
    monkeypatch.setattr(service.AIToolsModel, 'update_only_fields', staticmethod(_update_only_fields))
    import services.storyboard_spatial.plate_chirality_check as chirality
    monkeypatch.setattr(chirality.AIToolsModel, 'get_by_id', staticmethod(_get_tool))
    monkeypatch.setattr(chirality.AIToolsModel, 'update_only_fields', staticmethod(_update_only_fields))
    monkeypatch.setattr(service, 'generate_text_to_image', _t2i)
    monkeypatch.setattr(service, 'run_plate_chirality_check_sync', lambda *a, **k: None)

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
    # 第一次：基准初始化（首镜机位方位角 180° 写入 reference_yaw）→ 缺桶 → 提交 t2i
    state = angle_env
    first = ensure_scene_plate_phase1(1, '9:16')
    assert first['status'] == 'need_build'
    assert 'bucket' not in first
    assert '白色门' in '\n'.join(first['orientation_lines'])
    # reference_yaw 已按首镜机位（朝 +Z，罗盘方位角 180°）落库作为朝向基准
    assert state['location'].reference_yaw == 180.0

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
    entry = find_reusable_plate(state['location'].reference_images, '9:16')
    assert entry and entry['source'] == SCENE_PLATE_SOURCE
    assert entry['label'] == '对面'

    # 第二次同桶请求：直接复用，t2i 调用次数仍为 1（0 次新增）——防漂移核心
    second = ensure_scene_plate_phase1(1, '9:16')
    assert second['status'] == 'ready'
    assert second['reused'] is True
    assert second['url'] == stored['relative_url']
    assert state['t2i_calls'] == 1


def test_phase1_not_needed_when_same_direction(angle_env):
    import services.storyboard_spatial.scene_plate_angle_service as service
    state = angle_env
    # 基准先写好（0°，朝 -Z），机位与基准同向（delta=0）→ 不进本机制
    state['location'].reference_yaw = 0.0
    result = ensure_scene_plate_phase1(1, '9:16')
    assert result['status'] == 'not_needed'
    assert result['delta'] == 0.0
    assert state['t2i_calls'] == 0


def test_baseline_anchors_to_same_location_first_shot(monkeypatch):
    # 真机教训（2026-11-19）：故事板首镜属于另一个场景（大厦大堂），
    # 更衣室的朝向基准必须锚到**同 location** 的首镜，而不是全板首镜。
    import services.storyboard_spatial.scene_plate_angle_service as service

    OTHER_LOC_CODE = 'setCamera(0, 1.6, 3.6, 0.5, 1.15, -0.3, 45);'  # 大堂首镜（方位角≈7°）
    rows = [
        _scene_row(900, 0.0, OTHER_LOC_CODE, location_id=4),      # 别的场景的镜
        _scene_row(901, 1.0, CODE_BASELINE, location_id=15),      # 本场景首镜（方位角 180°）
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
    # 基准 = 本场景首镜方位角 180°（大堂首镜方位角≈7° 不参与）
    assert written.get('reference_yaw') == 180.0
    assert result['status'] == 'need_build'
    assert 'bucket' not in result


def test_baseline_prefers_world_default_anchor_yaw(monkeypatch):
    # 2026-11-20 口径升级：location 世界 default 锚点由 VL 按场景照片推导
    # （photo_camera_solver），基准初始化优先锚点 yaw（照片机位语义），
    # 无锚点才回退同 location 首镜机位（旧口径）。
    import services.storyboard_spatial.scene_plate_angle_service as service

    WORLD_WITH_ANCHOR = (
        "startScene('更衣室');\n"
        "makeStage('地面', 6, 7, 0, 0, {h: 0.05});\n"
        "setAnchor('default', 0, 1.6, -2.5, 0, 1.2, 2.8, 45);\n"
        "setAnchor('opposite', -1.2, 1.8, 2.9, 0, 1.6, 0, 45);"
    )
    rows = [
        _scene_row(901, 1.0, CODE_BASELINE, location_id=15),   # 首镜方位角 180°
        _scene_row(902, 2.0, CODE_FACE_180, location_id=15),   # 本镜方位角 0°
    ]
    scene = SimpleNamespace(
        id=902, storyboard_id=4, sort_order=2.0,
        prompt_json=json.dumps({
            'three_scene_code': CODE_FACE_180,
            'location': {'id': 15, 'name': '更衣室'},
        }, ensure_ascii=False),
    )
    # 锚点方位角：eye=(0,-2.5) → target=(0,2.8) 朝 +Z = 180°；首镜也是 180°。
    # 用反向锚点区分优先级：default 朝 -Z（方位角 0°），首镜 180°
    WORLD_REVERSED = WORLD_WITH_ANCHOR.replace(
        "setAnchor('default', 0, 1.6, -2.5, 0, 1.2, 2.8, 45)",
        "setAnchor('default', 0, 1.6, 2.5, 0, 1.2, -2.8, 45)",
    )
    location = _FakeLocation()
    location.three_scene_code = WORLD_REVERSED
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
    # 基准 = 锚点方位角 0°（照片机位），不是首镜 180°；
    # 本镜（CODE_FACE_180 方位角 0°）与照片同向 → not_needed 走默认照片
    assert written.get('reference_yaw') == 0.0
    assert result['status'] == 'not_needed'


def test_stale_reference_yaw_follows_new_photo_anchor(monkeypatch):
    # 重新拆分后世界换了，库存 reference_yaw 仍是上一份世界的照片朝向。
    # 新照片锚点朝 -Z（方位角 0°）。本镜朝 +Z（方位角 180°），跟上基准后偏角
    # 180°，落在对面半圈，用世界里的 opposite 锚点出图，不吃触发镜里的道具。
    import services.storyboard_spatial.scene_plate_angle_service as service

    world = (
        "startScene('更衣室');\n"
        "makeStage('近墙左段', 1.5, 0.2, -1.3, -3, {h: 2.9});\n"
        "setAnchor('default', 0, 1.6, 2.5, 0, 1.2, -2.8, 45);\n"
        "setAnchor('opposite', 0, 1.6, -2.6, 0, 1.6, 2.5, 45);"
    )
    # 朝 +Z：与新照片锚点（方位角 0°）正好对面。镜头代码里的眼镜不能进方位清单。
    shot_facing_opposite = (
        "startScene('更衣室');\n"
        "makeProp('眼镜', 0.2, 0.4);\n"
        "setCamera(0, 1.6, -10, 0, 1.6, 0, 50);"
    )
    scene = SimpleNamespace(
        id=902, storyboard_id=4, sort_order=2.0,
        prompt_json=json.dumps({
            'three_scene_code': shot_facing_opposite,
            'location': {'id': 15, 'name': '更衣室'},
        }, ensure_ascii=False),
    )
    location = _FakeLocation(reference_yaw=180.0)
    location.three_scene_code = world
    monkeypatch.setattr(service.StoryboardSceneModel, 'get_by_id', staticmethod(lambda sid: scene))
    monkeypatch.setattr(
        service.StoryboardSceneModel, 'list_by_storyboard',
        staticmethod(lambda sb: [_scene_row(902, 2.0, shot_facing_opposite)]),
    )
    monkeypatch.setattr(service.LocationModel, 'get_by_id', staticmethod(lambda lid: location))
    monkeypatch.setattr(
        service.LocationModel, 'update',
        staticmethod(lambda rid, **kw: setattr(location, 'reference_yaw', kw.get('reference_yaw', location.reference_yaw)) or 1),
    )
    result = ensure_scene_plate_phase1(902, '9:16')
    assert location.reference_yaw == 0.0
    assert result['status'] == 'need_build'
    assert result['anchor_source'] == 'opposite_anchor'
    assert 'bucket' not in result
    assert '近墙左段' in '\n'.join(result['orientation_lines'])
    assert '眼镜' not in '\n'.join(result['orientation_lines'])


def _anchor_json_row(monkeypatch, service, scene, location):
    """对面图 phase1 通用装置：场景行 + location 行 + 落库记录。"""
    monkeypatch.setattr(service.StoryboardSceneModel, 'get_by_id', staticmethod(lambda sid: scene))
    monkeypatch.setattr(
        service.StoryboardSceneModel, 'list_by_storyboard',
        staticmethod(lambda sb: [_scene_row(scene.id, scene.sort_order,
                                            _prompt_dict_code(scene))]),
    )
    monkeypatch.setattr(service.LocationModel, 'get_by_id', staticmethod(lambda lid: location))
    monkeypatch.setattr(
        service.LocationModel, 'update',
        staticmethod(lambda rid, **kw: setattr(location, 'reference_yaw',
                                               kw.get('reference_yaw', location.reference_yaw)) or 1),
    )


def _prompt_dict_code(scene):
    return json.loads(scene.prompt_json)['three_scene_code']


def test_phase1_anchor_json_authority_over_world_code(monkeypatch):
    """锚点权威（GLB 唯一权威 §30）：anchor_json 存在时 reference_yaw 与
    opposite 机位一律以它为准——世界码里的 setAnchor 不再被消费。

    世界码 default 锚点朝 -Z（方位角 0°）：若被消费 reference_yaw=0，本镜
    （方位角 0°）偏角 0 → not_needed；anchor_json default 朝 +Z（方位角 180°）
    才是正确基准 → 偏角 180 → 对面图 need_build。两分支结果互斥，可判定权威。
    """
    import services.storyboard_spatial.scene_plate_angle_service as service

    world = (
        "startScene('更衣室');\n"
        "makeStage('近墙左段', 1.5, 0.2, -1.3, -3, {h: 2.9});\n"
        "setAnchor('default', 0, 1.6, 2.5, 0, 1.2, -2.8, 45);\n"
        "setAnchor('opposite', 0, 1.6, -2.6, 0, 1.6, 2.5, 45);"
    )
    scene = SimpleNamespace(
        id=903, storyboard_id=4, sort_order=2.0,
        prompt_json=json.dumps({
            'three_scene_code': 'setCamera(0, 1.6, 10, 0, 1.6, 0, 50);',  # 朝 -Z，方位角 0°
            'location': {'id': 15, 'name': '更衣室'},
        }, ensure_ascii=False),
    )
    location = _FakeLocation(reference_yaw=None)
    location.three_scene_code = world
    location.anchor_json = json.dumps({
        'default': {'eye': {'x': 0.0, 'y': 1.6, 'z': -3.0},
                    'target': {'x': 0.0, 'y': 1.6, 'z': 0.0}, 'fov': 45},
        'opposite': {'eye': {'x': 0.0, 'y': 1.6, 'z': 3.0},
                     'target': {'x': 0.0, 'y': 1.6, 'z': 0.0}, 'fov': 45},
    })
    _anchor_json_row(monkeypatch, service, scene, location)
    result = ensure_scene_plate_phase1(903, '9:16')
    # 基准 = anchor_json default（方位角 180°），不是世界码 setAnchor（方位角 0°）
    assert location.reference_yaw == 180.0
    assert result['status'] == 'need_build'
    assert result['anchor_source'] == 'opposite_anchor'
    assert '近墙左段' in '\n'.join(result['orientation_lines'])
    # 方位清单重放的是世界码体块（非空世界码）
    assert result['codes'] == [world]


def test_phase1_pure_glb_scene_opposite_fails_open(monkeypatch):
    """纯 GLB 场景（无世界码）：opposite 锚点存在但无体块可重放 →
    空方位清单 → not_needed（GLB 场景朝向图由前端鸟瞰通道承载，fail-open）。"""
    import services.storyboard_spatial.scene_plate_angle_service as service

    scene = SimpleNamespace(
        id=904, storyboard_id=4, sort_order=2.0,
        prompt_json=json.dumps({
            'three_scene_code': 'setCamera(0, 1.6, 10, 0, 1.6, 0, 50);',  # 朝 -Z，方位角 0°
            'location': {'id': 15, 'name': '更衣室'},
        }, ensure_ascii=False),
    )
    location = _FakeLocation(reference_yaw=None)
    location.three_scene_code = None
    location.anchor_json = json.dumps({
        'default': {'eye': {'x': 0.0, 'y': 1.6, 'z': -3.0},
                    'target': {'x': 0.0, 'y': 1.6, 'z': 0.0}, 'fov': 45},
        'opposite': {'eye': {'x': 0.0, 'y': 1.6, 'z': 3.0},
                     'target': {'x': 0.0, 'y': 1.6, 'z': 0.0}, 'fov': 45},
    })
    _anchor_json_row(monkeypatch, service, scene, location)
    result = ensure_scene_plate_phase1(904, '9:16')
    # 基准仍由 anchor_json 写入（方位角 180°）；对面图因无体块清单 fail-open
    assert location.reference_yaw == 180.0
    assert result['status'] == 'not_needed'
    assert result['reason'] == 'no_orientation'


GLB_URL = '/upload/scene/glb/room.glb'


def test_phase1_glb_bound_without_anchor_has_no_baseline(monkeypatch):
    """以世界元数据为准（2026-12-19）：绑定 GLB 但没有 anchor_json 的场景，
    旧体块世界里的 setAnchor 与库内遗留 reference_yaw 都不作朝向基准——
    否则偏角整圈反向（真机故事板 14 大堂 15 镜全反）。返回 not_needed 且不写库。"""
    import services.storyboard_spatial.scene_plate_angle_service as service

    world = (
        "startScene('更衣室');\n"
        "makeStage('近墙左段', 1.5, 0.2, -1.3, -3, {h: 2.9});\n"
        "setAnchor('default', 0, 1.6, 2.5, 0, 1.2, -2.8, 45);\n"
        "setAnchor('opposite', 0, 1.6, -2.6, 0, 1.6, 2.5, 45);"
    )
    scene = SimpleNamespace(
        id=905, storyboard_id=4, sort_order=2.0,
        prompt_json=json.dumps({
            # 朝 -Z（方位角 0°）：与体块世界 default 锚点同向。若回退旧世界 →
            # 基准 0°、偏角 0（not_needed 带 delta=0）；若吃库存遗留值 180° →
            # 偏角 180° 去建对面图。无基准 → not_needed(no_reference_yaw)，三分支可判定。
            'three_scene_code': 'setCamera(0, 1.6, 10, 0, 1.6, 0, 50);',
            'location': {'id': 15, 'name': '更衣室'},
        }, ensure_ascii=False),
    )
    location = _FakeLocation(reference_yaw=180.0)  # 旧体块世界遗留值
    location.glb_url = GLB_URL
    location.anchor_json = None
    location.three_scene_code = world
    _anchor_json_row(monkeypatch, service, scene, location)
    result = ensure_scene_plate_phase1(905, '9:16')
    assert result['status'] == 'not_needed'
    assert result['reason'] == 'no_reference_yaw'
    assert 'delta' not in result
    assert location.reference_yaw == 180.0  # 不写库


def test_phase1_glb_bound_does_not_replay_block_world(monkeypatch):
    """绑定 GLB 且有 anchor_json：对面图方位清单不再重放旧体块世界码、
    不消费旧门位登记（与 GLB 不是同一世界）→ 空清单 fail-open。"""
    import services.storyboard_spatial.scene_plate_angle_service as service

    world = (
        "startScene('更衣室');\n"
        "makeStage('近墙左段', 1.5, 0.2, -1.3, -3, {h: 2.9});\n"
        "setAnchor('default', 0, 1.6, 2.5, 0, 1.2, -2.8, 45);\n"
        "setAnchor('opposite', 0, 1.6, -2.6, 0, 1.6, 2.5, 45);"
    )
    scene = SimpleNamespace(
        id=906, storyboard_id=4, sort_order=2.0,
        prompt_json=json.dumps({
            'three_scene_code': 'setCamera(0, 1.6, 10, 0, 1.6, 0, 50);',  # 朝 -Z，方位角 0°
            'location': {'id': 15, 'name': '更衣室'},
        }, ensure_ascii=False),
    )
    entrances = json.dumps([{
        'edge': 'z-', 'from': -0.7, 'to': 0.7,
        'center': {'x': 0.0, 'z': -4.625}, 'width': 1.4, 'kind': 'gap', 'code_hash': 'deadbeef',
    }])
    location = _FakeLocation(reference_yaw=None)
    location.glb_url = GLB_URL
    location.three_scene_code = world
    location.entrances = entrances
    location.anchor_json = json.dumps({
        'default': {'eye': {'x': 0.0, 'y': 1.6, 'z': -3.0},
                    'target': {'x': 0.0, 'y': 1.6, 'z': 0.0}, 'fov': 45},   # 朝 +Z，方位角 180°
        'opposite': {'eye': {'x': 0.0, 'y': 1.6, 'z': 3.0},
                     'target': {'x': 0.0, 'y': 1.6, 'z': 0.0}, 'fov': 45},
    })
    _anchor_json_row(monkeypatch, service, scene, location)

    captured = {}
    real_build = service.build_orientation_lines

    def _spy(codes, camera, stored_entrances=None):
        captured['codes'] = list(codes or [])
        captured['stored_entrances'] = stored_entrances
        return real_build(codes, camera, stored_entrances=stored_entrances)

    monkeypatch.setattr(service, 'build_orientation_lines', _spy)
    result = ensure_scene_plate_phase1(906, '9:16')
    # 基准 = anchor_json default（方位角 180°）；本镜偏角 180° → 走到方位清单
    assert location.reference_yaw == 180.0
    # 旧体块世界码与门位登记都不进方位清单 → fail-open
    assert captured['codes'] == []
    assert captured['stored_entrances'] is None
    assert result['status'] == 'not_needed'
    assert result['reason'] == 'no_orientation'


def test_resolve_override_glb_bound_without_anchor_rejects():
    """生图注入侧同口径：绑定 GLB、无 anchor_json → 不拿库内 reference_yaw 当基准。"""
    location = {
        'reference_yaw': 180, 'reference_images': [BUCKET_ENTRY],
        'glb_url': GLB_URL, 'anchor_json': None,
        'three_scene_code': "startScene('更衣室');\nsetAnchor('default', 0, 1.6, 2.5, 0, 1.2, -2.8, 45);",
    }
    assert resolve_scene_plate_override(_prompt_with_plate(), location) is None
    # 有权威 default 锚点 → 照常判定（本镜朝 -Z，对基准 180° 偏 180° → 注入）
    anchored = dict(location, anchor_json=json.dumps({
        'default': {'eye': {'x': 0.0, 'y': 1.6, 'z': -3.0},
                    'target': {'x': 0.0, 'y': 1.6, 'z': 0.0}, 'fov': 45},
    }))
    resolved = resolve_scene_plate_override(_prompt_with_plate(), anchored)
    assert resolved is not None and resolved['url'] == PLATE_URL
    # GLB 绑定场景不重放旧体块世界：隔离实体清单为空
    assert resolved['entities'] == []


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


def test_status_first_chirality_fail_retries_without_saving(angle_env, monkeypatch):
    import services.storyboard_spatial.scene_plate_angle_service as service
    state = angle_env
    phase = ensure_scene_plate_phase1(1, '9:16')
    ensure_scene_plate_submit(phase, auth_token='req-tok')
    state['tools'][9001] = SimpleNamespace(
        status=AI_TOOL_STATUS_COMPLETED, result_url='/upload/tmp/out.png',
        message='', extra_config=None,
    )
    monkeypatch.setattr(service, 'run_plate_chirality_check_sync', lambda *a, **k: {
        'verdict': 'fail',
        'attempt': 1,
        'mismatches': [{'name': '更衣柜', 'expected_side': 'left', 'observed_side': 'right'}],
        'opposite_view_url': 'http://127.0.0.1:13003/upload/location/opposite/o1.jpg',
        'top_view_url': 'http://127.0.0.1:13003/upload/location/topview/t1.png',
    })
    edit_calls = []

    def _edit(**kwargs):
        edit_calls.append(kwargs)
        return {'success': True, 'project_ids': [9200]}

    monkeypatch.setattr(service, 'edit_image', _edit)
    result = scene_plate_status(1, 9001, ratio='9:16')
    assert result['status'] == 'submitted'
    assert result['project_id'] == 9200
    assert result['chirality_retry'] is True
    assert state.get('plate_copy_calls', 0) == 0
    assert state['location'].reference_images in (None, [],)
    assert edit_calls[0]['image_url'].startswith(
        'http://127.0.0.1:13003/upload/location/opposite/o1.jpg,'
    )


def test_status_second_chirality_fail_accepts_image(angle_env, monkeypatch):
    import services.storyboard_spatial.scene_plate_angle_service as service
    state = angle_env
    phase = ensure_scene_plate_phase1(1, '9:16')
    ensure_scene_plate_submit(phase, auth_token='req-tok')
    state['tools'][9001] = SimpleNamespace(
        status=AI_TOOL_STATUS_COMPLETED, result_url='/upload/tmp/out.png',
        message='', extra_config=None,
    )
    monkeypatch.setattr(service, 'run_plate_chirality_check_sync', lambda *a, **k: {
        'verdict': 'fail',
        'attempt': 2,
        'mismatches': [{'name': '更衣柜', 'expected_side': 'left', 'observed_side': 'right'}],
    })
    result = scene_plate_status(1, 9001, ratio='9:16')
    assert result['status'] == 'ready'
    assert result['chirality_verdict'] == 'fail'
    assert result['chirality_mismatches']
    assert state.get('plate_copy_calls', 0) == 1


def test_phase1_missing_orientation_lines_degrades(angle_env):
    # 场景代码只有机位没有任何体块/道具 → 方位清单为空 → 降级默认照片
    import services.storyboard_spatial.scene_plate_angle_service as service
    state = angle_env
    state['location'].reference_yaw = 0.0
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
    state['location'].reference_yaw = 180.0
    code60 = 'setCamera(-8.66, 1.6, -5, 0, 1.6, 0, 50);'  # 方位角≈120°，对基准 180° 偏 60°
    service.StoryboardSceneModel.get_by_id = staticmethod(lambda scene_id: SimpleNamespace(
        id=1, storyboard_id=4, sort_order=1.0,
        prompt_json=json.dumps({
            'three_scene_code': code60,
            'location': {'id': 15, 'name': '更衣室'},
        }, ensure_ascii=False),
    ))
    result = ensure_scene_plate_phase1(1, '9:16')
    assert result['status'] == 'not_needed'
    assert result['delta'] == pytest.approx(-60.0, abs=0.1)
    assert state['t2i_calls'] == 0


def test_phase1_reuses_any_bucket_never_resubmits(angle_env):
    # 每场景每画幅一张：已有对面图直接复用，不再按 60° 槽位另建。
    state = angle_env
    state['location'].reference_yaw = 180.0
    state['location'].reference_images = [scene_plate_record('/b1.png', '9:16')]
    result = ensure_scene_plate_phase1(1, '9:16')  # 本镜 delta=180，仍复用这一张
    assert result['status'] == 'ready'
    assert result['reused'] is True
    assert result['url'] == '/b1.png'
    assert state['t2i_calls'] == 0


def service_submit(angle_env, state_dict):
    return ensure_scene_plate_submit(state_dict, auth_token='req-tok')


def test_submit_top_view_uses_edit_image(angle_env, monkeypatch):
    # 带俯视鸟瞰 + 合法照片：走 edit_image，顺序 [俯视, 照片]。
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
    assert result['ref_mode'] == 'top_view+photo'
    assert len(edit_calls) == 1
    kwargs = edit_calls[0]
    assert kwargs['image_url'] == (
        'http://127.0.0.1:13003/upload/location/topview/t1.png,'
        'http://127.0.0.1:13003/upload/location/pic/room.png'
    )
    assert kwargs['lock_ratio'] is True
    assert kwargs['lock_count'] is True
    assert '图1是' in kwargs['prompt']
    assert SCENE_PLATE_TOPVIEW_LEGEND in kwargs['prompt']
    assert '图2是本场景的实景照片' in kwargs['prompt']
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
    assert result['ref_mode'] == 'top_view+photo'
    assert edit_calls[0]['image_url'].startswith(
        'http://127.0.0.1:13003/upload/storyboard/pic/tv.png,'
    )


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


def test_submit_three_references_exact_order(angle_env, monkeypatch):
    import services.storyboard_spatial.scene_plate_angle_service as service
    phase = ensure_scene_plate_phase1(1, '9:16')
    edit_calls = []

    def _edit(**kwargs):
        edit_calls.append(kwargs)
        return {'success': True, 'project_ids': [9103]}

    monkeypatch.setattr(service, 'edit_image', _edit)
    result = ensure_scene_plate_submit(
        phase, auth_token='req-tok',
        opposite_view_url='/upload/location/opposite/o1.jpg',
        top_view_url='/upload/location/topview/t1.png',
    )
    assert result['ref_mode'] == 'opposite_view+top_view+photo'
    assert edit_calls[0]['image_url'] == (
        'http://127.0.0.1:13003/upload/location/opposite/o1.jpg,'
        'http://127.0.0.1:13003/upload/location/topview/t1.png,'
        'http://127.0.0.1:13003/upload/location/pic/room.png'
    )
    prompt = edit_calls[0]['prompt']
    assert '图1是' in prompt and SCENE_PLATE_OPPOSITE_VIEW_ROLE in prompt
    assert '图2是本场景的俯视布局示意图' in prompt
    assert '图3是本场景的实景照片' in prompt
    assert prompt.index('图1是') < prompt.index('图2是') < prompt.index('图3是')


def test_submit_photo_missing_falls_back_to_topview_only(angle_env, monkeypatch):
    import services.storyboard_spatial.scene_plate_angle_service as service
    state = angle_env
    state['location'].reference_image = ''
    phase = ensure_scene_plate_phase1(1, '9:16')
    edit_calls = []

    def _edit(**kwargs):
        edit_calls.append(kwargs)
        return {'success': True, 'project_ids': [9104]}

    monkeypatch.setattr(service, 'edit_image', _edit)
    result = ensure_scene_plate_submit(
        phase, auth_token='req-tok',
        opposite_view_url='/upload/location/opposite/o1.jpg',
        top_view_url='/upload/location/topview/t1.png',
    )
    assert result['ref_mode'] == 'opposite_view+top_view'
    assert edit_calls[0]['image_url'] == (
        'http://127.0.0.1:13003/upload/location/opposite/o1.jpg,'
        'http://127.0.0.1:13003/upload/location/topview/t1.png'
    )
    assert '实景照片' not in edit_calls[0]['prompt']


def test_submit_photo_non_site_path_degrades_item(angle_env, monkeypatch):
    import services.storyboard_spatial.scene_plate_angle_service as service
    state = angle_env
    state['location'].reference_image = 'http://evil.example.com/p.png'
    phase = ensure_scene_plate_phase1(1, '9:16')
    edit_calls = []

    def _edit(**kwargs):
        edit_calls.append(kwargs)
        return {'success': True, 'project_ids': [9105]}

    monkeypatch.setattr(service, 'edit_image', _edit)
    result = ensure_scene_plate_submit(
        phase, auth_token='req-tok', top_view_url='/upload/location/topview/t1.png',
    )
    assert result['ref_mode'] == 'top_view'
    assert 'evil.example.com' not in edit_calls[0]['image_url']
    assert '实景照片' not in edit_calls[0]['prompt']


def test_submit_same_host_non_upload_rejected(angle_env, monkeypatch):
    import services.storyboard_spatial.scene_plate_angle_service as service
    phase = ensure_scene_plate_phase1(1, '9:16')
    edit_calls = []

    def _edit(**kwargs):
        edit_calls.append(kwargs)
        return {'success': True, 'project_ids': [9106]}

    monkeypatch.setattr(service, 'edit_image', _edit)
    result = ensure_scene_plate_submit(
        phase, auth_token='req-tok',
        opposite_view_url='http://127.0.0.1:13003/api/not-upload.png',
        top_view_url='/upload/location/topview/t1.png',
    )
    assert result['ref_mode'] == 'top_view+photo'
    assert '/api/not-upload.png' not in edit_calls[0]['image_url']
    assert edit_calls[0]['image_url'].startswith(
        'http://127.0.0.1:13003/upload/location/topview/t1.png,'
    )


def test_submit_photo_only_is_plain_t2i(angle_env, monkeypatch):
    import services.storyboard_spatial.scene_plate_angle_service as service
    state = angle_env
    phase = ensure_scene_plate_phase1(1, '9:16')
    edit_calls = []
    monkeypatch.setattr(service, 'edit_image', lambda **kwargs: edit_calls.append(kwargs) or {'success': True, 'project_ids': [1]})
    result = ensure_scene_plate_submit(phase, auth_token='req-tok')
    assert result['ref_mode'] == 't2i'
    assert edit_calls == []
    assert state['t2i_calls'] == 1
    assert '图1' not in result['prompt']


# ==================== CLI 参考项收集（场景项替换 + 图例） ====================

def _collect_with(prompt_json, location, *, plate_enabled=True):
    """收集参考项。plate_enabled 默认 True：2026-12-07 起对面图注入默认停用
    （SCENE_PLATE_INJECTION_ENABLED=False），但代码与 DB 资产全部保留，
    这些用例继续覆盖「置 True 即回滚」的存量路径。"""
    from config.constant import StoryboardFeatureFlags
    from services.storyboard_agent_cli_service import StoryboardAgentCliService
    previous = StoryboardFeatureFlags.SCENE_PLATE_INJECTION_ENABLED
    StoryboardFeatureFlags.SCENE_PLATE_INJECTION_ENABLED = plate_enabled
    try:
        service = StoryboardAgentCliService()
        return service._collect_reference_image_items(
            prompt_json, '', characters=[], location=location, props=[], world_id=None
        )
    finally:
        StoryboardFeatureFlags.SCENE_PLATE_INJECTION_ENABLED = previous


def test_collect_keeps_default_photo_when_plate_injection_disabled():
    # 2026-12-07 默认停用对面图注入：即使 |Δ|≥90° 且桶图在库，场景项仍用默认照片
    # （场景顶视图在 generate_image 里另行替换，不走这条路径）。
    prompt_json = _prompt_with_plate()
    location = {
        'id': 15, 'name': '更衣室', 'reference_image': '/upload/location/pic/room.png',
        'reference_yaw': 180, 'reference_images': [BUCKET_ENTRY],
    }
    items = _collect_with(prompt_json, location, plate_enabled=False)
    loc_items = [item for item in items if item.get('source_type') == 'location']
    assert len(loc_items) == 1
    assert loc_items[0]['url'].endswith('room.png')


def test_collect_swaps_location_item_with_bucket_plate():
    prompt_json = _prompt_with_plate()
    location = {
        'id': 15, 'name': '更衣室', 'reference_image': '/upload/location/pic/room.png',
        'reference_yaw': 180, 'reference_images': [BUCKET_ENTRY],
    }
    items = _collect_with(prompt_json, location)
    loc_items = [item for item in items if item.get('source_type') == 'location']
    assert len(loc_items) == 1
    # location 项替换为场景唯一桶图，不再是公共照片
    assert loc_items[0]['url'].endswith('plate_b3.png')
    assert '同场景对面视角空场景图' in loc_items[0]['variant_label']
    # 参考序列仍只有一个场景项（无重复）
    urls = [item['url'] for item in items]
    assert urls.count(loc_items[0]['url']) == 1


def test_collect_keeps_default_photo_when_small_delta():
    # 机位偏角不足（|Δ|<90°）→ 保持默认照片原行为（零回归）
    prompt_json = _prompt_with_plate(code='setCamera(-8.66, 1.6, -5, 0, 1.6, 0, 50);')
    location = {
        'id': 15, 'name': '更衣室', 'reference_image': '/upload/location/pic/room.png',
        'reference_yaw': 180, 'reference_images': [BUCKET_ENTRY],
    }
    items = _collect_with(prompt_json, location)
    loc_items = [item for item in items if item.get('source_type') == 'location']
    assert loc_items and loc_items[0]['url'].endswith('room.png')


def test_collect_swaps_bucket_plate_across_buckets():
    # 机位跨桶（方位角 60°，对基准 180° 偏 120°，|Δ|≥90）→ 仍替换为场景唯一桶图（复用优先，不精确匹配桶号）
    prompt_json = _prompt_with_plate(code='setCamera(-8.66, 1.6, 5, 0, 1.6, 0, 50);')
    location = {
        'id': 15, 'name': '更衣室', 'reference_image': '/upload/location/pic/room.png',
        'reference_yaw': 180, 'reference_images': [BUCKET_ENTRY],
    }
    items = _collect_with(prompt_json, location)
    loc_items = [item for item in items if item.get('source_type') == 'location']
    assert loc_items and loc_items[0]['url'].endswith('plate_b3.png')


def test_collect_appends_plate_when_location_has_no_photo():
    # 场景库无照片（未发过场景项）但桶图已建 → 补一张场景项
    prompt_json = _prompt_with_plate()
    location = {'id': 15, 'name': '更衣室', 'reference_yaw': 180, 'reference_images': [BUCKET_ENTRY]}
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


def test_opposite_plate_constant_contract():
    # 只按 90° 把一圈分成默认照片和对面图。对面图标签固定，不再按 60° 起名。
    assert StoryboardAutoGenerateConstants.SCENE_PLATE_DELTA_MIN == 90
    assert StoryboardAutoGenerateConstants.SCENE_PLATE_OPPOSITE_LABEL == '对面'
    assert not hasattr(StoryboardAutoGenerateConstants, 'SCENE_PLATE_BUCKET_DEG')


# ==================== 机位隔离指令（路线A，2026-11-21 拍板实施） ====================

from services.storyboard_spatial.scene_plate_angle_cache import (  # noqa: E402
    build_isolation_geometry_line,
    build_plate_isolation_prompt,
    compute_isolation_entities,
)

# 保安更衣室缩样（真机 location10 / scene805 同构）：门墙在 -z，机位在东面
# 靠洗手台、朝门看。洗手台/方镜/挂衣钩在真机位身后或身旁（真实视野不可见），
# 更衣柜/长凳/门在前方视野内。
ISO_WORLD = (
    "startScene('保安更衣室');\n"
    "makeStage('地面', 4.2, 6.0, 0, 0, {h: 0.1});\n"
    "makeStage('左侧墙', 0.2, 6.0, -2.1, 0, {h: 3});\n"
    "makeStage('右侧墙', 0.2, 6.0, 2.1, 0, {h: 3});\n"
    "makeStage('门墙左段', 4.2, 0.2, 0, -3, {h: 3});\n"
    "makeStage('白色门', 1.2, 0.2, 0, -3, {h: 2.4});\n"
    "makeStage('洗手台', 0.5, 0.9, 1.75, 1.6, {h: 0.9});\n"
    "makeStage('方镜', 0.6, 0.05, 2.0, 1.7, {h: 0.8, y: 1.0});\n"
    "makeStage('更衣柜', 0.7, 4.0, -1.75, -0.2, {h: 2.2});\n"
    "makeStage('长凳', 0.6, 2.6, 0.4, 0.4, {h: 0.45});\n"
    "makeProp('挂衣钩', 2.05, 1.75, {});\n"
)
# 与 scene805 同构的真机位：eye(1.87, 1.5) 朝门 (0, -3)
ISO_CAMERA = {
    'eye': {'x': 1.87, 'y': 1.5, 'z': 1.5},
    'target': {'x': 0.0, 'y': 1.2, 'z': -3.0},
    'fov': 50.0,
}


def test_compute_isolation_entities_names_behind_and_near():
    named = compute_isolation_entities(ISO_WORLD, ISO_CAMERA)['prompt']
    # 真机分镜6 实锤特征：洗手台/方镜/挂衣钩不可见（身后或身旁），按距机位
    # 由近到远点名；前方视野内的更衣柜/长凳/门绝不点名
    assert named[0] == '洗手台'
    assert '方镜' in named
    assert '挂衣钩' in named
    assert '更衣柜' not in named
    assert '长凳' not in named
    assert '白色门' not in named
    assert '地面' not in named


def test_compute_isolation_entities_orders_by_distance():
    named = compute_isolation_entities(ISO_WORLD, ISO_CAMERA)['prompt']
    # 洗手台(约0.16m) < 方镜(约0.24m) < 挂衣钩(约0.31m)
    assert named.index('洗手台') < named.index('方镜') < named.index('挂衣钩')


def test_compute_isolation_entities_skips_large_near_wall():
    # 长墙近端贴机位但沿纵深延伸（透视边合法）：尺寸 > NEAR_ENTITY_MAX_SIZE
    # 不点名，避免"不得出现"误伤合法画面内容
    world = (
        "startScene();\n"
        "makeStage('地面', 8, 8, 0, 0, {h: 0.1});\n"
        "makeStage('隔墙', 4.2, 0.15, 0.5, 1.9, {h: 2.6});\n"
        "makeStage('洗手台', 0.5, 0.9, 1.75, 1.6, {h: 0.9});\n"
    )
    named = compute_isolation_entities(world, ISO_CAMERA)['prompt']
    assert '隔墙' not in named
    assert '洗手台' in named


def test_compute_isolation_entities_fail_open():
    assert compute_isolation_entities('', ISO_CAMERA)['prompt'] == []
    assert compute_isolation_entities(ISO_WORLD, None)['prompt'] == []
    assert compute_isolation_entities('makeStage(完全无名字)', {'eye': {'x': 0, 'y': 0, 'z': 0}, 'target': {'x': 0, 'y': 1, 'z': -3}})['prompt'] == []
    # 内部 ID 形态名与手持道具不点名
    world = (
        "startScene();\n"
        "makeStage('地面', 6, 6, 0, 0, {h: 0.1});\n"
        "makeProp('prop_003', -1, -1, {});\n"
        "makeProp('手电筒', 2.0, 1.6, {hold: '左手'});\n"
    )
    assert compute_isolation_entities(world, ISO_CAMERA)['prompt'] == []


def test_compute_isolation_entities_caps_list_length():
    stages = ["makeStage('地面', 20, 20, 0, 0, {h: 0.1});"]
    for index in range(10):
        stages.append(
            f"makeStage('杂物{index}', 0.4, 0.4, {2.0}, {1.0 + index * 0.1}, {{h: 0.5}});"
        )
    world = "startScene();\n" + "\n".join(stages)
    named = compute_isolation_entities(world, ISO_CAMERA)['prompt']
    assert len(named) <= 6


def test_compute_isolation_entities_real_world_calibration():
    """2026-11-22 真机校准回归：location10 实测布景（顶灯×2/更衣柜×6/尽头墙窗）。

    旧口径两类假 FAIL（VL 干跑实锤）：
    - 顶灯二在 1m 前方头顶（带俯仰的 3D 基把它算成 0.44m 身旁）→ 点名 → VL
      把成图天花板上的灯判为入画；
    - 更衣柜四五六在机位身后但更衣柜一二三在前方（柜子入画是文字自然构成，
      VL 无法区分孪生柜）→ 点名必然误判。
    新口径：xz 水平投影 + 身旁吊顶类豁免 + 同基名"明显前方可见"整基豁免。
    """
    world = (
        "startScene('保安更衣室');\n"
        "makeStage('地面', 4.2, 6.0, 0, 0, {h: 0.06});\n"
        "makeStage('左墙', 0.2, 6.2, -2.1, 0, {h: 2.9});\n"
        "makeStage('右墙', 0.2, 6.2, 2.1, 0, {h: 2.9});\n"
        "makeStage('尽头墙', 4.3, 0.2, 0, 3.0, {h: 2.9});\n"
        "makeStage('尽头小窗', 1.4, 0.12, 0, 2.9, {h: 0.9, y: 1.75});\n"
        "makeStage('近墙左段', 1.5, 0.2, -1.3, -3.0, {h: 2.9});\n"
        "makeStage('近墙右段', 1.5, 0.2, 1.3, -3.0, {h: 2.9});\n"
        "makeStage('门楣', 1.1, 0.2, 0, -3.0, {h: 0.8, y: 2.5});\n"
        "makeStage('更衣柜一', 0.7, 0.8, -1.75, -2.2, {h: 2.0});\n"
        "makeStage('更衣柜二', 0.7, 0.8, -1.75, -1.4, {h: 2.0});\n"
        "makeStage('更衣柜三', 0.7, 0.8, -1.75, -0.6, {h: 2.0});\n"
        "makeStage('更衣柜四', 0.7, 0.8, -1.75, 0.2, {h: 2.0});\n"
        "makeStage('更衣柜五', 0.7, 0.8, -1.75, 1.0, {h: 2.0});\n"
        "makeStage('更衣柜六', 0.7, 0.8, -1.75, 1.8, {h: 2.0});\n"
        "makeStage('长凳', 0.6, 2.6, 0.4, 0.4, {h: 0.45});\n"
        "makeStage('洗手台', 0.5, 0.9, 1.75, 1.6, {h: 0.85});\n"
        "makeStage('方镜', 0.1, 0.9, 1.98, 1.6, {h: 0.9, y: 1.6});\n"
        "makeStage('顶灯一', 0.4, 1.2, -0.3, -1.4, {h: 0.1, y: 2.78});\n"
        "makeStage('顶灯二', 0.4, 1.2, 0.1, 1.2, {h: 0.1, y: 2.78});\n"
    )
    # scene805 同构机位（eye(1.87,1.5) 朝门看）
    cam805 = {
        'eye': {'x': 1.87, 'y': 1.65, 'z': 1.5},
        'target': {'x': 0.1, 'y': 1.12, 'z': -2.5},
        'fov': 45.0,
    }
    named805 = compute_isolation_entities(world, cam805)['prompt']
    # 强特征全点名；顶灯二（身旁吊顶类）与尽头墙（长墙有前向采样+尺寸超限）豁免
    assert '洗手台' in named805 and '方镜' in named805 and '尽头小窗' in named805
    assert '顶灯二' not in named805
    assert '尽头墙' not in named805
    # scene803 同构机位（eye(0,-0.7) 朝门看）
    cam803 = {
        'eye': {'x': 0.0, 'y': 1.62, 'z': -0.7},
        'target': {'x': 0.0, 'y': 1.12, 'z': -2.6},
        'fov': 45.0,
    }
    named803 = compute_isolation_entities(world, cam803)['prompt']
    # 身后强特征点名（洗手台/方镜/尽头小窗）；顶灯（孪生+吊顶）与更衣柜
    # （孪生：一二三在前方）整基豁免；墙类结构面豁免（任何室内照片都有墙）
    assert '洗手台' in named803 and '方镜' in named803
    assert '尽头小窗' in named803
    assert '尽头墙' not in named803
    assert '顶灯一' not in named803 and '顶灯二' not in named803
    assert all(f'更衣柜{n}' not in named803 for n in '一二三四五六')
    # 墙类结构面两个机位下都不点名
    assert '左墙' not in named803 and '右墙' not in named803
    assert '尽头墙' not in named805


def test_build_isolation_geometry_line_with_and_without_bounds():
    line = build_isolation_geometry_line(ISO_WORLD, ISO_CAMERA)
    assert '距焦点约' in line
    assert '绿色标记' in line
    # bounds 缺失退化为只报距离（fail-open）
    bare = build_isolation_geometry_line('', ISO_CAMERA)
    assert '距焦点约' in bare
    assert '布局' not in bare


def test_build_plate_isolation_prompt_full_sequence():
    prompt = build_plate_isolation_prompt(
        entities=['洗手台', '方镜', '挂衣钩'],
        geometry_line='本镜机位站在布局东南角，距焦点约 4.4 米',
        scene_desc='更衣室内长凳、排开的更衣柜与洗手台依次退入景深，尽头小窗透进暮色。',
        has_three_shot=True,
        has_top_view=True,
    )
    # 图号联动：图1=3D构图截图 → 图2=鸟瞰 → 图3=写实图（G2' 实验验证序）
    assert '图1（3D构图截图）是本镜唯一构图真源' in prompt
    assert '图2（俯视鸟瞰示意图）' in prompt and '绿色标记是本镜机位' in prompt
    assert '图3（写实空场景参考图）' in prompt and '严禁照抄图3的视角与构图' in prompt
    # 点名不可见实体（必要项，G1 无指令无增量）
    assert '不得出现洗手台、方镜、挂衣钩' in prompt
    # 矛盾覆盖句：scene_desc 命中点名实体词时引用原句（逗号级完整子句）
    assert '上文「更衣室内长凳、排开的更衣柜与洗手台依次退入景深」' in prompt
    assert '忽略该句' in prompt
    assert '与上文任何描述冲突时以本段为准' in prompt


def test_build_plate_isolation_prompt_figure_numbers_shift():
    # 无 3D 构图截图（CLI 直调未截图）：鸟瞰升为图1、写实图图2，不残留图3
    prompt = build_plate_isolation_prompt(
        entities=['洗手台'],
        geometry_line='机位距焦点约 3.0 米',
        scene_desc='',
        has_three_shot=False,
        has_top_view=True,
    )
    assert '图1（俯视鸟瞰示意图）' in prompt
    assert '图2（写实空场景参考图）' in prompt
    assert '图3' not in prompt
    # 无鸟瞰（前端渲染失败 fail-open）：去掉鸟瞰图号引用，写实图顶上
    prompt2 = build_plate_isolation_prompt(
        entities=['洗手台'],
        geometry_line='机位距焦点约 3.0 米',
        scene_desc='',
        has_three_shot=False,
        has_top_view=False,
    )
    assert '俯视鸟瞰' not in prompt2
    assert '图1（写实空场景参考图）' in prompt2


def test_build_plate_isolation_prompt_fail_open_without_entities():
    # world 缺失/解析不出实体 → 只声明机位归属，不点名
    prompt = build_plate_isolation_prompt(
        entities=[],
        geometry_line='本镜机位距焦点约 3.0 米',
        scene_desc='洗手台依次退入景深。',
        has_three_shot=True,
        has_top_view=False,
    )
    assert '不得出现' not in prompt
    # 未点名就不引用原文做矛盾覆盖（长凳类弱特征不误伤）
    assert '忽略该句' not in prompt
    assert '不要参照写实参考图的取景范围' in prompt


def test_build_plate_isolation_prompt_no_contradiction_without_hit():
    # scene_desc 未命中点名实体词 → 不加覆盖句
    prompt = build_plate_isolation_prompt(
        entities=['方镜'],
        geometry_line='机位距焦点约 3.0 米',
        scene_desc='两人朝门口走去，尽头小窗透进暮色。',
        has_three_shot=True,
        has_top_view=True,
    )
    assert '忽略该句' not in prompt
    assert '不得出现方镜' in prompt


def _iso_location():
    return {
        'reference_yaw': 180,
        'reference_images': [BUCKET_ENTRY],
        'name': '保安更衣室',
        'three_scene_code': ISO_WORLD,
    }


# 与 ISO_WORLD 同世界的 scene805 同构机位代码（eye(1.87,1.5) 朝门，Δ≈157°）
ISO_CODE = ISO_WORLD + 'setCamera(1.87, 1.5, 1.5, 0, 1.2, -3, 50);'


def _iso_prompt_with_plate():
    prompt_json = _prompt_with_plate(code=ISO_CODE)
    prompt_json['scene_desc'] = '更衣室内长凳、排开的更衣柜与洗手台依次退入景深。'
    prompt_json['three_shot_ref_image'] = '/upload/storyboard/ref/shot805.png'
    return prompt_json


def test_resolve_scene_plate_override_builds_isolation_prompt():
    resolved = resolve_scene_plate_override(_iso_prompt_with_plate(), _iso_location())
    assert resolved is not None
    assert resolved['entities'] and resolved['entities'][0] == '洗手台'
    iso = resolved['isolation_prompt']
    # 图号按注入序联动：three_shot 在、无鸟瞰快照 → 图1构图/图2写实
    assert '图1（3D构图截图）' in iso and '图2（写实空场景参考图）' in iso
    assert '不得出现洗手台' in iso
    assert '忽略该句' in iso
    # 无鸟瞰快照 → 隔离指令去图号引用（fail-open 图号联动）
    assert '俯视鸟瞰示意图' not in iso


def test_resolve_scene_plate_override_skips_stale_shot_topview():
    # 鸟瞰快照机位与代码机位不一致（用户拖过机位未重渲）→ 视为不存在
    prompt_json = _iso_prompt_with_plate()
    prompt_json['shot_top_view_image'] = {
        'url': '/upload/storyboard/topview/stale.png',
        'camera': {
            'eye': {'x': 9.9, 'y': 1.5, 'z': 9.9},
            'target': {'x': 0.0, 'y': 1.2, 'z': -3.0},
            'fov': 50.0,
        },
        'generated_at': '2026-11-21T00:00:00Z',
    }
    resolved = resolve_scene_plate_override(prompt_json, _iso_location())
    assert resolved is not None
    assert '俯视鸟瞰示意图' not in resolved['isolation_prompt']


def test_resolve_scene_plate_override_uses_fresh_shot_topview():
    prompt_json = _iso_prompt_with_plate()
    prompt_json['shot_top_view_image'] = {
        'url': '/upload/storyboard/topview/shot805.png',
        'capture_ver': SpatialPromptConstants.TOPVIEW_VER,
        'camera': {
            'eye': {'x': 1.87, 'y': 1.5, 'z': 1.5},
            'target': {'x': 0.0, 'y': 1.2, 'z': -3.0},
            'fov': 50.0,
        },
        'generated_at': '2026-11-21T00:00:00Z',
    }
    resolved = resolve_scene_plate_override(prompt_json, _iso_location())
    iso = resolved['isolation_prompt']
    # three_shot 在场：绿标鸟瞰=图2，且绿标声明在指令里
    assert '图2（俯视鸟瞰示意图）' in iso
    assert '绿色标记是本镜机位' in iso
