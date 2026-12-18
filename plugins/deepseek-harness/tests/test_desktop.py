"""Independent ownership, authenticated discovery and handoff failure regression tests."""
from __future__ import annotations

from http.client import HTTPConnection
import json
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch
import urllib.request

from deepseek_harness.config import ConfigStore, DshConfig
from deepseek_harness.desktop_control import DesktopControl, RECORD_NAME, read_desktop_state
from deepseek_harness.service import DataLock, DshService
from test_supervisor import MOCK_DSH_JS


def wait_running(service: DshService) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if service.supervisor.snapshot()["state"] == "running":
            return
        time.sleep(0.05)
    raise AssertionError(service.supervisor.snapshot())


class DesktopControlTests(unittest.TestCase):
    def test_authenticated_status_activation_and_closed_instance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            activations = []
            control = DesktopControl(root, lambda: {"state": "running", "error": None}, lambda: activations.append(True))
            try:
                control.start()
                self.assertFalse(read_desktop_state(root)["ready"])
                control.ready.set()
                state = read_desktop_state(root, activate=True)
                self.assertTrue(state["ready"])
                self.assertEqual(activations, [True])
                self.assertNotIn("token", state)
                record = json.loads((root / RECORD_NAME).read_text())
                for headers in [{}, {"Authorization": "Bearer incorrect"},
                                {"Authorization": "Bearer " + record["token"], "Origin": "http://evil.invalid"},
                                {"Authorization": "Bearer " + record["token"], "Host": "evil.invalid"}]:
                    connection = HTTPConnection("127.0.0.1", record["port"], timeout=2)
                    connection.request("POST", "/activate", headers=headers)
                    self.assertEqual(connection.getresponse().status, 403)
                    connection.close()
                self.assertEqual(activations, [True])
                record["instanceId"] = "f" * 64
                (root / RECORD_NAME).write_text(json.dumps(record))
                self.assertIsNone(read_desktop_state(root), "a reused port or different instance is not live ownership")
            finally:
                control.close()
            self.assertIsNone(read_desktop_state(root))

    def test_invalid_record_is_preserved_and_never_used_as_a_network_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for raw in ['{"schemaVersion":99}', '{"port":"https://outside.invalid"}', "x" * 4097]:
                (root / RECORD_NAME).write_text(raw)
                with self.assertRaisesRegex(RuntimeError, "DESKTOP_STATE_INVALID"):
                    read_desktop_state(root)
                self.assertEqual((root / RECORD_NAME).read_text(), raw)


@unittest.skipUnless(shutil.which("node"), "node is required for real process ownership tests")
class DesktopHandoffTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="dsh-independent-")
        self.root = Path(self.temporary.name)
        # A temp root may sit below this ESM repository; the real fixture uses require().
        (self.root / "package.json").write_text('{"type":"commonjs"}')
        self.entry = self.root / "mock-dsh.js"
        self.entry.write_text(MOCK_DSH_JS)
        self.data = self.root / "data"
        ConfigStore(self.data).save(DshConfig(dshSource="custom", customDshPath=str(self.entry), autoStart=False))
        self.embedded = DshService(self.data, version="0.5.0")
        self.desktop = None
        self.control = None

    def tearDown(self):
        self.embedded.close()
        if self.desktop:
            self.desktop.close()
        if self.control:
            self.control.close()
        self.temporary.cleanup()

    def start_embedded(self):
        self.embedded.start_webapp()
        self.embedded.start_dsh()
        wait_running(self.embedded)

    def start_desktop(self):
        self.desktop = DshService(self.data, version="0.5.0", desktop=True)
        self.control = DesktopControl(self.data, self.desktop.supervisor.snapshot, lambda: None)
        self.control.start()
        self.control.ready.set()
        self.desktop.start_webapp()
        self.desktop.start_dsh()
        wait_running(self.desktop)

    def test_handoff_reuses_data_and_survives_embedded_service_shutdown(self):
        self.start_embedded()
        old_process = self.embedded.supervisor._process
        original_config = (self.data / "config.json").read_bytes()
        self.assertEqual(self.embedded.prepare_standalone(), {"ready": True, "existing": False})
        self.assertIsNotNone(old_process.poll())
        self.start_desktop()
        desktop_process = self.desktop.supervisor._process
        self.assertTrue(self.embedded.status()["standalone"]["ready"])
        self.assertEqual(self.embedded.prepare_standalone(), {"ready": True, "existing": True})
        with self.assertRaisesRegex(RuntimeError, "STANDALONE_RUNNING"):
            self.embedded.configure({"profile": "other-web"})
        with self.assertRaisesRegex(RuntimeError, "DATA_BUSY"):
            self.embedded.start_dsh()
        self.assertEqual((self.data / "config.json").read_bytes(), original_config)
        self.assertFalse(self.desktop.mcp.snapshot()["listening"])
        self.assertNotIn("--patch", desktop_process.args)
        self.assertEqual(self.embedded.prepare_shutdown(), {"ready": True, "active": 0})
        self.embedded.close()
        self.assertIsNone(desktop_process.poll())
        with urllib.request.urlopen(self.desktop.proxy.origin + "/", timeout=5) as response:
            self.assertTrue(json.load(response)["ok"])

    def test_opening_opendesk_during_independent_use_is_read_only_and_return_is_explicit(self):
        self.embedded.prepare_standalone()
        self.start_desktop()
        observer = DshService(self.data, version="0.5.0")
        try:
            observer.start_webapp()
            self.assertTrue(observer.status()["standalone"]["running"])
            self.assertEqual(observer.supervisor.snapshot()["state"], "idle")
            self.desktop.close()
            self.control.close()
            self.control = None
            self.assertFalse(observer.status()["standalone"]["running"])
            observer.start_dsh()
            wait_running(observer)
            self.assertFalse(observer.status()["standalone"]["delegated"])
        finally:
            observer.close()

    def test_failed_launch_can_restore_the_previous_managed_runtime(self):
        self.start_embedded()
        self.embedded.prepare_standalone()
        with self.assertRaisesRegex(RuntimeError, "STANDALONE_STARTING"):
            self.embedded.start_dsh()
        self.embedded.cancel_standalone()
        wait_running(self.embedded)
        self.assertFalse(self.embedded.status()["standalone"]["delegated"])

    def test_busy_task_rejects_handoff_without_releasing_data(self):
        snapshot = self.embedded.supervisor.snapshot()
        snapshot["sourceTask"]["state"] = "running"
        with patch.object(self.embedded.supervisor, "snapshot", return_value=snapshot):
            with self.assertRaisesRegex(RuntimeError, "DSH_BUSY"):
                self.embedded.prepare_standalone()
        with self.assertRaisesRegex(RuntimeError, "DATA_BUSY"):
            DataLock(self.data)


if __name__ == "__main__":
    unittest.main()
