# -*- coding: utf-8 -*-
"""静态资源缓存头回归测试（ES 模块裸 URL 协商缓存）。

事故背景（2026-11-30）：HTML 入口脚本带 ?v=<version>.<file-hash> 指纹，但 ES 模块
相对导入（import './x.js'）是裸 URL，浏览器启发式缓存会在部署新代码后继续提供
旧模块，与新入口混搭导致模块图实例化失败——页面永久停在"正在打开故事板…"，
无任何报错、无 API 请求（main() 从未执行）。
修复：裸 URL 的 js/css/json 强制 Cache-Control: no-cache + ETag 304 协商。
"""
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client_cache_bust_on(monkeypatch):
    import server

    monkeypatch.setattr(server, "CACHE_BUST_ENABLED", True)
    return TestClient(server.app)


@pytest.fixture
def client_cache_bust_off(monkeypatch):
    import server

    monkeypatch.setattr(server, "CACHE_BUST_ENABLED", False)
    return TestClient(server.app)


def test_bare_module_url_gets_no_cache(client_cache_bust_on):
    """裸 URL（ES 模块相对导入）必须协商缓存，防止旧模块混搭。"""
    resp = client_cache_bust_on.get("/js/storyboard/state.js")
    assert resp.status_code == 200
    assert resp.headers["Cache-Control"] == "no-cache"
    assert resp.headers.get("etag")


def test_fingerprinted_url_not_forced_revalidate(client_cache_bust_on):
    """带 ?v= 指纹的引用内容变即 URL 变，不应被强制协商（保持启发式缓存）。"""
    resp = client_cache_bust_on.get("/js/storyboard/state.js", params={"v": "2.6.6.a1b2c3d4"})
    assert resp.status_code == 200
    assert resp.headers.get("Cache-Control") != "no-cache"


def test_etag_revalidate_returns_304(client_cache_bust_on):
    resp = client_cache_bust_on.get("/js/storyboard/state.js")
    etag = resp.headers["etag"]
    again = client_cache_bust_on.get(
        "/js/storyboard/state.js", headers={"If-None-Match": etag}
    )
    assert again.status_code == 304


def test_stale_etag_returns_200(client_cache_bust_on):
    resp = client_cache_bust_on.get(
        "/js/storyboard/state.js", headers={"If-None-Match": '"stale-etag"'}
    )
    assert resp.status_code == 200


def test_cache_bust_disabled_uses_no_store(client_cache_bust_off):
    resp = client_cache_bust_off.get("/js/storyboard/state.js")
    assert resp.status_code == 200
    assert "no-store" in resp.headers["Cache-Control"]
