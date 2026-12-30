"""Offline path conventions for explicit album filing and existing libraries."""
from pathlib import PureWindowsPath, PurePosixPath
import unittest

from image_manager import album_layout as layout


class AlbumLayoutTests(unittest.TestCase):
    def test_first_meaningful_character(self):
        for group, titles in {
            "P": ["[plai.]", "『ｐｌａｉ』", "★  Ｐｉｃ"],
            "0-9": ["+ ３", "(1984)"],
            "Han": ["『画集』", "𠀁"],
            "Kana": ["☆ア", "「ほし」", " ｶﾅ"],
            "Other": ["…", "한글", "Ω"],
        }.items():
            for title in titles:
                with self.subTest(title=title):
                    self.assertEqual(layout.bucket(title), group)

    def test_title_and_compound_capitalization(self):
        for source, expected in {
            "ABC · OPENDESC": "Abc · OpenDesc",
            "LoveLive! HAPPY!": "LoveLive! Happy!",
            "summer time II": "Summer Time II",
            "MOON'S GAMe 6th": "Moon's GAMe 6th",
            "初音 mix-of 2": "初音 Mix-Of 2",
        }.items():
            self.assertEqual(layout.display_title(source), expected)
            self.assertEqual(layout.display_title(expected), expected)

    def test_singles_by_site_then_format_then_pixel_count(self):
        root = PureWindowsPath("Q:/gallery/Albums")
        singles = root.parent / "Singles"
        self.assertEqual(layout.single_folder(root, site="yande.re", image_format="GIF"), singles / "Yande")
        self.assertTrue(layout.is_yande_dir(singles / "Yande"))
        self.assertFalse(layout.is_yande_dir(root / "Yande"))
        self.assertEqual(layout.single_folder(root, image_format=".GIF"), singles / "Gif")
        for w, h, folder in ((999, 1000, "Small"), (1000, 1000, "Medium"),
                             (2048, 1536, "Medium"), (1536, 2049, "Large")):
            self.assertEqual(layout.single_folder(root, width=w, height=h), singles / folder)
        for kw in ({"site": "../other"}, {"width": True, "height": 1}, {"width": 1}):
            with self.assertRaises(ValueError):
                layout.single_folder(root, **kw)

    def test_archive_path_uses_title_for_bucket_and_rejects_unsafe_leaf(self):
        root = PureWindowsPath("Q:/gallery/Albums")
        self.assertEqual(layout.archive_path(root, "Stars", "Stars [#02]"), root / "S" / "Stars [#02]")
        for leaf in ("", "..", "../bad", "a/b", r"A\B", "c:bad", "CON.txt", "NUL", "bad."):
            with self.subTest(leaf=leaf), self.assertRaises(ValueError):
                layout.archive_path(root, "Stars", leaf)
        for bad in ("Albums", "Q:/Images", "Q:/../Albums"):
            with self.assertRaises(ValueError):
                layout.archive_path(PureWindowsPath(bad), "Stars", "Stars")

    def test_yande_folders_and_names(self):
        root = PureWindowsPath("Q:/gallery/Albums")
        base = root.parent / "Singles" / "Yande"
        for number, label in ((1, "0000000-0009999"), ("9999", "0000000-0009999"),
                              (10000, "0010000-0019999"), (283636, "0280000-0289999"),
                              (1274001, "1270000-1279999"), (2147483647, "2147480000-2147489999")):
            self.assertEqual(layout.yande_folder(root, number), base / label)
            self.assertEqual(layout.yande_base(base / label), base)
            self.assertEqual(layout.single_folder(root, site="Yande", post_id=number), base / label)
        self.assertEqual(layout.yande_filename("0283836", ".png"), "yande.re 283836.png")
        self.assertEqual(layout.yande_filename(125, "JPG"), "yande.re 125.JPG")
        for number in (0, True, -1, "x", "２３", 2147483648):
            with self.assertRaises(ValueError):
                layout.yande_group(number)
        for path in ("0280000-0289998", "0000001-0010000", "1", "9999990000-9999999999",
                     "0280000-0289999/0280000-0289999", "../Yande"):
            self.assertFalse(layout.is_yande_dir(base / path))
        for suffix in (".jpg.exe", "png/../../x", "gif:stream"):
            with self.assertRaises(ValueError):
                layout.yande_filename(1, suffix)

    def test_flat_and_grouped_versions_return_the_book_and_registered_library(self):
        for root in (PureWindowsPath("Q:/gallery/Albums"), PurePosixPath("/gallery/Albums")):
            for leaf in ("A", "A/A", "C/Colors", "[汉字]/散图", "Han/画", "Kana/は", "Other/Ω", "!/Pool 000123", "Book"):
                with self.subTest(leaf=leaf):
                    home = root / leaf
                    self.assertEqual(layout.album_home(home / "PNG" / "v2", home.name), home)
                    self.assertEqual(layout.library_root(home), root)
                    self.assertIsNone(layout.library_root(home / "PNG" / "v2"))
            self.assertIsNone(layout.album_home(root))
            self.assertIsNone(layout.album_home(root.parent / "Packages" / "Library" / "Book"))


if __name__ == "__main__":
    unittest.main()
