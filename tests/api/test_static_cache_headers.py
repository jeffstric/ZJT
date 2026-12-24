# -*- coding: utf-8 -*-
"""静态资源缓存头回归测试（ES 模块裸 URL 协商缓存）。

事故背景（2026-11-30）：HTML 入口脚本带 ?v=<version>.<file-hash> 指纹，但 ES 模块
相对导入（import './x.js'）是裸 URL，浏览器启发式缓存会在部署新代码后继续提供
旧模块，与新入口混搭导致模块图实例化失败——页面永久停在"正在打开故事板…"，
无任何报错、无 API 请求（main() 从未执行）。
修复：裸 URL 的 js/css/json 强制 Cache-Control: no-cache + ETag 304 协商。

二次事故（2026-12-17，「3D 面板锚点拖不动」）：.html 不在协商缓存分支内，
FileResponse 只发 etag+last-modified（无 Cache-Control）→ 启发式缓存。3D 空间
面板 iframe 地址 /editor.html?location_id=… 由宿主 JS 动态拼接、无指纹，且
Ctrl+F5 只强化顶层文档资源树、不覆盖动态 iframe 导航 → 用户浏览器数小时拿
旧 editor.html（有锚点渲染、无拖拽绑定），表现为"功能没实现"。
修复：裸 URL .html 与 js/css/json 同等待遇（no-cache + ETag 304 协商）。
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


def test_html_bare_url_gets_no_cache(client_cache_bust_on):
    """3D 面板 iframe（/editor.html?location_id=…）无指纹、动态导航，Ctrl+F5 不
    覆盖；裸 .html 必须协商缓存，防止启发式缓存拿旧 editor.html（2026-12-17）。"""
    resp = client_cache_bust_on.get("/editor.html", params={"location_id": "1"})
    assert resp.status_code == 200
    assert resp.headers["Cache-Control"] == "no-cache"
    assert resp.headers.get("etag")


def test_html_etag_revalidate_returns_304(client_cache_bust_on):
    resp = client_cache_bust_on.get("/editor.html", params={"location_id": "1"})
    etag = resp.headers["etag"]
    again = client_cache_bust_on.get(
        "/editor.html", params={"location_id": "1"}, headers={"If-None-Match": etag}
    )
    assert again.status_code == 304


def test_html_stale_etag_returns_200(client_cache_bust_on):
    resp = client_cache_bust_on.get(
        "/editor.html", params={"location_id": "1"},
        headers={"If-None-Match": '"stale-etag"'},
    )
    assert resp.status_code == 200
    assert resp.headers["Cache-Control"] == "no-cache"


def test_html_fingerprinted_url_not_forced_revalidate(client_cache_bust_on):
    """带 ?v= 指纹的 .html 引用内容变即 URL 变，不应被强制协商。"""
    resp = client_cache_bust_on.get("/editor.html", params={"v": "2.6.6.a1b2c3d4"})
    assert resp.status_code == 200
    assert resp.headers.get("Cache-Control") != "no-cache"


def test_html_cache_bust_disabled_uses_no_store(client_cache_bust_off):
    resp = client_cache_bust_off.get("/editor.html")
    assert resp.status_code == 200
    assert "no-store" in resp.headers["Cache-Control"]
