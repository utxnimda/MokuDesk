"""Verified copy to the library volume, with one exclusive publish per release."""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import re
import shutil

from work_catalog_yaml.common.log_files import ensure_log_directory, ordinary_log_file
from work_catalog_yaml.operation_progress import report_progress
from work_catalog_yaml.persistence import directory_write_transaction
from .snapshots import digest, existing_directory, relative_path, safe_target, signature, snapshot


def _identity(info):
    return [info.st_dev, info.st_ino]


def _check_directory(path, identity):
    existing_directory(str(path))
    if _identity(path.lstat()) != identity:
        raise ValueError(f"目录已被替换，停止归档：{path}")


def _windows_reader(path, deleting):
    """Refuse other writers/deleters for the lifetime of this exact file handle."""
    import ctypes
    from ctypes import wintypes
    import msvcrt

    create = ctypes.WinDLL("kernel32", use_last_error=True).CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    read_access, delete_access = 0x80000000, 0x10000
    share_read, open_existing, open_reparse_point = 1, 3, 0x00200000
    access = read_access | delete_access if deleting else read_access
    handle = create(str(path), access, share_read, None, open_existing, open_reparse_point, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(handle))
        raise


@contextmanager
def _reader(path, expected, *, deleting=False):
    existing_directory(str(path.parent))
    if signature(path) != expected:
        raise ValueError(f"文件身份或内容已变化：{path}")
    if os.name == "nt":
        fd = _windows_reader(path, deleting)
    else:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not ordinary_log_file(info) or _identity(info) != expected[3:]:
            raise ValueError(f"打开的文件与预览不符：{path}")
        yield stream
        if not deleting:
            existing_directory(str(path.parent))
            if signature(path) != expected:
                raise ValueError(f"校验期间文件已变化：{path}")


def _unlink_open_file(path, stream, expected):
    existing_directory(str(path.parent))
    if signature(path) != expected or _identity(os.fstat(stream.fileno())) != expected[3:]:
        raise ValueError(f"清理前文件已变化：{path}")
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        import msvcrt

        # FileDispositionInfo binds deletion to the verified handle, never a reopened name.
        dispose = ctypes.WinDLL("kernel32", use_last_error=True).SetFileInformationByHandle
        dispose.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
        dispose.restype = wintypes.BOOL
        delete_file = wintypes.BOOLEAN(1)
        if not dispose(msvcrt.get_osfhandle(stream.fileno()), 4, ctypes.byref(delete_file), ctypes.sizeof(delete_file)):
            raise ctypes.WinError(ctypes.get_last_error())
    else:
        path.unlink()


def _checksum(stream, output=None):
    checksum = sha256()
    while chunk := stream.read(2 * 1024 * 1024):
        checksum.update(chunk)
        if output is not None:
            output.write(chunk)
    return checksum.hexdigest()


def _media_hashes(root, files):
    contents = Counter()
    for row in files:
        path = root / relative_path(row["relative_path"])
        with _reader(path, row["signature"]) as stream:
            contents[(row["signature"][0], _checksum(stream))] += 1
    return contents


def find_duplicate_release(source: Path, files: list[dict], existing: list[Path]) -> Path | None:
    """Compare one proposed edition with registered releases, independent of filenames."""
    if not files or not existing:
        return None
    source = existing_directory(str(source))
    sizes = Counter(row["signature"][0] for row in files)
    expected = None
    for candidate in dict.fromkeys(existing):
        if candidate == source:
            continue
        try:
            facts = snapshot(candidate)
            if facts["issues"]:
                raise ValueError("版本目录含不支持的资源")
        except (ValueError, OSError) as exc:
            logging.getLogger(__name__).warning("Duplicate scan skipped an unavailable release (%s)", type(exc).__name__)
            continue
        rows = facts["files"]
        if len(rows) != len(files) or Counter(row["signature"][0] for row in rows) != sizes:
            continue
        # A changed source must stop preview. Only an unreadable *candidate*
        # may be skipped, and expensive source reads are shared by all matches.
        if expected is None:
            expected = _media_hashes(source, files)
        try:
            if _media_hashes(candidate, rows) != expected:
                continue
            if snapshot(candidate)["fingerprint"] != facts["fingerprint"]:
                raise ValueError("核对期间已登记版本发生变化")
        except (ValueError, OSError) as exc:
            logging.getLogger(__name__).warning("Duplicate comparison skipped an unstable release (%s)", type(exc).__name__)
            continue
        return candidate
    return None


class _Receipt:
    """Append-only recovery state. A partial or incompatible log requires inspection."""

    def __init__(self, path, stream, binding, files, header=None):
        self.path = path
        self.stream = stream
        self.binding = binding
        self.names = set(files)
        self.previous = ""
        self.observed = signature(path)
        self.header = None
        self.partial = {}
        self.verified = {}
        self.cleaning = set()
        self.removed = set()
        self.cleaned = None
        self.complete = False
        self.sequence = 0
        self._check_file()
        if header is not None:
            self.append("start", **header)
        else:
            for line in stream:
                if not line.endswith(b"\n"):
                    raise ValueError("归档收据不完整，请核对现场")
                self._accept(json.loads(line))
            if self.header is None:
                raise ValueError("归档收据缺少初始记录")
            self._check_file()

    def _check_file(self):
        existing_directory(str(self.path.parent))
        info = os.fstat(self.stream.fileno())
        if (not ordinary_log_file(info) or self.observed[3:] != _identity(info)
                or signature(self.path) != self.observed):
            raise ValueError("归档收据已被替换或改写")

    def _accept(self, row):
        if (row.get("version") != 1 or row.get("binding") != self.binding
                or row.get("seq") != self.sequence + 1 or self.cleaned is not None):
            raise ValueError("归档收据与当前计划不符，请核对任务编号、路径与源文件")
        checksum = row.pop("checksum", None)
        if checksum != digest([self.previous, row]):
            raise ValueError("归档收据校验失败，请核对现场")
        self.previous = checksum
        self.sequence += 1
        event = row["event"]
        name = row.get("name")
        if event == "start" and self.sequence == 1:
            self.header = row
        elif event == "copying" and not self.complete and name in self.names and name not in self.verified:
            self.partial[name] = row["identity"]
        elif event == "verified" and name in self.partial and self.partial[name] == row["signature"][3:]:
            self.verified[name] = row
            del self.partial[name]
        elif event == "published" and not self.complete and self.verified.keys() == self.names:
            return
        elif event == "complete" and not self.complete and self.verified.keys() == self.names:
            self.complete = True
        elif event == "removing" and self.complete and name in self.names and name not in self.removed:
            self.cleaning.add(name)
        elif event == "removed" and name in self.cleaning and name not in self.removed:
            self.removed.add(name)
        elif event == "cleaned" and self.removed == self.names:
            self.cleaned = row["retained"]
        else:
            raise ValueError("归档收据事件或顺序异常，请核对现场")

    def append(self, event, **data):
        self._check_file()
        row = dict(version=1, seq=self.sequence + 1, binding=self.binding, event=event, **data)
        row["checksum"] = digest([self.previous, row])
        self.stream.write((json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
        self.stream.flush()
        os.fsync(self.stream.fileno())
        self.observed = signature(self.path)
        if self.observed[0] != self.stream.tell():
            raise ValueError("归档收据被并发改写，请核对现场")
        self._check_file()
        self._accept(row)


class ArchiveTransfer:
    """Copy a release or an explicit selection. Only whole-source jobs can clean up."""

    def __init__(self, source: Path, work_root: Path, facts: dict, targets: dict[str, str],
                 journal_root: Path, transfer_id: str, *, release_groups: dict[str, str] | None = None,
                 selected_files: set[str] | None = None):
        if not re.fullmatch("[0-9a-f]{32}", transfer_id):
            raise ValueError("归档任务编号无效")
        self.transfer_id = transfer_id
        self.source = safe_target(source)
        self.work = safe_target(work_root)
        self.stage = self.work / (".intake-" + transfer_id)
        self.journal = safe_target(journal_root) / ("transfer-" + transfer_id + ".jsonl")
        self.fingerprint = facts["fingerprint"]
        if facts["issues"] or digest({k: v for k, v in facts.items() if k != "fingerprint"}) != self.fingerprint:
            raise ValueError("来源快照不完整或包含不支持的文件")
        self.source_id = facts["identity"]
        files = {row["relative_path"]: row["signature"] for row in facts["files"]}
        if not files or len(files) != len(facts["files"]):
            raise ValueError("来源文件清单为空或存在重复项")
        if selected_files is not None:
            if (not isinstance(selected_files, set) or not selected_files or selected_files != targets.keys()
                    or not selected_files.issubset(files)):
                raise ValueError("所选文件必须属于来源快照且与本次复制清单逐一对应")
            files = {name: sig for name, sig in files.items() if name in selected_files}
        elif files.keys() != targets.keys():
            raise ValueError("归档清单须逐一覆盖来源文件")
        self.files = files
        self.selection_only = selected_files is not None
        self.targets = {}
        self.releases = {}
        for name, target in targets.items():
            relative = relative_path(target)
            release, separator, suffix = relative.partition("/")
            if relative_path(name) != name or not separator or release.casefold().startswith(".intake-"):
                raise ValueError("归档目标须包含独立的版本目录与文件路径")
            self.targets[name] = relative
            self.releases.setdefault(release, {})[name] = suffix
        target_files = {p.casefold() for p in self.targets.values()}
        if (len({n.casefold() for n in self.releases}) != len(self.releases)
                or len(target_files) != len(targets)
                or any(p.as_posix() in target_files for file in target_files for p in Path(file).parents)):
            raise ValueError("归档目标存在同名冲突")
        if release_groups is not None and (
            release_groups.keys() != self.releases.keys() or not all(isinstance(g, str) for g in release_groups.values())
        ):
            raise ValueError("版本与压制组映射不完整，请重新预览")
        self.release_groups = dict(release_groups) if release_groups is not None else None
        self.source_dirs = {p for name in self.files for p in Path(name).parents}
        if self.source == self.source.parent or self.journal.is_relative_to(self.source):
            raise ValueError("不能归档整个卷或将收据写入来源目录")
        for directory in [self.stage, *(self.work / release for release in self.releases)]:
            if (directory.is_relative_to(self.source) or self.source.is_relative_to(directory)
                    or self.journal.is_relative_to(directory)):
                raise ValueError("归档目标、来源与收据目录不能重叠")
        binding = [transfer_id, str(self.source), str(self.work), self.fingerprint, self.targets]
        if self.selection_only:
            # An explicit selection stays copy-only even if it happens to include
            # every file. Older clients must not replay its receipt as a full job.
            binding.append("selected-files-only")
        self.binding = digest(binding)
        self.total = sum(sig[0] for sig in self.files.values())

    def _summary(self, state):
        return {"state": state, "transfer_id": self.transfer_id, "files": len(self.files),
                "bytes": self.total, "receipt_path": str(self.journal)}

    def _check_source(self):
        _check_directory(self.source, self.source_id)
        if snapshot(self.source)["fingerprint"] != self.fingerprint:
            raise ValueError("来源目录已变化，请重新预览")

    def _prepare(self):
        for release in self.releases:
            if os.path.lexists(self.work / release):
                raise FileExistsError(f"版本目录已存在，停止归档：{release}")
        ensure_log_directory(self.work)
        if shutil.disk_usage(self.work).free < self.total:
            raise ValueError("目标盘空间不足，未开始复制")
        source_dirs = {p.as_posix(): _identity(existing_directory(str(self.source / p)).lstat())
                       for p in self.source_dirs}
        self.stage.mkdir()
        releases = {}
        for release in self.releases:
            path = self.stage / release
            path.mkdir()
            releases[release] = _identity(path.lstat())
        header = dict(source=str(self.source), work_root=str(self.work), work_id=_identity(self.work.lstat()),
                      stage_id=_identity(self.stage.lstat()), releases=releases, source_dirs=source_dirs)
        if self.release_groups is not None:
            header["release_groups"] = self.release_groups
        if self.selection_only:
            header["selected_files"] = sorted(self.files)
        return header

    @contextmanager
    def _write_receipt(self, *, create=False):
        parent = existing_directory(str(self.journal.parent))
        lock = parent / ".nimda-catalog.lock"
        if os.path.lexists(lock):
            signature(lock)
        with directory_write_transaction(parent, lock_filename=lock.name):
            signature(lock)
            with self._receipt(create=create) as record:
                yield record

    @contextmanager
    def _receipt(self, *, create=False, readonly=False):
        existing_directory(str(self.journal.parent))
        header = None
        if os.path.lexists(self.journal):
            signature(self.journal)
            mode = "rb" if readonly else "r+b"
        elif create:
            header = self._prepare()
            mode = "x+b"
        else:
            raise ValueError("未找到本次归档的复制收据")
        with self.journal.open(mode) as stream:
            record = _Receipt(self.journal, stream, self.binding, self.files, header)
            if (("selected_files" in record.header) != self.selection_only
                    or self.selection_only and (record.header["selected_files"] != sorted(self.files) or record.cleaning)):
                raise ValueError("所选文件与复制收据不符，请核对复制范围")
            if "release_groups" in record.header and record.header["release_groups"] != self.release_groups:
                raise ValueError("本次压制组与已有复制收据不同，请核对后重新预览")
            _check_directory(self.work, record.header["work_id"])
            yield record

    def _check_version(self, record, release, *, staged):
        _check_directory(self.work, record.header["work_id"])
        if staged:
            _check_directory(self.stage, record.header["stage_id"])
        directory = (self.stage if staged else self.work) / release
        _check_directory(directory, record.header["releases"][release])
        return directory

    def _copy_file(self, record, name, destination):
        source = self.source / name
        ensure_log_directory(destination.parent)
        if os.path.lexists(destination):
            partial = signature(destination)
            if record.partial.get(name) != partial[3:]:
                raise FileExistsError(f"暂存目录出现未知文件，停止复制：{destination}")
            # Only the incomplete file opened by this transfer can be discarded.
            with _reader(destination, partial, deleting=True) as abandoned:
                _unlink_open_file(destination, abandoned, partial)

        with _reader(source, self.files[name]) as original, destination.open("xb") as output:
            identity = _identity(os.fstat(output.fileno()))
            if signature(destination)[3:] != identity:
                raise ValueError(f"暂存文件身份不符：{destination}")
            record.append("copying", name=name, identity=identity)
            expected = _checksum(original, output)
            output.flush()
            os.fsync(output.fileno())
        staged = signature(destination)
        if staged[3:] != identity or staged[0] != self.files[name][0]:
            raise ValueError(f"暂存文件身份或长度不符：{destination}")
        with _reader(destination, staged) as copied:
            if _checksum(copied) != expected:
                raise ValueError(f"暂存文件 SHA-256 校验失败：{destination}")
        record.append("verified", name=name, target=self.targets[name], sha256=expected, signature=staged)

    def _check_file(self, record, name, destination, *, source=True):
        proof = record.verified.get(name)
        if not proof or proof["target"] != self.targets[name]:
            raise ValueError(f"缺少文件的校验记录：{name}")
        with _reader(destination, proof["signature"]) as output:
            if _checksum(output) != proof["sha256"]:
                raise ValueError(f"目标文件 SHA-256 校验失败：{destination}")
        if source:
            with _reader(self.source / name, self.files[name]) as original:
                if _checksum(original) != proof["sha256"]:
                    raise ValueError(f"源文件 SHA-256 校验失败：{name}")

    def _check_contents(self, record, release, directory):
        actual = snapshot(directory)
        expected = {suffix: record.verified[name]["signature"] for name, suffix in self.releases[release].items()}
        folders = {p.as_posix() for file in expected for p in Path(file).parents if p != Path(".")}
        if (actual["issues"] or set(actual["directories"]) != folders
                or {row["relative_path"]: row["signature"] for row in actual["files"]} != expected):
            raise ValueError(f"版本目录内容与复制清单不符：{directory}")

    def run(self):
        """Copy once. Revalidate any staged or already published files on retry."""
        self._check_source()
        ensure_log_directory(self.journal.parent)
        with self._write_receipt(create=True) as record:
            if record.cleaning:
                raise ValueError("本次归档已开始清理，请核对清理收据")
            pending = []
            count = 0
            for release, mapping in self.releases.items():
                if os.path.lexists(self.stage):
                    _check_directory(self.stage, record.header["stage_id"])
                staged = os.path.lexists(self.stage / release)
                folder = self._check_version(record, release, staged=staged)
                if staged:
                    if os.path.lexists(self.work / release):
                        raise FileExistsError(f"目标版本已存在，未覆盖：{release}")
                    pending.append(release)
                for name, suffix in mapping.items():
                    report_progress("复制并校验媒体", completed=count, total=len(self.files), unit="文件",
                                    context={"stage": "复制校验", "transfer_id": self.transfer_id})
                    self._check_version(record, release, staged=staged)
                    if staged and name not in record.verified:
                        self._copy_file(record, name, folder / suffix)
                    else:
                        self._check_file(record, name, folder / suffix)
                    count += 1
            self._check_source()
            for release in pending:
                folder = self._check_version(record, release, staged=True)
                self._check_contents(record, release, folder)
                target = self.work / release
                if os.path.lexists(target):
                    raise FileExistsError(f"发布冲突，已保留暂存文件：{target}")
                # Both parents are on the destination volume. Windows rename
                # refuses an existing name, including an empty destination.
                folder.rename(target)
                self._check_version(record, release, staged=False)
                record.append("published", release=release)
            for release in self.releases:
                folder = self._check_version(record, release, staged=False)
                self._check_contents(record, release, folder)
            if os.path.lexists(self.stage):
                _check_directory(self.stage, record.header["stage_id"])
                self.stage.rmdir()
            if self.selection_only:
                self._check_source()
            if not record.complete:
                record.append("complete")
            return self._summary("published")

    def _verify(self, record):
        if not record.complete:
            raise ValueError("复制尚未全部完成，请先恢复归档")
        if len(record.removed) != len(self.files):
            _check_directory(self.source, self.source_id)
        for release, mapping in self.releases.items():
            folder = self._check_version(record, release, staged=False)
            for name, suffix in mapping.items():
                # A crash after deletion but before its receipt may leave a
                # durable intent and no file. Never adopt any replacement file.
                removed = name in record.removed
                if not removed and name in record.cleaning:
                    safe_target((self.source / name).parent)
                    removed = not os.path.lexists(self.source / name)
                self._check_file(record, name, folder / suffix, source=not removed)

    def verify(self):
        """Read-only proof before registering the release or confirming links."""
        with self._receipt(readonly=True) as record:
            if self.selection_only:
                self._check_source()
            self._verify(record)
            if self.selection_only:
                self._check_source()
            return self._summary("verified")

    def _remove_file(self, record, name):
        path = self.source / name
        proof = record.verified[name]
        target = self.work / self.targets[name]
        with _reader(target, proof["signature"]) as destination, _reader(path, self.files[name], deleting=True) as source:
            if _checksum(source) != proof["sha256"] or _checksum(destination) != proof["sha256"]:
                raise ValueError(f"清理前文件内容发生变化：{name}")
            _check_directory(self.source, self.source_id)
            self._check_version(record, self.targets[name].split("/", 1)[0], staged=False)
            record.append("removing", name=name)
            _unlink_open_file(path, source, self.files[name])
        if os.path.lexists(path):
            raise OSError(f"源文件仍被占用或已被替换，请核对：{path}")
        record.append("removed", name=name)

    def cleanup(self):
        """Only remove unchanged manifest entries after the caller's separate confirmation."""
        if self.selection_only:
            raise ValueError("分批复制必须保留完整来源目录，不允许清理原件")
        with self._write_receipt() as record:
            self._verify(record)
            if record.cleaned is not None:
                return {**self._summary("cleaned"), "removed": 0, "retained": record.cleaned}
            directories = {self.source / p: record.header["source_dirs"][p.as_posix()] for p in self.source_dirs}
            for directory, identity in directories.items():
                if os.path.lexists(directory):
                    _check_directory(directory, identity)
            newly_removed = 0
            for name in self.files:
                if name in record.removed:
                    continue
                path = self.source / name
                if name in record.cleaning and not os.path.lexists(path):
                    record.append("removed", name=name)
                else:
                    self._remove_file(record, name)
                    newly_removed += 1
            retained = []
            for directory in sorted(directories, key=lambda p: len(p.parts), reverse=True):
                if not os.path.lexists(directory):
                    continue
                _check_directory(self.source, self.source_id)
                _check_directory(directory, directories[directory])
                if any(directory.iterdir()):
                    retained.append(str(directory))
                else:
                    directory.rmdir()
            record.append("cleaned", retained=retained[:10])
            return {**self._summary("cleaned"), "removed": newly_removed, "retained": retained[:10]}
