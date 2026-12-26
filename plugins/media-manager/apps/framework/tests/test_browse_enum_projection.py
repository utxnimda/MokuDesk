from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ruamel.yaml.error import YAMLError

from work_catalog_yaml.jp_tv import browse_settings as settings
from work_catalog_yaml.yaml_io import load_yaml


class BrowseEnumProjectionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.db = self.root / "db"
        self.db.mkdir()
        self.config = self.root / "settings.yaml"
        self.configure("base")
        self.first = self.db / "a.yaml"
        self.other = self.db / "b.yaml"
        framework = patch.object(settings, "framework_config_path", return_value=self.root / "framework.yaml")
        framework.start()
        self.addCleanup(framework.stop)
        settings.reset_browse_settings_cache()
        self.addCleanup(settings.reset_browse_settings_cache)

    def configure(self, value):
        self.config.write_text(json.dumps({
            "paths": {"filesystem_root": str(self.db)},
            "enum": [{"name": "type", "values": [value]}],
        }), encoding="utf-8")

    def read(self):
        current = settings.load_jp_tv_browse_settings(self.config)
        return settings.jp_tv_browse_merged_enum_bundle_for_api(current)

    def test_work_only_documents_skip_full_parse_but_do_not_skip_validation_on_browse(self):
        self.first.write_text('- name: "browse"\n- name: other\n', encoding="utf-8")
        self.other.write_text(json.dumps([{"path": r"E:\db\test"}] * 200), encoding="utf-8")
        with patch.object(settings, "load_yaml_string", side_effect=AssertionError("parsed an entire work list")):
            self.assertEqual(self.read(), ({"type": ["base"]}, {}, {}))
        self.first.write_text("- name: [", encoding="utf-8")
        self.assertEqual(self.read()[0]["type"], ["base"])
        with self.assertRaises(YAMLError):
            load_yaml(self.first)
        self.first.write_bytes(b"- name: \xff")
        with self.assertRaises(UnicodeDecodeError):
            self.read()

    def test_cache_preserves_precedence_config_changes_additions_and_removals(self):
        self.first.write_text(
            "browse:\n  enum:\n  - name: type\n    label: Earlier\n    values: [base, {a: First}]\nworks: []",
            encoding="utf-8",
        )
        with patch.object(settings, "load_yaml_string", wraps=settings.load_yaml_string) as parsed:
            result = self.read()
            result[0]["type"].clear()
            result[1]["type"]["a"] = "mutated"
            self.configure("new")
            self.assertEqual(self.read(), ({"type": ["new", "base", "a"]}, {"type": {"a": "First"}},
                                           {"type": "Earlier"}))
            self.assertEqual(parsed.call_count, 1)
            self.other.write_text(
                "browse: {enum: [{name: type, label: Later, values: [{a: Last}, b]}]}", encoding="utf-8")
            self.assertEqual(self.read(), ({"type": ["new", "base", "a", "b"]}, {"type": {"a": "Last"}},
                                           {"type": "Later"}))
            self.other.unlink()
            self.assertEqual(self.read()[2]["type"], "Earlier")
            self.assertEqual(parsed.call_count, 2)

    def test_same_length_same_timestamp_change_and_invalid_replacement(self):
        old = b"browse: {enum: [{name: type, values: [red]}]}"
        self.first.write_bytes(old)
        stat = self.first.stat()
        self.assertEqual(self.read()[0]["type"], ["base", "red"])
        self.first.write_bytes(old.replace(b"red", b"tan"))
        os.utime(self.first, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(self.read()[0]["type"], ["base", "tan"])
        self.other.write_text("browse: [", encoding="utf-8")
        self.other.replace(self.first)
        self.assertEqual(self.read()[0]["type"], ["base"])
        self.first.write_bytes(old)
        self.assertEqual(self.read()[0]["type"], ["base", "red"])
        self.config.write_text("enum: [", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "浏览配置"):
            self.read()

    def test_quoted_escapes_continuations_and_aliases_fall_back_to_yaml(self):
        for key in [r'"\x62rowse"', r'"br\u006fwse"', r'"brow\U00000073e"', '? "bro\\\n  wse"\n', "'browse'"]:
            with self.subTest(key=key):
                self.first.write_text('template: &doc {enum: [{name: type, values: [extra]}]}\n'
                                      + key + ': *doc\n', encoding="utf-8")
                self.assertEqual(self.read()[0]["type"], ["base", "extra"])


if __name__ == "__main__":
    unittest.main()
