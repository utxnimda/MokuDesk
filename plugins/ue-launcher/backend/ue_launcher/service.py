"""Module-owned workspace settings, asynchronous scans and bounded launcher RPCs."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import os
from pathlib import Path
from threading import RLock

from opendesk_worker.protocol import ProtocolError
from opendesk_worker.registry import MethodResult

from . import catalog
from .jobs import Jobs, normalize_preset
from .monitor import Monitor
from .recipes import build_configurations


def text(value, maximum=4096):
    if not isinstance(value, str) or len(value) > maximum or (value and not value.isprintable()):
        raise ValueError("输入包含无效字符或超出长度限制。")
    return value.strip()


def directories(values):
    if not isinstance(values, list) or len(values) > 16:
        raise ValueError("最多可添加 16 个额外归档目录。")
    roots = []
    for item in values:
        directory = Path(text(item))
        if not directory.is_absolute() or not directory.is_dir() or directory == Path(directory.anchor):
            raise ValueError("请选择存在的归档目录，范围应小于整个磁盘。")
        roots.append(str(directory.resolve()))
    return list(dict.fromkeys(roots))


def empty_scan(status="idle"):
    return {"scanStatus": status, "scanError": "", "targets": [], "p4Status": "尚未检查"}


class Launcher:
    def __init__(self, directory):
        self.directory = Path(directory)
        if not self.directory.is_absolute():
            raise ValueError("宿主需要提供绝对的模块数据目录。")
        self.path = self.directory / "projects.json"
        self.settings = self._load()
        self.lock = RLock()
        self.jobs = Jobs(self.directory)
        self.jobs.set_limit(self.settings["buildLimit"])
        self.monitor = Monitor(self.jobs.list)
        self.pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="ue-discovery")
        self.pending = set()
        self.scans = {}
        self.generations = {}
        self.stopping = False
        self.discovery = {"status": "idle", "projects": [], "warnings": []}
        self.seen_builds = set()
        for record in self.settings["projects"]:
            self._scan(record)

    def _load(self):
        if not self.path.exists():
            return {"schemaVersion": 1, "projects": [], "selectedProject": "", "buildLimit": 2}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data["schemaVersion"] != 1 or not isinstance(data["projects"], list):
                raise ValueError()
            ids = set()
            for record in data["projects"]:
                for key in ("id", "path", "name", "engineOverride", "client", "stream", "selectedTarget", "selectedPreset"):
                    text(record[key])
                if not Path(record["path"]).is_absolute() or not record["id"] or record["id"] in ids:
                    raise ValueError()
                ids.add(record["id"])
                if not isinstance(record["extraRoots"], list) or not all(Path(text(p)).is_absolute() for p in record["extraRoots"]):
                    raise ValueError()
                if not isinstance(record["presets"], list):
                    raise ValueError()
                for preset in record["presets"]:
                    if not text(preset["name"], 64):
                        raise ValueError()
                    normalize_preset(preset["options"])
            if data["selectedProject"] and data["selectedProject"] not in ids:
                raise ValueError()
            if type(data["buildLimit"]) is not int or not 1 <= data["buildLimit"] <= 4:
                raise ValueError()
            return data
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("工程列表格式损坏或版本不兼容，请检查模块数据目录中的 projects.json。") from error

    def _save(self, settings):
        self.directory.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(settings, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(self.path)
        self.settings = settings

    @staticmethod
    def _record(settings, project_id):
        for record in settings["projects"]:
            if record["id"] == project_id:
                return record
        raise ValueError("工程已不在列表中，请刷新页签。")

    def _submit(self, work):
        future = self.pool.submit(work)
        self.pending.add(future)
        def settled(finished):
            with self.lock:
                self.pending.discard(finished)
        future.add_done_callback(settled)

    def _scan(self, record, completed=None):
        project_id = record["id"]
        token = object()
        self.generations[project_id] = token
        self.scans[project_id] = empty_scan("scanning")
        def scan():
            try:
                project = catalog.inspect_project(record["path"], record["engineOverride"])
                project.update(client=record["client"], stream=record["stream"], p4Verified=bool(record["client"]))
                archive = self.jobs.archive_root(project)
                targets = catalog.list_targets(project, [*record["extraRoots"], str(archive)])
                for target in targets:
                    target["buildConfigurations"] = build_configurations(project, target["kind"])
                    target["buildable"] = bool(project["engineRoot"] and target["platform"] == "Win64"
                                                and project["buildTargets"].get(target["kind"]))
                for kind, label in (("client", "客户端"), ("server", "服务端"), ("editor", "Editor")):
                    name = project["buildTargets"].get(kind)
                    if not name or any(t["kind"] == kind and t["platform"] == "Win64" for t in targets):
                        continue
                    configs = build_configurations(project, kind)
                    targets.append({"id": f"build-{kind}", "kind": kind, "platform": "Win64",
                                    "label": f"{label} · 尚未构建", "targetName": name, "configuration": configs[0],
                                    "buildConfigurations": configs,
                                    "executable": "", "root": "", "runnable": False, "buildable": bool(project["engineRoot"])})
                with self.lock:
                    if self.generations.get(project_id) is not token:
                        return
                    if completed:
                        new_target = next((t for t in targets if t["executable"] == completed["builtExecutable"]), None)
                        settings = deepcopy(self.settings)
                        current = self._record(settings, project_id)
                        if new_target and current["selectedTarget"] in ("", completed["requestedTargetId"]):
                            current["selectedTarget"] = new_target["id"]
                            self._save(settings)
                    self.scans[project_id] = {"project": project, "targets": targets, "scanStatus": "ready",
                                              "scanError": "", "p4Status": "正在检查 P4"}
                snapshot = catalog.p4_snapshot(project)
                with self.lock:
                    if self.generations.get(project_id) is token:
                        project["p4Verified"] = snapshot["verified"]
                        if snapshot["verified"]:
                            project.update(client=snapshot["client"], stream=snapshot["stream"])
                            stored = self._record(self.settings, project_id)
                            if (stored["client"], stored["stream"]) != (project["client"], project["stream"]):
                                settings = deepcopy(self.settings)
                                self._record(settings, project_id).update(client=project["client"], stream=project["stream"])
                                self._save(settings)
                        status = snapshot["status"]
                        if not snapshot["verified"] and project["client"]:
                            status += "（工作区标签来自上次发现）"
                        self.scans[project_id]["p4Status"] = status
            except Exception as error:
                with self.lock:
                    if self.generations.get(project_id) is token:
                        self.scans[project_id].update(scanStatus="failed", scanError=str(error))
        self._submit(scan)

    def discover(self, directory=""):
        if self.discovery["status"] == "discovering":
            return
        directory = text(directory)
        if directory and (not Path(directory).is_absolute() or not Path(directory).is_dir()):
            raise ValueError("P4 工作目录应为存在的绝对路径。")
        if not directory and self.settings["selectedProject"]:
            parent = Path(self._record(self.settings, self.settings["selectedProject"])["path"]).parent
            if parent.is_dir():
                directory = str(parent)
        self.discovery = {"status": "discovering", "projects": [], "warnings": []}
        def discover():
            try:
                result = catalog.discover_projects(directory)
                status = "ready"
            except Exception as error:
                result, status = {"projects": [], "warnings": [str(error)]}, "failed"
            with self.lock:
                self.discovery = {"status": status, **result}
        self._submit(discover)

    def _target_states(self, project, targets):
        # One executable can have separate UBT receipts. Query all configurations
        # together so the input fingerprint is still computed once per project.
        queries = []
        for target in targets:
            if target["kind"] == "editor":
                queries.extend(dict(target, id=f"{target['id']}:{config}", configuration=config)
                               for config in target["buildConfigurations"])
            else:
                queries.append(target)
        statuses = self.jobs.freshness_batch(project, queries) if queries and not self.stopping else {}
        result = []
        for target in targets:
            key = target["id"]
            if target["kind"] == "editor":
                by_config = {config: statuses.get(f"{key}:{config}", "unknown")
                             for config in target["buildConfigurations"]}
                result.append(dict(target, freshnessByConfiguration=by_config,
                                   freshness=by_config.get(target["configuration"], "unknown")))
            else:
                result.append(dict(target, freshness=statuses.get(key, "unknown")))
        return result

    def state(self):
        tasks = self.jobs.list()
        self.seen_builds.intersection_update(t["id"] for t in tasks)
        completed = {}
        for task in tasks:
            if task.get("builtExecutable") and task["id"] not in self.seen_builds:
                self.seen_builds.add(task["id"])
                completed.setdefault(task["projectId"], task)
        projects = []
        for record in self.settings["projects"]:
            if record["id"] in completed and not self.stopping:
                self._scan(record, completed[record["id"]])
            scan = self.scans.get(record["id"], empty_scan())
            project = scan.get("project", {})
            targets = scan["targets"]
            projects.append({**record, "engineRoot": project.get("engineRoot", record["engineOverride"]),
                             "client": project.get("client", record["client"]), "stream": project.get("stream", record["stream"]),
                             "targets": self._target_states(project, targets),
                             **{key: scan[key] for key in ("scanStatus", "scanError", "p4Status")}})
        # Detailed output is served by the authenticated read-only log view.
        return {"projects": projects, "selectedProject": self.settings["selectedProject"],
                "buildLimit": self.settings["buildLimit"], "discovery": self.discovery,
                "tasks": [{**task, "logs": [line[-400:] for line in task["logs"][-2:]]} for task in tasks]}

    def add(self, path, engineRoot="", extraRoots=None, client="", stream=""):
        override = text(engineRoot)
        project = catalog.descriptor_info(text(path), override)
        settings = deepcopy(self.settings)
        if not any(row["id"] == project["id"] for row in settings["projects"]):
            if len(settings["projects"]) >= 64:
                raise ValueError("工程列表已满（64 项）。")
            if client or stream:
                if not any(p["path"] == project["path"] and p["client"] == client and p["stream"] == stream
                           for p in self.discovery["projects"]):
                    raise ValueError("P4 候选已变化，请重新发现工作区。")
            settings["projects"].append({"id": project["id"], "path": project["path"], "name": project["name"],
                                         "client": client, "stream": stream, "engineOverride": override,
                                         "extraRoots": directories([] if extraRoots is None else extraRoots),
                                         "presets": [], "selectedTarget": "", "selectedPreset": ""})
        settings["selectedProject"] = project["id"]
        self._save(settings)
        self._scan(self._record(settings, project["id"]))
        return {"projectId": project["id"]}

    def configure(self, projectId, engineRoot, extraRoots):
        settings = deepcopy(self.settings)
        record = self._record(settings, projectId)
        override = text(engineRoot)
        if override:
            catalog.descriptor_info(record["path"], override)
        record.update(engineOverride=override, extraRoots=directories(extraRoots))
        self._save(settings)
        self._scan(record)

    def refresh(self, projectId):
        record = self._record(self.settings, projectId)
        if self.scans.get(projectId, {}).get("scanStatus") != "scanning":
            self._scan(record)

    def select(self, projectId):
        self._record(self.settings, projectId)
        self._save({**self.settings, "selectedProject": projectId})

    def remove(self, projectId):
        settings = deepcopy(self.settings)
        record = self._record(settings, projectId)
        if any(t.get("projectId") == projectId and t["status"] in ("queued", "running", "cancelling") for t in self.jobs.list()):
            raise ValueError("请先等待或取消该工程的活动任务。")
        settings["projects"].remove(record)
        if settings["selectedProject"] == projectId:
            settings["selectedProject"] = next((p["id"] for p in settings["projects"]), "")
        self._save(settings)
        self.generations.pop(projectId, None)
        self.scans.pop(projectId, None)

    def preference(self, projectId, targetId, presetName):
        settings = deepcopy(self.settings)
        record = self._record(settings, projectId)
        record.update(selectedTarget=text(targetId, 128), selectedPreset=text(presetName, 64))
        self._save(settings)

    def preset(self, projectId, name, options):
        settings = deepcopy(self.settings)
        record = self._record(settings, projectId)
        name = text(name, 64)
        if not name:
            raise ValueError("请输入预设名称。")
        presets = [p for p in record["presets"] if p["name"] != name]
        if len(presets) >= 32:
            raise ValueError("每个工程最多保存 32 个预设。")
        record.update(presets=[*presets, {"name": name, "options": normalize_preset(options)}], selectedPreset=name)
        self._save(settings)

    def start(self, projectId, targetId, action, options):
        self._record(self.settings, projectId)
        scan = self.scans.get(projectId, {})
        target = next((row for row in scan.get("targets", []) if row["id"] == targetId), None)
        if scan.get("scanStatus") != "ready" or not target:
            raise ValueError("目标已变化，请刷新工程并重新选择。")
        if action not in ("launch", "build", "buildLaunch"):
            raise ValueError("未知操作。")
        if not target["runnable" if action == "launch" else "buildable"]:
            raise ValueError("当前目标不支持此操作。")
        return self.jobs.start(scan["project"], target, action, normalize_preset(options))

    def limit(self, count):
        if type(count) is not int or not 1 <= count <= 4:
            raise ValueError("并行构建数必须为 1 到 4。")
        self._save({**self.settings, "buildLimit": count})
        self.jobs.set_limit(count)

    def prepare_shutdown(self):
        self.stopping = True
        self.pool.shutdown(wait=False, cancel_futures=True)
        result = self.jobs.prepare_shutdown()
        active = result["active"] + len(self.pending)
        if active == 0 and result["ready"]:
            self.monitor.close()
            return {"ready": True, "active": 0}
        return {"ready": False, "active": max(active, 1)}

    def dispatch(self, method, params):
        handlers = {"ue.state": self.state, "ue.discover": self.discover, "ue.add": self.add,
                    "ue.refresh": self.refresh, "ue.select": self.select, "ue.configure": self.configure,
                    "ue.preset": self.preset, "ue.preference": self.preference, "ue.start": self.start,
                    "ue.cancel": lambda id: self.jobs.cancel(id), "ue.remove": self.remove, "ue.limit": self.limit,
                    "ue.monitor": lambda: {"url": self.monitor.url()}, "module.webapp": lambda: {"url": self.monitor.url()},
                    "module.prepareShutdown": self.prepare_shutdown}
        with self.lock:
            if self.stopping and method not in ("ue.state", "module.prepareShutdown", "ue.cancel"):
                raise ValueError("页签正在停止，请稍后重试。")
            result = handlers[method](**params)
            return {} if result is None else result


def register(registry):
    service = Launcher(Path(os.environ.get("OPENDESK_MODULE_DATA_DIR", "")))
    def handler(method):
        def call(params):
            try:
                return MethodResult(service.dispatch(method, params))
            except TypeError as error:
                raise ProtocolError("INVALID_PARAMS", "请检查操作参数及类型。") from error
            except (ValueError, RuntimeError, OSError) as error:
                raise ProtocolError("UE_LAUNCHER_ERROR", str(error)) from error
        return call
    for operation in ("state", "discover", "add", "select", "refresh", "configure", "preset", "preference",
                      "start", "cancel", "remove", "limit", "monitor"):
        method = "ue." + operation
        registry.register(method, handler(method))
    for method in ("module.webapp", "module.prepareShutdown"):
        registry.register(method, handler(method))
