"""Locate the Windows PowerShell executable used for Shell COM operations."""

import ctypes
from pathlib import Path


def system_powershell() -> Path:
    directory = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetSystemDirectoryW(directory, len(directory))
    if not 0 < length < len(directory):
        raise OSError("无法定位系统 Windows PowerShell。")
    return Path(directory.value) / "WindowsPowerShell/v1.0/powershell.exe"
