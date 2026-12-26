"""Disposable search cache. Never used for source ownership or write decisions."""
from __future__ import annotations

from dataclasses import fields
import hashlib
import json
import os
import stat
import struct

from work_catalog_yaml.persistence import atomic_write_bytes

from .model import MAX_ENTITY_BYTES, entity_id
from .repository import safe_path

# Bump when either the summary projection or the file fingerprint changes.
VERSION = 1
MAX_CACHE_BYTES = 128 * 1024**2


def _windows_files(root):
    """Read ChangeTime and FileId in batches, without opening each YAML.

    On Windows st_ctime is creation time. LastWriteTime alone cannot catch
    same-length edits by programs that restore the original modification time.
    """
    import ctypes
    from ctypes import wintypes

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    create = api.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    query = api.GetFileInformationByHandleEx
    query.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    query.restype = wintypes.BOOL
    close = api.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    # FILE_ID_BOTH_DIR_INFO through FileId; UTF-16 FileName follows.
    header = struct.Struct("<I4xq8xqqq8xII32xQ")
    buffer = ctypes.create_string_buffer(64 * 1024)
    # FILE_LIST_DIRECTORY; share read/write/delete; OPEN_EXISTING;
    # FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT.
    handle = create(str(root), 1, 7, None, 3, 0x02200000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        while query(handle, 10, buffer, len(buffer)):  # FileIdBothDirectoryInfo
            offset = 0
            while True:
                if offset + header.size > len(buffer):
                    raise OSError("人物目录返回了不完整的文件信息")
                step, created, written, changed, size, attributes, length, file_id = header.unpack_from(buffer, offset)
                start = offset + header.size
                if length % 2 or start + length > len(buffer) or (step and step < header.size + length):
                    raise OSError("人物目录返回了无效的文件名长度")
                name = buffer[start:start + length].decode("utf-16-le", "surrogatepass")
                if name.casefold().endswith(".yaml"):
                    if attributes & (stat.FILE_ATTRIBUTE_DIRECTORY | stat.FILE_ATTRIBUTE_REPARSE_POINT):
                        raise ValueError(f"人物记录不是普通文件或为链接：{name}")
                    yield name, (size, file_id, created, written, changed) if changed and file_id else (size,)
                if not step:
                    break
                offset += step
        error = ctypes.get_last_error()
        if error != 18:  # ERROR_NO_MORE_FILES
            raise ctypes.WinError(error)
    finally:
        close(handle)


def _portable_files(root):
    with os.scandir(root) as entries:
        for entry in entries:
            if not os.path.normcase(entry.name).endswith(".yaml"):
                continue
            info = entry.stat(follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError(f"人物记录不是普通文件或为链接：{entry.name}")
            # Without a reliable change token always re-read the source.
            yield entry.name, ((info.st_size, info.st_ino, info.st_dev, info.st_mtime_ns, info.st_ctime_ns)
                               if os.name != "nt" and info.st_ino else (info.st_size,))


def snapshot(root, maximum, byte_limit):
    """Return bounded file metadata, dropping partial results on enumeration failure."""
    def collect(files):
        stamps, total = {}, 0
        for name, stamp in files:
            identity = entity_id(name[:-5])
            if identity in stamps:
                raise ValueError("人物目录包含重复文件名，请刷新")
            if len(stamps) >= maximum:
                raise ValueError("人员库记录数量超过安全扫描上限")
            if not 0 <= stamp[0] <= MAX_ENTITY_BYTES:
                raise ValueError(f"人物记录超过安全大小限制：{identity}")
            total += stamp[0]
            if total > byte_limit:
                raise ValueError("人员库资料超过安全扫描大小上限")
            stamps[identity] = stamp
        return stamps

    if not root.exists():
        return {}
    if os.name == "nt":
        try:
            return collect(_windows_files(root))
        except OSError:
            # Filesystems without FileIdBothDirectoryInfo get a full content check.
            return collect(_portable_files(root))
    return collect(_portable_files(root))


def cache_path(repository):
    return safe_path(repository.root / "cache" / "people-browse.idx")


def _key(repository):
    return hashlib.sha256(os.fsencode(os.path.normcase(str(repository.root)))).hexdigest()


def load(repository, summary_type, max_rows):
    path = cache_path(repository)
    if not path.is_file():
        return None
    with path.open("rb") as stream:
        checksum = stream.readline(66)
        data = stream.read(MAX_CACHE_BYTES + 1)
    if len(data) > MAX_CACHE_BYTES or checksum != hashlib.sha256(data).hexdigest().encode() + b"\n":
        raise ValueError("索引摘要校验失败")
    version, key, entries = json.loads(data)
    if version != VERSION or key != _key(repository):
        return None
    if not isinstance(entries, list) or len(entries) > max_rows:
        raise ValueError("索引记录数量无效")
    stamps, summaries = {}, {}
    for stamp, values in entries:
        if not isinstance(stamp, list) or len(stamp) not in (1, 5) or any(type(n) is not int for n in stamp):
            raise ValueError("索引文件标识无效")
        summary = summary_type.from_cache(values)
        if summary.identity in summaries:
            raise ValueError("索引中有重复人物")
        stamps[summary.identity] = tuple(stamp)
        summaries[summary.identity] = summary
    return stamps, summaries


def save(repository, stamps, summaries):
    keys = [field.name for field in fields(next(iter(summaries.values())))] if summaries else []
    entries = [(stamps[key], [getattr(row, k) for k in keys]) for key, row in summaries.items()]
    data = json.dumps([VERSION, _key(repository), entries], ensure_ascii=False, separators=(",", ":")).encode()
    if len(data) > MAX_CACHE_BYTES:
        raise ValueError("人物索引超过缓存大小限制")
    atomic_write_bytes(cache_path(repository), hashlib.sha256(data).hexdigest().encode() + b"\n" + data)
