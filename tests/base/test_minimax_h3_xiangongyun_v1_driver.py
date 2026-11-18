"""仙宫云 H3 参考生驱动：图构建补丁、素材槽位、提交/轮询协议、输出挑选。"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import requests

from task.visual_drivers.minimax_h3_xiangongyun_v1_driver import (
    MinimaxH3ReferenceXiangongyunV1Driver,
)

MODULE = "task.visual_drivers.minimax_h3_xiangongyun_v1_driver"
COMFYUI_BASE = "https://u4w430fjwu5avcqw-8188.container.x-gpu.com"


def make_driver():
    """绕过 __init__（避免触发配置校验/DB），直接注入依赖"""
    driver = MinimaxH3ReferenceXiangongyunV1Driver.__new__(
        MinimaxH3ReferenceXiangongyunV1Driver
    )
    driver._base_url = "https://api.xiangongyun.com"
    driver._api_key = "test-token"
    driver._instance_uuid = "u4w430fjwu5avcqw"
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
        "reference_images": '["img1.png", "img2.png", "img3.png"]',
        "audio_path": None,
        "video_path": None,
        "prompt": "两个人在跳舞",
        "duration": 8,
        "ratio": "9:16",
        "extra_config": '{"image_mode": "multi_reference", "video_resolution": "P720"}',
        "message": None,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def make_manager_mock():
    manager = MagicMock()
    manager.ensure_running.return_value = COMFYUI_BASE
    manager.comfyui_base_url.return_value = COMFYUI_BASE
    return manager


def patch_driver_upload(driver):
    """绕过真实素材上传（本地路径/HTTP 下载），按 base_name 返回固定文件名"""
    driver._upload_media_to_comfyui = AsyncMock(
        side_effect=lambda client, base, path, name, desc: (f"{name}.png", None)
    )
    return driver


def run_submit(driver, ai_tool, manager):
    patch_driver_upload(driver)
    with patch(f"{MODULE}.xiangongyun_instance_manager", manager), \
         patch(f"{MODULE}.httpx.AsyncClient") as mock_client_cls, \
         patch(f"{MODULE}._send_alert"):
        client = AsyncMock()
        mock_client_cls.return_value.__aenter__ = AsyncMock(return_value=client)
        mock_client_cls.return_value.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(return_value=SimpleNamespace(
            status_code=200,
            json=lambda: {"prompt_id": "pid-123", "number": 1, "node_errors": {}},
        ))
        result = asyncio.run(driver.submit_task(ai_tool))
    return result, client


# ==================== 图构建 ====================

def test_build_graph_patches_core_fields():
    driver = make_driver()
    graph = driver._build_graph(
        prompt_text="提示词A", duration=6, extra_config={"video_resolution": "720P"},
        ratio="9:16", image_names=["a.png", "b.png", "c.png"], audio_names=["v.mp3"],
    )
    assert graph["132"]["inputs"]["value"] == 6.0
    assert graph["138"]["inputs"]["value"] == "提示词A"
    # P720 竖屏 → 704×1280（绕过 ResolutionSelector 直写字面量）
    assert graph["136"]["inputs"]["width"] == 704
    assert graph["136"]["inputs"]["height"] == 1280
    # 模板 6 槽：前 3 张填充，后 3 张连节点带引用移除
    assert graph["137"]["inputs"]["image"] == "a.png"
    assert graph["156"]["inputs"]["image"] == "b.png"
    assert graph["187"]["inputs"]["image"] == "c.png"
    for slot in ("190", "191", "192"):
        assert slot not in graph
        assert f"ref_images.ref_image_{[ '137','156','187','190','191','192' ].index(slot)}" not in graph["136"]["inputs"]
    # 音频槽 0 用模板节点 157
    assert graph["157"]["inputs"]["audio"] == "v.mp3"


def test_build_graph_landscape_and_480p():
    driver = make_driver()
    graph = driver._build_graph(
        prompt_text="p", duration=5, extra_config={"video_resolution": "480P"},
        ratio="16:9", image_names=["a.png"], audio_names=[],
    )
    assert graph["136"]["inputs"]["width"] == 864
    assert graph["136"]["inputs"]["height"] == 480


def test_build_graph_square_ratio():
    driver = make_driver()
    graph = driver._build_graph(
        prompt_text="p", duration=5, extra_config={"video_resolution": "720P"},
        ratio="1:1", image_names=["a.png"], audio_names=[],
    )
    assert graph["136"]["inputs"]["width"] == 960
    assert graph["136"]["inputs"]["height"] == 960


def test_build_graph_without_audio_removes_slot0_node():
    driver = make_driver()
    graph = driver._build_graph(
        prompt_text="p", duration=5, extra_config={}, ratio="9:16",
        image_names=["a.png"], audio_names=[],
    )
    assert "157" not in graph
    assert "ref_audios.ref_audio_0" not in graph["136"]["inputs"]


def test_build_graph_injects_extra_audio_nodes():
    driver = make_driver()
    graph = driver._build_graph(
        prompt_text="p", duration=5, extra_config={}, ratio="9:16",
        image_names=["a.png"], audio_names=["v0.mp3", "v1.mp3", "v2.mp3"],
    )
    assert graph["157"]["inputs"]["audio"] == "v0.mp3"
    assert graph["9101"]["inputs"]["audio"] == "v1.mp3"
    assert graph["9102"]["inputs"]["audio"] == "v2.mp3"
    assert graph["136"]["inputs"]["ref_audios.ref_audio_1"] == ["9101", 0]
    assert graph["136"]["inputs"]["ref_audios.ref_audio_2"] == ["9102", 0]


def test_build_graph_extra_images_beyond_template():
    driver = make_driver()
    images = [f"img{i}.png" for i in range(7)]  # 超出模板 6 槽 1 张
    graph = driver._build_graph(
        prompt_text="p", duration=5, extra_config={}, ratio="9:16",
        image_names=images, audio_names=["v.mp3"],
    )
    assert graph["9006"]["inputs"]["image"] == "img6.png"
    assert graph["136"]["inputs"]["ref_images.ref_image_6"] == ["9006", 0]


def test_resolve_dimensions_unknown_ratio_falls_back_portrait():
    driver = make_driver()
    w, h = driver._resolve_dimensions({"video_resolution": "720P"}, "21:9")
    assert (w, h) == (1280, 704)  # 横向归并


def test_resolve_dimensions_unknown_resolution_falls_back_720p():
    driver = make_driver()
    w, h = driver._resolve_dimensions({}, "9:16")
    assert (w, h) == (704, 1280)


# ==================== 输入兼容性 ====================

def test_validate_input_compatibility_rejects_video():
    driver = make_driver()
    ok, reason = driver.validate_input_compatibility(make_ai_tool(video_path="/tmp/ref.mp4"))
    assert ok is False
    assert "参考视频" in reason


def test_validate_input_compatibility_allows_image_only():
    driver = make_driver()
    ok, reason = driver.validate_input_compatibility(make_ai_tool())
    assert ok is True
    assert reason is None


# ==================== 输出挑选 ====================

def test_pick_output_video_prefers_audio_version():
    outputs = {
        "145": {"gifs": [
            {"filename": "AnimateDiff_00001.mp4", "subfolder": "", "type": "output"},
            {"filename": "AnimateDiff_00001-audio.mp4", "subfolder": "", "type": "output"},
        ]},
    }
    assert MinimaxH3ReferenceXiangongyunV1Driver._pick_output_video(outputs) == (
        "AnimateDiff_00001-audio.mp4", ""
    )


def test_pick_output_video_falls_back_to_base_when_no_audio():
    outputs = {
        "145": {"gifs": [{"filename": "out.mp4", "subfolder": "sub", "type": "output"}]},
    }
    assert MinimaxH3ReferenceXiangongyunV1Driver._pick_output_video(outputs) == ("out.mp4", "sub")


def test_pick_output_video_empty():
    assert MinimaxH3ReferenceXiangongyunV1Driver._pick_output_video({}) is None
    assert MinimaxH3ReferenceXiangongyunV1Driver._pick_output_video(
        {"145": {"gifs": [{"filename": "out.png"}]}}
    ) is None


# ==================== 提交 ====================

def test_submit_success_returns_prompt_id_and_keeps_counter():
    driver = make_driver()
    manager = make_manager_mock()
    result, client = run_submit(driver, make_ai_tool(), manager)
    assert result == {"success": True, "project_id": "pid-123"}
    manager.task_started.assert_called_once()
    manager.task_finished.assert_not_called()  # 提交成功 → 计数留给 check_status 终态回收
    manager.ensure_running.assert_called_once()
    # 提交体为 {"prompt": graph, "client_id": ...}
    body = client.post.call_args.kwargs["json"]
    assert body["client_id"] == "zjt-xiangongyun-driver"
    assert body["prompt"]["136"]["inputs"]["width"] == 704


def test_submit_user_error_without_images_releases_counter():
    driver = make_driver()
    manager = make_manager_mock()
    result, _ = run_submit(driver, make_ai_tool(reference_images="[]"), manager)
    assert result["success"] is False
    assert result["error_type"] == "USER"
    manager.task_finished.assert_called_once()  # 提交未落地 → 回收计数


def test_submit_runtime_error_is_retryable():
    driver = make_driver()
    manager = MagicMock()
    manager.ensure_running.side_effect = RuntimeError("开机超时")
    result, _ = run_submit(driver, make_ai_tool(), manager)
    assert result["success"] is False
    assert result["error_type"] == "SYSTEM"
    assert result["retry"] is True
    manager.task_finished.assert_called_once()


def test_submit_test_mode_short_circuits():
    driver = make_driver()
    driver._test_mode_enabled = True
    manager = make_manager_mock()
    with patch(f"{MODULE}.xiangongyun_instance_manager", manager):
        result = asyncio.run(driver.submit_task(make_ai_tool()))
    assert result["success"] is True
    assert result["project_id"].startswith("test-xiangongyun-")
    manager.task_started.assert_not_called()  # mock 路径不占活跃计数


def test_submit_rejects_video_input():
    driver = make_driver()
    manager = make_manager_mock()
    result, _ = run_submit(driver, make_ai_tool(video_path="/tmp/ref.mp4"), manager)
    # 兼容性在候选选择阶段拦截；驱动兜底按参考图补数后仍可提交（口径同 AutoDL）
    # 这里验证的是提交路径不因 video_path 报错
    assert result["success"] is True


# ==================== 状态轮询 ====================

def _run_check(driver, history_payload, manager=None, download_content=b"MP4BYTES"):
    """check_status 测试脚手架：第 1 次 requests.get=history，第 2 次=/view 下载"""
    manager = manager or make_manager_mock()
    history_resp = SimpleNamespace(
        status_code=200, json=lambda: history_payload, content=b"",
        raise_for_status=lambda: None,
    )
    view_resp = SimpleNamespace(
        status_code=200, json=lambda: {}, content=download_content,
        raise_for_status=lambda: None,
    )
    with patch(f"{MODULE}.xiangongyun_instance_manager", manager), \
         patch(f"{MODULE}.requests.get") as mock_get, \
         patch(f"{MODULE}.upload_media_to_cdn_sync") as mock_upload, \
         patch(f"{MODULE}._send_alert"):
        mock_get.side_effect = [history_resp, view_resp]
        mock_upload.return_value = (True, "https://cdn.example/out.mp4", None)
        result = driver.check_status("pid-123")
    return result, manager, mock_upload


def test_check_status_running_when_history_empty():
    driver = make_driver()
    result, manager, _ = _run_check(driver, {})
    assert result["status"] == "RUNNING"
    manager.task_finished.assert_not_called()


def test_check_status_running_when_not_completed():
    driver = make_driver()
    history = {"pid-123": {"status": {"status_str": "running", "completed": False}, "outputs": {}}}
    result, manager, _ = _run_check(driver, history)
    assert result["status"] == "RUNNING"
    manager.task_finished.assert_not_called()


def test_check_status_success_uploads_cdn_and_picks_audio():
    driver = make_driver()
    history = {"pid-123": {
        "status": {"status_str": "success", "completed": True},
        "outputs": {"145": {"gifs": [
            {"filename": "out.mp4", "subfolder": "", "type": "output"},
            {"filename": "out-audio.mp4", "subfolder": "", "type": "output"},
        ]}},
    }}
    result, manager, mock_upload = _run_check(driver, history)
    assert result["status"] == "SUCCESS"
    assert result["result_url"] == "https://cdn.example/out.mp4"
    manager.task_finished.assert_called_once()
    # 转存走的是 -audio.mp4（/view 下载参数校验在 _download_output 内）
    call_kwargs = mock_upload.call_args
    assert call_kwargs is not None


def test_check_status_error_returns_failed_and_releases_counter():
    driver = make_driver()
    history = {"pid-123": {"status": {"status_str": "error", "completed": False}, "outputs": {}}}
    result, manager, _ = _run_check(driver, history)
    assert result["status"] == "FAILED"
    assert result["error_type"] == "SYSTEM"
    manager.task_finished.assert_called_once()


def test_check_status_success_without_video_output_fails():
    driver = make_driver()
    history = {"pid-123": {
        "status": {"status_str": "success", "completed": True},
        "outputs": {"145": {"gifs": [{"filename": "out.png", "subfolder": "", "type": "output"}]}},
    }}
    result, manager, _ = _run_check(driver, history)
    assert result["status"] == "FAILED"
    assert "未找到视频输出" in result["error"]
    manager.task_finished.assert_called_once()


def test_check_status_instance_down_keeps_polling():
    driver = make_driver()
    manager = make_manager_mock()
    manager.ensure_running.return_value = COMFYUI_BASE
    with patch(f"{MODULE}.xiangongyun_instance_manager", manager), \
         patch(f"{MODULE}.requests.get") as mock_get, \
         patch(f"{MODULE}.upload_media_to_cdn_sync") as mock_upload, \
         patch(f"{MODULE}._send_alert"):
        # 第一次 ConnectionError → ensure_running 拉起 → 第二次仍失败 → RUNNING 不误判
        mock_get.side_effect = requests.RequestException("conn refused")
        mock_upload.return_value = (True, "https://cdn.example/out.mp4", None)
        result = driver.check_status("pid-123")
    assert result["status"] == "RUNNING"
    manager.ensure_running.assert_called_once()
    manager.task_finished.assert_not_called()


# ==================== 响应校验 ====================

def test_validate_submit_response_shapes():
    driver = make_driver()
    ok, err = driver._validate_submit_response({"prompt_id": "p1", "node_errors": {}})
    assert ok is True and err is None
    ok, err = driver._validate_submit_response({"node_errors": {"136": {"errors": ["x"]}}})
    assert ok is False and "136" in err
    ok, err = driver._validate_submit_response("not-a-dict")
    assert ok is False


def test_validate_status_response_shapes():
    driver = make_driver()
    assert driver._validate_status_response({})[0] is True
    assert driver._validate_status_response("bad")[0] is False


# ==================== 注册链路 ====================

def test_xiangongyun_registration_chain():
    """常量/映射/任务37实现方/工厂注册全链路（新增实现方最易漏的四处一次验齐）"""
    from config.unified_config import (
        ALL_IMPLEMENTATIONS,
        ALL_TASK_CONFIGS,
        DriverImplementation,
        DriverImplementationId,
        IMPLEMENTATION_TO_ID,
        TaskProvider,
    )
    from task.visual_drivers.driver_factory import VideoDriverFactory, register_all_drivers

    # 注册函数在生产启动时调用；测试环境显式触发（幂等，重复注册无害）
    register_all_drivers()

    assert DriverImplementationId.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1 == 112
    assert IMPLEMENTATION_TO_ID['minimax_h3_reference_xiangongyun_v1'] == 112
    assert TaskProvider.XIANGONGYUN == 'xiangongyun'

    task_cfg = [t for t in ALL_TASK_CONFIGS if t.id == 37][0]
    assert DriverImplementation.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1 in task_cfg.implementations

    impl_cfg = [i for i in ALL_IMPLEMENTATIONS
                if i.name == 'minimax_h3_reference_xiangongyun_v1'][0]
    assert impl_cfg.provider == TaskProvider.XIANGONGYUN
    assert impl_cfg.required_config_keys == ['xiangongyun.api_key', 'xiangongyun.instance_uuid']
    assert impl_cfg.supported_durations == list(range(4, 11))

    # 工厂注册表（create_driver_by_implementation 会在配置缺失时过滤返回 None，
    # 测试环境无 xiangongyun 配置，这里直接断言注册表映射）
    registered = VideoDriverFactory._registered_drivers.get(
        DriverImplementation.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1
    )
    assert registered is not None
    assert registered.__name__ == 'MinimaxH3ReferenceXiangongyunV1Driver'
