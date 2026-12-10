"""Open one previously discovered entry through the interactive Windows desktop."""

import json
import os
import re
import subprocess
import threading
import time
from concurrent.futures import Future

from . import app_versions, discovery
from .windows_shell import system_powershell


# Explorer owns the launched application, so closing the module's worker job
# cannot terminate it. Let the Shell interpret a .lnk's own arguments and cwd.
_OPEN_ENTRY = """
$ErrorActionPreference = 'Stop'
try {
    $file = [string]([Console]::In.ReadToEnd() | ConvertFrom-Json)
    $windows = (New-Object -ComObject Shell.Application).Windows()
    $hwnd = 0
    $desktop = $windows.FindWindowSW(0, $null, 8, [ref]$hwnd, 1)
    if ($null -eq $desktop) { throw 'No interactive desktop' }
    $directory = ''
    if ([IO.Path]::GetExtension($file) -in '.exe', '.com') {
        if ([IO.Path]::IsPathRooted($file)) { $directory = [IO.Path]::GetDirectoryName($file) }
    }
    $desktop.Document.Application.ShellExecute($file, '', $directory, 'open', 1)
} catch {
    [Console]::Error.WriteLine(('HRESULT=0x{0:X8} line={1}' -f $_.Exception.HResult, $_.InvocationInfo.ScriptLineNumber))
    exit 1
}
"""


_version_reader = threading.Lock()


def _verify_version(installation: dict, deadline: float) -> None:
    # Win32 resource reads are synchronous. A slow local volume must not block
    # the host RPC or accumulate readers on repeated launch attempts.
    if time.monotonic() >= deadline or not _version_reader.acquire(blocking=False):
        raise ValueError("暂时无法核对安装版本，请稍后重试或刷新索引。")
    result = Future()

    def read():
        try:
            result.set_result(app_versions.describe_installation(installation))
        except Exception as exc:
            result.set_exception(exc)
        finally:
            _version_reader.release()

    try:
        threading.Thread(target=read, name="program-version-check", daemon=True).start()
    except RuntimeError:
        _version_reader.release()
        raise ValueError("无法开始版本校验，请重试或刷新索引。") from None
    try:
        current = result.result(timeout=max(0, deadline - time.monotonic()))
    except TimeoutError:
        raise ValueError("核对安装版本超时，请刷新索引后重试。") from None
    except (OSError, ValueError, RuntimeError):
        raise ValueError("无法核对当前安装版本，请刷新索引后重试。") from None
    if current["versionLabel"] != installation["versionLabel"] or current["familyKey"] != installation["familyKey"]:
        raise ValueError("安装版本或软件身份已变化，或版本已无法确认。请刷新索引并重新选择。")


def launch_entry(entry: dict) -> None:
    if os.name != "nt":
        raise ValueError("请在 Windows 桌面会话中启动程序。")
    # Normal module RPCs have an eight-second deadline in the host.
    started = time.monotonic()
    target = discovery.validate_launch_entry(entry, deadline=started + 5.5)
    if "installation" in entry:
        _verify_version(entry["installation"], started + 6.0)
    remaining = started + 7.0 - time.monotonic()
    if remaining <= 0:
        raise RuntimeError("启动入口校验超时，请重试。")
    try:
        result = subprocess.run(
            [str(system_powershell()), "-NoProfile", "-NoLogo", "-NonInteractive", "-STA", "-Command", _OPEN_ENTRY],
            input=json.dumps(target, ensure_ascii=True).encode("ascii"),
            capture_output=True, timeout=remaining, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("启动请求超时，结果未知。请先检查程序窗口。") from exc
    except OSError as exc:
        raise RuntimeError("无法连接 Windows 桌面，请检查当前会话能否使用资源管理器。") from exc
    if result.returncode:
        detail = re.fullmatch(rb"HRESULT=0x[0-9A-F]{8} line=[0-9]+", result.stderr.strip())
        code = "（" + detail[0].decode("ascii") + "）" if detail else ""
        raise RuntimeError(f"Windows 桌面未接受启动请求{code}。请检查资源管理器和程序位置后重试。")
