"""Exercise the actual Windows MCP entry, editor, disk and shortcut providers."""
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import uuid

from test_mcp_stdio import MCPClient, server


@unittest.skipUnless(os.name == "nt", "The packaged desktop uses Windows shortcuts")
class IntakeTest(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.workspace = self.directory / "workspace"
        self.media = self.directory / "media"
        self.links = self.directory / "links"
        self.source = self.directory / "[2004][Example][BDRIP][1080P][1-12Fin+SP]"
        for path in (self.source, self.media, self.links):
            path.mkdir()
        shutil.copytree(server.APPLICATION / "defaults/config", self.workspace / "config")
        (self.workspace / "data/features/collection-detail/db").mkdir(parents=True)
        config = {"version": 1, "paths": {"filesystem_root": "data/features/collection-detail/db",
                                          "resource_roots": [str(self.media)], "shortcut_root": str(self.links)}}
        (self.workspace / "config/features/collection-detail/config.yaml").write_text(json.dumps(config), encoding="utf-8")
        self.client = MCPClient(self.workspace, "Local\\MokuDesk.Intake." + uuid.uuid4().hex, self.directory / "profile")
        self.addCleanup(self.client.close)
        self.client.init()
        plan = self.call("preview_add_work", title="样例", country="japan", domain="animation",
                         release_type="tv", start_date="20040707")
        self.key = self.apply(plan)["work_key"]
        for name, code in (("Alpha", "A"), ("Beta", "B"), ("Jsum", "JSUM")):
            proposal = self.call("preview_add_collection", operation="register_group", group_kind="release",
                                 group_name=name, press_group=code)
            self.assertEqual(self.apply(proposal)["code"], code)

    def call(self, method, **args):
        response = self.client.tool(method, **args)
        self.assertFalse(response.get("isError"), response)
        result = json.loads(response["content"][0]["text"])
        if result.get("status") == "pending":
            return self.call("get_task", job_id=result["job_id"])
        return result["result"] if result.get("status") == "completed" else result

    def apply(self, plan):
        return self.call(plan.get("operation", "apply_work"), plan_id=plan["plan_id"], summary=plan["summary"])

    def scan(self):
        return self.call("inspect_release", source=str(self.source), category="日漫")

    def fixture_files(self):
        files = [f"[Example][{episode:02}][BDRip][H264(ED30fps)_FLAC].mkv" for episode in range(1, 13)]
        files += [f"[Example][NCOP Ver.{v}].mkv" for v in range(1, 5)]
        files += ["[Example][NCED].mkv", "[Vol.01][Menu].png", "[Vol.02][Menu].png",
                  "[Example][Advice].mkv", "[Example][Logo].mkv", "[Example][Producer Logo].mkv"]
        for name in files:
            (self.source / name).write_bytes(name.encode())

    def _readback_failure(self, policy, *, block_history=False):
        self.fixture_files()
        with patch.dict(os.environ, {"MEDIA_MANAGER_APPLICATION_ROOT": str(server.APPLICATION),
                                    "MEDIA_MANAGER_WORKSPACE_ROOT": str(self.workspace)}):
            from media_manager_app.ai_tools import ToolSession
            from catalog_library import archive_edits
            session = ToolSession(server.load_jp_tv_browse_settings())
            scan = session.call("inspect_release", {"source": str(self.source), "category": "日漫"})
            plan = session.call("preview_archive", {"work_key": self.key, "scan_id": scan["scan_id"],
                                "source_policy": policy, "press_groups": ["A"]})
            args = {"plan_id": plan["plan_id"], "summary": plan["summary"]}
            index = session.intake.history / "intake"
            if block_history:
                index.parent.mkdir(parents=True, exist_ok=True)
                index.write_bytes(b"keep")
            with patch.object(archive_edits, "save_editions", wraps=archive_edits.save_editions) as save, \
                    patch.object(archive_edits, "verify_editions", side_effect=OSError("readback unavailable")), \
                    patch.object(session.intake, "_links") as links:
                result = session.call("apply_archive", args)
                self.assertTrue(result["db_committed"])
                self.assertEqual(result["status"], "committed_unverified")
                self.assertEqual(result["plan_id"], plan["plan_id"])
                self.assertTrue(result["work_key"])
                self.assertTrue(Path(result["media"]["receipt_path"]).is_file())
                self.assertIn("待核对", result["verification"]["message"])
                self.assertEqual(result["shortcuts"]["status"], "blocked")
                self.assertEqual(result["cleanup"]["status"], "blocked")
                self.assertEqual(session.call("apply_archive", args), result)
                queried = session.call("get_plan", {"plan_id": plan["plan_id"]})
                self.assertEqual(queried["status"], result["status"])
                self.assertEqual(queried["result"], result)
                save.assert_called_once()
                links.assert_not_called()
            if block_history:
                self.assertEqual(result["history"]["status"], "failed")
                self.assertEqual(index.read_bytes(), b"keep")
            else:
                recorded = json.loads((index / (plan["plan_id"] + ".json")).read_text("utf-8"))
                self.assertEqual(recorded["status"], result["status"])
                self.assertEqual(recorded["receipt"], Path(result["media"]["receipt_path"]).name)
                self.assertEqual(recorded["work_key"], result["work_key"])
                self.assertNotIn(str(self.directory), str(recorded))
            with self.assertRaises(ValueError):
                ToolSession(session.settings).call("apply_archive", args)
        self.assertEqual(len(list(self.media.rglob("*.mkv"))), 20)
        self.assertEqual(len(list(self.source.rglob("*.mkv"))), 20 if policy == "keep" else 0)

    def test_copy_commit_survives_readback_failure(self):
        self._readback_failure("keep")

    def test_move_commit_survives_readback_failure(self):
        self._readback_failure("cleanup")

    def test_committed_result_survives_receipt_index_failure(self):
        self._readback_failure("cleanup", block_history=True)

    def test_copy_and_links_after_changing_group(self):
        self.fixture_files()
        scan = self.scan()
        self.assertEqual(scan["file_count"], 22)
        options = dict(work_key=self.key, scan_id=scan["scan_id"], source_policy="keep")
        self.assertTrue(self.client.tool("preview_archive", press_groups=[], **options)["isError"])
        original = self.call("preview_archive", press_groups=["A"], **options)
        plan = self.call("preview_archive", press_groups=["B"], **options)
        self.assertEqual(original["versions"][0]["press_path"], "样例_BDRip")
        self.assertEqual(plan["versions"][0]["press_path"], "样例_BDRip")
        self.assertEqual(plan["versions"][0]["folders"]["样例_BDRip_Disc"], 12)
        self.assertEqual(self.call("get_plan", plan_id=plan["plan_id"], page=2)["files"][-1]["number"], 22)
        self.assertTrue(self.client.tool("apply_archive", plan_id=original["plan_id"], summary=original["summary"])["isError"])
        self.assertFalse(any(self.media.iterdir()))
        saved = self.apply(plan)
        self.assertEqual(self.apply(plan), saved)
        self.assertTrue(saved["db_committed"])
        self.assertEqual(saved["shortcuts"]["status"], "ready", saved)
        links = self.apply(saved["shortcuts"])
        self.assertEqual(links["status"], "verified", links)
        self.assertNotIn("cleanup", links)
        self.assertEqual(len(list(self.links.rglob("*.lnk"))), 1)
        self.assertEqual(len(list(self.source.iterdir())), 22)
        self.assertEqual(len(list(self.media.rglob("*.mkv"))), 20)
        current = self.call("get_work_inventory", work_key=self.key)
        self.assertEqual(current["total"], 1)
        self.assertEqual(current["versions"][0]["press_group"], "B")
        self.assertEqual(current["versions"][0]["shortcut"]["status"], "already_exists")
        blocked = self.client.tool("preview_archive", press_groups=["A"], **options)
        self.assertIn("样例_BDRip(B)", blocked["content"][0]["text"])
        rename = self.call("preview_add_collection", operation="normalize_directory", work_key=self.key,
                           press_path="样例_BDRip", incoming_group="A")
        self.assertEqual(Path(rename["changes"]["new_target"]).name, "样例_BDRip(B)")
        self.assertFalse(Path(rename["changes"]["new_target"]).exists())
        renamed = self.apply(rename)
        self.assertEqual(renamed["shortcuts"]["status"], "verified", renamed)
        self.assertTrue(Path(renamed["new_target"]).is_dir())
        self.assertFalse(Path(rename["changes"]["old_target"]).exists())
        self.assertEqual(self.apply(rename), renamed)
        duplicate = self.client.tool("preview_archive", press_groups=["A"], **options)
        self.assertTrue(duplicate["isError"])
        self.assertIn("内容完全相同", duplicate["content"][0]["text"])
        self.assertEqual(len(list(self.source.iterdir())), 22)

    def test_registered_groups_and_multiple_same_format(self):
        for prefix in ("BDRip", "WEB-DL"):
            folder = self.source / f"[Example][{prefix}][1080P]"
            folder.mkdir()
            (folder / "[Example][01].mkv").write_bytes(prefix.encode())
        options = dict(work_key=self.key, scan_id=self.scan()["scan_id"], source_policy="preview",
                       press_formats=["720p", "720P"])
        unknown = self.client.tool("preview_archive", press_groups=["NewGroup", "Alpha"], **options)
        self.assertTrue(unknown["isError"])
        plan = self.call("preview_archive", press_groups=["jsum", "Alpha"], **options)
        self.assertEqual([v["press_path"] for v in plan["versions"]], ["样例_720p", "样例_720P(A)"])
        self.assertEqual([v["press_group"] for v in plan["versions"]], ["JSUM", "A"])
        bad = self.client.tool("preview_archive", press_groups=["JSUM", "A"],
                               release_names=["样例_720p(JSUM)", "auto"], **options)
        self.assertTrue(bad["isError"])
        self.assertFalse(any(self.media.iterdir()))

    def test_box_set_explicit_selection_and_sharing(self):
        for num in range(1, 5):
            (self.source / f"Episode {num:02}.mkv").write_bytes(bytes([num]))
        scan = self.scan()
        options = dict(work_key=self.key, scan_id=scan["scan_id"], press_groups=["JSUM"], press_formats=["BDRip"])
        for ranges in ([], ["0"], ["5"], ["3-2"], ["1-2", "2"]):
            self.assertTrue(self.client.tool("preview_archive", file_ranges=ranges, source_policy="keep", **options)["isError"])
        self.assertTrue(self.client.tool("preview_archive", file_ranges=["1-2"], source_policy="cleanup", **options)["isError"])
        first = self.call("preview_archive", file_ranges=["1-2"], source_policy="keep",
                          file_targets=["1-2=Disc/"], **options)
        self.assertEqual(first["file_count"], 2)
        self.assertEqual(first["files"][0]["target"], "样例_BDRip/Disc/Episode 01.mkv")
        saved = self.apply(first)
        self.assertEqual(saved["media"]["files"], 2)
        self.assertNotIn("cleanup", self.apply(saved["shortcuts"]))
        other = self.apply(self.call("preview_add_work", title="续集", country="japan", domain="animation",
                                     release_type="tv", start_date="20041001"))
        options.update(work_key=other["work_key"], target_root=str(self.media), folder_name="样例",
                       file_ranges=["3", "4"], source_policy="keep")
        self.assertTrue(self.client.tool("preview_archive", **options)["isError"])
        self.assertTrue(self.client.tool("preview_archive", shared_folder="不同", **options)["isError"])
        second = self.call("preview_archive", shared_folder="样例", **options)
        self.assertEqual(second["shared_work_keys"], [self.key])
        self.assertEqual(self.apply(second)["media"]["files"], 2)
        self.assertEqual(len(list(self.source.iterdir())), 4)
        self.assertEqual(len(list((self.media / "样例").rglob("*.mkv"))), 4)

    def test_soundtrack_is_read_only_and_cannot_be_registered_by_archive(self):
        (self.source / "Album.flac").write_bytes(b"fLaC")
        (self.source / "Album.cue").write_text('FILE "Album.flac" WAVE')
        (self.source / "BK").mkdir()
        (self.source / "BK/01.png").write_bytes(b"front")
        self.assertTrue(self.client.tool("inspect_release", source=str(self.source), category="日漫")["isError"])
        scan = self.call("inspect_release", source=str(self.source), content="soundtrack", category="日漫")
        self.assertEqual((scan["version_count"], scan["file_count"]), (0, 3))
        self.assertEqual(scan["issues"][0]["code"], "music-deferred")
        self.assertFalse(scan["issues"][0]["blocking"])
        self.assertIn("cd_press_path", scan["issues"][0]["message"])
        self.assertTrue(all(r["version_id"] is None for r in scan["files"]))
        for policy in ("preview", "keep", "cleanup"):
            blocked = self.client.tool("preview_archive", work_key=self.key, scan_id=scan["scan_id"],
                                       press_groups=["-"], press_formats=["OST"], continuation_titles=["Album"],
                                       source_policy=policy)
            self.assertTrue(blocked["isError"])
            self.assertIn("_CD", blocked["content"][0]["text"])
        self.assertFalse(any(self.media.iterdir()))
        self.assertFalse(any(self.links.iterdir()))
        self.assertEqual(self.call("find_work", query=self.key)["resource_total"], 0)
        self.assertEqual((self.source / "BK/01.png").read_bytes(), b"front")

    def test_box_extras_do_not_create_an_edition_but_disc_names_are_allowed(self):
        (self.source / "[BD Box][01].mkv").write_bytes(b"episode")
        options = dict(work_key=self.key, scan_id=self.scan()["scan_id"], source_policy="keep",
                       press_groups=["JSUM"], press_formats=["BDRip"])
        for fields in ({"press_formats": ["BD Box"]}, {"release_names": ["BD_Box"]},
                       {"continuation_titles": ["Example BD-BOX 02 共通特典"]}):
            blocked = self.client.tool("preview_archive", **{**options, **fields})
            self.assertTrue(blocked.get("isError"), blocked)
            self.assertIn("BD Box", blocked["content"][0]["text"])
        plan = self.call("preview_archive", **options)
        self.assertEqual(plan["new_entries"], ["主收集 BDRip/JSUM"])
        self.assertFalse(any(self.media.iterdir()))
        self.assertEqual(self.call("find_work", query=self.key)["resource_total"], 0)

    def test_mixed_archive_requires_video_selection_and_keeps_external_audio(self):
        (self.source / "OST").mkdir()
        for name in ("OST/01.flac", "OST/cover.jpg", "Show [01].mkv", "Show [01].JPN.flac"):
            (self.source / name).write_bytes(name.encode())
        scan = self.scan()
        options = dict(work_key=self.key, scan_id=scan["scan_id"], press_groups=["A"], source_policy="keep")
        blocked = self.client.tool("preview_archive", **options)
        self.assertTrue(blocked["isError"])
        self.assertIn("file_ranges", blocked["content"][0]["text"])
        selected = [str(r["number"]) for r in scan["files"] if r["source"].startswith("Show ")]
        plan = self.call("preview_archive", file_ranges=selected, **options)
        self.assertEqual(plan["file_count"], 2)
        self.assertEqual(len({Path(r["target"]).parent for r in plan["files"]}), 1)
        self.assertEqual(self.apply(plan)["media"]["files"], 2)
        self.assertEqual(self.call("find_work", query=self.key)["resource_total"], 1)
        self.assertEqual((self.source / "OST/01.flac").read_bytes(), b"OST/01.flac")
        self.assertEqual({f.name for f in self.media.rglob("*") if f.is_file()}, {"Show [01].mkv", "Show [01].JPN.flac"})

    def test_missing_drive_and_literal_brackets(self):
        self.fixture_files()
        without_drive = str(self.source)[1:].replace("\\[", "\\\\[")
        scan = self.call("inspect_release", source=without_drive, category="日漫")
        self.assertEqual(Path(scan["source"]), self.source)
        self.assertEqual((scan["version_count"], scan["file_count"]), (1, 22))
        self.assertEqual(scan["files"][0]["version_id"], "v1")
        plan = self.call("preview_archive", work_key=self.key, scan_id=scan["scan_id"],
                         source_policy="preview", press_groups=["-"])
        self.assertTrue(plan["files"][0]["reason"])
        self.assertEqual(plan["versions"][0]["size_bytes"], scan["total_bytes"])
        self.assertFalse(any(self.media.iterdir()))

    def test_multiple_versions_and_same_volume_move(self):
        for prefix in ("BDRip", "WEB-DL"):
            folder = self.source / f"[Example][{prefix}][1080P]"
            folder.mkdir()
            (folder / "[Example][01].mkv").write_bytes(prefix.encode())
        scan = self.scan()
        self.assertEqual(len(scan["versions"]), 2, scan)
        options = dict(work_key=self.key, scan_id=scan["scan_id"], press_groups=["A", "-"],
                       press_formats=["BDRip", "WEB-DL"], continuation_titles=["-", "补充"])
        dry = self.call("preview_archive", source_policy="preview", **options)
        self.assertEqual(dry["new_entries"], ["主收集 BDRip/A", "补充收集「补充」 WEB-DL/无组"])
        self.assertIn("用户确认", dry["confirmation_instructions"])
        self.assertTrue(all(label in dry["summary"] for label in dry["new_entries"]))
        self.assertTrue(self.client.tool("apply_archive", plan_id=dry["plan_id"], summary=dry["summary"])["isError"])
        plan = self.call("preview_archive", source_policy="cleanup", **options)
        result = self.apply(plan)
        self.assertEqual(result["media"]["state"], "moved")
        self.assertFalse(self.source.exists())
        self.assertEqual(self.apply(result["shortcuts"])["created"], 2)
        self.assertEqual(self.call("find_work", query=self.key)["resource_total"], 2)

    def test_stale_scan_and_unrelated_destination(self):
        self.fixture_files()
        options = dict(work_key=self.key, scan_id=self.scan()["scan_id"], source_policy="keep", press_groups=["-"])
        self.assertTrue(self.client.tool("preview_archive", target_root=str(self.links), **options)["isError"])
        plan = self.call("preview_archive", **options)
        (self.source / "extra.mkv").write_bytes(b"changed")
        self.assertTrue(self.client.tool("apply_archive", plan_id=plan["plan_id"], summary=plan["summary"])["isError"])
        self.assertFalse(any(self.media.iterdir()))
        self.assertEqual(self.call("find_work", query=self.key)["resource_total"], 0)

    def test_cross_volume_verify_links_and_revoke_old_cleanup(self):
        project = server.APPLICATION.parents[1]
        if project.stat().st_dev == self.media.stat().st_dev:
            self.skipTest("Requires separate temporary and project volumes")
        other = Path(self.enterContext(tempfile.TemporaryDirectory(dir=project)))
        self.source = other / self.source.name
        self.source.mkdir()
        self.fixture_files()
        options = dict(work_key=self.key, scan_id=self.scan()["scan_id"], press_groups=["-"])
        plan = self.call("preview_archive", source_policy="cleanup", **options)
        saved = self.apply(plan)
        self.assertEqual(saved["media"]["state"], "published")
        self.assertNotIn("cleanup", saved)
        completed = self.apply(saved["shortcuts"])
        self.assertEqual(completed["status"], "verified")
        cleanup = completed["cleanup"]
        self.assertEqual(len(list(self.source.iterdir())), 22)
        resumed = self.call("preview_archive", source_policy="cleanup", **options)
        self.assertTrue(resumed["resuming"])
        self.assertTrue(self.client.tool("cleanup_source", plan_id=cleanup["plan_id"], summary=cleanup["summary"])["isError"])
        next_result = self.apply(resumed)
        cleanup = next_result["shortcuts"]["cleanup"]
        link, = self.links.rglob("*.lnk")
        link_bytes = link.read_bytes()
        link.unlink()
        self.assertTrue(self.client.tool("cleanup_source", plan_id=cleanup["plan_id"], summary=cleanup["summary"])["isError"])
        self.assertEqual(len(list(self.source.iterdir())), 22)
        link.write_bytes(link_bytes)
        self.assertEqual(self.apply(cleanup)["removed"], 22)
        self.assertFalse(self.source.exists())
        self.assertEqual(self.call("find_work", query=self.key)["resource_total"], 1)

    def test_directory_appearing_after_preview_stops_registration(self):
        self.fixture_files()
        plan = self.call("preview_archive", work_key=self.key, scan_id=self.scan()["scan_id"],
                         source_policy="cleanup", press_groups=["A"])
        Path(plan["work_path"]).mkdir()
        result = self.client.tool("apply_archive", plan_id=plan["plan_id"], summary=plan["summary"])
        self.assertTrue(result["isError"])
        self.assertEqual(len(list(self.source.iterdir())), 22)


if __name__ == "__main__":
    unittest.main()
