"""Offline negative controls for the private NSIS resource harness. No installation or registry writes."""
from pathlib import Path
import runpy
import sys
import tempfile
import unittest


@unittest.skipUnless(sys.platform == 'win32', 'Windows NSIS resource harness')
class ResourceHarnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness = runpy.run_path(str(Path(__file__).with_name('nsis-resource-safety.py')))

    def test_cancellation_and_missing_private_hive_do_not_prove_resource_protection(self):
        check = self.harness['validate_conflict']
        report = dict(case='test', before={}, after={}, successReceipt=False)
        for code in (0, 1, 2, 71, 73, 74, 75, 0xc0000005):
            with self.subTest(code=code), self.assertRaises(AssertionError):
                check(dict(report, exitCode=code))
        for code in (84, 85):
            check(dict(report, exitCode=code))

    def test_nonzero_exit_does_not_hide_partial_writes_or_uninstall_success(self):
        check = self.harness['validate_conflict']
        report = dict(case='test', before={}, after={}, successReceipt=False, exitCode=85)
        for change in (dict(after={'newFile': True}), dict(successReceipt=True)):
            with self.subTest(change=change), self.assertRaises(AssertionError):
                check({**report, **change})

    def test_a_substituted_uninstaller_is_never_launched(self):
        matrix = self.harness['Matrix']
        with tempfile.TemporaryDirectory() as directory:
            instance = matrix.__new__(matrix)
            instance.target = Path(directory).resolve()
            path = instance.target / 'uninstall.exe'
            path.write_bytes(b'uninstaller fixture')
            instance.uninstaller = self.harness['observe_file'](path)
            self.assertEqual(instance.checked_uninstaller(), path)
            path.rename(instance.target / 'saved.exe')
            path.write_bytes(b'uninstaller fixture')
            with self.assertRaises(AssertionError):
                instance.checked_uninstaller()

    def test_recreation_requires_original_backup_and_all_uncontested_files(self):
        check = self.harness['validate_recreation']
        path = '_internal/base_library.zip'
        saved = '.moku-backup-{a}/' + path
        before = dict(files={'app.exe': 'host', path: 'lib'}, registration={'receipt': 'v1'})
        after = dict(before, files={'app.exe': 'host', path: 'new', saved: 'lib'})
        check(before, after, path, 'new', 88)
        for name in after['files']:
            changed = dict(after, files={**after['files'], name: 'another'})
            with self.subTest(name=name), self.assertRaises(AssertionError):
                check(before, changed, path, 'new', 88)
        with self.assertRaises(AssertionError):
            check(before, dict(after, registration={}), path, 'new', 88)
        with self.assertRaises(AssertionError):
            check(before, after, path, 'new', 86)
