"""Replace one managed shortcut after a confirmed registered edition rename."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import secrets

from collection_detail import link_index, shortcut_retirement as managed, shortcut_service
from collection_detail.save import catalog_write_transaction
from directory_organizer.archive_transfer import _reader, _unlink_open_file
from directory_organizer.snapshots import digest, relative_path, safe_target, signature
from work_catalog_yaml.common.log_files import ensure_log_directory
from work_catalog_yaml.persistence import FileWrite, commit_file_writes
from work_catalog_yaml.yaml_io import dump_yaml_string

from . import group_rename, intake_inventory, service


def _receipts(settings):
    path = link_index.feature_data_root("collection-detail") / "db" / "shortcuts" / "managed-shortcuts.yaml"
    data, version = managed.load_receipts(path, link_index._settings_catalog_root_key(settings))
    if version:
        signature(path)
    return path, data, version


def _ownership(data, path, target, ref, work_id):
    matches = [row for row in data["items"] if Path(row["shortcut_path"]) == path]
    if not matches:
        return None
    row = matches[0]
    if (len(matches) != 1 or any(row.get(key) != value for key, value in ref.items())
            or row.get("stable_work_id", "") != work_id or Path(row["target_path"]) != target):
        raise ValueError("快捷方式的受管凭据与作品、版本或目标不符，请核对索引")
    return row


def _paths(settings, plan):
    work, (press,) = intake_inventory._selected(settings, plan["work_key"], [plan["old_path"]])
    if press != plan["old_press"] or intake_inventory._refs(work, [press])[0] != plan["old_ref"]:
        raise ValueError("原快捷方式引用已变化，请重新预览")
    root = link_index._shortcut_root_for_work(work)
    if root not in link_index.shortcut_roots(resolve_links=False):
        raise ValueError("索引根目录与当前配置不一致或包含链接")
    paths = []
    for prefix in ("old", "new"):
        view = work
        if prefix == "new" and "new_title" in plan:
            view = dict(work, name=plan["new_title"], path=Path(plan["new_target"]).parent.as_posix())
            if link_index._shortcut_root_for_work(view) != root:
                raise ValueError("更名导致索引根发生变化，请单独核对")
        relative, _ = link_index._index_relpath_for(view, plan[prefix + "_press"])
        path = root / relative_path(relative)
        if str(path) != plan[prefix + "_shortcut"] or path.suffix.casefold() != ".lnk":
            raise ValueError("快捷方式名称或索引设置已变化，请重新预览")
        safe_target(path.parent)
        paths.append(path)
    old, new = paths
    if old != new and os.path.lexists(new):
        raise ValueError("新快捷方式路径已占用，不能覆盖")
    if "new_title" in plan and old.parent == new.parent and str(old.parent) != str(new.parent):
        if (old.parent == root or str(old.parent.parent) != str(new.parent.parent)
                or (old.parent.exists() and any(p != old for p in old.parent.iterdir()))):
            raise ValueError("索引目录与其他文件共用，无法只修改大小写")
    # Both a shared predecessor and a future collision would affect a row
    # outside this single-edition approval, even with a matching target.
    names = {old.name.casefold(), new.name.casefold()}
    for other in service._records(settings):
        projection = {key: value for key, value in other.items() if key not in ("record", "ref")}
        for row in other["press"]:
            if other["work_key"] == work["work_key"] and row["press_key"] == press["press_key"]:
                continue
            relative, _ = link_index._index_relpath_for(projection, row)
            if Path(relative).name.casefold() not in names:
                continue
            if link_index._shortcut_root_for_work(other) / relative in paths:
                raise ValueError("旧或新快捷方式与其他作品版本共用，请先处理索引冲突")
    return old, new, work.get("stable_work_id", "")


def _inspect(settings, rename_plan):
    old, new, work_id = _paths(settings, rename_plan)
    _, data, _ = _receipts(settings)
    if new != old and any(Path(item["shortcut_path"]) == new for item in data["items"]):
        raise ValueError("新快捷方式路径已有其他受管凭据，不能占用")
    previous = _ownership(data, old, Path(rename_plan["old_target"]), rename_plan["old_ref"], work_id)
    old_signature = None
    if os.path.lexists(old):
        if previous is None:
            raise ValueError("旧快捷方式没有受管凭据，已保留，请先人工核实")
        old_signature = signature(old)
        managed._verify(previous, link_index.shortcut_roots(resolve_links=False), link_index._windows_shortcut_targets([old]))
    return {"status": "ready", "old_shortcut": str(old), "new_shortcut": str(new),
            "old_target": rename_plan["old_target"], "new_target": rename_plan["new_target"],
            "action": "replace" if old_signature else "create", "old_signature": old_signature,
            "previous": digest(previous)}, previous


def preview(settings, rename_plan):
    """Prove ownership and occupancy without creating any backup or link."""
    return _inspect(settings, rename_plan)[0]


def _write_backup(path, data):
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _backup(plan, previous):
    history = link_index.feature_data_root("collection-detail") / "history" / "rename-links"
    ensure_log_directory(history)
    folder = history / secrets.token_hex(16)
    folder.mkdir()
    safe_target(folder)
    if plan["old_signature"]:
        old = Path(plan["old_shortcut"])
        data = managed._bounded_bytes(old, managed.MAX_SHORTCUT_BYTES)
        if sha256(data).hexdigest() != previous["file_sha256"] or signature(old) != plan["old_signature"]:
            raise ValueError("旧快捷方式在备份前已变化，停止改名")
        _write_backup(folder / "old.lnk.bak", data)
    _write_backup(folder / "plan.json", json.dumps(
        {"version": 1, "plan": plan, "receipt": previous}, ensure_ascii=False).encode("utf-8"))
    return folder


def _retire(plan, previous, backup):
    old = Path(plan["old_shortcut"])
    if not plan["old_signature"]:
        if os.path.lexists(old):
            raise ValueError("旧位置出现其他快捷方式，已保留")
        return
    if managed.shortcut_sha256(backup / "old.lnk.bak") != previous["file_sha256"]:
        raise ValueError("快捷方式备份验证失败，已保留旧文件")
    with _reader(old, plan["old_signature"], deleting=True) as stream:
        if sha256(stream.read(managed.MAX_SHORTCUT_BYTES + 1)).hexdigest() != previous["file_sha256"]:
            raise ValueError("旧快捷方式内容已变化，已保留")
        _unlink_open_file(old, stream, plan["old_signature"])


def _synchronize(settings, saved, plan, previous, backup):
    old, new = Path(plan["old_shortcut"]), Path(plan["new_shortcut"])
    refs = [saved["new_ref"]]
    if old == new:
        # The name is unchanged, but the .lnk still encodes the old target.
        # Only the backed-up, verified handle may vacate this exact slot.
        _, data, _ = _receipts(settings)
        if [row for row in data["items"] if Path(row["shortcut_path"]) == old] != ([previous] if previous else []):
            raise ValueError("原快捷方式受管凭据已变化，请重新核对")
        _retire(plan, previous, backup)
        if "new_title" in saved and str(old.parent) != str(new.parent) and old.parent.exists():
            # Recreate only the now-empty, dedicated index folder with its new casing.
            safe_target(old.parent)
            old.parent.rmdir()
    safe_target(new.parent)
    if os.path.lexists(new):
        raise ValueError("新位置已出现文件，不覆盖")
    pending = shortcut_service.preview_shortcuts(refs, settings=settings)
    if (pending["retirement_count"] or pending["conflict_count"] or pending["creatable"] != 1
            or len(pending["items"]) != 1 or Path(pending["items"][0]["shortcut_path"]) != new
            or Path(pending["items"][0]["target_path"]) != Path(saved["new_target"])):
        raise ValueError("新快捷方式预检有冲突、目标不匹配或涉及其他旧链接，未执行")
    result = shortcut_service.apply_shortcuts(refs, pending["plan_id"], settings=settings)
    if result["failed_count"] or result["created"] != 1:
        raise ValueError("新版快捷方式未成功创建，请检查索引目录权限及占用")
    receipt_path, data, version = _receipts(settings)
    replacement = _ownership(data, new, Path(saved["new_target"]), saved["new_ref"], saved["work_key"])
    if not replacement:
        raise ValueError("新快捷方式缺少生成凭据，请先核对索引")
    new_signature = signature(new)
    managed._verify(replacement, link_index.shortcut_roots(resolve_links=False), link_index._windows_shortcut_targets([new]))
    if old != new:
        matches = [row for row in data["items"] if Path(row["shortcut_path"]) == old]
        if matches != ([previous] if previous else []):
            raise ValueError("原快捷方式受管凭据已变化，已保留旧链接")
        with _reader(new, new_signature) as stream:
            if sha256(stream.read(managed.MAX_SHORTCUT_BYTES + 1)).hexdigest() != replacement["file_sha256"]:
                raise ValueError("新快捷方式已变化，已保留旧链接")
            _retire(plan, previous, backup)
        if previous:
            # Remove only this obsolete ownership entry after its replacement
            # and backup have been verified. CAS protects unrelated receipts.
            raw = managed._bounded_bytes(receipt_path, managed.MAX_RECEIPT_BYTES)
            if sha256(raw).hexdigest() != version:
                raise ValueError("生成凭据已变化，请核对旧链接的退役记录")
            data["items"].remove(previous)
            commit_file_writes([FileWrite(receipt_path, dump_yaml_string(data).encode("utf-8"), raw,
                                          backup / "before-retirement.yaml.bak")])
            if ("new_title" in saved and old.parent != new.parent and old.parent.parent == new.parent.parent
                    and old.parent.exists() and not any(safe_target(old.parent).iterdir())):
                old.parent.rmdir()
    verified = intake_inventory.verify_shortcuts(settings, saved["work_key"], [saved["new_path"]])
    return {**verified, "created": result["created"]}


def apply(settings, rename_plan, link_plan):
    """A failed index update never hides or rolls back an already committed edit."""
    with group_rename._completion().transaction(), catalog_write_transaction(settings.filesystem_root):
        fresh, previous = _inspect(settings, rename_plan)
        if link_plan != fresh:
            raise ValueError("旧快捷方式、生成凭据或目标已变化，请重新预览")
        backup = _backup(fresh, previous)
        if "new_title" in rename_plan:
            from . import title_rename
            saved = title_rename.apply(settings, rename_plan)
        else:
            saved = group_rename.apply(settings, rename_plan)
        try:
            shortcuts = _synchronize(settings, saved, fresh, previous, backup)
        except Exception as exc:
            shortcuts = {"status": "blocked", "error": str(exc), "error_type": type(exc).__name__,
                         "next": "目录及数据库已更新，勿重复改名。请按新版本路径补建并验证快捷方式，核对旧链接。"
                                 "备份保留原目标，仅在目录和数据库均回退后用于恢复原链接，勿覆盖现有文件。"}
        return {**saved, "shortcuts": {**shortcuts, "backup_path": str(backup)}}
