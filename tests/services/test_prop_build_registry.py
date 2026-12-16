"""道具外形按唯一 id 锁定。同名道具不会并成一件。"""

from services.storyboard_spatial.prop_build_registry import (
    PropBuildRegistry,
    format_locked_prop_prompt,
)


PUMPKIN = (
    "function (group) {\n"
    "  group.add(new THREE.Mesh(new THREE.SphereGeometry(0.12, 14, 10), "
    "new THREE.MeshLambertMaterial({ color: 0x3dba8b })));\n"
    "}"
)
CANDY = (
    "function (group) {\n"
    "  group.add(new THREE.Mesh(new THREE.SphereGeometry(0.025, 10, 8), "
    "new THREE.MeshLambertMaterial({ color: 0xe85d4c })));\n"
    "}"
)


def _first(build):
    return (
        "startScene('走廊');\n"
        f"makeProp('被踩瘪的南瓜灯', 1.05, 17.65, {{y: 0.45, build: {build}}});\n"
        f"makeProp('包糖纸的糖果', 1.0, 17.5, {{y: 0.5, build: {CANDY}}});\n"
        "setCamera(0.4, 1.2, 10, 0.8, 0.8, 18, 45);"
    )


def test_later_shot_moves_locked_prop_and_drops_new_build():
    registry = PropBuildRegistry()
    registry.remember_code(_first(PUMPKIN))
    later = (
        "makeProp('被踩瘪的南瓜灯', 0.9, 18.75, {y: 0.45, build: function (group) {\n"
        "  group.add(new THREE.Mesh(new THREE.SphereGeometry(0.4, 8, 6), "
        "new THREE.MeshLambertMaterial({ color: 0xff00ff })));\n"
        "}});\n"
        "setCamera(2.9, 1.45, 20.2, 1.0, 1.05, 18.8, 38);"
    )
    rewritten = registry.rewrite(later)
    assert "SphereGeometry(0.4" not in rewritten
    assert "moveProp('被踩瘪的南瓜灯', 0.9, 18.75, {y: 0.45})" in rewritten
    assert "build:" not in rewritten


def test_scene_change_reuses_original_build_by_exact_name():
    registry = PropBuildRegistry()
    registry.remember_code(_first(PUMPKIN))
    restarted = (
        "startScene('礼堂');\n"
        "makeProp('被踩瘪的南瓜灯', 0.2, 0.2, {y: 0.4, build: function (group) {\n"
        "  group.add(new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), "
        "new THREE.MeshLambertMaterial({ color: 0xffffff })));\n"
        "}});\n"
        "makeProp('南瓜灯', 0.5, 0.5, {y: 0.4, build: function (group) {\n"
        "  group.add(new THREE.Mesh(new THREE.SphereGeometry(0.2, 8, 6), "
        "new THREE.MeshLambertMaterial({ color: 0x00ff00 })));\n"
        "}});\n"
        "setCamera(0, 1.5, 4, 0.2, 0.8, 0.2, 40);"
    )
    rewritten = registry.rewrite(restarted)
    assert rewritten.count("SphereGeometry(0.12, 14, 10)") == 1
    assert "BoxGeometry(1, 1, 1)" not in rewritten
    assert "makeProp('南瓜灯'" in rewritten
    assert "id: 'p3d_1'" in rewritten
    assert "SphereGeometry(0.2, 8, 6)" in rewritten
    assert registry.names()[:2] == ["被踩瘪的南瓜灯", "包糖纸的糖果"]
    assert registry.entries()[-1] == ("p3d_1", "南瓜灯")


def test_prompt_lists_id_and_name_without_build_source():
    text = format_locked_prop_prompt([
        ("prop_001", "被踩瘪的南瓜灯"),
        ("prop_002", "包糖纸的糖果"),
    ])
    assert "- prop_001 被踩瘪的南瓜灯" in text
    assert "- prop_002 包糖纸的糖果" in text
    assert "唯一 id" in text
    assert "SphereGeometry" not in text
    assert "function" not in text


def test_new_prop_in_later_shot_keeps_its_own_build():
    registry = PropBuildRegistry()
    registry.remember_code(_first(PUMPKIN))
    later = (
        "makeProp('折皱纸条', 0.92, 17.5, {y: 0.5, build: function (group) {\n"
        "  group.add(new THREE.Mesh(new THREE.BoxGeometry(0.08, 0.01, 0.05), "
        "new THREE.MeshLambertMaterial({ color: 0xf5f0e6 })));\n"
        "}});\n"
        "setCamera(0, 1.2, 4, 0.9, 0.5, 17.5, 40);"
    )
    rewritten = registry.rewrite(later)
    assert "makeProp('折皱纸条'" in rewritten
    assert "id: 'p3d_1'" in rewritten
    assert "BoxGeometry(0.08, 0.01, 0.05)" in rewritten
    assert registry.entries()[-1] == ("p3d_1", "折皱纸条")


def test_same_name_props_get_distinct_ids():
    registry = PropBuildRegistry()
    code = (
        "startScene('走廊');\n"
        "makeProp('糖果', 1.0, 17.5, {y: 0.5, build: function (group) {\n"
        "  group.add(new THREE.Mesh(new THREE.SphereGeometry(0.025, 10, 8), "
        "new THREE.MeshLambertMaterial({ color: 0xe85d4c })));\n"
        "}});\n"
        "makeProp('糖果', 1.4, 17.5, {y: 0.5, build: function (group) {\n"
        "  group.add(new THREE.Mesh(new THREE.SphereGeometry(0.03, 10, 8), "
        "new THREE.MeshLambertMaterial({ color: 0x2244aa })));\n"
        "}});\n"
    )
    rewritten = registry.rewrite(code)
    assert "id: 'p3d_1'" in rewritten
    assert "id: 'p3d_2'" in rewritten
    assert "SphereGeometry(0.025" in rewritten
    assert "SphereGeometry(0.03" in rewritten
    assert registry.entries() == [("p3d_1", "糖果"), ("p3d_2", "糖果")]


def test_known_id_is_reused_and_new_build_is_dropped():
    registry = PropBuildRegistry()
    registry.remember_code(
        "startScene('走廊');\n"
        "makeProp('被踩瘪的南瓜灯', 1.05, 17.65, "
        "{id: 'prop_001', y: 0.45, build: " + PUMPKIN + "});\n"
    )
    later = (
        "makeProp('被踩瘪的南瓜灯', 0.9, 18.75, {y: 0.45, build: function (group) {\n"
        "  group.add(new THREE.Mesh(new THREE.SphereGeometry(0.4, 8, 6), "
        "new THREE.MeshLambertMaterial({ color: 0xff00ff })));\n"
        "}});\n"
    )
    rewritten = registry.rewrite(later)
    assert "moveProp('prop_001', 0.9, 18.75, {y: 0.45})" in rewritten
    assert "SphereGeometry(0.4" not in rewritten

    restarted = (
        "startScene('礼堂');\n"
        "makeProp('被踩瘪的南瓜灯', 0.2, 0.2, {id: 'prop_001', y: 0.4, build: function (group) {\n"
        "  group.add(new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), "
        "new THREE.MeshLambertMaterial({ color: 0xffffff })));\n"
        "}});\n"
    )
    restarted = registry.rewrite(restarted)
    assert "id: 'prop_001'" in restarted
    assert "SphereGeometry(0.12, 14, 10)" in restarted
    assert "BoxGeometry(1, 1, 1)" not in restarted


def test_third_same_name_without_id_does_not_guess():
    registry = PropBuildRegistry()
    registry.remember_code(
        "startScene('走廊');\n"
        "makeProp('糖果', 1.0, 17.5, {id: 'prop_002', y: 0.5, build: " + CANDY + "});\n"
        "makeProp('糖果', 1.4, 17.5, {id: 'prop_003', y: 0.5, build: " + CANDY + "});\n"
    )
    later = (
        "makeProp('糖果', 0.2, 0.2, {y: 0.4, build: function (group) {\n"
        "  group.add(new THREE.Mesh(new THREE.SphereGeometry(0.2, 8, 6), "
        "new THREE.MeshLambertMaterial({ color: 0x00ff00 })));\n"
        "}});\n"
        "moveProp('糖果', 0.3, 0.3);\n"
    )
    rewritten = registry.rewrite(later)
    assert "moveProp('prop_002'" not in rewritten
    assert "moveProp('prop_003'" not in rewritten
    assert "moveProp('糖果', 0.3, 0.3)" in rewritten
    assert "id: 'p3d_1'" in rewritten
    assert "SphereGeometry(0.2, 8, 6)" in rewritten


def test_same_shot_move_by_display_name_uses_the_new_id():
    registry = PropBuildRegistry()
    code = (
        "startScene('走廊');\n"
        "makeProp('糖果', 1, 2, {id: 'prop_002', y: 0.4, build: " + CANDY + "});\n"
        "moveProp('糖果', 1.2, 2.2, {y: 0.45});\n"
    )
    rewritten = registry.rewrite(code)
    assert "moveProp('prop_002', 1.2, 2.2, {y: 0.45})" in rewritten


def test_same_shot_move_follows_allocated_id():
    registry = PropBuildRegistry()
    code = (
        "startScene('走廊');\n"
        "makeProp('糖果', 1, 2, {y: 0.4, build: " + CANDY + "});\n"
        "moveProp('糖果', 1.2, 2.2);\n"
    )
    rewritten = registry.rewrite(code)
    assert "id: 'p3d_1'" in rewritten
    assert "moveProp('p3d_1', 1.2, 2.2)" in rewritten


def test_scene_change_second_same_name_does_not_reuse_the_first_id():
    registry = PropBuildRegistry()
    registry.remember_code(
        "startScene('走廊');\n"
        "makeProp('被踩瘪的南瓜灯', 1.05, 17.65, "
        "{id: 'prop_001', y: 0.45, build: " + PUMPKIN + "});\n"
    )
    restarted = (
        "startScene('礼堂');\n"
        "makeProp('被踩瘪的南瓜灯', 0.2, 0.2, {y: 0.4, build: function (group) {\n"
        "  group.add(new THREE.Mesh(new THREE.SphereGeometry(0.4, 8, 6), "
        "new THREE.MeshLambertMaterial({ color: 0xff00ff })));\n"
        "}});\n"
        "makeProp('被踩瘪的南瓜灯', 1.2, 0.2, {y: 0.4, build: function (group) {\n"
        "  group.add(new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.2, 0.2), "
        "new THREE.MeshLambertMaterial({ color: 0x111111 })));\n"
        "}});\n"
    )
    rewritten = registry.rewrite(restarted)
    assert rewritten.count("id: 'prop_001'") == 1
    assert "SphereGeometry(0.12, 14, 10)" in rewritten
    assert "SphereGeometry(0.4" not in rewritten
    assert "id: 'p3d_1'" in rewritten
    assert "BoxGeometry(0.2, 0.2, 0.2)" in rewritten


def test_allocated_id_does_not_steal_a_later_explicit_id():
    registry = PropBuildRegistry()
    code = (
        "startScene('走廊');\n"
        "makeProp('南瓜', 1, 1, {y: 0.4, build: " + PUMPKIN + "});\n"
        "makeProp('糖果', 2, 2, {id: 'p3d_1', y: 0.4, build: " + CANDY + "});\n"
    )
    rewritten = registry.rewrite(code)
    assert "id: 'p3d_2'" in rewritten
    assert rewritten.count("id: 'p3d_1'") == 1
    assert registry.entries() == [("p3d_2", "南瓜"), ("p3d_1", "糖果")]


def test_hold_is_kept_when_a_later_shot_is_rewritten_to_move():
    registry = PropBuildRegistry()
    registry.remember_code(
        "startScene('走廊');\n"
        "makeProp('哈利的魔杖', -1.0, 0.18, {id: 'prop_004', y: 0.5, "
        "hold: '哈利·波特', hand: 'right', build: " + CANDY + "});\n"
    )
    rewritten = registry.rewrite(
        "makeProp('哈利的魔杖', 0.2, 0.3, {id: 'prop_004', y: 0.5, "
        "hold: '哈利·波特', hand: 'right', build: function (group) {\n"
        "  group.add(new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), "
        "new THREE.MeshLambertMaterial({ color: 1 })));\n"
        "}});\n"
    )
    assert "moveProp('prop_004', 0.2, 0.3, {y: 0.5, hold: '哈利·波特', hand: 'right'})" in rewritten


def test_aim_id_is_kept_when_a_later_shot_is_rewritten_to_move():
    registry = PropBuildRegistry()
    registry.remember_code(
        "startScene('走廊');\n"
        "makeProp('魔杖', -1.0, 0.18, {id: 'prop_004', y: 0.5, "
        "hold: '哈利', hand: 'right', aim: 'prop_001', build: " + CANDY + "});\n"
    )
    rewritten = registry.rewrite(
        "makeProp('魔杖', 0.2, 0.3, {id: 'prop_004', y: 0.5, "
        "hold: '哈利', hand: 'right', aim: 'prop_001', build: function (group) {\n"
        "  group.add(new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), "
        "new THREE.MeshLambertMaterial({ color: 1 })));\n"
        "}});\n"
    )
    assert "moveProp('prop_004', 0.2, 0.3, {y: 0.5, hold: '哈利', hand: 'right', aim: 'prop_001'})" in rewritten
    assert "BoxGeometry" not in rewritten
