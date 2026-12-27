"""Conservative in-memory comparison of a local page and a staged yande.re original."""
from __future__ import annotations

from hashlib import sha256
from itertools import product
from pathlib import Path
import struct
import zlib

from PIL import Image, ImageChops, ImageFile, ImageFilter, ImageStat

from .reader import _DECODERS, _signature
from .yande_local import _checked_file, _complete_container
from .yande_source import _FORMATS, _PIXELS

_SIDE = 128
_GRID = (_SIDE, _SIDE)


def _sample(path: Path) -> tuple[tuple[int, int], bytes, Image.Image | None]:
    size = _signature(path)[2]
    ext = path.suffix[1:].lower()
    fmt = _FORMATS.get("jpg" if ext == "jfif" else ext)
    if not fmt or ImageFile.LOAD_TRUNCATED_IMAGES:
        raise ValueError("图片格式或解码环境不支持严格核验")
    with _DECODERS, _checked_file(path, size) as stream:
        if not _complete_container(stream, fmt, size):
            raise ValueError("图片不完整")
        stream.seek(0)
        with Image.open(stream, formats=[fmt]) as image:
            if image.format != fmt or max(image.size) > 32768 or not 0 < image.width * image.height <= _PIXELS:
                raise ValueError("格式或尺寸超限")
            if getattr(image, "is_animated", False):
                raise ValueError("不自动比较动图")
            image.verify()
        stream.seek(0)
        with Image.open(stream, formats=[fmt]) as image:
            image.load()
            # Hash decoded pixels in strips, without keeping a second full-size page.
            digest = sha256()
            translucent = 0
            has_alpha = image.has_transparency_data
            for y in range(0, image.height, 64):
                strip = image.crop((0, y, image.width, min(y + 64, image.height)))
                if strip.mode in {"1", "L", "LA", "P", "RGB", "RGBA"}:
                    strip = strip.convert("RGBA")
                if has_alpha:
                    # Some scans have isolated transparent pixels from cleanup.
                    # Limit their combined coverage to 0.01% of the page.
                    translucent += sum((255 - alpha) * count
                                       for alpha, count in enumerate(strip.getchannel("A").histogram()))
                digest.update(strip.mode.encode("ascii"))
                digest.update(strip.tobytes())
            if translucent * 10000 > image.width * image.height * 255 or min(image.size) < 24:
                return image.size, digest.digest(), None
            # Pillow only uses nearest-neighbor sampling for palette and bilevel modes.
            source = image.convert("RGB") if image.mode in {"1", "P"} else image
            sample = source.resize(_GRID, Image.Resampling.LANCZOS, reducing_gap=2).convert("RGB")
            return image.size, digest.digest(), sample


def _informative(image):
    stat = ImageStat.Stat(image)
    detail = ImageChops.difference(image, image.filter(ImageFilter.GaussianBlur(2)))
    return max(stat.stddev) >= 12 and max(ImageStat.Stat(detail).rms) >= 3


def _boxes(edges):
    # Signed insets let either scan have a slightly wider margin at each edge.
    def box(sign):
        left, top, right, bottom = (max(0, sign * value) for value in edges)
        return left, top, _SIDE - right, _SIDE - bottom
    return box(1), box(-1)


def _difference(a, b, edges, side):
    left, right = _boxes(edges)
    return ImageChops.difference(a.resize((side, side), Image.Resampling.BILINEAR, box=left),
                                 b.resize((side, side), Image.Resampling.BILINEAR, box=right))


def _align(a, b):
    """Coarse-to-fine search on luminance only, at most 5/128 per edge."""
    a, b = a.convert("L"), b.convert("L")
    edges = [0, 0, 0, 0]
    best = float("inf")
    for step in (4, 2, 1, .5, .25):
        for axis in (0, 1):
            start = edges.copy()
            for sx, sy in product((0, -step, step), repeat=2):
                trial = start.copy()
                trial[axis] += sx
                trial[axis + 2] += sy
                if max(map(abs, trial)) > 5:
                    continue
                diff = _difference(a, b, trial, 64)
                error = sum(i * n for i, n in enumerate(diff.histogram()))
                if error < best:
                    best, edges = error, trial
    return edges


def _matches(a, b, ratio, edges):
    def aspect(box):
        return (box[2] - box[0]) / (box[3] - box[1])
    left, right = _boxes(edges)
    if abs(ratio * aspect(left) / aspect(right) - 1) > .025:
        return False
    diff = _difference(a, b, edges, 96)
    if max(high for _, high in diff.filter(ImageFilter.BoxBlur(1)).getextrema()) > 96:
        return False
    stats = ImageStat.Stat(diff)
    # A changed panel on an otherwise similar page must not disappear into the mean.
    tiles = diff.resize((12, 12), Image.Resampling.BOX)
    peak = max(high for _, high in tiles.getextrema())
    if max(stats.mean) <= 8 and max(stats.rms) <= 15 and peak <= 32:
        return True
    # A scanned page can be printed on different stock. Accept a small exposure
    # shift only when the detailed luminance structure still aligns everywhere.
    if max(stats.mean) > 23 or max(stats.rms) > 29 or peak > 56:
        return False
    x = a.convert("L").resize((64, 64), Image.Resampling.BILINEAR, box=left)
    y = b.convert("L").resize((64, 64), Image.Resampling.BILINEAR, box=right)
    if _correlation(x, y) < .975:
        return False
    for i, j in product(range(0, 64, 16), repeat=2):
        box = (i, j, i + 16, j + 16)
        u, v = x.crop(box), y.crop(box)
        if max(ImageStat.Stat(u).stddev[0], ImageStat.Stat(v).stddev[0]) >= 10 and _correlation(u, v) < .84:
            return False
    return True


def _correlation(x, y):
    a, b = ImageStat.Stat(x), ImageStat.Stat(y)
    deviation = a.stddev[0] * b.stddev[0]
    if deviation < 1:
        return 0
    error = ImageStat.Stat(ImageChops.difference(x, y)).rms[0]
    return (a.var[0] + b.var[0] + (a.mean[0] - b.mean[0]) ** 2 - error ** 2) / (2 * deviation)


def compare_images(anchor: Path, candidate: Path) -> tuple[bool, str]:
    """Compare only. Never publish, replace, or remove either input."""
    try:
        size_a, hash_a, a = _sample(anchor)
        size_b, hash_b, b = _sample(candidate)
    except (OSError, ValueError, EOFError, SyntaxError, IndexError, struct.error, zlib.error,
            Image.DecompressionBombError, Image.DecompressionBombWarning):
        return False, "图片不可读、已变动、超限或为动图，无法可靠核对画面"
    if size_a == size_b and hash_a == hash_b:
        return True, "尺寸及完整解码像素一致"
    if a is None or b is None or not (_informative(a) and _informative(b)):
        return False, "画面有透明区域、尺寸太小或细节不足，置信度低，请人工核对"
    for turns, operation in enumerate((None, Image.Transpose.ROTATE_90, Image.Transpose.ROTATE_180,
                                       Image.Transpose.ROTATE_270)):
        width, height = size_b[::-1] if turns % 2 else size_b
        ratio = (size_a[0] * height) / (size_a[1] * width)
        if not .83 <= ratio <= 1.21:
            continue
        rotated = b.transpose(operation) if operation is not None else b
        if _matches(a, rotated, ratio, (0, 0, 0, 0)):
            return True, f"画面和局部色彩一致（旋转 {turns * 90}°）"
        if _matches(a, rotated, ratio, _align(a, rotated)):
            return True, f"轻微裁边对齐后画面一致（旋转 {turns * 90}°）"
    return False, "画面、裁边或色彩差异较大，置信度低，请人工核对"
