"""Local fixtures only. Exercise the same disk queue and reader used by the web app."""
from io import BytesIO
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from PIL import Image
from starlette.applications import Starlette
from starlette.requests import Request

from image_manager import reader, service as albums
from site_collection import index, query, thumbnail, web
from work_catalog_yaml.api_runtime import ApiWorkQueue, WorkQueueBusy


class SiteThumbnailTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ws = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for part in ("config", "data", "images", "other"):
            (self.ws / part).mkdir()
        self.media = self.ws / "images"
        self.other = self.ws / "other"
        self.enterContext(patch.dict(os.environ, MEDIA_MANAGER_WORKSPACE_ROOT=str(self.ws),
                                     NIMDA_WORKSPACE_ROOT=""))
        self.enterContext(patch.object(index, "_current", None))
        self.addCleanup(self.reset_index)
        self.queue = ApiWorkQueue()
        self.addAsyncCleanup(self.queue.close)

    def reset_index(self):
        thumbnail._owners.cache_clear()
        thumbnail._pages.cache_clear()
        if index._current:
            index._current.db.close()

    async def get(self, kind, number, method="GET", query=b""):
        app = SimpleNamespace(state=SimpleNamespace(api_disk_queue=self.queue))
        req = Request({"type": "http", "method": method, "app": app, "query_string": query,
                       "path_params": {"kind": kind, "number": number}})
        return await thumbnail.thumbnail(req)

    @staticmethod
    def register(pool, *versions, sources=()):
        row = {"title": f"Album {pool}", "sources": [
            {"platform": "yande.re", "kind": "pool", "externalId": str(pool)}, *sources],
               "variants": [{"path": str(root), "yandePostIds": ids} for root, ids in versions]}
        return albums.save({"revision": albums.list_albums({})["revision"], "album": row})

    async def test_post_uses_correct_page_and_reuses_catalog_folder_and_reader_cache(self):
        self.register(8, (self.media, ["11", "12"]))
        one, two = self.media / "yande.re 0011.png", self.media / "Yande.re_12 sample.png"
        Image.new("RGB", (800, 400), "green").save(one)
        Image.new("RGB", (400, 800), "blue").save(two)
        with (patch.object(albums, "list_albums", wraps=albums.list_albums) as listing,
              patch.object(reader, "list_files", wraps=reader.list_files) as files,
              patch.object(reader, "_preview", wraps=reader._preview) as decode):
            a, b = await self.get("post", 11), await self.get("post", 12)
            head = await self.get("post", 11, "HEAD")
            self.assertEqual((a.status_code, b.status_code, head.status_code), (200, 200, 200))
            self.assertEqual((listing.call_count, files.call_count, decode.call_count), (1, 1, 2))
        self.assertEqual(head.body, b"")
        self.assertEqual(int(head.headers["content-length"]), len(a.body))
        self.assertEqual(a.headers["content-type"], "image/jpeg")
        self.assertEqual(a.headers["cross-origin-resource-policy"], "same-origin")
        self.assertEqual(a.headers["x-content-type-options"], "nosniff")
        self.assertIn("no-store", a.headers["cache-control"])
        with Image.open(BytesIO(a.body)) as first, Image.open(BytesIO(b.body)) as second:
            self.assertEqual((first.size, second.size), ((320, 160), (160, 320)))
        Image.new("RGB", (8, 4), "red").save(one)
        self.assertNotEqual((await self.get("post", 11)).body, a.body)

    async def test_pool_skips_missing_version_and_uses_first_direct_image_in_natural_order(self):
        self.register(401, (self.ws / "missing", []), (self.media, []))
        (self.media / "1.png").mkdir()
        Image.new("RGB", (9, 9)).save(self.media / "1.png" / "nested.png")
        Image.new("RGB", (1, 10)).save(self.media / "10.png")
        Image.new("RGB", (2, 7)).save(self.media / "2.png")
        response = await self.get("pool", 401)
        self.assertEqual(response.status_code, 200)
        with Image.open(BytesIO(response.body)) as image:
            self.assertEqual(image.size, (2, 7))

    async def test_post_uses_only_declared_files_even_when_album_folders_are_shared(self):
        for number, size in [(11, (12, 9)), (1011, (7, 10))]:
            filename = f"yande.re {number} real.png"
            Image.new("RGB", size).save(self.media / filename)
            Image.new("RGB", (1, 1)).save(self.media / f"yande.re {number} 0.png")
            row = dict(title=str(number), directory=str(self.media), archiveState="Loose",
                       variants=[dict(path=str(self.media), imageCount=1, fileNames=[filename],
                                      yandePostIds=[str(number)])])
            albums.save({"revision": albums.list_albums({})["revision"], "album": row})
        for number, size in [(11, (12, 9)), (1011, (7, 10))]:
            response = await self.get("post", number)
            self.assertEqual(response.status_code, 200)
            with Image.open(BytesIO(response.body)) as image:
                self.assertEqual(image.size, size)
        (self.media / "yande.re 11 real.png").unlink()
        self.assertEqual((await self.get("post", 11)).status_code, 404)

    async def test_post_does_not_use_unregistered_version_unrelated_cover_or_other_album(self):
        self.register(7, (self.media, ["5"]), (self.other, ["15"]),
                      sources=[{"platform": "yande.re", "kind": "post", "externalId": "42"}])
        Image.new("RGB", (10, 20)).save(self.media / "yande.re 15.png")
        Image.new("RGB", (20, 10)).save(self.other / "yande.re 5.png")
        Image.new("RGB", (30, 10)).save(self.other / "yande.re 42.png")
        with patch.object(reader, "thumbnail", side_effect=AssertionError):
            for post in (5, 15, 42, 99):
                self.assertEqual((await self.get("post", post)).status_code, 404)
        # A relinked album must invalidate the cached owner without restarting the app.
        row = albums.list_albums({})["albums"][0]
        row["variants"][1]["yandePostIds"].append("5")
        albums.save({"revision": albums.list_albums({})["revision"], "album": row})
        self.assertEqual((await self.get("post", 5)).status_code, 200)
        self.register(10, (self.ws / "spare", ["5"]))
        self.assertEqual((await self.get("post", 5)).status_code, 404)

    async def test_catalog_change_during_decode_or_directory_disappearance_is_not_served(self):
        state = self.register(1, (self.media, ["11"]))
        picture = self.media / "yande.re 11.png"
        Image.new("RGB", (4, 8)).save(picture)
        row = state["albums"][0]

        def switch(path):
            row["variants"][0]["path"] = str(self.other)
            albums.save({"revision": state["revision"], "album": row})
            return b"stale"

        with patch.object(reader, "thumbnail", side_effect=switch):
            self.assertEqual((await self.get("post", 11)).status_code, 404)
        self.assertEqual((await self.get("post", 11)).status_code, 404)
        replacement = self.other / picture.name
        Image.new("RGB", (12, 12)).save(replacement)
        self.assertEqual((await self.get("post", 11)).status_code, 200)
        replacement.unlink()
        self.assertEqual((await self.get("post", 11)).status_code, 404)

    async def test_only_identifiers_are_accepted_and_unavailable_queue_reports_retry(self):
        with patch.object(self.queue, "run", new_callable=AsyncMock) as work:
            for kind, number in [("album", 42), ("pool", -1), ("post", True), ("post", "1"),
                                 ("pool", 2**31), ("../", 5)]:
                self.assertEqual((await self.get(kind, number)).status_code, 404)
            self.assertEqual((await self.get("pool", 1, query=b"path=file")).status_code, 404)
            work.assert_not_awaited()
            work.side_effect = WorkQueueBusy("busy")
            response = await self.get("pool", 1)
            self.assertEqual((response.status_code, response.headers["retry-after"]), (503, "1"))
        self.queue.begin_shutdown()
        self.assertEqual((await self.get("pool", 1)).status_code, 503)

    async def test_advertised_pool_and_post_links_work_through_registered_routes(self):
        app = Starlette(routes=web.routes(None, SimpleNamespace(call=None)))
        app.state.api_disk_queue = self.queue
        self.register(8, (self.media, ["51"]))
        Image.new("RGB", (10, 5)).save(self.media / "yande.re 51.png")

        async def send(message):
            sent.append(message)

        for kind in ("pool", "post"):
            with index._LOCK:
                item, = query.inspect(index.current(), {"view": "resources", "kind": kind})["items"]
            path = item["cover_url"]
            self.assertTrue(path.startswith("/api/site-collection/thumbnail/"))
            sent = []
            await app({"type": "http", "path": path.removeprefix("/api"), "method": "GET", "headers": [],
                       "query_string": b"", "http_version": "1.1"}, None, send)
            self.assertEqual(sent[0]["status"], 200)
            self.assertEqual(sent[1]["body"][:2], b"\xff\xd8")


if __name__ == "__main__":
    unittest.main()
