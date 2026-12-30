"""/api/parse-script 透传「生成 3D 导演台」开关与画布画幅（防回归）。

背景：画布剧本节点勾选「生成 3D 导演台」后前端照常发送 enable_director_stage，
但 /api/parse-script 手写的 request_config 字段清单漏了它——开关被静默丢弃、
按服务端默认关闭处理，画布拆分从不产出 three_scene_code（分镜帧既没有「创建
导演台」按钮，也不会自动跟随创建）。2026-12-19 修复。画幅 workflow_ratio 同理：
前端仅在开启 3D 导演台时携带，缺省不写该键（未开 3D 的请求幂等键保持不变）。

用 TestClient(server.app) 直打路由，鉴权 / 模型解析 / 算力检查 / 建任务全部打桩，
不连库、不发外网请求。
"""
import pytest
from fastapi.testclient import TestClient

# 正文须达到拆分最小字数（ScriptSplitConstants.MIN_SCRIPT_SPLIT_CHARS）
SCRIPT = "惊堂木开场，郑虎怒审。管事喊冤磕头。" * 20


@pytest.fixture
def captured(monkeypatch):
    """返回 captured['config']（最近一次 create_split_task 收到的 request_config）。"""
    import server

    captured = {"config": None}

    async def _resolve_user(auth_token, user_id):
        return 1

    def _resolve_model(model, vendor_id, model_id):
        return "deepseek-v4-flash", 3, 17

    async def _check_power(endpoint, method, headers):
        return True, "", {"computing_power": 100}

    async def _create_split_task(**kwargs):
        captured["config"] = kwargs.get("request_config")
        return 101, True

    monkeypatch.setattr(server, "CHECK_AUTH_TOKEN", False)
    # X-User-Id 一致性校验中间件会按 token 查库解析用户：单测不连库，打桩返回固定用户
    monkeypatch.setattr(
        "model.user_tokens.UserTokensModel.get_user_id_by_token",
        staticmethod(lambda token: 1 if token == "valid-token" else None),
    )
    monkeypatch.setattr(server, "resolve_authenticated_user_id", _resolve_user)
    monkeypatch.setattr(server, "normalize_authorization_token", lambda token: token)
    # 效果模式（3D 导演台的前提）仅商业版可用：单测环境按商业版口径放行
    monkeypatch.setattr(server.Edition, "is_community", staticmethod(lambda: False))
    monkeypatch.setattr(server, "_resolve_parse_script_model", _resolve_model)
    monkeypatch.setattr(server, "async_make_perseids_request", _check_power)
    monkeypatch.setattr(server, "create_split_task", _create_split_task)
    captured["client"] = TestClient(server.app)
    return captured


def _post(captured, body):
    payload = {"script_content": SCRIPT, "sequence_mode": "quality"}
    payload.update(body)
    return captured["client"].post(
        "/api/parse-script",
        json=payload,
        headers={"Authorization": "Bearer valid-token", "X-User-Id": "1"},
    )


def test_director_stage_switch_and_canvas_ratio_forwarded(captured):
    resp = _post(captured, {"enable_director_stage": True, "workflow_ratio": "16:9"})
    assert resp.status_code == 202, resp.text
    config = captured["config"]
    assert config["enable_director_stage"] is True
    assert config["workflow_ratio"] == "16:9"


def test_director_stage_string_true_parsed(captured):
    resp = _post(captured, {"enable_director_stage": "true"})
    assert resp.status_code == 202, resp.text
    assert captured["config"]["enable_director_stage"] is True


def test_switch_defaults_off_and_ratio_key_absent(captured):
    """未勾选：开关按服务端默认关闭；未开 3D 时不带画幅键（幂等键与修复前一致）。"""
    resp = _post(captured, {})
    assert resp.status_code == 202, resp.text
    config = captured["config"]
    assert config["enable_director_stage"] is False
    assert "workflow_ratio" not in config


def test_ratio_forwarded_whenever_present(captured):
    """「只在开启 3D 时携带画幅」是前端约定；后端只认有无，带了就透传。"""
    resp = _post(captured, {"enable_director_stage": False, "workflow_ratio": "9:16"})
    assert resp.status_code == 202, resp.text
    assert captured["config"]["enable_director_stage"] is False
    assert captured["config"]["workflow_ratio"] == "9:16"
