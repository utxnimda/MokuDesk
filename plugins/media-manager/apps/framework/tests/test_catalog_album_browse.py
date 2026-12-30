"""Integration of the two independent stores through the composed browse route."""
from __future__ import annotations

import base64
from contextlib import AsyncExitStack
from dataclasses import replace
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from catalog_library import assets, web
from collection_detail import web as sheet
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

    def sheet_settings(self, *files):
        settings = replace(self.settings, resolved_catalog_yaml_paths=tuple(map(str, files)))
        return patch.object(sheet, "get_resolved_browse_settings", return_value=(settings, None))

    async def test_table_scope_follows_entire_filtered_library_not_the_current_page(self):
        await self.register({"title": "Atlas Album"}, {"title": "Rain"})
        cards = await self.browse(sort="name", query="Atlas")
        self.assertNotIn("table_rows", cards)
        result = await self.browse(sort="name", query="Atlas", page_size=1, page=2, table=True)
        self.assertEqual(len(result["items"]), 1)
        album, movie = cards["items"]
        self.assertEqual(result["table_rows"], [
            {"id": album["id"], "album_id": album["album_id"]},
            {"id": movie["id"], "ref": {k: movie["ref"][k] for k in ("yaml_source_rel", "index_in_file")}},
        ])
        self.assertEqual((await self.browse(table=True, query="absent"))["table_rows"], [])
        self.assertEqual(self.source.read_bytes(), self.original)

    async def test_album_year_index_routes_accept_no_paths(self):
        source = self.root / "Atlas"
        source.mkdir()
        result = await self.register({"title": "Atlas", "directory": str(source)})
        links = self.root / "LinkImage"
        route = "image-manager/year-index/"
        with patch("image_manager.year_index._root", return_value=links):
            plan = await self.post(route + "preview", {})
            self.assertEqual(plan["revision"], result["revision"])
            self.assertEqual(plan["pending"], 1)
            self.assertEqual(plan["items"][0]["target"], str(source))
            for action in ("preview", "generate"):
                status, payload = await request(self.app, "/api/" + route + action, method="POST",
                    body=json.dumps({"root": str(source), "revision": plan["revision"]}).encode())
                self.assertEqual(status, 400, payload)
        self.assertFalse(links.exists())

    async def test_multi_view_index_routes_validate_mode_scope_and_paths(self):
        source = self.root / "Atlas"
        source.mkdir()
        await self.register({"title": "Atlas", "directory": str(source), "tags": ["自定义 · 书架"]})
        links = self.root / "LinkImage"
        route = "image-manager/index/"
        with patch("image_manager.year_index._root", return_value=links):
            args = {"kinds": ["Date", "Custom"]}
            plan = await self.post(route + "preview", args)
            self.assertEqual(plan["kinds"], args["kinds"])
            self.assertEqual(plan["pending"], 2)
            self.assertEqual(plan["stale"], 0)
            self.assertEqual(plan["removed"], 0)
            self.assertEqual({row["target"] for row in plan["items"]}, {str(source)})
            for action, body in (("preview", {**args, "root": str(source)}),
                                 ("generate", {**args, "mode": "update", "revision": plan["revision"]})):
                status, payload = await request(self.app, "/api/" + route + action, method="POST",
                                                body=json.dumps(body).encode())
                self.assertEqual(status, 400, payload)
        self.assertFalse(links.exists())

    async def test_sheet_includes_one_image_row_per_album_outside_writable_video_data(self):
        other = self.source.with_name("2015.yaml")
        other.write_bytes(self.original.replace(b"Atlas Movie", b"Other Movie"))
        saved = await self.register({
            "title": "Art Zine", "originalTitle": "彩页", "artist": "Ink", "circle": "Studio",
            "credit": "Pen", "code": "0017", "issue": "017", "releaseDate": "2014-12", "archiveState": "Archived",
            "sources": [{"platform": "yande.re", "kind": "pool", "externalId": "11122"}],
            "variants": [
                {"path": r"Z:\HiddenFolder\A", "format": "JPEG"},
                {"path": r"Z:\HiddenFolder\B", "format": "PNG", "resolution": "最大 1234x5678"},
            ],
        }, {"title": "No editions"})
        with self.sheet_settings(self.source, other):
            status, full = await request(self.app, "/api/browse/default")
            self.assertEqual(status, 200, full)
            partial = await self.post("browse/catalog", {"paths": ["2099.yaml", "2099.yaml"]})
        self.assertEqual(full["album_rows"], partial["album_rows"])
        self.assertEqual(saved["album_rows"], full["album_rows"])
        first, second = full["album_rows"]
        self.assertEqual(first, {
            "album_id": saved["albums"][0]["id"], "name": "Art Zine", "domain": "image",
            "artist": "Ink", "circle": "Studio", "credit": "Pen", "publisher": "",
            "original_title": "彩页", "album_code": "0017", "issue": "017", "date": {"start": "2014-12"},
            "album_resolution": "1234×5678", "album_format": "PNG", "album_formats": ["JPEG", "PNG"],
            "variant_count": 2, "source_count": 1, "archive_state": "Archived",
            "album_source_label": "yande.re", "album_post_range": "",
            "album_collection_summary": "2 versions · JPEG + PNG",
            "album_collection_summary_zh": "2 版 · JPEG + PNG",
        })
        self.assertEqual(second["variant_count"], 0)
        self.assertNotIn("HiddenFolder", json.dumps(full))
        self.assertEqual(full["total"], 2)
        self.assertEqual(partial["total"], 1)
        self.assertEqual([row["name"] for group in partial["profile_groups"] for row in group["rows"]],
                         ["Atlas Movie"])
        self.assertEqual(partial["save"]["target_paths"], [str(self.source)])
        self.assertEqual([s["relpath"] for s in partial["sources_loaded"]], ["2099.yaml"])
        revised = await self.post("image-manager/save", {
            "revision": saved["revision"], "album": dict(saved["albums"][0], title="Revised"),
        })
        self.assertEqual(revised["album_rows"][0], dict(first, name="Revised"))
        self.assertEqual(revised["album_rows"], (await self.post("image-manager/list", {}))["album_rows"])
        self.assertEqual(self.source.read_bytes(), self.original)

    async def test_sheet_album_errors_do_not_hide_videos_and_uploads_do_not_load_albums(self):
        await self.register({"title": "Art Zine"})
        self.album_file.write_bytes(b"{")
        with self.sheet_settings(self.source):
            status, full = await request(self.app, "/api/browse/default")
            self.assertEqual(status, 200, full)
            self.assertEqual(full["album_rows"], [])
            self.assertIn("albums.json", full["album_error"])
            self.assertEqual(full["profile_groups"][0]["rows"][0]["name"], "Atlas Movie")
            self.assertTrue(full["save"]["enabled"])
            with patch.object(albums, "list_albums", side_effect=AssertionError("must not read albums")):
                status, invalid = await request(self.app, "/api/browse/catalog", method="POST",
                                                body=b'{"paths": ["../unknown.yaml"]}')
                self.assertEqual(status, 400, invalid)
                data = (b'--boundary\r\nContent-Disposition: form-data; name="file"; filename="test.yaml"'
                        b'\r\nContent-Type: application/yaml\r\n\r\n' + self.original + b"\r\n--boundary--\r\n")
                status, upload = await request(self.app, "/api/browse", method="POST", body=data,
                                               content_type="multipart/form-data; boundary=boundary")
            self.assertEqual(status, 200, upload)
            self.assertNotIn("album_rows", upload)
            self.assertNotIn("album_error", upload)
            self.assertFalse(upload["save"]["enabled"])
        self.assertEqual(self.album_file.read_bytes(), b"{")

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
        self.assertCountEqual(self.root.rglob("*.yaml"), [
            self.source, self.album_file.parent / "albums" / f"{saved['id']}.yaml",
        ])
        self.assertFalse((self.root / "catalog-library").exists())

    async def test_same_title_magazines_use_separate_dates_and_numbers(self):
        await self.register(*[{"title": "Journal", "issue": number, "releaseDate": stamp}
                              for number, stamp in [("11", "2024-05"), ("9", "2024-04"), ("10", "2024-05")]])
        rows = (await self.browse(sort="name", domain="image-album"))["items"]
        self.assertEqual([(row["name"], row["issue"]) for row in rows],
                         [("Journal", "9"), ("Journal", "10"), ("Journal", "11")])
        self.assertEqual(await self.names(query="#11"), ["Journal"])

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
        self.assertIn({"value": "image-album", "label": "Albums", "count": 3}, first["facets"]["domains"])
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
