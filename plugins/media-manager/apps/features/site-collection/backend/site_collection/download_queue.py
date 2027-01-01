"""One explicitly started, descending yande.re job per open workspace.

The desktop owns the process lock. Web sessions share an active worker here.
Only a completed processor call advances the checkpoint. An interrupted item
is reconciled from its first byte by the processor when the user resumes.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import threading
import time

from image_manager.album_layout import library_root
from image_manager.yande_catalog import check_directory, integer, require_fields, text
from work_catalog_yaml.persistence import atomic_write_bytes
from . import index, ledger

_LOCK = threading.RLock()
_ACTIVE = {}
_BUSY = ("running", "pausing")
_RESUMABLE = ("paused", "failed")
_COUNTS = ("downloaded", "skipped", "failed")
_FILE = dict(file_id=0, file_bytes=0, file_total=0)
_IDLE = dict(state="idle", kind="pool", start_id=0, end_id=0, current_id=0, root="",
             done=0, total=0, downloaded=0, skipped=0, failed=0, message="", title="",
             updated_at="", item_downloaded=0, directory="", **_FILE)


class DownloadPaused(Exception):
    """Processor has safely stopped before committing the current number."""


def _roots():
    with index._LOCK:
        albums = index.current().albums
    candidates = set()
    for album in albums:
        home = Path(album.get("directory") or ".")
        root = library_root(home)
        for version in album["variants"]:
            path = Path(version["path"])
            if root is not None and path.is_relative_to(home):
                # Library roots are anchored by registered albums, never client-supplied paths.
                candidates.add(root)
                continue
            for folder in path.parents:
                if folder.name.casefold() == "packages":
                    candidates.add(folder)
                    break
    roots = []
    for path in sorted(candidates):
        try:
            check_directory(path)
        except (OSError, ValueError):
            # Invalid, offline and linked volumes must never be offered as write targets.
            continue
        if path.is_dir():
            roots.append(str(path))
    return roots


def _selection(values):
    if not isinstance(values, list) or not 1 <= len(values) <= 100:
        raise ValueError("请选择 1 至 100 个编号")
    ids = sorted((integer(value, "所选编号") for value in values), reverse=True)
    if len(set(ids)) != len(ids):
        raise ValueError("所选编号不能重复")
    return ids


def _number_at(row, done):
    # A completed job still displays the final processed number.
    offset = min(done, row["total"] - 1)
    return row["ids"][offset] if "ids" in row else row["start_id"] - offset


def _start(args, roots):
    require_fields(args, {"action", "kind", "start_id", "end_id", "ids", "root", "replace"})
    kind = args.get("kind")
    if kind not in ledger.KINDS or type(args.get("replace", False)) is not bool:
        raise ValueError("请选择 Pool 或 Post，并确认是否替换任务")
    if "ids" in args:
        if "start_id" in args or "end_id" in args:
            raise ValueError("所选编号和连续范围不能同时指定")
        ids = _selection(args["ids"])
        scope = dict(ids=ids, start_id=ids[0], end_id=ids[-1], total=len(ids))
    else:
        start = integer(args.get("start_id"), "起始编号")
        end = integer(args.get("end_id"), "结束编号", high=start)
        scope = dict(start_id=start, end_id=end, total=start - end + 1)
    root = Path(text(args.get("root"), "收藏根目录", 500))
    selected = next((value for value in roots if Path(value) == root), None)
    if not selected:
        raise ValueError("请选择已登记图集所在的本地图库目录，并检查磁盘是否在线")
    return dict(_IDLE, kind=kind, root=selected, current_id=scope["start_id"], **scope)


def _read(path):
    try:
        with ledger.plain(path).open("rb") as stream:
            raw = stream.read(16_385)
    except FileNotFoundError:
        return _IDLE.copy()
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=ledger._unique)
        row = doc["job"]
        version = doc["schema_version"]
        expected_fields = _IDLE.keys() | {"ids"} if version == 2 else _IDLE.keys()
        if (len(raw) > 16_384 or set(doc) != {"schema_version", "job"}
                or type(version) is not int or version not in (1, 2)
                or not isinstance(row, dict) or row.keys() != expected_fields
                or any(type(row[k]) is not type(v) for k, v in _IDLE.items())
                or row["kind"] not in ledger.KINDS or row["state"] not in (*_BUSY, *_RESUMABLE, "completed")
                or not 1 <= row["end_id"] <= row["start_id"] <= ledger.MAX_ID
                or not 0 <= row["done"] <= row["total"]
                or (row["state"] == "completed") != (row["done"] == row["total"])
                or not 0 <= row["item_downloaded"] <= row["downloaded"]
                or min(row[k] for k in (*_COUNTS, *_FILE)) < 0 or not Path(row["root"]).is_absolute()):
            raise ValueError
        if version == 2:
            ids = _selection(row["ids"])
            if (ids != row["ids"] or row["start_id"] != ids[0] or row["end_id"] != ids[-1]
                    or row["total"] != len(ids)):
                raise ValueError
        elif row["total"] != row["start_id"] - row["end_id"] + 1:
            raise ValueError
        if row["current_id"] != _number_at(row, row["done"]):
            raise ValueError
    except (KeyError, TypeError, ValueError, RecursionError) as exc:
        raise ValueError("下载断点损坏或版本不兼容，请检查 downloads/state.json") from exc
    if row["state"] in _BUSY:
        # Inspection is read-only, even after a crash. No automatic network work.
        row.update(state="paused", message="上次下载中断，点击继续以重新核对当前编号")
    return row


class DownloadQueue:
    def __init__(self, processor):
        self._processor = processor
        self._cancel = threading.Event()
        self._thread = None
        self._closed = False
        self._path = None
        self._refresh = 0
        self._roots = []
        self._job = _IDLE.copy()
        self._unsaved = False
        self._detail = ""

    def _save(self, *, job=None, **changes):
        # Starting a range must not inherit the previous job's explicit IDs.
        row = dict(self._job if job is None else job, **changes)
        row["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        # Existing range files stay on v1. Old readers reject v2 instead of
        # treating a sparse selection's bounds as a continuous download.
        data = ledger.encode(dict(schema_version=2 if "ids" in row else 1, job=row)).encode("utf-8")
        atomic_write_bytes(ledger.plain(self._path), data)
        self._job = row
        self._unsaved = False
        self._last_save = time.monotonic()

    def _snapshot(self):
        result = dict(self._job, roots=self._roots.copy())
        if "ids" in result:
            result["ids"] = result["ids"].copy()
        return result

    def call(self, body):
        if not isinstance(body, dict) or body.get("action") not in ("status", "start", "pause", "resume"):
            raise ValueError("请选择下载操作")
        action = body["action"]
        if action != "start":
            require_fields(body, {"action"})
        path = ledger.root() / "downloads" / "state.json"
        with _LOCK:
            if self._path != path and self._job["state"] in _BUSY:
                self._cancel.set()
                raise ValueError("工作区已切换，正在暂停原工作区的下载")
            active = _ACTIVE.get(path)
            if active and active._job["state"] in _BUSY:
                if action == "pause" and not active._cancel.is_set():
                    active._cancel.set()
                    active._save(state="pausing", message="正在暂停，等待当前操作安全退出")
                elif action not in ("pause", "status"):
                    raise ValueError("已有下载任务正在运行或暂停中")
                return active._snapshot()
            if action == "pause":
                raise ValueError("没有正在下载的任务")
            if self._path != path or action != "status" or time.monotonic() >= self._refresh:
                # Keep a disk fault visible until an explicit retry persists a
                # valid checkpoint. Polling must not revert to the old cursor.
                if self._path == path and self._unsaved:
                    row = self._job
                else:
                    row = _read(path)
                    self._unsaved = False
                self._roots = _roots()
                self._path = path
                self._job = row
                self._refresh = time.monotonic() + 10
            if action == "status":
                return self._snapshot()
            if self._closed:
                raise ValueError("管理器正在关闭，不能启动下载")
            if action == "start":
                if self._job["state"] in _RESUMABLE and body.get("replace") is not True:
                    raise ValueError("已有可继续的下载，开始新任务前请先确认替换断点")
                row = _start(body, self._roots)
            else:
                if self._job["state"] not in _RESUMABLE:
                    raise ValueError("没有可继续的下载任务")
                if self._job["root"] not in self._roots:
                    raise ValueError("原图库目录已离线或不再关联图集")
                row = dict(self._job, **_FILE)
            self._cancel.clear()
            self._save(job=row, state="running", message="准备核对下载目标")
            _ACTIVE[path] = self
            try:
                self._thread = threading.Thread(target=self._run, name="yande-download", daemon=True)
                self._thread.start()
            except Exception:
                del _ACTIVE[path]
                self._save(state="failed", failed=self._job["failed"] + 1, message="下载线程启动失败，请重试")
                raise
            return self._snapshot()

    def _report(self, **fields):
        require_fields(fields, {*_COUNTS, *_FILE, "message", "title", "directory"})
        with _LOCK:
            copied = fields.get("downloaded", 0)
            for key, value in fields.items():
                if key in ("message", "title", "directory"):
                    fields[key] = ledger.compact(value, 320)
                else:
                    integer(value, key, 0, 2**53 - 1)
                    if key in _COUNTS:
                        fields[key] += self._job[key]
            if copied:
                self._attempt += copied
                fields["item_downloaded"] = self._job["item_downloaded"] + copied
            if "skipped" in fields:
                # Already committed members from an interrupted attempt are not new skips.
                previous = self._job["item_downloaded"] - self._attempt
                fields["skipped"] = max(self._job["skipped"], fields["skipped"] - max(previous, 0))
            if fields.get("message"):
                self._detail = fields["message"]
            if self._cancel.is_set():
                fields.pop("message", None)
            if fields.keys() & set(_COUNTS) or time.monotonic() - self._last_save >= 1:
                self._save(**fields)
            else:
                self._job.update(fields)

    def _summary(self):
        job = self._job
        result = f"已处理 {job['total']} 个编号，下载 {job['downloaded']} 张"
        if job["skipped"]:
            result += f"，跳过 {job['skipped']} 项"
        if job["failed"]:
            result += f"，有 {job['failed']} 次失败记录"
        if self._detail:
            result += ("。" if job["total"] == 1 else f"。末项 #{job['current_id']} ") + self._detail
        return result

    def _run(self):
        try:
            while True:
                failures = self._job["failed"]
                self._attempt = 0
                self._detail = ""
                if self._cancel.is_set():
                    raise DownloadPaused
                if ledger.root() / "downloads" / "state.json" != self._path:
                    raise ValueError("工作区已切换，下载已中止")
                job = self._job
                root = Path(job["root"])
                check_directory(root)
                if not root.is_dir():
                    raise ValueError("图库目录已离线")
                self._processor(job["kind"], job["current_id"], root, self._report, self._cancel.is_set)
                with _LOCK:
                    done = self._job["done"] + 1
                    if done == self._job["total"]:
                        self._save(state="completed", done=done, message=self._summary())
                        del _ACTIVE[self._path]
                        return
                    self._save(done=done, current_id=_number_at(job, done), item_downloaded=0,
                               message="准备核对下一编号", title="", directory="", **_FILE)
        except DownloadPaused:
            self._finish("paused", "已暂停，继续时将重新核对当前编号")
        except Exception as exc:
            reason = str(exc) if isinstance(exc, (RuntimeError, ValueError)) else type(exc).__name__
            if isinstance(exc, TimeoutError):
                reason = "等待响应超时"
            self._finish("failed", f"编号 #{self._job['current_id']} 下载失败，请检查后继续。"
                         + ledger.compact(reason, 260), failed=max(failures + 1, self._job["failed"]))

    def _finish(self, state, message, **changes):
        with _LOCK:
            try:
                self._save(state=state, message=message, **changes)
            except (OSError, ValueError) as exc:
                self._unsaved = True
                self._job.update(state="failed", message=f"下载断点保存失败，请检查工作区磁盘（{type(exc).__name__}）",
                                 **changes)
            finally:
                del _ACTIVE[self._path]

    def close(self):
        with _LOCK:
            self._closed = True
            self._cancel.set()
            thread = self._thread
        if thread and thread.is_alive():
            thread.join()
