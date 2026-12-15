"""Process ownership, `t3 serve` supervision, source-repo builds (`vp`), official CLI installer, and safe drain."""
from __future__ import annotations

from collections import deque
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from typing import Callable
import urllib.error
import urllib.request
import zipfile

from .config import T3Config, validate_external_url
from .probe import ProbeResult, T3Entry, extra_provider_bin_dirs, is_t3_source_repo, probe_environment
from .proxy import ReverseProxyServer

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
URL_RE = re.compile(r"https?://(?:127\.0\.0\.1|localhost):(\d+)(/[^\s\"'<>]*)?", re.IGNORECASE)
TOKEN_PARAM_RE = re.compile(r"([?#&]token=)([^\s&#\"'<>]+)", re.IGNORECASE)
TOKEN_LINE_RE = re.compile(r"^\s*Token:\s*([^\s]+)\s*$", re.IGNORECASE)
SECRET_REDACT_RE = re.compile(
    r"(?i)((?:token|credential)=|authorization:\s*bearer\s+|sk-[a-z0-9_-]{8,}|t3_session[a-z0-9_-]*=)([^\s;&\"'<>#]+)"
)
APP_LINK_RE = re.compile(r"(t3code://pair\S+)", re.IGNORECASE)
QR_BLOCK_CHARS = frozenset(" █▀▄\t")

MAX_LOGS = 400
GITHUB_REPO = "pingdotgg/t3code"
MAX_RELEASE_ARCHIVE_BYTES = 256 * 1024 * 1024
MAX_SUMS_BYTES = 1024 * 1024


def redact_log_line(line: str) -> str:
    """Strip ANSI escape codes, drop terminal QR art, and redact tokens/cookies/API keys."""
    cleaned = ANSI_RE.sub("", line).rstrip("\r\n")
    stripped = cleaned.strip()
    if not stripped:
        return ""
    if len(stripped) >= 8 and set(cleaned) <= QR_BLOCK_CHARS and any(ch in cleaned for ch in "█▀▄"):
        return ""
    if TOKEN_LINE_RE.match(cleaned):
        return "Token: ***"
    cleaned = TOKEN_PARAM_RE.sub(r"\1***", cleaned)
    cleaned = APP_LINK_RE.sub("t3code://pair?***", cleaned)
    cleaned = SECRET_REDACT_RE.sub(lambda m: f"{m.group(1)}***", cleaned)
    if len(cleaned) > 1000:
        cleaned = cleaned[:1000] + "…"
    return cleaned


def extract_t3_startup_info(line: str) -> tuple[int | None, str]:
    """Parse T3 Code `t3 serve` / `dev-runner` stdout/stderr lines for (port, pairing_token)."""
    clean_line = ANSI_RE.sub("", line).strip()
    if not clean_line:
        return (None, "")

    token_line = TOKEN_LINE_RE.match(clean_line)
    if token_line:
        return (None, token_line.group(1))

    match = URL_RE.search(clean_line)
    if not match:
        return (None, "")
    port = int(match.group(1))
    if not (1 <= port <= 65535):
        return (None, "")
    suffix = match.group(2) or ""
    token = ""
    token_match = TOKEN_PARAM_RE.search(suffix)
    if token_match:
        token = token_match.group(2)
    return (port, token)


def _pick_free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _tcp_port_open(port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def _detect_windows_arch() -> str:
    raw = os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE") or platform.machine()
    upper = raw.upper()
    if upper in ("AMD64", "X86_64"):
        return "x64"
    if upper in ("ARM64", "AARCH64"):
        return "arm64"
    raise RuntimeError(f"UNSUPPORTED_ARCH: 不支持的 Windows 架构：{raw}")


def _resolve_shared_proxy_url() -> str | None:
    """Optionally reuse MokuDesk shared manual proxy URL for GitHub Release downloads."""
    ai_dir = os.environ.get("OPENDESK_AI_CONFIG_DIR", "").strip()
    if not ai_dir:
        return None
    settings_path = Path(ai_dir) / "settings.json"
    if not settings_path.is_file():
        return None
    try:
        raw = json.loads(settings_path.read_text(encoding="utf-8"))
        proxy = raw.get("proxy") if isinstance(raw, dict) else None
        if isinstance(proxy, dict) and proxy.get("mode") == "manual":
            url = proxy.get("url")
            if isinstance(url, str) and url.startswith(("http://", "https://")):
                return url
    except (OSError, json.JSONDecodeError):
        pass
    return None


def _build_https_opener() -> urllib.request.OpenerDirector:
    manual_proxy = _resolve_shared_proxy_url()
    if manual_proxy:
        return urllib.request.build_opener(urllib.request.ProxyHandler({"https": manual_proxy, "http": manual_proxy}))
    return urllib.request.build_opener()


def _safe_extract_zip(archive_path: Path, target_dir: Path) -> None:
    """Extract a ZIP archive strictly preventing Zip Slip path traversal and symlinks."""
    root = target_dir.resolve()
    with zipfile.ZipFile(archive_path, "r") as zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if not name or name.startswith("/") or ":" in name:
                raise RuntimeError(f"ARCHIVE_UNSAFE: 压缩包包含非法路径：{info.filename}")
            if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                raise RuntimeError(f"ARCHIVE_UNSAFE: 压缩包不允许包含符号链接：{info.filename}")
            pure = PurePosixPath(name)
            if any(part in ("..", "") for part in pure.parts):
                raise RuntimeError(f"ARCHIVE_UNSAFE: 压缩包包含路径穿越：{info.filename}")
            dest = (root / Path(*pure.parts)).resolve()
            try:
                dest.relative_to(root)
            except ValueError as error:
                raise RuntimeError(f"ARCHIVE_UNSAFE: 解压目标越界：{info.filename}") from error
            if info.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, dest.open("wb") as dst:
                    shutil.copyfileobj(src, dst, length=65536)


def merge_isolated_mcp_settings(t3_home: Path, mcp_url: str) -> tuple[bool, str]:
    """Non-destructively register MokuDesk's local MCP bridge inside isolated <t3_home>/userdata/settings.json.

    Bearer token is referenced strictly via `${OPENDESK_MCP_TOKEN}` so no live secret is ever written to disk.
    Never overwrites corrupted user settings JSON.
    """
    userdata = (t3_home / "userdata").resolve()
    userdata.mkdir(parents=True, exist_ok=True)
    settings_path = userdata / "settings.json"

    existing: dict = {}
    if settings_path.exists():
        try:
            loaded = json.loads(settings_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            return (False, f"跳过自动注入 MCP：现有 settings.json 无法解析（已保留原文件）：{error}")
        if not isinstance(loaded, dict):
            return (False, "跳过自动注入 MCP：现有 settings.json 根节点不是对象（已保留原文件）。")
        existing = loaded

    mcp_servers = existing.get("mcpServers")
    if mcp_servers is None:
        mcp_servers = {}
    elif not isinstance(mcp_servers, dict):
        return (False, "跳过自动注入 MCP：现有 settings.json 的 mcpServers 不是对象（已保留原文件）。")

    updated_servers = dict(mcp_servers)
    updated_servers["opendesk"] = {
        "url": mcp_url,
        "headers": {
            "Authorization": "Bearer ${OPENDESK_MCP_TOKEN}",
        },
    }
    updated = dict(existing)
    updated["mcpServers"] = updated_servers

    payload = json.dumps(updated, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".settings-", suffix=".tmp", dir=str(userdata))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, settings_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return (True, str(settings_path))


class _WindowsJob:
    """Owns a spawned child process tree via a Windows Job Object (KILL_ON_JOB_CLOSE)."""

    def __init__(self) -> None:
        self._handle: int | None = None
        if os.name != "nt":
            return
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            return
        self._handle = int(handle)
        self._configure_kill_on_close(kernel32)

    def _configure_kill_on_close(self, kernel32) -> None:
        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
        ]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.SetInformationJobObject(
            wintypes.HANDLE(self._handle),
            9,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )

    def assign(self, pid: int) -> None:
        if os.name != "nt" or not self._handle:
            return
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        proc = kernel32.OpenProcess(0x0100 | 0x0001, False, pid)
        if not proc:
            return
        try:
            kernel32.AssignProcessToJobObject(wintypes.HANDLE(self._handle), proc)
        finally:
            kernel32.CloseHandle(proc)

    def terminate_and_close(self) -> None:
        if os.name != "nt" or not self._handle:
            return
        handle = self._handle
        self._handle = None
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.TerminateJobObject.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        try:
            kernel32.TerminateJobObject(wintypes.HANDLE(handle), 1)
        finally:
            kernel32.CloseHandle(wintypes.HANDLE(handle))

    def close(self) -> None:
        if os.name != "nt" or not self._handle:
            return
        handle = self._handle
        self._handle = None
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle(wintypes.HANDLE(handle))


class T3Supervisor:
    """Supervises either a managed `t3 serve` / source-dev child process or a non-owned external connection."""

    def __init__(
        self,
        data_dir: Path,
        proxy: ReverseProxyServer,
        mcp_info_provider: Callable[[], tuple[str, str]] | None = None,
    ):
        self.data_dir = Path(data_dir)
        self.proxy = proxy
        self._mcp_info_provider = mcp_info_provider
        self._lock = threading.RLock()
        self._logs: deque[dict] = deque(maxlen=MAX_LOGS)
        self._state = "idle"  # idle | starting | running | stopping | error | exited
        self._error: str | None = None
        self._mode = "managed"  # managed | external
        self._process: subprocess.Popen | None = None
        self._job: _WindowsJob | None = None
        self._upstream_port: int | None = None
        self._effective_t3_home: str = ""
        self._effective_workspace: str = ""
        self._active_entry: T3Entry | None = None
        self._started_at: float | None = None
        self._run_generation = 0
        self._shutting_down = False
        self._stop_thread: threading.Thread | None = None
        self._launch_kind = ""  # "" | "executable" | "node-script" | "source-dev" | "external"

        # Explicit, user-initiated official CLI download/install state
        self._install_state = "idle"  # idle | running | succeeded | failed | cancelled
        self._install_error: str | None = None
        self._install_progress: str = ""
        self._install_cancel_event = threading.Event()
        self._install_thread: threading.Thread | None = None

        # Explicit, user-initiated local source-repo workspace task (`vp install` / `vp run --filter t3 build`)
        self._source_task_kind = ""  # "" | "install" | "build"
        self._source_task_state = "idle"  # idle | running | succeeded | failed | cancelled
        self._source_task_error: str | None = None
        self._source_task_proc: subprocess.Popen | None = None
        self._source_task_job: _WindowsJob | None = None
        self._source_task_cancelled = False

    def append_log(self, stream: str, line: str) -> None:
        safe = redact_log_line(line)
        if not safe:
            return
        with self._lock:
            self._logs.append({
                "ts": int(time.time() * 1000),
                "stream": stream,
                "line": safe,
            })

    def get_logs(self, limit: int = 200) -> list[dict]:
        bounded = max(1, min(limit, MAX_LOGS))
        with self._lock:
            items = list(self._logs)
        return items[-bounded:]

    def snapshot(self) -> dict:
        with self._lock:
            pid = self._process.pid if self._process and self._process.poll() is None else None
            return {
                "state": self._state,
                "mode": self._mode,
                "error": self._error,
                "pid": pid,
                "upstreamPort": self._upstream_port,
                "proxyUrl": f"{self.proxy.origin}/" if self.proxy.origin else "",
                "effectiveT3Home": self._effective_t3_home,
                "effectiveWorkspace": self._effective_workspace,
                "startedAt": int(self._started_at * 1000) if self._started_at else None,
                "launchKind": self._launch_kind,
                "install": {
                    "state": self._install_state,
                    "error": self._install_error,
                    "progress": self._install_progress,
                },
                "sourceTask": {
                    "kind": self._source_task_kind,
                    "state": self._source_task_state,
                    "error": self._source_task_error,
                },
            }

    def start(self, config: T3Config, probe: ProbeResult | None = None) -> dict:
        with self._lock:
            if self._shutting_down:
                raise RuntimeError("SHUTTING_DOWN: 模块正在关闭，不能启动新实例。")
            if self._state in ("starting", "running"):
                return self.snapshot()
            if self._state == "stopping":
                raise RuntimeError("STOPPING: 上一实例仍在退出，请稍后再试。")

            self._run_generation += 1
            generation = self._run_generation
            self._error = None
            self._mode = config.launchMode

            if config.launchMode == "external":
                self._launch_kind = "external"
                return self._connect_external_locked(config)

            checked = probe or probe_environment(
                self.data_dir,
                t3_source=config.t3Source,
                custom_t3_path=config.customT3Path,
                node_path=config.nodePath,
                source_launch_mode=config.sourceLaunchMode,
            )
            if not checked.t3.available:
                self._state = "error"
                self._error = checked.t3.error or "未找到可用的 T3 Code 入口。"
                self.proxy.clear_upstream(self._error)
                raise RuntimeError(f"T3_UNAVAILABLE: {self._error}")

            if (
                checked.t3.kind == "source-dev"
                and self._source_task_proc is not None
                and self._source_task_proc.poll() is None
            ):
                raise RuntimeError("SOURCE_TASK_BUSY: 源码仓正在安装依赖或构建产物，请等待完成后再启动热开发模式。")

            return self._spawn_managed_locked(config, checked, generation)

    def _connect_external_locked(self, config: T3Config) -> dict:
        _origin, port, token = validate_external_url(config.externalUrl)
        self._state = "starting"
        self._upstream_port = port
        self._effective_t3_home = ""
        self._effective_workspace = ""
        self._active_entry = None
        self.proxy.set_status_message(f"正在连接外部 T3 Code (127.0.0.1:{port})…")
        self.append_log("system", f"正在连接外部 T3 Code 实例 127.0.0.1:{port}（外部进程生命周期不受 MokuDesk 控制）")

        if not _tcp_port_open(port, timeout=1.5):
            self._state = "error"
            self._error = f"无法连接到本机 127.0.0.1:{port}，请确认外部 t3 serve 或 T3 Code 桌面端已启动。"
            self.proxy.clear_upstream(self._error)
            raise RuntimeError(f"EXTERNAL_UNREACHABLE: {self._error}")

        cookies: dict[str, str] = {}
        if token:
            try:
                cookies, authenticated = self.proxy.exchange_pairing_token(port, token, timeout=8.0)
                if cookies:
                    self.append_log("system", "已在服务端完成外部 T3 Code 配对令牌换票。")
                elif authenticated:
                    self.append_log("system", "外部 T3 Code 返回已认证状态（未附带额外 Cookie）。")
                else:
                    self._state = "error"
                    self._error = "外部 T3 Code 配对令牌无效或已过期，请在外部终端执行 `t3 pair` 获取新配对链接。"
                    self.proxy.clear_upstream(self._error)
                    raise RuntimeError(f"EXTERNAL_AUTH_FAILED: {self._error}")
            except RuntimeError:
                raise
            except Exception as error:
                self._state = "error"
                self._error = f"连接外部 T3 Code 换取会话失败：{error}"
                self.proxy.clear_upstream(self._error)
                raise RuntimeError(f"EXTERNAL_AUTH_FAILED: {self._error}") from error
        else:
            self.append_log("system", "未在外部地址中提供配对令牌；如服务开启配对鉴权，可在页面内完成配对。")

        self.proxy.set_upstream(port, pairing_token=token, cookies=cookies)
        self._state = "running"
        self._started_at = time.time()
        return self.snapshot()

    def _build_launch_command(
        self,
        entry: T3Entry,
        port: int,
        base_dir: Path,
    ) -> tuple[list[str], Path | None, float]:
        """Return (argv, override_cwd, startup_timeout_seconds)."""
        if entry.kind == "source-dev":
            repo_root = Path(entry.script).resolve()
            cmd = [
                entry.executable,
                "run",
                "dev",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--home-dir",
                str(base_dir),
            ]
            return (cmd, repo_root, 180.0)

        serve_args = [
            "serve",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--base-dir",
            str(base_dir),
        ]
        if entry.kind == "node-script":
            return ([entry.executable, entry.script, *serve_args], None, 90.0)
        return ([entry.executable, *serve_args], None, 90.0)

    def _build_child_env(
        self,
        *,
        t3_home: Path | None = None,
        node_path: str = "",
        vp_path: str = "",
        extra_path_dirs: list[str] | None = None,
        mcp_token: str = "",
    ) -> dict[str, str]:
        env = os.environ.copy()
        path_parts = [p for p in env.get("PATH", "").split(os.pathsep) if p]
        norm = lambda s: os.path.normcase(os.path.normpath(s))
        for tool_path in (vp_path, node_path):
            if tool_path:
                tool_dir = str(Path(tool_path).parent.resolve())
                tool_key = norm(tool_dir)
                path_parts = [tool_dir, *(p for p in path_parts if norm(p) != tool_key)]
        # Append (never prepend) extra desktop-bundled CLI dirs (e.g. OpenAI Codex desktop app)
        # so any native tool already on user PATH always keeps priority.
        for extra_dir in extra_path_dirs or ():
            extra_str = str(Path(extra_dir).resolve())
            extra_key = norm(extra_str)
            if not any(norm(p) == extra_key for p in path_parts):
                path_parts.append(extra_str)
        if path_parts:
            env["PATH"] = os.pathsep.join(path_parts)
        if t3_home is not None:
            env["T3CODE_HOME"] = str(t3_home)
        env["T3CODE_NO_BROWSER"] = "1"
        env.setdefault("BROWSER", "none")
        if mcp_token:
            env["OPENDESK_MCP_TOKEN"] = mcp_token
        return env

    def _spawn_managed_locked(self, config: T3Config, probe: ProbeResult, generation: int) -> dict:
        entry = probe.t3
        port = _pick_free_loopback_port()

        if config.homeMode == "isolated":
            t3_home = (self.data_dir / "t3-home").resolve()
        elif config.homeMode == "custom":
            t3_home = Path(config.customHomeDir).resolve()
        else:
            t3_home = (Path.home() / ".t3").resolve()
        t3_home.mkdir(parents=True, exist_ok=True)

        if config.workspaceDir:
            workspace = Path(config.workspaceDir).resolve()
            if not workspace.is_dir():
                self._state = "error"
                self._error = f"指定的工作目录不存在：{workspace}"
                self.proxy.clear_upstream(self._error)
                raise RuntimeError(f"INVALID_WORKSPACE: {self._error}")
        else:
            workspace = (self.data_dir / "workspace").resolve()
            workspace.mkdir(parents=True, exist_ok=True)

        mcp_token = ""
        if config.homeMode == "isolated" and self._mcp_info_provider is not None:
            mcp_url, token_value = self._mcp_info_provider()
            if mcp_url and token_value:
                ok, detail = merge_isolated_mcp_settings(t3_home, mcp_url)
                if ok:
                    mcp_token = token_value
                    self.append_log("system", "已向隔离 T3CODE_HOME 自动注入 MokuDesk 跨页签 MCP 桥接（令牌仅通过环境变量传递）。")
                else:
                    self.append_log("system", detail)

        extra_providers = extra_provider_bin_dirs(probe.providers)
        if extra_providers:
            summary = ", ".join(f"{pid} ({folder})" for pid, folder in extra_providers)
            self.append_log("system", f"已自动将本机发现的非 PATH Agent 目录追加到 T3 Code 运行环境：{summary}")

        env = self._build_child_env(
            t3_home=t3_home,
            node_path=probe.node.path if probe.node.available else "",
            vp_path=probe.vp.executable if probe.vp.available else "",
            extra_path_dirs=[folder for _, folder in extra_providers],
            mcp_token=mcp_token,
        )
        cmd, override_cwd, startup_timeout = self._build_launch_command(entry, port, t3_home)
        spawn_cwd = override_cwd or workspace
        self._launch_kind = entry.kind
        self._active_entry = entry
        mode_note = "源码热开发 vp run dev" if entry.kind == "source-dev" else f"port={port}"
        self.append_log("system", f"正在启动托管 T3 Code（{mode_note}, base-dir={t3_home}）")

        job = _WindowsJob()
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(spawn_cwd),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
            )
            job.assign(proc.pid)
        except OSError as error:
            job.close()
            self._state = "error"
            self._error = f"无法拉起 T3 Code 进程：{error}"
            self.proxy.clear_upstream(self._error)
            raise RuntimeError(f"SPAWN_FAILED: {self._error}") from error

        self._process = proc
        self._job = job
        self._upstream_port = port
        self._effective_t3_home = str(t3_home)
        self._effective_workspace = str(spawn_cwd)
        self._state = "starting"
        self._started_at = time.time()
        if entry.kind == "source-dev":
            self.proxy.set_status_message("正在启动 T3 Code 源码热开发模式（Vite + Server），首次启动可能需要 15–60 秒…")
        else:
            self.proxy.set_status_message("正在启动 T3 Code 本地服务，首次冷启动可能需要 5–20 秒…")

        threading.Thread(
            target=self._watch_stream,
            args=(proc, proc.stdout, "stdout", generation, port),
            name=f"t3-stdout-{generation}",
            daemon=True,
        ).start()
        threading.Thread(
            target=self._watch_stream,
            args=(proc, proc.stderr, "stderr", generation, port),
            name=f"t3-stderr-{generation}",
            daemon=True,
        ).start()
        threading.Thread(
            target=self._watch_lifecycle,
            args=(proc, generation, port, startup_timeout),
            name=f"t3-watch-{generation}",
            daemon=True,
        ).start()
        return self.snapshot()

    def _watch_stream(
        self,
        proc: subprocess.Popen,
        pipe,
        stream_name: str,
        generation: int,
        expected_port: int,
    ) -> None:
        if pipe is None:
            return
        try:
            for raw_line in pipe:
                self.append_log(stream_name, raw_line)
                parsed_port, token = extract_t3_startup_info(raw_line)
                if token:
                    target_port = parsed_port or expected_port
                    self._on_upstream_announced(generation, target_port, token)
        except Exception:
            pass
        finally:
            try:
                pipe.close()
            except OSError:
                pass

    def _fallback_issue_cli_session_cookie(self, entry: T3Entry | None, base_dir: str) -> dict[str, str]:
        """Fallback for nightly builds where browser-session omits Set-Cookie."""
        if entry is None or not base_dir or entry.kind == "source-dev":
            return {}
        cmd = (
            [entry.executable, entry.script, "auth", "session", "issue", "--base-dir", base_dir, "--ttl", "24h", "--label", "mokudesk", "--token-only"]
            if entry.kind == "node-script"
            else [entry.executable, "auth", "session", "issue", "--base-dir", base_dir, "--ttl", "24h", "--label", "mokudesk", "--token-only"]
        )
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8.0,
                creationflags=CREATE_NO_WINDOW,
            )
            if proc.returncode == 0:
                token = proc.stdout.strip().splitlines()[-1].strip() if proc.stdout.strip() else ""
                if token and not any(ch.isspace() for ch in token):
                    return {"t3_session": token}
        except (OSError, subprocess.SubprocessError):
            pass
        return {}

    def _on_upstream_announced(self, generation: int, port: int, pairing_token: str) -> None:
        with self._lock:
            if generation != self._run_generation or self._state not in ("starting", "running"):
                return
            allow_dynamic_port = self._launch_kind == "source-dev"
            if not allow_dynamic_port and self._upstream_port != port:
                return
            if self._state == "running" and self.proxy.current_cookies():
                return
            entry = self._active_entry
            base_dir = self._effective_t3_home

        cookies: dict[str, str] = {}
        authenticated = False
        if pairing_token:
            for _attempt in range(6):
                try:
                    cookies, authenticated = self.proxy.exchange_pairing_token(port, pairing_token, timeout=5.0)
                    if cookies or authenticated:
                        break
                except Exception:
                    pass
                time.sleep(0.3)

        if authenticated and not cookies:
            fallback = self._fallback_issue_cli_session_cookie(entry, base_dir)
            if fallback and self.proxy.check_session_authenticated(port, fallback):
                cookies = fallback

        with self._lock:
            if generation != self._run_generation or self._state not in ("starting", "running"):
                return
            if not allow_dynamic_port and self._upstream_port != port:
                return
            if pairing_token and not cookies and not authenticated:
                self._error = "未能换取 T3 Code 登录会话，请重启 T3 Code 后查看启动日志。"
                self.append_log("system", self._error)
                return
            self._upstream_port = port
            self.proxy.set_upstream(port, pairing_token=pairing_token, cookies=cookies)
            self._state = "running"
            self._error = None
            if cookies:
                self.append_log("system", f"T3 Code 已就绪（port={port}，已在服务端完成会话鉴权）。")
            else:
                self.append_log("system", f"T3 Code 已就绪（port={port}）。")

    def _watch_lifecycle(
        self,
        proc: subprocess.Popen,
        generation: int,
        expected_port: int,
        startup_timeout: float = 90.0,
    ) -> None:
        deadline = time.monotonic() + startup_timeout
        fallback_ready_after = time.monotonic() + (10.0 if startup_timeout > 90.0 else 5.0)
        waiting_logged = False
        while True:
            rc = proc.poll()
            if rc is not None:
                with self._lock:
                    if generation == self._run_generation:
                        was_stopping = self._state == "stopping" or self._shutting_down
                        self._cleanup_job_locked()
                        self._process = None
                        self.proxy.clear_upstream("T3 Code 进程已退出。")
                        if was_stopping:
                            self._state = "idle"
                            self._error = None
                            self.append_log("system", f"T3 Code 已停止（退出码 {rc}）。")
                        else:
                            self._state = "exited" if rc == 0 else "error"
                            self._error = None if rc == 0 else f"T3 Code 异常退出（退出码 {rc}），请查看下方日志。"
                            self.append_log("system", f"T3 Code 进程退出（退出码 {rc}）。")
                return

            with self._lock:
                still_starting = generation == self._run_generation and self._state == "starting"
            if still_starting:
                now = time.monotonic()
                if now >= fallback_ready_after and _tcp_port_open(expected_port, timeout=0.2):
                    anonymous_ok = self.proxy.check_session_authenticated(expected_port)
                    with self._lock:
                        if generation == self._run_generation and self._state == "starting":
                            if anonymous_ok:
                                self._upstream_port = expected_port
                                self.proxy.set_upstream(expected_port, pairing_token="", cookies={})
                                self._state = "running"
                                self._error = None
                                self.append_log("system", f"T3 Code 已就绪（port={expected_port}）。")
                            elif not waiting_logged:
                                waiting_logged = True
                                msg = f"检测到 127.0.0.1:{expected_port} 已监听，正在等待配对令牌及会话鉴权。"
                                self.proxy.set_status_message(msg)
                                self.append_log("system", msg)
                if now >= deadline:
                    with self._lock:
                        if generation == self._run_generation and self._state == "starting":
                            secs = int(startup_timeout)
                            self.append_log("system", f"等待 T3 Code 启动或会话鉴权超时（{secs} 秒），正在回收进程。")
                            self.stop(wait=False)
                            self._state = "error"
                            self._error = f"T3 Code 启动或会话鉴权超过 {secs} 秒未就绪，请检查日志或配置。"
                    return
            time.sleep(0.25)

    def _cleanup_job_locked(self) -> None:
        if self._job is not None:
            self._job.close()
            self._job = None

    def stop(self, *, wait: bool = True) -> dict:
        with self._lock:
            if self._mode == "external":
                self.proxy.clear_upstream("已断开外部 T3 Code 连接（外部进程保持运行）。")
                self._state = "idle"
                self._error = None
                self._upstream_port = None
                self.append_log("system", "已断开与外部 T3 Code 实例的代理连接。")
                return self.snapshot()

            proc = self._process
            if proc is None or proc.poll() is not None:
                self._cleanup_job_locked()
                self._process = None
                self.proxy.clear_upstream("T3 Code 已停止。")
                self._state = "idle"
                return self.snapshot()

            self._state = "stopping"
            self.proxy.clear_upstream("正在停止 T3 Code…")
            if self._stop_thread is None or not self._stop_thread.is_alive():
                job = self._job
                self._stop_thread = threading.Thread(
                    target=self._stop_process_tree,
                    args=(proc, job),
                    name="t3-stop",
                    daemon=True,
                )
                self._stop_thread.start()
            stopper = self._stop_thread

        if wait and stopper is not None:
            stopper.join(timeout=10.0)
        return self.snapshot()

    def _stop_process_tree(self, proc: subprocess.Popen, job: _WindowsJob | None) -> None:
        try:
            if proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
                deadline = time.monotonic() + 4.0
                while proc.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.1)
            if proc.poll() is None:
                if job is not None:
                    job.terminate_and_close()
                try:
                    proc.kill()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=3.0)
                except subprocess.SubprocessError:
                    pass
            elif job is not None:
                job.terminate_and_close()
        finally:
            with self._lock:
                if self._process is proc:
                    self._process = None
                if self._job is job:
                    self._job = None
                if self._state == "stopping":
                    self._state = "idle"

    def start_source_task(
        self,
        config: T3Config,
        kind: str,
        *,
        on_succeeded: Callable[[], None] | None = None,
    ) -> dict:
        """Run a strictly allowlisted source-repo task (`install` or `build`) inside a validated T3 Code checkout."""
        if kind not in ("install", "build"):
            raise RuntimeError("INVALID_SOURCE_TASK: 仅支持 install 或 build 任务。")
        with self._lock:
            if self._shutting_down:
                raise RuntimeError("SHUTTING_DOWN: 模块正在关闭。")
            if self._source_task_state == "running":
                return self.snapshot()
            if config.t3Source != "custom" or not config.customT3Path:
                raise RuntimeError("SOURCE_REPO_UNSET: 请先在配置中选择「本地源码仓 / 自定义入口」并填写 T3 Code 仓库根目录。")
            repo_dir = Path(config.customT3Path).resolve()
            if not is_t3_source_repo(repo_dir):
                raise RuntimeError(
                    "INVALID_SOURCE_REPO: 指定目录不是有效的 T3 Code 源码仓（缺少 pnpm-workspace.yaml、apps/server/package.json 或 apps/web/package.json）。"
                )
            if kind == "build" and self._launch_kind == "source-dev" and self._state in ("starting", "running"):
                raise RuntimeError("DEV_WATCHER_ACTIVE: 源码热开发模式正在运行，请先停止再执行全量构建。")

            probe = probe_environment(
                self.data_dir,
                t3_source="custom",
                custom_t3_path=str(repo_dir),
                node_path=config.nodePath,
                source_launch_mode=config.sourceLaunchMode,
            )
            if not probe.vp.available:
                raise RuntimeError(f"VP_MISSING: {probe.vp.error or '未检测到 Vite+ (vp)。'}")

            cmd = (
                [probe.vp.executable, "install"]
                if kind == "install"
                else [probe.vp.executable, "run", "--filter", "t3", "build"]
            )
            env = self._build_child_env(
                node_path=probe.node.path if probe.node.available else "",
                vp_path=probe.vp.executable,
            )

            self._source_task_kind = kind
            self._source_task_state = "running"
            self._source_task_error = None
            self._source_task_cancelled = False
            label = "安装源码仓依赖（vp install）" if kind == "install" else "构建前端与服务端产物（vp run --filter t3 build）"
            self.append_log("system", f"开始{label}：{repo_dir}")

            threading.Thread(
                target=self._run_source_task,
                args=(kind, cmd, repo_dir, env, on_succeeded),
                name=f"t3-source-{kind}",
                daemon=True,
            ).start()
            return self.snapshot()

    def _run_source_task(
        self,
        kind: str,
        cmd: list[str],
        repo_dir: Path,
        env: dict[str, str],
        on_succeeded: Callable[[], None] | None,
    ) -> None:
        job = _WindowsJob()
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(repo_dir),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
            )
            job.assign(proc.pid)
            with self._lock:
                self._source_task_proc = proc
                self._source_task_job = job

            if proc.stdout is not None:
                for line in proc.stdout:
                    self.append_log("source", line)
                proc.stdout.close()
            rc = proc.wait()
            should_callback = False
            with self._lock:
                cancelled = self._source_task_cancelled
                self._source_task_proc = None
                self._source_task_job = None
                if cancelled:
                    self._source_task_state = "cancelled"
                    self._source_task_error = "源码任务已取消。"
                    self.append_log("system", f"用户已取消源码仓 {kind} 任务。")
                elif rc == 0:
                    self._source_task_state = "succeeded"
                    self._source_task_error = None
                    self.append_log("system", f"源码仓 {kind} 任务已完成。")
                    should_callback = True
                else:
                    self._source_task_state = "failed"
                    self._source_task_error = f"源码仓 {kind} 失败（退出码 {rc}），请查看日志。"
                    self.append_log("system", self._source_task_error)
            if should_callback and on_succeeded is not None:
                try:
                    on_succeeded()
                except Exception as cb_err:
                    self.append_log("system", f"构建完成后自动重启失败：{cb_err}")
        except Exception as error:
            with self._lock:
                self._source_task_proc = None
                self._source_task_job = None
                self._source_task_state = "failed"
                self._source_task_error = f"源码仓任务发生错误：{error}"
                self.append_log("system", self._source_task_error)
        finally:
            job.close()

    def cancel_source_task(self) -> dict:
        with self._lock:
            proc = self._source_task_proc
            job = self._source_task_job
            if proc is None or proc.poll() is not None:
                return self.snapshot()
            self._source_task_cancelled = True
        if job is not None:
            job.terminate_and_close()
        try:
            proc.terminate()
        except OSError:
            pass
        return self.snapshot()

    def start_install(self, config: T3Config, *, on_succeeded: Callable[[], None] | None = None) -> dict:
        """Explicitly download, SHA-256 verify, and extract official self-contained t3.exe into data_dir/runtime-cli."""
        with self._lock:
            if self._shutting_down:
                raise RuntimeError("SHUTTING_DOWN: 模块正在关闭。")
            if self._install_state == "running":
                return self.snapshot()
            channel = config.installChannel
            self._install_state = "running"
            self._install_error = None
            self._install_progress = "正在查询 GitHub Release 版本…"
            self._install_cancel_event = threading.Event()
            self.append_log("system", f"开始从官方 GitHub Releases ({GITHUB_REPO}) 下载自包含 T3 Code CLI（通道：{channel}）…")
            thread = threading.Thread(
                target=self._run_install,
                args=(channel, self._install_cancel_event, on_succeeded),
                name="t3-cli-install",
                daemon=True,
            )
            self._install_thread = thread
            thread.start()
            return self.snapshot()

    def _set_install_progress(self, text: str) -> None:
        with self._lock:
            self._install_progress = text

    def _resolve_release_version(self, opener: urllib.request.OpenerDirector, channel: str) -> str:
        if channel == "stable":
            req = urllib.request.Request(
                f"https://github.com/{GITHUB_REPO}/releases/latest",
                headers={"User-Agent": "mokudesk-t3-install", "Accept": "application/json"},
            )
            with opener.open(req, timeout=20.0) as resp:
                data = json.loads(resp.read(1024 * 1024).decode("utf-8"))
            tag = data.get("tag_name", "") if isinstance(data, dict) else ""
            if not re.match(r"^v\d+\.\d+\.\d+$", tag):
                raise RuntimeError(f"RELEASE_NOT_FOUND: 未找到有效的 stable 发布标签：{tag!r}")
            return tag[1:]

        tag_pattern = re.compile(r"^v\d+\.\d+\.\d+-nightly\.\d+\.\d+$")
        for page in range(1, 6):
            req = urllib.request.Request(
                f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page=100&page={page}",
                headers={"User-Agent": "mokudesk-t3-install", "Accept": "application/vnd.github+json"},
            )
            with opener.open(req, timeout=20.0) as resp:
                releases = json.loads(resp.read(4 * 1024 * 1024).decode("utf-8"))
            if not isinstance(releases, list) or not releases:
                break
            for item in releases:
                if isinstance(item, dict) and not item.get("draft") and tag_pattern.match(str(item.get("tag_name", ""))):
                    return str(item["tag_name"])[1:]
        raise RuntimeError(f"RELEASE_NOT_FOUND: 未找到有效的 {channel} 版本。")

    def _download_bounded(
        self,
        opener: urllib.request.OpenerDirector,
        url: str,
        destination: Path,
        max_bytes: int,
        cancel_event: threading.Event,
        *,
        progress_label: str = "",
    ) -> str:
        if not url.startswith("https://"):
            raise RuntimeError("INSECURE_URL: 仅允许通过 HTTPS 下载官方发行包。")
        req = urllib.request.Request(url, headers={"User-Agent": "mokudesk-t3-install"})
        hasher = hashlib.sha256()
        written = 0
        with opener.open(req, timeout=30.0) as resp, destination.open("wb") as out:
            total_hdr = resp.headers.get("Content-Length")
            total = int(total_hdr) if total_hdr and total_hdr.isdigit() else 0
            if total > max_bytes:
                raise RuntimeError("DOWNLOAD_TOO_LARGE: 远端文件体积超出安全上限。")
            last_report = 0.0
            while True:
                if cancel_event.is_set():
                    raise InterruptedError("用户取消了安装。")
                chunk = resp.read(65536)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise RuntimeError("DOWNLOAD_TOO_LARGE: 下载字节超出安全上限。")
                out.write(chunk)
                hasher.update(chunk)
                now = time.monotonic()
                if progress_label and now - last_report >= 0.35:
                    last_report = now
                    mb = written / (1024 * 1024)
                    if total > 0:
                        pct = min(100, int(written * 100 / total))
                        self._set_install_progress(f"{progress_label} {mb:.1f} / {total / (1024 * 1024):.1f} MB ({pct}%)")
                    else:
                        self._set_install_progress(f"{progress_label} {mb:.1f} MB")
        return hasher.hexdigest()

    def _run_install(
        self,
        channel: str,
        cancel_event: threading.Event,
        on_succeeded: Callable[[], None] | None,
    ) -> None:
        cli_root = (self.data_dir / "runtime-cli").resolve()
        versions_dir = cli_root / "versions"
        versions_dir.mkdir(parents=True, exist_ok=True)
        staging: Path | None = None
        should_callback = False
        try:
            arch = _detect_windows_arch()
            opener = _build_https_opener()
            version = self._resolve_release_version(opener, channel)
            if cancel_event.is_set():
                raise InterruptedError("用户取消了安装。")

            target_dir = versions_dir / version
            marker = target_dir / ".install-complete"
            if marker.is_file() and (target_dir / "t3.exe").is_file():
                self.append_log("install", f"版本 {version} 已存在于隔离目录，直接切换为当前版本。")
            else:
                stem = f"t3-{version}-win32-{arch}"
                archive_name = f"{stem}.zip"
                base_url = f"https://github.com/{GITHUB_REPO}/releases/download/v{version}"
                staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=str(versions_dir)))

                self._set_install_progress(f"正在下载 SHA256SUMS ({version})…")
                sums_path = staging / "SHA256SUMS"
                self._download_bounded(opener, f"{base_url}/SHA256SUMS", sums_path, MAX_SUMS_BYTES, cancel_event)

                expected_sha = ""
                for raw_line in sums_path.read_text(encoding="utf-8", errors="replace").splitlines():
                    parts = raw_line.strip().split()
                    if len(parts) >= 2 and parts[-1].lstrip("*") == archive_name:
                        expected_sha = parts[0].lower()
                        break
                if not re.match(r"^[a-f0-9]{64}$", expected_sha):
                    raise RuntimeError(f"CHECKSUM_MISSING: SHA256SUMS 中未找到 {archive_name}。")

                self.append_log("install", f"发现官方版本 v{version}（{archive_name}），开始下载并校验 SHA-256…")
                archive_path = staging / archive_name
                actual_sha = self._download_bounded(
                    opener,
                    f"{base_url}/{archive_name}",
                    archive_path,
                    MAX_RELEASE_ARCHIVE_BYTES,
                    cancel_event,
                    progress_label=f"正在下载 T3 Code v{version}",
                )
                if actual_sha != expected_sha:
                    raise RuntimeError(f"CHECKSUM_MISMATCH: {archive_name} SHA-256 校验失败，已中止安装。")

                if cancel_event.is_set():
                    raise InterruptedError("用户取消了安装。")

                self._set_install_progress(f"正在解压并校验 T3 Code v{version}…")
                extract_root = staging / "extracted"
                extract_root.mkdir(parents=True, exist_ok=True)
                _safe_extract_zip(archive_path, extract_root)

                inner_dir = extract_root / stem
                payload_dir = inner_dir if inner_dir.is_dir() else extract_root
                exe_path = payload_dir / "t3.exe"
                if not exe_path.is_file():
                    raise RuntimeError("ARCHIVE_INVALID: 发行压缩包中未找到 t3.exe。")

                ver_proc = subprocess.run(
                    [str(exe_path), "--version"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=10.0,
                    creationflags=CREATE_NO_WINDOW,
                )
                if ver_proc.returncode != 0:
                    raise RuntimeError("BINARY_INVALID: 下载的 t3.exe 无法正常执行 --version。")

                (payload_dir / ".install-complete").write_text(version, encoding="utf-8")
                if target_dir.exists():
                    shutil.rmtree(target_dir, ignore_errors=True)
                shutil.move(str(payload_dir), str(target_dir))
                shutil.rmtree(staging, ignore_errors=True)
                staging = None

            meta = json.dumps({"schemaVersion": 1, "version": version, "channel": channel}, indent=2) + "\n"
            fd, tmp_meta = tempfile.mkstemp(prefix=".current-", suffix=".tmp", dir=str(cli_root))
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(meta)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_meta, cli_root / "current.json")
            except Exception:
                try:
                    os.unlink(tmp_meta)
                except OSError:
                    pass
                raise

            with self._lock:
                self._install_state = "succeeded"
                self._install_error = None
                self._install_progress = f"已完成（v{version}）"
                self.append_log("system", f"官方自包含 T3 Code CLI v{version} 已校验并安装到插件隔离目录。")
            should_callback = True
        except InterruptedError:
            with self._lock:
                self._install_state = "cancelled"
                self._install_error = "安装已取消。"
                self._install_progress = ""
                self.append_log("system", "用户已取消 T3 Code CLI 安装。")
        except Exception as error:
            with self._lock:
                self._install_state = "failed"
                self._install_error = f"安装失败：{error}"
                self._install_progress = ""
                self.append_log("system", self._install_error)
        finally:
            if staging is not None and staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
            with self._lock:
                self._install_thread = None

        if should_callback and on_succeeded is not None:
            try:
                on_succeeded()
            except Exception:
                pass

    def cancel_install(self) -> dict:
        with self._lock:
            if self._install_state == "running":
                self._install_cancel_event.set()
        return self.snapshot()

    def prepare_shutdown(self) -> dict:
        """hostApi 2 safe drain contract: reject new starts, stop owned children, report active count."""
        with self._lock:
            self._shutting_down = True
            has_install = self._install_thread is not None and self._install_thread.is_alive()
            has_source_task = self._source_task_proc is not None and self._source_task_proc.poll() is None
            has_managed = (
                self._mode == "managed"
                and self._process is not None
                and self._process.poll() is None
            )

        if has_install:
            self.cancel_install()
        if has_source_task:
            self.cancel_source_task()
        if has_managed:
            self.stop(wait=False)
        elif self._mode == "external":
            self.proxy.clear_upstream("MokuDesk 正在关闭。")

        with self._lock:
            active = 0
            if self._install_thread is not None and self._install_thread.is_alive():
                active += 1
            if self._source_task_proc is not None and self._source_task_proc.poll() is None:
                active += 1
            if (
                self._mode == "managed"
                and self._process is not None
                and self._process.poll() is None
            ):
                active += 1
            return {"ready": active == 0, "active": active}

    def close(self) -> None:
        self.prepare_shutdown()
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            if self.prepare_shutdown()["ready"]:
                break
            time.sleep(0.1)
        self.proxy.stop()
