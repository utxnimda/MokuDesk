import hashlib
from io import BytesIO
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image, ImageFile

from image_manager import yande_local
from image_manager.yande_local import inspect_local, validate_target


def post(number, data):
    return {"id": number, "file_size": len(data),
            "md5": hashlib.md5(data, usedforsecurity=False).hexdigest().upper()}


def picture(fmt, size=(8, 6), color="blue", **options):
    stream = BytesIO()
    Image.new("RGB", size, color).save(stream, format=fmt, **options)
    return stream.getvalue()


def original(number, fmt="PNG"):
    return dict(post(number, picture(fmt)), file_ext="jpg" if fmt == "JPEG" else "png", width=8, height=6)


def album(identity, path, *numbers):
    return {"id": identity, "variants": [{"path": str(path), "yandePostIds": list(map(str, numbers))}]}


class YandeLocalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.target = self.base / "target"
        self.other = self.base / "other"
        self.target.mkdir()
        self.other.mkdir()

    def test_file_registered_elsewhere_cannot_be_adopted_in_another_album(self):
        albums = [album("A", self.target), album("B", self.other, 17)]
        (self.target / "yande.re 17.png").write_bytes(picture("PNG"))
        self.assertEqual(inspect_local(albums, self.target, [original(17)])[17]["status"], "unverified")

    def test_registered_missing_unregistered_legacy_name_and_incomplete_download(self):
        albums = [album("A", self.target, 12, 14)]
        (self.target / "01-yande.re_0012 labels.jpeg").write_bytes(b"abc")
        (self.target / "YANDE.RE 13.png").write_bytes(b"xyz")
        (self.target / "yande.re 14.jpg.part").write_bytes(b"123")
        (self.target / "yande.re 15.jpg.lnk").write_bytes(b"abc")
        (self.target / "sub").mkdir()
        (self.target / "sub/yande.re 15.jpg").write_bytes(b"345")
        results = inspect_local(albums, self.target, [
            post(12, b"abc"), post(13, b"xyz"), post(14, b"123"), post(15, b"345")])
        self.assertEqual([r["status"] for r in results.values()],
                         ["present", "unregistered", "registered_missing", "missing"])
        self.assertEqual(results[13]["path"], str(self.target / "YANDE.RE 13.png"))
        self.assertEqual(results[14]["path"], "")
        self.assertEqual(results[12]["albumIds"], ["A"])

    def test_wrong_hash_or_length_never_becomes_missing(self):
        (self.target / "yande.re 1.png").write_bytes(b"wrong")
        (self.target / "yande.re-2.png").write_bytes(b"")
        results = inspect_local([], self.target, [post(1, b"right"), post(2, b"other")])
        self.assertEqual([r["status"] for r in results.values()], ["conflict", "conflict"])
        self.assertEqual((self.target / "yande.re 1.png").read_bytes(), b"wrong")

    def test_complete_target_variants_do_not_hide_missing_or_verified_original(self):
        for ext, fmt, size, remote in (
            ("jpg", "JPEG", (8, 6), "PNG"),
            ("png", "PNG", (4, 3), "PNG"),
            ("jpeg", "JPEG", (16, 12), "JPEG"),
            ("jfif", "JPEG", (4, 3), "PNG"),
            ("png", "PNG", (8, 6), "JPEG"),
            ("gif", "GIF", (8, 6), "PNG"),
            ("webp", "WEBP", (8, 6), "PNG"),
        ):
            with self.subTest(ext=ext, size=size, remote=remote):
                folder = self.target / f"{ext}-{remote}"
                folder.mkdir()
                old = folder / f"yande.re 1.{ext}"
                data = picture(fmt, size)
                old.write_bytes(data)
                source = original(1, remote)
                albums = [album("A", folder, 1)]
                for rows in ([], albums):
                    result = inspect_local(rows, folder, [source])[1]
                    self.assertEqual((result["status"], result["path"]), ("variant_missing", str(old)))
                    self.assertIn(f"{fmt} {size[0]}×{size[1]}", result["reason"])
                    self.assertIn(f"{remote} 8×6", result["reason"])
                current = folder / f"yande.re 1 8x6.{source['file_ext']}"
                current.write_bytes(picture(remote))
                for rows, status in (([], "unregistered"), (albums, "present")):
                    result = inspect_local(rows, folder, [source])[1]
                    self.assertEqual((result["status"], result["path"]), (status, str(current)))
                self.assertEqual(old.read_bytes(), data)

    def test_corrupt_mislabeled_oversized_or_same_format_and_size_remain_conflicts(self):
        jpeg = picture("JPEG")
        png = picture("PNG", (4, 3))
        for ext, data in (
            ("jpg", b"bad"), ("jpg", jpeg[:-1]), ("jpg", png),
            ("png", png[:-1]), ("png", png[:40] + png[-12:]),
            ("png", picture("PNG", (32769, 1))), ("png", picture("PNG", color="red")),
        ):
            with self.subTest(ext=ext, length=len(data)):
                path = self.target / f"yande.re 1.{ext}"
                path.write_bytes(data)
                self.assertEqual(inspect_local([], self.target, [original(1)])[1]["status"], "conflict")
                self.assertEqual(path.read_bytes(), data)
                path.unlink()
        (self.target / "yande.re 1.jpg").write_bytes(jpeg)
        with patch.object(yande_local, "_MAX_BYTES", len(jpeg) - 1):
            self.assertEqual(inspect_local([], self.target, [original(1)])[1]["status"], "conflict")
        with patch.object(ImageFile, "LOAD_TRUNCATED_IMAGES", True):
            self.assertEqual(inspect_local([], self.target, [original(1)])[1]["status"], "conflict")

    def test_same_resolution_jpeg_quality_requires_opt_in_and_different_byte_count(self):
        old = self.target / "yande.re 1.jpeg"
        data = picture("JPEG", quality=5)
        old.write_bytes(data)
        source = original(1, "JPEG")
        self.assertNotEqual(len(data), source["file_size"])
        self.assertEqual(inspect_local([], self.target, [source])[1]["status"], "conflict")
        result = inspect_local([], self.target, [source], verify_quality=True)[1]
        self.assertEqual((result["status"], result["path"]), ("variant_missing", str(old)))
        self.assertIn("JPEG 8×6", result["reason"])
        self.assertIn("核对画面", result["reason"])
        current = self.target / "yande.re 1.jpg"
        current.write_bytes(picture("JPEG"))
        result = inspect_local([album("A", self.target, 1)], self.target, [source], verify_quality=True)[1]
        self.assertEqual((result["status"], result["path"]), ("present", str(current)))
        self.assertEqual(old.read_bytes(), data)

        for ext, fmt, options in (
            ("jpeg", "JPEG", {"comment": b"A"}), ("png", "PNG", {"compress_level": 0}),
        ):
            path = self.target / f"yande.re 2.{ext}"
            path.write_bytes(picture(fmt, **options))
            remote = original(2, fmt)
            if fmt == "JPEG":
                remote.update(post(2, picture(fmt, comment=b"B")))
                self.assertEqual(path.stat().st_size, remote["file_size"])
            else:
                self.assertNotEqual(path.stat().st_size, remote["file_size"])
            self.assertEqual(inspect_local([], self.target, [remote], verify_quality=True)[2]["status"], "conflict")
            path.unlink()

    def test_any_unsafe_copy_blocks_otherwise_valid_variants(self):
        (self.target / "yande.re 1.jpg").write_bytes(picture("JPEG"))
        (self.target / "yande.re 1.png").write_bytes(picture("PNG", (4, 3)))
        source = [original(1)]
        self.assertEqual(inspect_local([], self.target, source)[1]["status"], "variant_missing")
        with patch.object(yande_local, "_PIXELS", 10), patch.object(yande_local, "_verify_image") as verify:
            self.assertEqual(inspect_local([], self.target, source)[1]["status"], "conflict")
            verify.assert_not_called()
        frames = [Image.new("RGB", (2, 2), (i, 0, 0)) for i in range(65)]
        bad = self.target / "yande.re 1.gif"
        frames[0].save(bad, save_all=True, append_images=frames[1:])
        result = inspect_local([], self.target, source)[1]
        self.assertEqual((result["status"], result["path"]), ("conflict", str(bad)))
        (self.target / "yande.re 1 original.png").write_bytes(picture("PNG"))
        self.assertEqual(inspect_local([], self.target, source)[1]["status"], "conflict")

    def test_variant_changing_during_decode_is_unverified(self):
        path = self.target / "yande.re 1.jpg"
        path.write_bytes(picture("JPEG"))
        before = yande_local._signature(path)
        after = (*before[:-1], before[-1] + 1)
        with patch.object(yande_local, "_signature", side_effect=[before, before, after]):
            self.assertEqual(inspect_local([], self.target, [original(1)])[1]["status"], "unverified")

    def test_other_versions_offline_paths_and_misnamed_posts_still_block(self):
        old = self.target / "yande.re 1.jpg"
        old.write_bytes(picture("JPEG"))
        mismatch = inspect_local([], self.target, [original(1), original(2, "JPEG")])
        self.assertEqual([r["status"] for r in mismatch.values()], ["conflict", "conflict"])
        for directory in (self.other, self.base / "offline"):
            rows = [album("B", directory, 1)]
            self.assertEqual(inspect_local(rows, self.target, [original(1)])[1]["status"], "unverified")
        (self.other / "yande.re 1.jpg").write_bytes(old.read_bytes())
        rows = [album("B", self.other, 1)]
        for target in (None, self.target):
            result = inspect_local(rows, target, [original(1)])[1]
            self.assertEqual(result["status"], "conflict")
            self.assertEqual(result["albumIds"], ["B"])

    def test_identical_content_with_another_filename_id_is_not_registered(self):
        (self.target / "yande.re 42.jpg").write_bytes(b"abc")
        result = inspect_local([], self.target, [post(12, b"abc")])[12]
        self.assertEqual(result["status"], "conflict")

    def test_verified_copy_in_another_album_even_when_unregistered(self):
        albums = [album("Z", self.target, 1), album("B", self.other)]
        other = self.other / "yande.re 1.jpg"
        other.write_bytes(b"a")
        result = inspect_local(albums, self.target, [post(1, b"a")])[1]
        self.assertEqual((result["status"], result["albumIds"]), ("elsewhere", ["B", "Z"]))
        self.assertEqual(result["path"], str(other))
        (self.target / "yande.re 1.jpg").write_bytes(b"a")
        self.assertEqual(inspect_local(albums, self.target, [post(1, b"a")])[1]["status"], "duplicate")

    def test_no_target_compares_renamed_files_by_size_then_md5(self):
        albums = [album("X", self.other, 12, 14)]
        (self.other / "page-1.png").write_bytes(b"abc")
        (self.other / "page-2.jpg").write_bytes(b"unrelated")
        with patch.object(yande_local, "_checksum", wraps=yande_local._checksum) as check:
            results = inspect_local(albums, None, [post(12, b"abc"), post(14, b"xyz"), post(15, b"345")])
        check.assert_called_once_with(self.other / "page-1.png", 3)
        self.assertEqual([r["status"] for r in results.values()], ["elsewhere", "unverified", "missing"])

    def test_single_file_registration_is_not_treated_as_an_unregistered_copy(self):
        path = self.target / "yande.re 42.jpg"
        path.write_bytes(b"a")
        result = inspect_local([album("B", path)], self.target, [post(42, b"a")])[42]
        self.assertEqual((result["status"], result["albumIds"]), ("elsewhere", ["B"]))

    def test_unavailable_directory_or_changing_file_cannot_create_a_false_gap(self):
        albums = [album("B", self.base / "offline", 1)]
        results = inspect_local(albums, self.target, [post(1, b"abc"), post(2, b"xyz")])
        self.assertEqual([r["status"] for r in results.values()], ["unverified", "unverified"])
        (self.target / "yande.re 1.png").write_bytes(b"abc")
        with patch.object(yande_local, "_signature", side_effect=FileNotFoundError):
            self.assertEqual(inspect_local([], self.target, [post(1, b"abc")])[1]["status"], "unverified")

    def test_missing_leaf_is_allowed_without_creation_but_unsafe_targets_fail(self):
        new = self.base / "new"
        self.assertEqual(inspect_local([], new, [post(1, b"a")])[1]["status"], "missing")
        self.assertFalse(new.exists())
        file = self.base / "file.jpg"
        file.write_bytes(b"a")
        for target in (new / "missing-parent", file, Path("relative"), self.target / ".." / "other",
                       self.base / ".hidden", Path(self.base.anchor), Path("//server/share/album")):
            with self.subTest(target=target), self.assertRaises(ValueError):
                validate_target(target)

    def test_reparse_parent_and_offline_file_never_read(self):
        original = Path.lstat

        def lstat(path):
            if path == self.target:
                return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return original(path)

        with patch.object(Path, "lstat", lstat), self.assertRaises(ValueError):
            validate_target(self.target / "nested")
        (self.target / "yande.re 1.jpg").write_bytes(b"abc")
        with patch.object(yande_local, "_skip", return_value=True), patch.object(yande_local, "_checksum") as check:
            result = inspect_local([], self.target, [post(1, b"abc")])[1]
        check.assert_not_called()
        self.assertEqual(result["status"], "unverified")


if __name__ == "__main__":
    unittest.main()
