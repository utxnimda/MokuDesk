"""No network, catalog writes, or permanent workspace. Use synthetic image fixtures."""
from __future__ import annotations

from hashlib import md5
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from image_manager import yande_local
from image_manager.yande_source import YandeError, YandeSource
from site_collection.yande import scan


def image(number, size=(8, 6)):
    output = BytesIO()
    Image.new("RGB", size, (number, 55, 42)).save(output, format="PNG")
    return output.getvalue()


def post(number, **extra):
    data = image(number)
    digest = md5(data, usedforsecurity=False).hexdigest()
    return {"id": number, "md5": digest, "width": 8, "height": 6, "file_size": len(data), "file_ext": "png",
            "file_url": f"https://files.yande.re/image/{digest}/example.png", "status": "active",
            "rating": "s", **extra}


def album(path, numbers=(), **sources):
    return {"id": path.name, "variants": [{"path": str(path), "yandePostIds": list(map(str, numbers))}],
            "sources": [{"platform": "yande.re", "externalId": str(n), "kind": k} for k, n in sources.items()]}


class SiteYandeTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.first = root / "first"
        self.other = root / "other"
        self.first.mkdir()
        self.other.mkdir()
        self.source = self.enterContext(patch.object(YandeSource, "_json"))
        self.enterContext(patch.object(YandeSource, "_get", side_effect=AssertionError("network access")))
        self.enterContext(patch.object(YandeSource, "download", side_effect=AssertionError("download")))

    def pool(self, *posts):
        self.source.return_value = {"id": 51, "name": "Pool\u202e 51", "post_count": len(posts),
                                    "posts": list(posts)}

    def test_one_pool_uses_physical_evidence_and_does_not_expose_paths_or_urls(self):
        self.pool(post(2), post(1), post(3))
        existing = self.first / "page1.png"
        existing.write_bytes(image(1))
        rows = [album(self.first, [1, 2], pool=51)]
        result, = scan("pool", [51], rows)
        self.assertEqual(result["title"], "Pool 51")
        self.assertEqual((result["state"], result["total"], result["verified"], result["missing"]),
                         ("partial", 3, 1, 2))
        self.assertEqual([(i["post_id"], i["status"]) for i in result["items"]],
                         [(2, "registered_missing"), (1, "present"), (3, "missing")])
        encoded = json.dumps(result)
        for private in ("path", "file_url", "page1", "https:", "albumIds"):
            self.assertNotIn(private, encoded)
        self.assertEqual(list(self.first.iterdir()), [existing])
        self.assertEqual(existing.read_bytes(), image(1))
        self.assertEqual(rows, [album(self.first, [1, 2], pool=51)])
        self.source.assert_called_once_with("pool/show", id=51, page=1)

    def test_registered_posts_in_different_versions_are_checked_once_per_folder(self):
        self.source.return_value = [post(1), post(2)]
        (self.first / "a.png").write_bytes(image(1))
        (self.other / "yande.re 2.png").write_bytes(image(2))
        rows = [album(self.first, [1]), album(self.other, [2])]
        with patch.object(yande_local, "_files", wraps=yande_local._files) as files:
            result = scan("post", [2, 1, 2], rows)
        self.assertEqual(files.call_count, 2)
        self.assertEqual([(r["number"], r["state"]) for r in result], [(2, "complete"), (1, "complete")])
        self.assertEqual(yande_local.inspect_local(rows, None, [post(1)])[1]["status"], "elsewhere")
        with self.assertRaises(ValueError):
            yande_local.inspect_local(rows, self.first, [post(1)], inventory=True)

    def test_pool_needs_its_own_binding_even_with_registered_copies(self):
        self.pool(post(1))
        (self.other / "page1.png").write_bytes(image(1))
        other = album(self.other, [1])
        result, = scan("pool", [51], [other])
        self.assertEqual((result["state"], result["verified"]), ("unregistered", 0))
        result, = scan("pool", [51], [album(self.first, pool=51), other])
        self.assertEqual((result["state"], result["items"][0]["status"]), ("conflict", "elsewhere"))
        result, = scan("pool", [51], [album(self.other, [1], pool=51)])
        self.assertEqual(result["state"], "complete")
        result, = scan("pool", [51], [album(self.other, [1], pool=51), album(self.first, post=1)])
        self.assertEqual(result["state"], "conflict")

    def test_existing_file_without_registration_or_in_another_version(self):
        self.source.return_value = [post(1)]
        (self.other / "yande.re 1.png").write_bytes(image(1))
        result, = scan("post", [1], [album(self.other)])
        self.assertEqual((result["state"], result["verified"], result["missing"]), ("unregistered", 0, 0))
        rows = [album(self.first, [1]), album(self.other)]
        result, = scan("post", [1], rows)
        self.assertEqual((result["state"], result["items"][0]["status"]), ("conflict", "elsewhere"))
        (self.first / "yande.re 1.png").write_bytes(image(1))
        result, = scan("post", [1], rows)
        self.assertEqual((result["state"], result["items"][0]["status"]), ("conflict", "duplicate"))

    def test_unreadable_directory_and_bad_hash_are_not_gaps(self):
        self.source.return_value = [post(1)]
        missing = self.first / "offline"
        result, = scan("post", [1], [album(missing, [1])])
        self.assertEqual((result["state"], result["missing"]), ("offline", 0))
        self.assertFalse(missing.exists())
        (self.first / "yande.re 1.png").write_bytes(b"not-an-image")
        result, = scan("post", [1], [album(self.first, [1])])
        self.assertEqual((result["state"], result["missing"]), ("conflict", 0))

    def test_only_qualified_posts_checked_and_unknown_ids_remain_retryable(self):
        self.source.return_value = [post(1, rating="q", has_children=True), post(2, is_held=True),
                                    post(3, status="deleted"), {"id": 4}]
        with patch.object(yande_local, "_files", side_effect=AssertionError("skip restricted posts")):
            result = scan("post", [1, 2, 3, 4, 5], [album(self.first)])
        self.assertEqual([r["state"] for r in result],
                         ["unavailable", "unavailable", "unavailable", "failed", "failed"])
        self.assertTrue(all(r["missing"] == r["verified"] == r["variants"] == 0 for r in result))
        self.assertNotIn("md5", json.dumps(result))

    def test_variants_are_candidates_only_and_do_not_extend_request_scope(self):
        self.pool(post(1, parent_id=13, has_children=True), post(2), post(3, has_children=True))
        (self.first / "yande.re 1.png").write_bytes(image(1))
        (self.first / "yande.re 2.png").write_bytes(image(2, (4, 3)))
        result, = scan("pool", [51], [album(self.first, [1, 2], pool=51)])
        self.assertEqual((result["variants"], result["verified"], result["missing"]), (3, 1, 2))
        self.assertEqual(result["items"][0]["parent_id"], 13)
        self.assertEqual(result["items"][1]["status"], "variant_missing")
        self.source.assert_called_once_with("pool/show", id=51, page=1)

    def test_empty_pool_bad_page_and_transport_errors_cannot_mark_complete(self):
        self.pool()
        result, = scan("pool", [51], [])
        self.assertEqual((result["state"], result["total"]), ("unavailable", 0))
        self.pool(post(1), post(1))
        with self.assertRaises(YandeError):
            scan("pool", [51], [])
        self.source.side_effect = YandeError("连接超时")
        with self.assertRaisesRegex(YandeError, "连接超时"):
            scan("post", [1], [])

    def test_limits_are_validated_before_network_access(self):
        for kind, ids in (("post", []), ("post", [True]), ("post", list(range(1, 102))), ("post", [0]),
                          ("pool", [1, 2]), ("pool", [2**31]), ("other", [1])):
            with self.subTest(kind=kind, ids=ids), self.assertRaises(ValueError):
                scan(kind, ids, [])
        self.source.assert_not_called()


if __name__ == "__main__":
    unittest.main()
