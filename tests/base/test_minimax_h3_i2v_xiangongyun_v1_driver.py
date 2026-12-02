"""仙宫云 H3 标准图生视频（FL2VA）驱动：图构建、素材解析、协议、注册链路。"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from task.visual_drivers.comfyui_instance_pool import InstancePoolBusyError
from task.visual_drivers.minimax_h3_i2v_xiangongyun_v1_driver import (
    MinimaxH3I2vXiangongyunV1Driver,
)

# 提交/轮询机制在公共基类模块，patch 目标指向基类
MODULE = "task.visual_drivers.xiangongyun_comfy_base_driver"
MECH_MODULE = "task.visual_drivers.self_hosted_comfy_base_driver"
INSTANCE_UUID = "u4w430fjwu5avcqw"
COMFYUI_BASE = f"https://{INSTANCE_UUID}-8188.container.x-gpu.com"


def make_driver():
    driver = MinimaxH3I2vXiangongyunV1Driver.__new__(MinimaxH3I2vXiangongyunV1Driver)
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
        "type": 34,
        "image_path": "first.png",
        "image_path_2": None,
        "reference_images": None,
        "audio_path": None,
        "video_path": None,
        "prompt": "一个女人在跳舞",
        "duration": 5,
        "ratio": "9:16",
        "extra_config": '{"image_mode": "first_last_frame", "video_resolution": "720P"}',
        "message": None,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def make_manager_mock():
    manager = MagicMock()
    manager.acquire_instance.return_value = (INSTANCE_UUID, COMFYUI_BASE)
    manager.pool_members.return_value = [SimpleNamespace(instance_id=INSTANCE_UUID)]
    manager.task_binding.return_value = INSTANCE_UUID
    manager.comfyui_base_url.return_value = COMFYUI_BASE
    manager.ensure_instance_running.return_value = COMFYUI_BASE
    return manager


def run_submit(driver, ai_tool, manager, post_side_effect=None):
    driver._upload_media_to_comfyui = AsyncMock(
        side_effect=lambda client, base, path, name, desc: (f"{name}.png", None, None)
    )
    with patch(f"{MODULE}.xiangongyun_instance_manager", manager), \
         patch(f"{MECH_MODULE}.httpx.AsyncClient") as mock_client_cls, \
         patch(f"{MECH_MODULE}.AIToolsModel.update_only_fields", return_value=1), \
         patch(f"{MECH_MODULE}._send_alert"):
        client = AsyncMock()
        mock_client_cls.return_value.__aenter__ = AsyncMock(return_value=client)
        mock_client_cls.return_value.__aexit__ = AsyncMock(return_value=False)
        success_response = SimpleNamespace(
            status_code=200,
            json=lambda: {"prompt_id": "pid-i2v", "number": 1, "node_errors": {}},
        )
        client.post = AsyncMock(
            side_effect=post_side_effect if post_side_effect is not None else None,
            return_value=success_response,
        )
        result = asyncio.run(driver.submit_task(ai_tool))
    return result, client


# ==================== 图构建 ====================

def test_build_graph_patches_first_last_prompt_duration_dimensions():
    driver = make_driver()
    graph = driver._build_submission_graph({
        "prompt_text": "提示词A", "duration": 6,
        "extra_config": {"video_resolution": "720P"}, "ratio": "9:16",
        "image_paths": ["a.png", "b.png"], "audio_paths": [],
        "uploaded": {"image_0": "up_first.png", "image_1": "up_last.png"},
    })
    assert graph["114"]["inputs"]["image"] == "up_first.png"
    assert graph["145"]["inputs"]["image"] == "up_last.png"
    assert graph["5"]["inputs"]["first_frame"] == ["114", 0]
    assert graph["5"]["inputs"]["last_frame"] == ["145", 0]
    assert graph["136"]["inputs"]["value"] == 6.0
    assert graph["143"]["inputs"]["value"] == "提示词A"
    # 720P 竖屏直写字面量（与参考生同表：704×1280，规避 1.06MP OOM 档）
    assert graph["6"]["inputs"]["width"] == 704
    assert graph["6"]["inputs"]["height"] == 1280
    # 采样器默认参数与 RunningHub webapp 提取版一致
    assert graph["9"]["inputs"]["sigma_points"] == 50
    assert graph["9"]["inputs"]["accel"] == "manual-velocity"
    assert graph["9"]["inputs"]["sampler_mode"] == "euler"


def test_build_graph_without_last_frame_drops_node_and_reference():
    driver = make_driver()
    graph = driver._build_submission_graph({
        "prompt_text": "p", "duration": 5, "extra_config": {}, "ratio": "16:9",
        "image_paths": ["a.png", ""], "audio_paths": [],
        "uploaded": {"image_0": "up_first.png"},
    })
    assert "145" not in graph
    assert "last_frame" not in graph["5"]["inputs"]
    assert graph["6"]["inputs"]["width"] == 1280
    assert graph["6"]["inputs"]["height"] == 704


def test_build_graph_480p_square():
    driver = make_driver()
    graph = driver._build_submission_graph({
        "prompt_text": "p", "duration": 5,
        "extra_config": {"video_resolution": "480P"}, "ratio": "1:1",
        "image_paths": ["a.png", ""], "audio_paths": [],
        "uploaded": {"image_0": "up.png"},
    })
    assert (graph["6"]["inputs"]["width"], graph["6"]["inputs"]["height"]) == (640, 640)


# ==================== 素材解析 ====================

def test_prepare_materials_first_last_mode():
    driver = make_driver()
    prepared = driver._prepare_materials(
        make_ai_tool(), {"image_mode": "first_last_frame", "video_resolution": "720P"}
    )
    ctx = prepared["context"]
    assert ctx["image_paths"][0] == "first.png"
    assert ctx["image_paths"][1] == ""  # image_path_2 缺省 → 尾帧空槽
    assert ctx["duration"] == 5


def test_prepare_materials_multi_reference_maps_first_two():
    driver = make_driver()
    ai_tool = make_ai_tool(
        image_path=None,
        reference_images='["r1.png", "r2.png", "r3.png"]',
        extra_config='{"image_mode": "multi_reference"}',
    )
    prepared = driver._prepare_materials(ai_tool, {"image_mode": "multi_reference"})
    ctx = prepared["context"]
    assert ctx["image_paths"] == ["r1.png", "r2.png"]
    assert driver.logger.warning.called  # 第 3 张丢弃告警


def test_prepare_materials_requires_first_frame():
    driver = make_driver()
    prepared = driver._prepare_materials(
        make_ai_tool(image_path=None), {"image_mode": "first_last_frame"}
    )
    assert prepared["failure"]["error_type"] == "USER"
    assert "首帧" in prepared["failure"]["error"]


def test_prepare_materials_prompt_prefers_optimized():
    driver = make_driver()
    extra = {
        "image_mode": "first_last_frame",
        "h3_prompt_optimize": {"optimized_prompt": "optimized text", "variant": "FL2VA"},
    }
    prepared = driver._prepare_materials(make_ai_tool(prompt="raw"), extra)
    assert prepared["context"]["prompt_text"] == "optimized text"


def test_prepare_materials_clamps_duration():
    driver = make_driver()
    prepared = driver._prepare_materials(
        make_ai_tool(duration=15), {"image_mode": "first_last_frame"}
    )
    assert prepared["context"]["duration"] == 10


def test_validate_input_compatibility_requires_first_frame():
    driver = make_driver()
    ok, _ = driver.validate_input_compatibility(make_ai_tool())
    assert ok is True
    ok, reason = driver.validate_input_compatibility(make_ai_tool(image_path=None))
    assert ok is False
    assert "首帧" in reason


# ==================== 提交协议（走基类公共流程） ====================

def test_submit_success_returns_prompt_id_with_binding():
    driver = make_driver()
    manager = make_manager_mock()
    result, client = run_submit(driver, make_ai_tool(), manager)
    assert result == {
        "success": True,
        "project_id": "pid-i2v",
        "instance_binding": {"provider": "xiangongyun", "instance_id": INSTANCE_UUID},
    }
    manager.release_instance.assert_not_called()  # 提交成功 → 留给 check_status 终态回收
    body = client.post.call_args.kwargs["json"]
    assert body["prompt"]["114"]["inputs"]["image"].startswith("xgy_ref_1_0")
    assert "145" not in body["prompt"]  # 缺省尾帧不上传不引用


def test_submit_user_error_never_acquires_instance():
    driver = make_driver()
    manager = make_manager_mock()
    result, _ = run_submit(driver, make_ai_tool(image_path=None), manager)
    assert result["success"] is False
    assert result["error_type"] == "USER"
    manager.acquire_instance.assert_not_called()


def test_submit_pool_busy_returns_congestion():
    driver = make_driver()
    manager = make_manager_mock()
    manager.acquire_instance.side_effect = InstancePoolBusyError("busy")
    result, _ = run_submit(driver, make_ai_tool(), manager)
    assert result["retry"] is True
    assert result["retry_reason"] == "UPSTREAM_CONGESTED"


# ==================== 注册链路 ====================

def test_i2v_xiangongyun_registration_chain():
    from config.unified_config import (
        ALL_IMPLEMENTATIONS,
        ALL_TASK_CONFIGS,
        DriverImplementation,
        DriverImplementationId,
        IMPLEMENTATION_TO_ID,
        TaskProvider,
    )
    from task.visual_drivers.driver_factory import VideoDriverFactory, register_all_drivers

    register_all_drivers()

    assert DriverImplementationId.MINIMAX_H3_I2V_XIANGONGYUN_V1 == 129
    assert IMPLEMENTATION_TO_ID['minimax_h3_i2v_xiangongyun_v1'] == 129

    task_cfg = [t for t in ALL_TASK_CONFIGS if t.id == 34][0]
    assert DriverImplementation.MINIMAX_H3_I2V_XIANGONGYUN_V1 in task_cfg.implementations

    impl_cfg = [i for i in ALL_IMPLEMENTATIONS if i.name == 'minimax_h3_i2v_xiangongyun_v1'][0]
    assert impl_cfg.provider == TaskProvider.XIANGONGYUN
    assert impl_cfg.required_config_keys == ['xiangongyun.api_key']
    assert impl_cfg.supported_durations == list(range(4, 11))

    registered = VideoDriverFactory._registered_drivers.get(
        DriverImplementation.MINIMAX_H3_I2V_XIANGONGYUN_V1
    )
    assert registered is not None
    assert registered.__name__ == 'MinimaxH3I2vXiangongyunV1Driver'
