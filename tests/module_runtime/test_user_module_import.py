"""用户模块导入服务（磁盘扫描/上传 zip）与 admin 导入接口测试。"""

import asyncio
import io
import json
import struct
import sys
import types
import unicodedata
import zipfile
from pathlib import Path
from typing import Dict, Optional

import pytest

from module_runtime.manifest import ModuleManifest, compute_release_digest
from module_runtime.paths import atomic_write_json

import services.user_module_import_service as import_service


FAKE_RELEASES: list = []
FAKE_MODULES: dict = {}
_NEXT_RELEASE_ID = [1000]


class _FakeRelease:
    def __init__(self, release_id, module_id, code_digest, status="staged", create_at="2026-01-01 00:00:00"):
        self.id = release_id
        self.module_id = module_id
        self.code_digest = code_digest
        self.status = status
        self.create_at = create_at


class _FakeModulesModel:
    incompatible_calls: list = []
    ready_calls: list = []
    revived: list = []

    @classmethod
    def reset(cls):
        FAKE_RELEASES.clear()
        FAKE_MODULES.clear()
        cls.incompatible_calls.clear()
        cls.ready_calls.clear()
        cls.revived.clear()
        _NEXT_RELEASE_ID[0] = 1000

    @staticmethod
    def list_releases(module_id):
        return [release for release in FAKE_RELEASES if release.module_id == module_id]

    @staticmethod
    def register_release(manifest, release_path):
        module_id = manifest["module_id"]
        code_digest = manifest["code_digest"]
        for release in FAKE_RELEASES:
            if release.module_id == module_id and release.code_digest == code_digest:
                return release.id
        _NEXT_RELEASE_ID[0] += 1
        FAKE_RELEASES.append(_FakeRelease(_NEXT_RELEASE_ID[0], module_id, code_digest))
        return _NEXT_RELEASE_ID[0]

    @staticmethod
    def revive_deleted(module_id):
        _FakeModulesModel.revived.append(module_id)
        return 0

    @staticmethod
    def mark_release_incompatible(release_id, error):
        _FakeModulesModel.incompatible_calls.append((release_id, error))
        return 1

    @staticmethod
    def mark_release_ready(release_id):
        _FakeModulesModel.ready_calls.append(release_id)
        return 1

    @staticmethod
    def activate_release(module_id, release_id):
        FAKE_MODULES[module_id] = release_id


@pytest.fixture()
def fake_model(monkeypatch):
    """拦截 model.user_modules，让导入服务在无数据库环境下运行。"""
    _FakeModulesModel.reset()
    fake_module = types.ModuleType("model.user_modules")
    fake_module.UserModulesModel = _FakeModulesModel
    fake_module.UserModuleStatus = types.SimpleNamespace(DELETED="deleted", DISABLED="disabled")
    monkeypatch.setitem(sys.modules, "model.user_modules", fake_module)
    return _FakeModulesModel


def _write_release(root: Path, module_id: str, release_name: str, manifest: ModuleManifest, code: str = "print('demo')\n") -> Path:
    release_dir = root / "modules" / module_id / "releases" / release_name
    release_dir.mkdir(parents=True)
    (release_dir / "src").mkdir()
    (release_dir / "src" / "driver.py").write_text(code, encoding="utf-8")
    payload = manifest.model_dump(mode="json", round_trip=True)
    payload["code_digest"] = None
    atomic_write_json(release_dir / "manifest.json", payload)
    digest = compute_release_digest(release_dir)
    payload["code_digest"] = digest
    atomic_write_json(release_dir / "manifest.json", payload)
    return release_dir


def _manifest(module_id: str = "vendor.demo", version: str = "1.0.0") -> ModuleManifest:
    return ModuleManifest(
        module_id=module_id,
        name="Demo Module",
        version=version,
        entrypoint="src.driver:Driver",
        capabilities=[
            {
                "operation": "image_to_video",
                "media_kind": "video",
                "completion_modes": ["polling"],
            }
        ],
    )


def _use_root(monkeypatch, tmp_path):
    # resolve 与生产环境 get_user_module_root 行为一致，规避 Windows junction 路径差异
    monkeypatch.setattr(
        import_service,
        "get_user_module_root",
        lambda: Path(tmp_path).resolve(strict=False),
    )


def test_scan_marks_valid_and_invalid_releases(monkeypatch, tmp_path):
    _use_root(monkeypatch, tmp_path)
    _write_release(tmp_path, "vendor.demo", "1.0.0-aaa", _manifest())

    broken_dir = tmp_path / "modules" / "vendor.broken" / "releases" / "1.0.0-bbb"
    broken_dir.mkdir(parents=True)
    (broken_dir / "manifest.json").write_text("not json", encoding="utf-8")

    mismatch_dir = _write_release(tmp_path, "vendor.mismatch", "1.0.0-ccc", _manifest("vendor.mismatch"))
    manifest_path = mismatch_dir / "manifest.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["code_digest"] = "sha256:" + "0" * 64
    atomic_write_json(manifest_path, payload)

    report = import_service.scan_disk_releases()
    by_module = {item.module_id: item for item in report.items}
    assert by_module["vendor.demo"].status == "valid"
    assert by_module["vendor.demo"].version == "1.0.0"
    assert by_module["vendor.demo"].release_path == "modules/vendor.demo/releases/1.0.0-aaa"
    assert by_module["vendor.broken"].status == "invalid"
    assert by_module["vendor.mismatch"].status == "invalid"
    assert "不一致" in by_module["vendor.mismatch"].error


def test_scan_rejects_manifest_module_id_mismatch(monkeypatch, tmp_path):
    _use_root(monkeypatch, tmp_path)
    _write_release(tmp_path, "vendor.other", "1.0.0-aaa", _manifest(module_id="vendor.demo"))
    report = import_service.scan_disk_releases()
    assert report.items[0].status == "invalid"
    assert "不一致" in report.items[0].error


def test_scan_filters_by_module_id(monkeypatch, tmp_path):
    _use_root(monkeypatch, tmp_path)
    _write_release(tmp_path, "vendor.demo", "1.0.0-aaa", _manifest())
    _write_release(tmp_path, "vendor.other", "1.0.0-bbb", _manifest("vendor.other"))
    report = import_service.scan_disk_releases("vendor.demo")
    assert [item.module_id for item in report.items] == ["vendor.demo"]


def test_import_registers_marks_ready_and_is_idempotent(monkeypatch, tmp_path, fake_model):
    _use_root(monkeypatch, tmp_path)
    release_dir = _write_release(tmp_path, "vendor.demo", "1.0.0-aaa", _manifest())

    report = import_service.import_disk_releases()
    assert report.items[0].action == "marked_ready"
    assert report.items[0].status == "valid"
    assert report.items[0].release_id is not None
    assert fake_model.ready_calls == [report.items[0].release_id]
    assert not fake_model.incompatible_calls

    # 幂等：再次导入同一目录复用已有记录，不重复登记
    again = import_service.import_disk_releases()
    assert again.items[0].action == "existed"
    assert again.items[0].status == "exists_db"
    assert len(FAKE_RELEASES) == 1

    # 磁盘文件被篡改后：摘要校验失败，不再"已存在"
    (release_dir / "src" / "driver.py").write_text("print('tampered')\n", encoding="utf-8")
    tampered = import_service.import_disk_releases()
    assert tampered.items[0].status == "invalid"


def test_import_marks_incompatible_when_abi_rejects(monkeypatch, tmp_path, fake_model):
    _use_root(monkeypatch, tmp_path)
    _write_release(tmp_path, "vendor.demo", "1.0.0-aaa", _manifest())

    from module_runtime import compatibility

    monkeypatch.setattr(
        compatibility,
        "load_core_abi",
        lambda project_root=None: {
            "abi_schema_version": 1,
            "core_version": "0.0.1",
            "manifest_schema_versions": [],
            "rpc_protocol_versions": [],
            "driver_protocol_versions": [],
            "sdk_versions": [],
            "execution_models": [],
            "media_kinds": [],
        },
    )
    report = import_service.import_disk_releases()
    assert report.items[0].action == "incompatible"
    assert fake_model.incompatible_calls
    assert not fake_model.ready_calls


def test_newest_ready_release_id_picks_latest(fake_model):
    FAKE_RELEASES.extend(
        [
            _FakeRelease(1, "vendor.demo", "sha256:" + "a" * 64, status="ready", create_at="2026-01-01 00:00:00"),
            _FakeRelease(2, "vendor.demo", "sha256:" + "b" * 64, status="ready", create_at="2026-02-01 00:00:00"),
            _FakeRelease(3, "vendor.demo", "sha256:" + "c" * 64, status="staged", create_at="2026-03-01 00:00:00"),
        ]
    )
    assert import_service.newest_ready_release_id("vendor.demo") == 2
    assert import_service.newest_ready_release_id("vendor.missing") is None


def _build_release_zip(
    tmp_path: Path,
    module_id: str = "vendor.demo",
    nested: bool = False,
    archive_format: str = "zip",
    extra_files: Optional[Dict[str, bytes]] = None,
    entrypoint: str = "src.driver:Driver",
    release_files: Optional[Dict[str, bytes]] = None,
    legacy_digest: bool = False,
) -> bytes:
    """构造一个内容完整、摘要自洽的 Release 压缩包（zip/7z）。

    extra_files: 摘要计算后额外注入或覆盖的文件，用于杂物/恶意内容用例。
    release_files: 摘要计算前加入的 Release 正式内容。
    legacy_digest: 按旧算法登记摘要，用于存量含噪声 Release 兼容用例。
    """
    release_dir = tmp_path / "release-src"
    release_dir.mkdir()
    (release_dir / "src").mkdir()
    (release_dir / "src" / "driver.py").write_text("print('demo')\n", encoding="utf-8")
    for name, content in (release_files or {}).items():
        target = release_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    manifest = _manifest(module_id)
    payload = manifest.model_dump(mode="json", round_trip=True)
    payload["entrypoint"] = entrypoint
    payload["code_digest"] = None
    atomic_write_json(release_dir / "manifest.json", payload)
    digest = compute_release_digest(release_dir, legacy=legacy_digest)
    payload["code_digest"] = digest
    atomic_write_json(release_dir / "manifest.json", payload)

    files = {
        path.relative_to(release_dir).as_posix(): path.read_bytes()
        for path in sorted(release_dir.rglob("*"))
        if path.is_file()
    }
    files.update(extra_files or {})
    buffer = io.BytesIO()
    prefix = "release-dir/" if nested else ""
    if archive_format == "zip":
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, content in files.items():
                archive.writestr(prefix + name, content)
    elif archive_format == "7z":
        import py7zr

        with py7zr.SevenZipFile(buffer, "w") as archive:
            for name, content in files.items():
                archive.writestr(content, prefix + name)
    else:  # pragma: no cover - 测试工具不支持其它格式
        raise ValueError(archive_format)
    return buffer.getvalue()


def test_extract_rejects_zip_slip_and_bad_archive():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("../evil.txt", "x")
    with pytest.raises(ValueError):
        import_service.extract_upload_archive(buffer.getvalue())

    with pytest.raises(ValueError, match="zip"):
        import_service.extract_upload_archive(b"not a zip at all")


def test_detect_archive_format_by_magic():
    assert import_service.detect_archive_format(b"PK\x03\x04rest") == "zip"
    assert import_service.detect_archive_format(b"PK\x05\x06" + b"\0" * 18) == "zip"
    assert import_service.detect_archive_format(b"7z\xbc\xaf\x27\x1c\x00\x04") == "7z"
    assert import_service.detect_archive_format(b"Rar!\x1a\x07\x01\x00garbage") == "rar"
    assert import_service.detect_archive_format(b"\x00\x01\x02\x03") == "unknown"


def test_import_uploaded_7z_archive(monkeypatch, tmp_path, fake_model):
    _use_root(monkeypatch, tmp_path)
    data = _build_release_zip(tmp_path, archive_format="7z")
    assert import_service.detect_archive_format(data) == "7z"

    report = import_service.import_uploaded_archive(data)
    item = report.items[0]
    assert item.status == "valid"
    assert item.action == "marked_ready"
    target = tmp_path / item.release_path
    assert (target / "manifest.json").is_file()
    assert compute_release_digest(target) == item.manifest["code_digest"]


def test_import_uploaded_7z_nested(monkeypatch, tmp_path, fake_model):
    _use_root(monkeypatch, tmp_path)
    data = _build_release_zip(tmp_path, nested=True, archive_format="7z")
    report = import_service.import_uploaded_archive(data)
    assert report.items[0].action == "marked_ready"


def test_import_uploaded_rar_reports_missing_tool(monkeypatch, tmp_path, fake_model):
    """服务器没有 unrar/7z 外部工具时，rar 给出可操作的错误提示。"""
    _use_root(monkeypatch, tmp_path)
    fake_rarfile = types.ModuleType("rarfile")

    class RarError(Exception):
        pass

    class RarCannotExec(RarError):
        pass

    class _FakeInfo:
        filename = "manifest.json"
        file_size = 2

        def isdir(self):
            return False

    class _FakeRarFile:
        def __init__(self, _stream):
            pass

        def infolist(self):
            return [_FakeInfo()]

        def extractall(self, _path):
            raise RarCannotExec("Cannot find working tool")

        def close(self):
            pass

    fake_rarfile.RarFile = _FakeRarFile
    fake_rarfile.Error = RarError
    fake_rarfile.RarCannotExec = RarCannotExec
    monkeypatch.setitem(sys.modules, "rarfile", fake_rarfile)

    data = b"Rar!\x1a\x07\x01\x00" + b"\0" * 64
    report = import_service.import_uploaded_archive(data)
    assert report.items[0].status == "invalid"
    assert report.items[0].action == "failed"
    assert "unrar 或 7z" in report.items[0].error


def test_extract_skips_macosx_directory_and_enforces_limits(monkeypatch, tmp_path):
    _use_root(monkeypatch, tmp_path)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("manifest.json", "{}")
        archive.writestr("__MACOSX/._manifest.json", "noise")
        archive.writestr(".DS_Store", "noise")
    extract_dir = import_service.extract_upload_archive(buffer.getvalue())
    try:
        assert (extract_dir / "manifest.json").is_file()
        assert not (extract_dir / "__MACOSX").exists()
        assert (extract_dir / ".DS_Store").is_file()
    finally:
        import shutil
        shutil.rmtree(extract_dir, ignore_errors=True)

    from config.constant import USER_MODULE_IMPORT_MAX_FILE_BYTES

    big = io.BytesIO()
    with zipfile.ZipFile(big, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("huge.bin", "x" * (USER_MODULE_IMPORT_MAX_FILE_BYTES + 1))
    with pytest.raises(ValueError, match="单文件"):
        import_service.extract_upload_archive(big.getvalue())


def test_import_uploaded_archive_registers_and_copies(monkeypatch, tmp_path, fake_model):
    _use_root(monkeypatch, tmp_path)
    data = _build_release_zip(tmp_path)

    report = import_service.import_uploaded_archive(data)
    item = report.items[0]
    assert item.status == "valid"
    assert item.action == "marked_ready"
    assert item.module_id == "vendor.demo"
    assert item.release_path.startswith("modules/vendor.demo/releases/1.0.0-")
    assert fake_model.ready_calls == [item.release_id]
    # 文件已复制到标准位置且摘要一致
    target = tmp_path / item.release_path
    assert (target / "manifest.json").is_file()
    assert compute_release_digest(target) == item.manifest["code_digest"]

    # 幂等：重复上传同一份 zip，复用已有记录，不重复建行
    again = import_service.import_uploaded_archive(data)
    assert again.items[0].action == "existed"
    assert again.items[0].status == "exists_db"
    assert len(FAKE_RELEASES) == 1


def test_import_uploaded_windows_repacked_archive(monkeypatch, tmp_path, fake_model):
    _use_root(monkeypatch, tmp_path)
    original = _build_release_zip(tmp_path)
    buffer = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(original)) as source, zipfile.ZipFile(
        buffer, "w", zipfile.ZIP_DEFLATED
    ) as archive:
        for info in source.infolist():
            content = source.read(info).replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            if info.filename == "manifest.json":
                content = b"\xef\xbb\xbf" + content
            archive.writestr(info.filename, content)

    report = import_service.import_uploaded_archive(buffer.getvalue())
    item = report.items[0]
    assert item.status == "valid"
    assert item.action == "marked_ready"
    target = tmp_path / item.release_path
    assert b"\r\n" in (target / "src" / "driver.py").read_bytes()
    assert (target / "manifest.json").read_bytes().startswith(b"\xef\xbb\xbf")


@pytest.mark.parametrize("archive_format", ["zip", "7z"])
def test_import_uploaded_macos_archive_with_nfd_and_noise(
    monkeypatch, tmp_path, fake_model, archive_format
):
    _use_root(monkeypatch, tmp_path)
    nfc_name = "src/caf\u00e9.py"
    nfd_name = unicodedata.normalize("NFD", nfc_name)
    data = _build_release_zip(
        tmp_path,
        archive_format=archive_format,
        release_files={nfd_name: b"display_name = 'cafe'\n"},
        extra_files={
            "__MACOSX/._manifest.json": b"noise",
            ".DS_Store": b"noise",
            "Thumbs.db": b"noise",
            "desktop.ini": b"noise",
            "src/._driver.py": b"noise",
        },
    )

    report = import_service.import_uploaded_archive(data)
    item = report.items[0]
    assert item.status == "valid"
    assert item.action == "marked_ready"
    target = tmp_path / item.release_path
    assert (target / nfc_name).is_file()
    assert not (target / "__MACOSX").exists()
    assert (target / ".DS_Store").is_file()
    assert (target / "Thumbs.db").is_file()
    assert (target / "desktop.ini").is_file()
    assert (target / "src" / "._driver.py").is_file()
    assert compute_release_digest(target) == item.manifest["code_digest"]


@pytest.mark.parametrize("archive_format", ["zip", "7z"])
def test_import_legacy_release_preserves_noise_for_digest(
    monkeypatch, tmp_path, fake_model, archive_format
):
    _use_root(monkeypatch, tmp_path)
    noise_files = {
        ".DS_Store": b"macos noise",
        "Thumbs.db": b"windows noise",
        "desktop.ini": b"windows noise",
        "src/._driver.py": b"apple double",
        "src/driver.pyo": b"old bytecode",
    }
    data = _build_release_zip(
        tmp_path,
        archive_format=archive_format,
        release_files=noise_files,
        legacy_digest=True,
    )

    report = import_service.import_uploaded_archive(data)
    item = report.items[0]
    assert item.status == "valid"
    assert item.action == "marked_ready"
    target = tmp_path / item.release_path
    for name in noise_files:
        assert (target / name).is_file()
    assert compute_release_digest(target) != item.manifest["code_digest"]
    assert compute_release_digest(target, legacy=True) == item.manifest["code_digest"]


def test_import_uploaded_archive_rejects_real_content_change(
    monkeypatch, tmp_path, fake_model
):
    _use_root(monkeypatch, tmp_path)
    data = _build_release_zip(
        tmp_path,
        release_files={"README.md": b"Original documentation\n"},
        extra_files={"README.md": b"Original documentation \n"},
    )

    report = import_service.import_uploaded_archive(data)
    item = report.items[0]
    assert item.status == "invalid"
    assert item.action == "failed"
    assert "不一致" in item.error
    assert "旧格式摘要已自动兼容" in item.error


def test_import_uploaded_archive_supports_nested_folder_zip(monkeypatch, tmp_path, fake_model):
    _use_root(monkeypatch, tmp_path)
    data = _build_release_zip(tmp_path, nested=True)
    report = import_service.import_uploaded_archive(data)
    assert report.items[0].action == "marked_ready"


def test_upload_import_budget_expires_before_publication(monkeypatch, tmp_path, fake_model):
    target_root = tmp_path / "target"
    _use_root(monkeypatch, target_root)
    data = _build_release_zip(tmp_path)
    now = [0.0]
    extracted = []
    monkeypatch.setattr(import_service, "monotonic", lambda: now[0], raising=False)

    def slow_scan(release_root, _deadline):
        extracted.append(release_root)
        now[0] = 121.0

    monkeypatch.setattr(import_service, "_virus_scan_if_enabled", slow_scan)
    report = import_service.import_uploaded_archive(data)

    assert report.items[0].action == "failed"
    assert "超时" in report.items[0].error
    assert FAKE_RELEASES == []
    assert not (target_root / "modules").exists()
    assert not extracted[0].exists()


def test_disk_import_budget_keeps_already_registered_releases(monkeypatch, tmp_path, fake_model):
    _use_root(monkeypatch, tmp_path)
    _write_release(tmp_path, "vendor.first", "first", _manifest("vendor.first"))
    _write_release(tmp_path, "vendor.second", "second", _manifest("vendor.second"))
    _write_release(tmp_path, "vendor.third", "third", _manifest("vendor.third"))
    now = [0.0]
    monkeypatch.setattr(import_service, "monotonic", lambda: now[0], raising=False)

    def slow_scan(release_root, _deadline):
        if release_root.name == "second":
            now[0] = 121.0

    monkeypatch.setattr(import_service, "_virus_scan_if_enabled", slow_scan)
    report = import_service.import_disk_releases()

    assert report.truncated
    assert [(item.module_id, item.action) for item in report.items] == [
        ("vendor.first", "marked_ready"),
        ("vendor.second", "failed"),
    ]
    assert "超时" in report.items[1].error
    assert [release.module_id for release in FAKE_RELEASES] == ["vendor.first"]


def test_upload_endpoint_waits_for_started_publication_before_activating(monkeypatch, tmp_path, fake_model):
    from api import user_module_admin as admin_api

    _use_root(monkeypatch, tmp_path / "target")
    data = _build_release_zip(tmp_path)
    now = [0.0]
    activated = []
    register_release = fake_model.register_release
    monkeypatch.setattr(import_service, "monotonic", lambda: now[0])
    monkeypatch.setattr(admin_api, "USER_MODULE_DB_OPERATION_TIMEOUT_SECONDS", 0)

    async def authenticated(_authorization):
        return types.SimpleNamespace(id=1), None

    def slow_registration(manifest, release_path):
        now[0] = 121.0
        return register_release(manifest, release_path)

    async def activate(report):
        item = report.items[0]
        assert item.release_id in fake_model.ready_calls
        assert (tmp_path / "target" / item.release_path).is_dir()
        activated.append({"module_id": item.module_id, "release_id": item.release_id})
        return activated, [], None

    monkeypatch.setattr(admin_api, "_require_admin_user", authenticated)
    monkeypatch.setattr(admin_api, "_activate_imported_modules", activate)
    monkeypatch.setattr(fake_model, "register_release", staticmethod(slow_registration))
    result = asyncio.run(admin_api.import_user_module_upload(
        activate=True, file=admin_api.UploadFile(io.BytesIO(data), filename="release.zip"),
    ))

    assert result["success"]
    assert result["data"]["activated"] == [{"module_id": "vendor.demo", "release_id": 1001}]


def test_import_endpoint_outer_timeout_reports_pending_not_failure(monkeypatch, tmp_path, fake_model):
    """外层兜底超时时不得报「导入失败」——后台线程可能仍在导入。

    历史事故：15s 的 DB 操作超时罩住解压+摘要+扫描+复制的重活，接口报失败、
    后台却把 Release 登记进库，管理员重试只会得到「已存在」。此处固化语义：
    超时响应用 error_code=module_import_timeout，文案引导刷新确认。
    """
    from api import user_module_admin as admin_api

    _use_root(monkeypatch, tmp_path / "target")
    data = _build_release_zip(tmp_path)

    async def authenticated(_authorization):
        return types.SimpleNamespace(id=1), None

    def never_finishes(*_args, **_kwargs):
        import time

        time.sleep(1)  # 模拟内层彻底卡死（DB 锁等待）；外层 0.1s 即超时
        return None

    monkeypatch.setattr(admin_api, "_require_admin_user", authenticated)
    monkeypatch.setattr(admin_api, "USER_MODULE_IMPORT_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(admin_api, "USER_MODULE_IMPORT_OUTER_GRACE_SECONDS", 0.05)
    monkeypatch.setattr(admin_api, "import_uploaded_archive", never_finishes, raising=False)
    monkeypatch.setattr(import_service, "import_uploaded_archive", never_finishes)

    response = asyncio.run(admin_api.import_user_module_upload(
        activate=False, file=admin_api.UploadFile(io.BytesIO(data), filename="release.zip"),
    ))

    assert response.status_code == 503
    content = json.loads(response.body)
    assert content["success"] is False
    assert content["error_code"] == "module_import_timeout"
    assert "不要重复提交" in content["error"]


def test_disk_import_budget_exhaustion_returns_structured_error(monkeypatch, tmp_path, fake_model):
    """扫描阶段预算用尽要转成结构化报告，不能以异常冒泡到 API 层。

    冒泡会被 API 层的 except asyncio.TimeoutError 误判成「后台仍在处理」。
    """
    _use_root(monkeypatch, tmp_path)
    _write_release(tmp_path, "vendor.first", "first", _manifest("vendor.first"))
    now = [0.0]
    monkeypatch.setattr(import_service, "monotonic", lambda: now[0])

    def expired_scan(*_args, **_kwargs):
        now[0] = 121.0
        raise import_service._ImportDeadlineExceeded("模块导入处理超时，请缩小导入范围后重试")

    monkeypatch.setattr(import_service, "scan_disk_releases", expired_scan)
    report = import_service.import_disk_releases()

    assert report.truncated is True
    assert "超时" in report.error
    assert report.items == []
    assert FAKE_RELEASES == []


def test_import_uploaded_archive_reports_invalid_payload(monkeypatch, tmp_path, fake_model):
    _use_root(monkeypatch, tmp_path)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("readme.txt", "no manifest here")
    report = import_service.import_uploaded_archive(buffer.getvalue())
    assert report.items[0].status == "invalid"
    assert report.items[0].action == "failed"
    assert "manifest.json" in report.items[0].error


def test_import_endpoints_require_admin():
    import api.user_module_admin as admin_api
    from fastapi import FastAPI
    import httpx

    async def scenario():
        app = FastAPI()
        app.include_router(admin_api.router)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/api/admin/user-modules/import",
                json={"activate": False},
            )
        assert response.status_code == 401

    asyncio.run(scenario())


def test_import_endpoint_registers_without_activation(monkeypatch):
    import api.user_module_admin as admin_api
    from fastapi import FastAPI
    import httpx

    async def scenario():
        async def authenticated(_authorization):
            return types.SimpleNamespace(id=1), None

        monkeypatch.setattr(admin_api, "_require_admin_user", authenticated)
        monkeypatch.setattr(
            import_service,
            "import_disk_releases",
            lambda module_id=None: import_service.DiskScanReport(
                items=[
                    import_service.DiskReleaseItem(
                        module_id="vendor.demo",
                        release_name="1.0.0-aaa",
                        release_path="modules/vendor.demo/releases/1.0.0-aaa",
                        version="1.0.0",
                        status="valid",
                        action="marked_ready",
                        release_id=7,
                    )
                ],
                truncated=False,
            ),
        )
        app = FastAPI()
        app.include_router(admin_api.router)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/api/admin/user-modules/import",
                headers={"Authorization": "Bearer test"},
                json={"activate": False},
            )
        assert response.status_code == 200
        payload = response.json()
        assert payload["data"]["items"][0]["action"] == "marked_ready"
        assert payload["data"]["activated"] == []

    asyncio.run(scenario())


def test_import_upload_endpoint_accepts_zip(monkeypatch):
    import api.user_module_admin as admin_api
    from fastapi import FastAPI
    import httpx

    async def scenario():
        async def authenticated(_authorization):
            return types.SimpleNamespace(id=1), None

        monkeypatch.setattr(admin_api, "_require_admin_user", authenticated)
        monkeypatch.setattr(
            import_service,
            "import_uploaded_archive",
            lambda data, filename="", allow_reseal=False: import_service.DiskScanReport(
                items=[
                    import_service.DiskReleaseItem(
                        module_id="vendor.demo",
                        release_name="1.0.0-aaaa1111bbbb2222",
                        release_path="modules/vendor.demo/releases/1.0.0-aaaa1111bbbb2222",
                        version="1.0.0",
                        status="valid",
                        action="marked_ready",
                        release_id=9,
                    )
                ]
            ),
        )
        app = FastAPI()
        app.include_router(admin_api.router)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/api/admin/user-modules/import/upload",
                headers={"Authorization": "Bearer test"},
                data={"activate": "false"},
                files={"file": ("release.zip", b"PK\x05\x06" + b"\0" * 18, "application/zip")},
            )
        assert response.status_code == 200
        payload = response.json()
        assert payload["data"]["items"][0]["action"] == "marked_ready"
        assert payload["data"]["activated"] == []

    asyncio.run(scenario())


def test_import_upload_endpoint_passes_reseal_flag(monkeypatch):
    import api.user_module_admin as admin_api
    from fastapi import FastAPI
    import httpx

    received = {}

    async def scenario():
        async def authenticated(_authorization):
            return types.SimpleNamespace(id=1), None

        def fake_import(data, filename="", allow_reseal=False):
            received["allow_reseal"] = allow_reseal
            return import_service.DiskScanReport(
                items=[
                    import_service.DiskReleaseItem(
                        module_id="vendor.demo",
                        release_name="1.0.0-aaaa1111bbbb2222",
                        release_path="modules/vendor.demo/releases/1.0.0-aaaa1111bbbb2222",
                        version="1.0.0",
                        status="valid",
                        action="marked_ready",
                        release_id=9,
                        resealed=True,
                    )
                ]
            )

        monkeypatch.setattr(admin_api, "_require_admin_user", authenticated)
        monkeypatch.setattr(import_service, "import_uploaded_archive", fake_import)
        app = FastAPI()
        app.include_router(admin_api.router)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/api/admin/user-modules/import/upload",
                headers={"Authorization": "Bearer test"},
                data={"activate": "false", "reseal": "true"},
                files={"file": ("release.zip", b"PK\x05\x06" + b"\0" * 18, "application/zip")},
            )
        assert response.status_code == 200
        payload = response.json()
        assert received["allow_reseal"] is True
        assert payload["data"]["items"][0]["resealed"] is True

    asyncio.run(scenario())


def test_import_upload_endpoint_rejects_oversize_file(monkeypatch):
    import api.user_module_admin as admin_api
    from config.constant import USER_MODULE_IMPORT_MAX_UPLOAD_BYTES
    from fastapi import FastAPI
    import httpx

    async def scenario():
        async def authenticated(_authorization):
            return types.SimpleNamespace(id=1), None

        monkeypatch.setattr(admin_api, "_require_admin_user", authenticated)
        app = FastAPI()
        app.include_router(admin_api.router)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/api/admin/user-modules/import/upload",
                headers={"Authorization": "Bearer test"},
                data={"activate": "false"},
                files={
                    "file": (
                        "big.zip",
                        b"x" * (USER_MODULE_IMPORT_MAX_UPLOAD_BYTES + 1),
                        "application/zip",
                    )
                },
            )
        assert response.status_code == 413
        assert response.json()["error_code"] == "module_import_file_too_large"

    asyncio.run(scenario())


# ---------- Release 内容校验（杂物/可执行文件防线） ----------


def test_import_rejects_unrelated_top_level_content(monkeypatch, tmp_path, fake_model):
    _use_root(monkeypatch, tmp_path)
    data = _build_release_zip(tmp_path, extra_files={"账单.xlsx": b"junk"})
    report = import_service.import_uploaded_archive(data)
    assert report.items[0].status == "invalid"
    assert "无关的内容" in report.items[0].error


def test_import_rejects_forbidden_executable_suffix(monkeypatch, tmp_path, fake_model):
    _use_root(monkeypatch, tmp_path)
    data = _build_release_zip(tmp_path, extra_files={"src/payload.exe": b"MZ"})
    report = import_service.import_uploaded_archive(data)
    assert report.items[0].status == "invalid"
    assert "不允许可执行/二进制文件" in report.items[0].error


def test_import_rejects_missing_entrypoint_module(monkeypatch, tmp_path, fake_model):
    _use_root(monkeypatch, tmp_path)
    data = _build_release_zip(tmp_path, entrypoint="src.not_exist:Driver")
    report = import_service.import_uploaded_archive(data)
    assert report.items[0].status == "invalid"
    assert "entrypoint" in report.items[0].error


def test_import_tolerates_pycache_noise(monkeypatch, tmp_path, fake_model):
    _use_root(monkeypatch, tmp_path)
    data = _build_release_zip(
        tmp_path,
        extra_files={"src/__pycache__/driver.cpython-310.pyc": b"\x42\x0d\x0d\x0a"},
    )
    report = import_service.import_uploaded_archive(data)
    assert report.items[0].action == "marked_ready"


# ---------- 病毒扫描（ClamAV INSTREAM 最小客户端） ----------


class _FakeClamdSocket:
    """脚本化 clamd 连接：recv 按队列返回响应行。"""

    def __init__(self, responses):
        self._responses = list(responses)
        self.sent = bytearray()

    def settimeout(self, _timeout):
        return None

    def sendall(self, data):
        self.sent.extend(data)

    def recv(self, _size):
        return self._responses.pop(0) if self._responses else b""

    def close(self):
        return None


def test_virus_scan_clean_files_pass(monkeypatch, tmp_path):
    from services import user_module_virus_scan as virus_scan

    target = tmp_path / "driver.py"
    target.write_text("print('ok')\n", encoding="utf-8")
    sockets = [_FakeClamdSocket([b"stream: OK\n"])]
    virus_scan.scan_files_for_viruses([target], _connect=lambda *a, **k: sockets[0])
    # INSTREAM 握手 + 分块 + 结束块都已发送
    assert bytes(sockets[0].sent).startswith(b"zINSTREAM\0")
    assert bytes(sockets[0].sent).endswith(b"\0\0\0\0")


def test_virus_scan_uses_one_clamd_connection_per_file(monkeypatch, tmp_path):
    from services import user_module_virus_scan as virus_scan

    paths = [tmp_path / "driver.py", tmp_path / "manifest.json"]
    for path in paths:
        path.write_text("sample", encoding="utf-8")
    sockets = []

    def connect(address, *, timeout):
        assert address == ("127.0.0.1", 3310)
        assert timeout > 0
        connection = _FakeClamdSocket([b"stream: OK\0"])
        sockets.append(connection)
        return connection

    monkeypatch.setattr(virus_scan.socket, "create_connection", connect)
    monkeypatch.setattr(virus_scan, "_clamd_target", lambda: ("127.0.0.1", 3310))
    virus_scan.scan_files_for_viruses(paths)

    assert len(sockets) == 2
    assert all(connection.sent.startswith(b"zINSTREAM\0") for connection in sockets)


def test_virus_scan_found_blocks_import(monkeypatch, tmp_path):
    from services import user_module_virus_scan as virus_scan

    target = tmp_path / "driver.py"
    target.write_text("print('ok')\n", encoding="utf-8")
    with pytest.raises(virus_scan.VirusScanError, match="病毒"):
        virus_scan.scan_files_for_viruses(
            [target],
            _connect=lambda *a, **k: _FakeClamdSocket([b"stream: Eicar-Test-Signature FOUND\n"]),
        )


def test_virus_scan_unavailable_service_blocks_import(tmp_path):
    from services import user_module_virus_scan as virus_scan

    target = tmp_path / "driver.py"
    target.write_text("x", encoding="utf-8")

    def _refuse(*args, **kwargs):
        raise OSError("connection refused")

    with pytest.raises(virus_scan.VirusScanError, match="不可用"):
        virus_scan.scan_files_for_viruses([target], _connect=_refuse)


def test_virus_scan_enabled_env_override(monkeypatch):
    from services import user_module_virus_scan as virus_scan

    monkeypatch.delenv("ZJT_USER_MODULE_IMPORT_VIRUS_SCAN", raising=False)
    assert virus_scan.virus_scan_enabled() is False
    monkeypatch.setenv("ZJT_USER_MODULE_IMPORT_VIRUS_SCAN", "true")
    assert virus_scan.virus_scan_enabled() is True
    monkeypatch.setenv("ZJT_USER_MODULE_IMPORT_VIRUS_SCAN", "off")
    assert virus_scan.virus_scan_enabled() is False


def test_import_uploaded_archive_scans_when_enabled(monkeypatch, tmp_path, fake_model):
    from services import user_module_virus_scan as virus_scan

    _use_root(monkeypatch, tmp_path)
    data = _build_release_zip(tmp_path)
    monkeypatch.setenv("ZJT_USER_MODULE_IMPORT_VIRUS_SCAN", "true")

    def _infected(_release_dir, *, check_deadline=None):
        raise virus_scan.VirusScanError("发现病毒，导入已中止: driver.py（stream: X FOUND）")

    monkeypatch.setattr(virus_scan, "scan_release_for_viruses", _infected)
    report = import_service.import_uploaded_archive(data)
    assert report.items[0].status == "invalid"
    assert "病毒" in report.items[0].error
    # 带毒内容不得落进模块标准目录
    assert not (tmp_path / "modules").exists()


def test_virus_scan_multichunk_instream_framing(monkeypatch, tmp_path):
    """超过 64KB 的文件按 INSTREAM 协议分块传输。"""

    from services import user_module_virus_scan as virus_scan

    target = tmp_path / "big.py"
    target.write_bytes(b"x" * (150 * 1024))
    sockets = [_FakeClamdSocket([b"stream: OK\n"])]
    virus_scan.scan_files_for_viruses([target], _connect=lambda *a, **k: sockets[0])
    sent = bytes(sockets[0].sent)
    assert sent.startswith(b"zINSTREAM\0")
    assert sent.count(struct.pack(">I", virus_scan._CHUNK_SIZE)) == 2
    assert sent.endswith(b"\0\0\0\0")


# ---------- 错误提示可读性 ----------


def test_unknown_format_error_mentions_filename():
    with pytest.raises(ValueError, match="报告.docx"):
        import_service.extract_upload_archive(b"\xd0\xcf\x11\xe0" + b"\0" * 32, "报告.docx")


def test_import_reports_missing_src_with_packaging_hint(monkeypatch, tmp_path, fake_model):
    _use_root(monkeypatch, tmp_path)
    release_dir = tmp_path / "only-manifest"
    release_dir.mkdir()
    payload = _manifest().model_dump(mode="json", round_trip=True)
    payload["code_digest"] = None
    atomic_write_json(release_dir / "manifest.json", payload)
    payload["code_digest"] = compute_release_digest(release_dir)
    atomic_write_json(release_dir / "manifest.json", payload)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.write(release_dir / "manifest.json", "manifest.json")
    report = import_service.import_uploaded_archive(buffer.getvalue())
    assert report.items[0].status == "invalid"
    assert "src/" in report.items[0].error
    assert "Release 目录" in report.items[0].error


def test_failed_item_carries_upload_filename(monkeypatch, tmp_path, fake_model):
    _use_root(monkeypatch, tmp_path)
    report = import_service.import_uploaded_archive(b"not an archive", "ref2v-2.6.6.zip")
    item = report.items[0]
    assert item.status == "invalid"
    assert item.release_name == "ref2v-2.6.6.zip"
    assert "ref2v-2.6.6.zip" in item.error


def test_digest_mismatch_error_suggests_repacking(monkeypatch, tmp_path, fake_model):
    _use_root(monkeypatch, tmp_path)
    data = _build_release_zip(tmp_path, extra_files={"src/readme-notes.txt": b"tampered"})
    report = import_service.import_uploaded_archive(data)
    assert report.items[0].status == "invalid"
    assert "重新打包" in report.items[0].error


def test_import_accepts_windows_published_legacy_digest(monkeypatch, tmp_path, fake_model):
    """Windows 上以旧算法发布的 Release 必须能在 Linux 导入端验过。

    旧代码用 Path 对象排序，Windows 路径比较大小写不敏感（manifest.json
    先于 README.md），Linux 按字节序（README.md 在前）——同一批文件在
    两个平台算出的旧格式摘要不同。release_digest_matches 需兜底 Windows 序。
    """
    _use_root(monkeypatch, tmp_path)
    release_dir = tmp_path / "release-src-win"
    release_dir.mkdir()
    (release_dir / "src").mkdir()
    # Windows 文本模式写出 CRLF 文件（paths.py 的 atomic_write_* 文本模式转换）
    (release_dir / "src" / "driver.py").write_bytes(b"print('demo')\r\n")
    (release_dir / "README.md").write_bytes(b"# demo\r\n")
    payload = _manifest().model_dump(mode="json", round_trip=True)
    payload["code_digest"] = None
    atomic_write_json(release_dir / "manifest.json", payload)
    windows_digest = compute_release_digest(
        release_dir, legacy=True, windows_order=True
    )
    payload["code_digest"] = windows_digest
    atomic_write_json(release_dir / "manifest.json", payload)
    # 前置条件：Windows 序与 Linux 序旧算法摘要确实不同（排序差异生效）
    assert windows_digest != compute_release_digest(release_dir, legacy=True)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(release_dir.rglob("*")):
            if path.is_file():
                archive.writestr(
                    path.relative_to(release_dir).as_posix(), path.read_bytes()
                )

    report = import_service.import_uploaded_archive(buffer.getvalue(), "win.zip")
    item = report.items[0]
    assert item.status == "valid"
    assert item.action == "marked_ready"
    assert item.resealed is False


def test_upload_reseal_on_digest_mismatch(monkeypatch, tmp_path, fake_model):
    """摘要不匹配的包在显式授权（allow_reseal）下按当前字节重封并导入。

    安装区 manifest.code_digest、登记摘要与文件内容三者重新自洽，
    运行时四层完整性校验（与 validate_release_dir 同一套）可正常通过。
    """
    _use_root(monkeypatch, tmp_path)
    data = _build_release_zip(tmp_path, extra_files={"src/extra-notes.md": b"regenerated\n"})

    # 未授权：仍拒绝，且错误提示指明 reseal 出路
    report = import_service.import_uploaded_archive(data)
    item = report.items[0]
    assert item.status == "invalid"
    assert item.resealed is False
    assert "reseal" in item.error

    # 授权重封：导入成功并带标记
    report = import_service.import_uploaded_archive(data, allow_reseal=True)
    item = report.items[0]
    assert item.status == "valid"
    assert item.action == "marked_ready"
    assert item.resealed is True
    target = tmp_path / item.release_path
    assert (target / "src" / "extra-notes.md").is_file()
    assert compute_release_digest(target) == item.manifest["code_digest"]
    # 安装后的目录通过同一套校验（Runner 加载时按它做完整性校验）
    assert import_service.validate_release_dir(target)["code_digest"] == item.manifest["code_digest"]

    # 幂等：同一包再次授权导入复用已有登记
    again = import_service.import_uploaded_archive(data, allow_reseal=True)
    assert again.items[0].action == "existed"
    assert again.items[0].resealed is True


def test_upload_reseal_does_not_bypass_content_checks(monkeypatch, tmp_path, fake_model):
    """重封只针对摘要失配；布局/后缀等内容校验失败时授权也无效。"""
    _use_root(monkeypatch, tmp_path)
    data = _build_release_zip(tmp_path, extra_files={"src/evil.exe": b"MZ"})
    report = import_service.import_uploaded_archive(data, allow_reseal=True)
    item = report.items[0]
    assert item.status == "invalid"
    assert item.resealed is False
    assert "不允许可执行" in item.error


# ---------- 真实压缩工具兼容性回归（7-Zip/WinRAR 生成的包） ----------


def test_precheck_tolerates_none_size_entries():
    """部分 7z 文件的目录条目体积字段为 None，预检不得抛 TypeError。"""
    import_service._precheck_archive_entries(
        [
            ("release-dir", True, None, False),
            ("release-dir/manifest.json", False, 120, False),
            ("release-dir/src", True, None, False),
            ("release-dir/src/driver.py", False, 60, False),
        ]
    )


def test_import_7z_with_explicit_directory_entries(monkeypatch, tmp_path, fake_model):
    """7-Zip 图形界面打包会写入显式目录条目（writeall 复现），必须能导入。"""
    import py7zr

    _use_root(monkeypatch, tmp_path)
    data = _build_release_zip(tmp_path, archive_format="7z")

    # 重新用 writeall 方式打包（包含显式目录条目），内容与摘要保持一致
    release_dir = tmp_path / "release-src"
    buffer = io.BytesIO()
    with py7zr.SevenZipFile(buffer, "w") as archive:
        archive.writeall(release_dir, "release-dir")
    data = buffer.getvalue()

    report = import_service.import_uploaded_archive(data, "release.7z")
    item = report.items[0]
    assert item.status == "valid"
    assert item.action == "marked_ready"
    assert (tmp_path / item.release_path / "src" / "driver.py").is_file()


def test_import_zip_with_explicit_directory_entries(monkeypatch, tmp_path, fake_model):
    """zip 同样可能存在显式目录条目，行为应与 7z 一致。"""
    _use_root(monkeypatch, tmp_path)
    data = _build_release_zip(tmp_path)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("release-dir/", b"")
        archive.writestr("release-dir/src/", b"")
        with zipfile.ZipFile(io.BytesIO(data)) as source:
            for name in source.namelist():
                archive.writestr("release-dir/" + name, source.read(name))
    report = import_service.import_uploaded_archive(buffer.getvalue(), "release.zip")
    assert report.items[0].action == "marked_ready"


def test_import_7z_unsupported_method_has_actionable_message(monkeypatch, tmp_path, fake_model):
    """7-Zip 24+ 的新压缩算法（如 zstd）py7zr 不支持，报错须给出重新打包指引。"""
    import py7zr

    _use_root(monkeypatch, tmp_path)

    class _Fake7z:
        def list(self):
            raise py7zr.exceptions.UnsupportedCompressionMethodError("zstd", "method not supported")

        def extractall(self, path=None):
            return None

        def close(self):
            return None

    data = _build_release_zip(tmp_path, archive_format="7z")
    monkeypatch.setattr(py7zr, "SevenZipFile", lambda *a, **k: _Fake7z())
    report = import_service.import_uploaded_archive(data, "new-algo.7z")
    assert report.items[0].status == "invalid"
    assert "不支持的压缩算法" in report.items[0].error
    assert "LZMA2" in report.items[0].error


def test_import_7z_encrypted_archive_has_actionable_message(monkeypatch, tmp_path, fake_model):
    import py7zr

    _use_root(monkeypatch, tmp_path)

    class _Fake7z:
        def list(self):
            raise py7zr.exceptions.PasswordRequired()

        def extractall(self, path=None):
            return None

        def close(self):
            return None

    data = _build_release_zip(tmp_path, archive_format="7z")
    monkeypatch.setattr(py7zr, "SevenZipFile", lambda *a, **k: _Fake7z())
    report = import_service.import_uploaded_archive(data, "encrypted.7z")
    assert report.items[0].status == "invalid"
    assert "密码" in report.items[0].error


def test_import_zip_with_deep_nested_prefix(monkeypatch, tmp_path, fake_model):
    """从项目目录打包产生的多层前缀（modules/<m>/releases/<v>/）也能定位 Release。"""
    _use_root(monkeypatch, tmp_path)
    data = _build_release_zip(tmp_path)
    prefix = "modules/vendor.demo/releases/1.0.0-aaa/"

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        with zipfile.ZipFile(io.BytesIO(data)) as source:
            for name in source.namelist():
                archive.writestr(prefix + name, source.read(name))
    report = import_service.import_uploaded_archive(buffer.getvalue(), "deep.zip")
    item = report.items[0]
    assert item.status == "valid"
    assert item.action == "marked_ready"
    assert item.module_id == "vendor.demo"


def test_import_rar_password_protected_has_actionable_message(monkeypatch, tmp_path, fake_model):
    _use_root(monkeypatch, tmp_path)
    fake_rarfile = types.ModuleType("rarfile")

    class RarError(Exception):
        pass

    class RarCannotExec(RarError):
        pass

    class PasswordRequired(RarError):
        pass

    class _FakeInfo:
        filename = "manifest.json"
        file_size = 2

        def isdir(self):
            return False

    class _FakeRarFile:
        def __init__(self, _stream):
            pass

        def infolist(self):
            return [_FakeInfo()]

        def extractall(self, _path):
            raise PasswordRequired("password required")

        def close(self):
            pass

    fake_rarfile.RarFile = _FakeRarFile
    fake_rarfile.Error = RarError
    fake_rarfile.RarCannotExec = RarCannotExec
    fake_rarfile.PasswordRequired = PasswordRequired
    monkeypatch.setitem(sys.modules, "rarfile", fake_rarfile)

    data = b"Rar!\x1a\x07\x01\x00" + b"\0" * 64
    report = import_service.import_uploaded_archive(data, "locked.rar")
    assert report.items[0].status == "invalid"
    assert "密码" in report.items[0].error
    assert "去掉密码" in report.items[0].error
