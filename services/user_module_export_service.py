"""用户模块 Release 的 ZIP/7z/RAR 导出服务。"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from config.constant import (
    USER_MODULE_EXPORT_ARCHIVE_TIMEOUT_SECONDS,
    USER_MODULE_IMPORT_MAX_FILE_BYTES,
    USER_MODULE_IMPORT_MAX_FILES,
    USER_MODULE_IMPORT_MAX_TOTAL_UNCOMPRESSED_BYTES,
    USER_MODULE_IMPORT_MAX_UPLOAD_BYTES,
    USER_MODULE_RAR_EXECUTABLE_ENV_NAME,
    USER_MODULE_RELEASE_APPLEDOUBLE_PREFIX,
    USER_MODULE_RELEASE_NOISE_FILENAMES,
)
from services.user_module_import_service import detect_archive_format, validate_release_dir


@dataclass(frozen=True)
class ReleaseExportArtifact:
    path: Path
    filename: str
    media_type: str
    temp_root: Path

    def cleanup(self) -> None:
        shutil.rmtree(self.temp_root, ignore_errors=True)


def _download_filename(module_id: str, version: str, code_digest: str, archive_format: str) -> str:
    safe_version = re.sub(r"[^0-9A-Za-z._-]", "_", version) or "release"
    digest = code_digest.split(":", 1)[-1][:16]
    suffix = f"-{digest}" if digest else ""
    return f"{module_id}-{safe_version}{suffix}.{archive_format}"


def _release_files(release_dir: Path) -> list[Path]:
    root = Path(release_dir).resolve(strict=True)
    files = []
    total_bytes = 0
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if (
            "__pycache__" in relative.parts
            or path.suffix.lower() in {".pyc", ".pyo"}
            or path.name in USER_MODULE_RELEASE_NOISE_FILENAMES
            or path.name.startswith(USER_MODULE_RELEASE_APPLEDOUBLE_PREFIX)
        ):
            continue
        if path.is_symlink():
            raise ValueError(f"Release 不允许软链接: {relative.as_posix()}")
        resolved = path.resolve(strict=True)
        try:
            resolved.relative_to(root)
        except ValueError as exc:
            raise ValueError(f"Release 文件解析后越界: {relative.as_posix()}") from exc
        size = path.stat().st_size
        if size > USER_MODULE_IMPORT_MAX_FILE_BYTES:
            raise ValueError(f"Release 单文件超过导出限制: {relative.as_posix()}")
        total_bytes += size
        if total_bytes > USER_MODULE_IMPORT_MAX_TOTAL_UNCOMPRESSED_BYTES:
            raise ValueError("Release 总体积超过导出限制")
        files.append(path)
        if len(files) > USER_MODULE_IMPORT_MAX_FILES:
            raise ValueError(f"Release 文件数量超过导出限制 {USER_MODULE_IMPORT_MAX_FILES}")
    return files


def _rar_executable() -> str:
    configured = os.environ.get(USER_MODULE_RAR_EXECUTABLE_ENV_NAME, "").strip()
    candidates = [configured] if configured else []
    for command in ("rar", "Rar", "WinRAR"):
        resolved = shutil.which(command)
        if resolved:
            candidates.append(resolved)
    if os.name == "nt":
        for variable in ("ProgramFiles", "ProgramFiles(x86)"):
            base = os.environ.get(variable)
            if base:
                candidates.append(str(Path(base) / "WinRAR" / "Rar.exe"))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    raise ValueError(
        "导出 RAR 需要服务器安装 RAR/WinRAR 命令行工具；"
        f"也可通过 {USER_MODULE_RAR_EXECUTABLE_ENV_NAME} 指定 Rar.exe 路径，或改用 ZIP/7z"
    )


def _write_archive(
    archive_path: Path,
    release_dir: Path,
    files: list[Path],
    archive_format: str,
) -> None:
    if archive_format == "zip":
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in files:
                archive.write(path, path.relative_to(release_dir).as_posix())
    elif archive_format == "7z":
        try:
            import py7zr
        except ImportError as exc:  # pragma: no cover - requirements.txt 已声明该依赖
            raise ValueError("服务器未安装 py7zr 组件，无法导出 7z") from exc
        with py7zr.SevenZipFile(archive_path, "w") as archive:
            for path in files:
                archive.write(path, path.relative_to(release_dir).as_posix())
    elif archive_format == "rar":
        command = [
            _rar_executable(),
            "a",
            "-y",
            "-r",
            "-ep1",
            "-x*__pycache__*",
            "-x*.pyc",
            "-x*.pyo",
            *(f"-x*{name}" for name in sorted(USER_MODULE_RELEASE_NOISE_FILENAMES)),
            "-x._*",
            "-x*/._*",
            str(archive_path),
            ".",
        ]
        completed = subprocess.run(
            command,
            cwd=release_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=USER_MODULE_EXPORT_ARCHIVE_TIMEOUT_SECONDS,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        if completed.returncode != 0:
            output = (completed.stdout or b"").decode("utf-8", errors="replace")[-1000:]
            raise ValueError(f"RAR 导出失败: {output or completed.returncode}")
    else:
        raise ValueError("不支持的导出格式，仅支持 zip / 7z / rar")
    with archive_path.open("rb") as archive_file:
        actual_format = detect_archive_format(archive_file.read(8))
    if actual_format != archive_format:
        raise RuntimeError("压缩工具未生成预期的文件格式")


def create_release_export(
    release_dir: Path,
    *,
    module_id: str,
    version: str,
    code_digest: str,
    archive_format: str = "zip",
) -> ReleaseExportArtifact:
    """校验 Release 并创建可直接上传导入的压缩包，响应结束后由调用方清理。"""

    if archive_format not in {"zip", "7z", "rar"}:
        raise ValueError("不支持的导出格式，仅支持 zip / 7z / rar")
    release_dir = Path(release_dir).resolve(strict=True)
    manifest = validate_release_dir(release_dir)
    if manifest["module_id"] != module_id or str(manifest["version"]) != str(version):
        raise ValueError("Release 文件身份与数据库登记不一致")
    if code_digest and manifest["code_digest"] != code_digest:
        raise ValueError("Release 文件摘要与数据库登记不一致")

    files = _release_files(release_dir)
    filename = _download_filename(module_id, str(version), str(code_digest or ""), archive_format)
    temp_root = Path(tempfile.mkdtemp(prefix="um-export-"))
    archive_path = temp_root / filename
    try:
        _write_archive(archive_path, release_dir, files, archive_format)
        if archive_path.stat().st_size > USER_MODULE_IMPORT_MAX_UPLOAD_BYTES:
            raise ValueError("Release 压缩后超过后台导入的大小限制，无法导出")
        media_types = {
            "zip": "application/zip",
            "7z": "application/x-7z-compressed",
            "rar": "application/vnd.rar",
        }
        return ReleaseExportArtifact(
            path=archive_path,
            filename=filename,
            media_type=media_types[archive_format],
            temp_root=temp_root,
        )
    except Exception:
        shutil.rmtree(temp_root, ignore_errors=True)
        raise


__all__ = ["ReleaseExportArtifact", "create_release_export"]
