"""Windows volume exclusions and read-only projection of older scan snapshots."""
from __future__ import annotations

from pathlib import PurePath, PureWindowsPath
from typing import Any


_VOLUME_DIRECTORIES = frozenset({"system volume information", "$recycle.bin"})


def protected_volume_entry(parent: PurePath, name: str) -> bool:
    """Check the directory entry before stat, resolve or following a link."""
    if name.casefold() not in _VOLUME_DIRECTORIES:
        return False
    volume = PureWindowsPath(parent)
    drive = volume.drive.removeprefix("\\\\?\\")
    return volume.is_absolute() and len(volume.parts) == 1 and len(drive) == 2 and drive.endswith(":")


def _protected_path(value: Any) -> PureWindowsPath | None:
    if not isinstance(value, str):
        return None
    path = PureWindowsPath(value)
    return path if protected_volume_entry(path.parent, path.name) else None


def _excluded_issue(issue: Any) -> bool:
    if not isinstance(issue, dict) or issue.get("code") != "resource-scan-incomplete":
        return False
    # Do not suppress unrelated errors on the basis of text in a message.
    path = _protected_path(issue.get("source_path") or issue.get("path"))
    return path is not None and (not issue.get("path") or path == _protected_path(issue["path"]))


def _drop_empty_entries(parent: dict[str, Any], key: str, root: str) -> int:
    entries = parent.get(key)
    if not isinstance(entries, list):
        return 0
    kept = []
    for entry in entries:
        if isinstance(entry, dict) and entry.get("error") and not entry.get("children"):
            path = _protected_path(entry.get("path"))
            if (path and path.parent == PureWindowsPath(root)
                    and not any(entry.get(k) for k in ("files", "size", "dir_count", "file_count", "total_child_count"))):
                continue
        kept.append(entry)
    count = len(entries) - len(kept)
    if count:
        parent[key] = kept
    return count


def _subtract_empty_dirs(record: dict[str, Any], count: int, *, tree_root: bool = False) -> None:
    # The top tree's direct children are volumes, not first-level directories.
    fields = ("dir_count", "total_child_count", "series_count")
    if not tree_root:
        fields += ("direct_child_count", "child_count")
    for field in fields:
        if field in record:
            record[field] = max(0, record[field] - count)
    if not tree_root and "has_children" in record:
        record["has_children"] = bool(record.get("direct_child_count"))


def prune_volume_node(node: dict[str, Any]) -> None:
    """Drop inaccessible, empty system placeholders from a loaded volume node."""
    count = _drop_empty_entries(node, "children", node.get("path") or "")
    if count:
        _subtract_empty_dirs(node, count)


def prune_volume_warnings(cache: dict[str, Any]) -> None:
    """Project a private manifest copy without invalidating the whole scan."""
    issues = cache.get("issues")
    if not isinstance(issues, list) or not any(map(_excluded_issue, issues)):
        return
    cache["issues"] = [issue for issue in issues if not _excluded_issue(issue)]
    tree = cache.get("tree") or {}
    removed = 0
    for root in cache.get("roots") or []:
        path = root.get("root") or ""
        count = _drop_empty_entries(root, "series", path)
        if count:
            _subtract_empty_dirs(root, count)
            for node in tree.get("children") or []:
                if node.get("path") == path:
                    _subtract_empty_dirs(node, count)
            removed += count
    if removed:
        _subtract_empty_dirs(cache.get("summary") or {}, removed)
        _subtract_empty_dirs(tree, removed, tree_root=True)
