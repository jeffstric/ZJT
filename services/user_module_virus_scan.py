"""用户模块上传导入的病毒扫描（ClamAV clamd INSTREAM 协议）。

为什么自研最小客户端而不是依赖第三方库：clamd 的 INSTREAM 协议只有
十几字节握手 + 4 字节大端分块，第三方封装（clamd 等）多年未维护，
引入的依赖价值远低于维护成本。

开关（fail-closed 语义）：
- 默认关闭（import_virus_scan=False），不做扫描；
- 管理员显式开启后，clamd 不可达、协议错误或发现病毒都会导致导入失败，
  绝不"扫不了就当干净"放行；
- 环境变量优先于 unified_config：ZJT_USER_MODULE_IMPORT_VIRUS_SCAN /
  ZJT_USER_MODULE_IMPORT_CLAMD_HOST / ZJT_USER_MODULE_IMPORT_CLAMD_PORT。
"""

from __future__ import annotations

import logging
import os
import socket
import struct
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Tuple

from config.unified_config import USER_MODULE_RUNTIME_CONFIG

logger = logging.getLogger(__name__)

_CHUNK_SIZE = 64 * 1024

_ENV_ENABLED = "ZJT_USER_MODULE_IMPORT_VIRUS_SCAN"
_ENV_HOST = "ZJT_USER_MODULE_IMPORT_CLAMD_HOST"
_ENV_PORT = "ZJT_USER_MODULE_IMPORT_CLAMD_PORT"


class VirusScanError(RuntimeError):
    """病毒扫描失败（服务不可用/协议错误）或发现病毒，导入必须中止。"""


def virus_scan_enabled() -> bool:
    override = os.environ.get(_ENV_ENABLED, "").strip().lower()
    if override in {"1", "true", "yes", "on"}:
        return True
    if override in {"0", "false", "no", "off"}:
        return False
    return bool(USER_MODULE_RUNTIME_CONFIG.import_virus_scan)


def _clamd_target() -> Tuple[str, int]:
    host = os.environ.get(_ENV_HOST, "").strip() or USER_MODULE_RUNTIME_CONFIG.import_clamd_host
    port_raw = os.environ.get(_ENV_PORT, "").strip()
    port = int(port_raw) if port_raw.isdigit() else int(USER_MODULE_RUNTIME_CONFIG.import_clamd_port)
    return host, port


def _instream_scan(
    connection: socket.socket, path: Path, check_deadline: Optional[Callable[[], None]],
) -> str:
    """对单个文件执行 INSTREAM 扫描，返回 clamd 响应行（不含换行）。"""

    connection.sendall(b"zINSTREAM\0")
    with open(path, "rb") as file_obj:
        while True:
            chunk = file_obj.read(_CHUNK_SIZE)
            if not chunk:
                break
            if check_deadline is not None:
                check_deadline()
            connection.sendall(struct.pack(">I", len(chunk)) + chunk)
    connection.sendall(struct.pack(">I", 0))
    response = bytearray()
    while not response.endswith((b"\0", b"\n")):
        if check_deadline is not None:
            check_deadline()
        part = connection.recv(4096)
        if not part:
            break
        response.extend(part)
    return response.rstrip(b"\0").decode("utf-8", errors="replace").strip()


def scan_files_for_viruses(
    paths: Iterable[Path],
    _connect: Optional[Callable[..., socket.socket]] = None,
    *,
    check_deadline: Optional[Callable[[], None]] = None,
) -> None:
    """扫描一组文件；发现病毒或扫描不可用时抛 VirusScanError。"""

    host, port = _clamd_target()
    timeout = float(USER_MODULE_RUNTIME_CONFIG.import_clamd_timeout_seconds)
    connect = _connect or socket.create_connection
    infected: List[str] = []
    for path in map(Path, paths):
        if check_deadline is not None:
            check_deadline()
        if not path.is_file():
            continue
        # 非 IDSESSION 的 INSTREAM 完成后，clamd 会关闭连接。
        try:
            connection = connect((host, port), timeout=timeout)
        except OSError as exc:
            raise VirusScanError(
                f"病毒扫描服务不可用（clamd {host}:{port} 连接失败: {exc}）；"
                "请检查 ClamAV 服务或关闭病毒扫描开关"
            ) from exc
        try:
            response = _instream_scan(connection, path, check_deadline)
        except OSError:
            raise
        except Exception as exc:  # noqa: BLE001 - 协议层未知错误统一转为扫描失败
            raise VirusScanError(f"病毒扫描执行失败: {exc}") from exc
        finally:
            try:
                connection.close()
            except OSError:
                pass
        if response.endswith(" OK"):
            continue
        if " FOUND" in response:
            infected.append(f"{path.name}（{response}）")
            continue
        raise VirusScanError(f"病毒扫描服务返回异常响应: {response!r}")
    if infected:
        raise VirusScanError("发现病毒，导入已中止: " + "; ".join(infected[:20]))


def scan_release_for_viruses(
    release_dir: Path, *, check_deadline: Optional[Callable[[], None]] = None,
) -> None:
    """扫描 Release 目录下的全部文件（不含目录与符号链接）。"""

    release_dir = Path(release_dir)
    scan_files_for_viruses(
        (path for path in release_dir.rglob("*") if not path.is_symlink()),
        check_deadline=check_deadline,
    )


__all__ = [
    "VirusScanError",
    "virus_scan_enabled",
    "scan_files_for_viruses",
    "scan_release_for_viruses",
]
