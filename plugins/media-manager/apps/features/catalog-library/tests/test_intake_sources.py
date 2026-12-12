"""Work intake uses the existing signed provider snapshots, with no live network."""
from copy import deepcopy
from hashlib import sha256
import unittest
from unittest.mock import patch

from catalog_library import providers, service, tmdb_source, wikipedia_source
from catalog_library.ai_operations import _key
from catalog_library.intake_sources import SourceSession
from work_catalog_yaml.yaml_io import dump_yaml_string
import test_catalog_library_external_providers as external


class SourceIntakeTests(unittest.TestCase):
    def setUp(self):
        external.ExternalProviderPipelineTests.setUp(self)
        self.session = SourceSession(self.settings, source_root=self.sources, data_root=self.root / "catalog",
                                     people_root=self.root / "people", assets_root=self.root / "assets")
        self.subject.pop("images")
        self.enterContext(patch.object(providers.assets, "acquire_cover", side_effect=ValueError("fixture")))
        self.enterContext(patch.object(tmdb_source, "acquire_cover", side_effect=ValueError("fixture")))

    def work(self):
        return service._records(self.settings)[0]

    def preview(self, provider="bangumi", **updates):
        subject_id = {"tmdb": 50, "wikipedia": 82, "bangumi": 12}[provider]
        args = dict(provider=provider, subject_id=subject_id, work_key=_key(self.work()))
        with patch.object(providers, "_request_json", side_effect=deepcopy([self.subject, self.page])), \
             patch.object(tmdb_source, "fetch_snapshot", return_value=deepcopy(self.tmdb)), \
             patch.object(wikipedia_source, "fetch_snapshot", return_value=deepcopy(self.wiki)):
            return self.session.call("lookup_source", {**args, **updates})

    def confirm(self, plan):
        return self.session.call("apply_source", {key: plan[key] for key in ("plan_id", "summary")})

    def test_animation_search_sends_only_the_title(self):
        args = {"query": "片名", "provider": "bangumi"}
        with patch.object(providers, "_request_json", return_value={"data": [self.subject]}) as fetch:
            result = self.session.call("lookup_source", args)
            self.assertEqual(fetch.call_args.kwargs["payload"]["filter"]["type"], [2])
            self.assertEqual(result["results"][0]["name_cn"], "中文名称")
            for path in ("Q:/private/folder", "Title from Q:/private/folder", r"标题 \\server\private"):
                with self.assertRaises(ValueError):
                    self.session.call("lookup_source", {**args, "query": path})
            self.assertEqual(fetch.call_count, 1)

    def test_signed_preview_and_offline_apply_preserve_manual_fields(self):
        before = self.file.read_bytes()
        plan = self.preview(episode_start=1, episode_end=1)
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(plan["scope"], "episodes:1-1")
        self.assertEqual(plan["new_entries"], ["来源关联"])
        self.assertNotIn("preview_token", plan)
        self.assertNotIn("metadata.episodes", plan["selected_fields"])
        self.assertNotIn("metadata.summary", plan["selected_fields"])
        with self.assertRaises(ValueError):
            self.confirm({**plan, "summary": "replaced"})
        with self.assertRaises(ValueError):
            SourceSession(self.settings).call("get_plan", {"plan_id": plan["plan_id"]})
        with patch.object(providers, "_request_json", side_effect=AssertionError("offline")):
            saved = self.confirm(plan)
            self.assertEqual(saved, self.confirm(plan))
        work = self.work()
        self.assertEqual(saved["work_key"], _key(work))
        self.assertNotEqual(saved["work_key"], plan["work_key"])
        self.assertEqual(work["record"]["metadata"]["summary"], "My description")
        self.assertEqual(work["record"]["source_refs"][0]["external_id"], "12")
        self.assertEqual(self.session.call("get_plan", {"plan_id": plan["plan_id"]})["result"], saved)
        self.assertEqual(self.session.call("get_plan", {"plan_id": plan["plan_id"]})["new_entries"], [])
        self.assertEqual(self.preview(episode_start=1, episode_end=1)["new_entries"], [])

    def test_snapshot_tamper_stops_import(self):
        plan = self.preview()
        next(self.sources.glob("*.json")).write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "校验失败"):
            self.confirm(plan)

    def test_local_edit_stops_import(self):
        plan = self.preview()
        self.file.write_text(dump_yaml_string([self.record]), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.confirm(plan)

    def test_other_work_binding_added_after_preview_blocks_import(self):
        plan = self.preview()
        other = deepcopy(self.record)
        other["attributes"][0]["data"] = "Other work"
        other["source_refs"] = [{"provider": "bangumi", "external_id": "12", "scope": ""}]
        (self.db / "[JP][TVInfo][2021].yaml").write_text(dump_yaml_string([other]), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Other work"):
            self.confirm(plan)

    def test_signed_people_preview_does_not_implicitly_import_people(self):
        self.people_preview_patch.stop()
        with patch.object(providers, "_request_json", side_effect=deepcopy([self.subject, self.page, [], []])):
            plan = self.session.call("lookup_source", {"work_key": _key(self.work()), "provider": "bangumi",
                                                       "subject_id": 12, "fields": ["name"]})
        self.assertTrue(self.session.plans[plan["plan_id"]].people_previewed)
        self.assertEqual(plan["automatic_aliases"]["count"], 0)
        saved = self.confirm(plan)
        self.assertFalse(saved["people_updated"])
        self.assertTrue(saved["shortcut_review_recommended"])
        self.assertEqual(self.work()["name"], "Source title")

    def test_manual_clear_and_disabled_source(self):
        self.record["metadata"] = {"summary": "", "field_sources": {"metadata.summary": {
            "provider": "bangumi", "imported_value_sha256": sha256(providers._json_bytes("old")).hexdigest()}}}
        self.file.write_text(dump_yaml_string([self.record]), encoding="utf-8")
        self.assertNotIn("metadata.summary", self.preview()["selected_fields"])
        self.record["source_refs"] = [{"provider": "bangumi", "external_id": "12", "scope": "", "enabled": False}]
        self.file.write_text(dump_yaml_string([self.record]), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "已停用"):
            self.preview()

    def test_custom_supplement_role_does_not_auto_select_episodes(self):
        self.record["source_policy_config"] = {"custom": True, "targets": [
            {"provider": "bangumi", "role": "supplement"}]}
        self.file.write_text(dump_yaml_string([self.record]), encoding="utf-8")
        plan = self.preview()
        self.assertEqual(plan["role"], "supplement")
        self.assertNotIn("metadata.episodes", plan["selected_fields"])
        self.confirm(plan)
        self.assertEqual(self.work()["record"]["source_refs"][0]["role"], "supplement")

    def test_season_scope_and_explicit_wiki_supplement(self):
        self.record["attributes"][1]["data"] = "korea"
        self.record["attributes"][3]["data"]["domain"] = "television"
        self.file.write_text(dump_yaml_string([self.record]), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "季编号"):
            self.preview("tmdb")
        plan = self.preview("tmdb", season_number=2, fields=["metadata.summary"])
        self.assertEqual(plan["scope"], "season:2")
        self.confirm(plan)
        self.assertEqual(self.work()["record"]["metadata"]["summary"], "TMDB 简介")
        with self.assertRaisesRegex(ValueError, "核对来源"):
            self.preview("tmdb", season_number=1)
        self.confirm(self.preview("wikipedia", fields=["air_date_end"]))
        saved = self.work()["record"]
        self.assertEqual(saved["metadata"]["summary"], "TMDB 简介")
        self.assertEqual({row["provider"] for row in saved["source_refs"]}, {"wikipedia", "tmdb"})


if __name__ == "__main__":
    unittest.main()
