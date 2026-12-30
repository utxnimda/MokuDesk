"""A derived, reusable year view never changes the source albums or old links."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from image_manager import service, year_index
from work_catalog_yaml.storage.windows_shortcuts import windows_shortcut_targets


class YearIndexTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.media = root / "Images"
        self.db = root / "workspace" / "data"
        self.links = root / "LinkImage"
        self.enterContext(patch.object(service, "feature_data_root", return_value=self.db))
        self.enterContext(patch.object(year_index, "workspace_root", return_value=self.db.parent))
        self.enterContext(patch.object(year_index, "_root", return_value=self.links))
        self.snapshot = service.list_albums({})

    def register(self, title="Summer", release="2021-05-07", **extra):
        target = self.media / f"Book {len(self.snapshot['albums'])} 🍵"
        target.mkdir(parents=True)
        row = dict(title=title, releaseDate=release, directory=str(target),
                   variants=[{"path": str(target)}], **extra)
        self.snapshot = service.save({"revision": self.snapshot["revision"], "album": row})
        return target

    def generate(self):
        return year_index.generate({"revision": self.snapshot["revision"]})

    def test_preview_is_read_only_and_names_are_bounded(self):
        target = self.register("River / Night", "2022.11", issue="16", yearLink=str(self.media / "old.lnk"))
        self.register("River _ Night", "202211", issue="#16")
        self.register("..\\../../escape", "2022-02-31")
        self.register("CON", "")
        self.register("あ" * 490, "2024")
        plan = year_index.preview({})
        first, second, unknown, reserved, long = plan["items"]
        self.assertEqual(plan["pending"], 5)
        self.assertEqual(first["target"], str(target))
        self.assertEqual(Path(first["link"]), self.links / "[2022]" / "[202211] River _ Night #16.lnk")
        self.assertTrue(second["link"].endswith("#16 (2).lnk"))
        self.assertEqual(Path(unknown["link"]).parent, self.links / "[年份未知]")
        self.assertTrue(reserved["link"].endswith("_CON.lnk"))
        self.assertLess(len(Path(long["link"]).name), 200)
        self.assertFalse(self.links.exists())
        self.assertFalse((self.media / "old.lnk").exists())
        self.assertEqual(self.snapshot, service.list_albums({}))

    def test_no_free_path_parameters_or_output_overlap(self):
        target = self.register()
        for method in (year_index.preview, year_index.generate):
            with self.assertRaises(ValueError):
                method({"root": str(self.media), "revision": self.snapshot["revision"]})
        for path in (self.media, target / "index", self.db):
            with patch.object(year_index, "_root", return_value=path), self.assertRaisesRegex(ValueError, "重叠"):
                year_index.preview({})

    def test_reparse_in_year_folder_is_skipped_before_probing_child(self):
        self.register()
        self.links.mkdir()
        year = self.links / "[2021]"
        original = Path.lstat

        def metadata(path):
            if path == year:
                return SimpleNamespace(st_mode=0o40755, st_file_attributes=0x400)
            if path.parent == year:
                self.fail("probed a redirected child")
            return original(path)

        with patch.object(Path, "lstat", metadata):
            plan = year_index.preview({})
        self.assertEqual(plan["skipped"], 1)
        self.assertIn("联接", plan["items"][0]["reason"])

    @unittest.skipUnless(os.name == "nt", "Windows .lnk")
    def test_real_links_are_reusable_and_conflicts_preserved(self):
        first = self.register()
        other = self.register("空の本", "")
        self.register("Missing").rmdir()
        self.register("Conflict")
        conflict = self.links / "[2021]" / "[20210507] Conflict.lnk"
        conflict.parent.mkdir(parents=True)
        conflict.write_bytes(b"do not touch")
        result = self.generate()
        self.assertEqual((result["created"], result["skipped"], result["pending"]), (2, 2, 0), result)
        links = [Path(row["link"]) for row in result["items"] if row["status"] == "created"]
        targets = windows_shortcut_targets(links)
        self.assertEqual([targets[str(link)]["target_path"] for link in links], [str(first), str(other)])
        with patch.object(year_index, "stage_windows_shortcuts") as stage:
            repeat = self.generate()
            stage.assert_not_called()
        self.assertEqual((repeat["created"], repeat["existing"], repeat["skipped"]), (0, 2, 2), repeat)
        self.assertEqual(conflict.read_bytes(), b"do not touch")
        self.assertEqual(self.snapshot, service.list_albums({}))

    @unittest.skipUnless(os.name == "nt", "Windows .lnk")
    def test_stale_revision_before_and_during_staging(self):
        self.register()
        with self.assertRaisesRegex(ValueError, "已变更"):
            year_index.generate({"revision": "old"})
        self.assertFalse(self.links.exists())

        def staging(directory, targets):
            self.register("Another")
            return [(directory / "first.lnk", "")]

        with patch.object(year_index, "stage_windows_shortcuts", staging), self.assertRaisesRegex(ValueError, "已变更"):
            self.generate()
        self.assertEqual(list(self.links.iterdir()), [])

    @unittest.skipUnless(os.name == "nt", "Windows .lnk")
    def test_racing_writer_and_shell_failures_are_reported(self):
        self.register()
        self.register("Another")
        destination = Path(year_index.preview({})["items"][0]["link"])

        def staging(directory, targets):
            path = directory / "0.lnk"
            path.write_bytes(b"ours")
            destination.parent.mkdir()
            destination.write_bytes(b"other")
            return [(path, ""), (directory / "1.lnk", "shell unavailable")]

        with patch.object(year_index, "stage_windows_shortcuts", staging):
            result = self.generate()
        self.assertEqual(result["skipped"], 2, result)
        self.assertEqual(destination.read_bytes(), b"other")
        self.assertIn("shell unavailable", result["items"][1]["reason"])
        self.assertEqual(list(self.links.rglob("*.lnk")), [destination])


if __name__ == "__main__":
    unittest.main()
