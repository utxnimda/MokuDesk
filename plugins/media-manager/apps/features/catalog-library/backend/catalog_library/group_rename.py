"""Preview and commit one registered edition rename, leaving links to the caller."""
from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import secrets

from collection_detail import link_index
from collection_detail.catalog_edit_service import resolve_record_directory
from collection_detail.catalog_repository import clean_relative_catalog_path, press_key, press_key_position, press_label
from collection_detail.save import catalog_write_transaction
from directory_organizer.completion import CompletionStore
from directory_organizer.execution import MediaExecution
from directory_organizer.intake_layout import directory_name
from directory_organizer.snapshots import digest, existing_directory, snapshot
from work_catalog_yaml.layout import application_root, feature_data_root, workspace_root
from work_catalog_yaml.media_groups import resolve_press_group

from . import intake_inventory, playback, service
from .ai_operations import _collection, _key


def _completion():
    return CompletionStore(feature_data_root("directory-organizer") / "state" / "completed.json")


def _identity(path):
    info = existing_directory(str(path)).lstat()
    return [info.st_dev, info.st_ino]


def _overlap(a, b):
    return a.is_relative_to(b) or b.is_relative_to(a)


def _locations(settings, work, old, new):
    root = existing_directory(str(resolve_record_directory(work)))
    source, target = root / old, root / new
    repository = intake_inventory._repository(settings)
    if repository.root_for(root) in (None, root):
        raise ValueError("作品总目录必须在已配置的资源根目录内")
    protected = [application_root(), workspace_root(), Path(settings.filesystem_root),
                 *link_index.shortcut_roots(resolve_links=False)]
    if any(_overlap(root, path) for path in protected) or any(
            p.is_relative_to(source) or p.is_relative_to(target) for p in repository.roots):
        raise ValueError("版本目录与程序、数据库、资源根或索引目录重叠")
    owners = intake_inventory.shared_root_owners(settings, root, _key(work), [old, new])
    names = [p.name for p in root.iterdir() if p.name.casefold() in {old.casefold(), new.casefold()}]
    if len(names) != 1 or names[0].casefold() != old.casefold():
        raise ValueError("原目录不存在或目标目录已占用，请重新核对")
    if old.casefold() != new.casefold() and os.path.lexists(target):
        raise ValueError("目标目录已存在，不能覆盖")
    return root / names[0], target, owners


def _completion_digest(source, target):
    # Preserve tombstone revisions too: a mark/unmark cycle invalidates a preview.
    store = _completion()
    entries = store.read()
    revisions = {}
    for key, entry in entries.items():
        path = Path(key)
        if path != source.parent and not path.is_relative_to(source) and not path.is_relative_to(target):
            continue
        revisions[key] = entry
        actual = source / path.relative_to(target) if path.is_relative_to(target) else path
        if entry["completed"] and os.path.lexists(actual) and _identity(actual) == entry["identity"]:
            raise ValueError("已标记整理完成的目录不允许改名，请先核对完成标记（作品数据 → 资源库目录 → 目录核对）")
    return digest(revisions)


def _move_playback(record, before, after, source, target):
    state = record.get("local_playback", {})
    resources = state.get("resources", {})
    old_key = playback._hash(playback.resource_identity(before))
    identity = playback.resource_identity(after)
    new_key = playback._hash(identity)
    if new_key != old_key and new_key in resources:
        raise ValueError("目标已有播放绑定，不能覆盖")
    if old_key not in resources:
        return
    entry = resources.pop(old_key)
    entry["identity"] = identity
    if "scan" in entry:
        scan = entry["scan"]
        if playback._path_key(scan["root_path"]) != playback._path_key(source):
            raise ValueError("原播放资源目录与作品登记不一致，请先核实播放绑定")
        scan["root_path"] = str(target)
    resources[new_key] = entry
    if state.get("selected_resource_key") == old_key:
        state["selected_resource_key"] = new_key


def _edit(work, before, after, source, target):
    record = deepcopy(work["record"])
    collection = _collection(record)
    block = (collection["continuations"][before["continuation_index"]]
             if before["segment"] == "continuation" else collection)
    matches = []
    for section in [collection, *collection.get("continuations", [])]:
        for row in section.get("collectioned", []):
            path = clean_relative_catalog_path(row.get("press_path"), label="press_path").casefold()
            if not path:
                continue
            if section is block and path == source.name.casefold():
                matches.append(row)
            elif path.split("/")[0] in (source.name.casefold(), target.name.casefold()):
                raise ValueError("该目录或其子目录另有版本绑定，不能改名")
    if len(matches) != 1:
        raise ValueError("旧版目录不是唯一的已登记版本")
    matches[0].update(press_path=after["press_path"], press_group=after["press_group"])
    _move_playback(record, before, after, source, target)
    return {"ref": work["ref"], "record": record}


def _prepare(settings, work_key, old_path, new_path, press_group):
    old_path, new_path = directory_name(old_path), directory_name(new_path)
    if not isinstance(press_group, str) or not press_group.strip():
        raise ValueError("请使用组码，无组时传入 -")
    group = resolve_press_group(press_group)
    work, (before,) = intake_inventory._selected(settings, work_key, [old_path])
    source, target, owners = _locations(settings, work, old_path, new_path)
    facts = snapshot(source)
    if facts["issues"]:
        raise ValueError("版本目录包含链接或特殊资源，不能改名")
    completion = _completion_digest(source, target)
    after = dict(before, press_path=new_path, press_group=group)
    after.update(press_key=press_key(press_key_position(before["press_key"]), after), label=press_label(after))
    if source.name == target.name and before == after:
        raise ValueError("目录名与组码均未改变")
    edit = _edit(work, before, after, source, target)
    checked = service.preview_edits({"edits": [edit]}, settings=settings)
    if not checked["ok"]:
        raise ValueError(checked["issues"][0]["message"])
    shortcut_root = link_index._shortcut_root_for_work(work)
    shortcut = shortcut_root / link_index._index_relpath_for(work, after)[0]
    if any(shortcut == shortcut_root / link_index._index_relpath_for(work, press)[0]
           for press in work["press"] if press["press_key"] != before["press_key"]):
        raise ValueError("新组码与其他版本的快捷方式重名，请先核实组别")
    plan = {"work_key": work_key, "name": work["name"], "record_ref": work["ref"], "press_group": group or "-",
            "old_path": old_path, "new_path": new_path, "old_target": str(source), "new_target": str(target),
            "old_press": before, "new_press": after, "shared_owners": list(owners),
            "old_ref": intake_inventory._refs(work, [before])[0], "new_ref": intake_inventory._refs(work, [after])[0],
            "old_shortcut": str(shortcut_root / link_index._index_relpath_for(work, before)[0]),
            "new_shortcut": str(shortcut), "root_identity": _identity(source.parent),
            "fingerprint": facts["fingerprint"], "completion": completion, "files": len(facts["files"])}
    return deepcopy(plan), checked["edits"][0]


def preview(settings, work_key, old_path, new_path, press_group):
    """No media, database, history, or shortcut writes until explicit approval."""
    return _prepare(settings, work_key, old_path, new_path, press_group)[0]


def _case_stage(source):
    # The intermediate tree must still be readable for fingerprinting and
    # rollback, even when one of its files is just below the Windows path limit.
    limit = len(source.name)
    prefix = ".intake-rename-" if limit >= 27 else ("." if limit > 1 else "")
    for _ in range(32):
        name = (prefix + secrets.token_urlsafe(24))[:limit]
        candidate = source.with_name(name)
        if name.casefold() != source.name.casefold() and not os.path.lexists(candidate):
            return candidate  # _rename rechecks and publishes exclusively.
    raise FileExistsError("未找到可用的同目录改名中转位置")


def _rename(source, target, plan):
    if (_identity(source.parent) != plan["root_identity"]
            or snapshot(source)["fingerprint"] != plan["fingerprint"]):
        raise ValueError("版本目录、媒体或作品根已变化，停止改名")
    if os.path.lexists(target):
        raise FileExistsError(f"目标位置已被占用，不能覆盖：{target}")
    if os.name == "nt":
        os.rename(source, target)  # Windows rejects an existing destination.
    else:
        # Linux fixtures must not overwrite even an empty racing directory.
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        if not hasattr(libc, "renameat2"):
            raise OSError("当前系统不支持排他目录改名")
        if libc.renameat2(-100, os.fsencode(source), -100, os.fsencode(target), 1):
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))


def apply(settings, plan):
    """Rebuild the approved edit under the same locks as the organizer."""
    with _completion().transaction(), catalog_write_transaction(settings.filesystem_root):
        fresh, edit = _prepare(settings, *(plan[k] for k in ("work_key", "old_path", "new_path", "press_group")))
        # An unrelated edit in the same year file is safe if this row's CAS
        # hash, position, and all the inspected bindings are still identical.
        reference = dict(plan["record_ref"], source_sha256=fresh["record_ref"]["source_sha256"])
        if dict(plan, record_ref=reference) != fresh:
            raise ValueError("作品、目录或完成标记已变化，请重新预览")
        return _commit(settings, fresh, edit)


def _commit(settings, plan, edit):
    source, target = Path(plan["old_target"]), Path(plan["new_target"])
    run_id = secrets.token_hex(16)
    case_only = source.name != target.name and source.name.casefold() == target.name.casefold()
    stage = _case_stage(source) if case_only else None
    journal = MediaExecution({"id": run_id, "source_path": str(source), "target_path": str(target), "_moves": []},
                             feature_data_root("directory-organizer") / "history")
    journal.save_receipt("rename-start", old_ref=plan["old_ref"], new_ref=plan["new_ref"],
                         source_fingerprint=plan["fingerprint"], stage=str(stage) if stage else "")
    location = source
    try:
        if source.name != target.name:
            if stage is not None:
                _rename(source, stage, plan)
                location = stage
            _rename(location, target, plan)
            location = target
        if (_identity(target.parent) != plan["root_identity"]
                or snapshot(target)["fingerprint"] != plan["fingerprint"]):
            raise ValueError("改名后目录身份或文件清单不符，请核对现场")
        journal.save_receipt("rename-verified")
        saved = service.apply_edits({"edits": [edit]}, settings=settings)
        if saved.get("db_committed") is False:
            raise ValueError("数据库未提交")
    except Exception as exc:
        if getattr(exc, "db_committed", False) is not False:
            raise ValueError(f"数据库提交状态待核对，保留目录及收据：{journal.journal}") from exc
        try:
            if location.name != source.name:
                if stage is not None and location != stage:
                    _rename(location, stage, plan)
                    location = stage
                _rename(location, source, plan)
            journal.receipt["state"] = "rolled-back"
            journal.save_receipt("rename-rolled-back")
        except (ValueError, OSError) as rollback:
            raise ValueError(f"回滚或收据写入未完成，请核对目录及收据：{journal.journal}") from rollback
        raise
    if not saved.get("db_committed"):
        raise ValueError(f"数据库提交状态待核对，保留目录及收据：{journal.journal}")
    issues = list(saved["issues"])
    try:
        journal.receipt["state"] = "complete"
        journal.save_receipt("rename-complete", db_committed=True, writes=saved["writes"])
    except (OSError, ValueError) as error:
        issues.append({"level": "warning", "message": f"数据库已保存，改名收据未写完：{error}"})
    updated = saved["records"][0] if saved["records"] else None
    return {**plan, "work_key": _key(updated) if updated else edit["record"]["id"],
            "saved_ref": updated["ref"] if updated else None, "db_committed": True,
            "writes": saved["writes"], "issues": issues, "receipt_path": str(journal.journal)}
