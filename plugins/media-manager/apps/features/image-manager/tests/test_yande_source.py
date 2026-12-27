from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from PIL import Image

from image_manager import yande_source as source


def picture(fmt):
    stream = io.BytesIO()
    Image.new("RGB", (5, 4), "blue").save(stream, format=fmt)
    return stream.getvalue()


PNG = picture("PNG")


def row(post_id=5, data=PNG, ext="png", **overrides):
    md5 = hashlib.md5(data, usedforsecurity=False).hexdigest()
    return {
        "id": post_id, "md5": md5, "file_size": len(data), "file_ext": ext,
        "width": 5, "height": 4, "rating": "s", "status": "active",
        "file_url": f"https://files.yande.re/image/{md5}/yande.re%20{post_id}%20sample.{ext}",
        **overrides,
    }


def response(payload, mime="application/json", status=200, **headers):
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    stream = io.BytesIO(body)
    stream.status = status
    stream.headers = {"Content-Type": mime, **headers}
    return stream


def pool(*ids, **overrides):
    return {"id": 8, "post_count": 3, "name": "Test", "posts": [row(i) for i in ids], **overrides}


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.dest = self.root / "out.png"
        self.client = source.YandeSource()
        self.open = self.enterContext(patch.object(self.client._opener, "open"))
        self.sleep = self.enterContext(patch.object(source.time, "sleep"))

    def test_pool_keeps_site_sequence_and_accepts_omitted_file_ext(self):
        first = pool(13, 7)
        del first["posts"][0]["file_ext"]
        first["posts"][1]["rating"] = "q"
        self.open.side_effect = [response(first), response(pool(8))]
        result = self.client.pool(8)
        self.assertEqual(result["id"], 8)
        self.assertEqual([p["id"] for p in result["posts"]], [13, 7, 8])
        self.assertEqual(result["posts"][0], row(13, parent_id=None, has_children=False))
        self.assertIn("unavailable", result["posts"][1])
        for page, call in enumerate(self.open.call_args_list, 1):
            self.assertEqual(call.args[0].full_url, f"https://yande.re/pool/show.json?id=8&page={page}")
        self.sleep.assert_called_once()

    def test_pool_rejects_incomplete_duplicate_or_changed_pages(self):
        for second in (pool(), pool(6, 7), pool(7, 8, 9), pool(7, 8, name="new"),
                       pool(7, 8, id=9), pool(7, 8, post_count=4), pool(7, 8, updated_at="now")):
            with self.subTest(second=second):
                self.open.side_effect = [response(pool(6)), response(second)]
                with self.assertRaises(source.YandeError):
                    self.client.pool(8)
        with patch.object(source, "_MAX_PAGES", 1):
            self.open.side_effect = [response(pool(5))]
            with self.assertRaises(source.YandeError):
                self.client.pool(8)
        self.open.side_effect = [response(pool(post_count=2001))]
        with self.assertRaises(source.YandeError):
            self.client.pool(8)

    def test_number_batches_deduplicate_and_map_sparse_responses(self):
        self.open.side_effect = [response([row(50), row(1)]), response([row(51)]), response([])]
        posts = self.client.posts([1, *range(1, 52)])
        self.assertEqual(list(posts), [1, 50, 51])
        self.assertEqual(self.open.call_count, 2)
        request = self.open.call_args.args[0]
        self.assertEqual(parse_qs(urlsplit(request.full_url).query), {"tags": ["id:51"], "limit": ["1"]})
        self.assertFalse(request.has_header("Cookie"))
        self.assertFalse(request.has_header("Authorization"))
        self.assertIsNone(self.client.post(5))

    def test_relationship_hints_require_literal_true_and_valid_distinct_ids(self):
        self.open.return_value = response(pool(posts=[row(5, parent_id=7, has_children=True)], post_count=1))
        self.assertEqual(self.client.pool(8)["posts"], [row(5, parent_id=7, has_children=True)])
        self.open.reset_mock()
        for parent in (None, True, "7", 7.0, -1, 0, 2**31, 5):
            post = source._post(row(5, parent_id=parent, has_children=1, related_to=7))
            self.assertEqual(post, row(5, parent_id=None, has_children=False))
            self.assertEqual(self.client.related([post]), [])
        self.open.assert_not_called()

    def test_related_queries_each_parent_once_and_never_expands_candidates(self):
        child = row(15, parent_id=10, has_children=True)
        sibling = row(16, parent_id=10)
        self.open.side_effect = [
            response([row(10, parent_id=9), child, sibling, row(17, parent_id=10, related_to=999)]),
            response([child, row(25, parent_id=15, has_children=True)]),
        ]
        result = self.client.related([child, sibling, child])
        self.assertEqual([(p["id"], p["related_to"]) for p in result], [(10, 15), (17, 15), (25, 15)])
        self.assertEqual(self.open.call_count, 2)
        for group, call in zip((10, 15), self.open.call_args_list):
            url = urlsplit(call.args[0].full_url)
            self.assertEqual((url.scheme, url.netloc, url.path), ("https", "yande.re", "/post.json"))
            self.assertEqual(parse_qs(url.query), {"tags": [f"rating:safe parent:{group}"],
                                                   "limit": ["100"], "page": ["1"]})

    def test_related_handles_missing_parent_and_deduplicates_across_groups(self):
        middle = row(11, parent_id=10, has_children=True)
        self.open.side_effect = [
            response([middle, row(13, parent_id=11)]),
            response([middle, row(10, has_children=True)]),
            response([row(31, parent_id=30)]),
        ]
        result = self.client.related([row(12, parent_id=11), row(10, has_children=True), row(32, parent_id=30)])
        self.assertEqual([(p["id"], p["related_to"]) for p in result], [(11, 12), (13, 12), (31, 32)])

    def test_related_paginates_and_keeps_unsuitable_posts_unavailable(self):
        self.open.side_effect = [
            response([row(6, parent_id=5, rating="q"), row(7, parent_id=5, rating="e")]),
            response([row(8, parent_id=5, status="deleted"), row(9, parent_id=5, is_held=True)]),
            response([row(10, parent_id=5, file_size=0)]),
        ]
        with patch.object(source, "_RELATED_PAGE", 2):
            result = self.client.related([row(5, has_children=True)])
        self.assertEqual([p["id"] for p in result], [6, 7, 8, 9, 10])
        for post in result:
            self.assertTrue(post["unavailable"])
            self.assertEqual(post["file_url"], "")
            with self.assertRaises(source.YandeError):
                self.client.download(post, self.dest)
        self.assertEqual(self.open.call_count, 3)
        self.assertEqual([parse_qs(urlsplit(c.args[0].full_url).query)["page"]
                          for c in self.open.call_args_list], [["1"], ["2"], ["3"]])

    def test_related_rejects_unrelated_malformed_duplicate_or_changed_responses(self):
        seeds = [row(1, has_children=True), row(5, has_children=True)]
        for invalid in ({"error": "bad"}, [row(7, parent_id=5)], [row(7, parent_id=True)],
                        [row(7, related_to=1)], [row(1, parent_id=5)], [row(7, parent_id=1)] * 2,
                        [row(7, parent_id=1)] * 101):
            with self.subTest(invalid=str(invalid)[:80]):
                self.open.side_effect = [response(invalid)]
                with self.assertRaises(source.YandeError):
                    self.client.related(seeds)
        self.open.side_effect = [response([row(3, parent_id=1)]), response([row(3, parent_id=5)])]
        with self.assertRaises(source.YandeError):
            self.client.related(seeds)
        with patch.object(source, "_RELATED_PAGE", 1):
            self.open.side_effect = [response([row(3, parent_id=1)]), response([row(3, parent_id=1)])]
            with self.assertRaises(source.YandeError):
                self.client.related(seeds)

    def test_related_limits_prevent_unbounded_or_partial_results(self):
        for seeds in ([row(n, has_children=True) for n in range(1, 22)], [row()] * 2001,
                      [row(5, parent_id=6), row(5, parent_id=7)], [row(True)]):
            with self.assertRaises(source.YandeError):
                self.client.related(seeds)
        self.open.assert_not_called()
        self.open.side_effect = [response([row(6, parent_id=5), row(7, parent_id=5)])]
        with patch.object(source, "_MAX_POSTS", 1), self.assertRaises(source.YandeError):
            self.client.related([row(5, has_children=True)])
        self.open.side_effect = [response([row(6, parent_id=5)])]
        with patch.object(source, "_MAX_PAGES", 1), patch.object(source, "_RELATED_PAGE", 1):
            with self.assertRaises(source.YandeError):
                self.client.related([row(5, has_children=True)])

    def test_bad_ids_are_refused_before_request(self):
        for invalid in (0, -3, 2**31, "2", None, True):
            with self.assertRaises(source.YandeError):
                self.client.post(invalid)
            with self.assertRaises(source.YandeError):
                self.client.pool(invalid)
        with self.assertRaises(source.YandeError):
            self.client.posts(list(range(1, 2002)))
        self.open.assert_not_called()

    def test_malformed_responses_cannot_look_like_a_missing_post(self):
        for invalid in (response(b"not json"), response([], "text/html"), response([], status=206),
                        response({"error": "no"}), response([row(7)]), response([row(5), row(5)]),
                        response([], **{"Content-Length": "9000000"})):
            self.open.return_value = invalid
            with self.assertRaises(source.YandeError):
                self.client.posts([5, 6])

    def test_retries_transient_errors_and_respects_backoff(self):
        self.open.side_effect = [TimeoutError(), HTTPError("url", 429, "", {"Retry-After": "4"}, None),
                                 response([row()])]
        self.assertEqual(self.client.post(5), row(parent_id=None, has_children=False))
        self.assertEqual(self.open.call_count, 3)
        self.assertGreater(self.sleep.call_args.args[0], 3)
        self.open.reset_mock()
        self.open.side_effect = TimeoutError()
        with self.assertRaises(source.YandeError):
            self.client.post(5)
        self.assertEqual(self.open.call_count, 3)

    def test_no_redirects_or_immediate_retry_on_long_retry_after(self):
        self.assertIsNone(source._NoRedirects().redirect_request(None, None, 302, "", {}, "https://elsewhere/"))
        for code in (302, 403, 429):
            self.open.reset_mock()
            self.open.side_effect = HTTPError("url", code, "secret", {"Retry-After": "30"}, None)
            with self.assertRaisesRegex(source.YandeError, str(code)) as error:
                self.client.post(5)
            self.assertNotIn("secret", str(error.exception))
            self.open.assert_called_once()

    def test_download_revalidates_destination_rating_status_sizes_and_original_url(self):
        url = row()["file_url"]
        for invalid in (url.replace("https:", "http:"), url.replace("files.", "user@files."),
                        url.replace(".re/", ".re.fake/"), url.replace("/image/", "/sample/"),
                        url.replace(".re/", ".re:8080/"), url.replace("%20", "%2F"),
                        url.replace(row()["md5"], "0" * 32), url.replace("%205%", "%206%"),
                        url + "?a=.png", url + "#.png"):
            with self.assertRaises(source.YandeError):
                self.client.download(row(file_url=invalid), self.dest)
        for invalid in (row(rating="q"), row(rating="e"), row(rating=""), row(status="deleted"),
                        row(is_held=True), row(is_pending=True), row(file_size=2**30), row(width=2**20),
                        row(width=10000, height=10000), row(md5=""), row(file_ext="jpg")):
            with self.assertRaises(source.YandeError):
                self.client.download(invalid, self.dest)
        with self.assertRaises(source.YandeError):
            self.client.download(row(), Path("relative.jpg"))
        self.open.assert_not_called()

    def test_download_originals_and_preserve_existing_files(self):
        for ext, fmt in source._FORMATS.items():
            data = picture(fmt)
            self.open.return_value = response(data, f"image/{fmt.lower()}")
            dest = self.root / f"page.{ext}"
            self.client.download(row(data=data, ext=ext), dest)
            self.assertEqual(dest.read_bytes(), data)
            with self.assertRaises(FileExistsError):
                self.client.download(row(), dest)
            self.assertEqual(dest.read_bytes(), data)

    def test_partial_retry_restarts_and_does_not_clobber_racing_writer(self):
        first = response(PNG, "image/png")
        self.enterContext(patch.object(first, "read1", side_effect=[PNG[:8], TimeoutError()]))
        self.open.side_effect = [first, response(PNG, "image/png")]
        self.client.download(row(), self.dest)
        self.assertEqual(self.dest.read_bytes(), PNG)
        other = self.root / "another.png"

        def racing_writer(*args, **kwargs):
            other.write_bytes(b"existing")
            return response(PNG, "image/png")

        self.open.side_effect = racing_writer
        with self.assertRaises(FileExistsError):
            self.client.download(row(), other)
        self.assertEqual(other.read_bytes(), b"existing")
        self.assertEqual(set(self.root.iterdir()), {self.dest, other})

    def test_corrupt_downloads_and_size_mismatches_leave_no_file(self):
        bad_jpg = picture("JPEG")[:-8]
        for metadata, invalid in (
            (row(), response(PNG, "text/html")), (row(), response(PNG[:-1], "image/png")),
            (row(), response(PNG + b"x", "image/png")), (row(), response(b"x" * len(PNG), "image/png")),
            (row(), response(PNG, "image/png", **{"Content-Length": "1"})),
            (row(width=7), response(PNG, "image/png")),
            (row(data=b"bad"), response(b"bad", "image/png")),
            (row(data=bad_jpg, ext="jpg"), response(bad_jpg, "image/jpeg")),
        ):
            self.open.return_value = invalid
            with self.assertRaises(source.YandeError):
                self.client.download(metadata, self.dest)
            self.assertFalse(list(self.root.iterdir()))


if __name__ == "__main__":
    unittest.main()
