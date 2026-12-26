"""Thread interleavings for source tasks and installation. No external processes."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from t3_code import supervisor
from t3_code.service import DataLock, T3Service


class TaskLifecycleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # The installer resolves runtime-cli before cleanup. Use the same root
        # for the lock simulation when Windows TEMP uses a short path alias.
        self.root = Path(tmp.name).resolve(strict=True)
        self.service = T3Service(self.root)
        self.addCleanup(self.service.close)
        self.runner = self.service.supervisor
        self.config = supervisor.T3Config(t3Source="custom", customT3Path=str(self.root))

        probe = Mock(npmPath="npm")
        probe.node.path = ""
        probe.vp.executable = "vp"
        self.enterContext(patch.object(supervisor, "probe_environment", return_value=probe))
        self.enterContext(patch.object(supervisor, "is_t3_source_repo", return_value=True))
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

    def install(self, callback=None):
        threads = []
        start = threading.Thread.start

        def record(thread):
            threads.append(thread)
            start(thread)

        with patch.object(threading.Thread, "start", record), patch.object(threading, "excepthook") as unhandled:
            self.runner.start_install(self.config, on_succeeded=callback)
            self.assertEqual(len(threads), 1)
            threads[0].join(3)
            self.assertFalse(threads[0].is_alive())
            unhandled.assert_not_called()
        return self.runner.snapshot()["install"]

    def cached_release(self):
        target = self.root / "runtime-cli/versions/1.0.0"
        target.mkdir(parents=True)
        (target / "t3.exe").touch()
        (target / ".install-complete").write_text("1.0.0", encoding="utf-8")
        self.enterContext(patch.object(supervisor, "_detect_windows_arch", return_value="x64"))
        self.enterContext(patch.object(supervisor, "_build_https_opener", return_value=Mock()))
        self.enterContext(patch.object(self.runner, "_resolve_release_version", return_value="1.0.0"))

    def test_install_directory_error_then_retry_and_handoff(self):
        blocked = self.root / "runtime-cli/versions"
        blocked.parent.mkdir()
        blocked.touch()
        with patch.object(supervisor, "_build_https_opener") as network:
            failed = self.install()
            network.assert_not_called()
        self.assertEqual(failed["state"], "failed")
        self.assertIn("versions", failed["error"])
        blocked.unlink()
        self.cached_release()
        self.assertEqual(self.install()["state"], "succeeded")
        self.assertTrue(self.service.prepare_standalone()["ready"])

    def test_install_permission_error_is_terminal(self):
        with patch.object(Path, "mkdir", side_effect=PermissionError("no permission")):
            failed = self.install()
        self.assertEqual(failed["state"], "failed")
        self.assertIn("no permission", failed["error"])

    def test_incomplete_version_cleanup_failure_prevents_activation(self):
        self.cached_release()
        target = self.root / "runtime-cli/versions/1.0.0"
        (target / "t3.exe").unlink()
        (target / ".install-complete").unlink()
        checksum = "a" * 64
        remove = supervisor.shutil.rmtree

        def download(_opener, _url, path, *args, **kwargs):
            if path.name == "SHA256SUMS":
                path.write_text(f"{checksum}  t3-1.0.0-win32-x64.zip", encoding="utf-8")
            return checksum

        def deny_cleanup(path, **kwargs):
            if path == target:
                if kwargs.get("ignore_errors"):
                    return
                raise PermissionError("version locked")
            remove(path, **kwargs)

        with patch.object(self.runner, "_download_bounded", side_effect=download), \
                patch.object(supervisor, "_safe_extract_zip", side_effect=lambda _, root: (root / "t3.exe").touch()), \
                patch.object(supervisor.subprocess, "run", return_value=Mock(returncode=0)):
            with patch.object(supervisor.shutil, "rmtree", side_effect=deny_cleanup):
                result = self.install()
            self.assertEqual(result["state"], "failed")
            self.assertIn("version locked", result["error"])
            self.assertFalse((self.root / "runtime-cli/current.json").exists())
            self.assertEqual(list(target.parent.glob(".staging-*")), [])
            self.assertEqual(list(target.iterdir()), [])
            self.assertEqual(self.install()["state"], "succeeded")
            self.assertTrue((target / "t3.exe").is_file())
            self.assertTrue((target / ".install-complete").is_file())
            self.assertEqual(list(target.parent.glob(".staging-*")), [])

    def test_install_thread_start_failure_then_retry(self):
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("thread unavailable")):
            with self.assertRaisesRegex(RuntimeError, "thread unavailable"):
                self.runner.start_install(self.config)
        self.assertEqual(self.runner.snapshot()["install"]["state"], "failed")
        self.cached_release()
        self.assertEqual(self.install()["state"], "succeeded")

    def test_install_callback_failure_reports_installed_with_warning(self):
        self.cached_release()
        result = self.install(Mock(side_effect=RuntimeError("probe failed")))
        self.assertEqual(result["state"], "succeeded")
        self.assertIn("probe failed", result["error"])
        self.assertTrue((self.root / "runtime-cli/current.json").exists())

    def test_cancel_before_activation_preserves_previous_version(self):
        self.cached_release()
        current = self.root / "runtime-cli/current.json"
        current.write_bytes(b"previous")
        original = tempfile.mkstemp

        def cancel(**kwargs):
            self.runner.cancel_install()
            return original(**kwargs)

        with patch.object(tempfile, "mkstemp", side_effect=cancel):
            self.assertEqual(self.install()["state"], "cancelled")
        self.assertEqual(current.read_bytes(), b"previous")
        self.assertEqual(list(current.parent.glob(".current-*")), [])
