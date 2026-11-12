"""3D 拆分附场景图：复用 25 万像素压缩，失败时保持纯文字消息。"""
import asyncio
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

from llm import script_parser
from llm.script_parser import THREE_SCENE_CODE_REQUIREMENTS
from services.storyboard_spatial import scene_ref_images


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
    assert "不要把照片的机位抄进 `setCamera`" in text
    assert "不要共用" in text
    assert "TextureLoader" in text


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
