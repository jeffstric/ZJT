"""用户模块 Release 的导入服务（跨环境复用）。

背景：已建成模块的注册信息在 MySQL（user_module / user_module_release），
而 Release 文件在 data/user_modules/modules/<module_id>/releases/<release_name>/。
把模块复用到另一个部署有两条等价路径，最终都走同一套登记逻辑：

- import_uploaded_archive: 管理员上传 Release 目录内容打成的 zip/7z/rar，后台
  「接口模块」页的导入弹窗使用此路径（见 api/user_module_admin.py 的
  /import/upload）。
- import_disk_releases: 扫描 modules/ 下已复制好的 Release 目录
  （api 层 POST /import），供整目录复制的自动化场景使用。

导入对每个 Release 依次执行：validate_release_dir 校验（manifest 格式 +
release_digest_matches 规范化/旧格式摘要校验，防止复制损坏或篡改的代码被登记）→
register_release（按 module_id+code_digest 幂等）→ 软删除模块恢复为
disabled → ABI 兼容性校验（不兼容登记 incompatible 并附原因，跳过 ready）→
mark_release_ready。激活不在本服务内做：由 API 层复用
UserModulesModel.activate_release，与后台「激活」走完全一致的校验与指针切换。

安全约束与发布流程一致：manifest 大小/格式校验走 load_manifest；路径解析
全部经 resolve_within_root，拒绝链接与越界；上传 zip 额外做 zip-slip、
软链接、文件数量/单文件/总解压体积限制（常量见 config/constant.py）。
"""

from __future__ import annotations

import io
import json
import logging
import shutil
import stat
import tempfile
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic
from typing import Any, Dict, List, Optional

from config.constant import (
    USER_MODULE_IMPORT_ALLOWED_TOP_LEVEL,
    USER_MODULE_IMPORT_FORBIDDEN_SUFFIXES,
    USER_MODULE_IMPORT_MAX_FILE_BYTES,
    USER_MODULE_IMPORT_MAX_FILES,
    USER_MODULE_IMPORT_MAX_SCAN_ENTRIES,
    USER_MODULE_IMPORT_MAX_TOTAL_UNCOMPRESSED_BYTES,
    USER_MODULE_IMPORT_MAX_UPLOAD_BYTES,
    USER_MODULE_IMPORT_TIMEOUT_SECONDS,
    USER_MODULE_RELEASE_APPLEDOUBLE_PREFIX,
    USER_MODULE_RELEASE_NOISE_DIRNAMES,
    USER_MODULE_RELEASE_NOISE_FILENAMES,
)
from module_runtime.manifest import (
    ModuleManifest,
    compute_release_digest,
    load_manifest,
    release_digest_matches,
)
from module_runtime.paths import (
    atomic_write_json,
    get_user_module_root,
    resolve_within_root,
)

logger = logging.getLogger(__name__)


class ReleaseDigestMismatch(ValueError):
    """Release 内容与 manifest.code_digest 不一致（含规范化/旧格式两套算法均不匹配）。"""

    # 独立类型便于上传导入在管理员显式授权（reseal）时精确捕获并重封，
    # 其余调用方（磁盘扫描、导出前校验）仍按普通 ValueError 处理。


class _ImportDeadlineExceeded(Exception):
    """导入预算用尽，尚未开始写入当前 Release。

    ⚠️ 刻意不继承 TimeoutError：Python 3.11 起 asyncio.TimeoutError 就是
    TimeoutError 的别名，若本异常继承 TimeoutError，API 层捕获 wait_for 超时的
    `except asyncio.TimeoutError` 会把「内层预算用尽、已干净收尾」误判成
    「外层兜底超时、后台仍在跑」，返回误导性提示。
    """


def _check_import_deadline(deadline: Optional[float]) -> None:
    if deadline is not None and monotonic() >= deadline:
        raise _ImportDeadlineExceeded("模块导入处理超时，请缩小导入范围后重试")


_WINDOWS_DRIVE_PREFIX = tuple(chr(code) + ":" for code in range(ord("a"), ord("z") + 1)) + tuple(
    chr(code) + ":" for code in range(ord("A"), ord("Z") + 1)
)

# 压缩包格式按魔数识别（不信任上传文件名）：
# zip 族（含空包 EOCD/分卷标记）以 "PK" 开头；7z 固定头；RAR4/RAR5 统一 "Rar!"。
_ZIP_MAGIC_PREFIX = b"PK"
_SEVEN_ZIP_MAGIC = b"7z\xbc\xaf\x27\x1c"
_RAR_MAGIC_PREFIX = b"Rar!\x1a\x07"


def detect_archive_format(data: bytes) -> str:
    """按魔数识别压缩包格式，返回 'zip' / '7z' / 'rar'；无法识别返回 'unknown'。"""

    if data[:2] == _ZIP_MAGIC_PREFIX:
        return "zip"
    if data[:6] == _SEVEN_ZIP_MAGIC:
        return "7z"
    if data[:6] == _RAR_MAGIC_PREFIX:
        return "rar"
    return "unknown"


@dataclass
class DiskReleaseItem:
    """磁盘上一个 Release 目录的扫描/导入结果。"""

    module_id: str
    release_name: str
    release_path: str  # 相对用户模块根目录的 posix 路径（与 DB release_path 一致）
    version: str = ""
    status: str = "valid"  # valid / exists_db / invalid
    # 导入动作（终态语义）：marked_ready=新登记并通过兼容性校验；
    # existed=数据库已有同摘要记录；incompatible=ABI 不兼容；failed=登记失败
    action: str = ""
    release_id: Optional[int] = None
    error: str = ""
    manifest: Optional[Dict[str, Any]] = field(default=None, repr=False)
    # 摘要不匹配但经管理员显式授权重封后导入成功（内容按当前字节重新计算摘要）
    resealed: bool = False


@dataclass
class DiskScanReport:
    items: List[DiskReleaseItem] = field(default_factory=list)
    truncated: bool = False  # 目录数超过扫描上限，未全部检查
    # 整体级错误（如导入预算用尽），与单个 Release 的 item.error 区分：
    # 整体错误意味着本次导入未完成，items 只是已完成部分的结果。
    error: Optional[str] = None


def _load_manifest_dict(manifest_path: Path) -> Dict[str, Any]:
    manifest = load_manifest(manifest_path, require_digest=True)
    return manifest.model_dump(mode="json", round_trip=True)


def _is_release_noise(path: Path) -> bool:
    """摘要计算与内容校验共同忽略的字节码缓存和操作系统噪声文件。

    工具缓存目录（.pytest_cache 等）也算噪声：跑过测试的工作目录会留下它们，
    它们不是模块产物，不该让 Release 被判成「夹带杂物」而无法导出/导入。
    """

    return (
        "__pycache__" in path.parts
        or path.suffix.lower() in {".pyc", ".pyo"}
        or path.name in USER_MODULE_RELEASE_NOISE_FILENAMES
        or path.name.startswith(USER_MODULE_RELEASE_APPLEDOUBLE_PREFIX)
        or any(part in USER_MODULE_RELEASE_NOISE_DIRNAMES for part in path.parts)
    )


def validate_release_content(release_dir: Path, manifest: Dict[str, Any]) -> None:
    """校验 Release 目录里确实是对接模块内容，而非夹带杂物（上传导入的第二道防线）。

    校验项：
    - 顶层只能是发布产物的标准布局（白名单），manifest.json/src 必须存在；
    - 任何位置不允许可执行/二进制后缀（.exe/.dll/.sh 等）；
    - manifest.entrypoint 指向的模块文件必须存在（如 src.driver:Driver → src/driver.py）。
    字节码缓存与跨平台噪声按摘要语义一致地跳过。
    每条错误都指明具体文件与期望内容，便于管理员修正压缩包。
    """

    release_dir = Path(release_dir)
    top_entries = [
        entry
        for entry in release_dir.iterdir()
        if not _is_release_noise(entry)
    ]
    unexpected = [entry.name for entry in top_entries if entry.name not in USER_MODULE_IMPORT_ALLOWED_TOP_LEVEL]
    if unexpected:
        names = "、".join(repr(name) for name in unexpected[:5])
        raise ValueError(
            f"压缩包内存在与接口模块无关的内容: {names}"
            f"；Release 顶层只允许: {' / '.join(sorted(USER_MODULE_IMPORT_ALLOWED_TOP_LEVEL))}"
            "。请只打包 Release 目录（modules/<模块>/releases/<版本>/）内的文件，"
            "若把外层文件夹一起打包，请确保压缩包内只有这一个顶层目录"
        )
    src_dir = release_dir / "src"
    if not src_dir.is_dir():
        raise ValueError(
            "压缩包内缺少模块源码目录 src/；"
            "上传的应是 Release 目录的内容（至少包含 manifest.json 与 src/），"
            "而不是项目根目录或模块外层目录"
        )
    if not any(path.is_file() for path in src_dir.rglob("*.py")):
        raise ValueError("压缩包内的 src/ 目录中没有 .py 源码文件，不是有效的模块 Release")
    entrypoint = str(manifest.get("entrypoint") or "")
    module_path = entrypoint.split(":", 1)[0].replace(".", "/") + ".py"
    if not (release_dir / module_path).is_file():
        raise ValueError(
            f"manifest.entrypoint 指向的模块文件不存在: {module_path}"
            "（压缩包内容不完整，请重新从 Release 目录打包）"
        )
    for path in release_dir.rglob("*"):
        if not path.is_file() or _is_release_noise(path):
            continue
        if path.suffix.lower() in USER_MODULE_IMPORT_FORBIDDEN_SUFFIXES:
            raise ValueError(
                f"压缩包内不允许可执行/二进制文件（{path.suffix.lower()}）: "
                f"{path.relative_to(release_dir).as_posix()}；"
                "Release 只应包含 Python 源码、JSON 与文档"
            )


def validate_release_dir(release_dir: Path) -> Dict[str, Any]:
    """校验 Release 目录并返回 manifest 字典。

    校验项：manifest 存在且格式合法（load_manifest，含 code_digest）、
    内容为合规的模块布局（validate_release_content）、
    release_digest_matches 校验规范化摘要，并兼容存量旧格式摘要。
    与发布流程同一套完整性校验，防止复制损坏或篡改的代码被登记。
    """

    release_dir = Path(release_dir)
    manifest_path = resolve_within_root(release_dir, "manifest.json", must_exist=True)
    manifest = _load_manifest_dict(manifest_path)
    validate_release_content(release_dir, manifest)
    if not release_digest_matches(release_dir, manifest["code_digest"]):
        raise ReleaseDigestMismatch(
            "压缩包内容疑似被修改或不完整：文件摘要与 manifest.code_digest 不一致。"
            "换行符/BOM、Windows/Linux 发布的旧格式摘要已自动兼容，仍失败即内容确被改动。"
            "请从发布环境原样重新打包 Release 目录，不要改动、增删或重新保存其中任何文件；"
            "若确认包来源可信，可在导入接口显式传 reseal=true 由管理员按当前字节重新签发摘要"
        )
    return manifest


def _reseal_release_digest(release_root: Path) -> Dict[str, Any]:
    """按当前字节重算 Release 摘要并写回 manifest（管理员显式授权的重新签发）。

    仅在上传导入摘要不匹配且管理员显式授权（reseal=true）时调用：此时包
    已通过布局/入口/后缀等内容校验，但三种摘要变体（规范化/Linux 序旧算法/
    Windows 序旧算法）均对不上 manifest 声明，即内容与任何已知发布形态都
    不对应。重签后安装区、登记摘要与文件内容重新自洽，Runner 运行时四层
    完整性校验全部按新摘要闭环，不降低已安装模块的防护。
    """
    manifest_path = resolve_within_root(release_root, "manifest.json", must_exist=True)
    payload = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        raise ValueError("manifest.json 必须是 JSON 对象")
    original_digest = str(payload.get("code_digest") or "")
    new_digest = compute_release_digest(release_root)
    payload["code_digest"] = new_digest
    atomic_write_json(manifest_path, payload)
    logger.warning(
        "上传导入重封 Release 摘要: module=%s version=%s 原摘要=%s 新摘要=%s"
        "（包内容与原发布摘要不对应，已按管理员授权按当前字节重封）",
        payload.get("module_id"),
        payload.get("version"),
        original_digest or "(空)",
        new_digest,
    )
    return validate_release_dir(release_root)


def _virus_scan_if_enabled(release_dir: Path, deadline: float) -> None:
    """开关开启时对整个 Release 目录做病毒扫描；发现病毒或不可用则抛错。"""

    from services.user_module_virus_scan import scan_release_for_viruses, virus_scan_enabled

    if not virus_scan_enabled():
        return
    scan_release_for_viruses(release_dir, check_deadline=lambda: _check_import_deadline(deadline))


def _scan_release_dir(release_dir: Path, module_root: Path) -> DiskReleaseItem:
    """校验 modules/ 下的单个 Release 目录，返回扫描项（不查库、不写库）。"""

    relative = release_dir.relative_to(module_root).as_posix()
    module_id = release_dir.parent.parent.name
    item = DiskReleaseItem(
        module_id=module_id,
        release_name=release_dir.name,
        release_path=relative,
    )
    try:
        manifest = validate_release_dir(release_dir)
        if manifest["module_id"] != module_id:
            raise ValueError(
                f"manifest.module_id({manifest['module_id']}) 与目录名({module_id}) 不一致"
            )
        item.version = str(manifest["version"])
        item.manifest = manifest
    except Exception as exc:  # noqa: BLE001 - 单个目录损坏不应中断整盘扫描
        item.status = "invalid"
        item.error = str(exc)[:1000]
    return item


def scan_disk_releases(
    module_id: Optional[str] = None, *, deadline: Optional[float] = None,
) -> DiskScanReport:
    """扫描用户模块根目录下的 Release 目录（只读）。

    module_id 为空时扫描全部模块目录。损坏/不一致的目录标记 invalid 并附原因。
    """

    module_root = get_user_module_root()
    modules_dir = resolve_within_root(module_root, "modules", must_exist=False)
    report = DiskScanReport()
    if not modules_dir.is_dir():
        return report

    module_dirs = sorted(
        (entry for entry in modules_dir.iterdir() if entry.is_dir() and not entry.name.startswith(".")),
        key=lambda entry: entry.name,
    )
    if module_id:
        module_dirs = [entry for entry in module_dirs if entry.name == module_id]
    scanned = 0
    for module_dir in module_dirs:
        _check_import_deadline(deadline)
        releases_dir = module_dir / "releases"
        if not releases_dir.is_dir():
            continue
        release_dirs = sorted(
            (
                entry
                for entry in releases_dir.iterdir()
                if entry.is_dir() and not entry.name.startswith(".")
            ),
            key=lambda entry: entry.name,
        )
        for release_dir in release_dirs:
            _check_import_deadline(deadline)
            if scanned >= USER_MODULE_IMPORT_MAX_SCAN_ENTRIES:
                report.truncated = True
                logger.warning(
                    "Release 目录超过扫描上限 %d，剩余目录未检查",
                    USER_MODULE_IMPORT_MAX_SCAN_ENTRIES,
                )
                return report
            scanned += 1
            report.items.append(_scan_release_dir(release_dir, module_root))
    return report


def _find_db_release_id(module_id: str, code_digest: str) -> Optional[int]:
    from model.user_modules import UserModulesModel

    for release in UserModulesModel.list_releases(module_id):
        if release.code_digest == code_digest:
            return release.id
    return None


def _register_manifest(item: DiskReleaseItem, manifest: Dict[str, Any], abi: Dict[str, Any]) -> None:
    """登记 Release 并做兼容性校验（幂等），结果写入 item 各字段。"""

    from module_runtime.compatibility import compatibility_errors

    from model.user_modules import UserModulesModel

    release_id = _find_db_release_id(item.module_id, manifest["code_digest"])
    if release_id is not None:
        item.release_id = release_id
        item.status = "exists_db"
        item.action = "existed"
        return
    release_id = UserModulesModel.register_release(manifest, item.release_path)
    item.release_id = release_id
    # 导入等价于管理员显式重建模块：软删除的模块恢复为 disabled，
    # 重新出现在接口模块列表（enabled 仍为 0，是否启用由管理员决定）。
    UserModulesModel.revive_deleted(item.module_id)
    # 复用已校验的 manifest 字典，避免二次解析磁盘文件
    errors = compatibility_errors(ModuleManifest.model_validate(manifest), abi)
    if errors:
        UserModulesModel.mark_release_incompatible(release_id, "; ".join(errors))
        item.action = "incompatible"
        item.error = "; ".join(errors)[:1000]
        return
    if UserModulesModel.mark_release_ready(release_id) != 1:
        raise RuntimeError("Release 状态已变化，无法标记为 ready")
    item.action = "marked_ready"


def import_disk_releases(module_id: Optional[str] = None) -> DiskScanReport:
    """把磁盘上校验通过的 Release 登记进数据库（幂等）。

    返回与 scan_disk_releases 相同结构的报告，附带每个 Release 的导入动作。
    已登记且摘要一致的 Release 直接复用（action=existed），不会重复建行。
    """

    from module_runtime.compatibility import load_core_abi

    deadline = monotonic() + USER_MODULE_IMPORT_TIMEOUT_SECONDS
    # 扫描阶段同样受预算约束；超时转成结构化报告（truncated）而不是异常冒泡，
    # 免得 API 层把它当成「后台仍在处理」的外层超时。
    try:
        report = scan_disk_releases(module_id, deadline=deadline)
        _check_import_deadline(deadline)
    except _ImportDeadlineExceeded as exc:
        logger.warning("磁盘导入预算用尽: %s", exc)
        return DiskScanReport(
            items=[],
            truncated=True,
            error=str(exc),
        )
    abi = load_core_abi()
    module_root = get_user_module_root()
    for index, item in enumerate(report.items):
        if item.status != "valid":
            continue
        manifest = item.manifest or {}
        try:
            _check_import_deadline(deadline)
            release_dir = resolve_within_root(module_root, *item.release_path.split("/"), must_exist=True)
            _virus_scan_if_enabled(release_dir, deadline)
            _check_import_deadline(deadline)
            _register_manifest(item, manifest, abi)
        except Exception as exc:  # noqa: BLE001 - 单个失败不应阻断其余 Release
            logger.exception("导入 Release 失败: %s/%s", item.module_id, item.release_name)
            item.status = "invalid"
            item.action = "failed"
            item.error = str(exc)[:1000]
            if isinstance(exc, _ImportDeadlineExceeded):
                del report.items[index + 1:]
                report.truncated = True
                break
    return report


def _safe_archive_parts(raw_name: str) -> Optional[List[str]]:
    """把 zip 条目名解析为安全的路径片段；噪声条目返回 None，非法路径抛错。

    - 统一按 posix 处理（zip 内允许反斜杠写法），路径片段归一化为 NFC；
    - 跳过 __MACOSX 目录，其他噪声原样落盘以兼容旧格式摘要；
    - 拒绝绝对路径、盘符（C: 等）与 .. 穿越（resolve_within_root 兜底）。
    """

    normalized = raw_name.replace("\\", "/")
    if normalized.startswith("/") or normalized.startswith(_WINDOWS_DRIVE_PREFIX):
        raise ValueError(f"压缩包包含非法的绝对路径: {raw_name!r}")
    parts = [
        unicodedata.normalize("NFC", part)
        for part in normalized.split("/")
        if part not in ("", ".")
    ]
    if not parts:
        return None
    if parts[0] == "__MACOSX":
        return None
    return parts


def extract_upload_archive(data: bytes, filename: str = "") -> Path:
    """解压上传的压缩包（zip/7z/rar，按魔数识别）到临时目录，返回解压目录。

    调用方负责删除临时目录。安全限制（常量见 config/constant.py）：压缩包体积、
    条目数、单文件体积、总解压体积；拒绝软链接条目与路径穿越。
    """

    if len(data) > USER_MODULE_IMPORT_MAX_UPLOAD_BYTES:
        raise ValueError(
            f"压缩包超过大小限制 {USER_MODULE_IMPORT_MAX_UPLOAD_BYTES // (1024 * 1024)}MB"
            f"（当前文件 {len(data) // (1024 * 1024)}MB，请精简 Release 内容或拆分上传）"
        )
    archive_format = detect_archive_format(data)
    if archive_format == "unknown":
        label = filename or "上传文件"
        raise ValueError(
            f"{label} 不是可识别的压缩包（文件头既不是 zip 也不是 7z/rar 格式）；"
            "仅支持 zip / 7z / rar，请把 Release 目录内容重新压缩后再上传"
        )
    if archive_format == "zip":
        return _extract_zip(data)
    if archive_format == "7z":
        return _extract_7z(data)
    return _extract_rar(data)


def _new_temp_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="um-import-"))


def _precheck_archive_entries(entries) -> None:
    """7z/rar 解压前的条目级校验（路径安全、软链接、数量与体积上限）。

    entries: 可迭代的 (name, is_dir, size, is_link) 元组。
    size 对目录条目可能为 None（部分 7z 文件的文件夹条目没有体积字段），按 0 处理。
    """

    total_bytes = 0
    file_count = 0
    for name, is_dir, size, is_link in entries:
        if is_dir:
            continue
        parts = _safe_archive_parts(name)  # 噪声条目返回 None，非法路径抛错
        if parts is None:
            continue
        if is_link:
            raise ValueError(f"压缩包不允许软链接条目: {name!r}")
        size = int(size or 0)
        if size > USER_MODULE_IMPORT_MAX_FILE_BYTES:
            raise ValueError(f"压缩包内单文件超过大小限制: {name!r}")
        file_count += 1
        total_bytes += size
        if file_count > USER_MODULE_IMPORT_MAX_FILES:
            raise ValueError(f"压缩包内文件数量超过限制 {USER_MODULE_IMPORT_MAX_FILES}")
        if total_bytes > USER_MODULE_IMPORT_MAX_TOTAL_UNCOMPRESSED_BYTES:
            raise ValueError("压缩包解压后总体积超过限制")


def _verify_extracted_tree(root: Path) -> None:
    """整包解压后的落地校验：任何软链接或越界解析结果都拒绝。"""

    root = Path(root).resolve(strict=False)
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"压缩包不允许软链接条目: {path.name!r}")
        resolved = path.resolve(strict=False)
        try:
            resolved.relative_to(root)
        except ValueError as exc:
            raise ValueError(f"压缩包包含越界路径: {path.name!r}") from exc


def _normalize_extracted_tree(root: Path) -> None:
    """统一 7z/RAR extractall 落盘内容的 NFC 路径与噪声清理语义。"""

    root = Path(root).resolve(strict=True)
    files = [path for path in root.rglob("*") if path.is_file()]
    for path in files:
        relative = path.relative_to(root).as_posix()
        parts = _safe_archive_parts(relative)
        if parts is None:
            path.unlink()
            continue
        target = resolve_within_root(root, *parts, must_exist=False)
        if path == target:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            if path.samefile(target):
                continue
            raise ValueError(f"压缩包包含 NFC 规范化后重名的文件: {relative!r}")
        path.rename(target)
    directories = sorted(
        (path for path in root.rglob("*") if path.is_dir()),
        key=lambda path: len(path.parts),
        reverse=True,
    )
    for path in directories:
        try:
            path.rmdir()
        except OSError:
            pass


def _extract_zip(data: bytes) -> Path:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError("上传文件不是有效的 zip 压缩包（文件可能已损坏，或扩展名与实际格式不符）") from exc

    temp_dir = _new_temp_dir()
    total_bytes = 0
    file_count = 0
    try:
        for info in archive.infolist():
            if info.is_dir():
                continue
            parts = _safe_archive_parts(info.filename)
            if parts is None:
                continue
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError(f"压缩包不允许软链接条目: {info.filename!r}")
            if info.file_size > USER_MODULE_IMPORT_MAX_FILE_BYTES:
                raise ValueError(f"压缩包内单文件超过大小限制: {info.filename!r}")
            file_count += 1
            total_bytes += info.file_size
            if file_count > USER_MODULE_IMPORT_MAX_FILES:
                raise ValueError(f"压缩包内文件数量超过限制 {USER_MODULE_IMPORT_MAX_FILES}")
            if total_bytes > USER_MODULE_IMPORT_MAX_TOTAL_UNCOMPRESSED_BYTES:
                raise ValueError("压缩包解压后总体积超过限制")
            target = resolve_within_root(temp_dir, *parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, open(target, "wb") as destination:
                shutil.copyfileobj(source, destination, 256 * 1024)
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    finally:
        archive.close()
    return temp_dir


def _friendly_7z_archive_error(exc: Exception) -> ValueError:
    """把 py7zr 的底层异常翻译成可操作的错误提示。"""

    import py7zr

    if isinstance(exc, py7zr.exceptions.PasswordRequired):
        return ValueError("7z 压缩包使用了密码或加密文件头，无法导入；请去掉密码/加密后重新打包")
    if isinstance(exc, py7zr.exceptions.UnsupportedCompressionMethodError):
        return ValueError(
            "7z 压缩包使用了服务器不支持的压缩算法"
            f"（{exc}）；请用 7-Zip 默认的 LZMA2 压缩等级重新打包"
        )
    if isinstance(exc, py7zr.exceptions.DecompressionBombError):
        return ValueError("7z 压缩包解压体积异常（疑似压缩炸弹），已拒绝导入")
    return ValueError(f"7z 压缩包解压失败: {exc}")


def _extract_7z(data: bytes) -> Path:
    try:
        import py7zr
    except ImportError as exc:  # pragma: no cover - 依赖缺失属部署问题
        raise ValueError("服务器未安装 py7zr 组件，无法解压 7z 压缩包") from exc
    try:
        archive = py7zr.SevenZipFile(io.BytesIO(data))
    except py7zr.Bad7zFile as exc:
        raise ValueError("上传文件不是有效的 7z 压缩包（文件可能已损坏，或扩展名与实际格式不符）") from exc

    temp_dir = _new_temp_dir()
    try:
        try:
            # 目录条目的 uncompressed 在部分 7z 文件里是 None，且旧版 py7zr 无 is_symlink 字段
            entries = [
                (
                    info.filename,
                    bool(info.is_directory),
                    info.uncompressed,
                    bool(getattr(info, "is_symlink", False)),
                )
                for info in archive.list()
            ]
        except (py7zr.exceptions.ArchiveError, py7zr.exceptions.PasswordRequired) as exc:
            raise _friendly_7z_archive_error(exc) from exc
        _precheck_archive_entries(entries)
        archive.extractall(path=temp_dir)
    except ValueError:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    except (py7zr.exceptions.ArchiveError, py7zr.exceptions.PasswordRequired) as exc:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise _friendly_7z_archive_error(exc) from exc
    except Exception as exc:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise ValueError(f"7z 压缩包解压失败: {exc}") from exc
    finally:
        archive.close()
    try:
        _verify_extracted_tree(temp_dir)
        _normalize_extracted_tree(temp_dir)
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    return temp_dir


def _extract_rar(data: bytes) -> Path:
    try:
        import rarfile
    except ImportError as exc:  # pragma: no cover - 依赖缺失属部署问题
        raise ValueError("服务器未安装 rarfile 组件，无法解压 rar 压缩包") from exc
    try:
        archive = rarfile.RarFile(io.BytesIO(data))
    except rarfile.Error as exc:
        raise ValueError(f"上传文件不是有效的 rar 压缩包（文件可能已损坏，或扩展名与实际格式不符）: {exc}") from exc

    temp_dir = _new_temp_dir()
    try:
        entries = [
            (info.filename, info.isdir(), info.file_size, False)
            for info in archive.infolist()
        ]
        _precheck_archive_entries(entries)
        # RAR 是专有格式：rarfile 负责解析，实际解压需要系统安装
        # unrar / 7z / bsdtar 之一（linux/macos 常用 unrar，windows 常用 7z）。
        archive.extractall(temp_dir)
    except ValueError:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    except rarfile.RarCannotExec:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise ValueError(
            "服务器未安装 RAR 解压组件（unrar 或 7z），请将压缩包转换为 zip/7z 后上传"
        )
    except rarfile.PasswordRequired:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise ValueError("rar 压缩包使用了密码，无法导入；请去掉密码后重新打包")
    except rarfile.Error as exc:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise ValueError(f"rar 压缩包解压失败: {exc}") from exc
    finally:
        archive.close()
    try:
        _verify_extracted_tree(temp_dir)
        _normalize_extracted_tree(temp_dir)
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    return temp_dir


def _locate_release_root(extract_dir: Path) -> Path:
    """定位解压目录中的 Release 根：根级 manifest.json，或沿唯一内层目录向下找。

    兼容常见打包习惯：打包 Release 目录本身（单顶层目录）、从项目目录打包导致
    多层前缀（modules/<模块>/releases/<版本>/）。只允许"每层都是唯一目录"的
    链式下钻（上限 5 层），避免在含糊的目录结构里瞎猜。
    """

    current = Path(extract_dir)
    for _ in range(8):
        if (current / "manifest.json").is_file():
            return current
        subdirs = [entry for entry in current.iterdir() if entry.is_dir()]
        if len(subdirs) != 1:
            break
        current = subdirs[0]
    found = sorted(entry.name for entry in extract_dir.iterdir())[:8]
    raise ValueError(
        "压缩包中找不到 manifest.json，无法确认这是接口模块的 Release"
        f"（解压后顶层内容: {'、'.join(found) or '空'}）；"
        "请打包 modules/<模块>/releases/<版本>/ 目录内的文件，"
        "若打包了外层目录，请确保从该目录到 Release 之间没有分叉"
    )


def _copy_release_to_module_root(source: Path, manifest: Dict[str, Any]) -> DiskReleaseItem:
    """把校验通过的 Release 复制到标准位置并返回填充好的扫描项（不登记）。"""

    # module_root 必须解析后使用：Windows 上 Temp/用户目录可能是 junction，
    # 解析前后路径文本不同会导致 relative_to 误判越界
    module_root = Path(get_user_module_root()).resolve(strict=False)
    module_id = str(manifest["module_id"])
    digest = str(manifest["code_digest"])
    release_name = f"{manifest['version']}-{digest.split(':', 1)[1][:16]}"
    target = resolve_within_root(
        module_root, "modules", module_id, "releases", release_name, must_exist=False
    )
    if target.exists():
        if not release_digest_matches(target, digest):
            raise ValueError(f"已存在同名但内容不同的 Release 目录: {release_name}")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, target)
        if not release_digest_matches(target, digest):
            shutil.rmtree(target, ignore_errors=True)
            raise ValueError("复制后的 Release 摘要不一致，已回滚复制")
    return DiskReleaseItem(
        module_id=module_id,
        release_name=release_name,
        release_path=target.relative_to(module_root).as_posix(),
        version=str(manifest["version"]),
        manifest=manifest,
    )


def import_uploaded_archive(
    data: bytes, filename: str = "", *, allow_reseal: bool = False
) -> DiskScanReport:
    """导入上传的 Release 压缩包：解压 → 校验 → 复制到标准位置 → 登记（幂等）。

    filename 仅用于错误提示（原始上传文件名）。先复制后登记：DB 中的
    release_path 指向标准位置，Runner 按它加载代码；已存在同摘要目录时
    复制步骤天然复用，文件丢失时会顺带恢复。

    allow_reseal=True 时，摘要校验失败的包在管理员显式授权下按当前字节
    重封摘要后继续导入（见 _reseal_release_digest）；其余校验一视同仁。
    """

    from module_runtime.compatibility import load_core_abi

    item = DiskReleaseItem(
        module_id="",
        release_name=Path(filename).name or "uploaded.zip",
        release_path="",
    )
    extract_dir: Optional[Path] = None
    resealed = False
    deadline = monotonic() + USER_MODULE_IMPORT_TIMEOUT_SECONDS
    try:
        extract_dir = extract_upload_archive(data, filename)
        _check_import_deadline(deadline)
        release_root = _locate_release_root(extract_dir)
        try:
            manifest = validate_release_dir(release_root)
        except ReleaseDigestMismatch:
            if not allow_reseal:
                raise
            _check_import_deadline(deadline)
            manifest = _reseal_release_digest(release_root)
            resealed = True
        item.module_id = str(manifest["module_id"])
        item.version = str(manifest["version"])
        item.manifest = manifest
        # 复制进模块区之前完成病毒扫描，带毒内容不会落进标准目录
        _check_import_deadline(deadline)
        _virus_scan_if_enabled(release_root, deadline)
        abi = load_core_abi()
        # 写入开始后等待本次发布结束，确保响应和实际导入结果一致。
        _check_import_deadline(deadline)
        item = _copy_release_to_module_root(release_root, manifest)
        # 复制会换新 item，重封标记回写，供 API 层在响应中透出
        item.resealed = resealed
        _register_manifest(item, manifest, abi)
    except Exception as exc:  # noqa: BLE001 - 统一转为结构化结果，交由 API 层呈现
        logger.exception("上传导入 Release 失败")
        item.status = "invalid"
        item.action = "failed"
        item.error = str(exc)[:1000]
    finally:
        if extract_dir is not None:
            shutil.rmtree(extract_dir, ignore_errors=True)
    return DiskScanReport(items=[item])


def newest_ready_release_id(module_id: str) -> Optional[int]:
    """返回该模块最新一个可激活（ready/active/draining）的 Release id。"""

    from model.user_modules import UserModulesModel

    releasable = {"ready", "active", "draining"}
    candidates = [
        release
        for release in UserModulesModel.list_releases(module_id)
        if release.status in releasable
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda release: (release.create_at or "", release.id), reverse=True)
    return candidates[0].id


__all__ = [
    "DiskReleaseItem",
    "DiskScanReport",
    "ReleaseDigestMismatch",
    "scan_disk_releases",
    "import_disk_releases",
    "validate_release_dir",
    "validate_release_content",
    "extract_upload_archive",
    "import_uploaded_archive",
    "newest_ready_release_id",
]
