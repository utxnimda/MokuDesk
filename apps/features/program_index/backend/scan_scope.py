"""Identify software locations and prune source workspaces before collecting files."""
from __future__ import annotations

import os
import stat
from enum import Enum
from pathlib import Path
from collections.abc import Callable, Iterator


class Exclusion(str, Enum):
    PROJECT = "已跳过源码工程"
    OUTPUT = "已跳过依赖、构建或缓存目录"


_IGNORED = frozenset("""
    .git .svn .hg .vs .idea .venv venv __pycache__ .cache .cargo .rustup .gradle .m2
    .nuget .npm .pnpm-store .yarn .pytest_cache node_modules site-packages __pypackages__
    cmakefiles target obj build dist intermediate deriveddatacache cache caches gpucache
    codecache temp tmp $recycle.bin $windows.~bt windows.old
""".split()) | {"system volume information", "package cache", "code cache", "temporary internet files"}
_VCS = {".git", ".svn", ".hg", ".p4config", "p4config.txt", ".p4ignore", ".p4ignore.txt"}


def _output(path: Path) -> bool:
    name = path.name.casefold()
    # TEMP/TMP can themselves be explicitly selected roots for portable utilities.
    # Exclude the operating system/user-profile temporary stores, not every directory named tmp.
    if name in {"temp", "tmp"}:
        return path.parent.name.casefold() in {"local", "windows"}
    if name in _IGNORED or name.startswith("cmake-build-"):
        return True
    parent = path.parent.name.casefold()
    return ((parent == "windows" and name in {"winsxs", "installer", "softwaredistribution", "servicing",
                                              "prefetch", "assembly", "microsoft.net"})
            or (parent in {"system32", "syswow64"} and name in {"driverstore", "catroot", "catroot2"})
            or (parent == "local" and name in {"packages", "pip", "npm-cache", "d3dscache"}))


def _cooked_content(directory: Path) -> bool:
    # Packaged UE games can ship a descriptor and Config as well as Content/Paks.
    # lstat each component so checking the exception never traverses a junction.
    content = directory / "Content"
    try:
        for path in (content, content / "Paks"):
            info = path.lstat()
            if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return False
    except OSError:
        return False
    return True


def _project(directory: Path, names: set[str], p4_config: str) -> bool:
    if names & _VCS or p4_config in names or "pyvenv.cfg" in names:
        return True
    if any(name.endswith(".uproject") for name in names):
        if "source" in names or (names & {"config", "content", "plugins"} and not _cooked_content(directory)):
            return True
    if {"assets", "projectsettings", "packages"} <= names or "pom.xml" in names and "src" in names:
        return True
    if any(name.endswith((".sln", ".slnx", ".vcxproj", ".csproj", ".fsproj", ".xcodeproj"))
           for name in names):
        return True
    if "cmakelists.txt" in names and names & {"src", "source", "include", ".gitignore"}:
        return True
    if "cargo.toml" in names and "src" in names:
        return True
    if "go.mod" in names and (names & {"cmd", "internal", "pkg"} or any(name.endswith(".go") for name in names)):
        return True
    if names & {"pyproject.toml", "setup.py"} and names & {"src", "tests", ".gitignore"}:
        return True
    # Installed Electron and npm applications can ship package.json and node_modules.
    # Recognize a source layout using independent development markers.
    return ("package.json" in names and names & {"src", "packages", "apps"} and
            bool(names & {".gitignore", "pnpm-lock.yaml", "package-lock.json", "yarn.lock",
                          "tsconfig.json", "angular.json", "vite.config.ts", "vite.config.js"}))


class ScanScope:
    def __init__(self, checkpoint: Callable[[], None] | None = None) -> None:
        p4 = os.environ.get("P4CONFIG", "").casefold()
        self.p4_config = p4 if p4 and "/" not in p4 and "\\" not in p4 else ".p4config"
        self.cache: dict[Path, Exclusion | None] = {}
        self.checkpoint = checkpoint

    @staticmethod
    def named_exclusion(directory: Path) -> Exclusion | None:
        if directory.name.casefold() in {"workspace", "workspaces", "myworkspace", "工作区", "工作空间"}:
            return Exclusion.PROJECT
        if _output(directory):
            return Exclusion.OUTPUT
        return None

    def reason(self, directory: Path, names: set[str] | None = None) -> Exclusion | None:
        if directory in self.cache:
            return self.cache[directory]
        reason = self.named_exclusion(directory)
        if reason is None and directory.parent != directory:
            if names is None:
                with os.scandir(directory) as entries:
                    names = set()
                    for index, item in enumerate(entries):
                        if self.checkpoint and index % 128 == 0:
                            self.checkpoint()
                        names.add(item.name.casefold())
            if _project(directory, names, self.p4_config):
                reason = Exclusion.PROJECT
        self.cache[directory] = reason
        return reason

    def ancestor_reason(self, directory: Path) -> Exclusion | None:
        for ancestor in (*reversed(directory.parents), directory):
            reason = self.reason(ancestor)
            if reason:
                return reason
        return None


def software_roots(fixed_drives: list[str]) -> Iterator[tuple[str, str]]:
    for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        if value := os.environ.get(key):
            yield "install-directory", value
    if local := os.environ.get("LOCALAPPDATA"):
        yield "install-directory", str(Path(local) / "Programs")
    for drive in fixed_drives:
        for name in ("Program Files", "Program Files (x86)"):
            yield "install-directory", str(Path(drive) / name)
        for name in ("Apps", "Tools", "Soft", "Software", "Portable", "PortableApps", "Game", "Games",
                     "WeGameApps", "工具", "软件", "游戏"):
            yield "portable-directory", str(Path(drive) / name)
    if profile := os.environ.get("USERPROFILE"):
        for name in ("Apps", "Tools", "Portable", "PortableApps"):
            yield "portable-directory", str(Path(profile) / name)


def registered_locations(check_cancel: Callable[[], None], report: Callable[[str], None]) -> Iterator[str]:
    import winreg
    base = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, base, access=winreg.KEY_READ | view) as parent:
                    for index in range(winreg.QueryInfoKey(parent)[0]):
                        check_cancel()
                        try:
                            with winreg.OpenKey(parent, winreg.EnumKey(parent, index)) as item:
                                raw, kind = winreg.QueryValueEx(item, "InstallLocation")
                                if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) and raw:
                                    yield winreg.ExpandEnvironmentStrings(raw).strip().strip('"')
                        except FileNotFoundError:
                            continue
                        except OSError:
                            report("安装位置注册项无法读取")
            except FileNotFoundError:
                continue
            except OSError:
                report("安装位置注册表视图无法读取")
