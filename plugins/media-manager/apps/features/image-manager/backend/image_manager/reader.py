"""Read the direct children of a registered version using scoped, opaque page handles."""
from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import re
import secrets
import stat
import struct
from threading import BoundedSemaphore, Lock, RLock

from PIL import Image, ImageOps

from work_catalog_yaml.persistence import atomic_write_bytes
from . import model, service, yaml_store
from .scan import _IMAGE_TYPES, _skip

_MAX_FILES = 10_000
_MAX_BYTES = 128 * 1024**2
_THUMB_EDGE = 320
_PREVIEW_EDGE = 4096
_DECODERS = BoundedSemaphore(2)
_LARGE_DECODE = RLock()
_STALE = "图集页面已失效或文件已变动，请重新打开阅读器"
_FORMATS = list(dict.fromkeys(_IMAGE_TYPES.values()))


def _check_local(path: Path):
    if not path.is_absolute() or ".." in path.parts or str(path).startswith(("//", "\\\\")):
        raise ValueError("仅支持本地绝对路径，不能使用共享目录或上级目录")
    if os.name == "nt":
        from ctypes import windll
        reserved = getattr(os.path, "isreserved", lambda part: Path(part).is_reserved())
        if (not re.fullmatch(r"[a-zA-Z]:", path.drive)
                or any(re.search(r'[<>:"|?*]|[. ]$', part) or reserved(part)
                       for part in path.parts[1:])
                or windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 5, 6)):
            raise ValueError("请检查本地磁盘是否在线，不能使用网络驱动器或设备路径")


def _local_stat(path: Path):
    _check_local(path)
    for component in (*reversed(path.parents), path):
        info = component.lstat()
        if _skip(info):
            raise ValueError("图集不支持链接、联接或离线文件")
    return info


def _natural_key(path: Path):
    return tuple(int(s) if i % 2 else s.casefold()
                 for i, s in enumerate(re.split(r"([0-9]+)", path.name))), path.name


def _supported(path):
    return path.suffix[1:].lower() in _IMAGE_TYPES


def list_files(variant: dict) -> list[Path]:
    """No recursion: a subdirectory may be a distinct registered version."""
    root = Path(variant["path"])
    try:
        info = _local_stat(root)
        if "fileNames" not in variant and stat.S_ISREG(info.st_mode) and _supported(root):
            return [root]
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("本地版本应为图片目录或受支持的图片文件")
        files = []
        if "fileNames" in variant:
            # A shared folder may have many more files than the reader limit.
            # Resolve only this album's explicit, bounded membership.
            for name in model.shared_file_names(variant["fileNames"]):
                file = root / name
                try:
                    info = file.lstat()
                except FileNotFoundError:
                    continue
                if not _skip(info) and stat.S_ISREG(info.st_mode):
                    files.append(file)
        else:
            with os.scandir(root) as entries:
                for entry in entries:
                    file = root / entry.name
                    if not _supported(file):
                        continue
                    info = entry.stat(follow_symlinks=False)
                    if _skip(info) or not stat.S_ISREG(info.st_mode):
                        continue
                    files.append(file)
                    if len(files) > _MAX_FILES:
                        raise ValueError(f"一个版本最多支持 {_MAX_FILES} 张图片，请分目录登记")
        if not files:
            raise ValueError("版本目录下没有可读取的本地图片，请检查目录或切换版本")
        return sorted(files, key=_natural_key)
    except OSError as exc:
        raise ValueError("无法读取图集，请检查磁盘、目录或文件权限") from exc


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _signature(path: Path):
    info = _local_stat(path)
    if not stat.S_ISREG(info.st_mode) or not _supported(path):
        raise ValueError("版本文件不是受支持的普通图片")
    return _identity(info)


@contextmanager
def _picture(path: Path, signature):
    if not 0 < signature[2] <= _MAX_BYTES:
        raise ValueError("图集图片为空或超过 128 MiB")
    try:
        with path.open("rb") as stream:
            # On Windows, st_ctime_ns from fstat may differ from the path's lstat.
            if _identity(os.fstat(stream.fileno()))[:4] != signature[:4] or _signature(path) != signature:
                raise ValueError(_STALE)
            with Image.open(stream, formats=_FORMATS) as image:
                if max(image.size) > 32768 or image.width * image.height > 89_478_485:
                    raise ValueError("图片尺寸超过安全上限")
                yield image, stream
            if _signature(path) != signature:
                raise ValueError(_STALE)
    except (OSError, EOFError, SyntaxError, IndexError, struct.error,
            Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ValueError("图片不可读、已损坏或尺寸过大，请检查本地文件") from exc


def _oversized(path, signature):
    if _IMAGE_TYPES[path.suffix[1:].lower()] not in ("JPEG", "PNG"):
        return None
    from . import large_image
    size = large_image.probe(path)
    if _signature(path) != signature:
        raise ValueError(_STALE)
    return size


def _large_preview(path, signature, edge):
    from . import large_image
    with _LARGE_DECODE:
        if _signature(path) != signature:
            raise ValueError(_STALE)
        payload = large_image.render(path, edge)
    if _signature(path) != signature:
        raise ValueError(_STALE)
    return payload


def dimensions(path: Path) -> tuple[int, int]:
    with _DECODERS:
        signature = _signature(path)
        if size := _oversized(path, signature):
            return size
        with _picture(path, signature) as (image, _):
            return image.size


def _jpeg(image, *, quality, comment=b""):
    if image.has_transparency_data:
        rgba = image.convert("RGBA")
        image = Image.new("RGB", rgba.size, "white")
        image.paste(rgba, mask=rgba.getchannel("A"))
    elif image.mode != "RGB":
        image = image.convert("RGB")
    target = BytesIO()
    image.save(target, "JPEG", quality=quality, comment=comment)
    return target.getvalue()


def _preview(path: Path, signature, edge: int, *, comment=b""):
    if _oversized(path, signature):
        data = _large_preview(path, signature, edge)
        if not comment:
            return data
        # Insert a JPEG COM marker without re-encoding the scaled pixels.
        return data[:2] + b"\xff\xfe" + struct.pack(">H", len(comment) + 2) + comment + data[2:]
    with _picture(path, signature) as (image, _):
        image.thumbnail((edge, edge), Image.Resampling.LANCZOS)
        ImageOps.exif_transpose(image, in_place=True)
        return _jpeg(image, quality=85 if comment else 90, comment=comment)


def render_cover(path: Path) -> bytes:
    with _DECODERS:
        return _preview(path, _signature(path), 900)


def _cache_path(path: Path, edge: int):
    # One replaceable JPEG per local path, even after edits or a cache schema change.
    directory = service._path().parent
    try:
        for part in (("cache",) if edge == _THUMB_EDGE else ("cache", "preview")):
            directory /= part
            directory.mkdir(parents=True, exist_ok=True)
            if not stat.S_ISDIR(_local_stat(directory).st_mode):
                raise ValueError("图集缓存路径不是本地目录")
        name = sha256(os.fsencode(os.path.normcase(path))).hexdigest() + ".jpg"
        target = directory / name
        try:
            info = _local_stat(target)
        except FileNotFoundError:
            return target
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("图集缓存目标不是普通文件")
        return target
    except OSError as exc:
        raise ValueError("请检查图集缓存目录和访问权限") from exc


def _cached(target, stamp, edge):
    limit = 256 * 1024 if edge == _THUMB_EDGE else 32 * 1024**2
    try:
        with target.open("rb") as stream:
            payload = stream.read(limit + 1)
        if len(payload) > limit:
            return None
        with Image.open(BytesIO(payload), formats=["JPEG"]) as image:
            if image.info.get("comment") == stamp and max(image.size) <= edge:
                image.load()
                return payload
    except FileNotFoundError:
        return None
    except (OSError, ValueError, EOFError, SyntaxError, IndexError, struct.error,
            Image.DecompressionBombError, Image.DecompressionBombWarning):
        # A truncated or unreadable cache entry is rebuilt from the source.
        return None


def _cached_preview(path, signature, edge):
    target = _cache_path(path, edge)
    stamp = sha256(repr(("thumb-v1", edge, target.name, signature)).encode()).hexdigest().encode()
    payload = _cached(target, stamp, edge)
    if _signature(path) != signature:
        raise ValueError(_STALE)
    if not payload:
        payload = _preview(path, signature, edge, comment=stamp)
        atomic_write_bytes(target, payload)
    return payload


def thumbnail(path: Path) -> bytes:
    with _DECODERS:
        return _cached_preview(path, _signature(path), _THUMB_EDGE)


@dataclass(frozen=True)
class _Page:
    catalog: Path
    album_id: str
    index: int
    version_path: str
    path: Path
    signature: tuple
    shared: bool


_pages: OrderedDict[str, _Page] = OrderedDict()
_lock = Lock()


@lru_cache(maxsize=1)
def _version_paths(catalog, digest):
    # Keep only the latest validated ID-to-path map. Each request still checks
    # the catalog bytes, including edits made outside the running process.
    raw, albums = service._read(catalog)
    if digest != service._revision(raw):
        raise ValueError("图集列表已变更，请刷新后再试")
    return {(item["id"], i): version["path"]
            for item in albums for i, version in enumerate(item["variants"])}


def _variant(catalog, album_id, index, revision):
    if not isinstance(album_id, str) or type(index) is not int or index < 0:
        raise ValueError("请指定有效的图集和版本")
    marker = service._marker(catalog)
    if marker is None:
        raise ValueError(_STALE)
    identities, _ = service._manifest(marker)
    if identities is not None:
        if album_id not in identities:
            raise ValueError(_STALE)
        if revision is None:
            # Opaque page tokens recheck only the requested album on every
            # thumbnail. Opening a reader or saving a cover checks the full revision.
            row = yaml_store.read_member(catalog, album_id)
        else:
            state = service.list_albums({})
            if state["revision"] != revision:
                raise ValueError("图集列表已变更，请刷新后再试")
            row = next((a for a in state["albums"] if a["id"] == album_id), None)
        if not row or index >= len(row["variants"]):
            raise ValueError(_STALE)
        return row["variants"][index]
    digest = service._revision(marker)
    if revision is not None and revision != digest:
        raise ValueError("图集列表已变更，请刷新后再试")
    path = _version_paths(catalog, digest).get((album_id, index))
    if not path:
        raise ValueError("图集或本地版本已不存在，请刷新后再试")
    return {"path": path}


def open_album(body):
    if (not isinstance(body, dict) or set(body) != {"albumId", "variantIndex", "revision"}
            or not isinstance(body["revision"], str)):
        raise ValueError("请指定图集、版本和当前列表修订号")
    catalog = service._path()
    album_id, index = body["albumId"], body["variantIndex"]
    variant = _variant(catalog, album_id, index, body["revision"])
    from . import fingerprints
    details = fingerprints.read(catalog, album_id, variant)
    session, pages = {}, []
    for path in list_files(variant):
        key = secrets.token_hex(32)
        signature = _signature(path)
        session[key] = _Page(catalog, album_id, index, variant["path"], path, signature, "fileNames" in variant)
        prefix = f"/api/image-manager/page/{key}/"
        item = {"name": path.name, "thumbnailUrl": prefix + "thumb", "imageUrl": prefix + "original"}
        info = details.get(path.name)
        if info and (info["bytes"], info["mtimeNs"]) == signature[2:4]:
            item.update({k: info[k] for k in ("md5", "format", "width", "height", "sameImageAs") if k in info})
        try:
            if _oversized(path, signature):
                item["previewOnly"] = True
        except (OSError, ValueError) as exc:
            # Keep bad pages in position so the rest of the album remains readable.
            item["error"] = str(exc)
        pages.append(item)
    with _lock:
        _pages.update(session)
        while len(_pages) > 2 * _MAX_FILES:
            _pages.popitem(last=False)
    return {"pages": pages}


def _lookup(key, revision=None):
    with _lock:
        page = _pages.get(key) if isinstance(key, str) else None
    if not page or page.catalog != service._path():
        raise ValueError(_STALE)
    variant = _variant(page.catalog, page.album_id, page.index, revision)
    try:
        if (variant["path"] != page.version_path or page.shared != ("fileNames" in variant)
                or page.shared and page.path.name not in variant["fileNames"]
                or _signature(page.path) != page.signature):
            raise ValueError(_STALE)
    except OSError as exc:
        raise ValueError(_STALE) from exc
    return page


def page_path(key: str, album_id: str, variant_index: int, revision: str) -> Path:
    if not isinstance(revision, str) or type(variant_index) is not int:
        raise ValueError(_STALE)
    page = _lookup(key, revision)
    if page.album_id != album_id or page.index != variant_index:
        raise ValueError("该页面不属于当前图集版本")
    return page.path


def read_page(key, kind):
    if kind not in ("thumb", "original"):
        raise ValueError("不支持的图集页面类型")
    with _DECODERS:
        page = _lookup(key)
        if kind == "thumb":
            return _cached_preview(page.path, page.signature, _THUMB_EDGE), "image/jpeg"
        if _oversized(page.path, page.signature):
            with _LARGE_DECODE:
                return _cached_preview(page.path, page.signature, _PREVIEW_EDGE), "image/jpeg"
        with _picture(page.path, page.signature) as (image, stream):
            if image.format == "TIFF":
                return _jpeg(ImageOps.exif_transpose(image), quality=95), "image/jpeg"
            stream.seek(0)
            data = stream.read(page.signature[2] + 1)
            if len(data) != page.signature[2]:
                raise ValueError(_STALE)
            mime = Image.MIME.get(image.format)
            if not mime or not mime.startswith("image/"):
                raise ValueError("此图片编码暂不支持阅读")
            return data, mime
