"""POST /api/upload-agent-image 上传即魔数校验单测。

背景（2026-12-01）：上传端点此前只查扩展名 + 大小，而提交阶段
`server.py::_save_uploaded_image` 强制魔数校验，出现"能传上来但一提交就
500（文件内容与 .png 格式不符）"的口径割裂。现在上传即校验并按真实内容
纠正扩展名；无法纠正则 400 + 中文可读原因。
"""
import os
import shutil

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import script_writer
from model.user_tokens import UserTokensModel

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 64
HTML_BYTES = b"<!DOCTYPE html><html><script>alert(1)</script></html>"

UPLOAD_ROOT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "upload", "marketing", "pic",
)
SESSION_ID = "8c6b4e2a-1f3d-4a5b-9c7e-2d0f6a8b4c11"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(
        UserTokensModel, "get_user_id_by_token",
        staticmethod(lambda token: 1 if token == "valid-token" else None),
    )

    def _fake_dynamic(*keys, **kwargs):
        if keys == ("server", "is_local"):
            return True
        return kwargs.get("default")

    monkeypatch.setattr(script_writer, "get_dynamic_config_value", _fake_dynamic)
    monkeypatch.setattr(
        script_writer, "get_config",
        lambda: {"server": {"host": "http://test.local"}},
    )

    app = FastAPI()
    app.post("/api/upload-agent-image")(script_writer.upload_agent_image)
    return TestClient(app)


@pytest.fixture(autouse=True)
def _cleanup_session_dir():
    yield
    session_dir = os.path.join(UPLOAD_ROOT, SESSION_ID)
    if os.path.isdir(session_dir):
        shutil.rmtree(session_dir, ignore_errors=True)


def _post_image(client, content, filename):
    return client.post(
        "/api/upload-agent-image",
        files={"file": (filename, content, "image/png")},
        data={"session_id": SESSION_ID},
        headers={"Authorization": "Bearer valid-token"},
    )


def _session_files():
    session_dir = os.path.join(UPLOAD_ROOT, SESSION_ID)
    if not os.path.isdir(session_dir):
        return []
    return [f for f in os.listdir(session_dir) if not f.startswith(".")]


def test_png_content_accepted(client):
    resp = _post_image(client, PNG_BYTES, "a.png")

    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is True
    assert data["url"].endswith(".png")


def test_jpeg_content_declared_as_png_corrected(client):
    """JPEG 内容命名成 .png：按内容纠正为 .jpg 落盘，不再留到提交阶段才炸"""
    resp = _post_image(client, JPEG_BYTES, "wechat.png")

    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is True
    assert data["url"].endswith(".jpg")
    assert any(f.endswith(".jpg") for f in _session_files())


def test_html_disguised_as_png_rejected(client):
    resp = _post_image(client, HTML_BYTES, "evil.png")

    assert resp.status_code == 400
    assert resp.json()["success"] is False
    assert "格式不符" in resp.json()["error"]
    assert _session_files() == []


def test_missing_token_rejected(client):
    resp = client.post(
        "/api/upload-agent-image",
        files={"file": ("a.png", PNG_BYTES, "image/png")},
        data={"session_id": SESSION_ID},
    )
    assert resp.status_code == 401
