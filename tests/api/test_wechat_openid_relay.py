"""微信内 openid 中转（固定出口 IP）单元测试。

覆盖方案 §5.2 行为表与 docs/backend/wechat_openid_relay.md：
- 开关关闭/未配置 → 不传 proxy、URL/参数/超时与改动前一致（回归保护）
- 开关开启 → 传入配置的 proxy（https:// 时为 httpx.Proxy 且带 ssl_context）
- 开启但 proxy_url 为空 → 503，且不发起任何请求（绝不静默直连）
- 中转不可达（连接异常/超时/407）→ 502，且未发起直连请求
- fallback_direct=true + 中转不可达 → 回落直连并打 WARNING
- 微信 40164 → 400 + success=false，日志含白名单提示
- 微信 40029 → 行为与现状一致
- 成功路径 → 响应结构 success/openid/access_token/expires_in 不变
- 日志中不出现 secret / code / openid / access_token / 代理凭据
"""
import asyncio
import json
import logging
import ssl
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx
import pytest
from fastapi import HTTPException

APP_ID = "wx_test_appid"
APP_SECRET = "test_secret_value_do_not_log"
CODE = "test_code_value_do_not_log"
OPENID = "o_test_openid_do_not_log"
ACCESS_TOKEN = "test_access_token_do_not_log"
PROXY_HTTP = "http://relay_user:relay_pass@203.0.113.10:13128"  # 203.0.113.0/24 为 RFC 5737 文档网段，禁止填真实中转地址
PROXY_HTTPS = "https://relay_user:relay_pass@203.0.113.10:13129"
WECHAT_URL = "https://api.weixin.qq.com/sns/oauth2/access_token"


class _FakeResponse:
    """httpx.Response 替身：接口只用到 status_code 与 json()。"""

    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


@pytest.fixture
def env(monkeypatch):
    """接管动态配置与 httpx.AsyncClient，记录每次构造参数与请求。"""
    import server as server_mod

    state = {
        "config": {
            "pay.wxpay.appId": APP_ID,
            "pay.wxpay.appSecret": APP_SECRET,
        },
        "inits": [],       # 每次 AsyncClient 构造参数
        "requests": [],    # 每次 get 的 url / params
        "behavior": None,  # None | Exception | _FakeResponse | callable(第 n 次请求)
    }

    def _fake_dynamic_config(*keys, default=None):
        return state["config"].get(".".join(keys), default)

    monkeypatch.setattr(server_mod, "get_dynamic_config_value", _fake_dynamic_config)

    class _RecordingClient:
        def __init__(self, **kwargs):
            state["inits"].append(kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url, params=None):
            state["requests"].append({"url": url, "params": dict(params or {})})
            behavior = state["behavior"]
            if callable(behavior) and not isinstance(behavior, _FakeResponse):
                return behavior(len(state["requests"]))
            if isinstance(behavior, BaseException):
                raise behavior
            return behavior

    monkeypatch.setattr(server_mod.httpx, "AsyncClient", _RecordingClient)
    return state, server_mod


def _run(server_mod, code=CODE):
    return asyncio.run(server_mod.get_wechat_openid(code))


def _body(resp):
    return json.loads(resp.body)


def test_disabled_keeps_legacy_direct_path(env):
    """开关关闭/未配置：直连、不传 proxy、超时 30s、URL/参数与改动前完全一致。"""
    state, server_mod = env
    state["behavior"] = _FakeResponse(
        {"openid": OPENID, "access_token": ACCESS_TOKEN, "expires_in": 7200}
    )

    resp = _run(server_mod)

    assert state["inits"] == [{"timeout": 30.0}], "关闭时只能有 timeout=30.0，不得传 proxy"
    assert state["requests"][0]["url"] == WECHAT_URL
    assert state["requests"][0]["params"] == {
        "appid": APP_ID,
        "secret": APP_SECRET,
        "code": CODE,
        "grant_type": "authorization_code",
    }
    assert resp.status_code == 200
    assert _body(resp) == {
        "success": True,
        "openid": OPENID,
        "access_token": ACCESS_TOKEN,
        "expires_in": 7200,
    }


def test_quoted_false_string_is_still_disabled(env):
    """YAML 里把 enabled 写成带引号的 "false" 时不得被 bool() 误判为 True。"""
    state, server_mod = env
    state["config"]["pay.wxpay.openid_relay.enabled"] = "false"
    state["config"]["pay.wxpay.openid_relay.proxy_url"] = PROXY_HTTP
    state["behavior"] = _FakeResponse({"openid": OPENID})

    _run(server_mod)

    assert "proxy" not in state["inits"][0]


def test_enabled_http_proxy_is_passed(env):
    """开启 + http 代理：proxy 与 timeout_seconds 生效，响应结构不变。"""
    state, server_mod = env
    state["config"]["pay.wxpay.openid_relay.enabled"] = True
    state["config"]["pay.wxpay.openid_relay.proxy_url"] = PROXY_HTTP
    state["config"]["pay.wxpay.openid_relay.timeout_seconds"] = 12
    state["behavior"] = _FakeResponse(
        {"openid": OPENID, "access_token": ACCESS_TOKEN, "expires_in": 7200}
    )

    resp = _run(server_mod)

    assert state["inits"][0]["proxy"] == PROXY_HTTP
    assert state["inits"][0]["timeout"] == 12.0
    assert _body(resp) == {
        "success": True,
        "openid": OPENID,
        "access_token": ACCESS_TOKEN,
        "expires_in": 7200,
    }


def test_enabled_https_proxy_uses_httpx_proxy_with_ssl_context(env):
    """开启 + https 代理：必须是 httpx.Proxy 且带 ssl_context（仅校验中转自签证书）。"""
    state, server_mod = env
    state["config"]["pay.wxpay.openid_relay.enabled"] = True
    state["config"]["pay.wxpay.openid_relay.proxy_url"] = PROXY_HTTPS
    state["behavior"] = _FakeResponse({"openid": OPENID})

    _run(server_mod)

    proxy = state["inits"][0]["proxy"]
    assert isinstance(proxy, httpx.Proxy)
    assert str(proxy.url).startswith("https://")
    assert isinstance(proxy.ssl_context, ssl.SSLContext)
    assert proxy.auth == ("relay_user", "relay_pass")


def test_enabled_without_proxy_url_refuses_to_serve(env):
    """开启但 proxy_url 为空：503，且不发起任何请求（绝不静默直连）。"""
    state, server_mod = env
    state["config"]["pay.wxpay.openid_relay.enabled"] = True

    with pytest.raises(HTTPException) as exc:
        _run(server_mod)

    assert exc.value.status_code == 503
    assert state["inits"] == []
    assert state["requests"] == []


@pytest.mark.parametrize("behavior", [
    httpx.ConnectError("connection refused"),
    httpx.ConnectTimeout("connect timeout"),
    httpx.ProxyError("Proxy returned status code 407 in response to CONNECT request"),
    _FakeResponse({"errcode": 407}, status_code=407),
])
def test_relay_unavailable_returns_502_without_direct_fallback(env, behavior):
    """中转不可达/超时/407 → 502，且不得发起直连请求。"""
    state, server_mod = env
    state["config"]["pay.wxpay.openid_relay.enabled"] = True
    state["config"]["pay.wxpay.openid_relay.proxy_url"] = PROXY_HTTP
    state["behavior"] = behavior

    with pytest.raises(HTTPException) as exc:
        _run(server_mod)

    assert exc.value.status_code == 502
    assert "中转节点不可用" in str(exc.value.detail)
    assert len(state["inits"]) == 1, "不得回落直连"
    assert state["inits"][0]["proxy"] == PROXY_HTTP


def test_fallback_direct_retries_without_proxy(env, caplog):
    """fallback_direct=true + 中转不可达 → 回落直连一次并打 WARNING。"""
    state, server_mod = env
    state["config"]["pay.wxpay.openid_relay.enabled"] = True
    state["config"]["pay.wxpay.openid_relay.proxy_url"] = PROXY_HTTP
    state["config"]["pay.wxpay.openid_relay.fallback_direct"] = True

    def _behavior(n):
        if n == 1:
            raise httpx.ConnectError("connection refused")
        return _FakeResponse(
            {"openid": OPENID, "access_token": ACCESS_TOKEN, "expires_in": 7200}
        )

    state["behavior"] = _behavior
    caplog.set_level(logging.WARNING)

    resp = _run(server_mod)

    assert len(state["inits"]) == 2
    assert state["inits"][0]["proxy"] == PROXY_HTTP
    assert "proxy" not in state["inits"][1], "回落请求不得带 proxy"
    assert _body(resp)["success"] is True
    assert any(
        rec.levelno == logging.WARNING and "回落直连" in rec.getMessage()
        for rec in caplog.records
    )


def test_wechat_40164_returns_400_and_logs_whitelist_hint(env, caplog):
    """微信 40164：400 + success=false，日志点明白名单。"""
    state, server_mod = env
    state["config"]["pay.wxpay.openid_relay.enabled"] = True
    state["config"]["pay.wxpay.openid_relay.proxy_url"] = PROXY_HTTP
    state["behavior"] = _FakeResponse(
        {"errcode": 40164, "errmsg": "invalid ip 203.0.113.10 not in whitelist"}
    )
    caplog.set_level(logging.ERROR)

    resp = _run(server_mod)

    assert resp.status_code == 400
    body = _body(resp)
    assert body["success"] is False
    assert body["message"] == "invalid ip 203.0.113.10 not in whitelist"
    assert any("白名单" in rec.getMessage() for rec in caplog.records)


def test_wechat_40029_behavior_unchanged(env):
    """微信 40029（code 无效）：正常业务错误，行为与现状一致。"""
    state, server_mod = env
    state["behavior"] = _FakeResponse({"errcode": 40029, "errmsg": "invalid code"})

    resp = _run(server_mod)

    assert resp.status_code == 400
    assert _body(resp) == {"success": False, "message": "invalid code"}


def test_logs_never_contain_sensitive_values(env, caplog):
    """成功/业务失败/中转故障三类路径的日志都不得出现敏感值与代理凭据。"""
    state, server_mod = env
    state["config"]["pay.wxpay.openid_relay.enabled"] = True
    state["config"]["pay.wxpay.openid_relay.proxy_url"] = PROXY_HTTP
    caplog.set_level(logging.DEBUG)

    state["behavior"] = _FakeResponse(
        {"openid": OPENID, "access_token": ACCESS_TOKEN, "expires_in": 7200}
    )
    _run(server_mod)

    state["behavior"] = _FakeResponse({"errcode": 40029, "errmsg": "invalid code"})
    _run(server_mod)

    state["behavior"] = httpx.ConnectError("connection refused")
    with pytest.raises(HTTPException):
        _run(server_mod)

    text = caplog.text
    for secret in (APP_SECRET, CODE, OPENID, ACCESS_TOKEN, "relay_pass"):
        assert secret not in text, f"日志泄露敏感值: {secret}"
