"""仙宫云 H3 首帧参考混合驱动：槽位分配、音频声明逻辑、图构建、注册链路。"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from task.visual_drivers.comfyui_instance_pool import InstancePoolBusyError
from task.visual_drivers.minimax_h3_keyframe_ref_xiangongyun_v1_driver import (
    MinimaxH3KeyframeRefXiangongyunV1Driver,
)

MODULE = "task.visual_drivers.xiangongyun_comfy_base_driver"
MECH_MODULE = "task.visual_drivers.self_hosted_comfy_base_driver"
INSTANCE_UUID = "u4w430fjwu5avcqw"
COMFYUI_BASE = f"https://{INSTANCE_UUID}-8188.container.x-gpu.com"


def make_driver():
    driver = MinimaxH3KeyframeRefXiangongyunV1Driver.__new__(
        MinimaxH3KeyframeRefXiangongyunV1Driver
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
        "type": 37,
        "image_path": None,
        "image_path_2": None,
        "reference_images": '["img1.png", "img2.png", "img3.png"]',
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
        side_effect=lambda client, base, path, name, desc: (f"{name}.png", None, None)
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
            json=lambda: {"prompt_id": "pid-kfr", "number": 1, "node_errors": {}},
        ))
        result = asyncio.run(driver.submit_task(ai_tool))
    return result, client


# ==================== 素材槽位（与 RunningHub KFR 驱动同口径） ====================

def test_prepare_materials_marks_first_and_last_frame_slots():
    driver = make_driver()
    ai_tool = make_ai_tool(
        reference_images='["r1.png", "r2.png", "r3.png"]',
        prompt="图1是首帧，图3是尾帧，中间是角色参考",
    )
    prepared = driver._prepare_materials(ai_tool, {})
    images = prepared["context"]["image_paths"]
    assert len(images) == 6
    assert images[0] == "r1.png"   # P1 = 首帧（slot 语义与 assign_h3_keyframe_ref_pictures 一致）
    assert images[5] == "r3.png"   # P6 = 尾帧（尾帧固定 P6，节点 192；与 RunningHub 版代码行为一致）
    assert images[1] == "r2.png"   # P2 = 剩余参考图
    assert images[2] == images[3] == images[4] == ""
    assert prepared["context"]["audio_paths"] == []


def test_prepare_materials_without_marks_fills_all_reference():
    driver = make_driver()
    prepared = driver._prepare_materials(make_ai_tool(), {})
    images = prepared["context"]["image_paths"]
    assert images[:3] == ["img1.png", "img2.png", "img3.png"]
    assert images[3:] == ["", "", ""]
    roles = "全参考"  # 只验证无异常路径


def test_prepare_materials_requires_image():
    driver = make_driver()
    prepared = driver._prepare_materials(make_ai_tool(reference_images="[]"), {})
    assert prepared["failure"]["error_type"] == "USER"
    assert "至少需要一张图片" in prepared["failure"]["error"]


def test_prepare_materials_drops_audios_without_dialogue():
    driver = make_driver()
    ai_tool = make_ai_tool(
        reference_images='["r1.png"]',
        audio_path="v1.wav,v2.wav",
        prompt="两个人在跳舞",  # 无引号台词
    )
    prepared = driver._prepare_materials(ai_tool, {})
    assert prepared["context"]["audio_paths"] == []


def test_prepare_materials_declared_audio_count_truncates():
    driver = make_driver()
    ai_tool = make_ai_tool(
        reference_images='["r1.png"]',
        audio_path="v1.wav,v2.wav",
        prompt='男人说「你好」，<Audio 1> 绑定他的音色',  # 有台词且只声明 1 路
    )
    prepared = driver._prepare_materials(ai_tool, {})
    assert prepared["context"]["audio_paths"] == ["v1.wav"]


def test_prepare_materials_strips_voice_note_without_dialogue():
    driver = make_driver()
    ai_tool = make_ai_tool(
        reference_images='["r1.png"]',
        prompt="跳舞\n参考音频说明：角色说话时保持相同音色",
    )
    prepared = driver._prepare_materials(ai_tool, {})
    assert "参考音频说明" not in prepared["context"]["prompt_text"]


def test_prepare_materials_clamps_duration_to_vram_bounds():
    driver = make_driver()
    prepared = driver._prepare_materials(make_ai_tool(duration=15), {})
    assert prepared["context"]["duration"] == 10  # 24G 显存收窄（RH 版 4-15 由上游保障）


# ==================== 图构建 ====================

def test_build_graph_wires_both_audio_slots_and_empty_slot_removal():
    driver = make_driver()
    graph = driver._build_submission_graph({
        "prompt_text": "p", "duration": 5,
        "extra_config": {"video_resolution": "720P"}, "ratio": "9:16",
        "image_paths": ["p1.png", "", "p3.png", "", "", ""],
        "audio_paths": ["a1.wav"],
        "uploaded": {"image_0": "u1.png", "image_2": "u3.png", "audio_0": "ua1.wav"},
    })
    assert graph["137"]["inputs"]["image"] == "u1.png"
    assert "156" not in graph                       # P2 空槽节点移除
    assert "ref_images.ref_image_1" not in graph["136"]["inputs"]
    assert graph["187"]["inputs"]["image"] == "u3.png"
    assert graph["157"]["inputs"]["audio"] == "ua1.wav"
    assert "188" not in graph                       # 第二路音频空槽移除
    assert "ref_audios.ref_audio_1" not in graph["136"]["inputs"]
    assert graph["136"]["inputs"]["width"] == 704


def test_build_graph_full_slots_use_kfref_template():
    driver = make_driver()
    graph = driver._build_submission_graph({
        "prompt_text": "p", "duration": 6,
        "extra_config": {}, "ratio": "9:16",
        "image_paths": ["p1.png", "p2.png", "p3.png", "p4.png", "p5.png", "p6.png"],
        "audio_paths": ["a1.wav", "a2.wav"],
        "uploaded": {
            "image_0": "u1.png", "image_1": "u2.png", "image_2": "u3.png",
            "image_3": "u4.png", "image_4": "u5.png", "image_5": "u6.png",
            "audio_0": "ua1.wav", "audio_1": "ua2.wav",
        },
    })
    assert graph["192"]["inputs"]["image"] == "u6.png"
    assert graph["157"]["inputs"]["audio"] == "ua1.wav"
    assert graph["188"]["inputs"]["audio"] == "ua2.wav"
    assert graph["136"]["inputs"]["ref_audios.ref_audio_1"] == ["188", 0]
    assert graph["132"]["inputs"]["value"] == 6.0


def test_validate_input_compatibility_rejects_video():
    driver = make_driver()
    ok, reason = driver.validate_input_compatibility(make_ai_tool(video_path="/tmp/ref.mp4"))
    assert ok is False
    assert "参考视频" in reason


# ==================== 提交协议 ====================

def test_submit_success_and_empty_slots_not_uploaded():
    driver = make_driver()
    manager = make_manager_mock()
    ai_tool = make_ai_tool(reference_images='["r1.png"]')
    result, client = run_submit(driver, ai_tool, manager)
    assert result["success"] is True
    assert result["project_id"] == "pid-kfr"
    # 空槽不触发上传：只有 1 张图（无音频 → 1 次上传调用）
    assert driver._upload_media_to_comfyui.await_count == 1
    body = client.post.call_args.kwargs["json"]
    assert "156" not in body["prompt"]
    assert "157" not in body["prompt"]  # 无台词音频全跳过


def test_submit_pool_busy_returns_congestion():
    driver = make_driver()
    manager = make_manager_mock()
    manager.acquire_instance.side_effect = InstancePoolBusyError("busy")
    result, _ = run_submit(driver, make_ai_tool(), manager)
    assert result["retry"] is True
    assert result["retry_reason"] == "UPSTREAM_CONGESTED"


# ==================== 注册链路 ====================

def test_kfref_xiangongyun_registration_chain():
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

    assert DriverImplementationId.MINIMAX_H3_KEYFRAME_REF_XIANGONGYUN_V1 == 130
    assert IMPLEMENTATION_TO_ID['minimax_h3_keyframe_ref_xiangongyun_v1'] == 130

    task_cfg = [t for t in ALL_TASK_CONFIGS if t.id == 37][0]
    assert DriverImplementation.MINIMAX_H3_KEYFRAME_REF_XIANGONGYUN_V1 in task_cfg.implementations

    impl_cfg = [i for i in ALL_IMPLEMENTATIONS
                if i.name == 'minimax_h3_keyframe_ref_xiangongyun_v1'][0]
    assert impl_cfg.provider == TaskProvider.XIANGONGYUN
    assert impl_cfg.supported_durations == list(range(4, 11))

    registered = VideoDriverFactory._registered_drivers.get(
        DriverImplementation.MINIMAX_H3_KEYFRAME_REF_XIANGONGYUN_V1
    )
    assert registered is not None
    assert registered.__name__ == 'MinimaxH3KeyframeRefXiangongyunV1Driver'


def test_kfref_template_has_second_audio_slot_wired():
    """模板必须把 188 接到 ref_audio_1（与 RunningHub kfref webapp 的唯一图差异）"""
    driver = make_driver()
    graph = driver._load_template()["nodes"]
    assert graph["136"]["inputs"]["ref_audios.ref_audio_1"] == ["188", 0]
    assert graph["188"]["class_type"] == "LoadAudio"
