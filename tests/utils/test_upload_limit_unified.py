"""上传大小限制统一口径测试。

守护「前端显示值 = 后端实际生效上限」：
1. 实际生效上限 = min(动态配置 upload.max_*_size_mb, 安全硬上限)，非法配置回退默认；
2. 各入口（config-upload / image-to-video / 画布落盘 / 资产参考图 / agent / 分镜）
   使用的生效值与 utils.media_upload 统一函数一致；
3. 前端兜底默认值与后端默认一致，防止前端写死数字后与后端漂移。
"""
import asyncio
import inspect
import io
import json
import re
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import UploadFile
from starlette.datastructures import Headers

import server
from api import script_writer as sw
from config.constant import (
    CHARACTER_VOICE_MAX_DURATION,
    MediaUploadSafetyConstants,
    UPLOAD_MAX_AUDIO_SIZE_MB_DEFAULT,
    UPLOAD_MAX_IMAGE_SIZE_MB_DEFAULT,
    UPLOAD_MAX_VIDEO_DURATION_SECONDS_DEFAULT,
    UPLOAD_MAX_VIDEO_SIZE_MB_DEFAULT,
)
from utils.media_upload import (
    UploadValidationError,
    effective_upload_limit_mb,
    hard_limit_bytes_for_kind,
    media_kind_for_ext,
    resolve_upload_limit_bytes_for_ext,
    resolve_upload_limit_mb,
)

ROOT = Path(__file__).resolve().parents[2]
MB = 1024 * 1024
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
MP4_BYTES = b"\x00\x00\x00\x20ftypisom" + b"\x00" * 64


def _reader(values):
    """构造 get_dynamic_config_value 替身。"""
    def reader(*keys, default=None):
        return values.get(tuple(keys), default)
    return reader


def _upload(filename, content, content_type=None):
    headers = Headers({'content-type': content_type}) if content_type else Headers({})
    return UploadFile(io.BytesIO(content), filename=filename, headers=headers)


class TestUnifiedLimitCalculation:
    def test_hard_limits_and_defaults(self):
        assert hard_limit_bytes_for_kind('image') == MediaUploadSafetyConstants.MAX_IMAGE_SIZE
        assert MediaUploadSafetyConstants.MAX_IMAGE_SIZE == 20 * MB
        assert MediaUploadSafetyConstants.MAX_VIDEO_SIZE == 200 * MB
        assert MediaUploadSafetyConstants.MAX_AUDIO_SIZE == 50 * MB
        assert UPLOAD_MAX_IMAGE_SIZE_MB_DEFAULT == 10
        assert UPLOAD_MAX_VIDEO_SIZE_MB_DEFAULT == 50
        assert UPLOAD_MAX_AUDIO_SIZE_MB_DEFAULT == 20
        assert UPLOAD_MAX_VIDEO_DURATION_SECONDS_DEFAULT == 30

    def test_configured_below_hard_limit_wins(self):
        assert effective_upload_limit_mb('image', 5) == 5
        assert effective_upload_limit_mb('video', 50) == 50
        assert effective_upload_limit_mb('audio', 15) == 15

    def test_configured_above_hard_limit_is_clamped(self):
        assert effective_upload_limit_mb('image', 999) == 20
        assert effective_upload_limit_mb('video', 999) == 200
        assert effective_upload_limit_mb('audio', 999) == 50

    @pytest.mark.parametrize('bad', [None, '', 'abc', 0, -1])
    def test_invalid_config_falls_back_to_default(self, bad):
        assert effective_upload_limit_mb('image', bad) == UPLOAD_MAX_IMAGE_SIZE_MB_DEFAULT
        assert effective_upload_limit_mb('video', bad) == UPLOAD_MAX_VIDEO_SIZE_MB_DEFAULT
        assert effective_upload_limit_mb('audio', bad) == UPLOAD_MAX_AUDIO_SIZE_MB_DEFAULT

    def test_scene_3d_only_hard_limit(self):
        assert effective_upload_limit_mb('scene_3d', 1) == 50
        assert resolve_upload_limit_mb('scene_3d') == 50

    def test_media_kind_mapping(self):
        assert media_kind_for_ext('.PNG') == 'image'
        assert media_kind_for_ext('.mp4') == 'video'
        assert media_kind_for_ext('.mp3') == 'audio'
        assert media_kind_for_ext('.glb') == 'scene_3d'
        # 未知扩展名与 max_upload_size_for_ext 兜底分支保持一致
        assert media_kind_for_ext('.unknown') == 'audio'

    def test_resolve_uses_reader_and_clamps(self):
        assert resolve_upload_limit_mb('image', _reader({('upload', 'max_image_size_mb'): 999})) == 20
        assert resolve_upload_limit_mb('image', _reader({('upload', 'max_image_size_mb'): 3})) == 3
        assert resolve_upload_limit_mb('image', _reader({})) == UPLOAD_MAX_IMAGE_SIZE_MB_DEFAULT
        assert resolve_upload_limit_bytes_for_ext(
            '.png', _reader({('upload', 'max_image_size_mb'): 3})
        ) == 3 * MB


class TestEndpointsShareEffectiveLimit:
    def test_config_upload_endpoint_returns_effective_values(self, monkeypatch):
        monkeypatch.setattr(server, 'get_dynamic_config_value', _reader({
            ('upload', 'max_image_size_mb'): 999,
            ('upload', 'max_video_size_mb'): 30,
            ('upload', 'max_audio_size_mb'): 15,
            ('upload', 'max_video_duration_seconds'): 12,
        }))
        response = asyncio.run(server.get_upload_config.__wrapped__(SimpleNamespace()))
        data = json.loads(response.body.decode('utf-8'))['data']
        # 超硬上限的配置被 clamp，前端拿到的就是后端实际生效值
        assert data['max_image_size_mb'] == 20
        assert data['max_video_size_mb'] == 30
        assert data['max_audio_size_mb'] == 15
        assert data['max_video_duration_seconds'] == 12

    def test_image_to_video_endpoint_uses_effective_limit(self, monkeypatch, tmp_path):
        monkeypatch.setattr(server, 'get_auth_user_id', lambda request: 1)
        monkeypatch.setattr(server, 'get_upload_subdir', lambda *args: str(tmp_path))
        monkeypatch.setattr(server, '_get_request_host', lambda request: 'localhost:13005')
        monkeypatch.setattr(server, 'get_dynamic_config_value', _reader({
            ('upload', 'image_to_video', 'subdir'): 'image_to_video',
            ('upload', 'max_image_size_mb'): 999,
            ('upload', 'max_video_size_mb'): 30,
            ('upload', 'max_audio_size_mb'): 15,
        }))
        captured = {}

        def fake_save(upload_file, file_path, ext, max_size_bytes=None):
            captured['max_size_bytes'] = max_size_bytes
            raise UploadValidationError('文件大小超过限制')

        monkeypatch.setattr(server, 'save_upload_chunked', fake_save)
        response = asyncio.run(server.upload_image_to_video_media.__wrapped__(
            SimpleNamespace(), _upload('a.png', PNG_BYTES, 'image/png'), 'image', 1
        ))
        assert response.status_code == 400
        assert captured['max_size_bytes'] == 20 * MB

    def test_asset_reference_image_uses_effective_limit(self, monkeypatch):
        monkeypatch.setattr(server, 'get_dynamic_config_value', _reader({
            ('upload', 'max_image_size_mb'): 2,
        }))
        ok, _ = asyncio.run(server._validate_image_size(_upload('a.png', PNG_BYTES)))
        assert ok is True

        oversized = _upload('big.png', PNG_BYTES + b'\x00' * (3 * MB))
        ok, message = asyncio.run(server._validate_image_size(oversized))
        assert ok is False
        assert '2MB' in message

    def test_canvas_asset_save_uses_effective_limit(self, monkeypatch, tmp_path):
        monkeypatch.setattr(server, 'get_upload_subdir', lambda *args: str(tmp_path))
        monkeypatch.setattr(server, 'get_dynamic_config_value', _reader({
            ('upload', 'max_video_size_mb'): 40,
        }))
        captured = {}

        def fake_save(upload_file, file_path, ext, max_size_bytes=None):
            captured['ext'] = ext
            captured['max_size_bytes'] = max_size_bytes
            raise UploadValidationError('文件大小超过限制')

        monkeypatch.setattr(server, 'save_upload_chunked', fake_save)
        with pytest.raises(UploadValidationError):
            server._save_user_asset(_upload('clip.mp4', MP4_BYTES), 1, 'workflow', 'localhost')
        assert captured['ext'] == '.mp4'
        assert captured['max_size_bytes'] == 40 * MB

    def test_agent_audio_upload_uses_effective_limit(self, monkeypatch):
        session_id = str(uuid.uuid4())
        monkeypatch.setattr(sw, 'get_dynamic_config_value', _reader({
            ('upload', 'max_audio_size_mb'): 1,
        }))

        class _FakeUpload:
            filename = 'a.mp3'

            async def read(self):
                return b'\x00' * (2 * MB)

        response = asyncio.run(sw.upload_agent_audio.__wrapped__(
            SimpleNamespace(headers={'authorization': 'Bearer test-token'}, query_params={}),
            _FakeUpload(),
            session_id,
        ))
        payload = json.loads(response.body.decode('utf-8'))
        assert response.status_code == 400
        assert payload['error'] == '音频大小不能超过 1MB'

    def test_storyboard_uses_unified_limit(self):
        source = (ROOT / 'api/storyboard.py').read_text(encoding='utf-8')
        assert 'resolve_upload_limit_mb' in source
        # 分镜私有默认（图片 20MB / 时长 15 秒）已并入全局口径
        assert 'STORYBOARD_IMAGE_MAX_SIZE_MB_DEFAULT' not in source
        assert 'STORYBOARD_VIDEO_MAX_SIZE_MB_DEFAULT' not in source
        assert 'STORYBOARD_VIDEO_MAX_DURATION_SECONDS_DEFAULT' not in source
        assert 'UPLOAD_MAX_VIDEO_DURATION_SECONDS_DEFAULT' in source


    def test_server_config_reports_effective_limits(self, monkeypatch):
        """前端读取的 /api/system/server-config 下发值 = 统一生效上限。"""
        from api import system as system_api

        reader = _reader({
            ('upload', 'max_image_size_mb'): 999,
            ('upload', 'max_video_size_mb'): 30,
            ('upload', 'max_audio_size_mb'): 15,
            ('upload', 'max_video_duration_seconds'): 12,
        })
        monkeypatch.setattr(system_api, 'get_dynamic_config_value', reader)
        payload = asyncio.run(system_api.get_server_config())
        assert payload['code'] == 0
        data = payload['data']
        # 超硬上限的配置被 clamp：前端显示值就是后端实际生效上限
        assert data['max_image_size_mb'] == resolve_upload_limit_mb('image', reader) == 20
        assert data['max_video_size_mb'] == resolve_upload_limit_mb('video', reader) == 30
        assert data['max_audio_size_mb'] == resolve_upload_limit_mb('audio', reader) == 15
        assert data['max_video_duration_seconds'] == 12

    def test_server_config_matches_canvas_enforcement(self, monkeypatch, tmp_path):
        """同一配置下，前端显示值（server-config）与画布落盘强制值（字节）一致。"""
        from api import system as system_api

        reader = _reader({('upload', 'max_video_size_mb'): 40})
        monkeypatch.setattr(server, 'get_dynamic_config_value', reader)
        monkeypatch.setattr(system_api, 'get_dynamic_config_value', reader)
        monkeypatch.setattr(server, 'get_upload_subdir', lambda *args: str(tmp_path))
        captured = {}

        def fake_save(upload_file, file_path, ext, max_size_bytes=None):
            captured['max_size_bytes'] = max_size_bytes
            raise UploadValidationError('文件大小超过限制')

        monkeypatch.setattr(server, 'save_upload_chunked', fake_save)
        with pytest.raises(UploadValidationError):
            server._save_user_asset(_upload('clip.mp4', MP4_BYTES), 1, 'workflow', 'localhost')

        data = asyncio.run(system_api.get_server_config())['data']
        assert data['max_video_size_mb'] * MB == captured['max_size_bytes'] == 40 * MB


class TestFrontendFallbackMatchesBackend:
    def test_events_upload_config_defaults(self):
        source = (ROOT / 'web/js/events.js').read_text(encoding='utf-8')
        block = re.search(r"let uploadConfig = \{(.*?)\};", source, re.S)
        assert block, 'events.js 未找到 uploadConfig 默认块'
        values = {k: float(v) for k, v in re.findall(r"(max_\w+):\s*([0-9.]+)", block.group(1))}
        assert values['max_image_size_mb'] == UPLOAD_MAX_IMAGE_SIZE_MB_DEFAULT
        assert values['max_video_size_mb'] == UPLOAD_MAX_VIDEO_SIZE_MB_DEFAULT
        assert values['max_audio_size_mb'] == UPLOAD_MAX_AUDIO_SIZE_MB_DEFAULT
        assert values['max_video_duration_seconds'] == UPLOAD_MAX_VIDEO_DURATION_SECONDS_DEFAULT
        # 统一从 server-config 读取，不再依赖权限受限的 /api/config/upload
        assert "'/api/system/server-config'" in source

    def test_image_to_video_defaults(self):
        source = (ROOT / 'web/js/pages/image_to_video.js').read_text(encoding='utf-8')
        block = re.search(r"mediaUploadLimits: \{(.*?)\},", source, re.S)
        assert block, 'image_to_video.js 未找到 mediaUploadLimits 默认块'
        values = {k: float(v) for k, v in re.findall(r"(\w+):\s*([0-9.]+)", block.group(1))}
        assert values['image'] == UPLOAD_MAX_IMAGE_SIZE_MB_DEFAULT
        assert values['video'] == UPLOAD_MAX_VIDEO_SIZE_MB_DEFAULT
        assert values['audio'] == UPLOAD_MAX_AUDIO_SIZE_MB_DEFAULT
        assert values['durationSeconds'] == UPLOAD_MAX_VIDEO_DURATION_SECONDS_DEFAULT

    def test_marketing_agent_defaults(self):
        source = (ROOT / 'web/js/marketing_agent.js').read_text(encoding='utf-8')

        def ref(name):
            match = re.search(rf"const {name} = ref\(([0-9.]+)\)", source)
            assert match, f'marketing_agent.js 未找到 {name} 默认值'
            return float(match.group(1))

        assert ref('maxImageSizeMB') == UPLOAD_MAX_IMAGE_SIZE_MB_DEFAULT
        assert ref('maxVideoSizeMB') == UPLOAD_MAX_VIDEO_SIZE_MB_DEFAULT
        assert ref('maxAudioSizeMB') == UPLOAD_MAX_AUDIO_SIZE_MB_DEFAULT
        assert ref('maxVideoDurationSeconds') == UPLOAD_MAX_VIDEO_DURATION_SECONDS_DEFAULT

    def test_script_writer_defaults(self):
        source = (ROOT / 'web/js/script_writer.js').read_text(encoding='utf-8')
        assert re.search(rf"let uploadImageLimitMb = {UPLOAD_MAX_IMAGE_SIZE_MB_DEFAULT};", source)
        assert re.search(rf"let uploadAudioLimitMb = {UPLOAD_MAX_AUDIO_SIZE_MB_DEFAULT};", source)

    def test_image_to_video_reads_audio_limit(self):
        source = (ROOT / 'web/js/pages/image_to_video.js').read_text(encoding='utf-8')
        assert 'config.max_audio_size_mb' in source

    def test_marketing_inspiration_uses_backend_limits(self):
        source = (ROOT / 'web/js/marketing_inspiration.js').read_text(encoding='utf-8')
        assert '100 * 1024 * 1024' not in source
        assert "'/api/system/server-config'" in source
        assert 'mediaUploadLimits.video' in source
        assert 'mediaUploadLimits.image' in source

    def test_no_hardcoded_upload_limits_in_frontend(self):
        events = (ROOT / 'web/js/events.js').read_text(encoding='utf-8')
        script_writer = (ROOT / 'web/js/script_writer.js').read_text(encoding='utf-8')
        assert 'const maxSize = 10 * 1024 * 1024' not in events
        assert 'const maxSize = 20 * 1024 * 1024' not in script_writer


class TestCharacterVoiceTrimSingleSource:
    """角色参考音频裁剪阈值只有一个口径：config.constant.CHARACTER_VOICE_MAX_DURATION。"""

    def test_backend_trim_uses_constant(self):
        default = inspect.signature(server._trim_audio_if_needed).parameters['max_duration'].default
        assert default == CHARACTER_VOICE_MAX_DURATION
        source = (ROOT / 'server.py').read_text(encoding='utf-8')
        assert 'max_duration: float = 20.0' not in source

    def test_server_config_exposes_trim_threshold(self, monkeypatch):
        from api import system as system_api

        monkeypatch.setattr(system_api, 'get_dynamic_config_value', _reader({}))
        data = asyncio.run(system_api.get_server_config())['data']
        assert data['character_voice_max_duration'] == CHARACTER_VOICE_MAX_DURATION

    def test_canvas_hint_reads_backend_value(self):
        source = (ROOT / 'web/js/events.js').read_text(encoding='utf-8')
        assert 'const maxDuration = 20;' not in source
        assert 'uploadConfig.character_voice_max_duration' in source
        # uploadConfig 是同模块 let，死代码兜底已清理
        assert "typeof uploadConfig !== 'undefined'" not in source
