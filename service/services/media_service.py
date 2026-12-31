"""
通用多租户媒体托管与图片格式探测服务（复用 core/storage.py 本地/阿里云 OSS）：
- 写入强鉴权（JWT 或具备写权限的 X-API-Key），按 tenant_id 隔离目录
- 读取走 128-bit 不可枚举随机 UUID 路径（公开只读，适合 Web 控制台 <img> 与业务端 CDN 长缓存）
- 自动校验图片魔数并探测宽高、透明通道、真实透明像素与 SHA-256（优先 Pillow，缺省时无缝使用纯 Python 零依赖解析器）
"""
import hashlib
import io
import logging
import re
import struct
import uuid
import zlib
from pathlib import Path
from typing import Any

from core.exceptions import BadRequestError, NotFoundError, ServerError
from core.storage import get_storage
from schemas.media import MediaUploadOut

logger = logging.getLogger(__name__)

MEDIA_STORAGE_PREFIX = "ontology-media"
MAX_MEDIA_BYTES = 15 * 1024 * 1024  # 15 MB
MAX_PIXEL_COUNT = 25_000_000  # 防解压炸弹（约 5000x5000）
SOFT_WARN_MAX_BYTES = 512 * 1024  # 超过 512KB 给软提示

_SAFE_MEDIA_FILENAME_RE = re.compile(r"^[0-9a-f]{32}\.(png|webp|jpg|jpeg)$")
_FORMAT_TO_EXT = {"png": "png", "webp": "webp", "jpeg": "jpg"}
_FORMAT_TO_MIME = {
    "png": "image/png",
    "webp": "image/webp",
    "jpeg": "image/jpeg",
}
_EXT_TO_MIME = {
    "png": "image/png",
    "webp": "image/webp",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
}


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _png_has_transparent_pixels(
    idat_bytes: bytes,
    width: int,
    height: int,
    bit_depth: int,
    color_type: int,
    interlace: int,
) -> bool | None:
    """
    纯 Python 校验 8-bit 非隔行 Gray+Alpha (4) / RGBA (6) PNG 是否真的包含 alpha < 255 的像素，
    避免把“纯白不透明底存成 RGBA”误判为透明底。
    """
    if bit_depth != 8 or interlace != 0 or color_type not in (4, 6):
        return None
    if width * height > MAX_PIXEL_COUNT:
        return None

    bpp = 2 if color_type == 4 else 4
    stride = width * bpp
    expected_len = height * (stride + 1)
    try:
        # 限制最大解压输出防 zlib bomb
        decomp = zlib.decompressobj()
        raw = decomp.decompress(idat_bytes, expected_len + 1)
        if len(raw) < expected_len:
            return None
    except Exception:
        return None

    prev_row = bytearray(stride)
    pos = 0
    for _ in range(height):
        flt = raw[pos]
        pos += 1
        row = bytearray(raw[pos : pos + stride])
        pos += stride

        if flt == 0:
            pass
        elif flt == 1:  # Sub
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif flt == 2:  # Up
            for i in range(stride):
                row[i] = (row[i] + prev_row[i]) & 0xFF
        elif flt == 3:  # Average
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + prev_row[i]) >> 1)) & 0xFF
        elif flt == 4:  # Paeth
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                up = prev_row[i]
                up_left = prev_row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + _paeth(left, up, up_left)) & 0xFF
        else:
            return None

        # 检查当前行 alpha 分量是否有 < 255 的像素
        for a_idx in range(bpp - 1, stride, bpp):
            if row[a_idx] < 255:
                return True
        prev_row = row

    return False


def _inspect_png(data: bytes) -> dict[str, Any]:
    if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise BadRequestError("PNG 文件头损坏")

    pos = 8
    width = height = bit_depth = color_type = interlace = 0
    has_ihdr = False
    has_trns = False
    trns_has_transparent = False
    idat_parts: list[bytes] = []

    while pos + 12 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        chunk_type = data[pos + 4 : pos + 8]
        chunk_start = pos + 8
        chunk_end = chunk_start + length
        if chunk_end + 4 > len(data):
            break
        payload = data[chunk_start:chunk_end]
        pos = chunk_end + 4

        if chunk_type == b"IHDR" and length >= 13:
            width, height, bit_depth, color_type, _comp, _flt, interlace = struct.unpack(
                ">IIBBBBB", payload[:13]
            )
            has_ihdr = True
        elif chunk_type == b"tRNS":
            has_trns = True
            if color_type == 3:
                trns_has_transparent = any(b < 255 for b in payload)
            else:
                trns_has_transparent = True
        elif chunk_type == b"IDAT":
            idat_parts.append(payload)
        elif chunk_type == b"IEND":
            break

    if not has_ihdr or width <= 0 or height <= 0:
        raise BadRequestError("无法解析 PNG 尺寸信息")

    has_alpha_channel = color_type in (4, 6) or has_trns
    has_alpha = has_alpha_channel
    if color_type in (4, 6) and idat_parts:
        pixel_check = _png_has_transparent_pixels(
            b"".join(idat_parts), width, height, bit_depth, color_type, interlace
        )
        if pixel_check is not None:
            has_alpha = pixel_check
    elif has_trns:
        has_alpha = trns_has_transparent

    return {
        "format": "png",
        "width": width,
        "height": height,
        "has_alpha_channel": has_alpha_channel,
        "has_alpha": has_alpha,
    }


def _inspect_webp(data: bytes) -> dict[str, Any]:
    if len(data) < 30 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise BadRequestError("WebP 文件头损坏")

    chunk = data[12:16]
    if chunk == b"VP8X":
        flags = data[20]
        has_alpha_channel = bool(flags & 0x10)
        width = 1 + int.from_bytes(data[24:27], "little")
        height = 1 + int.from_bytes(data[27:30], "little")
        return {
            "format": "webp",
            "width": width,
            "height": height,
            "has_alpha_channel": has_alpha_channel,
            "has_alpha": has_alpha_channel,
        }
    if chunk == b"VP8L":
        if data[20] != 0x2F:
            raise BadRequestError("无效的 VP8L WebP 文件")
        bits = int.from_bytes(data[21:25], "little")
        width = (bits & 0x3FFF) + 1
        height = ((bits >> 14) & 0x3FFF) + 1
        has_alpha_channel = bool((bits >> 28) & 1)
        return {
            "format": "webp",
            "width": width,
            "height": height,
            "has_alpha_channel": has_alpha_channel,
            "has_alpha": has_alpha_channel,
        }
    if chunk == b"VP8 ":
        if data[23:26] != b"\x9d\x01\x2a":
            raise BadRequestError("无效的 VP8 WebP 关键帧")
        width = int.from_bytes(data[26:28], "little") & 0x3FFF
        height = int.from_bytes(data[28:30], "little") & 0x3FFF
        return {
            "format": "webp",
            "width": width,
            "height": height,
            "has_alpha_channel": False,
            "has_alpha": False,
        }
    raise BadRequestError("不支持的 WebP 编码块类型")


def _inspect_jpeg(data: bytes) -> dict[str, Any]:
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        raise BadRequestError("JPEG 文件头损坏")

    sof_markers = {
        0xC0, 0xC1, 0xC2, 0xC3,
        0xC5, 0xC6, 0xC7,
        0xC9, 0xCA, 0xCB,
        0xCD, 0xCE, 0xCF,
    }
    pos = 2
    n = len(data)
    while pos + 4 <= n:
        if data[pos] != 0xFF:
            pos += 1
            continue
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marker = data[pos]
        pos += 1
        if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
            continue
        if pos + 2 > n:
            break
        seg_len = struct.unpack(">H", data[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > n:
            break
        if marker in sof_markers and seg_len >= 7:
            height, width = struct.unpack(">HH", data[pos + 3 : pos + 7])
            if width <= 0 or height <= 0:
                raise BadRequestError("无法解析 JPEG 尺寸信息")
            return {
                "format": "jpeg",
                "width": width,
                "height": height,
                "has_alpha_channel": False,
                "has_alpha": False,
            }
        pos += seg_len

    raise BadRequestError("未找到 JPEG 帧尺寸标记 (SOF)")


def inspect_image_bytes(data: bytes) -> dict[str, Any]:
    """
    通过真实文件魔数校验图片格式并解析尺寸与透明通道。
    若环境安装了 Pillow 则优先用于像素级透明检查，否则使用纯 Python 解析器。
    """
    if not data:
        raise BadRequestError("上传的图片文件内容为空")
    if len(data) > MAX_MEDIA_BYTES:
        raise BadRequestError(
            f"图片文件过大（{len(data) // 1024}KB），单文件最大支持 {MAX_MEDIA_BYTES // (1024 * 1024)}MB"
        )

    # 先按魔数严格限制仅支持 PNG / WebP / JPEG
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        detected = "png"
    elif len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        detected = "webp"
    elif data[:3] == b"\xff\xd8\xff":
        detected = "jpeg"
    else:
        raise BadRequestError("仅支持上传 PNG、WebP 或 JPEG 格式图片")

    try:
        from PIL import Image  # type: ignore[import-not-found]

        with Image.open(io.BytesIO(data)) as img:
            width, height = img.size
            if width <= 0 or height <= 0 or width * height > MAX_PIXEL_COUNT:
                raise BadRequestError(f"图片分辨率异常或超出限制: {width}x{height}")
            has_alpha_channel = img.mode in ("RGBA", "LA", "PA") or (
                img.mode == "P" and "transparency" in img.info
            )
            has_alpha = False
            if has_alpha_channel:
                rgba = img.convert("RGBA")
                min_a, _max_a = rgba.getchannel("A").getextrema()
                has_alpha = min_a < 255
            return {
                "format": detected,
                "width": int(width),
                "height": int(height),
                "has_alpha_channel": has_alpha_channel,
                "has_alpha": has_alpha,
            }
    except ImportError:
        pass
    except BadRequestError:
        raise
    except Exception as exc:
        logger.debug("Pillow inspect fallback to pure python: %s", exc)

    if detected == "png":
        info = _inspect_png(data)
    elif detected == "webp":
        info = _inspect_webp(data)
    else:
        info = _inspect_jpeg(data)

    if info["width"] * info["height"] > MAX_PIXEL_COUNT:
        raise BadRequestError(
            f"图片分辨率超出最大允许像素限制: {info['width']}x{info['height']}"
        )
    return info


def build_media_storage_key(tenant_id: uuid.UUID, filename: str) -> str:
    return f"{MEDIA_STORAGE_PREFIX}/{tenant_id}/{filename}"


async def upload_media(
    tenant_id: uuid.UUID,
    *,
    filename: str,
    content_bytes: bytes,
    check_square: bool = False,
    check_alpha: bool = False,
) -> MediaUploadOut:
    """校验并上传图片到租户隔离存储目录，返回公开不可枚举 URL 与自动探测元信息"""
    info = inspect_image_bytes(content_bytes)
    fmt: str = info["format"]
    ext = _FORMAT_TO_EXT[fmt]
    mime_type = _FORMAT_TO_MIME[fmt]
    width: int = info["width"]
    height: int = info["height"]
    has_alpha_channel: bool = info["has_alpha_channel"]
    has_alpha: bool = info["has_alpha"]

    warnings: list[str] = []
    if check_square and width != height:
        warnings.append(f"图片非 1:1 正方形 ({width}x{height})")
    if check_alpha and not has_alpha:
        if has_alpha_channel:
            warnings.append("图片虽含 Alpha 通道，但未检测到实际透明像素（可能未去背）")
        else:
            warnings.append(f"图片不含透明通道（当前格式 {fmt.upper()}）")
    if len(content_bytes) > SOFT_WARN_MAX_BYTES:
        warnings.append(f"图片体积偏大 ({len(content_bytes) // 1024}KB)，建议压缩至 512KB 以内")

    media_id = uuid.uuid4().hex
    stored_filename = f"{media_id}.{ext}"
    storage_key = build_media_storage_key(tenant_id, stored_filename)
    storage = get_storage()
    await storage.put_bytes(storage_key, content_bytes, content_type=mime_type)

    safe_orig_name = Path(filename or stored_filename).name
    sha256_hex = hashlib.sha256(content_bytes).hexdigest()
    aspect_ratio = round(width / height, 4) if height else 0.0

    return MediaUploadOut(
        media_id=media_id,
        url=f"/api/media/public/{tenant_id}/{stored_filename}",
        filename=safe_orig_name,
        storage_backend=storage.backend_name,
        storage_key=storage_key,
        mime_type=mime_type,
        format=fmt,
        width=width,
        height=height,
        aspect_ratio=aspect_ratio,
        has_alpha_channel=has_alpha_channel,
        has_alpha=has_alpha,
        file_size_bytes=len(content_bytes),
        sha256=sha256_hex,
        warnings=warnings,
    )


async def read_public_media(tenant_id: uuid.UUID, filename: str) -> tuple[bytes, str]:
    """按 tenant_id + 128-bit 不可枚举随机文件名读取媒体字节流与 MIME 类型"""
    match = _SAFE_MEDIA_FILENAME_RE.match(filename)
    if not match:
        raise NotFoundError("媒体文件不存在")

    ext = match.group(1)
    mime_type = _EXT_TO_MIME[ext]
    storage_key = build_media_storage_key(tenant_id, filename)
    storage = get_storage()
    try:
        data = await storage.get_bytes(storage_key)
    except ServerError:
        raise NotFoundError("媒体文件不存在")
    return data, mime_type
