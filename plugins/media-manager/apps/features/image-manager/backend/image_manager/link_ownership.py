"""Receipts for links published by this feature. Matching legacy links stay unmanaged."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import struct
from uuid import uuid4

from work_catalog_yaml.persistence import atomic_write_bytes

from . import link_views, reader, scan, service, year_index


_MAX_BYTES = 32 * 1024**2
_BAD = "图集索引归属缓存格式或路径异常，请检查 cache/link-index-v1.json"
LINK_ERRORS = (ValueError, OSError, struct.error)


def _cache():
    return service._path().parent / "cache" / "link-index-v1.json"


def _valid(relative, row):
    if not isinstance(row, dict) or set(row) != {"kind", "title", "target", "post", "proof"}:
        return False
    parts = relative.split("/")
    kind, post = row["kind"], row["post"]
    if (not 3 <= len(parts) <= 5 or not relative.endswith(".lnk")
            or any(not name or name != link_views.component(name, 255) for name in parts)
            or not isinstance(row["title"], str) or not isinstance(row["target"], str)
            or not Path(row["target"]).is_absolute() or ".." in Path(row["target"]).parts
            or not isinstance(row["proof"], str) or not re.fullmatch("[a-f0-9]{64}", row["proof"])):
        return False
    if kind == "Post":
        return (parts[:3] == ["Site", "yande.re", "Post"] and len(parts) == 5
                and type(post) is int and 1 <= post <= 2147483647 and parts[-1].startswith(f"[{post:06d}] "))
    return (kind in link_views.DEFAULT_KINDS and parts[0] == kind and post is None
            and [part.lower() for part in parts[:3]] != ["site", "yande.re", "post"])


def read(root):
    path = _cache()
    try:
        info = reader._local_stat(path)
    except FileNotFoundError:
        return {}
    if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_BYTES:
        raise ValueError(_BAD)
    try:
        with path.open("rb") as stream:
            data = json.loads(stream.read(_MAX_BYTES + 1), object_pairs_hook=service._unique_fields)
    except (ValueError, RecursionError) as exc:
        raise ValueError(_BAD) from exc
    if (not isinstance(data, dict) or set(data) != {"schema_version", "root", "entries"}
            or type(data["schema_version"]) is not int or data["schema_version"] != 1
            or data["root"] != str(root) or not isinstance(data["entries"], dict)
            or not all(_valid(key, row) for key, row in data["entries"].items())):
        raise ValueError(_BAD)
    entries = {root / name: row for name, row in data["entries"].items()}
    if len(entries) != len(data["entries"]):
        raise ValueError(_BAD)
    return entries


def write(root, entries):
    payload = {link.relative_to(root).as_posix(): row for link, row in entries.items()}
    raw = json.dumps(dict(schema_version=1, root=str(root), entries=payload),
                     ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > _MAX_BYTES or not all(_valid(key, row) for key, row in payload.items()):
        raise ValueError(_BAD)
    path = _cache()
    path.parent.mkdir(exist_ok=True)
    year_index._directory(path.parent)
    atomic_write_bytes(path, raw)


def proof(path, target):
    """Include identity, not just content: a restored copy isn't ours to delete."""
    info = reader._local_stat(path)
    if (not stat.S_ISREG(info.st_mode) or not info.st_ino or info.st_nlink != 1
            or not 0 < info.st_size <= 65536 or scan.local_link_target(path) != Path(target)):
        raise ValueError("快捷方式文件或指向已改变")
    with path.open("rb") as stream:
        data = stream.read(65537)
    if len(data) != info.st_size or reader._identity(reader._local_stat(path)) != reader._identity(info):
        raise ValueError("快捷方式校验时有变化")
    return sha256(repr(reader._identity(info)[:4]).encode() + data).hexdigest()


def verify(path, entry):
    if proof(path, entry["target"]) != entry["proof"]:
        raise ValueError("链接已被修改或替换")
    target = Path(entry["target"])
    if entry["kind"] == "Post":
        reader._signature(target)
    else:
        year_index._directory(target)


def stale(entries, wanted, kinds, post_range):
    for link, entry in entries.items():
        if (link in wanted or entry["kind"] not in kinds
                or (entry["kind"] == "Post" and entry["post"] not in post_range)):
            continue
        try:
            reader._local_stat(link)
        except FileNotFoundError:
            continue  # Never search for or adopt a moved shortcut.
        except LINK_ERRORS as exc:
            reason = f"索引路径不可用，已保留：{exc}"
        else:
            try:
                verify(link, entry)
                reason = ""
            except LINK_ERRORS as exc:
                reason = f"链接有改动或目标不可用，已保留：{exc}"
        yield dict(kind=entry["kind"], title=entry["title"], target=entry["target"], link=str(link),
                   status="skipped" if reason else "stale", reason=reason or "资料已变更，确认更新后移除本工具生成的旧链接")


def retire(path, entry):
    """Never unlink the live name. Move exclusively, verify again and restore
    on unexpected change. Don't use an auto-cleaned directory for this file.
    """
    verify(path, entry)
    held = path.with_name(".link-" + uuid4().hex + ".lnk")
    os.rename(path, held)
    try:
        verify(held, entry)
        held.unlink()
    except LINK_ERRORS:
        try:
            os.rename(held, path)
        except OSError as exc:
            raise OSError(f"恢复原路径失败，文件已保留在 {held}，请手动检查") from exc
        raise
