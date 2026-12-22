"""效果模式拆分提示词：three_scene_code 相关内容的注入次数、JSON 示例字段与 startScene 口径。

背景（2026-11-24 故事板 18 分镜 6/7/8）：同一条提示词里权威世界小节被注入两遍、
继承段的上一镜代码被注入两遍；「必须严格按照」的 JSON 输出示例不含
three_scene_code；世界小节「段首镜仍以 startScene 开头」与代码条款、校验的
「空间序列首镜才 startScene」互相矛盾。
"""
import asyncio
import importlib.util
import json
import logging
import re
from types import SimpleNamespace

import pytest

from llm import script_parser
from llm.script_parser import JSON_FORMAT_EXAMPLE


# 3D 提示词资产（条款全文/世界小节/增量契约构建器/JSON 示例注入）已随
# 2026-12-05 迁移进 enterprise 包：CI/社区检出没有商业包时整文件干净跳过
# （CI 的 unittest runner 对 pytest 风格用例只做导入检查，模块级导入失败
# 会被记成 loader ERROR——2026-12-07 CI 事故）。
_HAS_ENTERPRISE_SPATIAL = (
    importlib.util.find_spec("enterprise") is not None
    and importlib.util.find_spec("services.storyboard_spatial") is not None
)
if _HAS_ENTERPRISE_SPATIAL:
    from services.storyboard_spatial.split_prompts import (
        SPATIAL_PROMPT_REQUIREMENTS,
        SPLIT_THREE_SCENE_CODE_REQUIREMENTS,
        THREE_SCENE_CODE_REQUIREMENTS,
        _build_incremental_spatial_prompt,
        _build_location_worlds_prompt,
        apply_spatial_prompt_example,
    )

pytestmark = pytest.mark.skipif(
    not _HAS_ENTERPRISE_SPATIAL,
    reason="three_scene_code 提示词资产已迁商业包（enterprise），社区检出跳过",
)


@pytest.fixture(autouse=True)
def _register_enterprise_spatial_provider(monkeypatch):
    """解析链路的效果模式分支经门面读取商业提示词资产：注册真实 Provider
    并放行许可证 gate（本地无许可证）。"""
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

WORLD_TITLE = "【场景权威 3D 布景世界（优先级最高，覆盖首镜摆布景条款）】"
WORLD_CODE = "makeStage('地板', 4.2, 6, 0, 0, {h: 0.1});"
PREV_CODE_TITLE = "【上一镜 three_scene_code（本段首镜若空间关系保持"
PREV_CODE_V3_TITLE = "【上一镜 three.js 空间代码（本段首镜若空间关系保持"
PREV_CODE = "makeActor('李卫国', 0, -3.6, {facing: 0, pose: 1});\nsetCamera(0.1, 1.6, -3.8, 0.6, 1.3, 4, 45);"
REGISTRY_TITLE = "【已接受资产注册表（必须复用其中已有全局 ID）】"
INTENT_REQUIREMENT = "每个镜头必须输出 `spatial_intent.state_changes` 数组"
FIELD_LINE = '\n          "three_scene_code": "'
FIELD_VALUE_RE = re.compile(r'"three_scene_code": "((?:[^"\\]|\\.)*)"')


def _segment(**overrides):
    """带权威世界 + 上游代码的继承段上下文（效果模式 v3）。"""
    context = {
        "task_id": 76,
        "segment_id": "seg_0002",
        "segment_index": 2,
        "total_segments": 3,
        "quality_mode": True,
        "enable_three_scene_code": True,
        "spatial_state_version": 1,
        "previous_state": {"char_001": ["present", "space:room", "container:door", "threshold"]},
        "spatial_catalog_prompt": {
            "space_units": ["space:room"],
            "containers": ["container:door"],
            "slots": ["container:door/threshold"],
            "anchors": [],
        },
        "planned_state_changes": [],
        "previous_camera_summary": {"space_unit_id": "space:room"},
        "previous_three_scene_code": PREV_CODE,
        "location_worlds": [{"name": "保安更衣室", "world_code": WORLD_CODE}],
        "upstream_spatial_handoff": {"source_segment_id": "seg_0001"},
    }
    context.update(overrides)
    return context


@pytest.fixture
def prompt_of(monkeypatch, tmp_path):
    """返回函数：按给定 segment_context 跑一遍解析，返回发给模型的 (system, user)。不读库、不调模型。"""
    monkeypatch.chdir(tmp_path)
    holder = {}

    class FakeClient:
        def call_api(self, **kwargs):
            holder["messages"] = kwargs["messages"]
            content = json.dumps({"characters": [], "locations": [], "props": [], "shot_groups": []})
            message = SimpleNamespace(content=content, reasoning_content="", tool_calls=None)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=message, finish_reason="stop")], usage=None,
            )

    async def _no_scene_images(*args, **kwargs):
        return []

    monkeypatch.setattr(script_parser, "get_llm_client", lambda model, vendor_id=None: FakeClient())
    monkeypatch.setattr(script_parser, "load_scene_ref_images", _no_scene_images)

    def _run(segment_context):
        asyncio.run(script_parser.parse_script_to_shots(
            script_content="李卫国站在更衣室里。",
            model="fake-model",
            segment_context=segment_context,
            strict_json=True,
        ))
        system, user = holder["messages"][0]["content"], holder["messages"][1]["content"]
        assert isinstance(user, str)  # 未附场景图，user 为纯文本
        return system, user

    return _run


# ---- 注入次数：权威世界小节与上一镜代码各只有一处，且都在 three.js 代码条款内 ----

def test_v3_intent_block_no_longer_carries_world_or_previous_code():
    block = _build_incremental_spatial_prompt(_segment())

    assert INTENT_REQUIREMENT in block
    assert WORLD_TITLE not in block
    assert WORLD_CODE not in block
    assert PREV_CODE not in block
    assert PREV_CODE_V3_TITLE not in block


def test_world_and_previous_code_appear_exactly_once_inside_code_block(prompt_of):
    _system, user = prompt_of(_segment())

    assert user.count(WORLD_TITLE) == 1
    assert user.count(WORLD_CODE) == 1
    assert user.count(PREV_CODE_TITLE) == 1
    assert user.count(PREV_CODE) == 1
    assert PREV_CODE_V3_TITLE not in user
    # 顺序：代码条款 → 上一镜代码 → 权威世界 → 资产注册表
    code_start = user.find(SPLIT_THREE_SCENE_CODE_REQUIREMENTS[:40])
    assert code_start >= 0
    assert code_start < user.find(PREV_CODE_TITLE) < user.find(WORLD_TITLE) < user.find(REGISTRY_TITLE)


def test_world_and_code_blocks_absent_when_director_stage_off(prompt_of):
    _system, user = prompt_of(_segment(enable_three_scene_code=False))

    assert SPLIT_THREE_SCENE_CODE_REQUIREMENTS[:40] not in user
    assert THREE_SCENE_CODE_REQUIREMENTS[:40] not in user
    assert WORLD_TITLE not in user
    assert PREV_CODE not in user
    assert INTENT_REQUIREMENT in user


# ---- JSON 输出示例：缺码根因修复后示例必须带 three_scene_code（2026-12-22） ----

def test_json_example_has_three_scene_code_for_3d_calls(prompt_of):
    """「必须严格按照」的示例不含该字段时，模型照示例输出就整段/整镜省略
    （线上 2026-12-17~19 共 8 起缺码现场，8/8 的 json_example_mentions=false）。"""
    _system, user = prompt_of(_segment())

    format_start = user.find("9. **输出格式**")
    example = user[format_start:user.find("数据库中的场景列表：")]
    assert FIELD_LINE in example
    assert '"three_scene_code"' in example
    # 条款正文仍要求每镜输出代码（过渡态：同步产 3D），且是拆分口径条款
    assert SPLIT_THREE_SCENE_CODE_REQUIREMENTS[:40] in user
    assert THREE_SCENE_CODE_REQUIREMENTS[:40] not in user


# ---- 空间提示词模式：条款注入 / 3D 条款退场 / 示例改造 ----

def test_spatial_prompt_requirements_injected_when_async_enabled(prompt_of, spatial_3d_async_enabled):
    _system, user = prompt_of(_segment())

    # 3D 代码条款与世界/上一镜代码不进拆分 prompt（3D 由异步任务生成）
    assert SPLIT_THREE_SCENE_CODE_REQUIREMENTS[:40] not in user
    assert THREE_SCENE_CODE_REQUIREMENTS[:40] not in user
    assert WORLD_TITLE not in user
    assert PREV_CODE not in user
    # 空间提示词条款就位
    assert SPATIAL_PROMPT_REQUIREMENTS.strip()[:40] in user
    assert "spatial_prompt" in user


def test_spatial_prompt_clause_appended_in_hybrid_mode(prompt_of, spatial_prompt_enabled):
    """P1 过渡态（总开关开、异步关）：旧 3D 路径照旧 + 追加空间提示词条款。"""
    _system, user = prompt_of(_segment())

    assert SPLIT_THREE_SCENE_CODE_REQUIREMENTS[:40] in user
    assert SPATIAL_PROMPT_REQUIREMENTS.strip()[:40] in user


def test_json_example_switched_to_spatial_prompt_schema(prompt_of, spatial_prompt_enabled):
    _system, user = prompt_of(_segment())

    format_start = user.find("9. **输出格式**")
    example = user[format_start:user.find("数据库中的场景列表：")]
    assert '"spatial_prompt"' in example
    assert '"camera_pose"' not in example
    assert '"orbit_degrees"' not in example
    # 描述字段说明切换纯叙事口径（无条件应用）
    assert "空间事实（谁在哪里/背景是什么/门窗开闭）一律写进" in user


def test_json_example_untouched_when_switch_off(prompt_of):
    _system, user = prompt_of(_segment())

    format_start = user.find("9. **输出格式**")
    example = user[format_start:user.find("数据库中的场景列表：")]
    assert '"spatial_prompt"' not in example
    assert '"camera_pose"' in example


@pytest.mark.parametrize(
    "segment_context",
    [
        None,                                                                  # 非分段调用
        {"segment_id": "seg_0001", "segment_index": 1, "total_segments": 1},   # 非效果模式
        {"segment_id": "seg_0001", "quality_mode": False},
        {"segment_id": "seg_0001", "quality_mode": True, "enable_three_scene_code": False},
    ],
)
def test_json_example_stays_untouched_without_3d(prompt_of, segment_context):
    _system, user = prompt_of(segment_context)

    assert FIELD_LINE not in user
    assert "three_scene_code" not in user
    # 常量本身不含该字段：非 3D 调用的提示词逐字节不变
    assert "three_scene_code" not in JSON_FORMAT_EXAMPLE


def test_json_format_example_has_no_three_scene_code_field():
    # 2026-12-11 空间提示词改造：three_scene_code 示例注入随拆分侧 3D 契约移除
    # （D2——3D 由异步任务生成）；three_scene_code 不再出现在 JSON 示例里。
    assert FIELD_LINE not in JSON_FORMAT_EXAMPLE


# ---- 空间提示词示例改造（SPATIAL_PROMPT_ENABLED，storyboard_spatial_prompt_plan.md P1）----

SPATIAL_PROMPT_LINE_RE = re.compile(r'"spatial_prompt": "((?:[^"\\]|\\.)*)"')


def test_apply_spatial_prompt_example_rewrites_layout_and_adds_field():
    rewritten = apply_spatial_prompt_example(JSON_FORMAT_EXAMPLE)

    # 两个示例镜头各带一行 spatial_prompt；three_scene_code 仍不存在
    assert len(SPATIAL_PROMPT_LINE_RE.findall(rewritten)) == 2
    assert "three_scene_code" not in rewritten
    # 位置类字段从示例删除；保留 art 字段与 screen_axis_mapping
    assert '"camera_pose"' not in rewritten
    assert '"relative_to_character"' not in rewritten
    assert '"orbit_degrees"' not in rewritten
    assert '"loose_positions"' not in rewritten
    assert '"unchanged_slots"' not in rewritten
    assert '"screen_axis_mapping"' in rewritten
    assert '"location_path"' not in rewritten
    assert '"schema_version"' not in rewritten
    assert '"framing_role"' in rewritten
    assert '"screen_composition"' not in rewritten
    # shot 级 spatial_layout 的位置类字段删除（spatial_world 锚点的 position_3d
    # 是世界结构声明，不受本改造影响）
    layout_start = rewritten.find('"spatial_layout": {')
    layout_end = rewritten.find('"audio_notes"', layout_start)
    layout_block = rewritten[layout_start:layout_end]
    assert '"position_3d"' not in layout_block
    assert '"physical_position"' not in layout_block
    assert '"screen_position"' not in layout_block
    # 常量本身逐字节不变（示例手术只发生在装配时）
    assert '"camera_pose"' in JSON_FORMAT_EXAMPLE


def test_apply_spatial_prompt_example_tolerates_missing_anchor(caplog):
    with caplog.at_level(logging.WARNING, logger="services.storyboard_spatial.split_prompts"):
        assert apply_spatial_prompt_example("模板已改，没有锚点") == "模板已改，没有锚点"
    assert [record.getMessage() for record in caplog.records if "锚点未命中" in record.getMessage()]


@pytest.fixture
def spatial_prompt_enabled(monkeypatch):
    from config.constant import SpatialPromptConstants

    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_PROMPT_ENABLED", True)


@pytest.fixture
def spatial_3d_async_enabled(monkeypatch):
    from config.constant import SpatialPromptConstants

    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_PROMPT_ENABLED", True)
    monkeypatch.setattr(SpatialPromptConstants, "SPATIAL_3D_ASYNC_ENABLED", True)


# ---- startScene 口径：只有空间序列首镜才写 startScene ----

def test_world_rules_say_sequence_start_not_segment_start():
    block = _build_location_worlds_prompt([{"name": "保安更衣室", "world_code": WORLD_CODE}])

    # 旧口径（与代码条款、校验互相矛盾）已移除
    assert "段首镜仍以" not in block
    assert "下方 three.js 空间代码条款" not in block
    # 世界小节现在只出现在代码条款之后，所以指向「上方」条款
    assert "上方 three.js 空间代码条款第 1 条" in block
    # 与 audit_three_scene_codes_for_shots(first_shot_starts_sequence=…) 同一口径：
    # 首镜是否必须自建序列取决于「上一镜有没有代码」，而不是「是不是本段第一镜」
    assert "**空间序列首镜**（剧本第一镜、场景切换后的第一镜、或上一镜没有代码时）仍以 `startScene('场景名')` 开头" in block
    assert "与上一镜同场景连续的本段第一镜不是序列首镜" in block
    assert "不写 `startScene`" in block
    assert "与上方代码条款第 2 条一致" in block
    # 既有要求不变
    assert "**之后禁止写任何 `makeStage`、固定 `makeProp`、`addGround` 等布景行**" in block


def test_static_rules_name_continuous_first_shot_as_increment():
    assert "**空间关系保持的后续镜**（含与上一镜同场景连续的**本段第一镜**）：**禁止** `startScene`" in THREE_SCENE_CODE_REQUIREMENTS
    assert "（本段第一镜且上一镜与它同场景连续时不适用；" in THREE_SCENE_CODE_REQUIREMENTS


# ---- 竖屏同框硬约束（2026-11-25 真机故事板18 分镜4/5：两人一近一远，竖屏里拍不到一起） ----

COFRAME_TITLE = "多人同框硬约束"


def test_portrait_coframe_hint_injected_once_inside_code_block(prompt_of):
    _system, user = prompt_of(_segment(three_code_aspect=9 / 16, workflow_ratio="9:16"))

    assert user.count(COFRAME_TITLE) == 1
    assert "本故事板画幅 9:16（竖屏）" in user
    # 数值与取景守卫同源（FOV45 + 9:16 → 水平视野 26°、画面宽度 0.47×距离）
    assert "画面宽度 ≈ 0.47 × 机位距离" in user
    assert "相对机位横向并排" in user
    assert "不要靠拉远机位凑同框" in user
    # 与第 8 条「阶梯分布」消歧
    assert "不是让同框的人一近一远" in user
    # 位置：紧跟静态代码条款、在上一镜代码之前；不进 system prompt
    code_start = user.find(SPLIT_THREE_SCENE_CODE_REQUIREMENTS[:40])
    assert code_start >= 0
    assert code_start < user.find(COFRAME_TITLE) < user.find(PREV_CODE_TITLE)
    assert COFRAME_TITLE not in _system
    # 静态条款本身不带画幅专属数字（常量对任何画幅逐字节不变）
    assert COFRAME_TITLE not in THREE_SCENE_CODE_REQUIREMENTS


@pytest.mark.parametrize(
    "overrides",
    [
        {},                                                       # 画幅未知（直连拆分）：零开销
        {"three_code_aspect": 16 / 9, "workflow_ratio": "16:9"},  # 横屏：同框不是问题
    ],
)
def test_portrait_coframe_hint_absent_for_landscape_or_unknown(prompt_of, overrides):
    _system, user = prompt_of(_segment(**overrides))

    assert COFRAME_TITLE not in user


def test_portrait_coframe_hint_labels_unknown_ratio_text(prompt_of):
    """只有宽高比、没有画幅原文（旧任务配置）：仍给数字，标签退化为「竖屏画幅」。"""
    _system, user = prompt_of(_segment(three_code_aspect=9 / 16))

    assert user.count(COFRAME_TITLE) == 1
    assert "本故事板是竖屏画幅" in user


def test_static_rules_no_longer_tell_model_to_pull_back_for_crowds():
    """规则 7 旧说法「主体多、离得远时把机位拉远」与同条的景别-距离自洽、
    守卫的景别上限 / 后退限位相冲突，已改为「横向并排、装不下只让主体入画」。"""
    assert "把机位拉远" not in THREE_SCENE_CODE_REQUIREMENTS
    assert "相对机位横向并排" in THREE_SCENE_CODE_REQUIREMENTS
    assert "不要靠拉远机位凑同框" in THREE_SCENE_CODE_REQUIREMENTS


def test_static_rules_ban_object_relative_left_right_in_descriptions():
    """规则 11 扩到「物体自身的左右」：沙发左座/床的右边这类词生图模型会当成
    画面左右来画，而镜头正对物体时两者往往相反（真机 2026-12-10 故事板144
    分镜3：描述「太太坐沙发左座」，成图左右与 3D 机位相反）。"""
    assert "物体自身的左右同样禁写" in THREE_SCENE_CODE_REQUIREMENTS
    assert "沙发左座" in THREE_SCENE_CODE_REQUIREMENTS
    assert "靠壁炉一侧" in THREE_SCENE_CODE_REQUIREMENTS


# ---- 画面描述与 3D 机位的分工（第 12 条 + 第 6 条让位指针 + 字段说明 3D 口径，
#      2026-11-28 故事板19分镜1：描述写「房间中央横着长凳」与自身机位投影相反）----

DESC_ANCHOR_REMOVED = "场景布局、物品摆放、光线方向和强度；构图信息如三分法、景深、视角等"
DESC_ANCHOR_3D = "空间事实（谁在哪里/背景是什么/门窗开闭）一律写进"


def test_static_rules_carry_desc_camera_division():
    """3D 生成条款第 12 条：画面描述不写布局构图；机位由 setCamera 承载。

    2026-12-11 空间提示词改造：orbit（relative_to_character / orbit_degrees）
    条款随 D3 删除——机位语义不再由结构化字段承载；生成任务的画面描述是
    既有输入（spatial_prompt 才是空间依据），camera_anchor 引用改为 setCamera。
    """
    assert "画面描述与 3D 机位的分工" in THREE_SCENE_CODE_REQUIREMENTS
    assert "不写布局与构图" in THREE_SCENE_CODE_REQUIREMENTS
    assert "orbit_degrees" not in THREE_SCENE_CODE_REQUIREMENTS
    assert "只由你输出的 `setCamera` 与站位承载" in THREE_SCENE_CODE_REQUIREMENTS


def test_rule6_yields_to_rule12_pointer_present(prompt_of):
    """第 6 条带让位指针；开/关 3D 都在（指针是条件句，非 3D 语义不变）。"""
    pointer = "以 3D 空间代码条款第 12 条为准"
    _system, user_on = prompt_of(_segment())
    assert pointer in user_on
    _system, user_off = prompt_of(_segment(enable_three_scene_code=False))
    assert pointer in user_off


def test_json_example_desc_field_switches_for_3d(prompt_of):
    """3D 模式：JSON 示例的字段说明换成纯叙事口径（空间一律进 spatial_prompt）。"""
    _system, user = prompt_of(_segment())
    assert DESC_ANCHOR_REMOVED not in user
    assert DESC_ANCHOR_3D in user


@pytest.mark.parametrize(
    "segment_context",
    [
        None,
        {"segment_id": "seg_0001", "quality_mode": True, "enable_three_scene_code": False},
    ],
)
def test_json_example_desc_field_untouched_without_3d(prompt_of, segment_context):
    """非 3D：字段说明保持原样（没有机位代码时构图只能靠描述承载）。"""
    _system, user = prompt_of(segment_context)
    assert DESC_ANCHOR_REMOVED in user
    assert DESC_ANCHOR_3D not in user


def test_apply_desc_style_example_reports_missing_anchor(caplog):
    """示例模板改动导致锚点失效：原样返回并告警，不阻断拆分。"""
    # JSON 示例的 desc 字段切换器已随迁移进 enterprise 包（与上方四个构建器同源）
    from services.storyboard_spatial.split_prompts import _apply_three_code_desc_style_example
    with caplog.at_level(logging.WARNING, logger="llm.script_parser"):
        assert _apply_three_code_desc_style_example("模板已改，没有锚点") == "模板已改，没有锚点"
    assert [record.getMessage() for record in caplog.records if "字段说明未切换" in record.getMessage()]
