"""Inspect one resource directory and safely edit its existing completion store."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from directory_organizer.completion import CompletionStore
from directory_organizer.snapshots import absolute_path, digest, path_key, relative_path
from work_catalog_yaml.jp_tv.browse_settings import get_resolved_browse_settings
from work_catalog_yaml.layout import feature_data_root
from work_catalog_yaml.operation_progress import report_exception, report_progress
from work_catalog_yaml.paths import normalize_copied_path

from . import link_index
from .catalog_repository import CatalogRepository, resolve_catalog_directory


def _scope(path: Path, *, historical: bool) -> str:
    """Authorize by configured paths or a single recorded directory, never its siblings."""
    roots = link_index.resource_roots(resolve_links=False)
    if path in roots:
        raise ValueError("不能修改资源库根目录的完成标记")
    root = max((root for root in roots if root in path.parents), key=lambda p: len(p.parts), default=None)
    if root is None and not historical:
        raise ValueError("仅可核对资源库内的子目录或已有标记的原目录")
    shortcut = link_index.shortcut_root(resolve_links=False)
    if path == shortcut or shortcut in path.parents:
        raise ValueError("索引输出目录不能标记为整理完成")
    if root is None:
        return "history"
    excludes = link_index.resource_excludes_for_root(root, resolve_links=False)
    current = path
    while current != root:
        if link_index.resource_name_excluded(root, current, excludes):
            raise ValueError("该目录已从资源库排除")
        current = current.parent
    return path_key(root)


def _bindings(path: Path) -> list[dict[str, str]]:
    """Compare saved paths lexically. Never infer bindings or scan other media drives."""
    settings, _ = get_resolved_browse_settings()
    media_root = link_index._legacy_media_root(resolve_links=False)
    matches = []
    for work in CatalogRepository(settings).load_works():
        if not work["path"]:
            continue
        try:
            directory = resolve_catalog_directory(media_root, work["path"], resolve_links=False)
        except ValueError as exc:
            report_exception(exc, context={"stage": "核对作品目录", "source_path": work["path"]})
            continue
        if directory != path and directory not in path.parents:
            continue
        for press in work["press"] or [{}]:
            if directory != path:
                if not press.get("press_path"):
                    continue
                target = resolve_catalog_directory(media_root, work["path"], press["press_path"], resolve_links=False)
                if target != path:
                    continue
            matches.append({
                "title": work["name"], "press_path": press.get("press_path", ""),
                "press_format": press.get("press_format", ""), "press_group": press.get("press_group", ""),
            })
    return matches


def resource_completion_payload(body: dict[str, Any]) -> dict[str, Any]:
    store = CompletionStore(feature_data_root("directory-organizer") / "state" / "completed.json")
    if not body:
        # Preserve historical paths and tombstones without probing any removable drive.
        return {"items": [{"path": key, "completion_marked": entry["completed"]}
                          for key, entry in sorted(store.read().items())]}
    if set(body) not in ({"path"}, {"path", "completed", "expected"}):
        raise ValueError("核对只需提供目录，修改时须同时提供完成状态和核对结果")
    changing = "completed" in body
    if changing and (type(body["completed"]) is not bool or not isinstance(body["expected"], str) or not body["expected"]):
        raise ValueError("完成状态必须为布尔值，请先核对目录")
    # Validate the original components first: Windows abspath can strip trailing periods.
    raw = Path(normalize_copied_path(body["path"]))
    relative_path(str(raw.relative_to(raw.anchor)))
    path = absolute_path(body["path"])
    entries = store.read()
    entry = entries.get(path_key(path))
    scope = _scope(path, historical=entry is not None)
    bindings = _bindings(path)
    result = {"path": str(path), "bindings": bindings}
    try:
        state = store.review(path, entries=entries)
    except (ValueError, OSError) as exc:
        if changing:
            raise ValueError(f"无法修改标记，请重新核对：{exc}") from exc
        # The historical value remains visible in the list, never apply it to a replacement.
        return {**result, "completion_marked": False, "expected": "", "can_mark": False,
                "can_unmark": False, "issue": str(exc)}
    if changing:
        if body["expected"] != digest([scope, bindings, state["expected"]]):
            raise ValueError("目录、关联或完成标记已变化，请重新核对")
        if state["completion_marked"] == body["completed"]:
            raise ValueError("完成状态未变化，无需修改")
        # The store rechecks directory identity and revision inside its cross-process lock.
        state = store.set(path, body["completed"], expected=state["expected"])
        report_progress("已标记整理完成" if state["completion_marked"] else "已取消整理完成标记",
                        context={"source_path": str(path), "state_path": str(store.path)})
    marked = state["completion_marked"]
    return {**result, "completion_marked": marked, "expected": digest([scope, bindings, state["expected"]]),
            "can_mark": not marked, "can_unmark": marked, "issue": ""}
