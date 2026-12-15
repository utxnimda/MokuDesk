"""Tests for T3 Code standalone desktop handoff control protocol."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from t3_code.desktop_control import DesktopControl, read_desktop_state
from t3_code.service import T3Service


class DesktopControlTests(unittest.TestCase):
    def test_control_authenticates_status_and_activation(self):
        activated = []
        with tempfile.TemporaryDirectory(prefix="t3-desktop-") as tmp:
            data_dir = Path(tmp)
            control = DesktopControl(
                data_dir,
                lambda: {"state": "running", "error": None},
                lambda: activated.append(True),
            )
            control.start()
            try:
                control.ready.set()
                state = read_desktop_state(data_dir)
                self.assertIsNotNone(state)
                assert state is not None
                self.assertTrue(state["running"])
                self.assertTrue(state["ready"])
                self.assertEqual(state["state"], "running")

                active_state = read_desktop_state(data_dir, activate=True)
                self.assertIsNotNone(active_state)
                self.assertEqual(len(activated), 1)
            finally:
                control.close()
            self.assertIsNone(read_desktop_state(data_dir))

    def test_prepare_and_cancel_standalone_handoff(self):
        with tempfile.TemporaryDirectory(prefix="t3-handoff-") as tmp:
            service = T3Service(Path(tmp), version="0.1.0")
            try:
                service.start_webapp()
                prep = service.prepare_standalone()
                self.assertEqual(prep, {"ready": True, "existing": False})
                self.assertTrue(service.status()["standalone"]["delegated"])
                self.assertTrue(service.status()["standalone"]["pending"])

                restored = service.cancel_standalone()
                self.assertFalse(restored["standalone"]["delegated"])
                self.assertFalse(restored["standalone"]["pending"])
            finally:
                service.close()


if __name__ == "__main__":
    unittest.main()
