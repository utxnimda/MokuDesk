"""Exercise copy-only album placement through the real intake session."""
import json
import os
from pathlib import Path
import unittest

import test_intake
from directory_organizer.completion import CompletionStore


@unittest.skipUnless(os.name == "nt", "Windows desktop MCP")
class MusicStorageTest(unittest.TestCase):
    call = test_intake.IntakeTest.call
    apply = test_intake.IntakeTest.apply

    def setUp(self):
        test_intake.IntakeTest.setUp(self)
        self.edition = self.media / "样例" / "样例_BDRip"
        self.edition.mkdir(parents=True)
        (self.edition / "01.mkv").write_bytes(b"episode")
        self.cd = self.edition / "样例_BDRip_CD"
        self.source = self.directory / "[OST] Part One"
        (self.source / "BK").mkdir(parents=True)
        for name in ("Album.flac", "Album.cue", "BK/Art.png"):
            (self.source / name).write_bytes(name.encode())
        scan = self.call("inspect_release", source=str(self.source), category="日漫", content="soundtrack")
        self.args = dict(work_key=self.key, scan_id=scan["scan_id"], cd_press_path=self.edition.name,
                         press_groups=[], source_policy="keep")

    def register(self, key=None, name=None):
        plan = self.call("preview_add_collection", work_key=key or self.key,
                         work_path=str(self.edition.parent), press_path=name or self.edition.name,
                         press_format="BDRip", press_group="A")
        self.call("apply_collection", plan_id=plan["plan_id"], summary=plan["summary"])

    def blocked(self, **changes):
        response = self.client.tool("preview_archive", **{**self.args, **changes})
        self.assertTrue(response.get("isError"), response)

    def stale(self, plan):
        response = self.client.tool("apply_archive", plan_id=plan["plan_id"], summary=plan["summary"])
        self.assertTrue(response.get("isError"), response)

    def test_whole_package_no_registration_links_or_cleanup_and_safe_retry(self):
        self.register()
        before = self.call("find_work", query=self.key)
        for fmt in ("OST", "ＣＤ", "Soundtrack"):
            res = self.client.tool("preview_add_collection", work_key=self.key, press_path="Album",
                                   press_format=fmt, continuation_title="Album")
            self.assertTrue(res.get("isError"), res)
            self.assertIn("cd_press_path", res["content"][0]["text"])
        preview = self.call("preview_archive", **{**self.args, "source_policy": "preview"})
        self.assertEqual((preview["status"], preview["version_count"]), ("preview", 0))
        self.stale(preview)
        self.assertFalse(self.cd.exists())
        plan = self.call("preview_archive", **self.args)
        self.assertFalse(plan["resuming"])
        self.assertEqual(plan["change"], "store_cd")
        dest = self.cd / self.source.name
        self.assertEqual(Path(plan["cd_path"]), dest)
        self.assertEqual(plan["file_count"], 3)
        for row in plan["files"]:
            self.assertEqual(Path(plan["work_path"]) / row["target"], dest / row["source"])
        self.assertFalse(self.cd.exists())
        saved = self.apply(plan)
        self.assertEqual(saved, self.apply(plan))
        self.assertEqual((saved["status"], saved["db_committed"]), ("applied", False))
        self.assertNotIn("shortcuts", saved)
        self.assertNotIn("cleanup", saved)
        self.assertEqual(Path(saved["cd_path"]), dest)
        header = json.loads(Path(saved["media"]["receipt_path"]).read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(header["selected_files"], sorted(r["source"] for r in plan["files"]))
        self.assertTrue(self.client.tool("cleanup_source", plan_id=plan["plan_id"], summary=plan["summary"])["isError"])
        resumed = self.call("preview_archive", **self.args)
        self.assertTrue(resumed["resuming"])
        self.assertEqual(self.apply(resumed)["media"], saved["media"])
        for row in plan["files"]:
            self.assertEqual((self.source / row["source"]).read_bytes(), (dest / row["source"]).read_bytes())
        self.assertEqual(before, self.call("find_work", query=self.key))
        self.assertFalse(any(self.links.iterdir()))
        self.assertEqual((self.edition / "01.mkv").read_bytes(), b"episode")

    def test_only_existing_online_edition_and_explicit_copy_options(self):
        self.blocked()
        self.register()
        for changes in ({"source_policy": "cleanup"}, {"press_groups": ["-"]}, {"press_formats": ["OST"]},
                        {"file_ranges": ["1"]}, {"file_targets": ["1=a"]}, {"target_root": str(self.media)},
                        {"cd_press_path": self.edition.name + "/CD"}, {"cd_press_path": "Missing"}):
            self.blocked(**changes)
        (self.directory / "video").mkdir()
        (self.directory / "video" / "01.mkv").write_bytes(b"mkv")
        scan = self.call("inspect_release", source=str(self.directory / "video"), category="日漫")
        self.blocked(scan_id=scan["scan_id"])
        scan = self.call("inspect_release", source=str(self.source), category="韩剧", content="soundtrack")
        self.blocked(scan_id=scan["scan_id"])
        plan = self.call("preview_archive", **self.args)
        self.edition.rename(self.edition.with_name("Offline"))
        self.stale(plan)
        self.blocked()

    def test_existing_cd_conflicts_and_unrelated_albums(self):
        self.register()
        cd = self.edition / "CD"
        cd.mkdir()
        (cd / "other.flac").write_bytes(b"old")
        plan = self.call("preview_archive", **self.args)
        self.assertEqual(Path(plan["cd_path"]), cd / self.source.name)
        self.cd.mkdir()
        self.stale(plan)
        self.blocked()
        self.cd.rmdir()
        self.apply(self.call("preview_archive", **self.args))
        self.assertEqual((cd / "other.flac").read_bytes(), b"old")
        self.assertFalse(self.cd.exists())
        (self.source / "Album.flac").write_bytes(b"new source")
        scan = self.call("inspect_release", source=str(self.source), category="日漫", content="soundtrack")
        self.blocked(scan_id=scan["scan_id"])
        self.assertEqual((cd / self.source.name / "Album.flac").read_bytes(), b"Album.flac")

    def test_recheck_source_and_directory_identity_before_copy(self):
        self.register()
        plan = self.call("preview_archive", **self.args)
        self.edition.rename(self.edition.with_name("Old"))
        self.edition.mkdir()
        self.stale(plan)
        self.assertFalse(self.cd.exists())
        plan = self.call("preview_archive", **self.args)
        (self.source / "Album.flac").write_bytes(b"changed")
        self.stale(plan)
        self.blocked()
        self.assertFalse(self.cd.exists())

    def test_recheck_markers_shared_bindings_and_record_before_copy(self):
        self.register()
        store = CompletionStore(self.workspace / "data/features/directory-organizer/state/completed.json")
        store.set(self.edition, True)
        self.blocked()
        store.set(self.edition, False)
        plan = self.call("preview_archive", **self.args)
        store.set(self.edition, True)
        store.set(self.edition, False)
        self.stale(plan)
        plan = self.call("preview_archive", **self.args)
        self.register(name="Other")
        self.stale(plan)
        plan = self.call("preview_archive", **self.args)
        other = self.apply(self.call("preview_add_work", title="第二部", country="japan", domain="animation",
                                     release_type="tv", start_date="20041021"))
        self.register(key=other["work_key"])
        self.stale(plan)
        self.blocked()
        self.assertFalse(self.cd.exists())


if __name__ == "__main__":
    unittest.main()
