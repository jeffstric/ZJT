"""音频异步任务成功后处理：自托管 VoxCPM2 产物走本地路径直通，不再下载。

同时覆盖 VoxCPM2 实现方在轮询侧（DRIVER_MAP / SUCCESS_HANDLER_MAP / mock 音频集合）的登记。
"""
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import model.character as model_character
import task.runninghub_async_task as rat
from config.unified_config import AsyncTaskImplementationId
from task.async_drivers.voxcpm_audio_driver import VoxCpm2AudioDriver

_VOXCPM = AsyncTaskImplementationId.VOXCPM_AUDIO
_LOCAL_URL = "/upload/character/voice/vox_voice_20261217_143025_a1b2c3d4.mp3"


def _task(params):
    task = SimpleNamespace(id=7, user_id=3)
    task.get_params_dict = lambda: params
    return task


class TestIsLocalUploadPath(unittest.TestCase):
    def test_local_upload_paths(self):
        self.assertTrue(rat._is_local_upload_path(_LOCAL_URL))
        self.assertTrue(rat._is_local_upload_path("upload/character/voice/rh_voice_a.wav"))

    def test_remote_urls_are_not_local(self):
        self.assertFalse(rat._is_local_upload_path("https://example.com/a.wav"))
        self.assertFalse(rat._is_local_upload_path("http://example.com/a.mp3"))

    def test_paths_outside_upload_are_not_local(self):
        self.assertFalse(rat._is_local_upload_path("/api/foo/upload/a.mp3"))
        self.assertFalse(rat._is_local_upload_path("data/audio.mp3"))


class TestHandleAudioTaskSuccess(unittest.TestCase):
    def test_local_path_skips_download_and_updates_character(self):
        """VoxCPM2 产物已在提交阶段落盘：不下载，直接把本地路径写进角色 default_voice。"""
        character_model = MagicMock()
        with patch.object(model_character, "CharacterModel", character_model), \
                patch("utils.audio_utils.download_and_save_character_voice") as download:
            rat._handle_audio_task_success(_task({"character_id": 42}), _LOCAL_URL)

        download.assert_not_called()
        character_model.update.assert_called_once_with(42, default_voice=_LOCAL_URL)

    def test_local_path_without_character_returns_local_path(self):
        """角色编辑页入口的 params 不带角色信息：返回本地相对路径供任务 result_url 使用。"""
        with patch("utils.audio_utils.download_and_save_character_voice") as download:
            local_path = rat._handle_audio_task_success(_task({}), _LOCAL_URL)

        download.assert_not_called()
        self.assertEqual(local_path, _LOCAL_URL.lstrip("/"))

    def test_remote_url_still_downloads(self):
        """RunningHub 远程 URL 行为不变：下载到本地后写本地路径。"""
        character_model = MagicMock()
        downloaded = "upload/character/voice/rh_voice_20261217_143025_a1b2c3d4.wav"
        with patch.object(model_character, "CharacterModel", character_model), \
                patch("utils.audio_utils.download_and_save_character_voice", return_value=downloaded) as download, \
                patch("config.config_util.get_config", return_value={}):
            rat._handle_audio_task_success(
                _task({"character_id": 42}), "https://example.com/a.wav"
            )

        download.assert_called_once_with(remote_url="https://example.com/a.wav", filename_prefix="rh_voice")
        character_model.update.assert_called_once_with(42, default_voice=f"/{downloaded}")


class TestVoxcpmRegistration(unittest.TestCase):
    def test_registered_in_poller_maps(self):
        self.assertIs(rat.DRIVER_MAP[_VOXCPM], VoxCpm2AudioDriver)
        self.assertIs(rat.SUCCESS_HANDLER_MAP[_VOXCPM], rat._handle_audio_task_success)
        # 音频类实现方：mock 轮询短路时返回 character_audio 预设
        self.assertIn(_VOXCPM, rat.AUDIO_IMPLEMENTATIONS)

    def test_not_in_post_processing_required(self):
        """音频后处理失败可回退 result_url，不属于「必须成功」的实现方。"""
        self.assertNotIn(_VOXCPM, rat.POST_PROCESSING_REQUIRED)


if __name__ == "__main__":
    unittest.main()
