"""Incremental summary cache must remain disposable and separate from the write path."""
from __future__ import annotations

from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from people_catalog import browse_index, inventory
from people_catalog.model import source_identity
from people_catalog.repository import PeopleRepository


class BrowseIndexTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = PeopleRepository(Path(temp.name) / "people")
        (self.repo.root / "db").mkdir(parents=True)
        self.a = self.put(1, "Alpha")
        self.b = self.put(2, "Bravo")
        self.cache = browse_index.cache_path(self.repo)
        self.restart()
        self.addCleanup(self.restart)

    def restart(self):
        inventory._browse_last = None
        inventory._last = None

    def put(self, number, name):
        identity = source_identity("bangumi", "person", number)
        self.repo.path(identity).write_text(json.dumps({
            "id": identity, "schema_version": 1, "name": name, "type": "person",
            "source_refs": [{"provider": "bangumi", "entity_type": "person", "external_id": str(number)}],
        }), encoding="utf-8")
        return identity

    def capture(self, **options):
        return inventory.capture(self.repo, browsing=True, **options)

    def test_restart_add_edit_delete_only_changed_records_opened(self):
        rows = self.capture()
        self.assertEqual(rows.index_stats["updated"], 2)
        self.restart()
        with patch.object(inventory, "_read_entry", side_effect=AssertionError), \
                patch.object(browse_index, "save", side_effect=AssertionError):
            warm = self.capture()
        self.assertEqual(warm.index_stats["reused"], 2)
        self.assertEqual(warm.summaries, rows.summaries)
        self.restart()
        before = self.repo.path(self.a).stat()
        self.put(1, "Delta")
        os.utime(self.repo.path(self.a), ns=(before.st_atime_ns, before.st_mtime_ns))
        added = self.put(3, "Charles")
        with patch.object(inventory, "_read_entry", wraps=inventory._read_entry) as reads:
            incremental = self.capture()
        self.assertEqual({call.args[0].stem for call in reads.call_args_list}, {self.a, added})
        self.assertEqual(incremental.summaries[self.a].name, "Delta")
        self.assertEqual(incremental.index_stats["reused"], 1)
        self.repo.path(self.b).unlink()
        self.restart()
        with patch.object(inventory, "_read_entry", side_effect=AssertionError):
            changed = self.capture()
        self.assertEqual(changed.index_stats["removed"], 1)
        self.restart()
        self.assertEqual(set(self.capture()), {self.a, added})

    def test_manual_rebuild_reparses_all_and_does_not_change_database(self):
        rows = self.capture()
        expected = inventory.versions(self.repo)
        with patch.object(inventory, "decode_entity", wraps=inventory.decode_entity) as decode:
            self.assertEqual(self.capture(rebuild=True).summaries, rows.summaries)
            self.assertEqual(decode.call_count, 2)
        self.assertEqual(inventory.versions(self.repo), expected)
        old = self.cache.read_bytes()
        with patch.object(browse_index, "atomic_write_bytes", side_effect=PermissionError), \
                self.assertRaisesRegex(ValueError, "无法保存"):
            self.capture(rebuild=True)
        self.assertEqual(self.cache.read_bytes(), old)
        self.repo.path(self.b).write_bytes(b"broken")
        with self.assertRaises(ValueError):
            self.capture(rebuild=True)
        self.assertEqual(self.cache.read_bytes(), old)

    def test_invalid_cache_recovery_and_failed_persist_warning(self):
        original = self.capture()
        self.cache.write_bytes(b"bad")
        self.restart()
        recovered = self.capture()
        self.assertIn("warning", recovered.index_stats)
        self.assertEqual(recovered.summaries, original.summaries)
        self.restart()
        self.assertEqual(self.capture().index_stats["reused"], 2)
        self.put(3, "C")
        self.restart()
        with patch.object(browse_index, "atomic_write_bytes", side_effect=OSError):
            memory = self.capture()
            self.assertFalse(memory.index_stats["persisted"])
            self.assertIn("warning", memory.index_stats)
        self.assertEqual(self.capture().index_stats["updated"], 1)

    def test_browse_cache_never_trusted_by_write_path(self):
        self.capture()
        stamps, rows = browse_index.load(self.repo, inventory.Summary, 100)
        rows[self.a] = replace(rows[self.a], sources=(), name="Incorrect")
        browse_index.save(self.repo, stamps, rows)
        self.restart()
        self.assertEqual(self.capture().summaries[self.a].name, "Incorrect")
        authoritative = inventory.capture(self.repo)
        self.assertTrue(authoritative.summaries[self.a].sources)
        self.assertEqual(authoritative.summaries[self.a].name, "Alpha")
        self.assertEqual(self.capture(rebuild=True).summaries, authoritative.summaries)

    def test_bounds_change_during_scan_and_cache_isolation(self):
        self.capture()
        with self.assertRaisesRegex(ValueError, "上限"):
            self.capture(maximum=1)
        with patch.object(inventory, "MAX_PEOPLE_BYTES", 10), self.assertRaisesRegex(ValueError, "上限"):
            self.capture()
        self.assertIsNone(browse_index.load(PeopleRepository(self.repo.root.parent / "elsewhere"),
                                            inventory.Summary, 100))
        before = self.cache.read_bytes()
        with patch.object(inventory, "_watch_directory", return_value=lambda: False), \
                self.assertRaisesRegex(ValueError, "变化"):
            self.capture(rebuild=True)
        self.assertEqual(self.cache.read_bytes(), before)

    def test_no_reliable_change_token_means_reread(self):
        self.capture()
        self.restart()
        stamps = {key: (self.repo.path(key).stat().st_size,) for key in (self.a, self.b)}
        with patch.object(browse_index, "snapshot", return_value=stamps):
            self.assertEqual(self.capture().index_stats["updated"], 2)
            self.restart()
            self.assertEqual(self.capture().index_stats["updated"], 2)


if __name__ == "__main__":
    unittest.main()
