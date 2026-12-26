from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from catalog_library import assets
from image_manager import service
from work_catalog_yaml.jp_tv.browse_app import build_jp_tv_browse_app
from test_api_runtime import request


class ImageManagerApiTest(unittest.IsolatedAsyncioTestCase):
    async def test_reader_and_auto_cover_use_only_registered_pages(self):
        app = build_jp_tv_browse_app()

        async def post(action, body):
            return await request(app, "/api/image-manager/" + action, method="POST",
                                 body=json.dumps(body).encode("utf-8"))

        async with app.router.lifespan_context(app):
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder).resolve()
                page = root / "page.png"
                Image.linear_gradient("L").save(page)
                with (patch.object(service, "feature_data_root", return_value=root / "image-manager"),
                      patch.object(assets, "feature_data_root", return_value=root / "catalog-library")):
                    status, saved = await post("save", {"revision": service.list_albums({})["revision"],
                        "album": {"title": "页码测试", "variants": [{"path": str(page)}]}})
                    self.assertEqual(status, 200)
                    body = {"albumId": saved["albums"][0]["id"], "revision": saved["revision"]}
                    self.assertEqual((await post("reader", dict(body, path=str(page))))[0], 400)
                    status, result = await post("reader", dict(body, variantIndex=0))
                    self.assertEqual(status, 200)
                    self.assertNotIn(str(root), str(result))
                    first, = result["pages"]
                    status, changed = await post("auto-cover", body)
                    self.assertEqual(status, 200)
                    self.assertTrue(changed["changed"])
                    self.assertNotIn("albums", changed)
                    self.assertEqual((await post("auto-cover", body))[0], 400)
                    for key in ("thumbnailUrl", "imageUrl"):
                        self.assertEqual((await request(app, first[key], method="HEAD"))[0], 200)
                        self.assertEqual((await request(app, first[key], method="HEAD",
                            headers=[(b"sec-fetch-site", b"cross-site")]))[0], 403)
                    self.assertEqual((await request(app, "/api/image-manager/page/bad/original"))[0], 404)
                    page.unlink()
                    self.assertEqual((await request(app, first["imageUrl"], method="HEAD"))[0], 404)

    async def test_saved_cover_uses_existing_catalog_asset_route(self):
        app = build_jp_tv_browse_app()
        stream = io.BytesIO()
        Image.new("RGB", (9, 12)).save(stream, format="JPEG")
        cover = "data:image/jpeg;base64," + base64.b64encode(stream.getvalue()).decode("ascii")
        async with app.router.lifespan_context(app):
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder).resolve()
                with (patch.object(service, "feature_data_root", return_value=root / "image-manager"),
                      patch.object(assets, "feature_data_root", return_value=root / "catalog-library")):
                    body = {"revision": service.list_albums({})["revision"], "album": {"title": "封面测试"},
                            "coverDataUrl": cover}
                    status, saved = await request(app, "/api/image-manager/save", method="POST",
                                                  body=json.dumps(body).encode("utf-8"))
                    self.assertEqual(status, 200)
                    self.assertNotIn("coverDataUrl", json.dumps(saved))
                    status, _ = await request(app, saved["albums"][0]["coverUrl"], method="HEAD")
                    self.assertEqual(status, 200)
                    body.update(revision=saved["revision"], coverDataUrl="https://example.org/a.png")
                    status, result = await request(app, "/api/image-manager/save", method="POST",
                                                   body=json.dumps(body).encode("utf-8"))
                    self.assertEqual(status, 400)
                    self.assertFalse(result["ok"])

    async def test_image_routes_roundtrip_and_stale_save(self):
        app = build_jp_tv_browse_app()

        async def post(action, body):
            return await request(app, "/api/image-manager/" + action, method="POST",
                                 body=json.dumps(body).encode("utf-8"))

        async with app.router.lifespan_context(app):
            with tempfile.TemporaryDirectory() as folder, patch.object(
                service, "feature_data_root", return_value=Path(folder).resolve() / "image-manager",
            ) as root:
                status, initial = await post("list", {})
                self.assertEqual(status, 200)
                self.assertTrue(initial["ok"])
                self.assertEqual(initial["albums"], [])
                root.assert_called_once_with("image-manager")
                payload = {"revision": initial["revision"], "album": {"id": "", "title": "画集"}}
                status, saved = await post("save", payload)
                self.assertEqual(status, 200)
                self.assertNotEqual(saved["revision"], initial["revision"])
                self.assertEqual(saved["albums"][0]["title"], "画集")
                status, rejected = await post("save", payload)
                self.assertEqual(status, 400)
                self.assertFalse(rejected["ok"])
                self.assertIn("刷新", rejected["error"])
                self.assertEqual(await post("list", {}), (200, saved))

    async def test_cross_site_requests_and_oversized_payloads_rejected_before_disk(self):
        app = build_jp_tv_browse_app()
        async with app.router.lifespan_context(app):
            with patch.object(service, "feature_data_root") as root:
                for action in ("list", "save", "reader", "auto-cover"):
                    status, payload = await request(
                        app, "/api/image-manager/" + action, method="POST", body=b"{}",
                        headers=[(b"sec-fetch-site", b"cross-site")],
                    )
                    self.assertEqual(status, 403)
                    self.assertFalse(payload["ok"])
                status, payload = await request(app, "/api/image-manager/save", method="POST", body=b"{}",
                                                headers=[(b"content-length", b"2097153")])
                self.assertEqual(status, 400)
                self.assertIn("大小", payload["error"])
                root.assert_not_called()


if __name__ == "__main__":
    unittest.main()
