"""One work, many collected editions, many sites per edition and offline replicas."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from image_manager import fingerprints, library, reader, service


class VersionTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.db = root / "db"
        self.enterContext(patch.object(service, "feature_data_root", return_value=self.db))
        self.book = root / "One"
        self.media = [self.book / "PNG", self.book / "JPEG"]
        for index, path in enumerate(self.media):
            path.mkdir(parents=True)
            Image.new("RGB", (24, 18), "#fddc69").save(path / ("1.jpg" if index else "1.png"))
        self.state = service.list_albums({})
        self.src = [{"url": "https://yande.re/pool/show/23"},
                    {"platform": "press.example", "kind": "book", "externalId": "0182"}]
        self.save({"title": "One", "circle": "Circle", "event": "C99", "directory": str(self.book),
                   "archiveState": "Archived", "yearLink": str(root / "Date" / "[2015]" / "One.lnk"),
                   "variants": [{"path": str(self.media[0]), "sources": self.src,
                                 "replicas": [{"path": str(root / "backup"), "label": "同步副本"}]},
                                {"path": str(self.media[1]), "sources": self.src[:1]}]})

    def save(self, row):
        self.state = service.save({"album": row, "revision": self.state["revision"]})
        self.row, = self.state["albums"]

    def index(self, number):
        version = self.row["variants"][number]
        result = fingerprints.index_version(self.row["id"], version["variantId"], self.state["revision"])
        self.state = service.list_albums({})
        self.assertEqual(self.state["revision"], result["revision"])
        self.row, = self.state["albums"]
        return result["contentId"]

    def test_source_membership_and_replica_are_distinct_from_versions(self):
        self.assertEqual(len(self.row["variants"]), 2)
        self.assertEqual([len(v["sources"]) for v in self.row["variants"]], [2, 1])
        self.assertEqual(self.row["sources"][1]["externalId"], "0182")
        self.assertEqual(self.state, service.list_albums({}))
        card, = library.cards()
        self.assertEqual((card["circle"], card["event"], card["source_count"]), ("Circle", "C99", 2))
        self.assertNotIn(str(self.book), str(card))
        with self.assertRaisesRegex(ValueError, "已登记"):
            self.save({"title": "Another", "sources": self.src})
        with self.assertRaisesRegex(ValueError, "已登记"):
            self.save({"title": "Another", "variants": [{"path": str(self.book.parent / "backup")}]})

    def test_sheet_counts_images_per_edition_and_ignores_sources_and_replicas(self):
        first, second = self.row["variants"]
        first.update(imageCount=12, format="JPEG + PNG")
        second.update(imageCount=12, format="PNG")
        item, = library.collection_rows([self.row])
        self.assertEqual(item["album_collection_summary"], "2 versions · 12 images each · JPEG + PNG")
        self.assertEqual(item["album_collection_summary_zh"], "2 版 · 每版 12 张 · JPEG + PNG")
        self.assertEqual(item["album_source_label"], "yande.re / press.example")
        second["imageCount"] = 15
        self.assertIn("12–15 images each", library.collection_rows([self.row])[0]["album_collection_summary"])
        self.row["variants"] = [dict(first, imageCount=1)]
        self.assertEqual(library.collection_rows([self.row])[0]["album_collection_summary"], "1 image · JPEG + PNG")
        self.row["variants"] = []
        self.assertEqual(library.collection_rows([self.row])[0]["album_collection_summary"], "Missing")

    def test_different_bytes_split_versions_renaming_does_not(self):
        a, b = self.index(0), self.index(1)
        self.assertNotEqual(a, b)
        png = self.media[0] / "1.png"
        png.rename(self.media[0] / "other.png")
        self.assertEqual(a, self.index(0))
        result = reader.open_album({"albumId": self.row["id"], "variantIndex": 0, "revision": self.state["revision"]})
        page, = result["pages"]
        self.assertEqual((page["width"], page["height"], page["format"]), (24, 18, "PNG"))
        digest = hashlib.md5((self.media[0] / "other.png").read_bytes(), usedforsecurity=False).hexdigest()
        self.assertEqual(page["md5"], digest)
        self.row["variants"].reverse()
        self.save(self.row)
        self.assertEqual([v["contentId"] for v in self.row["variants"]], [b, a])
        self.row["variants"][0]["path"] = str(self.media[1] / "other")
        self.save(self.row)
        self.assertNotIn("contentId", self.row["variants"][0])

    def test_library_card_reports_format_and_dimensions_from_a_single_edition(self):
        self.row["credit"] = "Illustrator"
        first, second = self.row["variants"]
        first.update(format="WEBP")
        second.update(resolution="最大 7026 × 2500", format="JPEG + PNG")
        self.save(self.row)
        card, = library.cards()
        self.assertEqual((card["credit"], card["album_resolution"], card["album_format"]),
                         ("Illustrator", "7026×2500", "JPEG + PNG"))
        self.assertEqual(card["album_formats"], ["WEBP", "JPEG + PNG"])
        self.assertEqual(self.row["variants"][1]["resolution"], "最大 7026 × 2500")
        self.row["variants"][1]["format"] = ""
        self.save(self.row)
        card, = library.cards()
        self.assertEqual((card["album_resolution"], card["album_format"]), ("", "WEBP"))
        self.row["variants"] = []
        self.save(self.row)
        card, = library.cards()
        self.assertEqual((card["album_resolution"], card["album_format"]), ("", ""))

    def test_identical_file_set_preserves_content_id_across_sites(self):
        other = self.media[1] / "1.jpg"
        other.rename(other.with_suffix(".png"))
        other.with_suffix(".png").write_bytes((self.media[0] / "1.png").read_bytes())
        self.assertEqual(self.index(0), self.index(1))

    def test_reject_wrong_source_duplicate_and_stale_inventory(self):
        self.index(0)
        version = self.row["variants"][0]
        version["sources"].append(version["sources"][0])
        with self.assertRaisesRegex(ValueError, "重复"):
            self.save(self.row)
        version["sources"].pop()
        version["contentId"] = "d" * 64
        with self.assertRaisesRegex(ValueError, "核验"):
            self.save(self.row)
        (self.db / "files" / (version["variantId"] + ".yaml")).write_text("pages: []", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "文件清单"):
            reader.open_album({"albumId": self.row["id"], "variantIndex": 0, "revision": self.state["revision"]})


if __name__ == "__main__":
    unittest.main()
