"""Tests for strict schema validation and atomic persistence of T3 Code config."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from t3_code.config import (
    ConfigError,
    ConfigStore,
    T3Config,
    has_external_token,
    redact_external_url,
    validate_config_data,
    validate_external_url,
)


class ConfigTests(unittest.TestCase):
    def test_defaults_and_atomic_round_trip(self):
        with tempfile.TemporaryDirectory(prefix="t3-cfg-") as tmp:
            store = ConfigStore(Path(tmp))
            loaded = store.load()
            self.assertEqual(loaded, T3Config())

            saved = store.save(T3Config(installChannel="nightly", autoStart=False, homeMode="system"))
            self.assertEqual(saved.installChannel, "nightly")
            self.assertFalse(saved.autoStart)
            self.assertEqual(saved.homeMode, "system")
            self.assertEqual(store.load(), saved)

    def test_rejects_corrupted_or_future_schema_without_overwriting(self):
        with tempfile.TemporaryDirectory(prefix="t3-cfg-corrupt-") as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            cfg_path.write_text("{not valid json", encoding="utf-8")
            store = ConfigStore(root)
            with self.assertRaises(ConfigError) as ctx:
                store.load()
            self.assertEqual(ctx.exception.code, "CONFIG_CORRUPTED")
            self.assertEqual(cfg_path.read_text(encoding="utf-8"), "{not valid json")

            future = json.dumps({"schemaVersion": 99})
            cfg_path.write_text(future, encoding="utf-8")
            with self.assertRaises(ConfigError) as ctx2:
                store.load()
            self.assertEqual(ctx2.exception.code, "CONFIG_SCHEMA_UNSUPPORTED")
            self.assertEqual(cfg_path.read_text(encoding="utf-8"), future)

    def test_rejects_invalid_fields_and_accepts_source_and_theme_settings(self):
        for bad in [
            {"schemaVersion": 1, "extra": True},
            {"schemaVersion": 1, "launchMode": "remote"},
            {"schemaVersion": 1, "sourceLaunchMode": "invalid"},
            {"schemaVersion": 1, "installChannel": "preview"},
            {"schemaVersion": 1, "workspaceDir": "relative/path"},
            {"schemaVersion": 1, "t3Source": "custom", "customT3Path": ""},
            {"schemaVersion": 1, "homeMode": "custom", "customHomeDir": ""},
            {"schemaVersion": 1, "themeMode": "invalid"},
            {"schemaVersion": 1, "independentTheme": "neon"},
            {"schemaVersion": 1, "independentFrosted": "yes"},
        ]:
            with self.subTest(bad=bad):
                with self.assertRaises(ConfigError):
                    validate_config_data(bad)

        src = validate_config_data({
            "schemaVersion": 1,
            "t3Source": "custom",
            "customT3Path": str(Path.cwd()),
            "sourceLaunchMode": "dev",
        })
        self.assertEqual(src.sourceLaunchMode, "dev")

        themed = validate_config_data({
            "schemaVersion": 1,
            "themeMode": "independent",
            "independentTheme": "sakura",
            "independentFrosted": True,
        })
        self.assertEqual(themed.themeMode, "independent")
        self.assertEqual(themed.independentTheme, "sakura")
        self.assertTrue(themed.independentFrosted)

    def test_external_url_validation_supports_hash_and_query_tokens_and_redacts(self):
        origin, port, token = validate_external_url("http://127.0.0.1:3773/pair#token=pair-secret-abc")
        self.assertEqual(origin, "http://127.0.0.1:3773")
        self.assertEqual(port, 3773)
        self.assertEqual(token, "pair-secret-abc")
        self.assertTrue(has_external_token("http://127.0.0.1:3773/pair#token=pair-secret-abc"))
        self.assertEqual(
            redact_external_url("http://127.0.0.1:3773/pair#token=pair-secret-abc&x=1"),
            "http://127.0.0.1:3773/pair#token=***&x=1",
        )

        origin2, port2, token2 = validate_external_url("http://localhost:3773/pair?token=legacy-tok")
        self.assertEqual(origin2, "http://127.0.0.1:3773")
        self.assertEqual(port2, 3773)
        self.assertEqual(token2, "legacy-tok")
        self.assertEqual(
            redact_external_url("http://localhost:3773/pair?token=legacy-tok"),
            "http://localhost:3773/pair?token=***",
        )

        origin3, port3, token3 = validate_external_url("http://127.0.0.1:3773")
        self.assertEqual((origin3, port3, token3), ("http://127.0.0.1:3773", 3773, ""))
        self.assertFalse(has_external_token("http://127.0.0.1:3773"))

        for bad in [
            "",
            "https://127.0.0.1:3773/",
            "http://example.com:3773/",
            "http://user:pass@127.0.0.1:3773/",
            "http://127.0.0.1/",
        ]:
            with self.subTest(bad=bad):
                with self.assertRaises(ConfigError):
                    validate_external_url(bad)


if __name__ == "__main__":
    unittest.main()
