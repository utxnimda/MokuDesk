"""IPC upload lifecycle tests with synthetic files only."""
import base64
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from apps.features.companion_studio.backend.service import CompanionStudioService
from apps.features.companion_studio.backend.storage import StudioProviderError


class UploadSessionsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.service = CompanionStudioService(self.root)
        self.addCleanup(self.service.close)

    def begin(self, size=3):
        return self.service.upload_begin({'kind': 'video', 'fileName': 'sample.mp4', 'totalBytes': size})

    def write(self, session, chunk=b'abc'):
        return self.service.upload_chunk({**session, 'dataBase64': base64.b64encode(chunk).decode()})

    def test_short_upload_can_be_resumed_but_not_finished_early(self):
        session = self.begin()
        self.write(session, b'ab')
        with self.assertRaises(StudioProviderError):
            self.service.upload_finish(session)
        self.write(session, b'c')
        self.assertEqual(self.service.upload_finish(session)['bytes'], 3)

    def test_oversized_chunk_is_rejected_before_any_write(self):
        session = self.begin()
        with self.assertRaises(StudioProviderError):
            self.write(session, b'abcd')
        self.assertEqual(self.write(session)['written'], 3)

    def test_bool_fraction_and_string_are_not_declared_lengths(self):
        for invalid in (True, 2.5, '3'):
            with self.subTest(value=invalid), self.assertRaises(StudioProviderError):
                self.begin(invalid)

    def test_finish_is_not_repeatable_and_blocks_append(self):
        session = self.begin()
        self.write(session)
        self.service.upload_finish(session)
        with self.assertRaises(StudioProviderError):
            self.service.upload_finish(session)
        with self.assertRaises(StudioProviderError):
            self.write(session, b'x')

    def test_consumption_requires_finished_correct_kind_and_is_exclusive(self):
        session = self.begin()
        uid = session['uploadId']
        self.write(session)
        with self.assertRaises(StudioProviderError):
            self.service._consume_upload(uid, 'video')
        self.service.upload_finish(session)
        with self.assertRaises(StudioProviderError):
            self.service._consume_upload(uid, 'sprite')
        claimed = self.service._consume_upload(uid, 'video')
        try:
            self.assertEqual(claimed.read_bytes(), b'abc')
            with self.assertRaises(StudioProviderError):
                self.service._consume_upload(uid, 'video')
        finally:
            self.service.uploads.release(claimed)

    def test_abort_reclaims_finished_and_partial_files(self):
        for finish in (False, True):
            session = self.begin()
            self.write(session)
            if finish:
                self.service.upload_finish(session)
            self.service.upload_abort(session)
            with self.assertRaises(StudioProviderError):
                self.service.upload_finish(session)
        self.assertFalse(list(self.root.rglob('up_*.mp4')))

    def test_expired_receiving_and_finished_uploads_are_removed(self):
        partial, done = self.begin(), self.begin()
        self.write(done)
        self.service.upload_finish(done)
        with patch('time.monotonic', return_value=time.monotonic() + 86400):
            with self.assertRaises(StudioProviderError):
                self.write(partial)
            with self.assertRaises(StudioProviderError):
                self.service._consume_upload(done['uploadId'], 'video')
        self.assertFalse(list(self.root.rglob('up_*.mp4')))

    def test_crashed_worker_reclaimed_without_deleting_live_or_unknown_files(self):
        active = self.begin()
        self.write(active)
        other = self.root / 'uploads' / 'keep.mp4'
        other.write_bytes(b'unrelated')
        script = """
from pathlib import Path
import os, sys
from apps.features.companion_studio.backend.service import CompanionStudioService
s = CompanionStudioService(Path(sys.argv[1]))
u = s.upload_begin({'kind':'video', 'fileName':'sample.mp4', 'totalBytes':3})
s.upload_chunk({**u, 'dataBase64':'YWJj'})
s.upload_finish(u)
s.upload_begin({'kind':'video', 'fileName':'sample.mp4', 'totalBytes':1})
os._exit(0)
"""
        subprocess.run([sys.executable, '-B', '-c', script, str(self.root)], timeout=30, check=True,
                       cwd=Path(__file__).resolve().parents[4], env=dict(os.environ))
        self.assertEqual(len(list(self.root.rglob('up_*.mp4'))), 3)
        CompanionStudioService(self.root).close()
        self.assertEqual(len(list(self.root.rglob('up_*.mp4'))), 1)
        self.assertEqual(other.read_bytes(), b'unrelated')
        self.service.upload_finish(active)

    def job_params(self):
        character = self.root / 'projects' / 'proj_sample' / 'character.png'
        character.parent.mkdir(parents=True)
        character.touch()
        session = self.begin()
        self.write(session)
        self.service.upload_finish(session)
        return {'projectId': 'proj_sample', 'engine': 'local_video', **session}

    def test_running_job_owns_upload_across_expiry_abort_and_second_worker(self):
        params = self.job_params()
        entered, release = threading.Event(), threading.Event()
        paths = []

        def execute(_job, _params, path, stage):
            paths.append(path)
            paths.append(stage / 'still.png')
            paths[1].write_bytes(b'in use')
            entered.set()
            release.wait(5)
            return {}

        with patch.object(self.service, '_execute_job', side_effect=execute):
            self.service.job_start(params)
            try:
                self.assertTrue(entered.wait(3))
                with patch('time.monotonic', return_value=time.monotonic() + 86400):
                    self.begin()
                CompanionStudioService(self.root).close()
                with self.assertRaises(StudioProviderError):
                    self.service.upload_abort({'uploadId': params['uploadId']})
                self.assertEqual(paths[0].read_bytes(), b'abc')
                self.assertEqual(paths[1].read_bytes(), b'in use')
            finally:
                release.set()
                self.service.close()
            self.assertFalse(paths[0].exists())
            self.assertFalse(paths[1].exists())

    def test_thread_start_failure_releases_claim_and_job(self):
        params = self.job_params()
        with patch.object(threading.Thread, 'start', side_effect=RuntimeError('failed to start')):
            with self.assertRaises(RuntimeError):
                self.service.job_start(params)
        self.assertFalse(list(self.root.rglob('up_*.mp4')))
        self.assertFalse(self.service._jobs)

    def test_completed_file_cannot_be_replaced_with_shorter_content(self):
        session = self.begin()
        self.write(session)
        self.service.upload_finish(session)
        next(self.root.rglob('up_*.mp4')).write_bytes(b'x')
        with self.assertRaises(StudioProviderError):
            self.service._consume_upload(session['uploadId'], 'video')
        self.service.upload_abort(session)

    def test_session_close_defers_claim_retirement_until_consumer_releases(self):
        session = self.begin()
        self.write(session)
        self.service.upload_finish(session)
        claimed = self.service._consume_upload(session['uploadId'], 'video')
        try:
            self.service.close()
            CompanionStudioService(self.root).close()
            self.assertEqual(claimed.read_bytes(), b'abc')
            with self.assertRaises(StudioProviderError):
                self.begin()
        finally:
            self.service.uploads.release(claimed)
        self.assertFalse(claimed.exists())
