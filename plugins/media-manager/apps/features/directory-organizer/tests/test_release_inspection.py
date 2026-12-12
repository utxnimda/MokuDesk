from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from directory_organizer import release_inspection
from directory_organizer.completion import CompletionStore
from directory_organizer.intake_layout import ReleaseScan
from directory_organizer.release_inspection import inspect_release, plan_version
from directory_organizer.snapshots import snapshot
from directory_organizer.strategies import GenericOrganizer
from work_catalog_yaml.media_groups import media_group_registry_api_payload


class ReleaseInspectionTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.history = self.root / "history"
        self.history.mkdir()
        self.registry = self.root / "groups.yaml"
        groups = [{"code": "AH", "kind": "release", "names": ["青空工房"], "aliases": ["Aozora"]},
                  {"code": "BH", "kind": "release", "names": ["白云工房"]}]
        groups.extend({"code": f"G{number}", "kind": "release"} for number in range(10))
        registry = {
            "version": 1, "release_groups": groups, "catalog_only_groups": [],
            "translation_groups": [{"code": "LX", "kind": "translation", "names": ["流星字幕组"]}],
            "combinations": [{"code": "AHLX", "kind": "combination", "members": ["AH", "LX"],
                              "release_groups": ["AH"], "translation_groups": ["LX"]}],
            "press_group_codes": [row["code"] for row in groups] + ["LX", "AHLX"],
        }
        self.registry.write_text(json.dumps(registry, ensure_ascii=False), encoding="utf-8")
        self.enterContext(patch.object(release_inspection, "media_group_registry_api_payload",
                                       lambda: media_group_registry_api_payload(self.registry)))
        self.enterContext(patch.object(release_inspection, "feature_data_root", return_value=self.root))

    def release(self, name, files):
        self.source = self.root / name
        for file in files:
            path = self.source / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"test")
        self.facts = snapshot(self.source)
        return inspect_release(self.source, self.facts)

    def layout(self, version, group="", targets=None):
        return plan_version(self.source, self.facts, version, title="星空", press_format="BDRip",
                            press_group=group, targets=targets or {})

    def scan(self, **options):
        args = dict(source=str(self.source), category="日漫", **options)
        return ReleaseScan.read(args, CompletionStore(self.root / "completed.json"))

    def test_standalone_album_never_produces_an_edition(self):
        self.release("独立原声", ["Album.flac", "Album.cue", "BK/01.jpg"])
        with self.assertRaisesRegex(ValueError, "soundtrack"):
            self.scan()
        with self.assertRaisesRegex(ValueError, "cd_press_path"):
            self.scan(content="soundtrack", assignments=["1=v1"])
        album = self.scan(content="soundtrack")
        info = album.describe(1)
        self.assertEqual(info["versions"], [])
        self.assertEqual([f["source"] for f in info["files"]], ["Album.cue", "Album.flac", "BK/01.jpg"])
        with self.assertRaisesRegex(ValueError, "cd_press_path"):
            album.layout({"press_groups": ["-"], "press_formats": ["OST"], "continuation_titles": ["Album"]}, "星空")
        self.assertEqual(snapshot(self.source), self.facts)

    def test_video_selection_cannot_reclassify_music_but_keeps_companions(self):
        self.release("星空_BDRip", ["01.mkv", "01.mka", "CD/01.flac", "OST/front.jpg", "Music/01.cue"])
        scan = self.scan()
        for index in ("3", "4", "5"):
            with self.subTest(index=index), self.assertRaisesRegex(ValueError, "file_ranges"):
                scan.select(["1-2", index]).layout({"press_groups": ["-"], "file_targets": ["3=Extra/01.bin"]}, "星空")
        videos = scan.select(["1-2"])
        with self.assertRaisesRegex(ValueError, "暂存"):
            videos.layout({"press_groups": ["-"], "press_formats": ["ＯｓＴ"]}, "星空")
        rows, targets, _ = videos.layout({"press_groups": ["-"]}, "星空")
        self.assertEqual(rows[0]["file_count"], 2)
        self.assertEqual(Path(targets["01.mkv"]).parent, Path(targets["01.mka"]).parent)
        self.assertEqual(snapshot(self.source), self.facts)

    def test_frame_rate_comment_and_special_features(self):
        files = [f"[Starlight][{ep:02d}][BDRIP][1440x1080][H264(ED30fps+Yokoku60fps)_FLAC].mkv"
                 for ep in range(1, 13)]
        files.extend(f"[Starlight][{label}][BDRIP][1920x1080][H264_FLAC].mkv"
                     for label in ["Advice", "Logo", "Producer Logo"])
        files.extend(f"[Starlight][Vol.01][SP{n:02d}][{label}][BDRIP][1440x1080].mkv"
                     for n, label in enumerate(["NCOP Ver.1", "NCOP Ver.2", "NCOP Ver.3", "NCOP Ver.4", "NCED"], 1))
        files.extend(["[Starlight][Vol.01][Menu][PNG].png", "[Starlight][Vol.02][Menu][PNG].png"])
        release = self.release("[2004][Starlight][BDRIP][1080P][1-12Fin+SP]", files)
        self.assertEqual((release["title"], release["year"]), ("Starlight", 2004))
        version, = release["versions"]
        self.assertEqual((version["press_format"], version["resolution"], version["press_group"]),
                         ("BDRip", "1080p", ""))
        self.assertEqual(version["episode_count"], 12)
        layout = self.layout(version)
        self.assertEqual(layout["issues"], [])
        self.assertEqual(Counter(row["category"] for row in layout["files"]),
                         {"Disc": 12, "OP+ED": 5, "Menu": 2, "Others": 3})
        self.assertEqual(len({row["target_rel"] for row in layout["files"]}), 22)
        self.assertEqual(snapshot(self.source), self.facts)

    def test_episode_titles_and_explicit_credits(self):
        organizer = GenericOrganizer()
        for name in ["[Advice][01].mkv", "Anime [01] (OP23.976fps).ass", "Anime [01] [ED30fps].mkv"]:
            self.assertEqual(organizer.classify_file(name).category, "Disc", name)
        for name in ["Anime OP02.mkv", "ED30.mkv", "[NCED][ED30fps].mkv"]:
            self.assertEqual(organizer.classify_file(name).category, "OP+ED", name)

    def test_registry_roles_search_pagination_and_explicit_group_override(self):
        release = self.release("[Aozora+流星字幕组] 星空 [BDRip]", ["[AH] 星空 [01].mkv"])
        version, = release["versions"]
        self.assertEqual(version["press_group"], "AHLX")
        self.assertEqual(version["translation_groups"], ["LX"])
        self.assertEqual(len(release["groups"]), 10)
        page = inspect_release(self.source, self.facts, page=2)
        self.assertEqual(len(page["groups"]), page["group_total"] - 10)
        for term in ("青空", "AOZORA", "AH"):
            rows = inspect_release(self.source, self.facts, group_query=term)["groups"]
            self.assertEqual({row["code"] for row in rows}, {"AH", "AHLX"})
        self.assertEqual(self.layout(version, "BH")["release_name"], "星空_BDRip")
        self.assertEqual(self.layout(version, "BH")["press_group"], "BH")
        self.assertEqual(self.layout(version, "")["release_name"], "星空_BDRip")

    def test_subtitle_credits_are_separate_and_conflicts_require_selection(self):
        subtitle = self.release("作品 [BDRip]", ["01.mkv", "Subs/[流星字幕组][01].ass"])
        version, = subtitle["versions"]
        self.assertEqual(version["translation_groups"], ["LX"])
        self.assertEqual(version["press_group"], "")
        conflict = self.release("[AH][作品][BDRip]", ["[BH][01].mkv"])
        version, = conflict["versions"]
        self.assertEqual(version["group_candidates"], ["AH", "BH"])
        self.assertEqual(version["press_group"], "")

    def test_directory_releases_strip_only_their_own_wrappers(self):
        files = ["作品_BDRip(AH)/01.mkv", "作品_BDRip(AH)/Music/disc.flac",
                 "作品_WEB-DL(BH)/01.mkv", "作品_WEB-DL(BH)/Menu01.mkv"]
        release = self.release("作品", files)
        first, second = release["versions"]
        self.assertEqual((first["press_group"], second["press_group"]), ("AH", "BH"))
        self.assertEqual((first["press_format"], second["press_format"]), ("BDRip", "WEB-DL"))
        layout = self.layout(first, "AH", {files[0]: "Manual/01.mkv"})
        self.assertEqual({row["source_rel"]: row["target_rel"] for row in layout["files"]},
                         {files[0]: "Manual/01.mkv", files[1]: "星空_BDRip_Music/disc.flac"})

    def test_flat_versions_block_shared_files_until_assigned(self):
        files = [f"[星空][{episode:02d}][{resolution}].mkv" for episode in (1, 2)
                 for resolution in ("720p", "1080p")]
        release = self.release("星空_BDRip", [*files, "菜单.png"])
        self.assertEqual({v["resolution"] for v in release["versions"]}, {"720p", "1080p"})
        self.assertTrue(release["issues"][0]["blocking"])
        self.assertEqual(release["unassigned"], ["菜单.png"])
        assigned = inspect_release(self.source, self.facts, assignments={"菜单.png": "v2"})
        self.assertFalse(assigned["issues"])
        self.assertIn("菜单.png", assigned["versions"][1]["_files"])
        self.assertEqual(sum(row["file_count"] for row in assigned["versions"]), 5)
        for invalid in [{"../outside.mkv": "v1"}, {"菜单.png": "v3"}]:
            with self.assertRaises(ValueError):
                inspect_release(self.source, self.facts, assignments=invalid)

    def test_flat_movie_encodes_keep_individual_formats_over_parent_hint(self):
        release = self.release("星空_BDRip", ["[星空][1920x1080][BDRip].mkv", "[星空][1920x1080][WEB-DL].mkv"])
        self.assertIsNone(release["year"])
        self.assertEqual({version["press_format"] for version in release["versions"]}, {"BDRip", "WEB-DL"})

    def test_history_counts_packages_and_yields_to_manual_target(self):
        version, = self.release("星空_BDRip", ["01.mkv", "Library/01.flac"])["versions"]
        def receipt(index, completed):
            rows = [{"event": "start", "source": str(self.root / f"Previous{index}")}]
            for item in (1, 2):
                rows.append({"event": "verified", "name": f"Library/{item}.flac",
                             "target": f"Example_BDRip(AH)/Example_BDRip_CD/{item}.flac"})
            if completed:
                rows.append({"event": "complete"})
            text = "".join(json.dumps(dict(row, version=1)) + "\n" for row in rows)
            (self.history / f"transfer-{index}.jsonl").write_text(text, encoding="utf-8")

        def category(group):
            return self.layout(version, group)["files"][1]["category"]

        receipt(1, True)
        receipt(2, False)
        self.assertEqual(category("AH"), "Others")
        receipt(2, True)
        self.assertEqual(category("AH"), "CD")
        self.assertEqual(category("BH"), "Others")
        target = self.layout(version, "AH", {"Library/01.flac": "Override/01.flac"})
        self.assertEqual(target["files"][1]["target_rel"], "Override/01.flac")

    def test_move_history_supports_single_release_and_work_root_receipts(self):
        version, = self.release("星空_BDRip", ["01.mkv", "Library/01.flac"])["versions"]
        for index, target in enumerate(("Work/Work_BDRip(AH)", "Work")):
            source = f"Previous{index}"
            rows = [{"event": "execution-start", "source": source},
                    {"event": "move-complete", "source": source, "target": target,
                     "file": {"source": f"{source}/Library/01.flac",
                              "target": "Work/Work_BDRip(AH)/Work_BDRip_CD/01.flac"}},
                    {"event": "execution-complete"}]
            text = "".join(json.dumps(dict(row, version=1)) + "\n" for row in rows)
            (self.history / f"move-{index}.jsonl").write_text(text, encoding="utf-8")
        self.assertEqual(self.layout(version, "AH")["files"][1]["category"], "CD")

    def test_group_history_prefers_recorded_codes_for_plain_names_and_wrapped_editions(self):
        version, = self.release("星空_BDRip", ["01.mkv", "Library/01.flac"])["versions"]
        for index in (1, 2):
            source = f"Package{index}"
            groups = {"Example_BDRip": "AH", "Example_BDRip(BH)": ""}
            samples = []
            for release in groups:
                if index == 1:
                    samples.append({"event": "verified", "name": "Library/01.flac",
                                    "target": f"{release}/Example_BDRip_CD/01.flac"})
                else:
                    samples.append({"event": "move-complete", "source": source, "target": "Work",
                                    "file": {"source": f"{source}/[BDRip]/Library/01.flac",
                                             "target": f"Work/{release}/Example_BDRip_CD/01.flac"}})
            rows = [{"event": "start" if index == 1 else "execution-start", "source": source, "release_groups": groups},
                    *samples, {"event": "complete" if index == 1 else "execution-complete"}]
            text = "".join(json.dumps(dict(row, version=1)) + "\n" for row in rows)
            (self.history / f"archive-{index}.jsonl").write_text(text, encoding="utf-8")
        self.assertEqual(self.layout(version, "AH")["files"][1]["category"], "CD")
        self.assertEqual(self.layout(version, "BH")["files"][1]["category"], "Others")


if __name__ == "__main__":
    unittest.main()
