import json
import os
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

from apps.features.program_index.backend import launcher


@unittest.skipUnless(os.name == "nt", "Windows interactive desktop")
class ProgramLauncherTests(unittest.TestCase):
    def test_shortcut_is_data_and_uses_its_own_arguments(self):
        shortcut = r"C:\Tools\入口 'A' (第二个).lnk"
        with (patch.object(launcher.discovery, "validate_launch_entry", return_value=shortcut) as validate,
              patch.object(launcher.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run):
            record = {"kind": "shortcut"}
            launcher.launch_entry(record)
            self.assertIs(validate.call_args.args[0], record)
            cmd = run.call_args.args[0]
            self.assertNotIn(shortcut, " ".join(cmd))
            self.assertEqual(json.loads(run.call_args.kwargs["input"]), shortcut)
            self.assertLess(run.call_args.kwargs["timeout"], 8)

    def test_slow_version_reader_expires_without_dispatch_or_extra_readers(self):
        release = threading.Event()
        def blocked(_installation):
            release.wait(2)
            return {"versionLabel": "", "familyKey": ""}
        with patch.object(launcher.app_versions, "describe_installation", side_effect=blocked) as read:
            try:
                with self.assertRaisesRegex(ValueError, "超时"):
                    launcher._verify_version({}, time.monotonic() + .05)
                with self.assertRaisesRegex(ValueError, "稍后重试"):
                    launcher._verify_version({}, time.monotonic() + 2)
                read.assert_called_once()
            finally:
                release.set()
                # Allow the blocked reader to finish before the next test.
                self.assertTrue(launcher._version_reader.acquire(timeout=2))
                launcher._version_reader.release()

    def test_unknown_legacy_version_does_not_require_disk_metadata(self):
        with (patch.object(launcher.discovery, "validate_launch_entry", return_value=r"C:\Tools\old.exe"),
              patch.object(launcher.app_versions, "describe_installation") as read,
              patch.object(launcher.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run):
            launcher.launch_entry({"kind": "file"})
            read.assert_not_called()
            run.assert_called_once()

    def test_stale_entry_never_reaches_the_desktop(self):
        with (patch.object(launcher.discovery, "validate_launch_entry", side_effect=ValueError("入口已变更")),
              patch.object(launcher.subprocess, "run") as run):
            with self.assertRaisesRegex(ValueError, "入口已变更"):
                launcher.launch_entry({})
            run.assert_not_called()

    def test_dispatch_failure_and_timeout_are_reported(self):
        with patch.object(launcher.discovery, "validate_launch_entry", return_value=r"C:\Tools\example.exe"):
            failed = subprocess.CompletedProcess([], 1, stderr=b"HRESULT=0x80070005 line=5\r\n")
            with patch.object(launcher.subprocess, "run", return_value=failed):
                with self.assertRaisesRegex(RuntimeError, "0x80070005"):
                    launcher.launch_entry({})
            with patch.object(launcher.subprocess, "run", side_effect=subprocess.TimeoutExpired("powershell", 7)):
                with self.assertRaisesRegex(RuntimeError, "结果未知"):
                    launcher.launch_entry({})
