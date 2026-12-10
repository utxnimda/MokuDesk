"""Local build provenance. No receipt means an imported package has unknown provenance."""

import hashlib
import json
import os
import stat
import threading
import time
from pathlib import Path

from .processes import Cancelled


def _raise(error):
    raise error


def input_stamp(project, cancelled=None):
    """Fingerprint names, size and nanosecond timestamps of local build inputs."""
    descriptor = Path(project["path"])
    engine = Path(project["engineRoot"])
    digest = hashlib.sha256()
    for text in (str(descriptor), str(engine), project.get("client", ""), project.get("stream", "")):
        digest.update(str(text).encode("utf-8") + b"\0")

    def add(path, base):
        info = path.stat()
        digest.update(str(path.relative_to(base)).encode("utf-8") + b"\0")
        digest.update(f"{info.st_size}/{info.st_mtime_ns}\n".encode("ascii"))

    add(descriptor, descriptor.parent)
    inputs = ("Source", "Content", "Config", "Shaders", "Plugins", "Build", "Platforms")
    for base, directories in ((descriptor.parent, (*inputs, "Script", "Scripts")), (engine, inputs)):
        for name in directories:
            folder = base / name
            if not folder.is_dir():
                continue
            for root, dirs, files in os.walk(folder, onerror=_raise):
                if cancelled and cancelled.is_set():
                    raise Cancelled()
                current = Path(root)
                # Exclude generated plugin outputs, not equally named subfolders of content.
                if any(filename.endswith(".uplugin") for filename in files):
                    dirs[:] = [d for d in dirs if d.casefold() not in
                               {"binaries", "saved", "intermediate", "deriveddatacache"}]
                dirs[:] = sorted(d for d in dirs if d not in {".git", ".svn"})
                for directory in dirs:
                    linked = current / directory
                    if linked.is_symlink() or getattr(linked.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                        raise OSError("输入目录包含链接，无法确认构建版本。")
                for filename in sorted(files):
                    add(current / filename, base)
    return digest.hexdigest()


def _entry(target):
    if not target.get("executable"):
        return ""
    path = os.path.normcase(os.path.abspath(target["executable"]))
    return path + "|" + target["configuration"] if target["kind"] == "editor" else path


def _artifact_stamp(project, target, proof):
    """Check the whole published archive or the binaries in the matching UBT target receipt."""
    digest = hashlib.sha256()
    proof = Path(proof)

    def add(file, name):
        info = file.stat()
        digest.update(str(name).encode("utf-8") + b"\0")
        digest.update(f"{info.st_size}/{info.st_mtime_ns}\n".encode("ascii"))

    if target["kind"] != "editor":
        if not proof.is_dir():
            raise FileNotFoundError(proof)
        runtime_dirs = {Path(target["root"]) / project["name"] / "Saved", Path(target["root"]) / "Engine/Saved"}
        for root, dirs, names in os.walk(proof, onerror=_raise):
            current = Path(root)
            dirs[:] = sorted(d for d in dirs if current / d not in runtime_dirs)
            for directory in dirs:
                child = current / directory
                if child.is_symlink() or getattr(child.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise OSError("归档含外部目录链接。")
            for name in sorted(names):
                add(current / name, (current / name).relative_to(proof))
    else:
        add(Path(target["executable"]), "editor")
        if proof.suffix == ".target":
            receipt = json.loads(proof.read_text(encoding="utf-8-sig"))
            if (receipt.get("Configuration") != target["configuration"] or receipt.get("Platform") != "Win64"
                    or receipt.get("TargetName") != project["buildTargets"]["editor"]):
                raise ValueError("Editor 构建收据与目标配置不一致。")
            add(proof, "receipt")
            for product in receipt["BuildProducts"]:
                if product["Type"] not in {"Executable", "DynamicLibrary", "RequiredResource"}:
                    continue
                paths = {"$(EngineDir)/": Path(project["engineRoot"]), "$(ProjectDir)/": Path(project["path"]).parent}
                for prefix, base in paths.items():
                    raw = product["Path"].replace(chr(92), "/")
                    if raw.startswith(prefix):
                        file = (base / raw[len(prefix):]).resolve()
                        if file.is_relative_to(base):
                            add(file, raw)
                            break
                else:
                    raise ValueError("Editor 收据中存在无法核对的构建产物。")
    return digest.hexdigest()


class Receipts:
    def __init__(self, data_root):
        self.folder = Path(data_root) / "receipts"
        self.lock = threading.RLock()
        self.records = {}
        self.stamps = {}
        self.refreshing = {}

    @staticmethod
    def _scope(project):
        return (project["path"], project.get("engineRoot"), project.get("client"), project.get("stream"))

    def _path(self, project):
        key = hashlib.sha256(os.path.normcase(project["path"]).encode("utf-8")).hexdigest()
        return self.folder / (key + ".json")

    def _records(self, project):
        path = self._path(project)
        if path not in self.records:
            if path.is_file():
                data = json.loads(path.read_text(encoding="utf-8"))
                if data.get("schema") != 1 or not isinstance(data.get("entries"), dict):
                    raise ValueError("构建记录版本无法读取，请检查插件数据目录。")
                self.records[path] = data["entries"]
            else:
                self.records[path] = {}
        return self.records[path]

    def save(self, project, target, stamp, proof):
        artifact = _artifact_stamp(project, target, proof)
        with self.lock:
            entries = dict(self._records(project))
            entries[_entry(target)] = {"stamp": stamp, "proof": str(proof), "artifact": artifact}
            path = self._path(project)
            self.folder.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps({"schema": 1, "entries": entries}, ensure_ascii=False), encoding="utf-8")
            temp.replace(path)
            self.records[path] = entries
            key = self._scope(project)
            self.stamps.pop(key, None)
            self.refreshing.pop(key, None)

    def freshness_batch(self, project, targets):
        result = {target["id"]: "unknown" for target in targets}
        with self.lock:
            entries = self._records(project)
            matches = [(t, entries[_entry(t)]) for t in targets if _entry(t) in entries and
                       not t.get("issue") and (t.get("platform") != "Win64" or t.get("runnable"))]
            if not matches:
                return result
            key = self._scope(project)
            statuses, refreshed, evaluated = self.stamps.get(key, ({}, 0, set()))
            requested = {_entry(t) for t, _ in matches}
            if not refreshed or time.monotonic() - refreshed > 30 or not requested <= evaluated:
                statuses = {}
                if key not in self.refreshing:
                    token = object()
                    self.refreshing[key] = token
                    threading.Thread(target=self._refresh, args=(project.copy(), key, token, matches), daemon=True).start()
            for target, _ in matches:
                result[target["id"]] = statuses.get(_entry(target), "unknown")
        return result

    def _refresh(self, project, key, token, matches):
        statuses = {}
        try:
            stamp = input_stamp(project)
            for target, receipt in matches:
                if not receipt.get("stamp") or not receipt.get("artifact"):
                    continue
                if stamp != receipt["stamp"]:
                    statuses[_entry(target)] = "stale"
                    continue
                try:
                    actual = _artifact_stamp(project, target, receipt["proof"])
                    statuses[_entry(target)] = "current" if actual == receipt["artifact"] else "stale"
                except (OSError, ValueError, KeyError):
                    continue
        except OSError:
            pass  # Unverifiable inputs are explicitly surfaced as unknown.
        finally:
            with self.lock:
                if self.refreshing.get(key) is token:
                    self.stamps[key] = statuses, time.monotonic(), {_entry(t) for t, _ in matches}
                    del self.refreshing[key]
