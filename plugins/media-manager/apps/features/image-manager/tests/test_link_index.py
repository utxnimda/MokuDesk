"""Projections are derived and additive; retirement requires an explicit, fresh preview."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from image_manager import link_index, link_ownership as ownership, service, year_index
from work_catalog_yaml.storage.windows_shortcuts import windows_shortcut_targets


class LinkIndexTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.media = root / "Images"
        self.db = root / "workspace" / "data"
        self.links = root / "LinkImage"
        self.enterContext(patch.object(service, "feature_data_root", return_value=self.db))
        self.enterContext(patch.object(year_index, "workspace_root", return_value=self.db.parent))
        self.enterContext(patch.object(year_index, "_root", return_value=self.links))
        self.snapshot = service.list_albums({})

    def register(self, title="Summer", **fields):
        target = self.media / f"Book {len(self.snapshot['albums'])} 🍵"
        target.mkdir(parents=True)
        row = dict(title=title, directory=str(target), releaseDate="2014-12-28",
                   variants=[{"path": str(target)}], **fields)
        self.snapshot = service.save({"revision": self.snapshot["revision"], "album": row})
        return target

    def change(self, **fields):
        album = {**self.snapshot["albums"][0], **fields}
        self.snapshot = service.save({"revision": self.snapshot["revision"], "album": album})

    def generate(self, kinds=("Date",), **params):
        body = dict(kinds=list(kinds), **params)
        return link_index.generate({**body, "revision": link_index.preview(body)["revision"]})

    def test_strict_scope_and_post_range(self):
        for params in (None, {}, {"kinds": []}, {"kinds": ["Date", "Date"]}, {"kinds": [".."]},
                       {"kinds": ["Date"], "mode": "delete"}, {"kinds": ["Artist"], "root": str(self.media)},
                       {"kinds": ["Date"], "post_start": 1}, {"kinds": ["Post"]},
                       {"kinds": ["Post"], "post_start": True, "post_end": 1},
                       {"kinds": ["Post"], "post_start": 1, "post_end": 1001},
                       {"kinds": ["Post"], "post_start": 3, "post_end": 2},
                       {"kinds": ["Post"], "post_start": 2147483647, "post_end": 2147483648}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                link_index.preview(params)
        self.assertFalse(self.links.exists())

    def test_safe_names_unknown_year_and_collisions(self):
        self.register("A/B", artist="..\\..\\escape", tags=["自定义 · CON"])
        self.change(releaseDate="")
        self.register("A_B", artist="..\\..\\escape")
        self.register("A:B", artist="..\\..\\escape")
        rows = link_index.preview({"kinds": ["Date", "Artist", "Custom"]})["items"]
        paths = [Path(row["link"]).relative_to(self.links) for row in rows]
        self.assertEqual(len(set(paths)), len(paths))
        self.assertIn(Path("Date/年份未知/A_B.lnk"), paths)
        self.assertIn(Path("Date/2014/[20141228] A_B (2).lnk"), paths)
        self.assertIn(Path("Custom/_CON/A_B.lnk"), paths)
        self.assertTrue(all(len(path.parts) == 3 and ".." not in path.parts for path in paths))

    def test_no_reparse_or_ownership_escape(self):
        self.register(artist="Artist")
        self.links.mkdir()
        redirected = self.links / "Artist"
        original = Path.lstat

        def metadata(path):
            if path == redirected:
                return SimpleNamespace(st_mode=0o40755, st_file_attributes=0x400)
            if path.is_relative_to(redirected):
                self.fail("probed a redirected child")
            return original(path)

        with patch.object(Path, "lstat", metadata):
            result = link_index.preview({"kinds": ["Artist"]})
        self.assertEqual(result["skipped"], 1)
        self.assertIn("联接", result["items"][0]["reason"])
        path = ownership._cache()
        path.parent.mkdir()
        entry = dict(kind="Artist", title="Book", post=None, target=str(self.media), proof="a" * 64)
        for bad in ("Artist/../../owned.lnk", "Artist/A/C:escape.lnk", "Artist/A/report.html", "Artist/A/x\\y.lnk"):
            path.write_text(json.dumps(dict(schema_version=1, root=str(self.links), entries={bad: entry})),
                            encoding="utf-8")
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "缓存"):
                link_index.preview({"kinds": ["Artist"], "mode": "update"})

    @unittest.skipUnless(os.name == "nt", "Windows .lnk")
    def test_retirement_ignores_unmanaged_existing_and_offline_links(self):
        target = self.register(tags=["商店 · A", "商店 · B"])
        plan = link_index.preview({"kinds": ["Shop"]})
        first, second = [Path(row["link"]) for row in plan["items"]]
        first.parent.mkdir(parents=True)
        from work_catalog_yaml.storage.windows_shortcuts import create_windows_shortcut
        create_windows_shortcut(first, target)
        result = self.generate(["Shop"])
        self.assertEqual((result["created"], result["existing"]), (1, 1), result)
        self.assertEqual(set(ownership.read(self.links)), {second})
        self.change(tags=[])
        target.rmdir()
        result = self.generate(["Shop"], mode="update")
        self.assertEqual((result["skipped"], result["removed"]), (1, 0), result)
        self.assertTrue(first.is_file() and second.is_file())
        target.mkdir()
        plan = link_index.preview({"kinds": ["Shop"], "mode": "update"})
        second.write_bytes(b"edited after preview")
        with self.assertRaisesRegex(ValueError, "已变更"):
            link_index.generate({"kinds": ["Shop"], "mode": "update", "revision": plan["revision"]})
        self.assertEqual(second.read_bytes(), b"edited after preview")
        self.assertTrue(first.is_file())

    @unittest.skipUnless(os.name == "nt", "Windows .lnk")
    def test_scope_revision_and_staging_races(self):
        self.register(tags=["商店 · A"])
        plan = link_index.preview({"kinds": ["Shop"]})
        for options in ({"kinds": ["Date"]}, {"kinds": ["Shop"], "mode": "update"}):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, "已变更"):
                link_index.generate({**options, "revision": plan["revision"]})
        destination = Path(plan["items"][0]["link"])

        def conflict(directory, targets):
            destination.parent.mkdir(parents=True)
            destination.write_bytes(b"user file")
            return [(directory / "0.lnk", "")]

        with patch.object(link_index, "stage_windows_shortcuts", conflict):
            result = self.generate(["Shop"])
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(destination.read_bytes(), b"user file")
        self.assertFalse(ownership.read(self.links))

        def change(directory, targets):
            self.change(tags=["商店 · B"])
            return [(directory / "0.lnk", "")]

        with patch.object(link_index, "stage_windows_shortcuts", change), self.assertRaisesRegex(ValueError, "已变更"):
            self.generate(["Date"])
        self.assertEqual(list(self.links.rglob("*.lnk")), [destination])

    def test_canonical_credits_do_not_split_into_legacy_alias_folders(self):
        self.register(circle="甲、乙", artist="作者", tags=["社团 · Alpha", "社团 · 甲、乙",
                                                       "画师 · Author", "系列 · Series"])
        self.register("Other", tags=["社团 · Beta"])
        plan = link_index.preview({"kinds": ["Gallery", "Artist"]})
        self.assertCountEqual([Path(item["link"]).parent.name for item in plan["items"]],
                              ["甲", "乙", "作者", "Series", "Beta"])

    def test_projection_and_deduplication_no_writes(self):
        folder = self.register("Colors", artist="Kantoku", event="C087", circle="Afterschool",
                               tags=["画师 · Kantoku", "社团：Afterschool", "商店 · Booth", "分类：画集", "自定义:收藏",
                                     "展会 · C87", "作品 · 不作为分类", "系列 · Illustrations"],
                               sources=[{"platform": "yande.re", "kind": "pool", "externalId": "3924"}])
        self.register("Megami", issue="123", series="Megami", tags=["期刊", "刊物 · Megami", "作者：Editor"])
        plan = link_index.preview({"kinds": list(link_index.DEFAULT_KINDS)})
        rows = [row for row in plan["items"] if row["target"] == str(folder)]
        self.assertEqual(len(rows), 9, rows)
        paths = [Path(row["link"]).relative_to(self.links).as_posix() for row in plan["items"]]
        self.assertIn("Site/yande.re/Pool/[003000-003999]/[003924] Colors.lnk", paths)
        self.assertIn("Date/2014/[20141228] Colors.lnk", paths)
        self.assertIn("Artist/Kantoku/[20141228] Colors.lnk", paths)
        self.assertIn("Gallery/Illustrations/[20141228] Colors.lnk", paths)
        self.assertIn("Gallery/Afterschool/[20141228] Colors.lnk", paths)
        self.assertIn("Event/Comic Market/C87/[20141228] Colors.lnk", paths)
        self.assertIn("Shop/Booth/[20141228] Colors.lnk", paths)
        self.assertIn("Category/画集/[20141228] Colors.lnk", paths)
        self.assertIn("Custom/收藏/[20141228] Colors.lnk", paths)
        self.assertIn("Magazine/Megami/[20141228] Megami #123.lnk", paths)
        self.assertFalse(self.links.exists())
        self.assertFalse((self.db / "cache").exists())
        self.assertEqual(self.snapshot, service.list_albums({}))

    @unittest.skipUnless(os.name == "nt", "Windows .lnk")
    def test_generate_verify_update_and_preserve_modified(self):
        folder = self.register("Book", tags=["商店 · A", "商店 · B", "商店 · C", "作者 · D"])
        first = self.generate(["Shop", "Artist"])
        self.assertEqual(first["created"], 4, first)
        original = [Path(item["link"]) for item in first["items"]]
        self.assertEqual(windows_shortcut_targets(original)[str(original[0])]["target_path"], str(folder))
        repeat = self.generate(["Shop", "Artist"])
        self.assertEqual(repeat["existing"], 4, repeat)
        self.change(tags=["商店 · E"])
        self.assertEqual(self.generate(["Shop"])["created"], 1)
        self.assertTrue(all(p.is_file() for p in original))
        original[1].write_bytes(b"manually changed")
        original[2].touch()
        plan = link_index.preview({"kinds": ["Shop"], "mode": "update"})
        self.assertEqual((plan["stale"], plan["skipped"]), (1, 2), plan)
        result = self.generate(["Shop"], mode="update")
        self.assertEqual((result["stale"], result["removed"]), (0, 1), result)
        self.assertFalse(original[0].exists())
        self.assertTrue(original[0].parent.is_dir())
        self.assertEqual(original[1].read_bytes(), b"manually changed")
        self.assertTrue(original[2].is_file())
        self.assertTrue(original[3].is_file())
        self.assertEqual(self.snapshot, service.list_albums({}))

    @unittest.skipUnless(os.name == "nt", "Windows .lnk")
    def test_post_points_to_regular_file_and_requires_explicit_range(self):
        target = self.register()
        image = target / "yande.re 123456.png"
        image.write_bytes(b"test file, no decoding")
        version = self.snapshot["albums"][0]["variants"][0]
        self.change(variants=[{**version, "yandePostIds": ["123456", "123457", "123458"]}])
        with patch("image_manager.reader.list_files") as files:
            link_index.preview({"kinds": list(link_index.DEFAULT_KINDS)})
            files.assert_not_called()
        result = self.generate(["Post"], post_start=123456, post_end=123457)
        self.assertEqual((result["created"], result["skipped"]), (1, 1), result)
        link = self.links / "Site/yande.re/Post/[123000-123999]/[123456] Summer.lnk"
        self.assertEqual(windows_shortcut_targets([link])[str(link)]["target_path"], str(image))
        self.change(title="New")
        outside = link_index.preview({"kinds": ["Post"], "post_start": 123457, "post_end": 123457, "mode": "update"})
        self.assertEqual(outside["stale"], 0)
        self.assertTrue(link.is_file())


if __name__ == "__main__":
    unittest.main()
