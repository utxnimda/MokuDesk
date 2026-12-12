"""Confirm title changes against the Windows catalog, actual folders and .lnk files."""
import os
from pathlib import Path
import unittest

import test_intake


@unittest.skipUnless(os.name == "nt", "Windows desktop MCP")
class RenameWorkTest(unittest.TestCase):
    call = test_intake.IntakeTest.call
    apply = test_intake.IntakeTest.apply

    def test_chosen_title_then_case_only_preserves_source_and_old_search(self):
        test_intake.IntakeTest.setUp(self)
        test_intake.IntakeTest.fixture_files(self)
        scan = test_intake.IntakeTest.scan(self)
        plan = self.call("preview_archive", work_key=self.key, scan_id=scan["scan_id"],
                         press_groups=["JSUM"], source_policy="keep")
        self.apply(self.apply(plan)["shortcuts"])
        for name in ("An Example -a pair of words-", "An Example -A Pair Of Words-"):
            args = dict(work_key=self.key, operation="rename_work", new_title=name)
            self.assertTrue(self.client.tool("preview_add_collection", **args, press_path="x")["isError"])
            change = self.call("preview_add_collection", **args)
            self.assertEqual(change["changes"]["files"], 22)
            self.assertTrue(Path(change["changes"]["old_shortcut"]).exists())
            saved = self.apply(change)
            self.assertEqual(saved["shortcuts"]["status"], "verified", saved)
            self.assertEqual(self.apply(change), saved)
            self.assertEqual([p.name for p in self.media.iterdir()], [name])
            release = name + "_BDRip"
            self.assertEqual([p.name for p in (self.media / name).iterdir()], [release])
            self.assertTrue(all(p.name.startswith(release + "_") for p in (self.media / name / release).iterdir()))
            self.assertEqual(len(list(self.source.iterdir())), 22)
            self.assertEqual(len(list(self.media.rglob("*.mkv"))), 20)
            self.assertEqual([str(p) for p in self.links.rglob("*.lnk")], [saved["new_shortcut"]])
            self.assertIn(name, saved["new_shortcut"])
            self.assertEqual(self.call("preview_add_collection", **args)["status"], "existing")
            for query in ("样例", name):
                hit, = self.call("find_work", query=query)["items"]
                self.assertEqual((hit["work_key"], hit["title"]), (self.key, name))


if __name__ == "__main__":
    unittest.main()
