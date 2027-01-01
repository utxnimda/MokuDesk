"""Manager-owned transfers. One source snapshot per number, one publication per file."""
from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import time

from image_manager import album_layout, auto_covers, service as albums, yande_sync
from image_manager.yande_catalog import check_directory, loose_title, shared_match
from image_manager.yande_local import inspect_local
from image_manager.yande_source import YandeNotFound
from . import index, ledger, service, yande
from .download_queue import DownloadPaused
from .originals import workspace_source


def _stopped(cancelled):
    if cancelled():
        raise DownloadPaused


def _decision(idx, kind, number):
    row = idx.db.execute("SELECT decision FROM fact WHERE kind=? AND number=?", (kind, number)).fetchone()
    return bool(row and row[0] in ("later", "ignore"))


def _folder(base, *names):
    check_directory(base)
    for name in names:
        base = base / name
        check_directory(base)
        base.mkdir(exist_ok=True)
        check_directory(base)
    return base


def _new_album(root, records, grouped_path, title):
    """An existing flat book or unregistered directory must not be silently reused."""
    flat_path = root / grouped_path.name
    grouped = album_layout.uses_groups(root, records)
    path = grouped_path if grouped else flat_path
    protected = {flat_path, grouped_path}
    if grouped:
        protected.add(grouped_path.parent)
    if any(Path(r.get("directory") or ".") in protected for r in records):
        return None, "图集目录或分组目录已登记，请先核对"
    check_directory(path)
    if os.path.lexists(flat_path) or os.path.lexists(grouped_path):
        return None, "新目录已被占用，保留文件并等待人工核对"
    return {"directory": str(path), "title": title}, ""


def _target(kind, number, root, records):
    """Never derive a path from web text. Reuse an existing version after a move."""
    library = root.name.casefold() == "albums"
    if kind == "pool":
        owned = [row for row in records if any(s["platform"] == "yande.re" and s["kind"] == "pool"
                 and s["externalId"] == str(number) for s in row["sources"])]
        if len(owned) > 1:
            return None, "同一 Pool 关联了多个图集，请先核对归属"
        if owned:
            row, = owned
            if len(row["variants"]) != 1:
                return None, "图集有多个版本，请在详情中指定补收版本"
            path = Path(row["variants"][0]["path"])
            if not path.is_relative_to(root) or not path.is_dir():
                return None, "原版本已离线或位于其他目录，请核对归属"
            check_directory(path)
            return dict(album_id=row["id"], variant_index=0, directory=str(path)), ""
        title = f"待核实 · Pool {number:06}"
        if library:
            return _new_album(root, records, root / album_layout.INCOMING / f"Pool {number:06}", title)
        path = _folder(root, "Incoming", "yande.re") / f"Pool {number:06}"
    else:
        first = number // 1000 * 1000
        span = f"{first:07}-{first+999:07}"
        old = root / "Other" / f"yande.re Post {span}"
        title = loose_title(number)
        if library:
            path = album_layout.archive_path(root, title, title)
            candidates = {path, root / title, root / "[汉字]" / title}
            base = album_layout.yande_root(root)
            station = album_layout.yande_folder(root, number)
            shared = album_layout.uses_groups(root, records)
        else:
            path = root / "Library" / "Loose" / "yande.re" / f"Post {span}"
            candidates = {path, old}
        matches = []
        for row in records:
            home = Path(row.get("directory") or ".")
            for i, version in enumerate(row["variants"]):
                folder = Path(version["path"])
                if library and folder.is_relative_to(base):
                    # Keep existing flat records in place. For a new range, only
                    # the exact numeric group derived from the Post is writable.
                    if "fileNames" not in version and folder in (base, station):
                        return None, "站点目录已登记为独占版本，请先核对"
                    if album_layout.yande_base(folder) == base:
                        shared = True
                    if version.get("yandePostIds") and shared_match(version, number):
                        if len(row["variants"]) != 1 or home != folder:
                            return None, "共享散图有多个版本或登记目录不一致，请先核对"
                        if (folder not in (base, station) or "fileNames" not in version
                                or folder == station and any(loose_title(n) != title for n in version["yandePostIds"])):
                            return None, "已登记的散图与站点万号段目录不一致，请先核对"
                        matches.append((row, i))
                    continue
                if folder in candidates or (home in candidates and folder.is_relative_to(home)):
                    matches.append((row, i))
        if matches:
            if len(matches) != 1:
                return None, "同号段有多个散图目录，请先核对"
            row, i = matches[0]
            folder = Path(row["variants"][i]["path"])
            if not folder.is_dir() or any(s["kind"] == "pool" for s in row["sources"]):
                return None, "散图号段离线或已绑定其他图集"
            check_directory(folder)
            return dict(album_id=row["id"], variant_index=i, directory=str(folder)), ""
        if library:
            if shared:
                if any(os.path.lexists(candidate) for candidate in candidates):
                    return None, "旧散图号段目录尚未登记，请先核对"
                check_directory(station)
                return {"directory": str(station), "title": title}, ""
            return _new_album(root, records, path, title)
        if os.path.lexists(old):
            return None, "原散图目录未关联，请先核对"
        _folder(root, "Library", "Loose", "yande.re")
        title = f"yande.re {title}"
    if os.path.lexists(path):
        return None, "新目录已被占用，保留文件并等待人工核对"
    return {"directory": str(path), "title": title}, ""


def _receipt(kind, n, title, numbers, posts, *, failure=""):
    """Recheck the current files using the downloaded metadata before recording coverage."""
    with index._LOCK:
        idx = index.current()
        stamp, records = idx.stamp, idx.albums
    if failure:
        row = dict(number=n, title=title, state="failed", reason=failure,
                   total=0, verified=0, missing=0, variants=0, items=[])
    else:
        items = list(yande._inspect(numbers, posts, records, n if kind == "pool" else None))
        row = yande._summary(n, title, items)
    summary = f"下载核对 {kind.title()} #{n}，已核验 {row['verified']} 张，缺失 {row['missing']} 张"
    event = dict(action="scan", kind=kind, time=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 start=n, end=n, rows=[row], summary=summary)
    service._apply(service.Proposal(stamp, event, [], time.monotonic()+60))
    return row


class _Snapshot:
    """A read-only source for the existing sync planner. Never accepts network input from the UI."""
    def __init__(self, kind, number, title, posts):
        self.kind, self.number, self.title, self.records = kind, number, title, posts

    def pool(self, number):
        if self.kind != "pool" or self.number != number:
            raise ValueError("下载范围与 Pool 不一致")
        return dict(id=number, name=self.title, posts=list(self.records.values()))

    def posts(self, ids):
        if self.kind != "post" or ids != [self.number]:
            raise ValueError("下载范围与 Post 不一致")
        return self.records


class DownloadProcessor:
    def __init__(self):
        self.source = None

    def __call__(self, kind, number, root, report, cancelled):
        def tick(post, count):
            _stopped(cancelled)
            if post:
                report(file_id=post["id"], file_bytes=count, file_total=post["file_size"])

        with index._LOCK:
            ignored = _decision(index.current(), kind, number)
        if ignored:
            report(skipped=1, message="已按站点意愿跳过暂缓或忽略的编号")
            return
        _stopped(cancelled)
        report(message=f"核对 {kind.title()} #{number} 的来源与本地版本")
        if self.source is None:
            self.source = workspace_source(progress=tick)
        else:
            self.source._progress = tick
        selector = dict(pool_id=number) if kind == "pool" else dict(post_ids=[number])
        try:
            numbers, posts, title = yande_sync._request(selector, self.source)
        except YandeNotFound:
            reason = "站点未找到该编号，已留待复查"
            _receipt(kind, number, "", [], {}, failure=reason)
            report(failed=1, message=reason)
            return
        _stopped(cancelled)
        title = " ".join(title.replace("_", " ").split())
        report(title=title or f"{kind.title()} #{number}")
        snapshot = _Snapshot(kind, number, title, posts)
        with index._LOCK:
            idx = index.current()
            blocked = {n for n in numbers if _decision(idx, "post", n)}
            records = idx.albums
        eligible = [n for n in numbers if n not in blocked and not yande_sync._eligibility(n, posts.get(n))]
        target, reason = _target(kind, number, root, records) if eligible else (None, "")
        count = 0
        if target:
            folder = Path(target["directory"])
            report(directory=str(folder))
            known = inspect_local(records, folder, [posts[n] for n in eligible], verify_quality=True,
                                  target_album_id=target.get("album_id", ""))
            eligible = [n for n in eligible if known[n]["status"] != "present"]
            for position, n in enumerate(eligible, 1):
                _stopped(cancelled)
                with index._LOCK:
                    current = index.current()
                    if _decision(current, kind, number) or _decision(current, "post", n):
                        continue
                    if kind == "pool" and "album_id" in target:
                        owners = current.owners.get(("pool", number), {})
                        owner = owners.get(target["album_id"])
                        if not owner or len(owner["variants"]) != 1:
                            raise ValueError("下载期间图集归属或版本已变化，请核对后继续")
                report(message=f"核对第 {position}/{len(eligible)} 张 · Post {n}",
                       file_id=n, file_bytes=0, file_total=posts[n]["file_size"])
                view, plan = yande_sync.preview({**selector, **target}, source=snapshot,
                                               member_ids={n} if kind == "pool" else None)
                if not plan:
                    if view["status"] in ("blocked", "needs_target"):
                        reason = view["items"][0].get("reason") or "来源或版本不明确，请核对"
                    continue
                shared = (kind == "post" and root.name.casefold() == "albums"
                          and (folder == album_layout.yande_folder(root, n)
                               or "album_id" in target and folder == album_layout.yande_root(root)))
                if plan.target.path != folder or not (folder.is_relative_to(root) or shared):
                    raise ValueError("目标目录已改变，已停止下载")
                if "album_id" in target:
                    if plan.target.row["id"] != target["album_id"] or plan.files is None or (kind == "pool" and
                            (plan.target.new_source or len(plan.target.row["variants"]) != 1)):
                        raise ValueError("原版本或来源已变化，请核对后继续")
                elif plan.target.row["id"]:
                    raise ValueError("新的归属已登记，请核对后继续")
                if plan.target.new_variant and plan.files is not None and not shared:
                    raise ValueError("目录已被占用，请检查本地文件")
                if kind == "pool" and not plan.target.row["id"]:
                    # Site titles are quotes for search, never verified bibliographic claims.
                    plan.target.row.update(originalTitle=title, tags=["资料待核实"])
                if root.name.casefold() == "albums" and not plan.target.row["id"]:
                    plan.target.row.update(directory=str(folder),
                                           archiveState="Unidentified" if kind == "pool" else "Loose")
                _stopped(cancelled)
                report(message=f"收录第 {position}/{len(eligible)} 张 · Post {n}")
                result = yande_sync.apply(plan, source=self.source)
                if result["status"] != "applied":
                    reason = "画面比对未通过，保留原件"
                    continue
                count += 1
                target = dict(album_id=result["album_id"], variant_index=result["variant_index"],
                              directory=str(folder))
                report(downloaded=len(result["downloaded_ids"]))
        _stopped(cancelled)
        if kind == "pool" and target and "album_id" in target:
            report(message="选取本地图集封面")
            try:
                auto_covers.apply_cover({"albumId": target["album_id"], "revision": albums.list_albums({})["revision"]})
            except (OSError, ValueError) as exc:
                reason = f"封面生成失败，请在作品库重试（{type(exc).__name__}）"
        _stopped(cancelled)
        report(message="回读原图并登记站点收集台账")
        row = _receipt(kind, number, title, numbers, posts)
        failed = row["state"] in ("failed", "offline", "conflict", "unregistered")
        report(message=reason or row["reason"] or f"已核验 {row['verified']}/{row['total']} 张",
               skipped=max(0, len(numbers)-count), failed=int(failed or bool(reason)))
