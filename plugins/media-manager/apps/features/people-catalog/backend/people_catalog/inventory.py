"""Bounded, content-checked index of people YAMLs.

Keep just the search and source keys in memory, never the full library of
portraits, summaries, variants or source evidence. Full records are reopened
and checked against their captured content hash when needed.
"""
from __future__ import annotations

from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
from itertools import islice
import os
import stat
import threading
import unicodedata
import weakref

from . import browse_index, localization, taxonomy
from .model import MAX_ENTITY_BYTES, entity_id
from .repository import MAX_PEOPLE, MAX_PEOPLE_BYTES, decode_entity, safe_path


SMALL_LIBRARY = 512
_lock = threading.Lock()
_last = None
_browse_lock = threading.Lock()
_browse_last = None


def large(repository):
    return sum(1 for _ in islice(safe_path(repository.root / "db").glob("*.yaml"), SMALL_LIBRARY + 1)) > SMALL_LIBRARY


@dataclass(frozen=True, slots=True)
class Summary:
    identity: str
    digest: str
    type: str
    kind: str
    name: str
    name_cn: str
    names: tuple
    category: str
    reality: str
    subtype: str
    sources: tuple
    merged_into: str
    role_actor_ids: tuple
    voice_ids: tuple

    @classmethod
    def from_cache(cls, values):
        if not isinstance(values, list):
            raise ValueError("人物索引条目格式无效")
        row = cls(*values)
        entity_id(row.identity)
        if (not all(isinstance(v, str) for v in (row.digest, row.type, row.kind, row.name, row.name_cn,
                                                  row.category, row.reality, row.subtype, row.merged_into))
                or len(row.digest) != 64 or not all(c in "0123456789abcdef" for c in row.digest)
                or not all(isinstance(group, list) and all(isinstance(v, str) for v in group)
                           for group in (row.names, row.role_actor_ids, row.voice_ids))
                or not isinstance(row.sources, list)
                or not all(isinstance(ref, list) and len(ref) == 3 and all(isinstance(v, str) for v in ref)
                           for ref in row.sources)):
            raise ValueError("人物索引摘要格式无效")
        return cls(row.identity, row.digest, row.type, row.kind, row.name, row.name_cn, tuple(row.names),
                   row.category, row.reality, row.subtype, tuple(map(tuple, row.sources)), row.merged_into,
                   tuple(row.role_actor_ids), tuple(row.voice_ids))

    @classmethod
    def project(cls, row, digest):
        local = localization.project(row)
        names = dict.fromkeys(unicodedata.normalize("NFKC", value).casefold().strip()
            for value in (row["name"], row.get("name_cn"), *row.get("aliases", []),
                          *local["name"].values(), *(v for values in local["aliases"].values() for v in values))
            if value and value.strip())
        category = taxonomy.project(row)
        return cls(row["id"], digest, row["type"], row.get("kind", ""), row["name"], row.get("name_cn", ""),
                   tuple(names), category["category"], category["reality"], category["subtype"],
                   tuple((s["provider"], s["entity_type"], s["external_id"]) for s in row.get("source_refs", [])),
                   row.get("merged_into", ""), tuple(origin["actor_id"] for origin in row.get("role_origins", [])),
                   tuple(actor["person_id"] for actor in row.get("voice_actors", [])))


class IndexedRows(Mapping):
    """Mapping with cheap key iteration, explicit summaries and lazy values."""

    def __init__(self, repository, summaries, overrides=None, *, index_stats=None):
        self.repository = repository
        self.summaries = summaries
        self.overrides = overrides or {}
        self.index_stats = index_stats

    def overlay(self, rows):
        summaries = {**self.summaries, **{k: Summary.project(v, "") for k, v in rows.items()}}
        return IndexedRows(self.repository, summaries, {**self.overrides, **rows})

    def __iter__(self):
        return iter(self.summaries)

    def __len__(self):
        return len(self.summaries)

    def __contains__(self, identity):
        return identity in self.summaries

    def __getitem__(self, identity):
        if identity in self.overrides:
            return self.overrides[identity]
        summary = self.summaries[identity]
        content = self.repository._bytes(identity)
        if content is None or hashlib.sha256(content).hexdigest() != summary.digest:
            raise ValueError("人物资料在读取期间已变化，请刷新")
        return decode_entity(identity, content)


def _read_entry(entry):
    identity = entity_id(entry.name[:-5])
    # On Windows DirEntry.stat can retain the initial directory listing.
    # Recheck just before opening, even late in a large cold scan.
    info = os.lstat(entry)
    if (not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or info.st_size > MAX_ENTITY_BYTES):
        raise ValueError(f"人物记录不是普通文件、为链接或超过安全大小限制：{identity}")
    with open(entry, "rb") as stream:
        content = stream.read(info.st_size + 1)
    if len(content) != info.st_size:
        raise ValueError("人物数据库扫描期间文件已变化，请刷新")
    return identity, content, hashlib.sha256(content).hexdigest()


def _read_entries(paths, cold):
    if not cold or len(paths) <= SMALL_LIBRARY:
        yield from map(_read_entry, paths)
        return
    # Cold file opens dominate on Windows. Avoid queuing the entire library
    # or holding unbounded file contents while the main thread validates rows.
    with ThreadPoolExecutor(max_workers=12, thread_name_prefix="people-index") as pool:
        for start in range(0, len(paths), 48):
            yield from pool.map(_read_entry, paths[start:start + 48])


def _files(repository, maximum, *, cold=False):
    root = safe_path(repository.root / "db")
    if not root.exists():
        return
    with os.scandir(root) as entries:
        paths = list(islice((entry for entry in entries if os.path.normcase(entry.name).endswith(".yaml")), maximum + 1))
    if len(paths) > maximum:
        raise ValueError("人员库记录数量超过安全扫描上限")
    total = 0
    paths.sort(key=lambda entry: entry.name)
    for identity, content, digest in _read_entries(paths, cold):
        total += len(content)
        if total > MAX_PEOPLE_BYTES:
            raise ValueError("人员库资料超过安全扫描大小上限")
        yield identity, content, digest
    safe_path(root)


def versions(repository):
    return {identity: digest for identity, _, digest in _files(repository, MAX_PEOPLE)}


def _watch_directory(root):
    """One-shot signal for paging on Windows. A failed watch forces a full scan."""
    if os.name != "nt" or not root.is_dir():
        return None
    import ctypes
    from ctypes import wintypes

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    first = api.FindFirstChangeNotificationW
    first.argtypes = (wintypes.LPCWSTR, wintypes.BOOL, wintypes.DWORD)
    first.restype = wintypes.HANDLE
    wait = api.WaitForSingleObject
    wait.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    wait.restype = wintypes.DWORD
    close = api.FindCloseChangeNotification
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    info = root.stat()
    # File/dir names, attributes, sizes, last writes, creation and security.
    handle = first(str(root), False, 0x01 | 0x02 | 0x04 | 0x08 | 0x10 | 0x40 | 0x100)
    if not handle or handle == wintypes.HANDLE(-1).value:
        return None

    def unchanged():
        return os.path.samestat(info, root.stat()) and wait(handle, 0) == 0x102  # WAIT_TIMEOUT

    weakref.finalize(unchanged, close, handle)
    return unchanged


def _browse(repository, maximum, progress, rebuild):
    """Only the read-only browser may use durable summaries. The DB owns all records."""
    global _browse_last
    root = safe_path(repository.root / "db")
    previous = _browse_last if _browse_last and _browse_last[0] == repository.root else None
    if previous and not rebuild:
        _, old_stamps, old_rows, unchanged = previous
        if (unchanged and root.is_dir() and unchanged() and len(old_rows) <= maximum
                and sum(stamp[0] for stamp in old_stamps.values()) <= MAX_PEOPLE_BYTES):
            return IndexedRows(repository, old_rows, index_stats={
                "mode": "memory", "total": len(old_rows), "reused": len(old_rows),
                "updated": 0, "removed": 0, "persisted": True})

    watch = _watch_directory(root)
    stamps = browse_index.snapshot(root, maximum, MAX_PEOPLE_BYTES)
    warning = ""
    cached = None
    if not rebuild:
        if previous:
            cached = previous[1:3]
        else:
            try:
                cached = browse_index.load(repository, Summary, MAX_PEOPLE)
            except (OSError, ValueError, TypeError, RecursionError) as exc:
                warning = f"旧人物索引无法使用，已重新读取原始资料（{type(exc).__name__}）"
    before, summaries = cached or ({}, {})
    changed = [identity for identity, stamp in stamps.items()
               if len(stamp) == 1 or before.get(identity) != stamp]
    removed = len(before.keys() - stamps.keys())
    changed.sort()
    paths = [root / (identity + ".yaml") for identity in changed]
    rows = {key: summaries[key] for key in stamps if key in summaries}
    for n, (identity, content, digest) in enumerate(_read_entries(paths, cold=True), 1):
        if len(content) != stamps[identity][0]:
            raise ValueError("人物记录在读取期间已变化，请刷新本地列表")
        rows[identity] = Summary.project(decode_entity(identity, content), digest)
        if progress and n % 1000 == 0:
            progress(n)
    safe_path(root)
    if (watch and not watch()) or (not watch and stamps != browse_index.snapshot(root, maximum, MAX_PEOPLE_BYTES)):
        raise ValueError("人员库在建立索引时发生变化，请刷新本地列表")
    stats = {"mode": "incremental" if cached else "full", "total": len(stamps),
             "reused": len(stamps) - len(changed), "updated": len(changed),
             "removed": removed, "persisted": True}
    if not cached or changed or removed:
        try:
            browse_index.save(repository, stamps, rows)
        except (OSError, ValueError) as exc:
            if rebuild:
                raise ValueError(f"无法保存人物索引，请检查缓存目录和磁盘空间：{exc}") from exc
            warning = f"人物索引未保存，下次需重新核对，请检查缓存目录和磁盘空间（{type(exc).__name__}）"
            stats["persisted"] = False
    if warning:
        stats["warning"] = warning
    _browse_last = (repository.root, stamps, rows, watch) if stats["persisted"] else None
    return IndexedRows(repository, rows, index_stats=stats)


def capture(repository, *, maximum=MAX_PEOPLE, progress=None, browsing=False, rebuild=False):
    global _last
    if browsing:
        with _browse_lock:
            return _browse(repository, maximum, progress, rebuild)
    if rebuild:
        raise ValueError("仅浏览索引允许全量重建")
    # Source ownership and write-time CAS never consult the browse cache,
    # even if a cached row claims a matching content digest.
    with _lock:
        previous = _last[1] if _last and _last[0] == repository.root else {}
    summaries = {}
    for identity, content, digest in _files(repository, maximum, cold=not previous):
        summary = previous.get(identity)
        if summary is None or summary.digest != digest:
            summary = Summary.project(decode_entity(identity, content), digest)
        summaries[identity] = summary
        if progress and len(summaries) % 1000 == 0:
            progress(len(summaries))
    with _lock:
        _last = (repository.root, summaries)
    return IndexedRows(repository, summaries)
