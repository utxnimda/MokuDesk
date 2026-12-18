"""Offline rejection controls for the private Windows interruption observer."""
from copy import deepcopy
from pathlib import Path
import runpy
import sys
import unittest


@unittest.skipUnless(sys.platform == 'win32', 'Windows private NSIS harness')
class InterruptionObserverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness = runpy.run_path(str(Path(__file__).with_name('nsis-interruption.py')))

    def test_strip_last_record_only_truncates_a_whole_frame(self):
        strip = self.harness['strip_last_record']
        first = (5).to_bytes(4, 'little') + b'first'
        second = (3).to_bytes(4, 'little') + b'end'
        assert strip(first + second) == first
        for bad in (b'', first, first + second[:-1], first + b'\0' * 4):
            with self.subTest(bad=bad), self.assertRaises(AssertionError):
                strip(bad)

    def test_neither_launcher_success_nor_a_stale_file_proves_interruption(self):
        check = self.harness['check_crash']
        pending = dict(bytes=256)
        check(0, True, pending, False, True)
        check(92, True, pending, False, False)
        for args in ((0, True, pending, False, False), (0, False, pending, False, True),
                     (92, True, None, False, False), (92, True, dict(bytes=0), False, False),
                     (0, True, pending, True, True), (90, True, pending, False, False)):
            with self.subTest(args=args), self.assertRaises(AssertionError):
                check(*args)

    def test_no_success_with_partial_restoration_or_pending_journal(self):
        check = self.harness['check_recovery']
        expected = dict(files={'test.exe': dict(identity='old', sha256='match')},
                        marker='private', registration={'version': ['previous', 1]}, profile={'link': 'original'})
        check(expected, deepcopy(expected), 0, False)
        changed = deepcopy(expected)
        changed['files']['test.exe']['identity'] = 'replacement'
        for observed in (changed, dict(expected, marker=None), dict(expected, registration={}),
                         dict(expected, profile={}), dict(expected, additional='new')):
            with self.subTest(observed=observed), self.assertRaises(AssertionError):
                check(expected, observed, 0, False)
        with self.assertRaises(AssertionError):
            check(expected, expected, 0, True)
        with self.assertRaises(AssertionError):
            check(expected, expected, 91, False)

    def test_interrupt_marker_alone_does_not_prove_progress_or_copy_cleanup(self):
        check = self.harness['check_phase']
        original = dict(files={'host': 'old'}, registration={'64': ['entry']})
        for point in ('retired', 'partial-registry', 'unregistered', 'before-commit'):
            with self.subTest(point=point), self.assertRaises(AssertionError):
                check(point, original, original, 'host', point == 'unregistered')
        with self.assertRaises(AssertionError):
            check('copy', original, dict(original, files={'host': 'old', '.new-0': 'partial'}), 'host', False)

    def test_recovery_conflict_must_preserve_both_files_and_the_journal(self):
        check = self.harness['check_conflict']
        name = 'test.exe'
        backup = '.moku-backup-1/' + name
        files = {name: 'new', backup: 'old'}
        check(91, True, files, name, 'old', 'new')
        for code, pending, state in ((0, True, files), (91, False, files), (91, True, {name: 'new'}),
                                     (91, True, {backup: 'old'}), (91, True, {name: 'old', backup: 'old'}),
                                     (91, True, {name: 'new', backup: 'other'})):
            with self.subTest(state=state), self.assertRaises(AssertionError):
                check(code, pending, state, name, 'old', 'new')


if __name__ == '__main__':
    unittest.main()
