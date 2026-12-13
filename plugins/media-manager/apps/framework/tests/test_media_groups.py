from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from work_catalog_yaml import media_groups as groups


class MediaGroupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "db" / "groups.yaml"
        self.path.parent.mkdir()
        self.data = {
            "version": 1,
            "release_groups": [{"code": "RN", "kind": "release", "names": ["Rain-Raws"],
                                "aliases": ["Raindrop"], "extension": {"id": 12}}],
            "translation_groups": [{"code": "CL", "kind": "translation", "names": ["积云字幕组"]}],
            "combinations": [{"code": "RC", "kind": "combination", "members": ["RN", "CL"],
                              "release_groups": ["RN"], "translation_groups": ["CL"]}],
            "catalog_only_groups": [{"code": "Y", "kind": "catalog-only"}],
            "press_group_codes": ["CL", "RC", "RN", "Y"],
            "extension": "keep",
        }
        self.write()

    def write(self):
        self.path.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")

    def resolve(self, value):
        return groups.resolve_press_group(value, self.path)

    def preview(self, name="New-Raws", code="NEW", **options):
        return groups.preview_add_media_group(name, code, path=self.path, **options)

    def apply(self, plan):
        return groups.apply_add_media_group(plan, summary=plan["summary"], path=self.path)

    def test_empty_workspace_config_has_no_group_options_and_does_not_create_a_registry(self):
        path = self.root / "new/groups.yaml"
        with patch.object(groups, "default_media_group_note_path", return_value=self.root / "missing.h"):
            payload = groups.media_group_registry_api_payload(path, allow_uninitialized=True)
            self.assertEqual(payload["options"], [])
            self.assertFalse(path.parent.exists())
            with self.assertRaisesRegex(ValueError, "登记"):
                groups.resolve_press_group("NEW", path)
            path.parent.mkdir()
            path.write_text("version: 999", encoding="utf-8")
            with self.assertRaises(ValueError):
                groups.media_group_registry_api_payload(path, allow_uninitialized=True)

    def test_exact_normalized_labels_and_joint_members(self):
        for label in ("RN", " ｒｎ ", "Rain-RAWs", "Ｒａｉｎｄｒｏｐ"):
            self.assertEqual(self.resolve(label), "RN")
        for label in ("rc", "积云字幕组 ＋ Rain-Raws", "rn&cl", "Cl × Raindrop"):
            self.assertEqual(self.resolve(label), "RC")
        self.assertEqual(self.resolve("积云字幕组"), "CL")
        for label in (None, "", "-", "----", " －－ "):
            self.assertEqual(self.resolve(label), "")
        for label in ("Y", "RN+RN", "RN+RC", "CL+unknown", "RAIN", 123):
            with self.subTest(label=label), self.assertRaises(ValueError):
                self.resolve(label)
        self.assertFalse(groups.media_group_code_known("Y", self.path))
        self.assertIn("Y", groups.load_media_group_registry(self.path)["press_group_codes"])

    def test_ambiguous_legacy_alias_is_readable_but_not_selectable(self):
        self.data["translation_groups"][0]["aliases"] = ["Ｒａｉｎｄｒｏｐ"]
        self.write()
        self.assertEqual(self.resolve("RN"), "RN")
        with self.assertRaisesRegex(ValueError, "歧义"):
            self.resolve("raindrop")
        self.apply(self.preview())
        with self.assertRaisesRegex(ValueError, "歧义"):
            self.resolve("RAINDROP")

    def test_collisions_across_all_kinds_and_aliases(self):
        previous = self.path.read_bytes()
        for label in ("RN", "ＣＬ", "Rc", "Rain-RAWs", "raindrop", "积云字幕组", "Y", "CL + RN"):
            with self.subTest(label=label):
                for call in (lambda: self.preview(name=label), lambda: self.preview(aliases=[label])):
                    with self.assertRaises(ValueError):
                        call()
        for code in ("ｒｎ", "raindrop", "y", "CL", "RC", "", "-", "A-B", "A B", "例", "ß", "A"*17, 5):
            with self.subTest(code=code), self.assertRaises(ValueError):
                self.preview(code=code)
        for options in ({"name": "-"}, {"aliases": ["nEW"]}, {"aliases": ["a", "Ａ"]},
                        {"aliases": ["bad\nline"]}, {"kind": "catalog-only"}, {"members": ["CL", "RN"]}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.preview(**options)
        self.assertEqual(self.path.read_bytes(), previous)
        self.assertEqual(self.apply(self.preview("Rain-Raws", "rn"))["status"], "existing")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_preview_apply_preserves_data_and_requires_exact_confirmation(self):
        previous = self.path.read_bytes()
        plan = self.preview(code="ｎｅｗ", aliases=["新组"])
        self.assertEqual((plan["status"], plan["code"]), ("ready", "NEW"))
        self.assertIn("新组", plan["summary"])
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        with self.assertRaises(ValueError):
            groups.apply_add_media_group(plan, summary=plan["summary"]+"!", path=self.path)
        with self.assertRaises(ValueError):
            self.apply({**plan, "aliases": ["different"]})
        self.assertEqual(self.path.read_bytes(), previous)
        self.assertEqual(self.apply(plan)["status"], "applied")
        saved = groups.load_media_group_registry(self.path)
        self.assertEqual(saved["extension"], "keep")
        self.assertEqual(saved["release_groups"][0], self.data["release_groups"][0])
        self.assertEqual(saved["statistics"]["press_group_code_count"], 5)
        self.assertEqual(saved["statistics"]["release_group_count"], 2)
        self.assertEqual(self.resolve("新组"), "NEW")
        self.assertEqual(self.resolve("new-raws"), "NEW")
        backup, = (self.root / "history").glob("groups__saved-*.yaml")
        self.assertEqual(backup.read_bytes(), previous)
        with self.assertRaises(ValueError):
            self.apply(plan)

    def test_confirm_catalog_placeholder_keeps_code_count_history_and_other_rows(self):
        self.data["catalog_only_groups"][0].update(names=[], aliases=[], source="catalog", extension={"id": 8})
        self.data["statistics"] = {"observed_catalog_code_count": 9}
        for kind in ("release", "translation"):
            with self.subTest(kind=kind):
                self.write()
                previous = self.path.read_bytes()
                plan = self.preview("Y", "Y", kind=kind, confirm_catalog=True)
                self.assertEqual(plan["status"], "ready")
                self.assertIn("确认历史简称 Y", plan["summary"])
                with self.assertRaises(ValueError):
                    groups.apply_add_media_group(plan, summary="新增", path=self.path)
                with self.assertRaises(ValueError):
                    self.apply(dict(plan, confirm_catalog=False))
                self.assertEqual(self.path.read_bytes(), previous)
                self.assertEqual(self.apply(plan)["status"], "applied")
                saved = groups.load_media_group_registry(self.path)
                self.assertEqual(saved["catalog_only_groups"], [])
                self.assertEqual(saved["press_group_codes"], self.data["press_group_codes"])
                self.assertEqual(saved["statistics"]["press_group_code_count"], 4)
                self.assertEqual(saved["statistics"]["catalog_only_group_count"], 0)
                self.assertEqual(saved["statistics"][kind + "_group_count"], 2)
                self.assertEqual(saved["statistics"]["observed_catalog_code_count"], 9)
                row = saved[kind + "_groups"].pop()
                self.assertEqual((row["code"], row["names"], row["source"], row["extension"]), ("Y", ["Y"], "catalog", {"id": 8}))
                for section in ("release_groups", "translation_groups", "combinations"):
                    self.assertEqual(saved[section], self.data[section])
                self.assertEqual(self.resolve("Y"), "Y")
                self.assertEqual(self.preview("Y", "Y", kind=kind)["status"], "existing")
                with self.assertRaises(ValueError):
                    self.apply(plan)

    def test_catalog_confirmation_rejects_renames_nonplaceholders_and_conflicts(self):
        with self.assertRaises(ValueError):
            self.preview("Y", "Y")
        for options in ({"name": "Other"}, {"name": "RN", "code": "RN"}, {"name": "NEW", "code": "NEW"},
                        {"aliases": ["Else"]}, {"members": ["RN", "CL"]}, {"kind": "combination"},
                        {"confirm_catalog": 1}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.preview(**{"name": "Y", "code": "Y", "confirm_catalog": True, **options})
        plan = self.preview("Y", "Y", confirm_catalog=True)
        for field in ("names", "aliases"):
            self.data["catalog_only_groups"][0][field] = ["Other"]
            self.write()
            with self.assertRaises(ValueError):
                self.apply(plan)
            del self.data["catalog_only_groups"][0][field]
        self.data["translation_groups"][0]["aliases"] = ["ｙ"]
        self.write()
        with self.assertRaisesRegex(ValueError, "占用"):
            self.preview("Y", "Y", confirm_catalog=True)

    def test_new_joint_group_requires_unique_confirmed_atomic_members(self):
        for members in (["RN", "CL"], ["CL", "Rain-Raws"], ["RN", "Raindrop"], ["CL"],
                        ["CL", "Y"], ["CL", "RC"], ["RN", "Unknown"]):
            with self.subTest(members=members), self.assertRaises(ValueError):
                self.preview(kind="combination", members=members)
        self.apply(self.preview("Cloud 2", "CB", kind="translation"))
        plan = self.preview("Rain-Raws + Cloud 2", "RCB", kind="combination", members=["cloud 2", "raindrop"])
        self.apply(plan)
        self.assertEqual(self.resolve("RN＋CB"), "RCB")
        combo = groups.load_media_group_registry(self.path)["combinations"][-1]
        self.assertEqual(combo["release_groups"], ["RN"])
        self.assertEqual(combo["translation_groups"], ["CB"])
        self.assertEqual(combo["classifier_family"], "RN")

    def test_absent_table_created_only_on_confirmation(self):
        self.path = self.root / "fresh" / "db" / "groups.yaml"
        plan = self.preview()
        self.assertIn("初始化", plan["summary"])
        self.assertFalse(self.path.parent.exists())
        self.apply(plan)
        self.assertEqual(self.resolve("New-Raws"), "NEW")

    def test_parallel_edits_and_manual_changes_cannot_overwrite_original(self):
        plans = [self.preview(), self.preview("Blue", "BL")]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(self.apply, plan) for plan in plans]
        self.assertEqual(sum(result.exception() is None for result in results), 1)
        self.assertTrue(any(isinstance(result.exception(), ValueError) for result in results))
        later = self.preview("Later", "LT")
        self.data["extension"] = "external update"
        self.write()
        external = self.path.read_bytes()
        with self.assertRaises(ValueError):
            self.apply(later)
        self.assertEqual(self.path.read_bytes(), external)

    def test_legacy_import_cannot_erase_new_group(self):
        note = self.root / "Note.h"
        note.write_text("//BD组代号\n//VCB - Example\n", encoding="utf-8")
        self.path = self.root / "import" / "db" / "groups.yaml"
        options = dict(note_path=note, path=self.path, catalog_root=self.root / "empty")
        groups.save_media_group_registry(**options)
        self.apply(self.preview())
        after = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "覆盖"):
            groups.save_media_group_registry(**options)
        self.assertEqual(self.path.read_bytes(), after)


if __name__ == "__main__":
    unittest.main()
