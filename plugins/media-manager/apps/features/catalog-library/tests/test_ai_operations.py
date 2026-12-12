from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from catalog_library import service
from catalog_library.ai_operations import CatalogOperations
from work_catalog_yaml.jp_tv.browse_settings import JpTvBrowseSettings
from work_catalog_yaml.media_groups import apply_add_media_group, default_media_group_registry_path, preview_add_media_group
from work_catalog_yaml.yaml_io import dump_yaml_string, load_yaml


def existing(title, date, **extensions):
    return {"attributes": [{"type": "name", "data": title}, {"type": "country", "data": "japan"},
                           {"type": "date", "data": {"start": date, "end": ""}},
                           {"type": "collection-type", "data": {"domain": "animation", "release_type": "tv",
                            "path": "Z:/Offline/Work", "collectioned": []}}], **extensions}


class CatalogOperationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.dict(os.environ, {"MEDIA_MANAGER_WORKSPACE_ROOT": temp.name,
                                                  "NIMDA_WORKSPACE_ROOT": temp.name}))
        (self.root / "config").mkdir()
        (self.root / "data").mkdir()
        self.registry = default_media_group_registry_path()
        for name, code in (("Group A", "GA"), ("Group B", "GB")):
            plan = preview_add_media_group(name, code)
            apply_add_media_group(plan, summary=plan["summary"])
        self.db = self.root / "db"
        self.db.mkdir()
        self.source = self.db / "[JP][TVInfo][2020].yaml"
        self.raw = [existing("Original", "20200101", metadata={"aliases": ["译名"]},
                             source_refs=[{"provider": "tmdb", "external_id": "555", "scope": "season=1"}],
                             extension={"keep": True})]
        self.save_raw()
        self.settings = JpTvBrowseSettings(version=1, filesystem_root=self.db, resolved_default_readable=str(self.source),
            resolved_catalog_yaml_paths=(str(self.source),), enum_options={}, enum_labels={},
            enum_section_labels={}, app_features=())
        self.ops = self.session()
        self.proposal = {"title": "Fresh", "country": "japan", "domain": "animation", "release_type": "tv",
                         "start_date": "20200110", "aliases": ["新作"]}

    def session(self):
        return CatalogOperations(self.settings, data_root=self.root / "library")

    def save_raw(self):
        self.source.write_text(dump_yaml_string(self.raw), encoding="utf-8")

    def find(self, query):
        return self.ops.call("find_work", {"query": query})["items"][0]

    def press(self, **kwargs):
        base = {"work_key": self.find("Original")["work_key"], "press_format": "BDRip",
                "press_path": "Season/Disc", "press_group": "Group A"}
        return self.ops.call("preview_add_collection", {**base, **kwargs})

    @staticmethod
    def confirm(session, plan, operation):
        return session.call(operation, {k: plan[k] for k in ("plan_id", "summary")})

    def test_lookup_alias_and_source_offline(self):
        for q in ("译名", "555", "tmdb:555"):
            self.assertEqual(self.find(q)["title"], "Original")
        self.assertEqual(self.ops.call("find_work", {"query": "Original", "year": 2021})["total"], 0)
        self.assertEqual(self.find("Ori")["sources"][0]["scope"], "season=1")

    def test_preview_is_read_only_and_apply_uses_reviewed_plan(self):
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        plan = self.ops.call("preview_add_work", self.proposal)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})
        args = {"plan_id": plan["plan_id"], "summary": plan["summary"]}
        with self.assertRaises(ValueError):
            self.ops.call("apply_collection", args)
        with self.assertRaises(ValueError):
            self.ops.call("apply_work", {**args, "summary": "something else"})
        with self.assertRaises(ValueError):
            self.session().call("apply_work", args)
        result = self.ops.call("apply_work", args)
        self.assertEqual(result["work_key"], self.find("新作")["work_key"])
        self.assertEqual(result, self.ops.call("apply_work", args))
        self.assertEqual(self.ops.call("get_plan", {"plan_id": plan["plan_id"]})["result"], result)

    def test_ambiguous_missing_date_and_different_year(self):
        self.raw.append(existing("Undated", ""))
        self.save_raw()
        self.assertEqual(self.ops.call("preview_add_work", {**self.proposal, "title": "Undated"})["status"], "ambiguous")
        self.assertEqual(self.ops.call("preview_add_work", {**self.proposal, "title": "译名", "start_date": ""})["status"], "existing")
        self.assertEqual(self.ops.call("preview_add_work", {**self.proposal, "title": "Original", "start_date": "19990101"})["status"], "ready")

    def test_parallel_creation_keeps_one_record(self):
        sessions = [self.ops, self.session()]
        plans = [s.call("preview_add_work", self.proposal) for s in sessions]
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda pair: self.confirm(*pair, "apply_work"), zip(sessions, plans)))
        self.assertEqual({r["status"] for r in results}, {"existing", "applied"})
        self.assertEqual(len({r["work_key"] for r in results}), 1)
        self.assertEqual(self.ops.call("find_work", {"query": "新作"})["total"], 1)

    def test_press_identity_root_and_continuations_preserve_extensions(self):
        key = self.confirm(self.ops, self.press(), "apply_collection")["work_key"]
        self.assertEqual(self.press(work_key=key, press_path="Z:/OFFLINE/Work/SEASON/DISC")["status"], "existing")
        self.confirm(self.ops, self.press(press_group="Group B"), "apply_collection")
        self.confirm(self.ops, self.press(continuation_title="Extras"), "apply_collection")
        self.assertEqual(self.press(continuation_title="extras")["status"], "existing")
        item = service._records(self.settings)[0]
        self.assertEqual(item["record"]["extension"], {"keep": True})
        self.assertEqual([i["press_group"] for i in item["press"]], ["GA", "GB", "GA"])
        self.assertEqual(item["press"][-1]["continuation_title"], "Extras")
        registered = self.ops.call("find_work", {"query": key, "resource_page": 1})
        self.assertEqual(registered["resource_total"], 3)
        self.assertEqual(registered["resources"][-1], {"press_path": "Season/Disc", "press_format": "BDRip",
                         "press_group": "GA", "continuation_index": 0, "continuation_title": "Extras",
                         "segment": "continuation"})
        self.assertFalse(self.ops.call("find_work", {"query": key, "resource_page": 2})["resources"])
        with self.assertRaises(ValueError):
            self.ops.call("find_work", {"query": "Original", "resource_page": 1})
        with self.assertRaises(ValueError):
            self.press(press_path="Z:/Other/File")
        with self.assertRaises(ValueError):
            self.press(work_path="Z:/Unrelated")

    def test_offline_path_uses_confirmed_code_and_keeps_legacy_labels_unchanged(self):
        self.raw[0]["attributes"][-1]["data"]["collectioned"] = [
            {"press_group": "Group A", "press_format": "BDRip", "press_path": "Old Name"},
            {"press_group": "Unregistered", "press_format": "BDRip", "press_path": "Legacy"},
        ]
        self.save_raw()
        self.assertEqual(self.press(press_path="Old Name", press_group="ｇａ")["status"], "existing")
        with self.assertRaisesRegex(ValueError, "未登记"):
            self.press(press_group="Unregistered")
        plan = self.press(press_group="Ｇｒｏｕｐ　Ｂ", press_path="Z:/Offline/Work/[Group B]/Raw Title")
        self.assertEqual(plan["changes"]["press_group"], "GB")
        self.assertEqual(plan["changes"]["press_path"], "[Group B]/Raw Title")
        self.confirm(self.ops, plan, "apply_collection")
        saved = service._records(self.settings)[0]
        self.assertEqual(saved["path"], "Z:/Offline/Work")
        self.assertEqual([r["press_group"] for r in saved["press"]], ["Group A", "Unregistered", "GB"])
        self.assertEqual(saved["press"][-1]["press_path"], "[Group B]/Raw Title")

    def test_change_to_original_group_name_between_preview_and_commit_stops_save(self):
        plan = self.press()
        raw = load_yaml(self.registry)
        a, b = raw["release_groups"]
        a["names"], b["names"] = b["names"], a["names"]
        self.registry.write_text(dump_yaml_string(raw), encoding="utf-8")
        before = self.source.read_bytes()
        with self.assertRaisesRegex(ValueError, "重新预览"):
            self.confirm(self.ops, plan, "apply_collection")
        self.assertEqual(self.source.read_bytes(), before)

    def test_explicit_no_group_and_known_combination(self):
        plan = preview_add_media_group("Joint", "AB", kind="combination", members=["GA", "GB"])
        apply_add_media_group(plan, summary=plan["summary"])
        self.assertEqual(self.press(press_group="GB + Group A")["changes"]["press_group"], "AB")
        self.assertEqual(self.press(press_group="-")["changes"]["press_group"], "")

    def test_legacy_reference_cannot_retarget_or_overwrite_later_edit(self):
        plan = self.press()
        key = self.find("Original")["work_key"]
        self.raw[0]["extension"]["changed"] = True
        self.save_raw()
        with self.assertRaises(ValueError):
            self.press(work_key=key)
        with self.assertRaises(ValueError):
            self.confirm(self.ops, plan, "apply_collection")
        self.assertFalse(service._records(self.settings)[0]["press"])

    def test_fuzzy_punctuation_and_workspace_enum_validation(self):
        self.raw = [existing("Other: Work", "20200110")]
        self.save_raw()
        self.assertEqual(self.find("Other Work")["title"], "Other: Work")
        self.assertEqual(self.ops.call("preview_add_work", {**self.proposal, "title": "Other Work"})["status"], "ambiguous")
        settings = replace(self.settings, enum_options={"domain": ("television",), "release_type": ("tv",)})
        with self.assertRaisesRegex(ValueError, "television"):
            CatalogOperations(settings).call("preview_add_work", self.proposal)

    def test_name_lookup_handles_legacy_non_list_continuations(self):
        self.raw[0]["attributes"][-1]["data"]["continuations"] = "legacy"
        self.save_raw()
        self.assertEqual(self.find("Original")["continuations"], [])
        with self.assertRaisesRegex(ValueError, "补充收集"):
            self.press(continuation_title="Extras")


if __name__ == "__main__":
    unittest.main()
