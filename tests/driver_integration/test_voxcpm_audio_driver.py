"""VoxCPM2 自托管音频生成驱动测试。

用 httpx.MockTransport 模拟 /generate 的流式响应，落盘目录重定向到临时目录：
不发真实网络请求，也不写项目的 upload 目录。
"""
import asyncio
import json
import tempfile
import unittest
from http import HTTPStatus
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from config.constant import UploadPathConstants
from config.tts_constants import VoxCpm2Constants
from config.unified_config import AsyncTaskImplementationId
from task.async_drivers import voxcpm_audio_driver as driver_module
from task.async_drivers.voxcpm_audio_driver import (
    VoxCpm2AudioDriver,
    build_project_id,
    new_file_uid,
    resolve_local_path,
)

_API_URL = "http://voxcpm.test:6010"
_API_KEY = "test-api-key"
_STYLE_PROMPT = "一位六十岁左右的北方老先生，声音低沉浑厚"
_TEXT = "大爷，这世道啊，就像一壶老酒。"
_AUDIO_BYTES = b"ID3" + b"\x00" * 64
# 仅用于超时用例：整体时限压到极小，配合慢流触发取消
_TINY_TIMEOUT_SECONDS = 0.05
_SLOW_STREAM_SECONDS = 0.3


class _SlowStream(httpx.AsyncByteStream):
    """首包延迟超过整体时限，用来触发外层 asyncio.wait_for 取消。"""

    async def __aiter__(self):
        await asyncio.sleep(_SLOW_STREAM_SECONDS)
        yield _AUDIO_BYTES


def _capture_transport(requests, response_factory):
    """构造记录请求的 MockTransport；response_factory(request) 返回 httpx.Response。"""
    async def handler(request):
        requests.append(request)
        return response_factory(request)

    return httpx.MockTransport(handler)


def _patched_httpx(transport):
    """替换驱动命名空间里的 httpx：只把 AsyncClient 换成走 MockTransport 的版本。"""
    def _async_client(**kwargs):
        return httpx.AsyncClient(transport=transport, **kwargs)

    return SimpleNamespace(
        AsyncClient=_async_client,
        Timeout=httpx.Timeout,
        TransportError=httpx.TransportError,
        Response=httpx.Response,
    )


def _ok_response(mode="design", seed="12345", content=_AUDIO_BYTES):
    return lambda request: httpx.Response(
        HTTPStatus.OK.value,
        headers={VoxCpm2Constants.HEADER_GENERATION_MODE: mode, VoxCpm2Constants.HEADER_SEED: seed},
        content=content,
    )


def _file_name(local_path):
    return local_path.rsplit("/", 1)[-1]


class TestProjectIdConvention(unittest.TestCase):
    """project_id ↔ 落盘文件的同名约定。"""

    def test_round_trip(self):
        uid = new_file_uid()
        self.assertEqual(
            resolve_local_path(build_project_id(uid)),
            f"upload/character/voice/vox_voice_{uid}.mp3",
        )

    def test_foreign_or_unsafe_ids_resolve_to_none(self):
        """非本驱动前缀、或唯一段夹带路径字符的 project_id 一律不拼路径。"""
        for project_id in ("mock_task_abc", "rh-123", "voxcpm_a/b", "voxcpm_../etc", "voxcpm_", None, 123):
            with self.subTest(project_id=project_id):
                self.assertIsNone(resolve_local_path(project_id))


class _DriverTestBase(unittest.TestCase):
    """落盘目录重定向到临时目录，并固定服务配置。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.voice_dir = root / UploadPathConstants.UPLOAD_ROOT / "character" / "voice"

        def _upload_subdir(*parts, ensure=True):
            path = root.joinpath(UploadPathConstants.UPLOAD_ROOT, *parts)
            path.mkdir(parents=True, exist_ok=True)
            return str(path)

        self._start_patch(driver_module, "get_project_root", lambda: str(root))
        self._start_patch(driver_module, "get_upload_subdir", _upload_subdir)
        self._set_api_config(_API_KEY)

    def _start_patch(self, target, attribute, replacement):
        patcher = patch.object(target, attribute, replacement)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _set_api_config(self, api_key):
        self._start_patch(
            driver_module, "get_voxcpm_config", lambda: {"api_url": _API_URL, "api_key": api_key}
        )

    def submit(self, response_factory):
        """跑一次 submit_task；response_factory(request) 决定服务端如何响应。"""
        requests = []
        transport = _capture_transport(requests, response_factory)
        with patch.object(driver_module, "httpx", _patched_httpx(transport)):
            result = asyncio.run(VoxCpm2AudioDriver().submit_task(_STYLE_PROMPT, _TEXT))
        return result, requests

    def assert_no_file_left(self):
        self.assertEqual(list(self.voice_dir.iterdir()), [])


class TestSubmitTask(_DriverTestBase):
    def test_impl_id(self):
        self.assertEqual(VoxCpm2AudioDriver().impl_id, AsyncTaskImplementationId.VOXCPM_AUDIO)

    def test_success_streams_audio_to_voice_dir(self):
        result, requests = self.submit(_ok_response())

        self.assertTrue(result["success"])
        local_path = resolve_local_path(result["project_id"])
        self.assertEqual(
            (self.voice_dir / _file_name(local_path)).read_bytes(), _AUDIO_BYTES
        )
        # 音色复现凭证随结果回传：X-Seed 转成 int
        self.assertEqual(result["result_data"], {"seed": 12345, "generation_mode": "design"})

        request = requests[0]
        self.assertEqual(str(request.url), f"{_API_URL}/generate")
        self.assertEqual(request.headers[VoxCpm2Constants.HEADER_API_KEY], _API_KEY)
        payload = json.loads(request.content)
        # style_prompt 原样作为 control_instruction 直传（与 RunningHub 同名输入同语义）
        self.assertEqual(payload["control_instruction"], _STYLE_PROMPT)
        self.assertEqual(payload["target_text"], _TEXT)
        self.assertEqual(payload["response_format"], VoxCpm2Constants.RESPONSE_FORMAT)
        self.assertEqual(payload["cfg_value"], VoxCpm2Constants.CFG_VALUE)

    def test_no_partial_file_left_after_success(self):
        self.submit(_ok_response())
        files = list(self.voice_dir.iterdir())
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].name.endswith(VoxCpm2Constants.AUDIO_EXTENSION))

    def test_non_design_mode_still_succeeds(self):
        result, _ = self.submit(_ok_response(mode="clone"))
        self.assertTrue(result["success"])
        self.assertEqual(result["result_data"]["generation_mode"], "clone")

    def test_cold_start_503_is_retryable(self):
        result, _ = self.submit(
            lambda request: httpx.Response(HTTPStatus.SERVICE_UNAVAILABLE.value, json={"detail": "Model is loading"})
        )
        self.assertFalse(result["success"])
        self.assertTrue(result["retry"])
        self.assertEqual(result["error_type"], "SYSTEM")
        self.assertIn(str(HTTPStatus.SERVICE_UNAVAILABLE.value), result["error"])
        self.assert_no_file_left()

    def test_server_rejection_is_not_retryable_and_keeps_detail(self):
        for status_code in (HTTPStatus.BAD_REQUEST.value, HTTPStatus.INTERNAL_SERVER_ERROR.value):
            with self.subTest(status_code=status_code):
                result, _ = self.submit(
                    lambda request: httpx.Response(status_code, json={"detail": "bad target_text"})
                )
                self.assertFalse(result["success"])
                self.assertFalse(result["retry"])
                self.assertIn("bad target_text", result["error"])

    def test_unauthorized_names_the_config_key(self):
        result, _ = self.submit(
            lambda request: httpx.Response(HTTPStatus.UNAUTHORIZED.value, json={"detail": "bad key"})
        )
        self.assertFalse(result["success"])
        self.assertFalse(result["retry"])
        self.assertIn(
            f"{VoxCpm2Constants.CONFIG_SECTION}.{VoxCpm2Constants.API_KEY_CONFIG_KEY}",
            result["error"],
        )

    def test_transport_error_is_retryable(self):
        def _disconnect(request):
            raise httpx.ConnectError("connection refused")

        result, _ = self.submit(_disconnect)
        self.assertFalse(result["success"])
        self.assertTrue(result["retry"])
        self.assertEqual(result["error_type"], "SYSTEM")
        self.assert_no_file_left()

    def test_empty_body_is_retryable_and_leaves_no_file(self):
        result, _ = self.submit(_ok_response(content=b""))
        self.assertFalse(result["success"])
        self.assertTrue(result["retry"])
        self.assert_no_file_left()

    def test_overall_timeout_is_retryable_and_leaves_no_file(self):
        with patch.object(VoxCpm2Constants, "GENERATE_TIMEOUT_SECONDS", _TINY_TIMEOUT_SECONDS):
            result, _ = self.submit(lambda request: httpx.Response(HTTPStatus.OK.value, stream=_SlowStream()))
        self.assertFalse(result["success"])
        self.assertTrue(result["retry"])
        self.assert_no_file_left()

    def test_empty_api_key_omits_auth_header(self):
        """内网直连免鉴权：未配置 key 时不带 X-API-Key 头。"""
        self._set_api_config("")

        result, requests = self.submit(_ok_response())

        self.assertTrue(result["success"])
        self.assertNotIn(VoxCpm2Constants.HEADER_API_KEY, requests[0].headers)


class TestCheckStatus(_DriverTestBase):
    def check_status(self, project_id):
        return asyncio.run(VoxCpm2AudioDriver().check_status(project_id))

    def test_file_present_returns_success_with_local_url(self):
        project_id = build_project_id(new_file_uid())
        local_path = resolve_local_path(project_id)
        self.voice_dir.mkdir(parents=True)
        (self.voice_dir / _file_name(local_path)).write_bytes(_AUDIO_BYTES)

        self.assertEqual(
            self.check_status(project_id),
            {"status": "SUCCESS", "result_url": f"/{local_path}"},
        )

    def test_file_missing_returns_failed(self):
        result = self.check_status(build_project_id(new_file_uid()))
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["error_type"], "SYSTEM")

    def test_foreign_project_id_returns_failed(self):
        result = self.check_status("mock_task_abc")
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["error_type"], "SYSTEM")


if __name__ == "__main__":
    unittest.main()
