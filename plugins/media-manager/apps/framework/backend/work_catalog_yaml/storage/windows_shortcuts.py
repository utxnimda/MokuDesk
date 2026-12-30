"""Windows .lnk physical I/O, with no catalog or feature dependencies."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import subprocess
from typing import Any
from uuid import uuid4


# The Windows Shell exposes Unicode link properties through FolderItem.GetLink.
# Keep Shell extensions in a time-limited process. Paths arrive only as data.
_SHELL = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$shell = New-Object -ComObject Shell.Application
function Get-MediaShortcut([string]$path) {
    $folder = $shell.NameSpace([IO.Path]::GetDirectoryName($path))
    $item = $folder.ParseName([IO.Path]::GetFileName($path))
    if ($null -eq $item -or $item.Path -ne $path) { throw 'Shortcut file not found' }
    $link = $item.GetLink
    if ($null -eq $link) { throw 'Invalid shortcut file' }
    return $link
}
"""

_WRITER = _SHELL + r"""
function New-MediaShortcut([string]$path, [string]$target) {
    $path = [IO.Path]::GetFullPath($path)
    $target = [IO.Path]::GetFullPath($target)
    # GetLink needs a folder item. Only initialize the private temporary file.
    [IO.File]::Open($path, [IO.FileMode]::CreateNew).Dispose()
    $link = Get-MediaShortcut $path
    $link.Path = $target
    if ([IO.File]::Exists($target)) {
        $link.WorkingDirectory = [IO.Path]::GetDirectoryName($target)
    } else {
        $link.WorkingDirectory = $target
    }
    $link.Save($path)
    $check = Get-MediaShortcut $path
    if ($check.Path -ne $target) { throw 'Saved shortcut target does not match' }
}
"""

_WRITE = _WRITER + r"""
New-MediaShortcut $env:NIMDA_SHORTCUT_PATH $env:NIMDA_TARGET_PATH
"""

_STAGE = _WRITER + r"""
$requests = [Console]::In.ReadToEnd() | ConvertFrom-Json
$results = foreach ($item in $requests) {
    try {
        New-MediaShortcut $item.path $item.target
        [pscustomobject]@{ path = $item.path; error = '' }
    } catch {
        [pscustomobject]@{ path = $item.path; error = $_.Exception.Message }
    }
}
$json = ConvertTo-Json -InputObject @($results) -Compress
[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($json))
"""

_READ = _SHELL + r"""
$paths = [Console]::In.ReadToEnd() | ConvertFrom-Json
$rows = foreach ($path in $paths) {
    try {
        $link = Get-MediaShortcut $path
        $target = [string]$link.Path
        if (-not $target) { throw 'Shortcut has no filesystem target' }
        [pscustomobject]@{ path = $path; target = $target; error = '' }
    } catch {
        [pscustomobject]@{ path = $path; target = ''; error = $_.Exception.Message }
    }
}
$json = ConvertTo-Json -InputObject @($rows) -Compress
[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($json))
"""


def _run_shell(script: str, timeout: int, **kwargs: Any) -> subprocess.CompletedProcess[str]:
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    return subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=timeout,
        **kwargs,
    )


def create_windows_shortcut(shortcut_path: Path, target_path: Path) -> None:
    if os.name != "nt":
        raise OSError(".lnk generation is only supported on Windows")
    if shortcut_path.exists():
        raise FileExistsError(f"快捷方式已经存在，未覆盖：{shortcut_path}")
    shortcut_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = shortcut_path.with_name(f".{shortcut_path.stem}.{uuid4().hex}.lnk")
    try:
        proc = _run_shell(
            _WRITE, timeout=20,
            env={
                **os.environ,
                "NIMDA_SHORTCUT_PATH": str(temporary_path),
                "NIMDA_TARGET_PATH": str(target_path),
            },
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip() or f"PowerShell exited with code {proc.returncode}"
            raise OSError(f"写入 .lnk 失败：{detail}")
        # On Windows os.rename is exclusive: another creator cannot be overwritten.
        os.rename(temporary_path, shortcut_path)
    finally:
        temporary_path.unlink(missing_ok=True)


def stage_windows_shortcuts(directory: Path, targets: list[Path]) -> list[tuple[Path, str]]:
    """Build verified temporary .lnks in one shell. Caller owns the private
    directory, exclusive publication and cleanup, including partial failures.
    """
    if os.name != "nt":
        raise OSError(".lnk generation is only supported on Windows")
    if not directory.is_absolute() or any(not target.is_absolute() for target in targets):
        raise ValueError("创建快捷方式需要绝对路径")
    if not targets:
        return []
    requests = [{"path": str(directory / f"{i}.lnk"), "target": str(t)} for i, t in enumerate(targets)]
    try:
        proc = _run_shell(_STAGE, timeout=60, input=json.dumps(requests, ensure_ascii=False))
    except subprocess.TimeoutExpired as exc:
        raise OSError("生成快捷方式超时，请检查本地磁盘状态后重试") from exc
    if proc.returncode:
        detail = (proc.stderr or proc.stdout or "").strip() or f"PowerShell exited with code {proc.returncode}"
        raise OSError(f"写入 .lnk 失败：{detail}")
    try:
        results = json.loads(base64.b64decode(proc.stdout.strip(), validate=True).decode("utf-8"))
    except ValueError as exc:
        raise OSError("写入 .lnk 失败：返回格式无效") from exc
    if (not isinstance(results, list) or len(results) != len(requests)
            or any(not isinstance(result, dict) or result.get("path") != request["path"]
                   or not isinstance(result.get("error"), str) for request, result in zip(requests, results))):
        raise OSError("写入 .lnk 失败：返回的快捷方式清单不完整")
    return [(Path(result["path"]), result["error"]) for result in results]


def windows_shortcut_targets(shortcut_paths: list[Path]) -> dict[str, dict[str, Any]]:
    if os.name != "nt":
        return {}
    paths = [str(p.expanduser().resolve()) for p in shortcut_paths if p.suffix.lower() == ".lnk"]
    if not paths:
        return {}
    proc = _run_shell(_READ, timeout=60, input=json.dumps(paths, ensure_ascii=False))
    rows = []
    failure = "读取 .lnk 失败：缺少返回记录"
    if proc.returncode:
        detail = (proc.stderr or proc.stdout or "").strip() or f"PowerShell exited with code {proc.returncode}"
        failure = f"读取 .lnk 失败：{detail}"
    else:
        try:
            raw = json.loads(base64.b64decode(proc.stdout.strip(), validate=True).decode("utf-8"))
            rows = raw if isinstance(raw, list) else [raw]
        except ValueError as exc:
            failure = f"读取 .lnk 失败：返回格式无效 ({exc})"
    out = {path: {"target_path": "", "target_resolved": False, "error": failure} for path in paths}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("path"), str) or row["path"] not in out:
            continue
        target = row.get("target")
        error = row.get("error")
        if not isinstance(target, str) or not isinstance(error, str) or bool(target) == bool(error):
            continue
        out[row["path"]] = {"target_path": target, "target_resolved": bool(target), "error": error}
    return out


def windows_shortcut_target(shortcut_path: Path) -> str:
    if os.name != "nt" or shortcut_path.suffix.lower() != ".lnk":
        return ""
    info = windows_shortcut_targets([shortcut_path]).get(str(shortcut_path.expanduser().resolve())) or {}
    return str(info.get("target_path") or "")
