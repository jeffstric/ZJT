"""场景宽幅环境参考图服务单元测试（零 DB、零真实生图）。

覆盖：条目 record/find/merge 与源照片保鲜、开关、已有条目复用不重复扣费、
源照片本机不存在跳过、提交失败、轮询失败、轮询超时、源照片生成期间变更放弃落库、
压缩结果文件不存在按失败处理、成功后 staging 清理与失败全量清理。
"""
import json
from types import SimpleNamespace

import pytest
from PIL import Image

from config.constant import (
    AI_TOOL_STATUS_COMPLETED,
    SCENE_WIDE_USAGE_NOTE,
    StoryboardAutoGenerateConstants,
    StoryboardFeatureFlags,
)
from services.storyboard_spatial import scene_photo_wide_service as svc
from services.storyboard_spatial.scene_plate_angle_cache import (
    find_scene_photo_wide,
    merge_scene_photo_wide,
    scene_photo_wide_record,
)

_PHOTO = "/upload/location/pic/main.png"
_WIDE_URL = "/upload/location/wide/scene_photo_wide_test.jpg"


def _entry(url=_WIDE_URL, photo=_PHOTO):
    return scene_photo_wide_record(url, photo, ratio="21:9", generated_at="2026-12-23 10:00:00")


def _location(**overrides):
    data = {
        "id": 6951,
        "user_id": 111,
        "world_id": 316,
        "name": "夏朋捷府邸门厅",
        "reference_image": _PHOTO,
        "reference_images": [],
    }
    data.update(overrides)
    return data


@pytest.fixture(autouse=True)
def _clean_inflight(monkeypatch):
    monkeypatch.setattr(StoryboardFeatureFlags, "SCENE_WIDE_REFERENCE_ENABLED", True)
    svc._AUTO_WIDE_INFLIGHT.clear()
    yield
    svc._AUTO_WIDE_INFLIGHT.clear()


# ==================== 条目纯函数与保鲜 ====================

def test_record_and_find_freshness():
    entry = _entry()
    assert entry["source"] == StoryboardAutoGenerateConstants.SCENE_WIDE_SOURCE
    assert entry["ratio"] == "21:9"
    assert entry["style_version"] == StoryboardAutoGenerateConstants.SCENE_WIDE_STYLE_VERSION
    assert find_scene_photo_wide([entry], _PHOTO) == entry
    # 默认照片换了 → 旧宽幅图作废
    assert find_scene_photo_wide([entry], "/upload/location/pic/new.png") is None
    # 旧版直线扩写条目（无 style_version）→ 自动判失效，下次触发按新画法重做
    legacy = {"url": "/upload/old_wide.png", "source": "scene_photo_wide", "source_photo_url": _PHOTO}
    assert find_scene_photo_wide([legacy], _PHOTO) is None
    # 兼容 text 列 JSON 字符串；坏 JSON / 非列表容错
    assert find_scene_photo_wide('["x", ' + json.dumps(entry) + "]", _PHOTO) == entry
    assert find_scene_photo_wide("not-json", _PHOTO) is None
    assert find_scene_photo_wide(None, _PHOTO) is None


def test_wide_prompt_and_usage_note_match_equirectangular_no_people():
    prompt = StoryboardAutoGenerateConstants.SCENE_WIDE_PROMPT
    # 画布全景同款 equirectangular 技术后缀 + 中英文硬性禁人
    assert "equirectangular panorama" in prompt
    assert "spherical projection" in prompt
    assert "seamless horizontal wrap" in prompt
    assert "禁止出现任何人物" in prompt
    assert "no people" in prompt
    # 使用说明不得再残留「不是360°全景图」等与球面全景自相矛盾的字样
    assert "等距圆柱投影" in SCENE_WIDE_USAGE_NOTE
    assert "弯曲" in SCENE_WIDE_USAGE_NOTE
    assert "不是360°全景图" not in SCENE_WIDE_USAGE_NOTE


def test_merge_replaces_only_own_source():
    topview = {"url": "/upload/t.png", "source": "scene_photo_top_view"}
    draft = {"url": "/upload/draft.png", "label": "手传"}
    old_wide = _entry("/upload/location/wide/old.jpg")
    merged = merge_scene_photo_wide([topview, old_wide, draft], _entry())
    assert topview in merged and draft in merged
    assert sum(1 for i in merged if i.get("source") == "scene_photo_wide") == 1
    assert old_wide not in merged


def test_find_usable_and_state(monkeypatch):
    loc = _location(reference_images=[_entry()])
    assert svc.find_usable_scene_wide(loc)["url"] == _WIDE_URL
    assert svc.scene_wide_state(loc)["status"] == "ready"
    assert svc.scene_wide_state(loc)["url"] == _WIDE_URL
    assert svc.scene_wide_state(loc)["usage_note"] == SCENE_WIDE_USAGE_NOTE
    assert svc.scene_wide_state(None)["status"] == "missing"
    assert svc.scene_wide_state(_location(reference_image=""))["status"] == "missing"
    assert svc.scene_wide_state(_location(reference_images=[_entry(photo="/upload/other.png")]))["status"] == "missing"

    monkeypatch.setattr(StoryboardFeatureFlags, "SCENE_WIDE_REFERENCE_ENABLED", False)
    assert svc.find_usable_scene_wide(loc) is None
    assert svc.scene_wide_state(loc) == {"status": "disabled"}


# ==================== _compress_wide_result ====================

def test_compress_missing_output_file_raises(monkeypatch, tmp_path):
    staged = tmp_path / "staged.png"
    staged.write_bytes(b"fake")
    monkeypatch.setattr(
        svc, "compress_image_to_limit",
        lambda *a, **k: (True, str(tmp_path / "missing.jpg"), ""),
    )
    with pytest.raises(RuntimeError):
        svc._compress_wide_result(str(staged))


# ==================== generate_scene_wide_sync ====================

def _patch_common(monkeypatch, location):
    monkeypatch.setattr(svc.LocationModel, "get_by_id", staticmethod(lambda _id: location))
    monkeypatch.setattr(svc, "resolve_upload_path", lambda photo, user_id=None: ("/local/main.png", None))
    monkeypatch.setattr(svc.os.path, "isfile", lambda path: True)
    monkeypatch.setattr(svc, "_submit_identity", lambda loc, tok: ("2", tok or "tok"))
    monkeypatch.setattr(svc.time, "sleep", lambda _s: None)


def test_sync_disabled(monkeypatch):
    monkeypatch.setattr(StoryboardFeatureFlags, "SCENE_WIDE_REFERENCE_ENABLED", False)
    monkeypatch.setattr(svc, "edit_image", lambda **k: pytest.fail("不应提交"))
    assert svc.generate_scene_wide_sync(1)["status"] == "skipped"


def test_sync_reuses_existing_without_submit(monkeypatch):
    _patch_common(monkeypatch, _location(reference_images=[_entry()]))
    monkeypatch.setattr(svc, "edit_image", lambda **k: pytest.fail("已有可用条目不应重复提交"))
    result = svc.generate_scene_wide_sync(6951, "tok")
    assert result["status"] == "ready" and result["reused"] is True


def test_sync_skips_when_no_photo_or_file_missing(monkeypatch):
    _patch_common(monkeypatch, _location(reference_image=""))
    assert svc.generate_scene_wide_sync(6951)["status"] == "skipped"

    _patch_common(monkeypatch, _location())
    monkeypatch.setattr(svc.os.path, "isfile", lambda path: False)
    monkeypatch.setattr(svc, "edit_image", lambda **k: pytest.fail("本地无文件不应先扣算力"))
    assert svc.generate_scene_wide_sync(6951)["status"] == "skipped"


def test_sync_submit_failure(monkeypatch):
    _patch_common(monkeypatch, _location())
    monkeypatch.setattr(svc, "edit_image", lambda **k: {"success": False, "error": "余额不足"})
    result = svc.generate_scene_wide_sync(6951, "tok")
    assert result["status"] == "failed" and "余额不足" in result["error"]


def test_sync_poll_failure_and_timeout(monkeypatch):
    _patch_common(monkeypatch, _location())
    monkeypatch.setattr(svc, "edit_image", lambda **k: {"success": True, "project_ids": [321]})
    monkeypatch.setattr(
        svc.AIToolsModel, "get_by_id",
        staticmethod(lambda _id: SimpleNamespace(status=-1, message="生成报错")),
    )
    result = svc.generate_scene_wide_sync(6951, "tok")
    assert result["status"] == "failed" and "生成报错" in result["error"]

    # 硬超时：轮询间隔拉长到超过 deadline，monotonic 不动 → 第二轮前退出走 else 超时分支
    monkeypatch.setattr(
        svc.AIToolsModel, "get_by_id",
        staticmethod(lambda _id: SimpleNamespace(status=1, message="running")),
    )
    monkeypatch.setattr(
        StoryboardAutoGenerateConstants, "SCENE_WIDE_GENERATE_TIMEOUT_SECONDS", -1,
    )
    result = svc.generate_scene_wide_sync(6951, "tok")
    assert result["status"] == "failed" and "超时" in result["error"]


def test_sync_aborts_persist_when_photo_changed_and_cleans_files(monkeypatch, tmp_path):
    loc = _location()
    changed = _location(reference_image="/upload/location/pic/changed.png")
    calls = {"n": 0}

    def _get_by_id(_id):
        calls["n"] += 1
        return loc if calls["n"] == 1 else changed

    _patch_common(monkeypatch, loc)
    monkeypatch.setattr(svc.LocationModel, "get_by_id", staticmethod(_get_by_id))
    monkeypatch.setattr(svc, "edit_image", lambda **k: {"success": True, "project_ids": [321]})
    monkeypatch.setattr(
        svc.AIToolsModel, "get_by_id",
        staticmethod(lambda _id: SimpleNamespace(status=AI_TOOL_STATUS_COMPLETED, result_url="/upload/gen.png")),
    )
    staged = tmp_path / "stage.png"
    final = tmp_path / "final.jpg"

    def _stage(_url):
        staged.write_bytes(b"png")
        return str(staged)

    def _compress(_path):
        final.write_bytes(b"jpg")
        return str(final)

    monkeypatch.setattr(svc, "_stage_wide_result", _stage)
    monkeypatch.setattr(svc, "_compress_wide_result", _compress)
    monkeypatch.setattr(
        svc.LocationModel, "update",
        staticmethod(lambda *a, **k: pytest.fail("源照片已变不应落库")),
    )

    result = svc.generate_scene_wide_sync(6951, "tok")
    assert result["status"] == "failed"
    assert not staged.exists() and not final.exists()


def test_sync_success_persists_merged_and_cleans_staging(monkeypatch, tmp_path):
    loc = _location(reference_images=[{"url": "/upload/draft.png", "label": "手传"}])
    _patch_common(monkeypatch, loc)
    edit_kwargs = {}

    def _edit(**kwargs):
        edit_kwargs.update(kwargs)
        return {"success": True, "project_ids": [321]}

    monkeypatch.setattr(svc, "edit_image", _edit)
    monkeypatch.setattr(
        svc.AIToolsModel, "get_by_id",
        staticmethod(lambda _id: SimpleNamespace(status=AI_TOOL_STATUS_COMPLETED, result_url="/upload/gen.png")),
    )
    staged = tmp_path / "stage.png"
    final = tmp_path / "final.jpg"
    monkeypatch.setattr(svc, "_stage_wide_result", lambda _u: (staged.write_bytes(b"p"), str(staged))[1])

    def _fake_compress(_p):
        Image.new("RGB", (210, 90), color=(120, 100, 80)).save(str(final), format="JPEG")
        return str(final)

    monkeypatch.setattr(svc, "_compress_wide_result", _fake_compress)
    saved = {}

    def _update(loc_id, **kwargs):
        saved.update(kwargs)

    monkeypatch.setattr(svc.LocationModel, "update", staticmethod(_update))

    result = svc.generate_scene_wide_sync(6951, "tok")
    assert result["status"] == "ready"
    assert edit_kwargs["aspect_ratio"] == "21:9"
    assert edit_kwargs["task_type"] == StoryboardAutoGenerateConstants.SCENE_WIDE_TASK_TYPE_ID
    assert edit_kwargs["image_size"] == "1K"
    assert edit_kwargs["lock_ratio"] is True and edit_kwargs["lock_count"] is True
    assert "item_type" not in edit_kwargs
    wide_entries = [i for i in saved["reference_images"] if i.get("source") == "scene_photo_wide"]
    assert len(wide_entries) == 1
    assert wide_entries[0]["source_photo_url"] == _PHOTO
    assert any(i.get("url") == "/upload/draft.png" for i in saved["reference_images"])
    assert not staged.exists()
    assert final.exists()


def test_sync_skips_when_model_not_support_21_9(monkeypatch):
    _patch_common(monkeypatch, _location())
    monkeypatch.setattr(
        svc.UnifiedConfigRegistry, "get_by_id",
        classmethod(lambda cls, _id: SimpleNamespace(enabled=True, supported_ratios=["16:9", "1:1"])),
    )
    monkeypatch.setattr(svc, "edit_image", lambda **k: pytest.fail("模型不支持 21:9 不应提交扣算力"))
    result = svc.generate_scene_wide_sync(6951, "tok")
    assert result["status"] == "skipped"
    assert "21:9" in result["error"]


def test_sync_rejects_non_wide_square_output(monkeypatch, tmp_path):
    loc = _location()
    _patch_common(monkeypatch, loc)
    monkeypatch.setattr(svc, "edit_image", lambda **k: {"success": True, "project_ids": [321]})
    monkeypatch.setattr(
        svc.AIToolsModel, "get_by_id",
        staticmethod(lambda _id: SimpleNamespace(status=AI_TOOL_STATUS_COMPLETED, result_url="/upload/gen.png")),
    )
    staged = tmp_path / "stage.png"
    final = tmp_path / "square.jpg"
    monkeypatch.setattr(svc, "_stage_wide_result", lambda _u: (staged.write_bytes(b"p"), str(staged))[1])

    def _fake_square_compress(_p):
        Image.new("RGB", (1024, 1024), color=(80, 80, 80)).save(str(final), format="JPEG")
        return str(final)

    monkeypatch.setattr(svc, "_compress_wide_result", _fake_square_compress)
    monkeypatch.setattr(
        svc.LocationModel, "update",
        staticmethod(lambda *a, **k: pytest.fail("1:1 方图不应写入 reference_images")),
    )

    result = svc.generate_scene_wide_sync(6951, "tok")
    assert result["status"] == "failed"
    assert "21:9" in result["error"] and "1024x1024" in result["error"]
    assert not staged.exists() and not final.exists()


# ==================== schedule / inflight ====================

def test_schedule_dedupes_inflight_and_respects_flag(monkeypatch):
    monkeypatch.setattr(StoryboardFeatureFlags, "SCENE_WIDE_REFERENCE_ENABLED", False)
    assert svc.schedule_auto_generate_scene_wide(6951) is None
    assert not svc.is_scene_wide_inflight(6951)

    monkeypatch.setattr(StoryboardFeatureFlags, "SCENE_WIDE_REFERENCE_ENABLED", True)
    assert svc.schedule_auto_generate_scene_wide("bad") is None
    assert svc.schedule_auto_generate_scene_wide(0) is None
