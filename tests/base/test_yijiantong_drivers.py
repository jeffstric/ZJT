"""智剧一键通（任务式托管 API）H3 四能力驱动：provider 归属、素材钩子复用、契约 payload、
提交/轮询错误分类、注册链路。

传输层 = POST {base}/v1/h3/tasks + GET {base}/v1/h3/tasks/{task_id}（契约见docs/drivers/
《对外接口文档-智剧一键通H3视频接口.md》），素材逻辑复用仙宫云子类（与 AutoDL Pro 同构的
多重继承），本文件验证：① 归属与注册正确 ② 素材钩子零复制 ③ 四能力 payload 槽位正确
④ 提交/轮询的状态与错误分类符合契约 ⑤ base_url 留空时明确报错（不静默打兜底域名）。
"""
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import requests

from config.constant import (
    DRIVER_IMPLEMENTATION_MAPPING,
    SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS,
    YIJIANTONG_REALISM_LORA_CAPABILITIES,
    YIJIANTONG_REALISM_LORA_FIELD,
    YIJIANTONG_REALISM_LORA_STRENGTH_MAX,
    YIJIANTONG_TASK_MAX_AGE_SECONDS,
)
from config.unified_config import (
    ALL_TASK_CONFIGS,
    DriverImplementation,
    DriverImplementationId,
    DriverKey,
    IMPLEMENTATION_TO_ID,
    TaskProvider,
    TaskTypeId,
)
from task.pipeline_drivers.h3_prompt_optimize_util import _HYBRID_KEYFRAME_REF_IMPLEMENTATIONS
from task.visual_drivers.driver_factory import VideoDriverFactory, register_all_drivers
from task.visual_drivers.minimax_h3_i2v_xiangongyun_v1_driver import MinimaxH3I2vXiangongyunV1Driver
from task.visual_drivers.minimax_h3_keyframe_ref_xiangongyun_v1_driver import (
    MinimaxH3KeyframeRefXiangongyunV1Driver,
)
from task.visual_drivers.minimax_h3_xiangongyun_v1_driver import MinimaxH3ReferenceXiangongyunV1Driver
from task.visual_drivers.minimax_h3_yijiantong_v1_driver import (
    MinimaxH3CharReplaceYijiantongV1Driver,
    MinimaxH3I2vYijiantongV1Driver,
    MinimaxH3KeyframeRefYijiantongV1Driver,
    MinimaxH3ReferenceYijiantongV1Driver,
    MinimaxH3YijiantongBaseDriver,
)

DRIVER_MODULE = "task.visual_drivers.minimax_h3_yijiantong_v1_driver"
BASE_URL = "https://yijiantong.example.com"

ALL_DRIVERS = [
    MinimaxH3ReferenceYijiantongV1Driver,
    MinimaxH3I2vYijiantongV1Driver,
    MinimaxH3KeyframeRefYijiantongV1Driver,
    MinimaxH3CharReplaceYijiantongV1Driver,
]


@pytest.fixture(autouse=True)
def _clear_submit_anchors():
    """提交锚点挂在类上（跨实例共享），测试间必须清零防串味。"""
    MinimaxH3YijiantongBaseDriver._SUBMIT_ANCHORS.clear()
    yield
    MinimaxH3YijiantongBaseDriver._SUBMIT_ANCHORS.clear()


def make_driver(cls=MinimaxH3ReferenceYijiantongV1Driver, base_url=BASE_URL):
    """绕过 __init__（避免触发配置校验/DB），直接注入依赖"""
    driver = cls.__new__(cls)
    driver._api_key = "test-key"
    driver._base_url = base_url
    driver._timeout = 30
    driver._config = {}
    driver._test_mode_enabled = False
    driver._mock_video_url = None
    driver.logger = MagicMock()
    return driver


def make_ai_tool(**overrides):
    base = {
        "id": 1,
        "type": 37,
        "image_path": None,
        "image_path_2": None,
        "reference_images": None,
        "audio_path": None,
        "video_path": None,
        "prompt": "两个人在跳舞",
        "duration": 8,
        "ratio": "9:16",
        "extra_config": '{"image_mode": "multi_reference", "video_resolution": "720P"}',
        "message": None,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _http_error(status_code, body=None):
    response = MagicMock()
    response.status_code = status_code
    response.json = lambda: (body if body is not None else {})
    error = requests.exceptions.HTTPError(f"{status_code} error")
    error.response = response
    return error


def _patch_public_urls():
    """素材转公网 URL：统一返回假 CDN 地址，不触碰七牛"""
    return (
        patch.object(
            MinimaxH3YijiantongBaseDriver,
            "_to_public_image_url",
            side_effect=lambda path, desc: (f"https://cdn.example/{path}", None),
        ),
        patch.object(
            MinimaxH3YijiantongBaseDriver,
            "_to_public_media_url",
            side_effect=lambda path, desc: (f"https://cdn.example/{path}", None),
        ),
    )


def _build_request(driver, ai_tool):
    image_patch, media_patch = _patch_public_urls()
    with image_patch, media_patch:
        return driver.build_create_request(ai_tool)


# ==================== provider 归属 / 注册链路 ====================

@pytest.mark.parametrize(
    "driver_class, capability",
    [
        (MinimaxH3ReferenceYijiantongV1Driver, "reference_to_video"),
        (MinimaxH3I2vYijiantongV1Driver, "first_last_frame"),
        (MinimaxH3KeyframeRefYijiantongV1Driver, "keyframe_reference"),
        (MinimaxH3CharReplaceYijiantongV1Driver, "character_replace"),
    ],
    ids=["ref2v", "i2v", "kfref", "char_replace"],
)
def test_provider_identity(driver_class, capability):
    assert driver_class._PROVIDER == "yijiantong"
    assert driver_class._CONFIG_PREFIX == "yijiantong"
    assert driver_class._PROVIDER_LABEL == "智剧一键通"
    assert driver_class._ALERT_PREFIX == "YIJIANTONG"
    assert driver_class._CAPABILITY == capability


def test_materials_hooks_reused_from_xiangongyun():
    """前三个能力的**素材钩子**必须零复制复用仙宫云子类（与 AutoDL Pro 同构）。

    兼容性钩子 ref2v / i2v 有意覆盖（契约不收参考视频），但必须先 super() 走仙宫云钩子、
    不能遮蔽它的校验（见 test_i2v_rejects_reference_video_and_keeps_first_frame_check）；
    kfref 的仙宫云钩子本来就拒视频，智剧一键通 kfref 保持零复制。
    """
    assert (
        MinimaxH3ReferenceYijiantongV1Driver._prepare_materials
        is MinimaxH3ReferenceXiangongyunV1Driver._prepare_materials
    )
    assert (
        MinimaxH3I2vYijiantongV1Driver._prepare_materials
        is MinimaxH3I2vXiangongyunV1Driver._prepare_materials
    )
    assert (
        MinimaxH3KeyframeRefYijiantongV1Driver._prepare_materials
        is MinimaxH3KeyframeRefXiangongyunV1Driver._prepare_materials
    )
    assert (
        MinimaxH3KeyframeRefYijiantongV1Driver.validate_input_compatibility
        is MinimaxH3KeyframeRefXiangongyunV1Driver.validate_input_compatibility
    )
    assert (
        MinimaxH3ReferenceYijiantongV1Driver.validate_input_compatibility
        is not MinimaxH3ReferenceXiangongyunV1Driver.validate_input_compatibility
    )
    assert (
        MinimaxH3I2vYijiantongV1Driver.validate_input_compatibility
        is not MinimaxH3I2vXiangongyunV1Driver.validate_input_compatibility
    )


def test_hybrid_keyframe_ref_registered_for_prompt_variant():
    """混合 KFRef 实现方必须登记，否则提示词变体分派（锁帧/全参考）会错"""
    assert DriverImplementation.MINIMAX_H3_KEYFRAME_REF_YIJIANTONG_V1 in _HYBRID_KEYFRAME_REF_IMPLEMENTATIONS


def test_registration_chain():
    register_all_drivers()
    expected = {
        DriverImplementation.MINIMAX_H3_REFERENCE_YIJIANTONG_V1: DriverImplementationId.MINIMAX_H3_REFERENCE_YIJIANTONG_V1,
        DriverImplementation.MINIMAX_H3_I2V_YIJIANTONG_V1: DriverImplementationId.MINIMAX_H3_I2V_YIJIANTONG_V1,
        DriverImplementation.MINIMAX_H3_KEYFRAME_REF_YIJIANTONG_V1: DriverImplementationId.MINIMAX_H3_KEYFRAME_REF_YIJIANTONG_V1,
        DriverImplementation.MINIMAX_H3_CHAR_REPLACE_YIJIANTONG_V1: DriverImplementationId.MINIMAX_H3_CHAR_REPLACE_YIJIANTONG_V1,
    }
    for impl_name, impl_id in expected.items():
        assert VideoDriverFactory.is_driver_registered(impl_name), impl_name
        assert IMPLEMENTATION_TO_ID[impl_name] == impl_id

    # ID 段：151-154（接 Wan3.0 AutoDL 138-150 之后；138-141 已被上游占用）
    assert DriverImplementationId.MINIMAX_H3_REFERENCE_YIJIANTONG_V1 == 151
    assert DriverImplementationId.MINIMAX_H3_I2V_YIJIANTONG_V1 == 152
    assert DriverImplementationId.MINIMAX_H3_KEYFRAME_REF_YIJIANTONG_V1 == 153
    assert DriverImplementationId.MINIMAX_H3_CHAR_REPLACE_YIJIANTONG_V1 == 154

    # 任务挂载
    tasks = {config.id: config for config in ALL_TASK_CONFIGS}
    assert DriverImplementation.MINIMAX_H3_I2V_YIJIANTONG_V1 in tasks[TaskTypeId.MINIMAX_H3_IMAGE_TO_VIDEO].implementations
    ref_impls = tasks[TaskTypeId.MINIMAX_H3_REFERENCE_TO_VIDEO].implementations
    assert DriverImplementation.MINIMAX_H3_REFERENCE_YIJIANTONG_V1 in ref_impls
    assert DriverImplementation.MINIMAX_H3_KEYFRAME_REF_YIJIANTONG_V1 in ref_impls
    assert DriverImplementation.MINIMAX_H3_CHAR_REPLACE_YIJIANTONG_V1 in tasks[TaskTypeId.VIDEO_CHARACTER_REPLACE].implementations

    # 管理页分组映射（漏改则「实现方管理」不显示）
    assert DriverImplementation.MINIMAX_H3_I2V_YIJIANTONG_V1 in DRIVER_IMPLEMENTATION_MAPPING[DriverKey.MINIMAX_H3_IMAGE_TO_VIDEO]
    ref_mapping = DRIVER_IMPLEMENTATION_MAPPING[DriverKey.MINIMAX_H3_REFERENCE_TO_VIDEO]
    assert DriverImplementation.MINIMAX_H3_REFERENCE_YIJIANTONG_V1 in ref_mapping
    assert DriverImplementation.MINIMAX_H3_KEYFRAME_REF_YIJIANTONG_V1 in ref_mapping

    # 任务式托管 API：不得进自托管实例池集合（否则会被双队列/拥堵回队逻辑误伤）
    for impl_id in expected.values():
        assert impl_id not in SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS


def test_implementation_configs_use_yijiantong_provider():
    from config.unified_config import ALL_IMPLEMENTATIONS

    configs = {item.name: item for item in ALL_IMPLEMENTATIONS}
    for name in (
        DriverImplementation.MINIMAX_H3_REFERENCE_YIJIANTONG_V1,
        DriverImplementation.MINIMAX_H3_I2V_YIJIANTONG_V1,
        DriverImplementation.MINIMAX_H3_KEYFRAME_REF_YIJIANTONG_V1,
        DriverImplementation.MINIMAX_H3_CHAR_REPLACE_YIJIANTONG_V1,
    ):
        config = configs[name]
        assert config.provider == TaskProvider.YIJIANTONG
        # 只依赖密钥：base_url 不作为可见性门控
        assert config.required_config_keys == ["yijiantong.api_key"]


# ==================== 契约 payload 组装 ====================

def test_ref2v_payload_slots_and_dimensions():
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    ai_tool = make_ai_tool(
        reference_images='["a.png", "b.png"]',
        audio_path="v1.mp3,v2.mp3",
        # 有对白才上传音频（音色参考必须绑台词）
        prompt='她笑着说"今天天气真好"',
    )
    request = _build_request(driver, ai_tool)

    assert request["url"] == f"{BASE_URL}/v1/h3/tasks"
    assert request["method"] == "POST"
    assert request["headers"]["Authorization"] == "Bearer test-key"
    # 幂等键 = 我方任务行 id
    assert request["headers"]["Idempotency-Key"] == "zjt-1"

    payload = request["json"]
    assert payload["capability"] == "reference_to_video"
    assert payload["duration"] == 8
    assert payload["resolution"] == "720p"
    assert (payload["width"], payload["height"]) == (704, 1280)  # 9:16 竖屏 720p 档
    assert payload["ref_image_0"] == "https://cdn.example/a.png"
    assert payload["ref_image_1"] == "https://cdn.example/b.png"
    assert payload["ref_audio_0"] == "https://cdn.example/v1.mp3"
    assert payload["ref_audio_1"] == "https://cdn.example/v2.mp3"


def test_ref2v_skips_audio_without_dialogue():
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    ai_tool = make_ai_tool(reference_images='["a.png"]', audio_path="v1.mp3", prompt="两个人在跳舞")
    payload = _build_request(driver, ai_tool)["json"]
    assert "ref_audio_0" not in payload
    assert payload["ref_image_0"] == "https://cdn.example/a.png"


def test_ref2v_rejects_task_without_images():
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    result = driver.build_create_request(make_ai_tool(reference_images=None))
    assert result["success"] is False
    assert result["error_type"] == "USER"
    assert result["retry"] is False


def test_i2v_payload_first_frame_only():
    driver = make_driver(MinimaxH3I2vYijiantongV1Driver)
    ai_tool = make_ai_tool(
        type=34,
        image_path="first.png",
        extra_config='{"image_mode": "first_last_frame", "video_resolution": "480P"}',
    )
    payload = _build_request(driver, ai_tool)["json"]
    assert payload["capability"] == "first_last_frame"
    assert payload["first_frame"] == "https://cdn.example/first.png"
    assert "last_frame" not in payload
    assert payload["resolution"] == "480p"
    assert (payload["width"], payload["height"]) == (480, 864)


def test_i2v_payload_with_last_frame():
    driver = make_driver(MinimaxH3I2vYijiantongV1Driver)
    ai_tool = make_ai_tool(
        type=34,
        image_path="first.png,last.png",
        extra_config='{"image_mode": "first_last_frame", "video_resolution": "720P"}',
    )
    payload = _build_request(driver, ai_tool)["json"]
    assert payload["first_frame"] == "https://cdn.example/first.png"
    assert payload["last_frame"] == "https://cdn.example/last.png"


def test_ref2v_rejects_reference_video():
    """契约不收参考视频：带视频的任务不能落到智剧一键通（否则网关 400 拒 / 视频被静默丢弃）"""
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    ok, reason = driver.validate_input_compatibility(
        make_ai_tool(reference_images='["a.png"]', video_path="guide.mp4")
    )
    assert ok is False
    assert "视频" in reason
    # 无视频仍兼容（仙宫云 ref2v 钩子恒 True，本子类只叠加视频检查）
    assert driver.validate_input_compatibility(make_ai_tool(reference_images='["a.png"]'))[0] is True


def test_i2v_rejects_reference_video_and_keeps_first_frame_check():
    """i2v 子类：叠加视频检查，但不能遮蔽仙宫云钩子的「首帧必填」"""
    driver = make_driver(MinimaxH3I2vYijiantongV1Driver)
    with_video = make_ai_tool(
        type=34,
        image_path="first.png",
        video_path="guide.mp4",
        extra_config='{"image_mode": "first_last_frame", "video_resolution": "480P"}',
    )
    ok, reason = driver.validate_input_compatibility(with_video)
    assert ok is False
    assert "视频" in reason

    no_video = make_ai_tool(
        type=34,
        image_path="first.png",
        extra_config='{"image_mode": "first_last_frame", "video_resolution": "480P"}',
    )
    assert driver.validate_input_compatibility(no_video)[0] is True

    no_first = make_ai_tool(
        type=34, extra_config='{"image_mode": "first_last_frame", "video_resolution": "480P"}'
    )
    ok3, reason3 = driver.validate_input_compatibility(no_first)
    assert ok3 is False
    assert "首帧" in reason3


def test_kfref_payload_uses_positional_picture_slots():
    driver = make_driver(MinimaxH3KeyframeRefYijiantongV1Driver)
    ai_tool = make_ai_tool(
        reference_images='["p1.png", "p2.png"]',
        prompt="两个人在跳舞",
    )
    payload = _build_request(driver, ai_tool)["json"]
    assert payload["capability"] == "keyframe_reference"
    picture_keys = sorted(key for key in payload if key.startswith("picture_"))
    assert picture_keys, "至少要有 1 个图片槽"
    assert all(1 <= int(key.split("_")[1]) <= 6 for key in picture_keys)
    assert len(picture_keys) == 2


def test_char_replace_payload_slots():
    driver = make_driver(MinimaxH3CharReplaceYijiantongV1Driver)
    ai_tool = make_ai_tool(
        type=54,
        video_path="guide.mp4",
        reference_images='["role1.png", "role2.png"]',
        duration=30,  # 超上限 → 钳制到 25
        prompt="把左边的人换成参考图里的角色",
        extra_config='{"char_replace_resolution": "768p横", "params": {"subject": "person"}}',
    )
    payload = _build_request(driver, ai_tool)["json"]
    assert payload["capability"] == "character_replace"
    assert payload["duration"] == 25
    assert payload["resolution"] == "768p横"
    assert payload["ref_video"] == "https://cdn.example/guide.mp4"
    assert payload["ref_image_0"] == "https://cdn.example/role1.png"
    assert payload["ref_image_1"] == "https://cdn.example/role2.png"
    assert payload["video_subject_to_replace"] == "person"


def test_char_replace_requires_video_and_reference_images():
    driver = make_driver(MinimaxH3CharReplaceYijiantongV1Driver)
    compatible, reason = driver.validate_input_compatibility(make_ai_tool(type=54, video_path=None))
    assert compatible is False and "参考视频" in reason

    compatible, reason = driver.validate_input_compatibility(
        make_ai_tool(type=54, video_path="guide.mp4", reference_images=None)
    )
    assert compatible is False and "角色参考图" in reason

    compatible, reason = driver.validate_input_compatibility(
        make_ai_tool(type=54, video_path="guide.mp4", reference_images='["role.png"]')
    )
    assert compatible is True and reason is None


# ==================== 去油腻 LoRA（yijiantong.realism_lora_strength → realism_lora_strength）====================


def _patch_lora_config(value):
    """强度来自动态配置（提交时读取、热更新）；这里统一打桩，不碰 DB / YAML。"""
    return patch(f"{DRIVER_MODULE}.get_dynamic_config_value", return_value=value)


def test_ref2v_payload_carries_realism_lora_strength_when_enabled():
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    with _patch_lora_config(0.6) as config:
        payload = _build_request(driver, make_ai_tool(reference_images='["a.png"]'))["json"]
    assert payload["realism_lora_strength"] == 0.6
    # 读的是 yijiantong.realism_lora_strength，缺省 0（= 关闭）
    assert config.call_args.args == ("yijiantong", "realism_lora_strength")
    assert config.call_args.kwargs == {"default": 0}


def test_ref2v_realism_lora_reads_config_per_submit():
    """每次提交重新读：后台改强度后下一笔任务即生效（吃 TTL 热更新）。"""
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    with _patch_lora_config(0.6):
        first = _build_request(driver, make_ai_tool(reference_images='["a.png"]'))["json"]
    with _patch_lora_config(0):
        second = _build_request(driver, make_ai_tool(reference_images='["a.png"]'))["json"]
    assert first["realism_lora_strength"] == 0.6
    assert "realism_lora_strength" not in second


@pytest.mark.parametrize("value", [0, 0.0, -0.5, None, "", "  ", "abc", True, float("nan")])
def test_ref2v_payload_omits_realism_lora_when_disabled_or_invalid(value):
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    with _patch_lora_config(value):
        payload = _build_request(driver, make_ai_tool(reference_images='["a.png"]'))["json"]
    assert "realism_lora_strength" not in payload


def test_ref2v_realism_lora_clamped_to_max():
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    with _patch_lora_config(1.5):
        payload = _build_request(driver, make_ai_tool(reference_images='["a.png"]'))["json"]
    assert payload["realism_lora_strength"] == 1.0


@pytest.mark.parametrize("value, expected", [(1, 1.0), ("0.8", 0.8), ("1", 1.0)])
def test_ref2v_realism_lora_accepts_int_and_numeric_string(value, expected):
    """DB 行可能是 int（填 1）、YAML/后台也可能给字符串：都要能用。"""
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    with _patch_lora_config(value):
        payload = _build_request(driver, make_ai_tool(reference_images='["a.png"]'))["json"]
    assert payload["realism_lora_strength"] == expected


@pytest.mark.parametrize(
    "driver_class, ai_tool",
    [
        (
            MinimaxH3I2vYijiantongV1Driver,
            make_ai_tool(
                type=34,
                image_path="first.png",
                extra_config='{"image_mode": "first_last_frame", "video_resolution": "720P"}',
            ),
        ),
        (
            MinimaxH3KeyframeRefYijiantongV1Driver,
            make_ai_tool(reference_images='["p1.png"]'),
        ),
        (
            MinimaxH3CharReplaceYijiantongV1Driver,
            make_ai_tool(
                type=54,
                video_path="guide.mp4",
                reference_images='["role1.png"]',
                extra_config='{"char_replace_resolution": "768p竖"}',
            ),
        ),
    ],
)
def test_realism_lora_not_sent_for_unsupported_capabilities(driver_class, ai_tool):
    """契约仅参考生支持：其它能力即使配置了强度也不带该字段（带了网关直接 400）。"""
    driver = make_driver(driver_class)
    with _patch_lora_config(0.6) as config:
        payload = _build_request(driver, ai_tool)["json"]
    assert payload["capability"] != "reference_to_video"
    assert "realism_lora_strength" not in payload
    # 不支持的能力连配置都不读（省一次 DB 查询，也不会因误配产生副作用）
    config.assert_not_called()


def test_realism_lora_contract_field_name_is_pinned():
    """契约字段名与网关实现（aigc/yijiantong app/validation.py）对齐，改了必须两边一起改。"""
    assert YIJIANTONG_REALISM_LORA_FIELD == "realism_lora_strength"
    assert YIJIANTONG_REALISM_LORA_CAPABILITIES == ("reference_to_video",)
    assert YIJIANTONG_REALISM_LORA_STRENGTH_MAX == 1.0


def test_empty_base_url_fails_fast_without_uploading():
    """base_url 留空：明确报错（USER / 不重试），且不得触发素材上传"""
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver, base_url="")
    with patch.object(MinimaxH3YijiantongBaseDriver, "_to_public_image_url") as mock_upload:
        result = driver.build_create_request(make_ai_tool(reference_images='["a.png"]'))
    assert result["success"] is False
    assert result["error_type"] == "USER"
    assert result["retry"] is False
    assert "base_url" in result["error_detail"]
    mock_upload.assert_not_called()


# ==================== 提交 ====================

def test_submit_success_records_anchor():
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    ai_tool = make_ai_tool(reference_images='["a.png"]')
    image_patch, media_patch = _patch_public_urls()
    with image_patch, media_patch, patch.object(driver, "_request", return_value={"code": 0, "data": {"task_id": "t-1"}}) as mock_request:
        result = driver.submit_task(ai_tool)

    assert result == {"success": True, "project_id": "t-1"}
    assert mock_request.call_args.kwargs["headers"]["Idempotency-Key"] == "zjt-1"
    assert "t-1" in MinimaxH3YijiantongBaseDriver._SUBMIT_ANCHORS


def test_submit_test_mode_short_circuits():
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    driver._test_mode_enabled = True
    with patch.object(driver, "_request") as mock_request:
        result = driver.submit_task(make_ai_tool(reference_images='["a.png"]'))
    assert result["success"] is True
    assert result["project_id"].startswith("test-yijiantong-reference_to_video-")
    mock_request.assert_not_called()


def test_submit_rate_limited_returns_congestion():
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    ai_tool = make_ai_tool(reference_images='["a.png"]')
    image_patch, media_patch = _patch_public_urls()
    with image_patch, media_patch, patch.object(driver, "_request", side_effect=_http_error(429, {"msg": "rate limited"})):
        result = driver.submit_task(ai_tool)
    assert result["retry"] is True
    assert result["retry_reason"] == "UPSTREAM_CONGESTED"


def test_submit_bad_request_is_user_error_without_retry():
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    ai_tool = make_ai_tool(reference_images='["a.png"]')
    image_patch, media_patch = _patch_public_urls()
    with image_patch, media_patch, patch.object(driver, "_request", side_effect=_http_error(400, {"msg": "参数错误"})):
        result = driver.submit_task(ai_tool)
    assert result["success"] is False
    assert result["error_type"] == "USER"
    assert result["retry"] is False


def test_submit_upstream_5xx_is_retryable():
    """5xx 允许重试：幂等键保证供应商侧不会重复建单/重复计费"""
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    ai_tool = make_ai_tool(reference_images='["a.png"]')
    image_patch, media_patch = _patch_public_urls()
    with image_patch, media_patch, patch.object(driver, "_request", side_effect=_http_error(503, {"msg": "busy"})):
        result = driver.submit_task(ai_tool)
    assert result["retry"] is True


def test_submit_network_error_after_base_conversion_is_retryable():
    """基类 _request 把 requests 超时/连接异常转成**内置**异常后再抛：
    提交仍必须判可重试（幂等键保证安全），不能落到外层 except 变成 SYSTEM + 不重试。

    这里不打桩 driver._request，而是打桩基类底下的 requests.request，
    走真实异常转换链路（历史缺陷就是被 mock 绕过才没暴露）。
    """
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    driver.driver_name = "test-yijiantong"  # make_driver 绕过了 __init__，基类日志要用
    ai_tool = make_ai_tool(reference_images='["a.png"]')
    image_patch, media_patch = _patch_public_urls()
    for error in (requests.exceptions.Timeout("timeout"), requests.exceptions.ConnectionError("boom")):
        with image_patch, media_patch, patch(
            "task.visual_drivers.base_video_driver.requests.request", side_effect=error
        ):
            result = driver.submit_task(ai_tool)
        assert result["success"] is False
        assert result["error_type"] == "USER"
        assert result["retry"] is True


def test_submit_invalid_response_format_alerts_and_fails():
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    ai_tool = make_ai_tool(reference_images='["a.png"]')
    image_patch, media_patch = _patch_public_urls()
    with image_patch, media_patch, \
         patch.object(driver, "_request", return_value={"unexpected": True}), \
         patch.object(driver, "_send_alert") as mock_alert:
        result = driver.submit_task(ai_tool)
    assert result["error_type"] == "SYSTEM"
    assert result["retry"] is False
    mock_alert.assert_called_once()


# ==================== 轮询 ====================

def test_check_status_succeeded_returns_video_url():
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    payload = {"code": 0, "data": {"status": "SUCCEEDED", "video_url": "https://cdn.example/out.mp4"}}
    with patch.object(driver, "_request", return_value=payload):
        result = driver.check_status("t-1")
    assert result == {"status": "SUCCESS", "result_url": "https://cdn.example/out.mp4"}


def test_check_status_running_states():
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    for status in ("QUEUED", "RUNNING"):
        with patch.object(driver, "_request", return_value={"code": 0, "data": {"status": status}}):
            assert driver.check_status("t-1")["status"] == "RUNNING"


def test_check_status_failed_returns_reason():
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    payload = {
        "code": 0,
        "data": {"status": "FAILED", "error": {"code": "CONTENT_REJECTED", "message": "内容违规", "retryable": False}},
    }
    with patch.object(driver, "_request", return_value=payload):
        result = driver.check_status("t-1")
    assert result["status"] == "FAILED"
    assert result["error"] == "内容违规"
    assert result["error_type"] == "USER"


def test_check_status_transient_errors_keep_running():
    """429 / 404 / 5xx / 网络异常都保持 RUNNING，不误判死（绝对时限兜底终态）"""
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    for error in (_http_error(429), _http_error(404), _http_error(502)):
        with patch.object(driver, "_request", side_effect=error):
            assert driver.check_status("t-1")["status"] == "RUNNING"
    with patch.object(driver, "_request", side_effect=requests.exceptions.ConnectionError("boom")):
        assert driver.check_status("t-1")["status"] == "RUNNING"


def test_check_status_network_error_after_base_conversion_keeps_running():
    """同上，走真实异常转换链路：查询遇网络异常必须保持 RUNNING，
    不能落到外层 except 判死退款（历史缺陷：只捕 requests.exceptions.*，转换后永远匹配不上）。"""
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    driver.driver_name = "test-yijiantong"
    for error in (requests.exceptions.Timeout("timeout"), requests.exceptions.ConnectionError("boom")):
        with patch("task.visual_drivers.base_video_driver.requests.request", side_effect=error):
            result = driver.check_status("t-1")
        assert result["status"] == "RUNNING"


def test_check_status_success_without_video_url_fails():
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    with patch.object(driver, "_request", return_value={"code": 0, "data": {"status": "SUCCEEDED"}}), \
         patch.object(driver, "_send_alert") as mock_alert:
        result = driver.check_status("t-1")
    assert result["status"] == "FAILED"
    assert result["error_type"] == "SYSTEM"
    mock_alert.assert_called_once()


def test_check_status_absolute_age_timeout():
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver)
    MinimaxH3YijiantongBaseDriver._SUBMIT_ANCHORS["t-old"] = time.time() - YIJIANTONG_TASK_MAX_AGE_SECONDS - 1
    with patch.object(driver, "_request") as mock_request, patch.object(driver, "_send_alert"):
        result = driver.check_status("t-old")
    assert result["status"] == "FAILED"
    assert "超时" in result["error"]
    mock_request.assert_not_called()


def test_check_status_without_base_url_keeps_running():
    """base_url 被清空：不能判死（上游可能仍在跑），保持 RUNNING 等调度层兜底"""
    driver = make_driver(MinimaxH3ReferenceYijiantongV1Driver, base_url="")
    with patch.object(driver, "_request") as mock_request:
        result = driver.check_status("t-1")
    assert result["status"] == "RUNNING"
    mock_request.assert_not_called()
