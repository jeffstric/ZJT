"""3D 拆分附场景图：复用 25 万像素压缩，失败时保持纯文字消息。"""
import asyncio
import importlib.util
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

from llm import script_parser
from services.storyboard_spatial import scene_ref_images


import pytest


# 3D 提示词资产已迁 enterprise 包：CI/社区检出没有商业包时整文件干净跳过
# （CI 的 unittest runner 对 pytest 风格用例只做导入检查，模块级导入失败
# 会被记成 loader ERROR——2026-12-07 CI 事故）。
_HAS_ENTERPRISE_SPATIAL = (
    importlib.util.find_spec("enterprise") is not None
    and importlib.util.find_spec("enterprise.services.storyboard_spatial") is not None
)
if _HAS_ENTERPRISE_SPATIAL:
    from enterprise.services.storyboard_spatial.split_prompts import THREE_SCENE_CODE_REQUIREMENTS

pytestmark = pytest.mark.skipif(
    not _HAS_ENTERPRISE_SPATIAL,
    reason="3D 附图/提示词条款依赖商业包（enterprise），社区检出跳过",
)


@pytest.fixture(autouse=True)
def _register_enterprise_spatial_provider(monkeypatch):
    """3D 附图/提示词条款是商业链路：注册真实 Provider 并放行许可证 gate。"""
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


def _fake_tree():
    return [
        {
            "id": 15,
            "name": "霍格沃茨礼堂外长走廊",
            "reference_image": "/upload/location/pic/hall.png",
            "children": [],
        },
        {
            "id": 16,
            "name": "南瓜田",
            "reference_image": "/upload/location/pic/field.png",
            "children": [],
        },
    ]


def _run(
    monkeypatch,
    *,
    segment_context,
    world_id,
    model="deepseek-v4-flash",
    supports_vl=1,
    compress_ok=True,
    logging_enabled=False,
    script_content="埃文站在霍格沃茨礼堂外长走廊里。",
):
    captured = {}
    compress_calls = []

    class FakeClient:
        def call_api(self, **kwargs):
            captured["messages"] = kwargs["messages"]
            captured["model"] = kwargs["model"]
            content = json.dumps({
                "characters": [],
                "locations": [],
                "props": [],
                "shot_groups": [],
            })
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
            )

    monkeypatch.setattr(script_parser, "ENABLE_SCRIPT_PARSER_LOGGING", logging_enabled)
    monkeypatch.setattr(script_parser, "get_llm_client", lambda model, vendor_id=None: FakeClient())
    monkeypatch.setattr(
        "model.location.LocationModel.get_tree_by_world",
        lambda world_id, limit=20: _fake_tree(),
    )

    def fake_get_by_name(name):
        compress_calls.append(("lookup", name))
        return SimpleNamespace(supports_vl=supports_vl)

    def fake_resolve(url, user_id=None):
        assert user_id is None
        paths = {
            "/upload/location/pic/hall.png": r"G:\upload\location\pic\hall.png",
            "/upload/location/pic/field.png": r"G:\upload\location\pic\field.png",
        }
        return paths.get(url), None

    def fake_compress(path, max_size_mb=2.0, max_pixels=0, cleanup=False):
        compress_calls.append((path, max_size_mb, max_pixels))
        if not compress_ok:
            return False, None, "压缩失败"
        return True, "data:image/jpeg;base64,QUJD", None

    monkeypatch.setattr(scene_ref_images.ModelModel, "get_by_name", fake_get_by_name)
    monkeypatch.setattr(scene_ref_images, "resolve_upload_path", fake_resolve)
    monkeypatch.setattr(scene_ref_images, "compress_local_image_to_base64", fake_compress)

    asyncio.run(script_parser.parse_script_to_shots(
        script_content=script_content,
        model=model,
        world_id=world_id,
        segment_context=segment_context,
        strict_json=True,
    ))
    return captured, compress_calls


def _segment(**overrides):
    context = {
        "segment_id": "seg_0001",
        "segment_index": 1,
        "total_segments": 1,
        "quality_mode": True,
        "enable_three_scene_code": True,
    }
    context.update(overrides)
    return context


def test_three_scene_prompt_places_large_blocks_from_the_location():
    text = THREE_SCENE_CODE_REQUIREMENTS
    assert "极简场景" not in text
    assert "场景骨架保持简短" not in text
    assert "地面范围" in text
    assert "不要把照片机位原样抄进 `setCamera`" in text
    assert "长轴写在深上" in text
    # 门位置跟照片（2026-11-21 保安更衣室事故：门洞被无条件钉在镜头端，照片里门在右墙近端）
    assert "门的位置以照片为准" in text
    assert "就把门洞写在哪面墙上" in text
    assert "才把门洞默认放在镜头这一端" in text
    assert "禁止把入口那一端整面墙省掉" in text
    # 文案对一切场景通用：不得写死任何场景特有家具清单（更衣室事故遗留问题）
    assert "洗脸台" not in text
    assert "洗手台" not in text
    assert "柜子" not in text
    assert "尽头那面墙" not in text
    assert "makeStage('长凳', 2.4, 0.6, 0, 0)" in text
    assert "不要共用" in text
    assert "TextureLoader" in text
    assert "照片左物体 x 为正" in text
    assert "默认照片左侧 = +X" in text
    assert "x+ 为画面右" not in text
    assert "z+ 朝观众" not in text
    assert "0=+Z 朝镜头" not in text
    assert "90=+X 朝右" not in text


def test_quality_3d_split_attaches_compressed_scene_image(monkeypatch):
    with tempfile.TemporaryDirectory(prefix="scene_ref_") as raw_dir:
        log_dir = Path(raw_dir)
        monkeypatch.setattr(
            script_parser.ScriptParserConstants,
            "DIAGNOSTIC_LOG_DIR",
            str(log_dir),
        )
        captured, compress_calls = _run(
            monkeypatch,
            segment_context=_segment(),
            world_id=4,
            logging_enabled=True,
        )

        user = captured["messages"][1]["content"]
        assert isinstance(user, list)
        assert user[0]["type"] == "text"
        assert "data:image" not in user[0]["text"]
        assert user[-1]["type"] == "image_url"
        assert user[-1]["image_url"]["url"] == "data:image/jpeg;base64,QUJD"
        assert ("lookup", "deepseek-v4-flash") in compress_calls
        assert (r"G:\upload\location\pic\hall.png", 2.0, 250_000) in compress_calls

        prompt_files = list(log_dir.glob("*_02_user_prompt.txt"))
        assert len(prompt_files) == 1
        logged = prompt_files[0].read_text(encoding="utf-8")
        assert "data:image" not in logged
        assert "霍格沃茨礼堂外长走廊" in logged


def test_previous_shot_scene_is_not_attached_again(monkeypatch):
    captured, compress_calls = _run(
        monkeypatch,
        segment_context=_segment(
            previous_tail_summary=[{"location_id": "loc_001"}],
            accepted_registry={
                "locations": [{
                    "id": "loc_001",
                    "name": "霍格沃茨礼堂外长走廊",
                    "location_db_id": 15,
                }]
            },
        ),
        world_id=4,
        script_content="埃文仍站在霍格沃茨礼堂外长走廊里，然后走向南瓜田。",
    )

    user = captured["messages"][1]["content"]
    assert isinstance(user, list)
    assert user[-1]["image_url"]["url"] == "data:image/jpeg;base64,QUJD"
    assert (r"G:\upload\location\pic\hall.png", 2.0, 250_000) not in compress_calls
    assert (r"G:\upload\location\pic\field.png", 2.0, 250_000) in compress_calls


def test_unchanged_scene_keeps_a_string_message(monkeypatch):
    captured, compress_calls = _run(
        monkeypatch,
        segment_context=_segment(
            previous_tail_summary=[{"location_id": "loc_001"}],
            accepted_registry={
                "locations": [{
                    "id": "loc_001",
                    "name": "霍格沃茨礼堂外长走廊",
                    "location_db_id": 15,
                }]
            },
        ),
        world_id=4,
    )

    assert isinstance(captured["messages"][1]["content"], str)
    assert compress_calls == []


def test_text_only_model_keeps_a_string_message(monkeypatch):
    captured, compress_calls = _run(
        monkeypatch,
        segment_context=_segment(),
        world_id=4,
        supports_vl=0,
    )

    assert isinstance(captured["messages"][1]["content"], str)
    assert all(call[0] != r"G:\upload\location\pic\hall.png" for call in compress_calls)


def test_compress_failure_keeps_a_string_message(monkeypatch):
    captured, _calls = _run(
        monkeypatch,
        segment_context=_segment(),
        world_id=4,
        compress_ok=False,
    )

    assert isinstance(captured["messages"][1]["content"], str)


def test_director_stage_off_does_not_look_up_vision(monkeypatch):
    captured, compress_calls = _run(
        monkeypatch,
        segment_context=_segment(enable_three_scene_code=False),
        world_id=4,
    )

    assert isinstance(captured["messages"][1]["content"], str)
    assert compress_calls == []


def test_without_segment_context_the_message_stays_a_string(monkeypatch):
    captured, compress_calls = _run(
        monkeypatch,
        segment_context=None,
        world_id=None,
    )

    assert isinstance(captured["messages"][1]["content"], str)
    assert compress_calls == []
    assert captured["model"] == "deepseek-v4-flash"


def test_empty_model_is_filled_before_the_vision_check(monkeypatch):
    captured, compress_calls = _run(
        monkeypatch,
        segment_context=_segment(),
        world_id=4,
        model="",
    )

    assert captured["model"] == "deepseek-v4-flash"
    assert ("lookup", "deepseek-v4-flash") in compress_calls


# ---- P0-A 生成侧世界绑定提示词（scene_3d_world_binding_design.md §2.1） ----

def test_location_worlds_prompt_carries_world_and_rules():
    """「场景权威 3D 布景世界」小节：含世界代码全文 + 禁止重摆布景/门洞
    口径/setAnchor 禁写/照片降级规则，并显式声明对注入场景优先于静态
    首镜「摆出布景」条款（静态 THREE_SCENE_CODE_REQUIREMENTS 文本不改）。"""
    from enterprise.services.storyboard_spatial.split_prompts import _build_location_worlds_prompt

    block = _build_location_worlds_prompt([
        {"name": "更衣室", "world_code": "makeStage('地板', 4.2, 6, 0, 0, {h: 0.1})"},
    ])
    assert "更衣室" in block
    assert "makeStage('地板', 4.2, 6, 0, 0, {h: 0.1})" in block
    # 禁止重摆布景（段首镜 startScene 行之后）
    assert "禁止写任何" in block and "makeStage" in block
    # 门洞 = 世界代码中相邻墙段之间的地面缺口
    assert "门洞 = 世界代码中相邻墙段之间的地面缺口" in block
    # setAnchor 由系统管理
    assert "setAnchor" in block and "禁止" in block
    # 照片降级为材质参考（优先级：世界代码 > 照片）
    assert "世界代码 > 照片" in block
    # 与静态条款的冲突消解显式声明
    assert "不适用" in block
    # 未列出场景维持现条款的声明
    assert "未列出" in block


def test_location_worlds_prompt_empty_inputs_stay_silent():
    """未注入场景（首拆/导演台关闭/world 为空）返回空串——提示词与现状
    逐字节一致，静态条款行为不变。"""
    from enterprise.services.storyboard_spatial.split_prompts import _build_location_worlds_prompt

    assert _build_location_worlds_prompt(None) == ""
    assert _build_location_worlds_prompt([]) == ""
    assert _build_location_worlds_prompt([{"name": "A", "world_code": ""}]) == ""
    assert _build_location_worlds_prompt([{"name": "A", "world_code": "   "}]) == ""
    # 静态条款不含世界注入文案（文本未改）
    assert "场景权威 3D 布景世界" not in THREE_SCENE_CODE_REQUIREMENTS
