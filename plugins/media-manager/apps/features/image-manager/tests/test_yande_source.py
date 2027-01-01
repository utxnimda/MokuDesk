from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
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


def interrupted(prefix, mime="image/png"):
    first = response(prefix, mime)
    first.read1 = Mock(side_effect=[prefix, TimeoutError()])
    return first


def partial_png(offset, payload=None, **headers):
    expected = {"Content-Range": f"bytes {offset}-{len(PNG) - 1}/{len(PNG)}",
                "Content-Length": str(len(PNG) - offset)}
    return response(PNG[offset:] if payload is None else payload, "image/png", 206, **(expected | headers))


def pool(*ids, **overrides):
    return {"id": 8, "post_count": 3, "name": "Test", "posts": [row(i) for i in ids], **overrides}


def preview_row(post_id=5, **overrides):
    item = row(post_id, data=PNG + str(post_id).encode())
    digest = item["md5"]
    return {
        **item, "preview_width": 3, "preview_height": 2, "actual_preview_width": 5, "actual_preview_height": 4,
        "preview_url": f"https://assets.yande.re/data/preview/{digest[:2]}/{digest[2:4]}/{digest}.jpg",
        "sample_url": "https://files.yande.re/sample/forbidden.jpg", **overrides,
    }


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

    def test_workspace_route_is_lazy_and_used_only_for_originals(self):
        route = Mock(return_value=None)
        client = source.YandeSource(original_opener_factory=route)
        with patch.object(client._opener, "open", side_effect=[response([row()]), response(PNG, "image/png")]) as direct:
            post = client.post(5)
            route.assert_not_called()
            client.download(post, self.dest)
            route.assert_called_once_with()
            self.assertEqual(direct.call_count, 2)
            self.assertEqual(self.dest.read_bytes(), PNG)

    def test_pool_cover_preserves_order_skips_unsafe_and_strips_metadata(self):
        data = io.BytesIO()
        Image.new("RGB", (5, 4), "green").save(data, format="JPEG", comment=b"remove-me", icc_profile=b"profile")
        first = preview_row(21)
        rows = [preview_row(18, rating="q"), first, preview_row(3)]
        self.open.side_effect = [response(pool(posts=rows)), response(data.getvalue(), "image/jpeg")]
        result = self.client.pool_cover(8)
        self.assertEqual([c.args[0].full_url for c in self.open.call_args_list],
                         ["https://yande.re/pool/show.json?id=8&page=1", first["preview_url"]])
        self.assertEqual(self.open.call_args.args[0].get_header("Accept"), "image/jpeg")
        self.assertTrue(all(c.kwargs["timeout"] <= 8 for c in self.open.call_args_list))
        self.sleep.assert_called_once()
        with Image.open(io.BytesIO(result)) as image:
            image.load()
            self.assertEqual((image.format, image.size, image.mode), ("JPEG", (5, 4), "RGB"))
            self.assertNotIn("comment", image.info)
            self.assertNotIn("icc_profile", image.info)
        self.assertFalse(list(self.root.iterdir()))

    def test_pool_cover_no_safe_preview_never_requests_images_or_another_page(self):
        unavailable = [{"rating": value} for value in ("q", "e", None, "safe")]
        unavailable += [{"status": "deleted"}, {"status": "pending"}, {"is_held": True}, {"is_pending": True},
                        {"unavailable": "blocked"}, {"preview_url": None}]
        rows = [preview_row(index, **fields) for index, fields in enumerate(unavailable, 1)]
        for data in [pool(posts=rows, post_count=100), pool(post_count=0),
                     pool(posts=[preview_row()], is_public=False)]:
            self.open.reset_mock()
            self.open.return_value = response(data)
            self.assertIsNone(self.client.pool_cover(8))
            self.open.assert_called_once()

    def test_pool_cover_does_not_require_a_pool_revision_or_original_fields(self):
        item = preview_row(is_held=False, is_shown_in_index=False)
        for field in ("file_size", "file_url", "file_ext"):
            del item[field]
        data = {"id": 8, "post_count": 123, "is_public": True, "posts": [item]}
        self.open.side_effect = [response(data), response(picture("JPEG"), "image/jpeg")]
        self.assertTrue(self.client.pool_cover(8))
        self.assertEqual(self.open.call_args.args[0].full_url, item["preview_url"])

    def test_pool_cover_refuses_wrong_numbers_and_invalid_metadata(self):
        for invalid in (0, True, "8", 2**31):
            with self.assertRaises(source.YandeError):
                self.client.pool_cover(invalid)
        self.open.assert_not_called()
        invalid_rows = [preview_row(True), preview_row(pool_id=9), preview_row(md5=""),
                        preview_row(id=6), preview_row(file_url=preview_row(6)["file_url"]),
                        preview_row(actual_preview_width=True), preview_row(actual_preview_height=513)]
        for data in ([None, pool(id=9), pool(post_count=True), pool(1, post_count=0), pool(posts={}),
                      pool(posts=[preview_row()] * 2)] + [pool(posts=[item]) for item in invalid_rows]):
            self.open.reset_mock()
            self.open.return_value = response(data)
            with self.assertRaises(source.YandeError):
                self.client.pool_cover(8)
            self.open.assert_called_once()

    def test_pool_cover_checks_exact_thumbnail_path_and_digest_before_request(self):
        item = preview_row()
        url = item["preview_url"]
        for invalid in [url.replace("https:", "http:"), url.replace("assets.", "user@assets."),
                        url.replace("assets.", "files."), url.replace(".re/", ".re.fake/"),
                        url.replace(".re/", ".re:443/"), url.replace("/preview/", "/preview/a/../"),
                        url.replace("/preview/", "/image/"), url + "#x", url + "?a",
                        url.replace(item["md5"], "0" * 32), preview_row(7)["preview_url"],
                        item["sample_url"], item["file_url"]]:
            self.open.reset_mock()
            self.open.return_value = response(pool(posts=[preview_row(preview_url=invalid)]))
            with self.assertRaises(source.YandeError):
                self.client.pool_cover(8)
            self.open.assert_called_once()

    def test_pool_cover_refuses_redirects_wrong_types_oversize_and_corruption(self):
        jpg = picture("JPEG")
        redirected = response(jpg, "image/jpeg")
        redirected.url = "https://bad.example"
        for invalid in [HTTPError("url", 302, "", {"Location": "https://bad.example"}, None),
                        redirected,
                        response(jpg, "image/jpeg", status=206), response(jpg, "text/html"),
                        response(PNG, "image/jpeg"), response(jpg[:-8], "image/jpeg"),
                        response(jpg, "image/jpeg", **{"Content-Length": str(source._PREVIEW_BYTES + 1)}),
                        response(b"x" * (source._PREVIEW_BYTES + 1), "image/jpeg")]:
            self.open.reset_mock()
            self.open.side_effect = [response(pool(posts=[preview_row()])), invalid]
            with self.assertRaises(source.YandeError):
                self.client.pool_cover(8)
            self.assertEqual(self.open.call_count, 2)
        self.open.side_effect = [response(pool(posts=[preview_row(actual_preview_width=6)])),
                                 response(jpg, "image/jpeg")]
        with self.assertRaises(source.YandeError):
            self.client.pool_cover(8)

    def test_pool_cover_preview_opener_is_lazy_and_isolated_from_originals_and_metadata(self):
        original = Mock()
        route = Mock()
        client = source.YandeSource(original_opener_factory=original, preview_opener_factory=route)
        preview = preview_row()
        route.return_value.open.return_value = response(picture("JPEG"), "image/jpeg")
        with patch.object(client._opener, "open", side_effect=[
            response(pool(posts=[preview_row(rating="q")])), response(pool(posts=[preview]))
        ]) as metadata:
            self.assertIsNone(client.pool_cover(8))
            route.assert_not_called()
            self.assertTrue(client.pool_cover(8))
            self.assertEqual(metadata.call_count, 2)
        original.assert_not_called()
        route.assert_called_once_with()
        route.return_value.open.assert_called_once()
        self.assertEqual(route.return_value.open.call_args.args[0].full_url, preview["preview_url"])

    def test_pool_cover_timeout_is_bounded_and_does_not_return_a_missing_preview(self):
        self.open.side_effect = [response(pool(posts=[preview_row()])), TimeoutError(), TimeoutError()]
        with self.assertRaisesRegex(source.YandeError, "assets.yande.re"):
            self.client.pool_cover(8)
        self.assertEqual(self.open.call_count, 3)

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

    def test_slow_original_progress_can_pass_two_minutes(self):
        buf = io.BytesIO()
        Image.new("RGB", (960, 680), "blue").save(buf, format="PNG", compress_level=0)
        data = buf.getvalue()
        stream = response(data, "image/png")
        self.open.return_value = stream
        with patch.object(source.time, "monotonic", return_value=0) as clock:
            def read_slowly(size):
                block = stream.read(min(size, 16 * 1024))
                clock.return_value += len(block) / (10 * 1024)
                return block

            stream.read1 = read_slowly
            self.client.download(row(data=data, width=960, height=680), self.dest)
            self.assertGreater(clock.return_value, 190)
        self.open.assert_called_once()
        self.assertEqual(self.open.call_args.kwargs["timeout"], 45)
        self.assertEqual(self.dest.read_bytes(), data)

    def test_original_still_has_a_total_deadline_despite_small_progress(self):
        stream = response(PNG, "image/png")
        self.open.return_value = stream
        with patch.object(source.time, "monotonic", return_value=0) as clock:
            def trickle(size):
                clock.return_value += 30
                return stream.read(1)

            stream.read1 = trickle
            with self.assertRaisesRegex(source.YandeError, "超时"):
                self.client.download(row(), self.dest)
        self.assertFalse(list(self.root.iterdir()))

    def test_partial_original_resumes_from_received_offset_and_keeps_progress(self):
        progress = []
        self.client._progress = lambda post, done: progress.append(done)
        # The second connection ends early without raising a socket error.
        self.open.side_effect = [interrupted(PNG[:8]), partial_png(8, PNG[8:25]), partial_png(25)]
        self.client.download(row(), self.dest)
        self.assertEqual([c.args[0].get_header("Range") for c in self.open.call_args_list],
                         [None, "bytes=8-", "bytes=25-"])
        self.assertIn(8, progress)
        self.assertIn(25, progress)
        self.assertEqual(progress, sorted(progress))
        self.assertEqual(progress[-1], len(PNG))
        self.assertEqual(self.dest.read_bytes(), PNG)

    def test_unsolicited_range_cannot_publish_even_a_complete_png(self):
        for invalid in [partial_png(0), response(PNG, "image/png", **{"Content-Range": "bytes 0-7/8"})]:
            self.open.return_value = invalid
            with self.assertRaises(source.YandeError):
                self.client.download(row(), self.dest)
            self.assertFalse(list(self.root.iterdir()))

    def test_bad_partial_response_never_publishes_an_original(self):
        size = len(PNG)
        for changes in [{"Content-Range": ""}, {"Content-Range": f"bytes 7-{size - 1}/{size}"},
                        {"Content-Range": f"bytes 8-{size - 2}/{size}"},
                        {"Content-Range": f"bytes 8-{size - 1}/{size + 1}"},
                        {"Content-Length": str(size)}, {"Content-Type": "text/html"}]:
            with self.subTest(changes=changes):
                self.open.side_effect = [interrupted(PNG[:8]), partial_png(8, **changes)]
                with self.assertRaises(source.YandeError):
                    self.client.download(row(), self.dest)
                self.assertFalse(list(self.root.iterdir()))
        self.open.side_effect = [interrupted(PNG[:8]), partial_png(8, b"x" * (size - 8))]
        with self.assertRaisesRegex(source.YandeError, "MD5"):
            self.client.download(row(), self.dest)
        self.assertFalse(list(self.root.iterdir()))

    def test_unsatisfiable_range_retries_whole_original(self):
        self.open.side_effect = [interrupted(PNG[:8]), HTTPError("url", 416, "", {}, None),
                                 response(PNG, "image/png")]
        self.client.download(row(), self.dest)
        self.assertEqual([c.args[0].get_header("Range") for c in self.open.call_args_list], [None, "bytes=8-", None])
        self.assertEqual(self.dest.read_bytes(), PNG)

    def test_partial_metadata_always_restarts_without_range(self):
        self.open.side_effect = [interrupted(b"[", "application/json"), response([row()])]
        self.assertEqual(self.client.post(5)["id"], 5)
        self.assertEqual([c.kwargs["timeout"] for c in self.open.call_args_list], [15, 15])
        self.assertFalse(any(c.args[0].has_header("Range") for c in self.open.call_args_list))

    def test_ignored_range_restarts_and_does_not_clobber_racing_writer(self):
        self.open.side_effect = [interrupted(PNG[:8]), response(PNG, "image/png")]
        self.client.download(row(), self.dest)
        self.assertEqual(self.open.call_args.args[0].get_header("Range"), "bytes=8-")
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
