"""Exercise image plan privacy, paging and write guards without network or disk access."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, patch

from test_mcp_stdio import server  # Set up the same backend imports as the stdio command.
from image_manager import yande_sync
from media_manager_app.ai_tools import ToolSession


class YandeToolsTest(unittest.TestCase):
    def setUp(self):
        self.session = ToolSession(SimpleNamespace())
        self.call = self.session.call
        self.private = object()
        self.public = {"status": "ready", "new_entries": ["图集"], "summary": "补全 21 张",
                       "items": [{"post_id": i} for i in range(1, 22)]}
        self.preview = self.enterContext(patch.object(yande_sync, "preview", return_value=(self.public, self.private)))
        self.apply = self.enterContext(patch.object(yande_sync, "apply", return_value={"status": "applied"}))

    def test_preview_album_layout_is_bounded_and_does_not_create_the_group(self):
        from image_manager import service
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve() / "Albums"
            home = root / "A" / "Alpha"
            home.mkdir(parents=True)
            row = {"id": "fixture", "directory": str(home), "variants": [{"path": str(home)}]}
            with patch.object(service, "list_albums", return_value={"albums": [row]}):
                def preview(**kw):
                    return self.call("preview_album_layout", kw)
                self.assertEqual(preview(title="Alpha")["items"][0]["status"], "registered")
                result = preview(title="『雲』", folder_name="雲 [2024]")
                self.assertEqual(result["bucket"], "Han")
                self.assertEqual(result["items"][0]["status"], "available")
                self.assertEqual(result["items"][0]["directory"], str(root / "Han" / "雲 [2024]"))
                self.assertFalse((root / "Han").exists())
                self.assertEqual(preview(title="OPENDESC")["title"], "OpenDesc")
                for bad in ({"directory": temp}, {"folder_name": "../out"}, {"folder_name": "CON.txt"}):
                    with self.assertRaises(ValueError):
                        preview(title="Album", **bad)

    def test_handle_only_pages_of_preview_and_idempotent_receipt(self):
        body = {"start_id": 1, "end_id": 21, "album_id": "fixture", "variant_index": 0, "limit": 21}
        plan = self.call("preview_yande_sync", body)
        self.preview.assert_called_once_with(body, source=ANY)
        json.dumps(plan)  # Private plan objects cannot cross the wire.
        self.assertIn("用户确认", plan["confirmation_instructions"])
        self.assertEqual((plan["page"], plan["page_size"], plan["total"]), (1, 16, 21))
        self.assertEqual(len(plan["items"]), 16)
        self.assertTrue(plan["plan_id"].startswith("yande_"))
        args = {"plan_id": plan["plan_id"], "summary": plan["summary"]}
        plan["items"][0]["post_id"] = -1
        page = self.call("get_plan", {"plan_id": plan["plan_id"], "page": 2})
        self.assertEqual(page["items"], self.public["items"][16:])
        self.assertEqual(self.call("get_plan", {"plan_id": plan["plan_id"]})["items"][0]["post_id"], 1)
        with self.assertRaises(ValueError):
            ToolSession(SimpleNamespace()).call("apply_yande_sync", args)
        with self.assertRaises(ValueError):
            self.call("apply_collection", args)
        for invalid in (dict(args, summary="改写摘要"), dict(args, post_ids=[1]), dict(args, directory="new")):
            with self.assertRaises(ValueError):
                self.call("apply_yande_sync", invalid)
        self.apply.assert_not_called()
        for _ in range(2):
            self.assertEqual(self.call("apply_yande_sync", args), {"status": "applied"})
        self.apply.assert_called_once_with(self.private, source=ANY)
        receipt = self.call("get_plan", {"plan_id": plan["plan_id"]})
        self.assertEqual(receipt["result"], {"status": "applied"})
        self.assertEqual(receipt["new_entries"], [])

    def test_non_actionable_plans_are_pageable_but_never_write(self):
        for status in ("needs_target", "no_changes", "blocked"):
            self.preview.return_value = (dict(self.public, status=status), None)
            plan = self.call("preview_yande_sync", {"pool_id": 8})
            self.assertEqual(self.call("get_plan", {"plan_id": plan["plan_id"], "page": 2})["status"], status)
            with self.assertRaises(ValueError):
                self.call("apply_yande_sync", {"plan_id": plan["plan_id"], "summary": plan["summary"]})
        self.apply.assert_not_called()

    def test_validate_ids_and_optional_fields_before_lookup(self):
        for body in ({"post_ids": []}, {"post_ids": [True]}, {"post_ids": [-1]}, {"post_ids": [1] * 101},
                     {"post_ids": [2**31]}, {"post_ids": "1,2"}, {"pool_id": 0}, {"pool_id": 1, "limit": 101},
                     {"pool_id": 1, "url": "https://example.invalid"}, {"pool_id": 1, "directory": "../outside"}):
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.call("preview_yande_sync", body)
        self.preview.assert_not_called()

    def test_expired_and_failed_writes_cannot_be_replayed(self):
        with patch("media_manager_app.yande_plans.time.monotonic", return_value=100):
            plan = self.call("preview_yande_sync", {"pool_id": 1})
        args = {"plan_id": plan["plan_id"], "summary": plan["summary"]}
        with patch("media_manager_app.yande_plans.time.monotonic", return_value=1001), self.assertRaises(ValueError):
            self.call("apply_yande_sync", args)
        self.apply.assert_not_called()
        self.apply.side_effect = OSError("interrupted")
        plan = self.call("preview_yande_sync", {"pool_id": 1})
        args = {"plan_id": plan["plan_id"], "summary": plan["summary"]}
        with self.assertRaisesRegex(ValueError, "重新预览"):
            self.call("apply_yande_sync", args)
        with self.assertRaises(ValueError):
            self.call("apply_yande_sync", args)
        self.apply.assert_called_once_with(self.private, source=ANY)


if __name__ == "__main__":
    unittest.main()
