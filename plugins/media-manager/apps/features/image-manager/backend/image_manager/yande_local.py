"""Read-only yande.re reconciliation across registered versions and a proposed target."""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import stat
import struct

from PIL import Image, ImageFile

from .album_layout import is_yande_dir, library_root, yande_base, yande_group
from .reader import (
    _check_local, _DECODERS, _identity, _local_stat, _MAX_BYTES, _MAX_FILES, _signature, _supported,
)
from .scan import _POST, _skip
from .yande_source import _FORMATS, _PIXELS, _verify_image


def validate_target(target: Path) -> None:
    """Only a strict album group or numbered station folder may lack intermediate parents."""
    _check_local(target)
    if not target.name or any(part.startswith(".") for part in target.parts[1:]):
        raise ValueError("不能将盘根或隐藏目录用作下载目录")
    base = yande_base(target)
    if any(is_yande_dir(parent) and parent != base for parent in target.parents):
        raise ValueError("Singles/Yande 下仅支持一层规范的万号段目录")
    if base:
        paths = (base.parent.parent, base.parent, base) + ((target,) if base != target else ())
    elif library_root(target) == target.parent.parent:
        paths = (target.parent.parent, target.parent, target)
    else:
        paths = (target.parent, target)
    try:
        for path in paths:
            try:
                info = _local_stat(path)
            except FileNotFoundError:
                if path != paths[0]:
                    return
                raise
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("下载目录或其父路径不是目录")
            flags = getattr(info, "st_file_attributes", 0)
            if path.name and flags & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM):
                raise ValueError("不能使用隐藏或系统目录")
    except OSError as exc:
        raise ValueError("请检查下载目录的父目录是否存在、磁盘是否在线并可读取") from exc


@contextmanager
def _checked_file(path: Path, size: int):
    before = _signature(path)
    if before[2] != size or not 0 < size <= _MAX_BYTES:
        raise ValueError("图片大小已变动或超出限制")
    with path.open("rb") as stream:
        if _identity(os.fstat(stream.fileno()))[:4] != before[:4] or _signature(path) != before:
            raise ValueError("核验期间文件已变动")
        yield stream
        if _signature(path) != before:
            raise ValueError("核验期间文件已变动")


def _checksum(path: Path, size: int) -> str:
    """Match the source checksum without decoding pixels or following a replacement."""
    digest = hashlib.md5(usedforsecurity=False)
    with _checked_file(path, size) as stream:
        remaining = size
        while remaining:
            chunk = stream.read(min(remaining, 1024 * 1024))
            if not chunk:
                raise ValueError("核验期间文件已截断")
            digest.update(chunk)
            remaining -= len(chunk)
        if stream.read(1):
            raise ValueError("核验期间文件已变动")
    return digest.hexdigest()


def _complete_container(stream, fmt, size):
    # Some decoders accept e.g. a PNG missing its final IEND checksum.
    if fmt == "WEBP":
        stream.seek(4)
        return int.from_bytes(stream.read(4), "little") + 8 == size
    marker = {"JPEG": b"\xff\xd9", "PNG": b"\0\0\0\0IEND\xae\x42\x60\x82", "GIF": b";"}[fmt]
    if size < len(marker):
        return False
    stream.seek(size - len(marker))
    return stream.read(len(marker)) == marker


def _variant_reason(path: Path, size: int, post: dict, *, verify_quality: bool) -> str | None:
    """Require complete decoding. A JPEG size difference alone needs a later visual comparison."""
    ext = path.suffix[1:].lower()
    if ext == "jfif":
        ext = "jpg"
    fmt, remote = _FORMATS.get(ext), _FORMATS.get(post.get("file_ext"))
    width, height = post.get("width"), post.get("height")
    if (not fmt or not remote or not width or not height or not 0 < size <= _MAX_BYTES
            or ImageFile.LOAD_TRUNCATED_IMAGES):
        return None
    with _DECODERS, _checked_file(path, size) as stream:
        try:
            if not _complete_container(stream, fmt, size):
                return None
            stream.seek(0)
            with Image.open(stream, formats=[fmt]) as image:
                w, h = image.size
                if image.format != fmt or max(w, h) > 32768 or not 0 < w * h <= _PIXELS:
                    return None
                same_format_size = (fmt, w, h) == (remote, width, height)
                if same_format_size and not (verify_quality and fmt == "JPEG" and size != post["file_size"]):
                    return None
            _verify_image(stream, {"file_ext": ext, "width": w, "height": h})
        except (OSError, ValueError, EOFError, SyntaxError, IndexError, struct.error,
                Image.DecompressionBombError, Image.DecompressionBombWarning):
            return None
    if same_format_size:
        return (f"保留本地 JPEG {w}×{h}（{size} 字节），站点同尺寸 JPEG（{post['file_size']} 字节）"
                "可能压缩质量不同，补收前须核对画面")
    return f"保留本地 {fmt} {w}×{h}，可补收站点原图 {remote} {width}×{height}"


def _files(root: Path, *, is_target: bool, members=None, requested=None):
    # A subdirectory is a separate version. Never follow .lnk files or recurse.
    if not root.name:
        raise ValueError("不检查盘根目录")
    try:
        info = _local_stat(root)
    except FileNotFoundError:
        if not is_target:
            raise
        validate_target(root)
        return
    if stat.S_ISREG(info.st_mode) and _supported(root):
        yield root, info
        return
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError("版本路径不是图片或图片目录")
    with os.scandir(root) as entries:
        count = 0
        for entry in entries:
            if members is not None and entry.name.casefold() not in members:
                # Only an exact, requested Post may be recovered after a failed save.
                match = _POST.search(entry.name)
                if not is_target or not match or match[1].lstrip("0") not in requested:
                    continue
            path = root / entry.name
            if _supported(path):
                count += 1
                if members is None and count > _MAX_FILES:
                    raise ValueError("版本目录图片数量超出限制")
                yield path, entry.stat(follow_symlinks=False)


@dataclass
class _Evidence:
    post: dict
    registered: set[Path] = field(default_factory=set)
    albums: set[str] = field(default_factory=set)
    matches: set[Path] = field(default_factory=set)
    conflicts: set[Path] = field(default_factory=set)
    variants: dict[Path, str] = field(default_factory=dict)
    shared_owners: set[str] = field(default_factory=set)
    unbound: bool = False
    uncertain: bool = False
    elsewhere: bool = False

    def result(self, target: Path | None, incomplete: bool, *, inventory: bool):
        registered = bool(self.registered) if inventory else target in self.registered

        def row(status, reason, path=None):
            return {"status": status, "reason": reason, "path": str(path) if path else "",
                    "albumIds": sorted(self.albums)}

        if self.conflicts:
            return row("conflict", "本地文件与原图的编号、大小或 MD5 不符，保留原件", min(self.conflicts))
        if len(self.matches) > 1:
            return row("duplicate", f"在 {len(self.matches)} 处找到相同原图，请核对版本", min(self.matches))
        if self.matches:
            match, = self.matches
            if self.elsewhere:
                return row("elsewhere", "其他版本已有相同原图", match)
            if registered and not self.unbound:
                return row("present", "目标版本已登记，原图校验通过", match)
            if self.registered - {target}:
                return row("unverified", "其他版本已登记该编号，请核对归属后再补登记", match)
            if not self.uncertain and not incomplete:
                return row("unregistered", "目标中已有原图，可补登记", match)
        if self.uncertain or incomplete:
            return row("unverified", "存在离线、不可读或不安全的路径，无法完整核验")
        if not inventory and self.registered - {target}:
            return row("unverified", "其他版本已登记但未找到原图，请先核对原位置")
        if self.variants:
            path = min(self.variants)
            return row("variant_missing", self.variants[path], path)
        if registered:
            return row("registered_missing", "目标版本已登记，但原图缺失")
        return row("missing", "未发现已登记或已下载的原图")


def inspect_local(albums: list[dict], target: Path | None, posts: list[dict], *,
                  verify_quality: bool = False, inventory: bool = False, target_album_id=None) -> dict[int, dict]:
    """Check normalized posts in one pass. No target means a library-wide preview.

    Inventory checks each ID against its own registered roots in a single pass.
    It never selects a destination and must not be used to authorize a download.
    Enable verify_quality only when the caller compares JPEG pixels before publishing.
    """
    if target is not None:
        if inventory:
            raise ValueError("站点盘点不能指定下载目录")
        validate_target(target)
    evidence = {post["id"]: _Evidence(post) for post in posts}
    if not evidence:
        return {}
    ids = {str(number): number for number in evidence}
    by_size = defaultdict(lambda: defaultdict(list))
    for post in posts:
        by_size[post["file_size"]][post["md5"].lower()].append(post["id"])

    versions, memberships = {}, {}
    for album in albums:
        for version in album["variants"]:
            root = Path(version["path"])
            versions[root] = album["id"]
            if "fileNames" in version:
                memberships.setdefault(root, {}).update(
                    (name.casefold(), album["id"]) for name in version["fileNames"])
            base = yande_base(root)
            for value in version["yandePostIds"]:
                if value in ids:
                    record = evidence[ids[value]]
                    if base and base != root and root.name != yande_group(int(value)):
                        record.conflicts.add(root)
                    record.registered.add(root)
                    record.albums.add(album["id"])
                    if "fileNames" in version:
                        record.shared_owners.add(album["id"])
                        if target == root and target_album_id is not None and album["id"] != target_album_id:
                            record.uncertain = True
                            record.elsewhere = True
    if target is not None:
        versions.setdefault(target, None)
        if is_yande_dir(target):
            memberships.setdefault(target, {})

    incomplete = False
    for root, sole_owner in versions.items():
        members = memberships.get(root)
        base = yande_base(root)
        try:
            for path, info in _files(root, is_target=root == target, members=members, requested=ids):
                owner = sole_owner if members is None else members.get(path.name.casefold())
                foreign = (members is not None and owner is not None and root == target
                           and target_album_id is not None and owner != target_album_id)
                name = _POST.search(path.name)
                number = ids.get(name[1].lstrip("0")) if name else None
                if number and base and base != root and root.name != yande_group(number):
                    evidence[number].conflicts.add(path)
                    continue
                candidates = by_size.get(info.st_size, {})
                if number is None and not candidates:
                    continue
                if owner and number is not None:
                    evidence[number].albums.add(owner)
                try:
                    if _skip(info) or not stat.S_ISREG(info.st_mode):
                        raise ValueError("跳过链接、脱机和特殊文件")
                    digest = _checksum(path, info.st_size) if candidates else None
                    matches = candidates.get(digest, ())
                    if number is not None and number not in matches:
                        record = evidence[number]
                        # A match for a different Post or a different directory is still a conflict.
                        reason = None
                        if not matches and not foreign and (root == target or (inventory and root in record.registered)):
                            reason = _variant_reason(path, info.st_size, record.post, verify_quality=verify_quality)
                        if reason:
                            record.variants[path] = reason
                        else:
                            record.conflicts.add(path)
                except (OSError, ValueError):
                    if number is not None:
                        evidence[number].uncertain = True
                    for group in candidates.values():
                        for candidate in group:
                            evidence[candidate].uncertain = True
                    continue
                for candidate in matches:
                    record = evidence[candidate]
                    if owner:
                        record.albums.add(owner)
                    if name and number != candidate:
                        record.conflicts.add(path)
                        continue
                    record.matches.add(path)
                    if members is not None:
                        record.unbound |= owner is None
                        record.elsewhere |= foreign or bool(owner and record.shared_owners and
                                                            owner not in record.shared_owners)
                    if inventory:
                        record.elsewhere |= bool(record.registered) and root not in record.registered
                    elif root != target:
                        record.elsewhere = True
        except (OSError, ValueError):
            # No complete inventory means an absent file cannot prove a gap.
            incomplete = True
    return {number: record.result(target, incomplete, inventory=inventory) for number, record in evidence.items()}
