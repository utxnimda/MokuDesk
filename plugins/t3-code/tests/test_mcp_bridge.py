"""Tests for T3 Code Streamable HTTP MCP bridge auth, host meta-tools, and tool forwarding."""
from __future__ import annotations

import http.client
import json
import threading
import time
import unittest
import urllib.error
import urllib.request

from t3_code.mcp_bridge import McpToolBridge


class McpBridgeTests(unittest.TestCase):
    def test_mcp_auth_and_tool_round_trip(self):
        bridge = McpToolBridge(version="0.1.0")
        url = bridge.start()
        try:
            snap = bridge.sync_tools(
                [
                    {
                        "name": "partner.summary",
                        "moduleId": "virtual-partner",
                        "version": "1.12.1",
                        "digest": "a" * 64,
                        "generation": "gen-1",
                        "title": "读取伙伴摘要",
                        "description": "获取只读摘要",
                        "readOnly": True,
                        "access": "read",
                        "contractVersion": 2,
                        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
                    }
                ],
                host_meta_enabled=True,
            )
            self.assertTrue(snap["active"])
            self.assertEqual(snap["toolCount"], 1)

            # Unauthenticated request rejected
            bad_req = urllib.request.Request(
                url,
                data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": "Bearer wrong"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx401:
                urllib.request.urlopen(bad_req, timeout=5)
            self.assertEqual(ctx401.exception.code, 401)

            # List tools with valid bearer token
            list_req = urllib.request.Request(
                url,
                data=json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {bridge.token}"},
                method="POST",
            )
            with urllib.request.urlopen(list_req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                names = [t["name"] for t in data["result"]["tools"]]
                self.assertIn("opendesk_list_modules", names)
                self.assertIn("opendesk_open_module", names)
                self.assertIn("partner.summary", names)

            # Poll & respond to tool call
            def responder():
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    calls = bridge.poll_calls()
                    if calls:
                        bridge.respond_call(calls[0]["callId"], True, result={"mood": "happy"})
                        return
                    time.sleep(0.02)

            threading.Thread(target=responder, daemon=True).start()
            call_req = urllib.request.Request(
                url,
                data=json.dumps({
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "partner.summary", "arguments": {}},
                }).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {bridge.token}"},
                method="POST",
            )
            with urllib.request.urlopen(call_req, timeout=5) as resp:
                result = json.loads(resp.read().decode("utf-8"))
                self.assertFalse(result["result"]["isError"])
                self.assertIn("happy", result["result"]["content"][0]["text"])
        finally:
            bridge.close()

    def test_early_rejection_drains_split_post_body_without_connection_abort(self):
        bridge = McpToolBridge(version="0.1.0")
        try:
            bridge.start()
            payload = json.dumps({"jsonrpc": "2.0", "id": 99, "method": "ping", "pad": "x" * 8192}).encode("utf-8")
            cases = [
                ("/mcp", {"Content-Type": "application/json", "Content-Length": str(len(payload))}, 401),
                (
                    "/mcp",
                    {
                        "Host": "evil.local:80",
                        "Authorization": f"Bearer {bridge.token}",
                        "Content-Type": "application/json",
                        "Content-Length": str(len(payload)),
                    },
                    403,
                ),
                (
                    "/wrong-path",
                    {
                        "Authorization": f"Bearer {bridge.token}",
                        "Content-Type": "application/json",
                        "Content-Length": str(len(payload)),
                    },
                    404,
                ),
            ]
            for path, headers, expected_status in cases:
                conn = http.client.HTTPConnection("127.0.0.1", bridge.port, timeout=5)
                try:
                    conn.putrequest("POST", path, skip_host="Host" in headers)
                    for key, value in headers.items():
                        conn.putheader(key, value)
                    conn.endheaders()
                    time.sleep(0.02)
                    conn.send(payload)
                    resp = conn.getresponse()
                    self.assertEqual(resp.status, expected_status)
                    self.assertIn("error", json.loads(resp.read().decode("utf-8")))
                finally:
                    conn.close()
        finally:
            bridge.close()


if __name__ == "__main__":
    unittest.main()
