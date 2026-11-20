"""拆分落库分解测试（location_3d_space_design.md §8.1 / §10）。

覆盖：段首镜布景上提 location（空则上提含双锚点/初始副本）、非空复用
绝不覆盖（location_world_reused 诊断）、无 db_location_id 保留完整链、
build_storyboard_scenes_from_parsed_script(decompose_locations=True) 透传
分解后的 prompt_json（three_scene_code 瘦身 + three_scene_code_initial 同步
+ location_diagnostics 附加）。
"""
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest

from api.storyboard import build_storyboard_scenes_from_parsed_script, decompose_parsed_three_codes

FIRST_SHOT = (
    "startScene('更衣室');\n"
    "makeStage('地板', 6, 4, 0, 0, {h: 0.1});\n"
    "makeStage('后墙', 6, 0.2, 0, -2, {h: 2.8});\n"
    "makeProp('南瓜灯', 2, -1.8, {id: 'prop_001', y: 0.6});\n"
    "makeActor('李卫国', -1, 1, {facing: 0});\n"
    "setCamera(0, 1.6, 4, 0, 1, 0, 45);"
)
SECOND_SHOT = (
    "moveActor('李卫国', 1.5, 1.5, {facing: 90});\n"
    "setCamera(1.2, 1.6, 4.2, 1.5, 1, 1.5, 45);"
)
# 第二个 location 的段首（location 变化，LLM 输出 startScene）
THIRD_SHOT = (
    "startScene('客厅');\n"
    "makeStage('地毯', 3, 2, 0, 0, {h: 0.05});\n"
    "makeActor('李卫国', 0, 0);\n"
    "setCamera(0, 1.5, 3, 0, 1, 0, 45);"
)


class FakeLocationRow:
    def __init__(self, three_scene_code=None):
        self.three_scene_code = three_scene_code


@pytest.fixture()
def fake_locations(monkeypatch):
    """内存 location 存储：{'three_scene_code': str, 'updates': [...]}"""
    store = {}

    def get_by_id(location_id):
        record = store.get(int(location_id))
        return FakeLocationRow(record["three_scene_code"]) if record else FakeLocationRow(None)

    def update(location_id, **kwargs):
        record = store.setdefault(int(location_id), {"three_scene_code": None, "updates": []})
        record["updates"].append(dict(kwargs))
        for key, value in kwargs.items():
            record[key] = value
        return 1

    monkeypatch.setattr("api.storyboard.LocationModel.get_by_id", get_by_id)
    monkeypatch.setattr("api.storyboard.LocationModel.update", update)
    return store


def _parsed(shots):
    return {"shot_groups": [{"group_id": "grp_001", "shots": shots}]}


def test_decompose_uploads_world_from_segment_start(fake_locations):
    parsed = _parsed([
        {"shot_id": "s001", "db_location_id": 11, "three_scene_code": FIRST_SHOT},
        {"shot_id": "s002", "db_location_id": 11, "three_scene_code": SECOND_SHOT},
    ])
    summary = decompose_parsed_three_codes(parsed)
    shots = parsed["shot_groups"][0]["shots"]
    # 段首镜：布景上提（含系统双锚点），分镜只留段内增量 + setCamera
    world = fake_locations[11]["three_scene_code"]
    assert world and "startScene('更衣室');" in world
    assert "makeStage('地板'" in world and "makeProp('南瓜灯'" in world
    assert "makeActor" not in world and "setCamera(" not in world
    # 双锚点：default=段首镜机位，opposite 自动推导
    assert "setAnchor('default'" in world and "setAnchor('opposite'" in world
    # 初始副本 = 世界本体
    assert fake_locations[11]["three_scene_code_initial"] == world
    # 分镜瘦身
    assert "startScene" not in shots[0]["three_scene_code"]
    assert "makeStage" not in shots[0]["three_scene_code"]
    assert "makeActor('李卫国'" in shots[0]["three_scene_code"]
    assert "setCamera(0, 1.6, 4, 0, 1, 0, 45);" in shots[0]["three_scene_code"]
    # 段内增量镜不动
    assert shots[1]["three_scene_code"] == SECOND_SHOT
    assert shots[1]["three_scene_code_initial"] == SECOND_SHOT
    # summary：created 一条
    assert summary == [{"location_db_id": 11, "action": "created"}]
    # 分镜诊断：world_created（入口审计对封闭房间报 missing 也在诊断里——
    # 该素材只有一面墙，非房间类，跳过）
    diag_codes = [d["code"] for d in shots[0].get("location_diagnostics") or []]
    assert "location_world_created" in diag_codes


def test_decompose_reuses_existing_world_never_overwrites(fake_locations):
    existing = (
        "startScene('更衣室（手编）');\nmakeStage('手编地板', 5, 5, 0, 0, {h: 0.1});"
        "\nsetAnchor('default', 0, 1.55, 3, 0, 1, 0, 45);"
        "\nsetAnchor('opposite', 0, 1.55, -3, 0, 1.55, 0, 45);"
    )
    fake_locations[11] = {"three_scene_code": existing}
    parsed = _parsed([
        {"shot_id": "s001", "db_location_id": 11, "three_scene_code": FIRST_SHOT},
    ])
    decompose_parsed_three_codes(parsed)
    shots = parsed["shot_groups"][0]["shots"]
    # 世界原样（用户手编过的世界永不自动改）
    assert fake_locations[11]["three_scene_code"] == existing
    assert [u for u in fake_locations[11].get("updates", []) if "three_scene_code" in u] == []
    # 本镜布景剥离、复用共享世界 + 诊断
    assert "startScene" not in shots[0]["three_scene_code"]
    assert "makeActor('李卫国'" in shots[0]["three_scene_code"]
    diag_codes = [d["code"] for d in shots[0].get("location_diagnostics") or []]
    assert "location_world_reused" in diag_codes


def test_decompose_keeps_full_chain_without_db_location(fake_locations):
    parsed = _parsed([
        {"shot_id": "s001", "three_scene_code": FIRST_SHOT},
    ])
    summary = decompose_parsed_three_codes(parsed)
    shots = parsed["shot_groups"][0]["shots"]
    assert shots[0]["three_scene_code"] == FIRST_SHOT  # 原样
    assert summary == []
    assert fake_locations == {}


def test_decompose_location_change_starts_new_segment(fake_locations):
    parsed = _parsed([
        {"shot_id": "s001", "db_location_id": 11, "three_scene_code": FIRST_SHOT},
        {"shot_id": "s002", "db_location_id": 11, "three_scene_code": SECOND_SHOT},
        {"shot_id": "s003", "db_location_id": 12, "three_scene_code": THIRD_SHOT},
    ])
    decompose_parsed_three_codes(parsed)
    # 两个 location 各自上提
    assert "startScene('更衣室');" in fake_locations[11]["three_scene_code"]
    assert "startScene('客厅');" in fake_locations[12]["three_scene_code"]
    shots = parsed["shot_groups"][0]["shots"]
    assert "makeStage('地毯'" not in shots[2]["three_scene_code"]
    assert "makeActor('李卫国'" in shots[2]["three_scene_code"]


def test_build_scenes_with_decompose_writes_prompt_payload(fake_locations):
    parsed = {
        "shot_groups": [{
            "group_id": "grp_001",
            "group_name": "开场",
            "shots": [
                {
                    "shot_id": "s001", "shot_number": 1, "duration": 5.0,
                    "characters_present": [],
                    "db_location_id": 11,
                    "three_scene_code": FIRST_SHOT,
                },
                {
                    "shot_id": "s002", "shot_number": 2, "duration": 5.0,
                    "characters_present": [],
                    "db_location_id": 11,
                    "three_scene_code": SECOND_SHOT,
                },
            ],
        }],
    }
    scenes = build_storyboard_scenes_from_parsed_script(
        parsed, style="", decompose_locations=True)
    prompt0 = scenes[0]["prompt"]
    prompt1 = scenes[1]["prompt"]
    # 分镜侧：段内增量 + setCamera；世界在 location（fake store 里）
    assert "startScene" not in prompt0["three_scene_code"]
    assert prompt0["three_scene_code_initial"] == prompt0["three_scene_code"]
    assert prompt1["three_scene_code"] == SECOND_SHOT
    assert fake_locations[11]["three_scene_code"]
    # 默认关：不分解、透传原样（第二次调用不再改写 location 世界）
    updates_before = len(fake_locations[11].get("updates", []))
    parsed2 = _parsed([
        {"shot_id": "s001", "db_location_id": 11, "three_scene_code": FIRST_SHOT},
    ])
    scenes2 = build_storyboard_scenes_from_parsed_script(parsed2, style="")
    assert scenes2[0]["prompt"]["three_scene_code"] == FIRST_SHOT
    assert len(fake_locations[11].get("updates", [])) == updates_before
