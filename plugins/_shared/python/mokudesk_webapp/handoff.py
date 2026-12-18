"""Single-writer handoff between an embedded Web App and its standalone desktop."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

from .desktop_control import read_desktop_state


class DataLock:
    """Single-instance file lock scoped to OPENDESK_MODULE_DATA_DIR."""

    def __init__(self, directory: Path, label: str = "Web App"):
        directory.mkdir(parents=True, exist_ok=True)
        self.file = (directory / ".instance.lock").open("a+b")
        try:
            self.file.seek(0, 2)
            if not self.file.tell():
                self.file.write(b"0")
                self.file.flush()
            self.file.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self.file.close()
            raise RuntimeError(f"DATA_BUSY: {label} 数据目录正被另一个实例使用。") from error

    def close(self) -> None:
        if self.file.closed:
            return
        self.file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
        finally:
            self.file.close()


class DesktopHandoff:
    """Serialize admission and handoff with the same reentrant lock as the service."""

    def __init__(self, data_dir: Path, lock, *, desktop: bool, label: str, error_prefix: str):
        self.data_dir = data_dir
        self._lock = lock
        self.label = label
        self.error_prefix = error_prefix
        self.pending = False
        self.closed = False
        self._was_running = False
        try:
            self.owner: DataLock | None = DataLock(data_dir, label)
        except RuntimeError:
            if desktop or read_desktop_state(data_dir) is None:
                raise
            self.owner = None

    @property
    def delegated(self) -> bool:
        return self.owner is None and not self.closed

    def require_owner(self, expected: DataLock | None = None) -> DataLock:
        if self.closed:
            raise RuntimeError("SHUTTING_DOWN: 模块正在关闭。")
        if self.owner is None or (expected is not None and self.owner is not expected):
            raise RuntimeError(f"STANDALONE_RUNNING: 数据目录持有者已变更，请关闭 {self.label} 独立窗口后返回 MokuDesk。")
        return self.owner

    def claim(self, reload_config: Callable[[], None]) -> DataLock:
        with self._lock:
            if self.closed:
                raise RuntimeError("SHUTTING_DOWN: 模块正在关闭。")
            if self.pending:
                raise RuntimeError("STANDALONE_STARTING: 独立窗口正在接管，请等待启动完成。")
            if self.owner is None:
                self.owner = DataLock(self.data_dir, self.label)
                reload_config()
            return self.owner

    def _discover(self, *, activate: bool = False) -> dict | None:
        state = read_desktop_state(self.data_dir, activate=activate)
        if state is not None:
            # An activation can confirm transfer before the first status poll.
            self.pending = False
            self._was_running = False
        return state

    def status(self) -> dict:
        with self._lock:
            return self._discover() or {"running": False, "ready": False}

    def prepare(self, supervisor, mcp, reload_config: Callable[[], None],
                validate_config: Callable[[], None]) -> dict:
        with self._lock:
            if self.delegated and self._discover(activate=True) is not None:
                return {"ready": True, "existing": True}
            owner = self.claim(reload_config)
            validate_config()
            snapshot = supervisor.snapshot()
            if any(snapshot[name]["state"] == "running" for name in ("install", "sourceTask")):
                raise RuntimeError(f"{self.error_prefix}_BUSY: 请等待安装或源码任务结束后，再独立运行。")
            if supervisor.stop(wait=True)["state"] == "stopping":
                raise RuntimeError(f"{self.error_prefix}_STOPPING: 托管实例尚未退出，未交出数据目录。")
            mcp.sync_tools([], host_meta_enabled=False)
            self._was_running = snapshot["state"] in ("running", "starting")
            self.pending = True
            owner.close()
            self.owner = None
            supervisor.append_log("system", f"已停止托管实例并交出数据目录，等待 {self.label} 独立窗口接管。")
            return {"ready": True, "existing": False}

    def cancel(self, reload_config: Callable[[], None]) -> bool:
        """Recover the previous owner after a failed launch. Return whether to restart."""
        with self._lock:
            if self._discover() is not None:
                raise RuntimeError("STANDALONE_RUNNING: 独立实例已经接管，保留其运行状态。")
            self.pending = False
            self.claim(reload_config)
            restart = self._was_running
            self._was_running = False
            return restart

    def close(self, supervisor, mcp) -> None:
        with self._lock:
            self.closed = True
        # Do not hold the service lock while joining callbacks. A drain timeout
        # must leave the file lock held so a later close can finish safely.
        try:
            mcp.close()
        finally:
            supervisor.close()
            with self._lock:
                if self.owner is not None:
                    self.owner.close()
                    self.owner = None
