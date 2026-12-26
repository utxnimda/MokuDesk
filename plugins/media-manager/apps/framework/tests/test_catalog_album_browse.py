"""Integration of the two independent stores through the composed browse route."""
from __future__ import annotations

import base64
from contextlib import AsyncExitStack
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from catalog_library import assets, web
from image_manager import service as albums
from work_catalog_yaml.jp_tv.browse_app import build_jp_tv_browse_app
from work_catalog_yaml.yaml_io import dump_yaml_string

from test_api_runtime import request
from test_architecture_boundaries import settings_for, work_record


class CatalogAlbumBrowseTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = AsyncExitStack()
        self.addAsyncCleanup(stack.aclose)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        db = self.root / "collection-detail" / "db"
        db.mkdir(parents=True)
        video = work_record("Atlas Movie", self.root / "Never access this video")
        video["classifications"] = [{"type": "series", "value_id": "series-1", "order": 1}]
        self.source = db / "2099.yaml"
        self.source.write_text(dump_yaml_string([video]), encoding="utf-8")
        self.original = self.source.read_bytes()
        self.settings = settings_for(db)
        self.album_file = self.root / "image-manager" / "albums.json"
        stack.enter_context(patch.object(web, "get_resolved_browse_settings", return_value=(self.settings, None)))
        for module in (albums, web.service, assets):
            stack.enter_context(patch.object(module, "feature_data_root", side_effect=lambda name: self.root / name))
        stack.enter_context(patch("collection_detail.catalog_edit_service.resolve_record_directory",
                                  side_effect=AssertionError("browsing must remain offline")))
        self.app = build_jp_tv_browse_app()
        await stack.enter_async_context(self.app.router.lifespan_context(self.app))

    async def post(self, route, body):
        status, payload = await request(self.app, "/api/" + route, method="POST", body=json.dumps(body).encode())
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        return payload

    async def browse(self, **filters):
        return await self.post("catalog-library/browse", filters)

    async def names(self, **filters):
        return [row["name"] for row in (await self.browse(**filters))["items"]]

    async def register(self, *rows):
        result = await self.post("image-manager/list", {})
        for row in rows:
            result = await self.post("image-manager/save", {"revision": result["revision"], "album": row})
        return result

    async def test_projection_searches_metadata_without_exposing_file_or_download_locations(self):
        await self.browse()  # Warm the original work cache before a separate album write.
        result = await self.register({
            "title": "Atlas Zine", "originalTitle": "彩页", "artist": "PenArtist", "publisher": "PrintHouse",
            "code": "0017", "tags": ["风景"], "releaseDate": "2099-08-02", "notes": "特别版",
            "sources": [{"platform": "yande.re", "kind": "pool", "externalId": "11122"}],
            "variants": [
                {"path": r"Z:\HiddenFolder\Pictures", "label": "收藏版", "format": "PNG", "resolution": "3600px",
                 "yandePostIds": ["232323"], "sourceUrl": "https://example.org/private-download"},
                {"path": r"Z:\HiddenFolder\Pictures.zip", "format": "PNG"},
            ],
        })
        saved, = result["albums"]
        album_bytes = self.album_file.read_bytes()
        self.assertEqual(await self.names(query="aTLaS"), ["Atlas Zine", "Atlas Movie"])
        for token in ("彩页", "ｐｅｎａｒｔｉｓｔ", "PrintHouse", "0017", "风景", "特别版", "yande.re",
                      "11122", "收藏版", "png", "3600px", "232323"):
            with self.subTest(token=token):
                self.assertEqual(await self.names(search=token), ["Atlas Zine"])
        cards = await self.browse(domain="image-album")
        card, = cards["items"]
        self.assertEqual(card["id"], "album:" + saved["id"])
        self.assertEqual(card["album_id"], saved["id"])
        self.assertEqual(card["album_code"], "0017")
        self.assertEqual(card["variant_count"], 2)
        self.assertEqual(card["album_formats"], ["PNG"])
        self.assertEqual(card["begin_date"], "20990802")
        self.assertNotIn("_search", card)
        self.assertNotIn("variants", card)
        for secret in ("HiddenFolder", "private-download"):
            self.assertNotIn(secret, json.dumps(cards))
            self.assertEqual(await self.names(query=secret), [])
        self.assertEqual(await self.post("image-manager/list", {}), result)
        self.assertEqual(self.album_file.read_bytes(), album_bytes)
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertEqual(list(self.root.rglob("*.yaml")), [self.source])
        self.assertFalse((self.root / "catalog-library").exists())

    async def test_shared_pagination_sort_order_and_year_counts(self):
        await self.register({"title": "Atlas Zine", "releaseDate": "2099/08"},
                            {"title": "Beginning", "releaseDate": "1987"}, {"title": "A mystery"})
        first = await self.browse(page=1, page_size=2)
        self.assertEqual(first["total"], 4)
        self.assertEqual(first["legacy_count"], 1)
        self.assertEqual([row["name"] for row in first["items"]], ["Atlas Zine", "Atlas Movie"])
        self.assertEqual(await self.names(page=2, page_size=2), ["Beginning", "A mystery"])
        self.assertEqual(await self.names(sort="date_asc"), ["Beginning", "Atlas Movie", "Atlas Zine", "A mystery"])
        self.assertEqual(await self.names(sort="name"), ["A mystery", "Atlas Movie", "Atlas Zine", "Beginning"])
        self.assertEqual(first["facets"]["years"], [{"value": "2099", "count": 2}, {"value": "1987", "count": 1}])
        self.assertIn({"value": "image-album", "label": "图集", "count": 3}, first["facets"]["domains"])
        self.assertEqual(await self.names(year=2099), ["Atlas Zine", "Atlas Movie"])
        self.assertEqual(await self.names(year=2099, domain=None), ["Atlas Zine", "Atlas Movie"])
        self.assertEqual(await self.names(domain="image-album", year="2099"), ["Atlas Zine"])
        self.assertEqual(await self.names(year="1987"), ["Beginning"])
        self.assertEqual(await self.names(domain="animation"), ["Atlas Movie"])

    async def test_card_tracks_cover_and_title_changes_from_dedicated_album_writer(self):
        saved = await self.register({"title": "First"})
        album_id = saved["albums"][0]["id"]
        for title, color in (("First", "red"), ("Revised", "blue"), ("No cover", None)):
            upload = ""
            if color:
                stream = io.BytesIO()
                Image.new("RGB", (8, 12), color).save(stream, format="PNG")
                upload = "data:image/png;base64," + base64.b64encode(stream.getvalue()).decode("ascii")
            saved = await self.post("image-manager/save", {
                "revision": saved["revision"], "album": dict(saved["albums"][0], title=title), "coverDataUrl": upload,
            })
            card, = (await self.browse(domain="image-album"))["items"]
            self.assertEqual(card["id"], "album:" + album_id)
            self.assertEqual(card["name"], title)
            self.assertEqual(card["cover_url"], saved["albums"][0]["coverUrl"])
            self.assertEqual(bool(card["cover_url"]), bool(color))
            self.assertNotIn("data:image", json.dumps(card))
        self.assertEqual(self.source.read_bytes(), self.original)

    async def test_work_filters_do_not_match_album_rows_or_alter_work_counts(self):
        before = await self.browse()
        self.assertFalse(self.album_file.parent.exists())
        await self.register({"title": "Atlas Zine", "tags": ["series-1", "japan", "tv", "BDRip"]})
        after = await self.browse()
        for name in ("countries", "release_types", "press_groups", "press_formats", "classifications"):
            self.assertEqual(after["facets"][name], before["facets"][name])
        for key, value in (("country", "japan"), ("release_type", "tv"), ("press_group", "__none__"),
                           ("press_format", "BDRip"), ("classification", "series-1"), ("classification_id", "series-1")):
            with self.subTest(key=key):
                self.assertEqual(await self.names(**{key: value}), ["Atlas Movie"])
                self.assertEqual(await self.names(domain="image-album", **{key: value}), [])
        # Other domain readers still see only the authoritative YAML catalog.
        direct = web.service.browse({}, settings=self.settings)
        self.assertEqual([row["name"] for row in direct["items"]], ["Atlas Movie"])
        self.assertNotIn("image-album", [item["value"] for item in direct["facets"]["domains"]])

    async def test_damaged_album_data_is_reported_without_hiding_or_rewriting_works(self):
        saved = await self.register({"title": "Atlas Zine"})
        self.album_file.write_bytes(b"{")
        page = await self.browse()
        self.assertIn("albums.json", page["album_error"])
        self.assertEqual([row["name"] for row in page["items"]], ["Atlas Movie"])
        self.assertEqual((await self.browse(domain="image-album"))["total"], 0)
        for action, body in (("list", {}), ("save", {"revision": saved["revision"], "album": {"title": "new"}})):
            status, payload = await request(self.app, "/api/image-manager/" + action, method="POST",
                                            body=json.dumps(body).encode())
            self.assertEqual(status, 400)
            self.assertFalse(payload["ok"])
        self.assertEqual(self.album_file.read_bytes(), b"{")
        self.assertEqual(self.source.read_bytes(), self.original)


if __name__ == "__main__":
    unittest.main()
