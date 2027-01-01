"""Exercise the stdio wire protocol and authenticated owner against temporary data."""
import json
import asyncio
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

ADAPTER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ADAPTER))
import server
from media_manager_app.mcp_owner import WorkspaceToolClient, WorkspaceToolOwner, _endpoint_path


class MCPClient:
    def __init__(self, workspace, mutex, profile, *, short_wait=False):
        # Unique Windows mutex for this fixture so a running desktop is untouched.
        self.proc = subprocess.Popen(
            [sys.executable, "-B", "-c",
             "import server; " + ("server.FIRST_WAIT = server.POLL_WAIT = 0.05; " if short_wait else "")
             + "server.main(lambda: server.SingleInstance(" + repr(mutex) + "))",
             "--workspace", str(workspace)],
            cwd=ADAPTER, env=dict(os.environ, LOCALAPPDATA=str(profile)),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.serial = 0

    def send(self, method, params, *, notification=False):
        self.serial += 1
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notification:
            message["id"] = self.serial
        self.proc.stdin.write(json.dumps(message).encode() + b"\n")
        self.proc.stdin.flush()
        if not notification:
            result = json.loads(self.proc.stdout.readline())
            assert result["id"] == self.serial
            return result

    def init(self):
        self.send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "fixture", "version": "1"}})
        self.send("notifications/initialized", {}, notification=True)

    def tool(self, name, **arguments):
        return self.send("tools/call", {"name": name, "arguments": arguments})["result"]

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=8)
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait()
            self.proc.stdout.close()
            self.proc.stderr.close()


@unittest.skipUnless(os.name == "nt", "Windows desktop mutex")
class WorkspaceMCPTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.profile = Path(temp.name) / "user"
        self.workspace = Path(temp.name) / "workspace"
        shutil.copytree(server.APPLICATION / "defaults/config", self.workspace / "config")
        (self.workspace / "data/features/collection-detail/db").mkdir(parents=True)
        self.mutex_name = "Local\\MokuDesk.MCP.test." + uuid.uuid4().hex
        self.use_profile = patch.dict(os.environ, LOCALAPPDATA=str(self.profile))
        self.use_profile.start()
        self.addCleanup(self.use_profile.stop)
        for key in ("JP_TV_BROWSE_CONFIG_PATH", "NIMDA_WORKSPACE_ROOT", "NIMDA_APPLICATION_ROOT"):
            os.environ.pop(key, None)
        os.environ["MEDIA_MANAGER_WORKSPACE_ROOT"] = str(self.workspace)
        os.environ["MEDIA_MANAGER_APPLICATION_ROOT"] = str(server.APPLICATION)

    def client(self, *, short_wait=False):
        client = MCPClient(self.workspace, self.mutex_name, self.profile, short_wait=short_wait)
        self.addCleanup(client.close)
        return client

    def hold(self):
        owner_lock = server.SingleInstance(self.mutex_name)
        self.assertTrue(owner_lock.acquire())
        self.addCleanup(owner_lock.release)
        return owner_lock

    def test_yande_collection_and_workflow_on_wire(self):
        client = self.client()
        client.init()
        tools = {t["name"]: t for t in client.send("tools/list", {})["result"]["tools"]}
        self.assertTrue(tools["inspect_yande_collection"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["preview_yande_sync"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["preview_yande_sync"]["annotations"]["openWorldHint"])
        self.assertFalse(tools["apply_yande_sync"]["annotations"]["readOnlyHint"])
        self.assertEqual(tools["preview_yande_sync"]["inputSchema"]["properties"]["post_ids"]["items"]["type"], "integer")
        skill = client.tool("get_workflow", workflow="media-yande-sync")
        self.assertFalse(skill.get("isError"), skill)
        self.assertIn("preview_yande_sync", json.loads(skill["content"][0]["text"])["instructions"])
        result = client.tool("inspect_yande_collection", post_ids=[123])
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(json.loads(result["content"][0]["text"])["total"], 0)
        self.assertTrue(client.tool("preview_yande_sync", post_ids=["123"])["isError"])
        self.assertTrue(client.tool("apply_yande_sync", plan_id="yande_test", summary="test")["isError"])

    def test_site_collection_on_wire_separates_preview_from_decision_and_image_writes(self):
        client = self.client()
        client.init()
        tools = {t["name"]: t for t in client.send("tools/list", {})["result"]["tools"]}
        self.assertTrue(tools["inspect_site_collection"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["inspect_site_collection"]["annotations"]["openWorldHint"])
        self.assertTrue(tools["preview_site_change"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["preview_site_change"]["annotations"]["openWorldHint"])
        self.assertFalse(tools["apply_site_change"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["apply_site_change"]["annotations"]["openWorldHint"])

        def call(name, **args):
            result = client.tool(name, **args)
            self.assertFalse(result.get("isError"), result)
            return json.loads(result["content"][0]["text"])

        skill = call("get_workflow", workflow="media-site-collection")
        for name in ("inspect_site_collection", "preview_site_change", "apply_site_change"):
            self.assertIn(name, skill["instructions"])
        self.assertEqual(call("inspect_site_collection")["site"], "yande.re")
        self.assertTrue(client.tool("inspect_site_collection", site="unsupported")["isError"])
        self.assertTrue(client.tool("preview_site_change", action="scan", number=True)["isError"])
        self.assertTrue(client.tool("preview_site_change", action="import_legacy", source="file")["isError"])
        self.assertTrue(client.tool("preview_site_change", action="decision", number=42, decision="bad")["isError"])
        plan = call("preview_site_change", action="decision", kind="pool", number=42, decision="follow", note="关注")
        self.assertEqual(plan["status"], "ready")
        self.assertTrue(plan["plan_id"].startswith("site_"))
        self.assertEqual(call("get_plan", plan_id=plan["plan_id"])["summary"], plan["summary"])
        args = {"plan_id": plan["plan_id"], "summary": plan["summary"]}
        for name, body in (("apply_site_change", dict(args, summary="改写摘要")),
                           ("apply_site_change", dict(args, number=43)), ("apply_yande_sync", args),
                           ("apply_collection", args)):
            self.assertTrue(client.tool(name, **body)["isError"])
        self.assertEqual(call("inspect_site_collection", view="history")["total"], 0)
        self.assertEqual(call("apply_site_change", **args)["status"], "applied")
        self.assertEqual(call("inspect_site_collection", view="history")["total"], 1)
        detail = call("inspect_site_collection", view="detail", kind="pool", number=42)
        self.assertEqual(detail["resource"]["decision"], "follow")
        self.assertEqual(call("inspect_yande_collection")["total"], 0)

    def test_site_scan_via_active_owner_only_checks_metadata_and_commits_after_confirmation(self):
        from media_manager_app.ai_tools import ToolSession
        from site_collection import yande

        self.hold()
        owner = WorkspaceToolOwner(self.workspace, lambda: ToolSession(server.load_jp_tv_browse_settings()))
        owner.start()
        self.addCleanup(owner.stop)
        client = self.client()
        client.init()

        def call(name, **args):
            response = client.tool(name, **args)
            self.assertFalse(response.get("isError"), response)
            return json.loads(response["content"][0]["text"])

        with patch.object(yande, "YandeSource", autospec=True) as source:
            remote = source.return_value
            remote.pool.return_value = {"id": 42, "name": "Fixture", "posts": [
                {"id": 17, "status": "active", "rating": "s", "file_ext": "jpg", "file_size": 143,
                 "md5": "1" * 32, "width": 10, "height": 10}]}
            plan = call("preview_site_change", action="scan", kind="pool", number=42)
            self.assertEqual(plan["status"], "ready")
            self.assertEqual(call("inspect_site_collection")["progress"]["pool"]["checked"], 0)
            call("apply_site_change", plan_id=plan["plan_id"], summary=plan["summary"])
            info = call("inspect_site_collection", view="detail", kind="pool", number=42)
            self.assertEqual(info["resource"]["state"], "missing")
            self.assertEqual(info["progress"]["pool"]["checked"], 1)
            self.assertEqual(info["progress"]["post"]["checked"], 0)
            self.assertEqual(call("inspect_yande_collection")["total"], 0)
            remote.pool.assert_called_once_with(42)
            remote.download.assert_not_called()

    def test_yande_sync_via_active_owner_checks_files_and_registers_once(self):
        import hashlib
        from site_collection import originals as routing
        from media_manager_app.ai_tools import ToolSession

        self.hold()
        owner = WorkspaceToolOwner(self.workspace, lambda: ToolSession(server.load_jp_tv_browse_settings()))
        owner.start()
        self.addCleanup(owner.stop)
        client = self.client()
        client.init()

        def call(name, **args):
            response = client.tool(name, **args)
            self.assertFalse(response.get("isError"), response)
            return json.loads(response["content"][0]["text"])

        directory = self.workspace.parent / "图集"
        directory.mkdir()
        originals = {1: b"local fixture", 2: b"missing fixture"}
        (directory / "yande.re 1.jpg").write_bytes(originals[1])
        with patch.object(routing, "YandeSource", autospec=True) as source:
            remote = source.return_value
            remote.pool.return_value = {"id": 42, "name": "Fixture", "posts": [
                {"id": key, "status": "active", "rating": "s", "file_ext": "jpg", "file_size": len(data),
                 "md5": hashlib.md5(data, usedforsecurity=False).hexdigest()} for key, data in originals.items()]}
            remote.download.side_effect = lambda post, path: path.write_bytes(originals[post["id"]])
            plan = call("preview_yande_sync", pool_id=42, directory=str(directory))
            self.assertEqual([row["action"] for row in plan["items"]], ["register", "download"])
            self.assertEqual(call("inspect_yande_collection", pool_id=42)["total"], 0)
            remote.download.assert_not_called()
            applied = call("apply_yande_sync", plan_id=plan["plan_id"], summary=plan["summary"])
            self.assertEqual(applied["downloaded_ids"], [2])
            source.assert_called_with(progress=None, original_opener_factory=routing.original_opener)
            self.assertEqual(call("inspect_yande_collection", pool_id=42)["items"][0]["album_id"], applied["album_id"])
            self.assertEqual(call("preview_yande_sync", pool_id=42)["status"], "no_changes")
            remote.download.assert_called_once()

    def test_offline_work_and_collection_on_wire(self):
        client = self.client()
        self.assertIn("error", client.send("tools/list", {}))
        client.init()
        tools = client.send("tools/list", {})["result"]["tools"]
        self.assertEqual(len(tools), len({t["name"] for t in tools}))
        self.assertFalse(next(t for t in tools if t["name"] == "apply_work")["annotations"]["readOnlyHint"])

        def call(name, **args):
            result = client.tool(name, **args)
            self.assertFalse(result.get("isError"), result)
            return json.loads(result["content"][0]["text"])

        plan = call("preview_add_work", title="MCP Fixture", country="japan", domain="animation",
                    release_type="tv", start_date="20080102", work_path="Z:/Fixture")
        self.assertEqual(plan["new_entries"], ["作品"])
        self.assertIn("用户确认", plan["confirmation_instructions"])
        applied = call("apply_work", plan_id=plan["plan_id"], summary=plan["summary"])
        self.assertEqual(call("get_plan", plan_id=plan["plan_id"])["new_entries"], [])
        registration = dict(operation="register_group", group_name="Example", press_group="EG", group_kind="release")
        group = call("preview_add_collection", **registration)
        self.assertEqual(group["new_entries"], ["组简称"])
        self.assertEqual(group["status"], "ready")
        choice = dict(work_key=applied["work_key"], press_path="Group/Disc", press_format="BDRip", press_group="Example")
        self.assertTrue(client.tool("preview_add_collection", **choice)["isError"])
        self.assertTrue(client.tool("apply_collection", plan_id=group["plan_id"], summary="wrong")["isError"])
        call("apply_collection", plan_id=group["plan_id"], summary=group["summary"])
        self.assertEqual(call("preview_add_collection", **registration)["status"], "existing")
        rows = call("get_workflow", workflow="media-add-collection", group_query="examp")["groups"]
        self.assertEqual(rows[0]["code"], "EG")
        self.assertTrue(client.tool("preview_add_collection", **dict(registration, group_name="Subtitle",
                                    group_kind="translation", press_group="ｅｇ"))["isError"])
        plan = call("preview_add_collection", work_key=applied["work_key"], press_path="Group/Disc",
                    press_format="BDRip", press_group="Example")
        self.assertEqual(plan["changes"]["press_group"], "EG")
        self.assertEqual(plan["new_entries"], ["主收集"])
        for overrides in ({"press_format": "ＢＤ ＢＯＸ"}, {"press_path": "Extras/BD-Box"},
                          {"continuation_title": "Example BD-BOX 02 共通特典"}):
            bad = client.tool("preview_add_collection", **{**choice, **overrides})
            self.assertTrue(bad.get("isError"))
            self.assertIn("BD Box", bad["content"][0]["text"])
        self.assertEqual(call("find_work", query=applied["work_key"])["resource_total"], 0)
        call("apply_collection", plan_id=plan["plan_id"], summary=plan["summary"])
        self.assertEqual(call("find_work", query="MCP Fixture")["total"], 1)
        self.assertEqual(call("preview_add_collection", work_key=applied["work_key"], press_path="Group/Disc",
                              press_format="BDRip", press_group="Example")["status"], "existing")
        # Leaving Codex connected leaves the desktop free to acquire its mutex.
        self.hold()
        self.assertTrue(client.tool("find_work", query="MCP Fixture")["isError"])

    def test_connect_to_active_owner_and_reject_other_workspace(self):
        self.hold()
        class Session:
            def call(self, name, arguments):
                return {"servedBy": "active owner", "query": arguments["query"]}
        owner = WorkspaceToolOwner(self.workspace, Session)
        owner.start()
        self.addCleanup(owner.stop)
        client = self.client()
        client.init()
        result = client.tool("find_work", query="Fixture")
        self.assertEqual(json.loads(result["content"][0]["text"])["servedBy"], "active owner")
        with self.assertRaises(FileNotFoundError):
            WorkspaceToolClient(self.workspace.parent)
        with socket.create_connection(owner.server.server_address, timeout=2) as browser:
            browser.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n")
            self.assertEqual(browser.recv(1), b"")
        with socket.create_connection(owner.server.server_address, timeout=2) as untrusted, untrusted.makefile("rwb") as io:
            io.write(json.dumps({"hello": "0" * 64}).encode() + b"\n")
            io.flush()
            self.assertIn("nonce", json.loads(io.readline()))
            io.write(json.dumps({"proof": "0" * 64}).encode() + b"\n")
            io.flush()
            self.assertEqual(io.readline(), b"")
        owner.stop()
        self.assertTrue(client.tool("find_work", query="Fixture")["isError"])
        self.assertFalse(_endpoint_path(self.workspace).exists())

    def test_slow_offline_operation_holds_mutex_until_shutdown_finishes(self):
        entered, finish = threading.Event(), threading.Event()
        calls = []

        class Session:
            def __init__(self, settings):
                self.settings = settings

            def call(self, name, arguments):
                calls.append(name)
                entered.set()
                if not finish.wait(5):
                    raise RuntimeError("fixture timed out")
                return {"done": True}

        def mutex():
            return server.SingleInstance(self.mutex_name)

        tasks = server.StdioTasks(server.WorkspaceAccess(self.workspace, Session, mutex))
        self.addCleanup(tasks.close)
        self.addCleanup(finish.set)
        with patch.object(server, "FIRST_WAIT", 0.01), patch.object(server, "POLL_WAIT", 0.01):
            job = tasks.call("apply_archive", {})
            self.assertTrue(entered.wait(3))
            self.assertEqual(job["status"], "pending")
            self.assertEqual(tasks.call("get_task", {"job_id": job["job_id"]}), job)
            with self.assertRaisesRegex(ValueError, "上一任务"):
                tasks.call("apply_archive", {})
            self.assertFalse(mutex().acquire())
            closing = threading.Thread(target=tasks.close)
            closing.start()
            closing.join(0.05)
            self.assertTrue(closing.is_alive())
            finish.set()
            closing.join(3)
            self.assertFalse(closing.is_alive())
        self.hold()
        self.assertEqual(calls, ["apply_archive"])

    def test_remote_pending_receipt_is_private_and_never_replays_a_dropped_result(self):
        self.hold()
        entered, finish = threading.Event(), threading.Event()
        calls = []

        class Session:
            def call(self, name, arguments):
                calls.append(name)
                entered.set()
                if not finish.wait(8):
                    raise ValueError("fixture timed out")
                if name == "cleanup_source":
                    raise OSError("simulate connection loss")
                return {"done": True}

        owner = WorkspaceToolOwner(self.workspace, Session)
        owner.start()
        self.addCleanup(owner.stop)
        first = self.client(short_wait=True)
        second = self.client()
        self.addCleanup(finish.set)
        first.init()
        second.init()
        tools = first.send("tools/list", {})["result"]["tools"]
        self.assertTrue(next(t for t in tools if t["name"] == "get_task")["annotations"]["readOnlyHint"])

        def call(name, **arguments):
            response = first.tool(name, **arguments)
            self.assertFalse(response.get("isError"), response)
            return json.loads(response["content"][0]["text"])

        for name in ("apply_archive", "cleanup_source"):
            with self.subTest(name=name):
                entered.clear()
                finish.clear()
                pending = call(name, plan_id="test", summary="fixture")
                self.assertEqual(pending["status"], "pending")
                self.assertTrue(entered.wait(3))
                job_id = pending["job_id"]
                self.assertTrue(second.tool("get_task", job_id=job_id)["isError"])
                self.assertEqual(call("get_task", job_id=job_id), pending)
                finish.set()
                result = pending
                for _ in range(30):
                    result = call("get_task", job_id=job_id)
                    if result["status"] != "pending":
                        break
                if name == "cleanup_source":
                    self.assertEqual(result["status"], "failed")
                    self.assertIn("连接已中断", result["error"]["message"])
                else:
                    self.assertEqual(result, {"status": "completed", "job_id": job_id, "result": {"done": True}})
                self.assertEqual(call("get_task", job_id=job_id), result)
        self.assertEqual(calls, ["apply_archive", "cleanup_source"])

    def test_stop_waits_for_accepted_call(self):
        entered, finish = threading.Event(), threading.Event()
        class Session:
            def call(self, name, arguments):
                entered.set()
                if not finish.wait(5):
                    raise ValueError("fixture timed out")
                return {"done": True}
        owner = WorkspaceToolOwner(self.workspace, Session)
        owner.start()
        self.addCleanup(owner.stop)
        client = WorkspaceToolClient(self.workspace)
        self.addCleanup(client.close)
        results = []
        caller = threading.Thread(target=lambda: results.append(client.call("example", {})))
        caller.start()
        self.assertTrue(entered.wait(3))
        self.assertTrue(owner.busy)
        owner.begin_shutdown()
        stopper = threading.Thread(target=owner.stop)
        stopper.start()
        finish.set()
        caller.join(3)
        stopper.join(3)
        self.assertFalse(stopper.is_alive())
        self.assertEqual(results, [{"done": True}])

    def test_real_app_accepts_independent_stdio_sessions_and_web_reads_result(self):
        from media_manager_app.application import build_jp_tv_browse_app
        sys.path.insert(0, str(server.APPLICATION / "apps/framework/tests"))
        from test_api_runtime import request

        self.hold()
        app = build_jp_tv_browse_app(tool_workspace=self.workspace,
                                     operation_log_root=self.workspace / "data/framework/logs/operations")
        first, second = self.client(), self.client()
        for client in (first, second):
            client.init()

        def add_via_tools():
            def call(name, **args):
                result = first.tool(name, **args)
                self.assertFalse(result.get("isError"), result)
                return json.loads(result["content"][0]["text"])

            plan = call("preview_add_work", title="Attached Fixture", country="japan", domain="animation",
                        release_type="tv", start_date="20150101", work_path="Z:/Fixture")
            approved = {k: plan[k] for k in ("plan_id", "summary")}
            self.assertTrue(second.tool("apply_work", **approved)["isError"])
            work = call("apply_work", **approved)
            plan = call("preview_add_collection", work_key=work["work_key"], press_path="Edition",
                        press_format="BDRip", continuation_title="Extras")
            call("apply_collection", plan_id=plan["plan_id"], summary=plan["summary"])

        async def run_app():
            async with app.router.lifespan_context(app):
                await asyncio.to_thread(add_via_tools)
                status, payload = await request(app, "/api/catalog-library/browse", method="POST", body=b"{}")
                self.assertEqual(status, 200)
                self.assertEqual(payload["total"], 1)
                self.assertEqual(payload["items"][0]["press_count"], 1)

        asyncio.run(run_app())
        self.assertFalse(_endpoint_path(self.workspace).exists())
        self.assertTrue(first.tool("find_work", query="Attached Fixture")["isError"])


if __name__ == "__main__":
    unittest.main()
