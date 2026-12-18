"""Thread interleavings for source tasks and installation. No external processes."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from deepseek_harness import supervisor
from deepseek_harness.service import DataLock, DshService


class TaskLifecycleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.service = DshService(self.root)
        self.addCleanup(self.service.close)
        self.runner = self.service.supervisor
        self.config = supervisor.DshConfig(dshSource="custom", customDshPath=tmp.name)

        probe = Mock(npmPath="npm")
        probe.node.path = ""
        probe.pnpm.kind = "global"
        self.enterContext(patch.object(supervisor, "build_pnpm_command", return_value=["pnpm", "install"]))
        self.enterContext(patch.object(supervisor, "probe_environment", return_value=probe))
        self.enterContext(patch.object(supervisor, "is_dsh_source_repo", return_value=True))
        self.proc = Mock(stdout=None, pid=42)
        self.proc.poll.return_value = None
        self.proc.wait.return_value = 0
        self.proc.terminate.side_effect = lambda: setattr(self.proc.poll, "return_value", -1)
        self.spawn = self.enterContext(patch.object(supervisor.subprocess, "Popen", return_value=self.proc))
        self.job = Mock()
        self.make_job = self.enterContext(patch.object(supervisor, "_WindowsJob", return_value=self.job))

    def assert_directory_locked(self):
        with self.assertRaisesRegex(RuntimeError, "DATA_BUSY"):
            DataLock(self.root)

    def race(self, stage, *, install=False):
        entered, release = threading.Event(), threading.Event()
        workers = []

        def pause(*_):
            workers.append(threading.current_thread())
            entered.set()
            if not release.wait(5):
                raise TimeoutError("test barrier not released")
            return self.job

        if stage == "before_spawn":
            self.make_job.side_effect = pause
        elif stage == "before_registration":
            self.job.assign.side_effect = pause
        else:
            self.proc.poll.return_value = 0
            self.job.close.side_effect = pause

        try:
            if install:
                self.runner.start_install(self.config)
            else:
                self.runner.start_source_task(self.config, "build")
            self.assertTrue(entered.wait(3))
            with self.assertRaisesRegex(RuntimeError, "BUSY"):
                self.service.prepare_standalone()
            self.assert_directory_locked()
            if install:
                self.runner.cancel_install()
            else:
                self.runner.cancel_source_task()
            self.assertEqual(self.service.prepare_shutdown(), {"ready": False, "active": 1})
        finally:
            release.set()
            for thread in workers:
                thread.join(3)
                self.assertFalse(thread.is_alive())
        self.assertEqual(self.service.prepare_shutdown(), {"ready": True, "active": 0})
        if stage == "before_spawn":
            self.spawn.assert_not_called()
        if stage == "before_registration":
            self.proc.terminate.assert_called_once()
            self.proc.wait.assert_called()
        if stage != "cleanup":
            key = "install" if install else "sourceTask"
            self.assertEqual(self.runner.snapshot()[key]["state"], "cancelled")

    def test_cancel_before_source_process_creation(self):
        self.race("before_spawn")

    def test_shutdown_before_source_process_registration(self):
        self.race("before_registration")

    def test_handoff_waits_for_source_cleanup(self):
        self.race("cleanup")

    def test_thread_start_failure_does_not_leave_source_running(self):
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("thread unavailable")):
            with self.assertRaisesRegex(RuntimeError, "thread unavailable"):
                self.runner.start_source_task(self.config, "build")
        self.assertEqual(self.runner.snapshot()["sourceTask"]["state"], "failed")

    def test_close_timeout_does_not_release_directory_lock(self):
        with patch.object(self.runner, "prepare_shutdown", return_value={"ready": False, "active": 1}), \
                patch.object(supervisor.time, "monotonic", side_effect=[0, 20]):
            with self.assertRaisesRegex(RuntimeError, "PENDING"):
                self.service.close()
        self.assert_directory_locked()
        self.service.close()
        DataLock(self.root).close()

    def test_npm_cancel_before_process_creation(self):
        self.race("before_spawn", install=True)

    def test_npm_shutdown_before_registration(self):
        self.race("before_registration", install=True)

    def test_npm_handoff_waits_for_cleanup(self):
        self.race("cleanup", install=True)
