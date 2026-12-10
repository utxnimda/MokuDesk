"""Module-owned UE jobs, isolated archives and build provenance."""

import os
import re
import socket
import tempfile
import threading
import time
import uuid
from collections import deque
from pathlib import Path

from . import catalog, p4
from .processes import Cancelled, editor_running, launch_interactive, run_build
from .receipts import Receipts, input_stamp
from .recipes import build_recipe, launch_command, normalize_preset, pre_steps


ACTIVE = {"queued", "running", "cancelling"}


class Jobs:
    def __init__(self, data_root: Path):
        self.receipts = Receipts(data_root)
        self.lock = threading.RLock()
        self.jobs = {}
        self.limit = 2
        self.stopping = False
        self.starting_ports = {}
        self.starting_editors = {}

    @staticmethod
    def archive_root(project):
        return Path(project["path"]).parent / "Saved" / "OpenDeskBuilds"

    def freshness_batch(self, project, targets):
        return self.receipts.freshness_batch(project, targets)

    def freshness(self, project, target):
        return self.freshness_batch(project, [target])[target["id"]]

    def set_limit(self, count):
        if type(count) is not int or not 1 <= count <= 4:
            raise ValueError("并行构建数应为 1 到 4。")
        with self.lock:
            self.limit = count
            self._schedule()

    @staticmethod
    def _view(job):
        return {key: job[key] for key in ("id", "label", "status", "detail", "projectId", "action",
                                          "builtExecutable", "requestedTargetId")} | {
            "logs": list(job["logs"])}

    def list(self):
        with self.lock:
            return [self._view(j) for j in reversed(self.jobs.values())]

    def start(self, project, target, action, preset):
        options = normalize_preset(preset)
        if action not in {"launch", "build", "buildLaunch"}:
            raise ValueError("不支持的任务类型。")
        if action == "launch" and not target["runnable"]:
            raise ValueError("当前目标不可直接运行。")
        if action == "buildLaunch" and target["platform"] != "Win64":
            raise ValueError("交叉编译的目标请使用「仅构建」。")
        if action != "launch" and target.get("buildable") is False:
            raise ValueError("当前目标没有可用的构建配方。")
        name = {"launch": "启动", "build": "构建", "buildLaunch": "构建并启动"}[action]
        with self.lock:
            if self.stopping:
                raise ValueError("启动器正在关闭。")
            while len(self.jobs) >= 32:
                finished = next((key for key, j in self.jobs.items() if j["status"] not in ACTIVE), None)
                if not finished:
                    raise ValueError("任务队列已满，请等待已有任务。")
                del self.jobs[finished]
            identity = uuid.uuid4().hex
            # UBT, cooking and staging can write shared engine and project intermediates.
            resources = {os.path.normcase(os.path.realpath(Path(project["path"]).parent)),
                         os.path.normcase(os.path.realpath(project["engineRoot"]))}
            job = {"id": identity, "projectId": project["id"], "label": f"{project['name']} · {target['label']} · {name}",
                   "status": "queued", "detail": "等待可用构建槽位或共享工作区。", "logs": deque(maxlen=30),
                   "resources": resources, "project": project.copy(), "target": target.copy(), "options": options,
                   "action": action, "cancel": threading.Event(), "committing": False,
                   "builtExecutable": "", "requestedTargetId": target["id"]}
            self.jobs[identity] = job
            self._schedule()
            return self._view(job)

    def _schedule(self):
        running = [j for j in self.jobs.values() if j["status"] in {"running", "cancelling"}]
        for job in self.jobs.values():
            if job["status"] != "queued":
                continue
            builders = [j for j in running if j["action"] != "launch"]
            if job["action"] == "launch":
                if len(running) - len(builders) >= 4 or (job["target"]["kind"] == "editor" and
                        any(job["resources"] & j["resources"] for j in builders)):
                    continue
            elif len(builders) >= self.limit or any(job["resources"] & j["resources"] for j in running
                                                    if j["action"] != "launch" or j["target"]["kind"] == "editor"):
                continue
            job.update(status="running", detail="正在准备任务。")
            running.append(job)
            threading.Thread(target=self._execute, args=(job,), daemon=True).start()

    def cancel(self, identity):
        with self.lock:
            if identity not in self.jobs:
                raise ValueError("未找到该任务。")
            job = self.jobs[identity]
            if job["status"] in ACTIVE:
                if job["committing"]:
                    raise ValueError("正在发布包体或向 Windows 桌面交接，此步骤已开始，请等待结果。")
                self._request_stop(job)
            return self._view(job)

    @staticmethod
    def _request_stop(job):
        job["cancel"].set()
        if job["status"] == "queued":
            job.update(status="cancelled", detail="已从队列取消。")
        else:
            job.update(status="cancelling", detail="正在停止本任务及其构建子进程。")

    def prepare_shutdown(self):
        with self.lock:
            self.stopping = True
            for job in self.jobs.values():
                if job["status"] in {"queued", "running"} and not job["committing"]:
                    self._request_stop(job)
            count = sum(j["status"] in ACTIVE for j in self.jobs.values())
            return {"ready": count == 0, "active": count}

    def _log(self, job, line):
        clean = re.sub(r"(?i)((?:password|token|secret|api[_-]?key)\s*[=:]\s*)\S+",
                       r"\1[隐藏]", line)
        with self.lock:
            job["logs"].append(clean[:320])

    def _detail(self, job, detail):
        with self.lock:
            if job["cancel"].is_set():
                raise Cancelled()
            job["detail"] = detail
            self._log(job, detail)

    def _commit(self, job):
        with self.lock:
            if job["cancel"].is_set():
                raise Cancelled()
            job["committing"] = True

    def _execute(self, job):
        try:
            project, target, options = job["project"], job["target"], job["options"]
            if project.get("p4Verified"):
                p4.assert_binding(project)
            if job["action"] != "launch":
                target = self._build(job, project, target, options)
            if job["action"] != "build":
                self._detail(job, "正在向 Windows 桌面提交启动请求。")
                self._launch(job, project, target, options)
                detail = "已向桌面提交启动请求，可在新窗口查看运行状态。"
            else:
                detail = "已完成构建并核对产物。"
            status = "succeeded"
        except Cancelled:
            status, detail = "cancelled", "本任务已取消。"
        except Exception as exc:
            status, detail = "failed", f"{type(exc).__name__}：{exc}"
        with self.lock:
            job.update(status=status, detail=detail[:500])
            self._log(job, detail)
            self._schedule()

    def _server_port(self, project, options):
        if "port" in options:
            return options["port"]
        port = 7777
        root = Path(project["path"]).parent
        for path in (Path(project["engineRoot"]) / "Config/BaseEngine.ini", root / "Config/DefaultEngine.ini",
                     root / "Config/Windows/WindowsEngine.ini", root / "Config/WindowsServer/WindowsServerEngine.ini"):
            if not path.is_file():
                continue
            section = ""
            for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                line = line.strip()
                if line.startswith("["):
                    section = line.lower()
                elif section == "[url]":
                    match = re.fullmatch(r"port\s*=\s*(\d+)\s*(?:;.*)?", line, re.I)
                    if match and 1 <= int(match[1]) <= 65535:
                        port = int(match[1])
        return port

    def _launch(self, job, project, target, options):
        port = None
        if target["kind"] == "server":
            port = self._server_port(project, options)
            options = dict(options, port=port)
        exe, args, cwd = launch_command(project, target, options)
        self._commit(job)
        with self.lock:
            if port is not None:
                if self.starting_ports.get(port, 0) > time.monotonic():
                    raise ValueError(f"UDP 端口 {port} 已有服务端正在启动；请选择其他端口。")
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                    if os.name == "nt":
                        probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                    try:
                        probe.bind(("", port))
                    except OSError as exc:
                        raise ValueError(f"UDP 端口 {port} 已占用或不可用，请选择其他端口。") from exc
                self.starting_ports[port] = time.monotonic() + 120
        # A timed-out handoff may already have launched. Keep its short reservation.
        launch_interactive(exe, args, cwd)
        if target["kind"] == "editor":
            with self.lock:
                self.starting_editors[project["engineRoot"]] = time.monotonic() + 30

    def _stamp(self, job, project):
        try:
            return input_stamp(project, job["cancel"])
        except OSError as exc:
            self._log(job, f"输入指纹不可用，产物版本将显示待确认：{exc}")
            return None

    def _build(self, job, project, target, options):
        self._detail(job, "正在准备构建配方与输入记录。")
        saved = Path(project["path"]).parent / "Saved"
        engine = project["engineRoot"]
        if self.starting_editors.get(engine, 0) > time.monotonic() or editor_running(engine):
            raise ValueError("该引擎的 Editor 正在启动或运行，请关闭后重新构建；其他引擎的任务可继续。")
        work = saved / "OpenDeskBuildWork"
        if work.resolve() != work:
            raise ValueError("构建临时目录被重定向，请检查工程 Saved/OpenDeskBuildWork 的目录链接。")
        work.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="build-", dir=work) as tmp:
            archive = Path(tmp) / "archive"
            cmd, cwd, env, post, config = build_recipe(project, target, options, archive)
            for phase, step in pre_steps(project, target, config, cmd):
                self._detail(job, phase)
                run_build(step, cwd, env, job["cancel"], lambda line: self._log(job, line))
            before = self._stamp(job, project)
            self._detail(job, "正在构建 Editor。" if target["kind"] == "editor" else "正在编译、烘焙与打包。")
            run_build(cmd, cwd, env, job["cancel"], lambda line: self._log(job, line))
            if post:
                self._detail(job, "正在收集并校验 DS MapData。")
                run_build(post, Path(project["path"]).parent, env, job["cancel"], lambda line: self._log(job, line))
            self._detail(job, "正在核对产物与本次构建输入。")
            after = self._stamp(job, project) if before else None
            stamp = before if before == after else None
            if not stamp:
                self._log(job, "构建输入有变动或无法核对，版本标记为待确认。")
            built = dict(target, configuration=config)
            if project.get("p4Verified"):
                p4.assert_binding(project)
            if target["kind"] == "editor":
                engine = Path(project["engineRoot"])
                editor = engine / "Binaries/Win64/UnrealEditor.exe"
                name = project["buildTargets"]["editor"]
                if not project.get("targetRules", {}).get("Editor"):
                    proof = editor
                else:
                    filename = name + ("" if config == "Development" else "-Win64-" + config) + ".target"
                    proof = Path(project["path"]).parent / "Binaries/Win64" / filename
                if not editor.is_file() or not proof.is_file():
                    raise ValueError("UBT 已退出，但未找到对应配置的 Editor 或工程构建收据。")
                built.update(executable=str(editor), runnable=os.name == "nt")
                self._commit(job)
            else:
                candidates = catalog.list_targets(project, [str(archive)], include_defaults=False)
                candidates = [item for item in candidates if item["kind"] == target["kind"] and
                              item["platform"] == target["platform"] and item.get("configuration") in {config, "Unknown"} and
                              (item["platform"] != "Win64" or item["runnable"]) and
                              item.get("targetName") == (target.get("targetName") or project["buildTargets"][target["kind"]])]
                if len(candidates) != 1:
                    raise ValueError("UAT 已退出，但新归档中没有找到唯一匹配的包体与实际运行入口。")
                item = candidates[0]
                final = self.archive_root(project) / config / job["id"]
                if archive.resolve() != archive or final.resolve() != final:
                    raise ValueError("包体临时目录或发布目录被重定向，请检查工程 Saved 下的目录链接。")
                final.parent.mkdir(parents=True, exist_ok=True)
                root = final / Path(item["root"]).relative_to(archive)
                exe = final / Path(item["executable"]).relative_to(archive)
                self._commit(job)
                archive.rename(final)
                built = dict(item, root=str(root), executable=str(exe), configuration=config)
                proof = final
                self._log(job, "归档：" + str(final))
            with self.lock:
                job["builtExecutable"] = built["executable"]
            self.receipts.save(project, built, stamp, proof)
            return built
