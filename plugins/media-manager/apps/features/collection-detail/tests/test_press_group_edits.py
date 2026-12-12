from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from collection_detail import save
from work_catalog_yaml import media_groups


@contextmanager
def temporary_media_groups():
    with TemporaryDirectory() as temporary:
        path = Path(temporary) / "db" / "groups.yaml"
        plan = media_groups.preview_add_media_group("VCB-Studio", "VCB", path=path)
        media_groups.apply_add_media_group(plan, summary=plan["summary"], path=path)
        with patch.object(media_groups, "default_media_group_registry_path", return_value=path):
            yield


def press(group, path="Edition"):
    return {"press_format": "BDRip", "press_group": group, "press_path": path}


def work(*rows):
    return {"attributes": [
        {"type": "name", "data": "Example"}, {"type": "country", "data": "japan"},
        {"type": "date", "data": {"start": "20010101", "end": ""}},
        {"type": "collection-type", "data": {"domain": "animation", "release_type": "tv",
                                             "path": "Z:/Example", "collectioned": list(rows)}}]}


def coll(record):
    return record["attributes"][-1]["data"]


class PressGroupEditTests(unittest.TestCase):
    def test_no_registry_keeps_legacy_values_but_refuses_new_codes(self):
        old = work(press("Legacy"))
        draft = deepcopy(old)
        draft["attributes"][0]["data"] = "New title"
        with patch.object(media_groups, "load_media_group_registry", side_effect=FileNotFoundError):
            self.assertEqual(save.normalize_raw_record(draft, previous=old), draft)
            self.assertEqual(coll(save.normalize_raw_record(work(press(""))))["collectioned"], [press("")])
            with self.assertRaisesRegex(ValueError, "登记"):
                save.normalize_raw_record(draft)
            with self.assertRaisesRegex(ValueError, "登记"):
                save._new_work_from_row_patch({"domain": "animation", "release_type": "tv",
                                               "collectioned_ordered": [press("Legacy")]})

    def test_reordering_and_removing_earlier_rows_preserves_old_unregistered_groups(self):
        self.enterContext(temporary_media_groups())
        old = work(press("Other"), press("Old A", "A"), press("Old B", "B"))
        coll(old)["continuations"] = [{"title": "First", "collectioned": [press("Gone")]},
                                      {"title": "Second", "collectioned": [press("Old C")]}]
        draft = work(press("Old B", "B"), press("Old A", "A"))
        coll(draft)["continuations"] = [coll(old)["continuations"][1]]
        self.assertEqual(save.normalize_raw_record(draft, previous=old), draft)
        coll(draft)["collectioned"].append(press("Old A", "Another"))
        with self.assertRaisesRegex(ValueError, "未登记"):
            save.normalize_raw_record(draft, previous=old)

    def test_preserve_table_display_decorations_and_repeated_rows(self):
        self.enterContext(temporary_media_groups())
        old = work(press("_Legacy"), press("_Legacy"))
        rows = [{**press("Legacy"), "_source_press_index": i} for i in range(2)]
        save._apply_row_patch_to_work(old, {"domain": "animation", "release_type": "tv",
                                            "collectioned_ordered": rows})
        self.assertEqual(coll(old)["collectioned"], [press("_Legacy"), press("_Legacy")])

    def test_reject_new_duplicate_versions_in_raw_flat_and_enum_edits(self):
        self.enterContext(temporary_media_groups())
        rows = [press("ＶＣＢ"), press("vcb-studio", "EDITION")]
        with self.assertRaisesRegex(ValueError, "重复"):
            save.normalize_raw_record(work(*rows))
        with self.assertRaisesRegex(ValueError, "重复"):
            save._apply_row_patch_to_work(work(press("VCB")), {"domain": "animation", "release_type": "tv",
                                                                 "collectioned_ordered": rows})
        renames = save._normalize_enum_edits([{"action": "rename", "enum_key": "press_group",
                                              "value": "Old", "new_value": "VCB-Studio"}])
        with self.assertRaisesRegex(ValueError, "重复"):
            save._apply_enum_renames_to_doc([work(press("Old"), press("VCB"))], renames)

    def test_preexisting_duplicates_survive_and_other_paths_or_segments_remain_allowed(self):
        self.enterContext(temporary_media_groups())
        old = work(press("VCB-Studio"), press("VCB"))
        draft = deepcopy(old)
        coll(draft)["collectioned"].append(press("VCB-Studio", "Other"))
        coll(draft)["continuations"] = [{"title": "Bonus", "collectioned": [press("VCB")]}]
        saved = save.normalize_raw_record(draft, previous=old)
        self.assertEqual(coll(saved)["collectioned"], [press("VCB-Studio"), press("VCB"), press("VCB", "Other")])
        coll(draft)["collectioned"].append(press("VCB"))
        with self.assertRaisesRegex(ValueError, "重复"):
            save.normalize_raw_record(draft, previous=old)


if __name__ == "__main__":
    unittest.main()
