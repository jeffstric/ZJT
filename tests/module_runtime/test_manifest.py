import json
import sys
import unicodedata
from pathlib import Path

import pytest

from module_runtime.manifest import (
    ModuleManifest,
    compute_release_digest,
    load_manifest,
    release_digest_matches,
)
from module_runtime.protocol import Completed, MediaRef


def valid_manifest(**overrides):
    payload = {
        "manifest_schema_version": 1,
        "module_id": "demo.echo",
        "name": "Echo demo",
        "version": "1.0.0",
        "code_digest": "sha256:" + "a" * 64,
        "entrypoint": "src.driver:Driver",
        "rpc_protocol": "user-module-rpc/v1",
        "driver_protocol": "media-driver/v1",
        "sdk_version": "1.0.0",
        "core_compat": ">=2.1.5",
        # 跟随当前解释器版本，与 GenerationWorkspace._normalize_manifest_for_generation
        # 保持一致（见 docs/backend/user_modules_review.md M7），避免测试与运行环境脱节。
        "python_compat": f">={sys.version_info.major}.{sys.version_info.minor},<{sys.version_info.major}.{sys.version_info.minor + 1}",
        "execution_model": "native_async",
        "capabilities": [
            {
                "operation": "echo_image",
                "media_kind": "image",
                "completion_modes": ["immediate"],
            }
        ],
    }
    payload.update(overrides)
    return payload


def _write_digest_release(
    root: Path,
    *,
    source_name: str = "src/driver.py",
    source_data: bytes = b"value = 1\n",
) -> Path:
    source_path = root / source_name
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_bytes(source_data)
    (root / "manifest.json").write_text(
        json.dumps(valid_manifest(), ensure_ascii=False), encoding="utf-8"
    )
    return root


def test_manifest_accepts_v1_contract():
    manifest = ModuleManifest.model_validate(valid_manifest())
    assert manifest.module_id == "demo.echo"
    assert manifest.capabilities[0].operation == "echo_image"


def test_manifest_rejects_duplicate_operations():
    capability = valid_manifest()["capabilities"][0]
    with pytest.raises(ValueError, match="不能重复"):
        ModuleManifest.model_validate(valid_manifest(capabilities=[capability, capability]))


def test_manifest_completion_modes_accept_multiple_modes():
    payload = valid_manifest()
    payload["capabilities"][0]["completion_modes"] = ["webhook", "polling", "webhook"]
    manifest = ModuleManifest.model_validate(payload)
    assert manifest.capabilities[0].completion_modes == {"webhook", "polling"}


def test_manifest_rejects_reserved_secret_names():
    with pytest.raises(ValueError, match="保留环境变量"):
        ModuleManifest.model_validate(
            valid_manifest(permissions={"secret_names": ["PATH"]})
        )


def test_manifest_rejects_unimplemented_execution_model():
    with pytest.raises(ValueError, match="native_async"):
        ModuleManifest.model_validate(valid_manifest(execution_model="blocking_io"))


def test_media_ref_rejects_local_file_scheme():
    with pytest.raises(ValueError, match="http/https"):
        MediaRef(media_kind="image", url="file:///etc/passwd")


def test_completed_output_count_is_bounded():
    outputs = [
        MediaRef(media_kind="image", url=f"https://example.invalid/{index}.png")
        for index in range(65)
    ]
    with pytest.raises(ValueError):
        Completed(outputs=outputs)


def test_load_manifest_requires_release_digest(tmp_path: Path):
    path = tmp_path / "manifest.json"
    path.write_text(
        json.dumps(valid_manifest(code_digest=None), ensure_ascii=False),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="code_digest"):
        load_manifest(path)
    assert load_manifest(path, require_digest=False).code_digest is None


def test_compute_release_digest_covers_manifest_but_ignores_its_digest_field(tmp_path: Path):
    source = tmp_path / "src"
    source.mkdir()
    (source / "driver.py").write_text("value = 1\n", encoding="utf-8")
    payload = valid_manifest(code_digest=None)
    (tmp_path / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    first = compute_release_digest(tmp_path)
    payload["code_digest"] = "sha256:" + "b" * 64
    (tmp_path / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=4), encoding="utf-8"
    )
    assert compute_release_digest(tmp_path) == first
    payload["permissions"] = {"secret_names": ["EXAMPLE_API_KEY"]}
    (tmp_path / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    assert compute_release_digest(tmp_path) != first


def test_compute_release_digest_changes_with_source(tmp_path: Path):
    source = tmp_path / "src"
    source.mkdir()
    driver_path = source / "driver.py"
    driver_path.write_text("value = 1\n", encoding="utf-8")
    (tmp_path / "manifest.json").write_text(
        json.dumps(valid_manifest(code_digest=None), ensure_ascii=False)
    )
    first = compute_release_digest(tmp_path)
    driver_path.write_text("value = 2\n", encoding="utf-8")
    assert compute_release_digest(tmp_path) != first


def test_tool_cache_dirs_do_not_change_digest(tmp_path: Path):
    """工具缓存目录（.pytest_cache 等）不参与摘要：同一份代码摘要必须一致。"""

    release = _write_digest_release(tmp_path / "release")
    clean_digest = compute_release_digest(release)

    cache = release / ".pytest_cache" / "v" / "cache"
    cache.mkdir(parents=True)
    (cache / "nodeids").write_text("[]\n", encoding="utf-8")
    (release / ".pytest_cache" / "README.md").write_text("cache\n", encoding="utf-8")

    assert compute_release_digest(release) == clean_digest
    # 含缓存目录的旧算法摘要仍然可以算出来，用于兼容存量 Release
    assert compute_release_digest(release, ignore_noise_dirs=False) != clean_digest


def test_release_digest_matches_accepts_legacy_digest_with_cache_dir(tmp_path: Path):
    """存量 Release 把缓存目录算进了摘要：仍要能校验通过。"""

    release = _write_digest_release(tmp_path / "release")
    cache = release / ".pytest_cache"
    cache.mkdir()
    (cache / "README.md").write_text("cache\n", encoding="utf-8")
    legacy_digest = compute_release_digest(release, ignore_noise_dirs=False)

    # 含缓存目录的旧摘要与新摘要不同，但旧摘要仍要能校验通过
    assert legacy_digest != compute_release_digest(release)
    assert release_digest_matches(release, legacy_digest)


def test_normalized_digest_tolerates_crlf_and_utf8_bom(tmp_path: Path):
    original = _write_digest_release(
        tmp_path / "original", source_data=b"one = 1\ntwo = 2\nthree = 3\n"
    )
    variant = _write_digest_release(
        tmp_path / "variant", source_data=b"\xef\xbb\xbfone = 1\r\ntwo = 2\rthree = 3\n"
    )
    manifest_path = variant / "manifest.json"
    manifest_path.write_bytes(b"\xef\xbb\xbf" + manifest_path.read_bytes())

    assert load_manifest(manifest_path).module_id == "demo.echo"
    assert compute_release_digest(variant) == compute_release_digest(original)


def test_normalized_digest_preserves_binary_bytes(tmp_path: Path):
    original = _write_digest_release(
        tmp_path / "original",
        source_name="vendor/payload.bin",
        source_data=b"\x00\r\n\xff",
    )
    variant = _write_digest_release(
        tmp_path / "variant",
        source_name="vendor/payload.bin",
        source_data=b"\x00\n\xff",
    )

    assert compute_release_digest(original) != compute_release_digest(variant)


def test_windows_order_legacy_digest_matches_windows_path_sorting(tmp_path: Path):
    """windows_order 必须精确复现旧算法在 Windows 上的文件顺序。

    旧代码用 Path 对象排序，Windows 侧等价于 PureWindowsPath 的大小写
    不敏感比较（反斜杠分隔符）。分隔符与数字/大写字母的大小关系和正斜杠
    相反（'\\'=0x5C > '/'=0x2F），因此这些名字的先后在两种排序里不同。
    """
    import hashlib
    from pathlib import PureWindowsPath

    release = tmp_path / "release"
    (release / "src").mkdir(parents=True)
    (release / "src" / "driver.py").write_bytes(b"value = 1\n")
    (release / "src0.py").write_bytes(b"value = 0\n")
    (release / "manifest.json").write_text(
        json.dumps(valid_manifest(code_digest=None), ensure_ascii=False), encoding="utf-8"
    )

    # 参照实现：旧算法（原始字节 + 原始相对路径），但按 Windows 路径顺序排序
    files = sorted(
        (path for path in release.rglob("*") if path.is_file()),
        key=lambda path: str(PureWindowsPath(path)).lower(),
    )
    reference = hashlib.sha256()
    for path in files:
        reference.update(path.relative_to(release).as_posix().encode("utf-8"))
        reference.update(b"\0")
        if path.name == "manifest.json":
            payload = ModuleManifest.model_validate_json(
                path.read_text(encoding="utf-8")
            ).model_dump(mode="json", round_trip=True)
            for capability in payload.get("capabilities", []):
                capability["completion_modes"] = sorted(capability["completion_modes"])
            payload.pop("code_digest", None)
            reference.update(
                json.dumps(
                    payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ).encode("utf-8")
            )
        else:
            reference.update(path.read_bytes())
        reference.update(b"\0")
    expected = f"sha256:{reference.hexdigest()}"

    assert compute_release_digest(release, legacy=True, windows_order=True) == expected
    # 该布局下两种排序结果确实不同，说明 windows_order 不是 legacy 的别名
    assert compute_release_digest(release, legacy=True) != expected


def test_normalized_digest_tolerates_nfd_filenames(tmp_path: Path):
    nfc_name = "src/caf\u00e9.py"
    nfd_name = unicodedata.normalize("NFD", nfc_name)
    nfc_release = _write_digest_release(tmp_path / "nfc", source_name=nfc_name)
    nfd_release = _write_digest_release(tmp_path / "nfd", source_name=nfd_name)

    assert compute_release_digest(nfc_release) == compute_release_digest(nfd_release)


def test_normalized_digest_ignores_cross_platform_noise(tmp_path: Path):
    release = _write_digest_release(tmp_path)
    expected = compute_release_digest(release)
    for name in (".DS_Store", "Thumbs.db", "desktop.ini", "._driver.py"):
        (release / name).write_bytes(b"noise")
    (release / "src" / "driver.pyo").write_bytes(b"bytecode")

    assert compute_release_digest(release) == expected


def test_clean_release_normalized_digest_matches_legacy(tmp_path: Path):
    release = _write_digest_release(tmp_path)

    assert compute_release_digest(release) == compute_release_digest(release, legacy=True)


def test_release_digest_matches_falls_back_to_legacy(tmp_path: Path):
    release = _write_digest_release(tmp_path, source_data=b"value = 1\r\n")
    legacy_digest = compute_release_digest(release, legacy=True)

    assert compute_release_digest(release) != legacy_digest
    assert release_digest_matches(release, legacy_digest)
    assert not release_digest_matches(release, "sha256:" + "0" * 64)
