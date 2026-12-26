"""Bounded previews for print scans. Never change the global Pillow safety limits."""
from __future__ import annotations

import io
import os
from pathlib import Path
import struct

from PIL import Image, ImageOps, JpegImagePlugin, PngImagePlugin

from .scan import _jpeg_size

_NORMAL_PIXELS = 80_000_000
_NORMAL_BYTES = 128 * 1024**2
_MAX_BYTES = 576 * 1024**2
_MAX_PIXELS = {"PNG": 160_000_000, "JPEG": 400_000_000}


def _probe(stream, fmt):
    length = os.fstat(stream.fileno()).st_size
    if not 0 < length <= _MAX_BYTES:
        raise ValueError("扫描文件过大或为空")
    try:
        if fmt == "JPEG":
            width, height = _jpeg_size(stream)
        else:
            if stream.read(16) != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
                raise ValueError("PNG 文件头无效")
            width, height = struct.unpack(">II", stream.read(8))
    except struct.error as exc:
        raise ValueError("扫描图文件头不完整") from exc
    if not (1 <= width <= 32768 and 1 <= height <= 32768 and width * height <= _MAX_PIXELS[fmt]):
        raise ValueError("扫描图尺寸超过阅读器的安全范围")
    return (width, height) if width * height > _NORMAL_PIXELS or length > _NORMAL_BYTES else None


def probe(path: Path) -> tuple[int, int] | None:
    suffix = path.suffix.casefold()
    if suffix not in {".jpg", ".jpeg", ".jfif", ".png"}:
        return None
    with path.open("rb") as stream:
        return _probe(stream, "PNG" if suffix == ".png" else "JPEG")


def render(path: Path, edge: int) -> bytes:
    if type(edge) is not int or not 1 <= edge <= 4096:
        raise ValueError("扫描图预览尺寸不正确")
    fmt = "PNG" if path.suffix.casefold() == ".png" else "JPEG"
    decoder = PngImagePlugin.PngImageFile if fmt == "PNG" else JpegImagePlugin.JpegImageFile
    # Only the two format-specific decoders may process these larger pages.
    # Check their bounds on the same open handle, before allocating any raster.
    try:
        with path.open("rb") as stream:
            size = _probe(stream, fmt)
            stream.seek(0)
            with decoder(stream) as image:
                if size is None or image.size != size or getattr(image, "n_frames", 1) != 1:
                    raise ValueError("超大图只支持静态 JPEG 和 PNG")
                if fmt == "JPEG":
                    # draft uses the smaller axis ratio. Preserve aspect ratio even
                    # on tall scans, otherwise a 4K preview can decode > 100 MP.
                    image.draft("RGB", tuple(max(1, axis * edge // max(size)) for axis in size))
                    if image.width * image.height > _NORMAL_PIXELS:
                        raise ValueError("此扫描图无法安全缩小解码")
                image.thumbnail((edge, edge), Image.Resampling.LANCZOS, reducing_gap=2.0)
                preview = ImageOps.exif_transpose(image)
                if preview.mode in {"RGBA", "LA", "P"}:
                    rgba = preview.convert("RGBA")
                    preview = Image.new("RGB", rgba.size, "white")
                    preview.paste(rgba, mask=rgba.getchannel("A"))
                elif preview.mode != "RGB":
                    preview = preview.convert("RGB")
                output = io.BytesIO()
                preview.save(output, "JPEG", quality=92 if edge > 320 else 86)
                return output.getvalue()
    except (SyntaxError, struct.error, EOFError, IndexError, Image.DecompressionBombError, MemoryError) as exc:
        raise ValueError("此扫描图无法安全解码，请检查文件及可用内存") from exc
