# -*- coding: utf-8 -*-
"""场景 3D 对话调整：对象清单、target 白名单、数值 clamp 与 JSON 提取测试。"""
import json
import math

import pytest

from services.storyboard_spatial.location_world_adjust_chat import (
    AWAY_FROM_CAMERA_WORDS,
    SYSTEM_PROMPT,
    TOWARD_CAMERA_WORDS,
    _reference_frame,
    build_adjust_user_content,
    build_messages,
    build_object_digest,
    normalize_history,
    normalize_operations,
    parse_adjust_json,
)

WORLD = """
startScene('咖啡店');
makeStage('地面', 8, 6, 0, 0, {h: 0.06, y: 0});
makeStage('左墙', 0.2, 6, -4, 0, {h: 3.2});
makeProp('咖啡桌', 1.2, 0.5, {id: 'fixture_table', y: 0.4, build: (holder) => {
  const mesh = new THREE.Mesh(new THREE.BoxGeometry(1, 0.08, 0.6));
  holder.add(mesh);
}});
makeProp('纸箱', -2, 1.5, {y: 0.2, shape: 'box'});
setAnchor('default', 0, 1.6, -4, 0, 1.2, 0, 45);
"""


def test_digest_lists_stages_and_props_with_canonical_targets():
    digest, objects = build_object_digest(WORLD)
    kinds = {(item['kind'], item['target']) for item in objects}
    assert ('stage', '地面') in kinds
    assert ('stage', '左墙') in kinds
    assert ('prop', 'fixture_table') in kinds
    # 无 options.id 的道具用首参作为注册键
    assert ('prop', '纸箱') in kinds
    assert 'fixture_table' in digest and '咖啡桌' in digest
    table = next(item for item in objects if item['target'] == 'fixture_table')
    assert table['x'] == 1.2 and table['z'] == 0.5 and table['y'] == 0.4
    floor = next(item for item in objects if item['target'] == '地面')
    assert floor['width'] == 8 and floor['depth'] == 6 and floor['h'] == 0.06


def test_reference_frame_default_anchor_right_is_minus_x():
    """默认照片机位（-Z 朝 +Z 看）画面右 = -X（world_chirality_convention.md §1）。

    旧实现用 up × forward（实际是画面左），「向右移 1 米」会被换算成 x+1。
    """
    content = build_adjust_user_content('把桌子向右移 1 米', WORLD)
    assert 'right=(x=-1.00, z=0.00)' in content
    assert 'forward=(x=0.00, z=1.00)' in content
    assert '把桌子向右移 1 米' in content


def _world_with_default_anchor(eye, target):
    return (
        f"setAnchor('default', {eye[0]}, {eye[1]}, {eye[2]}, "
        f"{target[0]}, {target[1]}, {target[2]}, 45);"
    )


@pytest.mark.parametrize(
    ("eye", "target", "expected_right", "expected_forward"),
    [
        # 默认照片机位：画面右 = -X
        ((0, 1.6, -4), (0, 1.2, 0), (-1.0, 0.0), (0.0, 1.0)),
        # 站在 +X 正对 -X 看：画面右 = -Z
        ((6, 1.5, 0), (0, 1.5, 0), (0.0, -1.0), (-1.0, 0.0)),
        # 右前方斜看：right = (-fz, fx)，forward = (-3, 5) / √34
        ((3, 2.2, -3), (0, 1.2, 2), (-0.8575, -0.5145), (-0.5145, 0.8575)),
    ],
)
def test_reference_frame_right_is_screen_right_for_any_anchor(
    eye, target, expected_right, expected_forward,
):
    right, forward = _reference_frame(_world_with_default_anchor(eye, target))
    assert right == pytest.approx(expected_right, abs=1e-4)
    assert forward == pytest.approx(expected_forward, abs=1e-4)


def test_reference_frame_agrees_with_camera_basis_truth_source():
    """画面左右与 lookAt 相机基真源同向，不另手推叉积。"""
    from services.storyboard_spatial.three_framing_repair import _camera_basis

    eye, target = (3, 2.2, -3), (0, 1.2, 2)
    right, forward = _reference_frame(_world_with_default_anchor(eye, target))
    x_axis, _y_axis, z_back = _camera_basis(eye, target)
    horizontal = math.hypot(z_back[0], z_back[2])
    assert right == pytest.approx((x_axis[0], x_axis[2]))
    assert forward == pytest.approx((-z_back[0] / horizontal, -z_back[2] / horizontal))


def test_reference_frame_without_anchor_falls_back_to_default_photo_camera():
    right, forward = _reference_frame("startScene('咖啡店');")
    assert right == (-1.0, 0.0)
    assert forward == (0.0, 1.0)
    # 正数零：提示词不出现「-0.00」
    assert 'right=(x=-1.00, z=0.00)' in build_adjust_user_content(
        '把桌子向右移 1 米', "startScene('咖啡店');",
    )


def test_system_prompt_defines_forward_backward_convention():
    """「前 / 后」的默认约定必须写进系统提示词，且随请求发给模型。

    2026-12-16 dev2 实测：提示词只给了 right/forward 向量、没定义「前/后」，
    模型把「楼梯向前移动两米」当成沿 forward（画面深处）执行，与「向后移动」
    同向；带「镜头」二字的指令才正确。
    """
    for word in TOWARD_CAMERA_WORDS:
        assert word in SYSTEM_PROMPT
    for word in AWAY_FROM_CAMERA_WORDS:
        assert word in SYSTEM_PROMPT
    # 靠前 = 靠近镜头 = 减 forward；靠后 = 远离镜头 = 加 forward
    assert '「向前 / 往前 / 前移 / 靠前」一律指靠近镜头（减去 forward 向量）' in SYSTEM_PROMPT
    assert '「向后 / 往后 / 后移 / 靠后」一律指远离镜头（加上 forward 向量）' in SYSTEM_PROMPT
    # 约定确实作为 system 消息进入请求，而不是只写在代码注释里
    messages = build_messages('楼梯向前移动两米', WORLD)
    assert messages[0] == {'role': 'system', 'content': SYSTEM_PROMPT}


def test_move_and_delete_require_existing_target_and_clamp_coordinates():
    ops, ignored = normalize_operations([
        {'action': 'move', 'kind': 'prop', 'target': 'fixture_table', 'x': 100, 'z': -100},
        {'action': 'delete', 'kind': 'stage', 'target': '左墙'},
        {'action': 'delete', 'kind': 'prop', 'target': '不存在的对象'},
        {'action': 'move', 'kind': 'prop', 'target': 'fixture_table'},
    ], WORLD)
    assert ignored == 2
    assert ops[0] == {
        'action': 'move', 'kind': 'prop', 'target': 'fixture_table', 'name': '咖啡桌',
        'x': 30.0, 'z': -30.0,
    }
    assert ops[1]['action'] == 'delete' and ops[1]['target'] == '左墙'
    # 没有任何坐标/高度的 move 被忽略


def test_move_by_display_name_is_allowed():
    ops, _ = normalize_operations([
        {'action': 'move', 'kind': 'prop', 'target': '纸箱', 'x': -1, 'z': 0},
    ], WORLD)
    assert len(ops) == 1 and ops[0]['target'] == '纸箱'


def test_add_stage_and_prop_are_normalized():
    ops, ignored = normalize_operations([
        {'action': 'add', 'kind': 'stage', 'name': '台阶', 'x': 0, 'z': 3,
         'width': 99, 'depth': 1.2, 'h': 0.01},
        {'action': 'add', 'kind': 'prop', 'name': '绿植', 'x': 2, 'z': 1,
         'shape': 'unknown'},
        {'action': 'add', 'kind': 'prop', 'name': '重复 id', 'x': 0, 'z': 0,
         'id': 'fixture_table'},
    ], WORLD)
    assert ignored == 0
    assert ops[0]['kind'] == 'stage'
    assert ops[0]['width'] == 30.0 and ops[0]['h'] == 0.05
    assert ops[0]['y'] == 0.0
    assert ops[1]['kind'] == 'prop'
    assert ops[1]['shape'] == 'box' and ops[1]['y'] == 0.3
    # 与现有注册键冲突的 id 不采纳（前端会自动分配唯一 id）
    assert 'id' not in ops[2]


def test_operation_count_is_capped():
    raw = [{'action': 'delete', 'kind': 'stage', 'target': '左墙'} for _ in range(20)]
    ops, ignored = normalize_operations(raw, WORLD)
    # 同名目标不做去重，但总数受上限保护
    from config.constant import LOCATION_WORLD_ADJUST_MAX_OPERATIONS
    assert len(ops) == LOCATION_WORLD_ADJUST_MAX_OPERATIONS
    assert ignored == 20 - LOCATION_WORLD_ADJUST_MAX_OPERATIONS


def test_parse_adjust_json_from_fenced_block():
    payload = {
        'operations': [
            {'action': 'move', 'kind': 'prop', 'target': 'fixture_table', 'x': 2, 'z': 1},
        ],
        'reason': '已移动咖啡桌',
    }
    content = f'```json\n{json.dumps(payload, ensure_ascii=False)}\n```'
    parsed = parse_adjust_json(content, WORLD)
    assert parsed is not None
    assert parsed['reason'] == '已移动咖啡桌'
    assert parsed['operations'][0]['x'] == 2


def test_parse_adjust_json_returns_none_on_garbage():
    assert parse_adjust_json('not json at all', WORLD) is None


def test_normalize_history_keeps_only_roles_and_recent_turns():
    history = [
        {'role': 'system', 'content': 'ignore me'},
        {'role': 'user', 'content': '第一轮'},
        {'role': 'assistant', 'content': '好的'},
    ]
    assert normalize_history(history) == [
        {'role': 'user', 'content': '第一轮'},
        {'role': 'assistant', 'content': '好的'},
    ]
    assert normalize_history('bad') == []
