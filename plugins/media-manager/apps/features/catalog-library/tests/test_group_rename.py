"""Registered edition renames against a disposable catalog and actual directories."""
from copy import deepcopy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from catalog_library import group_rename as rename, intake_inventory, playback, rename_links, service, title_rename
from catalog_library.ai_operations import _key
from collection_detail import link_index
from work_catalog_yaml.media_groups import default_media_group_registry_path
from work_catalog_yaml.yaml_io import dump_yaml_string, load_yaml
import test_catalog_library_providers as fixtures


class GroupRenameTests(unittest.TestCase):
    def setUp(self):
        fixtures.ProviderImportTest.setUp(self)
        workspace = self.root / "workspace"
        for name in ("config", "data"):
            (workspace / name).mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, MEDIA_MANAGER_WORKSPACE_ROOT=str(workspace),
                                     NIMDA_WORKSPACE_ROOT=str(workspace)))
        registry = default_media_group_registry_path()
        registry.parent.mkdir(parents=True)
        registry.write_text(json.dumps({
            "version": 1,
            "release_groups": [{"code": "JSUM", "kind": "release"}, {"code": "CALC", "kind": "release",
                                                                        "aliases": ["Cal-Chi"]}],
            "translation_groups": [], "catalog_only_groups": [], "combinations": [],
            "press_group_codes": ["JSUM", "CALC"],
        }), encoding="utf-8")
        self.media = self.root / "media"
        self.series = self.media / "Title"
        self.links = self.root / "links"
        self.source = self.series / "Title_DVDRip(CalChi)"
        self.target = self.series / "Title_DVDRip"
        (self.source / "Disc").mkdir(parents=True)
        (self.source / "empty").mkdir()
        self.video = self.source / "Disc/01.mkv"
        self.video.write_bytes(b"test")
        self.collection = self.record["attributes"][3]["data"]
        self.collection["path"] = self.series.as_posix()
        self.row = self.collection["collectioned"][0]
        self.row.update(press_format="DVDRip", press_group="CalChi", press_path=self.source.name, custom="kept")
        config = {"paths": {"media_root": str(self.media), "resource_roots": [str(self.media)],
                            "shortcut_root": str(self.links)}}
        self.enterContext(patch.object(link_index, "_feature_config", return_value=config))
        self.create_link = link_index._create_windows_shortcut
        self.read_links = link_index._windows_shortcut_targets
        self.create = self.enterContext(patch.object(link_index, "_create_windows_shortcut", side_effect=self._link))
        self.enterContext(patch.object(link_index, "_windows_shortcut_targets", side_effect=lambda paths: {
            str(path.resolve()): {"target_path": path.read_text(encoding="utf-8")} for path in paths
        }))
        self.refresh()

    @staticmethod
    def _link(path, target):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as stream:
            stream.write(str(target))

    def _owned_link(self):
        scope = (self.settings, self.key, [self.source.name])
        initial = intake_inventory.shortcut_preview(*scope)
        applied = intake_inventory.shortcut_apply(*scope, initial["plan_id"])
        return Path(applied["items"][0]["shortcut_path"])

    def _standard_title(self):
        self.source.rename(self.target)
        self.source = self.target
        (self.source / "Disc").rename(self.source / "Title_DVDRip_Disc")
        self.video = self.source / "Title_DVDRip_Disc/01.mkv"
        self.row.update(press_path=self.source.name, press_group="CALC")
        self.record.update(id="work_" + "a" * 32, schema_version=1)
        self.record["attributes"][0]["data"] = "Title"
        self.record["metadata"]["aliases"] = ["中文名", "New Title"]
        self.refresh()

    def test_title_rename_moves_standard_folders_only_and_repairs_playback(self):
        self._standard_title()
        identity = playback.resource_identity(self.work["press"][0])
        key = playback._hash(identity)
        entry = dict(identity=identity, assignments={"ep1": "Title_DVDRip_Disc/01.mkv"},
                     scan=playback._inventory(self.source), numbering_mode="local")
        self.record["local_playback"] = {"version": 1, "resources": {key: entry}, "selected_resource_key": key}
        self.refresh()
        old = self._owned_link()
        inode = self.video.stat().st_ino
        plan = title_rename.preview(self.settings, self.key, "New Title")
        links = rename_links.preview(self.settings, plan)
        self.assertTrue(self.video.exists())
        result = rename_links.apply(self.settings, plan, links)
        self.assertEqual(result["shortcuts"]["status"], "verified", result)
        self.assertFalse(old.exists())
        folder = self.media / "New Title/New Title_DVDRip"
        self.assertTrue((folder / "empty").is_dir())
        self.assertEqual((folder / "New Title_DVDRip_Disc/01.mkv").stat().st_ino, inode)
        saved = load_yaml(self.file)[0]
        self.assertEqual(saved["id"], self.key)
        self.assertEqual(saved["metadata"]["aliases"], ["中文名", "Title"])
        state = saved["local_playback"]
        item = state["resources"][state["selected_resource_key"]]
        self.assertEqual(item["assignments"]["ep1"], "New Title_DVDRip_Disc/01.mkv")
        self.assertEqual(item["scan"]["files"][0]["relative_path"], item["assignments"]["ep1"])
        self.assertEqual(item["scan"]["root_path"], str(folder))

    def test_title_rename_rejects_conflicts_shared_directory_or_stale_plan(self):
        self._standard_title()
        for name in ("../escape", "NUL", "a/b"):
            with self.assertRaises(ValueError):
                title_rename.preview(self.settings, self.key, name)
        (self.media / "Other").mkdir()
        with self.assertRaisesRegex(ValueError, "已存在"):
            title_rename.preview(self.settings, self.key, "Other")
        plan = title_rename.preview(self.settings, self.key, "New Title")
        self.video.write_bytes(b"updated")
        with self.assertRaisesRegex(ValueError, "变化"):
            title_rename.apply(self.settings, plan)
        self._share_series()
        with self.assertRaisesRegex(ValueError, "共用"):
            title_rename.preview(self.settings, self.key, "New Title")
        self.assertTrue(self.video.exists())

    def test_case_only_title_stages_never_lengthen_nested_paths(self):
        self._standard_title()
        plan = title_rename.preview(self.settings, self.key, "TITLE")
        with patch.object(rename, "_rename", wraps=rename._rename) as move:
            title_rename.apply(self.settings, plan)
        # A longer staging path can make even the rollback snapshot fail at MAX_PATH.
        self.assertEqual(move.call_count, 6)
        for staged, final in zip(move.call_args_list[::2], move.call_args_list[1::2]):
            original, temporary, _ = staged.args
            self.assertEqual(temporary.parent, original.parent)
            self.assertLessEqual(len(temporary.name), len(original.name))
            self.assertEqual(final.args[0], temporary)
        self.assertEqual((self.media / "TITLE/TITLE_DVDRip/TITLE_DVDRip_Disc/01.mkv").read_bytes(), b"test")

    def test_case_only_group_rollback_does_not_lengthen_media_paths(self):
        plan = self.plan(self.source.name.lower())
        with patch.object(rename, "_rename", wraps=rename._rename) as move, \
                patch.object(service, "apply_edits", side_effect=OSError("save failed")):
            with self.assertRaisesRegex(OSError, "save failed"):
                rename.apply(self.settings, plan)
        self.assertEqual(move.call_count, 4)
        for step in move.call_args_list:
            self.assertLessEqual(len(step.args[1].name), len(self.source.name))
        self.assertEqual([p.name for p in self.series.iterdir()], [self.source.name])
        self.assertEqual(self.video.read_bytes(), b"test")

    def test_case_only_group_failure_on_second_move_restores_staged_directory(self):
        plan = self.plan(self.source.name.lower())
        move = rename._rename

        def fail_second(source, target, guard):
            if target.name == self.source.name.lower():
                raise OSError("second move failed")
            return move(source, target, guard)

        with patch.object(rename, "_rename", side_effect=fail_second):
            with self.assertRaisesRegex(OSError, "second move failed"):
                rename.apply(self.settings, plan)
        self.assertEqual([p.name for p in self.series.iterdir()], [self.source.name])
        self.assertEqual(self.video.read_bytes(), b"test")

    def test_title_rename_database_failure_reverses_nested_case_changes(self):
        self._standard_title()
        old = self._owned_link()
        plan = title_rename.preview(self.settings, self.key, "TITLE")
        links = rename_links.preview(self.settings, plan)
        with patch.object(service, "apply_edits", side_effect=ValueError("reject")):
            with self.assertRaisesRegex(ValueError, "reject"):
                rename_links.apply(self.settings, plan, links)
        self.assertEqual([p.name for p in self.media.iterdir()], ["Title"])
        self.assertEqual(self.video.read_bytes(), b"test")
        self.assertTrue(old.exists())

    def refresh(self):
        self.file.write_text(dump_yaml_string([self.record]), encoding="utf-8")
        self.work = service._records(self.settings)[0]
        self.key = _key(self.work)

    def plan(self, target=None, group="CALC"):
        return rename.preview(self.settings, self.key, self.source.name, target or self.target.name, group)

    def _share_series(self, path="Title 2_DVDRip", letter="b"):
        sibling = deepcopy(self.record)
        sibling["id"] = "work_" + letter * 32
        sibling["attributes"][0]["data"] = "Title 2"
        sibling["attributes"][3]["data"]["collectioned"][0].update(press_group="JSUM", press_path=path)
        self.file.write_text(dump_yaml_string([self.record, sibling]), encoding="utf-8")
        return sibling

    def test_shared_root_blocks_old_and_new_sibling_paths_and_subdirectories(self):
        for path in (self.source.name, self.target.name, self.source.name + "/Disc", self.target.name + "/Bonus"):
            self._share_series(path)
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "重叠"):
                self.plan()
        self.assertTrue(self.video.exists())
        self.assertFalse(self.target.exists())

    def test_shared_owners_are_bound_and_paths_rechecked_at_commit(self):
        sibling = self._share_series()
        plan = self.plan()
        self.assertEqual(plan["shared_owners"], [sibling["id"]])
        self._share_series(letter="c")
        with self.assertRaisesRegex(ValueError, "已变化"):
            rename.apply(self.settings, plan)
        self._share_series(path=self.target.name + "/Disc")
        with self.assertRaisesRegex(ValueError, "重叠"):
            rename.apply(self.settings, plan)
        self.assertTrue(self.video.exists())
        self.assertFalse(self.target.exists())

    def test_shared_root_normalization_creates_missing_link_for_older_group(self):
        self.record["id"] = "work_" + "a" * 32
        self.source.rename(self.target)
        self.source, self.target = self.target, self.series / "Title_DVDRip(CALC)"
        self.row.update(press_path=self.source.name, press_group="CALC")
        self.refresh()
        sibling = self._share_series()
        plan = self.plan()
        self.assertEqual(plan["old_shortcut"], plan["new_shortcut"])
        self.assertFalse(self.links.exists())
        self.assertFalse(rename_links._receipts(self.settings)[0].exists())
        links = rename_links.preview(self.settings, plan)
        self.assertEqual(links["action"], "create")
        saved = rename_links.apply(self.settings, plan, links)
        self.assertEqual(saved["shortcuts"]["status"], "verified", saved["shortcuts"])
        self.assertEqual(Path(Path(saved["new_shortcut"]).read_text(encoding="utf-8")), self.target)
        self.assertEqual(load_yaml(self.file)[1], sibling)
        self.create.assert_called_once()

    def test_rename_preserves_playback_files_history_and_other_fields(self):
        identity = playback.resource_identity(self.work["press"][0])
        key = playback._hash(identity)
        cached = playback._inventory(self.source)
        entry = dict(identity=identity, assignments={"ep1": "Disc/01.mkv"}, scan=cached, numbering_mode="continuous")
        self.record["local_playback"] = {"version": 1, "resources": {key: entry}, "selected_resource_key": key}
        self.refresh()
        before = self.file.read_bytes()
        inode = self.source.stat().st_ino
        plan = self.plan()
        self.assertEqual(self.file.read_bytes(), before)
        self.assertFalse(self.target.exists())
        self.assertEqual(plan["old_ref"]["press_key"], self.work["press"][0]["press_key"])
        result = rename.apply(self.settings, plan)
        self.assertTrue(result["db_committed"])
        self.assertTrue(result["writes"][0]["history_name"])
        self.assertEqual(result["old_ref"], plan["old_ref"])
        self.assertNotEqual(result["old_ref"], result["new_ref"])
        self.assertFalse(self.links.exists())
        current = service._records(self.settings)[0]
        self.assertEqual(result["work_key"], _key(current))
        self.assertEqual(result["new_ref"]["press_key"], current["press"][0]["press_key"])
        self.assertEqual(result["saved_ref"], current["ref"])
        self.assertEqual(result["new_press"], current["press"][0])
        self.assertEqual(inode, self.target.stat().st_ino)
        self.assertFalse(self.source.exists())
        self.assertEqual((self.target / "Disc/01.mkv").read_bytes(), b"test")
        self.assertTrue((self.target / "empty").is_dir())
        saved = load_yaml(self.file)[0]
        self.assertEqual(saved["metadata"], self.record["metadata"])
        self.assertEqual(saved["attributes"][3]["data"]["collectioned"][0],
                         {**self.row, "press_group": "CALC", "press_path": self.target.name})
        state = saved["local_playback"]
        new_key = playback._hash(playback.resource_identity(result["new_press"]))
        self.assertNotIn(key, state["resources"])
        self.assertEqual(state["selected_resource_key"], new_key)
        updated = state["resources"][new_key]
        self.assertEqual(updated["numbering_mode"], "continuous")
        self.assertEqual(updated["assignments"], entry["assignments"])
        self.assertEqual(updated["scan"]["root_path"], str(self.target))
        events = [json.loads(row) for row in Path(result["receipt_path"]).read_bytes().splitlines()]
        self.assertEqual(events[-1]["event"], "rename-complete")

    def test_subcollection_and_case_only_rename(self):
        self.collection["continuations"] = [{"collectioned": [self.row], "title": "番外", "custom": True}]
        self.collection["collectioned"] = [{"press_path": "Main", "press_format": "BDRip", "press_group": "VCB"}]
        self.refresh()
        plan = self.plan(self.source.name.upper())
        self.assertEqual(plan["new_press"]["segment"], "continuation")
        rename.apply(self.settings, plan)
        self.assertEqual([p.name for p in self.series.iterdir()], [self.source.name.upper()])
        saved = load_yaml(self.file)[0]["attributes"][3]["data"]
        self.assertEqual(saved["collectioned"], self.collection["collectioned"])
        self.assertTrue(saved["continuations"][0]["custom"])
        self.assertEqual(saved["continuations"][0]["collectioned"][0]["press_group"], "CALC")

    def test_same_group_different_path_preserves_shortcut_key(self):
        self.row["press_group"] = "JSUM"
        self.refresh()
        plan = self.plan(group="JSUM")
        self.assertEqual(plan["new_ref"], plan["old_ref"])
        self.assertEqual(plan["new_shortcut"], plan["old_shortcut"])
        rename.apply(self.settings, plan)
        self.assertTrue(self.target.exists())

    def test_only_group_changes_without_directory_move(self):
        inode = self.source.stat().st_ino
        with self.assertRaisesRegex(ValueError, "未登记"):
            self.plan(group="MISSING")
        result = rename.apply(self.settings, self.plan(self.source.name, group="Cal-Chi"))
        self.assertEqual(result["new_press"]["press_group"], "CALC")
        self.assertEqual(self.source.stat().st_ino, inode)

    def test_rejects_path_escape_nested_bound_or_duplicate_and_occupied_targets(self):
        for name in ("../escape", r"N:\release", "a/b", "NUL", ".intake-test", "invalid."):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.plan(name)
        for name in [self.source.name, self.source.name + "/Disc", self.target.name]:
            self.collection["collectioned"] = [self.row, {**self.row, "press_group": "OTHER", "press_path": name}]
            self.refresh()
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.plan()
        self.collection["collectioned"] = [self.row]
        self.refresh()
        plan = self.plan()
        self.target.mkdir()
        with self.assertRaises(ValueError):
            rename.apply(self.settings, plan)
        self.assertTrue(self.video.exists())
        self.assertEqual(list(self.target.iterdir()), [])

    def test_blocks_completed_directory_and_mark_unmark_cycle(self):
        original = self.plan()
        for path in [self.source, self.series, self.video.parent]:
            rename._completion().set(path, True)
            with self.subTest(directory=path), self.assertRaisesRegex(ValueError, "整理完成"):
                self.plan()
            rename._completion().set(path, False)
        with self.assertRaisesRegex(ValueError, "已变化"):
            rename.apply(self.settings, original)

    def test_media_database_and_plan_changes_block_rename(self):
        plan = self.plan()
        edited = deepcopy(plan)
        edited["new_path"] = "mismatch"
        with self.assertRaises(ValueError):
            rename.apply(self.settings, edited)
        self.video.write_bytes(b"different")
        with self.assertRaises(ValueError):
            rename.apply(self.settings, plan)
        plan = self.plan()
        self.record["metadata"]["summary"] = "later correction"
        self.refresh()
        with self.assertRaises(ValueError):
            rename.apply(self.settings, plan)
        self.assertTrue(self.video.exists())

    def test_save_failure_rolls_back_case_only_and_regular_renames(self):
        for name in (self.target.name, self.source.name.lower()):
            with self.subTest(name=name), patch.object(service, "apply_edits", side_effect=OSError("save failed")):
                with self.assertRaisesRegex(OSError, "save failed"):
                    rename.apply(self.settings, self.plan(name))
                self.assertEqual([p.name for p in self.series.iterdir()], [self.source.name])
                self.assertEqual(self.video.read_bytes(), b"test")

    def test_rollback_never_overwrites_a_new_original_directory(self):
        def fail(*args, **kwargs):
            self.source.mkdir()
            raise OSError("save failed")

        with patch.object(service, "apply_edits", side_effect=fail), self.assertRaisesRegex(ValueError, "回滚"):
            rename.apply(self.settings, self.plan())
        self.assertEqual(list(self.source.iterdir()), [])
        self.assertEqual((self.target / "Disc/01.mkv").read_bytes(), b"test")

    def test_uncertain_database_commit_preserves_new_location(self):
        error = RuntimeError("uncertain")
        error.db_committed = None
        with patch.object(service, "apply_edits", side_effect=error), self.assertRaisesRegex(ValueError, "提交状态"):
            rename.apply(self.settings, self.plan())
        self.assertFalse(self.source.exists())
        self.assertEqual((self.target / "Disc/01.mkv").read_bytes(), b"test")

    def test_managed_link_renamed_and_backed_up_without_touching_a_peer(self):
        old = self._owned_link()
        before = old.read_bytes()
        peer = old.with_name("peer.lnk")
        peer.write_text("private", encoding="utf-8")
        plan = self.plan()
        links = rename_links.preview(self.settings, plan)
        self.assertEqual(links["action"], "replace")
        self.assertEqual(old.read_bytes(), before)
        result = rename_links.apply(self.settings, plan, links)
        self.assertEqual(result["shortcuts"]["status"], "verified", result["shortcuts"])
        self.assertEqual(peer.read_text(encoding="utf-8"), "private")
        folder = Path(result["shortcuts"]["backup_path"])
        self.assertEqual((folder / "old.lnk.bak").read_bytes(), before)
        self.assertFalse(old.exists())
        new = Path(result["new_shortcut"])
        self.assertEqual(Path(new.read_text(encoding="utf-8")), self.target)
        _, data, _ = rename_links._receipts(self.settings)
        self.assertEqual([Path(row["shortcut_path"]) for row in data["items"]], [new])

    def test_same_logical_name_is_rebuilt_for_new_target(self):
        self.row["press_group"] = "JSUM"
        self.refresh()
        old = self._owned_link()
        plan = self.plan(group="JSUM")
        result = rename_links.apply(self.settings, plan, rename_links.preview(self.settings, plan))
        self.assertEqual(result["shortcuts"]["status"], "verified", result["shortcuts"])
        self.assertEqual(Path(old.read_text(encoding="utf-8")), self.target)
        self.assertEqual(self.create.call_count, 2)

    def test_create_missing_link_and_never_adopt_an_unmanaged_one(self):
        plan = self.plan()
        links = rename_links.preview(self.settings, plan)
        self.assertEqual(links["action"], "create")
        old = Path(plan["old_shortcut"])
        self._link(old, self.source)
        with self.assertRaisesRegex(ValueError, "没有受管凭据"):
            rename_links.apply(self.settings, plan, links)
        old.unlink()
        result = rename_links.apply(self.settings, plan, links)
        self.assertEqual(result["shortcuts"]["status"], "verified", result["shortcuts"])

    def test_old_link_changed_or_output_occupied_blocks_before_database_write(self):
        old = self._owned_link()
        before = self.file.read_bytes()
        plan = self.plan()
        links = rename_links.preview(self.settings, plan)
        new = Path(plan["new_shortcut"])
        self._link(new, "occupied")
        with self.assertRaisesRegex(ValueError, "已占用"):
            rename_links.apply(self.settings, plan, links)
        new.unlink()
        old.write_text("other", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "凭据"):
            rename_links.apply(self.settings, plan, links)
        self.assertEqual(self.file.read_bytes(), before)
        self.assertTrue(self.source.exists())
        self.assertEqual(old.read_text(encoding="utf-8"), "other")

    def test_creation_failure_reports_database_commit_and_retains_predecessor(self):
        old = self._owned_link()
        self.create.side_effect = OSError("occupied")
        plan = self.plan()
        result = rename_links.apply(self.settings, plan, rename_links.preview(self.settings, plan))
        self.assertTrue(result["db_committed"])
        self.assertEqual(result["shortcuts"]["status"], "blocked")
        self.assertIn("勿重复改名", result["shortcuts"]["next"])
        self.assertEqual(Path(old.read_text(encoding="utf-8")), self.source)
        self.assertTrue(self.target.exists())

    def test_post_commit_concurrent_link_edit_is_not_overwritten(self):
        self.row["press_group"] = "JSUM"
        self.refresh()
        old = self._owned_link()
        plan = self.plan(group="JSUM")
        actual = rename.apply

        def change_link(*args):
            result = actual(*args)
            old.write_text("new owner", encoding="utf-8")
            return result

        with patch.object(rename, "apply", side_effect=change_link):
            result = rename_links.apply(self.settings, plan, rename_links.preview(self.settings, plan))
        self.assertTrue(result["db_committed"])
        self.assertEqual(result["shortcuts"]["status"], "blocked")
        self.assertEqual(old.read_text(encoding="utf-8"), "new owner")

    @unittest.skipUnless(os.name == "nt", "Windows .lnk integration")
    def test_windows_managed_links_replaced_then_retargeted_in_place(self):
        self.record["id"] = "work_" + "f" * 32
        self.refresh()
        with patch.object(link_index, "_create_windows_shortcut", self.create_link), \
             patch.object(link_index, "_windows_shortcut_targets", self.read_links):
            old = self._owned_link()
            plan = self.plan()
            saved = rename_links.apply(self.settings, plan, rename_links.preview(self.settings, plan))
            self.assertEqual(saved["shortcuts"]["status"], "verified", saved["shortcuts"])
            self.assertFalse(old.exists())
            new = Path(saved["new_shortcut"])
            self.source, self.target = self.target, self.series / "Title_DVDRip(CALC)"
            plan = self.plan()
            saved = rename_links.apply(self.settings, plan, rename_links.preview(self.settings, plan))
            self.assertEqual(saved["shortcuts"]["status"], "verified", saved["shortcuts"])
            self.assertEqual(Path(saved["new_shortcut"]), new)
            self.assertEqual(Path(self.read_links([new])[str(new.resolve())]["target_path"]), self.target)


if __name__ == "__main__":
    unittest.main()
