"""
TTS 音频「本地加标」下载单测

覆盖移交文档（temp/tts_aigc_local_marking_handoff_20261128.md）验收口径：
- 下载成功 → 本地文件存在、audio_file_path 切换为本地路径；
- HTTP 404 / 超时 / 落盘异常 → 降级路径、不抛出；
- 本地已有文件短路不发请求；result_url 非法拒绝下载；
- resolve_upload_url_to_local_path 对 tts.upload_url 的映射正确性。

mock httpx（不真发网络请求）；依赖 stub 通过 tests/base/test_isolation.py
官方工具安装，与 tests/task/test_audio_task_utils.py 同一套 stub 集合。
"""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx

from tests.base.test_isolation import module_stub, stub_modules

# 真实 config.constant 是纯常量模块，可安全导入；audio_task 新增导入的语速归一化函数以真实实现注入 stub
from config.constant import normalize_dialogue_tts_speed as _normalize_dialogue_tts_speed

_running_hub_cfg = MagicMock()
_running_hub_cfg.AUDIO_STYLE_DEFAULT_PROMPT = '声音自然清晰，语气平稳，适合角色旁白'
_running_hub_cfg.AUDIO_STYLE_LLM_MAX_TOKENS = 256
_running_hub_cfg.AUDIO_STYLE_LLM_TEMPERATURE = 0.7

with stub_modules({
    'model': module_stub(
        'model',
        TasksModel=MagicMock(),
        AIAudioModel=MagicMock(),
        StoryboardModel=MagicMock(),
        StoryboardSceneModel=MagicMock(),
        StoryboardDialogueModel=MagicMock(),
    ),
    # audio_task 直接 import 这些子模块，需 mock 以避免触发真实 DB/配置加载
    'model.storyboard': module_stub(
        'model.storyboard',
        StoryboardModel=MagicMock(),
        StoryboardSceneModel=MagicMock(),
    ),
    'model.storyboard_dialogue': module_stub(
        'model.storyboard_dialogue',
        StoryboardDialogueModel=MagicMock(),
    ),
    # storyboard_dialogue_audio 已在真实模块中, 但测试里也 mock 掉避免 DB
    'model.storyboard_dialogue_audio': module_stub(
        'model.storyboard_dialogue_audio',
        StoryboardDialogueAudioModel=MagicMock(),
    ),
    # audio_task 引入 CDN mapping 后新增依赖；其模块内部依赖真实 DB 层，只能 mock
    'model.media_file_mapping': module_stub(
        'model.media_file_mapping',
        MediaFileEntity=MagicMock(),
    ),
    'utils.audio_duration_util': module_stub(
        'utils.audio_duration_util',
        probe_audio_duration=MagicMock(),
    ),
    'config.constant': module_stub(
        'config.constant',
        TASK_TYPE_GENERATE_AUDIO=10,
        AI_AUDIO_STATUS_PENDING=0,
        AI_AUDIO_STATUS_PROCESSING=1,
        AI_AUDIO_STATUS_COMPLETED=2,
        AI_AUDIO_STATUS_FAILED=-1,
        TASK_STATUS_QUEUED=0,
        TASK_STATUS_PROCESSING=1,
        TASK_STATUS_COMPLETED=2,
        TASK_STATUS_FAILED=-1,
        normalize_dialogue_tts_speed=_normalize_dialogue_tts_speed,
    ),
    'task.async_drivers.runninghub_audio_driver': module_stub(
        'task.async_drivers.runninghub_audio_driver',
        RunningHubAudioConfig=_running_hub_cfg,
    ),
    'utils.index_tts_util': MagicMock(),
    'config.config_util': MagicMock(),
    # AIGC 标识挂点（audio_task 落盘后写隐式标识+烧录开头节奏提示）：真实模块依赖
    # config 常量全量清单/DB/ffmpeg，mock 掉避免触发真实加载
    'utils.aigc_marking': module_stub(
        'utils.aigc_marking',
        mark_file_for_task=MagicMock(),
    ),
    'utils.aigc_explicit_marker': module_stub(
        'utils.aigc_explicit_marker',
        burn_explicit_label=MagicMock(),
    ),
    'model.aigc_explicit_opt_out': module_stub(
        'model.aigc_explicit_opt_out',
        AigcExplicitOptOutModel=MagicMock(),
    ),
}):
    from task.audio_task import (
        _download_tts_audio_to_local,
        _ensure_local_tts_audio,
    )
    # resolve_upload_url_to_local_path 为真实模块（utils.project_path 不在 stub 清单）
    from utils.project_path import resolve_upload_url_to_local_path

from config.tts_constants import TtsAudioDownloadConstants


def _run_async(coro):
    """辅助函数：在测试中运行异步函数"""
    return asyncio.run(coro)


# ---------- httpx 流式下载 fake ----------

class _FakeStreamResponse:
    def __init__(self, chunks=None, status_code=200, headers=None, exc=None):
        self._chunks = chunks or []
        self.status_code = status_code
        self.headers = headers or {}
        self._exc = exc

    def raise_for_status(self):
        if self._exc is not None:
            raise self._exc
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}",
                request=MagicMock(),
                response=MagicMock(),
            )

    async def aiter_bytes(self, chunk_size=None):
        for chunk in self._chunks:
            yield chunk


class _FakeAsyncStreamCtx:
    def __init__(self, response):
        self._response = response

    async def __aenter__(self):
        if isinstance(self._response, Exception):
            raise self._response
        return self._response

    async def __aexit__(self, *exc):
        return False


class _FakeAsyncClient:
    """记录 stream 调用的 httpx.AsyncClient 替身。"""

    calls = []  # 类级记录，便于断言"未发起请求"

    def __init__(self, response=None, **kwargs):
        self._response = response
        self.kwargs = kwargs

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def stream(self, method, url):
        _FakeAsyncClient.calls.append((method, url))
        return _FakeAsyncStreamCtx(self._response)


def _ok_response(chunks):
    return _FakeStreamResponse(chunks=chunks)


class _TmpUploadRoot(unittest.TestCase):
    """提供隔离的 upload 根目录，并把 resolve 映射 patch 过去。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.upload_root = Path(self._tmp.name)
        patcher = patch(
            'task.audio_task.resolve_upload_url_to_local_path',
            side_effect=self._resolve,
        )
        self.mocked_resolve = patcher.start()
        self.addCleanup(patcher.stop)
        _FakeAsyncClient.calls = []

    def _resolve(self, url_or_relative_path):
        """与真实实现同构的简化映射（已由 TestResolveUploadUrlMapping 单独验证真实实现）。"""
        from urllib.parse import unquote, urlparse
        path = url_or_relative_path.strip()
        if "://" in path:
            path = urlparse(path).path
        path = unquote(path)
        if "\\" in path:
            raise ValueError("非法的上传路径")
        if path.startswith("/upload/"):
            path = path[8:]
        elif path.startswith("upload/"):
            path = path[7:]
        if path.startswith("/"):
            raise ValueError("非法的上传路径")
        parts = [p for p in path.split("/") if p]
        if any(p in (".", "..") for p in parts):
            raise ValueError("非法的上传路径")
        return str(self.upload_root.joinpath(*parts).resolve())

    @property
    def target_wav(self) -> Path:
        return self.upload_root / "tts" / "result_audio" / "audio_20261128_103136_10c8c8dc.wav"

    @property
    def result_url(self) -> str:
        return "https://ailive.perseids.cn/upload/tts/result_audio/audio_20261128_103136_10c8c8dc.wav"


class TestDownloadTtsAudioToLocal(_TmpUploadRoot):

    def _patch_client(self, response):
        patcher = patch(
            'task.audio_task.httpx.AsyncClient',
            lambda **kwargs: _FakeAsyncClient(response=response, **kwargs),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_download_success_writes_local_file(self):
        """下载成功 → 本地文件存在、返回本地路径、无临时文件残留"""
        self._patch_client(_ok_response([b'RIFF', b'WAVEfmt data']))
        result = _run_async(_download_tts_audio_to_local(1, "audio_x.wav", self.result_url))
        self.assertTrue(self.target_wav.is_file())
        self.assertEqual(self.target_wav.read_bytes(), b'RIFFWAVEfmt data')
        self.assertEqual(Path(result).resolve(), self.target_wav.resolve())
        leftovers = [p for p in self.target_wav.parent.iterdir()]
        self.assertEqual(leftovers, [self.target_wav], "不应残留 .tmp 临时文件")

    def test_http_404_returns_none(self):
        """HTTP 404 → 降级返回 None，不抛出、不落盘"""
        self._patch_client(_FakeStreamResponse(status_code=404))
        result = _run_async(_download_tts_audio_to_local(1, "audio_x.wav", self.result_url))
        self.assertIsNone(result)
        self.assertFalse(self.target_wav.exists())

    def test_timeout_returns_none(self):
        """连接/读取超时 → 降级返回 None，不抛出"""
        self._patch_client(_FakeStreamResponse(exc=httpx.TimeoutException("timed out")))
        result = _run_async(_download_tts_audio_to_local(1, "audio_x.wav", self.result_url))
        self.assertIsNone(result)
        self.assertFalse(self.target_wav.exists())

    def test_write_failure_returns_none_and_no_tmp_left(self):
        """落盘失败（os.replace 异常）→ 降级返回 None，try/finally 清掉临时文件"""
        self._patch_client(_ok_response([b'data']))
        with patch('task.audio_task.os.replace', side_effect=OSError("disk full")):
            result = _run_async(_download_tts_audio_to_local(1, "audio_x.wav", self.result_url))
        self.assertIsNone(result)
        self.assertFalse(self.target_wav.exists())
        self.assertEqual(list(self.target_wav.parent.iterdir()), [], "异常后不应残留临时文件")

    def test_oversize_content_length_rejected(self):
        """Content-Length 超上限 → 拒绝下载，返回 None"""
        self._patch_client(_FakeStreamResponse(
            chunks=[b'x'], headers={'content-length': str(TtsAudioDownloadConstants.MAX_BYTES + 1)},
        ))
        result = _run_async(_download_tts_audio_to_local(1, "audio_x.wav", self.result_url))
        self.assertIsNone(result)
        self.assertFalse(self.target_wav.exists())

    def test_existing_local_file_short_circuits(self):
        """目标文件已存在 → 不发起任何网络请求，直接返回本地路径"""
        self.target_wav.parent.mkdir(parents=True, exist_ok=True)
        self.target_wav.write_bytes(b'local')
        result = _run_async(_download_tts_audio_to_local(1, "audio_x.wav", self.result_url))
        self.assertEqual(Path(result).resolve(), self.target_wav.resolve())
        self.assertEqual(_FakeAsyncClient.calls, [], "本地已有文件不应发起下载请求")

    def test_invalid_result_url_returns_none(self):
        """result_url 含 dot segment（路径穿越）→ 解析失败降级 None"""
        result = _run_async(_download_tts_audio_to_local(
            1, "evil.wav", "https://host/upload/tts/../secret/evil.wav"))
        self.assertIsNone(result)

    def test_timeout_constant_is_explicit(self):
        """httpx.Timeout 显式使用常量超时（红线 9：禁止无超时等待）"""
        captured = {}

        def _client_factory(**kwargs):
            captured.update(kwargs)
            return _FakeAsyncClient(response=_ok_response([b'd']))

        with patch('task.audio_task.httpx.AsyncClient', _client_factory):
            _run_async(_download_tts_audio_to_local(1, "audio_x.wav", self.result_url))
        self.assertEqual(
            captured.get('timeout'), httpx.Timeout(TtsAudioDownloadConstants.TIMEOUT_SECONDS),
        )


class TestEnsureLocalTtsAudio(_TmpUploadRoot):
    """挂点逻辑：AIGC 标识/CDN 注册前确保本机文件可用。"""

    def setUp(self):
        super().setUp()
        self.remote_path = "/home/appuser/comfyui_upload/tts/result_audio/audio_x.wav"

    def test_local_file_exists_keeps_path(self):
        """本机已有文件（共享卷/本机落盘部署）→ 原样返回，不触发下载"""
        self.target_wav.parent.mkdir(parents=True, exist_ok=True)
        self.target_wav.write_bytes(b'local')
        with patch('task.audio_task._download_tts_audio_to_local') as mock_dl:
            result = _run_async(_ensure_local_tts_audio(
                1, "audio_x.wav", self.result_url, str(self.target_wav)))
        self.assertEqual(Path(result).resolve(), self.target_wav.resolve())
        mock_dl.assert_not_called()

    def test_download_success_switches_to_local_path(self):
        """远端路径 + 下载成功 → audio_file_path 切换为本地路径"""
        self.assertFalse(self.target_wav.exists())
        with patch(
            'task.audio_task._download_tts_audio_to_local',
            side_effect=lambda *_a: str(self.target_wav),
        ) as mock_dl:
            result = _run_async(_ensure_local_tts_audio(
                1, "audio_x.wav", self.result_url, self.remote_path))
        self.assertEqual(Path(result).resolve(), self.target_wav.resolve())
        mock_dl.assert_called_once_with(1, "audio_x.wav", self.result_url)

    def test_download_failure_keeps_original_path(self):
        """下载失败（远端断连等）→ 保持原路径，后续跳过逻辑自然兜底"""
        with patch(
            'task.audio_task._download_tts_audio_to_local',
            side_effect=lambda *_a: None,
        ):
            result = _run_async(_ensure_local_tts_audio(
                1, "audio_x.wav", self.result_url, self.remote_path))
        self.assertEqual(result, self.remote_path)


class TestResolveUploadUrlMapping(unittest.TestCase):
    """真实 resolve_upload_url_to_local_path 映射正确性（文档 §5-1 预核实项）。"""

    UPLOAD_REL = "tts/result_audio/audio_20261128_103136_10c8c8dc.wav"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        patcher = patch('utils.project_path.get_upload_dir', return_value=self._tmp.name)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_full_upload_url_maps_to_tts_dir(self):
        """https://ailive.../upload/tts/result_audio/x.wav → <upload>/tts/result_audio/x.wav"""
        expected = str(Path(self._tmp.name).joinpath(*self.UPLOAD_REL.split("/")).resolve())
        actual = resolve_upload_url_to_local_path(
            f"https://ailive.perseids.cn/upload/{self.UPLOAD_REL}")
        self.assertEqual(Path(actual).resolve(), Path(expected).resolve())

    def test_leading_slash_upload_path_maps_same(self):
        """/upload/tts/... 形式映射一致"""
        expected = str(Path(self._tmp.name).joinpath(*self.UPLOAD_REL.split("/")).resolve())
        actual = resolve_upload_url_to_local_path(f"/upload/{self.UPLOAD_REL}")
        self.assertEqual(Path(actual).resolve(), Path(expected).resolve())

    def test_rejects_dot_segment(self):
        with self.assertRaises(ValueError):
            resolve_upload_url_to_local_path("https://host/upload/../secret/evil.wav")

    def test_rejects_backslash(self):
        with self.assertRaises(ValueError):
            resolve_upload_url_to_local_path("https://host/upload/tts\\evil.wav")


if __name__ == '__main__':
    unittest.main()
