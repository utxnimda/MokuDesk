"""Offline controls for Windows NSIS performance evidence. No installation."""
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch


class PerformanceTests(unittest.TestCase):
    def setUp(self):
        self.probes = runpy.run_path(str(Path(__file__).with_name('nsis_performance.py')))
        self.lines = ['lock 200 1000', 'check 210 1000', 'ready 240 1000', 'done 1300 1000', 'io 500 300']

    def test_timings_are_in_process_and_use_the_recorded_frequency(self):
        row = self.probes['measurements'](self.lines, 1200)
        self.assertEqual(row, dict(maintenanceMs=1100, checkMs=30, readBytes=500, writeBytes=300))

    def test_partial_or_out_of_order_measurements_are_not_success(self):
        for lines in [[], self.lines[:-1], self.lines[::-1], self.lines + self.lines,
                      [*self.lines[:2], 'ready 201 1000', *self.lines[3:]],
                      [*self.lines[:3], 'done 1400 0', self.lines[4]]]:
            with self.assertRaises(ValueError):
                self.probes['measurements'](lines, 1200)
        with self.assertRaises(ValueError):
            self.probes['measurements'](self.lines, 100)

    def test_peak_is_the_combined_sample_not_the_sum_of_individual_highs(self):
        sample = self.probes['footprint']
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            old, tmp = root / 'old', root / 'tmp'
            old.mkdir()
            (old / 'payload').write_bytes(b'old')
            first = sample([old, tmp])
            tmp.mkdir()
            (old / 'payload').unlink()
            (tmp / 'new').write_bytes(b'12345')
            self.assertEqual(max(first, sample([old, tmp])), 5)

    def test_delete_pending_retries_the_sample_without_hiding_denied_access(self):
        sample = self.probes['footprint']
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / 'keep').write_bytes(b'123')
            import os
            with os.scandir(root) as children, patch('os.scandir', side_effect=[PermissionError(), children]):
                self.assertEqual(sample([root]), 3)
            with patch('os.scandir', side_effect=PermissionError()), self.assertRaises(PermissionError):
                sample([root])

    def test_peak_rechecks_transient_double_count_during_rename(self):
        peak = self.probes['observed_peak']
        with patch.dict(peak.__globals__, footprint=unittest.mock.Mock(side_effect=[120, 61, 126, 126])):
            self.assertEqual(peak(60, []), 61)
            self.assertEqual(peak(61, []), 126)

    def test_instrumentation_requires_private_mapping_and_known_hook_order(self):
        with self.assertRaises(ValueError):
            self.probes['instrument']('Section Install', '', Path('test'))
