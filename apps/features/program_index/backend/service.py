"""Program index RPC and the lifecycle of one local discovery task."""

from __future__ import annotations

import atexit
import ntpath
import os
import re
import sqlite3
import threading
from pathlib import Path

from opendesk_worker.protocol import ProtocolError
from opendesk_worker.registry import MethodRegistry, MethodResult

from . import discovery, launcher
from .catalog import Catalog


_SOURCES = {"start-menu", "desktop", "registered-app", "app-path", "directory", "install-directory", "portable-directory"}
_ACTIVE = {"running", "cancelling"}


def invalid(message):
    return ProtocolError("INVALID_PARAMS", message)


def checked_id(value):
    if not isinstance(value, str) or re.fullmatch("[0-9a-f]{64}", value) is None:
        raise invalid("程序或入口 ID 无效，请刷新列表。")
    return value


def page(params):
    offset, limit = params.get("offset", 0), params.get("limit", 12)
    if type(offset) is not int or not 0 <= offset <= 2**31 - 1 or type(limit) is not int or not 1 <= limit <= 12:
        raise invalid("分页起点必须为非负整数，每页可返回 1 至 12 项。")
    return offset, limit


def list_options(params):
    search = text(params.get("search", ""), 128)
    category = text(params.get("category", ""), 32)
    source = params.get("source", "")
    if not isinstance(source, str) or (source and source not in _SOURCES):
        raise invalid("未知的扫描来源。")
    return search, category, source, *page(params)


def text(value, max_length):
    if not isinstance(value, str) or len(value) > max_length or (value and not value.isprintable()):
        raise invalid(f"请输入最多 {max_length} 个可显示字符。")
    return value.strip()


def storage_error(exc):
    detail = getattr(exc, "sqlite_errorname", None) or type(exc).__name__
    return ProtocolError("INDEX_STORAGE", f"无法读取或保存程序索引（{detail}），请检查本地数据目录、可用空间及其他写入操作。")


class ProgramIndex:
    def __init__(self, directory):
        self.catalog = Catalog(directory)
        self.lock = threading.RLock()
        self.cancel_event = threading.Event()
        self.thread = None
        self.job = {"status": "idle", "stage": "", "found": 0, "error": None}

    def state(self, _params):
        with self.lock:
            _, summary = self.catalog.summary()
            return {**summary, "fixedDrives": discovery.list_fixed_drives(), "scan": self.job.copy()}

    def roots(self, params):
        roots = params["roots"]
        if not isinstance(roots, list) or len(roots) > 32:
            raise invalid("最多可指定 32 个本机扫描目录。")
        normalized = {}
        for root in roots:
            if not isinstance(root, str) or not root or not root.isprintable() or len(root) > 32767:
                raise invalid("扫描目录必须是有效的本机绝对路径。")
            try:
                path = discovery.validate_root(root)
            except ValueError as exc:
                raise invalid(str(exc)) from None
            normalized[ntpath.normcase(path)] = path
        with self.lock:
            if self.job["status"] in _ACTIVE:
                raise ProtocolError("SCAN_BUSY", "请等待扫描完成或取消扫描，再修改目录。")
            self.catalog.set_roots(list(normalized.values()))
            return self.state({})

    def scan(self, _params):
        with self.lock:
            if self.job["status"] not in _ACTIVE:
                revision, summary = self.catalog.summary()
                self.cancel_event = threading.Event()
                self.job = {"status": "running", "stage": "", "found": 0, "error": None}
                self.thread = threading.Thread(target=self._discover, args=(revision, summary["roots"]),
                                               name="program-index-scan", daemon=True)
                try:
                    self.thread.start()
                except RuntimeError:
                    self.job.update(status="failed", error="无法启动扫描线程，请重试。")
            return self.state({})

    def _discover(self, revision, roots):
        def progress(stage, found):
            with self.lock:
                self.job.update(stage=stage, found=found)

        def publish(db):
            with self.lock:
                if self.cancel_event.is_set():
                    raise discovery.ScanCancelled()
                db.commit()
                self.job.update(status="completed", stage="")

        try:
            entries, warnings = discovery.scan(roots, self.cancel_event, progress)
            progress("saving", len(entries))
            self.catalog.replace(revision, entries, warnings, self.cancel_event, publish)
            return
        except discovery.ScanCancelled:
            status, error = "cancelled", None
        except (ProtocolError, RuntimeError) as exc:
            status, error = "failed", str(exc)
        except sqlite3.Error as exc:
            status, error = "failed", str(storage_error(exc))
        except (OSError, ValueError) as exc:
            status, error = "failed", f"扫描或保存失败（{type(exc).__name__}），请检查目录是否可访问以及本地磁盘空间，再重试。"
        except Exception as exc:
            status, error = "failed", f"扫描异常结束（{type(exc).__name__}），请重新扫描。"
        with self.lock:
            self.job.update(status=status, stage="", error=error)

    def cancel(self, _params):
        with self.lock:
            if self.job["status"] == "running":
                self.job["status"] = "cancelling"
                self.cancel_event.set()
            return self.state({})

    def query(self, params):
        return self.catalog.query(*list_options(params))

    def families(self, params):
        return self.catalog.families(*list_options(params))

    def installations(self, params):
        return self.catalog.installations(checked_id(params["id"]), *list_options(params))

    def entries(self, params):
        return self.catalog.entries(checked_id(params["id"]), *page(params))

    def launch(self, params):
        record = self.catalog.launch_record(checked_id(params["id"]), checked_id(params["entryId"]))
        try:
            launcher.launch_entry(record)
        except (ValueError, RuntimeError) as exc:
            raise ProtocolError("LAUNCH_FAILED", str(exc)) from None
        return {"status": "requested"}

    def categorize(self, params):
        entry_id, category = checked_id(params["id"]), params["category"]
        if category is not None:
            category = text(category, 32)
            if not category:
                raise invalid("类别名称不能为空。")
        return self.catalog.categorize(entry_id, category)

    def icons(self, params):
        ids = params["ids"]
        if not isinstance(ids, list) or not 1 <= len(ids) <= 12:
            raise invalid("每次可读取 1 至 12 个程序的图标。")
        unique_ids = []
        seen = set()
        for entry_id in ids:
            checked_id(entry_id)
            if entry_id not in seen:
                seen.add(entry_id)
                unique_ids.append(entry_id)
        return {"icons": self.catalog.resolve_icons(unique_ids)}

    def close(self):
        with self.lock:
            self.cancel_event.set()
            thread = self.thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1)


_METHODS = {
    "programs.state": (ProgramIndex.state, (), ()),
    "programs.scan": (ProgramIndex.scan, (), ()),
    "programs.cancel": (ProgramIndex.cancel, (), ()),
    "programs.roots": (ProgramIndex.roots, ("roots",), ()),
    "programs.query": (ProgramIndex.query, (), ("search", "category", "source", "offset", "limit")),
    "programs.families": (ProgramIndex.families, (), ("search", "category", "source", "offset", "limit")),
    "programs.installations": (ProgramIndex.installations, ("id",), ("search", "category", "source", "offset", "limit")),
    "programs.entries": (ProgramIndex.entries, ("id",), ("offset", "limit")),
    "programs.launch": (ProgramIndex.launch, ("id", "entryId"), ()),
    "programs.categorize": (ProgramIndex.categorize, ("id", "category"), ()),
    "programs.icons": (ProgramIndex.icons, ("ids",), ()),
}


def register(registry: MethodRegistry) -> None:
    service = None

    def handler(method, required, optional):
        def call(params):
            nonlocal service
            if set(required) - params.keys() or params.keys() - set(required + optional):
                raise invalid("请求字段与程序索引方法不匹配。")
            try:
                if service is None:
                    directory = Path(os.environ.get("OPENDESK_MODULE_DATA_DIR", ""))
                    if not directory.is_absolute():
                        raise ProtocolError("DATA_DIRECTORY", "宿主未提供程序索引数据目录。")
                    service = ProgramIndex(directory)
                    atexit.register(service.close)
                return MethodResult(method(service, params))
            except (sqlite3.Error, OSError, ValueError) as exc:
                raise storage_error(exc) from None
        return call

    for name, spec in _METHODS.items():
        registry.register(name, handler(*spec))
