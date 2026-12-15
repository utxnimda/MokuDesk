"""Tests for T3 Code CLI discovery, Vite+ (vp) detection, local source repo inspection, and provider probing."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from t3_code.probe import (
    NodeInfo,
    VpInfo,
    inspect_source_repo,
    is_t3_source_repo,
    probe_providers,
    resolve_custom_t3,
    resolve_managed_cli,
)


class ProbeTests(unittest.TestCase):
    def test_resolve_managed_cli_uses_current_json_and_fallback_versions(self):
        with tempfile.TemporaryDirectory(prefix="t3-probe-") as tmp:
            data_dir = Path(tmp)
            self.assertFalse(resolve_managed_cli(data_dir).available)

            v1 = data_dir / "runtime-cli" / "versions" / "0.1.0"
            v2 = data_dir / "runtime-cli" / "versions" / "0.2.0"
            for folder, ver in ((v1, "0.1.0"), (v2, "0.2.0")):
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "t3.exe").write_bytes(b"MZ")
                (folder / ".install-complete").write_text(ver, encoding="utf-8")

            best = resolve_managed_cli(data_dir)
            self.assertTrue(best.available)
            self.assertEqual(best.version, "0.2.0")
            self.assertEqual(best.source, "managed-cli")

            (data_dir / "runtime-cli" / "current.json").write_text(
                json.dumps({"schemaVersion": 1, "version": "0.1.0"}),
                encoding="utf-8",
            )
            pinned = resolve_managed_cli(data_dir)
            self.assertTrue(pinned.available)
            self.assertEqual(pinned.version, "0.1.0")

    def test_resolve_custom_t3_source_repo_built_and_dev_modes(self):
        with tempfile.TemporaryDirectory(prefix="t3-custom-") as tmp:
            root = Path(tmp)
            repo = root / "t3code"
            (repo / "apps" / "server" / "dist" / "client").mkdir(parents=True)
            (repo / "apps" / "web").mkdir(parents=True)
            (repo / "scripts").mkdir(parents=True)
            (repo / "node_modules" / ".pnpm").mkdir(parents=True)

            (repo / "package.json").write_text(json.dumps({"name": "@t3tools/monorepo"}), encoding="utf-8")
            (repo / "pnpm-workspace.yaml").write_text("packages:\n  - apps/*\n", encoding="utf-8")
            (repo / "apps" / "server" / "package.json").write_text(
                json.dumps({"name": "t3", "version": "0.1.16", "engines": {"node": ">=24.10"}}),
                encoding="utf-8",
            )
            (repo / "apps" / "web" / "package.json").write_text(
                json.dumps({"name": "@t3tools/web", "version": "0.1.16"}),
                encoding="utf-8",
            )
            (repo / "scripts" / "dev-runner.ts").write_text("// dev\n", encoding="utf-8")
            bin_mjs = repo / "apps" / "server" / "dist" / "bin.mjs"
            bin_mjs.write_text("console.log('mock');\n", encoding="utf-8")
            (repo / "apps" / "server" / "dist" / "client" / "index.html").write_text("<html></html>", encoding="utf-8")

            self.assertTrue(is_t3_source_repo(repo))
            info = inspect_source_repo(repo)
            self.assertIsNotNone(info)
            assert info is not None
            self.assertTrue(info.depsInstalled)
            self.assertTrue(info.artifactsBuilt)
            self.assertTrue(info.hasDevRunner)
            self.assertEqual(info.version, "0.1.16")

            no_node = NodeInfo(False, "", "", "Node missing")
            has_node = NodeInfo(True, str(root / "node.exe"), "24.14.1", None)
            has_vp = VpInfo(True, "vp", str(root / "vp.exe"), "1.10.0", "vp v1.10.0", None)

            entry_fail, _ = resolve_custom_t3(str(repo), no_node, vp_info=has_vp, source_launch_mode="built")
            self.assertFalse(entry_fail.available)
            self.assertEqual(entry_fail.kind, "node-script")

            entry_ok, repo_out = resolve_custom_t3(str(repo), has_node, vp_info=has_vp, source_launch_mode="built")
            self.assertTrue(entry_ok.available)
            self.assertEqual(entry_ok.source, "custom-repo")
            self.assertEqual(entry_ok.script, str(bin_mjs.resolve()))
            self.assertEqual(entry_ok.version, "0.1.16")
            self.assertIsNotNone(repo_out)

            entry_dev, _ = resolve_custom_t3(str(repo), has_node, vp_info=has_vp, source_launch_mode="dev")
            self.assertTrue(entry_dev.available)
            self.assertEqual(entry_dev.kind, "source-dev")
            self.assertEqual(entry_dev.executable, str(root / "vp.exe"))

            # Direct exe folder
            bin_dir = root / "portable"
            bin_dir.mkdir()
            exe = bin_dir / "t3.exe"
            exe.write_bytes(b"MZ")
            entry_exe, _ = resolve_custom_t3(str(bin_dir), no_node)
            self.assertTrue(entry_exe.available)
            self.assertEqual(entry_exe.kind, "executable")
            self.assertEqual(entry_exe.executable, str(exe.resolve()))

    def test_probe_providers_returns_expected_catalog(self):
        providers = probe_providers()
        ids = [p.id for p in providers]
        for expected in ("claude", "codex", "antigravity", "cursor", "opencode", "kiro", "pi", "muse", "fx", "git", "gh"):
            self.assertIn(expected, ids)

    def test_discovers_all_vendor_and_desktop_cli_layouts_not_on_path(self):
        import os
        from unittest import mock
        from t3_code.probe import ProviderProbe, discover_provider_binary, extra_provider_bin_dirs

        with tempfile.TemporaryDirectory(prefix="t3-cli-layouts-") as tmp:
            fake_home = Path(tmp) / "Home"
            local_app = Path(tmp) / "LocalAppData"
            roaming_app = Path(tmp) / "AppData"

            # 1. Codex desktop bundled exe (pick newest mtime among hashed dirs)
            older_dir = local_app / "OpenAI" / "Codex" / "bin" / "aaaa1111"
            newer_dir = local_app / "OpenAI" / "Codex" / "bin" / "bbbb2222"
            older_dir.mkdir(parents=True)
            newer_dir.mkdir(parents=True)
            older_exe = older_dir / "codex.exe"
            newer_exe = newer_dir / "codex.exe"
            older_exe.write_bytes(b"MZ")
            newer_exe.write_bytes(b"MZ")
            os.utime(older_exe, (1000, 1000))
            os.utime(newer_exe, (2000, 2000))

            # 2. Antigravity official agy.exe under %LOCALAPPDATA%\agy\bin
            agy_exe = local_app / "agy" / "bin" / "agy.exe"
            agy_exe.parent.mkdir(parents=True)
            agy_exe.write_bytes(b"MZ")

            # 3. Kiro CLI (must resolve kiro-cli.exe, never kiro.exe)
            kiro_exe = fake_home / ".local" / "bin" / "kiro-cli.exe"
            kiro_exe.parent.mkdir(parents=True)
            kiro_exe.write_bytes(b"MZ")

            # 4. Cursor Agent .cmd shim under %LOCALAPPDATA%\cursor-agent
            cursor_cmd = local_app / "cursor-agent" / "cursor-agent.cmd"
            cursor_cmd.parent.mkdir(parents=True)
            cursor_cmd.write_text("@echo off\r\n", encoding="utf-8")

            # 5. Claude WinGet package layout
            claude_exe = local_app / "Microsoft" / "WinGet" / "Packages" / "Anthropic.ClaudeCode_Microsoft.Winget.Source_8wekyb3d8bbwe" / "claude.exe"
            claude_exe.parent.mkdir(parents=True)
            claude_exe.write_bytes(b"MZ")

            # 6. fx under %APPDATA%\npm
            fx_cmd = roaming_app / "npm" / "fx.cmd"
            fx_cmd.parent.mkdir(parents=True)
            fx_cmd.write_text("@echo off\r\n", encoding="utf-8")

            with (
                mock.patch.dict(
                    os.environ,
                    {"LOCALAPPDATA": str(local_app), "APPDATA": str(roaming_app)},
                    clear=False,
                ),
                mock.patch("t3_code.probe.Path.home", return_value=fake_home),
                mock.patch("t3_code.probe.shutil.which", return_value=None),
            ):
                checks = [
                    ("codex", ("codex",), newer_exe),
                    ("antigravity", ("agy", "antigravity"), agy_exe),
                    ("kiro", ("kiro-cli",), kiro_exe),
                    ("cursor", ("cursor-agent", "agent"), cursor_cmd),
                    ("claude", ("claude",), claude_exe),
                    ("fx", ("fx",), fx_cmd),
                ]
                for pid, bins, expected_path in checks:
                    with self.subTest(pid=pid):
                        found, from_extra = discover_provider_binary(pid, bins)
                        self.assertTrue(from_extra)
                        self.assertEqual(Path(found), expected_path.resolve())

                extras = extra_provider_bin_dirs([
                    ProviderProbe(id="codex", label="Codex CLI", available=True, path=str(newer_exe), hint="codex login"),
                    ProviderProbe(id="antigravity", label="Antigravity", available=True, path=str(agy_exe), hint="agy"),
                ])
                self.assertEqual(
                    extras,
                    [
                        ("codex", str(newer_dir.resolve())),
                        ("antigravity", str(agy_exe.parent.resolve())),
                    ],
                )


if __name__ == "__main__":
    unittest.main()
