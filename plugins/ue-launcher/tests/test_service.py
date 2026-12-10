import json
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

from ue_launcher.service import Launcher


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.data = self.root / "settings"
        self.path = self.root / "workspace" / "MyGame.uproject"
        self.path.parent.mkdir()
        self.path.write_text('{"FileVersion": 3}', encoding="utf-8")
        self.p4 = patch("ue_launcher.service.catalog.p4_snapshot", return_value={
            "status": "离线", "verified": False, "client": "", "stream": ""})
        self.p4.start()
        self.addCleanup(self.p4.stop)

    def launcher(self):
        app = Launcher(self.data)
        def close():
            app.dispatch("module.prepareShutdown", {})
            app.pool.shutdown(wait=True)
            app.dispatch("module.prepareShutdown", {})
        self.addCleanup(close)
        return app

    def until(self, condition):
        deadline = time.monotonic() + 5
        while not condition():
            if time.monotonic() >= deadline:
                self.fail("后台任务未在测试期限内完成")
            time.sleep(.01)

    def test_add_presets_restart_and_remove_preserves_project(self):
        app = self.launcher()
        project = app.dispatch("ue.add", {"path": str(self.path)})["projectId"]
        self.until(lambda: app.dispatch("ue.state", {})["projects"][0]["scanStatus"] == "ready")
        rows = app.dispatch("ue.state", {})["projects"]
        self.assertEqual(rows[0]["targets"][0]["freshness"], "unknown")
        self.assertFalse(any(t["runnable"] for t in rows[0]["targets"]))
        with self.assertRaisesRegex(ValueError, "不支持"):
            app.dispatch("ue.start", {"projectId": project, "targetId": "build-client", "action": "launch", "options": {}})
        with self.assertRaises(ValueError):
            app.dispatch("ue.start", {"projectId": project, "targetId": str(self.path), "action": "launch", "options": {}})
        app.dispatch("ue.preset", {"projectId": project, "name": "本地", "options": {"port": 7777}})
        app.dispatch("ue.preference", {"projectId": project, "targetId": "build-client", "presetName": "本地"})
        app.dispatch("ue.limit", {"count": 3})
        app.dispatch("module.prepareShutdown", {})
        with self.assertRaises(ValueError):
            app.dispatch("ue.add", {"path": str(self.path)})
        other = self.launcher()
        state = other.dispatch("ue.state", {})
        self.assertEqual(state["buildLimit"], 3)
        self.assertEqual(state["selectedProject"], project)
        self.assertEqual(state["projects"][0]["presets"], [{"name": "本地", "options": {"port": 7777}}])
        other.dispatch("ue.remove", {"projectId": project})
        self.assertEqual(other.dispatch("ue.state", {})["projects"], [])
        self.assertTrue(self.path.is_file())

    def test_discovery_returns_immediately_and_persists_verified_candidate(self):
        gate = Event()
        app = self.launcher()
        candidate = {"client": "dev-1", "stream": "//demo/dev", "path": str(self.path)}
        def discover(directory):
            gate.wait(3)
            return {"projects": [candidate], "warnings": []}
        with patch("ue_launcher.service.catalog.discover_projects", side_effect=discover):
            app.dispatch("ue.discover", {})
            self.assertEqual(app.dispatch("ue.state", {})["discovery"]["status"], "discovering")
            gate.set()
            self.until(lambda: app.dispatch("ue.state", {})["discovery"]["status"] == "ready")
        with self.assertRaises(ValueError):
            app.dispatch("ue.add", dict(candidate, client="other"))
        app.dispatch("ue.add", candidate)
        self.assertEqual(app.dispatch("ue.state", {})["projects"][0]["stream"], "//demo/dev")

    def test_corrupt_settings_are_never_replaced(self):
        self.data.mkdir()
        path = self.data / "projects.json"
        path.write_text('{"schemaVersion": 9}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "projects.json"):
            Launcher(self.data)
        self.assertEqual(json.loads(path.read_text()), {"schemaVersion": 9})
