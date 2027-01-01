"""No network, real library, or desktop is used by these queue tests."""
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from image_manager import service as albums
from site_collection import download_queue as queue, ledger


class DownloadQueueTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.ws = base / "workspace"
        (self.ws / "config").mkdir(parents=True)
        (self.ws / "data").mkdir()
        self.root = base / "Image" / "Packages"
        folder = self.root / "Library" / "Magazine" / "2025"
        folder.mkdir(parents=True)
        env = patch.dict(os.environ, MEDIA_MANAGER_WORKSPACE_ROOT=str(self.ws), NIMDA_WORKSPACE_ROOT="")
        env.start()
        self.addCleanup(env.stop)
        albums.save(dict(revision=albums.list_albums({})["revision"],
                         album=dict(title="A", variants=[dict(path=str(folder), label="A")])))
        self.path = ledger.root() / "downloads" / "state.json"
        self.args = dict(action="start", kind="pool", start_id=13, end_id=11, root=str(self.root))
        self.selection = dict(action="start", kind="pool", ids=[1, ledger.MAX_ID, 43], root=str(self.root))

    def make(self, processor):
        job = queue.DownloadQueue(processor)
        self.addCleanup(job.close)
        return job

    def finished(self, job, expected):
        job._thread.join(timeout=5)
        self.assertFalse(job._thread.is_alive())
        status = job.call({"action": "status"})
        self.assertEqual(status["state"], expected, status)
        return status

    def test_status_is_read_only_and_start_is_scoped_to_catalog(self):
        fn = Mock()
        job = self.make(fn)
        row = job.call(dict(action="status"))
        self.assertEqual((row["state"], row["roots"]), ("idle", [str(self.root)]))
        self.assertFalse(ledger.root().exists())
        other = self.root.parent.parent / "Packages"
        other.mkdir()
        for changes in (dict(root=str(other)), dict(root="Packages"), dict(end_id=14), dict(kind="url"),
                        dict(start_id=True), dict(end_id=0), dict(unsafe=True), dict(replace=1)):
            with self.subTest(changes), self.assertRaises(ValueError):
                job.call(dict(self.args, **changes))
        for body in (None, {}, dict(action="resume"), dict(action="pause"), dict(action="status", number=1)):
            with self.subTest(body), self.assertRaises(ValueError):
                job.call(body)
        fn.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_descending_inclusive_single_and_multiple_numbers(self):
        calls = []

        def process(kind, number, root, report, cancelled):
            calls.append((kind, number, root))
            report(title="Original", message="正在核验", downloaded=1)
            report(skipped=2, failed=1)

        job = self.make(process)
        self.assertEqual(job.call(self.args)["state"], "running")
        row = self.finished(job, "completed")
        self.assertEqual(calls, [("pool", n, self.root) for n in (13, 12, 11)])
        self.assertEqual((row["current_id"], row["done"], row["total"]), (11, 3, 3))
        self.assertEqual((row["downloaded"], row["skipped"], row["failed"]), (3, 6, 3))
        self.assertEqual(ledger.pages(ledger.root()), ())
        self.assertEqual(self.make(Mock()).call(dict(action="status")), row)
        job.call(dict(self.args, kind="post", end_id=13))
        row = self.finished(job, "completed")
        self.assertEqual((calls[-1], row["total"], row["done"]), (("post", 13, self.root), 1, 1))
        self.assertEqual(row["downloaded"], 1)

    def test_selection_rejects_ambiguous_invalid_or_duplicate_numbers_without_writing(self):
        process = Mock()
        job = self.make(process)
        for changes in (dict(ids=[]), dict(ids="1,3"), dict(ids=None), dict(ids=[1, 1]),
                        dict(ids=list(range(1, 102))), dict(ids=[False]), dict(ids=[True]), dict(ids=[{}]),
                        dict(ids=[1, 2.0]), dict(ids=["3"]), dict(ids=[0]), dict(ids=[ledger.MAX_ID + 1]),
                        dict(start_id=9), dict(end_id=1), dict(start_id=9, end_id=1), dict(root="X:/other")):
            with self.subTest(changes), self.assertRaises(ValueError):
                job.call(dict(self.selection, **changes))
        process.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_only_selected_ids_are_processed_and_range_replacement_restores_v1(self):
        process = Mock()
        job = self.make(process)
        status = job.call(self.selection)
        expected = [ledger.MAX_ID, 43, 1]
        self.assertEqual(status["ids"], expected)
        self.assertEqual((status["start_id"], status["end_id"], status["total"]), (ledger.MAX_ID, 1, 3))
        status["ids"].clear()
        self.selection["ids"].clear()
        end = self.finished(job, "completed")
        self.assertEqual((end["ids"], end["done"], end["current_id"]), (expected, 3, 1))
        self.assertEqual([c.args[1] for c in process.call_args_list], expected)
        self.assertEqual(self.make(process).call(dict(action="status")), end)
        self.assertEqual(json.loads(self.path.read_bytes())["schema_version"], 2)
        job.call(self.args)
        self.assertNotIn("ids", self.finished(job, "completed"))
        self.assertEqual(json.loads(self.path.read_bytes())["schema_version"], 1)
        self.assertEqual([c.args[1] for c in process.call_args_list][3:], [13, 12, 11])

    def test_sparse_checkpoint_retries_only_current_number_across_pause_failure_and_reopen(self):
        process = Mock(side_effect=[None, queue.DownloadPaused, TimeoutError(), None, None])
        job = self.make(process)
        job.call(dict(self.selection, kind="post"))
        paused = self.finished(job, "paused")
        self.assertEqual((paused["current_id"], paused["done"]), (43, 1))
        restart = self.make(process)
        self.assertEqual(restart.call(dict(action="status")), paused)
        with self.assertRaisesRegex(ValueError, "替换"):
            restart.call(self.args)
        restart.call(dict(action="resume"))
        failed = self.finished(restart, "failed")
        self.assertEqual((failed["current_id"], failed["done"], failed["failed"]), (43, 1, 1))
        resumed = self.make(process)
        resumed.call(dict(action="resume"))
        self.assertEqual(self.finished(resumed, "completed")["done"], 3)
        self.assertEqual([c.args[:2] for c in process.call_args_list],
                         [("post", n) for n in (ledger.MAX_ID, 43, 43, 43, 1)])

    def test_invalid_selection_checkpoint_never_falls_back_to_a_range(self):
        job = self.make(Mock(side_effect=queue.DownloadPaused))
        job.call(self.selection)
        self.finished(job, "paused")
        original = json.loads(self.path.read_bytes())
        for changes in (dict(ids=None), dict(ids=[]), dict(ids=[1, 43, ledger.MAX_ID]),
                        dict(ids=[ledger.MAX_ID, 43, True]), dict(ids=[ledger.MAX_ID, 43, 43]),
                        dict(start_id=49), dict(end_id=2), dict(done=1), dict(current_id=43),
                        dict(total=ledger.MAX_ID), dict(extra=4), dict(version=1)):
            with self.subTest(changes):
                doc = dict(schema_version=changes.pop("version", 2), job=dict(original["job"], **changes))
                raw = json.dumps(doc).encode()
                self.path.write_bytes(raw)
                with self.assertRaisesRegex(ValueError, "断点"):
                    self.make(Mock()).call(dict(action="resume"))
                self.assertEqual(self.path.read_bytes(), raw)

    def test_single_and_maximum_selection_sizes(self):
        for count in (1, 100):
            ids = list(range(1, 10 * count, 10))
            job = self.make(Mock())
            job.call(dict(self.selection, ids=ids))
            status = self.finished(job, "completed")
            self.assertEqual((status["done"], status["ids"]), (count, ids[::-1]))
            self.assertEqual(self.make(Mock()).call(dict(action="status")), status)

    def test_live_progress_and_cooperative_pause_never_advance_an_incomplete_number(self):
        waiting, leave = threading.Event(), threading.Event()
        seen = []

        def process(kind, number, root, report, cancelled):
            seen.append(number)
            if number == 12 and seen.count(12) == 1:
                report(title="重试", file_id=45, file_bytes=25, file_total=100)
                waiting.set()
                leave.wait(5)
                if cancelled():
                    raise queue.DownloadPaused
            report(downloaded=1)

        job = self.make(process)
        other = self.make(process)
        self.addCleanup(leave.set)
        job.call(self.args)
        self.assertTrue(waiting.wait(5))
        with patch.object(queue.index, "current", side_effect=AssertionError("blocked on catalog")):
            live = other.call(dict(action="status"))
            self.assertEqual((live["title"], live["file_id"], live["file_bytes"], live["file_total"]),
                             ("重试", 45, 25, 100))
            for body in (self.args, dict(self.args, replace=True), dict(action="resume")):
                with self.assertRaises(ValueError):
                    other.call(body)
            self.assertEqual(job.call(dict(action="pause"))["state"], "pausing")
            self.assertEqual(other.call(dict(action="pause"))["state"], "pausing")
        leave.set()
        paused = self.finished(job, "paused")
        self.assertEqual((paused["current_id"], paused["done"], paused["downloaded"]), (12, 1, 1))
        restarted = self.make(process)
        self.assertEqual(restarted.call(dict(action="status")), paused)
        with self.assertRaisesRegex(ValueError, "替换"):
            restarted.call(self.args)
        self.assertEqual(restarted.call(dict(action="resume"))["file_bytes"], 0)
        self.assertEqual(self.finished(restarted, "completed")["downloaded"], 3)
        self.assertEqual(seen, [13, 12, 12, 11])

    def test_pause_after_commit_preserves_the_next_id_and_close_does_not_resume(self):
        waiting, leave = threading.Event(), threading.Event()

        def process(kind, number, root, report, cancelled):
            waiting.set()
            leave.wait(5)
            report(downloaded=1)

        job = self.make(process)
        self.addCleanup(leave.set)
        job.call(self.args)
        self.assertTrue(waiting.wait(5))
        job.call(dict(action="pause"))
        leave.set()
        paused = self.finished(job, "paused")
        self.assertEqual((paused["current_id"], paused["done"]), (12, 1))
        job.close()
        with self.assertRaisesRegex(ValueError, "关闭"):
            job.call(dict(action="resume"))

    def test_failure_does_not_skip_and_replacement_is_explicit(self):
        process = Mock(side_effect=[None, TimeoutError("private"), None, None])
        job = self.make(process)
        job.call(self.args)
        row = self.finished(job, "failed")
        self.assertNotIn("private", row["message"])
        self.assertIn("超时", row["message"])
        self.assertEqual(row["failed"], 1)
        self.assertEqual((row["current_id"], row["done"]), (12, 1))
        self.assertEqual(self.make(process).call(dict(action="status")), row)
        job.call(dict(action="resume"))
        self.finished(job, "completed")
        self.assertEqual([c.args[1] for c in process.call_args_list], [13, 12, 12, 11])
        process.side_effect = [RuntimeError("重试"), None]
        job.call(self.args)
        self.finished(job, "failed")
        with self.assertRaisesRegex(ValueError, "替换"):
            job.call(self.args)
        job.call(dict(self.args, replace=True, end_id=13))
        self.assertEqual(self.finished(job, "completed")["done"], 1)

    def test_skipped_or_failed_single_item_keeps_its_reason_after_completion(self):
        def process(kind, number, root, report, cancelled):
            report(skipped=1, message="此编号已忽略")

        job = self.make(process)
        job.call(dict(self.args, end_id=13))
        result = self.finished(job, "completed")
        self.assertEqual((result["downloaded"], result["skipped"]), (0, 1))
        self.assertIn("此编号已忽略", result["message"])
        self.assertIn("跳过 1", result["message"])
        self.assertEqual(result, self.make(Mock()).call({"action": "status"}))

        def failing(kind, number, root, report, cancelled):
            report(failed=1, message="未获取图片")
            raise ValueError("未获取图片")

        job = self.make(failing)
        job.call(dict(self.args, end_id=13))
        result = self.finished(job, "failed")
        self.assertEqual((result["failed"], result["done"]), (1, 0))
        self.assertIn("未获取图片", result["message"])

    def test_shutdown_waits_for_acknowledgement_and_retains_incomplete_item(self):
        waiting, acknowledged = threading.Event(), threading.Event()

        def process(kind, number, root, report, cancelled):
            waiting.set()
            for _ in range(500):
                if cancelled():
                    acknowledged.set()
                    raise queue.DownloadPaused
                acknowledged.wait(0.01)
            raise TimeoutError

        job = self.make(process)
        job.call(self.args)
        self.assertTrue(waiting.wait(5))
        job.close()
        self.assertTrue(acknowledged.is_set())
        self.assertFalse(job._thread.is_alive())
        row = self.make(Mock()).call({"action": "status"})
        self.assertEqual((row["state"], row["current_id"], row["failed"]), ("paused", 13, 0))

    def test_locked_checkpoint_never_starts_or_claims_completion(self):
        fn = Mock()
        job = self.make(fn)
        with patch.object(queue, "atomic_write_bytes", side_effect=PermissionError), self.assertRaises(PermissionError):
            job.call(self.args)
        fn.assert_not_called()
        self.assertFalse(self.path.exists())
        job.call(dict(self.args, end_id=13))
        previous = self.finished(job, "completed")
        with patch.object(Path, "open", side_effect=PermissionError), self.assertRaises(PermissionError):
            self.make(fn).call({"action": "status"})
        self.assertEqual(self.make(fn).call({"action": "status"}), previous)

        save = queue.atomic_write_bytes

        def locked_after_start(path, raw):
            if json.loads(raw)["job"]["state"] == "running":
                return save(path, raw)
            raise PermissionError

        with patch.object(queue, "atomic_write_bytes", side_effect=locked_after_start):
            job.call(dict(self.args, end_id=13))
            row = self.finished(job, "failed")
            self.assertIn("断点保存失败", row["message"])
            self.assertEqual(row["done"], 0)
            job._refresh = 0
            self.assertEqual(job.call({"action": "status"}), row)
        self.assertEqual(self.make(fn).call({"action": "status"})["state"], "paused")
        job.call(dict(action="resume"))
        self.finished(job, "completed")

    def test_crash_is_paused_not_restarted_and_resume_revalidates_root(self):
        job = self.make(Mock(side_effect=queue.DownloadPaused))
        job.call(self.args)
        self.finished(job, "paused")
        doc = json.loads(self.path.read_text("utf-8"))
        doc["job"]["state"] = "running"
        self.path.write_text(json.dumps(doc), "utf-8")
        before = self.path.read_bytes()
        fn = Mock()
        restored = self.make(fn)
        self.assertEqual(restored.call(dict(action="status"))["state"], "paused")
        with patch.object(queue, "_roots", return_value=[]), self.assertRaisesRegex(ValueError, "离线"):
            restored.call(dict(action="resume"))
        self.assertEqual(self.path.read_bytes(), before)
        fn.assert_not_called()

    def test_corrupt_checkpoint_never_gets_overwritten(self):
        self.path.parent.mkdir(parents=True)
        for doc in ("{", '{"schema_version":2,"job":{}}', '{"job":{},"job":{}}'):
            self.path.write_text(doc, "utf-8")
            with self.assertRaisesRegex(ValueError, "断点"):
                self.make(Mock()).call(dict(self.args, replace=True))
            self.assertEqual(self.path.read_text("utf-8"), doc)


if __name__ == "__main__":
    unittest.main()
