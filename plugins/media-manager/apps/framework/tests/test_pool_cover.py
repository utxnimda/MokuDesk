"""Real ASGI Pool cover route with no network, original downloads or workspace writes."""
import asyncio
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import call, patch

from PIL import Image

from image_manager.yande_source import YandeError, YandeNotFound, YandeSource
from site_collection.download_queue import DownloadQueue
from work_catalog_yaml.api_runtime import WorkQueueBusy
from work_catalog_yaml.jp_tv.browse_app import build_jp_tv_browse_app


class PoolCoverTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (self.root / "config").mkdir()
        (self.root / "data").mkdir()
        self.enterContext(patch.dict(os.environ, MEDIA_MANAGER_WORKSPACE_ROOT=str(self.root), NIMDA_WORKSPACE_ROOT=""))
        self.cover = self.enterContext(patch.object(YandeSource, "pool_cover"))
        for cls, method in ((YandeSource, "_get"), (YandeSource, "download"), (DownloadQueue, "call")):
            self.enterContext(patch.object(cls, method, side_effect=AssertionError(f"Unexpected {method}")))
        self.app = build_jp_tv_browse_app(operation_log_root=self.root / "data" / "logs")
        await self.enterAsyncContext(self.app.router.lifespan_context(self.app))
        self.before = set(self.root.rglob("*"))

    async def asyncTearDown(self):
        self.assertEqual(set(self.root.rglob("*")), self.before)

    async def fetch(self, *chunks, method="POST", headers=(), query=b"", mime=b"application/json"):
        # The shared JSON request helper decodes the body; keep JPEG bytes intact.
        messages = []
        pending = list(chunks or [b'{"pool_id":42}'])

        async def receive():
            if pending:
                return {"type": "http.request", "body": pending.pop(0), "more_body": bool(pending)}
            await asyncio.Event().wait()

        async def send(message):
            messages.append(message)

        path = "/api/site-collection/pool-cover"
        await self.app({
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": method, "scheme": "http", "path": path, "raw_path": path.encode(),
            "root_path": "", "query_string": query, "server": ("127.0.0.1", 8765),
            "client": ("127.0.0.1", 12345),
            "headers": [(b"host", b"127.0.0.1:8765"), (b"content-type", mime), *headers],
        }, receive, send)
        response = next(m for m in messages if m["type"] == "http.response.start")
        payload = b"".join(m["body"] for m in messages if m["type"] == "http.response.body")
        return response["status"], dict(response["headers"]), payload

    async def test_jpeg_is_transient_and_uses_bounded_network_lane(self):
        image = BytesIO()
        Image.new("RGB", (4, 3)).save(image, format="JPEG")

        def read(number):
            self.assertTrue(threading.current_thread().name.startswith("nimda-provider"))
            return image.getvalue()

        self.cover.side_effect = read
        self.cover.assert_not_called()
        for _ in range(2):
            status, headers, raw = await self.fetch(b'{"pool_id":', b'42}', mime=b"application/json; charset=UTF-8",
                                                   headers=[(b"origin", b"http://127.0.0.1:8765")])
            self.assertEqual((status, headers[b"content-type"], raw), (200, b"image/jpeg", image.getvalue()))
            self.assertEqual(headers[b"cache-control"], b"no-store")
            self.assertEqual(headers[b"cross-origin-resource-policy"], b"same-origin")
            self.assertEqual(headers[b"x-content-type-options"], b"nosniff")
            self.assertNotIn(b"x-nimda-operation-id", headers)
        self.assertEqual(self.cover.call_args_list, [call(42), call(42)])

    async def test_without_safe_cover_is_distinct_from_failure(self):
        self.cover.return_value = None
        status, headers, raw = await self.fetch()
        self.assertEqual((status, headers[b"cache-control"], raw), (204, b"no-store", b""))
        for error, expected in ((YandeNotFound, 404), (YandeError, 502), (TimeoutError, 502)):
            self.cover.side_effect = error("https://example.invalid/private")
            status, headers, raw = await self.fetch()
            self.assertEqual((status, headers[b"cache-control"]), (expected, b"no-store"))
            self.assertFalse(json.loads(raw)["ok"])
            self.assertNotIn(b"example.invalid", raw)

    async def test_only_strict_same_origin_post_can_contact_provider(self):
        for body in (b"", b"\xff", b"null", b"[]", b"{}", b'{"pool_id":42,"pool_id":43}',
                     b'{"pool_id":42,"url":"https://example.invalid/"}',
                     *(json.dumps({"pool_id": n}).encode() for n in (None, True, -1, 0, 2.5, "42", 2147483648))):
            with self.subTest(body=body):
                status, headers, raw = await self.fetch(body)
                self.assertEqual((status, headers[b"cache-control"]), (400, b"no-store"))
                self.assertFalse(json.loads(raw)["ok"])
        for options, expected in (
            (dict(method="GET"), 405), (dict(mime=b"text/plain"), 415),
            (dict(query=b"url=https://example.invalid/"), 400),
            (dict(headers=[(b"content-length", b"999")]), 413),
            (dict(headers=[(b"content-length", b"-1")]), 400),
            (dict(headers=[(b"content-length", b"1")]), 400),
            (dict(headers=[(b"sec-fetch-site", b"cross-site")]), 403),
            (dict(headers=[(b"origin", b"http://127.0.0.1:8766")]), 403),
        ):
            with self.subTest(options=options):
                self.assertEqual((await self.fetch(**options))[0], expected)
        self.assertEqual((await self.fetch(b" " * 100, b" " * 100, b'{"pool_id":42}'))[0], 413)
        self.cover.assert_not_called()

    async def test_queue_busy_or_closed_never_falls_back_to_inline_fetch(self):
        queue = self.app.state.api_network_queue
        with patch.object(queue, "run", side_effect=WorkQueueBusy("busy")):
            status, headers, raw = await self.fetch()
            self.assertEqual((status, headers[b"retry-after"], json.loads(raw)["ok"]), (503, b"1", False))
        queue.begin_shutdown()
        status, headers, raw = await self.fetch()
        self.assertEqual((status, headers[b"cache-control"], json.loads(raw)["ok"]), (503, b"no-store", False))
        self.cover.assert_not_called()


if __name__ == "__main__":
    unittest.main()
