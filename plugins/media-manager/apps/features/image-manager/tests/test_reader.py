from __future__ import annotations

from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from image_manager import reader, service


class ReaderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.media, self.db = self.root / "media", self.root / "data"
        self.media.mkdir()
        self.enterContext(patch.object(service, "feature_data_root", return_value=self.db))
        self.picture = self.media / "10.png"
        Image.new("RGBA", (1200, 600), (255, 50, 50, 64)).save(self.picture)
        self.album = {"title": "本地图集", "variants": [{"path": str(self.media)}, {"path": str(self.picture)}]}
        self.revision = service.list_albums({})["revision"]
        self.save()

    def save(self):
        state = service.save({"album": self.album, "revision": self.revision})
        self.album, = state["albums"]
        self.revision = state["revision"]
        self.params = {"albumId": self.album["id"], "variantIndex": 0, "revision": self.revision}

    def page(self):
        page, = reader.open_album(self.params)["pages"]
        return page["imageUrl"].split("/")[-2]

    def test_natural_sort_direct_children_and_animated_gif(self):
        gif = self.media / "2.GIF"
        Image.new("P", (24, 12)).save(gif, save_all=True, append_images=[Image.new("RGB", (24, 12), "red")])
        (self.media / "1").mkdir()
        (self.media / "1" / "p.jpg").touch()
        (self.media / "1.jpg.crdownload").touch()
        (self.media / "3.lnk").touch()
        pages = reader.open_album(self.params)["pages"]
        self.assertEqual([p["name"] for p in pages], ["2.GIF", "10.png"])
        key = pages[0]["imageUrl"].split("/")[-2]
        self.assertRegex(key, r"^[0-9a-f]{64}$")
        self.assertEqual(pages[0]["thumbnailUrl"], f"/api/image-manager/page/{key}/thumb")
        self.assertEqual(reader.read_page(key, "original"), (gif.read_bytes(), "image/gif"))
        self.assertEqual(reader.read_page(key, "thumb")[1], "image/jpeg")
        self.assertEqual(reader.list_files(self.album["variants"][1]), [self.picture])

    def test_thumbnail_cache_hit_repair_and_file_change(self):
        key = self.page()
        original = self.picture.read_bytes()
        self.assertEqual(reader.dimensions(self.picture), (1200, 600))
        self.assertEqual(reader.read_page(key, "original"), (original, "image/png"))
        with Image.open(BytesIO(reader.render_cover(self.picture))) as cover:
            self.assertEqual(cover.size, (900, 450))
        data, mime = reader.read_page(key, "thumb")
        with Image.open(BytesIO(data)) as thumb:
            self.assertEqual((mime, thumb.size), ("image/jpeg", (320, 160)))
        with patch.object(reader, "_preview", side_effect=AssertionError):
            self.assertEqual(reader.thumbnail(self.picture), data)
        cache, = (self.db / "cache").glob("*.jpg")
        cache.write_bytes(b"truncated")
        self.assertEqual(reader.thumbnail(self.picture), data)
        self.assertEqual(cache.read_bytes(), data)
        self.assertEqual(self.picture.read_bytes(), original)
        Image.new("RGB", (10, 20)).save(self.picture)
        with self.assertRaisesRegex(ValueError, "失效"):
            reader.read_page(key, "original")
        self.assertNotEqual(reader.thumbnail(self.picture), data)
        self.assertEqual(list(cache.parent.glob("*.jpg")), [cache])

    def test_handles_scope_and_revision(self):
        key = self.page()
        ident = self.album["id"]
        self.assertEqual(reader.page_path(key, ident, 0, self.revision), self.picture)
        for args in [(key, "x", 0, self.revision), (key, ident, 1, self.revision),
                     (key, ident, 0, None), (key, ident, False, self.revision), (key, ident, 0, "stale")]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                reader.page_path(*args)
        with patch.object(service, "feature_data_root", return_value=self.root / "other"):
            with self.assertRaises(ValueError):
                reader.read_page(key, "thumb")
        self.album["title"] = "已更名"
        self.save()
        self.assertEqual(reader.read_page(key, "original")[1], "image/png")
        self.album["variants"].reverse()
        self.save()
        with self.assertRaises(ValueError):
            reader.read_page(key, "thumb")

    def test_untrusted_input_and_offline(self):
        for extra in [{"path": str(self.picture)}, {"albumId": "x"}, {"revision": None},
                      {"variantIndex": -1}, {"variantIndex": True}, {"variantIndex": 2}]:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                reader.open_album({**self.params, **extra})
        with self.assertRaises(ValueError):
            reader.read_page(str(self.picture), "original")
        with self.assertRaises(ValueError):
            reader.read_page(self.page(), "file")
        for invalid in ["../dir", r"\\offline\foo\bar", r"\\.\device", str(self.media / ".." / "media")]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                reader.list_files({"path": invalid})
        key = self.page()
        self.picture.unlink()
        with self.assertRaises(ValueError):
            reader.read_page(key, "thumb")
        with self.assertRaises(ValueError):
            reader.open_album(self.params)

    def test_unchanged_catalog_is_not_reparsed(self):
        key = self.page()
        with patch.object(service, "_read", side_effect=AssertionError):
            reader.read_page(key, "thumb")
            reader.read_page(key, "original")

    def test_jpeg_original(self):
        self.picture.unlink()
        jpeg = self.media / "001.JPG"
        Image.new("RGB", (320, 280)).save(jpeg)
        self.assertEqual(reader.read_page(self.page(), "original"), (jpeg.read_bytes(), "image/jpeg"))

    def test_damaged_image_does_not_hide_valid_pages(self):
        (self.media / "1.jpg").write_bytes(b"not a picture")
        bad, good = reader.open_album(self.params)["pages"]
        with self.assertRaises(ValueError):
            reader.read_page(bad["imageUrl"].split("/")[-2], "original")
        self.assertEqual(reader.read_page(good["imageUrl"].split("/")[-2], "original")[1], "image/png")

    def test_reject_linked_parent_and_linked_cache(self):
        link = self.root / "link"
        try:
            link.symlink_to(self.media, target_is_directory=True)
        except OSError:
            self.skipTest("需要创建符号链接权限")
        with self.assertRaises(ValueError):
            reader.list_files({"path": str(link / self.picture.name)})
        (self.db / "cache").symlink_to(self.media, target_is_directory=True)
        with self.assertRaises(ValueError):
            reader.thumbnail(self.picture)

    def test_large_preview_is_marked_and_cached(self):
        stream = BytesIO()
        Image.new("RGB", (5, 5)).save(stream, format="JPEG")
        with patch("image_manager.large_image.probe", return_value=(14000, 12000)), \
                patch("image_manager.large_image.render", return_value=stream.getvalue()) as render:
            item, = reader.open_album(self.params)["pages"]
            self.assertTrue(item["previewOnly"])
            key = item["imageUrl"].split("/")[-2]
            preview = reader.read_page(key, "original")
            self.assertEqual(reader.read_page(key, "original"), preview)
            self.assertEqual(len(list((self.db / "cache" / "preview").glob("*.jpg"))), 1)
            reader.read_page(key, "thumb")
            reader.read_page(key, "thumb")
            reader.render_cover(self.picture)
            self.assertEqual([args[0][1] for args in render.call_args_list], [4096, 320, 900])


if __name__ == "__main__":
    unittest.main()
