"""spatial-previews 预览合成三态回退测试（location_3d_space_design.md §4.3）。

覆盖：新拆分产物（world_code + 段内增量 + is_segment_start + camera）、
存量完整序列（legacy 原样零回归）、无 location 行/无世界
（location_world_missing）、按段分组守卫（composed 段 seed world 不跨段
污染）、location_diagnostics 透传。
"""
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest

from api.storyboard import (
    _build_location_segment_map,
    _build_spatial_scene_preview,
    _repair_preview_framing_chain,
    _split_preview_segments,
)

WORLD_CODE = (
    "startScene('更衣室');\n"
    "makeStage('地板', 6, 4, 0, 0, {h: 0.1});\n"
    "makeStage('后墙', 6, 0.2, 0, -2, {h: 2.8});\n"
    "makeProp('南瓜灯', 2, -1.8, {id: 'prop_001', y: 0.6});"
)
SEG_SHOT_1 = (
    "makeActor('李卫国', -1, 1, {facing: 0});\n"
    "setCamera(0, 1.6, 4, 0, 1, 0, 45);"
)
SEG_SHOT_2 = (
    "moveActor('李卫国', 1.5, 1.5, {facing: 90});\n"
    "setCamera(1.2, 1.6, 4.2, 1.5, 1, 1.5, 45);"
)
# 存量完整序列（段首带 startScene）
LEGACY_SHOT_1 = WORLD_CODE + "\n" + SEG_SHOT_1


import pytest


@pytest.fixture(autouse=True)
def _register_enterprise_spatial_provider(monkeypatch):
    """3D 商业实现已迁 enterprise 包：本文件经主仓编排层触发商业链路，
    统一注册真实 Provider 并放行许可证 gate（本地无许可证）。"""
    import enterprise.services.license.runtime as license_runtime_module

    monkeypatch.setattr(license_runtime_module, "require_commercial_license", lambda: None)
    monkeypatch.setattr(license_runtime_module, "is_commercial_license_allowed", lambda: True)
    from enterprise.services.storyboard_spatial.provider import (
        EnterpriseStoryboardSpatialProvider,
    )
    from services.storyboard_spatial import provider as spatial_provider_module

    monkeypatch.setattr(
        spatial_provider_module, "_provider", EnterpriseStoryboardSpatialProvider()
    )


def _scene(scene_id, code, location_id=None, extra_prompt=None):
    prompt = {
        'perspective': '平视 / 中景',
        'character_desc': '李卫国',
        'scene_desc': '更衣室内',
        'three_scene_code': code,
    }
    if location_id is not None:
        prompt['location'] = {'id': location_id, 'name': '更衣室'}
    if extra_prompt:
        prompt.update(extra_prompt)
    return {'id': scene_id, 'title': f'分镜{scene_id}', 'sort_order': float(scene_id),
            'prompt_json': prompt}


def test_segment_map_composed_and_legacy(monkeypatch):
    monkeypatch.setattr(
        "api.storyboard.LocationModel.get_by_id",
        lambda loc_id: type('R', (), {'three_scene_code': WORLD_CODE})(),
    )
    scenes = [
        _scene(1, LEGACY_SHOT_1, location_id=11),          # 存量段首（带 startScene）
        _scene(2, SEG_SHOT_2, location_id=11),             # 存量段增量
        _scene(3, SEG_SHOT_1, location_id=12),             # 新拆分段首（无 startScene，location 变更）
        _scene(4, SEG_SHOT_2, location_id=12),             # 新拆分段增量
    ]
    seg_map = _build_location_segment_map(scenes)
    assert seg_map['1']['mode'] == 'legacy'
    assert seg_map['1']['is_segment_start'] is True
    assert seg_map['2']['mode'] == 'legacy' and seg_map['2']['is_segment_start'] is False
    assert seg_map['3']['mode'] == 'composed'
    assert seg_map['3']['world_code'] == WORLD_CODE
    assert seg_map['4']['world_code'] == WORLD_CODE
    assert seg_map['4']['is_segment_start'] is False


def test_segment_map_missing_world(monkeypatch):
    monkeypatch.setattr(
        "api.storyboard.LocationModel.get_by_id",
        lambda loc_id: type('R', (), {'three_scene_code': None})(),
    )
    scenes = [_scene(1, SEG_SHOT_1, location_id=21)]
    seg_map = _build_location_segment_map(scenes)
    assert seg_map['1']['mode'] == 'missing_world'
    assert seg_map['1']['world_code'] == ''


def test_preview_payload_three_modes(monkeypatch):
    def _get_location(loc_id):
        # 23 号场景未资产化世界（three_scene_code 为空）
        world = WORLD_CODE if int(loc_id) != 23 else None
        return type('R', (), {'three_scene_code': world})()

    monkeypatch.setattr("api.storyboard.LocationModel.get_by_id", _get_location)
    scenes = [
        _scene(1, LEGACY_SHOT_1, location_id=11),
        _scene(2, SEG_SHOT_1, location_id=12),
        _scene(3, SEG_SHOT_2, location_id=23),  # 无世界的 location
    ]
    seg_map = _build_location_segment_map(scenes)
    p1 = _build_spatial_scene_preview(scenes[0], seg_map['1'])
    p2 = _build_spatial_scene_preview(scenes[1], seg_map['2'])
    p3 = _build_spatial_scene_preview(scenes[2], seg_map['3'])
    # legacy：原样载荷（is_sequence_start 判段，无 world_code）
    ts1 = p1['three_scene']
    assert ts1['kind'] == 'three_code'
    assert ts1['code'] == LEGACY_SHOT_1
    assert ts1['is_sequence_start'] is True
    assert 'world_code' not in ts1
    # composed：world_code + 段内增量 + camera + is_segment_start
    ts2 = p2['three_scene']
    assert ts2['world_code'] == WORLD_CODE
    assert ts2['code'] == SEG_SHOT_1
    assert ts2['is_segment_start'] is True
    assert ts2['camera']['eye'] == {'x': 0.0, 'y': 1.6, 'z': 4.0}
    assert ts2['camera']['fov'] == 45.0
    assert ts2['location_id'] == 12
    # missing_world：location_world_missing 告警、空世界不阻断
    ts3 = p3['three_scene']
    assert ts3['world_code'] == ''
    codes = [d['code'] for d in ts3['diagnostics']]
    assert 'location_world_missing' in codes
    assert p3['diagnostic_summary']['errors'] == 0


def test_preview_payload_location_diagnostics_passthrough(monkeypatch):
    monkeypatch.setattr(
        "api.storyboard.LocationModel.get_by_id",
        lambda loc_id: type('R', (), {'three_scene_code': WORLD_CODE})(),
    )
    scenes = [
        _scene(1, SEG_SHOT_1, location_id=31, extra_prompt={
            'location_diagnostics': [{'code': 'location_world_reused', 'severity': 'info',
                                      'message': '复用共享世界'}],
        }),
    ]
    seg_map = _build_location_segment_map(scenes)
    preview = _build_spatial_scene_preview(scenes[0], seg_map['1'])
    codes = [d['code'] for d in preview['three_scene']['diagnostics']]
    assert 'location_world_reused' in codes


def test_repair_chain_segment_isolation(monkeypatch):
    """按段分组：新形态段之间链状态不互相污染（无 startScene 也不跨段继承）。"""
    monkeypatch.setattr(
        "api.storyboard.LocationModel.get_by_id",
        lambda loc_id: type('R', (), {'three_scene_code': WORLD_CODE})(),
    )
    # 段A 镜1 把李卫国推到 (1.5,1.5)；段B（另一 location）镜2 只 setCamera——
    # 若不分组，段B 会继承段A 的李卫国站位（碰撞修复跨段污染）
    seg_a = _scene(1, SEG_SHOT_1, location_id=41)
    seg_b = _scene(2, "setCamera(2, 1.5, 3, 0, 1, 0, 45);", location_id=42)
    scenes = [seg_a, seg_b]
    seg_map = _build_location_segment_map(scenes)
    previews = [_build_spatial_scene_preview(s, seg_map[str(s['id'])]) for s in scenes]
    _repair_preview_framing_chain(previews, '16:9')
    assert previews[0]['three_scene']['code'].startswith('makeActor')
    assert previews[1]['three_scene']['code'].startswith('setCamera')


def test_split_preview_segments_by_marker():
    previews = [
        {'three_scene': {'kind': 'three_code', 'code': 'a', 'is_sequence_start': True}},
        {'three_scene': {'kind': 'three_code', 'code': 'b', 'is_sequence_start': False}},
        {'three_scene': {'kind': 'three_code', 'code': 'c', 'is_segment_start': True}},
        {'three_scene': {'kind': 'three_code', 'code': 'd', 'is_segment_start': False}},
    ]
    segments = _split_preview_segments(previews)
    assert [len(s) for s in segments] == [2, 2]
