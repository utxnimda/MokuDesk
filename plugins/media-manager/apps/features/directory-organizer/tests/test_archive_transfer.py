from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from directory_organizer import archive_transfer as transfer
from directory_organizer.snapshots import snapshot


class ArchiveTransferTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        self.source = base / "原始 [资源]"
        self.work = base / "作品"
        self.journal = base / "receipts"
        self.targets = {"01.mkv": "A/Disc/01.mkv", "02.mkv": "A/Disc/02.mkv", "BD/01.mkv": "B/Disc/01.mkv"}
        for name in self.targets:
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
        self.facts = snapshot(self.source)

    def transfer(self):
        return transfer.ArchiveTransfer(self.source, self.work, self.facts, self.targets, self.journal, "a" * 32)

    def selection(self, names, targets=None):
        if targets is None:
            targets = {name: self.targets[name] for name in names}
        return transfer.ArchiveTransfer(self.source, self.work, self.facts, targets, self.journal, "a" * 32,
                                        selected_files=names)

    def test_selection_copies_only_requested_files_and_keeps_source_on_retry(self):
        names = {"01.mkv", "02.mkv"}
        job = self.selection(names)
        result = job.run()
        self.assertEqual(result["files"], 2)
        self.assertEqual(result["bytes"], sum(len(name.encode()) for name in names))
        self.assertFalse((self.work / "B").exists())
        for name in names:
            self.assertEqual((self.work / self.targets[name]).read_bytes(), name.encode())
        header = json.loads(job.journal.read_bytes().splitlines()[0])
        self.assertEqual(header["selected_files"], sorted(names))
        self.assertEqual(self.selection(names).run(), result)
        self.assertEqual(self.selection(names).verify()["state"], "verified")
        with self.assertRaisesRegex(ValueError, "不允许清理"):
            self.selection(names).cleanup()
        self.assertEqual(snapshot(self.source), self.facts)

    def test_selection_must_be_exact_nonempty_subset_of_full_snapshot(self):
        one = {"01.mkv": self.targets["01.mkv"]}
        for names, targets in [
            (set(), {}), ({"01.mkv"}, {}), ({"02.mkv"}, one), ({"missing"}, {"missing": "A/Disc/x"}),
            ({"01.mkv"}, self.targets), (set(self.targets), one), (["01.mkv"], one),
        ]:
            with self.subTest(names=names, targets=targets), self.assertRaisesRegex(ValueError, "所选文件"):
                self.selection(names, targets)
        self.assertFalse(self.work.exists())
        self.assertFalse(self.journal.exists())

    def test_selection_detects_unselected_changes_before_publish_and_on_readback(self):
        job = self.selection({"01.mkv"})
        original_copy = job._copy_file

        def change_sibling(*args):
            original_copy(*args)
            (self.source / "BD/extra").write_bytes(b"new")

        with patch.object(job, "_copy_file", side_effect=change_sibling):
            with self.assertRaisesRegex(ValueError, "来源目录已变化"):
                job.run()
        self.assertFalse((self.work / "A").exists())
        (self.source / "BD/extra").unlink()
        job.run()
        (self.source / "02.mkv").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "来源目录已变化"):
            job.verify()
        with self.assertRaisesRegex(ValueError, "来源目录已变化"):
            job.run()

    def test_selection_covering_every_file_cannot_be_reopened_for_cleanup(self):
        job = self.selection(set(self.targets))
        job.run()
        original = job.journal.read_bytes()
        with self.assertRaisesRegex(ValueError, "不允许清理"):
            job.cleanup()
        with self.assertRaisesRegex(ValueError, "收据与当前计划不符"):
            self.transfer().cleanup()
        # Even a caller reusing the exact selection binding must honor the header.
        full = self.transfer()
        full.binding = job.binding
        with self.assertRaisesRegex(ValueError, "所选文件"):
            full.cleanup()
        self.assertEqual(snapshot(self.source), self.facts)
        self.assertEqual(job.journal.read_bytes(), original)

    def test_legacy_whole_job_keeps_original_receipt_binding(self):
        job = self.transfer()
        job.run()
        header = json.loads(job.journal.read_bytes().splitlines()[0])
        self.assertNotIn("selected_files", header)
        self.assertEqual(header["binding"], transfer.digest([
            job.transfer_id, str(self.source), str(self.work), self.facts["fingerprint"], self.targets]))
        with self.assertRaisesRegex(ValueError, "收据与当前计划不符"):
            self.selection(set(self.targets)).run()
        self.assertEqual(self.transfer().cleanup()["removed"], len(self.targets))

    def test_receipt_identifies_groups_even_without_folder_suffixes(self):
        def plan(groups):
            return transfer.ArchiveTransfer(self.source, self.work, self.facts, self.targets, self.journal, "a" * 32,
                                            release_groups=groups)
        with self.assertRaisesRegex(ValueError, "映射不完整"):
            plan({"A": "JSUM"})
        groups = {"A": "JSUM", "B": ""}
        first = plan(groups)
        first.run()
        header = json.loads(first.journal.read_bytes().splitlines()[0])
        self.assertEqual(header["release_groups"], groups)
        self.assertEqual(plan(groups).verify()["state"], "verified")
        with self.assertRaisesRegex(ValueError, "压制组"):
            plan({"A": "VCB", "B": ""}).verify()

    def release(self, name, *payloads):
        path = self.work / name
        (path / "Disc").mkdir(parents=True)
        for index, data in enumerate(payloads):
            (path / "Disc" / f"{index:02}.mkv").write_bytes(data)
        return path

    def test_duplicate_compares_renamed_subset_with_exact_multiplicity(self):
        first, second = b"01.mkv", b"02.mkv"
        (self.source / "03.mkv").write_bytes(first)
        files = [r for r in snapshot(self.source)["files"] if "/" not in r["relative_path"]]
        different = self.release("不同", first, second, second)
        same = self.release("已归档", second, first, first)
        with patch.object(transfer, "_checksum", wraps=transfer._checksum) as checksums:
            found = transfer.find_duplicate_release(self.source, files, [different, same])
            self.assertEqual(found, same)
            self.assertEqual(checksums.call_count, 9)

    def test_duplicate_prefilter_does_not_read_unrelated_files(self):
        extra = self.release("少文件", b"01.mkv", b"02.mkv")
        changed = self.release("大小不同", b"x" * 5, b"x" * 7, b"x" * 9)
        with patch.object(transfer, "_checksum") as checksums:
            self.assertIsNone(transfer.find_duplicate_release(self.source, self.facts["files"], [extra, changed]))
            checksums.assert_not_called()

    def test_duplicate_skips_offline_linked_and_changed_editions_without_logging_paths(self):
        payloads = [name.encode() for name in self.targets]
        offline = self.work / "离线位置"
        linked = self.release("不安全版本", *payloads)
        os.link(linked / "Disc/00.mkv", self.work / "external")
        changed = self.release("被修改版本", *payloads)
        same = self.release("副本", *payloads)
        original = transfer._media_hashes

        def edit_after_read(folder, files):
            result = original(folder, files)
            if folder == changed:
                (folder / "extra").write_bytes(b"new")
            return result

        with patch.object(transfer, "_media_hashes", edit_after_read), self.assertLogs(transfer.__name__) as logs:
            found = transfer.find_duplicate_release(self.source, self.facts["files"], [offline, linked, changed, same])
        self.assertEqual(found, same)
        self.assertEqual(len(logs.output), 3)
        for path in [offline, linked, changed]:
            self.assertNotIn(path.name, "".join(logs.output))

    def test_duplicate_scan_does_not_swallow_source_changes(self):
        same = self.release("副本", *(name.encode() for name in self.targets))
        (self.source / "01.mkv").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "文件身份或内容已变化"):
            transfer.find_duplicate_release(self.source, self.facts["files"], [same])

    def test_verified_retry_and_separate_cleanup_preserve_new_files(self):
        result = self.transfer().run()
        self.assertEqual(result["files"], 3)
        self.assertEqual(self.transfer().run(), result)
        self.assertEqual(self.transfer().verify()["state"], "verified")
        events = [json.loads(line) for line in Path(result["receipt_path"]).read_bytes().splitlines()]
        proofs = {event["name"]: event["sha256"] for event in events if event["event"] == "verified"}
        for name, target in self.targets.items():
            data = (self.source / name).read_bytes()
            self.assertEqual(data, (self.work / target).read_bytes())
            self.assertEqual(proofs[name], hashlib.sha256(data).hexdigest())
        extra = self.source / "later.txt"
        extra.write_text("keep")
        self.assertEqual(self.transfer().cleanup()["removed"], 3)
        self.assertEqual(list(self.source.iterdir()), [extra])
        self.assertEqual(self.transfer().cleanup()["removed"], 0)

    def test_reject_missing_paths_escape_overlap_or_collision(self):
        incorrect = [dict(list(self.targets.items())[1:])]
        for path in ["A/../x", "/outside", "A/Disc/01.mkv", "a/disc/01.MKV", r"Y:\Disc\file", "A/NUL", "A/Disc"]:
            incorrect.append({**self.targets, "02.mkv": path})
        for targets in incorrect:
            with self.subTest(targets=targets), self.assertRaises(ValueError):
                transfer.ArchiveTransfer(self.source, self.work, self.facts, targets, self.journal, "a" * 32)
        self.work = self.source / "subdir"
        with self.assertRaises(ValueError):
            self.transfer()

    def test_disk_full_or_existing_destination_preserves_source(self):
        with patch.object(transfer.shutil, "disk_usage") as usage:
            usage.return_value.free = 1
            with self.assertRaisesRegex(ValueError, "空间不足"):
                self.transfer().run()
        (self.work / "A").mkdir()
        with self.assertRaises(FileExistsError):
            self.transfer().run()
        self.assertEqual(snapshot(self.source), self.facts)

    def test_reopen_reuses_only_verified_files(self):
        checksum = transfer._checksum

        def fail_during_second_copy(stream, output=None):
            if output and Path(output.name).name == "02.mkv":
                output.write(b"partial")
                raise OSError("disconnect")
            return checksum(stream, output)

        with patch.object(transfer, "_checksum", side_effect=fail_during_second_copy), self.assertRaises(OSError):
            self.transfer().run()
        self.assertFalse((self.work / "A").exists())
        first = self.transfer().stage / self.targets["01.mkv"]
        original = first.stat().st_ino
        self.transfer().run()
        self.assertEqual((self.work / self.targets["01.mkv"]).stat().st_ino, original)
        self.transfer().verify()

    def test_resume_after_publish_without_completion_event(self):
        append = transfer._Receipt.append

        def crash_after_rename(receipt, event, **values):
            if event == "published":
                raise InterruptedError()
            append(receipt, event, **values)

        with patch.object(transfer._Receipt, "append", crash_after_rename), self.assertRaises(InterruptedError):
            self.transfer().run()
        self.assertTrue((self.work / "A").is_dir())
        self.assertFalse((self.work / "B").exists())
        with self.assertRaisesRegex(ValueError, "尚未全部完成"):
            self.transfer().cleanup()
        self.transfer().run()
        self.transfer().verify()

    def test_replaced_release_or_receipt_stops_cleanup(self):
        self.transfer().run()
        original = self.work / "A"
        original.rename(self.work / "old")
        original.mkdir()
        with self.assertRaisesRegex(ValueError, "目录已被替换"):
            self.transfer().cleanup()
        self.assertEqual(snapshot(self.source), self.facts)
        self.targets["02.mkv"] = "A/Disc/different.mkv"
        with self.assertRaisesRegex(ValueError, "收据与当前计划不符"):
            self.transfer().verify()
        with self.transfer().journal.open("ab") as stream:
            stream.write(b"{")
        self.targets["02.mkv"] = "A/Disc/02.mkv"
        with self.assertRaisesRegex(ValueError, "收据不完整"):
            self.transfer().cleanup()

    def test_changed_source_rejected_before_copy(self):
        (self.source / "02.mkv").write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "来源目录已变化"):
            self.transfer().run()
        self.assertFalse(self.work.exists())

    def test_cleanup_rejects_rewritten_receipt_before_deleting(self):
        job = self.transfer()
        job.run()
        contents = job.journal.read_bytes()
        job.journal.write_bytes(contents.replace(b'"source":', b'"src":', 1))
        with self.assertRaisesRegex(ValueError, "收据校验失败"):
            self.transfer().cleanup()
        self.assertEqual(snapshot(self.source), self.facts)

    def test_cleanup_rejects_concurrent_receipt_change(self):
        job = self.transfer()
        job.run()
        verify = job._verify

        def competing_write(record):
            verify(record)
            with job.journal.open("ab") as stream:
                stream.write(b"\n")

        with patch.object(job, "_verify", competing_write), self.assertRaisesRegex(ValueError, "收据已被替换或改写"):
            job.cleanup()
        self.assertEqual(snapshot(self.source), self.facts)

    def test_linked_receipt_lock_is_never_written(self):
        self.journal.mkdir()
        other = self.journal.parent / "foreign"
        other.write_bytes(b"")
        os.link(other, self.journal / ".nimda-catalog.lock")
        with self.assertRaisesRegex(ValueError, "不支持链接"):
            self.transfer().run()
        self.assertEqual(other.read_bytes(), b"")

    def test_resume_directory_cleanup_after_all_removed_markers(self):
        self.transfer().run()
        with patch.object(Path, "rmdir", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            self.transfer().cleanup()
        self.assertTrue(self.source.exists())
        self.assertEqual(self.transfer().cleanup()["removed"], 0)
        self.assertFalse(self.source.exists())

    def test_resume_preserves_replaced_empty_directory(self):
        self.transfer().run()
        with patch.object(Path, "rmdir", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            self.transfer().cleanup()
        folder = self.source / "BD"
        folder.rename(self.source / "previous")
        folder.mkdir()
        with self.assertRaisesRegex(ValueError, "目录已被替换"):
            self.transfer().cleanup()
        self.assertTrue(folder.is_dir())

    def test_reverify_every_target_before_removing_any_source(self):
        self.transfer().run()
        path = self.work / self.targets["BD/01.mkv"]
        original_time = path.stat().st_mtime_ns
        path.write_bytes(b"X" * path.stat().st_size)
        os.utime(path, ns=(original_time, original_time))
        with self.assertRaises(ValueError):
            self.transfer().cleanup()
        self.assertEqual(snapshot(self.source), self.facts)

    def test_resume_cleanup_never_deletes_an_external_replacement(self):
        self.transfer().run()
        append = transfer._Receipt.append

        def crash_after_removal(receipt, event, **values):
            if event == "removed":
                raise InterruptedError()
            append(receipt, event, **values)

        with patch.object(transfer._Receipt, "append", crash_after_removal), self.assertRaises(InterruptedError):
            self.transfer().cleanup()
        replacement = self.source / "01.mkv"
        self.assertFalse(replacement.exists())
        replacement.write_bytes(b"new file")
        with self.assertRaises(ValueError):
            self.transfer().cleanup()
        self.assertEqual(replacement.read_bytes(), b"new file")
        replacement.unlink()
        self.assertEqual(self.transfer().cleanup()["removed"], 2)
        self.assertFalse(self.source.exists())
        self.transfer().verify()


if __name__ == "__main__":
    unittest.main()
