"""Identical ownership and fault scenarios exercised through each plugin's public API."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
from unittest.mock import patch


class WebAppContract:
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="webapp-handoff-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.service = self.service_class(self.root)
        self.addCleanup(self.service.close)
        self.probe = self.enterContext(patch.object(self.backend, "probe_environment"))
        self.probe.return_value.to_dict.return_value = {}
        self.start = self.enterContext(patch.object(self.service.supervisor, "start"))

    def desktop(self):
        other = self.service_class(self.root, desktop=True)
        self.addCleanup(other.close)
        control = self.control_class(self.root, other.supervisor.snapshot, lambda: None)
        self.addCleanup(control.close)
        control.start()
        control.ready.set()
        return other, control

    def assert_locked(self):
        with self.assertRaisesRegex(RuntimeError, "DATA_BUSY"):
            self.backend.DataLock(self.root)

    def test_failed_stop_keeps_owner_and_grants(self):
        with patch.object(self.service.mcp, "start"):
            self.service.mcp_sync([], host_meta_enabled=True)
        with patch.object(self.service.supervisor, "stop", return_value={"state": "stopping"}):
            with self.assertRaisesRegex(RuntimeError, "_STOPPING"):
                self.service.prepare_standalone()
        self.assertTrue(self.service.mcp.snapshot()["hostMetaEnabled"])
        self.assert_locked()

    def test_activation_confirms_pending_handoff_even_without_status_poll(self):
        self.service.prepare_standalone()
        other, control = self.desktop()
        self.assertEqual(self.service.prepare_standalone(), {"ready": True, "existing": True})
        self.assert_locked()
        control.close()
        other.close()
        getattr(self.service, self.start_method)()
        self.start.assert_called_once()
        self.assert_locked()

    def test_start_blocked_in_probe_cannot_start_after_handoff(self):
        entered, release = threading.Event(), threading.Event()

        def probe(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("probe barrier not released")
            return self.probe.return_value

        self.probe.side_effect = probe
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(getattr(self.service, self.start_method))
            try:
                self.assertTrue(entered.wait(3))
                self.service.prepare_standalone()
                self.desktop()
            finally:
                release.set()
            with self.assertRaisesRegex(RuntimeError, "STANDALONE"):
                future.result(timeout=3)
        self.start.assert_not_called()
        self.assert_locked()

    def test_delegation_clears_grants_and_embedded_exit_does_not_close_desktop(self):
        with patch.object(self.service.mcp, "start"):
            self.service.mcp_sync([], host_meta_enabled=True)
        self.service.prepare_standalone()
        self.assertFalse(self.service.mcp.snapshot()["hostMetaEnabled"])
        other, control = self.desktop()
        with self.assertRaisesRegex(RuntimeError, "STANDALONE_RUNNING"):
            self.service.cancel_standalone()
        self.service.close()
        observer = self.service_class(self.root)
        self.addCleanup(observer.close)
        self.assertTrue(observer.standalone_status()["ready"])
        with self.assertRaisesRegex(RuntimeError, "STANDALONE_RUNNING"):
            observer.mcp_sync([], host_meta_enabled=True)
        self.assert_locked()
        control.close()
        other.close()
        with patch.object(observer.supervisor, "start") as resume:
            getattr(observer, self.start_method)()
            resume.assert_called_once()
        self.assert_locked()
        observer.close()
        self.backend.DataLock(self.root).close()
