"""Disk and shortcut intake checks confined to a temporary catalog and fake links."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from catalog_library import intake_inventory as intake, service
from catalog_library.ai_operations import _key
from collection_detail import link_index
from work_catalog_yaml.yaml_io import dump_yaml_string
import test_catalog_library_providers as fixtures


class IntakeInventoryTests(unittest.TestCase):
    def setUp(self):
        fixtures.ProviderImportTest.setUp(self)
        self.media = self.root / "media"
        self.other = self.root / "other"
        self.finish = self.root / "finish"
        self.series = self.media / "Series"
        self.target = self.series / "Keep_BDRip"
        for path in (self.target, self.other, self.finish):
            path.mkdir(parents=True)
        self.collection = self.record["attributes"][3]["data"]
        self.collection["path"] = self.series.as_posix()
        self.refresh()
        config = {"paths": {"media_root": str(self.media), "resource_roots": [str(self.media), str(self.other)],
                            "shortcut_root": str(self.finish)}}
        for target, value in (("_feature_config", config), ("_link_index_db_path", self.root / "index.yaml"),
                              ("feature_data_root", self.root / "feature")):
            self.enterContext(patch.object(link_index, target, return_value=value))
        self.enterContext(patch.object(link_index, "_windows_shortcut_targets", side_effect=lambda paths: {
            str(path.resolve()): {"target_path": path.read_text(encoding="utf-8")} for path in paths
        }))
        self.enterContext(patch.object(intake.shutil, "disk_usage", side_effect=lambda path:
                                      SimpleNamespace(free=1000 if Path(path) == self.other else 500)))
        self.create = self.enterContext(patch.object(link_index, "_create_windows_shortcut", side_effect=self.link))

    def refresh(self):
        self.file.write_text(dump_yaml_string([self.record]), encoding="utf-8")
        self.work_key = _key(service._records(self.settings)[0])

    @staticmethod
    def link(path, target):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(target), encoding="utf-8")

    def test_bound_root_and_version_take_priority_over_free_space(self):
        before = self.file.read_bytes()
        inventory = intake.inventory(self.settings, self.work_key)
        self.assertEqual(inventory["work_path"], str(self.series))
        self.assertEqual(inventory["recommended_root"], str(self.media))
        self.assertEqual(intake.root_owners(self.settings, self.series), [self.work_key])
        self.assertEqual([row["eligible"] for row in inventory["roots"]], [True, False])
        version, = inventory["versions"]
        self.assertEqual(version["press_group"], "VCB")
        self.assertEqual(version["state"], "both")
        self.assertEqual(version["resolved_path"], str(self.target))
        self.assertEqual(version["shortcut"]["status"], "planned")
        self.assertEqual(intake.inventory(self.settings, self.work_key, required_bytes=501)["recommended_root"], "")
        self.assertEqual(before, self.file.read_bytes())
        self.create.assert_not_called()

    def test_shared_root_returns_sorted_siblings_and_excludes_selected_work(self):
        self.record["id"] = "work_" + "c" * 32
        siblings = []
        for letter in ("b", "a"):
            sibling = deepcopy(self.record)
            sibling["id"] = "work_" + letter * 32
            sibling["attributes"][0]["data"] = "Sibling " + letter
            sibling["attributes"][3]["data"].update(path="Series", collectioned=[
                {"press_format": "BDRip", "press_group": "VCB", "press_path": "Keep_BDRip_" + letter}
            ])
            siblings.append(sibling)
        self.file.write_text(dump_yaml_string([self.record, *siblings]), encoding="utf-8")
        before = self.file.read_bytes()
        owners = intake.shared_root_owners(self.settings, self.series, self.record["id"],
                                           ["Keep_BDRip", "Keep_BDRip(VCB)"])
        self.assertEqual(owners, (siblings[1]["id"], siblings[0]["id"]))
        self.assertEqual(before, self.file.read_bytes())
        self.create.assert_not_called()

    def test_shared_root_blocks_overlapping_sibling_editions_even_if_missing(self):
        self.collection["collectioned"] = []
        self.collection["continuations"] = [{"title": "Extra", "collectioned": [
            {"press_format": "BDRip", "press_group": "VCB", "press_path": "Offline/Disc"}
        ]}]
        self.refresh()
        for path in ("Offline", "OFFLINE\\disc", "offline/disc/subtitle"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "收集路径重叠"):
                intake.shared_root_owners(self.settings, self.series, "other", ["Safe", path])
        self.assertEqual(intake.shared_root_owners(self.settings, self.series, "other", ["Offline/Disc2"]),
                         (self.work_key,))

    def test_shared_root_rejects_ancestors_and_overlapping_nested_work_roots(self):
        for path in (self.media, self.series / "New", self.series / "New" / "Sub"):
            self.collection["path"] = path.as_posix()
            self.refresh()
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "总目录重叠"):
                intake.shared_root_owners(self.settings, self.series, "other", ["New"])
        self.assertEqual(intake.shared_root_owners(self.settings, self.series, "other", ["New2"]), ())

    def test_shared_root_requires_safe_relative_version_paths(self):
        for value in ([], "Single", [""], ["../Keep"], ["C:/Keep"], ["Keep."]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                intake.shared_root_owners(self.settings, self.series, "other", value)

    def test_copy_source_cannot_overlap_existing_works_resource_roots_or_shortcut_tree(self):
        source = self.other / "download"
        source.mkdir()
        (self.finish / "year").mkdir()
        intake.check_source(self.settings, source)
        for path in (self.root, self.media, self.other, self.series, self.target, self.finish,
                     self.finish / "year", self.file, self.root / "missing"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                intake.check_source(self.settings, path)
        # A newly registered work inside the downloads folder blocks cleanup,
        # even if the registered folder is currently missing on disk.
        self.collection["path"] = (source / "protected").as_posix()
        self.refresh()
        with self.assertRaisesRegex(ValueError, "已登记作品"):
            intake.check_source(self.settings, source)

    def test_unbound_recommends_space_but_flags_unregistered_directories(self):
        self.collection.update(path="", collectioned=[])
        self.refresh()
        self.assertEqual(intake.inventory(self.settings, self.work_key)["recommended_root"], str(self.other))
        (self.media / "Local title").mkdir()
        found = intake.inventory(self.settings, self.work_key)
        self.assertEqual(found["recommended_root"], str(self.media))
        self.assertEqual(found["same_name_directories"][0]["owners"], [])
        (self.other / "Local title").mkdir()
        self.assertEqual(intake.inventory(self.settings, self.work_key)["recommended_root"], "")

    def test_missing_outside_and_duplicate_bindings_block_automatic_shortcuts(self):
        self.collection["collectioned"] *= 2
        self.refresh()
        with self.assertRaises(ValueError):
            intake.shortcut_preview(self.settings, self.work_key, ["Keep_BDRip"])
        self.collection["collectioned"] = self.collection["collectioned"][:1]
        for root, status in ((self.media / "missing", "db-only"), (self.db, "invalid")):
            self.collection["path"] = root.as_posix()
            self.refresh()
            state = intake.inventory(self.settings, self.work_key)
            self.assertEqual(state["work_state"], status)
            self.assertEqual(state["recommended_root"], "")
            with self.assertRaises(ValueError):
                intake.shortcut_preview(self.settings, self.work_key, ["Keep_BDRip"])
        self.create.assert_not_called()

    def test_unavailable_target_reports_old_link_without_verifying_it(self):
        self.collection["path"] = (self.media / "gone").as_posix()
        self.refresh()
        version, = intake.inventory(self.settings, self.work_key)["versions"]
        self.assertEqual(version["state"], "db-only")
        self.link(Path(version["shortcut"]["shortcut_path"]), self.target)
        version, = intake.inventory(self.settings, self.work_key)["versions"]
        self.assertEqual(version["shortcut"]["status"], "skipped")
        self.assertEqual(version["shortcut"]["actual_target"], str(self.target))
        with self.assertRaises(ValueError):
            intake.verify_shortcuts(self.settings, self.work_key, ["Keep_BDRip"])

    def test_exact_shortcut_and_retarget_detection(self):
        (self.series / "Separate").mkdir()
        self.collection["collectioned"].append({"press_format": "BDRip", "press_group": "Other",
                                                "press_path": "Separate"})
        self.refresh()
        selection = (self.settings, self.work_key, ["Keep_BDRip"])
        plan = intake.shortcut_preview(*selection)
        self.assertEqual(plan["status"], "ready")
        self.assertEqual(plan["creatable"], 1)
        self.assertEqual(plan["plan_id"], intake.shortcut_preview(*selection)["plan_id"])
        created = intake.shortcut_apply(*selection, plan["plan_id"])
        self.assertEqual(created["status"], "verified")
        self.assertEqual(created["created"], 1)
        self.assertNotEqual(plan["plan_id"], created["plan_id"])
        self.assertEqual(created["plan_id"], intake.shortcut_preview(*selection)["plan_id"])
        self.create.assert_called_once()
        self.assertEqual(intake.shortcut_apply(*selection, created["plan_id"])["created"], 0)
        path = Path(plan["items"][0]["shortcut_path"])
        self.assertEqual(path.read_text(encoding="utf-8"), str(self.target))
        self.link(path, self.series / "Separate")
        with self.assertRaises(ValueError):
            intake.verify_shortcuts(*selection)
        with self.assertRaises(ValueError):
            intake.shortcut_apply(*selection, plan["plan_id"])
        self.assertEqual(path.read_text(encoding="utf-8"), str(self.series / "Separate"))
        self.create.assert_called_once()

    def test_multiple_resolutions_require_distinct_shortcut_names(self):
        (self.series / "Separate").mkdir()
        version = {"press_format": "BDRip", "press_group": "VCB", "press_path": "Separate"}
        self.collection["collectioned"].append(version)
        self.refresh()
        for paths in (["Separate"], ["Keep_BDRip", "Separate"]):
            plan = intake.shortcut_preview(self.settings, self.work_key, paths)
            self.assertEqual(plan["status"], "blocked")
            with self.assertRaises(ValueError):
                intake.shortcut_apply(self.settings, self.work_key, paths, plan["plan_id"])
        self.create.assert_not_called()
        version["press_format"] = "BDRip 720p"
        self.refresh()
        selection = self.settings, self.work_key, ["Keep_BDRip", "Separate"]
        plan = intake.shortcut_preview(*selection)
        self.assertEqual(plan["creatable"], 2)
        self.assertEqual(intake.shortcut_apply(*selection, plan["plan_id"])["status"], "verified")


if __name__ == "__main__":
    unittest.main()
