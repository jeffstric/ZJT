"""安全审计 7.x 分修复：基础设施守卫测试。

覆盖：上传写入漏斗接入（参考音频 multipart/URL 下载）、时间轴导出 SSRF
防线、staging 路径分量校验（沙箱逃逸）。
"""
import io
import socket
from types import SimpleNamespace

import pytest

from config.constant import FilePathConstants
from script_writer_core.file_manager import FileManager, EntityNameValidationError
from utils.media_upload import UploadValidationError


# ==================== A2-H1：参考音频 multipart 上传接入漏斗 ====================

class _FakeUploadFile:
    """starlette UploadFile 最小替身（漏斗读取同步 .file 句柄）。"""

    def __init__(self, filename: str, content: bytes):
        self.filename = filename
        self.file = io.BytesIO(content)


@pytest.fixture
def tts_dir(tmp_path, monkeypatch):
    target = tmp_path / 'tts_ref_audio'
    target.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        FilePathConstants, 'get_tts_audio_dir',
        staticmethod(lambda app_dir: str(target)),
    )
    return target


def test_save_uploaded_audio_rejects_html_payload(tts_dir):
    """客户端可控 .html 扩展名 → 漏斗白名单拒绝（不再落盘成可渲染文件）"""
    from server import _save_uploaded_audio
    with pytest.raises(UploadValidationError):
        _save_uploaded_audio(_FakeUploadFile('payload.html', b'<script>alert(1)</script>'))
    assert not any(tts_dir.rglob('*')) or tts_dir.glob('*.html') == []


def test_save_uploaded_audio_rejects_fake_wav(tts_dir):
    """扩展名 wav 但内容非音频 → 魔数校验拒绝"""
    from server import _save_uploaded_audio
    with pytest.raises(UploadValidationError):
        _save_uploaded_audio(_FakeUploadFile('fake.wav', b'not-an-audio-file' * 10))


def test_save_uploaded_audio_accepts_real_wav(tts_dir):
    """好人对照：真实 wav 头正常落盘"""
    from server import _save_uploaded_audio
    # RIFF....WAVE 最小头（漏斗只扫头部魔数）
    wav_bytes = b'RIFF\x24\x00\x00\x00WAVEfmt ' + b'\x00' * 16
    path = _save_uploaded_audio(_FakeUploadFile('ref.wav', wav_bytes))
    assert path.endswith('.wav')
    from pathlib import Path
    assert Path(path).exists()


def test_save_uploaded_audio_rejects_missing_extension(tts_dir):
    from server import _save_uploaded_audio
    wav_bytes = b'RIFF\x24\x00\x00\x00WAVEfmt ' + b'\x00' * 16
    with pytest.raises(UploadValidationError):
        _save_uploaded_audio(_FakeUploadFile('noext', wav_bytes))


# ==================== A2-H3：ref_audio_url 下载变体收口 ====================

def test_local_voice_ref_url_substring_bypass_closed():
    """URL 子串携带 'localhost'（外部主机）不再命中本站下载分支"""
    from server import _is_local_voice_reference_url
    assert _is_local_voice_reference_url('http://attacker.com/poc.html?localhost=1') is False
    assert _is_local_voice_reference_url('http://evil.com/x/voice_presets/../../etc') is False
    assert _is_local_voice_reference_url('ftp://localhost/a.mp3') is False
    assert _is_local_voice_reference_url(None) is False
    assert _is_local_voice_reference_url('') is False


def test_local_voice_ref_url_accepts_legit_sources():
    """好人对照：站内相对路径 / 本站绝对 URL / 环回地址仍命中下载分支"""
    from server import _is_local_voice_reference_url
    assert _is_local_voice_reference_url('/voice_presets/preset_001.mp3') is True
    assert _is_local_voice_reference_url('/upload/tts/volcengine/a.mp3') is True
    assert _is_local_voice_reference_url('http://localhost:9003/upload/tts/volcengine/a.mp3') is True
    assert _is_local_voice_reference_url('http://127.0.0.1/voice_presets/preset_001.mp3') is True


def test_download_audio_url_to_tmp_rejects_foreign_url():
    """非本站 URL 一律 400（下载原语只服务本站产出音频）"""
    import asyncio
    from fastapi import HTTPException
    from server import _download_audio_url_to_tmp
    with pytest.raises(HTTPException) as exc:
        asyncio.get_event_loop().run_until_complete(
            _download_audio_url_to_tmp('http://attacker.com/poc.html?localhost=1'))
    assert exc.value.status_code == 400


def test_download_audio_url_to_tmp_rejects_bad_ext():
    """站内相对路径但扩展名不在音频白名单 → 400"""
    import asyncio
    from fastapi import HTTPException
    from server import _download_audio_url_to_tmp
    with pytest.raises(HTTPException) as exc:
        asyncio.get_event_loop().run_until_complete(
            _download_audio_url_to_tmp('/voice_presets/evil.html'))
    assert exc.value.status_code == 400


# ==================== A5-H2：时间轴导出 SSRF 防线 ====================

def _fake_getaddrinfo(ip_list):
    return [
        (socket.AF_INET, socket.SOCK_STREAM, 0, '', (ip, 0))
        for ip in ip_list
    ]


def test_timeline_fetch_rejects_private_targets(monkeypatch):
    from server import _check_timeline_fetch_target_sync, _TimelineMediaExportError
    monkeypatch.setattr(
        socket, 'getaddrinfo',
        lambda host, port: _fake_getaddrinfo(['127.0.0.1']),
    )
    with pytest.raises(_TimelineMediaExportError) as exc:
        _check_timeline_fetch_target_sync('http://127.0.0.1:9003/api/system/status')
    assert exc.value.status_code == 400


def test_timeline_fetch_rejects_link_local_metadata(monkeypatch):
    from server import _check_timeline_fetch_target_sync, _TimelineMediaExportError
    monkeypatch.setattr(
        socket, 'getaddrinfo',
        lambda host, port: _fake_getaddrinfo(['169.254.169.254']),
    )
    with pytest.raises(_TimelineMediaExportError) as exc:
        _check_timeline_fetch_target_sync(
            'http://169.254.169.254/latest/meta-data/iam/security-credentials/role')
    assert exc.value.status_code == 400


def test_timeline_fetch_rejects_cgnat(monkeypatch):
    from server import _check_timeline_fetch_target_sync, _TimelineMediaExportError
    monkeypatch.setattr(
        socket, 'getaddrinfo',
        lambda host, port: _fake_getaddrinfo(['100.100.100.200']),
    )
    with pytest.raises(_TimelineMediaExportError):
        _check_timeline_fetch_target_sync('http://internal.example/x')


def test_timeline_fetch_rejects_non_http_scheme():
    from server import _check_timeline_fetch_target_sync, _TimelineMediaExportError
    with pytest.raises(_TimelineMediaExportError) as exc:
        _check_timeline_fetch_target_sync('file:///etc/passwd')
    assert exc.value.status_code == 400


def test_timeline_fetch_allows_public_target(monkeypatch):
    """好人对照：公网 CDN 地址正常放行"""
    from server import _check_timeline_fetch_target_sync
    monkeypatch.setattr(
        socket, 'getaddrinfo',
        lambda host, port: _fake_getaddrinfo(['93.184.216.34']),
    )
    # 不抛异常即通过
    _check_timeline_fetch_target_sync('https://cdn.example.com/video/a.mp4')


# ==================== A7-H3：staging 路径分量校验（沙箱逃逸） ====================

def _fm(tmp_path):
    return FileManager(base_dir=tmp_path)


def test_user_world_path_rejects_traversal(tmp_path):
    fm = _fm(tmp_path)
    with pytest.raises(EntityNameValidationError):
        fm._get_user_world_path('../../web', '1')


def test_user_world_path_rejects_absolute(tmp_path):
    fm = _fm(tmp_path)
    with pytest.raises(EntityNameValidationError):
        fm._get_user_world_path('/tmp', 'pwn')


def test_user_world_path_rejects_windows_drive(tmp_path):
    fm = _fm(tmp_path)
    with pytest.raises(EntityNameValidationError):
        fm._get_user_world_path('C:\\inetpub', '1')


def test_user_world_path_rejects_dot_segments(tmp_path):
    fm = _fm(tmp_path)
    with pytest.raises(EntityNameValidationError):
        fm._get_user_world_path('.', '..')


def test_user_world_path_rejects_empty(tmp_path):
    fm = _fm(tmp_path)
    with pytest.raises(EntityNameValidationError):
        fm._get_user_world_path('', '1')


def test_user_world_path_accepts_plain_ids(tmp_path):
    """好人对照：正常数字 id 返回沙箱内路径"""
    fm = _fm(tmp_path)
    path = fm._get_user_world_path('7', '1')
    resolved = path.resolve()
    sandbox_root = (tmp_path / 'files' / 'script_writer').resolve()
    assert resolved.is_relative_to(sandbox_root)
