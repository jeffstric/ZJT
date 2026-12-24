"""server.py 未定义名称防回归：视频情感参考音提取、分段数字人提交回滚。

回归背景：
- _download_and_extract_audio_from_video 引用了未定义的 config，
  通过 emo_ref_video_url 提交时必报 NameError；
- _submit_segmented_digital_human 的回滚引用了未导入的 TASK_STATUS_FAILED，
  NameError 被 except 吞掉，已建的 tasks 行不会被置为失败。
"""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException


class _FakeProcess:
    returncode = 0

    def __init__(self, stdout):
        self._stdout = stdout

    async def communicate(self):
        return self._stdout, b""


def test_extract_audio_from_reference_video(monkeypatch, tmp_path):
    import server

    commands = []

    async def allow(url):
        return None

    async def save(response, path, ext, max_bytes):
        with open(path, "wb") as f:
            f.write(b"video")

    async def fake_exec(*cmd, **kwargs):
        commands.append(cmd)
        if len(commands) == 1:
            return _FakeProcess(b"5.0\n")
        with open(cmd[-1], "wb") as f:
            f.write(b"audio")
        return _FakeProcess(b"")

    class FakeResponse:
        headers = {"content-type": "video/mp4"}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        def raise_for_status(self):
            return None

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        def stream(self, method, url):
            return FakeResponse()

    monkeypatch.setattr(server, "_assert_proxy_fetch_target", allow)
    monkeypatch.setattr(server, "_save_downloaded_media", save)
    monkeypatch.setattr(server.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(server.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(
        server.FilePathConstants, "get_tts_audio_dir", staticmethod(lambda app_dir: str(tmp_path))
    )

    audio_path = asyncio.run(
        server._download_and_extract_audio_from_video("https://example.com/a.mp4")
    )

    assert audio_path.startswith(str(tmp_path))
    assert "ffprobe" in commands[0][0]
    assert "ffmpeg" in commands[1][0]


def test_segment_rollback_marks_task_failed(monkeypatch):
    import server
    from config.constant import TASK_STATUS_FAILED

    updates = []

    def fail(**kwargs):
        raise HTTPException(status_code=500, detail="compose failed")

    monkeypatch.setattr(server, "CHECK_AUTH_TOKEN", False)
    monkeypatch.setattr(server.AIToolsModel, "create", staticmethod(lambda **kwargs: 999))
    monkeypatch.setattr(
        server.AIToolsModel, "transition_status", staticmethod(lambda *args, **kwargs: True)
    )
    monkeypatch.setattr(server.TasksModel, "create", staticmethod(lambda **kwargs: None))
    monkeypatch.setattr(
        server.TasksModel,
        "get_by_type_and_task_id",
        staticmethod(lambda task_type, task_id: SimpleNamespace(id=7)),
    )
    monkeypatch.setattr(
        server.TasksModel,
        "update",
        staticmethod(lambda row_id, **kwargs: updates.append((row_id, kwargs))),
    )
    monkeypatch.setattr(server.ComposeJobModel, "create", staticmethod(fail))

    with pytest.raises(HTTPException):
        asyncio.run(
            server._submit_segmented_digital_human(
                user_id=1,
                auth_token=None,
                text="text",
                image_url="/upload/a.png",
                audio_url="/upload/a.wav",
                segment_paths=["/upload/s1.wav"],
                segment_durations=[5],
                segment_powers=[0],
                duration=5,
                max_edge=768,
                start_second=0,
            )
        )

    assert updates == [(7, {"status": TASK_STATUS_FAILED})]
