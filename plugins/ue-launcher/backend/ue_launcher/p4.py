"""Read-only Perforce discovery. Never prompt for credentials or update the workspace."""

import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path


class P4Error(ValueError):
    pass


def _run(arguments, *, cwd=None, config="", timeout=8):
    binary = shutil.which("p4.exe" if os.name == "nt" else "p4")
    if not binary:
        raise P4Error("找不到 P4 命令行工具。可手动添加 .uproject。")
    try:
        return subprocess.run([binary, *arguments], cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                              env={**os.environ, "P4CONFIG": config} if config else None,
                              timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired as exc:
        raise P4Error("P4 查询超时，请检查网络和登录状态。") from exc
    except OSError as exc:
        raise P4Error("P4 启动失败，请检查命令行工具和工作目录。") from exc


def _setting(name, cwd, config=""):
    # 'p4 set -q NAME' prints just NAME=value, even when tagged output is enabled.
    run = _run(["set", "-q", name], cwd=cwd, config=config)
    if run.returncode:
        raise P4Error("无法读取本地 P4 配置，请在选定工作目录检查 P4 设置。")
    for line in run.stdout.decode("utf-8", errors="replace").splitlines():
        if line.startswith(name + "="):
            return line[len(name) + 1:]
    return ""


def _connection(cwd):
    config = ""
    if cwd:
        base = Path(cwd)
        if any((parent / ".p4config").is_file() for parent in (base, *base.parents)):
            config = _setting("P4CONFIG", cwd) or ".p4config"
    # Preserve the actual SSL/proxy/broker endpoint. info.serverAddress can name a different backend.
    port = _setting("P4PORT", cwd, config) or "perforce:1666"
    if port.lower().startswith("rsh:"):
        raise P4Error("此 P4 配置需启动外部命令，请使用普通 P4 服务连接或手动添加工程。")
    return config, ["-p", port]


def _query(arguments, *, cwd=None, options=(), config="", empty=False, timeout=8):
    run = _run(["-ztag", "-Mj", *options, *arguments], cwd=cwd, config=config, timeout=timeout)
    rows, empty_result = [], False
    try:
        for line in run.stdout.decode("utf-8-sig").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError()
            if int(row.get("severity", 0)) >= 2:
                if empty and int(row.get("generic", -1)) == 17:
                    empty_result = True  # EV_EMPTY: no matches/no files to sync.
                    continue
                raise P4Error(str(row.get("data", "P4 查询失败。")).strip()[:350])
            rows.append(row)
    except P4Error:
        raise
    except (TypeError, ValueError) as exc:
        raise P4Error("无法解析 P4 的 JSON 输出，请检查 P4 命令行版本。") from exc
    if run.returncode and not empty_result:
        raise P4Error("P4 查询失败，请确认服务器配置、网络及登录状态。")
    return rows


def _host_matches(expected, actual):
    if not expected:
        return True
    return expected.casefold() in {actual.casefold(), socket.gethostname().casefold()}


def discover_projects(directory: str = "") -> dict:
    warnings, projects = [], {}
    deadline = time.monotonic() + 45
    try:
        if not isinstance(directory, str) or (directory and (not Path(directory).is_absolute() or not Path(directory).is_dir())):
            raise P4Error("请选择已存在的本地工作区绝对目录。")
        origin = str(Path(directory).resolve()) if directory else None
        config, endpoint = _connection(origin)
        info = next(iter(_query(["info", "-s"], cwd=origin, options=endpoint, config=config)), {})
        user = info.get("userName")
        if not user:
            raise P4Error("未找到 P4 用户，请配置 P4USER 或手动添加工程。")
        connection = [*endpoint, "-u", user]
        source = {"cwd": origin, "options": connection, "config": config}
        clients = _query(["clients", "-u", user], empty=True, **source)
        current = info.get("clientName")
        if current and current != "*unknown*" and not any(c.get("client") == current for c in clients):
            spec = _query(["client", "-o", current], **source)
            if spec and spec[0].get("Update"):
                clients.append({"client": current, **spec[0]})
        for spec in clients:
            client = spec.get("client")
            if not client or not _host_matches(spec.get("Host"), info.get("clientHost", "")):
                continue
            remaining = deadline - time.monotonic()
            if remaining < 1:
                warnings.append("扫描达到时限，结果可能不完整。可以手动添加工程。")
                break
            # fstat's clientFile uses local syntax. -Rh selects synced files in the client view.
            try:
                cwd = origin
                root = spec.get("Root")
                if root and root.lower() != "null":
                    if Path(root).is_absolute() and Path(root).is_dir():
                        cwd = root
                    else:
                        details = next(iter(_query(["client", "-o", client], timeout=min(remaining, 8), **source)), {})
                        cwd = next((v for k, v in details.items() if k.startswith("AltRoots")
                                    and isinstance(v, str) and Path(v).is_absolute() and Path(v).is_dir()), None)
                        if not cwd:
                            continue
                records = _query(["fstat", "-Rh", "-T", "clientFile,depotFile",
                                  f"//{client}/....uproject"], options=[*connection, "-c", client], config=config,
                                 cwd=cwd, empty=True, timeout=min(remaining, 8))
            except P4Error as exc:
                warnings.append(f"{client}：{exc}")
                continue
            for record in records:
                local = Path(record.get("clientFile", ""))
                if not local.is_absolute() or local.suffix.lower() != ".uproject" or not local.is_file():
                    continue
                local = local.resolve()
                # Depot views can include engine sample/template projects or staged copies.
                relative = local.relative_to(cwd) if cwd and local.is_relative_to(cwd) else local
                if set(s.casefold() for s in relative.parts[:-1]) & {"engine", "saved", "intermediate", "templates", "featurepacks"}:
                    continue
                stream = spec.get("Stream", "")
                key = (os.path.normcase(str(local)), client)
                projects[key] = {"name": local.stem, "path": str(local), "client": client,
                                 "stream": stream, "depotFile": record.get("depotFile", "")}
    except P4Error as exc:
        warnings.append(str(exc))
    return {"projects": sorted(projects.values(), key=lambda p: (p["path"], p["client"])), "warnings": warnings}


def _filespec(path: Path) -> str:
    return str(path).replace("%", "%25").replace("@", "%40").replace("#", "%23").replace("*", "%2A")


def _binding(project: dict, config: str, endpoint: list[str]) -> tuple[str, str]:
    descriptor = Path(project["path"])
    if not descriptor.is_absolute() or not descriptor.is_file():
        raise P4Error("工程文件不存在。")
    cwd = str(descriptor.parent)
    # Full info resolves the configuration at the .uproject, including its current stream.
    info = next(iter(_query(["info"], cwd=cwd, config=config, options=endpoint)), {})
    effective = info.get("clientName", "")
    saved = project.get("client", "")
    candidates = [c for c in dict.fromkeys([effective, saved]) if c and c != "*unknown*"]
    for client in candidates:
        params = {"cwd": cwd, "options": [*endpoint, "-c", client], "config": config, "empty": True}
        try:
            mapped = _query(["fstat", "-Rh", "-T", "clientFile,haveRev", _filespec(descriptor)], **params)
        except P4Error:
            if client != candidates[-1]:
                continue  # A discovered client may differ from the machine-wide default.
            raise
        if not any(str(r.get("haveRev", "")).isdigit() and int(r["haveRev"]) > 0 and
                   Path(r.get("clientFile", "")).resolve() == descriptor.resolve() for r in mapped):
            continue
        if client == effective:
            return client, info.get("clientStream", "")
        spec = next(iter(_query(["client", "-o", client], **params)), {})
        if spec.get("Client") == client:
            return client, spec.get("Stream", "")
    return "", ""


def assert_binding(project: dict) -> None:
    """Fail closed for a job scheduled against a previously verified client and stream."""
    try:
        config, endpoint = _connection(str(Path(project["path"]).parent))
        client, stream = _binding(project, config, endpoint)
    except P4Error as exc:
        raise ValueError(f"无法重新确认任务的 P4 工作区，请刷新工程后重试。{exc}") from exc
    if not client or (client, stream) != (project.get("client"), project.get("stream", "")):
        raise ValueError("P4 工作区或分支已变化，或工程已不在 have-list 中。请刷新工程并重新选择。")


def p4_snapshot(project: dict) -> dict:
    descriptor = Path(project["path"])
    result = {"status": "工程未映射到当前 P4 工作区，或尚未同步。", "client": "", "stream": "", "verified": False}
    try:
        config, endpoint = _connection(str(descriptor.parent))
        client, stream = _binding(project, config, endpoint)
        if not client:
            return result
        result.update(client=client, stream=stream, verified=True)
        params = {"cwd": str(descriptor.parent), "options": [*endpoint, "-c", client], "config": config, "empty": True}
        scope = _filespec(descriptor.parent) + "/..."
        opened = _query(["opened", "-m", "1", scope], **params)
        # This exact preview is read-only. The P4 manual recommends -n -m 1 for status checks.
        preview = _query(["sync", "-n", "-m", "1", scope], **params)
        updates = any(r.get("depotFile") or r.get("action") for r in preview)
        if preview and not updates:
            return dict(result, status="P4 返回了未识别的预览结果，请在 P4V 核对工程目录。")
        status = "工程目录有可同步更新" if updates else "工程目录无待同步更新"
        if any(r.get("depotFile") for r in opened):
            status += "，有已打开的本地改动"
        return dict(result, status=status)
    except P4Error as exc:
        return dict(result, status=f"P4 状态未知：{exc}")


def p4_status(project: dict) -> str:
    return p4_snapshot(project)["status"]
