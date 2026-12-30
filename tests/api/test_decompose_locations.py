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


import pytest


@pytest.fixture(autouse=True)
def _register_enterprise_spatial_provider(monkeypatch):
    """3D 商业实现已迁 enterprise 包：注册真实 Provider 并放行许可证 gate。"""
    import enterprise.services.license.runtime as license_runtime_module

    monkeypatch.setattr(license_runtime_module, "require_commercial_license", lambda: None)
    monkeypatch.setattr(license_runtime_module, "is_commercial_license_allowed", lambda: True)
    from services.storyboard_spatial.commercial_provider import (
        EnterpriseStoryboardSpatialProvider,
    )
    from services.storyboard_spatial import provider as spatial_provider_module

    monkeypatch.setattr(
        spatial_provider_module, "_provider", EnterpriseStoryboardSpatialProvider()
    )


class FakeLocationRow:
    def __init__(self, three_scene_code=None, reference_image=None, user_id=None,
                 glb_url=None):
        self.three_scene_code = three_scene_code
        self.reference_image = reference_image
        self.user_id = user_id
        self.glb_url = glb_url


@pytest.fixture()
def fake_locations(monkeypatch):
    """内存 location 存储：{'three_scene_code': str, 'reference_image': str, ...}"""
    store = {}

    def get_by_id(location_id):
        record = store.get(int(location_id))
        if record:
            return FakeLocationRow(
                record.get("three_scene_code"),
                reference_image=record.get("reference_image"),
                user_id=record.get("user_id"),
                glb_url=record.get("glb_url"),
            )
        return FakeLocationRow(None)

    def update(location_id, **kwargs):
        record = store.setdefault(int(location_id), {"three_scene_code": None})
        record.setdefault("updates", []).append(dict(kwargs))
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


def test_decompose_single_line_shot_uploads_clean_world(fake_locations):
    """模型把整段分镜代码写成一行时，上提的世界同样不能带角色 / 机位。

    2026-12-15 dev2 客厅真机：一行到底的代码被当成一条 startScene 语句，
    两个角色 + 手持折扇 + setCamera 全被抬进场景布景世界。
    """
    single_line = FIRST_SHOT.replace("\n", "")
    parsed = _parsed([
        {"shot_id": "s001", "db_location_id": 11, "three_scene_code": single_line},
    ])
    summary = decompose_parsed_three_codes(parsed)
    shots = parsed["shot_groups"][0]["shots"]
    world = fake_locations[11]["three_scene_code"]
    assert world and "startScene('更衣室');" in world
    assert "makeStage('地板'" in world and "makeProp('南瓜灯'" in world
    assert "makeActor" not in world and "setCamera(" not in world
    assert "setAnchor('default'" in world and "setAnchor('opposite'" in world
    # 分镜侧保留角色与机位
    assert "makeActor('李卫国'" in shots[0]["three_scene_code"]
    assert "setCamera(0, 1.6, 4, 0, 1, 0, 45);" in shots[0]["three_scene_code"]
    assert "makeStage" not in shots[0]["three_scene_code"]
    assert summary == [{"location_db_id": 11, "action": "created"}]


def test_decompose_refuses_world_with_leaked_narrative_calls(fake_locations):
    """硬校验：布景里混着角色调用（切分没剥干净）时拒绝上提，本镜保留完整链。"""
    leaky = (
        "startScene('客厅');\n"
        "makeStage('地板', 6, 4, 0, 0, {h: 0.1});\n"
        "makeProp('椅子', 1, 1, {id: 'fixture_001', build: function (g) {"
        " makeActor('李卫国', 0, 0); }});\n"
        "setCamera(0, 1.6, 4, 0, 1, 0, 45);"
    )
    parsed = _parsed([
        {"shot_id": "s001", "db_location_id": 11, "three_scene_code": leaky},
    ])
    summary = decompose_parsed_three_codes(parsed)
    shots = parsed["shot_groups"][0]["shots"]
    # 不写场景世界、不剥离分镜
    assert fake_locations == {}
    assert summary == []
    assert shots[0]["three_scene_code"] == leaky
    assert shots[0]["three_scene_code_initial"] == leaky
    diags = shots[0].get("location_diagnostics") or []
    leaked = [d for d in diags if d["code"] == "location_world_has_narrative_calls"]
    assert len(leaked) == 1 and leaked[0]["severity"] == "error"
    assert "makeActor" in leaked[0]["message"]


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


GLB_ASSET = "/assets/scenes/hall.glb"


def test_decompose_glb_bound_scene_never_lifts_or_strips(fake_locations):
    """GLB 唯一权威（§30）：绑定 GLB 环境的场景不上提、不剥离布景——
    房间由段首代码里的 loadEnv 承载，本段保持完整代码链（防第二权威写库）。"""
    fake_locations[11] = {"three_scene_code": None, "glb_url": GLB_ASSET}
    parsed = _parsed([
        {"shot_id": "s001", "db_location_id": 11, "three_scene_code": FIRST_SHOT},
        {"shot_id": "s002", "db_location_id": 11, "three_scene_code": SECOND_SHOT},
    ])
    summary = decompose_parsed_three_codes(parsed)
    shots = parsed["shot_groups"][0]["shots"]
    # 段首镜完整链保留：startScene / makeStage 都不被剥离
    assert "startScene('更衣室');" in shots[0]["three_scene_code"]
    assert "makeStage('地板'" in shots[0]["three_scene_code"]
    assert "makeStage('地板'" in shots[0]["three_scene_code_initial"]
    # 段内增量镜同样不动
    assert shots[1]["three_scene_code"] == SECOND_SHOT
    # location 零写入（无第二权威）；summary 无动作
    assert fake_locations[11].get("updates", []) == []
    assert summary == []


def test_decompose_glb_legacy_head_without_stage_keeps_chain(fake_locations):
    """GLB 存量形态（startScene+loadEnv 无 makeStage）：无布景可剥，
    完整链原样保留，同样不写 location。"""
    fake_locations[12] = {"three_scene_code": None, "glb_url": GLB_ASSET}
    glb_head = (
        "startScene('门厅');\n"
        f"loadEnv('{GLB_ASSET}');\n"
        "makeActor('李卫国', 0, 0);\n"
        "setCamera(0, 1.6, 3, 0, 1.4, 0, 50);"
    )
    parsed = _parsed([
        {"shot_id": "s001", "db_location_id": 12, "three_scene_code": glb_head},
    ])
    summary = decompose_parsed_three_codes(parsed)
    shots = parsed["shot_groups"][0]["shots"]
    assert shots[0]["three_scene_code"] == glb_head
    assert shots[0]["three_scene_code_initial"] == glb_head
    assert fake_locations[12].get("updates", []) == []
    assert summary == []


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


PHOTO_CAMERA = {
    "eye": {"x": 0.0, "y": 1.6, "z": -2.5},
    "target": {"x": 0.0, "y": 1.2, "z": 2.8},
}


def test_decompose_default_anchor_from_photo_camera(fake_locations, monkeypatch):
    # 2026-11-20 口径升级：VL 看照片推导 default（0°）锚点成功 → 世界用照片
    # 机位（不再用首镜叙事机位 eye=(0,1.6,4)），诊断报 location_anchor_from_photo
    import services.storyboard_spatial.photo_camera_solver as solver

    fake_locations[11] = {"reference_image": "/upload/location/pic/room.png", "user_id": 1}
    captured = {}

    def fake_solve(image_url, world_code, **kwargs):
        captured["image_url"] = image_url
        captured["world_head"] = str(world_code)[:60]
        captured["user_id"] = kwargs.get("user_id")
        return dict(PHOTO_CAMERA)

    monkeypatch.setattr(solver, "solve_photo_camera_sync", fake_solve)
    parsed = _parsed([
        {"shot_id": "s001", "db_location_id": 11, "three_scene_code": FIRST_SHOT},
    ])
    decompose_parsed_three_codes(parsed)
    world = fake_locations[11]["three_scene_code"]
    # 照片机位入 setAnchor（format_set_anchor_line 三位小数），opposite 仍自动推导
    assert "setAnchor('default', 0.000, 1.600, -2.500, 0.000, 1.200, 2.800" in world
    assert "setAnchor('opposite'" in world
    # VL 收到的是场景照片地址 + 剥离布景后的世界代码
    assert captured["image_url"] == "/upload/location/pic/room.png"
    assert "startScene" in captured["world_head"]
    # 取图不带场景归属用户的 user_id：场景照片在共享目录 /upload/location/pic，
    # 取图链带 user_id 只放行 upload/workflow/<uid>/，相对路径照片会被判
    # 「非法的图片路径」而静默回退首镜机位（2026-12-19 真机；GLB 锚点同款事故）
    assert captured["user_id"] is None
    diag_codes = [d["code"] for d in parsed["shot_groups"][0]["shots"][0]["location_diagnostics"]]
    assert "location_anchor_from_photo" in diag_codes


def test_decompose_photo_camera_failure_falls_back_to_first_shot(fake_locations, monkeypatch):
    # VL 失败（无照片/模型挂/返回非法）→ fail-open 回退段首镜 setCamera（旧口径）
    import services.storyboard_spatial.photo_camera_solver as solver

    fake_locations[11] = {"reference_image": "/upload/location/pic/room.png"}
    monkeypatch.setattr(solver, "solve_photo_camera_sync", lambda *a, **k: None)
    parsed = _parsed([
        {"shot_id": "s001", "db_location_id": 11, "three_scene_code": FIRST_SHOT},
    ])
    decompose_parsed_three_codes(parsed)
    world = fake_locations[11]["three_scene_code"]
    # default = 首镜 setCamera eye=(0,1.6,4) → target=(0,1,0)，fov 45
    assert "setAnchor('default', 0.000, 1.600, 4.000, 0.000, 1.000, 0.000, 45.0)" in world
    diag_codes = [d["code"] for d in parsed["shot_groups"][0]["shots"][0]["location_diagnostics"]]
    assert "location_anchor_fallback_first_shot" in diag_codes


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


# ---- P1-E 世界一致性校验 + P0-A 分解兼容 + P1-D 诊断落库
# （scene_3d_world_binding_design.md §2.4/§2.5）----

EXISTING_WORLD = (
    "startScene('更衣室');\n"
    "makeStage('地板', 6, 4, 0, 0, {h: 0.1});\n"
    "makeStage('后墙', 6, 0.2, 0, -2, {h: 2.8});"
)


def test_decompose_stage_conflict_when_world_exists(fake_locations):
    """world 已存在而段首镜仍写 makeStage（LLM 违约重摆布景）→ 剥离照旧 +
    error 诊断 location_stage_conflict；无 makeStage 的段首镜（P0-A 新契约
    「只有 startScene 行」）不触发（无布景可剥天然兼容）。"""
    fake_locations[11] = {"three_scene_code": EXISTING_WORLD}
    parsed = _parsed([
        # 违约：段首镜重摆布景
        {
            "shot_id": "s001", "db_location_id": 11,
            "three_scene_code": (
                "startScene('更衣室');\n"
                "makeStage('地板', 6, 4, 0, 0, {h: 0.1});\n"
                "makeActor('李卫国', -1, 1, {facing: 0});\n"
                "setCamera(0, 1.6, 4, 0, 1, 0, 45);"
            ),
        },
    ])
    decompose_parsed_three_codes(parsed)
    shots = parsed["shot_groups"][0]["shots"]
    # 剥离照旧（复用共享世界，不覆盖）
    assert "startScene" not in shots[0]["three_scene_code"]
    assert "makeStage" not in shots[0]["three_scene_code"]
    diag_codes = [d["code"] for d in shots[0].get("location_diagnostics") or []]
    assert "location_stage_conflict" in diag_codes
    conflict = next(d for d in shots[0]["location_diagnostics"]
                    if d["code"] == "location_stage_conflict")
    assert conflict["severity"] == "error"
    assert "location_world_reused" in diag_codes

    # P0-A 新契约：段首镜只有 startScene 行（无布景可剥）——不复用诊断里
    # 的违约 error，剥离后段内增量 + setCamera 照常
    parsed2 = _parsed([
        {
            "shot_id": "s001", "db_location_id": 11,
            "three_scene_code": (
                "startScene('更衣室');\n"
                "makeActor('李卫国', -1, 1, {facing: 0});\n"
                "setCamera(0, 1.6, 1.5, 0, 1, 0, 45);"
            ),
        },
    ])
    decompose_parsed_three_codes(parsed2)
    shots2 = parsed2["shot_groups"][0]["shots"]
    assert "startScene" not in shots2[0]["three_scene_code"]
    assert "makeActor" in shots2[0]["three_scene_code"]
    diag2 = [d["code"] for d in shots2[0].get("location_diagnostics") or []]
    assert "location_stage_conflict" not in diag2


def test_decompose_world_binding_geometry_diagnostics(fake_locations):
    """world 非空场景每镜追加一致性校验：站位越界（world_bounds 内缩 0.2m）
    warning、穿墙机位（地面 bounds 外扩 0.5m）warning——段内增量镜同样
    被校验（真机分镜5：eye z=3.76 在墙 z=3.0 外 0.76m）。"""
    fake_locations[11] = {"three_scene_code": EXISTING_WORLD}
    parsed = _parsed([
        {
            "shot_id": "s001", "db_location_id": 11,
            "three_scene_code": (
                "startScene('更衣室');\n"
                "makeActor('李卫国', -1, 1, {facing: 0});\n"
                "setCamera(0, 1.6, 1.5, 0, 1, 0, 45);"
            ),
        },
        # 段内增量镜：站位站到屋外 + 机位穿墙
        {
            "shot_id": "s002", "db_location_id": 11,
            "three_scene_code": (
                "moveActor('李卫国', 10, 5, {facing: 90});\n"
                "setCamera(0, 1.6, 3.76, 0, 1, 0, 45);"
            ),
        },
    ])
    decompose_parsed_three_codes(parsed)
    shots = parsed["shot_groups"][0]["shots"]
    diag1 = [d["code"] for d in shots[0].get("location_diagnostics") or []]
    assert "location_actor_out_of_bounds" not in diag1
    assert "location_camera_outside_world" not in diag1
    diag2 = [d["code"] for d in shots[1].get("location_diagnostics") or []]
    assert "location_actor_out_of_bounds" in diag2
    assert "location_camera_outside_world" in diag2
    oob = next(d for d in shots[1]["location_diagnostics"]
               if d["code"] == "location_actor_out_of_bounds")
    assert oob["severity"] == "warning"
    assert "李卫国" in oob["message"]
    cam_oob = next(d for d in shots[1]["location_diagnostics"]
                   if d["code"] == "location_camera_outside_world")
    assert "3.76" in cam_oob["message"]


def test_build_scenes_prompt_json_carries_location_diagnostics(fake_locations):
    """P1-D：分解诊断写入 prompt_json['location_diagnostics']——此前只挂
    内存 shot 字典，落库不含该字段、日志不打（scene 792 实测无此键）；
    预览诊断面板读侧既有，落库即自动可达。"""
    fake_locations[11] = {"three_scene_code": EXISTING_WORLD}
    parsed = {
        "shot_groups": [{
            "group_id": "grp_001",
            "group_name": "开场",
            "shots": [
                {
                    "shot_id": "s001", "shot_number": 1, "duration": 5.0,
                    "characters_present": [],
                    "db_location_id": 11,
                    "three_scene_code": (
                        "startScene('更衣室');\n"
                        "makeActor('李卫国', -1, 1, {facing: 0});\n"
                        "setCamera(0, 1.6, 1.5, 0, 1, 0, 45);"
                    ),
                },
            ],
        }],
    }
    scenes = build_storyboard_scenes_from_parsed_script(
        parsed, style="", decompose_locations=True)
    prompt0 = scenes[0]["prompt"]
    diag = prompt0.get("location_diagnostics")
    assert diag, "prompt_json 必须携带 location_diagnostics"
    codes = [d["code"] for d in diag]
    assert "location_world_reused" in codes


# ---- 布景件 id 命名空间（2026-12-08，location_3d_space_design.md §2.3）----
# 背景：布景世界 makeProp('水晶吊灯', …, {id: 'prop_001'}) 与第一镜剧本道具
# 扫帚 prop_001 在沙箱撞键。拆分上提时自动归一：非手持 makeProp 的 prop_数字
# id 且不属于本次剧本道具（显示名对不上）→ fixture_序号；同段后续镜引用
# 一并改写；复用世界检测冲突（永不自动改用户世界）。

FIXTURE_FIRST_SHOT = (
    "startScene('大厦大堂');\n"
    "makeStage('地板', 8, 6, 0, 0, {h: 0.1});\n"
    "makeProp('水晶吊灯', 0, 2, {id: 'prop_009', y: 4.6});\n"
    "makeProp('扫帚', 0.7, 2.6, {id: 'prop_002', y: 0.55});\n"
    "makeActor('李卫国', -1, 1, {facing: 0});\n"
    "setCamera(0, 1.6, 4, 0, 1, 0, 45);"
)
FIXTURE_SECOND_SHOT = (
    "moveActor('李卫国', 1.5, 1.5, {facing: 90});\n"
    "moveProp('prop_009', 0, 2.5, {y: 4.6});\n"
    "setCamera(1.2, 1.6, 4.2, 1.5, 1.5, 2, 45);"
)


def test_decompose_normalizes_fixture_ids_and_rewrites_references(fake_locations):
    """上提归一：布景件 prop_009（非剧本道具）→ fixture_001；世界用新 id，
    同段后续镜 moveProp('prop_009') 改写为 fixture_001；剧本道具 prop_002
    的非手持 makeProp（放在桌上）不动。"""
    parsed = {
        "props": [{"id": "prop_002", "name": "扫帚"}],
        "shot_groups": [{"group_id": "grp_001", "shots": [
            {"shot_id": "s001", "db_location_id": 11, "three_scene_code": FIXTURE_FIRST_SHOT},
            {"shot_id": "s002", "db_location_id": 11, "three_scene_code": FIXTURE_SECOND_SHOT},
        ]}],
    }
    decompose_parsed_three_codes(parsed)
    shots = parsed["shot_groups"][0]["shots"]
    world = fake_locations[11]["three_scene_code"]
    # 世界：吊灯改 fixture_001，剧本道具扫帚不动
    assert "makeProp('水晶吊灯', 0, 2, {id: 'fixture_001', y: 4.6});" in world
    assert "makeProp('扫帚', 0.7, 2.6, {id: 'prop_002', y: 0.55});" in world
    assert "prop_009" not in world
    # 同段后续镜：引用改写
    assert "moveProp('fixture_001', 0, 2.5, {y: 4.6});" in shots[1]["three_scene_code"]
    assert "prop_009" not in shots[1]["three_scene_code"]
    # 诊断：归一 info
    diag_codes = [d["code"] for d in shots[0].get("location_diagnostics") or []]
    assert "location_world_prop_id_normalized" in diag_codes


def test_decompose_ambiguous_fixture_reference_keeps_script_prop(fake_locations):
    """布景件撞用剧本道具 id（吊灯冒用 prop_002=扫帚）：世界归一为 fixture，
    同段后续 moveProp('prop_002') 保持指向剧本道具并出 ambiguous warning。"""
    first = FIXTURE_FIRST_SHOT.replace("id: 'prop_009'", "id: 'prop_002'")
    second = FIXTURE_SECOND_SHOT.replace("prop_009", "prop_002")
    parsed = {
        "props": [{"id": "prop_002", "name": "扫帚"}],
        "shot_groups": [{"group_id": "grp_001", "shots": [
            {"shot_id": "s001", "db_location_id": 11, "three_scene_code": first},
            {"shot_id": "s002", "db_location_id": 11, "three_scene_code": second},
        ]}],
    }
    decompose_parsed_three_codes(parsed)
    shots = parsed["shot_groups"][0]["shots"]
    # 世界里的吊灯归一为 fixture_001（扫帚的 prop_002 由手持/移动语义承载，
    # 世界里的非手持同名副本按布景件处理）
    world = fake_locations[11]["three_scene_code"]
    assert "id: 'fixture_001'" in world
    # 后续镜引用保持指向剧本道具（不改写）
    assert "moveProp('prop_002', 0, 2.5, {y: 4.6});" in shots[1]["three_scene_code"]
    diag_codes = [d["code"] for d in shots[0].get("location_diagnostics") or []]
    assert "fixture_prop_id_ambiguous_reference" in diag_codes


def test_decompose_flags_conflict_when_reusing_world_with_clashing_fixture(fake_locations):
    """复用既有世界：布景件 id 与本次剧本道具撞号 → error 诊断（提示重生成
    或手改）；既有世界原样保留（决策点 #5 永不自动改）。"""
    existing = (
        "startScene('大厦大堂');\n"
        "makeStage('地板', 8, 6, 0, 0, {h: 0.1});\n"
        "makeProp('水晶吊灯', 0, 2, {id: 'prop_002', y: 4.6});"
    )
    fake_locations[11] = {"three_scene_code": existing}
    parsed = {
        "props": [{"id": "prop_002", "name": "扫帚"}],
        "shot_groups": [{"group_id": "grp_001", "shots": [
            {"shot_id": "s001", "db_location_id": 11, "three_scene_code": FIXTURE_FIRST_SHOT},
        ]}],
    }
    decompose_parsed_three_codes(parsed)
    shots = parsed["shot_groups"][0]["shots"]
    assert fake_locations[11]["three_scene_code"] == existing  # 世界原样
    diag = [d for d in shots[0].get("location_diagnostics") or []
            if d["code"] == "location_world_prop_id_conflict"]
    assert diag and diag[0]["severity"] == "error"
    assert "prop_002" in diag[0]["message"]
