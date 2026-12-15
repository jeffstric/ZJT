"""故事板 3D 预览「对话调整站位/机位」（storyboard_scene_adjust_chat）单测。

守护点：
- 消息组装（机行 + 对象清单含朝向/道具 y + 指令）；
- 补丁 JSON 解析：moves + camera 混合输出、只动站位、只动机位；
- 确定性校验：实体白名单（清单外实体被丢弃）、坐标 clamp、道具 y 区间、
  facing 归一化 0~360、moves 数量上限、空补丁 reason 兜底；
- 无法解析时返回 None（调用方降级）。
"""
import json

from services.storyboard_scene_adjust_chat import (
    SB_SCENE_ADJUST_MAX_MOVES,
    build_scene_adjust_messages,
    parse_scene_adjust_json,
    _parse_moves,
)

ENTITIES = [
    {"name": "张三", "kind": "actor", "x": 0.5, "z": 0.2, "facing": 90},
    {"name": "李四", "kind": "actor", "x": -0.5, "z": 0.2, "facing": -90},
    {"name": "黄铜猫眼 (prop_001)", "kind": "prop", "id": "prop_001",
     "x": 0.18, "z": 1.28, "y": 1.55},
]


# ----------------------------- 消息组装 -----------------------------

def test_build_messages_include_camera_entities_and_instruction():
    messages = build_scene_adjust_messages(
        "让张三站到李四左边",
        {"eye": {"x": 1, "y": 1.5, "z": 3}, "target": {"x": 0, "y": 1, "z": 0}, "fov": 45},
        ENTITIES,
    )
    assert len(messages) == 1
    content = messages[0]["content"]
    assert "当前机位" in content and "eye=[1.00, 1.50, 3.00]" in content
    assert "张三（actor）x=0.50, z=0.20 朝向90°" in content
    assert "黄铜猫眼 (prop_001)（prop）x=0.18, z=1.28 y=1.55" in content
    assert "让张三站到李四左边" in content


def test_build_messages_tolerate_missing_camera():
    messages = build_scene_adjust_messages("把张三往左挪一步", None, ENTITIES)
    content = messages[0]["content"]
    assert "当前机位" not in content
    assert "张三" in content


def test_build_messages_tolerate_malformed_coordinates():
    """x/z 为 null / 字符串时回退 0，不再 TypeError 打挂对话接口（2026-12-09 修复）。"""
    entities = [
        {"name": "张三", "kind": "actor", "x": None, "z": 1.5, "facing": 90},
        {"name": "李四", "kind": "actor", "x": "0.5", "z": "-2", "facing": 0},
        {"name": "王五", "kind": "actor"},  # 整个缺 x/z 键
    ]
    messages = build_scene_adjust_messages("都站好", None, entities)
    content = messages[0]["content"]
    assert "张三（actor）x=0.00, z=1.50" in content
    assert "王五（actor）x=0.00, z=0.00" in content


# ----------------------------- 解析与校验 -----------------------------

def test_parse_moves_and_camera_together():
    content = json.dumps({
        "moves": [
            {"name": "张三", "kind": "actor", "x": -1.2, "z": 0.2, "facing": 270},
            {"name": "黄铜猫眼 (prop_001)", "kind": "prop", "x": 0.3, "z": 1.1, "y": 0.9},
        ],
        "camera": {"eye": [1, 1.5, 3], "target": [0, 1, 0], "fov": 45},
        "reason": "张三移到李四左侧，机位保持",
    }, ensure_ascii=False)
    parsed = parse_scene_adjust_json(content, ENTITIES)
    assert parsed is not None
    assert len(parsed["moves"]) == 2
    move = parsed["moves"][0]
    assert move["name"] == "张三" and move["kind"] == "actor"
    assert move["x"] == -1.2 and move["facing"] == 270
    prop_move = parsed["moves"][1]
    assert prop_move["kind"] == "prop" and prop_move["y"] == 0.9
    assert parsed["camera"]["eye"] == {"x": 1, "y": 1.5, "z": 3}
    assert parsed["reason"]


def test_parse_moves_only_camera_null():
    content = json.dumps({
        "moves": [{"name": "张三", "kind": "actor", "x": 0, "z": 0}],
        "camera": None,
        "reason": "只挪人",
    }, ensure_ascii=False)
    parsed = parse_scene_adjust_json(content, ENTITIES)
    assert parsed is not None
    assert len(parsed["moves"]) == 1
    assert parsed["camera"] is None


def test_parse_camera_only_moves_empty():
    content = json.dumps({
        "moves": [],
        "camera": {"eye": [0, 2, 5], "target": [0, 1, 0], "fov": 40},
        "reason": "只改机位",
    }, ensure_ascii=False)
    parsed = parse_scene_adjust_json(content, ENTITIES)
    assert parsed is not None
    assert parsed["moves"] == []
    assert parsed["camera"]["fov"] == 40


def test_whitelist_drops_unknown_entities():
    moves = _parse_moves([
        {"name": "张三", "kind": "actor", "x": 1, "z": 1},
        {"name": "王五", "kind": "actor", "x": 2, "z": 2},   # 清单外，丢弃
        {"name": "", "kind": "actor", "x": 3, "z": 3},       # 无名，丢弃
        {"name": "李四", "kind": "actor"},                    # 缺坐标，丢弃
    ], ENTITIES)
    assert [m["name"] for m in moves] == ["张三"]


def test_kind_inferred_from_entity_list():
    moves = _parse_moves(
        [{"name": "黄铜猫眼 (prop_001)", "x": 0.2, "z": 1.0, "y": 1.2}],
        ENTITIES,
    )
    assert moves[0]["kind"] == "prop"
    assert moves[0]["y"] == 1.2


# -------------------- canonical id（2026-12-04 复合名修复） --------------------

def test_prop_move_carries_canonical_id_from_entity():
    """白名单按显示名通过后，服务端把清单实体的注册键写进 move['id']
    （前端按注册键匹配真实道具调用，不再把复合名当新道具）。"""
    moves = _parse_moves(
        [{"name": "黄铜猫眼 (prop_001)", "kind": "prop", "x": 0.3, "z": 1.1, "y": 0.9}],
        ENTITIES,
    )
    assert moves[0]["name"] == "黄铜猫眼 (prop_001)"
    assert moves[0]["id"] == "prop_001"


def test_llm_reported_id_is_not_trusted():
    """LLM 自报的 id 一律忽略：canonical id 只取服务端清单实体的注册键。"""
    moves = _parse_moves(
        [{"name": "黄铜猫眼 (prop_001)", "kind": "prop", "id": "prop_999",
          "x": 0.3, "z": 1.1}],
        ENTITIES,
    )
    assert moves[0]["id"] == "prop_001"
    # 清单外实体即使带 id 也仍被白名单丢弃
    moves2 = _parse_moves(
        [{"name": " invented (prop_777)", "kind": "prop", "id": "prop_777",
          "x": 0.3, "z": 1.1}],
        ENTITIES,
    )
    assert moves2 == []


def test_entity_without_id_produces_no_id_key():
    """无注册键的旧道具（显示名即键）：move 不写 id，前端按裸显示名匹配。"""
    entities = [{"name": "魔杖", "kind": "prop", "x": 0.5, "z": 0.6, "y": 0.55}]
    moves = _parse_moves(
        [{"name": "魔杖", "kind": "prop", "x": 1.2, "z": 0.4}], entities,
    )
    assert moves[0]["name"] == "魔杖"
    assert "id" not in moves[0]
    # actor 也不带 id
    actor_moves = _parse_moves(
        [{"name": "张三", "kind": "actor", "x": 1, "z": 1}], ENTITIES,
    )
    assert "id" not in actor_moves[0]


def test_coordinate_and_facing_and_prop_y_clamped():
    moves = _parse_moves([
        {"name": "张三", "kind": "actor", "x": 999, "z": -999, "facing": 725},
        {"name": "黄铜猫眼 (prop_001)", "kind": "prop", "x": 0.2, "z": 1.0, "y": 99},
    ], ENTITIES)
    actor_move, prop_move = moves
    assert actor_move["x"] == 30.0 and actor_move["z"] == -30.0
    assert actor_move["facing"] == 5.0          # 725 % 360
    assert prop_move["y"] == 3.0                # PROP_Y_MAX


def test_pose_three_levels_and_aliases():
    """pose 只保留站/蹲/坐三档；中文别名与近似数值都归一到标准值。"""
    moves = _parse_moves([
        {"name": "张三", "kind": "actor", "x": 1, "z": 1, "pose": "蹲"},
        {"name": "李四", "kind": "actor", "x": -1, "z": 0.2, "pose": "sit"},
        {"name": "王五", "kind": "actor", "x": 0, "z": 0, "pose": 1},
    ], ENTITIES + [{"name": "王五", "kind": "actor", "x": 0, "z": 0}])
    assert moves[0]["pose"] == 0.62
    assert moves[1]["pose"] == 0.55
    assert moves[2]["pose"] == 1.0
    # 无法识别的姿态被忽略，但不影响坐标移动
    bad = _parse_moves(
        [{"name": "张三", "kind": "actor", "x": 1, "z": 1, "pose": "跳舞"}], ENTITIES,
    )
    assert "pose" not in bad[0]


def test_pose_only_instruction_uses_current_xyz():
    """「张三坐下」省略 x/z 时用清单当前坐标兜底，move 不被丢弃。"""
    moves = _parse_moves(
        [{"name": "张三", "kind": "actor", "pose": 0.55}], ENTITIES,
    )
    assert len(moves) == 1
    assert moves[0]["x"] == ENTITIES[0]["x"]
    assert moves[0]["z"] == ENTITIES[0]["z"]
    assert moves[0]["pose"] == 0.55


def test_pose_inferred_from_instruction_when_llm_returns_enum_int():
    """真机：LLM 把 pose 当枚举返回 2 表示蹲下；按导演原话兜底为 0.62。"""
    moves = _parse_moves([
        {"name": "张三", "kind": "actor", "x": 0.5, "z": 0.2, "facing": 90, "pose": 2},
    ], ENTITIES, instruction="让张三蹲下")
    assert moves[0]["pose"] == 0.62
    # LLM 完全漏传 pose 也能兜底
    moves2 = _parse_moves(
        [{"name": "张三", "kind": "actor", "x": 0.5, "z": 0.2}],
        ENTITIES, instruction="张三坐下",
    )
    assert moves2[0]["pose"] == 0.55


def test_pose_inference_multi_actor_clauses():
    """「张三蹲下，李四坐下」按分句各取各的姿态；「站到左边」不误判站姿。"""
    raw = [
        {"name": "张三", "kind": "actor", "x": 0.5, "z": 0.2},
        {"name": "李四", "kind": "actor", "x": -0.5, "z": 0.2},
    ]
    moves = _parse_moves(raw, ENTITIES, instruction="张三蹲下，李四坐下")
    poses = {m["name"]: m["pose"] for m in moves}
    assert poses == {"张三": 0.62, "李四": 0.55}
    # 「站到李四左边」是位置移动，不产生 pose（避免把坐着的人强制站起来）
    moves2 = _parse_moves(
        [{"name": "张三", "kind": "actor", "x": -0.9, "z": 0.2}],
        ENTITIES, instruction="让张三站到李四左边",
    )
    assert "pose" not in moves2[0]


def test_pose_snapshot_in_prompt():
    """清单里的当前 pose 以中文姿态注入 prompt。"""
    messages = build_scene_adjust_messages(
        "让张三蹲下", None,
        [{"name": "张三", "kind": "actor", "x": 1, "z": 2, "facing": 90, "pose": 1}],
    )
    assert "姿态站立" in messages[0]["content"]


def test_moves_count_capped():
    raw = [{"name": "张三", "kind": "actor", "x": i, "z": 0} for i in range(20)]
    moves = _parse_moves(raw, None)
    assert len(moves) == SB_SCENE_ADJUST_MAX_MOVES


def test_empty_patch_returns_reason_fallback():
    content = json.dumps({"moves": [], "camera": None, "reason": "指令与空间无关"}, ensure_ascii=False)
    parsed = parse_scene_adjust_json(content, ENTITIES)
    assert parsed is not None
    assert parsed["moves"] == [] and parsed["camera"] is None
    assert "空间无关" in parsed["reason"]


def test_unparseable_content_returns_none():
    assert parse_scene_adjust_json("抱歉我无法理解", ENTITIES) is None
    assert parse_scene_adjust_json("", ENTITIES) is None
