"""Readiness and late-token regressions for the managed DSH proxy."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest import mock
import urllib.error
import urllib.request

from deepseek_harness.proxy import ReverseProxyServer
from deepseek_harness.service import DshService
from deepseek_harness.supervisor import DshSupervisor
from test_supervisor import MOCK_DSH_JS


class SupervisorAuthTests(unittest.TestCase):
    def supervisor(self, state="starting"):
        proxy = mock.Mock(spec=ReverseProxyServer)
        proxy.current_cookies.return_value = {}
        supervisor = DshSupervisor(Path("unused-test-data"), proxy)
        supervisor._state = state
        supervisor._run_generation = 1
        supervisor._upstream_port = 3080
        return supervisor, proxy

    def test_late_token_can_authenticate_the_same_running_instance(self):
        supervisor, proxy = self.supervisor("running")
        proxy.exchange_token.return_value = {"dsh-auth-test": "session-cookie"}
        supervisor._on_upstream_announced(1, 3080, "late-test-token")
        proxy.set_upstream.assert_called_once_with(
            3080, launch_token="late-test-token", cookies={"dsh-auth-test": "session-cookie"},
        )
        self.assertEqual(supervisor._state, "running")
        self.assertNotIn("late-test-token", str(supervisor.get_logs()))

    def test_unrelated_or_stopped_announcements_cannot_change_the_proxy(self):
        for state, generation, port in [
            ("starting", 0, 3080), ("starting", 1, 4000),
            ("stopping", 1, 3080), ("idle", 1, 3080), ("error", 1, 3080),
        ]:
            with self.subTest(state=state, generation=generation, port=port):
                supervisor, proxy = self.supervisor(state)
                supervisor._on_upstream_announced(generation, port, "test-token")
                proxy.exchange_token.assert_not_called()
                proxy.set_upstream.assert_not_called()

    def test_token_exchange_cannot_publish_after_stop_or_restart(self):
        for change in ("stop", "restart"):
            with self.subTest(change=change):
                supervisor, proxy = self.supervisor()

                def exchange(*_args, **_kwargs):
                    if change == "stop":
                        supervisor._state = "stopping"
                    else:
                        supervisor._run_generation = 2
                    return {"dsh-auth-test": "obsolete-session"}

                proxy.exchange_token.side_effect = exchange
                supervisor._on_upstream_announced(1, 3080, "test-token")
                proxy.set_upstream.assert_not_called()

    def test_duplicate_announcements_preserve_an_authenticated_session(self):
        supervisor, proxy = self.supervisor("running")
        proxy.current_cookies.return_value = {"dsh-auth-test": "existing-session"}
        supervisor._on_upstream_announced(1, 3080, "")
        supervisor._on_upstream_announced(1, 3080, "duplicate-token")
        proxy.exchange_token.assert_not_called()
        proxy.set_upstream.assert_not_called()

    def test_failed_exchange_does_not_report_ready(self):
        supervisor, proxy = self.supervisor()
        proxy.exchange_token.return_value = {}
        supervisor._on_upstream_announced(1, 3080, "private-test-token")
        self.assertEqual(supervisor._state, "starting")
        self.assertIn("登录会话", supervisor._error)
        self.assertNotIn("private-test-token", str(supervisor.get_logs()))
        proxy.set_upstream.assert_not_called()

    def test_bare_url_must_serve_an_anonymous_index_before_becoming_ready(self):
        for ready in (False, True):
            with self.subTest(ready=ready):
                supervisor, proxy = self.supervisor()
                with mock.patch("deepseek_harness.supervisor._http_ready_without_token", return_value=ready):
                    supervisor._on_upstream_announced(1, 3080, "")
                self.assertEqual(supervisor._state, "running" if ready else "starting")
                self.assertEqual(proxy.set_upstream.called, ready)

    def test_listening_without_a_token_still_reaches_the_startup_deadline(self):
        supervisor, proxy = self.supervisor()
        process = mock.Mock()
        process.poll.return_value = None
        with (
            mock.patch("deepseek_harness.supervisor.time.monotonic", side_effect=[0, 0, 6]),
            mock.patch("deepseek_harness.supervisor._tcp_port_open", return_value=True),
            mock.patch("deepseek_harness.supervisor._http_ready_without_token", return_value=False),
            mock.patch.object(supervisor, "stop") as stop,
        ):
            supervisor._watch_lifecycle(process, 1, 3080, startup_timeout=5)
        stop.assert_called_once_with(wait=False)
        self.assertEqual(supervisor._state, "error")
        self.assertIn("会话鉴权", supervisor._error)
        proxy.set_upstream.assert_not_called()

    def test_listening_before_token_keeps_iframe_pending_then_signs_in(self):
        if not shutil.which("node"):
            self.skipTest("node is required for the delayed-token integration test")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with tempfile.TemporaryDirectory(prefix="dsh-late-token-") as tmp:
            root = Path(tmp)
            entry = root / "mock-dsh.cjs"
            entry.write_text(MOCK_DSH_JS, encoding="utf-8")
            announce = root / "announce-token"
            service = DshService(root / "data", version="0.4.3")
            try:
                service.configure({
                    "launchMode": "managed", "dshSource": "custom",
                    "customDshPath": str(entry), "homeMode": "isolated", "autoStart": False,
                })
                proxy_url = service.start_webapp()
                with mock.patch.dict(os.environ, {"DSH_TEST_ANNOUNCE_FILE": str(announce)}):
                    service.start_dsh()
                deadline = time.monotonic() + 12
                while time.monotonic() < deadline:
                    self.assertNotEqual(service.status()["runtime"]["state"], "error", service.logs()["entries"])
                    if any("正在等待登录令牌" in row["line"] for row in service.logs()["entries"]):
                        break
                    time.sleep(0.05)
                else:
                    self.fail(f"the listening fallback never observed the protected Host: {service.status()['runtime']}; {service.logs()['entries']}")
                self.assertEqual(service.status()["runtime"]["state"], "starting")
                with self.assertRaises(urllib.error.HTTPError) as response:
                    opener.open(proxy_url, timeout=3)
                self.assertEqual(response.exception.code, 503)
                response.exception.close()

                announce.touch()
                deadline = time.monotonic() + 8
                while service.status()["runtime"]["state"] == "starting" and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertEqual(service.status()["runtime"]["state"], "running")
                with opener.open(proxy_url, timeout=3) as response:
                    self.assertEqual(response.status, 200)
                    self.assertIn(b'"ok":true', response.read())
                logs = str(service.logs()["entries"])
                self.assertIn("已在服务端完成会话鉴权", logs)
                self.assertNotIn("mock-launch-token-999", logs)
            finally:
                service.close()


if __name__ == "__main__":
    unittest.main()
