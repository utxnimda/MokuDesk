"""Versioned, append-only collection receipts. A write replaces just the tail page."""
from __future__ import annotations

import hashlib
import json
import re
import stat
from pathlib import Path

from work_catalog_yaml.layout import feature_data_root, workspace_root
from work_catalog_yaml.persistence import FileWrite, commit_file_writes

SITE = "yande.re"
MAX_ID = 2_147_483_647
KINDS = ("pool", "post")
DECISIONS = ("undecided", "collect", "follow", "later", "ignore")
STATES = ("unknown", "registered", "complete", "partial", "missing", "unavailable",
          "offline", "conflict", "unregistered", "failed")
ACTIONS = ("import_legacy", "decision", "scan", "mark_checked", "reset_checked")
_PAGE_BYTES = 4 * 1024**2
_PAGE_COUNT = 128


def plain(path: Path, *, directory=False):
    """Only allow fixed, local workspace paths, including the lock and old ledger."""
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(info.st_mode) or
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("站点数据路径不能经过链接或联接")
        expect_dir = part != path or directory
        if not (stat.S_ISDIR if expect_dir else stat.S_ISREG)(info.st_mode):
            raise ValueError("站点数据路径类型异常，请检查工作区")
    return path


def root():
    path = plain(feature_data_root("site-collection") / SITE, directory=True)
    plain(path / ".nimda-catalog.lock")
    return path


def legacy_path():
    return plain(workspace_root() / "data" / "source" / "Image" / "yande.re搜集情况.txt")


def pages(folder):
    if not folder.exists():
        return ()
    result = []
    for file in sorted(folder.glob("*.json")):
        if file.name != f"{len(result) + 1:08}.json":
            raise ValueError("站点收集记录分段缺失或名称异常，请检查数据仓")
        s = plain(file).stat()
        if s.st_size > _PAGE_BYTES:
            raise ValueError("站点收集记录分段超过限制")
        result.append((file, s.st_mtime_ns, s.st_size, s.st_ino))
    return tuple(result)


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("站点记录包含重复字段")
    return obj


def decode(raw, number, previous):
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        if (set(doc) == {"schema_version", "site", "page", "previous", "events"}
                and type(doc["schema_version"]) is int and doc["schema_version"] == 1
                and doc["site"] == SITE and doc["page"] == number and doc["previous"] == previous
                and isinstance(doc["events"], list) and 0 < len(doc["events"]) <= _PAGE_COUNT):
            return doc["events"]
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError(f"第 {number} 段站点记录解析失败，请检查数据仓") from exc
    raise ValueError(f"第 {number} 段站点记录版本、顺序或内容异常")


def read(file):
    with plain(file).open("rb") as stream:
        raw = stream.read(_PAGE_BYTES + 1)
    if len(raw) > _PAGE_BYTES:
        raise ValueError("站点收集记录分段超过限制")
    return raw


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def append(folder, hashes, event):
    # Keep old lines byte-identical in Git. A full page is sealed by the next page's previous hash.
    n = len(hashes)
    raw = read(folder / f"{n:08}.json") if n else None
    if raw and digest(raw) != hashes[-1]:
        raise ValueError("站点记录已变更，请重新预览")
    previous = hashes[-2] if n > 1 else ""
    events = decode(raw, n, previous) if raw else []
    line = encode(event)

    def build():
        head = encode(dict(schema_version=1, site=SITE, page=n, previous=previous))
        body = ",\n".join([*(encode(e) for e in events), line])
        return (head[:-1] + ',"events":[\n' + body + '\n]}\n').encode("utf-8")

    if not raw or len(events) == _PAGE_COUNT or len(build()) > _PAGE_BYTES:
        n += 1
        previous = hashes[-1] if hashes else ""
        events, raw = [], None
    data = build()
    if len(data) > _PAGE_BYTES:
        raise ValueError("站点记录过大，请缩小本次核对范围")
    path = plain(folder / f"{n:08}.json")
    commit_file_writes([FileWrite(path, data, raw)])


def combine(intervals, start, end, *, remove=False):
    """Union or subtract an inclusive interval without enumerating IDs."""
    out = []
    for a, b in intervals:
        if b < start or end < a:
            out.append((a, b))
        else:
            if a < start:
                out.append((a, start - 1))
            if b > end:
                out.append((end + 1, b))
    if not remove:
        out.append((start, end))
    result = []
    for a, b in sorted(out):
        if result and a <= result[-1][1] + 1:
            result[-1] = (result[-1][0], max(result[-1][1], b))
        else:
            result.append((a, b))
    return result


def compact(text, limit):
    return re.sub(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff\u202a-\u202e\u2066-\u2069]", " ", text).strip()[:limit]
