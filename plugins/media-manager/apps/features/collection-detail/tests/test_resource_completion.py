from __future__ import annotations

from contextlib import ExitStack
import json
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from collection_detail import link_index, resource_completion, web
from directory_organizer.completion import CompletionStore
from directory_organizer.snapshots import path_key
from work_catalog_yaml.jp_tv.browse_settings import JpTvBrowseSettings
from work_catalog_yaml.yaml_io import dump_yaml_string


class ResourceCompletionTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.base = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.root = self.base / "media"
        self.work = self.root / "Series"
        self.release = self.work / "Custom"
        self.release.mkdir(parents=True)
        self.config = {"paths": {
            "resource_roots": [str(self.root)], "media_root": str(self.root),
            "resource_excludes": {str(self.root): ["Excluded"]},
            "shortcut_root": str(self.root / "Shortcuts"),
        }}
        self.db = self.base / "db"
        self.db.mkdir()
        settings = JpTvBrowseSettings(
            version=1, filesystem_root=self.db, resolved_default_readable=None,
            resolved_catalog_yaml_paths=(), enum_options={}, enum_labels={},
            enum_section_labels={}, app_features=(),
        )
        stack.enter_context(patch.object(link_index, "_feature_config", return_value=self.config))
        stack.enter_context(patch.object(resource_completion, "get_resolved_browse_settings", return_value=(settings, None)))
        stack.enter_context(patch.object(resource_completion, "feature_data_root", return_value=self.base / "organizer"))
        self.store = CompletionStore(self.base / "organizer/state/completed.json")

    def request(self, body, *, success=True):
        response = web._post_collection_detail_resource_libraries_completion_api.__wrapped__(body)
        payload = json.loads(response.body)
        self.assertEqual(response.status_code, 200 if success else 400, payload)
        self.assertEqual(payload["ok"], success)
        return payload

    def test_unbound_directory_and_legacy_state_use_one_revision_history(self):
        path = str(self.release)
        self.assertEqual(self.request({})["items"], [])
        preview = self.request({"path": path})
        self.assertTrue(preview["can_mark"])
        self.assertEqual(preview["bindings"], [])
        self.assertFalse(self.store.path.parent.exists())
        change = {"path": path, "completed": True, "expected": preview["expected"]}
        marked = self.request(change)
        self.assertTrue(marked["can_unmark"])
        self.assertTrue(self.store.get(self.release)["completion_marked"])
        unmarked = self.request({"path": path, "completed": False, "expected": marked["expected"]})
        self.assertFalse(unmarked["completion_marked"])
        self.assertEqual(self.request({})["items"], [{"path": path_key(self.release), "completion_marked": False}])
        before = self.store.path.read_bytes()
        self.request(change, success=False)  # An old preview cannot survive an ABA cycle.
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(list(self.release.iterdir()), [])

    def test_old_location_can_be_reviewed_without_authorizing_its_neighbors(self):
        old = self.base / "old"
        (old / "child").mkdir(parents=True)
        self.store.set(old, True)
        with patch.object(CompletionStore, "_source", side_effect=AssertionError("unexpected probe")):
            self.assertEqual(self.request({})["items"], [{"path": path_key(old), "completion_marked": True}])
            self.request({"path": str(old / "child")}, success=False)
        preview = self.request({"path": str(old)})
        self.assertTrue(preview["completion_marked"])
        self.request({"path": str(old), "completed": False, "expected": preview["expected"]})
        self.assertFalse(self.store.get(old)["completion_marked"])

    def test_offline_or_replaced_directory_never_adopts_or_drops_an_old_mark(self):
        self.store.set(self.release, True)
        path = str(self.release)
        before = self.store.path.read_bytes()
        preview = self.request({"path": path})
        self.release.rename(self.work / "Original")
        for replaced in (False, True):
            if replaced:
                self.release.mkdir()
            blocked = self.request({"path": path})
            self.assertTrue(blocked["issue"])
            self.assertFalse(blocked["can_unmark"] or blocked["can_mark"] or blocked["expected"])
            self.request({"path": path, "expected": preview["expected"], "completed": False}, success=False)
            self.assertEqual(self.store.path.read_bytes(), before)

    def test_custom_path_matches_only_saved_bindings_and_requires_current_review(self):
        db_file = self.db / "catalog.yaml"
        row = {"attributes": [
            {"type": "date", "data": {"start": "20990101", "end": "20990331"}},
            {"type": "country", "data": "japan"}, {"type": "name", "data": "Title"},
            {"type": "collection-type", "data": {
                "domain": "animation", "release_type": "tv", "path": "Series", "markers": [],
                "collectioned": [
                    {"press_format": "BDRip", "press_group": "Group", "press_path": "Custom"},
                    {"press_format": "DVD", "press_group": "Other", "press_path": "Other"},
                ],
            }},
        ]}
        db_file.write_text(dump_yaml_string([row]), encoding="utf-8")
        before = db_file.read_bytes()
        self.assertEqual(len(self.request({"path": str(self.work)})["bindings"]), 2)
        preview = self.request({"path": str(self.release)})
        self.assertEqual(preview["bindings"], [{
            "title": "Title", "press_path": "Custom", "press_format": "BDRip", "press_group": "Group",
        }])
        self.assertEqual(db_file.read_bytes(), before)
        db_file.write_text("[]", encoding="utf-8")
        self.request({"path": str(self.release), "completed": True, "expected": preview["expected"]}, success=False)
        self.assertFalse(self.store.path.exists())

    def test_invalid_or_excluded_targets_and_incomplete_changes_are_rejected(self):
        path = str(self.work)
        for target in ["", None, [], ".", str(self.root), str(self.root / "X" / ".." / "Series"),
                       str(self.root / "Excluded" / "Sub"), str(self.root / "Shortcuts" / "Sub"),
                       str(self.work / "A:stream"), str(self.work / "A."), str(self.db)]:
            with self.subTest(target=target):
                self.request({"path": target}, success=False)
        for body in [{"path": path, "completed": True}, {"path": path, "completed": True, "expected": "bad"},
                     {"path": path, "completed": 1, "expected": "bad"}, {"path": path, "force": True}]:
            self.request(body, success=False)
        self.assertFalse(self.store.path.parent.exists())

    def test_broken_catalog_does_not_clear_history_or_authorize_an_edit(self):
        self.store.set(self.release, True)
        path = str(self.release)
        before = self.store.path.read_bytes()
        preview = self.request({"path": path})
        (self.db / "catalog.yaml").write_text("[invalid", encoding="utf-8")
        response = web._post_collection_detail_resource_libraries_completion_api.__wrapped__({
            "path": path, "completed": False, "expected": preview["expected"],
        })
        self.assertEqual(response.status_code, 500)
        self.assertIn("YAML", json.loads(response.body)["error"])
        self.assertTrue(self.request({})["items"][0]["completion_marked"])
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_reparse_ancestor_blocks_inspection_before_child_is_probed(self):
        lstat = Path.lstat

        def reparse(path):
            if path == self.work:
                return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
            if path == self.release:
                self.fail("must not probe through a reparse point")
            return lstat(path)

        with patch.object(Path, "lstat", reparse):
            preview = self.request({"path": str(self.release)})
        self.assertTrue(preview["issue"])
        self.assertFalse(preview["can_mark"])

    def test_store_rechecks_directory_and_revision_after_lock_acquisition(self):
        first = self.store.review(self.release)
        self.release.rename(self.work / "Original")
        self.release.mkdir()
        with self.assertRaises(ValueError):
            self.store.set(self.release, True, expected=first["expected"])
        second = self.store.review(self.release)
        self.store.set(self.release, True)
        self.store.set(self.release, False)
        before = self.store.path.read_bytes()
        with self.assertRaises(ValueError):
            self.store.set(self.release, True, expected=second["expected"])
        self.assertEqual(self.store.path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
