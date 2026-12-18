"""Tests for T3 Code Streamable HTTP MCP bridge auth, host meta-tools, and tool forwarding."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import threading
import time
import unittest
import urllib.error
import urllib.request

from t3_code.mcp_bridge import McpToolBridge


class McpRevocationTests(unittest.TestCase):
    TOOL = {
        "name": "demo__read", "moduleId": "demo", "version": "1.0.0",
        "digest": "a" * 64, "generation": "gen-1", "title": "Read",
        "description": "Read demo", "readOnly": True,
    }

    def setUp(self):
        self.bridge = McpToolBridge()
        # Exercise the real RPC queue without a listener or a target worker.
        self.bridge.start = lambda: ""
        self.pool = ThreadPoolExecutor(max_workers=3)
        self.addCleanup(self.pool.shutdown)
        self.addCleanup(self.bridge.close)

    def queue_call(self, name):
        with self.bridge._lock:
            existing = set(self.bridge._pending)
        future = self.pool.submit(self.bridge._handle_rpc, {
            "jsonrpc": "2.0", "id": name, "method": "tools/call", "params": {"name": name},
        })
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            with self.bridge._lock:
                if self.bridge._pending.keys() - existing or future.done():
                    return future
            time.sleep(0.005)
        self.fail(f"{name} did not reach the bridge queue")

    def test_clear_preserves_queued_meta_only(self):
        self.bridge.sync_tools([self.TOOL], host_meta_enabled=True)
        business = self.queue_call(self.TOOL["name"])
        meta = self.queue_call("opendesk_list_modules")
        self.bridge.sync_tools([], host_meta_enabled=True)
        calls = self.bridge.poll_calls()
        self.assertEqual([call["kind"] for call in calls], ["list-modules"])
        self.assertTrue(business.result(timeout=2)[1]["result"]["isError"])
        self.assertNotIn("grantRevision", calls[0])
        self.bridge.respond_call(calls[0]["callId"], True, result={"modules": []})
        self.assertFalse(meta.result(timeout=2)[1]["result"]["isError"])

    def test_partial_regrant_drops_old_requests_even_for_retained_name(self):
        other = {**self.TOOL, "name": "demo__other"}
        self.bridge.sync_tools([self.TOOL, other], grant_revision="r1")
        removed = self.queue_call(other["name"])
        retained = self.queue_call(self.TOOL["name"])
        self.bridge.sync_tools([self.TOOL], grant_revision="r2")
        self.assertEqual(self.bridge.poll_calls(), [])
        for future in (removed, retained):
            self.assertTrue(future.result(timeout=2)[1]["result"]["isError"])
        fresh = self.queue_call(self.TOOL["name"])
        call, = self.bridge.poll_calls()
        self.assertEqual(call["grantRevision"], "r2")
        self.bridge.respond_call(call["callId"], True)
        self.assertFalse(fresh.result(timeout=2)[1]["result"]["isError"])

    def test_regrant_between_lookup_and_enqueue_rejects_old_call(self):
        self.bridge.sync_tools([self.TOOL], host_meta_enabled=True)
        enqueue = self.bridge._enqueue_and_wait

        def regrant(request_id, pending):
            self.bridge.sync_tools([], host_meta_enabled=True)
            self.bridge.sync_tools([self.TOOL], host_meta_enabled=True)
            return enqueue(request_id, pending)

        self.bridge._enqueue_and_wait = regrant
        stale = self.queue_call(self.TOOL["name"])
        self.assertEqual(self.bridge.poll_calls(), [])
        self.assertTrue(stale.result(timeout=2)[1]["result"]["isError"])

    def test_dispatched_call_keeps_its_revision_and_real_late_result(self):
        self.bridge.sync_tools([self.TOOL], grant_revision="r1")
        future = self.queue_call(self.TOOL["name"])
        call, = self.bridge.poll_calls()
        self.bridge.sync_tools([], host_meta_enabled=False)
        self.bridge.sync_tools([self.TOOL], grant_revision="r2")
        self.assertEqual(call["grantRevision"], "r1")
        self.assertEqual(self.bridge.poll_calls(), [])
        self.assertTrue(self.bridge.respond_call(call["callId"], True, result="done")["accepted"])
        self.assertFalse(self.bridge.respond_call(call["callId"], False, error="late")["accepted"])
        result = future.result(timeout=2)[1]["result"]
        self.assertFalse(result["isError"])
        self.assertEqual(json.loads(result["content"][0]["text"]), "done")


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
