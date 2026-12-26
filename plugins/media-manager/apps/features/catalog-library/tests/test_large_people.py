from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

from catalog_library import people, people_library, providers, service
from people_catalog import inventory, repository
from people_catalog.model import MAX_REFERENCES, validate_people_refs
from people_catalog.repository import MAX_PEOPLE, decode_entity
from people_catalog.source_links import build_source_index
import test_people as fixtures


class LargePeopleTest(unittest.TestCase):
    setUp = fixtures.CatalogPeopleTest.setUp
    request = fixtures.CatalogPeopleTest.request
    ref = fixtures.CatalogPeopleTest.ref
    preview = fixtures.CatalogPeopleTest.preview
    apply = fixtures.CatalogPeopleTest.apply
    save_entity = fixtures.CatalogPeopleTest.save_entity

    @patch.object(inventory, "SMALL_LIBRARY", 1)
    def test_mixed_documents_lazy_preview_and_reuse(self):
        self.apply(self.preview())
        identity = build_source_index(self.repo).resolve("bangumi", "character", "1")
        path = self.repo.path(identity)
        entity = self.repo.read(identity)
        path.write_text(json.dumps(entity, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(entity, self.repo.read(identity))
        with self.assertRaisesRegex(ValueError, "重复"):
            decode_entity(identity, b'{"id":"one","id":"two"}')
        with patch.object(self.repo, "_bytes", wraps=self.repo._bytes) as reads:
            index = build_source_index(self.repo)
            self.assertEqual(index.find("bangumi", "character", "1"), identity)
            reads.assert_not_called()
        preview = self.preview()
        self.assertTrue(preview["search_targets"])
        self.assertFalse(preview["targets"])
        self.assertEqual({entry["action"] for entry in preview["entries"]}, {"reuse"})
        self.apply(preview)
        page = people_library.browse({"query": "character alias", "provider": "bangumi", "page_size": 1}, people_root=self.people_root)
        self.assertEqual((page["total"], page["items"][0]["id"]), (1, identity))
        self.assertEqual(people_library.browse({"query": None}, people_root=self.people_root)["total"], 3)
        self.assertEqual(service.browse({}, settings=self.settings, data_root=self.library)["total"], 1)
        actor_id = index.find("bangumi", "person", "1")
        self.assertTrue(people_library.detail({"person_id": actor_id}, settings=self.settings, people_root=self.people_root)["relations"])
        self.save_entity(entity)
        self.assertFalse(path.read_bytes().startswith(b"{"))

    @patch.object(inventory, "SMALL_LIBRARY", 1)
    def test_browse_index_statistics_cover_all_records_and_preserve_page(self):
        self.apply(self.preview())
        query = {"type": "person", "provider": "bangumi", "page": 2, "page_size": 1}
        first = people_library.browse(query, people_root=self.people_root)
        self.assertEqual(first["total"], 2)
        self.assertEqual(len(first["items"]), 1)
        for rebuild in (False, True):
            with self.subTest(rebuild=rebuild):
                page = people_library.browse({**query, "rebuild_index": rebuild}, people_root=self.people_root)
                self.assertEqual(page["items"], first["items"])
                self.assertEqual(page["facets"], first["facets"])
                self.assertEqual((page["page"], page["total"]), (2, 2))
                stats = page["index_stats"]
                self.assertEqual(stats["total"], 3)
                self.assertIs(stats["persisted"], True)
                self.assertEqual(stats["removed"], 0)
                if rebuild:
                    self.assertEqual((stats["mode"], stats["updated"], stats["reused"]), ("full", 3, 0))
                else:
                    self.assertIn(stats["mode"], ("memory", "incremental"))
                    self.assertEqual((stats["updated"], stats["reused"]), (0, 3))

    @patch.object(inventory, "SMALL_LIBRARY", 1)
    def test_same_size_rewrite_stale_index_and_bounds(self):
        self.apply(self.preview())
        rows = inventory.capture(self.repo)
        identity = build_source_index(self.repo).resolve("bangumi", "person", "1")
        path = self.repo.path(identity)
        before = path.stat()
        people_library.browse({}, people_root=self.people_root)
        path.write_bytes(path.read_bytes().replace(b"Same Name", b"Other One"))
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        with self.assertRaisesRegex(ValueError, "变化"):
            rows[identity]
        page = people_library.browse({"query": "other one"}, people_root=self.people_root)
        self.assertEqual(page["total"], 1)
        with self.assertRaisesRegex(ValueError, "上限"):
            build_source_index(self.repo, maximum=2)
        with patch.object(inventory, "MAX_PEOPLE_BYTES", 2), self.assertRaisesRegex(ValueError, "大小"):
            inventory.capture(self.repo)
        self.assertEqual(MAX_PEOPLE, 100_000)
        with patch.object(repository, "MAX_PEOPLE", 3), self.assertRaisesRegex(ValueError, "新增后人物总数"):
            self.save_entity({**rows[build_source_index(self.repo).resolve("bangumi", "person", "2")],
                              "id": "person_" + "0" * 32, "source_refs": []})
        self.assertFalse(self.repo.path("person_" + "0" * 32).exists())

    def test_large_production_including_duplicate_credits(self):
        self.characters = [{"id": i, "name": f"Role {i}", "actors": []} for i in range(1, 311)]
        self.persons = [{"id": i % 491 + 1, "name": f"Staff {i % 491 + 1}", "relation": f"Credit {i}"}
                        for i in range(888)]
        self.details = {f"{kind}:{i}": {"id": i, "name": f"{label} {i}", "type": 1}
                        for kind, label, count in (("character", "Role", 310), ("person", "Staff", 491))
                        for i in range(1, count + 1)}
        with patch.object(providers, "_request_json", side_effect=self.request):
            snapshot = people._fetch_snapshot(100)
        self.assertEqual(len(snapshot["raw"]["details"]), 801)
        updated, entities, _ = people._build(snapshot, "a" * 64, self.record, self.repo, report=False)
        self.assertEqual(len(entities), 801)
        self.assertEqual(len(validate_people_refs(updated["people_refs"])), 1198)

    def test_cross_work_actors_count_for_cas_but_not_as_imports(self):
        self.apply(self.preview())
        identity = build_source_index(self.repo).resolve("bangumi", "character", "1")
        character = self.repo.read(identity)
        for number in range(998):
            actor_id = f"person_{number:032x}"
            actor_path = self.people_root / "db" / (actor_id + ".yaml")
            actor_path.write_text(json.dumps({"id": actor_id, "name": "Other", "type": "person",
                                               "schema_version": 1}), encoding="utf-8")
            character["voice_actors"].append({"person_id": actor_id, "scope": people._scope(999)})
        self.repo.path(identity).write_text(json.dumps(character), encoding="utf-8")
        original = actor_path.read_bytes()
        # The normal selection UI builds its candidates from source evidence.
        preview = self.preview()
        self.assertEqual(len(preview["entries"]), 3)
        self.apply(preview)
        self.assertEqual(actor_path.read_bytes(), original)
        # Older signed previews include all historical dependencies in their
        # revision. Even an equivalent on-disk edit must invalidate the CAS.
        item = service._records(self.settings)[0]
        with patch.object(providers, "_request_json", side_effect=self.request):
            snapshot = people._fetch_snapshot(100)
        key, _ = providers._save_snapshot(snapshot, self.people_root / "sources" / "bangumi")
        updated, entities, changes = people._build(snapshot, key, item["record"], self.repo, report=False)
        self.assertEqual((len(entities), len(changes)), (1001, 3))
        proposal = {"subject_id": 100, "snapshot_id": key, "ref": item["ref"],
                    "scope": providers._catalog_scope(self.settings), "people_scope": people._root_scope(self.repo),
                    "proposal_sha256": people._proposal_hash(updated, entities),
                    "revision": self.repo.revision([entity["id"] for entity in entities])}
        options = {"settings": self.settings, "people_root": self.people_root, "data_root": self.library}
        actor_path.write_bytes(original + b"\n")
        with self.assertRaisesRegex(ValueError, "预览后已变化"):
            people.apply_with_work(proposal, item, item["record"], **options)
        actor_path.write_bytes(original)
        result = people.apply_many_with_work([proposal, proposal], item, item["record"], **options)
        self.assertTrue(result["ok"])
        self.assertEqual(actor_path.read_bytes(), original)
        self.assertEqual(len(self.repo.read(identity)["voice_actors"]), 1000)

    def test_single_work_guards_reject_before_requesting_details(self):
        chars = [{"id": i, "actors": []} for i in range(1, 402)]
        persons = [{"id": i} for i in range(1, 902)]
        for characters, staff, limit in ((chars, [], 400), ([], persons, 900),
            (chars[:101], persons[:900], 1000), ([{"id": 1, "actors": [{"id": 901}]}], persons[:900], 900)):
            self.characters, self.persons = characters, staff
            with patch.object(providers, "_request_json", side_effect=self.request) as fetch:
                with self.assertRaisesRegex(ValueError, str(limit)):
                    people._fetch_snapshot(100)
                self.assertTrue(all(call.args[0].startswith("/v0/subjects/") for call in fetch.call_args_list))
        with self.assertRaisesRegex(ValueError, str(MAX_REFERENCES)):
            validate_people_refs([{}] * (MAX_REFERENCES + 1))


if __name__ == "__main__":
    unittest.main()
