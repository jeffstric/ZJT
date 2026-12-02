"""仙宫云 H3 数字人固定镜头驱动：参数解析、图构建、兼容性、注册链路。"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from task.visual_drivers.comfyui_instance_pool import InstancePoolBusyError
from task.visual_drivers.digital_human_minimax_h3_xiangongyun_v1_driver import (
    DigitalHumanMinimaxH3XiangongyunV1Driver,
)

MODULE = "task.visual_drivers.xiangongyun_comfy_base_driver"
MECH_MODULE = "task.visual_drivers.self_hosted_comfy_base_driver"
INSTANCE_UUID = "u4w430fjwu5avcqw"
COMFYUI_BASE = f"https://{INSTANCE_UUID}-8188.container.x-gpu.com"


def make_driver():
    driver = DigitalHumanMinimaxH3XiangongyunV1Driver.__new__(
        DigitalHumanMinimaxH3XiangongyunV1Driver
    )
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
        "type": 35,
        "image_path": "mannequin.png",
        "image_path_2": None,
        "reference_images": None,
        "audio_path": "voice.wav",
        "video_path": None,
        "prompt": "integrated_multimodal_description: [Shot 1] A static medium shot...",
        "duration": 10,
        "ratio": "9:16",
        "extra_config": '{"max_edge": 1280, "start_second": 0}',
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


def run_submit(driver, ai_tool, manager):
    driver._upload_media_to_comfyui = AsyncMock(
        side_effect=lambda client, base, path, name, desc: (f"{name}.bin", None, None)
    )
    with patch(f"{MODULE}.xiangongyun_instance_manager", manager), \
         patch(f"{MECH_MODULE}.httpx.AsyncClient") as mock_client_cls, \
         patch(f"{MECH_MODULE}.AIToolsModel.update_only_fields", return_value=1), \
         patch(f"{MECH_MODULE}._send_alert"):
        client = AsyncMock()
        mock_client_cls.return_value.__aenter__ = AsyncMock(return_value=client)
        mock_client_cls.return_value.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(return_value=SimpleNamespace(
            status_code=200,
            json=lambda: {"prompt_id": "pid-dh", "number": 1, "node_errors": {}},
        ))
        result = asyncio.run(driver.submit_task(ai_tool))
    return result, client


# ==================== 参数解析 ====================

def test_prepare_materials_computes_crop_window():
    driver = make_driver()
    prepared = driver._prepare_materials(
        make_ai_tool(duration=8), {"max_edge": 1280, "start_second": 2}
    )
    ctx = prepared["context"]
    assert ctx["start_time"] == "2"
    assert ctx["end_time"] == "10"  # start + duration（原 webapp 由 AnyToString+Math 链推导）
    assert ctx["max_edge"] == 1280


def test_prepare_materials_resolution_fallback_to_max_edge():
    driver = make_driver()
    prepared = driver._prepare_materials(
        make_ai_tool(), {"video_resolution": "480P", "start_second": 0}
    )
    assert prepared["context"]["max_edge"] == 720
    prepared = driver._prepare_materials(make_ai_tool(), {})
    assert prepared["context"]["max_edge"] == 1280


def test_prepare_materials_invalid_duration_falls_back_to_10():
    driver = make_driver()
    prepared = driver._prepare_materials(make_ai_tool(duration=99), {})
    assert prepared["context"]["duration"] == 10  # 与 RunningHub 驱动同口径（回退默认）


def test_prepare_materials_requires_image_and_audio():
    driver = make_driver()
    failure = driver._prepare_materials(make_ai_tool(image_path=None), {})
    assert failure["failure"]["error_type"] == "USER"
    failure = driver._prepare_materials(make_ai_tool(audio_path=None, message=None), {})
    assert failure["failure"]["error_type"] == "USER"
    # message 兜底（RunningHub 同口径）
    ctx = driver._prepare_materials(
        make_ai_tool(audio_path=None, message="fallback.wav"), {}
    )["context"]
    assert ctx["audio_paths"] == ["fallback.wav"]


def test_validate_input_compatibility():
    driver = make_driver()
    ok, _ = driver.validate_input_compatibility(make_ai_tool())
    assert ok is True
    ok, reason = driver.validate_input_compatibility(make_ai_tool(audio_path=None))
    assert ok is False and "音频" in reason
    ok, reason = driver.validate_input_compatibility(make_ai_tool(image_path=None))
    assert ok is False and "图片" in reason


# ==================== 图构建 ====================

def test_build_graph_patches_dh_nodes():
    driver = make_driver()
    graph = driver._build_submission_graph({
        "prompt_text": "动作提示词", "duration": 8,
        "image_paths": ["img.png"], "audio_paths": ["au.wav"],
        "max_edge": 720, "start_time": "0", "end_time": "8",
        "uploaded": {"image_0": "up_img.png", "audio_0": "up_au.wav"},
    })
    assert graph["209"]["inputs"]["image"] == "up_img.png"
    assert graph["215"]["inputs"]["audio"] == "up_au.wav"
    assert graph["214"]["inputs"]["value"] == "动作提示词"
    assert graph["213"]["inputs"]["value"] == 720
    assert graph["224"]["inputs"]["start_time"] == "0"
    assert graph["224"]["inputs"]["end_time"] == "8"
    # 图结构锚点：音频裁剪 → 口型驱动 → 采样 → 成片
    assert graph["172"]["inputs"]["av_latent"] == ["247", 1]
    assert graph["172"]["inputs"]["source_audio"] == ["224", 0]
    assert graph["125"]["inputs"]["latent_image"] == ["172", 0]
    assert graph["247"]["inputs"]["length"] == ["131", 1]
    assert graph["131"]["inputs"]["values.a"] == ["132", 0]
    assert graph["132"]["inputs"]["value"] == ["217", 0]
    # 模板不含未迁移的死代码节点（QwenVL 描述链/SetGet/AnyToString/生成秒数）
    for absent in ("212", "225", "226", "235", "249", "210", "196"):
        assert absent not in graph


def test_build_graph_unet_name_matches_template():
    """UNET 必须是 pruned ref2va int8，且驱动出图不改写该值。

    2026-11-27 修正：早先「dh 必须用非 pruned（pruned 冻结）」的结论是帧差判据
    误判（相邻帧平均差 <1 对固定机位口播会误判冻结）——2026-11-25 晚仙宫云
    48G/24G 与 Compshare 48G 三条成片目视复核：pruned 出片正常（口型同步），
    非 pruned 反而是整片噪声废片。模板与测试均已改回 pruned。
    见 docs/video/xiangongyun_h3_workflows.md 第五节。
    """
    driver = make_driver()
    template_unet = driver._load_template()["nodes"]["174"]["inputs"]["unet_name"]
    assert template_unet == "minimax_h3_ref2va_pruned_int8_convrot.safetensors"
    graph = driver._build_submission_graph({
        "prompt_text": "动作提示词", "duration": 8,
        "image_paths": ["img.png"], "audio_paths": ["au.wav"],
        "max_edge": 720, "start_time": "0", "end_time": "8",
        "uploaded": {"image_0": "up_img.png", "audio_0": "up_au.wav"},
    })
    assert graph["174"]["inputs"]["unet_name"] == template_unet
    assert graph["247"]["inputs"]["width"] == ["195", 1]  # 宽高跟随缩放结果
    assert graph["247"]["inputs"]["height"] == ["195", 2]


# ==================== 提交协议 ====================

def test_submit_success_uploads_image_and_audio():
    driver = make_driver()
    manager = make_manager_mock()
    result, client = run_submit(driver, make_ai_tool(), manager)
    assert result["success"] is True
    assert result["instance_binding"]["instance_id"] == INSTANCE_UUID
    assert driver._upload_media_to_comfyui.await_count == 2  # 人台图 + 驱动音频
    body = client.post.call_args.kwargs["json"]
    assert body["prompt"]["224"]["inputs"]["end_time"] == "10"  # 0 + duration 10


def test_submit_pool_busy_returns_congestion():
    driver = make_driver()
    manager = make_manager_mock()
    manager.acquire_instance.side_effect = InstancePoolBusyError("busy")
    result, _ = run_submit(driver, make_ai_tool(), manager)
    assert result["retry"] is True
    assert result["retry_reason"] == "UPSTREAM_CONGESTED"


# ==================== 注册链路 ====================

def test_dh_xiangongyun_registration_chain():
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

    assert DriverImplementationId.DIGITAL_HUMAN_MINIMAX_H3_XIANGONGYUN_V1 == 131
    assert IMPLEMENTATION_TO_ID['digital_human_minimax_h3_xiangongyun_v1'] == 131

    task_cfg = [t for t in ALL_TASK_CONFIGS if t.id == 35][0]
    assert DriverImplementation.DIGITAL_HUMAN_MINIMAX_H3_XIANGONGYUN_V1 in task_cfg.implementations
    # 默认实现方仍是 RunningHub（迁移不换默认）
    assert task_cfg.implementation == DriverImplementation.DIGITAL_HUMAN_MINIMAX_H3_RUNNINGHUB_V1

    impl_cfg = [i for i in ALL_IMPLEMENTATIONS
                if i.name == 'digital_human_minimax_h3_xiangongyun_v1'][0]
    assert impl_cfg.provider == TaskProvider.XIANGONGYUN
    assert impl_cfg.supported_durations == list(range(4, 16))

    registered = VideoDriverFactory._registered_drivers.get(
        DriverImplementation.DIGITAL_HUMAN_MINIMAX_H3_XIANGONGYUN_V1
    )
    assert registered is not None
    assert registered.__name__ == 'DigitalHumanMinimaxH3XiangongyunV1Driver'


def test_dh_driver_mapping_is_list_with_all_implementations():
    import config.constant as constant
    from config.unified_config import DriverImplementation, DriverKey
    mapping = constant.DRIVER_IMPLEMENTATION_MAPPING[DriverKey.DIGITAL_HUMAN_MINIMAX_H3]
    # 优云智算实现方 2026-11-27 已摘除注册（搁置），不在调度映射内
    assert mapping == [
        DriverImplementation.DIGITAL_HUMAN_MINIMAX_H3_RUNNINGHUB_V1,
        DriverImplementation.DIGITAL_HUMAN_MINIMAX_H3_XIANGONGYUN_V1,
    ]


def test_all_xiangongyun_implementations_registered_in_routing_set():
    """四个仙宫云实现方 id 全部登记进双队列分流集合（漏登记任务会被错误队列拿走）"""
    from config.constant import XIANGONGYUN_IMPLEMENTATION_IDS
    from config.unified_config import DriverImplementationId
    assert XIANGONGYUN_IMPLEMENTATION_IDS == frozenset({
        DriverImplementationId.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1,
        DriverImplementationId.MINIMAX_H3_I2V_XIANGONGYUN_V1,
        DriverImplementationId.MINIMAX_H3_KEYFRAME_REF_XIANGONGYUN_V1,
        DriverImplementationId.DIGITAL_HUMAN_MINIMAX_H3_XIANGONGYUN_V1,
    })
