"""Coordinate a catalog edit, its media receipt and a scoped shortcut plan."""
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
import json
import os
from pathlib import Path
import secrets
import time

from catalog_library import archive_edits, intake_inventory
from collection_detail.save import catalog_write_transaction
from directory_organizer.archive_transfer import ArchiveTransfer, find_duplicate_release
from directory_organizer.completion import CompletionStore
from directory_organizer.execution import MediaExecution
from directory_organizer.intake_layout import ReleaseScan, directory_name
from directory_organizer.snapshots import digest, existing_directory, safe_target, snapshot
from directory_organizer.strategies import _safe_directory_name
from work_catalog_yaml.common.log_files import ensure_log_directory
from work_catalog_yaml.layout import application_root, feature_data_root, workspace_root
from work_catalog_yaml.media_groups import apply_add_media_group, preview_add_media_group, resolve_press_group
from work_catalog_yaml.media_groups_naming import (
    ExistingReleaseNameConflict, is_standard_release_name, release_directory_name, release_format_key,
)
from work_catalog_yaml.persistence import atomic_write_bytes


def _summary(value):
    value = " ".join(value.split())
    if len(value) > 320:
        raise ValueError("归档确认摘要过长，请缩短路径或分批选择版本")
    return value


def _overlap(left, right):
    return left.is_relative_to(right) or right.is_relative_to(left)


def _choose_destination(settings, args, inventory, scan):
    requested = args.get("target_root") or inventory["recommended_root"]
    if not requested and args["source_policy"] == "cleanup" and inventory["work_state"] == "both":
        # A move within the bound volume does not require room for another copy.
        requested = next((row["path"] for row in inventory["roots"] if row["bound"]), "")
    if not requested:
        raise ValueError("没有唯一可用的资源根。请用 get_work_inventory 核对同名目录、磁盘与剩余空间")
    root = next((r for r in inventory["roots"] if Path(r["path"]) == Path(requested)), None)
    if not root or not root["online"] or not root["writable"]:
        raise ValueError("目标盘未配置、离线或不可写，请重新选择资源根")
    base = safe_target(existing_directory(root["path"]))
    if inventory["work_state"] == "unbound":
        name = directory_name(args.get("folder_name") or _safe_directory_name(inventory["title"]))
        destination = safe_target(base / name)
        if inventory["same_name_directories"] and "target_root" not in args:
            raise ValueError("找到同名目录，请核对后明确指定 target_root 和作品目录名")
        if destination.exists() and "target_root" not in args:
            raise ValueError("总目录已存在，请核实归属后明确指定 target_root")
    elif inventory["work_state"] == "both" and root["bound"]:
        destination = safe_target(existing_directory(inventory["work_path"]))
        if "folder_name" in args and args["folder_name"] != destination.name:
            raise ValueError("已有作品不能改用其他总目录")
    else:
        raise ValueError("已有作品的目录不在所选资源根或不可用，请先核对原盘")
    if _overlap(scan.source, destination) or base.is_relative_to(scan.source):
        raise ValueError("来源和作品总目录不能重叠。已就位的版本请用追加收集技能")
    if "shared_folder" in args and ("target_root" not in args or directory_name(args["shared_folder"]) != destination.name):
        raise ValueError("共用目录须明确指定目标盘与完全一致的作品总目录名")
    return destination, base


@dataclass
class Archive:
    scan: ReleaseScan
    key: str
    root: Path
    base: Path
    policy: str
    rows: list
    targets: dict
    reasons: dict
    transfer: ArchiveTransfer
    move: bool
    edit: dict | None
    anchor: Path
    identity: tuple
    selected_groups: tuple
    shared_owners: tuple

    @property
    def paths(self):
        return [row["press_path"] for row in self.rows]

    def check_location(self, settings):
        intake_inventory.check_source(settings, self.scan.source)
        safe_target(self.root)
        info = self.anchor.stat()
        if (info.st_dev, info.st_ino) != self.identity:
            raise ValueError("目标磁盘或目录已更换，请重新预览")
        current = intake_inventory.inventory(settings, self.key)
        if not any(Path(row["path"]) == self.base and row["online"] and row["writable"]
                   for row in current["roots"]):
            raise ValueError("已选择的资源根配置或状态发生变化")
        if current["work_path"] and Path(current["work_path"]) != self.root:
            raise ValueError("作品的实际目录已改变")
        if intake_inventory.shared_root_owners(settings, self.root, self.key, self.paths) != self.shared_owners:
            raise ValueError("总目录的作品绑定发生改变，请重新预览")

    def movement(self, history):
        moves = [{"source": str(self.scan.source / entry["relative_path"]),
                  "target": str(self.root / self.targets[entry["relative_path"]]),
                  "signature": entry["signature"]} for entry in self.scan.facts["files"]]
        return MediaExecution({"id": secrets.token_hex(16), "source_path": str(self.scan.source),
                               "target_path": str(self.root), "_snapshot": self.scan.facts, "_moves": moves,
                               "release_groups": {row["press_path"]: row["press_group"] for row in self.rows}}, history)

    def commit(self, settings, completion, history):
        with completion.transaction():
            for selected, row in zip(self.selected_groups, self.rows, strict=True):
                if resolve_press_group(selected) != row["press_group"]:
                    raise ValueError("组简称已变化，请重新预览")
            if completion.get(self.scan.source) != self.scan.completion:
                raise ValueError("整理完成标记变化，请重新扫描")
            self.check_location(settings)
            if self.anchor != self.root and self.root.exists() and not self.transfer.journal.exists():
                raise ValueError("预览后出现同名作品目录，请核对后重新预览")
            if self.edit is None:
                archive_edits.verify_editions(settings, self.key, self.root, self.rows)
                return self.transfer.verify()
            archive_edits.validate_edit(settings, self.edit)
            if self.move:
                return self._move_and_register(settings, history)
            # Never hold the database lock while copying between disks.
            media = self.transfer.run()
            with catalog_write_transaction(settings.filesystem_root):
                self.check_location(settings)
                archive_edits.save_editions(settings, self.edit)
            return media

    def _move_and_register(self, settings, history):
        with catalog_write_transaction(settings.filesystem_root):
            archive_edits.validate_edit(settings, self.edit)
            if any(os.path.lexists(self.root / name) for name in self.paths):
                raise ValueError("版本目录已存在，请重新核对目标")
            media = self.movement(history)
            try:
                media.run()
                saved = archive_edits.save_editions(settings, self.edit)
            except Exception as exc:
                if getattr(exc, "db_committed", False) is not False:
                    raise ValueError(f"DB 状态待核对，请保留现场并检查收据 {media.journal}") from exc
                if media.rollback():
                    raise ValueError(f"移动未完全回滚，请核对收据 {media.journal}") from exc
                raise
            warnings = media.complete({"db_committed": True, "writes": saved["writes"]})
            warnings.extend(saved["issues"])
            return {"state": "moved", "receipt_path": str(media.journal), "warnings": warnings}


@dataclass
class Plan:
    action: str
    summary: str
    data: dict
    archive: Archive | None
    expires: float
    change: dict | None = None
    result: dict | None = None


class IntakeSession:
    """All state is private to the active workspace's serialized tool session."""
    def __init__(self, settings):
        self.settings = settings
        root = feature_data_root("directory-organizer")
        self.history = root / "history"
        self.completion = CompletionStore(root / "state" / "completed.json")
        self.scans = OrderedDict()
        self.plans = OrderedDict()

    def _scan(self, scan_id):
        if scan_id not in self.scans:
            raise ValueError("扫描已过期，请在同一会话重新扫描")
        return self.scans[scan_id][0]

    def _save(self, action, summary, data, archive=None, *, change=None):
        plan_id = "arc_" + secrets.token_hex(16)
        if len(self.plans) >= 24:
            self.plans.popitem(last=False)
        # The registry already validates its exact confirmation text, including spaces in names.
        if data.get("change") != "register_group":
            summary = _summary(summary)
        self.plans[plan_id] = Plan(action, summary, data, archive, time.monotonic() + 900, change)
        return self._describe(plan_id, 1)

    def _describe(self, plan_id, page):
        plan = self.plans[plan_id]
        info = {"status": "ready" if plan.action else "preview", "plan_id": plan_id,
                "operation": plan.action, "summary": plan.summary, **plan.data}
        if plan.action in ("apply_archive", ""):
            start = (page - 1) * 8
            rows = plan.archive.rows
            info.update(versions=rows[start:start + 8], version_count=len(rows), version_page_size=8)
            info.update(plan.archive.scan.file_page(page, plan.archive.targets, plan.archive.reasons))
        if plan.result is not None:
            status = "committed_unverified" if plan.result.get("status") == "committed_unverified" else "applied"
            info.update(status=status, result=plan.result, new_entries=[])
        return deepcopy(info)

    def call(self, name, args):
        now = time.monotonic()
        self.scans = OrderedDict((k, v) for k, v in self.scans.items() if v[1] > now)
        self.plans = OrderedDict((k, v) for k, v in self.plans.items() if v.expires > now)
        if name == "inspect_release":
            scan = ReleaseScan.read(args, self.completion)
            if len(self.scans) >= 8:
                self.scans.popitem(last=False)
            scan_id = secrets.token_hex(16)
            self.scans[scan_id] = (scan, now + 900)
            return {**scan.describe(args.get("page", 1)), "scan_id": scan_id}
        if name == "get_work_inventory":
            required = self._scan(args["scan_id"]).analysis["total_bytes"] if "scan_id" in args else 0
            info = intake_inventory.inventory(self.settings, args["work_key"], required_bytes=required, page=args.get("page", 1))
            if "press_paths" in args:
                info["shortcuts"] = self._links(args["work_key"], args["press_paths"])
            return info
        if name == "preview_add_collection":
            return self._collection_change(args)
        if name == "preview_archive":
            return self._preview(args)
        plan_id = args["plan_id"]
        plan = self.plans.get(plan_id)
        if plan is None:
            raise ValueError("计划过期、已修改或不属于本会话，请核对当前记录并重新预览")
        if name == "get_plan":
            return self._describe(plan_id, args.get("page", 1))
        if plan.action != name or plan.summary != args["summary"]:
            raise ValueError("计划类型或摘要不匹配，请重新核对预览")
        if plan.result is None:
            plan.result = self._apply(plan_id, plan)
            plan.expires = time.monotonic() + 900
        return deepcopy(plan.result)

    def _collection_change(self, args):
        if args["operation"] in ("register_group", "confirm_catalog"):
            proposal = preview_add_media_group(args["group_name"], args["press_group"],
                                                kind=args["group_kind"], members=args.get("members", []),
                                                confirm_catalog=args["operation"] == "confirm_catalog")
            if proposal["status"] == "existing":
                return proposal
            return self._save("apply_collection", proposal["summary"],
                              {"change": "register_group", "changes": deepcopy(proposal),
                               "new_entries": [] if proposal.get("confirm_catalog") else ["组简称"]}, change=proposal)

        from catalog_library import group_rename, rename_links
        if args["operation"] == "rename_work":
            from catalog_library import title_rename
            proposal = title_rename.preview(self.settings, args["work_key"], args["new_title"])
            if proposal.get("status") == "existing":
                return proposal
            links = rename_links.preview(self.settings, proposal)
            description = {k: proposal[k] for k in ("work_key", "old_title", "new_title", "old_target", "new_target",
                                                     "old_shortcut", "new_shortcut", "folders", "files")}
            summary = (f"作品改名《{proposal['old_title']}》→《{proposal['new_title']}》，"
                       f"同步独立作品目录、版本和分类目录（{proposal['files']} 个文件保留原名）、库名与快捷方式")
            return self._save("apply_collection", summary, {"change": "rename_work", "changes": description},
                              change={"rename": proposal, "links": links})
        key, old = args["work_key"], directory_name(args["press_path"])
        work, (row,) = intake_inventory._selected(self.settings, key, [old])
        title, fmt = work["name"], row["press_format"]
        code = resolve_press_group(row["press_group"])
        if not any(is_standard_release_name(old, title, fmt, group) for group in (code, row["press_group"])):
            raise ValueError("该版本使用自定义目录名，请在「作品数据 → 资源库目录 → 目录核对」核对实际路径与收集记录")
        count = sum(release_format_key(p["press_format"]) == release_format_key(fmt) for p in work["press"])
        incoming = ""
        if "incoming_group" in args:
            incoming = resolve_press_group(args["incoming_group"])
            if not incoming or incoming == code:
                raise ValueError("追加同格式版本时请核对不同的组简称，避免目录或快捷方式冲突")
            count += 1
        new = release_directory_name(title, fmt, code, format_count=count)
        if old == new and row["press_group"] == code:
            return {"status": "existing", "press_path": old, "press_group": code, "work_key": key}
        proposal = group_rename.preview(self.settings, key, old, new, code or "-")
        links = rename_links.preview(self.settings, proposal)
        description = {k: proposal[k] for k in ("work_key", "old_target", "new_target", "old_shortcut",
                                                 "new_shortcut", "press_group", "files")}
        suffix = f"，为同格式 {incoming} 版预留" if incoming else ""
        label = code or "无"
        if row["press_group"] != code:
            label = f"{row['press_group'] or '无'} → {label}"
        summary = f"规范《{title}》{old} → {new}，组 {label}，同步收集记录与快捷方式{suffix}"
        return self._save("apply_collection", summary, {"change": "normalize_directory", "changes": description},
                          change={"rename": proposal, "links": links})

    def _preview(self, args):
        scan = self._scan(args["scan_id"])
        for key, prior in list(self.plans.items()):
            if prior.archive and prior.result is None and prior.archive.scan.source == scan.source:
                del self.plans[key]
        if scan.soundtrack:
            if "cd_press_path" not in args:
                raise ValueError(scan.analysis["issues"][0]["message"])
            from . import cd_storage
            return cd_storage.preview(self, scan, args)
        if "cd_press_path" in args:
            raise ValueError("仅独立音乐包可指定 cd_press_path")
        intake_inventory.check_source(self.settings, scan.source)
        if snapshot(scan.source)["fingerprint"] != scan.facts["fingerprint"]:
            raise ValueError("来源文件已变化，请重新扫描")
        if "file_ranges" in args:
            if args["source_policy"] == "cleanup":
                raise ValueError("分批归档只能预览或复制保留原件")
            scan = scan.select(args["file_ranges"])
        work_key = args["work_key"]
        work = archive_edits.selected_work(self.settings, work_key)
        categories = {"日漫": ("japan", "animation"), "韩剧": ("korea", "television"), "日剧": ("japan", "television")}
        if scan.category in categories and categories[scan.category] != (work["country"], work["domain"]):
            raise ValueError("所选作品与资源分类不一致，请重新核对作品")
        info = intake_inventory.inventory(self.settings, work_key, required_bytes=scan.analysis["total_bytes"])
        root, base = _choose_destination(self.settings, args, info, scan)
        for protected in (workspace_root(), application_root(), Path(self.settings.filesystem_root)):
            if _overlap(scan.source, protected) or _overlap(root, protected):
                raise ValueError("归档媒体不能与程序或数据工作区重叠")
        anchor = root if root.exists() else base
        location = anchor.stat()
        policy = args["source_policy"]
        move = policy == "cleanup" and scan.facts["identity"][0] == location.st_dev

        def layout(existing):
            rows, targets, reasons = scan.layout(args, work["name"], existing=existing)
            transfer = ArchiveTransfer(scan.source, root, scan.full_snapshot or scan.facts, targets, self.history,
                                       scan.transfer_id(root, targets, policy),
                                       selected_files=set(targets) if scan.full_snapshot is not None else None,
                                       release_groups={r["press_path"]: r["press_group"] for r in rows})
            return rows, targets, reasons, transfer

        try:
            rows, targets, reasons, transfer = layout(work["press"])
        except ExistingReleaseNameConflict:
            # A retry of a completed copy must not count the same edition twice.
            if move or policy == "preview":
                raise
            rows, targets, reasons, transfer = layout(())
            if not transfer.journal.exists() or not all(
                    any(archive_edits._same_version(p, row) for p in work["press"]) for row in rows):
                raise
        resuming = not move and transfer.journal.exists()
        if not move and not resuming and scan.analysis["total_bytes"] > next(
                row["free_bytes"] for row in info["roots"] if Path(row["path"]) == base):
            raise ValueError("目标空间不足，请重新选择资源根")
        paths = [row["press_path"] for row in rows]
        owners = intake_inventory.shared_root_owners(self.settings, root, work_key, paths)
        if owners and "shared_folder" not in args:
            raise ValueError("目标作品总目录已关联其他作品，请核实同系列后用 shared_folder 指定共用目录")
        if not resuming and any(os.path.lexists(root / name) for name in paths):
            raise ValueError("已有同名版本目录，请核对后登记原目录或更换版本目录名")
        if resuming and all(any(p["press_path"] == name for p in work["press"]) for name in paths):
            archive_edits.verify_editions(self.settings, work_key, root, rows)
            edit = None
        else:
            edit = archive_edits.preview_editions(self.settings, work, root, rows)
            if work["press"]:
                existing = intake_inventory.online_editions(self.settings, work)
                files = {row["relative_path"]: row for row in scan.facts["files"]}
                for version in scan.analysis["versions"]:
                    contents = [files[path] for path in version["_files"]]
                    duplicate = find_duplicate_release(scan.source, contents, existing)
                    if duplicate:
                        raise ValueError(f"{version['version_id']} 与已登记版本的文件内容完全相同，请复用 {duplicate}")
        archive = Archive(scan, work_key, root, base, policy, rows, targets, reasons, transfer, move, edit,
                          anchor, (location.st_dev, location.st_ino), tuple(args["press_groups"]), owners)
        action = "" if policy == "preview" else "apply_archive"
        mode = "仅预览" if not action else "同卷移动" if move else "复制保留原件" if policy == "keep" else "复制，核验后另行清理"
        if scan.full_snapshot is not None:
            mode += "（仅所选文件）"
        if owners:
            mode += f"（与 {len(owners)} 个条目共用总目录）"
        additions = []
        if edit is not None:
            for row in rows:
                block = f"补充收集「{row['continuation_title']}」" if row["continuation_title"] else "主收集"
                additions.append(f"{block} {row['press_format']}/{row['press_group'] or '无组'}")
        change = "新增" + "、".join(additions) if additions else "仅核验已有版本"
        summary = f"{mode}《{work['name']}》{change}，{len(targets)} 个文件，{scan.source} → {root}"
        return self._save(action, summary, {"work_key": work_key, "source_policy": policy, "mode": mode,
                          "new_entries": additions,
                          "work_path": str(root), "bytes": scan.analysis["total_bytes"],
                          "resuming": resuming, "mapping_digest": digest(targets),
                          "shared_work_keys": list(owners[:32]), "shared_work_count": len(owners)}, archive)

    def _links(self, key, paths, archive=None):
        preview = intake_inventory.shortcut_preview(self.settings, key, paths)
        if preview["status"] == "ready":
            summary = f"为《{archive_edits.selected_work(self.settings, key)['name']}》补建 {preview['creatable']} 个快捷方式"
            return self._save("apply_shortcuts", summary, {"work_key": key, "press_paths": paths, "links": preview}, archive)
        if preview["status"] == "verified":
            preview = intake_inventory.verify_shortcuts(self.settings, key, paths)
            return self._after_links(preview, archive)
        return preview

    def _after_links(self, result, archive):
        if archive and not archive.move and archive.policy == "cleanup":
            summary = f"清理 {archive.scan.source} 中已归档至 {archive.root} 的 {len(archive.targets)} 个源文件"
            result["cleanup"] = self._save("cleanup_source", summary, {"work_key": archive.key,
                                          "press_paths": archive.paths}, archive)
        return result

    def _index_receipt(self, result):
        # The transfer and move journals have separate append-only protocols.
        # Reference their existing filename without duplicating personal paths,
        # input parameters, errors or executable confirmation handles.
        directory = self.history / "intake"
        row = {
            "version": 1, "plan_id": result["plan_id"], "work_key": result["work_key"],
            "receipt": Path(result["media"]["receipt_path"]).name,
            "db_committed": True, "status": result["status"],
            "verification": result["verification"]["status"],
            "shortcuts": result["shortcuts"]["status"],
            "cleanup": result["shortcuts"].get("cleanup", result.get("cleanup", {})).get("status", "none"),
        }
        try:
            ensure_log_directory(directory)
            atomic_write_bytes(directory / (row["plan_id"] + ".json"), json.dumps(row).encode("utf-8"))
        except (OSError, ValueError) as exc:
            result["history"] = {"status": "failed", "error": type(exc).__name__,
                                 "message": "已提交，但回执索引未更新。请保留媒体回执核对，勿重复归档。"}
            return False
        return True

    def _apply(self, plan_id, plan):
        archive = plan.archive
        if plan.action == "apply_collection":
            if plan.data["change"] == "register_group":
                return apply_add_media_group(plan.change, summary=plan.summary)
            from catalog_library import rename_links
            rename = plan.change["rename"]
            if (plan.data["change"] == "normalize_directory"
                    and resolve_press_group(rename["old_press"]["press_group"]) != rename["new_press"]["press_group"]):
                raise ValueError("原组名的简称已变化，请重新预览")
            saved = rename_links.apply(self.settings, plan.change["rename"], plan.change["links"])
            return {"status": "applied", **{k: saved[k] for k in (
                "db_committed", "work_key", "issues", "new_target", "new_shortcut", "receipt_path", "shortcuts")}}
        if plan.action == "apply_archive":
            if plan.data.get("change") == "store_cd":
                return archive.commit(self.settings, self.completion, self.history)
            media = archive.commit(self.settings, self.completion, self.history)
            if archive.edit:
                archive.key = archive.edit["record"]["id"]
            # From here on the serialized session must return the receipt even if
            # catalog readback or shortcut planning becomes unavailable.
            result = plan.result = {
                "status": "committed_unverified", "plan_id": plan_id, "db_committed": True,
                "work_key": archive.key, "press_paths": archive.paths, "media": media,
                "verification": {"status": "pending", "message": "已提交，待核对。请按回执检查资源和作品记录，勿重复归档。"},
                "shortcuts": {"status": "blocked"}, "cleanup": {"status": "blocked"},
            }
            if not self._index_receipt(result):
                return result
            try:
                archive_edits.verify_editions(self.settings, archive.key, archive.root, archive.rows)
            except Exception as error:
                result["verification"].update(status="failed", reason=str(error)[:500] or type(error).__name__)
                self._index_receipt(result)
                return result
            result.update(status="applied", verification={"status": "verified"})
            del result["cleanup"]  # Only _after_links may issue a source cleanup plan.
            try:
                result["shortcuts"] = self._links(archive.key, archive.paths, archive)
            except (ValueError, OSError, RuntimeError) as error:
                result["shortcuts"] = {"status": "blocked", "reason": str(error)[:500],
                                       "next": "已登记，请用 get_work_inventory 携带 press_paths 复查快捷方式"}
            self._index_receipt(result)
            return result
        if plan.action == "apply_shortcuts":
            result = intake_inventory.shortcut_apply(self.settings, plan.data["work_key"],
                                                      plan.data["press_paths"], plan.data["links"]["plan_id"])
            return self._after_links(result, archive)
        if plan.action == "cleanup_source" and archive.policy == "cleanup" and not archive.move:
            with self.completion.transaction(), catalog_write_transaction(self.settings.filesystem_root):
                if self.completion.get(archive.scan.source) != archive.scan.completion:
                    raise ValueError("来源完成标记发生变化，请重新核对")
                archive.check_location(self.settings)
                archive_edits.verify_editions(self.settings, archive.key, archive.root, archive.rows)
                intake_inventory.verify_shortcuts(self.settings, archive.key, archive.paths)
                return archive.transfer.cleanup()
        raise ValueError("无可执行的归档计划，请重新预览")
