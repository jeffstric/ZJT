"""仙宫云 H3 参考生驱动：图构建补丁、素材槽位、提交/轮询协议、输出挑选、判死链路。"""
import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import requests

from task.visual_drivers.comfyui_instance_pool import InstancePoolBusyError
from task.visual_drivers.minimax_h3_xiangongyun_v1_driver import (
    MinimaxH3ReferenceXiangongyunV1Driver,
)
import task.visual_drivers.xiangongyun_comfy_base_driver as base_driver_module
import task.visual_drivers.self_hosted_comfy_base_driver as mech_driver_module
from task.visual_drivers.xiangongyun_comfy_base_driver import XiangongyunComfyBaseDriver

# 提交/轮询/转存机制位于公共基类模块，httpx/requests/实例管理器等符号 patch 一律指向基类
MODULE = "task.visual_drivers.xiangongyun_comfy_base_driver"
MECH_MODULE = "task.visual_drivers.self_hosted_comfy_base_driver"
INSTANCE_UUID = "u4w430fjwu5avcqw"
COMFYUI_BASE = f"https://{INSTANCE_UUID}-8188.container.x-gpu.com"


@pytest.fixture(autouse=True)
def _clear_driver_observations():
    """判死观测状态挂在驱动类上（跨实例共享），测试间必须清零防串味。"""
    XiangongyunComfyBaseDriver._MISSING_OBSERVATIONS.clear()
    XiangongyunComfyBaseDriver._UNREACHABLE_OBSERVATIONS.clear()
    XiangongyunComfyBaseDriver._SUBMIT_ANCHORS.clear()
    yield
    XiangongyunComfyBaseDriver._MISSING_OBSERVATIONS.clear()
    XiangongyunComfyBaseDriver._UNREACHABLE_OBSERVATIONS.clear()
    XiangongyunComfyBaseDriver._SUBMIT_ANCHORS.clear()


def make_driver():
    """绕过 __init__（避免触发配置校验/DB），直接注入依赖"""
    driver = MinimaxH3ReferenceXiangongyunV1Driver.__new__(
        MinimaxH3ReferenceXiangongyunV1Driver
    )
    driver._base_url = "https://api.xiangongyun.com"
    driver._api_key = "test-token"
    driver._instance_uuid = INSTANCE_UUID
    driver._timeout = 30
    driver._config = {}
    driver._test_mode_enabled = False
    driver._mock_video_url = None
    driver._task_key = None
    driver._bound_instance_id = None
    driver._binding_error = None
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


def make_manager_mock(instance_status="running"):
    manager = MagicMock()
    manager.acquire_instance.return_value = (INSTANCE_UUID, COMFYUI_BASE)
    manager.pool_members.return_value = [SimpleNamespace(instance_id=INSTANCE_UUID)]
    manager.task_binding.return_value = INSTANCE_UUID
    manager.comfyui_base_url.return_value = COMFYUI_BASE
    manager.ensure_instance_running.return_value = COMFYUI_BASE
    manager.query_instance_status.return_value = instance_status
    return manager


def patch_driver_upload(driver):
    """绕过真实素材上传（本地路径/HTTP 下载），按 base_name 返回固定文件名"""
    driver._upload_media_to_comfyui = AsyncMock(
        side_effect=lambda client, base, path, name, desc: (f"{name}.png", None, None)
    )
    return driver


def run_submit(driver, ai_tool, manager, post_side_effect=None):
    patch_driver_upload(driver)
    with patch(f"{MODULE}.xiangongyun_instance_manager", manager), \
         patch(f"{MECH_MODULE}.httpx.AsyncClient") as mock_client_cls, \
         patch(f"{MECH_MODULE}.AIToolsModel.update_only_fields", return_value=1), \
         patch(f"{MECH_MODULE}._send_alert"):
        client = AsyncMock()
        mock_client_cls.return_value.__aenter__ = AsyncMock(return_value=client)
        mock_client_cls.return_value.__aexit__ = AsyncMock(return_value=False)
        success_response = SimpleNamespace(
            status_code=200,
            json=lambda: {"prompt_id": "pid-123", "number": 1, "node_errors": {}},
        )
        client.post = AsyncMock(
            side_effect=post_side_effect if post_side_effect is not None else None,
            return_value=success_response,
        )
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


def test_build_graph_injects_video_slots():
    driver = make_driver()
    graph = driver._build_graph(
        prompt_text="p", duration=5, extra_config={}, ratio="9:16",
        image_names=["a.png"], audio_names=[],
        video_names=["v0.mp4", "v1.mp4", "v2.mp4"],
    )
    assert graph["196"]["inputs"]["video"] == "v0.mp4"
    assert graph["197"]["inputs"]["video"] == "v1.mp4"
    assert graph["198"]["inputs"]["video"] == "v2.mp4"
    assert graph["136"]["inputs"]["ref_videos.ref_video_0"] == ["196", 0]
    assert graph["136"]["inputs"]["ref_videos.ref_video_1"] == ["197", 0]
    assert graph["136"]["inputs"]["ref_videos.ref_video_2"] == ["198", 0]


def test_build_graph_without_video_removes_slots():
    driver = make_driver()
    graph = driver._build_graph(
        prompt_text="p", duration=5, extra_config={}, ratio="9:16",
        image_names=["a.png"], audio_names=[], video_names=[],
    )
    assert "196" not in graph
    assert "197" not in graph
    assert "198" not in graph
    assert "ref_videos.ref_video_0" not in graph["136"]["inputs"]
    assert "ref_videos.ref_video_1" not in graph["136"]["inputs"]
    assert "ref_videos.ref_video_2" not in graph["136"]["inputs"]


def test_build_graph_extra_videos_beyond_template():
    driver = make_driver()
    videos = [f"v{i}.mp4" for i in range(4)]  # 超出模板 3 槽 1 个
    graph = driver._build_graph(
        prompt_text="p", duration=5, extra_config={}, ratio="9:16",
        image_names=["a.png"], audio_names=[], video_names=videos,
    )
    assert graph["9203"]["inputs"]["video"] == "v3.mp4"
    assert graph["9203"]["class_type"] == "VHS_LoadVideo"
    assert graph["136"]["inputs"]["ref_videos.ref_video_3"] == ["9203", 0]


def test_build_graph_video_none_keeps_video_branch_off():
    """旧调用不传 video_names：视频分支整体跳过，模板槽原样保留（兼容 kfref 等同基类驱动）"""
    driver = make_driver()
    graph = driver._build_graph(
        prompt_text="p", duration=5, extra_config={}, ratio="9:16",
        image_names=["a.png"], audio_names=[],
    )
    assert graph["196"]["inputs"]["video"] == ""


def test_prepare_materials_parses_video_paths():
    driver = make_driver()
    ai_tool = make_ai_tool(video_path="https://cdn.example.com/a.mp4,https://cdn.example.com/b.mp4")
    prepared = driver._prepare_materials(ai_tool, {})
    ctx = prepared["context"]
    assert ctx["video_paths"] == [
        "https://cdn.example.com/a.mp4",
        "https://cdn.example.com/b.mp4",
    ]


def test_prepare_materials_caps_videos_at_max():
    driver = make_driver()
    raw = ",".join(f"https://cdn.example.com/v{i}.mp4" for i in range(5))
    prepared = driver._prepare_materials(make_ai_tool(video_path=raw), {})
    assert len(prepared["context"]["video_paths"]) == 3


def test_resolve_dimensions_unknown_ratio_falls_back_portrait():
    driver = make_driver()
    w, h = driver._resolve_dimensions({"video_resolution": "720P"}, "21:9")
    assert (w, h) == (1280, 704)  # 横向归并


def test_resolve_dimensions_unknown_resolution_falls_back_720p():
    driver = make_driver()
    w, h = driver._resolve_dimensions({}, "9:16")
    assert (w, h) == (704, 1280)


# ==================== 输入兼容性 ====================

def test_validate_input_compatibility_allows_video():
    """工作流已有 ref_videos 槽：带参考视频的任务不再判不兼容"""
    driver = make_driver()
    ok, reason = driver.validate_input_compatibility(make_ai_tool(video_path="/tmp/ref.mp4"))
    assert ok is True
    assert reason is None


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

def test_submit_success_returns_prompt_id_and_keeps_reservation():
    driver = make_driver()
    manager = make_manager_mock()
    result, client = run_submit(driver, make_ai_tool(), manager)
    assert result == {
        "success": True,
        "project_id": "pid-123",
        "instance_binding": {"provider": "xiangongyun", "instance_id": INSTANCE_UUID},
    }
    assert manager.acquire_instance.call_args.args == (1, ())
    assert callable(manager.acquire_instance.call_args.kwargs["on_reserved"])
    manager.release_instance.assert_not_called()  # 提交成功 → 留给 check_status 终态回收
    body = client.post.call_args.kwargs["json"]
    assert body["client_id"] == "zjt-xiangongyun-driver"
    assert body["prompt"]["136"]["inputs"]["width"] == 704


def test_persist_instance_binding_preserves_existing_extra_config():
    driver = make_driver()
    ai_tool = make_ai_tool()
    with patch(f"{MECH_MODULE}.AIToolsModel.update_only_fields", return_value=1) as update:
        driver._persist_instance_binding(
            ai_tool, {"image_mode": "multi_reference"}, "instance-b",
        )
    serialized = update.call_args.kwargs["extra_config"]
    assert '"image_mode": "multi_reference"' in serialized
    assert '"provider": "xiangongyun"' in serialized
    assert '"instance_id": "instance-b"' in serialized
    assert ai_tool.extra_config == serialized


def test_submit_user_error_without_images_never_acquires_instance():
    driver = make_driver()
    manager = make_manager_mock()
    result, _ = run_submit(driver, make_ai_tool(reference_images="[]"), manager)
    assert result["success"] is False
    assert result["error_type"] == "USER"
    manager.acquire_instance.assert_not_called()
    manager.release_instance.assert_not_called()


def test_submit_runtime_error_is_retryable():
    driver = make_driver()
    manager = make_manager_mock()
    manager.acquire_instance.side_effect = RuntimeError("开机超时")
    result, _ = run_submit(driver, make_ai_tool(), manager)
    assert result["success"] is False
    assert result["error_type"] == "SYSTEM"
    assert result["retry"] is True


def test_submit_test_mode_short_circuits():
    driver = make_driver()
    driver._test_mode_enabled = True
    manager = make_manager_mock()
    with patch(f"{MODULE}.xiangongyun_instance_manager", manager):
        result = asyncio.run(driver.submit_task(make_ai_tool()))
    assert result["success"] is True
    assert result["project_id"].startswith("test-xiangongyun-")
    manager.acquire_instance.assert_not_called()  # mock 路径不占活跃计数


def test_submit_accepts_video_input():
    driver = make_driver()
    manager = make_manager_mock()
    result, _ = run_submit(driver, make_ai_tool(video_path="/tmp/ref.mp4"), manager)
    # 工作流已支持参考视频槽：video_path 走上传+视频槽注入，提交正常
    assert result["success"] is True


def test_submit_connect_failure_failovers_once_and_reuploads_all_media():
    driver = make_driver()
    manager = make_manager_mock()
    manager.pool_members.return_value = [
        SimpleNamespace(instance_id="a"), SimpleNamespace(instance_id="b")
    ]
    manager.acquire_instance.side_effect = [
        ("a", "https://a.example"), ("b", "https://b.example")
    ]
    success_response = SimpleNamespace(
        status_code=200,
        json=lambda: {"prompt_id": "pid-b", "number": 1, "node_errors": {}},
    )
    result, _ = run_submit(
        driver, make_ai_tool(), manager,
        post_side_effect=[httpx.ConnectError("connect failed"), success_response],
    )
    assert result["success"] is True
    assert result["instance_binding"]["instance_id"] == "b"
    assert manager.acquire_instance.call_count == 2
    assert manager.acquire_instance.call_args_list[1].args == (1, ("a",))
    manager.report_instance_failure.assert_called_once()
    manager.release_instance.assert_called_once_with(1, "a")
    # 每个实例都重新上传 3 张参考图，而不是复用 A 的实例本地文件名。
    assert driver._upload_media_to_comfyui.await_count == 6


def test_submit_uncertain_timeout_never_failovers():
    driver = make_driver()
    manager = make_manager_mock()
    manager.pool_members.return_value = [
        SimpleNamespace(instance_id="a"), SimpleNamespace(instance_id="b")
    ]
    manager.acquire_instance.return_value = ("a", "https://a.example")
    result, _ = run_submit(
        driver, make_ai_tool(), manager,
        post_side_effect=asyncio.TimeoutError("read timeout"),
    )
    assert result["success"] is False
    assert result["retry"] is False
    assert manager.acquire_instance.call_count == 1
    manager.report_instance_failure.assert_not_called()
    manager.release_instance.assert_called_once_with(1, "a")


def test_submit_http_500_is_uncertain_and_never_failovers():
    driver = make_driver()
    manager = make_manager_mock()
    manager.pool_members.return_value = [
        SimpleNamespace(instance_id="a"), SimpleNamespace(instance_id="b")
    ]
    manager.acquire_instance.return_value = ("a", "https://a.example")
    result, _ = run_submit(
        driver, make_ai_tool(), manager,
        post_side_effect=SimpleNamespace(status_code=500, text="upstream accepted then failed"),
    )
    assert result["success"] is False
    assert manager.acquire_instance.call_count == 1
    manager.report_instance_failure.assert_not_called()
    manager.release_instance.assert_called_once_with(1, "a")


def test_submit_pool_busy_returns_congestion_without_trying_again():
    driver = make_driver()
    manager = make_manager_mock()
    manager.acquire_instance.side_effect = InstancePoolBusyError("all busy")
    result, _ = run_submit(driver, make_ai_tool(), manager)
    assert result["success"] is False
    assert result["retry"] is True
    assert result["retry_reason"] == "UPSTREAM_CONGESTED"
    assert manager.acquire_instance.call_count == 1
    manager.release_instance.assert_not_called()


# ==================== 状态轮询 ====================

def _resp(payload=None, content=b"", status_code=200):
    return SimpleNamespace(
        status_code=status_code,
        json=lambda: payload if payload is not None else {},
        content=content,
        raise_for_status=lambda: None,
    )


def _gateway_error(status_code=502):
    """构造 raise_for_status 抛出的网关 5xx（response 带 status_code 供分类）"""
    exc = requests.HTTPError(f"{status_code} Server Error")
    exc.response = SimpleNamespace(status_code=status_code)
    return exc


def _run_check(
    driver, history_payload, manager=None, download_content=b"MP4BYTES",
    queue_payload=None, download_error=None,
):
    """check_status 测试脚手架：requests.get 按 URL 分发
    /history/{id} → (无条目时) /queue → /view 下载"""
    manager = manager or make_manager_mock()
    if queue_payload is None:
        # 默认队列里仍有该任务（在跑）；missing 场景显式传空队列
        queue_payload = {"queue_running": [], "queue_pending": [[0, "pid-123", {}, {}, []]]}
    history_resp = _resp(history_payload)
    queue_resp = _resp(queue_payload)
    view_resp = _resp(content=download_content)

    def _fake_get(url, timeout=None, **kwargs):
        if "/history/" in url:
            return history_resp
        if url.endswith("/queue"):
            return queue_resp
        if download_error is not None:
            raise download_error
        return view_resp

    with patch(f"{MODULE}.xiangongyun_instance_manager", manager), \
         patch(f"{MECH_MODULE}.requests.get") as mock_get, \
         patch(f"{MECH_MODULE}.upload_media_to_cdn_sync") as mock_upload, \
         patch(f"{MECH_MODULE}._send_alert") as mock_alert:
        mock_get.side_effect = _fake_get
        mock_upload.return_value = (True, "https://cdn.example/out.mp4", None)
        result = driver.check_status("pid-123")
    return result, manager, mock_alert, mock_upload


def test_check_status_running_when_history_empty():
    """history 只收终态：无条目但仍在 /queue（排队/执行中）→ RUNNING"""
    driver = make_driver()
    result, manager, _, _ = _run_check(driver, {})
    assert result["status"] == "RUNNING"
    manager.release_instance.assert_not_called()


def test_check_status_running_when_not_completed():
    driver = make_driver()
    history = {"pid-123": {"status": {"status_str": "running", "completed": False}, "outputs": {}}}
    result, manager, _, _ = _run_check(driver, history)
    assert result["status"] == "RUNNING"
    manager.release_instance.assert_not_called()


def test_check_status_success_uploads_cdn_and_picks_audio():
    driver = make_driver()
    history = {"pid-123": {
        "status": {"status_str": "success", "completed": True},
        "outputs": {"145": {"gifs": [
            {"filename": "out.mp4", "subfolder": "", "type": "output"},
            {"filename": "out-audio.mp4", "subfolder": "", "type": "output"},
        ]}},
    }}
    result, manager, _, mock_upload = _run_check(driver, history)
    assert result["status"] == "SUCCESS"
    assert result["result_url"] == "https://cdn.example/out.mp4"
    manager.release_instance.assert_called_once()
    # 转存走的是 -audio.mp4（/view 下载参数校验在 _download_output 内）
    call_kwargs = mock_upload.call_args
    assert call_kwargs is not None


def test_check_status_download_failure_marks_result_uncertain():
    driver = make_driver()
    history = {"pid-123": {
        "status": {"status_str": "success", "completed": True},
        "outputs": {"145": {"gifs": [
            {"filename": "out.mp4", "subfolder": "", "type": "output"},
        ]}},
    }}
    result, manager, _, _ = _run_check(
        driver, history, download_error=requests.RequestException("download failed")
    )
    assert result["status"] == "FAILED"
    assert result["result_uncertain"] is True
    manager.release_instance.assert_called_once_with("pid-123", INSTANCE_UUID)


def test_check_status_error_returns_failed_and_releases_counter():
    driver = make_driver()
    history = {"pid-123": {"status": {"status_str": "error", "completed": False}, "outputs": {}}}
    result, manager, _, _ = _run_check(driver, history)
    assert result["status"] == "FAILED"
    assert result["error_type"] == "SYSTEM"
    manager.release_instance.assert_called_once()


def test_check_status_success_without_video_output_fails():
    driver = make_driver()
    history = {"pid-123": {
        "status": {"status_str": "success", "completed": True},
        "outputs": {"145": {"gifs": [{"filename": "out.png", "subfolder": "", "type": "output"}]}},
    }}
    result, manager, _, _ = _run_check(driver, history)
    assert result["status"] == "FAILED"
    assert "未找到视频输出" in result["error"]
    manager.release_instance.assert_called_once()


def test_check_status_network_glitch_keeps_polling_without_boot():
    """超时/建连失败属瞬时网络抖动：温和重试，不判死、不盲目拉起实例。"""
    driver = make_driver()
    manager = make_manager_mock()
    with patch(f"{MODULE}.xiangongyun_instance_manager", manager), \
         patch(f"{MECH_MODULE}.requests.get") as mock_get, \
         patch(f"{MECH_MODULE}.upload_media_to_cdn_sync"), \
         patch(f"{MECH_MODULE}._send_alert"):
        mock_get.side_effect = requests.Timeout("connect timeout")
        result = driver.check_status("pid-123")
    assert result["status"] == "RUNNING"
    manager.ensure_instance_running.assert_not_called()
    manager.query_instance_status.assert_not_called()  # 首轮网络抖动不查实例状态
    manager.release_instance.assert_not_called()


def test_check_status_restores_persistent_binding_after_driver_restart():
    driver = make_driver()
    manager = make_manager_mock()
    manager.pool_members.return_value = [
        SimpleNamespace(instance_id="a"), SimpleNamespace(instance_id="b")
    ]
    driver._apply_instance_binding(
        99, "pid-123", {"provider": "xiangongyun", "instance_id": "b"}
    )
    result, _, _, _ = _run_check(driver, {}, manager)
    assert result["status"] == "RUNNING"
    manager.restore_task_binding.assert_called_with(99, "b")
    manager.comfyui_base_url.assert_called_with("b")
    manager.release_instance.assert_not_called()


def test_check_status_multi_instance_without_binding_fails_instead_of_switching():
    driver = make_driver()
    manager = make_manager_mock()
    manager.task_binding.return_value = None
    manager.pool_members.return_value = [
        SimpleNamespace(instance_id="a"), SimpleNamespace(instance_id="b")
    ]
    result, _, _, _ = _run_check(driver, {}, manager)
    assert result["status"] == "FAILED"
    assert "缺少持久化实例绑定" in result["error_detail"]
    manager.ensure_instance_running.assert_not_called()


def test_check_status_removed_binding_fails_without_polling_another_instance():
    driver = make_driver()
    manager = make_manager_mock()
    manager.pool_members.return_value = [SimpleNamespace(instance_id="a")]
    driver._apply_instance_binding(
        99, "pid-123", {"provider": "xiangongyun", "instance_id": "b"}
    )
    result, _, _, _ = _run_check(driver, {}, manager)
    assert result["status"] == "FAILED"
    assert "已摘池" in result["error_detail"]
    manager.comfyui_base_url.assert_not_called()


# ==================== 轮询判死（queue+history 双查 / 网关 5xx / 绝对时限） ====================

def test_check_status_missing_first_round_stays_running():
    """queue+history 均无第 1 轮：容忍出队→写 history 竞态，继续 RUNNING"""
    driver = make_driver()
    result, manager, _, _ = _run_check(
        driver, {}, queue_payload={"queue_running": [], "queue_pending": []}
    )
    assert result["status"] == "RUNNING"
    manager.release_instance.assert_not_called()


def test_check_status_missing_two_rounds_marks_failed_and_releases():
    """queue+history 连续两轮均无 = ComfyUI 服务重启清空内存态，任务必丢 → FAILED"""
    driver = make_driver()
    empty_queue = {"queue_running": [], "queue_pending": []}
    r1, manager, mock_alert, _ = _run_check(driver, {}, queue_payload=empty_queue)
    assert r1["status"] == "RUNNING"
    r2, manager, mock_alert, _ = _run_check(driver, {}, manager=manager, queue_payload=empty_queue)
    assert r2["status"] == "FAILED"
    assert "已中断" in r2["error"]
    manager.release_instance.assert_called_once_with("pid-123", INSTANCE_UUID)
    assert mock_alert.call_args.args[0] == "XIANGONGYUN_TASK_LOST_AFTER_RESTART"


def test_check_status_gateway_5xx_running_instance_first_round_polls():
    """实例 running 但 8188 网关 502（ComfyUI 进程死）第 1 轮：确认中，不白等开机"""
    driver = make_driver()
    manager = make_manager_mock(instance_status="running")
    with patch(f"{MODULE}.xiangongyun_instance_manager", manager), \
         patch(f"{MECH_MODULE}.requests.get") as mock_get, \
         patch(f"{MECH_MODULE}.upload_media_to_cdn_sync"), \
         patch(f"{MECH_MODULE}._send_alert"):
        mock_get.side_effect = _gateway_error(502)
        result = driver.check_status("pid-123")
    assert result["status"] == "RUNNING"
    manager.ensure_instance_running.assert_not_called()  # running 实例不再 120s 就绪死等
    manager.release_instance.assert_not_called()


def test_check_status_gateway_5xx_running_instance_two_rounds_marks_failed():
    """实例 running + 网关 502 连续两轮 = ComfyUI 进程死亡不自愈 → FAILED + 告警"""
    driver = make_driver()
    manager = make_manager_mock(instance_status="running")
    with patch(f"{MODULE}.xiangongyun_instance_manager", manager), \
         patch(f"{MECH_MODULE}.requests.get") as mock_get, \
         patch(f"{MECH_MODULE}.upload_media_to_cdn_sync"), \
         patch(f"{MECH_MODULE}._send_alert") as mock_alert:
        mock_get.side_effect = _gateway_error(502)
        assert driver.check_status("pid-123")["status"] == "RUNNING"
        assert driver.check_status("pid-123")["status"] == "FAILED"
        assert mock_alert.call_args.args[0] == "XIANGONGYUN_COMFYUI_DEAD"
    manager.release_instance.assert_called_once_with("pid-123", INSTANCE_UUID)


def test_check_status_gateway_5xx_stopped_instance_marks_failed():
    """实例非 running（关机）连续两轮：在途任务随容器终止必丢 → FAILED（不再开机烧费）"""
    driver = make_driver()
    manager = make_manager_mock(instance_status="shutdown")
    with patch(f"{MODULE}.xiangongyun_instance_manager", manager), \
         patch(f"{MECH_MODULE}.requests.get") as mock_get, \
         patch(f"{MECH_MODULE}.upload_media_to_cdn_sync"), \
         patch(f"{MECH_MODULE}._send_alert") as mock_alert:
        mock_get.side_effect = _gateway_error(503)
        assert driver.check_status("pid-123")["status"] == "RUNNING"
        result = driver.check_status("pid-123")
    assert result["status"] == "FAILED"
    assert "已关机" in result["error"]
    assert mock_alert.call_args.args[0] == "XIANGONGYUN_INSTANCE_STOPPED"
    manager.ensure_instance_running.assert_not_called()
    manager.release_instance.assert_called_once_with("pid-123", INSTANCE_UUID)


def test_check_status_queue_probe_failure_keeps_polling():
    """history 无条目但 /queue 请求失败（未知）：不判死，温和重试"""
    driver = make_driver()
    manager = make_manager_mock()
    history_resp = _resp({})
    with patch(f"{MODULE}.xiangongyun_instance_manager", manager), \
         patch(f"{MECH_MODULE}.requests.get") as mock_get, \
         patch(f"{MECH_MODULE}.upload_media_to_cdn_sync"), \
         patch(f"{MECH_MODULE}._send_alert"):
        def _fake_get(url, timeout=None, **kwargs):
            if "/history/" in url:
                return history_resp
            raise requests.Timeout("queue timeout")
        mock_get.side_effect = _fake_get
        result = driver.check_status("pid-123")
    assert result["status"] == "RUNNING"
    manager.release_instance.assert_not_called()


# ==================== 关机/404 判死（2026-12-01：AutoDL 关机返回 404 而非 5xx） ====================

def test_check_status_404_running_instance_two_rounds_marks_comfyui_dead():
    """HTTP 404 = 后端无监听：实例 running 时 = ComfyUI 进程死（活着的 ComfyUI 不会 404）。"""
    driver = make_driver()
    manager = make_manager_mock(instance_status="running")
    with patch(f"{MODULE}.xiangongyun_instance_manager", manager), \
         patch(f"{MECH_MODULE}.requests.get") as mock_get, \
         patch(f"{MECH_MODULE}.upload_media_to_cdn_sync"), \
         patch(f"{MECH_MODULE}._send_alert") as mock_alert:
        mock_get.side_effect = _gateway_error(404)
        assert driver.check_status("pid-123")["status"] == "RUNNING"
        result = driver.check_status("pid-123")
    assert result["status"] == "FAILED"
    assert "已中断" in result["error"]
    assert mock_alert.call_args.args[0] == "XIANGONGYUN_COMFYUI_DEAD"
    manager.release_instance.assert_called_once_with("pid-123", INSTANCE_UUID)


def test_check_status_404_stopped_instance_marks_failed_as_shutdown():
    """HTTP 404 + 实例 shutdown（AutoDL 关机实测）：第二轮即判「实例已关机」，不再空转。"""
    driver = make_driver()
    manager = make_manager_mock(instance_status="shutdown")
    with patch(f"{MODULE}.xiangongyun_instance_manager", manager), \
         patch(f"{MECH_MODULE}.requests.get") as mock_get, \
         patch(f"{MECH_MODULE}.upload_media_to_cdn_sync"), \
         patch(f"{MECH_MODULE}._send_alert") as mock_alert:
        mock_get.side_effect = _gateway_error(404)
        assert driver.check_status("pid-123")["status"] == "RUNNING"
        result = driver.check_status("pid-123")
    assert result["status"] == "FAILED"
    assert "已关机" in result["error"]
    assert mock_alert.call_args.args[0] == "XIANGONGYUN_INSTANCE_STOPPED"


def test_check_status_network_two_rounds_probes_instance_and_fails_when_stopped():
    """超时/断连连续两轮：补一次平台状态探测，实例已关机 → 判 FAILED（不再等到 30 轮）。"""
    driver = make_driver()
    manager = make_manager_mock(instance_status="shutdown")
    with patch(f"{MODULE}.xiangongyun_instance_manager", manager), \
         patch(f"{MECH_MODULE}.requests.get") as mock_get, \
         patch(f"{MECH_MODULE}.upload_media_to_cdn_sync"), \
         patch(f"{MECH_MODULE}._send_alert") as mock_alert:
        mock_get.side_effect = requests.ConnectionError("connection refused")
        assert driver.check_status("pid-123")["status"] == "RUNNING"
        result = driver.check_status("pid-123")
    assert result["status"] == "FAILED"
    assert "已关机" in result["error"]
    assert mock_alert.call_args.args[0] == "XIANGONGYUN_INSTANCE_STOPPED"
    manager.release_instance.assert_called_once_with("pid-123", INSTANCE_UUID)


def test_check_status_network_two_rounds_running_instance_keeps_polling():
    """实例 running 时连续超时只当作网络抖动，不误判 ComfyUI 死亡。"""
    driver = make_driver()
    manager = make_manager_mock(instance_status="running")
    with patch(f"{MODULE}.xiangongyun_instance_manager", manager), \
         patch(f"{MECH_MODULE}.requests.get") as mock_get, \
         patch(f"{MECH_MODULE}.upload_media_to_cdn_sync"), \
         patch(f"{MECH_MODULE}._send_alert"):
        mock_get.side_effect = requests.Timeout("connect timeout")
        for _ in range(3):
            assert driver.check_status("pid-123")["status"] == "RUNNING"
    manager.release_instance.assert_not_called()


def test_check_status_base_url_error_probes_instance_before_failing():
    """公网地址解析失败（实例关机后域名为空）+ 实例 shutdown → 判「已关机」而非通用异常。"""
    driver = make_driver()
    manager = make_manager_mock(instance_status="shutdown")
    manager.comfyui_base_url.side_effect = RuntimeError("实例未返回 6006 端口公网地址")
    with patch(f"{MODULE}.xiangongyun_instance_manager", manager), \
         patch(f"{MECH_MODULE}.requests.get") as mock_get, \
         patch(f"{MECH_MODULE}.upload_media_to_cdn_sync"), \
         patch(f"{MECH_MODULE}._send_alert") as mock_alert:
        assert driver.check_status("pid-123")["status"] == "RUNNING"
        result = driver.check_status("pid-123")
    assert result["status"] == "FAILED"
    assert "已关机" in result["error"]
    mock_get.assert_not_called()  # 地址都拿不到，不应发请求
    assert mock_alert.call_args.args[0] == "XIANGONGYUN_INSTANCE_STOPPED"


def test_check_status_age_limit_marks_failed():
    """提交成功后超绝对时限仍未终态 → FAILED「生成超时」（未知失败模式的兜底）"""
    driver = make_driver()
    manager = make_manager_mock()
    with patch(f"{MODULE}.xiangongyun_instance_manager", manager), \
         patch(f"{MECH_MODULE}.requests.get"), \
         patch(f"{MECH_MODULE}.upload_media_to_cdn_sync"), \
         patch(f"{MECH_MODULE}._send_alert"):
        XiangongyunComfyBaseDriver._SUBMIT_ANCHORS["pid-123"] = time.time() - 1801
        result = driver.check_status("pid-123")
    assert result["status"] == "FAILED"
    assert "生成超时" in result["error"]
    manager.release_instance.assert_called_once_with("pid-123", INSTANCE_UUID)


def test_submit_success_records_age_anchor():
    """提交成功记录绝对时限锚点；轮询恢复 RUNNING（在 queue）后计数被清零"""
    driver = make_driver()
    ai_tool = make_ai_tool()
    manager = make_manager_mock()
    result, _ = run_submit(driver, ai_tool, manager)
    assert result["success"] is True
    assert "pid-123" in XiangongyunComfyBaseDriver._SUBMIT_ANCHORS
    _run_check(driver, {})  # 在 queue → RUNNING，清判死观测
    assert "pid-123" not in XiangongyunComfyBaseDriver._MISSING_OBSERVATIONS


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

    assert DriverImplementationId.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1 == 128
    assert IMPLEMENTATION_TO_ID['minimax_h3_reference_xiangongyun_v1'] == 128
    assert TaskProvider.XIANGONGYUN == 'xiangongyun'

    task_cfg = [t for t in ALL_TASK_CONFIGS if t.id == 37][0]
    assert DriverImplementation.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1 in task_cfg.implementations

    impl_cfg = [i for i in ALL_IMPLEMENTATIONS
                if i.name == 'minimax_h3_reference_xiangongyun_v1'][0]
    assert impl_cfg.provider == TaskProvider.XIANGONGYUN
    assert impl_cfg.required_config_keys == ['xiangongyun.api_key']
    assert impl_cfg.supported_durations == list(range(4, 11))

    # 工厂注册表（create_driver_by_implementation 会在配置缺失时过滤返回 None，
    # 测试环境无 xiangongyun 配置，这里直接断言注册表映射）
    registered = VideoDriverFactory._registered_drivers.get(
        DriverImplementation.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1
    )
    assert registered is not None
    assert registered.__name__ == 'MinimaxH3ReferenceXiangongyunV1Driver'


# ==================== 素材上传重试（2026-12-01 任务 573：代理中途重置导致提交失败） ====================

class _FakeUploadClient:
    """按脚本化的结果序列模拟 httpx.AsyncClient.post"""

    def __init__(self, results):
        self.results = list(results)
        self.calls = 0

    async def post(self, url, files=None, data=None):
        self.calls += 1
        item = self.results.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _upload_resp(status_code=200, payload=None, text=""):
    return SimpleNamespace(
        status_code=status_code,
        text=text,
        json=lambda: payload if payload is not None else {"name": "ok.png", "subfolder": ""},
    )


def test_upload_retries_after_connection_reset_then_succeeds(tmp_path, monkeypatch):
    """连接中途重置（httpx 异常 str 为空）→ 重试一次成功（AutoDL 代理实测行为）。"""
    monkeypatch.setattr(mech_driver_module, "XGY_UPLOAD_RETRY_DELAY_SECONDS", 0)
    src = tmp_path / "ref.png"
    src.write_bytes(b"\x89PNG" + b"0" * 64)
    driver = make_driver()
    client = _FakeUploadClient([
        httpx.RemoteProtocolError(""),  # 断连，str 为空
        _upload_resp(200, {"name": "ref_abc.png", "subfolder": ""}),
    ])
    name, err, kind = asyncio.run(driver._upload_media_to_comfyui(
        client, COMFYUI_BASE, str(src), "ref", "参考图2"))
    assert (name, err, kind) == ("ref_abc.png", None, None)
    assert client.calls == 2


def test_upload_all_attempts_fail_reports_exception_class(tmp_path, monkeypatch):
    """全部尝试失败：错误信息带异常类名（httpx 空消息时可诊断）且仍为 INSTANCE 类。"""
    monkeypatch.setattr(mech_driver_module, "XGY_UPLOAD_RETRY_DELAY_SECONDS", 0)
    monkeypatch.setattr(mech_driver_module, "XGY_UPLOAD_MAX_ATTEMPTS", 3)
    src = tmp_path / "ref.png"
    src.write_bytes(b"\x89PNG" + b"0" * 64)
    driver = make_driver()
    client = _FakeUploadClient([httpx.WriteError("") for _ in range(3)])
    name, err, kind = asyncio.run(driver._upload_media_to_comfyui(
        client, COMFYUI_BASE, str(src), "ref", "参考图2"))
    assert name is None and kind == "INSTANCE"
    assert "参考图2上传实例失败" in err
    assert "WriteError" in err
    assert client.calls == 3


def test_upload_retries_gateway_5xx_but_not_4xx(tmp_path, monkeypatch):
    """502/503 视为网关抖动重试；4xx（参数错误）不重试，避免无效等待。"""
    monkeypatch.setattr(mech_driver_module, "XGY_UPLOAD_RETRY_DELAY_SECONDS", 0)
    src = tmp_path / "ref.png"
    src.write_bytes(b"\x89PNG" + b"0" * 64)
    driver = make_driver()

    client = _FakeUploadClient([_upload_resp(502, text="bad gateway"), _upload_resp(200)])
    name, err, _kind = asyncio.run(driver._upload_media_to_comfyui(
        client, COMFYUI_BASE, str(src), "ref", "参考图1"))
    assert err is None and name is not None and client.calls == 2

    # 404（AutoDL 代理「后端没挂载」）也重试
    client = _FakeUploadClient([_upload_resp(404, text="Not Found"), _upload_resp(200)])
    name, err, _kind = asyncio.run(driver._upload_media_to_comfyui(
        client, COMFYUI_BASE, str(src), "ref", "参考图1"))
    assert err is None and name is not None and client.calls == 2

    client = _FakeUploadClient([_upload_resp(400, text="invalid image")])
    name, err, kind = asyncio.run(driver._upload_media_to_comfyui(
        client, COMFYUI_BASE, str(src), "ref", "参考图1"))
    assert name is None and kind == "INSTANCE" and "HTTP 400" in err
    assert client.calls == 1


# ==================== 提交前模型预检（2026-12-01 任务 577：跨区实例空模型） ====================

class _FakeGetClient:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc = resp, exc

    async def get(self, url, **kwargs):
        if self.exc:
            raise self.exc
        return self.resp


def _object_info_resp(vae_names):
    return SimpleNamespace(
        status_code=200,
        json=lambda: {"VAELoader": {"input": {"required": {"vae_name": [vae_names, {}]}}}},
    )


def test_preflight_models_detects_empty_instance():
    """VAE 列表只剩内置 pixel_space = 实例上个模型都没有（任务 577 现场签名）。"""
    driver = make_driver()
    err = asyncio.run(driver._preflight_instance_models(
        _FakeGetClient(_object_info_resp(["pixel_space"])), COMFYUI_BASE))
    assert err and "pixel_space" in err and "模型" in err


def test_preflight_models_passes_when_model_files_present():
    driver = make_driver()
    err = asyncio.run(driver._preflight_instance_models(
        _FakeGetClient(_object_info_resp(
            ["pixel_space", "minimax_h3_video_vae_fp16.safetensors"])), COMFYUI_BASE))
    assert err is None


def test_preflight_models_probe_failure_passes_through():
    """探测失败不得误杀提交：网络异常/响应形态变化一律放行。"""
    driver = make_driver()
    assert asyncio.run(driver._preflight_instance_models(
        _FakeGetClient(exc=httpx.ConnectError("boom")), COMFYUI_BASE)) is None
    assert asyncio.run(driver._preflight_instance_models(
        _FakeGetClient(SimpleNamespace(status_code=500, json=lambda: {})), COMFYUI_BASE)) is None
    assert asyncio.run(driver._preflight_instance_models(
        _FakeGetClient(_object_info_resp("not-a-list")), COMFYUI_BASE)) is None


def test_submit_short_circuits_when_instance_models_missing():
    """预检失败直接返回 INSTANCE 故障（可换机），不上传素材、不提交 /prompt。"""
    driver = make_driver()
    driver._preflight_instance_models = AsyncMock(
        return_value="实例 VAE 模型列表为空（仅 pixel_space），ComfyUI 未挂载任何模型文件")
    driver._upload_media_to_comfyui = AsyncMock()
    with patch(f"{MECH_MODULE}._send_alert") as mock_alert:
        result = asyncio.run(driver._submit_to_single_instance(
            SimpleNamespace(id=1), COMFYUI_BASE, {"task_id": 1}))
    assert result["success"] is False
    assert result["_instance_fault"] is True
    assert "缺少模型" in result["error"]
    assert "autodl_fill_models.sh" in result["error_detail"]
    driver._upload_media_to_comfyui.assert_not_called()
    assert mock_alert.call_args.args[0].endswith("_INSTANCE_MODELS_MISSING")
