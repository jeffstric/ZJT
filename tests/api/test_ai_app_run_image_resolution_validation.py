"""/api/ai-app-run-image 分辨率按任务实现方支持列表校验（防回归）。

背景：参考生视频任务（minimax_h3_r2v，type=37）只支持 480P/720P；旧前端 /
旧工作流可能残留首帧模型（如 seedance）的高档位（1080P/4K）提交进来，此前
驱动静默回落 720P，成片分辨率与用户选择不一致。端点现在明确 400 拒绝并
提示合法档位。任务无任何实现方声明分辨率列表时不校验（老模型原行为）。
"""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient


def _make_task_config(res_values):
    """构造带 _get_implementations_info 的最小任务配置。"""
    impls = (
        [{"supported_video_resolutions": [{"value": v} for v in res_values]}]
        if res_values is not None
        else []
    )
    task_config = SimpleNamespace(
        category="image_to_video",
        _impls=impls,
    )
    task_config._get_implementations_info = lambda: impls
    return task_config


@pytest.fixture
def client(monkeypatch):
    import server

    monkeypatch.setattr(
        "model.user_tokens.UserTokensModel.get_user_id_by_token",
        staticmethod(lambda token: 1 if token == "valid-token" else None),
    )
    monkeypatch.setattr(server, "CHECK_AUTH_TOKEN", False)

    # type=37 → 只支持 480P/720P 的参考生任务
    monkeypatch.setattr(
        server.UnifiedConfigRegistry,
        "get_by_id",
        staticmethod(
            lambda task_id: (
                _make_task_config(["480P", "720P"])
                if int(task_id) == int(server.TaskTypeId.MINIMAX_H3_REFERENCE_TO_VIDEO)
                else None
            )
        ),
    )
    return TestClient(server.app)


def _post(client, resolution, task_id=37):
    return client.post(
        "/api/ai-app-run-image",
        data={
            "prompt": "两个人在房间里跳舞",
            "task_id": str(task_id),
            "image_mode": "multi_reference",
            "reference_image_urls": "https://cdn.example.com/ref.png",
            "resolution": resolution,
            "user_id": "1",
        },
        headers={"Authorization": "Bearer valid-token", "X-User-Id": "1"},
    )


def test_rejects_unsupported_resolution_for_ref2v(client):
    resp = _post(client, "1080P")
    assert resp.status_code == 400
    assert "仅支持" in resp.json()["detail"]
    assert "480P" in resp.json()["detail"] and "720P" in resp.json()["detail"]


def test_rejects_4k_for_ref2v(client):
    resp = _post(client, "4K")
    assert resp.status_code == 400
    assert "不支持分辨率" in resp.json()["detail"]


def test_accepts_supported_resolution_not_blocked_by_gate(client):
    # 720P 通过校验门：后续链路（DB/扣费）未 mock，允许非「分辨率拒绝」的报错
    resp = _post(client, "720P")
    if resp.status_code == 400:
        assert "不支持分辨率" not in resp.json().get("detail", "")
    # 大小写不敏感：小写 480p 也通过校验门
    resp2 = _post(client, "480p")
    if resp2.status_code == 400:
        assert "不支持分辨率" not in resp2.json().get("detail", "")


def test_task_without_resolution_list_not_validated(client, monkeypatch):
    import server

    # 无任何实现方声明分辨率列表的老模型：不校验，保持原行为
    monkeypatch.setattr(
        server.UnifiedConfigRegistry,
        "get_by_id",
        staticmethod(lambda task_id: _make_task_config(None)),
    )
    resp = _post(client, "1080P")
    if resp.status_code == 400:
        assert "不支持分辨率" not in resp.json().get("detail", "")


def test_to_frontend_dict_keeps_static_resolutions_when_runtime_impls_empty(monkeypatch):
    """运行时实现方全被过滤（无密钥等）时，前端能力选项不丢失：回落默认实现方静态声明。"""
    from config.unified_config import TaskTypeId, UnifiedConfigRegistry

    task = UnifiedConfigRegistry.get_by_id(TaskTypeId.MINIMAX_H3_REFERENCE_TO_VIDEO)
    monkeypatch.setattr(task, "_get_implementations_info", lambda: [])
    data = task.to_frontend_dict()
    impls = data.get("implementations") or []
    assert len(impls) == 1
    assert impls[0].get("runtime_unavailable") is True
    values = [r.get("value") for r in (impls[0].get("supported_video_resolutions") or [])]
    assert "480P" in values and "720P" in values
    assert impls[0].get("default_video_resolution") == "720P"
