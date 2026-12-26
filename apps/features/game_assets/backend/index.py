"""Per-location metadata snapshots. Only the worker that owns the module writes them."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
import threading
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

from opendesk_worker.protocol import ProtocolError

from .catalog import checked, classify, ignore, is_link, valid_segment

_ACTIVE = {'running', 'cancelling'}
_SCHEMA = """
    PRAGMA user_version=1;
    CREATE TABLE stats (indexedAt INTEGER, count INTEGER, skipped INTEGER, errors INTEGER);
    CREATE TABLE folders (id INTEGER PRIMARY KEY, path TEXT UNIQUE, lo INTEGER, hi INTEGER, counts TEXT);
    CREATE TABLE files (folder INTEGER, name TEXT, folded TEXT, category TEXT, size INTEGER, mtime INTEGER);
"""


class _Cancelled(Exception):
    pass


def _reader(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0.3)
    try:
        db.execute('PRAGMA temp_store=MEMORY')
        if db.execute('PRAGMA user_version').fetchone()[0] != 1:
            raise ProtocolError('INDEX_VERSION', '索引版本不兼容，请先核实插件版本。')
        return db
    except Exception:
        db.close()
        raise


def _completed(indexed_at: int, count: int, skipped: int, errors: int) -> dict:
    return dict(phase='done', count=count, skipped=skipped, indexedAt=indexed_at,
                indexedCount=count, message=f'已完成，跳过项中有 {errors} 项读取失败，请检查访问权限。'
                if errors else '索引已更新。')


def _scan(db, root, data_dir, cancel, progress):
    # DFS keeps all files of each subtree in a contiguous rowid range. No per-file
    # path index, duplicate directory strings or post-scan sort on a large depot.
    before = checked(root, folder=True)
    db.executescript(_SCHEMA)
    pending = [('', None)]
    categories = Counter()
    count = skipped = errors = folder_id = 0
    batch = []
    while pending:
        if cancel.is_set():
            raise _Cancelled
        relative, opening = pending.pop()
        if opening is not None:
            number, lo, prior = opening
            db.execute('INSERT INTO folders VALUES (?,?,?,?,?)',
                       (number, relative, lo, count, json.dumps(categories - prior)))
            continue
        directory = root / relative
        folder_id += 1
        pending.append((relative, (folder_id, count + 1, categories.copy())))
        try:
            if directory == data_dir:
                if not relative:
                    raise NotADirectoryError
                skipped += 1
                continue
            checked(directory, folder=True)
            with os.scandir(directory) as children:
                for entry in children:
                    if cancel.is_set():
                        raise _Cancelled
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        skipped += 1
                        errors += 1
                        continue
                    is_dir = stat.S_ISDIR(info.st_mode)
                    path = f'{relative}/{entry.name}' if relative else entry.name
                    if (is_link(info) or ignore(entry.name, is_dir)
                            or len(path) > 2048 or not valid_segment(entry.name)):
                        skipped += 1
                        continue
                    if is_dir:
                        pending.append((path, None))
                    elif stat.S_ISREG(info.st_mode):
                        category = classify(path)
                        batch.append((folder_id, entry.name, entry.name.casefold(), category,
                                      info.st_size, info.st_mtime_ns // 1_000_000))
                        categories[category] += 1
                        count += 1
                        if len(batch) == 2048:
                            db.executemany('INSERT INTO files VALUES (?,?,?,?,?,?)', batch)
                            batch.clear()
                            progress(count, skipped)
                    else:
                        skipped += 1
        except (OSError, ProtocolError):
            if not relative:
                raise
            skipped += 1
            errors += 1
    progress(count, skipped)
    db.executemany('INSERT INTO files VALUES (?,?,?,?,?,?)', batch)
    if not os.path.samestat(before, checked(root, folder=True)):
        raise FileNotFoundError
    stats = (int(time.time() * 1000), count, skipped, errors)
    db.execute('INSERT INTO stats VALUES (?,?,?,?)', stats)
    db.commit()
    return _completed(*stats)


class Index:
    def __init__(self, data_dir: Path):
        if not data_dir.is_absolute():
            raise ProtocolError('DATA_DIRECTORY', '索引需要绝对数据目录。')
        self._dir = data_dir
        self._lock = threading.RLock()
        self._states: dict[str, dict] = {}
        self._stops: dict[str, threading.Event] = {}

    def _file(self, root_id: str) -> Path:
        if not re.fullmatch('[0-9a-f]{32}', root_id):
            raise ProtocolError('INVALID_PARAMS', '资源位置标识无效。')
        return self._dir / f'{root_id}.sqlite'

    def status(self, root_id: str) -> dict:
        path = self._file(root_id)
        with self._lock:
            if root_id in self._states:
                return self._states[root_id].copy()
            state = dict(phase='idle', count=0, skipped=0, indexedAt=0, indexedCount=0, message='')
            if path.exists():
                try:
                    with closing(_reader(path)) as db:
                        row = db.execute('SELECT indexedAt,count,skipped,errors FROM stats').fetchone()
                        if not row:
                            raise sqlite3.DatabaseError
                        state = _completed(*row)
                except sqlite3.Error as error:
                    state.update(phase='failed', message=f'索引读取失败（{type(error).__name__}），请重新建立。')
            if path.with_suffix('.partial').exists():
                state.update(phase='failed', message='上次建立索引中断，请重新建立。')
            self._states[root_id] = state
            return state.copy()

    def start(self, root_id: str, root: Path) -> dict:
        if not root.is_absolute():
            raise ProtocolError('INVALID_PARAMS', '资源位置必须是绝对路径。')
        with self._lock:
            state = self.status(root_id)
            if state['phase'] in _ACTIVE or len(self._stops) >= 2:
                raise ProtocolError('INDEX_BUSY', '此位置正在扫描或已有两项扫描，请稍后重试。')
            stop = threading.Event()
            self._stops[root_id] = stop
            state.update(phase='running', count=0, skipped=0, message='')
            self._states[root_id] = state
            try:
                threading.Thread(target=self._build, args=(root_id, root, stop), daemon=True).start()
            except RuntimeError as error:
                del self._stops[root_id]
                state.update(phase='failed', message='无法启动索引线程，请稍后重试。')
                raise ProtocolError('INDEX_START', state['message']) from error
            return state.copy()

    def cancel(self, root_id: str) -> dict:
        with self._lock:
            if root_id in self._stops:
                self._stops[root_id].set()
                self._states[root_id].update(phase='cancelling', message='正在取消…')
            return self.status(root_id)

    def _build(self, root_id: str, root: Path, stop: threading.Event):
        final = self._file(root_id)
        scratch = final.with_suffix('.partial')

        def progress(count, skipped):
            with self._lock:
                self._states[root_id].update(count=count, skipped=skipped)

        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            scratch.unlink(missing_ok=True)
            with closing(sqlite3.connect(scratch)) as db:
                # The scratch file is disposable. The previous committed snapshot
                # stays closed and intact until this file has been flushed.
                db.execute('PRAGMA journal_mode=OFF')
                result = _scan(db, root, self._dir, stop, progress)
            with self._lock:
                if stop.is_set():
                    raise _Cancelled
                scratch.replace(final)
                self._states[root_id] = result
                del self._stops[root_id]
            return
        except _Cancelled:
            phase, message = 'cancelled', '已取消，索引未更新。'
        except Exception as error:
            phase, message = 'failed', f'建索引失败（{type(error).__name__}），请检查目录权限和磁盘空间后重试。'
        try:
            scratch.unlink(missing_ok=True)
        except OSError:
            phase, message = 'failed', message + ' 临时文件清理失败，请检查数据目录权限。'
        with self._lock:
            self._states[root_id].update(phase=phase, message=message)
            del self._stops[root_id]

    def remove(self, root_id: str) -> None:
        path = self._file(root_id)
        with self._lock:
            if root_id in self._stops:
                raise ProtocolError('INDEX_BUSY', '请等待扫描完成或取消后再移除位置。')
            try:
                path.with_suffix('.partial').unlink(missing_ok=True)
                path.unlink(missing_ok=True)
            except OSError as error:
                raise ProtocolError('INDEX_REMOVE', '无法移除索引，请检查数据目录权限。') from error
            self._states.pop(root_id, None)

    def query(self, root_id: str, folder: str, search: str, category: str, offset: int, limit: int) -> dict:
        path = self._file(root_id)
        with self._lock:
            if not path.exists():
                raise ProtocolError('INDEX_REQUIRED', '请先为此位置建立索引。')
            try:
                with closing(_reader(path)) as db:
                    deadline = time.monotonic() + 5
                    db.set_progress_handler(lambda: time.monotonic() >= deadline, 10000)
                    return _page(db, folder, search, category, offset, limit)
            except (sqlite3.Error, ValueError, TypeError) as error:
                if getattr(error, 'sqlite_errorcode', None) == sqlite3.SQLITE_INTERRUPT:
                    raise ProtocolError('INDEX_TIMEOUT', '搜索超时，请进入子目录后再搜索。') from error
                raise ProtocolError('INDEX_READ', '索引读取失败，请重新建立。') from error


def _page(db, folder, search, category, offset, limit):
    scope = db.execute('SELECT lo,hi,counts FROM folders WHERE path=?', (folder,)).fetchone()
    if scope is None:
        return dict(entries=[], total=0, counts={})
    lo, hi, totals = scope
    where = 'rowid BETWEEN ? AND ?'
    args = [lo, hi]
    if search:
        where += ' AND instr(folded,?)>0'
        args.append(search.casefold())
        counts = dict(db.execute(f'SELECT category,count(*) FROM files WHERE {where} GROUP BY category', args))
    else:
        counts = json.loads(totals)
    if category:
        where += ' AND category=?'
        args.append(category)
    total = counts.get(category, 0) if category else sum(counts.values())
    entries = []
    if offset < total:
        rows = db.execute(f'''SELECT (SELECT path FROM folders WHERE id=files.folder),name,category,size,mtime
                              FROM files WHERE {where} ORDER BY rowid LIMIT ? OFFSET ?''',
                          [*args, limit, offset])
        for parent, name, kind, size, mtime in rows:
            entries.append(dict(path=f'{parent}/{name}' if parent else name, category=kind, size=size, mtime=mtime))
    return dict(entries=entries, total=total, counts=counts)
