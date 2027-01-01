"""Exercise the public service with empty workspaces and in-memory station responses."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from image_manager import service as albums
from site_collection import ledger, service


def scanned(n, members):
    return dict(number=n, title=f"Gallery {n}", state="complete", total=len(members), verified=len(members),
                missing=0, variants=len(members), reason="", items=[
                    dict(post_id=post, md5=digest, status="present", has_children=True)
                    for post, digest in members.items()])


class SiteTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ws = Path(temp.name).resolve()
        (self.ws / "config").mkdir()
        (self.ws / "data/source/Image").mkdir(parents=True)
        env = patch.dict(os.environ, MEDIA_MANAGER_WORKSPACE_ROOT=str(self.ws), NIMDA_WORKSPACE_ROOT="")
        env.start()
        self.addCleanup(env.stop)
        self.session = service.SiteSession()

    def get(self, view="overview", **args):
        return self.session.call("inspect_site_collection", dict(view=view, **args))

    def preview(self, action, **args):
        return self.session.call("preview_site_change", dict(action=action, **args))

    def save(self, proposal, **extra):
        return self.session.call("apply_site_change", {**{k: proposal[k] for k in ("plan_id", "summary")}, **extra})

    def apply(self, action, **args):
        result = self.save(self.preview(action, **args))
        self.assertEqual(result["status"], "applied")

    def album(self, name="Spring"):
        listing = albums.list_albums({})
        return albums.save(dict(revision=listing["revision"], album=dict(
            title=name, sources=[dict(platform="yande.re", kind="pool", externalId="0041")],
            variants=[dict(path=str(self.ws / "album"), label="A", imageCount=2, yandePostIds=["93", "128"]),
                      dict(path=str(self.ws / "another"), label="B", yandePostIds=["128"])])))

    def test_ignored_decisions_suppress_pending_but_do_not_fake_coverage(self):
        self.apply("decision", start_id=2, end_id=4, decision="collect", note="原图")
        self.apply("decision", number=2, decision="ignore")
        self.apply("decision", number=3, decision="later")
        self.assertEqual([r["number"] for r in self.get("pending")["items"]], [4])
        self.assertEqual(self.get("resources", query="原图", decision="collect")["total"], 1)
        info = self.get()["progress"]["pool"]
        self.assertEqual((info["checked"], info["next"]), (0, 4))
        self.assertIsNone(info["continuous"])

    def test_intervals_manual_holes_and_independent_types(self):
        self.apply("mark_checked", start_id=2, end_id=1_000_001, kind="post")
        self.apply("reset_checked", start_id=62, end_id=66, kind="post")
        post = self.get()["progress"]["post"]
        self.assertEqual((post["next"], post["continuous"], post["checked"]), (62, 61, 999995))
        self.assertFalse(self.get("progress", kind="post", start_id=60)["items"][2]["checked"])
        self.assertEqual(self.get()["progress"]["pool"]["checked"], 0)
        self.apply("mark_checked", start_id=61, end_id=66, kind="post")
        self.assertEqual(self.get()["progress"]["post"]["next"], 1000002)
        self.assertEqual(self.preview("mark_checked", number=63, kind="post")["status"], "no_changes")
        self.assertLess(next(ledger.root().glob("*.json")).stat().st_size, 4096)

    def test_pool_download_filters_are_consistent_across_pages_details_and_grid(self):
        self.album()
        ledger.legacy_path().write_text("[0042] Old\n", encoding="utf-8")
        self.apply("import_legacy")
        self.apply("decision", number=43, decision="collect")
        self.apply("mark_checked", number=44)
        outcomes = {
            41: ["missing"], 45: ["missing", "missing"], 46: ["present", "missing"],
            47: ["unregistered"], 48: ["offline"], 49: ["conflict"], 50: ["unavailable"],
            51: ["failed"], 52: ["present"], 53: ["missing"], 54: [],
        }
        for number, statuses in outcomes.items():
            items = [dict(post_id=i, status=s) for i, s in enumerate(statuses, 1)]
            row = service.yande._summary(number, f"Gallery {number}", items)
            with patch.object(service.yande, "scan", return_value=[row]):
                self.apply("scan", number=number)
        self.apply("decision", number=55, kind="post", decision="collect")
        stats = self.get()["stats"]
        self.assertEqual((stats["undownloaded_pools"], stats["unlinked_pools"]), (2, 2))
        grid = self.get("progress", kind="pool", start_id=41)["items"]
        for state, expected in (("undownloaded", [45, 53]), ("unlinked_pool", [42, 43])):
            with self.subTest(state=state):
                rows = self.get("resources", state=state)["items"]
                self.assertEqual([r["number"] for r in rows], expected)
                self.assertTrue(all(r[state] is True for r in rows))
                self.assertEqual([r["number"] for r in grid if r[state]], expected)
                self.assertTrue(self.get("detail", number=expected[0])["resource"][state])
                self.assertFalse(self.get("detail", number=44)["resource"][state])
                page = self.get("resources", state=state, page_size=1, page=2, order="desc")
                self.assertEqual((page["total"], page["items"][0]["number"]), (2, expected[0]))
                with self.assertRaisesRegex(ValueError, "Pool"):
                    self.get("resources", state=state, kind="post")

    def test_exact_pool_lookup_only_matches_local_rows_and_refreshes_after_registration(self):
        self.apply("decision", number=41, decision="collect")
        self.apply("decision", number=43, decision="follow")
        self.apply("decision", number=42, kind="post", decision="collect")
        args = dict(view="resources", kind="pool", numbers=[43, 41, 42, 44], page_size=20)
        with patch.object(service.yande, "scan") as scan:
            rows = self.get(**args)
            self.assertEqual([r["number"] for r in rows["items"]], [41, 43])
            self.assertEqual(rows["stats"]["unlinked_pools"], 2)
            self.album()
            after = self.get(**args, order="desc")
            self.assertEqual([r["number"] for r in after["items"]], [43, 41])
            self.assertTrue(after["items"][1]["registered"])
            self.assertFalse(after["items"][1]["unlinked_pool"])
            self.assertEqual(after["stats"]["unlinked_pools"], 1)
            self.assertEqual(self.get(**args, state="unlinked_pool")["total"], 1)
            self.assertEqual(self.get("resources", numbers=list(range(1, 21)))["total"], 0)
            scan.assert_not_called()

    def test_exact_pool_lookup_rejects_wrong_scopes_and_invalid_numbers(self):
        for values in (None, "1", [], [0], [-1], ["1"], [True], [1.5], [{}], [1, 1], [2147483648],
                       list(range(1, 22))):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.get("resources", numbers=values)
        for view, kind in (("resources", "post"), ("progress", "pool"), ("overview", "pool"),
                           ("pending", "pool"), ("detail", "pool"), ("history", "pool")):
            with self.subTest(view=view, kind=kind), self.assertRaisesRegex(ValueError, "numbers"):
                self.get(view, kind=kind, numbers=[1])
        self.assertFalse(ledger.root().exists())

    def test_import_and_index_derived_from_live_catalog_without_writing_albums(self):
        self.album()
        before = albums.list_albums({})
        ledger.legacy_path().write_text("[00041] Spring\n[0042]\n[43] Old\n", encoding="utf-8")
        plan = self.preview("import_legacy")
        self.assertFalse(ledger.root().exists())
        self.assertEqual(plan["total"], 3)
        plan["items"][0]["title"] = "tampered"
        self.save(plan)
        self.assertNotIn("tampered", next(ledger.root().glob("*.json")).read_text("utf-8"))
        self.assertEqual(self.preview("import_legacy")["status"], "no_changes")
        stats = self.get()["stats"]
        self.assertEqual((stats["pools"], stats["legacy"], stats["legacy_only"]), (1, 3, 2))
        self.assertEqual((stats["unique_posts"], stats["duplicate_ids"], stats["files"]), (2, 1, 2))
        self.assertEqual(stats["highest_recorded_post"], 128)
        self.assertEqual(self.get()["progress"]["post"]["checked"], 0)
        detail = self.get("detail", kind="post", number=128)["resource"]
        self.assertEqual(len(detail["albums"][0]["variants"]), 2)
        self.assertEqual(detail["state"], "registered")
        self.assertEqual(self.get("pending")["total"], 2)
        self.apply("rebuild_index")
        self.assertEqual(self.get()["stats"], stats)
        self.assertEqual(albums.list_albums({}), before)

    def test_changes_to_legacy_or_album_revision_invalidate_previews(self):
        ledger.legacy_path().write_text("[14]", encoding="utf-8")
        proposal = self.preview("import_legacy")
        ledger.legacy_path().write_text("[15]", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "台账已变更"):
            self.save(proposal)
        proposal = self.preview("decision", number=23, decision="ignore")
        self.album()
        with self.assertRaisesRegex(ValueError, "已变更"):
            self.save(proposal)
        self.assertEqual(self.get("history")["total"], 0)

    def test_confirm_once_expiry_session_and_page_boundaries(self):
        p = self.preview("decision", start_id=21, end_id=39, decision="later")
        page = self.session.call("get_plan", dict(plan_id=p["plan_id"], page=2))
        self.assertEqual(len(page["items"]), 3)
        with self.assertRaises(ValueError):
            service.SiteSession().call("get_plan", dict(plan_id=p["plan_id"]))
        with self.assertRaisesRegex(ValueError, "摘要"):
            self.save(p, summary="different")
        stale = self.preview("mark_checked", number=101)
        self.assertEqual(self.save(p), self.save(p))
        self.assertEqual(self.get("history")["total"], 1)
        with self.assertRaisesRegex(ValueError, "已变更"):
            self.save(stale)
        p = self.preview("mark_checked", number=151)
        with patch("site_collection.service.time.monotonic", return_value=time.monotonic()+1000):
            with self.assertRaisesRegex(ValueError, "过期"):
                self.save(p)

    def test_previous_valid_snapshot_survives_failure_and_counts_updates(self):
        old = scanned(22, {1: "aa", 2: "bb"})
        new = scanned(22, {2: "cc", 3: "dd"})
        with patch.object(service.yande, "scan", side_effect=[[old], TimeoutError(), [new], [scanned(2, {2: "cc"})]]):
            plan = self.preview("scan", number=22)
            self.assertFalse(ledger.root().exists())
            self.save(plan)
            self.apply("scan", number=22)
            self.assertEqual(self.get("pending", state="failed")["total"], 1)
            self.assertEqual(self.get()["progress"]["pool"]["next"], 22)
            self.apply("scan", number=22)
            self.apply("scan", number=2, kind="post")
        self.assertEqual(self.get()["stats"]["variants"], 2)
        self.assertEqual(self.get("resources", state="updated")["total"], 1)
        self.apply("rebuild_index")
        detail = self.get("detail", number=22, page=2, page_size=1)
        self.assertEqual(detail["items"][0]["post_id"], 3)
        self.assertEqual([detail["resource"][key] for key in ("added", "removed", "changed")], [1, 1, 1])
        self.assertEqual(self.get()["stats"]["updates"], 1)
        self.assertEqual(self.get()["progress"]["pool"]["checked"], 1)

    def test_segment_rollover_rebuild_and_corrupt_chain(self):
        with patch.object(ledger, "_PAGE_COUNT", 2):
            for n in range(4):
                self.apply("mark_checked", number=n+1)
        paths = sorted(ledger.root().glob("*.json"))
        self.assertEqual(len(paths), 2)
        self.apply("rebuild_index")
        self.assertEqual(self.get("history")["total"], 4)
        original = paths[0].read_bytes()
        paths[0].write_bytes(original + b" ")
        with self.assertRaisesRegex(ValueError, "分段|顺序"):
            self.get()
        paths[0].write_bytes(original)
        self.assertEqual(self.get("history")["total"], 4)
        data = json.loads(original)
        data["schema_version"] = 2
        paths[0].write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "版本"):
            self.get()

    def test_bad_parameters_never_reach_network_or_write(self):
        with patch.object(service.yande, "scan") as scan:
            for args in (dict(number=True), dict(kind="other", number=2), dict(number=0),
                         dict(kind="post", start_id=5, end_id=105), dict(number=5, directory="elsewhere"),
                         dict(number=1, site="example.com"), dict(number=1, start_id=1),
                         dict(start_id=2, end_id=3), dict(number=2147483648)):
                with self.subTest(args=args), self.assertRaises(ValueError):
                    self.preview("scan", **args)
            scan.assert_not_called()
        with self.assertRaises(ValueError):
            self.get("resources", state="'; DROP TABLE fact")
        with self.assertRaises(ValueError):
            self.preview("import_legacy", path=str(self.ws))
        self.assertFalse(ledger.root().exists())

    def test_workspace_change_cannot_retarget_confirmation(self):
        plan = self.preview("mark_checked", number=5)
        other = self.ws / "new"
        (other / "config").mkdir(parents=True)
        (other / "data").mkdir()
        with patch.dict(os.environ, MEDIA_MANAGER_WORKSPACE_ROOT=str(other)):
            with self.assertRaisesRegex(ValueError, "工作区"):
                self.save(plan)
        self.assertFalse(ledger.root().exists())


if __name__ == "__main__":
    unittest.main()
