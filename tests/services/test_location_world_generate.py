"""场景 3D 空间「根据默认图生成」单元测试（location_3d_space_design.md §4.6）。

守护点——生成逻辑与效果模式拆分共用解析与落库链，不另立契约：
- 回复提取 extract_three_scene_code_reply / strip_json_code_fence 与拆分解析共用
  （strip_json_code_fence 与 parse_script_to_shots 原内联逻辑逐分支等价）；
- 提示词自包含（2026-12-11 起四步工作法 + layout 输出，不再带入拆分首镜条款
  THREE_SCENE_CODE_REQUIREMENTS，也不带拆分附图说明），本模块只加薄包装；
- 世界切分走 split_world_and_camera，锚点走 solve_photo_camera → append_anchor_lines；
- 无效输出带原因重试、达上限才失败；各失败分支的错误码。
"""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import services.storyboard_spatial.location_world_generate as gen
from services.storyboard_spatial.scene_ref_images import (
    scene_ref_image_caption,
    scene_ref_message_content,
)
from services.storyboard_spatial.three_code import (
    extract_anchor_cameras,
    extract_three_scene_code_reply,
    strip_json_code_fence,
)

WORLD_CODE = """startScene('保安更衣室');
makeStage('地面', 4.2, 6, 0, 0, {h: 0.06});
makeStage('左墙', 0.2, 6.2, 2.1, 0, {h: 2.9});
makeStage('右墙', 0.2, 6.2, -2.1, 0, {h: 2.9});
makeStage('尽头墙', 4.3, 0.2, 0, 3, {h: 2.9});
setCamera(0, 1.6, -2.6, 0, 1.3, 2.5, 45);"""
GOOD_REPLY = json.dumps({"three_scene_code": WORLD_CODE}, ensure_ascii=False)
PICKED = {"name": "deepseek-v4-flash", "vendor_id": 7, "model_id": 11}
PHOTO_CAMERA = {"eye": {"x": 0.2, "y": 1.6, "z": -2.6}, "target": {"x": 0.6, "y": 1.3, "z": 2.5}, "fov": 45}


def _location(**overrides):
    base = dict(id=10, name="保安更衣室", description="凌云大厦的保安更衣室", user_id=1, world_id=3,
                reference_image="/upload/location/pic/995.png", reference_yaw=None, three_scene_code=None)
    base.update(overrides)
    return SimpleNamespace(**base)


def _fake_dependencies(monkeypatch, replies, *, photo_camera=PHOTO_CAMERA):
    """替换模型挑选 / 取图 / VL 调用 / 照片机位推导；记录每次 VL 调用的参数。"""
    calls = []

    async def fake_pick(pref_vendor, pref_model, model=None, vendor_id=None):
        return dict(PICKED)

    async def fake_image(url, **kwargs):
        return True, "data:image/png;base64,AAAA", None

    async def fake_call_vl(system_prompt, user_text, image_data_url, **kwargs):
        calls.append({"system": system_prompt, "user": user_text, "image": image_data_url, **kwargs})
        return True, replies[len(calls) - 1], None

    async def fake_solve(image_url, world_code, *, user_id=None, auth_token=None):
        return photo_camera

    monkeypatch.setattr(gen, "pick_vl_model", fake_pick)
    monkeypatch.setattr(gen, "image_url_to_base64", fake_image)
    monkeypatch.setattr(gen, "call_vl", fake_call_vl)
    monkeypatch.setattr(gen, "solve_photo_camera", fake_solve)
    return calls


# ==================== 回复提取：与拆分解析共用 ====================

@pytest.mark.parametrize("raw", [
    '{"three_scene_code": "startScene(\'a\');\\nmakeStage(\'x\', 1, 1, 0, 0);"}',
    '```json\n{"three_scene_code": "startScene(\'a\');"}\n```',
    '```\n{"three_scene_code": "startScene(\'a\');"}\n```',
    '```json{"three_scene_code": "startScene(\'a\');"}```',
])
def test_extract_reply_takes_json_field(raw):
    assert extract_three_scene_code_reply(raw).startswith("startScene('a');")


def test_extract_reply_accepts_split_shaped_json_and_bare_code():
    split_shaped = json.dumps({"shot_groups": [{"shots": [{"three_scene_code": WORLD_CODE}]}]}, ensure_ascii=False)
    assert extract_three_scene_code_reply(split_shaped) == WORLD_CODE
    assert extract_three_scene_code_reply("```js\n" + WORLD_CODE + "\n```") == WORLD_CODE
    assert extract_three_scene_code_reply(WORLD_CODE) == WORLD_CODE


def test_extract_reply_empty_when_json_has_no_code():
    assert extract_three_scene_code_reply('{"foo": 1}') == ""
    assert extract_three_scene_code_reply("") == ""
    assert extract_three_scene_code_reply(None) == ""


@pytest.mark.parametrize("raw,expected", [
    ('```json\n{"a": 1}\n```', '{"a": 1}'),
    ('```\n{"a": 1}\n```', '{"a": 1}'),
    ('{"a": 1}', '{"a": 1}'),
    ('  ```json{"a": 1}```  ', '{"a": 1}'),
    ('', ''),
    (None, ''),
    ('```js\nstartScene("x");\n```', 'js\nstartScene("x");'),   # 与原内联逻辑一致：只认整体 json/无语言围栏
])
def test_strip_json_code_fence_matches_parse_script_inline_logic(raw, expected):
    """parse_script_to_shots 原内联剥离逻辑的逐分支等价（重构为共用函数的回归锚）。"""

    def inline(response_content):
        cleaned_content = str(response_content or "").strip()
        if cleaned_content.startswith("```json"):
            cleaned_content = cleaned_content[7:]
        if cleaned_content.startswith("```"):
            cleaned_content = cleaned_content[3:]
        if cleaned_content.endswith("```"):
            cleaned_content = cleaned_content[:-3]
        return cleaned_content.strip()

    assert strip_json_code_fence(raw) == expected == inline(raw)


# ==================== 世界构建 / 提示词 ====================

def test_build_world_splits_stage_and_keeps_photo_camera():
    built = gen.build_world_from_generated_code(GOOD_REPLY)
    assert built["ok"] is True and built["errors"] == []
    assert built["world_code"].startswith("startScene('保安更衣室');")
    assert "makeStage('左墙'" in built["world_code"]
    assert "setCamera" not in built["world_code"]          # 机位不进世界
    assert built["stage_count"] == 4
    assert built["camera"]["eye"] == {"x": 0.0, "y": 1.6, "z": -2.6}


def test_build_world_strips_actors_and_hand_props():
    reply = WORLD_CODE + "\nmakeActor('李卫国', 0.3, 0.5, {facing: 0});"
    built = gen.build_world_from_generated_code(json.dumps({"three_scene_code": reply}, ensure_ascii=False))
    assert built["ok"] is True
    assert "makeActor" not in built["world_code"]


def test_build_world_strips_actors_from_single_line_reply():
    """模型把整段代码写成一行时，角色 / 手持道具 / 机位同样不能进世界。"""
    reply = WORLD_CODE.replace("\n", "") + (
        "makeActor('李卫国', 0.3, 0.5, {facing: 0});"
        "makeProp('折扇', 0.4, 0.6, {id: 'prop_001', hold: '李卫国', hand: 'right'});"
    )
    built = gen.build_world_from_generated_code(json.dumps({"three_scene_code": reply}, ensure_ascii=False))
    assert built["ok"] is True and built["errors"] == []
    assert "makeActor" not in built["world_code"] and "折扇" not in built["world_code"]
    assert built["stage_count"] == 4


def test_build_world_rejects_leaked_narrative_calls():
    """硬校验：切分没剥干净（角色写在 build 函数里）的世界视为无效输出，带原因重试。"""
    reply = WORLD_CODE + (
        "\nmakeProp('椅子', 1, 1, {id: 'fixture_001', build: function (g) {"
        " makeActor('李卫国', 0, 0); }});"
    )
    built = gen.build_world_from_generated_code(json.dumps({"three_scene_code": reply}, ensure_ascii=False))
    assert built["ok"] is False
    assert any("makeActor" in item for item in built["errors"])


def test_build_world_reports_why_output_is_invalid():
    only_floor = "startScene('x');\nmakeStage('地面', 4, 4, 0, 0, {h: 0.06});"
    built = gen.build_world_from_generated_code(only_floor)
    assert built["ok"] is False
    assert any("体块不足" in item for item in built["errors"])

    built = gen.build_world_from_generated_code("makeStage('地面', 4, 4, 0, 0);")
    assert built["ok"] is False
    assert any("startScene" in item for item in built["errors"])

    built = gen.build_world_from_generated_code("")
    assert built["ok"] is False and built["errors"]

    centimeters = WORLD_CODE.replace("makeStage('地面', 4.2, 6, 0, 0, {h: 0.06});",
                                     "makeStage('地面', 420, 600, 0, 0, {h: 6});")
    built = gen.build_world_from_generated_code(centimeters)
    assert built["ok"] is False
    assert any("尺寸" in item or "跨度" in item for item in built["errors"])


def test_prompts_use_four_step_method_with_layout():
    system_prompt, user_prompt = gen.build_generation_prompts("保安更衣室", "有长凳和储物柜")
    # 2026-12-11 起提示词自包含：四步工作法 + layout 先推理后作答，
    # 不再由 user 消息带入拆分首镜条款 THREE_SCENE_CODE_REQUIREMENTS
    assert "四步工作法" in system_prompt
    assert "layout" in system_prompt and "three_scene_code" in system_prompt
    # 贴墙判据（看不到地面 = 贴墙，间隙 0）与尺度标尺必须在
    # （真机 world320 楼梯离墙 0.6~1.0 米事故）
    assert "看不到地面" in system_prompt
    assert "间隙为 0" in system_prompt or "间隙 0" in system_prompt
    assert "踏步高约 0.17 米" in system_prompt
    # 封闭房间四面墙 / 踏步不出远墙 / 隔壁房间只建门洞
    assert "封闭房间要四面墙" in system_prompt
    assert "不要让踏步穿出远墙" in system_prompt
    assert "隔壁房间属于别的场景" in system_prompt
    # 旧的平面映射文案不得再出现（「照片左物体 x 为正」是事故根源）
    assert "照片左物体 x 为正" not in system_prompt
    assert "照片左物体 x 为正" not in user_prompt
    # user 只带场景名/描述/任务指令
    assert "场景名称：保安更衣室" in user_prompt
    assert "场景描述（只用于理解用途" in user_prompt
    assert "有长凳和储物柜" in user_prompt
    assert "上一次的输出不能用" not in user_prompt
    assert "以照片为准" in user_prompt
    # 附图说明不再带入
    assert gen.build_image_caption("保安更衣室") == ""

    _system, retry_prompt = gen.build_generation_prompts("保安更衣室", "", ["体块不足"])
    assert "体块不足" in retry_prompt
    assert "layout" in retry_prompt
    assert "删除" in retry_prompt and "多余的结构和物件" in retry_prompt


OLD_DOOR_WORLD = """startScene('305门前');
makeStage('地面', 3.2, 5.2, 0, 3.8, {h: 0.02});
makeStage('门墙左段', 1.65, 0.2, 0.775, 6.4, {h: 2.8});
makeStage('305防盗门', 1.0, 0.08, -0.55, 6.22, {h: 2.05});
makeStage('305门框左', 0.08, 0.12, -1.09, 6.26, {h: 2.15});
makeStage('配电箱箱体', 0.55, 0.18, 0.55, 6.2, {h: 0.7, y: 1.35});"""

NEW_DOOR_WORLD = """startScene('305门前');
makeStage('地面', 3.2, 3.2, 0, 0, {h: 0.02});
makeStage('305防盗门', 1.0, 0.08, -1.12, 1.5, {h: 2.1});
makeStage('305门框左', 0.12, 0.12, -1.62, 1.55, {h: 2.1});
makeProp('工具包', 0.3, 1.0, {id: 'prop_008', y: 0.9});"""


def test_main_door_center_ignores_frame_and_distribution_box():
    door = gen._main_door_center(OLD_DOOR_WORLD)
    assert door and door["name"] == "305防盗门"
    assert door["x"] == -0.55 and door["z"] == 6.22
    assert gen._main_door_center("startScene('空');\nmakeStage('地面', 3, 3, 0, 0);") is None


def test_align_world_to_previous_shifts_all_stage_and_prop_coordinates():
    """门墙 z=6.4→1.5 的坐标漂移：整体平移回旧门基准，分镜坐标不失效。"""
    aligned = gen.align_world_to_previous(NEW_DOOR_WORLD, OLD_DOOR_WORLD)
    assert aligned["applied"] is True
    assert abs(aligned["dx"] - 0.57) < 1e-6
    assert abs(aligned["dz"] - 4.72) < 1e-6
    door = gen._main_door_center(aligned["world_code"])
    assert abs(door["x"] + 0.55) < 0.01
    assert abs(door["z"] - 6.22) < 0.01
    # makeStage 与 makeProp 的参数位置不同，都要平移
    assert "makeStage('地面', 3.2, 3.2, 0.57, 4.72" in aligned["world_code"]
    assert "makeProp('工具包', 0.87, 5.72" in aligned["world_code"]
    assert aligned["warning"] == ""


def test_align_camera_and_no_door_fail_open():
    camera = {"eye": {"x": 0.1, "y": 1.6, "z": -1.1},
              "target": {"x": -1.0, "y": 1.4, "z": 1.1}, "fov": 45}
    shifted = gen._shift_camera_xz(camera, 0.57, 4.72)
    assert shifted["eye"]["x"] == 0.67 and shifted["eye"]["z"] == 3.62
    assert camera["eye"]["z"] == -1.1  # 入参不被修改
    no_door = "startScene('走廊');\nmakeStage('地面', 3, 3, 0, 0);"
    result = gen.align_world_to_previous(NEW_DOOR_WORLD, no_door)
    assert result["applied"] is False


def test_previous_world_section_locks_coordinates_in_prompt():
    _system, user = gen.build_generation_prompts(
        "305门前", "一小段走廊", previous_world_code=OLD_DOOR_WORLD)
    assert "上一版布局 · 坐标锁定" in user
    assert "严禁整体平移、旋转、镜像或重设比例" in user
    assert "305防盗门" in user
    _system2, user2 = gen.build_generation_prompts("新场景", "")
    assert "上一版布局" not in user2


def test_image_caption_is_empty_since_v5():
    """2026-12-11 起不带附图说明：那份文案里的「照片左物体 x 为正、照片右物体 x 为负」
    平面映射是 world320 楼梯离墙 0.6~1.0 米事故的根源之一，v5 四步工作法自带坐标约定。"""
    parts = scene_ref_message_content("提示词", [{"name": "保安更衣室", "data_url": "data:image/png;base64,A"}])
    assert "照片左物体 x 为正、照片右物体 x 为负" in parts[1]["text"]  # 拆分附图文案本身不变
    assert gen.build_image_caption("保安更衣室") == ""


def test_model_hint_prefers_request_then_world_default(monkeypatch):
    seen = []

    def fake_normalize(model_id, vendor_id):
        seen.append((model_id, vendor_id))
        return 11, 7

    monkeypatch.setattr(gen, "normalize_model_selection_refs", fake_normalize)
    assert gen.build_model_hint({"model": "deepseek-v4-flash", "model_id": 11}, {"model": "别的"}) == {
        "model": "deepseek-v4-flash", "vendor_id": 7}
    assert gen.build_model_hint({"overwrite": True}, {"model": "世界默认", "model_id": "7:deepseek-v4-flash"}) == {
        "model": "世界默认", "vendor_id": 7}
    assert gen.build_model_hint({"overwrite": True}, None) is None
    assert gen.build_model_hint(None, {"model": "   "}) is None
    assert seen == [(11, None), ("7:deepseek-v4-flash", None)]


def test_model_hint_drops_unspecified_vendor_sentinel(monkeypatch):
    """归一化解析不出归属时回退哨兵 vendor 1；不能把它当真实 vendor 去过滤。"""
    monkeypatch.setattr(gen, "normalize_model_selection_refs", lambda model_id, vendor_id: (None, 1))
    assert gen.build_model_hint({"model": "deepseek-v4-flash"}, None) == {"model": "deepseek-v4-flash", "vendor_id": None}
    monkeypatch.setattr(gen, "normalize_model_selection_refs", lambda model_id, vendor_id: (None, None))
    assert gen.build_model_hint({"model": "deepseek-v4-flash"}, None) == {"model": "deepseek-v4-flash", "vendor_id": None}
    monkeypatch.setattr(gen, "normalize_model_selection_refs", lambda model_id, vendor_id: (11, 7))
    assert gen.build_model_hint({"model": "deepseek-v4-flash"}, None) == {"model": "deepseek-v4-flash", "vendor_id": 7}


# ==================== 编排 ====================

def test_set_world_scene_label_uses_real_scene_name():
    world = "startScene('凌云大厦保安更衣室');\nmakeStage('地面', 4, 4, 0, 0);"
    assert gen.set_world_scene_label(world, "保安更衣室") == "startScene(\"保安更衣室\");\nmakeStage('地面', 4, 4, 0, 0);"
    # 只改首行的场景名，不动后面的名字；名字里的引号会被转义
    quoted = gen.set_world_scene_label("startScene('x');\nmakeStage('柜子', 1, 1, 0, 0);", '它叫"柜子"的房间')
    assert quoted == 'startScene("它叫\\"柜子\\"的房间");\nmakeStage(\'柜子\', 1, 1, 0, 0);'
    # 没有场景名 / 没有 startScene 时原样返回
    assert gen.set_world_scene_label(world, "") == world
    assert gen.set_world_scene_label("makeStage('地面', 4, 4, 0, 0);", "x") == "makeStage('地面', 4, 4, 0, 0);"


def test_generate_retries_once_then_builds_world_with_anchors(monkeypatch):
    calls = _fake_dependencies(monkeypatch, ["这不是代码，抱歉。", GOOD_REPLY])
    result = asyncio.run(gen.generate_location_world(_location(), auth_token="raw-token"))
    assert result["attempts"] == 2
    assert result["stage_count"] == 4
    assert result["camera_source"] == "photo_vl"
    assert result["model"] == PICKED
    # 世界 + 系统双锚点，与拆分上提同形态；首行场景名统一成本场景的名字
    world = result["world_code"]
    assert world.startswith('startScene("保安更衣室");')
    assert "setCamera" not in world
    anchors = extract_anchor_cameras(world)
    assert anchors["default"]["eye"] == PHOTO_CAMERA["eye"]      # VL 照片机位优先
    assert anchors["opposite"] is not None
    # 重试时带上上一次的问题
    assert "上一次的输出不能用" in calls[1]["user"]
    assert "上一次的输出不能用" not in calls[0]["user"]
    # 调用形态：附图说明（拆分同款）+ 用户令牌计费 + 生成参数
    for call in calls:
        assert not call["image_caption"]  # v5 不带附图说明
        assert call["auth_token"] == "raw-token"
        assert call["model"] == PICKED["name"] and call["model_id"] == 11
        assert call["max_tokens"] == gen._GEN.MAX_OUTPUT_TOKENS
    codes = [item["code"] for item in result["diagnostics"]]
    assert "location_world_generated" in codes and "location_anchor_from_photo" in codes


def test_generate_relocks_coordinates_on_regeneration(monkeypatch):
    """已有世界重新生成：prompt 锁坐标，落库前主门平移回旧基准。"""
    location = _location(three_scene_code=OLD_DOOR_WORLD)
    reply = json.dumps({"three_scene_code": NEW_DOOR_WORLD}, ensure_ascii=False)
    calls = _fake_dependencies(monkeypatch, [reply])
    result = asyncio.run(gen.generate_location_world(location))
    assert "上一版布局 · 坐标锁定" in calls[0]["user"]
    assert result["coordinate_alignment"]["applied"] is True
    door = gen._main_door_center(result["world_code"])
    assert abs(door["z"] - 6.22) < 0.01
    codes = [item["code"] for item in result["diagnostics"]]
    assert "location_world_coordinate_aligned" in codes


def test_generate_falls_back_to_generated_camera_when_photo_solve_unavailable(monkeypatch):
    _fake_dependencies(monkeypatch, [GOOD_REPLY], photo_camera=None)
    result = asyncio.run(gen.generate_location_world(_location()))
    assert result["camera_source"] == "generated_set_camera"
    assert extract_anchor_cameras(result["world_code"])["default"]["eye"] == {"x": 0.0, "y": 1.6, "z": -2.6}
    assert "location_anchor_fallback_generated_camera" in [item["code"] for item in result["diagnostics"]]


def test_generate_passes_model_hint_and_fails_without_vl_model(monkeypatch):
    picked = []

    async def fake_pick(pref_vendor, pref_model, model=None, vendor_id=None):
        picked.append((model, vendor_id))
        return None

    monkeypatch.setattr(gen, "pick_vl_model", fake_pick)
    with pytest.raises(gen.LocationWorldGenerateError) as exc_info:
        asyncio.run(gen.generate_location_world(_location(), model_hint={"model": "glm-5.3-flash", "vendor_id": 4}))
    assert picked == [("glm-5.3-flash", 4)]
    assert exc_info.value.code == "no_vl_model" and exc_info.value.status_code == 400


def test_generate_fails_fast_without_reference_image(monkeypatch):
    with pytest.raises(gen.LocationWorldGenerateError) as exc_info:
        asyncio.run(gen.generate_location_world(_location(reference_image="  ")))
    assert exc_info.value.code == "no_reference_image"
    assert "默认图" in str(exc_info.value)


def test_generate_gives_up_after_max_attempts(monkeypatch):
    _fake_dependencies(monkeypatch, ["makeStage('地面', 4, 4, 0, 0);", "随便写点"])
    with pytest.raises(gen.LocationWorldGenerateError) as exc_info:
        asyncio.run(gen.generate_location_world(_location()))
    assert exc_info.value.code == "invalid_output" and exc_info.value.status_code == 502
    assert "体块不足" in str(exc_info.value)


def test_generate_surfaces_image_failure(monkeypatch):
    async def fake_pick(*args, **kwargs):
        return dict(PICKED)

    async def fake_image(url, **kwargs):
        return False, None, "图片文件不存在"

    monkeypatch.setattr(gen, "pick_vl_model", fake_pick)
    monkeypatch.setattr(gen, "image_url_to_base64", fake_image)
    with pytest.raises(gen.LocationWorldGenerateError) as exc_info:
        asyncio.run(gen.generate_location_world(_location()))
    assert exc_info.value.code == "image_unavailable"
    assert exc_info.value.status_code == 400
    assert "图片文件不存在" in str(exc_info.value)


def test_generate_transport_failure_counts_as_attempt(monkeypatch):
    calls = []

    async def failing_call(*args, **kwargs):
        calls.append(kwargs)
        return False, "", "视觉模型调用超时"

    _fake_dependencies(monkeypatch, [])
    monkeypatch.setattr(gen, "call_vl", failing_call)
    with pytest.raises(gen.LocationWorldGenerateError) as exc_info:
        asyncio.run(gen.generate_location_world(_location()))
    assert exc_info.value.code == "invalid_output"
    assert "视觉模型调用超时" in str(exc_info.value)
    assert len(calls) == gen._GEN.MAX_ATTEMPTS


def test_persist_writes_world_trinity_and_reference_yaw_only_when_missing(monkeypatch):
    saved = {}

    class _Model:
        @staticmethod
        def update(record_id, **fields):
            saved["id"] = record_id
            saved["fields"] = fields

        @staticmethod
        def get_by_id(record_id):
            return SimpleNamespace(to_dict=lambda: {"id": record_id, **saved["fields"]})

    monkeypatch.setattr(gen, "LocationModel", _Model)
    # default 锚点 (0.2, -2.6) → (0.6, 2.5)：罗盘方位角 atan2(0.4, -5.1) ≈ 175.51°
    world = "startScene('x');\nmakeStage('地面', 4, 4, 0, 0);\nsetAnchor('default', 0.2, 1.6, -2.6, 0.6, 1.3, 2.5, 45);\nsetAnchor('opposite', 0, 1.6, 2.6, 0, 1.6, -2.6, 45);"
    row = gen.persist_generated_world(10, world, previous=_location(reference_yaw=None))
    assert saved["id"] == 10
    assert saved["fields"]["three_scene_code"] == world
    assert saved["fields"]["three_scene_code_initial"] == world
    assert json.loads(saved["fields"]["entrances"]) == []
    assert saved["fields"]["reference_yaw"] == pytest.approx(175.51, abs=0.01)   # default 锚点罗盘方位角
    assert row["id"] == 10

    saved.clear()
    gen.persist_generated_world(10, world, previous=_location(reference_yaw=176.9))
    assert "reference_yaw" not in saved["fields"]                            # 已有值不自动改
