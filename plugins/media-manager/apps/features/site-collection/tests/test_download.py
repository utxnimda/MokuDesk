"""Offline end-to-end tests: real catalog, source decoding, checksums, job and receipts."""
from hashlib import md5
from io import BytesIO
import os
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from PIL import Image
from image_manager import service as albums
from image_manager.yande_source import YandeError, YandeNotFound, YandeSource
from site_collection import service, originals
from site_collection.download import DownloadProcessor, _target
from site_collection.download_queue import DownloadQueue


def picture(number, rating="s"):
    image = BytesIO()
    Image.new("RGB", (10, 12), (8, 30, number)).save(image, format="PNG")
    data = image.getvalue()
    digest = md5(data, usedforsecurity=False).hexdigest()
    return dict(id=number, file_ext="png", rating=rating, status="active", width=10, height=12,
                file_size=len(data), md5=digest, file_url=f"https://files.yande.re/image/{digest}/test.png"), data


class TransferTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.ws, self.root = tmp / "workspace", tmp / "images" / "Packages"
        (self.ws / "config").mkdir(parents=True)
        (self.ws / "data").mkdir()
        self.enterContext(patch.dict(os.environ, MEDIA_MANAGER_WORKSPACE_ROOT=str(self.ws), NIMDA_WORKSPACE_ROOT=""))
        folder = self.root / "Library" / "books" / "existing"
        folder.mkdir(parents=True)
        albums.save(dict(revision=albums.list_albums({})["revision"],
                         album=dict(title="Original", variants=[dict(path=str(folder), label="book")])))
        self.items = [picture(2), picture(3), picture(4, "q")]
        self.site = service.SiteSession()
        self.job = DownloadQueue(DownloadProcessor())
        self.addCleanup(self.job.close)
        self.body = dict(action="start", kind="pool", start_id=45, end_id=45, root=str(self.root))
        self.http = self.enterContext(patch.object(YandeSource, "_json", side_effect=self.metadata))
        self.calls = []
        self.enterContext(patch.object(YandeSource, "_get", autospec=True, side_effect=self.transfer))

    def metadata(self, endpoint, **kwargs):
        if endpoint == "pool/show":
            return dict(id=kwargs["id"], name="../Test / Book", post_count=len(self.items),
                        posts=[row for row, _ in self.items])
        number = int(kwargs["tags"].split(":")[1])
        return [m for m, _ in self.items if m["id"] == number]

    def transfer(self, source, url, stream, *, post):
        self.calls.append(post["id"])
        data = next(data for item, data in self.items if item["id"] == post["id"])
        stream.write(data)
        source._notify(post, len(data))

    def run_until(self, body, state="completed"):
        self.job.call(body)
        self.job._thread.join(10)
        r = self.job.call(dict(action="status"))
        self.assertEqual(r["state"], state, r)
        return r

    def decide(self, kind, number):
        plan = self.site.call("preview_site_change", dict(action="decision", kind=kind, number=number, decision="later"))
        self.site.call("apply_site_change", dict(plan_id=plan["plan_id"], summary=plan["summary"]))

    def test_selected_posts_preserve_decisions_and_never_check_gaps(self):
        self.items.extend(picture(n) for n in (6, 8))
        self.decide("post", 6)
        result = self.run_until(dict(action="start", kind="post", root=str(self.root), ids=[2, 6, 8]))
        self.assertEqual((result["ids"], result["done"], result["total"]), ([8, 6, 2], 3, 3))
        self.assertEqual((result["downloaded"], result["skipped"], result["failed"]), (2, 1, 0))
        self.assertEqual(self.calls, [8, 2])
        self.assertEqual([call.kwargs["tags"] for call in self.http.call_args_list], ["id:8", "id:2"])
        rows = self.site.call("inspect_site_collection", dict(view="resources", kind="post"))["items"]
        self.assertEqual([(r["number"], r["checked"]) for r in rows], [(2, True), (6, False), (8, True)])

    def test_new_pool_recheck_skip_unsafe_and_preserve_existing_identity(self):
        result = self.run_until(self.body)
        self.assertEqual((result["downloaded"], result["skipped"], result["failed"]), (2, 1, 0))
        library = albums.list_albums({})
        row = library["albums"][-1]
        self.assertEqual(row["title"], "待核实 · Pool 000045")
        self.assertEqual(row["originalTitle"], "../Test / Book")
        self.assertEqual(row["tags"], ["资料待核实"])
        self.assertTrue(row["coverUrl"])
        folder = self.root / "Incoming" / "yande.re" / "Pool 000045"
        self.assertEqual(Path(row["variants"][0]["path"]), folder)
        self.assertEqual(len(list(folder.iterdir())), 2)
        detail = self.site.call("inspect_site_collection", {"view":"detail", "number":45})
        self.assertEqual(detail["resource"]["title"], "待核实 · ../Test / Book")
        self.assertEqual((detail["resource"]["verified"], detail["resource"]["state"]), (2, "partial"))
        self.assertEqual(self.run_until(self.body)["downloaded"], 0)
        self.assertEqual(self.calls, [2, 3])
        self.assertEqual(library, albums.list_albums({}))
        # The user may have moved the album between runs.
        dest = self.root / "Library" / "books" / "moved"
        folder.rename(dest)
        row["variants"][0]["path"] = str(dest)
        row["title"] = "Verified"
        albums.save(dict(revision=library["revision"], album=row))
        self.items.append(picture(6))
        self.assertEqual(self.run_until(self.body)["downloaded"], 1)
        self.assertTrue((dest / "yande.re 6.png").is_file())
        self.assertFalse(folder.exists())
        self.assertEqual(albums.list_albums({})["albums"][-1]["title"], "Verified")

    def test_pause_in_second_transfer_only_restarts_that_file(self):
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        def incomplete(source, url, stream, *, post):
            if post["id"] == 3 and not entered.is_set():
                stream.write(b"partial")
                source._notify(post, 7)
                entered.set()
                release.wait(4)
                source._notify(post, 7)
            self.transfer(source, url, stream, post=post)
        YandeSource._get.side_effect = incomplete
        self.job.call(self.body)
        self.assertTrue(entered.wait(5))
        status = self.job.call({"action":"status"})
        self.assertEqual((status["file_id"],status["file_bytes"],status["downloaded"]), (3, 7, 1))
        self.assertEqual(self.job.call({"action":"pause"})["state"], "pausing")
        release.set()
        self.job._thread.join(5)
        self.assertEqual(self.job.call({"action":"status"})["state"], "paused")
        self.assertFalse(list(self.root.rglob("*.part")))
        self.assertEqual(len(list(self.root.rglob("*.png"))), 1)
        self.job.close()
        self.job = DownloadQueue(DownloadProcessor())
        self.addCleanup(self.job.close)
        result = self.run_until({"action":"resume"})
        self.assertEqual((result["downloaded"], result["skipped"],self.calls), (2, 1,[2, 3]))

    def test_decisions_and_other_owners(self):
        self.decide("post", 2)
        self.assertEqual(self.run_until(self.body)["downloaded"], 1)
        self.assertEqual(self.calls, [3])
        self.decide("pool", 46)
        self.http.reset_mock()
        self.assertEqual(self.run_until(dict(self.body, start_id=46, end_id=46))["skipped"], 1)
        self.http.assert_not_called()
        self.run_until(dict(self.body, kind="post", start_id=3, end_id=2))
        self.assertEqual(self.calls, [3])
        self.assertEqual(len(albums.list_albums({})["albums"]), 2)

    def test_ambiguous_pool_is_not_assigned_to_an_arbitrary_owner(self):
        source = dict(platform="yande.re", kind="pool", externalId="45")
        rows = [dict(id=key, sources=[source]) for key in ("first", "second")]
        target, reason = _target("pool", 45, self.root, rows)
        self.assertIsNone(target)
        self.assertIn("核对归属", reason)
        self.assertFalse((self.root / "Incoming").exists())

    def test_posts_reuse_legacy_bucket_and_respect_descending_order(self):
        old = self.root / "Other" / "yande.re Post 0000000-0000999"
        old.mkdir(parents=True)
        albums.save(dict(revision=albums.list_albums({})["revision"],
                         album=dict(title="Legacy", variants=[dict(path=str(old), label="Original")])))
        self.run_until(dict(self.body, kind="post", start_id=3, end_id=2))
        self.assertEqual(self.calls, [3, 2])
        self.assertEqual(len(list(old.glob("*.png"))), 2)
        q = self.site.call("inspect_site_collection", dict(kind="post", view="resources", order="desc"))
        self.assertEqual([r["number"] for r in q["items"]], [3, 2])
        with self.assertRaises(ValueError):
            self.site.call("inspect_site_collection", dict(kind="post", view="resources", order="unknown"))

    def test_flat_root_owns_new_albums_and_reuses_post_range_without_category_trees(self):
        root = self.root.parent / "Albums"
        owned = root / "Book"
        owned.mkdir(parents=True)
        albums.save(dict(revision=albums.list_albums({})["revision"], album=dict(
            title="Book", directory=str(owned), variants=[dict(path=str(owned), label="local")])))
        body = dict(self.body, root=str(root), kind="post", start_id=3, end_id=3)
        self.assertEqual(self.run_until(body)["downloaded"], 1)
        self.assertEqual(self.run_until(dict(body, start_id=2, end_id=2))["downloaded"], 1)
        self.items = [picture(6)]
        self.assertEqual(self.run_until(dict(self.body, root=str(root)))["downloaded"], 1)
        rows = albums.list_albums({})["albums"]
        loose, pool = rows[2:]
        self.assertEqual(loose["title"], "散图 0000000–0000999")
        self.assertEqual(loose["variants"][0]["imageCount"], 2)
        self.assertEqual(pool["originalTitle"], "../Test / Book")
        self.assertEqual(pool["directory"], str(root / "Pool 000045"))
        self.assertEqual(set(root.iterdir()), {owned, root / loose["title"], root / "Pool 000045"})
        for row in (loose, pool):
            self.assertEqual(row["directory"], row["variants"][0]["path"])
        self.assertEqual(self.run_until(dict(self.body, root=str(root)))["downloaded"], 0)

    def test_grouped_library_uses_incoming_and_singles_and_reuses_existing_versions(self):
        root = self.root.parent / "Albums"
        version = root / "C" / "Colors" / "Scans" / "PNG"
        version.mkdir(parents=True)
        albums.save(dict(revision=albums.list_albums({})["revision"], album=dict(
            title="Colors", variants=[dict(path=str(version), label="PNG")])))
        body = dict(self.body, root=str(root))
        self.assertEqual(self.run_until(body)["downloaded"], 2)
        self.items = [picture(6), picture(7), picture(8)]
        self.assertEqual(self.run_until(body)["downloaded"], 3)
        self.items = [picture(9), picture(10)]
        self.assertEqual(self.run_until(dict(body, kind="post", start_id=10, end_id=9))["downloaded"], 2)
        book, pool, loose = albums.list_albums({})["albums"][1:]
        self.assertEqual(book["directory"], str(root / "C" / "Colors"))
        self.assertEqual(pool["directory"], str(root / "!" / "Pool 000045"))
        self.assertEqual(loose["directory"], str(root.parent / "Singles" / "Yande" / "0000000-0009999"))
        self.assertEqual(pool["variants"][0]["imageCount"], 5)
        self.assertEqual(loose["variants"][0]["imageCount"], 2)
        self.assertEqual(set(root.iterdir()), {root / "C", root / "!"})
        self.assertCountEqual(loose["variants"][0]["fileNames"], ["yande.re 9.png", "yande.re 10.png"])

    def test_post_ranges_share_one_station_without_changing_each_others_membership(self):
        root = self.root.parent / "Albums"
        version = root / "C" / "Colors"
        version.mkdir(parents=True)
        albums.save(dict(revision=albums.list_albums({})["revision"], album=dict(
            title="Colors", variants=[dict(path=str(version), label="PNG")])))
        shared = root.parent / "Singles" / "Yande" / "0000000-0009999"
        first, raw = picture(19)
        self.items.append((dict(first, id=1019), raw))
        def run(number):
            return self.run_until(dict(self.body, root=str(root), kind="post", start_id=number, end_id=number))
        self.assertEqual(run(2)["downloaded"], 1)
        (shared / "other.png").write_bytes(b"not registered")
        self.assertEqual(run(1019)["downloaded"], 1)
        self.assertEqual(run(3)["downloaded"], 1)
        old = albums.list_albums({})
        one, two = old["albums"][-2:]
        self.assertEqual((one["directory"], two["directory"]), (str(shared), str(shared)))
        self.assertEqual(one["variants"][0]["fileNames"], ["yande.re 2.png", "yande.re 3.png"])
        self.assertEqual(two["variants"][0]["fileNames"], ["yande.re 1019.png"])
        self.assertEqual(two["title"], "散图 0001000–0001999")
        self.assertEqual(self.calls, [2, 1019, 3])
        for number in (2, 1019, 3):
            result = run(number)
            self.assertEqual((result["failed"], result["downloaded"]), (0, 0), result)
        self.assertEqual(albums.list_albums({}), old)
        self.assertEqual(len(list(shared.iterdir())), 4)

    def test_post_groups_cross_the_physical_boundary_but_reuse_old_flat_members(self):
        root = self.root.parent / "Albums"
        book = root / "C" / "Colors"
        book.mkdir(parents=True)
        albums.save(dict(revision=albums.list_albums({})["revision"],
                         album=dict(title="Colors", variants=[dict(path=str(book))])))
        base = root.parent / "Singles" / "Yande"
        base.mkdir(parents=True)
        legacy = base / "yande.re 2.png"
        legacy.write_bytes(self.items[0][1])
        albums.save(dict(revision=albums.list_albums({})["revision"], album=dict(
            title="Legacy loose", directory=str(base), archiveState="Loose", variants=[
                dict(path=str(base), imageCount=1, yandePostIds=["2"], fileNames=[legacy.name])])))
        for n, color in ((289999, 17), (290000, 18), (289998, 19)):
            picture_meta, raw = picture(color)
            self.items.append((dict(picture_meta, id=n), raw))
        for n in (3, 289999, 290000, 289998):
            result = self.run_until(dict(self.body, root=str(root), kind="post", start_id=n, end_id=n))
            self.assertEqual((result["downloaded"], result["failed"]), (1, 0), result)
        old, lower, upper = albums.list_albums({})["albums"][-3:]
        self.assertEqual(old["directory"], str(base))
        self.assertEqual(old["variants"][0]["fileNames"], [legacy.name, "yande.re 3.png"])
        self.assertEqual(legacy.read_bytes(), self.items[0][1])
        for row, group, title, posts in (
                (lower, "0280000-0289999", "散图 0289000–0289999", [289999, 289998]),
                (upper, "0290000-0299999", "散图 0290000–0290999", [290000])):
            folder = base / group
            self.assertEqual(row["directory"], str(folder))
            self.assertEqual(row["title"], title)
            self.assertEqual(row["variants"][0]["yandePostIds"], list(map(str, posts)))
            self.assertCountEqual((p.name for p in folder.iterdir()), [f"yande.re {n}.png" for n in posts])

    def test_wrong_group_ambiguous_claim_and_exclusive_folder_stop_before_download(self):
        root = self.root.parent / "Albums"
        book = root / "C" / "Colors"
        book.mkdir(parents=True)
        base = root.parent / "Singles" / "Yande"
        right = base / "0280000-0289999"
        wrong = base / "0290000-0299999"
        for folder in (right, wrong):
            folder.mkdir(parents=True)
        rows = [dict(id="a", directory=str(book), variants=[dict(path=str(book))], sources=[])]
        def claim(folder, number, exclusive=False):
            version = dict(path=str(folder), yandePostIds=[str(number)])
            if not exclusive:
                version.update(fileNames=[f"yande.re {number}.png"])
            return dict(id=str(number), directory=str(folder), variants=[version], sources=[])
        multiple = claim(right, 280010)
        multiple["variants"].append(dict(path=str(root / "Elsewhere")))
        mixed = claim(right, 280011)
        mixed["variants"][0]["yandePostIds"].append("281023")
        for conflict in ([claim(wrong, 280010)], [claim(base / "garbage", 280010)],
                         [claim(base, 280010), claim(right, 280012)], [claim(right, 280010, True)],
                         [claim(base, 280010, True)], [multiple], [mixed],
                         [dict(claim(right, 280010), sources=[dict(kind="pool")])]):
            with self.subTest(conflict=conflict):
                target, reason = _target("post", 280011, root, rows + conflict)
                self.assertIsNone(target)
                self.assertTrue(reason)
        for path in (base, right):
            target, reason = _target("post", 280011, root, rows + [claim(path, 280010)])
            self.assertFalse(reason)
            self.assertEqual(target["directory"], str(path))
            self.assertEqual(target["album_id"], "280010")
        self.assertFalse(self.calls)

    def test_mixed_roots_reuse_flat_scatter_and_reject_duplicate_or_unclaimed_folders(self):
        root = self.root.parent / "Albums"
        grouped = root / "C" / "Colors"
        flat = root / "散图 1265000–1265999"
        for path in (grouped, flat / "PNG"):
            path.mkdir(parents=True)
        rows = [dict(id="1", directory=str(grouped), variants=[dict(path=str(grouped))], sources=[]),
                dict(id="2", directory=str(flat), variants=[dict(path=str(flat / "PNG"))], sources=[])]
        target, _ = _target("post", 1265100, root, rows)
        self.assertEqual(target["directory"], str(flat / "PNG"))
        self.assertFalse((root / "[汉字]").exists())
        self.assertIsNone(_target("post", 1265100, root, rows[:1])[0])
        (root / "Pool 000045").mkdir()
        self.assertIsNone(_target("pool", 45, root, rows)[0])
        self.assertFalse((root / "!").exists())
        other = root / "[汉字]" / flat.name
        other.mkdir(parents=True)
        rows.append(dict(id="3", directory=str(other), variants=[dict(path=str(other))], sources=[]))
        self.assertIsNone(_target("post", 1265100, root, rows)[0])

    def test_offline_failure_resumes_and_missing_number_is_not_coverage(self):
        self.http.side_effect = YandeError("连接异常")
        result = self.run_until(self.body, "failed")
        self.assertEqual(result["done"], 0)
        self.http.side_effect = YandeNotFound("404")
        result = self.run_until(dict(action="resume"))
        self.assertGreater(result["failed"], 0)
        detail = self.site.call("inspect_site_collection", {"view":"detail", "number":45})
        self.assertEqual(detail["resource"]["state"], "failed")
        self.assertFalse(detail["resource"]["checked"])

    def test_unowned_directory_never_adopted(self):
        folder = self.root / "Incoming" / "yande.re" / "Pool 000045"
        folder.mkdir(parents=True)
        (folder / "user.txt").write_text("x")
        result = self.run_until(self.body)
        self.assertGreater(result["failed"], 0)
        self.assertFalse(self.calls)
        self.assertEqual(len(albums.list_albums({})["albums"]), 1)

    def test_local_routes_use_only_explicit_valid_configuration(self):
        self.assertIsNone(originals.original_opener())
        self.assertIsNone(originals.preview_opener())
        path = self.ws / "config/features/site-collection/providers.local.yaml"
        path.parent.mkdir(parents=True)
        path.write_text("schema_version: 1\nyande_originals:\n  address: 127.0.0.1\n  proxy_port: 8112\n")
        with self.assertRaises(ValueError):
            originals.original_opener()
        path.write_text(path.read_text().replace("127.0.0.1", "8.8.8.8"))
        opener = originals.original_opener()
        with self.assertRaises(ValueError):
            opener.open("https://example.invalid/file")
        with self.assertRaises(ValueError):
            opener.open("https://assets.yande.re/data/preview/a.jpg")
        preview = originals.preview_opener()
        for url in ("https://files.yande.re/image/a.jpg", "https://assets.yande.re/image/a.jpg",
                    "https://assets.yande.re/data/sample/a.jpg", "https://example.invalid/data/preview/a.jpg"):
            with self.assertRaises(ValueError):
                preview.open(url)


if __name__ == "__main__":
    unittest.main()
