"""Release names are scoped to one work and one format, without reading a catalog."""
from copy import deepcopy
import unittest

from work_catalog_yaml.media_groups_naming import (
    is_standard_release_name, release_directory_name, release_directory_names,
)


def edition(fmt, group, path=""):
    return {"press_format": fmt, "press_group": group, "press_path": path}


class ReleaseNamingTests(unittest.TestCase):
    def test_single_group_is_only_stored_in_the_record(self):
        for group in ("JSUM", "VCB", "----", ""):
            self.assertEqual(release_directory_name("A/B:?", "BDRip", group), "A／B：？_BDRip")

    def test_per_format_count_includes_saved_editions_and_preserves_case(self):
        rows = [edition("BDRip", "AX"), edition("BDRip", "JsUm"),
                edition("DVDRip", "BY"), edition("720P", "CX")]
        before = deepcopy(rows)
        self.assertEqual(release_directory_names("Title", rows, existing=[edition("720p", "JSUM", "Title_720p")]),
                         ["Title_BDRip(AX)", "Title_BDRip", "Title_DVDRip", "Title_720P(CX)"])
        self.assertEqual(rows, before)

    def test_existing_standard_name_demands_separate_migration_of_affected_format(self):
        old = [edition("BDRip", "VCB", "Title_BDRip")]
        with self.assertRaisesRegex(ValueError, r"Title_BDRip → Title_BDRip\(VCB\)"):
            release_directory_names("Title", [edition("BDRip", "JSUM")], existing=old)
        self.assertEqual(release_directory_names("Title", [edition("DVDRip", "JSUM")], existing=old),
                         ["Title_DVDRip"])
        self.assertEqual(old[0]["press_path"], "Title_BDRip")

    def test_manual_folders_and_subfolders_do_not_turn_into_managed_directories(self):
        for name in ("Title_BDRip(Director Cut)", "Collection/Title_BDRip", "Other_BDRip(VCB)"):
            self.assertFalse(is_standard_release_name(name, "Title", "BDRip", "VCB"))
            self.assertEqual(release_directory_names("Title", [edition("BDRip", "AX")],
                                                     existing=[edition("BDRip", "VCB", name)]), ["Title_BDRip(AX)"])
        for name in ("Title_BDRip", "Title_BDRip(Jsum)", "Title_BDRip(----)"):
            self.assertTrue(is_standard_release_name(name, "Title", "BDRip", "JSUM"))


if __name__ == "__main__":
    unittest.main()
