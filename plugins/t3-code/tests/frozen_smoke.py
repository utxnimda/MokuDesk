"""Exercise the frozen T3 Code module-worker.exe over stdio without downloading or running real t3."""
from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request


def main() -> None:
    exe, version = sys.argv[1:]
    with tempfile.TemporaryDirectory(prefix="opendesk-t3-frozen-") as directory:
        # Discovery can find a real CLI on developer machines. Never auto-start
        # that executable during an isolated frozen-worker smoke test.
        config = Path(directory) / "config.json"
        config.write_text(json.dumps({"schemaVersion": 1, "autoStart": False}), encoding="utf-8")
        original = config.read_bytes()
        env = {**os.environ, "OPENDESK_MODULE_DATA_DIR": directory}
        for key in ("PYTHONPATH", "PYTHONHOME"):
            env.pop(key, None)
        child = subprocess.Popen(
            [exe],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        replies: queue.Queue[bytes] = queue.Queue()

        def reader():
            assert child.stdout is not None
            for line in child.stdout:
                replies.put(line)

        threading.Thread(target=reader, daemon=True).start()

        def call(method: str, params: dict | None = None, *, expect_error: bool = False):
            assert child.stdin is not None
            payload = {"protocolVersion": 1, "id": method, "method": method, "params": params or {}}
            child.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
            child.stdin.flush()
            response = json.loads(replies.get(timeout=15))
            if expect_error:
                assert "error" in response, response
                return response["error"]
            assert "error" not in response, response
            return response["result"]

        try:
            capabilities = set(call("runtime.hello")["capabilities"])
            expected = {
                "runtime.hello",
                "runtime.ping",
                "runtime.shutdown",
                "module.identity",
                "module.webapp",
                "module.prepareShutdown",
                "module.prepareStandalone",
                "module.cancelStandalone",
                "module.standaloneStatus",
                "t3.status",
                "t3.probe",
                "t3.configure",
                "t3.start",
                "t3.stop",
                "t3.restart",
                "t3.install",
                "t3.install.cancel",
                "t3.source.install",
                "t3.source.build",
                "t3.source.cancel",
                "t3.logs",
                "t3.browser.open",
                "t3.mcp.sync",
                "t3.mcp.poll",
                "t3.mcp.respond",
                "t3.theme.sync",
            }
            assert capabilities == expected, (capabilities, expected)
            assert call("module.identity") == {"id": "t3-code", "version": version, "hostApi": 2}

            webapp = call("module.webapp")
            proxy_url = webapp["url"]
            assert proxy_url.startswith("http://127.0.0.1:")

            themed = call("t3.theme.sync", {"palette": "sakura", "frosted": True})
            assert themed == {"palette": "sakura", "frosted": True, "transparentHost": True}
            with urllib.request.urlopen(proxy_url.rstrip("/") + "/__mokudesk_theme.js", timeout=5) as js_resp:
                js_body = js_resp.read().decode("utf-8")
                assert '"palette": "sakura"' in js_body and '"frosted": true' in js_body and '"transparentHost": true' in js_body

            status = call("t3.status")
            assert status["version"] == version
            assert status["runtime"]["proxyUrl"] == proxy_url
            assert status["mcp"]["listening"] is True
            assert status["mcp"]["active"] is False

            tool = {"name": "demo__read", "moduleId": "demo", "version": "1.0.0",
                    "digest": "a" * 64, "generation": "gen-1", "title": "Read",
                    "description": "Read demo", "readOnly": True}
            call("t3.mcp.sync", {"tools": [tool]}, expect_error=True)
            granted = call("t3.mcp.sync", {"tools": [tool], "grantRevision": "r1"})
            assert granted["toolCount"] == 1
            mcp_meta = call("t3.mcp.sync", {"tools": [], "hostMetaEnabled": True})
            assert mcp_meta["active"] is True
            assert mcp_meta["hostMetaEnabled"] is True
            mcp_cleared = call("t3.mcp.sync", {"tools": [], "hostMetaEnabled": False})
            assert mcp_cleared["active"] is False
            assert call("t3.mcp.poll") == {"calls": []}

            src_err = call("t3.source.build", {"restartAfter": False}, expect_error=True)
            assert src_err["code"] == "SOURCE_REPO_UNSET"

            try:
                urllib.request.urlopen(proxy_url, timeout=5)
            except urllib.error.HTTPError as err:
                assert err.code == 503
            else:
                raise AssertionError("Expected 503 while upstream T3 Code is idle")

            err = call("t3.configure", {"installChannel": "invalid"}, expect_error=True)
            assert err["code"] == "INVALID_CONFIG"
            assert call("runtime.ping")["message"] == "pong"

            assert call("module.prepareStandalone") == {"ready": True, "existing": False}
            status = call("t3.status")
            assert status["standalone"]["pending"] and status["standalone"]["delegated"]
            assert call("t3.start", expect_error=True)["code"] == "STANDALONE_STARTING"
            assert call("module.standaloneStatus") == {"running": False, "ready": False}
            restored = call("module.cancelStandalone")
            assert not restored["standalone"]["delegated"]
            assert not restored["standalone"]["pending"]
            assert config.read_bytes() == original

            assert call("module.prepareShutdown") == {"ready": True, "active": 0}
            call("runtime.shutdown")
            assert child.wait(timeout=10) == 0
            print("T3 Code frozen identity, loopback proxy, source guard, validation, and drain passed.")
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)


if __name__ == "__main__":
    main()
