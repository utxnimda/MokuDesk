"""One registered background task per operation, including cleanup and callbacks."""
from __future__ import annotations

from pathlib import Path
import subprocess
import threading
from typing import Callable, Protocol


class ProcessJob(Protocol):
    def assign(self, pid: int) -> None: ...
    def terminate_and_close(self) -> None: ...
    def close(self) -> None: ...


class BackgroundTask:
    def __init__(self, lock, log: Callable[[str, str], None], label: str):
        self._lock = lock
        self._log = log
        self._label = label
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._job: ProcessJob | None = None
        self._state = "idle"
        self.error: str | None = None

    @property
    def active(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def state(self) -> str:
        # Even after successful activation, a refresh or cleanup can still be writing.
        return "running" if self.active else self._state

    @property
    def blocks_launch(self) -> bool:
        # The successful build's own callback may restart the managed runtime.
        return self.active and self._thread is not threading.current_thread()

    def start(self, name: str, run: Callable[[threading.Event], None]) -> None:
        with self._lock:
            if self.active:
                return
            self._cancel = threading.Event()
            self._state, self.error = "running", None
            try:
                self._thread = threading.Thread(target=self._run, args=(run,), name=name, daemon=True)
                self._thread.start()
            except Exception as error:
                self._thread = None
                self.finish("failed", f"{self._label}线程启动失败：{error}")
                raise

    def _run(self, run: Callable[[threading.Event], None]) -> None:
        try:
            run(self._cancel)
        except Exception as error:
            self.finish("failed", f"{self._label}过程发生错误：{error}")

    def finish(self, state: str, detail: str | None = None) -> None:
        with self._lock:
            self._state, self.error = state, detail
            if detail:
                self._log("system", detail)

    def cancel(self) -> None:
        with self._lock:
            if self._state == "running":
                self._cancel.set()
                if self._proc is not None:
                    self._terminate(self._proc, self._job)

    def _terminate(self, proc: subprocess.Popen, job: ProcessJob | None) -> None:
        if proc.poll() is not None:
            return
        if job is not None:
            job.terminate_and_close()
        try:
            proc.terminate()
        except OSError as error:
            if proc.poll() is None:
                self._log("system", f"停止任务进程失败，仍在等待退出：{error}")

    def start_command(
        self, name: str, cmd: list[str], cwd: Path, job_factory: Callable[[], ProcessJob], *,
        stream: str, operation: str, env: dict[str, str] | None = None,
        on_succeeded: Callable[[], None] | None = None,
    ) -> None:
        """Execute a command already validated and assembled by the plugin."""
        def run(cancel: threading.Event) -> None:
            job = job_factory()
            proc = None
            try:
                if cancel.is_set():
                    self.finish("cancelled", f"{self._label}已取消。")
                    return
                proc = subprocess.Popen(
                    cmd, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                    encoding="utf-8", errors="replace", bufsize=1,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                )
                job.assign(proc.pid)
                with self._lock:
                    self._proc, self._job = proc, job
                    if cancel.is_set():  # cancellation during Popen or assignment
                        self._terminate(proc, job)

                if proc.stdout is not None:
                    with proc.stdout:
                        for line in proc.stdout:
                            self._log(stream, line)
                rc = proc.wait()
                if cancel.is_set():
                    self.finish("cancelled", f"{self._label}已取消。")
                elif rc:
                    self.finish("failed", f"{operation}失败（退出码 {rc}），请查看日志。")
                else:
                    self._log("system", f"{operation}已完成。")
                    self.finish("succeeded")
                    if on_succeeded is not None:
                        try:
                            on_succeeded()
                        except Exception as error:
                            self.finish("succeeded", f"{self._label}已完成，后续刷新或重启失败：{error}")
            finally:
                with self._lock:
                    self._proc = self._job = None
                try:
                    if proc is not None and proc.poll() is None:
                        self._terminate(proc, job)
                        proc.wait()
                finally:
                    job.close()

        self.start(name, run)
