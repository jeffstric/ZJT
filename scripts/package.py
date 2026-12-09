#!/usr/bin/env python3
"""
ZJT 打包脚本
生成三个平台的发布包：Windows、macOS x86_64、macOS ARM
"""

import argparse
import fnmatch
import os
import shutil
import subprocess
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path

import yaml


# ============================================
# 配置
# ============================================

# 当前脚本所在目录（代码目录）
# 获取项目根目录（scripts 的父目录）
CODE_PATH = Path(__file__).parent.parent.resolve()


def _resolve_nas_path() -> Path:
    """从配置文件读取打包物料源目录（智剧通\\bin 的父目录）。

    读取顺序（命中即用，全部缺失则回退默认值）：
      1. 打包机本地配置 config_dev.yml / config_prod.yml（不入发布包，仅构建机存在）
      2. 模板配置 config.example.yml
      3. 默认值 H:\\智剧通

    通过环境变量 ZJT_PACKAGE_SOURCE 可强制覆盖，优先级最高。

    package.py 是独立运行的构建脚本，不依赖项目运行时配置系统（config.config_util
    会触发 model / unified_config 等重依赖），这里用 yaml 直接读取即可。
    """
    default_path = Path(r"H:\智剧通")
    env_override = os.environ.get("ZJT_PACKAGE_SOURCE")
    if env_override:
        return Path(env_override).expanduser()

    # 候选配置文件：打包机本地配置优先于模板
    config_candidates = [
        CODE_PATH / "config_dev.yml",
        CODE_PATH / "config_prod.yml",
        CODE_PATH / "config.example.yml",
    ]
    for config_file in config_candidates:
        if not config_file.is_file():
            continue
        try:
            with open(config_file, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
        except Exception:
            continue
        source = (data.get("bin") or {}).get("package_source")
        if source:
            return Path(str(source)).expanduser()
    return default_path


# NAS 盘路径（存放二进制文件）；可在配置文件 bin.package_source 中覆盖，
# 保留为模块级变量以便测试通过 monkeypatch 注入。
NAS_PATH = _resolve_nas_path()

# 输出目录
OUTPUT_PATH = CODE_PATH / "dist"

# 不需要打包的目录
EXCLUDE_DIRS = [
    "bin",
    ".git",
    "__pycache__",
    "dist",
    "auto_test",
    ".python-version",
    "upload",
    "data",
    "logs",
    ".pytest_cache",
    ".pytest_tmp",
    ".tmp",
    ".zcode",
    ".venv",
    "build",
    "enterprise",
    ".pyarmor",  # PyArmor 加密工具的本地缓存/运行时目录，不属于发布包
]

# 不需要打包的目录（相对路径，只排除特定子目录）
EXCLUDE_SUBDIRS = [
    "files/script_writer",
    "files/tmp",
]

# 不需要打包的文件
EXCLUDE_FILES = [
    "config_unit.yml",
    "config_prod.yml",
    "config_dev.yml",
    "package.py",
    "package.bat",
    "build_enterprise.py",
    ".launcher_lock",  # 启动器运行时文件锁（scripts/launchers/launcher_mac.py），不以 .lock 结尾需单列
]

# 不需要打包的目录（相对路径前缀，仅排除特定子树；2026-12-05 3D 空间商业
# 迁移：docs/superpowers/ 是本地过程文档（实施清单/基线记录），不属于发布物）
EXCLUDE_RELPATH_PREFIXES = [
    "docs/superpowers/",
]

# 不需要打包的文件扩展名
EXCLUDE_EXTENSIONS = [
    ".spec",
    # 运行时文件锁（scheduler.lock、script_split_worker_*.lock、.launcher_lock 等），
    # 内容为进程 PID，打入包内无意义；worker 持锁时复制会 PermissionError 导致打包失败
    ".lock",
]

# 命中排除规则但仍需打包的文件白名单
EXCLUDE_FILE_WHITELIST = [
    "uv.lock",  # uv 依赖锁定文件，发行包安装依赖时必需
]


# ============================================
# 平台配置
# ============================================

PLATFORMS = {
    "Windows": {
        "mysql_src": "mysql",
        "mysql_dst": "mysql",
        "ffmpeg_src": "ffmpeg",
        "ffmpeg_dst": "ffmpeg",
        "git_src": "git",
        "git_dst": "git",
        "uv_src": "uv.exe",
        "uv_dst": "uv.exe",
        # uv 托管 Python：打入包内 bin/python，新用户解压即用、跳过 GitHub 下载
        "python_request": "cpython-3.10.20-windows-x86_64-none",
        "python_src": "python-windows",  # NAS 预留目录（uv 托管布局）
        "extra_files": ["start.bat"],
        "exclude_files": ["start.command", "create_mac_app.sh"],
    },
    "macOS-x86": {
        "mysql_src": "mysql-macos-x86",
        "mysql_dst": "mysql",
        "ffmpeg_src": "ffmpeg_mac",
        "ffmpeg_dst": "ffmpeg",
        "uv_src": "mac_x86_uv",
        "uv_dst": "uv",
        "python_request": "cpython-3.10-macos-x86_64-none",
        "python_src": "python-macos-x86",  # NAS 物料待准备（x86 Mac 上 uv python install 后上传）
        "extra_files": ["start.command", "create_mac_app.sh"],
        "exclude_files": ["start.bat"],
    },
    "macOS-ARM": {
        "mysql_src": "mysql-macos-arm",
        "mysql_dst": "mysql",
        "ffmpeg_src": "ffmpeg_mac",
        "ffmpeg_dst": "ffmpeg",
        "uv_src": "mac_arm_uv",
        "uv_dst": "uv",
        "python_request": "cpython-3.10-macos-aarch64-none",
        "python_src": "python-macos-arm",  # NAS 物料待准备（ARM Mac 上 uv python install 后上传）
        "extra_files": ["start.command", "create_mac_app.sh"],
        "exclude_files": ["start.bat"],
    },
}


# ============================================
# 工具函数
# ============================================

def get_version():
    """获取版本号，优先使用 git tag，否则使用日期"""
    try:
        result = subprocess.run(
            ["git", "describe", "--tags", "--abbrev=0"],
            cwd=CODE_PATH,
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:
        pass
    return datetime.now().strftime("%Y%m%d")


def should_exclude_dir(name: str) -> bool:
    """判断目录是否应该被排除"""
    return name in EXCLUDE_DIRS


def should_exclude_file(name: str, rel_path: str = "") -> bool:
    """判断文件是否应该被排除"""
    # 白名单优先：命中排除规则但仍需打包的文件
    if name in EXCLUDE_FILE_WHITELIST:
        return False
    # 相对路径前缀排除（docs/superpowers/ 等本地过程文档子树）
    normalized_rel = str(rel_path or "").replace("\\", "/").lstrip("/")
    for prefix in EXCLUDE_RELPATH_PREFIXES:
        if normalized_rel == prefix.rstrip("/") or normalized_rel.startswith(prefix):
            return True
    # Windows 特殊设备文件名（不区分大小写）
    windows_device_names = {"nul", "con", "prn", "aux"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}
    if name.lower() in windows_device_names:
        return True
    # 检查文件名匹配
    if name in EXCLUDE_FILES:
        return True
    # 检查文件扩展名匹配
    if any(name.endswith(ext) for ext in EXCLUDE_EXTENSIONS):
        return True
    # 检查根目录下的压缩包
    if not rel_path or rel_path == name:
        if any(name.endswith(ext) for ext in [".zip", ".tar", ".tar.gz", ".7z", ".rar"]):
            return True
    return False


def fix_line_endings(file_path: Path, extensions: list[str] = [".sh", ".command"]):
    """将文本文件的 CRLF 行尾符转换为 LF（Unix 格式）"""
    # 只处理指定扩展名的文件
    if not any(file_path.name.lower().endswith(ext) for ext in extensions):
        return

    try:
        # 读取文件内容
        content = file_path.read_text(encoding="utf-8")
        # 替换 CRLF 为 LF
        content = content.replace("\r\n", "\n")
        # 写回文件（使用 newline="" 禁止 Windows 自动转换 \n 为 \r\n）
        file_path.write_text(content, encoding="utf-8", newline="")
        print(f"      - Fixed line endings: {file_path.name}")
    except Exception:
        # 忽略非文本文件或其他错误
        pass


def copy_file_with_retry(src: Path, dst: Path, max_retries: int = 3, delay: float = 0.5):
    """带重试机制的文件复制"""
    for attempt in range(max_retries):
        try:
            shutil.copy2(src, dst)
            return
        except PermissionError as e:
            if attempt < max_retries - 1:
                print(f"      [RETRY] {src.name} (attempt {attempt + 1}/{max_retries})")
                time.sleep(delay)
            else:
                print(f"      [ERROR] Failed to copy: {src}")
                print(f"      [ERROR] Destination: {dst}")
                raise PermissionError(f"无法复制文件 {src}: {e}") from e


def copy_source_files(src_dir: Path, dst_dir: Path, exclude_files: list):
    """复制源代码文件（递归处理，排除指定目录和文件）"""

    def copy_recursive(current_src: Path, current_dst: Path, rel_path: str = ""):
        for item in current_src.iterdir():
            item_rel_path = f"{rel_path}/{item.name}" if rel_path else item.name

            # 跳过排除的目录
            if item.is_dir():
                if should_exclude_dir(item.name):
                    continue
                # 检查是否是排除的子目录
                if any(item_rel_path == sub or item_rel_path.startswith(sub + "/") for sub in EXCLUDE_SUBDIRS):
                    continue
                # 递归复制
                new_dst = current_dst / item.name
                new_dst.mkdir(parents=True, exist_ok=True)
                copy_recursive(item, new_dst, item_rel_path)
            else:
                # 跳过排除的文件
                if should_exclude_file(item.name, item_rel_path):
                    continue
                if item.name in exclude_files:
                    continue
                # 复制文件（带重试）
                copy_file_with_retry(item, current_dst / item.name)
                # 修复 shell 脚本的行尾符
                fix_line_endings(current_dst / item.name)

    copy_recursive(src_dir, dst_dir)


# uv 托管 Python 可执行文件的候选相对位置（用于校验物料有效性）
PYTHON_EXE_CANDIDATES = ("python.exe", "bin/python3", "bin/python3.10")


def find_managed_python_dirs(src_dir: Path, python_request: str) -> list:
    """在物料目录中查找符合请求的 uv 托管 Python 目录。

    python_request 形如 cpython-3.10-windows-x86_64-none；
    实际安装目录带完整版本号（cpython-3.10.20-windows-x86_64-none），按通配匹配。
    通过 resolve() 去重，跳过指向同一真实目录的 junction/符号链接，避免重复打包。
    """
    if not src_dir.is_dir():
        return []
    impl, version, platform = python_request.split("-", 2)
    pattern = f"{impl}-{version}*-{platform}"
    found = {}
    for item in sorted(src_dir.iterdir()):
        if not item.is_dir() or not fnmatch.fnmatch(item.name, pattern):
            continue
        real = item.resolve()
        if not any((real / exe).exists() for exe in PYTHON_EXE_CANDIDATES):
            continue
        found[str(real)] = real
    return list(found.values())


def copy_managed_python(bin_dir: Path, platform_config: dict, platform_name: str):
    """把 uv 托管 Python 打进 bin/python：新用户解压即用，跳过 GitHub 下载解释器。

    物料来源优先级：
      1. NAS 上按 uv 托管布局准备的目录（platform_config["python_src"]）
      2. 本仓库 bin/python（bin 不入 git，仅开发机本地有）
      3. Windows：用刚打包的 uv 现场安装（有 uv 缓存时很快）

    macOS 物料需在对应架构机器上 uv python install 准备后放入 NAS，未就绪时告警跳过。
    """
    python_request = platform_config.get("python_request")
    if not python_request:
        return
    python_dst = bin_dir / "python"
    is_windows = platform_name == "Windows"

    def validate_windows_python():
        if not is_windows:
            return
        python_executable = python_dst / python_request / "python.exe"
        if not python_executable.is_file():
            raise RuntimeError(f"uv 未生成预期的内置 Python：{python_executable}")
        probe = subprocess.run(
            [str(python_executable), "-I", "-c", "import encodings; print('bundled-python-ok')"],
            cwd=bin_dir.parent,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
        if probe.returncode != 0 or "bundled-python-ok" not in probe.stdout:
            detail = (probe.stderr or probe.stdout or "Python probe failed").strip()
            raise RuntimeError(f"内置 Python 完整性检查失败：{detail}")

    sources = []
    if platform_config.get("python_src"):
        sources.append((f"NAS bin/{platform_config['python_src']}",
                        NAS_PATH / "bin" / platform_config["python_src"]))
    sources.append(("本地仓库 bin/python", CODE_PATH / "bin" / "python"))

    for label, src in sources:
        managed = find_managed_python_dirs(src, python_request)
        if not managed:
            continue
        for real_dir in managed:
            print(f"    - Python: {real_dir.name} ({label}) -> python/{real_dir.name}")
            shutil.copytree(real_dir, python_dst / real_dir.name)
        validate_windows_python()
        return

    # Windows：现场用 uv 安装（uv 有下载缓存，通常很快）
    uv_exe = bin_dir / "uv" / platform_config["uv_dst"]
    if is_windows and uv_exe.exists():
        print(f"    - Python: 物料目录无可用托管 Python，改用 uv 现场安装 {python_request} ...")
        env = dict(os.environ)
        env["UV_PYTHON_INSTALL_DIR"] = str(python_dst)
        env.pop("UV_PYTHON_DOWNLOADS", None)
        try:
            completed = subprocess.run(
                [
                    str(uv_exe), "python", "install",
                    "--install-dir", str(python_dst),
                    "--no-bin", "--no-registry",
                    python_request,
                ],
                cwd=bin_dir.parent,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=900,
                check=False,
            )
            if completed.returncode != 0:
                detail = (completed.stderr or completed.stdout or "unknown uv error").strip()
                print(f"    - Python: [WARN] uv 现场安装失败: {detail}")
        except Exception as e:
            print(f"    - Python: [WARN] uv 现场安装失败: {e}")
        if find_managed_python_dirs(python_dst, python_request):
            validate_windows_python()
            return

    msg = (f"未找到 {python_request} 的托管 Python 物料，"
           f"包内 bin/python 为空，用户首启仍需联网下载")
    if is_windows:
        raise RuntimeError(f"{msg}（Windows 包必须内置 Python）")
    print(f"    - Python: [WARN] {msg}，本次跳过")


def _patch_mysql_binlog_retention(mysql_dir: Path, label: str) -> None:
    """确保一体包 MySQL 配置含 binlog_expire_logs_seconds（约 7 天）。仅写文件，无 SQL。"""
    try:
        launchers_dir = CODE_PATH / "scripts" / "launchers"
        if str(launchers_dir) not in sys.path:
            sys.path.insert(0, str(launchers_dir))
        # package.py 不依赖运行时 config 系统；工具内有默认 604800 回退
        if str(CODE_PATH) not in sys.path:
            sys.path.insert(0, str(CODE_PATH))
        from mysql_binlog_config import ensure_mysql_dir_binlog_retention

        results = ensure_mysql_dir_binlog_retention(mysql_dir)
        if not results:
            print(f"    - MySQL binlog: [WARN] {label} 下未找到 my.ini/my.cnf 配置文件")
            return
        for path, ok, msg in results:
            tag = "OK" if ok else "WARN"
            print(f"    - MySQL binlog: [{tag}] {msg}")
    except Exception as e:
        print(f"    - MySQL binlog: [WARN] {label} 处理失败（忽略）: {e}")


def copy_binaries(dst_dir: Path, platform_config: dict, platform_name: str = ""):
    """复制二进制文件"""
    bin_dir = dst_dir / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)

    # 复制 MySQL
    mysql_src = NAS_PATH / "bin" / platform_config["mysql_src"]
    mysql_dst = bin_dir / platform_config["mysql_dst"]
    print(f"    - MySQL: {platform_config['mysql_src']} -> {platform_config['mysql_dst']}")
    # 先尽量修正 NAS 源物料，使后续打包天然带上 7 天策略
    if mysql_src.is_dir():
        _patch_mysql_binlog_retention(mysql_src, f"源 {mysql_src}")
    shutil.copytree(mysql_src, mysql_dst)
    # 包内再 ensure 一次（源只读失败时仍保证发布包正确）
    _patch_mysql_binlog_retention(mysql_dst, f"包内 {mysql_dst}")

    # 复制 FFmpeg
    ffmpeg_src = NAS_PATH / "bin" / platform_config["ffmpeg_src"]
    ffmpeg_dst = bin_dir / platform_config["ffmpeg_dst"]
    print(f"    - FFmpeg: {platform_config['ffmpeg_src']} -> {platform_config['ffmpeg_dst']}")
    shutil.copytree(ffmpeg_src, ffmpeg_dst)

    # 复制 Git（仅 Windows 需要，macOS/Linux 自带）
    if "git_src" in platform_config:
        git_src = NAS_PATH / "bin" / platform_config["git_src"]
        git_dst = bin_dir / platform_config["git_dst"]
        print(f"    - Git: {platform_config['git_src']} -> {platform_config['git_dst']}")
        shutil.copytree(git_src, git_dst)

    # 复制 UV
    uv_src = NAS_PATH / "bin" / "uv" / platform_config["uv_src"]
    uv_dst_dir = bin_dir / "uv"
    uv_dst_dir.mkdir(parents=True, exist_ok=True)
    uv_dst = uv_dst_dir / platform_config["uv_dst"]
    print(f"    - UV: {platform_config['uv_src']} -> uv/{platform_config['uv_dst']}")
    shutil.copy2(uv_src, uv_dst)

    # 复制 uv 托管 Python（需在 UV 之后，Windows 物料缺失时可用它现场安装）
    copy_managed_python(bin_dir, platform_config, platform_name)


def is_executable_file(file_path: Path, rel_path: Path) -> bool:
    """判断文件是否应该是可执行的（白名单模式）"""
    filename = file_path.name

    # MySQL 可执行文件
    mysql_executables = {"mysqld", "mysql", "mysqladmin", "mysqld_safe", "mysqlcheck", "mysqldump"}

    # FFmpeg 可执行文件
    ffmpeg_executables = {"ffmpeg", "ffprobe", "ffplay"}

    # Git 可执行文件
    git_executables = {"git", "git-upload-pack", "git-upload-archive", "git-receive-pack", "git-shell"}

    # UV 可执行文件
    uv_executables = {"uv"}

    # 检查是否在对应的目录下
    # arcname 格式为: ZJT-macOS-ARM/bin/ffmpeg/ffmpeg
    # parts[0] = 包名, parts[1] = bin, parts[2] = 子目录名, parts[3] = 文件名
    parts = rel_path.parts

    # 查找 bin 目录的位置（可能在 parts[0] 或 parts[1]）
    bin_index = -1
    for i, part in enumerate(parts):
        if part == "bin":
            bin_index = i
            break

    if bin_index >= 0 and len(parts) >= bin_index + 3:
        subdir = parts[bin_index + 1]
        if subdir == "mysql" and filename in mysql_executables:
            return True
        if subdir == "ffmpeg" and filename in ffmpeg_executables:
            return True
        if subdir == "git" and filename in git_executables:
            return True
        if subdir == "uv" and filename in uv_executables:
            return True
        # uv 托管 Python（macOS/Linux）：cpython-*/bin/ 下的文件需要可执行权限
        if (subdir == "python" and len(parts) >= bin_index + 4
                and parts[bin_index + 2].startswith("cpython-")
                and parts[bin_index + 3] == "bin"):
            return True

    # shell 脚本
    if file_path.suffix in [".sh", ".command"]:
        return True

    return False


def create_zip(src_dir: Path, output_file: Path):
    """创建 ZIP 压缩包（保留 Unix 可执行权限）"""
    with zipfile.ZipFile(output_file, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(src_dir):
            for file in files:
                file_path = Path(root) / file
                arcname = file_path.relative_to(src_dir.parent)

                # 判断是否需要可执行权限
                is_exec = is_executable_file(file_path, arcname)

                # 创建 ZipInfo 对象
                zinfo = zipfile.ZipInfo(str(arcname))
                zinfo.compress_type = zipfile.ZIP_DEFLATED

                # 设置 Unix 权限（对 Windows 无影响，对 macOS/Linux 有效）
                # create_system = 3 表示 Unix 格式，解压工具会根据运行环境自动处理
                zinfo.create_system = 3
                if is_exec:
                    # Unix 可执行权限: 0o100755 (S_IFREG | 0755)
                    zinfo.external_attr = 0o100755 << 16
                    print(f"    [EXEC] {arcname} -> 0o755")
                else:
                    # 普通文件权限: 0o100644 (S_IFREG | 0644)
                    zinfo.external_attr = 0o100644 << 16

                # 读取文件内容并写入
                with open(file_path, "rb") as f:
                    zf.writestr(zinfo, f.read())


def safe_remove_tree(path: Path, max_retries: int = 3, delay: float = 1.0):
    """安全删除目录树（带重试机制）"""
    if not path.exists():
        return

    for attempt in range(max_retries):
        try:
            shutil.rmtree(path)
            return
        except PermissionError as e:
            if attempt < max_retries - 1:
                print(f"  [RETRY] Removing {path.name} (attempt {attempt + 1}/{max_retries})")
                time.sleep(delay)
            else:
                print(f"  [ERROR] Failed to remove: {path}")
                raise PermissionError(f"无法删除目录 {path}: {e}\n提示：请关闭所有可能占用文件的程序（如编辑器、文件管理器等）") from e


def build_platform(name: str, config: dict, version: str):
    """构建单个平台的发布包"""
    print(f"[{name}] Building...")

    # 创建临时目录
    temp_dir = OUTPUT_PATH / "temp"
    if temp_dir.exists():
        print("  - Cleaning up temporary directory...")
        safe_remove_tree(temp_dir)
        time.sleep(0.5)  # 等待文件系统完全释放
    temp_dir.mkdir(parents=True, exist_ok=True)

    # 包目录
    package_name = f"ZJT-{name}"
    package_dir = temp_dir / package_name
    package_dir.mkdir(parents=True, exist_ok=True)

    # 复制源代码
    print("  - Copying source files...")
    copy_source_files(CODE_PATH, package_dir, config["exclude_files"])

    # 复制二进制文件
    print("  - Copying binaries...")
    copy_binaries(package_dir, config, name)

    # 复制额外的启动文件
    print("  - Copying startup files...")
    for extra_file in config["extra_files"]:
        src = CODE_PATH / extra_file
        if src.exists():
            shutil.copy2(src, package_dir / extra_file)
            # 修复额外脚本文件的行尾符
            fix_line_endings(package_dir / extra_file)

    # 创建 ZIP
    output_file = OUTPUT_PATH / f"{package_name}-{version}.zip"
    print(f"  - Creating archive: {output_file.name}...")
    create_zip(package_dir, output_file)

    # 清理临时目录
    print("  - Cleaning up...")
    safe_remove_tree(temp_dir)

    print(f"  [OK] {package_name}-{version}.zip")
    print()

    return output_file


# ============================================
# 主函数
# ============================================

def main():
    # 解析命令行参数
    parser = argparse.ArgumentParser(description="ZJT Package Builder")
    parser.add_argument(
        "-v", "--version",
        type=str,
        default=None,
        help="指定版本号（默认使用 git tag 或日期）"
    )
    parser.add_argument(
        "-p", "--platform",
        type=str,
        choices=list(PLATFORMS.keys()) + ["all"],
        default="all",
        help="指定构建平台（默认: all）"
    )
    args = parser.parse_args()

    print()
    print("=" * 50)
    print("  ZJT Package Builder")
    print("=" * 50)
    print()

    # 检查 NAS 路径
    if not NAS_PATH.exists():
        print(f"[ERROR] NAS path not found: {NAS_PATH}")
        print("[INFO] Please ensure NAS drive is connected")
        input("\nPress Enter to exit...")
        return

    # 创建输出目录
    OUTPUT_PATH.mkdir(parents=True, exist_ok=True)

    # 获取版本号（优先使用命令行参数）
    version = args.version if args.version else get_version()
    print(f"[INFO] Version: {version}")
    print(f"[INFO] Source: {CODE_PATH}")
    print(f"[INFO] Binaries: {NAS_PATH}")
    print(f"[INFO] Output: {OUTPUT_PATH}")
    print()

    # 确定要构建的平台
    if args.platform == "all":
        platforms_to_build = list(PLATFORMS.items())
    else:
        platforms_to_build = [(args.platform, PLATFORMS[args.platform])]

    # 构建各平台
    output_files = []
    for i, (name, config) in enumerate(platforms_to_build, 1):
        print(f"[{i}/{len(platforms_to_build)}] ", end="")
        output_file = build_platform(name, config, version)
        output_files.append(output_file)

    # 完成
    print("=" * 50)
    print("  Build Complete!")
    print("=" * 50)
    print()
    print("Output files:")
    for f in output_files:
        size_mb = f.stat().st_size / (1024 * 1024)
        print(f"  - {f.name} ({size_mb:.1f} MB)")
    print()
    print(f"Location: {OUTPUT_PATH}")
    print()

    input("Press Enter to exit...")


if __name__ == "__main__":
    main()
