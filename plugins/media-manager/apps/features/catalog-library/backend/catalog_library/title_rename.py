"""Keep an explicitly chosen title, its standard folders and playback in sync."""
from copy import deepcopy
import os
from pathlib import Path
import secrets

from collection_detail import link_index
from collection_detail.catalog_edit_service import resolve_record_directory
from directory_organizer.category_rules import CommonCategoryClassifier
from directory_organizer.execution import MediaExecution
from directory_organizer.intake_layout import directory_name
from directory_organizer.snapshots import digest, existing_directory, snapshot
from work_catalog_yaml.layout import application_root, feature_data_root, workspace_root
from work_catalog_yaml.media_groups_naming import release_directory_name

from . import archive_edits, group_rename, intake_inventory, playback, service
from .ai_operations import _collection, _key


def _relative(path, folders):
    head, sep, rest = path.replace("\\", "/").partition("/")
    return folders.get(head, head) + sep + rest if sep else path


def _edit(work, title, source, target, folders):
    before = work["press"][0]
    after = dict(before, press_path=target.name)
    record = deepcopy(work["record"])
    names = [field for field in record["attributes"] if field["type"] == "name"]
    collection = _collection(record)
    if (len(names) != 1 or names[0]["data"] != work["name"] or collection.get("continuations")
            or len(collection["collectioned"]) != 1 or collection["collectioned"][0]["press_path"] != source.name):
        raise ValueError("作品名或收集结构不唯一，请单独核对")
    names[0]["data"] = title
    collection["path"] = target.parent.as_posix()
    collection["collectioned"][0]["press_path"] = target.name
    # Use the old title as an alias unless it is already searchable by case folding.
    meta = record.setdefault("metadata", {})
    aliases = [s for s in meta.get("aliases", []) if service._normal(s) != service._normal(title)]
    if service._normal(work["name"]) not in {service._normal(s) for s in [title, *aliases]}:
        aliases.append(work["name"])
    if aliases or "aliases" in meta:
        meta["aliases"] = aliases
    group_rename._move_playback(record, before, after, source, target)
    resources = record.get("local_playback", {}).get("resources", {})
    key = playback._hash(playback.resource_identity(after))
    if resources and set(resources) != {key}:
        raise ValueError("作品另有播放绑定，请核实后单独处理")
    if key in resources:
        entry = resources[key]
        for row in entry.get("scan", {}).get("files", []):
            row["relative_path"] = _relative(row["relative_path"], folders)
        for chapter, path in entry.get("assignments", {}).items():
            entry["assignments"][chapter] = _relative(path, folders)
    return {"ref": work["ref"], "record": record}, after


def _prepare(settings, key, title):
    title = directory_name(title)
    work = intake_inventory._work(settings, key)
    old = work["name"]
    if (title != title.strip() or len(old) > 120 or not work["record"].get("id")
            or len(work["press"]) != 1 or work["press"][0]["segment"] != "main"):
        raise ValueError("请核对片名，仅支持有稳定 ID 和唯一主版本的作品")
    before = work["press"][0]
    root = existing_directory(str(resolve_record_directory(work)))
    dest = root.with_name(title)
    source = root / directory_name(before["press_path"])
    fmt = before["press_format"]
    target = dest / directory_name(release_directory_name(title, fmt))
    if (not fmt or root.name != old or source.name != release_directory_name(old, fmt)
            or not target.name.startswith(title + "_")
            or [p.name for p in root.iterdir()] != [source.name]
            or not any(p.name == old for p in root.parent.iterdir())):
        raise ValueError("只允许更名独立作品的标准目录，存在自定义名称或其他内容请单独核实")
    repo = intake_inventory._repository(settings)
    protected = [application_root(), workspace_root(), Path(settings.filesystem_root),
                 *link_index.shortcut_roots(resolve_links=False)]
    for folder in (root, dest):
        if (repo.root_for(folder) in (None, folder) or any(p.is_relative_to(folder) for p in repo.roots)
                or any(group_rename._overlap(folder, p) for p in protected)):
            raise ValueError("作品目录超出配置范围或与受保护目录重叠")
    for location, other in intake_inventory._registered_roots(settings, repo.default_media_root):
        if _key(other) != key and any(group_rename._overlap(location, p) for p in (root, dest)):
            raise ValueError("作品目录与其他作品共用或重叠，请单独核实")
    if any(_key(other) != key and service._normal(other["name"]) == service._normal(title)
           and other["begin_date"] == work["begin_date"] for other in service._records(settings)):
        raise ValueError("已有同名同日期作品，请核实")
    if dest != root and os.path.lexists(dest):
        raise ValueError("目标作品目录已存在，不能覆盖")
    facts = snapshot(source)
    if facts["issues"] or not facts["files"]:
        raise ValueError("原版本缺少文件或含有不安全的目录项")
    categories = CommonCategoryClassifier().category_names
    folders = {source.name + "_" + c: target.name + "_" + c for c in categories
               if source.name + "_" + c in facts["directories"]}
    for previous, new in folders.items():
        if source / previous != source / new and os.path.lexists(source / new):
            raise ValueError("目标分类目录已存在，不能覆盖")
    edit, after = _edit(work, title, source, target, folders)
    checked = archive_edits.validate_edit(settings, edit)
    shortcut_root = link_index._shortcut_root_for_work(work)
    updated = dict(work, name=title, path=dest.as_posix())
    plan = dict(work_key=key, record_ref=work["ref"], old_title=old, new_title=title,
                old_path=source.name, new_path=target.name, old_target=str(source), new_target=str(target),
                old_press=before, new_press=after, old_ref=intake_inventory._refs(work, [before])[0],
                new_ref=intake_inventory._refs(work, [after])[0],
                old_shortcut=str(shortcut_root / link_index._index_relpath_for(work, before)[0]),
                new_shortcut=str(shortcut_root / link_index._index_relpath_for(updated, after)[0]),
                folders=folders, files=len(facts["files"]), fingerprint=facts["fingerprint"],
                root_identity=group_rename._identity(root), completion=group_rename._completion_digest(root, dest))
    return plan, checked, facts


def preview(settings, key, title):
    if intake_inventory._work(settings, key)["name"] == title:
        return {"status": "existing", "work_key": key, "title": title}
    return _prepare(settings, key, title)[0]


def _move(source, target, journal, moved):
    facts = snapshot(source)
    if facts["issues"]:
        raise ValueError("目录已出现链接或特殊文件，停止改名")
    guard = {"fingerprint": facts["fingerprint"], "root_identity": group_rename._identity(source.parent)}
    destinations = [target]
    if source.name.casefold() == target.name.casefold():
        destinations.insert(0, source.with_name(".intake-rename-" + secrets.token_hex(16)))
    for destination in destinations:
        journal.save_receipt("rename-intent", original=str(source), destination=str(destination), **guard)
        group_rename._rename(source, destination, guard)
        moved.append((source, destination, guard))
        source = destination


def _expected(facts, folders):
    result = deepcopy(facts)
    result["directories"] = sorted(_relative(d + "/", folders)[:-1] for d in facts["directories"])
    for row in result["files"]:
        row["relative_path"] = _relative(row["relative_path"], folders)
    result["files"].sort(key=lambda row: row["relative_path"])
    result.pop("fingerprint")
    result["fingerprint"] = digest(result)
    return result


def apply(settings, plan):
    """Called by rename_links under both catalog and organizer locks."""
    fresh, edit, facts = _prepare(settings, plan["work_key"], plan["new_title"])
    if fresh != plan:
        raise ValueError("作品、目录或文件已变化，请重新预览")
    source, target = Path(plan["old_target"]), Path(plan["new_target"])
    folders = plan["folders"]
    journal = MediaExecution({"id": secrets.token_hex(16), "source_path": str(source),
                              "target_path": str(target), "_moves": []},
                             feature_data_root("directory-organizer") / "history")
    journal.save_receipt("rename-start", work_key=plan["work_key"], folders=folders,
                         source_fingerprint=plan["fingerprint"])
    moved = []
    try:
        for old, new in folders.items():
            _move(source / old, source / new, journal, moved)
        _move(source, source.with_name(target.name), journal, moved)
        if ([p.name for p in source.parent.iterdir()] != [target.name]
                or group_rename._identity(source.parent) != plan["root_identity"]):
            raise ValueError("作品目录已变化，请重新预览")
        _move(source.parent, target.parent, journal, moved)
        if (group_rename._identity(target.parent) != plan["root_identity"]
                or snapshot(target) != _expected(facts, folders)):
            raise ValueError("更名后文件身份或相对路径不符")
        journal.save_receipt("rename-verified")
        saved = service.apply_edits({"edits": [edit]}, settings=settings)
        if saved.get("db_committed") is False:
            raise ValueError("数据库未提交")
    except Exception as error:
        if getattr(error, "db_committed", False) is not False:
            raise ValueError(f"数据库提交状态待核对，保留目录及收据：{journal.journal}") from error
        try:
            for original, current, guard in reversed(moved):
                group_rename._rename(current, original, guard)
            journal.save_receipt("rename-rolled-back")
        except (OSError, ValueError) as rollback:
            raise ValueError(f"回退未完成，请检查收据：{journal.journal}") from rollback
        raise
    if not saved.get("db_committed"):
        raise ValueError(f"提交状态待核对，请检查收据：{journal.journal}")
    issues = list(saved["issues"])
    try:
        journal.receipt["state"] = "complete"
        journal.save_receipt("rename-complete", db_committed=True, writes=saved["writes"])
    except (ValueError, OSError) as error:
        issues.append({"level": "warning", "message": f"数据库已保存，更名收据未写完：{error}"})
    return {**plan, "db_committed": True, "issues": issues, "receipt_path": str(journal.journal)}
