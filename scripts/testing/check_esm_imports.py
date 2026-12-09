# -*- coding: utf-8 -*-
"""静态校验 web/js/storyboard 模块图的 import/export 匹配（ESM 实例化失败排查）。"""
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", "web", "js", "storyboard")
ROOT = os.path.abspath(ROOT)

IMPORT_RE = re.compile(
    r"import\s+(?:([^'\"]*?)\s+from\s+)?['\"](\.[^'\"]+)['\"]", re.S)
EXPORT_NAMED_RE = re.compile(r"export\s*\{([^}]*)\}")
EXPORT_DECL_RE = re.compile(
    r"export\s+(?:async\s+)?(?:function|class|const|let|var)\s+([A-Za-z_$][\w$]*)")
EXPORT_DEFAULT_RE = re.compile(r"export\s+default\b")

def parse_exports(path):
    with open(path, encoding="utf-8") as f:
        src = f.read()
    names = set()
    for m in EXPORT_DECL_RE.finditer(src):
        names.add(m.group(1))
    for m in EXPORT_NAMED_RE.finditer(src):
        for part in m.group(1).split(","):
            part = part.strip()
            if not part:
                continue
            # 处理 `a as b`
            name = part.split(" as ")[-1].strip()
            if name:
                names.add(name)
    has_default = bool(EXPORT_DEFAULT_RE.search(src))
    return names, has_default

def parse_imports(path):
    with open(path, encoding="utf-8") as f:
        src = f.read()
    out = []
    for m in IMPORT_RE.finditer(src):
        clause, spec = m.group(1) or "", m.group(2)
        out.append((clause.strip(), spec))
    return out

errors = []
files = [os.path.join(ROOT, f) for f in os.listdir(ROOT) if f.endswith(".js")]
export_cache = {}

for path in files:
    base = os.path.basename(path)
    for clause, spec in parse_imports(path):
        target = os.path.normpath(os.path.join(os.path.dirname(path), spec))
        if not os.path.exists(target):
            errors.append(f"{base}: 引用不存在的文件 {spec}")
            continue
        if target not in export_cache:
            try:
                export_cache[target] = parse_exports(target)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{base}: 解析 {spec} 失败: {exc}")
                continue
        names, has_default = export_cache[target]
        if not clause:
            continue
        if clause.startswith("{"):
            inner = clause.strip("{} ").strip()
            for part in inner.split(","):
                part = part.strip()
                if not part:
                    continue
                imported = part.split(" as ")[0].strip()
                if imported and imported not in names:
                    errors.append(
                        f"{base}: '{imported}' 未从 {os.path.basename(target)} 导出")
        elif clause.startswith("*"):
            pass  # import * as ns —— 无需校验具名导出
        elif "," in clause:
            default_part, named_part = clause.split(",", 1)
            if default_part.strip() and not has_default:
                errors.append(f"{base}: {spec} 无 default 导出")
            inner = named_part.strip().strip("{} ").strip()
            for part in inner.split(","):
                part = part.strip()
                if not part:
                    continue
                imported = part.split(" as ")[0].strip()
                if imported and imported not in names:
                    errors.append(
                        f"{base}: '{imported}' 未从 {os.path.basename(target)} 导出")
        elif not has_default:
            errors.append(f"{base}: {spec} 无 default 导出")

if errors:
    print("发现 ESM 不匹配：")
    for e in errors:
        print(" -", e)
    sys.exit(1)
print(f"OK: {len(files)} 个模块 import/export 全部匹配")
