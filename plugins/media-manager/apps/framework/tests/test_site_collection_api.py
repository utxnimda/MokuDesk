"""Real router, request queue, per-application plan isolation and response reporting."""
import asyncio
import json
from hashlib import md5
from io import BytesIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from PIL import Image

from image_manager import service as albums
from image_manager.yande_source import YandeSource
from test_api_runtime import request
from work_catalog_yaml.jp_tv.browse_app import build_jp_tv_browse_app


def original_response(data):
    response = BytesIO(data)
    response.status = 200
    response.headers = {"Content-Type": "image/png"}
    return response


class SiteApiTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / "config").mkdir()
        (self.root / "data").mkdir()
        env = patch.dict(os.environ, MEDIA_MANAGER_WORKSPACE_ROOT=str(self.root), NIMDA_WORKSPACE_ROOT="")
        env.start()
        self.addCleanup(env.stop)
        self.app = build_jp_tv_browse_app()
        self.lifespan = self.app.router.lifespan_context(self.app)
        await self.lifespan.__aenter__()
        self.addAsyncCleanup(self.lifespan.__aexit__, None, None, None)

    async def post(self, endpoint, **body):
        self.operation = str(uuid4())
        return await request(self.app, "/api/site-collection/" + endpoint, method="POST",
                             headers=[(b"x-nimda-operation-id", self.operation.encode())],
                             body=json.dumps(body).encode())

    async def test_download_panel_reads_without_start_and_cannot_select_an_arbitrary_path(self):
        path = "/api/site-collection/download-status"
        with patch.object(YandeSource, "_json") as network:
            status, data = await request(self.app, path)
            self.assertEqual((status, data["state"], data["roots"]), (200, "idle", []))
            self.assertEqual((await request(self.app, path, query=b"action=start"))[0], 400)
            self.assertEqual((await request(self.app, path, headers=[(b"sec-fetch-site", b"cross-site")]))[0], 403)
            self.assertEqual((await self.post("download", action="start", start_id=1, end_id=1,
                                              kind="pool", root=str(self.root)))[0], 400)
            self.assertEqual((await self.post("download", action="resume"))[0], 400)
            network.assert_not_called()

    async def test_failed_lookup_does_not_turn_reading_history_into_a_failed_operation(self):
        with patch("site_collection.service.yande.scan", side_effect=TimeoutError()):
            status, preview = await self.post("preview", action="scan", number=33)
        self.assertEqual(status, 200)
        self.assertEqual(preview["items"][0]["state"], "failed")
        self.assertEqual((await self.post("inspect"))[1]["stats"]["failed"], 0)
        self.assertEqual((await self.post("apply", plan_id=preview["plan_id"], summary="bad"))[0], 400)
        self.assertEqual((await self.post("apply", plan_id=preview["plan_id"], summary=preview["summary"]))[0], 200)
        status, result = await self.post("inspect", view="pending")
        self.assertEqual(status, 200)
        self.assertEqual(result["stats"]["failed"], 1)
        self.assertEqual(result["progress"]["pool"]["next"], 33)
        self.assertEqual(self.app.state.operation_registry.snapshot(self.operation)["status"], "succeeded")

    async def test_reject_cross_operation_or_unknown_path_before_reading_media(self):
        status, preview = await self.post("preview", action="decision", decision="follow", number=4)
        self.assertEqual(status, 200)
        self.assertEqual((await self.post("plan", plan_id=preview["plan_id"]))[1]["status"], "ready")
        self.assertEqual((await self.post("sync-apply", plan_id=preview["plan_id"], summary=preview["summary"]))[0], 400)
        with patch("image_manager.yande_sync.preview") as sync:
            status, _ = await self.post("sync-preview", pool_id=4, directory="W:/not-a-target")
            self.assertEqual(status, 400)
            sync.assert_not_called()
        self.assertEqual((await self.post("inspect", url="https://example.invalid"))[0], 400)
        self.assertEqual((await self.post("apply", summary="invalid"))[0], 400)
        self.assertEqual((await self.post("preview", action="scan", number=3, note="x" * 9000))[0], 400)

    async def test_check_then_separately_confirm_sync_and_recheck_original(self):
        media = tempfile.TemporaryDirectory()
        self.addCleanup(media.cleanup)
        directory = Path(media.name).resolve()
        existing = albums.save(dict(revision=albums.list_albums({})["revision"], album={
            "title": "Offline fixture", "sources": [{"platform": "yande.re", "kind": "pool", "externalId": "42"}],
            "variants": [{"label": "Original", "path": str(directory)}]}))["albums"][0]
        image = BytesIO()
        Image.new("RGB", (8, 6), (4, 41, 24)).save(image, format="PNG")
        data = image.getvalue()
        digest = md5(data, usedforsecurity=False).hexdigest()
        metadata = dict(id=42, name="Mock", post_count=1, posts=[dict(
            id=111, status="active", rating="s", md5=digest, file_size=len(data), width=8, height=6,
            file_ext="png", file_url=f"https://files.yande.re/image/{digest}/fixture.png")])
        with (patch.object(YandeSource, "_json", return_value=metadata),
              patch("image_manager.yande_source.build_opener") as direct,
              patch("site_collection.originals.original_opener") as route):
            direct.return_value.open.side_effect = AssertionError("unexpected direct request")
            route.return_value.open.return_value = original_response(data)
            _, scan = await self.post("preview", action="scan", number=42)
            self.assertEqual(scan["items"][0]["state"], "missing")
            self.assertEqual((await self.post("apply", plan_id=scan["plan_id"], summary=scan["summary"]))[0], 200)
            status, sync = await self.post("sync-preview", pool_id=42, album_id=existing["id"], variant_index=0)
            self.assertEqual((status, sync["status"], sync["downloads"]), (200, "ready", 1))
            route.assert_not_called()
            self.assertFalse(list(directory.iterdir()))
            args = dict(plan_id=sync["plan_id"], summary=sync["summary"])
            self.assertEqual((await self.post("apply", **args))[0], 400)
            self.assertEqual((await self.post("sync-apply", **args))[1]["downloaded_ids"], [111])
            self.assertEqual((await self.post("sync-apply", **args))[1]["downloaded_ids"], [111])
            route.assert_called_once_with()
            route.return_value.open.assert_called_once()
            self.assertEqual(route.return_value.open.call_args.args[0].full_url, metadata["posts"][0]["file_url"])
            direct.return_value.open.assert_not_called()
            self.assertEqual((directory / "yande.re 111.png").read_bytes(), data)
            _, check = await self.post("preview", action="scan", number=42)
            self.assertEqual(check["items"][0]["state"], "complete")
            self.assertEqual((await self.post("inspect"))[1]["stats"]["unique_posts"], 1)

    async def test_download_resume_reloads_original_route_without_direct_fallback(self):
        async def finished():
            async with asyncio.timeout(8):
                while True:
                    code, row = await request(self.app, "/api/site-collection/download-status")
                    self.assertEqual(code, 200)
                    if row["state"] != "running":
                        return row
                    await asyncio.sleep(.02)

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "Albums"
        book = root / "A" / "Alpha"
        book.mkdir(parents=True)
        albums.save(dict(revision=albums.list_albums({})["revision"], album={
            "title": "Alpha", "variants": [{"label": "Original", "path": str(book)}]}))
        image = BytesIO()
        Image.new("RGB", (8, 6), "blue").save(image, format="PNG")
        data = image.getvalue()
        digest = md5(data, usedforsecurity=False).hexdigest()
        post = dict(id=11003, status="active", rating="s", md5=digest, file_size=len(data), width=8,
                    height=6, file_ext="png", file_url=f"https://files.yande.re/image/{digest}/fixture.png")
        opener = Mock()
        opener.open.return_value = original_response(data)
        with (patch.object(YandeSource, "_json", return_value=[post]),
              patch("image_manager.yande_source.build_opener") as direct,
              patch("site_collection.originals.original_opener",
                    side_effect=[ValueError("原图连接设置无效"), opener]) as route):
            direct.return_value.open.side_effect = AssertionError("unexpected direct request")
            code, _ = await self.post("download", action="start", kind="post", root=str(root),
                                      start_id=11003, end_id=11003)
            self.assertEqual(code, 200)
            row = await finished()
            self.assertEqual((row["state"], row["done"]), ("failed", 0))
            self.assertIn("原图连接设置无效", row["message"])
            self.assertFalse(list(root.parent.rglob("*.part")))
            self.assertEqual((await self.post("download", action="resume"))[0], 200)
            row = await finished()
            self.assertEqual((row["state"], row["downloaded"]), ("completed", 1), row)
            self.assertEqual(route.call_count, 2)
            opener.open.assert_called_once()
            direct.return_value.open.assert_not_called()
        destination = root.parent / "Singles" / "Yande" / "0010000-0019999" / "yande.re 11003.png"
        self.assertEqual(destination.read_bytes(), data)
        self.assertEqual((await self.post("inspect"))[1]["stats"]["unique_posts"], 1)


if __name__ == "__main__":
    unittest.main()
