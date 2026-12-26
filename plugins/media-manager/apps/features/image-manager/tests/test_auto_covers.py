from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from catalog_library import assets
from image_manager import auto_covers, large_image, reader, service


class AlbumCoverTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for module in (service, assets):
            location = patch.object(module, "feature_data_root", side_effect=lambda key: self.root / key)
            location.start()
            self.addCleanup(location.stop)
        self.pages = self.root / "pages"
        self.pages.mkdir()
        variants = [{"path": str(self.root / "missing")}, {"path": str(self.pages)}]
        self.state = service.save({"revision": service.list_albums({})["revision"],
                                   "album": {"title": "book", "variants": variants}})
        self.request = dict(albumId=self.state["albums"][0]["id"], revision=self.state["revision"])

    def pattern(self, name, size=(450, 640)):
        path = self.pages / name
        Image.linear_gradient("L").resize(size).save(path)
        return path

    def test_cover_name_overrides_position_blank_and_back_are_avoided(self):
        self.pattern("00-back-cover.jpg")
        self.pattern("01.png")
        self.pattern("09 Front Cover.png")
        result = auto_covers.apply_cover(self.request)
        self.assertEqual((result["variantIndex"], result["pageIndex"]), (1, 2))
        self.assertEqual(result["revision"], service.list_albums({})["revision"])
        data, mime = assets.read_asset(result["coverUrl"].rsplit("/", 1)[1])
        self.assertEqual(mime, "image/jpeg")
        with Image.open(BytesIO(data)) as im:
            self.assertEqual(im.size, (450, 640))
        with self.assertRaisesRegex(ValueError, "刷新"):
            auto_covers.apply_cover(self.request)
        new = dict(self.request, revision=result["revision"])
        with patch.object(reader, "list_files", side_effect=AssertionError("已有封面不应读盘")):
            self.assertFalse(auto_covers.apply_cover(new)["changed"])
        Image.new("RGB", (500, 700), "white").save(self.pages / "09 Front Cover.png")
        replaced = auto_covers.apply_cover(dict(new, replace=True))
        self.assertEqual(replaced["pageIndex"], 1)

    def test_replace_with_explicit_page_and_guard_unchanged_metadata(self):
        self.pattern("1.jpg")
        self.pattern("2.png", (900, 1200))
        request = dict(self.request, variantIndex=1)
        pages = reader.open_album(request)["pages"]
        key = pages[1]["imageUrl"].split("/")[-2]
        for patch_body in [{"path": "a.jpg"}, {"replace": 1}, {"pageKey": key},
                           {"variantIndex": 1, "pageKey": "forged"}, {"variantIndex": 0, "pageKey": key}]:
            with self.assertRaises(ValueError):
                auto_covers.apply_cover(dict(self.request, **patch_body))
        self.assertEqual(service.list_albums({}), self.state)
        result = auto_covers.apply_cover(dict(request, pageKey=key))
        self.assertTrue(result["changed"])
        self.assertEqual(service.list_albums({})["albums"], [
            dict(self.state["albums"][0], coverUrl=result["coverUrl"])])
        self.assertEqual(reader.read_page(key, "original")[1], "image/png")

    def test_skips_corrupt_file_and_rejects_all_unreadable(self):
        (self.pages / "cover.png").write_bytes(b"not an image")
        with self.assertRaisesRegex(ValueError, "没有可用"):
            auto_covers.apply_cover(self.request)
        self.assertEqual(self.state, service.list_albums({}))
        self.pattern("002.jpg")
        self.assertTrue(auto_covers.apply_cover(self.request)["changed"])

    def test_big_scan_decoder_does_not_change_normal_limits(self):
        limit = Image.MAX_IMAGE_PIXELS
        with patch.object(large_image, "_NORMAL_BYTES", 1):
            for name in ("a.jpg", "b.png"):
                path = self.pattern(name)
                self.assertEqual(large_image.probe(path), (450, 640))
                with Image.open(BytesIO(large_image.render(path, 160))) as preview:
                    self.assertEqual((preview.format, max(preview.size)), ("JPEG", 160))
                with self.assertRaises(ValueError):
                    large_image.render(path, 4097)
                with patch.object(large_image, "_MAX_PIXELS", {"JPEG": 1, "PNG": 1}):
                    with self.assertRaises(ValueError):
                        large_image.render(path, 160)
        self.assertEqual(Image.MAX_IMAGE_PIXELS, limit)


if __name__ == "__main__":
    unittest.main()
