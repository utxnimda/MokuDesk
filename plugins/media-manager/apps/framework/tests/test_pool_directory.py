"""Explicit Pool discovery uses the network queue, never the download queue."""
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from image_manager import service as albums
from image_manager.yande_source import YandeError, YandeSource
from site_collection import ledger, service
from test_api_runtime import request
from work_catalog_yaml.jp_tv.browse_app import build_jp_tv_browse_app


def entry(number, **fields):
    return {"id": number, "name": f"Sample_{number}", "post_count": 8, **fields}


class DirectoryTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (self.root / "config").mkdir()
        (self.root / "data").mkdir()
        self.enterContext(patch.dict(os.environ, MEDIA_MANAGER_WORKSPACE_ROOT=str(self.root), NIMDA_WORKSPACE_ROOT=""))
        self.network = self.enterContext(patch.object(YandeSource, "_get", side_effect=AssertionError("Unexpected HTTP")))
        self.app = build_jp_tv_browse_app()
        await self.enterAsyncContext(self.app.router.lifespan_context(self.app))

    async def browse(self, **body):
        return await request(self.app, "/api/site-collection/pool-directory",
                             method="POST", body=json.dumps(body).encode())

    async def test_read_only_explicit_page_on_network_queue(self):
        def fetch(url, stream):
            self.assertTrue(threading.current_thread().name.startswith("nimda-provider"))
            self.assertEqual(url, "https://yande.re/pool.json?page=3&order=id")
            rows = [entry(n, description="not returned", preview_url="https://invalid.example/image")
                    for n in range(50, 30, -1)]
            stream.write(json.dumps(rows).encode())

        self.network.side_effect = fetch
        self.network.assert_not_called()
        status, data = await self.browse(page=3)
        self.assertEqual((status, data["status"], data["page"], data["page_size"], data["has_more"]),
                         (200, "ok", 3, 20, True))
        self.assertEqual([r["number"] for r in data["items"]], list(range(50, 30, -1)))
        self.assertNotIn("https://", json.dumps(data))
        self.assertNotIn("not returned", json.dumps(data))
        for row in data["items"]:
            self.assertFalse(any(row[k] for k in ("local_record", "registered", "checked", "undownloaded", "cover_url")))
            self.assertEqual((row["state"], row["directory_total"], row["total"]), ("unknown", 8, 0))
        self.network.assert_called_once()
        self.assertFalse(ledger.root().exists())
        self.assertFalse(albums.list_albums({})["albums"])

    async def test_overlay_retains_local_verification_and_ownership(self):
        albums.save(dict(revision=albums.list_albums({})["revision"], album=dict(
            title="My book", sources=[dict(platform="yande.re", kind="pool", externalId="42")],
            variants=[dict(path=str(self.root / "book"), label="book", imageCount=1)])))
        session = service.SiteSession()
        for args in [dict(action="decision", number=42, decision="later"), dict(action="scan", number=41)]:
            missing = dict(number=41, title="Old", state="missing", total=1, missing=1, verified=0, variants=0,
                           reason="", items=[dict(post_id=10, status="missing")])
            with patch("site_collection.yande.scan", return_value=[missing]):
                plan = session.call("preview_site_change", args)
            session.call("apply_site_change", dict(plan_id=plan["plan_id"], summary=plan["summary"]))
        before = {f.name: f.read_bytes() for f in ledger.root().glob("*.json")}
        with patch.object(YandeSource, "_json", return_value=[entry(42), entry(41)]):
            status, data = await self.browse(page=1)
        self.assertEqual(status, 200)
        self.assertFalse(data["has_more"])
        linked, missing = data["items"]
        self.assertTrue(linked["registered"] and linked["local_record"])
        self.assertEqual((linked["title"], linked["decision"]), ("Sample 42", "later"))
        self.assertEqual(linked["cover_url"], "/api/site-collection/thumbnail/pool/42")
        self.assertTrue(missing["undownloaded"] and missing["checked"])
        self.assertEqual((missing["total"], missing["missing"], missing["directory_total"]), (1, 1, 8))
        self.assertEqual(before, {f.name: f.read_bytes() for f in ledger.root().glob("*.json")})

    async def test_invalid_and_cross_origin_requests_do_not_go_online(self):
        for body in [{}, {"page": True}, {"page": "1"}, {"page": 0}, {"page": 1, "url": "https://example.invalid"}]:
            self.assertEqual((await self.browse(**body))[0], 400)
        status, _ = await request(self.app, "/api/site-collection/pool-directory", method="POST",
                                  body=b'{"page":1}', headers=[(b"sec-fetch-site", b"cross-site")])
        self.assertEqual(status, 403)
        self.network.assert_not_called()

    async def test_empty_page_and_failure_are_different(self):
        with patch.object(YandeSource, "_json", return_value=[]):
            status, data = await self.browse(page=2)
            self.assertEqual((status, data["items"], data["has_more"]), (200, [], False))
        with patch.object(YandeSource, "_json", side_effect=YandeError("读取超时")):
            status, data = await self.browse(page=2)
            self.assertEqual(status, 400)
            self.assertIn("读取超时", data["error"])
        self.assertFalse(ledger.root().exists())

    def test_remote_response_is_bounded_and_validated(self):
        source = YandeSource()
        for rows in [{}, [None], [entry(True)], [entry(1, name="bad\nname")], [entry(2, post_count=-1)],
                     [entry(1), entry(1)], [entry(1), entry(2)], [entry(n) for n in range(22, 1, -1)]]:
            with self.subTest(rows=rows), patch.object(source, "_json", return_value=rows):
                with self.assertRaises(YandeError):
                    source.pool_directory(1)


if __name__ == "__main__":
    unittest.main()
