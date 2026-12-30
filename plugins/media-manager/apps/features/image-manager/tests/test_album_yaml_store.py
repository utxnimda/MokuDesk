"""Storage migration, lost-update and reader regression tests on private fixtures."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from image_manager import model, service, yande_catalog, yaml_store
from work_catalog_yaml.persistence import atomic_write_bytes
from work_catalog_yaml.yaml_io import load_yaml


class AlbumStoreTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(service, "feature_data_root", return_value=self.root))
        self.marker = self.root / "albums.json"
        self.docs = self.root / "albums"
        self.rows = [
            model.album({
                "id": digit * 32, "title": f"Book {digit}", "releaseDate": "2014-12-28",
                "code": "0017", "variants": [{"path": f"X:/Books/{digit}", "imageCount": 4}],
            }) for digit in ("2", "1")
        ]
        self.raw = json.dumps({"schema_version": 1, "albums": self.rows}).encode()
        self.marker.write_bytes(self.raw)
        self.revision = hashlib.sha256(self.raw).hexdigest()

    def file(self, i=0):
        return self.docs / (self.rows[i]["id"] + ".yaml")

    def test_legacy_edits_strip_empty_defaults_and_reject_new_information(self):
        row = dict(self.rows[0], title="Revised", circle="", evidence=[], yearLink="")
        row["variants"] = [dict(row["variants"][0], variantId="", replicas=[], sources=[])]
        saved = service.save({"revision": self.revision, "album": row})
        self.assertEqual(saved["albums"][0], dict(self.rows[0], title="Revised"))
        self.assertEqual(saved, service.list_albums({}))
        previous = self.marker.read_bytes()
        self.assertEqual(json.loads(previous)["schema_version"], 1)
        self.assertFalse(self.docs.exists())
        for edit in (dict(row, circle="Circle"), dict(row, variants=[
                dict(row["variants"][0], sources=[dict(platform="shop", externalId="1", kind="other", url="")])
        ])):
            with self.assertRaisesRegex(ValueError, "迁移"):
                service.save({"revision": saved["revision"], "album": edit})
            self.assertEqual(self.marker.read_bytes(), previous)

    def test_mixed_version_source_binding_does_not_requery_or_upgrade_old_catalog(self):
        directory = self.root / "new"
        row = model.album({"title": "New album", "variants": [{"path": str(directory)}],
                           "sources": [{"url": "https://yande.re/pool/show/99"}]})
        target = yande_catalog.Target(row, 0, directory, [], True, True, 99)
        with patch.object(service, "list_albums", side_effect=AssertionError("unnecessary full query")):
            yande_catalog.register(target, self.revision, [12], {"one.png": (135,)}, bind_only=False)
        new = service.list_albums({})["albums"][-1]
        self.assertEqual(new["sources"], row["sources"])
        self.assertNotIn("sources", new["variants"][0])
        self.assertNotIn("variantId", new["variants"][0])
        self.assertEqual(new["variants"][0]["yandePostIds"], ["12"])
        self.assertEqual(json.loads(self.marker.read_bytes())["schema_version"], 1)

    def test_explicit_migration_and_same_version_multiple_sources(self):
        self.assertEqual(service.list_albums({}), {"revision": self.revision, "albums": self.rows})
        self.assertEqual(self.marker.read_bytes(), self.raw)
        self.assertFalse(self.docs.exists())
        with self.assertRaisesRegex(ValueError, "刷新"):
            service.migrate_to_yaml("stale", self.rows)
        with self.assertRaisesRegex(ValueError, "顺序"):
            service.migrate_to_yaml(self.revision, self.rows[::-1])
        self.assertFalse(self.docs.exists())
        updated = self.rows[0]
        updated.update(legacyCode="0008", issue="4e31")
        updated["variants"][0].update({
            "path": "X:/Library/Book 2",
            "contentId": "f" * 64, "fileCount": 4,
            "replicas": [{"path": "Z:/Backup/Book 2"}],
            "sources": [dict(platform=host, kind="other", externalId="0017",
                             url=f"https://{host}/item/17") for host in ("first.test", "second.test")],
        })
        result = service.migrate_to_yaml(self.revision, self.rows)
        self.assertEqual(service.list_albums({}), result)
        self.assertCountEqual(self.docs.iterdir(), [self.file(), self.file(1)])
        self.assertNotIn("Book", self.marker.read_text("utf8"))
        album = result["albums"][0]
        self.assertEqual(album["sources"], album["variants"][0]["sources"])
        self.assertEqual(len(album["sources"]), 2)
        self.assertEqual(album["variants"][0]["contentId"], "f" * 64)
        self.assertEqual(album["variants"][0]["replicas"][0]["path"], "Z:/Backup/Book 2")
        self.assertEqual(album["releaseDate"], "2014-12-28")
        self.assertEqual(album["code"], "0017")
        book = load_yaml(self.file())
        self.assertEqual(book, yaml_store.document(album))
        self.assertEqual(book["album"]["variants"][0]["sourceRefs"], [
            "first.test:other:0017", "second.test:other:0017",
        ])
        self.assertEqual(self.file().read_text("utf8").count("https://first.test"), 1)
        with self.assertRaisesRegex(ValueError, "v1"):
            service.migrate_to_yaml(result["revision"])

    def test_batch_failed_on_marker_restores_previous_catalog(self):
        def fail_marker(path, data):
            if path == self.marker:
                self.assertTrue(self.file().is_file() and self.file(1).is_file())
                raise OSError("simulated interrupted migration")
            atomic_write_bytes(path, data)

        with patch("work_catalog_yaml.persistence.atomic_write_bytes", side_effect=fail_marker):
            with self.assertRaisesRegex(OSError, "interrupted"):
                service.migrate_to_yaml(self.revision)
        self.assertEqual(self.marker.read_bytes(), self.raw)
        self.assertFalse(list(self.docs.glob("*.yaml")))
        self.assertEqual(service.list_albums({})["albums"], self.rows)
        self.assertEqual(service.migrate_to_yaml(self.revision), service.list_albums({}))

    def test_only_target_changes_and_generation_invalidates_existing_consumers(self):
        first = service.migrate_to_yaml(self.revision)
        marker = self.marker.read_bytes()
        other = self.file(1).read_bytes()
        with patch("work_catalog_yaml.persistence.atomic_write_bytes", wraps=atomic_write_bytes) as write:
            second = service.save({"revision": first["revision"], "album": dict(first["albums"][0], title="New")})
        self.assertEqual([item.args[0] for item in write.call_args_list], [self.file(), self.marker])
        self.assertNotEqual(marker, self.marker.read_bytes())
        self.assertEqual(other, self.file(1).read_bytes())
        self.assertEqual(first["albums"][0]["variants"], second["albums"][0]["variants"])
        self.assertEqual(second, service.list_albums({}))
        with self.assertRaisesRegex(ValueError, "刷新"):
            service.save({"revision": first["revision"], "album": first["albums"][1]})
        variant = second["albums"][0]["variants"][0]
        with self.assertRaisesRegex(ValueError, "ID"):
            service.save({"revision": second["revision"],
                          "album": dict(second["albums"][0], variants=[variant, dict(variant, path="X:/Other")])})

    def test_same_size_external_edit_invalidates_revision_and_only_its_cached_entry(self):
        snapshot = service.migrate_to_yaml(self.revision)
        first = self.file()
        info = first.stat()
        first.write_bytes(first.read_bytes().replace(b"Book 2", b"Book X"))
        os.utime(first, ns=(info.st_atime_ns, info.st_mtime_ns))
        with patch.object(yaml_store, "_parse", wraps=yaml_store._parse) as parser:
            latest = service.list_albums({})
            self.assertEqual(parser.call_count, 1)
        self.assertEqual(latest["albums"][0]["title"], "Book X")
        self.assertNotEqual(latest["revision"], snapshot["revision"])
        with self.assertRaisesRegex(ValueError, "刷新"):
            service.save({"revision": snapshot["revision"], "album": snapshot["albums"][1]})
        latest["albums"][0]["variants"].clear()
        self.assertEqual(len(service.list_albums({})["albums"][0]["variants"]), 1)

    def test_missing_or_corrupt_yaml_and_unknown_marker_fail_closed(self):
        state = service.migrate_to_yaml(self.revision)
        valid = self.file().read_bytes()
        for invalid in (b"{", valid + b"\nschema_version: 2\n", valid + b"\nother: &evil [*evil]\n",
                        valid.replace(b"schema_version: 2", b"schema_version: 3"), self.file(1).read_bytes()):
            self.file().write_bytes(invalid)
            with self.assertRaises(ValueError):
                service.list_albums({})
            with self.assertRaises(ValueError):
                service.save({"revision": state["revision"], "album": state["albums"][1]})
            self.assertEqual(self.file().read_bytes(), invalid)
        self.file().unlink()
        with self.assertRaisesRegex(ValueError, "清单"):
            service.list_albums({})
        self.file().write_bytes(valid)
        self.marker.unlink()
        with self.assertRaisesRegex(ValueError, "清单"):
            service.list_albums({})
        with self.assertRaisesRegex(ValueError, "清单"):
            service.save({"revision": hashlib.sha256(b"").hexdigest(), "album": {"title": "New"}})
        self.assertFalse(self.marker.exists())


if __name__ == "__main__":
    unittest.main()
