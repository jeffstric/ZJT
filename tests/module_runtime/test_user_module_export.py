import asyncio
import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

import api.user_module_admin as admin_api
import services.user_module_export_service as export_service
import services.user_module_import_service as import_service
from module_runtime.manifest import ModuleManifest, compute_release_digest
from module_runtime.paths import atomic_write_json


def _write_release(root: Path) -> Path:
    release_dir = root / "modules" / "vendor.demo" / "releases" / "1.0.0-test"
    release_dir.mkdir(parents=True)
    (release_dir / "src").mkdir()
    (release_dir / "src" / "driver.py").write_text("print('demo')\n", encoding="utf-8")
    manifest = ModuleManifest(
        module_id="vendor.demo",
        name="Demo Module",
        version="1.0.0",
        entrypoint="src.driver:Driver",
        capabilities=[
            {
                "operation": "image_to_video",
                "media_kind": "video",
                "completion_modes": ["polling"],
            }
        ],
    )
    payload = manifest.model_dump(mode="json", round_trip=True)
    payload["code_digest"] = None
    atomic_write_json(release_dir / "manifest.json", payload)
    payload["code_digest"] = compute_release_digest(release_dir)
    atomic_write_json(release_dir / "manifest.json", payload)
    cache_dir = release_dir / "src" / "__pycache__"
    cache_dir.mkdir()
    (cache_dir / "driver.pyc").write_bytes(b"cache")
    return release_dir


def _release_identity(release_dir: Path) -> tuple[str, str]:
    manifest = json.loads((release_dir / "manifest.json").read_text(encoding="utf-8"))
    return manifest["version"], manifest["code_digest"]


@pytest.mark.parametrize("archive_format", ["zip", "7z"])
def test_exported_archive_can_be_imported(archive_format, tmp_path):
    release_dir = _write_release(tmp_path)
    noise_files = (
        ".DS_Store",
        "Thumbs.db",
        "desktop.ini",
        "src/._driver.py",
        "src/driver.pyo",
    )
    for name in noise_files:
        (release_dir / name).write_bytes(b"noise")
    version, digest = _release_identity(release_dir)
    artifact = export_service.create_release_export(
        release_dir,
        module_id="vendor.demo",
        version=version,
        code_digest=digest,
        archive_format=archive_format,
    )
    extract_dir = None
    try:
        assert artifact.filename.endswith(f".{archive_format}")
        data = artifact.path.read_bytes()
        extract_dir = import_service.extract_upload_archive(data, artifact.filename)
        imported_root = import_service._locate_release_root(extract_dir)
        manifest = import_service.validate_release_dir(imported_root)
        assert manifest["module_id"] == "vendor.demo"
        assert manifest["code_digest"] == digest
        assert not (imported_root / "src" / "__pycache__").exists()
        for name in noise_files:
            assert not (imported_root / name).exists()
    finally:
        artifact.cleanup()
        if extract_dir is not None:
            import_service.shutil.rmtree(extract_dir, ignore_errors=True)


def test_export_allows_tool_cache_dir_in_release(tmp_path):
    """跑过测试的 Release 带 .pytest_cache：导出不能被当成「夹带杂物」拒绝。

    存量 Release 的摘要可能把缓存目录算进去，导出时保留它才能在另一环境
    导入时对得上摘要（导入端默认不剔除噪声目录）。
    """

    release_dir = _write_release(tmp_path)
    cache_dir = release_dir / ".pytest_cache" / "v" / "cache"
    cache_dir.mkdir(parents=True)
    (cache_dir / "nodeids").write_text("[]\n", encoding="utf-8")
    version, digest = _release_identity(release_dir)
    artifact = export_service.create_release_export(
        release_dir,
        module_id="vendor.demo",
        version=version,
        code_digest=digest,
        archive_format="zip",
    )
    try:
        with zipfile.ZipFile(artifact.path) as archive:
            names = archive.namelist()
        assert any(name.startswith(".pytest_cache/") for name in names)
    finally:
        artifact.cleanup()


def test_rar_export_invokes_external_encoder(monkeypatch, tmp_path):
    release_dir = _write_release(tmp_path)
    version, digest = _release_identity(release_dir)
    calls = []
    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        Path(command[-2]).write_bytes(b"Rar!\x1a\x07\x01\x00archive")
        return SimpleNamespace(returncode=0, stdout=b"")

    monkeypatch.setattr(export_service, "_rar_executable", lambda: "C:/Tools/Rar.exe")
    monkeypatch.setattr(export_service.subprocess, "run", fake_run)
    artifact = export_service.create_release_export(
        release_dir,
        module_id="vendor.demo",
        version=version,
        code_digest=digest,
        archive_format="rar",
    )
    try:
        assert artifact.media_type == "application/vnd.rar"
        assert artifact.filename.endswith(".rar")
        assert calls[0][0][0] == "C:/Tools/Rar.exe"
        assert "-x*.pyo" in calls[0][0]
        assert "-x._*" in calls[0][0]
        assert "-x*/._*" in calls[0][0]
        assert calls[0][1]["timeout"] == export_service.USER_MODULE_EXPORT_ARCHIVE_TIMEOUT_SECONDS
    finally:
        artifact.cleanup()


def test_export_rejects_tampered_release(tmp_path):
    release_dir = _write_release(tmp_path)
    version, digest = _release_identity(release_dir)
    (release_dir / "src" / "driver.py").write_text("print('tampered')\n", encoding="utf-8")
    with pytest.raises(ValueError, match="不一致"):
        export_service.create_release_export(
            release_dir,
            module_id="vendor.demo",
            version=version,
            code_digest=digest,
        )


def test_export_endpoint_downloads_file_and_cleans_temp_dir(monkeypatch, tmp_path):
    release_dir = _write_release(tmp_path)
    version, digest = _release_identity(release_dir)
    created = []
    original_create = export_service.create_release_export

    def tracked_create(*args, **kwargs):
        artifact = original_create(*args, **kwargs)
        created.append(artifact)
        return artifact

    async def authenticated(_authorization):
        return SimpleNamespace(id=1), None

    async def resolved_release(module_id, release_id):
        assert module_id == "vendor.demo"
        assert release_id == 7
        return SimpleNamespace(version=version, code_digest=digest), release_dir

    async def scenario():
        monkeypatch.setattr(admin_api, "_require_admin_user", authenticated)
        monkeypatch.setattr(admin_api, "_resolve_release_dir", resolved_release)
        monkeypatch.setattr(export_service, "create_release_export", tracked_create)
        app = FastAPI()
        app.include_router(admin_api.router)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/api/admin/user-modules/vendor.demo/releases/7/export?format=zip",
                headers={"Authorization": "Bearer test"},
            )
            invalid = await client.get(
                "/api/admin/user-modules/vendor.demo/releases/7/export?format=tar",
                headers={"Authorization": "Bearer test"},
            )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/zip")
        assert ".zip" in response.headers["content-disposition"]
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            assert "manifest.json" in archive.namelist()
            assert "src/driver.py" in archive.namelist()
        assert invalid.status_code == 422
        assert created and not created[0].temp_root.exists()

    asyncio.run(scenario())
