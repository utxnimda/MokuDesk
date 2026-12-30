from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from catalog_library import assets
from image_manager import model, service


def cover(fmt="PNG", size=(8, 6), *, animated=False):
    stream = io.BytesIO()
    options = {"save_all": True, "append_images": [Image.new("RGB", size, "white")]} if animated else {}
    Image.new("RGB", size).save(stream, format=fmt, **options)
    return f"data:image/{fmt.lower()};base64," + base64.b64encode(stream.getvalue()).decode("ascii")


class ImageManagerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "image-manager"
        self.path = self.root / "albums.json"
        location = patch.object(service, "feature_data_root", return_value=self.root)
        location.start()
        self.addCleanup(location.stop)
        self.assets = self.root.parent / "catalog-library" / "assets"
        assets_location = patch.object(assets, "feature_data_root", return_value=self.assets.parent)
        assets_location.start()
        self.addCleanup(assets_location.stop)
        self.initial = service.list_albums({})

    def save(self, row, state=None, **options):
        return service.save({"revision": (state or self.initial)["revision"], "album": row, **options})

    def test_flat_directory_is_derived_only_from_one_unambiguous_album(self):
        def save(*paths, directory="", title="Plain"):
            result = self.save(dict(title=title, directory=directory,
                                    variants=[dict(path=p) for p in paths]), service.list_albums({}))
            return result["albums"][-1].get("directory", "")
        self.assertEqual(save("D:/Albums/Sky/Raw", "D:/Albums/Sky/PNG"), r"D:\Albums\Sky")
        self.assertEqual(save("D:/Albums/Sun", "E:/Albums/Moon"), "")
        self.assertEqual(save("D:/Albums/file.png"), "")
        self.assertEqual(save("D:/Artists/New"), "")
        self.assertEqual(save("D:/Albums/Book/First", directory="E:/Linked"), "E:/Linked")
        self.assertEqual(save("D:/Albums/C/Colors/Raw/V2", "D:/Albums/C/Colors/PNG"), r"D:\Albums\C\Colors")
        self.assertEqual(save("D:/Albums/C/Cloud", "D:/Albums/C/Coffee"), "")
        self.assertEqual(save("D:/Albums/A/Raw", "D:/Albums/A/page.png", title="A"), r"D:\Albums\A")
        self.assertEqual(save("D:/Albums/A/A/PNG", title="A"), r"D:\Albums\A\A")

    def test_upload_preserve_replace_unlink_and_reuse_local_covers(self):
        image = cover()
        first = self.save({"title": "画集"}, coverDataUrl=image)
        row, = first["albums"]
        url = row["coverUrl"]
        self.assertRegex(url, r"^/api/catalog-library/assets/[0-9a-f]{64}\.png$")
        self.assertEqual(assets.read_asset(url.rsplit("/", 1)[1]),
                         (base64.b64decode(image.split(",")[1]), "image/png"))
        self.assertNotIn("data:image", self.path.read_text("utf-8"))
        self.assertNotIn("data:image", json.dumps(service.list_albums({})))
        self.assertEqual(self.save(row, first), first)
        edit = dict(row, title="画集改名")
        del edit["coverUrl"]
        changed = self.save(edit, first)
        self.assertEqual(changed["albums"][0]["coverUrl"], url)
        shared = self.save({"title": "第二卷"}, changed, coverDataUrl=image)
        self.assertEqual([url, url], [book["coverUrl"] for book in shared["albums"]])
        self.assertEqual(len(list(self.assets.iterdir())), 1)
        replaced = self.save(shared["albums"][0], shared, coverDataUrl=cover("JPEG"))
        self.assertRegex(replaced["albums"][0]["coverUrl"], r"^/api/catalog-library/assets/[0-9a-f]{64}\.jpg$")
        removed = self.save(replaced["albums"][0], replaced, coverDataUrl="")
        self.assertEqual(removed["albums"][0]["coverUrl"], "")
        self.assertEqual(removed["albums"][1]["coverUrl"], url)
        self.assertTrue((self.assets / url.rsplit("/", 1)[1]).is_file())
        self.assertEqual(service.list_albums({}), removed)

    def test_old_records_read_without_cover_and_reject_direct_urls(self):
        self.root.mkdir()
        old = model.album({"id": "1" * 32, "title": "之前的图集"})
        state = {"schema_version": 1, "albums": [dict(old)]}
        state["albums"][0].pop("coverUrl", None)
        self.path.write_text(json.dumps(state), encoding="utf-8")
        loaded = service.list_albums({})
        self.assertEqual(loaded["albums"], [old])
        for url in ("https://example.org/image.jpg", "file:///etc/hosts", "/api/catalog-library/assets/../x.png",
                    "/api/catalog-library/assets/" + "f" * 64 + ".png"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.save(dict(loaded["albums"][0], coverUrl=url), loaded)
        self.assertEqual(service.list_albums({}), loaded)
        state["albums"][0]["coverUrl"] = "https://example.org/invalid.png"
        self.path.write_text(json.dumps(state), encoding="utf-8")
        with self.assertRaises(ValueError):
            service.list_albums({})

    def test_invalid_external_oversized_or_animated_cover_never_written(self):
        png = cover()
        invalid = [
            None, 1, "https://example.org/remote.jpg", "file:///tmp/img.png", "data:image/png;base64,???",
            "data:image/png;base64,YQ==", png.replace("image/png", "image/jpeg"), png[:-24],
            cover("GIF"), cover(size=(1601, 1)), cover(size=(1500, 1400)), cover(animated=True),
            "data:image/png;base64," + base64.b64encode(b"x" * (1024**2 + 1)).decode("ascii"),
        ]
        for index, value in enumerate(invalid):
            with self.subTest(index=index), self.assertRaises(ValueError):
                self.save({"title": "画集"}, coverDataUrl=value)
        self.assertFalse(self.path.exists())
        self.assertFalse(self.assets.exists())

    def test_failed_catalog_write_rolls_back_only_new_cover(self):
        from work_catalog_yaml.persistence import atomic_write_bytes

        def fail_album(path, data):
            if path.suffix == ".yaml":
                raise OSError("simulated failure")
            atomic_write_bytes(path, data)

        saved = self.save({"title": "画集"}, coverDataUrl=cover())
        original = list(self.assets.iterdir())
        with patch("work_catalog_yaml.persistence.atomic_write_bytes", side_effect=fail_album):
            with self.assertRaisesRegex(OSError, "simulated failure"):
                self.save(saved["albums"][0], saved, coverDataUrl=cover("JPEG"))
        self.assertEqual(list(self.assets.iterdir()), original)
        self.assertEqual(service.list_albums({}), saved)

    def test_add_then_collect_multiple_versions_without_media_access(self):
        self.assertFalse(self.root.exists())
        saved = self.save({
            "title": "画集", "originalTitle": "Book", "artist": "绘者", "publisher": "出版社",
            "code": "0007", "releaseDate": "2007-10", "tags": ["插画", " 插画 ", "彩色"],
            "notes": "上卷\n下卷",
            "sources": [{"platform": "yande.re", "kind": "pool", "externalId": "0007"},
                        {"url": "http://yande.re/post/show/007/sample?test=1"},
                        {"url": "https://example.org/catalog/abc"}],
        })
        row, = saved["albums"]
        self.assertEqual(row["variants"], [])
        self.assertTrue(row["id"])
        self.assertEqual(row["code"], "0007")
        self.assertEqual(row["tags"], ["插画", "彩色"])
        self.assertEqual(row["sources"], [
            {"platform": "yande.re", "kind": "pool", "externalId": "7", "url": "https://yande.re/pool/show/7"},
            {"platform": "yande.re", "kind": "post", "externalId": "7", "url": "https://yande.re/post/show/7"},
            {"platform": "example.org", "kind": "other", "externalId": "", "url": "https://example.org/catalog/abc"},
        ])
        variants = [
            {"label": "原图", "path": r"Z:\Offline\Volume", "format": "PNG + JPG",
             "resolution": "3000 × 4000", "imageCount": 300, "sizeBytes": 2**34, "notes": "",
             "sourceUrl": "https://example.org/file/volume.zip", "yandePostIds": ["007", "7", "3"]},
            {"label": "压缩版", "path": r"\\offline\share\Volume.zip", "format": "JPG",
             "resolution": "", "imageCount": None, "sizeBytes": None, "notes": "", "sourceUrl": ""},
        ]
        result = self.save(dict(row, variants=variants), saved)
        updated, = result["albums"]
        self.assertEqual(updated["id"], row["id"])
        for version, expected, posts in zip(updated["variants"], variants, (["7", "3"], [])):
            self.assertRegex(version["variantId"], r"^[0-9a-f]{32}$")
            for field, value in dict(expected, yandePostIds=posts).items():
                self.assertEqual(version[field], value)
        self.assertEqual(service.list_albums({}), result)
        self.assertEqual(self.save(updated, result), result)
        marker = json.loads(self.path.read_text("utf-8"))
        self.assertRegex(marker.pop("generation"), r"^[0-9a-f]{32}$")
        self.assertEqual(marker, {"schema_version": 2, "album_ids": [row["id"]]})
        self.assertTrue((self.root / "albums" / f"{row['id']}.yaml").is_file())

    def test_source_and_path_collisions_preserve_previous_records(self):
        first = self.save({
            "title": "第一册", "sources": [{"url": "https://yande.re/pool/show/123"},
                                        {"platform": "Store", "externalId": "vol-1"}],
            "variants": [{"path": r"Z:\Example\Book", "yandePostIds": ["99"]}],
        })
        before = self.path.read_bytes()
        for fields in (
            {"sources": [{"platform": "YANDE.RE", "kind": "pool", "externalId": "000123"}]},
            {"sources": [{"platform": "store", "externalId": "vol-1"}]},
            {"variants": [{"path": "z:/example/BOOK/"}]},
            {"variants": [{"path": "/tmp/catalog"}, {"path": "/tmp/./catalog/"}]},
        ):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, "已登记"):
                self.save({"title": "第二册", **fields}, first)
            self.assertEqual(self.path.read_bytes(), before)
        second = self.save({"title": "第二册", "sources": [{"url": "https://yande.re/post/show/123"}],
                            "variants": [{"path": r"Z:\Example\Volume", "yandePostIds": ["099"]}]}, first)
        self.assertEqual(len(second["albums"]), 2)

    def test_bad_input_does_not_create_catalog(self):
        for source in (
            {"url": "file:///secret"}, {"url": "https://example.org:foo/"},
            {"url": "https://user:password@example.org/"}, {"platform": "yande.re", "kind": "post"},
            {"url": "https://yande.re/pool/show/2", "externalId": "3"},
            {"url": "https://yande.re/post/show/2", "kind": "pool"},
            {"platform": "yande.re", "kind": "pool", "externalId": "0"},
            {"platform": "yande.re", "url": "https://example.org/pool/show/2"},
        ):
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.save({"title": "示例", "sources": [source]})
        for info in (
            {"path": ""}, {"path": "relative/dir"}, {"path": r"C:relative"}, {"path": r"D:\a\..\b"},
            {"path": r"\\?\Z:\device"}, {"sizeBytes": -1}, {"imageCount": True}, {"imageCount": 0.5},
            {"sizeBytes": 2**53}, {"sourceUrl": "javascript:noop"}, {"yandePostIds": [1]},
            {"yandePostIds": ["0"]}, {"yandePostIds": "12"},
        ):
            with self.subTest(info=info), self.assertRaises(ValueError):
                self.save({"title": "示例", "variants": [{"path": r"Z:\Sample", **info}]})
        for row in ({"title": "  "}, {"title": "示例", "tags": "画集"}, {"title": "示例", "code": 7},
                    {"title": "示例", "other": []}):
            with self.subTest(row=row), self.assertRaises(ValueError):
                self.save(row)
        self.assertFalse(self.root.exists())

    def test_limits_refuse_oversize_reads_and_writes_without_clobbering(self):
        saved = self.save({"title": "示例"})
        previous = self.path.read_bytes()
        with patch.object(service, "_MAX_BYTES", len(previous) - 1), self.assertRaisesRegex(ValueError, "大小限制"):
            service.list_albums({})
        with patch.object(service, "_MAX_BYTES", len(previous)), self.assertRaisesRegex(ValueError, "未保存"):
            self.save({"title": "另一本"}, saved)
        self.assertEqual(self.path.read_bytes(), previous)

    def test_concurrent_change_unknown_id_and_write_failure_do_not_overwrite(self):
        saved = self.save({"title": "最初"})
        row, = saved["albums"]
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "刷新"):
            self.save({"title": "过期"})
        with self.assertRaisesRegex(ValueError, "不存在"):
            self.save(dict(row, id="0" * 32), saved)
        with patch("work_catalog_yaml.persistence.atomic_write_bytes", side_effect=OSError("test failure")):
            with self.assertRaisesRegex(OSError, "test failure"):
                self.save(dict(row, title="变更"), saved)
        self.assertEqual(self.path.read_bytes(), before)

    def test_corrupt_or_unknown_storage_fails_closed(self):
        self.root.mkdir()
        for original in (b"{", b'{"schema_version":2,"albums":[]}', b'{"schema_version":1,"albums":[{}]}',
                         b'{"schema_version":1,"albums":[{}],"albums":[]}'):
            self.path.write_bytes(original)
            with self.subTest(original=original):
                with self.assertRaises(ValueError):
                    service.list_albums({})
                with self.assertRaises(ValueError):
                    self.save({"title": "新建"})
                self.assertEqual(self.path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
