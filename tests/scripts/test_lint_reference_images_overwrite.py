"""reference_images 字段所有权 lint（R8/R9）自测。

覆盖：命中报 error / allowlist 放行（含 ** 解包）/ tests/ 目录跳过 /
reference_images=None 报 warning（不影响退出码）/ 非目标调用不报。
"""
import importlib.util
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "lint_reference_images_overwrite.py"


def _load_lint_module():
    spec = importlib.util.spec_from_file_location("lint_reference_images_overwrite", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def run_lint(root: Path, allow_file: Path | None = None):
    command = [sys.executable, str(SCRIPT), "--root", str(root)]
    if allow_file:
        command.extend(["--allow-file", str(allow_file)])
    env = {k: v for k, v in __import__('os').environ.items() if not k.startswith(('DB_', 'TEST_DB_'))}
    return subprocess.run(command, text=True, capture_output=True, encoding="utf-8", env=env)


def write_py(root: Path, relative: str, content: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


UPDATE_WITH_KW = '''
def clear_variants(char_id):
    from model.character import CharacterModel
    return CharacterModel.update(char_id, reference_images=None)
'''

UPDATE_WITH_UNPACK = '''
def publish(existing, fields):
    from model.location import LocationModel
    return LocationModel.update(existing.id, **fields)
'''

SAFE_CALL = '''
def clear_parent(child_id):
    from model.location import LocationModel
    return LocationModel.update(child_id, parent_id=None)
'''

OTHER_MODEL = '''
def rename(world_id, name, payload):
    from model.world import WorldModel
    return WorldModel.update(world_id, name=name, **payload)
'''


def test_flags_reference_images_keyword_as_error(tmp_path):
    write_py(tmp_path, "bridge.py", UPDATE_WITH_KW.replace(
        "reference_images=None", "reference_images=[{\"url\": \"a\"}]"))

    result = run_lint(tmp_path)

    assert result.returncode == 1
    assert "R8" in result.stdout
    assert "bridge.py" in result.stdout


def test_flags_star_unpacking_as_error(tmp_path):
    write_py(tmp_path, "bridge.py", UPDATE_WITH_UNPACK)

    result = run_lint(tmp_path)

    assert result.returncode == 1
    assert "R8" in result.stdout
    assert "bridge.py" in result.stdout


def test_allowlist_by_qualname_suppresses_finding(tmp_path):
    """登记键用 相对路径::函数限定名:R8（比行号稳，server.py 一万四千行行号常漂）。"""
    write_py(tmp_path, "bridge.py", UPDATE_WITH_KW)
    allow_file = tmp_path / "allow.txt"
    allow_file.write_text("bridge.py::clear_variants:R8\n", encoding="utf-8")

    result = run_lint(tmp_path, allow_file=allow_file)

    assert result.returncode == 0
    assert "R8" not in result.stdout


def test_none_literal_reports_warning_without_failing(tmp_path):
    write_py(tmp_path, "cleanup.py", UPDATE_WITH_KW)
    allow_file = tmp_path / "allow.txt"
    allow_file.write_text("cleanup.py::clear_variants:R8\n", encoding="utf-8")

    result = run_lint(tmp_path, allow_file=allow_file)

    assert result.returncode == 0
    assert "R9" in result.stdout
    assert "warning" in result.stdout


def test_tests_directory_is_skipped(tmp_path):
    write_py(tmp_path, "tests/test_anything.py", UPDATE_WITH_KW)

    result = run_lint(tmp_path)

    assert result.returncode == 0
    assert "R8" not in result.stdout


def test_non_target_calls_not_flagged(tmp_path):
    write_py(tmp_path, "ops.py", SAFE_CALL + OTHER_MODEL)

    result = run_lint(tmp_path)

    assert result.returncode == 0
    assert "R8" not in result.stdout


def test_repo_self_check_passes_with_committed_allowlist():
    """仓库自身 + 已提交 allowlist 必须零 error（防 allowlist 漂移）。"""
    allow_file = REPO_ROOT / "scripts" / "lint_reference_images_overwrite_allowlist.txt"
    result = run_lint(REPO_ROOT, allow_file=allow_file)
    assert result.returncode == 0, result.stdout
