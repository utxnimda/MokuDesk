"""Tests for T3 Code supervisor parsing, log redaction, QR stripping, MCP settings merge, Zip Slip guard, and process lifecycle."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
import time
import unittest
import urllib.request
import zipfile

from t3_code.service import T3Service
from t3_code.supervisor import (
    _safe_extract_zip,
    extract_t3_startup_info,
    merge_isolated_mcp_settings,
    redact_log_line,
)

MOCK_T3_SERVER_JS = r"""
const http = require('node:http');
const args = process.argv.slice(2);
let port = 0;
for (let i = 0; i < args.length; i++) {
  if (args[i] === '--port' && args[i + 1]) port = Number(args[i + 1]);
}
const TOKEN = 'mock-t3-pairing-secret-999';
const COOKIE = 't3_session_49706_abc=mock-signed-cookie-abc';
const server = http.createServer((req, res) => {
  if (req.method === 'POST' && req.url === '/api/auth/browser-session') {
    let buf = '';
    req.on('data', (c) => (buf += c));
    req.on('end', () => {
      const parsed = JSON.parse(buf || '{}');
      if (parsed.credential === TOKEN) {
        res.writeHead(200, {
          'Content-Type': 'application/json',
          'Set-Cookie': `${COOKIE}; Path=/; HttpOnly; SameSite=Lax`,
        });
        res.end(JSON.stringify({ authenticated: true, sessionMethod: 'browser-session-cookie' }));
      } else {
        res.writeHead(401, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ error: 'invalid' }));
      }
    });
    return;
  }
  const cookie = req.headers.cookie || '';
  if (!cookie.includes(COOKIE)) {
    res.writeHead(401, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ authenticated: false }));
    return;
  }
  res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
  res.end('<!doctype html><html><head><title>Mock T3</title></head><body>ok-t3</body></html>');
});
server.listen(port, '127.0.0.1', () => {
  console.log('T3 Code server is ready.');
  console.log(`Connection string: http://127.0.0.1:${port}`);
  console.log(`Token: ${TOKEN}`);
  console.log(`Pairing URL: http://127.0.0.1:${port}/pair#token=${TOKEN}`);
  console.log('  █▀▀▀▀▀█ █ █▄█▄▄██▄▄ ▀   █ █▀▀▀▀▀█  ');
});
process.on('SIGTERM', () => server.close(() => process.exit(0)));
"""


class SupervisorTests(unittest.TestCase):
    def test_startup_line_parsing_qr_filtering_and_log_redaction(self):
        self.assertEqual(
            extract_t3_startup_info("Connection string: http://127.0.0.1:37731"),
            (37731, ""),
        )
        self.assertEqual(
            extract_t3_startup_info("Token: secret-cred-xyz"),
            (None, "secret-cred-xyz"),
        )
        self.assertEqual(
            extract_t3_startup_info("Pairing URL: http://127.0.0.1:37731/pair#token=hash-tok-123"),
            (37731, "hash-tok-123"),
        )
        self.assertEqual(redact_log_line("Token: secret-cred-xyz"), "Token: ***")
        self.assertEqual(redact_log_line("  █▀▀▀▀▀█ █ █▄█▄▄██▄▄ ▀   █ █▀▀▀▀▀█  "), "")
        self.assertNotIn("hash-tok-123", redact_log_line("Pairing URL: http://127.0.0.1:37731/pair#token=hash-tok-123"))
        self.assertNotIn("secret-app", redact_log_line("App link: t3code://pair?token=secret-app"))
        self.assertNotIn("cookie-val", redact_log_line("Set-Cookie: t3_session_49706_abc=cookie-val; Path=/"))
        self.assertNotIn("sk-live-123456789", redact_log_line("key=sk-live-123456789"))

    def test_isolated_mcp_settings_merge_preserves_existing_and_refuses_corrupt(self):
        with tempfile.TemporaryDirectory(prefix="t3-mcp-merge-") as tmp:
            t3_home = Path(tmp) / "t3-home"
            userdata = t3_home / "userdata"
            userdata.mkdir(parents=True)
            settings = userdata / "settings.json"
            settings.write_text(
                json.dumps({"workflowsEnabled": True, "mcpServers": {"playwright": {"command": "npx"}}}),
                encoding="utf-8",
            )

            ok, _detail = merge_isolated_mcp_settings(t3_home, "http://127.0.0.1:54321/mcp")
            self.assertTrue(ok)
            merged = json.loads(settings.read_text(encoding="utf-8"))
            self.assertTrue(merged["workflowsEnabled"])
            self.assertIn("playwright", merged["mcpServers"])
            self.assertEqual(
                merged["mcpServers"]["opendesk"],
                {
                    "url": "http://127.0.0.1:54321/mcp",
                    "headers": {"Authorization": "Bearer ${OPENDESK_MCP_TOKEN}"},
                },
            )

            settings.write_text("{corrupt", encoding="utf-8")
            ok2, msg = merge_isolated_mcp_settings(t3_home, "http://127.0.0.1:54321/mcp")
            self.assertFalse(ok2)
            self.assertIn("保留原文件", msg)
            self.assertEqual(settings.read_text(encoding="utf-8"), "{corrupt")

    def test_safe_extract_zip_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory(prefix="t3-zip-") as tmp:
            root = Path(tmp)
            bad_zip = root / "evil.zip"
            with zipfile.ZipFile(bad_zip, "w") as zf:
                zf.writestr("../escape.txt", "pwned")
            with self.assertRaises(RuntimeError) as ctx:
                _safe_extract_zip(bad_zip, root / "out")
            self.assertIn("ARCHIVE_UNSAFE", str(ctx.exception))

    def test_source_task_rejects_unset_or_non_repo_directories(self):
        with tempfile.TemporaryDirectory(prefix="t3-src-guard-") as tmp:
            service = T3Service(Path(tmp), version="0.2.0")
            try:
                with self.assertRaises(RuntimeError) as ctx:
                    service.source_build(restart_after=False)
                self.assertIn("SOURCE_REPO_UNSET", str(ctx.exception))

                non_repo = Path(tmp) / "not-a-repo"
                non_repo.mkdir()
                service.configure({"t3Source": "custom", "customT3Path": str(non_repo), "autoStart": False})
                with self.assertRaises(RuntimeError) as ctx2:
                    service.source_install()
                self.assertIn("INVALID_SOURCE_REPO", str(ctx2.exception))
            finally:
                service.close()

    def test_managed_t3_serve_end_to_end_and_clean_shutdown(self):
        if not shutil.which("node"):
            self.skipTest("node is required for mock t3 serve integration test")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with tempfile.TemporaryDirectory(prefix="t3-e2e-") as tmp:
            root = Path(tmp)
            script = root / "mock-t3.cjs"
            script.write_text(MOCK_T3_SERVER_JS, encoding="utf-8")
            service = T3Service(root / "data", version="0.2.0")
            try:
                service.configure({
                    "launchMode": "managed",
                    "t3Source": "custom",
                    "customT3Path": str(script),
                    "homeMode": "isolated",
                    "autoStart": False,
                })
                proxy_url = service.start_webapp()
                service.start_t3()

                deadline = time.monotonic() + 10.0
                while time.monotonic() < deadline:
                    state = service.status()["runtime"]["state"]
                    if state == "running":
                        break
                    self.assertNotEqual(state, "error", service.logs()["entries"])
                    time.sleep(0.05)
                else:
                    self.fail(f"mock t3 did not reach running state: {service.status()['runtime']}")

                with opener.open(proxy_url, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    body = resp.read().decode("utf-8")
                    self.assertIn("ok-t3", body)
                    self.assertIn("/__mokudesk_theme.js", body)

                all_logs = str(service.logs()["entries"])
                self.assertIn("已在服务端完成会话鉴权", all_logs)
                self.assertNotIn("mock-t3-pairing-secret-999", all_logs)
                self.assertNotIn("█▀▀▀▀▀█", all_logs)

                settings_file = root / "data" / "t3-home" / "userdata" / "settings.json"
                self.assertTrue(settings_file.is_file())
                settings_data = json.loads(settings_file.read_text(encoding="utf-8"))
                self.assertEqual(
                    settings_data["mcpServers"]["opendesk"]["headers"]["Authorization"],
                    "Bearer ${OPENDESK_MCP_TOKEN}",
                )

                service.stop_t3()
                self.assertEqual(service.status()["runtime"]["state"], "idle")
                self.assertEqual(service.prepare_shutdown(), {"ready": True, "active": 0})
            finally:
                service.close()


if __name__ == "__main__":
    unittest.main()
