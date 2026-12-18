"""Offline negative controls for rollback observation. No installer or registry access."""
from copy import deepcopy
from pathlib import Path
import runpy
import sys
import tempfile
import unittest


@unittest.skipUnless(sys.platform == 'win32', 'Windows NSIS rollback harness')
class RollbackObserverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness = runpy.run_path(str(Path(__file__).with_name('nsis-rollback.py')))

    def setUp(self):
        self.worker = {'identity': 'old', 'sha256': 'old payload'}
        self.before = {'files': {'opendesk-worker.exe': self.worker}, 'rootIdentity': 'original root',
                       'profile': {'Desktop/app.lnk': 'shortcut', 'Local/private': 'user'},
                       'registration': {'64': {'Host': [1, 'old']}, '32': {'Host': [1, 'old']}}}

    def test_failures_require_original_state_and_exact_error(self):
        validate = self.harness['validate_rollback']
        validate(self.before, deepcopy(self.before), 74, 74, False)
        for actual, success in ((0, False), (75, False), (74, True), (None, False)):
            with self.subTest(actual=actual), self.assertRaises(AssertionError):
                validate(self.before, self.before, 74, actual, success)
        for key in self.before:
            with self.subTest(key=key), self.assertRaises(AssertionError):
                validate(self.before, {**self.before, key: None}, 74, 74, False)

    def test_equal_content_copy_or_wrong_registry_type_is_not_restoration(self):
        validate = self.harness['validate_rollback']
        for change in ('identity', 'type', 'leftover'):
            after = deepcopy(self.before)
            if change == 'identity':
                after['files']['opendesk-worker.exe']['identity'] = 'copy'
            elif change == 'type':
                after['registration']['32']['Host'][0] = 2
            else:
                after['files']['.moku-backup-stale/file'] = self.worker
            with self.subTest(change=change), self.assertRaises(AssertionError):
                validate(self.before, after, 86, 86, False)

    def test_repair_checks_both_originals_and_never_overwrites_a_new_arrival(self):
        observe = self.harness['observe_file']
        repair = self.harness['resolve_collision']
        with tempfile.TemporaryDirectory() as temporary:
            stage = Path(temporary).resolve()
            target, archive = stage / 'installed', stage / 'backups'
            backup = target / '.moku-backup-{12345678-1234-4321-8765-123456789abc}'
            backup.mkdir(parents=True)
            archive.mkdir()
            worker = target / self.harness['WORKER']
            saved = backup / worker.name
            name = saved.relative_to(target).as_posix()
            worker.write_bytes(b'private')
            saved.write_bytes(b'original')
            incoming, old = observe(worker), observe(saved)
            for previous, current in [(old, self.worker), (self.worker, incoming)]:
                with self.assertRaises(AssertionError):
                    repair(target, archive, previous, name, current)
                self.assertEqual((observe(worker), observe(saved)), (incoming, old))
            retained = archive / 'user-worker.bin'
            retained.write_bytes(b'in use')
            with self.assertRaises(AssertionError):
                repair(target, archive, old, name, incoming)
            self.assertEqual(retained.read_bytes(), b'in use')
            retained.rename(archive / 'other')
            self.assertEqual(repair(target, archive, old, name, incoming), retained)
            self.assertEqual((observe(worker), observe(retained)), (old, incoming))
