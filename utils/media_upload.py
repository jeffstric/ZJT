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

from config.constant import (
    UPLOAD_MAX_AUDIO_SIZE_MB_DEFAULT,
    UPLOAD_MAX_IMAGE_SIZE_MB_DEFAULT,
    UPLOAD_MAX_VIDEO_SIZE_MB_DEFAULT,
    MediaUploadSafetyConstants,
)
from config.config_util import get_dynamic_config_value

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
    # glTF 二进制容器：头 4 字节固定 'glTF'（GLB 场景资产，§30）
    '.glb':  lambda b: b[:4] == b'glTF',
}

# 白名单全集（与 _MAGIC_CHECKS 的键保持一致）
_ALLOWED_EXTS = (
    MediaUploadSafetyConstants.IMAGE_EXTS
    + MediaUploadSafetyConstants.VIDEO_EXTS
    + MediaUploadSafetyConstants.AUDIO_EXTS
    + MediaUploadSafetyConstants.SCENE_3D_EXTS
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
            "视频（mp4/mov/webm/avi/mkv）、音频（mp3/wav/m4a/aac/ogg/flac）、3D 场景（glb）"
        )
    return ext


# ===== 上传大小限制统一口径（唯一实现） =====
# 各上传入口校验与前端下发（/api/system/server-config、/api/config/upload）
# 必须共用本节，否则前端提示值与后端实际生效上限分叉（历史缺陷：画布入口固定
# 10MB、agent 图片入口不受安全硬上限约束、分镜默认 20MB 与全局 10MB 不一致）。
#
# 口径：实际生效上限 = min(动态配置 upload.max_{kind}_size_mb, 安全硬上限)。
# scene_3d（GLB）无动态配置，仅受安全硬上限约束。
#
# 本节函数为纯同步实现；resolve_* 会读取动态配置（可能触发 DB 查询），
# async 端点必须经 asyncio.to_thread 调用，禁止在事件循环内直接调用。

_BYTES_PER_MB = 1024 * 1024

_UPLOAD_LIMIT_CONFIG_KEYS = {
    'image': ('max_image_size_mb', UPLOAD_MAX_IMAGE_SIZE_MB_DEFAULT),
    'video': ('max_video_size_mb', UPLOAD_MAX_VIDEO_SIZE_MB_DEFAULT),
    'audio': ('max_audio_size_mb', UPLOAD_MAX_AUDIO_SIZE_MB_DEFAULT),
}

_MEDIA_KIND_BY_EXT = {
    **{ext: 'image' for ext in MediaUploadSafetyConstants.IMAGE_EXTS},
    **{ext: 'video' for ext in MediaUploadSafetyConstants.VIDEO_EXTS},
    **{ext: 'audio' for ext in MediaUploadSafetyConstants.AUDIO_EXTS},
    **{ext: 'scene_3d' for ext in MediaUploadSafetyConstants.SCENE_3D_EXTS},
}

_UPLOAD_KIND_HARD_LIMIT_BYTES = {
    'image': MediaUploadSafetyConstants.MAX_IMAGE_SIZE,
    'video': MediaUploadSafetyConstants.MAX_VIDEO_SIZE,
    'audio': MediaUploadSafetyConstants.MAX_AUDIO_SIZE,
    'scene_3d': MediaUploadSafetyConstants.MAX_SCENE_3D_SIZE,
}


def media_kind_for_ext(ext: str) -> str:
    """扩展名 → 媒体类别（image/video/audio/scene_3d）。

    未知扩展名按 audio 兜底，与 max_upload_size_for_ext 的兜底分支保持一致。
    """
    return _MEDIA_KIND_BY_EXT.get((ext or '').lower(), 'audio')


def hard_limit_bytes_for_kind(kind: str) -> int:
    """媒体类别的安全硬上限（字节），不随动态配置变化。"""
    return _UPLOAD_KIND_HARD_LIMIT_BYTES[kind]


def effective_upload_limit_mb(kind: str, configured_mb=None) -> float:
    """业务配置（MB）与安全硬上限取较小值 → 实际生效上限（MB）。

    configured_mb 为 None / 非法（非数字、<=0）时回退该类别默认值，
    保证前端下发值与后端校验值永远同源。
    """
    hard_mb = hard_limit_bytes_for_kind(kind) / _BYTES_PER_MB
    config_key = _UPLOAD_LIMIT_CONFIG_KEYS.get(kind)
    if config_key is None:
        return hard_mb
    default_mb = float(config_key[1])
    try:
        configured = float(configured_mb) if configured_mb is not None else default_mb
    except (TypeError, ValueError):
        configured = default_mb
    if configured <= 0:
        configured = default_mb
    return min(configured, hard_mb)


def resolve_upload_limit_mb(kind: str, config_reader=None) -> float:
    """读取动态配置并与安全硬上限取小 → 实际生效上限（MB）。

    config_reader: 可选的配置读取函数（签名同 get_dynamic_config_value）。
    端点传入自身模块的读取函数，便于测试 monkeypatch 该模块符号；
    不传时使用本模块导入的 get_dynamic_config_value。

    同步实现（可能触发 DB 查询），async 端点须经 asyncio.to_thread 调用。
    """
    config_key = _UPLOAD_LIMIT_CONFIG_KEYS.get(kind)
    if config_key is None:
        return hard_limit_bytes_for_kind(kind) / _BYTES_PER_MB
    reader = config_reader or get_dynamic_config_value
    configured = reader('upload', config_key[0], default=config_key[1])
    return effective_upload_limit_mb(kind, configured)


def resolve_upload_limit_bytes(kind: str, config_reader=None) -> int:
    """媒体类别的实际生效上限（字节）。"""
    return int(resolve_upload_limit_mb(kind, config_reader) * _BYTES_PER_MB)


def resolve_upload_limit_bytes_for_ext(ext: str, config_reader=None) -> int:
    """按扩展名取实际生效上限（字节）。"""
    return resolve_upload_limit_bytes(media_kind_for_ext(ext), config_reader)

def max_upload_size_for_ext(ext: str) -> int:
    """按扩展名所属媒体类别返回安全硬上限（字节）。"""
    if ext in MediaUploadSafetyConstants.IMAGE_EXTS:
        return MediaUploadSafetyConstants.MAX_IMAGE_SIZE
    if ext in MediaUploadSafetyConstants.VIDEO_EXTS:
        return MediaUploadSafetyConstants.MAX_VIDEO_SIZE
    if ext in MediaUploadSafetyConstants.SCENE_3D_EXTS:
        return MediaUploadSafetyConstants.MAX_SCENE_3D_SIZE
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


def save_upload_chunked(
    upload_file,
    file_path: str,
    ext: str,
    max_size_bytes: Optional[int] = None,
) -> int:
    """分块读取上传文件写盘，带魔数校验与大小上限。

    Args:
        upload_file: starlette UploadFile（本函数读取其同步 .file 句柄，
            须在工作线程中调用）
        file_path: 目标落盘路径
        ext: 已通过白名单校验的扩展名（含点号）
        max_size_bytes: 可选的业务大小上限；与媒体安全硬上限取较小值

    Returns:
        实际写入的字节数

    Raises:
        UploadValidationError: 魔数不匹配或超过大小上限（此时半成品文件已被清理）
    """
    hard_limit_bytes = max_upload_size_for_ext(ext)
    if max_size_bytes is not None:
        max_size_bytes = min(max_size_bytes, hard_limit_bytes)
    else:
        max_size_bytes = hard_limit_bytes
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
