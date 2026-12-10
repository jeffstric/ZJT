#!/usr/bin/env python3
"""
Static lint: 社区主仓不得夹带企业包商业实现。

背景：3D 空间商业实现（修复算法、阈值参数、提示词资产原文、商业编排步骤）
随 `zjt_enterprise` 私有仓交付，社区仓只保留数据契约、几何测量口径、预览与
手动编辑、普通生图链路（判据见 enterprise/doc/spatial_docs_migration.md）。
历史上曾有 26 个商业实现文件落在主仓路径并被推送（2026-12-05 随「3D 空间商业
实现整体迁入 enterprise 包」删除），其源码仍留在 git 历史里——本 lint 负责
阻止再次发生。

Rules:
  L1  error  社区仓里存在企业包独有的商业实现文件（主仓自己实现了商业模块）
  L2  error  社区仓里**定义**了商业提示词资产常量（引用企业包是允许的）
  L3  error  社区仓里出现商业提示词正文特征片段（比逐个常量名更通用）
  L4  error  社区仓 git 历史里出现过商业实现路径（再次误提交的历史证据）

L1/L2/L3 只看**社区仓自己跟踪的文件**；`from enterprise.xxx import yyy` 这类
**调用**企业包的 facade 写法是合法的，不报错。

L4 需要完整历史（CI 里 checkout 需 `fetch-depth: 0`）。

用法:
    python scripts/lint_commercial_leak.py
    python scripts/lint_commercial_leak.py --allow-file scripts/lint_commercial_leak_allowlist.txt
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


# --------------------------------------------------------------------------
# 企业包独有商业实现文件清单（相对企业仓根：目录 -> 文件名）。
#
# 与企业仓 `zjt_enterprise` 保持同步：企业包新增商业实现模块时，在此登记，
# 才能挡住它被误放进社区仓。社区仓里**同名不同物**的开源模块（如
# module_runtime/、api/user_module_*.py）不在此列——那些是主动开源化的。
# --------------------------------------------------------------------------
COMMERCIAL_MODULE_PATHS: dict[str, list[str]] = {
    "dependencies": [
        "__init__.py",
        "license_guard.py",
    ],
    "routes": [
        "admin_commission.py",
        "branding.py",
        "commercial_license.py",
        "commission.py",
        "user.py",
        "user_module_admin.py",
        "user_modules.py",
    ],
    "services": [
        "agent_failure_notifier.py",
        "branding_provider.py",
        "commission_service.py",
        "registration_quota_provider.py",
        "runninghub_key_pool_provider.py",
    ],
    "services/dialogue_emotion": [
        "__init__.py",
        "normalize.py",
        "parser_prompt.py",
        "provider.py",
    ],
    "services/face_mask": [
        "__init__.py",
        "generated_video_grid_service.py",
        "generated_video_grid_trimmer.py",
        "image_face_grid.py",
        "provider.py",
    ],
    "services/grid_border_clean": [
        "__init__.py",
        "cleaner.py",
        "provider.py",
    ],
    "services/license": [
        "__init__.py",
        "cache.py",
        "checkpoints.py",
        "client.py",
        "device.py",
        "errors.py",
        "manager.py",
        "models.py",
        "policy.py",
        "public_keys.py",
        "rebootstrap.py",
        "runtime.py",
        "security_config.py",
        "state.py",
        "verifier.py",
    ],
    "services/script_split_quality": [
        "__init__.py",
        "contract.py",
        "dependency_scheduler.py",
        "planner.py",
        "spatial_handoff.py",
        "spatial_materializer.py",
        "spatial_state.py",
        "spatial_validator.py",
        "strategy.py",
        "validator.py",
    ],
    "services/shot_conformity": [
        "__init__.py",
        "api.py",
        "constants.py",
        "inputs.py",
        "judge.py",
        "service.py",
        "store.py",
    ],
    "services/storyboard_quality_sequence": [
        "__init__.py",
        "contract.py",
        "location_references.py",
        "prompt_policy.py",
        "strategy.py",
    ],
    "services/storyboard_spatial": [
        "continuity.py",
        "desc_side_reconciler.py",
        "location_world_generate.py",
        "location_world_generate_prompts.py",
        "mannequin_landmarks.json",
        "photo_camera_solver.py",
        "plate_chirality_check.py",
        "plate_isolation_check.py",
        "projection.py",
        "prompt_context.py",
        "prop_build_registry.py",
        "scene_photo_topview_service.py",
        "scene_plate_angle_cache.py",
        "scene_plate_angle_service.py",
        "scene_plate_batch.py",
        "scene_plate_job.py",
        "scene_plate_prompt.py",
        "scene_plate_views.py",
        "schema.py",
        "shot_three_scene_generate.py",
        "split_prompts.py",
        "three_actor_fill.py",
        "three_axis_repair.py",
        "three_collision.py",
        "three_composition.py",
        "three_framing_repair.py",
        "three_orbit.py",
        "three_slot_anchor.py",
        "three_space_review.py",
        "world_builder.py",
    ],
    "task": [
        "__init__.py",
        "retry_handler.py",
    ],
    "tests": [
        "test_branding_provider.py",
        "test_branding_route_guard.py",
        "test_commercial_license_activate.py",
        "test_commercial_license_status.py",
        "test_commission_license_gate.py",
        "test_registration_quota_provider.py",
        "test_registration_rollback.py",
        "test_retry_handler_before_finish.py",
        "test_runninghub_key_pool_congest.py",
        "test_runninghub_key_pool_provider.py",
        "test_runninghub_key_pool_wallet.py",
        "test_user_module_license_gate.py",
    ],
    "tests/api": [
        "__init__.py",
    ],
    "tests/face_mask": [
        "test_generated_video_grid_service.py",
        "test_generated_video_grid_trimmer.py",
        "test_image_face_grid.py",
        "test_provider.py",
        "test_runninghub_image_face_grid.py",
    ],
    "tests/grid_border_clean": [
        "test_grid_border_clean.py",
    ],
    "tests/license": [
        "test_cache_client_state.py",
        "test_cache_dir_isolation.py",
        "test_manager.py",
        "test_policy.py",
        "test_rebootstrap.py",
        "test_runtime.py",
        "test_security_config.py",
        "test_verifier.py",
    ],
    "tests/llm": [
        "test_desc_side_reconciler.py",
        "test_script_parser_spatial_layout_prompt.py",
    ],
    "tests/services": [
        "test_dialogue_emotion.py",
        "test_location_world_auto_generate.py",
        "test_location_world_generate.py",
        "test_photo_camera_solver.py",
        "test_plate_chirality_check.py",
        "test_plate_isolation_check.py",
        "test_prop_build_registry.py",
        "test_scene_plate_angle_cache.py",
        "test_scene_plate_batch.py",
        "test_scene_plate_prompt.py",
        "test_scene_plate_views.py",
        "test_script_split_quality.py",
        "test_script_split_quality_spatial_dependency.py",
        "test_script_split_spatial_materializer.py",
        "test_script_split_spatial_state.py",
        "test_script_split_world_binding.py",
        "test_shot_conformity_review.py",
        "test_shot_conformity_server_mount.py",
        "test_shot_three_scene_generate.py",
        "test_stage_block_visibility.py",
        "test_storyboard_quality_prompt_policy.py",
        "test_storyboard_spatial_axis_repair.py",
        "test_storyboard_spatial_collision.py",
        "test_storyboard_spatial_facing.py",
        "test_storyboard_spatial_location_world.py",
        "test_storyboard_spatial_orbit.py",
        "test_storyboard_spatial_orbit_review.py",
        "test_storyboard_spatial_projection_2d.py",
        "test_storyboard_spatial_projection_edition.py",
        "test_storyboard_spatial_prop_chain.py",
        "test_storyboard_spatial_slot_anchor.py",
        "test_storyboard_spatial_space_review.py",
        "test_storyboard_spatial_stage_relation.py",
        "test_storyboard_spatial_three_framing.py",
    ],
    "tools": [
        "content_tools.py",
        "marketing_video_tools.py",
        "video_tools.py",
    ],
}


# 商业提示词资产常量名：社区仓只允许**从企业包读取**，不允许自己定义一份。
# （主仓侧的读取入口是 services/storyboard_spatial/provider.py 的白名单。）
COMMERCIAL_PROMPT_CONSTANTS = (
    "GENERATE_SYSTEM_PROMPT",
    "GENERATE_USER_PROMPT_TMPL",
    "PREVIOUS_WORLD_SECTION_TMPL",
    "GENERATE_RETRY_PROMPT_TMPL",
    "THREE_SCENE_CODE_REQUIREMENTS",
    "THREE_SCENE_AXIS_REQUIREMENTS",
)


# 商业提示词正文的特征片段：常量改名/新增时也能兜住。
# 不含「【场景权威 3D 布景世界…」这类**运行时注入小节标题**——那句在社区
# 运行时也会出现（企业包函数生成后注入 user prompt），属可观察的接口语义。
COMMERCIAL_PROMPT_MARKERS = (
    "你是影视场景的空间建模师",
    "照片取景边界原则",
    "相邻镜机位同侧（180° 轴线）硬约束",
    "【上一版布局 · 坐标锁定",
)


# 历史里曾被商业实现占用过的主仓路径（2026-12-05 迁入企业包时被删除）。
# 这些路径一旦重新出现在任何 commit 里，说明商业实现又被写回了社区仓。
LEAKED_HISTORY_PATHS = (
    "llm/desc_side_reconciler.py",
    "services/shot_conformity/api.py",
    "services/shot_conformity/inputs.py",
    "services/shot_conformity/judge.py",
    "services/shot_conformity/service.py",
    "services/shot_conformity/store.py",
    "services/storyboard_spatial/location_world_generate.py",
    "services/storyboard_spatial/mannequin_landmarks.json",
    "services/storyboard_spatial/photo_camera_solver.py",
    "services/storyboard_spatial/plate_chirality_check.py",
    "services/storyboard_spatial/plate_isolation_check.py",
    "services/storyboard_spatial/prop_build_registry.py",
    "services/storyboard_spatial/scene_plate_angle_cache.py",
    "services/storyboard_spatial/scene_plate_angle_service.py",
    "services/storyboard_spatial/scene_plate_batch.py",
    "services/storyboard_spatial/scene_plate_job.py",
    "services/storyboard_spatial/scene_plate_prompt.py",
    "services/storyboard_spatial/scene_plate_views.py",
    "services/storyboard_spatial/shot_three_scene_generate.py",
    "services/storyboard_spatial/three_collision.py",
    "services/storyboard_spatial/three_composition.py",
    "services/storyboard_spatial/three_framing_repair.py",
    "services/storyboard_spatial/three_orbit.py",
    "services/storyboard_spatial/three_slot_anchor.py",
    "services/storyboard_spatial/three_space_review.py",
)


# lint 脚本自身包含全部 marker/常量名字面量（用于检测），跳过以免自引用误报
SELF_RELATIVE_PATH = "scripts/lint_commercial_leak.py"

EXCLUDED_DIRS = {
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".venv",
    "__pycache__",
    "enterprise",
    "node_modules",
    "temp",
    "venv",
}

# 仅在**无 git 的退化扫描**里额外排除的本地噪声目录（git 模式只看跟踪文件，
# 不受影响）。这些目录是运行时产物，不属于社区仓内容。
FALLBACK_EXCLUDED_DIRS = {
    ".pytest_tmp",
    ".ruff_cache",
    "data",
    "gui-test-screenshots",
    "logs",
    "script",
}


@dataclass
class Finding:
    rule: str
    severity: str
    path: str
    line: int
    message: str


def _run_git(root: Path, args: list[str]):
    """调用 git；环境里没有 git（CI 的 python:3.10-slim 镜像即如此）或调用
    失败时返回 None，由调用方降级——脚本不能因为环境缺 git 就整体崩掉。
    """
    try:
        return subprocess.run(
            ["git", *args],
            cwd=str(root),
            capture_output=True,
            text=True,
        )
    except (FileNotFoundError, OSError):
        return None


def iter_tracked_files(root: Path):
    """git 跟踪的文件（社区仓自己提交的内容）。

    无 git 时退化为**文件系统遍历**（含未跟踪文件）——宁可多扫，也不能因为
    环境缺 git 就整个漏检。退化模式会额外排除本地噪声目录。
    """
    result = _run_git(root, ["ls-files", "-z"])
    if result is not None and result.returncode == 0:
        for rel in result.stdout.split("\0"):
            rel = rel.strip()
            if not rel:
                continue
            parts = set(Path(rel).parts)
            if parts & EXCLUDED_DIRS:
                continue
            yield rel
        return
    yield from _iter_worktree_files(root)


def _iter_worktree_files(root: Path):
    """无 git 时的兜底扫描：遍历工作树，跳过噪声目录。"""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d for d in dirnames
            if d not in EXCLUDED_DIRS and d not in FALLBACK_EXCLUDED_DIRS
        ]
        for filename in filenames:
            abs_path = Path(dirpath) / filename
            try:
                rel = str(abs_path.relative_to(root))
            except ValueError:
                continue
            if Path(rel).name.startswith(".env"):
                continue
            yield rel.replace(os.sep, "/")


def is_commercial_path(rel: str) -> str | None:
    """rel 是否是企业包独有的商业实现文件；是则返回命中说明。"""
    path = Path(rel)
    names = COMMERCIAL_MODULE_PATHS.get(path.parent.as_posix())
    if names and path.name in names:
        return f"{path.parent.as_posix()}/{path.name}"
    return None


def scan_worktree(root: Path):
    findings: list[Finding] = []
    for rel in iter_tracked_files(root):
        if rel == SELF_RELATIVE_PATH:
            continue
        hit = is_commercial_path(rel)
        if hit:
            findings.append(Finding(
                "L1", "error", rel, 0,
                "商业实现文件出现在社区仓（该实现属企业包）：" + hit,
            ))
            continue
        target = root / rel
        try:
            if target.stat().st_size > 4 * 1024 * 1024:
                continue
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if rel.endswith((".py", ".js", ".json", ".html", ".md", ".yml", ".yaml")):
            lines = text.splitlines()
            for idx, line in enumerate(lines, 1):
                if "enterprise" in line and "import" in line:
                    continue  # 调用企业包模块的 facade 写法，合法
                for const in COMMERCIAL_PROMPT_CONSTANTS:
                    # 只判「定义」：`CONST = ...` / `CONST: str = ...`；
                    # 引用（`x = f(CONST)`）不算泄露。
                    if re.match(rf"^\s*{const}\s*(?::[^=]+)?=", line):
                        findings.append(Finding(
                            "L2", "error", rel, idx,
                            f"社区仓里定义了商业提示词资产常量 {const}（应从企业包读取）",
                        ))
                for marker in COMMERCIAL_PROMPT_MARKERS:
                    if marker in line:
                        findings.append(Finding(
                            "L3", "error", rel, idx,
                            f"社区仓里出现商业提示词正文片段：{marker!r}",
                        ))
    return findings


def scan_history(root: Path):
    findings: list[Finding] = []
    # 只扫**当前 HEAD 的历史**（本分支），**不扫 --all**：
    # --all 会把其它 ref 的历史也算进来——包括 GitLab 为已关闭/失效 MR 保留的
    # `refs/merge-requests/N/head`（它们仍指向重写前的旧历史）与别人的分支。
    # 那些是别的 ref 的责任，不该由本分支的 lint 背锅而误报阻断。
    # `-m` 让 merge commit 也参与 diff，否则「通过 merge 引入」的文件查不出来。
    result = _run_git(root, [
        "log", "HEAD", "-m", "--diff-filter=ACMR", "--name-only",
        "--pretty=format:%H %ad", "--date=short",
    ])
    if result is None:
        print("::warning::环境无 git，L4（git 历史）检查已跳过；仅 L1/L2/L3 生效")
        return findings
    if result.returncode != 0:
        return findings
    commit = ""
    hexdigits = set("0123456789abcdef")
    # 同一路径可能出现在多个 commit 里；按路径汇总，列出命中次数与首个 commit
    hits: dict[str, list[str]] = {}
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        head = line.split(" ", 1)[0]
        if len(head) == 40 and set(head) <= hexdigits:
            commit = head
            continue
        if line in LEAKED_HISTORY_PATHS:
            hits.setdefault(line, []).append(commit)
    for path, commits in sorted(hits.items()):
        uniq = sorted(set(c for c in commits if c))
        first = uniq[0] if uniq else ""
        findings.append(Finding(
            "L4", "error", path, 0,
            f"商业实现路径出现在 git 历史里（{len(uniq)} 个 commit，首个 {first[:9]}）"
            "——请重写历史或从历史中剔除",
        ))
    return findings


def load_allowlist(path: Path) -> set[str]:
    if not path.exists():
        return set()
    entries = set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        item = raw.strip()
        if not item or item.startswith("#"):
            continue
        entries.add(item)
    return entries


def is_allowed(finding: Finding, root: Path, allowlist: set[str]) -> bool:
    if not allowlist:
        return False
    rel = str(Path(finding.path).resolve().relative_to(root.resolve()))
    for entry in allowlist:
        if entry == rel or entry == finding.path:
            return True
        if finding.rule == entry.split(":", 1)[0] and entry.split(":", 1)[-1].strip() in rel:
            return True
    return False


def emit(finding: Finding, root: Path) -> None:
    rel = finding.path
    try:
        rel = str(Path(finding.path).resolve().relative_to(root.resolve()))
    except ValueError:
        pass
    location = f"{rel}:{finding.line}" if finding.line else rel
    print(f"::warning file={rel},line={finding.line}::{finding.rule} {location} {finding.message}")


def main() -> int:
    parser = argparse.ArgumentParser(description="lint commercial implementation leaking into the community repo")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--allow-file", default="scripts/lint_commercial_leak_allowlist.txt")
    parser.add_argument("--skip-history", action="store_true", help="只扫工作树，跳过 L4 历史检查")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    allow_file = Path(args.allow_file)
    if not allow_file.is_absolute():
        allow_file = root / allow_file
    allowlist = load_allowlist(allow_file)

    findings = scan_worktree(root)
    if not args.skip_history:
        findings.extend(scan_history(root))

    error_count = 0
    for finding in findings:
        if is_allowed(finding, root, allowlist):
            continue
        emit(finding, root)
        if finding.severity == "error":
            error_count += 1

    if error_count:
        print(f"\ncommercial leak lint: {error_count} error(s)")
        return 1
    print("commercial leak lint: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
