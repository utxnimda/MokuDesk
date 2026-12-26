"""Offline metadata scan. Never run a shell shortcut or follow a shortcut target."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
import os
import re
import stat
import struct
import warnings

from PIL import Image


_IMAGE_TYPES = {
    "jpg": "JPEG", "jpeg": "JPEG", "jfif": "JPEG", "gif": "GIF", "png": "PNG",
    "bmp": "BMP", "webp": "WEBP", "avif": "AVIF", "tif": "TIFF", "tiff": "TIFF",
}
_POST = re.compile(r"(?<![a-z0-9])yande\.re[ _-]+([0-9]+)(?![0-9])", re.I)
# Offline and recall-on-access files must not trigger a cloud download.
_SKIP_FLAGS = stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_OFFLINE | 0x400000 | 0x40000


@dataclass
class Folder:
    path: Path
    formats: Counter = field(default_factory=Counter)
    dimensions: Counter = field(default_factory=Counter)
    posts: list[str] = field(default_factory=list)
    size: int = 0
    partial: int = 0
    failed: int = 0
    links: list[Path] = field(default_factory=list)


def local_link_target(link: Path) -> PureWindowsPath:
    """Read only a local absolute base path from MS-SHLLINK LinkInfo.

    Use the encoded absolute path. Moved shortcuts may have a stale relative
    path. The result is compared only against previously scanned directories.
    """
    def number(offset, fmt="<I"):
        return struct.unpack_from(fmt, data, offset)[0]

    with link.open("rb") as stream:
        data = stream.read(65536)
    if data[:20] != bytes.fromhex("4c0000000114020000000000c000000000000046"):
        raise ValueError("无法识别快捷方式")
    flags = number(20)
    if not flags & 2:
        raise ValueError("没有本地路径信息")
    start = 76 + (2 + number(76, "<H") if flags & 1 else 0)
    size, header, kind = struct.unpack_from("<III", data, start)
    if not kind & 1 or not 28 <= header <= size or start + size > len(data):
        raise ValueError("不是受支持的本地快捷方式")
    wide = number(start + 28) if header >= 36 else 0
    offset = wide or number(start + 16)
    if not header <= offset < size:
        raise ValueError("快捷方式路径偏移无效")
    value = data[start + offset:start + size]
    if wide:
        end = next((i for i in range(0, len(value) - 1, 2) if value[i:i + 2] == b"\0\0"), None)
        if end is None:
            raise ValueError("快捷方式路径未结束")
        target = value[:end].decode("utf-16le")
    else:
        raw, sep, _ = value.partition(b"\0")
        if not sep:
            raise ValueError("快捷方式路径未结束")
        target = raw.decode("gb18030")
    path = PureWindowsPath(target)
    if not path.is_absolute() or len(path.drive) != 2 or ".." in path.parts:
        raise ValueError("仅比对本地绝对路径")
    return path


def _skip(info):
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & _SKIP_FLAGS


def _jpeg_size(stream):
    if stream.read(2) != b"\xff\xd8":
        raise ValueError("JPEG 标记无效")
    for _ in range(4096):
        if stream.read(1) != b"\xff":
            break
        marker = stream.read(1)
        while marker == b"\xff" and stream.tell() < 1024 * 1024:
            marker = stream.read(1)
        if not marker or marker[0] in (0xD9, 0xDA, 0xFF):
            break
        length, = struct.unpack(">H", stream.read(2))
        if length < 2:
            break
        if 0xC0 <= marker[0] <= 0xCF and marker[0] not in (0xC4, 0xC8, 0xCC):
            if length < 8:
                break
            height, width = struct.unpack(">xHH", stream.read(5))
            return width, height
        stream.seek(length - 2, os.SEEK_CUR)
    raise ValueError("未找到 JPEG 尺寸")


def _measure(folder, path, fmt):
    # Very large print scans may exceed decoder limits. Parse only headers,
    # keeping Pillow's normal safety settings unchanged for all other formats.
    if fmt in ("PNG", "JPEG", "GIF"):
        with path.open("rb") as stream:
            if fmt == "JPEG":
                size = _jpeg_size(stream)
            elif fmt == "PNG":
                if stream.read(16) != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
                    raise ValueError("PNG 标记无效")
                size = struct.unpack(">II", stream.read(8))
            else:
                if stream.read(6) not in (b"GIF87a", b"GIF89a"):
                    raise ValueError("GIF 标记无效")
                size = struct.unpack("<HH", stream.read(4))
        if not all(size):
            raise ValueError("图片尺寸无效")
        folder.dimensions[size] += 1
        return
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        # Restrict decoder choice by suffix. Never decode pixels or create previews.
        with Image.open(path, formats=[fmt]) as image:
            folder.dimensions[image.size] += 1


def scan(root: Path, *, dimensions: bool):
    if not root.is_absolute() or not root.is_dir() or any(_skip(p.lstat()) for p in (root, *root.parents)):
        raise ValueError("请选择可读的本地绝对目录，不能经过符号链接、联接或脱机目录")
    pending = [root]
    folders, links, issues = {}, [], []
    types, byte_counts = Counter(), Counter()
    summary = {"directories": 0, "files": 0, "bytes": 0, "images": 0, "imageBytes": 0, "links": 0,
               "resolvedLinks": 0, "linkedFolders": 0, "measured": 0, "partialFiles": 0}
    while pending:
        path = pending.pop()
        folder = Folder(path)
        summary["directories"] += 1
        try:
            with os.scandir(path) as entries:
                listing = sorted(entries, key=lambda e: e.name.casefold())
        except OSError as exc:
            issues.append(f"{path} · 无法列出目录 · {exc}")
            continue
        for entry in listing:
            file = path / entry.name
            try:
                info = entry.stat(follow_symlinks=False)
                if _skip(info):
                    issues.append(f"{file} · 跳过链接或脱机文件")
                    continue
                if stat.S_ISDIR(info.st_mode):
                    pending.append(file)
                    continue
                if not stat.S_ISREG(info.st_mode):
                    issues.append(f"{file} · 跳过特殊文件")
                    continue
                ext = file.suffix[1:].lower()
                types[ext or "-"] += 1
                byte_counts[ext or "-"] += info.st_size
                summary["files"] += 1
                summary["bytes"] += info.st_size
                if ext == "lnk":
                    links.append(file)
                elif ext in {"crdownload", "part", "partial", "download"}:
                    summary["partialFiles"] += 1
                    folder.partial += 1
                    issues.append(f"{file} · 存在下载临时文件，未计入图片")
                elif ext in _IMAGE_TYPES:
                    fmt = _IMAGE_TYPES[ext]
                    folder.formats[fmt] += 1
                    folder.size += info.st_size
                    summary["images"] += 1
                    summary["imageBytes"] += info.st_size
                    if match := _POST.search(entry.name):
                        post_id = match[1].lstrip("0")
                        if post_id:
                            folder.posts.append(post_id)
                    if dimensions:
                        try:
                            _measure(folder, file, fmt)
                            summary["measured"] += 1
                        except (OSError, ValueError, SyntaxError, struct.error,
                                Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
                            folder.failed += 1
                            issues.append(f"{file} · 图片头读取失败 · {exc}")
            except OSError as exc:
                issues.append(f"{file} · 读取失败 · {exc}")
        if folder.formats:
            folders[path] = folder
    summary["links"] = len(links)
    known = {PureWindowsPath(p): f for p, f in folders.items()}
    for link in links:
        try:
            target = local_link_target(link)
            if target not in known:
                raise ValueError("目标未对应本次盘点中的实图目录")
            known[target].links.append(link)
            summary["resolvedLinks"] += 1
        except (OSError, ValueError, struct.error) as exc:
            issues.append(f"{link} · {exc}")
    summary.update(imageFolders=len(folders), linkedFolders=sum(bool(f.links) for f in folders.values()),
                   fileTypes=dict(types), bytesByType=dict(byte_counts))
    return sorted(folders.values(), key=lambda f: str(f.path).casefold()), summary, issues
