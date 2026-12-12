"""Read current work bindings and manage only the shortcuts selected by intake."""
from __future__ import annotations

from collections import defaultdict
import os
from pathlib import Path, PureWindowsPath
import shutil

from collection_detail import link_index, shortcut_service
from collection_detail.catalog_inventory import CatalogInventoryRepository
from collection_detail.catalog_repository import clean_relative_catalog_path, resolve_catalog_directory
from directory_organizer.snapshots import relative_path
from work_catalog_yaml.storage.disk_inventory import inventory_path_key, lexical_path

from . import service
from .ai_operations import _aliases, _display, _key


PAGE_SIZE = 8


def _repository(settings):
    return CatalogInventoryRepository(settings, resource_roots=link_index.resource_roots(resolve_links=False),
                                      default_media_root=link_index._legacy_media_root(resolve_links=False))


def _work(settings, work_key):
    for work in service._records(settings):
        if _key(work) == work_key:
            return work
    raise ValueError("作品不存在或已变化，请重新用 find_work 查找")


def _registered_roots(settings, default_media_root):
    for work in service._records(settings):
        if not work["path"]:
            continue
        try:
            path = resolve_catalog_directory(default_media_root, work["path"], resolve_links=False)
        except (OSError, ValueError):
            # Invalid legacy bindings have no physical identity. The selected
            # work reports invalid separately and never receives a new root.
            continue
        yield path, work


def root_owners(settings, path):
    wanted = inventory_path_key(path)
    default_root = link_index._legacy_media_root(resolve_links=False)
    return [_key(work) for location, work in _registered_roots(settings, default_root)
            if inventory_path_key(location) == wanted]


def shared_root_owners(settings, root, key, paths) -> tuple[str, ...]:
    """Only identical work roots may be shared. Check offline bindings too."""
    root = PureWindowsPath(lexical_path(root))
    if not isinstance(paths, (list, tuple)) or not paths:
        raise ValueError("请指定要核对的版本目录")
    targets = [root / relative_path(path) for path in paths]

    def overlaps(path):
        return any(path.is_relative_to(target) or target.is_relative_to(path) for target in targets)

    owners = []
    default_root = link_index._legacy_media_root(resolve_links=False)
    for location, work in _registered_roots(settings, default_root):
        location = PureWindowsPath(location)
        other = _key(work)
        if other == key:
            continue
        if location == root:
            owners.append(other)
            for press in work["press"]:
                path = clean_relative_catalog_path(press["press_path"], label="press_path")
                if path and overlaps(root / relative_path(path)):
                    raise ValueError(f"版本目录与其他已登记作品《{work['name']}》的收集路径重叠：{path}")
        elif root.is_relative_to(location) or (location.is_relative_to(root) and overlaps(location)):
            raise ValueError(f"版本目录与其他已登记作品《{work['name']}》的总目录重叠")
    return tuple(sorted(owners))


def online_editions(settings, work):
    repo = _repository(settings)
    result = []
    for press in work["press"]:
        binding = repo._binding(work["path"], press["press_path"])
        if binding["state"] == "both":
            result.append(Path(binding["resolved_path"]))
    return list(dict.fromkeys(result))


def check_source(settings, source: Path):
    """Recheck current catalog ownership before moving or cleaning any release."""
    source = lexical_path(source)
    repo = _repository(settings)
    if repo.disk.probe(source)["state"] != "present":
        raise ValueError("来源必须为在线普通目录，不能包含链接或重解析点")
    source = source.resolve(strict=True)
    if any(root.is_relative_to(source) for root in repo.roots):
        raise ValueError("来源不能等于或包含资源库根目录")
    for root in link_index.shortcut_roots(resolve_links=False):
        if source.is_relative_to(root) or root.is_relative_to(source):
            raise ValueError("来源不能与快捷方式索引根目录重叠")
    for root, work in _registered_roots(settings, repo.default_media_root):
        if source.is_relative_to(root) or root.is_relative_to(source):
            raise ValueError(f"来源与已登记作品《{work['name']}》的总目录重叠，请先核对原有收集")


def _select_roots(repository, work, binding, required_bytes):
    owners = defaultdict(list)
    counts = defaultdict(int)
    for location, item in _registered_roots(repository.catalog.settings, repository.default_media_root):
        owners[inventory_path_key(location)].append(_key(item))
        if (item["country"], item["domain"]) == (work["country"], work["domain"]):
            counts[repository.root_for(location)] += 1

    # Inspect only exact one-component titles under configured roots. Never
    # interpret a catalog alias as an absolute path or a glob.
    titles = {work["name"], *_aliases(work)[:20]}
    names = [title for title in sorted(titles) if title and PureWindowsPath(title).name == title
             and title not in (".", "..") and not any(c in title for c in '<>:"/\\|?*\x00')]
    roots, candidates = [], {}
    for path in repository.roots:
        fact = repository.disk.probe(path)
        online = fact["state"] == "present"
        free = None
        if online:
            try:
                free = shutil.disk_usage(path).free
            except OSError:
                online = False
        bound = str(path) == binding.get("root")
        writable = online and (not bound or binding["state"] == "both") and os.access(
            binding["resolved_path"] if bound else path, os.W_OK)
        eligible = writable and free >= required_bytes and (
            binding["state"] == "unbound" or bound and binding["state"] == "both")
        roots.append({"path": str(path), "online": online, "writable": writable,
                      "eligible": eligible, "free_bytes": free, "bound": bound,
                      "same_category_count": counts[path]})
        if not online:
            continue
        for title in names:
            directory = path / title
            key = inventory_path_key(directory)
            if binding["resolved_path"] and key == inventory_path_key(binding["resolved_path"]):
                continue
            state = repository.directory_state(directory)["state"]
            if state != "db-only" or key in owners:
                candidates[key] = {"path": str(directory), "root": str(path),
                                   "state": state, "owners": owners[key]}

    eligible = [row for row in roots if row["eligible"]]
    if candidates and binding["state"] == "unbound":
        match = next(iter(candidates.values()))
        eligible = [row for row in eligible if len(candidates) == 1 and not match["owners"]
                    and match["state"] == "both" and row["path"] == match["root"]]
    # The legacy resource root list has no category tags. Prefer observed
    # placement of this country/domain, then the volume with most free space.
    best = max(eligible, key=lambda row: (bool(row["same_category_count"]), row["free_bytes"]), default=None)
    return roots, list(candidates.values()), best["path"] if best else ""


def _refs(work, rows):
    return [{"work_key": work["work_key"], "press_key": press["press_key"]} for press in rows]


def _preview_rows(settings, work, rows):
    return shortcut_service.preview_shortcuts(_refs(work, rows), settings=settings)


def _link_row(row):
    return {field: row.get(field, "") for field in ("status", "shortcut_path", "target_path", "actual_target")}


def _inventory_links(plan):
    # Incremental creation skips offline targets. Read any existing shortcuts
    # for those rows too, without promoting them to verified/creatable.
    skipped = [Path(row["shortcut_path"]) for row in plan["items"]
               if row["status"] == "skipped" and row.get("file_sha256")]
    actual = link_index._windows_shortcut_targets(skipped) if skipped else {}
    links = {}
    for row in plan["items"]:
        link = _link_row(row)
        if row["status"] == "skipped" and row["shortcut_path"] in actual:
            link["actual_target"] = actual[row["shortcut_path"]].get("target_path", "")
        links[row["press_key"]] = link
    for conflict in plan["conflicts"]:
        key = conflict.get("press_key")
        if key in links:
            links[key]["status"] = "conflict"
    return links


def inventory(settings, work_key, *, required_bytes=0, page=1):
    if type(required_bytes) is not int or required_bytes < 0 or type(page) is not int or page < 1:
        raise ValueError("所需字节数必须为非负整数，页码从 1 开始")
    work = _work(settings, work_key)
    repo = _repository(settings)
    binding = repo._binding(work["path"])
    roots, candidates, recommended = _select_roots(repo, work, binding, required_bytes)
    start = (page - 1) * PAGE_SIZE
    rows = work["press"][start:start + PAGE_SIZE]
    versions = []
    links = {}
    link_error = ""
    pairs = [(press, repo._binding(work["path"], press["press_path"])) for press in rows]
    safe = [press for press, state in pairs if state["state"] not in ("invalid", "unsafe")]
    if safe:
        try:
            plan = _preview_rows(settings, work, safe)
            links = _inventory_links(plan)
            if plan["conflict_count"]:
                link_error = _display(plan["conflicts"][0].get("error") or "快捷方式冲突", 320)
        except (OSError, ValueError) as exc:
            link_error = _display(exc, 320)
    for press, state in pairs:
        entry = {key: press[key] for key in ("press_format", "press_group", "press_path", "segment",
                                              "continuation_title", "continuation_index")}
        entry.update(state, drive=Path(state["resolved_path"]).drive,
                     shortcut=links.get(press["press_key"], {"status": "unavailable"}))
        versions.append(entry)
    return {"work_key": work_key, "title": work["name"], "work_path": binding["resolved_path"],
            "work_state": binding["state"], "work_reason": binding.get("reason", ""),
            "roots": roots, "recommended_root": recommended, "same_name_directories": candidates[:16],
            "same_name_total": len(candidates),
            "versions": versions, "total": len(work["press"]), "page": page, "page_size": PAGE_SIZE,
            "shortcut_error": link_error}


def _selected(settings, work_key, press_paths):
    if not isinstance(press_paths, list) or not press_paths or not all(isinstance(path, str) for path in press_paths):
        raise ValueError("请指定要核对快捷方式的版本相对路径")
    work = _work(settings, work_key)
    repo = _repository(settings)
    paths = [clean_relative_catalog_path(path, label="press_path").casefold() for path in press_paths]
    if not all(paths) or len(set(paths)) != len(paths):
        raise ValueError("指定的版本路径为空或重复")
    rows = []
    for path in paths:
        matches = [row for row in work["press"] if row["press_path"].rstrip("/").casefold() == path]
        if len(matches) != 1:
            raise ValueError("版本目录未登记或对应多个记录，请在作品管理器核对：" + path)
        row = matches[0]
        if repo._binding(work["path"], row["press_path"])["state"] != "both":
            raise ValueError("数据库对应目录不可用，请先核对资源盘、路径和目录类型：" + path)
        rows.append(row)
    return work, rows


def shortcut_preview(settings, work_key, press_paths):
    work, rows = _selected(settings, work_key, press_paths)
    result = _preview_rows(settings, work, rows)
    issues = [_display(issue.get("message") or issue.get("error") or issue.get("code"), 220)
              for issue in result["issues"][:8]]
    # The ordinary UI can approve retiring old managed links. The intake
    # operation authorizes only creation of the requested missing shortcuts.
    if result["retirement_count"]:
        issues.append("需要退役旧快捷方式，请在作品管理器中单独核对")
    blocked = (result["retirement_count"] or result["conflict_count"]
               or result["creatable"] + result["already_exists_count"] != len(rows))
    status = "blocked" if blocked else "ready" if result["creatable"] else "verified"
    return {"plan_id": result["plan_id"], "status": status, "issues": issues,
            "creatable": result["creatable"], "already_exists_count": result["already_exists_count"],
            "conflict_count": result["conflict_count"], "retirement_count": result["retirement_count"],
            "items": [_link_row(row) for row in result["items"]]}


def verify_shortcuts(settings, work_key, press_paths):
    preview = shortcut_preview(settings, work_key, press_paths)
    if preview["status"] != "verified" or any(
        row["status"] != "already_exists" or not row["actual_target"]
        or inventory_path_key(row["actual_target"]) != inventory_path_key(row["target_path"])
        for row in preview["items"]
    ):
        raise ValueError("快捷方式缺失或目标与数据库不一致，请核对后再清理源文件")
    return preview


def shortcut_apply(settings, work_key, press_paths, plan_id):
    preview = shortcut_preview(settings, work_key, press_paths)
    if preview["plan_id"] != plan_id or preview["status"] == "blocked":
        raise ValueError("快捷方式计划有冲突或已变化，请重新预检")
    created = 0
    if preview["status"] == "ready":
        work, rows = _selected(settings, work_key, press_paths)
        result = shortcut_service.apply_shortcuts(_refs(work, rows), plan_id, settings=settings)
        if result["failed_count"]:
            raise ValueError("部分快捷方式创建失败，请重新预检：" + _display(result["failed"][0]["error"], 240))
        created = result["created"]
    return {**verify_shortcuts(settings, work_key, press_paths), "created": created}
