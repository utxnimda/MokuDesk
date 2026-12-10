"""Discover UE workspaces and their local build products without executing project code."""

import hashlib
import json
import os
import re
from collections import deque
from pathlib import Path

from .p4 import discover_projects, p4_snapshot, p4_status


def _key(path: Path) -> str:
    canonical = os.path.normcase(str(path.resolve()))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def _absolute(value: str) -> Path:
    if not isinstance(value, str) or not value.strip() or not Path(value).is_absolute():
        raise ValueError("请选择本机绝对路径。")
    return Path(value).resolve()


def _engine_at(path: Path) -> Path | None:
    for engine in (path / "Engine", path):
        if (engine / "Binaries" / "Win64" / "UnrealEditor.exe").is_file() or (
            engine / "Build" / "BatchFiles" / "Build.bat"
        ).is_file():
            return engine.resolve()
    return None


def _registered_engine(association: str) -> Path | None:
    if not association or os.name != "nt" or not re.fullmatch(r"[\w.{}-]+", association):
        return None
    import winreg

    locations = (
        (winreg.HKEY_CURRENT_USER, r"Software\Epic Games\Unreal Engine\Builds", association),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\EpicGames\Unreal Engine\{association}", "InstalledDirectory"),
    )
    for hive, key, value in locations:
        try:
            with winreg.OpenKey(hive, key, access=winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as entry:
                location = winreg.QueryValueEx(entry, value)[0]
        except OSError:
            continue
        if isinstance(location, str) and Path(location).is_absolute():
            engine = _engine_at(Path(location))
            if engine:
                return engine
    data_root = os.environ.get("PROGRAMDATA", "")
    if not Path(data_root).is_absolute():
        return None
    manifest = Path(data_root) / "Epic" / "UnrealEngineLauncher" / "LauncherInstalled.dat"
    try:
        data = json.loads(manifest.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    entries = data.get("InstallationList") if isinstance(data, dict) else None
    for entry in entries if isinstance(entries, list) else ():
        if isinstance(entry, dict) and entry.get("AppName") == "UE_" + association:
            location = entry.get("InstallLocation")
            if isinstance(location, str) and Path(location).is_absolute():
                return _engine_at(Path(location))
    return None


def _rules(project: Path) -> dict[str, list[str]]:
    rules = {"Game": [], "Client": [], "Server": [], "Editor": []}
    for file in sorted((project.parent / "Source").glob("**/*.Target.cs")):
        name = file.name[:-len(".Target.cs")]
        if not re.fullmatch(r"[A-Za-z0-9_]+", name):
            continue
        code = file.read_text(encoding="utf-8-sig", errors="replace")
        code = re.sub(r"/\*.*?\*/|//[^\n]*", "", code, flags=re.S)
        match = re.search(r"\bType\s*=\s*TargetType\.(Game|Editor|Server|Client)\b", code)
        if match:
            rules[match[1]].append(name)
    return rules


def descriptor_info(path: str, engine_root: str = "") -> dict:
    project = _absolute(path)
    if not project.is_file() or project.suffix.lower() != ".uproject":
        raise ValueError("请选择存在的 .uproject 工程文件。")
    try:
        descriptor = json.loads(project.read_text(encoding="utf-8-sig"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("无法读取 .uproject 的 JSON 描述。") from exc
    if (not isinstance(descriptor, dict) or type(descriptor.get("FileVersion")) is not int
            or descriptor["FileVersion"] < 1):
        raise ValueError(".uproject 缺少有效的 FileVersion。")
    association = descriptor.get("EngineAssociation", "")
    if not isinstance(association, str):
        raise ValueError(".uproject 的 EngineAssociation 无效。")
    if engine_root:
        engine = _engine_at(_absolute(engine_root))
        if not engine:
            raise ValueError("所选引擎缺少 UnrealEditor.exe 或 Build.bat。")
    elif "/" in association or "\\" in association:
        engine = _engine_at((project.parent / association).resolve())
    elif association:
        engine = _registered_engine(association)
    else:
        engine = next((found for base in project.parents if
                       (found := _engine_at(base / "Engine"))), None)

    return {"id": _key(project), "path": str(project), "name": project.stem, "engineRoot": str(engine) if engine else ""}


def inspect_project(path: str, engine_root: str = "") -> dict:
    info = descriptor_info(path, engine_root)
    project = Path(info["path"])
    rules = _rules(project)
    game = rules["Game"] or rules["Client"] or [project.stem]
    server = rules["Server"]
    editor = rules["Editor"] or [project.stem + "Editor"]
    build_targets = {
        "client": project.stem if project.stem in game else game[0],
        "server": next((n for n in server if n == project.stem + "Server"), next(iter(server), "")),
        "editor": next((n for n in editor if n == project.stem + "Editor"), editor[0]),
    }
    return dict(info, buildTargets=build_targets, targetRules=rules)


_CONFIGS = ("DebugGame", "Development", "Shipping", "Test", "Debug")
_SKIP_DIRS = {"engine", "content", "plugins", "binaries", "config", "intermediate", "source",
              "metadata", "deriveddatacache", "saved", "build", ".git", ".svn"}


def _binary(path: Path, names: dict[str, tuple[str, str]], platform: str):
    if platform == "Win64" and path.suffix.lower() != ".exe":
        return None
    if platform == "Linux" and path.suffix.lower() not in ("", ".sh"):
        return None
    base = path.stem if path.suffix else path.name
    match = re.fullmatch(r"(.+?)(?:-(?:Win64|Linux)-(" + "|".join(_CONFIGS) + r"))?", base, re.I)
    if not match or match[1].casefold() not in names:
        return None
    name, kind = names[match[1].casefold()]
    config = next((s for s in _CONFIGS if s.casefold() == (match[2] or "").casefold()), "")
    return name, kind, config


def _is_image(file: Path, platform: str) -> bool:
    try:
        with file.open("rb") as source:
            if platform == "Linux":
                return source.read(4) == b"\x7fELF"
            header = source.read(64)
            if len(header) < 64 or not header.startswith(b"MZ"):
                return False
            offset = int.from_bytes(header[60:64], "little")
            if offset < 64:
                return False
            source.seek(offset)
            return source.read(4) == b"PE\0\0"
    except OSError:
        return False


def _package_targets(root: Path, project: dict, names: dict) -> list[dict]:
    payload = root / project["name"]
    if not (payload / "Content").is_dir():
        return []
    # An archive search root can also contain source checkouts with Content/ and Binaries/.
    if (payload / "Source").is_dir() and not (payload / "AssetRegistry.bin").is_file():
        return []
    result = []
    # Blueprint-only packages can use the engine's generic executable internally.
    inner_names = dict(names)
    for generic, kind in (("UnrealGame", "client"), ("UnrealClient", "client"), ("UnrealServer", "server")):
        target = project["buildTargets"][kind] or project["name"] + "Server"
        inner_names.setdefault(generic.casefold(), (target, kind))
    for platform in ("Win64", "Linux"):
        inner_dir = payload / "Binaries" / platform
        inner = {}
        for file in sorted(inner_dir.iterdir()) if inner_dir.is_dir() else ():
            match = _binary(file, inner_names, platform)
            if (match and file.is_file() and file.resolve().is_relative_to(root)
                    and file.resolve().name.casefold() == file.name.casefold() and _is_image(file, platform)):
                inner.setdefault(match[0], []).append((file, match))
        launchers = {}
        for file in root.iterdir():
            match = _binary(file, names, platform)
            if match and file.is_file():
                launchers[(match[0], match[2])] = file
        for name in sorted({*inner, *(k[0] for k in launchers)}):
            variants = inner.get(name, [])
            choices = []
            if variants:
                for file, (_, kind, config) in variants:
                    entry = launchers.get((name, config), file)
                    if len(variants) == 1:
                        entry = launchers.get((name, ""), entry)
                    if entry != file and platform == "Win64" and not _is_image(entry, platform):
                        entry = file
                    choices.append((entry, kind, config))
            else:
                choices.extend((file, names[name.casefold()][1], cfg)
                               for (target, cfg), file in launchers.items() if target == name)
            for entry, kind, config in choices:
                resolved = entry.resolve()
                if not resolved.is_relative_to(root) or resolved.name.casefold() != entry.name.casefold():
                    continue
                config = config or next((c for part in reversed(root.parts) for c in _CONFIGS
                                         if c.casefold() == part.casefold()), "Unknown")
                label = "服务端" if kind == "server" else "客户端"
                issue = "" if variants else f"未找到有效的 {project['name']}/Binaries/{platform} 程序"
                description = f"{name} · {label} · {platform}"
                result.append({"id": _key(entry), "kind": kind, "platform": platform,
                               "executable": str(resolved), "root": str(root), "targetName": name,
                               "runnable": bool(variants) and platform == "Win64" and os.name == "nt",
                               "label": description + (" · 缺少包内程序" if issue else ""),
                               "issue": issue, "configuration": config})
    return result


def list_targets(project: dict, extra_roots: list[str], *, include_defaults: bool = True) -> list[dict]:
    project_file = _absolute(project["path"])
    found = {}
    if include_defaults and project.get("engineRoot"):
        editor = _absolute(project["engineRoot"]) / "Binaries" / "Win64" / "UnrealEditor.exe"
        if editor.is_file():
            identity = _key(editor)
            found[identity] = {"id": identity, "kind": "editor", "platform": "Win64",
                               "executable": str(editor), "root": str(project_file.parent),
                               "runnable": os.name == "nt", "label": "Unreal Editor",
                               "targetName": project["buildTargets"]["editor"], "configuration": "Development"}
    names = {project_file.stem.casefold(): (project_file.stem, "client")}
    for suffix, kind in (("Client", "client"), ("Server", "server")):
        name = project_file.stem + suffix
        names[name.casefold()] = (name, kind)
    for role in ("Game", "Client", "Server"):
        for name in project.get("targetRules", {}).get(role, []):
            names[name.casefold()] = (name, "server" if role == "Server" else "client")
    saved = project_file.parent / "Saved"
    roots = [*map(_absolute, extra_roots)]
    if include_defaults:
        roots.extend(saved.glob("*Builds"))
    queue = deque((root.resolve(), 0) for root in roots if root.is_dir())
    visited = set()
    while queue:
        root, depth = queue.popleft()
        if root in visited:
            continue
        visited.add(root)
        if len(visited) > 10000:
            raise ValueError("包目录范围太大，请选择更接近具体包体的归档目录。")
        packages = _package_targets(root, project, names)
        for target in packages:
            found[target["id"]] = target
        if not packages and depth < 8:
            for directory in sorted(root.iterdir()):
                if (directory.is_dir() and directory.name.casefold() not in _SKIP_DIRS
                        and not directory.name.startswith(".") and directory.resolve() == directory):
                    queue.append((directory, depth + 1))
    return list(found.values())
