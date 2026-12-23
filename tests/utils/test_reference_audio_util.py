"""参考音频生成通道选择（RunningHub / 自托管 VoxCPM2）单测。

动态配置统一在 utils.reference_audio_util 命名空间里打桩，不读数据库。
"""
import unittest
from unittest.mock import patch

from config.tts_constants import ReferenceAudioConstants, VoxCpm2Constants
from config.unified_config import AsyncTaskImplementationId
from utils import reference_audio_util as util

_PROVIDER_KEY = ".".join(
    (ReferenceAudioConstants.PROVIDER_CONFIG_SECTION, ReferenceAudioConstants.PROVIDER_CONFIG_KEY)
)
_RUNNINGHUB_KEY = "runninghub.api_key"


def _dynamic_config(values):
    """按配置键返回预设值的动态配置桩；未列出的键返回调用方给的 default。"""
    def fake_get(*keys, default=None):
        return values.get(".".join(keys), default)

    return patch.object(util, "get_dynamic_config_value", fake_get)


class TestGetReferenceAudioImplementation(unittest.TestCase):
    def test_defaults_to_voxcpm(self):
        """缺省全部走自托管 VoxCPM2：地址与 Key 都有内置默认值，部署即用。"""
        with _dynamic_config({}):
            self.assertEqual(
                util.get_reference_audio_provider(), ReferenceAudioConstants.PROVIDER_VOXCPM
            )
            self.assertEqual(
                util.get_reference_audio_implementation(),
                AsyncTaskImplementationId.VOXCPM_AUDIO,
            )

    def test_switches_to_runninghub_for_fallback(self):
        with _dynamic_config({_PROVIDER_KEY: "runninghub"}):
            self.assertEqual(
                util.get_reference_audio_implementation(),
                AsyncTaskImplementationId.RUNNINGHUB_AUDIO,
            )

    def test_provider_value_is_normalized(self):
        with _dynamic_config({_PROVIDER_KEY: "  VoxCPM "}):
            self.assertEqual(
                util.get_reference_audio_provider(), ReferenceAudioConstants.PROVIDER_VOXCPM
            )

    def test_unknown_value_falls_back_to_default(self):
        """非法取值不能让功能不可用：回退缺省通道（VoxCPM2）。"""
        with _dynamic_config({_PROVIDER_KEY: "some-other-vendor"}):
            self.assertEqual(
                util.get_reference_audio_implementation(),
                AsyncTaskImplementationId.VOXCPM_AUDIO,
            )


class TestCheckReferenceAudioProviderConfigured(unittest.TestCase):
    def test_default_provider_needs_no_configuration(self):
        """缺省 VoxCPM2 通道无需任何配置即可用（地址与 Key 内置）。"""
        with _dynamic_config({}):
            self.assertIsNone(util.check_reference_audio_provider_configured())

    def test_runninghub_without_key_reports_config_key(self):
        with _dynamic_config({_PROVIDER_KEY: "runninghub"}):
            error = util.check_reference_audio_provider_configured()
        self.assertIsNotNone(error)
        self.assertIn(_RUNNINGHUB_KEY, error)

    def test_runninghub_with_key_is_available(self):
        with _dynamic_config({_PROVIDER_KEY: "runninghub", _RUNNINGHUB_KEY: "rh-key"}):
            self.assertIsNone(util.check_reference_audio_provider_configured())


class TestGetVoxcpmConfig(unittest.TestCase):
    def test_reads_url_and_key(self):
        with _dynamic_config({"tts.voxcpm_api_url": "http://192.168.10.101:6010/", "tts.voxcpm_api_key": " k "}):
            self.assertEqual(
                util.get_voxcpm_config(),
                {"api_url": "http://192.168.10.101:6010", "api_key": "k"},
            )

    def test_blank_values_fall_back_to_defaults(self):
        """地址留空回退内置公网入口；Key 留空回退内置默认 Key（公网入口开箱即用）。"""
        with _dynamic_config({"tts.voxcpm_api_url": "  ", "tts.voxcpm_api_key": None}):
            self.assertEqual(
                util.get_voxcpm_config(),
                {"api_url": VoxCpm2Constants.DEFAULT_API_URL, "api_key": VoxCpm2Constants.DEFAULT_API_KEY},
            )


if __name__ == "__main__":
    unittest.main()
