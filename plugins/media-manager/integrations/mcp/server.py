"""Start the Media Manager MCP stdio server against one explicit workspace."""
from __future__ import annotations

import argparse
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import re
import secrets
import sys
import time

APPLICATION = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APPLICATION / "apps/framework/backend"))
from work_catalog_yaml.layout import ensure_feature_backend_paths

ensure_feature_backend_paths(APPLICATION)
from media_manager_app.mcp_owner import WorkspaceToolClient
from work_catalog_yaml.desktop import SingleInstance, configure_desktop_workspace
from work_catalog_yaml.jp_tv.browse_settings import load_jp_tv_browse_settings


FIRST_WAIT = 10
POLL_WAIT = 8
TASK_TTL = 15 * 60
MAX_TASKS = 64

GET_TASK = {
    "name": "get_task", "title": "查询作品管理器任务", "access": "read",
    "description": "收到 pending 后用同一个 job_id 查询，completed.result 为原结果，failed.error 为错误。请勿重发保存。",
    "inputSchema": {
        "type": "object",
        "properties": {"job_id": {"type": "string", "minLength": 32, "maxLength": 32}},
        "required": ["job_id"], "additionalProperties": False,
    },
}


class WorkspaceAccess:
    """Prefer the running owner. Acquire the GUI mutex only for offline operations."""
    def __init__(self, workspace, session_factory, mutex_factory):
        self.workspace = workspace
        self.session_factory = session_factory
        self.mutex_factory = mutex_factory
        self.remote = None
        self.offline = None

    def call(self, name, arguments):
        if self.remote:
            try:
                return self.remote.call(name, arguments)
            except (OSError, EOFError) as exc:
                self.close()
                raise RuntimeError("工作区连接已中断。请先查询实际结果，再重新预览") from exc

        # The desktop owns this mutex through its final write; a busy legacy
        # installation without an agent endpoint must never be bypassed.
        mutex = self.mutex_factory()
        if not mutex.acquire():
            self.offline = None
            try:
                self.remote = WorkspaceToolClient(self.workspace)
            except (OSError, EOFError, ValueError, KeyError, TypeError) as exc:
                raise RuntimeError("作品管理器正被占用。请确认同一工作区的活动版本支持 MCP，或正常关闭后重试") from exc
            return self.call(name, arguments)
        try:
            settings = load_jp_tv_browse_settings()
            if self.offline is None or self.offline.settings.filesystem_root != settings.filesystem_root:
                self.offline = self.session_factory(settings)
            return self.offline.call(name, arguments)
        finally:
            mutex.release()

    def close(self):
        if self.remote:
            self.remote.close()
            self.remote = None
        self.offline = None


class ProtocolError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


@dataclass
class _Job:
    future: Future
    expires: float = float("inf")
    delivered: bool = False

    def finished(self, _future):
        self.expires = time.monotonic() + TASK_TTL


class StdioTasks:
    """One serialized tool session per stdio connection, including GUI ownership."""
    def __init__(self, access):
        self.access = access
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="media-manager-tool")
        self.jobs: dict[str, _Job] = {}

    def close(self):
        # EOF must not release the mutex or close the authenticated channel
        # underneath an accepted write.
        self.worker.shutdown(wait=True)
        self.access.close()

    @staticmethod
    def pending(job_id):
        return {"status": "pending", "job_id": job_id,
                "instructions": "请用 get_task 查询同一个 job_id。取得 completed 的 result 后再继续，请勿重发原操作。"}

    def call(self, name, arguments):
        now = time.monotonic()
        self.jobs = {key: job for key, job in self.jobs.items() if job.expires > now}
        if name == "get_task":
            return self.poll(arguments)
        for job_id, job in self.jobs.items():
            if not job.future.done():
                raise ValueError(f"上一任务还在执行，请先用 get_task 查询 {job_id}")
        if len(self.jobs) >= MAX_TASKS:
            delivered = next((key for key, job in self.jobs.items() if job.delivered), None)
            if delivered is None:
                raise ValueError("任务回执已满，请先用 get_task 查询已有任务")
            del self.jobs[delivered]
        future = self.worker.submit(self.access.call, name, arguments)
        if wait([future], FIRST_WAIT).done:
            return future.result()
        job_id = secrets.token_hex(16)
        job = self.jobs[job_id] = _Job(future)
        future.add_done_callback(job.finished)
        return self.pending(job_id)

    def poll(self, arguments):
        job_id = arguments.get("job_id")
        if set(arguments) != {"job_id"} or not isinstance(job_id, str) or not re.fullmatch("[0-9a-f]{32}", job_id):
            raise ValueError("请使用原任务回执中的 job_id")
        job = self.jobs.get(job_id)
        if job is None:
            raise ValueError("任务编号无效、回执已过期或连接已切换，请先复查作品和收集记录")
        if not wait([job.future], POLL_WAIT).done:
            return self.pending(job_id)
        job.delivered = True
        try:
            return {"job_id": job_id, "status": "completed", "result": job.future.result()}
        except (ValueError, KeyError, RuntimeError, OSError, EOFError) as exc:
            code, message = "TOOL_FAILED", str(exc)[:1024]
        except Exception as exc:
            logging.getLogger(__name__).error("MCP task failed (%s)", type(exc).__name__)
            code, message = "INTERNAL_ERROR", "任务执行出错，请核对作品和收集记录再决定下一步"
        return {"job_id": job_id, "status": "failed", "error": {"code": code, "message": message}}


class MCP:
    versions = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

    def __init__(self, descriptors, access):
        self.tools = [{
            "name": tool["name"], "description": tool["description"],
            "inputSchema": tool["inputSchema"], "annotations": {
                "title": tool["title"], "readOnlyHint": tool["access"] == "read",
                "openWorldHint": tool["name"] in ("preview_yande_sync", "apply_yande_sync", "preview_site_change"),
            },
        } for tool in descriptors]
        self.names = {tool["name"] for tool in self.tools}
        self.access = access
        self.initialized = False
        self.ready = False

    def dispatch(self, message):
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            raise ProtocolError(-32600, "Invalid Request")
        method = message["method"]
        params = message.get("params", {})
        if not isinstance(params, dict):
            raise ProtocolError(-32602, "Invalid params")
        if "id" not in message:
            if method == "notifications/initialized" and self.initialized:
                self.ready = True
            return None
        if type(message["id"]) not in (str, int):
            raise ProtocolError(-32600, "Invalid request id")
        if method == "ping":
            return {}
        if method == "initialize":
            version = params.get("protocolVersion")
            if self.initialized or not isinstance(version, str):
                raise ProtocolError(-32602, "Invalid initialization")
            self.initialized = True
            return {"protocolVersion": version if version in self.versions else self.versions[0],
                    "capabilities": {"tools": {}}, "serverInfo": {"name": "media-manager", "version": "1.0.0"}}
        if not self.ready:
            raise ProtocolError(-32002, "Server not initialized")
        if method == "tools/list":
            return {"tools": self.tools}
        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments", {})
            if not isinstance(name, str) or name not in self.names or not isinstance(arguments, dict):
                raise ProtocolError(-32602, "Unknown tool or invalid arguments")
            try:
                result = self.access.call(name, arguments)
            except (RuntimeError, ValueError, KeyError, OSError, EOFError) as exc:
                return {"isError": True, "content": [{"type": "text", "text": str(exc)[:1024]}]}
            return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, allow_nan=False)}]}
        raise ProtocolError(-32601, "Method not found")


def serve(protocol, reader, writer):
    while line := reader.readline(65537):
        request_id = None
        try:
            if len(line) > 65536:
                while line and not line.endswith(b"\n"):
                    line = reader.readline(65537)
                raise ProtocolError(-32600, "Request too large")
            try:
                msg = json.loads(line)
            except (ValueError, RecursionError) as exc:
                raise ProtocolError(-32700, "Parse error") from exc
            if isinstance(msg, dict) and type(msg.get("id")) in (int, str):
                request_id = msg["id"]
            try:
                result = protocol.dispatch(msg)
            except ProtocolError:
                if isinstance(msg, dict) and msg.get("jsonrpc") == "2.0" and "id" not in msg and isinstance(msg.get("method"), str):
                    continue
                raise
            except Exception as exc:
                logging.getLogger(__name__).error("MCP request failed (%s)", type(exc).__name__)
                raise ProtocolError(-32603, "Internal tool error; verify catalog state before retrying") from exc
            if result is None:
                continue
            reply = {"jsonrpc": "2.0", "id": request_id, "result": result}
        except ProtocolError as exc:
            reply = {"jsonrpc": "2.0", "id": request_id, "error": {"code": exc.code, "message": str(exc)}}
        writer.write(json.dumps(reply, ensure_ascii=False, allow_nan=False).encode() + b"\n")
        writer.flush()


def main(mutex_factory=SingleInstance):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path)
    workspace = parser.parse_args().workspace
    if os.name != "nt":
        parser.error("本地 MCP 需要 Windows 作品管理器实例锁")
    if workspace is None:
        configured = os.environ.get("MEDIA_MANAGER_WORKSPACE_ROOT")
        if configured is None:
            profile = APPLICATION.parents[1] / "run/full-runtime/modules/nimda-workspace/data/settings.json"
            try:
                configured = json.loads(profile.read_bytes())["workspace"]
            except (OSError, ValueError, KeyError, TypeError):
                parser.error("请选择完整版的作品工作区，或显式设置 MEDIA_MANAGER_WORKSPACE_ROOT")
        if not isinstance(configured, str) or not configured.strip():
            parser.error("作品管理器尚未选择工作区，请指定 --workspace")
        workspace = Path(configured)
    if not workspace.is_absolute() or not all((workspace / name).is_dir() for name in ("config", "data")):
        parser.error("--workspace 必须是含 config 和 data 的工作区绝对路径")
    workspace = workspace.resolve(strict=True)
    configure_desktop_workspace(APPLICATION, workspace)
    from media_manager_app.ai_tools import ToolSession, tool_descriptors

    access = StdioTasks(WorkspaceAccess(workspace, ToolSession, mutex_factory))
    try:
        serve(MCP([*tool_descriptors(), GET_TASK], access), sys.stdin.buffer, sys.stdout.buffer)
    finally:
        access.close()


if __name__ == "__main__":
    main()
