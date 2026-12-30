from pathlib import Path, PureWindowsPath
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from image_manager.inventory import inventory
from image_manager.legacy import read_ledger
from image_manager.model import album
from image_manager.scan import local_link_target


class InventoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "images"
        self.root.mkdir()
        self.ledger = self.base / "source.txt"

    def image(self, rel, size=(40, 60)):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", size).save(path)
        return path

    def test_flat_album_suffixes_are_metadata_but_literal_brackets_are_preserved(self):
        for name in ("Magazine [2025-08]", "Volume [#02]", "[Title]", "Odd [2025-13]"):
            self.image(f"Albums/{name}/cover.png")
        for root in (self.root, self.root / "Albums"):
            drafts = {x["album"]["title"]: x["album"] for x in inventory(root)["candidates"]}
            self.assertEqual(drafts["Magazine"]["releaseDate"], "2025-08")
            self.assertEqual(drafts["Volume"]["issue"], "02")
            self.assertEqual(drafts["Volume"]["originalTitle"], "Volume [#02]")
            self.assertIn("[Title]", drafts)
            self.assertIn("Odd [2025-13]", drafts)

    def test_legacy_formats_only_numbers_and_unrecognized_lines(self):
        self.ledger.write_bytes(
            "\n[0007][20190716][aUG 05,2018, 08:10][展会] |示例 [https://example.org]\n"
            "[----]\n[008]\n[009][Dec 01 2019, 09:09] \x7fBook".encode("gb18030")
        )
        one, two, three = read_ledger(self.ledger)
        self.assertEqual((one["code"], one["line"], one["date"], one["title"]), ("0007", 2, "20190716", "[展会] 示例"))
        self.assertIn("https://", one["raw"])
        self.assertEqual(two["title"], "")
        self.assertEqual(three["title"], "Book")
        self.ledger.write_text("[002] 标题\n[2]", encoding="utf-8-sig")
        with self.assertRaisesRegex(ValueError, "第 2 行"):
            read_ledger(self.ledger)
        self.ledger.write_text("?\n[4]", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "第 1 行"):
            read_ledger(self.ledger)

    def test_grouped_titles_and_nested_versions_ignore_bucket_and_keep_issue(self):
        self.image("Albums/M/Magazine [2025-08]/Scans/PNG/cover.png")
        self.image("Albums/!/Pool 000123/page.png")
        self.image("Albums/A/A/page.png")
        self.image("Albums/C/Colors [#02]/scan.png")
        for root in (self.root, self.root / "Albums"):
            drafts = {x["album"]["title"]: x["album"] for x in inventory(root)["candidates"]}
            self.assertEqual(set(drafts), {"Magazine", "待核实 · Pool 000123", "A", "Colors"})
            self.assertEqual(drafts["Magazine"]["releaseDate"], "2025-08")
            self.assertEqual(drafts["Magazine"]["variants"][0]["label"], "Scans/PNG")
            self.assertEqual(drafts["Colors"]["issue"], "02")
            self.assertEqual(drafts["待核实 · Pool 000123"]["tags"], ["资料待核实"])

    def test_pool_post_dimensions_mix_and_partial_are_independent(self):
        group = "Packages/!/[000073] Example/"
        path = self.image(group + "yande.re 125.jpg")
        self.image(group + "yande.re 126.png", (75, 40))
        self.image(group + "cover.gif")
        (path.parent / "yande.re 127.jpg.crdownload").write_bytes(b"not ready")
        self.ledger.write_text("[000073] Example\n[0042] On wish list\n[0012]\n", encoding="utf-8")
        data = inventory(self.root, self.ledger)
        found, wish = data["candidates"]
        self.assertEqual(found["match"], "id")
        row = album(found["album"])
        self.assertEqual(row["code"], "000073")
        self.assertEqual(row["sources"][0]["externalId"], "73")
        version, = row["variants"]
        self.assertEqual(version["imageCount"], 3)
        self.assertEqual(version["resolution"], "最大 75×40")
        self.assertEqual(version["yandePostIds"], ["125", "126"])
        self.assertEqual(found["formats"], {"PNG": 1, "JPEG": 1, "GIF": 1})
        self.assertEqual(len(found["warnings"]), 1)
        self.assertEqual(data["summary"]["measured"], 3)
        self.assertEqual(data["summary"]["ledgerPlaceholders"], 1)
        self.assertEqual(wish["origin"], "ledger")
        self.assertEqual(wish["album"]["variants"], [])

    def test_ambiguous_names_and_overlaps_remain_separate(self):
        for folder in ("first/Book", "second/Book", "unique", "[2021] Art"):
            self.image(f"{folder}/yande.re 123.png")
        self.ledger.write_text("[1] Book\n[2] BOOK\n[03] [C89] Unique", encoding="utf-8")
        data = inventory(self.root, self.ledger, dimensions=False)
        self.assertEqual(data["summary"]["matches"], {"unmatched": 3, "title": 1, "ledger": 2})
        self.assertEqual(data["summary"]["sharedPostIds"], 1)
        for item in data["candidates"]:
            if item["match"] == "unmatched":
                self.assertFalse(item["album"]["sources"])
            if item["match"] == "title":
                self.assertEqual(item["album"]["code"], "03")
                self.assertIn("推测", item["warnings"][0])

    def test_date_is_not_a_pool_and_links_never_trigger_access(self):
        directory = "Packages/Date/[2014]/[20141000][Exhibition] Art"
        path = self.image(directory + "/page.jpg")
        group = self.root / "Packages" / "PoolID" / "range"
        group.mkdir(parents=True)
        (group / "[0044] Art.lnk").write_bytes(b"invalid")
        first = inventory(self.root)
        self.assertEqual(first["summary"]["resolvedLinks"], 0)
        self.assertFalse(first["candidates"][0]["album"]["code"])
        with patch("image_manager.scan.local_link_target", return_value=PureWindowsPath(path.parent)):
            second = inventory(self.root)
        only, = second["candidates"]
        self.assertEqual(only["album"]["releaseDate"], "2014-10")
        self.assertEqual(only["album"]["code"], "0044")
        self.assertEqual(only["album"]["tags"], ["Exhibition"])
        self.assertEqual(second["summary"]["resolvedLinks"], 1)
        with patch("image_manager.scan.local_link_target", return_value=PureWindowsPath("Q:/unrelated")):
            third = inventory(self.root)
        self.assertEqual(third["summary"]["resolvedLinks"], 0)

    def test_absolute_link_info_in_ansi_and_unicode(self):
        path = self.base / "example.lnk"
        for wide in (True, False):
            value = "D:\\图集\\Example"
            encoded = (value + "\0").encode("utf-16le" if wide else "gb18030")
            data = bytearray(76)
            data[:20] = bytes.fromhex("4c0000000114020000000000c000000000000046")
            struct.pack_into("<I", data, 20, 2)
            data.extend(struct.pack("<9I", 36 + len(encoded), 36, 1, 0, 36, 0, 0, 36 if wide else 0, 0))
            path.write_bytes(data + encoded)
            self.assertEqual(local_link_target(path), PureWindowsPath(value))

    def test_bad_header_reported_and_large_print_dimensions_read_without_pixels(self):
        (self.root / "bad.jpg").write_bytes(b"broken")
        (self.root / "print.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", 21000, 18000))
        with patch.object(Image, "open", side_effect=AssertionError("unexpected decode")):
            data = inventory(self.root)
        self.assertEqual(data["summary"]["measured"], 1)
        self.assertTrue(data["issues"])
        self.assertEqual(data["candidates"][0]["dimensions"], {"21000×18000": 1})

    def test_command_writes_only_a_new_report_outside_root(self):
        script = Path(__file__).resolve().parents[4] / "scripts" / "inventory-images.py"
        self.image("example/sample.png")
        output = self.base / "盘点预览.json"

        def run(target):
            return subprocess.run([sys.executable, "-B", str(script), "--root", str(self.root),
                                   "--output", str(target)], capture_output=True, timeout=30,
                                  env={**os.environ, "PYTHONIOENCODING": "cp1252"})

        self.assertNotEqual(run(self.root / "inside.json").returncode, 0)
        self.assertFalse((self.root / "inside.json").exists())
        result = run(output)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(output), result.stdout.decode("utf-8"))
        data = output.read_bytes()
        self.assertEqual(json.loads(data)["kind"], "image-inventory")
        repeated = run(output)
        self.assertNotEqual(repeated.returncode, 0)
        self.assertIn("输出路径已存在", repeated.stderr.decode("utf-8"))
        self.assertEqual(output.read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
