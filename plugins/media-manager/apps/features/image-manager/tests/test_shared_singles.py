"""Independent album membership in a single local folder, with no downloads."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from image_manager import auto_covers, fingerprints, library, link_views, model, reader, service, yaml_store


class SharedSinglesTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = root / "Singles" / "Yande"
        self.home.mkdir(parents=True)
        self.enterContext(patch.object(service, "feature_data_root", return_value=root / "data"))
        self.first, self.second, self.extra = "yande.re 20.png", "yande.re 1010.png", "cover.png"
        for name, color in ((self.first, "red"), (self.second, "green"), (self.extra, "blue")):
            Image.new("RGB", (30, 40), color).save(self.home / name)
        self.state = service.list_albums({})

    def row(self, *names):
        return dict(title="Set", archiveState="Loose", directory=str(self.home),
                    variants=[dict(path=str(self.home), imageCount=len(names), fileNames=list(names))])

    def save(self, row, **args):
        self.state = service.save({"album": row, "revision": self.state["revision"]}, **args)

    def index(self):
        album = self.state["albums"][0]
        fingerprints.index_version(album["id"], album["variants"][0]["variantId"], self.state["revision"])
        self.state = service.list_albums({})
        return self.state["albums"][0]

    def pages(self):
        return reader.open_album(dict(albumId=self.state["albums"][0]["id"],
                                      variantIndex=0, revision=self.state["revision"]))["pages"]

    def test_names_require_a_single_safe_nonempty_membership(self):
        for bad in ("", ".", "../a.png", "a/b.png", r"abc\img.jpg", "d:img.png", "a:info.png", "img.png ",
                    "nul.jpg", "COM1.jpg", "LPT¹.jpg", "a.lnk", "a.jpg.exe", "a\0.png", None, 10):
            with self.subTest(name=bad), self.assertRaises(ValueError):
                self.save(self.row(bad))
        for names in ([], ["a.jpg", "A.JPG"], [self.first] * 10001):
            with self.assertRaises(ValueError):
                self.save(self.row(*names))
        for attrs in (dict(directory=""), dict(directory=str(self.home.parent)), dict(archiveState="Archived"),
                      dict(variants=self.row(self.first)["variants"] * 2)):
            with self.assertRaises(ValueError):
                self.save(dict(self.row(self.first), **attrs))
        with self.assertRaises(ValueError):
            reader.list_files({"path": str(self.home), "fileNames": ["../no.jpg"]})

    def test_auto_names_follow_the_folder_without_merging_ranges_or_overwriting_titles(self):
        self.home = self.home / "0000000-0009999"
        self.home.mkdir()
        for name, start in [(self.first, 0), (self.second, 1000)]:
            row = self.row(name)
            row["title"] = f"散图 {start:07}–{start + 999:07}"
            row["variants"][0]["yandePostIds"] = [name.split()[1].split(".")[0]]
            self.save(row)
        sheet = library.collection_rows()
        cards = library.cards()
        self.assertEqual([s["album_post_range"] for s in sheet], ["0000000-0000999", "0001000-0001999"])
        self.assertNotEqual(cards[0]["id"], cards[1]["id"])
        for saved, card, summary in zip(self.state["albums"], cards, sheet):
            self.assertEqual(card["name"], self.home.name)
            self.assertEqual(summary["name"], self.home.name)
            self.assertEqual(summary["album_source_label"], "yande.re")
            self.assertEqual(summary["catalog_title"], saved["title"])
            self.assertIn(saved["title"], card["_search"])
            self.assertNotIn(str(self.home.parent), str(card))
        self.assertEqual(self.state, service.list_albums({}))
        self.assertEqual(library.display_name(dict(row, directory=r"D:\Singles\Medium", title="散图 · 常规尺寸")), "Medium")
        self.assertEqual(library.display_name(dict(row, title="鼠标垫图")), "鼠标垫图")

    def test_unique_members_and_exclusive_claims_in_both_orders(self):
        self.save(self.row(self.first))
        self.save(self.row(self.second))
        with self.assertRaisesRegex(ValueError, "散图文件"):
            self.save(self.row(self.first.upper()))
        for attrs in (dict(directory=str(self.home)), dict(variants=[dict(path=str(self.home))]),
                      dict(variants=[dict(path=str(self.home / self.first))]),
                      dict(variants=[dict(path=str(self.home.parent), replicas=[dict(path=str(self.home))])])):
            with self.assertRaisesRegex(ValueError, "散图共享"):
                self.save(dict(title="Book", **attrs))
            other = model.album(dict(title="Book", **attrs))
            with self.assertRaisesRegex(ValueError, "散图共享"):
                model.validate_unique([other, *self.state["albums"]])
        self.assertEqual(service.list_albums({}), self.state)

    def test_reader_covers_fingerprints_and_posts_stay_in_their_own_set(self):
        one = self.row(self.first)
        one["variants"][0]["yandePostIds"] = ["20", "1010"]
        self.save(one)
        self.save(self.row(self.second))
        with patch.object(reader.os, "scandir", side_effect=AssertionError("unbounded enumeration")):
            self.assertEqual(reader.list_files(self.state["albums"][0]["variants"][0]), [self.home / self.first])
        album = self.index()
        self.assertEqual([p["name"] for p in self.pages()], [self.first])
        self.assertEqual(auto_covers.select_page(album)[0], reader.render_cover(self.home / self.first))
        version = album["variants"][0]
        self.assertEqual(list(fingerprints.read(service._path(), album["id"], version)), [self.first])
        with self.assertRaisesRegex(ValueError, "清单"):
            fingerprints.read(service._path(), album["id"], dict(version, fileNames=[self.second]))
        posts = list(link_views.post_views(album, range(2000)))
        self.assertEqual([(row[3], row[2]) for row in posts], [(20, str(self.home / self.first)), (1010, "")])
        self.assertEqual(reader.list_files(self.state["albums"][1]["variants"][0]), [self.home / self.second])

    def test_edit_preserves_membership_and_only_collection_may_extend_it(self):
        self.save(self.row(self.first))
        original = self.index()
        draft = deepcopy(original)
        version = draft["variants"][0]
        del version["fileNames"]
        self.save(dict(draft, title="Changed"))
        self.assertEqual(self.state["albums"][0], dict(original, title="Changed"))
        version.update(fileNames=[self.first, self.second], imageCount=2)
        with self.assertRaisesRegex(ValueError, "增补"):
            self.save(draft)
        self.save(draft, collected_sources=(0, []))
        current = self.state["albums"][0]["variants"][0]
        self.assertNotIn("contentId", current)
        self.assertEqual([p["name"] for p in self.pages()], [self.first, self.second])
        version.update(fileNames=[self.second], imageCount=1)
        with self.assertRaisesRegex(ValueError, "增补"):
            self.save(draft, collected_sources=(0, []))
        self.assertEqual(service.list_albums({}), self.state)

    def test_stale_handles_and_missing_members_never_fall_back_to_the_folder(self):
        self.save(self.row(self.first))
        key = self.pages()[0]["imageUrl"].split("/")[-2]
        album = self.state["albums"][0]
        album["variants"][0]["fileNames"] = [self.second]
        # Simulate a membership change with identical physical parent, e.g. migration.
        path = service._path().parent / "albums" / (album["id"] + ".yaml")
        path.write_text(yaml_store.yaml.dump(yaml_store.document(album)), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "失效"):
            reader.read_page(key, "thumb")
        (self.home / self.second).unlink()
        with self.assertRaisesRegex(ValueError, "读取"):
            reader.list_files(album["variants"][0])


if __name__ == "__main__":
    unittest.main()
