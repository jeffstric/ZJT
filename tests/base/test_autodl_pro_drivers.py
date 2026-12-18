"""AutoDL Pro（api.autodl.com 容器实例 Pro）H3 参考生及首尾帧实现方：provider 归属、双查判死泛化、注册链路。

与仙宫云/优云智算共用 XiangongyunComfyBaseDriver（queue/history 双查判死/提交/转存），
本文件验证 provider 泛化的正确性：实例管理器/告警前缀/文案/binding 归属
全部指向 AutoDL Pro，机制行为与仙宫云一致（判死语义相同，独立观测表）。
"""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from config.constant import (
    AUTODL_PRO_IMPLEMENTATION_IDS,
    DRIVER_IMPLEMENTATION_MAPPING,
    SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS,
)
from config.unified_config import (
    ALL_IMPLEMENTATIONS,
    ALL_TASK_CONFIGS,
    DriverImplementation,
    DriverImplementationId,
    DriverKey,
    IMPLEMENTATION_TO_ID,
    TaskProvider,
    TaskTypeId,
)
from task.visual_drivers.autodl_pro_comfy_base_driver import AutodlProComfyBaseDriver
from task.visual_drivers.autodl_pro_instance_manager import AutodlProInstanceManager
from task.visual_drivers.driver_factory import VideoDriverFactory, register_all_drivers
from task.visual_drivers.exceptions import DriverConfigError
from task.visual_drivers.minimax_h3_autodl_pro_v1_driver import (
    MinimaxH3ReferenceAutodlProV1Driver,
)
from task.visual_drivers.minimax_h3_i2v_autodl_pro_v1_driver import (
    MinimaxH3I2vAutodlProV1Driver,
)
from task.visual_drivers.minimax_h3_i2v_xiangongyun_v1_driver import (
    MinimaxH3I2vXiangongyunV1Driver,
)
from task.visual_drivers.minimax_h3_xiangongyun_v1_driver import (
    MinimaxH3ReferenceXiangongyunV1Driver,
)
from task.visual_drivers.xiangongyun_comfy_base_driver import XiangongyunComfyBaseDriver

# 提交/轮询/转存机制位于公共基类模块：requests/httpx/CDN/告警符号一律 patch 基类模块；
# AutoDL Pro 实例管理器符号在 provider 归属层模块
BASE_MODULE = "task.visual_drivers.xiangongyun_comfy_base_driver"
MECH_MODULE = "task.visual_drivers.self_hosted_comfy_base_driver"
PROVIDER_MODULE = "task.visual_drivers.autodl_pro_comfy_base_driver"
INSTANCE_ID = "pro-abcdef123456"
COMFYUI_BASE = "http://203.0.113.10:6006"


@pytest.fixture(autouse=True)
def _clear_driver_observations():
    """判死观测状态挂在类上（跨实例共享），测试间必须清零防串味。"""
    AutodlProComfyBaseDriver._MISSING_OBSERVATIONS.clear()
    AutodlProComfyBaseDriver._UNREACHABLE_OBSERVATIONS.clear()
    AutodlProComfyBaseDriver._SUBMIT_ANCHORS.clear()
    XiangongyunComfyBaseDriver._MISSING_OBSERVATIONS.clear()
    XiangongyunComfyBaseDriver._UNREACHABLE_OBSERVATIONS.clear()
    XiangongyunComfyBaseDriver._SUBMIT_ANCHORS.clear()
    yield
    AutodlProComfyBaseDriver._MISSING_OBSERVATIONS.clear()
    AutodlProComfyBaseDriver._UNREACHABLE_OBSERVATIONS.clear()
    AutodlProComfyBaseDriver._SUBMIT_ANCHORS.clear()
    XiangongyunComfyBaseDriver._MISSING_OBSERVATIONS.clear()
    XiangongyunComfyBaseDriver._UNREACHABLE_OBSERVATIONS.clear()
    XiangongyunComfyBaseDriver._SUBMIT_ANCHORS.clear()


def make_driver(cls=MinimaxH3ReferenceAutodlProV1Driver):
    """绕过 __init__（避免触发配置校验/DB），直接注入依赖"""
    driver = cls.__new__(cls)
    driver._api_key = "test-token"
    driver._instance_uuid = INSTANCE_ID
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
    manager = MagicMock(spec=AutodlProInstanceManager)
    manager.acquire_instance.return_value = (INSTANCE_ID, COMFYUI_BASE)
    manager.pool_members.return_value = [SimpleNamespace(instance_id=INSTANCE_ID)]
    manager.task_binding.return_value = INSTANCE_ID
    manager.comfyui_base_url.return_value = COMFYUI_BASE
    manager.ensure_instance_running.return_value = COMFYUI_BASE
    manager.query_instance_status.return_value = instance_status
    return manager


def _resp(payload=None, content=b""):
    resp = MagicMock()
    resp.status_code = 200
    resp.json = lambda: (payload if payload is not None else {})
    resp.content = content
    resp.raise_for_status = lambda: None
    return resp


def _run_check(driver, history_payload, manager=None, queue_payload=None):
    """check_status 测试脚手架：requests.get 按 URL 分发 /history → /queue。"""
    manager = manager or make_manager_mock()
    if queue_payload is None:
        # 默认队列里仍有该任务（在跑）；missing 场景显式传空队列
        queue_payload = {"queue_running": [], "queue_pending": [[0, "pid-123", {}, {}, []]]}
    history_resp = _resp(history_payload)
    queue_resp = _resp(queue_payload)

    def _fake_get(url, timeout=None, **kwargs):
        if "/history/" in url:
            return history_resp
        if url.endswith("/queue"):
            return queue_resp
        return _resp(content=b"MP4BYTES")

    with patch(f"{PROVIDER_MODULE}.autodl_pro_instance_manager", manager), \
         patch(f"{MECH_MODULE}.requests.get") as mock_get, \
         patch(f"{MECH_MODULE}.upload_media_to_cdn_sync") as mock_upload, \
         patch(f"{MECH_MODULE}._send_alert") as mock_alert:
        mock_get.side_effect = _fake_get
        mock_upload.return_value = (True, "https://cdn.example/out.mp4", None)
        result = driver.check_status("pid-123")
    return result, manager, mock_alert, mock_upload


def run_submit(driver, ai_tool, manager):
    driver._upload_media_to_comfyui = AsyncMock(
        side_effect=lambda client, base, path, name, desc: (f"{name}.png", None, None)
    )
    with patch(f"{PROVIDER_MODULE}.autodl_pro_instance_manager", manager), \
         patch(f"{MECH_MODULE}.httpx.AsyncClient") as mock_client_cls, \
         patch(f"{MECH_MODULE}.AIToolsModel.update_only_fields", return_value=1), \
         patch(f"{MECH_MODULE}._send_alert"):
        client = AsyncMock()
        mock_client_cls.return_value.__aenter__ = AsyncMock(return_value=client)
        mock_client_cls.return_value.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(return_value=SimpleNamespace(
            status_code=200,
            json=lambda: {"prompt_id": "pid-123", "number": 1, "node_errors": {}},
        ))
        result = asyncio.run(driver.submit_task(ai_tool))
    return result, client


# ==================== provider 归属 ====================

@pytest.fixture(
    params=[MinimaxH3ReferenceAutodlProV1Driver, MinimaxH3I2vAutodlProV1Driver],
    ids=["ref2v", "i2v"],
)
def driver_class(request):
    return request.param


def test_provider_identity(driver_class):
    cls = driver_class
    assert cls._PROVIDER == "autodl_pro"
    assert cls._CONFIG_PREFIX == "autodl_pro"
    assert cls._PROVIDER_LABEL == "AutoDL Pro"
    assert cls._ALERT_PREFIX == "AUTODL_PRO"
    assert cls._UPLOAD_NAME_PREFIX == "adl"
    assert cls._comfyui_client_id == "zjt-autodl-pro-driver"
    assert cls._get_instance_manager() is AutodlProComfyBaseDriver._get_instance_manager()
    assert isinstance(cls._get_instance_manager(), AutodlProInstanceManager)


def test_xiangongyun_identity_unchanged():
    """泛化不得改变仙宫云子类的归属（防回归）。"""
    assert MinimaxH3ReferenceXiangongyunV1Driver._PROVIDER == "xiangongyun"
    assert MinimaxH3ReferenceXiangongyunV1Driver._PROVIDER_LABEL == "仙宫云"
    assert MinimaxH3ReferenceXiangongyunV1Driver._ALERT_PREFIX == "XIANGONGYUN"
    assert MinimaxH3ReferenceXiangongyunV1Driver._UPLOAD_NAME_PREFIX == "xgy"


def test_materials_hooks_and_template_reused_from_xiangongyun():
    """素材解析/图构建/模板全部复用仙宫云 ref2v 子类（同一工作流图，仅池归属不同）。"""
    assert (
        MinimaxH3ReferenceAutodlProV1Driver._prepare_materials
        is MinimaxH3ReferenceXiangongyunV1Driver._prepare_materials
    )
    assert MinimaxH3ReferenceAutodlProV1Driver._TEMPLATE_FILENAME == \
        MinimaxH3ReferenceXiangongyunV1Driver._TEMPLATE_FILENAME
    ref_driver = make_driver()
    prepared = ref_driver._prepare_materials(make_ai_tool(), {})
    assert prepared["context"]["image_paths"] == ["img1.png", "img2.png", "img3.png"]
    # 工作流已支持参考视频槽（ref_videos 0~2）：带视频任务不再判不兼容，口径同仙宫云
    ok, reason = ref_driver.validate_input_compatibility(make_ai_tool(video_path="ref.mp4"))
    assert ok is True and reason is None


def test_i2v_reuses_xiangongyun_material_hooks_and_template():
    cls = MinimaxH3I2vAutodlProV1Driver
    parent = MinimaxH3I2vXiangongyunV1Driver
    assert cls._prepare_materials is parent._prepare_materials
    assert cls.validate_input_compatibility is parent.validate_input_compatibility
    assert cls._TEMPLATE_FILENAME == parent._TEMPLATE_FILENAME
    assert make_driver(cls)._load_template()


def test_observation_tables_independent_from_xiangongyun():
    """判死观测表两池解耦：AutoDL Pro 计数不污染仙宫云（反之亦然）。"""
    assert (
        AutodlProComfyBaseDriver._MISSING_OBSERVATIONS
        is not XiangongyunComfyBaseDriver._MISSING_OBSERVATIONS
    )
    assert (
        AutodlProComfyBaseDriver._SUBMIT_ANCHORS
        is not XiangongyunComfyBaseDriver._SUBMIT_ANCHORS
    )
    AutodlProComfyBaseDriver._MISSING_OBSERVATIONS["pid-x"] = 1
    assert "pid-x" not in XiangongyunComfyBaseDriver._MISSING_OBSERVATIONS


def test_upload_name_prefix_is_adl():
    driver = make_driver()
    uploads = driver._material_uploads({"task_id": 7, "image_paths": ["a.png"], "audio_paths": ["b.wav"]})
    assert uploads[0]["base_name"] == "adl_ref_7_0"
    assert uploads[1]["base_name"] == "adl_audio_7_0"


# ==================== 绑定校验与持久化 ====================

def test_apply_binding_accepts_autodl_pro_rejects_xiangongyun():
    driver = make_driver()
    with patch(f"{PROVIDER_MODULE}.autodl_pro_instance_manager") as manager:
        driver._apply_instance_binding(1, "pid-123", {"provider": "autodl_pro", "instance_id": INSTANCE_ID})
    assert driver._binding_error is None
    assert driver._bound_instance_id == INSTANCE_ID
    manager.restore_task_binding.assert_called_once_with(1, INSTANCE_ID)

    driver = make_driver()
    driver._apply_instance_binding(1, "pid-123", {"provider": "xiangongyun", "instance_id": "u-other"})
    assert "不匹配" in driver._binding_error


def test_persist_instance_binding_writes_autodl_pro_provider():
    driver = make_driver()
    ai_tool = make_ai_tool(extra_config='{"k": 1}')
    with patch(f"{MECH_MODULE}.AIToolsModel.update_only_fields", return_value=1) as mock_update:
        driver._persist_instance_binding(ai_tool, {"k": 1}, INSTANCE_ID)
    persisted = json.loads(mock_update.call_args.kwargs["extra_config"])
    assert persisted["comfyui_instance"] == {"provider": "autodl_pro", "instance_id": INSTANCE_ID}
    assert persisted["k"] == 1  # 既有键保留


# ==================== queue/history 双查判死（泛化核心） ====================

def test_check_status_missing_first_round_stays_running():
    """queue+history 均无第 1 轮：容忍出队→写 history 竞态，继续 RUNNING。"""
    driver = make_driver()
    result, manager, _, _ = _run_check(
        driver, {}, queue_payload={"queue_running": [], "queue_pending": []}
    )
    assert result["status"] == "RUNNING"
    manager.release_instance.assert_not_called()


def test_check_status_missing_two_rounds_marks_failed_with_autodl_pro_alert():
    """queue+history 连续两轮均无 = ComfyUI 服务重启清空内存态，任务必丢 → FAILED。

    与仙宫云同一套双查判死（泛化自 XiangongyunComfyBaseDriver._handle_missing），
    告警前缀必须是 AUTODL_PRO_（不能混进 XIANGONGYUN_）。
    """
    driver = make_driver()
    empty_queue = {"queue_running": [], "queue_pending": []}
    r1, manager, mock_alert, _ = _run_check(driver, {}, queue_payload=empty_queue)
    assert r1["status"] == "RUNNING"
    r2, manager, mock_alert, _ = _run_check(driver, {}, manager=manager, queue_payload=empty_queue)
    assert r2["status"] == "FAILED"
    assert "已中断" in r2["error"]
    manager.release_instance.assert_called_once_with("pid-123", INSTANCE_ID)
    assert mock_alert.call_args.args[0] == "AUTODL_PRO_TASK_LOST_AFTER_RESTART"
    assert "AutoDL Pro" in mock_alert.call_args.args[1]


def test_check_status_success_flow_reuses_base_mechanism():
    """history 完成 → 下载转存 CDN → SUCCESS，机制与仙宫云完全一致。"""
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
    assert mock_upload.call_args is not None


# ==================== 提交走 AutoDL Pro 池 ====================

def test_submit_success_uses_autodl_pro_pool_and_binding():
    driver = make_driver()
    manager = make_manager_mock()
    result, client = run_submit(driver, make_ai_tool(), manager)
    assert result["success"] is True
    assert result["project_id"] == "pid-123"
    # 绑定归属必须是 autodl_pro（轮询/兜底释放按 provider 解析池）
    assert result["instance_binding"] == {"provider": "autodl_pro", "instance_id": INSTANCE_ID}
    manager.acquire_instance.assert_called_once()
    manager.report_instance_success.assert_called_once_with(INSTANCE_ID)
    body = client.post.call_args.kwargs["json"]
    assert body["client_id"] == "zjt-autodl-pro-driver"


def test_submit_pool_busy_returns_congestion():
    from task.visual_drivers.comfyui_instance_pool import InstancePoolBusyError
    driver = make_driver()
    manager = make_manager_mock()
    manager.acquire_instance.side_effect = InstancePoolBusyError("busy")
    result, _ = run_submit(driver, make_ai_tool(), manager)
    assert result["retry"] is True
    assert result["retry_reason"] == "UPSTREAM_CONGESTED"
    assert "AutoDL Pro" in result["error"]


def test_submit_dead_instance_is_not_retryable():
    """实例在平台侧已不存在：必须 retry=False，让调度器落终态失败并退款，
    而不是按瞬时抖动无限退避重试（2026-12-01 事故：任务卡 17 小时）。"""
    from task.visual_drivers.comfyui_instance_pool import InstancePoolDeadError
    driver = make_driver()
    manager = make_manager_mock()
    manager.acquire_instance.side_effect = InstancePoolDeadError("实例在平台侧已不存在")
    result, _ = run_submit(driver, make_ai_tool(), manager)
    assert result["success"] is False
    assert result["retry"] is False
    assert "retry_reason" not in result


# ==================== 注册链路 ====================

def test_autodl_pro_registration_chain():
    register_all_drivers()

    # 实现方名 ↔ ID（136，紧接优云智算段）
    assert IMPLEMENTATION_TO_ID['minimax_h3_reference_autodl_pro_v1'] == 136
    assert DriverImplementationId.MINIMAX_H3_REFERENCE_AUTODL_PRO_V1 == 136

    # 任务类型 37 挂载（追加在仙宫云之后），默认实现方不变
    ref_cfg = [t for t in ALL_TASK_CONFIGS if t.id == 37][0]
    ref_impls = ref_cfg.implementations
    assert DriverImplementation.MINIMAX_H3_REFERENCE_AUTODL_PRO_V1 in ref_impls
    # 智剧一键通（2026-12-04 接入）挂在 AutoDL Pro 之后，成为新的重试链末端
    assert ref_impls[-2] == DriverImplementation.MINIMAX_H3_REFERENCE_YIJIANTONG_V1
    assert ref_impls[-1] == DriverImplementation.MINIMAX_H3_KEYFRAME_REF_YIJIANTONG_V1
    assert ref_cfg.implementation == DriverImplementation.MINIMAX_H3_REFERENCE_RUNNINGHUB_V1

    # ImplementationConfig：provider/凭据键/时长档位
    impl_cfg = [i for i in ALL_IMPLEMENTATIONS if i.name == 'minimax_h3_reference_autodl_pro_v1'][0]
    assert impl_cfg.provider == TaskProvider.AUTODL_PRO
    assert impl_cfg.required_config_keys == ['autodl_pro.api_key']
    assert impl_cfg.supported_durations == list(range(4, 11))

    # DriverKey 映射（与任务类型 implementations 一致）
    mapping = DRIVER_IMPLEMENTATION_MAPPING[DriverKey.MINIMAX_H3_REFERENCE_TO_VIDEO]
    assert mapping.index(DriverImplementation.MINIMAX_H3_REFERENCE_AUTODL_PRO_V1) < mapping.index(
        DriverImplementation.MINIMAX_H3_REFERENCE_YIJIANTONG_V1
    )
    assert mapping[-1] == DriverImplementation.MINIMAX_H3_KEYFRAME_REF_YIJIANTONG_V1

    # 双队列分流集合：autodl_pro 全集 + 与仙宫云的并集
    assert AUTODL_PRO_IMPLEMENTATION_IDS == frozenset({
        DriverImplementationId.MINIMAX_H3_REFERENCE_AUTODL_PRO_V1,
        DriverImplementationId.MINIMAX_H3_I2V_AUTODL_PRO_V1,
    })
    assert DriverImplementationId.MINIMAX_H3_REFERENCE_AUTODL_PRO_V1 in SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS
    assert DriverImplementationId.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1 in SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS

    # driver_factory 注册
    registered = VideoDriverFactory._registered_drivers.get(
        DriverImplementation.MINIMAX_H3_REFERENCE_AUTODL_PRO_V1
    )
    assert registered is not None
    assert registered.__name__ == 'MinimaxH3ReferenceAutodlProV1Driver'


def test_autodl_pro_i2v_registration_chain():
    name = 'minimax_h3_i2v_autodl_pro_v1'
    assert IMPLEMENTATION_TO_ID[name] == 137
    assert DriverImplementationId.MINIMAX_H3_I2V_AUTODL_PRO_V1 == 137
    assert DriverImplementation.MINIMAX_H3_I2V_AUTODL_PRO_V1 == name

    task_cfg = next(t for t in ALL_TASK_CONFIGS if t.id == TaskTypeId.MINIMAX_H3_IMAGE_TO_VIDEO)
    assert name in task_cfg.implementations
    # 智剧一键通（2026-12-04 接入）接在 AutoDL Pro 之后成为新的末端
    assert task_cfg.implementations[-1] == DriverImplementation.MINIMAX_H3_I2V_YIJIANTONG_V1
    assert task_cfg.implementation == DriverImplementation.MINIMAX_H3_RUNNINGHUB_V1

    impl_cfg = next(i for i in ALL_IMPLEMENTATIONS if i.name == name)
    xiangongyun_cfg = next(
        i for i in ALL_IMPLEMENTATIONS if i.name == DriverImplementation.MINIMAX_H3_I2V_XIANGONGYUN_V1
    )
    assert impl_cfg.display_name == 'AutoDL Pro'
    assert impl_cfg.enabled is True
    assert impl_cfg.provider == TaskProvider.AUTODL_PRO
    assert impl_cfg.required_config_keys == ['autodl_pro.api_key']
    assert impl_cfg.supported_durations == list(range(4, 11))
    assert impl_cfg.sort_order == 5216.0
    assert impl_cfg.supported_video_resolutions == xiangongyun_cfg.supported_video_resolutions
    assert impl_cfg.default_video_resolution == xiangongyun_cfg.default_video_resolution
    assert impl_cfg.default_computing_power == xiangongyun_cfg.default_computing_power
    assert impl_cfg.power_modifiers == xiangongyun_cfg.power_modifiers

    i2v_mapping = DRIVER_IMPLEMENTATION_MAPPING[DriverKey.MINIMAX_H3_IMAGE_TO_VIDEO]
    assert i2v_mapping.index(name) < i2v_mapping.index(DriverImplementation.MINIMAX_H3_I2V_YIJIANTONG_V1)
    assert 137 in AUTODL_PRO_IMPLEMENTATION_IDS
    assert 137 in SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS

    register_all_drivers()
    registered = VideoDriverFactory._registered_drivers[name]
    assert registered is MinimaxH3I2vAutodlProV1Driver
    assert impl_cfg.driver_class == registered.__name__


# ==================== __init__ 配置校验（实现方管理页可见性根因回归） ====================
# api/admin.py 实现方列表会真实实例化驱动做配置校验，任何 DriverConfigError 都会
# 让实现方被静默跳过。这组用例必须走真实 __init__（不能用 make_driver 绕过）。

def _fake_get_dynamic(config: dict):
    """按 key 路径查嵌套配置字典，缺键返回 default（镜像 get_dynamic_config_value 形态）。"""
    def _fake(*keys, default=None):
        node = config
        for key in keys:
            if not isinstance(node, dict) or key not in node:
                return default
            node = node[key]
        return node
    return _fake


def _real_init_patches(config: dict, pool_members):
    """真实 __init__ 的配置环境：动态配置字典 + 实例池成员，返回 (patches, manager)。"""
    fake_get = _fake_get_dynamic(config)
    manager = make_manager_mock()
    manager.pool_members.return_value = list(pool_members)
    patches = (
        patch(f"{MECH_MODULE}.get_config", lambda: {}),
        patch(f"{MECH_MODULE}.get_dynamic_config_value", fake_get),
        patch(f"{PROVIDER_MODULE}.autodl_pro_instance_manager", manager),
    )
    return patches, manager


def test_real_init_passes_with_token_and_pool_member(driver_class):
    """根因回归：开发者 Token 配好且池里有实例时，驱动必须能真实实例化（管理页可见）。"""
    patches, _ = _real_init_patches(
        {"autodl_pro": {"api_key": "tok"}},
        [SimpleNamespace(instance_id=INSTANCE_ID)],
    )
    with patches[0], patches[1], patches[2]:
        driver = driver_class()
        assert driver._instance_uuid == INSTANCE_ID
        assert driver._binding_error is None


def test_real_init_uses_configured_instance_uuid(driver_class):
    """显式配置 autodl_pro.instance_uuid 时优先于池成员 0。"""
    patches, _ = _real_init_patches(
        {"autodl_pro": {"api_key": "tok", "instance_uuid": "pro-explicit"}},
        [SimpleNamespace(instance_id=INSTANCE_ID)],
    )
    with patches[0], patches[1], patches[2]:
        driver = driver_class()
        assert driver._instance_uuid == "pro-explicit"


def test_real_init_missing_token_raises_config_error(driver_class):
    """不配开发者 Token：必须报配置错误且点名 API Token（管理页隐藏同口径）。"""
    patches, _ = _real_init_patches(
        {"autodl_pro": {}},
        [SimpleNamespace(instance_id=INSTANCE_ID)],
    )
    with patches[0], patches[1], patches[2]:
        with pytest.raises(DriverConfigError) as exc_info:
            driver_class()
    assert "API Token" in str(exc_info.value)


def test_real_init_empty_pool_raises_config_error(driver_class):
    """凭据齐全但实例池为空：与仙宫云要求实例 UUID 同口径，判配置缺失。"""
    patches, _ = _real_init_patches(
        {"autodl_pro": {"api_key": "tok"}},
        [],
    )
    with patches[0], patches[1], patches[2]:
        with pytest.raises(DriverConfigError) as exc_info:
            driver_class()
    assert "实例 UUID" in str(exc_info.value)
