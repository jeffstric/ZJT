"""角色定向补写的提示词资产：摘要内容与系统提示词口径。

核心口径：**提到 ≠ 在场**——提示词点名只说明"可能在这个场景里"，是否补人偶
由模型逐角色判定；后端不替模型决定，也不沿用旧站位静默补位。
"""
from services.storyboard_spatial.three_actor_fill import (
    ACTOR_FILL_SYSTEM,
    build_actor_fill_digest,
)
from services.storyboard_spatial.three_actor_presence import detect_missing_actors

HALL_WORLD = (
    "startScene('门厅');\n"
    "makeStage('门厅地面', 4.2, 4.6, 0, 0.6, {h: 0.02});\n"
    "makeStage('楼梯基座', 1.6, 2.2, 0.2, 1.6, {h: 0.2});"
)
WORLDS = [{"name": "门厅", "world_code": HALL_WORLD}]
CAMERA = "setCamera(0.4, 1.5, -0.6, 0.2, 1.3, 0.6, 45);"


def _parsed():
    return {
        "characters": [
            {"id": "char_001", "name": "约瑟夫·斯坦杰逊"},
            {"id": "char_002", "name": "伊诺克·德雷伯"},
            {"id": "char_003", "name": "夏朋捷太太"},
        ],
        "shot_groups": [{
            "shots": [
                {
                    "shot_id": "s009",
                    "shot_type": "中景",
                    "location_id": "loc_hall",
                    "location_name": "门厅",
                    "opening_frame_description": "【【夏朋捷太太】】猛地抬头。",
                    "three_scene_code": (
                        f"makeActor('夏朋捷太太', 0.6, -0.6, {{facing: 180}});\n{CAMERA}"
                    ),
                },
                {
                    "shot_id": "s013",
                    "shot_type": "中景",
                    "location_id": "loc_hall",
                    "location_name": "门厅",
                    "opening_frame_description": "【【约瑟夫·斯坦杰逊】】站在楼梯中段。",
                    "description": "【【约瑟夫·斯坦杰逊】】回头；【【伊诺克·德雷伯】】在楼梯底部。",
                    "three_scene_code": CAMERA,
                },
                {
                    "shot_id": "s014",
                    "shot_type": "近景",
                    "location_id": "loc_hall",
                    "location_name": "门厅",
                    "opening_frame_description": "【【约瑟夫·斯坦杰逊】】脸微微下俯。",
                    "three_scene_code": CAMERA,
                },
            ],
        }],
    }


def test_digest_carries_candidates_prompts_chain_actors_and_world():
    parsed = _parsed()
    candidates = detect_missing_actors(parsed, None, WORLDS)

    digest = build_actor_fill_digest(parsed, candidates)

    assert "【候选 1】角色「约瑟夫·斯坦杰逊」" in digest
    # 锚点镜编号必须作为可回填字段给出（回复按 name + anchor_shot_ref 配对）
    assert "锚点镜（回复里原样回填为 anchor_shot_ref）：s013（景别：中景）" in digest
    # 画面提示词与视频提示词都要给（模型靠它们判断是否真的在场）
    assert "站在楼梯中段" in digest
    assert "在楼梯底部" in digest
    # 段内其它提到他的镜
    assert "s014" in digest
    # 锚点镜链上已有人偶（世界坐标）
    assert "夏朋捷太太 站位 (0.6, -0.6)" in digest
    # 场景布景世界代码（坐标唯一真源）
    assert "makeStage('楼梯基座'" in digest
    # 逐个候选都要表态
    assert digest.rstrip().endswith("不在场给理由。")


def test_digest_is_empty_without_candidates():
    assert build_actor_fill_digest(_parsed(), []) == ""
    assert build_actor_fill_digest(_parsed(), [{"name": "X"}]) == ""


def test_system_prompt_states_mention_is_not_presence_and_json_contract():
    assert "提到不等于在场" in ACTOR_FILL_SYSTEM
    assert "画外音" in ACTOR_FILL_SYSTEM
    assert "拿不准时按不在场处理" in ACTOR_FILL_SYSTEM
    assert '"present":true' in ACTOR_FILL_SYSTEM
    assert "不要 three.js 代码" in ACTOR_FILL_SYSTEM
    # 回复必须带锚点镜编号：同名候选（同一角色在多个场景段）只靠 name 无法区分
    assert '"anchor_shot_ref":"锚点镜编号"' in ACTOR_FILL_SYSTEM
    assert "anchor_shot_ref 必须与该候选的锚点镜编号逐字一致" in ACTOR_FILL_SYSTEM
    assert "不要合并成一条" in ACTOR_FILL_SYSTEM
