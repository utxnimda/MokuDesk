"""Read Windows launch entries without starting or modifying their targets."""
from __future__ import annotations

import ctypes
import hashlib
import json
import ntpath
import os
from pathlib import Path, PureWindowsPath
import stat
import subprocess
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator

from .scan_scope import ScanScope, registered_locations, software_roots
from .windows_shell import system_powershell

class ScanCancelled(Exception):
    pass


_LABELS = {
    "start-menu": "开始菜单", "desktop": "桌面", "registered-app": "Windows 应用列表",
    "app-path": "App Paths 注册表", "directory": "自选目录",
    "install-directory": "安装目录", "portable-directory": "便携软件目录",
}
_SHORTCUT_TARGETS = {".exe", ".com", ".cmd", ".bat", ".msc", ".cpl", ".appref-ms"}


def _check(cancel: threading.Event) -> None:
    if cancel.is_set():
        raise ScanCancelled()


def _drive_roots(types: set[int]) -> list[str]:
    if os.name != "nt":
        return []
    kernel = ctypes.windll.kernel32
    mask = kernel.GetLogicalDrives()
    if not mask:
        raise OSError("无法读取本机磁盘列表。")
    roots = [f"{chr(65 + index)}:\\" for index in range(26) if mask & (1 << index)]
    return [root for root in roots if kernel.GetDriveTypeW(root) in types]


def list_fixed_drives() -> list[str]:
    return _drive_roots({3})


def local_drives() -> set[str]:
    return {drive.casefold() for drive in _drive_roots({2, 3})}


def _local_path(value: str, drives: set[str]) -> Path | None:
    # Reject UNC, device names and alternate data streams before any filesystem I/O.
    path = PureWindowsPath(value)
    if (not path.is_absolute() or path.anchor.casefold() not in drives or "\x00" in value
            or any(":" in part or PureWindowsPath(part).is_reserved() for part in path.parts[1:])):
        return None
    return Path(ntpath.normpath(str(path)))


def _is_reparse(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _check_tree_path(path: Path) -> os.stat_result:
    # Check ancestors in order; inspecting a child first could follow a junction to a share.
    for parent in reversed(path.parents):
        if _is_reparse(parent.lstat()):
            raise ValueError("目录或文件经过重解析点。")
    info = path.lstat()
    if _is_reparse(info):
        raise ValueError("目录或文件是重解析点。")
    return info


def resolve_local_file(raw: str, drives: set[str] | None = None) -> tuple[Path, os.stat_result] | None:
    allowed = drives if drives is not None else local_drives()
    path = _local_path(raw, allowed)
    if path is None:
        return None
    try:
        info = _check_tree_path(path)
        if stat.S_ISREG(info.st_mode):
            if "~" in str(path):
                path = path.resolve(strict=True)  # Expand DOS aliases after checking for junctions.
            return path, info
    except (OSError, ValueError):
        pass
    return None


def validate_root(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError("请输入本机固定盘或可移动盘上的绝对目录。")
    path = _local_path(value.strip(), {drive.casefold() for drive in _drive_roots({2, 3})})
    if path is None:
        raise ValueError("请输入本机固定盘或可移动盘上的绝对目录。")
    try:
        info = _check_tree_path(path)
    except (OSError, ValueError) as error:
        raise ValueError("目录无法访问或经过重解析点，请选择可读取的本地目录。") from error
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError("扫描位置必须是目录。")
    return str(path)


def _walk(root: Path, extensions: set[str], cancel: threading.Event,
          report: Callable[[str], None], scope: ScanScope | None = None) -> Iterator[Path]:
    pending = [root]
    while pending:
        _check(cancel)
        current = pending.pop()
        try:
            with os.scandir(current) as listing:
                children = []
                for child in listing:
                    _check(cancel)
                    children.append(child)
                if scope:
                    reason = scope.reason(current, {item.name.casefold() for item in children})
                    if reason:
                        report(reason.value)
                        continue
                for child in children:
                    _check(cancel)
                    try:
                        info = child.stat(follow_symlinks=False)
                        if _is_reparse(info) or stat.S_ISLNK(info.st_mode):
                            report("已跳过重解析点")
                        elif stat.S_ISDIR(info.st_mode):
                            folder = Path(child.path)
                            reason = scope.named_exclusion(folder) if scope else None
                            if reason:
                                report(reason.value)
                            else:
                                pending.append(folder)
                        elif stat.S_ISREG(info.st_mode) and ntpath.splitext(child.name)[1].lower() in extensions:
                            yield Path(child.path)
                    except OSError:
                        report("项目无法读取，请检查访问权限")
        except OSError:
            report("目录无法读取，请检查访问权限")


def _hash(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode("utf-8", errors="surrogatepass")).hexdigest()


def _file_hash(path: Path, checkpoint: Callable[[], None]) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(256 * 1024):
            checkpoint()
            digest.update(block)
    return digest.hexdigest()


def _valid_app_id(value: str) -> bool:
    return bool(0 < len(value) <= 1024 and value.strip() == value and value not in {".", ".."} and
                not any(ord(c) < 32 or c in '\\/:<>"|?*' for c in value))


class _Catalog:
    def __init__(self) -> None:
        self.entries: dict[str, dict] = {}
        self._options: dict[tuple[str, str], dict] = {}

    def add(self, name: str, target: str, kind: str, path: str, origins: list[tuple[str, str]],
            arguments: str = "", signature: str = "", app_target: bool = False, old_target: str = "") -> dict:
        base = ("app:" if app_target else "file:") + ntpath.normcase(target)
        group_id = _hash(base, "")  # Identical to the previous no-arguments ID.
        group = self.entries.setdefault(group_id, {"id": group_id, "target": target, "sources": [],
                                                    "aliases": set(), "entries": [], "legacyIds": [group_id]})
        group["aliases"].add(name)
        option_id = _hash(kind, ntpath.normcase(path))
        key = (group_id, option_id)
        if key not in self._options:
            option = {"id": option_id, "name": name, "kind": kind, "path": path,
                      "location": path, "target": target, "signature": signature, "sources": [],
                      "sourceDetails": [], "_args": bool(arguments), "_legacy": []}
            group["entries"].append(option)
            self._options[key] = option
        option = self._options[key]
        for spelling in (target, old_target):
            if spelling:
                legacy = _hash(("app:" if app_target else "file:") + ntpath.normcase(spelling), arguments)
                if legacy not in option["_legacy"]:
                    option["_legacy"].append(legacy)
        for source, location in origins:
            if source not in group["sources"]:
                group["sources"].append(source)
            if source not in option["sources"]:
                option["sources"].append(source)
            detail = {"source": source, "location": location}
            if detail not in option["sourceDetails"]:
                option["sourceDetails"].append(detail)
        return group

    def finish(self) -> list[dict]:
        for group in self.entries.values():
            def rank(option: dict) -> tuple:
                return (option["_args"], {"shortcut": 0, "app": 1, "file": 2}[option["kind"]],
                        "desktop" not in option["sources"], ntpath.normcase(option["path"]))
            group["entries"].sort(key=rank)
            first = group["entries"][0]
            group["name"] = first["name"]
            group["iconSource"] = (f"shell:AppsFolder\\{first['path']}" if first["kind"] == "app" else first["path"])
            group["aliases"] = sorted(group["aliases"], key=str.casefold)
            group["sources"].sort()
            for option in group["entries"]:
                del option["_args"]
                option["sources"].sort()
                option["sourceDetails"].sort(key=lambda item: (item["source"], item["location"].casefold()))
                for key in option.pop("_legacy"):
                    if key not in group["legacyIds"]:
                        group["legacyIds"].append(key)
        return sorted(self.entries.values(), key=lambda group: (group["name"].casefold(), group["id"]))


# Fixed Shell metadata query. Paths travel as JSON on stdin, never as PowerShell code.
# WScript reads the shortcut without calling Run, Save or Resolve.
_SHELL_QUERY = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$query = ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd())
$shell = New-Object -ComObject Shell.Application
$links = New-Object 'Collections.Generic.List[object]'
$apps = New-Object 'Collections.Generic.List[object]'
$appErrors = 0
try {
    if ($query.apps) {
        $folder = $shell.NameSpace('shell:AppsFolder')
        if ($null -eq $folder) { throw 'AppsFolder unavailable' }
        if ($query.appId) { $items = @($folder.ParseName($query.appId)) } else { $items = $folder.Items() }
        foreach ($item in $items) {
            if ($null -eq $item) { continue }
            try {
                $apps.Add(@([string]$item.Name, [string]$item.Path,
                    [string]$item.ExtendedProperty('System.Link.TargetParsingPath'),
                    [string]$item.ExtendedProperty('System.Link.Arguments'),
                    [string]$item.ExtendedProperty('System.AppUserModel.ID')))
            } catch { $appErrors++ }
        }
    }
} catch { $appErrors++ }
$wsh = New-Object -ComObject WScript.Shell
foreach ($path in $query.paths) {
    try {
        $link = $wsh.CreateShortcut($path)
        $appId = ''
        $folder = $shell.NameSpace([IO.Path]::GetDirectoryName($path))
        if ($null -ne $folder) {
            $item = $folder.ParseName([IO.Path]::GetFileName($path))
            if ($null -ne $item) { $appId = [string]$item.ExtendedProperty('System.AppUserModel.ID') }
        }
        $links.Add(@([string]$link.TargetPath, [string]$link.Arguments, $appId))
    } catch { $links.Add($null) }
}
[Console]::Write((ConvertTo-Json -Depth 4 -Compress -InputObject @{
    links=$links; apps=$apps; appErrors=$appErrors
}))
"""


def _shell_metadata(paths: list[str], cancel: threading.Event, include_apps: bool = True,
                    *, deadline: float | None = None, app_id: str = "") -> dict:
    with subprocess.Popen([str(system_powershell()), "-NoLogo", "-NoProfile", "-NonInteractive", "-STA",
                           "-Command", _SHELL_QUERY], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW) as child:
        payload = json.dumps({"paths": paths, "apps": include_apps, "appId": app_id}).encode("utf-8")
        if deadline is None:
            deadline = time.monotonic() + max(30, len(paths) // 4)
        try:
            while True:
                _check(cancel)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Windows Shell 查询超时。")
                try:
                    output, _ = child.communicate(input=payload, timeout=min(0.25, remaining))
                    break
                except subprocess.TimeoutExpired:
                    payload = None  # communicate() retains input/output across timed waits.
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate()
        if child.returncode:
            raise OSError("系统应用和快捷方式查询失败。")
    data = json.loads(output.decode("utf-8"))
    if not isinstance(data, dict) or len(data["links"]) != len(paths):
        raise ValueError("Windows Shell 返回的条目数量不一致。")
    return data


def _shell_folders() -> Iterator[tuple[str, str | None]]:
    # CSIDL_PROGRAMS, COMMON_PROGRAMS, DESKTOPDIRECTORY and COMMON_DESKTOPDIRECTORY.
    # DONT_VERIFY honors redirected folders without probing them before our local-drive check.
    for source, csidl in (("start-menu", 2), ("start-menu", 23), ("desktop", 16), ("desktop", 25)):
        buffer = ctypes.create_unicode_buffer(260)
        result = ctypes.windll.shell32.SHGetFolderPathW(None, csidl | 0x4000, None, 0, buffer)
        yield source, buffer.value if result == 0 else None


def _registry_paths(cancel: threading.Event, report: Callable[[str], None]) -> Iterator[tuple[str, str]]:
    import winreg
    base = r"Software\Microsoft\Windows\CurrentVersion\App Paths"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, base, access=winreg.KEY_READ | view) as parent:
                    count = winreg.QueryInfoKey(parent)[0]
                    for index in range(count):
                        _check(cancel)
                        try:
                            key = winreg.EnumKey(parent, index)
                            with winreg.OpenKey(parent, key) as entry:
                                value, kind = winreg.QueryValueEx(entry, None)
                                if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) and value:
                                    hive_name = "HKCU" if hive == winreg.HKEY_CURRENT_USER else "HKLM"
                                    bits = 64 if view == winreg.KEY_WOW64_64KEY else 32
                                    yield (winreg.ExpandEnvironmentStrings(value).strip().strip('"'),
                                           f"{hive_name}\\{base}\\{key} ({bits}-bit)")
                        except FileNotFoundError:
                            continue  # Key without a default launch target.
                        except OSError:
                            report("注册项无法读取，请检查访问权限")
            except FileNotFoundError:
                continue  # A registry view with no App Paths is valid.
            except OSError:
                report("注册表视图无法读取，请检查访问权限")


def _usable_target(raw: str, extensions: set[str], drives: set[str], scope: ScanScope) -> Path | None:
    if ntpath.splitext(raw)[1].lower() not in extensions:
        return None
    resolved = resolve_local_file(raw, drives)
    if not resolved:
        return None
    path = resolved[0]
    try:
        if not scope.ancestor_reason(path.parent):
            return path
    except OSError:
        pass
    return None


def _shortcut_target(row, drives: set[str], scope: ScanScope) -> tuple[str, bool] | None:
    if not row:
        return None
    raw, _arguments, app_id = row
    if raw:
        file = _usable_target(raw, _SHORTCUT_TARGETS, drives, scope)
        return (str(file), False) if file else None
    return (app_id, True) if _valid_app_id(app_id) else None


def _registered_target(row, drives: set[str], scope: ScanScope):
    name, path, raw, arguments, explicit_id = row
    app_id = explicit_id if _valid_app_id(explicit_id) else path if _valid_app_id(path) else ""
    file = _usable_target(raw or path, _SHORTCUT_TARGETS, drives, scope)
    if file:
        return str(file), False, app_id
    if app_id and (not raw or raw.startswith(("::", "shell:"))) and not ntpath.isabs(path):
        return app_id, True, app_id
    return None


def _app_signature(row) -> str:
    return _hash(ntpath.normcase(row[1]), ntpath.normcase(row[2]), row[3], row[4].casefold())


def _scan_directories(roots: list[str], drives: set[str], scope: ScanScope, cancel: threading.Event,
                      report: Callable) -> dict[Path, set[str]]:
    selected: dict[Path, set[str]] = {}

    def include(source: str, raw: str | None, required: bool = False) -> None:
        _check(cancel)
        path = _local_path(raw, drives) if raw else None
        if path is None:
            if required:
                report(source, "目录不可用，请检查扫描位置")
            return
        try:
            if not stat.S_ISDIR(_check_tree_path(path).st_mode):
                raise ValueError("不是目录")
            if "~" in str(path):
                path = path.resolve(strict=True)
            reason = scope.ancestor_reason(path)
            if reason:
                report(source, reason.value)
                return
            selected.setdefault(path, set()).add(source)
        except (OSError, ValueError):
            if required:
                report(source, "目录不存在、无法读取或经过重解析点")

    for source, folder in _shell_folders():
        include(source, folder, required=bool(folder))
    for source, raw in software_roots(list_fixed_drives()):
        include(source, raw)
    # Some uninstall entries contain an entire drive, profile or Windows directory
    # instead of an application directory. They must not expand a default scan.
    broad = {Path(x) for key in ("USERPROFILE", "PROGRAMDATA", "LOCALAPPDATA", "SYSTEMROOT", "APPDATA")
             if (x := os.environ.get(key))}
    broad |= {parent for path in broad for parent in path.parents}
    for raw in registered_locations(lambda: _check(cancel), lambda msg: report("install-directory", msg)):
        path = _local_path(raw, drives)
        if path and path.parent != path and path not in broad:
            include("install-directory", str(path))
    for raw in roots:
        include("directory", raw, required=True)
    return selected


def scan(roots: list[str], cancel: threading.Event, progress: Callable[[str, int], None]
         ) -> tuple[list[dict], list[str]]:
    _check(cancel)
    if os.name != "nt":
        raise RuntimeError("程序扫描需要 Windows。")
    drives = local_drives()
    scope = ScanScope(lambda: _check(cancel))
    warnings: Counter[tuple[str, str]] = Counter()
    catalog = _Catalog()

    def report(source: str, reason: str, count: int = 1) -> None:
        if count:
            warnings[source, reason] += count

    progress("install-directory", 0)
    selected = _scan_directories(roots, drives, scope, cancel, report)
    shortcuts: dict[str, list[tuple[str, str]]] = {}
    for root, source_set in sorted(selected.items()):
        if any(parent in selected for parent in root.parents):
            continue
        stage = "directory" if "directory" in source_set else sorted(source_set)[0]
        progress(stage, len(catalog.entries))
        for path in _walk(root, {".exe", ".com", ".lnk"}, cancel, lambda why: report(stage, why), scope):
            origins = [(source, str(path) if source in {"start-menu", "desktop"} else str(parent))
                       for parent in path.parents for source in sorted(selected.get(parent, ()))]
            if path.suffix.lower() == ".lnk":
                shortcuts[str(path)] = origins
            else:
                catalog.add(path.stem, str(path), "file", str(path), origins)
                if len(catalog.entries) % 128 == 0:
                    progress(stage, len(catalog.entries))

    progress("app-path", len(catalog.entries))
    for raw, location in _registry_paths(cancel, lambda reason: report("app-path", reason)):
        file = _usable_target(raw, {".exe", ".com"}, drives, scope)
        if file:
            catalog.add(file.stem, str(file), "file", str(file), [("app-path", location)], old_target=raw)

    progress("registered-app", len(catalog.entries))
    keys = sorted(shortcuts, key=ntpath.normcase)
    apps = []
    apps_by_id = {}
    link_groups = {}
    # Avoid a giant COM query on machines with thousands of .lnk files.
    for offset in range(0, max(1, len(keys)), 256):
        _check(cancel)
        batch = keys[offset:offset + 256]
        try:
            shell = _shell_metadata(batch, cancel, include_apps=offset == 0)
        except (OSError, ValueError):
            if not offset:
                report("registered-app", "系统应用列表读取失败，请检查 Windows Shell")
            for path in batch:
                report(shortcuts[path][0][0], "快捷方式读取失败")
            continue
        apps.extend(shell["apps"])
        for app in shell["apps"]:
            for value in (app[4], app[1]):
                if _valid_app_id(value):
                    apps_by_id[value.casefold()] = app
        report("registered-app", "系统应用读取失败", shell["appErrors"])
        for path, row in zip(batch, shell["links"]):
            _check(cancel)
            origins = shortcuts[path]
            if row is None:
                report(origins[0][0], "快捷方式读取失败")
                continue
            resolved = _shortcut_target(row, drives, scope)
            if not resolved:
                continue
            target, app_target = resolved
            old_app_id = target if app_target else ""
            if app_target and (registered := apps_by_id.get(target.casefold())):
                binding = _registered_target(registered, drives, scope)
                if not binding:
                    continue
                target, app_target = binding[:2]
            try:
                signature = _file_hash(Path(path), lambda: _check(cancel))
            except OSError:
                report(origins[0][0], "快捷方式读取失败")
                continue
            group = catalog.add(Path(path).stem, target, "shortcut", path, origins, row[1], signature, app_target,
                                old_target=row[0] or row[2])
            if old_app_id and not app_target:
                legacy = _hash("app:" + ntpath.normcase(old_app_id), row[1])
                if legacy not in group["legacyIds"]:
                    group["legacyIds"].append(legacy)
            link_groups[ntpath.normcase(path)] = (group, path, row[1], signature, app_target)
        progress("registered-app", len(catalog.entries))

    for row in apps:
        _check(cancel)
        name, app_path, raw_target, args, explicit_id = row
        if not name or not app_path:
            continue
        linked = link_groups.get(ntpath.normcase(app_path)) or link_groups.get(ntpath.normcase(raw_target))
        if linked:
            group, path, arguments, signature, app_target = linked
            catalog.add(name, group["target"], "shortcut", path, [("registered-app", app_path)],
                        arguments, signature, app_target)
            continue
        resolved = _registered_target(row, drives, scope)
        if not resolved:
            continue
        target, app_target, app_id = resolved
        if app_id:
            catalog.add(name, target, "app", app_id, [("registered-app", app_path)],
                        args, _app_signature(row), app_target, old_target=raw_target or app_path)
        elif not args and ntpath.splitext(target)[1].lower() in {".exe", ".com"}:
            catalog.add(name, target, "file", target, [("registered-app", app_path)])
    _check(cancel)
    messages = [f"{_LABELS[source]}：{reason}（{count} 项）。" for (source, reason), count in sorted(warnings.items())]
    if not catalog.entries and any("失败" in reason or "无法" in reason for _, reason in warnings):
        raise RuntimeError("扫描未取得程序。 " + " ".join(messages))
    return catalog.finish(), messages


def validate_launch_entry(entry: dict, *, deadline: float | None = None) -> str:
    """Resolve an indexed option again. Only this return value may reach the OS launcher."""
    path, kind, target = entry["path"], entry["kind"], entry["target"]
    message = "启动入口已变更、不可用或位于排除目录，请重新扫描后再试。"
    if deadline is None:
        deadline = time.monotonic() + 6
    timeout_message = "校验启动入口超时，请重试。"
    def checkpoint() -> None:
        if deadline <= time.monotonic():
            raise ValueError(timeout_message)
    checkpoint()
    drives, scope = local_drives(), ScanScope(checkpoint)
    if kind == "file":
        file = _usable_target(path, {".exe", ".com"}, drives, scope)
        if file and ntpath.normcase(str(file)) == ntpath.normcase(target):
            return str(file)
    elif kind == "shortcut":
        file = _usable_target(path, {".lnk"}, drives, scope)
        if file:
            try:
                if _file_hash(file, checkpoint) != entry["signature"]:
                    raise ValueError(message)
                row = _shell_metadata([str(file)], threading.Event(), include_apps=False, deadline=deadline)["links"][0]
                resolved = _shortcut_target(row, drives, scope)
                if resolved and resolved[1] and ntpath.normcase(resolved[0]) != ntpath.normcase(target):
                    app_id = resolved[0]
                    rows = _shell_metadata([], threading.Event(), deadline=deadline, app_id=app_id)["apps"]
                    resolved = next((_registered_target(app, drives, scope) for app in rows
                                     if app_id.casefold() in {app[1].casefold(), app[4].casefold()}), None)
                if resolved and ntpath.normcase(resolved[0]) == ntpath.normcase(target):
                    return str(file)
            except TimeoutError as error:
                raise ValueError(timeout_message) from error
            except OSError as error:
                raise ValueError(message) from error
    elif kind == "app" and _valid_app_id(path):
        try:
            rows = _shell_metadata([], threading.Event(), deadline=deadline, app_id=path)["apps"]
        except TimeoutError as error:
            raise ValueError(timeout_message) from error
        except (OSError, ValueError) as error:
            raise ValueError(message) from error
        for row in rows:
            if path.casefold() not in {row[1].casefold(), row[4].casefold()}:
                continue
            resolved = _registered_target(row, drives, scope)
            if (resolved and resolved[2].casefold() == path.casefold() and
                    ntpath.normcase(resolved[0]) == ntpath.normcase(target) and
                    entry["signature"] == _app_signature(row)):
                return "shell:AppsFolder\\" + path
    raise ValueError(message)
