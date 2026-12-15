#!/usr/bin/env python3
"""
Lint reference_images 字段所有权（桥接写入必须走条目级合并）。

背景：location/character.reference_images 是混合所有权容器——无 source 的条目归
草稿（文件仓）所有，带系统 source（config/reference_images_constants.py）的条目
归运行时（DB）所有。2026-12-14 故事板 25 事故：入库发布桥把文件仓 JSON 整字段
覆盖进 DB，运行时生成的场景顶视图 / 对面图每次提交被清空。任何
「文件仓 <-> DB」的桥接写入必须走 services/reference_images_merge.py 的条目级合并。

Rules:
  R8  error    给 LocationModel.update / CharacterModel.update /
               *.create_or_update 传 reference_images= 或 ** 解包的新调用点，
               必须登记 scripts/lint_reference_images_overwrite_allowlist.txt
  R9  warning  reference_images= 直接给 None 字面量——确认意图是"显式清空"
               （Model.update 的 None=清空契约被删除参考图等接口有意依赖）

局限（有意为之，保持零依赖）：
  - 只静态匹配四类调用（值是 Name / 以 Model 名结尾的 Attribute）；
    别名赋值（lm = LocationModel; lm.update(...)）不识别。
  - enterprise/ 为独立仓，默认不扫描。

Usage:
  python scripts/lint_reference_images_overwrite.py
  python scripts/lint_reference_images_overwrite.py --root . --allow-file scripts/lint_reference_images_overwrite_allowlist.txt
"""
from __future__ import annotations

import argparse
import ast
import sys
from dataclasses import dataclass
from pathlib import Path


# 目标调用：模型名（Name 或 Attribute 尾段）× 方法名
MODEL_NAMES = frozenset({"LocationModel", "CharacterModel"})
TARGET_METHODS = frozenset({"update", "create_or_update"})

RULE_R8 = "R8"
RULE_R9 = "R9"

EXCLUDED_DIRS = {
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".pytest_tmp",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "alembic",
    "auto_test",
    "bin",
    "enterprise",  # 独立仓，自行接入
    "node_modules",
    "temp",
    "venv",
    "tests",  # 测试夹具里的构造调用不参与（自有测试另行覆盖 lint 行为）
}


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: str
    path: Path
    line: int
    qualname: str
    message: str


class CallVisitor(ast.NodeVisitor):
    """收集 LocationModel/CharacterModel 四类调用的 reference_images 传参形态。"""

    def __init__(self, path: Path):
        self.path = path
        self.findings: list[Finding] = []
        self._class_stack: list[str] = []
        self._function_stack: list[str] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._class_stack.append(node.name)
        self.generic_visit(node)
        self._class_stack.pop()

    def _visit_function(self, node) -> None:
        self._function_stack.append(node.name)
        self.generic_visit(node)
        self._function_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    def _qualname(self) -> str:
        parts = [*self._class_stack, *self._function_stack]
        return ".".join(parts) if parts else "<module>"

    @staticmethod
    def _is_target_callee(func: ast.expr) -> bool:
        """func 形如 <LocationModel|CharacterModel>.<update|create_or_update>。"""
        if not isinstance(func, ast.Attribute) or func.attr not in TARGET_METHODS:
            return False
        value = func.value
        if isinstance(value, ast.Name):
            return value.id in MODEL_NAMES
        if isinstance(value, ast.Attribute):
            # models.LocationModel.update 之类：尾段是模型名
            return value.attr in MODEL_NAMES
        return False

    def visit_Call(self, node: ast.Call) -> None:
        if self._is_target_callee(node.func):
            qualname = self._qualname()
            has_star_unpack = any(kw.arg is None for kw in node.keywords)
            reference_images_kw = next(
                (kw for kw in node.keywords if kw.arg == "reference_images"), None
            )
            if has_star_unpack or reference_images_kw is not None:
                self.findings.append(Finding(
                    RULE_R8, "error", self.path, node.lineno, qualname,
                    "给 LocationModel/CharacterModel 的 update/create_or_update "
                    "传 reference_images=（或 ** 解包）必须登记 allowlist：桥接写入"
                    "要走 services/reference_images_merge.py 条目级合并，直传会整字段"
                    "覆盖运行时系统条目（2026-12-14 故事板 25 事故同款）",
                ))
            if reference_images_kw is not None and isinstance(
                reference_images_kw.value, ast.Constant
            ) and reference_images_kw.value.value is None:
                self.findings.append(Finding(
                    RULE_R9, "warning", self.path, node.lineno, qualname,
                    "reference_images=None 字面量：确认意图是「显式清空」"
                    "（Model.update 的 None=清空契约被删除参考图等接口有意依赖）",
                ))
        self.generic_visit(node)


def iter_python_files(root: Path):
    for path in sorted(root.rglob("*.py")):
        try:
            parts = set(path.relative_to(root).parts[:-1])
        except ValueError:
            continue
        if parts.intersection(EXCLUDED_DIRS):
            continue
        # pytest basetemp / 临时检出等 .tmp* 目录不参与扫描
        if any(part.startswith(".tmp") for part in parts):
            continue
        yield path


def load_allowlist(path: Path | None) -> set[str]:
    if not path or not path.exists():
        return set()
    entries = set()
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        entries.add(line.replace("\\", "/"))
    return entries


def scan_file(path: Path) -> CallVisitor:
    try:
        source = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        source = path.read_text(encoding="utf-8-sig", errors="ignore")
    tree = ast.parse(source, filename=str(path))
    visitor = CallVisitor(path)
    visitor.visit(tree)
    return visitor


def emit(finding: Finding, root: Path) -> None:
    rel_path = finding.path.relative_to(root).as_posix()
    prefix = "::warning" if finding.severity == "warning" else "::error"
    print(f"{prefix} file={rel_path},line={finding.line}::{finding.rule} {finding.message}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument(
        "--allow-file",
        type=Path,
        default=Path("scripts/lint_reference_images_overwrite_allowlist.txt"),
    )
    return parser.parse_args()


def _force_utf8_stdout() -> None:
    """Windows 管道下 stdout 默认 GBK，与 CI/测试的 UTF-8 解码不一致；统一为 UTF-8。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main() -> int:
    _force_utf8_stdout()
    args = parse_args()
    root = args.root.resolve()
    allow_file = args.allow_file
    if not allow_file.is_absolute():
        allow_file = root / allow_file
    allowlist = load_allowlist(allow_file)

    errors: list[Finding] = []
    warnings: list[Finding] = []

    for path in iter_python_files(root):
        try:
            visitor = scan_file(path)
        except SyntaxError as exc:
            errors.append(Finding(
                "PY", "error", path, exc.lineno or 1, "<module>",
                f"syntax error: {exc.msg}",
            ))
            continue
        for finding in visitor.findings:
            rel_path = finding.path.relative_to(root).as_posix()
            if finding.rule == RULE_R8 and f"{rel_path}::{finding.qualname}:{finding.rule}" in allowlist:
                continue
            (warnings if finding.severity == "warning" else errors).append(finding)

    for finding in warnings:
        emit(finding, root)
    for finding in errors:
        emit(finding, root)

    print(
        f"reference_images overwrite lint: {len(errors)} error(s), "
        f"{len(warnings)} warning(s)"
    )
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
