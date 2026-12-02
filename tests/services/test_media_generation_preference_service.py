from types import SimpleNamespace

import pytest

from config.constant import (
    MediaGenerationErrorCode,
    MediaGenerationMode,
    MediaGenerationSurface,
    MediaGenerationType,
)
from config.unified_config import ImageMode, TaskCategory
from services.media_generation_preference_service import (
    MediaGenerationPreferenceError,
    MediaGenerationPreferenceService,
)


def _config(
    task_id=11,
    *,
    category=TaskCategory.TEXT_TO_IMAGE,
    categories=None,
    hidden=False,
    enabled=True,
    supported_image_modes=None,
    supports_ref_audio_video=False,
    short_key=None,
):
    return SimpleNamespace(
        id=task_id,
        key=f"model-{task_id}",
        short_key=short_key,
        name=f"Model {task_id}",
        category=category,
        categories=categories or [],
        enabled=enabled,
        hidden=hidden,
        supported_image_modes=supported_image_modes or [],
        supports_ref_audio_video=supports_ref_audio_video,
        sort_order=task_id,
    )


def test_fifteen_preference_namespaces_are_unique():
    names = {
        MediaGenerationPreferenceService.preference_type(surface, media_type, mode)
        for surface in MediaGenerationSurface.ALL
        for media_type, modes in (
            (MediaGenerationType.IMAGE, MediaGenerationMode.IMAGE_MODES),
            (MediaGenerationType.VIDEO, MediaGenerationMode.VIDEO_MODES),
        )
        for mode in modes
    }
    assert len(names) == 15


@pytest.mark.parametrize(
    ("media_type", "kwargs", "expected"),
    [
        (MediaGenerationType.IMAGE, {}, MediaGenerationMode.TEXT_TO_IMAGE),
        (MediaGenerationType.IMAGE, {"image_urls": ["a"]}, MediaGenerationMode.IMAGE_EDIT),
        (MediaGenerationType.VIDEO, {}, MediaGenerationMode.TEXT_TO_VIDEO),
        (MediaGenerationType.VIDEO, {"image_urls": ["a"]}, MediaGenerationMode.IMAGE_TO_VIDEO),
        (
            MediaGenerationType.VIDEO,
            {"image_urls": ["a"], "image_mode": "first_last_with_ref"},
            MediaGenerationMode.REFERENCE_TO_VIDEO,
        ),
        (
            MediaGenerationType.VIDEO,
            {"audio_urls": ["a"]},
            MediaGenerationMode.REFERENCE_TO_VIDEO,
        ),
    ],
)
def test_determine_mode_uses_real_inputs(media_type, kwargs, expected):
    assert MediaGenerationPreferenceService.determine_mode(media_type, **kwargs) == expected


def test_hidden_model_is_rejected_for_preference_selection(monkeypatch):
    """偏好保存/默认模型路径：hidden 模型不可选。"""
    monkeypatch.setattr(
        "services.media_generation_preference_service.UnifiedConfigRegistry.get_by_id",
        lambda task_id: _config(task_id, hidden=True),
    )
    with pytest.raises(MediaGenerationPreferenceError) as exc_info:
        MediaGenerationPreferenceService.validate_model(
            11,
            MediaGenerationType.IMAGE,
            MediaGenerationMode.TEXT_TO_IMAGE,
        )
    assert exc_info.value.code == MediaGenerationErrorCode.MODEL_HIDDEN


def test_allow_hidden_accepts_internal_or_snapshot_models(monkeypatch):
    """直接 API 显式 task_id / 已持久化 snapshot：allow_hidden=True 可放行。"""
    monkeypatch.setattr(
        "services.media_generation_preference_service.UnifiedConfigRegistry.get_by_id",
        lambda task_id: _config(
            task_id,
            category=TaskCategory.IMAGE_EDIT,
            hidden=True,
        ),
    )
    config = MediaGenerationPreferenceService.validate_model(
        11,
        MediaGenerationType.IMAGE,
        MediaGenerationMode.IMAGE_EDIT,
        allow_hidden=True,
    )
    assert config.id == 11


def test_qwen_multi_angle_image_edit_allowed_with_allow_hidden(monkeypatch):
    """多角度等隐藏内部模型：偏好不可选，直接 image-edit 校验（allow_hidden）可放行。"""
    config = _config(
        category=TaskCategory.IMAGE_EDIT,
        hidden=True,
    )
    monkeypatch.setattr(
        "services.media_generation_preference_service.UnifiedConfigRegistry.get_by_id",
        lambda task_id: config,
    )

    with pytest.raises(MediaGenerationPreferenceError) as exc_info:
        MediaGenerationPreferenceService.validate_model(
            config.id,
            MediaGenerationType.IMAGE,
            MediaGenerationMode.IMAGE_EDIT,
        )
    assert exc_info.value.code == MediaGenerationErrorCode.MODEL_HIDDEN

    resolved = MediaGenerationPreferenceService.validate_model(
        config.id,
        MediaGenerationType.IMAGE,
        MediaGenerationMode.IMAGE_EDIT,
        allow_hidden=True,
    )
    assert resolved.id == config.id


def test_reference_only_model_rejected_for_image_to_video_slot(monkeypatch):
    """Vidu-Q2 等仅 multi_reference 的模型不能写入图生视频槽位。"""
    config = _config(
        category=TaskCategory.IMAGE_TO_VIDEO,
        supported_image_modes=[ImageMode.MULTI_REFERENCE],
    )
    monkeypatch.setattr(
        "services.media_generation_preference_service.UnifiedConfigRegistry.get_by_id",
        lambda task_id: config,
    )
    with pytest.raises(MediaGenerationPreferenceError) as exc_info:
        MediaGenerationPreferenceService.validate_model(
            config.id,
            MediaGenerationType.VIDEO,
            MediaGenerationMode.IMAGE_TO_VIDEO,
        )
    assert exc_info.value.code == MediaGenerationErrorCode.MODEL_INPUT_UNSUPPORTED


def test_vidu_q2_cannot_be_saved_as_image_to_video_preference(monkeypatch):
    """仅 multi_reference 的模型（如 Vidu-Q2）：图生视频槽位拒绝，参考生视频放行。"""
    config = _config(
        category=TaskCategory.IMAGE_TO_VIDEO,
        supported_image_modes=[ImageMode.MULTI_REFERENCE],
    )
    monkeypatch.setattr(
        "services.media_generation_preference_service.UnifiedConfigRegistry.get_by_id",
        lambda task_id: config,
    )
    assert ImageMode.FIRST_LAST_FRAME not in (config.supported_image_modes or [])
    with pytest.raises(MediaGenerationPreferenceError) as exc_info:
        MediaGenerationPreferenceService.validate_model(
            config.id,
            MediaGenerationType.VIDEO,
            MediaGenerationMode.IMAGE_TO_VIDEO,
        )
    assert exc_info.value.code == MediaGenerationErrorCode.MODEL_INPUT_UNSUPPORTED
    resolved = MediaGenerationPreferenceService.validate_model(
        config.id,
        MediaGenerationType.VIDEO,
        MediaGenerationMode.REFERENCE_TO_VIDEO,
        image_mode=ImageMode.MULTI_REFERENCE,
    )
    assert resolved.id == config.id


def test_first_last_with_ref_requires_reference_video_capability(monkeypatch):
    config = _config(
        category=TaskCategory.IMAGE_TO_VIDEO,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME, ImageMode.MULTI_REFERENCE],
    )
    monkeypatch.setattr(
        "services.media_generation_preference_service.UnifiedConfigRegistry.get_by_id",
        lambda task_id: config,
    )
    resolved = MediaGenerationPreferenceService.validate_model(
        config.id,
        MediaGenerationType.VIDEO,
        MediaGenerationMode.REFERENCE_TO_VIDEO,
        image_mode="first_last_with_ref",
    )
    assert resolved is config


def test_save_profile_writes_only_its_surface_slot(monkeypatch):
    config = _config()
    writes = []
    monkeypatch.setattr(
        "services.media_generation_preference_service.UnifiedConfigRegistry.get_by_id",
        lambda task_id: config,
    )
    monkeypatch.setattr(
        "services.media_generation_preference_service.UserPreferencesModel.upsert",
        lambda *args: writes.append(args),
    )
    saved = MediaGenerationPreferenceService.save_profile(
        1,
        2,
        MediaGenerationSurface.STORYBOARD_CLI,
        MediaGenerationType.IMAGE,
        MediaGenerationMode.TEXT_TO_IMAGE,
        {"task_id": config.id, "ratio": "16:9", "ignored": "value"},
    )
    assert saved["task_id"] == config.id
    assert "ignored" not in saved
    assert writes[0][2] == "media_pref.storyboard_cli.image.text_to_image"


def test_default_model_skips_unavailable_driver(monkeypatch):
    """默认模型解析必须过滤驱动不可用的模型。

    事故：storyboard_cli 参考视频无偏好时 default_model 按 (sort_order, id) 选中
    vidu_q2（sort 与 grok/minimax_h3_reference 并列 36，id 19 最小），但该环境
    vidu.token 未配置、驱动永远实例化失败，导致智能体提交扣费后 worker 才失败退款。
    """
    multi_ref = [ImageMode.MULTI_REFERENCE]
    unavailable = _config(
        19,
        category=TaskCategory.IMAGE_TO_VIDEO,
        supported_image_modes=multi_ref,
    )
    available = _config(
        27,
        category=TaskCategory.IMAGE_TO_VIDEO,
        supported_image_modes=multi_ref,
    )
    monkeypatch.setattr(
        "services.media_generation_preference_service.UnifiedConfigRegistry.get_by_category",
        lambda category: [unavailable, available],
    )
    monkeypatch.setattr(
        "services.media_generation_preference_service.UnifiedConfigRegistry.get_by_id",
        lambda task_id: {19: unavailable, 27: available}[task_id],
    )
    driver_status = {"19": {"available": False, "missing_configs": ["Vidu API Token"]}}
    fake_factory = SimpleNamespace(
        _registered_drivers={"x": object()},
        get_driver_availability=lambda: driver_status,
        is_task_available=staticmethod(
            lambda task_id, status: (status or {}).get(str(task_id), {}).get("available") is not False
        ),
    )
    monkeypatch.setitem(
        __import__("sys").modules,
        "task.visual_drivers.driver_factory",
        SimpleNamespace(VideoDriverFactory=fake_factory),
    )

    config = MediaGenerationPreferenceService.default_model(
        MediaGenerationType.VIDEO,
        MediaGenerationMode.REFERENCE_TO_VIDEO,
    )
    assert config.id == 27


def test_default_model_keeps_legacy_order_when_drivers_unregistered(monkeypatch):
    """驱动未注册（单测/脚本等非 server 进程）时保持原行为：不过滤、按排序取第一个。"""
    first = _config(
        19,
        category=TaskCategory.IMAGE_TO_VIDEO,
        supported_image_modes=[ImageMode.MULTI_REFERENCE],
    )
    second = _config(
        27,
        category=TaskCategory.IMAGE_TO_VIDEO,
        supported_image_modes=[ImageMode.MULTI_REFERENCE],
    )
    monkeypatch.setattr(
        "services.media_generation_preference_service.UnifiedConfigRegistry.get_by_category",
        lambda category: [first, second],
    )
    monkeypatch.setattr(
        "services.media_generation_preference_service.UnifiedConfigRegistry.get_by_id",
        lambda task_id: {19: first, 27: second}[task_id],
    )
    fake_factory = SimpleNamespace(_registered_drivers={})
    monkeypatch.setitem(
        __import__("sys").modules,
        "task.visual_drivers.driver_factory",
        SimpleNamespace(VideoDriverFactory=fake_factory),
    )

    config = MediaGenerationPreferenceService.default_model(
        MediaGenerationType.VIDEO,
        MediaGenerationMode.REFERENCE_TO_VIDEO,
    )
    assert config.id == 19


def test_default_model_prefers_value_track(monkeypatch):
    """无偏好默认解析与前端 59009cf3 同口径：目录性价比档优先于 sort_order。

    事故：图生视频 sort_order 最小是 LTX2.3(30)，服务端首次初始化偏好时按
    sort_order 落库 LTX2.3，从此短路前端 track='value'（MiniMax H3）兜底。
    """
    ltx = _config(
        20,
        category=TaskCategory.IMAGE_TO_VIDEO,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME],
        short_key="ltx2_3",
    )
    h3 = _config(
        34,
        category=TaskCategory.IMAGE_TO_VIDEO,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME],
        short_key="minimax_h3",
    )
    monkeypatch.setattr(
        "services.media_generation_preference_service.UnifiedConfigRegistry.get_by_category",
        lambda category: [ltx, h3],
    )
    monkeypatch.setattr(
        "services.media_generation_preference_service.UnifiedConfigRegistry.get_by_id",
        lambda task_id: {20: ltx, 34: h3}[task_id],
    )
    fake_factory = SimpleNamespace(_registered_drivers={})
    monkeypatch.setitem(
        __import__("sys").modules,
        "task.visual_drivers.driver_factory",
        SimpleNamespace(VideoDriverFactory=fake_factory),
    )

    config = MediaGenerationPreferenceService.default_model(
        MediaGenerationType.VIDEO,
        MediaGenerationMode.IMAGE_TO_VIDEO,
    )
    assert config.id == 34


def test_default_model_falls_back_when_value_track_missing(monkeypatch):
    """目录性价比档无命中（模型缺失/下线）时回退 sort_order 第一。"""
    first = _config(
        20,
        category=TaskCategory.IMAGE_TO_VIDEO,
        supported_image_modes=[ImageMode.FIRST_LAST_FRAME],
        short_key="ltx2_3",
    )
    monkeypatch.setattr(
        "services.media_generation_preference_service.UnifiedConfigRegistry.get_by_category",
        lambda category: [first],
    )
    monkeypatch.setattr(
        "services.media_generation_preference_service.UnifiedConfigRegistry.get_by_id",
        lambda task_id: first,
    )
    fake_factory = SimpleNamespace(_registered_drivers={})
    monkeypatch.setitem(
        __import__("sys").modules,
        "task.visual_drivers.driver_factory",
        SimpleNamespace(VideoDriverFactory=fake_factory),
    )

    config = MediaGenerationPreferenceService.default_model(
        MediaGenerationType.VIDEO,
        MediaGenerationMode.IMAGE_TO_VIDEO,
    )
    assert config.id == 20


@pytest.mark.parametrize(
    ("image_mode", "image_count", "has_ref_av", "expected"),
    [
        # auto / 空值：按素材形态归一化
        (ImageMode.AUTO, 0, False, ImageMode.FIRST_LAST_FRAME),
        (ImageMode.AUTO, 1, False, ImageMode.FIRST_LAST_FRAME),
        (ImageMode.AUTO, 2, False, ImageMode.FIRST_LAST_FRAME),
        (ImageMode.AUTO, 3, False, ImageMode.MULTI_REFERENCE),
        (ImageMode.AUTO, 1, True, ImageMode.MULTI_REFERENCE),
        (None, 2, False, ImageMode.FIRST_LAST_FRAME),
        ("", 3, False, ImageMode.MULTI_REFERENCE),
        # 显式 first_last_frame 与素材硬约束冲突时纠正为 multi_reference
        (ImageMode.FIRST_LAST_FRAME, 3, False, ImageMode.MULTI_REFERENCE),
        (ImageMode.FIRST_LAST_FRAME, 1, True, ImageMode.MULTI_REFERENCE),
        (ImageMode.FIRST_LAST_FRAME, 2, False, ImageMode.FIRST_LAST_FRAME),
        # 其余显式值原样透传
        (ImageMode.MULTI_REFERENCE, 1, False, ImageMode.MULTI_REFERENCE),
        (ImageMode.FIRST_LAST_WITH_REF, 2, False, ImageMode.FIRST_LAST_WITH_REF),
        # 大小写与空白归一化
        ("  AUTO ", 2, False, ImageMode.FIRST_LAST_FRAME),
    ],
)
def test_resolve_image_mode_for_materials(image_mode, image_count, has_ref_av, expected):
    assert MediaGenerationPreferenceService.resolve_image_mode_for_materials(
        image_mode, image_count, has_ref_av
    ) == expected
