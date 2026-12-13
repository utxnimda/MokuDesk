"""Keep a whole music package under one registered edition, without catalog edits."""
from dataclasses import dataclass, field
import os
from pathlib import Path
import shutil

from catalog_library import intake_inventory
from collection_detail import link_index
from collection_detail.catalog_edit_service import resolve_record_directory
from directory_organizer.archive_transfer import ArchiveTransfer
from directory_organizer.intake_layout import ReleaseScan, directory_name
from directory_organizer.snapshots import digest, existing_directory, safe_target, snapshot
from work_catalog_yaml.layout import application_root, workspace_root
from work_catalog_yaml.media_groups_naming import is_music_format


def _identity(path):
    info = existing_directory(str(path)).lstat()
    return info.st_dev, info.st_ino


def _overlap(a, b):
    return a.is_relative_to(b) or b.is_relative_to(a)


def _completion_state(store, scan, album):
    entries = store.read()
    if store.get(scan.source, entries=entries) != scan.completion:
        raise ValueError("来源完成标记已变化，请重新扫描")
    # Include tombstones so a mark/unmark cycle also invalidates a preview.
    relevant = {}
    for key, entry in entries.items():
        path = Path(key)
        if _overlap(path, scan.source) or _overlap(path, album):
            if entry["completed"] and os.path.lexists(path) and list(_identity(path)) == entry["identity"]:
                raise ValueError(f"目录已标记整理完成，不能暂存音乐包，请在「作品数据 → 资源库目录 → 目录核对」检查标记：{path}")
            relevant[key] = entry
    return digest(relevant)


def _destination(settings, completion, scan, key, name):
    intake_inventory.check_source(settings, scan.source)
    work, (press,) = intake_inventory._selected(settings, key, [name])
    categories = {"日漫": ("japan", "animation"), "韩剧": ("korea", "television"), "日剧": ("japan", "television")}
    if scan.category in categories and categories[scan.category] != (work["country"], work["domain"]):
        raise ValueError("所选作品与资源分类不一致，请重新核对作品")
    if is_music_format(press["press_format"]):
        raise ValueError("请选择已有视频版本，保留旧音乐收集原状")
    if any(row is not press and row["press_path"].split("/")[0].casefold() == name.casefold()
           for row in work["press"]):
        raise ValueError("该目录下另有版本绑定，请先核对收集路径")

    root = safe_target(resolve_record_directory(work))
    repo = intake_inventory._repository(settings)
    base = repo.root_for(root)
    edition = safe_target(root / directory_name(press["press_path"].rstrip("/")))
    if not base or root == base or any(p.is_relative_to(edition) for p in repo.roots):
        raise ValueError("作品和版本目录必须位于已配置资源根内，不能占用资源根")
    protected = (workspace_root(), application_root(), Path(settings.filesystem_root),
                 *link_index.shortcut_roots(resolve_links=False))
    if any(_overlap(root, p) or _overlap(scan.source, p) for p in protected):
        raise ValueError("音乐包不能与程序、数据工作区或快捷方式目录重叠")
    owners = intake_inventory.shared_root_owners(settings, root, key, [name])
    default = directory_name(edition.name + "_CD")
    matches = [p for p in edition.iterdir() if p.name.casefold() in ("cd", default.casefold())]
    if len(matches) > 1:
        raise ValueError("版本中存在多个 CD 分类目录，请先核对")
    cd = safe_target(matches[0] if matches else edition / default)
    album = safe_target(cd / directory_name(scan.source.name))
    if not os.access(cd if matches else edition, os.W_OK):
        raise ValueError("版本的 CD 目录不可写，请核对磁盘与权限")
    proof = (work["ref"]["record_sha256"], owners, base, _identity(base), _identity(root), _identity(edition),
             _completion_state(completion, scan, album))
    return work["name"], album, owners, proof, _identity(cd) if matches else None


@dataclass
class _MusicCopy:
    scan: ReleaseScan
    key: str
    album: Path
    proof: tuple
    cd_identity: tuple | None
    transfer: ArchiveTransfer
    targets: dict
    reasons: dict
    rows: list = field(default_factory=list)

    def _check(self, settings, completion):
        _, album, _, proof, identity = _destination(settings, completion, self.scan, self.key, self.album.parent.parent.name)
        if album != self.album or proof != self.proof:
            raise ValueError("作品、版本、资源盘或完成标记已变化，请重新预览")
        # The transfer creates a missing CD folder. On retry it verifies that
        # folder's identity against the receipt before touching staged files.
        if self.cd_identity != identity and (self.cd_identity is not None or not self.transfer.journal.exists()):
            raise ValueError("CD 目录已变化，请重新预览")

    def commit(self, settings, completion, history):
        with completion.transaction():
            self._check(settings, completion)
            media = self.transfer.run()
            self._check(settings, completion)
        return {"status": "applied", "db_committed": False, "work_key": self.key,
                "cd_path": str(self.album), "media": media}


def preview(session, scan, args):
    if (not scan.soundtrack or args.keys() != {"work_key", "scan_id", "cd_press_path", "press_groups", "source_policy"}
            or args["press_groups"] != [] or args["source_policy"] not in ("keep", "preview")):
        raise ValueError("音乐包仅可指定已登记版本的 cd_press_path、空 press_groups 和 preview 或 keep，保留完整来源")
    key, policy = args["work_key"], args["source_policy"]
    name = directory_name(args["cd_press_path"])
    title, album, owners, proof, cd_identity = _destination(session.settings, session.completion, scan, key, name)
    if snapshot(scan.source)["fingerprint"] != scan.facts["fingerprint"]:
        raise ValueError("来源文件已变化，请重新扫描")
    cd, root = album.parent, album.parents[2]
    # Publish just the original package as one exclusive unit, leaving any
    # siblings in the CD folder untouched. Even a complete copy cannot clean up.
    targets = {row["relative_path"]: album.name + "/" + row["relative_path"] for row in scan.facts["files"]}
    transfer = ArchiveTransfer(scan.source, cd, scan.facts, targets, session.history,
                               scan.transfer_id(cd, targets, "store_cd:" + key), selected_files=set(targets))
    resuming = transfer.journal.exists()
    if not resuming:
        if os.path.lexists(album):
            raise ValueError("CD 目录已有同名音乐包，不能覆盖")
        if shutil.disk_usage(cd if cd_identity else cd.parent).free < transfer.total:
            raise ValueError("目标盘空间不足，未开始暂存")
    mapped = {path: (cd / target).relative_to(root).as_posix() for path, target in targets.items()}
    archive = _MusicCopy(scan, key, album, proof, cd_identity, transfer, mapped,
                         dict.fromkeys(mapped, "音乐包按原名、原层级暂存至已有版本的 CD 分类"))
    action = "apply_archive" if policy == "keep" else ""
    mode = "复制暂存并保留原件" if action else "仅预览暂存"
    summary = f"{mode}《{title}》音乐包，{len(targets)} 个文件，不登记收集或建链接，{scan.source} → {album}"
    return session._save(action, summary, {"change": "store_cd", "work_key": key, "source_policy": policy,
                         "mode": mode, "work_path": str(root), "cd_path": str(album), "bytes": transfer.total,
                         "resuming": resuming, "mapping_digest": digest(mapped),
                         "shared_work_keys": list(owners[:32]), "shared_work_count": len(owners)}, archive)
