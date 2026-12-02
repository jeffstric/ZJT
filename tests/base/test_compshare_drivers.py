"""优云智算（Compshare）H3 四实现方：provider 归属、双查判死泛化、注册链路。

与仙宫云共用 XiangongyunComfyBaseDriver（queue/history 双查判死/提交/转存），
本文件验证 provider 泛化的正确性：实例管理器/告警前缀/文案/binding 归属
全部指向 Compshare，机制行为与仙宫云一致（判死语义相同，独立观测表）。
"""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import requests

from task.visual_drivers.compshare_comfy_base_driver import CompshareComfyBaseDriver
from task.visual_drivers.compshare_instance_manager import CompshareInstanceManager
from task.visual_drivers.digital_human_minimax_h3_compshare_v1_driver import (
    DigitalHumanMinimaxH3CompshareV1Driver,
)
from task.visual_drivers.exceptions import DriverConfigError
from task.visual_drivers.minimax_h3_compshare_v1_driver import (
    MinimaxH3ReferenceCompshareV1Driver,
)
from task.visual_drivers.minimax_h3_i2v_compshare_v1_driver import (
    MinimaxH3I2vCompshareV1Driver,
)
from task.visual_drivers.minimax_h3_keyframe_ref_compshare_v1_driver import (
    MinimaxH3KeyframeRefCompshareV1Driver,
)
from task.visual_drivers.minimax_h3_xiangongyun_v1_driver import (
    MinimaxH3ReferenceXiangongyunV1Driver,
)
from task.visual_drivers.xiangongyun_comfy_base_driver import XiangongyunComfyBaseDriver

# 提交/轮询/转存机制位于公共基类模块：requests/httpx/CDN/告警符号一律 patch 基类模块；
# Compshare 实例管理器符号在 provider 归属层模块
BASE_MODULE = "task.visual_drivers.xiangongyun_comfy_base_driver"
MECH_MODULE = "task.visual_drivers.self_hosted_comfy_base_driver"
PROVIDER_MODULE = "task.visual_drivers.compshare_comfy_base_driver"
INSTANCE_ID = "uhost-abcdef123456"
COMFYUI_BASE = "http://203.0.113.10:8188"

ALL_COMPSHARE_DRIVERS = (
    MinimaxH3ReferenceCompshareV1Driver,
    MinimaxH3I2vCompshareV1Driver,
    MinimaxH3KeyframeRefCompshareV1Driver,
    DigitalHumanMinimaxH3CompshareV1Driver,
)


@pytest.fixture(autouse=True)
def _clear_driver_observations():
    """判死观测状态挂在类上（跨实例共享），测试间必须清零防串味。"""
    CompshareComfyBaseDriver._MISSING_OBSERVATIONS.clear()
    CompshareComfyBaseDriver._UNREACHABLE_OBSERVATIONS.clear()
    CompshareComfyBaseDriver._SUBMIT_ANCHORS.clear()
    XiangongyunComfyBaseDriver._MISSING_OBSERVATIONS.clear()
    XiangongyunComfyBaseDriver._UNREACHABLE_OBSERVATIONS.clear()
    XiangongyunComfyBaseDriver._SUBMIT_ANCHORS.clear()
    yield
    CompshareComfyBaseDriver._MISSING_OBSERVATIONS.clear()
    CompshareComfyBaseDriver._UNREACHABLE_OBSERVATIONS.clear()
    CompshareComfyBaseDriver._SUBMIT_ANCHORS.clear()
    XiangongyunComfyBaseDriver._MISSING_OBSERVATIONS.clear()
    XiangongyunComfyBaseDriver._UNREACHABLE_OBSERVATIONS.clear()
    XiangongyunComfyBaseDriver._SUBMIT_ANCHORS.clear()


def make_driver(cls=MinimaxH3ReferenceCompshareV1Driver):
    """绕过 __init__（避免触发配置校验/DB），直接注入依赖"""
    driver = cls.__new__(cls)
    driver._api_key = "test-private-key"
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
    manager = MagicMock(spec=CompshareInstanceManager)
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

    with patch(f"{PROVIDER_MODULE}.compshare_instance_manager", manager), \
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
    with patch(f"{PROVIDER_MODULE}.compshare_instance_manager", manager), \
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

def test_provider_identity_all_four_drivers():
    for cls in ALL_COMPSHARE_DRIVERS:
        assert cls._PROVIDER == "compshare", cls.__name__
        assert cls._CONFIG_PREFIX == "compshare", cls.__name__
        assert cls._PROVIDER_LABEL == "优云智算", cls.__name__
        assert cls._ALERT_PREFIX == "COMPSHARE", cls.__name__
        assert cls._UPLOAD_NAME_PREFIX == "cs", cls.__name__
        assert cls._comfyui_client_id == "zjt-compshare-driver", cls.__name__
        assert cls._get_instance_manager() is CompshareComfyBaseDriver._get_instance_manager()
        assert isinstance(cls._get_instance_manager(), CompshareInstanceManager)


def test_xiangongyun_identity_unchanged():
    """泛化不得改变仙宫云子类的归属（防回归）。"""
    assert MinimaxH3ReferenceXiangongyunV1Driver._PROVIDER == "xiangongyun"
    assert MinimaxH3ReferenceXiangongyunV1Driver._PROVIDER_LABEL == "仙宫云"
    assert MinimaxH3ReferenceXiangongyunV1Driver._ALERT_PREFIX == "XIANGONGYUN"
    assert MinimaxH3ReferenceXiangongyunV1Driver._UPLOAD_NAME_PREFIX == "xgy"


def test_materials_hooks_reused_from_xiangongyun_subclasses():
    """素材解析/图构建全部复用仙宫云子类（同一工作流图，仅池归属不同）。"""
    assert (
        MinimaxH3ReferenceCompshareV1Driver._prepare_materials
        is MinimaxH3ReferenceXiangongyunV1Driver._prepare_materials
    )
    ref_driver = make_driver(MinimaxH3ReferenceCompshareV1Driver)
    prepared = ref_driver._prepare_materials(make_ai_tool(), {})
    assert prepared["context"]["image_paths"] == ["img1.png", "img2.png", "img3.png"]
    i2v_driver = make_driver(MinimaxH3I2vCompshareV1Driver)
    ok, reason = i2v_driver.validate_input_compatibility(make_ai_tool(reference_images=None))
    assert ok is False and "优云智算" in reason
    dh_driver = make_driver(DigitalHumanMinimaxH3CompshareV1Driver)
    failure = dh_driver._prepare_materials(make_ai_tool(image_path=None, reference_images=None), {})
    assert "优云智算" in failure["failure"]["error"]


def test_observation_tables_independent_from_xiangongyun():
    """判死观测表两池解耦：Compshare 计数不污染仙宫云（反之亦然）。"""
    assert (
        CompshareComfyBaseDriver._MISSING_OBSERVATIONS
        is not XiangongyunComfyBaseDriver._MISSING_OBSERVATIONS
    )
    assert (
        CompshareComfyBaseDriver._SUBMIT_ANCHORS
        is not XiangongyunComfyBaseDriver._SUBMIT_ANCHORS
    )
    CompshareComfyBaseDriver._MISSING_OBSERVATIONS["pid-x"] = 1
    assert "pid-x" not in XiangongyunComfyBaseDriver._MISSING_OBSERVATIONS


def test_upload_name_prefix_is_cs():
    driver = make_driver()
    uploads = driver._material_uploads({"task_id": 7, "image_paths": ["a.png"], "audio_paths": ["b.wav"]})
    assert uploads[0]["base_name"] == "cs_ref_7_0"
    assert uploads[1]["base_name"] == "cs_audio_7_0"


# ==================== 绑定校验与持久化 ====================

def test_apply_binding_accepts_compshare_rejects_xiangongyun():
    driver = make_driver()
    with patch(f"{PROVIDER_MODULE}.compshare_instance_manager") as manager:
        driver._apply_instance_binding(1, "pid-123", {"provider": "compshare", "instance_id": INSTANCE_ID})
    assert driver._binding_error is None
    assert driver._bound_instance_id == INSTANCE_ID
    manager.restore_task_binding.assert_called_once_with(1, INSTANCE_ID)

    driver = make_driver()
    driver._apply_instance_binding(1, "pid-123", {"provider": "xiangongyun", "instance_id": "u-other"})
    assert "不匹配" in driver._binding_error


def test_persist_instance_binding_writes_compshare_provider():
    driver = make_driver()
    ai_tool = make_ai_tool(extra_config='{"k": 1}')
    with patch(f"{MECH_MODULE}.AIToolsModel.update_only_fields", return_value=1) as mock_update:
        driver._persist_instance_binding(ai_tool, {"k": 1}, INSTANCE_ID)
    persisted = json.loads(mock_update.call_args.kwargs["extra_config"])
    assert persisted["comfyui_instance"] == {"provider": "compshare", "instance_id": INSTANCE_ID}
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


def test_check_status_missing_two_rounds_marks_failed_with_compshare_alert():
    """queue+history 连续两轮均无 = ComfyUI 服务重启清空内存态，任务必丢 → FAILED。

    与仙宫云同一套双查判死（泛化自 XiangongyunComfyBaseDriver._handle_missing），
    告警前缀必须是 COMPSHARE_（不能混进 XIANGONGYUN_）。
    """
    driver = make_driver()
    empty_queue = {"queue_running": [], "queue_pending": []}
    r1, manager, mock_alert, _ = _run_check(driver, {}, queue_payload=empty_queue)
    assert r1["status"] == "RUNNING"
    r2, manager, mock_alert, _ = _run_check(driver, {}, manager=manager, queue_payload=empty_queue)
    assert r2["status"] == "FAILED"
    assert "已中断" in r2["error"]
    manager.release_instance.assert_called_once_with("pid-123", INSTANCE_ID)
    assert mock_alert.call_args.args[0] == "COMPSHARE_TASK_LOST_AFTER_RESTART"
    assert "优云智算" in mock_alert.call_args.args[1]


def test_check_status_running_when_in_queue():
    """history 无条目但 /queue 有该任务（排队/执行中）→ RUNNING（双查的 queue 半查）。"""
    driver = make_driver()
    result, manager, _, _ = _run_check(driver, {})
    assert result["status"] == "RUNNING"
    manager.release_instance.assert_not_called()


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


# ==================== 提交走 Compshare 池 ====================

def test_submit_success_uses_compshare_pool_and_binding():
    driver = make_driver()
    manager = make_manager_mock()
    result, client = run_submit(driver, make_ai_tool(), manager)
    assert result["success"] is True
    assert result["project_id"] == "pid-123"
    # 绑定归属必须是 compshare（轮询/兜底释放按 provider 解析池）
    assert result["instance_binding"] == {"provider": "compshare", "instance_id": INSTANCE_ID}
    manager.acquire_instance.assert_called_once()
    manager.report_instance_success.assert_called_once_with(INSTANCE_ID)
    body = client.post.call_args.kwargs["json"]
    assert body["client_id"] == "zjt-compshare-driver"


def test_submit_pool_busy_returns_congestion():
    from task.visual_drivers.comfyui_instance_pool import InstancePoolBusyError
    driver = make_driver()
    manager = make_manager_mock()
    manager.acquire_instance.side_effect = InstancePoolBusyError("busy")
    result, _ = run_submit(driver, make_ai_tool(), manager)
    assert result["retry"] is True
    assert result["retry_reason"] == "UPSTREAM_CONGESTED"
    assert "优云智算" in result["error"]


# ==================== 注册链路 ====================

def test_compshare_registration_chain():
    pytest.skip(
        "优云智算 2026-11-27 已摘除注册搁置（镜像不自启+仅 SSH 拉起，复杂度过高）："
        "实现方不挂入 ALL_IMPLEMENTATIONS/任务类型/mapping，注册链已主动拆除；"
        "重新启用时恢复注册后取消本 skip（见 unified_config 尾部搁置清单注释）"
    )
    from config.constant import (
        COMPSHARE_IMPLEMENTATION_IDS,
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
    )
    from task.visual_drivers.driver_factory import VideoDriverFactory, register_all_drivers

    register_all_drivers()

    expected_ids = {
        'minimax_h3_reference_compshare_v1': 132,
        'minimax_h3_i2v_compshare_v1': 133,
        'minimax_h3_keyframe_ref_compshare_v1': 134,
        'digital_human_minimax_h3_compshare_v1': 135,
    }
    for name, num in expected_ids.items():
        assert IMPLEMENTATION_TO_ID[name] == num
        assert getattr(DriverImplementationId, name.upper()) == num

    # 任务类型挂载（34 图生 / 37 参考生 / 35 数字人），默认实现方不变
    i2v_cfg = [t for t in ALL_TASK_CONFIGS if t.id == 34][0]
    assert DriverImplementation.MINIMAX_H3_I2V_COMPSHARE_V1 in i2v_cfg.implementations
    ref_cfg = [t for t in ALL_TASK_CONFIGS if t.id == 37][0]
    assert DriverImplementation.MINIMAX_H3_REFERENCE_COMPSHARE_V1 in ref_cfg.implementations
    assert DriverImplementation.MINIMAX_H3_KEYFRAME_REF_COMPSHARE_V1 in ref_cfg.implementations
    assert ref_cfg.implementation == DriverImplementation.MINIMAX_H3_REFERENCE_RUNNINGHUB_V1
    dh_cfg = [t for t in ALL_TASK_CONFIGS if t.id == 35][0]
    assert DriverImplementation.DIGITAL_HUMAN_MINIMAX_H3_COMPSHARE_V1 in dh_cfg.implementations
    assert dh_cfg.implementation == DriverImplementation.DIGITAL_HUMAN_MINIMAX_H3_RUNNINGHUB_V1

    # ImplementationConfig：provider/凭据键/时长档位
    impl_cfg = [i for i in ALL_IMPLEMENTATIONS if i.name == 'minimax_h3_reference_compshare_v1'][0]
    assert impl_cfg.provider == TaskProvider.COMPSHARE
    assert impl_cfg.required_config_keys == ['compshare.public_key', 'compshare.private_key']
    assert impl_cfg.supported_durations == list(range(4, 11))
    dh_impl_cfg = [i for i in ALL_IMPLEMENTATIONS if i.name == 'digital_human_minimax_h3_compshare_v1'][0]
    assert dh_impl_cfg.supported_durations == list(range(4, 16))

    # DriverKey 映射（与任务类型 implementations 一致）
    assert DRIVER_IMPLEMENTATION_MAPPING[DriverKey.MINIMAX_H3_IMAGE_TO_VIDEO] == [
        DriverImplementation.MINIMAX_H3_RUNNINGHUB_V1,
        DriverImplementation.MINIMAX_H3_TURBO_RUNNINGHUB_V1,
        DriverImplementation.MINIMAX_H3_FIRST_LAST_AUTODL_V1,
        DriverImplementation.MINIMAX_H3_CHENYU_V1,
        DriverImplementation.MINIMAX_H3_I2V_XIANGONGYUN_V1,
        DriverImplementation.MINIMAX_H3_I2V_COMPSHARE_V1,
    ]

    # 双队列分流集合：compshare 全集 + 与仙宫云的并集
    assert COMPSHARE_IMPLEMENTATION_IDS == frozenset({
        DriverImplementationId.MINIMAX_H3_REFERENCE_COMPSHARE_V1,
        DriverImplementationId.MINIMAX_H3_I2V_COMPSHARE_V1,
        DriverImplementationId.MINIMAX_H3_KEYFRAME_REF_COMPSHARE_V1,
        DriverImplementationId.DIGITAL_HUMAN_MINIMAX_H3_COMPSHARE_V1,
    })
    assert DriverImplementationId.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1 in SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS
    assert DriverImplementationId.MINIMAX_H3_REFERENCE_COMPSHARE_V1 in SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS

    # driver_factory 注册
    registered = VideoDriverFactory._registered_drivers.get(
        DriverImplementation.MINIMAX_H3_REFERENCE_COMPSHARE_V1
    )
    assert registered is not None
    assert registered.__name__ == 'MinimaxH3ReferenceCompshareV1Driver'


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
        patch(f"{PROVIDER_MODULE}.get_dynamic_config_value", fake_get),
        patch(f"{PROVIDER_MODULE}.compshare_instance_manager", manager),
    )
    return patches, manager


def test_real_init_passes_with_accesskey_pair_and_pool_member():
    """根因回归：AccessKey ID+Secret 配好且池里有实例时，四个驱动都必须能真实实例化。"""
    patches, _ = _real_init_patches(
        {"compshare": {"public_key": "ak-id", "private_key": "ak-secret"}},
        [SimpleNamespace(instance_id=INSTANCE_ID)],
    )
    with patches[0], patches[1], patches[2], patches[3]:
        for cls in ALL_COMPSHARE_DRIVERS:
            driver = cls()
            assert driver._instance_uuid == INSTANCE_ID, cls.__name__
            assert driver._binding_error is None, cls.__name__


def test_real_init_missing_accesskey_secret_raises_config_error():
    """只配 AccessKey ID 不配 Secret：必须报配置错误且点名 AccessKey。"""
    patches, _ = _real_init_patches(
        {"compshare": {"public_key": "ak-id"}},
        [SimpleNamespace(instance_id=INSTANCE_ID)],
    )
    with patches[0], patches[1], patches[2], patches[3]:
        with pytest.raises(DriverConfigError) as exc_info:
            MinimaxH3ReferenceCompshareV1Driver()
    assert "AccessKey Secret" in str(exc_info.value)


def test_real_init_missing_accesskey_id_raises_config_error():
    """只配 Secret 不配 ID：同样判配置缺失。"""
    patches, _ = _real_init_patches(
        {"compshare": {"private_key": "ak-secret"}},
        [SimpleNamespace(instance_id=INSTANCE_ID)],
    )
    with patches[0], patches[1], patches[2], patches[3]:
        with pytest.raises(DriverConfigError) as exc_info:
            MinimaxH3ReferenceCompshareV1Driver()
    assert "AccessKey ID" in str(exc_info.value)


def test_real_init_empty_pool_raises_config_error():
    """凭据齐全但实例池为空：与仙宫云要求实例 UUID 同口径，判配置缺失。"""
    patches, _ = _real_init_patches(
        {"compshare": {"public_key": "ak-id", "private_key": "ak-secret"}},
        [],
    )
    with patches[0], patches[1], patches[2], patches[3]:
        with pytest.raises(DriverConfigError) as exc_info:
            MinimaxH3ReferenceCompshareV1Driver()
    assert "实例 UUID" in str(exc_info.value)


def test_xiangongyun_real_init_still_validates_api_token():
    """泛化回归：仙宫云凭据仍只认 xiangongyun.api_key（行为与泛化前一致）。"""
    fake_ok = _fake_get_dynamic({"xiangongyun": {"api_key": "tok", "instance_uuid": "u-1"}})
    with patch(f"{MECH_MODULE}.get_config", lambda: {}), \
         patch(f"{MECH_MODULE}.get_dynamic_config_value", fake_ok), \
         patch(f"{BASE_MODULE}.xiangongyun_instance_manager") as manager:
        manager.pool_members.return_value = []
        assert MinimaxH3ReferenceXiangongyunV1Driver()._instance_uuid == "u-1"

    fake_no_key = _fake_get_dynamic({"xiangongyun": {"instance_uuid": "u-1"}})
    with patch(f"{MECH_MODULE}.get_config", lambda: {}), \
         patch(f"{MECH_MODULE}.get_dynamic_config_value", fake_no_key), \
         patch(f"{BASE_MODULE}.xiangongyun_instance_manager") as manager:
        manager.pool_members.return_value = []
        with pytest.raises(DriverConfigError) as exc_info:
            MinimaxH3ReferenceXiangongyunV1Driver()
    assert "API Token" in str(exc_info.value)
