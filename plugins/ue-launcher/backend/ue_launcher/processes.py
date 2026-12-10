"""Track each build tree independently and hand interactive launches to the Windows desktop."""

import ctypes
import json
import os
import signal
import subprocess
import threading
import time
from pathlib import Path


class Cancelled(Exception):
    pass


class WindowsBuildTree:
    """Assign the suspended root before it can create child processes."""

    def __init__(self, process):
        from ctypes import wintypes as w

        class BasicLimits(ctypes.Structure):
            _fields_ = [("processTime", ctypes.c_int64), ("jobTime", ctypes.c_int64),
                        ("flags", w.DWORD), ("minimum", ctypes.c_size_t), ("maximum", ctypes.c_size_t),
                        ("processLimit", w.DWORD), ("affinity", ctypes.c_size_t),
                        ("priority", w.DWORD), ("scheduling", w.DWORD)]

        class Limits(ctypes.Structure):
            _fields_ = [("basic", BasicLimits), ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]

        class ThreadEntry(ctypes.Structure):
            _fields_ = [(name, w.DWORD) for name in ("size", "usage", "thread", "owner", "priority", "delta", "flags")]

        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        methods = {
            "CreateJobObjectW": (w.HANDLE, [w.LPVOID, w.LPCWSTR]),
            "SetInformationJobObject": (w.BOOL, [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]),
            "QueryInformationJobObject": (w.BOOL, [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD, w.LPVOID]),
            "AssignProcessToJobObject": (w.BOOL, [w.HANDLE, w.HANDLE]),
            "TerminateJobObject": (w.BOOL, [w.HANDLE, w.UINT]),
            "CreateToolhelp32Snapshot": (w.HANDLE, [w.DWORD, w.DWORD]),
            "Thread32First": (w.BOOL, [w.HANDLE, ctypes.POINTER(ThreadEntry)]),
            "Thread32Next": (w.BOOL, [w.HANDLE, ctypes.POINTER(ThreadEntry)]),
            "OpenThread": (w.HANDLE, [w.DWORD, w.BOOL, w.DWORD]),
            "ResumeThread": (w.DWORD, [w.HANDLE]),
            "CloseHandle": (w.BOOL, [w.HANDLE]),
        }
        for name, (result, arguments) in methods.items():
            function = getattr(self.api, name)
            function.argtypes, function.restype = arguments, result
        self.handle = self.api.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            limits = Limits()
            limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not self.api.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                raise ctypes.WinError(ctypes.get_last_error())
            if not self.api.AssignProcessToJobObject(self.handle, int(process._handle)):
                raise ctypes.WinError(ctypes.get_last_error())
            snapshot = self.api.CreateToolhelp32Snapshot(4, 0)
            if snapshot == ctypes.c_void_p(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                entry = ThreadEntry()
                entry.size = ctypes.sizeof(entry)
                present = self.api.Thread32First(snapshot, ctypes.byref(entry))
                while present and entry.owner != process.pid:
                    present = self.api.Thread32Next(snapshot, ctypes.byref(entry))
                if not present:
                    raise OSError("找不到已挂起的构建线程。")
                thread = self.api.OpenThread(2, False, entry.thread)
                if not thread:
                    raise ctypes.WinError(ctypes.get_last_error())
                try:
                    if self.api.ResumeThread(thread) != 1:
                        raise OSError("构建线程挂起状态异常。")
                finally:
                    self.api.CloseHandle(thread)
            finally:
                self.api.CloseHandle(snapshot)
        except BaseException:
            self.close()
            raise

    def finish(self):
        if not self.api.TerminateJobObject(self.handle, 1):
            raise ctypes.WinError(ctypes.get_last_error())
        # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION ends with four DWORD counters.
        info = (ctypes.c_uint32 * 12)()
        deadline = time.monotonic() + 10
        while True:
            if not self.api.QueryInformationJobObject(self.handle, 1, ctypes.byref(info), ctypes.sizeof(info), None):
                raise ctypes.WinError(ctypes.get_last_error())
            if info[10] == 0:  # ActiveProcesses
                return
            if time.monotonic() >= deadline:
                raise OSError("未能确认构建子进程已全部退出。")
            time.sleep(0.05)

    def close(self):
        self.api.CloseHandle(self.handle)


def run_build(cmd, cwd, env, cancelled, log):
    if cancelled.is_set():
        raise Cancelled()
    windows = os.name == "nt"
    process = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, creationflags=(0x08000004 if windows else 0),
                               start_new_session=not windows)
    tree = reader = None
    try:
        if windows:
            tree = WindowsBuildTree(process)

        def read_output():
            for part in iter(lambda: process.stdout.readline(2048), b""):
                line = part.decode("utf-8", errors="replace").strip()
                if line:
                    log(line)

        reader = threading.Thread(target=read_output, daemon=True)
        reader.start()
        while process.poll() is None and not cancelled.wait(0.15):
            pass
    finally:
        try:
            if tree is not None:
                tree.finish()
            elif windows and process.poll() is None:
                process.kill()  # Failure before attaching/resuming the suspended root.
            elif not windows:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            process.wait(timeout=10)
            if reader is not None:
                reader.join(timeout=3)
        finally:
            if tree is not None:
                tree.close()
            process.stdout.close()
    if cancelled.is_set():
        raise Cancelled()
    if process.returncode:
        raise RuntimeError(f"{Path(cmd[0]).name} 退出码 {process.returncode}，请查看构建日志。")


# Ask the actual interactive desktop's IShellDispatch, not an in-process Shell object.
# The script is constant. Paths and arguments travel only in JSON through stdin.
_DESKTOP_LAUNCH = """
$ErrorActionPreference = 'Stop'
try {
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
$windows = (New-Object -ComObject Shell.Application).Windows()
$hwnd = 0
$desktop = $windows.FindWindowSW(0, $null, 8, [ref]$hwnd, 1)
if ($null -eq $desktop) { throw 'No interactive desktop' }
$desktop.Document.Application.ShellExecute([string]$request.file, [string]$request.arguments, [string]$request.directory, 'open', 1)
} catch {
    [Console]::Error.WriteLine(('HRESULT=0x{0:X8} line={1}' -f $_.Exception.HResult,$_.InvocationInfo.ScriptLineNumber))
    exit 1
}
"""


def _powershell():
    system = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetSystemDirectoryW(system, len(system))
    if not 0 < length < len(system):
        raise OSError("找不到 Windows 系统目录。")
    return Path(system.value) / "WindowsPowerShell/v1.0/powershell.exe"


def editor_running(engine):
    if os.name != "nt":
        return False
    script = """
$ErrorActionPreference = 'Stop'
$directory = [Console]::In.ReadToEnd() | ConvertFrom-Json
foreach ($editor in (Get-Process -Name 'UnrealEditor*' -ErrorAction SilentlyContinue)) {
    if ($editor.HasExited -or $editor.ProcessName.EndsWith('-Cmd')) { continue }
    $path = $editor.MainModule.FileName
    if (!$path) { exit 11 }
    if ([IO.Path]::GetDirectoryName($path) -eq $directory) { exit 10 }
}
exit 0
"""
    directory = str((Path(engine) / "Binaries/Win64").resolve())
    result = subprocess.run([str(_powershell()), "-NoProfile", "-NonInteractive", "-Command", script],
                            input=json.dumps(directory).encode("ascii"), capture_output=True,
                            timeout=8, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode not in {0, 10}:
        raise RuntimeError("无法核对 Editor 占用，请检查本机会话权限后重试。")
    return result.returncode == 10


def launch_interactive(exe, args, cwd):
    if os.name != "nt":
        raise ValueError("当前版本仅在 Windows 桌面启动 UE。")
    message = json.dumps({"file": str(exe), "arguments": subprocess.list2cmdline(args), "directory": str(cwd)})
    try:
        proc = subprocess.run([str(_powershell()), "-NoLogo", "-NoProfile", "-NonInteractive", "-STA",
                               "-Command", _DESKTOP_LAUNCH], input=message.encode("ascii"), capture_output=True,
                              timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("桌面启动请求超时，结果未知；请检查窗口后再重试。") from exc
    if proc.returncode:
        detail = proc.stderr.decode("ascii", errors="replace").strip()[:100]
        raise RuntimeError(f"Windows 桌面未确认启动请求，请检查 Explorer、会话权限和程序路径。{detail}")
