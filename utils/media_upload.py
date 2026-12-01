"""
上传媒体文件安全校验模块

防两类攻击（安全审计 P0）：
1. 存储型 XSS：/upload/ 由 StaticFiles 直接对外提供，若放任 .html/.svg
   落盘，会以 text/html 同域返回。本模块用扩展名白名单 + 头部魔数校验
   双重拦截（Content-Type 由客户端任意伪造，不作为可信依据）。
2. 资源滥用：分块读取累计字节数，超上限立即中断并清理半成品文件，
   避免 GB 级上传打满内存/磁盘并触发 CDN 成本。

所有接收用户上传媒体文件的端点（server.py 的 _save_user_asset /
_save_uploaded_image / image-to-video upload-media 等）统一走本模块。
本模块为纯同步实现，供 asyncio.to_thread 在工作线程调用，不阻塞事件循环。

tif/tiff 仅作为上传入口格式放行：浏览器 <img> 不解码 TIFF、CDN/proxy 的
MIME 表也不含 tif，落盘后必须经 convert_tiff_file_to_png 归一化为 PNG，
/upload/ 目录不得残留 .tif 文件。

jfif 内容即标准 JPEG（同一文件格式的正式名称，魔数同为 FF D8 FF），仅作
上传入口格式放行：落盘后由 normalize_jfif_file_to_jpg 无损重命名为 .jpg
（不转码，避免重编码画质损失），/upload/ 目录不得残留 .jfif 文件。
各落盘点统一调用 normalize_uploaded_image_file 完成上述归一化。
"""
import os
from typing import Optional

from PIL import Image

from config.constant import MediaUploadSafetyConstants

import logging

logger = logging.getLogger(__name__)


class UploadValidationError(ValueError):
    """上传文件校验失败（扩展名不在白名单 / 魔数不匹配 / 超大小上限）。

    端点层捕获后映射为 HTTP 400，message 面向用户可直接透出。
    """


# 扩展名 -> 头部魔数校验函数（入参为文件前 MAGIC_SCAN_BYTES 字节）。
# RIFF/ftyp 容器（webp/wav/avi/mp4/mov/m4a）的品牌标识在偏移 8/4 处；
# mp3 允许 ID3 头或 MPEG 帧同步（0xFFEx）两种开头。
_MAGIC_CHECKS = {
    '.jpg':  lambda b: b[:3] == b'\xff\xd8\xff',
    '.jpeg': lambda b: b[:3] == b'\xff\xd8\xff',
    '.jfif': lambda b: b[:3] == b'\xff\xd8\xff',
    '.png':  lambda b: b[:8] == b'\x89PNG\r\n\x1a\n',
    '.gif':  lambda b: b[:6] in (b'GIF87a', b'GIF89a'),
    '.webp': lambda b: len(b) >= 12 and b[:4] == b'RIFF' and b[8:12] == b'WEBP',
    '.bmp':  lambda b: b[:2] == b'BM',
    # TIFF 头：II*\x00（小端）或 MM\x00*（大端）
    '.tif':  lambda b: b[:4] in (b'II*\x00', b'MM\x00*'),
    '.tiff': lambda b: b[:4] in (b'II*\x00', b'MM\x00*'),
    '.mp4':  lambda b: len(b) >= 8 and b[4:8] == b'ftyp',
    '.mov':  lambda b: len(b) >= 8 and b[4:8] == b'ftyp',
    '.m4a':  lambda b: len(b) >= 8 and b[4:8] == b'ftyp',
    '.webm': lambda b: b[:4] == b'\x1a\x45\xdf\xa3',
    '.mkv':  lambda b: b[:4] == b'\x1a\x45\xdf\xa3',
    '.avi':  lambda b: len(b) >= 12 and b[:4] == b'RIFF' and b[8:12] == b'AVI ',
    '.mp3':  lambda b: b[:3] == b'ID3' or (len(b) >= 2 and b[0] == 0xFF and (b[1] & 0xE0) == 0xE0),
    '.aac':  lambda b: len(b) >= 2 and b[0] == 0xFF and b[1] in (0xF1, 0xF9),
    '.wav':  lambda b: len(b) >= 12 and b[:4] == b'RIFF' and b[8:12] == b'WAVE',
    '.ogg':  lambda b: b[:4] == b'OggS',
    '.flac': lambda b: b[:4] == b'fLaC',
}

# 白名单全集（与 _MAGIC_CHECKS 的键保持一致）
_ALLOWED_EXTS = (
    MediaUploadSafetyConstants.IMAGE_EXTS
    + MediaUploadSafetyConstants.VIDEO_EXTS
    + MediaUploadSafetyConstants.AUDIO_EXTS
)


def resolve_media_extension(filename: Optional[str]) -> str:
    """解析上传文件名的扩展名并做白名单校验。

    Args:
        filename: 客户端上报的原始文件名（可能为 None）

    Returns:
        规范化的小写扩展名（含点号，如 ".png"）

    Raises:
        UploadValidationError: 扩展名缺失、不在白名单或命中显式拒绝清单
    """
    ext = os.path.splitext(filename or "")[1].lower()
    if not ext:
        raise UploadValidationError("无法识别文件类型：文件名缺少扩展名")
    if ext in MediaUploadSafetyConstants.BLOCKED_EXTS:
        raise UploadValidationError(f"不允许上传 {ext} 文件（可执行/可渲染文档存在安全风险）")
    if ext not in _ALLOWED_EXTS:
        raise UploadValidationError(
            "不支持的文件格式，仅支持图片（jpg/png/webp/gif/bmp/tif/tiff/jfif）、"
            "视频（mp4/mov/webm/avi/mkv）、音频（mp3/wav/m4a/aac/ogg/flac）"
        )
    return ext


def max_upload_size_for_ext(ext: str) -> int:
    """按扩展名所属媒体类别返回大小上限（字节）。"""
    if ext in MediaUploadSafetyConstants.IMAGE_EXTS:
        return MediaUploadSafetyConstants.MAX_IMAGE_SIZE
    if ext in MediaUploadSafetyConstants.VIDEO_EXTS:
        return MediaUploadSafetyConstants.MAX_VIDEO_SIZE
    return MediaUploadSafetyConstants.MAX_AUDIO_SIZE


def check_media_magic(ext: str, head: bytes) -> bool:
    """校验文件头部魔数是否与扩展名相符（供已持有文件内容的调用方复用）。

    Args:
        ext: 已通过 resolve_media_extension 白名单校验的扩展名（含点号）
        head: 文件前 MAGIC_SCAN_BYTES 字节

    Returns:
        魔数匹配返回 True；扩展名无对应魔数表或校验失败返回 False
    """
    check = _MAGIC_CHECKS.get(ext)
    return check is not None and check(head)


# 同一底层格式的扩展名归一化目标（嗅探结果按"规范扩展名"输出）
_MAGIC_CANONICAL_EXTS = {
    ".jpeg": ".jpg",
    ".jfif": ".jpg",
    ".tiff": ".tif",
}

# 嗅探优先顺序：mp4/mov/m4a 共用 ftyp 魔数、webm/mkv 共用 EBML 魔数，
# 声明扩展名未通过校验时才按此顺序取第一个命中的规范扩展名。
_MAGIC_SNIFF_ORDER = (
    ".jpg", ".png", ".gif", ".webp", ".bmp", ".tif",
    ".mp4", ".mov", ".m4a", ".webm", ".mkv", ".avi",
    ".mp3", ".aac", ".wav", ".ogg", ".flac",
)


def sniff_media_extension(head: bytes) -> Optional[str]:
    """按文件头魔数嗅探真实媒体扩展名（无法识别返回 None）。

    用于上传端点"能传上来但提交时魔数校验炸"的口径对齐：浏览器/
    客户端给的文件名扩展名可能与真实内容不符（如 JPEG 存成 .png），
    此时按内容纠正扩展名而不是让下游静默失败。
    """
    if not head:
        return None
    for ext in _MAGIC_SNIFF_ORDER:
        check = _MAGIC_CHECKS.get(ext)
        if check is not None and check(head):
            return ext
    return None


def resolve_upload_extension(
    declared_ext: str,
    head: bytes,
    allowed_exts=None,
) -> str:
    """校验声明扩展名与文件内容是否一致，不一致时按内容自动纠正。

    上传端点统一入口（/upload-agent-image / -video / -audio）：
    - 声明扩展名魔数校验通过 → 原样返回（保留 .jpeg/.jfif 等声明）；
    - 不通过但内容可嗅探且嗅探结果在允许集合内 → 返回纠正后的扩展名；
    - 无法纠正 → 抛 UploadValidationError（端点映射为 400 可读文案）。

    Args:
        declared_ext: 客户端文件名扩展名（含点号，可为空）
        head: 文件前 MAGIC_SCAN_BYTES 字节
        allowed_exts: 该端点允许的扩展名集合；None 表示模块全量白名单

    Returns:
        最终落盘应使用的扩展名（含点号）
    """
    ext = (declared_ext or "").lower()
    allowed = set(allowed_exts) if allowed_exts else set(_ALLOWED_EXTS)
    # 声明扩展名本身合法且魔数匹配：保留声明（.jpeg 等由调用方决定是否归一化）
    if ext and check_media_magic(ext, head):
        return ext
    # .jfif/.tiff 等按规范扩展名校验魔数（内容相同）
    canonical = _MAGIC_CANONICAL_EXTS.get(ext, ext)
    if ext and check_media_magic(canonical, head):
        return ext if ext in allowed else canonical
    sniffed = sniff_media_extension(head)
    if sniffed and sniffed in allowed:
        logger.warning(
            f"上传文件扩展名与内容不符，已按实际格式纠正: {ext or '(无扩展名)'} -> {sniffed}"
        )
        return sniffed
    raise UploadValidationError(
        f"文件内容与 {ext or '未知'} 格式不符（魔数校验失败），"
        "请重新导出后再上传"
    )


def save_upload_chunked(upload_file, file_path: str, ext: str) -> int:
    """分块读取上传文件写盘，带魔数校验与大小上限。

    Args:
        upload_file: starlette UploadFile（本函数读取其同步 .file 句柄，
            须在工作线程中调用）
        file_path: 目标落盘路径
        ext: 已通过白名单校验的扩展名（含点号）

    Returns:
        实际写入的字节数

    Raises:
        UploadValidationError: 魔数不匹配或超过大小上限（此时半成品文件已被清理）
    """
    max_size_bytes = max_upload_size_for_ext(ext)
    head = upload_file.file.read(MediaUploadSafetyConstants.MAGIC_SCAN_BYTES)

    check = _MAGIC_CHECKS.get(ext)
    if check is None or not check(head):
        raise UploadValidationError(
            f"文件内容与 {ext} 格式不符（魔数校验失败），请勿伪造文件扩展名"
        )

    total = 0
    try:
        with open(file_path, "wb") as f:
            f.write(head)
            total = len(head)
            while True:
                chunk = upload_file.file.read(MediaUploadSafetyConstants.CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_size_bytes:
                    limit_mb = max_size_bytes // (1024 * 1024)
                    raise UploadValidationError(f"文件大小超过限制（{limit_mb}MB）")
                f.write(chunk)
    except Exception:
        # 校验失败/写盘异常时清理半成品，避免无效文件残留并被对外服务
        try:
            if os.path.exists(file_path):
                os.remove(file_path)
        except OSError:
            logger.warning(f"清理超限上传半成品失败: {file_path}")
        raise
    return total


def convert_tiff_file_to_png(file_path: str) -> str:
    """把已落盘的 TIFF 文件转码为 PNG 并删除原文件，返回新文件路径。

    浏览器 <img> 不解码 TIFF、CDN 扩展名表与 proxy MIME 映射也不含 tif，
    因此 tif/tiff 只允许作为上传入口格式，落盘后必须归一化为 PNG，
    /upload/ 目录不得残留 .tif 文件。

    转码规则：多帧 TIFF 取第一帧；CMYK/16bit 等模式降为 8bit RGB/RGBA。
    与本模块其余函数一致为纯同步实现，供 asyncio.to_thread 在工作线程调用。

    Raises:
        UploadValidationError: 文件解码失败或像素规模超出 PIL 安全上限，
            此时原 tif 与转码半成品均已被清理
    """
    png_path = os.path.splitext(file_path)[0] + MediaUploadSafetyConstants.TIFF_CONVERT_TARGET_EXT
    try:
        with Image.open(file_path) as img:
            img.load()  # 强制完整解码，截断/损坏文件在此暴露
            mode = img.mode
            if mode in ("P", "LA", "PA"):
                img = img.convert("RGBA")
            elif mode not in ("RGB", "RGBA"):
                # CMYK / I;16 / YCbCr 等：带 alpha 信息判断不可靠，统一落 RGB（8bit）
                img = img.convert("RGB")
            img.save(png_path, format="PNG")
    except UploadValidationError:
        raise
    except Exception as e:  # DecompressionBombError / 解码失败 / 写盘异常
        # 转码失败即上传失败：原 tif 与半成品一并清理，避免无效文件残留并被对外服务
        for stale in (png_path, file_path):
            try:
                if os.path.exists(stale):
                    os.remove(stale)
            except OSError:
                logger.warning(f"清理 TIFF 转码残留文件失败: {stale}")
        raise UploadValidationError(
            f"TIFF 图片解码失败，无法转换（{type(e).__name__}），请检查文件是否损坏或像素规模过大"
        ) from e
    try:
        os.remove(file_path)
    except OSError:
        logger.warning(f"TIFF 转码后删除原文件失败: {file_path}")
    return png_path


def normalize_jfif_file_to_jpg(file_path: str) -> str:
    """把已落盘的 .jfif 文件无损重命名为 .jpg 并返回新文件路径。

    JFIF 即 JPEG 文件交换格式，.jfif 与 .jpg 内容完全相同（魔数 FF D8 FF），
    仅部分 CDN/proxy 的 MIME 表不认 jfif 扩展名，故与 TIFF 同策略：
    上传入口放行、落盘后重命名归一化，/upload/ 目录不得残留 .jfif 文件。
    不转码、不重新编码，重命名失败（目标已存在/跨盘等极端场景）时清理
    原文件并抛错，与 convert_tiff_file_to_png 的失败语义保持一致。

    与本模块其余函数一致为纯同步实现，供 asyncio.to_thread 在工作线程调用。

    Raises:
        UploadValidationError: 重命名失败，此时原 .jfif 文件已被清理
    """
    jpg_path = os.path.splitext(file_path)[0] + MediaUploadSafetyConstants.JFIF_CONVERT_TARGET_EXT
    try:
        os.replace(file_path, jpg_path)
    except OSError as e:
        for stale in (jpg_path, file_path):
            try:
                if os.path.exists(stale):
                    os.remove(stale)
            except OSError:
                logger.warning(f"清理 JFIF 重命名残留文件失败: {stale}")
        raise UploadValidationError(
            f"JFIF 图片归一化为 .jpg 失败（{type(e).__name__}），请重新上传"
        ) from e
    return jpg_path


def normalize_uploaded_image_file(file_path: str) -> str:
    """上传图片落盘后的统一归一化入口，返回最终对外服务的文件路径。

    - TIFF（.tif/.tiff）：浏览器不可解码，转码为 PNG；
    - JFIF（.jfif）：内容即 JPEG，无损重命名为 .jpg；
    - 其余扩展名原样返回。

    与本模块其余函数一致为纯同步实现，供 asyncio.to_thread 在工作线程调用。
    """
    ext = os.path.splitext(file_path)[1].lower()
    if ext in MediaUploadSafetyConstants.TIFF_EXTS:
        return convert_tiff_file_to_png(file_path)
    if ext in MediaUploadSafetyConstants.JFIF_EXTS:
        return normalize_jfif_file_to_jpg(file_path)
    return file_path
