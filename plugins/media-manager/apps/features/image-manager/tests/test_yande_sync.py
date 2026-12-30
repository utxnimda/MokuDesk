"""No network or permanent workspace. Synthetic original images exercise the real download verifier."""
from __future__ import annotations

from hashlib import md5
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from image_manager import service, yande_sync
from image_manager.yande_source import YandeSource
from media_manager_app.ai_tools import ToolSession


def image(n):
    out = BytesIO()
    Image.new("RGB", (8, 6), (n % 256, 9, 8)).save(out, format="PNG")
    return out.getvalue()


def post(n):
    data = image(n)
    digest = md5(data, usedforsecurity=False).hexdigest()
    return {"id": n, "file_url": f"https://files.yande.re/image/{digest}/test.png", "file_size": len(data),
            "md5": digest, "file_ext": "png", "width": 8, "height": 6, "status": "active", "rating": "s"}


class SyncTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.path = root / "pool"
        self.data = root / "data"
        self.enterContext(patch.object(service, "feature_data_root", return_value=self.data))
        self.ids = [11, 12, 13]
        self.sent = []
        self.api = self.enterContext(patch.object(YandeSource, "_json", side_effect=self.metadata))
        self.enterContext(patch.object(YandeSource, "_get", side_effect=self.transfer))

    def metadata(self, endpoint, **params):
        if endpoint == "pool/show":
            return {"id": params["id"], "name": "Test Pool", "post_count": len(self.ids),
                    "posts": [post(n) for n in self.ids]}
        self.assertEqual(endpoint, "post")
        return [post(n) for n in map(int, params["tags"].split(":")[1].split(",")) if n in self.ids]

    def transfer(self, url, stream, *, post):
        self.sent.append(post["id"])
        stream.write(image(post["id"]))

    def seed(self, directory, ids=(), pool=None, **extra):
        directory.mkdir(exist_ok=True)
        record = {"title": "Existing", "variants": [{"path": str(directory), "label": "First",
                  "format": "手工格式", "notes": "保留", "yandePostIds": list(map(str, ids))}], **extra}
        if pool:
            record["sources"] = [{"platform": "yande.re", "kind": "pool", "externalId": str(pool)}]
        return service.save({"revision": service.list_albums({})["revision"], "album": record})["albums"][-1]

    def grouped_root(self):
        folder = self.path.parent / "Albums" / "A" / "Alpha"
        folder.parent.mkdir(parents=True)
        self.seed(folder, title="Alpha")
        return self.path.parent / "Singles" / "Yande" / "0000000-0009999"

    def test_singles_first_download_is_explicit_and_handles_interrupted_publication(self):
        station = self.grouped_root()
        args = dict(directory=str(station), title="散图 0000000–0000999", post_ids=[11])
        preview, plan = yande_sync.preview(args)
        self.assertEqual(preview["create_group"], str(station.parent))
        self.assertEqual(preview["create_groups"], [str(station.parent.parent), str(station.parent)])
        self.assertFalse(station.parent.parent.exists())
        self.assertFalse(station.parent.exists())
        with patch.object(YandeSource, "download", side_effect=OSError):
            with self.assertRaises(OSError):
                yande_sync.apply(plan)
        self.assertFalse(station.parent.parent.exists())
        self.assertFalse(station.parent.exists())
        station.mkdir(parents=True)
        (station / "yande.re 11.png").write_bytes(image(11))
        (station / "yande.re 12.png").write_bytes(image(12))
        (station / "unrelated.png").write_bytes(b"not requested")
        view, recovery = yande_sync.preview(args)
        self.assertEqual((view["downloads"], view["register_only"], view["existing_images"]), (0, 1, 1))
        result = yande_sync.apply(recovery)
        self.assertEqual(result["image_count"], 1)
        self.assertEqual(self.sent, [])
        version = service.list_albums({})["albums"][-1]["variants"][0]
        self.assertEqual(version["fileNames"], ["yande.re 11.png"])
        self.assertEqual(version["sizeBytes"], len(image(11)))
        with self.assertRaises(ValueError):
            yande_sync.preview(dict(args, post_ids=[12]))
        view, plan = yande_sync.preview(dict(album_id=result["album_id"], post_ids=[12]))
        self.assertEqual(view["register_only"], 1)
        self.assertEqual(yande_sync.apply(plan)["image_count"], 2)

    def test_singles_shared_scope_requires_exact_album_and_preserves_other_range(self):
        station = self.grouped_root()
        self.ids.append(1011)
        def add(title, n):
            return yande_sync.apply(yande_sync.preview(
                dict(directory=str(station), title=title, post_ids=[n]))[1])["album_id"]
        a = add("散图 0000000–0000999", 11)
        b = add("散图 0001000–0001999", 1011)
        self.assertNotEqual(a, b)
        for bad in (dict(pool_id=1, album_id=a), dict(post_ids=[11], album_id=b),
                    dict(post_ids=[11, 1011], album_id=a), dict(post_ids=[11], directory=str(station))):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                yande_sync.preview(bad)
        with patch("image_manager.yande_local._MAX_FILES", 1):
            view, plan = yande_sync.preview(dict(album_id=a, post_ids=[11, 12]))
            self.assertEqual(view["counts"], {"present": 1, "missing": 1})
            self.assertEqual(view["existing_images"], 1)
            result = yande_sync.apply(plan)
        self.assertEqual((result["album_id"], result["image_count"]), (a, 2))
        first, second = service.list_albums({})["albums"][-2:]
        self.assertEqual(first["variants"][0]["fileNames"], ["yande.re 11.png", "yande.re 12.png"])
        self.assertEqual(second["variants"][0]["fileNames"], ["yande.re 1011.png"])
        self.assertEqual(self.sent, [11, 1011, 12])

    def test_station_range_boundary_and_new_folder_guard(self):
        lower = self.grouped_root()
        upper = lower.parent / "0010000-0019999"
        self.ids.extend((9999, 10000))
        args = dict(title="散图 0009000–0009999", post_ids=[9999])
        for wrong in (upper, lower.parent, lower / "Extra", lower.parent / "0009000-0009999",
                      lower.parent / "000000-009999", lower.parent / "arbitrary"):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                yande_sync.preview(dict(args, directory=str(wrong)))
        self.assertFalse(lower.parent.parent.exists())
        view, plan = yande_sync.preview(dict(args, directory=str(lower)))
        self.assertIn("Singles/Yande", view["summary"])
        lower.parent.parent.mkdir()
        with self.assertRaisesRegex(ValueError, "重新预览"):
            yande_sync.apply(plan)
        self.assertFalse(self.sent)
        view, plan = yande_sync.preview(dict(args, directory=str(lower)))
        self.assertEqual(view["create_groups"], [str(lower.parent)])
        yande_sync.apply(plan)
        args = dict(directory=str(upper), title="散图 0010000–0010999", post_ids=[10000])
        view, plan = yande_sync.preview(args)
        self.assertNotIn("create_groups", view)
        self.assertTrue(view["create_directory"])
        yande_sync.apply(plan)
        self.assertEqual(list(lower.iterdir()), [lower / "yande.re 9999.png"])
        self.assertEqual(list(upper.iterdir()), [upper / "yande.re 10000.png"])

    def test_legacy_station_only_continues_existing_ranges(self):
        grouped = self.grouped_root()
        flat = grouped.parent
        flat.mkdir(parents=True)
        first = flat / "yande.re 11.png"
        first.write_bytes(image(11))
        existing = dict(title="散图 0000000–0000999", directory=str(flat), archiveState="Loose",
                        variants=[dict(path=str(flat), fileNames=[first.name], imageCount=1, yandePostIds=["11"])])
        album = service.save(dict(revision=service.list_albums({})["revision"], album=existing),
                             collected_sources=(0, []))["albums"][-1]
        self.ids.append(1011)
        with self.assertRaises(ValueError):
            yande_sync.preview(dict(directory=str(grouped), title=existing["title"], post_ids=[12]))
        with self.assertRaises(ValueError):
            yande_sync.preview(dict(directory=str(flat), title="散图 0001000–0001999", post_ids=[1011]))
        view, plan = yande_sync.preview(dict(album_id=album["id"], post_ids=[12]))
        self.assertEqual(view["directory"], str(flat))
        self.assertEqual(yande_sync.apply(plan)["album_id"], album["id"])
        self.assertTrue((flat / "yande.re 12.png").is_file())
        view, plan = yande_sync.preview(dict(directory=str(grouped), title="散图 0001000–0001999", post_ids=[1011]))
        self.assertNotEqual(yande_sync.apply(plan)["album_id"], album["id"])
        self.assertTrue((grouped / "yande.re 1011.png").is_file())

    def test_related_post_cannot_cross_shared_ranges(self):
        station = self.grouped_root()
        _, seed = yande_sync.preview(dict(directory=str(station), title="散图 0000000–0000999", post_ids=[11]))
        album_id = yande_sync.apply(seed)["album_id"]
        self.ids.extend((1011, 10011))
        view, plan = yande_sync.preview(dict(album_id=album_id, variant_of=11, post_ids=[1011, 10011]))
        self.assertIsNone(plan)
        self.assertTrue(all("千号段" in row["reason"] for row in view["items"]))
        self.assertEqual(self.sent, [11])
        view, plan = yande_sync.preview(dict(album_id=album_id, variant_of=11, post_ids=[12]))
        self.assertEqual(Path(view["items"][0]["path"]), station / "yande.re 12.png")
        with patch("image_manager.yande_compare.compare_images", return_value=(True, "ok")):
            self.assertEqual(yande_sync.apply(plan)["downloaded_ids"], [12])

    def test_reference_only_publishes_same_image_and_preserves_pool(self):
        row = self.seed(self.path, [11], 42)
        original = self.path / "yande.re 11.png"
        original.write_bytes(image(11))
        args = {"variant_of": 11, "album_id": row["id"], "variant_index": 0}
        self.api.side_effect = [[dict(post(11), has_children=True)],
                                [dict(post(n), parent_id=11) for n in (12, 13)]]
        session = ToolSession(None)
        plan = session.call("preview_yande_sync", args)
        self.assertEqual(plan["downloads"], 2)
        self.assertFalse(plan["new_entries"])
        self.assertEqual(self.sent, [])
        with patch("image_manager.yande_compare.compare_images", side_effect=[(True, "ok"), (False, "changed")]):
            result = session.call("apply_yande_sync", {k: plan[k] for k in ("summary", "plan_id")})
        self.assertEqual(result["downloaded_ids"], [12])
        self.assertEqual(result["rejected"], [{"post_id": 13, "reason": "changed"}])
        self.assertEqual(original.read_bytes(), image(11))
        self.assertEqual(len(list(self.path.iterdir())), 2)
        saved = service.list_albums({})["albums"][0]
        self.assertEqual(row["sources"], saved["sources"])
        self.assertEqual(saved["variants"][0]["yandePostIds"], ["11", "12"])
        self.api.side_effect = self.metadata
        repeat, _ = yande_sync.preview(dict(args, post_ids=[12]))
        self.assertEqual(repeat["counts"], {"present": 1})

    def test_reference_cannot_create_a_version_and_rejection_does_not_write(self):
        self.seed(self.path, [11], 42)
        original = self.path / "yande.re 11.png"
        original.write_bytes(image(11))
        before = service.list_albums({})
        for bad in ({"directory": str(self.path)}, {"pool_id": 1}, {"variant_of": 13}):
            with self.assertRaises(ValueError):
                yande_sync.preview({"variant_of": 11, **bad})
        _, plan = yande_sync.preview({"variant_of": 11, "post_ids": [12]})
        self.assertEqual(yande_sync.apply(plan)["status"], "no_matches")
        self.assertEqual(service.list_albums({}), before)
        self.assertEqual(list(self.path.iterdir()), [original])

    def test_explicit_main_reference_can_have_a_backup_but_candidate_dedup_is_global(self):
        row = self.seed(self.path, [11], 42)
        backup = self.path.with_name("backup")
        backup.mkdir()
        for path in (self.path, backup):
            (path / "yande.re 11.png").write_bytes(image(11))
        (backup / "yande.re 13.png").write_bytes(image(13))
        row["variants"].append(dict(row["variants"][0], path=str(backup), label="Backup"))
        del row["variants"][-1]["variantId"]  # A separate registered version needs its own identity.
        service.save({"revision": service.list_albums({})["revision"], "album": row})
        args = {"album_id": row["id"], "variant_of": 11, "post_ids": [12, 13]}
        with self.assertRaises(ValueError):
            yande_sync.preview(args)
        plan, _ = yande_sync.preview(dict(args, variant_index=0))
        self.assertEqual(plan["counts"], {"missing": 1, "elsewhere": 1})
        self.assertEqual(plan["downloads"], 1)
        self.assertEqual(Path(plan["items"][0]["reference_path"]).parent, self.path)

    def test_same_id_quality_variant_preserves_original_and_is_idempotent(self):
        self.seed(self.path, [11], 42)
        old = self.path / "yande.re 11.png"
        Image.new("RGB", (12, 9), "white").save(old)
        before = old.read_bytes()
        public, plan = yande_sync.preview({"pool_id": 42, "limit": 1})
        self.assertEqual(public["counts"]["variant_missing"], 1)
        self.assertNotEqual(public["items"][0]["path"], str(old))
        with patch("image_manager.yande_compare.compare_images", return_value=(True, "ok")):
            self.assertEqual(yande_sync.apply(plan)["downloaded_ids"], [11])
        self.assertEqual(old.read_bytes(), before)
        self.assertEqual(service.list_albums({})["albums"][0]["variants"][0]["yandePostIds"], ["11"])
        self.assertEqual(yande_sync.preview({"pool_id": 42})[0]["counts"]["present"], 1)

    def test_conflicting_references_and_unavailable_anchors_are_blocked(self):
        self.seed(self.path, [11, 12], 42)
        (self.path / "yande.re 11.png").write_bytes(image(11))
        Image.new("RGB", (12, 9), "white").save(self.path / "yande.re 12.png")
        args = {"variant_of": 11, "post_ids": [12]}
        public, plan = yande_sync.preview(args)
        self.assertEqual(public["counts"], {"conflict": 1})
        self.assertIsNone(plan)
        for changed in ({"is_pending": True}, {"is_held": True}, {"rating": ""}):
            self.api.side_effect = [[dict(post(11), **changed), post(12)]]
            with self.assertRaisesRegex(ValueError, "参照图"):
                yande_sync.preview(args)
        self.assertFalse(self.sent)

    def test_missing_group_only_created_after_confirmation_and_successful_download(self):
        root = self.path.with_name("Albums")
        root.mkdir()
        target = root / "C" / "Colors"
        args = dict(pool_id=42, title="Colors", directory=str(target))
        session = ToolSession(None)
        plan = session.call("preview_yande_sync", args)
        self.assertEqual(plan["create_group"], str(target.parent))
        self.assertIn("新建分组 C", plan["summary"])
        self.assertFalse(target.parent.exists())
        confirm = {k: plan[k] for k in ("plan_id", "summary")}
        with self.assertRaises(ValueError):
            session.call("apply_yande_sync", dict(confirm, summary="different"))
        self.assertFalse(target.parent.exists())
        self.assertFalse(self.sent)
        session.call("apply_yande_sync", confirm)
        stored, = service.list_albums({})["albums"]
        self.assertEqual(stored["directory"], str(target))
        self.assertEqual(len(list(target.iterdir())), 3)
        self.assertEqual(session.call("preview_yande_sync", args)["status"], "no_changes")

    def test_existing_single_letter_album_is_not_a_writable_group(self):
        root = self.path.with_name("Albums")
        root.mkdir()
        book = self.seed(root / "A", title="A")
        with self.assertRaisesRegex(ValueError, "其他图集占用"):
            yande_sync.preview(dict(pool_id=42, directory=str(root / "A" / "Apple"), title="Apple"))
        public, _ = yande_sync.preview(dict(album_id=book["id"], directory=str(root / "A" / "PNG"),
                                            post_ids=[11]))
        self.assertEqual(public["status"], "ready")
        self.assertFalse(self.sent)

    def test_pending_pool_group_is_checked_again_before_apply(self):
        root = self.path.with_name("Albums")
        root.mkdir()
        for folder in ("!/Pool 000043", "!/Book", "Invalid/Book", "C/Book", "A/Book/PNG"):
            with self.subTest(folder=folder), self.assertRaises(ValueError):
                yande_sync.preview(dict(pool_id=42, directory=str(root / folder)))
        target = root / "!" / "Pool 000042"
        args = dict(pool_id=42, directory=str(target))
        _, plan = yande_sync.preview(args)
        self.assertFalse(list(root.iterdir()))
        with patch.object(YandeSource, "download", side_effect=OSError("interrupted")), self.assertRaises(OSError):
            yande_sync.apply(plan)
        self.assertFalse(list(root.iterdir()))
        target.parent.mkdir()
        with self.assertRaisesRegex(ValueError, "重新预览"):
            yande_sync.apply(plan)
        self.assertFalse(self.sent)
        self.assertFalse(target.exists())

    def test_pool_from_preview_to_idempotent_readback(self):
        session = ToolSession(None)
        args = {"pool_id": 42}
        initial = session.call("preview_yande_sync", args)
        self.assertEqual(initial["status"], "needs_target")
        self.assertEqual(initial["counts"], {"missing": 3})
        self.assertFalse(self.data.exists())
        plan = session.call("preview_yande_sync", dict(args, directory=str(self.path)))
        self.assertEqual(plan["downloads"], 3)
        self.assertEqual(len(plan["new_entries"]), 3)
        self.assertNotIn("file_url", json.dumps(plan))
        self.assertFalse(self.path.exists())
        self.assertEqual(self.sent, [])
        confirm = {k: plan[k] for k in ("plan_id", "summary")}
        with self.assertRaises(ValueError):
            session.call("apply_yande_sync", dict(confirm, summary="different"))
        done = session.call("apply_yande_sync", confirm)
        self.assertEqual(done["downloaded_ids"], self.ids)
        self.assertEqual(session.call("apply_yande_sync", confirm), done)
        self.assertEqual(self.sent, self.ids)
        stored, = service.list_albums({})["albums"]
        self.assertEqual((stored["title"], stored["originalTitle"]), ("待核实 · Pool 000042", "Test Pool"))
        self.assertIn("资料待核实", stored["tags"])
        self.assertEqual(stored["sources"][0]["url"], "https://yande.re/pool/show/42")
        self.assertEqual(stored["variants"][0]["yandePostIds"], ["11", "12", "13"])
        self.assertEqual(stored["variants"][0]["sizeBytes"], sum(len(image(n)) for n in self.ids))
        self.assertEqual(stored["variants"][0]["format"], "PNG")
        self.assertEqual(session.call("preview_yande_sync", args)["status"], "no_changes")
        self.api.reset_mock()
        info = session.call("inspect_yande_collection", {"pool_id": 42, "post_ids": [11]})
        self.assertEqual(info["items"][0]["variants"][0]["matched_ids"], ["11"])
        self.api.assert_not_called()

    def test_range_restore_reuse_and_skip_elsewhere(self):
        original = self.seed(self.path, [11])
        (self.path / "renamed.png").write_bytes(image(12))
        other = self.path.with_name("other")
        self.seed(other, [13])
        (other / "yande.re 13.png").write_bytes(image(13))
        public, plan = yande_sync.preview({"start_id": 11, "end_id": 14, "album_id": original["id"]})
        self.assertEqual(public["counts"], {"registered_missing": 1, "unregistered": 1,
                                            "elsewhere": 1, "unavailable": 1})
        self.assertEqual(public["register_only"], 1)
        self.assertEqual(yande_sync.apply(plan)["downloaded_ids"], [11])
        row = service.list_albums({})["albums"][0]
        self.assertEqual([s["externalId"] for s in row["sources"]], ["11", "12"])
        self.assertEqual(row["variants"][0]["format"], "手工格式")
        self.assertEqual(row["variants"][0]["notes"], "保留")
        self.assertEqual(row["variants"][0]["imageCount"], 2)
        self.assertEqual(yande_sync.inspect_collection({"query": row["id"]})["total"], 1)

    def test_limit_and_dedup_on_repeated_batches(self):
        args = {"post_ids": [12, 11, 11, 13], "limit": 1, "title": "Set", "directory": str(self.path)}
        for remaining in (2, 1, 0):
            public, plan = yande_sync.preview(args)
            self.assertEqual(public["deferred"], remaining)
            yande_sync.apply(plan)
        self.assertEqual(self.sent, [12, 11, 13])
        self.assertIsNone(yande_sync.preview(args)[1])
        self.assertEqual(len(service.list_albums({})["albums"]), 1)

    def test_multiple_variants_require_selection_and_cannot_merge_pools(self):
        other = self.path.with_name("second")
        other.mkdir()
        row = self.seed(self.path, pool=32, variants=[{"path": str(self.path)}, {"path": str(other)}])
        public, plan = yande_sync.preview({"pool_id": 32})
        self.assertIsNone(plan)
        self.assertEqual(public["candidates"][0]["album_id"], row["id"])
        self.assertEqual(yande_sync.preview({"pool_id": 32, "variant_index": 1})[0]["directory"], str(other))
        separate = self.seed(other.with_name("extra"), pool=33)
        with self.assertRaises(ValueError):
            yande_sync.preview({"pool_id": 32, "album_id": separate["id"]})

    def test_only_bind_existing_pool(self):
        self.ids = [11]
        row = self.seed(self.path, [11])
        (self.path / "yande.re 11.png").write_bytes(image(11))
        public, plan = yande_sync.preview({"pool_id": 1, "album_id": row["id"]})
        self.assertEqual(public["downloads"], 0)
        yande_sync.apply(plan)
        saved = service.list_albums({})["albums"][0]
        self.assertEqual([dict(row["variants"][0], sources=saved["sources"])], saved["variants"])
        self.assertEqual(saved["sources"][0]["externalId"], "1")

    def test_unavailable_and_conflicts_never_create_records(self):
        self.path.mkdir()
        (self.path / "yande.re 11.png").write_bytes(image(33))
        self.api.side_effect = None
        self.api.return_value = [post(11), dict(post(12), rating="q"), dict(post(13), status="deleted")]
        public, plan = yande_sync.preview({"post_ids": self.ids, "title": "Test", "directory": str(self.path)})
        self.assertIsNone(plan)
        self.assertEqual(public["status"], "blocked")
        self.assertEqual(public["counts"], {"conflict": 1, "unavailable": 2})
        self.assertEqual(public["new_entries"], [])
        self.assertFalse(self.data.exists())
        self.assertEqual((self.path / "yande.re 11.png").read_bytes(), image(33))

    def test_directory_and_catalog_changes_invalidate_before_download(self):
        args = {"pool_id": 1, "directory": str(self.path)}
        _, plan = yande_sync.preview(args)
        self.path.mkdir()
        with self.assertRaisesRegex(ValueError, "变更"):
            yande_sync.apply(plan)
        _, plan = yande_sync.preview(args)
        self.seed(self.path.with_name("other"))
        with self.assertRaisesRegex(ValueError, "变更"):
            yande_sync.apply(plan)
        self.assertEqual(self.sent, [])

    def test_partial_network_failure_does_not_publish_staging_files(self):
        _, plan = yande_sync.preview({"pool_id": 2, "directory": str(self.path)})
        def interrupted(url, stream, *, post):
            if post["id"] == 12:
                raise OSError("offline")
            self.transfer(url, stream, post=post)

        with patch.object(YandeSource, "_get", side_effect=interrupted):
            with self.assertRaisesRegex(OSError, "offline"):
                yande_sync.apply(plan)
        self.assertFalse(self.path.exists())
        self.assertFalse(self.data.exists())
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_failed_save_can_be_recovered_without_redownloading(self):
        args = {"pool_id": 42, "directory": str(self.path)}
        _, plan = yande_sync.preview(args)
        with patch.object(service, "save", side_effect=ValueError("并发写入")):
            with self.assertRaisesRegex(ValueError, "已保留 3"):
                yande_sync.apply(plan)
        public, plan = yande_sync.preview(args)
        self.assertEqual(public["register_only"], 3)
        self.assertEqual(yande_sync.apply(plan)["downloaded_ids"], [])
        self.assertEqual(self.sent, self.ids)

    def test_other_source_owner_blocks_new_registration(self):
        self.seed(self.path.with_name("other"), sources=[{"platform": "yande.re", "kind": "post", "externalId": "11"}])
        public, plan = yande_sync.preview({"post_ids": [11], "directory": str(self.path), "title": "Another"})
        self.assertIsNone(plan)
        self.assertEqual(public["counts"], {"conflict": 1})

    def test_full_source_table_keeps_additional_ids_on_version(self):
        links = [{"platform": "local", "externalId": str(i)} for i in range(256)]
        album = self.seed(self.path, sources=links)
        public, plan = yande_sync.preview({"post_ids": [11], "album_id": album["id"]})
        self.assertEqual(public["version_only_ids"], ["11"])
        self.assertNotIn("来源", public["summary"])
        yande_sync.apply(plan)
        saved, = service.list_albums({})["albums"]
        self.assertEqual(saved["sources"], album["sources"])
        self.assertEqual(saved["variants"][0]["yandePostIds"], ["11"])

    def test_download_scope_rejects_git_or_workspace(self):
        git_dir = self.path.with_name("source")
        (git_dir / ".git").mkdir(parents=True)
        for directory in (git_dir / "temp", yande_sync.workspace_root() / "data"):
            with self.subTest(directory=directory), self.assertRaises(ValueError):
                yande_sync.preview({"pool_id": 1, "directory": str(directory)})
        self.assertFalse(self.data.exists())
        self.assertEqual(self.sent, [])

    def test_publish_interruption_keeps_new_files_and_preserves_racing_writer(self):
        args = {"pool_id": 2, "directory": str(self.path)}
        _, plan = yande_sync.preview(args)
        publish = yande_sync._publish

        def concurrent_write(source, dest):
            if dest.name == "yande.re 12.png":
                dest.write_bytes(b"other application")
            publish(source, dest)

        with patch.object(yande_sync, "_publish", side_effect=concurrent_write):
            with self.assertRaisesRegex(ValueError, "已保留 1"):
                yande_sync.apply(plan)
        self.assertFalse(self.data.exists())
        self.assertEqual((self.path / "yande.re 11.png").read_bytes(), image(11))
        self.assertEqual((self.path / "yande.re 12.png").read_bytes(), b"other application")
        public, _ = yande_sync.preview(args)
        self.assertEqual(public["counts"], {"unregistered": 1, "conflict": 1, "missing": 1})

    def test_bad_input_fails_before_metadata_request(self):
        for body in ({}, {"pool_id": 0}, {"post_ids": [True]}, {"start_id": 2}, {"start_id": 2, "end_id": 102},
                     {"pool_id": 1, "post_ids": [3]}, {"post_ids": [4], "url": "https://example.org"}):
            with self.subTest(body=body), self.assertRaises(ValueError):
                yande_sync.preview(body)
        self.api.assert_not_called()


if __name__ == "__main__":
    unittest.main()
